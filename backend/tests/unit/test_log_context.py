"""One id followed through a log line, a thread pool, a model call and the gateway's own log."""

import asyncio
import importlib.util
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app import log_context
from app.llm import gateway
from app.logging_config import JsonFormatter, TextFormatter
from app.middleware import RequestLogMiddleware


@pytest.fixture
def request_one():
    token = log_context.request_id.set("request-1")
    yield
    log_context.request_id.reset(token)


def _record(message="hello"):
    return logging.LogRecord("app", logging.INFO, "f.py", 1, message, None, None)


def test_both_log_formats_name_the_request(request_one):
    assert json.loads(JsonFormatter().format(_record()))["request_id"] == "request-1"
    assert TextFormatter("%(message)s").format(_record()) == "hello request_id=request-1"


def test_a_line_outside_a_request_names_none():
    assert "request_id" not in json.loads(JsonFormatter().format(_record()))
    assert TextFormatter("%(message)s").format(_record()) == "hello"


def test_work_handed_to_a_pool_keeps_the_id(request_one):
    with ThreadPoolExecutor(1) as pool:
        assert log_context.submit(pool, log_context.fields).result() == {"request_id": "request-1"}


def test_a_json_line_leaves_out_what_a_library_marks_on_every_record():
    record = _record()
    record.litellm_redacted = object()
    assert "litellm_redacted" not in json.loads(JsonFormatter().format(record))


def test_transcription_tells_the_gateway_the_id_as_text_in_its_form(request_one, monkeypatch, tmp_path):
    sent = {}

    def transcription(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(segments=[{"start": 0, "end": 1, "text": "hello"}])

    monkeypatch.setattr(gateway.litellm, "transcription", transcription)
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"audio")

    gateway.transcribe_audio(str(audio))

    assert json.loads(sent["extra_body"]["metadata"]) == {"request_id": "request-1"}


def test_a_streamed_model_call_tells_the_gateway_the_id(request_one, monkeypatch):
    sent = {}

    async def acompletion(**kwargs):
        sent.update(kwargs)

        async def reply():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="ok"))])

        return reply()

    monkeypatch.setattr(gateway.litellm, "acompletion", acompletion)

    async def ask():
        return [part async for part in gateway.stream_text("q")]

    assert asyncio.run(ask()) == ["ok"]
    assert sent["extra_body"]["metadata"] == {"request_id": "request-1"}


@pytest.mark.parametrize(("status", "event"), [(402, "llm_needs_attention"), (500, "llm_call_failed")])
def test_the_gateway_logs_a_failure_with_the_id_and_alarms_only_on_a_refused_key_or_credit(status, event, capsys):
    path = Path(__file__).resolve().parents[3] / "devops/gateway/alerts.py"
    spec = importlib.util.spec_from_file_location("gateway_alerts", path)
    alerts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(alerts)
    failure = {"exception": SimpleNamespace(status_code=status), "model": "m",
               "litellm_params": {"metadata": {"request_id": "request-1"}}}

    asyncio.run(alerts.refusals.async_log_failure_event(failure, None, None, None))

    assert capsys.readouterr().out == f"{event} model=m status={status} request_id=request-1\n"


@pytest.mark.parametrize(("path", "lines"), [("/courses", 1), ("/ready", 0)])
def test_a_request_is_logged_once_with_its_seconds_and_a_health_check_never(path, lines, caplog):
    async def answer(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def ignore(message):
        pass

    middleware = RequestLogMiddleware(answer, log=True, quiet_paths=frozenset({"/ready"}))
    with caplog.at_level(logging.INFO, "app.middleware"):
        asyncio.run(middleware({"type": "http", "method": "GET", "path": path}, None, ignore))

    assert len(caplog.records) == lines
    for record in caplog.records:
        assert (record.message, record.method, record.path, record.status) == ("request", "GET", path, 200)
        assert record.seconds >= 0


def _crashing_client():
    app = FastAPI()
    app.add_middleware(RequestLogMiddleware, log=True)

    @app.get("/before")
    def before():
        raise RuntimeError("crash")

    @app.get("/during")
    def during():
        def body():
            yield "part"
            raise RuntimeError("crash")

        return StreamingResponse(body())

    return TestClient(app, raise_server_exceptions=False)


def test_a_crash_is_answered_with_the_id_and_logged_with_its_path(caplog):
    with caplog.at_level(logging.INFO, "app.middleware"):
        response = _crashing_client().get("/before")

    assert (response.status_code, response.text) == (500, "Internal Server Error")
    assert len(response.headers["x-request-id"]) == 32
    assert [(r.path, r.status) for r in caplog.records] == [("/before", 500)]


def test_a_crash_after_the_answer_began_does_not_begin_a_second_one(caplog):
    with caplog.at_level(logging.INFO, "app.middleware"):
        assert _crashing_client().get("/during").status_code == 200

    assert [(r.path, r.status) for r in caplog.records] == [("/during", 200)]
