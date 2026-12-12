"""Scout swarm tests. No network and no model:  python -m pytest tests/test_scouts.py -q"""
import pytest

from swarm import scouts
from swarm.localgov import Governance

DATA = {
    "/v1/catalog": {"spot_prices_earth": {"lox": 140.0},
                    "nodes": [{"id": "leo_freeflyer", "body_id": "earth", "kind": "orbital", "collision_risk_pct": 2.0,
                               "orbital_elements": {"parent": "earth", "a": 6938.0}},
                              {"id": "llo_depot", "body_id": "moon", "kind": "orbital", "collision_risk_pct": 5.0,
                               "orbital_elements": {"parent": "moon", "a": 1837.0}}]},
    "/v1/company/whoami": {"tick": 5000, "cash_usd": 3_000_000.0},
    "/v1/leaderboard": {"leaderboard": []},
    "/v1/market/orderbook": {"orders": [{"node_id": "leo_return", "commodity": "lox", "side": "buy",
                                         "limit_price": 2600.0, "quantity": 60.0, "company_id": "co-1"}]},
    "/v1/rfps": {"rfps": []},
    "/v1/p2p/listings": {"listings": []},
}
PLANNER = lambda src, dst, tick: {"ok": True, "dv_total_ms": 3989.0 if dst == "llo_depot" else 1.0, "tof_hours": 100.0}


@pytest.fixture
def gov(tmp_path):
    return Governance(tmp_path / "governance.db")


def test_hand_written_scouts_find_the_order_and_the_furthest_node(gov):
    res = scouts.cycle(DATA.__getitem__, gov=gov, use_llm=False, planner=PLANNER)
    titles = [p["title"] for p in res["proposals"]]
    assert any("lox" in t and "leo_return" in t for t in titles)
    far = max(res["proposals"], key=lambda p: p["distance_km"])
    assert "llo_depot" in far["title"] and far["distance_km"] > 380_000
    assert [a["source"] for a in res["agents"]] == ["hand-written", "hand-written"]


def test_scout_code_spawns_children_within_the_caps(gov, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.setattr(scouts.strategist, "_env", lambda: None)
    code = 'note("looked")\npropose("idea", [], 0, 10, 0, "why")\nspawn("child a")\nspawn("child b")\nspawn("child c")\n'
    res = scouts.cycle(DATA.__getitem__, gov=gov, planner=PLANNER, max_agents=6,
                       call=lambda path, kw, user: (code, {"model": "fake", "input_tokens": 1, "output_tokens": 1}))
    depths = [a["depth"] for a in res["agents"]]
    assert max(depths) == 3 and len(res["agents"]) == 6           # children were created by code, depth capped at 3
    assert any("spawn refused" in n for n in res["notes"]) or len(res["agents"]) == 6
    assert gov.traces_count() == 6 and len(gov._q("select id from tasks where status in ('open','proposed')")) <= 8


@pytest.mark.parametrize("bad", ["import os", "open('x')", "__import__('os')", "x = (1).__class__",
                                 "try:\n    pass\nexcept Exception:\n    pass"])
def test_sandbox_rejects_unsafe_code(bad):
    with pytest.raises(Exception):
        scouts.run_code(bad, {})


def test_bad_model_code_falls_back_to_the_hand_written_scout(gov, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(scouts.strategist, "_env", lambda: None)
    res = scouts.cycle(DATA.__getitem__, gov=gov, planner=PLANNER, max_agents=2,
                       call=lambda path, kw, user: ("import os", {}))
    assert all("hand-written" in a["source"] for a in res["agents"]) and res["proposals"]
