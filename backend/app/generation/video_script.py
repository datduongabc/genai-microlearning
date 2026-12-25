"""A scene by scene script for a narrated video, from one document and a focus.

Each scene is one slide shown while a voice reads its narration. The model writes the draft; the
checks below decide what is kept, before the lecturer reviews it:

- Every bullet and every narration sentence the model writes must cite a passage it was given. One
  that cites nothing resolvable is removed, as in a module's content: it cannot be traced or
  checked. A scene left with fewer than 2 bullets has no slide, and one left with no narration has
  nothing to say, so it is removed too. A script left shorter than MIN_SCENES is still saved, with
  a flag on its first scene: the lecturer can add scenes or generate again, and failing it would
  throw away the scenes that are good. Only a script with no scene left at all fails.
- At most MAX_ILLUSTRATIONS scenes are illustrations, since each costs an image model call. An
  image model draws figures and labels wrong, so a picture is only of a concept; anything with
  structure or figures (a flow, a timeline, a schedule, a chart) is a diagram scene, Mermaid code
  the slide draws itself, so every label and figure on it is the one the script wrote.
- The title and summary scenes are short, as an opening and a recap are; every other scene says
  about NARRATION_TARGET_CHARS.
- A script under MIN_CHARS, or with a content scene under NARRATION_MIN_CHARS, is topped up once: in the
  trial the model wrote about four minutes when asked for five, in the first live run 2:18, and in
  the second 4:10, just above the minimum. The top-up asks for a stated length
  per scene, and what each step wrote is recorded with the script's cost, so a short video can be
  traced to the draft, the top-up or the citations.
- A bullet that only repeats the slide's table or formula is removed, as long as two remain.
- What reaches the voice, the image model and the formula renderer is normalized: no LaTeX or
  underscores in narration, labels in image prompts written as they are shown, words in formulas
  set in \\text{}, and a gantt diagram told its times are plain numbers.
- A figure or label in a picture's description or a diagram that no chunk the scene cites has is
  flagged for the lecturer.
- A model of another family reads each scene against the passages it cites. What it doubts is a
  flag for the lecturer, never a reason to drop the scene or refuse the render.
"""

import logging
import math
import re
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import timing
from app.generation import fact_check
from app.generation.common import (
    IGNORE_EMBEDDED_INSTRUCTIONS,
    OutputLanguage,
    format_source_chunks,
    output_language_instruction,
    resolve_source_id,
    source_id,
)
from app.generation.media_common import (
    focus_passages,
    llm_cost,
    run_generation_step,
    term_rules,
    topics_line,
    values_kept_across_commits,
    without_doubled_words,
)
from app.generation.video_scene import (
    _MARKER,
    ASKED_SCENES,
    CHARS_PER_SECOND,
    FRAMING_KINDS,
    FRAMING_MAX_CHARS,
    FRAMING_SENTENCES,
    FRAMING_TRIM_CHARS,
    MAX_BULLETS,
    MAX_CHARS,
    MAX_ILLUSTRATIONS,
    MAX_SCENES,
    MIN_BULLETS,
    MIN_CHARS,
    MIN_SCENES,
    NARRATION_MAX_CHARS,
    NARRATION_MIN_CHARS,
    NARRATION_SENTENCES,
    NARRATION_TARGET_CHARS,
    NARRATION_TRIM_CHARS,
    SENTENCE_MAX_WORDS,
    TARGET_CHARS,
    TARGET_SECONDS,
    Scene,
    SceneKind,
    _blank,
    _subscripts_joined,
    labels_as_shown,
    normalize_narration,
    text_words_in_formula,
)
from app.llm import catalog
from app.llm.gateway import capture_models, complete_structured, using_model
from app.models import Chunk, Document, Job, MediaStatus, Video

logger = logging.getLogger(__name__)

class CitedText(BaseModel):
    text: str
    sources: list[str] = Field(description="IDs of the source chunks this is taken from, e.g. S2")


class SceneDraft(BaseModel):
    kind: SceneKind
    title: str
    bullets: list[CitedText] = Field(description="2 to 4 short points shown on the slide")
    formula: str | None = Field(default=None, description="LaTeX, only for kind formula")
    code: str | None = Field(default=None, description="a short code excerpt, only for kind code")
    table: list[list[str]] | None = Field(
        default=None, description="rows, the first row is the header, only for kind table")
    diagram: str | None = Field(default=None, description="Mermaid code, only for kind diagram")
    image_prompt: str | None = Field(
        default=None, description="English description of the illustration, only for kind illustration")
    narration: list[CitedText] = Field(description="the sentences the voice says over this slide, in order")


class ScriptDraft(BaseModel):
    # No length bound in the schema: a model that writes 11 scenes would fail the whole call.
    scenes: list[SceneDraft]


class TopUpScene(BaseModel):
    index: int = Field(description="the number of the scene, as given")
    narration: list[CitedText]


class TopUpDraft(BaseModel):
    scenes: list[TopUpScene]


_LANGUAGE_NAMES = {"vi": "Vietnamese", "en": "English"}
_LOW, _HIGH = NARRATION_SENTENCES
_F_LOW, _F_HIGH = FRAMING_SENTENCES

_NARRATION_RULES = f"""Narration:
- Natural speech, as the lecturer would say it in class.
- The title scene and the summary scene are short: {_F_LOW} to {_F_HIGH} sentences, at most {FRAMING_MAX_CHARS} characters. The title
  scene says what the video is about; the summary scene recaps its main points.
- Every other scene's narration has {_LOW} to {_HIGH} sentences and {NARRATION_MIN_CHARS} to {NARRATION_MAX_CHARS} characters (about
  {NARRATION_TARGET_CHARS}). Such a scene of 2 or 3 sentences is far too short; one of 1,000 characters is far too long.
- Each sentence is short, as said aloud: at most {SENTENCE_MAX_WORDS} words, one idea. Split a long sentence in two.
- Say more than the slide: explain what each bullet means and why it matters; walk through a worked example
  step by step with its own figures (its data, each step, the result); say what the diagram shows, part by part;
  link the scene to the one before. Explaining, restating and walking through what a chunk states is not
  outside knowledge: cite that chunk. Many sentences may cite the same chunk.
- One sentence per item of `narration`, each with its own `sources`.
- The voice reads the text as written, so read symbols and fractions as the words they mean, never as
  LaTeX or symbols: in Vietnamese "một phần n", "n trừ một nhân q"; in English "one over n",
  "n minus one times q". Write labels as they are said: x1, not x_1."""


# The example the model copies: live run 2's Vietnamese formulas kept the English one word for word.
# About no subject in particular, so that no lecture's figures leak into another's video.
_FORMULA_EXAMPLE = {
    "vi": "\\text{Giá trị trung bình} = \\frac{\\text{tổng các giá trị}}{n}.",
    "en": "\\text{Mean value} = \\frac{\\text{sum of the values}}{n}.",
}


def _slide_language_rule(language: OutputLanguage) -> str:
    """The first live run's Vietnamese video showed the deck's English bullets as they were; the second
    still copied one table header ("Process | Burst Time") and the formulas' \\text{} words."""
    rule = (f"Titles, bullets, table cells, the table's header row, the labels of a diagram and the words in \\text{{}} of a "
            f"formula are written in {_LANGUAGE_NAMES[language]}, like the narration; never copy the source's English "
            "bullets, table header, labels or formula words as they are.")
    if language == "vi":
        rule += (' A technical term may follow in English in brackets, for example "độ chính xác (accuracy)"; the names '
                 'of methods, algorithms, standards and products stay as they are. A table header reads, for example, '
                 '"Thành phần | Vai trò", not "Component | Role".')
    return rule


# A diagram is drawn by the slide, so it is only as good as its syntax: these are the mistakes that
# keep Mermaid from drawing it, and the gantt rule keeps plain times from being read as dates in 1970.
_DIAGRAM_RULES = """diagram, for diagram scenes only: Mermaid code for one diagram, nothing around it. Use only the names, labels
and figures of the chunks the scene cites; never add one they do not give. Write it so that it draws:
- The first line is the type: flowchart LR or flowchart TD (steps, a flow, a cycle, a tree, parts and how they
  connect), sequenceDiagram (messages between parties in order), stateDiagram-v2 (states and transitions),
  gantt (what runs when, on a time axis), xychart-beta (a bar or line chart of figures), timeline (events by period).
- In a flowchart, every node has a short id and its label in double quotes: A["Bước 1 (đầu vào)"] --> B["Kết quả"].
  An edge label goes in pipes and double quotes: A -->|"có"| B. Never a double quote inside a label.
- In a sequenceDiagram a party is named without quotes, a message after a colon: participant C as Máy khách,
  then C->>S: Gửi yêu cầu.
- A gantt whose times are plain numbers (milliseconds, steps, units) starts with these lines exactly, and each task
  is a name without a colon, then its start and its end:
    gantt
      dateFormat x
      axisFormat %Q
      section Tên làn
      Việc A : 0, 3
      Việc B : 3, 7
- An xychart-beta lists its categories and its values: x-axis ["A", "B", "C"], y-axis "what is measured", then
  bar [3, 5, 2] or line [3, 5, 2].
- At most about 12 nodes, tasks or bars, so that it reads on a slide."""


def _kind_rules(language: OutputLanguage) -> str:
    """What each kind of scene shows and how it is written: for the first draft and for a scene the
    lecturer's request has the model write."""
    return f"""Kinds of scene. The first scene is of kind title and the last of kind summary; for every other scene pick the
kind that shows its content best:
- diagram: anything with structure, order or figures: a process or flow of steps, a cycle, a hierarchy, states and
  their transitions, what happens when (a timeline or a schedule), parts and how they connect, a chart of figures.
  Draw every worked example the chunks give that has such a structure, each in its own scene.
- table: a small table of figures or of a comparison, as rows with the header row first.
- formula: a formula, as LaTeX in `formula`.
- code: a short code excerpt, in `code`.
- illustration: a picture of a concept with no figures and nothing to read: what a thing looks like, an analogy, a
  physical setup. At most {MAX_ILLUSTRATIONS}, and none when the chunks hold nothing to picture. Never a chart, a timeline,
  a schedule or a diagram with labels or numbers: an image model draws those wrong, so they are diagram or table scenes.
- text: points with nothing else to show, such as a definition, a list of properties or the pros and cons of something.
Take every formula, code, table and diagram from the source chunks.
- bullets: {MIN_BULLETS} to {MAX_BULLETS} very short points shown on the slide. They add to what the slide's table, formula, code or
  diagram shows: never repeat the table's header or its rows, or the formula, as a bullet.
- {_slide_language_rule(language)}

image_prompt, for illustration scenes only, in English:
- Describe one concrete picture of the concept, faithful to the source.
- No numbers, no figures, no axes or charts. A short label only where the picture cannot be read without it, written
  as it is to appear ("x1", not "x_1" or "$x_1$"), and only a word the cited chunks use.
- Flat vector style, white background.

{_DIAGRAM_RULES}

formula: words inside a formula go in \\text{{...}}, so that they are not set in italics like variables, and they are
written in {_LANGUAGE_NAMES[language]}: {_FORMULA_EXAMPLE[language]}"""


def _script_instruction(language: OutputLanguage) -> str:
    return IGNORE_EMBEDDED_INSTRUCTIONS + f"""You write the script of a narrated lecture video that a student watches
at home before class. It must last about {TARGET_SECONDS // 60} minutes (3 to 5). The voice reads about {CHARS_PER_SECOND} characters a
second, so the narration of all scenes together is about {TARGET_CHARS} characters ({MIN_CHARS} to {MAX_CHARS}).
Both ways fail: 2,000 characters is a video of only 2 minutes, and 8,000 is 9 minutes, longer than a video may be. The
video is a list of scenes; each scene is one slide shown while a voice reads its narration.

It is about the FOCUS given. When TOPICS lists several, cover every topic in TOPICS, each in scenes of its own and about
as much on each. A chunk about something else (another topic, an exercise, the chapter's summary) is only context:
write no scene about it.

Use ONLY what the source chunks say: no outside knowledge, nothing the chunks do not state.
Every bullet and every narration sentence lists in `sources` the IDs of the chunks it is taken from
(for example ["S2"]). A bullet or sentence without a source is removed.

Write {ASKED_SCENES[0]} to {ASKED_SCENES[1]} scenes. Use title for the first scene and summary for the last only.

{_kind_rules(language)}

{_NARRATION_RULES}
{term_rules(language)}"""


_TOP_UP_INSTRUCTION = IGNORE_EMBEDDED_INSTRUCTIONS + f"""The narration of some scenes of a narrated lecture video came out
too short: the video must last about {TARGET_SECONDS // 60} minutes and at least 3. For each scene given, write its narration
again to the length its line asks for ("wanted"). Keep what it says, and add to it: explain what its slide shows and
why it matters, walk through its example and its figures step by step. Use ONLY what the source chunks say. Every sentence lists in `sources` the IDs of the chunks it is taken from,
such as the chunks the scene already cites: a sentence without a source is removed, and a new narration that ends up no
longer than the old one is thrown away. Return each scene with the number it was given, as `index`.

{_NARRATION_RULES}"""

_TRIM_INSTRUCTION = IGNORE_EMBEDDED_INSTRUCTIONS + f"""The narration of some scenes of a narrated lecture video came out
too long: the video must last about {TARGET_SECONDS // 60} minutes. For each scene given, write its narration again to
the length its line asks for ("wanted"), in short sentences. Keep what matters most for its slide: what each bullet means, and the figures of its example. Drop repetition and
asides. Use ONLY what the source chunks say. Every sentence lists in `sources` the IDs of the chunks it is taken from,
such as the chunks the scene already cites: a sentence without a source is removed, and a new narration that ends up no
shorter than the old one is thrown away. Return each scene with the number it was given, as `index`.

{_NARRATION_RULES}"""


@dataclass
class _Draft:
    """A scene while it is checked: each bullet and sentence with the chunks it cites."""

    kind: str
    title: str
    bullets: list[tuple[str, list[Chunk]]]
    narration: list[tuple[str, list[Chunk]]]
    formula: str | None = None
    code: str | None = None
    table: list[list[str]] | None = None
    diagram: str | None = None
    image_prompt: str | None = None
    flags: list[str] = field(default_factory=list)

    def framing(self) -> bool:
        return self.kind in FRAMING_KINDS

    def narration_chars(self) -> int:
        return len(" ".join(text for text, _ in self.narration))

    def chunks(self) -> list[Chunk]:
        cited = [c for _, used in self.bullets + self.narration for c in used]
        return list({c.id: c for c in cited}.values())




def _cited(items: list[CitedText], chunks: list[Chunk]) -> tuple[list[tuple[str, list[Chunk]]], int]:
    """The items that cite a passage given, and how many were removed for citing none."""
    kept = []
    dropped = 0
    for item in items:
        # A model sometimes copies the marker into the text as well; it must not be shown or read.
        text = without_doubled_words(re.sub(r"\s{2,}", " ", _MARKER.sub("", item.text)).strip())
        resolved = [resolve_source_id(chunks, code) for code in item.sources]
        used = list({c.id: c for c in resolved if c is not None}.values())
        if text and used:
            kept.append((text, used))
        elif text:
            dropped += 1
    return kept, dropped


def _kept_scenes(drafts: list[SceneDraft], chunks: list[Chunk]) -> tuple[list[_Draft], int, int]:
    """The scenes kept, how many were removed for want of sources, and how many narration
    sentences were removed for citing nothing."""
    scenes = []
    dropped = 0
    uncited_sentences = 0
    for d in drafts:
        bullets, _ = _cited(d.bullets, chunks)
        narration, uncited = _cited(d.narration, chunks)
        uncited_sentences += uncited
        if len(bullets) < MIN_BULLETS or not narration:
            dropped += 1
            continue
        scenes.append(_Draft(kind=d.kind, title=d.title.strip(), bullets=bullets, narration=narration,
                             formula=d.formula, code=d.code, table=d.table, diagram=d.diagram,
                             image_prompt=d.image_prompt))
    if len(scenes) > MAX_SCENES:
        # The closing summary is what a cut from the end would lose, so the cut is made before it.
        scenes = scenes[:MAX_SCENES - 1] + scenes[-1:]
    return scenes, dropped, uncited_sentences


def _settle_kinds(scenes: list[_Draft]) -> None:
    """Each scene keeps only what its kind shows, so the slide renderer never has to choose, and a
    kind whose content is missing becomes a text scene. Only the first MAX_ILLUSTRATIONS
    illustrations keep their picture; the others become text scenes too."""
    illustrations = 0
    for s in scenes:
        missing = {
            "illustration": _blank(s.image_prompt),
            "formula": _blank(s.formula),
            "code": _blank(s.code),
            "diagram": _blank(s.diagram),
            # A header and at least one row.
            "table": not s.table or len(s.table) < 2,
        }.get(s.kind, False)
        if s.kind == "illustration" and not missing:
            illustrations += 1
            missing = illustrations > MAX_ILLUSTRATIONS
        if missing:
            s.kind = "text"
        s.image_prompt = s.image_prompt.strip() if s.kind == "illustration" else None
        s.formula = s.formula.strip() if s.kind == "formula" else None
        s.code = s.code if s.kind == "code" else None
        s.table = s.table if s.kind == "table" else None
        s.diagram = s.diagram.strip() if s.kind == "diagram" else None
        s.bullets = _without_repeats(s)[:MAX_BULLETS]


def _words(text: str) -> set[str]:
    """The words and figures of a text, however the model wrote them: P_1, P₁ and P1 are one."""
    flat = _subscripts_joined(unicodedata.normalize("NFKC", text))
    return set(re.findall(r"[^\W_]+", re.sub(r"\\[A-Za-z]+", " ", flat).casefold()))


def _without_repeats(s: _Draft) -> list[tuple[str, list[Chunk]]]:
    """The bullets without those that only repeat the slide's table or formula, which the slide
    already shows: the live run turned a table's header into a bullet above the same table. They
    stay when removing them would leave too few bullets, which would cost the scene its slide."""
    shown = set()
    if s.table:
        shown = _words(" ".join(cell for row in s.table for cell in row))
    elif s.formula:
        shown = _words(s.formula)
    if not shown:
        return s.bullets
    fresh = [(text, used) for text, used in s.bullets if not _words(text) <= shown]
    return fresh if len(fresh) >= MIN_BULLETS else s.bullets


def _floor(s: _Draft) -> int:
    return 0 if s.framing() else NARRATION_MIN_CHARS


def _ceiling(s: _Draft) -> int:
    return FRAMING_MAX_CHARS if s.framing() else NARRATION_MAX_CHARS


def _trim_limit(s: _Draft) -> int:
    return FRAMING_TRIM_CHARS if s.framing() else NARRATION_TRIM_CHARS


def _needs_top_up(scenes: list[_Draft]) -> bool:
    """Under the floor in all, or any content scene under what it is asked for. Live run 2 passed the
    old rule (0.8 x target) at 3,960 characters with two scenes under 420, and came out 10 s above 4
    minutes: a slightly shorter draft would have skipped the top-up and been under. The title and
    summary scenes are short on purpose and are never lengthened."""
    return _total_chars(scenes) < MIN_CHARS or any(s.narration_chars() < _floor(s) for s in scenes)


# A figure, and a short label with a number (x1, P2, L3), as a picture or a diagram would show them.
_FIGURE = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?!\w)")
# Mermaid numbers are JS numbers: a comma there separates list items ("bar [10,20,30]").
_DIAGRAM_FIGURE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)")
# A source may write a figure against its unit ("24ms"), which a picture or diagram shows apart.
_SOURCE_FIGURE = re.compile(r"\d+(?:[.,]\d+)?")
_LABEL = re.compile(r"\b[^\W\d_]{1,3}\d+\b")
_SPACED_LABEL = re.compile(r"\b([^\W\d_]{1,3}) ?(\d+)\b")


def _invented(s: _Draft) -> list[str]:
    """The figures and labels the image prompt, or the figures the diagram, shows that no chunk the
    scene cites has. Live run 2's picture showed two labels that exist nowhere in the source: the
    script model wrote them into the prompt, and the image model drew what it was told. In a diagram
    only figures count, since its node ids (A1) are syntax the slide does not show; 0 is where an
    axis starts, not a claim. Flagged, not removed: the lecturer fixes it before it is drawn."""
    shown = labels_as_shown(s.image_prompt) if s.image_prompt else s.diagram
    if not shown:
        return []
    source = _subscripts_joined(unicodedata.normalize("NFKC", " ".join(c.content for c in s.chunks())))
    # A PDF's text may space a label out ("P 3"), which a description writes as one word.
    labels = {f"{m[1]}{m[2]}".casefold() for m in _SPACED_LABEL.finditer(source)}
    figures = _SOURCE_FIGURE.findall(source)
    # A source's "6,8" may be one decimal or a list, which a diagram writes as 6.8 or as 6 and 8.
    known = labels | set(figures) | {f.replace(",", ".") for f in figures} | {p for f in figures for p in f.split(",")} | {"0"}
    named = _LABEL.findall(shown) + _FIGURE.findall(shown) if s.image_prompt else _DIAGRAM_FIGURE.findall(shown)
    return list(dict.fromkeys(w for w in named if w.casefold() not in known))


def _invention_flags(s: _Draft) -> list[str]:
    invented = _invented(s)
    if not invented:
        return []
    what = "Mô tả hình" if s.image_prompt else "Sơ đồ"
    return [f"{what} có {', '.join(invented)}, không có trong đoạn nguồn của cảnh: hãy sửa trước khi vẽ."]


def _scenes_to_top_up(scenes: list[_Draft]) -> list[int]:
    """Indexes of the content scenes to lengthen: the ones shorter than a scene is asked to be, or, when
    every one reaches that and the whole is still short, the shortest third of them."""
    content = sorted((i for i in range(len(scenes)) if not scenes[i].framing()), key=lambda i: scenes[i].narration_chars())
    short = [i for i in content if scenes[i].narration_chars() < NARRATION_MIN_CHARS]
    return sorted(short or content[:math.ceil(len(content) / 3)])


def _needs_trim(scenes: list[_Draft]) -> bool:
    return _total_chars(scenes) > MAX_CHARS or any(s.narration_chars() > _trim_limit(s) for s in scenes)


def _scenes_to_trim(scenes: list[_Draft]) -> list[int]:
    """The scenes longer than a scene of their kind may be, or, when none is and the whole is still too
    long, the longest third."""
    by_length = sorted(range(len(scenes)), key=lambda i: -scenes[i].narration_chars())
    long = [i for i in by_length if scenes[i].narration_chars() > _ceiling(scenes[i])]
    return sorted(long or by_length[:math.ceil(len(scenes) / 3)])


@dataclass
class _TopUpResult:
    chosen: int = 0
    changed: int = 0
    uncited_sentences: int = 0


def _top_up(scenes: list[_Draft], query: str, chunks: list[Chunk], language: OutputLanguage) -> _TopUpResult:
    return _rewrite(scenes, _scenes_to_top_up(scenes), query, chunks, language, _TOP_UP_INSTRUCTION,
                    lambda s: f"wanted: at least {NARRATION_MIN_CHARS} characters, {_LOW} to {_HIGH} sentences", longer=True)


def _trim(scenes: list[_Draft], query: str, chunks: list[Chunk], language: OutputLanguage) -> _TopUpResult:
    def wanted(s: _Draft) -> str:
        low, high = FRAMING_SENTENCES if s.framing() else NARRATION_SENTENCES
        return f"wanted: at most {_ceiling(s)} characters, {low} to {high} short sentences"
    return _rewrite(scenes, _scenes_to_trim(scenes), query, chunks, language, _TRIM_INSTRUCTION, wanted, longer=False)


def _rewrite(scenes: list[_Draft], chosen: list[int], query: str, chunks: list[Chunk], language: OutputLanguage,
             instruction: str, wanted: Callable[[_Draft], str], *, longer: bool) -> _TopUpResult:
    """Has the model write the chosen scenes' narration again, longer or shorter. A reply is kept
    only when its cited sentences move the length the way asked."""
    if not chosen:
        return _TopUpResult()
    ids = {c.id: source_id(n) for n, c in enumerate(chunks)}
    listed = []
    for i in chosen:
        s = scenes[i]
        bullets = "\n".join(f"- {text}" for text, _ in s.bullets)
        narration = " ".join(text for text, _ in s.narration)
        # The IDs it already cites, so the longer narration has a source at hand for every sentence.
        cites = ", ".join(ids[c.id] for c in s.chunks() if c.id in ids)
        listed.append(f"SCENE {i + 1}: {s.title}\nThis scene cites {cites}.\nSlide:\n{bullets}\n"
                      f"Narration now ({s.narration_chars()} characters, {len(s.narration)} sentences; {wanted(s)}): {narration}")
    reply = complete_structured(
        f"FOCUS: {query}\n\n" + "\n\n".join(listed) + f"\n\n{format_source_chunks(chunks)}", TopUpDraft,
        system_instruction=instruction + f"\n{term_rules(language)}" + output_language_instruction(language),
        temperature=0.3,
    )
    result = _TopUpResult(chosen=len(chosen))
    for item in reply.scenes:
        i = item.index - 1
        if i not in chosen:
            continue
        narration, uncited = _cited(item.narration, chunks)
        result.uncited_sentences += uncited
        # Same rule as the first draft: what cites nothing is removed, so a reply that came back
        # uncited, or not moved the way asked, leaves the scene as it was. A shortened scene must
        # keep a narration at all.
        new = len(" ".join(text for text, _ in narration))
        if (new > scenes[i].narration_chars()) if longer else (0 < new < scenes[i].narration_chars()):
            scenes[i].narration = narration
            result.changed += 1
    return result


# --- What reaches the voice, the image model and the formula renderer ---

def _spoken(s: _Draft, language: str) -> list[tuple[str, list[Chunk]]]:
    """The narration sentences as they are stored and read, without those that were only markup.
    Both the stored lines and the judge's "Câu n" come from this list, so the numbers agree."""
    spoken = [(normalize_narration(text, language).replace("\n", " "), used) for text, used in s.narration]
    return [(text, used) for text, used in spoken if text]


def _items(s: _Draft, language: str) -> list[tuple[str, str, list[int]]]:
    """Check bullets and lines against their own citations, and scene visuals against the scene's citations."""
    numbers = {c.id: n for n, c in enumerate(s.chunks(), 1)}
    items = [(f"Ý {n}", text, [numbers[c.id] for c in used])
             for n, (text, used) in enumerate(s.bullets, 1)]
    scene_sources = list(numbers.values())
    if s.formula:
        items.append(("Công thức", s.formula, scene_sources))
    if s.code:
        items.append(("Code", s.code, scene_sources))
    if s.table:
        items.append(("Bảng", "\n".join(" | ".join(row) for row in s.table), scene_sources))
    if s.diagram:
        items.append(("Sơ đồ", s.diagram, scene_sources))
    items.extend((f"Câu {n}", text, [numbers[c.id] for c in used])
                 for n, (text, used) in enumerate(_spoken(s, language), 1))
    return items


def _stored(s: _Draft, language: str) -> dict:
    spoken = _spoken(s, language)
    narration = [text for text, _ in spoken]
    narration_citations = [[str(c.id) for c in used] for _, used in spoken]
    return Scene(
        kind=s.kind, title=s.title, bullets=[text for text, _ in s.bullets],
        formula=text_words_in_formula(s.formula) if s.formula else None, code=s.code, table=s.table, diagram=s.diagram,
        image_prompt=labels_as_shown(s.image_prompt) if s.image_prompt else None,
        narration="\n".join(narration), citations=[str(c.id) for c in s.chunks()],
        bullet_citations=[[str(c.id) for c in used] for _, used in s.bullets],
        narration_citations=narration_citations, author="model", flags=s.flags,
    ).model_dump()


def _script_cost(spans: list[dict], length: dict) -> dict:
    """The script, top-up and fact-check calls, priced by the gateway (see llm_cost); the judge's
    tokens are in as well. `length` is what each step wrote: the live run's short video could not be
    traced to the draft, the top-up or the citations, since none of it was kept."""
    cost = llm_cost(spans)
    cost["llm_calls"] = cost.pop("calls")
    return {**cost, "length": length}


def _total_chars(scenes: list[_Draft]) -> int:
    return sum(s.narration_chars() for s in scenes)


def draft_script(query: str, topics: str, chunks: list[Chunk], language: OutputLanguage) -> ScriptDraft:
    """The first model call, which writes the scenes; scripts/injection_eval.py calls it with planted passages."""
    return complete_structured(
        f"FOCUS: {query}\n{topics}\n{format_source_chunks(chunks)}", ScriptDraft,
        system_instruction=_script_instruction(language) + output_language_instruction(language),
        temperature=0.3,
    )


def generate_video_script(db: Session, video_id: uuid.UUID, before_save: Callable[[], None] | None = None) -> None:
    """`before_save` runs right before the script is written, in the transaction that writes it:
    the job queue checks there that its worker still holds the job (app/jobs/queue.py, hold)."""
    started = time.perf_counter()
    with values_kept_across_commits(db), timing.capture_timings() as spans, capture_models() as served:
        video = db.get(Video, video_id)
        if video is None:
            raise ValueError(f"Video {video_id} not found")
        doc = db.get(Document, video.document_id)
        if doc is None or not doc.raw_text:
            raise ValueError("Tài liệu chưa xử lý xong.")
        language: OutputLanguage = video.output_language  # type: ignore[assignment]

        video.model_alias = catalog.served_or_default(video.model_alias)
        # Fail on an alias that has no judge of another family before any paid call.
        fact_check.judge_alias(video.model_alias)

        with using_model(video.model_alias):
            found = focus_passages(db, doc, video)
            query, chunks = found.query, found.chunks
            draft = draft_script(query, topics_line(found), chunks, language)
            scenes, dropped, uncited = _kept_scenes(draft.scenes, chunks)
            if not scenes:
                raise ValueError("Không viết được cảnh nào có trích nguồn từ tài liệu. Hãy thử lại "
                                 "hoặc đổi trọng tâm.")
            _settle_kinds(scenes)
            draft_chars = _total_chars(scenes)
            topped = _TopUpResult()
            top_up_failed = False
            if _needs_top_up(scenes):
                # Optional, after the paid draft: a malformed reply would fail the video, and an outage
                # would requeue the job to pay for the draft again. A short draft is kept, as the
                # module docstring says, and the lecturer can lengthen it in the editor.
                try:
                    topped = _top_up(scenes, query, chunks, language)
                except Exception:
                    logger.warning(f"[video_script] video {video_id}: the top-up failed, the draft is kept as it is",
                                   exc_info=True)
                    top_up_failed = True
            trimmed = _TopUpResult()
            trim_failed = False
            if _needs_trim(scenes):
                # Optional too: a long script is kept, and the render's 8-minute check stops a video
                # that is still too long.
                try:
                    trimmed = _trim(scenes, query, chunks, language)
                except Exception:
                    logger.warning(f"[video_script] video {video_id}: shortening failed, the draft is kept as it is",
                                   exc_info=True)
                    trim_failed = True
        length = {"draft_chars": draft_chars, "after_top_up_chars": _total_chars(scenes),
                  "uncited_sentences_dropped": uncited, "top_up_uncited_sentences_dropped": topped.uncited_sentences,
                  "scenes_topped_up": topped.chosen, "scenes_lengthened": topped.changed, "chunks": len(chunks),
                  "top_up_failed": top_up_failed, "scenes_to_shorten": trimmed.chosen,
                  "scenes_shortened": trimmed.changed, "shorten_uncited_sentences_dropped": trimmed.uncited_sentences,
                  "shorten_failed": trim_failed, "final_chars": _total_chars(scenes)}

        for s in scenes:
            s.flags.extend(_invention_flags(s))
        verdicts = fact_check.check_items_against_sources(
            [(_items(s, language), [c.content for c in s.chunks()]) for s in scenes], video.model_alias, language)
        for s, item_flags in zip(scenes, verdicts, strict=True):
            s.flags.extend(flag for flag in item_flags if flag)
        if len(scenes) < MIN_SCENES:
            # Why it is short tells the lecturer what to do: sources missing suggests another focus.
            why = (f"{dropped} cảnh không trích được nguồn đã bị bỏ" if dropped
                   else "chỉ viết được từng ấy cảnh")
            scenes[0].flags.append(
                f"Lời thoại chỉ có {len(scenes)} cảnh, nên có {MIN_SCENES} đến {MAX_SCENES} cảnh. Lý do: {why}. "
                "Hãy thêm cảnh hoặc tạo lại video.")
        stored = [_stored(s, language) for s in scenes]

        if before_save is not None:
            before_save()
        video.scenes = stored
        video.status = MediaStatus.draft
        video.draft_version = 1
        video.error = None
        video.cost = {**(video.cost or {}), "script": {**_script_cost(spans, length), "seconds": round(time.perf_counter() - started, 1)}}
        video.served_models = list(served)
        db.commit()


# --- Revising the script at the lecturer's request ---

def run_video_script_step(job: Job) -> None:
    run_generation_step(job, "video_id", generate_video_script)
