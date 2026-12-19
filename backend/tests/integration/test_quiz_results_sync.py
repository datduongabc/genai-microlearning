import uuid

import pytest
from sqlalchemy import delete, select, text

from app.db import RequestSessionLocal, SessionLocal
from app.models import Course, CourseMember, Document, Module, PublishedQuestion, QuizAnswer, QuizResultCursor, User
from app.moodle import client, results
from app.moodle.results import sync_quiz_results

STUDENT, TEACHER, OUTSIDER, INACTIVE, PEER = range(98122701, 98122706)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(client, "configured", lambda: True)
    with SessionLocal.begin() as db:
        people = {
            moodle_id: User(email=f"{uuid.uuid4()}@example.com", name="User", hashed_password="x",
                            moodle_user_id=moodle_id, is_active=moodle_id != INACTIVE, is_admin=moodle_id is None)
            for moodle_id in (STUDENT, TEACHER, OUTSIDER, INACTIVE, PEER, None)
        }
        db.add_all(people.values())
        db.flush()
        courses = [Course(name=f"Course {i}", owner_id=people[TEACHER].id) for i in range(2)]
        db.add_all(courses)
        db.flush()
        db.add_all(CourseMember(user_id=people[moodle_id].id, course_id=courses[course].id, role=role)
                   for moodle_id, course, role in (
                       (STUDENT, 0, "learner"), (TEACHER, 0, "teacher"), (OUTSIDER, 1, "learner"),
                       (INACTIVE, 0, "learner"), (PEER, 0, "learner"),
                   ))
        questions = []
        for course in courses:
            doc = Document(course_id=course.id, filename="lesson.pdf")
            db.add(doc)
            db.flush()
            module = Module(document_id=doc.id, course_id=course.id, title="Lesson")
            db.add(module)
            db.flush()
            question = PublishedQuestion(course_id=course.id, module_id=module.id, key=uuid.uuid4().hex,
                                         component="quiz", position=0, stem="Question", choices=["A", "B"], correct_index=0)
            questions.append(question)
            db.add(question)
        db.flush()
        ids = {moodle_id: person.id for moodle_id, person in people.items()}
        course_ids = [course.id for course in courses]
        keys = [question.key for question in questions]

    yield ids, keys

    with SessionLocal.begin() as db:
        db.execute(delete(Course).where(Course.id.in_(course_ids)))
        db.execute(delete(User).where(User.id.in_(ids.values())))


def attempt(user, key, *, attempt_id=123, modified=50, correct=True, choice=0):
    return {
        "userid": user, "attemptid": attempt_id, "number": 1, "timefinish": 40, "timemodified": modified,
        "questions": [{"idnumber": key, "correct": correct, "choice": choice}],
    }


def test_late_moodle_link_backfills_then_reads_from_cursor_and_updates_a_regrade(world, monkeypatch):
    ids, (key, _) = world
    with SessionLocal.begin() as db:
        db.get(User, ids[STUDENT]).moodle_user_id = None

    def unlinked(users, limit):
        assert STUDENT not in {user["userid"] for user in users}
        return {"attempts": [], "more": False}

    monkeypatch.setattr(client, "quiz_results", unlinked)
    assert sync_quiz_results()["answers"] == 0
    with SessionLocal.begin() as db:
        db.get(User, ids[STUDENT]).moodle_user_id = STUDENT

    expected_cursor = (0, 0)
    attempts = [attempt(STUDENT, key)]

    def fake(users, limit):
        cursor = next(user for user in users if user["userid"] == STUDENT)
        assert (cursor["aftertime"], cursor["afterid"]) == expected_cursor
        return {"attempts": attempts, "more": False}

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results()["answers"] == 1
    expected_cursor = (50, 123)
    attempts = []
    assert sync_quiz_results()["answers"] == 0
    attempts = [attempt(STUDENT, key, modified=51, correct=False, choice=-1)]
    assert sync_quiz_results()["answers"] == 1
    with SessionLocal() as db:
        answer = db.scalars(select(QuizAnswer).where(QuizAnswer.user_id == ids[STUDENT])).one()
        assert answer.correct is False and answer.choice is None
        assert answer.answered_at.timestamp() == 40


def test_only_active_learners_receive_answers_for_their_courses(world, monkeypatch):
    ids, (key, other_key) = world

    def fake(users, limit):
        assert {user["userid"] for user in users} == {STUDENT, PEER, OUTSIDER}
        return {"attempts": [
            attempt(STUDENT, key),
            attempt(STUDENT, other_key, attempt_id=124),
            attempt(STUDENT, "unknown", attempt_id=125),
            attempt(OUTSIDER, key, attempt_id=126),
        ], "more": False}

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results() == {"users": 3, "answers": 1}
    with SessionLocal() as db:
        assert db.get(QuizResultCursor, ids[STUDENT]).after_id == 125
        assert db.get(QuizResultCursor, ids[INACTIVE]) is None
        assert db.get(QuizResultCursor, ids[TEACHER]) is None


def test_second_page_keeps_the_same_user_batch_and_relink_resets_the_cursor(world, monkeypatch):
    ids, (key, _) = world
    requested = []

    def fake(users, limit):
        requested.append(users)
        student = next(user for user in users if user["userid"] in (STUDENT, STUDENT - 1))
        if len(requested) == 1:
            return {"attempts": [attempt(STUDENT, key)], "more": True}
        if len(requested) == 2:
            assert student == {"userid": STUDENT, "aftertime": 50, "afterid": 123}
            return {"attempts": [attempt(STUDENT, key, attempt_id=124)], "more": False}
        assert student == {"userid": STUDENT - 1, "aftertime": 0, "afterid": 0}
        return {"attempts": [], "more": False}

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results() == {"users": 3, "answers": 2}
    with SessionLocal.begin() as db:
        db.get(User, ids[STUDENT]).moodle_user_id = STUDENT - 1
    assert sync_quiz_results()["answers"] == 0
    with SessionLocal() as db:
        cursor = db.get(QuizResultCursor, ids[STUDENT])
        assert (cursor.moodle_user_id, cursor.after_time, cursor.after_id) == (STUDENT - 1, 0, 0)


@pytest.mark.parametrize("malformed", [False, True])
def test_failure_on_a_later_page_keeps_the_existing_cursor_and_writes_no_answers(world, monkeypatch, malformed):
    ids, (key, _) = world
    with SessionLocal.begin() as db:
        db.add(QuizResultCursor(user_id=ids[STUDENT], moodle_user_id=STUDENT, after_time=44, after_id=100))

    def fake(users, limit):
        student = next(user for user in users if user["userid"] == STUDENT)
        if student["afterid"] == 100:
            return {"attempts": [attempt(STUDENT, key)], "more": True}
        if malformed:
            return {"attempts": [attempt(STUDENT, key, attempt_id=124, correct="false")], "more": False}
        raise client.MoodleError("Unavailable")

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results() == {"users": 0, "answers": 0}
    with SessionLocal() as db:
        cursor = db.get(QuizResultCursor, ids[STUDENT])
        assert (cursor.after_time, cursor.after_id, cursor.checked_at) == (44, 100, None)
        assert db.scalars(select(QuizAnswer).where(QuizAnswer.user_id == ids[STUDENT])).all() == []


def test_result_row_security_and_erasure(world, monkeypatch):
    ids, (key, _) = world
    monkeypatch.setattr(client, "quiz_results", lambda users, limit: {
        "attempts": [attempt(STUDENT, key), attempt(PEER, key, attempt_id=124)], "more": False,
    })
    assert sync_quiz_results()["answers"] == 2
    with RequestSessionLocal() as db:
        db.info["rls_user_id"] = ids[STUDENT]
        assert db.scalars(select(QuizAnswer.user_id)).all() == [ids[STUDENT]]
        assert db.scalars(select(PublishedQuestion.key)).all() == [key]
    with RequestSessionLocal() as db:
        db.info["rls_user_id"] = ids[TEACHER]
        assert db.scalars(select(QuizAnswer.user_id)).all() == []
        assert key in db.scalars(select(PublishedQuestion.key)).all()
    with RequestSessionLocal.begin() as db:
        db.info["rls_user_id"] = ids[None]
        assert db.scalar(text("SELECT erase_user(:id)"), {"id": ids[STUDENT]}) == "erased"
    with SessionLocal() as db:
        assert db.scalars(select(QuizAnswer.user_id).where(QuizAnswer.user_id == ids[STUDENT])).all() == []
        assert db.get(QuizResultCursor, ids[STUDENT]) is None
        assert db.get(QuizResultCursor, ids[PEER]) is not None


def test_lti_course_owner_with_learner_access_is_synced(world, monkeypatch):
    ids, (key, _) = world
    with SessionLocal.begin() as db:
        course = db.scalar(select(Course).join(PublishedQuestion).where(PublishedQuestion.key == key))
        course.lti_owner_role = "learner"
        db.execute(delete(CourseMember).where(CourseMember.user_id == ids[TEACHER]))

    def fake(users, limit):
        assert TEACHER in {user["userid"] for user in users}
        return {"attempts": [attempt(TEACHER, key)], "more": False}

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results()["answers"] == 1
    with SessionLocal() as db:
        assert db.scalars(select(QuizAnswer).where(QuizAnswer.user_id == ids[TEACHER])).one().correct


@pytest.mark.parametrize("joins_during_sync", [False, True])
def test_new_course_membership_replays_attempts_skipped_by_the_user_cursor(world, monkeypatch, joins_during_sync):
    ids, (key, other_key) = world
    attempts = [attempt(STUDENT, key), attempt(STUDENT, other_key, attempt_id=124)]
    calls = []

    def join_other_course():
        with SessionLocal.begin() as db:
            course_id = db.scalar(select(PublishedQuestion.course_id).where(PublishedQuestion.key == other_key))
            db.add(CourseMember(course_id=course_id, user_id=ids[STUDENT]))

    def fake(users, limit):
        cursor = next(user for user in users if user["userid"] == STUDENT)
        calls.append((cursor["aftertime"], cursor["afterid"]))
        due = [row for row in attempts if (row["timemodified"], row["attemptid"]) > calls[-1]]
        if joins_during_sync and len(calls) == 2:
            join_other_course()
        return {"attempts": due, "more": False}

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results()["answers"] == 1
    if joins_during_sync:
        assert sync_quiz_results()["answers"] == 0
        assert calls[-1] == (50, 124)
    else:
        join_other_course()
    assert sync_quiz_results()["answers"] == 2
    assert calls[-1] == (0, 0)
    with SessionLocal() as db:
        assert set(db.scalars(select(QuizAnswer.attempt_id).where(QuizAnswer.user_id == ids[STUDENT]))) == {123, 124}


def test_failed_second_batch_preserves_first_batch_answers_and_cursor(world, monkeypatch):
    ids, (key, _) = world
    monkeypatch.setattr(results, "_USERS_PER_BATCH", 1)
    first = None

    def fake(users, limit):
        nonlocal first
        assert len(users) == 1
        if first is not None:
            raise client.MoodleError("Unavailable")
        first = users[0]["userid"]
        return {"attempts": [attempt(first, key)], "more": False}

    # Both possible first users can answer the same published question.
    with SessionLocal.begin() as db:
        db.get(User, ids[OUTSIDER]).is_active = False

    monkeypatch.setattr(client, "quiz_results", fake)
    assert sync_quiz_results() == {"users": 1, "answers": 1}
    other = PEER if first == STUDENT else STUDENT
    with SessionLocal() as db:
        assert db.get(QuizResultCursor, ids[first]).after_id == 123
        assert db.get(QuizResultCursor, ids[other]) is None
        assert db.scalars(select(QuizAnswer.user_id).where(
            QuizAnswer.user_id.in_([ids[STUDENT], ids[PEER]]),
        )).all() == [ids[first]]
