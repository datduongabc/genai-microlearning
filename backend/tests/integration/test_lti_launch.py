"""LTI 1.3 launch end to end against a fake LMS that signs with a real RSA key and publishes a
real key set. Every refusal here is a way someone could otherwise be signed in as someone else."""

import asyncio
import time
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.auth.security import NO_PASSWORD
from app.config import settings
from app.db import RequestSessionLocal, SessionLocal
from app.jobs.maintenance import purge_old_records
from app.lti import launch as lti
from app.main import app
from app.models import (
    Chunk,
    Course,
    Document,
    DocumentStatus,
    LtiIdentity,
    LtiLaunchCode,
    LtiLoginState,
    LtiPlatform,
    User,
)
from scripts.register_lti_platform import register
from tests.sse import events

client = TestClient(app, base_url="https://tool.example.edu", follow_redirects=False)

ISSUER = "https://lms.example.edu"
CLIENT_ID = "tool-client-1"
DEPLOYMENT = "dep-1"
INSTRUCTOR = "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"
LEARNER = "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"


class FakeLms:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = uuid.uuid4().hex
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        self.jwks = {"keys": [{**jwk, "kid": self.kid, "alg": "RS256", "use": "sig"}]}

    def id_token(self, nonce, *, key=None, kid=None, **overrides):
        now = int(time.time())
        claims = {
            "iss": ISSUER, "aud": CLIENT_ID, "sub": "lms-user-7", "iat": now, "exp": now + 300, "nonce": nonce,
            "name": "Nguyen Van A", "email": "lecturer@lms.example.edu",
            lti.CLAIM + "version": "1.3.0",
            lti.CLAIM + "message_type": "LtiResourceLinkRequest",
            lti.CLAIM + "deployment_id": DEPLOYMENT,
            lti.CLAIM + "roles": [INSTRUCTOR],
            lti.CLAIM + "context": {"id": "course-42", "title": "Hệ điều hành"},
            lti.CLAIM + "resource_link": {"id": "link-1"},
        }
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid or self.kid})


@pytest.fixture
def lms(monkeypatch):
    fake = FakeLms()
    monkeypatch.setattr(settings, "public_url", "https://tool.example.edu")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: fake.jwks)
    lti._jwks_clients.clear()
    with SessionLocal() as db:
        platform = register(db, issuer=ISSUER, client_id=CLIENT_ID, auth_login_url=f"{ISSUER}/auth",
                            jwks_url=f"{ISSUER}/certs", deployments=[DEPLOYMENT], links_moodle=False)
        fake.platform_id = platform.id
    yield fake
    lti._jwks_clients.clear()
    with SessionLocal() as db:
        user_ids = list(db.scalars(select(LtiIdentity.user_id).where(LtiIdentity.platform_id == fake.platform_id)))
        db.query(LtiPlatform).filter(LtiPlatform.id == fake.platform_id).delete()
        db.query(Course).filter(Course.owner_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(LtiLaunchCode).filter(LtiLaunchCode.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.execute(text("DELETE FROM refresh_tokens WHERE user_id = ANY(:ids)"), {"ids": user_ids})
        db.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
        db.commit()


def start_login(**extra):
    params = {"iss": ISSUER, "login_hint": "hint-1", "client_id": CLIENT_ID,
              "target_link_uri": "https://tool.example.edu/api/lti/launch", **extra}
    response = client.get("/lti/login", params=params)
    assert response.status_code == 302, response.text
    query = parse_qs(urlparse(response.headers["location"]).query)
    return {k: v[0] for k, v in query.items()}


def post_launch(id_token, state):
    return client.post("/lti/launch", data={"id_token": id_token, "state": state})


def launch(lms, **claims):
    auth = start_login()
    return post_launch(lms.id_token(auth["nonce"], **claims), auth["state"])


def trade(response):
    fragment = parse_qs(urlparse(response.headers["location"]).fragment)
    return client.post("/lti/session", json={"code": fragment["code"][0]})


def test_an_instructor_launch_signs_in_and_opens_the_course(lms):
    auth = start_login(lti_message_hint="msg-1")
    assert auth["redirect_uri"] == "https://tool.example.edu/api/lti/launch"
    assert (auth["client_id"], auth["login_hint"], auth["lti_message_hint"]) == (CLIENT_ID, "hint-1", "msg-1")
    assert (auth["response_mode"], auth["response_type"], auth["scope"], auth["prompt"]) == (
        "form_post", "id_token", "openid", "none")

    response = post_launch(lms.id_token(auth["nonce"]), auth["state"])

    assert response.status_code == 303, response.text
    location = urlparse(response.headers["location"])
    assert (location.netloc, location.path, location.query) == ("tool.example.edu", "/lti/launch", ""), \
        "the code goes in the fragment, which no server logs"
    session = trade(response)
    assert session.status_code == 200, session.text
    body = session.json()
    assert body["user"]["name"] == "Nguyen Van A"
    assert body["user"]["email"] == "lecturer@lms.example.edu"
    courses = client.get("/courses", headers={"Authorization": f"Bearer {body['access_token']}"}).json()
    assert [(c["id"], c["name"]) for c in courses] == [(body["course_id"], "Hệ điều hành")]
    # The refresh token works like one from a password login.
    assert client.post("/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 200


def test_launching_again_reuses_the_person_and_the_course(lms):
    first = trade(launch(lms)).json()
    second = trade(launch(lms, name="Renamed in LMS")).json()

    assert second["user"]["id"] == first["user"]["id"]
    assert second["course_id"] == first["course_id"]


STUDENT = {"sub": "lms-student-3", "name": "Tran Thi B", "email": "student@lms.example.edu", lti.CLAIM + "roles": [LEARNER]}


def _bearer(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def test_a_learner_before_the_instructor_opened_the_tool_is_refused_and_signed_in_as_no_one(lms):
    response = launch(lms, **STUDENT)

    assert response.status_code == 400
    assert "chưa thiết lập" in response.text
    with SessionLocal() as db:
        assert db.scalar(select(LtiIdentity).where(LtiIdentity.platform_id == lms.platform_id)) is None


def test_a_launch_with_neither_role_is_refused(lms):
    response = launch(lms, **{**STUDENT, lti.CLAIM + "roles": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Mentor"]})

    assert response.status_code == 400


def open_document(course: str) -> str:
    """A document the course's learners may ask about; without one the chat takes no question."""
    with SessionLocal() as db:
        document = Document(course_id=uuid.UUID(course), filename="notes.pdf", status=DocumentStatus.embedded,
                            learner_access=True)
        db.add(document)
        db.flush()
        db.add(Chunk(document_id=document.id, course_id=document.course_id, chunk_index=0, content="Tiến trình."))
        db.commit()
        return str(document.id)


def test_a_learner_joins_the_course_the_instructor_opened_and_can_only_chat(lms, monkeypatch):
    lecturer = trade(launch(lms)).json()
    response = launch(lms, **STUDENT)
    assert response.status_code == 303, response.text
    student = trade(response).json()

    assert student["course_id"] == lecturer["course_id"]
    assert student["user"]["can_author"] is False and lecturer["user"]["can_author"] is True
    assert (student["course_role"], lecturer["course_role"]) == ("member", "owner")
    course, headers = student["course_id"], _bearer(student)
    # Nothing of authoring: no course list, no new course, nothing under the course.
    assert client.get("/courses", headers=headers).json() == []
    assert client.post("/courses", json={"name": "Mine"}, headers=headers).status_code == 403
    chat, greeting = f"/courses/{course}/chat/stream", {"message": "Xin chào!"}
    # A course with nothing open to its learners takes no question.
    assert client.post(chat, json=greeting, headers=headers).status_code == 409
    document_id = open_document(course)
    owner = _bearer(lecturer)
    for method, path in (("get", f"/documents?course_id={course}"), ("get", f"/modules?document_id={document_id}"),
                         ("post", f"/modules/generate?document_id={document_id}")):
        assert getattr(client, method)(path, headers=headers).status_code == 404, path
        # The lecturer reaches the same one, so the student's 404 is a refusal, not a wrong path.
        assert getattr(client, method)(path, headers=owner).status_code not in (404, 405), path
    # A greeting is answered without a model call.
    answer = client.post(chat, json=greeting, headers=headers)
    assert answer.status_code == 200, answer.text
    assert [name for name, _ in events(answer)][-1] == "done"
    latest = client.get(f"/courses/{course}/chat/latest", headers=headers).json()
    assert latest["session_id"] == dict(events(answer))["session"]["session_id"]
    # The lecturer does not read the student's chat.
    assert client.get(f"/courses/{course}/chat/latest", headers=_bearer(lecturer)).json()["session_id"] is None
    assert client.get(f"/courses/{course}/chat/{latest['session_id']}/history",
                      headers=_bearer(lecturer)).status_code == 404


def test_a_learner_launching_again_stays_one_member(lms):
    trade(launch(lms))
    first = trade(launch(lms, **STUDENT)).json()
    second = trade(launch(lms, **STUDENT)).json()

    assert second["user"]["id"] == first["user"]["id"]
    with SessionLocal() as db:
        assert db.scalar(text("SELECT count(*) FROM course_members WHERE user_id = :u"), {"u": first["user"]["id"]}) == 1


def test_a_learner_has_a_daily_chat_limit(lms, monkeypatch):
    monkeypatch.setattr(settings, "learner_daily_chat_limit", 1)
    lecturer = trade(launch(lms)).json()
    student = trade(launch(lms, **STUDENT)).json()
    course = student["course_id"]
    # Refused with nothing open to ask about, which must not use up the day's one message.
    assert client.post(f"/courses/{course}/chat/stream", json={"message": "Xin chào!"},
                       headers=_bearer(student)).status_code == 409
    open_document(course)

    # Greetings: counted like any message, and answered without a model.
    assert client.post(f"/courses/{course}/chat/stream", json={"message": "Xin chào!"},
                       headers=_bearer(student)).status_code == 200
    refused = client.post(f"/courses/{course}/chat/stream", json={"message": "Cảm ơn"}, headers=_bearer(student))
    assert refused.status_code == 429
    # Lecturers are not counted.
    for message in ("Xin chào!", "Cảm ơn"):
        assert client.post(f"/courses/{course}/chat/stream", json={"message": message},
                           headers=_bearer(lecturer)).status_code == 200


def test_a_learner_keeps_the_message_when_the_answer_fails(lms, monkeypatch):
    monkeypatch.setattr(settings, "learner_daily_chat_limit", 1)
    trade(launch(lms))
    student = trade(launch(lms, **STUDENT)).json()
    course = student["course_id"]
    open_document(course)

    async def provider_down(*_args, **_kwargs):
        raise RuntimeError("provider down")

    with monkeypatch.context() as patched:
        patched.setattr("app.api.chat.condense_query_streamed", provider_down)
        failed = client.post(f"/courses/{course}/chat/stream", json={"message": "a"}, headers=_bearer(student))
    assert [name for name, _ in events(failed)][-1] == "error"

    answered = client.post(f"/courses/{course}/chat/stream", json={"message": "Xin chào!"}, headers=_bearer(student))
    assert answered.status_code == 200
    assert [name for name, _ in events(answered)][-1] == "done"
    assert client.post(f"/courses/{course}/chat/stream", json={"message": "Cảm ơn"},
                       headers=_bearer(student)).status_code == 429


def test_an_instructor_launch_makes_a_student_account_an_author(lms):
    trade(launch(lms))
    trade(launch(lms, **STUDENT))

    teaching = trade(launch(lms, **{**STUDENT, lti.CLAIM + "roles": [INSTRUCTOR],
                                    lti.CLAIM + "context": {"id": "course-99", "title": "Mạng máy tính"}})).json()

    assert teaching["user"]["can_author"] is True
    assert [c["name"] for c in client.get("/courses", headers=_bearer(teaching)).json()] == ["Mạng máy tính"]


def test_an_author_who_takes_a_course_as_learner_is_a_member_of_it(lms):
    """A lecturer with an account here who studies in another lecturer's LMS course: the launch opens that course's
    chat, not the author pages, where everything would answer 404."""
    trade(launch(lms))
    own = trade(launch(lms, sub="lms-user-9", name="Other lecturer", email="other@lms.example.edu",
                       **{lti.CLAIM + "context": {"id": "course-77", "title": "Của mình"}})).json()
    assert own["course_role"] == "owner"

    studying = trade(launch(lms, sub="lms-user-9", **{lti.CLAIM + "roles": [LEARNER]})).json()

    assert studying["user"]["id"] == own["user"]["id"]
    assert studying["user"]["can_author"] is True
    assert studying["course_role"] == "member"
    assert studying["course_id"] != own["course_id"]


def test_a_member_the_lms_makes_an_instructor_teaches_the_course_without_owning_it(lms):
    """The LMS signs the role, so a student it now lists as an instructor of the same course (a teaching
    assistant) teaches it here too; the course stays the lecturer's."""
    first = trade(launch(lms)).json()
    assert trade(launch(lms, **STUDENT)).json()["course_role"] == "member"

    taught = trade(launch(lms, **{**STUDENT, lti.CLAIM + "roles": [INSTRUCTOR]})).json()

    assert taught["course_id"] == first["course_id"] and taught["course_role"] == "owner"
    assert client.delete(f"/courses/{taught['course_id']}", headers=_bearer(taught)).status_code == 403


@pytest.mark.parametrize("change", [
    "other_key", "unknown_kid", "wrong_audience", "wrong_issuer", "expired", "wrong_nonce",
    "unknown_deployment", "old_version", "deep_linking", "no_context", "two_audiences_no_azp",
])
def test_a_token_that_does_not_hold_is_refused(lms, change):
    auth = start_login()
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    token = {
        "other_key": lambda: lms.id_token(auth["nonce"], key=other),
        "unknown_kid": lambda: lms.id_token(auth["nonce"], key=other, kid="not-published"),
        "wrong_audience": lambda: lms.id_token(auth["nonce"], aud="another-tool"),
        "wrong_issuer": lambda: lms.id_token(auth["nonce"], iss="https://evil.example"),
        "expired": lambda: lms.id_token(auth["nonce"], iat=now - 3600, exp=now - 600),
        "wrong_nonce": lambda: lms.id_token("a-nonce-from-another-login"),
        "unknown_deployment": lambda: lms.id_token(auth["nonce"], **{lti.CLAIM + "deployment_id": "dep-9"}),
        "old_version": lambda: lms.id_token(auth["nonce"], **{lti.CLAIM + "version": "1.1"}),
        "deep_linking": lambda: lms.id_token(auth["nonce"], **{lti.CLAIM + "message_type": "LtiDeepLinkingRequest"}),
        "no_context": lambda: lms.id_token(auth["nonce"], **{lti.CLAIM + "context": None}),
        "two_audiences_no_azp": lambda: lms.id_token(auth["nonce"], aud=[CLIENT_ID, "another-tool"]),
    }[change]()

    response = post_launch(token, auth["state"])

    assert response.status_code == 400, response.text
    with SessionLocal() as db:
        assert db.scalar(select(LtiIdentity).where(LtiIdentity.platform_id == lms.platform_id)) is None


def test_a_state_works_once_even_when_its_launch_was_refused(lms):
    auth = start_login()
    assert post_launch(lms.id_token(auth["nonce"], **{lti.CLAIM + "roles": [LEARNER]}), auth["state"]).status_code == 400

    # The same login again with a token that would pass: the state is spent.
    assert post_launch(lms.id_token(auth["nonce"]), auth["state"]).status_code == 400


def test_a_replayed_launch_is_refused(lms):
    auth = start_login()
    token = lms.id_token(auth["nonce"])
    assert post_launch(token, auth["state"]).status_code == 303
    assert post_launch(token, auth["state"]).status_code == 400


def test_a_state_never_issued_is_refused(lms):
    auth = start_login()
    assert post_launch(lms.id_token(auth["nonce"]), "made-up-state").status_code == 400


def test_a_state_past_its_ten_minutes_is_refused_at_launch(lms):
    auth = start_login()
    with SessionLocal() as db:
        mine = {"p": lms.platform_id}
        lifetime = db.scalar(text("SELECT expires_at - now() FROM lti_login_states WHERE platform_id = :p"), mine)
        assert timedelta(minutes=9, seconds=50) < lifetime <= timedelta(minutes=10)
        db.execute(text("UPDATE lti_login_states SET expires_at = now() - interval '1 second' WHERE platform_id = :p"), mine)
        db.commit()

    # A token that would otherwise pass, so the expiry alone refuses it.
    response = post_launch(lms.id_token(auth["nonce"]), auth["state"])

    assert response.status_code == 400
    assert "hết hạn" in response.text
    with SessionLocal() as db:
        assert db.scalar(select(LtiIdentity).where(LtiIdentity.platform_id == lms.platform_id)) is None


def test_a_launch_code_lives_sixty_seconds(lms):
    launch(lms)
    with SessionLocal() as db:
        lifetime = db.scalar(text("SELECT max(expires_at) - now() FROM lti_launch_codes"))
    assert timedelta(seconds=50) < lifetime <= timedelta(seconds=60)


def test_a_launch_code_works_once(lms):
    response = launch(lms)
    assert trade(response).status_code == 200
    assert trade(response).status_code == 401


def test_an_expired_launch_code_is_refused(lms):
    response = launch(lms)
    with SessionLocal() as db:
        db.execute(text("UPDATE lti_launch_codes SET expires_at = now() - interval '1 second'"))
        db.commit()
    assert trade(response).status_code == 401


def test_an_lms_account_has_no_password_to_sign_in_with(lms):
    email = trade(launch(lms)).json()["user"]["email"]
    with SessionLocal() as db:
        stored = db.scalar(select(User.hashed_password).where(User.email == email))
    assert stored == NO_PASSWORD
    # The timing sentinel's own password must not open it either.
    for password in ("Timing sentinel local login", NO_PASSWORD):
        assert client.post("/auth/login", json={"email": email, "password": password}).status_code == 401


def test_the_lms_email_never_joins_an_existing_account(lms):
    with SessionLocal() as db:
        local = User(email="lecturer@lms.example.edu", name="Someone else", hashed_password="x")
        db.add(local)
        db.commit()
        local_id = local.id
    try:
        body = trade(launch(lms)).json()
        assert body["user"]["id"] != str(local_id)
        assert body["user"]["email"].endswith("@lti.invalid")
    finally:
        with SessionLocal() as db:
            db.query(User).filter(User.id == local_id).delete()
            db.commit()


def test_a_second_instructor_teaches_the_course_without_owning_it(lms):
    first = trade(launch(lms)).json()

    second = trade(launch(lms, sub="lms-user-8", name="Second lecturer", email="second@lms.example.edu")).json()

    # The same course, opened on the authoring page: they write under it as the first lecturer does.
    assert second["course_id"] == first["course_id"] and second["course_role"] == "owner"
    headers = {"Authorization": f"Bearer {second['access_token']}"}
    course_id = second["course_id"]
    assert [c["id"] for c in client.get("/courses", headers=headers).json()] == [course_id]
    assert client.get("/documents", params={"course_id": course_id}, headers=headers).status_code == 200
    # The course itself stays the first lecturer's.
    renamed = client.patch(f"/courses/{course_id}", json={"name": "Taken over"}, headers=headers)
    assert renamed.status_code == 403 and "Chỉ giảng viên đã tạo" in renamed.json()["detail"]
    assert client.delete(f"/courses/{course_id}", headers=headers).status_code == 403


def test_the_project_moodle_confirms_the_moodle_account_and_course(lms):
    with SessionLocal() as db:
        db.get(LtiPlatform, lms.platform_id).links_moodle = True
        linked = User(email=f"moodle-{uuid.uuid4().hex[:6]}@example.com", name="Linked", hashed_password="x",
                      moodle_user_id=7007)
        db.add(linked)
        db.flush()
        existing = Course(name="Linked before", owner_id=linked.id, moodle_course_id=42)
        db.add(existing)
        db.commit()
        linked_id, existing_id = linked.id, existing.id
    try:
        body = trade(launch(lms, sub="7007", **{lti.CLAIM + "context": {"id": "42", "title": "HĐH"}})).json()

        # The account that confirmed Moodle user 7007 through the plugin, and its course for Moodle course 42.
        assert body["user"]["id"] == str(linked_id)
        assert body["course_id"] == str(existing_id)
    finally:
        with SessionLocal() as db:
            db.query(LtiIdentity).filter(LtiIdentity.user_id == linked_id).delete()
            db.query(Course).filter(Course.owner_id == linked_id).delete()
            db.execute(text("DELETE FROM refresh_tokens WHERE user_id = :id"), {"id": linked_id})
            db.query(User).filter(User.id == linked_id).delete()
            db.commit()


def test_a_new_moodle_lecturer_gets_the_moodle_ids(lms):
    with SessionLocal() as db:
        db.get(LtiPlatform, lms.platform_id).links_moodle = True
        db.commit()
    body = trade(launch(lms, sub="7008", **{lti.CLAIM + "context": {"id": "43", "title": "Mạng"}})).json()
    with SessionLocal() as db:
        assert db.get(User, uuid.UUID(body["user"]["id"])).moodle_user_id == 7008
        assert db.get(Course, uuid.UUID(body["course_id"])).moodle_course_id == 43


def test_login_is_refused_for_an_unknown_lms_or_another_tool(lms):
    assert client.get("/lti/login", params={"iss": "https://unknown.example", "login_hint": "x"}).status_code == 400
    assert client.get("/lti/login", params={"iss": ISSUER, "login_hint": "x", "client_id": CLIENT_ID,
                                            "target_link_uri": "https://other-tool.example/launch"}).status_code == 400


def test_login_also_accepts_a_form_post(lms):
    response = client.post("/lti/login", data={"iss": ISSUER, "login_hint": "x", "client_id": CLIENT_ID})
    assert response.status_code == 302


def test_the_refusal_page_can_be_shown_inside_the_lms(lms):
    response = launch(lms, **{lti.CLAIM + "roles": [LEARNER]})
    assert "frame-ancestors *" in response.headers["content-security-policy"]
    assert "x-frame-options" not in response.headers
    # Everything else keeps refusing to be framed.
    assert client.get("/health").headers["x-frame-options"] == "DENY"


def test_the_tool_key_set_is_published(monkeypatch):
    # A developer's devops/.env may hold a real key.
    monkeypatch.setattr(settings, "lti_private_key", "")
    assert client.get("/lti/jwks").json() == {"keys": []}


def test_expired_logins_and_codes_are_purged(lms):
    start_login()
    launch(lms)
    with SessionLocal() as db:
        db.execute(text("UPDATE lti_login_states SET expires_at = now() - interval '1 second'"))
        db.execute(text("UPDATE lti_launch_codes SET expires_at = now() - interval '1 second'"))
        db.commit()

    assert purge_old_records()["lti"] >= 2

    with SessionLocal() as db:
        assert db.query(LtiLoginState).count() == 0
        assert db.query(LtiLaunchCode).count() == 0


def test_requests_cannot_register_a_platform():
    with RequestSessionLocal() as db, pytest.raises(Exception, match="permission denied"):
        db.add(LtiPlatform(issuer="https://evil.example", client_id="x", auth_login_url="https://e/a",
                           jwks_url="https://e/c"))
        db.flush()


def test_login_issues_a_partitioned_browser_cookie(lms):
    response = client.get("/lti/login", params={"iss": ISSUER, "login_hint": "hint-1", "client_id": CLIENT_ID})

    assert response.status_code == 302
    cookie = response.headers["set-cookie"].lower()
    assert all(attr in cookie for attr in ("secure", "httponly", "samesite=none", "partitioned"))
    assert "no-store" in response.headers["cache-control"]


def test_launch_requires_browser_binding_before_validating_the_token(lms, monkeypatch):
    def unexpected_validation(*args, **kwargs):
        pytest.fail("the token was read before the browser binding was checked")

    monkeypatch.setattr(lti, "validate_id_token", unexpected_validation)
    auth = start_login()
    other_browser = TestClient(app, follow_redirects=False)
    response = other_browser.post("/lti/launch", data={"id_token": "unused", "state": auth["state"]})

    assert response.status_code == 400
    with SessionLocal() as db:
        assert db.get(LtiLoginState, lti._hash(auth["state"])) is not None


def test_login_runs_database_work_off_the_event_loop(lms, monkeypatch):
    find_platform = lti.find_platform

    def check_thread(*args):
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        return find_platform(*args)

    monkeypatch.setattr(lti, "find_platform", check_thread)
    start_login()


def test_removed_signing_keys_are_refused_after_the_key_set_expires(lms, monkeypatch):
    assert launch(lms).status_code == 303
    key_set_cache = lti._jwks_clients[f"{ISSUER}/certs"].jwk_set_cache
    monkeypatch.setattr(key_set_cache, "is_expired", lambda: True)
    key_set_cache.put(jwt.PyJWKSet.from_dict(lms.jwks))
    lms.jwks = FakeLms().jwks

    assert launch(lms).status_code == 400


@pytest.mark.parametrize("subject", ["lms-user-7", "lms-user-8"])
def test_a_previous_instructor_launching_as_learner_loses_author_access(lms, subject):
    trade(launch(lms))
    was_teacher = trade(launch(lms, sub=subject)).json()
    assert was_teacher["course_role"] == "owner"

    learner = trade(launch(lms, sub=subject, **{lti.CLAIM + "roles": [LEARNER]})).json()

    course_id = learner["course_id"]
    assert learner["course_role"] == "member"
    assert client.get("/documents", params={"course_id": course_id}, headers=_bearer(was_teacher)).status_code == 404
    assert client.patch(f"/courses/{course_id}", json={"name": "Renamed"}, headers=_bearer(was_teacher)).status_code == 404
    assert client.get(f"/courses/{course_id}/chat/latest", headers=_bearer(learner)).status_code == 200
    assert trade(launch(lms, sub=subject)).json()["course_role"] == "owner"


@pytest.mark.parametrize(("claim", "value"), [
    (lti.CLAIM + "context", ["unexpected"]),
    (lti.CLAIM + "context", {"id": ["unexpected"]}),
    (lti.CLAIM + "roles", {"Instructor": True}),
    (lti.NRPS_CLAIM, ["unexpected"]),
    ("given_name", ["unexpected"]),
    (lti.CLAIM + "deployment_id", ""),
    (lti.CLAIM + "deployment_id", 7),
    (lti.CLAIM + "context", {"id": "course-42", "title": ["unexpected"]}),
    (lti.CLAIM + "context", {"id": "course-42", "label": 42}),
    (lti.CLAIM + "resource_link", {"id": ""}),
    (lti.CLAIM + "resource_link", "link-1"),
    (lti.NRPS_CLAIM, {"context_memberships_url": ["https://lms.example.edu/members"]}),
    ("sub", ""),
])
def test_a_malformed_claim_is_refused(lms, claim, value):
    overrides = {claim: value}
    if claim == "given_name":
        overrides["name"] = None
    assert launch(lms, **overrides).status_code == 400


@pytest.mark.parametrize("target", [
    "https://tool.example.edu/wrong-path",
    "https://tool.example.edu:8443/api/lti/launch",
    "https://tool.example.edu:invalid/api/lti/launch",
])
def test_login_checks_the_origin_and_path_of_the_target(lms, target):
    response = client.get("/lti/login", params={"iss": ISSUER, "login_hint": "x", "target_link_uri": target})
    assert response.status_code == 400


def test_register_rejects_plain_http_outside_local_moodle():
    with SessionLocal() as db, pytest.raises(SystemExit, match="must be https"):
        register(db, issuer=ISSUER, client_id=CLIENT_ID, auth_login_url="http://moodle.example.edu/auth",
                 jwks_url=f"{ISSUER}/certs", deployments=[DEPLOYMENT], links_moodle=False)


def test_the_key_set_of_a_local_moodle_is_fetched_inside_docker(lms, monkeypatch):
    # Compose: the LMS's own address is localhost, which inside the container is the container.
    monkeypatch.setattr(settings, "moodle_wwwroot", ISSUER)
    monkeypatch.setattr(settings, "moodle_base_url", "http://moodle:80")
    fetched = []
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: fetched.append((self.uri, self.headers)) or lms.jwks)

    assert trade(launch(lms)).status_code == 200

    assert fetched == [("http://moodle/certs", {"Host": ISSUER.removeprefix("https://")})]


def test_a_bound_browser_with_a_state_already_spent_is_refused(lms):
    # The cookie still matches, but the state row is gone (a second post of the same login).
    auth = start_login()
    with SessionLocal() as db:
        db.execute(text("DELETE FROM lti_login_states WHERE platform_id = :p"), {"p": lms.platform_id})
        db.commit()

    assert post_launch(lms.id_token(auth["nonce"]), auth["state"]).status_code == 400
    with SessionLocal() as db:
        assert db.scalar(select(LtiIdentity).where(LtiIdentity.platform_id == lms.platform_id)) is None


def _set_active(lms, active):
    with SessionLocal() as db:
        user_id = db.scalar(select(LtiIdentity.user_id).where(LtiIdentity.platform_id == lms.platform_id))
        db.get(User, user_id).is_active = active
        db.commit()


def test_a_disabled_account_cannot_launch_again(lms):
    assert launch(lms).status_code == 303
    _set_active(lms, False)

    response = launch(lms)

    assert response.status_code == 400
    assert "vô hiệu hóa" in response.text


def test_an_account_disabled_after_its_launch_cannot_trade_the_code(lms):
    response = launch(lms)
    assert response.status_code == 303
    _set_active(lms, False)

    refused = trade(response)

    assert refused.status_code == 401
    assert "access_token" not in refused.json()


def test_an_unusable_lms_email_or_name_still_gives_a_working_account(lms):
    response = launch(lms, email="not an email", name="   ", given_name=None, family_name=None)

    assert trade(response).status_code == 200
    with SessionLocal() as db:
        user_id = db.scalar(select(LtiIdentity.user_id).where(LtiIdentity.platform_id == lms.platform_id))
        user = db.get(User, user_id)
        assert user.email.endswith("@lti.invalid")
        assert user.name == "Giảng viên"


def test_a_concurrent_first_launch_is_refused_and_leaves_nothing(lms, monkeypatch):
    def collide(*args, **kwargs):
        raise IntegrityError("INSERT INTO courses", {}, Exception("duplicate key"))
    monkeypatch.setattr(lti, "_course_for", collide)

    response = launch(lms)

    assert response.status_code == 400
    assert "mở lại hoạt động" in response.text
    with SessionLocal() as db:
        assert db.scalar(select(LtiIdentity).where(LtiIdentity.platform_id == lms.platform_id)) is None


@pytest.mark.parametrize(("custom", "expected"), [
    ({"item": "flashcards/00000000-0000-0000-0000-000000000001"}, "flashcards/00000000-0000-0000-0000-000000000001"),
    ({"item": "videos/00000000-0000-0000-0000-000000000002"}, "videos/00000000-0000-0000-0000-000000000002"),
    ({"item": "videos/00000000-0000-0000-0000-000000000002\n"}, None),
    ({"item": "videos/../not-an-item"}, None),
    ({"item": ["videos/00000000-0000-0000-0000-000000000002"]}, None),
    ("item=videos/00000000-0000-0000-0000-000000000002", None),
    (None, None),
])
def test_custom_media_item_only_changes_the_launch_destination(lms, custom, expected):
    response = launch(lms, **{lti.CLAIM + "custom": custom})

    assert response.status_code == 303, response.text
    fragment = parse_qs(urlparse(response.headers["location"]).fragment)
    assert fragment.get("item") == ([expected] if expected else None)
    assert trade(response).json()["course_id"] == fragment["course"][0]
