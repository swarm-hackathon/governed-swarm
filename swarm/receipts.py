"""One JSON line per decision, to runs/receipts.jsonl."""
import json, time
from swarm.state import RUNS


def write(agent, action, rule, allowed, snapshot=None):
    RUNS.mkdir(exist_ok=True)
    row = {"ts": time.time(), "agent": agent, "action": action, "rule": rule,
           "allowed": allowed, "state": snapshot or {}}
    with open(RUNS / "receipts.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
