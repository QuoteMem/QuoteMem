// Release preparation has no authority to stop the service or publish update.json.
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import {
  BUNDLED_PYTHON_ARGS, RUNTIME_FILE, bundledRuntime, recordedRuntime, serviceEnvironment,
  serviceLauncher, wantsTrayExtra, writeRuntimeRecord,
} from './autostart.mjs';
import { checkParents, removeTree } from './files.mjs';
import { flushFolder, readJson } from './lock.mjs';
import { fetchRelease } from './registry.mjs';
import { isVersion, reusableRelease, sealRelease } from './release.mjs';

export function refused(code) {
  return Object.assign(new Error(code), { code });
}

export function installedApp(dir, env, appRoot) {
  // An outside worker has moved away from the bundle. On a first launch there
  // may be no runtime.json yet. A missing app never permits a fallback to uv.
  if (appRoot !== undefined) {
    if (!path.isAbsolute(appRoot)) throw refused('permission');
    const app = bundledRuntime({ from: path.join(appRoot, 'app', 'integrations', 'core') });
    if (app?.root !== appRoot) throw refused('permission');
    return app;
  }
  const bundle = bundledRuntime();
  if (bundle) return bundle;
  const saved = readJson(path.join(dir, RUNTIME_FILE));
  if (!isVersion(saved?.release) || !recordedRuntime(env, { release: saved.release })) return null;
  const { python, node, cli } = saved;
  const root = path.resolve(path.dirname(python), process.platform === 'win32' ? '..' : '../..');
  return { root, python, node, cli, release: saved.release };
}

// The desktop module ships with the desktop updater. Its absence never selects uv.
export async function desktopModule() {
  const file = path.join(path.dirname(fileURLToPath(import.meta.url)), 'desktop-update.mjs');
  if (!fs.existsSync(file)) throw refused('permission');
  return import(pathToFileURL(file).href);
}

async function desktop(action, context) {
  const { desktopUpdate } = await desktopModule();
  return desktopUpdate(action, context);
}

/** The two release layouts have the same preparation and recovery operations. */
export async function releaseAction(action, context) {
  const { dir, to, from, runtime, env } = context;
  const packageDir = path.join(dir, 'releases', to);
  if (action === 'prepare') {
    const staged = runtime ? await desktop(action, { ...context, packageDir }) : null;
    if (runtime && !staged?.python) throw refused('permission');
    return inspectStore({ ...context, runtime: staged }, true);
  }
  if (action === 'recover') return inspectStore(context, false);
  if (!runtime) return;
  const installed = await desktop(action, { ...context, packageDir });
  if (action === 'cleanup') return;
  if (!installed?.python || !path.isAbsolute(installed.python)) throw refused('package');
  writeRuntimeRecord(installed, env, action === 'exchange' ? to : from);
  return installed;
}

/** Use the candidate at its permanent path after exchange, including on recovery. */
async function inspectStore(context, prepare) {
  const { dir, dataDir, env, runtime, to, form } = context;
  const launcher = runtime
    ? { command: runtime.python, args: BUNDLED_PYTHON_ARGS }
    : packageLauncher(to, env);
  if (!launcher) throw refused('no-uv');
  if (runtime && !path.isAbsolute(launcher.command)) throw refused('permission');
  const run = (args) => probe(launcher, args, dir, env);
  // A cleared desktop restore may have moved the interpreter before a hard stop.
  const restoring = !prepare && runtime && context.restoring;
  if (restoring && !fs.statSync(runtime.python, { throwIfNoEntry: false })) return 'previous';
  const version = await run(['--version']);
  if (restoring && version === context.from) return 'previous';
  if (version !== to) throw refused('version');
  const format = async (...flags) => {
    const raw = await run(['format', ...flags, '--data-dir', dataDir, '--json']);
    let result;
    try { result = JSON.parse(raw); } catch { throw refused('format'); }
    if (!['older', 'current', 'empty'].includes(result?.state)
        || !Number.isSafeInteger(result.form) || result.form < 0) throw refused('format');
    return result;
  };
  const result = await format();
  if (prepare) {
    if (!Number.isSafeInteger(result.needs_bytes) || result.needs_bytes < 0
        || !Number.isSafeInteger(result.free_bytes)) throw refused('format');
    if (result.needs_bytes > result.free_bytes) throw refused('disk');
    return result.form;
  }
  if (!Number.isSafeInteger(form) || form < 0) throw refused('format');
  if (result.form === form || result.state === 'empty') return 'previous';
  if (result.undo === false) return 'accepted';
  if (result.undo !== true) throw refused('format');
  await format('--undo');
  const after = await format();
  if (after.form !== form || after.undo !== false) throw refused('format');
  return 'previous';
}

export function packageLauncher(version, env) {
  const run = serviceEnvironment(env);
  return serviceLauncher(run, { release: version, extra: wantsTrayExtra(run) ? 'tray' : null });
}

function probe(launcher, args, dir, env) {
  // Do not give the offline checks a provider key, a token or the host's project.
  const clean = serviceEnvironment(serviceEnvironment(env), {});
  return new Promise((resolve, reject) => {
    execFile(launcher.command, [...launcher.args, ...args], {
      cwd: dir, env: clean, windowsHide: true, timeout: 15 * 60_000,
      maxBuffer: 256 * 1024, killSignal: 'SIGKILL', encoding: 'utf8',
    }, (error, stdout, stderr) => {
      if (!error) return resolve(stdout.trim());
      if (/ENOSPC|no space left on device|disk full/i.test(stderr)) return reject(refused('disk'));
      if (['EACCES', 'EPERM', 'EROFS', 'ENOSPC', 'EDQUOT'].includes(error.code)) {
        return reject(refused(error.code));
      }
      if (error.code === 'ENOENT') {
        return reject(refused(launcher.kind === 'uvx' ? 'no-uv' : 'permission'));
      }
      reject(refused(args[0] === '--version' ? 'network' : 'format'));
    });
  });
}

/** The staging directory and the final directory are on the same volume. */
export async function stagePackage(dir, release, env) {
  const root = path.join(dir, 'releases');
  const destination = path.join(root, release.version);
  checkParents(destination);
  if (reusableRelease(dir, release.version)) return;
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  const stage = fs.mkdtempSync(path.join(root, '.stage-'));
  try {
    await fetchRelease(release, stage, env);
    sealRelease(stage, release.version);
    for (const name of ['autostart', 'release', 'update']) {
      const entry = path.join(stage, 'integrations', 'core', name + '.mjs');
      if (!fs.statSync(entry, { throwIfNoEntry: false })?.isFile()) throw refused('package');
    }
    fs.renameSync(stage, destination);
    flushFolder(root);
  } finally {
    removeTree(stage);
  }
}
