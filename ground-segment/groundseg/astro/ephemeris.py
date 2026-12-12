"""J2000 hierarchical Keplerian ephemeris reproducing the server's node positions.

Internal frame: heliocentric ecliptic (x, y, z) km and km/s.
Server `state_vector.pos_km` uses a Y-up convention: server = (x, z, -y).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

from .constants import AU_KM, IMPLICIT_ORBITS, LAGRANGE, MU, SIM_HOURS_PER_TICK

Vec = tuple[float, float, float]


def add(a: Vec, b: Vec) -> Vec: return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def sub(a: Vec, b: Vec) -> Vec: return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def scale(a: Vec, k: float) -> Vec: return (a[0] * k, a[1] * k, a[2] * k)
def dot(a: Vec, b: Vec) -> float: return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def norm(a: Vec) -> float: return math.sqrt(dot(a, a))
def cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def to_server(v: Vec) -> Vec: return (v[0], v[2], -v[1])
def from_server(v: Iterable[float]) -> Vec:
    x, y, z = v
    return (x, -z, y)


def rotate_z(v: Vec, deg: float) -> Vec:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return (c * v[0] - s * v[1], s * v[0] + c * v[1], v[2])


def rotate_about(v: Vec, axis: Vec, deg: float) -> Vec:
    """Rodrigues rotation."""
    k = scale(axis, 1.0 / norm(axis))
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    return add(add(scale(v, c), scale(cross(k, v), s)), scale(k, dot(k, v) * (1 - c)))


def solve_kepler(M: float, e: float) -> float:
    M = math.fmod(M, 2 * math.pi)
    E = M if e < 0.8 else math.pi
    for _ in range(100):
        d = (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
        E -= d
        if abs(d) < 1e-14:
            break
    return E


@dataclass(frozen=True)
class Elements:
    parent: str
    a_km: float
    e: float
    inc_deg: float
    raan_deg: float
    argp_deg: float
    m0_deg: float
    period_h: float

    @classmethod
    def from_catalog(cls, oe: dict) -> "Elements":
        parent = oe["parent"]
        a = oe["a"] * (AU_KM if parent == "sun" else 1.0)
        return cls(parent, a, oe["e"], oe["inc_deg"], oe["lon_asc_node_deg"], oe["arg_periapsis_deg"],
                   oe["mean_anomaly_0_deg"], oe["period_hours"])

    def state(self, sim_hours: float) -> tuple[Vec, Vec]:
        """Position (km) & velocity (km/s) relative to parent, ecliptic frame.
        Position phase uses the catalog period; velocity uses sqrt(mu/a^3) like the server."""
        if self.period_h <= 0:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        e, a = self.e, self.a_km
        mu = MU.get(self.parent)
        n = math.sqrt(mu / a ** 3) if mu else 2 * math.pi / (self.period_h * 3600.0)
        M = math.radians(self.m0_deg) + 2 * math.pi * (sim_hours / self.period_h)
        E = solve_kepler(M, e)
        cE, sE = math.cos(E), math.sin(E)
        b = a * math.sqrt(1 - e * e)
        xp, yp = a * (cE - e), b * sE
        Edot = n / (1 - e * cE)
        vxp, vyp = -a * sE * Edot, b * cE * Edot
        i, O, w = map(math.radians, (self.inc_deg, self.raan_deg, self.argp_deg))
        cO, sO, ci, si, cw, sw = math.cos(O), math.sin(O), math.cos(i), math.sin(i), math.cos(w), math.sin(w)
        r11, r12 = cO * cw - sO * sw * ci, -cO * sw - sO * cw * ci
        r21, r22 = sO * cw + cO * sw * ci, -sO * sw + cO * cw * ci
        r31, r32 = sw * si, cw * si
        pos = (r11 * xp + r12 * yp, r21 * xp + r22 * yp, r31 * xp + r32 * yp)
        vel = (r11 * vxp + r12 * vyp, r21 * vxp + r22 * vyp, r31 * vxp + r32 * vyp)
        return pos, vel


class Ephemeris:
    def __init__(self, catalog: dict):
        self.nodes: dict[str, dict] = {n["id"]: n for n in catalog["nodes"]}
        self.spaceports: dict[str, dict] = {s["id"]: s for s in catalog.get("earth_spaceports", [])}
        self.elements: dict[str, Elements] = {}
        for nid, n in self.nodes.items():
            if n.get("orbital_elements"):
                self.elements[nid] = Elements.from_catalog(n["orbital_elements"])
        self.bodies: dict[str, Elements] = {
            k: Elements.from_catalog(v) for k, v in IMPLICIT_ORBITS.items()
        }
        # mars & sun-orbiting minor bodies are defined by their own surface/asteroid nodes
        for body in ("mars", "venus", "mercury"):
            if body in self.elements:
                self.bodies[body] = self.elements[body]

    # ------------------------------------------------------------- bodies
    def body_state(self, body: str, sim_hours: float) -> tuple[Vec, Vec]:
        """Heliocentric state of a primary body / frame origin."""
        if body == "sun":
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        if body in LAGRANGE:
            ref, k, rot = LAGRANGE[body]
            if ref == "moon":
                ep, ev = self.body_state("earth", sim_hours)
                mp, mv = self.bodies["moon"].state(sim_hours)
                h = cross(mp, mv)
                p, v = scale(mp, k), scale(mv, k)
                if rot:
                    p, v = rotate_about(p, h, rot), rotate_about(v, h, rot)
                return add(ep, p), add(ev, v)
            ep, ev = self.body_state("earth", sim_hours)
            return add(ep, scale(ep, k)), add(ev, scale(ev, k))
        el = self.bodies.get(body)
        if el is None:
            el = self.elements.get(body)
        if el is None:
            raise KeyError(f"unknown body/frame {body}")
        p, v = el.state(sim_hours)
        if el.parent == body or el.parent == "sun":
            pp, pv = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        else:
            pp, pv = self.body_state(el.parent, sim_hours)
        return add(pp, p), add(pv, v)

    # -------------------------------------------------------------- nodes
    def node_parent_body(self, node_id: str) -> str:
        """Gravitational primary the node orbits / sits on."""
        if node_id.startswith("earth_") and node_id in self.spaceports:
            return "earth"
        n = self.nodes[node_id]
        oe = n.get("orbital_elements") or {}
        parent = oe.get("parent", n.get("body_id"))
        if n["kind"] == "surface" or parent == n["id"]:
            return n["body_id"]
        if parent.startswith("earth_moon_l") or parent.startswith("sun_earth_l"):
            return "earth" if parent.startswith("earth_moon") else "sun"
        if parent == "sun" and n["kind"] == "asteroid":
            return n["body_id"]  # the node *is* the body
        return parent

    def node_state(self, node_id: str, sim_hours: float) -> tuple[Vec, Vec]:
        """Heliocentric ecliptic state of any catalog node."""
        n = self.nodes.get(node_id)
        if n is None and node_id in self.spaceports:
            return self.body_state("earth", sim_hours)
        el = self.elements.get(node_id)
        if el is None:
            return self.body_state(n["body_id"], sim_hours)
        parent = el.parent
        if parent in LAGRANGE:
            return self.body_state(parent, sim_hours)  # node sits on the libration point
        p, v = el.state(sim_hours)
        if parent == "sun":
            return p, v
        if n["kind"] == "surface" and parent == n["body_id"] and parent != "earth":
            # surface node on a non-Earth body: approximate with body center (+ radius along lat/lon)
            bp, bv = self.body_state(n["body_id"], sim_hours)
            lat, lon = math.radians(el_lat(n)), math.radians(el_lon(n))
            r = n.get("radius_km", 0.0)
            return add(bp, (r * math.cos(lat) * math.cos(lon), r * math.cos(lat) * math.sin(lon),
                            r * math.sin(lat))), bv
        if n["kind"] == "surface" and parent == "earth" and el_lat(n) is not None and \
                (n.get("orbital_elements") or {}).get("lat_deg") is not None:
            # Earth spaceports: phase = spin mean anomaly + lon, mirrored about x (fitted to server).
            phi = math.radians(el.m0_deg + 360.0 * sim_hours / el.period_h + el_lon(n))
            lat = math.radians(el_lat(n))
            w = 2 * math.pi / (el.period_h * 3600.0)
            p = (el.a_km * math.cos(lat) * math.cos(phi), -el.a_km * math.cos(lat) * math.sin(phi),
                 el.a_km * math.sin(lat))
            v = (-el.a_km * math.cos(lat) * math.sin(phi) * w, -el.a_km * math.cos(lat) * math.cos(phi) * w, 0.0)
        pp, pv = self.body_state(parent, sim_hours)
        return add(pp, p), add(pv, v)

    def node_state_rel(self, node_id: str, body: str, sim_hours: float) -> tuple[Vec, Vec]:
        p, v = self.node_state(node_id, sim_hours)
        bp, bv = self.body_state(body, sim_hours)
        return sub(p, bp), sub(v, bv)

    @staticmethod
    def tick_hours(tick: float) -> float:
        return tick * SIM_HOURS_PER_TICK


def el_lat(n: dict) -> float:
    return (n.get("orbital_elements") or {}).get("lat_deg") or 0.0


def el_lon(n: dict) -> float:
    return (n.get("orbital_elements") or {}).get("lon_deg") or 0.0
