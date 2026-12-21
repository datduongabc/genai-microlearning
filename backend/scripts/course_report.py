"""Recompute the five-course report from local evidence, without live provider requests."""
import argparse
import json

from scripts.course_study import BASE, COURSES, check, experiment, location
from scripts.eval_multihop import normalize
from scripts.retrieval_variants import paired
from scripts.shell_validation import replay


def aggregate(courses):
    hits = {}
    groups = {"all": set(), "single": set(), "pair": set()}
    r9 = {"full": {}, "missing": {}}
    review = []
    for name, (questions, rankings, rows) in courses.items():
        for q in questions:
            key = f"{name}/{q['id']}"
            groups["all"].add(key)
            groups["pair" if len(q["required"]) == 2 else "single"].add(key)
            for method, ids in rankings.items():
                for k in (1, 3, 5, 10):
                    found = hits.setdefault(k, {}).setdefault(method, set())
                    if set(q["required"]) <= set(ids[q["id"]][:k]):
                        found.add(key)
        for row in rows:
            key = f"{name}/{row['id']}"
            arm = row["arm"]
            both = not row["refused"] and row["supported"] and row["correct"]
            r9[arm][key] = both
            if (arm == "missing" and both) or (arm == "full" and not both):
                review.append({"key": key, "arm": arm})
    coverage = {}
    for k, methods in hits.items():
        coverage[k] = {m: {g: len(ids & successes) for g, ids in groups.items()}
                       for m, successes in methods.items()}
    at5 = hits[5]
    return {"n": {g: len(ids) for g, ids in groups.items()}, "complete": coverage,
            "interleave_vs_jev_at5": paired(at5["jev"], at5["interleave"]),
            "full_vs_missing_both": paired(*({key for key, ok in r9[arm].items() if ok}
                                             for arm in ("missing", "full"))),
            "review": review}


def report():
    courses, summaries, seen = {}, {}, set()
    for name in COURSES:
        questions, manifest, digest = check(name)
        for q in questions:
            text = normalize(q["query"])
            if text in seen:
                raise ValueError("Duplicate question")
            seen.add(text)
        root = location(name)
        scores = json.loads((root / "scores.json").read_text())
        if len(scores["jev"]) != 40 or any(len(v) != 30 or not all(0 <= s <= 1 for s in v.values())
                                          for v in scores["jev"].values()):
            raise ValueError("Incomplete Jev run")
        ranks = replay(root)["rankings"]
        summary = experiment(name)
        rows = json.loads((root / "r9.json").read_text())["rows"]
        courses[name] = (questions, ranks, rows)
        summaries[name] = {"dataset_sha256": digest, "passages": len(manifest), "r9": summary,
                           "complete": aggregate({name: courses[name]})["complete"]}
    results = {"courses": summaries}
    for label, names in (("new", list(COURSES)[1:]), ("all", list(COURSES))):
        result = aggregate({name: courses[name] for name in names})
        result["r9"] = {arm: {k: sum(summaries[n]["r9"][arm][k] for n in names)
                              for k in summaries[names[0]]["r9"][arm]} for arm in ("full", "missing")}
        results[label] = result
    return results


def export(summary):
    review = {(x["key"], x["arm"]) for x in summary["all"]["review"]}
    combined = []
    for name in COURSES:
        questions, _, _ = check(name)
        rows = json.loads((location(name) / "r9.json").read_text())["rows"]
        for q in questions:
            key = f"{name}/{q['id']}"
            flags = [r["arm"] for r in rows if r["id"] == q["id"] and (key, r["arm"]) in review]
            combined.append({"course": name, **q, "review_arms": flags})
    (BASE / "questions-200.json").write_text(json.dumps(combined, ensure_ascii=False, indent=2) + "\n")
    (BASE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    if parser.parse_args().export:
        export(report())
    else:
        print(json.dumps(report(), indent=2))
