import math

# Durable Dudes ascent GNC v3 — Starter Lifter Mk-I class (2-stage, reusable S1).
# VM subset only: no `is`, no tuples, no comprehensions, no try. Uploaded verbatim.
# Phases: vertical rise -> altitude-scheduled pitch program w/ AoA limiter (Max-Q throttle) ->
#         S1 MECO with landing reserve -> stage sep -> S2 altitude-hold insertion -> explicit SECO.

TGT_ALT = 185000.0       # insertion altitude target (m)
PERI_CUT = 160000.0      # SECO once periapsis exceeds this (min_safe_peri is 145 km)
S1_RESERVE_T = 38.0      # propellant kept in S1 for booster recovery
KICK_V = 45.0            # m/s, start pitch-over
ALT0 = 600.0             # m, pitch program start
ALT_END = 80000.0        # m, pitch program end altitude
P_END = 20.0             # deg, pitch at ALT_END
EXP = 0.5                # shape exponent of the pitch program
AOA_LIM = 6.0            # deg, max |pitch - fpa| while Q > 8 kPa
Q_LIMIT_FRAC = 0.72      # throttle back above this fraction of max_q
FAIRING_ALT = 112000.0


def orbit(telem):
    mu = telem["body_mu_m3_s2"]
    r = telem["r_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    R = telem["body_radius_m"]
    E = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = sqrt(max(0.0, 1.0 + 2.0 * E * h * h / (mu * mu)))
    if E >= 0.0:
        return {"apo": 1.0e12, "peri": 1.0e12, "e": e}
    a = -mu / (2.0 * E)
    return {"apo": a * (1.0 + e) - R, "peri": a * (1.0 - e) - R, "e": e}


def step(telem, mem):
    t = telem["t"]
    alt = telem["alt_m"]
    stage = telem["stage_idx"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    r = telem["r_m"]
    q = telem["dyn_pressure_pa"]
    qmax = telem["max_q_limit_pa"]
    orb = orbit(telem)
    out = {"throttle": 1.0, "pitch_deg": 90.0}

    if mem.get("seco", False):
        out["throttle"] = 0.0
        out["pitch_deg"] = 0.0
        return out

    # ---------------- Stage 1: altitude-scheduled pitch program with AoA limiter
    if stage == 0:
        vair_t = telem["v_rel_tangential_ms"]
        speed = sqrt(vr * vr + vair_t * vair_t)
        if alt < ALT0 or speed < KICK_V:
            pitch = 90.0
        else:
            x = clamp((alt - ALT0) / (ALT_END - ALT0), 0.0, 1.0)
            pitch = 90.0 - (90.0 - P_END) * pow(x, EXP)
            fpa = degrees(atan2(vr, max(1.0, vair_t)))
            lim = AOA_LIM if q > 8000.0 else 2.5 * AOA_LIM
            pitch = clamp(pitch, fpa - lim, fpa + lim)
        out["pitch_deg"] = clamp(pitch, 2.0, 90.0)
        thr = 1.0
        if q > Q_LIMIT_FRAC * qmax:
            thr = clamp(1.0 - (q - Q_LIMIT_FRAC * qmax) / (0.2 * qmax), 0.55, 1.0)
        if telem["g_load"] > 5.5:
            thr = min(thr, 0.75)
        out["throttle"] = thr
        if telem["stage_fuel_t"] <= S1_RESERVE_T:
            out["stage_sep"] = True
            out["throttle"] = 0.0
        return out

    # ---------------- Stage 2: altitude-hold insertion
    if telem["fairing_attached"] and alt > FAIRING_ALT:
        out["fairing_jettison"] = True

    if orb["peri"] >= PERI_CUT and orb["e"] < 0.2:
        mem["seco"] = True
        out["throttle"] = 0.0
        out["pitch_deg"] = 0.0
        return out

    mass = telem["mass_t"] * 1000.0
    f = telem["max_thrust_kn"] * 1000.0
    acc = f / max(1.0, mass)
    g = telem["local_g_ms2"]
    # desired vertical speed: converge onto TGT_ALT
    vr_des = clamp((TGT_ALT - alt) / 60.0, -120.0, 250.0)
    ar_need = g - vt * vt / r + 0.08 * (vr_des - vr)
    s = clamp(ar_need / max(0.1, acc), -0.6, 0.95)
    pitch = degrees(asin(s))
    out["pitch_deg"] = clamp(pitch, -30.0, 75.0)
    out["throttle"] = 1.0
    return out
