"""Collect Gemini and Jev scores with explicit --live, or replay the saved rankings offline."""
import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
from dotenv import dotenv_values

from scripts.eval_multihop import evaluate
from scripts.run_retrieval_200 import ROOT

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
from app.retrieval import reranker, search

MODEL = "google/gemini-embedding-001"
N = 30


def vectors(texts, cache):
    path = cache / "vectors.npy"
    if path.exists():
        return np.load(path, allow_pickle=False)
    key = os.getenv("OPENROUTER_API_KEY") or dotenv_values(ROOT.parents[2] / "devops/.env")["OPENROUTER_API_KEY"]
    batches = []
    for start in range(0, len(texts), 100):
        batch = texts[start:start + 100]
        response = httpx.post("https://openrouter.ai/api/v1/embeddings",
                              headers={"Authorization": f"Bearer {key}"}, timeout=120,
                              json={"model": MODEL, "input": batch, "dimensions": 768,
                                    "provider": {"order": ["google-vertex"], "allow_fallbacks": False,
                                                 "data_collection": "deny"}})
        response.raise_for_status()
        items = sorted(response.json()["data"], key=lambda x: x["index"])
        if [x["index"] for x in items] != list(range(len(batch))):
            raise ValueError("Embedding index mismatch")
        batches.extend(item["embedding"] for item in items)
        print("Embedded", len(batches), flush=True, file=sys.stderr)
    matrix = np.asarray(batches, dtype=float)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if matrix.shape != (len(texts), 768) or not np.isfinite(norms).all() or not norms.all():
        raise ValueError("Invalid embedding")
    matrix /= norms
    np.save(path, matrix)
    return matrix


def collect(dataset, bm25, cache, output):
    corpus = dataset["passages"]
    questions = dataset["questions"]
    matrix = vectors([*corpus.values(), *(q["query"] for q in questions)], cache)
    similarity = matrix[len(corpus):] @ matrix[:len(corpus)].T
    chunks = {k: SimpleNamespace(id=k, content=v) for k, v in corpus.items()}
    result = {"dataset_sha256": bm25["dataset_sha256"], "model": MODEL, "dimensions": 768,
              "jev_model": reranker.settings.jev_model, "candidates": N, "rrf": search.RRF_K,
              "dense": {}, "hybrid": {}, "jev": {}}
    for q, scores in zip(questions, similarity, strict=True):
        key = q["id"]
        dense = sorted(zip(corpus, scores, strict=True), key=lambda x: -x[1])[:N]
        result["dense"][key] = dict(dense)
        lists = [[chunks[k] for k in row] for row in (dict(dense), bm25["rankings"][key][:N])]
        result["hybrid"][key] = [c.id for c in search.reciprocal_rank_fusion(lists)[:N]]
    log = cache / "jev.jsonl"
    if log.exists():
        for line in log.read_text().splitlines():
            key, scores = json.loads(line)
            if list(scores) != result["hybrid"][key]:
                raise ValueError("Candidate list changed")
            result["jev"][key] = scores
    with log.open("a") as stream:
        for q in questions:
            key = q["id"]
            if key in result["jev"]:
                continue
            candidates = [chunks[k] for k in result["hybrid"][key]]
            span = {}
            scores = reranker._jev_scores(q["query"], candidates, span, reranker.MAX_ATTEMPTS, None)
            if span.get("fallback") or not all(0 <= score <= 1 for score in scores):
                raise RuntimeError(f"Jev unavailable at {key}, refusing fallback")
            result["jev"][key] = dict(zip(result["hybrid"][key], scores, strict=True))
            print(json.dumps([key, result["jev"][key]]), file=stream, flush=True)
            if len(result["jev"]) % 10 == 0:
                print("Jev", len(result["jev"]), flush=True, file=sys.stderr)
    output.write_text(json.dumps(result, indent=2))


def compare(dataset, bm25, scores):
    if scores["dataset_sha256"] != bm25["dataset_sha256"]:
        raise ValueError("Score dataset mismatch")
    methods = {"bm25": bm25["rankings"], "dense": {}, "hybrid": scores["hybrid"], "jev": {}}
    for q in dataset["questions"]:
        key = q["id"]
        dense, candidates, jev = (scores[name][key] for name in ("dense", "hybrid", "jev"))
        if len(dense) != N or len(candidates) != N or set(candidates) != jev.keys():
            raise ValueError("Incomplete candidate scores")
        if not all(0 <= x <= 1 for x in jev.values()) or not all(math.isfinite(x) for x in dense.values()):
            raise ValueError("Invalid score")
        methods["dense"][key] = sorted(dense, key=dense.get, reverse=True)
        methods["jev"][key] = sorted(candidates, key=jev.get, reverse=True)
    metrics, paired = {}, {}
    for k in (1, 3, 5, 10):
        hits = {}
        for name, rankings in methods.items():
            report = evaluate(dataset, [], k, rankings)
            report.pop("rankings")
            metrics.setdefault(name, {})[k] = report
            hits[name] = {q["id"] for q in dataset["questions"] if q["required"]
                          and set(q["required"]).issubset(rankings[q["id"]][:k])}
        wins = sorted(hits["jev"] - hits["hybrid"])
        losses = sorted(hits["hybrid"] - hits["jev"])
        n = len(wins) + len(losses)
        tail = sum(math.comb(n, i) for i in range(min(len(wins), len(losses)) + 1))
        paired[k] = {"gained": wins, "lost": losses, "mcnemar_exact": min(1, 2 * tail / 2**n)}
    return {"dataset_sha256": scores["dataset_sha256"], "metrics": metrics, "jev_vs_hybrid_complete": paired}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, help="Cache directory for live calls")
    args = parser.parse_args()
    raw = (ROOT / "synthetic-200.json").read_bytes()
    dataset = json.loads(raw)
    bm25 = json.loads((ROOT / "bm25-200.json").read_text())
    digest = hashlib.sha256(raw).hexdigest()
    if digest != bm25["dataset_sha256"]:
        raise ValueError("BM25 dataset mismatch")
    output = ROOT / "retrieval-scores-200.json"
    if args.live:
        cache = args.live / digest / MODEL.split("/")[-1] / reranker.settings.jev_model
        cache.mkdir(exist_ok=True, parents=True)
        collect(dataset, bm25, cache, output)
    scores = json.loads(output.read_text())
    print(json.dumps(compare(dataset, bm25, scores), indent=2))


if __name__ == "__main__":
    main()
