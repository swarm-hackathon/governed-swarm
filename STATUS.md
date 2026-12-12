# Durable Dudes status (15:52 PT, tick 6956)

Auto-generated every 10 min by Lane 1 (`python -m swarm.statuscheck`). Free reads only.

| | |
|---|---|
| NEV | $2,385,027 (start $4,159,271, -42.7%) |
| Rank | 68 of 128 |
| Cash | $1,697,881 |
| Off-Earth assets | $362,437 |
| Revenue (power / compute) | $109,962 / $0 |
| Leaders | 1 Banjo Aeronautics $75.3M; 2 Orbital Foundry $42.0M; 3 infinity $22.2M |

## Assets in space
- lifter-5 `asm-55874` at leo_freeflyer: health 0.85, bus 285.3 K
- powersat-3 `asm-61594` at leo_freeflyer: health 0.91, bus 313.7 K
- lifter-6 `asm-66107` at earth_pacific_sea_beta: health 1.0, bus 295.8 K

## Our listings
- `lst-41380` software_license $6000.0
- `lst-41381` software_license $4000.0
- `lst-41382` survey_intel $250.0
- `lst-45997` software_license $25000.0
- `lst-46848` software_license $9000.0
- `lst-50685` launch_rideshare $2000.0
- `lst-52120` software_license $35000.0
- `lst-61398` commodity_supply $139000.0

## Contracts
- none

## Open RFPs
- none open

## Agent swarm

- Think loop: 36 cycles (35 hold), 5 proposals sent to the team, 1 contracts auto-accepted
- PRs merged: 71; open: 1

| Agent | Allowed | Blocked |
|---|---|---|
| crew | 46 | 0 |
| flight | 75 | 58 |
| industry | 60 | 32 |
| intel | 2 | 0 |
| keeper | 15 | 0 |
| market | 39 | 2 |
| planner | 0 | 4 |
| replanner | 1 | 1 |
| sim | 2 | 1 |
| site | 31 | 0 |
| strategist | 42 | 0 |
| think | 0 | 11 |

## Think loop (last decisions)
- [think] tick 6619: hold (claude-fable-5-2 via anthropic) Every econ-table row is still blocked (no sell orders for refined_rare, zero_g_semiconductors or rare_earths; Earth refuses them), geo_ring and leo_return debris risk is 100%, and a LEO launch would have to out-earn the rocket's ~$197k pad val
- [think] tick 6739: hold (claude-fable-5-2 via anthropic) Every econ-table row is still blocked (no sell orders for refined_rare, zero_g_semiconductors or rare_earths; Earth refuses them), geo_ring and leo_return debris risk is 100%, and a LEO launch would have to out-earn the rocket's ~$197k pad val
- [think] tick 6867: hold (claude-fable-5-2 via anthropic) Powersat-3 has only just deployed at leo_freeflyer and sits at 95% health with lifter-5 at 89%, so the prove-before-scaling rule applies, and a further LEO launch would have to out-earn the rocket's ~$197k pad value when powersat-1 made $36.9k

## Latest sim receipts
- 6952: WEATHER SCRUB at 'earth_pacific_sea_beta' (Horizon Sea-Launch Beta): wind_shear=51.8 m/s, lightning_risk=66%, next_clear_eta=6 ticks — hold for clear weather, rail-transfer to a clear spaceport, or se
- 6951: bound Edge Site Autonomy 'fdir_2dba9b91' (edge-66100) to asm-66107 (0-lag local control active)
- 6950: bound Ascent GNC 'ascent_1bcc605d' (gnc-66191) to asm-66107
- 6949: compiled & uploaded Ascent flight software 'ascent_1bcc605d' (gnc-66191)
- 6948: refueled asm-66107 at earth_pacific_sea_beta: onboard now 520.00t total (LOX 414.1, LH2 15.7, LCH4 90.2, RP1 0.0, Xe 0.0) / 520.0t cap

## Latest events
- 6943 [info] Conjunction avoided at leo_freeflyer: lifter-5 (asm-55874) evaded 9.0 km/s pass (attitude dodge executed, 0% damage)
- 6909 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 6879 [info] Conjunction avoided at leo_freeflyer: powersat-3 (asm-61594) evaded 9.0 km/s pass (attitude dodge executed, 0% damage)
- 6818 [warning] TELEMETRY ANOMALY [avionics_seu] on lifter-5 (asm-55874) at leo_freeflyer: SRAM EDAC uncorrected SEU count elevated (8) — command edac_scrub in step_site before SEL trips
- 6767 [warning] TELEMETRY ANOMALY [thermal_bus] on lifter-5 (asm-55874) at leo_freeflyer: Thermal bus overheating at 412.0K (>395K triggers avionics meltdown) — engage active coolant_loop & throttle duty_cycle

## Open PRs
- #48 Drop Durable entirely (Claude direct or Azure Foundry only) (loki52501)

