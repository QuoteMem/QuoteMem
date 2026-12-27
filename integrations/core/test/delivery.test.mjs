// Delivery after the service or the plugin that captured a turn has stopped.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { cmdStart } from '../../cli/open.mjs';
import { appendPluginReport, cmdStatus } from '../../cli/service.mjs';
import {
  DiskQueue, HookMemory, buildJobs, forgetReadBody, listStateFolder, noteSecrets, resolveSettings,
  recordTurn, runFlusher, settleLaunches,
} from '../index.mjs';
import { storePath } from '../token.mjs';
import {
  TOKEN, WINDOWS_ENV, memoryLog, serviceRead, stubServer, tempDir, waitFor,
} from './helpers.mjs';

async function fixture(t) {
  // Windows may give the temporary folder in its short form (RUNNER~1).
  const root = fs.realpathSync.native(tempDir('qm-delivery-'));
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
      const entry = named ? path.join(data, 'token') : data;
      if (!fs.existsSync(alias)) fs.symlinkSync(entry, alias);
      const lstat = fs.lstatSync;
      t.mock.method(fs, 'lstatSync', (name, opts) => lstat(name === alias ? entry : name, opts));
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

test('Windows uses the disk spelling of local drive and short names for a queue', async (t) => {
  const { root, env, settings, put } = await fixture(t);
  const folder = env.QUOTEMEM_DATA_DIR;
  const actual = fs.realpathSync.native(folder);
  const digest = createHash('sha256').update(actual).digest('hex');
  const platform = Object.getOwnPropertyDescriptor(process, 'platform');
  Object.defineProperty(process, 'platform', { value: 'win32' });
  t.after(() => Object.defineProperty(process, 'platform', platform));
  const aliases = ['STORE~1', 'drive', 'StOrE'].map(name => path.join(root, name));
  for (const alias of aliases) if (!fs.existsSync(alias)) put(alias, TOKEN);
  const native = fs.realpathSync.native;
  t.mock.method(fs.realpathSync, 'native', name => {
    if (aliases.includes(name)) return actual;
    if (aliases.includes(path.dirname(name))) return path.join(actual, path.basename(name));
    return native(name);
  });
  for (const alias of aliases) {
    const current = settings({ QUOTEMEM_DATA_DIR: alias + path.sep,
      QUOTEMEM_TOKEN_FILE: path.join(folder, 'token') });
    assert.equal(current.store, digest);
    assert.equal(current.localService.dataDir, actual);
  }
  const link = path.join(root, 'linked');
  fs.symlinkSync(folder, link, 'junction');
  assert.notEqual(settings({ QUOTEMEM_DATA_DIR: link }).store, digest);
});

test('Windows delivery keeps the link and the disk names on either side', async (t) => {
  const { root, settings, queue, job, server, put } = await fixture(t);
  const nativeWindows = process.platform === 'win32';
  const link = path.join(root, 'Passage');
  const target = path.join(root, 'long', 'Résumé');
  const folder = path.join(link, 'Sklep');
  const other = path.join(root, 'Other');
  put(path.join(target, 'Sklep'), TOKEN);
  fs.symlinkSync(target, link, 'junction');
  fs.symlinkSync(target, other, 'junction');

  // A short TEMP on Windows exercises both spellings of the parent directory.
  let short = path.join(os.tmpdir(), path.basename(root));
  if (process.platform !== 'win32') {
    short = path.join(path.dirname(root), 'SHORT~1');
    const platform = Object.getOwnPropertyDescriptor(process, 'platform');
    Object.defineProperty(process, 'platform', { value: 'win32' });
    t.after(() => Object.defineProperty(process, 'platform', platform));
    const disk = name => name.replace(short, root).replace('PASSAGE', 'Passage')
      .replace('SKLEP', 'Sklep').replace('TOKEN', 'token');
    const native = fs.realpathSync.native;
    const readdir = fs.readdirSync;
    t.mock.method(fs, 'readdirSync', (name, opts) => readdir(disk(name), opts));
    const lstat = fs.lstatSync;
    t.mock.method(fs.realpathSync, 'native', name => native(disk(name)));
    t.mock.method(fs, 'lstatSync', (name, options) => lstat(disk(name), options));
  }
  const alias = path.join(short, 'PASSAGE', 'SKLEP');
  if (!nativeWindows && !fs.existsSync(path.join(link, 'SKLEP'))) {
    fs.symlinkSync('Sklep', path.join(link, 'SKLEP'));
  }
  assert.equal(storePath(alias), folder);
  assert.equal(storePath(path.join(link, 'SKLEP', 'TOKEN')), path.join(folder, 'token'));
  assert.equal(storePath(path.join(alias, 'futuro', 'νέο')), path.join(folder, 'futuro', 'νέο'));
  assert.notEqual(storePath(folder), storePath(path.join(other, 'Sklep')));
  assert.notEqual(storePath(folder), storePath(path.join(target, 'Sklep')));
  const sibling = path.join(target, 'sklep');
  if (!fs.existsSync(sibling)) {
    put(sibling, TOKEN);
    assert.notEqual(storePath(sibling), storePath(path.join(target, 'Sklep')));
  }

  const old = settings({ QUOTEMEM_DATA_DIR: folder, QUOTEMEM_URL: 'http://127.0.0.1:2' });
  const sent = job(old);
  queue(old).enqueue([sent]);
  const current = settings({ QUOTEMEM_DATA_DIR: path.join(link, 'SKLEP') });
  assert.equal(await runFlusher(current, memoryLog()), 'empty');
  assert.deepEqual(server.of('/memory/add').map(r => r.body.request_id), [sent.request_id]);
});

test('a checked move keeps the local queue, its user and its request id', async (t) => {
  const { root, env, server, settings, queue, job } = await fixture(t);
  const old = settings();
  const sent = job(old);
  queue(old).enqueue([sent]);
  const folder = path.join(root, 'new');
  const moved = { QUOTEMEM_DATA_DIR: folder };
  fs.renameSync(env.QUOTEMEM_DATA_DIR, folder);
  const id = 'test-store';
  const digest = text => createHash('sha256').update(text).digest('hex');
  const mark = { owner: digest('local'), generation: 2, restore: null };
  const write = (dir, file, value) => {
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, file), JSON.stringify(value), { mode: 0o600 });
  };
  const workspace = path.join(folder, 'workspace');
  write(workspace, 'workspace.json', { db_uuid: id });
  write(workspace, 'service-place', mark);
  const places = path.join(root, '.local', 'state', 'quotemem', digest(id));
  const receipt = { mark, folder, queue: old.store };
  assert.notEqual(settings(moved).store, old.store);
  write(places, 'route', { ...receipt, pending: true });
  assert.notEqual(settings(moved).store, old.store);
  write(places, 'route', { ...receipt, pending: false });
  const alias = settings({ ...moved, QUOTEMEM_URL: 'http://0.0.0.0:9123',
    QUOTEMEM_TOKEN_FILE: path.join(folder, 'token') });
  assert.equal(alias.localService, null);
  assert.equal(alias.store, old.store);
  assert.notEqual(settings({ ...moved, QUOTEMEM_TOKEN: 'independent' }).store, old.store);
  const other = settings({ ...moved, QUOTEMEM_USER_ID: 'another' });
  assert.equal(await runFlusher(other, memoryLog()), 'empty');
  assert.equal(server.of('/memory/add').length, 0);
  assert.equal(await runFlusher(settings(moved), memoryLog()), 'empty');
  assert.deepEqual(server.of('/memory/add').map(r => r.body.request_id), [sent.request_id]);
  assert.equal(queue(old).entries().length, 0);
});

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

async function samePath(t) {
  const box = await fixture(t);
  const { env, settings, put, server } = box;
  const folder = env.QUOTEMEM_DATA_DIR;
  function identify(id) {
    const workspace = path.join(folder, 'workspace');
    fs.mkdirSync(workspace, { recursive: true });
    fs.writeFileSync(path.join(workspace, 'workspace.json'), JSON.stringify({ db_uuid: id }),
      { mode: 0o600 });
  }
  identify('before');
  function replace() {
    fs.renameSync(folder, folder + '-aside');
    put(folder, TOKEN);
    identify('after');
  }
  function restore() {
    fs.renameSync(folder, folder + '-fresh');
    fs.renameSync(folder + '-aside', folder);
  }
  function memory() {
    const hook = new HookMemory({ settings: settings(), env, log: memoryLog(), host: 'test' });
    hook.flush = () => false;
    return hook;
  }
  const flush = () => runFlusher(settings(), memoryLog());
  const messages = () => server.of('/memory/add').flatMap(({ body }) =>
    body.messages.map(message => message.content));
  return { ...box, identify, replace, restore, memory, flush, messages };
}

test('a new store at the same path cannot take messages waiting for first start', async (t) => {
  const { settings, queue, job, replace, restore, flush, messages } = await samePath(t);
  const before = settings();
  const waiting = queue(before);
  waiting.enqueue([job(before)]);
  const [{ file }] = waiting.entries();
  const bytes = fs.readFileSync(file);
  replace();
  assert.equal(await flush(), 'foreign');
  assert.deepEqual(fs.readFileSync(file), bytes);
  assert.deepEqual(messages(), []);
  restore();
  assert.equal(await flush(), 'empty');
  assert.deepEqual(messages(), ['A blue teapot.']);
});

test('a replacement can receive its own messages queued before its first start', async (t) => {
  const { env, settings, queue, job, put, identify, restore, flush, messages } = await samePath(t);
  const original = settings();
  const folder = env.QUOTEMEM_DATA_DIR;
  queue(original).enqueue([job(original)]);
  fs.renameSync(folder, folder + '-aside');
  put(folder, TOKEN);
  const empty = settings();
  assert.notEqual(empty.store, original.store);
  queue(empty).enqueue(buildJobs(empty, 'new', 1, 1, [
    { role: 'user', content: 'Un café.', timestamp: Date.now() },
  ]));
  identify('replacement');
  assert.equal(settings().store, empty.store);
  await flush();
  assert.deepEqual(messages(), ['Un café.']);
  restore();
  await flush();
  assert.deepEqual(messages(), ['Un café.', 'A blue teapot.']);
});

test('the first claim flushes its directory and later visits leave it alone', async (t) => {
  if (process.platform === 'win32') return t.skip('No directory flush on Windows');
  const { settings, root } = await samePath(t);
  const { fsyncSync } = fs;
  const synced = [];
  t.mock.method(fs, 'fsyncSync', fd => {
    fsyncSync(fd);
    const stat = fs.fstatSync(fd);
    if (stat.isDirectory()) synced.push(stat.ino);
  });
  const first = settings().store;
  assert.equal(settings().store, first);
  const claims = path.join(root, '.local', 'state', 'quotemem', 'queues');
  const inode = fs.statSync(claims).ino;
  assert.equal(synced.filter(ino => ino === inode).length, 1);
});

test('a moved store reserves its queue even when no plugin ran after setup', async (t) => {
  const { root, settings } = await fixture(t);
  const first = settings().store;
  const prior = path.join(root, '.local', 'state', 'quotemem', 'a'.repeat(64));
  fs.mkdirSync(prior, { recursive: true });
  fs.writeFileSync(path.join(prior, 'route'), JSON.stringify({ queue: first }), { mode: 0o600 });
  assert.notEqual(settings().store, first);
});

test('enqueuing a saved receipt cannot transfer it to a replacement', async (t) => {
  const { settings, queue, job, replace, restore, flush, messages } = await samePath(t);
  const receipt = { ...job(settings()), accepted: true };
  replace();
  queue(settings()).enqueue([receipt]);
  await flush();
  assert.deepEqual(messages(), []);
  restore();
  await flush();
  assert.deepEqual(messages(), ['A blue teapot.']);
});

for (const method of ['endSync', 'end', 'queueSessions']) {
  test(`same path: ${method} leaves pending turns with their store`, async (t) => {
    const { memory, replace, restore, flush, messages } = await samePath(t);
    const first = memory();
    const text = 'I grow apples.';
    await first.update(first.sessionId('one'), state => {
      recordTurn(first.settings, state.capture, { users: [{ text, time: Date.now() }], turn: 1 });
    });
    replace();
    await memory()[method](method === 'queueSessions' ? { all: true } : { session: 'one' });
    await flush();
    assert.deepEqual(messages(), []);
    restore();
    memory().endSync({ session: 'one' });
    await flush();
    assert.deepEqual(messages(), [text]);
  });
}

test('same path: reads, late replies and new prompts stay in their own chat', async (t) => {
  const { server, memory, replace, restore, flush, messages } = await samePath(t);
  server.handlers['/memory/search'] = () => ({ body: { data: [] } });
  server.handlers['/memory/forget/read'] = serviceRead;
  const first = memory();
  const open = { session: 'one', turn: 'a' };
  await first.prompt({ ...open, text: 'I grow pears.' });
  await first.hold(open);
  replace();
  const next = memory();
  assert.equal(next.openTurn('one'), null);
  await next.reply({ ...open, text: 'Late reply.', exact: true });
  await next.prompt({ session: 'one', turn: 'b', text: 'Cultivo limones.' });
  const read = server.of('/memory/forget/read').at(-1).body;
  assert.equal(read.text, 'Cultivo limones.');
  assert.equal(read.previous, undefined);
  await next.end({ session: 'one' });
  await flush();
  assert.deepEqual(messages(), ['Cultivo limones.']);
  restore();
  const resumed = memory();
  assert.equal(resumed.openTurn('one').turn, 'a');
  await resumed.reply({ ...open, text: 'Ripe in August.', exact: true });
  await resumed.end({ session: 'one' });
  await flush();
  assert.deepEqual(messages(), ['Cultivo limones.', 'I grow pears.', 'Ripe in August.']);
});

test('a running hook keeps its next read away from the replacement', async (t) => {
  const { server, memory, replace, restore } = await samePath(t);
  server.handlers['/memory/search'] = () => ({ body: { data: [] } });
  server.handlers['/memory/forget/read'] = serviceRead;
  const hook = memory();
  await hook.prompt({ session: 'one', turn: 'a', text: 'I grow pears.' });
  const reads = () => server.of('/memory/forget/read').length + server.of('/memory/search').length;
  const before = reads();
  assert.ok(before > 0);
  replace();
  await hook.prompt({ session: 'one', turn: 'b', text: 'Where do I grow them?' });
  assert.equal(reads(), before);
  restore();
});

test('a running hook never sends old history to the replacement', async (t) => {
  const { postHistory, prepareHistory } = await import('../http.mjs');
  const { server, settings, replace, restore } = await samePath(t);
  server.handlers['/agent/history'] = () => ({ body: { ranges: [] } });
  const original = settings();
  prepareHistory(original);
  replace();
  for (let i = 0; i < 2; i++) {
    await assert.rejects(postHistory(original, ['Un café.'], AbortSignal.timeout(2000)));
  }
  assert.equal(server.of('/agent/history').length, 0);
  restore();
  assert.equal((await postHistory(original, ['Un café.'], AbortSignal.timeout(2000))).status, 200);
});

test('a pinned alias keeps its store without gaining permission to start it', async (t) => {
  const { postJson } = await import('../http.mjs');
  const { env, server, settings, replace, restore } = await samePath(t);
  server.handlers['/memory/search'] = () => ({ body: { data: [] } });
  const alias = settings({
    QUOTEMEM_URL: server.url.replace('127.0.0.1', '0.0.0.0'),
    QUOTEMEM_TOKEN_FILE: path.join(env.QUOTEMEM_DATA_DIR, 'token'),
  });
  assert.equal(alias.localService, null);
  assert.equal(alias.store, settings().store);
  const search = () => postJson(alias, '/memory/search', { query: 'Where did I leave it?' });
  replace();
  await assert.rejects(search(), { code: 'ELISTENER' });
  assert.equal(server.of('/memory/search').length, 0);
  restore();
  assert.equal((await search()).status, 200);
});

test('same path: each store delivers the same request id once', async (t) => {
  const { settings, queue, job, server, replace, restore, flush } = await samePath(t);
  const before = settings();
  const original = job(before);
  queue(before).enqueue([original]);
  replace();
  const after = settings();
  assert.equal(queue(after).enqueue([original, original]), 1);
  await flush();
  const sent = () => server.of('/memory/add').map(row => row.body.request_id);
  assert.deepEqual(sent(), [original.request_id]);
  restore();
  await flush();
  assert.deepEqual(sent(), [original.request_id, original.request_id]);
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
