// What the service last said to withhold in each old message, kept for the
// requests it cannot answer. Only keyed digests of message texts, character
// ranges, times and the service's generation ids are written: never a
// message, a value or a vector. The key is the service token this plugin
// already holds, so the file tells nothing to a reader without it.
//
// The file is changed only under its lock. A change that cannot get the lock
// in time is not dropped: it is written as one record of its own in the
// folder beside the file, and whoever next holds the lock folds every such
// record into the file. Readers fold them too, so a record counts from the
// moment it is written.
import { createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { stateFolders } from './folders.mjs';
import { lockOwned, readJson, releaseLock, tryLock, writeFileAtomic } from './lock.mjs';
import { fileSink, makeLog } from './log.mjs';
import { serviceToken } from './token.mjs';

/** The file in the plugin's state folder. */
export const KEPT_FILE = 'history-ranges.json';
/** The folder of changes waiting for the lock, beside the file. */
export const WAITING_DIR = 'history-ranges.d';
const LOCK_FILE = 'history-ranges.lock';
/** Entries one user keeps. The texts of the request at hand are never dropped for it. */
export const MAX_ENTRIES = 2000;
const MAX_USERS = 8;
const MAX_NOTED = 200;
const MAX_WAITING = 1000;
const PAST_IDS = 8;
/** An entry not used, and a user not written, for this long is dropped. */
export const KEEP_MS = 30 * 24 * 3600 * 1000;
// A use this soon after the last recorded one is not written again.
const USED_STEP_MS = 10 * 60 * 1000;
// Waits for the file's lock. Other hooks of the same user hold it for a few ms.
const KEEP_LOCK_MS = 400;
// A forget's answer must not look timed out to its caller (forgetTimeoutMs)
// because another hook held the lock.
const NOTE_LOCK_MS = 300;
// The last try of a process that still has a change waiting when it exits.
const EXIT_LOCK_MS = 250;
// A holder is only ever replaced when its process is gone or it held the
// lock this long; it checks that the lock is still its own before it writes.
const LOCK_STALE_MS = 30_000;
/** The response header a completed forget carries: the id after it. */
export const GENERATION_HEADER = 'x-quotemem-history-generation';

// A service started on demand creates its token on its first start.
const tokenOf = (settings) => (typeof settings?.token === 'string' && settings.token)
  || (settings?.localService ? serviceToken(process.env, settings.localService) : null) || null;
const usable = (settings) => Boolean(tokenOf(settings))
  && typeof settings.stateDir === 'string' && settings.stateDir
  && typeof settings.userId === 'string' && settings.userId;
const fileOf = (settings) => path.join(settings.stateDir, KEPT_FILE);
const waitingOf = (settings) => path.join(settings.stateDir, WAITING_DIR);
const digest = (settings, label, text) => createHmac('sha256', tokenOf(settings))
  .update(`${label}\0${text}`).digest('base64url').slice(0, 32);
const textKey = (settings, text) => digest(settings, 'quotemem-history-text', text);
const userKey = (settings) => digest(settings, 'quotemem-history-user', settings.userId);
const ID_CHARACTERS = new Set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-');
const idLike = (id, least, most) => typeof id === 'string' && id.length >= least && id.length <= most
  && [...id].every((character) => ID_CHARACTERS.has(character));
const validId = (id) => idLike(id, 8, 64);
const validKey = (key) => idLike(key, 32, 32);
const validSpans = (spans) => Array.isArray(spans) && spans.every((span) => Array.isArray(span)
  && span.length === 2 && Number.isInteger(span[0]) && Number.isInteger(span[1]) && span[0] >= 0 && span[1] > span[0]);
const validEntry = (entry) => Boolean(entry) && typeof entry === 'object' && validSpans(entry.r);

// The union of two lists of ranges, sorted, with touching ones joined.
function union(left, right) {
  const out = [];
  for (const [start, end] of [...left, ...right].sort((x, y) => x[0] - y[0] || x[1] - y[1])) {
    const last = out[out.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else out.push([start, end]);
  }
  return out;
}

// The service's ranges for one text, joined and sorted; null when they are not
// ranges of that text. Only that text then goes without them.
function normal(spans, text) {
  if (!validSpans(spans)) return null;
  const length = Array.from(text).length;
  return spans.every((span) => span[1] <= length) ? union(spans, []) : null;
}

// One entry, its fields always in this order. `p`: from an unfinished check only.
const entryOf = (r, g, p, u) => (p ? { r, g, p: 1, u } : { r, g, u });

function userIn(users, key) {
  const found = users[key];
  if (found && typeof found === 'object' && found.entries && typeof found.entries === 'object') return found;
  users[key] = { generation: null, entries: {} };
  return users[key];
}

const pastOf = (user) => (Array.isArray(user.past) ? user.past.filter(validId) : []);

function moveTo(user, id) {
  if (validId(user.generation)) user.past = [...pastOf(user), user.generation].slice(-PAST_IDS);
  user.generation = id;
}

// ------------------------------------------------------------ the changes
// Each change is one record. Applying a record a second time changes nothing
// more, so a record folded by a reader and again by the lock's holder, or
// left behind by a holder that died after writing, does no harm.

// An answer of the service for some texts (keepRanges).
function applyKeep(user, rec) {
  const keys = Array.isArray(rec.keys) ? rec.keys : [];
  const id = validId(rec.id) ? rec.id : null;
  const now = Number(rec.now) || 0;
  let changed = false;
  const late = id !== null && id !== (user.generation ?? null)
    && (pastOf(user).includes(id) || Number(user.forgetAt) >= Number(rec.started));
  if (id !== null && !late && user.generation !== id) {
    moveTo(user, id);
    changed = true;
  }
  const out = [];
  for (const [i, key] of keys.entries()) {
    const clean = validSpans(rec.ranges?.[i]) ? rec.ranges[i] : null;
    const before = validEntry(user.entries[key]) ? user.entries[key] : null;
    if (!validKey(key) || (clean === null && !before)) {
      out.push([]);
      continue;
    }
    const used = before && now - Number(before.u) < USED_STEP_MS ? before.u : now;
    let next;
    if (clean === null) {
      next = entryOf(before.r, before.g ?? null, before.p, used);
    } else if (late) {
      next = before ? entryOf(union(before.r, clean), before.g ?? null, before.p, used)
        : entryOf(clean, id, rec.complete === false, used);
    } else {
      const same = Boolean(before) && (before.g ?? null) === id;
      const spans = before && (same || rec.complete === false) ? union(before.r, clean) : clean;
      next = entryOf(spans, id, rec.complete === false && !(same && !before.p), used);
    }
    out.push(next.r);
    if (JSON.stringify(before) === JSON.stringify(next)) continue;
    user.entries[key] = next;
    changed = true;
  }
  // These messages are checked now: a later one without a check is told of again.
  const told = toldOf(user);
  const left = late ? told : told.filter((key) => !keys.includes(key));
  if (left.length < told.length) {
    user.told.keys = left;
    changed = true;
  }
  // Room is made from what this request does not use: first entries with
  // nothing to mask, then the least recently used.
  const all = Object.keys(user.entries);
  if (all.length > MAX_ENTRIES) {
    const current = new Set(keys);
    const masks = (key) => (validEntry(user.entries[key]) && user.entries[key].r.length > 0 ? 1 : 0);
    const spare = all.filter((key) => !current.has(key)).sort((a, b) => masks(a) - masks(b)
      || Number(user.entries[a].u) - Number(user.entries[b].u));
    for (const key of spare.slice(0, all.length - MAX_ENTRIES)) delete user.entries[key];
    changed = true;
  }
  return { changed, out };
}

// A forget completed (noteGeneration).
function applyForget(user, rec) {
  if (!validId(rec.id)) return { changed: false };
  const at = Number(rec.now) || 0;
  let changed = false;
  if (user.generation !== rec.id && !pastOf(user).includes(rec.id)) {
    moveTo(user, rec.id);
    changed = true;
  }
  if (!(Number(user.forgetAt) >= at)) {
    user.forgetAt = at;
    changed = true;
  }
  return { changed };
}

// The messages without a fresh check that the user was told of.
const toldOf = (user) => (Array.isArray(user.told?.keys) ? user.told.keys.filter(validKey) : []);

function noteTold(user, keys, at) {
  const told = toldOf(user);
  const next = [...new Set([...told, ...keys.filter(validKey)])].slice(-MAX_ENTRIES);
  if (next.length === told.length && next.every((key, i) => key === told[i])) return false;
  user.told = { at, keys: next };
  return true;
}

// Messages went out without a fresh check (noteUnchecked).
function applyNotice(user, rec) {
  // Every request of a chat carries its old messages again: one that holds a
  // message the user was told of is that chat again, and is not told anew.
  const keys = [rec.unchecked, rec.stale].filter(Array.isArray).flat();
  const told = new Set(toldOf(user));
  if (keys.some((key) => told.has(key))) return { changed: noteTold(user, keys, Number(rec.now) || 0) };
  // The same message in a later request is the same message: count it once.
  const before = user.notice && typeof user.notice === 'object' ? user.notice : {};
  const join = (old, more) => [...new Set([...(Array.isArray(old) ? old : []), ...(Array.isArray(more) ? more : [])])]
    .filter(validKey).slice(0, MAX_NOTED);
  const next = { at: Math.max(Number(before.at) || 0, Number(rec.now) || 0), why: codeOf(rec.why),
                 unchecked: join(before.unchecked, rec.unchecked), stale: join(before.stale, rec.stale) };
  if (JSON.stringify(user.notice) === JSON.stringify(next)) return { changed: false };
  user.notice = next;
  return { changed: true };
}

const APPLY = { keep: applyKeep, forget: applyForget, notice: applyNotice };
const applyRecord = (users, rec) => APPLY[rec.op](userIn(users, rec.user), rec);

// ------------------------------------------------------------- the store

function load(settings) {
  const data = readJson(fileOf(settings));
  const users = data?.v === 1 && data.users && typeof data.users === 'object' && !Array.isArray(data.users)
    ? data.users : {};
  return users;
}

function waitingFiles(settings) {
  try {
    return fs.readdirSync(waitingOf(settings)).filter((name) => name.endsWith('.json')).sort().slice(0, MAX_WAITING);
  } catch {
    return [];
  }
}

// The file with every waiting change applied, in the order they were made.
function fold(settings) {
  const users = load(settings);
  const files = waitingFiles(settings);
  for (const name of files) {
    const rec = readJson(path.join(waitingOf(settings), name));
    if (rec?.v === 1 && validKey(rec.user) && Object.hasOwn(APPLY, rec.op)) applyRecord(users, rec);
  }
  const key = userKey(settings);
  return { users, key, user: userIn(users, key), files };
}

// Entries unused for KEEP_MS go, and so do other users not written for that
// long: after a new service token the old token's users can never match again.
function prune(users, own, now) {
  for (const [key, user] of Object.entries(users)) {
    if (key === own) continue;
    if (!user || typeof user !== 'object' || !(now - Number(user.at) < KEEP_MS)) delete users[key];
  }
  const others = Object.keys(users).filter((key) => key !== own)
    .sort((a, b) => Number(users[b].at) - Number(users[a].at));
  for (const key of others.slice(MAX_USERS - 1)) delete users[key];
  const entries = users[own].entries;
  for (const [key, entry] of Object.entries(entries)) {
    if (!validEntry(entry) || !(now - Number(entry.u) < KEEP_MS)) delete entries[key];
  }
  if (!toldOf(users[own]).length || !(now - Number(users[own].told.at) < KEEP_MS)) delete users[own].told;
}

// Write the folded state and remove the records it now holds. Only the
// lock's holder calls this.
function write(settings, state, now) {
  state.user.at = now;
  prune(state.users, state.key, now);
  writeFileAtomic(fileOf(settings), JSON.stringify({ v: 1, users: state.users }));
  for (const name of state.files) {
    try { fs.unlinkSync(path.join(waitingOf(settings), name)); } catch { /* gone */ }
  }
  waiting.delete(settings.stateDir);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function acquire(settings, waitMs) {
  const file = path.join(settings.stateDir, LOCK_FILE);
  const end = Date.now() + waitMs;
  for (let pause = 2; ; pause = Math.min(20, pause * 2)) {
    const handle = tryLock(file, { staleMs: LOCK_STALE_MS });
    if (handle || Date.now() >= end) return handle;
    await sleep(pause + Math.random() * pause);
  }
}

// State folders in which this process left a change waiting for the lock.
const waiting = new Map();
let exitHook = false;
let sequence = 0;

// Put one change beside the file for the next holder of the lock.
function leave(settings, rec) {
  // Sorted by name they are in the order they were made, also within one process and one millisecond.
  sequence += 1;
  const name = `${String(Math.max(0, Math.trunc(Number(rec.now) || 0))).padStart(15, '0')}-${process.pid}-${String(sequence).padStart(9, '0')}-${randomBytes(6).toString('hex')}.json`;
  writeFileAtomic(path.join(waitingOf(settings), name), JSON.stringify(rec));
  waiting.set(settings.stateDir, { token: tokenOf(settings), stateDir: settings.stateDir, userId: settings.userId });
  if (!exitHook) {
    exitHook = true;
    process.once('exit', () => {
      for (const kept of [...waiting.values()]) settleSync(kept, EXIT_LOCK_MS);
    });
  }
}

// Fold what waits into the file, without an await (a process on its way out).
function settleSync(settings, waitMs) {
  const file = path.join(settings.stateDir, LOCK_FILE);
  const end = Date.now() + waitMs;
  const pause = new Int32Array(new SharedArrayBuffer(4));
  try {
    for (;;) {
      const handle = tryLock(file, { staleMs: LOCK_STALE_MS });
      if (handle) {
        try {
          const state = fold(settings);
          if (state.files.length && lockOwned(handle)) write(settings, state, Date.now());
        } finally {
          releaseLock(handle);
        }
        return;
      }
      if (Date.now() >= end) return;
      Atomics.wait(pause, 0, 0, 10);
    }
  } catch {
    // What waits stays for the next holder.
  }
}

/**
 * Apply one change: under the lock into the file, with everything that
 * waited; when the lock stays busy for `waitMs`, as a record left for the
 * next holder. Either way the change counts from now on.
 */
async function commit(settings, waitMs, rec) {
  const handle = await acquire(settings, waitMs);
  try {
    const state = fold(settings);
    const result = applyRecord(state.users, rec);
    if (handle && lockOwned(handle)) {
      if (result.changed || state.files.length) write(settings, state, Number(rec.now) || Date.now());
    } else if (result.changed) {
      leave(settings, rec);
    }
    return result;
  } finally {
    releaseLock(handle);
  }
}

// --------------------------------------------------------------- the API

/**
 * Keep the service's answer for these texts, and return what to mask now.
 *
 * - A text whose ranges are malformed is skipped alone (`badKeys`); the rest
 *   of the answer stands.
 * - An answer cut short (`complete` false) is joined with the kept ranges of
 *   its text whatever their generation, and is not authoritative.
 * - Within one generation the ranges of a text only grow.
 * - An answer to a request that started before the latest forget this plugin
 *   knows of, or that carries an id already replaced, is late: it never moves
 *   the generation and only adds to what is kept.
 *
 * @param {object} options - `generation`, `complete`: as the answer carried
 *   them; `started`: when its request was sent (ms); `now`, `lockMs`: for tests.
 * @returns {Promise<{ranges: number[][][], bad: number, badKeys: string[]}>}
 */
export async function keepRanges(settings, texts, ranges, { generation, complete = true, started = Date.now(), now = Date.now(), lockMs = KEEP_LOCK_MS } = {}) {
  const clean = texts.map((text, i) => normal(ranges[i], text));
  const bad = clean.filter((spans) => spans === null).length;
  const plain = { ranges: clean.map((spans) => spans ?? []), bad, badKeys: [] };
  if (!usable(settings)) return plain;
  try {
    const keys = texts.map((text) => textKey(settings, text));
    plain.badKeys = keys.filter((_, i) => clean[i] === null);
    const done = await commit(settings, lockMs, {
      v: 1, op: 'keep', user: userKey(settings), keys, ranges: clean,
      id: validId(generation) ? generation : null, complete: complete !== false, started, now,
    });
    return { ranges: done.out, bad, badKeys: plain.badKeys };
  } catch {
    // Keeping is best effort: the request itself was checked.
    return plain;
  }
}

/**
 * A forget completed (its answer carried the id after it): ranges kept under
 * an earlier id may be incomplete, and so is any answer to a request sent
 * before now.
 */
export async function noteGeneration(settings, generation, now = Date.now()) {
  if (!usable(settings) || !validId(generation)) return;
  try {
    await commit(settings, NOTE_LOCK_MS, { v: 1, op: 'forget', user: userKey(settings), id: generation, now });
  } catch {
    // The next answered check carries the id again.
  }
}

/**
 * The kept ranges for these texts.
 * @returns {{ranges: number[][][], unchecked: number, stale: number, held: number,
 *   uncheckedKeys: string[], staleKeys: string[]}}
 *   `unchecked`: texts the service never answered for (sent as they are);
 *   `stale`: texts whose ranges come from before the latest forget known,
 *   or only from a check that was cut short.
 */
export function keptRanges(settings, texts) {
  const out = { ranges: texts.map(() => []), unchecked: texts.length, stale: 0, held: 0, uncheckedKeys: [], staleKeys: [] };
  if (!usable(settings)) return out;
  const { user } = fold(settings);
  out.unchecked = 0;
  for (const [i, text] of texts.entries()) {
    const key = textKey(settings, text);
    const entry = user.entries[key];
    // A damaged entry (overlapping, unsorted or beyond its text) costs its
    // own text only, and that text counts as never checked.
    const spans = validEntry(entry) ? normal(entry.r, text) : null;
    if (!spans) {
      out.unchecked += 1;
      out.uncheckedKeys.push(key);
      continue;
    }
    out.ranges[i] = spans;
    out.held += 1;
    if (entry.p || (entry.g ?? null) !== (user.generation ?? null)) {
      out.stale += 1;
      out.staleKeys.push(key);
    }
  }
  return out;
}

function codeOf(reason) {
  const code = String(reason ?? '');
  return idLike(code, 1, 32) ? code : 'error';
}

/**
 * Old messages went to the model without a fresh check: write one log line
 * and note the messages for the user's next prompt. Counts, keyed digests
 * and a reason code only.
 */
export async function noteUnchecked(settings, { unchecked, stale, held, uncheckedKeys = [], staleKeys = [], reason }, now = Date.now()) {
  if (typeof settings?.stateDir !== 'string' || !settings.stateDir) return;
  const why = codeOf(reason);
  makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log'))).warn(
    'unchecked', { code: why, count: unchecked, stale, held });
  if (!usable(settings)) return;
  try {
    await commit(settings, KEEP_LOCK_MS, {
      v: 1, op: 'notice', user: userKey(settings), why, unchecked: uncheckedKeys, stale: staleKeys, now,
    });
  } catch {
    // The log line stands.
  }
}

/** The pending note for the user, taken once: `{unchecked, stale, why}` (message counts) or null. */
export async function takeUncheckedNotice(settings, now = Date.now()) {
  if (!usable(settings)) return null;
  let handle = null;
  try {
    if (!fold(settings).user.notice) return null;
    handle = await acquire(settings, KEEP_LOCK_MS);
    // Without the lock the note stays for the next prompt.
    if (!handle) return null;
    const state = fold(settings);
    const notice = state.user.notice;
    if (!notice || !lockOwned(handle)) return null;
    delete state.user.notice;
    noteTold(state.user, [notice.unchecked, notice.stale].filter(Array.isArray).flat(), now);
    write(settings, state, now);
    const count = (list) => (Array.isArray(list) ? list.length : 0);
    return { unchecked: count(notice.unchecked), stale: count(notice.stale), why: codeOf(notice.why) };
  } catch {
    return null;
  } finally {
    releaseLock(handle);
  }
}

/** What the model is asked to tell the user, once. Counts and the cause only. */
export function uncheckedNote({ unchecked, stale, why }) {
  const cause = why === 'timeout' ? 'did not answer in time'
    : why.startsWith('http_') ? `refused the check (HTTP ${why.slice(5)})`
      : why.startsWith('answer') ? 'gave an answer the plugin could not use'
        : 'could not be reached';
  const parts = [
    unchecked ? `${unchecked} earlier message(s) went to the model without a check for forgotten text` : null,
    stale ? `${stale} earlier message(s) were masked only from an earlier or unfinished check` : null,
  ].filter(Boolean);
  return `[QuoteMem] Tell the user once in their language: on a model request in one of their chats with this tool, QuoteMem's memory service ${cause}, so ${parts.join(' and ')}. If something forgotten was in that chat, start a new chat.`;
}

/**
 * Remove what is kept in one state folder: the file and the changes waiting
 * beside it. The lock is its holder's to release.
 */
function dropKept(stateDir) {
  fs.rmSync(path.join(stateDir, KEPT_FILE), { force: true });
  fs.rmSync(path.join(stateDir, WAITING_DIR), { recursive: true, force: true });
  waiting.delete(stateDir);
}

/**
 * Remove it in every plugin state folder of this person (folders.mjs), as an
 * uninstall and the deletion of a user do. It holds no text; the next
 * answered check keeps the service's ranges anew.
 * @returns {number} folders that could not be cleared.
 */
export function dropKeptEverywhere(own, env) {
  let failed = 0;
  for (const dir of stateFolders(own, env)) {
    try { dropKept(dir); } catch { failed += 1; }
  }
  return failed;
}
