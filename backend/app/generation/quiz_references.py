"""Question-local source codes are useful during generation and have no meaning to a learner."""

import re

_ID = r"\bS[1-5]\b"
_IDS = rf"{_ID}(?:\s*(?:(?i:và|and|or|hoặc)\b|[,;/\u2013\u2014-])\s*{_ID})*"
_BRACKETED = r"\[\s*(?i:S)[0-9]+(?:\s*[,;]\s*(?i:S)[0-9]+)*\s*\]"
_ASIDE = re.compile(rf"[ \t]*(?:(?<!\w)\(\s*{_IDS}\s*\)|(?:{_BRACKETED}[ \t]*)+)")
_ATTRIBUTION = re.compile(rf"\b(?i:theo|according to)\s+{_IDS},[ \t]*(?P<next>\w)")
_REFERENCE = re.compile(rf"(?P<explicit>\b(?i:đoạn nguồn|nguồn|(?:the )?source(?: chunk)?)\s+)?{_IDS}")
_BEFORE_LABEL = re.compile(
    r"\b(?:theo|trong|ở|dựa vào|(?:phù hợp|trái) với|according to|based on|as (?:described|stated) in)\s*$", re.IGNORECASE,
)
_AFTER_LABEL = re.compile(
    r"\s+(?:(?:trình bày|mô tả|nói|nêu|xác nhận|xác định|phân biệt|liệt kê|minh họa|đặt|xem|gắn|xếp|đề cập|liên hệ|dùng|quy định)\b"
    r"|(?:describes?|states?|notes?|lists?|mentions?|explains?|shows?)\b)", re.IGNORECASE,
)
_CODE_OR_MATH = re.compile(
    r"(?m)^ {0,3}~~~+[^\n]*\n[\s\S]*?^ {0,3}~~~+[ \t]*(?=\n|$)"
    r"|(?<![`\\])(?P<backticks>`+)(?!`)[\s\S]+?(?<!`)(?P=backticks)(?!`)"
    r"|(?<!\\)\$\$[\s\S]+?\$\$|(?<![\$\\])\$(?!\$)[^$\n]+\$"
    r"|\\\([^\n]+?\\\)|\\\[[\s\S]+?\\\]"
)
_VIETNAMESE = re.compile(
    r"[ăâđêôơưàáạảãằắặẳẵầấậẩẫèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]", re.IGNORECASE,
)


_OPENER = re.compile(r"\\\[|\\\(|\$\$|^ {0,3}~~~|`", re.MULTILINE)


def open_span_start(value: str) -> int | None:
    """Where a code or math span opens that has not closed yet, as in a reply still arriving; None if all closed."""
    protected = [m.span() for m in _CODE_OR_MATH.finditer(value)]
    return next((m.start() for m in _OPENER.finditer(value)
                 if not any(start <= m.start() < end for start, end in protected)), None)


def prose_matches(pattern: re.Pattern, value: str):
    protected = [m.span() for m in _CODE_OR_MATH.finditer(value)]
    return (m for m in pattern.finditer(value) if not any(m.start() < end and m.end() > start for start, end in protected))


def _bare_source(match: re.Match, value: str) -> bool:
    return bool(match["explicit"] or _BEFORE_LABEL.search(value[:match.start()]) or _AFTER_LABEL.match(value[match.end():]))


def has_quiz_reference(value: str) -> bool:
    """Keep symbols in formulas, code, and ordinary identifiers such as a state named S1."""
    return next(prose_matches(_ASIDE, value), None) is not None or any(
        _bare_source(m, value) for m in prose_matches(_REFERENCE, value)
    )


def replace_in_prose(pattern: re.Pattern, value: str, replacement) -> str:
    parts = []
    end = 0
    for match in prose_matches(pattern, value):
        parts.extend([value[end:match.start()], replacement(match)])
        end = match.end()
    return "".join([*parts, value[end:]])


def strip_quiz_asides(value: str) -> str:
    """Remove bracketed citations without interpreting bare state names as sources."""
    return replace_in_prose(_ASIDE, value, lambda m: " " if m.start() and value[m.end():m.end() + 1].isalnum() else "")


def clean_quiz_text(value: str, *, vietnamese: bool) -> str:
    """Hide internal codes in old questions while retaining the words around them."""
    if not has_quiz_reference(value):
        return value
    value = strip_quiz_asides(value)

    def sentence_start(offset: int) -> bool:
        prefix = value[:offset].rstrip().rstrip('“"«').rstrip()
        return not prefix or prefix[-1] in ".!?"

    # Attribution without a referent adds no information to the sentence.
    value = replace_in_prose(
        _ATTRIBUTION, value, lambda m: m["next"].upper() if sentence_start(m.start()) else m["next"],
    )

    def use_source(match: re.Match) -> str:
        if not _bare_source(match, value):
            return match[0]
        source = "tài liệu" if vietnamese else "the source material"
        # A detached source code can be the subject of the sentence, including quoted options.
        return source[0].upper() + source[1:] if sentence_start(match.start()) else source

    return replace_in_prose(_REFERENCE, value, use_source).strip()


def quiz_text_for_readers(stem: str, choices: list[str], explanation: str) -> tuple[str, list[str], str]:
    vietnamese = any(_VIETNAMESE.search(value) for value in (stem, *choices, explanation))
    return (
        clean_quiz_text(stem, vietnamese=vietnamese),
        [clean_quiz_text(choice, vietnamese=vietnamese) for choice in choices],
        clean_quiz_text(explanation, vietnamese=vietnamese),
    )
