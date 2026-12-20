import json
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app import timing
from app.auth.security import create_access_token
from app.config import settings
from app.db import RequestSessionLocal, SessionLocal, WorkerSessionLocal
from app.generation import quiz_graph, review_questions
from app.generation.common import BLOOM_LEVEL_ANCHORS
from app.jobs.queue import LostJob, execute_job_step, handle_job_error
from app.llm import catalog
from app.llm.gateway import replay_models, requested_model
from app.main import app
from app.models import (
    Chunk,
    ComponentType,
    Course,
    CourseMember,
    Document,
    DocumentStatus,
    Job,
    JobStatus,
    JobType,
    MediaStatus,
    Module,
    ModuleComponent,
    Question,
    ReviewSet,
    User,
)
from tests.job_helpers import claimed
from tests.unit.test_quiz_quality import BALANCED, _graph_review, answer

client = TestClient(app)
CONCEPTS = ["Nêu định nghĩa", "Phân biệt hai trường hợp", "Giải thích vai trò", "Mô tả kết quả"]


def headers(user):
    return {"Authorization": "Bearer " + create_access_token(user)}


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(catalog, "is_available", lambda alias: alias == "gemini-flash")
    with SessionLocal() as db:
        people = [User(email=f"review-{uuid.uuid4()}@example.com", name=name, hashed_password="x")
                  for name in ("owner", "teacher", "learner", "other")]
        db.add_all(people)
        db.flush()
        owner, teacher, learner, other = [person.id for person in people]
        course = Course(name="Ôn tập", owner_id=owner)
        db.add(course)
        db.flush()
        db.add_all([CourseMember(course_id=course.id, user_id=teacher, role="teacher"),
                    CourseMember(course_id=course.id, user_id=learner, role="learner")])
        doc = Document(course_id=course.id, filename="x.txt", status=DocumentStatus.embedded, raw_text="Khái niệm.")
        db.add(doc)
        db.flush()
        chunks = [Chunk(document_id=doc.id, course_id=course.id, content=f"Đoạn {i}", chunk_index=i)
                  for i in (0, 1)]
        module = Module(
            course_id=course.id, document_id=doc.id, title="Bài đọc", learning_objective="Giải thích khái niệm",
            bloom_level="understand", sub_objectives=CONCEPTS,
            generation_payload={"model_alias": "gemini-flash", "output_language": "en",
                                "custom_instructions": "Dùng tình huống ngắn."},
        )
        db.add_all([module, *chunks])
        db.flush()
        for kind, data, stem, answer_key in (
            (ComponentType.quiz, {"questions": [{"target": CONCEPTS[0]}]}, "Câu hỏi quiz?", "1"),
            (ComponentType.practice, {}, "Câu hỏi thực hành?", "2"),
        ):
            component = ModuleComponent(module_id=module.id, type=kind, content=data)
            db.add(component)
            db.flush()
            db.add(Question(component_id=component.id, position=0, stem=stem,
                            choices={"options": BALANCED.choices}, answer_key=answer_key))
        db.commit()
        ids = SimpleNamespace(course=course.id, module=module.id, document=doc.id, owner=owner, teacher=teacher,
                              learner=learner, other=other, chunks=[chunk.id for chunk in chunks])
    yield ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == ids.course).delete()
        db.query(User).filter(User.id.in_([owner, teacher, learner, other])).delete()
        db.commit()


def create(world):
    response = client.post(f"/modules/{world.module}/review-set", headers=headers(world.owner))
    assert response.status_code == 200, response.text
    set_id = uuid.UUID(response.json()["id"])
    with SessionLocal() as db:
        job_id = db.scalar(select(Job.id).where(Job.module_id == world.module))
    return set_id, job_id


def run(job_id):
    with SessionLocal() as db:
        execute_job_step(claimed(db, job_id))


def test_create_uses_module_settings_and_counts_once(world):
    path = f"/modules/{world.module}/review-set"
    assert client.get(path, headers=headers(world.teacher)).json() is None
    set_id, job_id = create(world)
    detail = client.get(path, headers=headers(world.teacher)).json()
    assert detail["id"] == str(set_id)
    assert detail["module_title"] == "Bài đọc" and detail["status"] == "generating"
    assert detail["concepts"] == [{"target": target, "questions": []} for target in CONCEPTS]
    assert client.post(path, headers=headers(world.owner)).status_code == 409
    assert client.delete(f"/review-sets/{set_id}", headers=headers(world.owner)).status_code == 409
    assert client.post(f"/review-sets/{set_id}/publish", headers=headers(world.owner)).status_code == 409
    with SessionLocal() as db:
        job, review = db.get(Job, job_id), db.get(ReviewSet, set_id)
        assert (job.job_type, job.document_id, job.module_id) == (JobType.review_generation, world.document, world.module)
        assert (review.model_alias, review.output_language) == ("gemini-flash", "en")
        assert db.get(User, world.owner).generation_count == 1


@pytest.mark.parametrize("condition", ["no-rag", "no-concepts", "quota"])
def test_creation_rejects_ineligible_modules_and_enforces_quota(world, monkeypatch, condition):
    with SessionLocal() as db:
        module = db.get(Module, world.module)
        if condition == "no-rag":
            module.generation_payload = {"use_retrieval": False}
        elif condition == "no-concepts":
            module.sub_objectives = []
        db.commit()
    if condition == "quota":
        monkeypatch.setattr(settings, "non_teacher_daily_generation_limit", 0)
    result = client.post(f"/modules/{world.module}/review-set", headers=headers(world.owner))
    assert result.status_code == (429 if condition == "quota" else 422)
    assert "ô" in result.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(ReviewSet.id).where(ReviewSet.module_id == world.module)) is None


def review_point(conclusion, application_only=False):
    return {
        "link": f"Liên hệ của {conclusion.strip()}",
        "facts": [f"Dữ kiện của {conclusion.strip()}"],
        "conclusion": conclusion,
        "application_only": application_only,
    }


@pytest.mark.parametrize("module_level,levels", [
    ("understand", ["remember", "understand", "understand", "understand"]),
    ("apply", ["remember", "understand", "apply", "apply"]),
    ("create", ["remember", "analyze", "evaluate", "create"]),
])
def test_generation_covers_all_targets_and_passes_prior_questions_and_answers(world, monkeypatch, module_level, levels):
    set_id, job_id = create(world)
    with SessionLocal() as db:
        db.get(Module, world.module).bloom_level = module_level
        db.commit()
        chunks = [db.get(Chunk, chunk_id) for chunk_id in reversed(world.chunks)]
        db.expunge_all()
    queries, prompts = [], defaultdict(list)
    planned = {
        CONCEPTS[0]: ["Ý thứ nhất"],
        CONCEPTS[1]: ["Ý thứ nhất", "Ý thứ hai"],
        CONCEPTS[2]: [" ", " Ý thứ nhất ", "ý THỨ nhất!", "Ý thứ hai", "Ý thứ ba", "Ý thứ tư"],
        CONCEPTS[3]: ["Ý đã hỏi"],
    }
    selected = [["Ý thứ nhất"], ["Ý thứ nhất", "Ý thứ hai"],
                ["Ý thứ nhất", "Ý thứ hai", "Ý thứ ba"], ["Ý đã hỏi"]]
    levels_by_target = dict(zip(CONCEPTS, levels, strict=True))
    calls = Counter()

    def retrieve(db, course_id, query, *, scope, **kwargs):
        assert course_id == world.course and scope.document_id == world.document
        queries.append(query)
        return chunks

    def model(prompt, schema, system_instruction, **kwargs):
        calls[schema] += 1
        timing.record("llm", 0, cost_usd=0.001, prompt_tokens=2, completion_tokens=1)
        replay_models([{"requested_alias": requested_model(), "served_model": schema.__name__}])
        if schema is review_questions.ReviewPlan:
            target = prompt.split("Khái niệm cần ôn: ", 1)[1].splitlines()[0]
            assert f"Giải thích khái niệm (bloom_level={module_level})" in prompt
            assert BLOOM_LEVEL_ANCHORS[module_level] in prompt
            assert list(schema.model_fields) == ["scope", "bloom_level", "points"]
            assert list(review_questions.ReviewPoint.model_fields) == ["link", "facts", "conclusion", "application_only"]
            assert all(chunk.content in prompt for chunk in chunks)
            assert json.dumps([c for c in CONCEPTS if c != target], ensure_ascii=False) in prompt
            history = json.loads(prompt.split("Câu đã hỏi và đáp án đúng: ", 1)[1].splitlines()[0])
            expected = {"Câu hỏi thực hành?": BALANCED.choices[2]}
            if target == CONCEPTS[0]:
                expected["Câu hỏi quiz?"] = BALANCED.choices[1]
            assert len(history) == len(expected)
            assert {q["stem"]: q["answer"] for q in history} == expected
            points = [
                review_point(point, point in {"Ý thứ ba", "Ý đã hỏi"})
                for point in planned[target]
            ]
            if target == CONCEPTS[2]:
                points.insert(0, {**review_point("Thiếu dữ kiện"), "facts": [" "]})
            return schema(scope=target, bloom_level=levels_by_target[target], points=points)
        if schema is quiz_graph.OptionTruthReview:
            return schema(options=[{"reason": "Cần thêm dữ kiện", "verdict": "unsure"}] * 4)
        if schema is quiz_graph.GroundednessAnswerabilityCheck:
            assert "Thừa nhận dữ kiện giả định đã cho trong stem." in system_instruction
            target = prompt.split("ĐIỀU CẦN KIỂM (target sub-objective): ", 1)[1].splitlines()[0]
            assert f"BLOOM_LEVEL ĐÃ KHAI BÁO: {levels_by_target[target]}\n" in prompt
        if schema is not quiz_graph.QuizQuestion:
            return answer(schema, _graph_review())
        assert requested_model() == "gemini-flash"
        assert "MODE: quiz" in prompt and "Giải thích khái niệm" in prompt
        assert "Dùng tình huống ngắn." in system_instruction
        assert "đoạn mã cụ thể" not in system_instruction
        assert "Không hỏi điều không thể kết luận từ dữ kiện của câu hỏi và kiến thức trong tài liệu." in prompt
        assert ("Đáp án đúng phải được tài liệu xác nhận hoặc suy ra trực tiếp từ kiến thức được "
                "tài liệu xác nhận và dữ kiện đã cho trong câu hỏi.") in prompt
        assert 'Câu hỏi, các phương án và lời giải thích không được nhắc đến "tài liệu" hay "nguồn".' in prompt
        assert "Phương án sai phải sai theo dữ kiện của câu hỏi và kiến thức đã được tài liệu xác nhận." in prompt
        assert "chỉ bị coi là sai ở quan hệ nguyên nhân giữa các vế." in prompt
        assert all(chunk.content in prompt for chunk in chunks)
        target = prompt.split("ĐIỀU CẦN KIỂM: ", 1)[1].splitlines()[0]
        level = levels_by_target[target]
        assert f"Mức Bloom của khái niệm cần ôn: {level}. {BLOOM_LEVEL_ANCHORS[level]}" in prompt
        prompts[target].append(prompt)
        return BALANCED.model_copy(update={"stem": f"{target} tình huống {len(prompts[target])}?"})

    monkeypatch.setattr(quiz_graph, "retrieve", retrieve)
    monkeypatch.setattr(quiz_graph, "complete_structured", model)
    run(job_id)
    assert set(prompts) == set(CONCEPTS)
    assert Counter(queries) == Counter(CONCEPTS)
    assert calls == {
        review_questions.ReviewPlan: 4, quiz_graph.QuizQuestion: 7, quiz_graph.OptionReview: 7,
        quiz_graph.GroundednessAnswerabilityCheck: 7, quiz_graph.OptionTruthReview: 7,
    }
    points_by_target = dict(zip(CONCEPTS, selected, strict=True))
    for target, calls in prompts.items():
        assert len(calls) == len(points_by_target[target])
        module_questions = {"Câu hỏi thực hành?": BALANCED.choices[2]}
        if target == CONCEPTS[0]:
            module_questions["Câu hỏi quiz?"] = BALANCED.choices[1]
        review_history = []
        for i, prompt in enumerate(calls, 1):
            conclusion = points_by_target[target][i - 1]
            assert f"Phần khái niệm cần kiểm: Liên hệ của {conclusion}\n" in prompt
            assert f"Dữ kiện từ tài liệu: [\"Dữ kiện của {conclusion}\"]\n" in prompt
            assert f"Kết luận người học cần rút ra: {conclusion}\n" in prompt
            for other in set(planned[target] + ["Thiếu dữ kiện"]) - {conclusion}:
                if other.strip():
                    assert other not in prompt
            deep = levels_by_target[target] not in {"remember", "understand"}
            assert ("Nêu ngắn gọn các dữ kiện của một tình huống cụ thể" in prompt) == deep
            assert ("Viết phương án sai dưới dạng các kết luận sai từ cùng tình huống." in prompt) == deep
            assert ("tình huống khác các câu đã hỏi" in prompt) == (conclusion in {"Ý thứ ba", "Ý đã hỏi"})
            history = json.loads(prompt.split("\nCác câu đã hỏi về mục tiêu này và đáp án đúng: ", 1)[1].splitlines()[0])
            assert {q["stem"]: q["answer"] for q in history[:len(module_questions)]} == module_questions
            assert history[len(module_questions):] == review_history
            review_history.append({
                "stem": f"{target} tình huống {i}?", "answer": BALANCED.choices[BALANCED.correct_index],
            })
    detail = client.get(f"/review-sets/{set_id}", headers=headers(world.owner)).json()
    assert detail["status"] == "draft" and detail["blocking_count"] == 0
    for group in detail["concepts"]:
        assert len(group["questions"]) == len(points_by_target[group["target"]])
        for q in group["questions"]:
            assert q["choices"][q["correct_index"]] == BALANCED.choices[BALANCED.correct_index]
            assert [source["chunk_id"] for source in q["sources"]] == [str(c.id) for c in chunks]
    with SessionLocal() as db:
        assert db.get(Job, job_id).status == JobStatus.done
        saved = db.get(ReviewSet, set_id)
        assert saved.cost == {
            "calls": 32, "priced_calls": 32, "usd": 0.032, "seconds": saved.cost["seconds"],
            "prompt_tokens": 64, "completion_tokens": 32,
        }
        assert Counter(entry["served_model"] for entry in saved.served_models) == {
            "ReviewPlan": 4, "QuizQuestion": 7, "OptionReview": 7,
            "GroundednessAnswerabilityCheck": 7, "OptionTruthReview": 7,
        }


@pytest.fixture
def fixed_plans(monkeypatch):
    plans = Counter()

    def model(prompt, schema, **kwargs):
        assert schema is review_questions.ReviewPlan
        target = prompt.split("Khái niệm cần ôn: ", 1)[1].splitlines()[0]
        plans[target] += 1
        timing.record("llm", 0, cost_usd=0.002)
        replay_models([{"requested_alias": requested_model(), "served_model": "ReviewPlan"}])
        return schema(scope=target, bloom_level="understand", points=[review_point(f"Ý {i}", i == 2) for i in (1, 2, 3)])

    monkeypatch.setattr(quiz_graph, "retrieve", lambda *a, **kw: [])
    monkeypatch.setattr(quiz_graph, "complete_structured", model)
    return plans


def test_duplicate_is_retried_once_then_dropped_and_length_tells_are_rebalanced(world, monkeypatch, fixed_plans):
    set_id, job_id = create(world)
    calls, rewrites = Counter(), []
    long_answer = "đáp án dài hơn các phương án khác"

    def model(db, course_id, target, *args, feedback, earlier_questions, review, **kwargs):
        if feedback:
            stem = f"{target} {3 + len(rewrites)}?"
            assert review.conclusion == f"Ý {2 + len(rewrites)}"
            assert review.application_only == (not rewrites)
            sibling = f"{target} {4 - len(rewrites)}?"
            assert {q["stem"]: q["answer"] for q in earlier_questions} == {
                "Câu hỏi quiz?": BALANCED.choices[1],
                "Câu hỏi thực hành?": BALANCED.choices[2],
                sibling: BALANCED.choices[BALANCED.correct_index] if rewrites else long_answer,
            }
            assert json.dumps({"stem": stem, "answer": long_answer}, ensure_ascii=False) in feedback
            rewrites.append(stem)
            q = BALANCED.model_copy(update={"stem": stem})
        else:
            calls[target] += 1
            stem = " CÂU HỎI    QUIZ ! " if target == CONCEPTS[0] and calls[target] <= 2 else f"{target} {calls[target]}?"
            q = BALANCED.model_copy(update={
                "stem": stem, "choices": ["rất ngắn", long_answer, "gọn", "ngắn"], "correct_index": 1,
            })
        return {"question": q}

    monkeypatch.setattr(review_questions, "generate_quiz_question", model)
    run(job_id)
    with SessionLocal() as db:
        questions = db.get(ReviewSet, set_id).questions
        assert Counter(q["target"] for q in questions) == Counter(dict(zip(CONCEPTS, [2, 3, 3, 3], strict=True)))
        assert len(rewrites) == review_questions.MAX_REBALANCES
        assert {q["stem"]: q["choices"][q["correct_index"]] for q in questions if q["target"] == CONCEPTS[0]} == {
            stem: BALANCED.choices[BALANCED.correct_index] for stem in rewrites
        }
        assert any(q["flag"] == quiz_graph.LENGTH_TELL_FEEDBACK for q in questions)
    assert calls[CONCEPTS[0]] == 4


def test_retry_reuses_completed_concepts_and_lost_worker_writes_nothing(world, monkeypatch, fixed_plans):
    set_id, job_id = create(world)
    calls = Counter()
    seen_points = defaultdict(list)
    monkeypatch.setattr(settings, "question_concurrency", 2)

    def model(db, course_id, target, *args, review, **kwargs):
        calls[target] += 1
        seen_points[target].append(review.conclusion)
        if target == CONCEPTS[1] and calls[target] == 2:
            raise RuntimeError("Tạm mất kết nối")
        return {"question": BALANCED.model_copy(update={"stem": f"{target} {calls[target]}?"})}

    monkeypatch.setattr(review_questions, "generate_quiz_question", model)
    with pytest.raises(RuntimeError):
        run(job_id)
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert [job.checkpoint[f"review:{target}"]["slots"] for target in CONCEPTS] == [3, 1, 3, 3]
        plan = job.checkpoint[f"review:{CONCEPTS[1]}"]["plan"]
        assert plan["scope"] == CONCEPTS[1] and plan["bloom_level"] == "understand"
        assert plan["points"] == [review_point(f"Ý {i}", i == 2) for i in (1, 2, 3)]
        assert db.get(ReviewSet, set_id).questions == []
        old_claim = claimed(db, job_id, "old")
        db.refresh(old_claim)
        db.expunge(old_claim)
        claimed(db, job_id, "new")
        with pytest.raises(LostJob):
            execute_job_step(old_claim)
        db.expire_all()
        assert db.get(Job, job_id).checkpoint[f"review:{CONCEPTS[1]}"]["slots"] == 1
        assert db.get(ReviewSet, set_id).questions == []
    run(job_id)
    assert calls == Counter(dict(zip(CONCEPTS, [3, 5, 3, 3], strict=True)))
    assert fixed_plans == Counter(CONCEPTS)
    assert seen_points[CONCEPTS[1]] == ["Ý 1", "Ý 2", "Ý 2", "Ý 2", "Ý 3"]
    with SessionLocal() as db:
        saved = db.get(ReviewSet, set_id)
        assert saved.status == MediaStatus.draft
        assert saved.cost["calls"] == 4 and saved.cost["usd"] == 0.008
        assert [entry["served_model"] for entry in saved.served_models] == ["ReviewPlan"] * 4
        assert saved.questions[3]["stem"] == f"{CONCEPTS[1]} 1?"


def test_plan_saved_by_an_earlier_version_is_made_again(world, monkeypatch, fixed_plans):
    set_id, job_id = create(world)
    calls, broken = Counter(), [True]

    def model(db, course_id, target, *args, **kwargs):
        calls[target] += 1
        if target == CONCEPTS[1] and calls[target] == 2 and broken[0]:
            raise RuntimeError("Tạm mất kết nối")
        return {"question": BALANCED.model_copy(update={"stem": f"{target} {calls[target]}?"})}

    monkeypatch.setattr(review_questions, "generate_quiz_question", model)
    with pytest.raises(RuntimeError):
        run(job_id)
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        key = f"review:{CONCEPTS[1]}"
        record = job.checkpoint[key]
        assert record["slots"] == 1
        plan = record["plan"]
        old_points = [{"text": p["conclusion"], "application_only": p["application_only"]} for p in plan["points"]]
        old = {"points": old_points, "material": plan["material"], "citations": plan["citations"]}
        job.checkpoint = {**job.checkpoint, key: {**record, "plan": old, "question_points": old_points[:1]}}
        db.commit()
    broken[0] = False
    run(job_id)
    assert fixed_plans == Counter({target: 2 if target == CONCEPTS[1] else 1 for target in CONCEPTS})
    assert calls == Counter({target: 5 if target == CONCEPTS[1] else 3 for target in CONCEPTS})
    with SessionLocal() as db:
        saved = db.get(ReviewSet, set_id)
        assert saved.status == MediaStatus.draft
        assert Counter(q["target"] for q in saved.questions) == Counter({target: 3 for target in CONCEPTS})
        # The first plan was paid for, so it stays in the cost.
        assert saved.cost["calls"] == 5 and saved.cost["usd"] == 0.01


def test_concept_without_points_is_left_empty_and_the_others_are_kept(world, monkeypatch):
    set_id, job_id = create(world)

    def model(prompt, schema, **kwargs):
        target = prompt.split("Khái niệm cần ôn: ", 1)[1].splitlines()[0]
        return schema(scope=target, bloom_level="understand",
                      points=[] if target == CONCEPTS[1] else [review_point("Ý 1")])

    monkeypatch.setattr(quiz_graph, "retrieve", lambda *a, **kw: [])
    monkeypatch.setattr(quiz_graph, "complete_structured", model)
    monkeypatch.setattr(
        review_questions, "generate_quiz_question",
        lambda db, course_id, target, *a, **kw: {"question": BALANCED.model_copy(update={"stem": f"{target}?"})},
    )
    run(job_id)
    detail = client.get(f"/review-sets/{set_id}", headers=headers(world.owner)).json()
    assert detail["status"] == "draft"
    assert [len(group["questions"]) for group in detail["concepts"]] == [1, 0, 1, 1]


@pytest.mark.parametrize("planned,used", [("create", "understand"), ("remember", "remember")])
def test_planned_level_never_exceeds_the_module_level(world, monkeypatch, planned, used):
    _, job_id = create(world)
    seen = []
    monkeypatch.setattr(quiz_graph, "retrieve", lambda *a, **kw: [])
    monkeypatch.setattr(
        quiz_graph, "complete_structured",
        lambda prompt, schema, **kw: schema(scope="Phạm vi", bloom_level=planned, points=[review_point("Ý 1")]),
    )

    def question(db, course_id, target, *args, review, **kwargs):
        seen.append(review.bloom_level)
        return {"question": BALANCED.model_copy(update={"stem": f"{target}?"})}

    monkeypatch.setattr(review_questions, "generate_quiz_question", question)
    run(job_id)
    assert seen == [used] * len(CONCEPTS)


def test_empty_plan_fails_before_writing_a_question(world, monkeypatch):
    set_id, job_id = create(world)

    found = []

    def model(prompt, schema, **kwargs):
        assert schema is review_questions.ReviewPlan
        timing.record("llm", 0, cost_usd=0.002)
        return schema(scope="Khái niệm cần kiểm", bloom_level="understand",
                      points=[review_point(text) for text in ("", "  ", "...", *found)])

    monkeypatch.setattr(quiz_graph, "retrieve", lambda *a, **kw: [])
    monkeypatch.setattr(quiz_graph, "complete_structured", model)
    with pytest.raises(ValueError, match="Không tìm được ý"):
        run(job_id)
    with SessionLocal() as db:
        assert db.get(ReviewSet, set_id).questions == []
    # A retry looks for points again and still counts the plans already paid for.
    found.append("Ý 1")
    monkeypatch.setattr(
        review_questions, "generate_quiz_question",
        lambda db, course_id, target, *a, **kw: {"question": BALANCED.model_copy(update={"stem": f"{target}?"})},
    )
    run(job_id)
    with SessionLocal() as db:
        saved = db.get(ReviewSet, set_id)
        assert len(saved.questions) == 4
        assert saved.cost["calls"] == 8 and saved.cost["usd"] == 0.016


def test_failure_is_on_the_set_and_document_and_retry_resets_it(world):
    set_id, job_id = create(world)
    with SessionLocal() as db:
        claimed(db, job_id)
    handle_job_error(job_id, ValueError("Không đủ đoạn nguồn."), worker_id="test-worker")
    path = f"/review-sets/{set_id}"
    h = headers(world.owner)
    assert client.get(path, headers=h).json()["error"] == "Không đủ đoạn nguồn."
    assert client.get(path, headers=h).json()["status"] == "failed"
    assert client.post(f"{path}/publish", headers=h).status_code == 409
    docs = client.get("/documents", headers=h, params={"course_id": str(world.course)}).json()
    assert docs[0]["failures"] == [{"job_id": str(job_id), "job_type": "review_generation", "error": "Không đủ đoạn nguồn."}]
    assert client.post(f"/jobs/{job_id}/retry", headers=h).status_code == 200
    assert client.get(path, headers=h).json()["status"] == "generating"
    assert client.get(path, headers=h).json()["error"] is None
    docs = client.get("/documents", headers=h, params={"course_id": str(world.course)}).json()
    assert not docs[0]["generating"] and not docs[0]["failures"]
    module_set = client.get(f"/modules/{world.module}/review-set", headers=h).json()
    assert module_set["id"] == str(set_id) and module_set["status"] == "generating"
    handle_job_error(job_id, ValueError("Không đủ đoạn nguồn."))
    assert client.delete(path, headers=h).json() == {"deleted": True}
    with SessionLocal() as db:
        assert db.get(Job, job_id) is None
    assert create(world)[0] != set_id


def test_edit_identity_validation_and_publication(world):
    set_id, _ = create(world)
    first_id, second_id = str(uuid.uuid4()), str(uuid.uuid4())
    question = {
        "id": first_id, "target": CONCEPTS[0], "stem": "Câu hỏi?", "choices": ["một", "hai", "ba", "bốn"],
        "correct_index": 1, "explanation": "Lời giải.", "citations": [str(world.chunks[0])],
        "author": "model", "flag": "Cần kiểm tra", "blocking": True,
    }
    with SessionLocal() as db:
        review = db.get(ReviewSet, set_id)
        review.status = MediaStatus.draft
        review.questions = [question, question | {"id": second_id, "target": CONCEPTS[1]}]
        db.commit()

    path = f"/review-sets/{set_id}"
    h = headers(world.teacher)
    edit = {k: question[k] for k in ("id", "target", "stem", "choices", "correct_index", "explanation")}

    def save(questions, version=1):
        return client.put(f"{path}/questions", headers=h, json={"questions": questions, "draft_version": version})

    assert client.get(path, headers=h).json()["blocking_count"] == 2
    assert client.post(f"{path}/publish", headers=h).status_code == 409
    for change in (
        {"id": str(uuid.uuid4())}, {"target": "Mục tiêu khác"}, {"choices": ["  ", "a", "b", "c"]},
        {"choices": ["a", " a ", "b", "c"]}, {"correct_index": 4},
    ):
        assert save([edit | change]).status_code == 422
    assert save([edit, edit]).status_code == 422
    assert save([edit | {"id": None}] * 11).status_code == 422
    response = save([edit | {"explanation": "Lời giải đã sửa."},
                     edit | {"id": second_id, "target": CONCEPTS[1], "correct_index": 2,
                             "choices": [" Int ", "int", "float", "double"]}])
    assert response.status_code == 200, response.text
    first, second = [g["questions"][0] for g in response.json()["concepts"][:2]]
    assert first["id"] == first_id and first["author"] == "model"
    assert second["id"] != second_id and second["author"] == "lecturer"
    assert second["choices"] == ["Int", "int", "float", "double"]
    for q in (first, second):
        assert q["flag"] is None and not q["blocking"]
        assert q["sources"][0]["chunk_id"] == str(world.chunks[0])
    assert save([edit]).json()["detail"] == "Bộ câu hỏi ôn tập đã được lưu ở nơi khác. Hãy tải lại trang rồi sửa tiếp."

    published = client.post(f"{path}/publish", headers=h)
    assert published.status_code == 200, published.text
    assert published.json()["published_at"]
    assert client.get(path, headers=headers(world.learner)).status_code == 404
    assert save([], 2).status_code == 422
    assert save([edit | {"id": None}], 2).json()["published_at"]
    assert client.post(f"{path}/unpublish", headers=h).json()["published_at"] is None
    assert save([], 3).status_code == 200
    assert client.post(f"{path}/publish", headers=h).status_code == 409


def test_can_save_other_question_with_unchanged_invalid_model_choices(world):
    set_id, _ = create(world)
    question = {
        "id": str(uuid.uuid4()), "target": CONCEPTS[0], "stem": "Câu nào đúng?",
        "choices": ["a", "a", "b", ""], "correct_index": 0, "explanation": "",
    }
    with SessionLocal() as db:
        review = db.get(ReviewSet, set_id)
        review.status = MediaStatus.draft
        review.questions = [question | {"author": "model", "flag": "Cần xem lại", "blocking": True, "citations": []}]
        db.commit()

    path = f"/review-sets/{set_id}/questions"
    h = headers(world.owner)
    new = question | {"id": None, "stem": "Câu mới?", "choices": ["a", "b", "c", "d"]}
    response = client.put(path, headers=h, json={"draft_version": 1, "questions": [question, new]})
    assert response.status_code == 200, response.text
    existing, added = response.json()["concepts"][0]["questions"]
    assert existing["id"] == question["id"] and existing["blocking"]
    assert added["stem"] == new["stem"]
    response = client.put(path, headers=h, json={
        "draft_version": 2, "questions": [question | {"stem": "Câu đã sửa?"}],
    })
    assert response.status_code == 422


@pytest.mark.parametrize("resource", ["module", "document"])
def test_deleting_parent_refuses_running_and_cascades_queued_review(world, resource):
    set_id, job_id = create(world)
    path = f"/modules/{world.module}" if resource == "module" else f"/documents/{world.document}"
    with SessionLocal() as db:
        claimed(db, job_id)
    h = headers(world.owner)
    assert client.delete(path, headers=h).status_code == 409
    with SessionLocal() as db:
        db.get(Job, job_id).status = JobStatus.queued
        db.commit()
    assert client.delete(path, headers=h).status_code == 200
    with SessionLocal() as db:
        assert db.get(Job, job_id) is None
        assert db.get(ReviewSet, set_id) is None


def test_review_set_rls_including_published_sets_and_worker_access(world):
    set_id, _ = create(world)
    with WorkerSessionLocal() as db:
        review = db.get(ReviewSet, set_id)
        review.status = MediaStatus.draft
        db.commit()
    with RequestSessionLocal() as db:
        db.info["rls_user_id"] = world.learner
        assert db.get(ReviewSet, set_id) is None
    for user in (world.owner, world.teacher, world.learner, world.other):
        with RequestSessionLocal() as db:
            db.info["rls_user_id"] = user
            review = db.get(ReviewSet, set_id)
            if user in (world.owner, world.teacher):
                assert review is not None
                if user == world.owner:
                    review.published_at = datetime.now(UTC)
                    db.commit()
            else:
                assert (review is not None) == (user == world.learner)
                db.add(ReviewSet(id=uuid.uuid4(), course_id=world.course, module_id=world.module,
                                 model_alias="gemini-flash", output_language="vi", concepts=CONCEPTS))
                with pytest.raises(DBAPIError) as caught:
                    db.flush()
                assert caught.value.orig.sqlstate == "42501"


def test_fallback_model_and_final_write_require_a_held_job(world, monkeypatch, fixed_plans):
    from app.generation.checkpoint import Checkpoint

    set_id, job_id = create(world)
    with SessionLocal() as db:
        db.get(ReviewSet, set_id).model_alias = "model-no-longer-served"
        db.commit()
    aliases = []

    def model(db, course_id, target, *args, earlier_questions, **kwargs):
        aliases.append(requested_model())
        return {"question": BALANCED.model_copy(update={"stem": f"{target} {len(earlier_questions)}?"})}

    put = Checkpoint.put

    def release_after_last_question(self, *args, **kwargs):
        put(self, *args, **kwargs)
        with WorkerSessionLocal() as db:
            job = db.get(Job, job_id)
            if sum(v["slots"] for k, v in job.checkpoint.items() if k.startswith("review:")) == 12:
                job.locked_by = "replacement"
                db.commit()

    monkeypatch.setattr(review_questions, "generate_quiz_question", model)
    monkeypatch.setattr(Checkpoint, "put", release_after_last_question)
    with pytest.raises(LostJob):
        run(job_id)
    with SessionLocal() as db:
        review = db.get(ReviewSet, set_id)
        assert review.status == MediaStatus.generating
        assert review.questions == [] and review.cost == {}
        assert db.get(Job, job_id).locked_by == "replacement"
    run(job_id)
    assert aliases == [settings.llm_model] * 12
    with SessionLocal() as db:
        review = db.get(ReviewSet, set_id)
        assert review.status == MediaStatus.draft and review.model_alias == settings.llm_model
