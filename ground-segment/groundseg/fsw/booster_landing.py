import math

# Durable Dudes booster recovery GNC v2 — ASDS (downrange 20..680 km) hoverslam.
# Explicit retrograde steering (server default is +90 radial, NOT retrograde).
# Phases: vacuum boostback (trim impact range) -> coast -> entry burn -> aero descent -> suicide landing burn.

ENTRY_ALT = 72000.0
Q_GUARD = 50000.0        # retro-burn whenever dynamic pressure exceeds this during descent
ENTRY_STOP_V = 650.0     # end entry burn below this surface speed
PLAN_FRAC = 0.6          # landing burn planned at this fraction of 3-engine deceleration
K_V = 1.6                # descent-rate tracking gain (1/s)
TD_SPEED = 1.6           # target touchdown speed
BB_TARGET_M = 430000.0   # boostback until predicted ballistic impact downrange <= this
BB_MIN_FUEL_T = 22.0     # never spend below this in boostback (entry + landing reserve)
DRAG_FACTOR = 0.72       # crude drag shortening of the ballistic range estimate


def step(telem, mem):
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_rel_tangential_ms"]
    v = sqrt(vr * vr + vt * vt)
    q = telem["dyn_pressure_pa"]
    m = telem["mass_t"] * 1000.0
    g = telem["local_g_ms2"]
    one = telem["single_engine_thrust_kn"] * 1000.0
    n = telem["engine_count"]
    # retrograde attitude: thrust opposite the surface-relative velocity
    retro = degrees(atan2(-vr, -vt)) if v > 1.0 else 90.0
    out = {"throttle": 0.0, "pitch_deg": retro}

    if telem["stage_fuel_t"] <= 0.05:
        return out

    phase = mem.get("ph", -1)
    # -1: boostback; 0: coast to apex / entry; 1: entry burn; 2: aero; 3: landing
    if phase == -1:
        disc = vr * vr + 2.0 * g * max(0.0, alt)
        tof = (vr + sqrt(disc)) / g
        pred = telem["downrange_m"] + DRAG_FACTOR * vt * tof
        if pred > BB_TARGET_M and telem["stage_fuel_t"] > BB_MIN_FUEL_T and telem["atm_pressure_pa"] < 50.0:
            out["throttle"] = 1.0
            out["pitch_deg"] = 180.0
            mem["ph"] = -1
            return out
        phase = 0
    if phase == 0:
        if vr < 0.0 and alt < ENTRY_ALT and v > ENTRY_STOP_V + 150.0:
            phase = 1
        elif vr < 0.0 and alt < 40000.0:
            phase = 2
    if phase == 1:
        out["throttle"] = 1.0
        out["active_engines"] = 3
        if v < ENTRY_STOP_V or alt < 30000.0:
            phase = 2
    if phase == 2 and q > Q_GUARD and vr < 0.0:
        out["throttle"] = 1.0
        out["active_engines"] = 3
        mem["ph"] = phase
        return out
    a3 = 3.0 * one / m - g
    vdes = TD_SPEED + sqrt(2.0 * PLAN_FRAC * max(0.5, a3) * max(0.0, alt - 1.0))
    if phase == 2:
        if vr < 0.0 and (-vr) >= vdes:
            phase = 3
    if phase == 3:
        a_cmd = g + PLAN_FRAC * max(0.5, a3) + K_V * ((-vr) - vdes)
        if alt < 30.0:
            a_cmd = g + K_V * ((-vr) - TD_SPEED)
        n_eng = 1
        if a_cmd > 0.98 * one / m:
            n_eng = 3
        if a_cmd > 0.98 * 3.0 * one / m:
            n_eng = n
        amax = n_eng * one / m
        thr = a_cmd / amax
        if thr < 0.32:
            thr = 0.0 if (-vr) < vdes else 0.32
        out["active_engines"] = n_eng
        out["throttle"] = clamp(thr, 0.0, 1.0)
        out["pitch_deg"] = 90.0 + clamp(vt * 0.8, -15.0, 15.0)
    mem["ph"] = phase
    return out
