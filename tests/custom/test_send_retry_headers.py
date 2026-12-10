"""Exercise retry decisions through real SDK clients and in-memory HTTP transports."""

import inspect
from typing import Any

import httpx
import pytest

from agentmail import AgentMail, AsyncAgentMail
from agentmail.core.api_error import ApiError
from agentmail.environment import AgentMailEnvironment

ENV = AgentMailEnvironment(http="https://offline.invalid", websockets="wss://offline.invalid")
SENT = {"message_id": "mock-message", "thread_id": "mock-thread"}
OPERATIONS = ["send", "reply", "reply_all", "forward", "draft"]


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentmail.core.http_client._retry_timeout", lambda **kwargs: 0)


class Recorder:
    def __init__(self, status: int, persistent: bool = False) -> None:
        self.status = status
        self.persistent = persistent
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.persistent or len(self.requests) == 1:
            return httpx.Response(self.status, json={"message": "ambiguous response"})
        if request.method == "GET":
            return httpx.Response(200, json={"count": 0, "inboxes": []})
        return httpx.Response(200, json=SENT)


async def invoke(client: Any, operation: str = "send", **kwargs: Any) -> Any:
    if operation == "draft":
        result = client.inboxes.drafts.send("inbox", "draft", **kwargs)
    elif operation == "read":
        result = client.inboxes.list(**kwargs)
    else:
        args = ["inbox"] if operation == "send" else ["inbox", "original-message"]
        result = getattr(client.inboxes.messages, operation)(*args, **kwargs)
    return await result if inspect.isawaitable(result) else result


def make_client(is_async: bool, recorder: Any, **kwargs: Any) -> tuple[Any, Any]:
    http_kwargs = kwargs.pop("http_kwargs", {})
    if is_async:
        async_http = httpx.AsyncClient(transport=httpx.MockTransport(recorder), **http_kwargs)
        return AsyncAgentMail(api_key="offline-test", environment=ENV, httpx_client=async_http, **kwargs), async_http
    http = httpx.Client(transport=httpx.MockTransport(recorder), **http_kwargs)
    return AgentMail(api_key="offline-test", environment=ENV, httpx_client=http, **kwargs), http


async def close(http: Any) -> None:
    if isinstance(http, httpx.AsyncClient):
        await http.aclose()
    else:
        http.close()


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("status", [408, 409, 500, 502, 503, 504])
async def test_unkeyed_send_stops_after_ambiguous_response(is_async: bool, operation: str, status: int) -> None:
    recorder = Recorder(status)
    client, http = make_client(is_async, recorder)
    try:
        with pytest.raises(ApiError) as error:
            await invoke(client, operation)
        assert error.value.status_code == status
        assert len(recorder.requests) == 1
        assert recorder.requests[0].headers.get("idempotency-key") is None
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("source", ["argument", "additional", "client-lower", "client-title", "httpx", "override"])
async def test_keyed_send_retries_with_one_effective_key(is_async: bool, operation: str, source: str) -> None:
    recorder = Recorder(502)
    client_kwargs: dict[str, Any] = {}
    call_kwargs: dict[str, Any] = {}
    if source == "argument":
        call_kwargs["idempotency_key"] = "effective-key"
    elif source == "additional":
        call_kwargs["request_options"] = {"additional_headers": {"iDeMpOtEnCy-KeY": "effective-key"}}
    elif source.startswith("client"):
        name = "idempotency-key" if source == "client-lower" else "Idempotency-Key"
        client_kwargs["headers"] = {name: "effective-key"}
    elif source == "httpx":
        client_kwargs["http_kwargs"] = {"headers": {"idempotency-key": "effective-key"}}
    else:
        client_kwargs["headers"] = {"IDEMPOTENCY-KEY": "client-key"}
        call_kwargs = {
            "idempotency_key": "argument-key",
            "request_options": {"additional_headers": {"idempotency-key": "effective-key"}},
        }
    client, http = make_client(is_async, recorder, **client_kwargs)
    try:
        result = await invoke(client, operation, **call_kwargs)
        assert result.message_id == "mock-message"
        assert [r.headers.get_list("idempotency-key") for r in recorder.requests] == [
            ["effective-key"],
            ["effective-key"],
        ]
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("casing", ["Idempotency-Key", "idempotency-key", "IDEMPOTENCY-KEY"])
async def test_removed_key_prevents_retry(is_async: bool, operation: str, casing: str) -> None:
    recorder = Recorder(502)
    client, http = make_client(is_async, recorder, headers={"idempotency-key": "client-key"})
    try:
        with pytest.raises(ApiError) as error:
            await invoke(
                client,
                operation,
                idempotency_key="argument-key",
                request_options={"additional_headers": {casing: None}},
            )
        assert error.value.status_code == 502
        assert [r.headers.get("idempotency-key") for r in recorder.requests] == [None]
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_request_hook_removing_key_prevents_retry(is_async: bool) -> None:
    recorder = Recorder(502)

    def strip(request: httpx.Request) -> None:
        request.headers.pop("idempotency-key", None)

    async def async_strip(request: httpx.Request) -> None:
        strip(request)

    client, http = make_client(
        is_async, recorder, http_kwargs={"event_hooks": {"request": [async_strip if is_async else strip]}}
    )
    try:
        with pytest.raises(ApiError):
            await invoke(client, idempotency_key="removed-by-hook")
        assert [r.headers.get("idempotency-key") for r in recorder.requests] == [None]
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("key", ["", " "])
async def test_empty_key_does_not_enable_retry(is_async: bool, key: str) -> None:
    recorder = Recorder(502)
    client, http = make_client(is_async, recorder)
    try:
        with pytest.raises(ApiError):
            await invoke(client, idempotency_key=key)
        assert len(recorder.requests) == 1
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("operation,status,key", [("send", 429, None), ("send", 502, "key"), ("read", 503, None)])
@pytest.mark.parametrize("max_retries", [0, 1, 2])
async def test_retry_limits_are_preserved(
    is_async: bool, operation: str, status: int, key: Any, max_retries: int
) -> None:
    recorder = Recorder(status, persistent=True)
    client, http = make_client(is_async, recorder)
    kwargs = {} if operation == "read" else {"idempotency_key": key}
    try:
        with pytest.raises(ApiError) as error:
            await invoke(client, operation, **kwargs, request_options={"max_retries": max_retries})
        assert error.value.status_code == status
        assert len(recorder.requests) == max_retries + 1
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    "method,headers", [("POST", {}), ("DELETE", {"Idempotency-Key": None}), ("GET", {"Idempotency-Key": None})]
)
async def test_other_operations_keep_existing_retry_policy(
    is_async: bool, method: str, headers: dict[str, Any]
) -> None:
    recorder = Recorder(502)
    client, http = make_client(is_async, recorder)
    try:
        response = client._client_wrapper.httpx_client.request(
            base_url=ENV.http, path="/other", method=method, headers=headers
        )
        if inspect.isawaitable(response):
            response = await response
        assert response.status_code == 200
        assert len(recorder.requests) == 2
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_transport_exception_is_not_retried(is_async: bool) -> None:
    requests = []

    def timeout(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ReadTimeout("offline timeout", request=request)

    client, http = make_client(is_async, timeout)
    try:
        with pytest.raises(httpx.ReadTimeout):
            await invoke(client)
        assert len(requests) == 1
    finally:
        await close(http)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_argument_key_removed_by_override_stays_unkeyed(is_async: bool) -> None:
    recorder = Recorder(502)
    client, http = make_client(is_async, recorder)
    try:
        with pytest.raises(ApiError) as error:
            await invoke(
                client,
                idempotency_key="argument-key",
                request_options={"additional_headers": {"Idempotency-Key": None}},
            )
        assert error.value.status_code == 502
        assert [r.headers.get("idempotency-key") for r in recorder.requests] == [None]
    finally:
        await close(http)
