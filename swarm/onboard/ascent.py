import math

def step(telem, mem):
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    r = telem["r_m"]
    # The live stand stopped sending body_mu_m3_s2 (KeyError at T+0); derive it if missing.
    mu = telem.get("body_mu_m3_s2", 0.0)
    if mu <= 0.0:
        mu = telem.get("local_g_ms2", telem.get("body_g_ms2", 0.0)) * r * r
    if mu <= 0.0:
        mu = 3.986004418e14
    radius = telem.get("body_radius_m", r - alt)
    mass = telem["mass_t"] * 1000.0
    thrust = telem["max_thrust_kn"] * 1000.0
    cmd = {"throttle": 1.0, "pitch_deg": 90.0}
    if alt > 115000.0 and telem["fairing_attached"]:
        cmd["fairing_jettison"] = True
    if telem["stage_idx"] == 0:
        if telem["stage_fuel_t"] <= 0.5:
            cmd["stage_sep"] = True
        x = clamp((alt - 800.0) / (PITCH_END_ALT - 800.0), 0.0, 1.0)
        cmd["pitch_deg"] = 90.0 - (90.0 - PITCH_END_DEG) * (x ** PITCH_SHAPE)
    else:
        ar = (TARGET_ALT - alt) * 0.00015 - vr * 0.025
        need = ar + mu / (r * r) - vt * vt / r
        cmd["pitch_deg"] = math.degrees(math.asin(clamp(need / (thrust / mass), -0.5, 0.9)))
    if thrust / mass > 40.0:
        cmd["throttle"] = max(0.32, 40.0 * mass / thrust)
    energy = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    ecc = math.sqrt(max(0.0, 1.0 + 2.0 * energy * h * h / (mu * mu)))
    if energy < 0.0:
        a = -mu / (2.0 * energy)
        if a * (1.0 - ecc) - radius >= SECO_PERI and ecc < 0.05:
            cmd["throttle"] = 0.0
    return cmd
