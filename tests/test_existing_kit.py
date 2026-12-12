"""Flying a kit we already hold skips registering and building one."""
import importlib


def _phase_names(monkeypatch, kit):
    if kit:
        monkeypatch.setenv("SWARM_KIT", kit)
    else:
        monkeypatch.delenv("SWARM_KIT", raising=False)
    from swarm.agents import site
    from swarm import planner
    importlib.reload(site)
    importlib.reload(planner)

    class Api:
        def whoami(self):
            return {"cash_usd": 3e6, "home_spaceport": {"id": "earth_x", "lat_deg": 0.2, "min_azimuth_deg": 0.0,
                    "max_azimuth_deg": 180.0, "manufacturing_cost_mult": 1.24, "propellant_cost_mult": 1.0}}

        def catalog(self):
            mods = [{"kind": k, "import_cost": 1000.0, "mass_t": 1.0}
                    for k in ("frame_orbital", "solar_power_transmitter", "radiator")]
            return {"spot_prices_earth": {"lox": 1, "lch4": 1, "lh2": 1}, "modules": mods}

    class St:
        pulse = {}

        def get(self, k, d=None):
            return d

    _, phases = planner.Planner(Api(), St(), None, False).phases()
    return [p[0] for p in phases], site


def test_existing_kit_skips_build(monkeypatch):
    names, site = _phase_names(monkeypatch, "powersat-1")
    assert "build_kit" not in names and "register_payload" not in names
    assert site.KIT_LABEL == "powersat-1"
    assert names.index("protect_rocket") < names.index("launch")


def test_default_mission_still_builds(monkeypatch):
    names, _ = _phase_names(monkeypatch, None)
    assert "build_kit" in names


def test_twin_launch_deploys_and_binds_both_kits(monkeypatch):
    monkeypatch.setenv("LAUNCH_KITS", "powersat-1,powersat-2")
    names, site = _phase_names(monkeypatch, None)
    from swarm import planner
    assert "build_kit" not in names
    phases = dict((p[0], p[2]) for p in planner.Planner(
        type("A", (), {"whoami": lambda s: {"cash_usd": 3e6, "home_spaceport": {"id": "e", "lat_deg": 0.2,
            "min_azimuth_deg": 0.0, "max_azimuth_deg": 180.0, "manufacturing_cost_mult": 1.24,
            "propellant_cost_mult": 1.0}}, "catalog": lambda s: {"spot_prices_earth": {"lox": 1, "lch4": 1, "lh2": 1},
            "modules": [{"kind": k, "import_cost": 1.0, "mass_t": 1.0} for k in ("frame_orbital",
            "solar_power_transmitter", "radiator")]}})(),
        type("S", (), {"pulse": {}, "get": lambda s, k, d=None: d})(), None, False).phases()[1])
    assert [a["kit_id"] for a, _ in phases["deploy"]()] == ["powersat-1", "powersat-2"]
    assert [a["assembly_id"] for a, _ in phases["bind_site"]()] == ["powersat-1", "powersat-2"]
    assert [a["kind"] for a, _ in phases["enable_site"]()] == ["set_policy", "set_policy"]
    assert [a["kits"] for a, _ in phases["launch"]()] == [["powersat-1", "powersat-2"]]
