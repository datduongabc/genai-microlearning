"""The page a lecturer gets for the authoring part of a study: what to write, or edit, and a timer.

One self-contained file, because the lecturers are invited by email, work over several sittings and may
have no account. Its answer carries the times analyze_three_arms.py reads and, for a module the lecturer
wrote, the content the admin adds to the pair."""
import json
from pathlib import Path
from typing import Literal

from app.generation.study_packets import module_packet
from app.models import Module

TEMPLATE = Path(__file__).with_name("authoring_form.html")


def render_form(module: Module, sources: list[str], mode: Literal["author", "review"]) -> str:
    # Only its shape is shown to the author: never the generated text itself.
    packet = module_packet(module, sources)
    brief = {
        "mode": mode, "pair_id": str(module.id), "topic": packet.topic, "bloom_level": packet.bloom_level,
        "learning_objective": packet.learning_objective, "sub_objectives": packet.sub_objectives,
        # Both versions are to have the same parts, or raters could tell them apart by their length.
        "slides": max(1, len(packet.slides)), "examples": max(1, len(packet.examples)),
        "questions": len(packet.quiz), "choices": max(len(q.choices) for q in packet.quiz), "sources": sources,
        # The wait before there was anything to edit, for the elapsed time of the version made with the system.
        "generation_seconds": (module.generation_timings or {}).get("total_seconds") if mode == "review" else None,
    }
    data = json.dumps(brief, ensure_ascii=False).replace("<", "\\u003c")
    return TEMPLATE.read_text(encoding="utf-8").replace("__BRIEF__", data)
