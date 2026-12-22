"""Replay the frozen 100-explanation comparison. Network calls require --live."""
import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict

from app.generation.module_review import review_text
from scripts.module_audit import BASE, CLAUDE, JUDGE, PROMPT, units
from scripts.r9_dev import ROOT as DEV
from scripts.r9_dev import collect, digest

ROOT = BASE / "r9-holdout"
FROZEN = "932bfbdad5f7099a45e699572e8caaf2036cb75f6d8103dccea21d4f1cc58b38"
PROCESSED = "60fc01aaf5451447021521df8bbbd32e0ddff847e35e0d9099e0317ae72e2c30"
MODELS = (CLAUDE, JUDGE)


def items():
    raw = (ROOT / "items.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != FROZEN:
        raise ValueError("Frozen inputs or labels changed")
    snapshot = (ROOT / "processed-4463149.json").read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != PROCESSED:
        raise ValueError("Original transformation changed")
    saved = json.loads(snapshot)
    rows = json.loads(raw)
    for row in rows:
        row["processed"] = saved.get(row["id"], row["explanation"])
    old = set()
    for path in (BASE / "packets").glob("*.json"):
        packet = json.loads(path.read_text())["packet"]
        old.update(packet["source_chunks"])
        for _, target in units(packet, controls=False):
            old.update(v for v in target.values() if isinstance(v, str))
            if isinstance(target.get("context"), dict):
                old.add(target["context"]["stem"])
    for _, passage, good, bad in json.loads((DEV / "cases.json").read_text()):
        old.update([passage, *good, *bad])
    for field in ("stem", "source", "explanation"):
        if old.intersection(row[field] for row in rows):
            raise ValueError(f"Repeated {field}")
    return rows


def batches(rows):
    rng = random.Random(259100)
    # Separate unchanged controls from interventions to avoid cross-item changes in context.
    for changed in (False, True):
        remaining = [r for r in rows if (r["explanation"] != r["processed"]) == changed]
        rng.shuffle(remaining)
        while remaining:
            group, sources = [], []
            for row in remaining[:]:
                if row["source"] not in sources:
                    sources.append(row["source"])
                    group.append(row)
                    remaining.remove(row)
                if len(group) == 4:
                    break
            rng.shuffle(sources)
            yield group, sources


def payload(group, sources, clean, patched=False):
    targets = {}
    for i, row in enumerate(group, 1):
        context = {key: row[key] for key in ("stem", "choices", "selected")}
        text = row["explanation"]
        if clean:
            text = review_text(text) if patched else row["processed"]
        targets[i] = {"context": context, "explanation": text}
    return {"sources": dict(enumerate(sources, 1)), "targets": targets}


def run(live=False, patched=False):
    groups = list(batches(items()))
    jobs = {}
    for group, sources in groups:
        for model in MODELS:
            for clean in (False, True):
                data = payload(group, sources, clean, patched)
                jobs[digest(model, PROMPT, data)] = (model, PROMPT, data)
    results = collect(jobs, ROOT / "responses.jsonl", live)
    report = {}
    for model in MODELS:
        rows = []
        for group, sources in groups:
            replies = [results[digest(model, PROMPT, payload(group, sources, clean, patched))] for clean in (False, True)]
            for row, before, after in zip(group, *replies, strict=True):
                rows.append({**row, "original": before, "cleaned": after, "source_id": sources.index(row["source"])+1})
        report[model] = summarize(rows)
    return report


def summarize(rows):
    counts = {}
    differences = defaultdict(int)
    error_ids = {"original": [], "cleaned": []}
    for row in rows:
        ok = row["label"] == "supported"
        original, cleaned = row["original"], row["cleaned"]
        outcome = ("fixed" if cleaned["ok"] == ok else "regressed") if original["ok"] != cleaned["ok"] else None
        differences[row["source"]] += int(cleaned["ok"] == ok) - int(original["ok"] == ok)
        for name, pred in (("original", original), ("cleaned", cleaned)):
            if pred["ok"] != ok:
                error_ids[name].append(row["id"])
        changed = row["processed"] != row["explanation"]
        for part in ("all", row["kind"], row["focus"], row["citation"], "changed" if changed else "unchanged"):
            c = counts.setdefault(part, Counter())
            c[row["label"]] += 1
            for name, pred in (("original", original), ("cleaned", cleaned)):
                if pred["ok"] != ok:
                    c[name + ("_false_warning" if ok else "_miss_" + row["label"])] += 1
                if pred["ok"] and pred["source"] != row["source_id"]:
                    c[name + "_wrong_source"] += 1
            if outcome:
                c[outcome] += 1
    # Each scenario supplies four dependent items. Resample whole scenarios.
    rng = random.Random(259100)
    deltas = list(differences.values())
    draws = sorted(100 * sum(rng.choices(deltas, k=len(deltas))) / len(rows) for _ in range(20000))
    return {**counts, "errors": error_ids, "accuracy_delta_pp": 100 * sum(deltas) / len(rows),
            "ci95_pp": [draws[500], draws[19500]]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--patched", action="store_true", help="Post-hoc, uses current review_text")
    args = parser.parse_args()
    print(json.dumps(run(args.live, args.patched), indent=2))
