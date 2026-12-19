from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models import Job, JobStatus, Module


def check_study_references(db: Session, module_ids) -> None:
    if db.scalar(text("SELECT modules_referenced_by_study(CAST(:ids AS uuid[]))"),
                 {"ids": list(module_ids)}):
        raise HTTPException(status_code=409, detail=(
            "Mô-đun này đang nằm trong một nghiên cứu. Hãy gỡ nó khỏi nghiên cứu trước rồi xóa."))


def commit_deletion(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if getattr(error.orig, "sqlstate", None) == "23503":
            raise HTTPException(status_code=409, detail=(
                "Không xóa được vì nội dung này đang được dùng ở nơi khác, như một nghiên cứu hoặc một lượt chấm.")) from error
        raise


def refuse_while_working(db: Session, document_ids) -> None:
    """409 while a job of these documents is running: it would keep calling paid models after its
    rows are gone, then drop the result, and a render would leave its file behind. A queued job is
    deleted with them before any worker takes it, so a file uploaded by mistake can go at once."""
    message = "Tài liệu đang được xử lý hoặc đang sinh nội dung, vui lòng chờ xong rồi xóa."
    jobs = select(Job.status).where(
        Job.document_id.in_(document_ids)
        | Job.module_id.in_(select(Module.id).where(Module.document_id.in_(document_ids)))
    )
    refuse_running_jobs(db, jobs, message)


def refuse_running_jobs(db: Session, jobs, message: str) -> None:
    try:
        # Claim and retry take the same row lock. If one already holds it, do not wait while
        # holding a document lock, since a worker finishing a step may need the document.
        statuses = db.scalars(jobs.order_by(Job.id).with_for_update(nowait=True)).all()
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != "55P03":
            raise
        raise HTTPException(status_code=409, detail=message) from error
    if JobStatus.running in statuses:
        raise HTTPException(status_code=409, detail=message)
