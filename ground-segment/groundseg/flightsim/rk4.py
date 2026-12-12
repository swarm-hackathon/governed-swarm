"""Local white-box twin of the server's 0.5 s polar 2D RK4 flight engine (PHYSICS_SPEC §4).

Supports `ascent` (with optional post-separation `booster_landing` of a reusable Stage 1) and
standalone `booster_landing`. Drives a `step(telem, mem)` function exactly like the onboard VM so
flight software can be iterated for $0 before metered HITL qualification.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable

from ..astro.constants import BODIES, G0, PROPELLANTS

MU_EARTH = 3.986004418e14
R_EARTH = 6_371_000.0
K_SG_EARTH = 1.7415e-4
DT = 0.5

StepFn = Callable[[dict, dict], dict]


# ----------------------------------------------------------------- vehicle
@dataclass
class Stage:
    name: str
    propellant: str
    prop_t: float
    engines: int
    thrust_per_engine_kn: float
    eps: float
    dry_t: float
    reusable: bool = False

    @property
    def isp_vac(self) -> float:
        base = PROPELLANTS[self.propellant][0]
        eps_norm = min(1.0, max(0.0, math.log(self.eps / 8.0) / math.log(15.0)))
        return base * (0.91 + 0.13 * eps_norm)

    def eta_p(self, p_amb: float) -> float:
        loss = min(0.72, max(0.0, (p_amb / 101325.0) * (0.045 + 0.0072 * self.eps)))
        return max(0.20, 1.0 - loss)


@dataclass
class Vehicle:
    stages: list[Stage]
    fairing_d: float = 0.0
    fairing_l: float = 0.0
    fairing_t: float = 0.0
    max_q_pa: float = 52_000.0
    payload_t: float = 0.0

    @classmethod
    def from_blueprint(cls, bp: dict, payload_t: float = 0.0) -> "Vehicle":
        st = [Stage(s["name"], s["propellant"], s["propellant_mass_t"], s["engine_count"],
                    s["thrust_per_engine_kn"], s["nozzle_expansion_ratio"], s["dry_mass_t"], s.get("reusable", False))
              for s in bp["stages"]]
        f = bp.get("fairing") or {}
        return cls(st, f.get("diameter_m", 0.0), f.get("length_m", 0.0), f.get("mass_t", 0.0),
                   f.get("max_q_pa", 52_000.0), payload_t)


STARTER_LIFTER = {
    "stages": [
        {"name": "Booster-S1", "propellant": "methalox", "propellant_mass_t": 410.0, "engine_count": 9,
         "thrust_per_engine_kn": 890.0, "nozzle_expansion_ratio": 16.0, "dry_mass_t": 31.62721739130435,
         "reusable": True},
        {"name": "Upper-S2", "propellant": "hydrolox", "propellant_mass_t": 110.0, "engine_count": 2,
         "thrust_per_engine_kn": 580.0, "nozzle_expansion_ratio": 78.0, "dry_mass_t": 9.988695652173911,
         "reusable": False},
    ],
    "fairing": {"diameter_m": 4.8, "length_m": 12.5, "mass_t": 1.6153846153846154, "max_q_pa": 54000.0},
}


# -------------------------------------------------------------- atmosphere
@dataclass
class Env:
    lat_deg: float = 0.2
    elevation_m: float = 22.0
    azimuth_deg: float = 90.0
    live_wind_shear_ms: float = 0.0
    target_alt_m: float = 220_000.0
    seed: int | None = None
    atm_disp: float = 1.0
    thrust_disp: float = 1.0
    wind_disp: float = 0.0

    def __post_init__(self) -> None:
        if self.seed is not None:
            rng = random.Random(self.seed)
            self.atm_disp = rng.uniform(0.985, 1.015)
            self.thrust_disp = rng.uniform(0.990, 1.010)
            self.wind_disp = rng.uniform(-1.0, 1.0)

    @property
    def v_rot(self) -> float:
        return 465.1 * math.cos(math.radians(self.lat_deg)) * math.sin(math.radians(self.azimuth_deg))

    def atmosphere(self, alt_m: float) -> tuple[float, float, float]:
        """rho, p_amb, a_sound"""
        h = max(0.0, alt_m) + max(0.0, self.elevation_m)
        top = 110_000.0
        T = max(190.0, 288.0 - 0.0055 * min(h, 12000.0))
        a = max(180.0, math.sqrt(401.8 * T))
        if h >= top:
            return 0.0, 0.0, a
        H = (1.04 if h < 12000.0 else 0.90) * 8400.0
        tau = min(1.0, max(0.0, (top - h) / 6000.0))
        f = math.exp(-h / H) * tau * self.atm_disp
        return 1.225 * f, 101325.0 * f, a

    def wind(self, alt_m: float) -> float:
        h = max(0.0, alt_m) + max(0.0, self.elevation_m)
        z = (h - 11500.0) / 4200.0
        if self.live_wind_shear_ms != 0.0:
            sign = -1.0 if self.wind_disp < -0.15 else 1.0
            fade = min(1.0, max(0.0, (110_000.0 - h) / 35000.0))
            return sign * self.live_wind_shear_ms * (0.32 + 0.68 * math.exp(-0.5 * z * z)) * fade * (
                1.0 + 0.10 * self.wind_disp)
        return self.wind_disp * 26.0 * math.exp(-0.5 * z * z)


# ------------------------------------------------------------------ result
@dataclass
class FlightResult:
    phase: str
    outcome: str
    diagnostic: str
    t: float
    apoapsis_m: float | None = None
    periapsis_m: float | None = None
    peak_q_pa: float = 0.0
    peak_g: float = 0.0
    prop_remaining_t: float = 0.0
    events: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    booster: "FlightResult | None" = None
    sep_state: dict | None = None

    @property
    def success(self) -> bool:
        return self.outcome == "success"


def orbit_elements(r: float, vr: float, vt: float, mu: float = MU_EARTH, R: float = R_EARTH):
    E = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = math.sqrt(max(0.0, 1 + 2 * E * h * h / (mu * mu)))
    if E >= 0:
        return None, None, e
    a = -mu / (2 * E)
    return a * (1 + e) - R, a * (1 - e) - R, e


# --------------------------------------------------------------- simulator
class Sim:
    def __init__(self, vehicle: Vehicle, env: Env, max_t: float = 2400.0, trace_every: float = 2.0):
        self.v = vehicle
        self.env = env
        self.max_t = max_t
        self.trace_every = trace_every

    def _thrust(self, stage: Stage, throttle: float, active: int, p_amb: float) -> tuple[float, float]:
        if throttle <= 0.0 or stage.prop_t <= 0.0:
            return 0.0, 0.0
        eta = stage.eta_p(p_amb)
        fmax = stage.engines * stage.thrust_per_engine_kn * 1000.0 * eta * self.env.thrust_disp
        F = fmax * min(1.0, max(0.32, throttle)) * (max(1, min(active, stage.engines)) / stage.engines)
        mdot = F / (stage.isp_vac * eta * G0)  # kg/s
        return F, mdot

    # ---------------------------------------------------------------- ascent
    def run_ascent(self, step: StepFn, booster_step: StepFn | None = None) -> FlightResult:
        env, veh = self.env, self.v
        stages = [Stage(**s.__dict__) for s in veh.stages]
        si = 0
        fairing = veh.fairing_t > 0
        max_q = veh.max_q_pa
        r, th, vr, vt = R_EARTH, 0.0, 0.0, env.v_rot
        t = 0.0
        mem: dict = {}
        res = FlightResult("ascent", "failure", "", 0.0)
        sep_state = None
        last_trace = -1e9
        target_alt = max(env.target_alt_m, 110_000.0 + 35_000.0)
        min_safe_peri = 145_000.0

        def mass() -> float:
            m = sum(s.dry_t + s.prop_t for s in stages[si:]) + veh.payload_t + (veh.fairing_t if fairing else 0.0)
            return m * 1000.0

        def aero(r_, vr_, vt_, pitch_rad):
            alt = r_ - R_EARTH
            rho, p, a = env.atmosphere(alt)
            vat = vt_ - env.v_rot * (r_ / R_EARTH) - env.wind(alt)
            vair = math.hypot(vr_, vat)
            M = vair / a
            Q = 0.5 * rho * vair * vair
            d = veh.fairing_d if fairing else 0.0
            A = math.pi * (max(1.0, d) / 2) ** 2 if fairing else 16.0
            f = min(12.0, max(1.5, veh.fairing_l / veh.fairing_d)) if (fairing and veh.fairing_d > 0) else 2.8
            cd = min(0.34, max(0.14, 0.34 / math.sqrt(f))) + 0.28 * math.exp(-((M - 1.05) / 0.32) ** 2)
            if M > 1.25:
                cd += 0.13 / math.sqrt(max(0.3, M * M - 0.85))
            cd *= 1.0 if fairing else 2.75
            D = 0.5 * rho * vair * vair * cd * A
            Dr, Dt = (-D * vr_ / vair, -D * vat / vair) if vair > 1e-6 else (0.0, 0.0)
            fpa = math.atan2(vr_, vat) if vair > 15.0 else math.pi / 2
            aoa = min(math.pi, abs(pitch_rad - fpa)) if vair > 40.0 else 0.0
            return Dr, Dt, Q, M, p, rho, vair, aoa, vat

        cmd = {"throttle": 1.0, "pitch_deg": 90.0}
        while t < self.max_t:
            st = stages[si]
            alt = r - R_EARTH
            m = mass()
            pitch_rad = math.radians(cmd.get("pitch_deg", 90.0))
            Dr, Dt, Q, M, p, rho, vair, aoa, vat = aero(r, vr, vt, pitch_rad)
            F_now, _ = self._thrust(st, cmd.get("throttle", 0.0), cmd.get("active_engines", st.engines), p)
            apo, peri, ecc = orbit_elements(r, vr, vt)
            telem = {
                "phase": "ascent", "body_id": "earth", "t": t, "alt_m": alt, "r_m": r,
                "body_radius_m": R_EARTH, "body_mu_m3_s2": MU_EARTH, "body_g_ms2": G0, "gravity_ms2": G0,
                "local_g_ms2": MU_EARTH / (r * r), "rot_vel_ms": env.v_rot, "escape_vel_ms": math.sqrt(2 * MU_EARTH / r),
                "target_alt_m": env.target_alt_m, "downrange_m": th * R_EARTH, "pad_error_m": th * R_EARTH,
                "v_radial_ms": vr, "v_tangential_ms": vt, "v_rel_tangential_ms": vat, "v_surface_ms": math.hypot(vr, vat),
                "v_air_ms": vair, "wind_shear_ms": env.wind(alt), "orbital_speed_ms": math.hypot(vr, vt),
                "speed_ms": math.hypot(vr, vt), "mach": M, "dyn_pressure_pa": Q, "max_q_limit_pa": max_q,
                "aoa_deg": math.degrees(aoa), "atm_pressure_pa": p, "heat_flux_wm2": 0.0,
                "g_load": 0.0, "mass_t": m / 1000.0, "stage_idx": si, "stage_fuel_t": st.prop_t,
                "engine_count": st.engines, "single_engine_thrust_kn": st.thrust_per_engine_kn * st.eta_p(p),
                "min_throttle": 0.32, "max_thrust_kn": st.engines * st.thrust_per_engine_kn * st.eta_p(p),
                "isp_eff_s": st.isp_vac * st.eta_p(p), "nozzle_eps": st.eps, "fairing_attached": fairing,
            }
            telem["g_load"] = (F_now + math.hypot(Dr, Dt)) / m / G0
            cmd = dict(step(telem, mem) or {})
            thr = float(cmd.get("throttle", 0.0))
            if 0.0 < thr < 0.32:
                thr = 0.32
            cmd["throttle"] = thr
            cmd["pitch_deg"] = max(-90.0, min(90.0, float(cmd.get("pitch_deg", 90.0))))

            # discrete events
            if cmd.get("fairing_jettison") and fairing:
                fairing = False
                if rho > 0:
                    max_q = 14_000.0
                res.events.append(f"T+{t:.1f}s fairing jettison at {alt / 1000:.1f} km")
            if cmd.get("stage_sep") and si < len(stages) - 1:
                sep_state = {"t": t, "r": r, "th": th, "vr": vr, "vt": vt, "stage": Stage(**stages[si].__dict__)}
                res.events.append(f"T+{t:.1f}s stage {si + 1} separation ({stages[si].prop_t:.1f} t left)")
                si += 1
                continue

            # SECO check (spec: success only on explicit SECO inside envelope)
            if thr < 0.01 and t > 1.0:
                if peri is not None and peri >= min_safe_peri and ecc < 0.22 and apo < 4 * target_alt:
                    res.outcome = "success"
                    res.diagnostic = f"Orbit achieved at T+{t:.1f}s: {peri / 1000:.1f} x {apo / 1000:.1f} km"
                    res.events.append(f"T+{t:.1f}s SECO")
                    break

            # RK4 integrate
            st = stages[si]
            active = int(cmd.get("active_engines", st.engines))

            def deriv(state):
                r_, th_, vr_, vt_ = state
                pr = math.radians(cmd["pitch_deg"])
                Dr_, Dt_, _, _, p_, _, _, _, _ = aero(r_, vr_, vt_, pr)
                F, _ = self._thrust(st, thr, active, p_)
                return (vr_, vt_ / r_ - env.v_rot / R_EARTH,
                        (F * math.sin(pr) + Dr_) / m - MU_EARTH / (r_ * r_) + vt_ * vt_ / r_,
                        (F * math.cos(pr) + Dt_) / m - vr_ * vt_ / r_)

            s0 = (r, th, vr, vt)
            k1 = deriv(s0)
            k2 = deriv(tuple(s0[i] + 0.5 * DT * k1[i] for i in range(4)))
            k3 = deriv(tuple(s0[i] + 0.5 * DT * k2[i] for i in range(4)))
            k4 = deriv(tuple(s0[i] + DT * k3[i] for i in range(4)))
            r, th, vr, vt = (s0[i] + DT / 6 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) for i in range(4))
            _, mdot = self._thrust(st, thr, active, p)
            st.prop_t = max(0.0, st.prop_t - mdot * DT / 1000.0)
            t += DT

            # envelope checks
            res.peak_q_pa = max(res.peak_q_pa, Q)
            res.peak_g = max(res.peak_g, telem["g_load"])
            if Q > max_q:
                res.diagnostic = f"RUD max-Q {Q:.0f} Pa > {max_q:.0f} at T+{t:.1f}s"
                break
            if Q > 5000.0 and Q * math.sin(aoa) > 0.30 * max_q:
                res.diagnostic = f"RUD aero load Q*sin(aoa)={Q * math.sin(aoa):.0f} at T+{t:.1f}s"
                break
            if telem["g_load"] > 13.0:
                res.diagnostic = f"RUD axial load {telem['g_load']:.1f} g at T+{t:.1f}s"
                break
            if r < R_EARTH and t > 5.0:
                res.diagnostic = f"Impact at T+{t:.1f}s"
                break
            if t - last_trace >= self.trace_every:
                last_trace = t
                res.trace.append({"t": t, "alt_km": alt / 1000, "vr": vr, "vt": vt, "q": Q, "pitch": cmd["pitch_deg"],
                                  "thr": thr, "stage": si, "fuel": st.prop_t, "apo_km": (apo or 0) / 1000,
                                  "peri_km": (peri or 0) / 1000, "g": telem["g_load"]})
        else:
            res.diagnostic = res.diagnostic or f"Timeout at T+{t:.1f}s"

        res.t = t
        res.apoapsis_m, res.periapsis_m, _ = orbit_elements(r, vr, vt)
        res.prop_remaining_t = sum(s.prop_t for s in stages[si:])
        res.sep_state = {k: v for k, v in (sep_state or {}).items() if k != "stage"} or None
        if booster_step is not None and sep_state is not None and sep_state["stage"].reusable and \
                sep_state["stage"].prop_t > 0.1:
            res.booster = self.run_booster(booster_step, sep_state)
        return res

    # ------------------------------------------------------- booster landing
    def run_booster(self, step: StepFn, sep: dict | None = None) -> FlightResult:
        env = self.env
        if sep is None:  # standalone stand initial state
            s1 = Stage(**self.v.stages[0].__dict__)
            s1.prop_t = s1.prop_t * 0.12
            sep = {"t": 0.0, "r": R_EARTH + 62_000.0, "th": 95_000.0 / R_EARTH, "vr": 380.0,
                   "vt": env.v_rot + 1550.0, "stage": s1}
        st: Stage = Stage(**sep["stage"].__dict__)
        r, th, vr, vt = sep["r"], sep["th"], sep["vr"], sep["vt"]
        t = 0.0
        mem: dict = {}
        res = FlightResult("booster_landing", "failure", "", 0.0)
        A = min(28.0, max(7.0, 6.5 + 0.045 * self.v.stages[0].prop_t))
        last_trace = -1e9

        def aero(r_, vr_, vt_):
            alt = r_ - R_EARTH
            rho, p, a = env.atmosphere(alt)
            vat = vt_ - env.v_rot * (r_ / R_EARTH)
            vair = math.hypot(vr_, vat)
            Q = 0.5 * rho * vair * vair
            D = Q * 1.15 * A
            return ((-D * vr_ / vair, -D * vat / vair) if vair > 1e-6 else (0.0, 0.0)), Q, p, vair, vat, a

        cmd: dict = {}
        while t < self.max_t:
            m = (st.dry_t + st.prop_t) * 1000.0
            alt = r - R_EARTH
            (Dr, Dt), Q, p, vair, vat, a = aero(r, vr, vt)
            telem = {
                "phase": "booster_landing", "body_id": "earth", "t": t, "alt_m": alt, "r_m": r,
                "body_radius_m": R_EARTH, "body_mu_m3_s2": MU_EARTH, "body_g_ms2": G0, "gravity_ms2": G0,
                "local_g_ms2": MU_EARTH / (r * r), "rot_vel_ms": env.v_rot, "downrange_m": th * R_EARTH,
                "pad_error_m": abs(th * R_EARTH), "v_radial_ms": vr, "v_tangential_ms": vt,
                "v_rel_tangential_ms": vat, "v_surface_ms": math.hypot(vr, vat), "v_air_ms": vair,
                "speed_ms": math.hypot(vr, vat), "mach": vair / a, "dyn_pressure_pa": Q, "atm_pressure_pa": p,
                "mass_t": m / 1000.0, "stage_idx": 0, "stage_fuel_t": st.prop_t, "engine_count": st.engines,
                "single_engine_thrust_kn": st.thrust_per_engine_kn * st.eta_p(p), "min_throttle": 0.32,
                "max_thrust_kn": st.engines * st.thrust_per_engine_kn * st.eta_p(p),
                "isp_eff_s": st.isp_vac * st.eta_p(p), "nozzle_eps": st.eps, "max_touchdown_speed_ms": 3.5,
                "g_load": 0.0,
            }
            cmd = dict(step(telem, mem) or {})
            thr = float(cmd.get("throttle", 0.0))
            if 0.0 < thr < 0.32:
                thr = 0.32
            pitch = max(-180.0, min(180.0, float(cmd.get("pitch_deg", 90.0))))
            active = int(cmd.get("active_engines", st.engines))

            def deriv(state):
                r_, th_, vr_, vt_ = state
                (Dr_, Dt_), _, p_, _, _, _ = aero(r_, vr_, vt_)
                F, _ = self._thrust(st, thr, active, p_)
                pr = math.radians(pitch)
                return (vr_, vt_ / r_ - env.v_rot / R_EARTH,
                        (F * math.sin(pr) + Dr_) / m - MU_EARTH / (r_ * r_) + vt_ * vt_ / r_,
                        (F * math.cos(pr) + Dt_) / m - vr_ * vt_ / r_)

            s0 = (r, th, vr, vt)
            k1 = deriv(s0)
            k2 = deriv(tuple(s0[i] + 0.5 * DT * k1[i] for i in range(4)))
            k3 = deriv(tuple(s0[i] + 0.5 * DT * k2[i] for i in range(4)))
            k4 = deriv(tuple(s0[i] + DT * k3[i] for i in range(4)))
            r, th, vr, vt = (s0[i] + DT / 6 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) for i in range(4))
            F, mdot = self._thrust(st, thr, active, p)
            st.prop_t = max(0.0, st.prop_t - mdot * DT / 1000.0)
            t += DT
            g = (F + math.hypot(Dr, Dt)) / m / G0
            res.peak_q_pa, res.peak_g = max(res.peak_q_pa, Q), max(res.peak_g, g)
            if Q > 72_000.0:
                res.diagnostic = f"Booster RUD max-Q {Q:.0f} Pa at T+{t:.1f}s"
                break
            if g > 14.5:
                res.diagnostic = f"Booster RUD load {g:.1f} g"
                break
            if t - last_trace >= self.trace_every:
                last_trace = t
                res.trace.append({"t": t, "alt_km": (r - R_EARTH) / 1000, "vr": vr, "vat": vat, "q": Q, "thr": thr,
                                  "pitch": pitch, "fuel": st.prop_t, "dr_km": th * R_EARTH / 1000})
            if r <= R_EARTH:
                vs = math.hypot(vr, vt - env.v_rot)
                dr = th * R_EARTH
                ok_site = abs(dr) <= 1500.0 or 20_000.0 <= dr <= 680_000.0
                if vs <= 3.5 and ok_site:
                    res.outcome = "success"
                    res.diagnostic = f"Touchdown {vs:.2f} m/s at downrange {dr / 1000:.1f} km"
                else:
                    res.diagnostic = f"Booster lost: touchdown {vs:.1f} m/s, downrange {dr / 1000:.1f} km"
                break
        else:
            res.diagnostic = res.diagnostic or "Booster timeout"
        res.t = t
        res.prop_remaining_t = st.prop_t
        return res
