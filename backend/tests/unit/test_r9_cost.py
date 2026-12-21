import math

import pytest

from scripts.r9_cost import CLAUDE, JUDGE, collect, costs, decisions, experiment, score, summarize, valid


@pytest.mark.parametrize(("a", "b"), [(True, False), (False, True)])
def test_disagreement(a, b):
    policies = decisions(a, b)
    assert policies == {"claude": a, "gemini": b, "either": True, "both": False, "defer": None}


def test_abstentions_do_not_inflate_accuracy():
    counts = score([("a", False, None), ("b", False, True), ("c", True, False), ("d", True, True)])
    assert counts["decided"] == 3 and counts["correct"] == 1
    assert counts["missed"] == counts["false_warnings"] == 1
    assert counts["disposition_ids"]["deferred"] == ["a"]


def test_percentile_uses_batch_wall_time():
    values = costs(range(1, 26), [{"cost": .02, "input": 6, "output": 2}] * 50)
    assert values["median_seconds"] == 13
    assert values["p95_seconds"] == 24
    assert values["usd"] == 1


def test_replay_and_invalid_measurement():
    pairs, failed = collect()
    report = summarize(pairs, failed)
    assert len(pairs) == 25 and not failed
    costs_by_model = report["resources"]
    assert costs_by_model["parallel"]["requests"] == 50
    assert math.isclose(costs_by_model["parallel"]["usd"],
                        costs_by_model["claude"]["usd"] + costs_by_model["gemini"]["usd"], abs_tol=1e-9)
    key, _, data = next(experiment())
    pair = pairs[key]
    pair["calls"][CLAUDE]["cost"] = None
    with pytest.raises(ValueError, match="usage"):
        valid(pair, data)
    pair["calls"][CLAUDE]["model"] = JUDGE
    assert not valid(pair, data)


def test_archived_summary_matches_all_100_items():
    import json

    from scripts.r9_cost import ROOT

    report = summarize(*collect())
    assert json.loads((ROOT / "summary.json").read_text()) == report
    assert sum(len(group) for _, group, _ in experiment()) == 100
    for row in report["policies"].values():
        assert row["decided"] + len(row["disposition_ids"]["deferred"]) == 100
        assert row["correct"] + row["missed"] + row["false_warnings"] == row["decided"]
