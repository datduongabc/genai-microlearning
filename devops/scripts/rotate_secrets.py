#!/usr/bin/env python3
"""Replaces the database and Moodle admin passwords with new random ones, everywhere they live.

One password lives in several places that do not read each other: .env, the role inside
Postgres, Moodle's config.php (written once at install) and the admin account inside
Moodle's database. Changing .env alone leaves the rest on the old value or stops the
services from connecting, which is why this is a script and not a checklist.

    python devops/scripts/rotate_secrets.py --init       fill empty secrets before first compose up
    python devops/scripts/rotate_secrets.py              rotate all four passwords
    python devops/scripts/rotate_secrets.py --dry-run    say what would change, touch nothing
    python devops/scripts/rotate_secrets.py --only worker,moodle-admin

Run it from the repository root with Docker running. It never prints a password: it says
which ones it changed and how long they are, and the new values are in .env. Only the
standard library is used.

What it does, in this order, so that a failure leaves the old passwords working:
  1. writes the new .env beside the old one, without replacing it yet;
  2. sets the new passwords on the database roles (through the local socket of the
     database container, which needs no password);
  3. replaces .env, updates Moodle's config.php and recreates the services;
  4. sets the Moodle admin password with Moodle's own CLI;
  5. checks that the old passwords are refused and the new ones accepted.
"""

import argparse
import os
import pathlib
import re
import secrets
import string
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
# Tên service trong devops/docker-compose.yml, không phải tên container. Script từng gọi
# thẳng "moodle_postgres" và "moodle_app" rất lâu sau khi container đã đổi tên; ID container
# được hỏi từ compose lúc chạy (_container), nên đổi tên container không làm hỏng gì nữa.
DB_SERVICE = "db"
MOODLE_SERVICE = "moodle"
BACKEND_HEALTH = "http://127.0.0.1:8000/health"

# What each --only name changes.
KINDS = {
    "db": "DATABASE_PASSWORD",
    "runtime": "APP_RUNTIME_DB_PASSWORD",
    "worker": "APP_WORKER_DB_PASSWORD",
    "moodle-admin": "MOODLE_ADMIN_PASSWORD",
}
# Only characters that need no quoting in a URL, a SQL string, a PHP string or a shell.
SAFE = re.compile(r"[A-Za-z0-9_-]+")
LETTERS_DIGITS = string.ascii_letters + string.digits


def generate_password(length: int = 32, *, for_moodle: bool = False) -> str:
    """Random, and made only of characters that need no quoting anywhere. Moodle's default
    policy also wants a lower and an upper case letter, a digit and a non-alphanumeric
    character, so those are guaranteed for its admin account."""
    alphabet = LETTERS_DIGITS + "_-"
    while True:
        # Never starts with '-', which a command line would take for an option.
        password = secrets.choice(LETTERS_DIGITS) + "".join(secrets.choice(alphabet) for _ in range(length - 1))
        if not for_moodle:
            return password
        if (re.search(r"[a-z]", password) and re.search(r"[A-Z]", password)
                and re.search(r"\d", password) and re.search(r"[_-]", password)):
            return password


def generate_moodle_token(length: int = 32) -> str:
    """32 alphanumeric characters matching Moodle's web service token format (configure-webservice.php)."""
    return "".join(secrets.choice(LETTERS_DIGITS) for _ in range(length))


def init_secrets(env: dict[str, str]) -> dict[str, str]:
    """Generate initial random values for any unset/empty secrets in a fresh .env."""
    new: dict[str, str] = {}
    for key in ("DATABASE_PASSWORD", "APP_RUNTIME_DB_PASSWORD", "APP_WORKER_DB_PASSWORD"):
        if not env.get(key):
            new[key] = generate_password()
    if not env.get("MOODLE_DB_PASSWORD"):
        if moodle_uses_owner_role(env):
            owner_pw = new.get("DATABASE_PASSWORD") or env.get("DATABASE_PASSWORD")
            if owner_pw:
                new["MOODLE_DB_PASSWORD"] = owner_pw
        else:
            new["MOODLE_DB_PASSWORD"] = generate_password()
    if not env.get("MOODLE_ADMIN_PASSWORD"):
        new["MOODLE_ADMIN_PASSWORD"] = generate_password(for_moodle=True)
    if not env.get("SECRET_KEY"):
        new["SECRET_KEY"] = generate_password(48)
    if not env.get("LLM_GATEWAY_KEY"):
        new["LLM_GATEWAY_KEY"] = "sk-" + generate_password(32)
    if not env.get("MOODLE_TOKEN"):
        new["MOODLE_TOKEN"] = generate_moodle_token()
    return new


def _write_secret_file(path: pathlib.Path, content: str) -> None:
    """Write a secret-bearing file with mode 0600 from creation so it is never world-readable."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.chmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(content)


def _strip_quotes(raw: str) -> tuple[str, str]:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[0], raw[1:-1]
    return "", raw


def _with_password(url: str, user: str, password: str) -> str:
    return re.sub(r"^([\w+.-]+://)([^:@/]+):([^@]*)@", lambda m: f"{m.group(1)}{user}:{password}@", url, count=1)


def update_env(text: str, passwords: dict[str, str]) -> str:
    """`text` (the content of .env) with the given password variables replaced, the
    passwords inside every ...DATABASE_URL... variable following them, and URLs for the
    worker role added (derived from the runtime ones) when they are not there yet. Every
    other line is left exactly as it was."""
    if "DATABASE_PASSWORD" in passwords and moodle_uses_owner_role(parse_env(text)):
        # Moodle đăng nhập database bằng chính vai trò chủ sở hữu, nên MOODLE_DB_PASSWORD là
        # bản sao thứ hai của cùng bí mật. Bỏ sót nó thì lần kế tiếp config.php được tạo lại
        # từ .env sẽ mang mật khẩu cũ, và Moodle không kết nối được database nữa.
        passwords = {**passwords, "MOODLE_DB_PASSWORD": passwords["DATABASE_PASSWORD"]}
    for name, value in passwords.items():
        if not SAFE.fullmatch(value):
            raise ValueError(f"the new value of {name} contains characters that need quoting")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()

    def value_of(key: str) -> str | None:
        for line in lines:
            match = re.match(rf"^{key}=(.*)$", line)
            if match:
                return _strip_quotes(match.group(1))[1]
        return None

    owner = value_of("DATABASE_USER")
    by_user = {"app_runtime": passwords.get("APP_RUNTIME_DB_PASSWORD"), "app_worker": passwords.get("APP_WORKER_DB_PASSWORD")}
    if owner:
        by_user[owner] = passwords.get("DATABASE_PASSWORD")

    out, seen, runtime_urls = [], set(), {}
    for line in lines:
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not match:
            out.append(line)
            continue
        key, raw = match.groups()
        seen.add(key)
        quote, value = _strip_quotes(raw)
        if key in passwords:
            out.append(f"{key}={quote}{passwords[key]}{quote}")
        elif "DATABASE_URL" in key:
            user = re.match(r"^[\w+.-]+://([^:@/]+):", value)
            if user and by_user.get(user.group(1)):
                value = _with_password(value, user.group(1), by_user[user.group(1)])
            if key.startswith("APP_RUNTIME_DATABASE_URL"):
                runtime_urls[key] = (quote, value)
            out.append(f"{key}={quote}{value}{quote}")
        else:
            out.append(line)

    for key, value in passwords.items():
        if key not in seen:
            out.append(f"{key}={value}")
    worker_password = passwords.get("APP_WORKER_DB_PASSWORD")
    if worker_password:
        for runtime_key, (quote, url) in runtime_urls.items():
            worker_key = runtime_key.replace("APP_RUNTIME", "APP_WORKER", 1)
            if worker_key not in seen:
                out.append(f"{worker_key}={quote}{_with_password(url, 'app_worker', worker_password)}{quote}")

    ended = text.endswith("\n")
    return newline.join(out) + (newline if ended else "")


def update_moodle_config(text: str, password: str) -> str:
    """Moodle's config.php with $CFG->dbpass set to `password`, and nothing else changed."""
    if not SAFE.fullmatch(password):
        raise ValueError("the new password contains characters that need quoting")
    pattern = re.compile(r"(\$CFG->dbpass\s*=\s*)'(?:[^'\\]|\\.)*'")
    if len(pattern.findall(text)) != 1:
        raise ValueError("config.php must contain exactly one $CFG->dbpass line")
    return pattern.sub(lambda m: f"{m.group(1)}'{password}'", text)


def moodle_uses_owner_role(env: dict[str, str]) -> bool:
    """Moodle đăng nhập database bằng vai trò chủ sở hữu chứ không bằng vai trò riêng. Khi đó
    mật khẩu của nó, trong .env và trong config.php, phải đổi cùng lúc với mật khẩu chủ."""
    return bool(env.get("DATABASE_USER")) and env.get("MOODLE_DB_USER") == env.get("DATABASE_USER")


def parse_env(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if match:
            values[match.group(1)] = _strip_quotes(match.group(2))[1]
    return values


def _docker(args: list[str], *, stdin: str | None = None, extra_env: dict[str, str] | None = None,
            check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["docker", *args], input=stdin, capture_output=True, text=True, check=False, cwd=ROOT,
        env={**os.environ, **(extra_env or {})},
    )
    if check and result.returncode != 0:
        # The output of these commands never holds a password (they are given through
        # stdin or the environment), so it is safe to show what went wrong.
        raise RuntimeError(f"docker {' '.join(args[:3])} failed:\n{result.stdout}{result.stderr}")
    return result


def _container(service: str) -> str:
    result = _docker(["compose", "ps", "-q", service])
    container = result.stdout.strip()
    if not container:
        raise RuntimeError(
            f"service '{service}' is not running; "
            "start the stack with `./devops/scripts/compose.sh up -d` first"
        )
    return container


def _set_database_passwords(env: dict[str, str], new: dict[str, str]) -> None:
    db_user = env.get("DATABASE_USER", "")
    db_name = env.get("DATABASE_NAME", "")
    if not db_user or not SAFE.fullmatch(db_user):
        raise ValueError("DATABASE_USER contains characters that are not safe for SQL identifiers")
    if not db_name or not SAFE.fullmatch(db_name):
        raise ValueError("DATABASE_NAME contains characters that are not safe for SQL identifiers")
    statements = []
    if "DATABASE_PASSWORD" in new:
        statements.append(f'ALTER ROLE "{db_user}" PASSWORD \'{new["DATABASE_PASSWORD"]}\';')
    for variable, role in (("APP_RUNTIME_DB_PASSWORD", "app_runtime"), ("APP_WORKER_DB_PASSWORD", "app_worker")):
        if variable in new:
            # A role that does not exist yet is created by its migration with the password
            # from .env, so there is nothing to change for it here.
            statements.append(
                f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN "
                f"ALTER ROLE {role} PASSWORD '{new[variable]}'; END IF; END $$;"
            )
    if statements:
        _docker(["exec", "-i", _container(DB_SERVICE), "psql", "-U", db_user, "-d", db_name,
                 "-v", "ON_ERROR_STOP=1"], stdin="\n".join(statements) + "\n")


def _accepted(env: dict[str, str], role: str, password: str) -> bool:
    """Whether the database accepts `password` for `role` over the network (the local
    socket and loopback are trusted, so this connects to the container's own address)."""
    result = _docker(
        ["exec", "-i", "-e", "CHECK_PASSWORD", _container(DB_SERVICE), "sh", "-c",
         'PGPASSWORD="$CHECK_PASSWORD" psql -h "$(hostname -i)" -U "$1" -d "$2" -Atc "select 1"', "sh", role, env["DATABASE_NAME"]],
        extra_env={"CHECK_PASSWORD": password}, check=False,
    )
    return result.returncode == 0


def _wait_for_backend(seconds: int = 180) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(BACKEND_HEALTH, timeout=3) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(3)
    return False


def build_parser() -> argparse.ArgumentParser:
    """Tách khỏi main() để test đọc được giá trị mặc định mà không phải dò văn bản --help."""
    parser = argparse.ArgumentParser(description="Rotate or initialize the database and service secrets.")
    parser.add_argument("--init", action="store_true",
                        help="generate initial random values for empty secrets in .env without Docker running")
    parser.add_argument("--dry-run", action="store_true", help="say what would change and touch nothing")
    parser.add_argument("--only", default=",".join(KINDS), help=f"comma separated subset of: {', '.join(KINDS)}")
    # Hai mặc định này phải trỏ đúng chỗ tệp thật đang nằm, vì người chạy script để rotate
    # mật khẩu sẽ không kiểm lại từng đường dẫn. Trước đây chúng còn trỏ vào ".env" ở gốc
    # kho (từ trước khi hai tệp .env được gộp làm một) và "moodle-src-523" (tên cũ của cây
    # mã Moodle), cả hai đều không tồn tại nữa.
    parser.add_argument("--env-file", default=str(ROOT / "devops" / ".env"))
    parser.add_argument("--moodle-config", default=str(ROOT / "moodle" / "config.php"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    chosen = [name.strip() for name in args.only.split(",") if name.strip()]
    unknown = [name for name in chosen if name not in KINDS]
    if unknown:
        parser.error(f"unknown --only value(s): {', '.join(unknown)}")

    env_path, config_path = pathlib.Path(args.env_file), pathlib.Path(args.moodle_config)
    env_text = env_path.read_text(encoding="utf-8")
    env = parse_env(env_text)
    for required in ("DATABASE_USER", "DATABASE_NAME"):
        if required not in env:
            parser.error(f"{required} is not set in {env_path}")

    if args.init:
        new = init_secrets(env)
        sync_urls = {
            key: env[key]
            for key in ("DATABASE_PASSWORD", "APP_RUNTIME_DB_PASSWORD", "APP_WORKER_DB_PASSWORD")
            if key not in new and env.get(key) and "<mat-khau>" in env_text
        }
        to_write = {**sync_urls, **new}
        if not to_write:
            print(f"All initial secrets are already set in {env_path.name}.")
            if not args.dry_run:
                os.chmod(env_path, 0o600)
            return 0
        print("Secrets to initialize:")
        for name, value in new.items():
            print(f"  {name}: not set yet -> new value of {len(value)} characters")
        if args.dry_run:
            print("Dry run: nothing was changed.")
            return 0
        new_env_text = update_env(env_text, to_write)
        staged = env_path.with_name(env_path.name + ".rotating")
        _write_secret_file(staged, new_env_text)
        os.replace(staged, env_path)
        print(f"{env_path.name} initialized (mode 0600). Nothing was printed.")
        return 0

    new = {KINDS[name]: generate_password(for_moodle=name == "moodle-admin") for name in chosen}
    old = {name: env[name] for name in new if name in env}

    print("Passwords to change:")
    for name, value in new.items():
        print(f"  {name}: {'set' if name in env else 'not set yet'} -> new value of {len(value)} characters")
    if "DATABASE_PASSWORD" in new and moodle_uses_owner_role(env):
        print("  MOODLE_DB_PASSWORD: follows DATABASE_PASSWORD, because Moodle signs in as the owner role"
              " (config.php is updated too)")
    if args.dry_run:
        print("Dry run: nothing was changed.")
        return 0

    new_env_text = update_env(env_text, new)
    staged = env_path.with_name(env_path.name + ".rotating")
    _write_secret_file(staged, new_env_text)
    try:
        print("Setting the new passwords on the database roles...")
        _set_database_passwords(env, new)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    os.replace(staged, env_path)
    print(f"{env_path.name} updated.")

    # Chỉ khi Moodle dùng chung vai trò chủ sở hữu. Trước đây dòng này luôn ghi mật khẩu chủ
    # vào config.php, nên một Moodle có vai trò riêng sẽ bị hỏng đúng lúc nó đang chạy đúng.
    if "DATABASE_PASSWORD" in new and moodle_uses_owner_role(env) and config_path.exists():
        config_path.write_text(update_moodle_config(config_path.read_text(encoding="utf-8"), new["DATABASE_PASSWORD"]),
                               encoding="utf-8", newline="")
        print("Moodle config.php updated.")

    print("Recreating the services with the new environment...")
    _docker(["compose", "up", "-d", "--remove-orphans"])
    # Moodle keeps config.php in OPcache and never re-reads it.
    _docker(["restart", _container(MOODLE_SERVICE)])

    if "MOODLE_ADMIN_PASSWORD" in new:
        print("Setting the Moodle admin password...")
        deadline = time.monotonic() + 120
        while True:
            result = _docker(
                ["exec", "-i", "-e", "NEW_MOODLE_PASSWORD", _container(MOODLE_SERVICE), "sh", "-c",
                 'php admin/cli/reset_password.php --username="$MOODLE_ADMIN_USER" --password="$NEW_MOODLE_PASSWORD"'],
                extra_env={"NEW_MOODLE_PASSWORD": new["MOODLE_ADMIN_PASSWORD"]}, check=False,
            )
            if result.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Moodle would not accept the admin password change:\n" + result.stdout + result.stderr)
            time.sleep(5)

    print("Checking...")
    problems = []
    if not _wait_for_backend():
        problems.append("the backend did not come back healthy")
    roles = {"DATABASE_PASSWORD": env["DATABASE_USER"], "APP_RUNTIME_DB_PASSWORD": "app_runtime", "APP_WORKER_DB_PASSWORD": "app_worker"}
    for name, role in roles.items():
        if name not in new:
            continue
        if not _accepted(env, role, new[name]):
            problems.append(f"the new {name} is not accepted by the database")
        if name in old and old[name] != new[name] and _accepted(env, role, old[name]):
            problems.append(f"the old {name} is STILL accepted by the database")
    for line in problems:
        print(f"PROBLEM: {line}")
    if not problems:
        print("The backend is healthy, the new database passwords work and the old ones are refused.")
    print(f"The new values are in {env_path}. Nothing was printed.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
