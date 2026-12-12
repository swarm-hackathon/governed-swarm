"""Deterministic flight code handling. No LLM here."""
import hashlib
import os
from swarm import sim
from swarm.agents.industry import ASM

# LAUNCH_DEST picks the least-debris LEO node for this flight. Default leo_freeflyer: 28.5 deg, reached directly from our 0.2 deg pad at az ~61.5; debris risk 2.0% vs 19.8% leo_equatorial, 12.3% leo_return
DEST = os.environ.get("LAUNCH_DEST") or "leo_freeflyer"
# Server-enforced launch limit for the Starter Lifter Mk-I: kits + loose cargo. The test stand and our twin do
# NOT enforce it (m3: both passed 21.6 t, then launch_transit was refused at 21.6 t > 13.5 t).
CARGO_CAP_T = 13.5


def check_payload(payload_t):
    """Refuse a payload the server will refuse at launch, before anything is spent on stands or fuel."""
    if payload_t > CARGO_CAP_T:
        raise ValueError("payload %.2f t exceeds the Starter Lifter cargo cap %.1f t: the server refuses the launch"
                         % (payload_t, CARGO_CAP_T))
    return payload_t


def program():
    src = sim.source(sim.DEFAULTS)
    return "ascent_" + hashlib.sha1(src.encode()).hexdigest()[:8], src


def upload(asm=ASM):
    name, src = program()
    return [({"kind": "upload_flight_software", "name": name, "phase": "ascent", "source": src}, 0.0),
            ({"kind": "bind_flight_software", "assembly_id": asm, "phase": "ascent", "program_id": name}, 0.0)]


def kits_to_fly(default):
    """Kit labels/ids for this launch (LAUNCH_KITS="a,b"). Kits + cargo must fit CARGO_CAP_T: two 9.8 t PowerSat
    kits do NOT fit one Starter Lifter."""
    env = os.environ.get("LAUNCH_KITS", "")
    return [k.strip() for k in env.split(",") if k.strip()] or [default]


def launch(azimuth, asm=ASM, kits=None):
    action = {"kind": "launch_transit", "assembly_id": asm, "destination_node": DEST,
              "launch_azimuth_deg": azimuth}
    if kits:
        action["kits"] = list(kits)
    cargo = cargo_to_fly()
    if cargo:
        action["cargo"] = cargo
    return [(action, 0.0)]


def cargo_to_fly():
    """Loose cargo for this launch. LAUNCH_PARTS_T=2 flies 2 t of structural_parts so stations can be
    repaired in orbit (repair_assembly and onboard auto_repair use parts at the node, $0)."""
    t = float(os.environ.get("LAUNCH_PARTS_T") or 0.0)
    return {"structural_parts": round(t, 2)} if t > 0 else {}
