"""Runtime configuration. Reads env vars, falling back to a local .env file (never committed)."""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Config:
    token: str
    base_url: str
    db_path: Path
    live: bool  # control daemon may POST actions only when True
    cash_floor: float = 1_000_000.0  # governor blocks any plan that would take cash below this
    writer_id: str = ""              # identity for the single-writer lease
    strategist_model: str = "claude-fable-5-2"
    durable_api_url: str = ""        # when set, Claude calls are routed through the Durable API

    @property
    def ws_url(self) -> str:
        return self.base_url.replace("https://", "wss://").replace("http://", "ws://")


def load() -> Config:
    token = os.environ.get("SPACERACE_API_TOKEN", "")
    if not token.startswith("sr-"):
        raise SystemExit("SPACERACE_API_TOKEN missing or malformed (expected sr-...). See .env.example")
    db = Path(os.environ.get("GROUNDSEG_DB", "data/groundseg.db"))
    if not db.is_absolute():
        db = ROOT / db
    return Config(
        token=token,
        base_url=os.environ.get("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/"),
        db_path=db,
        live=os.environ.get("GROUNDSEG_LIVE", "0") == "1",
        cash_floor=float(os.environ.get("GROUNDSEG_CASH_FLOOR", "1000000")),
        writer_id=os.environ.get("GROUNDSEG_WRITER_ID") or f"{socket.gethostname()}:{os.getpid()}",
        strategist_model=os.environ.get("GROUNDSEG_STRATEGIST_MODEL", "claude-fable-5-2"),
        durable_api_url=os.environ.get("DURABLE_API_URL", "").rstrip("/"),
    )
