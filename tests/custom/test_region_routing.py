"""Exercise the public clients with fake HTTP and WebSocket transports."""

import subprocess
import sys
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, List

import httpx
import pytest

from agentmail import AgentMail, AgentMailEnvironment, AsyncAgentMail
from agentmail.client import AgentMail as DirectAgentMail
from agentmail.client import AsyncAgentMail as DirectAsyncAgentMail

CUSTOM = AgentMailEnvironment(http="https://http.example.test", websockets="wss://ws.example.test")
CASES = [
    ({"api_key": "am_eu_test"}, "https://api.agentmail.eu", "wss://ws.agentmail.eu"),
    ({"api_key": lambda: "am_eu_test"}, "https://api.agentmail.eu", "wss://ws.agentmail.eu"),
    ({"api_key": "am_us_test"}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    ({"api_key": "legacy_test"}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    ({"api_key": "am_eu"}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    ({"api_key": "AM_EU_test"}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    ({"api_key": ""}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    ({"api_key": None}, "https://api.agentmail.to", "wss://ws.agentmail.to"),
    (
        {"api_key": "am_eu_test", "environment": AgentMailEnvironment.PROD},
        "https://api.agentmail.to",
        "wss://ws.agentmail.to",
    ),
    (
        {"api_key": "am_us_test", "environment": AgentMailEnvironment.EU_PROD},
        "https://api.agentmail.eu",
        "wss://ws.agentmail.eu",
    ),
    (
        {"api_key": "am_eu_test", "environment": AgentMailEnvironment.PROD_X_402},
        "https://x402.api.agentmail.to",
        "wss://x402.ws.agentmail.to",
    ),
    (
        {"api_key": "am_eu_test", "environment": AgentMailEnvironment.PROD_MPP},
        "https://mpp.api.agentmail.to",
        "wss://mpp.ws.agentmail.to",
    ),
    ({"api_key": "am_eu_test", "environment": CUSTOM}, CUSTOM.http, CUSTOM.websockets),
    (
        {"api_key": "am_eu_test", "base_url": "https://proxy.example.test"},
        "https://proxy.example.test",
        "wss://ws.agentmail.to",
    ),
    (
        {"api_key": "am_eu_test", "base_url": "https://proxy.example.test", "environment": CUSTOM},
        "https://proxy.example.test",
        CUSTOM.websockets,
    ),
]


def _transport(requests: List[httpx.Request]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"inboxes": [], "count": 0})

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("options,http_url,ws_url", CASES)
def test_sync_destinations(monkeypatch: Any, options: Dict[str, Any], http_url: str, ws_url: str) -> None:
    requests: List[httpx.Request] = []
    sockets: List[str] = []

    @contextmanager
    def connect(url: str, **kwargs: Any) -> Any:
        sockets.append(url)
        yield object()

    monkeypatch.setattr("agentmail.websockets.client.websockets_sync_client.connect", connect)
    with httpx.Client(transport=_transport(requests)) as http:
        client = AgentMail(httpx_client=http, **options)
        client.inboxes.list()
        with client.websockets.connect():
            pass
    assert str(requests[0].url) == http_url + "/v0/inboxes"
    assert sockets == [ws_url + "/v0"]
    key = options["api_key"]
    if callable(key):
        key = key()
    assert requests[0].headers.get("Authorization") == (f"Bearer {key}" if key is not None else None)


@pytest.mark.parametrize("options,http_url,ws_url", CASES)
async def test_async_destinations(monkeypatch: Any, options: Dict[str, Any], http_url: str, ws_url: str) -> None:
    requests: List[httpx.Request] = []
    sockets: List[str] = []

    @asynccontextmanager
    async def connect(url: str, **kwargs: Any) -> Any:
        sockets.append(url)
        yield object()

    monkeypatch.setattr("agentmail.websockets.client.websockets_client_connect", connect)
    async with httpx.AsyncClient(transport=_transport(requests)) as http:
        client = AsyncAgentMail(httpx_client=http, **options)
        await client.inboxes.list()
        async with client.websockets.connect():
            pass
    assert str(requests[0].url) == http_url + "/v0/inboxes"
    assert sockets == [ws_url + "/v0"]
    key = options["api_key"]
    if callable(key):
        key = key()
    assert requests[0].headers.get("Authorization") == (f"Bearer {key}" if key is not None else None)


def test_public_imports_use_custom_clients() -> None:
    assert AgentMail is DirectAgentMail
    assert AsyncAgentMail is DirectAsyncAgentMail


def test_environment_variable_default(monkeypatch: Any) -> None:
    # A clean interpreter also covers Fern's lazy top-level exports.
    monkeypatch.setenv("AGENTMAIL_API_KEY", "am_eu_environment_test")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
from agentmail import AgentMail, AsyncAgentMail, AgentMailEnvironment
for cls in (AgentMail, AsyncAgentMail):
    client = cls()
    assert client._client_wrapper.get_environment() is AgentMailEnvironment.EU_PROD
""",
        ],
        check=True,
    )


@pytest.mark.parametrize("cls", [AgentMail, AsyncAgentMail])
def test_explicit_destination_does_not_resolve_supplier(cls: Any) -> None:
    def key() -> str:
        raise AssertionError("explicit routing must not resolve the key")

    cls(api_key=key, environment=AgentMailEnvironment.PROD)
    cls(api_key=key, base_url="https://proxy.example.test")


def test_sync_key_supplier_is_lazy_and_tracks_region() -> None:
    requests: List[httpx.Request] = []
    keys: List[str] = []
    with httpx.Client(transport=_transport(requests)) as http:
        client = AgentMail(api_key=lambda: keys[-1], httpx_client=http)
        for key in ("am_eu_first", "am_us_second"):
            keys.append(key)
            client.inboxes.list()
            assert requests[-1].headers["Authorization"] == f"Bearer {key}"
    assert [request.url.host for request in requests] == ["api.agentmail.eu", "api.agentmail.to"]


async def test_async_key_supplier_is_lazy_and_tracks_region() -> None:
    requests: List[httpx.Request] = []
    keys: List[str] = []
    async with httpx.AsyncClient(transport=_transport(requests)) as http:
        client = AsyncAgentMail(api_key=lambda: keys[-1], httpx_client=http)
        for key in ("am_eu_first", "am_us_second"):
            keys.append(key)
            await client.inboxes.list()
            assert requests[-1].headers["Authorization"] == f"Bearer {key}"
    assert [request.url.host for request in requests] == ["api.agentmail.eu", "api.agentmail.to"]
