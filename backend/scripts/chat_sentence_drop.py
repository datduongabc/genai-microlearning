"""How much of a chat answer the sentence filter removes.

Since the chat sends only sentences that cite a passage of its prompt (app.chat.service.stream_answer), a
sentence without a valid citation is dropped, and an answer with none left becomes "not covered". This asks
each question once, without history, pinned to one alias with the gateway's fallbacks off, and records the
model's raw text next to what the reader gets.

Stored passages: each row of the 2026-11-07 run (docs/measurements/chat-eval/) carries the eight passages its
answer was given, which are replayed as they are. They keep their order but not their database ids or
locators, so the prompt labels them without a page or slide.

    PYTHONPATH=. python scripts/chat_sentence_drop.py --alias openai-fast \\
        --answers ../docs/measurements/chat-eval/answers-gemini-fast-v2.jsonl \\
        --out ../docs/measurements/chat-sentence-drop/luna.jsonl

Retrieved passages: a row with a course_id and no passages is searched as the chat searches
(retrieve_for_chat, eight passages); run it with DATABASE_URL, the owner's URL. --instruction swaps the chat's
answer rules for the text of a file, to compare two versions of them on the same questions.

Questions already in the output file are skipped, so a run that stops can be resumed.
"""

import argparse
import asyncio
import json
import re
import time
import uuid
from pathlib import Path

from app.chat import service
from app.db import SessionLocal
from app.llm.gateway import experiment_mode, using_model, waiting_on_rate_limits
from app.models import Chunk
from app.retrieval.search import retrieve_for_chat

MARKER = re.compile(r"\[[^\]]*\]")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", MARKER.sub("", text)).strip()


def _sentences(text: str) -> list[str]:
    done, tail = service._completed_sentences(text, final=True)
    return [s for s in (*done, tail) if any(ch.isalnum() for ch in MARKER.sub("", s))]


def _passages(row: dict) -> list[Chunk]:
    if "contexts" in row:
        return [Chunk(id=uuid.uuid4(), content=text, source_ref="", chunk_index=i)
                for i, text in enumerate(row["contexts"])]
    chunks, _ = retrieve_for_chat(SessionLocal(), uuid.UUID(row["course_id"]), row["question"], top_k=8)
    return chunks


async def _ask(question: str, chunks: list[Chunk], usage: dict) -> tuple[str, service.ChatAnswer]:
    raw: list[str] = []
    real = service.stream_text

    async def recorded(*args, **kwargs):
        async for piece in real(*args, **kwargs):
            raw.append(piece)
            yield piece

    service.stream_text = recorded
    try:
        final = None
        async for part in service.stream_answer(question, chunks, [], usage=usage):
            if isinstance(part, service.ChatAnswer):
                final = part
    finally:
        service.stream_text = real
    return "".join(raw), final


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--answers", type=Path, required=True, help="JSON lines, or a JSON list, of questions")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--instruction", type=Path, help="answer rules to use in place of the chat's own")
    args = parser.parse_args()
    text = args.answers.read_text(encoding="utf-8")
    rows = json.loads(text) if text.lstrip().startswith("[") else [json.loads(line) for line in text.splitlines()
                                                                    if line.strip()]
    if args.instruction:
        service.CHAT_STREAM_INSTRUCTION = args.instruction.read_text(encoding="utf-8")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["chunk_id"] for line in args.out.read_text(encoding="utf-8").splitlines()
            if line.strip()} if args.out.exists() else set()
    with args.out.open("a", encoding="utf-8") as sink:
        for number, row in enumerate(rows, 1):
            if row["chunk_id"] in done:
                continue
            started = time.perf_counter()
            usage: dict = {}
            with experiment_mode(), using_model(args.alias), waiting_on_rate_limits():
                chunks = _passages(row)
                raw, final = asyncio.run(_ask(row["question"], chunks, usage))
            not_covered = final.answer in (service.not_covered("vi"), service.not_covered("en"))
            record = {
                "chunk_id": row["chunk_id"], "course": row["course"], "question": row["question"],
                "contexts": [c.content for c in chunks],
                "raw": raw, "answer": final.answer, "citations": len(final.citations),
                "raw_sentences": len(_sentences(raw)), "kept_sentences": 0 if not_covered else len(_sentences(final.answer)),
                "raw_chars": len(_plain(raw)), "kept_chars": 0 if not_covered else len(_plain(final.answer)),
                "not_covered": not_covered, "alias": args.alias, "instruction": str(args.instruction or "chat"),
                "served_model": usage.get("served_model"), "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "seconds": round(time.perf_counter() - started, 2),
            }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            print(f"{number}/{len(rows)} {row['course']}: sentences {record['kept_sentences']}/{record['raw_sentences']}, "
                  f"chars {record['kept_chars']}/{record['raw_chars']}, model {record['served_model']}", flush=True)


if __name__ == "__main__":
    main()
