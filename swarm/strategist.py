"""Lane 4 strategist: Fable 5.2 decides between phases. Advice only; it never sends an action.

    advice = strategist.advise({"kind": "failure", "phase": "launch", "failure": "...", "telemetry": pulse})
    advice = strategist.advise({"kind": "next_mission", "econ_table": {...}, "telemetry": pulse})
    advice = strategist.next_mission()   # same, with Lane 3's econtable filled in (free endpoints only)

Returns {"decision", "rationale", "proposals", "reason", "wait_ticks", "model", "path", "request_id"}.
  decision   failure:      retry | wait | stop
             next_mission: build | hold
  proposals  [{"agent", "action", "est_cost_usd", "ok", "problems"}]. Shape-checked here only; the
             planner must still pass each one through Supervisor.check before anything is sent.
  reason / wait_ticks mirror swarm/replan.py, so the planner can swap replan.advise for this.

Routing: LLM_BACKEND=anthropic (default) calls Claude directly; azure and durable are config switches
(swarm/llm.py) that fall back to direct Anthropic. Each backend is retried with backoff. Every call writes one line to runs/receipts.jsonl saying which path ran. Any error returns
the safe decision (stop / hold); this function never raises and is never called from a flight loop.

    python -m swarm.strategist failure launch "weather hold"     # one real call, prints the advice
    python -m swarm.strategist next_mission        # one real call with the econ table
"""
import json
import os
import sys
import time
from pathlib import Path

from swarm import llm, receipts
from swarm.state import RUNS
from swarm.supervisor import BUDGET_USD, CASH_RESERVE, SCOPE

MODEL = "claude-fable-5-2"
# The Durable "Hackathon" project allow-list has claude-fable-5-1 but not 5-2 (console, Models and prices).
DURABLE_MODEL = os.environ.get("DURABLE_MODEL", "claude-fable-5-1")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
DECISIONS = {"failure": ("retry", "wait", "stop"), "next_mission": ("build", "hold")}
SAFE = {"failure": "stop", "next_mission": "hold"}
SYSTEM = """You are the between-phase strategist for the company "Durable Dudes" in Space Race, a live
space-company sim scored on net economic value (NEV) at match end. Deterministic code flies the
vehicles and one writer process sends every action. You give advice; a supervisor checks agent scope,
per-agent budget and a cash reserve of ${reserve:,} before anything is sent.

The request has a "kind":
- "failure": a mission phase just failed. Decide retry (same phase, new attempt), wait (weather, cash
  or a transit will clear on its own; give wait_ticks) or stop (needs a human or a code change).
- "next_mission": the last mission finished. Decide build (start another satellite mission now) or
  hold. Build only if the payback in ticks is shorter than the ticks left in the match and cash stays
  above the reserve after the estimated cost. Use the economics table when it is given.

Standing rules for "build" (also enforced in code where noted):
- Pick the destination by debris: wear follows the debris tonnes at the node (catalog orbital_debris_t). The
  supervisor blocks launches to nodes above the debris limit; if the econ table's best node is blocked, say hold.
- Prove before scaling: no new build or launch while any station we have is faulted, hot or below 95% health
  (enforced). A first station should run about 50 ticks healthy before a second goes to the same node.
- Every flight to a node with stations should carry repair stock: repair_assembly uses co-located
  structural_parts (docs). Unconfirmed: it may also need a fabricator or shipyard_core there, and avionics below 65%.
- Build only if payback is under about 0.6 x the ticks left; no launches after the launch cutoff tick (enforced).
- Insure a kit only when the chance of losing it exceeds about 18% (premium 8%, payout 45%).
- For a new station's first tick, a duty cycle near 0.5 avoids a thermal spike; raise it once the bus is stable.

Never propose a weather override or spending below the cash reserve. Proposals are optional and each
is one sim action for one agent. Agents, the action kinds they may use, and their budgets per run:
{scopes}

Reply with one JSON object and nothing else:
{{"decision": "<one of the allowed decisions>", "rationale": "<two sentences at most, with the numbers>",
  "wait_ticks": <int, 0 unless waiting>,
  "proposals": [{{"agent": "<agent>", "action": {{"kind": "<action kind>", ...}}, "est_cost_usd": <number>}}]}}"""


def _env():
    """Read .env the same way the adapter does, so the CLI works without the adapter being built."""
    f = Path(__file__).resolve().parent.parent / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _system():
    scopes = "\n".join("- %s: %s (budget $%s)" % (a, ", ".join(sorted(k)) or "none", format(BUDGET_USD.get(a, 0), ","))
                       for a, k in SCOPE.items())
    return SYSTEM.format(reserve=CASH_RESERVE, scopes=scopes)


def _recent_receipts(n=12):
    path = RUNS / "receipts.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines()[-n:]:
        try:
            r = json.loads(line)
            rows.append({k: r.get(k) for k in ("agent", "action", "rule", "allowed")})
        except ValueError:
            pass
    return rows


def _paths():
    """(name, client kwargs) in the order to try."""
    return llm.paths(durable_kwargs)  # LLM_BACKEND decides; Durable only when LLM_BACKEND=durable


PROXY = "/v1/proxy/anthropic"


def durable_kwargs(url, key, project, transport=None):
    """Client kwargs for the Durable Rung 0 proxy (spec: <url>/v1/openapi.json, operation
    proxyAnthropicMessages): POST <url>/v1/proxy/anthropic/messages with "Authorization: Bearer dik_..."
    and the required DI-Project header. BYOK: the SDK still sends ANTHROPIC_API_KEY as x-api-key for the
    upstream call. The SDK appends /v1/messages to base_url, so a request hook maps that onto the proxy path."""
    import httpx
    root = url[:-3] if url.endswith("/v1") else url

    def to_proxy(request):
        if request.url.path.startswith(PROXY + "/v1/"):
            request.url = request.url.copy_with(path=PROXY + request.url.path[len(PROXY) + 3:])

    client = httpx.Client(timeout=90, transport=transport, event_hooks={"request": [to_proxy]})
    return {"base_url": root + PROXY, "auth_token": key, "api_key": os.environ.get("ANTHROPIC_API_KEY"), "default_headers": {"DI-Project": project, "DI-Mode": "enforce"},
            "http_client": client}


def _call(path, client_kw, user):
    """One model call. Returns (text, meta). Raises on any failure, including a refusal."""
    import anthropic
    client = llm.client(path, client_kw, timeout=90, max_retries=1)
    kw = dict(model=DURABLE_MODEL if path == "durable" else MODEL, max_tokens=16000, system=_system(),
              output_config={"effort": os.environ.get("STRATEGIST_EFFORT", "medium")},
              messages=[{"role": "user", "content": user}])
    try:
        if path == "anthropic":  # direct calls get a server-side fallback model if Fable declines
            msg = client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kw)
        else:  # the gateway may not accept beta fields
            msg = client.messages.create(**kw)
    except TypeError:  # an older SDK without `fallbacks` / `output_config`: send the plain request
        kw.pop("output_config", None)
        msg = client.messages.create(**kw)
    if msg.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError("model stopped with " + msg.stop_reason)
    text = "".join(b.text for b in msg.content if b.type == "text")
    return text, {"model": msg.model, "request_id": msg._request_id,
                  "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}


def check_proposal(p):
    """Problems that make a proposal unusable. Shape only; budget and cash are the supervisor's job."""
    probs = []
    agent, action = p.get("agent"), p.get("action")
    if agent not in SCOPE:
        probs.append("unknown agent %r" % (agent,))
    if not isinstance(action, dict) or not action.get("kind"):
        return probs + ["action needs a kind"]
    if agent in SCOPE and action["kind"] not in SCOPE[agent]:
        probs.append("%s is outside the %s scope" % (action["kind"], agent))
    if action.get("weather_override"):
        probs.append("weather_override is not allowed")
    cost = p.get("est_cost_usd", 0)
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0:
        probs.append("est_cost_usd must be a non-negative number")
    return probs


def parse(text, kind):
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("no JSON object in the reply")
    out = json.loads(text[a:b + 1])
    if out.get("decision") not in DECISIONS[kind]:
        raise ValueError("unknown decision %r" % (out.get("decision"),))
    proposals = []
    for p in out.get("proposals") or []:
        if not isinstance(p, dict):
            continue
        probs = check_proposal(p)
        cost = p.get("est_cost_usd", 0)
        proposals.append({"agent": p.get("agent"), "action": p.get("action"),
                          "est_cost_usd": float(cost) if not probs else 0.0,
                          "ok": not probs, "problems": probs})
    try:
        wait = max(0, int(out.get("wait_ticks") or 0))
    except (TypeError, ValueError):
        wait = 0
    return {"decision": out["decision"], "rationale": str(out.get("rationale", ""))[:400],
            "wait_ticks": wait, "proposals": proposals}


def advise(context, call=_call):
    """context: {"kind": "failure" | "next_mission", ...anything JSON-serialisable}. Never raises."""
    _env()
    if os.environ.get("STRATEGIST_HARNESS") == "langgraph":  # open-source durable harness (swarm/harness.py)
        try:
            from swarm import harness
            return harness.advise(context, call=call)
        except Exception as e:  # LangGraph missing or broken: fall through to the plain path below
            context = dict(context or {}, harness_error="%s: %s" % (type(e).__name__, str(e)[:120]))
    context = dict(context or {})
    kind = context.get("kind") if context.get("kind") in DECISIONS else "failure"
    context["kind"] = kind
    context.setdefault("recent_receipts", _recent_receipts())
    pulse = context.get("telemetry") or {}
    snap = {"kind": kind, "phase": context.get("phase"), "tick": pulse.get("tick"), "cash": pulse.get("cash"),
            "inputs": sorted(k for k in context if k != "kind")}
    user = json.dumps({k: v for k, v in context.items() if not k.startswith("_")}, sort_keys=True, default=str)
    errors, advice, meta, ran = [], None, {}, None
    started = time.time()
    for path, client_kw in _paths():
        def attempt(path=path, client_kw=client_kw):
            text, m = call(path, client_kw, user)
            return parse(text, kind), m
        got, errs = llm.with_retry(attempt, sleep=context.get("_sleep", time.sleep))  # backoff, then next backend
        errors += ["%s: %s" % (path, e) for e in errs]
        if got is not None:
            (advice, meta), ran = got, path
            break
    if advice is None:
        why = "; ".join(errors) or "no DURABLE_API_URL/DURABLE_API_KEY/DURABLE_PROJECT or ANTHROPIC_API_KEY set"
        advice = {"decision": SAFE[kind], "rationale": "strategist unavailable: " + why,
                  "wait_ticks": 0, "proposals": []}
    advice.update(reason=advice["rationale"], model=meta.get("model"), path=ran,
                  request_id=meta.get("request_id"))
    snap.update(model=meta.get("model"), path=ran, request_id=meta.get("request_id"),
                input_tokens=meta.get("input_tokens"), output_tokens=meta.get("output_tokens"),
                seconds=round(time.time() - started, 1), errors=errors,
                proposals=[{"agent": p["agent"], "kind": (p["action"] or {}).get("kind") if isinstance(p["action"], dict) else None,
                            "ok": p["ok"]} for p in advice["proposals"]])
    try:  # local trace of every model call (swarm/localgov.py); never blocks the advice
        from swarm.localgov import Governance
        Governance().trace("strategist", "%s:%s" % (kind, context.get("phase") or ""), user, backend=ran,
                           model=meta.get("model"), input_tokens=meta.get("input_tokens"),
                           output_tokens=meta.get("output_tokens"), latency_s=round(time.time() - started, 2),
                           decision=advice["decision"], error="; ".join(errors) or None)
    except Exception:
        pass
    receipts.write("strategist", {"kind": kind, "phase": context.get("phase"), "decision": advice["decision"],
                                  "wait_ticks": advice["wait_ticks"]},
                   advice["rationale"], ran is not None, snap)
    return advice


def econ_context(get=None):
    """Lane 3's econtable as strategist input. Free endpoints only (catalog, market macro, whoami); never
    company state or telemetry. `get(path)` can be stubbed for tests; econtable.py itself is not edited."""
    import contextlib
    import io
    from swarm import econtable
    e, cache, real_get = econtable.env(), {}, econtable.get
    fetch = get or (lambda path: real_get(path, e))  # bind the real get before it is swapped below

    def cached(path, _e=None):
        if path not in cache:
            cache[path] = fetch(path)
        return cache[path]

    orig, econtable.get = econtable.get, cached  # main() calls econtable.get; reuse one fetch per endpoint
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            econtable.main()
    finally:
        econtable.get = orig
    who = cached("/v1/company/whoami")
    return {"tick": who["tick"], "cash_usd": who["cash_usd"], "ticks_left": econtable.MATCH_TICKS - who["tick"],
            "cash_floor_usd": econtable.CASH_FLOOR,
            "revenue_so_far_usd": {"power": who.get("beamed_power_revenue_usd"),
                                   "compute": who.get("orbital_compute_revenue_usd")},
            "table": buf.getvalue()}


def next_mission(extra=None, call=_call, get=None):
    """Between missions: econ table in, build | hold out. Never raises; if the table fails, asks without it.

        advice = strategist.next_mission({"last_mission": "m2", "result": "power_sat_3 deployed"})
    """
    ctx = {"kind": "next_mission"}
    try:
        econ = econ_context(get)
        ctx.update(econ_table=econ, telemetry={"tick": econ["tick"], "cash": econ["cash_usd"]})
    except Exception as ex:  # a missing table must not block the advice
        ctx["econ_error"] = "%s: %s" % (type(ex).__name__, str(ex)[:160])
    ctx.update(extra or {})
    ctx["kind"] = "next_mission"
    return advise(ctx, call=call)


if __name__ == "__main__":
    args = sys.argv[1:]
    ctx = {"kind": args[0] if args else "next_mission"}
    if ctx["kind"] == "next_mission":
        print(json.dumps(next_mission(), indent=1))
        sys.exit()
    if ctx["kind"] == "failure":
        ctx.update(phase=args[1] if len(args) > 1 else "launch", failure=args[2] if len(args) > 2 else "unknown")
    print(json.dumps(advise(ctx), indent=1))
