"""Where the backend connects for an address of the local Moodle."""

import httpx
import pytest

from app.config import settings
from app.moodle import address


@pytest.fixture
def compose(monkeypatch):
    # As in devops/docker-compose.yml: browsers use wwwroot, containers reach Moodle by service name.
    monkeypatch.setattr(settings, "moodle_wwwroot", "http://localhost:8081")
    monkeypatch.setattr(settings, "moodle_base_url", "http://moodle:80")


def test_an_address_under_wwwroot_goes_to_the_service_with_wwwroot_as_host(compose):
    url, headers = address.route("http://localhost:8081/mod/lti/certs.php?x=1")

    assert url == "http://moodle/mod/lti/certs.php?x=1"
    assert headers == {"Host": "localhost:8081"}


@pytest.mark.parametrize("url", [
    "https://lms.example.edu/mod/lti/certs.php",
    "http://localhost:8082/mod/lti/certs.php",
    "https://localhost:8081/mod/lti/certs.php",
])
def test_any_other_address_is_left_alone(compose, url):
    assert address.route(url) == (url, {})


def test_a_wwwroot_with_a_path_only_covers_that_path(monkeypatch):
    monkeypatch.setattr(settings, "moodle_wwwroot", "http://localhost:8081/moodle")
    monkeypatch.setattr(settings, "moodle_base_url", "http://moodle:80/moodle")

    assert address.route("http://localhost:8081/moodle/mod/lti/token.php") == (
        "http://moodle/moodle/mod/lti/token.php", {"Host": "localhost:8081"})
    assert address.route("http://localhost:8081/other/token.php") == ("http://localhost:8081/other/token.php", {})


@pytest.mark.parametrize("base", ["", "http://localhost:8081"])
def test_nothing_changes_without_a_separate_service_address(monkeypatch, base):
    monkeypatch.setattr(settings, "moodle_wwwroot", "http://localhost:8081")
    monkeypatch.setattr(settings, "moodle_base_url", base)

    assert address.route("http://localhost:8081/mod/lti/certs.php") == ("http://localhost:8081/mod/lti/certs.php", {})


def test_an_httpx_request_is_sent_to_the_service(compose):
    seen = []
    transport = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(200))
    with httpx.Client(transport=transport, event_hooks={"request": [address.reroute_request]}) as client:
        client.get("http://localhost:8081/mod/lti/services.php/42/bindings")

    assert str(seen[0].url) == "http://moodle/mod/lti/services.php/42/bindings"
    assert seen[0].headers["host"] == "localhost:8081"
