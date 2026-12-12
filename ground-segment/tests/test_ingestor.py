import asyncio
import json

import pytest
import websockets

from groundseg.db import Store
from groundseg.ingestor import Ingestor


def pulse(seq, tick=None, cash=1.0):
    tick = tick if tick is not None else seq
    return {"seq": seq, "tick": tick, "kind": "telemetry_pulse",
            "data": {"tick": tick, "cash": cash, "assemblies": [{"assembly_id": "asm-1", "node_id": "leo_return",
                                                                 "health": 0.9, "link_tier": "high_gain_pass"}],
                     "home_weather": {"clearance": "clear"}}}


class FakeCfg:
    def __init__(self, url):
        self.ws_url = url


class FakeClient:
    """Serves GET /v1/company/stream from an in-memory ring."""

    def __init__(self, ws_url, ring, epoch=0):
        self.cfg = FakeCfg(ws_url)
        self.ring = ring
        self.epoch = epoch
        self.stream_calls = []

    def ws_ticket(self):
        return "wst-test"

    def stream(self, after_seq, limit=1000):
        self.stream_calls.append(after_seq)
        pk = [p for p in self.ring if p["seq"] > after_seq][:limit]
        return {"stream_epoch": self.epoch, "current_tick": self.ring[-1]["tick"] if self.ring else 0,
                "min_available_seq": self.ring[0]["seq"] if self.ring else 0,
                "latest_seq": self.ring[-1]["seq"] if self.ring else 0,
                "has_more": len([p for p in self.ring if p["seq"] > after_seq]) > limit, "packets": pk}


def test_store_idempotent_and_fanout(tmp_path):
    st = Store(tmp_path / "t.db")
    new = st.ingest(0, [pulse(1), pulse(2)])
    assert len(new) == 2
    assert st.ingest(0, [pulse(2)]) == []  # duplicate ignored
    assert st.cursor_state() == (0, 2)
    assert st.query("SELECT COUNT(*) c FROM telemetry")[0]["c"] == 2
    assert st.query("SELECT COUNT(*) c FROM assembly_telemetry")[0]["c"] == 2
    st.ingest(0, [{"seq": 3, "tick": 3, "kind": "recon_geoscan",
                   "data": {"body_id": "moon", "cells": [{"lat_deg": 1, "lon_deg": 2, "scanned_tick": 3,
                                                          "grades": {"water_ice": 0.1}}]}},
                  {"seq": 4, "tick": 3, "kind": "action_receipt",
                   "data": {"ok": True, "summary": "x", "command_id": "cmd-1", "target_node": "llo_depot"}}])
    assert st.query("SELECT COUNT(*) c FROM geoscan_cells")[0]["c"] == 1
    assert st.query("SELECT command_id FROM command_queue")[0]["command_id"] == "cmd-1"
    # new epoch: same seq numbers are distinct rows
    st.ingest(1, [pulse(1, tick=50)])
    assert st.cursor_state() == (1, 1)
    assert st.query("SELECT COUNT(*) c FROM packets")[0]["c"] == 5


async def _serve(frames_per_conn):
    """Start a WS server that sends scripted frames per connection; returns (server, url, seen_urls)."""
    seen = []
    conns = iter(frames_per_conn)

    async def handler(ws):
        seen.append(ws.request.path)
        try:
            frames = next(conns)
        except StopIteration:
            await asyncio.sleep(10)
            return
        for f in frames:
            await ws.send(json.dumps(f))
        await asyncio.sleep(0.2)

    server = await websockets.serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"ws://127.0.0.1:{port}", seen


def hello(epoch, latest, evicted=None, tick=100):
    return {"kind": "hello", "stream_epoch": epoch, "latest_seq": latest, "current_tick": tick,
            "min_available_seq": max(0, latest - 16), "buffer_evicted_before_seq": evicted}


@pytest.mark.asyncio
async def test_live_ws_gap_backfill_and_reconnect(tmp_path):
    ring = [pulse(i) for i in range(1, 11)]
    frames = [
        [hello(0, 5), pulse(1), pulse(2), pulse(3), pulse(6)],  # gap 3 -> 6 triggers HTTP backfill
        [hello(0, 10), pulse(10), {"kind": "stream_lagged", "skipped": 3}],
    ]
    server, url, seen = await _serve(frames)
    st = Store(tmp_path / "t.db")
    ing = Ingestor(FakeClient(url, ring), st)
    task = asyncio.create_task(ing.run())
    for _ in range(60):
        await asyncio.sleep(0.1)
        if st.cursor_state()[1] >= 10 and len(seen) >= 2:
            break
    ing.stop()
    await asyncio.sleep(0.6)
    task.cancel()
    server.close()
    seqs = [r["seq"] for r in st.query("SELECT seq FROM packets ORDER BY seq")]
    assert seqs == list(range(1, 11))
    assert "after_seq=0" in seen[0]
    assert any("after_seq=" in s and "after_seq=0" not in s for s in seen[1:])  # resumed from cursor


@pytest.mark.asyncio
async def test_epoch_reset_triggers_resync_and_cursor_reset(tmp_path):
    st = Store(tmp_path / "t.db")
    st.ingest(3, [pulse(i) for i in range(1, 51)])
    frames = [[hello(4, 7)], [hello(4, 7), pulse(1, tick=200), pulse(2, tick=201)]]
    server, url, seen = await _serve(frames)
    ring = [pulse(1, tick=200), pulse(2, tick=201)]
    ing = Ingestor(FakeClient(url, ring, epoch=4), st)
    reasons = []

    async def on_resync(r):
        reasons.append(r)

    ing.on_resync(on_resync)
    task = asyncio.create_task(ing.run())
    for _ in range(60):
        await asyncio.sleep(0.1)
        if st.cursor_state() == (4, 2):
            break
    ing.stop()
    await asyncio.sleep(0.6)
    task.cancel()
    server.close()
    assert st.cursor_state() == (4, 2)
    assert "epoch_reset" in reasons
    assert st.query("SELECT reason FROM gaps")[0]["reason"].startswith("epoch_reset")
    assert "after_seq=0" in seen[1]  # reconnected from scratch in the new epoch
