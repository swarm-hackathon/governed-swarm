"""Typed HTTP client for the Space Race company plane.

Retry policy follows PROTOCOL_ICD §2:
  * safe (GET, ws-ticket, actions *with* idempotency_key): backoff 0.35 -> 0.8 -> 1.6 s on 429/502/503/504/reset
  * NEVER retried: actions without idempotency_key, /v1/register, metered test stands
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .config import Config

log = logging.getLogger("groundseg.client")

RETRY_STATUS = {429, 502, 503, 504}
BACKOFF = (0.35, 0.8, 1.6)


class ApiError(Exception):
    def __init__(self, status: int, body: Any, path: str):
        super().__init__(f"{status} on {path}: {body}")
        self.status = status
        self.body = body
        self.path = path


class SpaceRaceClient:
    def __init__(self, cfg: Config, source: str = "daemon", timeout: float = 20.0):
        self.cfg = cfg
        self.http = httpx.Client(
            base_url=cfg.base_url,
            headers={
                "Authorization": f"Bearer {cfg.token}",
                "Accept-Encoding": "gzip",
                "X-Spacerace-Source": source,
                "User-Agent": "groundseg/0.1",
            },
            timeout=timeout,
        )

    def close(self) -> None:
        self.http.close()

    # ------------------------------------------------------------------ core
    def _request(self, method: str, path: str, *, retry: bool, **kw: Any) -> Any:
        attempts = len(BACKOFF) + 1 if retry else 1
        last_exc: Exception | None = None
        for i in range(attempts):
            try:
                r = self.http.request(method, path, **kw)
            except (httpx.TransportError,) as e:
                last_exc = e
                if not retry:
                    raise
                log.warning("transport error on %s %s: %s (attempt %d)", method, path, e, i + 1)
            else:
                if r.status_code < 400:
                    return r.json() if r.content else None
                body: Any
                try:
                    body = r.json()
                except ValueError:
                    body = r.text
                if retry and r.status_code in RETRY_STATUS and i < attempts - 1:
                    ra = r.headers.get("Retry-After")
                    delay = max(BACKOFF[i], float(ra) if ra and ra.replace(".", "", 1).isdigit() else 0)
                    log.warning("%s %s -> %d, retrying in %.2fs", method, path, r.status_code, delay)
                    time.sleep(delay)
                    continue
                raise ApiError(r.status_code, body, path)
            if i < attempts - 1:
                time.sleep(BACKOFF[i])
        assert last_exc is not None
        raise last_exc

    def get(self, path: str, **params: Any) -> Any:
        return self._request("GET", path, retry=True, params={k: v for k, v in params.items() if v is not None})

    # --------------------------------------------------------------- public
    def health(self) -> dict:
        return self.get("/v1/health")

    def catalog(self) -> dict:
        return self.get("/v1/catalog")

    def market_macro(self) -> dict:
        return self.get("/v1/market/macro")

    def orderbook(self, node_id: str | None = None, commodity: str | None = None) -> dict:
        return self.get("/v1/market/orderbook", node_id=node_id, commodity=commodity)

    def rfps(self) -> dict:
        return self.get("/v1/rfps")

    def p2p_listings(self) -> dict:
        return self.get("/v1/p2p/listings")

    def leaderboard(self) -> dict:
        return self.get("/v1/leaderboard")

    def comms(self, since_tick: int | None = None) -> dict:
        return self.get("/v1/comms", since_tick=since_tick)

    # -------------------------------------------------------------- company
    def whoami(self) -> dict:
        return self.get("/v1/company/whoami")

    def ws_ticket(self) -> str:
        return self._request("POST", "/v1/company/ws-ticket", retry=True)["ticket"]

    def stream(self, after_seq: int, limit: int = 1000) -> dict:
        return self.get("/v1/company/stream", after_seq=after_seq, limit=limit)

    def events(self, since_tick: int) -> dict:
        return self.get("/v1/company/events", since_tick=since_tick)

    def p2p_contracts(self) -> dict:
        return self.get("/v1/p2p/contracts")

    def telemetry(self, compact: bool = True) -> dict:
        """METERED cold-recovery snapshot. 2 compact / 16t, 1 full / 32t free. Use sparingly."""
        return self.get("/v1/company/telemetry", compact=None if compact else 0)

    def submit_actions(self, actions: list[dict], idempotency_key: str | None) -> dict:
        if not 1 <= len(actions) <= 64:
            raise ValueError("1..=64 actions per batch")
        body: dict[str, Any] = {"actions": actions}
        if idempotency_key:
            body["idempotency_key"] = idempotency_key
        # Retrying is only safe when the server can deduplicate.
        return self._request("POST", "/v1/company/actions", retry=bool(idempotency_key), json=body)

    def test_stand_flight(self, body: dict) -> dict:
        """METERED $2,000/run. Never auto-retried."""
        return self._request("POST", "/v1/company/test-stand/flight", retry=False, json=body, timeout=120)

    def test_stand_autonomy(self, body: dict) -> dict:
        """METERED $750/run. Never auto-retried."""
        return self._request("POST", "/v1/company/test-stand/autonomy", retry=False, json=body, timeout=120)
