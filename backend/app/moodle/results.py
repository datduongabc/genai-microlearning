"""Read Moodle results once a learner's Moodle account is known."""

import logging
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import WorkerSessionLocal
from app.jobs.locks import worker_lock
from app.models import Course, CourseMember, PublishedQuestion, QuizAnswer, QuizResultCursor, User
from app.moodle import client
from app.moodle.errors import MOODLE_FAILURES

logger = logging.getLogger(__name__)

_USERS_PER_BATCH = 200
_MAX_BATCHES = 10
_PAGE_SIZE = 200
_MAX_PAGES = 10
_MAX_TIMESTAMP = 253402300799


class _Question(BaseModel):
    idnumber: str = Field(min_length=1, max_length=100)
    correct: bool
    choice: int = Field(ge=-1, le=32767)


class _Attempt(BaseModel):
    attemptid: int = Field(gt=0, le=2**63 - 1)
    userid: int = Field(gt=0, le=2**31 - 1)
    number: int = Field(gt=0, le=2**31 - 1)
    timefinish: int = Field(ge=0, le=_MAX_TIMESTAMP)
    timemodified: int = Field(ge=0, le=_MAX_TIMESTAMP)
    questions: list[_Question]


class _Page(BaseModel):
    model_config = ConfigDict(strict=True)

    attempts: list[_Attempt] = Field(max_length=_PAGE_SIZE)
    more: bool


# An instructor who created a course through LTI can later have learner access to it.
_LEARNER_COURSES = (
    select(CourseMember.user_id, CourseMember.course_id).where(CourseMember.role == "learner")
    .union_all(select(Course.owner_id, Course.id).where(Course.lti_owner_role == "learner"))
    .subquery()
)


def _due_users(excluded: set[uuid.UUID]):
    published_course = (
        select(PublishedQuestion.id)
        .join(_LEARNER_COURSES, _LEARNER_COURSES.c.course_id == PublishedQuestion.course_id)
        .where(_LEARNER_COURSES.c.user_id == User.id)
        .exists()
    )
    new_membership = (
        select(CourseMember.user_id)
        .where(CourseMember.user_id == User.id, CourseMember.role == "learner",
               CourseMember.created_at > QuizResultCursor.checked_at)
        .exists()
    )
    with WorkerSessionLocal() as db:
        return db.execute(
            select(User.id, User.moodle_user_id, QuizResultCursor.moodle_user_id.label("previous_moodle_id"),
                   QuizResultCursor.after_time, QuizResultCursor.after_id, new_membership.label("new_membership"))
            .outerjoin(QuizResultCursor, QuizResultCursor.user_id == User.id)
            .where(User.is_active, User.moodle_user_id.is_not(None), published_course, User.id.not_in(excluded))
            .order_by(QuizResultCursor.checked_at.nulls_first(), User.id)
            .limit(_USERS_PER_BATCH)
        ).all()


def _read_batch(cursors: dict[int, tuple[int, int]]) -> list[_Attempt]:
    attempts = []
    for _ in range(_MAX_PAGES):
        users = [
            {"userid": user, "aftertime": cursor[0], "afterid": cursor[1]}
            for user, cursor in cursors.items()
        ]
        page = _Page.model_validate(client.quiz_results(users, _PAGE_SIZE), strict=True)
        advanced = False
        for attempt in sorted(page.attempts, key=lambda row: (row.timemodified, row.attemptid)):
            cursor = (attempt.timemodified, attempt.attemptid)
            previous = cursors.get(attempt.userid)
            if previous is None:
                raise client.MoodleError("Quiz results included an unrequested user")
            if cursor <= previous:
                continue
            cursors[attempt.userid] = cursor
            attempts.append(attempt)
            advanced = True
        if not page.more or not advanced:
            break
    return attempts


def _store_batch(
    db: Session, accounts: dict[int, uuid.UUID], cursors: dict[int, tuple[int, int]], attempts: list[_Attempt],
    now: datetime,
) -> tuple[int, int]:
    # An account may have been erased, disabled or relinked while the HTTP request was in flight.
    active = {
        moodle_id: user_id for user_id, moodle_id in db.execute(
            select(User.id, User.moodle_user_id).where(User.id.in_(accounts.values()), User.is_active)
        )
        if accounts.get(moodle_id) == user_id
    }
    keys = {question.idnumber for attempt in attempts for question in attempt.questions}
    question_ids = {
        (user_id, key): question_id for user_id, key, question_id in db.execute(
            select(_LEARNER_COURSES.c.user_id, PublishedQuestion.key, PublishedQuestion.id)
            .join(PublishedQuestion, PublishedQuestion.course_id == _LEARNER_COURSES.c.course_id)
            .where(_LEARNER_COURSES.c.user_id.in_(active.values()),
                   PublishedQuestion.key.in_(keys))
        )
    }
    answers = {}
    for attempt in attempts:
        user_id = active.get(attempt.userid)
        for question in attempt.questions:
            question_id = question_ids.get((user_id, question.idnumber))
            if question_id is not None:
                answers[question_id, attempt.attemptid] = {
                    "published_question_id": question_id, "attempt_id": attempt.attemptid, "user_id": user_id,
                    "attempt_number": attempt.number, "correct": question.correct,
                    "choice": question.choice if question.choice >= 0 else None,
                    "answered_at": datetime.fromtimestamp(attempt.timefinish, UTC),
                }
    if answers:
        statement = insert(QuizAnswer)
        db.execute(statement.on_conflict_do_update(
            index_elements=["published_question_id", "attempt_id"],
            set_={column: statement.excluded[column] for column in (
                "user_id", "attempt_number", "correct", "choice", "answered_at",
            )},
        ), list(answers.values()))

    if active:
        statement = insert(QuizResultCursor)
        db.execute(statement.on_conflict_do_update(
            index_elements=["user_id"],
            set_={column: statement.excluded[column] for column in ("moodle_user_id", "after_time", "after_id", "checked_at")},
        ), [
            {"user_id": user_id, "moodle_user_id": moodle_id, "after_time": cursors[moodle_id][0],
             "after_id": cursors[moodle_id][1], "checked_at": now}
            for moodle_id, user_id in active.items()
        ])
    return len(active), len(answers)


def sync_quiz_results(now: datetime | None = None) -> dict[str, int]:
    counts = {"users": 0, "answers": 0}
    if not client.configured():
        return counts
    with worker_lock("moodle-quiz-results") as acquired:
        if not acquired:
            return counts

        # Use the database clock before reading any batch so memberships created during the round
        # are still newer than the cursor's checked_at on the next round.
        if now is None:
            with WorkerSessionLocal() as db:
                now = db.scalar(select(func.clock_timestamp()))

        checked = set()
        for _ in range(_MAX_BATCHES):
            due = _due_users(checked)
            if not due:
                break
            accounts = {row.moodle_user_id: row.id for row in due}
            cursors = {
                row.moodle_user_id: (row.after_time, row.after_id)
                if row.previous_moodle_id == row.moodle_user_id and not row.new_membership else (0, 0)
                for row in due
            }
            # Read all pages of this batch before writing so a failed page cannot advance its cursors.
            try:
                attempts = _read_batch(cursors)
            except (*MOODLE_FAILURES, ValidationError) as error:
                logger.warning("quiz_results sync failed (%s)", type(error).__name__)
                break

            with WorkerSessionLocal.begin() as db:
                db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('moodle-quiz-results-write', 0))"))
                users, answers = _store_batch(db, accounts, cursors, attempts, now)
            counts["users"] += users
            counts["answers"] += answers
            checked.update(accounts.values())
    if counts["users"] or counts["answers"]:
        logger.info("quiz_results checked=%(users)d answers=%(answers)d", counts)
    return counts
