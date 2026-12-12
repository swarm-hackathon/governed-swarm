#!/bin/sh
# Hands-off runner (Lane 1, the single writer). Keeps the stream ingest and the governed think loop alive,
# restarting either if it exits, and keeps the Mac awake. Logs: runs/ingest.log, runs/think.log.
#   sh scripts/handsoff.sh        (stop with Ctrl-C or kill the caffeinate pid printed below)
cd "$(dirname "$0")/.." || exit 1
export PYTHONUNBUFFERED=1 THINK_EVERY=${THINK_EVERY:-120} THINK_AUTO_USD=${THINK_AUTO_USD:-0}
keep() {  # keep <log> <args...>: rerun forever, 10 s back-off
  log=$1; shift
  while true; do
    echo "[handsoff] $(date '+%H:%M:%S') start: $*" >> "$log"
    .venv/bin/python -u -m swarm.main "$@" >> "$log" 2>&1
    echo "[handsoff] $(date '+%H:%M:%S') exited $?, restarting in 10 s" >> "$log"
    sleep 10
  done
}
keep runs/ingest.log ingest &
keep runs/think.log think --loop --live &
(while true; do .venv/bin/python -u -m swarm.pricing --loop >> runs/pricing.log 2>&1; sleep 10; done) &  # shield price follows demand
(while true; do .venv/bin/python -u -m swarm.treasury --loop >> runs/treasury.log 2>&1; sleep 10; done) &  # cash/asset guard
(while true; do .venv/bin/python -u -m swarm.crew --loop --live >> runs/crew.log 2>&1; sleep 10; done) &  # idea swarm
echo "[handsoff] ingest + think running; caffeinate pid $$"
exec caffeinate -dimsu -w $$ sleep 2147483647
