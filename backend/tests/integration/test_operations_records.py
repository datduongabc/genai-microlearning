"""What operators rely on: vectors that say which model made them, jobs that say which request queued them,
answers that say which prompt made them, and chat messages that leave when their time is up."""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import log_context
from app.chat import service
from app.config import settings
from app.db import SessionLocal, WorkerSessionLocal
from app.ingestion.reembed import reembed_missing
from app.jobs import queue
from app.jobs.maintenance import purge_old_records
from app.logging_config import JsonFormatter
from app.main import app
from app.models import ChatMessage, ChatRole, ChatSession, Chunk, Course, Document, DocumentStatus, Job, JobType, User
from app.models.models import EMBEDDING_DIM
from app.retrieval import search
from tests.sse import events

VECTOR = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


@pytest.fixture
def world():
    with SessionLocal() as db:
        user = User(email=f"ops-{uuid.uuid4().hex[:8]}@example.com", name="T", hashed_password="x", is_admin=False)
        db.add(user)
        db.flush()
        course = Course(name="Ops", owner_id=user.id)
        db.add(course)
        db.flush()
        doc = Document(course_id=course.id, filename="a.pdf", status=DocumentStatus.embedded)
        db.add(doc)
        db.flush()
        chunk = Chunk(document_id=doc.id, course_id=course.id, chunk_index=0, content="A heap is a tree.", embedding=VECTOR)
        db.add(chunk)
        db.commit()
        ids = {"user": user.id, "course": course.id, "doc": doc.id, "chunk": chunk.id}
    yield ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == ids["course"]).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids["user"]).delete(synchronize_session=False)
        db.commit()


def test_a_vector_of_another_model_is_left_out_of_the_search_until_it_is_made_again(world, monkeypatch):
    def found():
        with SessionLocal() as db:
            return [c.id for c in search._vector_search(db, world["course"], VECTOR, 5)]

    assert found() == [world["chunk"]]
    monkeypatch.setattr(settings, "embedding_space", "another-model")
    assert found() == [], "a distance between two models' vectors ranks passages at random"

    with SessionLocal() as db:
        assert reembed_missing(db) >= 1
        assert db.get(Chunk, world["chunk"]).embedding_model == "another-model"
    assert found() == [world["chunk"]]

    # Leaves the other rows of the shared test database as they were.
    monkeypatch.setattr(settings, "embedding_space", "gemini-embedding-001")
    with SessionLocal() as db:
        reembed_missing(db)


def _chat(world, days_old: list[int]) -> tuple[uuid.UUID, list[uuid.UUID]]:
    now = datetime.now(UTC)
    with SessionLocal() as db:
        session = ChatSession(course_id=world["course"], user_id=world["user"], created_at=now - timedelta(days=max(days_old)))
        db.add(session)
        db.flush()
        messages = [ChatMessage(session_id=session.id, role=ChatRole.user, content="q", created_at=now - timedelta(days=d))
                    for d in days_old]
        db.add_all(messages)
        db.commit()
        return session.id, [m.id for m in messages]


def test_messages_past_the_retention_go_and_so_does_a_conversation_left_empty(world, monkeypatch):
    old, _ = _chat(world, [40, 35])
    mixed, (gone, kept) = _chat(world, [40, 5])
    monkeypatch.setattr(settings, "chat_retention_days", 30)

    assert purge_old_records()["chat_messages"] >= 3

    with SessionLocal() as db:
        assert db.get(ChatSession, old) is None
        assert db.get(ChatSession, mixed) is not None
        assert db.get(ChatMessage, gone) is None
        assert db.get(ChatMessage, kept) is not None


def test_nothing_is_deleted_while_no_retention_is_set(world):
    session, messages = _chat(world, [4000])

    assert purge_old_records()["chat_messages"] == 0

    with SessionLocal() as db:
        assert db.get(ChatSession, session) is not None
        assert db.get(ChatMessage, messages[0]) is not None


def test_the_worker_can_neither_read_a_message_nor_delete_a_recent_one(world):
    _chat(world, [0])
    for statement in ("select content from chat_messages", "delete from chat_messages", "select app_purge_old_chats(0)"):
        with WorkerSessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))


def test_the_privacy_page_can_read_the_retention_without_signing_in(monkeypatch):
    monkeypatch.setattr(settings, "chat_retention_days", 90)

    assert TestClient(app).get("/auth/options").json()["chat_retention_days"] == 90


def test_every_answer_carries_an_id_of_its_own_and_ignores_one_from_the_client():
    client = TestClient(app)
    first, second = (client.get("/health", headers={"X-Request-ID": "mine"}).headers["x-request-id"] for _ in range(2))

    assert len(first) == 32
    assert "mine" not in (first, second)
    assert first != second


def test_the_lines_a_job_logs_name_the_job_and_the_request_that_queued_it(world, monkeypatch):
    token = log_context.request_id.set("request-1")
    try:
        with SessionLocal() as db:
            job = queue.enqueue_job(db, job_type=JobType.document_pipeline, step="parse", document_id=world["doc"])
            db.commit()
            job_id = job.id
    finally:
        log_context.request_id.reset(token)

    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(json.loads(JsonFormatter().format(record)))

    def step(job):
        logging.getLogger("app.jobs.queue").warning("working")

    monkeypatch.setattr(queue, "execute_job_step", step)
    handler = Keep()
    queue.logger.addHandler(handler)
    try:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            db.expunge(job)
        queue.run_claimed_job(job, "worker-test")
    finally:
        queue.logger.removeHandler(handler)

    working = next(line for line in lines if line["message"] == "working")
    assert (working["request_id"], working["job_id"]) == ("request-1", str(job_id))
    assert log_context.fields() == {}, "the next job of this thread must not inherit them"


def test_a_saved_answer_names_the_prompt_that_made_it_and_small_talk_names_none(world, monkeypatch):
    from app.auth.security import create_access_token

    async def model(prompt, system_instruction=None, **_):
        yield "A heap is a tree [S1]."

    monkeypatch.setattr(service, "stream_text", model)
    monkeypatch.setattr(search, "rerank_scored", lambda query, chunks, **kwargs: [(c, 1.0) for c in chunks])
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(subject=world['user'])}"}

    def trace(question):
        reply = events(client.post(f"/courses/{world['course']}/chat/stream", json={"message": question}, headers=headers))
        with SessionLocal() as db:
            return db.get(ChatMessage, uuid.UUID(reply[-1][1]["id"])).trace

    assert trace("What is a heap?")["prompt_version"] == service.PROMPT_VERSION
    small_talk = trace("xin chào")
    assert small_talk["route"] == "small_talk"
    assert "prompt_version" not in small_talk
