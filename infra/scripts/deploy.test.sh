#!/usr/bin/env bash
# Checks deploy.sh against fake git, terraform, aws, npm, curl and python3: no AWS.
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
  *"merge-base --is-ancestor old9999 origin/main") exit 0 ;;
  *"merge-base --is-ancestor "*) exit 1 ;;
  *"rev-parse --short=7 old9999") echo old9999 ;;
  *"worktree add "*) echo "git $*" >>"$LOG"; mkdir -p "$7/frontend" ;;
  *"worktree remove "*) echo "git worktree remove" >>"$LOG" ;;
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
  *"output -raw frontend_bucket") echo front ;;
  *"output -raw cloudfront_distribution_id") echo CF1 ;;
  *"output -raw url") echo https://d.example ;;
  *" apply "*) echo "terraform apply $*" >>"$LOG" ;;
  *"output -json migrate") echo '{"task_definition":"microlearning-demo-migrate","subnets":["subnet-1"],"security_group":"sg-1"}' ;;
  *) echo "unexpected terraform $*" >&2; exit 1 ;;
esac
FAKE

cat >"$FAKE/aws" <<'FAKE'
#!/bin/sh
echo "aws $*" >>"$LOG"
case "$*" in
  *"rds describe-db-instances"*) echo "${DB_STATUS:-available}" ;;
  *"ecs describe-task-definition"*"--query taskDefinition.containerDefinitions"*) echo "123.dkr.ecr/b:$RUNNING_TAG" ;;
  *"ecs describe-services"*"taskDefinition"*) echo td ;;
  *"ecs describe-services"*) echo COMPLETED ;;
  *"ecs wait services-stable"*) ;;
  *"s3 sync"* | *"cloudfront create-invalidation"*) ;;
  *"ecr describe-images"*) [ -z "${NO_IMAGE:-}" ] || exit 254 ;;
  *"ecs describe-task-definition"*) echo '{"family":"microlearning-demo-migrate","containerDefinitions":[{"name":"migrate","image":"old"}]}' ;;
  *"ecs register-task-definition"*) echo "arn:aws:ecs:ap-southeast-1:123:task-definition/microlearning-demo-migrate:2" ;;
  *"ecs run-task"*) echo '{"tasks":[],"failures":[{"arn":"arn:aws:ecs:ap-southeast-1:123:container-instance/x","reason":"RESOURCE:ENI"}]}' ;;
  *"ecs wait tasks-stopped"*) echo "wait called with empty task" >&2; exit 2 ;;
  *) echo "unexpected aws $*" >&2; exit 1 ;;
esac
FAKE

for name in npm curl python3; do
  printf '#!/bin/sh\necho "%s $*" >>"$LOG"\n[ "%s" != python3 ] || exit "${AI_EXIT:-0}"\n' "$name" "$name" >"$FAKE/$name"
done
chmod +x "$FAKE"/*
export PATH="$FAKE:$PATH" ENVIRONMENT=demo SKIP_BUILD=1 SMOKE_EMAIL=a@b.c SMOKE_PASSWORD=x
fail() { echo "FAIL: $*" >&2; exit 1; }

: >"$LOG"
out="$("$DEPLOY_SH" 2>&1)" && fail "deploy.sh succeeded when run-task returned no tasks: $out"
grep -q "RESOURCE:ENI" <<<"$out" || fail "failures reason was not printed: $out"
! grep -q "wait tasks-stopped" "$LOG" || fail "wait tasks-stopped was called after empty run-task"

# Without the smoke account the deploy stops before it touches anything.
: >"$LOG"
out="$(SMOKE_EMAIL='' "$DEPLOY_SH" 2>&1)" && fail "deployed without an account for the AI check"
grep -q "SKIP_AI_CHECK=1" <<<"$out" || fail "the message does not name the way out: $out"
[[ ! -s "$LOG" ]] || fail "AWS was called before the account was asked for: $(cat "$LOG")"

# Pushing images needs no database, so the first deploy can do it while the database is being made.
IMAGES_ONLY=1 DB_STATUS=creating "$DEPLOY_SH" >/dev/null 2>&1 || fail "images were not pushed while the database was being made"
DB_STATUS=stopped "$DEPLOY_SH" >/dev/null 2>&1 && fail "deployed against a stopped database"

# Rollback: the earlier image and frontend, no migration, and the AI asked at the end.
: >"$LOG"
out="$(ROLLBACK_TO=old9999 RUNNING_TAG=old9999 "$DEPLOY_SH" 2>&1)" || fail "rollback: $out"
grep -q "image_tag=old9999" "$LOG" || fail "the earlier tag was not applied: $(cat "$LOG")"
! grep -q "run-task" "$LOG" || fail "a rollback ran a migration"
grep -q "s3 sync /.*/source/frontend/dist/assets" "$LOG" || fail "the frontend is not the earlier commit's: $(cat "$LOG")"
grep -q "git worktree remove" "$LOG" || fail "the temporary checkout was left behind"
grep -q "python3 .*smoke_ai.py https://d.example" "$LOG" || fail "the AI was not checked"

# An image ECR has already expired, or a commit that is not on main: nothing applied.
: >"$LOG"
ROLLBACK_TO=old9999 NO_IMAGE=1 "$DEPLOY_SH" >/dev/null 2>&1 && fail "rolled back to a missing image"
ROLLBACK_TO=stranger "$DEPLOY_SH" >/dev/null 2>&1 && fail "rolled back to a commit outside main"
! grep -q "terraform apply" "$LOG" || fail "a refused rollback applied something"

# ECS put the previous version back: stable, but not this commit, so the frontend must not follow.
: >"$LOG"
out="$(ROLLBACK_TO=old9999 RUNNING_TAG=before1 "$DEPLOY_SH" 2>&1)" && fail "a rolled back rollout passed as deployed"
grep -q "runs .*before1, not old9999" <<<"$out" || fail "the message does not say what runs: $out"
! grep -q "s3 sync" "$LOG" || fail "the frontend was uploaded for a version that does not run"

# The AI does not answer: the deploy says so and fails.
out="$(ROLLBACK_TO=old9999 RUNNING_TAG=old9999 AI_EXIT=1 "$DEPLOY_SH" 2>&1)" && fail "passed with an AI that does not answer"
grep -q "AI check failed" <<<"$out" || fail "the message does not name the AI check: $out"

echo "deploy.sh: ok"
