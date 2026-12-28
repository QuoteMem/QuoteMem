// Selection is local. Only the updater publishes a version or changes update.json.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { SERVICE_RELEASE, bundledRuntime, serviceDataDir } from './autostart.mjs';
import {
  checkParents, readOwn, removeFile, removeTree, writableFolder,
} from './files.mjs';
import { lockHeld, readJson, releaseLock, tryLock, writeFileAtomic } from './lock.mjs';
import { homeDir, ownerGone, ownerRecord } from './proc.mjs';

const VERSION = /^(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}$/;
export const isVersion = (v) => typeof v === 'string' && VERSION.test(v);

export function newer(version, than) {
  if (!isVersion(version) || !isVersion(than)) return false;
  const [a, b, c] = version.split('.').map(Number);
  const [x, y, z] = than.split('.').map(Number);
  return (a - x || b - y || c - z) > 0;
}

const moduleDir = path.dirname(fileURLToPath(import.meta.url));
export const inClone = ['../..', '../../..'].some((up) => {
  const root = path.resolve(moduleDir, up);
  return fs.existsSync(path.join(root, 'integrations', 'core', 'sync.mjs'))
    && fs.existsSync(path.join(root, 'pyproject.toml'));
});

const nullable = (v) => isVersion(v) ? v : null;
const timestamp = (n) => Number.isSafeInteger(n) && n > 0 ? n : 0;
const states = ['current', 'available', 'ready', 'switching', 'failed'];
export const trialFailed = (code) => ['exited', 'stalled', 'refused'].includes(code);
const blocks = ['off', 'permission', 'no-uv', 'by-hand', 'remote', 'disk', 'clone'];

/** Only public fields of the update record can reach the terminal. */
export function readUpdate(dir) {
  const file = path.join(dir, 'update.json');
  let value = {};
  try {
    const parent = fs.lstatSync(dir, { throwIfNoEntry: false });
    const stat = parent?.isDirectory() ? fs.lstatSync(file, { throwIfNoEntry: false }) : null;
    if (stat?.isFile() && stat.size <= 8192) value = readJson(file) ?? {};
  } catch { /* A missing or damaged pointer selects the installed copy. */ }
  const { failed, updated } = value;
  return {
    checked_at: timestamp(value.checked_at),
    latest: nullable(value.latest),
    active: nullable(value.active),
    previous: nullable(value.previous),
    state: states.includes(value.state) ? value.state : 'current',
    blocked: blocks.includes(value.blocked) ? value.blocked : null,
    failed: isVersion(failed?.version) ? {
      version: failed.version, at: timestamp(failed.at),
      code: trialFailed(failed.code) ? failed.code : 'failed',
    } : null,
    updated: isVersion(updated?.from) && isVersion(updated?.to)
      ? { from: updated.from, to: updated.to, at: timestamp(updated.at) } : null,
  };
}

export const FAILURE_FILE = 'update-failed.json';

export function failureHistory(dir, state) {
  const saved = readJson(path.join(dir, FAILURE_FILE), { busyThrows: true });
  const history = saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
  const last = state.failed;
  if (last && !history[last.version]) history[last.version] = { count: 1, at: last.at };
  return history;
}

export function failedBefore(dir, state, version) {
  if (state.failed?.version === version) return true;
  return newer(version, state.active) && Boolean(failureHistory(dir, state)[version]);
}

const SEAL = '.quotemem-release.json';
const digest = (file) => createHash('sha256').update(readOwn(file)).digest('hex');
const releaseDir = (dir, version) => path.join(dir, 'releases', version);

const permission = () => Object.assign(new Error('Unsafe release path'), { code: 'permission' });

// Only change the inspected object. A hard link could change an unrelated file.
function closeWrites(file, stat) {
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK, O_DIRECTORY } = fs.constants;
  const flags = O_RDONLY | O_NOFOLLOW | O_NONBLOCK | (stat.isDirectory() ? O_DIRECTORY : 0);
  try {
    const fd = fs.openSync(file, flags);
    try {
      const held = fs.fstatSync(fd);
      if (held.dev !== stat.dev || held.ino !== stat.ino || held.uid !== process.getuid()
          || (held.isFile() && held.nlink !== 1)) throw permission();
      fs.fchmodSync(fd, (held.mode & 0o7777) & ~0o022);
      const after = fs.lstatSync(file);
      if (after.dev !== held.dev || after.ino !== held.ino || after.mode & 0o022) {
        throw permission();
      }
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    throw permission();
  }
}

function privatePath(file, folder = false, optional = false) {
  const stat = fs.lstatSync(file, { throwIfNoEntry: !optional });
  if (!stat) return;
  if (!(folder ? stat.isDirectory() : stat.isFile())) {
    if (optional) throw permission();
    throw Object.assign(new Error('Invalid release entry'), { code: 'damage' });
  }
  if (process.platform !== 'win32') {
    if (stat.uid !== process.getuid()) throw permission();
    if (stat.mode & 0o022) closeWrites(file, stat);
  }
  return stat;
}

/** Check existing parents in order before creating a lock, stage or lease. */
export function secureReleaseHome(dir) {
  checkParents(dir);
  for (const folder of [dir, path.join(dir, 'releases'), path.join(dir, 'release-users')]) {
    privatePath(folder, true, true);
  }
  for (const file of ['update.json', 'update.lock', 'update-watch.lock']) {
    privatePath(path.join(dir, file), false, true);
  }
}

/** Record file digests before the single rename that publishes the verified tree. */
export function sealRelease(root, version) {
  const pkg = readJson(path.join(root, 'package.json'));
  if (!isVersion(version) || pkg?.name !== 'quotemem' || pkg.version !== version) {
    throw new Error('Wrong package');
  }
  const files = Object.create(null);
  function visit(prefix) {
    const dir = path.join(root, prefix);
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const name = prefix + entry.name;
      if (entry.isDirectory()) visit(name + '/');
      else if (entry.isFile() && name !== SEAL) files[name] = digest(path.join(root, name));
      else throw new Error('Invalid release entry');
    }
  }
  visit('');
  writeFileAtomic(path.join(root, SEAL), JSON.stringify({ version, files }));
}

// Check the entry and its adapter's imports before running any downloaded code.
// A broken adapter must not prevent unrelated adapters from working.
function verified(dir, version, name) {
  if (!isVersion(version)) return false;
  const root = releaseDir(dir, version);
  const seal = path.join(root, SEAL);
  privatePath(root, true);
  if (privatePath(seal).size > 1024 * 1024) return false;
  const manifest = JSON.parse(readOwn(seal, 'utf8'));
  if (manifest?.version !== version || !manifest.files?.['package.json']) return false;
  if (name && !Object.hasOwn(manifest.files, name)) return false;
  const adapter = name?.split('/')[1];
  const folders = new Set();
  for (const [file, hash] of Object.entries(manifest.files)) {
    const parts = file.split('/');
    if (/[\\:\0]/.test(file) || parts.some((p) => !p || p === '.' || p === '..')) {
      return false;
    }
    if (name && file !== 'integrations/dsh/server.mjs' && file !== 'package.json' && file !== name
        && !file.startsWith(`integrations/${adapter}/`)
        && !file.startsWith('integrations/core/') && adapter !== 'cli') continue;
    let target = root;
    for (const part of parts.slice(0, -1)) {
      target = path.join(target, part);
      if (folders.has(target)) continue;
      privatePath(target, true);
      folders.add(target);
    }
    target = path.join(target, parts.at(-1));
    if (privatePath(target).size > 4 * 1024 * 1024 || digest(target) !== hash) return false;
  }
  return true;
}

export function completeRelease(dir, version, { strict = false } = {}) {
  try {
    secureReleaseHome(dir);
    return verified(dir, version);
  } catch (error) {
    if (!strict || error instanceof SyntaxError || ['ENOENT', 'damage'].includes(error.code)) {
      return false;
    }
    throw error;
  }
}

// A reader publishes its lease before checking for repair. The writer does the reverse.
const pins = (dir, version) => path.join(dir, 'release-users', version);
const repair = (dir, version) => pins(dir, version) + '.repair';
const leased = new Set();

export function pinRelease(dir, version, verify = () => true) {
  if (!isVersion(version)) return false;
  secureReleaseHome(dir);
  const file = path.join(pins(dir, version), String(process.pid));
  if (leased.has(file)) return verify();
  privatePath(pins(dir, version), true, true);
  // Another module in this process can already hold the same lease.
  const existing = privatePath(file, false, true);
  writeFileAtomic(file, JSON.stringify(ownerRecord({ at: Date.now() })), { flush: false });
  try {
    const guard = repair(dir, version);
    if (privatePath(guard, false, true) && lockHeld(guard)) return false;
    if (!verify()) return false;
    leased.add(file);
  } finally {
    if (!existing && !leased.has(file)) removeFile(file);
  }
  process.once('exit', () => {
    try { removeFile(file); } catch { /* collected on a later check */ }
  });
  return true;
}

// A detached flusher or direct MCP child can outlive its launching hook.
const ownDir = path.join(homeDir(), '.quotemem');
const ownPath = path.relative(path.join(ownDir, 'releases'), moduleDir).split(path.sep);
if (isVersion(ownPath[0]) && ownPath[1] === 'integrations') {
  try { pinRelease(ownDir, ownPath[0]); } catch { /* read-only installation */ }
}

export function activeEntry(name, env = process.env) {
  try {
    if (inClone || bundledRuntime()) return null;
    const dir = path.join(homeDir(env), '.quotemem');
    const { active } = readUpdate(dir);
    if (!newer(active, SERVICE_RELEASE)) return null;
    const valid = () => verified(dir, active, name) && readUpdate(dir).active === active;
    if (!pinRelease(dir, active, valid)) return null;
    return path.join(releaseDir(dir, active), name);
  } catch {
    return null;
  }
}

function inUse(dir, version) {
  const folder = pins(dir, version);
  if (!privatePath(folder, true, true)) return false;
  for (const name of fs.readdirSync(folder)) {
    const file = path.join(folder, name);
    const stat = privatePath(file, false, true);
    if (!stat) continue;
    const record = readJson(file, { busyThrows: true });
    // A wall clock adjustment alone never retires a live reader.
    const pid = record?.pid ?? Number(name);
    if (!Number.isSafeInteger(pid) || pid <= 0) continue;
    const owner = { ...record, boot: null };
    if (!ownerGone(owner, pid, stat.mtimeMs, { ignoreHost: true, quietMs: 0 })) return true;
  }
  return false;
}

// The service folder can be configured outside its usual location.
function protectStore(dir) {
  const home = path.dirname(dir);
  const data = writableFolder(serviceDataDir({ HOME: home, USERPROFILE: home }));
  for (const name of ['releases', 'release-users']) {
    const root = path.join(dir, name);
    const relative = path.relative(writableFolder(root), data);
    if (!relative || (!path.isAbsolute(relative) && relative.split(path.sep)[0] !== '..')) {
      throw Object.assign(new Error('The data folder is in use'), { path: data, code: 'EBUSY' });
    }
  }
}

/** Under update.lock, retire an unverified copy before staging its replacement. */
export function reusableRelease(dir, version) {
  if (!isVersion(version)) throw permission();
  if (completeRelease(dir, version, { strict: true })) return true;
  protectStore(dir);
  const busy = () => Object.assign(new Error('Release in use'), { code: 'busy' });
  const guard = repair(dir, version);
  privatePath(guard, false, true);
  writeFileAtomic(guard, JSON.stringify(ownerRecord({ at: Date.now() })), { flush: false });
  try {
    if (inUse(dir, version)) throw busy();
    removeTree(releaseDir(dir, version));
    return false;
  } finally {
    removeFile(guard);
  }
}

function collectNotices(dir, active) {
  for (const name of fs.readdirSync(dir)) {
    const version = /^updated-(.+)\.seen$/.exec(name)?.[1];
    if (!isVersion(version) || version === active) continue;
    const file = path.join(dir, name);
    const stat = fs.lstatSync(file, { throwIfNoEntry: false });
    if (stat?.isFile() && !stat.size) removeFile(file);
  }
}

/** Collect abandoned stages and unused releases under update.lock. */
export function collectReleases(dir, keep) {
  const root = path.join(dir, 'releases');
  secureReleaseHome(dir);
  collectNotices(dir, keep[0]);
  if (!fs.existsSync(root)) return;
  protectStore(dir);
  for (const name of fs.readdirSync(root)) {
    if (isVersion(name)) {
      if (keep.includes(name) || inUse(dir, name)) continue;
      removeTree(pins(dir, name));
    } else if (!/^\.stage-[a-zA-Z0-9]{6}$/.test(name)) continue;
    removeTree(path.join(root, name));
  }
}

/** An explicit removal also clears the pointer and any pending change. */
export async function removeReleases(dir) {
  if (!fs.existsSync(dir)) return;
  const { collectWorkers } = await import('./desktop-update.mjs');
  protectStore(dir);
  const handle = tryLock(path.join(dir, 'update.lock'), { ignoreHost: true });
  if (!handle) throw Object.assign(new Error('Update in progress'), { path: dir, code: 'EBUSY' });
  try {
    if (readUpdate(dir).state === 'switching') {
      throw Object.assign(new Error('Update in progress'), { path: dir, code: 'EBUSY' });
    }
    collectWorkers(dir);
    collectNotices(dir, null);
    for (const file of ['update.json', 'update-trial.json', 'update-served.json',
      'update-hook', 'update-wake.json', FAILURE_FILE, 'update-space']) {
      removeFile(path.join(dir, file));
    }
    removeTree(path.join(dir, 'releases'));
    removeTree(path.join(dir, 'release-users'));
  } finally {
    releaseLock(handle);
  }
}
