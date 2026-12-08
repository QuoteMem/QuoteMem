#!/usr/bin/env node
// A forget the service refuses to protect the user's own name ends at once: one terminal
// `incomplete` answer, with no new prepare, no retry and no dropped or rotated job.
//
//   node --test integrations/core/test/protect-terminal.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, memoryLog, plan, stubServer, tempDir, testSettings } from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { DiskQueue, runFlusher } = core;

const root = tempDir('qm-core-protect-');
let dirSeq = 0;
const newDir = () => path.join(root, `s${(dirSeq += 1)}`);
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });
async function serve(handlers) {
  const server = await stubServer(handlers);
  servers.add(server);
  return server;
}

const M = (n) => `01JX0000000000000000000M${n}`;
// The refusal: nothing changed, the answer is final, and it says why.
const REFUSED = {
  body: {
    schema_version: 1, status: 'incomplete', request_digest: 'x', scope_state: 'ready',
    outcomes: [],
    remains: [{ surface: 'entity_name', row_ref: M(9), kind: 'protected', count: 1 }],
  },
};
const forgetJob = (settings, statement, requestId) => ({
  kind: 'forget',
  request_id: requestId,
  body: { schema_version: 1, user_id: settings.userId, client_session_id: 'test:S', request_id: requestId, statement },
  inChat: false,
  url: settings.url,
  created: Date.now(),
  attempts: 0,
  nextAt: 0,
});

function refusingServer() {
  return serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => REFUSED,
    '/memory/search': () => ({ body: { data: [] } }),
  });
}

test('protect: a refused forget answers incomplete once, with no new prepare and no retry', async () => {
  const server = await refusingServer();
  const settings = await testSettings(server.url, newDir());
  const result = await core.runForget(settings, forgetJob(settings, 'my sister Anna', 'r-protect').body);
  assert.equal(result.status, 'incomplete');
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.equal(server.of('/memory/forget/confirm').length, 1);
  assert.equal(result.forgotten, 0);
});

test('protect: through the queue the refused job ends with its result, neither retried nor rotated', async () => {
  const server = await refusingServer();
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'my sister Anna', 'r-queued')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(queue.result('r-queued').status, 'incomplete');
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.equal(server.of('/memory/forget/confirm').length, 1);
  assert.ok(server.of('/memory/forget/confirm').every((r) => r.body.request_id === 'r-queued'));
  // A second flush finds nothing to send.
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(server.of('/memory/forget/confirm').length, 1);
});

test('protect: an operation conflict would prepare again and retry, which is why a refusal never uses it', async () => {
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => ({ status: 422, body: { code: 'operation_conflict', retryable: false } }),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const result = await core.runForget(settings, forgetJob(settings, 'my sister Anna', 'r-conflict').body);
  assert.equal(result.status, 'retry');
  assert.equal(server.of('/memory/forget/prepare').length, 2);
});
