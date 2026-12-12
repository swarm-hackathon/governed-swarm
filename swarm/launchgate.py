"""Launch gate: two deterministic checks the supervisor runs before any new build or launch. No LLM, no network.

1. Orbit debris. Wear on an orbital asset follows the debris mass at its node (catalog nodes[].orbital_debris_t).
   Above DEBRIS_MAX_T tonnes a new station loses health faster than it can pay back, so a launch_transit
   to that node is blocked. The tonnage decays over time, so the gate reopens on its own.
2. Fleet freeze and soak. While any station we already have off Earth shows a fault, runs hot or is below
   SOAK_HEALTH, new builds and launches wait. Prove one asset healthy before paying for the next;
   repairs, binds and scraps are not affected.

Inputs come from data we already hold: the latest telemetry pulse (state.pulse) and a node-risk table that
whoever reads /v1/catalog (free) stores with remember_node_risk(). Missing data never blocks (fail-open),
but the reason says the check was skipped. Humans can turn either check off with LAUNCH_GATE=off.
"""
import os

DEBRIS_MAX_T = float(os.environ.get("DEBRIS_MAX_T", "12"))   # tonnes of debris at the destination node
COLLISION_MAX_PCT = float(os.environ.get("COLLISION_MAX_PCT", "40"))   # team rule: FDIR proven only to ~38%
SOAK_HEALTH = float(os.environ.get("SOAK_HEALTH", "0.95"))   # every station at or above this before the next one
HOT_K = 332.0                                                # bus temperature where duty gets capped
GATED_KINDS = ("launch_transit", "build_assembly")
STAGE_PREFIXES = ("lifter", "starter", "asm_starter")
NODE_RISK_KEY = "launchgate:node_risk"


def node_risk(catalog):
    """{node_id: {"debris_t", "collision_pct", "tick"}} from a /v1/catalog response."""
    nodes = catalog.get("nodes") or []
    nodes = nodes if isinstance(nodes, list) else list(nodes.values())
    out = {}
    for n in nodes:
        if n.get("id") and n.get("orbital_debris_t") is not None:
            out[n["id"]] = {"debris_t": float(n["orbital_debris_t"]),
                            "collision_pct": float(n.get("collision_risk_pct") or 0.0),
                            "tick": catalog.get("tick")}
    return out


def remember_node_risk(state, catalog):
    """Store the table so the supervisor can read it without a network call. Returns the table."""
    risk = node_risk(catalog)
    if risk:
        state.put(NODE_RISK_KEY, risk)
    return risk


def safest_nodes(risk, candidates=None, n=5):
    """Nodes ordered by debris mass, lowest first: [(node_id, debris_t)]."""
    rows = [(k, v["debris_t"]) for k, v in (risk or {}).items() if candidates is None or k in candidates]
    return sorted(rows, key=lambda r: r[1])[:n]


def _is_stage(a):
    label = (a.get("label") or "").lower()
    return label.startswith(STAGE_PREFIXES) or str(a.get("assembly_id", "")).startswith("asm_starter")


def fleet_problems(assemblies):
    """Reasons the current off-Earth fleet is not proven healthy. Empty list means clear."""
    out = []
    for a in assemblies or []:
        node = a.get("node_id") or ""
        if node.startswith("earth") or a.get("in_transit") or _is_stage(a):
            continue
        name = a.get("label") or a.get("assembly_id")
        health = a.get("health")
        if a.get("has_active_fault") or a.get("has_fault") or a.get("fault_flag"):  # spec name first
            out.append("%s has an active fault" % name)
        if a.get("bus_temp_k") is not None and float(a["bus_temp_k"]) > HOT_K:
            out.append("%s bus at %.0f K (above %.0f K)" % (name, float(a["bus_temp_k"]), HOT_K))
        if health is not None and float(health) < SOAK_HEALTH:
            out.append("%s at %.0f%% health (below %.0f%%)" % (name, float(health) * 100, SOAK_HEALTH * 100))
    return out


def check(action, pulse=None, risk=None):
    """(ok, rule, reason) for one proposed action. Only launch_transit and build_assembly are gated."""
    kind = action.get("kind")
    if kind not in GATED_KINDS or os.environ.get("LAUNCH_GATE", "on").lower() == "off":
        return True, "launch_gate_not_applicable", ""
    problems = fleet_problems((pulse or {}).get("assemblies"))
    if problems:
        return False, "fleet_not_proven", "; ".join(problems[:3])
    if kind == "launch_transit":
        dest = action.get("destination_node")
        if not risk:
            return True, "launch_gate_no_risk_data", "debris check skipped: no node-risk table stored"
        r = risk.get(dest)
        if r is None:
            return True, "launch_gate_unknown_node", "debris check skipped: %s not in node-risk table" % dest
        if r["debris_t"] > DEBRIS_MAX_T:
            safer = ", ".join("%s %.1f t" % s for s in safest_nodes(risk, n=3))
            return False, "orbit_debris_too_high", "%s has %.1f t of debris (limit %.0f t). Lowest now: %s" % (
                dest, r["debris_t"], DEBRIS_MAX_T, safer)
        if r.get("collision_pct", 0.0) > COLLISION_MAX_PCT:
            ok = sorted((k, v.get("collision_pct", 0.0)) for k, v in risk.items()
                        if v["debris_t"] <= DEBRIS_MAX_T and v.get("collision_pct", 0.0) <= COLLISION_MAX_PCT)
            return False, "collision_risk_too_high", "%s has %.1f%% collision risk (limit %.0f%%). Clear now: %s" % (
                dest, r["collision_pct"], COLLISION_MAX_PCT, ", ".join("%s %.0f%%" % o for o in ok[:3]) or "none")
    return True, "launch_gate_clear", ""
