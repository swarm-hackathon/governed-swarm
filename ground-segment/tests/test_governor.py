import asyncio

from groundseg.config import Config
from groundseg.control import actions as A
from groundseg.control.daemon import Daemon
from groundseg.control.governor import Governor
from groundseg.db import Store
from groundseg.strategy import strategist


class FakeClient:
    def __init__(self):
        self.calls = []

    def submit_actions(self, actions, key):
        self.calls.append((key, actions))
        return {"ok": True, "queued": len(actions), "deduplicated": False}


def make(tmp_path, live=True, floor=1_000_000.0, cash=3_000_000.0):
    cfg = Config(token="sr-test", base_url="http://x", db_path=tmp_path / "t.db", live=live,
                 cash_floor=floor, writer_id="w1")
    d = Daemon(cfg)
    d.client = d.dispatch.client = FakeClient()
    d.world.cash, d.world.tick = cash, 100
    d.gov.renew_lease()
    return d


def trade(t=10.0):
    return A.spot_trade("earth", "lox", t)


def receipt(ok=True, seq=1):
    return {"kind": "action_receipt", "seq": seq, "data": {"ok": ok, "summary": "x"}}


def run(d, tick):
    d.world.tick = tick
    asyncio.run(d._execute_plans(tick))


def status(d, pid):
    return d.store.plan(pid)["status"]


def test_dependent_step_waits_for_every_receipt(tmp_path):
    d = make(tmp_path)
    a = d.store.add_plan("actions", {"actions": trade() + trade()}, role="economics")
    b = d.store.add_plan("actions", {"actions": trade()}, role="economics", after_plan=a)
    run(d, 100)
    assert status(d, a) == "dispatched" and status(d, b) == "pending"
    run(d, 101)
    assert len(d.client.calls) == 1  # b held: a has no receipts yet
    asyncio.run(d.on_packets([receipt()]))
    run(d, 102)
    assert status(d, a) == "dispatched" and len(d.client.calls) == 1  # 1 of 2 receipts
    asyncio.run(d.on_packets([receipt(seq=2)]))
    assert status(d, a) == "done"
    run(d, 103)
    assert status(d, b) == "dispatched" and len(d.client.calls) == 2


def test_failed_receipt_blocks_dependents(tmp_path):
    d = make(tmp_path)
    a = d.store.add_plan("actions", {"actions": trade()}, role="economics")
    b = d.store.add_plan("actions", {"actions": trade()}, role="economics", after_plan=a)
    run(d, 100)
    asyncio.run(d.on_packets([receipt(ok=False)]))
    assert status(d, a) == "failed"
    run(d, 105)
    assert status(d, b) == "blocked" and len(d.client.calls) == 1


def test_cash_floor_blocks(tmp_path):
    d = make(tmp_path, cash=1_200_000.0)
    a = d.store.add_plan("actions", {"actions": trade()}, role="economics", est_cost_usd=300_000)
    run(d, 100)
    assert status(d, a) == "blocked" and d.client.calls == []
    assert d.store.query("SELECT rule FROM decisions")[0]["rule"] == "blocked:cash_floor"


def test_role_scope_blocks(tmp_path):
    d = make(tmp_path)
    a = d.store.add_plan("actions", {"actions": trade()}, role="site")
    run(d, 100)
    assert status(d, a) == "blocked" and d.client.calls == []


def test_proposed_plans_are_never_dispatched(tmp_path):
    d = make(tmp_path)
    a = d.store.add_plan("actions", {"actions": trade()}, role="economics", status="proposed")
    run(d, 100)
    assert status(d, a) == "proposed" and d.client.calls == []


def test_only_one_live_writer(tmp_path):
    st = Store(tmp_path / "t.db")
    g1 = Governor(st, cash_floor=0, writer_id="w1", live=True)
    g2 = Governor(st, cash_floor=0, writer_id="w2", live=True)
    assert g1.renew_lease() and not g2.renew_lease()
    pid = st.add_plan("actions", {"actions": trade()})
    assert g2.check(st.plan(pid), trade(), 1, 1e9) == (False, "wait:not_the_writer")
    g1.release()
    assert g2.renew_lease()
    assert not Governor(st, cash_floor=0, writer_id="w3", live=False).renew_lease()  # dry-run never competes


def test_strategist_proposals_validated_and_stored_as_proposed(tmp_path):
    st = Store(tmp_path / "t.db")
    reply = strategist.parse('noise {"assessment": "ok", "proposals": ['
                             '{"role": "economics", "title": "buy", "rationale": "r", "est_cost_usd": 5, '
                             '"after": null, "launch": null, "actions": [{"kind": "spot_trade", "node_id": "earth", '
                             '"commodity": "lox", "delta_tonnes": 5}]},'
                             '{"role": "site", "title": "bad scope", "est_cost_usd": 0, "after": 0, "launch": '
                             '{"assembly_id": "a", "destination_node": "leo_equatorial"}, "actions": null},'
                             '{"role": "flight", "title": "go", "est_cost_usd": 0, "after": 0, "launch": '
                             '{"assembly_id": "a", "destination_node": "leo_equatorial", "max_dv_ms": null}, '
                             '"actions": null},'
                             '{"role": "flight", "title": "orphan", "est_cost_usd": 0, "after": 1, "launch": '
                             '{"assembly_id": "a", "destination_node": "leo_equatorial"}, "actions": null}]} tail')
    res = strategist.store_proposals(st, reply)
    assert [pid is not None for pid, _, _ in res] == [True, False, True, False]
    rows = st.query("SELECT * FROM plans ORDER BY id")
    assert [r["status"] for r in rows] == ["proposed", "proposed"]
    assert rows[1]["after_plan"] == rows[0]["id"] and rows[1]["role"] == "flight"
