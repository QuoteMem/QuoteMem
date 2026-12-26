#!/usr/bin/env node
// Detached processes hold none of the hook's handles. On Windows a process
// inherits every inheritable handle of its parent, whatever its stdio: a
// caller that reads an agent tool's output through a pipe hands that pipe
// down, through cmd and PowerShell, to the hook. A flusher started by plain
// spawn kept it open until it exited, and the caller waited that long.
//
//   node --test integrations/core/test/detach.test.mjs   (Linux, macOS, Windows)
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import {
  CORE, DOWN_URL, HANG_MS, TOKEN, ended, freePort, heldStarts, ownProcesses, sleep, stopChild,
  stopOwn, stubServer, tempDir, waitFor,
} from './helpers.mjs';

const CORE_URL = pathToFileURL(path.join(CORE, 'index.mjs')).href;
const core = await import(CORE_URL);
const windows = process.platform === 'win32';
const quiet = { warn() {}, warnOnce() {}, debug() {} };
const root = tempDir('qm-core-detach-');
// Every program the tests start carries this file's temp folder name in its
// command line (MARK), and is stopped by it: what a test is done with, and
// at the end what a failed test left running. Never by a pid kept from
// earlier: the pid of a cmd.exe that exited goes to the next process Windows
// starts (another test file's hook or flusher), and taskkill /T would stop
// that one's tree. A program's cmd.exe ends with it.
const MARK = path.basename(root);
const servers = new Set();
after(async () => {
  stop();
  await Promise.all([...servers].map((s) => s.close()));
});

function stop(marker = MARK) {
  stopOwn(marker);
}

// The hook: queue a batch and start the flusher, wait until it runs, then
// start a program with a log file and a known pid, as the service's start
// does (its words hold "%" and "&", which must reach it as they are), print
// what it started and exit.
const HOOK = path.join(root, 'hook.mjs');
fs.writeFileSync(HOOK, `
import { DiskQueue, buildJobs, resolveSettings, spawnDetached } from ${JSON.stringify(CORE_URL)};
const settings = resolveSettings({}, process.env);
const queue = new DiskQueue(settings, { warn() {}, warnOnce() {}, debug() {} });
queue.enqueue(buildJobs(settings, 'test:D', 1, 1, [{ role: 'user', content: 'My kite is orange.', timestamp: 1763500000000 }]));
const flusher = queue.startFlusher();
const end = Date.now() + 15000;
while (!queue.flusherRunning() && Date.now() < end) await new Promise((resolve) => setTimeout(resolve, 20));
const program = "console.log('detached ' + process.argv.slice(1).join(' ')); setTimeout(() => {}, 30000) // " + process.env.DETACH_MARK;
const other = spawnDetached(process.execPath, ['-e', program, 'a%PATH%&b'], { logFile: process.env.DETACH_LOG });
process.stdout.write(JSON.stringify({ flusher, running: queue.flusherRunning(), pid: other.pid }) + '\\n');
`);

test('a caller reading a hook\'s output through a pipe sees it end while the flusher and a started service still run', async (t) => {
  // A slow service: the flusher waits about 6 s for its answer.
  const server = await stubServer({ '/memory/add': () => ({ delay: 6000, body: { success: true, outcome: { added: 1 } } }) });
  servers.add(server);
  const stateDir = path.join(root, 'state');
  const log = path.join(root, 'detached.log');
  const home = path.join(root, 'pipe-home');
  fs.mkdirSync(home, { recursive: true });
  const env = { ...process.env, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_AUTOSTART: '0', DETACH_LOG: log, DETACH_MARK: MARK };
  // On Windows the caller's pipe reaches the hook through cmd and
  // PowerShell, as when a terminal pipes an agent tool's output.
  const powershell = path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const [command, args] = windows
    ? [process.env.ComSpec ?? 'cmd.exe', ['/d', '/c', powershell, '-NoProfile', '-NonInteractive', '-Command', `& '${process.execPath}' '${HOOK}'`]]
    : [process.execPath, [HOOK]];
  const begun = Date.now();
  const caller = spawn(command, args, { env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
  let out = '';
  let err = '';
  caller.stdout.on('data', (c) => { out += c; });
  caller.stderr.on('data', (c) => { err += c; });
  await new Promise((resolve) => caller.stdout.on('end', resolve));
  const endedMs = Date.now() - begun;
  t.diagnostic(`the caller's pipe ended after ${endedMs} ms`);
  const queue = new core.DiskQueue({ stateDir, url: server.url, userId: 'quei' }, quiet);
  const flusherAtEnd = queue.flusherRunning();
  const line = out.trim().split('\n').pop();
  assert.ok(line, `the hook printed nothing (${err.trim()})`);
  const result = JSON.parse(line);
  assert.equal(result.flusher, true, 'the hook started a flusher');
  assert.equal(result.running, true, 'the flusher ran before the hook ended');
  assert.equal(flusherAtEnd, true, `the pipe ended after ${endedMs} ms, while the flusher still runs`);
  assert.ok(Number.isInteger(result.pid), 'the start gave a pid');
  await waitFor(() => running('detached'), 10_000, 'the started program to run');
  assert.equal(server.of('/memory/add').length <= 1, true);
  // The flusher then stores the batch, with the token, and exits; the
  // program's output went to the log file, its words unchanged.
  await waitFor(() => server.of('/memory/add').length === 1, 15_000, 'the batch to be sent');
  assert.match(server.of('/memory/add')[0].headers.authorization, new RegExp(`${TOKEN}$`));
  await waitFor(() => !queue.flusherRunning(), 30_000, 'the flusher to exit');
  assert.ok(running('detached'), 'the program runs on after the flusher');
  await waitFor(() => fs.existsSync(log) && /detached /.test(fs.readFileSync(log, 'utf8')), 10_000, 'the program\'s log line');
  assert.match(fs.readFileSync(log, 'utf8'), /detached a%PATH%&b/);
  stop();
});

test('a launch file Windows refuses to remove for a moment is tried again; the start never fails on it', async () => {
  const { removeLaunchFile } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const rmWith = (codes) => {
    const calls = [];
    const rm = () => {
      calls.push(1);
      const code = codes[calls.length - 1];
      if (code) throw Object.assign(new Error(code), { code });
    };
    return { calls, rm };
  };
  const wait = () => {};
  const busy = rmWith(['EPERM', 'EBUSY', 'EACCES']);
  assert.equal(removeLaunchFile('x.started', { rm: busy.rm, wait }), true);
  assert.equal(busy.calls.length, 4, 'three refusals, then removed');
  const held = rmWith(Array(100).fill('EPERM'));
  assert.equal(removeLaunchFile('x.started', { rm: held.rm, wait }), false, 'never throws');
  assert.ok(held.calls.length > 1 && held.calls.length < 100, `bounded (${held.calls.length} tries)`);
  const other = rmWith(['EIO']);
  assert.equal(removeLaunchFile('x.started', { rm: other.rm, wait }), false);
  assert.equal(other.calls.length, 1);
  const dir = tempDir();
  const real = path.join(dir, 'x.started');
  fs.writeFileSync(real, '');
  assert.equal(removeLaunchFile(real), true);
  assert.ok(!fs.existsSync(real));
  assert.equal(removeLaunchFile(real), true, 'a file already gone');
});

test('settleLaunches waits, within its time, for a start asked for once another start is done', async (t) => {
  // DiskQueue.startFlusher asks for a flusher start again once the start on
  // its way is done: a hook about to exit waits for that one too.
  const first = heldStarts(t, root);
  const second = heldStarts(t, root);
  const start = (starts) => core.spawnDetachedAsync(process.execPath, ['-e', '0'], { env: { ...process.env, ...starts.env } });
  const seen = [];
  const next = () => {
    seen.push('the first start is done');
    const done = () => seen.push('the second start is done');
    start(second).then(done, done);
  };
  first.hold();
  second.hold();
  start(first).then(next, next);
  const settled = core.settleLaunches(HANG_MS).then(() => seen.push('settled'));
  first.release();
  await waitFor(() => seen.length > 0, HANG_MS, 'the first start');
  await sleep(50);
  assert.deepEqual(seen, ['the first start is done'], 'the start asked for then is waited for');
  second.release();
  await settled;
  assert.deepEqual(seen, ['the first start is done', 'the second start is done', 'settled']);
  // Never longer than its time: it returns while a start is still held.
  first.hold();
  let started = false;
  const slow = start(first).catch(() => null).then(() => { started = true; });
  await core.settleLaunches(200);
  assert.equal(started, false, 'the start is still held');
  first.release();
  await slow;
});

test('on Windows, a word with a quote is refused before anything starts', () => {
  assert.throws(() => core.spawnDetached(process.execPath, ['a"b'], { platform: 'win32' }), { code: 'EINVAL' });
  assert.throws(() => core.spawnDetached(process.execPath, [''], { platform: 'win32' }), { code: 'EINVAL' });
});

// ---------------------------------------------- the Windows launch, and the service's start

const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const { resolveSettings } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const { doctorLines } = await import(pathToFileURL(path.resolve(CORE, '..', 'cli', 'service.mjs')).href);
const lines = [];
const log = { warn(m) { lines.push(m); }, warnOnce(event, fields) { lines.push({ event, ...fields }); }, debug() {} };
// No double quote in the words: a Windows command line could not pass it (EINVAL).
const program = (text) => ['-e', `console.log('${text} ' + process.cwd()); setTimeout(() => {}, 30000) // ${MARK}`];
// Whether the program a test started (its first word) runs: found by its
// command line, never by a pid (Windows soon gives a pid to another
// process). The programs below also show they started by their log line.
function running(text) {
  return ownProcesses(`console.log('${text} `).length > 0;
}
const readSoon = (file, pattern) => waitFor(() => fs.existsSync(file) && pattern.test(fs.readFileSync(file, 'utf8')), 10_000, `${path.basename(file)} to match ${pattern}`);

test('a detached start goes to its folder, even one named with "[", "]", "%" and "&"', async () => {
  const dir = path.join(root, 'odd [1] 100% & co');
  fs.mkdirSync(dir, { recursive: true });
  const logFile = path.join(root, 'cwd.log');
  const child = core.spawnDetached(process.execPath, program('cwd'), { cwd: dir, logFile });
  await readSoon(logFile, /cwd /);
  assert.equal(fs.readFileSync(logFile, 'utf8').trim(), `cwd ${fs.realpathSync(dir)}`);
  stop();
});

test('Windows: the launcher runs in ConstrainedLanguage mode; without PowerShell the program is started directly, said once and recorded', { skip: !windows && 'Windows only' }, async () => {
  // ConstrainedLanguage, as AppLocker or WDAC would set it: still started,
  // its pid known, through WMI and through the shell.
  for (const wmi of [true, false]) {
    const constrainedLog = path.join(root, `constrained-${wmi}.log`);
    const child = core.spawnDetached(process.execPath, program('constrained'), { logFile: constrainedLog, constrained: true, wmi, label: 'quotemem test' });
    assert.ok(Number.isInteger(child.pid), `the pid of what started (wmi ${wmi})`);
    assert.equal(child.via, wmi ? 'wmi' : 'shell');
    await readSoon(constrainedLog, /constrained /);
    stop();
  }
  // WMI gave a pid, but its process never started (an endpoint rule stopped
  // it): the shell starts the program, once, and says so. PowerShell stops
  // waiting for that process's `started` file once it is gone, not after
  // its whole 3 s (timed against a start through the shell alone).
  const shellLog = path.join(root, 'shell-only.log');
  const shellAt = Date.now();
  assert.equal(core.spawnDetached(process.execPath, program('shell-only'), { logFile: shellLog, wmi: false }).via, 'shell');
  const shellMs = Date.now() - shellAt;
  await readSoon(shellLog, /shell-only /);
  stop();
  const decoyLog = path.join(root, 'decoy.log');
  const decoyAt = Date.now();
  const decoy = core.spawnDetached(process.execPath, program('decoy'), { logFile: decoyLog, wmiDecoy: true });
  const decoyMs = Date.now() - decoyAt;
  assert.equal(decoy.via, 'shell');
  assert.ok(decoyMs - shellMs < 2500, `the start took ${decoyMs} ms, a start through the shell ${shellMs} ms`);
  await readSoon(decoyLog, /decoy /);
  await sleep(500);
  assert.equal(fs.readFileSync(decoyLog, 'utf8').trim().split('\n').length, 1, 'started once');
  stop();
  // The cmd WMI started is slower than PowerShell's 3 s wait (a loaded
  // machine): the shell starts the program, and that cmd starts nothing,
  // even once it runs.
  const slowLog = path.join(root, 'slow.log');
  const slow = core.spawnDetached(process.execPath, program('slow'), { logFile: slowLog, wmiSlow: true });
  assert.equal(slow.via, 'shell');
  await readSoon(slowLog, /slow /);
  await sleep(3000);
  assert.equal(fs.readFileSync(slowLog, 'utf8').trim().split('\n').length, 1, 'started once');
  stop();
  // WMI's cmd exited without starting anything (as above), and Windows gave
  // its pid to another program before PowerShell stopped waiting: that
  // program is not stopped (its command line is not that cmd's), and the
  // shell starts the program once. In ConstrainedLanguage mode too.
  for (const constrained of [false, true]) {
    const bystander = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', windowsHide: true });
    try {
      const reusedLog = path.join(root, `reused-${constrained}.log`);
      const reused = core.spawnDetached(process.execPath, program('reused'), { logFile: reusedLog, wmiDecoy: true, wmiReusedPid: bystander.pid, constrained });
      assert.equal(reused.via, 'shell', `constrained ${constrained}`);
      await readSoon(reusedLog, /reused /);
      await sleep(500);
      assert.equal(ended(bystander), false, `the program that took the pid runs on (constrained ${constrained})`);
      assert.equal(fs.readFileSync(reusedLog, 'utf8').trim().split('\n').length, 1, 'started once');
      stop();
    } finally {
      stopChild(bystander);
    }
  }
  // The start that does not hold the caller up: the same result, later.
  const asyncLog = path.join(root, 'async.log');
  const later = core.spawnDetachedAsync(process.execPath, program('async'), { logFile: asyncLog });
  assert.ok(later instanceof Promise);
  const done = await later;
  assert.ok(Number.isInteger(done.pid));
  await readSoon(asyncLog, /async /);
  stop();
  // No PowerShell: started directly (it holds this process's handles), with one warning and a record.
  const mark = path.join(root, 'state', core.DIRECT_START_FILE);
  const directLog = path.join(root, 'direct.log');
  lines.length = 0;
  const direct = core.spawnDetached(process.execPath, program('direct'), { logFile: directLog, log, mark, powershell: 'C:\\no\\such\\powershell.exe' });
  assert.equal(direct.direct, true);
  assert.ok(Number.isInteger(direct.pid));
  await readSoon(directLog, /direct /);
  assert.equal(lines.length, 1);
  assert.equal(lines[0].event, 'detached-direct');
  assert.equal(JSON.parse(fs.readFileSync(mark, 'utf8')).reason, 'ENOENT');
  stop();
  // The check doctor runs.
  assert.deepEqual(core.launcherCheck(), { ok: true, detail: 'FullLanguage' });
  assert.equal(core.launcherCheck({ powershell: 'C:\\no\\such\\powershell.exe' }).ok, false);
});

test('Windows: a start still under way when its hook\'s time ends finishes on its own, once', { skip: !windows && 'Windows only' }, async (t) => {
  // A hook that starts a program as it starts the flusher, waits 300 ms for
  // the start (its time is up) and exits. Its PowerShell is slow (a cold or
  // busy machine: 2.5 s before it asks WMI; through the shell, in
  // ConstrainedLanguage mode), or WMI's cmd never runs and
  // PowerShell waits 3 s for it (an endpoint rule), or that cmd is later than that wait.
  const hook = path.join(root, 'hook-cut.mjs');
  fs.writeFileSync(hook, `
import { settleLaunches, spawnDetachedAsync } from ${JSON.stringify(CORE_URL)};
const [logFile, mode] = process.argv.slice(2);
const options = { logFile, ...{ wmi: { psSlowMs: 2500 }, shell: { psSlowMs: 2500, wmi: false, constrained: true }, decoy: { wmiDecoy: true }, late: { wmiSlow: true } }[mode] };
spawnDetachedAsync(process.execPath, ['-e', "console.log('cut ' + process.pid); setTimeout(() => {}, 30000) // ${MARK}"], options);
await settleLaunches(300);
process.exit(0);
`);
  for (const mode of ['wmi', 'shell', 'decoy', 'late']) {
    const logFile = path.join(root, `cut-${mode}.log`);
    const begun = Date.now();
    const code = await new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [hook, logFile, mode], { stdio: 'ignore', windowsHide: true });
      child.on('error', reject);
      child.on('exit', resolve);
    });
    const ms = Date.now() - begun;
    t.diagnostic(`${mode}: the hook exited after ${ms} ms`);
    assert.equal(code, 0, mode);
    assert.ok(ms < 2000, `${mode}: the hook ended before its start did (${ms} ms)`);
    await waitFor(() => fs.existsSync(logFile) && /cut \d+/.test(fs.readFileSync(logFile, 'utf8')), 12_000, `${mode}: the program, started after its hook ended`);
    const pid = Number(/cut (\d+)/.exec(fs.readFileSync(logFile, 'utf8'))[1]);
    // Until a late cmd of WMI would have run it a second time.
    await sleep(mode === 'late' ? 3000 : 1000);
    assert.equal(fs.readFileSync(logFile, 'utf8').trim().split('\n').length, 1, `${mode}: started once`);
    stop();
  }
});

test('Windows: a hook\'s PowerShell that is slow but within its own limits is not stopped; its start goes through WMI', { skip: !windows && 'Windows only' }, async () => {
  // PowerShell waits 11 s before it asks WMI (a very busy machine); the hook
  // has the time to wait for it.
  const hook = path.join(root, 'hook-slow.mjs');
  fs.writeFileSync(hook, `
import { settleLaunches, spawnDetachedAsync } from ${JSON.stringify(CORE_URL)};
const started = spawnDetachedAsync(process.execPath, ['-e', "console.log('slowps ' + process.pid); setTimeout(() => {}, 30000) // ${MARK}"], { logFile: process.argv[2], psSlowMs: 11000 });
await settleLaunches(20000);
const result = await started;
process.stdout.write(JSON.stringify({ pid: result.pid, via: result.via ?? null, direct: Boolean(result.direct) }));
process.exit(0);
`);
  const logFile = path.join(root, 'slow-ps.log');
  const out = execFileSync(process.execPath, [hook, logFile], { encoding: 'utf8', windowsHide: true, timeout: 40_000 });
  const result = JSON.parse(out);
  assert.equal(result.direct, false, `not started directly: ${out}`);
  assert.equal(result.via, 'wmi', out);
  await readSoon(logFile, /slowps \d+/);
  await sleep(1000);
  assert.equal(fs.readFileSync(logFile, 'utf8').trim().split('\n').length, 1, 'started once');
  stop();
});

test('Windows: a start that must finish before its caller goes on (an exit handler, the service start) finishes when the caller is stopped meanwhile', { skip: !windows && 'Windows only' }, async () => {
  // The caller waits for spawnDetached; its PowerShell is slow (2.5 s before
  // it asks WMI). The caller is stopped 1 s in, as a host stops a hook that
  // ran out of time: Node's job ends what the caller started itself.
  const starter = path.join(root, 'sync-cut.mjs');
  fs.writeFileSync(starter, `
import { spawnDetached } from ${JSON.stringify(CORE_URL)};
spawnDetached(process.execPath, ['-e', "console.log('outlives ' + process.pid); setTimeout(() => {}, 30000) // ${MARK}"], { logFile: process.argv[2], psSlowMs: 2500 });
`);
  const logFile = path.join(root, 'sync-cut.log');
  const caller = spawn(process.execPath, [starter, logFile], { stdio: 'ignore', windowsHide: true });
  await sleep(1000);
  stopChild(caller);
  await waitFor(() => ended(caller), 5000, 'the caller to stop');
  await waitFor(() => fs.existsSync(logFile) && /outlives \d+/.test(fs.readFileSync(logFile, 'utf8')), 12_000, 'the program, started after its caller was stopped');
  await sleep(1000);
  assert.equal(fs.readFileSync(logFile, 'utf8').trim().split('\n').length, 1, 'started once');
  stop();
});

// A stub of the service, started for uvx: prints a line, then answers /health.
const STUB = path.join(root, 'stub-service.mjs');
const STUB_MARK = path.join(MARK, 'stub-service.mjs');
fs.writeFileSync(STUB, `
import http from 'node:http';
const args = process.argv.slice(2);
const port = Number(args[args.indexOf('--port') + 1]);
console.log('stub service ' + args.join(' '));
http.createServer((req, res) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end('{"status":"ok"}'); }).listen(port, '127.0.0.1');
`);

function serviceBox(name) {
  const home = path.join(root, name);
  const bin = path.join(home, 'bin');
  fs.mkdirSync(bin, { recursive: true });
  // findUvx only needs a file of that name: the stub runs instead (spawnFn).
  fs.writeFileSync(path.join(bin, windows ? 'uvx.exe' : 'uvx'), '#!/bin/sh\nexit 1\n', { mode: 0o755 });
  fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), `QUOTEMEM_DATA_DIR=${path.join(home, 'data')}\nQUOTEMEM_CHAT_API_KEY=sk-never-printed-2\n`, { mode: 0o600 });
  return home;
}

test('the service starts through spawnDetached: its log, its lock with the pid, stop, and the stop of a start that lost its lock', async () => {
  const modes = windows ? ['shell', 'constrained', 'direct'] : ['shell'];
  for (const mode of modes) {
    const home = serviceBox(`service-${mode}`);
    const port = await freePort();
    const env = { ...process.env, HOME: home, USERPROFILE: home, PATH: `${path.join(home, 'bin')}${path.delimiter}${process.env.PATH}`, QUOTEMEM_URL: `http://127.0.0.1:${port}`, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: path.join(home, 'state') };
    delete env.QUOTEMEM_AUTOSTART;
    const settings = resolveSettings({}, env, {});
    const extra = mode === 'constrained' ? { constrained: true } : mode === 'direct' ? { powershell: 'C:\\no\\such\\powershell.exe' } : {};
    const spawnFn = (_uvx, args, options) => core.spawnDetached(process.execPath, [STUB, ...args], { ...options, ...extra });
    auto.resetAutostartMemo();
    const result = auto.ensureService(settings, { env, spawnFn, log });
    assert.equal(result.state, 'started', mode);
    const paths = auto.servicePaths(env);
    assert.equal(JSON.parse(fs.readFileSync(paths.lock, 'utf8')).pid, result.pid, `${mode}: the lock records the pid`);
    await readSoon(paths.log, /stub service --from quotemem(?:\[tray\])?==\S+ quotemem serve --port \d+/);
    await waitFor(async () => (await fetch(`${settings.url}/health`).catch(() => null))?.ok, 10_000, `${mode}: the stub to answer`);
    const state = auto.serviceState(env);
    assert.equal(state.running, true, `${mode}: the recorded pid is the service's (its command line says so)`);
    const stopped = await auto.stopService(env);
    assert.equal(stopped.stopped, true, `${mode}: ${stopped.message}`);
    await waitFor(async () => !(await fetch(`${settings.url}/health`).catch(() => null)), 10_000, `${mode}: the stub to stop`);
    if (mode === 'direct') assert.ok(fs.existsSync(path.join(paths.dir, core.DIRECT_START_FILE)), 'the direct start is recorded');
    // Another starter took the lock while this one started: what it started is stopped.
    auto.resetAutostartMemo();
    let extraPid = null;
    const lost = auto.ensureService(settings, {
      env, log,
      spawnFn: (uvx, args, options) => {
        const child = spawnFn(uvx, args, options);
        extraPid = child.pid;
        fs.writeFileSync(paths.lock, JSON.stringify({ pid: process.pid, nonce: 'theirs', at: Date.now() }));
        return child;
      },
    });
    assert.equal(lost.state, 'starting', mode);
    // Its stub (this file's STUB, by its command line; the pid it had may be another process's by now).
    await waitFor(() => extraPid !== null && ownProcesses(STUB_MARK).length === 0, 10_000, `${mode}: the extra start to be stopped`);
    await sleep(300);
    assert.equal(await fetch(`${settings.url}/health`).then(() => true, () => false), false, `${mode}: nothing answers`);
    fs.rmSync(paths.lock, { force: true });
  }
});

test('doctor reports how background processes start, and a direct start', async () => {
  const home = serviceBox('doctor');
  const env = {
    ...process.env, HOME: home, USERPROFILE: home, QUOTEMEM_URL: DOWN_URL,
    QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: path.join(home, 'state'),
  };
  const settings = resolveSettings({}, env, {});
  fs.mkdirSync(path.join(home, '.quotemem', 'cursor'), { recursive: true });
  fs.writeFileSync(path.join(home, '.quotemem', 'cursor', core.DIRECT_START_FILE), JSON.stringify({ at: Date.UTC(2026, 10, 21), reason: 'ENOENT' }));
  const out = await doctorLines(env, settings);
  const texts = out.map(([, text]) => text);
  if (windows) assert.ok(texts.some((t) => /background processes start through PowerShell \(FullLanguage\)/.test(t)), texts.join('\n'));
  assert.ok(texts.some((t) => /a background process was last started directly at 2026-11-21T00:00:00.000Z \(PowerShell: ENOENT\)/.test(t)), texts.join('\n'));
});

test('two people signed in at once: a local service that refuses this user\'s token is named as maybe another user\'s, with a port of this user\'s own', async () => {
  const server = await stubServer({
    '/health': () => ({ body: { status: 'ok' } }),
    '/memory/search': () => ({ status: 401, body: { code: 'authentication_failed' } }),
  });
  servers.add(server);
  const home = path.join(root, 'second-user');
  fs.mkdirSync(home, { recursive: true });
  const settings = resolveSettings({}, { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: path.join(home, 'state'), HOME: home, USERPROFILE: home, QUOTEMEM_AUTOSTART: '0' }, {});
  assert.ok(settings.localService, 'a service on this computer');
  lines.length = 0;
  const block = await core.searchRecall(settings, core.recallQuery(settings, 'What do I like to drink?'), { breaker: new core.RecallBreaker(), log, report: {} });
  assert.equal(block, null);
  const port = core.userPort();
  assert.ok(port >= 20000 && port < 26000 && port === core.userPort(), 'the same port every time, below 27000');
  assert.equal(lines.at(-1).event, 'recall-auth');
  assert.equal(lines.at(-1).status, 401);
  // The port's listener is this user's own here.
  if (process.platform === 'linux' || process.platform === 'darwin') assert.equal(core.portOwner(server.port)?.mine, true);
});

test('Windows: a host that stops its hooks\' job when it exits (Cursor\'s CLI on Ctrl+C) does not stop a detached process started through WMI', { skip: !windows && 'Windows only' }, async () => {
  // A job that kills its processes when its last handle closes, as a host's.
  const JOB = [
    'Add-Type -TypeDefinition @\'',
    'using System; using System.Runtime.InteropServices;',
    'public static class QmJob {',
    '  [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr a, string name);',
    '  [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);',
    '  [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);',
    '  [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();',
    '  [StructLayout(LayoutKind.Sequential)] struct Basic { public long A; public long B; public uint LimitFlags; public UIntPtr C; public UIntPtr D; public uint E; public UIntPtr F; public uint G; public uint H; }',
    '  [StructLayout(LayoutKind.Sequential)] struct Io { public ulong A, B, C, D, E, F; }',
    '  [StructLayout(LayoutKind.Sequential)] struct Ext { public Basic Basic; public Io Io; public UIntPtr P1, P2, P3, P4; }',
    '  public static bool KillOnClose() {',
    '    IntPtr job = CreateJobObject(IntPtr.Zero, null);',
    '    Ext info = new Ext(); info.Basic.LimitFlags = 0x2000;',
    '    int size = Marshal.SizeOf(typeof(Ext)); IntPtr p = Marshal.AllocHGlobal(size); Marshal.StructureToPtr(info, p, false);',
    '    return SetInformationJobObject(job, 9, p, (uint)size) && AssignProcessToJobObject(job, GetCurrentProcess());',
    '  }',
    '}',
    '\'@',
    'if (-not [QmJob]::KillOnClose()) { exit 3 }',
  ].join('\n');
  const hook = path.join(root, 'hook-job.mjs');
  fs.writeFileSync(hook, `
import fs from 'node:fs';
import { spawnDetached } from ${JSON.stringify(CORE_URL)};
const [mode, pidFile] = process.argv.slice(2);
const child = spawnDetached(process.execPath, ['-e', 'setTimeout(() => {}, 30000) // ${MARK} job-' + mode], { wmi: mode === 'wmi' });
fs.writeFileSync(pidFile, String(child.pid));
`);
  const powershell = path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const survives = {};
  for (const mode of ['wmi', 'shell']) {
    const pidFile = path.join(root, `job-${mode}.pid`);
    const script = path.join(root, `job-${mode}.ps1`);
    fs.writeFileSync(script, `${JOB}\n& '${process.execPath}' '${hook}' ${mode} '${pidFile}'\nexit $LASTEXITCODE\n`);
    const run = execFileSync(powershell, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    assert.equal(run.trim(), '');
    // PowerShell has exited: its job, and every process in it, is gone.
    assert.ok(Number.isInteger(Number(fs.readFileSync(pidFile, 'utf8'))), `${mode}: a pid`);
    await sleep(1500);
    // Whether the program runs: by its command line, not by the pid of its cmd.exe (gone when it did not survive).
    survives[mode] = ownProcesses(`${MARK} job-${mode}`).length > 0;
    stop();
  }
  assert.deepEqual(survives, { wmi: true, shell: false }, 'started through WMI it outlives the job; through the shell it does not');
});

// ---------------------------------------------- Windows PowerShell's module path

test('every PowerShell the plugins start looks in Windows PowerShell\'s own module folders first', async () => {
  const { powershellEnv } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  const env = { SYSTEMROOT: 'C:\\Win', ProgramFiles: 'D:\\Programs', psmodulepath: 'C:\\Big\\Modules', PATH: 'C:\\bin' };
  const out = powershellEnv(env);
  assert.deepEqual(Object.keys(out).filter((name) => name.toUpperCase() === 'PSMODULEPATH'), ['PSModulePath'], 'one module path');
  assert.equal(out.PSModulePath, 'C:\\Win\\System32\\WindowsPowerShell\\v1.0\\Modules;D:\\Programs\\WindowsPowerShell\\Modules');
  assert.equal(out.PATH, 'C:\\bin');
  assert.equal(env.psmodulepath, 'C:\\Big\\Modules', 'the caller\'s environment is not changed');
  const bare = powershellEnv({ SystemRoot: 'C:\\Win', SystemDrive: 'E:' });
  if (!process.env.ProgramFiles) assert.equal(bare.PSModulePath, 'C:\\Win\\System32\\WindowsPowerShell\\v1.0\\Modules;E:\\Program Files\\WindowsPowerShell\\Modules');
});

// A module ahead of Windows PowerShell's own folders on the caller's module
// path that is slow to load, as a large module installed for all users is
// (AWSPowerShell costs each PowerShell about 18 s), and that names the
// cmdlets the plugins' scripts use: loading it writes `mark` and waits 12 s.
function slowModuleFolder(dir) {
  const module = path.join(dir, 'QmSlowFirst');
  fs.mkdirSync(module, { recursive: true });
  const mark = path.join(dir, 'loaded.txt');
  const cmdlets = ['Remove-Item', 'Get-ChildItem', 'New-CimInstance', 'Invoke-CimMethod', 'Get-CimInstance', 'Test-Path',
    'Start-Sleep', 'New-Item', 'Stop-Process', 'Wait-Process', 'Get-Process', 'Join-Path', 'Start-Process', 'Set-Content',
    'Get-NetTCPConnection', 'Select-Object', 'Get-Date'];
  const body = [`[IO.File]::AppendAllText('${mark.replace(/'/g, "''")}', 'loaded ')`, '[Threading.Thread]::Sleep(12000)',
    ...cmdlets.map((name) => `function ${name} { }`)];
  fs.writeFileSync(path.join(module, 'QmSlowFirst.psm1'), body.join('\r\n'));
  fs.writeFileSync(path.join(module, 'QmSlowFirst.psd1'), "@{ RootModule = 'QmSlowFirst.psm1'; ModuleVersion = '1.0'; GUID = '8d2f3c55-2a7e-4b8e-9a43-1d2f6f0e7a13'; FunctionsToExport = '*' }");
  return { folder: dir, mark };
}

function withModulePath(env, value) {
  const out = Object.fromEntries(Object.entries(env).filter(([name]) => name.toUpperCase() !== 'PSMODULEPATH'));
  if (value !== null) out.PSModulePath = value;
  return out;
}

test('Windows: a slow module ahead of Windows PowerShell\'s own does not slow a start, doctor or stop; the program gets the caller\'s module path', { skip: !windows && 'Windows only' }, async (t) => {
  const { folder, mark } = slowModuleFolder(path.join(root, 'slow-modules'));
  const own = path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'Modules');
  const callerPath = `${folder};${own}`;
  // The program says its module path and the names of its QUOTEMEM_ variables.
  const say = ['-e', `console.log('modpath ' + (process.env.PSModulePath || '(none)') + ' vars ' + Object.keys(process.env).filter((k) => k.toUpperCase().startsWith('QUOTEMEM_')).sort().join(',')); setTimeout(() => {}, 30000) // ${MARK}`];
  const vars = Object.keys(process.env).filter((k) => k.toUpperCase().startsWith('QUOTEMEM_')).sort().join(',');
  const cases = [
    { name: 'wmi', options: {}, path: callerPath, via: 'wmi' },
    { name: 'constrained', options: { constrained: true }, path: callerPath, via: 'wmi' },
    { name: 'shell', options: { wmi: false }, path: callerPath, via: 'shell' },
    { name: 'none', options: {}, path: null, via: 'wmi' },
    { name: 'shell-none', options: { wmi: false }, path: null, via: 'shell' },
  ];
  for (const one of cases) {
    const logFile = path.join(root, `modpath-${one.name}.log`);
    const begun = Date.now();
    const child = core.spawnDetached(process.execPath, say, { env: withModulePath(process.env, one.path), logFile, ...one.options });
    const ms = Date.now() - begun;
    t.diagnostic(`${one.name}: started through ${child.via ?? 'nothing'} in ${ms} ms`);
    assert.notEqual(child.direct, true, `${one.name}: PowerShell started it (${ms} ms)`);
    assert.equal(child.via, one.via, one.name);
    assert.ok(ms < 6000, `${one.name}: the start took ${ms} ms`);
    await readSoon(logFile, /modpath /);
    assert.equal(fs.readFileSync(logFile, 'utf8').trim(), `modpath ${one.path ?? '(none)'} vars ${vars}`, `${one.name}: the program's module path, and none of the launcher's variables`);
    stop();
  }
  // As a hook starts the flusher: within the time a hook waits.
  const asyncLog = path.join(root, 'modpath-async.log');
  const begun = Date.now();
  const later = await core.spawnDetachedAsync(process.execPath, say, { env: withModulePath(process.env, callerPath), logFile: asyncLog });
  const asyncMs = Date.now() - begun;
  assert.equal(later.via, 'wmi', `the hook's start (${asyncMs} ms)`);
  assert.ok(asyncMs < 6000, `the hook's start took ${asyncMs} ms`);
  await readSoon(asyncLog, /modpath /);
  assert.equal(fs.readFileSync(asyncLog, 'utf8').trim(), `modpath ${callerPath} vars ${vars}`, 'the hook\'s start: the same');
  stop();
  // doctor's check, a pid's command line (`quotemem stop`) and a port's owner
  // (doctor) read this process's environment.
  const saved = process.env.PSModulePath;
  process.env.PSModulePath = callerPath;
  try {
    assert.deepEqual(core.launcherCheck(), { ok: true, detail: 'FullLanguage' });
    let at = Date.now();
    const line = auto.commandLineOf(process.pid);
    const lineMs = Date.now() - at;
    assert.match(String(line), /node/i, `the command line of this process (${lineMs} ms)`);
    assert.ok(lineMs < 6000, `reading a command line took ${lineMs} ms`);
    const server = await stubServer({ '/health': () => ({ body: { status: 'ok' } }) });
    at = Date.now();
    // A busy machine can take seconds to list its connections; whether the
    // slow module was loaded is told by its mark below, not by this time.
    const owner = await core.portOwnerAsync(server.port, '127.0.0.1', { timeoutMs: 20_000 });
    const ownerMs = Date.now() - at;
    await server.close();
    assert.equal(owner?.mine, true, `the port's owner (${ownerMs} ms): ${JSON.stringify(owner)}`);
  } finally {
    if (saved === undefined) delete process.env.PSModulePath;
    else process.env.PSModulePath = saved;
  }
  assert.equal(fs.existsSync(mark), false, 'no PowerShell loaded the slow module');
});

test('a silent deletion cannot count a launch file as gone', async (t) => {
  const { removeLaunchFile } = await import('../proc.mjs');
  const file = path.join(root, '\u7528\u6237.started');
  fs.writeFileSync(file, '');
  for (const name of ['rmSync', 'unlinkSync']) {
    const original = fs[name];
    t.mock.method(fs, name, (at, ...args) => {
      if (at !== file) return original(at, ...args);
    });
  }
  assert.equal(removeLaunchFile(file), false);
  assert.ok(fs.existsSync(file));
});
