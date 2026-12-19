import hashlib
import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, is_course_author
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db
from app.export.lesson import (
    build_book_chapters,
    content_review_required,
    explanations,
    failing_questions,
    find_component,
    plain,
    reader_questions,
    render_question,
)
from app.generation.module_generation_pipeline import is_control
from app.models import ComponentType, Course, Module, PublishedQuestion, User
from app.moodle import client as moodle_client
from app.moodle.accounts import require_course_author, require_moodle_user_id
from app.moodle.errors import MOODLE_FAILURES, moodle_failure

router = APIRouter(prefix="/modules", tags=["moodle"], dependencies=[Depends(get_current_user)])


class PublishRequest(BaseModel):
    """Use a stable Moodle section ID, 0 to append a section, or null for the general section."""

    model_config = ConfigDict(extra="forbid")

    section_id: int | None = Field(default=None, ge=0, le=2**53 - 1)
    # The lecturer confirmed that a module already on Moodle goes there a second time.
    republish: bool = False


_PARTS = (("book_cmid", "Book"), ("practice_cmid", "Practice"), ("quiz_cmid", "Quiz"))
_MISSING_ACTIVITY = (
    "Một hoạt động hoặc chủ đề của lần xuất bản trước đã bị xóa hay di chuyển trên Moodle, nên lần đó đã được hủy. "
    "Lần xuất bản tiếp theo sẽ tạo lại đầy đủ; hãy xóa các hoạt động còn sót lại của lần trước nếu không cần."
)


def _hold_publish(db: Session, module_id: uuid.UUID) -> None:
    # Serialize publishes without holding a row lock that would block edits during Moodle calls.
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
                     {"key": f"moodle-publish:{module_id}"}):
        raise HTTPException(status_code=409, detail="Mô-đun đang được xuất bản lên Moodle. Hãy chờ lần này xong.")


@router.post("/{module_id}/publish-to-moodle")
@limiter.limit("20/minute", key_func=user_or_address)
def publish_to_moodle(
    request: Request,
    module_id: uuid.UUID,
    payload: PublishRequest = PublishRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    module = db.get(Module, module_id)
    if module is None or not is_course_author(db, module.course, current_user):
        raise HTTPException(status_code=404, detail="Module not found")

    if is_control(db, module.id):
        raise HTTPException(
            status_code=422,
            detail="Bản đối chứng chỉ dùng cho nghiên cứu nên không đẩy lên Moodle được.",
        )

    if review := content_review_required(module):
        raise HTTPException(status_code=422, detail=review)

    failing = failing_questions(module)
    if failing:
        raise HTTPException(
            status_code=422,
            detail=f"Còn {len(failing)} câu hỏi cần xem lại ({', '.join(failing)}). "
            "Lý do ghi dưới từng câu; hãy sửa trước khi đẩy lên Moodle.",
        )

    _hold_publish(db, module_id)
    db.refresh(module)
    course = db.get(Course, module.course_id, populate_existing=True)
    course_id = course.moodle_course_id
    if course_id is None:
        raise HTTPException(
            status_code=400,
            detail="Course is not linked to a Moodle course yet -- link one first "
            "(POST /courses/{id}/link-moodle)",
        )

    # An unlinked account cannot publish, even when its course link is retained.
    actor_user_id = require_moodle_user_id(current_user)
    chapters = build_book_chapters(module, moodle_math=True)
    if not chapters:
        raise HTTPException(status_code=422, detail="Mô-đun chưa có nội dung nào để đẩy lên Moodle.")
    if module.moodle_published_at is not None and not payload.republish:
        raise HTTPException(status_code=409, detail="Mô-đun này đã được xuất bản lên Moodle. Xuất bản lại sẽ tạo thêm một bản nữa.")

    checkpoint = module.moodle_partial_cmids
    if checkpoint is not None:
        if "section_id" not in checkpoint:
            raise HTTPException(status_code=409, detail=(
                "Lần xuất bản trước chưa hoàn tất và không lưu định danh chủ đề trên Moodle. "
                "Hãy nhờ quản trị viên kiểm tra các hoạt động đã tạo trên Moodle."
            ))
        if course_id != checkpoint["course_id"]:
            raise HTTPException(status_code=409, detail=(
                f"Lần xuất bản trước chưa hoàn tất. Hãy liên kết lại khóa học Moodle {checkpoint['course_id']} để tiếp tục."
            ))

    section_id = payload.section_id
    try:
        require_course_author(db, current_user, course_id)
        if section_id is None:
            sections = moodle_client.get_course_sections(course_id)
            section_id = next((section["id"] for section in sections if section["sectionnum"] == 0), None)
            if section_id is None:
                raise HTTPException(status_code=409, detail="Không tìm thấy chủ đề đã chọn trong khóa học Moodle.")
    except MOODLE_FAILURES as e:
        raise moodle_failure(e, db, course) from e

    if checkpoint is not None and section_id != checkpoint["section_id"]:
        target = "Tạo chủ đề mới" if checkpoint["section_id"] == 0 else f"chủ đề Moodle #{checkpoint['section_id']}"
        raise HTTPException(status_code=409, detail=f"Lần xuất bản trước chưa hoàn tất. Hãy chọn lại {target} để tiếp tục.")

    if checkpoint is None:
        # A request key must survive even a crash before the first Moodle response arrives.
        checkpoint = {"attempt_id": uuid.uuid4().hex, "course_id": course_id, "section_id": section_id, "cmids": {}}
        module.moodle_partial_cmids = checkpoint

    attempt_id = checkpoint["attempt_id"]
    book_request_id = f"{attempt_id}-book"
    cmids = dict(checkpoint["cmids"])
    title = plain(module.title)
    quizzes = {}
    snapshots = []
    for kind in (ComponentType.practice, ComponentType.quiz):
        if f"{kind.value}_cmid" in cmids or (component := find_component(module, kind)) is None:
            continue
        questions = []
        targets = component.content.get("questions", [])
        for position, reader in reader_questions(component, explanations(module, kind)):
            question = render_question(reader, moodle_math=True)
            digest = hashlib.sha256(json.dumps(question, sort_keys=True).encode()).hexdigest()[:8]
            key = f"{attempt_id}-{kind.value}-{position}-{digest}"
            questions.append({**question, "idnumber": key})
            snapshots.append({
                "course_id": module.course_id, "module_id": module_id, "key": key, "component": kind.value,
                "position": position, "target": targets[position].get("target") if position < len(targets) else None,
                "stem": reader["stem"], "choices": reader["choices"], "correct_index": reader["correct_index"],
            })
        if questions:
            quizzes[kind] = questions

    if snapshots:
        db.execute(insert(PublishedQuestion).values(snapshots).on_conflict_do_nothing(index_elements=["key"]))
    db.commit()
    _hold_publish(db, module_id)
    db.refresh(module)
    db.refresh(course)
    if module.moodle_partial_cmids != checkpoint or course.moodle_course_id != course_id:
        raise HTTPException(status_code=409, detail="Lần xuất bản hoặc khóa học Moodle đã thay đổi. Hãy tải lại trang.")

    try:
        cmids["book_cmid"] = moodle_client.create_book(
            course_id, title or "Mô-đun", chapters, section_id,
            actor_user_id=actor_user_id, request_id=book_request_id, acknowledged_cmids=list(cmids.values()),
        )

        # Practice comes before the quiz: it is the rehearsal.
        for kind, questions in quizzes.items():
            cmids[f"{kind.value}_cmid"] = moodle_client.create_quiz(
                course_id, f"{title} - {kind.value.capitalize()}", questions,
                actor_user_id=actor_user_id,
                behaviour="immediatefeedback" if kind == ComponentType.practice else "deferredfeedback",
                request_id=f"{attempt_id}-{kind.value}", book_request_id=book_request_id,
            )
    except MOODLE_FAILURES as e:
        missing = isinstance(e, moodle_client.MoodleError) and e.errorcode == "publishactivitymissing"
        if missing:
            module.moodle_partial_cmids = None
        elif cmids != checkpoint["cmids"]:
            module.moodle_partial_cmids = {**checkpoint, "cmids": cmids}
        failure = HTTPException(status_code=409, detail=_MISSING_ACTIVITY) if missing else moodle_failure(e, db, course)
        if missing or cmids != checkpoint["cmids"]:
            db.commit()
        created = [f"{name} (cmid {cmids[key]})" for key, name in _PARTS if key in cmids]
        if created and not missing:
            failure.detail += (f" Đã có trên Moodle: {', '.join(created)}. Lần xuất bản tiếp theo chỉ tạo các phần "
                               "còn thiếu, nên đừng xóa các hoạt động này.")
        raise failure from e

    module.moodle_published_at = datetime.now(UTC)
    module.moodle_partial_cmids = None
    db.commit()
    return {"moodle_course_id": course_id, **cmids}
