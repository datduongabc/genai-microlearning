"""Server-owned source maps and citations derived from the saved Content markers."""

import re

from pydantic import BaseModel

from app.generation.common import source_id
from app.generation.quiz_references import prose_matches, replace_in_prose
from app.models import Chunk

MARKER = re.compile(r"\[(S[0-9]+)\]")
CITATION_LIKE = re.compile(r"\[\s*S[0-9]+[^\]]*\]", re.IGNORECASE)
MARKER_GROUP = re.compile(r"\[S[0-9]+\](?:[ \t]*\[S[0-9]+\])*")


_SENTENCE_BREAK = re.compile(
    r"""(?<=[.!?。！？])(?P<closing>['"’”»*_~)]*)(?:[^\S\n]+(?=\S)|(?=[\[【])|(?=[A-Z][a-z]))"""
    r"|(?<=[。！？!?])(?=[^\W\d_])"
)
_ABBREVIATION = re.compile(r"\b(?:figs?|eqs?|refs?|nos?|e\.g|i\.e|dr|mr|mrs|prof|vs)\.$", re.IGNORECASE)


# The initials of a name ("C. Mác", "V.I. Lênin", "Ph. Ăngghen") end no sentence: one capital letter, or a
# Vietnamese two-letter initial, with a capitalised word after it. A sentence that does end on a capital letter
# is joined to the next one, which costs a citation less than cutting a name in two.
_INITIAL = re.compile(r"(?:^|\W)(?P<initial>[^\W\d_]|Ph|Th|Tr|Ch|Gi|Kh|Ng|Nh)\.$")


def _initial(value: str, match: re.Match) -> bool:
    initial = _INITIAL.search(value[:match.start()])
    following = value[match.end():match.end() + 1]
    return bool(initial and initial["initial"][0].isupper() and following.isupper())


# The number of a list item ("1. Make ...") is part of the item, not a sentence of its own.
_LIST_NUMBER = re.compile(r"(?:^|\n)[ \t]*[0-9]{1,3}\.$")


def _quoted(before: str) -> bool:
    """Inside “...”: a question quoted in a sentence ("nêu câu hỏi “Thế nào là ...?” bên cạnh") does not end it."""
    return before.count("“") > before.count("”")


def sentence_breaks(value: str):
    return (m for m in prose_matches(_SENTENCE_BREAK, value)
            if not _ABBREVIATION.search(value[:m.start()]) and not _initial(value, m)
            and not _LIST_NUMBER.search(value[:m.start()]) and not _quoted(value[:m.start()]))


def has_markers(value: str) -> bool:
    return next(prose_matches(MARKER, value), None) is not None


def replace_markers(value: str, replacement) -> str:
    return replace_in_prose(MARKER, value, replacement)


def strip_markers(value: str) -> str:
    return replace_in_prose(re.compile(rf"[ \t]*{MARKER_GROUP.pattern}"), value, lambda _: "")


class CitationSource(BaseModel):
    chunk_id: str
    locator: str


class InlineCitation(CitationSource):
    source_id: str
    claim: str
    start: int
    end: int
    marker_start: int
    marker_end: int


def prompt_source_map(chunks: list[Chunk]) -> dict[str, CitationSource]:
    return {source_id(i): CitationSource(chunk_id=str(c.id), locator=c.source_ref or "")
            for i, c in enumerate(chunks)}


def unknown_source_codes(markdown: str, source_map: dict) -> list[str]:
    unknown = []
    for candidate in prose_matches(CITATION_LIKE, markdown):
        marker = MARKER.fullmatch(candidate[0])
        code = marker[1] if marker else candidate[0]
        if marker is None or code not in source_map:
            unknown.append(code)
    return list(dict.fromkeys(unknown))


def derive_citations(markdown: str, source_map: dict) -> list[InlineCitation]:
    """Each marker group cites the preceding sentence on its line, or the bullet fragment.

    Codes are reserved literal markers, case-sensitive, one code per pair of brackets.
    Adjacent codes share a span; an uncited earlier sentence is never silently included.
    Character spans are offsets into the saved Markdown, not a model's copied claim text.
    """
    unknown = unknown_source_codes(markdown, source_map)
    if unknown:
        raise ValueError(f"Content cites unknown source IDs: {', '.join(unknown)}")
    citations = []
    previous_end = 0
    for group in prose_matches(MARKER_GROUP, markdown):
        start = max(previous_end, markdown.rfind("\n", 0, group.start()) + 1)
        prefix = markdown[start:group.start()].rstrip()
        # Keep the last sentence only. A trailing full stop belongs to that sentence.
        boundaries = list(sentence_breaks(prefix))
        if boundaries:
            start += boundaries[-1].end()
            prefix = markdown[start:group.start()].rstrip()
        decoration = re.match(r"\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)?", prefix)
        start += decoration.end()
        end = start + len(markdown[start:group.start()].rstrip())
        claim = markdown[start:end]
        if not claim.strip():
            raise ValueError("Citation marker must follow a sentence or bullet")
        for marker in MARKER.finditer(markdown, group.start(), group.end()):
            source = CitationSource.model_validate(source_map[marker[1]])
            citations.append(InlineCitation(**source.model_dump(), source_id=marker[1], claim=claim,
                                           start=start, end=end, marker_start=marker.start(), marker_end=marker.end()))
        previous_end = group.end()
    return citations


def citation_content(markdown: str, source_map: dict) -> dict:
    citations = derive_citations(markdown, source_map)
    return {"markdown": markdown,
            "source_map": {key: CitationSource.model_validate(value).model_dump() for key, value in source_map.items()},
            "inline_citations": [c.model_dump() for c in citations],
            "source_locators": list(dict.fromkeys(c.locator for c in citations if c.locator))}
