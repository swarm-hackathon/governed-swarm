"""Crew: the idea swarm. Fable 5.2 plans revenue ideas; cheaper workers (Haiku 5.5, Sonnet 5.5) execute them.

    python -m swarm.crew                 # one cycle, dry run (prints what it would send)
    python -m swarm.crew --live          # one cycle, sends what the supervisor and treasury allow
    python -m swarm.crew --loop --live   # every CREW_EVERY ticks (default 150)

Each cycle:
  1. Context from free reads only (whoami, leaderboard, macro, listings, contracts, order book, RFPs, comms),
     the treasury status, last cycle's results and team ideas (runs/crew_ideas.txt, one "CREW IDEA" per line).
  2. Planner (Fable 5.2) returns up to MAX_IDEAS ideas, each with a worker tier and the action kinds it may use.
  3. Workers run in parallel: haiku for scans and drafting messages, sonnet where judgement or pricing matters.
     Each returns findings and proposed actions.
  4. Every action goes through treasury.approve_crew (cash floor, hold, crew caps) and Supervisor.check("crew").
     $0 actions send; paid actions send only inside the treasury's crew budget; anything else goes to
     runs/proposals.jsonl as needs_team. Nothing here touches flight or a thrust command.
Model calls go through swarm.llm: Durable first when LLM_BACKEND=durable (cheaper, governed), then direct
Anthropic. Every call's tokens and dollars go to runs/crew.jsonl and the treasury ledger, which caps $/hour.
"""
import concurrent.futures as cf
import json, os, re, sys, time

from swarm import llm, receipts, treasury
from swarm.adapter import Sim
from swarm.state import RUNS, State
from swarm.supervisor import Supervisor
from swarm.dispatcher import submit_once

OUR_ID = "co-36982"
PLANNER = "claude-fable-5-2"
WORKERS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}
PRICE = {"claude-fable-5-2": (8.0, 40.0), "claude-fable-5-1": (10.0, 50.0), "claude-sonnet-5-5": (2.0, 10.0),
         "claude-haiku-5-5": (0.10, 0.50)}  # $ per 1M input / output tokens
FALLBACK_BETA = "server-side-fallback-2026-07-01"
CREW_EVERY = int(os.environ.get("CREW_EVERY", 150))
MAX_IDEAS = 5
ACTION_KINDS = {
    "send_comms": '{"kind":"send_comms","recipient_id":"co-..." or null for broadcast,"topic":"...","body":"<=600 chars"}',
    "publish_service_listing": '{"kind":"publish_service_listing","service_kind":"software_license","node_id":"earth",'
                               '"unit_price":N,"capacity":N,"description":"<=500 chars"}',
    "cancel_listing": '{"kind":"cancel_listing","listing_id":"lst-..."}',
    "post_market_order": '{"kind":"post_market_order","node_id":"...","commodity":"...","side":"buy|sell",'
                         '"limit_price":N,"quantity":N,"ttl_ticks":N}',
    "cancel_market_order": '{"kind":"cancel_market_order","order_id":"..."}',
    "propose_p2p_contract": '{"kind":"propose_p2p_contract","counterparty_id":"co-...","payment":N,"duration_ticks":N,'
                            '"terms":{"kind":"software_license","program_id":"..."}}',
}
LOG = RUNS / "crew.jsonl"
PROTECTED = ("edge-45273", "debris shield")  # priced by swarm/pricing.py: the crew never relists or cancels it
MAX_COMMS = 6           # messages per cycle
DM_COOLDOWN = 300       # ticks before the crew messages the same company again


def guard(a, st, tick, comms_sent):
    """Crew-only rules on top of supervisor and treasury. Returns a reason to block, or None."""
    blob = json.dumps(a).lower()
    if a["kind"] in ("publish_service_listing", "cancel_listing") and any(p in blob for p in PROTECTED):
        return "protected listing (priced by swarm.pricing)"
    if a["kind"] == "cancel_listing" and not st.get("crew:listing:" + str(a.get("listing_id"))):
        return "crew may cancel only listings it created"
    if a["kind"] == "send_comms":
        if comms_sent >= MAX_COMMS:
            return "message cap for this cycle"
        to = a.get("recipient_id") or "broadcast"
        last = st.get("crew:dm:" + to)
        if last and tick - last < DM_COOLDOWN:
            return "messaged %s %d ticks ago" % (to, tick - last)
    return None


def _log(row):
    with open(LOG, "a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def _durable_kwargs():
    try:
        from swarm.strategist import durable_kwargs
        return durable_kwargs
    except Exception:
        return None


def ask(model, system, user, effort):
    """One model call through the configured backends. Returns (text, meta) or raises."""
    if not treasury.llm_allowed():
        raise RuntimeError("treasury: crew model spend is over its hourly cap")
    errs = []
    for path, kw in llm.paths(_durable_kwargs()):
        client = llm.client(path, kw, timeout=180, max_retries=1)
        req = dict(model=model, max_tokens=16000, system=system, output_config={"effort": effort},
                   messages=[{"role": "user", "content": user}])
        try:
            if path == "anthropic" and model != WORKERS["haiku"]:
                msg = client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **req)
            else:
                msg = client.messages.create(**req)
        except Exception as e:  # noqa: BLE001 - try the next backend
            errs.append("%s: %s" % (path, str(e)[:160]))
            continue
        if msg.stop_reason in ("refusal", "max_tokens"):
            errs.append("%s: stopped with %s" % (path, msg.stop_reason))
            continue
        pin, pout = PRICE.get(msg.model, PRICE.get(model, (8.0, 40.0)))
        usd = (msg.usage.input_tokens * pin + msg.usage.output_tokens * pout) / 1e6
        treasury.record("llm", usd, "%s via %s" % (msg.model, path))
        text = "".join(b.text for b in msg.content if b.type == "text")
        return text, {"model": msg.model, "path": path, "usd": round(usd, 4),
                      "in": msg.usage.input_tokens, "out": msg.usage.output_tokens}
    raise RuntimeError("all backends failed: " + "; ".join(errs))


def _json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in reply")
    return json.loads(m.group(0))


def _opps():
    """Scout finds (list, or a dict holding one); never lets a bad file stop the crew."""
    try:
        d = json.loads((RUNS / "opportunities.json").read_text())
        if isinstance(d, dict):
            d = d.get("opportunities") or d.get("items") or list(d.values())
        return list(d)[:8]
    except Exception:
        return []


def context(api, st):
    who = api.whoami()
    lb = api.leaderboard().get("leaderboard") or []
    me = next((r for r in lb if (r.get("score") or {}).get("company_id") == OUR_ID), {})
    get = lambda p: api._call("GET", p, retry=True)
    listings = get("/v1/p2p/listings").get("listings", [])
    contracts = [c for c in get("/v1/p2p/contracts").get("contracts", [])
                 if OUR_ID in (c.get("proposer_id"), c.get("counterparty_id"))]
    book = get("/v1/market/orderbook").get("orders", [])
    rfps = [r for r in get("/v1/rfps").get("rfps", []) if (r.get("bid_deadline_tick") or 0) > who["tick"]]
    macro = get("/v1/market/macro").get("sectors", {})
    comms = get("/v1/comms").get("messages", [])[-15:] if True else []
    ideas_f = RUNS / "crew_ideas.txt"
    last = [json.loads(l) for l in LOG.read_text().splitlines()[-12:]] if LOG.exists() else []
    return {
        "tick": who["tick"], "match_end_tick": 10080, "cash": who["cash_usd"], "nev": who["net_economic_value"],
        "rank": me.get("rank"), "teams": len(lb),
        "leaders": [(r["rank"], r["score"]["name"], round(r["score"]["net_economic_value"])) for r in lb[:6]],
        "treasury": json.loads((RUNS / "treasury.json").read_text()) if (RUNS / "treasury.json").exists() else {},
        "macro": {k: {"price": round(v["clearing_price_usd"]), "saturation": round(v["saturation_ratio"], 2),
                      "demand": round(v["demand_capacity"])} for k, v in macro.items()},
        "our_listings": [(l["id"], l["service_kind"], l["unit_price"], l["description"][:120]) for l in listings
                         if l.get("company_id") == OUR_ID],
        "other_listings": [(l["company_id"], l["service_kind"], l["unit_price"], l["node_id"], l["description"][:140])
                           for l in listings if l.get("company_id") != OUR_ID][:40],
        "our_contracts": [(c.get("id"), c.get("status"), c.get("proposer_id"), c.get("payment"),
                           json.dumps(c.get("terms"))[:120]) for c in contracts][-15:],
        "order_book": [(o.get("node_id"), o.get("commodity"), o.get("side"), o.get("limit_price"), o.get("remaining_qty"))
                       for o in book][:30],
        "open_rfps": [(r.get("id"), r.get("kind"), r.get("payout"), r.get("bid_deadline_tick")) for r in rfps],
        "recent_comms": [(m.get("sender_id"), m.get("topic"), str(m.get("body"))[:200]) for m in comms],
        "team_ideas": ideas_f.read_text().splitlines()[-10:] if ideas_f.exists() else [],
        # Lokesh's read-only scouts (swarm/scouts.py) write their top finds here
        "scout_opportunities": _opps(),
        "last_cycle": [{k: r.get(k) for k in ("kind", "idea", "result", "sent", "blocked")} for r in last],
        "assets_in_space": [{k: a.get(k) for k in ("label", "node_id", "health")} for a in treasury._assets()],
    }


PLAN_SYSTEM = (
    "You plan revenue for Durable Dudes (co-36982), a team in a space-economy simulation scored on net economic "
    "value (NEV). Your ideas are executed by cheaper worker models that can only read the context you are given "
    "and propose market actions; a deterministic supervisor and a treasury guard check every action, and paid "
    "actions are capped at a small crew budget. Flight, launches and building are handled by other agents: do not "
    "plan them, but you may plan selling, pricing, advertising, buying licences that unlock revenue, trading, and "
    "deals with other teams. Never plan anything that moves another company's starting cash to us (no sybil or "
    "funnel contracts) or that misleads other teams. Prefer ideas with real buyers in the context. "
    "Reply with one JSON object only: {\"ideas\": [{\"title\": str, \"why\": str, \"expected_usd\": number, "
    "\"cost_usd\": number, \"worker\": \"haiku\"|\"sonnet\", \"task\": str (complete instructions for the worker), "
    "\"allowed_actions\": [kinds from: %s]}]} with at most %d ideas, best first." % (", ".join(ACTION_KINDS), MAX_IDEAS))

WORK_SYSTEM = (
    "You are a worker agent for Durable Dudes (co-36982) in a space-economy simulation. Do exactly the task. Use only "
    "facts in the context; do not invent buyers, prices or ids. Every action you propose is checked by a supervisor "
    "and a treasury guard. Reply with one JSON object only: {\"result\": str (what you found or did, 1-3 sentences), "
    "\"actions\": [action objects, each exactly one of these shapes: %s], \"est_cost_usd\": number (cash these actions "
    "commit; 0 for messages, listings and sell orders)}. Return an empty actions list when nothing is worth doing.")


def run_cycle(api, st, sup, live):
    t0 = time.time()
    ctx = context(api, st)
    cyc = ctx["tick"]
    try:
        text, meta = ask(PLANNER, PLAN_SYSTEM, json.dumps(ctx, default=str), "high")
        ideas = _json(text).get("ideas", [])[:MAX_IDEAS]
    except Exception as e:  # noqa: BLE001
        _log({"cycle": cyc, "kind": "plan_failed", "result": str(e)[:300]})
        print("[crew] plan failed: %s" % str(e)[:300], flush=True)
        return
    _log({"cycle": cyc, "kind": "plan", "model": meta, "idea": [i.get("title") for i in ideas]})
    print("[crew] tick %d plan (%s via %s, $%.3f): %s" % (cyc, meta["model"], meta["path"], meta["usd"],
                                                         " | ".join(i.get("title", "?") for i in ideas)), flush=True)

    def work(idea):
        tier = idea.get("worker") if idea.get("worker") in WORKERS else "haiku"
        allowed = [k for k in idea.get("allowed_actions", []) if k in ACTION_KINDS]
        shapes = "; ".join(ACTION_KINDS[k] for k in allowed) or "(none: report only)"
        user = json.dumps({"task": idea.get("task"), "why": idea.get("why"), "context": ctx}, default=str)
        text, m = ask(WORKERS[tier], WORK_SYSTEM % shapes, user, "low" if tier == "haiku" else "medium")
        out = _json(text)
        acts = [a for a in out.get("actions", []) if isinstance(a, dict) and a.get("kind") in allowed]
        return idea, out, acts, m

    cycle_spent, comms_sent = 0.0, [0]
    with cf.ThreadPoolExecutor(max_workers=MAX_IDEAS) as ex:
        futs = [ex.submit(work, i) for i in ideas]
        for f in cf.as_completed(futs):
            try:
                idea, out, acts, m = f.result()
            except Exception as e:  # noqa: BLE001
                _log({"cycle": cyc, "kind": "worker_failed", "result": str(e)[:300]})
                continue
            est = float(out.get("est_cost_usd") or 0.0)
            sent, blocked = [], []
            for n, a in enumerate(acts):
                cost = est if n == 0 else 0.0  # count the batch's commitment once
                if a["kind"] == "post_market_order" and a.get("side") == "buy":
                    cost = max(cost, float(a.get("limit_price", 0)) * float(a.get("quantity", 0)))
                if a["kind"] == "propose_p2p_contract":
                    cost = max(cost, float(a.get("payment", 0)))
                why = guard(a, st, cyc, comms_sent[0])
                ok = why is None
                if ok:
                    ok, why = treasury.approve_crew(cost, float(ctx["cash"]), cycle_spent)
                if ok and sup.check("crew", a, est_cost=cost):
                    if a["kind"] == "send_comms":
                        comms_sent[0] += 1
                        if live:
                            st.put("crew:dm:" + (a.get("recipient_id") or "broadcast"), cyc)
                    if live:
                        r = submit_once(api, sup, "crew-%d-%d-%s" % (cyc, abs(hash(json.dumps(a, sort_keys=True))) % 10**8, n), [a], "crew")
                        sent.append({"kind": a["kind"], "ok": r.get("ok")})
                        if a["kind"] == "publish_service_listing":
                            st.put("crew:listings_pending", (st.get("crew:listings_pending") or 0) + 1)
                        if cost > 0:
                            treasury.record("crew", cost, idea.get("title", ""))
                            cycle_spent += cost
                    else:
                        sent.append({"kind": a["kind"], "dry_run": True})
                else:
                    blocked.append({"kind": a["kind"], "why": why if not ok else "supervisor"})
                    with open(RUNS / "proposals.jsonl", "a") as pf:
                        pf.write(json.dumps({"ts": time.time(), "from": "crew", "idea": idea.get("title"),
                                             "action": a, "est_cost": cost, "why_blocked": why}) + "\n")
            row = {"cycle": cyc, "kind": "work", "idea": idea.get("title"), "worker": m, "result": out.get("result"),
                   "sent": sent, "blocked": blocked}
            _log(row)
            print("[crew] %s -> %s | sent %s blocked %s ($%.4f %s)" % (idea.get("title"), str(out.get("result"))[:160],
                  sent, blocked, m["usd"], m["model"]), flush=True)
    print("[crew] cycle done in %.0f s" % (time.time() - t0), flush=True)


if __name__ == "__main__":
    st = State()
    api, sup = Sim(st), Supervisor(st)
    live = "--live" in sys.argv
    last = None
    while True:
        try:
            tick = api.whoami()["tick"]
            if last is None or tick - last >= CREW_EVERY:
                treasury.check(api.whoami())
                run_cycle(api, st, sup, live)
                last = tick
        except Exception as e:  # noqa: BLE001
            print("[crew] error %s" % str(e)[:300], flush=True)
        if "--loop" not in sys.argv:
            break
        time.sleep(30)
