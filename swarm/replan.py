"""Claude re-planner. Called between phases only, after a failure; never in a flight loop.
It proposes one of a fixed set of decisions. The planner and supervisor decide what happens."""
import json, os
from swarm.state import RUNS

MODEL = "claude-fable-5-2"
DECISIONS = ("retry", "wait", "stop")
SYSTEM = (
    "You are the mission planner for a team playing Space Race, a live space-company sim scored on "
    "net economic value. A phase of the mission just failed. Decide the next move from: "
    "retry (same phase, new attempt), wait (a condition like weather or cash will clear on its own), "
    "stop (needs a human or a code change). Never suggest overriding weather or breaking the cash reserve. "
    'Answer with JSON only: {"decision": "retry|wait|stop", "reason": "<one sentence>", "wait_ticks": <int>}')


def recent_receipts(n=12):
    path = RUNS / "receipts.jsonl"
    if not path.exists():
        return []
    rows = path.read_text().splitlines()[-n:]
    return [json.loads(r) for r in rows]


def advise(phase, why, pulse=None):
    """Return {"decision", "reason", "wait_ticks", "model"}; falls back to stop on any error."""
    fallback = {"decision": "stop", "reason": "re-planner unavailable", "wait_ticks": 0, "model": None}
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return fallback
    try:
        import anthropic
        client = anthropic.Anthropic(timeout=30, max_retries=1)
        context = {"failed_phase": phase, "failure": why, "telemetry": pulse or {},
                   "recent_receipts": recent_receipts()}
        msg = client.messages.create(model=MODEL, max_tokens=300, system=SYSTEM,
                                     messages=[{"role": "user", "content": json.dumps(context, default=str)}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
        text = text[text.find("{"):text.rfind("}") + 1]
        out = json.loads(text)
        if out.get("decision") not in DECISIONS:
            return dict(fallback, reason="re-planner gave an unknown decision")
        return {"decision": out["decision"], "reason": str(out.get("reason", ""))[:300],
                "wait_ticks": int(out.get("wait_ticks") or 0), "model": MODEL}
    except Exception as e:  # never let planning break the mission loop
        return dict(fallback, reason="re-planner error: %s" % type(e).__name__)
