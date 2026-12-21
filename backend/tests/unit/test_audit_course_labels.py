import json

import pytest

from scripts.audit_course_labels import BASE, OUT, agreement, audit, decode, make_overlay


def test_normalize_shuffled_evidence():
    left = decode('["q01",["AB","C"],"ok","why"]', {"q01": {"mapping": {'A': "p1", 'B': "p2", 'C': "p3"}}})
    right = decode('["q01",["A","CB"],"ok","why"]', {"q01": {"mapping": {'A': "p3", 'B': "p2", 'C': "p1"}}})
    assert agreement([left["q01"], right["q01"]]) == ("exact", [["p1", "p2"], ["p3"]])


@pytest.mark.parametrize("labels", [["A", "AB"], ["AB", "BA"], ["AA"], ["E"], [], [""]])
def test_invalid_answers(labels):
    with pytest.raises(ValueError):
        decode(json.dumps(["q01", labels, "yes", "why"]), {"q01": {"mapping": {'A': "p1", 'B': "p2"}}})


def test_audit_preserves_original_and_uncertainty():
    decisions = audit()
    assert decisions == json.loads((OUT / "decisions.json").read_text())
    overlay = make_overlay(decisions)
    assert overlay == json.loads((OUT / "questions-200-audited.json").read_text())
    original = json.loads((BASE / "questions-200.json").read_text())
    assert len(original) == len(overlay) == 200
    assert len(decisions) == 68
    for before, after in zip(original, overlay, strict=True):
        assert before.items() <= after.items()
        assert bool(after["candidate_sets"]) == (after["audit_status"] == "exact")


@pytest.mark.parametrize(("left", "right", "expected"), [
    ([], [], "both_insufficient"),
    ([["a"]], [], "disjoint"),
    ([["a"], ["b"]], [["a"]], "partial"),
    ([["a", "b"]], [["a"]], "disjoint"),
])
def test_no_exact_consensus(left, right, expected):
    status, _ = agreement([{"sets": left}, {"sets": right}])
    assert status == expected


def test_replay_sensitivity():
    from scripts.audit_course_labels import summary

    decisions = audit()
    result = summary(decisions, make_overlay(decisions))
    assert result == json.loads((OUT / "summary.json").read_text())
    assert sum(result["flagged_contexts"]["full"].values()) == 23
    assert sum(result["flagged_contexts"]["missing"].values()) == 48
    baseline = json.loads((BASE / "summary.json").read_text())["all"]["complete"]["5"]
    for method, row in result["sensitivity_at_5"].items():
        assert row["original"] == baseline[method]["all"]
        assert all(decisions[key]["status"] == "exact" for key in row["additional"])
