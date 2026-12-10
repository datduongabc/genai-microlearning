"""The chat stream over real HTTP, search and persistence, with the model boundaries offline."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.chat import service
from app.config import settings
from app.db import SessionLocal, request_engine
from app.ingestion.embeddings import embed_texts
from app.main import app
from app.models import (
    ChatMessage,
    ChatRole,
    ChatSession,
    Chunk,
    Course,
    Document,
    DocumentStatus,
    Module,
    RefreshToken,
    User,
)
from app.retrieval import reranker, search
from tests.auth_helpers import create_and_login
from tests.sse import events as _events


@pytest.fixture
def world():
    client = TestClient(app)
    token = create_and_login(client, f"stream-{uuid.uuid4().hex}@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course_id = client.post("/courses", json={"name": "Stream"}, headers=headers).json()["id"]
    texts = ["A heap is a binary tree.", "A stack is last in first out."]
    with SessionLocal() as db:
        course = db.get(Course, uuid.UUID(course_id))
        owner_id = course.owner_id
        document = Document(course_id=course.id, filename="notes.pdf", status=DocumentStatus.embedded)
        db.add(document)
        db.flush()
        chunks = [Chunk(document_id=document.id, course_id=course.id, chunk_index=i, content=text, source_ref="p1",
                        embedding=vector) for i, (text, vector) in enumerate(zip(texts, embed_texts(texts), strict=True))]
        db.add_all(chunks)
        db.commit()
        chunk_ids = [str(c.id) for c in chunks]
    yield client, headers, course_id, chunk_ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == uuid.UUID(course_id)).delete(synchronize_session=False)
        db.query(RefreshToken).filter(RefreshToken.user_id == owner_id).delete(synchronize_session=False)
        db.query(User).filter(User.id == owner_id).delete(synchronize_session=False)
        db.commit()


def _scripted_model(monkeypatch, *pieces, prompts=None):
    async def model(prompt, system_instruction=None, **_):
        if prompts is not None:
            prompts.append(prompt)
        for piece in pieces:
            yield piece

    monkeypatch.setattr(service, "stream_text", model)


@pytest.fixture
def passthrough_rerank(monkeypatch):
    monkeypatch.setattr(search, "rerank_scored", lambda query, chunks, **kwargs: [(c, 1.0) for c in chunks])


def test_the_answer_arrives_in_pieces_and_is_saved_with_its_citations(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, chunk_ids = world
    _scripted_model(monkeypatch, "Heap là ", "cây nhị phân [", "S1]. Nó có các nút [S1].")

    response = client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap là gì?"}, headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response)
    assert [name for name, _ in events] == ["session", "delta", "delta", "done"]
    # The marker arrives whole, as the number the reader sees, though the model wrote it in two pieces.
    assert "".join(data["text"] for name, data in events if name == "delta") == "Heap là cây nhị phân [S1]. Nó có các nút [S1]."
    done = events[-1][1]
    assert done["content"] == "Heap là cây nhị phân [S1]. Nó có các nút [S1]."
    assert len(done["citations"]) == 1
    assert done["citations"][0]["chunk_id"] in chunk_ids
    session_id = events[0][1]["session_id"]
    history = client.get(f"/courses/{course_id}/chat/{session_id}/history", headers=headers).json()
    assert [m["content"] for m in history] == ["Heap là gì?", "Heap là cây nhị phân [S1]. Nó có các nút [S1]."]


def test_an_invented_source_is_dropped(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    _scripted_model(monkeypatch, "Heap [S99].")

    done = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))[-1][1]

    assert done["citations"] == []


def test_a_follow_up_carries_the_earlier_turn(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    _scripted_model(monkeypatch, "Heap là cây [S1].")
    session_id = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))[0][1]["session_id"]
    prompts = []
    _scripted_model(monkeypatch, "Hai tính chất.", prompts=prompts)

    client.post(f"/courses/{course_id}/chat/stream", json={"message": "Nó có mấy tính chất?", "session_id": session_id},
                headers=headers)

    assert "Heap là cây" in prompts[0]
    assert "Nó có mấy tính chất?" not in prompts[0].split("CÂU HỎI MỚI NHẤT")[0]


def test_the_answer_is_given_the_rewritten_follow_up(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    _scripted_model(monkeypatch, "Heap là cây [S1].")
    session_id = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))[0][1]["session_id"]
    answers = []

    async def model(prompt, system_instruction=None, **_):
        if system_instruction == service.CONDENSE_SYSTEM_INSTRUCTION:
            yield "Heap có mấy tính chất?"
        else:
            answers.append(prompt)
            yield "Hai tính chất."

    monkeypatch.setattr(service, "stream_text", model)

    client.post(f"/courses/{course_id}/chat/stream", json={"message": "no co may tinh chat", "session_id": session_id},
                headers=headers)

    asked = answers[0].rsplit("CÂU HỎI:", 1)[1]
    assert asked.lstrip().startswith("no co may tinh chat")
    assert "Heap có mấy tính chất?" in asked


def test_a_failed_reranker_costs_the_order_not_the_answer(world, monkeypatch):
    client, headers, course_id, _ = world
    _scripted_model(monkeypatch, "Trả lời.")

    def fail(query, chunks, attempts, span=None, *, timeout=None):
        assert attempts == search.CHAT_RERANK_ATTEMPTS
        raise search.httpx.ConnectError("reranker down")

    monkeypatch.setattr(search, "rerank_scored", fail)

    events = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))

    assert events[-1][0] == "done"


def test_null_jev_score_keeps_chat_working(world, monkeypatch):
    client, headers, course_id, chunk_ids = world
    scores = iter([None, 0.9])
    _scripted_model(monkeypatch, "Heap là cây [S1].")
    monkeypatch.setattr(settings, "typesafe_api_key", "test-key")
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, json={"answers": {"relevant": {"noul": next(scores)}}},
    ))) as jev:
        monkeypatch.setattr(reranker, "_jev_client", jev)
        events = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))

    assert events[-1][0] == "done"
    # Only the heap passage matches the keyword, so the hybrid order puts it first as S1.
    assert [c["chunk_id"] for c in events[-1][1]["citations"]] == [chunk_ids[0]]


def test_chat_rerank_skips_jev_work_that_outlives_its_queue_budget(world, monkeypatch):
    client, headers, course_id, chunk_ids = world
    calls = []
    queued = []
    release = threading.Event()

    def score(request):
        calls.append(request)
        return httpx.Response(200, json={"answers": {"relevant": {"noul": 0.9}}})

    _scripted_model(monkeypatch, "Heap là cây [S1].")
    monkeypatch.setattr(settings, "typesafe_api_key", "test-key")
    monkeypatch.setattr(search, "CHAT_RERANK_TIMEOUT_SECONDS", 0.02, raising=False)
    with httpx.Client(transport=httpx.MockTransport(score)) as jev, ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(release.wait, 10)
        submit = pool.submit

        def record_submission(*args, **kwargs):
            future = submit(*args, **kwargs)
            queued.append(future)
            return future

        monkeypatch.setattr(pool, "submit", record_submission)
        monkeypatch.setattr(reranker, "_jev_pool", pool)
        monkeypatch.setattr(reranker, "_jev_client", jev)
        try:
            events = _events(client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers))
        finally:
            release.set()

    assert events[-1][0] == "done"
    # Only the heap passage matches the keyword, so the hybrid order puts it first as S1.
    assert [c["chunk_id"] for c in events[-1][1]["citations"]] == [chunk_ids[0]]
    assert queued and all(future.cancelled() for future in queued)
    assert calls == []


def test_without_the_embedder_chat_searches_by_keyword(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    prompts = []
    _scripted_model(monkeypatch, "Heap là cây [S1].", prompts=prompts)

    def down(text, wait=True):
        raise search.httpx.ConnectError("embedder down")

    monkeypatch.setattr(search, "embed_text", down)

    response = client.post(f"/courses/{course_id}/chat/stream", json={"message": "heap binary tree"}, headers=headers)

    assert response.status_code == 200
    assert prompts
    answer_prompt = prompts[-1]
    # BM25 alone finds the chunk with the words; the other one shares none and is left out.
    assert "A heap is a binary tree." in answer_prompt
    assert "A stack is last in first out." not in answer_prompt


def test_keyword_fallback_keeps_matches_with_negative_bm25_scores(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    texts = ["heap sort chạy nhanh", "heap sort có độ phức tạp"]
    with SessionLocal() as db:
        chunks = db.query(Chunk).filter(Chunk.course_id == uuid.UUID(course_id)).order_by(Chunk.chunk_index).all()
        for chunk, passage in zip(chunks, texts, strict=True):
            chunk.content = passage
        db.commit()

    def down(*args, **kwargs):
        raise search.httpx.ConnectError("embedder down")

    prompts = []
    _scripted_model(monkeypatch, "Heap sort [S1].", prompts=prompts)
    monkeypatch.setattr(search, "embed_text", down)
    response = client.post(f"/courses/{course_id}/chat/stream", json={"message": "heap"}, headers=headers)

    assert _events(response)[-1][0] == "done"
    assert prompts and all(passage in prompts[-1] for passage in texts)


def test_generation_still_fails_without_the_embedder(world, monkeypatch):
    """The job queue retries a generation step; answering from keywords alone would lower its quality silently."""
    _, _, course_id, _ = world

    def down(text, wait=True):
        raise search.httpx.ConnectError("embedder down")

    monkeypatch.setattr(search, "embed_text", down)
    with SessionLocal() as db, pytest.raises(search.httpx.ConnectError):
        search.retrieve_for_generation(db, uuid.UUID(course_id), "heap")


def test_a_model_that_fails_midway_ends_with_an_error_and_the_question_stays(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world

    async def failing(prompt, system_instruction=None, **_):
        yield "Heap "
        raise RuntimeError("secret provider detail")

    monkeypatch.setattr(service, "stream_text", failing)

    response = client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers)

    events = _events(response)
    assert events[-1][0] == "error"
    assert "secret provider detail" not in response.text
    history = client.get(f"/courses/{course_id}/chat/{events[0][1]['session_id']}/history", headers=headers).json()
    assert [m["content"] for m in history] == ["Heap?"]


def test_no_connection_is_held_while_the_model_answers(world, monkeypatch, passthrough_rerank):
    client, headers, course_id, _ = world
    held = []

    async def model(prompt, system_instruction=None, **_):
        held.append(request_engine.pool.checkedout())
        yield "Trả lời."

    monkeypatch.setattr(service, "stream_text", model)

    client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"}, headers=headers)

    assert held == [0]


def test_another_users_course_is_refused_before_anything_is_saved(world):
    client, _, course_id, _ = world
    stranger = create_and_login(client, f"stranger-{uuid.uuid4().hex}@example.com")["access_token"]

    response = client.post(f"/courses/{course_id}/chat/stream", json={"message": "Heap?"},
                           headers={"Authorization": f"Bearer {stranger}"})

    assert response.status_code in (403, 404)
    with SessionLocal() as db:
        assert db.query(ChatSession).filter(ChatSession.course_id == uuid.UUID(course_id)).count() == 0


def _seed_session(course_id: str, *contents: str, minutes_ago: int, module: bool = False) -> str:
    """A session whose messages were written `minutes_ago`, one second apart, alternating user and assistant."""
    with SessionLocal() as db:
        course_uuid = uuid.UUID(course_id)
        module_id = None
        if module:
            document = db.query(Document).filter(Document.course_id == course_uuid).first()
            row = Module(document_id=document.id, course_id=course_uuid, title="M")
            db.add(row)
            db.flush()
            module_id = row.id
        session = ChatSession(course_id=course_uuid, user_id=db.get(Course, course_uuid).owner_id, module_id=module_id)
        db.add(session)
        db.flush()
        start = datetime.now(UTC) - timedelta(minutes=minutes_ago)
        db.add_all([ChatMessage(session_id=session.id, role=ChatRole.user if i % 2 == 0 else ChatRole.assistant,
                                content=text, citations=[], created_at=start + timedelta(seconds=i))
                    for i, text in enumerate(contents)])
        db.commit()
        return str(session.id)


def test_latest_is_empty_for_a_course_without_chat(world):
    client, headers, course_id, _ = world

    response = client.get(f"/courses/{course_id}/chat/latest", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"session_id": None, "messages": [], "can_ask": True}


def test_latest_is_the_session_with_the_newest_message(world):
    client, headers, course_id, _ = world
    # Created first but used last, so it is the one a reload should bring back.
    used_last = _seed_session(course_id, "Heap?", "Cây.", minutes_ago=60)
    _seed_session(course_id, "Stack?", "LIFO.", minutes_ago=30)
    with SessionLocal() as db:
        db.add(ChatMessage(session_id=uuid.UUID(used_last), role=ChatRole.user, content="Còn gì?", citations=[],
                           created_at=datetime.now(UTC)))
        db.commit()

    body = client.get(f"/courses/{course_id}/chat/latest", headers=headers).json()

    assert body["session_id"] == used_last
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", "Heap?"), ("assistant", "Cây."), ("user", "Còn gì?")]


def test_latest_ignores_module_chats(world):
    client, headers, course_id, _ = world
    course_chat = _seed_session(course_id, "Heap?", minutes_ago=30)
    _seed_session(course_id, "Trong module này?", minutes_ago=1, module=True)

    assert client.get(f"/courses/{course_id}/chat/latest", headers=headers).json()["session_id"] == course_chat


def test_latest_of_someone_elses_course_is_refused(world):
    client, _, course_id, _ = world
    _seed_session(course_id, "Heap?", minutes_ago=1)
    other = create_and_login(client, f"stream-other-{uuid.uuid4().hex}@example.com")["access_token"]

    response = client.get(f"/courses/{course_id}/chat/latest", headers={"Authorization": f"Bearer {other}"})

    assert response.status_code in (403, 404)


def test_the_plain_endpoint_is_gone(world):
    """The app chats only through the stream, which commits before any model call; the plain route held the
    student's row lock across two model calls."""
    client, headers, course_id, _ = world

    assert client.post(f"/courses/{course_id}/chat", json={"message": "Heap?"}, headers=headers).status_code in (404, 405)


def test_a_new_chat_is_what_latest_brings_back_until_another_is_used(world):
    client, headers, course_id, _ = world
    _seed_session(course_id, "Heap?", "Cây.", minutes_ago=1)

    first = client.post(f"/courses/{course_id}/chat/sessions", headers=headers)
    again = client.post(f"/courses/{course_id}/chat/sessions", headers=headers)

    assert first.status_code == 201
    # A second click opens no second empty conversation.
    assert again.json()["session_id"] == first.json()["session_id"]
    assert client.get(f"/courses/{course_id}/chat/latest", headers=headers).json() == {
        "session_id": first.json()["session_id"], "messages": [], "can_ask": True}
