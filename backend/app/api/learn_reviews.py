"""Progress and feedback for the learner's published review questions."""

import uuid
from collections import defaultdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_course_reader
from app.api.media_common import learner_chunk_places
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db
from app.models import (
    Course,
    CourseMember,
    Document,
    FlashcardSet,
    PublishedQuestion,
    QuizAnswer,
    ReviewAnswer,
    ReviewSet,
    User,
)

router = APIRouter()
_NOT_FOUND = "Không tìm thấy bộ câu hỏi ôn tập."
_CHANGED = "Giảng viên đã thay đổi câu hỏi. Hãy tải lại trang."
QuizResult = Literal["right", "wrong"] | None


class AnswerRequest(BaseModel):
    question_id: uuid.UUID
    choice: Annotated[int, Field(ge=0, le=3)]


def concept_state(question_count: int, answered_count: int, correct_count: int, quiz: QuizResult) -> str:
    if 3 * correct_count >= 2 * question_count:
        return "mastered"
    if quiz == "wrong" or answered_count == question_count:
        return "needs_review"
    return "open"


def _published_sets(course_id):
    modules = func.published_review_modules(course_id).table_valued("review_set_id", "module_title", "document_id")
    return (
        select(ReviewSet, modules.c.module_title, Document.id.label("document_id"), Document.filename)
        .join(modules, modules.c.review_set_id == ReviewSet.id)
        .join(Document, Document.id == modules.c.document_id)
    )


def _learner_id(db: Session, course: Course, user: User) -> uuid.UUID | None:
    if course.owner_id == user.id:
        return None
    role = db.scalar(select(CourseMember.role).where(
        CourseMember.course_id == course.id, CourseMember.user_id == user.id,
    ))
    return user.id if role == "learner" else None


def _results(db, sets, user_id):
    answers = defaultdict(dict)
    quiz = defaultdict(dict)
    if not sets or user_id is None:
        return answers, quiz
    for answer in db.scalars(select(ReviewAnswer).where(
        ReviewAnswer.user_id == user_id, ReviewAnswer.review_set_id.in_([s.id for s in sets]),
    )):
        answers[answer.review_set_id][str(answer.question_id)] = answer

    # Moodle may report correctness without an original choice index after a question edit.
    for module_id, target, correct in db.execute(
        select(PublishedQuestion.module_id, PublishedQuestion.target, QuizAnswer.correct)
        .join(QuizAnswer, QuizAnswer.published_question_id == PublishedQuestion.id)
        .where(QuizAnswer.user_id == user_id,
               PublishedQuestion.component == "quiz", PublishedQuestion.target.is_not(None),
               PublishedQuestion.module_id.in_([s.module_id for s in sets]))
        .distinct(PublishedQuestion.module_id, PublishedQuestion.target)
        .order_by(PublishedQuestion.module_id, PublishedQuestion.target,
                  QuizAnswer.answered_at.desc(), QuizAnswer.attempt_id.desc(), PublishedQuestion.position.desc())
    ):
        quiz[module_id][target] = "right" if correct else "wrong"
    return answers, quiz


def _progress(review_set, answers, quiz):
    grouped = defaultdict(list)
    for question in review_set.questions:
        grouped[question["target"]].append(question)
    for target in review_set.concepts:
        questions = grouped[target]
        if questions:
            recorded = [answers[q["id"]] for q in questions if q["id"] in answers]
            result = quiz.get(target)
            state = concept_state(len(questions), len(recorded), sum(a.correct for a in recorded), result)
            yield target, questions, result, state, len(recorded)


def review_items(db: Session, course: Course, user: User) -> list[dict]:
    rows = db.execute(_published_sets(course.id).order_by(Document.filename, ReviewSet.created_at, ReviewSet.id)).all()
    if not rows:
        return []
    answers, quiz = _results(db, [row.ReviewSet for row in rows], _learner_id(db, course, user))
    items = []
    for review_set, title, document_id, filename in rows:
        progress = list(_progress(review_set, answers[review_set.id], quiz[review_set.module_id]))
        items.append({
            "id": review_set.id, "module_title": title, "published_at": review_set.published_at,
            "question_count": sum(len(questions) for _, questions, _, _, _ in progress),
            "answered_count": sum(count for *_, count in progress),
            "needs_review_count": sum(state == "needs_review" for _, _, _, state, _ in progress),
            "document": {"id": document_id, "filename": filename},
        })
    return items


def _question(question, answer):
    return {
        "id": question["id"], "stem": question["stem"], "choices": question["choices"],
        "answer": None if answer is None else {
            "choice": answer.choice, "correct": answer.correct,
            "correct_index": question["correct_index"], "explanation": question["explanation"],
        },
    }


def _concepts(db, row, user_id, *, target=None, preview=None):
    review_set, _, document_id, filename = row
    answers_by_set, quiz = _results(db, [review_set], user_id)
    answers = answers_by_set[review_set.id]
    if preview is not None:
        answers[str(preview.question_id)] = preview
    progress = [entry for entry in _progress(review_set, answers, quiz[review_set.module_id])
                if target is None or entry[0] == target]
    passages = {
        name: list(dict.fromkeys(c for q in questions for c in q["citations"][:2]))
        for name, questions, _, state, _ in progress if state == "needs_review"
    }
    cited = {c for citations in passages.values() for c in citations}
    places = learner_chunk_places(db, document_id, cited, filename)
    cards = []
    if cited:
        sets = db.execute(
            select(FlashcardSet.id, FlashcardSet.cards)
            .where(FlashcardSet.document_id == document_id, FlashcardSet.published_at.is_not(None))
            .order_by(FlashcardSet.created_at, FlashcardSet.id)
        )
        cards = [
            (set_id, card, cited.intersection(card["citations"]))
            for set_id, entries in sets for card in entries
        ]

    concepts = []
    for name, questions, result, state, _ in progress:
        keys = set(passages.get(name, []))
        matching = [(len(keys & citations), set_id, card) for set_id, card, citations in cards if keys & citations]
        matching.sort(key=lambda match: match[0], reverse=True)
        concepts.append({
            "target": name, "quiz": result, "state": state,
            "questions": [_question(q, answers.get(q["id"])) for q in questions],
            "sources": list(dict.fromkeys(places[c] for c in passages.get(name, []) if places.get(c)))[:4],
            "cards": [{"set_id": set_id, "front": card["front"], "back": card["back"]}
                      for _, set_id, card in matching[:5]],
        })
    return sorted(concepts, key=lambda concept: concept["quiz"] != "wrong")


def _readable_set(db, set_id, user):
    course_id = db.scalar(select(ReviewSet.course_id).where(
        ReviewSet.id == set_id, ReviewSet.published_at.is_not(None),
    ))
    if course_id is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    try:
        course = require_course_reader(db, db.get(Course, course_id), user)
    except HTTPException:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from None
    row = db.execute(_published_sets(course_id).where(ReviewSet.id == set_id)).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return row, course


@router.get("/review-sets/{set_id}")
def get_review_set(set_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row, course = _readable_set(db, set_id, user)
    return {
        "id": set_id, "course_id": course.id, "module_title": row.module_title,
        "concepts": _concepts(db, row, _learner_id(db, course, user)),
    }


@router.post("/review-sets/{set_id}/answers")
@limiter.limit("60/minute", key_func=user_or_address)
def answer_review_question(
    request: Request, set_id: uuid.UUID, body: AnswerRequest,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    # Erasure locks the account before removing its answers and membership.
    db.refresh(user, with_for_update={"read": True})
    row, course = _readable_set(db, set_id, user)
    question = next((q for q in row.ReviewSet.questions if q["id"] == str(body.question_id)), None)
    if question is None:
        raise HTTPException(status_code=404, detail=_CHANGED)

    learner_id = _learner_id(db, course, user)
    answer = ReviewAnswer(
        review_set_id=set_id, user_id=user.id, question_id=body.question_id, target=question["target"],
        choice=body.choice, correct=body.choice == question["correct_index"],
    )
    preview = answer
    if learner_id is not None:
        try:
            db.execute(insert(ReviewAnswer).values(
                review_set_id=answer.review_set_id, user_id=answer.user_id, question_id=answer.question_id,
                target=answer.target, choice=answer.choice, correct=answer.correct,
            ).on_conflict_do_nothing(index_elements=[ReviewAnswer.user_id, ReviewAnswer.question_id]))
        except DBAPIError as error:
            # Taken back (the insert policy refuses) or deleted (no set to refer to) since it was read above.
            if getattr(error.orig, "sqlstate", None) not in {"42501", "23503"}:
                raise
            raise HTTPException(status_code=404, detail=_CHANGED) from error
        preview = None

    concept, = _concepts(db, row, learner_id, target=question["target"], preview=preview)
    feedback = next(q for q in concept["questions"] if q["id"] == question["id"])
    db.commit()
    return {"question": feedback, "concept": concept}
