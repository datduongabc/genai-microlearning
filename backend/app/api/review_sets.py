"""Giảng viên tạo, kiểm tra và giao câu hỏi ôn tập theo mô-đun."""

import uuid
from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, is_course_author
from app.api.media_common import chunk_passages
from app.auth.rate_limit import limiter, user_or_address
from app.config import settings
from app.db import get_db
from app.generation.limits import has_full_access, reserve_generations
from app.generation.module_generation_pipeline import generation_payload_of
from app.jobs.queue import enqueue_job
from app.models import Course, Document, Job, JobType, MediaStatus, Module, ReviewSet, User

router = APIRouter(tags=["review-sets"], dependencies=[Depends(get_current_user)])
_NOT_FOUND = "Không tìm thấy bộ câu hỏi ôn tập."
_GENERATING = "Bộ câu hỏi ôn tập đang được tạo. Hãy chờ tạo xong."
_MAX_PER_CONCEPT = 10


class QuestionEdit(BaseModel):
    id: uuid.UUID | None = None
    target: str
    stem: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    choices: Annotated[list[str], Field(min_length=4, max_length=4)]
    correct_index: Annotated[int, Field(ge=0, le=3)]
    explanation: str


class QuestionsRequest(BaseModel):
    draft_version: int
    questions: list[QuestionEdit]


def _owned_module(db: Session, module_id: uuid.UUID, user: User, *, lock: bool = False) -> Module:
    module = db.get(Module, module_id, with_for_update=lock, populate_existing=lock)
    if module is None or not user.can_author or not is_course_author(db, module.course, user):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return module


def _owned_set(db: Session, set_id: uuid.UUID, user: User, *, lock: bool = False) -> ReviewSet:
    review_set = db.get(ReviewSet, set_id, with_for_update=lock, populate_existing=lock)
    if review_set is None or not user.can_author or not is_course_author(db, db.get(Course, review_set.course_id), user):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return review_set


def _detail(db: Session, review_set: ReviewSet, module: Module | None = None) -> dict:
    module = module or db.get(Module, review_set.module_id)
    passages = chunk_passages(db, module.document_id, (
        citation for q in review_set.questions for citation in q["citations"]
    ))
    grouped = {target: [] for target in review_set.concepts}
    for q in review_set.questions:
        grouped[q["target"]].append({
            **{key: q[key] for key in ("id", "stem", "choices", "correct_index", "explanation", "author", "flag", "blocking")},
            "sources": [passages[c] for c in q["citations"] if c in passages],
        })
    return {
        "id": review_set.id, "course_id": review_set.course_id, "module_id": module.id,
        "module_title": module.title, "status": review_set.status, "error": review_set.error,
        "model_alias": review_set.model_alias, "draft_version": review_set.draft_version,
        "published_at": review_set.published_at, "created_at": review_set.created_at,
        "blocking_count": sum(q["blocking"] for q in review_set.questions),
        "concepts": [{"target": target, "questions": questions} for target, questions in grouped.items()],
    }


@router.get("/modules/{module_id}/review-set")
def get_module_review_set(module_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    module = _owned_module(db, module_id, user)
    review_set = db.scalar(select(ReviewSet).where(ReviewSet.module_id == module_id))
    return _detail(db, review_set, module) if review_set is not None else None


@router.post("/modules/{module_id}/review-set")
@limiter.limit("10/minute", key_func=user_or_address)
def create_review_set(
    request: Request, module_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    module = _owned_module(db, module_id, user)
    full_access = has_full_access(db, user)
    # Same lock order as deletion. The document lock also serializes enqueueing with deletion.
    db.get(Document, module.document_id, with_for_update=True)
    module = _owned_module(db, module_id, user, lock=True)
    payload = generation_payload_of(db, module.id)
    if payload["use_retrieval"] is False or not module.sub_objectives:
        raise HTTPException(
            status_code=422, detail="Chỉ tạo được câu hỏi ôn tập cho mô-đun có nguồn và có mục tiêu học tập thành phần.",
        )
    if db.scalar(select(ReviewSet.id).where(ReviewSet.module_id == module.id)) is not None:
        raise HTTPException(status_code=409, detail="Mô-đun này đã có bộ câu hỏi ôn tập.")

    reserve_generations(db, user, full_access=full_access, noun="bộ câu hỏi ôn tập")
    review_set = ReviewSet(
        course_id=module.course_id, module_id=module.id, concepts=list(dict.fromkeys(module.sub_objectives)),
        model_alias=payload.get("model_alias") or settings.llm_model, output_language=payload["output_language"],
    )
    db.add(review_set)
    db.flush()
    enqueue_job(db, job_type=JobType.review_generation, step="generate", document_id=module.document_id,
                module_id=module.id, payload={"review_set_id": str(review_set.id)})
    detail = _detail(db, review_set, module)
    db.commit()
    return detail


@router.get("/review-sets/{set_id}")
def get_review_set(set_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _detail(db, _owned_set(db, set_id, user))


@router.put("/review-sets/{set_id}/questions")
def edit_questions(
    set_id: uuid.UUID, body: QuestionsRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    review_set = _owned_set(db, set_id, user, lock=True)
    if review_set.status != MediaStatus.draft:
        raise HTTPException(status_code=409, detail="Chỉ sửa được bộ câu hỏi ôn tập đã tạo xong.")
    if body.draft_version != review_set.draft_version:
        raise HTTPException(status_code=409, detail="Bộ câu hỏi ôn tập đã được lưu ở nơi khác. Hãy tải lại trang rồi sửa tiếp.")
    if review_set.published_at is not None and not body.questions:
        raise HTTPException(status_code=422, detail="Hãy ngừng giao bộ câu hỏi ôn tập trước khi xóa hết câu hỏi.")

    counts = Counter(q.target for q in body.questions)
    if counts.keys() - set(review_set.concepts):
        raise HTTPException(status_code=422, detail="Mục tiêu này không có trong bộ câu hỏi ôn tập.")
    if any(count > _MAX_PER_CONCEPT for count in counts.values()):
        raise HTTPException(status_code=422, detail="Mỗi mục tiêu chỉ được có tối đa 10 câu hỏi.")

    remaining = {q["id"]: q for q in review_set.questions}
    edited = []
    for q in body.questions:
        choices = [choice.strip() for choice in q.choices]
        before = remaining.pop(str(q.id), None) if q.id is not None else None
        if q.id is not None and before is None:
            raise HTTPException(status_code=422, detail="Mã câu hỏi không hợp lệ hoặc bị lặp.")
        fields = q.model_dump(exclude={"id"}) | {"choices": choices}
        changes_answer = before is None or any(
            before[key] != fields[key] for key in ("stem", "choices", "correct_index")
        )
        if (before is None or any(before[key] != value for key, value in fields.items())) and (
            not all(choices) or len(set(choices)) != 4
        ):
            raise HTTPException(status_code=422, detail="Bốn phương án phải khác nhau và đều có nội dung.")
        if changes_answer:
            metadata = {"id": str(uuid.uuid4()), "author": "lecturer", "flag": None, "blocking": False,
                        "citations": before["citations"] if before is not None else []}
        elif before["explanation"] != q.explanation:
            metadata = before | {"flag": None, "blocking": False}
        else:
            metadata = before
        edited.append(metadata | fields)

    review_set.questions = edited
    review_set.draft_version += 1
    detail = _detail(db, review_set)
    db.commit()
    return detail


@router.post("/review-sets/{set_id}/publish")
def publish_review_set(set_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    review_set = _owned_set(db, set_id, user, lock=True)
    if review_set.status != MediaStatus.draft or not review_set.questions:
        raise HTTPException(status_code=409, detail="Chỉ giao được bộ đã tạo xong và có ít nhất một câu hỏi.")
    if any(q["blocking"] for q in review_set.questions):
        raise HTTPException(status_code=409, detail="Hãy sửa hoặc xóa các câu hỏi có lỗi trước khi giao.")
    if review_set.published_at is None:
        review_set.published_at = func.now()
        db.flush()
    detail = _detail(db, review_set)
    db.commit()
    return detail


@router.post("/review-sets/{set_id}/unpublish")
def unpublish_review_set(set_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    review_set = _owned_set(db, set_id, user, lock=True)
    review_set.published_at = None
    detail = _detail(db, review_set)
    db.commit()
    return detail


@router.delete("/review-sets/{set_id}")
def delete_review_set(set_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    review_set = _owned_set(db, set_id, user)
    if review_set.status == MediaStatus.generating:
        raise HTTPException(status_code=409, detail=_GENERATING)
    # A retry locks the job before updating the set. Use the same order, then check its status again.
    db.execute(delete(Job).where(Job.module_id == review_set.module_id, Job.job_type == JobType.review_generation,
                                 Job.payload["review_set_id"].astext == str(review_set.id)))
    review_set = _owned_set(db, set_id, user, lock=True)
    if review_set.status == MediaStatus.generating:
        raise HTTPException(status_code=409, detail=_GENERATING)
    db.delete(review_set)
    db.commit()
    return {"deleted": True}
