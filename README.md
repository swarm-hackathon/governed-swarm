# Governed Swarm: Ground Segment for Space Race

Python 3.9. Put `SPACERACE_URL` and `SPACERACE_API_TOKEN` in `.env` (never commit it).

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m swarm.main status      # free
    .venv/bin/python -m swarm.main sim         # free local ascent tuning
    .venv/bin/python -m swarm.main qualify     # official test flight, $2,000 game money
    .venv/bin/python -m swarm.main run         # dry run, submits nothing
    .venv/bin/python -m swarm.main run --live  # buy fuel, load, upload, launch; keeps streaming

Run only ONE live process per team. Receipts and stream packets are in `runs/`.
Do not poll `/v1/company/state`: it is metered ($2,500+ over quota).
