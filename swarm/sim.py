"""Free local twin of the 0.5 s RK4 ascent in /docs/physics, to tune flight code before paying $2,000."""
import math
from swarm.state import RUNS

MU, RE, G0, ATM_TOP = 3.986004418e14, 6371000.0, 9.80665, 110000.0
ONBOARD = (RUNS.parent / "swarm" / "onboard" / "ascent.py")
# Starter Lifter Mk-I: (propellant t, stage dry t, thrust kN, vacuum Isp s, nozzle eps)
STAGES = [(410.0, 31.627, 9 * 890.0, 356.56, 16.0), (110.0, 9.989, 2 * 580.0, 463.79, 78.0)]
DRY_TOTAL, FAIRING_T = 47.443, 1.615
DEFAULTS = {"PITCH_END_ALT": 70000.0, "PITCH_END_DEG": 20.0, "PITCH_SHAPE": 0.5,
            "TARGET_ALT": 200000.0, "SECO_PERI": 165000.0}


def source(params):
    head = "".join("%s = %r\n" % kv for kv in sorted(params.items()))
    body = ONBOARD.read_text()
    return body.replace("import math\n", "import math\n" + head, 1)


def simulate(params, lat=0.2, az=87.5, elev=22.0, wind=0.0):  # earth_pacific_sea_beta -> leo_equatorial
    ns = {"clamp": lambda x, lo, hi: max(lo, min(hi, x))}
    exec(compile(source(params), "ascent", "exec"), ns)
    v_rot = 465.1 * math.cos(math.radians(lat)) * math.sin(math.radians(az))
    r, th, vr, vt, t, mem = RE, 0.0, 0.0, v_rot, 0.0, {}
    stage, fuel, fairing = 0, STAGES[0][0], True
    max_q = max_g = 0.0
    while t < 900:
        prop, dry, fvac, isp, eps = STAGES[stage]
        mass = DRY_TOTAL + fuel + (STAGES[1][0] if stage == 0 else -STAGES[0][1]) - (0 if fairing else FAIRING_T)
        alt = r - RE
        h_asl = max(0.0, alt) + elev
        decay = 0.0
        if h_asl < ATM_TOP:
            hs = 8400 * (1.04 if h_asl < 12000 else 0.90)
            decay = math.exp(-h_asl / hs) * max(0.0, min(1.0, (ATM_TOP - h_asl) / 6000))
        rho = 1.225 * decay
        loss = min(0.72, max(0.0, decay * (0.045 + 0.0072 * eps)))
        eta = max(0.2, 1 - loss)
        fmax = fvac * eta
        cmd = ns["step"]({"alt_m": alt, "r_m": r, "v_radial_ms": vr, "v_tangential_ms": vt,
                          "body_mu_m3_s2": MU, "body_radius_m": RE, "mass_t": mass, "max_thrust_kn": fmax,
                          "stage_idx": stage, "stage_fuel_t": fuel, "fairing_attached": fairing}, mem)
        if cmd.get("fairing_jettison"):
            fairing = False
        if cmd.get("stage_sep") and stage == 0:
            stage, fuel = 1, STAGES[1][0]
            continue
        thr = cmd["throttle"]
        energy = 0.5 * (vr * vr + vt * vt) - MU / r
        ecc = math.sqrt(max(0.0, 1 + 2 * energy * (r * vt) ** 2 / MU ** 2))
        sma = -MU / (2 * energy) if energy < 0 else 0
        peri, apo = sma * (1 - ecc) - RE, sma * (1 + ecc) - RE
        if thr < 0.01 and energy < 0 and peri >= 145000 and ecc < 0.22:
            return {"ok": True, "t": t, "peri_km": peri / 1000, "apo_km": apo / 1000, "ecc": ecc,
                    "s2_fuel_t": fuel, "max_q": max_q, "max_g": max_g}
        force = fmax * 1000 * max(0.32, min(1.0, thr)) if thr > 0 and fuel > 0 else 0.0
        pitch = math.radians(cmd["pitch_deg"])
        cd_area = None

        def deriv(s):
            rr, _, a, b = s
            air_t = b - v_rot * (rr / RE) - wind
            v_air = math.hypot(a, air_t)
            mach = v_air / max(180.0, math.sqrt(401.8 * max(190.0, 288 - 0.0055 * min(h_asl, 12000))))
            f = min(12.0, max(1.5, 12.5 / 4.8))
            cd = min(0.34, max(0.14, 0.34 / math.sqrt(f))) + 0.28 * math.exp(-((mach - 1.05) / 0.32) ** 2)
            if mach > 1.25:
                cd += 0.13 / math.sqrt(max(0.3, mach * mach - 0.85))
            drag = 0.5 * rho * v_air ** 2 * cd * (1 if fairing else 2.75) * math.pi * 2.4 ** 2
            dr_ = -drag * a / v_air if v_air > 0 else 0
            dt_ = -drag * air_t / v_air if v_air > 0 else 0
            m = mass * 1000
            return (a, b / rr - v_rot / RE,
                    (force * math.sin(pitch) + dr_) / m - MU / rr ** 2 + b * b / rr,
                    (force * math.cos(pitch) + dt_) / m - a * b / rr)

        s = (r, th, vr, vt)
        k1 = deriv(s)
        k2 = deriv(tuple(x + 0.25 * k for x, k in zip(s, k1)))
        k3 = deriv(tuple(x + 0.25 * k for x, k in zip(s, k2)))
        k4 = deriv(tuple(x + 0.5 * k for x, k in zip(s, k3)))
        r, th, vr, vt = (x + 0.5 / 6 * (a + 2 * b + 2 * c + d) for x, a, b, c, d in zip(s, k1, k2, k3, k4))
        q = 0.5 * rho * math.hypot(vr, vt - v_rot * r / RE - wind) ** 2
        max_q, max_g = max(max_q, q), max(max_g, force / (mass * 1000) / G0)
        fuel = max(0.0, fuel - force / (isp * eta * G0) * 0.5 / 1000)
        t += 0.5
        fail = "crash" if r < RE - 1 else "max_q" if q > 54000 else "fuel_out" if stage == 1 and fuel <= 0 else None
        if fail:
            return {"ok": False, "why": fail, "t": t, "alt_km": (r - RE) / 1000, "vt": vt, "max_q": max_q}
    return {"ok": False, "why": "timeout", "t": t, "alt_km": (r - RE) / 1000, "vt": vt, "max_q": max_q}


def sweep():
    """Most upper-stage fuel left, with max-Q margin and also surviving 15 m/s of wind either way."""
    best = None
    for end_alt in (50000.0, 70000.0, 90000.0, 110000.0):
        for end_deg in (10.0, 20.0, 30.0, 40.0):
            for shape in (0.4, 0.5, 0.65, 0.8):
                p = dict(DEFAULTS, PITCH_END_ALT=end_alt, PITCH_END_DEG=end_deg, PITCH_SHAPE=shape)
                out = simulate(p)
                if not out["ok"] or out["max_q"] > 40000:
                    continue
                if not all(simulate(p, wind=w)["ok"] for w in (-15.0, 15.0)):
                    continue
                if best is None or out["s2_fuel_t"] > best[1]["s2_fuel_t"]:
                    best = (p, out)
    return best
