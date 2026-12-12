# Team plan: five lanes for the rest of the Space Race match

Written about 12:40 PM PT on Sat Dec 12. Guidance, not law: if a fact below turns out wrong, fix the plan and say so in chat.

## Where we are

- Time now about 12:40 PM PT. Judges walk at 3:00 PM. The match itself runs to about 6 PM PT
  (2.5 s per tick, 10,080 ticks; now near tick 2,400), so NEV keeps counting after judging.
- Company: about $3.85M cash, **no rocket, nothing in orbit, nothing earning.**
- `origin/tikka/mission-planner` (12:36 PT) already has "Mission 2" end to end in `swarm/planner.py`:
  upload site software → build power-sat kit → build rocket → fuel → launch with kit → deploy → bind
  site autonomy → enable. Not merged to `main`, not run live.
- `ground-segment/` has a hardened ingestor, governor, Lambert/azimuth solvers, a flight twin, booster
  landing code and a Claude strategy layer. It is dry-run and has never sent an action.
- Scoring (PHYSICS_SPEC §6): NEV = cash + active off-Earth assets at 1.10× + fleets/kits/recovered
  boosters − debt. Beamed power: $480/MWh base (about $407 at last check, market about 28% full),
  orbit coupling LEO 0.62, MEO/SSO 0.88, GEO 1.00.
- Estimate, not yet verified on the server: one `power_sat_mk1` (2 × 420 kW) earns roughly
  $1.1k–1.8k per tick in LEO and up to about $2.9k in GEO. A sat plus rocket plus fuel costs about
  $600k, so payback is a few hundred ticks (15–25 minutes). **Each sat launched early is worth
  millions by match end. Launch cadence is the game.**

## Goal

1. First power satellite earning in orbit as early as possible (target 1:45 PM PT).
2. Then repeat: a new satellite every cycle while cash stays above the floor.
3. By 3:00 PM show judges: NEV rising, Fable 5.2 making between-phase decisions through the Durable
   API, a governor blocking a bad action, cloud logs on Azure.

## Decisions (so nobody re-litigates them)

- **One live pipeline: `swarm/`.** It has the full mission written and an ascent proven on the official
  stand. `ground-segment/` is a read-only companion (solvers, twin, strategy, status). We do not merge
  the two code lines today.
- **One writer.** Only Lane 1 runs `swarm.main run --live` or any paid test stand. Everyone else is
  dry-run or read-only. Ask Lane 1 in chat to spend; do not spend yourself.
- **Azure is Lokesh's only (Lane 5).** Nobody else creates, changes or deploys anything in Azure.
  The cloud container (`swarm-ingest` in `hack-rg`) runs `swarm.main ingest` + `swarm.statusd`
  read-only from `main`; it never runs `--live`. Need something in the cloud? Ask Lokesh in chat.
- **No model call between a sensor read and a command.** Fable runs between phases only.
- **No secrets in git, logs or chat.** Tokens in `.env` only.
- **Cash floor $1M** stays in `swarm/supervisor.py`. Lane 3 may propose changing it with numbers.

## Lanes

Each lane owns its files. Do not edit another lane's files; ask for a hook instead.
Branch per lane: `lane<N>/<topic>`, small PRs into `main`, Lane 1 merges.

| Lane | Owner | Mission | Owns (only this lane edits) |
|---|---|---|---|
| **1 Live Ops** (single writer) | **Sriram** | Merge Mission 2, run it live, keep the launch loop going | `swarm/planner.py`, `swarm/main.py`, `swarm/supervisor.py`, `swarm/adapter.py`, `swarm/state.py`, `swarm/receipts.py`, `runs/` |
| **2 Flight & Nav** | **Guha** | Rocket reaches orbit with the 11.6 t kit; best orbit for the sat; booster recovery if time | `swarm/onboard/ascent.py`, `swarm/agents/flight.py`, `swarm/agents/navigation.py`, `swarm/sim.py`, `swarm/twin.py`, `ground-segment/groundseg/{astro,flightsim,fsw}/` |
| **3 Payload & Economics** | **Tikka** | Sat survives and earns; decide what to build next and when | `swarm/agents/site.py`, `swarm/agents/industry.py`, `swarm/onboard/site_fdir.py`, `swarm/sitecheck.py` |
| **4 Fable + Durable** | **Prajit** | Fable 5.2 as orchestrator between phases, routed through the Durable API, every call receipted | new `swarm/strategist.py`; `ground-segment/groundseg/strategy/` |
| **5 Demo & Cloud** | **Lokesh** | Azure logs, `/status`, replay view, pitch, repo hygiene | new `deploy/`, new `swarm/statusd.py`, `README.md`, `handoff.md`, `TEAM-PLAN.md` |

### Lane 1: Live Ops (Sriram)
1. Now: merge `tikka/mission-planner` into `main`; `python -m swarm.main run` (dry) prints all 10 phases.
2. Run the flight stand once with the kit mass ($2,000) and the autonomy stand once ($750) using Lane 2
   and Lane 3's current code. Record results in `runs/`.
3. `run --live` for Mission 2. Watch receipts; stop on the first failure and post it in chat.
4. After the sat is enabled: generalise `MISSION = "m2"` to a counter so the same phases repeat as
   m3, m4, … with new labels, gated by the supervisor's cash floor.
5. Add two hooks other lanes call into (3 lines each): `strategist.advise(...)` in `on_failure()` and
   before starting each new mission; `statusd` reads `runs/` only.
Done when: `whoami` shows `beamed_power_revenue_usd > 0`, then a second sat is on its way.

### Lane 2: Flight & Nav (Guha)
1. Now: confirm in the local twins (`swarm/twin.py`, `groundseg sim`) that ascent holds margin with an
   11.6 t payload across wind seeds. Hand Lane 1 the exact parameters to qualify.
2. Answer for Lane 1 and 3: can the lifter's upper stage take the kit from LEO to `meo_ring` or
   `geo_ring` (coupling 0.88 / 1.00 vs 0.62)? Use `groundseg transfer <src> <dst>` for `tof_hours`
   and delta-v. If yes, give Lane 1 the destination and `tof_hours` call.
3. If time: port `ground-segment/groundseg/fsw/booster_landing.py` (63/63 in the local twin) to
   `swarm/onboard/` so each launch keeps its booster (counts toward NEV, saves about $250k a launch).
Done when: Lane 1 has qualified parameters and a destination with numbers.
Cut: booster recovery if not passing locally by 1:30.

### Lane 3: Payload & Economics (Tikka)
1. Now: `python -m swarm.sitecheck` green; hand Lane 1 the `step_site` source for the autonomy stand.
2. Verify the revenue estimate against the server once sat 1 is on: dollars per tick, eclipse losses,
   heat and battery behaviour. Fix `site_fdir.py` if the sat throttles.
3. Keep a one-screen table for Lane 1 and 4: cost per sat, revenue per tick, payback ticks, market
   saturation (`/v1/market/macro`), recommended next build (power vs compute), whether drawing credit
   (2% fee, up to $2.5M after first orbit) pays for itself.
Done when: sat 1 runs at full duty without faults and the next-build recommendation is posted.

### Lane 4: Fable + Durable (Prajit)
1. Now: `swarm/strategist.py` with one function, `advise(context: dict) -> dict`, returning
   `{"decision": ..., "rationale": ..., "proposals": [...]}`. Start from
   `ground-segment/groundseg/strategy/strategist.py` (prompt, JSON parsing, proposal checks exist).
   Model `claude-fable-5-2`.
2. Route through the Durable API: base URL and key from the team portal, in `.env` as
   `DURABLE_API_URL`, `DURABLE_API_KEY`. Fall back to direct Anthropic if it fails. Log which path ran.
3. Every call writes a receipt via `swarm/receipts.py` (inputs summary, decision, tokens, request id).
   Output is advice only: proposals still go through `Supervisor.check`.
4. Two call sites, added by Lane 1: on phase failure (retry, skip, abort) and between missions
   (what to build next, using Lane 3's table).
Done when: one real Fable decision via Durable appears in `runs/receipts.jsonl` and in the Durable console.

### Lane 5: Demo & Cloud (Lokesh)
1. Now: `swarm/statusd.py`: tiny HTTP server on port 8080, `GET /status` returns JSON built from
   `runs/` (tick, cash, NEV, phase, last 20 receipts). Reads files only; never calls metered endpoints.
2. Azure Container App, one replica, running read-only: `swarm.main ingest` + `statusd`, logs as JSON
   lines. Secrets as Container App secrets. **Never `--live` in the cloud** unless Lane 1 moves there.
3. Replay page from `runs/receipts.jsonl` (allowed vs blocked, NEV over time).
4. 60-second pitch and the PR description; keep `README.md` and `handoff.md` current.
Done when: a public `/status` URL works and the replay shows one blocked action and NEV rising.
Cut: replay polish first, never the cloud logs.

## Contracts between lanes

- **Agents → planner:** functions return `[(action_dict, est_cost_usd), ...]`. No network calls.
- **Planner → sim:** only via `swarm/adapter.py`, with an idempotency key; a phase is done only after
  its `action_receipt`s arrive.
- **Strategist → planner:** `advise(context) -> dict`. Advice, never actions sent directly.
- **Everything → demo:** `runs/receipts.jsonl`, one JSON line per decision
  (`agent, action, rule, allowed, state`). Do not change existing field names; adding fields is fine.
- **Requests to spend** (stands, builds, credit): message Lane 1 with cost and reason.

## Timeline (PT)

| Time | Checkpoint |
|---|---|
| 1:00 | Mission 2 merged; dry run clean; kit-mass ascent green locally; `sitecheck` green |
| 1:15 | Both stands passed; Lane 1 goes live |
| 1:45 | Sat 1 deployed, site software bound, revenue above zero |
| 2:15 | Mission loop running (sat 2 building or launched); first Fable decision via Durable receipted; `/status` live on Azure |
| 2:30 | Code freeze for demo paths. Launch loop keeps running |
| 3:00 | Judges: NEV chart, a blocked action, a Fable decision, cloud logs |
| 3:00–6:00 | Keep launching while payback is shorter than the ticks left; stop new builds when it is not |

If behind: drop booster recovery, then GEO transfer, then replay polish. Never drop: single writer,
receipts, sat 1.

## Prompt to give your agent

> You are working Lane <N> of TEAM-PLAN.md in the governed-swarm repo. Read TEAM-PLAN.md, CLAUDE.md
> and handoff.md first. Edit only the files your lane owns; if you need a change elsewhere, write the
> exact hook you need and stop. Never run `--live`, never call a test stand, never read
> `/v1/company/state`. Work in a branch `lane<N>/<topic>` and keep PRs small. Speed over polish.

## Open items for the team (5 minutes, in chat)

- ~~Names against lanes.~~ Assigned: Sriram 1, Guha 2, Tikka 3, Prajit 4, Lokesh 5. Swap in chat if needed, then update the table.
- Durable API base URL and key: who has portal access?
- Confirm the stage demo headline is NEV.
