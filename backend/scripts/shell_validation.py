"""Run a frozen retrieval comparison on Software Carpentry's The Unix Shell."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from scripts.compare_retrieval_200 import MODEL, collect, reranker
from scripts.eval_multihop import evaluate, normalize
from scripts.retrieval_variants import paired, variants
from scripts.run_retrieval_200 import DATA, SOURCES
from scripts.shell_course import ROOT, passages


def load(root=ROOT):
    questions = []
    with (root / "questions.tsv").open() as stream:
        for i, row in enumerate(csv.DictReader(stream, quoting=csv.QUOTE_NONE, delimiter="\t"), 1):
            gold = row["evidence"].split()
            questions.append({"id": f"q{i:02}", "required": gold, "query": row["query"], "answer": row["answer"]})
    dev = set()
    for name in SOURCES:
        for row in json.loads((DATA / name).read_text()):
            dev.update(normalize(row[k]) for k in ("cau_hoi", "cau_hoi_goc") if row.get(k))
    for name in ("pilot", "synthetic-200"):
        dev.update(normalize(q["query"]) for q in json.loads((DATA / f"phase2/{name}.json").read_text())["questions"])
    if any(normalize(q["query"]) in dev for q in questions):
        raise ValueError("Development question reused")
    manifest = dict(line.split() for line in (root / "passages.sha256").read_text().splitlines())
    digest = hashlib.sha256(json.dumps([manifest, questions], ensure_ascii=False).encode()).hexdigest()
    return questions, manifest, digest


def capture(archive, cache, root=ROOT, **options):
    questions, manifest, digest = load(root)
    corpus = passages(archive, **options)
    if {k: hashlib.sha256(v.encode()).hexdigest() for k, v in corpus.items()} != manifest:
        raise ValueError("Source changed")
    dataset = {"questions": questions, "passages": corpus}
    sparse = evaluate(dataset, [], 5)["rankings"]
    bm25 = {"dataset_sha256": digest, "rankings": sparse, "ascii": [k for k, v in corpus.items() if v.isascii()]}
    (root / "bm25.json").write_text(json.dumps(bm25, indent=2))
    cache = cache / digest / MODEL.split("/")[-1] / reranker.settings.jev_model
    cache.mkdir(exist_ok=True, parents=True)
    collect(dataset, bm25, cache, root / "scores.json")


def replay(root=ROOT):
    questions, manifest, digest = load(root)
    scores = json.loads((root / "scores.json").read_text())
    bm = json.loads((root / "bm25.json").read_text())
    if not digest == scores["dataset_sha256"] == bm["dataset_sha256"]:
        raise ValueError("Frozen data changed")
    # Offline replay needs only passage IDs and the ASCII predicate for the language heuristic.
    corpus = {key: key if key in bm["ascii"] else "é" + key for key in manifest}
    methods = {"bm25": bm["rankings"]}
    for q in questions:
        key = q["id"]
        rows = variants(corpus, q["query"], scores["dense"][key], bm["rankings"][key],
                        scores["hybrid"][key], scores["jev"][key])
        for name, ids in rows.items():
            methods.setdefault(name, {})[key] = ids
    results = {}
    for k in (1, 3, 5, 10):
        metrics, hits = {}, {}
        for name, ranks in methods.items():
            metrics[name] = evaluate({"questions": questions, "passages": corpus}, [], k, ranks)["scores"]
            hits[name] = {q["id"] for q in questions if set(q["required"]) <= set(ranks[q["id"]][:k])}
        results[k] = {"metrics": metrics, "interleave_vs_jev": paired(hits["jev"], hits["interleave"]),
                      "interleave_vs_dense": paired(hits["dense"], hits["interleave"])}
    return {"dataset_sha256": digest, "results": results, "rankings": methods}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, metavar="ARCHIVE")
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if args.live:
        if not args.cache:
            parser.error("Live mode requires --cache")
        capture(args.live, args.cache)
    print(json.dumps(replay(), indent=2))
