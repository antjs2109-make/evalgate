#!/usr/bin/env bash
# One-command offline demo: seed → evaluate baseline vs regressed → regression gate
# → replay blocked traces → evaluator benchmark → markdown report → JSON export.
# No API key, no network, no build step. Finishes in a few seconds.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="${PYTHONPATH:-}:src"
PY="${PYTHON:-python3}"
DB="runs/evalgate.db"

echo "== EvalGate demo (offline, deterministic) =="
rm -f "$DB"
"$PY" -m evalgate seed --db "$DB"

read -r BASELINE CANDIDATE < <("$PY" - <<EOF
from evalgate.store import Store
runs = Store("$DB").list_runs()
b = next(r.run_id for r in runs if "baseline" in r.variant)
c = next(r.run_id for r in runs if "regressed" in r.variant)
print(b, c)
EOF
)

echo
echo "== regression gate (exit code is the CI signal) =="
set +e
"$PY" -m evalgate gate --db "$DB" --baseline "$BASELINE" --candidate "$CANDIDATE"
GATE_EXIT=$?
"$PY" -m evalgate gate --db "$DB" --baseline "$BASELINE" --candidate "$BASELINE" >/dev/null
BASELINE_EXIT=$?
set -e
echo "gate exit codes: baseline→regressed=$GATE_EXIT  baseline→baseline=$BASELINE_EXIT"

echo
echo "== replay blocked traces against current policy =="
"$PY" -m evalgate replay --db "$DB"

echo
echo "== evaluator benchmark + guardrail latency =="
"$PY" -m evalgate benchmark --db "$DB" --iterations 1000

echo
echo "== markdown report + JSON export =="
"$PY" -m evalgate report --db "$DB" --baseline "$BASELINE" --candidate "$CANDIDATE" --out runs/evalgate-report.md
"$PY" -m evalgate export --db "$DB" --out runs/evalgate-export.json

echo
echo "== done =="
echo "report : runs/evalgate-report.md"
echo "export : runs/evalgate-export.json"
echo "db     : $DB  (baseline=$BASELINE, candidate=$CANDIDATE)"
echo "dashboard: PYTHONPATH=src $PY -m evalgate serve --db $DB --port 8765  →  http://127.0.0.1:8765/"
