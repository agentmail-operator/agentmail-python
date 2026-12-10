# Offline send retry check

Checked December 10, 2026. Python issue [#22](https://github.com/agentmail-to/agentmail-python/issues/22)
and PR [#23](https://github.com/agentmail-to/agentmail-python/pull/23) are still open;
PR head is `170ca7aeac22a1f7acac73ab20e2199a54af57ea`.
This branch reworks that proposal on Python 2.0.29 (`821e9ec`). No real email or API account is used.

## Results

Each mock answers the first send with 502, then 200. The mock represents an ambiguous
response after possible acceptance; it does not establish duplicate production delivery.

| Client | Unkeyed POST attempts | Outcome |
| --- | --- | --- |
| Published Python 2.0.29, sync | 2 | returns second mock message |
| Published Python 2.0.29, async | 2 | returns second mock message |
| Published Node 0.5.57 | 2 | returns second mock message |
| This branch, Python sync and async | 1 | raises `ApiError(502)` |

Keyed controls make two attempts carrying the same key. Node also makes three attempts
for persistent 502, or one with `maxRetries: 0`. Its `idempotencyKey` is a request option
(the third argument to `messages.send`), not a message-body property.

Two failures remain on PR #23 in both sync and async clients:

- `idempotency_key="argument-key"` with
  `request_options={"additional_headers": {"Idempotency-Key": None}}` transmits two
  unkeyed POSTs after 502. `test_argument_key_removed_by_override_stays_unkeyed` fails.
- `AgentMail(headers={"idempotency-key": "effective-key"}, ...)` transmits a valid key,
  but stops after the first 502. The `client-lower` cases of
  `test_keyed_send_retries_with_one_effective_key` fail.

## What the correction does

SDK client headers, non-None endpoint values, then request overrides are merged with
case-insensitive names. A missing endpoint argument is a placeholder; explicit None in
`additional_headers` removes the inherited SDK value, regardless of casing.

Both retry paths inspect `response.request.headers`, after httpx has applied its own
client defaults, auth and request hooks. Thus the decision uses the transmitted key,
not an earlier argument. Whitespace-only and empty values do not enable retries.
Explicit httpx defaults remain subject to httpx's own merge behavior; the decision still
uses the resulting transmitted header.

As in PR #23, the generated POST endpoint's idempotency-header slot identifies the five
send operations. Keyless sends stop on ambiguous errors; keyed sends and other operations
retain their previous retry policy and limits. Unkeyed 429 retries are retained, consistent
with the [documented rate-limit retry advice](https://github.com/agentmail-to/agentmail-docs/blob/main/fern/pages/knowledge-base/rate-limits.mdx).
These checks do not independently test server-side rate-limit processing.

The core file and both regression files are in `.fernignore`. Future Fern core updates
must be reconciled into the preserved file. No generator run or SDK publication is included.

## Reproduce

From the repository root, with Python 3.12 and Node available:

```sh
python3 -m venv /tmp/agentmail-retry-check
/tmp/agentmail-retry-check/bin/pip install 'agentmail==2.0.29' 'pytest==7.4.4' 'pytest-asyncio==0.23.8'
/tmp/agentmail-retry-check/bin/python repro/python_send_retry.py

# Run the same check against this branch: each keyless send must stop at one POST.
PYTHONPATH=src /tmp/agentmail-retry-check/bin/python repro/python_send_retry.py --expect-unkeyed-attempts 1

npm install --prefix /tmp/agentmail-node-retry-check --ignore-scripts --no-audit --no-fund agentmail@0.5.57
NODE_PATH=/tmp/agentmail-node-retry-check/node_modules node repro/node_send_retry.cjs

# Expanded regressions: published release fails 118 / passes 66; this branch passes all 184.
/tmp/agentmail-retry-check/bin/python -m pytest -q tests/custom/test_send_retry_headers.py
PYTHONPATH=src /tmp/agentmail-retry-check/bin/python -m pytest -q tests/custom/test_send_retry_headers.py

# Original 39 cases from PR #23 plus the expanded regressions.
PYTHONPATH=src /tmp/agentmail-retry-check/bin/python -m pytest -q tests/custom/test_send_retries.py tests/custom/test_send_retry_headers.py
```

For the original PR's two gaps, fetch its head into a separate worktree and run:

```sh
git fetch origin pull/23/head:pr23-check
git worktree add --detach /tmp/agentmail-pr23-check pr23-check
PYTHONPATH=/tmp/agentmail-pr23-check/src /tmp/agentmail-retry-check/bin/python -m pytest -q tests/custom/test_send_retry_headers.py -k 'argument_key_removed or client-lower'
```

All 12 selected cases fail on PR #23 and pass on this branch. Across all 184 expanded
cases, PR #23 fails 78 and passes 106. Coverage includes five operations, sync/async,
408/409/500/502/503/504, case variants, overrides/removals, SDK/httpx defaults,
request hooks, 429, retry limits, other operations and transport exceptions.

Validation on Python 3.12.3: full suite **253 passed, 1 skipped**; `mypy .` 1.13.0 passes;
Ruff 0.11.5 check and format check pass on changed Python files. Development dependencies
match the repository ranges, including pytest 7.4.4, pytest-asyncio 0.23.8 and pydantic <2.14.
