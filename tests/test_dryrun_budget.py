"""A dry run checks the budget but never uses it up (a dry run once ate $465k of the industry cap)."""
from swarm.supervisor import Supervisor


class _State:
    def __init__(self):
        self.pulse = {"cash": 3_000_000, "tick": 6000}
        self.kv = {}

    def get(self, k, d=None):
        return self.kv.get(k, d)

    def put(self, k, v):
        self.kv[k] = v


def test_dry_run_does_not_spend_budget(monkeypatch):
    monkeypatch.setattr("swarm.supervisor.receipts.write", lambda *a, **k: None)
    monkeypatch.setenv("LAUNCH_GATE", "off")
    st = _State()
    sup = Supervisor(st)
    build = {"kind": "build_assembly", "blueprint_id": "bp_starter_lifter_mk1", "node_id": "earth_x", "label": "r"}
    for _ in range(3):
        assert sup.check("industry", build, 300_000, count=False)
    assert sup.spent.get("industry", 0) == 0
    assert sup.check("industry", build, 300_000)
    assert sup.spent["industry"] == 300_000
    assert not sup.check("industry", build, 300_000)  # the real cap still holds
