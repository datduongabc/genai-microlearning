"""What the extraction step does before anything stores a document's text: secrets and contact details are
replaced, a second copy of a file already in the course is refused, and a new file under an old name is noted."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth.security import create_access_token
from app.db import SessionLocal
from app.ingestion import document_pipeline, document_readers
from app.jobs.queue import enqueue_job, execute_job_step, handle_job_error
from app.llm import gateway
from app.main import app
from app.models import Chunk, Course, Document, DocumentStatus, Job, JobType, User
from tests.job_helpers import claimed
from tests.upload_helpers import upload_document

PAGE = """<html><body><h1>Lab 3 lecturer@example.com</h1>
<p>Liên hệ trợ giảng: tro.giang@hcmut.edu.vn hoặc 0912 345 678.</p>
<p>Khoá thử: OPENROUTER_API_KEY=sk-or-v1-0123456789abcdef0123456789abcdef</p>
<p>Cận trên có dấu là +2147483647.</p>
<pre>token = next_token()</pre>
<p>Tiến trình chờ CPU nằm trong hàng đợi sẵn sàng.</p></body></html>"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.upload_storage_dir", str(tmp_path))
    with SessionLocal() as db:
        user = User(email=f"redact-{uuid.uuid4().hex}@example.com", name="R", hashed_password="x")
        db.add(user)
        db.flush()
        course = Course(name="Redaction", owner_id=user.id)
        db.add(course)
        db.commit()
        ids = {"owner": user.id, "course": course.id, "dir": tmp_path}
    yield ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == ids["course"]).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids["owner"]).delete(synchronize_session=False)
        db.commit()


def _extract(world, filename, content):
    key = f"{uuid.uuid4().hex}.html"
    (world["dir"] / key).write_text(content, encoding="utf-8")
    with SessionLocal() as db:
        doc = Document(course_id=world["course"], filename=filename, status=DocumentStatus.uploaded)
        db.add(doc)
        db.flush()
        job = enqueue_job(db, job_type=JobType.document_pipeline, step="extract", document_id=doc.id,
                          payload={"storage_key": key})
        db.commit()
        doc_id, job_id = doc.id, job.id
    with SessionLocal() as db:
        try:
            execute_job_step(claimed(db, job_id))
        except ValueError as error:
            handle_job_error(job_id, error)
    return doc_id


def _listed(world):
    response = TestClient(app).get("/documents", params={"course_id": world["course"]},
                                   headers={"Authorization": f"Bearer {create_access_token(world['owner'])}"})
    return {d["id"]: d for d in response.json()}


def test_secrets_and_contacts_never_reach_the_stored_text_or_the_next_step(world):
    doc_id = _extract(world, "Contact lecturer@example.com.html", PAGE)
    with SessionLocal() as db:
        doc = db.get(Document, doc_id)
        job_id = db.query(Job.id).filter_by(document_id=doc_id).scalar()
        next_step = db.execute(
            text("select payload::text from jobs where document_id = :d"), {"d": doc_id}).scalar_one()
        stored = doc.raw_text + next_step
        for example in ("+2147483647", "token = next_token()"):
            assert example in doc.raw_text
            assert example in next_step
        execute_job_step(claimed(db, job_id))
        execute_job_step(claimed(db, job_id))
        chunks = db.query(Chunk).filter_by(document_id=doc_id).all()
        assert chunks
        stored += "".join(chunk.content + chunk.source_ref for chunk in chunks)
    for secret in ("lecturer@example.com", "tro.giang@hcmut.edu.vn", "0912 345 678", "sk-or-v1-0123456789abcdef"):
        assert secret not in stored
    assert "hàng đợi sẵn sàng" in stored
    assert _listed(world)[str(doc_id)]["extraction_warnings"] == [{"code": "redacted", "page": 0, "count": 4}]


def test_a_second_copy_of_a_file_is_refused_and_a_new_file_under_an_old_name_is_noted(world):
    first = _extract(world, "lab3.html", PAGE)
    copy = _extract(world, "lab3 (1).html", PAGE)
    newer = _extract(world, "lab3.html", PAGE.replace("Lab 3", "Lab 3, bản sửa"))
    listed = _listed(world)
    assert listed[str(copy)]["status"] == "failed"
    assert listed[str(copy)]["failures"][0]["error"] == (
        'Tệp này giống hệt tài liệu "lab3.html" đã có trong môn học. Hãy xoá một trong hai bản.')
    assert listed[str(first)]["status"] == "processing"
    assert {"code": "same_name", "page": 0} in listed[str(newer)]["extraction_warnings"]



def test_parallel_extracts_only_read_the_shared_file_once(world, monkeypatch):
    first_reader = Event()
    release = Event()
    calls = []
    read_document = document_pipeline.read_document

    def read(path, **kwargs):
        calls.append(kwargs["source_id"])
        if kwargs["source_id"] == "first.html":
            first_reader.set()
            assert release.wait(10)
        return read_document(path, **kwargs)

    monkeypatch.setattr(document_pipeline, "read_document", read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(_extract, world, "first.html", PAGE)
        try:
            assert first_reader.wait(10)
            copy_id = _extract(world, "copy.html", PAGE)
        finally:
            release.set()
        first_id = first.result()

    assert calls == ["first.html"]
    listed = _listed(world)
    assert listed[str(first_id)]["status"] == "processing"
    assert listed[str(copy_id)]["status"] == "failed"



@pytest.mark.parametrize("case", ["legacy_no_consent", "silent_window", "malformed_window"])
def test_uploaded_recording_requires_consent_and_reports_missing_windows(world, monkeypatch, case):
    requests = []
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(world['owner'])}"}
    monkeypatch.setattr(document_readers, "_duration_seconds", lambda path: 1200)

    def prepare(path, tmp, *, index, **kwargs):
        piece = world["dir"] / f"window-{index}.mp3"
        piece.write_bytes(b"lecture speech" if index == 0 else b"second window")
        return str(piece)

    def transcribe(**kwargs):
        content = kwargs["file"].read()
        requests.append(content)
        if content == b"lecture speech":
            return SimpleNamespace(text="Introduction", segments=[{"start": 5, "end": 6, "text": "Introduction"}])
        return SimpleNamespace(text="discarded speech" if case == "malformed_window" else "", segments=[])

    monkeypatch.setattr(document_readers, "_transcode_to_mp3", prepare)
    monkeypatch.setattr(gateway.litellm, "transcription", transcribe)
    response = upload_document(
        client, world["course"], "lecture.mp4", b"video", headers, allow_external_transcription=True,
    )
    assert response.status_code == 200
    doc_id, job_id = (uuid.UUID(response.json()[key]) for key in ("id", "job_id"))
    with SessionLocal() as db:
        doc = db.get(Document, doc_id)
        assert doc.allow_external_transcription
        if case == "legacy_no_consent":
            doc.allow_external_transcription = False
        try:
            execute_job_step(claimed(db, job_id))
        except ValueError as error:
            handle_job_error(job_id, error)

    row = _listed(world)[str(doc_id)]
    if case == "legacy_no_consent":
        assert requests == []
        assert row["status"] == "failed"
        assert "đồng ý gửi âm thanh gốc" in row["failures"][0]["error"]
    elif case == "malformed_window":
        assert b"second window" in requests
        assert row["status"] == "failed"
        assert "09:58-20:00" in row["failures"][0]["error"]
    else:
        assert sorted(requests) == [b"lecture speech", b"second window"]
        assert row["status"] == "processing"
        assert row["extraction_warnings"] == [
            {"code": "audio_no_speech", "page": 0, "start_ms": 598000, "end_ms": 1200000},
        ]



def test_a_failed_extraction_releases_the_hash_for_a_replacement(world, monkeypatch):
    read_document = document_pipeline.read_document

    def read(path, **kwargs):
        if kwargs["source_id"] == "failed.html":
            raise ValueError("temporary fixture failure")
        return read_document(path, **kwargs)

    monkeypatch.setattr(document_pipeline, "read_document", read)
    failed = _extract(world, "failed.html", PAGE)
    replacement = _extract(world, "replacement.html", PAGE)

    listed = _listed(world)
    assert listed[str(failed)]["status"] == "failed"
    assert listed[str(replacement)]["status"] == "processing"
