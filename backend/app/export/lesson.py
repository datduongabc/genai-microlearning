"""A module as sanitized HTML pieces, shared by every way a module leaves the system: the Moodle
Book and Quiz (app/api/moodle.py) and the SCORM package (app/export/scorm.py)."""

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

import markdown
import nh3
from markdown.extensions import Extension
from markdown.inlinepatterns import InlineProcessor
from markdown.util import AtomicString

from app.generation.inline_citations import strip_markers
from app.generation.quiz_references import quiz_text_for_readers
from app.models import ComponentType, Module, ModuleComponent

# LLM output is untrusted content (a source document could carry a prompt
# injection payload trying to get a <script>/onerror= into generated text) --
# strip anything outside this allowlist before it's stored as raw HTML in
# Moodle (a Book chapter is FORMAT_HTML and quiz text is PARAM_RAW, both rendered unescaped).
_ALLOWED_TAGS = {"h1", "h2", "h3", "h4", "p", "ul", "ol", "li", "strong", "em", "b", "i", "br", "code", "pre", "blockquote"}

# A display formula may span lines, as cases or aligned do.
_MATH = (
    r"(?<!\\)(?:\$\$(?P<display>(?s:.+?))\$\$|(?<!\$)\$(?![\s$])(?P<inline>(?:\\.|[^$\\\n])+?)(?<!\s)\$(?![$\d])"
    r"|\\\((?P<native_inline>.+?)\\\)|\\\[(?P<native_display>(?s:.+?))\\\])"
)


def _moodle_tex(match: re.Match) -> str:
    """Moodle's MathJax filter reads \\(...\\) and \\[...\\], not the $...$ the model writes."""
    display = match["display"] or match["native_display"]
    return rf"\[{display}\]" if display else rf"\({match['inline'] or match['native_inline']}\)"


class _MoodleMath(InlineProcessor):
    def handleMatch(self, match: re.Match, data: str):
        span = ET.Element("span")
        span.text = AtomicString(_moodle_tex(match))
        return span, match.start(), match.end()


class _MoodleMathExtension(Extension):
    def extendMarkdown(self, md):
        # Code spans take precedence. Protect TeX from Markdown emphasis and backslash escapes.
        md.inlinePatterns.register(_MoodleMath(_MATH), "moodle_math", 185)


def clean_html(html_text: str) -> str:
    # Tags outside the list go, their text stays; <script> and <style> go with their content.
    return nh3.clean(html_text, tags=_ALLOWED_TAGS, attributes={}, link_rel=None)


def plain(text: str) -> str:
    """Text for a name or a chapter title, which Moodle shows as plain text: no tag survives."""
    return " ".join(nh3.clean(text or "", tags=set(), link_rel=None).split())


def find_component(module: Module, component_type: ComponentType) -> ModuleComponent | None:
    return next((c for c in module.components if c.type == component_type), None)


def html_list(items: list[str], *, ordered: bool = False, render=html.escape) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{render(item)}</li>" for item in items) + f"</{tag}>"


def text_html(value: str, *, moodle_math: bool = False) -> str:
    """Plain text as HTML: escaped, line breaks kept, and formulas in the delimiters Moodle's filter reads."""
    escaped = html.escape(value, quote=False)
    if moodle_math:
        # A break inside a formula is TeX whitespace; a <br> there would stop MathJax reading it.
        escaped = re.sub(_MATH, lambda m: _moodle_tex(m).replace("\n", " "), escaped)
    return escaped.replace("\n", "<br>")


def objective_html(module: Module, *, language: str = "vi") -> str:
    parts = [f"<p>{html.escape(module.learning_objective or '')}</p>"]
    if module.sub_objectives:
        lead = "After this lesson, you will be able to:" if language == "en" else "Sau bài này bạn sẽ:"
        parts.append(f"<p><strong>{lead}</strong></p>")
        parts.append(html_list([str(s) for s in module.sub_objectives]))
    return "".join(parts)


def build_book_chapters(module: Module, *, moodle_math: bool = False, language: str = "vi") -> list[dict]:
    """The module as short Book chapters: objective, content, one sub-chapter per slide under a
    "Slide" chapter, the examples. The explanations are left out on purpose: each explains the
    answer of one question, so it belongs to that question's feedback, not to the reading before it."""
    chapters: list[dict] = []
    english = language == "en"

    def add(title: str, body: str, fallback_title: str, subchapter: int = 0) -> None:
        chapters.append(
            {"title": plain(title) or fallback_title, "content": clean_html(body), "subchapter": subchapter}
        )

    if module.learning_objective:
        title = "Learning objective" if english else "Mục tiêu học tập"
        add(title, objective_html(module, language=language), title)

    content = find_component(module, ComponentType.content)
    text = strip_markers(content.content.get("markdown") or "") if content else ""
    if text.strip():
        extensions = [_MoodleMathExtension()] if moodle_math else []
        title = "Content" if english else "Nội dung"
        add(title, markdown.markdown(text, extensions=extensions), title)

    slides_component = find_component(module, ComponentType.slides)
    slides = (slides_component.content.get("slides") or []) if slides_component else []
    if slides:
        titles = [plain(s.get("title", "")) or f"Slide {n}" for n, s in enumerate(slides, start=1)]
        add("Slide", html_list(titles, ordered=True), "Slide")
        for n, (title, slide) in enumerate(zip(titles, slides, strict=True), start=1):
            bullets = [str(b) for b in slide.get("bullets", []) if str(b).strip()]
            add(title, html_list(bullets, render=lambda b: text_html(b, moodle_math=moodle_math)), f"Slide {n}", 1)

    example = find_component(module, ComponentType.example)
    examples = (example.content.get("examples") or []) if example else []
    if examples:
        title = "Examples" if english else "Ví dụ"
        label = "Example" if english else "Ví dụ"
        context = "Context" if english else "Bối cảnh"
        analysis = "Analysis" if english else "Phân tích"
        add(
            title,
            "".join(
                f"<h4>{label} {n}</h4>"
                f"<p><strong>{context}:</strong> {text_html(str(e.get('context', '')), moodle_math=moodle_math)}</p>"
                f"<p><strong>{analysis}:</strong><br>{text_html(str(e.get('analysis', '')), moodle_math=moodle_math)}</p>"
                for n, e in enumerate(examples, start=1)
            ),
            title,
        )
    return chapters


def explanations(module: Module, component_type: ComponentType) -> dict[int, str]:
    """Lời giải thích của từng câu theo vị trí, lấy từ thành phần Explanation: đó là bản giảng viên
    đã sửa, còn Question.explanation là bản lúc sinh."""
    component = find_component(module, ComponentType.explanation)
    items = (component.content.get("items") or []) if component else []
    return {
        int(item["position"]): str(item.get("explanation_text") or "").strip()
        for item in items
        if item.get("component") == component_type.value and "position" in item
    }


def reader_questions(
    component: ModuleComponent, explanations: dict[int, str] | None = None,
) -> Iterator[tuple[int, dict]]:
    """Yield questions with the teacher's edited explanation when available, otherwise the generated one."""
    explanations = explanations or {}
    for question in component.questions:
        stem, choices, explanation = quiz_text_for_readers(
            question.stem, question.choices.get("options", []),
            explanations.get(question.position) or question.explanation or "",
        )
        yield question.position, {
            "stem": stem, "choices": choices, "correct_index": int(question.answer_key), "explanation": explanation,
        }


def render_question(question: dict, *, moodle_math: bool = False) -> dict:
    return {
        "stem": text_html(question["stem"], moodle_math=moodle_math),
        "choices": [text_html(choice, moodle_math=moodle_math) for choice in question["choices"]],
        "correct_index": question["correct_index"],
        "explanation": text_html(question["explanation"], moodle_math=moodle_math),
    }


def build_questions(
    component: ModuleComponent, explanations: dict[int, str] | None = None, *, moodle_math: bool = False
) -> list[dict]:
    return [render_question(question, moodle_math=moodle_math) for _, question in reader_questions(component, explanations)]


def failing_questions(module: Module) -> list[str]:
    """Quiz/practice questions whose answer failed the quality gate and that have not been edited since, as
    "quiz 1". Each one's reason is shown under it on the module page, so a refusal names them only. A
    question that failed only on how it is written carries `blocking: False` and exports with a warning;
    one saved before that flag existed is still held back."""
    failing = []
    for component in module.components:
        if component.type not in (ComponentType.quiz, ComponentType.practice):
            continue
        positions = {q.position for q in component.questions}
        for position, q in enumerate(component.content.get("questions", [])):
            if position in positions and q.get("passed") is False and q.get("blocking", True):
                failing.append(f"{component.type.value} {position + 1}")
    return failing


def content_review_required(module: Module) -> str | None:
    content = find_component(module, ComponentType.content)
    if content is None or content.content.get("groundedness_reviewed") is True:
        return None
    for check in module.evaluations:
        if check.criterion == "content_groundedness_pass" and check.score == 0:
            detail = "Nội dung chưa đạt kiểm tra nguồn. Hãy đối chiếu tài liệu, rồi sửa Nội dung hoặc xác nhận giữ nguyên trước khi xuất."
            return f"{detail} {check.notes}" if check.notes else detail
    return None
