"""Replay the archived module audit offline. Only --live may call OpenRouter."""
import argparse
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from time import sleep

import httpx
from dotenv import dotenv_values

from app.generation.review_units import PROMPT, units, validate
from scripts.r9_ablation import JUDGE, ask
from scripts.run_retrieval_200 import DATA

BASE = DATA / "module-study"
OUT = BASE / "audit"
CLAUDE = "anthropic/claude-haiku-5.5"


def ask_claude(client, payload, instruction=PROMPT):
    response = client.post("https://openrouter.ai/api/v1/chat/completions", json={
        "model": CLAUDE,
        "messages": [{"role": "system", "content": instruction},
                     {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        "provider": {"order": ["anthropic"], "allow_fallbacks": False, "data_collection": "deny"},
        "max_tokens": 8192, "response_format": {"type": "json_object"},
    })
    response.raise_for_status()
    body = response.json()
    if body["model"] != CLAUDE:
        raise ValueError(f"Unexpected judge: {body['model']}")
    if body["choices"][0]["finish_reason"] != "stop":
        raise ValueError(f"Incomplete response: {body['choices'][0]['finish_reason']}")
    return json.loads(body["choices"][0]["message"]["content"])


def batches(packet):
    passages = dict(enumerate(packet["source_chunks"], 1))
    if not passages:
        raise ValueError("No sources")
    groups = {}
    for name, target in units(packet):
        # Keep explanations and alternate choices out of the answer judge's context.
        group = name.split(".")[-1] if name.startswith(("quiz.", "practice.")) else "lesson"
        groups.setdefault(group, []).append((name, target))
    for group in groups.values():
        for start in range(0, len(group), 4):
            part = group[start:start+4]
            payload = {"sources": passages, "targets": dict(enumerate([v for _, v in part], 1))}
            yield [k for k, _ in part], payload


def collect(live=False, model=JUDGE):
    jobs = {}
    mapping = []
    for path in sorted((BASE / "packets").glob("*.json")):
        packet = json.loads(path.read_text())["packet"]
        for names, payload in batches(packet):
            digest = hashlib.sha256(json.dumps([model, PROMPT, payload]).encode()).hexdigest()
            jobs[digest] = payload
            mapping.append((path.name, names, digest))
    cache = OUT / {JUDGE: "responses.jsonl", CLAUDE: "claude.jsonl"}[model]
    results = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            digest, reply = json.loads(line)
            if digest in jobs:
                results[digest] = validate(reply, jobs[digest])
    pending = [d for d in jobs if d not in results]
    print(len(jobs), "batches,", len(pending), "pending", flush=True)
    if pending and live:
        key = os.getenv("OPENROUTER_API_KEY") or dotenv_values(DATA.parents[1] / "devops/.env")["OPENROUTER_API_KEY"]
        OUT.mkdir(exist_ok=True)
        with httpx.Client(timeout=90, headers={"Authorization": f"Bearer {key}"}) as client:
            def run(digest):
                for attempt in range(3):
                    try:
                        reply = (ask_claude(client, jobs[digest]) if model == CLAUDE
                                 else ask(client, JUDGE, PROMPT, jobs[digest]))
                        validate(reply, jobs[digest])
                        return reply
                    except (ValueError, KeyError, TypeError, RuntimeError, httpx.HTTPError) as exc:
                        if attempt == 2:
                            print(digest[:8], str(exc)[:120], flush=True)
                            return None
                        sleep(2**attempt)
            if model == CLAUDE and not results:
                digest = pending.pop(0)
                reply = ask_claude(client, jobs[digest])
                results[digest] = validate(reply, jobs[digest])
                with cache.open("a") as stream:
                    print(json.dumps([digest, reply], ensure_ascii=False), file=stream)
            with ThreadPoolExecutor(6) as pool, cache.open("a") as stream:
                for d, reply in zip(pending, pool.map(run, pending), strict=True):
                    if reply:
                        print(json.dumps([d, reply], ensure_ascii=False), file=stream, flush=True)
                        results[d] = validate(reply, jobs[d])
    if len(results) != len(jobs) or not jobs:
        raise ValueError(f"Incomplete audit: {len(results)}/{len(jobs)}")
    return {(path, name): item for path, names, d in mapping
            for name, item in zip(names, results[d], strict=True)}


def counts(rows):
    """Report controls separately so detection does not inflate the module warning rate."""
    totals = {}
    for (_, name), verdict in rows.items():
        part, *_, suffix = name.split(".")
        key = f"{part}.{suffix}" if part in ("practice", "quiz") else part
        result = totals.setdefault(key, {"flagged": 0, "total": 0})
        result["total"] += 1
        result["flagged"] += int(not verdict["ok"])
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", choices=(CLAUDE, JUDGE), default=JUDGE)
    args = parser.parse_args()
    rows = collect(args.live, args.model)
    print(json.dumps(counts(rows), indent=2))
