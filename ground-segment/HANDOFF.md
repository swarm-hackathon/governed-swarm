# Ground Segment Handoff

Branch `ground-segment`. Everything lives under `ground-segment/`. The README covers architecture
and commands in more depth; this page covers current state, what is safe to do, and what is left.

## State at handoff (tick ~2,290, 2026-12-12 afternoon)

- Company Durable Dudes (co-36982), home port `earth_pacific_sea_beta` (lat 0.2, azimuth corridor 0–180).
- Cash about $3.85M. **Zero assemblies**: the starter lifter was launched earlier and is gone.
- A daemon is running **in dry-run** on one laptop. It is receiving the stream and recording market data.
  It has sent no actions and spent nothing.
- No test stands have been run from this code. No Claude call has been made from `strategize` yet.
- Tests: 291 passed, 120 skipped (`.venv/bin/python -m pytest -q`).

### Match timing

The server ticks every 2.5 s for 10,080 ticks, about 7 hours. The match ends around 6 PM PT, after
judging. Tick-based times in the planning docs that assume a faster clock are off by 2.5×.

## Setup (5 minutes)

```bash
cd ground-segment
python3.11 -m venv .venv && .venv/bin/pip install -e '.[dev,strategy]'
cp .env.example .env      # then put the team token in SPACERACE_API_TOKEN; never commit .env
.venv/bin/python -m pytest -q
.venv/bin/groundseg status
```

Optional, for the strategy layer: either set `DURABLE_API_URL` and `DURABLE_API_KEY` (both from the team
portal) so Claude calls go through the Durable API, or have `ANTHROPIC_API_KEY` set / run `ant auth login`.

## How a decision gets made and sent

```
strategize (Claude, between phases)  ──►  plans: status=proposed, role-tagged
                                             │  groundseg approve <id>   (manager)
                                             ▼
                                          status=pending
                                             │  daemon, every tick
                                             ▼
                         Governor check ── wait / block / allow ──► decisions table + JSON log
                                             │ allow
                                             ▼
                         Dispatcher (outbox, deterministic idempotency key)
                                             │  only if GROUNDSEG_LIVE=1 AND this daemon holds the writer lease
                                             ▼
                         POST /v1/company/actions  → status=dispatched
                                             │  action_receipt packets on the stream
                                             ▼
                         all receipts ok → done      any receipt failed → failed (dependents blocked)
```

The rules the governor enforces (`groundseg/control/governor.py`):

| Rule | Behaviour |
|---|---|
| Single writer | A live daemon must hold the lease in the shared DB. A second live daemon stays read-only. Dry-run never takes it. |
| Role scope | `flight`, `economics`, `site` may each propose only their listed action kinds; `manager` may propose any. |
| Receipt gating | A plan with `after_plan` waits until that plan is `done` (every receipt ok). Only one plan waits for receipts at a time, because receipts carry no key. |
| Failed receipt | Plan becomes `failed`, dependents become `blocked`, new dispatches hold for 2 ticks. |
| Cash floor | Blocks any plan whose `est_cost_usd` would take cash below `GROUNDSEG_CASH_FLOOR` (default $1M). |
| No weather override | Any action with `weather_override` is blocked. Launch plans wait for `clear` weather. |
| Stuck plan | After 8 ticks without all receipts, an alert asks the operator to run `groundseg plan-set <id> done|failed`. |

No model call sits between a sensor read and a command: Claude only writes `proposed` rows. Flight is
flown by onboard VM code (`groundseg/fsw/`).

## Going live (decide as a team first)

Only **one** person runs the live process. Before switching:

1. Agree who the writer is. Everyone else runs `groundseg daemon --ingest-only` or stays dry-run.
2. Review queued plans: `groundseg plans`. Reject anything stale: `groundseg reject <id>`.
3. Bootstrap costs about $373k (lifter build about $247k plus propellant about $126k):
   `groundseg bootstrap --dest leo_equatorial` shows the steps; add `--queue` to hand them to the daemon.
4. Optional but recommended: one flight qualification run, `groundseg qualify --yes` (**$2,000, metered**).
5. Set `GROUNDSEG_LIVE=1` in `.env` and restart the daemon. Watch `groundseg status` and `groundseg plans`.

Plans queued in dry-run stay `pending` and are sent once the daemon goes live with the writer lease.

## Daily commands

| Command | Cost | What |
|---|---|---|
| `groundseg status` | $0 | Company, weather, ingestor lag, assemblies, alerts, plans |
| `groundseg plans` | $0 | Plans with role, dependency, receipt progress |
| `groundseg strategize [--show-brief]` | Claude tokens | Claude suggestions stored as `proposed`; `--show-brief` makes no call |
| `groundseg approve / reject <ids>` | $0 | Manager decisions |
| `groundseg plan-set <id> done|failed` | $0 | Resolve a plan stuck waiting for receipts |
| `groundseg transfer SRC DST` / `azimuth PORT DEST` | $0 | Lambert / launch-azimuth solvers |
| `groundseg sim` / `lint` | $0 | Local Monte Carlo of ascent + booster flight code; VM grammar check |
| `groundseg query "SQL"` | $0 | Read the local DB (`decisions`, `plans`, `alerts`, `outbox`, `packets`, …) |
| `groundseg qualify --yes` | **$2,000** | Server flight test stand; never retried automatically |

## Known gaps / next steps (rough priority)

1. **First real `strategize` run.** Check the reply parses and the suggestions make sense. The Durable API
   path is untested: no public endpoint reference exists, and the code assumes it accepts
   Anthropic-format requests.
2. **`/status` HTTP endpoint and JSON logs** for judges and the Azure deployment (port 8080). Governor
   and strategist decisions already log as JSON lines; the rest of the log is plain text.
3. **Site survival code (`step_site`)** from cookbook C5 is not built yet. The `site` role scope already exists.
4. **Earning asset.** Market check earlier: beamed energy undersupplied (about $407/MWh, saturation 0.28),
   orbital compute oversaturated. `solar_power_transmitter` (3.8 t, $68k, 420 kW) fits the starter
   lifter's 13.5 t payload.
5. **Unify with `swarm/`.** `swarm/supervisor.py` on `main` has its own scope/budget checks. The two
   governors should merge, or `swarm/` should call this one.
6. Cosmetic: idempotency keys are a hash rather than `mission:step:target_tick`; plan statuses don't use
   the PLANNED → FUELED → … → DEPLOYED stage names from the cookbook.

## Safety rules kept throughout

- No secrets in git, logs or chat. Token lives only in `ground-segment/.env` (git-ignored).
- Free cold-recovery quota is respected: the daemon keeps one compact pull in reserve and never calls `/state`.
- Paid test stands need `--yes` and are never retried.
- `docs/` (onboarding pack) is local only and is not in this repo.
