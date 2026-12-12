"""The only code that talks to the sim: raw REST + WebSocket."""
import asyncio, gzip, json, os, ssl, time, urllib.error, urllib.request
from pathlib import Path
import websockets

ROOT = Path(__file__).resolve().parent.parent
CA = "/etc/ssl/cert.pem"


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


class Sim:
    def __init__(self, state):
        load_env()
        self.base = os.environ["SPACERACE_URL"].rstrip("/")
        self.token = os.environ["SPACERACE_API_TOKEN"]
        self.ssl = ssl.create_default_context(cafile=CA if os.path.exists(CA) else None)
        self.state = state

    def _call(self, method, path, body=None, retry=False, timeout=60):
        req = urllib.request.Request(
            self.base + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                     "Accept-Encoding": "gzip", "X-Spacerace-Source": "daemon"})
        delays = [0.35, 0.8, 1.6] if retry else []
        while True:
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=self.ssl) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return json.loads(raw)
            except urllib.error.HTTPError as e:
                if e.code in (429, 502, 503, 504) and delays:
                    time.sleep(delays.pop(0)); continue
                raw = e.read()
                if e.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                raise RuntimeError("%s %s -> %s %s" % (method, path, e.code, raw[:500].decode("utf-8", "replace")))
            except (urllib.error.URLError, OSError):
                if not delays:
                    raise
                time.sleep(delays.pop(0))

    # Free reads only. /company/state and /company/telemetry are metered, so there is no wrapper.
    def whoami(self): return self._call("GET", "/v1/company/whoami", retry=True)
    def event(self): return self._call("GET", "/v1/event", retry=True)
    def catalog(self): return self._call("GET", "/v1/catalog", retry=True)
    def leaderboard(self): return self._call("GET", "/v1/leaderboard", retry=True)

    def latest_pulse(self, lookback=60):
        """Newest telemetry_pulse still in the server's short stream buffer ($0, unlike /company/telemetry)."""
        head = int(self.whoami().get("stream_latest_seq") or 0)
        page = self._call("GET", "/v1/company/stream?after_seq=%d&limit=1000" % max(0, head - lookback), retry=True)
        pulses = [p for p in page.get("packets", []) if p.get("kind") == "telemetry_pulse"]
        return pulses[-1]["data"] if pulses else None

    def submit(self, actions, key):
        return self._call("POST", "/v1/company/actions",
                          {"actions": actions, "idempotency_key": key}, retry=True)

    def test_flight(self, **body):  # $2,000 per completed run: never retried
        return self._call("POST", "/v1/company/test-stand/flight", body, timeout=120)

    def test_autonomy(self, **body):  # $750 per completed run: never retried
        return self._call("POST", "/v1/company/test-stand/autonomy", body, timeout=120)

    def backfill(self, epoch, after):
        while True:
            page = self._call("GET", "/v1/company/stream?after_seq=%d&limit=1000" % after, retry=True)
            for p in page.get("packets", []):
                self.state.add_packet(epoch, p)
                after = p["seq"]
            if not page.get("has_more"):
                return

    async def ingest(self):
        """Persist every packet. The server only keeps 16 ticks."""
        delay = 0.5
        ws_base = self.base.replace("https://", "wss://", 1)
        while True:
            try:
                ticket = (await asyncio.to_thread(self._call, "POST", "/v1/company/ws-ticket", None, True))["ticket"]
                epoch, seq = self.state.get("cursor") or [0, 0]
                url = "%s/ws/company/stream?ticket=%s&after_seq=%d" % (ws_base, ticket, seq)
                async with websockets.connect(url, ssl=self.ssl, max_size=2 ** 25) as ws:
                    async for msg in ws:
                        p = json.loads(msg)
                        if p["kind"] == "hello":
                            if p["stream_epoch"] != epoch or p["latest_seq"] < seq:
                                epoch = p["stream_epoch"]
                                self.state.put("cursor", [epoch, 0])
                                if seq:
                                    break  # reconnect from 0 in the new epoch
                            gap = p.get("buffer_evicted_before_seq")
                            if seq and gap and gap > seq + 1:
                                # Packets seq+1..gap-1 are gone from the server for good. Log it; no paid resync.
                                print("[stream] GAP: lost seq %d..%d" % (seq + 1, gap - 1), flush=True)
                                self.state.put("gap:%d:%d" % (epoch, seq), gap)
                            delay = 0.5
                            print("[stream] connected, tick", p["current_tick"], flush=True)
                        elif p["kind"] == "stream_lagged":
                            await asyncio.to_thread(self.backfill, epoch, (self.state.get("cursor") or [0, 0])[1])
                        elif "seq" in p:
                            self.state.add_packet(epoch, p)
                            if p["kind"] in ("action_receipt", "event", "flight_playback"):
                                d = p["data"]
                                print("[%s] %s" % (p["kind"], d.get("summary") or d.get("message") or d.get("diagnostic")), flush=True)
                await asyncio.sleep(0.5)  # server closed cleanly: don't spin on reconnect
            except Exception as e:
                print("[stream] %s: %s; retry in %.1fs" % (type(e).__name__, e, delay), flush=True)
                await asyncio.sleep(delay)
                delay = min(5.0, delay * 2)
