"""Seeds users with one course and document each, then queues module generations through the API.

    python drive_generation.py seed --users 40
    python drive_generation.py generate --modules 8 --label workers-1x4
    python drive_generation.py chat --concurrency 25 --messages 50 --label chat-api-1
    python drive_generation.py check --out real-claude-fast.json --token-cap 30000000
    python drive_generation.py ack --concurrency 40 --label ack-40

`seed-http` does the same on a deployment, whose database is out of reach: as the administrator of
ADMIN_EMAIL and ADMIN_PASSWORD it makes the accounts, and each uploads the lecture's first three pages.
`seed` reads and embeds one real lecture once and copies its chunks to every course. `generate` waits
for the jobs, then adds a row with throughput, tokens and per-stage timings to the results file. `chat` sends
real chat messages and records throughput and latency. `ack` times how long the API takes to answer an
upload or a generation request (NFR02), without the file transfer. `media-http` has that many seeded lecturers ask for a module, a flashcard set and a video at once, and
times each job's queue wait and run. `lti-launch` has learners open the tool from an LMS course, signed by a
fake LMS, and times login, launch and the token trade. `check` fails when the last row broke a stop condition."""

import argparse
import asyncio
import concurrent.futures
import json
import os
import re
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.auth.security import create_access_token
from app.db import SessionLocal
from app.ingestion.chunker import chunk_units, document_title
from app.ingestion.document_readers import read_document
from app.ingestion.embeddings import embed_texts
from app.models import Chunk, Course, Document, DocumentStatus, Job, JobStatus, Module, User

# The defaults are the load stack; a deployment is driven from a laptop by setting the three.
RESULTS = Path(os.environ.get("RESULTS", "/results"))
USERS_FILE = RESULTS / "users.json"
LECTURE = os.environ.get("LECTURE", "/documents/operating-system/Chapter 4_Threads & Concurency.pdf")
BASE = os.environ.get("BASE", "http://proxy/api")
QUESTIONS = ["Tiến trình là gì?", "Các trạng thái của tiến trình gồm những gì?", "Process Control Block lưu thông tin gì?",
             "Context switch diễn ra thế nào?", "Tiến trình cha và con giao tiếp ra sao?", "Sự khác nhau giữa shared memory và message passing?"]


def seed(count: int) -> None:
    units = read_document(LECTURE, course_id="seed", source_id="lecture.pdf")
    chunks = chunk_units(units, title=document_title("lecture.pdf"))
    vectors = embed_texts([c.content for c in chunks])
    raw_text = "\n\n".join(u.text for u in units if u.text)
    seeded = []
    with SessionLocal() as db:
        for _ in range(count):
            user = User(email=f"load-{uuid.uuid4().hex[:10]}@example.com", name="Load", hashed_password="unused")
            db.add(user)
            db.flush()
            course = Course(name="Load test", owner_id=user.id)
            db.add(course)
            db.flush()
            document = Document(course_id=course.id, filename="lecture.pdf", status=DocumentStatus.embedded,
                                raw_text=raw_text)
            db.add(document)
            db.flush()
            db.add_all(Chunk(document_id=document.id, course_id=course.id, chunk_index=i, content=c.content,
                             source_ref=json.dumps(c.locator, ensure_ascii=False), embedding=v)
                       for i, (c, v) in enumerate(zip(chunks, vectors, strict=True)))
            seeded.append({"user_id": str(user.id), "course_id": str(course.id), "document_id": str(document.id),
                           "token": create_access_token(user.id)})
        db.commit()
    USERS_FILE.write_text(json.dumps(seeded))
    print(f"seeded {count} users, {len(chunks)} chunks each")


def send_file(client: httpx.Client, target: dict, data: bytes) -> None:
    """Where the API said to send it: a presigned S3 form POST (no token, which S3 rejects), or a PUT to the API."""
    if target["method"] == "POST":
        httpx.post(target["url"], data=target["fields"], files={"file": data}, timeout=300).raise_for_status()
    else:
        client.put(target["url"], content=data).raise_for_status()


def seed_http(count: int) -> None:
    import fitz  # the backend's PDF library; only this step cuts a PDF

    source = fitz.open(LECTURE)
    excerpt = fitz.open()
    # Three pages keep a read test cheap; a video needs enough passages for its six scenes.
    excerpt.insert_pdf(source, from_page=0, to_page=int(os.environ.get("SEED_PAGES", "3")) - 1)
    pdf = excerpt.tobytes()
    admin = httpx.Client(base_url=BASE, timeout=60)
    login = admin.post("/auth/login", json={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]})
    login.raise_for_status()
    admin.headers["Authorization"] = "Bearer " + login.json()["access_token"]

    def retried(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
        # Account creation and sign-in allow 10 a minute, so 40 accounts wait their turn.
        while (response := client.request(method, url, **kwargs)).status_code == 429:
            time.sleep(7)
        response.raise_for_status()
        return response

    seeded = []
    for _ in range(count):
        email, password = f"load-{uuid.uuid4().hex[:10]}@example.com", "Load-pass-" + uuid.uuid4().hex[:12]
        retried(admin, "POST", "/admin/users", json={"email": email, "name": "Load", "password": password})
        user = httpx.Client(base_url=BASE, timeout=60)
        token = retried(user, "POST", "/auth/login", json={"email": email, "password": password}).json()["access_token"]
        user.headers["Authorization"] = "Bearer " + token
        course_id = retried(user, "POST", "/courses", json={"name": "Load test"}).json()["id"]
        asked = retried(user, "POST", "/documents/uploads", params={"course_id": course_id},
                        json={"filename": "lecture.pdf", "size": len(pdf)}).json()
        send_file(user, asked["upload"], pdf)
        retried(user, "POST", f"/documents/{asked['document_id']}/complete")
        seeded.append({"email": email, "password": password, "course_id": course_id, "document_id": asked["document_id"], "token": token})
        print(f"account {len(seeded)}/{count}", flush=True)
    for row in seeded:
        while (status := httpx.get(f"{BASE}/documents/{row['document_id']}/status",
                                   headers={"Authorization": f"Bearer {row['token']}"}).json()["status"]) not in ("embedded", "failed"):
            time.sleep(3)
        if status == "failed":
            raise SystemExit(f"the upload of {row['email']} failed")
    USERS_FILE.write_text(json.dumps(seeded))
    print(f"seeded {count} users over HTTP")


def login_http() -> None:
    """New access tokens for the seed-http accounts: they last minutes, and a session outlives them."""
    users = json.loads(USERS_FILE.read_text())
    with httpx.Client(base_url=BASE, timeout=60) as client:
        for user in users:
            while (response := client.post("/auth/login", json={"email": user["email"], "password": user["password"]})).status_code == 429:
                time.sleep(7)
            response.raise_for_status()
            user["token"] = response.json()["access_token"]
    USERS_FILE.write_text(json.dumps(users))
    print(f"signed in {len(users)} users again")


def _stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {"n": len(ordered), "mean": round(statistics.fmean(ordered), 3), "p50": round(ordered[len(ordered) // 2], 3),
            "p95": round(ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))], 3), "max": round(ordered[-1], 3)}


def _append(out: str, row: dict) -> None:
    target = RESULTS / out
    results = json.loads(target.read_text()) if target.exists() else []
    target.write_text(json.dumps([*results, row], ensure_ascii=False, indent=2))
    print(json.dumps(row, ensure_ascii=False))


def generate(modules: int, label: str, out: str = "generation.json", max_seconds: int | None = None) -> None:
    users = json.loads(USERS_FILE.read_text())
    if modules > len(users):
        raise SystemExit("seed more users than modules: each document runs one generation at a time")
    with SessionLocal() as db:
        active = db.scalar(select(func.count(Job.id)).where(Job.status.in_([JobStatus.queued, JobStatus.running])))
    if active:
        raise SystemExit(f"{active} jobs are still active: they would take worker slots and skew the result")
    started_at = datetime.now(UTC)
    t0 = time.perf_counter()
    timed_out = False
    job_ids = []
    with httpx.Client(timeout=60) as client:
        for user in users[:modules]:
            # A container that has just been recreated answers 502 for a few seconds.
            for _ in range(20):
                response = client.post(f"{BASE}/modules/generate", params={"document_id": user["document_id"]},
                                       headers={"Authorization": f"Bearer {user['token']}"})
                if response.status_code < 500:
                    break
                time.sleep(3)
            response.raise_for_status()
            job_ids.append(uuid.UUID(response.json()["job_id"]))
    print(f"queued {len(job_ids)} jobs in {time.perf_counter() - t0:.1f}s", flush=True)
    while True:
        try:
            with SessionLocal() as db:
                statuses = list(db.scalars(select(Job.status).where(Job.id.in_(job_ids))))
        except OperationalError:
            # The failure tests restart the database under this loop.
            time.sleep(3)
            continue
        if all(s in (JobStatus.done, JobStatus.failed) for s in statuses):
            break
        if max_seconds and time.perf_counter() - t0 > max_seconds:
            # Queued jobs would keep spending tokens after the run has been written off.
            with SessionLocal() as db:
                db.query(Job).filter(Job.id.in_(job_ids), Job.status == JobStatus.queued).update(
                    {"status": JobStatus.failed, "last_error": "run hit its time limit"})
                db.commit()
            timed_out = True
            break
        time.sleep(3)
    wall = time.perf_counter() - t0
    with SessionLocal() as db:
        attempts = sum(db.scalars(select(Job.attempts).where(Job.id.in_(job_ids))))
        failed = db.scalars(select(Job).where(Job.id.in_(job_ids), Job.status != JobStatus.done)).all()
        errors = sorted({(j.last_error or "")[:200] for j in failed})
        documents = [uuid.UUID(u["document_id"]) for u in users[:modules]]
        rows = db.scalars(select(Module).where(Module.document_id.in_(documents), Module.created_at >= started_at)).all()
        timings = [m.generation_timings for m in rows if m.generation_timings]
    spans = [s for t in timings for s in t["spans"]]
    row = {
        "label": label, "modules": modules, "done": len(job_ids) - len(failed), "failed": len(failed), "errors": errors,
        "wall_seconds": round(wall, 1), "modules_per_hour": round(3600 * (len(job_ids) - len(failed)) / wall, 1),
        "module_seconds": _stats([t["total_seconds"] for t in timings]),
        "timed_out": timed_out, "job_attempts": attempts,
        # More than one module for a document means a job ran twice to the end.
        "modules_created": len(rows), "documents_with_modules": len({m.document_id for m in rows}),
        "prompt_tokens": sum(s.get("prompt_tokens") or 0 for s in spans),
        "completion_tokens": sum(s.get("completion_tokens") or 0 for s in spans),
        "served_models": sorted({s.get("served_model") for s in spans if s.get("served_model")}),
        "llm_calls_per_module": round(sum(s["kind"] == "llm" for s in spans) / max(1, len(timings)), 1),
        "retrievals_per_module": round(sum(s["kind"] == "rerank" for s in spans) / max(1, len(timings)), 1),
        "rerank_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "rerank"]),
        "rerank_fallbacks": sum(bool(s.get("fallback")) for s in spans if s["kind"] == "rerank"),
        "rerank_retries": sum(s.get("retries") or 0 for s in spans if s["kind"] == "rerank"),
        "embed_query_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "embed_query"]),
        "vector_search_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "vector_search"]),
        "bm25_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "bm25"]),
        "llm_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "llm"]),
        "llm_rate_limited": sum(bool(s.get("rate_limited")) for s in spans if s["kind"] == "llm"),
        "llm_wait_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "llm_wait"]),
        "llm_backoff_seconds": _stats([s["seconds"] for s in spans if s["kind"] == "llm_backoff"]),
    }
    _append(out, row)


def chat(concurrency: int, messages: int, label: str, out: str) -> None:
    users = json.loads(USERS_FILE.read_text())

    def send(i: int) -> tuple[int, float]:
        user = users[i % len(users)]
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=300) as client, client.stream(
                    "POST", f"{BASE}/courses/{user['course_id']}/chat/stream",
                    json={"message": QUESTIONS[i % len(QUESTIONS)]},
                    headers={"Authorization": f"Bearer {user['token']}"}) as response:
                # The latency is up to the last event: the stream closes after `done` or `error`.
                for _ in response.iter_lines():
                    pass
            return response.status_code, time.perf_counter() - started
        except httpx.HTTPError:
            return 0, time.perf_counter() - started

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(send, range(messages)))
    wall = time.perf_counter() - t0
    codes: dict[str, int] = {}
    for code, _ in results:
        codes[str(code)] = codes.get(str(code), 0) + 1
    _append(out, {"label": label, "concurrency": concurrency, "messages": messages, "status_codes": codes,
                  "failed": sum(code != 200 for code, _ in results), "wall_seconds": round(wall, 1),
                  "messages_per_minute": round(60 * codes.get("200", 0) / wall, 1),
                  "latency_seconds": _stats([s for code, s in results if code == 200])})


def chat_stream(concurrency: int, messages: int, label: str, out: str, rate: float | None = None) -> None:
    """Sends messages to the stream endpoint and records the time to the first word and to the end. With `rate`,
    they arrive at that many per second whatever the system does, as readers would; otherwise all at once."""
    users = json.loads(USERS_FILE.read_text())
    gate = asyncio.Semaphore(concurrency)
    rows: list[dict] = []

    async def send(client: httpx.AsyncClient, i: int) -> None:
        if rate:
            await asyncio.sleep(i / rate)
        user = users[i % len(users)]
        row = {"status": 0, "first": None, "total": None, "ended": None}
        async with gate:
            started = time.perf_counter()
            try:
                async with client.stream("POST", f"{BASE}/courses/{user['course_id']}/chat/stream",
                                         json={"message": QUESTIONS[i % len(QUESTIONS)]},
                                         headers={"Authorization": f"Bearer {user['token']}"}) as response:
                    row["status"] = response.status_code
                    async for line in response.aiter_lines():
                        if line == "event: delta" and row["first"] is None:
                            row["first"] = time.perf_counter() - started
                        elif line in ("event: done", "event: error"):
                            row["ended"] = line.removeprefix("event: ")
                    row["total"] = time.perf_counter() - started
            except httpx.HTTPError as error:
                row["status"] = type(error).__name__
        rows.append(row)

    async def run() -> None:
        limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
        async with httpx.AsyncClient(timeout=300, limits=limits) as client:
            await asyncio.gather(*(send(client, i) for i in range(messages)))

    t0 = time.perf_counter()
    asyncio.run(run())
    wall = time.perf_counter() - t0
    done = [r for r in rows if r["ended"] == "done"]
    codes: dict[str, int] = {}
    for row in rows:
        key = str(row["status"]) if row["ended"] != "error" else "stream-error"
        codes[key] = codes.get(key, 0) + 1
    _append(out, {"label": label, "concurrency": concurrency, "rate": rate, "messages": messages, "status_codes": codes,
                  "failed": messages - len(done), "wall_seconds": round(wall, 1),
                  "messages_per_minute": round(60 * len(done) / wall, 1),
                  "first_word_seconds": _stats([r["first"] for r in done if r["first"] is not None]),
                  "latency_seconds": _stats([r["total"] for r in done])})


LTI_ISSUER = "https://lms.load.test"
LTI_CLIENT = "load-tool"
LTI_DEPLOYMENT = "load-dep"
LTI_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"


class _FakeLms:
    """Signs id_tokens with a real RSA key and serves its key set to the api, as Moodle would: the
    launch itself (state, signature, claims, account, membership, code) runs unchanged."""

    def __init__(self, port: int = 8765):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        # One key across runs: the api waits 30 s before it fetches a key set again for an unknown key.
        saved = RESULTS / "lti-load-key.pem"
        if not saved.exists():
            saved.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.jwt, self.key, self.kid = jwt, serialization.load_pem_private_key(saved.read_bytes(), None), "load-key"
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        body = json.dumps({"keys": [{**jwk, "kid": self.kid, "alg": "RS256", "use": "sig"}]}).encode()

        class Keys(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", port), Keys).serve_forever, daemon=True).start()
        self.jwks_url = f"http://{os.environ.get('HOSTNAME', 'runner')}:{port}/jwks"

    def register(self) -> None:
        # Straight into the table: the registration script only accepts https or a Moodle host.
        from app.models import LtiDeployment, LtiPlatform

        with SessionLocal() as db:
            platform = db.scalar(select(LtiPlatform).where(LtiPlatform.issuer == LTI_ISSUER))
            if platform is None:
                platform = LtiPlatform(issuer=LTI_ISSUER, client_id=LTI_CLIENT, auth_login_url=f"{LTI_ISSUER}/auth",
                                       jwks_url=self.jwks_url)
                db.add(platform)
                db.flush()
                db.add(LtiDeployment(platform_id=platform.id, deployment_id=LTI_DEPLOYMENT))
            platform.jwks_url = self.jwks_url
            db.commit()

    def id_token(self, nonce: str, sub: str, *, instructor: bool, context: str) -> str:
        now = int(time.time())
        role = "Instructor" if instructor else "Learner"
        return self.jwt.encode({
            "iss": LTI_ISSUER, "aud": LTI_CLIENT, "sub": sub, "iat": now, "exp": now + 300, "nonce": nonce,
            "name": f"Load {sub}", LTI_CLAIM + "version": "1.3.0",
            LTI_CLAIM + "message_type": "LtiResourceLinkRequest", LTI_CLAIM + "deployment_id": LTI_DEPLOYMENT,
            LTI_CLAIM + "roles": [f"http://purl.imsglobal.org/vocab/lis/v2/membership#{role}"],
            LTI_CLAIM + "context": {"id": context, "title": f"Load {context}"},
            LTI_CLAIM + "resource_link": {"id": f"link-{context}"},
        }, self.key, algorithm="RS256", headers={"kid": self.kid})


def lti_launch(launches: int, rate: float, label: str, out: str, *, one_address: bool) -> None:
    """Learners open the tool from one LMS course at `rate` a second: login, launch with a signed id_token,
    then the code traded for tokens, as the browser does. Each learner comes from an address of its own,
    unless `one_address` (a campus behind one NAT). Learners are named after LTI_COHORT (default: the
    label), so a second run with the same cohort times returning learners, whose account already exists. Straight to the api, which trusts this network's X-Forwarded-For."""
    from urllib.parse import parse_qs, urlparse

    base = os.environ.get("LTI_BASE", "http://backend:8000")
    lms = _FakeLms()
    lms.register()
    context = os.environ.get("LTI_CONTEXT", "load-course")
    cohort = os.environ.get("LTI_COHORT", label)
    rows: list[dict] = []

    async def open_tool(client: httpx.AsyncClient, i: int, *, sub: str, instructor: bool) -> dict:
        address = "10.9.0.1" if one_address else f"10.{9 + i // 62_500}.{i // 250 % 250}.{i % 250 + 1}"
        headers = {"x-forwarded-for": address}
        row: dict = {"status": None}
        started = time.perf_counter()
        try:
            login = await client.get(f"{base}/lti/login", headers=headers, params={
                "iss": LTI_ISSUER, "login_hint": sub, "client_id": LTI_CLIENT})
            if login.status_code != 302:
                return {**row, "status": f"login-{login.status_code}"}
            query = parse_qs(urlparse(login.headers["location"]).query)
            row["login"] = time.perf_counter() - started
            token = lms.id_token(query["nonce"][0], sub, instructor=instructor, context=context)
            at = time.perf_counter()
            launched = await client.post(f"{base}/lti/launch", headers=headers,
                                         data={"id_token": token, "state": query["state"][0]})
            if launched.status_code != 303:
                return {**row, "status": f"launch-{launched.status_code}"}
            row["launch"] = time.perf_counter() - at
            code = parse_qs(urlparse(launched.headers["location"]).fragment)["code"][0]
            at = time.perf_counter()
            session = await client.post(f"{base}/lti/session", headers=headers, json={"code": code})
            if session.status_code != 200:
                return {**row, "status": f"session-{session.status_code}"}
            row["session"] = time.perf_counter() - at
            row["total"] = time.perf_counter() - started
            row["status"] = "ok"
        except httpx.HTTPError as error:
            row["status"] = type(error).__name__
        return row

    async def learner(client: httpx.AsyncClient, i: int) -> None:
        await asyncio.sleep(i / rate)
        rows.append(await open_tool(client, i, sub=f"{cohort}-{i}", instructor=False))

    async def run() -> None:
        limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
        async with httpx.AsyncClient(timeout=60, limits=limits) as client:
            # The course exists only once its lecturer has opened it; learners before that are refused.
            first = await open_tool(client, 10**6, sub="load-lecturer", instructor=True)
            if first["status"] != "ok":
                sys.exit(f"lecturer launch failed: {first['status']}")
            t0 = time.perf_counter()
            await asyncio.gather(*(learner(client, i) for i in range(launches)))
            return time.perf_counter() - t0

    wall = asyncio.run(run())
    ok = [r for r in rows if r["status"] == "ok"]
    codes: dict[str, int] = {}
    for row in rows:
        codes[str(row["status"])] = codes.get(str(row["status"]), 0) + 1
    _append(out, {"label": label, "cohort": cohort, "rate": rate, "launches": launches, "one_address": one_address,
                  "status_codes": codes, "failed": launches - len(ok),
                  "wall_seconds": round(wall, 1), "launches_per_second": round(len(ok) / wall, 1),
                  "total_seconds": _stats([r["total"] for r in ok]), "login_seconds": _stats([r["login"] for r in ok]),
                  "launch_seconds": _stats([r["launch"] for r in ok]), "session_seconds": _stats([r["session"] for r in ok])})


def ack(concurrency: int, label: str, out: str) -> None:
    """Every seeded user at once, `concurrency` at a time: ask to upload a small PDF, send it (not timed:
    NFR02 excludes the transfer), complete the upload, then ask for a module, a flashcard set and a video
    from the seeded document. Each request is timed from send to answer; the work they queue is not."""
    users = json.loads(USERS_FILE.read_text())
    pdf = Path(LECTURE).read_bytes()
    times: dict[str, list[float]] = {}
    failures: dict[str, int] = {}

    def timed(client: httpx.Client, name: str, method: str, url: str, **kwargs) -> httpx.Response:
        started = time.perf_counter()
        response = client.request(method, f"{BASE}{url}", **kwargs)
        times.setdefault(name, []).append(time.perf_counter() - started)
        if response.status_code >= 300:
            failures[name] = failures.get(name, 0) + 1
            print(f"{name}: {response.status_code} {response.text[:120]}", flush=True)
        return response

    def one(user: dict) -> None:
        with httpx.Client(timeout=60, headers={"Authorization": f"Bearer {user['token']}"}) as client:
            asked = timed(client, "upload_request", "POST", "/documents/uploads", params={"course_id": user["course_id"]},
                          json={"filename": "lecture.pdf", "size": len(pdf)})
            if asked.status_code < 300:
                document_id = asked.json()["document_id"]
                target = asked.json()["upload"]
                if target["method"] == "PUT":
                    target = {**target, "url": f"{BASE}{target['url']}"}
                send_file(client, target, pdf)
                timed(client, "upload_complete", "POST", f"/documents/{document_id}/complete")
            document = {"document_id": user["document_id"]}
            timed(client, "generate_module", "POST", "/modules/generate", params=document)
            timed(client, "generate_flashcards", "POST", "/flashcard-sets", params=document)
            timed(client, "generate_video", "POST", "/videos", params=document)

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(concurrency) as pool:
        list(pool.map(one, users))
    row = {"label": label, "at": datetime.now(UTC).isoformat(), "users": len(users), "concurrency": concurrency,
           "wall_seconds": round(time.perf_counter() - t0, 1), "failures": failures,
           "requests": {name: _stats(values) for name, values in times.items()}}
    _append(out, row)
    print(json.dumps(row, indent=1))


class _Account:
    """One seeded lecturer over HTTP, signing in again when the 15-minute access token runs out."""

    def __init__(self, user: dict):
        self.user = user
        self.client = httpx.Client(base_url=BASE, timeout=60)
        self._login()

    def _login(self) -> None:
        while (r := self.client.post("/auth/login", json={"email": self.user["email"],
                                                           "password": self.user["password"]})).status_code == 429:
            time.sleep(7)
        r.raise_for_status()
        self.client.headers["Authorization"] = "Bearer " + r.json()["access_token"]

    def call(self, method: str, url: str, **kwargs) -> httpx.Response:
        for _ in range(30):
            try:
                r = self.client.request(method, url, **kwargs)
            except httpx.TransportError:
                time.sleep(3)
                continue
            if r.status_code == 401:
                self._login()
            elif r.status_code >= 500 and method == "GET":
                time.sleep(3)
            else:
                return r
        r.raise_for_status()
        return r


POLL_SECONDS = 2


def _wait_job(account: _Account, job_id: str, submitted: float, t0: float) -> dict:
    """Polls a job until it ends. `started` is the first poll that saw it running, so it is late by up
    to POLL_SECONDS; the queue keeps no start time of its own (locked_at moves with the heartbeat)."""
    started = None
    while True:
        job = account.call("GET", f"/modules/jobs/{job_id}").json()
        now = time.perf_counter()
        if started is None and job["status"] != "queued":
            started = now
        if job["status"] in ("done", "failed"):
            started = started or now
            return {"status": job["status"], "attempts": job["attempts"], "error": (job.get("last_error") or "")[:200],
                    "submitted": round(submitted - t0, 1), "wait": round(started - submitted, 1),
                    "run": round(now - started, 1), "total": round(now - submitted, 1)}
        time.sleep(POLL_SECONDS)


def media_http(count: int, label: str, out: str, skip: int = 0) -> None:
    """`count` seeded lecturers at once, each asking for a module, a flashcard set and a video of their
    document, then drawing the video's pictures and rendering it, as one lecturer would in the editor.
    Times each job from request to end: waiting in the queue, then running. Real models, real cost."""
    # `skip`: each account may generate three items a day, so a second run takes the next accounts.
    users = json.loads(USERS_FILE.read_text())[skip:skip + count]
    if len(users) < count:
        raise SystemExit(f"only {len(users)} seeded users")
    accounts = [_Account(u) for u in users]
    rows: list[dict] = []
    t0 = time.perf_counter()

    def timed_post(account: _Account, url: str, **kwargs) -> tuple[dict, float, float]:
        sent = time.perf_counter()
        r = account.call("POST", url, **kwargs)
        if r.status_code >= 300:
            raise RuntimeError(f"POST {url}: {r.status_code} {r.text[:200]}")
        return r.json(), sent, time.perf_counter() - sent

    def module(account: _Account) -> dict:
        body, sent, ack = timed_post(account, "/modules/generate", params={"document_id": account.user["document_id"]},
                                     json={"output_language": "vi"})
        return {"ack": round(ack, 2), **_wait_job(account, body["job_id"], sent, t0)}

    def flashcards(account: _Account) -> dict:
        body, sent, ack = timed_post(account, "/flashcard-sets", params={"document_id": account.user["document_id"]},
                                     json={"output_language": "vi"})
        row = {"ack": round(ack, 2), **_wait_job(account, body["job_id"], sent, t0)}
        row["cards"] = len(account.call("GET", f"/flashcard-sets/{body['id']}").json().get("cards") or [])
        return row

    def video(account: _Account) -> dict:
        body, sent, ack = timed_post(account, "/videos", params={"document_id": account.user["document_id"]},
                                     json={"output_language": "vi"})
        stages = {"script": {"ack": round(ack, 2), **_wait_job(account, body["job_id"], sent, t0)}}
        if stages["script"]["status"] != "done":
            return stages
        detail = account.call("GET", f"/videos/{body['id']}").json()
        stages["scenes"] = len(detail["scenes"])
        if any(s["kind"] == "illustration" and (s.get("image_prompt") or "").strip() for s in detail["scenes"]):
            drawn, sent, ack = timed_post(account, f"/videos/{body['id']}/illustrations")
            stages["images"] = {"ack": round(ack, 2), "pictures": len(drawn["scene_indexes"]),
                                **_wait_job(account, drawn["job_id"], sent, t0)}
            if stages["images"]["status"] != "done":
                return stages
        rendered, sent, ack = timed_post(account, f"/videos/{body['id']}/render", json={"confirmed": True})
        stages["render"] = {"ack": round(ack, 2), **_wait_job(account, rendered["job_id"], sent, t0)}
        stages["duration_seconds"] = account.call("GET", f"/videos/{body['id']}").json().get("duration_seconds")
        return stages

    def one(account: _Account) -> None:
        row: dict = {"email": account.user["email"]}
        # The three requests go together, as a lecturer clicking through the menu would send them.
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            futures = {name: pool.submit(fn, account) for name, fn in
                       (("module", module), ("flashcards", flashcards), ("video", video))}
            for name, future in futures.items():
                try:
                    row[name] = future.result()
                except (httpx.HTTPError, RuntimeError, KeyError) as error:  # a refused request is a result too
                    row[name] = {"status": "error", "error": str(error)[:300]}
        rows.append(row)
        print(f"[{time.perf_counter() - t0:6.0f}s] {account.user['email']} done", flush=True)

    started_at = datetime.now(UTC).isoformat()
    with concurrent.futures.ThreadPoolExecutor(count) as pool:
        list(pool.map(one, accounts))

    def stage(path: tuple[str, ...]) -> dict:
        found = []
        for r in rows:
            item = r
            for key in path:
                item = item.get(key) if isinstance(item, dict) else None
            if isinstance(item, dict) and "total" in item:
                found.append(item)
        done = [s for s in found if s["status"] == "done"]
        return {"n": len(found), "done": len(done), "failed": len(found) - len(done),
                "errors": sorted({s.get("error", "") for s in found if s["status"] != "done"}),
                **{k: _stats([s[k] for s in done]) for k in ("wait", "run", "total")},
                "ack": _stats([s["ack"] for s in found if "ack" in s])}

    summary = {"label": label, "started_at": started_at, "ended_at": datetime.now(UTC).isoformat(),
               "lecturers": count, "wall_seconds": round(time.perf_counter() - t0, 1), "poll_seconds": POLL_SECONDS,
               "stages": {name: stage(path) for name, path in (
                   ("module", ("module",)), ("flashcards", ("flashcards",)), ("video_script", ("video", "script")),
                   ("video_images", ("video", "images")), ("video_render", ("video", "render")))},
               "rows": rows}
    _append(out, summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1, ensure_ascii=False))


def check(out: str, token_cap: int) -> None:
    target = RESULTS / out
    if not target.exists():
        sys.exit("the run wrote no result")
    rows = json.loads(target.read_text())
    last = rows[-1]
    # A chat message is estimated, since the API does not report its tokens: two calls of about 5,000 tokens.
    tokens = sum(r.get("prompt_tokens", 0) + r.get("completion_tokens", 0) + r.get("messages", 0) * 10_000 for r in rows)
    print(f"{last['label']}: failed {last.get('failed')}, tokens so far {tokens:,}")
    if tokens > token_cap:
        sys.exit("token cap reached")
    errors = "; ".join(last.get("errors", []))
    # Rate limits under load are a result to record, so only a run that cannot succeed stops the series.
    if re.search(r"credit|billing|insufficient|authentication|invalid.*api.?key", errors, re.IGNORECASE):
        sys.exit("BILLING " + errors[:400])
    if last.get("failed", 0) >= (last.get("modules") or last.get("messages")):
        sys.exit("every item in this run failed: " + errors[:400])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["seed", "seed-http", "login-http", "generate", "chat", "chat-stream", "ack", "media-http", "lti-launch", "check"])
    parser.add_argument("--users", type=int, default=40)
    parser.add_argument("--modules", type=int, default=8)
    parser.add_argument("--label", default="run")
    parser.add_argument("--out", default="generation.json")
    parser.add_argument("--max-seconds", type=int)
    parser.add_argument("--concurrency", type=int, default=25)
    parser.add_argument("--messages", type=int, default=50)
    parser.add_argument("--rate", type=float)
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--token-cap", type=int, default=30_000_000)
    parser.add_argument("--one-address", action="store_true")
    args = parser.parse_args()
    if args.step == "seed":
        seed(args.users)
    elif args.step == "seed-http":
        seed_http(args.users)
    elif args.step == "login-http":
        login_http()
    elif args.step == "generate":
        generate(args.modules, args.label, args.out, args.max_seconds)
    elif args.step == "chat":
        chat(args.concurrency, args.messages, args.label, args.out)
    elif args.step == "ack":
        ack(args.concurrency, args.label, args.out)
    elif args.step == "media-http":
        media_http(args.users, args.label, args.out, args.skip)
    elif args.step == "chat-stream":
        chat_stream(args.concurrency, args.messages, args.label, args.out, args.rate)
    elif args.step == "lti-launch":
        lti_launch(args.messages, args.rate or 10, args.label, args.out,
                   one_address=args.one_address)
    else:
        check(args.out, args.token_cap)


if __name__ == "__main__":
    main()
