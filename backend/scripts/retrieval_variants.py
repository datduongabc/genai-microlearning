"""Exploratory replay. Only score the original hybrid pool with cached Jev evidence."""
import hashlib
import json
import math

from scripts.eval_multihop import evaluate
from scripts.run_retrieval_200 import ROOT


def weighted(dense, sparse, weight):
    scores = {}
    for ranking, w in ((dense, weight), (sparse, 1)):
        for rank, pid in enumerate(ranking[:30], 1):
            scores[pid] = scores.get(pid, 0) + w / (60 + rank)
    return sorted(scores, key=scores.get, reverse=True)[:30]


def variants(corpus, query, dense_scores, sparse, hybrid, jev):
    dense = sorted(dense_scores, key=dense_scores.get, reverse=True)
    if weighted(dense, sparse, 1) != hybrid or set(hybrid) != jev.keys():
        raise ValueError("Cannot reproduce original candidate pool")
    # An accent-free passage is only a proxy for English on these two-language notes.
    mismatch = not query.isascii() and corpus[dense[0]].isascii()
    ranked = sorted(hybrid, key=jev.get, reverse=True)
    alternating = list(dict.fromkeys(pid for pair in zip(ranked, hybrid, strict=True) for pid in pair))
    return {"dense": dense, "hybrid": hybrid, "weighted_4_1": weighted(dense, sparse, 4),
            "conditional_4_1": weighted(dense, sparse, 4 if mismatch else 1),
            "jev": ranked, "interleave": alternating}


def paired(before, after):
    wins, losses = sorted(after - before), sorted(before - after)
    n = len(wins) + len(losses)
    tail = sum(math.comb(n, i) for i in range(min(len(wins), len(losses)) + 1))
    return {"gained": wins, "lost": losses, "p_exact": min(1, 2 * tail / 2**n)}


def run():
    raw = (ROOT / "synthetic-200.json").read_bytes()
    dataset = json.loads(raw)
    scores = json.loads((ROOT / "retrieval-scores-200.json").read_text())
    sparse = json.loads((ROOT / "bm25-200.json").read_text())
    digest = hashlib.sha256(raw).hexdigest()
    if not digest == scores["dataset_sha256"] == sparse["dataset_sha256"]:
        raise ValueError("Dataset mismatch")
    methods = {}
    for q in dataset["questions"]:
        key = q["id"]
        rows = variants(dataset["passages"], q["query"], scores["dense"][key],
                        sparse["rankings"][key], scores["hybrid"][key], scores["jev"][key])
        for name, ids in rows.items():
            methods.setdefault(name, {})[key] = ids
    results = {}
    for k in (1, 3, 5, 10):
        metrics, hits = {}, {}
        for name, ranks in methods.items():
            report = evaluate(dataset, [], k, ranks)
            report.pop("rankings")
            metrics[name] = report
            hits[name] = {q["id"] for q in dataset["questions"]
                          if q["required"] and set(q["required"]) <= set(ranks[q["id"]][:k])}
        results[k] = {"metrics": metrics, "paired": {
            name: paired(hits[base], hits[name]) for name, base in [
                ("weighted_4_1", "hybrid"), ("conditional_4_1", "hybrid"), ("interleave", "jev")]}}
    return {"dataset_sha256": digest, "results": results, "rankings": methods}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
