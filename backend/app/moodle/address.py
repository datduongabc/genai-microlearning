"""Where the backend connects for an address of the local Moodle.

Moodle answers only requests whose Host header is its own address ($CFG->wwwroot, MOODLE_WWWROOT)
and redirects the rest there. On the compose stack that address is http://localhost:8081, which
inside a container is the container itself, while Moodle is reachable at MOODLE_BASE_URL. So a
request for a URL under MOODLE_WWWROOT is sent to MOODLE_BASE_URL with wwwroot's Host header.
URLs of any other LMS are left alone.
"""

import httpx

from app.config import settings


def wwwroot_host() -> str:
    return httpx.URL(settings.moodle_wwwroot).netloc.decode()


def route(url: str) -> tuple[str, dict[str, str]]:
    """The URL to connect to for `url`, and the headers that request needs."""
    if not settings.moodle_base_url.strip() or not settings.moodle_wwwroot.strip():
        return url, {}
    wwwroot, base, target = (httpx.URL(u) for u in (settings.moodle_wwwroot, settings.moodle_base_url, url))
    if _origin(base) == _origin(wwwroot) or _origin(target) != _origin(wwwroot):
        return url, {}
    prefix = wwwroot.path.rstrip("/")
    if target.path != prefix and not target.path.startswith(prefix + "/"):
        return url, {}
    path = base.path.rstrip("/") + target.path[len(prefix):]
    return str(base.copy_with(path=path, query=target.query or None)), {"Host": wwwroot_host()}


def reroute_request(request: httpx.Request) -> None:
    """An httpx request hook applying route()."""
    url, headers = route(str(request.url))
    if headers:
        request.url = httpx.URL(url)
        request.headers.update(headers)


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    default = {"http": 80, "https": 443}.get(url.scheme)
    return url.scheme, url.host, url.port or default
