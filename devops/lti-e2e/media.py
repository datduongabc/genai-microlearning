"""Open Moodle media activities in the built frontend as a student and as the course owner."""

import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import httpx
from app.db import SessionLocal
from app.models import FlashcardSet, MediaStatus, Video
from app.storage import media_store, staging_dir
from helpers import TOOL, login, owner_headers, seed_document
from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import Page, expect, sync_playwright

FOCUS = "Lập lịch tiến trình"
FRONT = "Bộ lập lịch chọn đối tượng nào?"
BACK = "Tiến trình."
VIDEO_TITLE = "Hàng đợi sẵn sàng"
SCENE_TITLE = "Tiến trình chờ CPU"


def store_video(key: str) -> None:
    ffmpeg = shutil.which("ffmpeg") or get_ffmpeg_exe()
    with TemporaryDirectory(dir=staging_dir()) as directory:
        path = Path(directory) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "testsrc2=size=320x180:rate=24", "-t", "2", "-an",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
            check=True, timeout=30,
        )
        media_store().save(path, key)


def seed_media(course_id: UUID) -> tuple[UUID, UUID]:
    video_id = uuid4()
    key = f"videos/{video_id}/video-e2e.mp4"
    store_video(key)
    with SessionLocal.begin() as db:
        document = seed_document(db, course_id, "lap-lich-tien-trinh-e2e.txt")
        common = {
            "course_id": course_id, "document_id": document.id, "output_language": "vi", "model_alias": "gemini-flash",
        }
        cards = FlashcardSet(
            **common, focus=FOCUS, status=MediaStatus.draft,
            cards=[
                {"front": FRONT, "back": BACK, "citations": [], "author": "lecturer"},
                {"front": "Tiến trình chờ CPU ở đâu?", "back": "Hàng đợi sẵn sàng.", "citations": [],
                 "author": "lecturer"},
            ],
        )
        video = Video(
            **common, id=video_id, focus=VIDEO_TITLE, status=MediaStatus.ready,
            voice_alias="voice-heygen", image_alias="image-nano-banana",
            video_key=key, rendered_version=1, duration_seconds=2,
            rendered_scenes=[{"title": SCENE_TITLE, "start_seconds": 0, "citations": []}],
        )
        db.add_all([cards, video])
        db.flush()
        return cards.id, video.id


@contextmanager
def step(name: str):
    print(f"== {name}", flush=True)
    try:
        yield
    except Exception as error:
        raise RuntimeError(f"Lỗi ở bước {name}") from error


def post(client: httpx.Client, path: str, **kwargs) -> dict:
    response = client.post(path, **kwargs)
    assert response.status_code == 200, f"POST {path} trả về {response.status_code}: {response.text}"
    return response.json()


def publish(client: httpx.Client, path: str, moodle_course_id: int) -> int:
    detail = post(client, f"{path}/publish-to-moodle", json={"section_id": None})
    assert detail["published_at"], "Nội dung chưa được giao cho sinh viên"
    assert detail["moodle"]["course_id"] == moodle_course_id, detail["moodle"]
    return detail["moodle"]["cmid"]


@contextmanager
def open_activity(course_page: Page, moodle_course_id: int, cmid: int, learner_path: str):
    moodle = os.environ["MOODLE_BASE_URL"]
    course_page.goto(f"{moodle}/course/view.php?id={moodle_course_id}")
    # The course index on the left links to it too, once it has loaded.
    activity = course_page.locator(f'a.aalink[href$="/mod/lti/view.php?id={cmid}"]')
    expect(activity, f"Tìm hoạt động Moodle {cmid}").to_be_visible(timeout=30_000)
    with course_page.expect_popup(timeout=30_000) as popup:
        activity.click()
    page = popup.value
    try:
        expect(page, f"Mở trang học từ hoạt động Moodle {cmid}").to_have_url(f"{TOOL}{learner_path}", timeout=30_000)
        yield page
    finally:
        page.close()


def check_card(page: Page) -> None:
    card = page.get_by_role("button").filter(has_text=FRONT)
    expect(card).to_be_visible()
    card.click()
    expect(page.get_by_text(BACK, exact=True)).to_be_visible()


def screenshot(page: Page, filename: str) -> None:
    if directory := os.environ.get("E2E_SCREENSHOTS"):
        path = Path(directory) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path)


def main(course_id: UUID, owner_id: UUID, moodle_course_id: int) -> None:
    with step("Tạo bộ flashcard và video chưa giao"):
        cards_id, video_id = seed_media(course_id)
    cards_api = f"/flashcard-sets/{cards_id}"
    cards_page = f"/learn/{course_id}/flashcards/{cards_id}"
    video_page = f"/learn/{course_id}/videos/{video_id}"

    with httpx.Client(base_url=f"{TOOL}/api", headers=owner_headers(owner_id), timeout=120) as client:
        with step("Đưa mỗi nội dung lên Moodle hai lần"):
            cards_cmid = publish(client, cards_api, moodle_course_id)
            assert publish(client, cards_api, moodle_course_id) == cards_cmid, "Bộ flashcard có hoạt động trùng"
            video_cmid = publish(client, f"/videos/{video_id}", moodle_course_id)
            assert publish(client, f"/videos/{video_id}", moodle_course_id) == video_cmid, "Video có hoạt động trùng"

        with sync_playwright() as playwright:
            with step("Mở Chromium và đăng nhập Moodle bằng tài khoản sinh viên"):
                browser = playwright.chromium.launch()
                student = browser.new_page()
                login(student)
            with (
                step("Sinh viên mở bộ flashcard và lật thẻ đầu tiên"),
                open_activity(student, moodle_course_id, cards_cmid, cards_page) as page,
            ):
                check_card(page)
                screenshot(page, "flashcards.png")
            with (
                step("Sinh viên mở video và tải dữ liệu phát"),
                open_activity(student, moodle_course_id, video_cmid, video_page) as page,
            ):
                expect(page.get_by_role("heading", name=VIDEO_TITLE, exact=True)).to_be_visible()
                expect(page.locator("video")).to_have_js_property("duration", 2, timeout=30_000)
                screenshot(page, "video.png")
            with step("Chủ khóa học mở bộ flashcard trong giao diện sinh viên"):
                teacher = browser.new_page()
                login(teacher, "e2eteacher2")
                with open_activity(teacher, moodle_course_id, cards_cmid, cards_page) as page:
                    expect(page.get_by_role("heading", name=FOCUS, exact=True)).to_be_visible()
            with step("Sinh viên mở hoạt động sau khi giảng viên ngừng giao bộ flashcard"):
                post(client, f"{cards_api}/unpublish")
                with open_activity(student, moodle_course_id, cards_cmid, cards_page) as page:
                    expect(page.get_by_role("alert")).to_contain_text("đã được ẩn")
                    screenshot(page, "flashcards-hidden.png")
            with step("Xóa hoạt động Moodle rồi đưa lại bộ flashcard"):
                subprocess.run(
                    ["docker", "exec", "-u", "www-data", "lti-e2e-moodle", "php", "/e2e/delete_activity.php",
                     str(cards_cmid)], check=True, timeout=60,
                )
                new_cmid = publish(client, cards_api, moodle_course_id)
                assert new_cmid != cards_cmid, f"Hoạt động {cards_cmid} đã xóa vẫn được trả về"
                with open_activity(student, moodle_course_id, new_cmid, cards_page) as page:
                    check_card(page)
                    screenshot(page, "flashcards-recreated.png")


if __name__ == "__main__":
    main(UUID(sys.argv[1]), UUID(sys.argv[2]), int(sys.argv[3]))
