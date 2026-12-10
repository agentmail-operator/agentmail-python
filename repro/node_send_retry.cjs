// Offline comparison using the published Node SDK's real retry loop and a stub fetch.
const assert = require('node:assert/strict');
const { AgentMailClient } = require('agentmail');
const results = [];
(async () => {
  for (const scenario of [
    {name: 'unkeyed default', expected: 2},
    {name: 'keyed default', key: 'logical-send-1', expected: 2},
    {name: 'unkeyed retries disabled', maxRetries: 0, expected: 1},
    {name: 'unkeyed persistent 502', persistent: true, expected: 3},
  ]) {
    const requests = [];
    const client = new AgentMailClient({apiKey: 'offline-test', fetch: async (url, init) => {
      const headers = new Headers(init.headers);
      requests.push({method: init.method, key: headers.get('idempotency-key')});
      const status = scenario.persistent || requests.length === 1 ? 502 : 200;
      return new Response(JSON.stringify(status === 502
        ? {message: 'accepted but response lost'}
        : {message_id: 'mock-2', thread_id: 'thread'}),
        {status, headers: {'Content-Type': 'application/json'}});
    }});
    const row = {scenario: scenario.name, requests};
    try {
      // idempotencyKey belongs in the third argument, outside the message body.
      row.result = await client.inboxes.messages.send('inbox', {to: ['a@example.com'], text: 'offline'},
        {idempotencyKey: scenario.key, maxRetries: scenario.maxRetries});
    } catch (error) {
      row.errorStatus = error.statusCode;
    }
    assert.equal(requests.length, scenario.expected);
    assert.deepEqual(requests.map(r => r.key), Array(scenario.expected).fill(scenario.key ?? null));
    if (scenario.expected === 2) assert.equal(row.result.messageId, 'mock-2');
    else assert.equal(row.errorStatus, 502);
    results.push(row);
  }
  console.log(JSON.stringify({version: require('agentmail/package.json').version, results}, null, 2));
})().catch(error => { console.error(error); process.exitCode = 1; });
