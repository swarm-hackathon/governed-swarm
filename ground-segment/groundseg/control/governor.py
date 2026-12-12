"""Governor: the checks every plan passes before the single writer may send it.

Concepts taken from the team's operating rules:
  * roles propose, one writer sends: each plan carries the role that proposed it, and a role may only
    propose the action kinds in its scope
  * exactly one live writer: a lease in the shared database; a second live daemon stays read-only
  * dependent steps wait for receipts: a plan with `after_plan` runs only once that plan is `done`,
    and only one plan at a time may be waiting for receipts (receipts carry no key, so order is the match)
  * cash floor: a plan whose estimated cost would take cash below the floor is blocked, not just alerted

Every decision is written to the `decisions` table and logged as one JSON line.
"""
from __future__ import annotations

import json
import logging
import sqlite3

from ..db import Store

log = logging.getLogger("groundseg.governor")

LEASE_TTL_S = 15.0
HOLD_TICKS_AFTER_FAILURE = 2

SCOPE: dict[str, set[str] | None] = {
    "manager": None,  # any kind
    "flight": {"upload_flight_software", "bind_flight_software", "launch_transit", "build_assembly",
               "refuel_assembly"},
    "economics": {"spot_trade", "post_market_order", "cancel_market_order", "refuel_assembly", "build_assembly"},
    "site": {"upload_flight_software", "bind_flight_software"},
}


class Governor:
    def __init__(self, store: Store, *, cash_floor: float, writer_id: str, live: bool):
        self.store, self.cash_floor, self.writer_id, self.live = store, cash_floor, writer_id, live
        self.is_writer = False
        self._hold_until_tick = -1
        self._last_rule: dict[int, str] = {}

    # ------------------------------------------------------- single writer
    def renew_lease(self) -> bool:
        """Call every loop. Only a live daemon competes for the lease."""
        if not self.live:
            self.is_writer = False
            return False
        got = self.store.lease_acquire(self.writer_id, LEASE_TTL_S)
        if got != self.is_writer:
            log.warning("writer lease %s (%s; holder=%s)", "acquired" if got else "not held",
                        self.writer_id, self.store.lease_holder())
        self.is_writer = got
        return got

    def release(self) -> None:
        if self.is_writer:
            self.store.lease_release(self.writer_id)
            self.is_writer = False

    # ------------------------------------------------------------- checks
    def hold_after_failure(self, tick: int) -> None:
        self._hold_until_tick = tick + HOLD_TICKS_AFTER_FAILURE

    def check(self, row: sqlite3.Row, actions: list[dict], tick: int, cash: float) -> tuple[bool, str]:
        """(allowed, rule). `blocked:` rules are final for the plan; `wait:` rules are retried next tick."""
        role = row["role"] or "manager"
        est = row["est_cost_usd"] or 0.0
        rule = "allowed"
        scope = SCOPE.get(role, set())
        out = [a["kind"] for a in actions if scope is not None and a["kind"] not in scope]
        if self.live and not self.is_writer:
            rule = "wait:not_the_writer"
        elif tick < self._hold_until_tick:
            rule = "wait:hold_after_failed_receipt"
        elif self.store.query("SELECT 1 FROM plans WHERE status='dispatched' LIMIT 1"):
            rule = "wait:earlier_plan_awaiting_receipts"
        elif row["after_plan"] is not None:
            dep = self.store.plan(row["after_plan"])
            if dep is None or dep["status"] in ("failed", "cancelled", "rejected", "blocked"):
                rule = "blocked:dependency_failed"
            elif dep["status"] != "done":
                rule = "wait:dependency_receipt"
        if rule == "allowed":
            if out:
                rule = "blocked:out_of_scope"
            elif any(a.get("weather_override") for a in actions):
                rule = "blocked:no_weather_override"
            elif est > 0 and cash - est < self.cash_floor:
                rule = "blocked:cash_floor"
        ok = rule == "allowed"
        changed = self._last_rule.get(row["id"]) != rule
        self._last_rule[row["id"]] = rule
        if changed:  # the same verdict repeats every tick; record it once
            detail = {"plan": row["id"], "kinds": [a["kind"] for a in actions], "est_cost_usd": est,
                      "cash": cash, "cash_floor": self.cash_floor, "out_of_scope": out}
            self.store.decision(tick, role, row["note"] or row["kind"], rule, ok, detail)
            log.info("%s", json.dumps({"event": "governor", "tick": tick, "role": role, "rule": rule,
                                       "allowed": ok, **detail}))
        return ok, rule
