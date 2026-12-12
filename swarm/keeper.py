"""Fleet keeper: keeps what we already have off Earth alive and out of the debris count. No LLM.

Every pass reads the newest telemetry pulse from the stream ($0) and, per off-Earth assembly:
  1. wreck (health <= 5%): scrap it. A wreck counts 0.05x in NEV and, left alone, shatters into debris
     that hits our other craft (beam-station-1 at tick 4557, lifter-3 at tick 4479).
  2. spent rocket worn below 50%: scrap it before it becomes the next uncontrolled wreck. Its metal and
     parts stay at the node, where the onboard auto_repair of our stations can use them for $0.
  2b. dying fast (below 20% and on course to reach zero within ~24 ticks): scrap it for its metal and
     parts. powersat-1 went 18% -> 7% -> gone in 32 ticks (tick 6348-6380) and left nothing to salvage.
  3. not on the current onboard program: bind it (and switch stations on once).
  4. station below 90% health: ask for a repair at most once per REPAIR_EVERY ticks
     (free off Earth when structural parts are at the node; the receipt says if they are not).
Every action goes through the supervisor ("keeper" scope, $0 budget) and leaves a receipt.

Run:  python -m swarm.keeper            one dry-run pass (prints what it would do)
      python -m swarm.keeper --live     send; takes the single-writer lock
      python -m swarm.keeper --loop     repeat every PASS_SECONDS (faster while health is falling)
"""
import sys, time
from swarm import receipts
from swarm.agents import site
from swarm.dispatcher import submit_once

WRECK_HEALTH = 0.05
SPENT_STAGE_HEALTH = 0.50
DOOMED_HEALTH = 0.20       # below this, a fast-falling asset is scrapped for salvage before it vanishes
DOOMED_TICKS = 24          # ...when its own wear rate puts zero health this close (about 3 fast passes)
REPAIR_BELOW = 0.90
REPAIR_EVERY = 30          # ticks between repair requests for one assembly
PASS_SECONDS = 75          # about 30 ticks
FAST_PASS_SECONDS = 20     # about 8 ticks, while the fleet is wearing fast (debris storm)
FAST_WEAR_PER_TICK = 0.002
STAGE_PREFIXES = ("lifter", "starter", "asm_starter")


def is_stage(a):
    label = (a.get("label") or "").lower()
    return label.startswith(STAGE_PREFIXES) or str(a.get("assembly_id", "")).startswith("asm_starter")


def known_health(a):
    """Numeric health if the pulse carries one, else None (never 0: a missing field is not a wreck)."""
    h = a.get("health")
    return float(h) if isinstance(h, (int, float)) and not isinstance(h, bool) else None


def ticks_left(aid, health, tick, memo):
    """Ticks until zero health at this assembly's own wear rate since the last pass; None if not falling."""
    last = memo.get("health_snapshot") or {}
    before, t0 = (last.get("health") or {}).get(aid), last.get("tick")
    if before is None or t0 is None or tick <= t0 or before <= health:
        return None
    return health / ((before - health) / (tick - t0))


def plan(assemblies, tick, program, memo):
    """Pure decision step. Returns [(action, reason, scrap_reason)]; memo is the keeper's saved memory."""
    out = []
    for a in assemblies or []:
        aid, node = a.get("assembly_id"), a.get("node_id") or ""
        if not aid or node.startswith("earth") or a.get("in_transit"):
            continue
        health = known_health(a)
        if health is None:
            # Out of high-gain contact the pulse has no health (low_rate_beacon sends health_bucket,
            # occluded_blackout sends nothing; protocol 5.3). Unknown is never a wreck: do nothing.
            continue
        name = a.get("label") or aid
        why = None
        if health <= WRECK_HEALTH:
            why = "%s is a wreck (health %.0f%%): scrap it into metal before it shatters into debris" % (name, health * 100)
        elif is_stage(a) and health < SPENT_STAGE_HEALTH:
            why = "spent rocket %s is down to %.0f%% health: scrap it while it still yields parts" % (name, health * 100)
        elif health < DOOMED_HEALTH:
            left = ticks_left(aid, health, tick, memo)
            if left is not None and left <= DOOMED_TICKS:
                why = "%s is at %.0f%% and about %d ticks from zero: scrap it for salvage before it is lost" % (
                    name, health * 100, left)
        if why:
            # Scrapping is irreversible: it needs a numeric low reading on two consecutive pulses.
            first = memo.get("low:" + aid)
            if first is not None and first < tick:
                out.append(({"kind": "scrap_assembly", "assembly_id": aid}, why + " (low on 2 pulses)", why))
            else:
                memo["low:" + aid] = tick
            continue
        memo.pop("low:" + aid, None)
        if memo.get("bound:" + aid) != program:
            out.append(({"kind": "bind_site_autonomy", "assembly_id": aid, "program_id": program},
                        "%s is not on the current onboard program %s" % (name, program), None))
            if not is_stage(a):
                out.append(({"kind": "set_policy", "assembly_id": aid, "enabled": True, "duty_cycle": 1.0},
                            "switch %s on under the onboard program" % name, None))
        if not is_stage(a) and health < REPAIR_BELOW and tick - memo.get("repair:" + aid, -10**9) >= REPAIR_EVERY:
            out.append(({"kind": "repair_assembly", "assembly_id": aid},
                        "%s is at %.0f%% health: repair with parts at %s" % (name, health * 100, node), None))
    return out


def wear_per_tick(assemblies, tick, memo):
    """Median health lost per tick since the last pass; drives the faster cadence in a debris storm."""
    last = memo.get("health_snapshot")
    now = {a["assembly_id"]: known_health(a) for a in assemblies or []
           if a.get("assembly_id") and not (a.get("node_id") or "").startswith("earth") and known_health(a) is not None}
    memo["health_snapshot"] = {"tick": tick, "health": now}
    if not last or tick <= last["tick"]:
        return 0.0
    drops = sorted((last["health"][k] - h) / (tick - last["tick"]) for k, h in now.items() if k in last["health"])
    return max(0.0, drops[len(drops) // 2]) if drops else 0.0


def one_pass(api, state, sup, live):
    pulse = api.latest_pulse() or {}
    tick = int(pulse.get("tick") or api.whoami()["tick"])
    state.pulse.update(cash=pulse.get("cash", state.pulse.get("cash")), tick=tick)
    memo = state.get("keeper:memo", {})
    program, src = site.program()
    todo = plan(pulse.get("assemblies"), tick, program, memo)
    wear = wear_per_tick(pulse.get("assemblies"), tick, memo)
    if any(a["kind"] == "bind_site_autonomy" for a, _, _ in todo) and memo.get("uploaded") != program:
        todo.insert(0, ({"kind": "upload_site_autonomy", "name": program, "source": src},
                        "upload %s before binding it" % program, None))
    for i, (action, why, scrap_reason) in enumerate(todo):
        agent = "site" if action["kind"] == "upload_site_autonomy" else "keeper"
        if not sup.check(agent, action, 0.0, scrap_reason=scrap_reason):
            continue
        print("[keeper] tick %d %s: %s" % (tick, "send" if live else "dry-run", why), flush=True)
        if not live:
            continue
        # One action per call: the sim does not promise order inside a batch, and binding needs the upload first.
        res = submit_once(api, sup, "keeper-%d-%d-%s" % (tick, i, action["kind"]), [action], agent)
        receipts.write("keeper", {k: v for k, v in action.items() if k != "source"}, why, True, {"queued": res})
        if action["kind"] == "upload_site_autonomy":
            memo["uploaded"] = program
            time.sleep(6)  # let the upload land before the bind arrives
        elif action["kind"] == "bind_site_autonomy":
            memo["bound:" + action["assembly_id"]] = program
        elif action["kind"] == "repair_assembly":
            memo["repair:" + action["assembly_id"]] = tick
    if not todo:
        print("[keeper] tick %d: fleet fine (%d assemblies, wear %.4f/tick)" % (
            tick, len(pulse.get("assemblies") or []), wear), flush=True)
    if live:
        state.put("keeper:memo", memo)
    return wear


def main(argv):
    from swarm.adapter import Sim
    from swarm.state import State
    from swarm.supervisor import Supervisor
    live, loop = "--live" in argv, "--loop" in argv
    if live:
        from swarm import writer_lock
        writer_lock.acquire("swarm.keeper")
    state = State()
    api, sup = Sim(state), Supervisor(state)
    while True:
        try:
            wear = one_pass(api, state, sup, live)
        except Exception as e:  # keep keeping; the receipt says what broke
            receipts.write("keeper", {"kind": "pass"}, "error: %s: %s" % (type(e).__name__, str(e)[:200]), False)
            print("[keeper] error: %s" % e, flush=True)
            wear = 0.0
        if not loop:
            return
        time.sleep(FAST_PASS_SECONDS if wear >= FAST_WEAR_PER_TICK else PASS_SECONDS)


if __name__ == "__main__":
    main(sys.argv[1:])
