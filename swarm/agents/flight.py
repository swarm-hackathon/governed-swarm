"""Deterministic flight code handling. No LLM here."""
import hashlib
from swarm import sim
from swarm.agents.industry import ASM

DEST = "leo_equatorial"  # pad earth_pacific_sea_beta is at lat 0.2: due-east launch, staging orbit for geo_ring (0.2 deg)


def program():
    src = sim.source(sim.DEFAULTS)
    return "ascent_" + hashlib.sha1(src.encode()).hexdigest()[:8], src


def upload(asm=ASM):
    name, src = program()
    return [({"kind": "upload_flight_software", "name": name, "phase": "ascent", "source": src}, 0.0),
            ({"kind": "bind_flight_software", "assembly_id": asm, "phase": "ascent", "program_id": name}, 0.0)]


def launch(azimuth, asm=ASM, kits=None):
    action = {"kind": "launch_transit", "assembly_id": asm, "destination_node": DEST,
              "launch_azimuth_deg": azimuth}
    if kits:
        action["kits"] = list(kits)
    return [(action, 0.0)]
