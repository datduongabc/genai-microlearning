"""One scene of a narrated video as it is stored, the lengths a video keeps to, and the text of a scene made ready
for the voice, the picture, the formula renderer and the diagram."""

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

# About 4 minutes: microlearning keeps a video short, and 5 minutes read as long to the lecturers.
TARGET_SECONDS = 240
MAX_SECONDS = 480
# Measured on the three voices, in Vietnamese and in English.
CHARS_PER_SECOND = 15
MAX_ILLUSTRATIONS = 5
MIN_SCENES = 6
MAX_SCENES = 9
# Asked for: about 480 characters a content scene, so 6 or 7 of them, with a short title and summary
# scene, make the 3,600 of 4 minutes. Models write the low end of a range (asked for 8 to 10, the live
# run got 8), so the range is narrow. MIN_SCENES stays what a script is flagged under.
ASKED_SCENES = (8, 9)
NARRATION_MIN_CHARS = 420
NARRATION_MAX_CHARS = 550
NARRATION_TARGET_CHARS = 480
# A model keeps a count of sentences far better than a count of characters: the live run's scenes
# were asked for 420 to 550 characters and came out at 2 or 3 sentences, 211 to 331 characters.
NARRATION_SENTENCES = (5, 7)
# An opening or a recap read at a content scene's length was 30 seconds over a slide with a title on
# it; one to three sentences is what a lecturer says there.
FRAMING_KINDS = ("title", "summary")
FRAMING_SENTENCES = (1, 3)
FRAMING_MAX_CHARS = 250
TARGET_CHARS = TARGET_SECONDS * CHARS_PER_SECOND
# The least the model is asked for, and below it the script is topped up: 3,100 characters read at
# the 15.9 a second of live run 2 is 3:15, and the top of the range, 4,100, is 4:18.
MIN_CHARS = TARGET_CHARS - 500
# The most, and above it the script is shortened: 4,100 characters is 4:18 at 15.9 a second. The first
# 4-minute run (GPT-6 Luna) wrote five sentences of about 380 characters a scene, 13,060 in all: 14.5
# minutes, which the 8-minute cap then refused to render.
MAX_CHARS = TARGET_CHARS + 500
# A scene over this is shortened: a little room over what it is asked for, so one rich scene stays.
NARRATION_TRIM_CHARS = NARRATION_MAX_CHARS + 150
FRAMING_TRIM_CHARS = FRAMING_MAX_CHARS + 100
SENTENCE_MAX_WORDS = 25
MIN_BULLETS, MAX_BULLETS = 2, 4

# "text" is a slide of bullets alone. Scripts made before it existed used "summary" for that, which
# is why a stored summary scene may sit in the middle of a video.
SceneKind = Literal["title", "text", "illustration", "diagram", "formula", "code", "table", "summary"]


class Scene(BaseModel):
    """One stored scene. `Video.scenes` holds these as plain dicts (`model_dump`).

    `narration` holds one sentence per line, and `narration_citations[i]` the chunk ids line i is
    taken from, as `bullet_citations[i]` does for `bullets[i]`: the spec keeps sources per sentence
    and per bullet, so that an edited sentence without one can be shown as such. `citations` is
    every chunk the scene cites. The media keys start empty and are filled when the slide is drawn
    and the voice is made."""

    kind: SceneKind
    title: str
    bullets: list[str]
    formula: str | None = None
    code: str | None = None
    table: list[list[str]] | None = None
    diagram: str | None = None
    image_prompt: str | None = None
    narration: str
    citations: list[str]
    bullet_citations: list[list[str]] = Field(default_factory=list)
    narration_citations: list[list[str]] = Field(default_factory=list)
    author: Literal["model", "lecturer"] = "model"
    flags: list[str] = Field(default_factory=list)
    image_key: str | None = None
    image_prompt_used: str | None = None
    voice_key: str | None = None
    voice_text_used: str | None = None
    # The voice model that read it: another voice for the video means every scene is read again.
    voice_alias_used: str | None = None


# What the model returns. Sources sit on each bullet and each sentence, so that one without a
# source can be removed alone, not the whole scene.


_SAID = {
    "vi": {"frac": "{} phần {}", "sqrt": "căn {}", "power": " mũ {}", "le": "nhỏ hơn hoặc bằng",
           "ge": "lớn hơn hoặc bằng", "ne": "khác", "times": "nhân", "approx": "xấp xỉ", "to": "đến",
           "sum": "tổng", "infty": "vô cùng", "lt": "nhỏ hơn", "gt": "lớn hơn"},
    "en": {"frac": "{} over {}", "sqrt": "square root of {}", "power": " to the power of {}",
           "le": "less than or equal to", "ge": "greater than or equal to", "ne": "not equal to", "times": "times",
           "approx": "approximately", "to": "to", "sum": "sum of", "infty": "infinity", "lt": "less than",
           "gt": "greater than"},
}
_SYMBOL_COMMANDS = {"le": "le", "leq": "le", "ge": "ge", "geq": "ge", "ne": "ne", "neq": "ne", "times": "times",
                    "cdot": "times", "approx": "approx", "to": "to", "rightarrow": "to", "sum": "sum", "infty": "infty",
                    "lt": "lt", "gt": "gt"}
# Commands whose argument is said as it is: they only change how it looks.
_TEXT_COMMANDS = "text|textbf|textit|mathrm|mathbf|mathit|mathbb|mathcal|operatorname"
# Any other command is said by its name, which is how Greek letters (\alpha) and functions (\log)
# are read; these are layout or ellipses instead.
_LAYOUT_COMMANDS = {"left": " ", "right": " ", "quad": " ", "qquad": " ", "dots": "...", "ldots": "...",
                    "cdots": "...", "vdots": "...", "ddots": "..."}
_LETTER = r"[^\W_]"


_MARKER = re.compile(r"\[\s*S\d+\s*\]", re.IGNORECASE)


def _blank(value: str | None) -> bool:
    return value is None or not value.strip()


def _subscripts_joined(text: str) -> str:
    """P_1 and P_{1} are shown as P1 on the slide, so that is how they are said and drawn. A longer
    subscript is a word of its own: T_{wait} is "T wait", time_quantum is "time quantum"."""
    def join(m: re.Match) -> str:
        sub = m[1] if m[1] is not None else m[2]
        return sub if re.fullmatch(r"\d+|[^\W_]", sub.strip()) else f" {sub.strip()}"
    return re.sub(rf"(?<={_LETTER})_(?:\{{([^{{}}]*)\}}|({_LETTER}+))", join, text)


def normalize_narration(text: str, language: str = "vi") -> str:
    """The narration as the voice must receive it: no LaTeX, `$`, `\\` or `_`, which a voice reads
    out as symbols or skips. The prompt asks for symbols in words; this catches what slips through.
    Lines are kept, since each holds one sentence."""
    said = _SAID.get(language, _SAID["en"])
    lines = []
    for line in text.split("\n"):
        line = _MARKER.sub("", line)
        # Innermost group first, so the parts of a fraction are read before the fraction itself:
        # \frac{P_{1}}{2} needs its subscript joined before the fraction pattern can match it.
        while True:
            replaced = re.sub(rf"\\(?:{_TEXT_COMMANDS})\s*\{{([^{{}}]*)\}}", r"\1", line)
            replaced = re.sub(r"\^\s*\{([^{}]*)\}|\^\s*(\w)",
                              lambda m: said["power"].format((m[1] if m[1] is not None else m[2]).strip()), replaced)
            replaced = _subscripts_joined(replaced)
            replaced = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
                              lambda m: said["frac"].format(m[1].strip(), m[2].strip()), replaced)
            replaced = re.sub(r"\\sqrt\s*\{([^{}]*)\}", lambda m: said["sqrt"].format(m[1].strip()), replaced)
            if replaced == line:
                break
            line = replaced
        # Spacing commands (\, \; \quad) are layout, not words.
        line = re.sub(r"\\[,;:! ]", " ", line)
        line = re.sub(r"\\([A-Za-z]+)", lambda m: f" {said[_SYMBOL_COMMANDS[m[1]]]} " if m[1] in _SYMBOL_COMMANDS
                      else _LAYOUT_COMMANDS.get(m[1], f" {m[1]} "), line)
        line = re.sub(r"[_$\\{}]", " ", line)
        line = re.sub(r"[ \t]+", " ", line)
        line = re.sub(r" +([.,;:!?)])", r"\1", line)
        line = re.sub(r"\( +", "(", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


_FENCE = re.compile(r"^\s*```[\w-]*\s*\n?|\n?\s*```\s*$")


_NUMBER_LIST = re.compile(r"^\s*(?:bar|line)\b[^\[]*\[([^\]]*)\]", re.MULTILINE)


_GANTT_TIME = re.compile(r"\d+(?:\.\d+)?|[^\W\d][\w-]*|after\b.*")


def _plain_number_times(lines: list[str]) -> bool:
    """Whether every task's start and end is a plain number (the rest being tags, ids or "after")."""
    values = [v.strip() for line in lines
              if ":" in line and not re.match(r"\s*(title|acc\w+|%%)", line)
              for v in line.split(":", 1)[1].split(",")]
    return any(re.fullmatch(r"\d+(?:\.\d+)?", v) for v in values) and all(_GANTT_TIME.fullmatch(v) for v in values)


def diagram_as_drawn(code: str) -> str:
    """The Mermaid code as the slide draws it: without the Markdown fence a model wraps it in; a
    gantt of plain numbers on a millisecond axis printed as numbers, since Mermaid reads them as
    dates in 1970 otherwise (and with dateFormat X it put every task after the first at 0); and a
    chart's value axis from 0, which Mermaid starts at the smallest value, so 6.8 against 8.1
    looked like nothing against a lot."""
    code = _FENCE.sub("", code.strip()).strip()
    lines = code.split("\n")
    kind = lines[0].strip()
    if kind == "gantt":
        formats = {m[1]: m[2].strip() for line in lines if (m := re.match(r"\s*(dateFormat|axisFormat)\b(.*)", line))}
        date_format = formats.get("dateFormat")
        if date_format not in ("x", "X") and (date_format or not _plain_number_times(lines[1:])):
            if "axisFormat" in formats or date_format not in (None, "YYYY-MM-DD"):
                return code  # real dates, as written
            # Mermaid's default axis prints a full YYYY-MM-DD every few days, overlapping on a slide.
            return "\n".join([lines[0], "  axisFormat %d/%m", *lines[1:]])
        kept = [line for line in lines[1:] if not re.match(r"\s*(dateFormat|axisFormat)\b", line)]
        return "\n".join(["gantt", "  dateFormat x", "  axisFormat %Q", *kept])
    if kind == "xychart-beta":
        try:
            values = [float(v) for m in _NUMBER_LIST.finditer(code) for v in m[1].split(",") if v.strip()]
        except ValueError:
            return code
        if not values or min(values) < 0 or any(re.match(r"\s*y-axis\b.*-->", line) for line in lines):
            return code
        top = f"{max(values):g}"
        kept = [line for line in lines[1:] if not re.match(r"\s*y-axis\b", line)]
        title = next((m[1] for line in lines if (m := re.match(r'\s*y-axis\s+("[^"]*")', line))), "")
        axis = f"  y-axis {title} 0 --> {top}" if title else f"  y-axis 0 --> {top}"
        return "\n".join([lines[0], axis, *kept])
    return code


def labels_as_shown(image_prompt: str) -> str:
    """The image model draws a label as it is written, so "P_1" would be drawn with its underscore."""
    return re.sub(r"[ \t]+", " ", _subscripts_joined(image_prompt.replace("$", ""))).strip()


_FORMULA_TOKEN = re.compile(
    # The group after \begin{array} is a column spec such as {llll}, not a word.
    rf"(?P<keep>\\begin\s*\{{[^{{}}]*\}}(?:\s*\{{[^{{}}]*\}})?|\\(?:{_TEXT_COMMANDS}|end)\s*\{{[^{{}}]*\}}|\\[A-Za-z]+)"
    r"|(?P<words>[^\W\d_]+(?:\\ [^\W\d_]+)+|[^\W\d_]{4,})"
)


def text_words_in_formula(formula: str) -> str:
    """Words in a formula are set in \\text{}, or LaTeX prints each letter in italics as a variable.
    Words a model joined with "\\ " become one \\text{}; a bare word of four letters or more is a
    word, not a product of variables. Commands and what is already in \\text{} are left alone."""
    def fix(m: re.Match) -> str:
        if m["keep"]:
            return m["keep"]
        return "\\text{" + m["words"].replace("\\ ", " ") + "}"
    return _FORMULA_TOKEN.sub(fix, formula)


# --- Length and readiness ---

def _as_scene(scene: Scene | dict) -> Scene:
    return scene if isinstance(scene, Scene) else Scene.model_validate(scene)


def estimated_seconds(scenes: Sequence[Scene | dict]) -> float:
    return sum(len(_as_scene(s).narration) for s in scenes) / CHARS_PER_SECOND


def prepare_for_render(scenes: Sequence[Scene | dict]) -> list[str]:
    """What stops the script from being rendered, for the lecturer to fix. Fact check flags are not
    among them: they are for the lecturer to read, and the lecturer decides."""
    parsed = [_as_scene(s) for s in scenes]
    if not parsed:
        return ["Video chưa có cảnh nào"]
    problems = []
    seconds = estimated_seconds(parsed)
    if seconds > MAX_SECONDS:
        minutes = f"{seconds / 60:.1f}".replace(".", ",")
        problems.append(f"Video ước tính {minutes} phút, quá giới hạn {MAX_SECONDS // 60} phút: hãy rút ngắn lời thoại")
    for number, s in enumerate(parsed, 1):
        if not s.narration.strip():
            problems.append(f"Cảnh {number}: chưa có lời thoại")
        if s.kind == "illustration" and not _blank(s.image_prompt) and s.image_key is None:
            problems.append(f"Cảnh {number}: chưa vẽ hình minh họa")
    return problems


# --- The job ---
