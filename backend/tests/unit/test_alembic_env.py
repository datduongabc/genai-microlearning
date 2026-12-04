"""B19: Alembic reads DATABASE_URL from exported env first, then the shared devops/.env."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import config as app_config

BACKEND = Path(__file__).resolve().parents[2]
ALEMBIC_ENV = BACKEND / "alembic" / "env.py"
ALEMBIC_INI = BACKEND / "alembic.ini"
INITIAL_MIGRATION = BACKEND / "alembic" / "versions" / "0001_initial_schema.py"


class _NoopCtx:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _run_alembic_env_offline(monkeypatch, *, ini_url: str = "") -> str:
    """Execute alembic/env.py in offline mode and return the URL it resolved."""
    import alembic.context

    captured: dict[str, str] = {}
    fake_config = SimpleNamespace(
        config_file_name=None,
        config_ini_section="alembic",
        get_main_option=lambda key: ini_url if key == "sqlalchemy.url" else None,
        get_section=lambda *args, **kwargs: {},
    )
    monkeypatch.setattr(alembic.context, "config", fake_config, raising=False)
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: True, raising=False)
    monkeypatch.setattr(alembic.context, "configure", lambda **kwargs: captured.update(url=kwargs["url"]), raising=False)
    monkeypatch.setattr(alembic.context, "begin_transaction", _NoopCtx, raising=False)
    monkeypatch.setattr(alembic.context, "run_migrations", lambda: None, raising=False)

    spec = importlib.util.spec_from_file_location("alembic_env_under_test", ALEMBIC_ENV)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return captured["url"]


def test_alembic_ini_has_no_broken_placeholder_url():
    text = ALEMBIC_INI.read_text(encoding="utf-8")
    assert "driver://user:pass@localhost/dbname" not in text


def test_alembic_reads_database_url_from_shared_devops_env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DATABASE_URL=postgresql+psycopg://owner:fromfile@127.0.0.1:5432/microlearning\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(app_config, "_ENV_FILE", env_file)

    assert _run_alembic_env_offline(monkeypatch) == "postgresql+psycopg://owner:fromfile@127.0.0.1:5432/microlearning"


def test_exported_database_url_overrides_devops_env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DATABASE_URL=postgresql+psycopg://owner:fromfile@127.0.0.1:5432/microlearning\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://owner:exported@127.0.0.1:5432/other")
    monkeypatch.setattr(app_config, "_ENV_FILE", env_file)

    assert _run_alembic_env_offline(monkeypatch) == "postgresql+psycopg://owner:exported@127.0.0.1:5432/other"


def test_alembic_raises_clear_error_when_database_url_is_missing(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(app_config, "_ENV_FILE", tmp_path / "missing.env")

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        _run_alembic_env_offline(monkeypatch)


def test_initial_migration_role_password_reads_devops_env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_RUNTIME_DATABASE_URL=postgresql+psycopg://app_runtime:file_pw@127.0.0.1:5432/microlearning\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("APP_RUNTIME_DATABASE_URL", raising=False)
    monkeypatch.setattr(app_config, "_ENV_FILE", env_file)

    spec = importlib.util.spec_from_file_location("migration_0001_test", INITIAL_MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod._mat_khau_vai_tro("app_runtime", "APP_RUNTIME_DATABASE_URL") == "file_pw"
