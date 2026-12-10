"""Each background loop of a worker must log a failure and keep going: a thread that dies on one error
stops claiming jobs, embedding or reporting for the rest of the process's life, and nothing restarts it."""

import contextlib
import threading

import pytest

from app.jobs import queue as job_queue


@pytest.fixture
def stop(monkeypatch):
    event = threading.Event()
    monkeypatch.setattr(job_queue, "_stop_event", event)
    yield event
    event.set()


def _run(target, *args):
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def _fails_once_then(done: threading.Event, stop: threading.Event, result=None):
    calls = []

    def step(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database gone for a moment")
        done.set()
        stop.set()
        return result

    return step, calls


def test_the_job_loop_keeps_claiming_after_an_error(monkeypatch, stop):
    done = threading.Event()
    claim, calls = _fails_once_then(done, stop)
    monkeypatch.setattr(job_queue, "claim_next_job", claim)
    monkeypatch.setattr(job_queue, "POLL_INTERVAL_SECONDS", 0.01)

    thread = _run(job_queue._worker_loop, "worker-test")

    assert done.wait(timeout=5)
    thread.join(timeout=5)
    assert not thread.is_alive() and len(calls) == 2


def test_the_reembedding_loop_keeps_going_after_an_error(monkeypatch, stop):
    from app.ingestion import reembed

    done = threading.Event()
    embed, calls = _fails_once_then(done, stop, result=3)
    monkeypatch.setattr(reembed, "reembed_missing", embed)
    monkeypatch.setattr(job_queue, "WorkerSessionLocal", lambda: contextlib.nullcontext(object()))
    monkeypatch.setattr(job_queue, "REEMBED_INTERVAL_SECONDS", 0.01)

    thread = _run(job_queue._reembed_loop)

    assert done.wait(timeout=5)
    thread.join(timeout=5)
    assert len(calls) == 2


def test_the_metrics_loop_keeps_reporting_after_an_error(monkeypatch, stop):
    from app.jobs import metrics

    done = threading.Event()
    report, calls = _fails_once_then(done, stop)
    monkeypatch.setattr(metrics, "report_queue_metrics", report)
    monkeypatch.setattr(job_queue, "METRICS_INTERVAL_SECONDS", 0.01)

    thread = _run(job_queue._metrics_loop)

    assert done.wait(timeout=5)
    thread.join(timeout=5)
    assert len(calls) == 2


def test_maintenance_keeps_cleaning_files_and_rosters_after_errors(monkeypatch, stop):
    drained, synced = threading.Event(), threading.Event()
    rosters = []

    def drain():
        drained.set()
        raise RuntimeError("storage unreachable")

    def sync():
        rosters.append(1)
        if len(rosters) >= 2:
            synced.set()
        raise RuntimeError("LMS unreachable")

    monkeypatch.setattr(job_queue, "purge_old_records", lambda: None)
    monkeypatch.setattr(job_queue, "drain_file_deletions", drain)
    monkeypatch.setattr(job_queue, "sync_rosters", sync)
    monkeypatch.setattr(job_queue, "MAINTENANCE_FIRST_RUN_DELAY_SECONDS", 0)
    monkeypatch.setattr(job_queue, "ROSTER_CHECK_INTERVAL_SECONDS", 0.01)

    thread = _run(job_queue._maintenance_loop)

    # The roster sync failed and was tried again, and between purges the file queue was drained.
    assert synced.wait(timeout=5) and drained.wait(timeout=5)
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
