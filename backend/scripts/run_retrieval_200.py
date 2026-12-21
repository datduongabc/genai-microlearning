"""Replay the fixed 200-question BM25 baseline, including overlap checks."""
import hashlib
import json
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from scripts.eval_multihop import evaluate, normalize

DATA = Path(__file__).resolve().parents[2] / "docs/measurements"
ROOT = DATA / "phase2"
# Preserve the overlap check against the retired query set without restoring its benchmark.
SOURCES = (
    "truy_van_5mon.json", "truy_van.json", "phase2/development-overlap.json",
    "crosslingual-gemini/truy_van.json", "jev-rerank/truy_van_5mon_viet.json",
    "chunking/truy_van.json", "chat-eval-gemini/questions.json", "chat-eval/questions.json",
)


def run():
    raw = (ROOT / "synthetic-200.json").read_bytes()
    dataset = json.loads(raw)
    questions = dataset["questions"]
    counts = Counter(q["category"] for q in questions)
    if counts != {"single": 60, "multi": 60, "cross": 30, "formula": 30, "unknown": 20}:
        raise ValueError(counts)
    for q in questions:
        if len(q["required"]) != {"multi": 2, "unknown": 0}.get(q["category"], 1):
            raise ValueError(q["id"])
        if q["category"] != "unknown" and not str(q["answer"] or "").strip():
            raise ValueError(q["id"])
    development = []
    for name in SOURCES:
        for row in json.loads((DATA / name).read_text()):
            development.append(row)
            if row.get("cau_hoi_goc"):
                development.append({"cau_hoi": row["cau_hoi_goc"]})
    pilot = json.loads((ROOT / "pilot.json").read_text())
    development.extend({"cau_hoi": q["query"]} for q in pilot["questions"])
    if set(map(normalize, pilot["passages"].values())) & set(map(normalize, dataset["passages"].values())):
        raise ValueError("Pilot passage reused")
    previous = {normalize(q["cau_hoi"]) for q in development}
    tokens = [set(query.split()) for query in previous]
    current = [set(normalize(q["query"]).split()) for q in questions]
    max_overlap = max(len(a & b) / len(a | b) for a in current for b in tokens)
    result = {"dataset_sha256": hashlib.sha256(raw).hexdigest(), "rank_bm25": version("rank-bm25"),
              "development_unique": len(previous), "max_dev_token_jaccard": round(max_overlap, 6),
              "questions": len(questions), "passages": len(dataset["passages"]), "metrics": {}}
    rankings = None
    for k in (1, 3, 5, 10):
        report = evaluate(dataset, development, k, rankings)
        rankings = report.pop("rankings")
        result["metrics"][str(k)] = report
    result["rankings"] = rankings
    return result


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
