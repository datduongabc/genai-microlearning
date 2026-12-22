#!/usr/bin/env python3
"""Asks a deployed system a question only its own document answers, the way a lecturer would.

    SMOKE_EMAIL=... SMOKE_PASSWORD=... python3 infra/scripts/smoke_ai.py https://dxxxx.cloudfront.net

/api/ready only checks the database, so a wrong AI key or a gateway nobody can reach passes it. This
signs in, makes a course, uploads a one-page document holding a random number, waits for it to be
processed, asks the chat for the number, and expects it back with a citation. That goes through the
load balancer, the file store, the worker, the gateway, the embedding model and the chat model. The
course is deleted at the end, whatever happened. Costs one short answer, well under a cent.

The number is new each time, so neither the chat's answer cache nor the model's own knowledge can
pass the check. Only the standard library is used.
"""

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DOCUMENT_SECONDS = 300
ANSWER_SECONDS = 120


class Failed(Exception):
    pass


def _open(step: str, request: urllib.request.Request, timeout: float = 60):
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        with error:
            raise Failed(f"{step}: HTTP {error.code} {error.read(300).decode(errors='replace')}") from None
    except OSError as error:
        raise Failed(f"{step}: {error}") from None


class Client:
    def __init__(self, url: str):
        self.api = url.rstrip("/") + "/api"
        self.token = ""

    def request(self, method: str, path: str, body: object = None, *, raw: bytes | None = None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if raw is not None:
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            raw, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        return urllib.request.Request(self.api + path, data=raw, headers=headers, method=method)

    def call(self, step: str, method: str, path: str, body: object = None, *, raw: bytes | None = None):
        with _open(step, self.request(method, path, body, raw=raw)) as response:
            text = response.read()
        return json.loads(text) if text else None


def _send(client: Client, target: dict, content: bytes) -> None:
    if target["method"] == "PUT":
        client.call("send the document", "PUT", target["url"], raw=content)
        return
    # The browser's form POST to S3. No Authorization header, which S3 would reject; the file goes last.
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in target["fields"].items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="smoke.html"\r\n'
                 f"Content-Type: text/html\r\n\r\n".encode() + content + f"\r\n--{boundary}--\r\n".encode())
    with _open("send the document to S3", urllib.request.Request(
        target["url"], data=b"".join(parts), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )):
        pass


def _wait_until_searchable(client: Client, course: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        documents = client.call("read the document's status", "GET", f"/documents?course_id={course}")
        status = documents[0]["status"] if documents else "missing"
        if status == "embedded":
            return
        if status == "failed":
            raise Failed("the worker could not process the document; its log says why")
        if time.monotonic() > deadline:
            raise Failed(f"the document is still '{status}' after {seconds:.0f} s: is a worker running?")
        time.sleep(2)


def _ask(client: Client, course: str, question: str) -> dict:
    deadline = time.monotonic() + ANSWER_SECONDS
    event = ""
    request = client.request("POST", f"/courses/{course}/chat/stream", {"message": question})
    with _open("ask the chat", request) as stream:
        try:
            for line in stream:
                text = line.decode().rstrip("\n")
                if text.startswith("event: "):
                    event = text[len("event: "):]
                elif text.startswith("data: ") and event in ("done", "error"):
                    data = json.loads(text[len("data: "):])
                    if event == "error":
                        raise Failed(f"the chat could not answer: {data.get('detail')} (see the api's log)")
                    return data
                if time.monotonic() > deadline:
                    break
        except OSError as error:
            raise Failed(f"the chat stopped answering: {error}") from None
    raise Failed(f"the chat gave no complete answer in {ANSWER_SECONDS} s")


def check(url: str, email: str, password: str, document_seconds: float = DOCUMENT_SECONDS) -> None:
    client = Client(url)
    client.token = client.call("sign in", "POST", "/auth/login", {"email": email, "password": password})["access_token"]
    course = client.call("make a course", "POST", "/courses", {"name": "Kiểm tra sau deploy"})["id"]
    try:
        number = str(secrets.randbelow(9000) + 1000)
        page = (
            "<!doctype html><html lang='vi'><head><meta charset='utf-8'><title>Nội quy phòng thực hành</title></head>"
            "<body><h1>Nội quy phòng thực hành</h1>"
            f"<p>Phòng thực hành Mạng máy tính có số phòng là {number}. Sinh viên đến trước giờ học mười phút, "
            "ký tên vào sổ và tắt máy khi ra về.</p></body></html>"
        ).encode()
        started = client.call("start the upload", "POST", f"/documents/uploads?course_id={course}",
                              {"filename": "smoke.html", "size": len(page)})
        _send(client, started["upload"], page)
        client.call("finish the upload", "POST", f"/documents/{started['document_id']}/complete")
        _wait_until_searchable(client, course, document_seconds)
        answer = _ask(client, course, "Phòng thực hành Mạng máy tính có số phòng là bao nhiêu?")
        if number not in answer["content"]:
            raise Failed(f"the answer does not hold the number {number} from the document: {answer['content'][:300]!r}")
        if not answer["citations"]:
            raise Failed("the answer cites no passage")
    finally:
        try:
            client.call("delete the course", "DELETE", f"/courses/{course}")
        except Failed as error:
            print(f"Left behind the course 'Kiểm tra sau deploy' of {email}: {error}", file=sys.stderr)


def main() -> None:
    if len(sys.argv) != 2 or urllib.parse.urlsplit(sys.argv[1]).scheme not in ("http", "https"):
        sys.exit("Usage: SMOKE_EMAIL=... SMOKE_PASSWORD=... smoke_ai.py https://address")
    email, password = os.environ.get("SMOKE_EMAIL"), os.environ.get("SMOKE_PASSWORD")
    if not email or not password:
        sys.exit("Set SMOKE_EMAIL and SMOKE_PASSWORD.")
    started = time.monotonic()
    try:
        check(sys.argv[1], email, password)
    except Failed as error:
        sys.exit(f"AI check failed: {error}")
    print(f"== The chat answered from a new document, with a citation, in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
