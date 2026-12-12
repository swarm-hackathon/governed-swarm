"""Proposes fuel purchase and loading for the Starter Lifter (415/91/16 t order from the quickstart)."""
ASM = "asm_starter_lifter_1"
BUY = {"lox": 415.0, "lch4": 91.0, "lh2": 16.0}
LOAD = {"lox_tonnes": 414.07, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73}


def buy_fuel(spot, port_mult):
    """(action, estimated cost) pairs. 1.07 ask spread plus 1.15 headroom for market impact."""
    return [({"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": t},
             spot[c] * t * port_mult * 1.07 * 1.15) for c, t in BUY.items()]


def refuel():
    return [(dict({"kind": "refuel_assembly", "assembly_id": ASM}, **LOAD), 0.0)]
