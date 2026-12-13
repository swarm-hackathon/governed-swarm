# Durable Dudes status (16:42 PT, tick 8143)

Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.

| | |
|---|---|
| NEV | $2,864,063 (start $4,159,271, -31.1%) |
| Rank | 62 of 128 |
| Cash | $2,171,944 |
| Off-Earth assets | $690,890 |
| Revenue (power / compute) | $584,238 / $0 |
| Leaders | 1 Banjo Aeronautics $97.3M; 2 Orbital Foundry $66.3M; 3 swarmy $51.9M |

## Assets in space
- lifter-5 `asm-55874` at leo_freeflyer: health 0.95, bus 284.4 K
- powersat-3 `asm-61594` at leo_freeflyer: health 0.9, bus 314.2 K
- lifter-6 `asm-66107` at leo_freeflyer: health 0.95, bus 284.4 K
- powersat-2 `asm-66554` at leo_freeflyer: health 0.94, bus 293.2 K

## Our listings
- `lst-41380` software_license $6000.0
- `lst-41381` software_license $4000.0
- `lst-41382` survey_intel $250.0
- `lst-45997` software_license $25000.0
- `lst-46848` software_license $9000.0
- `lst-50685` launch_rideshare $2000.0
- `lst-52120` software_license $35000.0
- `lst-61398` commodity_supply $139000.0
- `lst-84900` launch_rideshare $750.0
- `lst-84901` software_license $15000.0

## Contracts
- none

## Open RFPs
- none open

## Agent swarm

- Think loop: 43 cycles (40 hold), 7 proposals sent to the team, 1 contracts auto-accepted
- PRs merged: 71; open: 1

| Agent | Allowed | Blocked |
|---|---|---|
| crew | 65 | 0 |
| flight | 75 | 58 |
| industry | 60 | 32 |
| intel | 2 | 0 |
| keeper | 17 | 0 |
| market | 39 | 2 |
| planner | 0 | 4 |
| replanner | 1 | 1 |
| sim | 2 | 1 |
| site | 31 | 0 |
| strategist | 49 | 0 |
| think | 0 | 13 |

## Think loop (last decisions)
- [think] tick 7815: hold (claude-fable-5-2 via anthropic) No launch or build qualifies: the best LEO row (power_sat_5) pays back in 1685 ticks against a limit of 0.6 x 2265 = 1359, GEO is at 100% debris risk and out of our rocket's reach, every row is blocked on scarce inputs, and powersat-3 at 0.92 
- [think] tick 7938: hold (claude-fable-5-2 via anthropic) No launch or build qualifies: the best LEO row (power_sat_5) pays back in 1757 ticks against a limit of 0.6 x 2141 = 1285, geo_ring debris risk is 100% and out of our rocket's reach, every row is blocked on scarce inputs, and powersat-3 (0.91)
- [think] tick 8093: hold (claude-fable-5-2 via anthropic) No launch or build qualifies: the best LEO row (next power_sat_5) pays back in 1799 ticks against a limit of 0.6 x 1986 = 1192, geo_ring debris risk is 100% and out of our rocket's reach, every row is blocked on scarce inputs, and powersat-3 (

## Latest sim receipts
- 8135: sent comms message msg-105405
- 8135: sent comms message msg-105406
- 8024: sent comms message msg-101058
- 8024: sent comms message msg-101059
- 8024: sent comms message msg-101060

## Latest events
- 8083 [info] Conjunction avoided at leo_freeflyer: powersat-2 (asm-66554) evaded 8.2 km/s pass (attitude dodge executed, 0% damage)
- 7952 [info] Conjunction avoided at leo_freeflyer: powersat-2 (asm-66554) evaded 10.2 km/s pass (attitude dodge executed, 0% damage)
- 7794 [info] Conjunction avoided at leo_freeflyer: powersat-2 (asm-66554) evaded 10.4 km/s pass (attitude dodge executed, 0% damage)
- 7768 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (12) — command edac_scrub in step_site before SEL trips
- 7764 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-6 (asm-66107) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (13) — command edac_scrub in step_site before SEL trips

## Open PRs
- #48 Drop Durable entirely (Claude direct or Azure Foundry only) (loki52501)

