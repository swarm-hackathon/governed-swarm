"""Free local checks for the Debris Shield site program (swarm/onboard/debris_shield.py). $0.

    python -m swarm.shieldcheck
"""
import math
import sys
from pathlib import Path

from swarm.agents import site

SRC = Path(__file__).parent / "onboard" / "debris_shield.py"
BASE = {"health": 1.0, "collision_risk_pct": 0.0, "in_conjunction": False, "battery_pct": 0.9, "bus_temp_k": 295.0,
        "cme_eta_ticks": -1.0, "flare_active": False, "sel_latched": False, "edac_seu_count": 0,
        "repair_parts_needed_t": 0.0, "loop_a_kpa": 250.0, "loop_b_kpa": 250.0}
CASES = [
    ("nominal", {}, lambda c: c["duty_cycle"] == 1.0 and not c.get("evade_conjunction")),
    ("low debris risk 0.8%", {"collision_risk_pct": 0.8}, lambda c: c.get("evade_conjunction")),
    ("debris wave 100%", {"collision_risk_pct": 100.0}, lambda c: c.get("evade_conjunction")),
    ("conjunction, zero risk", {"in_conjunction": True}, lambda c: c.get("evade_conjunction")),
    ("latch-up during wave", {"sel_latched": True, "collision_risk_pct": 100.0},
     lambda c: c.get("avionics_power_cycle") and c.get("evade_conjunction")),
    ("hit, 93% health, parts", {"health": 0.93, "repair_parts_needed_t": 0.4}, lambda c: c.get("auto_repair")),
    ("wave + low battery", {"collision_risk_pct": 100.0, "battery_pct": 0.3}, lambda c: c["duty_cycle"] <= 0.35),
    ("Loop-A leak", {"loop_a_kpa": 140.0, "loop_b_kpa": 250.0}, lambda c: c["coolant_loop"] == 2),
    ("Loop-B leak", {"loop_a_kpa": 250.0, "loop_b_kpa": 120.0}, lambda c: c["coolant_loop"] == 1),
    ("CME inbound", {"cme_eta_ticks": 1.0}, lambda c: c["duty_cycle"] <= 0.15 and c["edac_scrub"]),
    ("heat over radiators", {"bus_temp_k": 310.0, "heat_gen_kw": 200.0, "heat_reject_kw": 150.0},
     lambda c: abs(c["duty_cycle"] - 0.75) < 1e-6),
    ("runaway 345 K", {"bus_temp_k": 345.0}, lambda c: c["duty_cycle"] == 0.0),
    ("cold bus", {"bus_temp_k": 230.0}, lambda c: c["heater_kw"] > 0 and c["coolant_loop"] == "stowed"),
    ("hot spent stage", {"bus_temp_k": 340.0, "lox_ullage_kpa": 280.0, "fuel_lox_t": 3.0},
     lambda c: c.get("vent", {}).get("lox") == 3.0),
    ("hot stage, lox stock at node", {"bus_temp_k": 340.0, "lox_ullage_kpa": 280.0, "fuel_lox_t": 3.0, "inv_lox": 5.0},
     lambda c: "vent" not in c),
    ("missing telemetry keys", None, lambda c: c["enabled"]),
]


def main():
    src = SRC.read_text()
    problems = site.lint(src)
    if problems:
        sys.exit("LINT FAIL:\n  " + "\n  ".join(problems))
    env = {"clamp": lambda x, lo, hi: max(lo, min(hi, x)), "min": min, "max": max, "abs": abs, "math": math}
    exec(compile(src, "debris_shield", "exec"), env)
    step, bad = env["step_site"], 0
    for label, change, expect in CASES:
        mem = {}
        cmd = step({} if change is None else dict(BASE, **change), mem)
        ok = bool(expect(cmd)) and 0.0 <= cmd["duty_cycle"] <= 1.5
        bad += not ok
        print("%-4s %s" % ("ok" if ok else "FAIL", label))
    print("debris_shield (%d bytes): lint OK, %d/%d cases pass" % (len(src.encode()), len(CASES) - bad, len(CASES)))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
