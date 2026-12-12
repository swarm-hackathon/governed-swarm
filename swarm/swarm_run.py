"""End-to-end swarm run against the local twin. No live sim call, no game money.

    python -m swarm.swarm_run            # one real model call for the manager's go/hold, then the mission
    python -m swarm.swarm_run --no-llm   # skip the model; the hand-written plan runs as written

Manager asks the model go | hold (LLM_BACKEND, default anthropic). The deputy spawns one task agent per
sub-problem; each proposes actions; the dispatcher gates, sends once and closes tasks on the twin's
receipts; checkpoints advance PLANNED > FUELED > LAUNCHED > DEPLOYED. A killed run resumes from its checkpoint."""
import json, sys

from swarm import strategist, twin
from swarm.agents import flight, industry, site
from swarm.dispatcher import Dispatcher
from swarm.localgov import Governance
from swarm.tasks import Swarm

MISSION = "twin-m1"
AZIMUTH, PAYLOAD_T, CASH = 61.5, 11.6, 3_600_000.0
# sub-problem, agent role, checkpoint reached when its receipt is ok
PLAN = [("site_software", "site", None), ("fuel", "industry", "FUELED"), ("flight_software", "flight", None),
        ("launch", "flight", "LAUNCHED"), ("deploy", "site", "DEPLOYED")]


class TwinSim:
    """Stands in for the sim: deduplicates by idempotency key and answers launches with the RK4 twin."""

    def __init__(self):
        self.seen, self.sent = {}, []

    def submit(self, actions, key):
        if key in self.seen:
            return {"ok": True, "queued": 0, "deduplicated": True}
        self.sent.append((key, [a["kind"] for a in actions]))
        receipts = []
        for a in actions:
            if a["kind"] == "launch_transit":
                res = twin.simulate(flight.program()[1], a["launch_azimuth_deg"], PAYLOAD_T,
                                    port=dict(twin.NARO, lat_deg=0.2, elevation_m=22.0, min_az=0.0, max_az=180.0))
                ok = res["outcome"] == "success"
                receipts.append({"ok": ok, "summary": "twin ascent %s: %.0f x %.0f km" % (
                    res["outcome"], res["peri_km"], res["apo_km"])})
            else:
                receipts.append({"ok": True, "summary": "twin accepted " + a["kind"]})
        self.seen[key] = receipts
        return {"ok": True, "queued": len(actions), "deduplicated": False}

    def receipts(self, key):
        return self.seen.get(key, [])


def proposals(sub):
    if sub == "site_software":
        return site.upload()
    if sub == "fuel":
        spot = {"lox": 140.4, "lch4": 330.0, "lh2": 616.0}
        return industry.buy_fuel(spot, 1.21) + industry.refuel("lifter-twin")
    if sub == "flight_software":
        return flight.upload("lifter-twin")
    if sub == "launch":
        return flight.launch(AZIMUTH, "lifter-twin", [site.KIT_LABEL])
    return site.deploy()


def run(gov=None, sim=None, use_llm=True, stop_after=None, call=None):
    gov, sim = gov or Governance(), sim or TwinSim()
    swarm, dispatcher = Swarm(gov), Dispatcher(sim, gov)
    resumed_at = gov.begin(MISSION)
    decision = {"decision": "build", "rationale": "hand-written plan (model not asked)", "path": None}
    if use_llm:
        kw = {"call": call} if call else {}
        decision = strategist.advise({"kind": "next_mission", "note": "twin rehearsal, no live spend",
                                      "telemetry": {"tick": 0, "cash": CASH},
                                      "econ_table": {"cost_usd": 600000, "payback_ticks": 900, "ticks_left": 5000}}, **kw)
        if decision["path"] is None:  # every backend failed: carry on with the hand-written plan
            decision = dict(decision, decision="build", rationale="model unavailable; hand-written plan: " + decision["rationale"][:120])
    out = {"mission": MISSION, "resumed_at": resumed_at, "manager": {k: decision.get(k) for k in ("decision", "rationale", "path", "model")},
           "steps": []}
    if decision["decision"] != "build":
        return dict(out, result="held by manager")
    manager, deputy = swarm.start("fly %s to %s and deploy" % (site.KIT_LABEL, flight.DEST), 900_000)
    site_ready = False
    for sub, role, checkpoint in PLAN:
        if checkpoint and gov.reached(MISSION, checkpoint):
            out["steps"].append({"step": sub, "result": "skipped: checkpoint %s already reached" % checkpoint})
            continue
        props = proposals(sub)
        actions, cost = [a for a, _ in props], sum(c for _, c in props)
        task = swarm.spawn(deputy, role, sub, max(cost, 1.0))
        swarm.propose(task, [{k: v for k, v in a.items() if k not in ("source", "script")} for a in actions], cost)
        sent = dispatcher.send(MISSION, sub, 1, actions, agent=role, cash=CASH, est_cost=cost, site_ready=site_ready)
        receipts = sim.receipts(sent["key"])
        ok = bool(receipts) and all(r["ok"] for r in receipts)
        if sent["sent"]:
            dispatcher.close(sent["key"], {"ok": ok, "summaries": [r["summary"] for r in receipts]})
        if ok:
            swarm.close(task, {"ok": True, "key": sent["key"]}, by="dispatcher")
            site_ready = site_ready or sub == "site_software"
            if checkpoint:
                gov.checkpoint(MISSION, checkpoint)
        else:
            swarm.retire(task, sent["reason"])
        out["steps"].append({"step": sub, "agent": role, "sent": sent["sent"], "reason": sent["reason"], "ok": ok,
                             "receipts": [r["summary"] for r in receipts]})
        if not ok and not sent["reason"].startswith("duplicate"):
            return dict(out, result="stopped at " + sub, checkpoint=gov.checkpoint_of(MISSION))
        if stop_after == sub:
            return dict(out, result="killed after " + sub, checkpoint=gov.checkpoint_of(MISSION))
    return dict(out, result="mission complete", checkpoint=gov.checkpoint_of(MISSION), actions_sent=len(sim.sent),
                traces=gov.traces_count())


if __name__ == "__main__":
    print(json.dumps(run(use_llm="--no-llm" not in sys.argv), indent=1, default=str))
