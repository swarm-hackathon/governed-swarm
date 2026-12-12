"""Lane 1 strategic loop: Fable 5.2 looks at the whole market every N ticks and proposes moves; the
supervisor decides what is sent.

    python -m swarm.main think                 # one cycle, dry: proposals are checked and receipted, nothing sent
    python -m swarm.main think --loop          # every THINK_EVERY ticks, dry
    python -m swarm.main think --loop --live   # sends what passes the supervisor AND the auto-send rules

Two speeds, as in the hackathon's hybrid-swarm design: deterministic code flies and fabricates; this loop
runs between ticks, reads only free endpoints and the stored stream, and never touches a flight loop.

Auto-send rules (on top of Supervisor.check: scope, per-agent budget, $1M reserve, safety rules):
  - action kind is in AUTO_KINDS (market orders, small spot trades, policies, blueprint registration);
  - estimated cost of the action is at most AUTO_USD, and the loop's total stays under LOOP_USD.
Anything else that the supervisor allows is written to runs/proposals.jsonl as "needs_team" and printed,
so Lane 1 can put it to the team before running it. Every decision leaves a receipt.
"""
import json
import os
import sqlite3
import sys
import time

from swarm import receipts, strategist
from swarm.state import RUNS
from swarm.supervisor import Supervisor
from swarm.dispatcher import submit_once

THINK_EVERY = int(os.environ.get("THINK_EVERY", "40"))      # ticks between cycles
AUTO_USD = float(os.environ.get("THINK_AUTO_USD", "10000"))  # per action, sent without asking
LOOP_USD = float(os.environ.get("THINK_LOOP_USD", "25000"))  # per process, sent without asking
AUTO_KINDS = {"post_market_order", "cancel_market_order", "spot_trade", "register_blueprint", "set_policy",
              "bind_site_autonomy", "publish_service_listing"}  # accept_p2p_contract and send_comms go to the team
FREE = ("/v1/rfps", "/v1/p2p/listings", "/v1/comms", "/v1/p2p/contracts")
OUR_ID = "co-36982"
SAFE_TERMS = ("software", "license", "licence", "dd_nav", "ascent_", "fdir_")
# Terms that oblige us to deliver something physical or data we may not have: never auto-accept.
# (p2p-43115, a $1 survey_data_transfer at shackleton_crater, was accepted by the looser rule.)
OBLIGATIONS = ("commodity_delivery", "haulage", "power_sla", "survey_data_transfer")

QUESTION = """Periodic review (not a failure, not the end of a mission). Look at everything below and decide:
"build" = there are concrete moves worth making now (put them in proposals), or "hold" = do nothing this cycle.
Score is NEV at match end; debt and hardware that does not earn lower it, cash held does not.
Known facts: Earth builds any blueprint the server does not flag vacuum_only. Our own blueprints show one
solar_power_transmitter is Earth-buildable (PowerSat-1T, beam_station_mk1: vacuum_only false) and two are not
(power_sat_mk1: true); the flag tracks panel area and size, not module type. Earth spot refuses refined_rare,
zero_g_semiconductors and rare_earths (silicon is fine). Our rocket lifts about 13.5 t to leo_freeflyer, not to GEO.
Wear follows debris tonnes at the node (catalog nodes[].orbital_debris_t); the supervisor blocks launches above
DEBRIS_MAX_T and new builds while any station we have is faulted, hot or below 95% health.
repair_assembly uses co-located structural_parts and, confirmed on our server (tick 6315), a fabricator,
shipyard_core or rover at the node: without one it fails. Measured NEV values (our leaderboard row, tick 6500):
a rocket on the pad counts 0.8 x build cost, a stowed kit 0.8 x build cost, an active off-Earth station
import cost x 1.10 x health, loaded propellant counts 0. Measured LEO result: powersat-1 earned about $150/tick
and lived 240 ticks ($36.9k) before a debris wave (5 t to 32 t in 60 ticks, wear 0.75-1%/tick) destroyed it;
the rocket that carried it wore out too. So a LEO launch must earn more than the rocket's pad value
(about $197k) to be worth it: do not propose one. Stowed kits and propellant can be sold to another team
(transfer_cargo with kits, transfer_propellant to a peer); a sale above 0.8 x build cost raises NEV. Insurance (+8% premium, 45% payout, catalog economy) pays only if the
loss chance is above 0.08/0.45, about 18%. No new launch when payback exceeds about 0.6 x the ticks left. Consider: buy orders for scarce inputs at a price that still pays back, selling into
rival bids, RFPs we could win, P2P listings (refining, commodity supply, rideshare), or anything Earth-buildable
that earns. Every proposal must be a complete sim action with every required field, for example
{"kind":"post_market_order","node_id":"leo_freeflyer","commodity":"refined_rare","side":"buy",
 "limit_price":90000,"quantity":1.7,"ttl_ticks":240}. Keep est_cost_usd honest (price x quantity plus fees)."""


def _trim(obj, n=6000):
    s = json.dumps(obj, default=str)
    return s if len(s) <= n else s[:n] + "...(truncated)"


def _stored(db=RUNS / "swarm.db", n=8):
    """Our own assemblies and the latest action receipts, from the persisted stream (free)."""
    out = {"assemblies": [], "recent_sim_receipts": []}
    if not db.exists():
        return out
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    row = con.execute("select data from packets where kind='telemetry_pulse' order by tick desc limit 1").fetchone()
    if row:
        p = json.loads(row[0])
        out["assemblies"] = [{k: a.get(k) for k in ("assembly_id", "label", "node_id", "health", "in_transit")}
                             for a in p.get("assemblies") or []]
    for (d,) in con.execute("select data from packets where kind='action_receipt' order by tick desc limit ?", (n,)):
        r = json.loads(d)
        out["recent_sim_receipts"].append({"ok": r.get("ok"), "summary": str(r.get("summary"))[:200]})
    return out


def context(api):
    econ = strategist.econ_context()  # catalog, market macro, whoami, order book via Lane 3's econtable
    ctx = {"kind": "next_mission", "question": QUESTION, "econ_table": econ,
           "telemetry": {"tick": econ["tick"], "cash": econ["cash_usd"]}, **_stored()}
    for path in FREE:
        try:
            ctx[path.rsplit("/", 1)[-1]] = _trim(api._call("GET", path, retry=True))
        except Exception as e:  # a missing feed must not stop the cycle
            ctx[path.rsplit("/", 1)[-1]] = "unavailable: %s" % e
    return ctx


def implied_cost(action, claimed):
    """Never trust the model's own estimate alone: a missing or low est_cost_usd must not auto-send a paid action.
    Buys cost limit x quantity; spot buys use a conservative $5,000/t until priced; unknown claims count as infinite."""
    try:
        claimed = float(claimed)
    except (TypeError, ValueError):
        claimed = float("inf")
    kind = action.get("kind")
    floor = 0.0
    if kind == "post_market_order" and action.get("side") == "buy":
        floor = float(action.get("limit_price") or 0) * float(action.get("quantity") or 0)
    elif kind == "spot_trade" and float(action.get("delta_tonnes") or 0) > 0:
        floor = 5000.0 * float(action.get("delta_tonnes") or 0)
    elif kind in ("cancel_market_order", "set_policy", "register_blueprint") or (
            kind == "post_market_order" and action.get("side") == "sell"):
        return max(0.0, claimed) if claimed != float("inf") else 0.0  # these commit no cash
    return max(claimed, floor)


def accept_paying_contracts(api, state, sup, live):
    """Hands-off rule: accept a proposed contract only if another company proposed it, it pays us
    (payment escrowed by them, > 0) and its terms are a licence or data, which costs us nothing to deliver.
    Everything else is receipted as needs_team. Runs every loop pass, independent of the model."""
    try:
        rows = api._call("GET", "/v1/p2p/contracts", retry=True).get("contracts") or []
    except Exception as e:
        print("[contracts] unavailable: %s" % e, flush=True)
        return
    try:  # our asking prices: a licence sells for at least 90% of the listed price of the program it names
        asks = [(l.get("description", "").lower(), float(l.get("unit_price") or 0.0)) for l in
                api._call("GET", "/v1/p2p/listings", retry=True).get("listings", []) if l.get("company_id") == OUR_ID]
    except Exception:
        asks = []
    for c in rows:
        cid = c.get("contract_id") or c.get("id")
        if not cid or str(c.get("status", "")).lower() not in ("proposed", "pending", "open") or state.get("seen:" + cid):
            continue
        proposer = c.get("proposer_id") or c.get("proposer") or c.get("from_company_id")
        terms = json.dumps(c.get("terms"), default=str).lower()
        try:
            pay = float(c.get("payment") or 0.0)
        except (TypeError, ValueError):
            pay = 0.0
        kind = str((c.get("terms") or {}).get("kind", "")).lower() if isinstance(c.get("terms"), dict) else ""
        prog = str((c.get("terms") or {}).get("program_id") or (c.get("terms") or {}).get("blueprint_id") or "").lower() \
            if isinstance(c.get("terms"), dict) else ""
        # cheapest listing naming the program sets the floor (a bundle that includes it may cost more)
        floor = min([0.9 * price for desc, price in asks if prog and prog in desc], default=0.0)
        ok = (proposer and proposer != OUR_ID and pay > 0 and pay >= floor and kind not in OBLIGATIONS
              and any(k in terms for k in SAFE_TERMS))
        action = {"kind": "accept_p2p_contract", "contract_id": cid}
        if ok and sup.check("market", action, 0.0):
            state.put("seen:" + cid, True)  # marked first: a contract the sim rejects must not crash-loop the process
            if live:
                try:
                    print("[contracts] accept %s from %s, $%s: %s" % (cid, proposer, pay, submit_once(api, sup, "accept-" + cid, [action], "market")), flush=True)
                except Exception as e:  # expired, already accepted, not ours: log it and carry on
                    receipts.write("think", action, "accept_failed: %s" % str(e)[:160], False, {"proposer": proposer})
                    print("[contracts] accept %s failed: %s" % (cid, str(e)[:160]), flush=True)
        else:
            receipts.write("think", action, "needs_team: contract not auto-acceptable", False,
                           {"proposer": proposer, "payment": pay, "terms": terms[:300]})
            print("[contracts] needs_team %s: %s" % (cid, json.dumps(c, default=str)[:300]), flush=True)
            state.put("seen:" + cid, True)


def cycle(api, state, sup, live, sent_so_far=0.0, advise=strategist.advise):
    """One think cycle. Returns dollars auto-sent this cycle."""
    who = api.whoami()
    state.pulse.update(cash=who["cash_usd"], tick=who["tick"])
    advice = advise(context(api))
    print("[think] tick %s: %s (%s via %s) %s" % (who["tick"], advice["decision"], advice.get("model"),
                                                 advice.get("path"), advice["reason"]), flush=True)
    if advice["decision"] != "build":
        return 0.0
    batch, spent = [], 0.0
    for p in advice["proposals"]:
        action, agent = p.get("action") or {}, p.get("agent")
        cost = implied_cost(action, p.get("est_cost_usd"))
        if not p["ok"]:
            receipts.write("think", action, "bad_proposal: " + "; ".join(p["problems"]), False)
            continue
        if not sup.check(agent, action, cost):  # scope, budget, reserve, safety; writes its own receipt
            continue
        auto = action.get("kind") in AUTO_KINDS and cost <= AUTO_USD and sent_so_far + spent + cost <= LOOP_USD
        if auto and live:
            batch.append(action)
            spent += cost
        else:
            why = "dry_run" if auto else "needs_team"
            rec = {"ts": time.time(), "tick": who["tick"], "agent": agent, "action": action,
                   "est_cost_usd": cost, "why": why, "rationale": advice["reason"]}
            with open(RUNS / "proposals.jsonl", "a") as f:
                f.write(json.dumps(rec) + "\n")
            receipts.write("think", action, why, False, {"tick": who["tick"], "est_cost": cost})
            print("  [%s] %s $%s %s" % (why, agent, format(round(cost), ","), json.dumps(action)), flush=True)
    for i, action in enumerate(batch):  # one action per batch: order inside a batch is not guaranteed
        res = submit_once(api, sup, "think-%d-%d" % (who["tick"], i), [action], "think")
        print("  [sent] %s -> %s" % (json.dumps(action), res), flush=True)
    return spent


def main(api, state, argv):
    live, loop = "--live" in argv, "--loop" in argv
    sup = Supervisor(state)
    sent, last = 0.0, None
    while True:
        tick = api.whoami()["tick"]
        accept_paying_contracts(api, state, sup, live)
        if last is None or tick - last >= THINK_EVERY:
            last = tick
            try:
                sent += cycle(api, state, sup, live, sent)
            except Exception as e:  # keep thinking; the receipt says what broke
                receipts.write("think", {"kind": "cycle"}, "error: %s: %s" % (type(e).__name__, str(e)[:200]), False)
                print("[think] cycle error: %s" % e, flush=True)
        if not loop:
            return
        time.sleep(20)


if __name__ == "__main__":
    from swarm.adapter import Sim
    from swarm.state import State
    st = State()
    main(Sim(st), st, sys.argv[1:])
