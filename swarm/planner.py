"""Phase goals. Runs between phases only, never in a flight loop.
Rule-based for now: a failed phase stops the mission and is reported. A Claude re-planner plugs in at on_failure().

Mission 2: build a power satellite kit and a replacement rocket, launch the kit, deploy it and
bind site autonomy. Each phase's proposals are built when the phase starts, because later phases
need ids the sim returned for earlier ones (the rocket, the deployed satellite)."""
import asyncio, os
from swarm import receipts, strategist, launchgate
from swarm.dispatcher import Dispatcher
from swarm.localgov import PHASE_CHECKPOINTS
from swarm.agents import flight, industry, navigation, site

MISSION = os.environ.get("SWARM_MISSION", "m2")  # a new name gives a new mission fresh step keys
WEATHER_RETRIES = 10      # a weather scrub costs nothing: wait for the pad to clear and try again
WEATHER_WAIT_S = 25


class Planner:
    def __init__(self, sim_api, state, supervisor, live):
        self.api, self.state, self.sup, self.live = sim_api, state, supervisor, live

    def phases(self):
        who = self.api.whoami()
        port = who["home_spaceport"]
        lim = (port["min_azimuth_deg"], port["max_azimuth_deg"])
        az = navigation.launch_azimuth(port["lat_deg"], flight.DEST, *lim)
        cat = self.api.catalog()
        launchgate.remember_node_risk(self.state, cat)  # debris per node, read by the supervisor
        spot = cat["spot_prices_earth"]
        mods = cat["modules"] if isinstance(cat["modules"], list) else list(cat["modules"].values())
        kit_cost, _ = site.blueprint_cost(mods, port["manufacturing_cost_mult"])
        rocket_cost = float(self.state.get("rocket_import_cost", 199089.0))
        self.state.pulse.setdefault("cash", who["cash_usd"])
        rocket = lambda: self.state.get(MISSION + ":rocket_id", industry.ROCKET_LABEL)
        sat = lambda: self.state.get(MISSION + ":sat_id", site.KIT_LABEL)
        kits = flight.kits_to_fly(site.KIT_LABEL)
        sats = lambda: [sat()] if len(kits) == 1 else kits  # several kits: address each by its label
        # (name, agent, proposals(), state key that stores the sim's created_id, or None)
        build = [] if site.EXISTING_KIT else [
            # One batch per dependent step: order inside a batch is not guaranteed (hard rule 6).
            ("register_payload", "site", lambda: site.build_kit(port["id"], kit_cost)[:1], None),
            ("build_kit", "site", lambda: site.build_kit(port["id"], kit_cost)[1:], None)]
        return lim, [("site_software", "site", site.upload, None)] + build + [
            ("build_rocket", "industry",
             lambda: industry.build_rocket(port["id"], rocket_cost, port["manufacturing_cost_mult"]), "rocket_id"),
            ("buy_fuel", "industry", lambda: industry.buy_fuel(spot, port["propellant_cost_mult"]), None),
            ("refuel", "industry", lambda: industry.refuel(rocket()), None),
            ("flight_software", "flight", lambda: flight.upload(rocket())[:1], None),
            ("bind_flight", "flight", lambda: flight.upload(rocket())[1:], None),
            # Bind FDIR to the rocket ON THE PAD: lifters 1 and 3 overheated on arrival (ticks 609, 4440)
            # because their site program was bound only after they parked in orbit.
            ("protect_rocket", "site", lambda: site.protect(rocket()), None),
            ("launch", "flight", lambda: flight.launch(az, rocket(), flight.kits_to_fly(site.KIT_LABEL)), None),
            ("arrival", None, rocket, None),
            ("deploy", "site", lambda: site.deploy(flight.kits_to_fly(site.KIT_LABEL)), "sat_id"),
            # With several kits, each station is bound before any is switched on (bind first, then enable).
            ("bind_site", "site", lambda: [p for s in sats() for p in site.bind_and_enable(s)[:1]], None),
            ("enable_site", "site", lambda: [p for s in sats() for p in site.bind_and_enable(s)[1:]], None),
        ]

    def arrived(self, asm):
        """True once the stream shows the rocket parked at the destination node."""
        for a in self.state.pulse.get("assemblies", []):
            if asm in (a.get("assembly_id"), a.get("label")):
                return a.get("node_id") == flight.DEST and not a.get("in_transit")
        return False

    async def run(self):
        lim, phases = self.phases()
        match = self.api.event()["world_name"]
        gov = self.sup.gov
        dispatcher = Dispatcher(self.api, gov)
        if self.live:
            print("[undertaking] %s resumes at %s" % (MISSION, gov.begin(MISSION, {"match": match})), flush=True)
        for name, agent, build, id_key in phases:
            done_key = "done:%s:%s:%s" % (match, MISSION, name)
            if self.state.get(done_key):
                continue
            if agent is None:  # a wait, not an action
                if not self.live:
                    print("[dry-run] %s: wait for %s at %s" % (name, build(), flight.DEST))
                    continue
                print("[%s] waiting for %s at %s" % (name, build(), flight.DEST), flush=True)
                while not self.arrived(build()):
                    await asyncio.sleep(1)
                self.state.put(done_key, True)
                continue
            if name == "launch" and self.live and not self.state.get("qualified:" + flight.program()[0]):
                receipts.write(agent, {"kind": "launch_transit"}, "unqualified_flight_software", False)
                print("launch blocked: run `python -m swarm.main qualify` first")
                return
            proposals = build()
            site_ready = bool(self.state.get("done:%s:%s:site_software" % (match, MISSION))) or not self.live
            vehicle_ready = bool(self.state.get("done:%s:%s:protect_rocket" % (match, MISSION))) or not self.live
            for action, cost in proposals:
                if not self.sup.check(agent, action, cost, lim, site_ready=site_ready, vehicle_ready=vehicle_ready,
                                      count=self.live):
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
            key = "%s-%s-%s-%s-%d" % (match.split()[0], MISSION, name, flight.program()[0], attempt)
            # The dispatcher gates, claims the key once and sends. The key format is unchanged, so the
            # server still deduplicates anything sent before this hook existed.
            out = dispatcher.send(MISSION, name, attempt, actions, agent=agent, key=key, site_ready=site_ready,
                                  cash=self.state.pulse.get("cash"), tick=self.state.pulse.get("tick"))
            step_key = out["key"]
            print("[%s] %s %s" % (name, out["reason"], out["response"] or ""), flush=True)
            if not out["sent"] and not out["reason"].startswith("duplicate"):
                return self.on_failure(name, "gate: " + out["reason"])
            while True:  # HTTP 200 only means queued; wait for the sim's own receipts
                got = self.state.packets("action_receipt", last)
                if len(got) >= len(actions) or any(not d["ok"] for _, d in got):
                    break
                await asyncio.sleep(1)
            for _, d in got:
                receipts.write("sim", {"phase": name, "summary": d["summary"]}, "action_receipt", d["ok"])
            if step_key:
                gov.complete_step(step_key, {"ok": all(d["ok"] for _, d in got),
                                             "summaries": [d.get("summary") for _, d in got]})
            if not all(d["ok"] for _, d in got):
                self.state.put("attempt:" + done_key, attempt + 1)
                why = "; ".join(d["summary"] for _, d in got if not d["ok"])
                scrubs = self.state.get("scrubs:" + done_key, 0)
                if name == "launch" and "WEATHER" in why.upper() and scrubs < WEATHER_RETRIES:
                    self.state.put("scrubs:" + done_key, scrubs + 1)
                    receipts.write("planner", {"phase": name}, "weather scrub %d, retry: %s" % (scrubs + 1, why[:120]), False)
                    print("[launch] weather scrub %d/%d, retrying in %ds" % (scrubs + 1, WEATHER_RETRIES, WEATHER_WAIT_S), flush=True)
                    await asyncio.sleep(WEATHER_WAIT_S)
                    return await self.run()  # completed steps are skipped; launch resends with a new attempt key
                return self.on_failure(name, why)
            created = [d.get("created_id") for _, d in got if d.get("created_id")]
            if id_key and created:
                self.state.put("%s:%s" % (MISSION, id_key), created[-1])
            self.state.put(done_key, True)
            if name in PHASE_CHECKPOINTS:  # undertaking checkpoint reached on this phase's ok receipts
                gov.checkpoint(MISSION, PHASE_CHECKPOINTS[name])

    def on_failure(self, phase, why):
        receipts.write("planner", {"phase": phase}, why, False)
        # Lane 4 strategist (Fable 5.2, Durable first, then Anthropic). It writes its own receipt.
        # Advisory only: a retry happens on the next run with a new attempt key.
        advice = strategist.advise({"kind": "failure", "phase": phase, "failure": why,
                                    "telemetry": self.state.pulse})
        print("STOPPED at %s: %s\n  re-planner (%s): %s, %s" % (
            phase, why, advice.get("model"), advice["decision"], advice["reason"]))
        return advice
