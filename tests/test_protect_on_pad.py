"""Lane 2: a rocket may not launch until site autonomy (FDIR) is bound to it on the pad."""
import ast
from pathlib import Path

from swarm.supervisor import Supervisor


class _State:
    def __init__(self):
        self.pulse = {"cash": 3_800_000, "tick": 5000}


def _launch():
    return {"kind": "launch_transit", "assembly_id": "lifter-4", "destination_node": "leo_freeflyer",
            "launch_azimuth_deg": 61.5, "kits": ["beam-station-2"]}


def test_launch_blocked_without_vehicle_fdir(monkeypatch):
    monkeypatch.setattr("swarm.supervisor.receipts.write", lambda *a, **k: None)
    sup = Supervisor(_State())
    assert not sup.check("flight", _launch(), 0.0, (0.0, 180.0), site_ready=True, vehicle_ready=False)
    assert not sup.check("flight", _launch(), 0.0, (0.0, 180.0), site_ready=True)  # unknown counts as not ready


def test_launch_allowed_with_vehicle_fdir(monkeypatch):
    monkeypatch.setattr("swarm.supervisor.receipts.write", lambda *a, **k: None)
    sup = Supervisor(_State())
    assert sup.check("flight", _launch(), 0.0, (0.0, 180.0), site_ready=True, vehicle_ready=True)


def test_planner_protects_rocket_before_launch():
    src = Path(__file__).resolve().parent.parent / "swarm" / "planner.py"
    # Source order, not ast.walk's breadth-first order (which depends on how deeply the phase list is nested).
    nodes = sorted((n for n in ast.walk(ast.parse(src.read_text()))
                    if isinstance(n, ast.Constant) and n.value in ("protect_rocket", "launch")),
                   key=lambda n: (n.lineno, n.col_offset))
    names = [n.value for n in nodes]
    assert names.index("protect_rocket") < names.index("launch")
    assert names.count("protect_rocket") >= 1
