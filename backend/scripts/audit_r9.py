"""Audit existing R9 JSONL offline and prepare blinded evidence review."""
import argparse
import hashlib
import json
import re
from pathlib import Path

FORMULA = re.compile(r"\$\$.+?\$\$|(?<!\\)\$[^$\n]+?\$|\\\(.+?\\\)|\\\[.+?\\\]", re.DOTALL)


def calibration(pairs):
    """Unsupported is positive. Abstentions are reported outside the confusion matrix."""
    tp = fp = tn = fn = abstentions = 0
    for predicted, gold in pairs:
        if type(gold) is not bool or (predicted is not None and type(predicted) is not bool):
            raise ValueError("Labels must be booleans")
        if predicted is None:
            abstentions += 1
        elif predicted and gold:
            tn += 1
        elif predicted:
            fn += 1
        elif gold:
            fp += 1
        else:
            tp += 1
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "abstentions": abstentions,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}


def audit(rows, packets, labels=None):
    review, predictions, flags = {}, {}, {}
    if len({(r["judge"], r["judge_model"]) for r in rows}) > 1:
        raise ValueError("Separate judge runs before calibration")
    for row in rows:
        code = row["anon_id"]
        if code in review:
            raise ValueError("Use exactly one judge run per packet")
        path = packets / f"{row['pair_id']}-{row['group']}.json"
        if path.resolve().parent != packets.resolve():
            raise ValueError("Invalid packet path")
        study = json.loads(path.read_text())
        snapshot = json.dumps(study, ensure_ascii=False, separators=(",", ":")).encode()
        if hashlib.sha256(snapshot).hexdigest() != row["packet_sha256"]:
            raise ValueError(f"Packet changed: {code}")
        packet = study["packet"]
        content = packet["content_markdown"]
        evaluation = row["claim_evaluation"]
        claims = evaluation["claims"]
        inventory = []
        for claim in claims:
            start, end = claim["start"], claim["end"]
            if not 0 <= start < end <= len(content) or not content[start:end].strip():
                raise ValueError(f"Invalid span: {code}")
            identity = json.dumps([row["packet_sha256"], start, end, claim["text"]]).encode()
            key = f"{code}:{hashlib.sha256(identity).hexdigest()[:16]}"
            if key in predictions:
                raise ValueError("Duplicate claim")
            inventory.append({"id": key, "text": claim["text"], "span": content[start:end]})
            predictions[key] = claim["supported"]
        uncovered = [m.group() for m in FORMULA.finditer(content)
                     if not any(c["start"] <= m.start() and c["end"] >= m.end() for c in claims)]
        review[code] = {"content": content, "evidence": packet["source_chunks"], "claims": inventory}
        flags[code] = {"empty_extraction": bool(content.strip() and not claims),
                       "coverage": evaluation["reference"]["coverage"], "uncovered_formulas": uncovered}
    if not review:
        raise ValueError("No packets")
    result = {"packets": len(review), "claims": len(predictions), "flags": flags,
              "calibration": None}
    if labels is not None:
        if not labels or not labels.keys() <= predictions.keys():
            raise ValueError("Unknown or empty label set")
        result["calibration"] = calibration((predictions[key], value) for key, value in labels.items())
        result["labelled"] = len(labels)
    return result, review


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("packets", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.results.read_text().splitlines() if line.strip()]
    result, review = audit(rows, args.packets, json.loads(args.labels.read_text()) if args.labels else None)
    if args.review:
        with args.review.open("x", encoding="utf-8") as out:
            json.dump(review, out, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
