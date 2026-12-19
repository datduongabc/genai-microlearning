"""The upload in three steps: ask where to send the file, send it, report it sent.

Between the first and the last step a document exists without its file. These tests pin what that
document may and may not do: it is invisible in the course, it cannot be completed twice or by
someone else, a race with another upload is settled at completion, and one never completed is
removed by the worker's hourly clean-up together with whatever part of its file arrived."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from app.auth.security import create_access_token
from app.config import settings
from app.db import RequestSessionLocal, SessionLocal
from app.jobs.file_deletions import drain_file_deletions
from app.jobs.maintenance import purge_old_records
from app.main import app
from app.models import Course, Document, DocumentStatus, FlashcardSet, Job, User
from app.storage import upload_key, upload_store
from tests.upload_helpers import upload_document

client = TestClient(app)
BODY = b"<p>Khai niem A la mot y quan trong.</p>"


@pytest.fixture(autouse=True)
def isolated_upload_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "upload_storage_dir", str(tmp_path))


@pytest.fixture
def world():
    db = SessionLocal()
    try:
        users = [User(email=f"steps-{uuid.uuid4().hex[:8]}@example.com", name="T", hashed_password="x",
                      is_admin=False) for _ in range(2)]
        db.add_all(users)
        db.flush()
        course = Course(name="Upload steps", owner_id=users[0].id)
        db.add(course)
        db.commit()
        ids = {"owner": users[0].id, "stranger": users[1].id, "course": course.id}
    finally:
        db.close()
    yield {
        **ids,
        "owner_headers": {"Authorization": f"Bearer {create_access_token(ids['owner'])}"},
        "stranger_headers": {"Authorization": f"Bearer {create_access_token(ids['stranger'])}"},
    }
    db = SessionLocal()
    try:
        db.query(Course).filter(Course.id == ids["course"]).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_([ids["owner"], ids["stranger"]])).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _start(world, filename="a.html", size=len(BODY)):
    response = client.post(
        "/documents/uploads", params={"course_id": world["course"]},
        json={"filename": filename, "size": size}, headers=world["owner_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _listed(world):
    return client.get("/documents", params={"course_id": world["course"]}, headers=world["owner_headers"]).json()


def test_a_document_waiting_for_its_file_is_not_listed_until_completed(world):
    started = _start(world)
    assert started["upload"] == {"method": "PUT", "url": f"/documents/{started['document_id']}/content", "fields": {}}
    assert _listed(world) == []

    assert client.put(started["upload"]["url"], content=BODY, headers=world["owner_headers"]).status_code == 200
    assert _listed(world) == [], "sent but not reported sent: still not a document of the course"

    done = client.post(f"/documents/{started['document_id']}/complete", headers=world["owner_headers"])
    assert done.status_code == 200, done.text
    assert [d["id"] for d in _listed(world)] == [started["document_id"]]
    assert client.put(started["upload"]["url"], content=BODY, headers=world["owner_headers"]).status_code == 409


def test_another_user_can_neither_send_nor_complete_the_file(world):
    started = _start(world)

    put = client.put(started["upload"]["url"], content=BODY, headers=world["stranger_headers"])
    complete = client.post(f"/documents/{started['document_id']}/complete", headers=world["stranger_headers"])

    assert put.status_code == 404
    assert complete.status_code == 404
    assert upload_store().size(upload_key(started["document_id"], "a.html")) is None


def test_two_uploads_started_together_cannot_both_be_processed(world):
    # Both pass the first check, since nothing is being processed yet; completion decides.
    first, second = _start(world, "a.html"), _start(world, "b.html")
    for started in (first, second):
        client.put(started["upload"]["url"], content=BODY, headers=world["owner_headers"])

    assert client.post(f"/documents/{first['document_id']}/complete", headers=world["owner_headers"]).status_code == 200
    refused = client.post(f"/documents/{second['document_id']}/complete", headers=world["owner_headers"])

    assert refused.status_code == 409
    with SessionLocal() as db:
        assert db.get(Document, second["document_id"]) is None, "the refused one is gone, to be uploaded again"
        assert db.query(Job).filter(Job.document_id == second["document_id"]).count() == 0
    drain_file_deletions()
    assert upload_store().size(upload_key(second["document_id"], "b.html")) is None


def test_an_upload_never_completed_is_removed_after_an_hour_with_its_file(world):
    stale, fresh = _start(world, "old.html"), _start(world, "new.html")
    for started in (stale, fresh):
        client.put(started["upload"]["url"], content=BODY, headers=world["owner_headers"])
    with SessionLocal() as db:
        db.get(Document, stale["document_id"]).created_at = datetime.now(UTC) - timedelta(hours=1, minutes=1)
        db.commit()

    removed = purge_old_records()

    assert removed["abandoned_uploads"] >= 1
    with SessionLocal() as db:
        assert db.get(Document, stale["document_id"]) is None
        assert db.get(Document, fresh["document_id"]).status == DocumentStatus.awaiting_upload
    assert upload_store().size(upload_key(stale["document_id"], "old.html")) is None
    assert upload_store().size(upload_key(fresh["document_id"], "new.html")) == len(BODY)


def test_an_empty_file_is_refused(world):
    started = _start(world)

    response = client.put(started["upload"]["url"], content=b"", headers=world["owner_headers"])

    assert response.status_code == 422
    assert client.post(f"/documents/{started['document_id']}/complete",
                       headers=world["owner_headers"]).status_code == 409


@pytest.fixture
def upload_guard_world():
    """A teacher with two courses; everything created is removed afterwards
    (the ON DELETE CASCADE from courses also removes documents and jobs, so
    no queued job is left behind for the job-queue tests)."""
    db = SessionLocal()
    try:
        user = User(
            email=f"upload-{uuid.uuid4().hex[:8]}@example.com", name="T", hashed_password="x", is_admin=False
        )
        db.add(user)
        db.flush()
        course = Course(name="Upload guard A", owner_id=user.id)
        other = Course(name="Upload guard B", owner_id=user.id)
        db.add_all([course, other])
        db.commit()
        ids = {"user": user.id, "course": course.id, "other": other.id}
    finally:
        db.close()

    yield {**ids, "token": create_access_token(ids["user"])}

    db = SessionLocal()
    try:
        db.query(Course).filter(Course.id.in_([ids["course"], ids["other"]])).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids["user"]).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _add_document(course_id, status: DocumentStatus) -> None:
    db = SessionLocal()
    try:
        db.add(Document(course_id=course_id, filename=f"{status.value}.txt", status=status))
        db.commit()
    finally:
        db.close()


def _document_count(course_id) -> int:
    db = SessionLocal()
    try:
        return db.query(Document).filter(Document.course_id == course_id).count()
    finally:
        db.close()


def _upload(upload_guard_world, course_id):
    return upload_document(
        client, course_id, "notes.html", b"<p>hello world</p>",
        {"Authorization": f"Bearer {upload_guard_world['token']}"},
    )


@pytest.mark.parametrize("status", [DocumentStatus.uploaded, DocumentStatus.processing])
def test_upload_is_refused_while_a_document_of_the_course_is_still_being_processed(upload_guard_world, status):
    _add_document(upload_guard_world["course"], status)

    response = _upload(upload_guard_world, upload_guard_world["course"])

    assert response.status_code == 409
    assert _document_count(upload_guard_world["course"]) == 1  # nothing new was created


@pytest.mark.parametrize("status", [DocumentStatus.embedded, DocumentStatus.failed])
def test_upload_is_accepted_once_previous_documents_are_finished(upload_guard_world, status):
    _add_document(upload_guard_world["course"], status)

    response = _upload(upload_guard_world, upload_guard_world["course"])

    assert response.status_code == 200
    assert _document_count(upload_guard_world["course"]) == 2


def test_a_document_being_processed_in_another_course_does_not_block_uploads(upload_guard_world):
    _add_document(upload_guard_world["other"], DocumentStatus.processing)

    response = _upload(upload_guard_world, upload_guard_world["course"])

    assert response.status_code == 200


def test_a_slow_put_cannot_replace_a_completed_document(world):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started = _start(world)
    url = started["upload"]["url"]
    headers = world["owner_headers"]
    reading, finish = Event(), Event()

    def late_body():
        reading.set()
        assert finish.wait(5)
        yield b"Different upload"

    with ThreadPoolExecutor(max_workers=1) as pool:
        late = pool.submit(client.put, url, headers=headers, content=late_body())
        try:
            assert reading.wait(5)
            assert client.put(url, headers=headers, content=BODY).status_code == 200
            assert client.post(f"/documents/{started['document_id']}/complete", headers=headers).status_code == 200
        finally:
            finish.set()
        assert late.result(timeout=5).status_code == 409

    with upload_store().local_copy(upload_key(started["document_id"], "a.html")) as path:
        from pathlib import Path

        assert Path(path).read_bytes() == BODY


def test_two_callbacks_return_the_same_ingestion_job(world):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import event

    from app.db import request_engine
    from app.models import CourseMember

    with SessionLocal.begin() as db:
        db.add(CourseMember(course_id=world["course"], user_id=world["stranger"], role="teacher"))
    started = _start(world)
    headers = world["owner_headers"]
    assert client.put(started["upload"]["url"], headers=headers, content=BODY).status_code == 200
    url = f"/documents/{started['document_id']}/complete"
    barrier = Barrier(2, timeout=5)

    def arriving_at_course_lock(_conn, _cursor, statement, *_args):
        if "lock_upload_course(" in statement or ("FROM courses" in statement and "FOR UPDATE" in statement):
            barrier.wait()

    event.listen(request_engine, "before_cursor_execute", arriving_at_course_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            callbacks = (headers, world["stranger_headers"])
            responses = list(pool.map(lambda auth: client.post(url, headers=auth), callbacks))
    finally:
        event.remove(request_engine, "before_cursor_execute", arriving_at_course_lock)

    assert [r.status_code for r in responses] == [200, 200]
    job_ids = {r.json()["job_id"] for r in responses}
    assert len(job_ids) == 1
    with SessionLocal() as db:
        jobs = db.query(Job).filter(Job.document_id == started["document_id"]).all()
        assert len(jobs) == 1 and str(jobs[0].id) in job_ids


def test_completion_lock_allows_a_flashcard_insert_but_blocks_completion_and_deletion(world):
    document_id = _start(world)["document_id"]
    lock_course = text("SELECT lock_upload_course(:course)")
    params = {"course": world["course"]}

    with RequestSessionLocal(info={"rls_user_id": world["owner"]}) as completion, \
            RequestSessionLocal(info={"rls_user_id": world["owner"]}) as concurrent:
        assert completion.scalar(lock_course, params) is True
        concurrent.execute(text("SET LOCAL lock_timeout = '200ms'"))
        assert concurrent.get(Document, document_id, with_for_update=True) is not None
        concurrent.add(FlashcardSet(
            course_id=world["course"], document_id=document_id,
            output_language="vi", model_alias="gemini-flash",
        ))
        concurrent.flush()
        concurrent.commit()
        assert completion.get(Document, document_id, with_for_update=True) is not None

        concurrent.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(OperationalError) as blocked_completion:
            concurrent.scalar(lock_course, params)
        assert blocked_completion.value.orig.sqlstate == "55P03"
        concurrent.rollback()

        # Course deletion reserves the course row before inspecting its documents and jobs.
        with pytest.raises(OperationalError) as blocked_deletion:
            concurrent.scalar(select(Course.id).where(Course.id == world["course"]).with_for_update(nowait=True))
        assert blocked_deletion.value.orig.sqlstate == "55P03"
        concurrent.rollback()
        completion.commit()
        assert concurrent.scalar(lock_course, params) is True
