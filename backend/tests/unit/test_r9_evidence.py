import json

import pytest

from scripts.r9_evidence import OUT, analyze, load_inputs, payload, report, validate

ROW = {"refused": False, "answer": "x", "passages": ["p2", "p1", "p3"]}
OLD = {"passed": True, "correct": True, "complete": True, "grounded": True}


def verdict(status, sources):
    return {"status": status, "sources": sources, "reason": "evidence"}


def test_judge_sees_only_original_context():
    task = {"question": "Q", "reference": "hidden", "arms": {"full": ROW}}
    data = payload(task, ["item"], "full", {"p1": "one", "p2": "two", "p3": "three", "p4": "other"})
    assert data == {"question": "Q", "answer": "x", "items": ["item"],
                    "passages": {"A": "two", "B": "one", "C": "three"}}


@pytest.mark.parametrize("status,sources", [
    ("supported", []), ("supported", ["D"]), ("supported", ["A", "A"]),
    ("unsupported", ["B"]), ("unknown", []), ("omitted", ["B"]),
])
def test_invalid_source_links(status, sources):
    with pytest.raises(ValueError):
        validate(["Q"], {"checks": [verdict(status, sources)]})


def test_conjunction_and_scope():
    checks = [verdict("supported", ["C", "A"]), verdict("not_required", [])]
    row = analyze(ROW, ["answer", "extra"], checks, OLD)
    assert row["passed"] and row["checks"][0]["sources"] == ["p3", "p2"]
    assert not analyze(ROW, ["extra"], checks[1:], OLD)["passed"]
    assert not analyze(ROW, ["answer"], checks[:1], {**OLD, "correct": False})["passed"]
    for status in ("omitted", "unsupported"):
        assert not analyze(ROW, ["a", "b"], [checks[0], verdict(status, [])], OLD)["passed"]
    with pytest.raises(ValueError):
        analyze(ROW, ["answer"], checks, OLD)


def test_frozen_replay():
    tasks, items, baseline, meta = load_inputs()
    saved = json.loads((OUT / "judgments.json").read_text())
    replay = report(tasks, items, baseline, meta, saved)
    assert replay == json.loads((OUT / "summary.json").read_text())
    assert replay["flagged"]["n"] == 12
    for arm, result in replay["all"].items():
        assert result["n"] == result["answered"] + result["refused"] == 150
        assert result["previous"] == baseline["all"][arm]["passed"]
        assert result["passed"] == result["previous"] + result["gained"] - result["lost"]
        assert sum(result["items"].values()) == sum(len(items[k]) for k, t in tasks.items()
                                                    if not t["arms"][arm]["refused"])
    with pytest.raises(ValueError, match="changed"):
        report(tasks, items, baseline, meta, {**saved, "rubric_sha256": "changed"})
