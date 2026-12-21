"""Replay the frozen 100-explanation comparison. Network calls require --live."""
import argparse
import hashlib
import json
import random
from collections import Counter

from app.generation.module_review import review_text
from scripts.module_audit import BASE, CLAUDE, JUDGE, PROMPT, units
from scripts.r9_dev import ROOT as DEV
from scripts.r9_dev import collect, digest

ROOT = BASE / "r9-holdout"
FROZEN = "932bfbdad5f7099a45e699572e8caaf2036cb75f6d8103dccea21d4f1cc58b38"
MODELS = (CLAUDE, JUDGE)


def items():
    raw = (ROOT / "items.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != FROZEN:
        raise ValueError("Frozen inputs or labels changed")
    rows = json.loads(raw)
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
        remaining = [r for r in rows if (r["explanation"] != review_text(r["explanation"])) == changed]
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


def payload(group, sources, clean):
    targets = {}
    for i, row in enumerate(group, 1):
        context = {key: row[key] for key in ("stem", "choices", "selected")}
        text = row["explanation"]
        targets[i] = {"context": context, "explanation": review_text(text) if clean else text}
    return {"sources": dict(enumerate(sources, 1)), "targets": targets}


def run(live=False):
    groups = list(batches(items()))
    jobs = {}
    for group, sources in groups:
        for model in MODELS:
            for clean in (False, True):
                data = payload(group, sources, clean)
                jobs[digest(model, PROMPT, data)] = (model, PROMPT, data)
    results = collect(jobs, ROOT / "responses.jsonl", live)
    report = {}
    for model in MODELS:
        rows = []
        for group, sources in groups:
            replies = [results[digest(model, PROMPT, payload(group, sources, clean))] for clean in (False, True)]
            for row, before, after in zip(group, *replies, strict=True):
                rows.append({**row, "original": before, "cleaned": after, "source_id": sources.index(row["source"])+1})
        report[model] = summarize(rows)
    return report


def summarize(rows):
    counts = {}
    for row in rows:
        ok = row["label"] == "supported"
        original, cleaned = row["original"], row["cleaned"]
        outcome = ("fixed" if cleaned["ok"] == ok else "regressed") if original["ok"] != cleaned["ok"] else None
        changed = review_text(row["explanation"]) != row["explanation"]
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
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    print(json.dumps(run(parser.parse_args().live), indent=2))
