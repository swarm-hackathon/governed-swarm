"""Deterministic flight code handling. No LLM here."""
import hashlib
from swarm import sim
from swarm.agents.industry import ASM

DEST = "leo_return"


def program():
    src = sim.source(sim.DEFAULTS)
    return "ascent_" + hashlib.sha1(src.encode()).hexdigest()[:8], src


def upload():
    name, src = program()
    return [({"kind": "upload_flight_software", "name": name, "phase": "ascent", "source": src}, 0.0),
            ({"kind": "bind_flight_software", "assembly_id": ASM, "phase": "ascent", "program_id": name}, 0.0)]


def launch(azimuth):
    return [({"kind": "launch_transit", "assembly_id": ASM, "destination_node": DEST,
              "launch_azimuth_deg": azimuth}, 0.0)]
