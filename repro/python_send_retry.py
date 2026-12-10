"""Offline send-retry check. No AgentMail credentials or network access required."""

import argparse
import asyncio
import importlib.metadata
import json

import httpx

from agentmail import AgentMail, AsyncAgentMail
from agentmail.core import http_client
from agentmail.core.api_error import ApiError
from agentmail.environment import AgentMailEnvironment

parser = argparse.ArgumentParser()
parser.add_argument("--expect-unkeyed-attempts", type=int, default=2)
args = parser.parse_args()
http_client._retry_timeout = lambda **kwargs: 0
ENV = AgentMailEnvironment(http="https://offline.invalid", websockets="wss://offline.invalid")
results = []


def recorder():
    requests = []

    def handle(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(502, json={"message": "accepted but response lost"})
        return httpx.Response(200, json={"message_id": "mock-2", "thread_id": "thread"})

    return requests, httpx.MockTransport(handle)


async def run(is_async, key):
    requests, transport = recorder()
    http = (httpx.AsyncClient if is_async else httpx.Client)(transport=transport)
    client = (AsyncAgentMail if is_async else AgentMail)(api_key="offline-test", environment=ENV, httpx_client=http)
    row = {"path": "async" if is_async else "sync", "supplied_key": key}
    try:
        kwargs = {"to": ["a@example.com"], "text": "offline", "idempotency_key": key}
        result = client.inboxes.messages.send("inbox", **kwargs)
        if is_async:
            result = await result
        row["message_id"] = result.message_id
    except ApiError as error:
        row["error_status"] = error.status_code
    finally:
        await http.aclose() if is_async else http.close()
    row.update(attempts=len(requests), keys=[request.headers.get("idempotency-key") for request in requests])
    results.append(row)
    expected = 2 if key else args.expect_unkeyed_attempts
    assert len(requests) == expected, row
    assert row["keys"] == [key] * expected, row
    if key is None and expected == 1:
        assert row["error_status"] == 502, row
    else:
        assert row["message_id"] == "mock-2", row


async def main():
    for is_async in [False, True]:
        for key in [None, "logical-send-1"]:
            await run(is_async, key)
    print(
        json.dumps(
            {"version": importlib.metadata.version("agentmail"), "module": http_client.__file__, "results": results},
            indent=2,
        )
    )


asyncio.run(main())
