// Synchronous file operations shared by the adapters and installers.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

// On Windows a file that another process has open, or that was just removed
// while another process still reads it (it is "pending delete" until then),
// cannot be renamed over, created again or read: the call fails with EPERM,
// EACCES or EBUSY for a few milliseconds. Such a call is tried again there,
// by default for about 0.3 s. On other systems the first failure is final.
// A virus scanner can hold one for longer: fileBusy tells that failure from the others,
// and a process that has time waits it out (whileFilesBusy).
const WINDOWS_BUSY = new Set(['EPERM', 'EACCES', 'EBUSY']);
const BUSY_MS = 325;

/** Whether a file call failed because another process holds the file. */
export const fileBusy = (error) => WINDOWS_BUSY.has(error?.code);

/**
 * Run `op`, trying it again while Windows reports the file busy.
 * @param {{busyMs?: number, platform?: string, wait?: Function}} options - total sleep budget.
 */
export function whileBusy(op, {
  busyMs = BUSY_MS, platform = process.platform, wait = sleepMs,
} = {}) {
  for (let delay = 2; ; delay++) {
    try {
      return op();
    } catch (error) {
      if (platform !== 'win32' || delay > busyMs || !fileBusy(error)) throw error;
      wait(delay);
      busyMs -= delay;
    }
  }
}

/**
 * Read one of QuoteMem's own files: fs.readFileSync, tried again while Windows reports the file
 * busy. A file held for a moment is not missing or damaged.
 */
export const readOwn = (file, encoding) => whileBusy(() => fs.readFileSync(file, encoding));

export function sleepMs(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

const entry = (file) => whileBusy(() => fs.lstatSync(file, { throwIfNoEntry: false }));

/** Pin the folder chosen for writes before creating files that we must later remove.
 * New state folders may still lack their last few components. */
export function writableFolder(dir) {
  const wanted = path.resolve(dir);
  for (let at = wanted; ; at = path.dirname(at)) {
    try {
      return path.join(fs.realpathSync.native(at), path.relative(at, wanted));
    } catch (error) {
      if (error.code !== 'ENOENT' || at === path.dirname(at)) return wanted;
    }
  }
}

/** Refuse intermediate links below the home, temporary folder or filesystem root. */
export function checkParents(file) {
  const home = os.homedir();
  const tmp = os.tmpdir();
  const parents = [];
  let dir = path.dirname(path.resolve(file));
  while (dir !== home && dir !== tmp && dir !== path.dirname(dir)) {
    parents.push(dir);
    dir = path.dirname(dir);
  }
  for (const parent of parents.reverse()) {
    if (entry(parent)?.isSymbolicLink()) {
      throw Object.assign(new Error(`Refusing to remove ${file} through link ${parent}`),
        { code: 'ELOOP', path: file });
    }
  }
}

// Check the name itself, including dangling links. Never retry a successful unlink:
// a lock with the same name may already belong to another process.
function remove(file, operation, retry) {
  checkParents(file);
  try {
    whileBusy(() => operation(file), retry);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  if (entry(file)) {
    throw Object.assign(new Error(`Could not remove ${file}. It is still there.`),
      { code: 'EIO', path: file });
  }
}

/** Remove a file or link, leaving the link's target alone. */
export function removeFile(file, { unlink = fs.unlinkSync, ...retry } = {}) {
  remove(file, unlink, retry);
}

/** Remove only an empty directory. */
export function removeDirectory(dir) {
  remove(dir, fs.rmdirSync);
}

/** Remove a private tree without descending into links or junctions. */
export function removeTree(target) {
  const file = path.resolve(target);
  checkParents(file);
  const stat = entry(file);
  if (!stat) return;
  if (!stat.isDirectory()) return removeFile(file);
  let names;
  try {
    names = fs.readdirSync(file);
  } catch (error) {
    if (error.code === 'ENOENT') return;
    throw error;
  }
  for (const name of names) removeTree(path.join(file, name));
  removeDirectory(file);
}
