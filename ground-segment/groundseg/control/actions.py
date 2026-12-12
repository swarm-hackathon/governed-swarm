"""Typed action builders + local schema validation (mirrors server `deny_unknown_fields`) +
deterministic idempotency keys."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from ..config import ROOT

SCHEMA_PATH = ROOT / "spacerace-docs" / "schema.json"


class ActionValidationError(ValueError):
    pass


@lru_cache(maxsize=1)
def action_schema() -> dict[str, dict]:
    s = json.loads(Path(SCHEMA_PATH).read_text())
    return {a["kind"]: a for a in s["actions"]}


def validate(action: dict) -> None:
    kind = action.get("kind")
    sch = action_schema().get(kind)
    if sch is None:
        raise ActionValidationError(f"unknown action kind {kind!r}")
    allowed = set(sch["fields"]) | {"kind"}
    unknown = set(action) - allowed
    if unknown:
        raise ActionValidationError(f"{kind}: unknown fields {sorted(unknown)} (server rejects whole batch)")
    missing = [f for f in sch["required"] if f not in action]
    if missing:
        raise ActionValidationError(f"{kind}: missing required {missing}")


def idem_key(intent: str, *parts: object) -> str:
    """Deterministic key: same intent + same parameters => same key => server dedupes retries."""
    h = hashlib.sha256(json.dumps([intent, *parts], sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"{intent}-{h}"


# --------------------------------------------------------------- builders
def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def upload_flight_software(name: str, phase: str, source: str) -> dict:
    return {"kind": "upload_flight_software", "name": name, "phase": phase, "source": source}


def bind_flight_software(assembly_id: str, phase: str, program_id: str) -> dict:
    return {"kind": "bind_flight_software", "assembly_id": assembly_id, "phase": phase, "program_id": program_id}


def build_assembly(blueprint_id: str, node_id: str, label: str | None = None, insured: bool | None = None) -> dict:
    return _clean({"kind": "build_assembly", "blueprint_id": blueprint_id, "node_id": node_id, "label": label,
                   "insured": insured})


def spot_trade(node_id: str, commodity: str, delta_tonnes: float) -> list[dict]:
    """Splits orders > 500 t into multiple legal actions."""
    out, left = [], delta_tonnes
    while abs(left) > 1e-9:
        q = max(-500.0, min(500.0, left))
        out.append({"kind": "spot_trade", "node_id": node_id, "commodity": commodity, "delta_tonnes": round(q, 4)})
        left -= q
    return out


def refuel_assembly(assembly_id: str, **tonnes: float) -> dict:
    a = {"kind": "refuel_assembly", "assembly_id": assembly_id}
    for k, v in tonnes.items():
        if v:
            a[f"{k}_tonnes"] = round(v, 4)
    return a


def launch_transit(assembly_id: str, destination_node: str, *, launch_azimuth_deg: float | None = None,
                   tof_hours: float | None = None, cargo: dict | None = None, kits: list | None = None,
                   transfer_mode: str | None = None, weather_override: bool | None = None) -> dict:
    return _clean({"kind": "launch_transit", "assembly_id": assembly_id, "destination_node": destination_node,
                   "launch_azimuth_deg": None if launch_azimuth_deg is None else round(launch_azimuth_deg, 4),
                   "tof_hours": None if tof_hours is None else round(tof_hours, 4), "cargo": cargo, "kits": kits,
                   "transfer_mode": transfer_mode, "weather_override": weather_override})


def propellant_split(stages: list[dict]) -> dict[str, float]:
    """Tonnes of each commodity needed to fill all stages (PHYSICS_SPEC stoichiometry)."""
    from ..astro.constants import PROPELLANTS
    need: dict[str, float] = {}
    for s in stages:
        _, _, lox_frac, fuel, _ = PROPELLANTS[s["propellant"]]
        m = s["propellant_mass_t"]
        if lox_frac > 0:
            need["lox"] = need.get("lox", 0.0) + m * lox_frac
        need[fuel] = need.get(fuel, 0.0) + m * (1 - lox_frac)
    return {k: round(v, 3) for k, v in need.items()}
