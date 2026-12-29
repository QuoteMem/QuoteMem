// Only the fields below cross either boundary, from a hook or into a report.
import { randomInt } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import util from 'node:util';

import { readOwn } from './files.mjs';
import { releaseLock, waitLock, writeFileAtomic } from './lock.mjs';

const MAX_LOG_BYTES = 256 * 1024;
// The lines of QUOTEMEM_DEBUG have a file of their own beside the faults, of the same size:
// they are many, and push no fault out.
const debugFile = (file) => path.join(
  path.dirname(file), `${path.basename(file, '.log')}.debug.log`);
// So many equal faults of one day stand in a log file as they came. One more
// line counts the others.
const DAY_FAULTS = 10;
const run = Array.from({ length: 10 }, () => String.fromCharCode(97 + randomInt(26))).join('');
const words = (text) => new Set(text.trim().split(/\s+/));
const events = words(`
  probe-write contact-write result-write queue-write flusher-spawn chat-forgets
  drop forget-drop abandoned passed file-held retry busy held overflow queue-elsewhere flusher-lock-lost
  recovered capture-auth unread read forget pending retry-read deleted stored capture-deferred
  capture-repair multi-user listener unchecked recall recall-auth queued notice prompt
  recall-held forgets forget-read reply hold transcript-changed transcript-large
  transcript-unmatched catch-up begin end start idle-lock-lost idle-queued detached-direct
  flusher flusher-direct flusher-exit lifecycle autostart autostart-reason autostart-slow
  autostart-lock autostart-spawn autostart-replace settings problem no-llm pre-step
  capture-bug forget-tool forget-wait forget-held hook moim moim-unset reply-buffer
  reply-take ignored exit-watch flush pump lookup message reply-lookup turn-end event
  events left-queued runtime register no-events sender mcp mcp-retry
`);
// What is wrong with the certificate of a service on another computer: the codes that Node
// documents (tls, "X509 certificate error codes"), and the one for another host's certificate.
const certificateCodes = words(`
  UNABLE_TO_GET_ISSUER_CERT UNABLE_TO_GET_CRL UNABLE_TO_DECRYPT_CERT_SIGNATURE
  UNABLE_TO_DECRYPT_CRL_SIGNATURE UNABLE_TO_DECODE_ISSUER_PUBLIC_KEY CERT_SIGNATURE_FAILURE
  CRL_SIGNATURE_FAILURE CERT_NOT_YET_VALID CERT_HAS_EXPIRED CRL_NOT_YET_VALID CRL_HAS_EXPIRED
  ERROR_IN_CERT_NOT_BEFORE_FIELD ERROR_IN_CERT_NOT_AFTER_FIELD ERROR_IN_CRL_LAST_UPDATE_FIELD
  ERROR_IN_CRL_NEXT_UPDATE_FIELD OUT_OF_MEM DEPTH_ZERO_SELF_SIGNED_CERT SELF_SIGNED_CERT_IN_CHAIN
  UNABLE_TO_GET_ISSUER_CERT_LOCALLY UNABLE_TO_VERIFY_LEAF_SIGNATURE CERT_CHAIN_TOO_LONG
  CERT_REVOKED INVALID_CA PATH_LENGTH_EXCEEDED INVALID_PURPOSE CERT_UNTRUSTED CERT_REJECTED
  HOSTNAME_MISMATCH ERR_TLS_CERT_ALTNAME_INVALID
`);
// The system's own names, those of a failed name lookup (EAI_AGAIN) among them. A runtime
// other than Node may have no such map.
const systemCodes = [...Object.keys(os.constants.errno),
  ...[...(util.getSystemErrorMap?.() ?? new Map()).values()].map(([name]) => name)];
const networkCodes = new Set([...systemCodes, ...certificateCodes, 'ELISTENER', 'ENOTFOUND']);

/** Keep transport errors out of notes, even on runtimes without the system map. */
export function isNetworkCode(code) {
  return networkCodes.has(code) || /^(E[A-Z]+|UND_ERR\w*)$/.test(code);
}

// `other` stands for any other code. An answer had it, so the service's line of the same request
// says it: whatever keeps a request from the service is in these lists.
const codes = new Set([...networkCodes, ...words(`
  AbortError TimeoutError timeout error other
  invalid_request operation_conflict delivery_busy service_unhealthy internal busy
  index_rebuilding repair_required multi_user_required private_dataset unauthorized
  forbidden not_found unavailable invalid_token connection retry exhausted unreadable
  retention expired missing_source foreign older no-answer no-token other-url disabled
  starting started failed stopped waiting paused empty idle-busy idle-empty handed-over idle-limit
  no_read_route unexpected_answer answer_part http_401 http_403 http_404 http_429 http_500 http_503
  refused deferred unknown service_starting authentication_failed plain-http url token
  settings-file bad-port off
`)]);
const numbers = words(
  'pid status ms count times attempts plans forgotten sentences earlier held stale'
);
const id = (value) => typeof value === 'string' && /^[a-z]{10}$/.test(value);
function valid(key, value) {
  if (numbers.has(key)) return Number.isSafeInteger(value) && value >= 0;
  if (key === 'code') return codes.has(value);
  if (key === 'req') return id(value);
  return key === 'job' && typeof value === 'string' && /^\d{15}-\d{1,10}-\d{6}$/.test(value);
}

function checked(line) {
  if (typeof line !== 'string' || line.length > 1024) return null;
  try {
    const { t, run, event, level, pid, ...fields } = JSON.parse(line);
    if (typeof t !== 'string' || t.length !== 24 || new Date(t).toISOString() !== t
        || !id(run) || !events.has(event) || !['fault', 'info'].includes(level)
        || !valid('pid', pid) || Object.entries(fields).some(([k, v]) => !valid(k, v))) return null;
    return JSON.stringify({ t, run, event, level, pid, ...fields });
  } catch {
    return null;
  }
}

const equalTo = ({ event, status, code }) => [event, status, code].join(':');

// The repeats a process has counted and not yet reported go out as it ends.
const unreported = new Set();
process.on('exit', () => {
  for (const flush of unreported) flush();
  // Give the last writer a chance to finish. All pending files share one exit budget.
  const end = performance.now() + 1000;
  for (const file of pending.keys()) writeLines(file, undefined, Math.max(0, end - performance.now()));
});

/** A process reports at most ten equal faults and a count per minute. */
export function makeLog(settings, write = (line) => console.warn(line)) {
  const repeats = new Map();
  const emit = (row) => {
    try {
      write(JSON.stringify({ t: new Date().toISOString(), run, pid: process.pid, ...row }));
    } catch { /* A diagnostic cannot fail a turn. */ }
  };
  const flush = () => {
    for (const { row, times } of repeats.values()) {
      if (times) emit({ ...row, times });
    }
    repeats.clear();
    unreported.delete(flush);
  };
  let minute = Math.floor(Date.now() / 60000);
  const log = (level, event, fields, limit) => {
    if (!events.has(event)) return;
    const row = { event, level };
    for (const [key, value] of Object.entries(fields ?? {})) {
      if (key === 'pid' || key === 'times') continue;
      if (valid(key, value)) row[key] = value;
      else if (key === 'code' && typeof value === 'string' && value) row.code = 'other';
    }
    if (limit) {
      const now = Math.floor(Date.now() / 60000);
      if (now !== minute) { flush(); minute = now; }
      const key = equalTo(row);
      if (!repeats.has(key)) {
        if (repeats.size >= 512) return;
        repeats.set(key, { row, count: 0, times: 0 });
      }
      const entry = repeats.get(key);
      if (++entry.count > limit) {
        entry.times++;
        unreported.add(flush);
        return;
      }
    }
    emit(row);
  };
  return {
    warn(event, fields) { log('fault', event, fields, 10); },
    warnOnce(event, fields) { log('fault', event, fields, 1); },
    debug(event, fields) { if (settings.debug) log('info', event, fields, 0); },
    flush,
  };
}

// The text of a log file with one more fault counted in it, or null when the
// fault gets a line of its own.
function counted(text, row) {
  const day = '{"t":"' + row.t.slice(0, 10);
  let alone = 0;
  let times = row.times ?? 1;
  const lines = text.split('\n').filter((line) => {
    const one = line.startsWith(day) && line.includes(row.event) && checked(line);
    const other = one ? JSON.parse(one) : null;
    if (other?.level !== 'fault' || equalTo(other) !== equalTo(row)) return line !== '';
    if (!other.times) alone += 1;
    times += other.times ?? 0;
    return !other.times;
  });
  if (!row.times && alone < DAY_FAULTS) return null;
  return [...lines, JSON.stringify({ ...row, times }), ''].join('\n');
}

function appendLine(file, { row, text }) {
  const stat = fs.lstatSync(file, { throwIfNoEntry: false });
  if (stat && (!stat.isFile() || stat.nlink !== 1)) return;
  const whole = row.level === 'fault' && stat?.size <= MAX_LOG_BYTES
    ? counted(readOwn(file, 'utf8'), row) : null;
  if (whole && Buffer.byteLength(whole) <= MAX_LOG_BYTES) {
    writeFileAtomic(file, whole, { flush: false });
    return;
  }
  if (stat && stat.size + Buffer.byteLength(text) + 1 > MAX_LOG_BYTES) {
    fs.renameSync(file, file + '.1');
  }
  fs.appendFileSync(file, text + '\n', { mode: 0o600, flag: 'a' });
}

// Writers in one process share a backlog. Only checked lines can wait for a turn.
const MAX_PENDING = 16;
const pending = new Map();
let waiting = 0;

function writeLines(file, entry, timeoutMs) {
  let lock;
  try {
    lock = waitLock(file + '.lock', { staleMs: 5000, timeoutMs });
    const lines = pending.get(file) ?? [];
    if (!lock) {
      if (entry && waiting < MAX_PENDING) {
        lines.push(entry);
        pending.set(file, lines);
        waiting++;
      }
      return;
    }
    pending.delete(file);
    waiting -= lines.length;
    if (entry) lines.push(entry);
    for (const line of lines) {
      try { appendLine(file, line); } catch { /* A failed rotation drops just this line. */ }
    }
  } catch {
    // A lock error cannot fail a hook or its exit.
  } finally {
    releaseLock(lock);
  }
}

/** Every hook uses the same lock for a file and counts repeated faults by day. */
export function fileSink(faults) {
  return (line) => {
    const text = checked(line);
    if (!text) return;
    const row = JSON.parse(text);
    const file = row.level === 'fault' ? faults : debugFile(faults);
    writeLines(path.resolve(file), { row, text });
  };
}

// The checked lines of one log file, never its own bytes: a line whose JSON
// parses can still hold anything.
function linesOf(file) {
  try {
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.size > MAX_LOG_BYTES) return [];
    return readOwn(file, 'utf8').split('\n').map(checked).filter(Boolean);
  } catch {
    return []; // A host may have no log.
  }
}

/**
 * At most `most` lines of the logs in these folders. The folders take turns,
 * each with its faults before its other lines and the newest first, so no
 * host's log keeps another's fault out.
 */
export function reportLines(folders, most = 1000) {
  const logs = folders.map((folder) => ['quotemem.log', 'quotemem.debug.log']
    .flatMap((name) => [`${name}.1`, name])
    .flatMap((name) => linesOf(path.join(folder, name)))
    // Each line begins with its time: its text sorts by it.
    .sort()
    .map((text, at) => ({ text, at, fault: JSON.parse(text).level === 'fault' }))
    .sort((a, b) => b.fault - a.fault || b.at - a.at));
  const taken = logs.map(() => []);
  let left = most;
  for (let turn = 0; left > 0 && logs.some((rows) => turn < rows.length); turn += 1) {
    for (const [at, rows] of logs.entries()) {
      if (left > 0 && turn < rows.length) {
        taken[at].push(rows[turn]);
        left -= 1;
      }
    }
  }
  return taken.flatMap((rows) => rows.sort((a, b) => a.at - b.at).map(({ text }) => text));
}
