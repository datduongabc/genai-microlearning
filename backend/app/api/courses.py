import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deletion import check_study_references, commit_deletion, refuse_while_working
from app.api.deps import get_current_user, is_course_author, require_author, require_authored_course
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db
from app.jobs.file_deletions import schedule_file_deletions, schedule_upload_deletion
from app.models import Course, CourseMember, Document, DocumentStatus, Module, User
from app.moodle import client as moodle_client
from app.moodle.accounts import require_course_author, teacher_courses
from app.moodle.errors import MOODLE_FAILURES, moodle_failure
from app.storage import media_keys_for_course, upload_key

router = APIRouter(prefix="/courses", tags=["courses"], dependencies=[Depends(get_current_user)])


class CourseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Tên khóa học không được để trống")
        return v


class LinkMoodleCourse(BaseModel):
    # The range of a Moodle course id (a 32-bit integer, starting at 1).
    moodle_course_id: int = Field(ge=1, le=2_147_483_647)


def _get_owned_course(course_id: uuid.UUID, db: Session, current_user: User) -> Course:
    """The course itself (its name, its Moodle link, deleting it) is the owner's alone."""
    course = db.get(Course, course_id)
    if course is not None and course.owner_id != current_user.id and is_course_author(db, course, current_user):
        raise HTTPException(status_code=403, detail=(
            "Chỉ giảng viên đã tạo môn học mới đổi tên, xóa hoặc liên kết Moodle cho môn học này được."))
    if course is None or course.owner_id != current_user.id or course.lti_owner_role not in {None, "teacher"}:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


@router.post("")
@limiter.limit("30/minute", key_func=user_or_address)
def create_course(
    request: Request, payload: CourseCreate, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_author(current_user)
    course = Course(name=payload.name, owner_id=current_user.id)
    db.add(course)
    db.commit()
    db.refresh(course)
    return {"id": course.id, "name": course.name, "created_at": course.created_at, "moodle_course_id": None,
            "is_owner": True}


@router.patch("/{course_id}")
@limiter.limit("30/minute", key_func=user_or_address)
def rename_course(
    request: Request, course_id: uuid.UUID, payload: CourseCreate, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course = _get_owned_course(course_id, db, current_user)
    course.name = payload.name
    db.commit()
    return {"id": course.id, "name": course.name, "created_at": course.created_at,
            "moodle_course_id": course.moodle_course_id, "is_owner": True}


@router.get("")
def list_courses(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    # The courses one owns, and those of the same LMS course one teaches in as well (alembic 0049).
    teaching = select(CourseMember.course_id).where(CourseMember.user_id == current_user.id, CourseMember.role == "teacher")
    courses = (
        db.query(Course)
        .filter(or_(
            (Course.owner_id == current_user.id) & or_(Course.lti_owner_role.is_(None), Course.lti_owner_role == "teacher"),
            Course.id.in_(teaching),
        ))
        .order_by(Course.created_at.desc())
        .all()
    )
    return [
        {"id": c.id, "name": c.name, "created_at": c.created_at, "moodle_course_id": c.moodle_course_id,
         "is_owner": c.owner_id == current_user.id}
        for c in courses
    ]


@router.get("/moodle/courses")
@limiter.limit("30/minute", key_func=user_or_address)
def list_moodle_courses(
    request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    try:
        return teacher_courses(db, current_user)
    except MOODLE_FAILURES as error:
        raise moodle_failure(error, db) from error


@router.post("/{course_id}/link-moodle")
def link_moodle_course(
    course_id: uuid.UUID,
    payload: LinkMoodleCourse,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_owned_course(course_id, db, current_user)
    moodle_course_id = payload.moodle_course_id
    try:
        require_course_author(db, current_user, moodle_course_id)
    except MOODLE_FAILURES as error:
        raise moodle_failure(error, db) from error
    # Read again: it may have been linked, handed over or deleted while Moodle answered.
    db.expire_all()
    course = _get_owned_course(course_id, db, current_user)
    if course.moodle_course_id not in (None, moodle_course_id):
        raise HTTPException(status_code=409, detail=(
            f"Môn học đang liên kết với khóa học Moodle #{course.moodle_course_id}. Hãy hủy liên kết trước."))
    course.moodle_course_id = moodle_course_id
    db.commit()
    return {"moodle_course_id": moodle_course_id}


@router.delete("/{course_id}/link-moodle")
def unlink_moodle_course(
    course_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Clears the link only -- never touches the Moodle side, since the
    teacher may have added content there beyond what this app manages."""
    course = _get_owned_course(course_id, db, current_user)
    course.moodle_course_id = None
    db.commit()
    return {"moodle_course_id": None}


@router.delete("/{course_id}")
def delete_course(
    course_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Deletes the course and everything under it (documents, chunks,
    modules, quizzes, chat history) via ON DELETE CASCADE -- migration
    3d8f2a1c6e9b. Does not touch Moodle even if linked, same reasoning as
    unlink_moodle_course above.
    """
    course = _get_owned_course(course_id, db, current_user)
    # Lock in the same order as upload completion before collecting the files and jobs.
    if db.scalar(select(Course.id).where(Course.id == course_id).with_for_update()) is None:
        raise HTTPException(status_code=404, detail="Course not found")
    documents = db.execute(
        select(Document.id, Document.filename, Document.status, Document.storage_key, Document.created_at)
        .where(Document.course_id == course_id).order_by(Document.id).with_for_update()
    ).all()
    check_study_references(db, db.scalars(select(Module.id).where(Module.course_id == course_id)))
    refuse_while_working(db, [doc.id for doc in documents])
    for doc in documents:
        schedule_upload_deletion(db, "uploads", upload_key(doc.id, doc.filename), doc.storage_key,
                                 awaiting=doc.status == DocumentStatus.awaiting_upload, created_at=doc.created_at)
    schedule_file_deletions(db, "media", media_keys_for_course(db, course_id))
    db.delete(course)
    commit_deletion(db)
    return {"status": "deleted"}


@router.get("/{course_id}/moodle-sections")
def get_moodle_sections(
    course_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    # Every author publishes, so every author picks a section.
    course = require_authored_course(db, db.get(Course, course_id), current_user)
    if course.moodle_course_id is None:
        raise HTTPException(status_code=400, detail="Course is not linked to a Moodle course yet")
    try:
        require_course_author(db, current_user, course.moodle_course_id)
        return moodle_client.get_course_sections(course.moodle_course_id)
    except MOODLE_FAILURES as e:
        raise moodle_failure(e, db, course) from e
