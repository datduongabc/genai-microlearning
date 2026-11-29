"""Item 6 of the 2026-11-28 measurements: one flashcard set and one video script per subject, from the first
document (name order) of each "Đo" course the five-subject run made, then pictures and a render for two videos.
Through the HTTP API as that run's lecturer, with the default model. Run inside the backend container:

    docker exec -i -e USER_ID=... -e DOCS=... do-an-backend /app/.venv/bin/python - < media_run.py > out.jsonl
"""
import json, os, time, urllib.error, urllib.request
from app.auth.security import create_access_token

BASE = "http://localhost:8000"
RENDER = ("calculus 1", "operating-system")
# Read on the host with the owner's role (the API and worker roles cannot list users):
# USER_ID, and DOCS = {subject: [document_id, filename]} of the first document per course.
firsts = json.loads(os.environ["DOCS"])
token = create_access_token(os.environ["USER_ID"])


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "detail": e.read().decode()[:300]}


def emit(**row):
    print(json.dumps(row, ensure_ascii=False), flush=True)


def until(path, done):
    while True:
        d = call("GET", path)
        if done(d):
            return d
        time.sleep(5)


videos = {}
for subject, (doc_id, filename) in firsts.items():
    for kind, path in (("flashcards", "/flashcard-sets"), ("video", "/videos")):
        t0 = time.time()
        made = call("POST", f"{path}?document_id={doc_id}", {"output_language": "vi"})
        if "id" not in made:
            emit(event=kind, subject=subject, file=filename, error=made); continue
        d = until(f"{path}/{made['id']}", lambda d: d.get("status") != "generating")
        items = d.get("cards") or d.get("scenes") or []
        emit(event=kind, subject=subject, file=filename, id=made["id"], status=d.get("status"),
             seconds=round(time.time() - t0, 1), items=len(items), error=d.get("error"),
             estimated_seconds=d.get("estimated_seconds"), cost=d.get("cost"), flags=sum(len(i.get("flags") or []) for i in items))
        if kind == "video":
            videos[subject] = made["id"]

for subject in RENDER:
    vid = videos.get(subject)
    if not vid:
        continue
    for step, path in (("images", f"/videos/{vid}/illustrations"), ("render", f"/videos/{vid}/render")):
        t0 = time.time()
        r = call("POST", path, {} if step == "images" else None)
        if "http_error" in r:
            emit(event=step, subject=subject, id=vid, error=r); continue
        d = until(f"/videos/{vid}", lambda d: d.get("job") is None or d["job"]["status"] in ("failed", "succeeded", "done"))
        emit(event=step, subject=subject, id=vid, status=d.get("status"), seconds=round(time.time() - t0, 1),
             error=d.get("error"), duration_seconds=d.get("duration_seconds"), problems=d.get("render_problems"), cost=d.get("cost"))
