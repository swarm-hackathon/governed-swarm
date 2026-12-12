"""Subsystem 4: deterministic fast-loop control daemon (1 s cadence).

  * runs the stream ingestor (subsystem 1) in-process
  * maintains a world model from telemetry_pulse packets (never polls /state)
  * executes `plans` queued by the strategic layer when weather / link / window allow
  * dispatches actions with deterministic idempotency keys through an outbox (dry-run unless LIVE)
  * raises alerts on events / faults, records public market data every few ticks
  * cold-recovery resync only within the free DSN quota
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from ..astro.ephemeris import Ephemeris
from ..astro.launch import azimuth_for_node
from ..astro.planner import TransferPlanner
from ..client import ApiError, SpaceRaceClient
from ..config import Config
from ..db import Store
from ..ingestor import Ingestor
from . import actions as A
from .governor import Governor

log = logging.getLogger("groundseg.daemon")

MARKET_EVERY_TICKS = 8
LEADERBOARD_EVERY_TICKS = 32
ALERT_DEDUP_TICKS = 16
RECEIPT_TIMEOUT_TICKS = 8


@dataclass
class World:
    tick: int = 0
    cash: float = 0.0
    credit_debt: float = 0.0
    home_spaceport_id: str = ""
    home_weather: dict = field(default_factory=dict)
    assemblies: dict[str, dict] = field(default_factory=dict)
    command_queue_len: int = 0
    in_transit_count: int = 0

    def apply_pulse(self, d: dict) -> None:
        self.tick = d.get("tick", self.tick)
        self.cash = d.get("cash", self.cash)
        self.credit_debt = d.get("credit_debt", self.credit_debt)
        self.home_spaceport_id = d.get("home_spaceport_id", self.home_spaceport_id)
        self.home_weather = d.get("home_weather") or self.home_weather
        self.command_queue_len = d.get("command_queue_len", 0)
        self.in_transit_count = d.get("in_transit_count", 0)
        self.assemblies = {a["assembly_id"]: a for a in d.get("assemblies") or [] if a.get("assembly_id")}

    def find_assembly(self, ref: str) -> dict | None:
        if ref in self.assemblies:
            return self.assemblies[ref]
        for a in self.assemblies.values():
            if a.get("label") == ref:
                return a
        return None


class Dispatcher:
    def __init__(self, client: SpaceRaceClient, store: Store, live: bool):
        self.client, self.store, self.live = client, store, live

    async def submit(self, intent: str, actions: list[dict], key: str, tick: int | None) -> str:
        """Returns outbox status. Same key is never sent twice."""
        prior = self.store.outbox_get(key)
        if prior is not None and (prior["status"] in ("sent", "rejected") or
                                  (prior["status"] == "dry_run" and not self.live)):
            return prior["status"]
        for a in actions:
            A.validate(a)
        if not self.live:
            log.info("[DRY-RUN] %s key=%s actions=%s", intent, key, json.dumps(actions)[:400])
            self.store.outbox_put(key, tick, intent, actions, "dry_run")
            return "dry_run"
        self.store.outbox_put(key, tick, intent, actions, "planned")
        try:
            resp = await asyncio.to_thread(self.client.submit_actions, actions, key)
        except ApiError as e:
            status = "rejected" if e.status in (400, 404, 409) else "error"
            log.error("submit %s failed: %s", intent, e)
            self.store.outbox_put(key, tick, intent, actions, status, e.body)
            return status
        log.info("submitted %s key=%s resp=%s", intent, key, resp)
        self.store.outbox_put(key, tick, intent, actions, "sent", resp)
        return "sent"


class Daemon:
    def __init__(self, cfg: Config, *, ingest_only: bool = False):
        self.cfg = cfg
        self.store = Store(cfg.db_path)
        self.client = SpaceRaceClient(cfg, source="daemon")
        self.ingestor = Ingestor(self.client, self.store)
        self.dispatch = Dispatcher(self.client, self.store, cfg.live)
        self.gov = Governor(self.store, cash_floor=cfg.cash_floor, writer_id=cfg.writer_id, live=cfg.live)
        self.world = World()
        self.ingest_only = ingest_only
        self.eph: Ephemeris | None = None
        self.planner: TransferPlanner | None = None
        self.catalog: dict | None = None
        self._last_tick_processed = -1
        self._last_market_tick = -10 ** 9
        self._last_lb_tick = -10 ** 9
        self._alert_seen: dict[str, int] = {}
        self._stop = asyncio.Event()

    # ---------------------------------------------------------- bootstrap
    async def bootstrap(self) -> None:
        who = await asyncio.to_thread(self.client.whoami)
        self.world.tick = who["tick"]
        self.world.cash = who["cash_usd"]
        self.world.home_spaceport_id = who["home_spaceport_id"]
        log.info("whoami %s (%s) tick=%s cash=$%.0f home=%s live=%s", who["name"], who["company_id"], who["tick"],
                 who["cash_usd"], who["home_spaceport_id"], self.cfg.live)
        self.catalog = await asyncio.to_thread(self.client.catalog)
        self.store.snapshot("catalog", self.catalog, self.catalog.get("tick"))
        self.eph = Ephemeris(self.catalog)
        self.planner = TransferPlanner(self.eph)
        last = self.store.latest_telemetry()
        if last:
            self.world.apply_pulse(last)

    # ------------------------------------------------------------ packets
    async def on_packets(self, packets: list[dict]) -> None:
        for p in packets:
            k, d = p["kind"], p.get("data") or {}
            if k == "telemetry_pulse":
                self.world.apply_pulse(d)
            elif k == "action_receipt":
                self._match_receipt(p)
                if not d.get("ok"):
                    self._alert("warning", "receipt", f"action failed: {d.get('summary')}", key=f"rcpt-{p['seq']}")
            elif k == "event":
                sev = d.get("severity", "info")
                if sev in ("warning", "critical", "error"):
                    self._alert(sev, d.get("category", "event"), d.get("message", ""), key=f"evt-{p['seq']}")
            elif k == "flight_playback":
                self._alert("info", "flight", f"{d.get('phase')} {d.get('outcome')}: {d.get('diagnostic')}",
                            key=f"flt-{d.get('id')}")
            elif k == "dm_received":
                self._alert("info", "dm", f"DM from {d.get('sender_id')} [{d.get('topic')}]: {d.get('body')}",
                            key=f"dm-{d.get('id')}")

    def _match_receipt(self, p: dict) -> None:
        """Receipts carry no idempotency key. The governor lets only one plan wait for receipts at a
        time, so each receipt belongs to the oldest dispatched plan."""
        d = p.get("data") or {}
        summary = (d.get("summary") or "")[:300]
        rows = self.store.query("SELECT * FROM plans WHERE status='dispatched' ORDER BY id LIMIT 1")
        if not rows:
            if not self.dispatch.live:
                self._alert("info", "writer", f"receipt seen while we are read-only (another writer is active): "
                                              f"{summary[:120]}", key="foreign-writer")
            return
        row = rows[0]
        if not d.get("ok"):
            self.store.set_plan_status(row["id"], "failed", summary)
            self.gov.hold_after_failure(self.world.tick)
            return
        got, want = self.store.add_receipt(row["id"])
        if got >= want:
            self.store.set_plan_status(row["id"], "done", summary)

    def _alert(self, severity: str, source: str, message: str, key: str | None = None) -> None:
        key = key or f"{source}:{message}"
        last = self._alert_seen.get(key)
        if last is not None and self.world.tick - last < ALERT_DEDUP_TICKS:
            return
        self._alert_seen[key] = self.world.tick
        self.store.alert(self.world.tick, severity, source, message)
        (log.warning if severity != "info" else log.info)("ALERT[%s] %s: %s", severity, source, message)

    async def on_resync(self, reason: str) -> None:
        """Cold-recovery snapshot, but only inside the free compact quota (2 per 16 ticks)."""
        used = self.store.metered_since("telemetry_compact", self.world.tick - 16)
        if used >= 1:  # keep one free pull in reserve for operators
            self._alert("warning", "resync", f"resync needed ({reason}) but skipping to stay in free DSN quota")
            return
        try:
            snap = await asyncio.to_thread(self.client.telemetry, True)
        except ApiError as e:
            log.error("resync failed: %s", e)
            return
        self.store.metered("telemetry_compact", self.world.tick)
        self.store.snapshot("telemetry_compact", snap, snap.get("tick"))
        log.info("cold-recovery compact snapshot stored (%s)", reason)

    # ----------------------------------------------------------- policies
    async def run_policies(self) -> None:
        tick = self.world.tick
        self._health_watch()
        self._receipt_watch(tick)
        await self._market_recorder(tick)
        if not self.ingest_only:
            await self._execute_plans(tick)

    def _health_watch(self) -> None:
        for aid, a in self.world.assemblies.items():
            if a.get("has_fault") or a.get("fault_flag"):
                self._alert("warning", "fault", f"{aid} @ {a.get('node_id')} reports a fault", key=f"fault-{aid}")
            h = a.get("health")
            if h is not None and h < 0.5:
                self._alert("warning", "health", f"{aid} health {h:.2f}", key=f"health-{aid}")
            t = a.get("bus_temp_k")
            if t is not None and (t > 345 or t < 238):
                self._alert("warning", "thermal", f"{aid} bus {t:.0f} K outside 238..345 K", key=f"thermal-{aid}")
        if self.world.cash < 250_000:
            self._alert("warning", "cash", f"cash low: ${self.world.cash:,.0f}", key="cash-low")

    def _receipt_watch(self, tick: int) -> None:
        for row in self.store.query("SELECT * FROM plans WHERE status='dispatched'"):
            sent = row["dispatched_tick"]
            if sent is not None and tick - sent > RECEIPT_TIMEOUT_TICKS:
                self._alert("warning", "plan", f"plan {row['id']} sent at tick {sent} has {row['receipts_ok']}/"
                                               f"{row['receipts_expected']} receipts; later plans are held. "
                                               f"Resolve with `groundseg plan-set {row['id']} done|failed`",
                            key=f"stall-{row['id']}")

    def _governed(self, row, actions: list[dict], tick: int) -> bool:
        ok, rule = self.gov.check(row, actions, tick, self.world.cash)
        if rule.startswith("blocked:"):
            self.store.set_plan_status(row["id"], "blocked", rule)
            self._alert("warning", "governor", f"plan {row['id']} ({row['note']}) {rule}", key=f"gov-{row['id']}")
        return ok

    async def _market_recorder(self, tick: int) -> None:
        if tick - self._last_market_tick >= MARKET_EVERY_TICKS:
            self._last_market_tick = tick
            for name, fn in (("market_macro", self.client.market_macro), ("orderbook", self.client.orderbook),
                             ("rfps", self.client.rfps), ("p2p_listings", self.client.p2p_listings),
                             ("comms", self.client.comms)):
                try:
                    self.store.snapshot(name, await asyncio.to_thread(fn), tick)
                except ApiError as e:
                    log.debug("market fetch %s failed: %s", name, e)
        if tick - self._last_lb_tick >= LEADERBOARD_EVERY_TICKS:
            self._last_lb_tick = tick
            try:
                self.store.snapshot("leaderboard", await asyncio.to_thread(self.client.leaderboard), tick)
            except ApiError:
                pass

    async def _execute_plans(self, tick: int) -> None:
        for row in self.store.pending_plans():
            if row["not_before_tick"] and tick < row["not_before_tick"]:
                continue
            params = json.loads(row["params"])
            try:
                if row["kind"] == "actions":
                    if not self._governed(row, params["actions"], tick):
                        continue
                    st = await self.dispatch.submit(params.get("intent", "plan"), params["actions"],
                                                    A.idem_key("plan", row["id"]), tick)
                    if st == "sent":  # not done until every receipt comes back ok
                        self.store.mark_dispatched(row["id"], tick, len(params["actions"]))
                    elif st != "dry_run":  # dry-run keeps the plan pending until LIVE
                        self.store.set_plan_status(row["id"], st)
                elif row["kind"] == "launch":
                    await self._try_launch(row, params, tick)
            except A.ActionValidationError as e:
                self.store.set_plan_status(row["id"], "failed", str(e))
                self._alert("warning", "plan", f"plan {row['id']} invalid: {e}")

    async def _try_launch(self, row, p: dict, tick: int) -> None:
        plan_id = row["id"]
        asm = self.world.find_assembly(p["assembly_id"])
        if asm is None or asm.get("in_transit"):
            return
        node = asm.get("node_id", "")
        dest = p["destination_node"]
        assert self.eph is not None and self.planner is not None
        kw: dict[str, Any] = {}
        if node in self.eph.spaceports:
            wx = self.world.home_weather if node == self.world.home_spaceport_id else {}
            clearance = wx.get("clearance", "unknown")
            ok = {"clear"} | ({"caution"} if p.get("allow_caution") else set())
            if clearance not in ok:
                self._alert("info", "launch", f"plan {plan_id}: holding {asm['assembly_id']} at {node} "
                                              f"({clearance}, eta {wx.get('next_clear_eta_ticks')})",
                            key=f"hold-{plan_id}")
                return
            az = azimuth_for_node(self.eph.spaceports[node], dest)
            kw["launch_azimuth_deg"] = az.azimuth_deg
            note = f"az {az.azimuth_deg:.2f} -> inc {az.achieved_inc_deg:.2f} (plane dv {az.plane_change_dv_ms:.0f} m/s)"
        else:
            best = await asyncio.to_thread(self.planner.best, node, dest, tick)
            if best is None:
                self._alert("warning", "launch", f"plan {plan_id}: no Lambert solution {node}->{dest}")
                return
            max_dv = p.get("max_dv_ms")
            if max_dv and best.dv_total_ms > max_dv:
                self._alert("info", "launch", f"plan {plan_id}: waiting for window "
                                              f"(dv {best.dv_total_ms:.0f} > {max_dv:.0f} m/s)", key=f"win-{plan_id}")
                return
            kw["tof_hours"] = best.tof_hours
            note = f"tof {best.tof_hours:.2f} h, dv {best.dv_total_ms:.0f} m/s ({best.case})"
        action = A.launch_transit(asm["assembly_id"], dest, cargo=p.get("cargo"), kits=p.get("kits"),
                                  transfer_mode=p.get("transfer_mode"), **kw)
        if not self._governed(row, [action], tick):
            return
        st = await self.dispatch.submit("launch", [action], A.idem_key("launch", plan_id), tick)
        if st == "sent":
            self.store.mark_dispatched(plan_id, tick, 1, note)
        elif st == "dry_run":
            self.store.set_plan_status(plan_id, "pending", f"[dry-run] {note}")
        else:
            self.store.set_plan_status(plan_id, st, note)
        log.info("plan %s launch %s -> %s: %s [%s]", plan_id, asm["assembly_id"], dest, note, st)

    # --------------------------------------------------------------- main
    async def run(self) -> None:
        await self.bootstrap()
        self.ingestor.subscribe(self.on_packets)
        self.ingestor.on_resync(self.on_resync)
        ing = asyncio.create_task(self.ingestor.run(), name="ingestor")
        try:
            while not self._stop.is_set():
                t0 = time.monotonic()
                self.gov.renew_lease()
                if self.world.tick != self._last_tick_processed:
                    self._last_tick_processed = self.world.tick
                    try:
                        await self.run_policies()
                    except Exception:
                        log.exception("policy loop error")
                if ing.done():
                    exc = ing.exception()
                    log.error("ingestor stopped: %s; restarting", exc)
                    ing = asyncio.create_task(self.ingestor.run(), name="ingestor")
                await asyncio.sleep(max(0.05, 1.0 - (time.monotonic() - t0)))
        finally:
            self.gov.release()
            self.ingestor.stop()
            ing.cancel()

    def stop(self) -> None:
        self._stop.set()
        self.ingestor.stop()
