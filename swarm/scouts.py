"""Scout swarm: agents that look for ways to earn and to travel further, using code as their action.

Each scout is one model call that returns a short Python program. The program runs in a sandbox with
read-only tools (market, RFPs, listings, leaderboard, map, transfer solver). It can:
  propose(...)   put an opportunity on its task row (never sends anything)
  spawn(goal)    create a child scout for a sub-problem (caps: depth 3, 8 live, parent pays the budget)
So the swarm grows where the data is interesting. Proposals are ranked; $0 actions that pass the
supervisor are sent by the dispatcher when --live; anything that costs money is written to
runs/proposals.jsonl as needs_team unless SCOUT_AUTO_USD allows it.

    python -m swarm.scouts              one dry cycle: prints the ranked opportunities, sends nothing
    python -m swarm.scouts --live       also sends the $0 actions (takes the single-writer lock)
    python -m swarm.scouts --loop       repeat every SCOUT_EVERY ticks
    python -m swarm.scouts --no-llm     hand-written scout programs only
"""
import ast, json, math, os, sys, time

from swarm import llm, receipts, strategist
from swarm.localgov import Governance
from swarm.state import RUNS
from swarm.tasks import MAX_DEPTH, Swarm, SwarmError

AUTO_USD = float(os.environ.get("SCOUT_AUTO_USD", "0"))       # spend the swarm may commit without the team
SCOUT_EVERY = int(os.environ.get("SCOUT_EVERY", "120"))
MAX_AGENTS = int(os.environ.get("SCOUT_MAX_AGENTS", "6"))     # model calls per cycle
FREE_KINDS = {"publish_service_listing", "send_comms"}        # may be sent with no human, through the supervisor
ROOT_GOALS = [
    "Find ways to earn money with what we have now: no rocket, no assets in orbit, one Earth pad, cash only. "
    "Look at buy orders, RFPs and what other teams sell and charge.",
    "Find the furthest destination we can reach and what it costs: rank nodes by distance from Earth and by "
    "the delta-v from leo_freeflyer, against what a new Starter Lifter can do.",
]
BANNED = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith, ast.Try, ast.Raise,
          ast.ClassDef, ast.Delete, ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom)
SAFE_BUILTINS = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in (
    "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max", "min", "range",
    "round", "set", "sorted", "str", "sum", "tuple", "zip", "isinstance", "print")}
TOOL_DOC = """Tools (plain Python, no imports, no attribute names starting with "_"):
  tick() -> int; cash() -> float; ticks_left() -> int
  spot() -> {commodity: usd_per_t}      Earth prices at our pad (buying costs about 1.3x this)
  orders() -> [{node_id, commodity, side ('buy'|'sell'), limit_price, quantity, company_id}]
  rfps() -> [{id, title, kind, commodity, quantity, payout, bid_deadline_tick, deadline_tick, target_node, bid_count}]
  listings() -> [{id, company_id, service_kind, node_id, unit_price, capacity, description}]
  leaders(n) -> [{rank, name, nev, assets_value, contracts_completed}]
  nodes() -> [{id, body, kind, collision_risk_pct, distance_km}]   distance from Earth's centre now
  transfer(src, dst) -> {ok, dv_total_ms, tof_hours} or {ok: False, error}   our Lambert solver, not server-verified
  lifter() -> {cargo_t, dv_empty_ms, dv_with_11t_ms, launch_cost_usd}   a new Starter Lifter, fuelled
  note(text)                         record a finding for the report
  propose(title, actions, est_cost_usd, est_payoff_usd, distance_km=0, why='')
                                     actions: list of sim action dicts (may be empty for an idea that needs a human)
  spawn(goal, budget_usd=0) -> id    create a child scout for one sub-problem worth a closer look
Rules: only read and propose. Never invent prices; use the tools. Keep the program under 60 lines.
No import, try, raise, class, with or global. transfer() is slow: call it at most 40 times."""
SYSTEM = """You are a scout agent in a governed swarm playing Space Race for the company "Durable Dudes"
(company id co-36982, scored on net economic value; the team also wants to travel as far as it can).
Your action is code: reply with ONE Python program and nothing else, no markdown fences. It runs once in a
sandbox with the tools below. Compute with real numbers from the tools, call propose() for each opportunity
that has a positive expected value or reaches further than we have been, and call spawn() for at most two
sub-problems that deserve their own scout. A supervisor and a human budget gate everything you propose.

""" + TOOL_DOC

# Hand-written scout programs: the fallback when the model is unavailable, and the examples the model sees.
FALLBACK_MONEY = '''
cargo = lifter()["cargo_t"]; launch = lifter()["launch_cost_usd"]; prices = spot()
for o in orders():
    if o["side"] == "buy" and o["commodity"] in prices:
        qty = min(o["quantity"], cargo)
        gain = qty * (o["limit_price"] - 1.3 * prices[o["commodity"]])
        if gain > 0:
            propose("Deliver %.1f t %s to %s buyer %s" % (qty, o["commodity"], o["node_id"], o["company_id"]),
                    [], launch + 1.3 * prices[o["commodity"]] * qty, o["limit_price"] * qty, 0,
                    "bid %.0f/t vs Earth %.0f/t; one launch carries %.1f t" % (o["limit_price"], prices[o["commodity"]], cargo))
for r in rfps():
    if r.get("bid_deadline_tick", 0) > tick():
        propose("RFP %s: %s" % (r["id"], r.get("title")), [], 0, r.get("payout") or 0, 0,
                "kind %s, bids so far %s, bid deadline tick %s" % (r.get("kind"), r.get("bid_count"), r.get("bid_deadline_tick")))
mine = [l for l in listings() if l["company_id"] == "co-36982"]
rides = sorted(l["unit_price"] for l in listings() if l["service_kind"] == "launch_rideshare")
if rides and not [l for l in mine if l["service_kind"] == "launch_rideshare"]:
    note("%d rideshare listings, median $%.0f; we list none (we have no rocket to fly one)" % (len(rides), rides[len(rides) // 2]))
note("we have %d listings live" % len(mine))
'''
FALLBACK_TRAVEL = '''
lf = lifter(); best = None
for n in sorted(nodes(), key=lambda n: -n["distance_km"]):
    t = transfer("leo_freeflyer", n["id"])
    if t["ok"] and t["dv_total_ms"] <= lf["dv_empty_ms"]:
        propose("Fly an empty lifter to %s (%.0f km from Earth)" % (n["id"], n["distance_km"]), [],
                lf["launch_cost_usd"], 0, n["distance_km"],
                "dv %.0f m/s within the empty stage's %.0f; tof %.1f h; collision risk %.1f%%; solver not server-verified"
                % (t["dv_total_ms"], lf["dv_empty_ms"], t["tof_hours"], n["collision_risk_pct"]))
        best = best or n["id"]
note("furthest node within one empty lifter: %s" % best)
'''


class Data:
    """Free, read-only data for one cycle (each endpoint fetched once)."""

    def __init__(self, get):
        self.get, self.cache = get, {}

    def __call__(self, path):
        if path not in self.cache:
            self.cache[path] = self.get(path)
        return self.cache[path]


def lint(code):
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, BANNED):
            raise ValueError("%s is not allowed in scout code" % type(node).__name__)
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError("private attribute %r is not allowed" % node.attr)
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("name %r is not allowed" % node.id)
    return tree


def make_tools(data, sw, task_id, queue, out, planner=None):
    cat, who = data("/v1/catalog"), data("/v1/company/whoami")
    tick = who["tick"]

    def nodes():
        rows = []
        for n in cat["nodes"]:
            el = n.get("orbital_elements") or {}
            d = _distance_km(n, cat) if el else 0.0
            rows.append({"id": n["id"], "body": n.get("body_id"), "kind": n.get("kind"),
                         "collision_risk_pct": round(n.get("collision_risk_pct") or 0.0, 2), "distance_km": round(d)})
        return rows

    def transfer(src, dst):
        if planner is None:
            return {"ok": False, "error": "no solver"}
        try:
            return planner(src, dst, tick)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:80])}

    def propose(title, actions, est_cost_usd, est_payoff_usd, distance_km=0, why=""):
        row = {"task": task_id, "title": str(title)[:160], "actions": list(actions or []),
               "est_cost_usd": float(est_cost_usd or 0), "est_payoff_usd": float(est_payoff_usd or 0),
               "distance_km": float(distance_km or 0), "why": str(why)[:300]}
        out["proposals"].append(row)
        try:
            sw.propose(task_id, row["actions"], 0.0)
        except SwarmError:
            pass

    def spawn(goal, budget_usd=0):
        try:
            child = sw.spawn(task_id, "scout", str(goal)[:300], float(budget_usd or 0), deadline_s=600)
        except SwarmError as e:
            out["notes"].append("spawn refused: %s" % e)
            return None
        queue.append((child, str(goal)[:300]))
        return child

    lb = sorted(data("/v1/leaderboard").get("leaderboard") or [], key=lambda r: r.get("rank") or 1e9)
    return {
        "tick": lambda: tick, "cash": lambda: who["cash_usd"], "ticks_left": lambda: max(0, 10080 - tick),
        "spot": lambda: dict(cat.get("spot_prices_earth") or {}),
        "orders": lambda: [dict(o) for o in data("/v1/market/orderbook").get("orders") or []],
        "rfps": lambda: [dict(r) for r in data("/v1/rfps").get("rfps") or []],
        "listings": lambda: [dict(l) for l in data("/v1/p2p/listings").get("listings") or []],
        "leaders": lambda n=10: [{"rank": r.get("rank"), "name": (r.get("score") or {}).get("name"),
                                  "nev": (r.get("score") or {}).get("net_economic_value"),
                                  "assets_value": (r.get("score") or {}).get("physical_off_earth_assets_value"),
                                  "contracts_completed": (r.get("score") or {}).get("contracts_completed")} for r in lb[:n]],
        "nodes": nodes, "transfer": transfer,
        "lifter": lambda: {"cargo_t": 13.5, "dv_empty_ms": 4200.0, "dv_with_11t_ms": 2000.0, "launch_cost_usd": 435000.0},
        "note": lambda text: out["notes"].append(str(text)[:300]),
        "propose": propose, "spawn": spawn,
    }


def _distance_km(node, cat):
    """Rough distance from Earth's centre: the node's own orbit radius if it circles Earth, else its parent's."""
    el = node.get("orbital_elements") or {}
    parent = str(el.get("parent") or "").lower()
    a = float(el.get("a") or 0.0)
    au = 149_597_870.7
    if parent == "earth":
        return a
    if parent == "moon" or parent.startswith("earthmoon"):
        return 384_400.0 + (a if parent == "moon" else 0.0)
    if parent.startswith("sunearth"):
        return 1_500_000.0
    if parent == "sun":
        return abs(a * (au if a < 100 else 1.0) - au)
    body = {"mars": 1.524, "venus": 0.723, "mercury": 0.387, "jupiter": 5.203}.get(parent)
    return abs(body - 1.0) * au if body else 0.0


def run_code(code, tools):
    tree = lint(code)
    env = {"__builtins__": SAFE_BUILTINS}
    env.update(tools)
    exec(compile(tree, "<scout>", "exec"), env)  # noqa: S102 - linted, no imports, read-only tools


def write_code(goal, notes, call=None, step=1, own_notes=()):
    """One model call -> scout program. Returns (code, meta) or (None, error).
    Step 1 looks (note() what matters); step 2 sees its own notes and must propose() and spawn()."""
    user = json.dumps({"goal": goal, "step": "%d of 2" % step, "parent_notes": notes[-6:],
                       "your_notes_from_step_1": [n[:600] for n in own_notes][-25:],
                       "instruction": ("Look first: read the tools and note() the few numbers that decide this goal "
                                       "(short notes, at most 20)." if step == 1 else
                                       "Decide now: propose() every opportunity worth acting on, big or small, with "
                                       "real numbers, including risky ones (say the risk in why). spawn() at most two "
                                       "child scouts for sub-problems that need their own look.")})

    def one(path, kw):
        if call:
            return call(path, kw, user)
        c = llm.client(path, kw, timeout=90, max_retries=1)
        req = dict(model=strategist.DURABLE_MODEL if path == "durable" else strategist.MODEL, max_tokens=6000,
                   system=SYSTEM, messages=[{"role": "user", "content": user}])
        try:
            msg = c.messages.create(output_config={"effort": os.environ.get("SCOUT_EFFORT", "low")}, **req)
        except TypeError:
            msg = c.messages.create(**req)
        if msg.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError("model stopped with " + msg.stop_reason)
        text = "".join(b.text for b in msg.content if b.type == "text")
        return text, {"model": msg.model, "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}

    errors = []
    for path, kw in llm.paths(strategist.durable_kwargs):
        got, errs = llm.with_retry(lambda: one(path, kw))
        errors += errs
        if got:
            text, meta = got
            code = text.strip()
            if code.startswith("```"):
                code = code.split("\n", 1)[1].rsplit("```", 1)[0]
            return code, dict(meta, path=path)
    return None, {"error": "; ".join(errors) or "no model backend configured"}


def cycle(get, gov=None, use_llm=True, planner=None, call=None, max_agents=None):
    """One scouting pass. Returns {"agents", "proposals" (ranked), "notes"}. Sends nothing."""
    strategist._env()
    gov = gov or Governance()
    sw, data = Swarm(gov), Data(get)
    for t in sw.live():  # a new cycle starts with a clean tree; old scouts are retired, not left running
        try:
            sw.retire(t["id"], "new scout cycle")
        except Exception:  # noqa: BLE001
            pass
    manager, deputy = sw.start("earn and travel further", 1_000_000)
    queue, out, agents = [], {"proposals": [], "notes": []}, []
    for goal in ROOT_GOALS:
        queue.append((sw.spawn(deputy, "scout", goal[:300], 0, deadline_s=600), goal))
    fallbacks = {ROOT_GOALS[0]: FALLBACK_MONEY, ROOT_GOALS[1]: FALLBACK_TRAVEL}
    while queue and len(agents) < (max_agents or MAX_AGENTS):
        task_id, goal = queue.pop(0)
        started, code, meta = time.time(), None, {}
        source, err, before = "model", None, len(out["proposals"])
        if use_llm:  # two steps: look (notes), then decide (propose and spawn) with those notes in hand
            mine = {"proposals": out["proposals"], "notes": []}
            for step in (1, 2):
                code, meta = write_code(goal, out["notes"], call=call, step=step, own_notes=mine["notes"])
                if code is None:
                    break
                try:
                    run_code(code, make_tools(data, sw, task_id, queue, mine, planner))
                except Exception as e:  # noqa: BLE001 - a bad program fails alone
                    err = "step %d %s: %s" % (step, type(e).__name__, str(e)[:160])
                    break
            out["notes"] += mine["notes"][:8]
        if (not use_llm or code is None or err) and len(out["proposals"]) == before:
            code, source = fallbacks.get(goal), ("hand-written" if not err else "hand-written after model code failed")
            if code:
                try:
                    run_code(code, make_tools(data, sw, task_id, queue, out, planner))
                except Exception as e2:  # noqa: BLE001
                    err = (err or "") + "; fallback %s: %s" % (type(e2).__name__, str(e2)[:100])
        depth = sw._task(task_id)["depth"]
        agents.append({"task": task_id, "depth": depth, "goal": goal[:90], "source": source, "error": err})
        gov.trace("scout", "task %s depth %d" % (task_id, depth), goal, backend=meta.get("path"), model=meta.get("model"),
                  input_tokens=meta.get("input_tokens"), output_tokens=meta.get("output_tokens"),
                  latency_s=round(time.time() - started, 2), decision=source, error=err or meta.get("error"))
    for task_id, goal in queue:  # over the per-cycle cap: retired, their budget returns to the parent
        sw.retire(task_id, "cycle agent cap")
    ranked = sorted(out["proposals"], key=lambda p: (-(p["est_payoff_usd"] - p["est_cost_usd"]), -p["distance_km"]))
    return {"agents": agents, "proposals": ranked, "notes": out["notes"], "max_depth": MAX_DEPTH}


def act(result, api, state, sup, dispatcher, live):
    """Free actions that pass the supervisor go out through the dispatcher; the rest wait for the team."""
    sent, held = [], []
    tick = state.pulse.get("tick") or 0
    for i, p in enumerate(result["proposals"]):
        for j, action in enumerate(p["actions"]):
            cost = p["est_cost_usd"]
            free = action.get("kind") in FREE_KINDS and cost <= 0
            auto = free or cost <= AUTO_USD
            agent = "market" if action.get("kind") in FREE_KINDS else "industry"
            if auto and sup.check(agent, action, cost) and live:
                out = dispatcher.send("scout", "%d-%d" % (i, j), tick, [action], agent=agent, cash=state.pulse.get("cash"))
                sent.append({"title": p["title"], "kind": action.get("kind"), "result": out["reason"]})
            else:
                held.append({"title": p["title"], "kind": action.get("kind"), "est_cost_usd": cost})
        if not p["actions"] or p["est_cost_usd"] > AUTO_USD:
            rec = {"ts": time.time(), "tick": tick, "agent": "scout", "title": p["title"], "est_cost_usd": p["est_cost_usd"],
                   "est_payoff_usd": p["est_payoff_usd"], "distance_km": p["distance_km"], "why": "needs_team", "rationale": p["why"]}
            with open(RUNS / "proposals.jsonl", "a") as f:
                f.write(json.dumps(rec) + "\n")
    receipts.write("scout", {"kind": "scout_cycle", "agents": len(result["agents"]), "proposals": len(result["proposals"])},
                   "sent %d, held %d" % (len(sent), len(held)), True, {"tick": tick})
    return sent, held


def _planner():
    """Our Lambert solver with navsvc's sanity limits. Returns None if the solver is not importable."""
    try:
        from swarm import navsvc
        return lambda src, dst, tick: {k: v for k, v in navsvc.transfer({"src": src, "dst": dst, "tick": tick, "window_ticks": 4}).items()
                                       if k in ("ok", "dv_total_ms", "tof_hours", "error")}
    except Exception:  # noqa: BLE001
        return None


def main(argv):
    from swarm.adapter import Sim
    from swarm.dispatcher import Dispatcher
    from swarm.state import State
    from swarm.supervisor import Supervisor
    live, loop = "--live" in argv, "--loop" in argv
    state = State()
    api = Sim(state)
    if live:
        from swarm import writer_lock
        writer_lock.acquire("swarm.scouts --live")
    sup = Supervisor(state)
    last = None
    while True:
        who = api.whoami()
        state.pulse.update(cash=who["cash_usd"], tick=who["tick"])
        if last is None or who["tick"] - last >= SCOUT_EVERY:
            last = who["tick"]
            res = cycle(lambda p: api._call("GET", p, retry=True), gov=sup.gov, use_llm="--no-llm" not in argv,
                        planner=_planner())
            sent, held = act(res, api, state, sup, Dispatcher(api, sup.gov), live)
            # The crew reads opportunities.json (swarm/crew.py _opps): a plain list, best first.
            (RUNS / "opportunities.json").write_text(json.dumps(
                [{"title": p["title"], "why": p["why"], "expected_usd": round(p["est_payoff_usd"] - p["est_cost_usd"]),
                  "est_cost_usd": round(p["est_cost_usd"]), "distance_km": round(p["distance_km"]), "tick": who["tick"]}
                 for p in res["proposals"]], indent=1))
            (RUNS / "scout_cycle.json").write_text(json.dumps(dict(res, tick=who["tick"], sent=sent, held=held), indent=1))
            print("[scouts] tick %s: %d agents (%s), %d proposals, sent %d, held %d" % (
                who["tick"], len(res["agents"]), ", ".join("d%d %s" % (a["depth"], a["source"]) for a in res["agents"]),
                len(res["proposals"]), len(sent), len(held)), flush=True)
            for p in res["proposals"][:8]:
                print("   net $%+.0f  %8.0f km  %s | %s" % (p["est_payoff_usd"] - p["est_cost_usd"], p["distance_km"],
                                                           p["title"], p["why"][:110]), flush=True)
            for n in res["notes"][:6]:
                print("   note: " + n, flush=True)
        if not loop:
            return
        time.sleep(30)


if __name__ == "__main__":
    main(sys.argv[1:])
