import os
import re
from uuid import UUID

from app.auth.security import create_access_token
from app.models import Document, DocumentStatus
from playwright.sync_api import Page, expect
from sqlalchemy.orm import Session

TOOL = "http://localhost:58000"


def owner_headers(owner_id: UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(owner_id)}"}


def seed_document(db: Session, course_id: UUID, filename: str) -> Document:
    document = Document(course_id=course_id, filename=filename, status=DocumentStatus.embedded)
    db.add(document)
    db.flush()
    return document


def login(page: Page, username: str = "e2estudent") -> None:
    page.goto(f"{os.environ['MOODLE_BASE_URL']}/login/index.php")
    # Moodle replaces the password field with an empty copy when it adds this button, losing what was typed before.
    expect(page.locator(".toggle-sensitive-btn"), "Trang đăng nhập Moodle tải xong").to_be_visible(timeout=30_000)
    page.locator("#username").fill(username)
    page.locator("#password").fill(os.environ.get("E2E_USER_PASSWORD", "E2e-user-pass-1!"))
    page.locator("#loginbtn").click()
    expect(page, f"Đăng nhập Moodle bằng {username}").not_to_have_url(re.compile("/login/"), timeout=30_000)
