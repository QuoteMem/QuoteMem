// Cross-process file locks and atomic file writes.
//
// A lock is a file that records its owner (host, boot, pid and what tells
// that pid's process from a later one with the same pid) and a random
// nonce. It is created whole (createWhole): written beside its place, then
// linked into it, which fails when the file is there, so on a file system
// with hard links it never exists without its record. A lock whose owner is
// gone, or that was not refreshed within `staleMs`, is broken by renaming it
// aside; a release removes the file only while it still carries the owner's
// nonce.
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import {
  checkParents, fileBusy, readOwn, removeFile, sleepMs, whileBusy, writableFolder,
} from './files.mjs';
import { ownerGone, ownerRecord, processIdentity } from './proc.mjs';

// A lock file still empty or half written this long after its creation was
// left by a process that died between create and write (on a file system
// without hard links, see createWhole) or cut short by a crash.
const PARTIAL_STALE_MS = 5000;
const BUSY_WAIT_MS = 1000;
const BUSY_WAIT_MAX_MS = 60_000;
// On Windows the owner's start time is read (a PowerShell start, see
// ownerGone) only for a lock its live pid has not written for this part of
// its stale time: a live owner of a long lock refreshes it more often. A
// lock with no stale time (and a breaker's guard) waits QUIET_MS.
const QUIET_PART = 3;
const QUIET_MS = 20_000;
const quietFor = (staleMs) => (staleMs > 0 ? staleMs / QUIET_PART : QUIET_MS);

/**
 * Run `work` again, after waits from 1 s to 1 min, for as long as it ends because another
 * process holds one of its files, at most `limitMs`. `held` is called with each such error.
 * @throws {Error} what `work` threw, when it is another failure or the time is over.
 */
export async function whileFilesBusy(work, { signal, held, limitMs = 3_600_000, waitMs = BUSY_WAIT_MS } = {}) {
  const end = Date.now() + limitMs;
  for (let wait = waitMs; ; wait = Math.min(BUSY_WAIT_MAX_MS, wait * 2)) {
    try {
      return await work();
    } catch (error) {
      if (signal?.aborted || !fileBusy(error) || Date.now() + wait > end) throw error;
      held?.(error);
    }
    await sleep(wait);
  }
}

/**
 * fs.renameSync, tried again while Windows reports the target busy.
 * @param {{busyMs?: number, platform?: string, rename?: Function, wait?: Function}} options
 */
export function renameOver(from, to, { rename = fs.renameSync, ...retry } = {}) {
  whileBusy(() => rename(from, to), retry);
}

/**
 * Create a file exclusively (fs.openSync with 'wx'), tried again while
 * Windows reports it busy: a lock file another process just released is
 * still there, pending delete, while a third one reads it.
 * @param {{platform?: string, open?: Function, wait?: Function}} options - for tests.
 * @returns {number} the file descriptor.
 */
export function openExclusive(file, mode, { platform = process.platform, open = fs.openSync, wait = sleepMs } = {}) {
  return whileBusy(() => open(file, 'wx', mode), { platform, wait });
}

/**
 * Create `file` exclusively, holding `data` whole from the moment it exists:
 * the data is written to a temporary file beside it, which is then linked
 * into place (a link fails with EEXIST when the file is there). On a file
 * system with hard links no process ever sees the file empty or half
 * written, not even when this one is killed in between: a lock file with no
 * record yet would be taken as held for PARTIAL_STALE_MS. A link refused for
 * another reason (a file system without hard links) gets the file created
 * and written in place. The temporary file is removed on every path.
 * @param {{link?: Function, open?: Function, write?: Function, flush?: boolean}} options
 * @throws {Error} code `EEXIST` when the file is there.
 */
export function createWhole(file, data, { link = fs.linkSync, open = fs.openSync, write = fs.writeSync, flush = true } = {}) {
  const { tmp, fd } = createTemp(file, open);
  try {
    try {
      writeAll(fd, data, write);
      if (flush) fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    try {
      whileBusy(() => link(tmp, file));
      return;
    } catch (error) {
      if (error?.code === 'EEXIST') {
        // On NFS a link whose reply was lost is sent again, and the second
        // one finds the file the first one made: that file is ours.
        if (sameFile(tmp, file)) return;
        throw error;
      }
    }
    const made = openExclusive(file, 0o600);
    try {
      writeAll(made, data, write);
      if (flush) fs.fsyncSync(made);
    } finally {
      fs.closeSync(made);
    }
  } finally {
    try { removeFile(tmp); } catch { /* gone */ }
  }
}

// A temporary file name taken already (one another process uses, or one
// left by a process killed before it removed it) is replaced by a new one.
const TEMP_TRIES = 10;
const TEMP_BYTES = 8;
const TEMP_NAME = new RegExp(`^(.+)\\.[1-9][0-9]*\\.[0-9a-f]{${TEMP_BYTES * 2}}\\.tmp$`);

/** The file an interrupted atomic write was about to publish. */
export function tempTarget(name) {
  return TEMP_NAME.exec(name)?.[1];
}

/** Create a temporary file beside `file` exclusively: its name and descriptor. */
function createTemp(file, open) {
  for (let attempt = 1; ; attempt += 1) {
    const tmp = `${file}.${process.pid}.${randomBytes(TEMP_BYTES).toString('hex')}.tmp`;
    try {
      return { tmp, fd: openExclusive(tmp, 0o600, { open }) };
    } catch (error) {
      if (error?.code !== 'EEXIST' || attempt >= TEMP_TRIES) {
        if (error.path === tmp) error.path = file;
        throw error;
      }
    }
  }
}

function writeAll(fd, data, write) {
  const bytes = Buffer.isBuffer(data) ? data : Buffer.from(String(data));
  for (let done = 0; done < bytes.length;) done += write(fd, bytes, done, bytes.length - done);
}

/**
 * Whether two paths name one file: the same device and inode (a file system
 * that reports no inode numbers, all 0, never matches).
 */
function sameFile(a, b) {
  try {
    const one = fs.statSync(a, { bigint: true });
    const two = fs.statSync(b, { bigint: true });
    return one.ino !== 0n && one.dev === two.dev && one.ino === two.ino;
  } catch {
    return false;
  }
}

// Some mounts allow the rename but do not support opening or syncing a directory.
// The new file is already in place. Never suppress a failure to flush its contents.
export function flushFolder(dir) {
  if (process.platform === 'win32') return;
  try {
    const fd = fs.openSync(dir, 'r');
    try { fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  } catch (error) {
    if (!['EINVAL', 'ENOTSUP', 'EOPNOTSUPP', 'EPERM', 'EISDIR', 'ENOSYS'].includes(error.code)) throw error;
  }
}

/** Publish a private record once and flush its directory entry. */
export function createPrivateRecord(file, data) {
  checkParents(file);
  const dir = path.dirname(file);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  createWhole(file, data);
  flushFolder(dir);
}

// Windows can refuse for seconds to replace a file that it still lets be read and written (a
// virus scanner looks at it). The new text goes in with one write, with spaces up to the old
// length, so that a reader never sees the end of the old text after it. False when it cannot.
function writeOver(file, text, busyMs) {
  try {
    if (!fs.lstatSync(file).isFile()) return false;
    const fd = whileBusy(() => fs.openSync(file, 'r+'), { busyMs });
    try {
      const bytes = Buffer.from(text);
      const rest = Math.max(0, fs.fstatSync(fd).size - bytes.length);
      writeAll(fd, Buffer.concat([bytes, Buffer.alloc(rest, ' ')]), fs.writeSync);
      if (rest) fs.ftruncateSync(fd, bytes.length);
    } finally {
      fs.closeSync(fd);
    }
    return true;
  } catch {
    return false;
  }
}

/**
 * Flush a complete file before publishing its name. A rename alone can survive
 * a Windows stop with zeroed bytes. Only transient marks opt out of the flush;
 * where Windows does not let one be replaced, it is written in place, for which
 * a file still held is tried for `busyMs`.
 * Files are private unless the caller supplies the exact mode to retain.
 */
export function writeFileAtomic(file, text, { busyMs, mode, flush = true } = {}) {
  const dir = path.dirname(file);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const { tmp, fd } = createTemp(file, fs.openSync);
  try {
    try {
      fs.writeFileSync(fd, text);
      if (mode !== undefined) fs.chmodSync(tmp, mode);
      if (flush) fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    renameOver(tmp, file);
  } catch (error) {
    try { removeFile(tmp); } catch { /* none */ }
    if (!flush && process.platform === 'win32' && fileBusy(error) && writeOver(file, text, busyMs)) return;
    if (error.path === tmp) error.path = file;
    throw error;
  }
  if (flush) flushFolder(dir);
}

const stateKeys = new Map();
// A state.key of the wrong length this old is a write that was cut short.
const STATE_KEY_STALE_MS = 5000;
const STATE_KEY_WAIT_MS = STATE_KEY_STALE_MS + 1000;

function readStateKey(file) {
  try {
    return readOwn(file);
  } catch (error) {
    if (error?.code === 'ENOENT') return null;
    throw error;
  }
}

/**
 * A random 32-byte key of a state folder (`state.key`, 0600), made once by
 * whichever process needs it first: hashes of a secret kept in the folder
 * (a token) are HMACs under it, so a copy of the folder gives no value to
 * test guesses against, and none that matches another folder's. The key is
 * created whole (createWhole), so no reader sees a part of it; a key file
 * of the wrong length older than a few seconds (a write cut short, a full
 * disk) is replaced.
 */
export function stateKey(stateDir) {
  const known = stateKeys.get(stateDir);
  if (known) return known;
  const file = path.join(stateDir, 'state.key');
  const deadline = performance.now() + STATE_KEY_WAIT_MS;
  do {
    try {
      let key = readStateKey(file);
      if (key === null) {
        fs.mkdirSync(stateDir, { recursive: true, mode: 0o700 });
        key = randomBytes(32);
        createWhole(file, key);
        flushFolder(stateDir);
      } else if (key.length !== 32) {
        if (Date.now() - fs.statSync(file).mtimeMs > STATE_KEY_STALE_MS) key = replaceStateKey(file);
      }
      if (key?.length === 32) {
        stateKeys.set(stateDir, key);
        return key;
      }
    } catch (error) {
      if (error?.code !== 'EEXIST' && error?.code !== 'ENOENT' && !fileBusy(error)) throw error;
    }
    sleepMs(10);
  } while (performance.now() < deadline);
  throw Object.assign(new Error('the state folder key could not be read'), { code: 'ESTATEKEY' });
}

/**
 * Replace a key file of the wrong length while owning its repair lock.
 * A live owner keeps this lock until it releases it.
 */
function replaceStateKey(file) {
  const guard = tryLock(`${file}.repair`);
  if (!guard) return null;
  try {
    const again = readStateKey(file);
    if (again === null || again.length === 32) return again;
    const fresh = randomBytes(32);
    try {
      writeFileAtomic(file, fresh);
    } catch (error) {
      if (!fileBusy(error)) throw error;
      return null;
    }
    return fresh;
  } finally {
    releaseLock(guard);
  }
}

/**
 * Read and parse a JSON file; null when missing or unreadable. A read that
 * Windows refuses for a moment (see whileBusy) is tried again: a lock whose
 * owner read it as missing would never be released.
 * @param {{busyThrows?: boolean}} options - `busyThrows`: a file still held then throws, so
 *   null says that it is gone or damaged.
 */
export function readJson(file, { busyThrows = false } = {}) {
  let text;
  try {
    text = readOwn(file, 'utf8');
  } catch (error) {
    if (busyThrows && fileBusy(error)) throw error;
    return null;
  }
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

// The locks this process let go while another process held their files: they stay on disk
// with a live owner, and are free.
const unreleased = new Set();

function lockState(file, staleMs, ignoreHost = false) {
  let stat;
  try {
    stat = fs.statSync(file);
  } catch {
    return { exists: false };
  }
  const data = readJson(file);
  const age = Date.now() - stat.mtimeMs;
  if (!data || !Number.isInteger(data.pid)) {
    const retryAfterMs = Math.max(1, Math.min(PARTIAL_STALE_MS + 1, Math.ceil(PARTIAL_STALE_MS + 1 - age)));
    return { exists: true, data, stat, stale: age > PARTIAL_STALE_MS, retryAfterMs };
  }
  const stale = unreleased.has(data.nonce) || ownerGone(data, data.pid, stat.mtimeMs, { ignoreHost, quietMs: quietFor(staleMs) }) || (staleMs > 0 && age > staleMs);
  return { exists: true, data, stat, stale };
}

function sameSnapshot(one, two) {
  return one && two && one.dev === two.dev && one.ino === two.ino
    && one.mtimeMs === two.mtimeMs && one.size === two.size;
}

/** Report whether the lock is held and when a partial record may be retried. */
export function lockStatus(file, { staleMs = 0 } = {}) {
  const state = lockState(file, staleMs);
  return { held: state.exists && !state.stale, retryAfterMs: state.retryAfterMs ?? null };
}

/** Whether a live owner or a fresh partial record holds the lock. */
export function lockHeld(file, options) {
  return lockStatus(file, options).held;
}

// Breaks a stale lock. One process at a time does it, holding `<file>.break`
// (made exclusively, with its owner's record and a nonce), and only while
// the lock still holds the record that was seen stale. Without the guard,
// two processes could break the same dead lock: the second then moved aside
// the live lock a third had taken meanwhile, and put it back after that
// owner had released it, so the lock stayed held by a process that no longer
// held it. Another process removes the guard only once its breaker is gone
// (dropGuard); a breaker removes its guard only while it holds its nonce.
function breakStale(file, seen, staleMs, ignoreHost) {
  const guard = `${file}.break`;
  const nonce = randomBytes(8).toString('hex');
  try {
    createWhole(guard, JSON.stringify(ownerRecord({ nonce, at: Date.now() })), { flush: false });
  } catch (error) {
    if (error?.code === 'EEXIST') dropGuard(guard, ignoreHost);
    return; // another process is breaking it, or its guard was just removed
  }
  try {
    const state = lockState(file, staleMs, ignoreHost);
    if (!state.exists || !state.stale || state.data?.nonce !== seen.data?.nonce
        || !sameSnapshot(state.stat, seen.stat)) return;
    const aside = `${file}.stale-${randomBytes(4).toString('hex')}`;
    try {
      fs.renameSync(file, aside);
    } catch {
      return; // released meanwhile
    }
    const taken = lockState(aside, staleMs, ignoreHost);
    if (taken.data?.nonce !== seen.data?.nonce || !sameSnapshot(taken.stat, seen.stat)) {
      // A lock seen stale by its age, whose owner released it and a new owner
      // took it between the check and the rename: put it back.
      try { fs.linkSync(aside, file); } catch { /* a third owner exists */ }
    }
    try { removeFile(aside); } catch { /* gone */ }
  } finally {
    releaseOwn(guard, nonce);
  }
}

/**
 * Remove a guard whose process is gone (ownerless), holding `<guard>.clear`
 * the same way: only one process at a time removes it, and no other process
 * removes a guard, so the guard it saw ownerless is the one it removes, never
 * a live breaker's made meanwhile. A `.clear` file left by a process that
 * died is removed like a guard.
 */
function dropGuard(guard, ignoreHost) {
  const clear = `${guard}.clear`;
  const nonce = randomBytes(8).toString('hex');
  try {
    createWhole(clear, JSON.stringify(ownerRecord({ nonce, at: Date.now() })), { flush: false });
  } catch (error) {
    if (error?.code === 'EEXIST' && ownerless(clear, ignoreHost)) {
      try { removeFile(clear); } catch { /* gone */ }
    }
    return;
  }
  try {
    if (ownerless(guard, ignoreHost)) {
      try { removeFile(guard); } catch { /* gone */ }
    }
  } finally {
    releaseOwn(clear, nonce);
  }
}

/**
 * Whether the process that made a guard file is gone: the one its owner
 * record names no longer runs, or, with no record (see PARTIAL_STALE_MS),
 * the file is still empty or unreadable PARTIAL_STALE_MS after it was
 * made. A live process's guard is never ownerless, however old (a later
 * process that got its pid is not it: see ownerGone).
 */
function ownerless(file, ignoreHost) {
  let stat;
  try {
    stat = fs.statSync(file);
  } catch {
    return false; // gone meanwhile
  }
  const data = readJson(file);
  if (unreleased.has(data?.nonce)) return true;
  if (data && Number.isInteger(data.pid)) return ownerGone(data, data.pid, stat.mtimeMs, { ignoreHost, quietMs: PARTIAL_STALE_MS });
  return Date.now() - stat.mtimeMs > PARTIAL_STALE_MS;
}

/** Remove a lock or guard file this process made, while it still holds its nonce. */
function releaseOwn(file, nonce) {
  try {
    if (readJson(file, { busyThrows: true })?.nonce === nonce) removeFile(file);
  } catch {
    unreleased.add(nonce);
  }
}

/**
 * Try to take a lock once (and break a stale one).
 * @param {{staleMs?: number, ignoreHost?: boolean}} options - `ignoreHost`:
 *   the owner's host name is not compared (see ownerGone).
 * @returns {{file: string, nonce: string} | null} the handle, or null when a live owner holds it.
 */
export function tryLock(file, { staleMs = 0, ignoreHost = false } = {}) {
  const dir = path.dirname(file);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  file = path.join(writableFolder(dir), path.basename(file));
  for (let round = 0; round < 2; round += 1) {
    const nonce = randomBytes(8).toString('hex');
    try {
      createWhole(file, JSON.stringify(ownerRecord({ nonce, at: Date.now() })), { flush: false });
    } catch (error) {
      if (fileBusy(error)) return null;
      if (error?.code !== 'EEXIST') throw error;
      const state = lockState(file, staleMs, ignoreHost);
      if (!state.exists) continue;
      if (!state.stale) return null;
      breakStale(file, state, staleMs, ignoreHost);
      continue;
    }
    return { file, nonce };
  }
  return null;
}

/** tryLock for a caller that cannot wait for a promise: tried again for at most `timeoutMs`. */
export function waitLock(file, { staleMs = 0, timeoutMs = 500 } = {}) {
  const end = performance.now() + timeoutMs;
  for (;;) {
    const handle = tryLock(file, { staleMs });
    if (handle || performance.now() >= end) return handle;
    sleepMs(5);
  }
}

/** Whether the lock file still carries this handle's nonce. */
export function lockOwned(handle) {
  return readJson(handle.file)?.nonce === handle.nonce;
}

/**
 * Refresh a held lock's time, so it is not taken as stale. False when it is no longer ours: a
 * file another process holds for a moment is still ours, and its time is refreshed later.
 */
export function touchLock(handle) {
  try {
    const data = readJson(handle.file, { busyThrows: true });
    if (!data || data.nonce !== handle.nonce) return false;
    const now = new Date();
    whileBusy(() => fs.utimesSync(handle.file, now, now));
    return true;
  } catch (error) {
    return fileBusy(error);
  }
}

/**
 * Hand a held lock to another process (`pid`, one this process started): the
 * lock then lives as long as that process does (its pid and that pid's
 * identity). Its holder takes it over with adoptLock. False when it is no
 * longer ours.
 */
export function handLock(handle, pid) {
  const data = readJson(handle.file);
  if (!data || data.nonce !== handle.nonce || !Number.isInteger(pid)) return false;
  try {
    const record = { ...data, pid };
    delete record.since;
    delete record.ticks;
    delete record.started;
    writeFileAtomic(handle.file, JSON.stringify({ ...record, ...processIdentity(pid) }), { flush: false });
    return true;
  } catch {
    return false;
  }
}

/**
 * Take over a lock another process took for this one (its `nonce`, passed
 * at the start). Null when it is gone or now someone else's.
 * @returns {{file: string, nonce: string} | null}
 */
export function adoptLock(file, nonce) {
  if (typeof nonce !== 'string' || !nonce) return null;
  const data = readJson(file);
  if (!data || data.nonce !== nonce) return null;
  try {
    writeFileAtomic(file, JSON.stringify(ownerRecord({ nonce, at: Date.now() })), { flush: false });
  } catch {
    return null;
  }
  return lockOwned({ file, nonce }) ? { file, nonce } : null;
}

/** Release a lock if it is still ours. */
export function releaseLock(handle) {
  if (handle) releaseOwn(handle.file, handle.nonce);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Run `fn` while holding the lock, waiting for it up to `timeoutMs`.
 * @throws {Error} code `ELOCKED` when the lock could not be taken in time.
 */
export async function withLock(file, fn, {
  timeoutMs = 2000, staleMs = 30_000, acquire = tryLock,
} = {}) {
  const end = Date.now() + timeoutMs;
  let handle = acquire(file, { staleMs });
  let pause = 5;
  while (!handle) {
    if (Date.now() >= end) throw Object.assign(new Error('lock busy'), { code: 'ELOCKED' });
    await sleep(pause);
    pause = Math.min(50, pause * 2);
    handle = acquire(file, { staleMs });
  }
  try {
    return await fn();
  } finally {
    releaseLock(handle);
  }
}
