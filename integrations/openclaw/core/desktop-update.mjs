// The caller owns update.lock and the service lifecycle. No service or policy lives here.
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

import {
  checkParents, readOwn, removeFile, writableFolder,
} from './files.mjs';
import { flushFolder, writeFileAtomic } from './lock.mjs';

const run = promisify(execFile);
const core = path.dirname(fileURLToPath(import.meta.url));
const hash = (data) => createHash('sha256').update(data).digest('hex');
const stat = (file) => fs.lstatSync(file, { bigint: true, throwIfNoEntry: false });
const refused = (code) => Object.assign(new Error(code), { code });
const categories = ['permission', 'disk', 'network', 'busy', 'package'];
const inside = (folder, file) => {
  const relative = path.relative(folder, file);
  return !path.isAbsolute(relative) && relative !== '..' && !relative.startsWith('..' + path.sep);
};

function failure(error) {
  if (categories.includes(error?.code)) return refused(error.code);
  if (['ENOSPC', 'EDQUOT'].includes(error?.code)) return refused('disk');
  if (['EPERM', 'EACCES', 'EROFS', 'ELOOP', 'EXDEV'].includes(error?.code)) {
    return refused('permission');
  }
  return refused(error?.code === 'EBUSY' ? 'busy' : 'package');
}

function requireSafe(condition) {
  if (!condition) throw refused('permission');
}

function identity(folder, privateFolder = false) {
  const s = stat(folder);
  requireSafe(s?.isDirectory() && s.ino !== 0n);
  if (privateFolder && process.getuid) {
    requireSafe(s.uid === BigInt(process.getuid()) && !(s.mode & 0o022n));
  }
  return [s.dev, s.ino, s.birthtimeNs].join(':');
}

function record(file, limit = 64 * 1024) {
  const s = stat(file);
  requireSafe(s?.isFile() && s.nlink === 1n && s.size <= limit);
  return JSON.parse(readOwn(file, 'utf8'));
}

function workerDigest(files) {
  const key = createHash('sha256');
  for (const [name, file] of files) {
    requireSafe(stat(file)?.isFile());
    key.update(name).update(hash(readOwn(file)));
  }
  return key.digest('hex');
}

// Remove only unchanged, superseded worker copies. Windows protects a mapped node.exe.
export function collectWorkers(dir, current = null) {
  for (const name of fs.readdirSync(dir)) {
    if (!/^\.desktop-worker-[0-9a-f]{64}$/.test(name)) continue;
    const folder = path.join(dir, name);
    if (folder === current) continue;
    try {
      identity(folder, true);
      const files = fs.readdirSync(folder).sort();
      const node = path.join(folder, 'node.exe');
      if (!files.includes('node.exe')) continue;
      if (current && Date.now() - fs.statSync(node).mtimeMs < 86_400_000) continue;
      const entries = files.filter((f) => f !== 'node.exe').map((f) => [f, path.join(folder, f)]);
      if (!name.endsWith(workerDigest([['node.exe', node], ...entries]))) continue;
      fs.unlinkSync(node);
      for (const [, file] of entries) fs.unlinkSync(file);
      fs.rmdirSync(folder);
    } catch {
      // An old updater can still be finishing.
    }
  }
}

// Copy only the worker and its siblings, never a user's runtime record or data.
// A detached child cannot keep its executable or working directory in the live tree.
export async function outsideApp({ dir, runtime }) {
  try {
    requireSafe(!inside(runtime.root, writableFolder(dir)));
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    checkParents(path.join(dir, 'worker'));
    identity(dir, true);
    const node = path.join(runtime.root, 'node', 'node.exe');
    checkParents(node);
    requireSafe(node === runtime.node && stat(node)?.isFile());
    const source = fs.readdirSync(core, { withFileTypes: true })
      .filter((item) => item.isFile() && /\.(mjs|json)$/.test(item.name))
      .map((item) => item.name).sort();
    requireSafe(source.includes('update.mjs'));
    const files = [['node.exe', node], ...source.map((name) => [name, path.join(core, name)])];
    const digest = workerDigest(files);
    const worker = path.join(dir, '.desktop-worker-' + digest);
    if (!stat(worker)) {
      const temp = fs.mkdtempSync(path.join(dir, '.worker-'));
      try {
        for (const [name, file] of files) fs.copyFileSync(file, path.join(temp, name));
        try { fs.renameSync(temp, worker); }
        catch (error) { if (!stat(worker)) throw error; }
      } finally {
        fs.rmSync(temp, { recursive: true, force: true });
      }
    }
    identity(worker, true);
    requireSafe(fs.readdirSync(worker).length === files.length);
    requireSafe(digest === workerDigest(files.map(([name]) => [name, path.join(worker, name)])));
    collectWorkers(dir, worker);
    return { node: path.join(worker, 'node.exe'), script: path.join(worker, 'update.mjs') };
  } catch (error) {
    throw failure(error);
  }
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
  if (platform === 'darwin') {
    return file.includes('/AppTranslocation/') || file.startsWith('/Volumes/');
  }
  if (platform !== 'win32') return false;
  const lower = file.toLowerCase();
  const local = env.LOCALAPPDATA && path.win32.join(env.LOCALAPPDATA, 'Temp');
  return [env.TEMP, env.TMP, local].filter(Boolean).some((dir) => {
    const base = path.win32.normalize(dir).replace(/[\\/]+$/, '').toLowerCase();
    return path.win32.normalize(lower).startsWith(base + '\\');
  });
}

/** The CFBundleIdentifier of the app bundle `app` (its XML Info.plist), else null. */
export function bundleId(app) {
  try {
    const file = path.join(app, 'Contents', 'Info.plist');
    checkParents(file);
    if (!stat(file)?.isFile()) return null;
    const text = fs.readFileSync(file, 'utf8');
    return /<key>CFBundleIdentifier<\/key>\s*<string>([^<]*)<\/string>/.exec(text)?.[1] ?? null;
  } catch {
    return null;
  }
}

const mainName = 'QuoteMem.app';
const settingsName = 'QuoteMem Settings.app';

function program(app, mac) {
  const root = mac ? path.join(app, 'Contents', 'Resources') : app;
  return {
    root,
    python: path.join(root, mac ? 'python/bin/python3' : 'python/python.exe'),
    node: path.join(root, mac ? 'node/bin/node' : 'node/node.exe'),
    cli: path.join(root, 'app/integrations/cli/quotemem.mjs'),
  };
}

function checkRelease(app, mac, version) {
  const runtime = program(app, mac);
  const metadata = path.join(runtime.root, 'bundle.json');
  checkParents(metadata);
  const info = record(metadata, 1024 ** 2);
  if (info.format !== 1 || info.name !== 'quotemem' || info.version !== version
      || info.platform !== (mac ? 'macos-arm64' : 'windows-x64')) throw refused('package');
  for (const file of [runtime.python, runtime.node, runtime.cli]) {
    checkParents(file);
    if (mac && file === runtime.python) {
      // The bundled python3 may be a link to its versioned interpreter.
      requireSafe(inside(app, fs.realpathSync.native(file)) && fs.statSync(file).isFile());
    } else {
      requireSafe(stat(file)?.isFile());
    }
  }
  if (mac) requireSafe(bundleId(app) === 'io.github.quotemem');
  else {
    requireSafe(stat(path.join(app, 'QuoteMem.exe'))?.isFile());
    requireSafe(stat(path.join(app, 'files.json'))?.isFile());
  }
  return runtime;
}

function installation(context, platform) {
  const { runtime, dir, dataDir, env } = context;
  const mac = platform === 'darwin';
  requireSafe(mac || platform === 'win32');
  const app = mac ? path.resolve(runtime.root, '../..') : runtime.root;
  const paths = program(app, mac);
  requireSafe(path.isAbsolute(app) && path.dirname(app) !== app);
  requireSafe(Object.entries(paths).every(([k, v]) => v === runtime[k]));
  requireSafe(!transientPath(app, { platform, env }));
  requireSafe(!mac || path.extname(app).toLowerCase() === '.app');
  checkParents(app);
  if (mac || stat(app)) {
    identity(app);
    requireSafe(path.relative(app, fs.realpathSync.native(app)) === '');
  }
  const folder = path.dirname(app);
  const settings = path.join(folder, settingsName);
  for (const protectedPath of [dir, dataDir]) {
    requireSafe(path.isAbsolute(protectedPath));
    const real = writableFolder(protectedPath);
    for (const target of mac ? [app, settings] : [app]) {
      requireSafe(!inside(target, real) && !inside(real, target));
    }
  }
  const journal = path.join(dir, 'desktop-' + hash(app).slice(0, 24) + '.json');
  checkParents(journal);
  identity(dir, true);
  return { app, folder, settings, journal, mac };
}

// Exit categories are independent of command text. In particular, never return proxy errors.
async function command(file, args, context, codes, timeout) {
  const env = Object.fromEntries(Object.entries(context.env).filter(([key]) =>
    /^(HOME|USERPROFILE|SYSTEMROOT|WINDIR|APPDATA|LOCALAPPDATA|TMPDIR|TE?MP|PATH|LANG)$/i.test(key)
    || /^(SSL_CERT_(FILE|DIR)|(HTTPS?|ALL|NO)_PROXY)$/i.test(key)));
  try {
    const result = await run(file, args, {
      cwd: context.dir, windowsHide: true, env, timeout,
      killSignal: 'SIGKILL', encoding: 'utf8', maxBuffer: 4096,
    });
    return result.stdout.trim();
  } catch (error) {
    if (error.killed) throw refused('busy');
    if (Number.isInteger(error.code)) throw refused(codes[error.code - 1] ?? 'package');
    throw failure(error);
  }
}

const swapMac = [
  'import ctypes, errno, os, sys',
  'swap = ctypes.CDLL(None, use_errno=True).renamex_np',
  'if swap(os.fsencode(sys.argv[1]), os.fsencode(sys.argv[2]), 2):',
  '    sys.exit({errno.EBUSY: 2, errno.ENOSPC: 3}.get(ctypes.get_errno(), 1))',
].join('\n');

async function swap(one, two, tx) {
  const { mac, context, local, app } = tx;
  const codes = ['permission', 'busy', 'disk'];
  if (mac) {
    // Rollback must still work if the new interpreter never started.
    const old = identity(app) === tx.state.old[0] ? app : tx.pairs[0][1];
    await command(program(old, true).python,
      ['-I', '-S', '-B', '-c', swapMac, one, two], context, codes, 60_000);
    flushFolder(path.dirname(one));
    flushFolder(path.dirname(two));
  } else {
    const helper = path.join(local, 'Swap.exe');
    requireSafe(stat(helper)?.isFile() && hash(readOwn(helper)) === tx.state.helper);
    const args = tx.state.plain ? [one, two, 'plain'] : [one, two];
    const gap = await command(helper, args, context, [...codes, 'unsupported'], 60_000);
    if (tx.state.plain && /^\d+$/.test(gap)) tx.gap = Number(gap);  // Microseconds.
  }
}

async function probe(tx) {
  const { app, mac, work, local, context, state } = tx;
  if (!mac) {
    const source = path.join(app, 'QuoteMem.exe');
    requireSafe(stat(source)?.isFile());
    const helper = path.join(local, 'Swap.exe');
    const bytes = readOwn(source);
    writeFileAtomic(helper, bytes);
    state.helper = hash(bytes);
    await command(helper, [app], context, ['permission', 'busy', 'disk'], 180_000);
  }
  const trial = fs.mkdtempSync(path.join(work, 'probe-'));
  try {
    const paths = ['a', 'b'].map((name) => path.join(trial, name));
    for (const folder of paths) {
      fs.mkdirSync(folder, { mode: 0o700 });
      fs.writeFileSync(path.join(folder, 'marker'), path.basename(folder));
    }
    try {
      await swap(paths[0], paths[1], tx);
    } catch (error) {
      if (mac || error.code !== 'unsupported') throw error;
      state.plain = true;
      await swap(paths[0], paths[1], tx);
    }
    requireSafe(fs.readFileSync(path.join(paths[0], 'marker'), 'utf8') === 'b');
  } finally {
    fs.rmSync(trial, { force: true, recursive: true });
  }
}

async function stage(action, tx, ...args) {
  const { work, local, context } = tx;
  return command(context.runtime.python, [
    '-I', '-B', '-X', 'utf8', '-m', 'quotemem.agent.desktop', action, work, local, ...args,
  ], context, ['package', 'permission', 'disk', 'network', 'busy'], 60 * 60_000);
}

async function verify(tx, changed, system) {
  // Settings can already be live after an interruption between the two Mac swaps.
  const settings = changed[1] ? tx.settings : path.join(tx.next, settingsName);
  const seal = await system.stage('verify', tx, ...(tx.mac ? [settings] : []));
  if (seal !== tx.state.seal) throw refused('package');
}

const native = { platform: process.platform, probe, stage, swap };

function transaction(context, installed, state) {
  const { app, folder, settings, mac } = installed;
  requireSafe(state.app === app && /^\.qm-[A-Za-z0-9]{6}$/.test(state.name));
  const work = path.join(folder, state.name);
  const local = path.join(context.dir, state.name);
  if (!state.retiring || stat(local)) requireSafe(identity(local, true) === state.local);
  requireSafe(!inside(work, writableFolder(context.dataDir)));
  requireSafe(!inside(work, writableFolder(context.dir)));
  const next = path.join(work, 'next');
  const pairs = [[app, path.join(next, mac ? mainName : 'QuoteMem')]];
  if (mac && state.old.length === 2) pairs.push([settings, path.join(next, settingsName)]);
  requireSafe(pairs.length === state.old.length);
  return { context, ...installed, work, local, next, pairs, state };
}

function save(tx) {
  writeFileAtomic(tx.journal, JSON.stringify(tx.state));
}

// Once this record is durable, recovery can only finish deleting the retired tree.
async function retire(tx, committed, system) {
  const { state, work, journal, pairs } = tx;
  const keep = committed ? state.fresh : state.old;
  requireSafe(pairs.every(([live], i) => identity(live) === keep[i]));
  if (stat(work)) {
    requireSafe(identity(work) === state.work);
    if (!state.fresh && stat(path.join(tx.next, '.image'))) throw refused('busy');
    if (state.fresh && stat(tx.next)) {
      requireSafe(identity(tx.next) === state.next);
      const retired = committed ? state.old : state.fresh;
      for (const [i, [, other]] of pairs.entries()) {
        if (stat(other)) requireSafe(identity(other) === retired[i]);
      }
    }
    if (!state.retiring) {
      state.retiring = committed ? 'old' : 'new';
      save(tx);
    }
    if (!tx.mac && state.fresh && stat(tx.next)) {
      if (stat(pairs[0][1])) {
        try {
          await system.stage('retire', tx, tx.app, writableFolder(tx.context.dataDir),
            state.retiring);
        } catch {
          // selfupd retries cleanup after activation. Never reverse a serving update.
          throw refused('busy');
        }
      }
      // Only the inventory-aware helper may remove a retired Windows tree.
      fs.rmdirSync(tx.next);
    }
    fs.rmSync(work, { recursive: true, force: true, maxRetries: 5 });
    flushFolder(tx.folder);
  }
  fs.rmSync(tx.local, { recursive: true, force: true, maxRetries: 5 });
  removeFile(journal);
}

// A scanner holding the rejected copy cannot prevent restarting the restored service.
async function restored(tx, system) {
  const runtime = checkRelease(tx.app, tx.mac, tx.context.from);
  try { await retire(tx, false, system); }
  catch (error) {
    if (!['busy', 'EBUSY', 'EACCES', 'EPERM', 'ENOSPC', 'ENOTEMPTY'].includes(error.code)) {
      throw error;
    }
  }
  return runtime;
}

function begin(context, installed) {
  const { app, mac, settings, folder } = installed;
  checkRelease(app, mac, context.from);
  const old = [identity(app)];
  if (mac && stat(settings)) {
    requireSafe(bundleId(settings) === 'io.github.quotemem.settings');
    old.push(identity(settings));
  }
  fs.accessSync(folder, fs.constants.W_OK);
  const work = fs.mkdtempSync(path.join(folder, '.qm-'));
  const name = path.basename(work);
  const local = path.join(context.dir, name);
  let created = false;
  try {
    fs.mkdirSync(local, { mode: 0o700 });
    created = true;
    const tx = transaction(context, installed, {
      app, old, from: context.from, to: context.to, name,
      work: identity(work), local: identity(local, true),
    });
    save(tx);
    return tx;
  } catch (error) {
    if (!stat(installed.journal)) {
      if (created) fs.rmdirSync(local);
      fs.rmdirSync(work);
    }
    throw error;
  }
}

function positions(tx) {
  const { state, pairs } = tx;
  requireSafe(identity(tx.next) === state.next);
  return pairs.map(([live, other], i) => {
    const a = identity(live);
    const b = identity(other);
    if (a === state.old[i] && b === state.fresh[i]) return false;
    if (a === state.fresh[i] && b === state.old[i]) return true;
    throw refused('permission');
  });
}

// A plain Windows rename can be interrupted with either destination vacant.
// Restore the missing name first. The pair then tells us which side is live.
function fillGap(tx) {
  if (!tx.state.plain) return;
  const [live, other] = tx.pairs[0];
  const kept = path.join(tx.next, 'kept');
  const absent = [live, other].filter((file) => !stat(file));
  if (!absent.length) return;
  requireSafe(absent.length === 1 && identity(tx.next) === tx.state.next);
  const survivor = absent[0] === live ? other : live;
  const expected = [tx.state.old[0], tx.state.fresh[0]];
  const id = identity(kept);
  requireSafe(expected.includes(id) && identity(survivor) === expected[1 - expected.indexOf(id)]);
  fs.renameSync(kept, absent[0]);
}

async function change(tx, index, forward, system) {
  const end = performance.now() + 20_000;
  for (;;) {
    if (positions(tx)[index] === forward) return;
    try {
      const [live, candidate] = tx.pairs[index];
      if (forward && tx.mac) {
        const mode = fs.lstatSync(live).mode & 0o777;
        if ((fs.lstatSync(candidate).mode & 0o777) !== mode) fs.chmodSync(candidate, mode);
      }
      await system.swap(live, candidate, tx);
    } catch (error) {
      fillGap(tx);
      if (positions(tx)[index] === forward) return;
      if (error.code !== 'busy' || performance.now() >= end) throw error;
      await sleep(250);
      continue;
    }
    fillGap(tx);
    requireSafe(positions(tx)[index] === forward);
    return;
  }
}

async function update(action, context, system) {
  const { from, to } = context;
  const installed = installation(context, system.platform);
  const { app, mac, journal } = installed;
  let tx;
  if (stat(journal)) {
    const state = record(journal);
    tx = transaction(context, installed, state);
    if (state.retiring) {
      const committed = state.retiring === 'old';
      if (!committed && action === 'restore') return restored(tx, system);
      await retire(tx, committed, system);
      if (committed && action === 'cleanup') return;
      tx = null;
    } else {
      requireSafe(identity(tx.work) === state.work);
      if (state.fresh) fillGap(tx);
      if (state.from !== from || state.to !== to) {
        requireSafe(action === 'prepare' && state.from === from);
        // A newer target can supersede a candidate only before the first swap.
        requireSafe(!state.fresh || positions(tx).every((p) => !p));
        if (!state.fresh) await system.stage('discard', tx);
        await retire(tx, false, system);
        tx = null;
      }
    }
  }
  if (!tx) {
    if (action === 'cleanup') return;
    if (action === 'restore') return checkRelease(app, mac, from);
    if (action !== 'prepare') throw refused('package');
    tx = begin(context, installed);
  }
  const { pairs, state } = tx;
  const staged = Boolean(state.fresh);
  if (action === 'prepare' && !staged) {
    requireSafe(pairs.every(([live], i) => identity(live) === state.old[i]));
    await system.probe(tx);
    state.seal = await system.stage('prepare', tx, context.packageDir, to);
    requireSafe(identity(tx.work) === state.work);
    state.next = identity(tx.next);
    state.fresh = pairs.map(([, other]) => identity(other));
    save(tx);
  }
  if (!state.fresh) throw refused('package');
  const changed = positions(tx);
  if (action === 'cleanup') {
    requireSafe(changed.every(Boolean));
    checkRelease(app, mac, to);
    await retire(tx, true, system);
    return;
  }
  if (action === 'prepare') {
    requireSafe(!changed.some(Boolean));
    if (staged) await verify(tx, changed, system);
    return { python: checkRelease(pairs[0][1], mac, to).python };
  }
  if (action !== 'exchange' && action !== 'restore') throw refused('package');
  const forward = action === 'exchange';
  if (forward && !changed[0]) {
    checkRelease(app, mac, from);
    checkRelease(pairs[0][1], mac, to);
    await verify(tx, changed, system);
  }
  // Put the main app in place last, so its version commits both Mac paths.
  const order = [...pairs.keys()];
  for (const index of forward ? order.reverse() : order) {
    await change(tx, index, forward, system);
  }
  const result = forward ? checkRelease(app, mac, to) : await restored(tx, system);
  return tx.gap === undefined ? result : { ...result, gapMicros: tx.gap };
}

/** Called only by the shared updater under update.lock. */
export async function desktopUpdate(action, context, system = native) {
  try {
    return await update(action, context, system);
  } catch (error) {
    throw failure(error);
  }
}
