import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, is_course_author
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db
from app.jobs.failures import EDITOR_RETRIED_JOBS
from app.jobs.queue import EDITOR_RETRY_MESSAGE, retry_failed_job
from app.models import Course, Document, Job, JobStatus, User

router = APIRouter(prefix="/jobs", tags=["jobs"], dependencies=[Depends(get_current_user)])


@router.post("/{job_id}/retry")
# A retry is not charged against the daily quota, so this is what bounds its model calls.
@limiter.limit("5/minute", key_func=user_or_address)
def retry_job(request: Request, job_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The lecturer's "Thử lại" on their own failed document or failed module generation: the
    same job runs again from where it stopped, with nothing re-uploaded and no extra module.
    What is not theirs answers 404 like what does not exist, by the ownership check here and by
    RLS (via get_db()): each layer has to hold on its own."""
    job = db.get(Job, job_id)
    doc = db.get(Document, job.document_id) if job is not None and job.document_id is not None else None
    if doc is None or not is_course_author(db, doc.course, current_user):
        raise HTTPException(status_code=404, detail="Job not found")
    if job.job_type in EDITOR_RETRIED_JOBS:
        raise HTTPException(status_code=409, detail=EDITOR_RETRY_MESSAGE)
    if not retry_failed_job(db, job_id):
        if db.scalar(select(Course.id).where(
            Course.id == doc.course_id, Course.id.in_(select(func.app_authored_course_ids())),
        )) is None:
            raise HTTPException(status_code=404, detail="Job not found")
        raise HTTPException(status_code=409, detail="Tác vụ này không còn lỗi nên không cần thử lại.")
    db.commit()
    return {"id": job_id, "status": JobStatus.queued}
