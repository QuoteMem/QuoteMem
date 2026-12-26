// The QuoteMem desktop app's start at sign-in, and `quotemem autostart`.
//
// The desktop app (the Windows zip's QuoteMem.exe, the macOS QuoteMem.app)
// starts the memory service when the user signs in, if the user turned that
// on in the setup page. The entry runs the app's own launcher, which starts
// the service and opens nothing:
// - Windows: the value `QuoteMem` of HKCU\Software\Microsoft\Windows\
//   CurrentVersion\Run, `"<QuoteMem.exe>" signin`;
// - macOS: ~/Library/LaunchAgents/io.github.quotemem.start.plist, which runs
//   `<QuoteMem.app>/Contents/MacOS/QuoteMem --autostart`.
// The launcher is the program the user opens: QUOTEMEM_LAUNCHER (the
// launcher sets it), else the one beside the app's bundled runtime.
// Turning it off removes only an entry that runs a QuoteMem launcher.
//
// It also uninstalls the Mac app (`quotemem uninstall`, the setup page's
// Uninstall button, `QuoteMem --remove`): the sign-in item, the app entries
// this app wrote, the service and its runtime record, then both apps to the
// Trash. Memories and settings stay. On Windows, Uninstall QuoteMem.exe does
// it (packaging/windows/launch.pyw); the setup page only starts that program.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { removeFile } from '../core/files.mjs';
import { writeFileAtomic } from '../core/lock.mjs';
import { removeConnected } from './install.mjs';
import { stopSucceeded } from './service.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
// Every module the uninstall needs is loaded here, at load time: once the app is in the Trash,
// the setup page's server keeps running from it but could load nothing more.
const { RUNTIME_FILE, bundledRuntime, dataDirOf, readServiceEnv, serviceEnvironment, servicePaths, stopService } = await core('autostart.mjs');
const { dropKeptEverywhere } = await core('history-kept.mjs');
const { shutdownLifecycle } = await core('lifecycle.mjs');
const { homeDir, powershellEnv, powershellPath } = await core('proc.mjs');

/** The argument the sign-in entry passes to the launcher: Windows (QuoteMem.exe), macOS. */
export const SIGNIN_ARG = 'signin';
export const AUTOSTART_ARG = '--autostart';
/** Windows: the Run key (under HKCU) and the value QuoteMem writes there. */
export const RUN_KEY = 'Software\\Microsoft\\Windows\\CurrentVersion\\Run';
export const RUN_VALUE = 'QuoteMem';
/** macOS: the LaunchAgent's label (its file is <label>.plist). */
export const AGENT_LABEL = 'io.github.quotemem.start';
/** macOS: the bundle ids of QuoteMem.app and QuoteMem Settings.app (packaging/macos/*.plist). */
export const APP_ID = 'io.github.quotemem';
export const SETTINGS_ID = 'io.github.quotemem.settings';
/** macOS: QuoteMem Settings.app, kept beside QuoteMem.app. */
export const SETTINGS_APP = 'QuoteMem Settings.app';
/** Windows: the uninstaller beside QuoteMem.exe. */
export const UNINSTALLER = 'Uninstall QuoteMem.exe';
/** `quotemem uninstall` exits: removed and both apps in the Trash; removed, but an app is
 *  still where it was (Finder shows it). A failed removal step exits 1 and moves nothing. */
export const UNINSTALLED = 0;
export const APPS_LEFT = 5;

export const AUTOSTART_USAGE = `usage: quotemem autostart on|off|status

Whether the QuoteMem desktop app starts the memory service when you sign in
(Windows: a Run entry; macOS: a LaunchAgent). Only the desktop app has it.
"off" removes only an entry that starts QuoteMem.
`;

const isFile = (file) => {
  try {
    return fs.statSync(file).isFile();
  } catch {
    return false;
  }
};

/**
 * The desktop app's launcher, the program the sign-in entry runs, or null
 * (no desktop app: autostart is not offered).
 * @param {{env?: object, platform?: string, bundle?: object|null}} [options]
 */
export function desktopLauncher({ env = process.env, platform = process.platform, bundle } = {}) {
  const given = String(env.QUOTEMEM_LAUNCHER ?? '').trim();
  const abs = platform === 'win32' ? path.win32.isAbsolute(given) : path.posix.isAbsolute(given);
  if (given && abs && isFile(given)) return given;
  const runtime = bundle === undefined ? bundledRuntime({ platform }) : bundle;
  if (!runtime) return null;
  if (platform === 'win32') {
    const exe = path.join(runtime.root, 'QuoteMem.exe');
    return isFile(exe) ? exe : null;
  }
  if (platform === 'darwin' && path.basename(runtime.root) === 'Resources' && path.basename(path.dirname(runtime.root)) === 'Contents') {
    const bin = path.join(path.dirname(runtime.root), 'MacOS', 'QuoteMem');
    return isFile(bin) ? bin : null;
  }
  return null;
}

/**
 * Whether `file` is in a place that goes away: Windows runs a program opened
 * inside a zip from a copy in the temp folder; macOS runs an app opened from
 * the disk image (/Volumes) or one it has not moved yet from a random
 * read-only copy (App Translocation). Paths written into other apps' files
 * or a sign-in entry would break there.
 */
export function transientPath(file, { env = process.env, platform = process.platform } = {}) {
  if (!file) return false;
  if (platform === 'darwin') return file.includes('/AppTranslocation/') || file.startsWith('/Volumes/');
  if (platform !== 'win32') return false;
  const lower = file.toLowerCase();
  const temps = [env.TEMP, env.TMP, env.LOCALAPPDATA && path.win32.join(env.LOCALAPPDATA, 'Temp')].filter(Boolean);
  return temps.some((dir) => lower.startsWith(`${dir.toLowerCase().replace(/[\\/]+$/, '')}\\`));
}

// ------------------------------------------------------------------ Windows
// The registry is read and written through PowerShell with the value passed
// in an environment variable and read back as base64, so a path with spaces,
// quotes or CJK characters survives whatever the console's code page is.

const runCommand = (exe) => `"${exe}" ${SIGNIN_ARG}`;

/** The launcher a Run value starts, when it is a QuoteMem launcher's entry; else null. */
export function launcherOfRunValue(data) {
  const match = /^"([^"]+)" (?:--)?(?:signin|autostart)$/.exec(String(data ?? '').trim());
  return match && /^quotemem\.exe$/i.test(path.win32.basename(match[1])) ? match[1] : null;
}

/** The Run key through PowerShell: read() (data or null), write(data), remove(). */
export function windowsRegistry({ env = process.env, valueName = RUN_VALUE } = {}) {
  const ps = (script, extra = {}) => execFileSync(powershellPath(env), ['-NoProfile', '-NonInteractive', '-Command', `$ErrorActionPreference = 'Stop'; ${script}`], {
    env: { ...powershellEnv(env), QM_RUN_NAME: valueName, ...extra }, encoding: 'utf8', timeout: 30_000, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
  });
  return {
    read() {
      const out = ps(`$key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('${RUN_KEY}'); if ($null -eq $key) { return }; try { $value = $key.GetValue($env:QM_RUN_NAME, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames); if ($null -ne $value) { [Console]::Out.Write(':' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$value))) } } finally { $key.Dispose() }`).trim();
      return out ? Buffer.from(out.slice(1), 'base64').toString('utf8') : null;
    },
    write(data) {
      ps(`$key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('${RUN_KEY}'); try { $key.SetValue($env:QM_RUN_NAME, $env:QM_RUN_DATA, [Microsoft.Win32.RegistryValueKind]::String) } finally { $key.Dispose() }`, { QM_RUN_DATA: data });
    },
    remove() {
      ps(`$key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('${RUN_KEY}', $true); if ($null -eq $key) { return }; try { $key.DeleteValue($env:QM_RUN_NAME, $false) } finally { $key.Dispose() }`);
    },
  };
}

// -------------------------------------------------------------------- macOS

const xml = (text) => String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const unxml = (text) => String(text).replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;/g, "'").replace(/&amp;/g, '&');

/** The LaunchAgent file. */
export function agentFile(env = process.env, platform = process.platform) {
  return path.join(homeDir(env, platform), 'Library', 'LaunchAgents', `${AGENT_LABEL}.plist`);
}

/** The LaunchAgent that runs `launcher --autostart` at sign-in. */
export function agentPlist(launcher) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${AGENT_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${xml(launcher)}</string>
    <string>${AUTOSTART_ARG}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>ProcessType</key>
  <string>Interactive</string>
  <key>AbandonProcessGroup</key>
  <true/>
  <key>AssociatedBundleIdentifiers</key>
  <string>${APP_ID}</string>
</dict>
</plist>
`;
}

/** The launcher a LaunchAgent file of ours runs, else null. */
export function launcherOfAgent(text) {
  if (typeof text !== 'string' || !text.includes(`<string>${AGENT_LABEL}</string>`)) return null;
  const match = /<key>ProgramArguments<\/key>\s*<array>\s*<string>([^<]*)<\/string>/.exec(text);
  return match ? unxml(match[1]) : null;
}

function readAgent(file) {
  try {
    return fs.readFileSync(file, 'utf8');
  } catch (error) {
    if (error?.code === 'ENOENT') return null;
    throw error;
  }
}

function autostartError(action, error) {
  const reason = String(error?.stderr ?? '').trim().split(/\r?\n/, 1)[0] || error?.message || error?.code || 'error';
  return `Could not ${action} the start at sign-in (${reason}).`;
}

// ------------------------------------------------------------------- common

/**
 * Whether the desktop app starts at sign-in here.
 * @returns {{supported: boolean, on: boolean, target: string|null,
 *   launcher: string|null, current: boolean, error?: string}} - `target`: the launcher the
 *   entry runs; `current`: it is this app's launcher.
 */
export function autostartState({ env = process.env, platform = process.platform, registry, launcher } = {}) {
  const own = launcher === undefined ? desktopLauncher({ env, platform }) : launcher;
  let target = null;
  let error;
  try {
    if (platform === 'win32') {
      target = launcherOfRunValue((registry ?? windowsRegistry({ env })).read());
    } else if (platform === 'darwin') {
      target = launcherOfAgent(readAgent(agentFile(env, platform)));
    }
  } catch (cause) {
    error = autostartError('read', cause);
  }
  const same = (a, b) => (platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b);
  return {
    supported: Boolean(own) && !transientPath(own, { env, platform }) && (platform === 'win32' || platform === 'darwin'),
    on: Boolean(target),
    target,
    launcher: own ?? null,
    current: Boolean(target && own && same(target, own)),
    ...(error ? { error } : {}),
  };
}

/**
 * Turn the start at sign-in on (for this app's launcher) or off.
 * @returns {{ok: boolean, on: boolean, target: string|null, code?: string, message: string}} -
 *   `code`: on, off, kept, no-app or unsupported, for the setup page's own words (setup-ui/setup.js,
 *   `autostart-<code>`); none when the system refused (`message` says why).
 */
export function setAutostart(on, { env = process.env, platform = process.platform, registry, launcher } = {}) {
  const own0 = launcher === undefined ? desktopLauncher({ env, platform }) : launcher;
  // A launcher in a place that goes away (transientPath) is never written into the sign-in entry.
  const own = own0 && !transientPath(own0, { env, platform }) ? own0 : null;
  if (platform !== 'win32' && platform !== 'darwin') return { ok: !on, on: false, target: null, code: 'unsupported', message: 'Starting at sign-in is offered on Windows and macOS only.' };
  try {
    if (platform === 'win32') {
      const reg = registry ?? windowsRegistry({ env });
      if (on) {
        if (!own) return { ok: false, on: false, target: null, code: 'no-app', message: 'No QuoteMem desktop app was found to start at sign-in.' };
        reg.write(runCommand(own));
        return { ok: true, on: true, target: own, code: 'on', message: `QuoteMem starts when you sign in (${own}).` };
      }
      const data = reg.read();
      if (data !== null && !launcherOfRunValue(data)) return { ok: true, on: false, target: null, code: 'kept', message: `The Run entry ${RUN_VALUE} does not start QuoteMem, so it is kept.` };
      if (data !== null) reg.remove();
      return { ok: true, on: false, target: null, code: 'off', message: 'QuoteMem no longer starts when you sign in.' };
    }
    const file = agentFile(env, platform);
    if (on) {
      if (!own) return { ok: false, on: false, target: null, code: 'no-app', message: 'No QuoteMem desktop app was found to start at sign-in.' };
      fs.mkdirSync(path.dirname(file), { recursive: true });
      writeFileAtomic(file, agentPlist(own), { mode: 0o644 });
      return { ok: true, on: true, target: own, code: 'on', message: `QuoteMem starts when you sign in (${file}).` };
    }
    const text = readAgent(file);
    if (text !== null && !launcherOfAgent(text)) return { ok: true, on: false, target: null, code: 'kept', message: `${file} is not QuoteMem's, so it is kept.` };
    if (text !== null) removeFile(file);
    return { ok: true, on: false, target: null, code: 'off', message: 'QuoteMem no longer starts when you sign in.' };
  } catch (error) {
    return { ok: false, on: !on, target: null, message: autostartError('change', error) };
  }
}

/** `quotemem autostart on|off|status`. */
export function cmdAutostart(argv, { env = process.env, out = process.stdout, err = process.stderr, platform = process.platform, registry } = {}) {
  const [what, ...rest] = argv;
  if (what === '--help' || what === '-h') {
    out.write(AUTOSTART_USAGE);
    return 0;
  }
  if (!['on', 'off', 'status'].includes(what) || rest.length > 0) {
    err.write(AUTOSTART_USAGE);
    return 2;
  }
  if (what === 'status') {
    const state = autostartState({ env, platform, registry });
    if (state.error) {
      err.write(`${state.error}\n`);
      return 1;
    }
    if (!state.supported && !state.on) out.write('autostart: not available (only the QuoteMem desktop app starts at sign-in)\n');
    else out.write(`autostart: ${state.on ? `on (${state.target}${state.current || !state.launcher ? '' : '; not this app'})` : 'off'}\n`);
    return 0;
  }
  const result = setAutostart(what === 'on', { env, platform, registry });
  (result.ok ? out : err).write(`${result.message}\n`);
  return result.ok ? 0 : 1;
}

// ---------------------------------------------------------------- uninstall

export const UNINSTALL_USAGE = `usage: quotemem uninstall [--json | --summary]

Uninstalls the desktop app this runs from, as the Uninstall button of
QuoteMem Settings does, without asking: it turns
the start at sign-in off, takes QuoteMem out of the apps and agents it
connected (\`quotemem install --remove --all --write\`), stops the
memory service it started and deletes its runtime record. On macOS it also
moves QuoteMem and QuoteMem Settings to the Trash. The start at sign-in and service of
another QuoteMem copy are kept. Memories and settings stay. --json prints
the report as JSON; --summary prints a short Chinese and English summary
for a dialog (the details go to stderr).
Exits 0 when done, 1 when a step failed (nothing is moved to the Trash), and
${APPS_LEFT} when an app could not be moved (Finder then shows it to drag).
`;

const realPath = (file) => {
  try {
    return fs.realpathSync(file);
  } catch {
    return path.resolve(file);
  }
};
const samePath = (a, b) => a === b || realPath(a) === realPath(b);
const exists = (file) => {
  try {
    fs.lstatSync(file);
    return true;
  } catch (error) {
    return error.code !== 'ENOENT';
  }
};

/** The CFBundleIdentifier of the app bundle `app` (its XML Info.plist), else null. */
function bundleId(app) {
  try {
    const text = fs.readFileSync(path.join(app, 'Contents', 'Info.plist'), 'utf8');
    return /<key>CFBundleIdentifier<\/key>\s*<string>([^<]*)<\/string>/.exec(text)?.[1] ?? null;
  } catch {
    return null;
  }
}

/**
 * The desktop app `quotemem uninstall` and the setup page would uninstall,
 * or null: no desktop app (npm, uvx), a copy that goes away
 * (transientPath), another system, an app whose bundle id is not
 * QuoteMem's (a folder that cannot be identified is never trashed), or, on
 * a Mac, an app whose own Node is not `node` (the Node running this): only
 * the app this runs from is uninstalled.
 * @returns {{platform: 'darwin', app: string, settings: string|null, launcher: string, node: string}
 *   | {platform: 'win32', folder: string, uninstaller: string} | null} - `settings`:
 *   QuoteMem Settings.app beside QuoteMem.app, else null; `node`: the app's Node.
 */
export function uninstallTarget({ env = process.env, platform = process.platform, launcher, node = process.execPath } = {}) {
  const own = launcher === undefined ? desktopLauncher({ env, platform }) : launcher;
  if (!own || transientPath(own, { env, platform })) return null;
  if (platform === 'win32') {
    const folder = path.dirname(own);
    const uninstaller = path.join(folder, UNINSTALLER);
    return isFile(uninstaller) ? { platform, folder, uninstaller } : null;
  }
  if (platform !== 'darwin') return null;
  const app = path.dirname(path.dirname(path.dirname(own)));
  if (path.extname(app) !== '.app' || path.basename(path.dirname(own)) !== 'MacOS' || bundleId(app) !== APP_ID) return null;
  const ownNode = path.join(app, 'Contents', 'Resources', 'node', 'bin', 'node');
  if (!samePath(node, ownNode)) return null;
  const settings = path.join(path.dirname(app), SETTINGS_APP);
  return { platform, app, settings: bundleId(settings) === SETTINGS_ID ? settings : null, launcher: own, node: ownNode };
}

/** The folders an uninstall keeps: ~/.quotemem (settings) and the service's data folder. */
export function keptFolders(env = process.env) {
  const settingsDir = servicePaths(env).dir;
  return { settingsDir, dataDir: dataDirOf(serviceEnvironment(env, readServiceEnv(env) ?? {}), settingsDir) };
}

/** The Python ~/.quotemem/runtime.json names ('' when none). */
function recordedPython(file) {
  try {
    const python = JSON.parse(fs.readFileSync(file, 'utf8'))?.python;
    return typeof python === 'string' ? python : '';
  } catch {
    return '';
  }
}

// Moves each file to the Trash with NSFileManager (no Apple Event to Finder, so macOS asks for
// no Automation permission) and prints [{file, ok, why?}] as JSON.
export const TRASH_SCRIPT = `ObjC.import('Foundation');
function run(argv) {
  const files = $.NSFileManager.defaultManager;
  return JSON.stringify(argv.map((file) => {
    const error = Ref();
    const ok = files.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(file), null, error);
    return ok ? { file, ok: true }
      : { file, ok: false, why: error[0] ? ObjC.unwrap(error[0].localizedDescription) : 'failed' };
  }));
}`;

/**
 * Move `files` to the Trash (macOS). Each file's outcome; when osascript
 * fails, every file failed.
 * @returns {{file: string, ok: boolean, why?: string}[]}
 */
export function trashBundles(files, { run = execFileSync } = {}) {
  try {
    const out = run('/usr/bin/osascript', ['-l', 'JavaScript', '-e', TRASH_SCRIPT, ...files], {
      encoding: 'utf8', timeout: 60_000, stdio: ['ignore', 'pipe', 'pipe'],
    });
    const results = JSON.parse(out);
    return files.map((file) => results.find((result) => result?.file === file) ?? { file, ok: false, why: 'no answer' });
  } catch (error) {
    const why = String(error?.stderr || error?.message || 'osascript failed').trim().split('\n').at(-1);
    return files.map((file) => ({ file, ok: false, why }));
  }
}

/** Show `files` selected in a Finder window, to drag to the Trash (macOS). */
export function revealBundles(files, { run = execFileSync } = {}) {
  try {
    run('/usr/bin/open', ['-R', ...files], { timeout: 15_000, stdio: 'ignore' });
  } catch {
    // The page and the command say where the app is.
  }
}

/**
 * Uninstall the desktop app `target` (uninstallTarget). Every removal
 * step is tried: the sign-in item (kept when it starts another QuoteMem copy
 * that still exists), the app entries the app's Node (target.node) wrote,
 * the service this app started, and runtime.json when it names this app's Python. Only
 * when all of them succeeded are QuoteMem Settings.app and QuoteMem.app
 * moved to the Trash; an app whose folder this user cannot change, or whose
 * move fails, stays and Finder shows it. An app no longer where it was
 * counts as moved, whatever the move answered. ~/.quotemem and the data
 * folder are never touched.
 * @returns {Promise<{code: number, steps: {step: string, ok: boolean, kept: string|null,
 *   lines: string[]}[], trashed: string[], left: {path: string, why: string}[],
 *   notes: string[], settingsDir: string, dataDir: string}>} - step:
 *   autostart, apps, service, runtime; code: 0, 1 (a step failed) or APPS_LEFT;
 *   notes: `settings-elsewhere` when QuoteMem Settings.app was not beside the app.
 */
export async function uninstallDesktop(target, {
  env = process.env, stop = stopService, trash = trashBundles, reveal = revealBundles, registry, waitMs,
} = {}) {
  const bundle = target.platform === 'win32' ? target.folder : target.app;
  const ownPython = target.platform === 'win32'
    ? path.join(bundle, 'python', 'python.exe')
    : path.join(bundle, 'Contents', 'Resources', 'python', 'bin', 'python3');
  const report = await shutdownLifecycle(servicePaths(env).dir, { bundle, env, runtime: ownPython, retire: true, waitMs }, async (workers, verify, deadline) => {
    const service = await stop(env, { runtime: ownPython, release: null, deadline });
    if (workers) return { error: workers };
    if (stopSucceeded(service)) {
      const error = await verify();
      if (error) return { error };
    }
    return removeDesktop(target, { env, trash, reveal, registry, ownPython, service });
  });
  if (!report.error) return report;
  return {
    code: 1, steps: [{ step: 'workers', ok: false, kept: null, lines: [report.error] }],
    trashed: [], left: [], notes: [], ...keptFolders(env),
  };
}

function removeDesktop(target, { env, trash, reveal, registry, ownPython, service }) {
  const { platform } = target;
  const steps = [];
  const step = (name, ok, lines, kept = null) => steps.push({ step: name, ok, kept, lines });

  const signin = autostartState({ env, platform, launcher: target.launcher, registry });
  if (signin.error) step('autostart', false, [signin.error]);
  else if (signin.on && !signin.current && isFile(signin.target)) step('autostart', true, [`The start at sign-in runs another QuoteMem (${signin.target}); it is kept.`], signin.target);
  else {
    const result = setAutostart(false, { env, platform, launcher: target.launcher, registry });
    step('autostart', result.ok, [result.message]);
  }

  const apps = removeConnected({ write: true });
  step('apps', apps.ok, apps.lines);

  const record = path.join(servicePaths(env).dir, RUNTIME_FILE);
  const python = recordedPython(record);
  const ours = Boolean(python) && samePath(python, ownPython);
  const stopped = stopSucceeded(service);
  step('service', stopped, [service.message, ...(stopped ? [] : ['Close the QuoteMem memory service, then try again.'])], service.kept);

  if (ours) {
    try {
      removeFile(record);
      step('runtime', true, [`Deleted ${record}.`]);
    } catch (error) {
      step('runtime', false, [`Could not delete ${record} (${error?.code ?? error?.message ?? 'error'}).`]);
    }
  }

  if (stopped && !steps.some((item) => !item.ok)) {
    const folders = new Set([path.join(homeDir(env), '.quotemem')]);
    if (env.QUOTEMEM_STATE_DIR) folders.add(path.resolve(env.QUOTEMEM_STATE_DIR));
    for (const folder of folders) {
      const dir = path.join(folder, 'forgotten');
      try {
        for (const file of fs.readdirSync(dir)) {
          const owner = file.slice(0, 16);
          if (owner.length === 16 && [...owner].every((c) => '0123456789abcdef'.includes(c))
              && [owner + '.json', owner + '.time.json'].includes(file)) {
            const target = path.join(dir, file);
            try {
              removeFile(target);
            } catch (error) {
              step('apps', false, [`Could not remove ${target} (${error.code ?? 'error'}).`]);
            }
          }
        }
      } catch (error) {
        if (error.code !== 'ENOENT') {
          step('apps', false, [`Could not read ${dir} (${error.code ?? 'error'}).`]);
        }
      }
    }
    // The ranges kept for old chat messages (history-kept.mjs) go with the apps.
    for (const file of dropKeptEverywhere(path.join(homeDir(env), '.quotemem'), env)) {
      step('apps', false, [`Could not clear plugin history: ${file}`]);
    }
  }

  const trashed = [];
  const left = [];
  const notes = platform === 'darwin' && !target.settings ? ['settings-elsewhere'] : [];
  const failed = steps.some((item) => !item.ok);
  if (!failed && platform === 'darwin') {
    const movable = [];
    for (const bundle of [target.settings, target.app].filter(Boolean)) {
      try {
        fs.accessSync(path.dirname(bundle), fs.constants.W_OK);
        movable.push(bundle);
      } catch {
        left.push({ path: bundle, why: 'not-writable' });
      }
    }
    // A bundle that is gone was moved, whatever the script answered (it may have failed after
    // moving one); Finder is shown only what is still there.
    const answers = movable.length > 0 ? trash(movable) : [];
    for (const bundle of movable) {
      const answer = answers.find((item) => item.file === bundle);
      if (!exists(bundle)) trashed.push(bundle);
      else left.push({ path: bundle, why: answer?.why ?? 'failed' });
    }
    const shown = left.map((item) => item.path).filter(exists);
    if (shown.length > 0) reveal(shown);
  }
  const code = failed ? 1 : left.length > 0 ? APPS_LEFT : UNINSTALLED;
  return { code, steps, trashed, left, notes, ...keptFolders(env) };
}

const STEP_NAMES = { autostart: 'sign-in', apps: 'apps', service: 'service', runtime: 'runtime record', workers: 'background programs' };

/** The report of uninstallDesktop as lines for a terminal or a log. */
export function uninstallLines(report) {
  const lines = [];
  for (const item of report.steps) lines.push(...item.lines.map((line, i) => (i === 0 ? `${STEP_NAMES[item.step] ?? item.step}: ${line}` : `  ${line}`)));
  if (report.code === 1) lines.push(`Not finished: ${report.steps.filter((item) => !item.ok).map((item) => STEP_NAMES[item.step] ?? item.step).join(', ')} failed, so nothing was moved to the Trash.`);
  for (const file of report.trashed) lines.push(`Moved to the Trash: ${file}`);
  for (const item of report.left) lines.push(`Not moved to the Trash (${item.why === 'not-writable' ? 'you cannot change its folder' : item.why}): ${item.path}. Finder shows it: drag it to the Trash.`);
  if (report.notes.includes('settings-elsewhere')) lines.push('QuoteMem Settings was not beside QuoteMem; if you keep it elsewhere, drag it to the Trash.');
  lines.push(`Your memories and settings stay in ${report.settingsDir} and ${report.dataDir}.`);
  return lines;
}

const STEP_NAMES_ZH = { autostart: '登录项', apps: '已连接的应用', service: '记忆服务', runtime: '运行记录', workers: '后台程序' };

/**
 * The report of uninstallDesktop for the dialog of `QuoteMem --remove`: in
 * Chinese, a blank line, then in English. It names what was kept for another
 * QuoteMem copy, which apps went to the Trash and which stayed.
 */
export function uninstallSummary(report) {
  const zh = [];
  const en = [];
  const names = (paths) => paths.map((file) => path.basename(file, '.app'));
  if (report.code === 1) {
    const failed = report.steps.filter((item) => !item.ok).map((item) => item.step);
    zh.push(`QuoteMem 没能完成卸载（未能修改：${failed.map((name) => STEP_NAMES_ZH[name] ?? name).join('、')}），因此没有移到废纸篓。详情见 ~/.quotemem/launch.log。可以再试一次。`);
    en.push(`QuoteMem could not finish uninstalling (it could not change: ${failed.map((name) => STEP_NAMES[name] ?? name).join(', ')}), so nothing was moved to the Trash. See ~/.quotemem/launch.log. You can try again.`);
    en.push(...report.steps.filter((item) => !item.ok).flatMap((item) => item.lines));
  } else {
    const kept = (name) => report.steps.find((item) => item.step === name)?.kept ?? null;
    const signin = kept('autostart');
    const service = kept('service');
    const done = report.code === UNINSTALLED;
    zh.push(`QuoteMem ${done ? '已卸载：' : ''}已从${signin ? '' : '登录项和'}已连接的应用中移除${service ? '' : '，记忆服务已停止'}。`);
    en.push(`QuoteMem ${done ? 'is uninstalled: it ' : ''}is out of ${signin ? '' : 'sign-in and '}the connected apps${service ? '' : ', and the memory service is stopped'}.`);
    if (signin) {
      zh.push(`登录时启动的是另一个 QuoteMem（${signin}），保持不变。`);
      en.push(`The start at sign-in runs another QuoteMem (${signin}); it is kept.`);
    }
    if (service) {
      zh.push(`记忆服务由另一个 QuoteMem（${service}）运行，仍在运行。`);
      en.push(`The memory service runs from another QuoteMem (${service}) and keeps running.`);
    }
    if (report.trashed.length > 0) {
      zh.push(`已移到废纸篓：${names(report.trashed).join('、')}。`);
      en.push(`Moved to the Trash: ${names(report.trashed).join(', ')}.`);
    }
    if (report.left.length > 0) {
      zh.push(`没能移到废纸篓：${names(report.left.map((item) => item.path)).join('、')}。Finder 窗口里显示了它：请把它拖到废纸篓（Finder 可能要求输入管理员密码）。`);
      en.push(`Not moved to the Trash: ${names(report.left.map((item) => item.path)).join(', ')}. A Finder window shows it: drag it to the Trash (Finder may ask for an administrator's password).`);
    }
    if (report.notes.includes('settings-elsewhere')) {
      zh.push('QuoteMem Settings 不在 QuoteMem 旁边；如果放在别处，请自己把它拖到废纸篓。');
      en.push('QuoteMem Settings was not beside QuoteMem; if you keep it elsewhere, drag it to the Trash.');
    }
  }
  zh.push(`记忆和设置保留在 ${report.settingsDir} 和 ${report.dataDir}。`);
  en.push(`Your memories and settings stay in ${report.settingsDir} and ${report.dataDir}.`);
  return `${zh.join('')}\n\n${en.join(' ')}`;
}

/** What removes the npm package: three commands, and what each tool keeps of its own. */
export const NPM_UNINSTALL = `Run this command from the installed QuoteMem desktop app. To remove the npm package, run:
  quotemem stop
  quotemem install --remove --all --write     # its entries in your agents' and apps' files
  npm uninstall -g quotemem
A plugin that an agent installed itself is removed there; \`quotemem install <tool> --remove\` says how.
Your memories and settings stay.
`;

/** `quotemem uninstall [--json | --summary]`. */
export async function cmdUninstall(argv, { env = process.env, out = process.stdout, err = process.stderr, platform = process.platform, node = process.execPath, uninstall = uninstallDesktop } = {}) {
  if (argv.includes('--help') || argv.includes('-h')) {
    out.write(UNINSTALL_USAGE);
    return 0;
  }
  if (argv.length > 1 || argv.some((arg) => arg !== '--json' && arg !== '--summary')) {
    err.write(UNINSTALL_USAGE);
    return 2;
  }
  const target = uninstallTarget({ env, platform, node });
  if (!target) {
    err.write(NPM_UNINSTALL);
    return 2;
  }
  const windows = target.platform === 'win32';
  const launcher = windows ? path.join(target.folder, 'QuoteMem.exe') : null;
  if (windows && !samePath(node, path.join(target.folder, 'node', 'node.exe'))) {
    err.write(`Use ${UNINSTALLER} from the QuoteMem folder.\n`);
    return 2;
  }
  const report = await uninstall(windows ? { ...target, launcher, node } : target, { env });
  if (argv[0] === '--json') out.write(`${JSON.stringify(report, null, 2)}\n`);
  else if (argv[0] === '--summary') {
    err.write(`${uninstallLines(report).join('\n')}\n`);
    out.write(`${uninstallSummary(report)}\n`);
  } else (report.code === 1 ? err : out).write(`${uninstallLines(report).join('\n')}\n`);
  return report.code;
}
