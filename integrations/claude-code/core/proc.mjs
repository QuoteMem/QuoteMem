// Process facts for files shared between processes: who wrote a file, and
// whether that writer is gone. And the start of a detached process that
// holds none of this process's handles (spawnDetached).
import { createHash, randomBytes } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { readOwn, removeDirectory, removeFile, sleepMs } from './files.mjs';

// Windows passes every inheritable handle of a process to each process it
// starts, whatever the new process's stdio is (Node's spawn always asks for
// that). A hook holds such handles of the program that ran the agent tool:
// a caller reading the tool's output through a pipe, through cmd and
// PowerShell, has its pipe inherited down to the hook. A detached child
// started by plain spawn would hold that pipe for its whole life, and the
// caller would wait for it (minutes, for a flusher sending to a slow
// service; until `quotemem stop`, for the service). So on Windows
// PowerShell starts a detached process for it, holding none of its
// handles: through WMI (Win32_Process.Create), whose service starts it
// outside every job of this process's host (a host that stops its hooks'
// job or tree when it exits, as Cursor's CLI does on Ctrl+C, does not stop
// it), or, when WMI refuses, through the shell (Start-Process,
// ShellExecuteEx), which escapes Node's own job only. What it starts is
// cmd.exe, hidden, which goes to the working folder, starts the program
// with NUL or the log file as its output and stays its parent: cmd needs
// no zone check to start a program, and the program's words come from the
// environment, so no quoting can change what runs. Only PowerShell itself
// holds the inherited handles, and this process waits for it (0.2 to
// 0.5 s). PowerShell does not run without a console, so Node cannot start
// it detached, and Node's job stops what Node starts when this process
// exits. So a hidden cmd starts PowerShell: cmd is in Node's job,
// PowerShell is not (Node's job lets the processes of its processes leave
// it), and it shares cmd's console. A PowerShell still at work when a hook's
// time ends (a cold or busy machine can take seconds), or when this process
// is stopped while it waits for a start (spawnDetached), then finishes the
// start on its own.
//
// The script is safe in ConstrainedLanguage mode, which PowerShell enters
// by itself under AppLocker or WDAC script rules: cmdlets, hashtables and
// property reads only, no .NET method. The started process is known from
// the pid file PowerShell writes, and from the file cmd writes first, not
// from PowerShell's exit: a PowerShell still at work when its caller stops
// waiting (LAUNCH_TIMEOUT_MS), or one stopped at HOOK_LAUNCH_TIMEOUT_MS, may
// already have started it. When neither file appears, nothing started, and
// the program is started directly instead (PowerShell missing or blocked):
// it then holds this process's handles, which the warning says.
const LAUNCH_VAR = 'QUOTEMEM_LAUNCH';
// First through WMI (Win32_Process.Create): the WMI service starts cmd.exe,
// so it is in no job of this process's host (a host that stops its hooks'
// process tree or job when it exits, as Cursor's CLI does on Ctrl+C, does
// not stop it), and it gets the environment it is given, as a list. Its pid
// counts only once cmd has written its `started` file (within 3 s, or until
// no process has its pid): an endpoint rule that stops processes WMI creates
// (Defender's ASR rule, an EDR) leaves none. Else through the shell: Start-Process. The pid file's
// second line says which (`wmi` or `shell`).
// One start only: whatever starts the program makes the `claim` folder
// first, which only one process can make. The cmd WMI starts runs the
// program only once it has made it. A cmd slower than 3 s (a loaded
// machine, a scan) has not made it: PowerShell makes it first, so that cmd
// starts nothing, and starts through the shell. It stops that cmd only once
// the process with its pid shows it is that cmd (its command line, and a
// start before WMI answered): a cmd that already exited leaves its pid to
// the next process Windows starts, which is never stopped. When PowerShell
// cannot make it, that cmd made it and runs the program: its pid stands.
// PowerShell makes it too before a shell start after WMI refused or
// failed, and this process before a direct start (finishLaunch): a
// PowerShell stopped at its time limit, or one that outlived its hook, may
// still have asked WMI for a cmd. This process removes the claim once a
// WMI start stands, or once PowerShell says (`free`, the pid file's third
// line) that no cmd of WMI can still make it.
// PowerShell starts with Windows PowerShell's own module folders as its
// module path (powershellEnv) and loads the three modules whose cmdlets the
// script uses. Then it gives the module path the caller had back (or none,
// as the caller had none), so the program gets it: every cmdlet after that
// line is from those modules or built in, so none is looked for along the
// caller's path. A hook's PowerShell first writes its own pid (`SELF`), so
// that this process can stop it at its time limit. Every WMI call has a
// time limit (CIM_TIMEOUT_S): a PowerShell that outlives its hook ends
// within seconds, even when WMI does not answer.
const LAUNCH_NAMES = ['CMD', 'ARGS', 'PID', 'MARK', 'CLAIM', 'SELF', 'SLOW', 'REUSED', 'LINE', 'MODPATH', 'MODPATHSET'];
const CIM_TIMEOUT_S = 6;
const LAUNCH_SCRIPT = [
  `$c = $env:${LAUNCH_VAR}_CMD`,
  `$a = $env:${LAUNCH_VAR}_ARGS`,
  `$f = $env:${LAUNCH_VAR}_PID`,
  `$m = $env:${LAUNCH_VAR}_MARK`,
  `$k = $env:${LAUNCH_VAR}_CLAIM`,
  `$q = $env:${LAUNCH_VAR}_SELF`,
  `$sl = $env:${LAUNCH_VAR}_SLOW`,
  `$ru = $env:${LAUNCH_VAR}_REUSED`,
  `$mp = $env:${LAUNCH_VAR}_MODPATH`,
  `$ms = $env:${LAUNCH_VAR}_MODPATHSET`,
  'Import-Module -Name Microsoft.PowerShell.Management, Microsoft.PowerShell.Utility, CimCmdlets -ErrorAction SilentlyContinue',
  "if ($ms -eq '1') { $env:PSModulePath = $mp } else { Remove-Item -Path Env:PSModulePath -ErrorAction SilentlyContinue }",
  `Remove-Item -Path ${LAUNCH_NAMES.map((name) => `Env:${LAUNCH_VAR}_${name}`).join(', ')} -ErrorAction SilentlyContinue`,
  'if ($q) { Set-Content -LiteralPath $q -Value $PID -Encoding Ascii }',
  'if ($sl) { Start-Sleep -Milliseconds $sl }',
  '$id = $null',
  '$own = $false',
  '$free = $false',
  "$via = 'wmi'",
  `if ($c) { try { $v = Get-ChildItem Env: | ForEach-Object { $_.Name + '=' + $_.Value }; $s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0; EnvironmentVariables = [string[]]$v }; $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $c; ProcessStartupInformation = $s } -OperationTimeoutSec ${CIM_TIMEOUT_S} -ErrorAction Stop; $t = Get-Date; if ($r.ReturnValue -eq 0) { $id = $r.ProcessId; if ($ru) { $id = $ru } } else { $free = $true } } catch { $id = $null } } else { $free = $true }`,
  '$n = 0',
  // A cmd that is gone without its `started` file (an endpoint rule stopped
  // it) ends the wait.
  'while ($id -and -not (Test-Path -LiteralPath $m) -and $n -lt 60) { Start-Sleep -Milliseconds 50; $n = $n + 1; if (-not (Test-Path -LiteralPath $m) -and -not (Get-Process -Id $id -ErrorAction SilentlyContinue)) { break } }',
  // WMI's cmd has not made the claim: PowerShell takes it, so that cmd
  // starts nothing. The process with its pid is that cmd only when it
  // started before WMI answered and has its command line: only then is it
  // stopped. None, or one started later, means that cmd is gone (`free`).
  // Unknown (WMI did not answer, or another command line): it is left, and
  // so is the claim.
  `if ($id -and -not (Test-Path -LiteralPath $m)) { try { New-Item -ItemType Directory -Path $k -ErrorAction Stop | Out-Null; $own = $true } catch { $own = $false }; if ($own) { $w = $null; $seen = $true; try { $w = Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId=' + $id) -OperationTimeoutSec ${CIM_TIMEOUT_S} -ErrorAction Stop } catch { $seen = $false }; if ($seen -and -not $w) { $free = $true } elseif ($seen -and $w.CreationDate -gt $t) { $free = $true } elseif ($seen -and $w.CommandLine -eq $c) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue; Wait-Process -Id $id -Timeout 2 -ErrorAction SilentlyContinue; $free = -not (Get-Process -Id $id -ErrorAction SilentlyContinue) }; $id = $null } }`,
  'if (-not $id -and -not $own) { try { New-Item -ItemType Directory -Path $k -ErrorAction Stop | Out-Null; $own = $true } catch { $own = $false } }',
  "if ($own) { $via = 'shell'; $o = @{ FilePath = (Join-Path $env:SystemRoot 'System32\\cmd.exe'); ArgumentList = $a; WindowStyle = 'Hidden'; PassThru = $true }; $p = Start-Process @o; $id = $p.Id }",
  // Nothing started: the claim goes, so that a later start (this process's
  // direct one, or a late cmd of WMI) can take it.
  'if ($own -and -not $id) { Remove-Item -LiteralPath $k -ErrorAction SilentlyContinue }',
  "$held = 'held'",
  "if ($free) { $held = 'free' }",
  'if ($id) { Set-Content -LiteralPath $f -Value @($id, $via, $held) -Encoding Ascii }',
  '$id',
].join('; ');
// Tests: the launcher as AppLocker or WDAC would run it.
const CONSTRAINED = "$ExecutionContext.SessionState.LanguageMode = 'ConstrainedLanguage'; ";
// How long spawnDetached waits for PowerShell.
const LAUNCH_TIMEOUT_MS = 10_000;
// A hook's PowerShell (spawnDetachedAsync) is stopped only once every limit
// of its own has passed (its WMI calls, the 3 s wait, the stop of a late
// cmd): until then it may still finish a start that is under way.
const HOOK_LAUNCH_TIMEOUT_MS = 25_000;
// How long to look for cmd's own file when PowerShell gave no pid.
const LAUNCH_SETTLE_MS = 1000;

// A variable of `env`, whatever the case of its name (a copy of a Windows
// environment keeps the names as they came), else of this process's.
function windowsVar(env, name) {
  const key = Object.keys(env ?? {}).find((k) => k.toUpperCase() === name.toUpperCase());
  return (key && env[key]) || process.env[name] || '';
}

/** Windows PowerShell 5.1 of this Windows (SystemRoot), never one found on PATH. */
export function powershellPath(env = process.env) {
  return path.join(windowsVar(env, 'SystemRoot') || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
}

/**
 * The environment for Windows PowerShell 5.1 (powershell.exe): `env` with
 * a module path of Windows PowerShell's own module folders, System32's
 * first, then Program Files' (5.1 puts that one first when it is missing).
 * PowerShell loads even its own cmdlets (Remove-Item, Start-Process,
 * Get-CimInstance) the first time a script uses them, looking along the
 * module path in order and reading every module it meets first. A large
 * module there (AWSPowerShell, installed for all users, takes about 18 s)
 * made each call slower than a hook may wait, and a module that names a
 * cmdlet of its own would run instead. Every PowerShell this core starts
 * gets this environment.
 * @param {object} env - the environment it starts from.
 * @returns {object} a copy, with only that module path.
 */
export function powershellEnv(env = process.env) {
  const out = {};
  for (const [name, value] of Object.entries(env ?? {})) if (name.toUpperCase() !== 'PSMODULEPATH') out[name] = value;
  const root = windowsVar(env, 'SystemRoot') || 'C:\\Windows';
  const programFiles = windowsVar(env, 'ProgramFiles') || `${windowsVar(env, 'SystemDrive') || 'C:'}\\Program Files`;
  out.PSModulePath = [
    path.win32.join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'Modules'),
    path.win32.join(programFiles, 'WindowsPowerShell', 'Modules'),
  ].join(';');
  return out;
}

// The environment and cmd.exe arguments that run `command args`: every word
// is a variable cmd expands once (a "%", "&" or "[" in it stays a
// character), cleared again before the program starts. cmd first writes
// `started`, then goes to `cwd`. The cmd WMI starts first makes the `claim`
// folder, and runs nothing when it cannot (see LAUNCH_SCRIPT). `label`
// (letters, digits, spaces, "." "-" "=") titles the hidden console, so the
// command line says what runs ("quotemem serve": `quotemem stop` and the
// reused-pid check read it).
function windowsLaunch(command, args, { env, cwd, logFile, label, started, claim, pidFile, self, wmi, wmiDecoy, wmiSlow, psSlowMs, wmiReusedPid }) {
  const words = [command, ...args].map(String);
  const launchEnv = startEnv(env);
  for (const name of Object.keys(launchEnv)) if (name.toUpperCase().startsWith(`${LAUNCH_VAR}_`)) delete launchEnv[name];
  const extra = [started, claim, ...(cwd ? [cwd] : []), ...(logFile ? [logFile] : [])];
  const names = [];
  for (const [index, word] of [...words, ...extra].entries()) {
    if (!word || /["\0\r\n]/.test(word)) throw Object.assign(new Error('a word that cannot be passed'), { code: 'EINVAL' });
    const name = `${LAUNCH_VAR}_${index}`;
    // A closing quote follows the word: its trailing backslashes are doubled.
    launchEnv[name] = index < words.length ? word.replace(/(\\+)$/, '$1$1') : word;
    names.push(name);
  }
  const at = (index) => `"%${names[index]}%"`;
  const clear = names.map((name) => `set "${name}=" & `).join('');
  const program = words.map((_, index) => at(index)).join(' ');
  let next = words.length;
  const mark = `type NUL > ${at(next++)} & `;
  const claimAt = at(next++);
  const go = cwd ? `cd /d ${at(next++)} & ` : '';
  const output = logFile ? `>> ${at(next)} 2>&1` : '> NUL 2>&1';
  if (label && !/^[\w .=-]{1,64}$/.test(label)) throw Object.assign(new Error('a label that cannot be passed'), { code: 'EINVAL' });
  const title = label ? `title ${label} & ` : '';
  const run = `${mark}${go}${program} < NUL ${output}`;
  const cmdArgs = `/d /v:off /s /c "${clear}${title}${run}"`;
  launchEnv[`${LAUNCH_VAR}_ARGS`] = cmdArgs;
  // WMI takes the whole command line, whose cmd runs the program only after
  // making the claim folder (`wmi: false`, for tests: the shell only;
  // `wmiDecoy`, for tests: WMI starts a cmd that writes no `started` file,
  // as when an endpoint rule stops what WMI starts; `wmiSlow`, for tests:
  // its cmd waits until PowerShell has taken the claim folder (at most about
  // 15 s), as a cmd slower than PowerShell's wait on a loaded machine, however
  // long that wait takes there).
  const cmdExe = path.join(env.SystemRoot || process.env.SystemRoot || 'C:\\Windows', 'System32', 'cmd.exe');
  const slow = wmiSlow ? `(if not exist ${claimAt} ping -n 2 127.0.0.1 > NUL) & `.repeat(15) : '';
  if (wmi) launchEnv[`${LAUNCH_VAR}_CMD`] = wmiDecoy ? `"${cmdExe}" /d /c exit` : `"${cmdExe}" /d /v:off /s /c "${slow}${clear}${title}mkdir ${claimAt} 2> NUL && (${run})"`;
  launchEnv[`${LAUNCH_VAR}_PID`] = pidFile;
  launchEnv[`${LAUNCH_VAR}_MARK`] = started;
  launchEnv[`${LAUNCH_VAR}_CLAIM`] = claim;
  // A hook's start: the file PowerShell writes its own pid to.
  if (self) launchEnv[`${LAUNCH_VAR}_SELF`] = self;
  // Tests: PowerShell waits this long before it asks WMI (a cold or busy machine).
  if (psSlowMs > 0) launchEnv[`${LAUNCH_VAR}_SLOW`] = String(Math.round(psSlowMs));
  // Tests: the pid WMI's cmd had now names this process (its cmd exited, and
  // Windows gave the pid to another program).
  if (Number.isInteger(wmiReusedPid) && wmiReusedPid > 0) launchEnv[`${LAUNCH_VAR}_REUSED`] = String(wmiReusedPid);
  // The caller's module path, which PowerShell gives back to the program.
  // No variable is set empty: PowerShell sees an empty one as missing, so
  // could not remove it, and it would reach a program the shell starts.
  const modulePath = Object.keys(launchEnv).find((name) => name.toUpperCase() === 'PSMODULEPATH');
  if (modulePath && launchEnv[modulePath]) launchEnv[`${LAUNCH_VAR}_MODPATH`] = launchEnv[modulePath];
  launchEnv[`${LAUNCH_VAR}_MODPATHSET`] = modulePath && launchEnv[modulePath] ? '1' : '0';
  return powershellEnv(launchEnv);
}

/**
 * Remove a file or folder of a Windows start (the pid file, the `started`
 * mark, the claim folder), never throwing: the cmd that wrote one may still
 * hold it, and Windows then refuses its removal (EPERM, EACCES or EBUSY) for
 * a moment. It is tried again for at most about 0.3 s; one left in the
 * temporary folder is harmless (each start names its own).
 * @returns {boolean} whether it is gone.
 */
export function removeLaunchFile(file, { rm, wait, directory = false } = {}) {
  try {
    if (directory) removeDirectory(file);
    else removeFile(file, { unlink: rm, platform: 'win32', wait });
    return true;
  } catch {
    return false;
  }
}

function readPid(file) {
  try {
    const pid = Number.parseInt(readOwn(file, 'ascii').trim(), 10);
    return Number.isInteger(pid) && pid > 0 ? pid : null;
  } catch {
    return null;
  }
}

// The pid file's second line (which way it started) and third (`free`: no
// cmd of WMI can still make the claim).
function readLine(file, index, fallback) {
  try {
    return readOwn(file, 'ascii').split(/\r?\n/)[index]?.trim() || fallback;
  } catch {
    return fallback;
  }
}

const readVia = (file) => readLine(file, 1, 'shell');

// Make the claim folder (see LAUNCH_SCRIPT): false when another process
// made it, so that one starts the program.
function takeClaim(claim) {
  try {
    fs.mkdirSync(claim);
    return true;
  } catch (error) {
    return error?.code !== 'EEXIST';
  }
}

/** Where a host records that it had to start a process directly (doctor reads it). */
export const DIRECT_START_FILE = 'direct-start.json';
/**
 * Set to 1 in the environment of a process started directly: it holds the
 * starter's handles, so it keeps its life short (the background flusher then
 * sends the queue and exits instead of waiting for idle chats).
 */
export const STARTED_DIRECTLY_VAR = 'QUOTEMEM_STARTED_DIRECTLY';

// The environment of a start: never the mark of a direct start this process
// itself may carry (only startDirectly sets it, for its own child).
function startEnv(env) {
  const out = { ...env };
  delete out[STARTED_DIRECTLY_VAR];
  return out;
}

// A detached process spawned by Node itself: its own process group on
// POSIX, NUL or the log file as its output.
function spawnPlain(command, args, { env, cwd, logFile }) {
  let fd = null;
  try {
    if (logFile) fd = fs.openSync(logFile, 'a', 0o600);
    const child = spawn(command, args, { cwd, env, detached: true, windowsHide: true, stdio: fd === null ? 'ignore' : ['ignore', fd, fd] });
    child.unref();
    return { pid: Number.isInteger(child.pid) ? child.pid : null, on: (event, fn) => child.on(event, fn) };
  } finally {
    if (fd !== null) fs.closeSync(fd);
  }
}

// PowerShell could not start it: start the program directly, and say so
// once (log) and on disk (`mark`, for `quotemem doctor`).
function startDirectly(command, args, { env, cwd, logFile, log, mark, reason }) {
  log?.warnOnce?.('detached-direct');
  if (mark) {
    try {
      fs.mkdirSync(path.dirname(mark), { recursive: true, mode: 0o700 });
      fs.writeFileSync(mark, JSON.stringify({ at: Date.now(), reason }), { mode: 0o600 });
    } catch {
      // the warning is in the log
    }
  }
  const marked = { ...startEnv(env), [STARTED_DIRECTLY_VAR]: '1' };
  return { ...spawnPlain(command, args, { env: marked, cwd, logFile }), direct: true };
}

/**
 * Start a detached process that outlives this one and holds none of its
 * handles: a caller of this process that reads its output through a pipe
 * sees the pipe end when this process ends, not when the detached one does.
 * On POSIX it is spawned in its own process group with NUL or the log file
 * as its output; Node marks every other descriptor close-on-exec. On
 * Windows it is started through WMI or the shell, as above, and this call waits
 * for that (0.2 to 0.5 s); the pid is that of the cmd.exe that runs it
 * (taskkill /T stops both). When PowerShell cannot start it, the program is
 * started directly.
 * @param {string} command - the program (a path to an executable).
 * @param {string[]} args - its arguments.
 * @param {{env?: object, cwd?: string, logFile?: string, label?: string, log?: object,
 *   mark?: string, platform?: string, powershell?: string,
 *   constrained?: boolean}} options - `logFile` gets stdout and stderr
 *   (appended); `label` names it on Windows (see windowsLaunch); `log` and
 *   `mark` (a file) record a direct start;
 *   `powershell`, `constrained`, `wmi` (false: the shell only), `wmiDecoy`,
 *   `wmiSlow`, `psSlowMs` and `wmiReusedPid` are for tests.
 * @returns {{pid: number|null, on: Function, started?: boolean, direct?: boolean}}
 *   the process's pid (null, with `started`, when it started but PowerShell
 *   stopped before telling it); `direct` when PowerShell could not start it;
 *   `on('error', fn)` for a start that failed later.
 */
export function spawnDetached(command, args = [], options = {}) {
  const { env = process.env, cwd, logFile = null, platform = process.platform } = options;
  if (platform !== 'win32') return spawnPlain(command, args, { env: startEnv(env), cwd, logFile });
  const launch = prepareLaunch(command, args, options, { hook: true });
  // Through the hidden cmd (cmdLaunch), as a hook's start: PowerShell is not
  // in Node's job, so it is not stopped with this process. At the time limit
  // only cmd is stopped; a PowerShell still at work finishes on its own, and
  // the claim keeps it from starting the program a second time.
  const viaCmd = fs.existsSync(launch.shell) ? cmdLaunch(launch, env) : null;
  const run = viaCmd
    ? spawnSync(viaCmd.file, viaCmd.argv, { ...viaCmd.options, timeout: LAUNCH_TIMEOUT_MS })
    : { error: { code: 'ENOENT' }, status: null };
  // PowerShell never ran (missing, blocked): nothing started. One that never
  // wrote its own pid never asked for a start.
  const ran = !run.error || run.error.code === 'ETIMEDOUT';
  const end = Date.now() + (ran && fs.existsSync(launch.self) ? LAUNCH_SETTLE_MS : 0);
  while (readPid(launch.pidFile) === null && !fs.existsSync(launch.started) && Date.now() < end) {
    sleepMs(25);
  }
  return finishLaunch(launch, command, args, options, ran ? `it exited ${run.status ?? run.error?.code}` : (run.error?.code ?? 'it could not run'));
}

// The files and the PowerShell command line of one Windows start.
// `hook`: PowerShell writes its own pid to `self` first (it may outlive
// this process; spawnDetachedAsync stops it by that pid at its time limit).
function prepareLaunch(command, args, { env = process.env, cwd, logFile = null, label = null, powershell = null, constrained = false, wmi = true, wmiDecoy = false, wmiSlow = false, psSlowMs = 0, wmiReusedPid = null }, { hook = false } = {}) {
  const nonce = randomBytes(8).toString('hex');
  const started = path.join(os.tmpdir(), `quotemem-launch-${nonce}.started`);
  const claim = path.join(os.tmpdir(), `quotemem-launch-${nonce}.claim`);
  const pidFile = path.join(os.tmpdir(), `quotemem-launch-${nonce}.pid`);
  const self = hook ? path.join(os.tmpdir(), `quotemem-launch-${nonce}.ps`) : null;
  return {
    started,
    claim,
    pidFile,
    self,
    env: windowsLaunch(command, args, { env, cwd, logFile, label, started, claim, pidFile, self, wmi, wmiDecoy, wmiSlow, psSlowMs, wmiReusedPid }),
    shell: powershell ?? powershellPath(env),
    argv: ['-NoProfile', '-NonInteractive', '-Command', (constrained ? CONSTRAINED : '') + LAUNCH_SCRIPT],
  };
}

// The hidden cmd that starts a hook's PowerShell (see the top of this file).
// cmd reads PowerShell's command line from a variable it expands after it
// has looked for "&", "|" and "<" (`/v:on`, `!name!`), so none in the
// script is cmd's. The script holds no double quote.
function cmdLaunch(launch, env) {
  const cmdExe = path.join(windowsVar(env, 'SystemRoot') || 'C:\\Windows', 'System32', 'cmd.exe');
  const script = launch.argv.at(-1);
  if (/["!^%]/.test(script)) throw Object.assign(new Error('a launcher script that cmd cannot pass'), { code: 'EINVAL' });
  const line = `"${launch.shell}" ${launch.argv.slice(0, -1).join(' ')} "${script}"`;
  return {
    file: cmdExe,
    argv: ['/d', '/v:on', '/s', '/c', `"!${LAUNCH_VAR}_LINE!"`],
    options: { env: { ...launch.env, [`${LAUNCH_VAR}_LINE`]: line }, argv0: `"${cmdExe}"`, windowsHide: true, windowsVerbatimArguments: true, stdio: 'ignore' },
  };
}

// What a Windows start gave, once PowerShell is done: the pid (and which
// way it started), a start with no pid known, or, when nothing started, a
// direct start (`reason`: why PowerShell started nothing).
function finishLaunch(launch, command, args, { env = process.env, cwd, logFile = null, log = null, mark = null }, reason) {
  try {
    const pid = readPid(launch.pidFile);
    if (pid !== null) {
      // Which way it started: `wmi`, or `shell` when WMI refused or its process did not start.
      const via = readVia(launch.pidFile);
      log?.debug?.(`started a background process through ${via}, pid ${pid}`);
      // The cmd WMI started made the claim and runs the program, or no cmd
      // of WMI can still make it: no other start of it waits for it.
      if (via === 'wmi' || readLine(launch.pidFile, 2, 'held') === 'free') {
        removeLaunchFile(launch.claim, { directory: true });
      }
      return { pid, via, on: () => {} };
    }
    if (fs.existsSync(launch.started)) return { pid: null, started: true, on: () => {} };
    // Another start holds the claim (a PowerShell stopped at its time limit
    // that asked WMI, or one that still runs): that one runs the program.
    if (!takeClaim(launch.claim)) return { pid: null, started: true, on: () => {} };
    return startDirectly(command, args, { env, cwd, logFile, log, mark, reason });
  } finally {
    removeLaunchFile(launch.pidFile);
    removeLaunchFile(launch.started);
    if (launch.self) removeLaunchFile(launch.self);
  }
}

const pending = new Set();

/**
 * spawnDetached that does not hold this process up: on Windows PowerShell
 * runs while this process goes on (a hook prints its answer meanwhile).
 * settleLaunches waits for every start still running, so that PowerShell
 * holds the inherited handles only while this process lives. A hook whose
 * time ends first exits anyway: its PowerShell, started by a cmd in Node's
 * job but not in it, finishes the start on its own.
 * QUOTEMEM_TEST_LAUNCH_HOLD (tests) names a file: a start waits while it is there.
 * @returns {Promise<{pid: number|null, on: Function, via?: string, started?: boolean, direct?: boolean}>}
 */
export function spawnDetachedAsync(command, args = [], options = {}) {
  const task = (async () => {
    const hold = (options.env ?? process.env).QUOTEMEM_TEST_LAUNCH_HOLD ?? process.env.QUOTEMEM_TEST_LAUNCH_HOLD;
    while (hold && fs.existsSync(hold)) await new Promise((resolve) => setTimeout(resolve, 10));
    if ((options.platform ?? process.platform) !== 'win32') return spawnDetached(command, args, options);
    const launch = prepareLaunch(command, args, options, { hook: true });
    const outcome = !fs.existsSync(launch.shell) ? { ran: false, why: 'ENOENT' } : await new Promise((resolve) => {
      const run = cmdLaunch(launch, options.env ?? process.env);
      const child = spawn(run.file, run.argv, run.options);
      // At its time limit PowerShell is stopped (its own pid), and its cmd.
      // PowerShell's pid is its own while its cmd runs: cmd holds it until
      // PowerShell has exited and cmd ends, and this process holds cmd's.
      // Whether cmd still runs is asked through this process's own handle
      // of it (kill with signal 0), not from its exit event, which comes
      // later than its exit.
      const timer = setTimeout(() => {
        const self = child.kill(0) ? readPid(launch.self) : null;
        if (self !== null) { try { process.kill(self); } catch { /* gone */ } }
        child.kill();
      }, HOOK_LAUNCH_TIMEOUT_MS);
      if (options.wait === false) {
        child.unref();
        timer.unref();
      }
      child.on('error', (error) => { clearTimeout(timer); resolve({ ran: false, why: error?.code ?? 'it could not run' }); });
      child.on('exit', (status) => { clearTimeout(timer); resolve({ ran: true, why: `it exited ${status}` }); });
    });
    // A PowerShell that never wrote its pid never asked for a start.
    const end = Date.now() + (outcome.ran && fs.existsSync(launch.self) ? LAUNCH_SETTLE_MS : 0);
    while (readPid(launch.pidFile) === null && !fs.existsSync(launch.started) && Date.now() < end) await new Promise((resolve) => setTimeout(resolve, 25));
    return finishLaunch(launch, command, args, options, outcome.why);
  })();
  if (options.wait === false) return task;
  pending.add(task);
  task.then(() => pending.delete(task), () => pending.delete(task));
  return task;
}

/**
 * Wait, at most `ms`, for the starts spawnDetachedAsync has under way (before
 * this process exits), and for those asked for while it waits: a start that
 * is done may ask for another (DiskQueue.startFlusher tries a flusher start
 * again then), which is waited for too, within the same time.
 */
export async function settleLaunches(ms) {
  const end = Date.now() + Math.max(0, ms);
  while (pending.size > 0) {
    const left = end - Date.now();
    if (left <= 0) return;
    let timer;
    await Promise.race([Promise.allSettled([...pending]), new Promise((resolve) => { timer = setTimeout(resolve, left); })]);
    clearTimeout(timer);
    // What a settled start runs once it is done (a start it asks for) runs first.
    await new Promise((resolve) => { setImmediate(resolve); });
  }
}

/**
 * Whether PowerShell starts background processes here (Windows), for
 * `quotemem doctor`: its language mode, or why it cannot run.
 * @returns {{ok: boolean, detail: string}|null} null off Windows.
 */
export function launcherCheck({ env = process.env, platform = process.platform, powershell = null } = {}) {
  if (platform !== 'win32') return null;
  const run = spawnSync(powershell ?? powershellPath(env), ['-NoProfile', '-NonInteractive', '-Command', '$ExecutionContext.SessionState.LanguageMode'], { env: powershellEnv(env), encoding: 'utf8', windowsHide: true, timeout: LAUNCH_TIMEOUT_MS, stdio: ['ignore', 'pipe', 'pipe'] });
  const mode = String(run.stdout ?? '').trim();
  if (run.error || run.status !== 0 || !mode) return { ok: false, detail: run.error?.code ?? `exit ${run.status}` };
  return { ok: true, detail: mode };
}

/**
 * When this process started (ms since the epoch). A host counts a hook's
 * time limit from the hook's start, and on a loaded computer starting Node
 * and loading the modules can take a good part of a second, so a hook
 * counts its budget from here. Date.now() when the start cannot be told.
 */
export function processStartedAt() {
  const now = Date.now();
  const origin = Number(globalThis.performance?.timeOrigin);
  return Number.isFinite(origin) && origin <= now && now - origin < 60_000 ? origin : now;
}

let endsAt = Infinity;

/**
 * Note when this process has to have ended (ms since the epoch): a hook's own limit, inside
 * its host's. None of its timers runs during a wait that blocks it, so such a wait asks
 * timeLeft() how long it may take.
 */
export function endBy(at) {
  endsAt = at;
}

/** The ms left until the time endBy noted, 0 once it has passed; Infinity without one. */
export function timeLeft() {
  return Math.max(0, endsAt - Date.now());
}

// A file from another host cannot be checked by pid; it counts as abandoned
// only once it has not been written for this long (longer than any retry wait).
const FOREIGN_STALE_MS = 3 * 3_600_000;
const BOOT_SLACK_MS = 120_000;

// The estimated boot date moves with the wall clock. A boot identifier does not.
let session;
function bootSession() {
  if (session !== undefined) return session;
  session = null;
  try {
    let id;
    if (process.platform === 'linux') {
      id = fs.readFileSync('/proc/sys/kernel/random/boot_id', 'utf8');
    } else if (process.platform === 'darwin') {
      id = spawnSync('/usr/sbin/sysctl', ['-n', 'kern.bootsessionuuid'], {
        encoding: 'utf8', timeout: 1000, stdio: ['ignore', 'pipe', 'ignore'],
      }).stdout;
    }
    if (id && /^[0-9a-f-]{36}$/i.test(id.trim())) {
      session = createHash('sha256').update(id.trim()).digest('hex').slice(0, 24);
    }
  } catch { /* The process can still check a recorded boot date. */ }
  return session;
}

export function bootTime() {
  return Date.now() - os.uptime() * 1000;
}

export function hostName() {
  try {
    return os.hostname();
  } catch {
    return '';
  }
}

export function alive(pid) {
  if (pid === process.pid) return true;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error?.code === 'EPERM';
  }
}

// Linux: when a process started, in clock ticks since boot (/proc/<pid>/stat,
// field 22). It stays the same while the process lives, whatever the clock
// does, and a later process with the same pid has another. Null when it
// cannot be read (not Linux, no such process).
function linuxStartTicks(pid) {
  if (process.platform !== 'linux') return null;
  try {
    const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf8');
    const ticks = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]);
    return Number.isSafeInteger(ticks) && ticks >= 0 ? ticks : null;
  } catch {
    return null;
  }
}

/**
 * What tells the process with `pid` from a later one that gets the same pid
 * (Windows soon gives a pid again): `since`, a time no earlier than its
 * start (this process's own start, or now for a process it has started),
 * Linux `ticks` and macOS `started` record the start time as the OS reports it.
 * @returns {{since: number, ticks?: number, started?: number}}
 */
export function processIdentity(pid = process.pid) {
  const now = Date.now();
  const origin = Math.ceil(Number(globalThis.performance?.timeOrigin));
  const since = pid === process.pid && Number.isFinite(origin) && origin <= now ? origin : now;
  const ticks = linuxStartTicks(pid);
  if (ticks !== null) return { since, ticks };
  const started = process.platform === 'darwin' ? processStartOnMac(pid) : null;
  return started === null ? { since } : { since, started };
}

// macOS and the BSDs: when the process with `pid` started (ms since the
// epoch, whole seconds), as ps tells in UTC; null when it cannot be told.
const PS_START = /^[A-Z][a-z]{2} ([A-Z][a-z]{2}) +(\d{1,2}) (\d{2}):(\d{2}):(\d{2}) (\d{4})$/;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function psStartedAt(pid) {
  if (process.platform === 'linux' || process.platform === 'win32') return null;
  try {
    const run = spawnSync('ps', ['-o', 'lstart=', '-p', String(pid)], {
      env: { PATH: process.env.PATH || '/bin:/usr/bin', LC_ALL: 'C', TZ: 'UTC0' }, encoding: 'utf8', timeout: 2000, stdio: ['ignore', 'pipe', 'ignore'],
    });
    const match = PS_START.exec(String(run.stdout ?? '').trim());
    const month = match ? MONTHS.indexOf(match[1]) : -1;
    if (run.status !== 0 || month < 0) return null;
    return Date.UTC(Number(match[6]), month, Number(match[2]), Number(match[3]), Number(match[4]), Number(match[5]));
  } catch {
    return null;
  }
}

let ownMacStart;
function processStartOnMac(pid) {
  if (pid !== process.pid) return psStartedAt(pid);
  ownMacStart ??= psStartedAt(pid);
  return ownMacStart;
}

// A process that started this long after an address record was written is
// not its writer: the margin covers a clock set back or forward between the
// two (ps counts start times from the boot time, which moves with the clock).
const RECORD_START_SLACK_MS = 60_000;

/**
 * Whether the live process with `pid` is not the service that wrote its
 * address record (service.json, which the service writes in Python: its
 * `boot_ms`, `start_ticks` and `started_at_ms`): the record is from an
 * earlier boot, or a later process got its pid: on Linux its start ticks
 * differ; on macOS and the BSDs it started after the record was written. On
 * Windows this checks the boot time and autostart.mjs checks the listener's
 * proof. False when it cannot be told.
 */
export function recordOutlived(record, pid) {
  if (Number.isFinite(record?.boot_ms) && Math.abs(record.boot_ms - bootTime()) > BOOT_SLACK_MS) return true;
  if (pid === process.pid) return false;
  if (Number.isSafeInteger(record?.start_ticks)) {
    const ticks = linuxStartTicks(pid);
    if (ticks !== null) return ticks !== record.start_ticks;
  }
  if (Number.isFinite(record?.started_at_ms)) {
    const started = psStartedAt(pid);
    return started !== null && started > record.started_at_ms + RECORD_START_SLACK_MS;
  }
  return false;
}

/** The owner record a shared file carries: host, boot time, pid and the pid's identity. */
export function ownerRecord(extra = {}) {
  return {
    host: hostName(), boot: bootTime(), bootSession: bootSession(),
    pid: process.pid, ...processIdentity(), ...extra,
  };
}

// Date.now() records the spawn in whole milliseconds. WMI's separate clock
// can put CreationDate just after it. Use the same cutoff for locks and stop.
export const windowsStartLimit = (since) => since + 1000;

// Windows: WMI can prove the recorded owner gone by its start time or
// because the PID is free. An inconclusive read leaves the owner alone.
// A PowerShell start costs a few tenths of a second, so only
// an owner that has not written its file for a while is asked about
// (ownerGone's `quietMs`), and an answer is kept per owner (its pid and
// `since`) only when it shows the owner gone. A live owner can exit and
// Windows can immediately assign its pid to another process.
const START_SCRIPT = "$p = Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId=' + [int]$env:QUOTEMEM_START_PID) -OperationTimeoutSec 3 -ErrorAction Stop; if ($p) { Get-Date -Date $p.CreationDate -Format 'yyyy-MM-ddTHH:mm:ss.fffzzz' } else { 'gone' }";
const START_MEMO_MS = 30_000;
const OWN_SLACK_MS = 10_000;
const startMemo = new Map();

export function windowsOwnerGone(pid, since, query = spawnSync) {
  const key = `${pid}@${since}`;
  const known = startMemo.get(key);
  if (known !== undefined && Date.now() - known < START_MEMO_MS) return true;
  let started = null;
  try {
    const run = query(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', START_SCRIPT], {
      env: { ...powershellEnv(), QUOTEMEM_START_PID: String(pid) }, encoding: 'utf8', windowsHide: true, timeout: 5000, stdio: ['ignore', 'pipe', 'ignore'],
    });
    const line = String(run.stdout ?? '').trim().split(/\r?\n/).at(-1)?.trim() ?? '';
    if (run.status === 0 && line === 'gone') started = Infinity;
    else if (run.status === 0 && Number.isFinite(Date.parse(line))) started = Date.parse(line);
  } catch {
    started = null;
  }
  const now = Date.now();
  for (const [other, at] of startMemo) if (now - at >= START_MEMO_MS) startMemo.delete(other);
  const gone = started !== null && started > windowsStartLimit(since);
  if (gone) startMemo.set(key, now);
  return gone;
}

// Whether the live process with `pid` is a later one than the owner `data`
// records: on Linux its start ticks differ, macOS compares the start time,
// and Windows checks the start time after the file has been quiet long enough.
function pidReused(data, pid, mtimeMs, quietMs) {
  if (process.platform === 'linux' && Number.isSafeInteger(data?.ticks)) {
    const ticks = linuxStartTicks(pid);
    return ticks !== null && ticks !== data.ticks;
  }
  if (process.platform === 'darwin' && Number.isFinite(data?.started)) {
    const started = processStartOnMac(pid);
    return started !== null && started !== data.started;
  }
  // This process's own pid, in a file written well before it started (a
  // lock handed to it was written just after its start, while it loaded).
  if (pid === process.pid) return Number.isFinite(data?.since) && processIdentity().since > data.since + OWN_SLACK_MS;
  if (process.platform === 'win32' && Number.isFinite(data?.since) && Number.isFinite(quietMs)) {
    // A file's time is finer than this clock, so a file just written can look newer than now.
    const quiet = Math.max(0, Date.now() - mtimeMs);
    return quiet >= quietMs && windowsOwnerGone(pid, data.since);
  }
  return false;
}

/**
 * Whether the process that wrote a shared file is gone. A file records its
 * host, boot time, pid and the pid's identity (processIdentity). On this
 * host and boot, the pid is checked, and a live pid that a later process got
 * counts as gone: on Linux always (its start ticks), on Windows once the
 * file has not been written for `quietMs` (its start time, which takes a
 * PowerShell start to read; null: never asked). A file from an earlier boot
 * is dead whatever its pid; a file from another host (a shared home folder)
 * is dead once it has not been written for hours. With `ignoreHost`, the
 * host name is not compared (it changes with the network on macOS): the
 * boot time and pid decide alone.
 * @param {{ignoreHost?: boolean, quietMs?: number|null}} options
 */
export function ownerGone(data, pid, mtimeMs, { ignoreHost = false, quietMs = null } = {}) {
  if (!ignoreHost && typeof data?.host === 'string' && data.host !== hostName()) {
    return Date.now() - mtimeMs > FOREIGN_STALE_MS;
  }
  const current = data?.bootSession && bootSession();
  if (current) {
    if (current !== data.bootSession) return true;
  } else if (Number.isFinite(data?.boot) && Math.abs(data.boot - bootTime()) > BOOT_SLACK_MS) {
    return true;
  }
  if (!alive(pid)) return true;
  return pidReused(data, pid, mtimeMs, quietMs);
}

/**
 * The home folder: the one function every part of QuoteMem uses, the same
 * one the service finds (Python's Path.home()). On Windows USERPROFILE, then
 * HOMEDRIVE+HOMEPATH (an MSYS or Git Bash HOME is not it); elsewhere HOME;
 * then the operating system's own.
 */
export function homeDir(env = process.env, platform = process.platform) {
  if (platform === 'win32') {
    return env?.USERPROFILE || (env?.HOMEDRIVE && env?.HOMEPATH ? `${env.HOMEDRIVE}${env.HOMEPATH}` : '') || os.homedir();
  }
  return env?.HOME || os.homedir();
}

// Two people signed in at once on one computer (fast user switching, RDP, a
// shared host) share the default port: the second one's plugins reach the
// first one's service, which refuses their token. A port of this user's
// own, the same in every tool: 20000-25999, from the user name and home.
const USER_PORT_BASE = 20000;
const USER_PORT_COUNT = 6000;

/** This OS user's own port for the local service (userPort), for a second user of the computer. */
export function userPort(env = process.env) {
  let name = '';
  try { name = os.userInfo().username; } catch { name = env.USER || env.USERNAME || ''; }
  const seed = `${name}\n${homeDir(env)}`;
  let hash = 2166136261;
  for (const ch of seed) {
    hash ^= ch.codePointAt(0);
    hash = Math.imul(hash, 16777619) >>> 0;
  }
  return USER_PORT_BASE + (hash % USER_PORT_COUNT);
}

// Windows: a PowerShell script that prints, for each process listening on
// `port` at `address` or a wildcard, "1" or "0" (its SID is this process's
// user's), a tab and its Domain\User, or "?" when its owner cannot be read.
// The pids come from Get-NetTCPConnection, else from netstat (the CIM
// provider lists nothing on some machines); the SID, not a name rebuilt from
// USERDOMAIN, which differs under a reduced environment and for domain accounts.
function windowsOwnerScript(port, address) {
  const want = `@('${address}', '0.0.0.0', '::')`;
  return `$me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value; $want = ${want}; `
    + `$ids = @(Get-NetTCPConnection -LocalPort ${Number(port)} -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -in $want } | ForEach-Object { $_.OwningProcess }); `
    + `if ($ids.Count -eq 0) { $ids = @(@(netstat -ano -p TCP) + @(netstat -ano -p TCPv6) | ForEach-Object { $f = -split $_; if ($f.Count -ge 5 -and $f[0] -eq 'TCP' -and $f[3] -eq 'LISTENING') { $i = $f[1].LastIndexOf(':'); if ([int]$f[1].Substring($i + 1) -eq ${Number(port)} -and $f[1].Substring(0, $i).Trim('[', ']') -in $want) { [int]$f[4] } } }) }; `
    + `$ids | Select-Object -Unique | ForEach-Object { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_); $o = $null; $s = $null; if ($p) { $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner; $s = Invoke-CimMethod -InputObject $p -MethodName GetOwnerSid }; if ($o -and $o.User) { $(if ($s -and $s.Sid -eq $me) { '1' } else { '0' }) + [char]9 + $o.Domain + '\\' + $o.User } else { '?' } }`;
}

/**
 * The OS user that listens on a local TCP port, when it can be told: Linux
 * reads /proc/net/tcp; macOS asks lsof; Windows asks PowerShell for the
 * listening process and its owner. For `quotemem doctor`.
 * @returns {{mine: boolean, owner: string}|null}
 */
export function portOwner(port, { platform = process.platform } = {}) {
  try {
    if (platform === 'linux') {
      const hex = Number(port).toString(16).toUpperCase().padStart(4, '0');
      for (const table of ['/proc/net/tcp', '/proc/net/tcp6']) {
        let text = '';
        try { text = fs.readFileSync(table, 'utf8'); } catch { continue; }
        for (const line of text.split('\n').slice(1)) {
          const parts = line.trim().split(/\s+/);
          // local_address ends in :PORT; state 0A is LISTEN; uid is the 8th field.
          if (parts.length > 7 && parts[1]?.endsWith(`:${hex}`) && parts[3] === '0A') {
            const uid = Number(parts[7]);
            return { mine: uid === process.getuid?.(), owner: `uid ${uid}` };
          }
        }
      }
      return null;
    }
    if (platform === 'darwin') {
      const out = spawnSync('lsof', ['-nP', `-iTCP:${Number(port)}`, '-sTCP:LISTEN', '-Fu'], { encoding: 'utf8', timeout: 5000 });
      const uid = /^u(\d+)$/m.exec(String(out.stdout ?? ''))?.[1];
      return uid === undefined ? null : { mine: Number(uid) === process.getuid?.(), owner: `uid ${uid}` };
    }
    if (platform === 'win32') {
      const out = spawnSync(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', windowsOwnerScript(port, '127.0.0.1')], { env: powershellEnv(), encoding: 'utf8', windowsHide: true, timeout: 10_000 });
      const line = String(out.stdout ?? '').split(/\r?\n/).map((text) => text.trim()).find(Boolean);
      if (!line || line === '?') return null;
      return { mine: line.startsWith('1\t'), owner: line.slice(2) };
    }
  } catch {
    // unknown
  }
  return null;
}

// The /proc/net hex form of an address (Linux): IPv4 as 4 little-endian
// bytes, IPv6 as four 32-bit little-endian words.
function procHex(address) {
  if (/^\d+\.\d+\.\d+\.\d+$/.test(address)) {
    return address.split('.').map((part) => Number(part).toString(16).toUpperCase().padStart(2, '0')).reverse().join('');
  }
  const halves = address.split('::');
  const head = halves[0] ? halves[0].split(':') : [];
  const tail = halves.length > 1 && halves[1] ? halves[1].split(':') : [];
  const groups = [...head, ...Array(8 - head.length - tail.length).fill('0'), ...tail].map((g) => g.padStart(4, '0'));
  const bytes = groups.join('').match(/../g);
  let out = '';
  for (let i = 0; i < 16; i += 4) out += bytes.slice(i, i + 4).reverse().join('');
  return out.toUpperCase();
}

const ANY_V4 = '00000000';
const ANY_V6 = '0'.repeat(32);

/**
 * The owners of the sockets listening on `port` that a connection to
 * `address` (an IP address) may reach: that address, or a wildcard. Every
 * one must be this user's for `mine`; another owner is named. Null when none
 * is seen or the owners cannot be read (macOS lists only the caller's own
 * sockets to a user without administrator rights; Windows does not name
 * another user's process to one). Asynchronous, and bounded by `timeoutMs`
 * and `signal`: lsof (macOS) and PowerShell (Windows) can take seconds, so
 * only `quotemem doctor` and `status` ask (listener.mjs describeRefusal).
 * @returns {Promise<{mine: boolean, owner: string}|null>}
 */
export async function portOwnerAsync(port, address, { platform = process.platform, timeoutMs = 3000, signal } = {}) {
  try {
    if (platform === 'linux') {
      const v4 = /^\d+\.\d+\.\d+\.\d+$/.test(address);
      const wanted = new Set(v4
        ? [procHex(address), ANY_V4, `0000000000000000FFFF0000${procHex(address)}`, ANY_V6]
        : [procHex(address), ANY_V6]);
      const uids = [];
      for (const table of ['/proc/net/tcp', '/proc/net/tcp6']) {
        let text = '';
        try { text = fs.readFileSync(table, 'utf8'); } catch { continue; }
        for (const line of text.split('\n').slice(1)) {
          const parts = line.trim().split(/\s+/);
          if (parts.length <= 7 || parts[3] !== '0A') continue;
          const [hex, portHex] = parts[1].split(':');
          if (Number.parseInt(portHex, 16) === Number(port) && wanted.has(hex.toUpperCase())) uids.push(Number(parts[7]));
        }
      }
      return ownersVerdict(uids.map((uid) => ({ mine: uid === process.getuid?.(), owner: `uid ${uid}` })));
    }
    if (platform === 'darwin') {
      const at = address.includes(':') ? `[${address}]` : address;
      const out = await runBounded('lsof', ['-nP', `-iTCP@${at}:${Number(port)}`, '-sTCP:LISTEN', '-Fu'], { timeoutMs, signal });
      const uids = [...String(out ?? '').matchAll(/^u(\d+)$/gm)].map((m) => Number(m[1]));
      return ownersVerdict(uids.map((uid) => ({ mine: uid === process.getuid?.(), owner: `uid ${uid}` })));
    }
    if (platform === 'win32') {
      const script = windowsOwnerScript(port, address);
      const out = await runBounded(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', script], { env: powershellEnv(), timeoutMs, signal });
      const names = String(out ?? '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
      if (names.length === 0 || names.includes('?')) return null;
      return ownersVerdict(names.map((name) => ({ mine: name.startsWith('1\t'), owner: name.slice(2) })));
    }
  } catch {
    // unknown
  }
  return null;
}

// All seen owners together: null when none, else the first that is not this user's, else this user's.
function ownersVerdict(owners) {
  if (owners.length === 0) return null;
  return owners.find((owner) => !owner.mine) ?? owners[0];
}

// A program's stdout, or null when it fails, outlasts `timeoutMs` or `signal`
// aborts. The time limit holds even when a child of the program (netstat
// under PowerShell) keeps its output open after it is stopped.
function runBounded(command, args, { env = process.env, timeoutMs, signal }) {
  return new Promise((resolve) => {
    if (signal?.aborted) {
      resolve(null);
      return;
    }
    let child;
    let timer;
    let out = '';
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      signal?.removeEventListener('abort', stop);
      child?.stdout?.destroy();
      resolve(value);
    };
    function stop() {
      try { child?.kill(); } catch { /* already gone */ }
      finish(null);
    }
    try {
      child = spawn(command, args, { env, stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true });
    } catch {
      finish(null);
      return;
    }
    timer = setTimeout(stop, Math.max(1, timeoutMs));
    signal?.addEventListener('abort', stop, { once: true });
    child.stdout.on('data', (d) => { if (out.length < 65_536) out += d; });
    child.stdout.on('error', () => {});
    child.on('error', () => finish(null));
    child.on('close', (code, killed) => finish(killed ? null : out));
  });
}
