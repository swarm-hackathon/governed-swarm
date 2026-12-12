Governed Swarm: a space company run by agents under a deterministic governor.

Architecture: swarm/adapter.py is the only code that talks to the Space Race sim. It persists every stream packet and its cursor atomically to SQLite (state.py) before the 32-tick buffer evicts it. Agents (flight, navigation, industry, site) are plain Python. Each returns proposed actions with cost estimates. planner.py runs the mission as dependent phases: upload site software, build payload kit and rocket, buy and load fuel, upload ascent code, launch, deploy, bind site autonomy. A phase counts as done only when the sim's action_receipt arrives, and idempotency keys make retries safe.

Governance: supervisor.py checks every action against the agent's scope, per-agent budget, a $1M cash reserve, the launch azimuth corridor, no weather override, no launch without payload, and no payload without site autonomy. receipts.py writes one JSON line per decision, allowed or blocked, with a state snapshot. They are the audit trail.

Claude between phases, never in the loop: no LLM sits between a sensor read and a thrust command. Onboard flight code (onboard/ascent.py) and site FDIR (onboard/site_fdir.py) are deterministic. They were tuned in a local copy of the sim's 0.5 s RK4 physics (sim.py, twin.py) and qualified on the official test stand (orbit 171 x 247 km; local sim predicted 174 x 254). strategist.py asks Claude Fable 5.2, through the Durable API first and direct Anthropic as fallback, for two kinds of decision: after a failed phase (retry, wait or stop) and between missions (build or hold, from live economics in econtable.py). Its output is advice only: proposals still pass the supervisor, and each call is receipted with model, path, tokens and request id.

Cloud: statusd.py serves read-only /status on Azure Container Apps.

Strategy: NEV is built from long-lived earning assets. Find the payload whose inputs are obtainable, launch early, and repeat while payback beats the ticks left.
