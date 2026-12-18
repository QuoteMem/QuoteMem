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

test('completed prepare: uses the original verified receipt for the scoped request', async () => {
  const body = { ...BODY, request_key: 'read-s1-r1' };
  const server = await serve({
    '/memory/forget/prepare': () => ({ body: {
      schema_version: 1, status: 'completed', receipt: {
        schema_version: 1, status: 'verified', request_digest: 'x', scope_state: 'ready',
        outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }],
        forgotten: 2, withheld_spans: 3,
      },
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, body, { carry: { sum: { forgotten: 1, sentences: 3 } } });
  assert.deepEqual(result, {
    status: 'forgotten', forgotten: 2, sentences: 3,
    earlier: 0, earlierSentences: 0, changed: 0, bundled: [], excluded: [],
  });
  assert.deepEqual(server.requests.map((row) => [row.route, row.body]), [['/memory/forget/prepare', body]]);
});

test('completed prepare: an incomplete receipt is final even when part was forgotten', async () => {
  const body = { ...BODY, request_key: 'read-s1-r1' };
  const server = await serve({
    '/memory/forget/prepare': () => ({ body: {
      schema_version: 1, status: 'completed', receipt: {
        schema_version: 1, status: 'incomplete', request_digest: 'x', scope_state: 'ready',
        outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }],
        forgotten: 1, withheld_spans: 2,
        remains: [{ surface: 'memory', row_ref: '01JX00000000000000000000F2', kind: 'unchecked', count: 1 }],
      },
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, body);
  assert.deepEqual([result.status, result.forgotten, result.sentences, result.remains], ['incomplete', 1, 2, ['unchecked']]);
  assert.deepEqual(server.requests.map((row) => row.route), ['/memory/forget/prepare']);
});

test('completed prepare: a verified receipt with nothing taken does not trigger a search', async () => {
  const body = { ...BODY, request_key: 'read-s1-r1' };
  const server = await serve({
    '/memory/forget/prepare': () => ({ body: {
      schema_version: 1, status: 'completed', receipt: {
        schema_version: 1, status: 'verified', request_digest: 'x', scope_state: 'ready',
        outcomes: [], forgotten: 0, withheld_spans: 0,
      },
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, body);
  assert.equal(result.status, 'nothing');
  assert.deepEqual(server.requests.map((row) => row.route), ['/memory/forget/prepare']);
});

test('a changed photo warning gets one new plan and reports the confirmed count', async () => {
  const { forgetNote, chatForgetNote } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
  const { chatForgetsOf } = await import(pathToFileURL(path.join(CORE, 'send.mjs')).href);
  let attempts = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ++attempts === 1
      ? { status: 422, body: { code: 'operation_conflict', detail: 'operation_conflict', retryable: false } }
      : { body: { status: 'verified', outcomes: [], forgotten: 1, photos_removed: 2, photo_notice: "Photos may still be in earlier exports." } },
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, BODY, { substitute: false });
  assert.equal(server.of('/memory/forget/prepare').length, 2);
  assert.equal(attempts, 2);
  assert.equal(result.status, 'forgotten');
  assert.match(forgetNote('', result), /2 photos were deleted.*cannot be brought back/);
  assert.match(forgetNote('', result), /earlier exports/);
  const items = chatForgetsOf({ agent: { forgets: [
    { status: 'forgotten', forgotten: 1, photos_removed: 1, photo_notice: "Photos may still be in earlier exports." },
  ] } });
  assert.match(chatForgetNote(items), /earlier exports/);
  assert.match(chatForgetNote(items), /1 photo was deleted.*cannot be brought back/);
});

test('which_one asks for a detail without looking up or displaying either mailbox', async () => {
  const { forgetNote } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
  const server = await serve({
    '/memory/forget/prepare': () => ({ body: {
      status: 'which_one', confirmation: null, candidates: [], decision: null,
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, { ...BODY, statement: 'my mailbox' });
  assert.equal(result.status, 'which_one');
  assert.equal(server.of('/memory/forget/confirm').length, 0);
  assert.equal(server.of('/memory/search').length, 0);
  const note = forgetNote('my mailbox', result);
  assert.match(note, /Ask the user which one/);
  assert.doesNotMatch(note, /@/);
});

test('a question about a part of one memory asks which words to remove', async () => {
  const { forgetNote } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
  let mark = true;
  const server = await serve({
    '/memory/forget/prepare': () => ({ body: {
      status: 'which_one', part_only: mark, confirmation: null, candidates: [], decision: null,
      message: 'Which part should I forget?\nThe mailbox is ana@example.com.',
      possible_matches: ['The mailbox is ana@example.com.'],
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const result = await runForget(settings, { ...BODY, statement: 'my old mailbox' });
  assert.deepEqual(result, { status: 'which_one', part_only: true });
  const note = forgetNote('my old mailbox', result);
  assert.match(note, /A stored memory fits, but the user asked to forget only a part of it\. Nothing was forgotten\./);
  assert.match(note, /which words to remove, and say that the rest stays/);
  assert.doesNotMatch(note, /Several memories|@/);
  // Only the closed value counts; anything else is the question about several memories.
  mark = 'ana@example.com';
  const other = await runForget(settings, { ...BODY, statement: 'my old mailbox' });
  assert.deepEqual(other, { status: 'which_one' });
  assert.match(forgetNote('my old mailbox', other), /Several memories fit\. .*Ask the user which one/);
});

test('progress honors the final verdict without preparing or confirming again', async () => {
  const progress = { status: 'pending', plan_binding: 'a'.repeat(64), forgotten: 12, total: 600 };
  let status = 'incomplete';
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { status: 'pending', progress } }),
    '/memory/forget/read': () => ({ body: {
      progress: { ...progress, status, forgotten: 600 },
    } }),
  });
  const settings = await testSettings(server.url, tempDir());
  const first = await runForget(settings, BODY, { substitute: false });
  assert.equal(first.progress.forgotten, 12);
  const last = await runForget(settings, BODY, { carry: first.carry });
  assert.equal(last.progress.forgotten, 600);
  assert.equal(last.status, 'incomplete');
  status = 'verified';
  const complete = await runForget(settings, BODY, { carry: first.carry });
  assert.equal(complete.status, 'forgotten');
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.equal(server.of('/memory/forget/confirm').length, 1);
  assert.equal(server.of('/memory/forget/read').length, 2);
});
