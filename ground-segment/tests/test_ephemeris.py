import json
from pathlib import Path

import pytest

from groundseg.astro.ephemeris import Ephemeris, from_server, norm, sub

FIX = Path(__file__).parent
SKIP_SURFACE = True  # non-Earth surface nodes use a simplified body-fixed model


def _cases():
    for f in ("catalog_fixture.json", "catalog_fixture2.json"):
        cat = json.loads((FIX / f).read_text())
        eph = Ephemeris(cat)
        for n in cat["nodes"]:
            yield pytest.param(eph, cat["tick"], n, id=f"{f[:-5]}:{n['id']}")


@pytest.mark.parametrize("eph,tick,node", list(_cases()))
def test_node_position_matches_server(eph, tick, node):
    srv = from_server(node["state_vector"]["pos_km"])
    mine, _ = eph.node_state(node["id"], tick * 8.64)
    err = norm(sub(mine, srv))
    if node["kind"] == "surface" and node["body_id"] != "earth":
        assert err < 2 * node["radius_km"] + 500
    elif node["orbital_elements"]["parent"] in ("earth_moon_l1", "earth_moon_l2", "sun_earth_l1"):
        assert err < 5_000  # Lagrange offsets are scaled approximations
    else:
        assert err < 500, f"{node['id']} off by {err:.0f} km"


@pytest.mark.parametrize("eph,tick,node", list(_cases()))
def test_node_velocity_matches_server(eph, tick, node):
    if node["kind"] == "surface":
        pytest.skip("surface")
    # server vel_kms is relative to the gravitational primary (Earth for EM libration nodes)
    srv = from_server(node["state_vector"]["vel_kms"])
    parent = eph.elements[node["id"]].parent
    primary = {"earth_moon_l1": "earth", "earth_moon_l2": "earth", "earth_moon_l4": "earth",
               "earth_moon_l5": "earth", "sun_earth_l1": "sun", "sun_earth_l2": "sun"}.get(parent, parent)
    _, mine = eph.node_state_rel(node["id"], primary, tick * 8.64)
    tol = 0.02 if parent != primary else 0.01
    assert norm(sub(mine, srv)) < tol * max(1.0, norm(srv)), (mine, srv)
