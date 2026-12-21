"""Development only. The eight pilot queries are disjoint from the frozen benchmark."""
import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from scripts.compare_retrieval_200 import MODEL, ROOT, collect, evaluate, reranker, search
from scripts.eval_multihop import retrieval_metrics


def sweep(dataset, sparse, scores):
    questions = dataset["questions"]
    chunks = {key: SimpleNamespace(id=key) for key in dataset["passages"]}
    fusion = {}
    for constant in (10, 30, 60, 100):
        rows = []
        for q in questions:
            key = q["id"]
            dense = scores["dense"][key]
            lists = [[chunks[k] for k in row] for row in (sorted(dense, key=dense.get, reverse=True), sparse[key])]
            ranked = search.reciprocal_rank_fusion(lists, k=constant)
            rows.append((q["required"], [c.id for c in ranked]))
        fusion[constant] = retrieval_metrics(rows, 3)
    cuts = []
    for floor in (2, 4, 8):
        for buffer in (0, 2, 5, 8):
            rows = []
            for q in questions:
                values = scores["jev"][q["id"]]
                if values.keys() != chunks.keys():
                    raise ValueError("Pilot requires scores for the whole corpus")
                ranked = sorted(values.items(), key=lambda pair: -pair[1])
                k = search._adaptive_k_largest_gap(ranked, min_k=floor, buffer=buffer)
                rows.append((q["required"], [key for key, _ in ranked[:k]]))
            cuts.append({"floor": floor, "buffer": buffer, "mean_k": sum(len(r) for _, r in rows) / len(rows),
                         **retrieval_metrics(rows, len(chunks))})
    return {"rrf_at_3": fusion, "adaptive": cuts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path)
    args = parser.parse_args()
    raw = (ROOT / "pilot.json").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    dataset = json.loads(raw)
    sparse = evaluate(dataset, [], 3)["rankings"]
    path = ROOT / "pilot-scores.json"
    if args.live:
        cache = args.live / digest / MODEL.split("/")[-1] / reranker.settings.jev_model
        cache.mkdir(exist_ok=True, parents=True)
        collect(dataset, {"dataset_sha256": digest, "rankings": sparse}, cache, path)
    scores = json.loads(path.read_text())
    if scores["dataset_sha256"] != digest:
        raise ValueError("Pilot changed")
    print(json.dumps(sweep(dataset, sparse, scores), indent=2))
