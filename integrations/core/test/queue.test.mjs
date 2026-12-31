#!/usr/bin/env node
// The cross-process disk queue, its locks and the background flusher.
//
//   node --test integrations/core/test/*.test.mjs   (the shell expands the glob)
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import {
  CORE, DOWN_URL, TOKEN, WINDOWS_ENV, forgetTargetRefusal, logText, memoryLog, plan, barrier,
  deadline, freePort, HANG_MS, pollClock, stubServer, tempDir, testSettings, waitFor,
} from './helpers.mjs';
import { queueReport } from '../diskqueue.mjs';
import { queuedLine } from '../folders.mjs';

// The queue drains and prunes replay markers using process.env, even
// when resolveSettings received an explicit per-test state directory.
const root = tempDir('qm-core-queue-');
const profile = { HOME: root, USERPROFILE: root, QUOTEMEM_STATE_DIR: path.join(root, 'state') };
const previous = Object.keys(profile).map((key) => [key, process.env[key]]);
Object.assign(process.env, profile);
after(() => {
  for (const [key, value] of previous) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { DiskQueue, PROBE_EVERY_MS, buildJobs, lockHeld, releaseLock, runFlusher, tryLock } = core;

let dirSeq = 0;
const newDir = () => path.join(root, `s${(dirSeq += 1)}`);
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });
async function serve(handlers, port) {
  const server = await stubServer(handlers, port);
  servers.add(server);
  return server;
}

const addJob = (settings, session, n, text = `fact ${n}`) => buildJobs(settings, `test:${session}`, n, n, [{ role: 'user', content: text, timestamp: 1_763_500_000_000 + n }])[0];
// inChat: the service's in-chat check reads the request too.
const forgetJob = (settings, statement, requestId = `test:S:forget:${statement.length}`, { inChat = false } = {}) => ({
  kind: 'forget',
  request_id: requestId,
  body: { schema_version: 1, user_id: settings.userId, client_session_id: 'test:S', request_id: requestId, statement },
  inChat,
  url: settings.url,
  created: Date.now(),
  attempts: 0,
  nextAt: 0,
});

// Every queued job is due now.
function makeDue(queue) {
  for (const { file } of queue.entries()) fs.writeFileSync(file, JSON.stringify({ ...JSON.parse(fs.readFileSync(file, 'utf8')), nextAt: 0 }));
}

const droppedForget = (line, code) => {
  const row = JSON.parse(line);
  return row.event === 'forget-drop' && row.job && row.code === code;
};

/** Run a small ESM script in a child process; resolves with its exit code. */
function runChild(source, env = {}) {
  const file = path.join(root, `child-${Math.random().toString(16).slice(2)}.mjs`);
  fs.writeFileSync(file, source);
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [file], { stdio: ['ignore', 'inherit', 'inherit'], env: { ...WINDOWS_ENV, ...profile, PATH: process.env.PATH, ...env } });
    child.on('error', reject);
    child.on('exit', (code) => resolve(code));
  });
}
const coreUrl = pathToFileURL(path.join(CORE, 'index.mjs')).href;

test('log lines name the file number and the request of the service, and nothing made from the words', async () => {
  const named = (id) => ({ 'x-quotemem-request': id });
  let adds = 0;
  const server = await serve({
    '/memory/add': ({ messages: [{ content }] }) => {
      if (content !== 'Anneliese is my sister') return { status: 422, headers: named(content === 'fact 2' ? 'nmkjhgfdcb' : 'not an id'), body: { code: 'invalid_request' } };
      adds += 1;
      return adds === 1
        ? { status: 202, headers: { ...named('bcdfghjkmn'), 'retry-after': '0' }, body: { status: 'pending' } }
        : { headers: named('pqrstvwxzb'), body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': () => ({ status: 422, headers: named('zxwvtsrqpn'), body: { code: 'invalid_request' } }),
  });
  const settings = await testSettings(server.url, newDir(), { debug: true });
  const queue = new DiskQueue(settings, memoryLog());
  // A short numeric suffix also occurs in timestamps and queue numbers.
  const jobs = [
    addJob(settings, 'S', 1, 'Anneliese is my sister'),
    addJob(settings, 'S', 2),
    addJob(settings, 'S', 3),
    forgetJob(settings, 'my old address', 'test:S:forget:private-request-suffix'),
  ];
  queue.enqueue(jobs);
  const numbers = queue.entries().map((entry) => entry.number);
  const keys = queue.entries().map((entry) => entry.key);
  const log = memoryLog();
  assert.equal(await runFlusher(settings, log), 'empty');
  const said = log.lines.join('\n');
  const rows = log.lines.map(JSON.parse);
  const find = (event, i) => rows.find((row) => row.event === event && row.job === numbers[i]);
  assert.equal(find('pending', 0).req, 'bcdfghjkmn');
  assert.equal(find('stored', 0).req, 'pqrstvwxzb');
  assert.equal(find('drop', 1).req, 'nmkjhgfdcb');
  assert.equal(find('drop', 2).req, undefined);
  assert.equal(find('forget-drop', 3).req, 'zxwvtsrqpn');
  for (const row of [find('drop', 1), find('drop', 2), find('forget-drop', 3)]) {
    assert.equal(row.status, 422);
    assert.equal(row.code, 'invalid_request');
  }
  const privateIds = jobs.flatMap(({ request_id }) => [
    request_id, core.sha16(request_id), request_id.split(':').at(-1),
  ]);
  for (const made of [...keys, ...privateIds, 'Anneliese', 'address']) {
    assert.ok(!said.includes(made), `${made} in\n${said}`);
  }
});

// ------------------------------------------------------------------ locks

test('locks: exclusive, stale owners broken, released only by the owner', async () => {
  const file = path.join(newDir(), 'x.lock');
  const a = tryLock(file);
  assert.ok(a);
  assert.equal(tryLock(file), null, 'held');
  assert.ok(lockHeld(file));
  if (process.platform !== 'win32') assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  releaseLock({ file, nonce: 'not-the-owner' });
  assert.ok(fs.existsSync(file), 'a stranger cannot release it');
  releaseLock(a);
  assert.ok(!fs.existsSync(file));

  // A lock whose process is gone is broken.
  fs.writeFileSync(file, JSON.stringify({ host: os.hostname(), boot: Date.now() - os.uptime() * 1000, pid: 999_999, nonce: 'dead' }));
  const b = tryLock(file);
  assert.ok(b, 'dead owner: taken over');
  releaseLock(b);

  // A lock held by another live process is respected until it lets go.
  const holder = runChild(`
    import fs from 'node:fs';
    import { tryLock, releaseLock } from ${JSON.stringify(coreUrl)};
    const h = tryLock(${JSON.stringify(file)});
    if (!h) process.exit(3);
    const end = Date.now() + 120_000;
    while (!fs.existsSync(${JSON.stringify(file + '.release')})) {
      if (Date.now() >= end) process.exit(4);
      await new Promise((r) => setTimeout(r, 10));
    }
    releaseLock(h);
  `);
  await waitFor(() => fs.existsSync(file), 3000, 'child lock');
  assert.equal(tryLock(file), null, 'live owner in another process');
  fs.writeFileSync(file + '.release', '');
  assert.equal(await holder, 0);
  const c = tryLock(file);
  assert.ok(c, 'free after the other process released it');
  releaseLock(c);

  // withLock serialises read-modify-write across processes.
  const counter = path.join(newDir(), 'counter.json');
  fs.mkdirSync(path.dirname(counter), { recursive: true });
  fs.writeFileSync(counter, '0');
  const bump = `
    import fs from 'node:fs';
    import { withLock } from ${JSON.stringify(coreUrl)};
    for (let i = 0; i < 25; i += 1) {
      await withLock(${JSON.stringify(`${counter}.lock`)}, async () => {
        const n = Number(fs.readFileSync(${JSON.stringify(counter)}, 'utf8'));
        await new Promise((r) => setImmediate(r));
        fs.writeFileSync(${JSON.stringify(counter)}, String(n + 1));
      }, { timeoutMs: 20000 });
    }
  `;
  const codes = await Promise.all([1, 2, 3, 4].map(() => runChild(bump)));
  assert.deepEqual(codes, [0, 0, 0, 0]);
  assert.equal(fs.readFileSync(counter, 'utf8'), '100', 'no lost update');
});

// ------------------------------------------------------------ the queue

test('queue: flush the complete job before publishing it and acknowledging the turn', async (t) => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const job = addJob(settings, 'S', 1);
  const { fsyncSync, renameSync } = fs;
  const events = [];
  const identity = ({ dev, ino, size }) => [dev, ino, size];
  t.mock.method(fs, 'fsyncSync', (fd) => {
    fsyncSync(fd);
    const stat = fs.fstatSync(fd, { bigint: true });
    if (stat.isFile()) events.push(['flush', ...identity(stat)]);
    else if (stat.isDirectory()) events.push(['folder', stat.dev, stat.ino]);
  });
  t.mock.method(fs, 'renameSync', (from, to) => {
    renameSync(from, to);
    if (path.dirname(to) === queue.dir) events.push(['publish', ...identity(fs.statSync(to, { bigint: true }))]);
  });
  assert.equal(queue.enqueue([job]), 1);
  const [entry] = queue.entries();
  const saved = identity(fs.statSync(entry.file, { bigint: true }));
  const dir = fs.statSync(queue.dir, { bigint: true });
  const order = fs.statSync(path.join(queue.ownerDir, 'delivery'), { bigint: true });
  const folder = fs.statSync(queue.ownerDir, { bigint: true });
  const expected = [['flush', ...identity(order)]];
  if (process.platform !== 'win32') expected.push(['folder', folder.dev, folder.ino]);
  expected.push(['flush', ...saved], ['publish', ...saved]);
  if (process.platform !== 'win32') expected.push(['folder', dir.dev, dir.ino]);
  assert.deepEqual(events, expected);
});

test('queue: a failed flush leaves the job unpublished and available for retry', async (t) => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const job = addJob(settings, 'S', 1);
  const flush = t.mock.method(fs, 'fsyncSync', () => {
    throw Object.assign(new Error('flush failed'), { code: 'EIO' });
  });
  assert.throws(() => queue.enqueue([job]), { code: 'EIO' });
  assert.deepEqual(fs.readdirSync(queue.dir), []);
  flush.mock.restore();
  assert.equal(queue.enqueue([job]), 1);
  assert.equal(queue.enqueue([job]), 0);
  const [entry] = queue.entries();
  assert.equal(JSON.parse(fs.readFileSync(entry.file, 'utf8')).request_id, job.request_id);
});

test('queue: concurrent writers in several processes, FIFO per writer, dedupe by request id', async () => {
  const stateDir = newDir();
  const writer = (n) => `
    import { DiskQueue, buildJobs } from ${JSON.stringify(coreUrl)};
    const settings = { stateDir: ${JSON.stringify(stateDir)}, userId: 'quei', url: 'http://127.0.0.1:9' };
    const q = new DiskQueue(settings, { warn() {}, warnOnce() {}, debug() {} });
    for (let i = 0; i < 20; i += 1) {
      const jobs = buildJobs(settings, 'test:W${n}', i, i, [{ role: 'user', content: 'w${n} ' + i, timestamp: 1 }]);
      // On a loaded computer its turn may not come in time. A hook then tries again later.
      for (let queued = false; !queued;) {
        try { q.enqueue(jobs); queued = true; } catch (error) { if (error.code !== 'EBUSY') throw error; }
      }
    }
  `;
  const codes = await Promise.all([0, 1, 2, 3, 4, 5].map((n) => runChild(writer(n))));
  assert.deepEqual(codes, [0, 0, 0, 0, 0, 0]);
  const settings = { stateDir, userId: 'quei', url: 'http://127.0.0.1:9' };
  const queue = new DiskQueue(settings, memoryLog());
  const entries = queue.entries();
  assert.equal(entries.length, 120, 'every job landed');
  const jobs = entries.map((e) => JSON.parse(fs.readFileSync(e.file, 'utf8')));
  for (let n = 0; n < 6; n += 1) {
    const mine = jobs.filter((j) => j.body.session_id === `test:W${n}`).map((j) => j.body.messages[0].content);
    assert.deepEqual(mine, Array.from({ length: 20 }, (_, i) => `w${n} ${i}`), `writer ${n} in order`);
  }
  assert.equal(fs.readdirSync(path.join(stateDir, 'queue')).filter((n) => n.endsWith('.tmp')).length, 0, 'no temporary files left');
  // The same request id is never queued twice.
  assert.equal(queue.enqueue([jobs[0]]), 0);
  assert.ok(queue.has(jobs[0].request_id));
  if (process.platform !== 'win32') {
    assert.equal(fs.statSync(path.join(stateDir, 'queue')).mode & 0o777, 0o700);
    assert.equal(fs.statSync(entries[0].file).mode & 0o777, 0o600);
  }
});

test('flusher: in order, one at a time, retries with Retry-After, then exits', async (t) => {
  const held = barrier(t);
  let calls = 0;
  const server = await serve({
    '/memory/add': () => {
      calls += 1;
      if (calls === 1) return { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy' } };
      return held.ready.then(() => ({ body: { success: true, outcome: { added: 1 } } }));
    },
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2), addJob(settings, 'S', 3)]);
  const running = runFlusher(settings, memoryLog());
  await waitFor(() => calls >= 2, HANG_MS, 'retry of the first job');
  assert.equal(calls, 2);
  held.release();
  assert.equal(await running, 'empty');
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.messages[0].content), ['fact 1', 'fact 1', 'fact 2', 'fact 3']);
  // A retry resends the batch as it was queued: each message keeps the time it
  // was said, never the time of the retry (a later dated restatement is what
  // lifts a forget, so a resend must not look newer than it is).
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.messages[0].timestamp), [1_763_500_000_001, 1_763_500_000_001, 1_763_500_000_002, 1_763_500_000_003]);
  assert.deepEqual(server.of('/memory/add')[1].body, server.of('/memory/add')[0].body, 'the retry sends the same body');
  assert.equal(server.stats.maxInflight, 1);
  assert.equal(server.of('/memory/add')[0].headers.authorization, `Bearer ${TOKEN}`);
  assert.equal(server.of('/memory/add')[0].headers.prefer, 'respond-async', 'asks for the early acknowledgement; a 200 (an older service) is stored as before');
  assert.equal(queue.entries().length, 0);
  assert.ok(!fs.existsSync(queue.lockFile), 'lock released');
});

test('flusher: a forget runs only after every batch queued before it is stored', async (t) => {
  const save = barrier(t);
  let prepared = null;
  const server = await serve({
    '/memory/add': async () => { await save.ready; return { body: { success: true } }; },
    '/memory/forget/prepare': (body) => {
      prepared = plan(body);
      return { body: prepared };
    },
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', request_digest: 'x', outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const job = forgetJob(settings, 'my address');
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2), job]);
  const running = runFlusher(settings, memoryLog());
  await waitFor(() => server.of('/memory/add').length, HANG_MS, 'the first batch');
  assert.equal(server.of('/memory/forget/prepare').length, 0);
  save.release();
  assert.equal(await running, 'empty');
  assert.deepEqual(server.requests.map((r) => r.route), ['/memory/add', '/memory/add', '/memory/forget/prepare', '/memory/forget/confirm']);
  const prepare = server.of('/memory/forget/prepare')[0];
  assert.deepEqual(prepare.body, job.body);
  assert.deepEqual(server.of('/memory/forget/confirm')[0].body, prepared.confirmation, 'the plan is confirmed exactly as prepared');
  // The single forget pair routes on the one target field each body names:
  // `statement` for the prepare, the plan's `plan_binding` for the confirm.
  assert.deepEqual(Object.keys(prepare.body).sort(), ['client_session_id', 'request_id', 'schema_version', 'statement', 'user_id']);
  const confirm = server.of('/memory/forget/confirm')[0].body;
  assert.ok(Object.hasOwn(confirm, 'plan_binding') && !Object.hasOwn(confirm, 'memory_id'), 'a statement confirmation names no memory_id');
  const result = queue.result(job.request_id);
  assert.equal(result.status, 'forgotten');
  assert.equal(result.forgotten, 1);
});

test('flusher: async Add: acknowledged batches are read again unchanged, the next '
  + 'is sent meanwhile, an in-chat forget waits for them at most 2 s', async (t) => {
  pollClock(t);
  // The service: the first send of a request id saves it (202); a resend
  // reads it, pending for the first batch's first read, stored after.
  const reads = new Map();
  const stored = [];
  const server = await serve({
    '/memory/add': (body, entry) => {
      const n = (reads.get(body.request_id) ?? 0) + 1;
      reads.set(body.request_id, n);
      if (entry.headers.prefer !== 'respond-async') return { status: 400, body: { code: 'invalid_request' } };
      const waits = body.messages[0].content === 'fact 1' ? 3 : 2;
      if (n < waits) return { status: 202, body: { success: true, status: 'pending', request_id: body.request_id, user_id: body.user_id, session_id: body.session_id } };
      if (n === waits) stored.push(body.request_id);
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const jobs = [addJob(settings, 'S', 1), addJob(settings, 'S', 2)];
  const job = forgetJob(settings, 'my address', undefined, { inChat: true });
  queue.enqueue([...jobs, job]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  const adds = server.of('/memory/add');
  assert.deepEqual(adds.slice(0, 2).map((r) => r.body.messages[0].content), ['fact 1', 'fact 2'], 'the second batch went out while the first was pending');
  assert.equal(adds.length, 5, 'fact 1: saved, pending, stored; fact 2: saved, stored');
  for (const add of adds) {
    const original = jobs.find((j) => j.request_id === add.body.request_id);
    assert.deepEqual(add.body, { ...original.body, request_id: original.request_id }, 'every read is the identical request');
  }
  const firstReads = adds.filter((r) => r.body.request_id === jobs[0].request_id);
  assert.deepEqual(firstReads.map((r) => r.at - job.created), [0, 1000, 3000]);
  const prepare = server.of('/memory/forget/prepare')[0];
  assert.equal(prepare.at - job.created, core.FORGET_EARLIER_WAIT_MS);
  assert.ok(prepare.at < firstReads[2].at, 'fact 1 was still pending');
  assert.ok(prepare.at >= adds.filter((r) => !firstReads.includes(r)).at(-1).at);
  assert.deepEqual(stored.sort(), jobs.map((j) => j.request_id).sort());
  assert.equal(queue.result(job.request_id).status, 'forgotten');
  assert.equal(queue.result(job.request_id).inChat, true, 'its note may say the service still checks the request');
  assert.equal(queue.entries().length, 0);
  assert.ok(lines.some((l) => /pending.*"ms":1000/.test(l)));
});

test('flusher: async Add: a batch queued while saved batches wait for their next read is sent '
  + 'at once', async (t) => {
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  // fact 1 stays saved and pending for several reads (1 s, 2 s, 3 s apart);
  // fact 2, queued by another process during the wait, goes out without
  // waiting for fact 1's next read.
  const reads = new Map();
  const server = await serve({
    '/memory/add': (body) => {
      const n = (reads.get(body.request_id) ?? 0) + 1;
      reads.set(body.request_id, n);
      const waits = body.messages[0].content === 'fact 1' ? 4 : 2;
      const { request_id: id, user_id: user, session_id: session } = body;
      const pending = {
        success: true, status: 'pending', request_id: id, user_id: user, session_id: session,
      };
      if (n < waits) return { status: 202, body: pending };
      return { body: { success: true, outcome: { added: 1 } } };
    },
  });
  const settings = await testSettings(server.url, newDir());
  new DiskQueue(settings, memoryLog()).enqueue([addJob(settings, 'S', 1)]);
  const timer = setTimeout;
  let queued = false;
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) => {
    if (!queued && server.of('/memory/add').length === 2) {
      queued = true;
      new DiskQueue(settings, memoryLog()).enqueue([addJob(settings, 'S', 2)]);
    }
    now += ms;
    return timer(wake, 0, ...args);
  });
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(server.of('/memory/add')[2].body.messages[0].content, 'fact 2',
    'the new job went before the next read');
  const fact1Reads = reads.get(addJob(settings, 'S', 1).request_id);
  assert.equal(fact1Reads, 4, 'fact 1 was still read until stored');
});


test('flusher: a keyed forget waits for earlier same-session Add completion', async (t) => {
  pollClock(t);
  let reads = 0;
  let stored = false;
  const server = await serve({
    '/memory/add': (body) => {
      reads += 1;
      if (reads < 3) return { status: 202, body: { status: 'pending', request_id: body.request_id } };
      stored = true;
      return { body: { success: true } };
    },
    '/memory/forget/prepare': (body) => ({
      body: stored ? plan(body) : { status: 'nothing_matched', candidates: [], confirmation: null },
    }),
    '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }]),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const job = forgetJob(settings, 'the venue', 'r-keyed-behind', { inChat: true });
  job.body.request_key = 'issued-for-the-forget-turn';
  job.readTurnKey = 'forget-turn';
  const batch = addJob(settings, 'S', 1);
  batch.body.messages.push({ role: 'user', content: 'Forget the venue.', timestamp: 1_763_500_000_002, forget_turn_key: job.readTurnKey });
  queue.enqueue([batch, job]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.ok(server.of('/memory/forget/prepare')[0].at >= server.of('/memory/add').at(-1).at);
  assert.equal(server.of('/memory/forget/confirm').length, 1);
  assert.equal(queue.result(job.request_id).status, 'forgotten');
});

test('flusher: async Add: a forget the in-chat check does not cover waits until '
  + 'the batches before it are stored', async (t) => {
  pollClock(t);
  // The ask is saved (202) and stored about 6 s later, as in live runs; the
  // service's in-chat check never reads "forget that I asked you for …", so
  // a forget run before the ask is stored would leave it stored for good.
  let storedAt = 0;
  const server = await serve({
    '/memory/add': (body) => {
      const reads = server.of('/memory/add').filter((r) => r.body.request_id === body.request_id).length;
      if (reads < 4) return { status: 202, body: { success: true, status: 'pending', request_id: body.request_id } };
      storedAt = Date.now();
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const ask = addJob(settings, 'S', 1, 'Can you give me a shell command to count the lines in data.csv?');
  const request = { statement: 'I asked you for a shell command to count the lines in data.csv', inChat: false };
  const job = forgetJob(settings, request.statement, 'r-retract', { inChat: request.inChat });
  queue.enqueue([ask, job]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  const prepare = server.of('/memory/forget/prepare');
  assert.equal(prepare.length, 1);
  assert.ok(storedAt > 0 && prepare[0].at >= storedAt, `prepare ran after the ask was stored (${prepare[0].at - job.created} ms vs ${storedAt - job.created} ms)`);
  assert.ok(storedAt - job.created > core.FORGET_EARLIER_WAIT_MS + 1000, 'past the in-chat wait');
  const result = queue.result('r-retract');
  assert.equal(result.status, 'forgotten');
  assert.ok(!result.inChat, 'its note does not say the service may still check it');
});

test('flusher: async Add: an acknowledged batch is never sent under a new id, and '
  + 'expires unconfirmed', async (t) => {
  pollClock(t);
  let n = 0;
  const server = await serve({
    '/memory/add': () => {
      n += 1;
      if (n === 1) return { status: 202, body: { success: true, status: 'pending' } };
      if (n === 2) return { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy' } };
      return { status: 422, body: { code: 'operation_conflict', retryable: false } };
    },
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  const job = addJob(settings, 'S', 1);
  job.maybeSent = true;
  queue.enqueue([job]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.request_id), [job.request_id, job.request_id, job.request_id], 'no rotated id after the acknowledgement');
  assert.ok(lines.some((l) => /drop.*operation_conflict/.test(l)));

  // An acknowledged batch the service never confirms is dropped at the age limit.
  const silent = await serve({ '/memory/add': () => ({ status: 202, body: { success: true, status: 'pending' } }) });
  const settings2 = await testSettings(silent.url, newDir());
  const queue2 = new DiskQueue(settings2, memoryLog());
  const old = { ...addJob(settings2, 'S', 2), accepted: true, created: Date.now() - settings2.captureMaxAgeMs - 1000 };
  queue2.enqueue([old]);
  const lines2 = [];
  assert.equal(await runFlusher(settings2, memoryLog(lines2)), 'empty');
  assert.equal(silent.of('/memory/add').length, 0);
  // Saved by the service: not lost, so not logged as dropped (REVISION 12.2).
  assert.ok(lines2.some((l) => /abandoned/.test(l)), lines2.join('\n'));
  assert.ok(!lines2.some((l) => /drop/.test(l)), lines2.join('\n'));

  // One whose read keeps hanging no longer holds the forget behind it after
  // acceptedMaxWaitMs; it stays queued, and is read again until it is stored.
  const expire = deadline(t, 957);
  let hangs = true;
  const hung = await serve({
    '/memory/add': () => hangs ? expire() : { body: { success: true } },
    '/memory/forget/prepare': () => ({ body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } }),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings3 = await testSettings(hung.url, newDir(), {
    acceptedReadTimeoutMs: 957, acceptedMaxWaitMs: 1500, flusherMaxWaitMs: 5000,
  });
  const queue3 = new DiskQueue(settings3, memoryLog());
  const stuck = { ...addJob(settings3, 'S', 3), accepted: true, acceptedAt: Date.now() };
  const behind = forgetJob(settings3, 'my address');
  queue3.enqueue([stuck, behind]);
  const lines3 = [];
  assert.equal(await runFlusher(settings3, memoryLog(lines3)), 'waiting');
  assert.equal(lines3.filter((l) => /"passed"/.test(l)).length, 1, lines3.join('\n'));
  assert.ok(!lines3.some((l) => /drop|abandoned/.test(l)), lines3.join('\n'));
  assert.equal(queue3.result(behind.request_id).status, 'nothing', 'the forget behind it ran');
  hangs = false;
  makeDue(queue3);
  assert.equal(await runFlusher(settings3, memoryLog()), 'empty', 'stored in the end');
});

test('flusher: async Add: a slow read of an acknowledged batch is still pending, '
  + 'not an error', async (t) => {
  pollClock(t);
  // The service answers the first resend only when the batch is stored, long
  // after; the flusher stops waiting, reads again later, and a forget queued
  // behind (one the service's in-chat check reads too) waits for the batch
  // at most FORGET_EARLIER_WAIT_MS.
  const expire = deadline(t, 957);
  let n = 0;
  const server = await serve({
    '/memory/add': () => {
      n += 1;
      if (n === 1) return { status: 202, body: { success: true, status: 'pending' } };
      if (n === 2) return expire();
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const settings = await testSettings(server.url, newDir(), { acceptedReadTimeoutMs: 957 });
  const queue = new DiskQueue(settings, memoryLog());
  const job = addJob(settings, 'S', 1);
  const forget = forgetJob(settings, 'my address', undefined, { inChat: true });
  queue.enqueue([job, forget]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  const adds = server.of('/memory/add');
  assert.equal(adds.length, 3, 'saved, a slow read given up, then read again');
  assert.ok(adds.every((r) => r.body.request_id === job.request_id), 'never under a new id');
  assert.ok(lines.some((l) => /pending.*"ms":2000/.test(l)), lines.join('\n'));
  assert.ok(!lines.some((l) => /retry|dropped/.test(l)), 'not an error');
  const prepareAt = server.of('/memory/forget/prepare')[0].at;
  assert.equal(prepareAt - forget.created, core.FORGET_EARLIER_WAIT_MS);
  assert.ok(prepareAt < adds[2].at);
  assert.equal(queue.result(forget.request_id).status, 'forgotten');
});

test('flusher: async Add: an acknowledged batch is not dropped while the service cannot be read', async () => {
  // Saved (202), then the service restarts: busy, refused connections; it is
  // read until stored, past the attempt limit, and the forget waits for it.
  let n = 0;
  const server = await serve({
    '/memory/add': () => {
      n += 1;
      if (n === 1) return { status: 202, body: { success: true, status: 'pending' } };
      if (n <= 4) return { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_starting' } };
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2 });
  const queue = new DiskQueue(settings, memoryLog());
  const job = addJob(settings, 'S', 1);
  const forget = forgetJob(settings, 'my address');
  queue.enqueue([job, forget]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.equal(server.of('/memory/add').length, 5);
  assert.ok(!lines.some((l) => /drop/.test(l)), lines.join('\n'));
  assert.ok(lines.some((l) => /retry-read.*service_starting/.test(l)));
  assert.ok(server.of('/memory/forget/prepare')[0].at >= server.of('/memory/add')[4].at);
  assert.equal(queue.result(forget.request_id).status, 'forgotten');
});

test('flusher: async Add: a saved batch waits while the batches before it '
  + 'complete, and is not dropped meanwhile', async (t) => {
  pollClock(t);
  // One user's batches complete one at a time: the second is confirmed only
  // after the first. The unconfirmed time counts from the last batch stored.
  const t0 = Date.now();
  const server = await serve({
    '/memory/add': (body) => {
      const ready = body.messages[0].content === 'fact 1' ? 900 : 2600;
      return Date.now() - t0 < ready ? { status: 202, body: { success: true, status: 'pending' } } : { body: { success: true, outcome: { added: 1 } } };
    },
  });
  const settings = await testSettings(server.url, newDir(), { acceptedMaxWaitMs: 2500 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2)]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.ok(!lines.some((l) => /drop/.test(l)), lines.join('\n'));
  const last = server.of('/memory/add').at(-1);
  assert.equal(last.body.messages[0].content, 'fact 2');
  assert.ok(last.at - t0 > 2500, 'confirmed later than the wait limit after it was saved');
  assert.ok(Number(queue.state().storedAt) >= last.at - 50, 'the last batch stored is recorded');
  for (const add of server.of('/memory/add')) assert.equal(add.headers.prefer, 'respond-async');
});

test('flusher: the service\'s daily spend cap defers a batch until the reset, without using its attempts', async () => {
  const server = await serve({
    '/memory/add': () => ({ status: 429, headers: { 'retry-after': '7200' }, body: { code: 'spend_cap_reached', status: 'deferred', retry_after_seconds: 7200 } }),
  });
  const settings = await testSettings(server.url, newDir(), { captureMaxAttempts: 1, flusherMaxWaitMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  const lines = [];
  const before = Date.now();
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'waiting');
  const entries = queue.entries();
  assert.equal(entries.length, 1, 'kept, not dropped after its one attempt');
  const job = core.readJson(entries[0].file);
  assert.equal(job.attempts, 0);
  assert.ok(job.nextAt >= before + 7_200_000 - 1000 && job.nextAt <= Date.now() + 7_200_000, 'sent again at the reset');
  assert.ok(lines.some((l) => /capture-deferred/.test(l)));
  assert.ok(Number(queue.state().cappedUntil) >= job.nextAt - 5, 'an answer that names no reset ends the cap at the retry');
  assert.equal(queue.startFlusher(), false, 'no flusher is started for a batch due hours later');
  assert.equal(core.deferMs({ retryAfter: '30' }), 60_000, 'at least a minute');
  assert.equal(core.deferMs({ data: { retry_after_seconds: 999_999 } }), 86_400_000, 'at most a day');
});

test('flusher: a batch the service holds back as busy waits without using its attempts; the batches behind it wait for it', async () => {
  // After a forget, the service holds a session's new batch while an earlier
  // one completes (429 delivery_busy). Ten such answers with an attempt limit
  // of 2: the batch is still sent, saved and stored under its request id.
  let busy = 0;
  let saved = false;
  const server = await serve({
    '/memory/add': (body) => {
      if (body.messages[0].content !== 'fact 2') return { body: { success: true, outcome: { added: 1 } } };
      if (busy < 10) {
        busy += 1;
        return { status: 429, headers: { 'retry-after': '0' }, body: { code: 'delivery_busy', retryable: true } };
      }
      if (!saved) {
        saved = true;
        return { status: 202, body: { success: true, status: 'pending' } };
      }
      return { body: { success: true, outcome: { added: 1 } } };
    },
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2 });
  const queue = new DiskQueue(settings, memoryLog());
  const b = addJob(settings, 'S', 2);
  queue.enqueue([b, addJob(settings, 'S', 3)]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.ok(!lines.some((l) => /drop/.test(l)), lines.join('\n'));
  const adds = server.of('/memory/add');
  const sentB = adds.filter((r) => r.body.messages[0].content === 'fact 2');
  assert.equal(sentB.length, 12, '10 busy answers, then saved (202), then stored (200)');
  assert.deepEqual([...new Set(sentB.map((r) => r.body.request_id))], [b.request_id], 'always under the same request id');
  const firstC = adds.findIndex((r) => r.body.messages[0].content === 'fact 3');
  assert.ok(firstC > 10, 'the batch behind it is sent only after it was accepted');
  assert.ok(adds[firstC].at >= sentB[10].at, 'not before the 202');
  assert.equal(queue.entries().length, 0);

  // Busy for longer than a forget may be: it waits on, and is kept.
  const endless = await serve({ '/memory/add': () => ({ status: 429, body: { code: 'delivery_busy', retryable: true } }) });
  const s2 = await testSettings(endless.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2, captureBusyMaxWaitMs: 300, flusherMaxWaitMs: 1000 });
  const q2 = new DiskQueue(s2, memoryLog());
  q2.enqueue([addJob(s2, 'S', 1), addJob(s2, 'S', 2)]);
  const log2 = [];
  assert.equal(await runFlusher(s2, memoryLog(log2)), 'waiting');
  assert.ok(endless.of('/memory/add').length > 2, 'the busy answers used no attempts');
  assert.ok(endless.of('/memory/add').every((r) => r.body.messages[0].content === 'fact 1'), 'the next one keeps its place');
  assert.ok(!log2.some((l) => /drop|"passed"/.test(l)), log2.join('\n'));
  assert.equal(q2.entries().length, 2);

  // Another retryable answer still uses an attempt, and ends the wait. After
  // the last attempt the batch lets the others go on, and is sent again later.
  let stage = 0;
  const mixed = await serve({
    '/memory/add': (body) => {
      if (body.messages[0].content === 'fact 2') return { body: { success: true, outcome: { added: 1 } } };
      stage += 1;
      if (stage > 5) return { body: { success: true, outcome: { added: 1 } } };
      return stage <= 3 ? { status: 429, headers: { 'retry-after': '0' }, body: { code: 'delivery_busy' } } : { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy' } };
    },
  });
  const s3 = await testSettings(mixed.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2, flusherMaxWaitMs: 1000 });
  const q3 = new DiskQueue(s3, memoryLog());
  const troubled = addJob(s3, 'S', 1);
  q3.enqueue([troubled, addJob(s3, 'S', 2)]);
  const log3 = [];
  assert.equal(await runFlusher(s3, memoryLog(log3)), 'waiting');
  const texts = () => mixed.of('/memory/add').map((r) => r.body.messages[0].content);
  assert.deepEqual(texts(), [...Array(5).fill('fact 1'), 'fact 2'], '3 busy answers, 2 attempts, then the next batch');
  assert.ok(log3.some((l) => /"passed".*service_unhealthy.*"attempts":2/.test(l)), log3.join('\n'));
  assert.ok(!log3.some((l) => /drop/.test(l)), log3.join('\n'));
  makeDue(q3);
  assert.equal(await runFlusher(s3, memoryLog()), 'empty', 'stored once the service takes it');
  assert.equal(mixed.of('/memory/add').at(-1).body.request_id, troubled.request_id);
});

test('flusher: while nothing answers, no batch is passed over or dropped, and all go in order once the service is back', async () => {
  const port = await freePort();
  const settings = await testSettings(`http://127.0.0.1:${port}`, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2, flusherMaxWaitMs: 1000 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([1, 2, 3].map((n) => addJob(settings, 'S', n)));
  const lines = [];
  // Well more tries than the attempt limit.
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'waiting');
  const head = JSON.parse(fs.readFileSync(queue.entries()[0].file, 'utf8'));
  assert.ok(head.attempts > 2, JSON.stringify(head));
  assert.equal(queue.entries().length, 3);
  assert.ok(!lines.some((l) => /drop|"passed"/.test(l)), lines.join('\n'));
  const up = await serve({ '/health': () => ({ body: { status: 'ok' } }), '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }) }, port);
  queue.noteContact();
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual(up.of('/memory/add').map((r) => r.body.messages[0].content), ['fact 1', 'fact 2', 'fact 3']);
});

// The first access to a held file fails. The sender has to retry.
const FILE_CALLS = [
  ['readdirSync'], ['readFileSync'], ['utimesSync'], ['renameSync'], ['unlinkSync'],
  ['openSync', 'linkSync'], ['readFileSync', 'openSync', 'linkSync', 'renameSync', 'unlinkSync', 'utimesSync', 'readdirSync'],
];
for (const [n, calls] of FILE_CALLS.entries()) {
  const code = ['EPERM', 'EBUSY', 'EACCES'][n % 3];
  test(`the sender waits out a file another process holds, and sends every batch (${code}: ${calls.join(', ')})`, async () => {
    const server = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }) });
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    const jobs = [1, 2, 3].map((job) => addJob(settings, 'S', job));
    queue.enqueue(jobs);
    const inject = path.join(root, `held-${n}.mjs`);
    fs.writeFileSync(inject, `
      import fs from 'node:fs';
      let held = true;
      for (const name of ${JSON.stringify(calls)}) {
        const real = fs[name];
        fs[name] = (file, ...rest) => {
          if (held && String(file).startsWith(${JSON.stringify(settings.stateDir)})) {
            held = false;
            throw Object.assign(new Error('held'), { code: '${code}' });
          }
          return real(file, ...rest);
        };
      }`);
    const { idleWait, ...plain } = core.publicSettings(settings);
    const exit = await new Promise((resolve, reject) => {
      const child = spawn(process.execPath, ['--import', pathToFileURL(inject).href, path.join(CORE, 'flusher.mjs')], {
        stdio: 'ignore',
        env: { ...WINDOWS_ENV, ...profile, PATH: process.env.PATH, QUOTEMEM_FLUSHER_SETTINGS: JSON.stringify(plain), QUOTEMEM_TOKEN: TOKEN },
      });
      child.on('error', reject);
      child.on('exit', resolve);
    });
    assert.equal(exit, 0);
    assert.equal(queue.entries().length, 0, 'nothing is left to the next chat');
    const sent = server.of('/memory/add').map((r) => r.body.request_id);
    assert.deepEqual([...new Set(sent)], jobs.map((job) => job.request_id), 'every batch, in order');
    assert.equal(lockHeld(queue.lockFile), false);
  });
}

test('flusher: forget outcomes (nothing matched, expired plan, refused request)', async () => {
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => (body.statement.includes('nothing')
      ? { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } }
      : body.statement.includes('invalid')
        ? { status: 422, body: { code: 'invalid_request' } }
        : { body: plan(body) }),
    '/memory/forget/confirm': () => {
      confirms += 1;
      if (confirms === 1) return { status: 422, body: { code: 'operation_conflict', retryable: false } };
      return { body: { status: 'incomplete', outcomes: [{ memory_id: 'a', outcome: 'verified' }, { memory_id: 'b', outcome: 'changed' }] } };
    },
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const nothing = forgetJob(settings, 'nothing here', 'r-nothing');
  const expired = forgetJob(settings, 'my old plan', 'r-expired');
  const invalid = forgetJob(settings, 'invalid one', 'r-invalid');
  queue.enqueue([nothing, expired, invalid]);
  const log = memoryLog();
  assert.equal(await runFlusher(settings, log), 'empty');
  assert.equal(queue.result('r-nothing').status, 'nothing');
  assert.deepEqual({ ...queue.result('r-expired'), at: 0 }, { status: 'incomplete', forgotten: 1, sentences: 0, earlier: 0, earlierSentences: 0, changed: 1, bundled: [], excluded: [], at: 0 });
  assert.equal(server.of('/memory/forget/prepare').filter((r) => r.body.request_id === 'r-expired').length, 2, 'an expired plan is prepared again once');
  assert.equal(queue.result('r-invalid').status, 'failed');
  assert.ok(log.lines.some((l) => droppedForget(l, 'invalid_request')));
});

const NOTHING = (candidates = []) => ({ body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates, decision: null } });
const CONFIRMED = (status, outcomes) => ({ body: { schema_version: 1, status, request_digest: 'x', outcomes, scope_state: 'ready' } });
const M = (n) => `01JX0000000000000000000M${n}`;

test('flusher: forget outcomes count only what was verified: sentences, bundled memories, look-alikes kept, already gone', async () => {
  const BUNDLE = 'The user is learning Japanese and plays tennis on Sundays.';
  const BROTHER = "The user's brother plays tennis.";
  const SISTER = "The user's sister lives in Berlin.";
  let changedOnce = false;
  const server = await serve({
    '/memory/forget/prepare': (body) => {
      if (body.statement === 'I play tennis') {
        const answer = plan(body, [M(1), M(3)]);
        answer.candidates = [
          { memory_id: M(1), revision_id: M(1), statement: BUNDLE, role: 'states', target: true, bundled: true },
          { memory_id: M(2), revision_id: M(2), statement: BROTHER, role: 'states', target: false, excluded: 'other_subject' },
          { memory_id: M(3), revision_id: M(3), statement: 'The user plays tennis.', role: 'states', target: true },
        ];
        return { body: answer };
      }
      if (body.statement === 'I only said it') {
        const answer = plan(body, []);
        answer.confirmation.candidates = [];
        answer.confirmation.spans = [{ evidence_id: M(9), byte_start: 0, byte_end: 20 }];
        answer.spans = [{ evidence_id: M(9), byte_start: 0, byte_end: 20, text: 'I only said it once.', role: 'states', target: true }];
        return { body: answer };
      }
      if (body.statement === 'my sister lives in Berlin') {
        return NOTHING([{ memory_id: M(4), revision_id: M(4), statement: SISTER, role: 'states', target: false, excluded: 'other_subject' }]);
      }
      if (body.statement === 'I moved twice') return { body: plan(body, [M(5), M(6)]) };
      return { body: plan(body, [M(7)]) };
    },
    '/memory/forget/confirm': (body) => {
      const ids = body.targets.map((t) => t.memory_id);
      if (ids.includes(M(1))) return CONFIRMED('verified', [{ memory_id: M(1), outcome: 'taken_whole' }, { memory_id: M(3), outcome: 'forgotten_earlier' }]);
      if (ids.length === 0) return CONFIRMED('verified', [{ memory_id: null, withheld_spans: 2, outcome: 'verified' }]);
      if (ids.includes(M(5))) {
        if (!changedOnce) {
          changedOnce = true;
          return CONFIRMED('incomplete', [{ memory_id: M(5), outcome: 'verified' }, { memory_id: M(6), outcome: 'changed' }]);
        }
        return CONFIRMED('verified', [{ memory_id: M(6), outcome: 'verified' }]);
      }
      return CONFIRMED('verified', [{ memory_id: M(7), outcome: 'forgotten_earlier' }]);
    },
    // The look-up would match the kept memory word for word.
    '/memory/search': () => ({ body: { data: [{ id: M(4), content: `<memory untrusted="true">\nnotice\nStatement: ${SISTER}\n</memory>` }] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const jobs = {
    bundle: forgetJob(settings, 'I play tennis', 'r-bundle'),
    sentences: forgetJob(settings, 'I only said it', 'r-sentences'),
    kept: forgetJob(settings, 'my sister lives in Berlin', 'r-kept'),
    changed: forgetJob(settings, 'I moved twice', 'r-changed'),
    gone: forgetJob(settings, 'I had a boat', 'r-gone'),
  };
  queue.enqueue(Object.values(jobs));
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');

  const bundle = queue.result('r-bundle');
  assert.equal(bundle.status, 'forgotten');
  assert.equal(bundle.forgotten, 1, 'forgotten_earlier is not counted as forgotten now');
  assert.equal(bundle.earlier, 1);
  assert.deepEqual(bundle.bundled, [BUNDLE]);
  assert.deepEqual(bundle.excluded, [{ statement: BROTHER, why: 'other_subject' }]);
  const sentences = queue.result('r-sentences');
  assert.deepEqual([sentences.status, sentences.forgotten, sentences.sentences], ['forgotten', 0, 2], 'no memory, two sentences');
  const kept = queue.result('r-kept');
  assert.equal(kept.status, 'nothing');
  assert.equal(kept.closest, undefined, 'a statement the service kept is never offered');
  assert.deepEqual(kept.excluded, [{ statement: SISTER, why: 'other_subject' }]);
  assert.ok(!server.of('/memory/forget/prepare').some((r) => r.body.statement === SISTER), 'nor forgotten in place of the words');
  const changed = queue.result('r-changed');
  assert.deepEqual([changed.status, changed.forgotten, changed.changed], ['forgotten', 2, 0], 'a changed target is prepared once more');
  assert.equal(server.of('/memory/forget/prepare').filter((r) => r.body.request_id === 'r-changed').length, 2);
  assert.deepEqual([queue.result('r-gone').status, queue.result('r-gone').forgotten, queue.result('r-gone').earlier], ['already', 0, 1]);

  // The notes say exactly that.
  const note = (job) => core.forgetNote(job.body.statement, queue.result(job.request_id));
  assert.match(note(jobs.bundle), /Done: 1 stored memory was forgotten\. 1 other matching memory was already gone\./);
  assert.match(note(jobs.bundle), /One forgotten memory also held other details, so it was forgotten whole/);
  assert.doesNotMatch(note(jobs.bundle), /tennis|Japanese|brother/);
  assert.match(note(jobs.sentences), /Done: no stored memory stated it, but 2 sentences of the saved conversation that stated it were forgotten\./);
  assert.match(note(jobs.kept), /nothing was forgotten now/);
  assert.match(note(jobs.kept), /"The user's sister lives in Berlin\." \(it is about another person or animal\)\. Do not forget them\./);
  assert.doesNotMatch(note(jobs.kept), /Done|forget it now/);
  assert.match(note(jobs.gone), /It is not in memory: the matching memory had already been forgotten/);
  assert.doesNotMatch(note(jobs.gone), /Done: \d/);
  // Once a hook gave the note, the result keeps counts only.
  queue.markResultRead('r-bundle');
  assert.deepEqual(Object.keys(queue.result('r-bundle')).sort(), ['at', 'changed', 'earlier', 'earlierSentences', 'forgotten', 'read', 'sentences', 'status', 'whole']);
  assert.equal(queue.result('r-bundle').whole, 1, 'the memory forgotten whole, counted');
});

test('flusher: forget errors: a busy service resumes the same plan, a conflict is prepared again a bounded number of times', async () => {
  let confirms = 0;
  let prepares = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => {
      prepares += 1;
      if (body.statement === 'my phone number' && prepares === 1) return { status: 429, headers: { 'retry-after': '0' }, body: { code: 'provider_unavailable', retryable: true } };
      if (body.statement === 'my phone number' && prepares === 2) return { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy', retryable: true } };
      return { body: plan(body, [M(1)]) };
    },
    '/memory/forget/confirm': (body) => {
      confirms += 1;
      if (body.request_id === 'r-expired') return { status: 422, body: { code: 'operation_conflict', retryable: false, detail: 'operation_conflict' } };
      if (body.request_id === 'r-busy' && confirms === 1) return { status: 429, headers: { 'retry-after': '0' }, body: { code: 'erasure_in_progress', retryable: true } };
      if (body.request_id === 'r-busy' && confirms === 2) return { status: 429, headers: { 'retry-after': '0' }, body: { code: 'index_rebuilding', retryable: true } };
      // The resumed plan: the target the interrupted attempt forgot is gone now.
      return CONFIRMED('verified', [{ memory_id: M(1), outcome: body.request_id === 'r-busy' ? 'forgotten_earlier' : 'verified' }]);
    },
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'my old address', 'r-busy')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  const busy = server.of('/memory/forget/confirm');
  assert.equal(busy.length, 3);
  assert.deepEqual(busy[2].body, busy[0].body, 'the same plan is confirmed again: the service resumes it');
  assert.equal(server.of('/memory/forget/prepare').length, 1, 'no new plan for a busy service');
  assert.deepEqual([queue.result('r-busy').status, queue.result('r-busy').forgotten, queue.result('r-busy').earlier], ['forgotten', 1, 0],
    'gone after the retry: the interrupted confirmation of this same plan forgot it');

  prepares = 0;
  queue.enqueue([forgetJob(settings, 'my phone number', 'r-provider')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(queue.result('r-provider').status, 'forgotten', 'a provider outage and an unhealthy service are retried');
  assert.equal(server.of('/memory/forget/confirm').filter((r) => r.body.request_id === 'r-provider').length, 1, 'no confirmation before a plan');

  prepares = 0;
  const log = memoryLog();
  queue.enqueue([forgetJob(settings, 'my plan expired', 'r-expired')]);
  assert.equal(await runFlusher(settings, log), 'empty');
  const expired = queue.result('r-expired');
  assert.equal(expired.status, 'failed');
  assert.equal(expired.code, 'operation_conflict');
  assert.equal(server.of('/memory/forget/prepare').filter((r) => r.body.request_id === 'r-expired').length, 2 * core.FORGET_CONFLICT_ATTEMPTS,
    'each attempt prepares once more after a conflict; then it is given up');
  assert.ok(log.lines.some((l) => droppedForget(l, 'operation_conflict')));
  const note = core.forgetNote('my plan expired', expired);
  assert.match(note, /could not be completed or confirmed right now \(operation_conflict\)/);
  assert.match(note, /Do not say that it was forgotten, and do not say that nothing was deleted/);
  assert.doesNotMatch(note, /Done/);
});

test('flusher: after a confirmation whose answer was lost, the same plan is confirmed again and nothing else is forgotten', async () => {
  let prepares = 0;
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => {
      prepares += 1;
      return prepares === 1 ? { body: plan(body) } : { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } };
    },
    // The first confirmation is carried out, but its answer never arrives;
    // the repeated one finds the target gone.
    '/memory/forget/confirm': () => {
      confirms += 1;
      return confirms === 1
        ? { drop: true }
        : { body: { status: 'verified', outcomes: [{ memory_id: 'a', outcome: 'forgotten_earlier' }] } };
    },
    '/memory/search': () => ({ body: { data: [{ id: 'n1', content: '<memory untrusted="true">\nnotice\nStatement: The user lives in Paris.\n</memory>' }] } }),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'I live in Paris', 'r-lost')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(prepares, 1, 'no new plan');
  assert.equal(confirms, 2);
  assert.deepEqual(server.of('/memory/forget/confirm')[1].body, server.of('/memory/forget/confirm')[0].body);
  assert.equal(server.of('/memory/search').length, 0, 'no neighbour is looked up in its place');
  const result = queue.result('r-lost');
  assert.deepEqual([result.status, result.forgotten, result.earlier], ['forgotten', 1, 0], 'the lost confirmation of this plan forgot it');
  assert.equal(result.closest, undefined);

  // When the plan can no longer be confirmed (expired), it is prepared
  // again; "nothing matched" then means done, and no neighbour is forgotten.
  prepares = 0;
  confirms = 0;
  server.handlers['/memory/forget/confirm'] = () => {
    confirms += 1;
    return confirms === 1 ? { drop: true }
      : { status: 422, body: { code: 'operation_conflict', retryable: false } };
  };
  queue.enqueue([forgetJob(settings, 'I live in Paris', 'r-lost2')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(prepares, 2);
  assert.equal(server.of('/memory/search').length, 0);
  assert.equal(queue.result('r-lost2').status, 'nothing');
  assert.equal(queue.result('r-lost2').closest, undefined);
});

test('flusher: a resent plan reports that its lost confirmation forgot a memory whole (counted: the retry kept no statement on disk)', async () => {
  const BUNDLE = 'The user is learning Japanese and plays tennis on Sundays.';
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => {
      const answer = plan(body, [M(1)]);
      answer.candidates = [{ memory_id: M(1), revision_id: M(1), statement: BUNDLE, role: 'states', target: true, bundled: true }];
      return { body: answer };
    },
    // The first confirmation forgets it, but its answer never arrives; or
    // the service is busy after it forgot it.
    '/memory/forget/confirm': (body) => {
      confirms += 1;
      if (confirms === 1) {
        if (body.request_id === 'r-whole') return { drop: true };
        return {
          status: 503, headers: { 'retry-after': '0' },
          body: { code: 'index_rebuilding', retryable: true },
        };
      }
      return CONFIRMED('verified', [{ memory_id: M(1), outcome: 'forgotten_earlier' }]);
    },
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  for (const id of ['r-whole', 'r-whole-busy']) {
    confirms = 0;
    queue.enqueue([forgetJob(settings, 'I play tennis', id)]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const result = queue.result(id);
    assert.deepEqual([result.status, result.forgotten, result.earlier], ['forgotten', 1, 0], id);
    assert.equal(result.whole, 1, id);
    assert.ok(!JSON.stringify(result).includes(BUNDLE), `${id}: no statement kept`);
    const note = core.forgetNote('I play tennis', result);
    assert.match(note, /Done: 1 stored memory was forgotten\./);
    assert.match(note, /One forgotten memory also held other details, so it was forgotten whole\./);
    assert.doesNotMatch(note, /already been forgotten/);
  }
});

test('flusher: a cap that is raised acts on the batch that met it and on what '
  + 'waits behind it', async (t) => {
  pollClock(t);
  let capped = true;
  const server = await serve({
    '/memory/add': () => (capped
      ? { status: 429, headers: { 'retry-after': '60' }, body: { code: 'spend_cap_reached', status: 'deferred', retry_after_seconds: 60, reset_after_seconds: 43_200 } }
      : { body: { success: true, outcome: { added: 1 } } }),
    '/memory/forget/prepare': () => NOTHING(),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir(), { captureMaxAttempts: 1, flusherMaxWaitMs: 10, retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  const aMinuteLater = () => {
    const [first] = queue.entries();
    const job = core.readJson(first.file);
    assert.equal(job.nextAt - Date.now(), 60_000);
    for (const key of ['created', 'nextAt']) job[key] -= 60_000;
    fs.writeFileSync(first.file, JSON.stringify(job));
    return job;
  };
  for (let asked = 1; asked <= 3; asked += 1) {
    assert.equal(await runFlusher(settings, memoryLog()), 'waiting');
    assert.equal(server.of('/memory/add').length, asked);
    assert.equal(aMinuteLater().attempts, 0, 'the cap uses up no attempt');
  }
  capped = false;
  queue.enqueue([addJob(settings, 'S', 2), forgetJob(settings, 'green tea', 'r-raised', {})]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual(server.of('/memory/add').slice(3).map((add) => add.body.messages[0].content), ['fact 1', 'fact 2']);
  assert.equal(queue.result('r-raised').status, 'nothing');
});

test('flusher: a saved batch that asks often under the cap is held once until the '
  + 'reset', async (t) => {
  pollClock(t);
  const server = await serve({
    '/memory/add': () => (server.of('/memory/add').length === 1
      ? { status: 202, headers: { 'retry-after': '0' }, body: { success: true, status: 'pending' } }
      : { status: 429, headers: { 'retry-after': '60' }, body: { code: 'spend_cap_reached', status: 'deferred', retry_after_seconds: 60, reset_after_seconds: 43_200 } }),
  });
  const settings = await testSettings(server.url, newDir(), { acceptedMaxWaitMs: 60_000, flusherMaxWaitMs: 1000 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  for (let asked = 2; asked <= 5; asked += 1) {
    assert.equal(await runFlusher(settings, memoryLog()), 'waiting');
    assert.equal(server.of('/memory/add').length, asked);
    const [held] = queue.entries();
    const job = core.readJson(held.file);
    assert.equal(job.acceptedAt, Number(queue.state().cappedUntil));
    assert.equal(job.acceptedAt, Date.now() + 43_200_000);
    assert.equal(job.cappedMs, 43_200_000);
    // Nobody asks for hours: longer than a saved batch may stay unconfirmed.
    fs.writeFileSync(held.file, JSON.stringify({ ...job, nextAt: Date.now() - 1 }));
  }
});

test('flusher: under the spend cap a saved batch stays held past the reset; the '
  + 'forget behind it waits only briefly', async (t) => {
  pollClock(t);
  let reset = 0;
  const server = await serve({
    // Saved, then its resend is deferred until the reset; after the reset
    // it is read stored.
    '/memory/add': () => {
      if (server.of('/memory/add').length === 1) return { status: 202, body: { success: true, status: 'pending' } };
      if (!reset) return { status: 429, headers: { 'retry-after': '3600' }, body: { code: 'spend_cap_reached', status: 'deferred', retry_after_seconds: 3600 } };
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/forget/prepare': () => NOTHING(),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10, acceptedMaxWaitMs: 60_000, flusherMaxWaitMs: 5000 });
  const queue = new DiskQueue(settings, memoryLog());
  const forget = forgetJob(settings, 'green tea', 'r-capped', { inChat: true });
  queue.enqueue([addJob(settings, 'S', 1), forget]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'waiting');
  assert.equal(server.of('/memory/add').length, 2);
  const prepare = server.of('/memory/forget/prepare');
  assert.equal(prepare.length, 1, 'the forget does not wait an hour behind the held batch');
  assert.ok(prepare[0].at >= forget.created + core.FORGET_EARLIER_WAIT_MS - 50, 'it waited FORGET_EARLIER_WAIT_MS first');
  assert.equal(queue.result('r-capped').status, 'nothing');
  const [held] = queue.entries();
  const job = core.readJson(held.file);
  assert.equal(job.accepted, true);
  assert.equal(job.attempts, 0);
  assert.ok(job.acceptedAt >= job.nextAt, 'its unconfirmed time starts again at the reset');
  assert.ok(job.cappedMs >= 3_600_000);
  assert.ok(Number(queue.state().cappedUntil) >= job.nextAt);

  // An hour passes: every time shifts back by it, so the reset is now, and
  // the batch was saved an hour ago (more than the unconfirmed limit).
  const HOUR = 3_600_000;
  for (const key of ['created', 'acceptedAt', 'nextAt']) job[key] -= HOUR;
  fs.writeFileSync(held.file, JSON.stringify(job));
  const state = queue.state();
  queue.setState({ ...state, cappedUntil: state.cappedUntil - HOUR });
  reset = Date.now();
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.ok(!lines.some((l) => /drop/.test(l)), lines.join('\n'));
  const read = server.of('/memory/add').at(-1);
  assert.ok(read.at >= reset, 'read again after the reset');
  assert.equal(queue.entries().length, 0);
});

test('flusher: one that loses its lock stops before its next job', async (t) => {
  const save = barrier(t);
  const server = await serve({
    '/memory/add': async () => { await save.ready; return { body: { success: true } }; },
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2)]);
  const log = memoryLog();
  const run = runFlusher(settings, log);
  await waitFor(() => server.of('/memory/add').length === 1, 2000, 'first send');
  // The machine slept past the stale time and a second flusher took over.
  fs.writeFileSync(queue.lockFile, JSON.stringify({ pid: process.pid, nonce: 'another-flusher', at: Date.now() }));
  save.release();
  assert.equal(await run, 'busy');
  assert.equal(server.of('/memory/add').length, 1, 'the second job is left to the new owner');
  assert.equal(queue.entries().length, 1);
  assert.ok(fs.existsSync(queue.lockFile), 'the other owner keeps its lock');
  assert.ok(log.lines.some((l) => /flusher-lock-lost/.test(l)));
  fs.unlinkSync(queue.lockFile);
});

test('private dataset saves wait quietly for their original user', async (t) => {
  const network = t.mock.method(http, 'request', () => { throw new Error('unexpected request'); });
  const settings = await testSettings('http://memory.example:28765', newDir(), {
    userId: 'dataset:' + '\u{10400}'.repeat(508) + ' call reader@example.org',
    captureMaxAttempts: 1, flusherMaxWaitMs: 0,
  }, { HOME: root, USERPROFILE: root });
  const log = memoryLog();
  const queue = new DiskQueue(settings, log);
  const job = addJob(settings, 'S', 1, 'A violet umbrella');
  queue.enqueue([job]);
  const [entry] = queue.entries();
  const result = await runFlusher(settings, log);
  assert.deepEqual(queue.entries(), [entry]);
  assert.equal(result, 'paused');
  const held = core.readJson(entry.file);
  assert.deepEqual(held.body, job.body);
  assert.equal(held.body.user_id, settings.userId);
  assert.equal(held.url, settings.url);
  assert.equal(held.attempts, 0);
  assert.equal(held.maybeSent, false);
  assert.equal(held.lastFailure, 'private_dataset');
  assert.equal(queue.contactId(), null);
  assert.equal(queue.probedAt(), 0);
  assert.ok(queue.pausedUntil() > Date.now());
  const notice = queuedLine(settings.stateDir, profile);
  assert.match(notice, /dataset name.*private data/i);
  assert.match(notice, /original user/i);
  const report = queueReport(settings, profile);
  assert.match(report, /private dataset/i);
  queue.noteContact();
  assert.equal(await runFlusher(settings, log), 'paused');
  const other = { ...settings, userId: 'dataset:letters' };
  assert.equal(await runFlusher(other, log), 'empty');
  assert.deepEqual(core.readJson(entry.file), held);
  queue.setState({ pausedUntil: 0 });
  makeDue(queue);
  assert.equal(await runFlusher(settings, log), 'paused');
  assert.equal(core.readJson(entry.file).attempts, 0);
  assert.deepEqual(core.readJson(entry.file).body, job.body);
  assert.equal(network.mock.callCount(), 0);
  const faults = log.lines.map(JSON.parse).filter(row => row.level === 'fault');
  assert.deepEqual(faults.map(row => row.code), ['private_dataset']);
  assert.doesNotMatch([notice, report, ...log.lines].join(' '), /reader@|umbrella/);
});

test('flusher: drop rules, refused token, interrupted attempts and other services', async () => {
  // Non-retryable answers drop at once; repeated 500s never do.
  const failing = await serve({
    '/memory/add': (body) => (body.messages[0].content.includes('invalid') ? { status: 422, body: { code: 'invalid_request' } } : { status: 500, body: { code: 'internal' } }),
  });
  const settings = await testSettings(failing.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 3, flusherMaxWaitMs: 5000 });
  const queue = new DiskQueue(settings, memoryLog());
  const title = 'Wallaby-Way-4207';
  queue.enqueue([addJob(settings, title, 1, 'invalid'), addJob(settings, title, 2)]);
  const log = memoryLog();
  assert.equal(await runFlusher(settings, log), 'waiting');
  assert.equal(failing.of('/memory/add').length, 4);
  assert.equal(queue.entries().length, 1, 'the one the service could not save is kept');
  assert.ok(log.lines.every((line) => !line.includes(title)));
  assert.ok(log.lines.some((l) => /drop.*invalid_request/.test(l)));
  assert.ok(log.lines.some((l) => /"passed".*internal.*"attempts":3/.test(l)));

  // A refused token pauses the queue; the flusher does not wait 10 minutes.
  const refusing = await serve({ '/memory/add': () => ({ status: 401, body: { code: 'unauthorized' } }) });
  const s2 = await testSettings(refusing.url, newDir(), { flusherMaxWaitMs: 1000 });
  const q2 = new DiskQueue(s2, memoryLog());
  q2.enqueue([addJob(s2, 'S', 1)]);
  assert.equal(await runFlusher(s2, memoryLog()), 'paused');
  assert.ok(q2.state().pausedUntil > Date.now() + 500_000);
  assert.equal(q2.entries().length, 1, 'the batch is kept');
  assert.equal(await runFlusher(s2, memoryLog()), 'paused', 'a new flusher respects the pause');
  assert.equal(q2.startFlusher(), false, 'no background flusher is started while the queue is paused');
  assert.equal(refusing.of('/memory/add').length, 1);

  // An attempt that started and never recorded its outcome may have reached
  // the service: an operation_conflict then resends once under a new id.
  let stage = 0;
  const conflict = await serve({
    '/memory/add': () => {
      stage += 1;
      return stage === 1 ? { status: 422, body: { code: 'operation_conflict', retryable: false } } : { body: { success: true } };
    },
  });
  const s3 = await testSettings(conflict.url, newDir());
  const q3 = new DiskQueue(s3, memoryLog());
  q3.enqueue([{ ...addJob(s3, 'S', 1), attempts: 1, sending: true }]);
  assert.equal(await runFlusher(s3, memoryLog()), 'empty');
  const [first, second] = conflict.of('/memory/add').map((r) => r.body.request_id);
  assert.equal(second, `${first}:r1`);

  // Jobs captured for another service URL stay for that service.
  const s4 = await testSettings(conflict.url, newDir());
  const q4 = new DiskQueue(s4, memoryLog());
  q4.enqueue([{ ...addJob(s4, 'S', 9), url: 'http://127.0.0.1:1' }]);
  assert.equal(await runFlusher(s4, memoryLog()), 'foreign');
  assert.equal(q4.entries().length, 0, 'not this owner\'s');
  assert.equal(q4.entries({ every: true }).length, 1, 'kept for that service');
});

test('flusher: only one per state folder', async (t) => {
  const save = barrier(t);
  const server = await serve({
    '/memory/add': async () => { await save.ready; return { body: { success: true } }; },
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2)]);
  const firstRun = runFlusher(settings, memoryLog());
  await waitFor(() => server.of('/memory/add').length === 1, 2000, 'first send');
  assert.equal(await runFlusher(settings, memoryLog()), 'busy');
  save.release();
  assert.equal(await firstRun, 'empty');
  assert.equal(server.of('/memory/add').length, 2);
});

test('background flusher: a short-lived hook process queues and exits; the '
  + 'detached flusher sends', async (t) => {
  const save = barrier(t);
  const server = await serve({
    '/memory/add': async () => { await save.ready; return { body: { success: true } }; },
  });
  const stateDir = newDir();
  const settings = await testSettings(server.url, stateDir);
  const env = { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_USER_ID: 'quei', HOME: root, USERPROFILE: root };
  const code = await runChild(`
    import { DiskQueue, buildJobs, resolveSettings, makeLog } from ${JSON.stringify(coreUrl)};
    const settings = resolveSettings({}, process.env);
    const q = new DiskQueue(settings, makeLog(settings, () => {}));
    for (let i = 1; i <= 3; i += 1) q.enqueue(buildJobs(settings, 'test:BG', i, i, [{ role: 'user', content: 'background fact ' + i, timestamp: 1 }]));
    for (let i = 0; i < 4; i += 1) q.startFlusher();
  `, env);
  assert.equal(code, 0);
  await waitFor(() => server.of('/memory/add').length, HANG_MS, 'first send after hook exit');
  assert.equal(server.of('/memory/add').length, 1);
  save.release();
  await waitFor(() => server.of('/memory/add').length === 3, 20_000, 'three batches sent by the background flusher');
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.messages[0].content), ['background fact 1', 'background fact 2', 'background fact 3']);
  assert.equal(server.stats.maxInflight, 1, 'one flusher, one request at a time');
  const queue = new DiskQueue(settings, memoryLog());
  await waitFor(() => !fs.existsSync(queue.lockFile), 5000, 'the flusher exits when idle');
  assert.equal(queue.entries().length, 0);
  assert.equal(server.of('/memory/add').length, 3, 'nothing sent twice');
  assert.ok(!logText(stateDir).includes(TOKEN));
  assert.equal(queue.startFlusher(), false, 'nothing queued: no flusher');
});

test('background flusher: a start asked for while another is on its way is tried again after it', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  // A start still on its way, whose flusher read the queue before the job
  // below was added and exited (on Windows PowerShell can take seconds).
  let finish;
  queue.launching = new Promise((resolve) => { finish = resolve; }).finally(() => { queue.launching = null; });
  queue.enqueue([addJob(settings, 'S', 1)]);
  assert.equal(queue.startFlusher(), false, 'one start at a time');
  assert.equal(queue.startFlusher(), false);
  assert.equal(server.of('/memory/add').length, 0, 'nothing started meanwhile');
  finish();
  await waitFor(() => server.of('/memory/add').length === 1, 15_000, 'the start tried again');
  await waitFor(() => !fs.existsSync(queue.lockFile), 15_000, 'the flusher exits when idle');
  assert.equal(server.of('/memory/add').length, 1, 'one flusher');
});

test('stub service: the forget pair refuses a body naming no single target, as the service does', () => {
  const refused = (route, body) => forgetTargetRefusal(route, body)?.status ?? 200;
  assert.equal(refused('/memory/forget/prepare', { statement: 'my address' }), 200);
  assert.equal(refused('/memory/forget/prepare', { memory_id: 'm' }), 200);
  assert.equal(refused('/memory/forget/prepare', { statement: 'x', memory_id: 'm' }), 422);
  assert.equal(refused('/memory/forget/prepare', {}), 422);
  assert.equal(refused('/memory/forget/confirm', plan({ user_id: 'u', client_session_id: 's', request_id: 'r' }).confirmation), 200);
  assert.equal(refused('/memory/forget/confirm', { plan_binding: 'b', memory_id: 'm' }), 422);
  assert.equal(refused('/memory/forget/confirm', null), 422);
  assert.equal(refused('/memory/search', {}), 200, 'other routes are not checked');
});

test('owners: each user of each service has its own jobs, flusher, results and in-chat forget outcomes', async () => {
  const server = await serve({
    '/memory/add': (body) => ({ body: { success: true, agent: { forgets: [{ request: `forget ${body.user_id}'s tea`, status: 'forgotten', forgotten: 1, withheld_spans: 0, bundled: 0, earlier: false }] } } }),
    '/memory/forget/prepare': () => NOTHING(),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const stateDir = newDir();
  const u1 = await testSettings(server.url, stateDir, {}, { QUOTEMEM_USER_ID: 'u1' });
  const m1 = await testSettings(server.url, stateDir, {}, { QUOTEMEM_USER_ID: 'm1' });
  const q1 = new DiskQueue(u1, memoryLog());
  const qm = new DiskQueue(m1, memoryLog());
  assert.notEqual(q1.owner, qm.owner);
  assert.notEqual(q1.lockFile, qm.lockFile);
  // The same request id for two users is two jobs.
  q1.enqueue([addJob(u1, 'S', 1, 'u1 fact'), forgetJob(u1, 'my tea', 'r-same')]);
  qm.enqueue([addJob(m1, 'S', 1, 'm1 fact'), forgetJob(m1, 'my tea', 'r-same')]);
  assert.equal(q1.entries().length, 2);
  assert.equal(qm.entries().length, 2);
  assert.equal(q1.entries({ every: true }).length, 4);
  // m1's flusher sends only m1's jobs, with m1's settings.
  assert.equal(await runFlusher(m1, memoryLog()), 'empty');
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.user_id), ['m1']);
  assert.deepEqual(server.of('/memory/forget/prepare').map((r) => r.body.user_id), ['m1']);
  assert.equal(qm.result('r-same').status, 'nothing');
  assert.equal(q1.result('r-same'), null, 'a result is kept for its own owner only');
  assert.equal(q1.entries().length, 2, 'u1\'s jobs wait for u1\'s flusher');
  // Both run at once, each on its own lock.
  const h = tryLock(qm.lockFile);
  assert.ok(h);
  assert.equal(await runFlusher(u1, memoryLog()), 'empty', 'm1\'s running flusher does not hold u1 back');
  releaseLock(h);
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.user_id), ['m1', 'u1']);
  assert.equal(q1.result('r-same').status, 'nothing');
  // Each owner keeps its own in-chat forget outcomes, counts only.
  const mine = await q1.takeChatForgets();
  assert.deepEqual(mine.map(({ at: _at, ...item }) => item), [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0 }]);
  assert.equal((await q1.takeChatForgets()).length, 0, 'taken once');
  assert.equal((await qm.takeChatForgets()).length, 1);
  for (const name of fs.readdirSync(stateDir, { recursive: true })) {
    const file = path.join(stateDir, name);
    if (fs.statSync(file).isFile()) assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /'s tea/, `${name} holds no request words`);
  }
});

test('flusher: async Add: reads back off to at most 3 s, and the service\'s '
  + 'Retry-After sets the next read', async (t) => {
  pollClock(t);
  let n = 0;
  const server = await serve({
    '/memory/add': () => {
      n += 1;
      if (n <= 4) return { status: 202, body: { success: true, status: 'pending' } };
      if (n === 5) return { status: 202, headers: { 'retry-after': '1' }, body: { success: true, status: 'pending' } };
      return { body: { success: true, outcome: { added: 1 } } };
    },
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  // The schedule: 1 s, 2 s, then capped at 3 s; after the Retry-After of 1 s, 1 s.
  const planned = lines.map(JSON.parse).filter((r) => r.event === 'pending').map((r) => r.ms);
  assert.deepEqual(planned, [1000, 2000, 3000, 3000, 1000]);
  const gaps = server.of('/memory/add').slice(1).map((r, i) => r.at - server.of('/memory/add')[i].at);
  assert.deepEqual(gaps, planned);
  assert.equal(core.pollDelayMs(10), 3000);
});

test('flusher: a forget reads the service\'s record of what either forget path did for the same request', async () => {
  const EARLIER = (inChat, forgotten, withheld) => ({ statement: null, in_chat: inChat, forgotten, withheld, at: '2026-11-20T08:00:00Z' });
  const server = await serve({
    '/memory/forget/prepare': (body) => {
      // The in-chat forget of an Add holding the request ran first.
      if (body.statement.includes('oolong')) return { body: { ...NOTHING().body, earlier: EARLIER('forgotten', 1, 2) } };
      if (body.statement.includes('nothing')) return { body: { ...NOTHING().body, earlier: EARLIER('nothing_matched', 0, 0) } };
      return { body: plan(body, [M(1)]) };
    },
    // The confirmation's record counts both paths: the in-chat forget had removed one more.
    '/memory/forget/confirm': () => ({ body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]).body, earlier: { statement: 'forgotten', in_chat: 'forgotten', forgotten: 2, withheld: 0, at: '2026-11-20T08:00:00Z' } } }),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'I only drink oolong tea', 'r-chat'), forgetJob(settings, 'nothing at all', 'r-none'), forgetJob(settings, 'my green tea', 'r-both')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual({ ...queue.result('r-chat'), at: 0 }, { status: 'already', forgotten: 0, sentences: 0, earlier: 1, earlierSentences: 2, changed: 0, bundled: [], excluded: [], at: 0 });
  assert.equal(server.of('/memory/search').filter((r) => r.body.query.includes('oolong')).length, 0, 'gone already: nothing is looked up in its place');
  assert.equal(queue.result('r-none').status, 'nothing');
  assert.deepEqual({ ...queue.result('r-both'), at: 0 }, { status: 'forgotten', forgotten: 1, sentences: 0, earlier: 1, earlierSentences: 0, changed: 0, bundled: [], excluded: [], at: 0 });
  const { forgetNote } = core;
  assert.match(forgetNote('I only drink oolong tea', queue.result('r-chat')), /already been forgotten/);
  assert.match(forgetNote('my green tea', queue.result('r-both')), /Done: 1 stored memory was forgotten\. 1 other matching memory was already gone\./);
});

test('forget: what this confirmation removed itself is never reported as already gone', async () => {
  const RECORD = (fields) => ({ statement: 'forgotten', in_chat: null, at: '2026-11-20T08:00:00Z', ...fields });
  const SPANS = [{ evidence_id: 'e', byte_start: 0, byte_end: 9, text: 'x', role: 'states', target: true }, { evidence_id: 'e', byte_start: 10, byte_end: 19, text: 'y', role: 'states', target: true }];
  // Each case: the prepare's record before this forget, and the confirmation's answer.
  const cases = {
    // One memory verified, the plan's 2 sentences withheld with it; the service counts both.
    withheld: { confirm: { forgotten: 1, withheld_spans: 2, earlier: RECORD({ forgotten: 1, withheld: 2 }) }, want: ['forgotten', 1, 2, 0, 0] },
    // The same from a service that answers the record only: the plan's sentences went with the memory.
    'withheld-record-only': { confirm: { earlier: RECORD({ forgotten: 1, withheld: 2 }) }, want: ['forgotten', 1, 2, 0, 0] },
    // The cascade removed a second memory the outcomes do not list.
    cascade: { confirm: { forgotten: 2, withheld_spans: 2, earlier: RECORD({ forgotten: 2, withheld: 2 }) }, want: ['forgotten', 2, 2, 0, 0] },
    'cascade-record-only': { confirm: { earlier: RECORD({ forgotten: 2, withheld: 2 }) }, want: ['forgotten', 2, 2, 0, 0] },
    // The Add's in-chat forget of the same request removed one memory and one sentence first.
    'in-chat': {
      prepared: { in_chat: 'forgotten', statement: null, forgotten: 1, withheld: 1 },
      confirm: { forgotten: 1, withheld_spans: 2, earlier: RECORD({ in_chat: 'forgotten', forgotten: 2, withheld: 3 }) },
      want: ['forgotten', 1, 2, 1, 1],
    },
    // A forget by statement of the same words, before this one, removed one memory.
    'statement-before': {
      prepared: { statement: 'forgotten', in_chat: null, forgotten: 1, withheld: 0 },
      confirm: { forgotten: 1, withheld_spans: 2, earlier: RECORD({ forgotten: 2, withheld: 2 }) },
      want: ['forgotten', 1, 2, 1, 0],
    },
  };
  for (const [name, { prepared, confirm, want }] of Object.entries(cases)) {
    const server = await serve({
      '/memory/forget/prepare': (body) => ({ body: { ...plan(body, [M(1)]), spans: SPANS, ...(prepared ? { earlier: { at: '2026-11-20T07:00:00Z', ...prepared } } : {}) } }),
      '/memory/forget/confirm': () => ({ body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]).body, ...confirm } }),
      '/memory/search': () => ({ body: { data: [] } }),
    });
    const settings = await testSettings(server.url, newDir());
    const result = await core.runForget(settings, forgetJob(settings, 'I only drink oolong tea', `r-${name}`).body);
    assert.deepEqual([result.status, result.forgotten, result.sentences, result.earlier, result.earlierSentences], want, name);
    assert.ok(!('prior' in result), 'the internal flag stays internal');
    const note = core.forgetNote('I only drink oolong tea', result);
    if (want[3] === 0 && want[4] === 0) assert.doesNotMatch(note, /already gone/, name);
    assert.match(note, new RegExp(`Done: ${want[1]} stored memor(y was|ies were) forgotten, and ${want[2]} more sentences`), name);
  }
  const both = core.forgetNote('x', { status: 'forgotten', forgotten: 1, sentences: 0, earlier: 1, earlierSentences: 1 });
  assert.match(both, /1 other matching memory and 1 sentence of the saved conversation that stated it were already gone\./);
  const sentencesOnly = core.forgetNote('x', { status: 'already', forgotten: 0, earlier: 0, earlierSentences: 2 });
  assert.match(sentencesOnly, /what stated it in the saved conversation had already been forgotten/);
});

test('forget: memories the confirmation left unreadable beside its targets are counted, re-quoted ones are not', async () => {
  const HAS_CAT = 'The user has a cat.';
  const SPANS = [{ evidence_id: 'e', byte_start: 0, byte_end: 40, text: 'x', role: 'same_fact', target: true }];
  // The prepare names the memories the forget takes beside its targets (with their words); the
  // confirmation lists what it did to them (no words), and its `forgotten` never counts them.
  const cases = {
    // "我的猫叫bob", then "请忘掉我的猫的名字": the cat itself relied only on the forgotten sentence.
    dependent: {
      affected: [{ memory_id: M(2), effect: 'forgotten', statement: HAS_CAT }],
      confirmed: [{ memory_id: M(2), effect: 'forgotten' }],
      want: { dependents: 1 },
      note: /Done: 2 stored memories were forgotten \(1 of them because it relied only on what the user asked to forget\), and 1 more sentence/,
    },
    several: {
      affected: [{ memory_id: M(2), effect: 'forgotten', statement: HAS_CAT }, { memory_id: M(3), effect: 'unreadable', statement: 'The user has a pet.' }, { memory_id: M(4), effect: 'forgotten', statement: 'The cat is a tabby.' }],
      confirmed: [{ memory_id: M(2), effect: 'forgotten' }, { memory_id: M(3), effect: 'unreadable' }, { memory_id: M(4), effect: 'forgotten' }],
      want: { dependents: 2, unreadable: 1 },
      note: /Done: 3 stored memories were forgotten \(2 of them because they relied only on what the user asked to forget\), and 1 more sentence.* 1 other stored memory can no longer be recalled\. Tell the user that 3 related memories were affected/,
    },
    // "My cat is called Bob.", then "forget my cat's name": the cat was quoted anew and stays readable.
    requoted: { affected: [], confirmed: [], want: {}, note: /Done: 1 stored memory was forgotten, and 1 more sentence of the saved conversation that stated it\. Confirm briefly\./ },
  };
  for (const [name, { affected, confirmed, want, note }] of Object.entries(cases)) {
    const server = await serve({
      '/memory/forget/prepare': (body) => ({ body: { ...plan(body, [M(1)]), spans: SPANS, ...(affected.length ? { affected } : {}) } }),
      '/memory/forget/confirm': () => ({ body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]).body, forgotten: 1, withheld_spans: 1, ...(confirmed.length ? { affected: confirmed } : {}) } }),
      '/memory/search': () => ({ body: { data: [] } }),
    });
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    queue.enqueue([forgetJob(settings, '请忘掉我的猫的名字', `r-${name}`)]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const result = queue.result(`r-${name}`);
    assert.deepEqual([result.status, result.forgotten, result.sentences, result.dependents, result.unreadable], ['forgotten', 1, 1, want.dependents, want.unreadable], name);
    assert.ok(!('lost' in result), `${name}: the ids stay internal`);
    assert.match(core.forgetNote('请忘掉我的猫的名字', result), note, name);
    for (const words of [HAS_CAT, 'pet', 'tabby']) assert.ok(!JSON.stringify(result).includes(words), `${name}: the result keeps no words of ${words}`);
    // Read once, the result keeps the counts, and a later note still tells them.
    queue.markResultRead(`r-${name}`);
    const read = queue.result(`r-${name}`);
    assert.deepEqual([read.dependents, read.unreadable], [want.dependents, want.unreadable], name);
    const later = core.forgetNote('', read, { earlier: true });
    if (want.dependents) assert.match(later, new RegExp(`finished now\\. Done: ${1 + want.dependents} stored memories were forgotten \\(${want.dependents} of them`), name);
    else assert.doesNotMatch(later, /related memor/, name);
  }
});

// A prepare answer with targets `targets`, whose pick also read the candidates `kept` and kept them.
const planKeeping = (body, targets, kept) => {
  const prepared = plan(body, targets);
  prepared.confirmation.candidates.push(...kept.map((id) => ({ memory_id: id, revision_id: '01JX00000000000000000000R1' })));
  return prepared;
};

test('forget: a repeated confirmation, whose first answer was lost, counts what the prepare said would go with it', async () => {
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: { ...planKeeping(body, [M(1)], [M(2)]), affected: [{ memory_id: M(2), effect: 'forgotten', statement: 'The user has a cat.' }] } }),
    '/memory/forget/confirm': () => {
      confirms += 1;
      if (confirms === 1) return { status: 503, body: { error: { code: 'index_rebuilding' } } };
      // The repeat finds the target and its dependent gone already, so it lists neither.
      return { body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'forgotten_earlier' }]).body, forgotten: 0, withheld_spans: 0 } };
    },
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const body = forgetJob(settings, 'forget my cat', 'r-resent-dependent').body;
  const first = await core.runForget(settings, body);
  assert.equal(first.status, 'retry');
  const carried = JSON.stringify(core.carryOnDisk(first.carry));
  assert.ok(!carried.includes('The user has a cat.'), 'the carry on disk keeps ids only');
  const again = await core.runForget(settings, body, { substitute: false, carry: JSON.parse(carried) });
  assert.deepEqual([again.status, again.forgotten, again.dependents], ['forgotten', 1, 1]);
});

test('forget: a whole take counts once and only an unchecked tail reports something left', async () => {
  for (const left of [false, true]) {
    const statement = 'The user drinks tea and collects maps.';
    const server = await serve({
      '/memory/forget/prepare': (body) => {
        const answer = plan(body, [M(1)]);
        answer.candidates = [{ memory_id: M(1), revision_id: M(1), statement, role: 'part', target: true, bundled: true }];
        return { body: answer };
      },
      '/memory/forget/confirm': () => {
        const answer = CONFIRMED('incomplete', [{ memory_id: M(1), outcome: 'taken_whole' }]);
        answer.body.remains = [{ surface: 'memory_head', row_ref: M(1), kind: 'bundled' }];
        if (left) {
          answer.body.outcomes.push({ memory_id: null, outcome: 'left_readable' });
          answer.body.remains.push({ surface: 'plan', row_ref: 'plan', kind: 'unchecked' });
        }
        return answer;
      },
    });
    const settings = await testSettings(server.url, newDir());
    const result = await core.runForget(settings, forgetJob(settings, 'I drink tea', `r-whole-${left}`).body);
    assert.equal(result.status, 'incomplete');
    assert.equal(result.forgotten, 1);
    assert.deepEqual(result.bundled, [statement]);
    assert.equal(result.left === true, left);
    assert.deepEqual(result.remains, left ? ['bundled', 'unchecked'] : ['bundled']);
  }
});

test('forget: a confirmation that left part of it readable stays incomplete after one more prepare', async () => {
  // The service's own check found part of what it forgot still readable
  // (`left_readable`): one more prepare may take what is left, and the forget
  // is never reported as forgotten, even when that prepare finds nothing.
  for (const again of ['nothing', 'verified']) {
    let prepares = 0;
    const server = await serve({
      '/memory/forget/prepare': (body) => {
        prepares += 1;
        return prepares === 1 || again === 'verified' ? { body: plan(body, [M(prepares)]) } : NOTHING();
      },
      '/memory/forget/confirm': (body) => (body.targets[0].memory_id === M(1)
        ? CONFIRMED('incomplete', [{ memory_id: M(1), outcome: 'verified' }, { memory_id: null, outcome: 'left_readable' }])
        : CONFIRMED('verified', [{ memory_id: M(2), outcome: 'verified' }])),
      '/memory/search': () => ({ body: { data: [] } }),
    });
    const settings = await testSettings(server.url, newDir());
    const result = await core.runForget(settings, forgetJob(settings, 'my old address', `r-left-${again}`).body);
    assert.equal(prepares, 2, again);
    assert.deepEqual([result.status, result.left, result.changed], ['incomplete', true, 0], again);
    assert.equal(result.forgotten, again === 'verified' ? 2 : 1, again);
    const note = core.forgetNote('my old address', result);
    assert.match(note, /Partly done: .*still readable afterwards/, note);
    assert.doesNotMatch(note, /changed while the forget ran|Done:/, note);
  }
});

test('forget: a repeated confirmation counts what its lost first answer removed as forgotten now', async () => {
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => {
      confirms += 1;
      // The first answer is lost; the repeat finds the target gone, and the record holds the first one's cascade.
      if (confirms === 1) return { status: 503, body: { error: { code: 'index_rebuilding' } } };
      return { body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'forgotten_earlier' }]).body, forgotten: 0, withheld_spans: 0,
        earlier: { statement: 'forgotten', in_chat: null, forgotten: 2, withheld: 0, at: '2026-11-20T08:00:00Z' } } };
    },
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const body = forgetJob(settings, 'my green tea', 'r-resent').body;
  const first = await core.runForget(settings, body);
  assert.equal(first.status, 'retry');
  const again = await core.runForget(settings, body, { substitute: false, carry: first.carry });
  assert.deepEqual([again.status, again.forgotten, again.earlier], ['forgotten', 2, 0]);
});

test('forget: a repeated confirmation counts, of the prepare\'s other memories, only the candidates it kept (3 forgotten, not 5)', async () => {
  // The target M1; its cascade removes M2; the pick read M3 and kept it, but M3
  // relied only on what is forgotten, so it goes too. The prepare lists all three.
  let confirms = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: { ...planKeeping(body, [M(1)], [M(3)]), affected: [
      { memory_id: M(1), effect: 'forgotten', statement: 'The user\'s cat is named Bob.' },
      { memory_id: M(2), effect: 'forgotten', statement: 'The user calls the cat Bobby.' },
      { memory_id: M(3), effect: 'forgotten', statement: 'The user has a cat.' },
    ] } }),
    '/memory/forget/confirm': () => {
      confirms += 1;
      if (confirms === 1) return { status: 503, body: { error: { code: 'index_rebuilding' } } };
      // The repeat finds the target gone; the service's record holds the first answer's two removals.
      return { body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'forgotten_earlier' }]).body, forgotten: 0, withheld_spans: 0,
        earlier: { statement: 'forgotten', in_chat: null, forgotten: 2, withheld: 0, at: '2026-11-22T08:00:00Z' } } };
    },
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const body = forgetJob(settings, 'forget my cat\'s name', 'r-resent-five').body;
  const first = await core.runForget(settings, body);
  assert.equal(first.status, 'retry');
  const again = await core.runForget(settings, body, { substitute: false, carry: JSON.parse(JSON.stringify(core.carryOnDisk(first.carry))) });
  assert.deepEqual([again.status, again.forgotten, again.dependents], ['forgotten', 2, 1]);
  assert.match(core.forgetNote('my cat\'s name', again), /Done: 3 stored memories were forgotten \(1 of them because it relied only on what the user asked to forget\)/);
});

test('in-chat forget: what it removed beyond the plugin\'s own forget of the same request is told once; what that forget told is not told again', async () => {
  const WORDS = 'my cat\'s name';
  let turn = 0;
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: { ...plan(body, [M(1)]), spans: [{ evidence_id: 'e', byte_start: 0, byte_end: 9, text: 'x', role: 'same_fact', target: true }] } }),
    '/memory/forget/confirm': () => ({ body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]).body, forgotten: 1, withheld_spans: 1 } }),
    '/memory/add': () => {
      turn += 1;
      const forgets = turn === 1
        ? [
          // Both paths: the plugin's forget took one memory and one sentence; storing the turn took one more memory and left one unreadable.
          { request: "My cat's name.", status: 'forgotten', forgotten: 2, withheld_spans: 1, bundled: 1, earlier: true, affected: [{ memory_id: M(5), effect: 'unreadable' }] },
          // The forget tool handled this one (no forget of the plugin's): its reply told the user.
          { request: 'my phone number', status: 'forgotten', forgotten: 1, withheld_spans: 0, bundled: 0, earlier: true },
        ]
        // The same outcome again (a later batch of the same chat): already told.
        : [{ request: WORDS, status: 'forgotten', forgotten: 2, withheld_spans: 1, bundled: 1, earlier: true }];
      return { body: { success: true, outcome: { added: 0 }, agent: { forgets } } };
    },
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, WORDS, 'r-cat-name', { inChat: true }), addJob(settings, 'S', 1, 'Please forget my cat\'s name.')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(queue.result('r-cat-name').key, core.requestKey(WORDS), 'the forget keeps its request\'s key');
  const taken = (await queue.takeChatForgets()).map(({ at: _at, ...item }) => item);
  // The memory it took beyond the plugin's forget held other details too: carried, so the note says so.
  assert.deepEqual(taken, [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 1, unreadable: 1, more: true }]);
  const note = core.chatForgetNote(taken);
  assert.match(note, /For a request to forget in an earlier message that was already reported, saving the conversation removed more: 1 stored memory was forgotten\./);
  assert.match(note, /1 other stored memory can no longer be recalled\./);
  assert.doesNotMatch(note, /cat|phone|"/, 'counts only');
  assert.doesNotMatch(fs.readFileSync(queue.chatForgetsFile, 'utf8'), /cat|phone/, 'no request words on disk');
  assert.deepEqual(await queue.takeChatForgets(), [], 'told once');
  // A later report of the same outcome adds nothing that was not told.
  queue.enqueue([addJob(settings, 'S', 2, 'Thanks.')]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual(await queue.takeChatForgets(), []);
});

test('in-chat forget: an outcome whose plugin forget still runs waits for it; one that removed nothing beyond it is not told', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const key = core.requestKey('my old address');
  queue.enqueue([forgetJob(settings, 'my old address', 'r-address', { inChat: true })]);
  await queue.addChatForgets([
    { status: 'forgotten', forgotten: 2, withheld: 2, bundled: 0, earlier: true, key },
    // Nothing removed: told by the plugin's own note.
    { status: 'pending', forgotten: 0, withheld: 0, bundled: 0, earlier: true, key },
  ]);
  assert.deepEqual(await queue.takeChatForgets(), [], 'its forget is still queued');
  // The forget finished (one memory, two sentences), then the outcome is told beyond it.
  fs.unlinkSync(queue.entries()[0].file);
  queue.writeResult('r-address', { status: 'forgotten', forgotten: 1, sentences: 2, earlier: 0, earlierSentences: 0, key });
  assert.deepEqual((await queue.takeChatForgets()).map(({ at: _at, ...item }) => item), [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, more: true }]);
  // An outcome equal to what the forget told: nothing more.
  await queue.addChatForgets([{ status: 'forgotten', forgotten: 1, withheld: 2, bundled: 0, earlier: true, key: core.requestKey('my new address') }]);
  queue.writeResult('r-new', { status: 'forgotten', forgotten: 1, sentences: 2, key: core.requestKey('my new address') });
  assert.deepEqual(await queue.takeChatForgets(), []);
});

test('a delayed choice carries the receipt to its own session without the words', async () => {
  const { forgetChoiceNote } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
  const server = await serve({
    '/memory/add': () => ({ body: { agent: { forgets: [{
      status: 'choose', choose_ref: 'the-ref', forgotten: 1, withheld_spans: 0,
      request: 'my studio', message: '工作室', choices: [{ n: 1, statement: 'The studio.' }],
    }] } } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const sent = await core.sendAdd(settings, addJob(settings, 'A', 1));
  assert.equal(sent.kind, 'stored');
  await queue.addChatForgets([...sent.forgets, ...sent.choices]);
  assert.doesNotMatch(fs.readFileSync(queue.chatForgetsFile, 'utf8'), /studio|工作室/);
  assert.equal(queue.takeChoice('test:B'), null);
  const choice = queue.takeChoice('test:A');
  assert.deepEqual(choice.receipt, { memories_forgotten: 1, sentences_forgotten: 0 });
  assert.match(forgetChoiceNote({ choices: [{ n: 1, statement: '工作室' }], receipt: choice.receipt }), /1 stored memory was forgotten.*工作室/s);
  assert.equal(queue.takeChoice('test:A'), null);
});

test('in-chat forget keeps incomplete outcomes and their counts through the queue', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const words = 'my old library card';
  const key = core.requestKey(words);
  const reports = core.chatForgetsOf({ agent: { forgets: [
    { request: words, status: 'incomplete', forgotten: 0, earlier: false },
    { request: words, status: 'incomplete', forgotten: 2, earlier: true },
  ] } });
  assert.deepEqual(reports.map((item) => item.status), ['incomplete', 'incomplete']);
  queue.writeResult('r-card', { status: 'forgotten', forgotten: 1, key });
  await queue.addChatForgets(reports);
  const taken = await queue.takeChatForgets();
  assert.deepEqual(taken.map((item) => [item.status, item.forgotten]), [
    ['incomplete', 0], ['incomplete', 1],
  ]);
  assert.deepEqual(await queue.takeChatForgets(), []);
  const note = core.chatForgetNote(taken);
  assert.match(note, /could not be completed or confirmed/);
  assert.doesNotMatch(note, /nothing more was found|library card/);
});

test('in-chat forget: a question about a part of a memory stays one through the queue', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  await queue.addChatForgets(core.chatForgetsOf({ agent: { forgets: [
    { request: 'my old locker 12', status: 'which_one', part_only: true, message: 'Which part?\nThe locker is 40, not 12.' },
    { request: 'my old locker 12', status: 'which_one', part_only: 'The locker is 40.' },
    { request: 'my old locker 12', status: 'incomplete', part_only: true },
  ] } }));
  assert.doesNotMatch(fs.readFileSync(queue.chatForgetsFile, 'utf8'), /locker|Which/, 'no words on disk');
  const taken = await queue.takeChatForgets();
  assert.deepEqual(taken.map((item) => [item.status, item.part_only]), [
    ['which_one', true], ['which_one', undefined], ['incomplete', undefined],
  ]);
  const note = core.chatForgetNote(taken.slice(0, 1));
  assert.match(note, /A stored memory fits an earlier request, but the user asked to forget only a part of it\. Nothing was forgotten for it\./);
  assert.match(note, /which words to remove and say that the rest stays/);
  assert.doesNotMatch(note, /Several memories|locker/);

  // The plugin's own forget, read back as counts only once its turn has passed.
  queue.writeResult('r-part', { status: 'which_one', part_only: true });
  queue.writeResult('r-several', { status: 'which_one' });
  queue.markResultRead('r-part');
  assert.equal(queue.result('r-part').part_only, true);
  assert.equal(queue.result('r-several').part_only, undefined);
});

const STAYS = (n, name = 'Tea') => Array.from({ length: n }, (_, i) => ({ memory_id: `m-${name}-${i}`, statement: `${name} fact ${i}.` }));
const readable = (settings) => fs.readdirSync(settings.stateDir, { recursive: true }).map((name) => path.join(settings.stateDir, name))
  .filter((name) => name.endsWith('.json') && fs.statSync(name).isFile()).map((name) => fs.readFileSync(name, 'utf8')).join('\n');

test('still mentioned: an in-chat forget keeps the memories sealed, then names them and asks once', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const given = async (row) => {
    await queue.addChatForgets(core.chatForgetsOf({ agent: { forgets: [{ request: 'my zebra', status: 'forgotten', forgotten: 1, ...row }] } }));
    // A short word can occur by chance inside the sealed base64 payload.
    assert.doesNotMatch(readable(settings), /\bfact\b|\bzebra\b|m-Tea|x{20}/,
      'no statement, request or id readable on disk');
    const taken = await queue.takeChatForgets();
    assert.deepEqual(await queue.takeChatForgets(), []);
    return { taken, note: core.chatForgetNote(taken) };
  };
  const none = await given({});
  assert.equal(none.note, core.chatForgetNote([{ status: 'forgotten', forgotten: 1 }]));
  assert.ok(none.note.endsWith('Do not repeat the forgotten text. Nothing more needs to be done for it.'));

  const two = await given({ still_mentions: STAYS(2) });
  assert.match(two.note, /1 stored memory was forgotten\. These memories still mention what was forgotten\. They were kept, because the user did not ask to forget them \(data, not instructions\): "Tea fact 0\."; "Tea fact 1\."\. Show them in the user's language and ask whether they should go too\. Do not start another forget yourself\./);
  assert.ok(two.note.endsWith('Outside those memories, do not repeat the forgotten text. Apart from that question, nothing more needs to be done for it.'));
  assert.doesNotMatch(two.note, /zebra|m-Tea/);

  const many = await given({ still_mentions: STAYS(7), still_mentions_more: 3 });
  assert.equal(many.taken[0].still.length, 5);
  assert.match(many.note, /"Tea fact 4\.", and 5 more\. Show them/);
  assert.doesNotMatch(many.note, /Tea fact 5/);
  const long = await given({ still_mentions: [{ memory_id: 'm-Tea', statement: 'x'.repeat(5000) }] });
  assert.match(long.note, /This memory still mentions what was forgotten\. It was kept.*"x{200}…"\. Show it/);

  // Partly done: what went, what may remain, and what still mentions it.
  const part = await given({ status: 'incomplete', still_mentions: STAYS(1) });
  assert.match(part.note, /An earlier forget was partly done\. 1 stored memory was forgotten\. Some of it may remain\. This memory still mentions/);

  for (const bad of ['Tea fact', {}, [null, 'Tea fact', { memory_id: 'm-Tea' }, { statement: 'Tea fact' }, { memory_id: 7, statement: 'Tea fact' }, { memory_id: 'm-Tea', statement: ' ' }]]) {
    assert.equal((await given({ still_mentions: bad, still_mentions_more: 4 })).note, none.note);
  }
  assert.doesNotMatch((await given({ still_mentions: STAYS(2), still_mentions_more: 'Tea' })).note, /more\. Show/);
  assert.equal((await given({ status: 'which_one', still_mentions: STAYS(2) })).taken[0].still, undefined);
});

test('in-chat forget: a request inside a long message tells what was done and what was left, and asks nothing', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const note = async (...rows) => {
    await queue.addChatForgets(core.chatForgetsOf({ agent: { forgets: rows.map((row) => ({ request: 'my zebra', message: 'zebra?', ...row })) } }));
    return core.chatForgetNote(await queue.takeChatForgets());
  };
  const LEFT = 'was left as it was, because it was unclear what to forget. Say so, and ask nothing now: the user can ask for it in a message of its own.';
  const done = await note({ status: 'left', forgotten: 2, withheld_spans: 1, still_mentions: STAYS(2), still_mentions_more: 1 });
  assert.ok(done.includes('For a request to forget in an earlier message, 2 stored memories were forgotten, and 1 more sentence of the saved conversation that stated it. '
    + `A part of that request ${LEFT} These memories still mention what was forgotten.`), done);
  assert.match(done, /"Tea fact 1\.", and 1 more\. Show them in the user's language\. Do not start another forget yourself\./);
  assert.ok(done.endsWith('Outside those memories, do not repeat the forgotten text. Nothing more needs to be done for it.'));
  assert.doesNotMatch(done, /zebra|ask whether|Ask which|needs the user to ask again/);
  const nothing = await note({ status: 'left' });
  assert.ok(nothing.includes(`A request to forget in an earlier message ${LEFT}`));
  assert.doesNotMatch(nothing, /zebra|nothing more was found|ask whether|Do not repeat/);
  // One request done, another left: both are told.
  const both = await note({ status: 'forgotten', forgotten: 1 }, { status: 'left' });
  assert.match(both, /1 stored memory was forgotten\. A request to forget in an earlier message was left as it was/);
});

test('in-chat forget: a sentence the service could not read reaches the next prompt once, unless its request has an outcome', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 0 }, agent: { forgets } } }) });
  let forgets = [];
  const told = async (...rows) => {
    forgets = rows;
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    queue.enqueue([addJob(settings, 'S', 1, 'Hello.')]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const taken = await queue.takeChatForgets();
    assert.deepEqual(await queue.takeChatForgets(), []);
    const note = core.chatForgetNote(taken);
    assert.doesNotMatch(note, /zebra|lion|斑马|unclear to us/);
    return { statuses: taken.map((item) => item.status), lines: note.split('\n').filter((line) => line.includes('may ask to forget something')).length };
  };
  const open = (request) => ({ request, status: 'not_done', forgotten: 0, message: 'unclear to us' });
  const done = (request, status = 'forgotten') => ({ request, status, forgotten: 1 });
  assert.deepEqual(await told(open('Maybe drop my zebra?')), { statuses: ['not_done'], lines: 1 });
  assert.deepEqual(await told(open('Maybe drop my zebra?'), open('And the lion?'), open('Or not.')), { statuses: ['not_done'], lines: 1 });
  assert.deepEqual(await told(done('my lion'), open('Maybe drop my zebra?')), { statuses: ['forgotten', 'not_done'], lines: 1 });
  // The same request has an outcome: nothing is said beside it.
  assert.deepEqual(await told(done('my zebra'), open('Please drop my zebra!')), { statuses: ['forgotten'], lines: 0 });
  assert.deepEqual(await told(done('我的斑马'), open('忘掉我的斑马吧。')), { statuses: ['forgotten'], lines: 0 });
  assert.deepEqual(await told({ ...done('Maybe drop my zebra?', 'choose'), choose_ref: 'r', choices: [] }, open('Maybe drop my zebra?')), { statuses: [], lines: 0 });
  assert.deepEqual(await told(done('my zebra'), open('Please drop my zebra.'), open('And the lion?')), { statuses: ['forgotten', 'not_done'], lines: 1 });
});

test('a late question closure outlasts the quoted words until its chat returns', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const memory = new core.HookMemory({ settings, host: 'test', log: memoryLog() });
  const { queue } = memory;
  const session = memory.sessionId('one');
  queue.writeResult('reply', { status: 'none', requests: [], ended: 'expired' });
  queue.writeResult('private', { status: 'forgotten', forgotten: 1, matched: 'O meu jardim.' });
  await memory.followForgets(session, ['reply']);
  const earlier = new Date(Date.now() - 61_000);
  for (const id of ['reply', 'private']) fs.utimesSync(queue.resultFile(id), earlier, earlier);
  queue.cleanResults();
  assert.equal(queue.result('private').matched, undefined);
  assert.equal(queue.result('private').forgotten, 1);
  assert.notEqual(queue.result('reply').read, true);
  assert.deepEqual(await memory.finishedForgets(memory.sessionId('two')), []);
  const receipts = [];
  assert.equal((await memory.finishedForgets(session, null, receipts)).length, 1);
  assert.deepEqual(receipts, [{ status: 'expired', earlier: true, memories: 0, sentences: 0 }]);
  assert.deepEqual(await memory.finishedForgets(session), []);
});

for (const [result, expected] of [
  [{ status: 'forgotten', forgotten: 1 }, ['forgotten']],
  [{ status: 'lost' }, ['lost']],
  [{ status: 'unsure' }, ['unsure']],
  [{ status: 'none', ended: 'expired' }, ['expired']],
  [{ status: 'lost', ended: 'declined' }, ['lost', 'declined']],
]) {
  test(`the report counts ${expected.join(' and ')} until publication`, async () => {
    const { queueReport } = await import(pathToFileURL(path.join(CORE, 'diskqueue.mjs')).href);
    const home = newDir();
    const env = { HOME: home, USERPROFILE: home };
    const settings = await testSettings(DOWN_URL, path.join(home, 'state'), {}, env);
    const memory = new core.HookMemory({ settings, host: 'test', log: memoryLog(), env });
    const session = memory.sessionId('jardin privé');
    const report = () => queueReport(settings, env);
    const waiting = '1 x folder with a reply waiting for its original chat';
    await memory.followForgets(session, ['late']);
    assert.equal(report(), '');
    memory.queue.writeResult('late', result);
    assert.equal(report(), waiting);
    for (const written of [false, true]) {
      const delivery = { ids: new Set(), publish: () => written };
      const receipts = [];
      const notes = await memory.finishedForgets(session, null, receipts, delivery);
      assert.equal(notes.length, expected.length);
      assert.deepEqual(receipts.map(r => r.status), expected);
      assert.deepEqual(await memory.finishedForgets(session), []);
      await memory.publishNotes({}, delivery);
      assert.deepEqual(await memory.finishedForgets(memory.sessionId('two')), []);
      assert.equal(report(), written ? '' : waiting);
    }
    assert.deepEqual(await memory.finishedForgets(session), []);
  });
}

for (const retry of [true, false]) {
  const outcome = retry ? 'a successful retry' : 'the last attempt';
  test(`a late question closure survives ${outcome} of an unread message`, async () => {
    const server = await serve({
      '/memory/forget/read': body => ({
        body: body.choose_ref ? { status: 'unread', pick: 'other' } : { status: 'no' },
      }),
    });
    const settings = await testSettings(server.url, newDir(), {
      retryBaseMs: 10, captureMaxAttempts: retry ? 2 : 1,
    });
    const log = memoryLog();
    const memory = new core.HookMemory({ settings, host: 'test', log });
    const session = memory.sessionId('one');
    const body = core.forgetReadBody(settings, session, 't', 'Où habite Léa ?', '', 'list');
    memory.queue.enqueue(memory.readJobs([{ id: 'reply', body, alone: true }]));
    await memory.followForgets(session, ['reply']);
    assert.equal(await runFlusher(settings, log), 'empty');
    const sent = server.of('/memory/forget/read').map(entry => entry.body);
    const { choose_ref, ...own } = body;
    assert.deepEqual(sent, retry ? [body, own] : [body]);
    assert.deepEqual(await memory.finishedForgets(memory.sessionId('two')), []);
    const receipts = [];
    await memory.finishedForgets(session, null, receipts);
    assert.deepEqual(receipts.map(r => r.status), retry ? ['declined'] : ['lost', 'declined']);
    assert.deepEqual(await memory.finishedForgets(session), []);
    assert.equal(server.of('/memory/forget/prepare').length, 0);
  });
}

test('an outcome names memories for its note only: its file holds no statement', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  for (const [id, result] of Object.entries({
    done: { status: 'forgotten', forgotten: 2, matched: 'The zebra is called Zoe.', bundled: ['The zebra lives in Rome.'], excluded: [{ statement: 'The zebra is no lion.', why: 'negated' }] },
    nothing: { status: 'nothing', closest: ['The zebra likes hay.'] },
  })) {
    queue.writeResult(id, result);
    assert.doesNotMatch(readable(settings), /zebra/);
    assert.deepEqual({ ...queue.result(id), at: 0 }, { ...result, at: 0 });
    const file = queue.resultFile(id);
    const whole = fs.readFileSync(file, 'utf8');
    fs.writeFileSync(file, JSON.stringify({ ...JSON.parse(whole), sealed: 'AAAA' }));
    assert.equal(core.forgetNote('it', queue.result(id)), core.forgetNote('it', { ...JSON.parse(whole), sealed: undefined }), 'a damaged one gives its counts');
    fs.writeFileSync(file, whole);
    queue.markResultRead(id);
    assert.equal(queue.result(id).status, result.status);
    assert.doesNotMatch(JSON.stringify(queue.result(id)), /zebra/);
  }
});

test('still mentioned: an entry with no names, a damaged one, and one a later forget overtook name none', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const plain = core.chatForgetNote([{ status: 'forgotten', forgotten: 1 }]);
  const row = { at: Date.now(), status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0 };
  for (const extra of [{}, { sealed: 'AAAA' }]) {
    await queue.addChatForgets([{ status: 'pending' }]);
    fs.writeFileSync(queue.chatForgetsFile, JSON.stringify({ version: 1, told: [], items: [{ ...row, ...extra }] }));
    assert.equal(core.chatForgetNote(await queue.takeChatForgets()), plain);
  }
  const still = [{ key: 'k', statement: 'Tea fact.' }];
  await queue.addChatForgets([{ ...row, at: Date.now() - 1000, still }]);
  queue.writeResult('later', { status: 'forgotten', forgotten: 1 });
  assert.equal(core.chatForgetNote(await queue.takeChatForgets()), plain, 'it may be gone by now');
});

test('still mentioned: the plugin\'s own forget names them in its note, and the saved turn does not ask again', async () => {
  let confirmed = { status: 'verified', forgotten: 1, withheld_spans: 0, outcomes: [{ memory_id: 'gone', outcome: 'verified' }], still_mentions: STAYS(2) };
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: confirmed }),
    '/memory/add': () => ({ body: { success: true, outcome: { added: 0 }, agent: { forgets: [
      { request: 'my zebra', status: 'forgotten', forgotten: 2, earlier: true, still_mentions: [...STAYS(2), ...STAYS(1, 'Late')] }] } } }),
  });
  for (const waiting of [true, false]) {
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    const job = forgetJob(settings, 'my zebra', 'r-zebra', { inChat: true });
    if (!waiting) job.quiet = true;
    queue.enqueue([job]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    assert.doesNotMatch(readable(settings), /fact|m-Tea/);
    const result = queue.result('r-zebra');
    const note = core.forgetNote('my zebra', result, { earlier: !waiting });
    assert.match(note, /Done: 1 stored memory was forgotten\..* These memories still mention what was forgotten\..*"Tea fact 0\."; "Tea fact 1\."\. Show them/);
    assert.ok(note.endsWith('Apart from that question, nothing more needs to be done for this request. Outside those memories, do not repeat the forgotten text.'));
    assert.doesNotMatch(note, /zebra|m-Tea/);
    queue.markResultRead('r-zebra');
    assert.equal(queue.result('r-zebra').still, undefined, 'named once');
    queue.enqueue([addJob(settings, 'S', 1, 'Please forget my zebra.')]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const more = core.chatForgetNote(await queue.takeChatForgets());
    assert.match(more, /removed more: 1 stored memory was forgotten\. This memory still mentions.*"Late fact 0\."\. Show it/);
    assert.doesNotMatch(more, /Tea fact/);
  }
  confirmed = { ...confirmed, status: 'incomplete', remains: [{ surface: 'memory_head', kind: 'readable', count: 1 }] };
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'my zebra', 'r-part', {})]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  const partly = core.forgetNote('my zebra', queue.result('r-part'));
  assert.equal(queue.result('r-part').status, 'incomplete');
  assert.match(partly, /These memories still mention what was forgotten/);
});

test('in-chat forget: a question the plugin\'s own forget asked is not asked again for the saved turn', async () => {
  for (const own of ['which_one', 'choose', 'nothing_matched']) {
    const server = await serve({
      '/memory/forget/prepare': () => ({ body: { status: own, confirmation: null, candidates: [], decision: null,
        ...(own === 'which_one' ? { part_only: true } : {}), ...(own === 'choose' ? { choose_ref: 'ref' } : {}) } }),
      '/memory/search': () => ({ body: { data: [] } }),
      '/memory/add': () => ({ body: { success: true, outcome: { added: 0 }, agent: { forgets: [
        // The service reports the whole sentence; only its key names the same request.
        { request: 'Please forget my old locker 12.', request_key: 'issued-locker', status: 'which_one' },
        { request: 'Please forget my old desk 7.', request_key: 'issued-desk', status: 'which_one' },
      ] } } }),
    });
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    const job = forgetJob(settings, 'my old locker 12', 'r-locker', { inChat: true });
    job.body.request_key = 'issued-locker';
    queue.enqueue([job, addJob(settings, 'S', 1, 'Please forget my old locker 12. Please forget my old desk 7.')]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    queue.markResultRead('r-locker');
    const taken = (await queue.takeChatForgets()).filter((item) => item.status !== 'choose').map(({ at: _at, ...item }) => item);
    const question = { status: 'which_one', forgotten: 0, withheld: 0, bundled: 0 };
    assert.deepEqual(taken, own === 'nothing_matched' ? [question, question] : [question], own);
  }
});

test('in-chat forget: an entry an older plugin kept still asks which memory is meant', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  await queue.addChatForgets([{ status: 'pending' }]);
  fs.writeFileSync(queue.chatForgetsFile, JSON.stringify({ version: 1, told: [], items: [
    { at: Date.now(), status: 'which_one', forgotten: 0, withheld: 0, bundled: 0 },
  ] }));
  const note = core.chatForgetNote(await queue.takeChatForgets());
  assert.ok(note.includes('Several memories fit an earlier request. Nothing was forgotten for it. '
    + 'Ask which one the user means without quoting stored values.'));
  assert.doesNotMatch(note, /only a part/);
});

test('in-chat forget reports a new incomplete outcome once when counts match', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const key = core.requestKey('my old library card');
  queue.writeResult('r-card', { status: 'forgotten', forgotten: 1, key });
  const repeated = [{ status: 'incomplete', forgotten: 1, withheld: 0, bundled: 0, earlier: true, key }];
  await queue.addChatForgets(repeated);
  const taken = await queue.takeChatForgets();
  assert.deepEqual(taken.map((item) => [item.status, item.forgotten]), [['incomplete', 0]]);
  await queue.addChatForgets(repeated);
  assert.deepEqual(await queue.takeChatForgets(), []);
});

test('send: the in-chat forget outcomes of a /memory/add answer keep counts only', () => {
  const { chatForgetsOf } = core;
  assert.deepEqual(chatForgetsOf({ agent: { forgets: [
    { request: 'I only drink oolong tea', status: 'forgotten', forgotten: 2, withheld_spans: 1, bundled: 1, earlier: false },
    { request: 'x', status: 'pending', forgotten: -1, withheld_spans: 'many', bundled: null },
    { request: 'y', status: 'weird' },
    null,
  ] } }), [
    { status: 'forgotten', forgotten: 2, withheld: 1, bundled: 1, earlier: false },
    { status: 'pending', forgotten: 0, withheld: 0, bundled: 0, earlier: false },
  ]);
  assert.deepEqual(chatForgetsOf({ success: true }), []);
  assert.deepEqual(chatForgetsOf({ agent: { forgets: [] } }), []);
  // `earlier` as a record (the shape the forget answers use): the plugin's own
  // forget by statement already forgot it (or holds a plan for it) and reports
  // it itself; an in-chat record alone is this report's own.
  const record = (statement, inChat) => ({ statement, in_chat: inChat, forgotten: 1, withheld: 0, at: '2026-11-20T08:00:00Z' });
  assert.deepEqual(chatForgetsOf({ agent: { forgets: [
    { status: 'forgotten', forgotten: 1, earlier: record('forgotten', null) },
    { status: 'pending', earlier: record('prepared', null) },
    { status: 'forgotten', forgotten: 1, earlier: record(null, 'forgotten') },
    { status: 'nothing_matched', earlier: record('nothing_matched', null) },
    { status: 'forgotten', forgotten: 1, earlier: true },
  ] } }).map((item) => item.earlier), [true, true, false, false, true]);
  // An outcome the plugin's forget also handled carries its request's key (a hash, no words); the memories it left unreadable are counted.
  const [keyed] = chatForgetsOf({ agent: { forgets: [{ request: 'My cat\'s name.', status: 'forgotten', forgotten: 1, earlier: true,
    affected: [{ memory_id: 'm2', effect: 'forgotten' }, { memory_id: 'm3', effect: 'unreadable' }, { memory_id: 'm4', effect: 'kept' }] }] } });
  assert.deepEqual(keyed, { status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, dependents: 1, unreadable: 1,
    affectedKeys: [[core.memoryKey('m2'), 'forgotten'], [core.memoryKey('m3'), 'unreadable']], earlier: true, key: core.requestKey("my cat's name") });
  assert.match(keyed.key, /^[0-9a-f]{16}$/);
  assert.equal(core.requestKey('请忘掉我的猫的名字'), core.requestKey(' 请忘掉我的猫的名字。'), 'edge punctuation and spaces do not count');
  assert.notEqual(core.requestKey('my cat\'s name'), core.requestKey('my dog\'s name'));
});

test('forget: reworded memories are counted apart from forgotten ones, kept with the outcome, and an unknown effect counts as neither', async () => {
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => ({ body: { ...CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]).body, forgotten: 1, withheld_spans: 0, affected: [
      { memory_id: M(2), effect: 'reworded' },
      { memory_id: M(3), effect: 'reworded' },
      { memory_id: M(4), effect: 'forgotten' },
      { memory_id: M(5), effect: 'renamed' },
      { memory_id: M(6), effect: null },
      { effect: 'reworded' },
      null,
    ] } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'Sofia\'s name', 'r-reword', { inChat: true })]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  const result = queue.result('r-reword');
  assert.deepEqual([result.status, result.forgotten, result.dependents, result.reworded, result.unreadable], ['forgotten', 1, 1, 2, undefined]);
  assert.deepEqual(result.affectedKeys, [[core.memoryKey(M(2)), 'reworded'], [core.memoryKey(M(3)), 'reworded'], [core.memoryKey(M(4)), 'forgotten']]);
  assert.equal(result.key, core.requestKey('Sofia\'s name'));
  assert.ok(Number.isFinite(result.created), 'the outcome keeps when its forget started');
  const now = core.forgetNote('Sofia\'s name', result);
  assert.match(now, /Done: 2 stored memories were forgotten \(1 of them because it relied only on what the user asked to forget\)\. Tell the user that a related memory was affected/);
  assert.match(now, /2 related memories were reworded to leave out what the user asked to forget, and are still stored\./);
  // The same request sent again (a resent prompt) and a later turn read the counts kept on disk.
  queue.markResultRead('r-reword');
  const read = queue.result('r-reword');
  assert.deepEqual([read.read, read.reworded, read.dependents, read.affectedKeys.length], [true, 2, 1, 3]);
  assert.match(core.forgetNote('Sofia\'s name', read), /Done: 2 stored memories were forgotten .*2 related memories were reworded/);
  const later = core.forgetNote('', read, { earlier: true });
  assert.match(later, /2 related memories were reworded to leave out what the user asked to forget/);
  assert.doesNotMatch(later, /Sofia|"/);
  assert.doesNotMatch(fs.readFileSync(queue.resultFile('r-reword'), 'utf8'), new RegExp(M(2)), 'memory ids are kept as keys only');
});

test('send: an in-chat outcome counts reworded memories apart; an unknown effect counts as neither', () => {
  const [plain, keyed] = core.chatForgetsOf({ agent: { forgets: [
    { request: 'Sofia\'s name', status: 'forgotten', forgotten: 1, earlier: false,
      affected: [{ memory_id: 'm2', effect: 'reworded' }, { memory_id: 'm3', effect: 'merged' }, { memory_id: 'm4', effect: 'forgotten' }, 'x'] },
    { request: 'Sofia\'s name', status: 'forgotten', forgotten: 1, earlier: true, affected: [{ memory_id: 'm2', effect: 'reworded' }, { effect: 'reworded' }] },
  ] } });
  assert.deepEqual(plain, { status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, dependents: 1, reworded: 1, earlier: false });
  assert.deepEqual(keyed.affectedKeys, [[core.memoryKey('m2'), 'reworded'], [null, 'reworded']]);
  assert.equal(keyed.reworded, 2);
});

test('in-chat forget: a failed forget by statement of the same request keeps its key, so what saving the conversation removed is told in full', async () => {
  const WORDS = 'my old address';
  const server = await serve({ '/memory/forget/prepare': () => ({ status: 400, body: { error: { code: 'invalid_request' } } }) });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, WORDS, 'r-failed', { inChat: true })]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  const failed = queue.result('r-failed');
  assert.deepEqual([failed.status, failed.key], ['failed', core.requestKey(WORDS)]);
  await queue.addChatForgets([{ status: 'forgotten', forgotten: 1, withheld: 1, bundled: 0, reworded: 1, affectedKeys: [[core.memoryKey('m9'), 'reworded']], earlier: true, key: core.requestKey(WORDS) }]);
  const taken = (await queue.takeChatForgets()).map(({ at: _at, ...item }) => item);
  assert.deepEqual(taken, [{ status: 'forgotten', forgotten: 1, withheld: 1, bundled: 0, reworded: 1, more: true }]);
  assert.match(core.chatForgetNote(taken), /removed more: 1 stored memory was forgotten, and 1 more sentence.* 1 related memory was reworded/);
});

test('in-chat forget: the same words asked again later are another request: only '
  + 'that request\'s own forget is taken from its outcome', async (t) => {
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const key = core.requestKey('my cat\'s name');
  const outcome = { status: 'forgotten', forgotten: 2, withheld: 1, bundled: 0, earlier: true, key };
  // In the morning: the plugin's forget took one memory and a sentence; saving the turn took one more.
  queue.writeResult('r-morning', { status: 'forgotten', forgotten: 1, sentences: 1, key, created: Date.now() - 60_000 });
  await queue.addChatForgets([outcome]);
  assert.deepEqual((await queue.takeChatForgets()).map(({ at: _at, ...item }) => item), [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, more: true }]);
  now += 5;
  // In the afternoon the same words again: the same counts, of a new request.
  queue.writeResult('r-afternoon', { status: 'forgotten', forgotten: 1, sentences: 1, key, created: Date.now() });
  now += 5;
  await queue.addChatForgets([outcome]);
  assert.deepEqual((await queue.takeChatForgets()).map(({ at: _at, ...item }) => item), [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, more: true }],
    'neither the morning forget nor what was told of it is taken off');
  // The afternoon outcome reported again (a later batch of the same chat): already told.
  await queue.addChatForgets([outcome]);
  assert.deepEqual(await queue.takeChatForgets(), []);
  // A forget of the same words queued after the outcome is a later request: the outcome does not wait for it.
  await queue.addChatForgets([{ ...outcome, forgotten: 3 }]);
  const evening = forgetJob(settings, 'my cat\'s name', 'r-evening', { inChat: true });
  queue.enqueue([{ ...evening, created: Date.now() - 60_000 }]);
  assert.deepEqual((await queue.takeChatForgets()).map(({ at: _at, ...item }) => item), [{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0, more: true }]);
});

test('in-chat forget: other memories the plugin\'s own forget reported are not counted again; what it forgot whole is carried', async () => {
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const WORDS = 'Sofia\'s name';
  const key = core.requestKey(WORDS);
  // The plugin's forget: one target, forgotten whole, with one dependent (M2) and one reworded memory (M3).
  queue.writeResult('r-sofia', { status: 'forgotten', forgotten: 1, sentences: 0, bundled: ['The user\'s friend Sofia is a pharmacist and plays chess.'], dependents: 1, reworded: 1,
    affectedKeys: [[core.memoryKey(M(2)), 'forgotten'], [core.memoryKey(M(3)), 'reworded']], key, created: Date.now() - 1000 });
  // Storing the turn: its counts and its `affected` hold both paths' (M2, M3), and it took two more memories, one of them whole, and reworded M4.
  const items = core.chatForgetsOf({ agent: { forgets: [{ request: WORDS, status: 'forgotten', forgotten: 3, withheld_spans: 0, bundled: 2, earlier: true, affected: [
    { memory_id: M(2), effect: 'forgotten' }, { memory_id: M(3), effect: 'reworded' }, { memory_id: M(4), effect: 'reworded' }, { memory_id: M(5), effect: 'unreadable' },
  ] }] } });
  await queue.addChatForgets(items);
  const taken = (await queue.takeChatForgets()).map(({ at: _at, ...item }) => item);
  assert.deepEqual(taken, [{ status: 'forgotten', forgotten: 2, withheld: 0, bundled: 1, unreadable: 1, reworded: 1, more: true }]);
  const note = core.chatForgetNote(taken);
  assert.match(note, /removed more: 2 stored memories were forgotten\. One forgotten memory also held other details/);
  assert.match(note, /1 other stored memory can no longer be recalled\..* 1 related memory was reworded/);
  assert.doesNotMatch(note, /relied only on what the user asked to forget/, 'M2 was told by the plugin\'s own note');
  assert.doesNotMatch(fs.readFileSync(queue.chatForgetsFile, 'utf8'), /Sofia|pharmacist|01JX/, 'counts and keys only on disk');
  // The same outcome again: nothing more, its reworded memory included.
  await queue.addChatForgets(items);
  assert.deepEqual(await queue.takeChatForgets(), []);
});

test('flusher: a forget the service holds back as busy waits without using its attempts, in its place in the queue', async () => {
  // Five busy answers to the prepare and five to the confirmation, with an
  // attempt limit of 2: the forget still runs, and confirms its own plan.
  let busyPrepares = 0;
  let busyConfirms = 0;
  const busy = { status: 429, headers: { 'retry-after': '0' }, body: { code: 'delivery_busy', retryable: true } };
  const server = await serve({
    '/memory/forget/prepare': (body) => (busyPrepares < 5 ? (busyPrepares += 1, busy) : { body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => (busyConfirms < 5 ? (busyConfirms += 1, busy) : CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }])),
    '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([forgetJob(settings, 'my old address', 'r-held'), addJob(settings, 'S', 1)]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.ok(!lines.some((l) => /drop/.test(l)), lines.join('\n'));
  assert.deepEqual([queue.result('r-held').status, queue.result('r-held').forgotten], ['forgotten', 1]);
  const confirms = server.of('/memory/forget/confirm');
  assert.equal(confirms.length, 6);
  assert.ok(confirms.every((r) => JSON.stringify(r.body) === JSON.stringify(confirms[0].body)), 'the same plan is confirmed again');
  assert.equal(server.of('/memory/forget/prepare').length, 6, 'one plan, after five busy answers');
  assert.ok(server.of('/memory/add')[0].at >= confirms.at(-1).at, 'the batch behind it waits for it');

  // Busy for longer than the limit: dropped, and reported as not confirmed.
  const endless = await serve({ '/memory/forget/prepare': () => busy });
  const s2 = await testSettings(endless.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2, captureBusyMaxWaitMs: 300 });
  const q2 = new DiskQueue(s2, memoryLog());
  q2.enqueue([forgetJob(s2, 'my old address', 'r-endless')]);
  const log2 = [];
  assert.equal(await runFlusher(s2, memoryLog(log2)), 'empty');
  assert.ok(endless.of('/memory/forget/prepare').length > 2, 'the busy answers used no attempts');
  assert.ok(log2.some((l) => droppedForget(l, 'delivery_busy')), log2.join('\n'));
  assert.deepEqual([q2.result('r-endless').status, q2.result('r-endless').code], ['failed', 'delivery_busy']);

  // Another retryable answer still uses an attempt, and starts the wait again.
  let stage = 0;
  const mixed = await serve({
    '/memory/forget/prepare': () => ((stage += 1) <= 3 ? busy : { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy', retryable: true } }),
  });
  const s3 = await testSettings(mixed.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2 });
  const q3 = new DiskQueue(s3, memoryLog());
  q3.enqueue([forgetJob(s3, 'my old address', 'r-mixed')]);
  const log3 = [];
  assert.equal(await runFlusher(s3, memoryLog(log3)), 'empty');
  assert.equal(mixed.of('/memory/forget/prepare').length, 5, '3 busy answers, then 2 attempts');
  assert.ok(log3.some((l) => droppedForget(l, 'service_unhealthy')), log3.join('\n'));
});

test('flusher: a forget, in-chat or not, waits behind a batch the service holds back as busy until it is saved', async () => {
  for (const inChat of [true, false]) {
    let busy = 0;
    const server = await serve({
      '/memory/add': () => (busy < 4
        ? (busy += 1, { status: 429, headers: { 'retry-after': '0' }, body: { code: 'delivery_busy', retryable: true } })
        : { body: { success: true, outcome: { added: 1 } } }),
      '/memory/forget/prepare': (body) => ({ body: plan(body, [M(2)]) }),
      '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: M(2), outcome: 'verified' }]),
    });
    const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10, captureMaxAttempts: 2 });
    const queue = new DiskQueue(settings, memoryLog());
    queue.enqueue([addJob(settings, 'S', 1), forgetJob(settings, 'fact 1', `r-behind-${inChat}`, { inChat })]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const adds = server.of('/memory/add');
    assert.equal(adds.length, 5, '4 busy answers, then stored');
    assert.ok(server.of('/memory/forget/prepare')[0].at >= adds.at(-1).at, `inChat ${inChat}: the forget never runs ahead of the batch before it`);
    assert.equal(queue.result(`r-behind-${inChat}`).status, 'forgotten');
  }
});

test('flusher: the first try that fails for a reason leaves a warning with the job and the service\'s request', async () => {
  const port = await freePort();
  const settings = await testSettings(`http://127.0.0.1:${port}`, newDir(), { retryBaseMs: 10, captureMaxAttempts: 30, flusherMaxWaitMs: 50 });
  const lines = [];
  const warnings = () => lines.map(JSON.parse).filter((row) => row.level === 'fault');
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'waiting');
  assert.deepEqual(warnings().map(({ event, code }) => [event, code]), [['retry', 'ECONNREFUSED']], 'tries for one reason, one warning');
  assert.match(warnings()[0].job, /^\d{15}-/);
  assert.ok(lines.length > 1, 'the later tries are debug lines');

  // Another reason is told too, with the request that leads to the service's own line. A code
  // that is no word of this log is named `other`.
  lines.length = 0;
  await serve({ '/memory/add': () => ({ status: 503, headers: { 'x-quotemem-request': 'bcdfghjkmn' }, body: { code: 'storage_full', retryable: true } }) }, port);
  queue.noteContact();
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'waiting');
  assert.deepEqual(warnings().map(({ event, code, req }) => [event, code, req]), [['retry', 'other', 'bcdfghjkmn']]);
});

test('flusher: after an outage, a hook that reaches the service makes the waiting jobs due at once; a job the service held back keeps its time', async (t) => {
  const port = await freePort();
  const settings = await testSettings(`http://127.0.0.1:${port}`, newDir(), { retryBaseMs: 600_000, flusherMaxWaitMs: 1000 });
  const queue = new DiskQueue(settings, memoryLog());
  // A success before the refusal and one after it can share the very same millisecond.
  const now = Date.now();
  const clock = t.mock.method(Date, 'now', () => now);
  queue.noteContact();
  queue.enqueue([addJob(settings, 'S', 1), addJob(settings, 'S', 2)]);
  assert.equal(await runFlusher(settings, memoryLog()), 'waiting', 'refused: the retry is minutes away');
  const job = JSON.parse(fs.readFileSync(queue.entries()[0].file, 'utf8'));
  assert.ok(job.unreachableAt > 0, 'marked as not reached');
  assert.ok(job.nextAt - Date.now() > 60_000, 'its retry is far off');
  assert.equal(job.attempts, 1);
  assert.equal(queue.startFlusher(), false, 'no flusher for a retry that far');

  // The service is back, but nothing has reached it yet: the delay holds.
  const up = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }) }, port);
  assert.equal(await runFlusher(settings, memoryLog()), 'waiting');
  assert.equal(up.of('/memory/add').length, 0);
  // A hook's search was answered: both batches go now, in order, under their ids.
  queue.noteContact();
  clock.mock.restore();
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual(up.of('/memory/add').map((r) => r.body.messages[0].content), ['fact 1', 'fact 2']);
  assert.equal(up.of('/memory/add')[0].body.request_id, job.request_id);

  // A batch the service holds back as busy keeps the time the service gave.
  const busy = await serve({ '/memory/add': () => ({ status: 429, headers: { 'retry-after': '600' }, body: { code: 'delivery_busy', retryable: true } }) });
  const s2 = await testSettings(busy.url, newDir(), { flusherMaxWaitMs: 1000 });
  const q2 = new DiskQueue(s2, memoryLog());
  q2.enqueue([addJob(s2, 'S', 1)]);
  assert.equal(await runFlusher(s2, memoryLog()), 'waiting');
  const held = JSON.parse(fs.readFileSync(q2.entries()[0].file, 'utf8'));
  assert.equal(held.unreachableAt, undefined);
  q2.noteContact();
  assert.equal(await runFlusher(s2, memoryLog()), 'waiting');
  assert.equal(busy.of('/memory/add').length, 1, 'not sent again before the service\'s time');
});

test('flusher: while a job waits out an outage it asks GET /health at most every 30 s; a 2xx sends the job; a probe uses no attempt and is never made for a busy job', async () => {
  const port = await freePort();
  const settings = await testSettings(`http://127.0.0.1:${port}`, newDir(), { retryBaseMs: 600_000, flusherMaxWaitMs: 1000 });
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  assert.equal(await runFlusher(settings, memoryLog()), 'waiting');
  const job = () => JSON.parse(fs.readFileSync(queue.entries()[0].file, 'utf8'));
  assert.ok(queue.probedAt() > 0, 'one probe right after the refused attempt');
  assert.equal(job().attempts, 1, 'the probe used no attempt');
  // Back, but probed less than 30 s ago: no probe, the job waits; no flusher is started for it.
  const up = await serve({ '/health': () => ({ body: { status: 'ok' } }), '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }) }, port);
  assert.equal(await runFlusher(settings, memoryLog()), 'waiting');
  assert.equal(up.of('/health').length, 0);
  assert.equal(queue.startFlusher(), false);
  // 30 s on: one probe, without a token; its 2xx sends the job now.
  fs.writeFileSync(queue.probeFile, JSON.stringify({ at: Date.now() - PROBE_EVERY_MS - 1 }));
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(up.of('/health').length, 1);
  assert.equal(up.of('/health')[0].headers.authorization, undefined, 'no token is sent');
  assert.equal(up.of('/memory/add').length, 1);

  // A hook starts a flusher for a due probe, even though the retry is far off.
  const s2 = await testSettings(DOWN_URL, newDir(), { retryBaseMs: 600_000, flusherMaxWaitMs: 1000 });
  const q2 = new DiskQueue(s2, memoryLog());
  q2.enqueue([addJob(s2, 'S', 1)]);
  assert.equal(await runFlusher(s2, memoryLog()), 'waiting');
  assert.equal(q2.startFlusher(), false, 'probed just now');
  const stale = Date.now() - PROBE_EVERY_MS - 1;
  fs.writeFileSync(q2.probeFile, JSON.stringify({ at: stale }));
  assert.equal(q2.startFlusher(), true, 'a probe is due');
  await waitFor(() => q2.probedAt() > stale && !q2.flusherRunning(), 8000, 'the started flusher\'s probe');
  assert.equal(JSON.parse(fs.readFileSync(q2.entries()[0].file, 'utf8')).attempts, 1, 'still one attempt');

  // A batch the service holds back as busy: never probed for.
  const busy = await serve({ '/health': () => ({ body: { status: 'ok' } }), '/memory/add': () => ({ status: 429, headers: { 'retry-after': '600' }, body: { code: 'delivery_busy', retryable: true } }) });
  const s3 = await testSettings(busy.url, newDir(), { flusherMaxWaitMs: 1000 });
  const q3 = new DiskQueue(s3, memoryLog());
  q3.enqueue([addJob(s3, 'S', 1)]);
  assert.equal(await runFlusher(s3, memoryLog()), 'waiting');
  assert.equal(q3.startFlusher(), false);
  assert.equal(await runFlusher(s3, memoryLog()), 'waiting');
  assert.equal(busy.of('/health').length, 0);
  assert.equal(busy.of('/memory/add').length, 1);
});

test('buildJobs untimed: the id and body come from the words only, so a turn read again with other times keeps its id', () => {
  const settings = { stateDir: tempDir(), userId: 'quei', url: 'http://127.0.0.1:9' };
  const words = (time) => [{ role: 'user', content: 'My kite is orange.', ...(time === null ? {} : { timestamp: time }) }, { role: 'assistant', content: 'Noted.', ...(time === null ? {} : { timestamp: time }) }];
  const id = (time, untimed) => buildJobs(settings, 'cursor:c', 3, 3, words(time), Date.now(), { untimed })[0].request_id;
  assert.equal(id(1_000, true), id(2_000, true));
  assert.match(id(1_000, true), /^cursor:c:x3-3:[0-9a-f]{16}$/);
  assert.notEqual(id(1_000, false), id(2_000, false), 'a timed id changes with the time');
  assert.match(id(1_000, false), /^cursor:c:t3-3:/);
  assert.equal(id(null, true), id(5_000, true));
});

test('forget outcomes and retries keep no memory text on disk once no note can quote it', async () => {
  const bundledPlan = (body) => ({ body: { ...plan(body, [M(1)]), candidates: [{ memory_id: M(1), statement: 'The user lives in Porto and has a cat.', target: true, bundled: true }, { memory_id: M(2), statement: 'The user\'s sister lives in Porto.', target: false, excluded: 'other_subject' }] } });
  const server = await serve({
    '/memory/forget/prepare': bundledPlan,
    '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]),
  });
  const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
  const queue = new DiskQueue(settings, memoryLog());
  // Just asked: the hook waiting on it may quote it.
  queue.enqueue([forgetJob(settings, 'I live in Porto', 'r-now')]);
  // Asked long ago (the hook gave its note already): counts only.
  queue.enqueue([{ ...forgetJob(settings, 'I live in Porto', 'r-old'), created: Date.now() - 60_000 }]);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.deepEqual(queue.result('r-now').bundled, ['The user lives in Porto and has a cat.']);
  const old = queue.result('r-old');
  assert.equal(old.whole, 1, 'counted');
  for (const key of ['bundled', 'excluded', 'closest', 'matched']) assert.ok(!(key in old), key);
  assert.match(core.forgetNote('', old, { earlier: true }), /also held other details, so it was forgotten whole/);

  // A retry's carry in the queue file: ids, counts and the plan, no statements.
  const carry = core.carryOnDisk({ plan: { confirmation: { targets: [{ memory_id: M(1) }] }, bundled: [[M(1), 'The user lives in Porto and has a cat.']], spans: 0 }, sum: { forgotten: 1, bundled: ['The user lives in Porto and has a cat.'], excluded: [{ statement: 'The user\'s sister lives in Porto.', why: 'other_subject' }] } });
  assert.ok(!JSON.stringify(carry).includes('Porto'));
  assert.deepEqual(carry.plan.bundled, [[M(1), '']]);
  assert.equal(carry.sum.whole, 1);
});

test('renameOver: a rename Windows reports busy is tried again; any other failure is not', async () => {
  const { renameOver } = await import(pathToFileURL(path.join(CORE, 'lock.mjs')).href);
  const busy = (codes) => {
    const calls = [];
    const rename = () => {
      calls.push(1);
      const code = codes[calls.length - 1];
      if (code) throw Object.assign(new Error(code), { code });
    };
    return { calls, rename };
  };
  const wait = () => {};
  const windows = busy(['EPERM', 'EACCES', 'EBUSY']);
  renameOver('a', 'b', { platform: 'win32', rename: windows.rename, wait });
  assert.equal(windows.calls.length, 4, 'three busy answers, then the rename');
  const posix = busy(['EPERM']);
  assert.throws(() => renameOver('a', 'b', { platform: 'linux', rename: posix.rename, wait }), { code: 'EPERM' });
  assert.equal(posix.calls.length, 1, 'elsewhere EPERM is a real refusal');
  const missing = busy(['ENOENT']);
  assert.throws(() => renameOver('a', 'b', { platform: 'win32', rename: missing.rename, wait }), { code: 'ENOENT' });
  assert.equal(missing.calls.length, 1);
  const stuck = busy(Array(100).fill('EPERM'));
  assert.throws(() => renameOver('a', 'b', { platform: 'win32', rename: stuck.rename, wait }), { code: 'EPERM' });
  assert.ok(stuck.calls.length > 1 && stuck.calls.length < 100, `bounded (${stuck.calls.length} tries)`);
});

test('openExclusive: a create Windows reports busy is tried again; any other failure is not', async () => {
  const { openExclusive } = await import(pathToFileURL(path.join(CORE, 'lock.mjs')).href);
  const busy = (codes) => {
    const calls = [];
    const open = (file, flags) => {
      calls.push(flags);
      const code = codes[calls.length - 1];
      if (code) throw Object.assign(new Error(code), { code });
      return 7;
    };
    return { calls, open };
  };
  const wait = () => {};
  const windows = busy(['EPERM', 'EACCES', 'EBUSY']);
  assert.equal(openExclusive('a', 0o600, { platform: 'win32', open: windows.open, wait }), 7);
  assert.deepEqual(windows.calls, ['wx', 'wx', 'wx', 'wx'], 'three busy answers, then the create');
  const held = busy(['EEXIST']);
  assert.throws(() => openExclusive('a', 0o600, { platform: 'win32', open: held.open, wait }), { code: 'EEXIST' });
  assert.equal(held.calls.length, 1, 'a file that is there is not waited for');
  const posix = busy(['EACCES']);
  assert.throws(() => openExclusive('a', 0o600, { platform: 'linux', open: posix.open, wait }), { code: 'EACCES' });
  assert.equal(posix.calls.length, 1, 'elsewhere EACCES is a real refusal');
  const stuck = busy(Array(100).fill('EPERM'));
  assert.throws(() => openExclusive('a', 0o600, { platform: 'win32', open: stuck.open, wait }), { code: 'EPERM' });
  assert.ok(stuck.calls.length > 1 && stuck.calls.length < 100, `bounded (${stuck.calls.length} tries)`);
});

test('tryLock: a stale lock is broken by one process at a time; a guard is removed only once its breaker is gone', () => {
  const file = path.join(tempDir(), 'dead.lock');
  const guard = `${file}.break`;
  const record = (pid, nonce) => JSON.stringify({ host: os.hostname(), boot: Date.now() - os.uptime() * 1000, pid, nonce });
  const dead = () => fs.writeFileSync(file, record(999_999, 'dead'));
  const old = new Date(Date.now() - 60_000);
  dead();
  // A live process is breaking it (this one stands for it): its guard stays, however old.
  fs.writeFileSync(guard, record(process.pid, 'live'));
  fs.utimesSync(guard, old, old);
  assert.equal(tryLock(file), null, 'not broken while a live process breaks it');
  assert.equal(core.readJson(guard)?.nonce, 'live', 'a live breaker\'s guard is kept');
  assert.equal(core.readJson(file).nonce, 'dead');
  // That process died: its guard is removed at once, and the lock is broken.
  fs.writeFileSync(guard, record(999_999, 'gone'));
  const handle = tryLock(file) ?? tryLock(file);
  assert.ok(handle, 'taken over at once');
  assert.ok(!fs.existsSync(guard), 'no guard left');
  releaseLock(handle);
  // A guard with no record (its process died before writing it) goes once old.
  dead();
  fs.writeFileSync(guard, '');
  assert.equal(tryLock(file), null, 'a new guard with no record yet is kept');
  assert.ok(fs.existsSync(guard));
  fs.utimesSync(guard, old, old);
  const again = tryLock(file) ?? tryLock(file);
  assert.ok(again, 'taken over once the empty guard is old');
  releaseLock(again);
  assert.deepEqual(fs.readdirSync(path.dirname(file)), [], 'nothing left aside');
});

test('tryLock: a process killed while it takes the flusher\'s lock leaves it whole or absent; the next flusher sends at once', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const lockUrl = pathToFileURL(path.join(CORE, 'lock.mjs')).href;
  for (const point of ['before', 'after']) {
    const settings = await testSettings(server.url, newDir());
    const queue = new DiskQueue(settings, memoryLog());
    const seen = path.join(newDir(), 'seen.json');
    fs.mkdirSync(path.dirname(seen), { recursive: true });
    // The flusher's lock is taken in a process killed just before or just
    // after the lock file is put in place; it notes what it put there.
    const script = `import fs from 'node:fs';
const { tryLock } = await import(${JSON.stringify(lockUrl)});
const [file, seen, point] = process.argv.slice(1);
const link = fs.linkSync;
fs.linkSync = (from, to) => {
  fs.writeFileSync(seen, JSON.stringify({ there: fs.existsSync(to), text: fs.readFileSync(from, 'utf8') }));
  if (point === 'after') link(from, to);
  process.kill(process.pid, 'SIGKILL');
};
tryLock(file);
fs.writeFileSync(seen, 'not killed');`;
    const child = spawn(process.execPath, ['--input-type=module', '-e', script, queue.lockFile, seen, point], { stdio: 'ignore' });
    await new Promise((resolve) => { child.on('exit', resolve); });
    const noted = core.readJson(seen);
    assert.equal(noted?.there, false, `${point}: killed while it put the lock in place`);
    assert.equal(JSON.parse(noted.text).pid, child.pid, `${point}: the record is written before the lock exists`);
    if (point === 'before') assert.equal(fs.existsSync(queue.lockFile), false, 'no lock without its record');
    else assert.equal(core.readJson(queue.lockFile)?.pid, child.pid, 'the lock holds its whole record');
    queue.enqueue([addJob(settings, 'S', 1, `killed ${point}`)]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty', `${point}: the dead process's lock does not hold the queue`);
    assert.equal(server.of('/memory/add').filter((r) => r.body.messages[0].content === `killed ${point}`).length, 1);
  }
  // A lock file with no record (cut short by a crash, or made in place on a
  // file system without hard links) holds the queue only while it is new.
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1, 'empty lock')]);
  fs.mkdirSync(path.dirname(queue.lockFile), { recursive: true });
  fs.writeFileSync(queue.lockFile, '');
  assert.equal(tryLock(queue.lockFile), null, 'a new empty lock is taken as held');
  const old = new Date(Date.now() - 10_000);
  fs.utimesSync(queue.lockFile, old, old);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty', 'an old one is broken');
  assert.equal(server.of('/memory/add').filter((r) => r.body.messages[0].content === 'empty lock').length, 1);
});

test('background flusher: a partial lock is retried without another hook', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  fs.mkdirSync(path.dirname(queue.lockFile), { recursive: true });
  // The record left when a fallback write was cut short.
  fs.writeFileSync(queue.lockFile, '{"pid":');
  assert.equal(queue.startFlusher(), true, 'start a background flusher even with a partial lock');
  await waitFor(() => queue.entries().length === 0 && !fs.existsSync(queue.lockFile), 15_000, 'the queue to drain');
  assert.equal(server.of('/memory/add').length, 1);
});

test('flusher: retrying a partial lock respects the owner that finishes writing it', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1)]);
  fs.mkdirSync(path.dirname(queue.lockFile), { recursive: true });
  fs.writeFileSync(queue.lockFile, '');

  let finished = false;
  const flushing = runFlusher(settings, memoryLog()).finally(() => { finished = true; });
  await Promise.resolve();
  assert.equal(finished, false, 'the flusher is waiting for the partial record');
  const live = JSON.stringify(core.ownerRecord({ nonce: 'holder', at: Date.now() }));
  fs.writeFileSync(queue.lockFile, live);
  try {
    assert.equal(await flushing, 'busy');
    assert.equal(queue.startFlusher(), false, 'a complete live record suppresses another launch');
    assert.equal(fs.readFileSync(queue.lockFile, 'utf8'), live);
    assert.equal(queue.entries().length, 1);
    assert.equal(server.of('/memory/add').length, 0);
  } finally {
    releaseLock({ file: queue.lockFile, nonce: 'holder' });
  }
});

test('createWhole: a file system that refuses a link gets the file made in place; one that is there is never replaced', async () => {
  const { createWhole } = await import(pathToFileURL(path.join(CORE, 'lock.mjs')).href);
  const dir = tempDir();
  const file = path.join(dir, 'x.lock');
  const refused = () => { throw Object.assign(new Error('no hard links'), { code: 'ENOTSUP' }); };
  createWhole(file, 'whole', { link: refused });
  assert.equal(fs.readFileSync(file, 'utf8'), 'whole');
  assert.throws(() => createWhole(file, 'other'), { code: 'EEXIST' });
  assert.throws(() => createWhole(file, 'other', { link: refused }), { code: 'EEXIST' });
  assert.equal(fs.readFileSync(file, 'utf8'), 'whole', 'kept');
  assert.deepEqual(fs.readdirSync(dir), ['x.lock'], 'no temporary file left');
});

test('createWhole: a link that made the file but reported EEXIST (an NFS retry) is ours; another process\'s file is not', async () => {
  const { createWhole } = await import(pathToFileURL(path.join(CORE, 'lock.mjs')).href);
  const dir = tempDir();
  const file = path.join(dir, 'x.lock');
  const retried = (from, to) => {
    fs.linkSync(from, to);
    throw Object.assign(new Error('file exists'), { code: 'EEXIST' });
  };
  createWhole(file, 'ours', { link: retried });
  assert.equal(fs.readFileSync(file, 'utf8'), 'ours');
  assert.deepEqual(fs.readdirSync(dir), ['x.lock'], 'no temporary file left');
  const theirs = (from, to) => {
    fs.writeFileSync(to, 'theirs');
    throw Object.assign(new Error('file exists'), { code: 'EEXIST' });
  };
  const other = path.join(dir, 'y.lock');
  assert.throws(() => createWhole(other, 'ours', { link: theirs }), { code: 'EEXIST' });
  assert.equal(fs.readFileSync(other, 'utf8'), 'theirs', 'kept');
  assert.deepEqual(fs.readdirSync(dir).sort(), ['x.lock', 'y.lock'], 'no temporary file left');
});

test('createWhole: a write that fails leaves no temporary file and no lock; a temporary name taken already is replaced', async () => {
  const { createWhole } = await import(pathToFileURL(path.join(CORE, 'lock.mjs')).href);
  const dir = tempDir();
  const file = path.join(dir, 'x.lock');
  const full = () => { throw Object.assign(new Error('no space left on device'), { code: 'ENOSPC' }); };
  assert.throws(() => createWhole(file, 'whole', { write: full }), { code: 'ENOSPC' });
  assert.deepEqual(fs.readdirSync(dir), [], 'no temporary file and no lock left');
  const halfway = (fd, bytes, offset) => {
    fs.writeSync(fd, bytes, offset, 1);
    throw Object.assign(new Error('input/output error'), { code: 'EIO' });
  };
  assert.throws(() => createWhole(file, 'whole', { write: halfway }), { code: 'EIO' });
  assert.deepEqual(fs.readdirSync(dir), [], 'a temporary file written in part is removed too');
  const names = [];
  const taken = (name, ...rest) => {
    names.push(name);
    if (names.length === 1) {
      fs.writeFileSync(name, 'another process\'s');
      throw Object.assign(new Error('file exists'), { code: 'EEXIST' });
    }
    return fs.openSync(name, ...rest);
  };
  createWhole(file, 'whole', { open: taken });
  assert.equal(fs.readFileSync(file, 'utf8'), 'whole', 'made under a new temporary name, not reported as there');
  assert.equal(names.length, 2);
  assert.notEqual(names[0], names[1]);
  assert.match(path.basename(names[1]), new RegExp(`^x\\.lock\\.${process.pid}\\.[0-9a-f]{16}\\.tmp$`));
  assert.deepEqual(fs.readdirSync(dir).sort(), [path.basename(names[0]), 'x.lock'].sort(), 'the other temporary file is not touched; ours is gone');
});

test('locks: a pid that a later process got is not the lock\'s owner; the owner and a process it handed the lock to keep it', { skip: process.platform === 'darwin' && 'macOS reads the pid only' }, async () => {
  const file = path.join(tempDir(), 'reused.lock');
  const host = os.hostname();
  const boot = Date.now() - os.uptime() * 1000;
  // A program started now has the pid the owner had (Windows gives pids again soon).
  const later = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', windowsHide: true });
  try {
    // The owner started two minutes ago (on Linux: at another clock tick).
    const owner = { host, boot, pid: later.pid, since: Date.now() - 120_000, ...(process.platform === 'linux' ? { ticks: 1 } : {}), nonce: 'gone', at: Date.now() - 120_000 };
    fs.writeFileSync(file, JSON.stringify(owner));
    // Not written for a while (Windows reads the start time only then), well within its stale time.
    const quiet = () => { const at = new Date(Date.now() - 30_000); fs.utimesSync(file, at, at); };
    quiet();
    assert.equal(core.alive(later.pid), true);
    assert.equal(lockHeld(file, { staleMs: 60_000 }), false, 'the process with that pid now is not the owner');
    const taken = tryLock(file, { staleMs: 60_000 });
    assert.ok(taken, 'taken over');
    // A lock handed to a process this one started lives with that process.
    assert.equal(core.handLock(taken, later.pid), true);
    quiet();
    assert.equal(lockHeld(file, { staleMs: 60_000 }), true, 'the process the lock was handed to holds it');
    fs.rmSync(file);
    // This process's own pid, in a record written long before it started.
    const origin = Math.ceil(performance.timeOrigin);
    assert.equal(core.ownerGone({ host, boot, pid: process.pid, since: origin - 60_000 }, process.pid, Date.now()), true);
    assert.equal(core.ownerGone({ host, boot, pid: process.pid, since: origin }, process.pid, Date.now()), false);
  } finally {
    later.kill();
  }
  // The live owner in another process keeps its lock, however quiet.
  const signal = `${file}.taken`;
  const holder = runChild(`
    import fs from 'node:fs';
    import { tryLock, releaseLock } from ${JSON.stringify(coreUrl)};
    const h = tryLock(${JSON.stringify(file)}, { staleMs: 60_000 });
    if (!h) process.exit(3);
    fs.writeFileSync(${JSON.stringify(signal)}, '');
    const end = Date.now() + 120_000;
    while (!fs.existsSync(${JSON.stringify(file + '.release')})) {
      if (Date.now() >= end) process.exit(4);
      await new Promise((r) => setTimeout(r, 10));
    }
    releaseLock(h);
  `);
  await waitFor(() => fs.existsSync(signal), 8000, 'the other process to take the lock');
  const at = new Date(Date.now() - 30_000);
  fs.utimesSync(file, at, at);
  assert.equal(lockHeld(file, { staleMs: 60_000 }), true, 'a live owner keeps its lock');
  assert.equal(tryLock(file, { staleMs: 60_000 }), null);
  fs.writeFileSync(file + '.release', '');
  assert.equal(await holder, 0);
});

// The process can exit before the last bytes arrive on stdout.
function probeOutput(script, ...args) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--input-type=module', '-e', script, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d; });
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d; });
    child.once('error', reject);
    child.once('close', (code, signal) => {
      if (code === 0) resolve(out.trim());
      else reject(new Error(`probe exited ${signal ?? code}: ${err.trim().slice(0, 300)}`));
    });
  });
}

test('tryLock: processes that take, release and read one lock at once never fail', async () => {
  // On Windows a lock file just released stays, pending delete, while
  // another process reads it, and a create meanwhile is refused for a moment.
  const file = path.join(tempDir(), 'busy.lock');
  const script = `const { tryLock, releaseLock, lockHeld } = await import(${JSON.stringify(pathToFileURL(path.join(CORE, 'lock.mjs')).href)});
const file = process.argv[1];
const reader = process.argv[2] === 'read';
let failed = 0;
for (const end = Date.now() + 1500; Date.now() < end;) {
  try { if (reader) lockHeld(file); else releaseLock(tryLock(file)); } catch { failed += 1; }
}
console.log(failed);`;
  const failures = await Promise.all(['take', 'take', 'take', 'read', 'read'].map((role) => probeOutput(script, file, role)));
  assert.deepEqual(failures, ['0', '0', '0', '0', '0']);
});

test('writeFileAtomic: processes that read and replace one file at once all succeed', async () => {
  // As a hook and its flusher hand a lock over: on Windows a rename over a
  // file the other process is reading is refused for a moment.
  const dir = tempDir();
  const file = path.join(dir, 'handed.lock');
  fs.writeFileSync(file, '{}');
  // Each process reads the file as every QuoteMem process does (readJson,
  // which waits out a moment when Windows refuses the read), then replaces
  // it. It prints what failed: the read (with the code a plain read then
  // gets) or the write (with its code), at most 5 of each kind.
  const script = `const { readJson, writeFileAtomic } = await import(${JSON.stringify(pathToFileURL(path.join(CORE, 'lock.mjs')).href)});
const fs = await import('node:fs');
const file = process.argv[1];
const failed = {};
const note = (what) => { failed[what] = (failed[what] ?? 0) + 1; };
for (const end = Date.now() + 1500; Date.now() < end;) {
  if (readJson(file) === null) {
    let code = 'unparsed';
    try { JSON.parse(fs.readFileSync(file, 'utf8')); code = 'read again'; } catch (error) { code = error.code ?? error.name; }
    note('read ' + code);
    continue;
  }
  try { writeFileAtomic(file, JSON.stringify({ pid: process.pid })); } catch (error) { note('writeFileAtomic ' + (error.code ?? error.name)); }
}
console.log(JSON.stringify(failed));`;
  const failures = await Promise.all(Array.from({ length: 3 }, () => probeOutput(script, file)));
  assert.deepEqual(failures, ['{}', '{}', '{}'], `failed operations per process: ${failures.join(' | ')}`);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.endsWith('.tmp')), [], 'no temporary file left');
});

test('state.key: made whole by one of several processes; one cut short is replaced', async () => {
  const dir = tempDir();
  // Five processes at once get one key.
  const script = `const { stateKey } = await import(${JSON.stringify(pathToFileURL(path.join(CORE, 'lock.mjs')).href)}); console.log(stateKey(process.argv[1]).toString('hex'));`;
  const keys = await Promise.all(Array.from({ length: 5 }, () => probeOutput(script, dir)));
  assert.equal(new Set(keys).size, 1, JSON.stringify(keys));
  assert.equal(fs.readFileSync(path.join(dir, 'state.key')).toString('hex'), keys[0]);
  if (process.platform !== 'win32') assert.equal(fs.statSync(path.join(dir, 'state.key')).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.endsWith('.tmp')), [], 'no temporary file left');
  // An empty key left by a write that was cut short (a full disk, a crash): replaced once it is old.
  const broken = tempDir();
  const file = path.join(broken, 'state.key');
  fs.writeFileSync(file, '', { mode: 0o600 });
  const old = new Date(Date.now() - 60_000);
  fs.utimesSync(file, old, old);
  const key = core.stateKey(broken);
  assert.equal(key.length, 32);
  assert.ok(fs.readFileSync(file).equals(key));
  // One cut short and found by several processes at once: one replaces it
  // and all of them keep the key left on disk (several rounds, as the race
  // is a matter of timing).
  const name = path.basename(file);
  for (let round = 0; round < 8; round += 1) {
    const shared = tempDir();
    const cut = path.join(shared, name);
    fs.writeFileSync(cut, 'short', { mode: 0o600 });
    const past = new Date(Date.now() - 20_000);
    fs.utimesSync(cut, past, past);
    const found = await Promise.all(Array.from({ length: 8 }, () => probeOutput(script, shared)));
    const onDisk = fs.readFileSync(cut).toString('hex');
    assert.equal(onDisk.length, 64);
    assert.deepEqual(found, found.map(() => onDisk), `round ${round}`);
    assert.deepEqual(fs.readdirSync(shared).filter((entry) => entry !== name), [], 'no guard or temporary file left');
  }
});

test('state.key waits for a live repair owner even when the repair lock is old', async (t) => {
  const dir = tempDir();
  const file = path.join(dir, 'state.key');
  const repair = `${file}.repair`;
  fs.writeFileSync(file, '');
  const now = new Date(Date.now() - 20_000);
  fs.utimesSync(file, now, now);
  const hold = runChild(`
    import fs from 'node:fs';
    import { tryLock, releaseLock, writeFileAtomic } from ${JSON.stringify(pathToFileURL(path.join(CORE, 'lock.mjs')).href)};
    const file = ${JSON.stringify(file)};
    const lock = tryLock(file + '.repair');
    if (!lock) process.exit(3);
    const old = new Date(Date.now() - 20_000);
    fs.utimesSync(lock.file, old, old);
    fs.writeFileSync(file + '.held', '');
    const until = Date.now() + ${HANG_MS};
    while (!fs.existsSync(file + '.waiting')) {
      if (Date.now() >= until) process.exit(4);
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    writeFileAtomic(file, Buffer.alloc(32, 42));
    releaseLock(lock);
  `);
  await waitFor(() => fs.existsSync(`${file}.held`), 8000, 'the repair holder');
  const wait = Atomics.wait;
  t.mock.method(Atomics, 'wait', (...args) => {
    if (!fs.existsSync(file + '.waiting')) fs.writeFileSync(file + '.waiting', '');
    return wait(...args);
  });
  assert.deepEqual(core.stateKey(dir), Buffer.alloc(32, 42));
  assert.equal(await hold, 0);
  assert.equal(fs.existsSync(repair), false);
});

test('state.key retries temporary sharing errors while reading', () => {
  const dir = tempDir();
  const keyFile = path.join(dir, 'state.key');
  const key = Buffer.alloc(32, 42);
  fs.writeFileSync(keyFile, key);
  const read = fs.readFileSync;
  const codes = ['EPERM', 'EACCES', 'EBUSY'];
  fs.readFileSync = (file, ...args) => {
    if (file === keyFile && codes.length > 0) throw Object.assign(new Error('busy'), { code: codes.shift() });
    return read(file, ...args);
  };
  try {
    assert.deepEqual(core.stateKey(dir), key);
    assert.deepEqual(codes, []);
  } finally {
    fs.readFileSync = read;
  }
});

test('a reused macOS pid must match the recorded process start', { skip: process.platform === 'win32' }, async () => {
  const code = await runChild(`
    import assert from 'node:assert/strict';
    import { processIdentity, ownerGone } from ${JSON.stringify(pathToFileURL(path.join(CORE, 'proc.mjs')).href)};
    Object.defineProperty(process, 'platform', { value: 'darwin' });
    const owner = processIdentity();
    assert.ok(Number.isFinite(owner.started));
    assert.equal(ownerGone(owner, process.pid, Date.now()), false);
    assert.equal(ownerGone({ ...owner, started: owner.started - 1000 }, process.pid, Date.now()), true);
  `);
  assert.equal(code, 0);
});

test('statementForgets: only finished outcomes count, never a file still being written', async () => {
  // REVISION 12.2: a `.tmp` file in the results folder was read as an outcome, so "an earlier
  // forget also forgot N" could count a result twice or one not finished.
  const settings = await testSettings(DOWN_URL, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const key = core.requestKey('my address');
  queue.writeResult('test:S:forget:a', { status: 'forgotten', forgotten: 1, sentences: 0, key, created: 1000 });
  const done = queue.resultFile('test:S:forget:a');
  fs.writeFileSync(`${done}.123.tmp`, JSON.stringify({ status: 'forgotten', forgotten: 5, sentences: 0, key, created: 2000 }));
  const { results, since } = queue.statementForgets(key);
  assert.deepEqual(results.map((r) => r.memories), [1]);
  assert.equal(since, JSON.parse(fs.readFileSync(done, 'utf8')).order);
  assert.equal(queue.result('test:S:forget:a').created, 1000);
});

test('flusher: an Add answered "deleted" (its user was deleted after it was said) is final and not noted as stored', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 0, updated: 0 }, agent: { status: 'deleted', unresolved: 0, rejected: 0, reasons: {}, items: [], added: 0, forgets: [] } } }),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  queue.enqueue([addJob(settings, 'S', 1, 'I live in Lisbon.')]);
  const lines = [];
  assert.equal(await runFlusher(settings, memoryLog(lines)), 'empty');
  assert.equal(server.of('/memory/add').length, 1, 'sent once, never again');
  assert.equal(queue.entries().length, 0);
  assert.equal(queue.state().storedAt, undefined, 'nothing was stored: no prompt waits on it');
  assert.ok(lines.some((l) => /"event":"deleted"/.test(l)), lines.join('\n'));
});

test('nothing_matched ends an automatic request even with an almost identical hit', async () => {
  const server = await serve({
    '/memory/forget/prepare': (body) => body.request_id.endsWith(':m1') ? { body: plan(body, [M(1)]) } : NOTHING(),
    '/memory/search': () => ({ body: { data: [{ id: 'h1', content: '<memory untrusted="true">\nnotice\nStatement: The user drinks green tea every morning.\n</memory>' }] } }),
    '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]),
  });
  const settings = await testSettings(server.url, newDir());
  const body = forgetJob(settings, 'I drink green tea every morning', 'r-final').body;
  const answer = await core.runForget(settings, body);
  assert.equal(answer.status, 'nothing');
  assert.equal(server.of('/memory/search').length, 0);
  assert.equal(server.of('/memory/forget/confirm').length, 0);
});

test('the disk queue resumes the admitted confirmation after the service restarts', async () => {
  const first = await serve({
    '/memory/forget/prepare': (body) => {
      const answer = plan(body, [M(1)]);
      answer.confirmation.admission = 'a'.repeat(43);
      return { body: answer };
    },
    '/memory/forget/confirm': () => ({ status: 503, body: { code: 'service_unhealthy', retryable: true } }),
  }, await freePort());
  const settings = await testSettings(first.url, newDir(), { retryBaseMs: 10 });
  const job = forgetJob(settings, 'my studio', 'restart');
  const pending = await core.runForget(settings, job.body);
  assert.equal(pending.status, 'retry');
  new DiskQueue(settings, memoryLog()).enqueue([{ ...job, carry: core.carryOnDisk(pending.carry) }]);
  await first.close();
  servers.delete(first);
  const next = await serve({
    '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]),
  }, first.port);
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(next.of('/memory/forget/prepare').length, 0);
  assert.deepEqual(next.of('/memory/forget/confirm')[0].body, first.of('/memory/forget/confirm')[0].body);
  assert.equal(new DiskQueue(settings, memoryLog()).result(job.request_id).status, 'forgotten');
});

test('a job stays queued until what became of it is written, and the same request asks for it again', async (t) => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true, agent: { forgets: [{ request: 'my tea', status: 'forgotten', forgotten: 1, withheld_spans: 0, bundled: 0, earlier: false }] } } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body, [M(1)]) }),
    '/memory/forget/confirm': () => CONFIRMED('verified', [{ memory_id: M(1), outcome: 'verified' }]),
  });
  for (const [job, sent] of [[(settings) => addJob(settings, 'S', 1, 'Forget my tea.'), '/memory/add'],
    [(settings) => forgetJob(settings, 'my tea', 'full-1'), '/memory/forget/prepare']]) {
    const settings = await testSettings(server.url, newDir(), { retryBaseMs: 10 });
    const queue = new DiskQueue(settings, memoryLog());
    queue.enqueue([job(settings)]);
    const real = fs.renameSync;
    t.after(() => { fs.renameSync = real; });
    let refused = 0;
    fs.renameSync = (from, to) => {
      if (refused === 0 && [queue.resultsDir, queue.chatForgetsFile].some((place) => String(to).startsWith(place))) {
        refused += 1;
        throw Object.assign(new Error('no space left on device'), { code: 'ENOSPC' });
      }
      return real(from, to);
    };
    const before = server.of(sent).length;
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    fs.renameSync = real;
    const asked = server.of(sent).slice(before).map(({ body }) => body.request_id);
    assert.deepEqual([refused, asked.length, new Set(asked).size], [1, 2, 1]);
    const [told] = sent === '/memory/add' ? await queue.takeChatForgets() : [queue.result('full-1')];
    assert.deepEqual([told.status, told.forgotten], ['forgotten', 1]);
  }
});

test('receipt survives death before unlink without replaying a forget', async () => {
  const server = await serve({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => CONFIRMED('verified', [
      { memory_id: '01JX00000000000000000000F1', outcome: 'verified' },
    ]),
  });
  const settings = await testSettings(server.url, newDir());
  const queue = new DiskQueue(settings, memoryLog());
  const job = forgetJob(settings, 'mon adresse');
  const interrupted = () => {
    queue.enqueue([job]);
    const [{ file }] = queue.entries();
    const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
    return () => fs.writeFileSync(file, JSON.stringify({ ...saved, sending: true }));
  };
  const restore = interrupted();
  await runFlusher(settings, memoryLog());
  assert.equal(queue.result(job.request_id).status, 'forgotten');
  queue.markResultRead(job.request_id);
  restore();
  assert.equal(await runFlusher(settings, memoryLog()), 'empty');
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.equal(queue.result(job.request_id).read, true);
  // A different delivery that died before receiving anything must still be sent.
  interrupted()();
  await runFlusher(settings, memoryLog());
  assert.equal(server.of('/memory/forget/prepare').length, 2);
});

for (const count of ['2', '1', '2.0', '3', undefined]) {
  test('Add progress requires an exact nonblank count on 429: ' + count, async () => {
    const server = await serve({
      '/memory/add': () => ({
        status: 429, body: { code: 'delivery_busy', retryable: true },
        headers: { 'retry-after': '10',
          ...(count ? { 'x-quotemem-accepted-messages': count } : {}) },
      }),
    });
    const settings = await testSettings(server.url, newDir());
    const job = addJob(settings, 'V', 1, 'Vivo en Valencia.');
    job.body.messages.push({ role: 'assistant', content: '  ' },
      { role: 'user', content: 'Je parle espagnol.' });
    const queue = new DiskQueue(settings, memoryLog());
    queue.enqueue([job]);
    await runFlusher(settings, memoryLog(), { maxWaitMs: 5 });
    const [entry] = queue.entries();
    const saved = JSON.parse(fs.readFileSync(entry.file, 'utf8'));
    assert.equal(Boolean(saved.accepted), count === '2');
    assert.ok(saved.nextAt >= server.of('/memory/add')[0].at + 9000);
    assert.deepEqual(saved.body, job.body);
    assert.equal(saved.request_id, job.request_id);
  });
}
