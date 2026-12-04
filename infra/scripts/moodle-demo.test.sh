#!/usr/bin/env bash
# Checks moodle-demo.sh demo isolation (D8) and run-task failure handling (D15) with fakes: no AWS/Docker.
#   bash infra/scripts/moodle-demo.test.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT/infra/scripts/moodle-demo.sh"
FAKE="$(mktemp -d)"
STATE="$ROOT/devops/moodle-demo.env"
ENV_FILE="$ROOT/devops/.env"
TFVARS="$ROOT/infra/terraform/terraform.tfvars"
DEMO_MOODLE="$ROOT/infra/terraform/demo.moodle.tfvars"
export XDG_DATA_HOME="$FAKE/xdg"
export LOG="$FAKE/calls"

backup_if_exists() {
  local src="$1" name="$2"
  if [[ -f "$src" ]]; then
    cp "$src" "$FAKE/$name.bak"
    touch "$FAKE/$name.had"
  fi
}
restore_or_remove() {
  local dst="$1" name="$2"
  if [[ -f "$FAKE/$name.had" ]]; then
    mv "$FAKE/$name.bak" "$dst"
  else
    rm -f "$dst"
  fi
}
backup_if_exists "$STATE" state
backup_if_exists "$ENV_FILE" env
backup_if_exists "$TFVARS" tfvars
backup_if_exists "$DEMO_MOODLE" demo_moodle

cleanup() {
  restore_or_remove "$STATE" state
  restore_or_remove "$ENV_FILE" env
  restore_or_remove "$TFVARS" tfvars
  restore_or_remove "$DEMO_MOODLE" demo_moodle
  rm -rf "$FAKE"
}
trap cleanup EXIT

mkdir -p "$(dirname "$ENV_FILE")"
cat >"$ENV_FILE" <<'EOF'
NGROK_AUTHTOKEN=tok
NGROK_DOMAIN=test-demo.ngrok-free.dev
EOF
rm -f "$STATE" "$DEMO_MOODLE"
printf 'alarm_email = "ops@example.com"\n' >"$TFVARS"

cat >"$FAKE/terraform" <<'FAKE'
#!/bin/sh
case "$*" in
  *"output -raw url") echo https://d123.cloudfront.net ;;
  *"output -raw region") echo ap-southeast-1 ;;
  *"output -raw cluster") echo microlearning-demo ;;
  *"output -json migrate") echo '{"task_definition":"microlearning-demo-migrate","subnets":["subnet-1"],"security_group":"sg-1"}' ;;
  *) echo "unexpected terraform $*" >&2; exit 1 ;;
esac
FAKE

cat >"$FAKE/docker" <<'FAKE'
#!/bin/sh
case "$*" in
  "container inspect"*) exit 1 ;;
  "network inspect"*) exit 0 ;;
  "inspect -f"*) echo running ;;
  *"pg_database"*) echo 1 ;;
  *"/e2e/setup.php"*) echo '{"issuer":"https://test-demo.ngrok-free.dev","client_id":"c","auth_login_url":"https://a","jwks_url":"https://j","token_url":"https://t","deployment_id":"1","course_id":2}' ;;
  *) exit 0 ;;
esac
FAKE

cat >"$FAKE/curl" <<'FAKE'
#!/bin/sh
exit 0
FAKE

cat >"$FAKE/sleep" <<'FAKE'
#!/bin/sh
exit 0
FAKE

cat >"$FAKE/aws" <<'FAKE'
#!/bin/sh
echo "aws $*" >>"$LOG"
case "$*" in
  *"ecs run-task"*)
    if [ "${EMPTY_RUN_TASK:-0}" = 1 ]; then
      echo '{"tasks":[],"failures":[{"arn":"arn:aws:ecs:ap-southeast-1:123:container-instance/x","reason":"CAPACITY"}]}'
    else
      echo '{"tasks":[{"taskArn":"arn:aws:ecs:ap-southeast-1:123:task/t1"}],"failures":[]}'
    fi
    ;;
  *"ecs wait tasks-stopped"*) exit 0 ;;
  *"ecs describe-tasks"*) echo 0 ;;
  *"ssm put-parameter"*) echo '{}' ;;
  *) echo "unexpected aws $*" >&2; exit 1 ;;
esac
FAKE

chmod +x "$FAKE/terraform" "$FAKE/docker" "$FAKE/curl" "$FAKE/sleep" "$FAKE/aws"
export PATH="$FAKE:$PATH"
fail() { echo "FAIL: $*" >&2; exit 1; }

# 1. Refuses non-demo ENVIRONMENT (D8).
out="$(ENVIRONMENT=production bash "$SCRIPT" 2>&1)" && fail "moodle-demo.sh ran for production: $out"
grep -qi "demo" <<<"$out" || fail "error did not mention demo: $out"

# 2. Empty run-task prints failures and exits before wait tasks-stopped (D15).
: >"$LOG"
rm -f "$STATE"
out="$(EMPTY_RUN_TASK=1 ENVIRONMENT=demo bash "$SCRIPT" 2>&1)" && fail "moodle-demo.sh succeeded with empty run-task: $out"
grep -q "CAPACITY" <<<"$out" || fail "failures reason not printed: $out"
! grep -q "wait tasks-stopped" "$LOG" || fail "wait tasks-stopped called after empty run-task"

# 3. Successful registration writes demo.moodle.tfvars and leaves terraform.tfvars untouched (D8).
: >"$LOG"
rm -f "$STATE" "$DEMO_MOODLE"
ENVIRONMENT=demo bash "$SCRIPT" >/dev/null
grep -q 'moodle_base_url = "https://test-demo.ngrok-free.dev"' "$DEMO_MOODLE" || fail "demo.moodle.tfvars missing moodle_base_url"
grep -q 'moodle_wwwroot  = "https://test-demo.ngrok-free.dev"' "$DEMO_MOODLE" || fail "demo.moodle.tfvars missing moodle_wwwroot"
! grep -q 'ngrok-free.dev' "$TFVARS" || fail "terraform.tfvars was polluted with ngrok URL"

echo "moodle-demo.sh: ok"
