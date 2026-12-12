# Durable Dudes status (15:22 PT, tick 6233)

Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.

| | |
|---|---|
| NEV | $3,001,205 (start $4,159,271, -27.8%) |
| Rank | 63 of 128 |
| Cash | $2,627,610 |
| Off-Earth assets | $246,859 |
| Revenue (power / compute) | $22,266 / $0 |
| Leaders | 1 Banjo Aeronautics $63.1M; 2 Orbital Foundry $29.4M; 3 infinity $15.4M |

## Assets in space
- lifter-4 `asm-52461` at leo_freeflyer: health 0.59, bus 292.0 K
- powersat-1 `asm-52751` at leo_freeflyer: health 0.88, bus 295.2 K

## Our listings
- `lst-41380` software_license $6000.0
- `lst-41381` software_license $4000.0
- `lst-41382` survey_intel $250.0
- `lst-45997` software_license $25000.0
- `lst-46848` software_license $9000.0
- `lst-50685` launch_rideshare $2000.0
- `lst-52120` software_license $35000.0

## Contracts
- `p2p-43670` completed from co-36982, $5000.0: blueprint_license
- `p2p-44523` completed from co-36982, $400.0: software_license

## Open RFPs
- none open

## Agent swarm

- Think loop: 30 cycles (29 hold), 5 proposals sent to the team, 1 contracts auto-accepted
- PRs merged: 65; open: 1

| Agent | Allowed | Blocked |
|---|---|---|
| crew | 32 | 0 |
| flight | 57 | 40 |
| industry | 44 | 14 |
| intel | 2 | 0 |
| keeper | 6 | 0 |
| market | 33 | 2 |
| planner | 0 | 4 |
| replanner | 1 | 1 |
| sim | 2 | 1 |
| site | 31 | 0 |
| strategist | 36 | 0 |
| think | 0 | 11 |

## Think loop (last decisions)
- [think] tick 6064: hold (claude-fable-5-2 via anthropic) Every econ-table route is still blocked: zero_g_semiconductors and rare_earths have no sellers, and the only refined_rare is 20 t at $40,000 at llo_depot, which our LEO-only rocket cannot reach; LEO debris risk is 29-98% and power and compute 
- [think] tick 6097: hold (claude-fable-5-2 via anthropic) Every econ-table route is still blocked (no sellers of zero_g_semiconductors or rare_earths; refined_rare only 20 t at $40,000 at llo_depot, which our LEO-only rocket cannot reach), and all open RFP bid deadlines have passed. Flying the packed
- [think] tick 6138: hold (claude-fable-5-2 via anthropic) Every econ-table route is still blocked (no sell orders for refined_rare, zero_g_semiconductors or rare_earths), and power is at 261% and compute at 426% of demand, so new spend would only convert cash into hardware appraised at about 0.8x cos

## Latest sim receipts
- 6224: off-Earth repair at 'leo_freeflyer' requires co-located robotic capability (Fabricator, ShipyardCore, or FrameMobile rover)
- 6221: registered blueprint 'powersat_fab_mk1' (bp-54518)
- 6198: off-Earth repair at 'leo_freeflyer' requires co-located robotic capability (Fabricator, ShipyardCore, or FrameMobile rover)
- 6177: sent comms message msg-53497
- 6177: sent comms message msg-53498

## Latest events
- 6232 [info] Conjunction avoided at leo_freeflyer: lifter-4 (asm-52461) evaded 10.1 km/s pass (attitude dodge executed, 0% damage)
- 6213 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-4 (asm-52461) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 6212 [info] Conjunction avoided at leo_freeflyer: lifter-4 (asm-52461) evaded 10.5 km/s pass (attitude dodge executed, 0% damage)
- 6196 [info] Conjunction avoided at leo_freeflyer: powersat-1 (asm-52751) evaded 8.7 km/s pass (attitude dodge executed, 0% damage)
- 6173 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-4 (asm-52461) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips

## Open PRs
- #48 Drop Durable entirely (Claude direct or Azure Foundry only) (loki52501)

