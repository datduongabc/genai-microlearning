"""The devops configuration files, checked by the programs that consume them: Caddy adapts the
Caddyfile, Docker Compose resolves the compose files, nginx serves the frontend config and
Postgres runs the init script. Each test needs Docker and is skipped without it."""

import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CADDYFILE = REPO_ROOT / "devops" / "caddy" / "Caddyfile"
NGINX_CONF = REPO_ROOT / "frontend" / "nginx.conf"
INIT_MOODLE = REPO_ROOT / "devops" / "db" / "init-moodle.sh"
POSTGRES_IMAGE = "pgvector/pgvector:pg16"

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker")


def _run(*args: str, timeout: int = 180) -> str:
    done = subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout)
    # CalledProcessError leaves stderr out of its message, so a CI log would not say what went wrong.
    assert done.returncode == 0, f"{' '.join(args[:3])} exited {done.returncode}: {done.stderr}"
    return done.stdout


def _caddy_json(env: dict[str, str]) -> dict:
    flags = [arg for key, value in env.items() for arg in ("-e", f"{key}={value}")]
    return json.loads(_run(
        "docker", "run", "--rm", *flags, "-v", f"{CADDYFILE}:/etc/caddy/Caddyfile:ro",
        "caddy:2-alpine", "caddy", "adapt", "--config", "/etc/caddy/Caddyfile",
    ))


def _dials(node) -> list[str]:
    if isinstance(node, dict):
        found = [u["dial"] for u in node.get("upstreams", []) if "dial" in u]
        return found + [d for value in node.values() for d in _dials(value)]
    if isinstance(node, list):
        return [d for item in node for d in _dials(item)]
    return []


def _server(config: dict) -> dict:
    (server,) = config["apps"]["http"]["servers"].values()
    return server


def test_local_https_keeps_https_but_skips_the_redirect_to_port_443():
    server = _server(_caddy_json({}))

    assert server["automatic_https"] == {"disable_redirects": True}
    assert _dials(server) == ["frontend:80"]


def test_an_empty_option_turns_on_full_automatic_https_for_a_public_site():
    server = _server(_caddy_json({"CADDY_AUTO_HTTPS_OPTION": "", "SITE_ADDRESS": "lms.example.com"}))

    assert "automatic_https" not in server


def test_auto_https_off_serves_plain_http():
    server = _server(_caddy_json({"CADDY_AUTO_HTTPS_OPTION": "auto_https off", "SITE_ADDRESS": ":80"}))

    assert server["automatic_https"] == {"disable": True}


def test_the_proxy_follows_frontend_upstream():
    assert _dials(_server(_caddy_json({"FRONTEND_UPSTREAM": "frontend:5173"}))) == ["frontend:5173"]


def _compose(*overrides: str) -> dict:
    files = [arg for name in ("docker-compose.yml", *overrides) for arg in ("-f", f"devops/{name}")]
    output = subprocess.run(
        ["docker", "compose", *files, "--project-directory", ".", "--env-file", "devops/.env.example",
         "config", "--format", "json"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True, timeout=60,
    ).stdout
    return json.loads(output)["services"]


def test_the_default_stack_serves_the_static_frontend_build_over_local_https():
    services = _compose()

    assert services["frontend"]["build"]["target"] == "prod"
    assert services["proxy"]["environment"]["CADDY_AUTO_HTTPS_OPTION"] == "auto_https disable_redirects"
    assert "FRONTEND_UPSTREAM" not in services["proxy"]["environment"]


def test_the_dev_override_puts_vite_behind_the_proxy():
    services = _compose("docker-compose.dev.yml")

    assert services["frontend"]["build"]["target"] == "dev"
    assert services["proxy"]["environment"]["FRONTEND_UPSTREAM"] == "frontend:5173"


@pytest.mark.parametrize("variable", [
    "ENVIRONMENT", "PUBLIC_URL", "SELF_REGISTRATION", "UPLOAD_STORE", "UPLOAD_S3_BUCKET",
    "UPLOAD_S3_PREFIX", "UPLOAD_S3_REGION", "LEARNER_DAILY_CHAT_LIMIT", "CHAT_CONDENSE_MODEL",
    "CHAT_MIN_RERANK_SCORE", "CHAT_CACHE_SECONDS",
])
def test_going_public_settings_reach_the_backend_and_worker(variable):
    services = _compose()

    assert variable in services["backend"]["environment"]
    assert variable in services["worker"]["environment"]


def test_postgres_runs_the_moodle_init_script_on_first_start():
    targets = {v["target"]: v["source"] for v in _compose()["db"]["volumes"] if v["type"] == "bind"}

    assert Path(targets["/docker-entrypoint-initdb.d/01-init-moodle.sh"]) == INIT_MOODLE


@pytest.fixture
def container():
    name = f"devops-config-test-{uuid.uuid4().hex[:8]}"
    yield name
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def _wait_for(command: list[str], seconds: int = 90) -> str:
    deadline = time.monotonic() + seconds
    while True:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode == 0:
            return result.stdout
        if time.monotonic() > deadline:
            raise AssertionError(result.stderr)
        time.sleep(1)


def test_nginx_serves_index_html_for_a_deep_spa_route(container, tmp_path):
    site = tmp_path / "html"
    site.mkdir()
    (site / "index.html").write_text("<div id=root>spa</div>", encoding="utf-8")
    _run("docker", "run", "-d", "--name", container,
         "-v", f"{NGINX_CONF}:/etc/nginx/conf.d/default.conf:ro", "-v", f"{site}:/usr/share/nginx/html:ro",
         "nginx:alpine")

    _run("docker", "exec", container, "nginx", "-t")
    body = _wait_for(["docker", "exec", container, "wget", "-qO-", "http://127.0.0.1/courses/123"])

    assert body == "<div id=root>spa</div>"


def test_init_moodle_creates_a_role_that_can_log_in_to_its_own_database(container):
    _run("docker", "run", "-d", "--name", container,
         "-e", "POSTGRES_USER=owner", "-e", "POSTGRES_PASSWORD=ownerpw", "-e", "POSTGRES_DB=microlearning",
         "-e", "MOODLE_DB_NAME=moodle", "-e", "MOODLE_DB_USER=moodle", "-e", "MOODLE_DB_PASSWORD=it's secret",
         "-v", f"{INIT_MOODLE}:/docker-entrypoint-initdb.d/01-init-moodle.sh:ro", POSTGRES_IMAGE)

    # The init phase listens on the socket only, so a TCP login succeeds once it has finished.
    output = _wait_for([
        "docker", "exec", "-e", "PGPASSWORD=it's secret", container,
        "psql", "-h", "127.0.0.1", "-U", "moodle", "-d", "moodle", "-tAc",
        "SELECT current_user, pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()",
    ])

    assert output.strip() == "moodle|moodle"
