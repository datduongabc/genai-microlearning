"""Publish a seeded module, submit a Moodle quiz in Chromium, and verify worker sync."""

import os
import re
import sys
from uuid import UUID

import httpx
from app.auth.security import create_access_token
from app.db import SessionLocal
from app.models import (
    ComponentType,
    Document,
    DocumentStatus,
    Module,
    ModuleComponent,
    PublishedQuestion,
    Question,
    QuizAnswer,
    QuizResultCursor,
)
from app.moodle.results import sync_quiz_results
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
        document = Document(course_id=course_id, filename="he-dieu-hanh-e2e.txt", status=DocumentStatus.embedded)
        db.add(document)
        db.flush()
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
        page.goto(f"{moodle}/login/index.php")
        page.locator("#username").fill("e2estudent")
        page.locator("#password").fill(os.environ.get("E2E_USER_PASSWORD", "E2e-user-pass-1!"))
        page.locator("#loginbtn").click()
        # Polls the address, and names the page it is stuck on, where waiting for one navigation event does not.
        expect(page).not_to_have_url(re.compile("/login/"), timeout=30_000)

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

        page.wait_for_url(re.compile(r"/mod/quiz/summary\.php\?"))
        page.locator("#frm-finishattempt button[type=submit]").click()
        confirmation = page.get_by_role("dialog").locator('button[data-action="save"]')
        confirmation.click()
        page.wait_for_url(re.compile(r"/mod/quiz/(review|view)\.php\?"))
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


def main(course_id: UUID, owner_id: UUID, student_id: UUID) -> None:
    module_id = seed_module(course_id)
    response = httpx.post(
        f"http://localhost:58000/api/modules/{module_id}/publish-to-moodle",
        headers={"Authorization": f"Bearer {create_access_token(owner_id)}"},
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


if __name__ == "__main__":
    main(*(UUID(value) for value in sys.argv[1:]))
