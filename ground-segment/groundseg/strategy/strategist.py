"""Strategy layer: Claude proposes plans between phases. It never sends anything.

  * runs on demand (`groundseg strategize`), never inside the 1 s control loop
  * every model call goes through one client; when DURABLE_API_URL and DURABLE_API_KEY are set that
    client points at the Durable API, otherwise the Anthropic SDK uses its normal credentials
  * output is a list of role-tagged proposals, validated against the action schema and the role scopes,
    then stored as plans with status `proposed`; the manager approves them (`groundseg approve`) and
    only the single writer (the daemon) dispatches them, through the governor
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import anthropic

from ..config import Config
from ..control import actions as A
from ..control.governor import SCOPE
from ..db import Store

log = logging.getLogger("groundseg.strategist")

DOCS = Path(__file__).resolve().parent.parent.parent / "spacerace-docs"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM = """You are the mission manager for the company "Durable Dudes" in the Space Race simulation.
You set strategy between phases; deterministic code flies the vehicles and one writer process sends
every action. You propose plans. A human manager approves them, and a governor then checks role
scope, the cash floor and receipt ordering before anything is sent.

Goal: maximise net economic value by the end of the match while never dropping below the cash floor.

Roles and the action kinds each may propose:
{scopes}

Reply with one JSON object and nothing else:
{{"assessment": "<where the company stands, 2-4 sentences>",
  "proposals": [
    {{"role": "flight|economics|site|manager",
      "title": "<short>",
      "rationale": "<why now, with the numbers>",
      "est_cost_usd": <number>,
      "after": <index of an earlier proposal in this list whose receipts must come back first, or null>,
      "launch": {{"assembly_id": "<id or label>", "destination_node": "<node>", "max_dv_ms": <number or null>}} or null,
      "actions": [<action objects exactly as in the action reference>] or null
    }}]}}
Each proposal has either "launch" (the daemon computes azimuth or time of flight and waits for weather)
or "actions", not both. Order dependent steps with "after". Propose nothing if holding is the best move.

Action reference:
{actions_ref}
"""


def _client(cfg: Config) -> tuple[anthropic.Anthropic, bool]:
    key = os.environ.get("DURABLE_API_KEY")
    if cfg.durable_api_url and key:
        return anthropic.Anthropic(base_url=cfg.durable_api_url, api_key=key), True
    return anthropic.Anthropic(), False


def brief(store: Store, cfg: Config) -> dict:
    """What the model sees. Built only from our own database; no metered pulls."""
    plans = [dict(r) for r in store.query(
        "SELECT id, kind, role, status, note, est_cost_usd FROM plans ORDER BY id DESC LIMIT 20")]
    alerts = [dict(r) for r in store.query(
        "SELECT tick, severity, source, message FROM alerts ORDER BY id DESC LIMIT 15")]
    return {"telemetry": store.latest_telemetry(), "cash_floor_usd": cfg.cash_floor,
            "market_macro": store.latest_snapshot("market_macro"), "rfps": store.latest_snapshot("rfps"),
            "leaderboard": store.latest_snapshot("leaderboard"), "plans": plans, "recent_alerts": alerts}


def ask(cfg: Config, state: dict) -> dict:
    client, via_durable = _client(cfg)
    scopes = "\n".join(f"- {r}: {'any' if k is None else ', '.join(sorted(k))}" for r, k in SCOPE.items())
    system = SYSTEM.format(scopes=scopes, actions_ref=(DOCS / "ACTIONS_REF.md").read_text())
    kw: dict = dict(
        model=cfg.strategist_model, max_tokens=32000,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "high"},
        messages=[{"role": "user", "content": "Current state:\n" + json.dumps(state, sort_keys=True)}],
    )
    if not via_durable:  # the gateway may not accept beta fields; direct calls get refusal fallbacks
        kw.update(betas=[FALLBACK_BETA], fallbacks="default")
    with client.beta.messages.stream(**kw) as stream:
        msg = stream.get_final_message()
    log.info("%s", json.dumps({"event": "strategist_call", "model": msg.model, "via_durable": via_durable,
                               "stop_reason": msg.stop_reason, "input_tokens": msg.usage.input_tokens,
                               "output_tokens": msg.usage.output_tokens, "request_id": msg._request_id}))
    if msg.stop_reason == "refusal":
        raise RuntimeError("model declined the request")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("reply was cut off at max_tokens")
    return parse("".join(b.text for b in msg.content if b.type == "text"))


def parse(text: str) -> dict:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("no JSON object in the model reply")
    return json.loads(text[a:b + 1])


def check_proposal(p: dict) -> list[str]:
    """Problems that make a proposal unusable. Empty list means it may be stored."""
    probs = []
    role = p.get("role")
    if role not in SCOPE:
        probs.append(f"unknown role {role!r}")
    launch, acts = p.get("launch"), p.get("actions")
    if bool(launch) == bool(acts):
        probs.append("needs exactly one of launch / actions")
    if launch and not (launch.get("assembly_id") and launch.get("destination_node")):
        probs.append("launch needs assembly_id and destination_node")
    scope = SCOPE.get(role)
    for a in acts or []:
        try:
            A.validate(a)
        except A.ActionValidationError as e:
            probs.append(str(e))
            continue
        if scope is not None and a["kind"] not in scope:
            probs.append(f"{a['kind']} is outside the {role} scope")
        if a.get("weather_override"):
            probs.append("weather_override is not allowed")
    if launch and scope is not None and "launch_transit" not in scope:
        probs.append(f"launch is outside the {role} scope")
    if not isinstance(p.get("est_cost_usd", 0), (int, float)) or p.get("est_cost_usd", 0) < 0:
        probs.append("est_cost_usd must be a non-negative number")
    return probs


def store_proposals(store: Store, reply: dict) -> list[tuple[int | None, dict, list[str]]]:
    """Stores valid proposals as `proposed` plans. A proposal that depends on a dropped one is dropped."""
    out, ids = [], {}
    for i, p in enumerate(reply.get("proposals") or []):
        probs = check_proposal(p)
        after = p.get("after")
        if after is not None and after not in ids:
            probs.append(f"depends on proposal {after}, which was not stored")
        if probs:
            out.append((None, p, probs))
            continue
        note = f"{p.get('title', '')}: {p.get('rationale', '')}"[:400]
        common = dict(note=note, role=p["role"], est_cost_usd=float(p.get("est_cost_usd") or 0),
                      after_plan=ids.get(after), status="proposed")
        if p.get("launch"):
            lp = {k: v for k, v in p["launch"].items() if v is not None}
            pid = store.add_plan("launch", lp, **common)
        else:
            pid = store.add_plan("actions", {"intent": f"strategy-{p['role']}", "actions": p["actions"]}, **common)
        ids[i] = pid
        out.append((pid, p, []))
    return out


def run(cfg: Config, store: Store) -> tuple[str, list]:
    reply = ask(cfg, brief(store, cfg))
    store.snapshot("strategist_reply", reply)
    return reply.get("assessment", ""), store_proposals(store, reply)
