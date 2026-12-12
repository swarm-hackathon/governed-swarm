"""Space Race MCP client (streamable HTTP, JSON-RPC) at <SPACERACE_URL>/mcp, token from SPACERACE_API_TOKEN.

Read tools are open to any agent. Action tools (anything that changes the sim or costs money) can be
called only through the dispatcher: call(..., caller="dispatcher"). SIM_ACCESS=mcp makes the dispatcher
use submit_actions over MCP; the default stays the REST adapter, because the sim's own skill says the
hosted MCP is for development and inspection, not a live operations runtime."""
import json, os, urllib.request

ACTION_TOOLS = {"submit_actions", "run_flight_qualification", "run_autonomy_qualification"}


class McpError(Exception):
    pass


class Mcp:
    def __init__(self, url=None, token=None, opener=None):
        self.url = (url or os.environ["SPACERACE_URL"].rstrip("/") + "/mcp")
        self.token = token or os.environ["SPACERACE_API_TOKEN"]
        self._open = opener or urllib.request.urlopen
        self._id = 0

    def _rpc(self, method, params=None):
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            body["params"] = params
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"})
        with self._open(req, timeout=60) as r:
            raw = r.read().decode("utf-8", "replace")
        if raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):  # SSE framing
            raw = "".join(line[5:].strip() for line in raw.splitlines() if line.startswith("data:"))
        out = json.loads(raw)
        if out.get("error"):
            raise McpError(str(out["error"])[:300])
        return out.get("result")

    def tools(self):
        return [t["name"] for t in (self._rpc("tools/list") or {}).get("tools", [])]

    def call(self, tool, arguments=None, caller=None):
        if tool in ACTION_TOOLS and caller != "dispatcher":
            raise McpError("%s is an action tool: only the dispatcher may call it" % tool)
        res = self._rpc("tools/call", {"name": tool, "arguments": arguments or {}}) or {}
        if res.get("isError"):
            raise McpError(json.dumps(res.get("content"))[:300])
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        try:
            return json.loads(text)
        except ValueError:
            return text

    # The dispatcher's sim API when SIM_ACCESS=mcp (same shape as adapter.Sim.submit).
    def submit(self, actions, key):
        return self.call("submit_actions", {"actions": actions, "idempotency_key": key}, caller="dispatcher")
