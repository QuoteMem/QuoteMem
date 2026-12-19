// The local memory service, started on demand.
//
// QuoteMem runs on the user's own computer: `quotemem serve` (the Python
// package `quotemem`, run through uvx) listens on 127.0.0.1:28765, and every
// agent's plugin talks to it. After a one-time `npx quotemem setup`, which
// writes the model settings to ~/.quotemem/service.env, no one starts the
// service by hand: the first plugin call that finds nothing listening starts
// it in the background, and later calls find it.
//
//   ~/.quotemem/service.env   the service's settings (mode 0600; keys stay here)
//   ~/.quotemem/service.lock  the one started instance: pid, start time, URL
//   ~/.quotemem/service.log   its output (the previous start's in service.log.1)
//   ~/.quotemem/service.lock.replacing  the older instance last replaced (replaceOlder)
//   <data-dir>/service.json   where the running service listens (it writes it)
//
// Where the plugins look for the service (serviceUrl), unless QUOTEMEM_URL
// says: the address <data-dir>/service.json records while its service runs,
// else the running instance service.lock records (a service of an earlier
// release writes no service.json), else DEFAULT_URL. Only an address on
// DEFAULT_PORT or EARLIER_DEFAULT_PORT is followed: what the plugins keep for
// a service (queued memories and forgets, capture.mjs ownerKey) is kept by
// its address, and these two name one owner. A service elsewhere needs
// QUOTEMEM_URL, so its owner stays the same while it runs and while it does not.
// QUOTEMEM_URL on the earlier default address (http://127.0.0.1:8765) names
// the service on this computer, as it did when that was the default: it
// follows the running service the same way (setAddress).
//
// Rules:
// - Only a loopback service URL is ever started (QUOTEMEM_URL unset, or
//   localhost, 127.0.0.1 or [::1]), and only when ~/.quotemem/service.env
//   has a chat provider key and QUOTEMEM_AUTOSTART is not off.
// - Exactly one instance across every tool and process: the starter takes
//   service.lock exclusively; the lock file is created whole. A lock whose
//   process is gone is stale; one whose process is no longer the service (a
//   reused pid) is stale too.
// - Nothing waits for the start: the call that triggered it goes on without
//   memory (recall is skipped, captures stay queued), and later calls find
//   the service once it answers.
// - The service keeps running after the tools exit: every tool shares it.
//   `quotemem stop` stops it; QUOTEMEM_AUTOSTART=0 turns starting off.
//
// The token is never read into a log or a command line. When none is
// configured, the plugins use the service's own: `<data-dir>/token`, which
// the service creates on its first start.
//
// What runs the service (serviceLauncher): the desktop app's own Python when
// this package runs from the app (it unpacks the npm package into
// `<app folder>/app`, beside `python/`, `node/` and `bundle.json`); else the
// app's Python that ~/.quotemem/runtime.json records, when it is of this
// release (a plugin installed through npx on the same computer then starts
// the same service); else uvx.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Worker } from 'node:worker_threads';

import { lifecycleGate, paused, resumeAfterInstall, resumeLifecycle } from './lifecycle.mjs';
import { lockOwned, readJson, releaseLock, tryLock, writeFileAtomic } from './lock.mjs';
import { DIRECT_START_FILE, alive, bootTime, homeDir, hostName, ownerGone, powershellEnv, powershellPath, processIdentity, recordOutlived, spawnDetached, windowsStartLimit } from './proc.mjs';

/** The service release these plugins start; check_package.mjs keeps it equal to package.json. */
export const SERVICE_RELEASE = '0.6.2';
/** Where `quotemem serve` listens unless told otherwise (the service's DEFAULT_PORT). */
export const DEFAULT_PORT = 28765;
/** The service URL when nothing else names one. */
export const DEFAULT_URL = `http://127.0.0.1:${DEFAULT_PORT}`;
/** The default port of releases up to 0.3.5 (`quotemem doctor` and `install` name a setting on it). */
export const EARLIER_DEFAULT_PORT = 8765;
/** The address record a running service keeps in its data folder. */
export const RECORD_FILE = 'service.json';
const MAX_RECORD_BYTES = 4096;
const RECORD_PROOF_MS = 750;
const RECORD_NONCE = /^[a-f0-9]{32}$/;
// The only addresses a record may name: this computer's, over plain http.
const RECORDED_URL = /^http:\/\/(127\.0\.0\.1|\[::1\]):([1-9]\d{0,4})$/;
// The ports whose service the plugins follow without QUOTEMEM_URL (serviceUrl).
const FOLLOWED_PORTS = new Set([DEFAULT_PORT, EARLIER_DEFAULT_PORT]);
const EARLIER_DEFAULT_URL = new RegExp(`^http://(127\\.0\\.0\\.1|localhost|\\[::1\\]):${EARLIER_DEFAULT_PORT}/*$`, 'i');
const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]']);
// A first start downloads the service and its dependencies through uvx; a
// started process that has not answered for this long gets a warning.
export const STARTUP_GRACE_MS = 15 * 60_000;
// A start whose process died within this time is not repeated before it
// passes: a service that cannot start (bad settings) is not restarted by
// every hook.
export const RESTART_BACKOFF_MS = 60_000;
// The log is moved to service.log.1 at each start, and cut when it passes
// this size while the service runs (the service appends; a cut is safe).
export const LOG_MAX_BYTES = 4 * 1024 * 1024;
const MAX_ENV_BYTES = 64 * 1024;
const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/;
const OFF = new Set(['0', 'off', 'false', 'no', 'none', 'disabled']);
// How long one process reuses its last answer (a retry loop asks again at once).
const MEMO_MS = 2000;
// Windows: how often a background check may ask whether a recorded pid that
// does not answer is still the service (reading a command line there is slow).
const WINDOWS_CHECK_EVERY_MS = 5 * 60_000;

/**
 * The home folder (homeDir in proc.mjs): the one the service finds too.
 */
export function homeOf(env = process.env, platform = process.platform) {
  return homeDir(env, platform);
}

/** The paths of the local service's files under ~/.quotemem. */
export function servicePaths(env = process.env) {
  return pathsIn(path.join(homeOf(env), '.quotemem'));
}

/** A deliberate start can lift a stop, but cannot reopen a retired copy. */
export function resumeService(env, runtime) {
  const { dir } = servicePaths(env);
  const handle = lifecycleGate(dir);
  if (!handle) return false;
  try {
    if (!resumeLifecycle(dir, runtime?.python)) return false;
    if (runtime) writeRuntimeRecord(runtime, env);
    return true;
  } finally {
    releaseLock(handle);
  }
}

function pathsIn(dir) {
  return {
    dir,
    envFile: path.join(dir, 'service.env'),
    lock: path.join(dir, 'service.lock'),
    log: path.join(dir, 'service.log'),
  };
}

// An http(s) URL whose authority every client reads the same way: a host
// name (letters, digits, ".", "-", "_", "~"), an IPv4 address or a bracketed
// IPv6 address, an optional port, then a path, a query, a fragment or
// nothing. Node's URL parser takes a backslash in the authority as a path
// separator and drops tabs and newlines, where Python's urlsplit and httpx
// keep them in the host: `http://127.0.0.1\.evil.example` is 127.0.0.1 here
// and another host to the service's own commands. A URL with such a
// character (a space, `%`, `@` and the like too) is refused, so no token is
// sent on this reading of it.
const PLAIN_HTTP_URL = /^https?:\/\/(\[[0-9a-f:.]+\]|[a-z0-9._~-]+)(?::\d{1,5})?(?:[/?#]|$)/i;

/**
 * Whether `text` is an http(s) URL with a plain authority (PLAIN_HTTP_URL)
 * whose host Node keeps as written, case aside. Node rewrites some hosts:
 * `127.0.0.1.`, `127.1`, `0x7f.0.0.1` and `2130706433` all become
 * 127.0.0.1, `[0:0:0:0:0:0:0:1]` becomes [::1]. Python connects to the host
 * as written (`127.0.0.1.` is a DNS name to it), so such a URL is refused
 * too: both sides then read the same host.
 */
export function plainHttpUrl(text) {
  const value = String(text ?? '');
  const match = PLAIN_HTTP_URL.exec(value);
  if (!match) return false;
  try {
    return new URL(value).hostname === match[1].toLowerCase();
  } catch {
    return false;
  }
}

/** Whether a service URL points at this computer (a URL with an authority that is not plain never does). */
export function isLoopbackUrl(url) {
  try {
    return plainHttpUrl(url) && LOOPBACK.has(new URL(url).hostname);
  } catch {
    return false;
  }
}

/**
 * Parse `NAME=value` lines (`export `, comments, blank lines and one pair of
 * surrounding quotes allowed). Any variable name is taken: the service also
 * reads provider and proxy variables.
 */
export function parseServiceEnv(text) {
  const out = {};
  for (const raw of String(text ?? '').split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const match = /^(?:export\s+)?([^=\s]+)\s*=\s*(.*)$/.exec(line);
    if (!match || !NAME.test(match[1])) continue;
    let value = match[2].trim();
    if (value.length >= 2 && (value[0] === '"' || value[0] === "'") && value.at(-1) === value[0]) value = value.slice(1, -1);
    out[match[1]] = value;
  }
  return out;
}

/** The service settings in ~/.quotemem/service.env, or null when there is none. */
export function readServiceEnv(env = process.env) {
  return readEnvFile(servicePaths(env).envFile);
}

/** Whether the saved settings have a key for the chat provider. */
export function serviceConfigured(values) {
  return Boolean(values?.QUOTEMEM_CHAT_API_KEY?.trim()
    || (values?.QUOTEMEM_CHAT_PROVIDER?.trim().toLowerCase() !== 'custom'
      && values?.DASHSCOPE_API_KEY?.trim()));
}

/** The NAME=value pairs of an env file, or null when it is missing, not a file or too large. */
export function readEnvFile(file) {
  try {
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size > MAX_ENV_BYTES) return null;
    return parseServiceEnv(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
}

// What the started service takes from the starting tool's environment: only
// what finds programs, files, the network and the locale. Everything that
// gives the service its identity (token, data folder, model settings and
// their OPENAI_* / DASHSCOPE_* fallbacks) comes from service.env alone, so
// the service is the same whichever tool (a GUI app, a shell) starts it.
// The desktop session's variables let the service show its tray icon on
// Linux (DISPLAY or WAYLAND_DISPLAY, and what a tray needs to reach them).
export const DESKTOP_NAMES = Object.freeze([
  'DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP',
]);
const BASE_NAMES = new Set([
  'PATH', 'HOME', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'USER', 'USERNAME', 'LOGNAME', 'SHELL',
  'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'PATHEXT', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
  'TEMP', 'TMP', 'TMPDIR', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'LANG', 'LANGUAGE', 'TZ',
  'SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE',
  ...DESKTOP_NAMES,
]);
const BASE_PATTERN = /^(?:LC_[A-Z]+|UV_[A-Z0-9_]+|(?:HTTP|HTTPS|ALL|NO)_PROXY)$/;

function baseName(name) {
  const upper = name.toUpperCase();
  return BASE_NAMES.has(upper) || BASE_PATTERN.test(upper);
}

/**
 * The environment the service runs with: the base variables of this one
 * (paths, locale, proxies, uv's own, the desktop session), overlaid with
 * service.env.
 */
export function serviceEnvironment(env = process.env, serviceEnv = readServiceEnv(env)) {
  const out = {};
  for (const [name, value] of Object.entries(env)) if (typeof value === 'string' && baseName(name)) out[name] = value;
  // A display forwarded over SSH (host:10.0) is not this computer's desktop: the
  // service would show its icon on the SSH client's screen and hold the session open.
  const ssh = Boolean(env.SSH_CONNECTION || env.SSH_TTY);
  if (ssh && typeof out.DISPLAY === 'string' && !out.DISPLAY.trim().startsWith(':')) delete out.DISPLAY;
  Object.assign(out, serviceEnv ?? {});
  // An empty token is unset.
  for (const name of ['QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET']) if (out[name] === '') delete out[name];
  return out;
}

/**
 * The environment a plugin starts the service with: serviceEnvironment, and
 * the user the plugin stores under (`userId`, resolveSettings) as
 * QUOTEMEM_USER_ID unless service.env sets one. The service's default user,
 * which the memory console opens on, is then the agents' user even when the
 * plugin took it from its own environment or ~/.quotemem/env, which the
 * service does not read.
 */
export function startEnvironment(env = process.env, serviceEnv = readServiceEnv(env), userId = null) {
  const out = serviceEnvironment(env, serviceEnv);
  if (typeof userId === 'string' && userId !== '' && !out.QUOTEMEM_USER_ID) out.QUOTEMEM_USER_ID = userId;
  return out;
}

/**
 * The service's data folder, as the service resolves it from its environment:
 * QUOTEMEM_DATA_DIR (`~` expanded), else $XDG_DATA_HOME/quotemem, else
 * ~/.local/share/quotemem. A relative path is taken from `cwd`, the folder
 * the service runs in (~/.quotemem when a plugin starts it).
 */
export function dataDirOf(env, cwd = process.cwd()) {
  const configured = String(env.QUOTEMEM_DATA_DIR ?? '').trim();
  if (configured) return path.resolve(cwd, configured.replace(/^~(?=$|[\\/])/, homeOf(env)));
  const base = String(env.XDG_DATA_HOME ?? '').trim();
  return path.join(base ? path.resolve(cwd, base) : path.join(homeOf(env), '.local', 'share'), 'quotemem');
}

/**
 * What the plugins know about a service on this computer, or null when the
 * URL is not a loopback one. JSON-safe (a background flusher gets a copy).
 * @returns {{dir: string, envFile: string, dataDir: string, configured: boolean,
 *   enabled: boolean, autostart: boolean, host: string, port: number} | null}
 *   `configured`: service.env has a provider key; `enabled`: QUOTEMEM_AUTOSTART is not
 *   off; `autostart`: both, so it may be started.
 */
export function localService(env, url) {
  if (!url || !isLoopbackUrl(url)) return null;
  const parsed = new URL(url);
  const paths = servicePaths(env);
  const serviceEnv = readServiceEnv(env);
  const configured = serviceConfigured(serviceEnv);
  const enabled = !OFF.has(String(env.QUOTEMEM_AUTOSTART ?? '').trim().toLowerCase());
  return {
    dir: paths.dir,
    envFile: paths.envFile,
    dataDir: dataDirOf(serviceEnvironment(env, serviceEnv), paths.dir),
    configured,
    enabled,
    autostart: enabled && configured,
    host: parsed.hostname.replace(/^\[|\]$/g, ''),
    port: Number(parsed.port || (parsed.protocol === 'https:' ? 443 : 80)),
  };
}

/**
 * The data folder of the service the plugins start (service.env's settings,
 * as localService reads it), whatever URL a tool uses.
 */
export function serviceDataDir(env = process.env) {
  const paths = servicePaths(env);
  return dataDirOf(serviceEnvironment(env, readServiceEnv(env)), paths.dir);
}

/**
 * The URL the running service recorded in `<data-dir>/service.json`, or
 * null. Taken only from a regular file (not a link) of at most 4 KiB that,
 * on POSIX, this user owns and no other user can read or write, naming an
 * http URL on 127.0.0.1 or [::1] with a port. On POSIX the process that
 * wrote it still runs (proc.mjs recordOutlived). On Windows the listener
 * proves it holds the record's nonce.
 * @returns {{url: string, pid: number, release: string|null, file: string}|null}
 */
export function recordedAddress(env = process.env, dataDir = serviceDataDir(env), ports = null) {
  const file = path.join(dataDir, RECORD_FILE);
  let record;
  try {
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.size > MAX_RECORD_BYTES) return null;
    if (process.platform !== 'win32' && ((stat.mode & 0o077) !== 0 || (typeof process.getuid === 'function' && stat.uid !== process.getuid()))) return null;
    record = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
  const url = typeof record?.url === 'string' ? record.url : '';
  const match = RECORDED_URL.exec(url);
  const port = match ? Number(match[2]) : 0;
  if (!match || match[0] !== url || port > 65535 || (ports && !ports.has(port))) return null;
  if (!Number.isInteger(record.pid) || record.pid <= 0) return null;
  const windows = process.platform === 'win32';
  if ((!windows && !ownProcess(record.pid)) || recordOutlived(record, record.pid)) return null;
  if (windows && !recordProof(url, record.nonce)) return null;
  return { url, pid: record.pid, release: typeof record.release === 'string' ? record.release : null, file };
}

// A worker performs the Windows loopback probe while the synchronous settings
// lookup waits up to RECORD_PROOF_MS, including the worker's startup.
function recordProof(url, nonce) {
  if (typeof nonce !== 'string' || nonce.length !== 32 || !RECORD_NONCE.test(nonce)) return false;
  const result = new Int32Array(new SharedArrayBuffer(4));
  try {
    const worker = new Worker(new URL('./record-proof.mjs', import.meta.url), {
      workerData: { url, nonce, result },
      execArgv: [],
    });
    worker.on('error', () => {});
    worker.unref();
    if (Atomics.wait(result, 0, 0, RECORD_PROOF_MS) !== 'timed-out') return Atomics.load(result, 0) === 1;
    void worker.terminate();
  } catch {
    // A probe that cannot start leaves the address unverified.
  }
  return false;
}

// POSIX: whether a process with this pid runs that this user may signal.
function ownProcess(pid) {
  if (pid === process.pid) return true;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

/**
 * Whether a URL is the default address of releases up to 0.3.5: plain http
 * on this computer (127.0.0.1, localhost or [::1]) at EARLIER_DEFAULT_PORT,
 * with no path, query or credentials.
 */
export function isEarlierDefaultUrl(url) {
  return EARLIER_DEFAULT_URL.test(String(url ?? '').trim());
}

/**
 * The address for a QUOTEMEM_URL that is set: as written (`env`), except
 * the earlier default address, which names the service on this computer as
 * it did when it was the default: it follows that service where serviceUrl
 * finds it running (on DEFAULT_PORT when another tool started it there), and
 * stays as written when none runs (a service it starts listens there).
 * @returns {{url: string, source: 'env'|'recorded'|'started'}}
 */
export function setAddress(url, env = process.env) {
  if (isEarlierDefaultUrl(url)) {
    const found = serviceUrl(env);
    if (found.source !== 'default') return found;
  }
  return { url, source: 'env' };
}

// Whether a URL is plain http on this computer at a followed port.
function followedLoopback(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' && LOOPBACK.has(parsed.hostname) && FOLLOWED_PORTS.has(Number(parsed.port));
  } catch {
    return false;
  }
}

/**
 * Whether a tool finds the service on this computer wherever it runs on a
 * followed port: its URL is one QuoteMem chose (not QUOTEMEM_URL), or
 * QUOTEMEM_URL on the earlier default address (setAddress).
 */
export function followsService(settings) {
  return followedLoopback(settings?.url) && (settings.urlSource !== 'env' || isEarlierDefaultUrl(settings.url));
}

/**
 * Where the plugins find the service when QUOTEMEM_URL does not say (the
 * header): `recorded` (service.json), `started` (the running instance
 * service.lock records), each only on a followed port, else `default`.
 * @returns {{url: string, source: 'recorded'|'started'|'default'}}
 */
export function serviceUrl(env = process.env) {
  const recorded = recordedAddress(env, serviceDataDir(env), FOLLOWED_PORTS);
  if (recorded) return { url: recorded.url, source: 'recorded' };
  try {
    const current = stateOf(servicePaths(env), { checkCommand: false });
    const url = current.record?.url;
    if (current.running && typeof url === 'string' && isLoopbackUrl(url)) {
      const parsed = new URL(url);
      if (FOLLOWED_PORTS.has(Number(parsed.port))) return { url: parsed.href.replace(/\/+$/, ''), source: 'started' };
    }
  } catch {
    // no record
  }
  return { url: DEFAULT_URL, source: 'default' };
}

const HERE = path.dirname(fileURLToPath(import.meta.url));
/** The file the desktop app keeps beside its runtimes: it marks the app's folder. */
export const BUNDLE_FILE = 'bundle.json';
/** The record in ~/.quotemem of the desktop app's runtime (recordedRuntime). */
export const RUNTIME_FILE = 'runtime.json';
const MAX_RUNTIME_BYTES = 8192;
// How many folders above this module the app's `app` folder may be: the
// core's own (app/integrations/core) or an adapter's copy
// (app/integrations/<adapter>/core).
const APP_DEPTH = 4;
/**
 * What runs the service's package with the desktop app's Python, before the
 * command: isolated from the user's PYTHON* variables and site-packages
 * (-I), with UTF-8 input and output whatever the system code page (-X utf8).
 */
export const BUNDLED_PYTHON_ARGS = Object.freeze(['-I', '-X', 'utf8', '-m', 'quotemem']);

function regularFile(file) {
  try {
    return fs.statSync(file).isFile();
  } catch {
    return false;
  }
}

function runnable(file, platform) {
  if (!regularFile(file)) return false;
  if (platform === 'win32') return true;
  try {
    fs.accessSync(file, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/** Where the app's Python and Node are in its folder. */
function runtimeFiles(root, platform) {
  return platform === 'win32'
    ? { python: path.join(root, 'python', 'python.exe'), node: path.join(root, 'node', 'node.exe') }
    : { python: path.join(root, 'python', 'bin', 'python3'), node: path.join(root, 'node', 'bin', 'node') };
}

/**
 * The desktop app this package runs from, or null: the nearest folder named
 * `app` above `from` (this module's folder), at most APP_DEPTH up, whose
 * parent holds bundle.json and the app's Python.
 * @returns {{root: string, python: string, node: string|null, cli: string}|null}
 */
export function bundledRuntime({ from = HERE, platform = process.platform } = {}) {
  let dir = path.resolve(from);
  for (let up = 0; up < APP_DEPTH; up += 1) {
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
    if (path.basename(dir).toLowerCase() !== 'app') continue;
    const root = path.dirname(dir);
    const { python, node } = runtimeFiles(root, platform);
    if (!regularFile(path.join(root, BUNDLE_FILE)) || !runnable(python, platform)) return null;
    return { root, python, node: regularFile(node) ? node : null, cli: path.join(dir, 'integrations', 'cli', 'quotemem.mjs') };
  }
  return null;
}

/**
 * The desktop app's runtime that `<dir>/runtime.json` records (dir:
 * ~/.quotemem), or null: only when it is of `release` and its Python is
 * there. Taken only from a regular file (not a link) of at most 8 KiB that,
 * on POSIX, this user owns and no other user can write.
 * @returns {{python: string, release: string, file: string}|null}
 */
export function recordedRuntime(env = process.env, { dir = servicePaths(env).dir, release = SERVICE_RELEASE, platform = process.platform } = {}) {
  const file = path.join(dir, RUNTIME_FILE);
  let record;
  try {
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.size > MAX_RUNTIME_BYTES) return null;
    if (platform !== 'win32' && ((stat.mode & 0o022) !== 0 || (typeof process.getuid === 'function' && stat.uid !== process.getuid()))) return null;
    record = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
  if (record?.release !== release || typeof record.python !== 'string' || !path.isAbsolute(record.python)) return null;
  if (!runnable(record.python, platform)) return null;
  return { python: record.python, release, file };
}

/**
 * Record the desktop app's runtime in ~/.quotemem/runtime.json (0600), so
 * plugins of the same release installed another way start the app's
 * service. Rewritten only when it changed. Returns the file.
 */
export function writeRuntimeRecord(runtime, env = process.env) {
  const file = path.join(servicePaths(env).dir, RUNTIME_FILE);
  const text = `${JSON.stringify({ release: SERVICE_RELEASE, python: runtime.python, node: runtime.node ?? null, cli: runtime.cli ?? null })}\n`;
  try {
    if (fs.readFileSync(file, 'utf8') === text) return file;
  } catch {
    // none yet
  }
  writeFileAtomic(file, text);
  return file;
}

/**
 * How to run a command of the Python service, in the environment `env` it
 * runs with: the desktop app's Python when this package runs from the app
 * (bundledRuntime), else the app's Python runtime.json records for
 * `release` (recordedRuntime, in `dir`), else uvx on PATH; null when none
 * is found. `extra`: a package extra the command needs (`tray`, `bench`);
 * the app's Python has none, so such a command goes to uvx.
 * @returns {{kind: 'bundle'|'runtime'|'uvx', command: string, args: string[]}|null}
 *   `args`: what goes before the service command (`serve`, `check`, ...).
 */
export function serviceLauncher(env = process.env, { release = SERVICE_RELEASE, extra = null, dir, platform = process.platform, from = HERE } = {}) {
  if (!extra) {
    const bundle = release === SERVICE_RELEASE ? bundledRuntime({ from, platform }) : null;
    if (bundle) return { kind: 'bundle', command: bundle.python, args: [...BUNDLED_PYTHON_ARGS] };
    const recorded = recordedRuntime(env, { ...(dir ? { dir } : {}), release, platform });
    if (recorded) return { kind: 'runtime', command: recorded.python, args: [...BUNDLED_PYTHON_ARGS] };
  }
  const uvx = findUvx(env);
  if (!uvx) return null;
  return { kind: 'uvx', command: uvx, args: ['--from', `quotemem${extra ? `[${extra}]` : ''}==${release}`, 'quotemem'] };
}

const LOOPBACK_HOSTS = ['127.0.0.1', 'localhost', '::1'];

const PROXY_NAME = /^(?:HTTP|HTTPS|ALL|NO)_PROXY$/i;

/**
 * The environment a launcher's program gets: `runEnv` as it is for uvx; for
 * the app's Python, when a proxy variable is set, with this computer's
 * addresses added to NO_PROXY (and to no_proxy when that is set too), so
 * the proxy never carries the service's own loopback calls. Without a proxy
 * variable nothing is added: on Windows any *_proxy variable, NO_PROXY
 * alone included, makes Python ignore the system (registry) proxy.
 */
export function launchEnvironment(launcher, runEnv) {
  if (!launcher || launcher.kind === 'uvx') return runEnv;
  if (!Object.entries(runEnv).some(([name, value]) => PROXY_NAME.test(name) && String(value ?? '').trim())) return runEnv;
  const out = { ...runEnv };
  const names = Object.keys(out).filter((name) => name.toUpperCase() === 'NO_PROXY');
  for (const name of names.length > 0 ? names : ['NO_PROXY']) {
    const hosts = String(out[name] ?? '').split(',').map((host) => host.trim()).filter(Boolean);
    for (const host of LOOPBACK_HOSTS) if (!hosts.includes(host)) hosts.push(host);
    out[name] = hosts.join(',');
  }
  return out;
}

/**
 * The first executable named uvx on PATH, or null. On Windows only uvx.exe:
 * a .cmd shim cannot be started without a shell.
 */
export function findUvx(env = process.env) {
  const names = process.platform === 'win32' ? ['uvx.exe'] : ['uvx'];
  const dirs = String(env.PATH ?? env.Path ?? '').split(path.delimiter).filter(Boolean);
  for (const dir of dirs) {
    for (const name of names) {
      const file = path.join(dir, name);
      try {
        if (!fs.statSync(file).isFile()) continue;
        if (process.platform !== 'win32') fs.accessSync(file, fs.constants.X_OK);
        return file;
      } catch {
        // not here
      }
    }
  }
  return null;
}

// QUOTEMEM_TRAY values that turn the icon off (as the service reads them).
const TRAY_OFF = new Set(['off', '0', 'false', 'no']);

/**
 * Whether the service needs the `tray` extra for its icon: on Linux, in a
 * desktop session (DISPLAY or WAYLAND_DISPLAY in the environment it runs
 * with), unless QUOTEMEM_TRAY turns the icon off. Windows and macOS draw the
 * icon with programs of the system.
 */
export function wantsTrayExtra(runEnv, platform = process.platform) {
  if (platform !== 'linux') return false;
  if (TRAY_OFF.has(String(runEnv?.QUOTEMEM_TRAY ?? '').trim().toLowerCase())) return false;
  return Boolean(String(runEnv?.DISPLAY ?? '').trim() || String(runEnv?.WAYLAND_DISPLAY ?? '').trim());
}

/**
 * The `uvx` arguments that run the service for a local service record, in
 * the environment `env` it runs with (`serviceEnvironment`).
 */
export function serveArgs(local, { env = {}, platform = process.platform } = {}) {
  const from = wantsTrayExtra(env, platform) ? 'quotemem[tray]' : 'quotemem';
  return ['--from', `${from}==${SERVICE_RELEASE}`, 'quotemem', ...serveCommand(local)];
}

/** `serve` and its address options for a local service record (after the launcher's arguments). */
export function serveCommand(local) {
  const args = ['serve'];
  if (local.host && local.host !== '127.0.0.1' && local.host !== 'localhost') args.push('--host', local.host);
  if (local.port !== DEFAULT_PORT) args.push('--port', String(local.port));
  return args;
}

/**
 * The command line of a process, or null when it cannot be read (the caller
 * then trusts the pid). Linux reads /proc; macOS and the BSDs ask ps; Windows
 * asks PowerShell (slow: only `quotemem stop` and `status` use it there).
 */
export function commandLineOf(pid, { windows = true } = {}) {
  if (!Number.isInteger(pid) || pid <= 0) return null;
  try {
    if (process.platform === 'linux') {
      return fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0').join(' ').trim() || null;
    }
    if (process.platform === 'win32') {
      if (!windows) return null;
      const out = execFileSync(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command',
        `(Get-CimInstance Win32_Process -Filter "ProcessId=${pid}").CommandLine`], { env: powershellEnv(), encoding: 'utf8', timeout: 8000, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
      return out.trim() || null;
    }
    const out = execFileSync('ps', ['-o', 'command=', '-p', String(pid)], { encoding: 'utf8', timeout: 2000, stdio: ['ignore', 'pipe', 'ignore'] });
    return out.trim() || null;
  } catch {
    return null;
  }
}

/** Whether a command line is a QuoteMem service started through uvx, the app's Python (`-m quotemem serve`), or a stand-in. */
export function isServiceCommand(commandLine) {
  return typeof commandLine === 'string' && /quotemem/i.test(commandLine) && /\bserve\b/.test(commandLine);
}

/**
 * The recorded instance and whether it still runs.
 * @returns {{record: object|null, running: boolean, ours: boolean|null}}
 *   `ours`: the pid's command line is the service's (null when unknown).
 */
export function serviceState(env = process.env, { checkCommand = true } = {}) {
  return stateOf(servicePaths(env), { checkCommand });
}

// The host name is not compared: it changes with the network on macOS, and
// the service only ever listens on this computer. The boot time and pid decide.
function stateOf({ lock }, { checkCommand }) {
  const record = readJson(lock);
  if (!record) return { record, running: false, ours: null };
  // Started, but PowerShell stopped before it told the pid (Windows): it
  // counts as starting for STARTUP_GRACE_MS, so no second one is started.
  if (!Number.isInteger(record.pid)) return { record, running: record.pid === null && Number.isFinite(record.startedAt) && Date.now() - record.startedAt < STARTUP_GRACE_MS, ours: null };
  if (ownerGone(record, record.pid, 0, { ignoreHost: true })) return { record, running: false, ours: null };
  const ours = checkCommand ? (() => { const line = commandLineOf(record.pid); return line === null ? null : isServiceCommand(line); })() : null;
  return { record, running: ours !== false, ours };
}

function removeLock(file, nonce) {
  const data = readJson(file);
  if (data && (nonce === undefined || data.nonce === nonce)) {
    try { fs.unlinkSync(file); } catch { /* gone */ }
  }
}

/** Keep service.log under LOG_MAX_BYTES: its tail goes to service.log.1, then it is cut. */
export function capLog(file, { rotate = false } = {}) {
  try {
    const size = fs.statSync(file).size;
    if (!rotate && size <= LOG_MAX_BYTES) return;
    if (rotate) {
      fs.renameSync(file, `${file}.1`);
      return;
    }
    const keep = Math.min(size, LOG_MAX_BYTES / 2);
    const fd = fs.openSync(file, 'r');
    const buffer = Buffer.alloc(keep);
    try { fs.readSync(fd, buffer, 0, keep, size - keep); } finally { fs.closeSync(fd); }
    fs.writeFileSync(`${file}.1`, buffer, { mode: 0o600 });
    fs.truncateSync(file, 0);
  } catch {
    // no log yet, or it cannot be cut: never fail a call for it
  }
}

const NOTES = {
  older: 'The QuoteMem memory service the agents started on this computer cannot show it holds your token, so the agents send it nothing and have no memory; what you say is kept on this computer until it can. If it is from an older release, restart it once with the current release: run `npx quotemem stop` (the agents then start the current one; if automatic start is off, start it as you usually do). Otherwise `npx quotemem doctor` shows who holds the port.',
  'older-hand': 'The program on the port of the QuoteMem memory service on this computer was not started by the agents and cannot show it holds your token, so the agents send it nothing and have no memory; what you say is kept on this computer until it can. If it is a QuoteMem service you started yourself from an older release, stop it (in its terminal or service manager; `npx quotemem stop` cannot, as no agent started it) and start the current release, for example with `uvx quotemem@latest serve`. Otherwise `npx quotemem doctor` shows who holds the port.',
  listener: 'Another program holds the port of the QuoteMem memory service on this computer and cannot show it holds your token, so the agents send it nothing and have no memory; what you say is kept on this computer until the service is back. Run `npx quotemem doctor` to see what holds the port (two people signed in at once need a port each).',
  restarting: 'After an upgrade, the QuoteMem memory service is being restarted with the current release, so memory is off for now. It is back once the new service has started, usually within a minute or two (the first start of a new release can take a few minutes); what you say meanwhile is kept and saved then.',
  'no-setup': 'Open QuoteMem Settings to set up the memory service in the desktop app, or run `npx quotemem setup` for the command-line installation.',
  'no-uvx': 'uvx is not on PATH. Open the QuoteMem desktop app to start with its bundled runtime, or install uv (https://docs.astral.sh/uv/) for a command-line installation.',
  'other-url': 'Another agent tool already started the QuoteMem memory service on this computer, at a different address than this tool uses (QUOTEMEM_URL). Use the same QUOTEMEM_URL in every tool, or leave it unset everywhere.',
};

/** host:port of a service URL, with localhost taken as 127.0.0.1 (where the service listens for it). */
function endpointOf(url) {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname === 'localhost' ? '127.0.0.1' : parsed.hostname;
    return `${host}:${parsed.port || (parsed.protocol === 'https:' ? 443 : 80)}`;
  } catch {
    return null;
  }
}

// Windows: stop the process with a pid and the processes it started, in
// one PowerShell step that reads them all first and stops only what it
// read: the process must be the service (its command line as
// isServiceCommand reads it) and, given `since` (QUOTEMEM_STOP_SINCE), have
// started by then (a later process that got its pid is not it); a process
// counts as one it started only when its parent pid is that one's and it
// started later (a process whose parent ended long ago keeps that pid as
// its parent's, and another program may have it now). Windows soon gives a
// stopped process's pid to another program; one read just before it is
// stopped is the one stopped. A process one of them started after the read
// is found by reading again once they are stopped: its parent is one of
// them, and it started before they were stopped (a later process that got
// a stopped one's pid starts its own processes after that).
// Prints `stopped`, `gone` (no process has the pid) or `other` (another
// program has it); exit 3 when WMI did not answer (nothing was stopped).
const STOP_TREE_SCRIPT = [
  '$id = [int]$env:QUOTEMEM_STOP_PID',
  '$since = $null',
  'if ($env:QUOTEMEM_STOP_SINCE) { $since = Get-Date -Date $env:QUOTEMEM_STOP_SINCE }',
  'try { $all = @(Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 6 -ErrorAction Stop) } catch { exit 3 }',
  '$p = @($all | Where-Object { $_.ProcessId -eq $id }) | Select-Object -First 1',
  "if (-not $p) { 'gone'; exit 0 }",
  '$l = [string]$p.CommandLine',
  "if (-not ($l -match 'quotemem' -and $l -cmatch '\\bserve\\b')) { 'other'; exit 0 }",
  "if ($since -and $p.CreationDate -gt $since) { 'other'; exit 0 }",
  '$tree = @($p)',
  '$i = 0',
  'while ($i -lt $tree.Count -and $i -lt 256) { $q = $tree[$i]; $tree += @($all | Where-Object { $_.ParentProcessId -eq $q.ProcessId -and $_.ProcessId -ne $q.ProcessId -and $_.CreationDate -ge $q.CreationDate }); $i = $i + 1 }',
  'Stop-Process -Id @($tree | ForEach-Object { $_.ProcessId }) -Force -ErrorAction SilentlyContinue',
  '$done = Get-Date',
  '$round = 0',
  'while ($round -lt 3 -and $tree.Count -lt 256) { $round = $round + 1; try { $all = @(Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 6 -ErrorAction Stop) } catch { break }; $ids = @($tree | ForEach-Object { $_.ProcessId }); $new = @($all | Where-Object { $c = $_; ($ids -notcontains $c.ProcessId) -and $c.CreationDate -le $done -and @($tree | Where-Object { $_.ProcessId -eq $c.ParentProcessId -and $c.CreationDate -ge $_.CreationDate }).Count -gt 0 }); if ($new.Count -eq 0) { break }; Stop-Process -Id @($new | ForEach-Object { $_.ProcessId }) -Force -ErrorAction SilentlyContinue; $tree += $new; $done = Get-Date }',
  "'stopped'",
].join('; ');

/**
 * Windows: stop the service process `pid` and its tree (STOP_TREE_SCRIPT),
 * only while it is the one started by `since` (ms since the epoch: when it
 * was recorded, allowing for WMI clock skew; null: any start). A short
 * process exit wait must still allow PowerShell to start and check the PID.
 * The remaining shutdown budget (timeoutMs) always takes precedence.
 * @returns {'stopped'|'gone'|'other'|null} null when it could not be read.
 */
export function stopServiceTree(pid, since = null, { waitMs = 15_000, timeoutMs = 15_000, run = execFileSync } = {}) {
  const timeout = Math.floor(Math.min(timeoutMs, Math.max(10_000, waitMs)));
  if (!Number.isInteger(pid) || pid <= 0 || !(timeout > 0)) return null;
  try {
    const by = Number.isFinite(since) ? { QUOTEMEM_STOP_SINCE: new Date(windowsStartLimit(since)).toISOString() } : {};
    const out = run(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', STOP_TREE_SCRIPT], {
      env: { ...powershellEnv(), QUOTEMEM_STOP_PID: String(pid), ...by }, encoding: 'utf8', timeout, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'],
    });
    const word = out.trim().split(/\r?\n/).at(-1);
    return ['stopped', 'gone', 'other'].includes(word) ? word : null;
  } catch {
    return null;
  }
}

/**
 * Stop a just-started process: its whole process group on POSIX, its tree on
 * Windows. Only while its pid is still the service's: a start that failed at
 * once has exited, and Windows soon gives its pid to another program, which
 * is left alone (its command line says it is not the service). On Windows
 * the check and the stop are one step (stopServiceTree).
 */
function abort(pid) {
  if (process.platform === 'win32') {
    stopServiceTree(pid, Date.now());
    return;
  }
  const line = commandLineOf(pid);
  if (line !== null && !isServiceCommand(line)) return;
  try {
    process.kill(-pid, 'SIGTERM');
  } catch {
    // not a group leader
    try { process.kill(pid); } catch { /* gone */ }
  }
}

/**
 * Remove service.lock when the pid it records is no longer the service (a
 * reused pid). The background check on Windows runs this; it only removes
 * the record it was asked about.
 * @returns {boolean} whether the lock was removed.
 */
export function dropReusedLock(lock, nonce, pid) {
  const record = readJson(lock);
  if (!record || record.nonce !== nonce || record.pid !== pid) return false;
  const line = commandLineOf(pid);
  if (line === null || isServiceCommand(line)) return false;
  removeLock(lock, nonce);
  return true;
}

// Windows: reading a command line takes PowerShell (about a second), which a
// hook must not wait for. A detached node (this file, run as a script) does
// it instead, at most every WINDOWS_CHECK_EVERY_MS. Like every detached
// process here, it is started by spawnDetached: it holds none of the hook's
// handles (a pipe of the agent tool's caller among them). It is given the
// plugin's user, so a service it starts again has the same default user.
function checkInBackground(paths, record, spawnFn, userId = null) {
  if (!/^(node|bun)(\.exe)?$/i.test(path.basename(process.execPath))) return;
  const mark = `${paths.lock}.checked`;
  try {
    if (Date.now() - fs.statSync(mark).mtimeMs < WINDOWS_CHECK_EVERY_MS) return;
  } catch {
    // never checked
  }
  try {
    fs.writeFileSync(mark, '', { mode: 0o600 });
    fs.utimesSync(mark, new Date(), new Date());
    const child = spawnFn(process.execPath, [fileURLToPath(import.meta.url), '--check-lock', paths.lock, String(record.nonce), String(record.pid)], {
      cwd: paths.dir, label: 'quotemem check-lock', mark: path.join(paths.dir, DIRECT_START_FILE),
      ...(typeof userId === 'string' && userId ? { env: { ...process.env, QUOTEMEM_USER_ID: userId } } : {}),
    });
    child.on?.('error', () => {});
  } catch {
    // the next call tries again
  }
}

// The model relays a setup note to the user in its own words, so the note it
// gets names no environment variable; the log keeps the full note.
const MODEL_NOTES = {
  ...NOTES,
  'other-url': 'Another agent tool already started the QuoteMem memory service on this computer, at a different address than this tool uses. Give every agent tool the same QuoteMem service address, or leave the address unset in all of them.',
};

/** The user-facing note for an ensureService state, or null. */
export function setupNote(state) {
  return MODEL_NOTES[state] ?? null;
}

let memo = null;

/**
 * Start the local service if it may be started and is not already starting.
 * Called after a connection to the service URL was refused. Synchronous and
 * quick: it never waits for the service. The service is started by
 * spawnDetached and holds none of the caller's handles (on Windows the start
 * waits for PowerShell, about 0.2 s). It runs through serviceLauncher.
 * @param {object} settings - `url` and `localService` (from resolveSettings).
 * @param {{env?: object, log?: object, spawnFn?: Function, now?: number, bundleFrom?: string,
 *   retryAfterCrash?: boolean}} options
 *   `spawnFn(command, args, options)`: as spawnDetached (tests);
 *   `bundleFrom`: where serviceLauncher looks for the desktop app (tests);
 *   `retryAfterCrash`: an explicit user start may retry a recently stopped service once.
 * @returns {{state: 'remote'|'disabled'|'no-setup'|'no-uvx'|'starting'|'backoff'|'started'|'failed'|'other-url'|'paused', pid?: number, note?: string, url?: string}}
 *   `remote`: not a loopback URL; `starting`: an instance is already
 *   recorded (it may still be downloading); `started`: this call started it;
 *   `other-url`: the recorded instance serves another address (`url`).
 */
export function ensureService(settings, {
  env = process.env, log, spawnFn = spawnDetached, platform = process.platform, bundleFrom = HERE, retryAfterCrash = false,
} = {}) {
  const local = settings?.localService;
  if (!local) return { state: 'remote' };
  const options = { env, release: SERVICE_RELEASE };
  if (paused(local.dir, null, options)) return { state: 'paused' };
  if (!retryAfterCrash && memo && memo.key === `${local.dir}|${settings.url}` && Date.now() - memo.at < MEMO_MS) return memo.result;
  let handle;
  let result;
  try {
    handle = lifecycleGate(local.dir);
    if (!handle) return { state: paused(local.dir, null, options) ? 'paused' : 'starting' };
    resumeAfterInstall(local.dir, env, SERVICE_RELEASE);
    result = startService(settings, local, { env, log, spawnFn, platform, bundleFrom, retryAfterCrash });
  } catch (error) {
    log?.warnOnce?.('autostart:lifecycle', `could not check whether QuoteMem can start (${error?.code ?? 'error'})`);
    return { state: 'failed' };
  } finally {
    releaseLock(handle);
  }
  if (result.note) log?.warnOnce?.(`autostart:${result.state}`, result.state === 'other-url' ? `${result.note} (it listens at ${result.url}; this tool uses ${settings.url})` : result.note);
  if (result.state !== 'paused') memo = { key: `${local.dir}|${settings.url}`, at: Date.now(), result };
  return result;
}

/** Forget the per-process memo (tests). */
export function resetAutostartMemo() {
  memo = null;
}

function startService(settings, local, { env, log, spawnFn, platform, bundleFrom, retryAfterCrash }) {
  if (local.enabled === false) return { state: 'disabled' };
  const paths = pathsIn(local.dir);
  const serviceEnv = readEnvFile(paths.envFile);
  if (!serviceConfigured(serviceEnv)) return { state: 'no-setup', note: NOTES['no-setup'] };
  const runEnv = startEnvironment(env, serviceEnv, settings?.userId);
  const launcher = serviceLauncher(runEnv, { dir: paths.dir, platform, from: bundleFrom, extra: wantsTrayExtra(runEnv, platform) ? 'tray' : null });
  if (!launcher) return { state: 'no-uvx', note: NOTES['no-uvx'] };
  if (paused(paths.dir, launcher.kind === 'uvx' ? null : launcher.command, { env, release: SERVICE_RELEASE })) return { state: 'paused' };

  // An instance is recorded: still starting (uvx may be downloading), or gone.
  const current = stateOf(paths, { checkCommand: false });
  if (current.record && (Number.isInteger(current.record.pid) || current.running)) {
    // A record without startedAt is a starter's, written while it starts
    // the service (its pid is the starter's own, briefly).
    const service = Number.isFinite(current.record.startedAt);
    const age = Date.now() - (service ? current.record.startedAt : Number(current.record.at) || Date.now());
    if (current.running) {
      if (service) {
        // The recorded pid may have been reused by another program after the
        // service died. POSIX reads its command line at once (cheap); Windows
        // leaves that to a background check.
        if (platform === 'win32') {
          if (age > RESTART_BACKOFF_MS && Number.isInteger(current.record.pid)) checkInBackground(paths, current.record, spawnFn, settings?.userId);
        } else if (Number.isInteger(current.record.pid)) {
          const line = commandLineOf(current.record.pid);
          if (line !== null && !isServiceCommand(line)) {
            removeLock(paths.lock, current.record.nonce);
            return startService(settings, local, { env, log, spawnFn, platform, bundleFrom, retryAfterCrash });
          }
        }
        // One lock serves every port: an instance for another address is not this tool's.
        const recorded = typeof current.record.url === 'string' ? endpointOf(current.record.url) : null;
        if (recorded && recorded !== endpointOf(settings.url)) {
          // A tool that follows the service finds it there on its next lookup (serviceUrl).
          if (followsService(settings) && followedLoopback(current.record.url)) return { state: 'starting', pid: current.record.pid, url: current.record.url };
          return { state: 'other-url', pid: current.record.pid, url: current.record.url, note: NOTES['other-url'] };
        }
        if (age > STARTUP_GRACE_MS) log?.warnOnce?.('autostart:slow', `the memory service started ${Math.round(age / 60_000)} minutes ago (pid ${current.record.pid}) still does not answer; see ${paths.log}`);
      }
      return { state: 'starting', pid: current.record.pid };
    }
    if (!retryAfterCrash && age >= 0 && age < RESTART_BACKOFF_MS) return { state: 'backoff', pid: current.record.pid };
  }

  let handle;
  try {
    fs.mkdirSync(paths.dir, { recursive: true, mode: 0o700 });
    handle = tryLock(paths.lock, { ignoreHost: true });
  } catch (error) {
    log?.warnOnce?.('autostart:lock', `could not take ${paths.lock} (${error?.code ?? 'error'})`);
    return { state: 'failed' };
  }
  if (!handle) return { state: 'starting' };

  // A service the tool followed (it is gone now) is started again on the
  // default address, as replaceOlder does: an address QuoteMem chose is not kept.
  const startUrl = settings.urlSource === 'recorded' || settings.urlSource === 'started' ? DEFAULT_URL : settings.url;
  const args = [...launcher.args, ...serveCommand(startUrl === settings.url ? local : { ...local, host: '127.0.0.1', port: DEFAULT_PORT })];
  const uvx = launcher.kind === 'uvx';
  let fd = null;
  let child = null;
  try {
    // A racing starter that broke a stale lock may have taken ours meanwhile.
    if (!lockOwned(handle)) return { state: 'starting' };
    capLog(paths.log, { rotate: true });
    fd = fs.openSync(paths.log, 'a', 0o600);
    fs.writeSync(fd, `${new Date().toISOString()} quotemem: starting the memory service: ${uvx ? 'uvx' : `"${launcher.command}"`} ${args.join(' ')} (settings from ${paths.envFile}).\n`
      + (uvx ? 'The first start downloads the service and its dependencies through uvx and may take a few minutes; the agents use memory once it answers.\n' : ''));
    fs.closeSync(fd);
    fd = null;
    child = spawnFn(launcher.command, args, { cwd: paths.dir, env: launchEnvironment(launcher, runEnv), logFile: paths.log, label: 'quotemem serve', log, mark: path.join(paths.dir, DIRECT_START_FILE) });
    child.on?.('error', (error) => log?.warnOnce?.('autostart:spawn', `could not start the memory service (${error?.code ?? 'error'})`));
    // Started with no pid known (Windows: PowerShell stopped before telling
    // it): recorded without one, as starting, so no second one is started.
    const pid = Number.isInteger(child.pid) ? child.pid : null;
    if (pid === null && child.started !== true) throw Object.assign(new Error('no pid'), { code: 'ENOPID' });
    if (!lockOwned(handle)) {
      // Another starter owns the lock now: its instance is the recorded one.
      if (pid !== null) abort(pid);
      child = null;
      return { state: 'starting' };
    }
    writeFileAtomic(paths.lock, JSON.stringify({
      host: hostName(), boot: bootTime(), pid, nonce: handle.nonce,
      startedAt: Date.now(), url: startUrl, release: SERVICE_RELEASE, runtime: launcher.kind, log: paths.log,
      ...(uvx ? {} : { runtimeCommand: launcher.command }),
      ...(pid === null ? {} : processIdentity(pid)),
      starter: process.pid, ...(child.via ? { via: child.via } : {}),
    }));
    child.unref?.();
    log?.debug?.(`started the memory service, pid ${pid ?? 'unknown'}`);
    return { state: 'started', pid, url: startUrl };
  } catch (error) {
    // A started but unrecorded service could never be stopped: stop it now.
    if (child && Number.isInteger(child.pid)) abort(child.pid);
    removeLock(paths.lock, handle.nonce);
    log?.warnOnce?.('autostart:spawn', `could not start the memory service (${error?.code ?? 'error'}); see ${paths.log}`);
    return { state: 'failed' };
  } finally {
    if (fd !== null) try { fs.closeSync(fd); } catch { /* closed */ }
  }
}

/** Whether an error from a request means nothing listens at the URL. */
export function refused(error) {
  if (!error) return false;
  if (error.code === 'ECONNREFUSED') return true;
  return Array.isArray(error.errors) && error.errors.length > 0 && error.errors.every((e) => e?.code === 'ECONNREFUSED');
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Whether a process, or on POSIX any process of the group it leads, still runs. */
function groupAlive(pid) {
  if (process.platform !== 'win32') {
    try {
      process.kill(-pid, 0);
      return true;
    } catch (error) {
      if (error?.code === 'EPERM') return true;
    }
  }
  return alive(pid);
}

/**
 * Stop the recorded instance: only the process the lock names, and only
 * after its command line shows it is the service.
 * @returns {Promise<{stopped: boolean, message: string}>}
 */
export async function stopService(env = process.env, {
  waitMs = 15_000, runtime = bundledRuntime()?.python, release = SERVICE_RELEASE, deadline,
} = {}) {
  const paths = servicePaths(env);
  const state = serviceState(env, { checkCommand: false });
  if (!state.record) return { stopped: false, message: 'no started memory service is recorded (it was not started by a plugin, or it already stopped)' };
  const pid = state.record.pid;
  if (!state.running) {
    removeLock(paths.lock, state.record.nonce);
    return { stopped: false, message: `the recorded memory service (pid ${pid ?? 'unknown'}) is not running` };
  }
  const recorded = state.record.runtimeCommand;
  const endpoint = env.QUOTEMEM_URL && endpointOf(env.QUOTEMEM_URL);
  if ((runtime && (!sameRuntime(runtime, recorded) || (release && state.record.release !== release)))
      || (endpoint && endpoint !== endpointOf(state.record.url))) {
    return { stopped: false, kept: recorded || 'another installation', message: 'The recorded memory service belongs to another installation or address and keeps running.' };
  }
  if (pid === null) return { stopped: false, message: 'the memory service was started, but its pid is not known; stop the process that runs `quotemem serve` yourself' };
  if (process.platform !== 'win32') {
    const line = commandLineOf(pid);
    if (line === null) return { stopped: false, message: `could not read the command line of pid ${pid}; stop it yourself if it is the memory service` };
    if (!isServiceCommand(line) || ownerGone(state.record, pid, 0, { ignoreHost: true })) {
      removeLock(paths.lock, state.record.nonce);
      return { stopped: false, message: `the recorded memory service (pid ${pid}) is not running` };
    }
  }
  const stopped = await stopProcess(pid, waitMs, state.record.since ?? state.record.startedAt, deadline);
  if (!stopped) return { stopped: false, message: `the memory service (pid ${pid}) did not stop` };
  removeLock(paths.lock, state.record.nonce);
  if (stopped === 'other') return { stopped: false, message: `the recorded memory service (pid ${pid}) is not running (another process has its pid now)` };
  return { stopped: true, message: `stopped the memory service (pid ${pid})` };
}

function sameRuntime(expected, actual) {
  if (typeof actual !== 'string') return false;
  const normalize = (file) => process.platform === 'win32' ? path.normalize(file).toLowerCase() : path.resolve(file);
  return normalize(expected) === normalize(actual);
}

// Stop a started service process: its whole process group on POSIX (uvx and
// the service under it), SIGTERM and then SIGKILL after `waitMs`; its tree on
// Windows, only while the pid is still the service's and, when `since` is
// known, started by then (stopServiceTree reads it again in the step that
// stops it). Whether it is gone; `other` (Windows) when another process
// has the pid now (one started later), which is left running.
async function stopProcess(pid, waitMs, since = null, shutdownDeadline = Infinity) {
  let deadline;
  if (process.platform === 'win32') {
    const now = performance.now();
    const end = Math.min(shutdownDeadline, now + Math.max(15_000, waitMs));
    const stopped = stopServiceTree(pid, since, { waitMs, timeoutMs: end - now });
    if (stopped === 'other') return 'other';
    if (stopped === null) return false;
    deadline = Math.min(end, performance.now() + waitMs);
  } else {
    const signal = (name) => {
      try { process.kill(-pid, name); } catch { try { process.kill(pid, name); } catch { /* gone */ } }
    };
    signal('SIGTERM');
    const end = Date.now() + waitMs;
    while (groupAlive(pid) && Date.now() < end) await sleep(100);
    if (groupAlive(pid)) signal('SIGKILL');
  }
  deadline ??= performance.now() + 5000;
  while (groupAlive(pid) && performance.now() < deadline) await sleep(Math.min(100, Math.max(1, deadline - performance.now())));
  return !alive(pid);
}

// How long a replacement of one recorded instance is not asked for again
// (a stop that failed is tried again after it).
export const REPLACE_AGAIN_MS = 10 * 60_000;

/**
 * For a listener that does not answer the listener check (listener.mjs):
 * `older` when service.lock records a running service these plugins
 * started at this URL (`npx quotemem stop` stops it), else `older-hand`
 * (the user started it some other way, so only the user can stop it).
 * Reads the lock only; never waits.
 * @returns {'older'|'older-hand'}
 */
export function olderState(settings) {
  return recordedHere(settings) ? 'older' : 'older-hand';
}

// The running instance service.lock records for this URL, or null.
function recordedHere(settings) {
  const local = settings?.localService;
  if (!local?.dir) return null;
  try {
    const current = stateOf(pathsIn(local.dir), { checkCommand: false });
    const record = current.record;
    if (!record || !current.running || typeof record.url !== 'string' || endpointOf(record.url) !== endpointOf(settings.url)) return null;
    return record;
  } catch {
    return null;
  }
}

/**
 * The listener at the service URL does not answer the listener check
 * (listener.mjs): when it may be the service these plugins started from an
 * older release (service.lock records this URL, a release other than
 * SERVICE_RELEASE and a running pid), stop that instance in the background
 * and start the current release, once per instance. Quick: it never waits.
 * No token goes to the listener meanwhile; the next call finds the
 * current service, which proves itself.
 * @returns {{state: 'restarting'|'older'|'older-hand', pid?: number}}
 *   `older`: a running instance is recorded for this URL, but it cannot be
 *   replaced (automatic start is off, or it is the current release): `npx
 *   quotemem stop` stops it. `older-hand`: none is recorded (the user started
 *   the service another way): the user must stop it.
 */
export function replaceOlder(settings, { env = process.env, log, spawnFn = spawnDetached, now = Date.now() } = {}) {
  const local = settings?.localService;
  const record = recordedHere(settings);
  if (!record) return { state: 'older-hand' };
  if (!local?.autostart) return { state: 'older' };
  const paths = pathsIn(local.dir);
  if (paused(paths.dir, null, { env, release: SERVICE_RELEASE })) return { state: 'older' };
  if (!Number.isInteger(record.pid) || !Number.isFinite(record.startedAt)) return { state: 'older' };
  if (record.release === SERVICE_RELEASE) return { state: 'older' };
  const mark = `${paths.lock}.replacing`;
  const marked = readJson(mark);
  if (marked?.nonce === record.nonce && now >= marked.at && now - marked.at < REPLACE_AGAIN_MS) return { state: 'restarting', pid: record.pid };
  if (!/^(node|bun)(\.exe)?$/i.test(path.basename(process.execPath))) return { state: 'older' };
  try {
    writeFileAtomic(mark, JSON.stringify({ nonce: record.nonce, pid: record.pid, at: now }));
    // A URL QuoteMem chose (not QUOTEMEM_URL) restarts on the default address.
    const restart = settings.urlSource && settings.urlSource !== 'env' ? DEFAULT_URL : settings.url;
    const child = spawnFn(process.execPath, [fileURLToPath(import.meta.url), '--replace', paths.lock, String(record.nonce), String(record.pid), restart], { env, cwd: paths.dir, label: 'quotemem replace', log, mark: path.join(paths.dir, DIRECT_START_FILE) });
    child.on?.('error', () => {});
  } catch {
    return { state: 'older' };
  }
  log?.warnOnce?.('autostart:replace', `the memory service the plugins started (pid ${record.pid}, release ${record.release ?? 'not recorded'}) does not answer the listener check: it is stopped, and the current release (${SERVICE_RELEASE}) is started`);
  return { state: 'restarting', pid: record.pid };
}

// The background replacement: stop the recorded instance (only the one asked
// about, and only when its command line is the service's), then start the
// current release for `url`.
async function replaceRecorded(lock, nonce, pid, url) {
  const dir = path.dirname(lock);
  if (paused(dir, null, { release: SERVICE_RELEASE })) return;
  const record = readJson(lock);
  if (!record || record.nonce !== nonce || record.pid !== pid) return;
  const line = commandLineOf(pid);
  if (line === null || !isServiceCommand(line)) return;
  if (!(await stopProcess(pid, 15_000, record.since ?? record.startedAt))) return;
  removeLock(lock, nonce);
  const env = process.env;
  const local = localService(env, url);
  if (local && path.resolve(local.dir) === path.resolve(path.dirname(lock))) ensureService({ url, localService: local, userId: env.QUOTEMEM_USER_ID || null }, { env });
}

// `node autostart.mjs --check-lock <lock> <nonce> <pid>`: the background check (Windows).
if (process.argv[2] === '--check-lock' && process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  dropReusedLock(process.argv[3], process.argv[4], Number(process.argv[5]));
}
// `node autostart.mjs --replace <lock> <nonce> <pid> <url>`: replaceOlder's background step.
if (process.argv[2] === '--replace' && process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  replaceRecorded(process.argv[3], process.argv[4], Number(process.argv[5]), process.argv[6]).catch(() => {});
}
