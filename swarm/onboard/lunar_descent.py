import math

# Lane 2: powered descent from a low lunar descent orbit to a rim site. Onboard VM subset only.
# Phase 0 (braking): full-thrust retrograde, pitch chosen so the radial channel holds a gentle sink rate.
# Phase 1 (terminal): vertical hoverslam on one engine; min throttle is 0.32, so it pulses like a booster landing.

TD_SPEED = 1.5        # target touchdown speed, m/s (limit 7.5)
PLAN_FRAC = 0.6       # terminal braking curve at this fraction of one-engine deceleration
K_V = 1.0             # radial rate gain (1/s)
IGNITE_ALT = 25000.0  # start braking below this altitude while descending or at periapsis
SINK_DIV = 60.0       # braking-phase sink rate target = alt / SINK_DIV (m/s), capped
SINK_MAX = 60.0


def step(telem, mem):
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_rel_tangential_ms"]
    g = telem["local_g_ms2"]
    r = telem["r_m"]
    m = telem["mass_t"] * 1000.0
    one = telem["single_engine_thrust_kn"] * 1000.0
    n = telem["engine_count"]
    out = {"throttle": 0.0, "pitch_deg": 90.0}
    if telem["stage_fuel_t"] <= 0.02:
        return out
    phase = mem.get("ph", 0)
    if phase == 0:
        if alt > IGNITE_ALT and mem.get("lit", 0) == 0:
            return out
        mem["lit"] = 1
        amax = n * one / m
        sink = -max(TD_SPEED * 4.0, min(SINK_MAX, alt / SINK_DIV))
        ar_need = g - vt * vt / r + K_V * (sink - vr)
        ar = clamp(ar_need, -0.95 * amax, 0.95 * amax)
        at_max = math.sqrt(max(0.0, amax * amax - ar * ar))
        at = -clamp(vt / 1.5, -at_max, at_max)  # brake horizontal speed, no overshoot near zero
        a_tot = math.sqrt(ar * ar + at * at)
        out["pitch_deg"] = math.degrees(math.atan2(ar, at))
        out["throttle"] = clamp(max(0.32, a_tot / amax), 0.0, 1.0)
        if abs(vt) < 4.0:
            phase = 1
    if phase == 1:
        a1 = one / m - g
        vdes = TD_SPEED + math.sqrt(2.0 * PLAN_FRAC * max(0.5, a1) * max(0.0, alt - 2.0))
        a_cmd = g + PLAN_FRAC * max(0.5, a1) + K_V * ((-vr) - vdes)
        if alt < 25.0:
            a_cmd = g + K_V * 2.0 * ((-vr) - TD_SPEED)
        n_eng = 1
        if a_cmd > 0.98 * one / m:
            n_eng = n
        amx = n_eng * one / m
        thr = a_cmd / amx
        if thr < 0.32:
            thr = 0.32 if (-vr) > vdes or (alt < 25.0 and (-vr) > TD_SPEED) else 0.0
        out["active_engines"] = n_eng
        out["throttle"] = clamp(thr, 0.0, 1.0)
        out["pitch_deg"] = 90.0 + clamp(vt * 3.0, -25.0, 25.0)
    mem["ph"] = phase
    return out
