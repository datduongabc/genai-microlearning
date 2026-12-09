"""A study's reference files: the admin uploads them and picks one per packet; a rater downloads
the one of the packet they are rating.

The upload goes the way a course document does (app/api/documents.py): request, send the file
(straight to S3 by a presigned POST, or to PUT .../content without S3), complete. A download is a
short-lived S3 link, or without S3 the API sends the file itself.
"""
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.api.documents import _checked_suffix, _size_limit
from app.api.stored_files import download_link, send_stored
from app.api.upload_body import save_upload_body
from app.db import get_db
from app.jobs.file_deletions import (
    ABANDONED_UPLOAD_AGE,
    schedule_file_deletions,
    schedule_upload_deletion,
)
from app.models import Study, StudyFile, StudyItem, User
from app.storage import LocalUploadStore, S3UploadStore, completed_upload, study_file_key, study_file_store

router = APIRouter(prefix="/studies", tags=["studies"])
Filename = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class FileRequest(BaseModel):
    filename: Filename
    size: int = Field(gt=0)


class Reference(BaseModel):
    file_id: uuid.UUID | None


def _file_out(file: StudyFile) -> dict:
    return {"id": file.id, "filename": file.filename, "size": file.size, "created_at": file.created_at}


def _study(db: Session, study_id: uuid.UUID) -> Study:
    study = db.get(Study, study_id)
    if study is None:
        raise HTTPException(status_code=404, detail="Study not found")
    return study


def _file(
    db: Session, study_id: uuid.UUID, file_id: uuid.UUID, *, status: str | None = "ready", lock: bool = False,
) -> StudyFile:
    file = db.get(StudyFile, file_id, populate_existing=lock, with_for_update=lock)
    if file is None or file.study_id != study_id or (status is not None and file.status != status):
        raise HTTPException(status_code=404, detail="File not found")
    return file


def _download(key: str, filename: str, api_path: str) -> dict:
    return download_link(study_file_store(), key, filename, api_path)


def _send(key: str, filename: str) -> FileResponse:
    return send_stored(study_file_store(), key, filename)


@router.get("/{study_id}/files", dependencies=[Depends(require_admin)])
def list_files(study_id: uuid.UUID, db: Session = Depends(get_db)):
    _study(db, study_id)
    files = db.scalars(select(StudyFile).where(StudyFile.study_id == study_id, StudyFile.status == "ready")
                       .order_by(StudyFile.created_at, StudyFile.id))
    return [_file_out(file) for file in files]


@router.post("/{study_id}/files", status_code=201, dependencies=[Depends(require_admin)])
def request_file(study_id: uuid.UUID, body: FileRequest, db: Session = Depends(get_db)):
    """Step 1 of 3: the same formats and limits as a course document, checked before any transfer."""
    _study(db, study_id)
    suffix = _checked_suffix(body.filename)
    size_limit, size_error = _size_limit(suffix)
    if body.size > size_limit:
        raise HTTPException(status_code=413, detail=size_error)
    file = StudyFile(study_id=study_id, filename=body.filename, size=body.size)
    db.add(file)
    db.commit()
    store = study_file_store()
    if isinstance(store, S3UploadStore):
        target = {"method": "POST", **store.presigned_post(study_file_key(file.id, file.filename), body.size)}
    else:
        target = {"method": "PUT", "url": f"/studies/{study_id}/files/{file.id}/content", "fields": {}}
    return {"file_id": file.id, "upload": target}


@router.put("/{study_id}/files/{file_id}/content")
async def put_file_content(study_id: uuid.UUID, file_id: uuid.UUID, request: Request,
                           db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """Step 2 without S3: the file as the raw body, written block by block and stopped at the limit."""
    store = study_file_store()
    if not isinstance(store, LocalUploadStore):
        raise HTTPException(status_code=404, detail="Not found")

    def awaiting() -> str:
        filename = _file(db, study_id, file_id, status="awaiting_upload").filename
        db.commit()
        return filename

    def save(path: Path) -> None:
        file = _file(db, study_id, file_id, status="awaiting_upload", lock=True)
        store.save(path, study_file_key(file.id, file.filename))
        db.commit()

    filename = await run_in_threadpool(awaiting)
    suffix = Path(filename).suffix.lower()
    size_limit, size_error = _size_limit(suffix)
    size = await save_upload_body(request, suffix, size_limit, size_error, save)
    return {"id": file_id, "size": size}


@router.post("/{study_id}/files/{file_id}/complete", dependencies=[Depends(require_admin)])
def complete_file(study_id: uuid.UUID, file_id: uuid.UUID, db: Session = Depends(get_db)):
    """Step 3 of 3: the file is in the store; record its real size and offer it."""
    file = _file(db, study_id, file_id, status="awaiting_upload", lock=True)
    original_key = study_file_key(file.id, file.filename)
    key, size = completed_upload(study_file_store(), original_key)
    if size is None:
        raise HTTPException(status_code=409, detail="Chưa nhận được tệp, hãy tải lên trước.")
    size_limit, size_error = _size_limit(Path(file.filename).suffix.lower())
    if size > size_limit:
        schedule_upload_deletion(db, "study_files", original_key, None, awaiting=True, created_at=file.created_at)
        db.delete(file)
        db.commit()
        raise HTTPException(status_code=413, detail=size_error)
    if key != original_key:
        file.storage_key = key
        schedule_file_deletions(db, "study_files", [original_key], not_before=file.created_at + ABANDONED_UPLOAD_AGE)
    file.size, file.status = size, "ready"
    db.commit()
    return _file_out(file)


@router.delete("/{study_id}/files/{file_id}", dependencies=[Depends(require_admin)])
def delete_file(study_id: uuid.UUID, file_id: uuid.UUID, db: Session = Depends(get_db)):
    """The packets that used it lose their reference (ON DELETE SET NULL)."""
    file = _file(db, study_id, file_id, status=None, lock=True)
    schedule_upload_deletion(db, "study_files", study_file_key(file.id, file.filename), file.storage_key,
                             awaiting=file.status == "awaiting_upload", created_at=file.created_at)
    db.delete(file)
    db.commit()
    return {"status": "deleted"}


@router.get("/{study_id}/files/{file_id}/download", dependencies=[Depends(require_admin)])
def admin_download(study_id: uuid.UUID, file_id: uuid.UUID, db: Session = Depends(get_db)):
    file = _file(db, study_id, file_id)
    return _download(file.storage_key or study_file_key(file.id, file.filename), file.filename,
                     f"/studies/{study_id}/files/{file_id}/content")


@router.get("/{study_id}/files/{file_id}/content", dependencies=[Depends(require_admin)])
def admin_content(study_id: uuid.UUID, file_id: uuid.UUID, db: Session = Depends(get_db)):
    file = _file(db, study_id, file_id)
    return _send(file.storage_key or study_file_key(file.id, file.filename), file.filename)


@router.put("/{study_id}/items/{item_id}/reference", dependencies=[Depends(require_admin)])
def set_reference(study_id: uuid.UUID, item_id: uuid.UUID, body: Reference, db: Session = Depends(get_db)):
    """Sets the packet's file, and its pair partner's: a RAG and a no-RAG packet judged against
    different material would no longer be a matched pair, and a file only one of them had would
    tell the rater which is which."""
    item = db.get(StudyItem, item_id)
    if item is None or item.study_id != study_id:
        raise HTTPException(status_code=404, detail="Study item not found")
    if body.file_id is not None:
        _file(db, study_id, body.file_id)
    members = StudyItem.id == item.id if item.pair_id is None else StudyItem.pair_id == item.pair_id
    db.execute(update(StudyItem).where(StudyItem.study_id == study_id, members)
               .values(reference_file_id=body.file_id))
    db.commit()
    return [{"id": row.id, "reference_file_id": row.reference_file_id} for row in db.scalars(
        select(StudyItem).where(StudyItem.study_id == study_id).order_by(StudyItem.anon_code))]


def _rater_file(db: Session, study_id: uuid.UUID, item_id: uuid.UUID) -> dict:
    """Through the blind views, so only an invited rater finds it, as for the packet itself."""
    row = db.execute(text("""
        SELECT f.id, f.filename, f.storage_key FROM blind_study_items i JOIN blind_study_files f ON f.id = i.reference_file_id
        WHERE i.study_id = :sid AND i.id = :iid
    """), {"sid": study_id, "iid": item_id}).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Reference file not found")
    return dict(row)


@router.get("/mine/{study_id}/items/{item_id}/reference")
def rater_download(study_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db),
                   _: User = Depends(get_current_user)):
    file = _rater_file(db, study_id, item_id)
    return _download(file["storage_key"] or study_file_key(file["id"], file["filename"]), file["filename"],
                     f"/studies/mine/{study_id}/items/{item_id}/reference/content")


@router.get("/mine/{study_id}/items/{item_id}/reference/content")
def rater_content(study_id: uuid.UUID, item_id: uuid.UUID, db: Session = Depends(get_db),
                  _: User = Depends(get_current_user)):
    file = _rater_file(db, study_id, item_id)
    return _send(file["storage_key"] or study_file_key(file["id"], file["filename"]), file["filename"])
