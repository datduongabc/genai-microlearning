"""Xuất hội thoại hỏi đáp để phân tích, đã bỏ tên và email, đúng như trang "Dữ liệu của bạn" đã hứa với sinh viên.

    umask 077
    ./devops/scripts/compose.sh run --rm -T -e PYTHONPATH=. migrate \\
        uv run python scripts/export_chat.py > ~/chat.jsonl

Mỗi dòng là một tin nhắn. `reader` là số ngẫu nhiên của lần xuất này: đủ để biết các câu hỏi của cùng một người,
không đủ để biết đó là ai, và không nối được hai lần xuất với nhau. Chỉ ghi ngày, không ghi giờ và không ghi mã
trong database, vì các thứ đó tra ngược lại được người hỏi.

Trong nội dung, script che số điện thoại, email, mật khẩu, khóa, và họ tên hay phần đầu email của mọi tài khoản.
Nó không nhận ra tên gọi một chữ, biệt danh hay tên người không có tài khoản: đọc lại trước khi đưa cho ai ngoài
nhóm, và không để tệp vào repo vì repo công khai.

Cần vai trò chủ database (dịch vụ migrate): vai trò của api chỉ thấy hội thoại của chính người đang đăng nhập."""

import json
import random
import re
import sys
import unicodedata
from collections.abc import Iterable, Iterator

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.ingestion.redaction import EMAIL, redact
from app.models import ChatMessage, ChatSession, Course, User

NAME = "[đã che tên]"
# Tên ngắn hơn thế trùng với chữ thường gặp ("an", "admin"), che chúng sẽ làm hỏng nội dung.
MIN_LOCAL_PART = 6
# Liệt kê từng trường: một trường thêm vào trace sau này không tự lọt ra ngoài.
TRACE_FIELDS = ("route", "prompt_version", "top_score", "seconds", "condense", "answer")


def _any_of(values: Iterable[str]) -> re.Pattern | None:
    # Dài trước, để "Nguyễn Văn An Bình" không chỉ bị che phần "Nguyễn Văn An".
    parts = sorted({r"\s+".join(map(re.escape, v.split())) for v in values}, key=len, reverse=True)
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)", re.IGNORECASE) if parts else None


class Mask:
    def __init__(self, people: Iterable[tuple[str, str]]):
        people = [(unicodedata.normalize("NFC", name), email) for name, email in people]
        self.names = _any_of(name for name, _ in people if len(name.split()) > 1)
        local_parts = (email.split("@")[0] for _, email in people)
        self.local_parts = _any_of(part for part in local_parts if len(part) >= MIN_LOCAL_PART)

    def __call__(self, text: str | None) -> str | None:
        if text is None:
            return None
        text = redact(unicodedata.normalize("NFC", text))[0]
        if self.names:
            text = self.names.sub(NAME, text)
        return self.local_parts.sub(EMAIL, text) if self.local_parts else text


def export(db: Session) -> Iterator[dict]:
    mask = Mask(db.query(User.name, User.email))
    # Hội thoại sửa bài học (module_id) là việc soạn bài của giảng viên, không phải hỏi đáp.
    asked = db.query(ChatSession.user_id).filter(ChatSession.module_id.is_(None)).distinct()
    readers = [user_id for (user_id,) in asked]
    random.SystemRandom().shuffle(readers)
    number = {user_id: i for i, user_id in enumerate(readers, 1)}
    conversations: dict = {}
    rows = (
        db.query(ChatMessage, ChatSession.user_id, Course.name)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .join(Course, ChatSession.course_id == Course.id)
        .filter(ChatSession.module_id.is_(None))
        .order_by(ChatSession.created_at, ChatSession.id, ChatMessage.created_at, ChatMessage.id)
    )
    for message, user_id, course in rows.yield_per(500):
        trace = message.trace or {}
        yield {
            "reader": number[user_id],
            "conversation": conversations.setdefault(message.session_id, len(conversations) + 1),
            "course": mask(course),
            "date": message.created_at.date().isoformat(),
            "role": message.role.value,
            "content": mask(message.content),
            "sources": [mask(c.get("source_ref")) for c in message.citations or []],
            "opened_sources": len(message.opened_citations or []),
            "feedback": message.feedback,
            "feedback_note": mask(message.feedback_note),
            "wrong_citations": message.feedback_citations or [],
            "rewritten_question": mask(trace.get("rewritten")),
            "trace": {name: trace[name] for name in TRACE_FIELDS if name in trace},
        }


def main() -> None:
    count = 0
    with SessionLocal() as db:
        for row in export(db):
            print(json.dumps(row, ensure_ascii=False))
            count += 1
    # Không ghi vào stdout, vì đó là tệp dữ liệu.
    print(f"Đã xuất {count} tin nhắn. Hãy đọc lại trước khi chia sẻ: tên gọi một chữ và biệt danh không được che.",
          file=sys.stderr)


if __name__ == "__main__":
    main()
