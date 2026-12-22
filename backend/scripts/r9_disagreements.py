"""Summarize coded disagreements without treating either model as a reference."""
import csv
import json
from collections import Counter, defaultdict

from scripts.module_audit import CLAUDE, JUDGE, collect
from scripts.r9_dev import ROOT


def report():
    claude, gemini = (collect(model=model) for model in (CLAUDE, JUDGE))
    if claude.keys() != gemini.keys():
        raise ValueError("Different item sets")
    expected = {key for key in claude if not key[1].endswith(".control")
                and claude[key]["ok"] != gemini[key]["ok"]}
    counts = defaultdict(Counter)
    with (ROOT / "disagreements.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            key = row["packet"], row["item"]
            if key not in expected:
                raise ValueError(f"Duplicate or unexpected disagreement: {key}")
            expected.remove(key)
            c = counts[row["category"]]
            c["total"] += 1
            c["gemini_only" if claude[key]["ok"] else "claude_only"] += 1
            c["no_rag" if "llm_no_rag" in key[0] else "rag"] += 1
            c[key[1].split(".")[0]] += 1
            if not claude[key]["source"] or not gemini[key]["source"]:
                c["no_source"] += 1
            elif claude[key]["source"] == gemini[key]["source"]:
                c["same_source"] += 1
            else:
                c["different_source"] += 1
    if expected:
        raise ValueError("Missing disagreements")
    return dict(counts)


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
