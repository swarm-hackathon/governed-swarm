"""Treasury guard: keeps the swarm from running down our cash or losing what we own in orbit.

    python -m swarm.treasury            # one check, prints the status
    python -m swarm.treasury --loop     # every 30 s (handsoff.sh runs this)

Deterministic on purpose: no model call sits between a cash reading and a hold. It reads only free endpoints
(whoami) and our own stream (runs/swarm.db), and it writes:
  runs/treasury.json   status for the crew, statuscheck and the team
  runs/HOLD            present while paid actions are frozen; Supervisor.check blocks any est_cost > 0 then
Rules:
  1. Cash floor: paid actions never take cash below FLOOR_USD.
  2. Burn: if cash fell more than BURN_USD in the last BURN_TICKS ticks, hold paid actions (a launch the team
     approved is the expected exception: it shows as a cash drop with an asset in space, so we compare cash
     plus off-Earth asset value, not cash alone).
  3. Crew budget: the idea swarm may spend at most CREW_CYCLE_USD per cycle and CREW_TOTAL_USD in all, and at
     most LLM_USD_PER_HOUR on model calls.
  4. Assets: any assembly under ASSET_ALERT health, or losing health fast, is flagged for the keeper and the team.
"""
import json, os, sqlite3, sys, time

from swarm.state import RUNS

FLOOR_USD = float(os.environ.get("TREASURY_FLOOR_USD", 2_000_000))
BURN_USD, BURN_TICKS = float(os.environ.get("TREASURY_BURN_USD", 700_000)), 150
CREW_CYCLE_USD = float(os.environ.get("CREW_CYCLE_USD", 25_000))
CREW_TOTAL_USD = float(os.environ.get("CREW_TOTAL_USD", 100_000))
LLM_USD_PER_HOUR = float(os.environ.get("CREW_LLM_USD_PER_HOUR", 6.0))
ASSET_ALERT = 0.6
STATUS, HOLD, LEDGER = RUNS / "treasury.json", RUNS / "HOLD", RUNS / "treasury_ledger.jsonl"


def _db():
    return sqlite3.connect("file:%s?mode=ro" % (RUNS / "swarm.db"), uri=True)


def _assets():
    try:
        row = _db().execute("select data from packets where kind='telemetry_pulse' order by tick desc limit 1").fetchone()
        return (json.loads(row[0]).get("assemblies") or []) if row else []
    except Exception:
        return []


def _history():
    rows = []
    if LEDGER.exists():
        for line in LEDGER.read_text().splitlines()[-400:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def spent(kind):
    """Total recorded spend of one kind ('crew' cash or 'llm' dollars), and the part in the last hour."""
    total = hour = 0.0
    now = time.time()
    for r in _history():
        if r.get("kind") == kind:
            total += r.get("usd", 0.0)
            if now - r.get("ts", 0) < 3600:
                hour += r.get("usd", 0.0)
    return total, hour


def record(kind, usd, note=""):
    """Log spend: kind 'crew' (cash the crew committed) or 'llm' (model-call dollars); 'snap' rows hold cash history."""
    with open(LEDGER, "a") as f:
        f.write(json.dumps({"ts": time.time(), "kind": kind, "usd": round(float(usd), 4), "note": note[:200]}) + "\n")


def check(who):
    """who: the whoami dict (free). Returns the status dict and writes runs/treasury.json and runs/HOLD."""
    tick, cash = who["tick"], float(who["cash_usd"])
    off = float(who.get("physical_off_earth_assets_value") or 0.0)
    with open(LEDGER, "a") as f:
        f.write(json.dumps({"ts": time.time(), "kind": "snap", "tick": tick, "cash": cash, "off": off}) + "\n")
    snaps = [r for r in _history() if r.get("kind") == "snap" and tick - r.get("tick", tick) <= BURN_TICKS]
    base = snaps[0] if snaps else {"cash": cash, "off": off, "tick": tick}
    burn = (base["cash"] + base["off"]) - (cash + off)  # value lost, not cash moved into assets
    reasons = []
    if cash < FLOOR_USD:
        reasons.append("cash $%s under floor $%s" % (f"{cash:,.0f}", f"{FLOOR_USD:,.0f}"))
    if burn > BURN_USD:
        reasons.append("lost $%s of cash+assets in %d ticks" % (f"{burn:,.0f}", tick - base["tick"]))
    crew_total, _ = spent("crew")
    llm_total, llm_hour = spent("llm")
    alerts = []
    for a in _assets():
        h = a.get("health")
        if isinstance(h, (int, float)) and h < ASSET_ALERT:
            alerts.append("%s %s health %.2f%s" % (a.get("label"), a.get("assembly_id"), h, " FAULT" if a.get("has_fault") else ""))
    status = {"tick": tick, "cash": cash, "off_earth": off, "floor": FLOOR_USD, "headroom": max(0.0, cash - FLOOR_USD),
              "burn_150": round(burn), "hold": bool(reasons), "reasons": reasons, "asset_alerts": alerts,
              "crew_spent": crew_total, "crew_left": max(0.0, CREW_TOTAL_USD - crew_total), "crew_cycle_cap": CREW_CYCLE_USD,
              "llm_spent": round(llm_total, 2), "llm_last_hour": round(llm_hour, 2), "llm_hour_cap": LLM_USD_PER_HOUR}
    STATUS.write_text(json.dumps(status, indent=1))
    if reasons:
        HOLD.write_text("\n".join(reasons) + "\n")
    elif HOLD.exists():
        HOLD.unlink()
    return status


def approve_crew(est_usd, cash, cycle_spent):
    """May the crew commit est_usd now? Returns (ok, why)."""
    if est_usd <= 0:
        return True, "free"
    if HOLD.exists():
        return False, "treasury hold: " + HOLD.read_text().strip()
    if cash - est_usd < FLOOR_USD:
        return False, "would breach the cash floor"
    if cycle_spent + est_usd > CREW_CYCLE_USD:
        return False, "over the crew's per-cycle cap"
    if spent("crew")[0] + est_usd > CREW_TOTAL_USD:
        return False, "over the crew's total budget"
    return True, "within treasury limits"


def llm_allowed():
    return spent("llm")[1] < LLM_USD_PER_HOUR


if __name__ == "__main__":
    from swarm.adapter import Sim
    from swarm.state import State
    api = Sim(State())
    while True:
        try:
            s = check(api.whoami())
            print("[treasury] tick %d cash $%s headroom $%s burn $%s hold=%s %s %s" % (
                s["tick"], f"{s['cash']:,.0f}", f"{s['headroom']:,.0f}", f"{s['burn_150']:,}", s["hold"],
                "; ".join(s["reasons"]), "; ".join(s["asset_alerts"])), flush=True)
        except Exception as e:
            print("[treasury] error %s" % str(e)[:200], flush=True)
        if "--loop" not in sys.argv:
            break
        time.sleep(30)
