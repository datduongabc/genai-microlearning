import uuid

import pytest
from sqlalchemy import select

from app.auth.security import create_access_token
from app.db import SessionLocal, request_engine
from app.lti import launch as lti
from app.models import (
    Course,
    CourseMember,
    Document,
    FlashcardSet,
    LtiContext,
    LtiDeployment,
    LtiPlatform,
    MediaStatus,
    User,
    Video,
)
from app.moodle import client as moodle
from tests.integration import test_lti_launch
from tests.integration.test_lti_launch import DEPLOYMENT, STUDENT, client, launch, trade

moodle_lms = test_lti_launch.lms


def headers(user_id):
    return {"Authorization": "Bearer " + create_access_token(user_id)}


@pytest.fixture
def media(moodle_lms, monkeypatch):
    with SessionLocal() as db:
        def user(moodle_id=None, **kwargs):
            account = User(email=f"{uuid.uuid4()}@example.com", name="Test", hashed_password="x",
                           moodle_user_id=moodle_id, **kwargs)
            db.add(account)
            db.flush()
            return account.id

        owner, outsider, learner, teacher = user(207007), user(207008), user(can_author=False), user(207009)
        course, other = Course(name="Media", owner_id=owner, moodle_course_id=42), Course(name="Other", owner_id=outsider)
        db.add_all([course, other])
        db.flush()
        doc = Document(course_id=course.id, filename="Hệ điều hành.pdf")
        db.add(doc)
        db.flush()
        db.add_all([CourseMember(course_id=course.id, user_id=learner),
                    CourseMember(course_id=course.id, user_id=teacher, role="teacher")])
        common = {"course_id": course.id, "document_id": doc.id, "output_language": "vi", "model_alias": "gemini-flash"}
        cards = FlashcardSet(**common, status=MediaStatus.draft, focus="Hàng đợi",
                             cards=[{"front": "Câu hỏi", "back": "Trả lời", "citations": []}])
        video = Video(**common, status=MediaStatus.ready, voice_alias="voice-heygen", image_alias="image-nano-banana",
                      rendered_version=1, video_key="videos/x/v1.mp4")
        db.add_all([cards, video])
        db.get(LtiPlatform, moodle_lms.platform_id).links_moodle = True
        deployment = db.scalar(select(LtiDeployment).filter_by(platform_id=moodle_lms.platform_id))
        deployment.deployment_id = "23"
        db.commit()
        ids = {"course": course.id, "other": other.id, "owner": owner, "outsider": outsider, "learner": learner,
               "teacher": teacher, "flashcard-sets": cards.id, "videos": video.id}

    monkeypatch.setattr(moodle, "teacher_courses", lambda _: {"exists": True, "courses": [{"id": 42}, {"id": 43}]})
    monkeypatch.setattr(moodle, "get_course_sections", lambda _: [{"id": 10, "sectionnum": 0}])
    calls = []
    receipts = {}

    def create_lti(*args, **kwargs):
        calls.append((args, kwargs))
        return receipts.setdefault(kwargs["request_id"], 100 + len(receipts))

    monkeypatch.setattr(moodle, "create_lti", create_lti)
    yield ids, calls, receipts
    with SessionLocal() as db:
        db.query(Course).filter(Course.id.in_([ids["course"], ids["other"]])).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_([owner, outsider, learner, teacher])).delete(synchronize_session=False)
        db.commit()


@pytest.mark.parametrize(("route", "item_kind", "name", "section", "expected_section"), [
    ("flashcard-sets", "flashcards", "Flashcard: Hàng đợi", None, 10),
    ("videos", "videos", "Video: Hệ điều hành", 0, 0),
])
def test_media_publishes_with_a_stable_request_and_keeps_its_learner_access_rules(
    media, route, item_kind, name, section, expected_section,
):
    ids, calls, receipts = media
    item_id = ids[route]
    path = f"/{route}/{item_id}"
    learn = f"/learn{path}"
    owner, learner = headers(ids["owner"]), headers(ids["learner"])
    assert client.get(learn, headers=learner).status_code == 404
    assert client.get(path, headers=owner).json()["moodle"] is None

    published = client.post(path + "/publish-to-moodle", headers=owner, json={"section_id": section})
    assert published.status_code == 200, published.text
    assert published.json() == client.get(path, headers=owner).json()
    assert published.json()["moodle"] == {"course_id": 42, "cmid": 100}
    assert published.json()["moodle_course_id"] == 42
    assert published.json()["published_at"]
    assert client.get(learn, headers=learner).status_code == 200
    assert "moodle" not in client.get(learn, headers=learner).json()
    request_id = f"{item_kind}-{item_id.hex}-42"
    assert calls == [((42, name, 23, "tool-client-1", f"{item_kind}/{item_id}"),
                      {"actor_user_id": 207007, "section_id": expected_section, "request_id": request_id})]

    replay = client.post(path + "/publish-to-moodle", headers=owner, json={"section_id": 11})
    assert replay.json() == published.json()
    assert calls[-1][1]["request_id"] == request_id
    del receipts[request_id]
    receipts["other"] = 100
    recreated = client.post(path + "/publish-to-moodle", headers=owner, json={"section_id": 11})
    assert recreated.json()["moodle"] == {"course_id": 42, "cmid": 101}

    hidden = client.post(path + "/unpublish", headers=owner)
    assert hidden.json()["moodle"] == recreated.json()["moodle"]
    assert client.get(learn, headers=learner).status_code == 404
    link = f"/courses/{ids['course']}/link-moodle"
    assert client.delete(link, headers=owner).status_code == 200
    assert client.post(link, headers=owner, json={"moodle_course_id": 43}).status_code == 200
    detail = client.get(path, headers=owner).json()
    assert detail["moodle"] is None and detail["moodle_course_id"] == 43
    new_course = client.post(path + "/publish-to-moodle", headers=owner, json={"section_id": 12})
    assert new_course.status_code == 200, new_course.text
    assert new_course.json()["moodle"] == {"course_id": 43, "cmid": 102}
    assert calls[-1][1]["request_id"] == f"{item_kind}-{item_id.hex}-43"
    assert client.delete(link, headers=owner).status_code == 200
    detail = client.get(path, headers=owner).json()
    assert detail["moodle"] is None and detail["moodle_course_id"] is None


def test_first_learner_launch_uses_the_mapping_created_by_the_publish(media, moodle_lms):
    ids, _, _ = media
    path = f"/flashcard-sets/{ids['flashcard-sets']}"
    response = client.post(path + "/publish-to-moodle", headers=headers(ids["teacher"]), json={})
    assert response.status_code == 200, response.text
    item = f"flashcards/{ids['flashcard-sets']}"
    response = launch(moodle_lms, **{
        **STUDENT, "sub": "207003", lti.CLAIM + "deployment_id": "23", lti.CLAIM + "context": {"id": "42"},
        lti.CLAIM + "custom": {"item": item},
    })
    assert response.status_code == 303, response.text
    assert response.headers["location"].endswith(f"&course={ids['course']}&item={item}")
    session = trade(response).json()
    assert session["course_id"] == str(ids["course"])
    assert client.get(f"/learn{path}", headers={"Authorization": "Bearer " + session["access_token"]}).status_code == 200


@pytest.mark.parametrize("mode", ["unregistered", "ambiguous", "preferred", "conflict"])
def test_publish_resolves_registered_deployments_and_existing_context(media, moodle_lms, mode):
    ids, calls, _ = media
    with SessionLocal() as db:
        if mode == "unregistered":
            db.get(LtiPlatform, moodle_lms.platform_id).links_moodle = False
        if mode in {"ambiguous", "preferred"}:
            db.add(LtiDeployment(platform_id=moodle_lms.platform_id, deployment_id=DEPLOYMENT))
        if mode in {"preferred", "conflict"}:
            db.add(LtiContext(platform_id=moodle_lms.platform_id, deployment_id="23", context_id="42",
                              course_id=ids["other" if mode == "conflict" else "course"]))
        db.commit()

    response = client.post(f"/videos/{ids['videos']}/publish-to-moodle", headers=headers(ids["owner"]), json={})
    assert response.status_code == (200 if mode == "preferred" else 409), response.text
    assert len(calls) == int(mode == "preferred")
    if mode == "conflict":
        assert "một khóa học khác" in response.json()["detail"]


@pytest.mark.parametrize(("route", "model", "missing"), [
    ("flashcard-sets", FlashcardSet, {"cards": []}),
    ("videos", Video, {"video_key": None}),
])
def test_publish_checks_app_and_moodle_rights_and_the_media_state(media, monkeypatch, route, model, missing):
    ids, calls, _ = media
    path = f"/{route}/{ids[route]}"
    assert client.post(path + "/publish-to-moodle", headers=headers(ids["learner"]), json={}).status_code == 403
    assert client.post(path + "/publish-to-moodle", headers=headers(ids["outsider"]), json={}).status_code == 404

    owner = headers(ids["owner"])
    monkeypatch.setattr(moodle, "teacher_courses", lambda _: {"exists": True, "courses": []})
    assert client.post(path + "/publish-to-moodle", headers=owner, json={}).status_code == 403
    with SessionLocal() as db:
        db.get(User, ids["owner"]).moodle_user_id = None
        db.commit()
    assert client.post(path + "/publish-to-moodle", headers=owner, json={}).status_code == 422

    with SessionLocal() as db:
        for key, value in missing.items():
            setattr(db.get(model, ids[route]), key, value)
        db.commit()
    assert client.post(path + "/publish-to-moodle", headers=owner, json={}).status_code == 409
    assert not calls


def test_a_first_launch_while_moodle_makes_the_activity_prevents_publication_to_the_wrong_course(media, moodle_lms, monkeypatch):
    ids, _, _ = media
    with SessionLocal() as db:
        db.get(Course, ids["other"]).moodle_course_id = 42
        db.commit()
    create = moodle.create_lti

    def create_during_launch(*args, **kwargs):
        response = launch(moodle_lms, sub="207008", **{
            lti.CLAIM + "deployment_id": "23", lti.CLAIM + "context": {"id": "42"},
        })
        assert response.status_code == 303, response.text
        assert response.headers["location"].endswith(f"&course={ids['other']}")
        return create(*args, **kwargs)

    monkeypatch.setattr(moodle, "create_lti", create_during_launch)
    path = f"/videos/{ids['videos']}"
    response = client.post(path + "/publish-to-moodle", headers=headers(ids["owner"]), json={})
    assert response.status_code == 409, response.text
    assert "một khóa học khác" in response.json()["detail"] and "xóa hoạt động" in response.json()["detail"]
    detail = client.get(path, headers=headers(ids["owner"])).json()
    assert detail["moodle"] is None and detail["published_at"] is None


@pytest.mark.parametrize("route", ["flashcard-sets", "videos"])
def test_no_database_connection_is_held_while_moodle_answers(media, monkeypatch, route):
    ids, _, _ = media
    held = []

    def answering(answer):
        def call(*args, **kwargs):
            held.append(request_engine.pool.checkedout())
            return answer(*args, **kwargs)
        return call

    for name in ("teacher_courses", "get_course_sections", "create_lti"):
        monkeypatch.setattr(moodle, name, answering(getattr(moodle, name)))
    response = client.post(f"/{route}/{ids[route]}/publish-to-moodle", headers=headers(ids["owner"]), json={})

    assert response.status_code == 200, response.text
    assert held == [0, 0, 0]


def test_an_item_changed_while_moodle_answers_is_checked_again(media, monkeypatch):
    ids, _, _ = media
    create = moodle.create_lti

    def emptied_meanwhile(*args, **kwargs):
        with SessionLocal() as db:
            db.get(FlashcardSet, ids["flashcard-sets"]).cards = []
            db.commit()
        return create(*args, **kwargs)

    monkeypatch.setattr(moodle, "create_lti", emptied_meanwhile)
    path = f"/flashcard-sets/{ids['flashcard-sets']}"
    assert client.post(path + "/publish-to-moodle", headers=headers(ids["owner"]), json={}).status_code == 409
    assert client.get(path, headers=headers(ids["owner"])).json()["published_at"] is None


@pytest.mark.parametrize(("errorcode", "status_code"), [
    ("ltitoolunavailable", 409), ("ltitoolrequiresgrades", 409), ("publishactivitymissing", 409),
    ("nopermissions", 403), ("cannotfindrecord", 502),
])
def test_moodle_failure_leaves_the_item_and_mapping_unpublished(media, moodle_lms, monkeypatch, errorcode, status_code):
    ids, _, _ = media

    def refuse(*args, **kwargs):
        raise moodle.MoodleError("Moodle refused", errorcode)

    monkeypatch.setattr(moodle, "create_lti", refuse)
    if errorcode == "cannotfindrecord":
        monkeypatch.setattr(moodle, "get_course", lambda _: None)
    path = f"/videos/{ids['videos']}"
    teacher = headers(ids["teacher"])
    response = client.post(path + "/publish-to-moodle", headers=teacher, json={})
    assert response.status_code == status_code, response.text
    assert "Moodle refused" not in response.json()["detail"]
    detail = client.get(path, headers=teacher).json()
    assert detail["moodle"] is None and detail["published_at"] is None
    with SessionLocal() as db:
        assert db.scalar(select(LtiContext).filter_by(platform_id=moodle_lms.platform_id, context_id="42")) is None
