"""Site agent: the payload we put in orbit and the onboard software that keeps it alive.

Proposes (action, estimated cost) pairs like the other agents. Nothing here talks to the sim.
"""
import ast
import hashlib
import os
from pathlib import Path

ONBOARD = Path(__file__).resolve().parent.parent / "onboard" / "site_fdir.py"
IMPORT_MARKUP = 1.25  # catalog economy.company.earth_import_markup

# One compute cluster with enough solar for ~0.66 sunlit LEO and one radiator.
# 10.95 t dry (starter lifter carries 13.5 t), 6 of 8 frame slots.
# Heat: 193 kW generated vs 210 kW rejected. Power: 360 kW sunlit vs 185.5 kW draw.
COMPUTE_SAT = {"name": "compute_sat_mk1", "frame": "frame_orbital",
               "modules": ["compute_cluster", "solar_array", "solar_array", "solar_array",
                           "radiator", "battery_bank"]}
# Two solar power transmitters and one radiator. 11.6 t dry, 3 of 8 slots, self-powered.
# Heat: 139 kW generated vs 258 kW rejected. Not yet built or flown.
POWER_SAT = {"name": "power_sat_mk1", "frame": "frame_orbital",
             "modules": ["solar_power_transmitter", "solar_power_transmitter", "radiator"]}
# One transmitter and one radiator. 7.8 t dry: about 3.8 t lighter, which leaves the upper stage more
# propellant for a transfer out of the LEO debris belt. Candidate only; not built or flown.
POWER_SAT_LITE = {"name": "power_sat_lite", "frame": "frame_orbital",
                  "modules": ["solar_power_transmitter", "radiator"]}
# The sim refused power_sat_mk1 on Earth (receipt, tick 2524: "requires Vacuum Orbital Shipyard ...
# use_local_fabrication=true ..."). The reason is the blueprint's vacuum_only flag, not the module type:
# power_sat_mk1 (two transmitters) is vacuum_only, while PowerSat-1T and beam_station_mk1 (one transmitter or
# beamer) are not and build on Earth (runs/telem_full.json). Designs above the size limits need the orbital route.
# Three and five transmitters share one frame and one radiator: 207 / 343 kW heat vs 294 / 366 kW rejected.
POWER_SAT_3 = {"name": "power_sat_3", "frame": "frame_orbital",
               "modules": ["solar_power_transmitter"] * 3 + ["radiator"]}
POWER_SAT_5 = {"name": "power_sat_5", "frame": "frame_orbital",
               "modules": ["solar_power_transmitter"] * 5 + ["radiator"]}
# The yard itself has no rare or semiconductor inputs, so it can be bought on Earth as a packed kit.
# 9.05 t. Power: 120 kW array (79 kW at LEO sunlight) vs 29.5 kW draw. Heat: 29 kW vs 196 kW rejected;
# without the radiator it is 29 vs 16 and the bus would climb the way the first lifter's did.
SHIPYARD = {"name": "yard_mk1", "frame": "frame_orbital",
            "modules": ["shipyard_core", "solar_array", "radiator"]}
# Fallback if Earth spot will not sell refined_rare / zero_g_semiconductors (the spot_trade spec says Earth
# sells "terrestrial propellants/alloys/parts"): add a processor and make both in orbit from rare_earths
# and silicon. 13.1 t. Power: 240 kW arrays (158 kW in LEO) vs about 113 kW. Heat: about 106 vs 196 kW.
REFINERY_YARD = {"name": "yard_refinery", "frame": "frame_orbital",
                 "modules": ["shipyard_core", "processor", "solar_array", "solar_array", "radiator"]}
# Mining rig: the only source of rare earths (Earth refused ore and refined metal at ticks 2850 and 2863,
# and no player sells either). 12.6 t, all 6 slots of the mobile frame.
# Power: 240 kW arrays at full sun vs about 130 kW with drill and refinery both running.
# Where it can live (free catalog sampled every 2 ticks over ticks 3648-3740, more than one 82-tick cycle):
#   site                  ambient  lit share  longest dark  peak sun
#   shackleton_rim         210 K    about 2/3   27 ticks      0.98   NOT HERE with one battery: 850 kWh holds a
#                                                                    heater about 10 ticks, then the bus falls
#                                                                    below the 218 K freeze limit.
#   malapert_ridge         220 K    about 3/5   25+ ticks     0.98   2 K above freezing.
#   highland_basin         240 K    about 1/2   42 ticks      0.97   first choice: cannot freeze, flat battery or not.
#   mare_tranquillitatis   250 K    about 2/5   36+ ticks     0.98   cannot freeze.
#   moon (equatorial)      240 K    about 2/5   41 ticks      0.98   cannot freeze.
# The rim has more sunlight; the choice of highland_basin is about not freezing, and it costs roughly a
# quarter of the rim's working time. Assumes the catalog ambient also holds at night (constant in the samples).
MINING_RIG = {"name": "rare_rig_mk2", "frame": "frame_mobile",
              "modules": ["extractor", "processor", "solar_array", "solar_array", "radiator", "battery_bank"]}
RIG_LABEL = "rare-rig-1"
RIG_SITE = "highland_basin"      # see the table above; not shackleton_rim
RIG_UNSAFE_SITES = ("shackleton_rim", "shackleton_crater")  # below the 218 K freeze limit when the battery is flat
YARD_LABEL = "yard-1"
BOM_FIELDS = {"fab_avionics_t": "avionics", "fab_parts_t": "structural_parts", "fab_rare_t": "refined_rare",
              "fab_semiconductors_t": "zero_g_semiconductors", "fab_thorium_t": "thorium_isotopes",
              "fab_pgms_t": "pgms"}
PAYLOAD = POWER_SAT  # first launch; the power market is ~5% full vs ~63% for compute
KIT_LABEL = os.environ.get("SWARM_KIT", "power-sat-1")
# Set SWARM_KIT to fly a kit we already hold (e.g. a licensed design built on Earth): the planner then
# skips registering and building one. SWARM_KIT_MASS_T is its mass for the flight qualification.
# LAUNCH_KITS (several kits on one lifter, see flight.kits_to_fly) also means the kits already exist.
EXISTING_KIT = bool(os.environ.get("SWARM_KIT") or os.environ.get("LAUNCH_KITS"))

BANNED = (ast.Lambda, ast.ClassDef, ast.Try, ast.With, ast.Global, ast.Nonlocal, ast.Delete,
          ast.Assert, ast.Yield, ast.YieldFrom, ast.Is, ast.IsNot, ast.ImportFrom, ast.ListComp,
          ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.JoinedStr)


def lint(source):
    """Problems with the onboard Python subset; an empty list means OK."""
    out = []
    if len(source.encode()) > 24576:
        out.append("source over 24,576 bytes")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, BANNED):
            out.append("line %s: %s not supported" % (getattr(node, "lineno", "?"), type(node).__name__))
        if isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.FloorDiv, ast.Mod, ast.Pow)):
            out.append("line %d: augmented %s not supported" % (node.lineno, type(node.op).__name__))
        if isinstance(node, (ast.Assign, ast.For)) and any(isinstance(t, ast.Tuple) for t in
                                                           (node.targets if isinstance(node, ast.Assign) else [node.target])):
            # The sim's compiler rejects "a, b = x, y" ("unexpected token Comma"): one name per assignment.
            out.append("line %d: tuple assignment not supported" % node.lineno)
        if isinstance(node, ast.Import) and any(a.name != "math" for a in node.names):
            out.append("line %d: only 'import math' is allowed" % node.lineno)
    return out


def program():
    src = ONBOARD.read_text()
    return "fdir_" + hashlib.sha1(src.encode()).hexdigest()[:8], src


def blueprint_cost(modules_catalog, manufacturing_mult, bp=None):
    """Estimated cash to build the payload at an Earth spaceport, and its dry mass in tonnes."""
    bp = bp or PAYLOAD
    by_kind = {m["kind"]: m for m in modules_catalog}
    kinds = [bp["frame"]] + bp["modules"]
    cost = sum(by_kind[k]["import_cost"] for k in kinds) * IMPORT_MARKUP * manufacturing_mult
    return cost, sum(by_kind[k]["mass_t"] for k in kinds)


def upload():
    name, src = program()
    return [({"kind": "upload_site_autonomy", "name": name, "source": src}, 0.0)]


def build_kit(spaceport_id, est_cost):
    return [({"kind": "register_blueprint", **PAYLOAD}, 0.0),
            ({"kind": "build_assembly", "blueprint_id": PAYLOAD["name"], "node_id": spaceport_id,
              "packed": True, "label": KIT_LABEL}, est_cost)]


def deploy(labels=None):
    """Unpack every kit that flew. The label doubles as the new assembly's id in later actions."""
    return [({"kind": "deploy_kit", "kit_id": k, "label": k}, 0.0) for k in (labels or [KIT_LABEL])]


def bind_and_enable(assembly_id):
    """Bind FDIR before switching the asset on. Order matters."""
    name, _ = program()
    return [({"kind": "bind_site_autonomy", "assembly_id": assembly_id, "program_id": name}, 0.0),
            ({"kind": "set_policy", "assembly_id": assembly_id, "enabled": True, "duty_cycle": 1.0}, 0.0)]


def protect(assembly_id):
    """Bind FDIR to a vehicle parked in orbit (the rocket after it delivers the kit).

    Our first lifter had no site program: its bus overheated (326 K at arrival, 363 K fifty ticks
    later), it lost power, stopped dodging and was destroyed by debris 90 ticks after arrival.
    """
    name, _ = program()
    return [({"kind": "bind_site_autonomy", "assembly_id": assembly_id, "program_id": name}, 0.0)]


def bom(modules_catalog, bp):
    """Tonnes of each commodity the shipyard needs on hand to fabricate blueprint bp."""
    by_kind = {m["kind"]: m for m in modules_catalog}
    need = {}
    for k in [bp["frame"]] + bp["modules"]:
        for field, commodity in BOM_FIELDS.items():
            t = by_kind[k].get(field, 0.0)
            if t:
                need[commodity] = round(need.get(commodity, 0.0) + t, 3)
    return need


def raw_inputs(need):
    """Replace refined_rare and zero_g_semiconductors in a BOM with the Earth raw materials that make them.

    Recipes: refine_rare_earths 1.6 rare_earths -> 0.48 refined_rare (processor);
    fabricate_zero_g_semiconductors 0.35 refined_rare + 0.9 silicon -> 0.55 (shipyard_core).
    Returns (cargo to fly, [(recipe, tonnes of output wanted), ...] in the order to run them).
    """
    out = {c: t for c, t in need.items() if c not in ("refined_rare", "zero_g_semiconductors")}
    semis = need.get("zero_g_semiconductors", 0.0)
    refined = need.get("refined_rare", 0.0) + semis * 0.35 / 0.55
    if refined:
        out["rare_earths"] = round(refined * 1.6 / 0.48 * 1.05, 2)  # 5% spare for warm-up losses
    if semis:
        out["silicon"] = round(semis * 0.9 / 0.55 * 1.05, 2)
    return out, [("refine_rare_earths", round(refined, 3)), ("fabricate_zero_g_semiconductors", semis)]


def run_recipe(assembly_id, recipe):
    return [({"kind": "set_policy", "assembly_id": assembly_id, "recipe": recipe, "enabled": True,
              "duty_cycle": 1.0}, 0.0)]


def build_yard_kit(spaceport_id, est_cost, bp=None):
    bp = bp or SHIPYARD
    return [({"kind": "register_blueprint", **bp}, 0.0),
            ({"kind": "build_assembly", "blueprint_id": bp["name"], "node_id": spaceport_id,
              "packed": True, "label": YARD_LABEL}, est_cost)]


def deploy_yard():
    return [({"kind": "deploy_kit", "kit_id": YARD_LABEL, "label": YARD_LABEL}, 0.0)]


def fabricate(node_id, bp, label):
    """Register the satellite, then build it at our own yard from cargo already at node_id."""
    return [({"kind": "register_blueprint", **bp}, 0.0),
            ({"kind": "build_assembly", "blueprint_id": bp["name"], "node_id": node_id,
              "use_local_fabrication": True, "label": label}, 0.0)]


def build_rig_kit(spaceport_id, est_cost):
    return build_yard_kit(spaceport_id, est_cost, MINING_RIG)[:1] + [
        ({"kind": "build_assembly", "blueprint_id": MINING_RIG["name"], "node_id": spaceport_id,
          "packed": True, "label": RIG_LABEL}, est_cost)]


def deploy_rig():
    return [({"kind": "deploy_kit", "kit_id": RIG_LABEL, "label": RIG_LABEL}, 0.0)]


def survey(assembly_id, body_id, lat_deg, lon_deg, radius_deg=12.0):
    """Scan a 5x5 grid of cells around a point from an assembly that carries a sensor_suite (the mk2 rig does not); results arrive as recon_geoscan."""
    return [({"kind": "scan_surface_swathe", "assembly_id": assembly_id, "body_id": body_id,
              "center_lat_deg": lat_deg, "center_lon_deg": lon_deg, "radius_deg": radius_deg}, 0.0)]


def start_mining(assembly_id):
    """Bind FDIR first (it also picks the dig target and refining recipe onboard), then switch on."""
    name, _ = program()
    return [({"kind": "bind_site_autonomy", "assembly_id": assembly_id, "program_id": name}, 0.0),
            ({"kind": "set_policy", "assembly_id": assembly_id, "enabled": True, "duty_cycle": 1.0,
              "extract_target": "rare_earths", "recipe": "refine_rare_earths"}, 0.0)]


def sell_refined(node_id, tonnes, limit_price, ttl_ticks=240):
    return [({"kind": "post_market_order", "node_id": node_id, "commodity": "refined_rare", "side": "sell",
              "limit_price": limit_price, "quantity": tonnes, "ttl_ticks": ttl_ticks}, 0.0)]
