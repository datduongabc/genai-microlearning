import json
import re

import pytest

from scripts.blind_module_review import CLAUDE, JUDGE, render, sample, score


def test_balanced_blind_form():
    form, keys = sample()
    assert len(keys) == 128
    assert sum(a != b for (a, b), _ in keys.values()) == 62
    assert sum(w for _, w in keys.values()) == pytest.approx(505)
    assert form == sample()[0]
    data = json.dumps(form)
    assert not re.search(r'\bS\d+\b|rag_llm|llm_no_rag|claude-haiku|gemini-3|"reason"', data)
    assert "</script><script>" not in render({"topic": "</script><script>"})


def test_weighted_errors_and_unknowns():
    form = {"version": "v", "items": [{"part": "quiz", "id": k} for k in "abcd"]}
    keys = {"a": ((True, True), 4), "b": ((False, False), 1),
            "c": ((True, False), 1), "d": ((False, True), 2)}
    labels = {k: {"correct": a, "supported": b} for k, a, b in [
        ("a", "yes", "yes"), ("b", "yes", "yes"), ("c", "yes", "no"), ("d", "unsure", "yes")]}
    scores = score(form, keys, {"version": "v", "labels": labels})
    assert scores["all"]["sample_correct_by_supported"]["yes"]["no"] == 1
    assert scores["all"]["sample_correct_by_supported"]["unsure"]["yes"] == 1
    assert scores["all"][CLAUDE]["fpr"] == .8
    assert scores["all"][CLAUDE]["fnr"] == 0
    assert scores["quiz"][JUDGE]["fnr"] == 1
    assert scores["quiz"][JUDGE]["indeterminate"] == 1
    assert scores["practice"][JUDGE]["fpr"] is None


@pytest.mark.parametrize("version,text", [("bad", "yes"), ("v", ""), ("v", "other")])
def test_rejects_mismatched_or_incomplete_answers(version, text):
    form = {"version": "v", "items": [{"part": "content", "id": "a"}]}
    with pytest.raises(ValueError):
        score(form, {"a": ((True, False), 1)}, {"version": version, "labels": {
            "a": {"correct": text, "supported": "yes"}}})
