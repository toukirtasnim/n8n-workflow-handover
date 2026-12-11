#!/bin/sh
# Demo: generate a handover for the fictional Lead Sync workflow, check it
# unchanged, then check the deliberately changed variant (exit 1 expected).
set -eu
cd "$(dirname "$0")/.."
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

python3 n8n-workflow-handover generate examples/lead-sync-workflow.json --out "$OUT"
echo
python3 n8n-workflow-handover check examples/lead-sync-workflow.json \
  --manifest "$OUT/manifest.json"
echo
set +e
python3 n8n-workflow-handover check examples/lead-sync-workflow-changed.json \
  --manifest "$OUT/manifest.json"
status=$?
set -e
echo "(check exit code: $status — 1 means CHANGED, as expected for the changed variant)"
