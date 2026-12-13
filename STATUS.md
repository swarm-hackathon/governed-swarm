# Durable Dudes status (16:30 PT, tick 7861)

Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.

| | |
|---|---|
| NEV | $2,773,010 (start $4,159,271, -33.3%) |
| Rank | 63 of 128 |
| Cash | $2,076,008 |
| Off-Earth assets | $695,774 |
| Revenue (power / compute) | $488,278 / $0 |
| Leaders | 1 Banjo Aeronautics $92.9M; 2 Orbital Foundry $61.3M; 3 swarmy $28.8M |

## Assets in space
- lifter-5 `asm-55874` at leo_freeflyer: health 0.96, bus 284.1 K
- powersat-3 `asm-61594` at leo_freeflyer: health 0.92, bus 313.2 K
- lifter-6 `asm-66107` at leo_freeflyer: health 0.96, bus 284.1 K
- powersat-2 `asm-66554` at leo_freeflyer: health 0.94, bus 292.8 K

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

- Think loop: 41 cycles (38 hold), 7 proposals sent to the team, 1 contracts auto-accepted
- PRs merged: 71; open: 1

| Agent | Allowed | Blocked |
|---|---|---|
| crew | 60 | 0 |
| flight | 75 | 58 |
| industry | 60 | 32 |
| intel | 2 | 0 |
| keeper | 17 | 0 |
| market | 39 | 2 |
| planner | 0 | 4 |
| replanner | 1 | 1 |
| sim | 2 | 1 |
| site | 31 | 0 |
| strategist | 47 | 0 |
| think | 0 | 13 |

## Think loop (last decisions)
- [think] tick 7569: build (claude-fable-5-2 via anthropic) The only move worth making is a repair of powersat-3 (asm-61594, 93% health, below the 95% gate); it assumes structural_parts remain at leo_freeflyer, where earlier repairs succeeded. No launch or new build: every econ-table row is still bloc
- [think] tick 7693: build (claude-fable-5-2 via anthropic) The only move worth making is a second repair attempt on powersat-3 (asm-61594), still at 0.93 health and under the 95% gate; last cycle's repair shows no sim receipt, so it may fail again if structural_parts or a fabricator/shipyard_core are
- [think] tick 7815: hold (claude-fable-5-2 via anthropic) No launch or build qualifies: the best LEO row (power_sat_5) pays back in 1685 ticks against a limit of 0.6 x 2265 = 1359, GEO is at 100% debris risk and out of our rocket's reach, every row is blocked on scarce inputs, and powersat-3 at 0.92 

## Latest sim receipts
- 7799: sent comms message msg-92639
- 7798: sent comms message msg-92604
- 7646: sent comms message msg-87204
- 7645: sent comms message msg-87163
- 7644: sent comms message msg-87089

## Latest events
- 7794 [info] Conjunction avoided at leo_freeflyer: powersat-2 (asm-66554) evaded 10.4 km/s pass (attitude dodge executed, 0% damage)
- 7768 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (12) — command edac_scrub in step_site before SEL trips
- 7764 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-6 (asm-66107) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (13) — command edac_scrub in step_site before SEL trips
- 7488 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 7477 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-6 (asm-66107) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips

## Open PRs
- #48 Drop Durable entirely (Claude direct or Azure Foundry only) (loki52501)

