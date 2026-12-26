// Delivery after the service or the plugin that captured a turn has stopped.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { cmdStart } from '../../cli/open.mjs';
import { appendPluginReport, cmdStatus } from '../../cli/service.mjs';
import {
  DiskQueue, HookMemory, buildJobs, forgetReadBody, listStateFolder, noteSecrets, resolveSettings,
  runFlusher, settleLaunches,
} from '../index.mjs';
import { TOKEN, WINDOWS_ENV, memoryLog, stubServer, tempDir, waitFor } from './helpers.mjs';

async function fixture(t) {
  const root = tempDir('qm-delivery-');
  const server = await stubServer({
    '/agent/ready': () => ({ body: { ready: true } }),
    '/agent/status': () => ({ body: { service: 'quotemem', phase: 'serving' } }),
    '/memory/add': () => ({ body: { success: true } }),
  });
  t.after(() => server.close());
  const env = {
    ...WINDOWS_ENV, HOME: root, USERPROFILE: root, PATH: process.env.PATH,
    QUOTEMEM_AUTOSTART: '0', QUOTEMEM_DATA_DIR: path.join(root, 'store'),
    QUOTEMEM_URL: server.url, QUOTEMEM_USER_ID: 'user',
    QUOTEMEM_STATE_DIR: path.join(root, 'plugin'),
  };
  const settings = (extra = {}) => resolveSettings({}, { ...env, ...extra });
  const put = (dir, value) => {
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, 'token'), value, { mode: 0o600 });
  };
  put(env.QUOTEMEM_DATA_DIR, TOKEN);
  const queue = (s) => new DiskQueue(s, memoryLog());
  const job = (s) => buildJobs(s, 'one', 1, 1, [
    { role: 'user', content: 'A blue teapot.', timestamp: Date.now() },
  ])[0];
  return { root, env, server, settings, queue, job, put };
}

test('a store follows its token file across ports and token changes', async (t) => {
  const { env, server, settings, queue, job, put } = await fixture(t);
  put(env.QUOTEMEM_DATA_DIR, 'earlier');
  const old = settings({
    QUOTEMEM_URL: 'http://127.0.0.1:2',
    QUOTEMEM_TOKEN_FILE: path.join(env.QUOTEMEM_DATA_DIR, 'token'),
  });
  const before = queue(old);
  const sent = job(old);
  before.enqueue([{ ...sent, accepted: true }]);
  before.setState({ pausedUntil: Date.now() + 600_000, refused: before.credential });
  noteSecrets(old, 'kept');
  put(env.QUOTEMEM_DATA_DIR, TOKEN);
  const current = settings();
  assert.equal(await runFlusher(current, memoryLog()), 'empty');
  assert.deepEqual(server.of('/memory/add').map(r => r.body.request_id), [sent.request_id]);
  assert.equal(before.entries().length, 0);
  assert.equal(queue(current).owner, before.owner);
});

for (const named of [false, true]) {
  const part = named ? 'token file' : 'data folder';
  test(`Windows delivery follows a change of case in the ${part} across ports`, async (t) => {
    const { env, server, settings, queue, job } = await fixture(t);
    const data = env.QUOTEMEM_DATA_DIR;
    const alias = named ? path.join(data, 'TOKEN') : path.join(path.dirname(data), 'STORE');
    if (process.platform !== 'win32') {
      // Simulate a second spelling that opens the same file on a case-sensitive volume.
      if (!fs.existsSync(alias)) fs.symlinkSync(named ? 'token' : 'store', alias);
      const platform = Object.getOwnPropertyDescriptor(process, 'platform');
      Object.defineProperty(process, 'platform', { value: 'win32' });
      t.after(() => Object.defineProperty(process, 'platform', platform));
    }
    const old = settings({
      QUOTEMEM_URL: 'http://127.0.0.1:2',
      [named ? 'QUOTEMEM_TOKEN_FILE' : 'QUOTEMEM_DATA_DIR']: alias,
    });
    const before = queue(old);
    const sent = job(old);
    before.enqueue([sent]);
    assert.equal(await runFlusher(settings(), memoryLog()), 'empty');
    assert.deepEqual(server.of('/memory/add').map(r => r.body.request_id), [sent.request_id]);
    assert.equal(before.entries().length, 0);
  });
}

test('a new data folder at the same address cannot read or send the earlier store', async (t) => {
  const { root, settings, queue, job, put, server } = await fixture(t);
  const old = settings();
  queue(old).enqueue([job(old)]);
  const second = path.join(root, 'second');
  put(second, TOKEN);
  const next = settings({ QUOTEMEM_DATA_DIR: second });
  assert.equal(await runFlusher(next, memoryLog()), 'foreign');
  assert.equal(server.of('/memory/add').length, 0);
  assert.equal(queue(old).entries().length, 1);
});

test('another host wakes a removed host once, with the original user scope', async (t) => {
  const { root, env, settings, queue, job, server } = await fixture(t);
  const old = { ...settings(), userScope: 'separate' };
  const before = queue(old);
  listStateFolder(env, old.stateDir);
  before.enqueue([job(old)]);
  const other = settings({ QUOTEMEM_STATE_DIR: path.join(root, 'other') });
  const hook = new HookMemory({ settings: other, log: memoryLog(), env, host: 'test' });
  hook.flush();
  hook.flush();
  await settleLaunches(3000);
  await waitFor(() => before.entries().length === 0 && !before.flusherRunning(), 4000, 'save');
  const adds = server.of('/memory/add');
  assert.equal(adds.length, 1);
  assert.equal(adds[0].headers['x-quotemem-user-scope'], 'separate');
});

test('a resumed forget keeps the original user scope and age limit after the read', async (t) => {
  const { root, env, server, settings } = await fixture(t);
  server.handlers['/memory/forget/read'] = () => ({ body: {
    schema_version: 1, status: 'yes', unsettled: false,
    requests: [{ statement: 'old locker', request_key: 'locker' }],
  } });
  server.handlers['/memory/forget/prepare'] = () => ({
    status: 429, headers: { 'retry-after': '300' },
    body: { code: 'delivery_busy', retryable: true },
  });
  const old = settings({ QUOTEMEM_USER_ID: 'channel:alice', QUOTEMEM_CAPTURE_MAX_AGE_MS: '60000' });
  const log = memoryLog();
  listStateFolder(env, old.stateDir);
  const first = new HookMemory({ settings: old, env, log, host: 'first' });
  const body = forgetReadBody(old, 'first:S', 't1', 'Please forget my old locker.');
  first.queue.enqueue(first.readJobs([{ id: 'read-locker', body, saidAt: Date.now() }]));

  const next = {
    ...settings({ QUOTEMEM_USER_ID: old.userId }), userScope: 'separate',
    stateDir: path.join(root, 'next'), flusherMaxWaitMs: 0,
  };
  new HookMemory({ settings: next, env, log, host: 'second' }).flush();
  await settleLaunches(3000);
  const prepares = () => server.of('/memory/forget/prepare');
  await waitFor(() => prepares().length && !first.queue.flusherRunning(), 4000, 'busy prepare');
  const [{ file }] = first.queue.entries();
  const waiting = JSON.parse(fs.readFileSync(file));
  const scopes = server.requests.filter(r => r.route.startsWith('/memory/forget/'))
    .map(r => r.headers['x-quotemem-user-scope']);
  assert.deepEqual({ scopes, limit: waiting.maxAgeMs }, {
    scopes: [undefined, undefined], limit: old.captureMaxAgeMs,
  });
});

test('a report distinguishes a torn write, a waiting receipt and an unmatched store', async (t) => {
  const { root, env, settings, queue, job, put } = await fixture(t);
  const old = settings();
  listStateFolder(env, old.stateDir);
  const before = queue(old);
  before.enqueue([{ ...job(old), accepted: true }]);
  const [{ file }] = before.entries();
  fs.writeFileSync(file + '.12345678.tmp', '{"body":');
  fs.writeFileSync(file + '.json', '{"body":');
  const second = path.join(root, 'second');
  put(second, TOKEN);
  const report = path.join(root, 'report.txt');
  fs.writeFileSync(report, '');
  appendPluginReport(report, { ...env, QUOTEMEM_DATA_DIR: second });
  const text = fs.readFileSync(report, 'utf8');
  assert.match(text, /unfinished write/);
  assert.match(text, /unreadable/);
  assert.match(text, /receipt/);
  assert.match(text, /another store/);
  assert.ok(!text.includes(root) && !text.includes(TOKEN) && !text.includes('teapot'));
});

test('an independent credential never inherits the waiting jobs of another sender', async (t) => {
  const { env, root, server, settings, queue, job } = await fixture(t);
  const old = settings({ QUOTEMEM_TOKEN: 'independent', QUOTEMEM_DATA_DIR: '' });
  queue(old).enqueue([job(old)]);
  const changed = { ...env, QUOTEMEM_DATA_DIR: '', QUOTEMEM_TOKEN: TOKEN };
  const report = path.join(root, 'report.txt');
  fs.writeFileSync(report, '');
  appendPluginReport(report, changed);
  assert.equal(await runFlusher(settings(changed), memoryLog()), 'foreign');
  assert.match(fs.readFileSync(report, 'utf8'), /original credential/);
  assert.equal(server.of('/memory/add').length, 0);
});

test('on waking, a sender checks its store for the new listener', async (t) => {
  if (process.platform === 'win32') return t.skip('the fixture has no listener nonce');
  const { env, server, settings, queue, job, put } = await fixture(t);
  put(env.QUOTEMEM_DATA_DIR, 'earlier');
  const old = settings({ QUOTEMEM_URL: 'http://127.0.0.1:2' });
  old.flusherMaxWaitMs = 0;
  queue(old).enqueue([{ ...job(old), sending: true }]);
  fs.writeFileSync(path.join(env.QUOTEMEM_DATA_DIR, 'service.json'), JSON.stringify({
    format_version: 1, pid: process.pid, url: server.url,
  }), { mode: 0o600 });
  put(env.QUOTEMEM_DATA_DIR, TOKEN);
  assert.equal(await runFlusher(old, memoryLog(), { maxLifetimeMs: 1200 }), 'empty');
  assert.equal(server.of('/memory/add').length, 1);
});

test('status wakes a listed queue after the last host was removed', async (t) => {
  const { env, server, settings, queue, job } = await fixture(t);
  const s = settings();
  const old = queue(s);
  listStateFolder(env, s.stateDir);
  old.enqueue([job(s)]);
  await cmdStatus({ ...env, QUOTEMEM_STATE_DIR: '' }, {
    probe: async () => ({ status: 200 }), release: '1.0.0',
  });
  await waitFor(() => old.entries().length === 0 && !old.flusherRunning(), 4000, 'status');
  assert.equal(server.of('/memory/add').length, 1);
});

test('the report names a reply waiting for its original chat and leaves it there', async (t) => {
  const { root, env, settings, queue } = await fixture(t);
  const q = queue(settings());
  const file = path.join(q.ownerDir, 'forgets.json');
  q.writeResult('one', { status: 'forgotten', forgotten: 1 });
  fs.writeFileSync(file, JSON.stringify({ items: [{ requestId: 'one', at: Date.now() }] }));
  const report = path.join(root, 'report.txt');
  fs.writeFileSync(report, '');
  appendPluginReport(report, env);
  assert.match(fs.readFileSync(report, 'utf8'), /reply waiting for its original chat/);
  assert.ok(!q.result('one').read);
});

test('a successful start resumes jobs without another chat', async (t) => {
  const { root, env, server, settings, queue, job } = await fixture(t);
  const dir = path.join(root, '.quotemem');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'service.env'),
    'QUOTEMEM_DATA_DIR=' + env.QUOTEMEM_DATA_DIR + '\nQUOTEMEM_CHAT_API_KEY=fixture\n',
    { mode: 0o600 });
  const s = settings();
  const old = queue(s);
  listStateFolder(env, s.stateDir);
  old.enqueue([job(s)]);
  assert.equal(await cmdStart({ ...env, QUOTEMEM_AUTOSTART: '1' }, {
    release: '1.0.0', waitMs: 500, autostart: () => assert.fail('already serving'),
  }), 0);
  await waitFor(() => old.entries().length === 0 && !old.flusherRunning(), 4000, 'start');
  assert.equal(server.of('/memory/add').length, 1);
});

test('a running sender cannot follow setup into another data folder', async (t) => {
  const { root, env, server, settings, queue, job, put } = await fixture(t);
  const dir = path.join(root, '.quotemem');
  fs.mkdirSync(dir, { recursive: true });
  const configure = data => fs.writeFileSync(path.join(dir, 'service.env'),
    'QUOTEMEM_DATA_DIR=' + data + '\nQUOTEMEM_CHAT_API_KEY=fixture\n', { mode: 0o600 });
  configure(env.QUOTEMEM_DATA_DIR);
  const old = settings();
  queue(old).enqueue([job(old)]);
  const other = path.join(root, 'second');
  put(other, TOKEN);
  configure(other);
  assert.equal(await runFlusher(old, memoryLog()), 'foreign');
  assert.equal(server.of('/memory/add').length, 0);
  assert.equal(queue(old).entries().length, 1);
});

test('a waiting sender rereads the explicitly named store token after rotation', async (t) => {
  const { env, server, settings, queue, job, put } = await fixture(t);
  put(env.QUOTEMEM_DATA_DIR, 'earlier');
  const old = settings({ QUOTEMEM_TOKEN_FILE: path.join(env.QUOTEMEM_DATA_DIR, 'token') });
  old.flusherMaxWaitMs = 0;
  queue(old).enqueue([job(old)]);
  put(env.QUOTEMEM_DATA_DIR, TOKEN);
  assert.equal(await runFlusher(old, memoryLog(), { maxLifetimeMs: 1200 }), 'empty');
  assert.equal(server.of('/memory/add').length, 1);
});

test('a supplied credential does not join two explicitly named data folders', async (t) => {
  const { root, server, settings, queue, job } = await fixture(t);
  const client = name => settings({
    QUOTEMEM_DATA_DIR: path.join(root, name), QUOTEMEM_TOKEN: TOKEN,
  });
  const old = client('earlier');
  queue(old).enqueue([job(old)]);
  const other = client('later');
  assert.equal(await runFlusher(other, memoryLog()), 'foreign');
  assert.equal(server.of('/memory/add').length, 0);
  assert.equal(await runFlusher(old, memoryLog()), 'empty');
  assert.equal(server.of('/memory/add').length, 1);
});

test('the report separates an address without a store from a refused credential', async (t) => {
  const { root, env, settings, queue, job } = await fixture(t);
  const standalone = settings({ QUOTEMEM_DATA_DIR: '', QUOTEMEM_TOKEN: TOKEN });
  queue(standalone).enqueue([job(standalone)]);
  const current = settings();
  const active = queue(current);
  active.enqueue([job(current)]);
  active.setState({ pausedUntil: Date.now() + 600_000, refused: active.credential });
  const report = path.join(root, 'report.txt');
  fs.writeFileSync(report, '');
  appendPluginReport(report, env);
  const text = fs.readFileSync(report, 'utf8');
  assert.match(text, /only an address.*original sender/);
  assert.match(text, /refused the credential/);
  assert.ok(!text.includes(root) && !text.includes(TOKEN) && !text.includes('teapot'));
});

test('after a port change two hooks tell each waiting outcome once', async (t) => {
  const { env, settings, queue } = await fixture(t);
  const old = queue(settings({ QUOTEMEM_URL: 'http://127.0.0.1:2' }));
  old.writeResult('one', { status: 'forgotten', forgotten: 1 });
  fs.writeFileSync(path.join(old.ownerDir, 'forgets.json'), JSON.stringify({
    items: [{ requestId: 'one', at: Date.now(), session: 'test:A' }],
  }));
  await old.addChatForgets([{ status: 'forgotten', forgotten: 2 }]);
  async function read() {
    const hook = new HookMemory({ settings: settings(), log: memoryLog(), env, host: 'test' });
    const receipts = [];
    await hook.finishedForgets('test:A', null, receipts);
    await hook.chatForgets(false, receipts);
    return receipts.map(item => item.memories);
  }
  const shown = await Promise.all([read(), read()]);
  assert.deepEqual(shown.flat().sort(), [1, 2]);
  assert.deepEqual(await read(), []);
});

test('another host can finish a job listed through a linked state folder', async (t) => {
  const { root, env, server, settings, queue, job } = await fixture(t);
  const old = settings();
  const before = queue(old);
  before.enqueue([job(old)]);
  const link = path.join(root, 'linked');
  fs.symlinkSync(old.stateDir, link, 'junction');
  listStateFolder(env, link);
  const other = { ...env, QUOTEMEM_STATE_DIR: path.join(root, 'other') };
  const hook = new HookMemory({ settings: settings(other), log: memoryLog(), env: other,
    host: 'test' });
  hook.flush();
  await settleLaunches(3000);
  await waitFor(() => before.entries().length === 0 && !before.flusherRunning(), 4000, 'save');
  assert.equal(server.of('/memory/add').length, 1);
});
