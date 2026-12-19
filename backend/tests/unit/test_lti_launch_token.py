import base64
from types import SimpleNamespace

import pytest

from app.lti.launch import LaunchRefused, validate_id_token


def _segment(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_a_deeply_nested_token_is_refused_not_a_server_error():
    # The payload is parsed to find the signing key, before any signature is checked, so anyone can
    # send this. PyJWT before 2.15 let the RecursionError through and the launch answered 500.
    depth = 100_000
    token = ".".join([_segment(b'{"alg":"RS256","kid":"k"}'), _segment(b"[" * depth + b"]" * depth), _segment(b"x")])
    platform = SimpleNamespace(jwks_url="https://lms.example/certs", client_id="tool", issuer="https://lms.example")

    with pytest.raises(LaunchRefused):
        validate_id_token(None, platform, token, "nonce")
