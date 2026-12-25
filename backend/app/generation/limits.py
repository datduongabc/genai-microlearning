"""Reserve module generations, and the pictures and renders of videos, in the same transaction that
enqueues their jobs."""
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import release_connection
from app.models import Course, User
from app.moodle import client
from app.moodle.errors import MOODLE_FAILURES

# The users' day: a limit that ran out in the evening comes back at their midnight, not at 07:00.
# A fixed offset is exact, as Vietnam keeps no daylight saving time.
LOCAL_TIME = timezone(timedelta(hours=7))


def today() -> date:
    return datetime.now(LOCAL_TIME).date()


def has_full_access(db: Session, user: User) -> bool:
    """Whether the account generates without the daily limit: it is linked to a Moodle course its
    Moodle user may still teach. Asks Moodle, so the caller calls it before locking any row: Moodle
    can take seconds (4 s when its host name does not resolve). The connection goes back to the pool meanwhile."""
    if user.moodle_user_id is None:
        return False
    linked_ids = set(db.scalars(select(Course.moodle_course_id).where(
        Course.owner_id == user.id, Course.moodle_course_id.is_not(None))))
    if not linked_ids:
        return False
    actor_id = user.moodle_user_id
    release_connection(db)
    try:
        identity = client.teacher_courses(actor_id)
    except MOODLE_FAILURES:
        return False
    return bool(identity['exists'] and linked_ids.intersection(course['id'] for course in identity['courses']))


def reserve_generations(db: Session, user: User, *, full_access: bool, count: int = 1, noun: str = "mô-đun") -> None:
    """`full_access` is has_full_access, asked by the caller before it locked anything."""
    # Different documents can generate concurrently; serialize counters on the account.
    db.refresh(user, with_for_update=True)
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Tài khoản đã bị vô hiệu hóa.")
    day = today()
    used = user.generation_count if user.generation_day == day else 0
    limit = settings.full_access_daily_generation_limit if full_access else settings.non_teacher_daily_generation_limit
    if used + count > limit:
        raise HTTPException(status_code=429, detail=(
            f"Hôm nay bạn đã dùng hết {limit} lượt tạo nội dung. Hãy quay lại vào ngày mai." if full_access else
            f"Mỗi ngày bạn được tạo tối đa {limit} {noun}. "
            "Liên kết môn học với một khóa học Moodle bạn quản lý để bỏ giới hạn này."
        ))
    user.generation_day = day
    user.generation_count = used + count


def _count_today(db: Session, user: User, kind: str, count: int, limit: int, refusal: str) -> None:
    """`count` more of `kind` today, the account row locked as reserve_generations locks it."""
    db.refresh(user, with_for_update=True)
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Tài khoản đã bị vô hiệu hóa.")
    day = today()
    used = getattr(user, f"{kind}_count") if getattr(user, f"{kind}_day") == day else 0
    if used + count > limit:
        raise HTTPException(status_code=429, detail=refusal.format(limit=limit, left=max(limit - used, 0)))
    setattr(user, f"{kind}_day", day)
    setattr(user, f"{kind}_count", used + count)


def reserve_video_redraws(db: Session, user: User, images: int) -> None:
    """Counts the pictures asked for, not the requests: a request for five costs five times one.

    For every account, Moodle-linked or not: each picture is paid, and nobody else is accountable for them."""
    _count_today(db, user, "video_redraw", images, settings.video_redraws_per_day,
                 "Mỗi ngày bạn được vẽ tối đa {limit} hình, hôm nay còn {left} hình. Hãy quay lại vào ngày mai.")


def reserve_edit(db: Session, user: User) -> None:
    """Committed at once, so the account row is not held while the model writes the change."""
    _count_today(db, user, "edit", 1, settings.edits_per_day,
                 "Mỗi ngày bạn được sửa theo yêu cầu tối đa {limit} lần. Hãy quay lại vào ngày mai.")
    db.commit()


def reserve_evidence_check(db: Session, user: User) -> None:
    """Committed at once, so the account row is not held while the model reads the module."""
    _count_today(db, user, "evidence_check", 1, settings.evidence_checks_per_day,
                 "Mỗi ngày bạn được đối chiếu tài liệu tối đa {limit} lần. Hãy quay lại vào ngày mai.")
    db.commit()


def reserve_video_render(db: Session, user: User) -> None:
    _count_today(db, user, "video_render", 1, settings.video_renders_per_day,
                 "Mỗi ngày bạn được dựng video tối đa {limit} lần. Hãy quay lại vào ngày mai.")
