"""Local 0.5 s polar RK4 ascent twin, built from spacerace-docs/docs_physics.md section 4.

Runs a Python-subset step(telem, mem) program against the published equations so
flight code can be swept over dispersion seeds for $0 before a paid stand run.

Run:  python3 -m swarm.twin swarm/onboard/ascent.py --azimuth 90 --payload 10 --seeds 50
"""
import argparse
import ast
import math
import random
import sys
from pathlib import Path

G0 = 9.80665
EARTH = dict(mu=3.986004418e14, R=6371000.0, rho0=1.225, p0=101325.0, H=8400.0,
             atm_top=110000.0, temp0=288.0, gamma_R=401.8, k_sg=1.7415e-4,
             jet=(11500.0, 4200.0, 26.0))
PROP_ISP = {"kerolox": 342.0, "methalox": 378.0, "hydrolox": 455.0}

# bp_starter_lifter_mk1, from the company telemetry snapshot.
STARTER = dict(
    dry_mass_t=47.443297658862875,
    fairing=dict(diameter_m=4.8, length_m=12.5, mass_t=1.6153846153846154, max_q_pa=54000.0),
    stages=[
        dict(dry_mass_t=31.62721739130435, engine_count=9, eps=16.0, propellant="methalox",
             propellant_mass_t=410.0, thrust_per_engine_kn=890.0),
        dict(dry_mass_t=9.988695652173911, engine_count=2, eps=78.0, propellant="hydrolox",
             propellant_mass_t=110.0, thrust_per_engine_kn=580.0),
    ],
)
NARO = dict(lat_deg=34.431, elevation_m=65.0, min_az=85.0, max_az=185.0)

BANNED_NODES = (ast.Lambda, ast.ClassDef, ast.Try, ast.With, ast.Global, ast.Nonlocal,
                ast.Delete, ast.Assert, ast.Yield, ast.YieldFrom, ast.Is, ast.IsNot,
                ast.ImportFrom, ast.AsyncFunctionDef, ast.Await, ast.ListComp, ast.DictComp,
                ast.SetComp, ast.GeneratorExp, ast.JoinedStr, ast.Starred)
BANNED_AUG = (ast.FloorDiv, ast.Mod, ast.Pow)
VM_BUILTINS = dict(
    abs=abs, fabs=math.fabs, sqrt=math.sqrt, sin=math.sin, cos=math.cos, tan=math.tan,
    asin=math.asin, acos=math.acos, atan=math.atan, atan2=math.atan2, hypot=math.hypot,
    exp=math.exp, log=math.log, log10=math.log10, pow=pow, floor=math.floor, ceil=math.ceil,
    round=round, radians=math.radians, degrees=math.degrees,
    clamp=lambda x, lo, hi: max(lo, min(hi, x)), min=min, max=max, sum=sum, len=len,
    int=int, float=float, bool=bool, isnan=math.isnan, isinf=math.isinf, range=range,
)


def lint(source):
    """Return a list of VM-grammar problems (empty list means OK)."""
    problems = []
    if len(source.encode()) > 24576:
        problems.append(f"source is {len(source.encode())} bytes, limit 24576")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, BANNED_NODES):
            problems.append(f"line {getattr(node, 'lineno', '?')}: {type(node).__name__} not supported")
        if isinstance(node, ast.AugAssign) and isinstance(node.op, BANNED_AUG):
            problems.append(f"line {node.lineno}: augmented {type(node.op).__name__} not supported")
        if isinstance(node, ast.Import) and any(a.name != "math" for a in node.names):
            problems.append(f"line {node.lineno}: only 'import math' is allowed")
    return problems


def load_program(source, entry="step"):
    env = {"__builtins__": dict(VM_BUILTINS, __import__=__import__)}
    exec(compile(source, "<flight_sw>", "exec"), env)
    return env[entry]


def stage_isp_vac(stage):
    eps_norm = max(0.0, min(1.0, math.log(stage["eps"] / 8.0) / math.log(15.0)))
    return PROP_ISP[stage["propellant"]] * (0.91 + 0.13 * eps_norm)


def atmosphere(alt, elev, body, atm_disp):
    h = max(0.0, alt) + max(0.0, elev)
    if h >= body["atm_top"]:
        return 0.0, 0.0, 300.0, h
    h_eff = (1.04 if h < 12000.0 else 0.90) * body["H"]
    tau = max(0.0, min(1.0, (body["atm_top"] - h) / 6000.0))
    scale = math.exp(-h / h_eff) * tau * atm_disp
    temp = max(190.0, body["temp0"] - 0.0055 * min(h, 12000.0))
    return body["rho0"] * scale, body["p0"] * scale, max(180.0, math.sqrt(body["gamma_R"] * temp)), h


def wind(h, body, live_shear, wind_disp):
    peak, width, amp = body["jet"]
    z = (h - peak) / width
    bell = math.exp(-0.5 * z * z)
    if live_shear != 0.0:
        sign = -1.0 if wind_disp < -0.15 else 1.0
        fade = max(0.0, min(1.0, (body["atm_top"] - h) / 35000.0))
        return sign * live_shear * (0.32 + 0.68 * bell) * fade * (1.0 + 0.10 * wind_disp)
    return wind_disp * amp * bell


def elements(r, vr, vt, body):
    mu, R = body["mu"], body["R"]
    energy = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    ecc = math.sqrt(max(0.0, 1.0 + 2.0 * energy * h * h / (mu * mu)))
    if energy >= 0:
        return ecc, float("inf"), -R
    a = -mu / (2.0 * energy)
    return ecc, a * (1 + ecc) - R, a * (1 - ecc) - R


def simulate(source, azimuth_deg, payload_t=0.0, bp=STARTER, port=NARO, body=EARTH,
             target_alt_m=400000.0, live_shear=0.0, seed=None, max_t=1500.0, trace=False):
    """Fly one ascent. Returns a dict with outcome, apsides, peaks and remaining fuel."""
    rng = random.Random(seed)
    if seed is None:
        atm_disp, thrust_disp, wind_disp = 1.0, 1.0, 0.0
    else:
        atm_disp = rng.uniform(0.985, 1.015)
        thrust_disp = rng.uniform(0.990, 1.010)
        wind_disp = rng.uniform(-1.0, 1.0)
    step = load_program(source)
    mem = {}
    R, mu = body["R"], body["mu"]
    v_rot = 465.1 * math.cos(math.radians(port["lat_deg"])) * math.sin(math.radians(azimuth_deg))
    fairing = bp["fairing"]
    max_q_limit = fairing["max_q_pa"]
    a_ref = math.pi * (max(1.0, fairing["diameter_m"]) / 2.0) ** 2
    fineness = max(1.5, min(12.0, fairing["length_m"] / fairing["diameter_m"]))
    cd_base = max(0.14, min(0.34, 0.34 / math.sqrt(fineness)))
    stages = bp["stages"]
    fuel = [s["propellant_mass_t"] * 1000.0 for s in stages]
    inert = (bp["dry_mass_t"] + payload_t) * 1000.0  # all dry mass incl. fairing + payload
    stage_idx, fairing_on = 0, True
    r, theta, vr, vt = R, 0.0, 0.0, v_rot
    t, dt = 0.0, 0.5
    peak_q = peak_g = 0.0
    target_alt = max(target_alt_m, body["atm_top"] + 35000.0)
    min_safe_peri = body["atm_top"] + 35000.0
    rows = []

    def env(r_, vr_, vt_, pitch, throttle, engines, mass):
        alt = r_ - R
        rho, p_amb, a_sound, h = atmosphere(alt, port["elevation_m"], body, atm_disp)
        v_air_t = vt_ - v_rot * (r_ / R) - (wind(h, body, live_shear, wind_disp) if rho > 0 else 0.0)
        v_air = math.hypot(vr_, v_air_t)
        q = 0.5 * rho * v_air * v_air
        mach = v_air / a_sound
        cd = cd_base + 0.28 * math.exp(-((mach - 1.05) / 0.32) ** 2)
        if mach > 1.25:
            cd += 0.13 / math.sqrt(max(0.3, mach * mach - 0.85))
        cd *= 1.0 if fairing_on else 2.75
        drag = q * cd * a_ref
        st = stages[stage_idx]
        loss = max(0.0, min(0.72, (p_amb / 101325.0) * (0.045 + 0.0072 * st["eps"])))
        eta = max(0.20, 1.0 - loss)
        f_max = st["engine_count"] * st["thrust_per_engine_kn"] * 1000.0 * eta * thrust_disp
        isp_eff = stage_isp_vac(st) * eta
        thrust = 0.0
        if throttle > 0.0 and fuel[stage_idx] > 0.0:
            thrust = f_max * max(0.32, min(1.0, throttle)) * (engines / st["engine_count"])
        mdot = thrust / (isp_eff * G0)
        dr_ = dt_ = 0.0
        if v_air > 1e-6:
            dr_, dt_ = -drag * vr_ / v_air, -drag * v_air_t / v_air
        pr = math.radians(pitch)
        ar = (thrust * math.sin(pr) + dr_) / mass - mu / (r_ * r_) + vt_ * vt_ / r_
        at = (thrust * math.cos(pr) + dt_) / mass - (vr_ * vt_) / r_
        return dict(alt=alt, rho=rho, p_amb=p_amb, v_air=v_air, v_air_t=v_air_t, q=q, mach=mach,
                    thrust=thrust, mdot=mdot, f_max=f_max, isp_eff=isp_eff, ar=ar, at=at,
                    load_g=math.hypot(thrust * math.sin(pr) + dr_, thrust * math.cos(pr) + dt_) / mass / G0)

    def result(outcome, why=""):
        ecc, apo, peri = elements(r, vr, vt, body)
        return dict(outcome=outcome, why=why, t=t, apo_km=apo / 1000.0, peri_km=peri / 1000.0, ecc=ecc,
                    peak_q_kpa=peak_q / 1000.0, peak_g=peak_g, fuel_left_t=[f / 1000.0 for f in fuel],
                    stage=stage_idx, alt_km=(r - R) / 1000.0, seed=seed, rows=rows)

    while t < max_t:
        mass = inert + sum(fuel[stage_idx:]) + sum(s["dry_mass_t"] * 0 for s in stages)
        st = stages[stage_idx]
        e0 = env(r, vr, vt, 90.0, 0.0, st["engine_count"], mass)
        v_surf_t = vt - v_rot * (r / R)
        telem = dict(
            phase="ascent", body_id="earth", t=t, alt_m=r - R, r_m=r, body_radius_m=R,
            body_mu_m3_s2=mu, body_g_ms2=G0, gravity_ms2=G0, local_g_ms2=mu / (r * r),
            rot_vel_ms=v_rot, escape_vel_ms=math.sqrt(2 * mu / r), target_alt_m=target_alt_m,
            downrange_m=theta * R, v_radial_ms=vr, v_tangential_ms=vt, v_rel_tangential_ms=v_surf_t,
            v_surface_ms=math.hypot(vr, v_surf_t), v_air_ms=e0["v_air"], wind_shear_ms=live_shear,
            orbital_speed_ms=math.hypot(vr, vt), speed_ms=math.hypot(vr, vt), mach=e0["mach"],
            dyn_pressure_pa=e0["q"], max_q_limit_pa=max_q_limit, atm_pressure_pa=e0["p_amb"],
            g_load=0.0, mass_t=mass / 1000.0, stage_idx=stage_idx, stage_fuel_t=fuel[stage_idx] / 1000.0,
            engine_count=st["engine_count"], single_engine_thrust_kn=e0["f_max"] / st["engine_count"] / 1000.0,
            min_throttle=0.32, max_thrust_kn=e0["f_max"] / 1000.0, isp_eff_s=e0["isp_eff"],
            nozzle_eps=st["eps"], fairing_attached=fairing_on,
        )
        cmd = step(telem, mem) or {}
        throttle = float(cmd.get("throttle", 0.0))
        pitch = max(-90.0, min(90.0, float(cmd.get("pitch_deg", 90.0))))
        engines = int(cmd.get("active_engines", st["engine_count"]))
        if cmd.get("fairing_jettison") and fairing_on:
            fairing_on = False
            inert -= fairing["mass_t"] * 1000.0
            if e0["rho"] > 0:
                max_q_limit = 14000.0
        if cmd.get("stage_sep") and stage_idx + 1 < len(stages):
            inert -= st["dry_mass_t"] * 1000.0
            fuel[stage_idx] = 0.0
            stage_idx += 1
            t += dt
            continue
        if throttle < 0.01:
            ecc, apo, peri = elements(r, vr, vt, body)
            if peri >= min_safe_peri and ecc < 0.22 and apo < 4 * target_alt:
                return result("success")
        e = env(r, vr, vt, pitch, throttle, engines, mass)
        peak_q, peak_g = max(peak_q, e["q"]), max(peak_g, e["load_g"])
        if e["q"] > max_q_limit:
            return result("rud", f"max-Q {e['q'] / 1000:.1f} kPa")
        if e["v_air"] > 40.0 and e["q"] > 5000.0:
            fpa = math.atan2(vr, e["v_air_t"]) if e["v_air"] > 15.0 else math.pi / 2
            aoa = min(math.pi, abs(math.radians(pitch) - fpa))
            if e["q"] * math.sin(aoa) > 0.30 * max_q_limit:
                return result("rud", f"Q*sin(aoa) at aoa {math.degrees(aoa):.1f} deg")
        if e["load_g"] > 13.0:
            return result("rud", f"{e['load_g']:.1f} g")

        def deriv(s):
            r_, th_, vr_, vt_, m_ = s
            d = env(r_, vr_, vt_, pitch, throttle, engines, m_)
            return (vr_, vt_ / r_ - v_rot / R, d["ar"], d["at"], -d["mdot"])

        s0 = (r, theta, vr, vt, mass)
        k1 = deriv(s0)
        k2 = deriv(tuple(a + 0.5 * dt * b for a, b in zip(s0, k1)))
        k3 = deriv(tuple(a + 0.5 * dt * b for a, b in zip(s0, k2)))
        k4 = deriv(tuple(a + dt * b for a, b in zip(s0, k3)))
        r, theta, vr, vt, m_new = (a + dt / 6.0 * (b + 2 * c + 2 * d + e_)
                                   for a, b, c, d, e_ in zip(s0, k1, k2, k3, k4))
        fuel[stage_idx] = max(0.0, fuel[stage_idx] - (mass - m_new))
        t += dt
        if trace and int(t * 2) % 20 == 0:
            rows.append((t, (r - R) / 1000, vr, vt, pitch, throttle, e["q"] / 1000, stage_idx, fuel[stage_idx] / 1000))
        if r < R - 1.0:
            return result("rud", "ground impact")
    return result("timeout")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("program")
    ap.add_argument("--azimuth", type=float, default=131.2)
    ap.add_argument("--payload", type=float, default=0.0)
    ap.add_argument("--seeds", type=int, default=0)
    ap.add_argument("--shear", type=float, default=0.0)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    source = Path(args.program).read_text()
    problems = lint(source)
    if problems:
        print("LINT FAIL:\n  " + "\n  ".join(problems))
        sys.exit(1)
    print("lint OK")
    res = simulate(source, args.azimuth, args.payload, live_shear=args.shear, trace=args.trace)
    for row in res.pop("rows"):
        print("  t=%6.1f alt=%7.1fkm vr=%7.1f vt=%7.1f pitch=%6.1f thr=%.2f q=%5.1fkPa st=%d fuel=%6.1ft" % row)
    print("nominal:", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in res.items()})
    if args.seeds:
        ok, worst = 0, None
        for seed in range(1, args.seeds + 1):
            for shear in (0.0, 12.0, 25.0):
                out = simulate(source, args.azimuth, args.payload, live_shear=shear, seed=seed)
                out.pop("rows")
                if out["outcome"] == "success":
                    ok += 1
                    if worst is None or out["fuel_left_t"][1] < worst["fuel_left_t"][1]:
                        worst = out
                else:
                    print("  FAIL seed", seed, "shear", shear, out["outcome"], out["why"],
                          "apo %.0f peri %.0f" % (out["apo_km"], out["peri_km"]))
        print(f"sweep: {ok}/{args.seeds * 3} success")
        if worst:
            print("  least S2 fuel left: %.1f t (peri %.0f km, apo %.0f km, peak q %.1f kPa, %.1f g)" % (
                worst["fuel_left_t"][1], worst["peri_km"], worst["apo_km"], worst["peak_q_kpa"], worst["peak_g"]))


if __name__ == "__main__":
    main()
