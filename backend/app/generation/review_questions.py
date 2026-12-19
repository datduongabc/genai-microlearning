"""Câu hỏi ôn tập dựa trên tài liệu, kiểm theo cùng quy trình với quiz."""

import contextvars
import json
import time
import unicodedata
import uuid
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from sqlalchemy.orm import Session

from app import timing
from app.config import settings
from app.generation.checkpoint import Checkpoint, capture_step
from app.generation.media_common import llm_cost, run_generation_step, values_kept_across_commits
from app.generation.module_generation_pipeline import (
    MAX_REBALANCES,
    _Asked,
    _finish_questions,
    _state_in,
    _state_out,
    generation_payload_of,
    learning_objective_of,
)
from app.generation.quiz_graph import LENGTH_TELL_FEEDBACK, generate_quiz_question
from app.llm import catalog
from app.llm.gateway import capture_models, using_model
from app.models import ComponentType, Job, MediaStatus, Module, ReviewSet
from app.retrieval.search import ChunkScope

REVIEW_QUESTIONS_PER_CONCEPT = 3


def _stem_key(stem: str) -> str:
    normalized = unicodedata.normalize("NFKC", stem).casefold()
    return " ".join("".join(" " if unicodedata.category(c).startswith("P") else c for c in normalized).split())


def _question_and_answer(stem: str, choices: list[str], correct_index: int) -> dict[str, str]:
    return {"stem": stem, "answer": choices[correct_index]}


def _module_questions(module: Module, concepts: list[str]) -> dict[str, list[dict[str, str]]]:
    earlier = {target: [] for target in concepts}
    for component in module.components:
        if component.type == ComponentType.practice:
            practice = [_question_and_answer(q.stem, q.choices["options"], int(q.answer_key))
                        for q in component.questions]
            for questions in earlier.values():
                questions.extend(practice)
        elif component.type == ComponentType.quiz:
            metadata = component.content.get("questions", [])
            for q in component.questions:
                if 0 <= q.position < len(metadata):
                    target = metadata[q.position].get("target")
                    if target in earlier:
                        earlier[target].append(_question_and_answer(q.stem, q.choices["options"], int(q.answer_key)))
    return earlier


def generate_review_questions(
    db: Session, set_id: uuid.UUID, before_save: Callable[[], None] | None = None,
    checkpoint: Checkpoint | None = None,
) -> None:
    started = time.perf_counter()
    with values_kept_across_commits(db), timing.capture_timings() as spans, capture_models() as served:
        review_set = db.get(ReviewSet, set_id)
        if review_set is None:
            raise ValueError("Không tìm thấy bộ câu hỏi ôn tập.")
        module = db.get(Module, review_set.module_id)
        lo = learning_objective_of(module)
        course_id = module.course_id
        scope = ChunkScope(module.document_id)
        concepts = review_set.concepts
        earlier = _module_questions(module, concepts)
        instructions = generation_payload_of(db, module.id)["custom_instructions"]
        language = review_set.output_language
        alias = review_set.model_alias
        db.commit()
        alias = catalog.served_or_default(alias)

        def ask(target: str, questions: list[dict[str, str]], feedback: str | None = None) -> dict:
            known = {_stem_key(q["stem"]) for q in questions}
            for _ in range(2):
                state = generate_quiz_question(
                    db, course_id, target, lo, "quiz", scope, feedback=feedback, self_check=True,
                    output_language=language, custom_instructions=instructions, earlier_questions=questions,
                )
                q = state.get("question")
                if q is None or _stem_key(q.stem) not in known:
                    return state
            return {}

        def step(target: str) -> str:
            return f"review:{target}"

        records = {}
        for target in earlier:
            saved = checkpoint.get(step(target)) if checkpoint is not None else None
            records[target] = saved if saved is not None else {"states": [], "slots": 0, "rebalances": 0}

        def generate_slot(target: str, questions: list[dict[str, str]]) -> tuple[dict, dict]:
            with capture_step() as provenance:
                state = ask(target, questions)
            return state, provenance

        with using_model(alias), ThreadPoolExecutor(max_workers=settings.question_concurrency) as pool:
            def submit(target: str):
                saved = [state["question"] for state in records[target]["states"]]
                questions = earlier[target] + [
                    _question_and_answer(q["stem"], q["choices"], q["correct_index"]) for q in saved
                ]
                return pool.submit(contextvars.copy_context().run, generate_slot, target, questions)

            pending = {submit(target): target for target, record in records.items()
                       if record["slots"] < REVIEW_QUESTIONS_PER_CONCEPT}
            failed = []
            # Save each slot before asking the next one. A failed concept can resume mid-way, and
            # other concepts can finish independently. Only this thread writes the checkpoint.
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    target = pending.pop(future)
                    if future.exception() is not None:
                        failed.append(future)
                        continue
                    state, provenance = future.result()
                    record = records[target]
                    record["slots"] += 1
                    if state.get("question") is not None:
                        record["states"].append(_state_out(state))
                    if checkpoint is not None:
                        checkpoint.put(step(target), record, provenance, extend_provenance=True)
                    if record["slots"] < REVIEW_QUESTIONS_PER_CONCEPT:
                        pending[submit(target)] = target
            if failed:
                failed[0].result()

            by_concept = {
                target: [_Asked(ComponentType.quiz, target, _state_in(state)) for state in record["states"]]
                for target, record in records.items()
            }

            def rewrite(stale: _Asked) -> dict:
                target = stale.target
                questions = by_concept[target]
                other_questions = [a.state["question"] for a in questions if a is not stale]
                previous = earlier[target] + [
                    _question_and_answer(q.stem, q.choices, q.correct_index) for q in other_questions
                ]
                q = stale.state["question"]
                original = json.dumps(_question_and_answer(q.stem, q.choices, q.correct_index), ensure_ascii=False)
                feedback = f"{LENGTH_TELL_FEEDBACK}\nGiữ nguyên ý được kiểm tra trong câu cần sửa sau đây: {original}"
                with capture_step() as provenance:
                    state = ask(target, previous, feedback)
                # A later rewrite can fail, so keep this paid result in its concept's checkpoint.
                record = records[target]
                record["rebalances"] += 1
                record["states"] = [_state_out(state if a is stale and state.get("question") else a.state)
                                    for a in questions]
                if checkpoint is not None:
                    checkpoint.put(step(target), record, provenance, extend_provenance=True)
                return state

            asked = [a for questions in by_concept.values() for a in questions]
            used_rebalances = sum(record["rebalances"] for record in records.values())
            _finish_questions(asked, rewrite, rebalances=MAX_REBALANCES - used_rebalances)

        questions = []
        for item in asked:
            state = item.state
            q = state["question"]
            questions.append({
                "id": str(uuid.uuid4()), "target": item.target, "stem": q.stem.strip(),
                "choices": [choice.strip() for choice in q.choices],
                "correct_index": q.correct_index, "explanation": q.explanation, "citations": state.get("citations", []),
                "author": "model", "flag": state.get("fail_reason"), "blocking": state.get("blocking", False),
            })
        if before_save is not None:
            before_save()
        review_set.questions = questions
        review_set.model_alias = alias
        prior_seconds = checkpoint.prior_seconds if checkpoint is not None else 0
        review_set.cost = {**llm_cost(spans), "seconds": round(prior_seconds + time.perf_counter() - started, 1)}
        review_set.served_models = list(served)
        review_set.status = MediaStatus.draft
        review_set.error = None
        db.commit()


def run_review_step(job: Job) -> None:
    run_generation_step(job, "review_set_id", generate_review_questions, with_checkpoint=True)
