#!/usr/bin/env bash
# Offline evaluation (no API key): quality on the 24 labelled change
# requests, then the reliability experiment with injected faults.
set -euo pipefail
cd "$(dirname "$0")/.."
export CHANGEFLOW_DATABASE_URL=${CHANGEFLOW_DATABASE_URL:-sqlite:///reports/eval.db}
rm -f reports/eval.db
changeflow eval --mode offline --out reports/eval_offline.json
changeflow reliability --mode offline --rates 0 0.05 0.1 0.2 0.3 --out reports/reliability_offline.json
# hanging tool calls: 5 % of calls hang for 5 s, the tool timeout is 1 s
CHANGEFLOW_TOOL_TIMEOUT_S=1 changeflow reliability --mode offline --rates 0 --slow 0.05 --slow-s 5 --out reports/reliability_timeouts.json
