"""Build a blinded, offline instructor form and score completed labels against both judges."""
import argparse
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from scripts.module_audit import BASE, CLAUDE, JUDGE, collect, units

SEED = 20261221
PARTS = ("content", "example", "quiz", "practice")
LABELS = ("yes", "no", "unsure")
# Lecturers rate only the subject they teach. Every packet topic belongs to exactly one subject.
SUBJECTS = {
    "lap-trinh": ("Lập trình nâng cao", (
        "Giới thiệu Lập trình hướng đối tượng (Introduction to OOP)",
        "Giới thiệu về Tính kế thừa (Introduction to Inheritance)")),
    "giai-tich": ("Giải tích 1", ("Giới hạn của hàm số", "Khái niệm dãy số")),
    "hoc-may": ("Học máy", ("Linear Regression", "Hồi quy cục bộ (Locally Weighted Regression)")),
    "he-dieu-hanh": ("Hệ điều hành", (
        "Dịch vụ hệ điều hành (Operating System Services)", "Khái niệm tiến trình (Process Concept)")),
    "cnxhkh": ("Chủ nghĩa xã hội khoa học", (
        "Sự ra đời của Chủ nghĩa xã hội khoa học",
        ("Quan điểm cơ bản của chủ nghĩa Mác - Lênin về giai cấp công nhân và sứ mệnh lịch sử thế giới "
         "của giai cấp công nhân"))),
}


def blind(text):
    # The source IDs assigned at generation can reveal the arm and are not packet positions.
    text = re.sub(r"(?i)\btheo (?:nguồn )?S\d+,?\s*", "", text)
    return re.sub(r"[ \t]*[\[(]S\d+(?:,\s*S\d+)*[\])]", "", text).strip()


def sample():
    claude, gemini = (collect(model=model) for model in (CLAUDE, JUDGE))
    strata = defaultdict(list)
    sources = {}
    for path in sorted((BASE / "packets").glob("*.json")):
        packet = json.loads(path.read_text())["packet"]
        source_id = hashlib.sha256(json.dumps(packet["source_chunks"]).encode()).hexdigest()[:16]
        sources[source_id] = packet["source_chunks"]
        for name, target in units(packet, controls=False):
            key = (path.name, name)
            flags = (not claude[key]["ok"], not gemini[key]["ok"])
            part = name.split(".")[0]
            context = target.get("context", "")
            if isinstance(context, dict):
                # Explanations name an option by its number or by its letter, so both are shown.
                context = "\n".join([context["stem"], *[f"{i} ({chr(64 + i)}). {choice}" for i, choice in enumerate(
                    context["choices"], 1)], *([f'Đáp án đã chọn: {context["selected"]}'] if "selected" in context else [])])
            kind = next(k for k in target if k != "context")
            item = {"id": hashlib.sha256(f"{SEED}/{path.name}/{name}".encode()).hexdigest()[:16],
                    "part": part, "kind": kind, "topic": packet["topic"], "source": source_id,
                    "context": blind(context), "text": blind(target[kind])}
            strata[part, flags].append(item)
    rng = random.Random(SEED)
    items, keybook = [], {}
    for (_, flags), group in sorted(strata.items()):
        n = len(group) if flags[0] != flags[1] else min(12, len(group))
        for item in rng.sample(group, n):
            items.append(item)
            keybook[item["id"]] = (flags, len(group) / n)
    rng.shuffle(items)
    if len(keybook) != len(items) or sum(map(len, strata.values())) != 505:
        raise ValueError("Invalid sample frame")
    form = {"items": items, "sources": sources}
    form["version"] = hashlib.sha256(json.dumps(form, sort_keys=True).encode()).hexdigest()
    return form, keybook


def by_subject(form, slug):
    name, topics = SUBJECTS[slug]
    items = [item for item in form["items"] if item["topic"] in topics]
    return {"items": items, "sources": {i["source"]: form["sources"][i["source"]] for i in items},
            "subject": name, "slug": slug, "version": f'{form["version"]}/{slug}'}


def combine(form, submissions):
    """One rater's subject files as one submission, with the form cut down to what they rated.

    Strata were sampled over all subjects and keep their weights, so rates describe the rated subjects only."""
    parts = {part["version"]: part for part in [form, *(by_subject(form, slug) for slug in SUBJECTS)]}
    labels = {}
    for submission in submissions:
        part = parts.get(submission["version"])
        if part is None or set(submission["labels"]) != {item["id"] for item in part["items"]}:
            raise ValueError("Wrong version or incomplete review")
        if labels.keys() & submission["labels"].keys():
            raise ValueError("The same items were submitted twice. Score each rater separately.")
        labels |= submission["labels"]
    items = [item for item in form["items"] if item["id"] in labels]
    return {"version": form["version"], "items": items}, {"version": form["version"], "labels": labels}


def render(form):
    data = json.dumps(form, ensure_ascii=False).replace("<", "\\u003c")
    return Path(__file__).with_suffix(".html").read_text().replace("__FORM__", data)


def score(form, keybook, submission):
    labels = submission["labels"]
    if submission["version"] != form["version"] or set(labels) != set(keybook):
        raise ValueError("Wrong version or incomplete review")
    for row in labels.values():
        if not isinstance(row, dict) or any(row.get(field) not in LABELS for field in ("correct", "supported")):
            raise ValueError("Invalid or incomplete label")
    report = {}
    for part in ("all", *PARTS):
        items = [i for i in form["items"] if part == "all" or i["part"] == part]
        # Raw counts describe the reviewed sample only. Weight the model error rates below.
        counts = Counter((labels[i["id"]]["correct"], labels[i["id"]]["supported"]) for i in items)
        report[part] = {"sample_correct_by_supported": {
            a: {b: counts[a, b] for b in LABELS} for a in LABELS
        }}
        for j, model in enumerate((CLAUDE, JUDGE)):
            table = [[0.0, 0.0], [0.0, 0.0]]
            unsure = 0
            for item in items:
                flags, weight = keybook[item["id"]]
                row = labels[item["id"]]
                pair = (row["correct"], row["supported"])
                if "no" not in pair and "unsure" in pair:
                    unsure += 1
                    continue
                table[int("no" in pair)][int(flags[j])] += weight
            (tn, fp), (fn, tp) = table
            report[part][model] = {"reviewed": len(items), "indeterminate": unsure, "weighted_matrix": table,
                                   "fpr": fp / (tn + fp) if tn + fp else None,
                                   "fnr": fn / (fn + tp) if fn + tp else None}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--subject", choices=SUBJECTS, help="Only the items of one subject")
    parser.add_argument("--labels", type=Path, action="append", help="Repeat for each subject one rater did")
    args = parser.parse_args()
    form, keybook = sample()
    if args.labels:
        rated, labels = combine(form, [json.loads(path.read_text()) for path in args.labels])
        keys = {item["id"]: keybook[item["id"]] for item in rated["items"]}
        output = json.dumps(score(rated, keys, labels), indent=2) + "\n"
    else:
        output = render(by_subject(form, args.subject) if args.subject else form)
    with args.output.open("x") as stream:
        stream.write(output)
