"""Free local checks for onboard site software, before paying $750 on the autonomy stand.

Lints the Python subset, then drives step_site through hand-built hazard cases and checks
the reflex each one must trigger. This does not model the server's physics.

Run:  python3 -m swarm.sitecheck
"""
import math
import sys
from swarm.agents import site

BASE = {"tick": 1, "health": 1.0, "edac_seu_count": 0, "repair_parts_needed_t": 0.0, "sel_latched": False,
        "collision_risk_pct": 0.0, "in_conjunction": False, "battery_pct": 0.9, "cme_eta_ticks": -1.0,
        "flare_active": False, "solar_flux": 1.0, "bus_temp_k": 295.0, "lox_ullage_kpa": 110.0,
        "lh2_ullage_kpa": 110.0, "lch4_ullage_kpa": 110.0, "solar_dust_coat": 0.0, "auger_glaze_mm": 0.0,
        "solar_gen_kw": 240.0, "nuclear_gen_kw": 0.0, "base_draw_kw": 6.0, "full_duty_draw_kw": 186.0}
RANGES = {"duty_cycle": (0.0, 1.5), "heater_kw": (0.0, 150.0), "cryocooler_kw": (0.0, 120.0),
          "bakeout_kw": (0.0, 50.0), "eds_dust_sweep_kw": (0.0, 25.0), "drill_rpm": (-120.0, 180.0)}
CASES = [
    ("nominal", {}, lambda c: c["duty_cycle"] == 1.0 and not c.get("evade_conjunction")),
    ("latch-up", {"sel_latched": True}, lambda c: c.get("avionics_power_cycle") and c["duty_cycle"] == 0.0),
    ("memory errors", {"edac_seu_count": 8}, lambda c: c["edac_scrub"]),
    ("debris risk", {"collision_risk_pct": 4.0}, lambda c: c.get("evade_conjunction")),
    ("in conjunction", {"in_conjunction": True}, lambda c: c.get("evade_conjunction")),
    ("CME inbound", {"cme_eta_ticks": 1.0}, lambda c: c["duty_cycle"] <= 0.15),
    ("flare", {"flare_active": True}, lambda c: c["duty_cycle"] <= 0.15),
    ("flat battery, weak sun", {"battery_pct": 0.0, "solar_gen_kw": 60.0}, lambda c: 0.2 < c["duty_cycle"] < 0.3),
    ("flat battery, eclipse", {"battery_pct": 0.0, "solar_gen_kw": 0.0}, lambda c: c["duty_cycle"] == 0.0),
    ("half battery, weak sun", {"battery_pct": 0.4, "solar_gen_kw": 8.0}, lambda c: c["duty_cycle"] == 0.35),
    ("night, warm bus", {"battery_pct": 0.9, "solar_gen_kw": 0.0, "bus_temp_k": 260.0, "dep_rare_earths": 0.03},
     lambda c: c["duty_cycle"] == 0.0 and c["heater_kw"] == 0.0 and c["coolant_loop"] == "stowed"),
    ("night, cold bus", {"battery_pct": 0.5, "solar_gen_kw": 0.0, "bus_temp_k": 232.0},
     lambda c: c["duty_cycle"] == 0.0 and 30.0 < c["heater_kw"] <= 60.0),
    ("night, dusty and glazed", {"battery_pct": 0.9, "solar_gen_kw": 0.0, "solar_dust_coat": 0.3, "auger_glaze_mm": 1.5},
     lambda c: "eds_dust_sweep_kw" not in c and "bakeout_kw" not in c),
    ("day on the rim, half sun", {"battery_pct": 0.9, "solar_gen_kw": 110.0, "dep_rare_earths": 0.03},
     lambda c: c["duty_cycle"] == 1.0 and c.get("extract_target") == "rare_earths"),
    ("flat battery + cryo", {"battery_pct": 0.0, "lox_ullage_kpa": 240.0, "solar_gen_kw": 120.0},
     lambda c: c["cryocooler_kw"] == 70.0 and c["duty_cycle"] < 0.25),
    ("cold bus", {"bus_temp_k": 230.0}, lambda c: c["heater_kw"] > 0 and c["coolant_loop"] == "stowed"),
    ("warm bus 340 K", {"bus_temp_k": 340.0}, lambda c: c["duty_cycle"] <= 0.60 and c["coolant_loop"] == "dual"),
    ("hot bus 361 K", {"bus_temp_k": 361.0}, lambda c: c["duty_cycle"] == 0.0),
    ("cryo overpressure", {"lh2_ullage_kpa": 260.0}, lambda c: c["cryocooler_kw"] > 0),
    ("damaged, parts needed", {"health": 0.8, "repair_parts_needed_t": 0.5}, lambda c: c["auto_repair"]),
    ("orbit: no mining commands", {}, lambda c: "extract_target" not in c and "recipe" not in c),
    ("rig on a rare-earth deposit", {"dep_rare_earths": 0.03},
     lambda c: c.get("extract_target") == "rare_earths" and "recipe" not in c),
    ("rig with a batch of ore", {"dep_rare_earths": 0.03, "inv_rare_earths": 2.0},
     lambda c: c.get("extract_target") == "rare_earths" and c.get("recipe") == "refine_rare_earths"),
    ("rig, glazed auger", {"dep_rare_earths": 0.03, "auger_glaze_mm": 1.2},
     lambda c: c.get("bakeout_kw", 0) > 0 and c.get("drill_rpm", 0) < 0),
    ("Loop-A slow leak, 140 kPa", {"loop_a_kpa": 140.0, "loop_b_kpa": 160.0}, lambda c: c["coolant_loop"] == 2),
    ("Loop-B leaking", {"loop_a_kpa": 250.0, "loop_b_kpa": 120.0}, lambda c: c["coolant_loop"] == 1),
    ("both loops low", {"loop_a_kpa": 120.0, "loop_b_kpa": 125.0}, lambda c: c["coolant_loop"] == "dual"),
    ("heat over radiators", {"bus_temp_k": 310.0, "heat_gen_kw": 200.0, "heat_reject_kw": 150.0},
     lambda c: abs(c["duty_cycle"] - 0.75) < 1e-6),
    ("warm bus 334 K taper", {"bus_temp_k": 334.0}, lambda c: c["duty_cycle"] <= 0.5),
    ("hot spent stage venting", {"bus_temp_k": 350.0, "lox_ullage_kpa": 280.0, "fuel_lox_t": 3.0},
     lambda c: c.get("vent", {}).get("lox") == 3.0),
    ("cool tanks never vent", {"lox_ullage_kpa": 280.0, "fuel_lox_t": 3.0}, lambda c: "vent" not in c),
    ("flare scrubs memory", {"flare_active": True}, lambda c: c["edac_scrub"]),
    ("repair power", {"health": 0.8, "repair_parts_needed_t": 0.5}, lambda c: c.get("repair_kw") == 12.0),
    ("high risk, low battery reserve", {"collision_risk_pct": 38.0, "battery_pct": 0.35, "solar_gen_kw": 240.0},
     lambda c: c["duty_cycle"] <= 0.35 and c.get("evade_conjunction")),
    ("high risk, full battery", {"collision_risk_pct": 38.0}, lambda c: c["duty_cycle"] == 1.0),
    ("repair at 95%", {"health": 0.95, "repair_parts_needed_t": 0.2}, lambda c: c["auto_repair"]),
    ("hot stage, lox stock at node", {"bus_temp_k": 350.0, "lox_ullage_kpa": 280.0, "fuel_lox_t": 3.0, "inv_lox": 5.0},
     lambda c: "vent" not in c),
    ("night, hot bus keeps radiators", {"battery_pct": 0.9, "solar_gen_kw": 0.0, "bus_temp_k": 320.0},
     lambda c: c["duty_cycle"] == 0.0 and c["coolant_loop"] == "dual"),
    ("missing telemetry keys", None, lambda c: c["enabled"]),
]


def main():
    name, src = site.program()
    problems = site.lint(src)
    if problems:
        sys.exit("LINT FAIL:\n  " + "\n  ".join(problems))
    env = {"clamp": lambda x, lo, hi: max(lo, min(hi, x)), "min": min, "max": max, "abs": abs, "math": math}
    exec(compile(src, "site_fdir", "exec"), env)
    step, mem, bad = env["step_site"], {}, 0
    for label, change, expect in CASES:
        telem = {} if change is None else dict(BASE, **change)
        cmd = step(telem, mem)
        in_range = all(lo <= cmd[k] <= hi for k, (lo, hi) in RANGES.items() if k in cmd)
        ok = bool(expect(cmd)) and in_range
        bad += not ok
        print("%-4s %-24s duty=%.2f %s" % ("ok" if ok else "FAIL", label, cmd["duty_cycle"],
              {k: v for k, v in cmd.items() if k not in ("duty_cycle", "enabled") and v not in (False, 0.0)}))
    print("%s (%d bytes): lint OK, %d/%d cases pass" % (name, len(src.encode()), len(CASES) - bad, len(CASES)))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
