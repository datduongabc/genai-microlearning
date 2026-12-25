"""Publishing a module to Moodle: the content goes in as a Book of short chapters (learning
objective, content, one chapter per slide, example), then the practice quiz, then the quiz.
The explanation is not in the Book, where it would give the answer away before the quiz: it is
the feedback the learner sees after answering. Moodle itself is replaced by a recorder, so the
tests read what would have been sent to it."""

import random
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import httpx
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from app.auth.security import create_access_token
from app.db import SessionLocal, request_engine
from app.main import app
from app.models import (
    ComponentType,
    Course,
    Document,
    Evaluation,
    Module,
    ModuleComponent,
    PublishedQuestion,
    Question,
    User,
)
from app.moodle import client as moodle_client

client = TestClient(app)
REAL_CREATE_BOOK = moodle_client.create_book

EXPLANATION = "Vì sao B đúng và ba phương án còn lại sai: EXPLANATION-MARKER."
EXPLANATION_2 = "Lời giải của câu thứ hai: EXPLANATION-2-MARKER."
QUIZ_STEM = "Encapsulation là gì? QUIZ-STEM-MARKER"
QUIZ_STEM_2 = "Vì sao dùng private? QUIZ-STEM-2-MARKER"


@pytest.fixture
def moodle(monkeypatch):
    """Records every request the backend makes of Moodle, in order."""
    calls: list[tuple[str, dict]] = []
    # Like the plugin's receipts: a Practice or Quiz goes to the section of the Book request it names.
    book_sections: dict[tuple[int, str], int] = {}

    def create_book(course_id, name, chapters, section_id, *, actor_user_id, request_id, acknowledged_cmids):
        book_sections.setdefault((course_id, request_id), section_id)
        if not acknowledged_cmids:
            calls.append(("book", {
                "course_id": course_id, "name": name, "chapters": chapters,
                "section": section_id, "actor_user_id": actor_user_id,
            }))
        return 101

    def create_quiz(course_id, name, questions, behaviour="deferredfeedback", *, actor_user_id, request_id, book_request_id):
        calls.append(("quiz", {
            "course_id": course_id, "name": name, "questions": questions,
            "section": book_sections[(course_id, book_request_id)],
            "behaviour": behaviour, "actor_user_id": actor_user_id,
        }))
        return 200 + len(calls)

    monkeypatch.setattr(moodle_client, "create_book", create_book)
    monkeypatch.setattr(moodle_client, "create_quiz", create_quiz)
    return calls


class Published:
    """A module in a course that is linked to Moodle, and the way to publish it."""

    def __init__(self):
        suffix = uuid.uuid4().hex[:8]
        self.moodle_course_id = random.randint(10**6, 10**9)
        db = SessionLocal()
        try:
            user = User(email=f"book-{suffix}@example.com", name="T", hashed_password="x", is_admin=False, moodle_user_id=random.randint(10**6, 10**9))
            db.add(user)
            db.flush()
            course = Course(name=f"Course {suffix}", owner_id=user.id, moodle_course_id=self.moodle_course_id)
            db.add(course)
            db.flush()
            document = Document(course_id=course.id, filename="x.pdf")
            db.add(document)
            db.flush()
            self.user_id, self.course_id, self.document_id = user.id, course.id, document.id
            db.commit()
        finally:
            db.close()
        self.headers = {"Authorization": f"Bearer {create_access_token(self.user_id)}"}

    def module(self, *, components=(), **fields) -> uuid.UUID:
        db = SessionLocal()
        try:
            module = Module(document_id=self.document_id, course_id=self.course_id, title="Encapsulation", **fields)
            db.add(module)
            db.flush()
            for type_, content, questions in components:
                component = ModuleComponent(module_id=module.id, type=type_, content=content)
                db.add(component)
                db.flush()
                for position, (stem, explanation) in enumerate(questions):
                    db.add(Question(
                        component_id=component.id, position=position, stem=stem,
                        choices={"options": ["A", "B", "C", "D"]}, answer_key="1", explanation=explanation,
                    ))
            db.commit()
            return module.id
        finally:
            db.close()

    def publish(self, module_id, section_id=None, **extra):
        return client.post(
            f"/modules/{module_id}/publish-to-moodle", json={"section_id": section_id, **extra}, headers=self.headers
        )

    def cleanup(self):
        db = SessionLocal()
        try:
            db.query(Course).filter(Course.id == self.course_id).delete(synchronize_session=False)
            db.query(User).filter(User.id == self.user_id).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()


@pytest.fixture
def published(monkeypatch):
    p = Published()
    monkeypatch.setattr(moodle_client, "teacher_courses", lambda user_id: {
        "exists": True, "email": "teacher@example.com", "courses": [{"id": p.moodle_course_id}],
    })
    monkeypatch.setattr(moodle_client, "get_course_sections", lambda course_id: [
        {"id": section_id, "sectionnum": position, "name": f"Topic {position}"}
        for position, section_id in enumerate((50, 81, 125, 140))
    ])
    yield p
    p.cleanup()


def full_module(p: Published, **overrides) -> uuid.UUID:
    fields = {
        "learning_objective": "Sau khi hoàn thành module, người học có thể phân tích Encapsulation.",
        "bloom_level": "analyze",
        "sub_objectives": ["Mô tả cách gộp dữ liệu vào lớp", "So sánh public và private"],
        **overrides,
    }
    return p.module(
        components=[
            (ComponentType.content, {"markdown": "## Định nghĩa\n\n- Gộp dữ liệu và phương thức"}, []),
            (
                ComponentType.slides,
                {"slides": [
                    {"title": "Khái niệm", "bullets": ["Đóng gói dữ liệu", "Che giấu chi tiết"]},
                    {"title": "Lợi ích", "bullets": ["Bảo vệ toàn vẹn dữ liệu"]},
                ]},
                [],
            ),
            (ComponentType.example, {"examples": [
                {"context": "Tài khoản ngân hàng", "analysis": "Số dư là private"},
                {"context": "Hồ sơ sinh viên", "analysis": "Điểm chỉ sửa qua phương thức"},
            ]}, []),
            (
                ComponentType.quiz, {"questions": [{"passed": True, "target": "So sánh public và private"}, {"passed": True}]},
                [(QUIZ_STEM, "Giải thích ngắn của câu hỏi quiz"), (QUIZ_STEM_2, "Giải thích ngắn của câu hai")],
            ),
            (ComponentType.practice, {"questions": [{"passed": True}]},
             [("Câu luyện tập PRACTICE-STEM", "Giải thích của câu luyện tập")]),
            (ComponentType.explanation, {"items": [
                {"component": "quiz", "position": 0, "reasoning": "r", "explanation_text": EXPLANATION},
                {"component": "quiz", "position": 1, "reasoning": "r", "explanation_text": EXPLANATION_2},
            ]}, []),
        ],
        **fields,
    )


def _book(calls):
    return next(args for kind, args in calls if kind == "book")


def _quizzes(calls):
    return [args for kind, args in calls if kind == "quiz"]


def _text(html: str) -> str:
    return BeautifulSoup(html, "html.parser").get_text(" ")


def test_full_module_publish_builds_moodle_book_chapters_and_activity_cmids(published, moodle):
    response = published.publish(full_module(published), section_id=140)

    assert response.status_code == 200
    body = response.json()
    assert [kind for kind, _ in moodle] == ["book", "quiz", "quiz"]
    assert [args["name"] for _, args in moodle] == [
        "Encapsulation", "Encapsulation - Practice", "Encapsulation - Quiz",
    ]
    assert {args["course_id"] for _, args in moodle} == {published.moodle_course_id}
    assert {args["section"] for _, args in moodle} == {140}
    with SessionLocal() as db:
        assert {args["actor_user_id"] for _, args in moodle} == {db.get(User, published.user_id).moodle_user_id}
    assert body["moodle_course_id"] == published.moodle_course_id
    assert body["book_cmid"] == 101
    assert {"quiz_cmid", "practice_cmid"} <= set(body)
    assert "page_cmid" not in body

    chapters = _book(moodle)["chapters"]
    assert [c["title"] for c in chapters if c["subchapter"] == 0] == [
        "Mục tiêu học tập", "Nội dung", "Slide", "Ví dụ",
    ]
    for chapter in chapters:
        assert set(chapter) == {"title", "content", "subchapter"}
        assert chapter["title"].strip() and chapter["content"].strip()
        assert type(chapter["subchapter"]) is int

    objective = _text(chapters[0]["content"])
    for text in ("phân tích Encapsulation", "Mô tả cách gộp dữ liệu vào lớp", "So sánh public và private"):
        assert text in objective
    assert "Bloom" not in objective

    titles = [c["title"] for c in chapters]
    slide_at = titles.index("Slide")
    subchapters = chapters[slide_at + 1 : slide_at + 3]
    assert [c["title"] for c in subchapters] == ["Khái niệm", "Lợi ích"]
    assert all(c["subchapter"] == 1 for c in subchapters)
    assert "Đóng gói dữ liệu" in _text(subchapters[0]["content"])
    assert "Che giấu chi tiết" in _text(subchapters[0]["content"])
    assert "Bảo vệ toàn vẹn dữ liệu" in _text(subchapters[1]["content"])
    assert chapters[slide_at + 3]["title"] == "Ví dụ"

    by_title = {c["title"]: _text(c["content"]) for c in chapters}
    assert "Gộp dữ liệu và phương thức" in by_title["Nội dung"]
    for text in ("Tài khoản ngân hàng", "Số dư là private", "Hồ sơ sinh viên", "Điểm chỉ sửa qua phương thức"):
        assert text in by_title["Ví dụ"]


def test_question_snapshots_match_keys_sent_to_moodle_and_survive_edits(published, moodle):
    module_id = full_module(published)
    assert published.publish(module_id).status_code == 200
    keys = {q["idnumber"] for activity in _quizzes(moodle) for q in activity["questions"]}
    assert len(keys) == 3

    with SessionLocal.begin() as db:
        snapshots = db.scalars(select(PublishedQuestion).where(PublishedQuestion.module_id == module_id)).all()
        assert {snapshot.key for snapshot in snapshots} == keys
        question = next(snapshot for snapshot in snapshots if snapshot.component == "quiz" and snapshot.position == 0)
        assert question.target == "So sánh public và private"
        assert (question.stem, question.choices, question.correct_index) == (QUIZ_STEM, ["A", "B", "C", "D"], 1)
        assert question.key.split("-")[1:3] == ["quiz", "0"]
        quiz = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.quiz)
        quiz.questions[0].stem = "Edited after publishing"
        key = question.key

    with SessionLocal() as db:
        assert db.scalar(select(PublishedQuestion.stem).where(PublishedQuestion.key == key)) == QUIZ_STEM


def test_full_module_publish_routes_explanations_and_behaviours_to_quizzes_only(published, moodle):
    """Các câu của một quiz cùng được tạo trong một transaction: nếu thứ tự không được giữ bằng vị
    trí, lời giải của câu này sẽ nằm dưới câu kia."""
    published.publish(full_module(published))

    book_text = " ".join(_text(c["content"]) for c in _book(moodle)["chapters"])
    assert "EXPLANATION-MARKER" not in book_text

    quizzes = _quizzes(moodle)
    quiz = next(q for q in quizzes if q["name"].endswith("- Quiz"))
    practice = next(q for q in quizzes if q["name"].endswith("- Practice"))
    assert [q["stem"] for q in quiz["questions"]] == [QUIZ_STEM, QUIZ_STEM_2]
    assert "EXPLANATION-MARKER" in quiz["questions"][0]["explanation"]
    assert "EXPLANATION-2-MARKER" in quiz["questions"][1]["explanation"]
    assert practice["questions"][0]["explanation"] == "Giải thích của câu luyện tập"
    assert practice["questions"][0]["correct_index"] == 1
    assert {q["name"].rsplit(" - ", 1)[1]: q["behaviour"] for q in quizzes} == {
        "Practice": "immediatefeedback",
        "Quiz": "deferredfeedback",
    }


def test_a_quiz_without_a_generated_explanation_keeps_the_question_explanation(published, moodle):
    module_id = published.module(
        learning_objective="Mục tiêu",
        components=[
            (ComponentType.content, {"markdown": "Nội dung"}, []),
            (ComponentType.quiz, {"questions": [{"passed": True}]}, [("Câu hỏi", "Giải thích của chính câu hỏi")]),
        ],
    )

    published.publish(module_id)

    quiz = _quizzes(moodle)[0]
    assert quiz["questions"][0]["explanation"] == "Giải thích của chính câu hỏi"


def test_a_module_with_only_some_components_gets_only_those_chapters(published, moodle):
    module_id = published.module(
        learning_objective="Mục tiêu duy nhất", components=[(ComponentType.content, {"markdown": "Chỉ có nội dung"}, [])]
    )

    response = published.publish(module_id)

    assert response.status_code == 200
    assert [c["title"] for c in _book(moodle)["chapters"]] == ["Mục tiêu học tập", "Nội dung"]
    assert _quizzes(moodle) == []
    assert {"quiz_cmid", "practice_cmid"}.isdisjoint(response.json())


def test_a_module_with_nothing_to_publish_is_refused_before_moodle_is_asked(published, moodle):
    response = published.publish(published.module())

    assert response.status_code == 422
    assert moodle == []


@pytest.mark.parametrize(
    "hostile",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        '<a href="javascript:alert(1)" onclick="x()">link</a>',
    ],
)
def test_nothing_active_from_the_source_reaches_moodle(published, moodle, hostile):
    module_id = published.module(
        learning_objective=f"Mục tiêu {hostile}",
        sub_objectives=[f"Con {hostile}"],
        components=[
            (ComponentType.content, {"markdown": f"## Tiêu đề\n\n{hostile}\n\n- mục {hostile}"}, []),
            (ComponentType.slides, {"slides": [{"title": f"Slide {hostile}", "bullets": [f"ý {hostile}", "ý thường"]}]}, []),
            (ComponentType.example, {"examples": [{"context": f"Bối cảnh {hostile}", "analysis": f"Phân tích {hostile}"}]}, []),
            (ComponentType.quiz, {"questions": [{"passed": True}]}, [(f"Hỏi {hostile}", f"Giải thích {hostile}")]),
            (ComponentType.explanation, {"items": [
                {"component": "quiz", "position": 0, "reasoning": "r", "explanation_text": f"Đáp {hostile}"},
            ]}, []),
        ],
    )

    published.publish(module_id)

    html = [c["content"] for c in _book(moodle)["chapters"]]
    for quiz in _quizzes(moodle):
        for question in quiz["questions"]:
            html += [question["stem"], question["explanation"], *question["choices"]]
    for fragment in html:
        soup = BeautifulSoup(fragment, "html.parser")
        assert soup.find(["script", "img", "iframe"]) is None
        assert not soup.find(attrs=lambda attrs: attrs and any(k.lower().startswith("on") for k in attrs))
        assert not any(a.get("href", "").lower().startswith("javascript:") for a in soup.find_all("a"))
    for chapter in _book(moodle)["chapters"]:
        assert "<" not in chapter["title"]


def test_moodle_preserves_question_text_and_prepares_book_math_for_the_filter(published, moodle):
    stem = "Tìm cực trị khi 0<x<1 và y>0"
    explanation = "Theo S2, dùng std::vector<int>."
    content = r"Xét $x_1<x_2$ [S1][S2], \(y_1>0\) và `print('$x$ !')`; giá $5 đến $10." "\n\n$$x^2=1$$"
    module_id = published.module(
        learning_objective="LO",
        components=[
            (ComponentType.content, {"markdown": content}, []),
            (ComponentType.slides, {"slides": [{"title": "Đạo hàm", "bullets": [r"Đạo hàm của $x^2$ là $2x$"]}]}, []),
            (ComponentType.example, {"examples": [
                {"context": r"Cho $f(x)=x^2$ với x<3.", "analysis": "Bước 1: $$f'(x)=\n2x$$\nBước 2: thay x=1."},
            ]}, []),
            (ComponentType.quiz, {"questions": [{"passed": True}, {"passed": True}]}, [
                (stem, explanation),
                (r"Giới hạn của $\frac{\sin x}{x}$ khi $x<1$, giá $5 đến $10?", r"Vì $$\lim_{x\to0}=1$$."),
            ]),
        ],
    )

    assert published.publish(module_id).status_code == 200
    question, math_question = _quizzes(moodle)[0]["questions"]
    assert _text(question["stem"]) == stem
    assert _text(question["explanation"]) == "Dùng std::vector<int>."
    assert _text(math_question["stem"]) == r"Giới hạn của \(\frac{\sin x}{x}\) khi \(x<1\), giá $5 đến $10?"
    assert _text(math_question["explanation"]) == r"Vì \[\lim_{x\to0}=1\]."
    chapter = _book(moodle)["chapters"][1]["content"]
    assert "[S1]" not in chapter and "[S2]" not in chapter
    assert r"\(x_1<x_2\)" in _text(chapter)
    assert r"\(y_1>0\)" in _text(chapter)
    assert r"\[x^2=1\]" in _text(chapter)
    assert "$5 đến $10" in _text(chapter)
    assert BeautifulSoup(chapter, "html.parser").code.get_text() == "print('$x$ !')"
    # Slides and worked examples hold formulas as much as the lesson does, so they reach the filter too.
    chapters = {c["title"]: c["content"] for c in _book(moodle)["chapters"]}
    assert r"Đạo hàm của \(x^2\) là \(2x\)" in _text(chapters["Đạo hàm"])
    example = chapters["Ví dụ"]
    assert r"Cho \(f(x)=x^2\) với x<3." in _text(example)
    # A line break inside the display formula is not cut into two by a <br>.
    assert r"\[f'(x)= 2x\]" in _text(example)
    assert BeautifulSoup(example, "html.parser").h4.get_text() == "Ví dụ 1"


def test_the_book_is_named_after_the_module_and_a_tag_in_the_title_is_not_passed_on(published, moodle):
    module_id = published.module(
        learning_objective="Mục tiêu", components=[(ComponentType.content, {"markdown": "x"}, [])]
    )
    db = SessionLocal()
    try:
        db.query(Module).filter(Module.id == module_id).update({"title": "Bài <b>1</b>"})
        db.commit()
    finally:
        db.close()

    published.publish(module_id)

    assert "<" not in _book(moodle)["name"]
    assert "Bài" in _book(moodle)["name"]


def test_a_moodle_failure_is_reported_as_a_bad_gateway(published, monkeypatch):
    def failing_book(*args, **kwargs):
        raise moodle_client.MoodleError("local_lms_bridge_create_book: no such course")

    monkeypatch.setattr(moodle_client, "create_book", failing_book)

    response = published.publish(full_module(published))

    assert response.status_code == 502


def test_a_failure_after_the_book_says_what_was_already_created(published, moodle, monkeypatch):
    """A retry would add a second Book: the lecturer must know which activities already exist."""
    def failing_quiz(*args, **kwargs):
        raise httpx.ReadTimeout("quiz save took too long")

    monkeypatch.setattr(moodle_client, "create_quiz", failing_quiz)

    response = published.publish(full_module(published))

    assert response.status_code == 502
    assert "Book (cmid 101)" in response.json()["detail"]
    assert response.json()["detail"].startswith(UNREACHABLE)


def test_a_published_module_is_published_again_only_when_the_lecturer_confirms(published, moodle):
    module_id = full_module(published)
    assert client.get(f"/modules/{module_id}", headers=published.headers).json()["moodle_published_at"] is None
    assert published.publish(module_id).status_code == 200
    assert client.get(f"/modules/{module_id}", headers=published.headers).json()["moodle_published_at"] is not None
    sent = len(moodle)

    again = published.publish(module_id)
    assert again.status_code == 409
    assert len(moodle) == sent

    assert published.publish(module_id, republish=True).status_code == 200
    assert len(moodle) == 2 * sent


def test_a_retry_after_a_partial_publish_creates_only_the_missing_activities(published, moodle, monkeypatch):
    working_quiz = moodle_client.create_quiz
    monkeypatch.setattr(moodle_client, "create_quiz", lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))
    module_id = full_module(published)
    assert published.publish(module_id).status_code == 502
    books = [call for call in moodle if call[0] == "book"]

    monkeypatch.setattr(moodle_client, "create_quiz", working_quiz)
    retry = published.publish(module_id)

    assert retry.status_code == 200
    assert retry.json()["book_cmid"] == 101 and {"practice_cmid", "quiz_cmid"} <= set(retry.json())
    assert [call for call in moodle if call[0] == "book"] == books  # no second Book
    assert published.publish(module_id).status_code == 409  # now it is published


def _idle_in_transaction() -> int:
    with SessionLocal() as db:
        return db.scalar(sql("SELECT count(*) FROM pg_stat_activity WHERE usename = 'app_runtime' "
                             "AND state = 'idle in transaction' AND datname = current_database()"))


def test_a_publish_holds_no_connection_while_it_waits_on_moodle(published, moodle, monkeypatch):
    held = {}

    def watch(name):
        real = getattr(moodle_client, name)

        def watched(*args, **kwargs):
            held.setdefault(name, []).append((request_engine.pool.checkedout(), _idle_in_transaction()))
            return real(*args, **kwargs)

        monkeypatch.setattr(moodle_client, name, watched)

    for name in ("teacher_courses", "get_course_sections", "create_book", "create_quiz"):
        watch(name)
    assert published.publish(full_module(published)).status_code == 200
    assert held == {"teacher_courses": [(0, 0)], "get_course_sections": [(0, 0)], "create_book": [(0, 0)],
                    "create_quiz": [(0, 0), (0, 0)]}


def test_a_failed_publish_holds_no_connection_while_it_looks_the_course_up(published, monkeypatch):
    held = []

    def refuse(*args, **kwargs):
        raise moodle_client.MoodleError("Can't find data record in database.")

    def lookup(course_id):
        held.append((request_engine.pool.checkedout(), _idle_in_transaction()))
        return {"id": course_id}

    monkeypatch.setattr(moodle_client, "create_book", refuse)
    monkeypatch.setattr(moodle_client, "get_course", lookup)
    assert published.publish(full_module(published)).status_code == 502
    assert held == [(0, 0)]


def test_a_second_publish_while_one_is_running_is_refused(published, moodle, monkeypatch):
    module_id = full_module(published)
    create_book = moodle_client.create_book
    second = []

    def publish_again_meanwhile(*args, **kwargs):
        second.append(published.publish(module_id))
        return create_book(*args, **kwargs)

    monkeypatch.setattr(moodle_client, "create_book", publish_again_meanwhile)
    assert published.publish(module_id).status_code == 200
    assert [response.status_code for response in second] == [409]
    assert "đang được xuất bản" in second[0].json()["detail"]
    assert [kind for kind, _ in moodle] == ["book", "quiz", "quiz"]


def test_two_publishes_at_the_same_moment_create_one_set_of_activities(published, moodle, monkeypatch):
    module_id = full_module(published)
    sections = moodle_client.get_course_sections
    both_checked = Barrier(2, timeout=10)

    def meet(course_id):
        both_checked.wait()
        return sections(course_id)

    monkeypatch.setattr(moodle_client, "get_course_sections", meet)
    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(r.status_code for r in pool.map(lambda _: published.publish(module_id), range(2)))
    assert statuses == [200, 409]
    assert [kind for kind, _ in moodle] == ["book", "quiz", "quiz"]


def test_the_claim_of_a_task_that_died_ends_by_itself_and_its_attempt_goes_on(published, moodle):
    checkpoint = {"attempt_id": "died", "course_id": published.moodle_course_id, "section_id": 125, "cmids": {}}
    module_id = full_module(published, moodle_partial_cmids=checkpoint,
                            moodle_publishing_until=datetime.now(UTC) + timedelta(minutes=1))
    assert published.publish(module_id, section_id=125).status_code == 409
    assert moodle == []

    with SessionLocal.begin() as db:
        db.get(Module, module_id).moodle_publishing_until = datetime.now(UTC) - timedelta(seconds=1)
    assert published.publish(module_id, section_id=125).status_code == 200
    with SessionLocal() as db:
        module = db.get(Module, module_id)
        assert module.moodle_partial_cmids is None and module.moodle_publishing_until is None
        assert all(key.startswith("died-") for key in db.scalars(
            select(PublishedQuestion.key).where(PublishedQuestion.module_id == module_id)))


def test_an_unexpected_failure_does_not_keep_the_module_claimed(published, moodle, monkeypatch):
    module_id = full_module(published)
    with monkeypatch.context() as patch:
        patch.setattr(moodle_client, "create_book", lambda *a, **k: int("not a cmid"))
        with pytest.raises(ValueError):
            published.publish(module_id)
    assert published.publish(module_id).status_code == 200


def test_a_late_publish_leaves_a_newer_attempt_alone(published, moodle, monkeypatch):
    module_id = full_module(published)
    newer = {"attempt_id": "newer", "course_id": published.moodle_course_id, "section_id": 50, "cmids": {}}
    create_book = moodle_client.create_book

    def outlived(*args, **kwargs):
        with SessionLocal.begin() as db:
            db.get(Module, module_id).moodle_partial_cmids = newer
        return create_book(*args, **kwargs)

    monkeypatch.setattr(moodle_client, "create_book", outlived)
    assert published.publish(module_id).status_code == 200
    with SessionLocal() as db:
        assert db.get(Module, module_id).moodle_partial_cmids == newer


@pytest.mark.parametrize("deleted", ["before", "during"])
def test_a_module_deleted_while_moodle_answers_is_not_a_crash(published, moodle, monkeypatch, deleted):
    module_id = full_module(published)
    name = "get_course_sections" if deleted == "before" else "create_book"
    real = getattr(moodle_client, name)

    def delete_meanwhile(*args, **kwargs):
        with SessionLocal.begin() as db:
            db.query(Module).filter(Module.id == module_id).delete(synchronize_session=False)
        return real(*args, **kwargs)

    monkeypatch.setattr(moodle_client, name, delete_meanwhile)
    assert published.publish(module_id).status_code == (404 if deleted == "before" else 200)


@pytest.mark.parametrize("change_course", [False, True])
def test_partial_publish_rejects_a_different_destination(published, moodle, monkeypatch, change_course):
    module_id = full_module(published)
    with monkeypatch.context() as patch:
        def fail_quiz(*args, **kwargs):
            raise httpx.ReadTimeout("lost quiz response")

        patch.setattr(moodle_client, "create_quiz", fail_quiz)
        assert published.publish(module_id, section_id=81).status_code == 502

    if change_course:
        original_course_id = published.moodle_course_id
        published.moodle_course_id += 1

        def link(course_id):
            path = f"/courses/{published.course_id}/link-moodle"
            client.delete(path, headers=published.headers)
            return client.post(path, headers=published.headers, json={"moodle_course_id": course_id})

        assert link(published.moodle_course_id).status_code == 200

    monkeypatch.setattr(moodle_client, "get_course", lambda course_id: {"id": course_id})
    assert published.publish(module_id, section_id=81 if change_course else 125).status_code == 409
    assert [kind for kind, _ in moodle] == ["book"]
    if change_course:
        published.moodle_course_id = original_course_id
        assert link(original_course_id).status_code == 200
    assert published.publish(module_id, section_id=81).status_code == 200
    assert {fields["section"] for _, fields in moodle} == {81}


@pytest.mark.parametrize("old_course", ["deleted", "exists", "unreachable"])
def test_an_unfinished_publish_is_dropped_only_when_its_moodle_course_is_deleted(published, moodle, monkeypatch, old_course):
    checkpoint = {"attempt_id": "a" * 32, "course_id": published.moodle_course_id - 1, "section_id": 81,
                  "cmids": {"book_cmid": 77}}
    module_id = full_module(published, moodle_partial_cmids=checkpoint)
    asked = []

    def lookup(course_id):
        asked.append(course_id)
        if old_course == "unreachable":
            raise httpx.ReadTimeout("no answer")
        return None if old_course == "deleted" else {"id": course_id}

    monkeypatch.setattr(moodle_client, "get_course", lookup)
    response = published.publish(module_id, section_id=125)

    assert asked == [checkpoint["course_id"]]
    assert response.status_code == {"deleted": 200, "exists": 409, "unreachable": 502}[old_course]
    with SessionLocal() as db:
        module = db.get(Module, module_id)
        if old_course == "deleted":
            # A new attempt: the Book of the deleted course is not taken as already made.
            assert module.moodle_partial_cmids is None and module.moodle_published_at is not None
            assert _book(moodle)["course_id"] == published.moodle_course_id
            assert {fields["section"] for _, fields in moodle} == {125}
        else:
            assert module.moodle_partial_cmids == checkpoint
            assert moodle == []


def test_a_course_deleted_during_a_publish_does_not_block_the_next_course(published, moodle, monkeypatch):
    module_id = full_module(published)
    with monkeypatch.context() as patch:
        def course_gone(*args, **kwargs):
            raise moodle_client.MoodleError("Can't find data record in database.", "invalidrecord")

        patch.setattr(moodle_client, "create_quiz", course_gone)
        patch.setattr(moodle_client, "get_course", lambda course_id: None)
        response = published.publish(module_id, section_id=81)
        assert (response.status_code, response.json()["detail"]) == (502, DELETED)

        published.moodle_course_id += 1
        with SessionLocal() as db:
            db.get(Course, published.course_id).moodle_course_id = published.moodle_course_id
            db.commit()
        patch.undo()
        patch.setattr(moodle_client, "get_course", lambda course_id: None)
        assert published.publish(module_id, section_id=125).status_code == 200

    assert [(kind, args["course_id"]) for kind, args in moodle][1:] == [
        ("book", published.moodle_course_id), ("quiz", published.moodle_course_id), ("quiz", published.moodle_course_id)]


def test_legacy_checkpoint_without_destination_requires_manual_recovery(published, moodle):
    module_id = full_module(published, moodle_partial_cmids={"book_cmid": 101})

    response = published.publish(module_id)

    assert response.status_code == 409
    assert "quản trị viên" in response.json()["detail"]
    assert moodle == []
    with SessionLocal() as db:
        assert db.get(Module, module_id).moodle_partial_cmids == {"book_cmid": 101}


@pytest.mark.parametrize("create_section", [False, True])
@pytest.mark.parametrize("lost_part", ["Book", "Practice", "Quiz"])
def test_publish_retries_a_lost_moodle_response_without_copying_activities(
    published, monkeypatch, lost_part, create_section,
):
    module_id = full_module(published)
    target = 0 if create_section else 125
    created = []
    receipts = {}
    next_section_id = 200
    positions = [50, 81, 125, 140]

    def post(url, *, data, **kwargs):
        nonlocal next_section_id
        assert data["courseid"] == str(published.moodle_course_id)
        part = "Book" if data["wsfunction"].endswith("create_book") else data["name"].rsplit(" - ", 1)[-1]
        request_id = data["requestid"]
        if request_id in receipts:
            return httpx.Response(200, json=receipts[request_id][0], request=httpx.Request("POST", url))
        if part == "Book":
            section = int(data["sectionid"])
            if section == 0:
                section = next_section_id
                next_section_id += 1
                positions.append(section)
        else:
            _, section = receipts[data["bookrequestid"]]
        cmid = 101 + len(created)
        created.append((part, section))
        receipts[request_id] = (cmid, section)
        if part == lost_part and sum(name == part for name, _ in created) == 1:
            raise httpx.ReadTimeout("Moodle committed but its response was lost")
        return httpx.Response(200, json=cmid, request=httpx.Request("POST", url))

    monkeypatch.setattr(moodle_client.settings, "moodle_base_url", "http://moodle.local")
    monkeypatch.setattr(moodle_client, "get_course_sections", lambda course_id: [
        {"id": section_id, "sectionnum": position, "name": f"Topic {position}"}
        for position, section_id in enumerate(positions)
    ])
    monkeypatch.setattr(moodle_client.httpx, "post", post)
    assert published.publish(module_id, section_id=target).status_code == 502
    positions.insert(1, positions.pop())
    retry = published.publish(module_id, section_id=target)
    assert retry.status_code == 200
    parts = ["Book", "Practice", "Quiz"]
    assert created == [(part, 200 if create_section else 125) for part in parts]
    assert retry.json() == {
        "moodle_course_id": published.moodle_course_id, "book_cmid": 101, "practice_cmid": 102, "quiz_cmid": 103,
    }
    assert published.publish(module_id, section_id=target, republish=True).status_code == 200
    assert created[3:] == [(part, 201 if create_section else 125) for part in parts]


def test_retry_after_lost_quiz_response_keeps_both_sent_snapshots(published, moodle, monkeypatch):
    module_id = full_module(published)
    quiz_keys = []
    real_create_quiz = moodle_client.create_quiz

    def create_quiz(course_id, name, questions, **kwargs):
        if kwargs["behaviour"] == "immediatefeedback":
            return real_create_quiz(course_id, name, questions, **kwargs)
        key = questions[0]["idnumber"]
        quiz_keys.append(key)
        with SessionLocal() as db:
            assert db.scalar(select(PublishedQuestion.id).where(PublishedQuestion.key == key)) is not None
        if len(quiz_keys) == 1:
            raise httpx.ReadTimeout("Moodle committed but its response was lost")
        return 203

    monkeypatch.setattr(moodle_client, "create_quiz", create_quiz)
    assert published.publish(module_id).status_code == 502
    with SessionLocal.begin() as db:
        assert db.scalar(select(PublishedQuestion.stem).where(PublishedQuestion.key == quiz_keys[0])) == QUIZ_STEM
        quiz = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.quiz)
        quiz.questions[0].stem = "Edited before retry"
    assert published.publish(module_id).status_code == 200
    assert quiz_keys[0].rsplit("-", 1)[0] == quiz_keys[1].rsplit("-", 1)[0]
    assert quiz_keys[0] != quiz_keys[1]
    with SessionLocal() as db:
        snapshots = dict(db.execute(
            select(PublishedQuestion.key, PublishedQuestion.stem).where(PublishedQuestion.key.in_(quiz_keys))
        ).all())
        assert snapshots == {quiz_keys[0]: QUIZ_STEM, quiz_keys[1]: "Edited before retry"}


@pytest.mark.parametrize("known_cmid", ["book_cmid", "practice_cmid", "quiz_cmid"])
def test_a_deleted_acknowledged_activity_abandons_the_attempt_so_the_next_publish_starts_over(
    published, moodle, monkeypatch, known_cmid,
):
    fake_book = moodle_client.create_book
    cmids = {"book_cmid": 101, "practice_cmid": 102, "quiz_cmid": 103}
    checkpoint = {"attempt_id": "previous-attempt", "course_id": published.moodle_course_id, "section_id": 125, "cmids": cmids}
    module_id = full_module(published, moodle_partial_cmids=checkpoint)
    def post(url, *, data, **kwargs):
        assert data["wsfunction"] == "local_lms_bridge_create_book"
        sent = {int(value) for key, value in data.items() if key.startswith("acknowledgedcmids[")}
        assert cmids[known_cmid] in sent
        return httpx.Response(200, json={"exception": "moodle_exception", "errorcode": "publishactivitymissing"},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(moodle_client.settings, "moodle_base_url", "http://moodle.local")
    monkeypatch.setattr(moodle_client, "create_book", REAL_CREATE_BOOK)
    monkeypatch.setattr(moodle_client.httpx, "post", post)

    response = published.publish(module_id, section_id=125)

    assert response.status_code == 409
    assert moodle == []
    with SessionLocal() as db:
        module = db.get(Module, module_id)
        assert module.moodle_partial_cmids is None
        assert module.moodle_published_at is None

    monkeypatch.setattr(moodle_client, "create_book", fake_book)
    assert published.publish(module_id, section_id=125).status_code == 200
    assert [kind for kind, _ in moodle] == ["book", "quiz", "quiz"]


def test_a_publish_that_created_nothing_names_nothing_and_can_be_retried(published, monkeypatch):
    def failing_book(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(moodle_client, "create_book", failing_book)
    module_id = full_module(published)
    first = published.publish(module_id)
    assert first.status_code == 502 and first.json()["detail"] == UNREACHABLE
    assert published.publish(module_id).status_code == 502


def _failing_module(p: Published) -> uuid.UUID:
    return p.module(components=[
        (ComponentType.content, {"markdown": "Nội dung"}, []),
        (ComponentType.quiz, {"questions": [
            {"passed": True}, {"passed": False, "fail_reason": "C and D both describe abstraction"},
        ]}, [(QUIZ_STEM, "e1"), (QUIZ_STEM_2, "e2")]),
    ])


def test_a_module_with_a_question_that_failed_the_gate_is_refused_naming_it(published, moodle):
    response = published.publish(_failing_module(published))

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Còn 1 câu hỏi cần xem lại (quiz 2). Lý do ghi dưới từng câu; hãy sửa trước khi đẩy lên Moodle."
    )
    assert moodle == []


def test_a_question_that_only_reads_weakly_is_published(published, moodle):
    module_id = published.module(components=[
        (ComponentType.content, {"markdown": "Nội dung"}, []),
        (ComponentType.quiz, {"questions": [
            {"passed": True}, {"passed": False, "blocking": False, "fail_reason": "Bloom's level fail: chỉ cần nhớ"},
        ]}, [(QUIZ_STEM, "e1"), (QUIZ_STEM_2, "e2")]),
    ])

    assert published.publish(module_id).status_code == 200
    assert [q["stem"] for q in _quizzes(moodle)[0]["questions"]] == [QUIZ_STEM, QUIZ_STEM_2]


def test_a_failing_question_once_edited_no_longer_blocks_publishing(published, moodle):
    module_id = _failing_module(published)
    detail = client.get(f"/modules/{module_id}", headers=published.headers).json()
    question = next(c for c in detail["components"] if c["type"] == "quiz")["questions"][1]
    version = next(c for c in detail["components"] if c["type"] == "quiz")["version"]
    twice = client.patch(f'/modules/{module_id}/questions/{question["id"]}', headers=published.headers, json={
        "stem": "FIXED", "choices": ["A", "A ", "C", "D"], "answer_key": 2, "explanation": "only C", "version": version,
    })
    assert (twice.status_code, twice.json()["detail"]) == (422, "Các phương án phải khác nhau.")
    assert published.publish(module_id).status_code == 422
    response = client.patch(f'/modules/{module_id}/questions/{question["id"]}', headers=published.headers, json={
        "stem": "FIXED", "choices": ["A", "B", "C", "D"], "answer_key": 2, "explanation": "only C", "version": version,
    })
    assert response.status_code == 200

    assert published.publish(module_id).status_code == 200
    assert [q["stem"] for q in _quizzes(moodle)[0]["questions"]] == [QUIZ_STEM, "FIXED"]
    with SessionLocal() as db:
        quiz = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.quiz)
        assert quiz.content["ai_original"]["content"]["questions"][1]["passed"] is False


def test_concurrent_practice_and_quiz_edits_keep_both_explanations(published, moodle):
    module_id = published.module(
        learning_objective="Learning objective",
        components=[
            (kind, {"questions": [{"passed": True}]}, [("Original stem", "Original answer")])
            for kind in (ComponentType.practice, ComponentType.quiz)
        ] + [(ComponentType.explanation, {"items": [
            {"component": kind, "position": 0, "explanation_text": "Original answer"}
            for kind in ("practice", "quiz")
        ]}, [])],
    )
    components = {c["type"]: c for c in client.get(f"/modules/{module_id}", headers=published.headers).json()["components"]}
    explanation_id = uuid.UUID(components["explanation"]["id"])
    both_loaded = Barrier(2, timeout=10)

    def synchronize_reads(_session, instance):
        if isinstance(instance, ModuleComponent) and instance.id == explanation_id:
            both_loaded.wait()

    def edit(kind):
        component = components[kind]
        question_id = component["questions"][0]["id"]
        return client.patch(f"/modules/{module_id}/questions/{question_id}", headers=published.headers, json={
            "stem": "New stem", "choices": ["A", "B"], "answer_key": 1,
            "explanation": f"Updated {kind} explanation", "version": component["version"],
        })

    event.listen(Session, "loaded_as_persistent", synchronize_reads)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(edit, ("practice", "quiz")))
    finally:
        event.remove(Session, "loaded_as_persistent", synchronize_reads)

    assert [response.status_code for response in responses] == [200, 200]
    assert published.publish(module_id).status_code == 200
    assert [quiz["questions"][0]["explanation"] for quiz in _quizzes(moodle)] == [
        "Updated practice explanation", "Updated quiz explanation",
    ]


@pytest.mark.parametrize("kind", ["quiz", "practice"])
def test_question_edits_keep_ai_original_and_publish_the_latest_version(published, moodle, kind):
    module_id = full_module(published)
    detail = client.get(f"/modules/{module_id}", headers=published.headers).json()
    component = next(c for c in detail["components"] if c["type"] == kind)
    question = component["questions"][0]
    url = f'/modules/{module_id}/questions/{question["id"]}'
    version = component["version"]
    for stem in ["EDIT-ONE", "EDIT-TWO"]:
        response = client.patch(url, headers=published.headers, json={
            "stem": stem, "choices": ["New A", "New B"], "answer_key": 0, "explanation": "EDIT-EXPLANATION",
            "version": version,
        })
        assert response.status_code == 200
        version = response.json()["version"]
    with SessionLocal() as db:
        stored = db.get(ModuleComponent, component["id"])
        original = stored.content["ai_original"]
        assert original["content"] == component["content"]
        assert original["questions"][0]["stem"] == question["stem"]
        assert original["questions"][0]["choices"] == question["choices"]
        assert original["questions"][0]["answer_key"] == question["answer_key"]
        assert original["questions"][0]["explanation"] == question["explanation"]
    # A quiz or practice is not edited whole, which could remove or forge the snapshot: its questions are.
    response = client.patch(f'/modules/{module_id}/components/{component["id"]}', headers=published.headers,
                            json={"content": {"ai_original": {"forged": True}}, "version": version})
    assert response.status_code == 422
    with SessionLocal() as db:
        assert db.get(ModuleComponent, component["id"]).content["ai_original"] == original
    assert published.publish(module_id).status_code == 200
    quiz = next(q for q in _quizzes(moodle) if q["name"].endswith(f'- {kind.title()}'))
    edited = quiz["questions"][0]
    assert edited["stem"] == "EDIT-TWO"
    assert edited["choices"] == ["New A", "New B"]
    assert edited["correct_index"] == 0
    assert edited["explanation"] == "EDIT-EXPLANATION"
    assert "ai_original" not in str(moodle)
    assert question["stem"] not in str(moodle)


def test_question_edit_by_non_owner_returns_404(published):
    module_id = full_module(published)
    detail = client.get(f"/modules/{module_id}", headers=published.headers).json()
    question = next(c for c in detail["components"] if c["type"] == "quiz")["questions"][0]
    other = Published()
    try:
        response = client.patch(f'/modules/{module_id}/questions/{question["id"]}', headers=other.headers,
                                json={"stem": "x", "choices": ["A", "B"], "answer_key": 0, "explanation": "e", "version": 1})
        assert response.status_code == 404
    finally:
        other.cleanup()


REAL_GET_COURSE = moodle_client.get_course

DELETED = 'Khóa học trên Moodle đã bị xóa hoặc không còn tồn tại. Hãy nhờ admin Moodle kiểm tra khóa học rồi liên kết lại.'
UNREACHABLE = 'Không kết nối được tới Moodle, vui lòng thử lại sau.'
GENERIC = 'Thao tác với Moodle thất bại, vui lòng thử lại sau.'


@pytest.mark.parametrize('endpoint', ['publish', 'sections'])
@pytest.mark.parametrize('check', ['missing', 'exists', 'timeout', 'invalidrecord'])
def test_deleted_course_requires_confirmation_before_unlinking(monkeypatch, endpoint, check, published):
    module_id = published.module(components=[(ComponentType.content, {'markdown': 'Bài học'}, [])])
    probes = []

    def fail(*args, **kwargs):
        raise moodle_client.MoodleError("Can't find data record in database.")

    def lookup(course_id):
        probes.append(course_id)
        if check == 'timeout':
            raise httpx.ReadTimeout('private upstream error')
        if check == 'invalidrecord':
            return REAL_GET_COURSE(course_id)
        return None if check == 'missing' else {'id': course_id}

    monkeypatch.setattr(moodle_client, 'create_book', fail)
    monkeypatch.setattr(moodle_client, 'get_course_sections', fail)
    monkeypatch.setattr(moodle_client, 'get_course', lookup)
    monkeypatch.setattr(moodle_client.httpx, 'post', lambda url, **kwargs: httpx.Response(
        200, json={'exception': 'dml_missing_record_exception', 'errorcode': 'invalidrecord',
                   'message': "Can't find data record in database."}, request=httpx.Request('POST', url)))
    response = (published.publish(module_id) if endpoint == 'publish' else
                client.get(f'/courses/{published.course_id}/moodle-sections', headers=published.headers))
    assert response.status_code == 502
    assert response.json()['detail'] == (DELETED if check in ('missing', 'invalidrecord') else GENERIC)
    assert probes == [published.moodle_course_id]
    with SessionLocal() as db:
        assert db.get(Course, published.course_id).moodle_course_id == (
            None if check in ('missing', 'invalidrecord') else published.moodle_course_id)


@pytest.mark.parametrize('operation', ['publish', 'sections'])
@pytest.mark.parametrize('error', [httpx.ConnectError('secret host'), moodle_client.MoodleError('secret detail')])
def test_moodle_failures_are_human_readable(monkeypatch, operation, error, published):
    module_id = published.module(components=[(ComponentType.content, {'markdown': 'Bài học'}, [])])

    def fail(*args, **kwargs):
        raise error

    for name in ('create_book', 'get_course_sections', 'get_course'):
        monkeypatch.setattr(moodle_client, name, fail)
    response = (published.publish(module_id) if operation == 'publish' else
                client.get(f'/courses/{published.course_id}/moodle-sections', headers=published.headers))
    assert response.status_code == 502
    assert response.json()['detail'] == (UNREACHABLE if isinstance(error, httpx.HTTPError) else GENERIC)


@pytest.mark.parametrize("exists", [True, False])
def test_revoked_permission_or_stale_identity_prevents_all_activity_writes(published, moodle, monkeypatch, exists):
    monkeypatch.setattr(moodle_client, "teacher_courses", lambda user_id: {
        "exists": exists, "email": "teacher@example.com", "courses": [],
    })
    response = published.publish(full_module(published))
    assert response.status_code == (403 if exists else 422)
    assert moodle == []


def test_publish_to_moodle_refuses_when_course_not_linked():
    # Arrange a module belonging to an app course that has never been linked
    # to Moodle (moodle_course_id is None) -- directly via the DB, and a
    # token minted directly (not via /auth/login, which is IP-rate-limited
    # and shared across the whole test suite).
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        user = User(
            email=f"publish-{suffix}@example.com", name="Test", hashed_password="x", is_admin=False,
            moodle_user_id=10_000 + uuid.uuid4().int % 10**9,
        )
        db.add(user)
        db.flush()
        course = Course(name=f"Course {suffix}", owner_id=user.id)
        db.add(course)
        db.flush()
        document = Document(course_id=course.id, filename="x.pdf")
        db.add(document)
        db.flush()
        module = Module(document_id=document.id, course_id=course.id, title="Test Module")
        db.add(module)
        db.commit()
        token = create_access_token(user.id)
        module_id = module.id
    finally:
        db.close()

    response = client.post(
        f"/modules/{module_id}/publish-to-moodle", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 400


def test_ungrounded_content_blocks_exports_until_lecturer_corrects_it(published, moodle):
    module_id = full_module(published)
    with SessionLocal() as db:
        component = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.content)
        component_id, version = component.id, component.version
        original = component.content["markdown"]
        db.add(Evaluation(module_id=module_id, criterion="content_groundedness_pass", score=0,
                          notes="The timeout is absent from the source."))
        db.commit()

    scorm = f"/modules/{module_id}/scorm.zip"
    edit = f"/modules/{module_id}/components/{component_id}"
    blocked = client.get(scorm, headers=published.headers)
    assert blocked.status_code == 422
    assert "The timeout is absent from the source." in blocked.json()["detail"]
    slides = f"/modules/{module_id}/slides.pptx"
    assert client.get(slides, headers=published.headers).status_code == 422
    assert published.publish(module_id).status_code == 422
    assert moodle == []
    saved = client.patch(edit, headers=published.headers, json={
        "version": version, "content": {"markdown": original, "groundedness_reviewed": True},
    })
    assert saved.status_code == 200
    assert client.get(scorm, headers=published.headers).status_code == 422
    revised = client.patch(edit, headers=published.headers, json={
        "version": saved.json()["version"], "content": {"markdown": "A corrected lesson."},
    })
    assert revised.status_code == 200
    assert client.get(scorm, headers=published.headers).status_code == 200
    assert client.get(slides, headers=published.headers).status_code == 200
    assert published.publish(module_id).status_code == 200


def test_lecturer_can_confirm_ungrounded_content_without_editing_it(published, moodle):
    """A lecturer who checked the sources and found the text right must not have to change it to export it."""
    module_id = full_module(published)
    with SessionLocal() as db:
        component = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.content)
        version, original = component.version, component.content["markdown"]
        db.add(Evaluation(module_id=module_id, criterion="content_groundedness_pass", score=0,
                          notes="The timeout is absent from the source."))
        db.commit()

    detail = client.get(f"/modules/{module_id}", headers=published.headers).json()
    assert "The timeout is absent from the source." in detail["content_review"]
    review = f"/modules/{module_id}/content-review"
    assert client.post(review, headers=published.headers, json={"version": version + 1}).status_code == 409
    assert published.publish(module_id).status_code == 422

    confirmed = client.post(review, headers=published.headers, json={"version": version})
    assert confirmed.status_code == 200
    assert confirmed.json()["content"]["markdown"] == original
    assert confirmed.json()["version"] == version + 1
    assert client.get(f"/modules/{module_id}", headers=published.headers).json()["content_review"] is None
    assert client.get(f"/modules/{module_id}/scorm.zip", headers=published.headers).status_code == 200
    assert published.publish(module_id).status_code == 200


def test_content_review_is_refused_to_someone_outside_the_course(published):
    module_id = full_module(published)
    with SessionLocal() as db:
        version = next(c for c in db.get(Module, module_id).components if c.type == ComponentType.content).version
    other = Published()
    try:
        response = client.post(f"/modules/{module_id}/content-review", headers=other.headers, json={"version": version})
        assert response.status_code == 404
    finally:
        other.cleanup()


def _update(published, module_id):
    return client.post(f"/modules/{module_id}/update-on-moodle", headers=published.headers)


@pytest.fixture
def updates(monkeypatch):
    sent = []
    monkeypatch.setattr(moodle_client, "update_book",
                        lambda course_id, cmid, chapters, *, actor_user_id: sent.append((course_id, cmid, chapters)) or cmid)
    return sent


def test_a_corrected_lesson_is_written_over_the_published_book_only(published, moodle, updates):
    module_id = full_module(published)
    detail = f"/modules/{module_id}"
    assert _update(published, module_id).status_code == 409  # nothing published yet
    assert client.get(detail, headers=published.headers).json()["moodle_updatable"] is False
    assert published.publish(module_id).status_code == 200
    sent = len(moodle)
    content = next(c for c in client.get(detail, headers=published.headers).json()["components"] if c["type"] == "content")
    assert client.get(detail, headers=published.headers).json()["moodle_updatable"] is True

    response = _update(published, module_id)

    assert response.status_code == 200, response.text
    assert response.json() == {"moodle_course_id": published.moodle_course_id, "book_cmid": 101}
    assert [(course, cmid) for course, cmid, _ in updates] == [(published.moodle_course_id, 101)]
    assert content["content"]["markdown"][:10] and updates[0][2] == moodle[0][1]["chapters"]
    assert len(moodle) == sent  # no new Book, Practice or Quiz


@pytest.mark.parametrize(("errorcode", "status", "reason", "still_updatable"), [
    ("bookchanged", 409, "sửa trực tiếp trên Moodle", True),
    ("publishactivitymissing", 409, "không còn trên Moodle", False),
    ("somethingelse", 502, "thất bại", True),
])
def test_a_book_moodle_does_not_let_be_replaced_says_why(
    published, moodle, monkeypatch, errorcode, status, reason, still_updatable,
):
    module_id = full_module(published)
    assert published.publish(module_id).status_code == 200

    def refuse(*args, **kwargs):
        raise moodle_client.MoodleError("refused", errorcode)

    monkeypatch.setattr(moodle_client, "update_book", refuse)
    monkeypatch.setattr(moodle_client, "get_course", lambda course_id: {"id": course_id})
    response = _update(published, module_id)

    assert response.status_code == status and reason in response.json()["detail"]
    detail = client.get(f"/modules/{module_id}", headers=published.headers).json()
    assert detail["moodle_updatable"] is still_updatable and detail["moodle_published_at"] is not None


def test_a_book_in_a_moodle_course_no_longer_linked_is_not_updated(published, moodle, updates):
    module_id = full_module(published)
    assert published.publish(module_id).status_code == 200
    with SessionLocal() as db:
        db.get(Course, published.course_id).moodle_course_id = published.moodle_course_id + 1
        db.commit()

    assert _update(published, module_id).status_code == 409 and updates == []
