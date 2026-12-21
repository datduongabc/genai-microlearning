"""Independent module judges. No network or CLI invocations without --live."""
import argparse
import hashlib
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep

from scripts.module_audit import BASE, OUT, PROMPT, units, validate

MODELS = ("claude-opus-5-5-medium", "gemini-4-neon-medium")
CACHE = OUT / "agy-partial"
INSTRUCTION = ("No tools, files or external knowledge. Only output one JSON object. " + PROMPT
               + "\nJudge answers without using explanations as evidence. Ignore other targets.\n")


def tasks():
    for path in sorted((BASE / "packets").glob("*.json")):
        data = json.loads(path.read_text())
        packet = data["packet"]
        targets = {k: v for k, v in units(packet) if not k.endswith(".control")}
        payload = {"sources": dict(enumerate(packet["source_chunks"], 1)),
                   "targets": dict(enumerate(targets.values(), 1))}
        prompt = INSTRUCTION + json.dumps(payload, ensure_ascii=False)
        for model in MODELS:
            digest = hashlib.sha256((model + prompt).encode()).hexdigest()
            yield model, digest, prompt, payload, data["pair_id"], data["group"], list(targets)


def run(job, exhausted):
    model, digest, prompt, payload, *_ = job
    path = CACHE / f"{digest}.json"
    if path.exists():
        validate(json.loads(path.read_text()), payload)
        return
    with tempfile.TemporaryDirectory() as cwd:
        for attempt in range(2):
            if exhausted.is_set():
                return
            try:
                result = subprocess.run(
                    ["agy", "--model", model, "--effort", "medium", "--print-timeout", "240s",
                     "--disable-slash-commands", "-p", prompt], cwd=cwd, capture_output=True,
                    text=True, timeout=260, check=True)
                raw = result.stdout.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
                reply = json.loads(raw)
                validate(reply, payload)
                path.write_text(json.dumps(reply, ensure_ascii=False, indent=2) + "\n")
                print(model, digest[:8], len(reply["items"]), flush=True)
                return
            except (ValueError, KeyError, TypeError, subprocess.SubprocessError) as err:
                print(model, digest[:8], type(err).__name__, (getattr(err, "stderr", "") or "")[-180:], flush=True)
                if "RESOURCE_EXHAUSTED" in (getattr(err, "stderr", "") or ""):
                    exhausted.set()
                    return
                if not attempt:
                    sleep(5)


def collect(live=False):
    jobs = list(tasks())
    if live:
        CACHE.mkdir(exist_ok=True)
        with ThreadPoolExecutor(4) as pool:
            stops = {model: Event() for model in MODELS}
            list(pool.map(run, jobs, (stops[job[0]] for job in jobs)))
    missing = sum(not (CACHE / f"{digest}.json").exists() for _, digest, *_ in jobs)
    if missing:
        raise ValueError(f"Missing {missing} of {len(jobs)} agy reviews. See TECH_DEBT.md")
    rows = {}
    for model, digest, _, payload, pair, group, names in jobs:
        verdicts = validate(json.loads((CACHE / f"{digest}.json").read_text()), payload)
        for name, verdict in zip(names, verdicts, strict=True):
            rows.setdefault((pair, group, name), {})[model] = not verdict["ok"]
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    print(len(collect(parser.parse_args().live)))
