import json

import pytest

from scripts.r9_dimensions import BASE, OUT, inputs, inspect_arm, report, score, validate


def test_blind_items_shared_between_arms():
    task = {"question": "What is A and why?", "reference": "A is 2 because 1+1=2",
            "arms": {"full": {"answer": "2", "refused": False, "supported": True, "correct": False},
                     "missing": {"answer": "3 because 1+1=3", "refused": False, "supported": False, "correct": False}}}
    calls = []

    def fake(kind, data):
        calls.append(kind)
        if kind == "items":
            assert data == {"question": task["question"]}
            return {"items": ["value", "explanation"]}
        if kind == "covered":
            assert set(data) == {"question", "items", "answer"}
            assert data["items"] == ["value", "explanation"]
            return {"covered": [True, data["answer"] != "2"], "reason": "checked"}
        assert set(data) == {"question", "reference", "answer"}
        return {"correct": data["answer"] == "2", "reason": "checked"}

    review = score(task, fake)
    assert calls == ["items", "covered", "correct", "covered", "correct"]
    partial = inspect_arm(task, review, "full")
    assert partial["correct_grounded"] and not partial["passed"]
    assert partial["omitted"] == ["explanation"]
    wrong = inspect_arm(task, review, "missing")
    assert wrong["complete"] and not wrong["correct"] and not wrong["passed"]


def test_refusal_not_treated_as_judged_answer():
    source = {"arms": {"missing": {"refused": True}}}
    result = inspect_arm(source, {"arms": {"missing": None}}, "missing")
    assert result["refused"] and not result["passed"] and "complete" not in result
    with pytest.raises(ValueError):
        inspect_arm(source, {"arms": {"missing": {}}}, "missing")


@pytest.mark.parametrize("covered", [[], [True], [True, True, False], [True, 1], [True, "false"]])
def test_requires_one_strict_boolean_per_item(covered):
    with pytest.raises(ValueError):
        validate("covered", {"items": ["a", "b"]}, {"covered": covered, "reason": "test"})


@pytest.mark.parametrize("items", [[], [" "], ["a", "a"]])
def test_requirements_must_be_distinct(items):
    with pytest.raises(ValueError):
        validate("items", {}, {"items": items})


def test_replay_and_baseline():
    tasks = inputs()
    saved = json.loads((OUT / "judgments.json").read_text())
    audit = json.loads((BASE / "audit/decisions.json").read_text())
    result = report(tasks, saved, audit)
    assert result == json.loads((OUT / "summary.json").read_text())
    assert len(result["issues"]) == result["flagged_missing"]["n"] == 12
    baseline = json.loads((BASE / "summary.json").read_text())["all"]["r9"]
    for arm, counts in result["all"].items():
        assert counts["n"] == counts["answered"] + counts["refused"] == 150
        assert counts["previous"] == baseline[arm]["both"]
        assert counts["grounded"] == baseline[arm]["supported"]
        assert counts["passed"] <= min(counts["correct_grounded"], counts["complete"])
        assert counts["previous_complete"] <= counts["previous"]
    saved["inputs_sha256"] = "changed"
    with pytest.raises(ValueError, match="protocol"):
        report(tasks, saved, audit)


def test_empty_omission_reason_allowed_only_for_complete_answers():
    data = {"items": ["value"]}
    assert validate("covered", data, {"covered": [True], "reason": ""})["covered"] == [True]
    with pytest.raises(ValueError, match="explanation"):
        validate("covered", data, {"covered": [False], "reason": ""})
