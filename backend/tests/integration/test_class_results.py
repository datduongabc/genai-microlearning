import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select, text

from app.api.learn_reviews import concept_state
from app.db import RequestSessionLocal, SessionLocal
from app.models import (
    Course,
    CourseMember,
    Document,
    Module,
    PublishedQuestion,
    QuizAnswer,
    ReviewAnswer,
    ReviewSet,
    User,
)
from tests.integration.test_learn_api import client, headers

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OPTIONS = ["Đúng", "Sai thứ nhất", "Sai thứ hai", "Sai thứ ba"]


@pytest.fixture
def classroom():
    with SessionLocal.begin() as db:
        users = [User(name=f"Người kiểm thử {i}", email=f"{uuid.uuid4()}@example.com", hashed_password="x",
                      can_author=i < 3) for i in range(9)]
        db.add_all(users)
        db.flush()
        owner, teacher, outsider, *students = [user.id for user in users]
        course = Course(name="Lớp học", owner_id=owner)
        other = Course(name="Lớp khác", owner_id=outsider)
        db.add_all([course, other])
        db.flush()
        db.add(CourseMember(course_id=course.id, user_id=teacher, role="teacher"))
        db.add_all(CourseMember(course_id=course.id, user_id=user) for user in students)
        document = Document(course_id=course.id, filename="bai-giang.pdf")
        db.add(document)
        db.flush()
        module = Module(document_id=document.id, course_id=course.id, title="Mô-đun chính",
                        sub_objectives=["Mục tiêu"])
        db.add(module)
        db.flush()
        ids = {
            "course": course.id, "other": other.id, "document": document.id, "module": module.id,
            "owner": owner, "teacher": teacher, "outsider": outsider, "students": students,
            "names_and_emails": [value for user in users for value in (user.name, user.email)],
        }
    yield ids
    with SessionLocal.begin() as db:
        db.query(Course).filter(Course.id.in_([ids["course"], ids["other"]])).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_([owner, teacher, outsider, *students])).delete(synchronize_session=False)


def _results(room, user=None, course=None):
    return client.get(f"/courses/{course or room['course']}/class-results", headers=headers(user or room["owner"]))


def _concept(room, target="Mục tiêu"):
    response = _results(room)
    assert response.status_code == 200, response.text
    module, = response.json()["modules"]
    return next(concept for concept in module["concepts"] if concept["target"] == target)


def _publish(db, room, *, target="Mục tiêu", stem="Câu quiz", day=0, component="quiz", module=None):
    question = PublishedQuestion(
        course_id=room["course"], module_id=module or room["module"], key=uuid.uuid4().hex, component=component,
        position=0, target=target, stem=stem, choices=OPTIONS, correct_index=0, created_at=NOW + timedelta(days=day),
    )
    db.add(question)
    db.flush()
    return question.id


def _quiz_answers(db, question, students, choices, *, start=1, hour=0):
    db.add_all(QuizAnswer(
        published_question_id=question, user_id=student, choice=choice, correct=choice == 0,
        attempt_id=attempt, attempt_number=1, answered_at=NOW + timedelta(hours=hour),
    ) for attempt, (student, choice) in enumerate(zip(students, choices, strict=True), start=start))


def _review(db, room, targets, *, module=None):
    review = ReviewSet(
        course_id=room["course"], module_id=module or room["module"], model_alias="test", output_language="vi",
        concepts=list(dict.fromkeys(targets)),
        questions=[{"id": str(uuid.uuid4()), "target": target, "stem": f"Câu ôn tập {i}",
                    "choices": OPTIONS, "correct_index": 0} for i, target in enumerate(targets)],
    )
    db.add(review)
    db.flush()
    return review


def _review_answers(db, review, question, students, choices):
    db.add_all(ReviewAnswer(
        review_set_id=review.id, question_id=uuid.UUID(question["id"]), user_id=student, target=question["target"],
        choice=choice, correct=choice == 0,
    ) for student, choice in zip(students, choices, strict=True))


def test_minimum_is_enforced_before_aggregates_leave_the_database(classroom):
    room = classroom
    four, fifth = room["students"][:4], room["students"][4:5]
    with SessionLocal.begin() as db:
        quiz = _publish(db, room)
        _quiz_answers(db, quiz, four, [1] * 4)
        review = _review(db, room, ["Mục tiêu"])
        question, = review.questions
        _review_answers(db, review, question, four, [0] * 4)
        review_id = review.id

    for reader in (room["owner"], room["teacher"]):
        response = _results(room, reader)
        assert response.status_code == 200, response.text
        assert response.json() == {"min_students": 5, "modules": [{
            "id": str(room["module"]), "title": "Mô-đun chính",
            "document": {"id": str(room["document"]), "filename": "bai-giang.pdf"},
            "has_review_set": True, "weak_count": 0, "concepts": [{
                "target": "Mục tiêu", "weak": False, "quiz": {"stem": "Câu quiz", "stats": None},
                "review": {"finished": None, "recovered": None, "questions": [{
                    "id": question["id"], "stem": question["stem"], "weak": False, "stats": None,
                }]},
            }],
        }]}

    with _runtime(room["teacher"]) as db:
        row = db.execute(text("SELECT * FROM course_class_results(:course)"), {"course": room["course"]}).one()
        assert row.quiz["Mục tiêu"]["stats"] is None
        assert row.review[0]["stats"] is None
        assert row.progress is None

    with SessionLocal.begin() as db:
        _quiz_answers(db, quiz, fifth, [1], start=5)
        _review_answers(db, db.get(ReviewSet, review_id), question, fifth, [1])
    result = _concept(room)
    assert result["weak"]
    assert result["quiz"]["stats"] == {"students": 5, "wrong": 5, "top_wrong": {"text": OPTIONS[1], "count": 5}}
    assert result["review"]["finished"] == result["review"]["recovered"] == {"students": 5, "mastered": 4}
    assert result["review"]["questions"][0]["stats"] == {
        "students": 5, "wrong": 1, "top_wrong": {"text": OPTIONS[1], "count": 1},
    }
    payload = _results(room).text
    for private in [*room["names_and_emails"], *map(str, room["students"])]:
        assert private not in payload


def test_quiz_uses_current_content_and_first_attempt_across_publishes(classroom):
    room = classroom
    students = room["students"]
    with SessionLocal.begin() as db:
        first = _publish(db, room)
        latest = _publish(db, room, day=1)
        practice = _publish(db, room, day=1, component="practice")
        _quiz_answers(db, first, students[:3], [1, 2, None], start=10)
        _quiz_answers(db, latest, students[2:], [0, 0, 0, 0], start=20)
        _quiz_answers(db, latest, students[:1], [2], start=9)
        _quiz_answers(db, first, students[1:2], [0], start=1, hour=1)
        _quiz_answers(db, practice, students, [0] * 6, hour=-1)
    result = _concept(room)
    assert result["weak"]
    assert result["quiz"]["stats"] == {"students": 6, "wrong": 3, "top_wrong": {"text": OPTIONS[2], "count": 2}}

    with SessionLocal.begin() as db:
        edited = _publish(db, room, stem="Câu đã sửa", day=2)
    result = _concept(room)
    assert not result["weak"]
    assert result["quiz"] == {"stem": "Câu đã sửa", "stats": None}

    with SessionLocal.begin() as db:
        _quiz_answers(db, edited, students, [None, -1, 99, 0, 0, 0])
    result = _concept(room)
    assert result["weak"]
    assert result["quiz"]["stats"] == {"students": 6, "wrong": 3, "top_wrong": None}


def test_top_wrong_tie_and_no_wrong_answers(classroom):
    room = classroom
    students = room["students"]
    with SessionLocal.begin() as db:
        quiz = _publish(db, room)
        perfect_quiz = _publish(db, room, target="Câu dễ")
        _quiz_answers(db, quiz, students, [2, 1, 0, 0, 0, 0])
        _quiz_answers(db, perfect_quiz, students[:5], [0] * 5)
        review = _review(db, room, ["Mục tiêu"])
        _review_answers(db, review, review.questions[0], students, [3, 2, 1, 0, 0, 0])
    result = _concept(room)
    assert result["quiz"]["stats"]["top_wrong"] == {"text": OPTIONS[1], "count": 1}
    question, = result["review"]["questions"]
    assert question["weak"]
    assert question["stats"] == {"students": 6, "wrong": 3, "top_wrong": {"text": OPTIONS[1], "count": 1}}
    assert not result["weak"]
    assert result["review"]["finished"] == {"students": 6, "mastered": 3}
    assert result["review"]["recovered"] is None
    assert _concept(room, "Câu dễ")["quiz"]["stats"] == {"students": 5, "wrong": 0, "top_wrong": None}


@pytest.mark.parametrize(("total", "choices"), [
    (3, []), (3, [0, 1]), (3, [0, 1, 1]), (3, [0, 0]), (4, [0, 0]), (4, [0, 0, 0]),
])
def test_review_completion_agrees_with_learner_concept_state(classroom, total, choices):
    room = classroom
    students = room["students"][:5]
    with SessionLocal.begin() as db:
        review = _review(db, room, ["Mục tiêu"] * total)
        for i, choice in enumerate(choices):
            _review_answers(db, review, review.questions[i], students, [choice] * 5)
    state = concept_state(total, len(choices), choices.count(0), "wrong")
    mastered = state == "mastered"
    finished = mastered or len(choices) == total
    result = _concept(room)
    assert result["review"]["finished"] == ({"students": 5, "mastered": 5 * mastered} if finished else None)
    assert result["weak"] == (finished and not mastered)


def test_recovered_only_includes_finished_students_with_a_wrong_first_quiz(classroom):
    room = classroom
    students = room["students"]
    with SessionLocal.begin() as db:
        quiz = _publish(db, room)
        _quiz_answers(db, quiz, students, [1, 1, 1, 1, 1, 0])
        _quiz_answers(db, quiz, students, [0, 0, 0, 0, 0, 1], start=11, hour=1)
        review = _review(db, room, ["Mục tiêu"] * 4)
        kept = review.questions[:3]
        _review_answers(db, review, review.questions[3], students, [0] * 6)
        _review_answers(db, review, kept[0], students, [0] * 6)
        _review_answers(db, review, kept[1], students[:3] + students[-1:], [0] * 4)
        _review_answers(db, review, kept[1], students[3:4], [1])
        _review_answers(db, review, kept[2], students[3:4], [1])
        review.questions = kept
        review_id = review.id
    result = _concept(room)["review"]
    assert [question["id"] for question in result["questions"]] == [q["id"] for q in kept]
    assert result["finished"] == {"students": 5, "mastered": 4}
    assert result["recovered"] is None

    with SessionLocal.begin() as db:
        _review_answers(db, db.get(ReviewSet, review_id), kept[1], students[4:5], [0])
    result = _concept(room)["review"]
    assert result["finished"] == {"students": 6, "mastered": 5}
    assert result["recovered"] == {"students": 5, "mastered": 4}


def _runtime(user):
    db = RequestSessionLocal()
    db.info["rls_user_id"] = user
    return db


def test_only_course_authors_get_results_and_raw_answers_remain_private(classroom):
    room = classroom
    student = room["students"][0]
    assert _results(room, room["outsider"], room["other"]).status_code == 200
    with SessionLocal.begin() as db:
        quiz = _publish(db, room)
        _quiz_answers(db, quiz, room["students"][:2], [1, 1])
        review = _review(db, room, ["Mục tiêu"])
        _review_answers(db, review, review.questions[0], room["students"][:2], [0, 0])
        review_question_id = uuid.UUID(review.questions[0]["id"])
    for denied in (student, room["outsider"]):
        response = _results(room, denied)
        assert response.status_code == 404 and response.json() == _results(room, denied, uuid.uuid4()).json()
        with _runtime(denied) as db:
            assert db.execute(text("SELECT * FROM course_class_results(:course)"), {"course": room["course"]}).all() == []

    with SessionLocal.begin() as db:
        db.get(Course, room["other"]).lti_owner_role = "learner"
    assert _results(room, room["outsider"], room["other"]).status_code == 404

    for reader in (room["owner"], room["teacher"], student):
        with _runtime(reader) as db:
            assert db.scalar(text("SELECT current_user")) == "app_runtime"
            own = [student] if reader == student else []
            assert db.scalars(select(QuizAnswer.user_id).where(QuizAnswer.published_question_id == quiz)).all() == own
            assert db.scalars(select(ReviewAnswer.user_id).where(
                ReviewAnswer.question_id == review_question_id,
            )).all() == own


def test_empty_course_visibility_order_and_constant_query_count(classroom):
    room = classroom
    assert _results(room).json() == {"min_students": 5, "modules": []}

    def module(db, title):
        added = Module(course_id=room["course"], document_id=room["document"], title=title)
        db.add(added)
        db.flush()
        return added.id

    def measured():
        queries = []

        def record(_conn, _cursor, statement, _parameters, _context, _executemany):
            queries.append(statement)

        engine = RequestSessionLocal.kw["bind"]
        event.listen(engine, "before_cursor_execute", record)
        try:
            response = _results(room)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert response.status_code == 200, response.text
        return response.json()["modules"], queries

    with SessionLocal.begin() as db:
        main = db.get(Module, room["module"])
        main.sub_objectives = ["Cuối bảng chữ cái", "A", "Yếu"]
        for target in ["Cuối bảng chữ cái", "A", "Chỉ có ở lần cũ", "Có ôn tập", "Yếu"]:
            quiz = _publish(db, room, target=target)
            if target == "Yếu":
                _quiz_answers(db, quiz, room["students"], [1, 1, 1, 0, 0, 0])
        _publish(db, room, target="Mới mất", day=1)
        _review(db, room, ["Có ôn tập"])
    first, first_queries = measured()
    assert first[0]["weak_count"] == 1
    assert [c["target"] for c in first[0]["concepts"]] == ["Yếu", "Cuối bảng chữ cái", "A", "Có ôn tập", "Mới mất"]
    assert first[0]["concepts"][3]["quiz"] is not None

    with SessionLocal.begin() as db:
        _publish(db, room, target=None, module=module(db, "B"))
        _review(db, room, [], module=module(db, "A"))
        _publish(db, room, component="practice", module=module(db, "Chỉ thực hành"))
        module(db, "Trống")
    expanded, expanded_queries = measured()
    assert [m["title"] for m in expanded] == ["Mô-đun chính", "A", "B"]
    assert expanded[1]["has_review_set"] and expanded[1]["concepts"] == []
    assert not expanded[2]["has_review_set"] and expanded[2]["concepts"] == []
    assert len(first_queries) == len(expanded_queries)
    assert sum("course_class_results" in statement for statement in expanded_queries) == 1
