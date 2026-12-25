"""OWASP A07 (Identification & Authentication Failures) — chống brute-force
trên /auth/login bằng rate limit theo IP."""

import inspect
from types import SimpleNamespace

import slowapi.extension
from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.auth.security import decode_token, token_user_id
from app.config import settings

# slowapi 0.1.10, the latest, decides whether a route is async with asyncio.iscoroutinefunction, which Python 3.16
# removes. That is the only thing it uses asyncio for.
slowapi.extension.asyncio = SimpleNamespace(iscoroutinefunction=inspect.iscoroutinefunction)


def build_limiter(storage_uri: str) -> Limiter:
    """key_style="endpoint": slowapi counts per URL by default, and an endpoint such as
    /courses/{id}/chat has a different URL for every course, so each course would get its own
    budget and a user could get past any limit by changing the id.

    in_memory_fallback_enabled: if the shared store is down, each process keeps limiting on its
    own instead of failing every request."""
    return Limiter(key_func=get_remote_address, key_style="endpoint", storage_uri=storage_uri,
                   in_memory_fallback_enabled=True)


limiter = build_limiter(settings.rate_limit_storage_uri)


def shared_address_limit() -> str:
    return f"{settings.shared_address_requests_per_minute}/minute"


def user_or_address(request: Request) -> str:
    """Rate limit key for endpoints behind a login: the user, not the address. People who
    share an address (a campus network, or every request that reaches the container
    through the Docker gateway) must not share a bucket, and one person must not be able
    to escape a limit by changing address. Without a valid token it falls back to the
    address, which is all there is to tell such a client apart."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        user_id = token_user_id(decode_token(token))
        if user_id is not None:
            return f"user:{user_id}"
    return f"ip:{get_remote_address(request)}"
