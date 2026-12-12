"""Site agent: the payload we put in orbit and the onboard software that keeps it alive.

Proposes (action, estimated cost) pairs like the other agents. Nothing here talks to the sim.
"""
import ast
import hashlib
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
PAYLOAD = POWER_SAT  # first launch; the power market is ~5% full vs ~63% for compute
KIT_LABEL = "power-sat-1"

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


def deploy():
    return [({"kind": "deploy_kit", "kit_id": KIT_LABEL, "label": KIT_LABEL}, 0.0)]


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
