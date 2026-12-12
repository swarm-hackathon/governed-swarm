"""Phase goals. Runs between phases only, never in a flight loop.
Rule-based for now: a failed phase stops the mission and is reported. A Claude re-planner plugs in at on_failure()."""
import asyncio
from swarm import receipts, replan
from swarm.agents import flight, industry, navigation


class Planner:
    def __init__(self, sim_api, state, supervisor, live):
        self.api, self.state, self.sup, self.live = sim_api, state, supervisor, live

    def phases(self):
        who = self.api.whoami()
        port = who["home_spaceport"]
        lim = (port["min_azimuth_deg"], port["max_azimuth_deg"])
        az = navigation.launch_azimuth(port["lat_deg"], flight.DEST, *lim)
        spot = self.api.catalog()["spot_prices_earth"]
        self.state.pulse.setdefault("cash", who["cash_usd"])
        return lim, [("buy_fuel", "industry", industry.buy_fuel(spot, port["propellant_cost_mult"])),
                     ("refuel", "industry", industry.refuel()),
                     ("flight_software", "flight", flight.upload()),
                     ("launch", "flight", flight.launch(az))]

    async def run(self):
        lim, phases = self.phases()
        match = self.api.event()["world_name"]
        for _ in range(20):  # wait for one telemetry_pulse (one tick ~2.5 s)
            if "assemblies" in self.state.pulse:
                break
            await asyncio.sleep(0.5)
        have = {a["assembly_id"] for a in self.state.pulse.get("assemblies", [])}
        if flight.ASM not in have:
            # Don't buy fuel for a rocket we don't own.
            return self.on_failure("preflight", "%s not in live assemblies %s" % (flight.ASM, sorted(have)))
        for name, agent, proposals in phases:
            done_key = "done:%s:%s" % (match, name)
            if self.state.get(done_key):
                continue
            if name == "launch" and self.live and not self.state.get("qualified:" + flight.program()[0]):
                receipts.write(agent, {"kind": "launch_transit"}, "unqualified_flight_software", False)
                print("launch blocked: run `python -m swarm.main qualify` first")
                return
            for action, cost in proposals:
                if not self.sup.check(agent, action, cost, lim):
                    return self.on_failure(name, "supervisor blocked " + action["kind"])
            actions = [a for a, _ in proposals]
            if not self.live:
                print("[dry-run] %s: %s" % (name, [a["kind"] for a in actions]))
                continue
            # Remembered across restarts: a re-run resends the same key (deduplicated) and finds its receipts.
            attempt = self.state.get("attempt:" + done_key, 0)
            last = self.state.get("sent:%s:%d" % (done_key, attempt))
            if last is None:
                last = max([s for s, _ in self.state.packets("action_receipt")], default=0)
                self.state.put("sent:%s:%d" % (done_key, attempt), last)
            key = "%s-%s-%s-%d" % (match.split()[0], name, flight.program()[0], attempt)
            print("[%s] %s" % (name, self.api.submit(actions, key)), flush=True)
            while True:  # HTTP 200 only means queued; wait for the sim's own receipts
                got = self.state.packets("action_receipt", last)
                if len(got) >= len(actions) or any(not d["ok"] for _, d in got):
                    break
                await asyncio.sleep(1)
            for _, d in got:
                receipts.write("sim", {"phase": name, "summary": d["summary"]}, "action_receipt", d["ok"])
            if not all(d["ok"] for _, d in got):
                self.state.put("attempt:" + done_key, attempt + 1)
                return self.on_failure(name, "; ".join(d["summary"] for _, d in got if not d["ok"]))
            self.state.put(done_key, True)

    def on_failure(self, phase, why):
        receipts.write("planner", {"phase": phase}, why, False)
        advice = replan.advise(phase, why, self.state.pulse)
        # Advisory only: the decision is logged; a retry happens on the next run with a new attempt key.
        receipts.write("replanner", {"phase": phase, "decision": advice["decision"],
                                     "wait_ticks": advice["wait_ticks"]},
                       advice["reason"], advice["decision"] != "stop",
                       {"model": advice["model"], "tick": self.state.pulse.get("tick")})
        print("STOPPED at %s: %s\n  re-planner (%s): %s, %s" % (
            phase, why, advice["model"], advice["decision"], advice["reason"]))
        return advice
