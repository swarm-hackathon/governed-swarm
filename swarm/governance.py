"""Local governance: what the Durable control plane would hold, kept on our own disk.

Nothing here calls Durable. The swarm runs at full quality without it:
- Rules: the supervisor's hard rules, in their own words (RULES below). swarm/supervisor.py enforces them
  before every action and writes a receipt for every allow and every block.
- Action gate: Supervisor.check() runs before Planner sends anything; only the planner sends actions.
- Traces: every strategist (Claude) call is a receipt row with model, path, request id and token counts.
- Checkpoints: each mission phase is sealed in runs/swarm.db as done:<match>:<mission>:<phase> only after
  the sim's own action_receipt says ok; a restart skips sealed phases and resends an unsealed phase with
  the same idempotency key, so the sim deduplicates it.

Durable is a config switch (LLM_BACKEND=durable plus DURABLE_API_URL/KEY/PROJECT); the default is direct
Anthropic. `python -m swarm.governance` prints the summary that /status serves.
"""
import json
import os
import sqlite3
from collections import Counter

from swarm.state import RUNS

# rule id (as written in receipts by swarm/supervisor.py) -> the rule in plain words
RULES = {
    "out_of_scope": "Each agent may only send its own action kinds; anything else is denied.",
    "agent_budget_exceeded": "Each agent has a spend budget per run; going over it is denied.",
    "cash_reserve": "Cash never drops below $1,000,000 after an action.",
    "no_weather_override": "Never override the weather gate on a launch.",
    "azimuth_outside_corridor": "Launch azimuth must stay inside the home pad's safety corridor.",
    "launch_without_payload": "No launch without a payload (a bare rocket earns nothing and dies to debris).",
    "payload_without_site_autonomy": "No payload launch before its onboard site software is uploaded.",
    "trade_size_cap": "No single spot trade above 500 t.",
    "unqualified_flight_software": "No live launch with flight software that has not passed the flight stand.",
}
PROCESS_RULES = [
    "Only the planner sends actions to the sim; agents and Claude only propose.",
    "A phase counts as done only on the sim's own ok action_receipt, never on HTTP 200.",
    "No model call between a sensor read and a command; Claude runs between phases only.",
    "No secrets in git, logs or chat.",
]


def backend():
    """Which model path the strategist tries first."""
    b = os.environ.get("LLM_BACKEND", "anthropic").strip().lower() or "anthropic"
    return b if b in ("anthropic", "durable") else "anthropic"


def _receipts(path=None):
    path = path or RUNS / "receipts.jsonl"
    rows = []
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def _checkpoints(db=None):
    db = db or RUNS / "swarm.db"
    if not db.exists():
        return {}
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=5)
    try:
        keys = [r[0] for r in con.execute("select k from kv where k like 'done:%'")]
    except sqlite3.Error:
        keys = []
    finally:
        con.close()
    out = {}
    for k in keys:  # done:<match>:<mission>:<phase>
        parts = k.split(":")
        if len(parts) >= 4:
            out.setdefault(parts[-2], []).append(parts[-1])
    return {m: sorted(p) for m, p in out.items()}


def summary(receipts_path=None, db=None, recent=10):
    rows = _receipts(receipts_path)
    gate = [r for r in rows if r.get("agent") not in ("strategist", "sim", "planner")]
    traces = [r for r in rows if r.get("agent") == "strategist"]
    denied = Counter(r.get("rule") for r in gate if not r.get("allowed"))
    return {
        "backend": backend(),
        "durable": "off (local governance)" if backend() != "durable" else "on",
        "rules": RULES,
        "process_rules": PROCESS_RULES,
        "gate": {"allowed": sum(1 for r in gate if r.get("allowed")), "denied": sum(denied.values()),
                 "denied_by_rule": dict(denied)},
        "recent_gate": [{k: r.get(k) for k in ("ts", "agent", "rule", "allowed")} |
                        {"kind": (r.get("action") or {}).get("kind")} for r in gate[-recent:]],
        "traces": {"count": len(traces), "answered": sum(1 for r in traces if r.get("allowed")),
                   "models": dict(Counter((r.get("state") or {}).get("model") for r in traces if r.get("allowed"))),
                   "input_tokens": sum((r.get("state") or {}).get("input_tokens") or 0 for r in traces),
                   "output_tokens": sum((r.get("state") or {}).get("output_tokens") or 0 for r in traces)},
        "sim_receipts": {"ok": sum(1 for r in rows if r.get("agent") == "sim" and r.get("allowed")),
                         "failed": sum(1 for r in rows if r.get("agent") == "sim" and not r.get("allowed"))},
        "checkpoints": _checkpoints(db),
    }


if __name__ == "__main__":
    print(json.dumps(summary(), indent=1, default=str))
