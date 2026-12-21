import json

import pytest

from app.generation.review_units import sentences, validate
from scripts.module_audit import BASE, batches, collect, counts
from scripts.module_review import render, review_data


def test_sentences_keep_initials_and_heading():
    assert list(sentences("### Tác giả\n- K. Marx viết. Ông nói.")) == [
        "Tác giả: K. Marx viết.", "Tác giả: Ông nói."]


def test_answers_blinded_and_controls_isolated():
    path = next((BASE / "packets").glob("*.json"))
    packet = json.loads(path.read_text())["packet"]
    answers = {}
    for names, payload in batches(packet):
        for i, name in enumerate(names, 1):
            if name.endswith((".answer", ".control")):
                assert len({n.split(".")[-1] for n in names}) == 1
                target = payload["targets"][i]
                assert set(target) == {"context", "answer"}
                assert set(target["context"]) == {"stem", "choices"}
                answers[name] = target["answer"]
    assert len(answers) == 8
    for name, answer in answers.items():
        if name.endswith(".answer"):
            assert answers[name.replace(".answer", ".control")] != answer


@pytest.mark.parametrize("change", [{"source": 0}, {"source": 2}, {"id": 1}, {"ok": "false"}, {"reason": ""}])
def test_bad_mapping_or_evidence_fails_closed(change):
    item = {"id": 1, "source": 1, "ok": True, "reason": "Evidence"}
    with pytest.raises(ValueError):
        validate({"items": [item, {**item, "id": 2, **change}]}, {"targets": {1: {}, 2: {}}, "sources": {1: "x"}})


def test_offline_replay_and_review():
    rows = collect()
    stats = counts(rows)
    assert stats["quiz.control"] == {"flagged": 60, "total": 60}
    assert stats["practice.control"] == {"flagged": 20, "total": 20}
    modules = review_data(rows)
    assert len(modules) == 20
    items = [item for module in modules for item in module["items"]]
    assert len(items) == 505
    assert sum(not item["ok"] for item in items) == 92
    assert all("control" not in item["name"] for item in items)
    assert "</script><script>" not in render([{"topic": "</script><script>"}])
