"""Check the saved, editable version. Research packets preserve the initial AI draft instead."""
import json
import re

from pydantic import BaseModel, ConfigDict

from app.citations import citation_label
from app.generation.fact_check import alias_family
from app.generation.inline_citations import strip_markers
from app.generation.quiz_references import replace_in_prose, strip_quiz_asides
from app.generation.review_units import PROMPT, units, validate
from app.llm.gateway import REQUEST_TIMEOUT_SECONDS, complete_structured, using_model
from app.models import Module


class Verdict(BaseModel):
    model_config = ConfigDict(strict=True)
    id: int
    ok: bool
    source: int
    reason: str


class Review(BaseModel):
    items: list[Verdict]


# Review passages have fresh positions. Only remove explicit attributions in prose,
# even when a larger source set used identifiers beyond the usual S1 through S5.
_ATTRIBUTION = re.compile(r"(?i:\b(?:theo (?:nguồn )?|according to (?:source )?))S[0-9]+,[ \t]*(?P<next>\w)")


def review_text(text: str) -> str:
    cleaned = replace_in_prose(_ATTRIBUTION, text, lambda m: (
        m["next"].upper() if not text[:m.start()].strip() and text[m.end():m.end()+1].isalpha() else m["next"]))
    return strip_quiz_asides(cleaned).strip()


def current_targets(module: Module):
    parts = {component.type.value: component for component in module.components}
    explanations = {(item["component"], item["position"]): item.get("explanation_text")
                    for item in (parts["explanation"].content.get("items", []) if "explanation" in parts else [])}

    def questions(kind):
        if kind not in parts:
            return []
        rows = []
        for q in sorted(parts[kind].questions, key=lambda q: q.position):
            explanation = explanations.get((kind, q.position)) or q.explanation or ""
            rows.append({"stem": q.stem, "choices": q.choices["options"], "correct_index": int(q.answer_key),
                         "explanation": review_text(explanation)})
        return rows

    practice = questions("practice")
    packet = {
        "content_markdown": strip_markers(parts["content"].content.get("markdown", "")) if "content" in parts else "",
        "examples": parts["example"].content.get("examples", []) if "example" in parts else [],
        "quiz": questions("quiz"), "practice": practice[0] if practice else None,
    }
    return [(name, target) for name, target in units(packet, controls=False) if target.get("explanation") != ""]


def check(targets, chunks, filename, generator):
    payload = {"sources": dict(enumerate((c.content for c in chunks), 1)),
               "targets": dict(enumerate((t for _, t in targets), 1))}
    judge = "gemini-flash" if alias_family(generator) == "anthropic" else "claude-fast"
    with using_model(judge):
        reply = complete_structured(json.dumps(payload, ensure_ascii=False), Review, timeout=REQUEST_TIMEOUT_SECONDS,
                                    system_instruction=PROMPT, temperature=0, extra_body={"disable_fallbacks": True})
    verdicts = validate(reply.model_dump(), payload)
    items = []
    for (name, target), v in zip(targets, verdicts, strict=True):
        source = None
        if v["source"]:
            chunk = chunks[v["source"] - 1]
            source = {"label": citation_label(filename, chunk.source_ref) if chunk.source_ref else filename,
                      "text": chunk.content, "number": chunk.chunk_index + 1}
        context = target.get("context", "")
        if isinstance(context, dict):
            context = context["stem"] + ("\n" + context["selected"] if "selected" in context else "")
        items.append({"name": name, "context": context, "text": next(t for k, t in target.items() if k != "context"),
                      "ok": v["ok"], "reason": v["reason"], "source": source})
    return items
