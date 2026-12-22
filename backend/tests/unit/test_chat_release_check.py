"""The gate on the chat's prompt and model, and the arithmetic of the check that opens it. No model is called."""

import asyncio
import json

from app.chat import service
from app.config import Settings
from scripts import chat_release_check as check

HOW = ("The chat's prompt or default model changed. Run scripts/chat_release_check.py (35 paid calls), read what "
       "changed, and accept it with --accept.")


def test_the_prompt_and_the_model_in_use_are_the_ones_of_the_accepted_baseline():
    baseline = json.loads(check.BASELINE.read_text(encoding="utf-8"))
    alias = Settings.model_fields["llm_model"].default

    assert baseline["prompt_version"] == service.PROMPT_VERSION, HOW
    assert baseline["alias"] == alias, HOW
    assert baseline["model"] == check.gateway_model(alias), HOW


def test_the_version_changes_with_the_instructions_and_with_how_a_prompt_is_built(monkeypatch):
    assert service._prompt_version() == service.PROMPT_VERSION
    monkeypatch.setattr(service, "_language_line", lambda language: "\n\nReply in rhyme.")
    built_differently = service._prompt_version()
    monkeypatch.undo()
    monkeypatch.setattr(service, "CHAT_STREAM_INSTRUCTION", service.CHAT_STREAM_INSTRUCTION + "!")

    assert len({service.PROMPT_VERSION, built_differently, service._prompt_version()}) == 3


def test_the_set_has_five_questions_a_subject_and_ten_that_its_passages_cannot_answer():
    cases = check.cases()

    assert len(cases) == 35
    assert sum(c["source"] is None for c in cases) == 10
    assert len({c["question"] for c in cases}) == 25


def _score(monkeypatch, reply) -> dict:
    async def model(prompt, system_instruction=None, **_):
        yield reply(prompt)

    monkeypatch.setattr(service, "stream_text", model)
    return check.score(asyncio.run(check.ask_all(check.cases())))


def test_a_model_that_refuses_everything_scores_only_on_the_questions_it_should_refuse(monkeypatch):
    now = _score(monkeypatch, lambda prompt: service.NOT_COVERED)

    assert now == {"answered": 0, "cited_source": 0, "refused": 10, "invented": 0}


def test_a_model_that_answers_anything_and_makes_up_sources_is_caught(monkeypatch):
    now = _score(monkeypatch, lambda prompt: "Đây là câu trả lời [S1]. Và một câu nữa [S99].")

    assert (now["answered"], now["refused"], now["invented"]) == (25, 0, 35)
    good = {"answered": 25, "cited_source": now["cited_source"], "refused": 10, "invented": 0}
    assert check.drops(good, now) == ["refused", "invented"]


def test_a_difference_within_chance_is_not_a_drop():
    before = {"answered": 25, "cited_source": 24, "refused": 10, "invented": 0}

    assert check.drops(before, {"answered": 23, "cited_source": 22, "refused": 8, "invented": 2}) == []
    assert check.drops(before, {**before, "answered": 22}) == ["answered"]
