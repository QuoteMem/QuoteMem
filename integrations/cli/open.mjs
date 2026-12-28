// `quotemem open`: the memory console of the service on this computer, in
// an app window.
//
// The memory service serves the console itself (/console/). This command
// makes sure the service runs (it starts it the way the plugins do, when
// automatic start is allowed), waits until it serves, asks it for a one-time
// sign-in code (POST /agent/console/code, with the token, after the listener
// check every plugin request goes through; it also shows the tray icon again
// if it was hidden), and opens the console with that code: in a window
// without browser bars when Edge, Chrome, Chromium or Brave is installed,
// else in the default browser. The link is printed only when nothing could
// be opened: it holds the code, which works once, for a minute. On Linux
// other users can read the browser's command line, and with it the code;
// the service refuses to trade a code over a connection another user
// opened, so only this user's browser can sign in with it.
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { wakeQueues } from '../core/diskqueue.mjs';
import { newer } from '../core/release.mjs';
import { downloadWait } from './local-model.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
/** The commands here say themselves what went wrong. */
const QUIET = { warn() {}, warnOnce() {}, debug() {} };
const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
const { powershellEnv, powershellPath } = await core('proc.mjs');

/** The size of the console window (Chromium's --window-size). */
export const WINDOW_SIZE = '1240,820';
const CODE = /^[0-9a-f]{64}$/;
const PROBE_TIMEOUT_MS = 3000;
const CODE_TIMEOUT_MS = 15_000;

export const OPEN_USAGE = `usage: quotemem open

Opens the QuoteMem memory console: the memories, the agents using them, and
what each one did. The memory service is started first when it is not
running (the first start downloads it and can take a few minutes).
`;

/**
 * The browsers that can show a page as an app window (`--app=<url>`), in the
 * order they are tried: per system, where each is found.
 * `windows`: the program's App Paths name (the registry's record of an
 * installed program; null: none) and its folders under the environment's
 * program folders; `mac`: the app bundle's name (in /Applications or
 * ~/Applications); `linux`: program names on PATH.
 */
export const BROWSERS = Object.freeze([
  {
    name: 'Microsoft Edge',
    windows: { appPath: 'msedge.exe', exe: 'msedge.exe', dirs: [['ProgramFiles(x86)', 'Microsoft', 'Edge', 'Application'], ['ProgramFiles', 'Microsoft', 'Edge', 'Application'], ['LOCALAPPDATA', 'Microsoft', 'Edge', 'Application']] },
    mac: 'Microsoft Edge.app',
    linux: ['microsoft-edge', 'microsoft-edge-stable'],
  },
  {
    name: 'Google Chrome',
    windows: { appPath: 'chrome.exe', exe: 'chrome.exe', dirs: [['ProgramFiles', 'Google', 'Chrome', 'Application'], ['ProgramFiles(x86)', 'Google', 'Chrome', 'Application'], ['LOCALAPPDATA', 'Google', 'Chrome', 'Application']] },
    mac: 'Google Chrome.app',
    linux: ['google-chrome', 'google-chrome-stable'],
  },
  {
    name: 'Chromium',
    windows: { appPath: null, exe: 'chrome.exe', dirs: [['LOCALAPPDATA', 'Chromium', 'Application'], ['ProgramFiles', 'Chromium', 'Application']] },
    mac: 'Chromium.app',
    linux: ['chromium', 'chromium-browser'],
  },
  {
    name: 'Brave',
    windows: { appPath: 'brave.exe', exe: 'brave.exe', dirs: [['ProgramFiles', 'BraveSoftware', 'Brave-Browser', 'Application'], ['ProgramFiles(x86)', 'BraveSoftware', 'Brave-Browser', 'Application'], ['LOCALAPPDATA', 'BraveSoftware', 'Brave-Browser', 'Application']] },
    mac: 'Brave Browser.app',
    linux: ['brave-browser', 'brave-browser-stable', 'brave'],
  },
]);

/** A variable of `env`, its name compared without case (Windows names are). */
function envValue(env, name) {
  if (typeof env[name] === 'string') return env[name];
  const upper = name.toUpperCase();
  for (const [key, value] of Object.entries(env)) if (key.toUpperCase() === upper && typeof value === 'string') return value;
  return undefined;
}

/** Whether `file` is a file this user may run. */
function executable(file) {
  try {
    if (!fs.statSync(file).isFile()) return false;
    if (process.platform !== 'win32') fs.accessSync(file, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function isDirectory(dir) {
  try {
    return fs.statSync(dir).isDirectory();
  } catch {
    return false;
  }
}

/**
 * The program an App Paths record of the registry names (HKCU, then HKLM),
 * with no result for a missing key or default value.
 */
function appPathsOf(name, env) {
  const script = String.raw`$ErrorActionPreference = 'Stop'
    foreach ($hive in @([Microsoft.Win32.Registry]::CurrentUser, [Microsoft.Win32.Registry]::LocalMachine)) {
      $key = $hive.OpenSubKey('SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\' + $env:QM_APP_PATH)
      if ($null -eq $key) { continue }
      try {
        $value = $key.GetValue('', $null)
        if ($value -is [string] -and $value.Length -gt 0) {
          [Console]::Out.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($value)))
        }
      } finally { $key.Dispose() }
    }`;
  const text = execFileSync(powershellPath(env), ['-NoProfile', '-NonInteractive', '-Command', script], {
    env: { ...powershellEnv(env), QM_APP_PATH: name }, encoding: 'utf8', timeout: 5000,
    windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
  });
  return text.trim().split(/\r?\n/).filter(Boolean)
    .map((line) => Buffer.from(line, 'base64').toString('utf8').replace(/^"(.*)"$/, '$1'));
}

/** The first of `names` on PATH that `isFile` accepts, or null. */
function onPath(names, env, isFile, platform) {
  const sep = platform === 'win32' ? ';' : ':';
  const dirs = String(envValue(env, 'PATH') ?? '').split(sep).filter(Boolean);
  const join = platform === 'win32' ? path.win32.join : path.posix.join;
  for (const dir of dirs) {
    for (const name of names) {
      const file = join(dir, name);
      if (isFile(file)) return file;
    }
  }
  return null;
}

/**
 * The installed browser that opens a page as an app window, with the
 * command that opens `url` so, or null.
 * @param {string} url
 * @param {{platform?: string, env?: object, isFile?: Function, isDir?: Function,
 *   appPaths?: Function}} [options] - what is looked at (tests): `isFile(path)`,
 *   `isDir(path)` (a macOS app bundle), `appPaths(name)` (Windows App Paths).
 * @returns {{name: string, argv: string[]}|null}
 */
export function appWindowCommand(url, { platform = process.platform, env = process.env, isFile = executable, isDir = isDirectory, appPaths = appPathsOf, warn = () => {} } = {}) {
  const args = [`--app=${url}`, `--window-size=${WINDOW_SIZE}`];
  for (const browser of BROWSERS) {
    if (platform === 'win32') {
      const { appPath, exe, dirs } = browser.windows;
      let candidates = [];
      try {
        if (appPath) candidates = appPaths(appPath, env).filter((file) => path.win32.basename(file).toLowerCase() === exe);
      } catch (error) {
        const reason = String(error?.stderr ?? '').trim().split(/\r?\n/, 1)[0] || error?.message || 'error';
        warn(`Could not read the Windows App Paths entry for ${appPath} (${reason}).`);
      }
      for (const [base, ...rest] of dirs) {
        const root = envValue(env, base);
        if (root) candidates.push(path.win32.join(root, ...rest, exe));
      }
      const found = candidates.find((file) => isFile(file));
      if (found) return { name: browser.name, argv: [found, ...args] };
    } else if (platform === 'darwin') {
      const home = envValue(env, 'HOME');
      const bundles = [path.posix.join('/Applications', browser.mac), ...(home ? [path.posix.join(home, 'Applications', browser.mac)] : [])];
      const found = bundles.find((dir) => isDir(dir));
      // -n: a new instance, so the arguments reach it even while the browser runs.
      if (found) return { name: browser.name, argv: ['open', '-na', found, '--args', ...args] };
    } else {
      const found = onPath(browser.linux, env, isFile, platform);
      if (found) return { name: browser.name, argv: [found, ...args] };
    }
  }
  return null;
}

/** The command that opens `url` in the default browser, or null (Linux without xdg-open). */
export function openerCommand(url, { platform = process.platform, env = process.env, isFile = executable } = {}) {
  if (platform === 'darwin') return ['open', url];
  if (platform === 'win32') return ['explorer.exe', url];
  const opener = onPath(['xdg-open'], env, isFile, platform);
  return opener ? [opener, url] : null;
}

/** Whether a window can be shown: Windows and macOS, or Linux with a display. */
export function canShowWindow(platform = process.platform, env = process.env) {
  if (platform === 'win32' || platform === 'darwin') return true;
  return Boolean(envValue(env, 'DISPLAY') || envValue(env, 'WAYLAND_DISPLAY'));
}

// QuoteMem's settings, the model keys and the service's token among them. No browser reads one.
const OWN_SETTINGS = /^(?:QUOTEMEM|DASHSCOPE)_/i;

/** The environment a browser starts with: `env` without QuoteMem's settings. */
export function browserEnv(env = process.env) {
  return Object.fromEntries(Object.entries(env).filter(([name]) => !OWN_SETTINGS.test(name)));
}

/** Start the browser command `argv` on its own; resolves true once it started, else false. */
export function launchDetached(argv) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(argv[0], argv.slice(1), {
        env: browserEnv(), detached: true, stdio: 'ignore', windowsHide: false,
      });
    } catch {
      resolve(false);
      return;
    }
    child.once('error', () => resolve(false));
    child.once('spawn', () => {
      child.unref();
      resolve(true);
    });
  });
}

/**
 * GET /agent/ready (no token): `ready` once the service serves, `starting`
 * while it answers that it is not ready yet (or does not finish answering),
 * `other` when something answers that is not a QuoteMem ready document (an
 * older release or another program: the listener check tells which), `down`
 * when nothing listens.
 */
export function readyState(base, timeoutMs = PROBE_TIMEOUT_MS) {
  return new Promise((resolve) => {
    let url;
    try {
      url = new URL(`${base}/agent/ready`);
    } catch {
      resolve('down');
      return;
    }
    const client = url.protocol === 'https:' ? https : http;
    const request = client.request(url, { method: 'GET', signal: AbortSignal.timeout(timeoutMs), headers: { accept: 'application/json' } }, (response) => {
      const chunks = [];
      let size = 0;
      response.on('data', (chunk) => {
        size += chunk.length;
        if (size <= 4096) chunks.push(chunk);
      });
      response.on('end', () => {
        let ready;
        try {
          ready = JSON.parse(Buffer.concat(chunks).toString('utf8'))?.ready;
        } catch {
          ready = undefined;
        }
        if (typeof ready !== 'boolean') resolve('other');
        else resolve(ready && response.statusCode === 200 ? 'ready' : 'starting');
      });
      response.on('error', () => resolve('starting'));
    });
    request.on('error', (error) => resolve(error?.code === 'ECONNREFUSED' ? 'down' : 'starting'));
    request.end();
  });
}

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/** A quiet interval, shared by all callers waiting for startup. */
const SILENCE_MS = 60_000;

/** Follow one start. Only a new step, more rows or download news renews the wait. */
async function startup(env, { settings, release, auto, autostart, out, known, progress,
  waitMs, pollMs, interrupt, openingConsole = false }) {
  const { resolveSettings } = await core('config.mjs');
  const { pinnedUrl } = await core('http.mjs');
  const { CLI_CLIENT, checkStore, openingProgress, serviceSays, waitsFor } =
    await import(pathToFileURL(path.join(here, 'service.mjs')).href);
  const base = pinnedUrl(settings.url);
  const logFile = auto.servicePaths(env).log;
  known.log = logFile;
  const wait = downloadWait(env, waitMs);
  const over = () => wait.over(pollMs);
  let position = null;
  let announced = false;
  let started = false;
  let printed = 0;

  async function observe() {
    // The first launch may have just written its token.
    const current = resolveSettings({}, env, { client: CLI_CLIENT, version: release });
    const { status } = await serviceSays(current, env);
    const { reason, problem } = waitsFor(status);
    if (reason && reason !== known.reason) {
      out.write(`The memory service does not serve yet. ${reason}\n`);
    }
    Object.assign(known, { reason, problem });
    const next = openingProgress(status, env);
    if (!next) return;
    progress?.(next.text);
    const changed = next.step !== position?.step;
    if (!changed && next.count <= position.count) return;
    wait.advance();
    position = next;
    if (next.line && (changed || performance.now() - printed >= 5000)) {
      out.write(`${next.line}\n`);
      printed = performance.now();
    }
  }

  // A failed launch can leave no service record to tie the log to this folder.
  function refusal(reason = null) {
    const why = reason ?? checkStore(env, settings.localService, auto);
    if (!why) return null;
    known.reason = why;
    return ['schema_mismatch', why];
  }

  function begin() {
    const local = settings.localService;
    if (openingConsole && !local.autostart) {
      if (local.problem) return ['settings', local.problem];
      const missing = `the memory service is not running at ${settings.url}`;
      return local.configured
        ? ['disabled', `${missing}, and automatic start is off (QUOTEMEM_AUTOSTART=0); ` +
          'start it with `quotemem serve`']
        : ['no-setup', `${missing}; run \`quotemem setup\` once (the service then starts by ` +
          'itself), or start it with `quotemem serve`'];
    }
    const result = autostart ? autostart(settings, env)
      : auto.ensureService(settings, { env, log: QUIET, retryAfterCrash: true });
    started = true;
    if (result?.state === 'backoff') {
      known.reason = auto.startFailure(env);
      return ['stopped', because(
        `the memory service stopped soon after its last start; see ${logFile}`, known.reason)];
    }
    if (result?.state === 'paused') return ['paused', openingConsole
      ? 'the memory service is stopped. Run `quotemem start` to start it again.'
      : 'QuoteMem is being stopped or uninstalled'];
    if (!['started', 'starting'].includes(result?.state)) {
      const code = stateCode(result?.state);
      const problem = [code, auto.setupNote(result?.state) ??
        `the memory service could not be started (${result?.state ?? 'unknown'}); see ${logFile}`];
      if (code === 'schema_mismatch') return refusal(result.reason) ?? problem;
      return code === 'failed' ? refusal() ?? problem : problem;
    }
    if (!openingConsole && result.state === 'started') {
      out.write('Starting the memory service...\n');
    }
    return null;
  }

  async function ready() {
    for (;;) {
      if (interrupt?.signal) return null;
      const state = await readyState(base);
      if (state === 'ready') return null;
      // The console code request makes its own listener check.
      if (state === 'other') return openingConsole ? null : ['port',
        `a program that is not the current QuoteMem memory service answers at ${settings.url}; ` +
        'run `quotemem doctor`'];
      if (state === 'starting') await observe();
      if (state === 'down') {
        if (!started && !position) {
          const problem = begin();
          if (problem) return problem;
        } else {
          const { running, record } = auto.serviceState(env, { checkCommand: false });
          if (!running && (record || position || !openingConsole)) {
            known.reason = auto.startFailure(env);
            if (!known.reason) {
              const problem = refusal();
              if (problem) return problem;
            }
            return ['stopped', because(
              `the memory service stopped while it was starting; see ${logFile}`, known.reason)];
          }
        }
      }
      if (openingConsole && !announced) {
        out.write('Starting the memory service ' +
          '(the first start downloads it and can take a few minutes)...\n');
        announced = true;
      }
      if (over()) {
        known.seconds = Math.round(waitMs / 1000);
        return ['slow', because(
          `no startup progress for ${known.seconds} s (see ${logFile})`, known.reason)];
      }
      if (interrupt) await interrupt.pause(pollMs);
      else await pause(pollMs);
    }
  }
  return { ready, over, active: () => started || position !== null };
}

/**
 * Why `quotemem start` or `quotemem open` did not do it, as `report` gets it: the setup page has
 * its own words for each (setup-ui/setup.js, `service-<code>`).
 */
export const SERVICE_CODES = Object.freeze([
  'settings', 'remote', 'no-setup', 'disabled', 'paused', 'record', 'interrupted', 'port', 'stopped', 'no-uvx',
  'other-url', 'failed', 'slow', 'unreachable', 'old', 'schema_mismatch', 'token',
  'answer', 'no-browser',
]);

/**
 * A report of `code` with what is known by then: the service's address, its log file, the
 * seconds waited, and why the service stopped, in its own words.
 */
function reportOf(code, { url, log, seconds, reason, problem }) {
  return {
    code, ...(url ? { url: new URL(url).origin } : {}), ...(log ? { log } : {}),
    ...(seconds ? { seconds } : {}), ...(reason ? { reason } : {}),
    ...(code === 'slow' && problem ? { problem } : {}),
  };
}

/** Why a start failed, after `text`: the service's own words when it left some in its log. */
const because = (text, reason) => `${text}. ${reason ? `It says why: ${reason}` : '`quotemem doctor` looks for the reason'}`;

/** The code of an ensureService state that started nothing. */
const stateCode = (state) => (SERVICE_CODES.includes(state) ? state : 'failed');

/** The exit code of `quotemem start` when QuoteMem is not set up yet. */
export const NOT_SET_UP = 3;

export const START_USAGE = `usage: quotemem start

Starts the QuoteMem memory service on this computer. A command-line installation
can replace an older service that QuoteMem started. A service without an idle
check restarts immediately. The command waits while the service opens the store
or downloads the local embedding model. The QuoteMem desktop app runs
it when you sign in. Exit code: 0 once the service serves, ${NOT_SET_UP} when QuoteMem
is not set up yet (run \`quotemem setup\`), 1 when it could not be started.
`;

/**
 * `quotemem start`: start the service the way the plugins do (ensureService)
 * when nothing answers, and wait until it serves. Run from the desktop app,
 * it first records the app's runtime in ~/.quotemem/runtime.json.
 * @param {object} env - the environment (completed from ~/.quotemem/env).
 * @param {{release: string, out?: object, err?: object, waitMs?: number,
 *   pollMs?: number, autostart?: Function, bundle?: object|null, report?: Function,
 *   progress?: Function}} options -
 *   `autostart(settings, env)`: starts the service (ensureService);
 *   `report({code, url?, log?, seconds?})`: why it failed (SERVICE_CODES);
 *   `bundle`: the app's runtime (bundledRuntime when not given).
 * @returns {Promise<number>} the exit code.
 */
export async function cmdStart(env = process.env, {
  release, out = process.stdout, err = process.stderr, waitMs = SILENCE_MS,
  pollMs = 500, autostart = null, bundle, report = () => {}, progress,
} = {}) {
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const { resolveSettings } = await core('config.mjs');
  const auto = await core('autostart.mjs');
  const { CLI_CLIENT, otherRelease } =
    await import(pathToFileURL(path.join(here, 'service.mjs')).href);
  const full = hostEnv(env).env;
  const known = {};
  const fail = (code, text, exit = 1) => {
    err.write(`quotemem start: ${text}\n`);
    report(reportOf(code, known));
    return exit;
  };
  const runtime = bundle === undefined ? auto.bundledRuntime() : bundle;
  const settings = resolveSettings({}, full, { client: CLI_CLIENT, version: release });
  if (!settings.url) return fail('settings', settings.problem ?? 'QUOTEMEM_URL is not a valid URL');
  known.url = settings.url;
  const local = settings.localService;
  if (!local) return fail('remote', `QUOTEMEM_URL (${settings.url}) is another computer's; start the memory service there`);
  if (local.problem) return fail('settings', local.problem);
  if (!local.configured) return fail('no-setup', 'QuoteMem is not set up yet: run `quotemem setup` once', NOT_SET_UP);
  if (!local.enabled) return fail('disabled', 'automatic start is off (QUOTEMEM_AUTOSTART=0); start the service with `quotemem serve`');
  // The start names the plugins' user as the main one (startEnvironment) unless service.env has one.
  if (settings.problemCode && !auto.readServiceEnv(full)?.QUOTEMEM_USER_ID) return fail('settings', settings.problem);
  try {
    if (!auto.resumeService(full, runtime)) return fail('paused', 'this copy is uninstalled or QuoteMem is still being stopped');
  } catch (error) {
    return fail('record', `could not record the app's start in ${auto.servicePaths(full).dir} (${error?.code ?? 'error'})`);
  }
  if (!autostart) {
    const { running, record } = auto.serviceState(full, { checkCommand: false });
    if (running && newer(auto.SERVICE_RELEASE, record?.release)) {
      const { runUpdate } = await core('update.mjs');
      try {
        await runUpdate({ start: true, env: full });
      } catch {
        return fail('failed', 'could not finish the update. Run `quotemem doctor`');
      }
    }
  }
  const wait = consoleWait();
  try {
    const start = await startup(full, {
      settings, release, auto, autostart, out, known, progress, waitMs, pollMs, interrupt: wait,
    });
    const problem = await start.ready();
    if (wait.signal) {
      const state = start.active()
        ? 'the memory service keeps starting in the background' : 'nothing was started';
      return fail('interrupted', `stopped waiting (${wait.signal}); ${state}; ` +
        `\`quotemem status\` shows whether it serves (see ${known.log})`,
      128 + (os.constants.signals[wait.signal] ?? 0));
    }
    if (problem) return fail(...problem);
    out.write(`The QuoteMem memory service is running at ${settings.url}.\n`);
    const other = otherRelease(auto.serviceState(full), auto.SERVICE_RELEASE);
    if (other) out.write(`Note: ${other}.\n`);
    wakeQueues(settings, full, QUIET, { sync: true });
    return 0;
  } finally {
    wait.release();
  }
}

/**
 * While `quotemem start` waits, a console event (Ctrl+C, Ctrl+Break, the console closing:
 * SIGINT, SIGBREAK, SIGHUP) ends the wait with its reason and exit 128 + the signal's
 * number, instead of ending Node at once with no word and no exit code of its own. The
 * service it started keeps starting; the event only stops the waiting.
 * @returns {{signal: string|null, pause: (ms: number) => Promise<void>, release: () => void}}
 */
function consoleWait() {
  const names = process.platform === 'win32' ? ['SIGINT', 'SIGBREAK', 'SIGHUP'] : ['SIGINT', 'SIGHUP'];
  let wake = () => {};
  const wait = {
    signal: null,
    pause: (ms) => new Promise((resolve) => {
      if (wait.signal) { resolve(); return; }
      const timer = setTimeout(resolve, ms);
      wake = () => { clearTimeout(timer); resolve(); };
    }),
    release: () => { for (const name of names) process.off(name, handler); },
  };
  const handler = (name) => {
    wait.signal ??= name;
    wake();
  };
  for (const name of names) process.on(name, handler);
  return wait;
}

/**
 * `quotemem open`.
 * @param {object} env - the environment (the plugins' settings are completed
 *   from ~/.quotemem/env, as for every plugin).
 * @param {{release: string, out?: object, err?: object, launch?: Function,
 *   platform?: string, readyWaitMs?: number, pollMs?: number, browser?: object,
 *   progress?: Function,
 *   autostart?: Function, report?: Function}} options - `launch(argv)` starts a program (tests
 *   record it); `browser`: appWindowCommand's options; `autostart(settings,
 *   env)`: starts the service (ensureService); `report`: as cmdStart's, also
 *   when only a link was printed (`no-browser`, exit 0).
 * @returns {Promise<number>} the exit code.
 */
export async function cmdOpen(env = process.env, {
  release, out = process.stdout, err = process.stderr, launch = launchDetached, platform = process.platform,
  readyWaitMs = SILENCE_MS, pollMs = 1000, browser = {}, autostart = null,
  report = () => {}, progress,
} = {}) {
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const { resolveSettings } = await core('config.mjs');
  const { codeOf, pinnedUrl, postJson } = await core('http.mjs');
  const auto = await core('autostart.mjs');
  const { CLI_CLIENT } = await import(pathToFileURL(path.join(here, 'service.mjs')).href);
  const full = hostEnv(env).env;
  const settings = resolveSettings({}, full, { client: CLI_CLIENT, version: release });
  const known = {};
  const fail = (code, text) => {
    err.write(`quotemem open: ${text}\n`);
    report(reportOf(code, known));
    return 1;
  };
  if (!settings.url) return fail('settings', settings.problem ?? 'QUOTEMEM_URL is not a valid URL');
  known.url = settings.url;
  if (!settings.localService) {
    return fail('remote', `the memory console opens only on the computer that runs the memory service, and QUOTEMEM_URL (${settings.url}) is another computer's; run \`quotemem open\` there`);
  }
  if (settings.problem) return fail('settings', settings.problem);
  // What ensureService and the listener check would warn about is in the messages below.
  Object.defineProperty(settings, 'autostartLog', { value: QUIET, enumerable: false });
  const base = pinnedUrl(settings.url);
  const wait = await startup(full, {
    settings, release, auto, autostart, out, known, progress, waitMs: readyWaitMs, pollMs,
    openingConsole: true,
  });
  let problem = await wait.ready();
  if (problem) return fail(...problem);
  let answer = null;
  for (;;) {
    try {
      answer = await postJson(settings, '/agent/console/code', { show_tray: true }, AbortSignal.timeout(CODE_TIMEOUT_MS));
    } catch (error) {
      return fail(error?.code === 'ELISTENER' ? 'port' : 'unreachable', error?.code === 'ELISTENER' ? error.message : `could not reach the memory service at ${settings.url} (${error?.code ?? error?.name ?? 'error'})`);
    }
    if (answer.status === 503 && !wait.over()) {
      await pause(pollMs);
      problem = await wait.ready();
      if (problem) return fail(...problem);
      continue;
    }
    break;
  }
  const code = answer.status === 200 && typeof answer.data?.code === 'string' && CODE.test(answer.data.code) ? answer.data.code : null;
  if (!code) {
    if (answer.status === 404) {
      return fail('old', `the memory service at ${settings.url} has no console: it is an older release, or it does not listen on this computer's loopback address. Run \`quotemem stop\` and \`quotemem start\` with the current release.`);
    }
    if (answer.status === 401) return fail('token', 'the memory service refused the token; run `quotemem doctor`');
    return fail('answer', `the memory service answered ${answer.status} ${codeOf(answer)}`);
  }
  wakeQueues(settings, full, QUIET, { sync: true });
  // The link is built here, on the address the listener check proved.
  const url = `${base}/console/#code=${code}`;
  if (canShowWindow(platform, full)) {
    const app = appWindowCommand(url, { platform, env: full, warn: (line) => err.write(`${line}\n`), ...browser });
    if (app && await launch(app.argv)) {
      out.write(`Opened the QuoteMem console in ${app.name}.\n`);
      return 0;
    }
    const opener = openerCommand(url, { platform, env: full, ...(browser.isFile ? { isFile: browser.isFile } : {}) });
    if (opener && await launch(opener)) {
      out.write('Opened the QuoteMem console in your browser.\n');
      return 0;
    }
  }
  report(reportOf('no-browser', known));
  out.write(`Open this link in a browser on this computer within a minute (it works once):\n${url}\n`);
  return 0;
}
