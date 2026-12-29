#!/usr/bin/env node
// The idle rule kept by the background flusher: after a hook leaves turns
// that wait for QUOTEMEM_IDLE_FLUSH_MS, one detached flusher per state
// folder wakes when the oldest chat's idle time is over and saves its last
// turns, with no later hook. Every hook call runs in its own short-lived
// Node process, as a Cursor or Claude Code hook does, against a stub QuoteMem.
//
//   node --test integrations/core/test/idle.test.mjs
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import {
  CORE, HANG_MS, TOKEN, ageChats, barrier, drained, freePort, idleClock, logText, ownProcesses, plan, stopOwn,
  stubServer, tempDir, testSettings,
  treeTexts, waitFor,
} from './helpers.mjs';

const CORE_URL = pathToFileURL(path.join(CORE, 'index.mjs')).href;
const core = await import(CORE_URL);
const { DIRECT_START_FILE, DiskQueue, HookMemory, readJson, runIdleWaiter } = core;
const windows = process.platform === 'win32';
const quiet = { warn() {}, warnOnce() {}, debug() {} };

const root = tempDir('qm-core-idle-');
const servers = new Set();
const stateDirs = new Set();
after(async () => {
  // Stop a flusher a failed test left waiting: only while the lock's pid is
  // still a flusher that started before the lock was last written (Windows
  // gives a gone flusher's pid to the next process it starts).
  for (const dir of stateDirs) {
    for (const lock of idleLocks(dir)) {
      const pid = readJson(lock)?.pid;
      if (Number.isInteger(pid) && pid !== process.pid) stopFlusher(pid, lock);
    }
  }
  await Promise.all([...servers].map((s) => s.close()));
});
async function serve(handlers, port, options = {}) {
  const server = await stubServer(handlers, port, options);
  servers.add(server);
  return server;
}
const stored = () => ({ body: { success: true, outcome: { added: 1 } } });

// The flusher that holds an idle lock, with what started it, stopped only
// if the lock's pid is still its process: the flusher (flusher.mjs) or, on
// Windows, the cmd.exe that starts it (its command line names the
// launcher's variables), started before the lock was last written. Its pid
// (none: it had gone).
const FLUSHER_MARKS = ['flusher.mjs', 'QUOTEMEM_LAUNCH_'];
function stopFlusher(pid, lock) {
  let mtime;
  try { mtime = fs.statSync(lock).mtimeMs; } catch { return []; }
  return stopOwn(FLUSHER_MARKS, { pids: [pid], before: mtime + 1000, tree: true });
}

function alive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === 'EPERM';
  }
}

// A hook entry point as the hook runner writes it: one call per process,
// then the waiting flusher's start after the answer (armIdle).
const HOOK = path.join(root, 'hook.mjs');
fs.writeFileSync(HOOK, `
import path from 'node:path';
import { HookMemory, fileSink, makeLog, resolveSettings, settleLaunches } from ${JSON.stringify(CORE_URL)};
const settings = resolveSettings({}, process.env);
const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
const memory = new HookMemory({ settings, log, host: 'test-host', idleWait: true });
const [method, input] = process.argv.slice(2);
const out = await memory[method](JSON.parse(input));
process.stdout.write(JSON.stringify(out ?? null));
if (!process.env.SKIP_ARM) memory.armIdle();
await settleLaunches(5000);
if (process.env.TEST_HANG === '1') setInterval(() => {}, 1000);
`);

let dirSeq = 0;
function setup(server, env = {}) {
  dirSeq += 1;
  const stateDir = env.QUOTEMEM_STATE_DIR ?? path.join(root, `state-${dirSeq}`);
  stateDirs.add(stateDir);
  const base = {
    PATH: process.env.PATH,
    SystemRoot: process.env.SystemRoot,
    HOME: root, USERPROFILE: root,
    QUOTEMEM_URL: server.url,
    QUOTEMEM_TOKEN: TOKEN,
    QUOTEMEM_USER_ID: 'quei',
    QUOTEMEM_STATE_DIR: stateDir,
    QUOTEMEM_AUTOSTART: '0',
    QUOTEMEM_DEBUG: '1',
    QUOTEMEM_CAPTURE_RETRY_BASE_MS: '10',
    ...env,
  };
  const call = (method, input, extra = {}) => new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [HOOK, method, JSON.stringify(input)], { env: { ...base, ...extra }, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0) reject(new Error(`hook exited ${code}: ${err}`));
      else resolve(JSON.parse(out || 'null'));
    });
  });
  const turn = async (session, n, user, reply = `Noted ${n}.`) => {
    await call('prompt', { session, turn: `p${n}`, text: user });
    await call('reply', { session, turn: `p${n}`, text: reply });
  };
  const queue = new DiskQueue({ stateDir, url: server.url, userId: base.QUOTEMEM_USER_ID, token: base.QUOTEMEM_TOKEN, authMode: 'bearer' }, quiet);
  const log = () => logText(stateDir);
  // Every owner record the test saw in the idle lock, by pid (exited reads it).
  const owners = new Map();
  const lock = () => {
    const record = readJson(queue.idleLockFile);
    if (Number.isInteger(record?.pid)) owners.set(record.pid, record);
    return record;
  };
  return { stateDir, env: base, call, turn, queue, log, lock, owners };
}

function idleLocks(stateDir) {
  const dir = path.join(stateDir, 'idle');
  let names = [];
  try { names = fs.readdirSync(dir); } catch { /* none */ }
  return names.filter((name) => name.endsWith('.lock')).map((name) => path.join(dir, name));
}

const users = (request) => request.body.messages.filter((m) => m.role === 'user').map((m) => m.content);
const exits = (log) => log.split('\n').filter((line) => line.includes('flusher-exit'));

// The flusher that waited is gone and left no lock. Without its pid: the
// lock is gone and `count` flushers wrote their last log line (it comes
// after the lock is released). With it: that flusher wrote its last line,
// or the process its lock named is gone (as the locks tell it: a later
// process that Windows gave the pid to is not it).
async function exited(hooks, pid, count = 1) {
  const owner = pid ? hooks.owners.get(pid) : null;
  const ownerEnded = () => (owner ? core.ownerGone(owner, pid, 0, { quietMs: 0 }) : !alive(pid));
  const gone = () => (pid ? exits(hooks.log()).some((line) => JSON.parse(line).pid === pid) || ownerEnded() : exits(hooks.log()).length >= count);
  await waitFor(() => !fs.existsSync(hooks.queue.idleLockFile) && gone(),
    HANG_MS, 'the waiting flusher to exit');
}


test('idle: one flusher wakes after the idle time and saves exactly the pending turns, once, then exits', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'My kite is orange.');
  await hooks.turn('A', 2, 'My bike is blue.');
  const pid = hooks.lock()?.pid;
  assert.ok(Number.isInteger(pid) && alive(pid), 'a flusher waits');
  assert.equal(server.of('/memory/add').length, 0, 'nothing is saved before the idle time');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  const [add] = server.of('/memory/add');
  assert.deepEqual(users(add), ['My kite is orange.', 'My bike is blue.']);
  assert.equal(add.body.messages.length, 4, 'the two turns with their replies');
  await exited(hooks, pid);
  assert.equal(server.of('/memory/add').length, 1, 'nothing is sent twice');
  assert.equal(hooks.queue.entries().length, 0);
  assert.match(hooks.log(), /flusher-exit.*idle-empty/);
  assert.equal(exits(hooks.log()).length, 1, 'one flusher ran');
});

test('idle: a new turn while the flusher waits moves the time; the same flusher saves both', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'My kite is orange.');
  const { pid, nonce } = hooks.lock() ?? {};
  const memory = new HookMemory({
    settings: core.resolveSettings({}, hooks.env), log: quiet, host: 'test-host',
  });
  const file = memory.fileOf(memory.sessionId('A'));
  const past = new Date(Date.now() - 600_000);
  fs.utimesSync(file, past, past);
  const firstDue = memory.idleDueAt();
  await hooks.turn('A', 2, 'My bike is blue.');
  assert.ok(memory.idleDueAt() > firstDue, 'the new turn moved the deadline');
  if (windows) {
    // The same lock: on Windows its pid moves from the cmd.exe that starts the flusher to the flusher.
    assert.equal(hooks.lock()?.nonce, nonce, 'the flusher that waited still waits; no second one');
  } else {
    assert.equal(hooks.lock()?.pid, pid, 'the flusher that waited still waits; no second one');
  }
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  const [add] = server.of('/memory/add');
  assert.deepEqual(users(add), ['My kite is orange.', 'My bike is blue.']);
  await exited(hooks, pid);
  assert.equal(exits(hooks.log()).length, 1);
});

test('idle: three turns before the time go as a batch; the fourth is saved at the idle time; nothing twice', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  for (const n of [1, 2, 3]) await hooks.turn('A', n, `Fact number ${n}.`);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the batch of three');
  assert.deepEqual(users(server.of('/memory/add')[0]), ['Fact number 1.', 'Fact number 2.', 'Fact number 3.']);
  await hooks.turn('A', 4, 'Fact number 4.');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 2, HANG_MS, 'the idle save');
  assert.deepEqual(users(server.of('/memory/add')[1]), ['Fact number 4.']);
  await exited(hooks, null);
  assert.equal(server.of('/memory/add').length, 2, 'nothing is sent twice');
});

test('idle: three turns and no more: the batch rule sends them, and the waiting flusher exits with nothing to save', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'Fact number 1.');
  const pid = hooks.lock()?.pid;
  assert.ok(pid, 'a flusher waits after the first turn');
  for (const n of [2, 3]) await hooks.turn('A', n, `Fact number ${n}.`);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the batch of three');
  await exited(hooks, pid);
  assert.equal(server.of('/memory/add').length, 1);
  assert.deepEqual(users(server.of('/memory/add')[0]), ['Fact number 1.', 'Fact number 2.', 'Fact number 3.']);
});

test('idle: two chats with different idle times are saved each at its own time by one flusher', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'Chat A says the kite is orange.');
  const pid = hooks.lock()?.pid;
  await hooks.turn('B', 1, 'Chat B says the bike is blue.');
  ageChats(hooks.stateDir, 'test-host:A');
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'only A is due');
  await drained(hooks.stateDir);
  assert.equal(server.of('/memory/add').length, 1);
  ageChats(hooks.stateDir, 'test-host:B');
  await waitFor(() => server.of('/memory/add').length === 2, HANG_MS, 'both chats');
  const [first, second] = server.of('/memory/add');
  assert.deepEqual(users(first), ['Chat A says the kite is orange.']);
  assert.deepEqual(users(second), ['Chat B says the bike is blue.']);
  await exited(hooks, pid);
  assert.equal(exits(hooks.log()).length, 1, 'one flusher saved both');
});

test('idle: the waiting flusher saves only its own user\'s chats of its own service', async () => {
  const server = await serve({ '/memory/add': stored });
  const elsewhere = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  // In the same state folder, before: a chat of another user and one of the
  // same user on another service, both pending, both with the idle time off
  // in their own hooks (so no flusher of theirs waits).
  await hooks.call('prompt', { session: 'O', turn: 'p1', text: 'Another user owns a red car.' }, { QUOTEMEM_USER_ID: 'someone-else', QUOTEMEM_IDLE_FLUSH_MS: '0' });
  await hooks.call('reply', { session: 'O', turn: 'p1', text: 'Noted.' }, { QUOTEMEM_USER_ID: 'someone-else', QUOTEMEM_IDLE_FLUSH_MS: '0' });
  await hooks.call('prompt', { session: 'S', turn: 'p1', text: 'The other service hears of a green boat.' }, { QUOTEMEM_URL: elsewhere.url, QUOTEMEM_IDLE_FLUSH_MS: '0' });
  await hooks.call('reply', { session: 'S', turn: 'p1', text: 'Noted.' }, { QUOTEMEM_URL: elsewhere.url, QUOTEMEM_IDLE_FLUSH_MS: '0' });
  await hooks.turn('A', 1, 'My kite is orange.');
  const pid = hooks.lock()?.pid;
  assert.ok(Number.isInteger(pid), 'a flusher waits for this user');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  await exited(hooks, pid);
  const [add] = server.of('/memory/add');
  assert.deepEqual(users(add), ['My kite is orange.']);
  assert.equal(add.body.user_id, 'quei');
  assert.equal(elsewhere.of('/memory/add').length, 0, 'nothing to the other service');
  // Both other chats still hold their turn: their own owners' hooks save it.
  const sessions = path.join(hooks.stateDir, 'sessions');
  const states = fs.readdirSync(sessions).filter((name) => name.endsWith('.json')).map((name) => readJson(path.join(sessions, name)));
  const waiting = states.filter((state) => state?.capture?.pending?.length > 0).map((state) => state.capture.pending.map((m) => m.content).join(' '));
  assert.ok(waiting.some((text) => text.includes('red car')), 'the other user\'s turn waits');
  assert.ok(waiting.some((text) => text.includes('green boat')), 'the other service\'s turn waits');
});

test('idle: one waiting flusher serves the owners of its credential, each with its own settings; another credential gets its own', async () => {
  const server = await serve({ '/memory/add': stored });
  // A token of its own is another service's on this computer: the service a token's
  // holder proves itself to (the listener check).
  const own = await serve({ '/memory/add': stored }, 0, { token: 'another-token-2' });
  const hooks = setup(server, { ...idleClock(root) });
  // Same token, another user, who keeps no assistant text; then another user with a token of its own.
  const plain = { QUOTEMEM_USER_ID: 'plain', QUOTEMEM_CAPTURE_ASSISTANT: 'none' };
  const keyed = { QUOTEMEM_USER_ID: 'keyed', QUOTEMEM_TOKEN: 'another-token-2', QUOTEMEM_URL: own.url };
  await hooks.turn('A', 1, 'My kite is orange.');
  const pid = hooks.lock()?.pid;
  assert.ok(Number.isInteger(pid), 'a flusher waits');
  for (const [env, words] of [[plain, 'I keep bees.'], [keyed, 'I sail on Sundays.']]) {
    await hooks.call('prompt', { session: env.QUOTEMEM_USER_ID, turn: 'p1', text: words }, env);
    await hooks.call('reply', { session: env.QUOTEMEM_USER_ID, turn: 'p1', text: `Noted, ${env.QUOTEMEM_USER_ID}.` }, env);
  }
  assert.equal(idleLocks(hooks.stateDir).length, 2, 'one waiting flusher per credential');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 2 && own.of('/memory/add').length === 1,
    HANG_MS, 'every idle save');
  const byUser = Object.fromEntries([...server.of('/memory/add'), ...own.of('/memory/add')].map((r) => [r.body.user_id, r]));
  assert.equal(byUser.quei.headers.authorization, `Bearer ${TOKEN}`);
  assert.equal(byUser.plain.headers.authorization, `Bearer ${TOKEN}`);
  assert.equal(byUser.keyed.headers.authorization, 'Bearer another-token-2', 'its own token, from its own flusher');
  assert.deepEqual(byUser.plain.body.messages.map((m) => m.role), ['user'], 'its own setting: no assistant text');
  assert.deepEqual(byUser.quei.body.messages.map((m) => m.role), ['user', 'assistant']);
  // owner.json keeps an HMAC of the credential under the state folder's own key (0600),
  // never the token nor a bare hash a copy of the folder could test guesses against.
  const owners = path.join(hooks.stateDir, 'owners');
  const bare = createHash('sha256').update(`quotemem-owner\0bearer\0${TOKEN}`).digest('hex');
  for (const name of fs.readdirSync(owners)) {
    const text = fs.readFileSync(path.join(owners, name, 'owner.json'), 'utf8');
    assert.ok(!text.includes(TOKEN) && !text.includes('another-token-2') && !text.includes(bare));
  }
  const key = path.join(hooks.stateDir, 'state.key');
  assert.equal(fs.readFileSync(key).length, 32);
  if (!windows) assert.equal(fs.statSync(key).mode & 0o777, 0o600);
});

async function idleStore({ firstStart = false } = {}) {
  const server = await serve({ '/memory/add': stored });
  const home = tempDir('qm-idle-store-');
  const data = path.join(home, 'store');
  fs.mkdirSync(data);
  const token = path.join(data, 'token');
  if (firstStart) {
    const dir = path.join(home, '.quotemem');
    fs.mkdirSync(dir, { mode: 0o700 });
    fs.writeFileSync(path.join(dir, 'service.env'),
      `QUOTEMEM_DATA_DIR=../store\nQUOTEMEM_CHAT_BASE_URL=${server.url}\n`, { mode: 0o600 });
  } else {
    fs.writeFileSync(token, 'earlier', { mode: 0o600 });
  }
  const env = {
    HOME: home, USERPROFILE: home, QUOTEMEM_DATA_DIR: data, QUOTEMEM_URL: server.url,
    QUOTEMEM_STATE_DIR: path.join(home, 'plugin'), QUOTEMEM_USER_ID: 'first',
    QUOTEMEM_CAPTURE_EVERY: '3', QUOTEMEM_IDLE_FLUSH_MS: '1000',
    QUOTEMEM_AUTOSTART: firstStart ? '1' : '0',
  };
  const settings = (extra = {}) => core.resolveSettings({}, { ...env, ...extra });
  const pending = async (settings, text) => {
    const memory = new HookMemory({ settings, host: 'test', log: quiet, env, idleWait: true });
    const id = memory.sessionId('one');
    await memory.update(id, (state) => {
      core.recordTurn(settings, state.capture, { users: [{ text, time: Date.now() }], turn: 1 });
    });
    const past = new Date(Date.now() - 10_000);
    fs.utimesSync(memory.fileOf(id), past, past);
    return memory;
  };
  const deliver = (current) => runIdleWaiter(current, quiet, { env });
  const adds = () => server.of('/memory/add').map(users);
  return { token, settings, pending, deliver, adds, home };
}

test('idle: a rotated store token saves pending turns of all its registered owners', async () => {
  const { token, settings, pending, deliver, adds, home } = await idleStore();
  const french = 'Je prends le train.';
  const greek = 'Μου αρέσει το ποδήλατο.';
  const first = await pending(settings(), french);
  await pending(settings({ QUOTEMEM_USER_ID: 'second' }), greek);
  fs.writeFileSync(token, TOKEN);
  const other = path.join(home, 'another');
  fs.mkdirSync(other);
  fs.writeFileSync(path.join(other, 'token'), TOKEN, { mode: 0o600 });
  await deliver(settings({ QUOTEMEM_DATA_DIR: other }));
  assert.deepEqual(adds(), []);
  first.settings.idleFlushMs = 0;
  first.registerOwner();
  await deliver(settings());
  assert.deepEqual(adds(), [[greek]]);
  first.settings.idleFlushMs = 1000;
  first.registerOwner();
  const saved = fs.readFileSync(first.queue.ownerFile);
  await deliver(settings());
  assert.deepEqual(adds(), [[greek], [french]]);
  assert.deepEqual(fs.readFileSync(first.queue.ownerFile), saved);
});

test('idle: a turn registered before the store creates its first token is saved', async () => {
  const { token, settings, pending, deliver, adds } = await idleStore({ firstStart: true });
  const text = 'Coltivo le mele.';
  const before = settings();
  assert.ok(before.localService.followsStore && !before.token && !before.problem);
  await pending(before, text);
  fs.writeFileSync(token, TOKEN, { mode: 0o600 });
  await deliver(before);
  assert.deepEqual(adds(), [[text]]);
});

test('idle: an independent token file still binds the pending turn to its sender', async () => {
  const { token, settings, pending, deliver, adds, home } = await idleStore();
  const named = path.join(home, 'separate');
  fs.writeFileSync(named, TOKEN, { mode: 0o600 });
  const independent = () => settings({ QUOTEMEM_TOKEN_FILE: named });
  const text = 'Me gusta nadar.';
  const memory = await pending(independent(), text);
  const file = memory.fileOf(memory.sessionId('one'));
  const saved = fs.readFileSync(file);
  fs.writeFileSync(token, TOKEN);
  await deliver(settings());
  fs.writeFileSync(named, 'another');
  await deliver(independent());
  assert.deepEqual(adds(), []);
  assert.deepEqual(fs.readFileSync(file), saved);
  fs.writeFileSync(named, TOKEN);
  await deliver(independent());
  assert.deepEqual(adds(), [[text]]);
});

test('idle: a delayed sender cannot replace or restore a registration', async () => {
  const server = await serve({ '/memory/add': stored });
  const settings = await testSettings(server.url, tempDir(), { captureEvery: 2 });
  const current = new HookMemory({
    settings, log: quiet, host: 'test', env: {}, idleWait: true,
  });
  const file = current.queue.ownerFile;
  const hook = fs.readFileSync(file, 'utf8');
  const delayed = () => runIdleWaiter({ ...settings, captureEvery: 4 }, quiet, { env: {} });
  await delayed();
  assert.equal(fs.readFileSync(file, 'utf8'), hook);
  fs.unlinkSync(file);
  await delayed();
  assert.equal(fs.existsSync(file), false);
});

test('idle: a delayed sender observes a change to its own idle rule', async () => {
  const server = await serve({ '/memory/add': stored });
  const settings = await testSettings(server.url, tempDir(), {
    captureEvery: 3, idleFlushMs: 1000, forget: 'off', recall: 'off',
  });
  const current = new HookMemory({
    settings: { ...settings, idleFlushMs: 0 }, log: quiet, host: 'test', env: {}, idleWait: true,
  });
  await current.prompt({ session: 'one', turn: 'a', text: 'I travel by train.' });
  await current.reply({ session: 'one', turn: 'a', text: 'Noted.' });
  const file = current.fileOf(current.sessionId('one'));
  const past = new Date(Date.now() - 10_000);
  fs.utimesSync(file, past, past);
  const deliver = () => runIdleWaiter({ ...settings }, quiet, { env: {} });
  await deliver();
  assert.equal(server.of('/memory/add').length, 0);
  current.settings.idleFlushMs = settings.idleFlushMs;
  current.registerOwner();
  await deliver();
  assert.deepEqual(server.of('/memory/add').map(users), [['I travel by train.']]);
});

test('idle: an owner registered again is not unregistered as idle for a week', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.call('prompt', { session: 'W', turn: 'p1', text: 'My kite is orange.' });
  const file = path.join(hooks.queue.ownerDir, 'owner.json');
  const weekAgo = new Date(Date.now() - 8 * 86_400_000);
  fs.utimesSync(file, weekAgo, weekAgo);
  // The same registration again (nothing changed): it still marks the owner in use.
  await hooks.call('reply', { session: 'W', turn: 'p1', text: 'Noted.' });
  assert.ok(fs.statSync(file).mtimeMs > weekAgo.getTime() + 1000, 'touched by its hook');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  assert.ok(fs.existsSync(file));
});

test('idle: a chat with a turn in flight keeps that turn; its closed turns go as sweep sends them; the turn goes after its reply', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'My kite is orange.');
  // A long agent turn: its prompt, no reply yet.
  await hooks.call('prompt', { session: 'A', turn: 'p2', text: 'Plan my trip to Lisbon.' });
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the closed turn');
  assert.deepEqual(users(server.of('/memory/add')[0]), ['My kite is orange.']);
  await exited(hooks, null);
  assert.equal(server.of('/memory/add').length, 1, 'the turn in flight is left alone');
  await hooks.call('reply', { session: 'A', turn: 'p2', text: 'Here is a plan.' });
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 2, HANG_MS, 'the turn after its reply');
  assert.deepEqual(users(server.of('/memory/add')[1]), ['Plan my trip to Lisbon.']);
});

test('idle: the host app closed (its hook process killed) does not stop the waiting flusher', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'My kite is orange.' });
  // The last hook stays up (an app's process tree), then is killed.
  const child = spawn(process.execPath, [HOOK, 'reply', JSON.stringify({ session: 'A', turn: 'p1', text: 'Noted.' })], { env: { ...hooks.env, TEST_HANG: '1' }, stdio: 'ignore' });
  await waitFor(() => Number.isInteger(hooks.lock()?.pid) && hooks.lock().pid !== child.pid,
    HANG_MS, 'the flusher to take its lock');
  child.kill('SIGKILL');
  await new Promise((resolve) => child.once('exit', resolve));
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  assert.deepEqual(users(server.of('/memory/add')[0]), ['My kite is orange.']);
});

test('idle: hooks at once in five chats start one waiting flusher', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  const chats = ['A', 'B', 'C', 'D', 'E'];
  await Promise.all(chats.map((s) => hooks.call('prompt', { session: s, turn: 'p1', text: `Chat ${s} fact.` })));
  await Promise.all(chats.map((s) => hooks.call('reply', { session: s, turn: 'p1', text: 'Noted.' })));
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 5, HANG_MS, 'every chat');
  await exited(hooks, null);
  assert.deepEqual(server.of('/memory/add').map((r) => users(r)[0]).sort(), chats.map((s) => `Chat ${s} fact.`));
  assert.equal(exits(hooks.log()).length, 1, 'one flusher started');
});

test('idle: with QUOTEMEM_IDLE_FLUSH_MS off, or capture off, no flusher waits', async () => {
  const server = await serve({ '/memory/add': stored });
  for (const env of [{ QUOTEMEM_IDLE_FLUSH_MS: 'off' }, { QUOTEMEM_IDLE_FLUSH_MS: '500', QUOTEMEM_CAPTURE_EVERY: 'off' }]) {
    const hooks = setup(server, env);
    await hooks.turn('A', 1, 'My kite is orange.');
    assert.equal(fs.existsSync(hooks.queue.idleLockFile), false, JSON.stringify(env));
    assert.equal(exits(hooks.log()).length, 0, `no flusher started: ${JSON.stringify(env)}`);
  }
  assert.equal(server.of('/memory/add').length, 0);
  // A flusher started with the idle rule but these settings exits at once.
  for (const extra of [{ idleFlushMs: 0 }, { captureEvery: 0 }]) {
    const settings = await testSettings(server.url, tempDir(), { ...extra, idleWait: true });
    const outcome = await runIdleWaiter(settings, quiet, { env: {} });
    assert.equal(outcome, 'empty');
    assert.equal(fs.existsSync(new DiskQueue(settings, quiet).idleLockFile), false);
  }
});

test('idle: a service that is down: the turns stay queued and are retried as before; one that answers late gets them once', async () => {
  // Busy for the first two tries, then stored: the flusher retries.
  let calls = 0;
  const flaky = await serve({ '/memory/add': () => { calls += 1; return calls <= 2 ? { status: 503, headers: { 'retry-after': '0' }, body: { code: 'service_unhealthy' } } : stored(); } });
  const hooks = setup(flaky, { ...idleClock(root) });
  await hooks.turn('A', 1, 'My kite is orange.');
  ageChats(hooks.stateDir);
  await waitFor(() => flaky.of('/memory/add').length === 3, HANG_MS, 'the retries');
  assert.equal(new Set(flaky.of('/memory/add').map((r) => r.headers['idempotency-key'] ?? JSON.stringify(r.body))).size, 1, 'one batch, tried again');
  await exited(hooks, null);
  assert.equal(hooks.queue.entries().length, 0);
  // Nothing listening: the batch stays in the queue, the chat is cut.
  const port = await freePort();
  // Its next try is a minute away: the flusher leaves it to a later hook.
  const offline = setup({ url: `http://127.0.0.1:${port}` }, {
    ...idleClock(root), QUOTEMEM_CAPTURE_RETRY_BASE_MS: '60000', QUOTEMEM_FLUSHER_MAX_WAIT_MS: '0',
  });
  await offline.turn('B', 1, 'My bike is blue.');
  ageChats(offline.stateDir);
  await waitFor(() => offline.queue.entries().length === 1, HANG_MS, 'the batch queued');
  await exited(offline, null);
  assert.equal(offline.queue.entries().length, 1, 'the batch waits in the queue');
  // The service is back; a later hook's flusher sends it once its retry is due.
  const back = await serve({ '/memory/add': stored }, port);
  const job = readJson(offline.queue.entries()[0].file);
  fs.writeFileSync(offline.queue.entries()[0].file, JSON.stringify({ ...job, nextAt: 0 }));
  await offline.call('prompt', { session: 'C', turn: 'p1', text: 'Hello.' });
  await waitFor(() => back.of('/memory/add').length === 1,
    HANG_MS, 'the batch after the service is back');
  assert.deepEqual(users(back.of('/memory/add')[0]), ['My bike is blue.']);
});

test('idle saves a pending turn without replaying an earlier forget', async () => {
  const server = await serve({
    '/memory/add': stored,
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({ body: { schema_version: 1, status: 'verified', request_digest: 'x', outcomes: [{ memory_id: '01JX0000000000000000000F0', outcome: 'verified' }], scope_state: 'ready' } }),
  });
  const hooks = setup(server, { ...idleClock(root) });
  // Chat B states the fact; its turn is still running when chat A forgets it.
  await hooks.call('prompt', { session: 'B', turn: 'p1', text: 'My locker code is HERON.' });
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'Please forget my locker code.' });
  await waitFor(() => server.of('/memory/forget/confirm').length === 1, HANG_MS, 'the forget');
  await hooks.call('reply', { session: 'B', turn: 'p1', text: 'Noted.' });
  await hooks.call('reply', { session: 'A', turn: 'p1', text: 'Done.' });
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add')
    .some((r) => JSON.stringify(r.body).includes('HERON')),
    HANG_MS, 'chat B saved at the idle time');
  await exited(hooks, null);
  assert.equal(server.of('/memory/forget/prepare').length, 1, 'no client replay');
});

test('idle: a flusher killed while it waited leaves a stale lock; the next hook starts a new one that saves every turn', async () => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.turn('A', 1, 'My kite is orange.');
  // The lock's pid: the flusher's, or on Windows the cmd.exe that started it, until the flusher takes the lock.
  const pid = hooks.lock()?.pid;
  assert.ok(pid);
  const killedAt = Date.now();
  assert.deepEqual(stopFlusher(pid, hooks.queue.idleLockFile), [pid]);
  await waitFor(() => ownProcesses(FLUSHER_MARKS, { pids: [pid], before: killedAt }).length === 0,
    HANG_MS, 'the flusher to die');
  assert.ok(fs.existsSync(hooks.queue.idleLockFile), 'its lock stays');
  await hooks.turn('A', 2, 'My bike is blue.');
  const next = hooks.lock()?.pid;
  assert.ok(next && next !== pid, 'a new flusher took the lock');
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the idle save');
  assert.deepEqual(users(server.of('/memory/add')[0]), ['My kite is orange.', 'My bike is blue.']);
  await exited(hooks, next);
});

test('idle: a flusher lives a bounded time past the idle time, then hands a chat '
  + 'still in use to a new one', async (t) => {
  const server = await serve({ '/memory/add': stored });
  const hooks = setup(server, { ...idleClock(root), SKIP_ARM: '1' });
  const started = Date.now();
  let now = started;
  const clock = t.mock.method(Date, 'now', () => now);
  const asleep = barrier(t);
  const resume = barrier(t);
  const timer = setTimeout;
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) => {
    if (ms !== 60_000) return timer(wake, ms, ...args);
    asleep.release();
    resume.ready.then(wake);
  });
  await hooks.turn('A', 1, 'My kite is orange.');
  const settings = core.resolveSettings({}, hooks.env);
  const waiter = runIdleWaiter(settings, quiet, { env: hooks.env, extraLifeMs: 0 });
  await asleep.ready;
  await hooks.turn('A', 2, 'My bike is blue.');
  assert.equal(server.of('/memory/add').length, 0, 'turn 2 came before the idle time');
  // The first waiter's life ends before the newer reply is due.
  now = started + settings.idleFlushMs;
  resume.release();
  const outcome = await waiter;
  clock.mock.restore();
  assert.match(outcome, /handed over/);
  ageChats(hooks.stateDir);
  await waitFor(() => server.of('/memory/add').length === 1,
    HANG_MS, 'the idle save by the next one');
  assert.deepEqual(users(server.of('/memory/add')[0]), ['My kite is orange.', 'My bike is blue.']);
  await exited(hooks);
  assert.equal(exits(hooks.log()).length, 1);
});

test('idle: the token is in no argument and no log line; a piped caller sees the hook end while the flusher waits', async () => {
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  const server = await serve({ '/memory/add': async () => { await held; return stored(); } });
  const hooks = setup(server, { ...idleClock(root) });
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'My kite is orange.' });
  let pid;
  try {
    let closed = false;
    const reply = hooks.call('reply', { session: 'A', turn: 'p1', text: 'Noted.' })
      .then(() => { closed = true; });
    await waitFor(() => closed, HANG_MS, 'the hook pipes to close');
    await reply;
    ageChats(hooks.stateDir);
    await waitFor(() => server.of('/memory/add').length === 1, HANG_MS, 'the held save');
    pid = hooks.lock()?.pid;
    assert.ok(pid && alive(pid), 'the flusher is still waiting for the save');
    if (!windows) {
      const args = execFileSync('ps', ['-o', 'args=', '-p', String(pid)], { encoding: 'utf8' });
      assert.match(args, /flusher\.mjs/);
      assert.ok(!args.includes(TOKEN), 'no token in its arguments');
    }
    assert.equal(server.of('/memory/add')[0].headers.authorization, `Bearer ${TOKEN}`);
  } finally {
    release();
  }
  await exited(hooks, pid);
  const files = treeTexts(hooks.stateDir);
  assert.ok(files.some(({ file }) => file.endsWith('.log')), 'the log was read');
  for (const { file, text } of files) {
    assert.ok(!text.includes(TOKEN), `no token in ${path.relative(hooks.stateDir, file)}`);
  }
});

test('idle: the Windows way of starting is chosen for win32; without PowerShell a direct start does not wait for idle chats', { skip: windows && 'not on Windows (it would start through PowerShell)' }, async () => {
  const server = await serve({ '/memory/add': stored });
  const said = (sync) => `Started ${sync ? 'at once' : 'later'}.`;
  const saved = (text) => server.of('/memory/add').some((r) => users(r)[0] === text);
  for (const sync of [true, false]) {
    // Each launch needs its own lock and log. The preceding sweep starts
    // a detached flusher that could otherwise wait for this chat.
    const hooks = setup(server, { QUOTEMEM_IDLE_FLUSH_MS: '30000' });
    const settings = core.resolveSettings({}, hooks.env);
    const lines = [];
    const log = { warn() {}, warnOnce(event) { lines.push(event); }, debug() {} };
    const memory = new HookMemory({ settings, log, host: 'test-host', idleWait: true });
    const session = `W${sync}`;
    await memory.prompt({ session, turn: 'p1', text: said(sync) });
    await memory.reply({ session, turn: 'p1', text: 'Noted.' });
    const missing = path.join(root, 'no-powershell.exe');
    const launch = { platform: 'win32', powershell: missing };
    assert.equal(memory.queue.startFlusher({ env: process.env, sync, idle: 'pending', launch }), true);
    await core.settleLaunches(5000);
    assert.ok(lines.some((line) => /detached-direct/.test(line)), 'PowerShell was tried');
    assert.ok(fs.existsSync(path.join(hooks.stateDir, DIRECT_START_FILE)), 'the direct start is recorded');
    // The direct child must release the lock and exit while the chat is still pending.
    await exited(hooks, null);
    assert.match(hooks.log(), /flusher-direct/);
    const due = memory.idleDueAt();
    assert.notEqual(due, null, 'the chat still waits after the direct child exited');
    assert.equal(saved(said(sync)), false, 'the idle chat is not saved by the direct start');
    // Age only this session, then wait for the flusher started by the later hook.
    const past = new Date(Date.now() - settings.idleFlushMs - 1000);
    fs.utimesSync(memory.fileOf(memory.sessionId(session)), past, past);
    assert.equal(await memory.sweep(), 1);
    await exited(hooks, null, 2);
    assert.equal(saved(said(sync)), true, 'a later hook saves the idle chat');
  }
  // On other platforms the plain detached start is used: no PowerShell, nothing recorded,
  // and the started flusher waits for the idle chat and saves it.
  const IDLE_MS = 3000;
  const { stateDir, env: plainEnv } = setup(server, { QUOTEMEM_IDLE_FLUSH_MS: String(IDLE_MS) });
  const settings = core.resolveSettings({}, plainEnv);
  const memory = new HookMemory({ settings, log: quiet, host: 'test-host', idleWait: true });
  await memory.prompt({ session: 'P', turn: 'p1', text: 'Started plainly.' });
  await memory.reply({ session: 'P', turn: 'p1', text: 'Noted.' });
  const launch = { platform: 'linux', powershell: path.join(root, 'no-powershell.exe') };
  // A mark of a direct start in this process's environment is not passed on.
  const env = { ...process.env, [core.STARTED_DIRECTLY_VAR]: '1' };
  assert.equal(memory.queue.startFlusher({ env, sync: true, idle: 'pending', launch }), true);
  await waitFor(() => saved('Started plainly.'), IDLE_MS + 6000, 'the idle save');
  assert.equal(fs.existsSync(path.join(stateDir, DIRECT_START_FILE)), false);
});

test('idle: a newly installed sender takes the next wake from the old folder', async () => {
  const server = await serve({ '/memory/add': stored });
  const settings = await testSettings(server.url, tempDir(), {
    captureEvery: 3, idleFlushMs: 1000, forget: 'off', recall: 'off',
  });
  const previous = new HookMemory({
    settings, log: quiet, host: 'test', env: {}, idleWait: true,
  });
  const text = 'Je prends le train.';
  await previous.prompt({ session: 'one', turn: 'a', text });
  await previous.reply({ session: 'one', turn: 'a', text: 'Bien.' });
  const install = tempDir();
  for (const name of fs.readdirSync(CORE).filter(name => /\.(mjs|json)$/.test(name))) {
    fs.copyFileSync(path.join(CORE, name), path.join(install, name));
  }
  const next = await import(pathToFileURL(path.join(install, 'index.mjs')).href);
  const current = new next.HookMemory({
    settings: { ...settings }, log: quiet, host: 'test', env: {}, idleWait: true,
  });
  assert.equal(current.queue.lockFile, previous.queue.lockFile);
  assert.notEqual(current.queue.idleLockFile, previous.queue.idleLockFile);
  const file = current.fileOf(current.sessionId('one'));
  const past = new Date(Date.now() - 10_000);
  fs.utimesSync(file, past, past);
  const lock = core.tryLock(current.queue.idleLockFile);
  assert.ok(lock);
  try {
    await runIdleWaiter({ ...settings }, quiet, { env: {} });
    assert.equal(server.of('/memory/add').length, 0);
  } finally {
    core.releaseLock(lock);
  }
  await next.runIdleWaiter({ ...settings }, quiet, { env: {} });
  assert.deepEqual(server.of('/memory/add').map(users), [[text]]);
  const more = 'Mi casa está en Toledo.';
  await current.prompt({ session: 'one', turn: 'b', text: more });
  await current.reply({ session: 'one', turn: 'b', text: 'Vale.' });
  fs.utimesSync(file, past, past);
  // If no successor started, the previous sender still drains the chat.
  await runIdleWaiter({ ...settings }, quiet, { env: {} });
  assert.deepEqual(server.of('/memory/add').map(users), [[text], [more]]);
});
