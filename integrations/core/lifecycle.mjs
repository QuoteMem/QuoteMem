// A local stop is shared by every installed adapter. The gate orders process
// starts with stop/uninstall, and the epoch lets an already dispatched worker
// recognise a shutdown even if the user has since started the service again.
import { randomUUID } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

import { removeFile, sleepMs } from './files.mjs';
import { listStateFolder, stateFolders } from './folders.mjs';
import { lockHeld, readJson, releaseLock, tryLock, writeFileAtomic } from './lock.mjs';
import { homeDir, ownerGone, ownerRecord, powershellEnv, powershellPath } from './proc.mjs';

const CONTROL = 'lifecycle.json';
const WAIT_MS = 15_000;
// A Windows detached launch can keep its helper for 25 seconds, with a
// bounded WMI call still in flight when that helper is told to stop.
const LAUNCH_MS = 35_000;
const POLL_MS = 200;
// A finished sender leaves its record, and Windows soon gives its pid to another program.
// Only that program's start time tells them apart, and each answer takes a PowerShell start.
const REUSED_MS = 5000;
const ASK_MS = 2000;
// How long the start of a worker waits for another one's.
const GATE_MS = 500;
const workerId = (id) => typeof id === 'string' && id.length === 36
  && [...id].every((character) => '0123456789abcdef-'.includes(character));

export function lifecycleDir(env = process.env) {
  return path.join(homeDir(env), '.quotemem');
}

function key(file) {
  const absolute = path.resolve(file);
  const location = process.platform === 'win32' ? absolute.toLowerCase() : absolute;
  // A fresh extraction at the same path is a new installation.
  try {
    const stat = fs.statSync(absolute, { bigint: true });
    return `${location}:${stat.dev}:${stat.ino}:${stat.birthtimeNs}`;
  } catch {
    return location;
  }
}
const control = (dir, options) => readJson(path.join(dir, CONTROL), options) ?? {};
const workersDir = (dir) => path.join(dir, 'workers');
const launchFile = (dir, id) => path.join(workersDir(dir), `${id}.launch`);
const workerFile = (dir, id) => path.join(workersDir(dir), `${id}.json`);

export const STOPPED_MESSAGE = 'QuoteMem memory is stopped. Turns are kept on this computer. Run `quotemem start` to resume.';

// Package managers can replace the installed files without running the app.
// On the next use, recognise those files and clear the stop under the gate.
function installedAfter(at, env, bundle) {
  const bin = env.UV_TOOL_BIN_DIR || path.join(homeDir(env), '.local', 'bin');
  const dirs = [...new Set([...(env.PATH ?? env.Path ?? '').split(path.delimiter).filter(Boolean), bin])];
  const names = process.platform === 'win32' ? ['quotemem.exe', 'quotemem.cmd', 'quotemem'] : ['quotemem'];
  const files = [fileURLToPath(import.meta.url), ...dirs.flatMap((dir) => names.map((name) => path.join(dir, name)))];
  if (bundle) files.push(path.join(bundle, 'bundle.json'));
  return files.some((file) => {
    try {
      const stat = fs.lstatSync(file);
      return (stat.isFile() || stat.isSymbolicLink()) && Math.max(stat.birthtimeMs, stat.ctimeMs, stat.mtimeMs) > at;
    } catch { return false; }
  });
}

function obsoleteStop(state, env, release) {
  if (!state.paused || state.uninstalled || state.duringUpdate) return false;
  if (!state.stop) return !state.retired?.length;
  const { at, bundle, version } = state.stop;
  return Boolean((bundle && !fs.existsSync(bundle))
    || (release && version && release.localeCompare(version, 'en', { numeric: true }) > 0)
    || (Number.isFinite(at) && installedAfter(at, env, bundle)));
}

export function pauseEpoch(dir, { env = process.env, release } = {}) {
  const state = control(dir);
  return state.paused && !obsoleteStop(state, env, release) ? state.epoch ?? 'stopped' : null;
}

export function paused(dir, runtime = null, options) {
  return Boolean((runtime && control(dir).retired?.includes(key(runtime))) || pauseEpoch(dir, options));
}

const gateFile = (dir) => path.join(dir, 'lifecycle.lock');

export function lifecycleGate(dir) {
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  return tryLock(gateFile(dir), { ignoreHost: true });
}

// The caller owns lifecycle.lock throughout this operation.
export function resumeLifecycle(dir, runtime) {
  const state = control(dir);
  if (runtime && state.retired?.includes(key(runtime))) return false;
  if (state.paused) writeFileAtomic(path.join(dir, CONTROL), JSON.stringify({ ...state, paused: false }));
  return true;
}

// The caller owns the gate. An old asynchronous launch keeps its old epoch.
export function resumeAfterInstall(dir, env, release) {
  if (obsoleteStop(control(dir), env, release)) resumeLifecycle(dir);
}

// One record covers a detached launch from before the spawner is called until
// the child registers itself. Do this under the same gate as shutdown.
// Null: no worker may start here. Another tool that starts one holds the gate for a moment, and
// a virus scanner a file: that is waited out, then thrown (EBUSY, or the file's own code), so
// the caller can try again.
export function beginWorker(dir, stateDir, env, program, release, runtime) {
  const end = performance.now() + GATE_MS;
  let handle;
  for (let absent = 0; !(handle = lifecycleGate(dir)); sleepMs(5)) {
    if (control(dir).paused) return null;
    // No gate, and none can be made: a home folder this program may not write to.
    if (process.platform !== 'win32' && !fs.existsSync(gateFile(dir)) && (absent += 1) > 2) return null;
    if (performance.now() >= end) throw Object.assign(new Error('the lifecycle gate is held'), { code: 'EBUSY' });
  }
  try {
    resumeAfterInstall(dir, env, release);
    const state = control(dir, { busyThrows: true });
    if (state.paused || (runtime && state.retired?.includes(key(runtime)))
      || !listStateFolder(env, stateDir, { busyThrows: true })) return null;
    const id = randomUUID();
    fs.mkdirSync(workersDir(stateDir), { recursive: true, mode: 0o700 });
    writeFileAtomic(launchFile(stateDir, id), JSON.stringify({ at: Date.now(), program }), { flush: false });
    return { id, epoch: state.epoch ?? '' };
  } finally {
    releaseLock(handle);
  }
}

export function cancelWorkerLaunch(dir, id) {
  removeFile(launchFile(dir, id));
}

/** Active senders and pending launches. Strict readers defer on an incomplete record. */
export function workerRecords(dir, {
  prune = false, strict = false, now = Date.now(), quietMs = null,
} = {}) {
  let files;
  try { files = fs.readdirSync(workersDir(dir)); } catch (error) {
    if (error?.code === 'ENOENT') return [];
    throw error;
  }
  const workers = [];
  for (const name of files) {
    const [id, kind, extra] = name.split('.');
    if (extra || !workerId(id) || !['launch', 'json'].includes(kind)) continue;
    const file = path.join(workersDir(dir), name);
    if (strict && !fs.lstatSync(file).isFile()) throw new Error('Invalid worker record');
    const record = readJson(file);
    if (strict && (!Number.isFinite(record?.at)
        || (kind === 'json' && !(Number.isSafeInteger(record.pid) && record.pid > 0)))) {
      throw new Error('Unreadable worker record');
    }
    if (!record) continue;
    const live = kind === 'launch' ? now - record.at < LAUNCH_MS
      : !ownerGone(record, record.pid, record.at, { ignoreHost: true, quietMs });
    if (live) workers.push({ program: record.program, pid: record.pid });
    else if (prune) removeFile(file);
  }
  return workers;
}

export function workerProgram(url) {
  const adapter = url.split('/').at(-3);
  const names = { codex: 'Codex', 'claude-code': 'Claude Code', hooks: 'Cursor or another hook host',
    dsh: 'DSH', integrations: 'DSH or another npm plugin', opencode: 'OpenCode', openclaw: 'OpenClaw', 'gemini-cli': 'Gemini CLI' };
  return `${names[adapter] ?? 'QuoteMem plugin'} background worker`;
}

export function watchWorker(dir, { id, epoch, program, stateDir = dir, env = process.env, runtime, inProcess = false }, abort) {
  const ticket = workerId(id) ? id : randomUUID();
  if (!listStateFolder(env, stateDir, { busyThrows: true })) {
    abort();
    return () => {};
  }
  fs.mkdirSync(workersDir(stateDir), { recursive: true, mode: 0o700 });
  workerRecords(stateDir, { prune: true });
  writeFileAtomic(workerFile(stateDir, ticket), JSON.stringify(ownerRecord({ at: Date.now(), program })), { flush: false });
  cancelWorkerLaunch(stateDir, ticket);
  const generation = epoch ?? control(dir, { busyThrows: true }).epoch ?? '';
  const check = () => {
    let state;
    // A file held for a moment says nothing about a stop: the next look tells.
    try { state = control(dir, { busyThrows: true }); } catch { return; }
    if (state.paused || (runtime && state.retired?.includes(key(runtime))) || (state.epoch ?? '') !== generation) abort();
  };
  check();
  const timer = setInterval(check, POLL_MS);
  timer.unref();
  return () => {
    clearInterval(timer);
    // A detached worker's executable may still be mapped until its PID exits.
    // An in-process sender is finished when its work ends, even if the host stays open.
    if (inProcess) removeFile(workerFile(stateDir, ticket));
  };
}

// Windows cannot delete the bundle while a process maps a bundled binary.
// Include older workers that predate registration, and skip the uninstaller
// and its launcher ancestors. Read-only: never stop a process by name or PID.
function bundledWindowsProcesses(bundle, timeout, includeService) {
  if (process.platform !== 'win32' || !bundle) return [];
  if (timeout < 1) throw new Error('No time left to check the Windows bundle');
  const script = [
    "$ps = @(Get-CimInstance Win32_Process -Filter \"Name='node.exe' OR Name='python.exe' OR Name='pythonw.exe' OR Name='QuoteMem.exe' OR Name='Uninstall QuoteMem.exe'\" -OperationTimeoutSec 4 -ErrorAction Stop)",
    '$skip = @{}; $p = [int]$env:QUOTEMEM_UNINSTALL_PID',
    'while ($p -and -not $skip.ContainsKey($p)) { $skip[$p] = $true; $q = $ps | Where-Object ProcessId -eq $p; $p = [int]$q.ParentProcessId }',
    '$prefix = $env:QUOTEMEM_UNINSTALL_ROOT',
    '$rows = @($ps | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and -not $skip.ContainsKey([int]$_.ProcessId) } | ForEach-Object {',
    ...(includeService ? [] : ["if ($_.Name -in 'python.exe','pythonw.exe') { return }"]),
    "$label = $_.Name; if ($_.CommandLine -match '[\\\\/]([^\\\\/]+)[\\\\/]core[\\\\/]flusher\\.mjs') { $label = $Matches[1] + ' background worker (' + $label + ')' }",
    '@{ pid = $_.ProcessId; program = $label } })',
    'ConvertTo-Json -InputObject $rows -Compress',
  ].join('\n');
  const env = powershellEnv({ ...process.env, QUOTEMEM_UNINSTALL_ROOT: `${path.resolve(bundle)}${path.sep}`,
    QUOTEMEM_UNINSTALL_PID: String(process.pid) });
  const result = execFileSync(powershellPath(env), ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
    { env, encoding: 'utf8', timeout, windowsHide: true });
  return JSON.parse(result.trim());
}

async function waitForWorkers(dir, env, bundle, deadline, includeService = false) {
  let asked = -Infinity;
  for (;;) {
    const ask = performance.now() - asked >= ASK_MS;
    const active = stateFolders(dir, env).flatMap((folder) =>
      workerRecords(folder, { quietMs: ask ? REUSED_MS : null }));
    if (ask) asked = performance.now();
    if (!active.length) {
      const timeout = Math.min(10_000, Math.floor(deadline - performance.now()));
      try { active.push(...bundledWindowsProcesses(bundle, timeout, includeService)); }
      catch { return 'Could not check which QuoteMem programs are still open. Close QuoteMem and any connected agent windows, then try again.'; }
    }
    if (!active.length) return null;
    const remaining = deadline - performance.now();
    if (remaining <= 0) {
      const names = [...new Set(active.map(({ program, pid }) => pid ? `${program} (PID ${pid})` : `${program} (still starting)`))];
      return `${names.join(', ')} did not stop. Close the named program or end the listed background process, then try again. Unsent turns are kept on disk.`;
    }
    await sleep(Math.min(POLL_MS, remaining));
  }
}

// `stop` must remove the recorded listener after the workers have seen the
// pause. Keep the gate through all removals so an explicit start cannot race.
export function stopRequested(dir) {
  return lockHeld(path.join(dir, 'update-stop.lock'));
}

export async function shutdownLifecycle(dir, options, finish) {
  const duringUpdate = readJson(path.join(dir, 'update.json'))?.state === 'switching';
  const request = duringUpdate && tryLock(path.join(dir, 'update-stop.lock'), { ignoreHost: true });
  try {
    return await drain(dir, { ...options, duringUpdate }, finish);
  } finally {
    if (request) releaseLock(request);
  }
}

async function drain(dir, {
  bundle, source = bundle, runtime, retire = false, waitMs = WAIT_MS, env = process.env, release,
  duringUpdate,
}, finish) {
  // A slow PowerShell lookup, the service stop and the final bundle check
  // share this budget. No retry can give an uninstall another full wait.
  let deadline = performance.now() + waitMs;
  let handle;
  while (!(handle = lifecycleGate(dir))) {
    // Wait out an app rename before starting the ordinary drain budget.
    if (duringUpdate && lockHeld(path.join(dir, 'update.lock'))) {
      deadline = performance.now() + waitMs;
    }
    const remaining = deadline - performance.now();
    if (remaining <= 0) return { error: 'QuoteMem is still starting or stopping. Close the other QuoteMem command and try again.' };
    await sleep(Math.min(POLL_MS, remaining));
  }
  try {
    const state = control(dir);
    const retired = new Set(state.retired ?? []);
    if (retire && runtime) retired.add(key(runtime));
    writeFileAtomic(path.join(dir, CONTROL), JSON.stringify({
      paused: true, epoch: randomUUID(), retired: [...retired], uninstalled: retire,
      // An app exchange can move the very bundle that issued this stop.
      duringUpdate: duringUpdate || readJson(path.join(dir, 'update.json'))?.state === 'switching',
      ...(retire ? {} : { stop: { at: Date.now(), bundle: source, version: release } }),
    }));
    const error = await waitForWorkers(dir, env, bundle, deadline);
    return await finish(error, () => waitForWorkers(dir, env, bundle, deadline, true), deadline);
  } catch (error) {
    const at = error?.path ? ` at ${error.path}` : '';
    const why = `Could not finish stopping QuoteMem${at} (${error?.code ?? 'error'}).`;
    return { error: `${why} Close QuoteMem and try again.` };
  } finally {
    releaseLock(handle);
  }
}
