#!/usr/bin/env node
// A forget answer that the service stopped (status incomplete with what remains:
// the user's own name kept, a memory that would go whole) is final: the plugin
// neither prepares again nor retries, and says incomplete with the remain kinds.
// An incomplete answer without remains keeps today's single re-prepare.
//
//   node --test integrations/core/test/requestkey.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, plan, stubServer, tempDir, testSettings } from './helpers.mjs';

const { runForget } = await import(pathToFileURL(path.join(CORE, 'forget.mjs')).href);

const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

async function serve(handlers) {
  const server = await stubServer(handlers);
  servers.add(server);
  return server;
}

const BODY = { schema_version: 1, user_id: 'quei', client_session_id: 's1', request_id: 'r1', statement: 'my name' };

function stopped(kind) {
  return () => ({ body: {
    schema_version: 1, status: 'incomplete', request_digest: 'x', outcomes: [],
    scope_state: 'ready', remains: [{ surface: 'memory', row_ref: '01JX00000000000000000000F1', kind, count: 1 }],
  } });
}

for (const kind of ['protected', 'bundled']) {
  test(`a forget the service stopped (${kind}) is final: incomplete, no second prepare`, async () => {
    const server = await serve({
      '/memory/forget/prepare': (body) => ({ body: plan(body) }),
      '/memory/forget/confirm': stopped(kind),
    });
    const settings = await testSettings(server.url, tempDir());
    const result = await runForget(settings, BODY, { substitute: false });
    assert.equal(result.status, 'incomplete');
    assert.deepEqual(result.remains, [kind]);
    assert.equal(server.of('/memory/forget/prepare').length, 1);
    assert.equal(server.of('/memory/forget/confirm').length, 1);
  });
}

test('an incomplete answer without remains still prepares once more for a changed target', async () => {
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: {
      schema_version: 1, status: 'incomplete', request_digest: 'x', scope_state: 'ready',
      outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'changed' }],
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, BODY, { substitute: false });
  assert.equal(result.status, 'incomplete');
  assert.equal(result.remains, undefined);
  assert.equal(server.of('/memory/forget/prepare').length, 2);
});
