import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth.security import create_access_token
from app.db import SessionLocal
from app.jobs.file_deletions import drain_file_deletions
from app.main import app
from app.models import Chunk, Course, Document, Module, User
from app.models.media import Video
from app.storage import media_store

client = TestClient(app)
MEDIA_KEYS = ["v/final.mp4", "v/scene-1.png", "v/scene-2.png", "v/voice-1.mp3"]


def _make_authed_user() -> tuple[str, uuid.UUID]:
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        user = User(
            email=f"del-{suffix}@example.com", name="Test", hashed_password="x", is_admin=False, moodle_user_id=10_000 + uuid.uuid4().int % 10**9
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return create_access_token(user.id), user.id
    finally:
        db.close()


def _make_course(token: str) -> str:
    course = client.post(
        "/courses", json={"name": f"Course {uuid.uuid4().hex[:8]}"}, headers={"Authorization": f"Bearer {token}"}
    ).json()
    return course["id"]


def _make_document_with_children(course_id: str) -> tuple[str, str, str]:
    """Direct DB setup: a document with a chunk and a module under the given
    course, so deletion tests can assert the whole subtree actually goes
    away (not just the top-level row)."""
    db = SessionLocal()
    try:
        document = Document(course_id=uuid.UUID(course_id), filename="notes.pdf")
        db.add(document)
        db.flush()
        chunk = Chunk(document_id=document.id, course_id=uuid.UUID(course_id), chunk_index=0, content="hello")
        db.add(chunk)
        module = Module(document_id=document.id, course_id=uuid.UUID(course_id), title="M1")
        db.add(module)
        db.commit()
        return str(document.id), str(chunk.id), str(module.id)
    finally:
        db.close()


def _row_exists(model, row_id: str) -> bool:
    db = SessionLocal()
    try:
        return db.get(model, uuid.UUID(row_id)) is not None
    finally:
        db.close()


class TestUnlinkMoodle:
    def test_clears_the_link(self):
        token, _ = _make_authed_user()
        course_id = _make_course(token)
        headers = {"Authorization": f"Bearer {token}"}
        # Unique per run: moodle_course_id is unique table-wide and the test DB persists.
        moodle_id = 1_000 + uuid.uuid4().int % 1_000_000_000
        client.post(f"/courses/{course_id}/link-moodle", json={"moodle_course_id": moodle_id}, headers=headers)

        response = client.delete(f"/courses/{course_id}/link-moodle", headers=headers)
        assert response.status_code == 200
        assert response.json()["moodle_course_id"] is None

        courses = client.get("/courses", headers=headers).json()
        assert next(c for c in courses if c["id"] == course_id)["moodle_course_id"] is None

    def test_refuses_for_a_course_you_do_not_own(self):
        token_owner, _ = _make_authed_user()
        token_other, _ = _make_authed_user()
        course_id = _make_course(token_owner)

        response = client.delete(
            f"/courses/{course_id}/link-moodle", headers={"Authorization": f"Bearer {token_other}"}
        )
        assert response.status_code == 404


class TestDeleteCourse:
    def test_deletes_the_course_and_everything_under_it(self):
        token, _ = _make_authed_user()
        course_id = _make_course(token)
        document_id, chunk_id, module_id = _make_document_with_children(course_id)

        response = client.delete(f"/courses/{course_id}", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200

        assert not _row_exists(Course, course_id)
        assert not _row_exists(Document, document_id)
        assert not _row_exists(Chunk, chunk_id)
        assert not _row_exists(Module, module_id)

    def test_refuses_for_a_course_you_do_not_own(self):
        token_owner, _ = _make_authed_user()
        token_other, _ = _make_authed_user()
        course_id = _make_course(token_owner)

        response = client.delete(f"/courses/{course_id}", headers={"Authorization": f"Bearer {token_other}"})
        assert response.status_code == 404
        assert _row_exists(Course, course_id)


class TestDeleteDocument:
    def test_deletes_the_document_and_its_chunks_and_modules(self):
        token, _ = _make_authed_user()
        course_id = _make_course(token)
        document_id, chunk_id, module_id = _make_document_with_children(course_id)

        response = client.delete(f"/documents/{document_id}", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200

        assert not _row_exists(Document, document_id)
        assert not _row_exists(Chunk, chunk_id)
        assert not _row_exists(Module, module_id)
        # The course itself must survive -- only the document subtree goes.
        assert _row_exists(Course, course_id)

    def test_refuses_for_a_document_in_a_course_you_do_not_own(self):
        token_owner, _ = _make_authed_user()
        token_other, _ = _make_authed_user()
        course_id = _make_course(token_owner)
        document_id, _, _ = _make_document_with_children(course_id)

        response = client.delete(
            f"/documents/{document_id}", headers={"Authorization": f"Bearer {token_other}"}
        )
        assert response.status_code == 404
        assert _row_exists(Document, document_id)


def _add_job(document_id: str, status) -> None:
    from app.models import Job, JobStatus, JobType
    db = SessionLocal()
    try:
        db.add(Job(job_type=JobType.module_generation, step="generate", document_id=uuid.UUID(document_id),
                   status=JobStatus(status)))
        db.commit()
    finally:
        db.close()


def test_a_document_with_a_running_job_is_not_deleted():
    token, _ = _make_authed_user()
    course_id = _make_course(token)
    auth = {"Authorization": f"Bearer {token}"}
    document_id, _, _ = _make_document_with_children(course_id)
    _add_job(document_id, "running")

    assert client.delete(f"/documents/{document_id}", headers=auth).status_code == 409
    assert client.delete(f"/courses/{course_id}", headers=auth).status_code == 409
    assert _row_exists(Document, document_id)
    assert _row_exists(Course, course_id)


def test_a_job_a_worker_is_claiming_right_now_blocks_deletion_without_waiting():
    # A worker holds the job row lock while it claims. Deleting must answer 409 at once instead of
    # waiting on that lock while holding the document, which the worker may need to finish.
    from sqlalchemy import select

    from app.models import Job

    token, _ = _make_authed_user()
    course_id = _make_course(token)
    auth = {"Authorization": f"Bearer {token}"}
    document_id, _, _ = _make_document_with_children(course_id)
    _add_job(document_id, "queued")

    worker = SessionLocal()
    try:
        worker.scalars(select(Job).where(Job.document_id == uuid.UUID(document_id)).with_for_update()).all()

        assert client.delete(f"/documents/{document_id}", headers=auth).status_code == 409
        assert client.delete(f"/courses/{course_id}", headers=auth).status_code == 409
    finally:
        worker.rollback()
        worker.close()
    assert _row_exists(Document, document_id)
    assert _row_exists(Course, course_id)


def test_a_queued_finished_or_failed_job_does_not_block_deletion():
    token, _ = _make_authed_user()
    course_id = _make_course(token)
    auth = {"Authorization": f"Bearer {token}"}
    document_id, _, _ = _make_document_with_children(course_id)
    _add_job(document_id, "queued")
    _add_job(document_id, "done")
    _add_job(document_id, "failed")

    assert client.delete(f"/documents/{document_id}", headers=auth).status_code == 200
    assert client.delete(f"/courses/{course_id}", headers=auth).status_code == 200


@pytest.fixture()
def media_world(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.upload_storage_dir", str(tmp_path))
    store = media_store()
    with SessionLocal() as db:
        user = User(email=f"media-del-{uuid.uuid4().hex[:8]}@example.com", name="T", hashed_password="x")
        db.add(user)
        db.flush()
        course = Course(name="C", owner_id=user.id)
        db.add(course)
        db.flush()
        document = Document(course_id=course.id, filename="notes.pdf")
        db.add(document)
        db.flush()
        db.add(
            Video(
                course_id=course.id,
                document_id=document.id,
                output_language="vi",
                model_alias="gemini-flash",
                voice_alias="voice-heygen",
                image_alias="image-nano-banana",
                video_key=MEDIA_KEYS[0],
                scenes=[{"image_key": MEDIA_KEYS[1], "voice_key": MEDIA_KEYS[3]}, {"image_key": MEDIA_KEYS[2]}],
            )
        )
        db.commit()
        ids = {"token": create_access_token(user.id), "document": document.id, "course": course.id, "user": user.id}
    for key in MEDIA_KEYS:
        source = tmp_path / "src"
        source.write_bytes(b"x")
        store.save(source, key)  # moves the source, so each key gets a fresh one
    assert all(store.size(key) == 1 for key in MEDIA_KEYS)
    yield store, ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.owner_id == ids["user"]).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids["user"]).delete(synchronize_session=False)
        db.commit()


def test_deleting_a_document_removes_its_media_files(media_world):
    store, ids = media_world
    response = client.delete(f"/documents/{ids['document']}", headers={"Authorization": f"Bearer {ids['token']}"})
    assert response.status_code == 200
    drain_file_deletions()
    assert [store.size(key) for key in MEDIA_KEYS] == [None] * len(MEDIA_KEYS)


def test_deleting_a_course_removes_its_media_files(media_world):
    store, ids = media_world
    response = client.delete(f"/courses/{ids['course']}", headers={"Authorization": f"Bearer {ids['token']}"})
    assert response.status_code == 200
    drain_file_deletions()
    assert [store.size(key) for key in MEDIA_KEYS] == [None] * len(MEDIA_KEYS)


def test_the_worker_cannot_claim_a_job_once_its_document_is_being_deleted(monkeypatch):
    from app.api import documents
    from app.jobs import queue
    from app.models import Job

    token, _ = _make_authed_user()
    document_id, _, _ = _make_document_with_children(_make_course(token))
    _add_job(document_id, "queued")
    real_commit = documents.commit_deletion
    monkeypatch.setattr(queue, "queue_filter", lambda: Job.document_id == document_id)

    def commit_after_claim_attempt(db):
        assert queue.claim_next_job("concurrent-worker") is None
        real_commit(db)

    monkeypatch.setattr(documents, "commit_deletion", commit_after_claim_attempt)
    assert client.delete(f"/documents/{document_id}", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_document_deletion_retries_only_the_store_keys_that_failed(media_world, monkeypatch):
    from app.jobs.maintenance import purge_old_records
    from app.storage import LocalUploadStore

    store, ids = media_world
    real_delete = LocalUploadStore.delete
    fail_key = MEDIA_KEYS[1]

    def temporarily_unavailable(self, key):
        if key == fail_key:
            raise OSError("temporary storage outage")
        real_delete(self, key)

    monkeypatch.setattr(LocalUploadStore, "delete", temporarily_unavailable)
    response = client.delete(f"/documents/{ids['document']}", headers={"Authorization": f"Bearer {ids['token']}"})
    assert response.status_code == 200
    assert not _row_exists(Document, str(ids["document"]))

    purge_old_records()
    assert [key for key in MEDIA_KEYS if store.size(key) is not None] == [fail_key]

    attempted = []

    def restored(self, key):
        if key in MEDIA_KEYS:
            attempted.append(key)
        real_delete(self, key)

    from datetime import UTC, datetime

    from app.models.models import FileDeletion

    with SessionLocal.begin() as db:
        db.get(FileDeletion, ("media", fail_key)).not_before = datetime.now(UTC)
    monkeypatch.setattr(LocalUploadStore, "delete", restored)
    purge_old_records()
    assert attempted == [fail_key]
    assert store.size(fail_key) is None


def test_deleting_a_course_while_content_is_made_in_it_asks_to_retry():
    """Making content locks the document, then refers to the course; deletion locks them the other way round."""
    token, _ = _make_authed_user()
    course_id = _make_course(token)
    document_id, _, _ = _make_document_with_children(course_id)
    headers = {"Authorization": f"Bearer {token}"}
    with SessionLocal() as making, ThreadPoolExecutor(1) as pool:
        making.get(Document, uuid.UUID(document_id), with_for_update=True)
        me = making.scalar(text("SELECT pg_backend_pid()"))
        deletion = pool.submit(client.delete, f"/courses/{course_id}", headers=headers)
        with SessionLocal() as watch:
            for _ in range(100):
                if watch.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE :me = ANY(pg_blocking_pids(pid))"), {"me": me}):
                    break
                time.sleep(0.02)
        making.add(Module(document_id=uuid.UUID(document_id), course_id=uuid.UUID(course_id), title="M2"))
        making.commit()
        response = deletion.result(timeout=20)
    assert response.status_code == 409
    assert "thử lại" in response.json()["detail"]
    assert client.delete(f"/courses/{course_id}", headers=headers).status_code == 200


@pytest.mark.parametrize("path", ["documents", "modules"])
def test_item_whose_course_was_deleted_meanwhile_is_not_found(monkeypatch, path):
    token, _ = _make_authed_user()
    document_id, _, module_id = _make_document_with_children(_make_course(token))
    monkeypatch.setattr({"documents": Document, "modules": Module}[path], "course", None)
    item = document_id if path == "documents" else module_id
    assert client.delete(f"/{path}/{item}", headers={"Authorization": f"Bearer {token}"}).status_code == 404
