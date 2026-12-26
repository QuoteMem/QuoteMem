// Where the plugins find the memory service: QUOTEMEM_URL, else the address
// the running service recorded in <data-dir>/service.json, else the running
// instance service.lock records, each only on port 28765 or 8765 (the
// default of earlier releases), else http://127.0.0.1:28765. QUOTEMEM_URL on
// the earlier default address names the service on this computer and follows
// it the same way. What the plugins keep for the service (queued batches and
// forgets) is one owner on both ports.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { test } from 'node:test';
import { Worker } from 'node:worker_threads';
import { pathToFileURL } from 'node:url';

import { CORE, HANG_MS, HIT, TOKEN, ended, memoryLog, stopChild, stubServer, tempDir, waitFor } from './helpers.mjs';

const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const { resolveSettings } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const { ownerKey } = await import(pathToFileURL(path.join(CORE, 'capture.mjs')).href);
const { DiskQueue } = await import(pathToFileURL(path.join(CORE, 'diskqueue.mjs')).href);
const { listenerProof } = await import(pathToFileURL(path.join(CORE, 'listener.mjs')).href);
const { bootTime, endBy } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
const SERVER = path.resolve(CORE, '..', 'dsh', 'server.mjs');
const windows = process.platform === 'win32';

const root = tempDir('qm-address-');
let seq = 0;

/** A HOME whose service.env names a data folder, and the environment of a tool in it. */
function home({ uvx = false } = {}) {
  seq += 1;
  const dir = path.join(root, `home-${seq}`);
  const dataDir = path.join(dir, 'data');
  const bin = path.join(dir, 'bin');
  fs.mkdirSync(path.join(dir, '.quotemem'), { recursive: true, mode: 0o700 });
  fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  fs.mkdirSync(bin, { recursive: true });
  fs.writeFileSync(path.join(dir, '.quotemem', 'service.env'), `QUOTEMEM_DATA_DIR=${dataDir}\nQUOTEMEM_CHAT_API_KEY=fixture-key\n`, { mode: 0o600 });
  // A uvx that is never run here: ensureService only needs one on PATH.
  if (uvx) fs.writeFileSync(path.join(bin, windows ? 'uvx.exe' : 'uvx'), '#!/bin/sh\nexit 0\n', { mode: 0o755 });
  const env = { HOME: dir, USERPROFILE: dir, PATH: `${bin}${path.delimiter}${process.env.PATH}`, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: path.join(dir, 'state') };
  return { dir, dataDir, env };
}

function record(box, fields, mode = 0o600) {
  const file = path.join(box.dataDir, auto.RECORD_FILE);
  fs.writeFileSync(file, JSON.stringify({ format_version: 1, pid: process.pid, nonce: 'n', release: '0.0.0', ...fields }), { mode });
  fs.chmodSync(file, mode);
  return file;
}

function deadPid() {
  const child = spawn(process.execPath, ['-e', '0']);
  return new Promise((resolve) => child.on('exit', () => resolve(child.pid)));
}

function simulateWindows(t) {
  if (windows) return;
  const original = Object.getOwnPropertyDescriptor(process, 'platform');
  Object.defineProperty(process, 'platform', { value: 'win32' });
  t.after(() => Object.defineProperty(process, 'platform', original));
}

test('a Windows record on 8765 with a foreign pid needs proof of its nonce', (t) => {
  const box = home();
  simulateWindows(t);
  // An elevated tool can open a process that did not write this record.
  t.mock.method(process, 'kill', () => true);
  record(box, { url: 'http://127.0.0.1:8765', pid: process.pid + 1, boot_ms: bootTime(), nonce: null });
  assert.deepEqual(auto.serviceUrl(box.env), { url: auto.DEFAULT_URL, source: 'default' });
});

test('a Windows address record follows only a listener that proves its nonce', async (t) => {
  const box = home();
  const nonce = 'a'.repeat(32);
  const source = String.raw`
    const { parentPort, workerData } = require('node:worker_threads');
    const { createHmac } = require('node:crypto');
    const server = require('node:http').createServer((req, res) => {
      const challenge = req.headers['x-quotemem-challenge'];
      if (req.url !== '/agent/listener' || !challenge || req.headers.authorization) {
        res.writeHead(400).end();
        return;
      }
      const message = 'quotemem-address-proof\0' + challenge;
      const proof = createHmac('sha256', workerData).update(message).digest('hex');
      res.writeHead(200, { 'x-quotemem-address-proof': proof }).end();
    });
    server.listen(0, '127.0.0.1', () => parentPort.postMessage(server.address().port));
  `;
  const listener = new Worker(source, { eval: true, workerData: nonce });
  t.after(() => listener.terminate());
  const port = await new Promise((resolve, reject) => {
    listener.once('message', resolve);
    listener.once('error', reject);
  });
  const url = 'http://127.0.0.1:' + port;
  simulateWindows(t);
  t.mock.method(process, 'kill', () => true);
  const address = () => auto.recordedAddress(box.env, undefined, undefined, { startMs: HANG_MS, proofMs: HANG_MS });
  record(box, { url, nonce: 'b'.repeat(32), boot_ms: bootTime(), pid: process.pid + 1 });
  assert.equal(address() === null, true, 'a different instance');
  record(box, { url, nonce, boot_ms: bootTime() });
  assert.equal(address()?.url, url);
  record(box, { url, nonce, boot_ms: bootTime() - 86_400_000 });
  assert.equal(address() === null, true, 'an earlier boot');
});

/** A worker in place of record-proof.mjs: `body` runs with its `say` and the `codes`. */
function proofWorker(body) {
  seq += 1;
  const file = path.join(root, `proof-${seq}.mjs`);
  fs.writeFileSync(file, `
    import { workerData } from 'node:worker_threads';
    const { codes, state } = workerData;
    const say = (code) => { Atomics.store(state, 0, code); Atomics.notify(state, 0); };
    const rest = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
    ${body}
  `);
  return pathToFileURL(file);
}
const newNonce = () => randomBytes(16).toString('hex');

test('the time for the proof counts from when its worker runs: a slow start does not use '
  + 'it up', () => {
  const worker = proofWorker('rest(1500); say(codes.asking); say(codes.proved);');
  const limits = { startMs: HANG_MS, proofMs: 1000 };
  assert.equal(auto.recordProof('http://127.0.0.1:9', newNonce(), { worker, ...limits }), true);
});

test('a proof waits for its worker to start, and for the listener, only as long as each may '
  + 'take', async (t) => {
  // Each lookup returns by the one limit it may: the other only ends a hang.
  const unproved = (url, options) => {
    const began = Date.now();
    assert.equal(auto.recordProof(url, newNonce(), options), false);
    assert.ok(Date.now() - began < HANG_MS, 'not by the hang limit');
  };
  const resting = proofWorker('rest(Infinity);');
  unproved('http://127.0.0.1:9', { worker: resting, startMs: 200, proofMs: HANG_MS });
  // The shipped worker says that it runs; this listener takes the request and never answers.
  const silent = net.createServer(() => {});
  t.after(() => silent.close());
  await new Promise((resolve) => silent.listen(0, '127.0.0.1', resolve));
  unproved(`http://127.0.0.1:${silent.address().port}`, { startMs: HANG_MS, proofMs: 200 });
});

test('a Windows record is proved only where it changes the address', (t) => {
  const box = home();
  simulateWindows(t);
  t.mock.method(process, 'kill', () => true);
  // No worker is asked here: each wait for one ends at once, unproved.
  const waits = t.mock.method(Atomics, 'wait', () => 'timed-out');
  const running = (url) => {
    auto.resetAutostartMemo();
    record(box, { url, nonce: newNonce(), boot_ms: bootTime() });
  };
  const earlier = 'http://127.0.0.1:8765';
  running(auto.DEFAULT_URL);
  assert.deepEqual(auto.serviceUrl(box.env), { url: auto.DEFAULT_URL, source: 'default' });
  running(earlier);
  assert.deepEqual(auto.setAddress(earlier, box.env), { url: earlier, source: 'env' });
  assert.equal(waits.mock.callCount(), 0, 'the same address either way');
  assert.deepEqual(auto.serviceUrl(box.env), { url: auto.DEFAULT_URL, source: 'default' });
  assert.equal(waits.mock.callCount(), 1, 'another address than the default');
  running(auto.DEFAULT_URL);
  assert.deepEqual(auto.setAddress(earlier, box.env), { url: earlier, source: 'env' });
  assert.equal(waits.mock.callCount(), 2, 'another address than the one set');
});

test('a proof takes at most two thirds of the time a hook has left, its worker\'s start and '
  + 'the answer together', (t) => {
  t.after(() => endBy(Infinity));
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const asked = [];
  t.mock.method(Atomics, 'wait', (state, index, value, ms) => {
    asked.push(Math.round(ms));
    now += 500;
    return 'ok';
  });
  const worker = proofWorker('');
  const limits = (leftMs) => {
    asked.length = 0;
    endBy(now + leftMs);
    auto.recordProof('http://127.0.0.1:9', newNonce(), { worker });
    return [...asked];
  };
  assert.deepEqual(limits(Infinity), [2000, 750], 'a process with no limit of its own');
  assert.deepEqual(limits(30_000), [2000, 750]);
  assert.deepEqual(limits(1200), [800, 300], 'a session end');
  assert.deepEqual(limits(-1), [0, 0], 'no time is left');
});

test('one process keeps a listener\'s answer for a short while; another listener or record is '
  + 'asked anew', (t) => {
  const proving = proofWorker('say(codes.proved);');
  const refusing = proofWorker('say(codes.refused);');
  const url = 'http://127.0.0.1:9';
  const nonce = newNonce();
  const ask = (worker, at = url, held = nonce) => (
    auto.recordProof(at, held, { worker, startMs: HANG_MS, proofMs: HANG_MS }));
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  assert.equal(ask(proving), true);
  assert.equal(ask(refusing), true, 'the kept answer');
  now += 10_000;
  assert.equal(ask(refusing), false, 'asked again');
  assert.equal(ask(proving), false, 'a refusal is kept too');
  assert.equal(ask(proving, url, newNonce()), true, 'another record');
  assert.equal(ask(refusing, 'http://127.0.0.1:10'), false, 'another listener');
  auto.resetAutostartMemo();
  assert.equal(ask(proving, 'http://127.0.0.1:10'), true, 'forgotten');
});

test('the default address uses 28765 and an explicit earlier port stays 8765', () => {
  assert.equal(auto.DEFAULT_PORT, 28765);
  assert.equal(auto.DEFAULT_URL, 'http://127.0.0.1:28765');
  const box = home();
  const settings = resolveSettings({}, box.env, {});
  assert.equal(settings.url, 'http://127.0.0.1:28765');
  assert.equal(settings.urlSource, 'default');
  assert.equal(settings.localService.port, 28765);
  const old = resolveSettings({}, { ...box.env, QUOTEMEM_URL: 'http://127.0.0.1:8765' }, {});
  assert.equal(old.url, 'http://127.0.0.1:8765');
  assert.equal(old.urlSource, 'env');
  assert.equal(old.localService.port, 8765);
});

test('on POSIX, a live record is used on both ports and the earlier default follows it', { skip: windows }, () => {
  const box = home();
  record(box, { url: 'http://127.0.0.1:8765' });
  const followed = resolveSettings({}, box.env, {});
  assert.equal(followed.url, 'http://127.0.0.1:8765');
  assert.equal(followed.urlSource, 'recorded');
  assert.equal(followed.localService.port, 8765);
  record(box, { url: 'http://[::1]:28765' });
  assert.equal(resolveSettings({}, box.env, {}).url, 'http://[::1]:28765');
  record(box, { url: 'http://127.0.0.1:28765' });
  for (const written of ['http://127.0.0.1:8765', 'http://localhost:8765/', 'http://[::1]:8765']) {
    const earlier = resolveSettings({}, { ...box.env, QUOTEMEM_URL: written }, {});
    assert.equal(earlier.url, 'http://127.0.0.1:28765', `${written} names the service on this computer`);
    assert.equal(earlier.urlSource, 'recorded');
  }
  for (const other of ['http://127.0.0.1:9000', 'http://127.0.0.1:8765/v1', 'https://127.0.0.1:8765', 'http://memory.example:8765']) {
    const set = resolveSettings({}, { ...box.env, QUOTEMEM_URL: other }, {});
    assert.equal(set.urlSource, 'env', other);
    assert.equal(set.url, other, other);
  }
  // Another port: the plugins need QUOTEMEM_URL for it (doctor says so).
  record(box, { url: 'http://127.0.0.1:9000' });
  assert.equal(auto.recordedAddress(box.env)?.url, 'http://127.0.0.1:9000');
  assert.equal(resolveSettings({}, box.env, {}).url, auto.DEFAULT_URL);
});

test('a record that may not redirect the plugins is ignored: not this computer, not plain, not private, stale, a link, too large', async () => {
  const box = home();
  const cases = [
    [{ url: 'http://memory.example:28765' }],
    [{ url: 'http://localhost:28765' }],
    [{ url: 'https://127.0.0.1:28765' }],
    [{ url: 'http://127.0.0.1:28765/x' }],
    [{ url: 'http://127.0.0.1:28765\\.evil.example' }],
    [{ url: 'http://127.0.0.1:99999' }],
    [{ url: 'http://127.0.0.1:08765' }],
    [{ url: 'http://127.0.0.1:28765', pid: '1' }],
    [{ url: 'http://127.0.0.1:28765', pid: await deadPid() }],
  ];
  if (!windows) cases.push([{ url: 'http://127.0.0.1:28765' }, 0o644], [{ url: 'http://127.0.0.1:28765' }, 0o620]);
  // Another user's process with the recorded pid (a reused pid) is not the service that wrote it.
  if (!windows && process.getuid?.() !== 0) cases.push([{ url: 'http://127.0.0.1:28765', pid: 1 }]);
  for (const [fields, mode] of cases) {
    record(box, fields, mode);
    assert.equal(auto.recordedAddress(box.env), null, JSON.stringify([fields, mode]));
    assert.equal(resolveSettings({}, box.env, {}).urlSource, 'default');
  }
  const file = path.join(box.dataDir, auto.RECORD_FILE);
  fs.writeFileSync(file, `${JSON.stringify({ url: 'http://127.0.0.1:8765', pid: process.pid })}${' '.repeat(5000)}`, { mode: 0o600 });
  assert.equal(auto.recordedAddress(box.env), null, 'too large');
  fs.writeFileSync(file, '{not json', { mode: 0o600 });
  assert.equal(auto.recordedAddress(box.env), null, 'not JSON');
  if (!windows) {
    fs.rmSync(file);
    const target = path.join(box.dir, 'elsewhere.json');
    fs.writeFileSync(target, JSON.stringify({ url: 'http://127.0.0.1:8765', pid: process.pid }), { mode: 0o600 });
    fs.symlinkSync(target, file);
    assert.equal(auto.recordedAddress(box.env), null, 'a link');
  }
});

// Linux: a process's start in clock ticks since boot, as the service records its own.
function startTicks(pid) {
  if (process.platform !== 'linux') return null;
  try {
    const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf8');
    return Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]);
  } catch {
    return null;
  }
}

test('on POSIX, a record is ignored when its pid is reused or after a reboot', { skip: windows }, () => {
  const box = home();
  const sleeper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  try {
    // The live process as the writer: the record is written after it started.
    const ticks = startTicks(sleeper.pid);
    const written = Date.now();
    record(box, { url: 'http://127.0.0.1:8765', pid: sleeper.pid, started_at_ms: written, boot_ms: bootTime(), ...(ticks === null ? {} : { start_ticks: ticks }) });
    assert.equal(auto.recordedAddress(box.env)?.url, 'http://127.0.0.1:8765');
    // A record written well before that process started, by an earlier one with its pid
    // (a service stopped without removing it).
    record(box, { url: 'http://127.0.0.1:8765', pid: sleeper.pid, started_at_ms: written - 600_000, boot_ms: bootTime(), ...(ticks === null ? {} : { start_ticks: ticks + 1 }) });
    assert.equal(auto.recordedAddress(box.env), null);
    assert.equal(resolveSettings({}, box.env, {}).url, auto.DEFAULT_URL);
    assert.equal(resolveSettings({}, { ...box.env, QUOTEMEM_URL: 'http://127.0.0.1:8765' }, {}).url, 'http://127.0.0.1:8765');
  } finally {
    stopChild(sleeper);
  }
  record(box, { url: 'http://127.0.0.1:8765', pid: process.pid, boot_ms: bootTime() });
  assert.equal(auto.recordedAddress(box.env)?.url, 'http://127.0.0.1:8765');
  record(box, { url: 'http://127.0.0.1:8765', pid: process.pid, boot_ms: bootTime() - 86_400_000 });
  assert.equal(auto.recordedAddress(box.env), null, 'a record from an earlier boot');
});

test('the record is read on Windows paths: the data folder under USERPROFILE, QUOTEMEM_DATA_DIR with ~', { skip: !windows && 'Windows only' }, () => {
  const box = home();
  fs.writeFileSync(path.join(box.dir, '.quotemem', 'service.env'), 'QUOTEMEM_DATA_DIR=~\\data\n', { mode: 0o600 });
  record(box, { url: 'http://127.0.0.1:8765' });
  const env = { ...box.env, HOME: 'C:\\not-this-home' };
  assert.equal(auto.serviceDataDir(env), box.dataDir);
  assert.equal(auto.recordedAddress(env), null);
  assert.equal(resolveSettings({}, env, {}).url, auto.DEFAULT_URL);
});

test('after an upgrade, a running service the plugins of an earlier release started on 8765 is used, not refused as another address', async () => {
  const box = home({ uvx: true });
  // A stand-in for that service: its command line is a QuoteMem service's.
  const service = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
  try {
    const lock = path.join(box.dir, '.quotemem', 'service.lock');
    fs.writeFileSync(lock, JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'old', url: 'http://127.0.0.1:8765', release: '0.3.5', boot: bootTime() }), { mode: 0o600 });
    const settings = resolveSettings({}, box.env, {});
    assert.equal(settings.url, 'http://127.0.0.1:8765');
    assert.equal(settings.urlSource, 'started');
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(settings, { env: box.env, log: memoryLog() }).state, 'starting');
    // A service the plugins started on another port still needs QUOTEMEM_URL in this tool.
    fs.writeFileSync(lock, JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'other', url: 'http://127.0.0.1:9000', release: '0.3.5', boot: bootTime() }), { mode: 0o600 });
    const elsewhere = resolveSettings({}, box.env, {});
    assert.equal(elsewhere.url, auto.DEFAULT_URL);
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(elsewhere, { env: box.env, log: memoryLog() }).state, 'other-url');
  } finally {
    stopChild(service);
    await waitFor(() => ended(service), 5000, 'the stand-in service');
  }
});

/** A spawnFn that records the uvx arguments and gives a stand-in service's pid. */
function fakeSpawn(service, calls) {
  return (_command, args) => {
    calls.push(args);
    return { pid: service.pid, on() {}, unref() {} };
  };
}

function standIn() {
  return spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
}

test('QUOTEMEM_URL on the earlier default address and no QUOTEMEM_URL share one service, whichever tool starts it', async () => {
  const services = [standIn(), standIn()];
  try {
    // The tool with QUOTEMEM_URL=http://127.0.0.1:8765 starts first: the service listens on 8765, and the other tool follows it there.
    const first = home({ uvx: true });
    const set = { ...first.env, QUOTEMEM_URL: 'http://127.0.0.1:8765' };
    const explicit = resolveSettings({}, set, {});
    assert.equal(explicit.url, 'http://127.0.0.1:8765');
    assert.equal(explicit.urlSource, 'env');
    const calls = [];
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(explicit, { env: set, log: memoryLog(), spawnFn: fakeSpawn(services[0], calls), platform: 'linux' }).state, 'started');
    assert.deepEqual(calls[0].slice(-2), ['--port', '8765']);
    const follower = resolveSettings({}, first.env, {});
    assert.equal(follower.url, 'http://127.0.0.1:8765');
    assert.equal(follower.urlSource, 'started');

    // The tool without QUOTEMEM_URL starts first: the service listens on 28765, and the tool with the earlier default address uses it there.
    const second = home({ uvx: true });
    const set2 = { ...second.env, QUOTEMEM_URL: 'http://127.0.0.1:8765' };
    const before = resolveSettings({}, set2, {});
    const plain = resolveSettings({}, second.env, {});
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(plain, { env: second.env, log: memoryLog(), spawnFn: fakeSpawn(services[1], calls), platform: 'linux' }).state, 'started');
    assert.deepEqual(calls[1].slice(-2), ['quotemem', 'serve']);
    const after = resolveSettings({}, set2, {});
    assert.equal(after.url, 'http://127.0.0.1:28765');
    assert.equal(after.urlSource, 'started');
    // A call that looked the address up before that start finds 8765 refused: memory is starting, not off.
    auto.resetAutostartMemo();
    const meanwhile = auto.ensureService(before, { env: set2, log: memoryLog(), spawnFn: fakeSpawn(services[1], calls), platform: 'linux' });
    assert.equal(meanwhile.state, 'starting');
    assert.equal(calls.length, 2, 'no second service is started');
    // Any other QUOTEMEM_URL is still another address.
    const nine = resolveSettings({}, { ...second.env, QUOTEMEM_URL: 'http://127.0.0.1:9000' }, {});
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(nine, { env: second.env, log: memoryLog(), spawnFn: fakeSpawn(services[1], calls), platform: 'linux' }).state, 'other-url');
  } finally {
    for (const service of services) stopChild(service);
    for (const service of services) await waitFor(() => ended(service), 5000, 'the stand-in service');
  }
});

test('a Windows start records its service when the lock is busy for a second', (t) => {
  const box = home({ uvx: true });
  const settings = resolveSettings({}, box.env, {});
  const lock = path.join(box.dir, '.quotemem', 'service.lock');
  const rename = fs.renameSync;
  let waited = 0;
  let starts = 0;
  const spawnFn = () => {
    starts++;
    simulateWindows(t);
    t.mock.method(Atomics, 'wait', (_array, _index, _value, ms) => { waited += ms; });
    t.mock.method(fs, 'renameSync', (from, to) => {
      if (to === lock && waited < 1200) throw Object.assign(new Error('busy'), { code: 'EPERM' });
      rename(from, to);
    });
    return { started: true };
  };
  auto.resetAutostartMemo();
  const result = auto.ensureService(settings, { env: box.env, spawnFn });
  assert.equal(result.state, 'started');
  assert.equal(starts, 1);
  assert.equal(JSON.parse(fs.readFileSync(lock, 'utf8')).url, auto.DEFAULT_URL);
});

test('a service a tool followed is started again on the default address once it is gone', async () => {
  const service = standIn();
  try {
    const box = home({ uvx: true });
    const lock = path.join(box.dir, '.quotemem', 'service.lock');
    for (const urlSource of ['recorded', 'started']) {
      fs.rmSync(lock, { force: true });
      const followed = { ...resolveSettings({}, box.env, {}), url: 'http://127.0.0.1:8765', urlSource };
      followed.localService = auto.localService(box.env, followed.url);
      const calls = [];
      auto.resetAutostartMemo();
      const result = auto.ensureService(followed, { env: box.env, log: memoryLog(), spawnFn: fakeSpawn(service, calls), platform: 'linux' });
      assert.equal(result.state, 'started', urlSource);
      assert.equal(result.url, auto.DEFAULT_URL, urlSource);
      assert.deepEqual(calls[0].slice(-2), ['quotemem', 'serve'], `${urlSource}: no --port`);
      assert.equal(JSON.parse(fs.readFileSync(lock, 'utf8')).url, auto.DEFAULT_URL, urlSource);
    }
  } finally {
    stopChild(service);
    await waitFor(() => ended(service), 5000, 'the stand-in service');
  }
});

test('one owner on 28765 and 8765: what was queued for the earlier default address is this service\'s', () => {
  for (const host of ['127.0.0.1', 'localhost', '[::1]']) {
    assert.equal(ownerKey(`http://${host}:28765`, 'quei'), ownerKey(`http://${host}:8765`, 'quei'), host);
  }
  assert.notEqual(ownerKey('http://127.0.0.1:9000', 'quei'), ownerKey('http://127.0.0.1:8765', 'quei'));
  assert.notEqual(ownerKey('http://memory.example:28765', 'quei'), ownerKey('http://memory.example:8765', 'quei'));
  assert.notEqual(ownerKey('http://127.0.0.1:28765', 'quei'), ownerKey('http://127.0.0.1:28765', 'other'));
  const stateDir = tempDir('qm-address-queue-');
  const base = { stateDir, userId: 'quei', token: TOKEN, authMode: 'bearer' };
  const before = new DiskQueue({ ...base, url: 'http://127.0.0.1:8765' }, memoryLog());
  before.enqueue([{ kind: 'add', request_id: 'r-before-upgrade', body: { user_id: 'quei', session_id: 's', messages: [] }, url: 'http://127.0.0.1:8765', created: Date.now(), attempts: 0, nextAt: 0 }]);
  const after = new DiskQueue({ ...base, url: 'http://127.0.0.1:28765' }, memoryLog());
  assert.equal(after.owner, before.owner);
  assert.deepEqual(after.entries().map((entry) => entry.key), before.entries().map((entry) => entry.key));
  assert.ok(after.has('r-before-upgrade'));
});

// Only the two default ports can be followed from a service record.
async function defaultStub(t, handlers) {
  try {
    return await stubServer(handlers, auto.DEFAULT_PORT);
  } catch (error) {
    if (error.code !== 'EADDRINUSE') throw error;
    t.skip(`port ${auto.DEFAULT_PORT} is in use on this computer`);
    return null;
  }
}

test('a second stub reports that the first one holds its port', async (t) => {
  const first = await stubServer();
  t.after(() => first.close());
  await assert.rejects(stubServer({}, first.port), { code: 'EADDRINUSE' });
});

test('MCP looks up each call and returns to the default after the service stops', async (t) => {
  const stub = await defaultStub(t, {
    '/memory/search': () => ({
      status: 200, body: { data: [HIT('01JX0000000000000000000009', 'I live in Lisbon.',
        { score: 0.9 })] },
    }),
  });
  if (!stub) return;
  const box = home();
  fs.writeFileSync(path.join(box.dataDir, 'token'), `${TOKEN}\n`, { mode: 0o600 });
  // The service on 8765 that the server first finds, which then stops.
  const sleeper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  record(box, { url: 'http://127.0.0.1:8765', pid: sleeper.pid });
  const child = spawn(process.execPath, [SERVER], { env: { ...box.env, QUOTEMEM_AUTOSTART: '0' }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  const send = (message) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
  try {
    send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } });
    await waitFor(() => out.includes('"id":1'), 8000, 'initialize');
    stopChild(sleeper);
    await waitFor(() => ended(sleeper), 5000, 'the recorded service to stop');
    send({ id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live?' } } });
    await waitFor(() => out.includes('"id":2'), 8000, 'the tool answer');
    assert.match(out.split('\n').find((line) => line.includes('"id":2')), /Lisbon/);
    assert.equal(stub.of('/memory/search').length, 1);
  } finally {
    child.kill();
    stopChild(sleeper);
    await stub.close();
  }
});

test('the MCP server with QUOTEMEM_URL on the earlier default address uses the service on this computer where it runs', async (t) => {
  const nonce = 'a'.repeat(32);
  const stub = await defaultStub(t, {
    '/agent/listener': (_body, { headers }) => {
      const challenge = headers['x-quotemem-challenge'];
      const proof = listenerProof(TOKEN, '127.0.0.1', auto.DEFAULT_PORT, challenge);
      const addressProof = createHmac('sha256', nonce)
        .update('quotemem-address-proof\0' + challenge).digest('hex');
      return {
        status: 200, body: { proof },
        headers: { 'x-quotemem-address-proof': addressProof },
      };
    },
    '/memory/search': () => ({
      status: 200,
      body: { data: [HIT('01JX0000000000000000000010', 'I live in Porto.', { score: 0.9 })] },
    }),
  });
  if (!stub) return;
  const box = home();
  fs.writeFileSync(path.join(box.dataDir, 'token'), `${TOKEN}\n`, { mode: 0o600 });
  const sleeper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  const child = spawn(process.execPath, [SERVER], { env: { ...box.env, QUOTEMEM_AUTOSTART: '0', QUOTEMEM_URL: 'http://127.0.0.1:8765' }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  const send = (message) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
  try {
    send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } });
    await waitFor(() => out.includes('"id":1'), 8000, 'initialize');
    // Another tool's service starts on the default port after this server did.
    record(box, { url: auto.DEFAULT_URL, pid: sleeper.pid, nonce });
    send({ id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live?' } } });
    await waitFor(() => out.includes('"id":2'), 8000, 'the tool answer');
    assert.match(out.split('\n').find((line) => line.includes('"id":2')), /Porto/);
    assert.equal(stub.of('/memory/search').length, 1);
  } finally {
    child.kill();
    stopChild(sleeper);
    await stub.close();
  }
});

test('the MCP server and the hooks use one address, and so one owner, for QUOTEMEM_URL on the earlier default address however it is written', async (t) => {
  const box = home();
  const written = 'HTTP://127.0.0.1:8765/';
  const settings = resolveSettings({}, { ...box.env, QUOTEMEM_URL: written }, {});
  assert.equal(settings.url, 'http://127.0.0.1:8765');
  // Observe the destination on the listener, never through a log of its address.
  let contacted = false;
  const probe = net.createServer((socket) => { contacted = true; socket.destroy(); });
  const free = await new Promise((resolve) => {
    probe.once('error', () => resolve(false))
      .listen(auto.EARLIER_DEFAULT_PORT, '127.0.0.1', () => resolve(true));
  });
  t.after(() => probe.close());
  if (!free) {
    t.skip(`port ${auto.EARLIER_DEFAULT_PORT} is in use on this computer`);
    return;
  }
  fs.writeFileSync(path.join(box.dataDir, 'token'), `${TOKEN}\n`, { mode: 0o600 });
  const child = spawn(process.execPath, [SERVER], { env: { ...box.env, QUOTEMEM_AUTOSTART: '0', QUOTEMEM_URL: written }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  let log = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { log += d; });
  const send = (message) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
  try {
    send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } });
    await waitFor(() => out.includes('"id":1'), 8000, 'initialize');
    send({ id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live?' } } });
    await waitFor(() => out.includes('"id":2'), 8000, 'the tool answer');
    assert.equal(contacted, true);
    assert.ok(!log.includes(settings.url));
  } finally {
    child.kill();
  }
});

for (const written of [null, 'HTTP://127.0.0.1:8765/']) {
  test(`the MCP server on the address the service recorded (QUOTEMEM_URL ${written ?? 'unset'}) notes the secrets switch for the hooks too, and its next start describes the add tool by it`, async (t) => {
    const nonce = 'b'.repeat(32);
    let kept = true;
    const stub = await defaultStub(t, {
      '/agent/listener': (_body, { headers }) => {
        const challenge = headers['x-quotemem-challenge'];
        const proof = listenerProof(TOKEN, '127.0.0.1', auto.DEFAULT_PORT, challenge);
        const addressProof = createHmac('sha256', nonce)
          .update('quotemem-address-proof\0' + challenge).digest('hex');
        return {
          status: 200, body: { proof },
          headers: { 'x-quotemem-address-proof': addressProof },
        };
      },
      '/memory/search': () => ({
        status: 200,
        body: { data: [HIT('01JX0000000000000000000011', 'I live in Porto.', { score: 0.9 })] },
        headers: kept ? { 'x-quotemem-secrets': 'kept' } : {},
      }),
    });
    if (!stub) return;
    const box = home();
    fs.writeFileSync(path.join(box.dataDir, 'token'), `${TOKEN}\n`, { mode: 0o600 });
    const sleeper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
    record(box, { url: auto.DEFAULT_URL, pid: sleeper.pid, nonce });
    const env = { ...box.env, QUOTEMEM_AUTOSTART: '0', ...(written ? { QUOTEMEM_URL: written } : {}) };
    const session = async (message) => {
      const child = spawn(process.execPath, [SERVER], { env, stdio: ['pipe', 'pipe', 'pipe'] });
      let out = '';
      child.stdout.on('data', (d) => { out += d; });
      const send = (m) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...m })}\n`);
      try {
        send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } });
        await waitFor(() => out.includes('"id":1'), 8000, 'initialize');
        send({ id: 2, ...message });
        await waitFor(() => out.includes('"id":2'), 8000, message.method);
        return JSON.parse(out.split('\n').find((line) => line.includes('"id":2'))).result;
      } finally {
        child.kill();
      }
    };
    const described = async () => (await session({ method: 'tools/list', params: {} })).tools.find((tool) => tool.name === 'quotemem_add').description;
    const search = () => session({ method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live?' } } });
    // The hooks' view, from a process of their own: on Windows a record is followed once its
    // listener proves the nonce, and the listener here answers only while this process runs.
    const hooks = async () => {
      const child = spawn(process.execPath, ['--input-type=module', '-e', `
        const { resolveSettings } = await import(${JSON.stringify(pathToFileURL(path.join(CORE, 'config.mjs')).href)});
        const { keepsSecrets } = await import(${JSON.stringify(pathToFileURL(path.join(CORE, 'secrets.mjs')).href)});
        const settings = resolveSettings({}, process.env, {});
        process.stdout.write(JSON.stringify({ url: settings.url, keeps: keepsSecrets(settings) }));
      `], { env, stdio: ['ignore', 'pipe', 'inherit'] });
      let out = '';
      child.stdout.on('data', (d) => { out += d; });
      await new Promise((resolve) => child.once('exit', resolve));
      return JSON.parse(out);
    };
    try {
      assert.match(await described(), /Leave out passwords, keys and tokens unless the user asks/);
      assert.match((await search()).content[0].text, /Porto/);
      assert.deepEqual(await hooks(), { url: auto.DEFAULT_URL, keeps: true }, 'the hooks read what the MCP server noted');
      assert.match(await described(), /Leave out passwords, keys and tokens unless the user asks/);
      kept = false;
      await search();
      assert.deepEqual(await hooks(), { url: auto.DEFAULT_URL, keeps: false });
      assert.match(await described(), /Leave out passwords, keys and tokens unless the user asks/);
      assert.equal(stub.of('/memory/search').length, 2);
    } finally {
      stopChild(sleeper);
      await stub.close();
    }
  });
}
