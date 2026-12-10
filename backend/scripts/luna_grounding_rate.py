"""How often a module's Content fails its source check, which blocks export until the lecturer confirms it.

Since the Content check blocks the Moodle and SCORM exports (app.export.lesson.content_review_required), a
model that often fails it leaves the lecturer many modules to review before they can publish. This generates
one RAG module per document, pinned to one alias with the gateway's fallbacks off (as generate_study_pairs.py
does), and writes every saved check of each module, with the Content check's verdict and reason.

    PYTHONPATH=. python scripts/luna_grounding_rate.py <document_id>... --model openai-fast \\
        --out ../docs/measurements/luna-grounding/modules.jsonl

A document that already has a module from this alias is not generated again, so an interrupted run resumes.
"""

import argparse
import json
import sys
import uuid
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.export.lesson import content_review_required
from app.models import Document, Evaluation, Module

sys.path.insert(0, str(Path(__file__).parent))
from generate_study_pairs import generate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("document_ids", nargs="+", type=uuid.UUID)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as sink:
        for doc_id in args.document_ids:
            module_id = generate(doc_id, args.model)
            with SessionLocal() as db:
                module, doc = db.get(Module, module_id), db.get(Document, doc_id)
                checks = db.scalars(select(Evaluation).where(Evaluation.module_id == module_id)
                                    .order_by(Evaluation.criterion)).all()
                content = next((c for c in checks if c.criterion == "content_groundedness_pass"), None)
                record = {
                    "document": doc.filename, "module_id": str(module_id), "title": module.title,
                    "model_alias": (module.generation_payload or {}).get("model_alias"),
                    "content_grounded": None if content is None else content.score == 1.0,
                    "content_reason": None if content is None else content.notes,
                    "export_blocked": content_review_required(module) is not None,
                    "failed_checks": [c.criterion for c in checks if c.score == 0.0],
                    "checks": {c.criterion: c.score for c in checks},
                }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            print(f"{doc.filename}: content grounded {record['content_grounded']}, "
                  f"export blocked {record['export_blocked']}, failed {record['failed_checks']}", flush=True)


if __name__ == "__main__":
    main()
