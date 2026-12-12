"""Lane 2: free local twin of a lunar powered descent (no atmosphere, 0.5 s control steps). $0.

    python -m swarm.lunar_twin            # dispersion sweep for the rig on the Starter upper stage
"""
import math
import random
from pathlib import Path

MU, R, G0 = 4.9048695e12, 1737400.0, 9.80665
SRC = Path(__file__).parent / "onboard" / "lunar_descent.py"
# Starter Lifter upper stage: 2 x 580 kN hydrolox, dry 9.99 t
ENGINES, ONE_KN, ISP, DRY_T = 2, 580.0, 455.0, 9.988695652173911


def load():
    ns = {"clamp": lambda x, lo, hi: max(lo, min(hi, x))}
    exec(compile(SRC.read_text(), "lunar_descent", "exec"), ns)
    return ns["step"]


def fly(step, payload_t=11.4, fuel_t=12.0, peri_alt=15000.0, apo_alt=100000.0, thrust_disp=1.0, seed=None):
    rnd = random.Random(seed)
    if seed is not None:
        thrust_disp *= 1.0 + rnd.uniform(-0.03, 0.03)
        peri_alt *= 1.0 + rnd.uniform(-0.2, 0.2)
    rp, ra = R + peri_alt, R + apo_alt
    a = (rp + ra) / 2.0
    r, vr, vt = rp, 0.0, math.sqrt(MU * (2.0 / rp - 1.0 / a))  # start at periapsis of the descent orbit
    fuel, mem, t, fuel0 = fuel_t, {}, 0.0, fuel_t
    one = ONE_KN * 1000.0 * thrust_disp
    while t < 3000.0:
        m = (DRY_T + payload_t + fuel) * 1000.0
        g = MU / (r * r)
        telem = {"alt_m": r - R, "r_m": r, "v_radial_ms": vr, "v_tangential_ms": vt, "v_rel_tangential_ms": vt,
                 "local_g_ms2": g, "mass_t": m / 1000.0, "single_engine_thrust_kn": one / 1000.0,
                 "engine_count": ENGINES, "stage_fuel_t": fuel, "body_mu_m3_s2": MU, "body_radius_m": R}
        cmd = step(telem, mem)
        thr = cmd.get("throttle", 0.0)
        n = cmd.get("active_engines", ENGINES)
        f = n * one * thr if thr > 0 and fuel > 0 else 0.0
        p = math.radians(cmd.get("pitch_deg", 90.0))
        for _ in range(5):  # 0.1 s substeps
            g = MU / (r * r)
            ar = f * math.sin(p) / m - g + vt * vt / r
            at = f * math.cos(p) / m - vr * vt / r
            vr += ar * 0.1
            vt += at * 0.1
            r += vr * 0.1
            fuel = max(0.0, fuel - f / (ISP * G0) * 0.1 / 1000.0)
            m = (DRY_T + payload_t + fuel) * 1000.0
            if r <= R:
                v = math.hypot(vr, vt)
                ok = v <= 7.5
                return {"ok": ok, "touchdown_ms": round(v, 2), "vr": round(vr, 2), "vt": round(vt, 2),
                        "fuel_used_t": round(fuel0 - fuel, 2), "fuel_left_t": round(fuel, 2), "t": round(t, 1)}
        t += 0.5
    return {"ok": False, "why": "timeout", "alt_km": round((r - R) / 1000, 2)}


def sweep(payload_t=11.4, fuel_t=12.0, seeds=20):
    step = load()
    res = [fly(step, payload_t, fuel_t, seed=s) for s in [None] + list(range(seeds))]
    ok = [x for x in res if x["ok"]]
    print("payload %.1f t, fuel %.1f t: %d/%d landed" % (payload_t, fuel_t, len(ok), len(res)))
    if ok:
        print("  worst touchdown %.2f m/s, max fuel used %.2f t" % (max(x["touchdown_ms"] for x in ok),
                                                                     max(x["fuel_used_t"] for x in ok)))
    for x in res:
        if not x["ok"]:
            print("  FAIL", x)
            break
    return res


if __name__ == "__main__":
    sweep()
