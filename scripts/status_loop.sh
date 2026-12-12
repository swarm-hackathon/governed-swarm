#!/bin/sh
# Lane 1: every 10 min write STATUS.md (python -m swarm.statuscheck) to the `status` branch and push it;
# every 2nd pass (20 min) post the 2-line summary to the team chat if WA_TYPE points at a guarded poster script.
# Runs detached:  nohup sh scripts/status_loop.sh > runs/status_loop.out 2>&1 &
cd "$(dirname "$0")/.." || exit 1
REPO=$(pwd); WT=${STATUS_WT:-$REPO/../status-wt}
[ -d "$WT" ] || { git fetch -q origin; git worktree add -q -B status "$WT" origin/main || exit 1; }
n=0
while true; do
  if .venv/bin/python -m swarm.statuscheck > "$WT/STATUS.md.new" 2>> runs/status_loop.out; then
    mv "$WT/STATUS.md.new" "$WT/STATUS.md"
    (cd "$WT" && git add STATUS.md && git commit -qm "status: $(head -1 STATUS.md | sed 's/# //')" && git push -q -u origin status) >> runs/status_loop.out 2>&1
    if [ -n "$WA_TYPE" ] && [ $((n % 2)) -eq 0 ]; then
      .venv/bin/python -m swarm.statuscheck --short > runs/status_short.txt 2>/dev/null && \
        printf '%s\nFull: https://github.com/swarm-hackathon/governed-swarm/blob/status/STATUS.md\n' "$(cat runs/status_short.txt)" > runs/status_short.txt && \
        python3 "$WA_TYPE" runs/status_short.txt --send >> runs/status_loop.out 2>&1
    fi
  fi
  n=$((n + 1)); sleep 600
done
