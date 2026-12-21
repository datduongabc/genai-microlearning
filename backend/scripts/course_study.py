"""Cross-course validation. Each course has a separate index and its own R9 pairs."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts import r9_ablation as r9
from scripts.eval_multihop import normalize
from scripts.shell_course import REVISION, ROOT, passages
from scripts.shell_validation import capture, load

BASE = ROOT.parent / "course-validation"
COURSES = {
    "shell-novice": (REVISION, 7),
    "git-novice": ("13568b4aa711cc24ee1373075d0b8a00abf0b453", 14),
    "sql-novice-survey": ("8d39edcaf7c3be01c705ebab273042ece2602cea", 11),
    "python-novice-inflammation": ("c3708dae3c6db02d0a6b59c8edd8548737413aa2", 12),
    "r-novice-inflammation": ("5fcf723360b816c7f187f9330357f5765bef0167", 15),
}


def location(name):
    return ROOT if name == "shell-novice" else BASE / name


def check(name):
    questions, manifest, digest = load(location(name))
    if len(questions) != 40 or sum(len(q["required"]) == 2 for q in questions) != 30:
        raise ValueError(f"{name}: expected 30 pairs and 10 singles")
    for q in questions:
        ids = q["required"]
        if not (len(ids) in (1, 2) and len(set(ids)) == len(ids) and set(ids) <= manifest.keys()
                and normalize(q["query"]) and q["answer"].strip()):
            raise ValueError(f"{name}: invalid {q}")
        q["category"] = "multi" if len(ids) == 2 else "single"
    return questions, manifest, digest


def experiment(name, source=None, stage=None):
    root = location(name)
    questions, manifest, digest = check(name)
    revision, episodes = COURSES[name]
    if source:
        archive = source / f"{name}.tgz"
        if stage == "rank":
            capture(archive, source / "cache", root, repo=name, revision=revision, episodes=episodes)
            return
    scores = json.loads((root / "scores.json").read_text())
    if scores["dataset_sha256"] != digest:
        raise ValueError("Retrieval snapshot mismatch")
    dataset = {"questions": questions}
    tasks = r9.cases(dataset, scores)
    path = root / "r9.json"
    meta = {"dataset_sha256": digest, "generator": r9.GEN, "judge": r9.JUDGE,
            "prompts": [r9.PROMPT, r9.SUPPORT, r9.CORRECT]}
    if source:
        corpus = passages(archive, name, revision, episodes)
        if {k: hashlib.sha256(v.encode()).hexdigest() for k, v in corpus.items()} != manifest:
            raise ValueError("Source changed")
        dataset["passages"] = corpus
        rows = r9.collect(dataset, tasks, source / "r9" / name)
        r9.summarize(tasks, rows)
        path.write_text(json.dumps({**meta, "rows": rows}, ensure_ascii=False, indent=2))
    saved = json.loads(path.read_text())
    if any(saved[k] != v for k, v in meta.items()):
        raise ValueError("R9 snapshot mismatch")
    return r9.summarize(tasks, saved["rows"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("course", choices=[*COURSES, "new"])
    parser.add_argument("--live", type=Path)
    parser.add_argument("--stage", choices=["rank", "r9"], default="r9")
    args = parser.parse_args()
    if args.course == "new":
        if not args.live:
            parser.error("Batch collection requires --live")
        def run_course(name):
            root = location(name)
            if not (root / "scores.json").exists():
                experiment(name, args.live, "rank")
            print(name, experiment(name, args.live if not (root / "r9.json").exists() else None), flush=True)

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(run_course, list(COURSES)[1:]))
    else:
        print(experiment(args.course, args.live, args.stage))
