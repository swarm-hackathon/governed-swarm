"""Model backend switch. LLM_BACKEND=anthropic (default) | azure | durable, read from the environment or .env.

  anthropic  direct Claude API with ANTHROPIC_API_KEY
  azure      Claude on Microsoft Foundry: AZURE_FOUNDRY_RESOURCE + AZURE_FOUNDRY_API_KEY, then direct Anthropic
  durable    the Durable proxy (DURABLE_API_URL, DURABLE_API_KEY, DURABLE_PROJECT), then direct Anthropic

Switching backend is a config change only. Each backend is tried RETRIES times with backoff; when every
backend fails the caller falls back to its safe decision and the hand-written mission plan carries on."""
import os
import time

RETRIES = 3
BACKOFF_S = (0.5, 1.5, 4.0)


def backend():
    b = os.environ.get("LLM_BACKEND", "anthropic").strip().lower()
    return b if b in ("anthropic", "azure", "durable") else "anthropic"


def paths(durable_kwargs=None):
    """[(name, client kwargs)] in the order to try for the configured backend."""
    out, b = [], backend()
    if b == "durable" and durable_kwargs:
        url, key = os.environ.get("DURABLE_API_URL", "").rstrip("/"), os.environ.get("DURABLE_API_KEY")
        project = os.environ.get("DURABLE_PROJECT")
        if url and key and project:
            out.append(("durable", durable_kwargs(url, key, project)))
    if b == "azure" and os.environ.get("AZURE_FOUNDRY_RESOURCE") and os.environ.get("AZURE_FOUNDRY_API_KEY"):
        out.append(("azure", {"resource": os.environ["AZURE_FOUNDRY_RESOURCE"],
                              "api_key": os.environ["AZURE_FOUNDRY_API_KEY"]}))
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        out.append(("anthropic", {}))
    return out


def client(path, client_kw, **kw):
    import anthropic
    if path == "azure":
        return anthropic.AnthropicFoundry(**client_kw, **kw)
    return anthropic.Anthropic(**client_kw, **kw)


def with_retry(fn, sleep=time.sleep):
    """Call fn() up to RETRIES times with backoff. Returns (result, errors); result is None if all failed."""
    errors = []
    for i in range(RETRIES):
        try:
            return fn(), errors
        except Exception as e:  # noqa: BLE001 - the caller decides what a failure means
            errors.append("%s: %s" % (type(e).__name__, str(e)[:160]))
            if i < RETRIES - 1:
                sleep(BACKOFF_S[i])
    return None, errors
