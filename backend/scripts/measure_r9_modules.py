"""Paid module benchmark. Uses an ephemeral local pgvector database, never publishes."""

import argparse
import json
import multiprocessing
import os
import secrets
import subprocess
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import yaml
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / "docs/measurements/module-study"
ALIASES = ("gemini-flash", "claude-fast")


@contextmanager
def database():
    import app.models  # noqa: F401 - register mapped tables before create_all
    from app.db import Base

    password = secrets.token_hex(20)
    container = subprocess.check_output(
        ["docker", "run", "--rm", "-d", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD", "pgvector/pgvector:pg16"],
        env={**os.environ, "POSTGRES_PASSWORD": password},
        text=True,
    ).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip().split(":")[-1]
        url = f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/postgres"
        engine = create_engine(url)
        for attempt in range(60):
            try:
                with engine.begin() as conn:
                    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                    Base.metadata.create_all(conn)
                break
            except OperationalError:
                if attempt == 59:
                    raise
                time.sleep(0.5)
        engine.dispose()
        yield url
    finally:
        subprocess.run(["docker", "stop", container], check=True)


@contextmanager
def meter(keys, record, save, stopped):
    from app.config import settings
    from app.retrieval import reranker

    routes = {
        r["model_name"]: r["litellm_params"]
        for r in yaml.safe_load((ROOT / "devops/gateway/config.yaml").read_text())["model_list"]
    }
    token = secrets.token_hex(20)
    settings.typesafe_api_key = keys["TYPESAFE_API_KEY"]

    def jev(response):
        record["jev"].append(response.status_code)

    reranker._jev_client.event_hooks["response"].append(jev)

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token or self.path not in (
                "/v1/embeddings",
                "/v1/chat/completions",
            ):
                self.send_error(403)
                return
            if stopped.exists():
                self.send_error(402)
                return
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            alias = data["model"]
            if alias not in (*ALIASES, "embed-default"):
                self.send_error(400)
                return
            route = routes[alias]
            data["model"] = route["model"].removeprefix("openrouter/")
            data.update(route["extra_body"])
            for key in ["metadata", "disable_fallbacks", *route.get("additional_drop_params", [])]:
                data.pop(key, None)
            start = time.perf_counter()
            try:
                result = client.post("https://openrouter.ai/api" + self.path, json=data)
                body = result.json()
                status = result.status_code
            except (httpx.HTTPError, ValueError) as exc:
                status = 502
                body = {"error": {"message": type(exc).__name__}}
            usage = body.get("usage") or {}
            record["calls"].append(
                {
                    "stage": record["stage"],
                    "alias": alias,
                    "model": body.get("model"),
                    "status": status,
                    "seconds": round(time.perf_counter() - start, 3),
                    "usd": usage.get("cost"),
                    "input_tokens": usage.get("prompt_tokens"),
                    "output_tokens": usage.get("completion_tokens"),
                }
            )
            print(record["packet"][:8], record["generator"], alias, status, len(record["calls"]), flush=True)
            if status == 402:
                stopped.touch()
            save()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with (
        httpx.Client(timeout=150, headers={"Authorization": "Bearer " + keys["OPENROUTER_API_KEY"]}) as client,
        ThreadingHTTPServer(("127.0.0.1", 0), Relay) as server,
    ):
        settings.llm_gateway_url = f"http://127.0.0.1:{server.server_port}/v1"
        settings.llm_gateway_key = token
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield
        finally:
            server.shutdown()
            reranker._jev_client.event_hooks["response"].remove(jev)


def seed(db, packet):
    from app.ingestion.embeddings import embed_texts
    from app.models import Chunk, Course, Document, DocumentStatus, User

    chunks = packet["source_chunks"]
    user = User(email=secrets.token_hex(10) + "@example.org", name="Study", hashed_password="x", is_admin=False)
    db.add(user)
    db.flush()
    course = Course(name="R9", owner_id=user.id)
    db.add(course)
    db.flush()
    doc = Document(
        course_id=course.id, filename="lesson.txt", status=DocumentStatus.embedded, raw_text="\n\n".join(chunks)
    )
    db.add(doc)
    db.flush()
    rows = [
        Chunk(
            document_id=doc.id, course_id=course.id, chunk_index=i, content=c, embedding=v, source_ref=f"Đoạn {i + 1}"
        )
        for i, (c, v) in enumerate(zip(chunks, embed_texts(chunks), strict=True))
    ]
    db.add_all(rows)
    db.commit()
    return doc, rows


def saved_item(verdict):
    # The database is discarded, so a lecturer can only judge a warning later from what is saved here.
    source = verdict["source"]
    return {**{key: verdict[key] for key in ("name", "ok", "context", "text", "reason")},
            "source": source and source["number"]}


def run(job):
    # SDK exceptions may not round-trip through multiprocessing and can kill unrelated jobs.
    try:
        measure_module(*job)
    except Exception as error:
        return f"{job[4].name} failed ({type(error).__name__})"
    return None


def measure_module(url, path, alias, env, out, stopped):
    if stopped.exists():
        return
    if out.exists():
        if json.loads(out.read_text())["stage"] == "complete":
            return
        archive = out.parent / "interrupted"
        archive.mkdir(exist_ok=True)
        out.rename(archive / f"{out.stem}-{time.time_ns()}.json")

    from app.export.lesson import build_book_chapters, content_review_required, failing_questions
    from app.generation import module_review
    from app.generation.module_generation_pipeline import run_module_generation
    from app.generation.planner import Concept
    from app.llm.gateway import capture_models, experiment_mode, using_model

    packet = json.loads(path.read_text())["packet"]
    record = {"packet": path.name, "generator": alias, "calls": [], "jev": [], "seconds": {}, "stage": "prepare"}

    lock = threading.Lock()

    def save():
        with lock:
            tmp = out.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")

            tmp.replace(out)

    @contextmanager
    def measure(stage):
        record["stage"] = stage
        start = time.perf_counter()
        try:
            yield
        finally:
            record["seconds"][stage] = round(time.perf_counter() - start, 3)
            save()
            print(out.name, stage, record["seconds"][stage], len(record["calls"]), flush=True)

    with (
        meter(dotenv_values(env), record, save, stopped),
        Session(create_engine(url), autoflush=False) as db,
        experiment_mode(),
        capture_models(),
        using_model(alias),
    ):
        with measure("prepare"):
            doc, chunks = seed(db, packet)
            concept = Concept(name=packet["topic"], summary=packet["learning_objective"], priority=1)
        with measure("generate"):
            module = run_module_generation(db, doc, concept=concept, self_check=True)
            record["components"] = sorted(c.type.value for c in module.components)
        with measure("review"):
            for attempt in range(3):
                try:
                    verdicts = module_review.check(module_review.current_targets(module), chunks, doc.filename, alias)
                    break
                except ValueError:
                    if attempt == 2:
                        raise
            record["items"] = [saved_item(v) for v in verdicts]
        with measure("preflight"):
            record["content_block"] = bool(content_review_required(module))
            record["question_blocks"] = len(failing_questions(module))
            record["chapters"] = len(build_book_chapters(module, moodle_math=True))
        record["stage"] = "complete"
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--alias", choices=ALIASES)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    os.environ["JEV_MAX_CONCURRENT"] = "8"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    with (
        TemporaryDirectory() as temp,
        database() as url,
        ProcessPoolExecutor(
            max_workers=args.workers, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1
        ) as pool,
    ):
        stopped = Path(temp) / "billing-error"
        jobs = []
        for path in sorted((STUDY / "packets").glob(args.prefix + "*-rag_llm.json")):
            for alias in ALIASES:
                out = args.out / f"{path.name[:8]}-{alias}.json"
                if not args.alias or args.alias == alias:
                    jobs.append((url, path, alias, args.env, out, stopped))
        failures = [failure for failure in pool.map(run, jobs) if failure]
        if stopped.exists():
            failures.append("OpenRouter HTTP 402. Further calls stopped.")
        if failures:
            raise SystemExit("\n".join(failures))
