#!/usr/bin/env bash
# Checks tf.sh's image tag handling against a fake terraform: no AWS, no state.
#   bash infra/scripts/tf.test.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TF_SH="${TF_SH:-$ROOT/infra/scripts/tf.sh}"
FAKE="$(mktemp -d)"
VARS="$ROOT/infra/environments/tftest.tfvars"
DATA="$ROOT/infra/terraform/.terraform-tftest" # present, so tf.sh does not run init
DEMO_MOODLE="$ROOT/infra/terraform/demo.moodle.tfvars"
HAD_DEMO_MOODLE=0
if [[ -f "$DEMO_MOODLE" ]]; then
  HAD_DEMO_MOODLE=1
  cp "$DEMO_MOODLE" "$FAKE/demo.moodle.tfvars.bak"
fi
cleanup() {
  rm -rf "$FAKE/terraform" "$DATA" "$VARS"
  if [[ "$HAD_DEMO_MOODLE" == 1 ]]; then
    mv "$FAKE/demo.moodle.tfvars.bak" "$DEMO_MOODLE"
  else
    rm -f "$DEMO_MOODLE"
  fi
  rm -rf "$FAKE"
}
trap cleanup EXIT
# The fake answers `output -raw image_tag` with $STATE_TAG, as a state without that output answers
# nothing, and echoes every other command line.
cat >"$FAKE/terraform" <<'FAKE'
#!/bin/sh
case "$*" in
  *"output -raw image_tag") printf '%s' "${STATE_TAG:-}" ;;
  *) echo "$@" ;;
esac
FAKE
chmod +x "$FAKE/terraform"
export PATH="$FAKE:$PATH" ENVIRONMENT=tftest
unset IMAGE_TAG STATE_TAG
touch "$VARS" && mkdir -p "$DATA"
fail() { echo "FAIL: $*" >&2; exit 1; }

# With no tag in the state and no IMAGE_TAG, plan and apply stop and say how to get one.
for command in plan apply; do
  out="$("$TF_SH" "$command" 2>&1)" && fail "$command ran without a tag: $out"
  grep -q "deploy.sh" <<<"$out" && grep -q "IMAGE_TAG" <<<"$out" || fail "the message does not say what to do: $out"
done

# The tag the state holds comes after the environment's variables; output takes no variables.
export STATE_TAG=abc1234
out="$("$TF_SH" apply -target=x)"
[[ "$out" == *"apply -var-file=$VARS -var image_tag=abc1234 -target=x" ]] || fail "apply arguments: $out"
out="$("$TF_SH" destroy)"
[[ "$out" == *"destroy -var-file=$VARS -var image_tag=abc1234" ]] || fail "destroy arguments: $out"
out="$("$TF_SH" output -raw url)"
[[ "$out" == *" output -raw url" && "$out" != *var-file* && "$out" != *image_tag* ]] || fail "output arguments: $out"

# IMAGE_TAG, as deploy.sh sets it for its rollout, wins over the state.
out="$(IMAGE_TAG=def5678 "$TF_SH" plan)"
[[ "$out" == *"plan -var-file=$VARS -var image_tag=def5678" ]] || fail "IMAGE_TAG: $out"

# Demo-only Moodle override file (D8): loaded for demo, never for staging/production.
printf 'moodle_base_url = "https://demo.ngrok-free.dev"\n' >"$DEMO_MOODLE"
out="$(ENVIRONMENT=demo "$TF_SH" plan)"
[[ "$out" == *"plan -var-file=$DEMO_MOODLE -var image_tag=abc1234" ]] || fail "demo moodle var-file missing: $out"
out="$(ENVIRONMENT=tftest "$TF_SH" plan)"
[[ "$out" != *"$DEMO_MOODLE"* ]] || fail "demo moodle var-file leaked into non-demo env: $out"

echo "tf.sh: ok"
