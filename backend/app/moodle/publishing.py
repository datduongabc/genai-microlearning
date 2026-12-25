"""Section selection for Moodle activities and publishing media as LTI links."""

import re
import uuid
from collections.abc import Callable
from pathlib import PurePath

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import release_connection
from app.models import Course, Document, FlashcardSet, LtiContext, LtiDeployment, LtiPlatform, User, Video
from app.moodle import client
from app.moodle.accounts import require_course_author, require_moodle_user_id
from app.moodle.errors import MOODLE_FAILURES, moodle_failure


class SectionRequest(BaseModel):
    """Use a stable Moodle section ID, 0 to append a section, or null for the general section."""

    model_config = ConfigDict(extra="forbid")

    section_id: int | None = Field(default=None, ge=0, le=2**53 - 1)


_SECTION_MISSING = "Không tìm thấy chủ đề đã chọn trong khóa học Moodle."
_OTHER_COURSE = "Khóa học Moodle này đã mở một khóa học khác trong hệ thống."
_LTI_MISSING = "Quản trị viên chưa đăng ký công cụ LTI cho Moodle này."


def publish_section(db: Session, user: User, course: Course, course_id: int, section_id: int | None) -> int:
    try:
        require_course_author(db, user, course_id)
        if section_id is None:
            sections = client.get_course_sections(course_id)
            section_id = next((section["id"] for section in sections if section["sectionnum"] == 0), None)
            if section_id is None:
                raise HTTPException(status_code=409, detail=_SECTION_MISSING)
    except MOODLE_FAILURES as error:
        raise moodle_failure(error, db, course) from error
    return section_id


def media_moodle_detail(db: Session, media: FlashcardSet | Video) -> dict:
    course_id = db.get_one(Course, media.course_id).moodle_course_id
    activity = None
    if course_id is not None and media.moodle_course_id == course_id and media.moodle_cmid is not None:
        activity = {"course_id": course_id, "cmid": media.moodle_cmid}
    return {"moodle_course_id": course_id, "moodle": activity}


def _media_deployment(db: Session, course: Course, course_id: int) -> tuple[LtiDeployment, str]:
    """The LTI tool the activity opens, and its client ID. Refuses a Moodle course that opens another course here."""
    deployments = db.execute(
        select(LtiDeployment, LtiPlatform.client_id, LtiContext.course_id)
        .join(LtiPlatform, LtiPlatform.id == LtiDeployment.platform_id)
        .outerjoin(LtiContext, and_(
            LtiContext.platform_id == LtiDeployment.platform_id,
            LtiContext.deployment_id == LtiDeployment.deployment_id,
            LtiContext.context_id == str(course_id),
        ))
        .where(LtiPlatform.links_moodle)
    ).all()
    candidates = [row for row in deployments if row.course_id is not None] or deployments
    if not candidates:
        raise HTTPException(status_code=409, detail=_LTI_MISSING)
    if len(candidates) != 1:
        raise HTTPException(status_code=409, detail="Có nhiều công cụ LTI phù hợp. Hãy nhờ quản trị viên kiểm tra cấu hình Moodle.")
    deployment, client_id, mapped_course = candidates[0]
    if not re.fullmatch(r"[1-9][0-9]{0,18}", deployment.deployment_id):
        raise HTTPException(status_code=409, detail=_LTI_MISSING)
    if mapped_course not in (None, course.id):
        raise HTTPException(status_code=409, detail=_OTHER_COURSE)
    return deployment, client_id


def _map_context(db: Session, deployment: LtiDeployment, course_id: int, app_course_id: uuid.UUID) -> None:
    """The Moodle course opens this course from now on. The unique key decides between this and a first launch that
    came while Moodle was making the activity."""
    key = {"platform_id": deployment.platform_id, "deployment_id": deployment.deployment_id, "context_id": str(course_id)}
    db.execute(insert(LtiContext).values(**key, course_id=app_course_id).on_conflict_do_nothing(index_elements=list(key)))
    if db.scalars(select(LtiContext.course_id).filter_by(**key)).one() != app_course_id:
        raise HTTPException(status_code=409, detail=f"{_OTHER_COURSE} Hãy xóa hoạt động vừa được tạo trên Moodle.")


def publish_media[Media: (FlashcardSet, Video)](
    db: Session, user: User, publishable: Callable[[], Media], section_id: int | None,
) -> Media:
    """`publishable` reads the item with its row locked, or refuses. It is asked twice, because no lock and no
    connection is held while Moodle answers, which can take minutes. Publishing twice at once is harmless: both send
    the same request ID, and the plugin answers the second with the activity it already made."""
    media = publishable()
    course = db.get_one(Course, media.course_id, populate_existing=True)
    course_id = course.moodle_course_id
    if course_id is None:
        raise HTTPException(status_code=400, detail="Hãy liên kết khóa học với Moodle trước khi đưa nội dung lên Moodle.")
    actor_id = require_moodle_user_id(user)
    kind, label = ("flashcards", "Flashcard") if isinstance(media, FlashcardSet) else ("videos", "Video")
    filename = db.scalar(select(Document.filename).where(Document.id == media.document_id))
    title = media.focus or PurePath(filename).stem
    deployment, client_id = _media_deployment(db, course, course_id)
    release_connection(db)
    section_id = publish_section(db, user, course, course_id, section_id)
    try:
        cmid = client.create_lti(
            course_id, f"{label}: {title}"[:255], int(deployment.deployment_id), client_id, f"{kind}/{media.id}",
            actor_user_id=actor_id, section_id=section_id, request_id=f"{kind}-{media.id.hex}-{course_id}",
        )
    except MOODLE_FAILURES as error:
        if isinstance(error, client.MoodleError):
            if error.errorcode == "ltitoolunavailable":
                raise HTTPException(
                    status_code=409,
                    detail="Hãy nhờ quản trị viên kiểm tra đăng ký LTI 1.3 và bật công cụ cho khóa học này trên Moodle.",
                ) from error
            if error.errorcode == "ltitoolrequiresgrades":
                raise HTTPException(
                    status_code=409, detail="Hãy nhờ quản trị viên tắt chế độ bắt buộc nhận điểm của công cụ LTI.",
                ) from error
            if error.errorcode == "publishactivitymissing":
                raise HTTPException(status_code=409, detail=_SECTION_MISSING) from error
            if error.errorcode == "nopermissions":
                raise HTTPException(status_code=403, detail="Bạn không có quyền thêm công cụ LTI vào khóa học Moodle này.") from error
        raise moodle_failure(error, db, course) from error

    # Everything read before Moodle answered may have changed since.
    db.expire_all()
    media = publishable()
    if db.scalar(select(Course.moodle_course_id).where(Course.id == media.course_id)) != course_id:
        raise HTTPException(status_code=409, detail="Khóa học Moodle đã thay đổi. Hãy tải lại trang rồi thử lại.")
    _map_context(db, deployment, course_id, media.course_id)
    media.moodle_course_id = course_id
    media.moodle_cmid = cmid
    if media.published_at is None:
        media.published_at = func.now()
    db.commit()
    return media
