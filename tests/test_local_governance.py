"""Local governance without Durable: rule breaches are denied, a phase is sent once, a restart resumes.
Run: python -m pytest tests -q   (no network, no money, no sim)."""
import asyncio
import json

import pytest

from swarm import governance, planner, receipts, strategist
from swarm.state import State
from swarm.supervisor import Supervisor


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "RUNS", tmp_path)
    monkeypatch.setattr(governance, "RUNS", tmp_path)
    return tmp_path


def _sup(tmp_path, cash=5_000_000):
    st = State(tmp_path / "swarm.db")
    st.pulse["cash"] = cash
    return st, Supervisor(st)


def test_rule_breaches_are_denied_and_receipted(runs):
    st, sup = _sup(runs)
    assert not sup.check("navigation", {"kind": "spot_trade", "delta_tonnes": 1})            # out_of_scope
    assert not sup.check("flight", {"kind": "launch_transit", "launch_azimuth_deg": 90})       # no payload
    assert not sup.check("flight", {"kind": "launch_transit", "kits": ["k"]}, site_ready=False)  # no site sw
    assert not sup.check("flight", {"kind": "launch_transit", "kits": ["k"], "weather_override": True},
                         site_ready=True)
    st.pulse["cash"] = 1_050_000
    assert not sup.check("industry", {"kind": "build_assembly"}, est_cost=100_000)            # cash floor
    st.pulse["cash"] = 5_000_000
    assert not sup.check("market", {"kind": "publish_service_listing"}, est_cost=1)           # $0 budget
    assert sup.check("industry", {"kind": "spot_trade", "delta_tonnes": 10}, est_cost=1000)
    s = governance.summary(runs / "receipts.jsonl", runs / "swarm.db")
    assert s["gate"]["allowed"] == 1 and s["gate"]["denied"] == 6
    assert set(s["gate"]["denied_by_rule"]) <= set(governance.RULES)
    assert {"out_of_scope", "launch_without_payload", "payload_without_site_autonomy",
            "no_weather_override", "cash_reserve", "agent_budget_exceeded"} == set(s["gate"]["denied_by_rule"])


class FakeSim:
    """Stands in for the adapter: records every submit and answers with ok action_receipts on the stream."""
    def __init__(self, state, fail_once=()):
        self.state, self.sent, self.fail_once, self.seq = state, [], set(fail_once), 0

    def event(self):
        return {"world_name": "SOL TEST"}

    def submit(self, actions, key):
        self.sent.append(key)
        phase = key.split("-")[2]
        ok = phase not in self.fail_once
        self.fail_once.discard(phase)
        for a in actions:
            self.seq += 1
            self.state.add_packet(1, {"seq": self.seq, "tick": self.seq, "kind": "action_receipt",
                                      "data": {"ok": ok, "summary": "%s %s" % (a["kind"], ok)}})
        return {"ok": True, "queued": len(actions)}


def _planner(st, sup, sim, monkeypatch):
    trade = lambda: [({"kind": "spot_trade", "delta_tonnes": 5}, 100.0)]
    phases = [("buy_fuel", "industry", trade, None), ("buy_more", "industry", trade, None)]
    p = planner.Planner(sim, st, sup, live=True)
    monkeypatch.setattr(p, "phases", lambda: ((0, 360), phases))
    monkeypatch.setattr(planner.strategist, "advise", lambda ctx, **k: {"model": None, "decision": "hold",
                                                                         "reason": "test"})
    return p


def test_each_phase_sent_once_and_resume_skips_sealed_phases(runs, monkeypatch):
    st, sup = _sup(runs)
    sim = FakeSim(st)
    asyncio.run(_planner(st, sup, sim, monkeypatch).run())
    assert len(sim.sent) == 2 and len(set(sim.sent)) == 2
    asyncio.run(_planner(st, sup, sim, monkeypatch).run())  # restart: both phases sealed, nothing resent
    assert len(sim.sent) == 2
    assert governance.summary(runs / "receipts.jsonl", runs / "swarm.db")["checkpoints"]["m2"] == ["buy_fuel",
                                                                                                    "buy_more"]


def test_failed_phase_retries_with_new_key_and_keeps_earlier_checkpoint(runs, monkeypatch):
    st, sup = _sup(runs)
    sim = FakeSim(st, fail_once={"buy_more"})
    asyncio.run(_planner(st, sup, sim, monkeypatch).run())
    assert len(sim.sent) == 2
    asyncio.run(_planner(st, sup, sim, monkeypatch).run())  # resume from the checkpoint after buy_fuel
    assert len(sim.sent) == 3
    assert sim.sent[2].startswith("SOL-m2-buy_more") and sim.sent[2].endswith("-1") and sim.sent[1].endswith("-0")


def test_strategist_ignores_durable_vars_and_falls_back_safely(runs, monkeypatch):
    for k in ("DURABLE_API_URL", "DURABLE_API_KEY", "DURABLE_PROJECT", "ANTHROPIC_API_KEY",
              "ANTHROPIC_AUTH_TOKEN", "STRATEGIST_HARNESS", "LLM_BACKEND"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(strategist, "_env", lambda: None)
    monkeypatch.setenv("DURABLE_API_URL", "https://example.invalid")
    monkeypatch.setenv("DURABLE_API_KEY", "dik_test")
    monkeypatch.setenv("DURABLE_PROJECT", "prj_test")
    assert [p for p, _ in strategist._paths()] == []           # Durable vars are ignored: there is no Durable path
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert [p for p, _ in strategist._paths()] == ["anthropic"]
    calls = []
    advice = strategist.advise({"kind": "failure", "phase": "launch", "_sleep": lambda s: None},
                               call=lambda path, kw, user: calls.append(path) or (_ for _ in ()).throw(RuntimeError("down")))
    assert calls == ["anthropic"] * 3 and advice["decision"] == strategist.SAFE["failure"]
    trace = json.loads((runs / "receipts.jsonl").read_text().splitlines()[-1])
    assert trace["agent"] == "strategist" and "down" in json.dumps(trace)
