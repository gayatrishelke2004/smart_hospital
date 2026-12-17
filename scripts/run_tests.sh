#!/usr/bin/env bash
# Run every offline test suite. Each service runs in its own pytest process (each has an `app` package).
#   ./scripts/run_tests.sh            (from the repository root)
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT:$ROOT/common${PYTHONPATH:+:$PYTHONPATH}"
fail=0
run() { local name=$1 dir=$2; shift 2; printf '%-22s ' "$name"; out=$(cd "$dir" && python -m pytest -q -p no:cacheprovider "$@" 2>&1 | grep -E "(passed|failed|errors?|skipped)( , [0-9]+ warnings?)? in [0-9.]+s|(passed|failed|errors?|skipped).* in [0-9.]+s" | tail -1); echo "$out"; [[ "$out" == *failed* || "$out" == *error* ]] && fail=1; }
run common "$ROOT/common" tests
for s in "$ROOT"/services/*/; do run "$(basename "$s")" "$s" tests; done
run gateway "$ROOT/gateway" tests
run agents "$ROOT" agents/tests
run contracts "$ROOT" tests/contract
exit $fail
