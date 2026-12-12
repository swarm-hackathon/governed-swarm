# Handoff: Governed Swarm at the Space Race hackathon

Status as of 11:35 on Sat Dec 12. Submissions close at 3:00 PM, when judges walk the floor.

## Situation in one paragraph

We play **Space Race**, a shared, live physics sim of a space company. The sim ranks teams by **Net Economic Value (NEV) when the match ends**, not by distance. At 11:33 no team had gained value: the leader was still at the $4.16M starting value. We were at $3.87M after an early launch that expended our only rocket. To win, we need equipment working in space that keeps earning. Working equipment counts at 1.10× its cost, and Earth buys beamed power and orbital compute.

## Links

- Event page: https://luma.com/FrontierSwarms
- Match site and docs: https://mntnview-hack.durableintel.com/
- Sim API and docs: https://space-race.durableintel.com (`/SKILL.md`, `/docs/protocol`, `/docs/actions`, `/docs/physics`, `/docs/flight-vm`, `/v1/openapi.json`)
- Azure starter repo (optional): https://github.com/rjygraham/Systems-of-Intelligence
- Our repo: https://github.com/swarm-hackathon/governed-swarm

## Setup (5 minutes)

```
git clone https://github.com/swarm-hackathon/governed-swarm && cd governed-swarm
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Create `.env` in the repo root. Sriram sends the values privately, and the file must never be committed:

```
SPACERACE_URL=https://space-race.durableintel.com
SPACERACE_API_TOKEN=sr-...
ANTHROPIC_API_KEY=sk-ant-...
```

## Commands

| Command | Cost | What it does |
| --- | --- | --- |
| `.venv/bin/python -m swarm.main status` | $0 | Company, match, cash, NEV |
| `.venv/bin/python -m swarm.main sim` | $0 | Local ascent simulator and parameter sweep |
| `.venv/bin/python -m swarm.main run` | $0 | Dry run: shows planned actions, submits nothing |
| `.venv/bin/python -m swarm.main ingest` | $0 | Saves the live stream to `runs/swarm.db` |
| `.venv/bin/python -m swarm.main qualify` | $2,000 game money | Official flight test stand |
| `.venv/bin/python -m swarm.main run --live` | Real actions | Buys fuel, loads, uploads flight code, launches |

**Only one person runs `--live` or the ingest at a time.** Two people driving one company wastes money and corrupts the stream cursor.

## Code map

| File | Role |
| --- | --- |
| `swarm/adapter.py` | The only code that talks to the sim: REST calls plus the WebSocket stream; every packet is saved |
| `swarm/state.py` | SQLite store (`runs/swarm.db`): packets, cursor, key-value flags |
| `swarm/supervisor.py` | Allow or block each action: scope per agent, budget per agent, $1M cash reserve, azimuth corridor, no weather override |
| `swarm/receipts.py` | One JSON line per decision in `runs/receipts.jsonl`, which is the demo |
| `swarm/planner.py` | Phases: buy fuel, refuel, upload flight code, launch. Stops on the first failure. `on_failure()` is where Claude re-planning goes |
| `swarm/agents/flight.py`, `navigation.py`, `industry.py` | Build the actions for each agent. Navigation computes the launch azimuth |
| `swarm/onboard/ascent.py` | Flight code that runs on the rocket (`def step(telem, mem)`) |
| `swarm/sim.py` | Local copy of the sim's 0.5 s ascent physics, for free tuning |

Rule: no LLM between a sensor read and a thrust command. Claude plans between phases only.

## What is proven

- Our ascent code reached orbit on the official test stand: 171 x 247 km with 27.5 t of fuel left. Our local sim predicted 174 x 254 km.
- The stream connects and saves packets.
- Fable 5.2 works with the team API key: one test call cost $0.002.
- The supervisor blocks actions that are out of scope, outside the azimuth corridor, over budget, or use the weather override.

## What is not done

- No live action has been confirmed through our own pipeline yet.
- Fable is not wired into the planner.
- No booster recovery, nothing that earns money in orbit, and no software for anything off Earth (`step_site`).
- No Azure deployment, and no replay view.

## Current company

- Name "Durable Dudes", company `co-36982`, home spaceport `earth_pacific_sea_beta` (lat 0.2°, azimuth 0 to 180°, propellant cost ×1.21, manufacturing ×1.24).
- Cash $3.86M, NEV $3.87M, no debt.
- **No rocket.** The starter rocket was launched at tick 484 with `ascent-v1` and is no longer among our assets. 2.5 t of metals and 1.2 t of parts remain in `leo_equatorial`. A new rocket must be built (the starter costs about $199k before the ×1.24 spaceport multiplier).

## Sim rules that bite

- **The server keeps only 16 ticks of stream.** Anything not saved locally is lost.
- **Full state reads are metered.** Don't poll `/v1/company/state` or `/v1/company/telemetry`; over quota they cost $150 to $25,000 each. Use the stream.
- **HTTP 200 on an action only means queued.** The result arrives as `action_receipt` on the stream.
- **Always send an `idempotency_key`** so retries can't double-buy or double-launch.
- **No autopilot.** Orbit counts only when periapsis ≥ 145 km, eccentricity < 0.22, apoapsis < 4× target, and our code cuts the engine (`throttle: 0`).
- **Earth launches need `launch_azimuth_deg`** inside the spaceport corridor. Transfers between orbits need our own `tof_hours`; the server will not solve them.
- **Test stand:** $2,000 per flight run, $750 per autonomy run, at most 2 at once and 16 per 10 ticks. Never retry a test-stand call automatically.
- **Onboard Python subset:** no `is`, `try`, `lambda`, `class`, `with` or `from ... import`; use `== None`. Max 24,576 bytes.
- **Every off-Earth asset needs bound site software** (`step_site`), or it doesn't run.
- **Clock:** 1 tick = 8.64 simulated hours, about 2.5 s of real time.

## How judging works (from the event pages)

- At 3:00 judges look at cloud logs, local test runs, flight code and Durable traces.
- Six finalists are picked around 3:30 and demo on stage at 4:30. Awards are at 5:15.
- No written rubric is published. Partner credits: Anthropic $500, Durable Intelligence $500, Azure $200.

## Who does what

| Person | Job | Done by 12:30 |
| --- | --- | --- |
| Sriram | Runs the only live process, connects Fable to the planner, owns receipts | Stream saving, one Fable re-plan logged |
| Guha | Flight: new rocket with a recoverable booster plus landing code, tested in the local sim | Local sim reaches orbit and lands the booster |
| Person 3 | Economics: compute cluster in LEO vs power transmitter in GEO, with catalog prices; picks the blueprint | One blueprint with cost and payback in ticks |
| Person 4 | `step_site` software for the asset in orbit; passes the $750 autonomy test | Code passes one test-stand run |
| Person 5 | Demo: replay view from `runs/receipts.jsonl`, 60-second pitch, Azure deployment for cloud logs | Draft pitch, logs viewable from the cloud |

## Checkpoints

1. **12:30:** asset chosen, flight passes the local sim.
2. **1:30:** asset launched, running in orbit and earning revenue.
3. **2:30:** code freeze, one clean run recorded.
4. **3:00:** judges. Show NEV going up, plus one receipt where the supervisor blocked something.

Cuts if behind: drop booster recovery at 12:45, drop Azure at 2:00, never drop the receipts.

## Open questions

- Who launched the starter rocket at tick 484, and from which machine?
- GitHub usernames for persons 3 to 5, so they get push access (`sekura-ai` is read-only today).
- Does the stage demo use NEV or "furthest" as the headline? The homepage says furthest; the API scores NEV.
