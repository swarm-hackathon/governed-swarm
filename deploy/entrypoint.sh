#!/usr/bin/env bash
# Lane 5 cloud container: read-only. Runs the stream ingest + /status. Never --live (TEAM-PLAN.md).
# Env (Container App secrets): SPACERACE_URL, SPACERACE_API_TOKEN. Optional GH_TOKEN for the clone.
set -euo pipefail
cd "$(dirname "$0")/.."
pip install -q --root-user-action=ignore -r requirements.txt
mkdir -p runs

# Keep the ingest alive; statusd stays in the foreground so the app's health follows it.
( while true; do
    python -u -m swarm.main ingest || true
    echo '{"svc":"ingest","msg":"exited, restarting in 5 s"}'
    sleep 5
  done ) &

exec python -u -m swarm.statusd
