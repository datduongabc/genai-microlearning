"""Paired R9 prompt trial on synthetic development data, never on archived modules."""
import argparse
import hashlib
import json
import os
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import sleep

import httpx
from dotenv import dotenv_values

from app.generation.module_review import review_text
from scripts.module_audit import BASE, CLAUDE, JUDGE, PROMPT, ask, ask_claude, validate

ROOT = BASE / "r9-dev"
CANDIDATE = PROMPT + """
Before deciding, check each qualifier separately. Try a counterexample consistent with all passages.
Reject an added cause, property or universal assertion that is merely plausible. A one-way rule
does not imply its converse. Check endpoints, domains, units, denominators and 'all' versus 'some'.
Accept renamed variables with unchanged domain, valid deductions, and hypothetical examples
that instantiate the rule. A citation marker such as S7, [S7] or (S7) belongs to a different
numbering system. Disregard it entirely, even in an explanation. Select evidence by content.
If any clause fails, identify that specific clause in the reason."""
PROMPTS = {"baseline": PROMPT, "candidate": CANDIDATE}


def batches():
    cases = json.loads((ROOT / "cases.json").read_text())
    rng = random.Random(259)
    # No batch contains contrasting claims about the same rule.
    groups = [[] for _ in range(16)]
    for i, (category, passage, positive, negative) in enumerate(cases):
        labels = [(claim, ok) for ok, claims in [(True, positive), (False, negative)] for claim in claims]
        rng.shuffle(labels)
        for offset, (claim, ok) in enumerate(labels):
            groups[(i % 4) * 4 + offset].append((category, passage, claim, ok))
    for group in groups:
        sources = [r[1] for r in group]
        rng.shuffle(sources)
        rng.shuffle(group)
        yield ({"sources": dict(enumerate(sources, 1)),
                "targets": {i: {"claim": r[2]} for i, r in enumerate(group, 1)}},
               [(r[0], r[3], sources.index(r[1])+1) for r in group])


def digest(model, prompt, payload):
    return hashlib.sha256(json.dumps([model, prompt, payload]).encode()).hexdigest()


def variants(payload):
    for name, prompt in PROMPTS.items():
        yield name, prompt, payload
    cleaned = {i: {"claim": review_text(t["claim"])} for i, t in payload["targets"].items()}
    yield "cleaned", PROMPT, {**payload, "targets": cleaned}


def run(live=False):
    jobs = {digest(model, prompt, payload): (model, prompt, payload)
            for raw, _ in batches() for model in (CLAUDE, JUDGE) for _, prompt, payload in variants(raw)}
    return summarize(collect(jobs, ROOT / "responses.jsonl", live))


def collect(jobs, cache, live=False):
    results = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            key, reply = json.loads(line)
            if key in jobs:
                results[key] = validate(reply, jobs[key][2])
    pending = [key for key in jobs if key not in results]
    print(len(pending), "pending", flush=True)
    if live and pending:
        token = os.getenv("OPENROUTER_API_KEY") or dotenv_values(BASE.parents[2] / "devops/.env")["OPENROUTER_API_KEY"]
        with httpx.Client(timeout=90, headers={"Authorization": f"Bearer {token}"}) as client:
            def request(key):
                model, prompt, payload = jobs[key]
                for attempt in range(3):
                    try:
                        reply = (ask_claude(client, payload, prompt) if model == CLAUDE
                                 else ask(client, model, prompt, payload))
                        validate(reply, payload)
                        return reply
                    except (httpx.HTTPError, ValueError, RuntimeError, KeyError, TypeError):
                        if attempt == 2:
                            raise
                        sleep(2**attempt)
            with ThreadPoolExecutor(5) as pool, cache.open("a") as stream:
                for key, reply in zip(pending, pool.map(request, pending), strict=True):
                    results[key] = validate(reply, jobs[key][2])
                    print(json.dumps([key, reply], ensure_ascii=False), file=stream, flush=True)
    if len(results) != len(jobs):
        raise ValueError("Incomplete trial")
    return results


def summarize(results):
    report = {}
    for model in (CLAUDE, JUDGE):
        counts = {}
        for payload, expected in batches():
            predictions = [results[digest(model, p, data)] for _, p, data in variants(payload)]
            for (category, ok, source), old, new, cleaned in zip(expected, *predictions, strict=True):
                for part in ("all", category):
                    c = counts.setdefault(part, Counter())
                    c["positive" if ok else "negative"] += 1
                    for name, pred in (("baseline", old), ("candidate", new), ("cleaned", cleaned)):
                        if pred["ok"] != ok:
                            c[name + ("_false_warning" if ok else "_miss")] += 1
                        if pred["ok"] and pred["source"] != source:
                            c[name + "_wrong_source"] += 1
                    if old["ok"] != cleaned["ok"]:
                        c["cleaned_fixed" if cleaned["ok"] == ok else "cleaned_regressed"] += 1
                    if old["ok"] != new["ok"]:
                        c["fixed" if new["ok"] == ok else "regressed"] += 1
        report[model] = counts
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    print(json.dumps(run(parser.parse_args().live), indent=2))
