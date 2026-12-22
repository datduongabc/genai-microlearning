"""Checks smoke_ai.py against a small fake of the API: python3 infra/scripts/smoke_ai_test.py"""

import json
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import smoke_ai


class Fake(BaseHTTPRequestHandler):
    status, answer, cited, chat_event, seen, page = "embedded", "Phòng {number}.", True, "done", [], b""

    def log_message(self, *args):
        pass

    def _reply(self, body=None, code=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        cls = type(self)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        cls.seen.append((self.command, self.path, self.headers.get("Authorization")))
        if self.path == "/api/auth/login":
            ok = json.loads(body)["password"] == "right"
            self._reply({"access_token": "t"} if ok else {"detail": "wrong"}, 200 if ok else 401)
        elif self.path == "/api/courses":
            self._reply({"id": "c1"}, 201)
        elif self.path.startswith("/api/documents/uploads"):
            self._reply({"document_id": "d1", "upload": {
                "method": "POST", "url": f"http://127.0.0.1:{self.server.server_port}/bucket", "fields": {"key": "k"}}})
        elif self.path == "/bucket":
            cls.page = body
            self._reply(b"", 204)
        elif self.path.startswith("/api/documents?"):
            self._reply([{"status": cls.status}])
        elif self.path.endswith("/chat/stream"):
            number = re.search(r"số phòng là (\d+)", cls.page.decode()).group(1)
            data = {"content": cls.answer.format(number=number), "citations": [{}] if cls.cited else [], "detail": "hỏng"}
            events = f": ping\n\nevent: delta\ndata: {{}}\n\nevent: {cls.chat_event}\ndata: {json.dumps(data)}\n\n"
            self._reply(events.encode())
        else:
            self._reply({})

    do_GET = do_POST = do_PUT = do_DELETE = _handle


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.fake = type("Case", (Fake,), {"seen": []})
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def check(self, password="right"):
        smoke_ai.check(self.url, "a@b.c", password, document_seconds=0)

    def fails(self, words, **kwargs):
        with self.assertRaisesRegex(smoke_ai.Failed, words):
            self.check(**kwargs)

    def test_passes_and_deletes_its_course_and_sends_s3_no_token(self):
        self.check()
        self.assertEqual(self.fake.seen[-1][:2], ("DELETE", "/api/courses/c1"))
        self.assertIn(("POST", "/bucket", None), self.fake.seen)

    def test_a_wrong_password_is_named(self):
        self.fails("sign in: HTTP 401", password="wrong")

    def test_an_answer_without_the_number_or_a_citation_fails_and_still_cleans_up(self):
        self.fake.answer = "Tài liệu không nêu."
        self.fails("does not hold the number")
        self.assertEqual(self.fake.seen[-1][0], "DELETE")
        self.fake.answer, self.fake.cited = "Phòng {number}.", False
        self.fails("cites no passage")

    def test_a_failed_stream_document_or_worker_is_named(self):
        self.fake.chat_event = "error"
        self.fails("could not answer: hỏng")
        self.fake.status = "failed"
        self.fails("could not process")
        self.fake.status = "uploaded"
        self.fails("is a worker running")


if __name__ == "__main__":
    unittest.main()
