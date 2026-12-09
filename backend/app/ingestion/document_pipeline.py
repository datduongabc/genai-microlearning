"""Xử lý tài liệu như 3 job step tuần tự (extract -> chunk -> embed) thay vì
1 HTTP request đồng bộ (upload_document() cũ, documents.py) -- cần thiết để
audio/video (transcribe qua Whisper) không giữ request
HTTP treo cả phiên, và để retry tự động khi gặp lỗi tạm thời (RateLimitError)
thay vì người dùng phải tải lại file."""

import hashlib
import json
from dataclasses import asdict

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db import WorkerSessionLocal
from app.ingestion.chunker import Chunk as ChunkerChunk
from app.ingestion.chunker import chunk_units, document_title
from app.ingestion.document_readers import DocumentUnit, InputLimitError, preflight_limits, read_document
from app.ingestion.embeddings import embed_texts
from app.ingestion.redaction import redact
from app.jobs.queue import hold
from app.models import Chunk as ChunkModel
from app.models import Document, DocumentStatus, Job, JobStatus
from app.models.models import DOCUMENT_HASH_INDEX
from app.retrieval.search import invalidate_sparse_cache
from app.storage import uploaded_file


def run_document_pipeline_step(job) -> None:
    if job.step == "extract":
        _run_extract(job)
    elif job.step == "chunk":
        _run_chunk(job)
    elif job.step == "embed":
        _run_embed(job)
    else:
        raise ValueError(f"Unknown document_pipeline step: {job.step}")


def _run_extract(job) -> None:
    db = WorkerSessionLocal()
    try:
        current_job = db.get(Job, job.id)
        doc = db.get(Document, current_job.document_id)
        if doc is None:
            raise ValueError(f"Document {current_job.document_id} not found")
        upload = uploaded_file(current_job.payload)
        if upload is None:
            raise ValueError(f"extract: no uploaded file in payload for document {doc.id}")
        store, storage_key = upload
        course_id, filename = str(doc.course_id), doc.filename
        allow_external_transcription = doc.allow_external_transcription
        db.rollback()

        with store.local_copy(storage_key) as path:
            _reserve_hash(db, job, doc, _sha256(path))
            try:
                # The upload request only saw the declared size: pages and duration need the file.
                preflight_limits(path)
            except InputLimitError:
                # Terminal, and retrying cannot fix the input: the file has no further use.
                store.delete(storage_key)
                raise
            units = read_document(
                path, course_id=course_id, source_id=redact(filename)[0],
                allow_external_transcription=allow_external_transcription,
            )
        redacted = 0
        for unit in units:
            unit.text, count = redact(unit.text)
            unit.locator = _redact_locator(unit.locator)
            redacted += count
        current_job = hold(db, job)
        doc.raw_text = "\n\n".join(u.text for u in units if u.text)
        # Persist before rejecting an unreadable document, and keep them after job cleanup.
        doc.extraction_warnings = [w for u in units for w in u.warnings] + _document_notes(db, doc, redacted)
        if not doc.raw_text.strip():
            db.commit()
            raise ValueError("Không đọc được nội dung tài liệu; hãy tải lại bản có lớp chữ.")

        next_payload = {**current_job.payload, "units": [asdict(u) for u in units]}
        current_job.step = "chunk"
        current_job.status = JobStatus.queued
        # Due from now: the time the last step took is not time spent waiting for a worker, which
        # is what the job-waiting alarm measures. Jobs are claimed by created_at, so order holds.
        current_job.run_after = func.now()
        current_job.payload = next_payload
        current_job.attempts = 0
        db.commit()
    finally:
        db.close()


def _reserve_hash(db, job: Job, doc: Document, digest: str) -> None:
    hold(db, job)
    copy_query = select(Document.filename).where(
        Document.course_id == doc.course_id, Document.content_sha256 == digest, Document.id != doc.id,
        Document.status != DocumentStatus.failed,
    ).order_by(Document.created_at, Document.id).limit(1)
    copy_of = db.scalar(copy_query)
    if copy_of is None:
        doc.content_sha256 = digest
        doc.status = DocumentStatus.processing
        try:
            # Keep the reservation through retries, and release the transaction before the reader calls providers.
            db.commit()
            return
        except IntegrityError as error:
            if error.orig.diag.constraint_name != DOCUMENT_HASH_INDEX:
                raise
            db.rollback()
            copy_of = db.scalar(copy_query)
    copy_label = f'tài liệu "{copy_of}"' if copy_of is not None else "một tài liệu"
    raise ValueError(f"Tệp này giống hệt {copy_label} đã có trong môn học. Hãy xoá một trong hai bản.")


def _redact_locator(locator: dict) -> dict:
    cleaned = {key: redact(value)[0] if isinstance(value, str) else value for key, value in locator.items()}
    if "spans" in cleaned:
        cleaned["spans"] = [_redact_locator(span) for span in cleaned["spans"]]
    return cleaned


def _sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _document_notes(db, doc: Document, redacted: int) -> list[dict]:
    """Notes about the whole document, beside the per-page warnings: `page` 0 is none."""
    notes = [{"code": "redacted", "page": 0, "count": redacted}] if redacted else []
    # Most often a new version of a handout: the old one would keep answering until it is deleted.
    if db.scalar(select(Document.id).where(Document.course_id == doc.course_id, Document.filename == doc.filename,
                                           Document.id != doc.id,
                                           Document.status != DocumentStatus.awaiting_upload).limit(1)) is not None:
        notes.append({"code": "same_name", "page": 0})
    return notes


def _run_chunk(job) -> None:
    db = WorkerSessionLocal()
    try:
        current_job = db.get(Job, job.id)
        raw_units = current_job.payload.get("units", [])
        if not raw_units:
            raise ValueError(f"chunk: no units in payload for document {current_job.document_id}")
        units = [DocumentUnit(**u) for u in raw_units]
        doc = db.get(Document, current_job.document_id)
        for unit in units:
            unit.locator = _redact_locator(unit.locator)
        chunks = chunk_units(units, title=document_title(redact(doc.filename)[0]) if doc is not None else None)

        current_job = hold(db, job)
        next_payload = {**current_job.payload, "chunks": [asdict(c) for c in chunks]}
        del next_payload["units"]
        current_job.step = "embed"
        current_job.status = JobStatus.queued
        current_job.run_after = func.now()
        current_job.payload = next_payload
        current_job.attempts = 0
        db.commit()
    finally:
        db.close()


def _run_embed(job) -> None:
    db = WorkerSessionLocal()
    try:
        current_job = db.get(Job, job.id)
        raw_chunks = current_job.payload.get("chunks", [])
        if not raw_chunks:
            raise ValueError(f"embed: no chunks in payload for document {current_job.document_id}")
        chunks = [ChunkerChunk(**c) for c in raw_chunks]

        doc = db.get(Document, current_job.document_id)
        if doc is None:
            raise ValueError(f"Document {current_job.document_id} not found")

        # The provider may make this wait for minutes (its limit is per minute): end the transaction
        # the reads above opened instead of holding it, and a connection with it, all that time.
        db.rollback()
        # Jobs queued before locator redaction can still carry a heading in their saved chunk.
        for chunk in chunks:
            chunk.content = redact(chunk.content)[0]
            chunk.locator = _redact_locator(chunk.locator)
        embeddings = embed_texts([c.content for c in chunks])
        for i, (c, embedding) in enumerate(zip(chunks, embeddings, strict=True)):
            db.add(ChunkModel(
                document_id=doc.id,
                course_id=doc.course_id,
                chunk_index=i,
                content=c.content,
                source_ref=json.dumps(c.locator, ensure_ascii=False),
                embedding=embedding,
            ))

        course_id = doc.course_id

        current_job = hold(db, job)
        doc.status = DocumentStatus.embedded
        current_job.status = JobStatus.done
        # The chunk text now lives in the chunks table; keeping it in the job
        # too would store every document a second time.
        current_job.payload = {}
        db.commit()
    finally:
        db.close()

    invalidate_sparse_cache(course_id)
    # The original stays until the document is deleted: a study uses it as the file its raters
    # check the content against (app/study/references.py), so nobody uploads it twice.
