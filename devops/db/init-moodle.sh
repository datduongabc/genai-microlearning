#!/bin/bash
# Creates the Moodle database and role on first Postgres initialization when
# MOODLE_DB_NAME / MOODLE_DB_USER differ from POSTGRES_DB / POSTGRES_USER.
set -euo pipefail

moodle_db="${MOODLE_DB_NAME:-}"
moodle_user="${MOODLE_DB_USER:-}"
moodle_pass="${MOODLE_DB_PASSWORD:-}"

if [[ -z "$moodle_db" || -z "$moodle_user" ]]; then
  exit 0
fi

if [[ "$moodle_user" != "$POSTGRES_USER" ]]; then
  if [[ -z "$moodle_pass" ]]; then
    echo "[init-moodle] MOODLE_DB_PASSWORD is required when MOODLE_DB_USER differs from POSTGRES_USER" >&2
    exit 1
  fi
  role_exists="$(psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v moodle_user="$moodle_user" -tA <<'SQL'
SELECT 1 FROM pg_roles WHERE rolname = :'moodle_user';
SQL
)"
  if [[ "$role_exists" != "1" ]]; then
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
      -v moodle_user="$moodle_user" -v moodle_pass="$moodle_pass" <<'SQL'
CREATE ROLE :"moodle_user" LOGIN PASSWORD :'moodle_pass';
SQL
  fi
fi

if [[ "$moodle_db" != "$POSTGRES_DB" ]]; then
  db_exists="$(psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v moodle_db="$moodle_db" -tA <<'SQL'
SELECT 1 FROM pg_database WHERE datname = :'moodle_db';
SQL
)"
  if [[ "$db_exists" != "1" ]]; then
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
      -v moodle_db="$moodle_db" -v moodle_user="$moodle_user" <<'SQL'
CREATE DATABASE :"moodle_db" OWNER :"moodle_user";
SQL
  fi
fi
