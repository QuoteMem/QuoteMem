// `quotemem setup --ui`: the setup page of the QuoteMem desktop app.
//
// For people without a terminal. It serves one page on 127.0.0.1 and opens
// it in an app window (as `quotemem open` does): the models and the key,
// a key check, the desktop apps to connect, and whether QuoteMem starts at
// sign-in. Save writes ~/.quotemem/service.env as `quotemem setup` does,
// connects the ticked apps (`quotemem install <app> --write`), sets the
// start at sign-in, starts the memory service, and then opens the console.
// The desktop app's page also uninstalls it (desktop.mjs uninstallDesktop on
// a Mac; on Windows it starts Uninstall QuoteMem.exe, which asks first).
//
// Guarding the page: it listens on 127.0.0.1 only, on a free port. Each
// request must name 127.0.0.1:<port> as its Host. The window gets a one-time
// code in the URL's fragment (which no request sends); the page trades it
// once, in a header, for the page's session code (the first /api/state), and
// every later /api/ request carries that one in the header. A code read from
// the browser's command line is then worth nothing. A POST must also come
// from the page's own origin. Keys are taken only from a POST body: never
// from the command line, never printed, never sent back to the page. The
// server stops after the console opens, after an uninstall, when the page
// is closed with "Close", or after 15 minutes without a request. A demo,
// check or save is never idle time, even during a long model download. "Close"
// also works while one runs: a check is ended with every process it started;
// a service that is starting goes on starting.
import { execFile, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { autostartState, keptFolders, setAutostart, transientPath, uninstallDesktop, uninstallTarget } from './desktop.mjs';
import { nodePath } from '../codex/install.mjs';
import { desktopEntry, detectApps, install } from './install.mjs';
import { downloadWait, modelDownload } from './local-model.mjs';
import { appWindowCommand, canShowWindow, cmdOpen, cmdStart, launchDetached, openerCommand } from './open.mjs';
import {
  CHAT_REASONING, DASHSCOPE_URL, DEFAULT_REVIEW, MODEL_STUDIO_CONSOLE, PRESETS, REVIEWS,
  addressOf, dropModels, fitsStore, keptLines, losesBudget, needsKey, nonKeys, useLocal,
  checkProblem, lastReport, presetOf, reviewOf, sameHost,
  runServiceCommand, savedKey, serialize, serviceSays, storeReview, validUrl, writeServiceEnv,
} from './service.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
const auto = await core('autostart.mjs');
const { resolveSettings } = await core('config.mjs');
const { powershellEnv, powershellPath } = await core('proc.mjs');

const { newer, readUpdate } = await core('release.mjs');
const ASSETS = path.join(here, 'setup-ui');
const downloads = JSON.parse(fs.readFileSync(path.join(ASSETS, 'desktop-assets.json'), 'utf8'));

export function desktopUpdate(env, release, platform = process.platform, arch = process.arch) {
  const report = readUpdate(auto.servicePaths(env).dir);
  const asset = downloads[`${platform}-${arch}`];
  if (!asset) return null;
  if (newer(report.latest, release)
      && ['available', 'ready', 'switching'].includes(report.state)) {
    if (report.blocked === 'permission') {
      return { version: report.latest, url: asset.replaceAll('{version}', report.latest) };
    }
    if (!report.blocked) return { version: report.latest };
  }
  const change = report.updated;
  if (change && change.to === release && newer(release, change.from)) {
    return { from: change.from, version: release };
  }
  return null;
}
const STATIC = {
  '/': ['index.html', 'text/html; charset=utf-8'],
  '/setup.js': ['setup.js', 'text/javascript; charset=utf-8'],
  '/setup.css': ['setup.css', 'text/css; charset=utf-8'],
  '/logo.svg': ['logo.svg', 'image/svg+xml'],
};
/** Idle time starts at the last answer or the end of the demo, whichever comes later. */
export const IDLE_MS = 15 * 60_000;
/**
 * How long a key check may take (the first one starts the bundled Python). While it downloads the
 * local model this counts anew, and a start with a local model has as long to load it.
 */
export const CHECK_MS = 180_000;
const LOOK_MS = 1000;
/** How long a check that was told to end, or whose output stays open, is waited for. */
const END_WAIT_MS = 2000;
const SIGNALS = ['SIGINT', 'SIGTERM', 'SIGHUP'];
/** `quotemem setup --ui` could open no window and has no terminal to print the link to. */
export const NO_WINDOW = 4;
const MAX_BODY = 64 * 1024;
const HEADER = 'x-quotemem-setup';
const REASONING = { high: CHAT_REASONING.high, off: CHAT_REASONING.off, default: CHAT_REASONING.none };
const STRUCTURED = new Set(['json_schema', 'json_object']);

export const SETUP_UI_USAGE = `usage: quotemem setup --ui [--no-open]

Opens the QuoteMem setup page in a window: the models and the key, a key
check, the apps to connect (WorkBuddy, Claude Desktop, Cursor; Cherry Studio
gets an entry to paste), and whether QuoteMem starts when you sign in (desktop
app only). Demo mode opens sample memories in a separate window and folder.
Save writes ~/.quotemem/service.env, connects the ticked apps,
starts the memory service and opens the console. In the desktop app the
page also has an Uninstall button (\`quotemem uninstall\` on a Mac; Uninstall
QuoteMem.exe on Windows). The page listens on 127.0.0.1 only and stops after
15 minutes without use. Time in the demo counts as use.
It exits 0 even if you close it without saving or
let it time out.
--no-open prints the page's link instead of opening a window (use it on this
computer; it works once). When no window opens and the output is not a
terminal, it exits 4 at once and prints no link.
`;

const printable = (value) => /^[\x20-\x7e]+$/.test(value) && value.trim() === value;
const text = (value) => (typeof value === 'string' ? value.trim() : '');

/** The data folder of the service that the saved settings start. */
const storeDir = (env, previous, paths) => auto.dataDirOf(auto.serviceEnvironment(env, previous), paths.dir);

/**
 * The service.env values a page form gives, over the saved ones: {values}
 * or {problems: [{field, code}]}. A key left empty keeps the saved key for
 * the same URL. A preset's two models share one key.
 * @param {object} form - {preset, key, chatUrl, chatModel, structured,
 *   reasoning, embedUrl, embedModel, chatKey, embedKey, review}.
 */
export function formValues(form, previous, { fixedReview = null } = {}) {
  const problems = [];
  const bad = (field, code) => problems.push({ field, code });
  const preset = text(form?.preset);
  const local = preset === 'local' || (preset === 'custom' && form.local === true);
  let values;
  if (PRESETS[preset]) {
    values = { ...PRESETS[preset].values };
    const key = text(form.key) || savedKey(previous, values, 'CHAT');
    if (!key) bad('key', 'missing');
    else if (!printable(key) || /\s/.test(key)) bad('key', 'invalid');
    values.QUOTEMEM_CHAT_API_KEY = key;
    if (!local) values.QUOTEMEM_EMBED_API_KEY = key;
  } else if (preset === 'custom') {
    values = {};
    const url = (field, name) => {
      const value = text(form[field]).replace(/\/+$/, '');
      if (!value) bad(field, 'missing');
      else if (!validUrl(value)) bad(field, 'url');
      else values[name] = value;
    };
    const name = (field, variable) => {
      const value = text(form[field]);
      if (!value) bad(field, 'missing');
      else if (!printable(value)) bad(field, 'invalid');
      else values[variable] = value;
    };
    url('chatUrl', 'QUOTEMEM_CHAT_BASE_URL');
    name('chatModel', 'QUOTEMEM_CHAT_MODEL');
    const structured = text(form.structured) || 'json_schema';
    if (!STRUCTURED.has(structured)) bad('structured', 'invalid');
    else values.QUOTEMEM_CHAT_STRUCTURED_OUTPUT = structured;
    const reasoning = text(form.reasoning) || 'default';
    if (!Object.hasOwn(REASONING, reasoning)) bad('reasoning', 'invalid');
    else values.QUOTEMEM_CHAT_REASONING = REASONING[reasoning];
    if (!local) {
      if (text(form.embedUrl)) url('embedUrl', 'QUOTEMEM_EMBED_BASE_URL');
      else if (values.QUOTEMEM_CHAT_BASE_URL) values.QUOTEMEM_EMBED_BASE_URL = values.QUOTEMEM_CHAT_BASE_URL;
      name('embedModel', 'QUOTEMEM_EMBED_MODEL');
    }
    // A saved pattern of reported model ids is kept for the same model at the same URL.
    if (previous.QUOTEMEM_CHAT_MODEL_PATTERN && previous.QUOTEMEM_CHAT_MODEL === values.QUOTEMEM_CHAT_MODEL && previous.QUOTEMEM_CHAT_BASE_URL === values.QUOTEMEM_CHAT_BASE_URL) {
      values.QUOTEMEM_CHAT_MODEL_PATTERN = previous.QUOTEMEM_CHAT_MODEL_PATTERN;
    }
    const chatKey = text(form.chatKey) || savedKey(previous, values, 'CHAT');
    const ownEmbedKey = text(form.embedKey) || savedKey(previous, values, 'EMBED');
    // The chat key serves both on one host: what is wrong with it is said once, at the chat key.
    const shared = !ownEmbedKey && (!text(form.embedUrl) || sameHost(addressOf(values, 'EMBED'), values.QUOTEMEM_CHAT_BASE_URL));
    const embedKey = shared ? chatKey : ownEmbedKey;
    for (const [field, key, variable] of [['chatKey', chatKey, 'QUOTEMEM_CHAT_API_KEY'], ['embedKey', embedKey, 'QUOTEMEM_EMBED_API_KEY']]) {
      if (local && field === 'embedKey') continue;
      if (!key && !needsKey(field === 'embedKey' ? addressOf(values, 'EMBED') : values.QUOTEMEM_CHAT_BASE_URL)) continue;
      const wrong = !key ? 'missing' : !printable(key) || /\s/.test(key) ? 'invalid' : null;
      if (wrong && field === 'embedKey' && shared) continue;
      if (wrong) bad(field, wrong);
      else values[variable] = key;
    }
  } else {
    bad('preset', 'invalid');
    return { problems };
  }
  if (local) useLocal(values);
  const review = text(form.review).toLowerCase() || fixedReview || reviewOf(previous) || DEFAULT_REVIEW;
  if (!Object.hasOwn(REVIEWS, review)) bad('review', 'invalid');
  else if (fixedReview && review !== fixedReview) bad('review', 'fixed');
  else values.QUOTEMEM_REVIEW = review;
  return problems.length > 0 ? { problems } : { values };
}

/** What the page shows when it opens: the saved settings without keys, apps, autostart. */
export function pageState(env, { release, node = nodePath(), autostart = {} } = {}) {
  const paths = auto.servicePaths(env);
  const previous = auto.readServiceEnv(env) ?? {};
  const saved = nonKeys(previous);
  const savedPreset = Object.keys(saved).length === 0 ? null : presetOf(saved) ?? 'custom';
  const fixedReview = storeReview(storeDir(env, previous, paths));
  const apps = detectApps({ node }).apps.map((app) => ({
    tool: app.tool, name: app.name, file: app.file, dir: app.dir, action: app.action,
    connected: app.connected, replaces: app.replaces, problem: app.problem, problemCode: app.code ?? null, rule: app.rule ?? null,
    snippet: JSON.stringify({ mcpServers: { quotemem: app.entry } }, null, 2),
  }));
  // WorkBuddy is the main app: when its folder is not found (not opened yet, or kept elsewhere)
  // the page still shows its entry, to add in WorkBuddy by hand.
  if (!apps.some((app) => app.tool === 'workbuddy')) {
    apps.unshift({
      tool: 'workbuddy', name: 'WorkBuddy', file: null, dir: null, action: 'snippet', missing: true,
      connected: false, replaces: false, problem: null, rule: null,
      snippet: JSON.stringify({ mcpServers: { quotemem: desktopEntry(node, { type: true }) } }, null, 2),
    });
  }
  const reasoning = Object.entries(REASONING).find(([, value]) => value === (saved.QUOTEMEM_CHAT_REASONING || CHAT_REASONING.none))?.[0] ?? 'default';
  return {
    version: release,
    update: desktopUpdate(env, release),
    platform: process.platform,
    envFile: paths.envFile,
    configured: auto.serviceConfigured(previous),
    saved: {
      preset: savedPreset,
      local: saved.QUOTEMEM_EMBED_PROVIDER === 'local',
      review: fixedReview ?? reviewOf(previous) ?? DEFAULT_REVIEW,
      reviewFixed: fixedReview !== null,
      hasKey: Boolean(previous.QUOTEMEM_CHAT_API_KEY),
      hasEmbedKey: Boolean(previous.QUOTEMEM_EMBED_API_KEY),
      chatUrl: previous.QUOTEMEM_CHAT_BASE_URL ?? '',
      chatModel: previous.QUOTEMEM_CHAT_MODEL ?? '',
      structured: saved.QUOTEMEM_CHAT_STRUCTURED_OUTPUT ?? 'json_schema',
      reasoning,
      embedUrl: previous.QUOTEMEM_EMBED_BASE_URL ?? '',
      embedModel: saved.QUOTEMEM_EMBED_PROVIDER === 'local' ? '' : previous.QUOTEMEM_EMBED_MODEL ?? '',
    },
    presets: Object.fromEntries(Object.entries(PRESETS).map(([name, preset]) => [name, {
      chatModel: preset.values.QUOTEMEM_CHAT_MODEL, embedModel: preset.values.QUOTEMEM_EMBED_MODEL, reasoning: preset.values.QUOTEMEM_CHAT_REASONING,
    }])),
    reviews: Object.keys(REVIEWS),
    keyUrl: MODEL_STUDIO_CONSOLE,
    dashscopeUrl: DASHSCOPE_URL,
    apps,
    autostart: autostartState({ env, ...autostart }),
    uninstall: uninstallState(env, node, autostart),
    // Run from inside the zip or the disk image: nothing may be saved that names these paths.
    transient: transientPath(node, { env }),
  };
}

/**
 * The page's Uninstall section, or null (no desktop app, a copy that goes
 * away, Linux): `trash` on a Mac (the apps to move to the Trash), `exe` on
 * Windows (the folder of Uninstall QuoteMem.exe); with the folders that stay.
 * @param {string} node - the Node running the page (a Mac app must run its own).
 * @param {{launcher?: string|null, platform?: string}} desktop - the desktop
 *   app to look at (the page's `autostart` option; default: this one).
 */
function uninstallState(env, node, { launcher, platform } = {}) {
  const target = uninstallTarget({ env, platform, launcher, node });
  if (!target) return null;
  return target.platform === 'darwin'
    ? { kind: 'trash', apps: [target.app, target.settings].filter(Boolean), ...keptFolders(env) }
    : { kind: 'exe', folder: target.folder, ...keptFolders(env) };
}

/** The page checks unsaved settings. Keep the service's detail for unknown failures. */
export function checkOutcome(report, code, stderr = '') {
  if (code === 0) return { ok: true };
  const detail = report?.upgrade ?? report?.message ?? report?.hint ?? auto.uvFailure(stderr);
  return {
    ok: false, ...checkProblem(report, code),
    detail: typeof detail === 'string' && !/[\p{C}\p{Zl}\p{Zp}]/u.test(detail) ? detail : '',
  };
}

// Windows: end a check and the processes it started, and no other. A process
// is one of them when its parent is, and it started after that parent (a
// process keeps the pid of a parent that ended long ago, and another program
// may have that pid now). Node holds the check until it sees it end, so until
// the stop (QUOTEMEM_CHECK_UNTIL) the pid was the check's own. Reads again
// after each stop, for a process one of them started meanwhile. Exit 3: the
// processes could not be read.
const END_CHECK_SCRIPT = [
  '$id = [int]$env:QUOTEMEM_CHECK_PID',
  '$from = Get-Date -Date $env:QUOTEMEM_CHECK_FROM',
  '$until = Get-Date -Date $env:QUOTEMEM_CHECK_UNTIL',
  '$done = $null',
  '$tree = @()',
  '$round = 0',
  `while ($round -lt 4 -and $tree.Count -lt 256) { ${[
    '$round = $round + 1',
    'try { $all = @(Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 6 -ErrorAction Stop | Where-Object { $_.CreationDate -ge $from -and (-not $done -or $_.CreationDate -le $done) }) } catch { exit 3 }',
    '$found = @()',
    `do { ${[
      '$ids = @($tree | ForEach-Object { $_.ProcessId })',
      '$new = @($all | Where-Object { $c = $_; ($ids -notcontains $c.ProcessId) -and ('
        + '(($c.ProcessId -eq $id -or $c.ParentProcessId -eq $id) -and $c.CreationDate -le $until)'
        + ' -or @($tree | Where-Object { $_.ProcessId -eq $c.ParentProcessId -and $c.CreationDate -ge $_.CreationDate }).Count -gt 0) })',
      '$tree += $new',
      '$found += $new',
    ].join('; ')} } while ($new.Count -gt 0)`,
    'if ($found.Count -eq 0) { break }',
    'Stop-Process -Id @($found | ForEach-Object { $_.ProcessId }) -Force -ErrorAction SilentlyContinue',
    '$done = Get-Date',
  ].join('; ')} }`,
].join('; ');

/**
 * End a check that runs since `from` (ms) and every process it started: its
 * process group on POSIX (it is started as the leader of one), its process
 * tree on Windows.
 */
function endCheck(child, from) {
  const { pid } = child;
  if (!Number.isInteger(pid)) return;
  if (process.platform === 'win32') {
    const at = (ms) => new Date(ms).toISOString();
    execFile(powershellPath(), ['-NoProfile', '-NonInteractive', '-Command', END_CHECK_SCRIPT], {
      env: { ...powershellEnv(), QUOTEMEM_CHECK_PID: String(pid), QUOTEMEM_CHECK_FROM: at(from - 1000), QUOTEMEM_CHECK_UNTIL: at(Date.now() + 1000) },
      timeout: 30_000, windowsHide: true,
    }, (error) => { if (error) child.kill(); });
    return;
  }
  const signal = (name) => { try { process.kill(-pid, name); return true; } catch { return false; } };
  if (signal('SIGTERM')) setTimeout(() => signal('SIGKILL'), END_WAIT_MS);
}

/**
 * Run `quotemem check` with `values` (not saved) through what runs the
 * service; the keys are only in the check's environment, and with the settings
 * locked they count before a choice made on the memory console. It answers
 * `timeoutMs` after the start, or after the last news of a download, at the
 * latest, and at once when `signal` aborts; then the check ends, with every
 * process it started (uvx leaves the work to a Python of its own, which would
 * keep the output open).
 */
export function runCheck(values, {
  env = process.env, release, timeoutMs = CHECK_MS, launcherOptions = {}, launcher: given, signal,
} = {}) {
  const previous = auto.readServiceEnv(env) ?? {};
  const runEnv = { ...auto.serviceEnvironment(env, { ...keptLines(previous, values), ...values }), QUOTEMEM_LOCK_SETTINGS: 'on' };
  delete runEnv.QUOTEMEM_FLUSHER_SETTINGS;
  const launcher = given ?? auto.serviceLauncher(runEnv, { release, ...launcherOptions });
  if (!launcher) return Promise.resolve({ ok: false, kind: 'runtime', model: null, what: 'no runtime', detail: 'Nothing can run the check: the QuoteMem app\'s Python is missing and uvx is not on PATH.' });
  const cwd = auto.servicePaths(env).dir;
  fs.mkdirSync(cwd, { recursive: true, mode: 0o700 });
  return new Promise((resolve) => {
    const posix = process.platform !== 'win32';
    const from = Date.now();
    let child;
    try {
      child = spawn(launcher.command, [...launcher.args, 'check'], {
        env: auto.launchEnvironment(launcher, runEnv), stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true, cwd, detached: posix,
      });
    } catch {
      resolve({ ok: false, kind: 'runtime', model: null, what: 'spawn failed', detail: 'The check could not be started.' });
      return;
    }
    const read = { stdout: '', stderr: '' };
    for (const stream of ['stdout', 'stderr']) {
      child[stream].on('data', (chunk) => {
        if (read[stream].length < 1 << 16) read[stream] += chunk.toString('utf8');
      });
    }
    let timer = null;
    let answered = false;
    const answer = (result) => {
      if (answered) return;
      answered = true;
      clearInterval(timer);
      signal?.removeEventListener('abort', stop);
      for (const name of SIGNALS) process.removeListener(name, interrupted);
      for (const stream of ['stdout', 'stderr']) child[stream].destroy();
      resolve(result);
    };
    const outcome = (exit) => checkOutcome(
      lastReport(read.stdout) ?? lastReport(read.stderr), exit, read.stderr);
    function stop() {
      if (answered) return;
      answer({ ...outcome(1), what: 'timeout' });
      if (child.exitCode === null && child.signalCode === null) endCheck(child, from);
    }
    // In its own process group the check does not get the terminal's Ctrl+C: end it, then this process.
    function interrupted(name) {
      stop();
      process.kill(process.pid, name);
    }
    const wait = downloadWait(runEnv, timeoutMs);
    timer = setInterval(() => { if (wait.over()) stop(); }, Math.min(LOOK_MS, timeoutMs));
    if (posix) for (const name of SIGNALS) process.once(name, interrupted);
    signal?.addEventListener('abort', stop, { once: true });
    if (signal?.aborted) stop();
    child.on('error', () => answer({ ok: false, kind: 'runtime', model: null, what: 'spawn failed', detail: 'The check could not be started.' }));
    const ended = (code, by) => answer(outcome(by ? 1 : code ?? 1));
    child.on('close', ended);
    // What it started may keep the output open after it ended: its answer is read by then.
    child.on('exit', (code, by) => { setTimeout(ended, END_WAIT_MS, code, by).unref(); });
  });
}

/** The demo gives setup one link through a pipe. Closing the other pipe ends it. */
export async function runSample({ env, release, signal, onClose, port = 0 }) {
  const { child } = await runServiceCommand('sample', ['--from-setup', '--port', String(port)], {
    env, release, stdio: ['pipe', 'pipe', 'ignore'],
  });
  if (!child) return null;
  return new Promise((resolve) => {
    let answer = '';
    const stop = () => child.stdin.end();
    const fail = () => {
      clearTimeout(timer);
      stop();
      resolve(null);
    };
    const timer = setTimeout(fail, CHECK_MS);
    child.once('error', fail);
    child.stdin.on('error', () => {}); // the process has already ended
    child.once('close', () => {
      signal.removeEventListener('abort', fail);
      clearTimeout(timer);
      onClose();
      resolve(null);
    });
    child.stdout.on('data', (chunk) => {
      answer += chunk.toString('utf8');
      if (answer.length > 256) return fail();
      if (!answer.includes('\n')) return;
      const url = answer.trim();
      const link = /^http:\/\/127\.0\.0\.1:(\d{1,5})\/console\/#city&code=[0-9a-f]{64}$/;
      const match = link.exec(url);
      if (!match || !Number(match[1]) || Number(match[1]) > 65535) return fail();
      clearTimeout(timer);
      resolve(url);
    });
    if (signal.aborted) fail();
    else signal.addEventListener('abort', fail, { once: true });
  });
}

/** A writable stream that keeps what is written (for the start and open messages). */
function collector() {
  const chunks = [];
  return { write(chunk) { chunks.push(String(chunk)); return true; }, text: () => chunks.join('').trim() };
}

/**
 * Save the page's form: service.env, the apps, the start at sign-in, then
 * start the memory service. One that runs is started again when the settings
 * changed or it uses models chosen on the memory console: setup is the later
 * word, so that choice is dropped (`drop`).
 * @param {{form: object, apps?: object, autostart?: boolean}} body - apps:
 *   {tool: {on: boolean, rule?: boolean}} for the detected apps.
 */
export async function saveSetup(body, {
  env = process.env, release, node = nodePath(), autostart = {}, start = cmdStart,
  drop = dropModels, progress,
} = {}) {
  if (transientPath(node, { env })) return { ok: false, transient: true };
  const paths = auto.servicePaths(env);
  const previous = auto.readServiceEnv(env) ?? {};
  const dataDir = storeDir(env, previous, paths);
  const store = fs.existsSync(path.join(dataDir, 'workspace'));
  const result = formValues(body?.form ?? {}, previous, { fixedReview: storeReview(dataDir) });
  if (result.problems) return { ok: false, problems: result.problems };
  if (!fitsStore(dataDir, result.values, previous)) {
    return { ok: false, problems: [{ field: 'preset', code: 'localBinding' }] };
  }
  const before = (() => {
    try { return fs.readFileSync(paths.envFile, 'utf8'); } catch { return null; }
  })();
  const textOut = serialize(result.values, previous);
  writeServiceEnv(paths, textOut);
  const changed = before !== textOut;

  const apps = [];
  const wanted = body?.apps && typeof body.apps === 'object' ? body.apps : {};
  for (const app of detectApps({ node }).apps) {
    if (app.action !== 'write') continue;
    const choice = wanted[app.tool];
    if (typeof choice?.on !== 'boolean') continue;
    // Only check for orphan hooks when there is no other MCP entry to replace.
    const checkHooks = app.tool === 'cursor' && !app.replaces;
    if (!choice.on && !app.connected && app.rule?.state !== 'ours' && !checkHooks) continue;
    const args = choice.on ? { rule: choice.rule !== false } : { remove: true };
    const outcome = install(app.tool, { write: true, node, args });
    if (!choice.on && outcome.ok && !outcome.removed) continue;
    const done = !outcome.ok ? 'failed' : choice.on ? 'connected' : 'removed';
    apps.push({ tool: app.tool, name: app.name, done, code: outcome.code, lines: outcome.lines });
  }

  let autostartResult = null;
  const state = autostartState({ env, ...autostart });
  if (typeof body?.autostart === 'boolean' && (state.supported || state.on || state.error)) {
    if (state.error || body.autostart !== state.current || (!body.autostart && state.on)) autostartResult = setAutostart(body.autostart, { env, ...autostart });
  }

  const { running } = auto.serviceState(env);
  const again = running && (changed || await choseModels(env));
  if (again) {
    try {
      await auto.stopService(env);
    } catch (error) {
      if (!error.path) throw error;
      const message = `Could not update ${error.path} (${error.code}).`;
      return {
        ok: false, saved: true, envFile: paths.envFile, apps, autostart: autostartResult,
        service: { code: 1, message },
      };
    }
  }
  const dropped = store && (again || !running) ? await drop(env, { release }) : { stay: false, budget: false };
  const out = collector();
  const err = collector();
  let reason = null; // why it did not start: a code the page has words for, and its facts
  const code = await start(env, {
    release, out, err, progress, report: (given) => { reason = given; },
  });
  return {
    ok: !apps.some((app) => app.done === 'failed') && autostartResult?.ok !== false,
    saved: true,
    envFile: paths.envFile,
    apps,
    autostart: autostartResult,
    service: { code, reason, message: (code === 0 ? out.text() : err.text()) || out.text() },
    modelsStay: dropped.stay,
    budgetGone: dropped.budget || losesBudget(previous, result.values),
  };
}

/** Whether the running service uses models chosen on the memory console, or does not say. */
async function choseModels(env) {
  const { status } = await serviceSays(resolveSettings({}, env), env);
  const models = status?.settings?.items?.find((item) => item.name === 'models');
  return !models || models.source === 'chosen';
}

/** Constant-time comparison of the page's code. */
function sameCode(given, code) {
  const a = Buffer.from(String(given ?? ''));
  const b = Buffer.from(code);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

const SECURITY_HEADERS = {
  'cache-control': 'no-store',
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'no-referrer',
  'x-frame-options': 'DENY',
  'content-security-policy': "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
};

/**
 * Start the setup page's server.
 * @returns {Promise<{url: string, port: number, code: string,
 *   done: Promise<{saved: boolean, uninstalled: boolean, failed?: boolean}>,
 *   close: Function}>} - done:
 *   whether the settings were saved, and whether the page uninstalled the app
 *   (on Windows: started Uninstall QuoteMem.exe).
 */
export async function startSetupServer({
  env = process.env, release, node = nodePath(), idleMs = IDLE_MS, port: wantedPort = 0, autostart = {},
  open = cmdOpen, start = cmdStart, check = runCheck, uninstall = uninstallDesktop, launch = launchDetached,
  sample = runSample,
} = {}) {
  const code = crypto.randomBytes(32).toString('hex');
  const session = crypto.randomBytes(32).toString('hex');
  let codeUsed = false;
  let port = 0;
  let saved = false;
  let uninstalled = false;
  let failed = false;
  let busy = false;
  let opening = null;
  let preview = null;
  const progress = (text) => { opening = text; };
  let closed = false;
  const closing = new AbortController(); // ends a check that still runs
  let finish;
  const done = new Promise((resolve) => { finish = resolve; });
  let idle = null;
  const server = http.createServer();
  const close = () => {
    closed = true;
    preview?.abort();
    closing.abort();
    clearTimeout(idle);
    server.close();
    server.closeAllConnections?.();
    finish({ saved, uninstalled, ...(failed ? { failed } : {}) });
  };
  const touch = () => {
    clearTimeout(idle);
    if (busy || preview || closed) return;
    idle = setTimeout(close, idleMs);
    idle.unref?.();
  };

  const send = (res, status, body, type = 'application/json; charset=utf-8') => {
    const data = typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body);
    res.writeHead(status, { ...SECURITY_HEADERS, 'content-type': type });
    res.end(data);
  };
  const readBody = (req) => new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY) {
        reject(Object.assign(new Error('too large'), { status: 413 }));
        req.destroy();
      } else chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'));
      } catch {
        reject(Object.assign(new Error('bad json'), { status: 400 }));
      }
    });
    req.on('error', reject);
  });

  server.on('request', async (req, res) => {
    const origin = `http://127.0.0.1:${port}`;
    if (req.headers.host !== `127.0.0.1:${port}`) return send(res, 421, { error: 'host' });
    const [pathname] = req.url.split('?', 1); // compared as sent: any other target is not found
    if (req.method === 'GET' && Object.hasOwn(STATIC, pathname)) {
      const [file, type] = STATIC[pathname];
      try {
        return send(res, 200, fs.readFileSync(path.join(ASSETS, file)), type);
      } catch {
        return send(res, 500, { error: 'asset' });
      }
    }
    if (!pathname.startsWith('/api/')) return send(res, 404, { error: 'not found' });
    const given = req.headers[HEADER];
    const isState = req.method === 'GET' && pathname === '/api/state';
    const byCode = isState && !codeUsed && sameCode(given, code);
    if (!byCode && !sameCode(given, session)) return send(res, 403, { error: 'code' });
    if (byCode) codeUsed = true;
    if (req.method === 'POST') {
      if (req.headers.origin !== origin) return send(res, 403, { error: 'origin' });
      if (!String(req.headers['content-type'] ?? '').startsWith('application/json')) return send(res, 415, { error: 'type' });
    }
    touch();
    try {
      if (isState) return send(res, 200, { ...pageState(env, { release, node, autostart }), session });
      if (req.method === 'GET' && pathname === '/api/progress') {
        return send(res, 200, { download: modelDownload(env), opening });
      }
      if (req.method !== 'POST') return send(res, 405, { error: 'method' });
      if (pathname === '/api/close') { // whatever runs
        await readBody(req);
        send(res, 200, { ok: true });
        setImmediate(close);
        return undefined;
      }
      if (busy) return send(res, 409, { error: 'busy' });
      busy = true;
      touch();
      try {
        const body = await readBody(req);
        if (!closed && pathname === '/api/sample') {
          if (!body || typeof body !== 'object' || Array.isArray(body)
              || Object.keys(body).length) {
            return send(res, 400, { error: 'body' });
          }
          preview?.abort();
          const current = new AbortController();
          preview = current;
          // The demo watches its page's status requests and exits when they stop.
          const onClose = () => {
            if (preview !== current) return;
            preview = null;
            touch();
          };
          let url;
          try {
            url = await sample({ env, release, signal: current.signal, onClose });
          } finally {
            if (!url) onClose();
          }
          return url ? send(res, 200, { url }) : send(res, 503, { error: 'sample' });
        }
        if (pathname === '/api/check') {
          const previous = auto.readServiceEnv(env) ?? {};
          const result = formValues(body?.form ?? {}, previous);
          if (result.problems) return send(res, 200, { ok: false, problems: result.problems });
          return send(res, 200, await check(result.values, { env, release, signal: closing.signal }));
        }
        if (pathname === '/api/save') {
          const result = await saveSetup(body, { env, release, node, autostart, start, progress });
          if (result.saved) {
            saved = true;
            failed = !result.ok;
          }
          return send(res, 200, result);
        }
        if (pathname === '/api/open') {
          const out = collector();
          const err = collector();
          let reason = null;
          const exit = await open(env, {
            release, out, err, progress, report: (given) => { reason = given; },
          });
          // Without a browser the command prints its one-time link and succeeds; this page opened nothing.
          const opened = exit === 0 && !reason;
          send(res, 200, { code: opened ? 0 : exit || 1, reason, message: opened ? out.text() : err.text() });
          if (opened) setImmediate(close);
          return undefined;
        }
        if (pathname === '/api/uninstall') {
          if (body?.confirm !== true) return send(res, 400, { error: 'confirm' });
          // What to uninstall is worked out here, never taken from the page.
          const target = uninstallTarget({ env, platform: autostart.platform, launcher: autostart.launcher, node });
          if (!target) return send(res, 409, { error: 'not-desktop' });
          if (target.platform === 'win32') {
            // Uninstall QuoteMem.exe asks, removes and shows its result; this page's node exits so
            // the folder can be deleted afterwards.
            const handedOff = await launch([target.uninstaller]);
            uninstalled = handedOff;
            failed = !handedOff;
            send(res, 200, { handedOff, folder: target.folder });
          } else {
            // The apps may be in the Trash now: the page's files cannot be read any more, so the
            // whole result goes in this answer and the server stops after it.
            const result = await uninstall(target, { env });
            uninstalled = result.code !== 1;
            failed = result.code !== 0;
            send(res, 200, result);
          }
          if (uninstalled) setImmediate(close);
          return undefined;
        }
        return send(res, 404, { error: 'not found' });
      } finally {
        opening = null;
        busy = false;
        touch();
      }
    } catch (error) {
      return send(res, error?.status ?? 500, { error: error?.status ? error.message : 'internal' });
    }
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(wantedPort, '127.0.0.1', resolve);
  });
  port = server.address().port;
  touch();
  return { url: `http://127.0.0.1:${port}/#k=${code}`, port, code, done, close };
}

/**
 * `quotemem setup --ui`.
 * @returns {Promise<number>} 1 for an unfinished change, 0 otherwise, or NO_WINDOW when
 *   no window opened and nobody reads the output.
 */
export async function cmdSetupUi(argv, { env = process.env, release, out = process.stdout, err = process.stderr, launch = launchDetached, platform = process.platform } = {}) {
  if (argv.includes('--help') || argv.includes('-h')) {
    out.write(SETUP_UI_USAGE);
    return 0;
  }
  const unknown = argv.filter((arg) => !['--ui', '--no-open'].includes(arg));
  if (unknown.length > 0) {
    err.write(`quotemem setup --ui: unknown option ${unknown[0]}\n${SETUP_UI_USAGE}`);
    return 2;
  }
  const unread = auto.serviceEnvProblem(env);
  if (unread) {
    err.write(`quotemem setup --ui: ${unread}\n`);
    return 1;
  }
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const full = hostEnv(env).env;
  const page = await startSetupServer({ env: full, release });
  let opened = false;
  if (!argv.includes('--no-open') && canShowWindow(platform, full)) {
    const app = appWindowCommand(page.url, { platform, env: full, warn: (line) => err.write(`${line}\n`) });
    if (app && await launch(app.argv)) opened = true;
    else {
      const opener = openerCommand(page.url, { platform, env: full });
      if (opener && await launch(opener)) opened = true;
    }
  }
  if (opened) out.write('The QuoteMem setup page is open.\n');
  else if (!argv.includes('--no-open') && !out.isTTY) {
    // Run by the desktop app, whose output goes to a log: nobody would see the link, and the
    // link must not sit in a log. Say so at once; the launcher shows a message.
    page.close();
    err.write('No browser window could be opened for the setup page; run `quotemem setup --ui --no-open` in a terminal for its link.\n');
    return NO_WINDOW;
  } else out.write(`Open this link in a browser on this computer (it works once):\n${page.url}\n`);
  return (await page.done).failed ? 1 : 0;
}
