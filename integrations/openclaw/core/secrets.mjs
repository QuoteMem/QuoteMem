// What a plugin and the MCP server do with the two kinds of privacy data in
// a text: secrets, and contacts (email addresses, phone numbers).
//
// Toward a service at the address of another computer both kinds are always
// replaced by markers, whatever that service is set to: privacy data stays
// on this computer. This is done where a request leaves (leaving), so it
// holds for every request, also for one kept as written earlier. A service
// reached through a tunnel has an address of this computer and counts as one
// here; a plugin cannot tell.
//
// Toward the service on this computer, its privacy setting decides
// (QUOTEMEM_PRIVACY_DATA). A service that keeps privacy data marks its
// successful answers with `x-quotemem-secrets: kept`; the plugin then keeps
// owners/<owner>/secrets.json (whose it is, since when, and the files of
// contextFiles) in its state folder and leaves what it sends, keeps and gives
// back for that owner as written (redactFor). An answer without the header
// moves the file to a private cleanup receipt until the owner's files are clean.
// Without secrets.json both kinds are replaced. Only a service on this computer that passed the
// listener check counts. Every request whose content was not redacted says so
// with the same header, and carries `x-quotemem-value-salt`: the key of the
// digests the service returns of the values a forget removed
// (`forgotten_value_digests`), which the plugin masks in its own session and
// queue files (maskForgotten). A service that finds a value by its own
// characters also returns `forgotten_value_windows` (version 1): for each long
// value its length, a 16-bit rolling hash and its digest; the plugin slides the
// hash over every text of those files (composed, JSON strings decoded) and masks
// each window whose digest matches, wherever the value stands (maskWindows).
//
// The files that keep the person's words lie in WORD_FOLDERS. One function
// writes them all (writeWords), under one lock per file (wordsLock): it asks
// what the service said last at the write itself, so a hook that read its
// message while the service kept privacy data writes none of it after Off.
// The file goose reads its context from is plain text (settings.contextFile). The
// agents that share its state folder know it from secrets.json.
// (A forget's outcome names memories encrypted, until its note is given:
// DiskQueue.sealed.)

import { createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { checkParents, readOwn, removeFile } from './files.mjs';
import { ownerKey } from './capture.mjs';
import { namesIn, stateFolders } from './folders.mjs';
import {
  createWhole, flushFolder, lockHeld, readJson, releaseLock, renameOver, tryLock, waitLock,
  tempTarget, writeFileAtomic,
} from './lock.mjs';
import { onThisComputer, sameService } from './listener.mjs';
import { MARKS, REDACT_MARGIN, headOf, matchTokens, normalizeValue, redactText } from './redact.mjs';

export const SECRETS_HEADER = 'x-quotemem-secrets';
export const SALT_HEADER = 'x-quotemem-value-salt';
const FORGOTTEN_MARK = MARKS.secret;

const ownerFile = (settings, name) => path.join(settings.stateDir, 'owners',
  ownerKey(settings.url, settings.userId, settings.store), name);

/** The owner's file saying the service keeps privacy data. */
export const secretsFile = (settings) => ownerFile(settings, 'secrets.json');

// The files that agents of this owner read their context from: this agent's, and the ones
// written while the service keeps privacy data, by any agent and under any earlier setting.
function contextFiles(settings, records = [readJson(secretsFile(settings))]) {
  const known = records.flatMap((record) => record?.contextFiles ?? []);
  return [...new Set([...known, settings.contextFile])].filter(Boolean);
}

function permission(settings) {
  if (!settings?.stateDir || !onThisComputer(settings.url)) return null;
  const record = readJson(secretsFile(settings));
  return record?.kept === true ? record : null;
}

/** Whether the service of this owner keeps privacy data, as its last answer said. */
export function keepsSecrets(settings) {
  return Boolean(permission(settings));
}

const asWritten = (text) => ({ text: String(text ?? ''), secretOnly: false, kinds: [] });

/**
 * A text as the plugin sends it, writes it to its own files and gives it back:
 * as written when the service keeps privacy data (`kept: true`), else redacted
 * (`redactText`).
 */
export function redactFor(settings, text) {
  if (keepsSecrets(settings)) return { ...asWritten(text), kept: true };
  const found = redactText(text);
  if (found.kinds.length > 0) noteLeftOut(settings);
  return found;
}

/**
 * The first `max` characters of `redactFor` a text, never with half a value at
 * the end, whether the service keeps privacy data or not (headOf). The text is
 * cut before it is redacted too, so a huge paste costs no pattern time in the
 * turn's path: `margin` characters later, as markers may make it shorter.
 * @returns {{text: string, secretOnly: boolean, kinds: string[], cut: boolean, kept?: boolean}}
 *   `cut`: words after `text` are missing.
 */
export function redactHead(settings, text, max, margin = REDACT_MARGIN) {
  const raw = String(text ?? '');
  const near = headOf(raw, max + margin);
  const found = redactFor(settings, near);
  const head = headOf(found.text, max);
  return { ...found, text: head, cut: near.length < raw.length || head.length < found.text.length };
}

// The fields of a request that name something and say nothing: ids, digests and
// handles, which must arrive as they are. Every other string is words.
export const NAMES = new Set([
  'user_id', 'session_id', 'client_session_id', 'request_id', 'turn_key', 'previous_turn_key',
  'forget_turn_key', 'request_key',
  'choose_ref', 'progress', 'conversation', 'cursor', 'memory_id', 'revision_id', 'expected_revision_id',
  'expected_content_hash', 'evidence_id', 'selection', 'reword', 'bundled', 'plan_binding', 'admission',
  'span_intent', 'intent_key', 'match_key', 'replay_session_id', 'replay_add_id',
]);

/**
 * A request's body as it leaves for a service at the address of another computer: without the
 * privacy data in its words, whoever wrote them and whenever. What sends a request asks this
 * for each one that goes there (http.mjs, the MCP server).
 * @returns {{body: object, kinds: string[]}} `kinds`: of what was taken out.
 */
export function leaving(body) {
  const kinds = new Set();
  const without = (value, name) => {
    if (typeof value === 'string' && !NAMES.has(name)) {
      const found = redactText(value);
      for (const kind of found.kinds) kinds.add(kind);
      return found.text;
    }
    if (Array.isArray(value)) return value.map((item) => without(item, name));
    if (!value || typeof value !== 'object') return value;
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, without(item, key)]));
  };
  const sent = without(body, '');
  // A queued read can outlive the local connection that supplied its predecessor.
  if (sent && typeof sent === 'object') delete sent.previous_turn_key;
  return { body: sent, kinds: [...kinds] };
}

// The person is told once, for a service at the address of another computer,
// that privacy data was left out: the file waits until takeLeftOut renames it.
// (The MCP server says so in the result of the tool call.)
const LEFT_OUT = 'left-out.json';
const LEFT_OUT_TOLD = 'left-out-told.json';
/** What the person is told then; the MCP server says it too. */
export const LEFT_OUT_MESSAGE = 'The memory service is on another computer. QuoteMem never sends privacy data there '
  + '(email addresses, phone numbers, passwords, keys), so it left that out: it is not saved there, and it cannot be used to search or forget there.';

export function noteLeftOut(settings) {
  if (!settings?.stateDir || onThisComputer(settings.url)) return;
  try {
    if (![LEFT_OUT, LEFT_OUT_TOLD].some((name) => fs.existsSync(ownerFile(settings, name)))) {
      writeFileAtomic(ownerFile(settings, LEFT_OUT), `${JSON.stringify({ at: Date.now() })}\n`);
    }
  } catch {
    // Nothing was sent; only the note is missing.
  }
}

/** Whether the person has still to be told that privacy data was left out (noteLeftOut). */
export function leftOut(settings) {
  return Boolean(settings?.stateDir) && !onThisComputer(settings.url) && fs.existsSync(ownerFile(settings, LEFT_OUT));
}

/** Take that notice: true for one caller only, whatever the chat. */
export function takeLeftOut(settings) {
  if (!leftOut(settings)) return false;
  try {
    fs.renameSync(ownerFile(settings, LEFT_OUT), ownerFile(settings, LEFT_OUT_TOLD));
    return true;
  } catch {
    return false;
  }
}

// Each update has its own name. A cleaner can retire only the records it read.
const pendingFile = (dir, kind) =>
  path.join(dir, `${kind}-${randomBytes(16).toString('hex')}.json`);

// A failed scan must leave pending cleanup in place.
function entries(dir) {
  try {
    return fs.readdirSync(dir);
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw error;
  }
}

function pending(dir, kind, files = entries(dir)) {
  return files.filter(name => name.startsWith(kind + '-')
    && /^[a-f0-9]{32}\.json$/.test(name.slice(kind.length + 1)))
    .map(name => path.join(dir, name));
}

// Off removes the ticket first. A writer past its last check loses the rename source.
function cancelKeep(ticket) {
  try { removeFile(ticket); } finally { removeFile(ticket + '.ready'); }
}

// Only a new permission or a new path needs to publish a record.
function registerKeep(settings) {
  const { url, userId, store, contextFile } = settings;
  const file = secretsFile(settings);
  const seen = readJson(file, { busyThrows: true });
  if (seen?.kept && seen.url === url
      && (!contextFile || seen.contextFiles?.includes(contextFile))) return;
  checkParents(file);
  const dir = path.dirname(file);
  const ticket = pendingFile(dir, 'keep');
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  createWhole(ticket, JSON.stringify({ url, userId, store }), { flush: false });
  return { file, dir, ticket, seen };
}

function hearKeep(settings, grant) {
  if (!grant) return;
  const { url, userId, store } = settings;
  const { file, dir, ticket, seen } = grant;
  let lock;
  let revoked = false;
  try {
    lock = waitLock(`${file}.lock`);
    if (!lock || !fs.existsSync(ticket)) return;
    const known = readJson(file, { busyThrows: true });
    // Off came after this process read the permission it wants to extend.
    if (seen && !known) return;
    const records = known ? [known] : pending(dir, 'off')
      .map((receipt) => readJson(receipt, { busyThrows: true }));
    const ready = ticket + '.ready';
    createWhole(ready, JSON.stringify({
      kept: true, at: known?.at ?? Date.now(), url, userId, store,
      contextFiles: contextFiles(settings, records),
    }));
    if (fs.existsSync(ticket)) {
      renameOver(ready, file);
      flushFolder(dir);
      revoked = !fs.existsSync(ticket);
    }
  } finally {
    releaseLock(lock);
  }
  // Off took the ticket but not the prepared file, which Windows can hold for a moment.
  if (revoked && keepsSecrets(settings)) heardOff(settings);
}

/**
 * Note one successful answer of a checked service: its header says whether it
 * keeps privacy data. Off holds for all of this computer: the first plugin that
 * hears it cleans the files of the others too, which may not run for days.
 * Never throws.
 */
export function noteSecrets(settings, value, pending = null) {
  if (!settings?.stateDir || !onThisComputer(settings.url)) return;
  try {
    if (String(value ?? '').toLowerCase() === 'kept') {
      const grant = pending ? pending.grant : registerKeep(settings);
      try {
        hearKeep(settings, grant);
      } finally {
        if (grant && !pending) cancelKeep(grant.ticket);
      }
      return;
    }
    heardOff(settings);
    // Another process can register a new owner between consecutive answers.
    for (const other of keptOwners(settings)) {
      if (secretsFile(other) !== secretsFile(settings)) heardOff(other);
    }
  } catch {
    // A later answer retries outstanding cleanup.
  }
}

// An Off response can withdraw an outstanding grant even before the first answer arrives.
export async function privacyRequest(settings, send) {
  if (!settings?.stateDir || !onThisComputer(settings.url)) return send();
  let grant;
  try {
    grant = registerKeep(settings);
  } catch {
    // A failed registration cannot grant permission. Off still applies.
  }
  try {
    const answer = await send();
    if (answer.status >= 200 && answer.status < 300) {
      noteSecrets(settings, answer.headers[SECRETS_HEADER], { grant });
    }
    return answer;
  } finally {
    if (grant) {
      try { cancelKeep(grant.ticket); } catch { /* Off also removes abandoned tickets. */ }
    }
  }
}

// A failed rename still revokes Keep. Save the paths before unlinking if the disk allows.
function revoke(file, receipt) {
  try {
    renameOver(file, receipt);
    return null;
  } catch (error) {
    if (error.code === 'ENOENT') return null;
  }
  let lock;
  try { lock = tryLock(`${file}.lock`); } catch { /* a full disk still permits removal */ }
  try {
    const record = readJson(file);
    let fallback;
    if (record) {
      try { createWhole(receipt, JSON.stringify(record)); } catch { fallback = record; }
    }
    removeFile(file);
    return fallback;
  } finally {
    releaseLock(lock);
  }
}

// Cancel earlier publishers before revoking permission. Keep paths until all are clean.
function heardOff(settings) {
  const file = secretsFile(settings);
  const dir = path.dirname(file);
  const off = path.join(dir, 'off.json');
  try {
    checkParents(file);
    let fallback;
    try {
      for (const ticket of pending(dir, 'keep')) cancelKeep(ticket);
    } finally {
      fallback = revoke(file, pendingFile(dir, 'off'));
    }
    const receipts = pending(dir, 'off');
    const records = receipts.map((receipt) => readJson(receipt, { busyThrows: true }));
    if (fallback) records.push(fallback);
    if (!records.length && readJson(off)) return;
    const contexts = contextFiles(settings, records);
    const { complete } = rewriteOwner(settings, null, contexts);
    if (records.includes(null)) return;
    if (!complete) {
      if (!fallback && receipts.length <= 1) return;
      // Repeated switches during a busy write need only one copy of the paths.
      const merged = { ...records[0], contextFiles: contexts };
      createWhole(pendingFile(dir, 'off'), JSON.stringify(merged));
    }
    for (const receipt of receipts) removeFile(receipt);
    if (complete) writeFileAtomic(off, '{}\n');
  } catch {
    // Keep cleaning the other owners.
  }
}

// A ticket can disappear when its writer publishes. Read the permission after it.
function* keptOwners({ stateDir, url, store }) {
  for (const dir of stateFolders(stateDir, process.env)) {
    const owners = path.join(dir, 'owners');
    for (const name of namesIn(owners)) {
      const owner = path.join(owners, name);
      const files = namesIn(owner);
      const writers = pending(owner, 'keep', files);
      const receipts = pending(owner, 'off', files);
      if (files.length && !writers.length && !receipts.length && !files.includes('secrets.json')) {
        continue;
      }
      const record = writers.map(file => readJson(file)).find(Boolean)
        ?? readJson(path.join(owner, 'secrets.json'))
        ?? receipts.map(file => readJson(file)).find(Boolean);
      if (!record) continue;
      const same = store && record.store ? record.store === store : sameService(record.url, url);
      if (same) yield { ...record, stateDir: dir };
    }
  }
}

/**
 * This state folder's salt for forgotten value digests (64 hex), made once.
 * @throws {Error} when the salt is there and cannot be read: a new one would make
 *   the digests of the old one useless.
 */
export function valueSalt(settings) {
  const file = path.join(settings.stateDir, 'secrets.key');
  try {
    const known = readOwn(file, 'utf8').trim();
    if (/^[0-9a-f]{64}$/.test(known)) return known;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const made = randomBytes(32).toString('hex');
  writeFileAtomic(file, `${made}\n`);
  return made;
}

/** The request headers of content sent unredacted; none otherwise. */
export function declaredHeaders(settings) {
  if (!keepsSecrets(settings)) return {};
  try {
    return { [SECRETS_HEADER]: 'kept', [SALT_HEADER]: valueSalt(settings) };
  } catch {
    return { [SECRETS_HEADER]: 'kept' };
  }
}

/** The digest of one value under a salt, as the service computes it. */
export function valueDigest(saltHex, value) {
  return createHmac('sha256', Buffer.from(saltHex, 'hex')).update(normalizeValue(value), 'utf8').digest('hex');
}

const WINDOW_BASE = 131;
const WINDOW_MODULUS = 65521;

function windowsByLength(windows) {
  const lengths = new Map();
  for (const window of Array.isArray(windows) ? windows : []) {
    if (!window || !Number.isInteger(window.length) || window.length < 1) continue;
    if (!Number.isInteger(window.fp) || typeof window.digest !== 'string') continue;
    if (!lengths.has(window.length)) lengths.set(window.length, new Map());
    const prints = lengths.get(window.length);
    if (!prints.has(window.fp)) prints.set(window.fp, new Set());
    prints.get(window.fp).add(window.digest);
  }
  return lengths;
}

function windowDigest(saltHex, text) {
  return createHmac('sha256', Buffer.from(saltHex, 'hex')).update(text, 'utf8').digest('hex');
}

/**
 * `text` (composed) with every window of a forgotten value masked: a window of a
 * listed length whose rolling hash matches is checked by its keyed digest.
 */
export function maskWindows(text, saltHex, windows) {
  if (typeof text !== 'string') return text;
  const lengths = windows instanceof Map ? windows : windowsByLength(windows);
  if (!lengths.size) return text;
  const points = Array.from(text.normalize('NFC'));
  const spans = [];
  for (const [length, prints] of lengths) {
    if (length > points.length) continue;
    let power = 1;
    for (let index = 1; index < length; index += 1) power = (power * WINDOW_BASE) % WINDOW_MODULUS;
    let rolling = 0;
    for (let index = 0; index < length; index += 1) rolling = (rolling * WINDOW_BASE + points[index].codePointAt(0)) % WINDOW_MODULUS;
    for (let start = 0; start + length <= points.length; start += 1) {
      if (start) {
        const out = (points[start - 1].codePointAt(0) * power) % WINDOW_MODULUS;
        rolling = (((rolling - out + WINDOW_MODULUS) % WINDOW_MODULUS) * WINDOW_BASE + points[start + length - 1].codePointAt(0)) % WINDOW_MODULUS;
      }
      const digests = prints.get(rolling);
      if (digests && digests.has(windowDigest(saltHex, points.slice(start, start + length).join('')))) spans.push([start, start + length]);
    }
  }
  if (!spans.length) return text;
  spans.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const merged = [];
  for (const [start, end] of spans) {
    const last = merged[merged.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  let out = '';
  let cursor = 0;
  for (const [start, end] of merged) {
    out += points.slice(cursor, start).join('') + FORGOTTEN_MARK;
    cursor = end;
  }
  return out + points.slice(cursor).join('');
}

/** `text` with every token whose digest is in `digests` masked. */
function maskValues(text, saltHex, digests) {
  if (typeof text !== 'string' || !digests.size) return text;
  const spans = [];
  for (const [start, end] of matchTokens(text)) {
    if (!digests.has(valueDigest(saltHex, text.slice(start, end)))) continue;
    if (spans.some(([a, b]) => a <= start && end <= b)) continue;
    for (let i = spans.length - 1; i >= 0; i -= 1) if (start <= spans[i][0] && spans[i][1] <= end) spans.splice(i, 1);
    spans.push([start, end]);
  }
  if (!spans.length) return text;
  spans.sort((a, b) => a[0] - b[0]);
  let out = '';
  let cursor = 0;
  for (const [start, end] of spans) {
    out += text.slice(cursor, start) + FORGOTTEN_MARK;
    cursor = end;
  }
  return out + text.slice(cursor);
}

function maskLeaves(value, mask, name = '') {
  if (typeof value === 'string') return mask(value, name);
  if (!value || typeof value !== 'object') return value;
  for (const [key, item] of Object.entries(value)) value[key] = maskLeaves(item, mask, key);
  return value;
}

const WORDS = new Set(['content', 'text', 'statement', 'previous']);

function hideWords(text, name) {
  return WORDS.has(name) ? redactText(text).text : text;
}

/** Preserve the exact operation on every uncertain delivery. */
export function hideUnsent(job) {
  if (job.sending || job.maybeSent || job.accepted) return;
  maskLeaves(job.body, hideWords);
  delete job.secrets;
}

// The folders of a state folder whose files hold the person's words: the
// chats, the replies and digests kept for Cursor, and what is still to send.
export const WORD_FOLDERS = ['sessions', 'replies', 'digests', 'queue'];
const WORDS_LOCK_STALE_MS = 15_000;

/** The lock of a file of words. The replies of one chat share one. */
export function wordsLock(file) {
  const dir = path.dirname(file);
  if (path.basename(dir) !== 'replies') return `${file}.lock`;
  return path.join(dir, `${path.basename(file).split('.')[0]}.lock`);
}

// Take the privacy data out of what a file of words holds.
function hideFile(file, data) {
  if (path.basename(path.dirname(file)) === 'queue') {
    hideUnsent(data);
    return;
  }
  maskLeaves(data, hideWords);
  // The last message is sealed: it stays only when it held none (HookMemory.keepLast).
  if (data.lastSafe !== true) {
    delete data.lastUser;
    delete data.lastReadKey;
  }
}

/**
 * Write a file of the person's words, as they are only while the service of
 * its owner keeps privacy data. The caller holds the file's lock (wordsLock).
 */
export function writeWords(settings, file, data) {
  if (keepsSecrets(settings)) {
    writeFileAtomic(file, JSON.stringify(data));
    // Another process may have heard Off, and cleaned the other files, during the write.
    if (keepsSecrets(settings)) return;
  }
  hideFile(file, data);
  writeFileAtomic(file, JSON.stringify(data));
}

// Rewrite a file of plain text. Whether it changed.
function rewriteText(file, mask) {
  let text;
  try {
    text = readOwn(file, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
  const clean = mask(text);
  if (clean === text) return false;
  writeFileAtomic(file, clean);
  return true;
}

const hideText = (text) => redactText(text).text;

// A path must be visible to cleanup before it can hold private context.
function keepsContext(settings) {
  const files = permission(settings)?.contextFiles;
  return Array.isArray(files) && files.includes(settings.contextFile);
}

/** Write the file an agent reads its context from (goose), under the rule of writeWords. */
export function writeContext(settings, text) {
  const file = settings.contextFile;
  const lock = keepsContext(settings) && waitLock(ownerFile(settings, 'context.lock'));
  try {
    if (!lock || !keepsContext(settings)) return writeFileAtomic(file, hideText(text));
    writeFileAtomic(file, text);
    if (!keepsContext(settings)) rewriteText(file, hideText);
  } finally {
    releaseLock(lock);
  }
}

// The names of the files of words in `dir` by the lock that guards them. A lock
// whose file is not there counts too: the process that holds it may still write
// words it read before.
function guarded(dir, names) {
  const guards = new Map();
  for (const name of names) {
    const file = tempTarget(name) ?? name;
    const words = file.endsWith('.json');
    if (!words && !name.endsWith('.lock')) continue;
    const guard = words ? wordsLock(path.join(dir, file)) : path.join(dir, name);
    if (!guards.has(guard)) guards.set(guard, []);
    if (words) guards.get(guard).push(name);
  }
  return guards;
}

// Rewrite one file of words of `owner`, whose lock is held. Whether it changed.
function rewriteFile(file, owner, forgotten) {
  const data = file.endsWith('.done.json') ? null : readJson(file, { busyThrows: true });
  if (!data) return false;
  if (path.basename(path.dirname(file)) === 'queue') {
    if (data.sending || data.maybeSent || data.accepted) return false;
  } else if (data.user !== owner && (!forgotten || data.user)) {
    return false;
  }
  const original = JSON.stringify(data);
  if (forgotten) {
    delete data.lastUser;
    delete data.lastReadKey;
    maskLeaves(data, forgotten);
  } else {
    hideFile(file, data);
  }
  const text = JSON.stringify(data);
  if (text === original) return false;
  writeFileAtomic(file, text);
  return true;
}

function rewriteOwner(settings, forgotten, contexts = contextFiles(settings)) {
  const owner = ownerKey(settings.url, settings.userId, settings.store);
  let changed = 0;
  // A writer may still publish a file after this pass has read it.
  let complete = !contexts.length || !lockHeld(ownerFile(settings, 'context.lock'));
  for (const file of contexts) {
    try {
      if (rewriteText(file, forgotten ?? hideText)) changed += 1;
    } catch {
      complete = false;
    }
  }
  for (const folder of WORD_FOLDERS) {
    const dir = path.join(settings.stateDir, folder);
    let names;
    try {
      names = fs.readdirSync(dir);
    } catch (error) {
      if (error.code !== 'ENOENT') complete = false;
      continue;
    }
    // The name of a queued job says whose it is; the other files say it inside.
    if (folder === 'queue') names = names.filter((name) => name.includes(`-${owner}-`));
    for (const [guard, files] of guarded(dir, names)) {
      let lock = null;
      try {
        lock = tryLock(guard, { staleMs: WORDS_LOCK_STALE_MS });
        if (!lock) { complete = false; continue; }
        for (const name of files) {
          const file = path.join(dir, name);
          // Its writer holds this lock, so a copy still here is of a process that was killed.
          if (name.endsWith('.tmp')) removeFile(file);
          else if (rewriteFile(file, owner, forgotten)) changed += 1;
        }
      } catch {
        complete = false;
      } finally {
        releaseLock(lock);
      }
    }
  }
  return { changed, complete };
}

/** A forget masks the service's digests. Off uses the plugin's own detector. */
export function maskForgotten(settings, forgottenDigests, forgottenWindows) {
  const digests = new Set((Array.isArray(forgottenDigests) ? forgottenDigests : [])
    .filter((d) => typeof d === 'string'));
  const windows = windowsByLength(forgottenWindows?.v === 1 ? forgottenWindows.windows : []);
  if ((!digests.size && !windows.size) || !settings?.stateDir) return 0;
  try {
    const salt = valueSalt(settings);
    const mask = (text) => maskWindows(maskValues(text, salt, digests), salt, windows);
    return rewriteOwner(settings, mask).changed;
  } catch {
    return 0;
  }
}
