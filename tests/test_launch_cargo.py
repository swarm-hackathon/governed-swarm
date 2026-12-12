"""Launch cargo and destination come from the environment; fuel purchase buys the cargo too."""
import importlib


def _reload(monkeypatch, **env):
    for k in ("LAUNCH_PARTS_T", "LAUNCH_DEST"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from swarm.agents import flight, industry
    importlib.reload(flight)
    importlib.reload(industry)
    return flight, industry


def test_parts_ride_as_cargo_and_are_bought(monkeypatch):
    flight, industry = _reload(monkeypatch, LAUNCH_PARTS_T="2", LAUNCH_DEST="leo_return")
    (action, _), = flight.launch(61.5, "lifter-4", ["powersat-1", "powersat-2"])
    assert action["cargo"] == {"structural_parts": 2.0}
    assert action["destination_node"] == "leo_return"
    buys = {a["commodity"]: a["delta_tonnes"] for a, _ in industry.buy_fuel({"lox": 1, "lch4": 1, "lh2": 1}, 1.0)}
    assert buys["structural_parts"] == 2.0 and "lox" in buys


def test_no_cargo_by_default(monkeypatch):
    flight, industry = _reload(monkeypatch)
    (action, _), = flight.launch(61.5, "lifter-4", ["powersat-1"])
    assert "cargo" not in action and action["destination_node"] == "leo_freeflyer"
    assert "structural_parts" not in {a["commodity"] for a, _ in industry.buy_fuel({"lox": 1, "lch4": 1, "lh2": 1}, 1.0)}
