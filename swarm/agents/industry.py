"""Proposes fuel purchase and loading for the Starter Lifter (415/91/16 t order from the quickstart)."""
ASM = "asm_starter_lifter_1"
BUY = {"lox": 415.0, "lch4": 91.0, "lh2": 16.0}
LOAD = {"lox_tonnes": 414.07, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73}


def buy_fuel(spot, port_mult):
    """(action, estimated cost) pairs. 1.07 ask spread plus 1.15 headroom for market impact.
    Also buys the launch cargo (flight.cargo_to_fly) so it is on the pad when the rocket leaves."""
    from swarm.agents import flight
    buy = dict(BUY, **flight.cargo_to_fly())
    return [({"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": t},
             spot.get(c, 5000.0) * t * port_mult * 1.07 * 1.15) for c, t in buy.items()]


def refuel(asm=ASM):
    return [(dict({"kind": "refuel_assembly", "assembly_id": asm}, **LOAD), 0.0)]


ROCKET_BP = "bp_starter_lifter_mk1"
ROCKET_LABEL = __import__("os").environ.get("SWARM_ROCKET", "lifter-2")  # new label per flight: labels are ids


def build_rocket(spaceport_id, import_cost, manufacturing_mult):
    """Replacement Starter Lifter. Cost is the upper estimate: import cost x 1.25 markup x spaceport."""
    return [({"kind": "build_assembly", "blueprint_id": ROCKET_BP, "node_id": spaceport_id,
              "label": ROCKET_LABEL}, import_cost * 1.25 * manufacturing_mult)]


def buy_bom(spaceport_id, need, spot):
    """Buy shipyard fabrication inputs (site.bom) at the home pad; spot is that pad's price table. 1.07 ask spread plus 1.15 headroom for price impact."""
    return [({"kind": "spot_trade", "node_id": spaceport_id, "commodity": c, "delta_tonnes": t},
             spot[c] * t * 1.07 * 1.15) for c, t in need.items()]
