"""Verify Moodle quiz sync and the learner review it informs in Chromium."""

import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
from app.db import SessionLocal
from app.models import (
    ComponentType,
    MediaStatus,
    Module,
    ModuleComponent,
    PublishedQuestion,
    Question,
    QuizAnswer,
    QuizResultCursor,
    ReviewSet,
)
from app.moodle.results import sync_quiz_results
from helpers import TOOL, login, owner_headers, seed_document
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select

QUIZ = (
    ("Bộ lập lịch chọn đối tượng nào?", ["Tệp", "Tiến trình", "Thư mục"], 1, "Lập lịch", 1),
    ("Cơ chế nào bảo vệ vùng tới hạn?", ["Bộ nhớ đệm", "Khóa loại trừ", "Phân trang"], 1, "Đồng bộ", 2),
    ("Mục nào ánh xạ địa chỉ ảo?", ["Bảng trang", "Hàng đợi", "Bộ đếm chương trình"], 0, "Bộ nhớ ảo", None),
)
PRACTICE = (("Đơn vị nào thực thi lệnh?", ["Bộ xử lý", "Ổ đĩa", "Màn hình"], 0, "Thực thi", None),)


def seed_module(course_id: UUID) -> UUID:
    with SessionLocal.begin() as db:
        document = seed_document(db, course_id, "he-dieu-hanh-e2e.txt")
        module = Module(course_id=course_id, document_id=document.id, title="Hệ điều hành thực hành")
        module.components.append(ModuleComponent(
            type=ComponentType.content,
            content={"markdown": "Bộ lập lịch chọn tiến trình. Khóa loại trừ bảo vệ vùng tới hạn. Bảng trang ánh xạ địa chỉ ảo."},
        ))
        for kind, questions in ((ComponentType.quiz, QUIZ), (ComponentType.practice, PRACTICE)):
            component = ModuleComponent(type=kind, content={"questions": [{"target": row[3]} for row in questions]})
            component.questions = [
                Question(position=position, stem=stem, choices={"options": choices}, answer_key=str(correct))
                for position, (stem, choices, correct, _, _) in enumerate(questions)
            ]
            module.components.append(component)
        db.add(module)
        db.flush()
        return module.id


def submit_quiz(cmid: int) -> int:
    moodle = os.environ["MOODLE_BASE_URL"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        login(page)

        page.goto(f"{moodle}/mod/quiz/view.php?id={cmid}")
        page.locator(".quizstartbuttondiv [type=submit]").click()
        form = page.locator("#responseform")
        attempt_id = int(form.locator('input[name="attempt"]').input_value())
        for position, (stem, choices, _, _, chosen) in enumerate(QUIZ, start=1):
            expect(form.locator(".qtext")).to_have_text(stem)
            if chosen is None:
                expect(form.locator('.answer input[type="radio"]:checked')).to_have_count(0)
                print(f"Question {position}: left blank")
            else:
                choice = form.locator(".answer > div").filter(has=page.get_by_text(choices[chosen], exact=True))
                choice.get_by_role("radio").check()
                print(f"Question {position}: {choices[chosen]} (creation index {chosen})")
            form.locator('input[name="next"]').click()

        expect(page, "Mở trang tóm tắt bài làm").to_have_url(re.compile(r"/mod/quiz/summary\.php\?"))
        page.locator("#frm-finishattempt button[type=submit]").click()
        confirmation = page.get_by_role("dialog").locator('button[data-action="save"]')
        confirmation.click()
        expect(page, "Mở trang kết quả bài làm").to_have_url(re.compile(r"/mod/quiz/(review|view)\.php\?"))
        return attempt_id


def answers_for(student_id: UUID) -> list[tuple]:
    with SessionLocal() as db:
        return [
            tuple(row) for row in db.execute(
                select(PublishedQuestion.module_id, PublishedQuestion.component, PublishedQuestion.position,
                       PublishedQuestion.target, QuizAnswer.correct, QuizAnswer.choice, QuizAnswer.attempt_id)
                .join(QuizAnswer, QuizAnswer.published_question_id == PublishedQuestion.id)
                .where(QuizAnswer.user_id == student_id)
                .order_by(PublishedQuestion.position)
            )
        ]


def check_learner_review(course_id: UUID, module_id: UUID, lti_cmid: int) -> None:
    explanation = "Khóa loại trừ bảo vệ vùng tới hạn."
    questions = (
        ("Đồng bộ", "Cơ chế nào bảo vệ vùng tới hạn?", ["Khóa loại trừ", "Bảng trang", "Bộ đệm", "Hàng đợi"], explanation),
        ("Đồng bộ", "Khóa loại trừ cho phép bao nhiêu tiến trình vào cùng lúc?", ["Một", "Hai", "Ba", "Bốn"],
         "Mỗi lúc chỉ một tiến trình giữ khóa."),
        ("Lập lịch", "Bộ lập lịch chọn đối tượng nào?", ["Tiến trình", "Tệp", "Thư mục", "Thiết bị"],
         "Bộ lập lịch chọn một tiến trình để cấp thời gian xử lý."),
        ("Lập lịch", "Tiến trình được cấp tài nguyên nào khi chạy?",
         ["Thời gian xử lý", "Tên tệp", "Mật khẩu", "Địa chỉ mạng"], "Tiến trình chạy trong thời gian CPU được cấp."),
    )
    with SessionLocal.begin() as db:
        review = ReviewSet(
            course_id=course_id, module_id=module_id, status=MediaStatus.draft,
            published_at=datetime.now(UTC), model_alias="test", output_language="vi",
            concepts=["Lập lịch", "Đồng bộ"],
            questions=[
                {"id": str(uuid4()), "target": target, "stem": stem, "choices": choices,
                 "correct_index": 0, "explanation": feedback, "citations": [],
                 "flag": None, "blocking": False, "author": "lecturer"}
                for target, stem, choices, feedback in questions
            ],
        )
        db.add(review)
        db.flush()
        review_id = review.id

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        login(page)
        page.goto(f"{os.environ['MOODLE_BASE_URL']}/mod/lti/launch.php?id={lti_cmid}")
        expect(page).to_have_url(f"{TOOL}/learn/{course_id}", timeout=30_000)
        page.get_by_role("link", name=re.compile("Ôn tập: Hệ điều hành thực hành")).click()
        expect(page).to_have_url(f"{TOOL}/learn/{course_id}/review/{review_id}")
        first = page.locator(".learn-review-concept").first
        expect(first.locator("summary").first).to_contain_text("Đồng bộ")
        expect(first.get_by_text("Cần ôn lại", exact=True)).to_be_visible()
        question = first.locator("form").first
        expect(question.get_by_text(explanation, exact=True)).to_have_count(0)
        question.get_by_role("radio", name="Khóa loại trừ").check()
        question.get_by_role("button", name="Trả lời").click()
        expect(question.get_by_text(explanation, exact=True)).to_be_visible()
        print("Mục tiêu làm sai trên Moodle đứng đầu và lời giải hiện sau khi trả lời.")


def check_book_update(module_id: UUID, teacher_id: UUID, book_cmid: int, attempt_id: int) -> None:
    """A lesson corrected after publishing replaces the text of the same Book, and the attempt stays. A Book changed
    on Moodle since is left alone."""
    corrected = "Bộ lập lịch chọn tiến trình sẵn sàng."
    with SessionLocal.begin() as db:
        content = db.scalars(select(ModuleComponent).where(
            ModuleComponent.module_id == module_id, ModuleComponent.type == ComponentType.content)).one()
        content.content = {**content.content, "markdown": corrected}

    def update() -> httpx.Response:
        return httpx.post(f"{TOOL}/api/modules/{module_id}/update-on-moodle", headers=owner_headers(teacher_id), timeout=120)

    def moodle_sql(statement: str) -> str:
        return subprocess.run(["docker", "exec", "lti-e2e-db", "psql", "-U", "postgres", "-d", "moodle", "-tAc", statement],
                              check=True, capture_output=True, text=True).stdout.strip()

    books = moodle_sql("select count(*) from mdl_book")
    response = update()
    assert response.status_code == 200 and response.json()["book_cmid"] == book_cmid, response.text
    assert moodle_sql("select count(*) from mdl_book") == books, "The update made another Book"
    assert moodle_sql(f"select state from mdl_quiz_attempts where id = {attempt_id}") == "finished"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        login(page)
        page.goto(f"{os.environ['MOODLE_BASE_URL']}/mod/book/view.php?id={book_cmid}")
        book = page.locator("#region-main")
        expect(book).to_contain_text(corrected)
        expect(book).not_to_contain_text("Khóa loại trừ bảo vệ vùng tới hạn.")

    moodle_sql("update mdl_book_chapters set content = content || '<p>Ghi chú của giảng viên</p>' "
               f"where bookid = (select instance from mdl_course_modules where id = {book_cmid})")
    response = update()
    assert response.status_code == 409 and "sửa trực tiếp trên Moodle" in response.json()["detail"], response.text
    print("Sách đã xuất bản nhận nội dung sửa, bài làm còn nguyên; sách bị sửa trên Moodle thì không bị ghi đè.")


def main(course_id: UUID, teacher_id: UUID, student_id: UUID, lti_cmid: int) -> None:
    module_id = seed_module(course_id)
    response = httpx.post(
        f"{TOOL}/api/modules/{module_id}/publish-to-moodle",
        headers=owner_headers(teacher_id),
        json={},
        timeout=120,
    )
    assert response.status_code == 200, f"Publish returned {response.status_code}: {response.text}"
    attempt_id = submit_quiz(response.json()["quiz_cmid"])
    with SessionLocal() as db:
        assert db.get(QuizResultCursor, student_id) is None, "Student synced before the first manual round"
    assert answers_for(student_id) == [], "Answers already stored before the first manual round"

    first = sync_quiz_results()
    expected = [
        (module_id, "quiz", position, target, chosen == correct, chosen, attempt_id)
        for position, (_, _, correct, target, chosen) in enumerate(QUIZ)
    ]
    actual = answers_for(student_id)
    assert actual == expected, f"First sync returned {first}; expected {expected}, got {actual}"
    print(f"First sync: {first}; verified {len(actual)} answers from Moodle attempt {attempt_id}")

    second = sync_quiz_results()
    assert second["answers"] == 0, f"Second sync stored answers again: {second}"
    assert answers_for(student_id) == expected, "Second sync changed the stored answers"
    print(f"Second sync: {second}")
    check_book_update(module_id, teacher_id, response.json()["book_cmid"], attempt_id)
    check_learner_review(course_id, module_id, lti_cmid)

    response = httpx.get(f"{TOOL}/api/courses/{course_id}/class-results", headers=owner_headers(teacher_id))
    assert response.status_code == 200, response.text
    results = response.json()
    assert results["min_students"] == 5
    module = next(module for module in results["modules"] if module["id"] == str(module_id))
    concept = next(concept for concept in module["concepts"] if concept["target"] == "Đồng bộ")
    assert module["has_review_set"] and not concept["weak"]
    assert concept["quiz"] == {"stem": QUIZ[1][0], "stats": None}
    review = concept["review"]
    assert review["finished"] is None and review["recovered"] is None
    assert review["questions"] and all(question["stats"] is None for question in review["questions"])
    print("Đồng giảng viên thấy mục tiêu nhưng số liệu được ẩn vì chỉ có một sinh viên.")


if __name__ == "__main__":
    main(*(UUID(value) for value in sys.argv[1:4]), int(sys.argv[4]))
