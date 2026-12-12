import asyncio
import json
from pathlib import Path

import pytest

from groundseg.control import actions as A
from groundseg.control.daemon import Dispatcher
from groundseg.db import Store
from groundseg.flightsim import vm
from groundseg.flightsim.rk4 import STARTER_LIFTER, Env, Sim, Vehicle

FSW = Path(__file__).parent.parent / "groundseg" / "fsw"


def test_validate_rejects_unknown_and_missing():
    A.validate(A.launch_transit("asm-1", "leo_equatorial", launch_azimuth_deg=92.5))
    with pytest.raises(A.ActionValidationError):
        A.validate({"kind": "launch_transit", "assembly_id": "a", "bogus": 1})
    with pytest.raises(A.ActionValidationError):
        A.validate({"kind": "spot_trade", "node_id": "earth"})
    with pytest.raises(A.ActionValidationError):
        A.validate({"kind": "not_a_kind"})


def test_spot_trade_splits_over_500t():
    legs = A.spot_trade("earth", "lox", 1234.5)
    assert [l["delta_tonnes"] for l in legs] == [500.0, 500.0, 234.5]
    for l in legs:
        A.validate(l)


def test_propellant_split_starter_lifter():
    need = A.propellant_split(STARTER_LIFTER["stages"])
    assert need["lox"] == pytest.approx(410 * 0.78 + 110 * 0.857, abs=0.01)
    assert need["lch4"] == pytest.approx(410 * 0.22, abs=0.01)
    assert need["lh2"] == pytest.approx(110 * 0.143, abs=0.01)


def test_idem_key_deterministic():
    assert A.idem_key("launch", 7) == A.idem_key("launch", 7)
    assert A.idem_key("launch", 7) != A.idem_key("launch", 8)


class FakeClient:
    def __init__(self):
        self.calls = []

    def submit_actions(self, actions, key):
        self.calls.append((key, actions))
        return {"ok": True, "queued": len(actions), "deduplicated": False}


def test_dispatcher_dry_run_then_live_sends_once(tmp_path):
    st = Store(tmp_path / "t.db")
    cl = FakeClient()
    act = [A.launch_transit("asm-1", "leo_equatorial", launch_azimuth_deg=92.5)]
    assert asyncio.run(Dispatcher(cl, st, live=False).submit("launch", act, "k1", 1)) == "dry_run"
    assert cl.calls == []
    live = Dispatcher(cl, st, live=True)
    assert asyncio.run(live.submit("launch", act, "k1", 2)) == "sent"
    assert asyncio.run(live.submit("launch", act, "k1", 3)) == "sent"  # not resent
    assert len(cl.calls) == 1


@pytest.mark.parametrize("name", ["ascent.py", "booster_landing.py"])
def test_fsw_passes_vm_lint(name):
    assert vm.lint((FSW / name).read_text()) == []


def test_vm_lint_catches_forbidden():
    bad = "def step(telem, mem):\n    if telem is None:\n        return [x for x in range(3)]\n    try:\n        pass\n    except:\n        pass\n"
    probs = vm.lint(bad)
    assert any("is" in p for p in probs)
    assert any("comprehension" in p for p in probs)
    assert any("try" in p for p in probs)


def test_ascent_and_booster_reach_orbit_and_land_in_twin():
    step = vm.load((FSW / "ascent.py").read_text())
    bstep = vm.load((FSW / "booster_landing.py").read_text())
    for seed in (None, 0, 7):
        env = Env(lat_deg=0.2, elevation_m=22, azimuth_deg=92.5, live_wind_shear_ms=12.0, seed=seed,
                  target_alt_m=400_000)
        r = Sim(Vehicle.from_blueprint(STARTER_LIFTER), env).run_ascent(step, bstep)
        assert r.success, r.diagnostic
        assert r.periapsis_m >= 145_000
        assert r.booster is not None and r.booster.success, r.booster.diagnostic


def test_no_seco_means_no_success():
    def never_cut(telem, mem):
        return {"throttle": 1.0, "pitch_deg": 30.0, "stage_sep": telem["stage_fuel_t"] < 1}
    r = Sim(Vehicle.from_blueprint(STARTER_LIFTER), Env(), max_t=900).run_ascent(never_cut)
    assert not r.success
