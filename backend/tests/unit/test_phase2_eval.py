import json
from pathlib import Path

import pytest

from scripts.audit_r9 import audit, calibration
from scripts.eval_multihop import evaluate, retrieval_metrics

DATA = Path(__file__).resolve().parents[3] / "docs/measurements"


def test_partial_evidence_is_not_complete():
    assert retrieval_metrics([(["a", "b"], ["a", "x", "b"])], 2) == {
        "n": 1, "recall_at_k": 0.5, "all_at_k": 0, "mrr_at_k": 1,
    }


@pytest.mark.parametrize("gold, ranked", [([], []), (["a", "a"], []), (["a"], ["a", "a"])])
def test_reject_invalid_rankings(gold, ranked):
    with pytest.raises(ValueError):
        retrieval_metrics([(gold, ranked)], 1)


def test_pilot_replay_and_overlap():
    pilot = json.loads((DATA / "phase2/pilot.json").read_text())
    dev = json.loads((DATA / "truy_van_5mon.json").read_text())
    result = evaluate(pilot, dev, 3)
    assert result["scores"]["multi"]["n"] == 6
    assert evaluate(pilot, dev, 3, result["rankings"]) == result
    pilot["questions"][0]["query"] = dev[0]["cau_hoi"].upper() + "!"
    with pytest.raises(ValueError, match="development"):
        evaluate(pilot, dev, 3)


def test_unsupported_is_positive():
    assert calibration([(False, True), (True, False), (None, False)]) == {
        "tp": 0, "tn": 0, "fp": 1, "fn": 1, "precision": 0, "recall": 0, "f1": 0, "abstentions": 1,
    }
    assert calibration([(True, True)])["precision"] is None
    with pytest.raises(ValueError):
        calibration([(False, "false")])


def test_archived_judge_blinding_and_integrity():
    root = DATA / "module-study"
    rows = list(map(json.loads, (root / "claims-groq-pro.jsonl").read_text().splitlines()))
    result, review = audit(rows, root / "packets")
    assert result["claims"] == 272
    assert result["calibration"] is None
    assert sum(f["empty_extraction"] for f in result["flags"].values()) == 1
    claim = next(c for packet in review.values() for c in packet["claims"])
    assert set(claim) == {"id", "text", "span"}
    labelled, _ = audit(rows, root / "packets", {claim["id"]: True})
    assert labelled["labelled"] == 1
    rows[0]["packet_sha256"] = "changed"
    with pytest.raises(ValueError, match="changed"):
        audit(rows, root / "packets")


def test_unknown_does_not_inflate_or_lower_recall():
    dataset = {"passages": {"x": "Document"}, "questions": [
        {"id": "a", "query": "known", "required": ["x"]},
        {"id": "b", "query": "missing", "required": [], "category": "unknown", "answer": None},
    ]}
    result = evaluate(dataset, [], 1, {"a": ["x"], "b": []})
    assert result["scores"]["overall"]["n"] == 1
    assert result["scores"]["overall"]["recall_at_k"] == 1
    assert result["unknown"] == {"n": 1, "empty_rankings": 1}
    dataset["questions"][1]["required"] = ["x"]
    with pytest.raises(ValueError, match="Unknown"):
        evaluate(dataset, [], 1)


def test_frozen_benchmark_replays():
    from scripts.run_retrieval_200 import run

    result = run()
    assert result["questions"] == 200
    assert result["passages"] == 260
    assert len(result["rankings"]) == 200
    assert result["metrics"]["3"]["scores"]["overall"]["n"] == 180
    assert result["metrics"]["3"]["unknown"]["n"] == 20
    assert result == json.loads((DATA / "phase2/bm25-200.json").read_text())


def test_jev_comparison_replay_and_candidate_integrity():
    from scripts.compare_retrieval_200 import compare

    root = DATA / "phase2"
    dataset = json.loads((root / "synthetic-200.json").read_text())
    bm25 = json.loads((root / "bm25-200.json").read_text())
    scores = json.loads((root / "retrieval-scores-200.json").read_text())
    result = compare(dataset, bm25, scores)
    assert json.loads(json.dumps(result)) == json.loads((root / "comparison-200.json").read_text())
    assert result["metrics"]["bm25"][3] == bm25["metrics"]["3"]
    scores["jev"][dataset["questions"][0]["id"]].popitem()
    with pytest.raises(ValueError, match="Incomplete"):
        compare(dataset, bm25, scores)


def test_sensitivity_uses_pilot():
    from scripts.pilot_sensitivity import sweep

    root = DATA / "phase2"
    dataset = json.loads((root / "pilot.json").read_text())
    scores = json.loads((root / "pilot-scores.json").read_text())
    result = sweep(dataset, evaluate(dataset, [], 3)["rankings"], scores)
    assert json.loads(json.dumps(result)) == json.loads((root / "sensitivity.json").read_text())


def test_variant_replay_and_coverage():
    from scripts.retrieval_variants import run

    result = run()
    assert json.loads(json.dumps(result)) == json.loads((DATA / "phase2/variants.json").read_text())
    ranks = result["rankings"]
    for key, ids in ranks["interleave"].items():
        assert len(ids) == len(set(ids)) == 30
        assert set(ids) == set(ranks["hybrid"][key])
        assert ids[0] == ranks["jev"][key][0]
        assert ranks["hybrid"][key][0] in ids[:2]


def test_controlled_evidence_removal():
    from scripts.r9_ablation import cases, summarize

    root = DATA / "phase2"
    dataset = json.loads((root / "synthetic-200.json").read_text())
    tasks = cases(dataset, json.loads((root / "retrieval-scores-200.json").read_text()))
    arms = {(t["id"], t["arm"]): t["passages"] for t in tasks}
    assert len(arms) == len(tasks) == 120
    for q in dataset["questions"]:
        if q["category"] == "multi":
            full, missing = (arms[q["id"], arm] for arm in ("full", "missing"))
            assert len(full) == len(missing) == 3
            assert sum(a != b for a, b in zip(full, missing, strict=True)) == 1
            assert set(q["required"]) <= set(full)
            assert len(set(q["required"]) & set(missing)) == 1
    rows = json.loads((root / "r9-paired.json").read_text())["rows"]
    assert summarize(tasks, rows)["full"]["n"] == 60
    with pytest.raises(ValueError, match="Incomplete"):
        summarize(tasks, rows[:-1])


def test_fixed_claims_keep_text_and_use_reduced_context():
    root = DATA / "phase2"
    rows = json.loads((root / "r9-paired.json").read_text())["rows"]
    answers = {r["id"]: r["answer"] for r in rows if r["arm"] == "full" and not r["refused"]}
    reduced = {r["id"]: r["passages"] for r in rows if r["arm"] == "missing"}
    fixed = json.loads((root / "r9-fixed.json").read_text())
    assert len(fixed) == len(answers)
    assert {r["id"]: r["answer"] for r in fixed} == answers
    for row in fixed:
        assert row["passages"] == reduced[row["id"]]
        assert type(row["supported"]) is bool
