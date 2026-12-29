// The plugin state folders shared by capture, forget and background shutdown.
import { createHash, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { fileBusy, removeDirectory, removeFile, writableFolder } from './files.mjs';
import { noRoom } from './format.mjs';
import { sameService } from './listener.mjs';
import { readJson, writeFileAtomic } from './lock.mjs';
import { homeDir, hostName, ownerGone, ownerRecord } from './proc.mjs';

const GATEWAYS = 'gateways';
const USER_SCOPE = 'user-scope.json';
const USER_SCOPE_KEEP_MS = 7 * 86_400_000;
const FOLDER_PARTS = ['queue', 'sessions', 'owners', 'workers', 'idle', 'quotemem.log', GATEWAYS];

export function namesIn(dir, { strict = false } = {}) {
  try { return fs.readdirSync(dir); } catch (error) {
    if (strict && error.code !== 'ENOENT') throw error;
    return [];
  }
}

/**
 * List an external state folder without keeping its contents in the home folder.
 * @param {{busyThrows?: boolean}} options - `busyThrows`: a file another process holds then
 *   throws, so false says that the folder cannot be listed.
 */
export function listStateFolder(env, dir, { busyThrows = false } = {}) {
  try {
    const resolved = path.resolve(dir);
    const root = path.join(homeDir(env ?? {}), '.quotemem');
    const pinned = writableFolder(root);
    const folder = writableFolder(resolved);
    if (path.dirname(folder) === pinned || folder === pinned) return true;
    const key = createHash('sha256').update(JSON.stringify(folder)).digest('hex').slice(0, 16);
    const file = path.join(root, 'folders', `${key}.json`);
    if (!fs.existsSync(file)) writeFileAtomic(file, JSON.stringify({ version: 1, dir: resolved }));
    return true;
  } catch (error) {
    if (busyThrows && fileBusy(error)) throw error;
    return false;
  }
}

/** The standard plugin folders and state folders hooks have explicitly listed. */
export function stateFolders(own, env, { strict = false } = {}) {
  const dirs = new Set([own]);
  const add = (dir) => {
    if (strict && !fs.statSync(dir, { throwIfNoEntry: false })?.isDirectory()) return;
    const exists = (file) => strict
      ? fs.lstatSync(file, { throwIfNoEntry: false }) : fs.existsSync(file);
    if (FOLDER_PARTS.some((part) => exists(path.join(dir, part)))) dirs.add(path.resolve(dir));
  };
  const named = String(env?.QUOTEMEM_STATE_DIR ?? '').trim();
  if (named) dirs.add(path.resolve(named));
  const home = homeDir(env ?? {});
  const root = path.join(home, '.quotemem');
  for (const name of namesIn(root, { strict })) add(path.join(root, name));
  const codex = String(env?.CODEX_HOME ?? '').trim();
  add(path.join(codex ? path.resolve(codex) : path.join(home, '.codex'), 'quotemem'));
  const claude = String(env?.CLAUDE_CONFIG_DIR ?? '').trim();
  const bases = new Set([path.join(home, '.claude'), ...(claude ? [path.resolve(claude)] : [])]);
  for (const base of bases) {
    const data = path.join(base, 'plugins', 'data');
    for (const name of namesIn(data, { strict })) {
      const plugin = path.join(data, name);
      if (!strict || fs.statSync(plugin, { throwIfNoEntry: false })?.isDirectory()) {
        add(path.join(plugin, 'state'));
      }
    }
  }
  const listed = path.join(root, 'folders');
  for (const name of namesIn(listed, { strict })) {
    if (name.length !== 21 || !name.endsWith('.json')
        || ![...name.slice(0, 16)].every((character) => '0123456789abcdef'.includes(character))) continue;
    const file = path.join(listed, name);
    if (strict && !fs.lstatSync(file).isFile()) throw new Error('Invalid state folder record');
    const dir = readJson(file)?.dir;
    if (typeof dir === 'string' && path.isAbsolute(dir)) add(dir);
    else if (strict) throw new Error('Unreadable state folder record');
  }
  // Count each queue once. Keep the original paths for callers that refuse to remove
  // files through a link.
  const folders = new Map();
  for (const dir of dirs) {
    const real = writableFolder(dir);
    if (!folders.has(real)) folders.set(real, dir);
  }
  return [...folders.values()];
}

// A batch queued for less than this is on its way.
const ON_ITS_WAY_MS = 5 * 60_000;
const NOT_SENT = {
  delivery_busy: 'The service is still working on earlier ones.',
  private_dataset: 'The dataset name contains private data. These messages stay here for the '
    + 'original user. For future saves use a local service or a name without private data.',
  repair_required: 'The service cannot read its record of an earlier one. Restart it; if they still wait then, `quotemem report` makes a file for an issue.',
  multi_user_required: 'The service keeps one user, and they are another user\'s. Set QUOTEMEM_MULTI_USER=1 on it and restart it.',
};

function notSent(job) {
  const why = String(job.lastFailure ?? '');
  if (NOT_SENT[why]) return NOT_SENT[why];
  if (why.startsWith('listener')) return 'The program on the service\'s port is not shown to be this user\'s QuoteMem. `quotemem doctor` says more.';
  if (Number(job.unreachableAt) > 0) return 'The service did not answer. `quotemem status` shows whether it runs.';
  return why ? `The service did not take them (${why}).` : 'Nothing has sent them yet.';
}

// So much is written to see whether a folder takes what a chat or a message needs.
const TRIED_BYTES = 1 << 16;

// The code of the error with which a folder refuses a new file, or null.
function refusal(dir) {
  const file = path.join(writableFolder(dir), `.tried-${process.pid}`);
  try {
    fs.writeFileSync(file, Buffer.alloc(TRIED_BYTES), { mode: 0o600 });
    return null;
  } catch (error) {
    return error.code === 'ENOENT' ? null : error.code ?? error.name;
  } finally {
    try { removeFile(file); } catch { /* the folder refuses that too */ }
  }
}

const DISK_PROBLEMS = {
  storage_full: 'the disk is full: nothing new is saved until there is room again. Nothing saved was lost',
  storage_failed: 'the disk with the memories cannot be read or written. Nothing saved was lost',
};

/**
 * What a person is told of a disk that refuses what is new: by the code in the running service's
 * own status, else of a folder where the plugins keep what is said until the service has it.
 * Null when both take it.
 */
export function diskProblem(status, own, env) {
  const said = DISK_PROBLEMS[status?.store?.disk ?? status?.store?.unavailable];
  if (said) return said;
  for (const dir of stateFolders(own, env)) {
    const code = refusal(dir);
    if (noRoom(code)) return DISK_PROBLEMS.storage_full;
    if (code) return `the plugins cannot write in ${dir} (${code}): nothing new is saved from the chats that use it until they can. Nothing saved was lost`;
  }
  return null;
}

/**
 * What a person is told of the conversations the plugins hold because the service has not
 * saved them: how many, since when and why. Null when none waits.
 */
export function queuedLine(own, env, now = Date.now()) {
  const waiting = [];
  for (const dir of stateFolders(own, env)) {
    for (const name of namesIn(path.join(dir, 'queue'))) {
      const job = name.endsWith('.json') ? readJson(path.join(dir, 'queue', name)) : null;
      if (!Array.isArray(job?.body?.messages) || job.accepted) continue;
      if (job.lastFailure === 'private_dataset' || now - job.created > ON_ITS_WAY_MS) {
        waiting.push(job);
      }
    }
  }
  if (waiting.length === 0) return null;
  const oldest = waiting.reduce((first, job) => (job.created < first.created ? job : first));
  const many = waiting.length === 1 ? '1 part of a conversation waits' : `${waiting.length} parts of conversations wait`;
  const since = new Date(oldest.created).toISOString();
  return `${many} in the plugins' queue since ${since}. ${notSent(oldest)} `
    + 'Check the store, user and credential in the plugin settings.';
}

// A gateway releases only its own registration, even when the plugin is reloaded in place.
function dropScope(file) {
  try {
    removeFile(file);
    removeDirectory(path.dirname(file));
  } catch { /* A dead process no longer counts even if its record remains. */ }
}

const activeScopes = new Set();

function retireScopes() {
  for (const file of activeScopes) dropScope(file);
  activeScopes.clear();
}

/** Register a gateway that asks for one user per sender. */
export function registerUserScope(env, { stateDir, url }, tracked) {
  const id = randomBytes(16).toString('hex');
  const file = path.join(writableFolder(stateDir), GATEWAYS, id, USER_SCOPE);
  let stopped = false;
  const refresh = () => {
    try {
      if (stopped || !listStateFolder(env, stateDir)) return;
      writeFileAtomic(file, JSON.stringify(ownerRecord({ url, tracked, at: Date.now() })));
    } catch { /* Only the doctor's advice is missing. */ }
  };
  refresh();
  if (activeScopes.size === 0) process.once('exit', retireScopes);
  activeScopes.add(file);
  return { refresh, stop() {
    stopped = true;
    activeScopes.delete(file);
    if (activeScopes.size === 0) process.off('exit', retireScopes);
    dropScope(file);
  } };
}

/** Whether a gateway of this computer asks the service for one user per sender. */
export function asksForMoreUsers(own, env, url) {
  return stateFolders(own, env).some((dir) => {
    const gateways = path.join(dir, GATEWAYS);
    return namesIn(gateways).some((id) => {
      if (!/^[0-9a-f]{32}$/.test(id)) return false;
      const file = path.join(gateways, id, USER_SCOPE);
      const record = readJson(file);
      if (!Number.isSafeInteger(record?.pid) || record.pid < 1) return false;
      const local = record.host === hostName();
      if (local && ownerGone(record, record.pid, record.at, { quietMs: 20_000 })) {
        dropScope(file);
        return false;
      }
      // Without an unload signal or a local process, only recent activity proves use.
      const live = (local && record.tracked) || Date.now() - record.at < USER_SCOPE_KEEP_MS;
      return live && sameService(record.url, url);
    });
  });
}
