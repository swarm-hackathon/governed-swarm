# Durable Dudes status (16:20 PT, tick 7619)

Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.

| | |
|---|---|
| NEV | $2,701,590 (start $4,159,271, -35.0%) |
| Rank | 65 of 128 |
| Cash | $2,000,761 |
| Off-Earth assets | $699,600 |
| Revenue (power / compute) | $413,031 / $0 |
| Leaders | 1 Banjo Aeronautics $88.7M; 2 Orbital Foundry $56.3M; 3 infinity $19.8M |

## Assets in space
- lifter-5 `asm-55874` at leo_freeflyer: health 0.96, bus 283.8 K
- powersat-3 `asm-61594` at leo_freeflyer: health 0.93, bus 312.5 K
- lifter-6 `asm-66107` at leo_freeflyer: health 0.96, bus 283.9 K
- powersat-2 `asm-66554` at leo_freeflyer: health 0.95, bus 292.5 K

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

- Think loop: 39 cycles (37 hold), 6 proposals sent to the team, 1 contracts auto-accepted
- PRs merged: 71; open: 1

| Agent | Allowed | Blocked |
|---|---|---|
| crew | 54 | 0 |
| flight | 75 | 58 |
| industry | 60 | 32 |
| intel | 2 | 0 |
| keeper | 16 | 0 |
| market | 39 | 2 |
| planner | 0 | 4 |
| replanner | 1 | 1 |
| sim | 2 | 1 |
| site | 31 | 0 |
| strategist | 45 | 0 |
| think | 0 | 12 |

## Think loop (last decisions)
- [think] tick 6989: hold (claude-fable-5-2 via anthropic) Powersat-3 is at 90% health and lifters 5 and 6 are at 84% and 71%, all below the 95% gate, so new builds and launches are blocked; every econ-table row is also blocked with no sell orders for refined_rare, zero_g_semiconductors or rare_earths
- [think] tick 7444: hold (claude-fable-5-2 via anthropic) Every econ-table row is still blocked (no sell orders for zero_g_semiconductors or rare_earths; the only refined_rare is 22 t at $40k at llo_depot, which we cannot reach), geo_ring debris risk is 100%, and a LEO launch would have to out-earn t
- [think] tick 7569: build (claude-fable-5-2 via anthropic) The only move worth making is a repair of powersat-3 (asm-61594, 93% health, below the 95% gate); it assumes structural_parts remain at leo_freeflyer, where earlier repairs succeeded. No launch or new build: every econ-table row is still bloc

## Latest sim receipts
- 7580: sent comms message msg-84899
- 7580: published service listing lst-84900
- 7580: published service listing lst-84901
- 7579: sent comms message msg-84896
- 7016: robotic repair restored asm-55874 to 100% (+16%, 9.9 kWh, 3.19t parts)

## Latest events
- 7488 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 7477 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-6 (asm-66107) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 6971 [warning] TELEMETRY ANOMALY [thermal_bus] on lifter-6 (asm-66107) at leo_freeflyer: Thermal bus overheating at 411.3K (>395K triggers avionics meltdown) — engage active coolant_loop & throttle duty_cycle
- 6969 [warning] TELEMETRY ANOMALY [cryo_ullage] on lifter-6 (asm-66107) at leo_freeflyer: Cryogenic tank ullage self-pressurizing (262.0 kPa; relief vents >285 kPa) — raise cryocooler_kw for Carnot ZBO
- 6968 [warning] TELEMETRY ANOMALY [thermal_bus] on lifter-6 (asm-66107) at leo_freeflyer: Thermal bus overheating at 380.2K (>395K triggers avionics meltdown) — engage active coolant_loop & throttle duty_cycle

## Open PRs
- #48 Drop Durable entirely (Claude direct or Azure Foundry only) (loki52501)

