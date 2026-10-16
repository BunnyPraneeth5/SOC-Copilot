"""The "Test key" calls (Milestone 8, part B). No network: every provider is a
simulated httpx.MockTransport that records the requests it gets."""

import asyncio

import httpx
import pytest

from soc_copilot.mcp.key_check import (
    ERROR,
    NO_ANSWER,
    RATE_LIMITED,
    REJECTED,
    TEST_IP,
    WORKS,
    check_key,
)

KEY = "secret-key-0123456789"


def _run(provider, routes, key=KEY, **kw):
    """routes: (method, url-substring) -> httpx.Response or exception."""
    seen = []

    def handler(request):
        seen.append(request)
        for (method, part), reply in routes.items():
            if request.method == method and part in str(request.url):
                if isinstance(reply, Exception):
                    raise reply
                return reply
        return httpx.Response(599)

    result = asyncio.run(check_key(provider, key, transport=httpx.MockTransport(handler), **kw))
    return result, seen


def _models(*ids):
    return httpx.Response(200, json={"data": [{"id": i} for i in ids]})


class TestThreatIntel:
    def test_shodan_account_info(self):
        result, seen = _run("shodan", {("GET", "api.shodan.io/api-info"):
                                       httpx.Response(200, json={"plan": "dev"})})
        assert (result.state, result.message) == (WORKS, "Key works (plan: dev).")
        assert seen[0].url.params["key"] == KEY

    def test_abuseipdb_checks_a_public_test_ip(self):
        result, seen = _run("abuseipdb", {("GET", "api.abuseipdb.com/api/v2/check"):
                                          httpx.Response(200, json={"data": {}})})
        assert result.ok and "1 daily check" in result.message
        assert seen[0].url.params["ipAddress"] == TEST_IP
        assert seen[0].headers["Key"] == KEY

    def test_virustotal_looks_up_the_test_ip(self):
        result, seen = _run("virustotal", {("GET", f"ip_addresses/{TEST_IP}"):
                                           httpx.Response(200, json={"data": {}})})
        assert result.ok and seen[0].headers["x-apikey"] == KEY

    @pytest.mark.parametrize("status", [401, 403])
    def test_rejected_key(self, status):
        result, _ = _run("virustotal", {("GET", "virustotal"): httpx.Response(status)})
        assert result.state == REJECTED and not result.ok

    def test_rate_limited(self):
        result, _ = _run("abuseipdb", {("GET", "abuseipdb"): httpx.Response(429)})
        assert result.state == RATE_LIMITED

    def test_other_provider_error(self):
        result, _ = _run("shodan", {("GET", "shodan"): httpx.Response(503)})
        assert (result.state, result.message) == (ERROR, "The provider answered HTTP 503.")


class TestAiProviders:
    def test_nvidia_lists_models_and_probes_the_main_model(self, monkeypatch):
        monkeypatch.delenv("NVIDIA_NIM_MODEL", raising=False)
        result, seen = _run("nvidia_nim", {
            ("GET", "/v1/models"): _models("b/model", "a/model", "a/model"),
            ("POST", "/v1/chat/completions"): httpx.Response(200, json={"choices": []}),
        })
        assert result.ok and result.message == "Key works · 2 models available."
        assert result.models == ("a/model", "b/model")
        probe = seen[1]
        assert probe.headers["Authorization"] == f"Bearer {KEY}"
        body = probe.read().decode()
        assert '"max_tokens":1' in body.replace(" ", "")
        assert "nvidia/nemotron-3-super-120b-a12b" in body  # default main model

    def test_nvidia_probes_the_chosen_model(self):
        _, seen = _run("nvidia_nim", {("GET", "/models"): _models("x"),
                                      ("POST", "/chat/completions"): httpx.Response(200, json={})},
                       model="vendor/chosen")
        assert "vendor/chosen" in seen[1].read().decode()

    def test_public_model_list_does_not_hide_a_bad_key(self):
        result, _ = _run("nvidia_nim", {("GET", "/models"): _models("x"),
                                        ("POST", "/chat/completions"): httpx.Response(401)})
        assert result.state == REJECTED

    @pytest.mark.parametrize("status, words", [(410, "has been retired"),
                                               (404, "is not available to this key")])
    def test_retired_or_unavailable_model(self, status, words):
        result, _ = _run("nvidia_nim", {("GET", "/models"): _models("x"),
                                        ("POST", "/chat/completions"): httpx.Response(status)},
                         model="old/model")
        assert result.state == ERROR and f"'old/model' {words}" in result.message

    def test_nvidia_model_list_failure_still_tests_the_key(self):
        result, _ = _run("nvidia_nim", {("GET", "/models"): httpx.Response(500),
                                        ("POST", "/chat/completions"): httpx.Response(200, json={})})
        assert result.ok and "model list unavailable" in result.message

    def test_openrouter_key_check_and_models(self):
        result, seen = _run("openrouter", {
            ("GET", "/api/v1/key"): httpx.Response(200, json={"data": {}}),
            ("GET", "/api/v1/models"): _models("m1", "m2", "m3"),
        })
        assert result.ok and result.models == ("m1", "m2", "m3")
        assert seen[0].headers["Authorization"] == f"Bearer {KEY}"
        assert "authorization" not in seen[1].headers  # public listing, key not sent

    def test_openrouter_rejected(self):
        result, seen = _run("openrouter", {("GET", "/api/v1/key"): httpx.Response(401)})
        assert result.state == REJECTED and len(seen) == 1


class TestFailuresNeverLeakTheKey:
    def test_timeout(self):
        result, _ = _run("shodan", {("GET", "shodan"): httpx.ReadTimeout("slow")}, timeout=3)
        assert (result.state, result.message) == (NO_ANSWER, "No answer within 3 s.")

    def test_network_error_message_has_no_url_or_key(self):
        err = httpx.ConnectError(f"failed for https://api.shodan.io/api-info?key={KEY}")
        result, _ = _run("shodan", {("GET", "shodan"): err})
        assert result.state == NO_ANSWER and KEY not in result.message
        assert "http" not in result.message.lower()

    @pytest.mark.parametrize("provider", ["abuseipdb", "virustotal", "shodan",
                                          "nvidia_nim", "openrouter"])
    def test_no_result_ever_contains_the_key(self, provider):
        for status in (200, 401, 429, 500):
            result, _ = _run(provider, {("GET", "/"): httpx.Response(status, json={}),
                                        ("POST", "/"): httpx.Response(status, json={})})
            assert KEY not in result.message


def test_empty_key_makes_no_call():
    result, seen = _run("shodan", {}, key="   ")
    assert result.state == REJECTED and seen == []


def test_unknown_provider():
    with pytest.raises(ValueError):
        asyncio.run(check_key("whois", KEY))
