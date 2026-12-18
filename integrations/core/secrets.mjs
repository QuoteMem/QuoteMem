// Whether the service keeps secrets (QUOTEMEM_PRIVACY_DATA=keep), as the plugins
// learn it. A service that keeps them marks its successful answers with
// `x-quotemem-secrets: kept`; the plugin then keeps
// owners/<owner>/secrets.json ({kept, at}) in its state folder and stops
// redacting what it sends and keeps for that owner (redactFor). An answer
// without the header removes the file. Only a service on this computer that
// passed the listener check counts, so the plugins always redact for a service
// on another computer. Every request whose content was not redacted says so
// with the same header, and carries `x-quotemem-value-salt`: the key of the
// digests the service returns of the values a forget removed
// (`forgotten_value_digests`), which the plugin masks in its own session and
// queue files (maskForgotten). A service that finds a value by its own
// characters also returns `forgotten_value_windows` (version 1): for each long
// value its length, a 16-bit rolling hash and its digest; the plugin slides the
// hash over every text of those files (composed, JSON strings decoded) and masks
// each window whose digest matches, wherever the value stands (maskWindows).

import { createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { ownerKey } from './capture.mjs';
import { onThisComputer } from './listener.mjs';
import { matchTokens, normalizeValue, redactText } from './redact.mjs';

export const SECRETS_HEADER = 'x-quotemem-secrets';
export const SALT_HEADER = 'x-quotemem-value-salt';
export const FORGOTTEN_MARK = '[REDACTED:credential]';

/** The owner's file saying the service keeps secrets. */
export function secretsFile(settings) {
  return path.join(settings.stateDir, 'owners', ownerKey(settings.url, settings.userId), 'secrets.json');
}

/** Whether the service of this owner keeps secrets, as its last answer said. */
export function keepsSecrets(settings) {
  if (!settings?.stateDir || !onThisComputer(settings.url)) return false;
  try {
    return JSON.parse(fs.readFileSync(secretsFile(settings), 'utf8'))?.kept === true;
  } catch {
    return false;
  }
}

/** `redactText`, or the text as written when the service keeps secrets. */
export function redactFor(settings, text) {
  if (keepsSecrets(settings)) return { text: String(text ?? ''), secretOnly: false, kinds: [] };
  return redactText(text);
}

function writePrivate(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const staged = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(staged, text, { mode: 0o600 });
  fs.renameSync(staged, file);
}

/**
 * Note one successful answer of a checked service: its header says whether it
 * keeps secrets. Never throws.
 */
export function noteSecrets(settings, value) {
  if (!settings?.stateDir || !onThisComputer(settings.url)) return;
  try {
    if (String(value ?? '').toLowerCase() === 'kept') {
      if (!keepsSecrets(settings)) writePrivate(secretsFile(settings), `${JSON.stringify({ kept: true, at: Date.now() })}\n`);
    } else {
      fs.rmSync(secretsFile(settings), { force: true });
    }
  } catch {
    // The plugin keeps redacting: the safe side.
  }
}

/** This state folder's salt for forgotten value digests (64 hex), made once. */
export function valueSalt(settings) {
  const file = path.join(settings.stateDir, 'secrets.key');
  try {
    const known = fs.readFileSync(file, 'utf8').trim();
    if (/^[0-9a-f]{64}$/.test(known)) return known;
  } catch {
    // made below
  }
  const made = randomBytes(32).toString('hex');
  writePrivate(file, `${made}\n`);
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

/** The rolling hash of a value's code points, as the service computes it. */
export function windowFingerprint(value) {
  let found = 0;
  for (const point of String(value).normalize('NFC')) found = (found * WINDOW_BASE + point.codePointAt(0)) % WINDOW_MODULUS;
  return found;
}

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
export function maskValues(text, saltHex, digests) {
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

function maskLeaves(value, saltHex, digests, windows) {
  if (typeof value === 'string') return maskWindows(maskValues(value, saltHex, digests), saltHex, windows);
  if (Array.isArray(value)) return value.map((item) => maskLeaves(item, saltHex, digests, windows));
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, maskLeaves(item, saltHex, digests, windows)]));
  }
  return value;
}

function rewrite(file, saltHex, digests, windows, sessionOwner) {
  let text;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch {
    return false;
  }
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    return false;
  }
  const original = JSON.stringify(data);
  // Never carry a previous prompt through a successful secret removal.
  // Its encrypted text cannot be examined by the ordinary leaf matcher.
  if (sessionOwner && data?.user === sessionOwner) delete data.lastUser;
  const masked = JSON.stringify(maskLeaves(data, saltHex, digests, windows));
  if (masked === original) return false;
  writePrivate(file, `${masked}\n`);
  return true;
}

/**
 * Mask the values a forget removed in this owner's kept session texts and
 * unsent queue items: as whole tokens by their digests, and by their windows
 * (`forgotten_value_windows`, version 1) wherever they stand. Returns how many
 * files changed; never throws.
 */
export function maskForgotten(settings, forgottenDigests, forgottenWindows) {
  const digests = new Set((Array.isArray(forgottenDigests) ? forgottenDigests : []).filter((d) => typeof d === 'string'));
  const windows = windowsByLength(forgottenWindows?.v === 1 ? forgottenWindows.windows : []);
  if ((!digests.size && !windows.size) || !settings?.stateDir) return 0;
  let changed = 0;
  try {
    const saltHex = valueSalt(settings);
    const owner = ownerKey(settings.url, settings.userId);
    for (const folder of ['sessions', 'queue']) {
      let names = [];
      try {
        names = fs.readdirSync(path.join(settings.stateDir, folder));
      } catch {
        continue;
      }
      for (const name of names) {
        if (!name.endsWith('.json')) continue;
        if (folder === 'queue' && !name.includes(`-${owner}-`)) continue;
        if (rewrite(path.join(settings.stateDir, folder, name), saltHex, digests, windows, folder === 'sessions' ? owner : null)) changed += 1;
      }
    }
  } catch {
    // Best effort: the service already forgot the values.
  }
  return changed;
}
