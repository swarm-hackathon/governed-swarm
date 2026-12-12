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
        "auto_repair": health < 0.92 and telem.get("repair_parts_needed_t", 0.0) > 0.0,
    }
    # 1. Radiation latch-up freezes actuators at full draw until power-cycled.
    if telem.get("sel_latched", False):
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        return cmd
    # 2. Debris: dodge on any real risk. An unautonomous craft at leo_equatorial was destroyed this way.
    if telem.get("collision_risk_pct", 0.0) > 1.2 or telem.get("in_conjunction", False):
        cmd["evade_conjunction"] = True
    # 3. Shed load in flares, incoming CMEs (cme_eta_ticks is -1 when none) or on a low battery.
    batt = telem.get("battery_pct", 1.0)
    cme_eta = telem.get("cme_eta_ticks", -1.0)
    if telem.get("flare_active", False) or (cme_eta >= 0.0 and cme_eta <= 2.0):
        cmd["duty_cycle"] = 0.15
    elif batt < 0.25:
        cmd["duty_cycle"] = 0.10
    elif batt < 0.45 and telem.get("solar_flux", 1.0) < 0.1:
        cmd["duty_cycle"] = 0.35
    # 4. Thermal envelope 245..335 K (freeze damage < 218 K, runaway damage > 395 K).
    t_bus = telem.get("bus_temp_k", 290.0)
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
    # 5. Zero-boil-off cooling before the 285 kPa relief valves vent propellant.
    ullage = max(telem.get("lox_ullage_kpa", 0.0), telem.get("lh2_ullage_kpa", 0.0),
                 telem.get("lch4_ullage_kpa", 0.0))
    if ullage > 225.0 and batt > 0.30 and t_bus < 340.0:
        cmd["cryocooler_kw"] = clamp((ullage - 220.0) * 1.4, 8.0, 95.0)
    # 6. Surface housekeeping (no effect in orbit): dust and auger glaze.
    if telem.get("solar_dust_coat", 0.0) > 0.12 and batt > 0.50:
        cmd["eds_dust_sweep_kw"] = 12.0
    if telem.get("auger_glaze_mm", 0.0) > 0.8 and batt > 0.50:
        cmd["bakeout_kw"] = 20.0
        cmd["drill_rpm"] = -40.0
    return cmd
