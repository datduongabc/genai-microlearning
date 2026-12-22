"""Validate the paired R9 benchmark before computing rates and provider charges."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

JUDGE = {"claude-fast": "gemini-flash", "gemini-flash": "claude-fast"}
STAGES = ("prepare", "generate", "review", "preflight")
COMPONENTS = {"content", "slides", "example", "quiz", "practice", "explanation"}


def validate(records, packets):
    expected = Counter((p, a) for p in packets for a in JUDGE)
    if not expected or Counter((r["packet"], r["generator"]) for r in records) != expected:
        raise ValueError("Each source needs exactly one module per generator")
    for row in records:
        if (
            row["stage"] != "complete"
            or set(row["components"]) != COMPONENTS
            or len(row["components"]) != 6
            or not row["items"]
            or not row["chapters"]
            or set(row["seconds"]) != set(STAGES)
        ):
            raise ValueError(f"Incomplete module {row['packet']}")
        for stage, alias in (("generate", row["generator"]), ("review", JUDGE[row["generator"]])):
            calls = [c for c in row["calls"] if c["stage"] == stage and c["alias"] != "embed-default"]
            if not calls or any(c["alias"] != alias for c in calls):
                raise ValueError(f"Wrong model in {stage}")
        if any(c["status"] == 200 and c["usd"] is None for c in row["calls"]):
            raise ValueError("Missing provider charge")


def metrics(records):
    items = [item for r in records for item in r["items"]]
    calls = [c for r in records for c in r["calls"]]

    def rate(rows):
        return {"warnings": sum(not i["ok"] for i in rows), "items": len(rows)}

    def flagged(row):
        return any(not i["ok"] for i in row["items"])

    def blocked(row):
        return bool(row["content_block"] or row["question_blocks"])

    return {
        "modules": len(records),
        "p50_seconds": {s: round(median(r["seconds"][s] for r in records), 3) for s in STAGES},
        "p50_total_seconds": round(median(sum(r["seconds"].values()) for r in records), 3),
        "openrouter_usd": {s: round(sum(c["usd"] or 0 for c in calls if c["stage"] == s), 9) for s in STAGES},
        "total_openrouter_usd": round(sum(c["usd"] or 0 for c in calls), 9),
        "calls": dict(Counter(c["model"] for c in calls)),
        "http_errors": sum(c["status"] != 200 for c in calls),
        "jev_status": dict(Counter(status for r in records for status in r["jev"])),
        "flagged_modules": sum(map(flagged, records)),
        "blocked_modules": sum(map(blocked, records)),
        "flagged_unblocked": sum(flagged(r) and not blocked(r) for r in records),
        "content_blocks": sum(r["content_block"] for r in records),
        "blocked_questions": sum(r["question_blocks"] for r in records),
        "all_items": rate(items),
        "by_kind": {
            kind: rate([i for i in items if kind in i["name"].split(".")])
            for kind in ("content", "example", "answer", "explanation")
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--partial", action="store_true", help="Only include complete pairs")
    args = parser.parse_args()
    packets = Path(__file__).resolve().parents[2] / "docs/measurements/module-study/packets"
    records = [json.loads(p.read_text()) for p in sorted(args.directory.glob("*.json"))]
    planned = {p.name for p in packets.glob("*-rag_llm.json")}
    selected = planned
    if args.partial:
        selected = {
            p
            for p in planned
            if {r["generator"] for r in records if r["packet"] == p and r["stage"] == "complete"} == set(JUDGE)
        }
        records = [r for r in records if r["packet"] in selected]
    validate(records, selected)
    print(
        json.dumps(
            {
                "missing_pairs": sorted(planned - selected),
                "all": metrics(records),
                **{alias: metrics([r for r in records if r["generator"] == alias]) for alias in JUDGE},
            },
            indent=2,
        )
    )
