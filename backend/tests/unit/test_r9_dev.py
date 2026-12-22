import json
from collections import Counter

from scripts.module_audit import BASE, CLAUDE, JUDGE, units
from scripts.r9_dev import batches, digest, run, summarize, variants
from scripts.r9_disagreements import report


def test_all_disagreements_coded_once():
    categories = report()
    assert {k: c["total"] for k, c in categories.items()} == {
        "scope": 25, "inference": 25, "boundary": 7, "citation": 2, "question": 3}
    assert sum(c["same_source"] for c in categories.values()) == 43
    assert sum(c["gemini_only"] for c in categories.values()) == 41


def test_dev_separation_and_balance():
    old = set()
    for path in (BASE / "packets").glob("*.json"):
        packet = json.loads(path.read_text())["packet"]
        old.update(packet["source_chunks"])
        old.update(v for _, target in units(packet, controls=False) for k, v in target.items() if k != "context")
    claims, labels = set(), Counter()
    for payload, expected in batches():
        assert len(set(payload["sources"].values())) == 4
        assert not old.intersection(payload["sources"].values())
        for target, (part, ok, source) in zip(payload["targets"].values(), expected, strict=True):
            assert set(target) == {"claim"}
            assert source in payload["sources"]
            claims.add(target["claim"])
            labels[part, ok] += 1
    assert len(claims) == 64 and not claims.intersection(old)
    assert len(labels) == 8 and set(labels.values()) == {8}


def test_count_fixed_and_regressed_separately():
    results = {}
    for payload, expected in batches():
        for model in (CLAUDE, JUDGE):
            for name, prompt, data in variants(payload):
                results[digest(model, prompt, data)] = [
                    {"ok": name != "candidate", "source": source} for _, _, source in expected]
    totals = summarize(results)[CLAUDE]["all"]
    assert totals["fixed"] == totals["regressed"] == 32
    assert totals["baseline_miss"] == totals["candidate_false_warning"] == 32


def test_frozen_trial():
    for counts in run().values():
        totals = counts["all"]
        assert totals["positive"] == totals["negative"] == 32
        assert (totals["baseline_miss"] + totals["baseline_false_warning"] - totals["fixed"]
                + totals["regressed"] == totals["candidate_miss"] + totals["candidate_false_warning"])
        assert totals["cleaned_miss"] == totals["cleaned_false_warning"] == 0
        assert totals["cleaned_fixed"] == totals["baseline_false_warning"]
        assert totals["cleaned_regressed"] == 0
