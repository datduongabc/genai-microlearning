"""File cleanup that survives a committed row deletion and a worker restart."""

import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.db import WorkerSessionLocal
from app.models.models import FileDeletion
from app.storage import media_store, sealed_upload_key, study_file_store, upload_store

logger = logging.getLogger(__name__)

# Allow a presigned POST that started just before expiry to finish before deleting its input.
ABANDONED_UPLOAD_AGE = timedelta(hours=1)


def schedule_file_deletions(
    db: Session, store: str, keys: Iterable[str], *, not_before: datetime | None = None,
) -> None:
    rows = [{"store": store, "key": key, "not_before": not_before or datetime.now(UTC)}
            for key in dict.fromkeys(keys)]
    if rows:
        db.execute(insert(FileDeletion).values(rows).on_conflict_do_nothing())


def schedule_upload_deletion(
    db: Session, store: str, key: str, sealed_key: str | None, *, awaiting: bool, created_at: datetime,
) -> None:
    if settings.upload_store == "s3" and (awaiting or sealed_key is not None):
        # Complete may have copied the file and then failed to commit.
        schedule_file_deletions(db, store, [sealed_key or sealed_upload_key(key)])
        schedule_file_deletions(db, store, [key], not_before=created_at + ABANDONED_UPLOAD_AGE)
    else:
        schedule_file_deletions(db, store, [sealed_key or key])


def drain_file_deletions() -> None:
    due = datetime.now(UTC)
    stores = {"uploads": upload_store, "study_files": study_file_store, "media": media_store}
    while True:
        with WorkerSessionLocal.begin() as db:
            deletion = db.scalar(
                select(FileDeletion).where(FileDeletion.not_before <= due)
                .order_by(FileDeletion.not_before, FileDeletion.store, FileDeletion.key)
                .limit(1).with_for_update(skip_locked=True)
            )
            if deletion is None:
                return
            try:
                stores[deletion.store]().delete(deletion.key)
            except Exception:
                logger.exception("Could not remove stored file %s/%s", deletion.store, deletion.key)
                deletion.not_before = datetime.now(UTC) + timedelta(minutes=1)
            else:
                db.delete(deletion)
