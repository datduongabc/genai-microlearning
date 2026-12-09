"""Read an isolated formula crop when the PDF text layer cannot reconstruct it."""

import re
import unicodedata

from app.config import settings
from app.llm.gateway import complete_with_image, using_model

PROMPT = (
    "Transcribe only the formula in this image. "
    "Return exactly one line of LaTeX between single dollar signs. "
    "If the formula is incomplete or unreadable, return an empty answer."
)

_MATH_WORDS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh", "arcsin", "arccos", "arctan",
    "lim", "log", "ln", "exp", "max", "min", "det", "gcd", "mod", "dx", "dy", "dz", "dt",
}
_WORD = re.compile(r"[^\W\d_]{2,}")
_FORMULA = re.compile(r"\$[^$\n]*[^$\s][^$\n]*\$")


def is_isolated_formula(text: str) -> bool:
    """Prose mixed into a math line cannot be safely separated using its line box."""
    return all(word in _MATH_WORDS for word in _WORD.findall(text))


def repair_formula(png: bytes) -> str | None:
    with using_model(settings.formula_vision_model):
        result = complete_with_image(PROMPT, png, temperature=0)
    result = unicodedata.normalize("NFC", (result or "").strip())
    result = re.sub(r"^```\w*\n|\n```$", "", result).strip()
    return result if _FORMULA.fullmatch(result) else None
