#!/usr/bin/env bash
# Checks deploy.sh run-task failure handling (D15) against fake git, terraform and aws: no AWS.
#   bash infra/scripts/deploy.test.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEPLOY_SH="$ROOT/infra/scripts/deploy.sh"
FAKE="$(mktemp -d)"
trap 'rm -rf "$FAKE"' EXIT
export LOG="$FAKE/calls"

cat >"$FAKE/git" <<'FAKE'
#!/bin/sh
case "$*" in
  *"status --porcelain") ;;
  *"fetch --quiet origin main") ;;
  *"merge-base --is-ancestor HEAD origin/main") exit 0 ;;
  *"rev-parse --short=7 HEAD") echo abc1234 ;;
  *) echo "unexpected git $*" >&2; exit 1 ;;
esac
FAKE

cat >"$FAKE/terraform" <<'FAKE'
#!/bin/sh
case "$*" in
  *"output -raw region") echo ap-southeast-1 ;;
  *"output -raw db_instance") echo db ;;
  *"output -json ecr") echo '{"backend":"123.dkr.ecr.ap-southeast-1.amazonaws.com/b","gateway":"123.dkr.ecr.ap-southeast-1.amazonaws.com/g"}' ;;
  *"output -json services") echo '["api","worker"]' ;;
  *"output -raw cluster") echo microlearning-demo ;;
  *"output -json migrate") echo '{"task_definition":"microlearning-demo-migrate","subnets":["subnet-1"],"security_group":"sg-1"}' ;;
  *) echo "unexpected terraform $*" >&2; exit 1 ;;
esac
FAKE

cat >"$FAKE/aws" <<'FAKE'
#!/bin/sh
echo "aws $*" >>"$LOG"
case "$*" in
  *"rds describe-db-instances"*) echo available ;;
  *"ecs describe-task-definition"*) echo '{"family":"microlearning-demo-migrate","containerDefinitions":[{"name":"migrate","image":"old"}]}' ;;
  *"ecs register-task-definition"*) echo "arn:aws:ecs:ap-southeast-1:123:task-definition/microlearning-demo-migrate:2" ;;
  *"ecs run-task"*) echo '{"tasks":[],"failures":[{"arn":"arn:aws:ecs:ap-southeast-1:123:container-instance/x","reason":"RESOURCE:ENI"}]}' ;;
  *"ecs wait tasks-stopped"*) echo "wait called with empty task" >&2; exit 2 ;;
  *) echo "unexpected aws $*" >&2; exit 1 ;;
esac
FAKE

chmod +x "$FAKE/git" "$FAKE/terraform" "$FAKE/aws"
export PATH="$FAKE:$PATH" ENVIRONMENT=demo SKIP_BUILD=1
fail() { echo "FAIL: $*" >&2; exit 1; }

: >"$LOG"
out="$("$DEPLOY_SH" 2>&1)" && fail "deploy.sh succeeded when run-task returned no tasks: $out"
grep -q "RESOURCE:ENI" <<<"$out" || fail "failures reason was not printed: $out"
! grep -q "wait tasks-stopped" "$LOG" || fail "wait tasks-stopped was called after empty run-task"

echo "deploy.sh: ok"
