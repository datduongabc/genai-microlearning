import json
import uuid
from types import SimpleNamespace as Obj

import pytest
from fastapi.testclient import TestClient

from app.api import module_editing as modules
from app.api.deps import get_current_user
from app.db import get_db
from app.generation import module_review
from app.main import app
from app.models import ComponentType
from scripts.module_statistics import agreement, paired


def test_kappa_known_and_undefined():
    result = agreement([(0, 0)] * 3 + [(0, 1), (1, 0)] + [(1, 1)] * 3)
    assert result == {"matrix": [[3, 1], [1, 3]], "agreement": .75, "kappa": .5}
    assert agreement([(True, True)])["kappa"] is None


def test_bootstrap_weights_topics_equally():
    rows = {("a", "rag_llm", i): {"judge": True} for i in range(10)}
    rows["a", "llm_no_rag", 0] = {"judge": False}
    rows["b", "rag_llm", 0] = {"judge": False}
    rows["b", "llm_no_rag", 0] = {"judge": True}
    assert paired(rows, "judge", [[0, 0], [1, 1]]) == {
        "rag": .5, "no_rag": .5, "difference": 0, "ci95": [-1, 1]}


def test_saved_question_and_explanation_instead_of_ai_original():
    question = Obj(stem="Question", choices={"options": ["A", "B"]}, answer_key="1", position=0, explanation="Old")
    quiz = Obj(type=ComponentType.quiz, content={"ai_original": {}}, questions=[question])
    explanation = Obj(type=ComponentType.explanation, content={"items": [
        {"component": "quiz", "position": 0, "explanation_text": "New"}]})
    targets = dict(module_review.current_targets(Obj(components=[quiz, explanation])))
    assert set(targets) == {"quiz.1.answer", "quiz.1.explanation"}
    assert targets["quiz.1.answer"]["answer"] == "B"
    assert targets["quiz.1.explanation"]["explanation"] == "New"


@pytest.fixture
def review_client(monkeypatch):
    component = Obj(type=ComponentType.content, id=uuid.uuid4(), version=2,
                    content={"markdown": "Saved [S1]", "ai_original": {"markdown": "Old"}})
    module = Obj(id=uuid.uuid4(), components=[component], course=Obj(), document=Obj(filename="lesson.pdf"))
    db = Obj(get=lambda *args, **kwargs: module, expire_on_commit=True, commit=lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: Obj())
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setattr("app.api.modules.is_course_author", lambda *_: True)
    monkeypatch.setattr(modules, "is_control", lambda *_: False)
    monkeypatch.setattr(modules, "generation_payload_of", lambda *_: {"model_alias": "gemini-fast"})
    monkeypatch.setattr(modules, "reserve_evidence_check", lambda *_: None)
    monkeypatch.setattr(modules, "reference_size", lambda *_: (1, 6))
    monkeypatch.setattr(modules, "reference_scope_chunks", lambda *_: [
        Obj(content="Source", chunk_index=9, source_ref=None)])
    return TestClient(app), f"/modules/{module.id}/review", {str(component.id): 2}


def test_review_current_version_and_evidence(review_client, monkeypatch):
    client, url, versions = review_client

    def fake(prompt, schema, **kwargs):
        assert json.loads(prompt)["targets"] == {"1": {"claim": "Saved"}}
        assert kwargs["extra_body"]["disable_fallbacks"]
        return schema(items=[{"id": 1, "ok": False, "reason": "Conflict", "source": 1}])

    monkeypatch.setattr(module_review, "complete_structured", fake)
    response = client.post(url, json=versions)
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["source"] == {"number": 10, "text": "Source", "label": "lesson.pdf"}
    assert client.post(url, json={}).status_code == 409
    monkeypatch.setattr(modules, "is_control", lambda *_: True)
    assert client.post(url, json=versions).status_code == 422
    monkeypatch.setattr("app.api.modules.is_course_author", lambda *_: False)
    assert client.post(url, json=versions).status_code == 404


def test_review_rejects_wrong_source_and_missing_document(review_client, monkeypatch):
    client, url, versions = review_client
    monkeypatch.setattr(module_review, "complete_structured", lambda _, schema, **kwargs:
                        schema(items=[{"id": 1, "ok": True, "reason": "Invalid", "source": 2}]))
    assert client.post(url, json=versions).status_code == 502
    monkeypatch.setattr(modules, "reference_scope_chunks", lambda *_: [])
    assert client.post(url, json=versions).status_code == 422
    charged = []
    monkeypatch.setattr(modules, "reserve_evidence_check", lambda *_: charged.append(1))
    monkeypatch.setattr(modules, "reference_size", lambda *_: (0, 0))
    assert client.post(url, json=versions).status_code == 422
    assert charged == []


def test_claude_requires_complete_response_from_pinned_provider():
    import httpx

    from scripts.module_audit import CLAUDE, ask_claude

    def handler(request):
        payload = json.loads(request.content)
        assert payload["model"] == CLAUDE
        assert payload["provider"] == {"order": ["anthropic"], "allow_fallbacks": False, "data_collection": "deny"}
        return httpx.Response(200, json={"model": CLAUDE, "choices": [{"finish_reason": "length"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(ValueError, match="length"):
        ask_claude(client, {})


def test_bootstrap_excludes_undefined_kappa():
    from scripts.module_statistics import CLAUDE, JUDGE, kappa_bootstrap

    rows = {("a", "rag_llm", "x"): {CLAUDE: True, JUDGE: True},
            ("b", "rag_llm", "x"): {CLAUDE: False, JUDGE: False}}
    assert kappa_bootstrap(rows, ["a", "b"], [[0, 0], [1, 1], [0, 1]]) == {
        "kappa_ci95": [1, 1], "valid_draws": 1}


def test_two_judge_replay_excludes_controls():
    from scripts.module_audit import OUT
    from scripts.module_statistics import report

    stats = report()
    assert stats["parts"]["all"]["matrix"] == [[392, 41], [21, 51]]
    assert json.loads(json.dumps(stats)) == json.loads((OUT / "statistics.json").read_text())


def test_review_does_not_confuse_generation_ids_with_evidence_positions():
    q = Obj(stem="Giá trị nào?", choices={"options": ["S1", "S2"]}, answer_key="0", position=0,
            explanation="Theo S1, trạng thái S1 thỏa `x[S1]` và $f(S1)$ [S3].")
    quiz = Obj(type=ComponentType.quiz, content={}, questions=[q])
    targets = dict(module_review.current_targets(Obj(components=[quiz])))
    assert targets["quiz.1.answer"]["answer"] == "S1"
    assert targets["quiz.1.explanation"]["explanation"] == "Trạng thái S1 thỏa `x[S1]` và $f(S1)$."


@pytest.mark.parametrize(("text", "expected"), [
    ("Theo nguồn S18, một vở.", "Một vở."),
    ("Theo S6, hai kho.", "Hai kho."),
    ("Theo S1, x = 3.", "x = 3."),
    ("Kết quả theo S1, nếu đủ dữ liệu.", "Kết quả nếu đủ dữ liệu."),
    ("Trạng thái S1 chuyển sang S2.", "Trạng thái S1 chuyển sang S2."),
    ("$S1 + S2$ và `data[S1]`", "$S1 + S2$ và `data[S1]`"),
])
def test_review_only_strips_attributions_in_prose(text, expected):
    assert module_review.review_text(text) == expected


def test_practice_preserves_state_names_in_review_payload():
    text = "Sau ký tự đầu ở S2, ký tự sau đổi về S1 nên không thể giữ S2."
    question = Obj(stem="Chạy chuỗi aa", choices={"options": ["S1", "S2"]},
                   answer_key="0", position=0, explanation=text)
    practice = Obj(type=ComponentType.practice, content={}, questions=[question])
    result = dict(module_review.current_targets(Obj(components=[practice])))
    assert result["practice.1.explanation"]["explanation"] == text
