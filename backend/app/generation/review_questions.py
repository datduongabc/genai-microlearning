"""Câu hỏi ôn tập dựa trên tài liệu, kiểm theo cùng quy trình với quiz."""

import contextvars
import json
import time
import unicodedata
import uuid
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import get_args

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import timing
from app.config import settings
from app.generation import quiz_graph
from app.generation.checkpoint import Checkpoint, capture_step
from app.generation.common import BLOOM_LEVEL_ANCHORS, IGNORE_EMBEDDED_INSTRUCTIONS, BloomLevel, source_block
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
from app.generation.objective import LearningObjective
from app.generation.quiz_graph import LENGTH_TELL_FEEDBACK, ReviewQuestionSpec, generate_quiz_question
from app.llm import catalog
from app.llm.gateway import capture_models, using_model
from app.models import ComponentType, Job, MediaStatus, Module, ReviewSet
from app.retrieval.search import ChunkScope

REVIEW_QUESTIONS_PER_CONCEPT = 3


class ReviewPoint(BaseModel):
    link: str
    facts: list[str] = Field(max_length=3)
    conclusion: str
    application_only: bool


class ReviewPlan(BaseModel):
    scope: str
    bloom_level: BloomLevel
    points: list[ReviewPoint]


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


def _plan_concept(db, course_id, target, concepts, questions, scope, lo: LearningObjective) -> dict:
    chunks = quiz_graph.retrieve(
        db, course_id, target, top_k=quiz_graph.QUESTION_TOP_K,
        candidate_k=quiz_graph.QUESTION_CANDIDATE_K, scope=scope,
    )
    material = source_block(chunks)
    plan = quiz_graph.complete_structured(
        f"{material}Khái niệm cần ôn: {target}\n"
        f"Các khái niệm khác: {json.dumps([c for c in concepts if c != target], ensure_ascii=False)}\n"
        f"Mục tiêu học tập của mô-đun: {lo.objective_text} (bloom_level={lo.bloom_level})\n"
        f"Neo hành vi của mô-đun: {BLOOM_LEVEL_ANCHORS[lo.bloom_level]}\n"
        f"Neo hành vi theo mức Bloom: {BLOOM_LEVEL_ANCHORS}\n"
        f"Câu đã hỏi và đáp án đúng: {json.dumps(questions, ensure_ascii=False)}\n"
        f"Chọn tối đa {REVIEW_QUESTIONS_PER_CONCEPT} ý đáng kiểm tra.",
        ReviewPlan,
        system_instruction=IGNORE_EMBEDDED_INSTRUCTIONS + (
            "Trước hết, dùng một hoặc hai câu trong scope để nêu khái niệm yêu cầu người học làm gì và "
            "những chủ đề nào trong các đoạn nguồn nằm ngoài phạm vi đó. "
            "Xác định bloom_level theo mục tiêu học tập và neo hành vi Bloom của mô-đun. "
            "Nếu động từ của khái niệm thuộc mức thấp hơn, dùng mức của động từ đó.\n"
            "Chỉ chọn ý mà câu trả lời cho thấy người học đã nắm hay chưa nắm chính khái niệm này. "
            "Việc xuất hiện trong cùng đoạn nguồn không đủ để một ý thuộc phạm vi. "
            "Nếu khái niệm yêu cầu chỉ ra mối liên hệ hoặc so sánh, hãy kiểm tra mối liên hệ hoặc sự "
            "so sánh giữa hai bên, không hỏi riêng danh sách hay định nghĩa của một bên.\n"
            "Với mỗi ý, ghi link là phần của khái niệm được kiểm tra, facts là 1 đến 3 dữ kiện từ "
            "các đoạn nguồn, và conclusion là điều người học cần rút ra. Không nhận xét nguồn nói hay không nói gì. "
            "Từ mức apply trở lên, conclusion phải được suy ra bằng cách kết hợp các dữ kiện hoặc "
            "vận dụng chúng vào một tình huống, không lặp lại một câu trong nguồn. "
            "Ở mức remember và understand, có thể hỏi trực tiếp một dữ kiện. Để người ra câu hỏi tự viết tình huống.\n"
            "Ưu tiên các ý khác nhau chưa được kiểm tra qua đáp án của các câu đã hỏi "
            "và đặt application_only=false. Khi hết ý chưa hỏi, chỉ chọn thêm ý đã kiểm tra thuộc "
            "chính khái niệm này và có thể vận dụng vào tình huống mới, đặt application_only=true. "
            "Trả ít ý hơn nếu không còn ý phù hợp và trả danh sách rỗng nếu không có ý nào."
        ),
    )
    points = {}
    for point in plan.points:
        key = _stem_key(point.conclusion)
        facts = [fact.strip() for fact in point.facts if _stem_key(fact)]
        if key and facts and _stem_key(point.link):
            points.setdefault(key, {
                "link": point.link.strip(), "facts": facts, "conclusion": point.conclusion.strip(),
                "application_only": point.application_only,
            })
    selected = list(points.values())[:REVIEW_QUESTIONS_PER_CONCEPT]
    levels = get_args(BloomLevel)
    # The saved source block keeps later questions on the same passages after a retry.
    return {
        "scope": plan.scope.strip(), "points": selected,
        # A concept can sit below the module's level, never above it.
        "bloom_level": min(plan.bloom_level, lo.bloom_level, key=levels.index),
        "material": material, "citations": list(dict.fromkeys(str(chunk.id) for chunk in chunks)),
    }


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

        def ask(
            target: str, questions: list[dict[str, str]], point: dict, feedback: str | None = None,
        ) -> dict:
            plan = records[target]["plan"]
            review = ReviewQuestionSpec(
                link=point["link"], facts=tuple(point["facts"]), conclusion=point["conclusion"],
                bloom_level=plan["bloom_level"], material=plan["material"], citations=tuple(plan["citations"]),
                application_only=point["application_only"],
            )
            known = {_stem_key(q["stem"]) for q in questions}
            for _ in range(2):
                state = generate_quiz_question(
                    db, course_id, target, lo, "quiz", scope, feedback=feedback, self_check=True,
                    output_language=language, custom_instructions=instructions, earlier_questions=questions,
                    review=review,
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
            # Plan again when there is nothing to continue: the plan found no points, or a deployment
            # fell in the middle of the run and the plan is from before plans had a level. What the
            # first plan cost stays counted.
            if saved is not None and not (saved["plan"]["points"] and "bloom_level" in saved["plan"]):
                saved = None
            records[target] = saved if saved is not None else {
                "plan": None, "states": [], "question_points": [], "slots": 0, "rebalances": 0,
            }

        def capture(fn, *args) -> tuple[dict, dict]:
            with capture_step() as provenance:
                result = fn(*args)
            return result, provenance

        with using_model(alias), ThreadPoolExecutor(max_workers=settings.question_concurrency) as pool:
            def submit_plan(target: str):
                return pool.submit(
                    contextvars.copy_context().run, capture, _plan_concept,
                    db, course_id, target, concepts, earlier[target], scope, lo,
                )

            def submit(target: str):
                record = records[target]
                saved = [state["question"] for state in record["states"]]
                questions = earlier[target] + [
                    _question_and_answer(q["stem"], q["choices"], q["correct_index"]) for q in saved
                ]
                point = record["plan"]["points"][record["slots"]]
                return pool.submit(contextvars.copy_context().run, capture, ask, target, questions, point)

            pending = {}
            for target, record in records.items():
                if record["plan"] is None:
                    pending[submit_plan(target)] = target
                elif record["slots"] < len(record["plan"]["points"]):
                    pending[submit(target)] = target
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
                    result, provenance = future.result()
                    record = records[target]
                    if record["plan"] is None:
                        record["plan"] = result
                    else:
                        point = record["plan"]["points"][record["slots"]]
                        record["slots"] += 1
                        if result.get("question") is not None:
                            record["question_points"].append(point)
                            record["states"].append(_state_out(result))
                    if checkpoint is not None:
                        checkpoint.put(step(target), record, provenance, extend_provenance=True)
                    if record["slots"] < len(record["plan"]["points"]):
                        pending[submit(target)] = target
            if failed:
                failed[0].result()
            # One concept without points stays empty for the lecturer to fill in.
            if not any(record["plan"]["points"] for record in records.values()):
                raise ValueError("Không tìm được ý có thể dùng để ôn tập khái niệm.")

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
                record = records[target]
                with capture_step() as provenance:
                    state = ask(target, previous, record["question_points"][questions.index(stale)], feedback)
                # A later rewrite can fail, so keep this paid result in its concept's checkpoint.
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
