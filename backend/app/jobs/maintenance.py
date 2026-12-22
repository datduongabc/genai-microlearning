"""Periodic cleanup of terminal jobs, expired tokens, abandoned uploads and old chat messages."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import aliased

from app.config import settings
from app.db import WorkerSessionLocal
from app.jobs.failures import newer_job_matches
from app.jobs.file_deletions import ABANDONED_UPLOAD_AGE, drain_file_deletions, schedule_upload_deletion
from app.models import (
    Document,
    DocumentStatus,
    Job,
    JobStatus,
    LtiLaunchCode,
    LtiLoginState,
    RefreshToken,
    StudyFile,
)
from app.storage import study_file_key, upload_key

logger = logging.getLogger(__name__)

# A revoked refresh token is rejected either way (revoked_at is checked, and a
# deleted row is "not found"), so it is only kept briefly to help diagnose a
# rotation problem.
REVOKED_REFRESH_TOKEN_GRACE = timedelta(days=1)


def _purge_old_chats(db) -> int:
    """Messages past the retention the school set, then the conversations left with none."""
    if not settings.chat_retention_days:
        return 0
    # A database function, because the worker has no right on the chat tables (migration 0072).
    return db.scalar(select(func.app_purge_old_chats(settings.chat_retention_days)))


def _past_retention(job, status: JobStatus, now: datetime) -> tuple:
    days = settings.done_job_retention_days if status == JobStatus.done else settings.failed_job_retention_days
    return job.status == status, job.finished_at < now - timedelta(days=days)


def purge_old_records() -> dict[str, int]:
    """Returns how many rows were removed, per kind.

    Queued and running jobs are never touched, however old: they are either
    still to run or the sweeper's business. Failed jobs outlive finished ones
    because the monitoring page is how failures get noticed."""
    now = datetime.now(UTC)
    db = WorkerSessionLocal()
    try:
        newer = aliased(Job)
        # Keep the fact that a failure was replaced even after its replacement ages out.
        db.execute(update(Job).where(
            Job.status == JobStatus.failed, ~Job.superseded,
            exists().where(
                *newer_job_matches(newer),
                or_(and_(*_past_retention(newer, JobStatus.done, now)),
                    and_(*_past_retention(newer, JobStatus.failed, now))),
            ),
        ).values(superseded=True))
        finished_jobs = db.query(Job).filter(*_past_retention(Job, JobStatus.done, now)).delete(synchronize_session=False)
        failed_jobs = db.query(Job).filter(*_past_retention(Job, JobStatus.failed, now)).delete(synchronize_session=False)
        tokens = (
            db.query(RefreshToken)
            .filter(
                or_(
                    RefreshToken.expires_at < now,
                    RefreshToken.revoked_at < now - REVOKED_REFRESH_TOKEN_GRACE,
                )
            )
            .delete(synchronize_session=False)
        )
        # LTI logins that were started and never finished, and launch codes never traded.
        lti = sum(
            db.query(model).filter(model.expires_at < now).delete(synchronize_session=False)
            for model in (LtiLoginState, LtiLaunchCode)
        )
        abandoned = (
            db.query(Document)
            .filter(Document.status == DocumentStatus.awaiting_upload,
                    Document.created_at < now - ABANDONED_UPLOAD_AGE)
            .with_for_update(skip_locked=True).all()
        )
        for doc in abandoned:
            schedule_upload_deletion(db, "uploads", upload_key(doc.id, doc.filename), None,
                                     awaiting=True, created_at=doc.created_at)
            db.delete(doc)
        abandoned_files = db.execute(
            delete(StudyFile).where(StudyFile.status == "awaiting_upload",
                                    StudyFile.created_at < now - ABANDONED_UPLOAD_AGE)
            .returning(StudyFile.id, StudyFile.filename, StudyFile.created_at)
        ).all()
        for file in abandoned_files:
            schedule_upload_deletion(db, "study_files", study_file_key(file.id, file.filename), None,
                                     awaiting=True, created_at=file.created_at)
        chat_messages = _purge_old_chats(db)
        db.commit()
    finally:
        db.close()
    drain_file_deletions()

    removed = {"jobs": finished_jobs + failed_jobs, "refresh_tokens": tokens, "lti": lti,
               "abandoned_uploads": len(abandoned) + len(abandoned_files), "chat_messages": chat_messages}
    if any(removed.values()):
        logger.info(
            f"[maintenance] removed {removed['jobs']} old job(s), {removed['refresh_tokens']} dead refresh token(s), "
            f"{removed['abandoned_uploads']} abandoned upload(s), "
            f"{removed['chat_messages']} old chat message(s)"
        )
    return removed
