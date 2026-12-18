#!/usr/bin/env bash
# End-to-end demo on synthetic data (no real patient information).
#   1. create a synthetic batch with fake names, IDs and burned-in labels
#   2. confirm the independent verifier FAILS on the untouched batch (negative control)
#   3. scrub the batch and write the audit log
#   4. confirm the verifier PASSES on the scrubbed output
#   5. confirm the audit chain is intact
set -euo pipefail

WORK="${1:-work}"
KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
rm -rf "$WORK"
mkdir -p "$WORK"

PYTHONPATH=src python3 examples/make_synthetic_batch.py "$WORK/input"

echo
echo "== negative control: verifier on UNSCRUBBED input (should fail) =="
PYTHONPATH=src python3 -m deid.cli verify "$WORK/input" --known-id TESTPATIENT --known-id ALPHA || true

echo
echo "== scrub =="
PYTHONPATH=src python3 -m deid.cli scrub "$WORK/input" "$WORK/output" \
    --audit "$WORK/audit.jsonl" --uid-key "$KEY"

echo
echo "== independent verification of scrubbed output (should pass) =="
PYTHONPATH=src python3 -m deid.cli verify "$WORK/output" --input "$WORK/input" \
    --known-id TESTPATIENT --known-id ALPHA --report "$WORK/report.json"

echo
echo "== audit log integrity =="
PYTHONPATH=src python3 -m deid.cli audit-verify "$WORK/audit.jsonl"
