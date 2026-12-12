# Durable Dudes Debris Shield: drop-in step_site survival program for ANY orbital asset (sats, stations,
# parked rockets). Built for the LEO debris wave (every LEO shell at 100% collision risk since tick ~4970).
# Python-subset VM: no try / is / lambda / class; clamp() is a VM builtin. Reflexes in strict priority order.

RISK_EVADE = 0.5      # % collision risk that triggers an evasion (we never gamble on a "small" risk)
RISK_HIGH = 20.0      # above this, also hold a power and thermal reserve so every evasion can fire
REPAIR_BELOW = 0.97   # repair early: a debris hit on a 90% asset can push it under the 5% wreck line


def step_site(telem, mem):
    health = telem.get("health", 1.0)
    risk = telem.get("collision_risk_pct", 0.0)
    conj = telem.get("in_conjunction", False)
    batt = telem.get("battery_pct", 1.0)
    t_bus = telem.get("bus_temp_k", 290.0)
    cmd = {"enabled": True, "duty_cycle": 1.0, "heater_kw": 0.0, "coolant_loop": "dual",
           "edac_scrub": telem.get("edac_seu_count", 0) > 0}
    # 0. Latch-up: actuators freeze at full draw (no evasions) until power-cycled. Fix first.
    if telem.get("sel_latched", False):
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        cmd["evade_conjunction"] = risk > RISK_EVADE or conj
        return cmd
    # 1. Debris: evade on any real risk or an active conjunction; count them for the ground.
    if risk > RISK_EVADE or conj:
        cmd["evade_conjunction"] = True
        mem["evasions"] = mem.get("evasions", 0) + 1
    # 2. Repair early while parts are on hand; health is the only buffer against the next hit.
    if health < REPAIR_BELOW and telem.get("repair_parts_needed_t", 0.0) > 0.0:
        cmd["auto_repair"] = True
        cmd["repair_kw"] = 12.0
    # 3. Coolant leak: isolate onto the healthy loop (a leaking loop on "dual" bleeds health every tick).
    la = telem.get("loop_a_kpa", 0.0)
    lb = telem.get("loop_b_kpa", 0.0)
    pa = mem.get("pa", la)
    pb = mem.get("pb", lb)
    if la > 0.0 or lb > 0.0:
        a_bad = la < pa - 5.0 or la < 0.8 * lb or la < 150.0
        b_bad = lb < pb - 5.0 or lb < 0.8 * la or lb < 150.0
        if a_bad and not b_bad:
            cmd["coolant_loop"] = 2
        elif b_bad and not a_bad:
            cmd["coolant_loop"] = 1
    mem["pa"] = la
    mem["pb"] = lb
    # 4. Reserve under high risk: keep the battery above 40% and the bus cool so evasions never brown out.
    if risk > RISK_HIGH and batt < 0.40:
        cmd["duty_cycle"] = 0.35
    # 5. Space weather: shed load in flares and inbound CMEs; scrub memory.
    cme = telem.get("cme_eta_ticks", -1.0)
    if telem.get("flare_active", False) or (cme >= 0.0 and cme <= 2.0):
        cmd["duty_cycle"] = min(cmd["duty_cycle"], 0.15)
        cmd["edac_scrub"] = True
    elif batt < 0.25:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], 0.2)
    # 6. Thermal: never run more load than the radiators reject above 300 K; taper from 324 K.
    hgen = telem.get("heat_gen_kw", 0.0)
    hrej = telem.get("heat_reject_kw", 0.0)
    if hgen > 1.0 and hrej > 1.0 and t_bus > 300.0:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], clamp(hrej / hgen, 0.1, 1.0))
    if t_bus > 324.0:
        cmd["duty_cycle"] = cmd["duty_cycle"] * clamp(1.0 - (t_bus - 324.0) / 20.0, 0.0, 1.0)
    if t_bus < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t_bus) * 3.5, 5.0, 90.0)
        cmd["coolant_loop"] = "stowed"
    # 7. Spent stages: vent hot, overpressured tanks before they burst into more debris.
    if t_bus > 330.0 or batt < 0.2:
        # The server drains node stock before tanks, so never vent while that stock exists (we would dump
        # cargo and leave the tank overpressured); the 285 kPa relief valves remain the backstop.
        vent = {}
        if telem.get("lox_ullage_kpa", 0.0) > 270.0 and telem.get("fuel_lox_t", 0.0) > 0.0 and telem.get("inv_lox", 0.0) <= 0.0:
            vent["lox"] = telem.get("fuel_lox_t", 0.0)
        if telem.get("lh2_ullage_kpa", 0.0) > 270.0 and telem.get("fuel_lh2_t", 0.0) > 0.0 and telem.get("inv_lh2", 0.0) <= 0.0:
            vent["lh2"] = telem.get("fuel_lh2_t", 0.0)
        if len(vent) > 0:
            cmd["vent"] = vent
    return cmd
