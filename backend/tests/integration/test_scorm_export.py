"""Exporting a module as a SCORM 1.2 package: what an LMS reads from the manifest, what the learner
sees on the page, and the same rules as publishing to Moodle (owner only, no control module, no
question that failed the quality gate). No Moodle link is needed: that is what the package is for."""

import io
import json
import uuid
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from urllib.parse import unquote

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from lxml import etree
from playwright.sync_api import sync_playwright
from pptx import Presentation

from app.auth.security import create_access_token
from app.db import SessionLocal
from app.main import app
from app.models import ComponentType, Course, Document, Module, ModuleComponent, User
from tests.integration.test_moodle_publish_book import (
    EXPLANATION,
    QUIZ_STEM,
    QUIZ_STEM_2,
    Published,
    full_module,
)

client = TestClient(app)
NS = {
    "cp": "http://www.imsproject.org/xsd/imscp_rootv1p1p2",
    "adlcp": "http://www.adlnet.org/xsd/adlcp_rootv1p2",
    "imsmd": "http://www.imsglobal.org/xsd/imsmd_rootv1p2p1",
}
PACKAGE_LANGUAGE = "cp:metadata/imsmd:lom/imsmd:general/imsmd:language"
# The published SCORM 1.2 schemas (ADL, IMS CP 1.1.2, IMS MD 1.2.1) the package ships at its root.
SCORM_SCHEMAS = ["adlcp_rootv1p2.xsd", "ims_xml.xsd", "imscp_rootv1p1p2.xsd", "imsmd_rootv1p2p1.xsd"]
# libxml2 rejects two constructs of those published files that other validators accept: a default xmlns on the
# reserved xml namespace, and an IMS MD wildcard that overlaps its own optional elements (it never matches ours).
_LIBXML2_WORKAROUNDS = {
    "ims_xml.xsd": ('xmlns="http://www.w3.org/XML/1998/namespace"', ""),
    "imsmd_rootv1p2p1.xsd": ('namespace="##any"', 'namespace="##other"'),
}


class _PackagedSchemas(etree.Resolver):
    def __init__(self, archive: zipfile.ZipFile):
        super().__init__()
        self.archive = archive

    def resolve(self, url, pubid, context):
        name = url.rsplit("/", 1)[-1]
        text = self.archive.read(name).decode()
        if name in _LIBXML2_WORKAROUNDS:
            text = text.replace(*_LIBXML2_WORKAROUNDS[name])
        return self.resolve_string(text, context)


def validate_with_packaged_schemas(archive: zipfile.ZipFile) -> None:
    manifest = etree.fromstring(archive.read("imsmanifest.xml"))
    locations = manifest.get("{http://www.w3.org/2001/XMLSchema-instance}schemaLocation").split()
    imports = "".join(
        f'<xsd:import namespace="{namespace}" schemaLocation="package/{location}"/>'
        for namespace, location in zip(locations[::2], locations[1::2], strict=True)
    )
    parser = etree.XMLParser()
    parser.resolvers.add(_PackagedSchemas(archive))
    driver = etree.fromstring(f'<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema">{imports}</xsd:schema>', parser)
    etree.XMLSchema(driver).assertValid(manifest)


@pytest.fixture
def owner():
    p = Published()
    with SessionLocal() as db:
        # Not linked to Moodle: a package must not need it.
        db.get(Course, p.course_id).moodle_course_id = None
        db.commit()
    yield p
    p.cleanup()


def export(p: Published, module_id, headers=None):
    return client.get(f"/modules/{module_id}/scorm.zip", headers=headers or p.headers)


def unpack(response) -> tuple[ET.Element, BeautifulSoup, dict]:
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert sorted(archive.namelist()) == sorted(["imsmanifest.xml", "index.html", *SCORM_SCHEMAS])
    validate_with_packaged_schemas(archive)
    manifest = ET.fromstring(archive.read("imsmanifest.xml"))
    page = BeautifulSoup(archive.read("index.html").decode(), "html.parser")
    data = json.loads(page.find("script", id="module-data").string)
    return manifest, page, data


def test_the_package_is_one_sco_an_lms_can_import(owner):
    response = export(owner, full_module(owner))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert unquote(response.headers["content-disposition"]) == "attachment; filename*=UTF-8''Encapsulation - SCORM.zip"
    manifest, _, data = unpack(response)
    assert manifest.findtext("cp:metadata/cp:schemaversion", namespaces=NS) == "1.2"
    assert manifest.findtext(PACKAGE_LANGUAGE, namespaces=NS) == "vi"
    resource = manifest.find("cp:resources/cp:resource", NS)
    assert resource.get("href") == "index.html"
    assert resource.get(f"{{{NS['adlcp']}}}scormtype") == "sco"
    item = manifest.find("cp:organizations/cp:organization/cp:item", NS)
    assert item.findtext("cp:title", namespaces=NS) == "Encapsulation"
    assert item.findtext("adlcp:masteryscore", namespaces=NS) == str(data["mastery"]) == "80"


def test_the_page_has_the_reading_then_the_practice_then_the_quiz(owner):
    _, page, data = unpack(export(owner, full_module(owner)))

    assert page.html["lang"] == "vi"
    headings = [h.get_text() for h in page.select("main > section > h2")]
    assert headings == ["Mục tiêu học tập", "Nội dung", "Slide", "Khái niệm", "Lợi ích", "Ví dụ", "Luyện tập", "Kiểm tra"]
    # The content's own headings sit under its chapter title.
    assert page.find("h4", string="Định nghĩa") is not None
    text = page.get_text(" ")
    assert "phân tích Encapsulation" in text and "Số dư là private" in text
    assert "PRACTICE-STEM" in page.find(id="practice-0").get_text()
    assert QUIZ_STEM in page.find(id="quiz-0").get_text() and QUIZ_STEM_2 in page.find(id="quiz-1").get_text()
    assert len(page.find(id="quiz-0").find_all("input", type="radio")) == 4
    # The answer key and the explanations are not on the page until the learner answers.
    assert EXPLANATION not in text
    assert [q["correct"] for q in data["quiz"]] == [1, 1]
    # The teacher's edited explanation, as in the Moodle quiz feedback.
    assert EXPLANATION in data["quiz"][0]["explanation"]


def test_generated_text_cannot_add_a_script_to_the_package(owner):
    module_id = owner.module(
        learning_objective="LO",
        components=[
            (ComponentType.content, {"markdown": "<script>alert(2)</script> <img src=x onerror=alert(3)>"}, []),
            (ComponentType.quiz, {"questions": [{"passed": True}]},
             [("<script>alert(4)</script>stem", "</script><script>alert(5)</script>")]),
        ],
    )
    with SessionLocal() as db:
        db.get(Module, module_id).title = '</title><script>alert(1)</script>'
        db.commit()
    archive = zipfile.ZipFile(io.BytesIO(export(owner, module_id).content))
    page = archive.read("index.html").decode()

    soup = BeautifulSoup(page, "html.parser")
    scripts = soup.find_all("script")
    assert [s.get("id") for s in scripts] == ["module-data", None]
    assert "alert" not in scripts[1].string
    assert "</" not in scripts[0].string
    assert soup.find("img") is None and "onerror" not in page.split('<script type="application/json"')[0]
    assert "<script>" not in archive.read("imsmanifest.xml").decode()


def test_module_export_preserves_plain_text_operators_and_generic_types(owner):
    stem = "Tìm cực trị khi 0<x<1 và y>0"
    explanation = "#include <iostream>\nstd::vector<int> v;"
    module_id = owner.module(
        learning_objective="LO",
        components=[
            (ComponentType.content, {"markdown": "Nội dung tham khảo [S1][S2]."}, []),
            (ComponentType.quiz, {"questions": [{"passed": True}]}, [(stem, explanation)]),
        ],
    )
    _, page, data = unpack(export(owner, module_id))
    assert page.select_one("#quiz-0 .stem").get_text() == stem
    assert BeautifulSoup(data["quiz"][0]["explanation"], "html.parser").get_text("\n") == explanation
    assert "[S1]" not in page.get_text() and "[S2]" not in page.get_text()


def test_only_the_owner_can_export(owner):
    module_id = full_module(owner)
    with SessionLocal() as db:
        other = User(email=f"other-{uuid.uuid4()}@example.com", name="O", hashed_password="x", is_admin=False)
        db.add(other)
        db.commit()
        other_id = other.id
    try:
        response = export(owner, module_id, headers={"Authorization": f"Bearer {create_access_token(other_id)}"})
        assert response.status_code == 404
    finally:
        with SessionLocal() as db:
            db.query(User).filter(User.id == other_id).delete()
            db.commit()


def test_a_question_that_failed_the_quality_gate_blocks_the_export(owner):
    module_id = owner.module(
        learning_objective="LO",
        components=[(ComponentType.quiz, {"questions": [{"passed": False, "fail_reason": "hai đáp án đúng"}]},
                     [("stem", "explanation")])],
    )
    response = export(owner, module_id)
    assert response.status_code == 422
    # Named, not explained: the reason is under the question on the page, and a toast holds a line or two.
    assert response.json()["detail"] == (
        "Còn 1 câu hỏi cần xem lại (quiz 1). Lý do ghi dưới từng câu; hãy sửa trước khi xuất gói SCORM."
    )


def test_a_control_module_is_not_exported(owner):
    rag = full_module(owner)
    control = full_module(owner)
    with SessionLocal() as db:
        db.get(Module, control).paired_module_id = rag
        db.get(Module, control).generation_payload = {"use_retrieval": False}
        db.commit()
    assert export(owner, control).status_code == 422


def test_an_empty_module_is_not_exported(owner):
    module_id = owner.module(components=[(ComponentType.content, {"markdown": "  "}, [])])
    assert export(owner, module_id).status_code == 422


def test_a_module_without_questions_is_still_a_valid_package(owner):
    module_id = owner.module(learning_objective="LO", components=[(ComponentType.content, {"markdown": "Bài đọc"}, [])])
    _, page, data = unpack(export(owner, module_id))
    assert data["quiz"] == [] and page.find(id="quiz-submit") is None
    with SessionLocal() as db:
        assert db.query(ModuleComponent).filter(ModuleComponent.module_id == module_id).count() == 1


def test_scorm_english_package_uses_english_labels(owner):
    manifest, page, _ = unpack(export(owner, full_module(owner, generation_payload={"output_language": "en"})))

    assert manifest.findtext(PACKAGE_LANGUAGE, namespaces=NS) == "en"
    assert page.html["lang"] == "en"
    assert [str(h.string) for h in page.select("main > section > h2")][:3] == [
        "Learning objective", "Content", "Slide",
    ]
    assert page.select_one("#quiz-0 legend").get_text() == "Question 1"
    assert page.find(id="quiz-submit").get_text() == "Submit quiz"
    assert page.find(id="lesson-complete") is None


@pytest.mark.parametrize("with_practice", [False, True])
def test_scorm_without_a_quiz_can_report_completion(owner, with_practice):
    components = [(ComponentType.content, {"markdown": "Reading"}, [])]
    if with_practice:
        components.append((ComponentType.practice, {"questions": [{"passed": True}]}, [("Question", "Explanation")]))
    module_id = owner.module(components=components, generation_payload={"output_language": "en"})
    manifest, page, _ = unpack(export(owner, module_id))
    assert manifest.find(".//adlcp:masteryscore", NS) is None

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        learner = browser.new_page()
        learner.set_content(str(page))
        complete = learner.get_by_role("button", name="Mark complete")
        assert complete.is_disabled()
        assert learner.get_by_role("status").inner_text() == "Open the lesson in your LMS to mark it complete."

        learner.evaluate("""() => {
          window.committed = [];
          window.allowCompletion = false;
          const values = {'cmi.core.lesson_status': 'not attempted'};
          window.API = {
            LMSInitialize: () => 'true',
            LMSGetValue: (key) => values[key],
            LMSSetValue: (key, value) => { values[key] = value; return 'true'; },
            LMSCommit: () => {
              if (values['cmi.core.lesson_status'] === 'completed' && !window.allowCompletion) return 'false';
              window.committed.push({...values});
              return 'true';
            },
            LMSFinish: () => 'true',
          };
        }""")
        learner.set_content(str(page))
        assert learner.evaluate("window.committed") == [{"cmi.core.lesson_status": "incomplete"}]
        complete = learner.get_by_role("button", name="Mark complete")
        assert complete.count() == 1
        complete.click()
        assert complete.is_enabled()
        assert learner.get_by_role("status").inner_text() == "Completion could not be saved. Please try again."
        assert learner.evaluate("window.committed")[-1] == {"cmi.core.lesson_status": "incomplete"}
        learner.evaluate("window.allowCompletion = true")
        complete.click()
        assert complete.is_disabled()
        assert learner.get_by_role("status").inner_text() == "Lesson completed."
        assert learner.evaluate("window.committed")[-1] == {"cmi.core.lesson_status": "completed"}


@pytest.fixture
def slides_module():
    with SessionLocal() as db:
        user = User(email=f"slides-{uuid.uuid4()}@example.com", name="T", hashed_password="x", is_admin=False)
        db.add(user)
        db.flush()
        course = Course(name="Slides", owner_id=user.id)
        db.add(course)
        db.flush()
        document = Document(course_id=course.id, filename="slides.txt")
        db.add(document)
        db.flush()
        module = Module(course_id=course.id, document_id=document.id, title='Bài giảng "A/B"')
        db.add(module)
        db.flush()
        ids = user.id, course.id, module.id
        db.commit()
    yield ids[2], {"Authorization": f"Bearer {create_access_token(ids[0])}"}
    with SessionLocal() as db:
        db.query(Course).filter(Course.id == ids[1]).delete(synchronize_session=False)
        db.query(User).filter(User.id == ids[0]).delete(synchronize_session=False)
        db.commit()


def test_exports_slide_titles_and_bullets(slides_module):
    module_id, headers = slides_module
    with SessionLocal() as db:
        db.add(ModuleComponent(module_id=module_id, type=ComponentType.slides, content={
            "slides": [
                {"title": "Khái niệm", "bullets": ["Ý đầu", "Ý thứ hai"]},
                {"title": "Ứng dụng", "bullets": ["Ví dụ"]},
            ],
        }))
        db.commit()

    response = client.get(f"/modules/{module_id}/slides.pptx", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )
    assert unquote(response.headers["content-disposition"]) == (
        'attachment; filename*=UTF-8\'\'Bài giảng "A/B".pptx'
    )
    deck = Presentation(BytesIO(response.content))
    assert len(deck.slides) == 2
    assert [slide.shapes.title.text for slide in deck.slides] == ["Khái niệm", "Ứng dụng"]
    assert [slide.placeholders[1].text for slide in deck.slides] == ["Ý đầu\nÝ thứ hai", "Ví dụ"]
