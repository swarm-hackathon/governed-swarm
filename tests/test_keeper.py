"""Fleet keeper decisions and the supervisor rules that guard them. Offline, no sim calls."""
from swarm import keeper
from swarm.supervisor import Supervisor


class _State:
    def __init__(self, tick=5000, cash=3_000_000):
        self.pulse = {"cash": cash, "tick": tick}


def _asm(aid, label, health, node="leo_freeflyer", transit=False):
    return {"assembly_id": aid, "label": label, "health": health, "node_id": node, "in_transit": transit}


def _kinds(todo):
    return [(a["kind"], a["assembly_id"]) for a, _, _ in todo]


def test_wreck_is_scrapped_only_after_two_low_pulses():
    memo = {}
    assert keeper.plan([_asm("asm-1", "beam-station-1", 0.02)], 5000, "fdir_x", memo) == []
    todo = keeper.plan([_asm("asm-1", "beam-station-1", 0.02)], 5008, "fdir_x", memo)
    assert _kinds(todo) == [("scrap_assembly", "asm-1")]
    assert todo[0][2]  # scrap evidence for the supervisor


def test_a_recovered_reading_resets_the_scrap_count():
    memo = {}
    keeper.plan([_asm("asm-1", "s1", 0.02)], 5000, "fdir_x", memo)
    keeper.plan([_asm("asm-1", "s1", 0.80)], 5008, "fdir_x", memo)
    assert ("scrap_assembly", "asm-1") not in _kinds(keeper.plan([_asm("asm-1", "s1", 0.02)], 5016, "fdir_x", memo))


def test_worn_spent_rocket_is_scrapped_healthy_one_is_kept_and_bound():
    memo = {}
    keeper.plan([_asm("asm-2", "lifter-4", 0.4)], 4990, "fdir_x", memo)
    todo = keeper.plan([_asm("asm-2", "lifter-4", 0.4), _asm("asm-3", "lifter-5", 0.95)], 5000, "fdir_x", memo)
    assert ("scrap_assembly", "asm-2") in _kinds(todo)
    assert ("bind_site_autonomy", "asm-3") in _kinds(todo)
    assert ("set_policy", "asm-3") not in _kinds(todo)  # rockets are not switched on as stations


def test_station_gets_bound_enabled_and_repaired_once_per_window():
    memo = {}
    todo = keeper.plan([_asm("asm-4", "powersat-1", 0.8)], 5000, "fdir_x", memo)
    assert _kinds(todo) == [("bind_site_autonomy", "asm-4"), ("set_policy", "asm-4"), ("repair_assembly", "asm-4")]
    memo.update({"bound:asm-4": "fdir_x", "repair:asm-4": 5000})
    assert keeper.plan([_asm("asm-4", "powersat-1", 0.8)], 5010, "fdir_x", memo) == []
    assert _kinds(keeper.plan([_asm("asm-4", "powersat-1", 0.8)], 5031, "fdir_x", memo)) == [("repair_assembly", "asm-4")]


def test_earth_and_in_transit_assemblies_are_left_alone():
    todo = keeper.plan([_asm("asm-5", "lifter-6", 0.01, node="earth_pacific_sea_beta"),
                        _asm("asm-6", "powersat-2", 0.01, transit=True)], 5000, "fdir_x", {})
    assert todo == []


def test_supervisor_blocks_scrap_without_keeper_evidence(monkeypatch):
    monkeypatch.setattr("swarm.supervisor.receipts.write", lambda *a, **k: None)
    sup = Supervisor(_State())
    act = {"kind": "scrap_assembly", "assembly_id": "asm-1"}
    assert not sup.check("keeper", act, 0.0)
    assert sup.check("keeper", act, 0.0, scrap_reason="wreck at 2% health")
    assert not sup.check("site", act, 0.0, scrap_reason="wreck")  # only the keeper may scrap


def test_supervisor_blocks_late_launch(monkeypatch):
    monkeypatch.setattr("swarm.supervisor.receipts.write", lambda *a, **k: None)
    launch = {"kind": "launch_transit", "assembly_id": "lifter-4", "destination_node": "leo_freeflyer",
              "launch_azimuth_deg": 61.5, "kits": ["powersat-1"]}
    assert Supervisor(_State(tick=5000)).check("flight", launch, 0.0, (0.0, 180.0), site_ready=True, vehicle_ready=True)
    assert not Supervisor(_State(tick=9500)).check("flight", launch, 0.0, (0.0, 180.0), site_ready=True, vehicle_ready=True)


def test_wear_rate_uses_the_median_drop():
    memo = {}
    keeper.wear_per_tick([_asm("a", "s1", 1.0), _asm("b", "s2", 1.0), _asm("c", "s3", 1.0)], 100, memo)
    w = keeper.wear_per_tick([_asm("a", "s1", 0.99), _asm("b", "s2", 0.95), _asm("c", "s3", 0.5)], 110, memo)
    assert abs(w - 0.005) < 1e-9


def test_out_of_contact_assemblies_are_never_scrapped():
    beacon = {"assembly_id": "asm-7", "label": "powersat-1", "node_id": "leo_return", "in_transit": False,
              "link_tier": "low_rate_beacon", "alive": True, "health_bucket": "nominal"}
    blackout = {"assembly_id": "asm-8", "label": "lifter-4", "node_id": "leo_return", "in_transit": False,
                "link_tier": "occluded_blackout", "status": "blackout"}
    assert keeper.plan([beacon, blackout], 6000, "fdir_x", {}) == []
    memo = {}
    keeper.wear_per_tick([_asm("a", "s1", 0.9)], 100, memo)
    assert keeper.wear_per_tick([_asm("a", "s1", 0.9), beacon], 110, memo) == 0.0


def test_fast_dying_station_is_scrapped_for_salvage_before_it_vanishes():
    # powersat-1: 18% at tick 6348, 7% at 6370, gone at 6380, never under the 5% wreck line on a pulse.
    memo = {"health_snapshot": {"tick": 6340, "health": {"asm-9": 0.26}}, "bound:asm-9": "fdir_x", "repair:asm-9": 6340}
    assert keeper.plan([_asm("asm-9", "powersat-1", 0.18)], 6348, "fdir_x", memo) == []   # first low reading
    memo["health_snapshot"] = {"tick": 6348, "health": {"asm-9": 0.18}}
    todo = keeper.plan([_asm("asm-9", "powersat-1", 0.10)], 6356, "fdir_x", memo)
    assert _kinds(todo) == [("scrap_assembly", "asm-9")] and todo[0][2]


def test_low_but_stable_station_is_not_scrapped():
    memo = {"health_snapshot": {"tick": 6340, "health": {"asm-9": 0.181}}, "bound:asm-9": "fdir_x", "repair:asm-9": 6340}
    for tick in (6348, 6356):   # 0.01%/tick: hundreds of ticks left, keep earning
        assert ("scrap_assembly", "asm-9") not in _kinds(keeper.plan([_asm("asm-9", "powersat-1", 0.18)], tick, "fdir_x", memo))
        memo["health_snapshot"] = {"tick": tick, "health": {"asm-9": 0.18}}
