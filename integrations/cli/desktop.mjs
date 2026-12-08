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
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
const { bundledRuntime } = await core('autostart.mjs');
const { homeDir, powershellEnv, powershellPath } = await core('proc.mjs');

/** The argument the sign-in entry passes to the launcher: Windows (QuoteMem.exe), macOS. */
export const SIGNIN_ARG = 'signin';
export const AUTOSTART_ARG = '--autostart';
/** Windows: the Run key (under HKCU) and the value QuoteMem writes there. */
export const RUN_KEY = 'Software\\Microsoft\\Windows\\CurrentVersion\\Run';
export const RUN_VALUE = 'QuoteMem';
/** macOS: the LaunchAgent's label (its file is <label>.plist). */
export const AGENT_LABEL = 'io.github.quotemem.start';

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
  const key = `HKCU:\\${RUN_KEY}`;
  const ps = (script, extra = {}) => execFileSync(powershellPath(env), ['-NoProfile', '-NonInteractive', '-Command', script], {
    env: { ...powershellEnv(env), QM_RUN_NAME: valueName, ...extra }, encoding: 'utf8', timeout: 30_000, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
  });
  return {
    read() {
      const out = ps(`$p = Get-ItemProperty -LiteralPath '${key}' -Name $env:QM_RUN_NAME -ErrorAction SilentlyContinue; if ($null -ne $p) { [Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$p.($env:QM_RUN_NAME)))) }`).trim();
      return out ? Buffer.from(out, 'base64').toString('utf8') : null;
    },
    write(data) {
      ps(`if (-not (Test-Path -LiteralPath '${key}')) { New-Item -Path '${key}' -Force | Out-Null }; New-ItemProperty -LiteralPath '${key}' -Name $env:QM_RUN_NAME -Value $env:QM_RUN_DATA -PropertyType String -Force | Out-Null`, { QM_RUN_DATA: data });
    },
    remove() {
      ps(`Remove-ItemProperty -LiteralPath '${key}' -Name $env:QM_RUN_NAME -ErrorAction SilentlyContinue`);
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
  <string>io.github.quotemem</string>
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

// ------------------------------------------------------------------- common

/**
 * Whether the desktop app starts at sign-in here.
 * @returns {{supported: boolean, on: boolean, target: string|null,
 *   launcher: string|null, current: boolean}} - `target`: the launcher the
 *   entry runs; `current`: it is this app's launcher.
 */
export function autostartState({ env = process.env, platform = process.platform, registry, launcher } = {}) {
  const own = launcher === undefined ? desktopLauncher({ env, platform }) : launcher;
  let target = null;
  if (platform === 'win32') {
    try {
      target = launcherOfRunValue((registry ?? windowsRegistry({ env })).read());
    } catch {
      target = null;
    }
  } else if (platform === 'darwin') {
    try {
      target = launcherOfAgent(fs.readFileSync(agentFile(env, platform), 'utf8'));
    } catch {
      target = null;
    }
  }
  const same = (a, b) => (platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b);
  return {
    supported: Boolean(own) && !transientPath(own, { env, platform }) && (platform === 'win32' || platform === 'darwin'),
    on: Boolean(target),
    target,
    launcher: own ?? null,
    current: Boolean(target && own && same(target, own)),
  };
}

/**
 * Turn the start at sign-in on (for this app's launcher) or off.
 * @returns {{ok: boolean, on: boolean, target: string|null, message: string}}
 */
export function setAutostart(on, { env = process.env, platform = process.platform, registry, launcher } = {}) {
  const own0 = launcher === undefined ? desktopLauncher({ env, platform }) : launcher;
  // A launcher in a place that goes away (transientPath) is never written into the sign-in entry.
  const own = own0 && !transientPath(own0, { env, platform }) ? own0 : null;
  if (platform !== 'win32' && platform !== 'darwin') return { ok: !on, on: false, target: null, message: 'Starting at sign-in is offered on Windows and macOS only.' };
  try {
    if (platform === 'win32') {
      const reg = registry ?? windowsRegistry({ env });
      if (on) {
        if (!own) return { ok: false, on: false, target: null, message: 'No QuoteMem desktop app was found to start at sign-in.' };
        reg.write(runCommand(own));
        return { ok: true, on: true, target: own, message: `QuoteMem starts when you sign in (${own}).` };
      }
      const data = reg.read();
      if (data !== null && !launcherOfRunValue(data)) return { ok: true, on: false, target: null, message: `The Run entry ${RUN_VALUE} does not start QuoteMem, so it is kept.` };
      if (data !== null) reg.remove();
      return { ok: true, on: false, target: null, message: 'QuoteMem no longer starts when you sign in.' };
    }
    const file = agentFile(env, platform);
    if (on) {
      if (!own) return { ok: false, on: false, target: null, message: 'No QuoteMem desktop app was found to start at sign-in.' };
      fs.mkdirSync(path.dirname(file), { recursive: true });
      const tmp = `${file}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, agentPlist(own), { mode: 0o644 });
      fs.renameSync(tmp, file);
      return { ok: true, on: true, target: own, message: `QuoteMem starts when you sign in (${file}).` };
    }
    let text = null;
    try { text = fs.readFileSync(file, 'utf8'); } catch { /* none */ }
    if (text !== null && !launcherOfAgent(text)) return { ok: true, on: false, target: null, message: `${file} is not QuoteMem's, so it is kept.` };
    if (text !== null) fs.rmSync(file, { force: true });
    return { ok: true, on: false, target: null, message: 'QuoteMem no longer starts when you sign in.' };
  } catch (error) {
    return { ok: false, on: !on, target: null, message: `Could not change the start at sign-in (${error?.code ?? error?.message ?? 'error'}).` };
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
    if (!state.supported && !state.on) out.write('autostart: not available (only the QuoteMem desktop app starts at sign-in)\n');
    else out.write(`autostart: ${state.on ? `on (${state.target}${state.current || !state.launcher ? '' : '; not this app'})` : 'off'}\n`);
    return 0;
  }
  const result = setAutostart(what === 'on', { env, platform, registry });
  (result.ok ? out : err).write(`${result.message}\n`);
  return result.ok ? 0 : 1;
}
