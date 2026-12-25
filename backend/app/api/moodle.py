import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, is_course_author
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db, release_connection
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
from app.moodle.accounts import require_moodle_user_id
from app.moodle.errors import DELETED_COURSE, MOODLE_FAILURES, moodle_failure
from app.moodle.publishing import SectionRequest, publish_section

router = APIRouter(prefix="/modules", tags=["moodle"], dependencies=[Depends(get_current_user)])


class PublishRequest(SectionRequest):
    # The lecturer confirmed that a module already on Moodle goes there a second time.
    republish: bool = False


_PARTS = (("book_cmid", "Book"), ("practice_cmid", "Practice"), ("quiz_cmid", "Quiz"))
_MISSING_ACTIVITY = (
    "Một hoạt động hoặc chủ đề của lần xuất bản trước đã bị xóa hay di chuyển trên Moodle, nên lần đó đã được hủy. "
    "Lần xuất bản tiếp theo sẽ tạo lại đầy đủ; hãy xóa các hoạt động còn sót lại của lần trước nếu không cần."
)


# A crashed API task leaves its claim behind, so it has to end by itself. Longer than the three calls to Moodle at
# their timeout (app/moodle/client.py). A publish that outlives it does no harm: the next one sends the same request
# IDs, and the plugin answers those with the activities it already made.
PUBLISH_CLAIM = timedelta(minutes=3)


def _publishable(db: Session, module_id: uuid.UUID, user: User, payload: PublishRequest, *, lock: bool = False,
                 ) -> tuple[Module, Course]:
    """The module and its Moodle-linked course as they are now, or the refusal the lecturer can act on."""
    module = db.get(Module, module_id, with_for_update=lock, populate_existing=True)
    if module is None or not is_course_author(db, module.course, user):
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

    if module.moodle_publishing_until is not None and module.moodle_publishing_until > datetime.now(UTC):
        raise HTTPException(status_code=409, detail="Mô-đun đang được xuất bản lên Moodle. Hãy chờ lần này xong.")
    course = module.course
    if course.moodle_course_id is None:
        raise HTTPException(
            status_code=400,
            detail="Course is not linked to a Moodle course yet -- link one first "
            "(POST /courses/{id}/link-moodle)",
        )

    # An unlinked account cannot publish, even when its course link is retained.
    require_moodle_user_id(user)
    if module.moodle_published_at is not None and not payload.republish:
        raise HTTPException(status_code=409, detail="Mô-đun này đã được xuất bản lên Moodle. Xuất bản lại sẽ tạo thêm một bản nữa.")

    checkpoint = module.moodle_partial_cmids
    if checkpoint is not None and "section_id" not in checkpoint:
        raise HTTPException(status_code=409, detail=(
            "Lần xuất bản trước chưa hoàn tất và không lưu định danh chủ đề trên Moodle. "
            "Hãy nhờ quản trị viên kiểm tra các hoạt động đã tạo trên Moodle."
        ))
    return module, course


def _dead_attempt(db: Session, module: Module, course: Course) -> str | None:
    """The unfinished attempt this publish may drop: its Moodle course was deleted, and its activities with it, so
    nothing is left to resume or to duplicate. While that course exists, the attempt can only go on there."""
    checkpoint = module.moodle_partial_cmids
    if checkpoint is None or checkpoint["course_id"] == course.moodle_course_id:
        return None
    release_connection(db)
    try:
        deleted = moodle_client.get_course(checkpoint["course_id"]) is None
    except MOODLE_FAILURES as e:
        raise moodle_failure(e, db) from e
    if not deleted:
        raise _other_course(checkpoint)
    return checkpoint["attempt_id"]


def _other_course(checkpoint: dict) -> HTTPException:
    return HTTPException(status_code=409, detail=(
        f"Lần xuất bản trước chưa hoàn tất. Hãy liên kết lại khóa học Moodle {checkpoint['course_id']} để tiếp tục."
    ))


def _chapters(module: Module) -> list[dict]:
    chapters = build_book_chapters(module, moodle_math=True)
    if not chapters:
        raise HTTPException(status_code=422, detail="Mô-đun chưa có nội dung nào để đẩy lên Moodle.")
    return chapters


def _end_claim(db: Session, module_id: uuid.UUID, attempt_id: str, **outcome) -> None:
    """Records how the attempt ended and lets the next publish in. Nothing is written when the module was deleted
    meanwhile, or when the attempt is no longer the module's: its claim ran out and another publish finished it."""
    module = db.get(Module, module_id, with_for_update=True, populate_existing=True)
    if module is not None and (module.moodle_partial_cmids or {}).get("attempt_id") == attempt_id:
        for name, value in outcome.items():
            setattr(module, name, value)
        module.moodle_publishing_until = None
    release_connection(db)


@router.post("/{module_id}/publish-to-moodle")
@limiter.limit("20/minute", key_func=user_or_address)
def publish_to_moodle(
    request: Request,
    module_id: uuid.UUID,
    payload: PublishRequest = PublishRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """No database connection is held while Moodle answers, which can take minutes: the claim on the module, not a
    lock, is what keeps a second publish out."""
    module, course = _publishable(db, module_id, current_user, payload)
    _chapters(module)
    course_id = course.moodle_course_id
    dead_attempt = _dead_attempt(db, module, course)
    release_connection(db)
    section_id = publish_section(db, current_user, course, course_id, payload.section_id)

    # Everything read before Moodle answered may have changed since.
    db.expire_all()
    module, course = _publishable(db, module_id, current_user, payload, lock=True)
    if course.moodle_course_id != course_id:
        raise HTTPException(status_code=409, detail="Lần xuất bản hoặc khóa học Moodle đã thay đổi. Hãy tải lại trang.")
    chapters = _chapters(module)
    actor_user_id = require_moodle_user_id(current_user)

    checkpoint = module.moodle_partial_cmids
    if checkpoint is not None and checkpoint["course_id"] != course_id:
        if checkpoint["attempt_id"] != dead_attempt:
            raise _other_course(checkpoint)
        checkpoint = None
    if checkpoint is not None and section_id != checkpoint["section_id"]:
        target = "Tạo chủ đề mới" if checkpoint["section_id"] == 0 else f"chủ đề Moodle #{checkpoint['section_id']}"
        raise HTTPException(status_code=409, detail=f"Lần xuất bản trước chưa hoàn tất. Hãy chọn lại {target} để tiếp tục.")

    if checkpoint is None:
        # A request key must survive even a crash before the first Moodle response arrives.
        checkpoint = {"attempt_id": uuid.uuid4().hex, "course_id": course_id, "section_id": section_id, "cmids": {}}
        module.moodle_partial_cmids = checkpoint
    module.moodle_publishing_until = datetime.now(UTC) + PUBLISH_CLAIM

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
    release_connection(db)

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
    except Exception as e:
        missing = isinstance(e, moodle_client.MoodleError) and e.errorcode == "publishactivitymissing"
        _end_claim(db, module_id, attempt_id, moodle_partial_cmids=None if missing else {**checkpoint, "cmids": cmids})
        if not isinstance(e, MOODLE_FAILURES):
            raise
        if missing:
            raise HTTPException(status_code=409, detail=_MISSING_ACTIVITY) from e
        failure = moodle_failure(e, db, course)
        # The activities of a deleted course are gone too, so there is nothing to keep.
        created = [f"{name} (cmid {cmids[key]})" for key, name in _PARTS if key in cmids]
        if created and failure.detail != DELETED_COURSE:
            failure.detail += (f" Đã có trên Moodle: {', '.join(created)}. Lần xuất bản tiếp theo chỉ tạo các phần "
                               "còn thiếu, nên đừng xóa các hoạt động này.")
        raise failure from e

    _end_claim(db, module_id, attempt_id, moodle_partial_cmids=None, moodle_published_at=datetime.now(UTC),
               moodle_course_id=course_id, moodle_cmid=cmids["book_cmid"])
    return {"moodle_course_id": course_id, **cmids}


_BOOK_CHANGED = (
    "Sách nội dung đã được sửa trực tiếp trên Moodle nên chưa cập nhật, để không làm mất phần sửa đó. "
    "Hãy xuất bản lại để tạo một bản mới."
)
_BOOK_MISSING = "Sách nội dung của lần xuất bản trước không còn trên Moodle. Hãy xuất bản lại để tạo bản mới."


@router.post("/{module_id}/update-on-moodle")
@limiter.limit("20/minute", key_func=user_or_address)
def update_on_moodle(
    request: Request, module_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    """Writes the module's lesson over the Book it published last. The Practice and the Quiz stay as they are: learners
    may have answered them, and Moodle grades an attempt against the questions it was made with."""
    module, course = _publishable(db, module_id, current_user, PublishRequest(republish=True))
    course_id, cmid = module.moodle_course_id, module.moodle_cmid
    if cmid is None or course_id != course.moodle_course_id:
        raise HTTPException(status_code=409, detail="Mô-đun này chưa có sách nội dung nào trên khóa học Moodle đang liên kết.")
    chapters = _chapters(module)
    actor_user_id = require_moodle_user_id(current_user)
    release_connection(db)
    try:
        moodle_client.update_book(course_id, cmid, chapters, actor_user_id=actor_user_id)
    except MOODLE_FAILURES as e:
        errorcode = getattr(e, "errorcode", None)
        if errorcode == "bookchanged":
            raise HTTPException(status_code=409, detail=_BOOK_CHANGED) from e
        if errorcode == "publishactivitymissing":
            _set_book(db, module_id, cmid, moodle_course_id=None, moodle_cmid=None)
            raise HTTPException(status_code=409, detail=_BOOK_MISSING) from e
        raise moodle_failure(e, db, course) from e
    _set_book(db, module_id, cmid, moodle_published_at=datetime.now(UTC))
    return {"moodle_course_id": course_id, "book_cmid": cmid}


def _set_book(db: Session, module_id: uuid.UUID, cmid: int, **values) -> None:
    """Nothing is written when another publish made a newer Book, or the module was deleted, meanwhile."""
    db.execute(update(Module).where(Module.id == module_id, Module.moodle_cmid == cmid).values(**values)
               .execution_options(synchronize_session=False))
    db.commit()
