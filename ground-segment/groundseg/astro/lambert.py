"""Universal-variable Lambert solver (single revolution, prograde/retrograde) with Stumpff functions.
Reference: Curtis, Orbital Mechanics for Engineering Students, Alg. 5.2 (with bisection safeguard)."""
from __future__ import annotations

import math

from .ephemeris import Vec, cross, dot, norm, scale, sub


def _stumpff_c(z: float) -> float:
    if z > 1e-8:
        return (1 - math.cos(math.sqrt(z))) / z
    if z < -1e-8:
        return (math.cosh(math.sqrt(-z)) - 1) / (-z)
    return 0.5 - z / 24 + z * z / 720


def _stumpff_s(z: float) -> float:
    if z > 1e-8:
        sz = math.sqrt(z)
        return (sz - math.sin(sz)) / sz ** 3
    if z < -1e-8:
        sz = math.sqrt(-z)
        return (math.sinh(sz) - sz) / sz ** 3
    return 1 / 6 - z / 120 + z * z / 5040


class LambertError(Exception):
    pass


def lambert(r1: Vec, r2: Vec, tof_s: float, mu: float, prograde: bool = True) -> tuple[Vec, Vec]:
    """Return (v1, v2) km/s for transfer r1 -> r2 in tof_s seconds."""
    if tof_s <= 0:
        raise LambertError("tof must be positive")
    R1, R2 = norm(r1), norm(r2)
    c12 = cross(r1, r2)
    cos_dth = max(-1.0, min(1.0, dot(r1, r2) / (R1 * R2)))
    dth = math.acos(cos_dth)
    if prograde:
        if c12[2] < 0:
            dth = 2 * math.pi - dth
    elif c12[2] >= 0:
        dth = 2 * math.pi - dth
    if abs(math.sin(dth)) < 1e-10:
        raise LambertError("collinear geometry (dtheta ~ 0 or 180 deg); plane undefined")
    A = math.sin(dth) * math.sqrt(R1 * R2 / (1 - math.cos(dth)))

    def y(z: float) -> float:
        C = _stumpff_c(z)
        return R1 + R2 + A * (z * _stumpff_s(z) - 1) / math.sqrt(C)

    def F(z: float) -> float:
        yz = y(z)
        if yz < 0:
            return float("nan")
        C, S = _stumpff_c(z), _stumpff_s(z)
        return (yz / C) ** 1.5 * S + A * math.sqrt(yz) - math.sqrt(mu) * tof_s

    # bracket: lower bound where y(z) >= 0, upper bound below (2*pi)^2 for single rev
    lo = -4 * math.pi ** 2
    while y(lo) < 0:
        lo += 0.1
        if lo > 4 * math.pi ** 2:
            raise LambertError("no valid lower bound")
    hi = (2 * math.pi) ** 2 - 1e-6
    flo, fhi = F(lo), F(hi)
    if math.isnan(flo) or math.isnan(fhi) or flo * fhi > 0:
        # extend into hyperbolic regime for very short tof
        lo2 = lo
        for _ in range(200):
            lo2 -= 4.0
            if y(lo2) >= 0 and F(lo2) * fhi < 0:
                lo, flo = lo2, F(lo2)
                break
        else:
            raise LambertError("could not bracket universal variable")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        fm = F(mid)
        if math.isnan(fm):
            lo = mid
            continue
        if abs(fm) < 1e-9 * max(1.0, math.sqrt(mu) * tof_s):
            break
        if (fm < 0) == (flo < 0):
            lo, flo = mid, fm
        else:
            hi = mid
    z = mid
    yz = y(z)
    f = 1 - yz / R1
    g = A * math.sqrt(yz / mu)
    gdot = 1 - yz / R2
    v1 = scale(sub(r2, scale(r1, f)), 1 / g)
    v2 = scale(sub(scale(r2, gdot), r1), 1 / g)
    return v1, v2
