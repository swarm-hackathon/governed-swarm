# Site autonomy (FDIR) for anything we put off Earth. Runs onboard once per tick.
# Based on the organisers' site-autonomy cookbook template; reflexes in strict priority order.
# Python-subset VM: no try / is / lambda / class; clamp() is a VM builtin.

def step_site(telem, mem):
    health = telem.get("health", 1.0)
    cmd = {
        "enabled": True,
        "duty_cycle": 1.0,
        "heater_kw": 0.0,
        "cryocooler_kw": 0.0,
        "coolant_loop": "dual",
        "edac_scrub": telem.get("edac_seu_count", 0) > 0,
        "auto_repair": health < 0.97 and telem.get("repair_parts_needed_t", 0.0) > 0.0,
    }
    if cmd["auto_repair"]:
        cmd["repair_kw"] = 12.0
    # Ground diagnostics: the last readings the keeper acted on, visible in full telemetry.
    mem["dbg"] = [round(health, 3), round(telem.get("bus_temp_k", -1.0), 1), round(telem.get("battery_pct", -1.0), 2),
                  round(telem.get("heat_gen_kw", -1.0), 1), round(telem.get("heat_reject_kw", -1.0), 1),
                  round(telem.get("collision_risk_pct", -1.0), 1), telem.get("repair_parts_needed_t", -1.0)]
    # 0. Coolant leak: isolate onto the healthy loop. beam-station-1 died at tick 4471 on "dual" while
    #    Loop-A leaked 32 kPa/tick; the sim's own advice is coolant_loop=2 (Loop-B) for an A leak.
    #    A loop under 150 kPa is treated as leaking even if it fell slowly. If both loops are low there is
    #    nothing healthy to switch to, so stay on both.
    la = telem.get("loop_a_kpa", 0.0)
    lb = telem.get("loop_b_kpa", 0.0)
    pa = mem.get("loop_a_prev", la)
    pb = mem.get("loop_b_prev", lb)
    if la > 0.0 or lb > 0.0:
        a_bad = la < pa - 5.0 or la < 0.8 * lb or la < 150.0
        b_bad = lb < pb - 5.0 or lb < 0.8 * la or lb < 150.0
        if a_bad and not b_bad:
            cmd["coolant_loop"] = 2
        elif b_bad and not a_bad:
            cmd["coolant_loop"] = 1
    mem["loop_a_prev"] = la
    mem["loop_b_prev"] = lb
    # 1. Radiation latch-up freezes actuators at full draw until power-cycled.
    if telem.get("sel_latched", False):
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        return cmd
    # 2. Debris: dodge on any real risk. An unautonomous craft at leo_equatorial was destroyed this way.
    if telem.get("collision_risk_pct", 0.0) > 1.2 or telem.get("in_conjunction", False):
        cmd["evade_conjunction"] = True
    # 3. Cryo first: zero-boil-off cooling before the 285 kPa relief valves vent propellant.
    #    It runs even on a flat battery; step 4 sheds industrial load to pay for it.
    batt = telem.get("battery_pct", 1.0)
    t_bus = telem.get("bus_temp_k", 290.0)
    ullage = max(telem.get("lox_ullage_kpa", 0.0), telem.get("lh2_ullage_kpa", 0.0),
                 telem.get("lch4_ullage_kpa", 0.0))
    if ullage > 215.0 and t_bus < 340.0:
        cmd["cryocooler_kw"] = clamp((ullage - 205.0) * 2.0, 8.0, 95.0)
    # 4. Power: shed load in flares and incoming CMEs (cme_eta_ticks is -1 when none). Otherwise,
    #    below 60% battery, run only what generation can carry so the bus never browns out.
    #    The stand showed a bang-bang rule here oscillating between brownout and venting.
    cme_eta = telem.get("cme_eta_ticks", -1.0)
    if telem.get("flare_active", False) or (cme_eta >= 0.0 and cme_eta <= 2.0):
        cmd["duty_cycle"] = 0.15
        cmd["edac_scrub"] = True  # flares flip memory bits; scrub before the errors pile up
    elif batt < 0.60:
        gen = telem.get("solar_gen_kw", 0.0) + telem.get("nuclear_gen_kw", 0.0)
        base = telem.get("base_draw_kw", 0.0)
        span = telem.get("full_duty_draw_kw", 0.0) - base
        spare = gen - base - cmd["cryocooler_kw"]
        carry = 0.10
        if span > 1.0:
            carry = clamp(0.92 * spare / span, 0.0, 1.0)
        elif span <= 1.0 and spare > 0.0:
            carry = 1.0
        floor = 0.0
        if batt > 0.25:
            floor = 0.35
        cmd["duty_cycle"] = max(carry, floor)
    # 4a. High debris risk: every evasion burn needs power. Below 40% battery cap the load at 0.35 so the
    #     battery refills and no evasion browns out (the Debris Shield stand: 72/72 ticks at ~38% risk).
    if telem.get("collision_risk_pct", 0.0) > 20.0 and batt < 0.40:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], 0.35)
    # 5. Thermal envelope 245..335 K (freeze damage < 218 K, runaway damage > 395 K).
    #    Above 300 K, run no more load than the radiators can reject, and taper from 324 K so the bus never
    #    reaches the hard limits below. lifter-3 arrived at 391 K with nothing throttling it.
    hgen = telem.get("heat_gen_kw", 0.0)
    hrej = telem.get("heat_reject_kw", 0.0)
    if hgen > 1.0 and hrej > 1.0 and t_bus > 300.0:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], clamp(hrej / hgen, 0.1, 1.0))
    if t_bus > 324.0:
        cmd["duty_cycle"] = cmd["duty_cycle"] * clamp(1.0 - (t_bus - 324.0) / 20.0, 0.15, 1.0)
    if t_bus < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t_bus) * 3.5, 5.0, 90.0)
        cmd["coolant_loop"] = "stowed"
    elif t_bus > 332.0:
        limit = 0.0
        if t_bus < 345.0:
            limit = 0.60
        elif t_bus < 360.0:
            limit = 0.30
        cmd["duty_cycle"] = min(cmd["duty_cycle"], limit)
    # 5a. Tanks about to hit the 285 kPa relief valves while the bus is hot or the battery is flat (so the
    #     cryocooler cannot win): vent that propellant on purpose rather than let pressure and heat build.
    #     Only a spent stage carries enough residual propellant for this to matter.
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
    # 5b. Surface night (rim sites go dark for many ticks; ambient 210 K is below the 218 K freeze limit).
    #     No sun at all: stop industry and spend the battery only on keeping the bus above 238 K, where
    #     the battery starts to derate. Averaged orbital sunlight never reads zero, so orbit is unaffected.
    sun_kw = telem.get("solar_gen_kw", -1.0)
    dark = sun_kw >= 0.0 and sun_kw <= 1.0 and telem.get("nuclear_gen_kw", 0.0) <= 1.0
    if dark:
        cmd["duty_cycle"] = 0.0
        cmd["heater_kw"] = 0.0
        if t_bus < 280.0:
            cmd["coolant_loop"] = "stowed"  # keep heat in; a hot bus keeps its radiators (and leak isolation)
        if t_bus < 242.0:
            cmd["heater_kw"] = clamp((245.0 - t_bus) * 3.0, 2.0, 60.0)
    # 5c. Fuel-cell fouling and a sticking gimbal have one-line fixes.
    if telem.get("stack_fouling", 0.0) > 0.05:
        cmd["purge_valve_open"] = True
    code = telem.get("anomaly_code", "")
    if code == "gimbal_stiction" or code == "gimbal":
        cmd["gimbal_dither"] = True
    # 6. Surface housekeeping (no effect in orbit): dust and auger glaze.
    if telem.get("solar_dust_coat", 0.0) > 0.12 and batt > 0.50 and not dark:
        cmd["eds_dust_sweep_kw"] = 12.0
    if telem.get("auger_glaze_mm", 0.0) > 0.8 and batt > 0.50 and not dark:
        cmd["bakeout_kw"] = 20.0
        cmd["drill_rpm"] = -40.0
    # 7. Mining rig: dig rare earths wherever the site has a deposit, and refine once there is a batch
    #    (1.6 t of ore) in the hopper. Never triggers in orbit: both readings are absent or zero there.
    if telem.get("dep_rare_earths", 0.0) > 0.0:
        cmd["extract_target"] = "rare_earths"
    if telem.get("inv_rare_earths", 0.0) >= 1.6:
        cmd["recipe"] = "refine_rare_earths"
    return cmd
