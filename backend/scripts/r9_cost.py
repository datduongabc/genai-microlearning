"""Measure two concurrent judges on fixed R9 batches. Replay locally unless --live."""
import argparse
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from math import ceil, isfinite
from statistics import median
from time import perf_counter

import httpx
from dotenv import dotenv_values

from scripts.module_audit import BASE, CLAUDE, JUDGE, PROMPT, ask, ask_claude, validate
from scripts.r9_holdout import MODELS, batches, items, payload

ROOT = BASE / "r9-cost"
CACHE = ROOT / "pairs.jsonl"


def experiment():
    for group, sources in batches(items()):
        data = payload(group, sources, clean=True, patched=True)
        key = hashlib.sha256(json.dumps([PROMPT, MODELS, data]).encode()).hexdigest()
        yield key, group, data


def timed(client, model, data):
    start = perf_counter()
    try:
        reply = ask_claude(client, data) if model == CLAUDE else ask(client, model, PROMPT, data)
        validate(reply, data)
        return {"reply": reply, "seconds": perf_counter() - start}
    except (httpx.HTTPError, ValueError, KeyError, RuntimeError, TypeError, IndexError) as exc:
        return {"error": type(exc).__name__, "seconds": perf_counter() - start}


def meter(metadata):
    def record(response):
        response.read()
        body = response.json()
        usage = body.get("usage") or {}
        metadata.update(model=body.get("model"), provider=body.get("provider"), status=response.status_code,
                        cost=usage.get("cost"), input=usage.get("prompt_tokens"), output=usage.get("completion_tokens"))
    return record


def valid(pair, data):
    for model in MODELS:
        row = pair["calls"][model]
        if "error" in row or row["model"] != model or row["status"] != 200:
            return False
        validate(row["reply"], data)
        if not all(isinstance(row[k], (int, float)) and isfinite(row[k]) and row[k] >= 0
                   for k in ("cost", "seconds", "input", "output")):
            raise ValueError("Missing or invalid usage data")
    if not isfinite(pair["seconds"]) or pair["seconds"] < max(r["seconds"] for r in pair["calls"].values()):
        raise ValueError("Invalid parallel duration")
    return True


def collect(live=False):
    jobs = {key: data for key, _, data in experiment()}
    pairs, failed = {}, []
    if CACHE.exists():
        for line in CACHE.read_text().splitlines():
            pair = json.loads(line)
            key = pair["key"]
            if key not in jobs or key in pairs:
                raise ValueError("Changed inputs or duplicate pair")
            if valid(pair, jobs[key]):
                pairs[key] = pair
            else:
                failed.append(pair)
    if live and len(pairs) < len(jobs):
        token = os.getenv("OPENROUTER_API_KEY") or dotenv_values(BASE.parents[2] / "devops/.env")["OPENROUTER_API_KEY"]
        ROOT.mkdir(exist_ok=True)
        headers = {"Authorization": f"Bearer {token}"}
        meta = {m: {} for m in MODELS}
        with (
            httpx.Client(timeout=90, headers=headers, event_hooks={"response": [meter(meta[CLAUDE])]}) as claude,
            httpx.Client(timeout=90, headers=headers, event_hooks={"response": [meter(meta[JUDGE])]}) as gemini,
            ThreadPoolExecutor(2) as pool,
            CACHE.open("a") as stream,
        ):
            for key, data in jobs.items():
                if key in pairs:
                    continue
                for entry in meta.values():
                    entry.clear()
                stamp = datetime.now(UTC).isoformat()
                start = perf_counter()
                work = {m: pool.submit(timed, client, m, data)
                        for m, client in zip(MODELS, (claude, gemini), strict=True)}
                calls = {m: {**future.result(), **meta[m]} for m, future in work.items()}
                pair = {"key": key, "utc": stamp, "seconds": perf_counter() - start, "calls": calls}
                print(json.dumps(pair, ensure_ascii=False), file=stream, flush=True)
                if not valid(pair, data):
                    raise ValueError("Invalid pair, inspect recorded attempt before resuming")
                pairs[key] = pair
                print(len(pairs), "pairs", flush=True)
    if len(pairs) != len(jobs) or not jobs:
        raise ValueError(f"Incomplete benchmark: {len(pairs)}/{len(jobs)}")
    return pairs, failed


def decisions(claude, gemini):
    """True means flag. An abstention has no automatic classification."""
    return {"claude": claude, "gemini": gemini, "either": claude or gemini, "both": claude and gemini,
            "defer": claude if claude == gemini else None}


def score(rows):
    decided = [(truth, flag) for _, truth, flag in rows if flag is not None]
    fp = sum(flag and not truth for truth, flag in decided)
    fn = sum(not flag and truth for truth, flag in decided)
    return {
        "decided": len(decided), "flagged": sum(flag for _, flag in decided),
        "correct": len(decided)-fp-fn, "false_warnings": fp, "missed": fn,
        "disposition_ids": {
            "deferred": [i for i, _, flag in rows if flag is None],
            "errors": [i for i, truth, flag in rows if flag is not None and flag != truth],
        },
    }


def costs(durations, calls):
    return {"requests": len(calls), "usd": round(sum(c["cost"] for c in calls), 9),
            "input_tokens": sum(c["input"] for c in calls), "output_tokens": sum(c["output"] for c in calls),
            "median_seconds": round(median(durations), 3),
            "p95_seconds": round(sorted(durations)[ceil(.95 * len(durations)) - 1], 3)}


def summarize(pairs, failed):
    durations = []
    calls = {"claude": [], "gemini": []}
    policies = {name: [] for name in decisions(False, False)}
    for key, group, data in experiment():
        pair = pairs[key]
        durations.append(pair["seconds"])
        predictions = []
        for name, model in zip(calls, MODELS, strict=True):
            row = pair["calls"][model]
            calls[name].append(row)
            predictions.append(validate(row["reply"], data))
        for item, a, b in zip(group, *predictions, strict=True):
            for name, flag in decisions(not a["ok"], not b["ok"]).items():
                policies[name].append((item["id"], item["label"] != "supported", flag))
    resources = {name: costs([r["seconds"] for r in rows], rows) for name, rows in calls.items()}
    resources["parallel"] = costs(durations, calls["claude"] + calls["gemini"])
    return {"valid_batches": len(durations), "failed_attempts": len(failed),
            "resources": resources, "policies": {name: score(rows) for name, rows in policies.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    print(json.dumps(summarize(*collect(parser.parse_args().live)), indent=2))
