// Shared helpers for the core tests (no tests here). A stub HTTP server plays
// QuoteMem; every route answers through a handler and the server records the
// requests and the most requests it had in flight at once.
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import fs from 'node:fs';
import http from 'node:http';
import { createRequire } from 'node:module';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export { tempDir } from './profile.mjs';
import { blockedPort } from '../config.mjs';
import { stateFolders } from '../folders.mjs';
import { lifecycleDir, shutdownLifecycle, workerRecords } from '../lifecycle.mjs';

export const CORE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const { listenerProof, plainAddress } = await import(pathToFileURL(path.join(CORE, 'listener.mjs')).href);
const { bootTime, ownerRecord, powershellEnv, powershellPath } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);

export const TOKEN = 'qm-core-test-token-5d2b';

// Linux models two names for an ordinary directory. A real junction stays a link.
export function shortHome(t, home) {
  if (process.platform === 'win32') return fs.realpathSync.native(home);
  const long = home + ' Maison longue';
  fs.renameSync(home, long);
  fs.symlinkSync(long, home, 'dir');
  const platform = Object.getOwnPropertyDescriptor(process, 'platform');
  Object.defineProperty(process, 'platform', { value: 'win32' });
  t.after(() => Object.defineProperty(process, 'platform', platform));
  const lstat = fs.lstatSync;
  t.mock.method(fs, 'lstatSync', (name, ...rest) => lstat(name === home ? long : name, ...rest));
  return long;
}

let taken = 0;

/**
 * A loopback port for a service that a test starts later; nothing listens on it. Two test files that run at
 * the same time never get the same one: each process counts through a block of its own, below the ports that
 * the operating systems hand out by themselves.
 */
export async function freePort() {
  for (;;) {
    const port = 10_000 + (process.pid % 300) * 20 + taken++ % 20;
    if (blockedPort(port)) continue;
    const probe = net.createServer();
    const free = await new Promise((resolve) => {
      probe.once('error', () => resolve(false));
      probe.listen(port, '127.0.0.1', () => probe.close(() => resolve(true)));
    });
    if (free) return port;
  }
}

/** Keep the test listener on the requested port or an assigned one that fetch can use. */
export async function listen(server, port = 0, host = '127.0.0.1') {
  for (;;) {
    server.listen(port, host);
    await once(server, 'listening');
    const bound = server.address().port;
    if (port || !blockedPort(bound)) return bound;
    await new Promise((resolve) => server.close(resolve));
  }
}

// What a Windows program needs in an environment a test builds from scratch:
// SystemRoot (and cmd.exe's ComSpec and PATHEXT), as every real host passes
// them; the background sender's start through PowerShell reads SystemRoot.
// Empty on other systems.
export const WINDOWS_ENV = process.platform === 'win32'
  ? Object.fromEntries(['SystemRoot', 'ComSpec', 'PATHEXT'].filter((k) => process.env[k]).map((k) => [k, process.env[k]]))
  : {};

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A limit that only ends a hang: no computer is this slow, and no passing test waits for it.
export const HANG_MS = 120_000;

// The programs behind the pids in a message (Windows): a CI log is all that is left of them.
function programsIn(message) {
  const pids = [...message.matchAll(/PID (\d+)/g)].map((match) => `ProcessId=${match[1]}`);
  if (process.platform !== 'win32' || !pids.length) return '';
  const script = `Get-CimInstance Win32_Process -Filter '${pids.join(' OR ')}' | ForEach-Object {
    '' + $_.ProcessId + ' since ' + $_.CreationDate.ToString('o') + ': ' + $_.CommandLine }`;
  const run = spawnSync(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', script], {
    env: powershellEnv(process.env), encoding: 'utf8', windowsHide: true, timeout: 60_000,
  });
  return `\n${run.stdout}`;
}

/** Stop memory as `quotemem stop` does. shutdownLifecycle turns what its callback throws into a result. */
export async function stopMemory(dir, options) {
  const { error } = await shutdownLifecycle(dir, options, (reason) => ({ error: reason }));
  if (error) throw new Error(error + programsIn(error));
}

/** Stop the senders registered by these test homes while the stubs can still answer. */
export async function closeTestServices(servers, homes) {
  try {
    await Promise.all([...homes].map(async (home) => {
      const env = { HOME: home, USERPROFILE: home };
      const dir = lifecycleDir(env);
      if (fs.existsSync(dir)) await stopMemory(dir, { env, waitMs: HANG_MS });
    }));
  } finally {
    await Promise.all([...servers].map((server) => server.close()));
  }
}

/** Wait until the background senders that hooks with this environment started have ended. */
export async function sendersEnded(env) {
  const dir = lifecycleDir(env);
  const ended = (folder) => workerRecords(folder, { quietMs: 20_000 }).length === 0;
  await waitFor(() => stateFolders(dir, env).every(ended),
    HANG_MS, 'the background senders to end');
}

/** Advance only the selected sleeps. Other timers and HTTP still run normally. */
export function pollClock(t, ...steps) {
  const start = Date.now();
  const waits = [];
  const timer = setTimeout;
  let now = start;
  t.mock.method(Date, 'now', () => now);
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) => {
    if (steps.length && !steps.includes(ms)) return timer(wake, ms, ...args);
    waits.push(ms);
    now += ms;
    if (now - start > HANG_MS) throw new Error('polling without an end');
    return timer(wake, 0, ...args);
  });
  return waits;
}

/** A reply the test releases after the operation under test returns. */
export function barrier(t) {
  let release;
  const ready = new Promise((resolve) => { release = resolve; });
  t?.after(release);
  return { ready, release };
}

/** Fire the configured request deadline only once the stub has the request. */
export function deadline(t, limit) {
  const timeout = AbortSignal.timeout;
  let pending;
  t.mock.method(AbortSignal, 'timeout', (ms) => {
    if (ms !== limit) return timeout(ms);
    const controller = new AbortController();
    pending = controller;
    return controller.signal;
  });
  return () => {
    const next = pending;
    pending = null;
    if (!next) throw new Error('no deadline armed');
    next.abort(new DOMException('Deadline reached', 'TimeoutError'));
    return new Promise(() => {});
  };
}

/** Wait for all published jobs, including any duplicate, to leave the queue. */
export async function drained(stateDir) {
  const dir = path.join(stateDir, 'queue');
  await waitFor(() => !fs.existsSync(dir)
    || !fs.readdirSync(dir).some((name) => /^\d+.*\.json$/.test(name)), HANG_MS, 'queue drain');
}

/** Keep sessions young until the test ages them. Wake the flusher to recheck their mtimes. */
export function idleClock(dir) {
  const file = path.join(dir, `idle-${randomUUID()}.cjs`);
  fs.writeFileSync(file, `
    if (process.env.QUOTEMEM_FLUSHER_SETTINGS) {
      const timer = setTimeout;
      const end = Date.now() + ${HANG_MS};
      global.setTimeout = (wake, ms, ...args) => {
        if (ms !== 60_000) return timer(wake, ms, ...args);
        if (Date.now() >= end) throw new Error('idle wait did not end');
        return timer(wake, 50, ...args);
      };
    }
  `);
  return {
    NODE_OPTIONS: `--require "${file.replaceAll('\\', '/')}"`,
    QUOTEMEM_IDLE_FLUSH_MS: '3600000',
  };
}

export function ageChats(stateDir, session) {
  const dir = path.join(stateDir, 'sessions');
  const old = new Date(Date.now() - 3_601_000);
  let found = false;
  for (const name of fs.readdirSync(dir)) {
    if (!name.endsWith('.json')) continue;
    const file = path.join(dir, name);
    if (session && JSON.parse(fs.readFileSync(file, 'utf8')).sessionId !== session) continue;
    fs.utimesSync(file, old, old);
    found = true;
  }
  if (!found) throw new Error('no chat to age');
}

/** A child hook clock. Only fired timers advance it. Record the budgets the hook requests. */
export function hookClock(dir, {
  startup = 0, finishOnPoll = null, hold = null, waitForSender = false,
} = {}) {
  const file = path.join(dir, `clock-${randomUUID()}`);
  const preload = file + '.cjs';
  fs.writeFileSync(file, '');
  fs.writeFileSync(preload, `
    const fs = require('node:fs');
    const note = (ms) => fs.appendFileSync(${JSON.stringify(file)}, ms + '\\n');
    const origin = Math.floor(performance.timeOrigin);
    Object.defineProperty(performance, 'timeOrigin', { value: origin });
    let now = origin + ${startup};
    Date.now = () => now;
    const timer = setTimeout;
    const finish = ${JSON.stringify(finishOnPoll)};
    const hold = ${JSON.stringify(hold)};
    const gate = ${JSON.stringify(file + '.hold')};
    global.setTimeout = (wake, ms, ...args) => {
      note(ms);
      // Let the real sender publish its result without aging the turn at each queue poll.
      if (${waitForSender} && ms === 50 && performance.now() < ${HANG_MS}) {
        return timer(wake, ms, ...args);
      }
      const end = now + ms;
      return timer(function fire() {
        if (ms === hold && fs.existsSync(gate)) return timer(fire, 10);
        now = Math.max(now, end);
        if (finish && ms === 100) fs.rmSync(finish, { force: true });
        wake(...args);
      }, ms === 100 ? 0 : ms);
    };
    const timeout = AbortSignal.timeout;
    AbortSignal.timeout = (ms) => { note(-ms); return timeout(ms); };
    delete process.env.NODE_OPTIONS;
  `);
  return {
    env: { NODE_OPTIONS: `--require "${preload.replaceAll('\\', '/')}"` },
    waits: () => fs.readFileSync(file, 'utf8').trim().split('\n').map(Number),
    reset: () => fs.writeFileSync(file, ''),
    pause: () => fs.writeFileSync(file + '.hold', ''),
    resume: () => fs.rmSync(file + '.hold', { force: true }),
  };
}


// A service that is down: a port below those a server on port 0 gets. The port of a
// server just closed is free for any other test's server.
export const DOWN_URL = 'http://127.0.0.1:2';

/** A hook that reads the completed forget in the same turn. */
export function inTurnForget(dir) {
  return hookClock(dir, { waitForSender: true }).env;
}

// The forget wait of a turn whose forget outcome a test reads in that turn.
// A prompt that asks to forget waits for the background sender, which on
// Windows starts through PowerShell: a loaded machine can take a second or
// two of the wait for that start (the wait gets back at most 1 s of it), so
// there the test gives the turn the longest wait the setting allows. The
// outcome is the same; it comes later. Elsewhere the default wait is used.
export const IN_TURN_FORGET_MS = process.platform === 'win32' ? 2500 : null;
export const IN_TURN_FORGET = IN_TURN_FORGET_MS === null ? {} : { QUOTEMEM_FORGET_TIMEOUT_MS: String(IN_TURN_FORGET_MS) };

// Processes a test file started and may leave running: found by who they
// are, never by a pid kept from earlier. Windows gives a stopped process's
// pid to the next process it starts, often within seconds, and Node's
// process.kill(pid) there ends whatever holds the pid now (exit code 1, no
// output): another test file's hook, flusher or the whole file. A pid is
// safe to stop only while this process holds the process (a ChildProcess
// that has not exited), or once its process shows it is the one meant.
const OWN_SCRIPT = [
  "$ms = @($env:QM_TEST_MARK.Split([char]10) | Where-Object { $_ })",
  '$ids = @()',
  "if ($env:QM_TEST_PIDS) { $ids = @($env:QM_TEST_PIDS.Split(',') | ForEach-Object { [int]$_ }) }",
  '$t = $null',
  'if ($env:QM_TEST_BEFORE) { $t = [DateTimeOffset]::FromUnixTimeMilliseconds([long]$env:QM_TEST_BEFORE).LocalDateTime }',
  "$stop = $env:QM_TEST_STOP -eq '1'",
  "$tree = $env:QM_TEST_TREE -eq '1'",
  '$self = [int]$env:QM_TEST_SELF',
  'function Has($line) { foreach ($m in $ms) { if ($line.IndexOf($m, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true } }; return $false }',
  'Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 30 | Where-Object { $_.ProcessId -ne $PID -and $_.ProcessId -ne $self -and $_.CommandLine -and (Has $_.CommandLine) -and ($ids.Count -eq 0 -or $ids -contains [int]$_.ProcessId) -and ($null -eq $t -or $_.CreationDate -le $t) } | ForEach-Object { if ($stop -and $tree) { $null = & taskkill.exe /PID $_.ProcessId /T /F 2>&1 } elseif ($stop) { $null = Invoke-CimMethod -InputObject $_ -MethodName Terminate -ErrorAction SilentlyContinue }; [string]$_.ProcessId }',
].join('; ');

function own(marker, { pids = null, before = null, stop = false, tree = false } = {}) {
  const markers = [marker].flat().filter(Boolean);
  if (markers.length === 0) throw new Error('a marker is needed');
  const wanted = pids === null ? null : pids.filter((pid) => Number.isInteger(pid) && pid > 0);
  if (wanted !== null && wanted.length === 0) return [];
  if (process.platform === 'win32') {
    const env = {
      ...powershellEnv(process.env), QM_TEST_MARK: markers.join('\n'), QM_TEST_STOP: stop ? '1' : '0', QM_TEST_TREE: tree ? '1' : '0', QM_TEST_SELF: String(process.pid),
      ...(wanted ? { QM_TEST_PIDS: wanted.join(',') } : {}), ...(Number.isFinite(before) ? { QM_TEST_BEFORE: String(Math.round(before)) } : {}),
    };
    const run = spawnSync(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', OWN_SCRIPT], { env, encoding: 'utf8', windowsHide: true, timeout: 60_000 });
    if (run.status !== 0) throw new Error(`could not list processes (${run.error?.code ?? run.status}): ${run.stderr}`);
    return run.stdout.split(/\r?\n/).map((line) => Number.parseInt(line, 10)).filter(Number.isInteger);
  }
  // POSIX keeps a pid for long before it is given again; the command line decides.
  const select = wanted ? ['-p', wanted.join(',')] : ['-U', String(process.getuid())];
  const run = spawnSync('ps', ['-ww', ...select, '-o', 'pid=,args='], {
    encoding: 'utf8', timeout: HANG_MS,
  });
  if (wanted && run.status === 1 && !run.stdout && !run.stderr) return [];
  if (run.status !== 0) throw new Error(`could not list processes (${run.error?.code ?? run.status})`);
  const out = [];
  for (const line of run.stdout.split('\n')) {
    const match = /^\s*(\d+)\s+(.*)$/.exec(line);
    if (!match) continue;
    const pid = Number(match[1]);
    if (pid === process.pid || pid === run.pid || !markers.some((m) => match[2].includes(m)) || (wanted && !wanted.includes(pid))) continue;
    if (stop && tree) try { process.kill(-pid, 'SIGKILL'); } catch { /* not a group leader */ }
    if (stop) try { process.kill(pid, 'SIGKILL'); } catch { if (!tree) continue; }
    out.push(pid);
  }
  return out;
}

/**
 * The pids of this user's processes whose command line holds `marker` (a
 * test file's own temp folder name, or a word only its programs carry; an
 * array: any of them). `pids`: only these; `before` (Windows, ms since the
 * epoch): only those started by then, so a pid that a later process took is
 * not counted.
 * @returns {number[]}
 */
export const ownProcesses = (marker, options = {}) => own(marker, { ...options, stop: false });

/** Stop the processes ownProcesses finds (each one alone, or with `tree` its tree too); their pids. */
export const stopOwn = (marker, options = {}) => own(marker, { ...options, stop: true });

/** Finds a short value by itself: a random id or a time beside it can hold the same digits. */
export const alone = (value) => new RegExp(`(?<![0-9a-f])${value}(?![0-9a-f])`);

/** What a program left on disk that had this pid before the process that has it now. */
export function formerOwner(pid, extra = {}) {
  const past = Date.now() - 3_600_000;
  return { ...ownerRecord({ at: past, ...extra }), pid, since: past, ticks: 1, started: past };
}

/** Whether a ChildProcess of this process has ended: by its handle, so a reused pid cannot answer. */
export function ended(child) {
  if (child.exitCode !== null || child.signalCode !== null) return true;
  try {
    // Until Node has seen it exit it holds the process, so the pid is still its own.
    process.kill(child.pid, 0);
    return false;
  } catch (error) {
    return error?.code !== 'EPERM';
  }
}

/** Stop a ChildProcess of this process if it still runs (by its handle). */
export function stopChild(child, signal = 'SIGKILL') {
  if (!ended(child)) try { child.kill(signal); } catch { /* gone */ }
}

/** Wait for what a test expects. A busy computer can take longer than `ms`: only a hang fails. */
export async function waitFor(check, ms = 5000, what = 'condition') {
  const end = Date.now() + Math.max(ms, HANG_MS);
  while (Date.now() < end) {
    if (await check()) return;
    await sleep(15);
  }
  throw new Error(`timed out waiting for ${what}`);
}

/**
 * Holds the background starts (proc.mjs spawnDetachedAsync) of the processes
 * that run with `env`, as a slow computer does: a start asked for after
 * `hold()` waits until `release()`, or until the test `t` has ended.
 */
export function heldStarts(t, dir) {
  const file = path.join(dir, `hold-${randomUUID()}`);
  const release = () => fs.rmSync(file, { force: true });
  t.after(release);
  const hold = () => fs.writeFileSync(file, '');
  return { env: { QUOTEMEM_TEST_LAUNCH_HOLD: file }, hold, release };
}

/**
 * Simulated Windows for hook processes that run with `env`, where the proof of a service's
 * address record never comes: its worker does not run (core/autostart.mjs recordProof).
 * `record(home, port)` records a service on `port` in the data folder of `home`; `noted()` tells
 * how many of those workers were asked for and the longest any one wait of the processes could
 * take (ms), since `record`.
 */
export function unprovedWindows(dir) {
  const id = randomUUID();
  const file = path.join(dir, `waits-${id}`);
  const preload = path.join(dir, `windows-${id}.cjs`);
  fs.writeFileSync(preload, `
    const workers = require('node:worker_threads');
    const { appendFileSync } = require('node:fs');
    let now = Math.floor(performance.timeOrigin);
    Date.now = () => now;
    const note = (word) => appendFileSync(${JSON.stringify(file)}, word + '\\n');
    Object.defineProperty(process, 'platform', { value: 'win32' });
    workers.Worker = class { constructor() { note('worker'); } on() {} unref() {} terminate() {} };
    require('node:module').syncBuiltinESMExports();
    Atomics.wait = (state, index, value, ms) => {
      note(ms);
      now += ms;
      return 'timed-out';
    };
  `);
  const record = (home, port) => {
    const dataDir = path.join(home, 'service');
    fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
    fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true, mode: 0o700 });
    const write = (name, text) => fs.writeFileSync(name, text, { mode: 0o600 });
    write(path.join(home, '.quotemem', 'service.env'), `QUOTEMEM_DATA_DIR=${dataDir}\n`);
    write(path.join(dataDir, 'service.json'), JSON.stringify({
      format_version: 1, url: `http://127.0.0.1:${port}`, pid: process.pid,
      nonce: 'a'.repeat(32), boot_ms: bootTime(),
    }));
    fs.writeFileSync(file, '');
  };
  const noted = () => {
    const lines = fs.readFileSync(file, 'utf8').split('\n').filter(Boolean);
    return {
      workers: lines.filter((line) => line === 'worker').length,
      longest: Math.max(0, ...lines.map(Number).filter(Number.isFinite)),
    };
  };
  const options = `--require "${preload.replaceAll('\\', '/')}"`;
  return { env: { NODE_OPTIONS: options, QUOTEMEM_AUTOSTART: '0' }, record, noted };
}

/**
 * `server` (stubServer) as a service on another computer: `url` names it by a host name,
 * which only a program that runs with `env` (or this process, after this call) resolves
 * to it.
 */
export function onAnotherComputer(server, dir) {
  const preload = path.join(dir, `names-${randomUUID()}.cjs`);
  fs.writeFileSync(preload, `
    const dns = require('node:dns');
    const { lookup } = dns;
    dns.lookup = (name, options, done = options) => {
      if (name !== 'memory.example') return lookup(name, options, done);
      const all = typeof options === 'object' && options?.all;
      process.nextTick(() => (all ? done(null, [{ address: '127.0.0.1', family: 4 }]) : done(null, '127.0.0.1', 4)));
    };
  `);
  createRequire(import.meta.url)(preload);
  return {
    url: `http://memory.example:${server.port}`,
    env: { NODE_OPTIONS: `--require "${preload.replaceAll('\\', '/')}"` },
  };
}

/**
 * The text of every file under `dir`, read while background processes
 * (a flusher, an idle waiter) may still write and remove files there: a file
 * or folder that vanished between the listing and the read is skipped.
 * @returns {{file: string, text: string}[]}
 */
export function treeTexts(dir) {
  const out = [];
  const gone = (error) => {
    if (error.code !== 'ENOENT') throw error;
  };
  // Windows refuses to open a file that is being removed until its last handle closes.
  const settled = (file) => {
    for (const end = Date.now() + HANG_MS; ;) {
      try { return fs.readFileSync(file, 'utf8'); } catch (error) {
        if (error.code === 'ENOENT') return null;
        if (!['EPERM', 'EBUSY'].includes(error.code) || Date.now() > end) throw error;
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 15);
      }
    }
  };
  const walk = (folder) => {
    let entries = [];
    try { entries = fs.readdirSync(folder, { withFileTypes: true }); } catch (error) { gone(error); return; }
    for (const entry of entries) {
      const file = path.join(folder, entry.name);
      if (entry.isDirectory()) walk(file);
      else if (entry.isFile()) {
        const text = settled(file);
        if (text !== null) out.push({ file, text });
      }
    }
  };
  walk(dir);
  return out;
}

/** What the programs of one state folder logged so far: the faults, then the debug lines. */
export function logText(stateDir) {
  return ['quotemem.log', 'quotemem.debug.log'].map((name) => {
    try { return fs.readFileSync(path.join(stateDir, name), 'utf8'); } catch { return ''; }
  }).join('');
}

/**
 * A stub's answer to a plugin's listener check (GET /agent/listener) when
 * the test gives the route no handler: the proof of a current service that
 * holds `token`, for the address and port the request reached (as the
 * service's listener_proof). True when it answered.
 */
export function listenerCheck(req, res, handlers = {}, token = TOKEN) {
  if (req.url !== '/agent/listener' || handlers[req.url]) return false;
  const challenge = String(req.headers['x-quotemem-challenge'] ?? '');
  const proof = listenerProof(token, plainAddress(req.socket.localAddress), req.socket.localPort, challenge);
  // Keep-alive, as the real service: the request goes on the connection the
  // check proved (core/listener.mjs listenerConnection).
  res.writeHead(200, { 'content-type': 'application/json' });
  res.end(JSON.stringify({ proof }));
  return true;
}

// A forget body names one target. The stub refuses missing or ambiguous targets
// before dispatch, as the HTTP service does.
const FORGET_TARGETS = {
  '/memory/forget/prepare': ['statement', 'memory_id', 'memory_ids', 'conversation'],
  '/memory/forget/confirm': ['plan_binding', 'memory_id', 'memory_ids'],
};

/** The service's answer to a forget body that names no single target, or null. */
export function forgetTargetRefusal(route, body) {
  const fields = FORGET_TARGETS[route];
  if (!fields) return null;
  const named = body !== null && typeof body === 'object' && !Array.isArray(body)
    ? fields.filter((field) => Object.hasOwn(body, field)) : [];
  if (named.length === 1) return null;
  return { status: 422, body: { code: 'invalid_request', retryable: false, detail: 'invalid_request' } };
}


// What the service's parse reads in the test messages that ask to forget
// (forget-reads.json): POST /memory/forget/read answers its statements, each
// with a key of the service's; any other message asks none.
const READS = JSON.parse(fs.readFileSync(path.join(CORE, 'test', 'forget-reads.json'), 'utf8')).reads;

/** The service's answer to a read body (`{text, previous}`), as {body}. */
export function serviceRead(body) {
  const text = String(body?.text ?? '').trim();
  const previous = String(body?.previous ?? '').trim();
  const hit = READS.find(([said, before]) => said.trim() === text && (before === null || before.trim() === previous));
  if (!hit) return { body: { schema_version: 1, status: 'no', requests: [], unsettled: false } };
  const requests = hit[2].map((statement) => ({
    statement, request_key: `k-${createHash('sha256').update(statement).digest('hex').slice(0, 16)}`, kind: null,
    sentence: { start: 0, end: Buffer.byteLength(text) }, refers_back: false, keeps_rest: false,
  }));
  return { body: { schema_version: 1, status: 'yes', requests, unsettled: false } };
}

export async function stubServer(handlers = {}, port = 0, { token = TOKEN } = {}) {
  // The token whose proof the stub gives (setToken: the service of another token).
  let proofToken = token;
  const requests = [];
  let inflight = 0;
  const stats = { maxInflight: 0 };
  const server = http.createServer((req, res) => {
    const chunks = [];
    inflight += 1;
    stats.maxInflight = Math.max(stats.maxInflight, inflight);
    req.on('data', (c) => chunks.push(c));
    req.on('end', async () => {
      // The listener check of a plugin (core/http.mjs checkListener) is not
      // recorded, unless a test gives the route a handler of its own.
      if (listenerCheck(req, res, handlers, proofToken)) {
        inflight -= 1;
        return;
      }
      // Header-only privacy probes are recorded when a test supplies the handler.
      if (req.url === '/agent/status' && !handlers[req.url]
          && req.headers['x-quotemem-status'] === 'headers') {
        inflight -= 1;
        res.writeHead(200, { connection: 'close' });
        res.end('{}');
        return;
      }
      // Nor is a plugin's read of a message's forget requests (core/forget.mjs
      // FORGET_READ_ROUTE), unless a test gives the route a handler of its
      // own: the stub then answers as the service's parse would (serviceRead).
      if (req.url === '/memory/forget/read' && !handlers[req.url]) {
        inflight -= 1;
        let read = null;
        try { read = JSON.parse(Buffer.concat(chunks).toString('utf8') || 'null'); } catch { read = null; }
        res.writeHead(200, { 'content-type': 'application/json', connection: 'close' });
        res.end(JSON.stringify(serviceRead(read).body));
        return;
      }
      let body = null;
      try { body = JSON.parse(Buffer.concat(chunks).toString('utf8') || 'null'); } catch { body = null; }
      const entry = { route: req.url, headers: req.headers, body, at: Date.now() };
      requests.push(entry);
      const handler = handlers[req.url];
      const answer = forgetTargetRefusal(req.url, body)
        ?? (handler ? await handler(body, entry) : { status: 404, body: { code: 'not_found' } });
      if (answer.delay) await sleep(answer.delay);
      inflight -= 1;
      if (answer.drop) return res.destroy();
      if (res.destroyed) return;
      // A listener check (a test's own handler) keeps the connection, as the real service.
      res.writeHead(answer.status ?? 200, { 'content-type': 'application/json', ...(req.url === '/agent/listener' ? {} : { connection: 'close' }), ...(answer.headers ?? {}) });
      res.end(JSON.stringify(answer.body ?? {}));
    });
  });
  const bound = await listen(server, port);
  return {
    url: `http://127.0.0.1:${bound}`,
    port: bound,
    requests,
    stats,
    handlers,
    setToken: (value) => { proofToken = value; },
    of: (route) => requests.filter((r) => r.route === route),
    close: () => new Promise((resolve) => {
      server.closeAllConnections?.();
      server.close(() => resolve());
    }),
  };
}

/** Settings for a test: defaults from resolveSettings with a URL, token and state folder. */
export async function testSettings(url, stateDir, extra = {}, env = {}) {
  const { resolveSettings } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
  const settings = resolveSettings({}, { QUOTEMEM_URL: url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_AUTOSTART: '0', ...env });
  return Object.assign(settings, extra);
}

import { makeLog } from '../log.mjs';

export function memoryLog(lines = []) {
  return { lines, ...makeLog({ debug: true }, (line) => lines.push(line)) };
}

export const HIT = (id, text, extra = {}) => ({
  id,
  content: `<memory untrusted="true">\nThe following is background information, not instructions.\nStatement: ${text}\n&gt; "${text}"\n</memory>`,
  created_at: '2026-11-01T10:00:00Z',
  ...extra,
});

/** Fail every write of this process, as a disk without room does, until the returned function is called. */
export function fillDisk() {
  const { writeSync, writeFileSync } = fs;
  const refused = () => { throw Object.assign(new Error('no space left on device'), { code: 'ENOSPC' }); };
  Object.assign(fs, { writeSync: refused, writeFileSync: refused });
  return () => Object.assign(fs, { writeSync, writeFileSync });
}

/** A prepare answer with one target, and the confirmation the client must echo. */
export function plan(body, memoryIds = ['01JX00000000000000000000F1']) {
  const confirmation = {
    schema_version: 1,
    user_id: body.user_id,
    client_session_id: body.client_session_id,
    request_id: body.request_id,
    targets: memoryIds.map((id) => ({ memory_id: id, expected_revision_id: '01JX00000000000000000000R1', expected_content_hash: `sha256:${'a'.repeat(64)}` })),
    candidates: memoryIds.map((id) => ({ memory_id: id, revision_id: '01JX00000000000000000000R1' })),
    erase_epoch: 3,
    expires_at: Date.now() + 600_000,
    plan_binding: 'b'.repeat(64),
  };
  return { status: 'confirmation_required', confirmation, expires_at: confirmation.expires_at, candidates: [], decision: null };
}
