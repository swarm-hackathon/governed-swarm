import json
import math
from pathlib import Path

import pytest

from groundseg.astro.ephemeris import Ephemeris
from groundseg.astro.lambert import lambert
from groundseg.astro.launch import achieved_inclination, solve_azimuth
from groundseg.astro.planner import TransferPlanner, hohmann_dv

CAT = json.loads((Path(__file__).parent / "catalog_fixture.json").read_text())


def test_lambert_curtis_example_5_2():
    v1, v2 = lambert((5000, 10000, 2100), (-14600, 2500, 7000), 3600, 398600)
    assert v1 == pytest.approx((-5.9925, 1.9254, 3.2456), abs=2e-3)
    assert v2 == pytest.approx((-3.3125, -4.1966, -0.38529), abs=2e-3)


def test_hohmann_leo_geo():
    d1, d2, t = hohmann_dv(398600.4418, 6778, 42164)
    assert d1 + d2 == pytest.approx(3.85, abs=0.05)
    assert t / 3600 == pytest.approx(5.3, abs=0.2)


def test_azimuth_equatorial_home():
    # Horizon Sea-Launch Beta: lat 0.2, corridor [0, 180]
    s = solve_azimuth(0.2, 0.0, 180.0, 2.5)
    assert s.in_corridor and 0 <= s.azimuth_deg <= 180
    assert s.achieved_inc_deg == pytest.approx(2.5, abs=0.05)
    s2 = solve_azimuth(0.2, 0.0, 180.0, 51.64)
    assert achieved_inclination(0.2, s2.azimuth_deg) == pytest.approx(51.64, abs=0.05)


def test_azimuth_unreachable_inclination_minimises_plane_change():
    # Cape-like lat 28.5 cannot reach 2.5 deg directly -> due east best, inc ~= lat
    s = solve_azimuth(28.573, 35.0, 120.0, 2.5)
    assert s.azimuth_deg == pytest.approx(90.0, abs=0.6)
    assert s.achieved_inc_deg == pytest.approx(28.573, abs=0.1)


@pytest.fixture(scope="module")
def planner():
    return TransferPlanner(Ephemeris(CAT))


def test_leo_to_geo_near_hohmann(planner):
    b = planner.best("leo_equatorial", "geo_ring", CAT["tick"], depart_window_ticks=0, n_tof=200)
    assert b is not None
    assert 3700 < b.dv_total_ms < 5500  # Hohmann 3.85 km/s + small plane/phase penalty
    assert 2 < b.tof_hours < 20


def test_leo_to_llo_reasonable(planner):
    b = planner.best("leo_equatorial", "llo_depot", CAT["tick"], depart_window_ticks=3)
    assert b is not None
    assert 3500 < b.dv_total_ms < 5500
    assert 40 < b.tof_hours < 360


def test_leo_to_mars_window_scan(planner):
    b = planner.best("leo_return", "low_mars_orbit", CAT["tick"], depart_window_ticks=900, depart_step=15, n_tof=60)
    assert b is not None
    assert 5000 < b.dv_total_ms < 9000
