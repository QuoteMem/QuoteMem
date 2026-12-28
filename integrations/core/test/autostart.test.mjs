#!/usr/bin/env node
// Starting the local memory service on demand (core/autostart.mjs), with a
// stub `uvx` that records each start and plays the service. Every test uses a
// temp HOME, so nothing outside the temp folder is read or written, and no
// real uvx or service is ever started.
//
//   node --test integrations/core/test/autostart.test.mjs
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import {
  CORE, DOWN_URL, HIT, ended, formerOwner, freePort, memoryLog, ownProcesses, sleep, stopChild, stopOwn,
  sendersEnded, shortHome, tempDir, waitFor,
} from './helpers.mjs';

const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const configModule = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const { resolveSettings } = configModule;
const { resolveToken, serviceToken } = await import(pathToFileURL(path.join(CORE, 'token.mjs')).href);
const { postJson } = await import(pathToFileURL(path.join(CORE, 'http.mjs')).href);
const { HookMemory } = await import(pathToFileURL(path.join(CORE, 'hooks.mjs')).href);
const { buildJobs } = await import(pathToFileURL(path.join(CORE, 'capture.mjs')).href);
const { DiskQueue, runFlusher } = await import(
  pathToFileURL(path.join(CORE, 'diskqueue.mjs')).href);
const { MEMORY_OFF_HEADER, SETUP_HEADER, UNAVAILABLE_HEADER } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
// What a user should never see in a reply when the service is down: the
// notes the model relays name no command, variable, address or error code.
const NOISE = /ECONNREFUSED|not reachable|无法连接|连不上|拒绝连接|quotemem serve|aml (agent )?serve|QUOTEMEM_|quotemem_|127\.0\.0\.1:\d+|\bhook/i;
const CLI = path.resolve(CORE, '..', 'cli', 'quotemem.mjs');
const SERVER = path.resolve(CORE, '..', 'dsh', 'server.mjs');

const root = tempDir('qm-auto-');
const windows = process.platform === 'win32';
// On Windows a start waits for PowerShell (spawnDetached).
const AT_ONCE_MS = windows ? 6000 : 1500;
const LAUNCH_MS = windows ? 10_000 : 3000;
// What the tests started themselves, stopped through their handles; and,
// at the end, every process still running from this file's temp folder
// (the stubs the plugins started), found by its command line. Never a pid
// kept from earlier: Windows gives the pid of a stopped stub to the next
// process it starts, and stopping that pid would end another test file's
// hook or flusher.
const children = new Set();
const mark = path.basename(root);
after(() => {
  for (const child of children) stopChild(child);
  stopOwn(mark);
});
/** A process this test file started (stopped at the end if it still runs). */
function held(child) {
  children.add(child);
  return child;
}

// A pid no process has now: that of a program that ran and ended (Windows
// may give it to another process at once; then the next one is tried).
function freePid() {
  const taken = (pid) => {
    try {
      process.kill(pid, 0);
      return true;
    } catch (error) {
      return error.code === 'EPERM';
    }
  };
  for (let attempt = 0; attempt < 20; attempt += 1) {
    const pid = Number(spawnSync(process.execPath, ['-e', 'console.log(process.pid)'], { encoding: 'utf8' }).stdout.trim());
    if (Number.isInteger(pid) && pid > 0 && !taken(pid)) return pid;
  }
  throw new Error('no free pid found');
}

// The stub `uvx`: records its pid and arguments, then (after STUB_DELAY_MS)
// plays the service on the port it was given: it writes its token to the
// data folder and answers /health and /memory/search for that token only.
const STUB_HIT = JSON.stringify({ data: [HIT('01JX0000000000000000000009', 'I live in Lisbon.', { score: 0.9 })] });
const STORE_REASON = 'Store refused. See docs/service.md#start-fresh.';
const STUB = `const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const args = process.argv.slice(2);
const message = ${JSON.stringify(STORE_REASON)};
if (args.includes('check')) {
  const data = args[args.indexOf('--data-dir') + 1];
  if (args[0] === '--offline' && args.includes('--store-only')
      && fs.existsSync(path.join(data, 'workspace', 'memory.db'))) {
    console.error(JSON.stringify({ status: 'failed', code: 'schema_mismatch', message }));
  }
  process.exit(1);
}
fs.appendFileSync(process.env.STUB_RECORD, JSON.stringify({ pid: process.pid, args, noProxy: process.env.NO_PROXY ?? null, settingsFile: process.env.QUOTEMEM_SETTINGS_FILE ?? null }) + '\\n');
const port = args.includes('--port') ? Number(args[args.indexOf('--port') + 1]) : 28765;
function serve() {
  // STUB_REFUSE: a value of service.env is wrong; the service says which and ends (core/settings_table.py).
  if (process.env.STUB_REFUSE) {
    const { path: file } = JSON.parse(process.env.QUOTEMEM_SETTINGS_FILE);
    process.stderr.write(JSON.stringify({ status: 'failed', code: 'schema_invalid', message: 'QUOTEMEM_TRAY is on or off. Correct it in ' + file }) + '\\n', () => process.exit(1));
    return;
  }
  if (process.env.STUB_MODE === 'hang') { setInterval(() => {}, 1000); return; }
  const dataDir = process.env.QUOTEMEM_DATA_DIR;
  if (process.env.STUB_MODE === 'old-store'
      && fs.existsSync(path.join(dataDir, 'workspace', 'memory.db'))) {
    const refusal = { status: 'failed', code: 'schema_mismatch', message, upgrade: message };
    process.stderr.write(JSON.stringify(refusal) + '\\n', () => process.exit(1));
    return;
  }
  fs.mkdirSync(dataDir, { recursive: true });
  fs.writeFileSync(path.join(dataDir, 'token'), 'stub-service-token-77\\n', { mode: 0o600 });
  const opensAt = Date.now() + Number(process.env.STUB_OPENING_MS || 0);
  // STUB_FAIL_MS: the store cannot open; the service ends that long after the port is bound.
  if (process.env.STUB_FAIL_MS) setTimeout(() => process.exit(1), Number(process.env.STUB_FAIL_MS));
  http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      const ok = req.headers.authorization === 'Bearer stub-service-token-77';
      if (process.env.STUB_SEEN) fs.appendFileSync(process.env.STUB_SEEN, JSON.stringify({ pid: process.pid, mode: process.env.STUB_MODE || 'current', url: req.url, auth: req.headers.authorization !== undefined, body: body.length }) + '\\n');
      // The listener check: the proof of the current service; one from before the check (STUB_MODE=old) has no such route.
      if (req.url === '/agent/listener') {
        if (process.env.STUB_MODE === 'old') { res.writeHead(404, { 'content-type': 'application/json' }); res.end('{"code":"not_found"}'); return; }
        const address = String(req.socket.localAddress).replace(/^::ffff:/, '');
        const proof = crypto.createHmac('sha256', 'stub-service-token-77').update('quotemem-listener-proof\\0' + address + '\\0' + req.socket.localPort + '\\0' + req.headers['x-quotemem-challenge']).digest('hex');
        res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify({ proof }));
        return;
      }
      if (req.url === '/health') { res.writeHead(200, { 'content-type': 'application/json' }); res.end('{"status":"ok"}'); return; }
      if (req.url === '/agent/ready') {
        // STUB_OPENING_MS: the store opens that long after the port is bound (503, as the agent service answers then).
        const opening = Date.now() < opensAt;
        res.writeHead(opening ? 503 : 200, { 'content-type': 'application/json' });
        res.end(opening ? '{"ready":false,"phase":"opening"}' : '{"ready":true}');
        return;
      }
      if (!ok) { res.writeHead(401, { 'content-type': 'application/json' }); res.end('{"code":"authentication_failed"}'); return; }
      if (req.url === '/memory/search') {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(${JSON.stringify(STUB_HIT)});
        return;
      }
      res.writeHead(202, { 'content-type': 'application/json' }); res.end('{}');
    });
  }).listen(port, '127.0.0.1', () => {
    const suffix = process.env.STUB_MODE === 'old' ? '.old-listening' : '.listening';
    fs.writeFileSync(process.env.STUB_RECORD + suffix, String(port));
  });
}
if (process.env.STUB_HOLD === '1') {
  const gate = setInterval(() => {
    if (!fs.existsSync(process.env.STUB_RECORD + '.release')) return;
    clearInterval(gate);
    serve();
  }, 20);
} else {
  setTimeout(serve, Number(process.env.STUB_DELAY_MS || 0));
}
`;

// Windows: QuoteMem runs uvx.exe only (a .cmd needs a shell), so the stub
// there is a small console program, built once with the C# compiler
// Windows ships (PowerShell's Add-Type). It runs Node on uvx.cjs, next to
// it, with its own arguments, and exits with Node's code.
const SHIM_SOURCE = `using System;
using System.Diagnostics;
using System.IO;
using System.Text;
public static class UvxStub {
  public static int Main(string[] args) {
    StringBuilder line = new StringBuilder(Quote(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "uvx.cjs")));
    foreach (string arg in args) { line.Append(' '); line.Append(Quote(arg)); }
    ProcessStartInfo info = new ProcessStartInfo(@"${process.execPath.replace(/"/g, '""')}", line.ToString());
    info.UseShellExecute = false;
    using (Process child = Process.Start(info)) { child.WaitForExit(); return child.ExitCode; }
  }
  static string Quote(string arg) {
    if (arg.Length > 0 && arg.IndexOfAny(new char[] { ' ', '\\t', '"' }) < 0) return arg;
    StringBuilder out_ = new StringBuilder("\\"");
    int slashes = 0;
    foreach (char c in arg) {
      if (c == '\\\\') { slashes++; continue; }
      out_.Append('\\\\', c == '"' ? slashes * 2 + 1 : slashes);
      slashes = 0;
      out_.Append(c);
    }
    out_.Append('\\\\', slashes * 2);
    out_.Append('"');
    return out_.ToString();
  }
}
`;
let shim = null;
function windowsShim() {
  if (shim) return shim;
  const source = path.join(root, 'uvx-stub.cs');
  const exe = path.join(root, 'uvx-stub.exe');
  fs.writeFileSync(source, SHIM_SOURCE);
  const build = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    'Add-Type -TypeDefinition ([IO.File]::ReadAllText($env:SHIM_SOURCE)) -OutputAssembly $env:SHIM_EXE -OutputType ConsoleApplication'],
  { env: { ...process.env, SHIM_SOURCE: source, SHIM_EXE: exe }, encoding: 'utf8', windowsHide: true, timeout: 120_000 });
  if (build.status !== 0 || !fs.existsSync(exe)) throw new Error(`could not build the uvx stub: ${build.stderr || build.error?.code}`);
  shim = exe;
  return exe;
}

/** The stub uvx in `bin` that runs `script` (Node, CommonJS); returns its path. */
function writeUvx(bin, script) {
  return writeProgram(bin, 'uvx', script);
}

/**
 * A program `name` in `dir` that runs `script` (Node, CommonJS): `name` on
 * POSIX, `name.exe` (the shim, running uvx.cjs beside it) on Windows.
 */
function writeProgram(dir, name, script) {
  fs.mkdirSync(dir, { recursive: true });
  if (!windows) {
    fs.writeFileSync(path.join(dir, name), `#!${process.execPath}\n${script}`, { mode: 0o755 });
    return path.join(dir, name);
  }
  fs.copyFileSync(windowsShim(), path.join(dir, `${name}.exe`));
  fs.writeFileSync(path.join(dir, 'uvx.cjs'), script);
  return path.join(dir, `${name}.exe`);
}

// Windows keeps no POSIX mode bits (setup restricts nothing by mode there).
function assertMode(file, mode, message) {
  if (!windows) assert.equal(fs.statSync(file).mode & 0o777, mode, message);
}

let seq = 0;
// The memory name setup saves when none is given or saved: the OS user name.
function withoutName(values) {
  const { QUOTEMEM_USER_ID: user, ...rest } = values;
  assert.equal(user, configModule.osUser() || 'default', 'the memory name setup saved');
  return rest;
}

/** A temp HOME with a stub uvx; `setup` writes ~/.quotemem/service.env. */
function sandbox({ setup = true, serviceEnv = {} } = {}) {
  seq += 1;
  const home = path.join(root, `home-${seq}`);
  const bin = path.join(home, 'bin');
  fs.mkdirSync(bin, { recursive: true });
  const uvx = writeUvx(bin, STUB);
  const record = path.join(home, 'starts.jsonl');
  const dataDir = path.join(home, 'data');
  if (setup) {
    fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true, mode: 0o700 });
    const lines = Object.entries({ STUB_RECORD: record, QUOTEMEM_DATA_DIR: dataDir, QUOTEMEM_CHAT_API_KEY: 'sk-never-printed-1', ...serviceEnv })
      .map(([k, v]) => `${k}=${v}`);
    fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), `${lines.join('\n')}\n`, { mode: 0o600 });
  }
  return { home, bin, uvx, record, dataDir };
}

function starts(box) {
  try {
    return fs.readFileSync(box.record, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}

async function releaseStub(box, port) {
  const listening = `${box.record}.listening`;
  assert.equal(fs.existsSync(listening), false, 'the caller returned while the stub was held');
  fs.writeFileSync(`${box.record}.release`, '');
  await waitFor(() => {
    if (!fs.existsSync(listening)) return false;
    return fs.readFileSync(listening, 'utf8') === String(port);
  }, 60_000, 'the stub listening file');
}

function envOf(box, port, extra = {}) {
  return {
    HOME: box.home, USERPROFILE: box.home,
    PATH: `${box.bin}${path.delimiter}${process.env.PATH}`,
    QUOTEMEM_URL: `http://127.0.0.1:${port}`,
    QUOTEMEM_USER_ID: 'quei',
    QUOTEMEM_STATE_DIR: path.join(box.home, 'state'),
    ...extra,
  };
}

/** One plugin call in its own process (a hook): POST /memory/search, print what happened. */
const CALLER = `
const [core, envJson] = process.argv.slice(1);
const env = JSON.parse(envJson);
Object.assign(process.env, env);
const { resolveSettings } = await import(core + '/config.mjs');
const { postJson } = await import(core + '/http.mjs');
const settings = resolveSettings({}, process.env, {});
const t0 = Date.now();
try {
  const r = await postJson(settings, '/memory/search', { user_id: 'quei', query: 'where do I live?' });
  console.log(JSON.stringify({ status: r.status, ms: Date.now() - t0 }));
} catch (e) {
  console.log(JSON.stringify({ error: e.code, autostart: e.autostart ?? null, ms: Date.now() - t0 }));
}
`;

function caller(env) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--input-type=module', '-e', CALLER, pathToFileURL(CORE).href, JSON.stringify(env)], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', stderr = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { stderr += d; });
    child.on('error', reject);
    child.on('close', (code) => {
      try {
        if (code === 0) return resolve(JSON.parse(out.trim().split('\n').at(-1)));
      } catch {
        // Keep the child output for the caller's assertion.
      }
      resolve({ code, raw: out, stderr });
    });
  });
}

test('freePort skips a blocked port even when nothing listens there', async () => {
  const pid = Object.getOwnPropertyDescriptor(process, 'pid');
  try {
    // The first port in process block 4 is 10080.
    Object.defineProperty(process, 'pid', { value: 304 });
    const port = await freePort();
    assert.ok(port > 10080 && port < 10100, String(port));
  } finally {
    Object.defineProperty(process, 'pid', pid);
  }
});

test('a refused call starts the service once, even with 5 callers at the same time; later calls work', async () => {
  const box = sandbox({ serviceEnv: { STUB_HOLD: 1 } });
  const port = await freePort();
  const env = envOf(box, port);
  const results = await Promise.all(Array.from({ length: 5 }, () => caller(env)));
  for (const r of results) {
    assert.equal(r.error, 'ECONNREFUSED', JSON.stringify(r));
    assert.ok(['started', 'starting'].includes(r.autostart), JSON.stringify(r));
  }
  assert.equal(results.filter((r) => r.autostart === 'started').length, 1, JSON.stringify(results));
  await releaseStub(box, port);
  const recorded = starts(box);
  assert.equal(recorded.length, 1, 'exactly one start');
  assert.deepEqual(recorded[0].args, ['--from', `quotemem==${auto.SERVICE_RELEASE}`, 'quotemem', 'serve', '--port', String(port)]);
  const lock = JSON.parse(fs.readFileSync(path.join(box.home, '.quotemem', 'service.lock'), 'utf8'));
  // The lock records the started process: the stub, or on Windows the cmd that runs it.
  if (!windows) assert.equal(lock.pid, recorded[0].pid);
  assert.ok(Number.isInteger(lock.pid));
  assert.equal(lock.url, `http://127.0.0.1:${port}`);
  assert.equal(lock.runtime, 'uvx');
  assert.equal(recorded[0].noProxy, null, 'uvx gets the environment as it is');
  const log = fs.readFileSync(path.join(box.home, '.quotemem', 'service.log'), 'utf8');
  assert.match(log, /first start downloads the service/);
  assert.doesNotMatch(log, /sk-never-printed/);
  // Once it answers, a new call (no token configured) reads the service's token.
  const answer = await caller(env);
  assert.equal(answer.status, 200, JSON.stringify(answer));
  assert.equal(starts(box).length, 1, 'still one start');
  const status = spawnSync(process.execPath, [CLI, 'status'], { env, encoding: 'utf8' });
  assert.equal(status.status, 0, status.stdout + status.stderr);
  assert.match(status.stdout, /memory service: running/);
  assert.match(status.stdout, new RegExp(`pid: ${lock.pid}`));
  const stop = spawnSync(process.execPath, [CLI, 'stop'], { env, encoding: 'utf8' });
  assert.equal(stop.status, 0, stop.stdout + stop.stderr);
  assert.match(stop.stdout, /stopped the memory service/);
  assert.equal(fs.existsSync(path.join(box.home, '.quotemem', 'service.lock')), false);
});

test('a stale lock (its process is gone) is replaced; a start that just died is not repeated at once', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang' } });
  const port = await freePort();
  const dead = spawnSync(process.execPath, ['-e', 'console.log(process.pid)'], { encoding: 'utf8' });
  const deadPid = Number(dead.stdout.trim());
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  // Died seconds ago: the backoff holds.
  fs.writeFileSync(lockFile, JSON.stringify({ pid: deadPid, startedAt: Date.now() - 5000, nonce: 'x' }), { mode: 0o600 });
  const settings = resolveSettings({}, envOf(box, port), {});
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env: envOf(box, port) }).state, 'backoff');
  assert.equal(starts(box).length, 0);
  // Died long ago: replaced by a new start.
  fs.writeFileSync(lockFile, JSON.stringify({ pid: deadPid, startedAt: Date.now() - 10 * 60_000, nonce: 'x' }), { mode: 0o600 });
  auto.resetAutostartMemo();
  const result = auto.ensureService(settings, { env: envOf(box, port) });
  assert.equal(result.state, 'started');
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub to start');
  assert.equal(JSON.parse(fs.readFileSync(lockFile, 'utf8')).pid, result.pid);
  // While it runs (still starting), no second start.
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env: envOf(box, port) }).state, 'starting');
  await sleep(200);
  assert.equal(starts(box).length, 1);
  await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
});

test('an explicit start can reopen after a recent crash while automatic starts still back off', async () => {
  const box = sandbox();
  const port = await freePort();
  const env = envOf(box, port);
  const dead = spawnSync(process.execPath, ['-e', 'console.log(process.pid)'], { encoding: 'utf8' });
  const pid = Number(dead.stdout.trim());
  fs.writeFileSync(path.join(box.home, '.quotemem', 'service.lock'),
    JSON.stringify({ pid, startedAt: Date.now() - 5000, nonce: 'crashed-service' }), { mode: 0o600 });

  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(resolveSettings({}, env, {}), { env }).state, 'backoff');
  try {
    const result = spawnSync(process.execPath, [CLI, 'start'], { env, encoding: 'utf8', timeout: 45_000 });
    assert.equal(result.status, 0, result.stdout + result.stderr);
    assert.match(result.stdout, /memory service is running/);
    assert.equal(starts(box).length, 1);
  } finally {
    await auto.stopService(env);
  }
});

test('without service.env nothing starts, and the session gets one note pointing to setup', async () => {
  const box = sandbox({ setup: false });
  const port = await freePort();
  // A token from an earlier hand-started service: the plugin is on, the service is down.
  fs.mkdirSync(path.join(box.home, '.local', 'share', 'quotemem'), { recursive: true });
  fs.writeFileSync(path.join(box.home, '.local', 'share', 'quotemem', 'token'), 'old-token-1\n', { mode: 0o600 });
  const env = envOf(box, port);
  const settings = resolveSettings({}, env, {});
  assert.equal(settings.problem, null);
  assert.equal(settings.token, 'old-token-1', 'the service token is read from its data folder');
  assert.equal(settings.localService.autostart, false);
  const lines = [];
  const memory = new HookMemory({ settings, log: memoryLog(lines), host: 'test' });
  auto.resetAutostartMemo();
  const first = await memory.prompt({ session: 's1', turn: 't1', text: 'Where do I live?' });
  assert.equal(first.kind, 'unavailable');
  assert.ok(first.context.includes(UNAVAILABLE_HEADER));
  assert.ok(first.context.includes(SETUP_HEADER));
  assert.match(first.context, /npx quotemem setup/);
  assert.doesNotMatch(first.context, NOISE);
  auto.resetAutostartMemo();
  const second = await memory.prompt({ session: 's1', turn: 't2', text: 'What did I say about my job?' });
  assert.ok(!String(second.context ?? '').includes(SETUP_HEADER), 'the note is given once per session');
  assert.equal(starts(box).length, 0);
  assert.equal(fs.existsSync(path.join(box.home, '.quotemem', 'service.lock')), false);
  assert.ok(lines.some((l) => /autostart/.test(l)), 'the note is logged too');
});

test('no token and no setup: automatic memory stays off with a problem that names setup', () => {
  const box = sandbox({ setup: false });
  const settings = resolveSettings({}, envOf(box, 8765), {});
  assert.match(settings.problem, /npx quotemem setup/);
  const remote = resolveSettings({}, { HOME: box.home, USERPROFILE: box.home, QUOTEMEM_URL: 'https://memory.example.com' }, {});
  assert.match(remote.problem, /QUOTEMEM_TOKEN/);
  assert.equal(remote.localService, null);
});

test('set up but never started: no token is needed until the service creates one', (t) => {
  const box = sandbox();
  const disk = shortHome(t, box.home);
  const settings = resolveSettings({}, envOf(box, 8765), {});
  assert.equal(settings.problem, null);
  assert.equal(settings.token, '');
  assert.equal(settings.localService.autostart, true);
  assert.equal(settings.localService.dataDir, path.join(disk, 'data'));
  fs.mkdirSync(box.dataDir, { recursive: true });
  fs.writeFileSync(path.join(box.dataDir, 'token'), 'later-token\n');
  assert.equal(resolveSettings({}, envOf(box, 8765), {}).store, settings.store);
  assert.equal(serviceToken({ HOME: box.home, USERPROFILE: box.home }, settings.localService), 'later-token');
  // One token reader (token.mjs) for the started service too: its data folder
  // and service.env decide, not this environment's; QUOTEMEM_TOKEN_FILE and
  // QUOTEMEM_TOKEN still come first.
  const url = 'http://127.0.0.1:8765';
  const local = auto.localService(envOf(box, 8765), url);
  assert.deepEqual(resolveToken({ ...envOf(box, 8765), QUOTEMEM_DATA_DIR: path.join(box.home, 'elsewhere') }, url, local), { token: 'later-token', source: 'service', problem: null });
  fs.writeFileSync(path.join(box.home, 'named-token'), 'named-token\n');
  assert.equal(resolveToken({ ...envOf(box, 8765), QUOTEMEM_TOKEN_FILE: '~/named-token' }, url, local).token, 'named-token');
  assert.equal(resolveSettings({}, { ...envOf(box, 8765), QUOTEMEM_TOKEN: 'env-token' }, {}).token, 'env-token');
  fs.appendFileSync(path.join(box.home, '.quotemem', 'service.env'), 'QUOTEMEM_TOKEN=service-env-token\n');
  assert.equal(resolveSettings({}, envOf(box, 8765), {}).token, 'service-env-token', 'the token service.env gives the started service');
});

test('QUOTEMEM_AUTOSTART=0 never starts the service', async () => {
  const box = sandbox();
  const port = await freePort();
  const r = await caller(envOf(box, port, { QUOTEMEM_AUTOSTART: '0', QUOTEMEM_TOKEN: 't0' }));
  assert.equal(r.error, 'ECONNREFUSED');
  assert.equal(r.autostart, 'disabled');
  assert.equal(starts(box).length, 0);
});

test('a URL that is not on this computer never starts anything', async () => {
  const box = sandbox();
  const env = envOf(box, 8765, { QUOTEMEM_URL: 'http://192.0.2.10:8765', QUOTEMEM_TOKEN: 't1' });
  const settings = resolveSettings({}, env, {});
  assert.equal(settings.localService, null);
  assert.equal(auto.ensureService(settings, { env }).state, 'remote');
  assert.equal(auto.ensureService({ ...settings, localService: null }, { env }).state, 'remote');
  // A refused connection to such a URL (simulated through a non-loopback name) starts nothing.
  const lan = resolveSettings({}, { ...env, QUOTEMEM_URL: 'http://memory.invalid:2' }, {});
  await assert.rejects(postJson(lan, '/memory/search', {}));
  assert.equal(starts(box).length, 0);
  assert.equal(fs.existsSync(path.join(box.home, '.quotemem', 'service.lock')), false);
});

test('stop stops only the recorded process, after checking its command line', async () => {
  const box = sandbox();
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  // An unrelated process whose pid ended up in the lock (a reused pid).
  const other = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { detached: true, stdio: 'ignore', windowsHide: true }));
  fs.writeFileSync(lockFile, JSON.stringify({ pid: other.pid, startedAt: Date.now(), nonce: 'n1' }), { mode: 0o600 });
  const refusedStop = await auto.stopService({ HOME: box.home, USERPROFILE: box.home }, { waitMs: 500 });
  assert.equal(refusedStop.stopped, false);
  assert.match(refusedStop.message, /not running/);
  assert.equal(auto.serviceState({ HOME: box.home, USERPROFILE: box.home }).record, null, 'the lock of a reused pid is dropped');
  assert.equal(ended(other), false, 'still alive');
  // The recorded service: a process whose command line is `… quotemem serve`.
  const service = held(spawn(box.uvx, ['--from', 'quotemem==0', 'quotemem', 'serve'], {
    detached: true, stdio: 'ignore', windowsHide: true, env: { ...process.env, STUB_RECORD: box.record, STUB_MODE: 'hang' },
  }));
  fs.writeFileSync(lockFile, JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'n2' }), { mode: 0o600 });
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub service');
  const stop = await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  assert.equal(stop.stopped, true, stop.message);
  await waitFor(() => ended(service), 3000, 'the service to exit');
  assert.equal(ended(other), false, 'the unrelated process is untouched');
  stopChild(other);
});

test('setup writes service.env 600 in a 700 folder and never prints a key', async () => {
  const box = sandbox({ setup: false });
  const env = { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-chat-secret-AAAA', QUOTEMEM_EMBED_API_KEY: 'sk-embed-secret-BBBB' };
  const run = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--chat-url', 'https://api.deepseek.com/v1', '--chat-model', 'deepseek-chat',
    '--chat-structured-output', 'json_object', '--embed-url', 'https://api.openai.com/v1', '--embed-model', 'text-embedding-3-small'], { env, encoding: 'utf8' });
  assert.equal(run.status, 0, run.stderr);
  const all = run.stdout + run.stderr;
  assert.doesNotMatch(all, /sk-chat-secret|sk-embed-secret/);
  const file = path.join(box.home, '.quotemem', 'service.env');
  assertMode(file, 0o600);
  assertMode(path.dirname(file), 0o700);
  const saved = auto.readEnvFile(file);
  assert.equal(saved.QUOTEMEM_CHAT_API_KEY, 'sk-chat-secret-AAAA');
  assert.equal(saved.QUOTEMEM_EMBED_MODEL, 'text-embedding-3-small');
  assert.equal(saved.QUOTEMEM_CHAT_STRUCTURED_OUTPUT, 'json_object');

  // Asked interactively (answers on stdin): custom, keys typed, an extra line kept.
  fs.appendFileSync(file, 'QUOTEMEM_DAILY_CHAT_CALLS=50\nQUOTEMEM_CHAT_REASONING=effort\n');
  fs.chmodSync(path.dirname(file), 0o755);
  // Menu: 1 default, 2 fast, 3 custom, 4 keep. Custom: chat URL, model, structured
  // output (Enter: json_schema), thinking (Enter: the provider's default); embedding
  // URL (Enter: the chat URL), model (Enter keeps the saved one); the review (Enter:
  // standard); then the chat key and the embedding key (Enter keeps the saved one).
  const answers = `${['3', 'https://api.openai.com/v1', 'gpt-4o-mini', '', '', '', '', '', 'sk-openai-chat-CCCC', ''].join('\n')}\n`;
  const asked = spawnSync(process.execPath, [CLI, 'setup', '--no-check'], { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH }, input: answers, encoding: 'utf8' });
  assert.equal(asked.status, 0, asked.stdout + asked.stderr);
  assert.doesNotMatch(asked.stdout + asked.stderr, /sk-openai-chat|sk-chat-secret|sk-embed-secret/);
  assert.match(asked.stdout, /1\) default \(recommended\): DeepSeek V4\.1 Flash \(thinking high\) \+ Qwen3\.7 embeddings, one Model Studio key\n/);
  const again = auto.readEnvFile(file);
  assert.equal(again.QUOTEMEM_CHAT_BASE_URL, 'https://api.openai.com/v1');
  assert.equal(again.QUOTEMEM_CHAT_MODEL, 'gpt-4o-mini');
  assert.equal(again.QUOTEMEM_CHAT_STRUCTURED_OUTPUT, 'json_schema');
  assert.equal(again.QUOTEMEM_CHAT_API_KEY, 'sk-openai-chat-CCCC');
  assert.equal(again.QUOTEMEM_EMBED_BASE_URL, 'https://api.openai.com/v1');
  assert.equal(again.QUOTEMEM_EMBED_MODEL, 'text-embedding-3-small');
  assert.equal(again.QUOTEMEM_EMBED_API_KEY, 'sk-embed-secret-BBBB', 'Enter keeps the saved key');
  assert.equal(again.QUOTEMEM_CHAT_REASONING, 'none', "the provider's default: no reasoning parameters, not the service's empty-means-off");
  assert.equal(again.QUOTEMEM_REVIEW, 'standard');
  assert.equal(again.QUOTEMEM_DAILY_CHAT_CALLS, '50', 'a line setup does not write is kept');
  assertMode(path.dirname(file), 0o700, 'the folder is tightened');

  // Missing values with --yes: refused, nothing printed but the names.
  const missing = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check'], { env: { HOME: path.join(box.home, 'nowhere'), USERPROFILE: path.join(box.home, 'nowhere'), PATH: process.env.PATH }, encoding: 'utf8' });
  assert.equal(missing.status, 2);
  assert.match(missing.stderr, /QUOTEMEM_CHAT_API_KEY/);
});

test('setup saves one memory name for the service and every agent: the OS user name unless one is given', () => {
  const box = sandbox({ setup: false });
  const env = { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-chat-secret-AAAA' };
  const pluginFile = path.join(box.home, '.quotemem', 'env');
  fs.mkdirSync(path.dirname(pluginFile), { recursive: true });
  fs.writeFileSync(pluginFile, 'QUOTEMEM_URL=http://127.0.0.1:28765\nQUOTEMEM_USER_ID=old\n');
  const named = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--user', 'Ana Li'], { env, encoding: 'utf8' });
  assert.equal(named.status, 0, named.stderr);
  assert.match(named.stdout, /Memory name: Ana Li/);
  const serviceFile = path.join(box.home, '.quotemem', 'service.env');
  assert.equal(auto.readEnvFile(serviceFile).QUOTEMEM_USER_ID, 'Ana Li', 'the service\'s user');
  assert.deepEqual(auto.readEnvFile(pluginFile), {
    QUOTEMEM_URL: 'http://127.0.0.1:28765', QUOTEMEM_USER_ID: 'Ana Li',
  }, 'the agents\' user; other lines kept');
  assertMode(pluginFile, 0o600);
  assert.equal(resolveSettings({}, { HOME: box.home, USERPROFILE: box.home, USER: 'someone-else' }, {}).userId, 'Ana Li', 'every agent stores under it');
  // Asked again: Enter keeps the saved name; a typed one replaces it.
  const kept = spawnSync(process.execPath, [CLI, 'setup', '--no-check', '--preset', 'fast', '--review', 'fast'], { env, input: '\n\n', encoding: 'utf8' });
  assert.equal(kept.status, 0, kept.stdout + kept.stderr);
  assert.match(kept.stdout, /name \[Ana Li\]: /);
  assert.equal(auto.readEnvFile(pluginFile).QUOTEMEM_USER_ID, 'Ana Li');
  const typed = spawnSync(process.execPath, [CLI, 'setup', '--no-check', '--preset', 'fast', '--review', 'fast'], { env, input: '\nquei\n', encoding: 'utf8' });
  assert.equal(typed.status, 0, typed.stdout + typed.stderr);
  assert.equal(auto.readEnvFile(serviceFile).QUOTEMEM_USER_ID, 'quei');
  assert.equal(auto.readEnvFile(pluginFile).QUOTEMEM_USER_ID, 'quei');
  // A first setup with nothing saved offers the OS user name.
  const fresh = sandbox({ setup: false });
  const first = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--preset', 'fast'], { env: { ...env, HOME: fresh.home, USERPROFILE: fresh.home }, encoding: 'utf8' });
  assert.equal(first.status, 0, first.stderr);
  const { osUser } = configModule;
  assert.equal(
    auto.readEnvFile(path.join(fresh.home, '.quotemem', 'env')).QUOTEMEM_USER_ID,
    osUser() || 'default');
  const bad = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--user', ' padded'], { env, encoding: 'utf8' });
  assert.equal(bad.status, 2);
  assert.match(bad.stderr, /--user is one line/);
});

test('setup keeps a memory name on one line for both readers', async () => {
  const service = pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs'));
  const { validUser } = await import(service.href);
  for (const ch of ['\u0085', '\u2028', '\u2029']) {
    assert.equal(validUser('Ana' + ch + 'Lee'), false);
  }
  for (const ch of ['á', '\u00a0', '🌳']) assert.equal(validUser('Ana' + ch + 'Lee'), true);
});

test('setup counts Unicode memory names in code points', async () => {
  const service = pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs'));
  const { validUser } = await import(service.href);
  for (const letter of ['\u{10400}', 'π', 'a']) {
    const limit = letter.repeat(configModule.MAX_ID_CHARS);
    assert.equal(validUser(limit), true);
    assert.equal(validUser(limit + letter), false);
  }
});

test('setup saves no dataset as the memory name: not from --user, an answer or an agent\'s own QUOTEMEM_USER_ID', () => {
  const box = sandbox({ setup: false });
  const env = { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-chat-secret-AAAA' };
  const setup = (args, extra = {}, input = '') => spawnSync(process.execPath, [CLI, 'setup', '--no-check', ...args], { env: { ...env, ...extra }, input, encoding: 'utf8' });
  const asked = ['--preset', 'fast', '--review', 'fast'];
  const agent = { QUOTEMEM_USER_ID: 'dataset:Work' };
  for (const refused of [setup(['--yes', '--user', 'dataset:Work']), setup(['--yes', '--user', 'Dataset :Work']), setup(['--yes', '--user', 'data\u200bset\uff1aWork']), setup(asked, {}, 'sk-typed-dash-LLLL\ndataset:Work\n'), setup(['--yes'], agent), setup(asked, agent)]) {
    assert.equal(refused.status, 2, refused.stdout + refused.stderr);
    assert.match(refused.stderr, /dataset[^]*--user/, 'the reason, and what to give instead');
  }
  for (const name of ['data\u3164set:Work', 'dataset\ufe0f:Work', 'data\u2800set:Work']) {
    const refused = setup(['--yes', '--user', name]);
    assert.equal(refused.status, 2, name);
    assert.match(refused.stderr, /dataset[^]*--user/);
  }
  for (const file of ['env', 'service.env']) assert.ok(!fs.existsSync(path.join(box.home, '.quotemem', file)), `${file} is not written`);
  const named = setup(['--yes', '--user', 'my dataset: Work'], agent);
  assert.equal(named.status, 0, named.stderr);
  assert.equal(
    auto.readEnvFile(path.join(box.home, '.quotemem', 'service.env')).QUOTEMEM_USER_ID,
    'my dataset: Work');
});

function afterCheckNotice(result) {
  const notice =
    'Your provider may charge for checks. Embedding calibration may need extra calls.\n';
  const parts = result.stdout.split(notice);
  assert.equal(parts.length, 2);
  assert.ok(/^Checking the keys?\.\.\. The first check downloads the service\.\n$/m.test(parts[0]));
  return parts[1];
}

test('setup checks the settings through uvx with the saved file and sums the check up in a line or two, without printing keys', () => {
  const box = sandbox({ setup: false });
  // A stub uvx for `quotemem check`: it records its arguments and whether it saw the key,
  // then answers as the file `mode` next to it says, with a line of uvx's own on stderr.
  const seen = path.join(box.home, 'check-args.json');
  const modeFile = path.join(box.bin, 'mode');
  writeUvx(box.bin, [
    "const fs = require('node:fs');",
    `fs.writeFileSync(${JSON.stringify(seen)}, JSON.stringify({ args: process.argv.slice(2), key: process.env.QUOTEMEM_CHAT_API_KEY === 'sk-chat-secret-DDDD' }));`,
    "process.stderr.write('Installed 61 packages in 812ms\\n');",
    `const mode = fs.existsSync(${JSON.stringify(modeFile)}) ? fs.readFileSync(${JSON.stringify(modeFile)}, 'utf8') : 'ok';`,
    "const report = (fields) => console.log(JSON.stringify({ status: 'checked', providers: {}, ...fields }));",
    "if (mode === 'ok') { report({ ok: true, role: null, code: null, hint: null }); process.exit(0); }",
    "if (mode === 'arrearage') { report({ ok: false, role: 'chat', code: 'http_400', provider_code: 'Arrearage', hint: 'The chat provider rejected the request' }); process.exit(1); }",
    "if (mode === 'refused') { report({ ok: false, role: 'embedding', code: 'http_401', hint: 'The embedding provider refused the key; check QUOTEMEM_EMBED_API_KEY' }); process.exit(1); }",
    "if (mode === 'config') { console.error(JSON.stringify({ status: 'failed', code: 'schema_invalid', message: 'QUOTEMEM_EMBED_MODEL is required' })); process.exit(1); }",
    "console.error('Traceback (most recent call last):\\nRuntimeError: boom'); process.exit(4);",
  ].join('\n'));
  const env = { HOME: box.home, USERPROFILE: box.home, PATH: `${box.bin}${path.delimiter}${process.env.PATH}`, QUOTEMEM_CHAT_API_KEY: 'sk-chat-secret-DDDD' };
  const setup = (args) => spawnSync(process.execPath, [CLI, 'setup', '--yes', ...args], { env, encoding: 'utf8' });
  const custom = ['--chat-url', 'https://api.deepseek.com/v1', '--chat-model', 'deepseek-chat', '--embed-model', 'm'];
  const run = setup(custom);
  assert.equal(run.status, 0, run.stdout + run.stderr);
  assert.deepEqual(JSON.parse(fs.readFileSync(seen, 'utf8')), { args: ['--from', `quotemem==${auto.SERVICE_RELEASE}`, 'quotemem', 'check'], key: true });
  assert.equal(afterCheckNotice(run),
    'Key works. The memory service starts by itself when an agent needs it.\n');
  assert.doesNotMatch(run.stdout + run.stderr, /sk-chat-secret|Installed 61|"status"/, 'the key, uvx\'s lines and the report are not shown');

  // Failures: the model, the HTTP status and the provider's code, then one hint.
  fs.writeFileSync(modeFile, 'arrearage');
  const arrears = setup(['--preset', 'default']);
  assert.equal(arrears.status, 1);
  assert.equal(afterCheckNotice(arrears),
    'Check failed: chat model, HTTP 400 Arrearage.\n' +
    'The Alibaba Cloud account is overdue: top it up, then run `quotemem check`.\n');
  fs.writeFileSync(modeFile, 'refused');
  const refused = setup(['--preset', 'fast']);
  assert.equal(refused.status, 1);
  assert.equal(afterCheckNotice(refused),
    'Check failed: embedding model, HTTP 401.\n' +
    'Use a Model Studio key (bailian.console.aliyun.com, China region), ' +
    'not a DeepSeek key; run `quotemem setup` again.\n');
  fs.writeFileSync(modeFile, 'config');
  const config = setup(custom);
  assert.equal(config.status, 1);
  assert.equal(afterCheckNotice(config),
    'Check failed: schema_invalid.\nQUOTEMEM_EMBED_MODEL is required\n');
  fs.writeFileSync(modeFile, 'crash');
  const crash = setup(custom);
  assert.equal(crash.status, 1);
  assert.equal(afterCheckNotice(crash),
    'Check failed: `quotemem check` exited with 4.\n' +
    'Run `quotemem check` to see why; the settings are saved.\n');
  for (const result of [arrears, refused, config, crash]) assert.doesNotMatch(result.stdout + result.stderr, /sk-chat-secret|Traceback|Installed 61|"status"/);
  fs.rmSync(modeFile);

  // `quotemem check` on its own runs with the saved settings (the key is not in this environment).
  const check = spawnSync(process.execPath, [CLI, 'check'], { env: { HOME: box.home, USERPROFILE: box.home, PATH: env.PATH }, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stdout + check.stderr);
  assert.equal(JSON.parse(fs.readFileSync(seen, 'utf8')).key, true);
  assert.match(check.stdout, /"ok":true/, 'the command itself prints the full report');
});

test('a hook never waits for the start: the prompt returns at once and later prompts find the service', async () => {
  const box = sandbox({ serviceEnv: { STUB_HOLD: 1 } });
  const port = await freePort();
  const env = envOf(box, port);
  const saved = { PATH: process.env.PATH, HOME: process.env.HOME };
  process.env.PATH = env.PATH;
  try {
    const settings = resolveSettings({}, env, {});
    const memory = new HookMemory({ settings, log: memoryLog([]), host: 'test' });
    auto.resetAutostartMemo();
    const first = await memory.prompt({ session: 's1', turn: 't1', text: 'Where do I live?' });
    assert.equal(first.kind, 'unavailable');
    assert.ok(!first.context.includes(SETUP_HEADER), 'no setup note while it starts');
    await releaseStub(box, port);
    // The breaker did not open for a start in progress: the next question searches.
    auto.resetAutostartMemo();
    const later = await memory.prompt({ session: 's1', turn: 't2', text: 'Where do I live now?' });
    assert.equal(later.kind, 'recall', JSON.stringify(later));
    assert.match(later.context, /Lisbon/);
    assert.equal(starts(box).length, 1);
  } finally {
    Object.assign(process.env, saved);
    await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  }
});

test('the MCP server starts the service on demand and tells the model it is starting', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang' } });
  const port = await freePort();
  const env = envOf(box, port);
  const child = spawn(process.execPath, [SERVER], { env, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } })}\n`);
  child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live?' } } })}\n`);
  try {
    await waitFor(() => out.includes('"id":2'), 8000, 'the tool answer');
    await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the start');
    const answer = JSON.parse(out.trim().split('\n').find((l) => l.includes('"id":2')));
    assert.match(JSON.stringify(answer), /starting on this computer/);
  } finally {
    child.kill();
    await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  }
});

/** A service.env the service refuses, and a first start that has ended by itself. */
async function refusedStart() {
  const box = sandbox({ serviceEnv: { STUB_REFUSE: '1' } });
  const port = await freePort();
  const env = envOf(box, port);
  const settings = resolveSettings({}, env, {});
  const lines = [];
  const again = (options = {}) => {
    auto.resetAutostartMemo();
    return auto.ensureService(settings, { env, log: memoryLog(lines), ...options });
  };
  assert.equal(auto.startFailure(env), null);
  assert.equal(again().state, 'started');
  await waitFor(() => auto.startFailure(env) !== null && !auto.serviceState(env).running, LAUNCH_MS, 'the refused start');
  return { box, env, lines, again };
}
const REFUSAL = `QUOTEMEM_TRAY is on or off. Correct it in ${path.join('~', '.quotemem', 'service.env')}.`;

test('the service is told which variables come from service.env and which of its lines are none, never a value', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang', QUOTEMEM_CHAT_MODLE: 'sk-in-a-wrong-name' } });
  const file = path.join(box.home, '.quotemem', 'service.env');
  fs.appendFileSync(file, '# a comment\n\nsk-in-a-wrong-line\nQUOTEMEM CHAT MODEL=x\n');
  const env = envOf(box, await freePort(), { QUOTEMEM_SETTINGS_FILE: '{"path":"/another"}' });
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(resolveSettings({}, env, {}), { env }).state, 'started');
  try {
    await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub to start');
    const [{ settingsFile }] = starts(box);
    const told = JSON.parse(settingsFile);
    assert.equal(told.path, file);
    assert.deepEqual(told.names.sort(), ['QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_CHAT_MODLE', 'QUOTEMEM_DATA_DIR', 'STUB_MODE', 'STUB_RECORD']);
    const text = fs.readFileSync(file, 'utf8').split('\n');
    assert.deepEqual(told.unread.map((line) => text[line - 1]), ['sk-in-a-wrong-line', 'QUOTEMEM CHAT MODEL=x']);
    assert.doesNotMatch(settingsFile, /sk-/);
  } finally {
    await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  }
  const other = { QUOTEMEM_CHAT_API_KEY: 'from the shell' };
  assert.deepEqual(JSON.parse(auto.namingFile(other, file).QUOTEMEM_SETTINGS_FILE).names, [], 'a value the file did not give is not the file\'s');
  assert.deepEqual(auto.namingFile({ QUOTEMEM_SETTINGS_FILE: 'x' }, path.join(box.home, 'none')), {});
});

test('a service that refused its settings: the plugins say why until service.env is corrected', async () => {
  const { box, env, lines, again } = await refusedStart();
  const waiting = again();
  assert.deepEqual([waiting.state, waiting.reason], ['backoff', REFUSAL]);
  assert.ok(lines.some((l) => /autostart-reason/.test(l)), lines.join('\n'));
  assert.ok(auto.setupNote('backoff', REFUSAL).includes(REFUSAL));
  assert.match(auto.setupNote('backoff'), /stopped soon after it started.*npx quotemem doctor/);
  // A later message starts it again, and says why the last start failed.
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  const record = JSON.parse(fs.readFileSync(lockFile, 'utf8'));
  fs.writeFileSync(lockFile, JSON.stringify({ ...record, startedAt: Date.now() - 2 * auto.RESTART_BACKOFF_MS }), { mode: 0o600 });
  const later = again();
  assert.deepEqual([later.state, later.reason], ['started', REFUSAL]);
  assert.match(auto.setupNote('started', REFUSAL), /started again, because its last start failed/);
  assert.equal(auto.setupNote('started'), null);
  await waitFor(() => starts(box).length === 2 && !auto.serviceState(env).running && auto.startFailure(env) !== null, LAUNCH_MS, 'the second refused start');
  // Once the file is changed, what the log says is about the old one.
  const file = path.join(box.home, '.quotemem', 'service.env');
  fs.writeFileSync(file, fs.readFileSync(file, 'utf8').replace('STUB_REFUSE=1\n', ''));
  fs.utimesSync(file, new Date(Date.now() + 5000), new Date(Date.now() + 5000));
  assert.equal(auto.startFailure(env), null);
  assert.equal(again().reason, undefined);
});

test('a service that refused its settings: the hooks tell the user once, and the commands and the MCP server say why', async () => {
  const { env } = await refusedStart();
  const noted = ['one', 'two'].map((turn) => spawnSync(process.execPath, [CLI, 'hook', 'claude-code', 'UserPromptSubmit'], {
    env, encoding: 'utf8', input: JSON.stringify({ hook_event_name: 'UserPromptSubmit', session_id: 'refused', prompt_id: turn, prompt: 'What is my address?', cwd: root, transcript_path: null }),
  }).stdout);
  const reason = REFUSAL.replace(/[.\\]/g, '\\$&');
  const note = JSON.parse(noted[0]).hookSpecificOutput.additionalContext;
  assert.match(note, new RegExp(`\\[QuoteMem: memory service not running\\] .*Tell the user once, briefly: .*${reason}`));
  assert.match(noted[1], /memory unavailable/);
  assert.doesNotMatch(noted[1], /QUOTEMEM_TRAY/, 'once per session');
  for (const [command, exit, said] of [
    ['status', 1, new RegExp(`^why: ${reason}$`, 'm')],
    ['doctor', 1, /^FAIL {2}the memory service did not start\. It says why: QUOTEMEM_TRAY is on or off\. /m],
    ['start', 1, /^quotemem start: the memory service stopped while it was starting; see .*service\.log\. It says why: QUOTEMEM_TRAY is on or off\. /m],
    ['open', 1, /^quotemem open: the memory service stopped while it was starting; see .*service\.log\. It says why: QUOTEMEM_TRAY is on or off\. /m],
  ]) {
    const run = await runNode([CLI, command], env);
    assert.equal(run.code, exit, run.out + run.err);
    assert.match(run.out + run.err, said, command);
  }
  const child = spawn(process.execPath, [SERVER], { env, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  const send = (id, method, params) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id, method, params })}\n`);
  const answer = (id) => JSON.parse(out.trim().split('\n').find((l) => l.includes(`"id":${id}`)));
  try {
    send(1, 'initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } });
    for (const [id, name, args] of [[2, 'quotemem_search', { query: 'where do I live?' }], [3, 'quotemem_health', {}]]) {
      send(id, 'tools/call', { name, arguments: args });
      await waitFor(() => out.includes(`"id":${id}`), LAUNCH_MS, `the answer of ${name}`);
      const text = answer(id).result.content[0].text;
      const message = name === 'quotemem_health' ? JSON.parse(text).next : text;
      assert.match(message, new RegExp(`does not start\\. .*${reason}`));
    }
  } finally {
    child.kill();
  }
});

async function oldStore() {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'old-store' } });
  const env = envOf(box, await freePort(), { QUOTEMEM_IDLE_FLUSH_MS: '0' });
  const db = path.join(box.dataDir, 'workspace', 'memory.db');
  fs.mkdirSync(path.dirname(db), { recursive: true });
  fs.writeFileSync(db, 'old');
  return { box, env, db };
}

test('doctor checks an existing store offline before a first start', async () => {
  const { box, env } = await oldStore();
  const run = await runNode([CLI, 'doctor'], env);
  assert.equal(run.code, 1, run.out + run.err);
  assert.equal(run.out.split(STORE_REASON).length, 2, run.out);
  assert.doesNotMatch(run.out, /a plugin starts/);
  assert.deepEqual(starts(box), []);
});

test('start and doctor give the store refusal once and accept a fresh folder', async () => {
  const { box, env } = await oldStore();
  for (const command of ['start', 'doctor']) {
    const run = await runNode([CLI, command], env);
    const text = run.out + run.err;
    assert.equal(run.code, 1, text);
    assert.equal(text.split(STORE_REASON).length, 2, text);
  }
  assert.equal(starts(box).length, 1);
  fs.renameSync(box.dataDir, box.dataDir + '-old');
  assert.equal(auto.startFailure(env), null);
  try {
    const run = await runNode([CLI, 'start'], env);
    assert.equal(run.code, 0, run.out + run.err);
    assert.equal(starts(box).length, 2);
  } finally {
    await auto.stopService(env);
  }
});

for (const [name, writesLog] of [['start', true], ['open', false]]) {
  test(`${name} checks the current store when the service record cannot be published`, async (t) => {
    const { box, env } = await oldStore();
    const cli = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'open.mjs')).href);
    const command = name === 'start' ? cli.cmdStart : cli.cmdOpen;
    const paths = auto.servicePaths(env);
    const rename = fs.renameSync;
    let blocked = false;
    t.mock.method(fs, 'renameSync', (from, to) => {
      if (blocked && to === paths.lock) throw Object.assign(new Error('full'), { code: 'ENOSPC' });
      return rename(from, to);
    });
    const autostart = (settings, full) => auto.ensureService(settings, {
      env: full, retryAfterCrash: true, spawnFn(_command, _args, { logFile }) {
        blocked = true;
        if (writesLog) fs.appendFileSync(logFile, JSON.stringify({
          status: 'failed', code: 'schema_mismatch', message: STORE_REASON,
        }) + '\n');
        return { started: true };
      },
    });
    const run = async (launch) => {
      const reports = [];
      let text = '';
      const output = { write(line) { text += line; } };
      const exit = await command(env, {
        release: auto.SERVICE_RELEASE, out: output, err: output, bundle: null,
        report: (row) => reports.push(row), autostart: launch,
      });
      assert.equal(exit, 1);
      assert.equal(reports.length, 1);
      return [reports[0].code, text.split(STORE_REASON).length - 1];
    };
    const refused = await run(autostart);
    assert.ok(blocked);
    assert.equal(fs.existsSync(paths.lock), false);
    if (!writesLog) {
      fs.writeFileSync(paths.lock, JSON.stringify({ pid: freePid(), startedAt: Date.now() }));
      assert.deepEqual(await run(() => ({ state: 'started' })), ['schema_mismatch', 1]);
    }
    fs.renameSync(box.dataDir, box.dataDir + '-old');
    assert.deepEqual(await run(() => ({ state: 'failed' })), ['failed', 0]);
    const direct = () => ({ state: 'schema_mismatch', reason: STORE_REASON });
    assert.deepEqual(await run(direct), ['schema_mismatch', 1]);
    assert.deepEqual(starts(box), []);
    assert.deepEqual(refused, ['schema_mismatch', 1]);
  });
}

test('plugins report an incompatible store and leave the waiting queue alone', async () => {
  const { box, env, db } = await oldStore();
  const settings = resolveSettings({}, env, {});
  const log = memoryLog();
  const queue = new DiskQueue(settings, log);
  queue.enqueue(buildJobs(settings, 'one', 1, 1, [
    { role: 'user', content: 'Je bois du thé. 我喝茶。', timestamp: Date.now() },
  ]));
  const [{ file }] = queue.entries();
  const before = fs.readFileSync(file);
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env }).state, 'started');
  await waitFor(() => auto.startFailure(env) && !auto.serviceState(env).running,
    LAUNCH_MS, 'the refused store');
  const paths = auto.servicePaths(env);
  const record = auto.serviceState(env).record;
  record.startedAt -= 2 * auto.RESTART_BACKOFF_MS;
  fs.writeFileSync(paths.lock, JSON.stringify(record), { mode: 0o600 });
  auto.resetAutostartMemo();
  const again = auto.ensureService(settings, { env });
  assert.equal(again.state, 'schema_mismatch');
  assert.equal(again.reason, STORE_REASON);
  assert.equal(await runFlusher(settings, log), 'paused');
  assert.deepEqual(fs.readFileSync(file), before);
  for (const prompt of ['Bonjour !', 'What is my address?']) {
    const hook = spawnSync(process.execPath, [CLI, 'hook', 'claude-code', 'UserPromptSubmit'], {
      env, encoding: 'utf8', input: JSON.stringify({
        hook_event_name: 'UserPromptSubmit', session_id: prompt, prompt_id: 'one', prompt,
        cwd: root, transcript_path: null,
      }),
    });
    assert.ok(hook.stdout.includes(STORE_REASON), hook.stdout + hook.stderr);
  }
  // Each hook started a sender, which asks for the service too.
  await sendersEnded(env);
  assert.equal(starts(box).length, 1);
  // A stale refusal by an older copy cannot defer a start of the newer release.
  const older = { ...record, release: '0.6.8', startedAt: Date.now() };
  fs.writeFileSync(paths.lock, JSON.stringify(older), { mode: 0o600 });
  assert.equal(auto.storeRefusal(settings.localService, env), null);
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, {
    env, spawnFn: () => ({ pid: freePid() }),
  }).state, 'started');
  fs.writeFileSync(paths.lock, JSON.stringify(record), { mode: 0o600 });
  auto.resetAutostartMemo();
  fs.renameSync(db, db + '-old');
  fs.writeFileSync(db, 'new');
  assert.equal(auto.startFailure(env), null);
  assert.equal(auto.ensureService(settings, {
    env, spawnFn: () => ({ pid: freePid() }),
  }).state, 'started');
});

test('why the service ended is read from the end of its log, in one line and without the home folder', () => {
  const box = sandbox();
  const env = { HOME: box.home, USERPROFILE: box.home };
  const log = path.join(box.home, '.quotemem', 'service.log');
  const said = (...lines) => {
    fs.writeFileSync(log, lines.map((line) => (typeof line === 'string' ? line : JSON.stringify(line))).join('\n'));
    return auto.startFailure(env);
  };
  assert.equal(auto.startFailure(env), null, 'no log');
  assert.equal(said('starting', { status: 'ready', port: 1 }, '{"status": "fai'), null);
  assert.equal(said({ status: 'failed', code: 'service_failed', stage: 'open' }), null, 'a failure without words');
  const upgrade = 'This store was made by another QuoteMem release.';
  assert.equal(said({ status: 'store_unopenable', code: 'schema_mismatch', upgrade }, { status: 'failed', code: 'service_failed' }), upgrade);
  assert.equal(said({ status: 'failed', code: 'a_code', message: `${box.home}/x\u202e is\nin use`, upgrade }), `~/x is in use. ${upgrade}`);
  assert.equal(said({ status: 'failed', message: `run \`chmod 700 '${box.home}/a b'\` or \`ls ${box.home}/c\`` }), "run `chmod 700 ~/'a b'` or `ls ~/c`.");
  assert.equal(said('x'.repeat(100_000), { status: 'failed', message: 'y'.repeat(5000) }).length, 1000);
  assert.equal(said({ status: 'failed', message: 'too far back' }, 'x'.repeat(100_000)), null);
});

test('a service uv did not get: why it ended is what uv said, with what a new release needs', () => {
  const box = sandbox();
  const env = { HOME: box.home, USERPROFILE: box.home };
  const log = path.join(box.home, '.quotemem', 'service.log');
  const said = (...lines) => {
    fs.writeFileSync(log, ['2026 quotemem: starting the memory service', ...lines].join('\n'));
    return auto.startFailure(env);
  };
  const needs = 'A new release needs the network once, and Python 3.12 or later (`uv python install 3.12` installs one).';
  assert.equal(said('Downloading x (1.0MiB)', 'error: Request failed after 3 retries', '  Caused by: Connection refused (os error 111)'),
    `uv did not get the memory service. It said: Request failed after 3 retries Caused by: Connection refused (os error 111). ${needs}`);
  assert.equal(said('  × No solution found:', '  ╰─▶ Because quotemem==1 requires Python >=3.12, we', '      conclude that it fails.'),
    `uv did not get the memory service. It said: No solution found: Because quotemem==1 requires Python >=3.12, we conclude that it fails. ${needs}`);
  assert.equal(said('warning: slow', 'Downloading x (1.0MiB)'), null);
  assert.equal(said('error: an earlier word', JSON.stringify({ status: 'serving' })), null, 'the service ran');
});

test('a service.env that is there and cannot be read is told as that, not as a missing setup', () => {
  const box = sandbox();
  const env = { HOME: box.home, USERPROFILE: box.home };
  const file = path.join(box.home, '.quotemem', 'service.env');
  const text = 'QUOTEMEM_CHAT_API_KEY=fixture-key\n';
  const problem = () => resolveSettings({}, env, {}).problem;
  const ways = [['is not UTF-8 text', () => fs.writeFileSync(file, text, 'utf16le')], ['is not a file', () => fs.mkdirSync(file)]];
  if (process.platform !== 'win32' && process.getuid() !== 0) ways.push(['cannot be opened (EACCES)', () => fs.writeFileSync(file, text, { mode: 0 })]);
  for (const [why, write] of ways) {
    fs.rmSync(file, { recursive: true, force: true });
    write();
    assert.equal(problem(), `the service settings file ${file} ${why}; repair it, or move it away and run \`quotemem setup\``);
  }
  fs.rmSync(file, { recursive: true, force: true });
  assert.match(problem(), /no memory service set up/);
  fs.writeFileSync(file, `\ufeff${text}`);
  assert.equal(problem(), null, 'UTF-8 with a mark, as Notepad writes it');
  fs.writeFileSync(file, `\ufeff${text}`, 'utf16le');
  assert.equal(problem(), null, 'UTF-16 with its mark, as a redirection of Windows PowerShell writes it');
});

test('the service log is cut once it grows past its cap', () => {
  const box = sandbox();
  const log = path.join(box.home, '.quotemem', 'service.log');
  fs.writeFileSync(log, 'x'.repeat(auto.LOG_MAX_BYTES + 10));
  auto.capLog(log);
  assert.equal(fs.statSync(log).size, 0);
  assert.equal(fs.statSync(`${log}.1`).size, auto.LOG_MAX_BYTES / 2);
});

/** A running process whose command line is `uvx … quotemem serve` (the stub, hanging). */
function fakeService(box) {
  return held(spawn(box.uvx, ['--from', 'quotemem==0', 'quotemem', 'serve'], {
    detached: true, stdio: 'ignore', windowsHide: true, env: { ...process.env, STUB_RECORD: box.record, STUB_MODE: 'hang' },
  }));
}

test('a tool with another QUOTEMEM_URL port is told so once, and never waits for a start that is not its own', async () => {
  const box = sandbox();
  const [portA, portB] = [await freePort(), await freePort()];
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  const service = fakeService(box);
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub service');
  const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  fs.writeFileSync(lockFile, JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'nA', url: `http://127.0.0.1:${portA}`, boot: bootTime() }), { mode: 0o600 });
  const lines = [];
  const settingsB = resolveSettings({}, envOf(box, portB), {});
  auto.resetAutostartMemo();
  const other = auto.ensureService(settingsB, { env: envOf(box, portB), log: memoryLog(lines) });
  assert.equal(other.state, 'other-url');
  assert.equal(other.url, `http://127.0.0.1:${portA}`);
  assert.ok(lines.some((l) => /other-url/.test(l)), lines.join('\n'));
  assert.match(auto.setupNote('other-url'), /the same QuoteMem service address/);
  for (const state of ['no-setup', 'no-uvx', 'other-url']) assert.doesNotMatch(auto.setupNote(state), NOISE, state);
  assert.match(auto.setupNote('no-setup'), /Open QuoteMem Settings/);
  assert.match(auto.setupNote('no-uvx'), /Open the QuoteMem desktop app/);
  // The same address (localhost names 127.0.0.1) is the running instance: starting.
  auto.resetAutostartMemo();
  const same = resolveSettings({}, envOf(box, portA, { QUOTEMEM_URL: `http://localhost:${portA}` }), {});
  assert.equal(auto.ensureService(same, { env: envOf(box, portA) }).state, 'starting');
  assert.equal(starts(box).length, 1, 'nothing more started');
  await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  assert.ok(ended(service));
});

test('the service gets its identity from service.env only, not from the tool that starts it', () => {
  const box = sandbox({ serviceEnv: { QUOTEMEM_DATA_DIR: 'store' } });
  const toolEnv = {
    HOME: box.home, USERPROFILE: box.home, PATH: '/usr/bin', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', HTTPS_PROXY: 'http://proxy.invalid:1', no_proxy: 'localhost',
    UV_CACHE_DIR: '/tmp/uvc', TMPDIR: '/tmp',
    QUOTEMEM_TOKEN: 'tool-token', QUOTEMEM_HTTP_AUTH_SECRET: 'tool-secret',
    QUOTEMEM_DATA_DIR: '/elsewhere', XDG_DATA_HOME: '/xdg', OPENAI_API_KEY: 'sk-openai-env', DASHSCOPE_API_KEY: 'sk-dashscope-env',
    QUOTEMEM_URL: DOWN_URL, QUOTEMEM_FLUSHER_SETTINGS: '{}', RANDOM_TOOL_VAR: 'x',
  };
  const runEnv = auto.serviceEnvironment(toolEnv);
  for (const name of ['HOME', 'PATH', 'LANG', 'LC_ALL', 'HTTPS_PROXY', 'no_proxy', 'UV_CACHE_DIR', 'TMPDIR']) assert.equal(runEnv[name], toolEnv[name], name);
  for (const name of ['QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET', 'XDG_DATA_HOME', 'OPENAI_API_KEY', 'DASHSCOPE_API_KEY', 'QUOTEMEM_URL', 'QUOTEMEM_FLUSHER_SETTINGS', 'RANDOM_TOOL_VAR']) {
    assert.equal(runEnv[name], undefined, name);
  }
  assert.equal(runEnv.QUOTEMEM_DATA_DIR, 'store', 'service.env wins');
  // The review is part of the store's identity: service.env's, never the tool's.
  assert.equal(auto.serviceEnvironment({ ...toolEnv, QUOTEMEM_REVIEW: 'full' }).QUOTEMEM_REVIEW, undefined, "the tool's review is not passed on");
  assert.equal(auto.serviceEnvironment({ ...toolEnv, QUOTEMEM_REVIEW: 'full' }, { QUOTEMEM_REVIEW: 'fast' }).QUOTEMEM_REVIEW, 'fast', 'the review of service.env is');
  assert.equal(runEnv.QUOTEMEM_CHAT_API_KEY, 'sk-never-printed-1');
  // The plugin looks for the token where the started service keeps it: a
  // relative folder is taken from ~/.quotemem, the folder the service runs in.
  const local = auto.localService(toolEnv, 'http://127.0.0.1:8765');
  assert.equal(local.dataDir, path.join(box.home, '.quotemem', 'store'));
  const plain = sandbox({ serviceEnv: { QUOTEMEM_DATA_DIR: '' } });
  assert.equal(auto.localService({ ...toolEnv, HOME: plain.home, USERPROFILE: plain.home }, 'http://127.0.0.1:8765').dataDir, path.join(plain.home, '.local', 'share', 'quotemem'),
    'an XDG_DATA_HOME or QUOTEMEM_DATA_DIR of the tool does not move it');
  // Windows: the home folder is USERPROFILE, as for the service.
  assert.equal(auto.homeOf({ HOME: '/msys/home/q', USERPROFILE: 'C:\\Users\\q' }, 'win32'), 'C:\\Users\\q');
  assert.equal(auto.homeOf({ HOME: '/home/q', USERPROFILE: 'C:\\Users\\q' }, 'linux'), '/home/q');
});

test('a recorded pid that another program reuses is replaced at once on POSIX, by a background check on Windows', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang' } });
  const port = await freePort();
  const env = envOf(box, port);
  const settings = resolveSettings({}, env, {});
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const other = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { detached: true, stdio: 'ignore', windowsHide: true }));
  const record = { pid: other.pid, startedAt: Date.now() - 2 * 60_000, nonce: 'nR', url: settings.url, boot: bootTime() };
  // Windows: the hook does not read the command line; it starts one detached check, at most every few minutes.
  fs.writeFileSync(lockFile, JSON.stringify(record), { mode: 0o600 });
  const calls = [];
  const spawnFn = (command, args, options) => { calls.push({ command, args, options }); return { pid: 1, on() {}, unref() {} }; };
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env, spawnFn, platform: 'win32' }).state, 'starting');
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env, spawnFn, platform: 'win32' }).state, 'starting');
  assert.equal(calls.length, 1, 'one background check');
  assert.equal(calls[0].command, process.execPath);
  assert.deepEqual(calls[0].args.slice(1), ['--check-lock', lockFile, 'nR', String(other.pid)]);
  assert.equal(calls[0].options.cwd, path.dirname(lockFile));
  assert.equal(calls[0].options.env.QUOTEMEM_USER_ID, 'quei', 'a service the check starts again gets the plugin\'s user');
  // That check, run for real: the lock of the reused pid goes, the program stays.
  const check = spawnSync(process.execPath, calls[0].args, { encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(fs.existsSync(lockFile), false);
  assert.equal(ended(other), false);
  // POSIX: the command line is read at once, the lock replaced and the service started.
  if (!windows) {
    fs.writeFileSync(lockFile, JSON.stringify({ ...record, startedAt: Date.now() }), { mode: 0o600 });
    auto.resetAutostartMemo();
    const result = auto.ensureService(settings, { env });
    assert.equal(result.state, 'started');
    await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub to start');
  }
  assert.equal(ended(other), false);
  stopChild(other);
  await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
});

test('a start and a wait for the service tell it from a later program with its pid', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang' } });
  const env = envOf(box, await freePort());
  const settings = resolveSettings({}, env, {});
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  // Its command line does not tell it from the service either.
  const other = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], {
    detached: true, stdio: 'ignore', windowsHide: true,
  }));
  const runs = () => auto.serviceState(env, { checkCommand: false }).running;
  const record = { startedAt: Date.now(), nonce: 'gone', url: settings.url };
  fs.writeFileSync(lockFile, JSON.stringify(formerOwner(other.pid, record)), { mode: 0o600 });
  assert.deepEqual([runs(), runs()], [false, false]);
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env, retryAfterCrash: true }).state, 'started');
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub to start');
  assert.deepEqual([runs(), runs()], [true, true]);
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env, retryAfterCrash: true }).state, 'starting');
  assert.equal((await auto.stopService({ HOME: box.home, USERPROFILE: box.home })).stopped, true);
  assert.equal(runs(), false);
  // The background check of a hook on Windows compares the start time too.
  fs.writeFileSync(lockFile, JSON.stringify(formerOwner(other.pid, record)), { mode: 0o600 });
  const args = [path.join(CORE, 'autostart.mjs'), '--check-lock', lockFile, 'gone', String(other.pid)];
  assert.equal(spawnSync(process.execPath, args).status, 0);
  assert.equal(fs.existsSync(lockFile), false);
  assert.equal(ended(other), false);
  stopChild(other);
});

/**
 * A service from before the listener check on the port of `box`, as an older
 * plugin (or the user) started it: it answers /agent/listener with 404 and
 * records what reaches it in `seen`. `release`: what service.lock records for
 * it (null: no lock, started by hand).
 */
async function olderService(box, port, seen, release) {
  const old = held(spawn(box.uvx, ['--from', `quotemem==${release ?? '0.3.2'}`, 'quotemem', 'serve', '--port', String(port)], {
    detached: true, stdio: 'ignore', windowsHide: true,
    env: { ...process.env, STUB_RECORD: box.record, STUB_MODE: 'old', STUB_SEEN: seen, QUOTEMEM_DATA_DIR: box.dataDir },
  }));
  if (release !== null) {
    const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
    fs.writeFileSync(path.join(box.home, '.quotemem', 'service.lock'), JSON.stringify({
      pid: old.pid, startedAt: Date.now(), nonce: `n-${old.pid}`, url: `http://127.0.0.1:${port}`, release, boot: bootTime(),
    }), { mode: 0o600 });
  }
  await waitFor(async () => {
    try { return (await fetch(`http://127.0.0.1:${port}/health`)).ok; } catch { return false; }
  }, LAUNCH_MS + 5000, 'the older service to answer');
  return old;
}

// What reached a stub of `mode` (old: the older service; on Windows the recorded pid is its shim's).
const seenBy = (file, mode) => {
  try {
    return fs.readFileSync(file, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l)).filter((r) => r.mode === mode);
  } catch {
    return [];
  }
};
// A stub this file started, with what it started (Windows: the shim and its
// node), while it still runs: its pid is still its own.
function killTree(child) {
  if (ended(child)) return;
  if (windows) spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
  else try { process.kill(-child.pid, 'SIGKILL'); } catch { stopChild(child); }
}

test('an older service the plugins cannot replace: no token and no memory data are sent, the prompt does not wait, the user is told once per session', async () => {
  const seen = path.join(root, `seen-old-${Date.now()}.jsonl`);
  const box = sandbox();
  const port = await freePort();
  const env = envOf(box, port);
  // No lock, a recorded old release and a current one all need proof.
  for (const release of [null, '0.3.1', auto.SERVICE_RELEASE]) {
    const old = await olderService(box, port, seen, release);
    const saved = { PATH: process.env.PATH, HOME: process.env.HOME, USERPROFILE: process.env.USERPROFILE };
    Object.assign(process.env, { PATH: env.PATH, HOME: box.home, USERPROFILE: box.home });
    try {
      const settings = resolveSettings({}, env, {});
      const lines = [];
      const memory = new HookMemory({ settings, log: memoryLog(lines), host: 'test' });
      const session = `s-${release}`;
      const times = [];
      const answers = [];
      for (const text of ['Where do I live?', 'What did I say about my job?', 'Where do I live now?']) {
        const t0 = Date.now();
        answers.push(await memory.prompt({ session, turn: `t${times.length}`, text }));
        times.push(Date.now() - t0);
      }
      assert.ok(times.every((ms) => ms < 1500), `a prompt waited: ${times}`);
      assert.ok(answers.every((a) => a.kind === 'unavailable'), JSON.stringify(answers.map((a) => a.kind)));
      // It runs: not the header of a service that is not running.
      assert.ok(answers[0].context.includes(MEMORY_OFF_HEADER) && !answers[0].context.includes(SETUP_HEADER), answers[0].context);
      // Started by hand, only the user can stop it; started by a plugin, `npx quotemem stop` does.
      assert.match(answers[0].context, release === null
        ? /not started by the agents.*started yourself from an older release, stop it .*`uvx quotemem@latest serve`/s
        : /from an older release, restart it once with the current release: run `npx quotemem stop`/s);
      assert.doesNotMatch(answers[0].context, NOISE);
      assert.ok(answers.slice(1).every((a) => !a.context.includes(MEMORY_OFF_HEADER)), 'the note is given once per session');
      assert.ok(lines.some((l) => /listener/.test(l)), lines.join('\n'));
      // The MCP server tells the model the same, and sends no token or memory data either.
      const child = spawn(process.execPath, [SERVER], { env, stdio: ['pipe', 'pipe', 'pipe'] });
      let out = '';
      child.stdout.on('data', (d) => { out += d; });
      child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } } })}\n`);
      child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'quotemem_add', arguments: { messages: [{ role: 'user', content: 'My PIN is 4711.' }] } } })}\n`);
      try {
        await waitFor(() => out.includes('"id":2'), 8000, 'the tool answer');
      } finally {
        child.kill();
      }
      assert.match(out.split('\n').find((l) => l.includes('"id":2')), release === null
        ? /a service the user started from an older release, the user stops it .*`uvx quotemem@latest serve`/
        : /user's own service from an older release, restarting it once with `npx quotemem stop`/);
    } finally {
      Object.assign(process.env, saved);
    }
    assert.equal(ended(old), false, 'not stopped by the plugins');
    const toOld = seenBy(seen, 'old');
    assert.ok(toOld.length >= 1 && toOld.every((r) => ['/agent/listener', '/health'].includes(r.url) && !r.auth && r.body === 0), JSON.stringify(toOld));
    killTree(old);
    await waitFor(() => ended(old), 5000, 'the older service to stop');
    fs.rmSync(path.join(box.home, '.quotemem', 'service.lock'), { force: true });
  }
});

test('a changed host name does not make the local service foreign', async () => {
  const box = sandbox({ serviceEnv: { STUB_MODE: 'hang' } });
  const port = await freePort();
  const env = envOf(box, port);
  const settings = resolveSettings({}, env, {});
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const service = fakeService(box);
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the stub service');
  fs.writeFileSync(lockFile, JSON.stringify({ host: 'old-name.local', boot: bootTime(), pid: service.pid, startedAt: Date.now(), nonce: 'nH', url: settings.url }), { mode: 0o600 });
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env }).state, 'starting');
  assert.equal(auto.serviceState({ HOME: box.home, USERPROFILE: box.home }).running, true);
  const stop = await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
  assert.equal(stop.stopped, true, stop.message);
  assert.ok(ended(service));
  // A dead instance recorded under the old name is replaced, not kept for hours.
  fs.writeFileSync(lockFile, JSON.stringify({ host: 'old-name.local', boot: bootTime(), pid: freePid(), startedAt: Date.now() - 10 * 60_000, nonce: 'nH2', url: settings.url }), { mode: 0o600 });
  auto.resetAutostartMemo();
  assert.equal(auto.ensureService(settings, { env }).state, 'started');
  await waitFor(() => starts(box).length === 2, LAUNCH_MS, 'the new start');
  await auto.stopService({ HOME: box.home, USERPROFILE: box.home });
});

test('Windows: the service is stopped with what it started, in one step that reads it first; another program with the pid is left', { skip: !windows && 'Windows only (POSIX stops the process group)' }, async () => {
  // A stand-in service (`… quotemem serve`) that starts a process of its own.
  const kidFile = path.join(root, 'tree-kid.pid');
  const script = `const k = require('node:child_process').spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', ${JSON.stringify(mark)}, 'kid'], { stdio: 'ignore', windowsHide: true }); require('node:fs').writeFileSync(${JSON.stringify(kidFile)}, String(k.pid)); setInterval(() => {}, 1000);`;
  const service = held(spawn(process.execPath, ['-e', script, 'quotemem', 'serve'], { stdio: 'ignore', windowsHide: true }));
  await waitFor(() => fs.existsSync(kidFile) && Number(fs.readFileSync(kidFile, 'utf8')) > 0, 10_000, 'the service to start its process');
  const kid = Number(fs.readFileSync(kidFile, 'utf8'));
  const other = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'an', 'editor'], { stdio: 'ignore', windowsHide: true }));
  assert.equal(auto.stopServiceTree(other.pid), 'other');
  await sleep(500);
  assert.equal(ended(other), false, 'a program that is not the service runs on');
  assert.equal(auto.stopServiceTree(service.pid), 'stopped');
  await waitFor(() => ended(service), 5000, 'the service to stop');
  await waitFor(() => ownProcesses(mark, { pids: [kid] }).length === 0, 10_000, 'the process it started to stop');
  assert.equal(ended(other), false, 'the other program still runs');
  stopChild(other);
});

test('Windows: a process that got the service\'s pid after the service was recorded is left; what the service starts while it is stopped is stopped too', { skip: !windows && 'Windows only (POSIX stops the process group)' }, async () => {
  // A `quotemem serve` started after the record was written is not the recorded service.
  const recorded = Date.now() - 60_000;
  const later = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', `${mark}-later`, 'quotemem', 'serve'], { stdio: 'ignore', windowsHide: true }));
  await sleep(300);
  assert.equal(auto.stopServiceTree(later.pid, recorded), 'other');
  await sleep(500);
  assert.equal(ended(later), false, 'the later process runs on');
  assert.equal(auto.stopServiceTree(later.pid, Date.now()), 'stopped', 'recorded after its start: it is the one');
  await waitFor(() => ended(later), 5000, 'it to stop');
  // `quotemem stop` with such a record: the lock goes, the process stays.
  const box = sandbox();
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const again = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', `${mark}-again`, 'quotemem', 'serve'], { stdio: 'ignore', windowsHide: true }));
  await sleep(300);
  fs.mkdirSync(path.dirname(lockFile), { recursive: true });
  fs.writeFileSync(lockFile, JSON.stringify({ pid: again.pid, startedAt: recorded, nonce: 'nL', boot: bootTime() }), { mode: 0o600 });
  const stop = await auto.stopService({ HOME: box.home, USERPROFILE: box.home }, { waitMs: 1000 });
  assert.equal(stop.stopped, false, stop.message);
  assert.match(stop.message, /is not running \(another process has its pid now\)/);
  assert.equal(fs.existsSync(lockFile), false);
  assert.equal(ended(again), false);
  stopChild(again);
  // A service that keeps starting processes (outside its job, as uvx starts
  // the service): none started between the read of its tree and its stop
  // is left running.
  const busyMark = `${mark}-busy`;
  const script = `const cp = require('node:child_process'); let n = 0; setInterval(() => { if (n++ < 30) cp.spawn(process.execPath, ['-e', 'setTimeout(() => {}, 20000)', ${JSON.stringify(busyMark)}], { detached: true, stdio: 'ignore', windowsHide: true }).unref(); }, 50); setInterval(() => {}, 1000);`;
  const busy = held(spawn(process.execPath, ['-e', script, 'quotemem', 'serve'], { stdio: 'ignore', windowsHide: true }));
  await waitFor(() => ownProcesses(busyMark).length >= 4, 15_000, 'the busy service to start processes');
  assert.equal(auto.stopServiceTree(busy.pid, Date.now()), 'stopped');
  await waitFor(() => ended(busy), 5000, 'the busy service to stop');
  await sleep(1000);
  const left = ownProcesses(busyMark);
  stopOwn(busyMark);
  assert.deepEqual(left, [], 'no process it started is left');
});

test('a start that lost its lock, or could not record itself, stops the process it started, and only that one', async () => {
  const box = sandbox();
  const port = await freePort();
  const env = envOf(box, port);
  const settings = resolveSettings({}, env, {});
  const dir = path.join(box.home, '.quotemem');
  const lockFile = path.join(dir, 'service.lock');
  const sleepers = [];
  // A stand-in for what the start ran: its command line is a service's (`… quotemem serve`).
  const sleeper = (words = ['quotemem', 'serve']) => {
    const child = held(spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', ...words], { detached: true, stdio: 'ignore', windowsHide: true }));
    sleepers.push(child);
    return child;
  };
  // Another starter took the lock while this one spawned: this one's process is stopped, the record kept.
  const taken = { pid: process.pid, nonce: 'theirs', at: Date.now() };
  auto.resetAutostartMemo();
  const lost = auto.ensureService(settings, { env, spawnFn: () => { const c = sleeper(); fs.writeFileSync(lockFile, JSON.stringify(taken)); return c; } });
  assert.equal(lost.state, 'starting');
  await waitFor(() => ended(sleepers[0]), 3000, 'the extra process to stop');
  assert.equal(JSON.parse(fs.readFileSync(lockFile, 'utf8')).nonce, 'theirs');
  fs.unlinkSync(lockFile);
  // What the start ran had exited at once, and Windows gave its pid to another
  // program before the start was stopped: that program is not the service, so it runs on.
  auto.resetAutostartMemo();
  const reused = auto.ensureService(settings, { env, spawnFn: () => {
    const c = sleeper(['an', 'editor']);
    // That program has run for a while: Linux shows no command line while one is only starting.
    for (const end = Date.now() + 3000; !windows && !auto.commandLineOf(c.pid) && Date.now() < end;);
    fs.writeFileSync(lockFile, JSON.stringify(taken));
    return c;
  } });
  assert.equal(reused.state, 'starting');
  await sleep(1000);
  assert.equal(ended(sleepers[1]), false, 'a program that took the pid is not stopped');
  stopChild(sleepers[1]);
  fs.unlinkSync(lockFile);
  // The record cannot be written: the started process is stopped too.
  // (POSIX: Windows does not make a folder unwritable by its mode.)
  if (windows) return;
  auto.resetAutostartMemo();
  let failed;
  try {
    failed = auto.ensureService(settings, { env, spawnFn: () => { const c = sleeper(); fs.chmodSync(dir, 0o500); return c; } });
  } finally {
    fs.chmodSync(dir, 0o700);
  }
  assert.equal(failed.state, 'failed');
  await waitFor(() => ended(sleepers[2]), 3000, 'the unrecorded process to stop');
});

test('setup: Enter for the embedding key writes the chat key; a key shows as * on stderr when only stdin is a terminal', async () => {
  const { cmdSetup } = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs')).href);
  const { PassThrough, Writable } = await import('node:stream');
  const box = sandbox({ setup: false });
  const collect = (isTTY) => {
    const stream = new Writable({ write(chunk, _encoding, done) { stream.text += chunk; done(); } });
    stream.text = '';
    stream.isTTY = isTTY;
    stream.columns = 80;
    return stream;
  };
  const input = new PassThrough();
  input.isTTY = true;
  let raw = false;
  input.setRawMode = (on) => { if (on) raw = true; return input; };
  const output = collect(false); // `setup | tee`
  const echo = collect(true);
  // Custom: chat URL, model, Enter, Enter; embedding: Enter (the chat URL), model; review: Enter; chat key, Enter (the chat key);
  // the memory name: Enter.
  const answers = ['3', 'https://api.openai.com/v1', 'gpt-4o-mini', '', '', '', 'text-embedding-3-small', '', 'sk-typed-chat-EEEE', '', ''];
  const env = { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH };
  const done = cmdSetup({ 'no-check': true }, { env, input, output, echo, release: auto.SERVICE_RELEASE });
  for (const answer of answers) {
    await sleep(30);
    input.write(`${answer}\r`);
  }
  assert.equal(await done, 0, output.text);
  assert.ok(raw, 'the terminal is in raw mode, so it echoes nothing itself');
  assert.match(echo.text, /gpt-4o-mini/, 'plain answers are echoed to stderr');
  assert.match(echo.text, /\n\*{18}\n\n/, 'the key shows one * per character');
  assert.doesNotMatch(output.text + echo.text, /sk-typed-chat/);
  const saved = auto.readEnvFile(path.join(box.home, '.quotemem', 'service.env'));
  assert.equal(saved.QUOTEMEM_CHAT_API_KEY, 'sk-typed-chat-EEEE');
  assert.equal(saved.QUOTEMEM_EMBED_API_KEY, 'sk-typed-chat-EEEE', 'written out, so DASHSCOPE_API_KEY elsewhere cannot replace it');

  // --yes: the same, from the environment; another host needs its own key.
  const yes = sandbox({ setup: false });
  const same = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--chat-url', 'https://api.openai.com/v1', '--chat-model', 'gpt-4o-mini', '--embed-model', 'text-embedding-3-small'],
    { env: { HOME: yes.home, USERPROFILE: yes.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-env-chat-FFFF', DASHSCOPE_API_KEY: 'sk-dash-GGGG' }, encoding: 'utf8' });
  assert.equal(same.status, 0, same.stderr);
  assert.equal(
    auto.readEnvFile(path.join(yes.home, '.quotemem', 'service.env')).QUOTEMEM_EMBED_API_KEY,
    'sk-env-chat-FFFF');
  const otherHost = sandbox({ setup: false });
  const refusedRun = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--chat-url', 'https://api.deepseek.com/v1', '--chat-model', 'deepseek-chat',
    '--embed-url', 'https://api.openai.com/v1', '--embed-model', 'text-embedding-3-small'],
  { env: { HOME: otherHost.home, USERPROFILE: otherHost.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-env-chat-FFFF' }, encoding: 'utf8' });
  assert.equal(refusedRun.status, 2);
  assert.match(refusedRun.stderr, /QUOTEMEM_EMBED_API_KEY/);
  assert.doesNotMatch(refusedRun.stdout + refusedRun.stderr, /sk-env-chat/);
});

test('setup presets: default is the competition configuration with one key, fast turns thinking off, custom keeps what is saved', async () => {
  const { CHAT_REASONING, PRESETS } = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs')).href);
  const dashscope = 'https://dashscope.aliyuncs.com/compatible-mode/v1';
  const competition = {
    QUOTEMEM_CHAT_BASE_URL: dashscope,
    QUOTEMEM_CHAT_MODEL: 'deepseek-v4.1-flash-1017',
    QUOTEMEM_CHAT_STRUCTURED_OUTPUT: 'json_object',
    QUOTEMEM_CHAT_MODEL_PATTERN: 'deepseek-v4\\.1-flash(?:-1017)?|deepseek-v4-1-flash-[0-9]{6}',
    QUOTEMEM_EMBED_BASE_URL: dashscope,
    QUOTEMEM_EMBED_MODEL: 'qwen3.7-text-embedding',
  };
  assert.deepEqual(PRESETS.default.values, { ...competition, QUOTEMEM_CHAT_REASONING: CHAT_REASONING.high });
  assert.deepEqual(PRESETS.fast.values, { ...competition, QUOTEMEM_CHAT_REASONING: CHAT_REASONING.off });
  const reported = new RegExp(`^(?:${competition.QUOTEMEM_CHAT_MODEL_PATTERN})$`);
  for (const id of ['deepseek-v4.1-flash-1017', 'deepseek-v4.1-flash', 'deepseek-v4-1-flash-261017']) assert.match(id, reported);
  for (const id of ['deepseek-v4-1-flash', 'deepseek-v4.1-flash-1018', 'deepseek-chat', 'xdeepseek-v4.1-flash']) assert.doesNotMatch(id, reported);

  const setup = (box, args, env = {}, input) => spawnSync(process.execPath, [CLI, 'setup', ...args], { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, ...env }, encoding: 'utf8', input });
  const saved = (box) =>
    withoutName(auto.readEnvFile(path.join(box.home, '.quotemem', 'service.env')));
  const text = (box) => fs.readFileSync(path.join(box.home, '.quotemem', 'service.env'), 'utf8');

  // --yes with nothing saved and no option: the default preset; one key for both models.
  const box = sandbox({ setup: false });
  const first = setup(box, ['--yes', '--no-check'], { QUOTEMEM_CHAT_API_KEY: 'sk-dash-one-HHHH' });
  assert.equal(first.status, 0, first.stderr);
  assert.match(first.stdout, /^preset: default; from the environment: QUOTEMEM_CHAT_API_KEY$/m);
  assert.doesNotMatch(first.stdout + first.stderr, /sk-dash-one/);
  assert.deepEqual(saved(box), { ...PRESETS.default.values, QUOTEMEM_CHAT_API_KEY: 'sk-dash-one-HHHH', QUOTEMEM_EMBED_API_KEY: 'sk-dash-one-HHHH', QUOTEMEM_REVIEW: 'standard' });
  assert.match(text(box), /^# preset: default, the competition configuration/m);
  assertMode(path.join(box.home, '.quotemem', 'service.env'), 0o600);

  // --preset fast keeps the saved key (same endpoint) and turns thinking off.
  const fast = setup(box, ['--yes', '--no-check', '--preset', 'fast']);
  assert.equal(fast.status, 0, fast.stderr);
  assert.deepEqual(saved(box), { ...PRESETS.fast.values, QUOTEMEM_CHAT_API_KEY: 'sk-dash-one-HHHH', QUOTEMEM_EMBED_API_KEY: 'sk-dash-one-HHHH', QUOTEMEM_REVIEW: 'standard' });
  assert.match(text(box), /^# preset: fast$/m);
  // The default preset with --chat-reasoning off is the fast preset.
  const viaFlag = setup(box, ['--yes', '--no-check', '--preset', 'default', '--chat-reasoning', 'off']);
  assert.equal(viaFlag.status, 0, viaFlag.stderr);
  assert.equal(saved(box).QUOTEMEM_CHAT_REASONING, CHAT_REASONING.off);

  // DASHSCOPE_API_KEY serves a preset; another chat model drops the preset's pattern.
  const other = sandbox({ setup: false });
  const swapped = setup(other, ['--yes', '--no-check', '--preset', 'default', '--chat-model', 'qwen-plus'], { DASHSCOPE_API_KEY: 'sk-dash-env-IIII' });
  assert.equal(swapped.status, 0, swapped.stderr);
  assert.match(swapped.stdout, /from the environment: DASHSCOPE_API_KEY/);
  const swappedValues = saved(other);
  assert.equal(swappedValues.QUOTEMEM_CHAT_MODEL, 'qwen-plus');
  assert.equal(swappedValues.QUOTEMEM_CHAT_MODEL_PATTERN, undefined, 'the pattern belonged to the preset model');
  assert.equal(swappedValues.QUOTEMEM_CHAT_REASONING, CHAT_REASONING.high);
  assert.equal(swappedValues.QUOTEMEM_EMBED_API_KEY, 'sk-dash-env-IIII');
  assert.match(text(other), /^# preset: custom$/m);

  // Without --preset, saved settings are kept (custom): only the key changes here.
  const rerun = setup(box, ['--yes', '--no-check'], { QUOTEMEM_CHAT_API_KEY: 'sk-dash-two-JJJJ' });
  assert.equal(rerun.status, 0, rerun.stderr);
  assert.match(rerun.stdout, /^preset: custom/m);
  assert.deepEqual(saved(box), { ...PRESETS.fast.values, QUOTEMEM_CHAT_API_KEY: 'sk-dash-two-JJJJ', QUOTEMEM_EMBED_API_KEY: 'sk-dash-two-JJJJ', QUOTEMEM_REVIEW: 'standard' });

  // Custom over the saved preset: thinking at the provider's default, another chat endpoint.
  const custom = setup(box, ['--yes', '--no-check', '--preset', 'custom', '--chat-url', 'https://api.deepseek.com/v1', '--chat-model', 'deepseek-chat', '--chat-reasoning', 'default'],
    { QUOTEMEM_CHAT_API_KEY: 'sk-deepseek-KKKK' });
  assert.equal(custom.status, 0, custom.stderr);
  const customValues = saved(box);
  // An empty value would mean thinking off to the service; `none` sends no reasoning parameters.
  assert.equal(customValues.QUOTEMEM_CHAT_REASONING, CHAT_REASONING.none);
  assert.match(text(box), /^QUOTEMEM_CHAT_REASONING=none$/m);
  assert.equal(customValues.QUOTEMEM_CHAT_MODEL_PATTERN, undefined);
  assert.equal(customValues.QUOTEMEM_CHAT_API_KEY, 'sk-deepseek-KKKK');
  assert.equal(customValues.QUOTEMEM_EMBED_BASE_URL, dashscope);
  assert.equal(customValues.QUOTEMEM_EMBED_API_KEY, 'sk-dash-two-JJJJ', 'the saved embedding key, same endpoint');

  // Refusals name the option, never a value.
  for (const [args, pattern] of [[['--preset', 'turbo'], /--preset is default, fast, local or custom/], [['--chat-reasoning', 'max'], /--chat-reasoning is high, off or default/]]) {
    const refused = setup(box, ['--yes', '--no-check', ...args]);
    assert.equal(refused.status, 2);
    assert.match(refused.stderr, pattern);
  }

  // Asked: Enter takes the recommended preset and asks one key; Enter later keeps it.
  const asked = sandbox({ setup: false });
  const one = setup(asked, ['--no-check'], {}, '\n\nsk-typed-dash-LLLL\n');
  assert.equal(one.status, 0, one.stdout + one.stderr);
  assert.equal((one.stdout.match(/API key/g) ?? []).length, 1, 'one key question');
  assert.match(one.stdout, /\nModel Studio API key \(bailian\.console\.aliyun\.com, China region\): \nMemory name: [^]*?\nname \[[^\]]*\]: \nSaved to /, 'the key, then the memory name');
  assert.doesNotMatch(one.stdout + one.stderr, /sk-typed-dash/);
  assert.deepEqual(saved(asked), { ...PRESETS.default.values, QUOTEMEM_CHAT_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_EMBED_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_REVIEW: 'standard' });
  const toFast = setup(asked, ['--no-check'], {}, '2\n\n\n');
  assert.equal(toFast.status, 0, toFast.stdout + toFast.stderr);
  assert.match(toFast.stdout, /4\) keep the saved settings \(preset default\)/);
  assert.deepEqual(saved(asked), { ...PRESETS.fast.values, QUOTEMEM_CHAT_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_EMBED_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_REVIEW: 'standard' });
  const kept = setup(asked, ['--no-check'], {}, '4\n\n\n');
  assert.equal(kept.status, 0, kept.stdout + kept.stderr);
  assert.deepEqual(saved(asked), { ...PRESETS.fast.values, QUOTEMEM_CHAT_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_EMBED_API_KEY: 'sk-typed-dash-LLLL', QUOTEMEM_REVIEW: 'standard' });
});

test('setup asks the review: standard by default, fixed per store; --review and QUOTEMEM_REVIEW for --yes', async () => {
  const { DEFAULT_REVIEW, PRESETS, REVIEWS, reviewOf } = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs')).href);
  assert.deepEqual(Object.keys(REVIEWS), ['fast', 'standard', 'full']);
  assert.equal(DEFAULT_REVIEW, 'standard');
  assert.deepEqual([{}, { QUOTEMEM_REVIEW: 'Full' }, { QUOTEMEM_REVIEW: 'max' }].map(reviewOf), ['standard', 'full', null]);
  const setup = (box, args, env = {}, input) => spawnSync(process.execPath, [CLI, 'setup', ...args], { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, ...env }, encoding: 'utf8', input });
  const file = (box) => path.join(box.home, '.quotemem', 'service.env');
  const saved = (box) => withoutName(auto.readEnvFile(file(box)));
  const key = { QUOTEMEM_CHAT_API_KEY: 'sk-review-MMMM' };

  // --yes: standard unless asked; the preset stays the preset (the review is not a model setting).
  const box = sandbox({ setup: false });
  const first = setup(box, ['--yes', '--no-check'], key);
  assert.equal(first.status, 0, first.stderr);
  assert.match(first.stdout, /preset default, review standard/);
  assert.match(fs.readFileSync(file(box), 'utf8'), /^QUOTEMEM_REVIEW=standard$/m);
  const full = setup(box, ['--yes', '--no-check', '--preset', 'default', '--review', 'FULL']);
  assert.equal(full.status, 0, full.stderr);
  assert.deepEqual(saved(box), { ...PRESETS.default.values, QUOTEMEM_CHAT_API_KEY: 'sk-review-MMMM', QUOTEMEM_EMBED_API_KEY: 'sk-review-MMMM', QUOTEMEM_REVIEW: 'full' });
  assert.match(fs.readFileSync(file(box), 'utf8'), /^# preset: default, the competition configuration/m);
  assertMode(file(box), 0o600);
  // Without --review the saved review is kept, also with another preset.
  const keep = setup(box, ['--yes', '--no-check', '--preset', 'fast']);
  assert.equal(keep.status, 0, keep.stderr);
  assert.equal(saved(box).QUOTEMEM_REVIEW, 'full');
  assert.equal(saved(box).QUOTEMEM_CHAT_REASONING, 'off', 'the fast preset is thinking off, not the fast review');
  // QUOTEMEM_REVIEW of the environment, under --review.
  const fromEnv = setup(box, ['--yes', '--no-check'], { QUOTEMEM_REVIEW: 'fast' });
  assert.equal(fromEnv.status, 0, fromEnv.stderr);
  assert.match(fromEnv.stdout, /from the environment: .*QUOTEMEM_REVIEW/);
  assert.equal(saved(box).QUOTEMEM_REVIEW, 'fast');
  const flagWins = setup(box, ['--yes', '--no-check', '--review', 'standard'], { QUOTEMEM_REVIEW: 'full' });
  assert.equal(flagWins.status, 0, flagWins.stderr);
  assert.equal(saved(box).QUOTEMEM_REVIEW, 'standard');
  // Refusals name the option or the variable; nothing is written.
  const before = fs.readFileSync(file(box), 'utf8');
  const badFlag = setup(box, ['--yes', '--no-check', '--review', 'max']);
  assert.equal(badFlag.status, 2);
  assert.match(badFlag.stderr, /--review is fast, standard or full/);
  const badEnv = setup(box, ['--yes', '--no-check'], { QUOTEMEM_REVIEW: 'thorough' });
  assert.equal(badEnv.status, 2);
  assert.match(badEnv.stderr, /QUOTEMEM_REVIEW is fast, standard or full/);
  assert.equal(fs.readFileSync(file(box), 'utf8'), before);

  // Asked: after the models, before the key; Enter keeps the saved review, else standard.
  const asked = sandbox({ setup: false });
  const one = setup(asked, ['--no-check'], {}, '\n\nsk-typed-review-NNNN\n');
  assert.equal(one.status, 0, one.stdout + one.stderr);
  assert.match(one.stdout, /\nReview \(fixed when the store is created\):\n/);
  assert.match(one.stdout, /\n {2}1\) fast: local rules only\n/);
  assert.match(one.stdout, /\n {2}2\) standard \(recommended\): the model checks memories that may update stored ones\n/);
  assert.match(one.stdout, /\n {2}3\) full: the model checks every new memory\n/);
  assert.match(one.stdout, /choose \[2\]: [\s\S]*API key/, 'standard is the default, asked before the key');
  assert.equal(saved(asked).QUOTEMEM_REVIEW, 'standard');
  const toFull = setup(asked, ['--no-check'], {}, '1\n3\n\n');
  assert.equal(toFull.status, 0, toFull.stdout + toFull.stderr);
  assert.equal(saved(asked).QUOTEMEM_REVIEW, 'full');
  const again = setup(asked, ['--no-check'], {}, '4\n\n\n');
  assert.equal(again.status, 0, again.stdout + again.stderr);
  assert.match(again.stdout, /choose \[3\]: /, 'Enter keeps the saved review');
  assert.equal(saved(asked).QUOTEMEM_REVIEW, 'full');
  const flagged = setup(asked, ['--no-check', '--review', 'fast'], {}, '4\n\n');
  assert.equal(flagged.status, 0, flagged.stdout + flagged.stderr);
  assert.doesNotMatch(flagged.stdout, /Review \(/, '--review skips the question');
  assert.equal(saved(asked).QUOTEMEM_REVIEW, 'fast');

  // A store already exists: changing the review says how to move it, and how to keep it.
  const store = sandbox({ setup: false });
  writeUvx(store.bin, '');
  Object.assign(key, { PATH: `${store.bin}${path.delimiter}${process.env.PATH}` });
  assert.equal(setup(store, ['--yes', '--no-check'], key).status, 0);
  const dataDir = path.join(store.home, '.local', 'share', 'quotemem');
  const made = (dir, providers) => {
    fs.mkdirSync(path.join(dir, 'workspace'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'workspace', 'workspace.json'), JSON.stringify({ providers: { add_mode: 'agent', ...providers } }));
  };
  made(dataDir, {});
  const same = setup(store, ['--yes', '--no-check', '--review', 'standard'], key);
  assert.doesNotMatch(same.stdout, /keeps the review it was created with/);
  const moved = setup(store, ['--yes', '--no-check', '--review', 'full'], key);
  assert.equal(moved.status, 0, moved.stderr);
  assert.match(moved.stdout, /keeps the review it was created with \(standard\)/);
  assert.doesNotMatch(moved.stdout, /same release/, 'an older one would leave out kept privacy data');
  assert.ok(moved.stdout.includes(`quotemem rebuild --from ${dataDir} --to <new data dir> --review full`), moved.stdout);
  assert.match(moved.stdout, /quotemem setup --review standard/);
  // The store of the folder that is named now counts, and not the review saved before.
  const next = path.join(store.home, 'rebuilt');
  made(next, { review: 'fast' });
  fs.appendFileSync(file(store), `QUOTEMEM_DATA_DIR=${next}\n`);
  assert.doesNotMatch(setup(store, ['--yes', '--no-check', '--review', 'fast'], key).stdout, /keeps the review/);
  assert.match(setup(store, ['--yes', '--no-check', '--review', 'full'], key).stdout, /keeps the review it was created with \(fast\)/);
  assert.match(setup(store, ['--yes', '--no-check'], key).stdout, /quotemem setup --review fast/, 'also the next time');
});

test('status and doctor name what service.env gives only while no service says what it uses, and show no value', () => {
  const box = sandbox({ setup: false });
  const env = {
    HOME: box.home, USERPROFILE: box.home,
    PATH: process.env.PATH, QUOTEMEM_URL: DOWN_URL,
  };
  const told = (command) => spawnSync(process.execPath, [CLI, command], { env, encoding: 'utf8' }).stdout;
  assert.doesNotMatch(told('status') + told('doctor'), /gives its next start/);
  const file = path.join(box.home, '.quotemem', 'service.env');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, 'QUOTEMEM_CHAT_MODEL=sk-in-no-place\nQUOTEMEM_CHAT_API_KEY=sk-in-its-line\nQUOTEMEM_JUDGE_MODEL=\n', { mode: 0o600 });
  for (const command of ['status', 'doctor']) {
    const said = told(command);
    assert.ok(said.includes(`the service does not say what it uses. ${file} gives its next start QUOTEMEM_CHAT_MODEL, QUOTEMEM_CHAT_API_KEY; `), said);
    assert.doesNotMatch(said, /sk-in/);
  }
});

test('setup over a store drops the models chosen on the memory console, and says what a running service keeps', async () => {
  const box = sandbox({ setup: false });
  const calls = path.join(box.home, 'calls.json');
  writeUvx(box.bin, [
    "const fs = require('node:fs');",
    "const args = process.argv.slice(2);",
    "const command = args.slice(args.indexOf('quotemem') + 1);",
    `const file = ${JSON.stringify(calls)};`,
    "fs.writeFileSync(file, JSON.stringify([...(fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : []), [command, process.env.QUOTEMEM_CHAT_MODEL]]));",
    "if (command[0] === 'check') { console.log(JSON.stringify({ status: 'checked', ok: true })); process.exit(0); }",
    `const mode = fs.existsSync(${JSON.stringify(`${calls}.mode`)}) ? fs.readFileSync(${JSON.stringify(`${calls}.mode`)}, 'utf8') : '';`,
    "if (mode) { console.error(JSON.stringify({ status: 'failed', code: mode, message: 'no' })); process.exit(1); }",
  ].join('\n'));
  const setup = (args, url = DOWN_URL) => {
    fs.rmSync(calls, { force: true });
    const run = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--preset', 'custom', '--chat-url', 'https://api.deepseek.com/v1', '--embed-model', 'm', '--chat-model', ...args], {
      env: { HOME: box.home, USERPROFILE: box.home, PATH: `${box.bin}${path.delimiter}${process.env.PATH}`, QUOTEMEM_CHAT_API_KEY: 'sk-setup-OOOO', QUOTEMEM_URL: url }, encoding: 'utf8',
    });
    assert.equal(run.status, 0, run.stdout + run.stderr);
    return { said: run.stdout, calls: fs.existsSync(calls) ? JSON.parse(fs.readFileSync(calls, 'utf8')) : [] };
  };
  const drop = ['settings', 'clear', 'models', '--next-start'];
  // Without a store nobody can have chosen anything.
  assert.deepEqual(setup(['one']).calls, [[['check'], 'one']]);
  fs.mkdirSync(path.join(box.home, '.local', 'share', 'quotemem', 'workspace'), { recursive: true });
  // The choice goes before the check, so the check calls what setup has saved.
  const over = setup(['two']);
  assert.deepEqual(over.calls, [[drop, 'two'], [['check'], 'two']]);
  assert.doesNotMatch(over.said, /still count|running service/);
  // Where the settings are locked no choice counts; any other refusal is said.
  fs.writeFileSync(`${calls}.mode`, 'settings_locked');
  assert.doesNotMatch(setup(['two', '--no-check']).said, /still count/);
  fs.writeFileSync(`${calls}.mode`, 'service_unreachable');
  assert.match(setup(['two', '--no-check']).said, /^If you chose models on the memory console, they still count before these\. Undo the choice/m);
  const script = `
    require('node:http').createServer((q, a) => a.end('{}'))
      .listen(${await freePort()}, '127.0.0.1', function () { console.log(this.address().port); });
  `;
  const running = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'inherit'] });
  try {
    const port = await new Promise((resolve) => { running.stdout.once('data', (text) => resolve(Number(text))); });
    assert.match(setup(['two', '--no-check'], `http://127.0.0.1:${port}`).said, /^The running service keeps its settings until you start it again\. Run `quotemem stop`, then `quotemem start`\.$/m);
  } finally {
    running.kill();
  }
});

test('setup: each numbered question takes the option name, in any case, as well as the number', async () => {
  const { PRESETS } = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs')).href);
  const setup = (box, input) => spawnSync(process.execPath, [CLI, 'setup', '--no-check'], { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH }, encoding: 'utf8', input });
  const saved = (box) =>
    withoutName(auto.readEnvFile(path.join(box.home, '.quotemem', 'service.env')));
  const keys = (key) => ({ QUOTEMEM_CHAT_API_KEY: key, QUOTEMEM_EMBED_API_KEY: key });

  // Models and review by name.
  const box = sandbox({ setup: false });
  const fast = setup(box, 'Fast\nSTANDARD\nsk-typed-name-OOOO\n');
  assert.equal(fast.status, 0, fast.stdout + fast.stderr);
  assert.match(fast.stdout, /1\) default \(recommended\): DeepSeek V4\.1 Flash/);
  assert.deepEqual(saved(box), { ...PRESETS.fast.values, ...keys('sk-typed-name-OOOO'), QUOTEMEM_REVIEW: 'standard' });
  const def = setup(box, 'default\nfull\n\n');
  assert.equal(def.status, 0, def.stdout + def.stderr);
  assert.deepEqual(saved(box), { ...PRESETS.default.values, ...keys('sk-typed-name-OOOO'), QUOTEMEM_REVIEW: 'full' });

  // Custom by name, with its structured output and thinking by name; then keep.
  // Custom: chat URL, model, structured output, thinking; embedding URL (Enter:
  // the chat URL), model; the review; the chat key, the embedding key (Enter: the chat key).
  const custom = setup(box, `${['custom', 'https://api.openai.com/v1', 'gpt-4o-mini', 'JSON_OBJECT', 'High', '', 'text-embedding-3-small', 'Fast', 'sk-custom-name-QQQQ', ''].join('\n')}\n`);
  assert.equal(custom.status, 0, custom.stdout + custom.stderr);
  const customValues = saved(box);
  assert.equal(customValues.QUOTEMEM_CHAT_STRUCTURED_OUTPUT, 'json_object');
  assert.equal(customValues.QUOTEMEM_CHAT_REASONING, 'high');
  assert.equal(customValues.QUOTEMEM_REVIEW, 'fast');
  const thinking = setup(box, `${['custom', '', '', 'json_schema', 'DEFAULT', '', '', 'standard', '', ''].join('\n')}\n`);
  assert.equal(thinking.status, 0, thinking.stdout + thinking.stderr);
  assert.equal(saved(box).QUOTEMEM_CHAT_REASONING, 'none', "`default` is the provider's default");
  assert.equal(saved(box).QUOTEMEM_CHAT_STRUCTURED_OUTPUT, 'json_schema');
  const kept = setup(box, 'KEEP\nfull\n\n\n');
  assert.equal(kept.status, 0, kept.stdout + kept.stderr);
  assert.equal(saved(box).QUOTEMEM_CHAT_MODEL, 'gpt-4o-mini');
  assert.equal(saved(box).QUOTEMEM_REVIEW, 'full');
  assert.equal(saved(box).QUOTEMEM_CHAT_API_KEY, 'sk-custom-name-QQQQ');

  // Neither a number nor a name: asked again, naming both.
  const other = sandbox({ setup: false });
  const retried = setup(other, 'turbo\n0\n2\nthorough\n9\nstandard\nsk-retried-RRRR\n');
  assert.equal(retried.status, 0, retried.stdout + retried.stderr);
  assert.equal((retried.stdout.match(/ {2}type a number from 1 to 4 or its name\n/g) ?? []).length, 2, retried.stdout);
  assert.equal((retried.stdout.match(/ {2}type a number from 1 to 3 or its name\n/g) ?? []).length, 2, retried.stdout);
  const localBox = sandbox({ setup: false });
  const local = setup(localBox, 'LOCAL\nstandard\nstub-chat-value\n');
  assert.equal(local.status, 0, local.stdout + local.stderr);
  assert.deepEqual(saved(localBox), { ...PRESETS.local.values, QUOTEMEM_CHAT_API_KEY: 'stub-chat-value', QUOTEMEM_REVIEW: 'standard' });
  assert.deepEqual(saved(other), { ...PRESETS.fast.values, ...keys('sk-retried-RRRR'), QUOTEMEM_REVIEW: 'standard' });
});

test('setup: the key question of the default and fast presets names the Model Studio key and where to get it', () => {
  const setup = (box, input) => spawnSync(process.execPath, [CLI, 'setup', '--no-check'], { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH }, encoding: 'utf8', input });
  const note = '\nModel Studio API key (bailian.console.aliyun.com, China region): ';
  for (const input of ['\n\nsk-typed-note-SSSS\n', 'fast\n\nsk-typed-note-SSSS\n']) {
    const run = setup(sandbox({ setup: false }), input);
    assert.equal(run.status, 0, run.stdout + run.stderr);
    assert.ok(run.stdout.includes(note), run.stdout);
    assert.doesNotMatch(run.stdout + run.stderr, /sk-typed-note/);
  }
  // Custom endpoints: no note.
  const custom = setup(sandbox({ setup: false }), `${['custom', 'https://api.openai.com/v1', 'gpt-4o-mini', '', '', '', 'm', '', 'sk-typed-note-TTTT', ''].join('\n')}\n`);
  assert.equal(custom.status, 0, custom.stdout + custom.stderr);
  assert.doesNotMatch(custom.stdout, /bailian|Model Studio API key/);
});

test('setup: a key Model Studio refuses for the default or fast preset names the Model Studio key; other failures get their own hint', () => {
  /** A stub `quotemem check` that prints a failed report with `code` and exits 1. */
  const failing = (box, code) => writeUvx(box.bin, `console.log(JSON.stringify({ code: ${JSON.stringify(code)}, hint: 'The embedding provider refused the key; check QUOTEMEM_EMBED_API_KEY', ok: false, role: 'embedding', status: 'checked' }));\nprocess.exit(1);\n`);
  const setup = (box, args, env) => spawnSync(process.execPath, [CLI, 'setup', '--yes', ...args], { env: { HOME: box.home, USERPROFILE: box.home, PATH: `${box.bin}${path.delimiter}${process.env.PATH}`, ...env }, encoding: 'utf8' });
  const modelStudio = 'Use a Model Studio key (bailian.console.aliyun.com, China region), not a DeepSeek key; run `quotemem setup` again.\n';
  for (const [preset, code] of [['default', 'http_401'], ['fast', 'http_401'], ['default', 'http_403']]) {
    const box = sandbox({ setup: false });
    failing(box, code);
    const run = setup(box, ['--preset', preset, '--review', 'standard'], { DASHSCOPE_API_KEY: 'sk-refused-dash-UUUU' });
    assert.equal(run.status, 1, run.stdout + run.stderr);
    const hint = code === 'http_403'
      ? 'Check that the model is activated and your account or API key is allowed to use it.\n'
      : modelStudio;
    assert.equal(afterCheckNotice(run),
      `Check failed: embedding model, HTTP ${code.slice(5)}.\n${hint}`);
    assert.doesNotMatch(run.stdout, /"code"/, 'the report is summed up, not shown');
    assert.doesNotMatch(run.stdout + run.stderr, /sk-refused-dash/);
    assert.ok(fs.existsSync(path.join(box.home, '.quotemem', 'service.env')), 'the settings are saved');
  }
  // Another failure with a preset, and a refused key on custom endpoints: their own hint.
  const busy = sandbox({ setup: false });
  failing(busy, 'http_429');
  const limited = setup(busy, ['--preset', 'default'], { DASHSCOPE_API_KEY: 'sk-refused-dash-UUUU' });
  assert.equal(limited.status, 1);
  assert.equal(afterCheckNotice(limited),
    'Check failed: embedding model, HTTP 429.\n' +
    'The provider is rate limiting or out of quota; run `quotemem check` later.\n');
  const custom = sandbox({ setup: false });
  failing(custom, 'http_401');
  const run = setup(custom, ['--chat-url', 'https://api.deepseek.com/v1', '--chat-model', 'deepseek-chat', '--embed-model', 'm'], { QUOTEMEM_CHAT_API_KEY: 'sk-refused-custom-VVVV' });
  assert.equal(run.status, 1, run.stdout + run.stderr);
  assert.equal(afterCheckNotice(run),
    'Check failed: embedding model, HTTP 401.\n' +
    'The embedding key was refused. Run `quotemem setup` again with a working key.\n');
  assert.doesNotMatch(run.stdout, /Model Studio|bailian/);
  assert.doesNotMatch(run.stdout + run.stderr, /sk-refused-custom/);
});

test('setup refuses a model URL whose host is not plain, before writing anything', () => {
  const box = sandbox({ setup: false });
  const run = spawnSync(process.execPath, [CLI, 'setup', '--yes', '--no-check', '--chat-url', 'http://127.0.0.1\\.evil.example.com/v1', '--chat-model', 'm', '--embed-model', 'e'],
    { env: { HOME: box.home, USERPROFILE: box.home, PATH: process.env.PATH, QUOTEMEM_CHAT_API_KEY: 'sk-plain-NNNN' }, encoding: 'utf8' });
  assert.equal(run.status, 2, run.stderr);
  assert.match(run.stderr, /QUOTEMEM_CHAT_BASE_URL must be an https URL \(or http on this computer\) without credentials/);
  assert.ok(!fs.existsSync(path.join(box.home, '.quotemem', 'service.env')));
  assert.doesNotMatch(run.stdout + run.stderr, /sk-plain/);
});

test('a start hands the plugin\'s user to the service as its default user, unless service.env names one', async () => {
  const { osUser } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
  const cases = [
    // QUOTEMEM_USER_ID of the plugin's environment (or ~/.quotemem/env), which the service does not read.
    [{}, { QUOTEMEM_USER_ID: 'quei' }, 'quei'],
    // None set: the OS user name, as the plugin stores under it.
    [{}, { QUOTEMEM_USER_ID: '' }, osUser() || 'default'],
    // service.env's own setting is the service's.
    [{ QUOTEMEM_USER_ID: 'from-service-env' }, { QUOTEMEM_USER_ID: 'quei' }, 'from-service-env'],
  ];
  for (const [serviceEnv, extra, user] of cases) {
    const box = sandbox({ serviceEnv });
    const env = envOf(box, await freePort(), extra);
    const settings = resolveSettings({}, env, {});
    const seen = [];
    const spawnFn = (_command, _args, options) => { seen.push(options.env); return { pid: undefined, started: true, on() {}, unref() {} }; };
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(settings, { env, spawnFn }).state, 'started', JSON.stringify(extra));
    assert.equal(seen.length, 1);
    assert.equal(seen[0].QUOTEMEM_USER_ID, user, `${JSON.stringify(serviceEnv)} ${JSON.stringify(extra)}`);
    assert.equal(seen[0].QUOTEMEM_URL, undefined, 'nothing else of the plugin\'s identity is passed on');
  }
  assert.equal(auto.startEnvironment({ PATH: '/usr/bin' }, {}, null).QUOTEMEM_USER_ID, undefined, 'no user: the service finds its own');
  auto.resetAutostartMemo();
});

test('a start asks for the tray extra from the environment the service runs with', async () => {
  const cases = [['linux', { DISPLAY: ':0' }, 'quotemem[tray]'], ['linux', {}, 'quotemem'],
    ['linux', { DISPLAY: 'localhost:10.0', SSH_CONNECTION: 'client 50000 server 22' }, 'quotemem'], ['darwin', { DISPLAY: ':0' }, 'quotemem']];
  for (const [platform, extra, from] of cases) {
    const box = sandbox();
    const env = envOf(box, await freePort(), extra);
    const settings = resolveSettings({}, env, {});
    const calls = [];
    const spawnFn = (_command, args) => { calls.push(args); return { pid: undefined, started: true, on() {}, unref() {} }; };
    auto.resetAutostartMemo();
    assert.equal(auto.ensureService(settings, { env, spawnFn, platform }).state, 'started', `${platform} ${JSON.stringify(extra)}`);
    assert.deepEqual(calls.map((args) => args[1]), [`${from}==${auto.SERVICE_RELEASE}`], `${platform} ${JSON.stringify(extra)}`);
  }
  auto.resetAutostartMemo();
});

// The desktop app's folder (packaging): bundle.json, python/ (python.exe on
// Windows, bin/python3 elsewhere) running `script`, and app/, the npm
// package. It sits in a folder whose name has a space and Chinese
// characters, as a user's may. With `app`, the package (package.json and
// integrations/, without tests) is copied into app/, so its CLI runs from
// the app; `from` is where its core would be.
function fakeBundle(script, { app = false } = {}) {
  seq += 1;
  const bundleRoot = path.join(root, `安装 测试 ${seq}`, 'QuoteMem');
  const python = writeProgram(windows ? path.join(bundleRoot, 'python') : path.join(bundleRoot, 'python', 'bin'), windows ? 'python' : 'python3', script);
  fs.writeFileSync(path.join(bundleRoot, 'bundle.json'), JSON.stringify({ version: auto.SERVICE_RELEASE, python: '3.12' }));
  const appDir = path.join(bundleRoot, 'app');
  const from = path.join(appDir, 'integrations', 'core');
  fs.mkdirSync(from, { recursive: true });
  if (app) {
    const pkg = path.resolve(CORE, '..', '..');
    fs.copyFileSync(path.join(pkg, 'package.json'), path.join(appDir, 'package.json'));
    fs.cpSync(path.join(pkg, 'integrations'), path.join(appDir, 'integrations'), {
      recursive: true, filter: (source) => !['test', 'node_modules'].includes(path.basename(source)),
    });
  }
  return { root: bundleRoot, python, app: appDir, from, cli: path.join(appDir, 'integrations', 'cli', 'quotemem.mjs') };
}

/** Run Node on `args` with `env`; its exit code and output. */
function runNode(args, env, timeoutMs = 120_000) {
  return new Promise((resolve, reject) => {
    const child = held(spawn(process.execPath, args, { env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true }));
    let out = '';
    let err = '';
    const timer = setTimeout(() => stopChild(child), timeoutMs);
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => { clearTimeout(timer); resolve({ code, out, err }); });
  });
}

const APP_PYTHON_ARGS = ['-I', '-X', 'utf8', '-m', 'quotemem'];

test('Windows allows one second between the service record and the WMI clock, then rejects a reused PID', () => {
  const since = Date.parse('2026-01-01T00:00:00.000Z');
  for (const skew of [0.5, 1000, 1001]) {
    const run = (_program, args, { env }) => {
      assert.match(args.at(-1), /CreationDate -gt \$since/);
      assert.match(args.at(-1), /CommandLine/);
      return since + skew > Date.parse(env.QUOTEMEM_STOP_SINCE) ? 'other' : 'stopped';
    };
    assert.equal(auto.stopServiceTree(250, since, { run }), skew > 1000 ? 'other' : 'stopped', `WMI ahead by ${skew} ms`);
  }
});

test('Windows only caches a departed lock owner beyond the same clock margin', async () => {
  const { windowsOwnerGone } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const since = Date.parse('2026-01-01T00:00:00.000Z');
  let calls = 0;
  const check = (skew) => windowsOwnerGone(250, since, () => {
    calls += 1;
    return { status: 0, stdout: new Date(since + skew).toISOString() };
  });
  assert.equal(check(1), false);
  assert.equal(check(1000), false);
  assert.equal(check(1001), true);
  assert.equal(check(1002), true);
  assert.equal(calls, 3, 'recheck live owners and cache only the later process');
});

test('Windows gives PowerShell time to check a PID even with a short exit wait, within the shutdown deadline', () => {
  let timeout;
  const run = (_program, _args, options) => {
    timeout = options.timeout;
    return 'other';
  };
  assert.equal(auto.stopServiceTree(250, null, { run, waitMs: 500 }), 'other');
  assert.equal(timeout, 10_000);
  assert.equal(auto.stopServiceTree(250, null, { run, waitMs: 500, timeoutMs: 1200 }), 'other');
  assert.equal(timeout, 1200);
  assert.equal(auto.stopServiceTree(250, null, { run, timeoutMs: 0 }), null, 'an expired deadline must not disable the subprocess timeout');
});

test('what runs the service: the app the package runs from, else the app runtime.json records for this release, else uvx', () => {
  const box = sandbox();
  const bundle = fakeBundle('process.exit(0);');
  const env = envOf(box, 28765);
  const uvxArgs = ['--from', `quotemem==${auto.SERVICE_RELEASE}`, 'quotemem'];
  assert.deepEqual(auto.serviceLauncher(env, { from: bundle.from }), { kind: 'bundle', command: bundle.python, args: APP_PYTHON_ARGS });
  assert.deepEqual(auto.BUNDLED_PYTHON_ARGS, APP_PYTHON_ARGS);
  // An adapter's copy of the core in the app finds it too.
  assert.equal(auto.serviceLauncher(env, { from: path.join(bundle.app, 'integrations', 'claude-code', 'core') }).kind, 'bundle');
  // A package installed elsewhere (npx): uvx until the app records its runtime.
  const elsewhere = path.join(box.home, 'npx', 'quotemem', 'integrations', 'core');
  assert.deepEqual(auto.serviceLauncher(env, { from: elsewhere }), { kind: 'uvx', command: box.uvx, args: uvxArgs });
  const runtime = auto.bundledRuntime({ from: bundle.from });
  assert.deepEqual(runtime, { root: bundle.root, python: bundle.python, node: null, cli: bundle.cli });
  const recordFile = auto.writeRuntimeRecord(runtime, env);
  assert.equal(recordFile, path.join(box.home, '.quotemem', auto.RUNTIME_FILE));
  assertMode(recordFile, 0o600, 'runtime.json is private');
  assert.deepEqual(JSON.parse(fs.readFileSync(recordFile, 'utf8')), { release: auto.SERVICE_RELEASE, python: bundle.python, node: null, cli: bundle.cli });
  assert.deepEqual(auto.serviceLauncher(env, { from: elsewhere }), { kind: 'runtime', command: bundle.python, args: APP_PYTHON_ARGS });
  // Another release, or an extra the app's Python does not have: uvx.
  assert.deepEqual(auto.serviceLauncher(env, { from: elsewhere, release: '0.0.1' }), { kind: 'uvx', command: box.uvx, args: ['--from', 'quotemem==0.0.1', 'quotemem'] });
  assert.deepEqual(auto.serviceLauncher(env, { from: bundle.from, extra: 'bench' }).args, ['--from', `quotemem[bench]==${auto.SERVICE_RELEASE}`, 'quotemem']);
  // Without uvx: the app still runs it; nothing at all: null.
  const bare = { ...env, PATH: path.join(box.home, 'empty') };
  assert.equal(auto.serviceLauncher(bare, { from: elsewhere }).kind, 'runtime');
  assert.equal(auto.serviceLauncher(bare, { from: elsewhere, release: '0.0.1' }), null);
  if (!windows) {
    fs.chmodSync(recordFile, 0o666);
    assert.equal(auto.serviceLauncher(env, { from: elsewhere }).kind, 'uvx', 'a runtime.json other users can write is not followed');
    fs.chmodSync(recordFile, 0o600);
  }
  // Not the app: no bundle.json beside app/.
  fs.renameSync(path.join(bundle.root, 'bundle.json'), path.join(bundle.root, 'bundle.off'));
  assert.equal(auto.bundledRuntime({ from: bundle.from }), null);
  fs.renameSync(path.join(bundle.root, 'bundle.off'), path.join(bundle.root, 'bundle.json'));
  // A runtime.json naming a Python that is gone, or not by its full path: uvx.
  for (const python of [path.join(box.home, 'gone', 'python3'), 'python3']) {
    fs.writeFileSync(recordFile, JSON.stringify({ release: auto.SERVICE_RELEASE, python }), { mode: 0o600 });
    assert.equal(auto.serviceLauncher(env, { from: elsewhere }).kind, 'uvx', python);
  }
});

test('with a proxy variable set, the app\'s Python gets this computer\'s addresses in NO_PROXY; uvx, or no proxy variable: the environment as it is', () => {
  const run = { NO_PROXY: 'corp.example, localhost', PATH: '/bin' };
  assert.equal(auto.launchEnvironment({ kind: 'uvx' }, run), run);
  assert.equal(auto.launchEnvironment({ kind: 'bundle' }, run).NO_PROXY, 'corp.example,localhost,127.0.0.1,::1');
  assert.equal(run.NO_PROXY, 'corp.example, localhost', 'the given environment is not changed');
  assert.equal(auto.launchEnvironment({ kind: 'runtime' }, { https_proxy: 'http://proxy.example:8080' }).NO_PROXY, '127.0.0.1,localhost,::1');
  const both = auto.launchEnvironment({ kind: 'bundle' }, { no_proxy: 'a', NO_PROXY: 'b' });
  assert.deepEqual([both.no_proxy, both.NO_PROXY], ['a,127.0.0.1,localhost,::1', 'b,127.0.0.1,localhost,::1']);
  // No proxy variable: none is added, so Python on Windows still reads the system proxy.
  const plain = { PATH: '/bin', HTTP_PROXY: ' ' };
  assert.equal(auto.launchEnvironment({ kind: 'bundle' }, plain), plain);
});

test('in the desktop app a plugin starts the service with the app\'s Python, isolated and in UTF-8 mode, even with uvx on PATH', async () => {
  const box = sandbox();
  const bundle = fakeBundle(STUB);
  const port = await freePort();
  // A proxy variable (the stub, Node, ignores it): the service's loopback calls bypass it.
  const env = envOf(box, port, { HTTPS_PROXY: 'http://127.0.0.1:9' });
  const settings = resolveSettings({}, env, {});
  auto.resetAutostartMemo();
  const result = auto.ensureService(settings, { env, bundleFrom: bundle.from });
  assert.equal(result.state, 'started');
  await waitFor(() => starts(box).length === 1, LAUNCH_MS, 'the app\'s Python to start');
  const [started] = starts(box);
  assert.deepEqual(started.args, [...APP_PYTHON_ARGS, 'serve', '--port', String(port)]);
  assert.equal(started.noProxy, '127.0.0.1,localhost,::1');
  const lockFile = path.join(box.home, '.quotemem', 'service.lock');
  await waitFor(() => { try { return JSON.parse(fs.readFileSync(lockFile, 'utf8')).runtime === 'bundle'; } catch { return false; } }, LAUNCH_MS, 'the start to be recorded');
  const log = fs.readFileSync(path.join(box.home, '.quotemem', 'service.log'), 'utf8');
  assert.ok(log.includes(`starting the memory service: "${bundle.python}" -I -X utf8 -m quotemem serve --port ${port}`), log);
  assert.doesNotMatch(log, /downloads the service/);
  let answer = null;
  await waitFor(async () => { answer = await caller(env); return answer.status === 200; }, 30_000, 'the service to answer');
  assert.equal(auto.serviceState({ HOME: box.home, USERPROFILE: box.home }).ours, true, 'its command line is the service\'s');
  const other = fakeBundle(STUB);
  const kept = await auto.stopService(env, { runtime: other.python });
  assert.equal(kept.kept, bundle.python);
  assert.equal(auto.serviceState(env).running, true);
  const wrongPort = await auto.stopService({ ...env, QUOTEMEM_URL: DOWN_URL },
    { runtime: bundle.python });
  assert.equal(wrongPort.stopped, false);
  const stop = await auto.stopService(env, { runtime: bundle.python });
  assert.equal(stop.stopped, true, stop.message);
  const gone = () => { try { process.kill(started.pid, 0); return false; } catch (error) { return error?.code === 'ESRCH'; } };
  await waitFor(gone, 10_000, 'the service the app\'s Python ran to end');
  auto.resetAutostartMemo();
});

test('quotemem start in the desktop app: not set up yet exits 3; then it records the app\'s runtime, starts the service once and waits until it serves', async () => {
  const bundle = fakeBundle(STUB, { app: true });
  const port = await freePort();
  const fresh = sandbox({ setup: false });
  const notSetUp = await runNode([bundle.cli, 'start'], envOf(fresh, port));
  assert.equal(notSetUp.code, 3, notSetUp.err);
  assert.equal(notSetUp.err, 'quotemem start: QuoteMem is not set up yet: run `quotemem setup` once\n');
  assert.equal(starts(fresh).length, 0);

  const box = sandbox();
  const env = envOf(box, port);
  const first = await runNode([bundle.cli, 'start'], env);
  assert.equal(first.code, 0, first.err);
  assert.equal(first.out, `Starting the memory service...\nThe QuoteMem memory service is running at http://127.0.0.1:${port}.\n`);
  assert.equal(starts(box).length, 1);
  assert.deepEqual(starts(box)[0].args, [...APP_PYTHON_ARGS, 'serve', '--port', String(port)]);
  const recordFile = path.join(box.home, '.quotemem', auto.RUNTIME_FILE);
  assert.deepEqual(JSON.parse(fs.readFileSync(recordFile, 'utf8')), { release: auto.SERVICE_RELEASE, python: bundle.python, node: null, cli: bundle.cli });

  const again = await runNode([bundle.cli, 'start'], env);
  assert.equal(again.code, 0, again.err);
  assert.equal(again.out, `The QuoteMem memory service is running at http://127.0.0.1:${port}.\n`);
  assert.equal(starts(box).length, 1, 'a running service is not started again');

  // A plugin installed another way (this package) now runs the service with the app's Python.
  const status = await runNode([CLI, 'status'], env);
  assert.ok(status.out.includes(`autostart: on (quotemem==${auto.SERVICE_RELEASE} through the QuoteMem app's Python, ${bundle.python})`), status.out);
  const stopped = await runNode([bundle.cli, 'stop'], env);
  assert.equal(stopped.code, 0, stopped.err);
  assert.match(stopped.out, /^stopped the memory service \(pid \d+\)/);
});

// A slow first start on Windows (Defender scans the fresh files): the port is not bound for
// seconds, then the store opens for seconds more (503 "opening"). quotemem start waits for the
// service's own ready or failed state within its wait, and says why when it gives up.
for (const [name, serviceEnv, expected] of [
  ['a slow start: nothing listens for 3 s, then it opens for 3 s', { STUB_DELAY_MS: '3000', STUB_OPENING_MS: '3000' }, 0],
  ['an open that fails: it ends after 2 s of opening', { STUB_OPENING_MS: '60000', STUB_FAIL_MS: '2000' }, 1],
]) {
  test(`quotemem start waits for the service's own state: ${name}`, async () => {
    const bundle = fakeBundle(STUB, { app: true });
    const port = await freePort();
    const box = sandbox({ serviceEnv });
    const env = envOf(box, port);
    const started = Date.now();
    const run = await runNode([bundle.cli, 'start'], env);
    assert.equal(run.code, expected, `${run.out}${run.err}`);
    assert.match(run.out, /^Starting the memory service\.\.\.\n/);
    if (expected === 0) {
      assert.ok(Date.now() - started >= 6000, 'it waited for the store to open');
      assert.match(run.out, /The QuoteMem memory service is running at /);
    } else {
      assert.match(run.err, /^quotemem start: the memory service stopped while it was starting; see .*service\.log\. `quotemem doctor` looks for the reason\n$/);
    }
    assert.equal(starts(box).length, 1, 'started once');
    if (expected === 0) await runNode([bundle.cli, 'stop'], env);
  });
}

test('a console event during quotemem start ends only the wait, with its reason; the service keeps starting', { skip: windows }, async () => {
  const bundle = fakeBundle(STUB, { app: true });
  const port = await freePort();
  const box = sandbox({ serviceEnv: { STUB_OPENING_MS: '600000' } });
  const env = envOf(box, port);
  const child = held(spawn(process.execPath, [bundle.cli, 'start'], { env, stdio: ['ignore', 'pipe', 'pipe'] }));
  let out = '';
  let err = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { err += d; });
  const closed = new Promise((resolve) => child.on('close', (code, signal) => resolve({ code, signal })));
  await waitFor(() => out.includes('Starting the memory service...') && starts(box).length === 1, 30_000, 'the start began');
  child.kill('SIGINT');
  const result = await closed;
  assert.deepEqual(result, { code: 130, signal: null }, err);
  assert.match(err, /^quotemem start: stopped waiting \(SIGINT\); the memory service keeps starting in the background; `quotemem status` shows whether it serves \(see .*service\.log\)\n$/);
  const [{ pid }] = starts(box);
  assert.doesNotThrow(() => process.kill(pid, 0), 'the service still runs');
  const stopped = await runNode([bundle.cli, 'stop'], env);
  assert.equal(stopped.code, 0, stopped.err);
});
