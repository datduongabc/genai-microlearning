"""Production config validation per process role (D3) and SSM placeholder normalization (D5)."""

from types import SimpleNamespace

import pytest

from app.config import Settings, settings
from app.retrieval import reranker

STRONG_SECRET = "s" * 40
OWNER_URL = "postgresql+psycopg://microlearning_owner:ownerStrongPass123@db:5432/microlearning"
RUNTIME_URL = "postgresql+psycopg://app_runtime:runtimeStrongPass123@db:5432/microlearning"
WORKER_URL = "postgresql+psycopg://app_worker:workerStrongPass123@db:5432/microlearning"


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    for name in (
        "DATABASE_URL",
        "APP_RUNTIME_DATABASE_URL",
        "APP_WORKER_DATABASE_URL",
        "SECRET_KEY",
        "PROCESS_ROLE",
        "RUN_JOB_WORKER",
    ):
        monkeypatch.delenv(name, raising=False)


def _settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_production_api_role_allows_omitting_worker_database_url():
    cfg = _settings(
        environment="production",
        process_role="api",
        run_job_worker=False,
        secret_key=STRONG_SECRET,
        app_runtime_database_url=RUNTIME_URL,
    )
    assert cfg.process_role == "api"


def test_production_api_role_still_requires_secret_key_and_runtime_url():
    with pytest.raises(ValueError, match="SECRET_KEY"):
        _settings(
            environment="production",
            process_role="api",
            run_job_worker=False,
            secret_key="",
            app_runtime_database_url=RUNTIME_URL,
        )
    with pytest.raises(ValueError, match="APP_RUNTIME_DATABASE_URL"):
        _settings(
            environment="production",
            process_role="api",
            run_job_worker=False,
            secret_key=STRONG_SECRET,
        )


def test_production_api_role_with_in_process_worker_requires_worker_database_url():
    with pytest.raises(ValueError, match="APP_WORKER_DATABASE_URL"):
        _settings(
            environment="production",
            process_role="api",
            run_job_worker=True,
            secret_key=STRONG_SECRET,
            app_runtime_database_url=RUNTIME_URL,
        )


@pytest.mark.parametrize("role", ["worker", "renderer"])
def test_production_worker_and_renderer_roles_allow_omitting_secret_key_and_runtime_url(role):
    cfg = _settings(
        environment="production",
        process_role=role,
        run_job_worker=False,
        app_worker_database_url=WORKER_URL,
    )
    assert cfg.process_role == role


@pytest.mark.parametrize("role", ["worker", "renderer"])
def test_production_worker_and_renderer_roles_still_require_strong_worker_database_url(role):
    with pytest.raises(ValueError, match="APP_WORKER_DATABASE_URL"):
        _settings(
            environment="production",
            process_role=role,
            run_job_worker=False,
        )


def test_production_all_role_keeps_requiring_secret_key_and_both_database_urls():
    with pytest.raises(ValueError, match="APP_WORKER_DATABASE_URL"):
        _settings(
            environment="production",
            secret_key=STRONG_SECRET,
            app_runtime_database_url=RUNTIME_URL,
        )
    cfg = _settings(
        environment="production",
        secret_key=STRONG_SECRET,
        database_url=OWNER_URL,
        app_runtime_database_url=RUNTIME_URL,
        app_worker_database_url=WORKER_URL,
    )
    assert cfg.process_role == "all"


@pytest.mark.parametrize("placeholder", ["unset", "UNSET", "  unset  "])
def test_ssm_unset_placeholder_keys_are_treated_as_absent(placeholder):
    cfg = _settings(
        typesafe_api_key=placeholder,
        moodle_token=placeholder,
        lti_private_key=placeholder,
    )
    assert cfg.typesafe_api_key == ""
    assert cfg.moodle_token == ""
    assert cfg.lti_private_key == ""


def test_unset_typesafe_placeholder_does_not_call_jev(monkeypatch):
    cfg = _settings(typesafe_api_key="unset")
    monkeypatch.setattr(settings, "typesafe_api_key", cfg.typesafe_api_key)
    monkeypatch.setattr(reranker, "_no_key_reported", False)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("placeholder 'unset' must never be sent to TypeSafe")

    monkeypatch.setattr(reranker, "_ask_jev", fail_if_called)
    chunks = [SimpleNamespace(content="a"), SimpleNamespace(content="b")]
    ranked = reranker.rerank_scored("query", chunks)
    assert [c.content for c, _ in ranked] == ["a", "b"]
