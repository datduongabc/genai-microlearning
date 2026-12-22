"""The check to run before releasing a change to the chat's prompt or its model: the standard questions, compared
with the last accepted run.

    PYTHONPATH=. python scripts/chat_release_check.py            # compares, exits 1 when quality has dropped
    PYTHONPATH=. python scripts/chat_release_check.py --accept   # and makes this run the new baseline

It costs one call to the chat model per question, 35 in all. No database is needed: each question brings the
passages the chat once found for it (docs/measurements/chat-eval), so a run differs from the last only by the
prompt and the model. It does not measure the search, nor module generation.

25 questions, 5 per subject, can be answered from their passages. 10 are given another subject's passages, where
the only right answer is "not covered". What is counted needs no second model to judge it:

  answered      the 25 that got an answer rather than "not covered"
  cited_source  the 25 whose answer cites the passage the question was written from
  refused       the 10 that got "not covered"
  invented      answers that name a source which was not in the prompt (lower is better)

tests/unit/test_chat_release_check.py fails when the prompt or the default model is not the baseline's, so a
change to either cannot be merged before this has been run and accepted."""

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path

import yaml

from app.chat import service
from app.config import settings
from app.llm.gateway import experiment_mode, using_model
from app.models import Chunk

MEASUREMENTS = Path(__file__).resolve().parents[2] / "docs/measurements"
QUESTIONS = MEASUREMENTS / "chat-eval/answers-gemini-fast-v2.jsonl"
BASELINE = MEASUREMENTS / "chat-release/baseline.json"
PER_SUBJECT = 5
CROSSED_PER_SUBJECT = 2
# Two runs of one prompt differ by a question or two: a model does not answer the same way twice.
TOLERANCE = 2
HIGHER_IS_BETTER = {"answered": True, "cited_source": True, "refused": True, "invented": False}
CONCURRENT = 5


def cases(path: Path = QUESTIONS) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    subjects = [list(group) for _, group in groupby(sorted(rows, key=lambda r: r["course"]), key=lambda r: r["course"])]
    chosen = []
    for i, subject in enumerate(subjects):
        for row in subject[:PER_SUBJECT]:
            chosen.append({"question": row["question"], "passages": row["contexts"],
                           "source": row["context_ids"].index(row["chunk_id"])})
        for row, other in zip(subject, subjects[(i + 1) % len(subjects)][:CROSSED_PER_SUBJECT], strict=False):
            chosen.append({"question": row["question"], "passages": other["contexts"], "source": None})
    return chosen


async def _ask(case: dict, slots: asyncio.Semaphore) -> dict:
    chunks = [Chunk(id=uuid.uuid4(), content=text, source_ref="") for text in case["passages"]]
    async with slots:
        final = None
        async for part in service.stream_answer(case["question"], chunks, []):
            if isinstance(part, service.ChatAnswer):
                final = part
    cited = {c.chunk_id for c in final.citations}
    return {
        "question": case["question"], "in_course": case["source"] is not None, "answer": final.answer,
        "covered": final.answer not in (service.NOT_COVERED, service.NOT_COVERED_EN),
        "cited_source": case["source"] is not None and str(chunks[case["source"]].id) in cited,
        "invented": final.invented > 0,
    }


async def ask_all(chosen: list[dict]) -> list[dict]:
    slots = asyncio.Semaphore(CONCURRENT)
    return list(await asyncio.gather(*(_ask(case, slots) for case in chosen)))


def score(answers: list[dict]) -> dict[str, int]:
    return {
        "answered": sum(a["in_course"] and a["covered"] for a in answers),
        "cited_source": sum(a["cited_source"] for a in answers),
        "refused": sum(not a["in_course"] and not a["covered"] for a in answers),
        "invented": sum(a["invented"] for a in answers),
    }


def drops(baseline: dict[str, int], now: dict[str, int]) -> list[str]:
    """The measures worse than the baseline by more than chance explains."""
    return [name for name, higher in HIGHER_IS_BETTER.items()
            if (baseline[name] - now[name] if higher else now[name] - baseline[name]) > TOLERANCE]


def gateway_model(alias: str) -> str:
    """The provider's model behind an alias, which can change while the alias stays."""
    config = yaml.safe_load((MEASUREMENTS.parents[1] / "devops/gateway/config.yaml").read_text(encoding="utf-8"))
    return next(d["litellm_params"]["model"] for d in config["model_list"] if d["model_name"] == alias)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--accept", action="store_true", help="save this run as the baseline, even if it is worse")
    parser.add_argument("--answers", type=Path, help="also write each answer here, to read what changed")
    args = parser.parse_args()
    alias = settings.llm_model
    # A fallback answering for the model under test would hide what is being measured.
    with experiment_mode(), using_model(alias):
        answers = asyncio.run(ask_all(cases()))
    if args.answers:
        args.answers.write_text(json.dumps(answers, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    now = score(answers)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    before = baseline["results"]
    for name, value in now.items():
        print(f"{name:13} {value:3}  before: {before[name] if before else 'not measured'}")
    worse = drops(before, now) if before else []
    print(f"prompt {service.PROMPT_VERSION}, model {alias} ({gateway_model(alias)})")
    if args.accept:
        BASELINE.write_text(json.dumps({
            "prompt_version": service.PROMPT_VERSION, "alias": alias, "model": gateway_model(alias),
            "measured_at": datetime.now(UTC).date().isoformat(), "results": now,
        }, indent=2) + "\n", encoding="utf-8")
        print(f"baseline written to {BASELINE}")
        return 0
    if worse:
        print(f"WORSE than the baseline by more than {TOLERANCE}: {', '.join(worse)}", file=sys.stderr)
        return 1
    if not before:
        print("There is no baseline to compare with: read the answers, then run again with --accept.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
