"""The "Test key" call for each provider (Milestone 8, part B).

One lightweight real call per test, made only when the user asks:

=============  ====================================================  ===========
Provider       Call                                                  Cost
=============  ====================================================  ===========
Shodan         ``GET /api-info`` (account info)                      free
AbuseIPDB      ``GET /api/v2/check`` for 8.8.8.8                     1 daily check
VirusTotal     ``GET /api/v3/ip_addresses/8.8.8.8``                  1 daily lookup
NVIDIA NIM     ``GET /models`` + 1-token chat request to the model   1 request
OpenRouter     ``GET /key`` + ``GET /models``                        free
=============  ====================================================  ===========

The key is passed in (it may not be saved yet). Results are plain words;
messages are built from status codes only, never from exception text, which
can contain the request URL (Shodan puts the key in the query string).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

from soc_copilot.mcp.report_agent import DEFAULT_NVIDIA_MODEL

TEST_IP = "8.8.8.8"  # a well-known public address; no user data is sent
TIMEOUT = 10.0

WORKS = "works"
REJECTED = "rejected"
RATE_LIMITED = "rate_limited"
NO_ANSWER = "no_answer"
ERROR = "error"

PROVIDERS = ("abuseipdb", "virustotal", "shodan", "nvidia_nim", "openrouter")

NVIDIA_BASE = "https://integrate.api.nvidia.com/v1"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MODEL = "meta-llama/llama-3.1-8b-instruct:free"


@dataclass(frozen=True)
class KeyTestResult:
    provider: str
    state: str
    message: str
    models: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.state == WORKS


def _fail(provider: str, response: httpx.Response) -> KeyTestResult:
    status = response.status_code
    if status in (401, 403):
        return KeyTestResult(provider, REJECTED, "Key rejected (HTTP %d)." % status)
    if status == 429:
        return KeyTestResult(provider, RATE_LIMITED, "Rate limited; try again later.")
    return KeyTestResult(provider, ERROR, "The provider answered HTTP %d." % status)


def _model_ids(response: httpx.Response) -> tuple[str, ...]:
    try:
        data = response.json().get("data", [])
        return tuple(sorted({m["id"] for m in data if isinstance(m, dict) and m.get("id")}))
    except (ValueError, AttributeError, TypeError):
        return ()


async def _shodan(client, key):
    r = await client.get("https://api.shodan.io/api-info", params={"key": key})
    if r.status_code != 200:
        return _fail("shodan", r)
    try:
        plan = r.json().get("plan") or "unknown"
    except ValueError:
        plan = "unknown"
    return KeyTestResult("shodan", WORKS, f"Key works (plan: {plan}).")


async def _abuseipdb(client, key):
    r = await client.get("https://api.abuseipdb.com/api/v2/check",
                         params={"ipAddress": TEST_IP, "maxAgeInDays": 1},
                         headers={"Key": key, "Accept": "application/json"})
    if r.status_code != 200:
        return _fail("abuseipdb", r)
    return KeyTestResult("abuseipdb", WORKS, "Key works (used 1 daily check).")


async def _virustotal(client, key):
    r = await client.get(f"https://www.virustotal.com/api/v3/ip_addresses/{TEST_IP}",
                         headers={"x-apikey": key})
    if r.status_code != 200:
        return _fail("virustotal", r)
    return KeyTestResult("virustotal", WORKS, "Key works (used 1 daily lookup).")


async def _chat_probe(client, provider, base, key, model, models):
    r = await client.post(f"{base}/chat/completions",
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": model, "max_tokens": 1,
                                "messages": [{"role": "user", "content": "ping"}]})
    count = f"{len(models)} models available" if models else "model list unavailable"
    if r.status_code == 200:
        return KeyTestResult(provider, WORKS, f"Key works · {count}.", models)
    if r.status_code in (404, 410):
        what = "has been retired" if r.status_code == 410 else "is not available to this key"
        return KeyTestResult(provider, ERROR,
                             f"The key works, but model '{model}' {what}.", models)
    return _fail(provider, r)


async def _nvidia(client, key, model):
    base = os.environ.get("NVIDIA_NIM_BASE_URL", NVIDIA_BASE).rstrip("/")
    listing = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
    if listing.status_code in (401, 403, 429):
        return _fail("nvidia_nim", listing)
    models = _model_ids(listing) if listing.status_code == 200 else ()
    model = model or os.environ.get("NVIDIA_NIM_MODEL") or DEFAULT_NVIDIA_MODEL
    return await _chat_probe(client, "nvidia_nim", base, key, model, models)


async def _openrouter(client, key):
    base = os.environ.get("OPENROUTER_BASE_URL", OPENROUTER_BASE).rstrip("/")
    r = await client.get(f"{base}/key", headers={"Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        return _fail("openrouter", r)
    listing = await client.get(f"{base}/models")
    models = _model_ids(listing) if listing.status_code == 200 else ()
    count = f"{len(models)} models available" if models else "model list unavailable"
    return KeyTestResult("openrouter", WORKS, f"Key works · {count}.", models)


async def check_key(provider: str, key: str, *, model: str | None = None,
                   timeout: float = TIMEOUT,
                   transport: httpx.AsyncBaseTransport | None = None) -> KeyTestResult:
    """Make the provider's test call with ``key``. Never raises for network
    problems; ``transport`` lets tests simulate the provider."""
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown provider: {provider}")
    key = (key or "").strip()
    if not key:
        return KeyTestResult(provider, REJECTED, "Enter a key first.")
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            if provider == "shodan":
                return await _shodan(client, key)
            if provider == "abuseipdb":
                return await _abuseipdb(client, key)
            if provider == "virustotal":
                return await _virustotal(client, key)
            if provider == "nvidia_nim":
                return await _nvidia(client, key, model)
            return await _openrouter(client, key)
    except httpx.TimeoutException:
        return KeyTestResult(provider, NO_ANSWER, f"No answer within {timeout:.0f} s.")
    except httpx.HTTPError:
        return KeyTestResult(provider, NO_ANSWER, "Could not reach the provider.")
