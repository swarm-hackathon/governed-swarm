"""Lane 4: open-source durable harness for the strategist (LangGraph + SQLite checkpoints).

Same contract as strategist.advise (advice only, never raises, one receipt per decision), but the
decision runs as a LangGraph state machine checkpointed to runs/harness.db:

    prepare -> model -> validate -> receipt
                 ^          |
                 +-- retry -+   (next model path if a reply is unusable, at most once per path)

Durability: each decision has a thread_id (kind, phase, tick unless given). Asking again with the same
thread_id after a crash or restart resumes from the last checkpoint, and if the decision already finished
it returns the stored advice WITHOUT a second model call. So retries are idempotent, like the planner's
idempotency keys for sim actions.

Enable with STRATEGIST_HARNESS=langgraph (strategist.advise routes here). Needs:
    .venv/bin/pip install -r requirements-harness.txt
If LangGraph is missing or the harness itself fails, strategist.advise falls back to its plain path.

    python -m swarm.harness            # offline demo with a fake model: runs, then replays from checkpoint
"""
import json
import time
from typing import Any, Dict, List, Optional, TypedDict

from swarm import receipts
from swarm.state import RUNS

DB = RUNS / "harness.db"


class S(TypedDict, total=False):
    context: Dict[str, Any]
    kind: str
    user: str
    paths: List[str]          # remaining path names to try, in order
    attempts: List[Dict[str, Any]]
    text: Optional[str]
    meta: Dict[str, Any]
    ran: Optional[str]
    advice: Optional[Dict[str, Any]]
    started: float
    done: bool


def _graph(call):
    from langgraph.graph import END, START, StateGraph
    from swarm import strategist as st

    def prepare(s: S) -> S:
        ctx = dict(s["context"] or {})
        kind = ctx.get("kind") if ctx.get("kind") in st.DECISIONS else "failure"
        ctx["kind"] = kind
        ctx.setdefault("recent_receipts", st._recent_receipts())
        return {"context": ctx, "kind": kind, "user": json.dumps(ctx, sort_keys=True, default=str),
                "paths": [p for p, _ in st._paths()], "attempts": [], "started": time.time(), "done": False}

    def model(s: S) -> S:
        kws = dict(st._paths())
        paths = list(s["paths"])
        path = paths.pop(0)
        try:
            text, meta = call(path, kws[path], s["user"])
            return {"paths": paths, "text": text, "meta": meta, "ran": path}
        except Exception as e:
            att = s["attempts"] + [{"path": path, "error": "%s: %s" % (type(e).__name__, str(e)[:160])}]
            return {"paths": paths, "text": None, "meta": {}, "ran": None, "attempts": att}

    def validate(s: S) -> S:
        if s.get("text") is None:
            return {"advice": None}
        try:
            return {"advice": st.parse(s["text"], s["kind"])}
        except Exception as e:
            att = s["attempts"] + [{"path": s["ran"], "error": "unusable reply: %s" % str(e)[:160]}]
            return {"advice": None, "ran": None, "attempts": att}

    def after_validate(s: S) -> str:
        if s.get("advice") is None and s.get("paths"):
            return "model"
        return "receipt"

    def receipt(s: S) -> S:
        kind, ctx, meta, ran = s["kind"], s["context"], s.get("meta") or {}, s.get("ran")
        advice = s.get("advice")
        errors = ["%s: %s" % (a["path"], a["error"]) for a in s.get("attempts", [])]
        if advice is None:
            why = "; ".join(errors) or "no model path configured"
            advice = {"decision": st.SAFE[kind], "rationale": "strategist unavailable: " + why,
                      "wait_ticks": 0, "proposals": []}
            ran, meta = None, {}
        advice = dict(advice, reason=advice["rationale"], model=meta.get("model"), path=ran,
                      request_id=meta.get("request_id"), harness="langgraph")
        pulse = ctx.get("telemetry") or {}
        snap = {"kind": kind, "phase": ctx.get("phase"), "tick": pulse.get("tick"), "cash": pulse.get("cash"),
                "model": meta.get("model"), "path": ran, "request_id": meta.get("request_id"),
                "input_tokens": meta.get("input_tokens"), "output_tokens": meta.get("output_tokens"),
                "seconds": round(time.time() - s["started"], 1), "errors": errors, "harness": "langgraph",
                "thread_id": ctx.get("_thread_id"),
                "proposals": [{"agent": p.get("agent"), "ok": p.get("ok"),
                               "kind": (p.get("action") or {}).get("kind") if isinstance(p.get("action"), dict) else None}
                              for p in advice["proposals"]]}
        receipts.write("strategist", {"kind": kind, "phase": ctx.get("phase"), "decision": advice["decision"],
                                      "wait_ticks": advice["wait_ticks"]},
                       advice["rationale"], ran is not None, snap)
        return {"advice": advice, "done": True}

    g = StateGraph(S)
    for name, fn in (("prepare", prepare), ("model", model), ("validate", validate), ("receipt", receipt)):
        g.add_node(name, fn)
    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", lambda s: "model" if s["paths"] else "receipt", ["model", "receipt"])
    g.add_edge("model", "validate")
    g.add_conditional_edges("validate", after_validate, ["model", "receipt"])
    g.add_edge("receipt", END)
    return g


def thread_id(context):
    c = context or {}
    tick = (c.get("telemetry") or {}).get("tick")
    return c.get("thread_id") or "%s:%s:%s" % (c.get("kind", "failure"), c.get("phase"), tick)


def advise(context, call=None, db=DB):
    """Run one decision through the checkpointed graph. Raises only if LangGraph itself is unusable."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from swarm import strategist as st
    st._env()
    call = call or st._call
    tid = thread_id(context)
    ctx = dict(context or {}, _thread_id=tid)
    RUNS.mkdir(exist_ok=True)
    with SqliteSaver.from_conn_string(str(db)) as saver:
        app = _graph(call).compile(checkpointer=saver)
        cfg = {"configurable": {"thread_id": tid}}
        prior = app.get_state(cfg)
        if prior.values.get("done"):          # finished before: return stored advice, no new model call
            return dict(prior.values["advice"], replayed=True)
        if prior.next:                        # interrupted mid-run: resume from the last checkpoint
            out = app.invoke(None, cfg)
        else:
            out = app.invoke({"context": ctx}, cfg)
    return out["advice"]


if __name__ == "__main__":
    import tempfile
    from pathlib import Path
    calls = []

    def fake(path, kw, user):
        calls.append(path)
        return ('{"decision": "wait", "rationale": "weather clears in 3 ticks", "wait_ticks": 3}',
                {"model": "fake", "request_id": "req_demo"})

    import os
    os.environ.setdefault("ANTHROPIC_API_KEY", "demo")
    db = Path(tempfile.mkdtemp()) / "h.db"
    ctx = {"kind": "failure", "phase": "launch", "failure": "weather scrub", "telemetry": {"tick": 1}}
    a = advise(ctx, call=fake, db=db)
    b = advise(ctx, call=fake, db=db)
    print(json.dumps({"first": a["decision"], "second": b["decision"], "replayed": b.get("replayed"),
                      "model_calls": len(calls)}))
