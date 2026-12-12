"""Subsystem 1: WebSocket stream ingestor implementing the PROTOCOL_ICD §4 reconnect state machine.

  ws-ticket -> WS ?after_seq=<last> -> hello (epoch/gap checks) -> live packets
  stream_lagged or seq gap -> HTTP cursor backfill (loop while has_more)
  disconnect -> capped backoff 0.5 -> 1 -> 2 -> 5 s, fresh ticket, resume from last_seq
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

import websockets

from .client import ApiError, SpaceRaceClient
from .db import Store

log = logging.getLogger("groundseg.ingestor")

RECONNECT_BACKOFF = (0.5, 1.0, 2.0, 5.0)
PacketHandler = Callable[[list[dict]], Awaitable[None]]


class Ingestor:
    def __init__(self, client: SpaceRaceClient, store: Store):
        self.client = client
        self.store = store
        self.handlers: list[PacketHandler] = []
        self.resync_handlers: list[Callable[[str], Awaitable[None]]] = []
        self.epoch: int | None = None
        self.last_seq: int = 0
        self.current_tick: int | None = None
        self._stop = asyncio.Event()

    def subscribe(self, h: PacketHandler) -> None:
        self.handlers.append(h)

    def on_resync(self, h: Callable[[str], Awaitable[None]]) -> None:
        self.resync_handlers.append(h)

    def stop(self) -> None:
        self._stop.set()

    # ----------------------------------------------------------------- core
    async def _persist(self, epoch: int, packets: list[dict]) -> None:
        if not packets:
            return
        new = await asyncio.to_thread(self.store.ingest, epoch, packets)
        self.epoch = epoch
        self.last_seq = max(self.last_seq, max(p["seq"] for p in packets if "seq" in p))
        ticks = [p.get("tick") for p in packets if p.get("tick") is not None]
        if ticks:
            self.current_tick = max(self.current_tick or 0, max(ticks))
        if new:
            for h in self.handlers:
                try:
                    await h(new)
                except Exception:  # a broken consumer must never kill ingestion
                    log.exception("packet handler failed")

    async def _resync(self, reason: str) -> None:
        log.warning("cold-recovery resync requested: %s", reason)
        for h in self.resync_handlers:
            try:
                await h(reason)
            except Exception:
                log.exception("resync handler failed")

    async def backfill(self) -> int:
        """HTTP cursor recovery over the 16-tick ring. Returns packets fetched."""
        total = 0
        while True:
            try:
                page = await asyncio.to_thread(self.client.stream, self.last_seq, 1000)
            except ApiError as e:
                log.error("backfill failed: %s", e)
                return total
            epoch = page.get("stream_epoch", 0)
            if self.epoch is not None and epoch != self.epoch:
                await self._epoch_reset(epoch, page.get("current_tick"))
                continue
            min_avail = page.get("min_available_seq")
            if min_avail is not None and self.last_seq and min_avail > self.last_seq + 1:
                self.store.record_gap(epoch, self.last_seq + 1, min_avail - 1, page.get("current_tick"), "evicted")
                await self._resync(f"evicted seq {self.last_seq + 1}..{min_avail - 1}")
            pkts = page.get("packets") or []
            await self._persist(epoch, pkts)
            total += len(pkts)
            if not page.get("has_more") or not pkts:
                return total

    async def _epoch_reset(self, new_epoch: int, tick: int | None) -> None:
        log.warning("stream epoch reset %s -> %s", self.epoch, new_epoch)
        if self.epoch is not None:
            self.store.record_gap(self.epoch, self.last_seq, None, tick, f"epoch_reset->{new_epoch}")
        self.epoch, self.last_seq = new_epoch, 0
        self.store.set_cursor(new_epoch, 0, tick)
        await self._resync("epoch_reset")

    async def _handle_hello(self, hello: dict) -> bool:
        """Returns True if the connection must be re-opened (cursor moved)."""
        self.store.record_epoch(hello)
        self.current_tick = hello.get("current_tick")
        new_epoch = hello.get("stream_epoch", 0)
        latest = hello.get("latest_seq", 0)
        if self.epoch is None:
            self.epoch = new_epoch
            self.store.set_cursor(new_epoch, self.last_seq, self.current_tick)
        elif new_epoch != self.epoch or latest < self.last_seq:
            await self._epoch_reset(new_epoch, self.current_tick)
            return True
        evicted = hello.get("buffer_evicted_before_seq")
        if evicted is not None and self.last_seq > 0 and evicted > self.last_seq + 1:
            self.store.record_gap(new_epoch, self.last_seq + 1, evicted - 1, self.current_tick, "evicted_on_hello")
            await self._resync(f"evicted before seq {evicted}")
        log.info("hello epoch=%s tick=%s latest_seq=%s resume_from=%s", new_epoch, self.current_tick, latest,
                 self.last_seq)
        return False

    async def _session(self) -> None:
        ticket = await asyncio.to_thread(self.client.ws_ticket)
        url = f"{self.client.cfg.ws_url}/ws/company/stream?ticket={ticket}&after_seq={self.last_seq}"
        async with websockets.connect(url, max_size=64 * 1024 * 1024, ping_interval=20, ping_timeout=20,
                                      open_timeout=15) as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if first.get("kind") != "hello":
                raise RuntimeError(f"expected hello, got {first.get('kind')}")
            if await self._handle_hello(first):
                return  # reconnect with the new cursor
            async for raw in ws:
                if self._stop.is_set():
                    return
                msg = json.loads(raw)
                kind = msg.get("kind")
                if kind == "stream_lagged":
                    log.warning("stream_lagged skipped=%s; backfilling", msg.get("skipped"))
                    await self.backfill()
                    continue
                if kind == "hello":
                    if await self._handle_hello(msg):
                        return
                    continue
                seq = msg.get("seq")
                if seq is None:
                    log.debug("control frame %s", kind)
                    continue
                if seq <= self.last_seq:
                    continue  # replay duplicate
                if self.last_seq and seq > self.last_seq + 1:
                    log.warning("seq gap %d -> %d; backfilling", self.last_seq, seq)
                    await self.backfill()
                    if seq <= self.last_seq:
                        continue
                await self._persist(self.epoch or 0, [msg])

    async def run(self) -> None:
        stored_epoch, stored_seq = self.store.cursor_state()
        self.epoch, self.last_seq = stored_epoch, stored_seq
        log.info("ingestor starting from epoch=%s seq=%s", stored_epoch, stored_seq)
        attempt = 0
        while not self._stop.is_set():
            try:
                await self._session()
                attempt = 0
            except (OSError, websockets.ConnectionClosed, asyncio.TimeoutError, ApiError, RuntimeError) as e:
                delay = RECONNECT_BACKOFF[min(attempt, len(RECONNECT_BACKOFF) - 1)]
                attempt += 1
                log.warning("stream session ended (%s: %s); reconnecting in %.1fs", type(e).__name__, e, delay)
                try:
                    await asyncio.wait_for(self._stop.wait(), delay)
                except asyncio.TimeoutError:
                    pass
