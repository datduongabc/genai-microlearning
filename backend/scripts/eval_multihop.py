"""Score frozen rankings or run a local BM25 baseline on a labelled corpus."""
import argparse
import json
import re
import unicodedata
from pathlib import Path

from rank_bm25 import BM25Okapi


def normalize(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold()))


def retrieval_metrics(rows, k):
    if k <= 0 or not rows:
        raise ValueError("Expected positive k and at least one query")
    recall = complete = mrr = 0.0
    for gold, ranked in rows:
        required = set(gold)
        if not required or len(required) != len(gold) or len(set(ranked)) != len(ranked):
            raise ValueError("Empty gold or duplicate passage IDs")
        hits = [i for i, key in enumerate(ranked[:k], 1) if key in required]
        recall += len(hits) / len(required)
        complete += len(hits) == len(required)
        mrr += 1 / hits[0] if hits else 0
    return {"n": len(rows), "recall_at_k": recall / len(rows),
            "all_at_k": complete / len(rows), "mrr_at_k": mrr / len(rows)}


def evaluate(dataset, development, k, rankings=None):
    corpus = dataset["passages"]
    questions = dataset["questions"]
    seen = {normalize(row["cau_hoi"]) for row in development}
    ids = set()
    if k <= 0 or not questions:
        raise ValueError("Expected questions and positive k")
    if not corpus or any(not key.strip() or not normalize(v) for key, v in corpus.items()):
        raise ValueError("Invalid passage")
    if len({normalize(v) for v in corpus.values()}) != len(corpus):
        raise ValueError("Duplicate passage")
    if corpus.keys() & {row.get("chunk_id") for row in development}:
        raise ValueError("Development passage reused")
    for q in questions:
        key, query, gold = q["id"], normalize(q["query"]), q["required"]
        if not key.strip() or key in ids or not query or query in seen:
            raise ValueError(f"Duplicate, development or empty question: {key}")
        if not isinstance(gold, list) or not set(gold) <= corpus.keys():
            raise ValueError(f"Invalid evidence for {key}")
        if q.get("category") == "unknown":
            if gold or q.get("answer") is not None:
                raise ValueError(f"Unknown question with gold answer: {key}")
        elif not gold:
            raise ValueError(f"Missing evidence: {key}")
        ids.add(key)
        seen.add(query)
    if rankings is None:
        index = BM25Okapi([normalize(v).split() for v in corpus.values()])
        rankings = {}
        for q in questions:
            scores = index.get_scores(normalize(q["query"]).split())
            pairs = sorted(zip(corpus, scores), key=lambda pair: -pair[1])
            rankings[q["id"]] = [key for key, score in pairs if score > 0]
    if rankings.keys() != ids or any(not isinstance(r, list) or not set(r) <= corpus.keys()
                                     for r in rankings.values()):
        raise ValueError("Ranking IDs do not match corpus/questions")
    groups = {}
    categories = {}
    unknown = []
    for q in questions:
        row = q["required"], rankings[q["id"]]
        if not row[0]:
            if len(row[1]) != len(set(row[1])):
                raise ValueError("Duplicate ranked passage IDs")
            unknown.append(row[1])
            continue
        if "category" in q:
            categories.setdefault(q["category"], []).append(row)
        groups.setdefault("overall", []).append(row)
        groups.setdefault("multi" if len(row[0]) > 1 else "single", []).append(row)
    return {"k": k, "scores": {g: retrieval_metrics(rows, k) for g, rows in groups.items()},
            "categories": {g: retrieval_metrics(rows, k) for g, rows in categories.items()},
            "unknown": {"n": len(unknown), "empty_rankings": unknown.count([])},
            "rankings": rankings}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--rankings", type=Path)
    parser.add_argument("-k", type=int, default=3)
    args = parser.parse_args()
    result = evaluate(json.loads(args.dataset.read_text()), json.loads(args.development.read_text()),
                      args.k, json.loads(args.rankings.read_text()) if args.rankings else None)
    print(json.dumps(result, indent=2, ensure_ascii=False))
