"""Earth launch azimuth solver (PHYSICS_SPEC §2). Server requires explicit `launch_azimuth_deg`
inside the spaceport corridor; it will not pick one for you."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .constants import EARTH_SHELLS, MU


@dataclass
class AzimuthSolution:
    azimuth_deg: float
    achieved_inc_deg: float
    target_inc_deg: float
    plane_change_dv_ms: float
    rotational_assist_ms: float
    in_corridor: bool


def achieved_inclination(lat_deg: float, az_deg: float) -> float:
    c = math.cos(math.radians(lat_deg)) * math.sin(math.radians(az_deg))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def plane_change_dv(inc_a: float, inc_b: float, a_km: float) -> float:
    v = math.sqrt(MU["earth"] / a_km) * 1000.0
    return 2 * v * math.sin(math.radians(abs(inc_a - inc_b)) / 2)


def solve_azimuth(lat_deg: float, min_az: float, max_az: float, target_inc_deg: float,
                  target_a_km: float = 6778.0) -> AzimuthSolution:
    """Pick the corridor azimuth minimising plane-change dv into target inclination.
    Candidates: the two analytic direct-ascent solutions (NE/SE), plus corridor edges & due east."""
    cands: list[float] = []
    clat = math.cos(math.radians(lat_deg))
    s = math.cos(math.radians(target_inc_deg)) / clat if clat > 1e-9 else 2.0
    if -1.0 <= s <= 1.0:
        a = math.degrees(math.asin(s))  # in [-90, 90]
        cands += [a % 360, (180 - a) % 360]
    cands += [min_az, max_az, 90.0]
    # fine sweep as a fallback so the result is always inside the corridor
    span = max_az - min_az
    cands += [min_az + span * k / 180 for k in range(181)]
    best: AzimuthSolution | None = None
    for az in cands:
        inside = min_az - 1e-9 <= az <= max_az + 1e-9
        if not inside:
            continue
        inc = achieved_inclination(lat_deg, az)
        dv = plane_change_dv(inc, target_inc_deg, target_a_km)
        assist = 465.1 * clat * math.sin(math.radians(az))
        sol = AzimuthSolution(round(az, 4), inc, target_inc_deg, dv, assist, True)
        # primary: min plane change; tie-break: max rotational assist
        if best is None or (round(dv, 3), -assist) < (round(best.plane_change_dv_ms, 3), -best.rotational_assist_ms):
            best = sol
    assert best is not None
    return best


def azimuth_for_node(spaceport: dict, node_id: str) -> AzimuthSolution:
    _, a_km, inc = EARTH_SHELLS.get(node_id, (400, 6778, 51.64))
    return solve_azimuth(spaceport["lat_deg"], spaceport["min_azimuth_deg"], spaceport["max_azimuth_deg"],
                         inc, a_km)
