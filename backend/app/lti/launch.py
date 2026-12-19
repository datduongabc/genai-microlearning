"""LTI 1.3 resource link launch, the OIDC third-party initiated login of the 1EdTech Security
Framework:

1. The LMS calls login() with the issuer and a login hint. The tool keeps a state and a nonce
   and sends the browser to the LMS's authorization endpoint with a browser binding cookie.
2. The LMS posts an id_token, a JWT it signed, and the state to launch(). The tool spends the
   browser-bound state, checks the signature against the LMS's published keys and the claims against the
   registration, and maps the person and the course.
3. The browser is sent to the frontend with a launch code, which it trades once for the same
   tokens a password login gives (exchange()).

The short-lived cookie is partitioned so the browser can return it from the LMS iframe.
The state lives in the database, so any API task can finish a launch another one started.

An instructor establishes the course mapping by launching the tool or publishing a media activity.
A learner's launch makes them a member of the mapped course. Without a mapping, the launch is refused.
"""

import hashlib
import logging
import re
import secrets
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import SplitResult, urlencode, urlsplit

import jwt
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.accounts import AccountError, clean_name, normalize_email
from app.auth.security import NO_PASSWORD
from app.config import settings
from app.models import (
    Course,
    CourseMember,
    LtiContext,
    LtiDeployment,
    LtiIdentity,
    LtiLaunchCode,
    LtiLoginState,
    LtiPlatform,
    User,
)
from app.moodle import address

logger = logging.getLogger(__name__)

LOGIN_STATE_TTL = timedelta(minutes=10)
LAUNCH_CODE_TTL = timedelta(seconds=60)
CLOCK_SKEW_SECONDS = 60
JWKS_CACHE_SECONDS = 300

CLAIM = "https://purl.imsglobal.org/spec/lti/claim/"
MEDIA_ITEM = re.compile(r"(?:flashcards|videos)/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
NRPS_CLAIM = "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroleservice"
INSTRUCTOR_ROLES = {
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
    # The short form LTI 1.1 used, which some platforms still send.
    "Instructor",
}
LEARNER_ROLES = {
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner",
    "Learner",
}


class LaunchRefused(Exception):
    """A launch that must not sign anyone in. `message` is shown to the person; `reason` is
    for the log, which says what failed without echoing the token."""

    def __init__(self, reason: str, message: str = "Không mở được công cụ từ Moodle. Hãy thử mở lại hoạt động."):
        super().__init__(reason)
        self.reason = reason
        self.message = message


def http_url(url: str) -> SplitResult | None:
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            _ = parts.port
            return parts
    except ValueError:
        return None
    return None


def _origin(parts: SplitResult) -> tuple[str, str | None, int]:
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    return parts.scheme, parts.hostname, port


def same_origin(url: str, reference: str) -> bool:
    a, b = http_url(url), http_url(reference)
    return a is not None and b is not None and _origin(a) == _origin(b)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def redirect_uri() -> str:
    """Must equal, character for character, a redirect URI registered in the LMS."""
    return f"{settings.public_url.rstrip('/')}/api/lti/launch"


# --- 1. Login initiation


def find_platform(db: Session, issuer: str, client_id: str | None) -> LtiPlatform:
    query = select(LtiPlatform).where(LtiPlatform.issuer == issuer)
    if client_id:
        query = query.where(LtiPlatform.client_id == client_id)
    platforms = db.scalars(query).all()
    # client_id is optional in a login initiation; without it the issuer must be unambiguous.
    if len(platforms) != 1:
        raise LaunchRefused(f"platform issuer={issuer!r} client_id={client_id!r} matched {len(platforms)}")
    return platforms[0]


def login(db: Session, *, issuer: str, login_hint: str, target_link_uri: str | None,
          client_id: str | None, lti_message_hint: str | None, now: datetime | None = None) -> tuple[str, str, str]:
    """Return the authorization URL, state, and browser secret. The caller commits."""
    platform = find_platform(db, issuer, client_id)
    if target_link_uri:
        target, expected = http_url(target_link_uri), http_url(redirect_uri())
        if (target is None or expected is None or _origin(target) != _origin(expected)
                or target.path != expected.path or target.query or target.fragment):
            raise LaunchRefused("target_link_uri is not this tool's launch endpoint")
    browser_secret, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    state = _hash(browser_secret)
    now = now or datetime.now(UTC)
    db.add(LtiLoginState(state_hash=_hash(state), nonce=nonce, platform_id=platform.id,
                         expires_at=now + LOGIN_STATE_TTL))
    params = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": platform.client_id,
        "redirect_uri": redirect_uri(),
        "login_hint": login_hint,
        "state": state,
        "nonce": nonce,
    }
    if lti_message_hint:
        params["lti_message_hint"] = lti_message_hint
    separator = "&" if "?" in platform.auth_login_url else "?"
    return f"{platform.auth_login_url}{separator}{urlencode(params)}", state, browser_secret


def state_matches_browser(state: str, browser_secret: str | None) -> bool:
    return bool(browser_secret and state.isascii() and secrets.compare_digest(state, _hash(browser_secret)))


# --- 2. Launch

_jwks_clients: dict[str, jwt.PyJWKClient] = {}
_jwks_lock = threading.Lock()


def _signing_key(jwks_url: str, token: str):
    """The LMS's key for this token. The key set is cached per URL, and fetched again for a key
    id it does not have, which is how a rotated key is picked up."""
    with _jwks_lock:
        client = _jwks_clients.get(jwks_url)
        if client is None:
            # A local Moodle's own address points back at this container; see app.moodle.address.
            url, headers = address.route(jwks_url)
            client = jwt.PyJWKClient(url, cache_keys=False, lifespan=JWKS_CACHE_SECONDS, timeout=5, headers=headers)
            _jwks_clients[jwks_url] = client
    try:
        return client.get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientError as error:
        raise LaunchRefused(f"signing key: {error}") from error


def _spend_state(db: Session, state: str, now: datetime) -> LtiLoginState:
    # DELETE ... RETURNING: two posts of one state cannot both get it.
    spent = db.execute(
        delete(LtiLoginState).where(LtiLoginState.state_hash == _hash(state)).returning(LtiLoginState)
    ).scalar_one_or_none()
    if spent is None:
        raise LaunchRefused("unknown or used state")
    if spent.expires_at <= now:
        raise LaunchRefused("expired state", "Phiên mở công cụ đã hết hạn. Hãy mở lại hoạt động từ Moodle.")
    return spent


def discard_state(db: Session, state: str) -> None:
    db.execute(delete(LtiLoginState).where(LtiLoginState.state_hash == _hash(state)))


@dataclass
class LaunchClaims:
    sub: str
    deployment_id: str
    context_id: str
    context_title: str
    name: str
    email: str | None
    roles: list[str]
    # The LMS course's Names and Role Provisioning address, when the LMS offers the service.
    memberships_url: str | None = None
    item: str | None = None


def validate_id_token(db: Session, platform: LtiPlatform, id_token: str, nonce: str) -> LaunchClaims:
    try:
        claims = jwt.decode(
            id_token,
            _signing_key(platform.jwks_url, id_token),
            algorithms=["RS256"],
            audience=platform.client_id,
            issuer=platform.issuer,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "sub", "nonce"]},
        )
    except jwt.InvalidTokenError as error:
        raise LaunchRefused(f"id_token: {type(error).__name__}: {error}") from error

    # With several audiences, the token must say it was issued for this tool (OIDC Core 3.1.3.7).
    audience = claims.get("aud")
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != platform.client_id:
        raise LaunchRefused("azp is not this tool")
    token_nonce = claims["nonce"]
    if not isinstance(token_nonce, str) or not token_nonce.isascii() or not secrets.compare_digest(token_nonce, nonce):
        raise LaunchRefused("nonce does not match the login")
    if claims.get(CLAIM + "version") != "1.3.0":
        raise LaunchRefused(f"version {claims.get(CLAIM + 'version')!r}")
    if claims.get(CLAIM + "message_type") != "LtiResourceLinkRequest":
        raise LaunchRefused(f"message_type {claims.get(CLAIM + 'message_type')!r}",
                            "Công cụ chỉ mở được từ một hoạt động trong khóa học.")

    deployment_id = claims.get(CLAIM + "deployment_id")
    if not isinstance(deployment_id, str) or not deployment_id:
        raise LaunchRefused("invalid deployment_id")
    known = db.scalar(select(LtiDeployment.id).where(
        LtiDeployment.platform_id == platform.id, LtiDeployment.deployment_id == deployment_id))
    if known is None:
        raise LaunchRefused("deployment not registered")

    context = claims.get(CLAIM + "context")
    if not isinstance(context, dict) or not isinstance(context.get("id"), str) or not context["id"]:
        raise LaunchRefused("invalid context", "Hãy mở công cụ từ bên trong một khóa học.")
    if any(key in context and not isinstance(context[key], str) for key in ("title", "label")):
        raise LaunchRefused("invalid context title or label")
    roles = claims.get(CLAIM + "roles")
    if not isinstance(roles, list) or any(not isinstance(role, str) for role in roles):
        raise LaunchRefused("invalid roles")
    if CLAIM + "resource_link" in claims:
        link = claims[CLAIM + "resource_link"]
        if not isinstance(link, dict) or not isinstance(link.get("id"), str) or not link["id"]:
            raise LaunchRefused("invalid resource_link")

    nrps = claims.get(NRPS_CLAIM, {})
    if not isinstance(nrps, dict):
        raise LaunchRefused("invalid namesroleservice")
    memberships_url = nrps.get("context_memberships_url")
    if memberships_url is not None:
        if not isinstance(memberships_url, str):
            raise LaunchRefused("invalid context_memberships_url")
        if not same_origin(memberships_url, platform.issuer):
            logger.warning("lti_launch ignores memberships URL outside the registered LMS origin")
            memberships_url = None

    for claim in ("sub", "name", "given_name", "family_name", "email"):
        if claim in claims and not isinstance(claims[claim], str):
            raise LaunchRefused(f"invalid {claim}")
    if not claims["sub"]:
        raise LaunchRefused("empty subject")
    name = claims.get("name") or " ".join(p for p in (claims.get("given_name"), claims.get("family_name")) if p)
    custom = claims.get(CLAIM + "custom")
    item = custom.get("item") if isinstance(custom, dict) else None
    return LaunchClaims(
        sub=claims["sub"],
        deployment_id=deployment_id,
        context_id=context["id"],
        context_title=context.get("title") or context.get("label") or "Khóa học từ LMS",
        name=name or "",
        email=claims.get("email"),
        roles=roles,
        memberships_url=memberships_url,
        item=item if isinstance(item, str) and MEDIA_ITEM.fullmatch(item) else None,
    )


def act_as(db: Session, user_id: uuid.UUID) -> None:
    """From here the request is this user's, under row level security like any signed-in request
    (see app/api/deps.py: SET LOCAL now, and again on every later transaction)."""
    db.info["rls_user_id"] = user_id
    db.execute(text(f"SET LOCAL app.current_user_id = '{uuid.UUID(str(user_id))}'"))


def _moodle_id(value: str) -> int | None:
    if not (value.isascii() and value.isdecimal() and len(value) <= 10):
        return None
    number = int(value)
    return number if 0 < number <= 2_147_483_647 else None


def _user_for(db: Session, platform: LtiPlatform, claims: LaunchClaims, *, instructor: bool) -> User:
    identity = db.scalar(select(LtiIdentity).where(
        LtiIdentity.platform_id == platform.id, LtiIdentity.sub == claims.sub))
    if identity is not None:
        user = db.get(User, identity.user_id)
    else:
        user = None
        moodle_user_id = _moodle_id(claims.sub) if platform.links_moodle else None
        if moodle_user_id is not None:
            # The account that already confirmed this Moodle identity through the plugin is the
            # same person, now confirmed by Moodle's signature as well.
            user = db.scalar(select(User).where(User.moodle_user_id == moodle_user_id))
        if user is None:
            user = _new_user(db, claims, moodle_user_id, can_author=instructor)
        db.add(LtiIdentity(platform_id=platform.id, sub=claims.sub, user_id=user.id))
    if user is None or not user.is_active:
        raise LaunchRefused("account disabled", "Tài khoản đã bị vô hiệu hóa. Vui lòng liên hệ quản trị viên.")
    if instructor and not user.can_author:
        # The LMS says this person teaches a course: a student account that now teaches may author.
        user.can_author = True
    return user


def _new_user(db: Session, claims: LaunchClaims, moodle_user_id: int | None, *, can_author: bool) -> User:
    # The LMS's email is used when it is free. It is never used to join an existing account:
    # nothing in a launch proves the person owns that address here.
    email = None
    if claims.email:
        try:
            email = normalize_email(claims.email)
        except AccountError:
            email = None
        if email and db.scalar(select(User.id).where(User.email == email)) is not None:
            email = None
    try:
        name = clean_name(claims.name)
    except AccountError:
        name = "Giảng viên" if can_author else "Sinh viên"
    user = User(
        email=email or f"lti-{uuid.uuid4().hex}@lti.invalid",
        name=name[:100],
        hashed_password=NO_PASSWORD,
        moodle_user_id=moodle_user_id,
        can_author=can_author,
    )
    db.add(user)
    db.flush()
    return user


def _note_memberships_url(context: LtiContext, claims: LaunchClaims) -> None:
    """Kept from the latest launch that carries one: the LMS may move it, and a context made before the
    tool read member lists gets one this way. A launch without one leaves it alone."""
    if claims.memberships_url and context.memberships_url != claims.memberships_url:
        context.memberships_url = claims.memberships_url


def _course_for(db: Session, platform: LtiPlatform, claims: LaunchClaims, user: User, *, instructor: bool) -> Course:
    context = db.scalar(select(LtiContext).where(
        LtiContext.platform_id == platform.id, LtiContext.deployment_id == claims.deployment_id,
        LtiContext.context_id == claims.context_id))
    if context is not None:
        _note_memberships_url(context, claims)
        role = "teacher" if instructor else "learner"
        course = db.get(Course, context.course_id)
        if course is None:
            # An inactive LTI owner has no course visibility until the LMS restores their role.
            if db.scalar(select(func.set_lti_owner_role(context.course_id, role))):
                return db.get_one(Course, context.course_id)
        elif course.owner_id == user.id:
            if course.lti_owner_role is not None and course.lti_owner_role != role:
                db.scalar(select(func.set_lti_owner_role(course.id, role)))
                db.expire(course, ["lti_owner_role"])
            return course

        db.execute(insert(CourseMember).values(
            course_id=context.course_id, user_id=user.id, role=role, source="lti",
        ).on_conflict_do_update(
            index_elements=[CourseMember.course_id, CourseMember.user_id], set_={"role": role},
            where=(CourseMember.source == "lti") & (CourseMember.role != role),
        ))
        return db.get_one(Course, context.course_id)

    if not instructor:
        raise LaunchRefused("no instructor has opened this context",
                            "Giảng viên chưa thiết lập công cụ cho khóa học này. Hãy thử lại sau.")
    moodle_course_id = _moodle_id(claims.context_id) if platform.links_moodle else None
    course = None
    if moodle_course_id is not None:
        # The lecturer may already have linked a course here to this Moodle course.
        course = db.scalar(select(Course).where(
            Course.owner_id == user.id, Course.moodle_course_id == moodle_course_id).order_by(Course.created_at))
    if course is None:
        course = Course(name=claims.context_title[:200], owner_id=user.id, moodle_course_id=moodle_course_id,
                        lti_owner_role="teacher")
        db.add(course)
        db.flush()
    db.add(LtiContext(platform_id=platform.id, deployment_id=claims.deployment_id,
                      context_id=claims.context_id, course_id=course.id, memberships_url=claims.memberships_url))
    return course


def launch(db: Session, *, id_token: str, state: str, now: datetime | None = None) -> tuple[str, uuid.UUID, str | None]:
    """(launch code, course id, item) for a valid instructor or learner launch. The caller commits."""
    now = now or datetime.now(UTC)
    login_state = _spend_state(db, state, now)
    platform = db.get(LtiPlatform, login_state.platform_id)
    claims = validate_id_token(db, platform, id_token, login_state.nonce)
    instructor = bool(INSTRUCTOR_ROLES.intersection(claims.roles))
    if not instructor and not LEARNER_ROLES.intersection(claims.roles):
        raise LaunchRefused(f"roles {claims.roles!r}", "Công cụ dành cho giảng viên và sinh viên của khóa học.")

    try:
        user = _user_for(db, platform, claims, instructor=instructor)
        act_as(db, user.id)
        course = _course_for(db, platform, claims, user, instructor=instructor)
        db.flush()
    except IntegrityError as error:
        # Two launches of the same new person or course at once: one wins, the other retries.
        raise LaunchRefused(f"concurrent first launch: {error.orig}", "Hãy mở lại hoạt động từ Moodle.") from error

    code = secrets.token_urlsafe(32)
    db.add(LtiLaunchCode(code_hash=_hash(code), user_id=user.id, course_id=course.id, expires_at=now + LAUNCH_CODE_TTL))
    logger.info("lti_launch platform=%s user=%s course=%s", platform.issuer, user.id, course.id)
    return code, course.id, claims.item


# --- 3. Code for tokens


def exchange(db: Session, code: str, now: datetime | None = None) -> tuple[User, uuid.UUID]:
    """The user and course of a launch code, spending it. The caller issues tokens and commits."""
    now = now or datetime.now(UTC)
    spent = db.execute(
        delete(LtiLaunchCode).where(LtiLaunchCode.code_hash == _hash(code)).returning(LtiLaunchCode)
    ).scalar_one_or_none()
    if spent is None or spent.expires_at <= now:
        raise LaunchRefused("unknown, used or expired launch code", "Phiên mở công cụ đã hết hạn. Hãy mở lại hoạt động từ Moodle.")
    user = db.get(User, spent.user_id)
    if user is None or not user.is_active:
        raise LaunchRefused("account disabled", "Tài khoản đã bị vô hiệu hóa. Vui lòng liên hệ quản trị viên.")
    return user, spent.course_id
