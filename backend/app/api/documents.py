import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deletion import check_study_references, commit_deletion, refuse_while_working
from app.api.deps import get_current_user, is_course_author, require_author, require_authored_course
from app.api.media_common import document_passages
from app.api.upload_body import save_upload_body
from app.auth.rate_limit import limiter, user_or_address
from app.db import get_db
from app.ingestion.document_readers import (
    AUDIO_VIDEO_EXTENSIONS,
    LEGACY_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    TRANSCRIPTION_CONSENT_REQUIRED,
)
from app.jobs.failures import open_failures, status_error
from app.jobs.file_deletions import (
    ABANDONED_UPLOAD_AGE,
    schedule_file_deletions,
    schedule_upload_deletion,
)
from app.jobs.queue import enqueue_job
from app.models import (
    Course,
    Document,
    DocumentStatus,
    Job,
    JobStatus,
    JobType,
    Module,
    User,
)
from app.storage import (
    LocalUploadStore,
    S3UploadStore,
    completed_upload,
    media_keys_for_document,
    upload_key,
    upload_store,
)

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[Depends(get_current_user)])

# Giới hạn đã chốt: tài liệu 25 MB, audio 200 MB, video 1 GB.
MAX_UPLOAD_SIZE_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_SIZE_BYTES_AUDIO = 200 * 1024 * 1024
MAX_UPLOAD_SIZE_BYTES_VIDEO = 1024 * 1024 * 1024
# A document in one of these states still has its pipeline running or queued.
_PIPELINE_ACTIVE_STATUSES = (DocumentStatus.uploaded, DocumentStatus.processing)
_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi"}


def _size_limit(suffix: str) -> tuple[int, str]:
    if suffix in _AUDIO_EXTENSIONS:
        return MAX_UPLOAD_SIZE_BYTES_AUDIO, "Tệp âm thanh tối đa 200 MB"
    if suffix in _VIDEO_EXTENSIONS:
        return MAX_UPLOAD_SIZE_BYTES_VIDEO, "Tệp video tối đa 1 GB"
    return MAX_UPLOAD_SIZE_BYTES, "Tài liệu tối đa 25 MB"


def _checked_suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in LEGACY_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Định dạng {suffix} đã cũ và không được hỗ trợ. "
                   f"Hãy mở tệp rồi lưu lại thành {LEGACY_EXTENSIONS[suffix]} (Save As) trước khi tải lên.",
        )
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Định dạng {suffix or '(không có đuôi)'} không được hỗ trợ. "
                   f"Các định dạng được nhận: {', '.join(sorted(SUPPORTED_EXTENSIONS))}.",
        )
    return suffix


def _refuse_while_processing(db: Session, course_id: uuid.UUID, *, other_than: uuid.UUID | None = None) -> None:
    query = db.query(Document.id).filter(
        Document.course_id == course_id, Document.status.in_(_PIPELINE_ACTIVE_STATUSES),
    )
    if other_than is not None:
        query = query.filter(Document.id != other_than)
    if query.first() is not None:
        raise HTTPException(
            status_code=409,
            detail="Môn học này đang có tài liệu khác được xử lý, vui lòng chờ xong rồi tải tiếp.",
        )


def _owned_document(
    db: Session, document_id: uuid.UUID, user: User, *, lock: bool = False, lock_course: bool = False,
) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or not is_course_author(db, doc.course, user):
        raise HTTPException(status_code=404, detail="Document not found")
    if lock_course and not db.scalar(select(func.lock_upload_course(doc.course_id))):
        raise HTTPException(status_code=404, detail="Document not found")
    if lock or lock_course:
        doc = db.get(Document, document_id, populate_existing=True, with_for_update=True)
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found")
    return doc


class UploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    allow_external_transcription: bool = Field(default=False, strict=True)


@router.post("/uploads")
@limiter.limit("20/minute", key_func=user_or_address)
def request_upload(
    request: Request, course_id: uuid.UUID, body: UploadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Step 1 of 3: create the document and say where its file goes.

    The checks that need no file run here, so a wrong format or a size over the limit costs no
    transfer. The page count and the duration need the file: the worker checks them before
    reading (app/ingestion/document_pipeline.py)."""
    require_authored_course(db, db.get(Course, course_id), current_user)
    _refuse_while_processing(db, course_id)
    suffix = _checked_suffix(body.filename)
    size_limit, size_error = _size_limit(suffix)
    if body.size > size_limit:
        raise HTTPException(status_code=413, detail=size_error)

    is_media = suffix in AUDIO_VIDEO_EXTENSIONS
    if is_media and not body.allow_external_transcription:
        raise HTTPException(status_code=422, detail=TRANSCRIPTION_CONSENT_REQUIRED)

    doc = Document(
        course_id=course_id, filename=body.filename, status=DocumentStatus.awaiting_upload,
        allow_external_transcription=is_media and body.allow_external_transcription,
    )
    db.add(doc)
    db.commit()

    store = upload_store()
    if isinstance(store, S3UploadStore):
        target = {"method": "POST", **store.presigned_post(upload_key(doc.id, body.filename), body.size)}
    else:
        target = {"method": "PUT", "url": f"/documents/{doc.id}/content", "fields": {}}
    return {"document_id": doc.id, "upload": target}


@router.put("/{document_id}/content")
async def put_document_content(
    document_id: uuid.UUID, request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Step 2 without S3: the file itself, as the raw request body.

    Where S3 is the store the browser posts to S3 instead, so this answers 404 there. No
    transaction is open while the body streams in, so a slow upload holds no database
    connection."""
    store = upload_store()
    if not isinstance(store, LocalUploadStore):
        raise HTTPException(status_code=404, detail="Not found")

    def owned_awaiting(*, lock: bool = False) -> str:
        doc = _owned_document(db, document_id, current_user, lock=lock)
        if doc.status != DocumentStatus.awaiting_upload:
            raise HTTPException(status_code=409, detail="Tài liệu này đã được tải lên.")
        return doc.filename

    def filename_before_stream() -> str:
        filename = owned_awaiting()
        db.commit()
        return filename

    def save(path: Path) -> None:
        filename = owned_awaiting(lock=True)
        store.save(path, upload_key(document_id, filename))
        db.commit()

    filename = await run_in_threadpool(filename_before_stream)
    suffix = Path(filename).suffix.lower()
    size_limit, size_error = _size_limit(suffix)
    size = await save_upload_body(request, suffix, size_limit, size_error, save)
    return {"id": document_id, "size": size}


@router.post("/{document_id}/complete")
def complete_upload(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Step 3 of 3: the file is in the store; check its size and queue the pipeline.

    The course lock serializes completions, including those by different instructors.
    The document lock also serializes completion with the final rename of a local PUT."""
    doc = _owned_document(db, document_id, current_user, lock_course=True)
    if doc.status != DocumentStatus.awaiting_upload:
        existing = db.scalar(
            select(Job.id).where(Job.document_id == doc.id, Job.job_type == JobType.document_pipeline)
            .order_by(Job.created_at.desc()).limit(1)
        )
        if existing is None:
            raise HTTPException(status_code=409, detail="Tài liệu này đã được tải lên.")
        return {"id": doc.id, "status": doc.status, "job_id": existing}

    store, original_key = upload_store(), upload_key(doc.id, doc.filename)
    storage_key, size = completed_upload(store, original_key)
    if size is None:
        raise HTTPException(status_code=409, detail="Chưa nhận được tệp, hãy tải lên trước.")
    suffix = Path(doc.filename).suffix.lower()
    size_limit, size_error = _size_limit(suffix)
    try:
        if suffix in AUDIO_VIDEO_EXTENSIONS and not doc.allow_external_transcription:
            raise HTTPException(status_code=422, detail=TRANSCRIPTION_CONSENT_REQUIRED)
        if size > size_limit:
            raise HTTPException(status_code=413, detail=size_error)
        _refuse_while_processing(db, doc.course_id, other_than=doc.id)
    except HTTPException:
        schedule_upload_deletion(db, "uploads", original_key, None, awaiting=True, created_at=doc.created_at)
        db.delete(doc)
        db.commit()
        raise

    if storage_key != original_key:
        doc.storage_key = storage_key
        schedule_file_deletions(db, "uploads", [original_key], not_before=doc.created_at + ABANDONED_UPLOAD_AGE)
    doc.status = DocumentStatus.uploaded
    job = enqueue_job(
        db, job_type=JobType.document_pipeline, step="extract",
        document_id=doc.id, payload={"storage_key": storage_key},
    )
    db.commit()
    return {"id": doc.id, "status": doc.status, "job_id": job.id}


@router.get("/jobs/{job_id}")
def get_document_job_status(
    job_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    job = db.get(Job, job_id)
    if job is None or job.document_id is None:
        raise HTTPException(status_code=404, detail="Job not found")
    doc = db.get(Document, job.document_id)
    if doc is None or not is_course_author(db, doc.course, current_user):
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "id": job.id, "step": job.step, "status": job.status,
        "attempts": job.attempts, "last_error": status_error(job),
        "document_status": doc.status,
    }


@router.get("")
def list_documents(
    course_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    require_authored_course(db, db.get(Course, course_id), current_user)

    module_count = select(func.count()).where(Module.document_id == Document.id).correlate(Document).scalar_subquery()
    docs = db.execute(
        select(Document.id, Document.filename, Document.status, Document.created_at,
               Document.extraction_warnings, Document.learner_access, module_count.label("module_count"))
        # A document whose file never arrived is not one yet; the hourly clean-up removes it.
        .where(Document.course_id == course_id, Document.status != DocumentStatus.awaiting_upload)
        .order_by(Document.created_at.desc())
    ).all()
    # The jobs table is the source of truth for "a module is being generated"
    # (the generate endpoint's 409 guard reads it too), so the UI can show it
    # after a refresh or from another tab.
    generating_ids = set(
        db.scalars(
            select(Job.document_id).where(
                Job.job_type == JobType.module_generation,
                Job.status.in_((JobStatus.queued, JobStatus.running)),
                Job.document_id.in_([d.id for d in docs]),
            )
        )
    )
    # Failed work stays on its document after a reload: a failed generation creates no module,
    # so without this its error would only ever be a banner that the next refresh loses.
    failures = open_failures(db, [d.id for d in docs])
    return [
        {
            "id": d.id,
            "filename": d.filename,
            "status": d.status,
            "created_at": d.created_at,
            "module_count": d.module_count,
            "generating": d.id in generating_ids,
            "failures": failures.get(d.id, []),
            "extraction_warnings": d.extraction_warnings,
            "learner_access": d.learner_access,
        }
        for d in docs
    ]


class DocumentAccess(BaseModel):
    learner_access: bool


@router.patch("/{document_id}")
def set_learner_access(
    document_id: uuid.UUID, payload: DocumentAccess, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Opens a document to the course's learners, so the course chat may answer them from it, or closes it."""
    doc = _owned_document(db, document_id, current_user)
    doc.learner_access = payload.learner_access
    db.commit()
    return {"id": doc.id, "learner_access": doc.learner_access}


@router.delete("/{document_id}")
def delete_document(
    document_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Delete the document and its children, and schedule removal of their files."""
    doc = _owned_document(db, document_id, current_user, lock=True)

    check_study_references(db, db.scalars(select(Module.id).where(Module.document_id == document_id)))
    refuse_while_working(db, [document_id])
    schedule_upload_deletion(db, "uploads", upload_key(doc.id, doc.filename), doc.storage_key,
                             awaiting=doc.status == DocumentStatus.awaiting_upload, created_at=doc.created_at)
    schedule_file_deletions(db, "media", media_keys_for_document(db, document_id))
    db.delete(doc)
    commit_deletion(db)

    return {"status": "deleted"}


@router.get("/{document_id}/chunks")
def list_document_chunks(
    document_id: uuid.UUID,
    q: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The document's passages, for a lecturer citing one in a flashcard or a video scene they wrote."""
    require_author(current_user)
    return document_passages(db, _owned_document(db, document_id, current_user), q, offset, limit)


@router.get("/{document_id}/status")
def get_document_status(
    document_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    doc = db.get(Document, document_id)
    if doc is None or not is_course_author(db, doc.course, current_user):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"id": doc.id, "status": doc.status}
