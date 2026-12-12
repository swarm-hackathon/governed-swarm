"""Local governance tests. No network, no model, no sim:  python -m pytest tests/test_governance.py -q"""
import json

import pytest

from swarm import llm, strategist, swarm_run
from swarm.dispatcher import Dispatcher
from swarm.localgov import Governance
from swarm.mcp import Mcp, McpError
from swarm.supervisor import Supervisor
from swarm.tasks import Swarm, SwarmError

LAUNCH = {"kind": "launch_transit", "assembly_id": "lifter-x", "destination_node": "leo_freeflyer",
          "launch_azimuth_deg": 61.5, "kits": ["power-sat-1"]}


@pytest.fixture
def gov(tmp_path):
    return Governance(tmp_path / "governance.db")


class FakeSim:
    def __init__(self):
        self.calls = []

    def submit(self, actions, key):
        self.calls.append((key, actions))
        return {"ok": True, "queued": len(actions)}


class FakeState:
    def __init__(self, cash):
        self.pulse = {"cash": cash, "tick": 100}


def test_rules_loaded_verbatim(gov):
    ids = [r["id"] for r in gov.rules()]
    assert ids == ["cash_floor", "no_weather_override", "dispatcher_only", "receipt_required",
                   "launch_without_payload", "payload_without_site_software", "no_secrets_in_logs"]


def test_duplicate_step_sends_one_action(gov):
    sim, d = FakeSim(), None
    d = Dispatcher(sim, gov)
    a = d.send("m9", "fuel", 120, [{"kind": "refuel_assembly", "assembly_id": "x"}], cash=3e6)
    b = d.send("m9", "fuel", 120, [{"kind": "refuel_assembly", "assembly_id": "x"}], cash=3e6)
    assert a["sent"] and not b["sent"] and b["reason"].startswith("duplicate")
    assert len(sim.calls) == 1 and sim.calls[0][0] == "m9:fuel:120"


def test_rule_breaches_are_denied_and_never_sent(gov):
    sim = FakeSim()
    d = Dispatcher(sim, gov)
    cases = [
        (dict(LAUNCH, weather_override=True), dict(cash=3e6, site_ready=True), "no_weather_override"),
        ({k: v for k, v in LAUNCH.items() if k != "kits"}, dict(cash=3e6, site_ready=True), "launch_without_payload"),
        (LAUNCH, dict(cash=3e6, site_ready=False), "payload_without_site_software"),
        ({"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 400}, dict(cash=1.05e6, est_cost=9e4), "cash_floor"),
        ({"kind": "send_comms", "topic": "x", "body": "key sr-00000000-11111111-0000"}, dict(cash=3e6), "no_secrets_in_logs"),
    ]
    for i, (action, ctx, rule) in enumerate(cases):
        out = d.send("m9", "s%d" % i, 1, [action], **ctx)
        assert not out["sent"] and rule in out["reason"], out
    assert sim.calls == []
    verdicts = {g["rule"]: g["verdict"] for g in gov.gate_log()}
    assert verdicts["payload_without_site_software"] == "hold" and verdicts["cash_floor"] == "deny"
    assert "sr-00000000" not in json.dumps(gov.gate_log()) and "sr-00000000" not in json.dumps(
        gov._q("select action from gate"))


def test_only_the_dispatcher_passes_the_gate(gov):
    assert gov.check_action({"kind": "send_comms"}, agent="flight", caller="flight", cash=3e6)[:2] == ("deny", "dispatcher_only")
    assert gov.check_action({"kind": "send_comms"}, agent="market", caller="dispatcher", cash=3e6)[0] == "allow"


def test_kill_switch_holds_everything(gov, tmp_path):
    (tmp_path / "KILL").write_text("stop")
    assert gov.check_action({"kind": "send_comms"}, caller="dispatcher", cash=3e6)[:2] == ("hold", "kill_switch")


def test_supervisor_calls_the_gate_before_submit(gov):
    sup = Supervisor(FakeState(3e6), gov=gov)
    assert not sup.check("flight", dict(LAUNCH, weather_override=True), 0.0, (0, 180), site_ready=True, vehicle_ready=True)
    assert sup.check("flight", LAUNCH, 0.0, (0, 180), site_ready=True, vehicle_ready=True)
    rules = [g["rule"] for g in gov.gate_log()]
    assert "no_weather_override" in rules and "all_rules_pass" in rules


def test_step_closes_only_on_ok_receipt(gov):
    key, fresh = gov.claim_step("m9", "launch", 5)
    assert fresh and not gov.complete_step(key, {"ok": False}) and gov.step(key)["status"] == "failed"
    key2, _ = gov.claim_step("m9", "launch", 6)
    assert gov.complete_step(key2, {"ok": True}) and gov.step(key2)["status"] == "done"


def test_kill_mid_mission_resumes_from_checkpoint(tmp_path):
    path, sim = tmp_path / "governance.db", swarm_run.TwinSim()
    first = swarm_run.run(gov=Governance(path), sim=sim, use_llm=False, stop_after="fuel")
    assert first["result"] == "killed after fuel" and first["checkpoint"] == "FUELED"
    sent_before = len(sim.sent)
    second = swarm_run.run(gov=Governance(path), sim=sim, use_llm=False)   # a new process: same db, same sim
    assert second["resumed_at"] == "FUELED" and second["result"] == "mission complete"
    assert second["checkpoint"] == "DEPLOYED"
    kinds = [k for _, ks in sim.sent for k in ks]
    assert kinds.count("refuel_assembly") == 1 and kinds.count("launch_transit") == 1   # nothing sent twice
    assert len(sim.sent) > sent_before
    steps = {s["step"]: s for s in second["steps"]}
    assert steps["fuel"]["result"].startswith("skipped") and steps["site_software"]["reason"].startswith("duplicate")


def test_swarm_caps_and_propose_only(gov):
    sw = Swarm(gov)
    m, d = sw.start("goal", 1000)
    a = sw.spawn(d, "flight", "sub", 100)
    b = sw.spawn(a, "flight", "subsub", 50)
    with pytest.raises(SwarmError, match="depth"):
        sw.spawn(b, "flight", "too deep", 10)
    with pytest.raises(SwarmError, match="left"):
        sw.spawn(d, "site", "too rich", 5000)
    for i in range(4):
        sw.spawn(d, "site", "t%d" % i, 10)
    with pytest.raises(SwarmError, match="live cap"):
        sw.spawn(d, "site", "ninth", 10)
    sw.propose(a, [{"kind": "launch_transit"}], 20)
    with pytest.raises(SwarmError, match="itself"):
        sw.close(a, {"ok": True}, by=a)
    with pytest.raises(SwarmError, match="receipt"):
        sw.close(a, {"ok": False}, by="dispatcher")
    sw.close(a, {"ok": True}, by="dispatcher")


def test_llm_backend_default_and_durable_behind_flag(monkeypatch):
    for k in ("LLM_BACKEND", "AZURE_FOUNDRY_RESOURCE", "AZURE_FOUNDRY_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("DURABLE_API_URL", "https://example.invalid")
    monkeypatch.setenv("DURABLE_API_KEY", "x")
    monkeypatch.setenv("DURABLE_PROJECT", "p")
    assert [p for p, _ in llm.paths(lambda *a: {})] == ["anthropic"]          # Durable set but off by default
    monkeypatch.setenv("LLM_BACKEND", "durable")
    assert [p for p, _ in llm.paths(lambda *a: {})] == ["durable", "anthropic"]


def test_model_failure_retries_then_safe_fallback_and_traces(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.delenv("STRATEGIST_HARNESS", raising=False)
    monkeypatch.setattr("swarm.localgov.RUNS", tmp_path)
    monkeypatch.setattr("swarm.receipts.RUNS", tmp_path)
    monkeypatch.setattr("swarm.strategist.RUNS", tmp_path)
    calls = []

    def boom(path, kw, user):
        calls.append(path)
        raise RuntimeError("down")
    out = strategist.advise({"kind": "next_mission", "_sleep": lambda s: None}, call=boom)
    assert calls == ["anthropic"] * llm.RETRIES and out["decision"] == "hold" and out["path"] is None
    g = Governance(tmp_path / "governance.db")
    assert g.traces_count() == 1 and (tmp_path / "traces.jsonl").exists()


def test_mcp_action_tools_are_dispatcher_only():
    m = Mcp(url="https://example.invalid/mcp", token="t", opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    with pytest.raises(McpError, match="dispatcher"):
        m.call("submit_actions", {"actions": []}, caller="flight")


def test_gate_fails_open_to_the_supervisor(gov, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("gate db gone")
    sup = Supervisor(FakeState(3e6), gov=gov)
    monkeypatch.setattr(gov, "check_action", broken)
    monkeypatch.setattr(gov, "log_decision", broken)
    assert sup.check("flight", LAUNCH, 0.0, (0, 180), site_ready=True, vehicle_ready=True)                      # still allowed
    assert not sup.check("flight", dict(LAUNCH, weather_override=True), 0.0, (0, 180), site_ready=True, vehicle_ready=True)  # still blocked


def test_budget_survives_a_restart(tmp_path):
    from swarm.state import State
    st = State(tmp_path / "swarm.db")
    st.pulse["cash"] = 5_000_000
    trade = {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 10}
    assert Supervisor(st).check("industry", trade, 300_000)
    assert Supervisor(st).check("industry", trade, 150_000)          # a new process: 450k of 500k used
    assert not Supervisor(st).check("industry", trade, 100_000)      # a third process cannot refill the budget
    assert Supervisor(st).spent["industry"] == 450_000


def test_keeper_never_scraps_an_asset_it_cannot_see():
    from swarm import keeper
    out_of_contact = [{"assembly_id": "asm-1", "label": "station-1", "node_id": "leo_return", "link_tier": "low_rate_beacon",
                       "health_bucket": "nominal"},
                      {"assembly_id": "asm-2", "label": "station-2", "node_id": "farside_relay", "link_tier": "occluded_blackout"}]
    assert keeper.plan(out_of_contact, 100, "fdir_x", {}) == []
    wreck = [{"assembly_id": "asm-3", "label": "station-3", "node_id": "leo_return", "health": 0.02}]
    memo = {}  # a wreck is scrapped only after a numeric low reading on 2 consecutive pulses (#60)
    assert "scrap_assembly" not in [a["kind"] for a, _, _ in keeper.plan(wreck, 100, "fdir_x", memo)]
    assert [a["kind"] for a, _, _ in keeper.plan(wreck, 101, "fdir_x", memo)] == ["scrap_assembly"]


def test_cash_reserve_does_not_block_free_actions(gov):
    sup = Supervisor(FakeState(900_000), gov=gov)       # cash under the $1M reserve
    assert sup.check("keeper", {"kind": "bind_site_autonomy", "assembly_id": "asm-1", "program_id": "p"}, 0.0)
    assert not sup.check("industry", {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 1}, 500.0)


def test_gate_log_failure_keeps_the_verdict(gov, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(gov, "_x", broken)
    assert gov.check_action(dict(LAUNCH, weather_override=True), caller="dispatcher", cash=3e6)[:2] == ("deny", "no_weather_override")


def test_submit_once_is_the_one_door(gov):
    from swarm.dispatcher import submit_once
    sim, sup = FakeSim(), Supervisor(FakeState(3e6), gov=gov)
    a = {"kind": "publish_service_listing", "service_kind": "software_license"}
    assert submit_once(sim, sup, "think-100-0", [a], "think")["ok"]
    again = submit_once(sim, sup, "think-100-0", [a], "think")
    assert again["deduplicated"] and len(sim.calls) == 1            # same key: sent once
    assert gov.step("think-100-0")["status"] == "sent"              # and it is in the step log
    blocked = submit_once(sim, sup, "think-100-1", [dict(LAUNCH, weather_override=True)], "think")
    assert not blocked["ok"] and "no_weather_override" in blocked["blocked"] and len(sim.calls) == 1
    sup.gov = None
    assert submit_once(sim, sup, "think-100-2", [a], "think")["ok"] and len(sim.calls) == 2   # no gate db: as before


def test_supervisor_on_a_fake_state_never_opens_the_live_gate_db(monkeypatch, tmp_path):
    import swarm.localgov as lg
    monkeypatch.setattr(lg, "RUNS", tmp_path)          # if it did open the default path, it would land here
    sup = Supervisor(FakeState(3e6))
    assert sup.gov is None and not (tmp_path / "governance.db").exists()
    assert sup.check("flight", LAUNCH, 0.0, (0, 180), site_ready=True, vehicle_ready=True)


def test_rules_are_not_rewritten_when_unchanged(tmp_path):
    g = Governance(tmp_path / "governance.db")
    before = g._q("select rowid from rules")
    Governance(tmp_path / "governance.db")
    assert g._q("select rowid from rules") == before and len(before) == 7
