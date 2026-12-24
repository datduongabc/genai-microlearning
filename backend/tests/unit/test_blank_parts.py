"""A model can answer with the right shape and nothing in it. DeepSeek did so on 2026-12-19: two examples with empty
strings were saved and the module was published to Moodle."""

import json
from types import SimpleNamespace

import litellm
import pytest

from app.generation.content import LessonText
from app.generation.example import ExampleOutput
from app.generation.quiz_graph import QuizQuestion
from app.generation.slides import SlidesOutput
from app.llm import gateway

EXAMPLE = {"context": "Tình huống", "analysis": "Bước 1: tách lớp"}
SLIDE = {"title": "Ba lớp", "bullets": ["Lớp dữ liệu"]}
QUESTION = {"common_misconceptions": ["a", "b", "c"], "stem": "Câu hỏi?", "reasoning": "Vì sao",
            "choices": ["1", "2", "3", "4"], "correct_index": 0, "explanation": "Giải thích"}

CASES = [
    (ExampleOutput, {"examples": [EXAMPLE, EXAMPLE | {"context": ""}]}, {"examples": [EXAMPLE, EXAMPLE]}),
    (ExampleOutput, {"examples": [EXAMPLE, EXAMPLE | {"analysis": " \n"}]}, {"examples": [EXAMPLE, EXAMPLE]}),
    (SlidesOutput, {"slides": [SLIDE, SLIDE | {"title": " "}]}, {"slides": [SLIDE, SLIDE]}),
    (SlidesOutput, {"slides": [SLIDE, SLIDE | {"bullets": [""]}]}, {"slides": [SLIDE, SLIDE]}),
    (LessonText, {"content": "\n"}, {"content": "## Bài học"}),
    (QuizQuestion, QUESTION | {"explanation": ""}, QUESTION),
]


def _replies(monkeypatch, *bodies):
    left = [json.dumps(body) for body in bodies]
    monkeypatch.setattr(litellm, "completion", lambda **_: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=left.pop(0)), finish_reason="stop")]))
    return left


@pytest.mark.parametrize(("schema", "blank", "written"), CASES)
def test_a_blank_part_is_asked_for_again(monkeypatch, schema, blank, written):
    left = _replies(monkeypatch, blank, written)

    assert gateway.complete_structured("viết", schema) == schema.model_validate(written)
    assert left == []


def test_a_part_that_stays_blank_fails_instead_of_being_saved(monkeypatch):
    _replies(monkeypatch, *[CASES[0][1]] * (gateway.MALFORMED_REPLY_RETRIES + 1))

    with pytest.raises(ValueError, match=gateway.UNUSABLE_REPLY_MESSAGE[:20]):
        gateway.complete_structured("viết", ExampleOutput)
