"""Ground segment entry point.
  status            company, match and leaderboard ($0)
  sim               local ascent simulation and sweep ($0)
  qualify           official flight test stand ($2,000 game money)
  ingest            persist the live stream ($0)
  run [--live]      stream + mission; without --live nothing is submitted
  think [--loop] [--live]  Fable 5.2 reviews the market every THINK_EVERY ticks; supervisor gates sends
"""
import asyncio, json, os, sys, time
from swarm import sim
from swarm.adapter import Sim
from swarm.agents import flight, navigation, site
from swarm.planner import Planner
from swarm.state import RUNS, State
from swarm.supervisor import TEST_FEE, Supervisor


def status(api):
    ev, who = api.event(), api.whoami()
    print(json.dumps({k: ev[k] for k in ("tick", "paused", "tick_ms", "scoring", "enrolled_teams")}, indent=1))
    print(json.dumps({k: who[k] for k in ("name", "tick", "cash_usd", "net_economic_value", "home_spaceport_id")}, indent=1))


def qualify(api, state):
    who = api.whoami()
    port = who["home_spaceport"]
    state.pulse["cash"] = who["cash_usd"]
    name, src = flight.program()
    az = navigation.launch_azimuth(port["lat_deg"], flight.DEST, port["min_azimuth_deg"], port["max_azimuth_deg"])
    if not Supervisor(state).check("flight", {"kind": "test_flight", "program": name}, TEST_FEE):
        sys.exit("blocked by supervisor")
    cat = api.catalog()
    mods = cat["modules"] if isinstance(cat["modules"], list) else list(cat["modules"].values())
    _, payload_t = site.blueprint_cost(mods, port["manufacturing_cost_mult"])  # qualify with the kit aboard
    payload_t = float(os.environ.get("QUALIFY_PAYLOAD_T") or payload_t)
    flight.check_payload(payload_t)  # the stand passes loads the real launch refuses; never pay for that
    print("qualifying %s at azimuth %.1f with %.2f t payload" % (name, az, payload_t), flush=True)
    res = api.test_flight(blueprint_id="bp_starter_lifter_mk1", phase="ascent", launch_azimuth_deg=az,
                          script=src, spaceport_id=port["id"], payload_mass_t=round(payload_t, 3))
    (RUNS / ("qualify_%s_%d.json" % (name, time.time()))).write_text(json.dumps(res, indent=1))
    flat = {k: v for k, v in res.items() if not isinstance(v, (list, dict))}
    nested = {k: {a: b for a, b in v.items() if not isinstance(b, (list, dict))}
              for k, v in res.items() if isinstance(v, dict)}
    print(json.dumps({**flat, **nested}, indent=1))
    outcome = res.get("outcome") or res.get("result", {}).get("outcome")
    state.put("qualified:" + name, outcome in ("success", "orbit_achieved"))


async def run(api, state, live):
    if live:
        from swarm import writer_lock
        writer_lock.acquire("swarm.main run --live")
    stream = asyncio.create_task(api.ingest())
    await asyncio.sleep(3)
    await Planner(api, state, Supervisor(state), live).run()
    if live:
        await stream  # keep persisting after the last phase
    stream.cancel()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "sim":
        print(sim.simulate(sim.DEFAULTS)); print(sim.sweep()); return
    state = State()
    api = Sim(state)
    if cmd == "status":
        status(api)
    elif cmd == "qualify":
        qualify(api, state)
    elif cmd == "ingest":
        asyncio.run(api.ingest())
    elif cmd == "think":
        from swarm import think
        think.main(api, state, sys.argv[2:])
    elif cmd == "run":
        asyncio.run(run(api, state, "--live" in sys.argv))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
