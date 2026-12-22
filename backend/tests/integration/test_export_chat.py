"""The privacy page promises that names and emails are taken out before anyone analyses the chat."""

import json
import unicodedata
import uuid
from collections import Counter

import pytest

from app.db import SessionLocal
from app.models import ChatMessage, ChatRole, ChatSession, Course, Document, DocumentStatus, Module, User
from scripts.export_chat import NAME, Mask, export


@pytest.fixture
def chat():
    tag = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        students = [User(email=f"student{i}.{tag}@example.com", name=name, hashed_password="x")
                    for i, name in enumerate(["Trần Thị Bích Ngọc", "Lê Hoàng Phúc"])]
        db.add_all(students)
        db.flush()
        course = Course(name=f"Export {tag}", owner_id=students[0].id)
        db.add(course)
        db.flush()
        document = Document(course_id=course.id, filename="a.pdf", status=DocumentStatus.embedded)
        db.add(document)
        db.flush()
        module = Module(course_id=course.id, document_id=document.id, title="M")
        db.add(module)
        db.flush()
        for student, about in [(students[0], None), (students[1], None), (students[0], None), (students[0], module.id)]:
            session = ChatSession(course_id=course.id, user_id=student.id, module_id=about, title=student.name)
            db.add(session)
            db.flush()
            db.add(ChatMessage(
                session_id=session.id, role=ChatRole.user,
                content=f"Em là trần thị  bích ngọc, {student.email}, tài khoản student1.{tag}. Heap là gì?",
                feedback_note=f"gửi {student.name}", citations=[{"chunk_id": str(uuid.uuid4()), "source_ref": "Trang 2"}],
                trace={"route": "answered", "rewritten": f"{student.name} hỏi heap là gì", "user_id": str(student.id)}))
        db.commit()
        ids = {"course": course.id, "name": course.name, "tag": tag, "users": [s.id for s in students]}
    yield ids
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == ids["course"]).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_(ids["users"])).delete(synchronize_session=False)
        db.commit()


def test_an_export_says_what_was_asked_and_not_by_whom(chat):
    with SessionLocal() as db:
        rows = [row for row in export(db) if row["course"] == chat["name"]]
        stored = [str(id_) for (id_,) in db.query(ChatSession.id).filter(ChatSession.course_id == chat["course"])]

    assert len(rows) == 3, "a lecturer's conversation about a module is not a question"
    # In any order: the three conversations were made at the same moment.
    assert sorted(Counter(row["reader"] for row in rows).values()) == [1, 2]
    assert len({row["conversation"] for row in rows}) == 3
    text = json.dumps(rows, ensure_ascii=False).casefold()
    for secret in ["bích ngọc", "hoàng phúc", "@example.com", f"student1.{chat['tag']}", *map(str, chat["users"]), *stored]:
        assert secret not in text
    assert rows[0]["content"].endswith("Heap là gì?")
    assert (rows[0]["sources"], rows[0]["trace"]) == (["Trang 2"], {"route": "answered"})


@pytest.mark.parametrize("text", ["An toàn bộ nhớ là gì?", "admin là gì?", "Nguyễn Văn Anh là ai?"])
def test_a_short_name_does_not_damage_other_words(text):
    assert Mask([("An", "an@example.com"), ("Admin", "admin@example.com"), ("Nguyễn Văn An", "x@example.com")])(text) == text


def test_a_name_typed_with_separate_accents_is_masked_too():
    typed = unicodedata.normalize("NFD", "Tôi là Nguyễn Văn An.")
    assert Mask([("Nguyễn Văn An", "x@example.com")])(typed) == f"Tôi là {NAME}."
