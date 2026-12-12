"""Tests never read or write the live runs/ folder (a runs/HOLD file or a running loop must not change a result)."""
import pytest


@pytest.fixture(autouse=True)
def _isolated_runs(tmp_path, monkeypatch):
    import swarm.receipts, swarm.supervisor
    monkeypatch.setattr(swarm.supervisor, "RUNS", tmp_path)
    monkeypatch.setattr(swarm.receipts, "RUNS", tmp_path)
    for name in ("LAUNCH_GATE", "LAUNCH_CUTOFF_TICK", "DEBRIS_MAX_T", "COLLISION_MAX_PCT", "BUDGET_EPOCH"):
        monkeypatch.delenv(name, raising=False)
