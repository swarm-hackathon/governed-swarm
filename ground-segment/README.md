# Durable Dudes — Space Race Ground Segment

> Current state, going-live checklist and open work: see [HANDOFF.md](HANDOFF.md).

Our standalone Ground Segment for Space Race v18.4. It talks to the raw REST and WebSocket API.
The hosted `/mcp` is used only for docs and inspection, never for live operations.

```
wss /ws/company/stream ──► 1. Ingestor ──► SQLite (data/groundseg.db) ◄── 5. Strategy CLI
                               │                 ▲      │ plans
GET /v1/catalog ──► 2. Astro (ephemeris, Lambert, azimuth)  ▼
                    2b. RK4 twin ◄── 3. FSW (step() sources) ──► 4. Control daemon ──► POST /v1/company/actions
```

| # | Subsystem | Code |
|---|---|---|
| 1 | Stream ingestor and persistent DB | `groundseg/ingestor.py`, `groundseg/db.py` |
| 2 | Astrodynamics | `groundseg/astro/` (ephemeris, `lambert.py`, `planner.py`, `launch.py`) |
| 2b | Local physics twin (0.5 s polar RK4) | `groundseg/flightsim/rk4.py` |
| 3 | Onboard software (VM subset) + linter | `groundseg/fsw/*.py`, `groundseg/flightsim/vm.py` |
| 4 | Fast-loop control daemon | `groundseg/control/daemon.py`, `groundseg/control/actions.py` |
| 5 | Strategy / operator CLI | `groundseg/cli.py` |

## Setup

```bash
uv venv .venv && uv pip install -p .venv -e '.[dev]'
cp .env.example .env    # put the team token in SPACERACE_API_TOKEN (.env is git-ignored)
.venv/bin/pytest -q     # 284 tests: ephemeris vs server state vectors, Lambert, ingestor state machine, FSW in twin
```

## Run

```bash
.venv/bin/groundseg daemon               # ingest + policies; DRY-RUN unless GROUNDSEG_LIVE=1
.venv/bin/groundseg daemon --ingest-only # persist stream + market data only
.venv/bin/groundseg status               # company, ingest lag, assemblies, alerts, plans
```

## Operator / strategy commands (all $0 unless noted)

```bash
groundseg azimuth earth_pacific_sea_beta leo_equatorial   # launch_azimuth_deg inside corridor
groundseg transfer leo_equatorial llo_depot --window 10   # porkchop -> explicit tof_hours
groundseg sim --seeds 30 --wind 15 --payload 5            # Monte Carlo ascent + booster landing in the twin
groundseg lint                                            # VM grammar check before upload
groundseg bootstrap --dest leo_equatorial [--queue]       # plan: upload FSW, build lifter, buy prop, refuel, bind, launch
groundseg queue-launch DD-Lifter-1 leo_equatorial         # daemon launches at the next clear-weather tick
groundseg qualify --phase ascent --yes                    # METERED $2,000 HITL stand (never auto-retried)
groundseg query "select tick, cash from telemetry order by tick desc limit 5"
```

## Protocol guarantees implemented

- **Persistence:** every packet is stored idempotently on `(stream_epoch, seq)`. The cursor is updated in the same
  transaction, and the packet is fanned out to typed tables: `telemetry`, `assembly_telemetry`,
  `action_receipts`, `command_queue`, `flights`, `geoscan_cells`, `assays`, `order_fills`, `events` and `dms`.
- **Hello handling:** the `hello` frame is checked for epoch reset (the cursor is reset, a gap is logged, a resync
  is requested and the stream reconnects from `after_seq=0`) and for buffer eviction (a gap is logged and a resync
  is requested).
- **Gap recovery:** a seq gap or a `stream_lagged` frame triggers an HTTP cursor backfill that loops while
  `has_more` is true.
- **Reconnect:** backoff of 0.5 / 1 / 2 / 5 s, with a fresh ticket each time.
- **Cold-recovery snapshots** are taken only inside the free DSN quota, and every metered call is recorded in a
  ledger.
- **Actions** are validated locally against `/v1/schema` (`deny_unknown_fields`) and carry a deterministic
  `idempotency_key`. They go through an outbox, so the same key is never sent twice. A `200` response means
  queued; the outcome is confirmed by the matching `action_receipt`.
- **Metered test stands** are never retried automatically.

## Model fidelity notes

- **Ephemeris:** reproduces the server's `/v1/catalog` state vectors.
  - Orbital nodes match to within 500 km; the Moon and planets match to within 1e-6 km.
  - The server frame is `(x, z, -y)` of ecliptic J2000.
  - Earth's, the Moon's and Jupiter's own orbits are not published. They were fitted from child nodes at two
    epochs; see `astro/constants.py`.
- **Transfer planner:** the porkchop uses our own patched-conic model, while the server runs its own Lambert
  model. Expect small differences in dv.
- **RK4 twin:** implements PHYSICS_SPEC §4 exactly as written. Things the spec leaves open, such as staging
  internals and behaviour on a non-orbital throttle cut, are assumptions. Confirm with one HITL run before
  relying on the twin.
