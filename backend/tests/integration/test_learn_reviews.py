import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError

from app.api.learn_reviews import concept_state
from app.db import RequestSessionLocal, SessionLocal
from app.models import (
    Chunk,
    Course,
    CourseMember,
    Document,
    FlashcardSet,
    MediaStatus,
    Module,
    PublishedQuestion,
    QuizAnswer,
    ReviewAnswer,
    ReviewSet,
    User,
)
from tests.integration.test_learn_api import client, headers


@pytest.mark.parametrize(("total", "answered", "right", "quiz", "expected"), [
    (3, 0, 0, None, "open"),
    (3, 2, 1, "right", "open"),
    (3, 0, 0, "wrong", "needs_review"),
    (3, 3, 1, "right", "needs_review"),
    (3, 2, 2, "wrong", "mastered"),
    (4, 2, 2, None, "open"),
    (4, 3, 3, None, "mastered"),
])
def test_concept_state(total, answered, right, quiz, expected):
    assert concept_state(total, answered, right, quiz) == expected


@pytest.fixture
def review():
    with SessionLocal.begin() as db:
        users = {
            role: User(email=f"{role}-{uuid.uuid4()}@example.com", name=role, hashed_password="x",
                       is_admin=role == "admin")
            for role in ("owner", "teacher", "learner", "peer", "outsider", "admin")
        }
        db.add_all(users.values())
        db.flush()
        course = Course(name="Ôn tập", owner_id=users["owner"].id)
        db.add(course)
        db.flush()
        db.add_all(CourseMember(course_id=course.id, user_id=users[role].id,
                                role="teacher" if role == "teacher" else "learner")
                   for role in ("teacher", "learner", "peer"))
        document = Document(course_id=course.id, filename="heap.pdf", raw_text="private text")
        db.add(document)
        db.flush()
        module = Module(course_id=course.id, document_id=document.id, title="Cấu trúc dữ liệu")
        chunks = [Chunk(
            document_id=document.id, course_id=course.id, chunk_index=i, content="private passage",
            source_ref=f'{{"page": {i + 1}}}',
        ) for i in range(3)]
        db.add_all([module, *chunks])
        db.flush()
        citations = [str(chunk.id) for chunk in chunks]
        questions = [
            {"id": str(uuid.uuid4()), "target": target, "stem": f"Câu {i}", "choices": ["A", "B", "C", "D"],
             "correct_index": 1, "explanation": f"Giải thích {i}", "flag": "private flag",
             "blocking": False, "author": "private author", "citations": citations if i == 1 else []}
            for i, target in enumerate(["Cây", "Heap", "Heap"])
        ]
        review_set = ReviewSet(
            course_id=course.id, module_id=module.id, status=MediaStatus.draft, model_alias="test",
            output_language="vi", concepts=["Cây", "Heap", "Trống"], questions=questions,
            published_at=datetime.now(UTC),
        )
        db.add(review_set)
        db.flush()
        user_ids = {role: user.id for role, user in users.items()}
        ids = dict(user_ids)
        ids.update(course=course.id, doc=document.id, set=review_set.id, module=module.id,
                   questions=questions, citations=citations)
    yield ids
    with SessionLocal.begin() as db:
        db.delete(db.get(Course, ids["course"]))
        db.flush()
        db.query(User).filter(User.id.in_(user_ids.values())).delete(synchronize_session=False)


def _detail(review, role="learner"):
    return client.get(f"/learn/review-sets/{review['set']}", headers=headers(review[role]))


def _submit(review, index=1, choice=1, role="learner", question_id=None):
    return client.post(
        f"/learn/review-sets/{review['set']}/answers", headers=headers(review[role]),
        json={"question_id": question_id or review["questions"][index]["id"], "choice": choice},
    )


def _items(review):
    response = client.get(f"/learn/courses/{review['course']}/items", headers=headers(review["learner"]))
    assert response.status_code == 200, response.text
    assert "correct_index" not in response.text and "explanation" not in response.text
    return response.json()["review_sets"]


def test_feedback_is_private_and_the_first_answer_wins(review):
    detail = _detail(review)
    assert detail.status_code == 200, detail.text
    assert [c["target"] for c in detail.json()["concepts"]] == ["Cây", "Heap"]
    for concept in detail.json()["concepts"]:
        assert concept["state"] == "open"
        assert concept["sources"] == concept["cards"] == []
        for question in concept["questions"]:
            assert set(question) == {"id", "stem", "choices", "answer"}
            assert question["answer"] is None
    item, = _items(review)
    assert item.pop("published_at")
    assert item == {
        "id": str(review["set"]), "module_title": "Cấu trúc dữ liệu",
        "document": {"id": str(review["doc"]), "filename": "heap.pdf"},
        "question_count": 3, "answered_count": 0, "needs_review_count": 0,
    }

    first = _submit(review, choice=0)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["question"]["answer"] == {"choice": 0, "correct": False, "correct_index": 1, "explanation": "Giải thích 1"}
    assert body["concept"]["questions"][1]["answer"] is None
    for private in ("Giải thích 2", "flag", "blocking", "author", "citations"):
        assert private not in first.text
    assert _submit(review, choice=1).json() == body
    assert _detail(review, "peer").json()["concepts"][1]["questions"][0]["answer"] is None
    assert _items(review)[0]["answered_count"] == 1


@pytest.mark.parametrize("role", ["owner", "teacher"])
def test_preview_does_not_store_answers(review, role):
    result = _submit(review, role=role)
    assert result.status_code == 200, result.text
    assert result.json()["question"]["answer"]["correct"]
    assert _detail(review, role).json()["concepts"][1]["questions"][0]["answer"] is None
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ReviewAnswer).where(
            ReviewAnswer.review_set_id == review["set"],
        )) == 0


def test_hidden_sets_and_removed_question(review):
    assert _detail(review, "outsider").status_code == _submit(review, role="outsider").status_code == 404
    assert _submit(review).status_code == 200
    with SessionLocal.begin() as db:
        db.get(ReviewSet, review["set"]).questions = review["questions"][:1]
    item, = _items(review)
    assert (item["question_count"], item["answered_count"]) == (1, 0)
    removed = _submit(review)
    assert removed.status_code == 404
    assert removed.json()["detail"] == "Giảng viên đã thay đổi câu hỏi. Hãy tải lại trang."
    for fields in ({"status": MediaStatus.generating}, {"status": MediaStatus.draft, "published_at": None}):
        with SessionLocal.begin() as db:
            for key, value in fields.items():
                setattr(db.get(ReviewSet, review["set"]), key, value)
        for role in ("owner", "learner"):
            assert _detail(review, role).status_code == _submit(review, role=role).status_code == 404
        assert _items(review) == []


@pytest.fixture
def quiz_questions(review):
    now = datetime.now(UTC)
    with SessionLocal.begin() as db:
        records = []
        for i, (target, component, outcomes) in enumerate([
            ("Cây", "quiz", [(False, 0), (True, None)]),
            ("Heap", "quiz", [(True, 0), (False, 1)]),
            ("Heap", "practice", [(True, 2)]),
            ("Heap", "quiz", []),
        ]):
            question = PublishedQuestion(
                course_id=review["course"], module_id=review["module"], component=component, target=target,
                key=str(uuid.uuid4()), choices=["A", "B"], correct_index=1, position=i, stem="Quiz",
            )
            db.add(question)
            db.flush()
            records.append(question.id)
            for n, (correct, choice) in enumerate(outcomes):
                db.add(QuizAnswer(
                    published_question_id=question.id, user_id=review["learner"], correct=correct,
                    choice=choice, answered_at=now + timedelta(seconds=i + n),
                    attempt_id=i * 2 + n, attempt_number=n + 1,
                ))
    return records


def test_quiz_priority_and_suggestions(review, quiz_questions):
    concepts = _detail(review).json()["concepts"]
    assert [(c["target"], c["quiz"], c["state"]) for c in concepts] == [
        ("Heap", "wrong", "needs_review"), ("Cây", "right", "open"),
    ]
    # The review set alone exposes the closed document's name and places.
    assert concepts[0]["sources"] == ["heap.pdf · trang 1", "heap.pdf · trang 2"]
    assert concepts[0]["cards"] == []
    assert _items(review)[0]["needs_review_count"] == 1

    first, second, third = review["citations"]
    with SessionLocal.begin() as db:
        for published, entries in [
            (True, [("Một đoạn", [first]), ("Hai đoạn", [first, second]), ("Đoạn thứ ba", [third])]),
            (False, [("Thẻ nháp", [first, second])]),
        ]:
            db.add(FlashcardSet(
                course_id=review["course"], document_id=review["doc"], output_language="vi", model_alias="test",
                cards=[{"front": name, "back": name, "citations": citations} for name, citations in entries],
                published_at=datetime.now(UTC) if published else None, status=MediaStatus.draft,
            ))
    detail = _detail(review)
    weak, strong = detail.json()["concepts"]
    assert [(c["front"], set(c)) for c in weak["cards"]] == [
        ("Hai đoạn", {"set_id", "front", "back"}), ("Một đoạn", {"set_id", "front", "back"}),
    ]
    assert "private passage" not in detail.text
    assert strong["sources"] == strong["cards"] == []
    assert _submit(review).status_code == 200
    mastered = _submit(review, index=2).json()["concept"]
    assert mastered["state"] == "mastered" and mastered["sources"] == mastered["cards"] == []
    assert _items(review)[0]["needs_review_count"] == 0


def test_rls_separates_answers_and_quiz_keys(review, quiz_questions):
    assert _submit(review).status_code == 200
    for role, answer_count, visible_quiz in (
        ("learner", 1, set(quiz_questions[:3])),
        ("peer", 0, set()),
        ("owner", 0, set(quiz_questions)),
        ("teacher", 0, set(quiz_questions)),
        ("outsider", 0, set()),
    ):
        with RequestSessionLocal() as db:
            db.info["rls_user_id"] = review[role]
            assert len(list(db.scalars(select(ReviewAnswer.user_id)))) == answer_count
            assert set(db.scalars(select(PublishedQuestion.id).where(
                PublishedQuestion.module_id == review["module"],
            ))) == visible_quiz
            assert db.scalar(select(ReviewSet.id).where(ReviewSet.id == review["set"])) == (
                None if role == "outsider" else review["set"]
            )
            if role == "learner":
                assert db.get(Module, review["module"]) is None
            user_id = review["learner"] if role == "peer" else review[role]
            if role != "learner":
                with pytest.raises(ProgrammingError):
                    db.execute(text("""
                        INSERT INTO review_answers (review_set_id, question_id, user_id, target, choice, correct)
                        VALUES (:set, :q, :user, 'Heap', 1, true)
                    """), {"set": review["set"], "q": uuid.uuid4(), "user": user_id})

    for statement in ("UPDATE review_answers SET choice = 0", "DELETE FROM review_answers"):
        with RequestSessionLocal() as db:
            db.info["rls_user_id"] = review["learner"]
            with pytest.raises(ProgrammingError):
                db.execute(text(statement))


def test_erase_and_set_deletion_remove_review_answers(review):
    assert _submit(review).status_code == _submit(review, role="peer").status_code == 200
    with RequestSessionLocal.begin() as db:
        db.info["rls_user_id"] = review["admin"]
        assert db.scalar(text("SELECT erase_user(:id)"), {"id": review["learner"]}) == "erased"
    with SessionLocal.begin() as db:
        answer = db.scalars(select(ReviewAnswer).where(ReviewAnswer.review_set_id == review["set"])).one()
        assert answer.user_id == review["peer"]
        db.delete(db.get(ReviewSet, review["set"]))
    with SessionLocal() as db:
        assert db.scalar(select(ReviewAnswer).where(ReviewAnswer.review_set_id == review["set"])) is None


def test_simultaneous_submissions_return_the_same_answer(review):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(2, timeout=10)

    def submit(choice):
        start.wait()
        return _submit(review, choice=choice)

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(submit, (0, 1))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()


@pytest.mark.parametrize("change", ["unpublish", "delete"])
def test_set_taken_back_while_an_answer_is_sent_asks_to_reload(review, monkeypatch, change):
    from app.api import learn_reviews

    learner_id = learn_reviews._learner_id

    def lecturer_acts_first(db, course, user):
        with SessionLocal.begin() as other:
            review_set = other.get(ReviewSet, review["set"])
            if change == "delete":
                other.delete(review_set)
            else:
                review_set.published_at = None
        return learner_id(db, course, user)

    monkeypatch.setattr(learn_reviews, "_learner_id", lecturer_acts_first)
    response = _submit(review)
    assert response.status_code == 404
    assert "tải lại trang" in response.json()["detail"]


def test_summary_query_count_is_constant(review):
    from sqlalchemy import event

    from app.db import request_engine

    queries = []

    def count_query(_conn, _cursor, statement, *_args):
        queries.append(statement)

    event.listen(request_engine, "after_cursor_execute", count_query)
    try:
        assert len(_items(review)) == 1
        one_set = len(queries)
        queries.clear()
        with SessionLocal.begin() as db:
            for i in range(4):
                module = Module(course_id=review["course"], document_id=review["doc"], title=f"Mô-đun {i}")
                db.add(module)
                db.flush()
                db.add(ReviewSet(
                    course_id=review["course"], module_id=module.id, status=MediaStatus.draft, model_alias="test",
                    output_language="vi", concepts=["Cây"], published_at=datetime.now(UTC),
                    questions=[review["questions"][0] | {"id": str(uuid.uuid4())}],
                ))
        assert len(_items(review)) == 5
        assert len(queries) == one_set
    finally:
        event.remove(request_engine, "after_cursor_execute", count_query)
