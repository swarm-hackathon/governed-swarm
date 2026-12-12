"""Patched-conic transfer planner + porkchop search for explicit `tof_hours` (server has no solver).

Cases:
  same primary          : Lambert node->node in primary frame (e.g. leo_return -> geo_ring)
  child body of primary : Lambert to/from the child's centre, Oberth capture/escape at the child
                          (e.g. leo_equatorial -> llo_depot, llo_depot -> leo_return)
  sibling bodies        : heliocentric (or common-ancestor) Lambert between the two bodies,
                          Oberth escape + capture at each end (e.g. leo_return -> low_mars_orbit)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .constants import BODIES, MU, SIM_HOURS_PER_TICK
from .ephemeris import Ephemeris, norm, sub
from .lambert import LambertError, lambert

# Hierarchy of gravitational primaries
PARENT_OF = {"moon": "earth", "earth": "sun", "mars": "sun", "venus": "sun", "mercury": "sun",
             "jupiter": "sun", "jupiter_io": "jupiter", "jupiter_europa": "jupiter",
             "jupiter_ganymede": "jupiter", "jupiter_callisto": "jupiter"}


def chain(body: str) -> list[str]:
    out = [body]
    while out[-1] != "sun":
        out.append(PARENT_OF.get(out[-1], "sun"))
    return out


def oberth_dv(v_inf: float, mu: float | None, r_p: float) -> float:
    """Burn from circular orbit radius r_p to hyperbolic excess v_inf (or the reverse for capture)."""
    if not mu or r_p <= 0:
        return v_inf
    v_circ = math.sqrt(mu / r_p)
    return math.sqrt(v_inf ** 2 + 2 * mu / r_p) - v_circ


@dataclass
class TransferSolution:
    from_node: str
    to_node: str
    depart_tick: int
    tof_hours: float
    dv_depart_ms: float
    dv_arrive_ms: float
    case: str
    notes: list[str] = field(default_factory=list)

    @property
    def dv_total_ms(self) -> float:
        return self.dv_depart_ms + self.dv_arrive_ms

    @property
    def arrive_tick(self) -> float:
        return self.depart_tick + self.tof_hours / SIM_HOURS_PER_TICK


class TransferPlanner:
    def __init__(self, eph: Ephemeris):
        self.eph = eph

    # ---------------------------------------------------------- geometry
    def primary(self, node_id: str) -> str:
        n = self.eph.nodes.get(node_id)
        if n is None:
            return "earth"
        p = self.eph.node_parent_body(node_id)
        if p == "sun" and n.get("body_id") not in (None, "sun"):
            return n["body_id"]  # e.g. venus_orbit
        return p

    def park_radius(self, node_id: str, primary: str) -> float:
        el = self.eph.elements.get(node_id)
        n = self.eph.nodes.get(node_id, {})
        if el is not None and el.parent == primary and n.get("kind") == "orbital":
            return el.a_km
        if primary in BODIES:
            return BODIES[primary][1] + BODIES[primary][3]
        return n.get("radius_km", 0.0) or 0.0

    def is_surface(self, node_id: str) -> bool:
        n = self.eph.nodes.get(node_id)
        return n is None or n.get("kind") == "surface"

    def ascent_dv(self, node_id: str, primary: str) -> float:
        """Rough surface->parking dv (km/s) for off-Earth surface departures/landings."""
        if primary not in BODIES or primary not in MU:
            return 0.0
        r = BODIES[primary][1] + BODIES[primary][3]
        return math.sqrt(MU[primary] / r) * (1.15 if BODIES[primary][2] > 0 else 1.05)

    # -------------------------------------------------------------- core
    def evaluate(self, from_node: str, to_node: str, depart_tick: float, tof_hours: float) -> TransferSolution:
        e = self.eph
        t0 = depart_tick * SIM_HOURS_PER_TICK
        t1 = t0 + tof_hours
        tof_s = tof_hours * 3600.0
        pa, pb = self.primary(from_node), self.primary(to_node)
        ca, cb = chain(pa), chain(pb)
        notes: list[str] = []

        if pa == pb:
            mu = MU.get(pa)
            if mu is None:
                raise LambertError(f"no mu for {pa}")
            r1, v_dep = e.node_state_rel(from_node, pa, t0)
            r2, v_arr = e.node_state_rel(to_node, pa, t1)
            v1, v2 = lambert(r1, r2, tof_s, mu)
            d1, d2 = norm(sub(v1, v_dep)), norm(sub(v_arr, v2))
            return TransferSolution(from_node, to_node, int(depart_tick), tof_hours, d1 * 1e3, d2 * 1e3, "same_primary")

        if pb in ca[1:] or pa in cb[1:]:
            outward = pa in cb[1:]  # target body orbits departure primary
            big = pa if outward else pb
            small = pb if outward else pa
            mu_big = MU[big]
            # child body may be nested (e.g. moon inside earth inside sun); use the direct child of big
            child = (cb if outward else ca)[(cb if outward else ca).index(big) - 1]
            if outward:
                r1, v_dep = e.node_state_rel(from_node, big, t0)
                r2, v_child = e.body_state(child, t1)[0], e.body_state(child, t1)[1]
                bp, bv = e.body_state(big, t1)
                r2, v_child = sub(r2, bp), sub(v_child, bv)
                v1, v2 = lambert(r1, r2, tof_s, mu_big)
                d1 = norm(sub(v1, v_dep))
                v_inf = norm(sub(v2, v_child))
                d2 = oberth_dv(v_inf, MU.get(small), self.park_radius(to_node, small))
                if self.is_surface(to_node):
                    d2 += self.ascent_dv(to_node, small)
                    notes.append("includes powered-descent estimate")
            else:
                bp0, bv0 = e.body_state(big, t0)
                cp, cv = e.body_state(child, t0)
                r1, v_child = sub(cp, bp0), sub(cv, bv0)
                r2, v_arr = e.node_state_rel(to_node, big, t1)
                v1, v2 = lambert(r1, r2, tof_s, mu_big)
                v_inf = norm(sub(v1, v_child))
                d1 = oberth_dv(v_inf, MU.get(small), self.park_radius(from_node, small))
                if self.is_surface(from_node):
                    d1 += self.ascent_dv(from_node, small)
                    notes.append("includes ascent estimate")
                d2 = norm(sub(v_arr, v2))
            return TransferSolution(from_node, to_node, int(depart_tick), tof_hours, d1 * 1e3, d2 * 1e3,
                                    "child_body", notes)

        # siblings under a common ancestor
        common = next(b for b in ca if b in cb)
        ba = ca[ca.index(common) - 1]
        bb = cb[cb.index(common) - 1]
        mu_c = MU[common]
        cp0, cv0 = e.body_state(common, t0)
        cp1, cv1 = e.body_state(common, t1)
        pa0, va0 = e.body_state(ba, t0)
        pb1, vb1 = e.body_state(bb, t1)
        r1, vA = sub(pa0, cp0), sub(va0, cv0)
        r2, vB = sub(pb1, cp1), sub(vb1, cv1)
        v1, v2 = lambert(r1, r2, tof_s, mu_c)
        vinf1, vinf2 = norm(sub(v1, vA)), norm(sub(v2, vB))
        d1 = oberth_dv(vinf1, MU.get(ba), self.park_radius(from_node, ba) if pa == ba else
                       BODIES.get(ba, (0, 0, 0, 0))[1] + BODIES.get(ba, (0, 0, 0, 300))[3])
        d2 = oberth_dv(vinf2, MU.get(bb), self.park_radius(to_node, bb) if pb == bb else
                       BODIES.get(bb, (0, 0, 0, 0))[1] + BODIES.get(bb, (0, 0, 0, 300))[3])
        if pa != ba:
            notes.append(f"departure nested in {pa}; escape from {pa} not modelled")
        if pb != bb:
            notes.append(f"arrival nested in {pb}; capture at {pb} not modelled")
        if self.is_surface(from_node) and pa in MU:
            d1 += self.ascent_dv(from_node, pa)
        if self.is_surface(to_node) and pb in MU:
            d2 += self.ascent_dv(to_node, pb)
        return TransferSolution(from_node, to_node, int(depart_tick), tof_hours, d1 * 1e3, d2 * 1e3,
                                "siblings", notes)

    def default_tof_range(self, from_node: str, to_node: str) -> tuple[float, float]:
        pa, pb = self.primary(from_node), self.primary(to_node)
        if pa == pb:
            if pa == "sun":
                return 24.0 * 30, 24.0 * 900
            ra, rb = self.park_radius(from_node, pa), self.park_radius(to_node, pb)
            mu = MU.get(pa, MU["earth"])
            th = math.pi * math.sqrt(((ra + rb) / 2) ** 3 / mu) / 3600.0
            return max(1.0, 0.3 * th), max(2.0, 3.0 * th)
        ca, cb = chain(pa), chain(pb)
        if pb in ca[1:] or pa in cb[1:]:
            big = pa if pa in cb[1:] else pb
            if big == "earth":
                return 40.0, 360.0
            if big == "jupiter":
                return 24.0, 24.0 * 40
            if big == "sun":
                return 24.0 * 30, 24.0 * 900
            return 10.0, 500.0
        common = next(b for b in ca if b in cb)
        return (24.0 * 40, 24.0 * 1200) if common == "sun" else (24.0, 24.0 * 30)

    def porkchop(self, from_node: str, to_node: str, depart_tick: int, *, depart_window_ticks: int = 0,
                 depart_step: int = 1, tof_range: tuple[float, float] | None = None, n_tof: int = 120,
                 max_dv_ms: float | None = None) -> list[TransferSolution]:
        """Grid search departure ticks x TOF. Returns solutions sorted by total dv."""
        lo, hi = tof_range or self.default_tof_range(from_node, to_node)
        tofs = [lo * (hi / lo) ** (k / (n_tof - 1)) for k in range(n_tof)]
        out: list[TransferSolution] = []
        for dt in range(0, depart_window_ticks + 1, max(1, depart_step)):
            for tof in tofs:
                try:
                    s = self.evaluate(from_node, to_node, depart_tick + dt, tof)
                except (LambertError, ZeroDivisionError, ValueError, KeyError):
                    continue
                if math.isfinite(s.dv_total_ms) and (max_dv_ms is None or s.dv_total_ms <= max_dv_ms):
                    out.append(s)
        out.sort(key=lambda s: s.dv_total_ms)
        return out

    def best(self, from_node: str, to_node: str, depart_tick: int, **kw) -> TransferSolution | None:
        sols = self.porkchop(from_node, to_node, depart_tick, **kw)
        if not sols:
            return None
        b = sols[0]
        # local refinement on tof (golden section)
        lo, hi = b.tof_hours * 0.9, b.tof_hours * 1.1
        f = lambda t: self._safe_dv(from_node, to_node, b.depart_tick, t)
        g = (math.sqrt(5) - 1) / 2
        x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
        f1, f2 = f(x1), f(x2)
        for _ in range(40):
            if f1 < f2:
                hi, x2, f2 = x2, x1, f1
                x1 = hi - g * (hi - lo)
                f1 = f(x1)
            else:
                lo, x1, f1 = x1, x2, f2
                x2 = lo + g * (hi - lo)
                f2 = f(x2)
        t = 0.5 * (lo + hi)
        try:
            r = self.evaluate(from_node, to_node, b.depart_tick, t)
            return r if r.dv_total_ms <= b.dv_total_ms else b
        except (LambertError, ZeroDivisionError, ValueError):
            return b

    def _safe_dv(self, a: str, b: str, tick: int, tof: float) -> float:
        try:
            return self.evaluate(a, b, tick, tof).dv_total_ms
        except (LambertError, ZeroDivisionError, ValueError):
            return float("inf")


def hohmann_dv(mu: float, r1: float, r2: float) -> tuple[float, float, float]:
    """(dv1, dv2, tof_s) for coplanar circular Hohmann; km, km/s."""
    a = (r1 + r2) / 2
    dv1 = abs(math.sqrt(mu / r1) * (math.sqrt(2 * r2 / (r1 + r2)) - 1))
    dv2 = abs(math.sqrt(mu / r2) * (1 - math.sqrt(2 * r1 / (r1 + r2))))
    return dv1, dv2, math.pi * math.sqrt(a ** 3 / mu)
