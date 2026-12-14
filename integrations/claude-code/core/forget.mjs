// Silent forget: carry out a user's request to forget something through
// QuoteMem's forget by statement (prepare, then confirm the plan).
//
// Whether a message asks to forget, and what, is the memory service's to
// say: the plugin sends each user message (with the previous one, for "forget
// what I just said") to POST /memory/forget/read, and the service's parse
// answers the requests it holds (readForgetRequests). The plugin reads no
// request itself. Each request is then forgotten by its statement, with the
// service's key of the request, so the prepare reuses the read's parse and the
// turn's Add joins its own outcome of the request on the same key.
//
// Identity: every forget gets a deterministic request id from the session,
// the turn and the statement, so a repeated hook, a second install of the
// same hooks or the background flusher's retry replays the same operation.
// If the service's in-chat forget finished first, keyed prepare returns the
// completed receipt for the plugin to report without confirming.
import path from 'node:path';

import { MAX_ID_CHARS } from './config.mjs';
import { SESSION_KEEP_MS, ownerKey, sha16 } from './capture.mjs';
import { hitMemory } from './format.mjs';
import { isCommand } from './gate.mjs';
import { codeOf, errKind, postJson, retryAfterMs, retryable } from './http.mjs';
import { readJson, withLock, writeFileAtomic } from './lock.mjs';
import { homeDir } from './proc.mjs';
import { redactText } from './redact.mjs';
import { maskForgotten, redactFor } from './secrets.mjs';

export const MAX_FORGET_STATEMENT_CHARS = 1000;

const fold = (text) => text.replace(/[’ʼ]/g, "'");

// A statement as sent: white space folded, at most MAX_FORGET_STATEMENT_CHARS
// (cut at a space when there is one).
function bounded(text) {
  const t = String(text).split(/\s+/).filter(Boolean).join(' ');
  if (t.length <= MAX_FORGET_STATEMENT_CHARS) return t;
  const cut = t.slice(0, MAX_FORGET_STATEMENT_CHARS);
  return cut.includes(' ') ? cut.slice(0, cut.lastIndexOf(' ')) : cut;
}

// --------------------------------------------------------------- the flow

/** The deterministic request id of one forget. */
// ------------------------------------------- forgets to apply again
// What the user asked to forget, statements only (redacted of secrets, but
// in the user's words), in ~/.quotemem/forgotten/<owner>.json (0600 in a
// 0700 folder, one file per user and service): a forget a hook ran, and one
// the model ran through the MCP tools, which run in another process. A
// batch queued later that holds the user's words from before a forget gets
// that forget again, right behind it (HookMemory.enqueue), so words said
// before a forget and saved after it get that forget too: a turn read late from a
// transcript, or a turn of this run that Cursor's CLI saves only when the run
// ends. Kept as long as a turn said before it can still wait unsaved in a
// session file: a week (SESSION_KEEP_MS); a session file older than that is
// closed and its turns queued.
export const FORGOTTEN_KEEP_MS = SESSION_KEEP_MS;
const MAX_FORGOTTEN = 200;

function homeOf(env) {
  return homeDir(env ?? {});
}

/**
 * The files of an owner's forgets to apply again: in QUOTEMEM_STATE_DIR when
 * the environment sets it, and in ~/.quotemem. A forget is kept in each, and
 * read from each: an MCP server given QUOTEMEM_STATE_DIR in its own config
 * and hooks without it (or the other way round) still share
 * ~/.quotemem/forgotten. Without QUOTEMEM_STATE_DIR there is one file.
 */
export function forgottenFiles(env, { url, userId }) {
  const name = `${ownerKey(url, userId)}.json`;
  const home = path.join(homeOf(env), '.quotemem', 'forgotten', name);
  const stateDir = String(env?.QUOTEMEM_STATE_DIR ?? '').trim();
  if (!stateDir) return [home];
  const own = path.join(path.resolve(homeOf(env), stateDir.replace(/^~(?=$|[\\/])/, homeOf(env))), 'forgotten', name);
  return own === home ? [home] : [own, home];
}

/** The first of forgottenFiles: QUOTEMEM_STATE_DIR's when set, else ~/.quotemem's. */
export function forgottenFile(env, owner) {
  return forgottenFiles(env, owner)[0];
}

function keptIn(file) {
  const items = readJson(file)?.items;
  const since = Date.now() - FORGOTTEN_KEEP_MS;
  return (Array.isArray(items) ? items : []).filter((item) => typeof item?.statement === 'string' && Number(item.at) > since);
}

/** An owner's forgets of the last FORGOTTEN_KEEP_MS, from every file, oldest first: [{statement, at}]. */
export function forgottenOf(env, owner) {
  const seen = new Set();
  const out = [];
  for (const item of forgottenFiles(env, owner).flatMap(keptIn)) {
    const key = JSON.stringify([item.statement, Number(item.at)]);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out.sort((a, b) => Number(a.at) - Number(b.at));
}

/**
 * Keep a forget the user asked for, in every file of forgottenFiles: `at`,
 * when they asked (a batch with the user's words from before it gets the
 * forget again).
 * @param {object} owner - {url, userId}: the settings' service and user.
 */
export async function noteForgotten(env, owner, statement, at = Date.now()) {
  const redacted = redactText(String(statement ?? ''));
  const text = bounded(redacted.text);
  if (redacted.secretOnly || !text || !Number.isFinite(at)) return;
  for (const file of forgottenFiles(env, owner)) {
    await withLock(`${file}.lock`, () => {
      const kept = keptIn(file).filter((item) => !(item.statement === text && item.at === at));
      writeFileAtomic(file, JSON.stringify({ version: 1, items: [...kept, { statement: text, at }].slice(-MAX_FORGOTTEN) }));
    }, { timeoutMs: 2000, staleMs: 15_000 });
  }
}

/**
 * A key of a forget request's words, which tells the outcomes of the two
 * forget paths for the same request apart from others: the plugin's forget
 * by statement keeps it with its result, and the service's in-chat outcome
 * of the request is given it (chatForgetsOf). A hash of the words folded,
 * lower-cased and without edge punctuation (a # or % right after a word stays:
 * "C#" is not "C"); no word is kept. Null for no words.
 */
export function requestKey(words) {
  const text = fold(String(words ?? '')).normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').replace(/^[\s\p{P}]+|(?:\s|(?![#%])\p{P}|(?<![\p{L}\p{N}_#%])[#%])+$/gu, '');
  return text ? sha16(['forget-request', text]) : null;
}

export function forgetRequestId(sessionId, turnKey, statement) {
  const suffix = `:forget:${sha16([String(turnKey ?? ''), statement])}`;
  return `${String(sessionId).slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
}

/**
 * The prepare body of one forget, with the statement redacted (as written
 * when the service keeps secrets, so it can match a value).
 * @returns {object|null} null when the statement is only a secret.
 */
export function forgetBody(settings, sessionId, turnKey, statement, { requestKey: key = null } = {}) {
  const redacted = redactFor(settings, statement);
  if (redacted.secretOnly) return null;
  const text = bounded(redacted.text);
  if (!text) return null;
  const session = String(sessionId).slice(0, MAX_ID_CHARS);
  return {
    schema_version: 1,
    user_id: settings.userId,
    client_session_id: session,
    request_id: forgetRequestId(session, turnKey, statement),
    statement: text,
    // The service's key of a request its read found: the prepare reuses that read's parse,
    // and the turn's Add joins its own outcome of the request on it.
    ...(typeof key === 'string' && key ? { request_key: key } : {}),
  };
}

// ------------------------------------------- the service reads the request
// Whether a user message asks to forget, and what, is the service's to say:
// POST /memory/forget/read sends the message (and the previous one, for "forget what I just
// said") and the service's parse answers `yes` with its requests (each with the statement to
// forget, the service's key of the request, whether it refers back and whether its sentence
// also tells a new fact that is stored: keeps_rest), `no` (no request) or `unsure` (the parse
// could not settle a sentence that may be one: the service keeps its facts out of recall
// meanwhile, and the plugin forgets nothing on it). readForgetRequests names them `requests`,
// `none` and `unsure`. `hide_until`: how long the service keeps the request's facts out of
// recall; the plugin's own hold of the request ends with it.

/** The route of the service's reading of a message's forget requests. */
export const FORGET_READ_ROUTE = '/memory/forget/read';
/** The most characters of a message sent to be read. */
export const MAX_FORGET_READ_CHARS = 4000;
// The statuses a read answers, as readForgetRequests names them, and the most requests taken
// from one answer.
const READ_STATUSES = new Map([['yes', 'requests'], ['no', 'none'], ['unsure', 'unsure']]);
const MAX_READ_REQUESTS = 8;

// A message as the read is sent it: redacted as it is stored (unless the
// service keeps secrets), cut to MAX_FORGET_READ_CHARS; '' when it is only a secret.
function readText(settings, text) {
  const redacted = redactFor(settings, String(text ?? '').slice(0, MAX_FORGET_READ_CHARS * 2));
  return redacted.secretOnly ? '' : redacted.text.slice(0, MAX_FORGET_READ_CHARS).trim();
}

/** The deterministic id of one read of a message: by its session, its turn and its words. */
export function readRequestId(sessionId, turnKey, text) {
  const suffix = `:read:${sha16([String(turnKey ?? ''), String(text ?? '')])}`;
  return `${String(sessionId).slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
}

/**
 * The body of a read of one user message, or null when it holds nothing to read.
 * @param {string} previous - the user's previous message ('' for none).
 */
export function forgetReadBody(settings, sessionId, turnKey, text, previous = '') {
  const said = readText(settings, text);
  if (!said || isCommand(said)) return null;
  const before = readText(settings, previous);
  const session = String(sessionId).slice(0, MAX_ID_CHARS);
  return {
    schema_version: 1,
    user_id: settings.userId,
    client_session_id: session,
    turn_key: String(turnKey ?? '').slice(0, 256) || 'turn',
    text: said,
    ...(before ? { previous: before } : {}),
  };
}

// One request of a read's answer, or null when it is not one.
function readRequest(entry) {
  const statement = typeof entry?.statement === 'string' ? bounded(entry.statement) : '';
  const key = typeof entry?.request_key === 'string' ? entry.request_key : '';
  if (!statement || !key) return null;
  return { statement, requestKey: key, refersBack: entry.refers_back === true, keepsRest: entry.keeps_rest === true };
}

/**
 * Ask the service whether a message asks to forget, and what.
 * @returns {Promise<{status: 'requests'|'none'|'unsure', requests: {statement: string,
 *     requestKey: string, refersBack: boolean, keepsRest: boolean}[], hideUntil: number|null}
 *   | {status: 'absent'} | {status: 'retry', code: string, delay: number|null, held?: boolean, timeout?: boolean, sent?: boolean}
 *   | {status: 'auth'|'failed', code: string}>}
 *   `absent`: the service has no such route. `requests` lists only the requests to carry out;
 *   `unsure` lists none (the plugin forgets nothing on a sentence the parse did not settle).
 */
export async function readForgetRequests(settings, body, { signal } = {}) {
  let answer;
  try {
    answer = await postJson(settings, FORGET_READ_ROUTE, body, signal);
  } catch (error) {
    return { status: 'retry', code: errKind(error), delay: null, ...(error?.code === 'ELISTENER' ? { held: true } : {}), ...(signal?.aborted ? { timeout: true } : {}), ...(error?.sent ? { sent: true } : {}) };
  }
  if (answer.status === 404 || answer.status === 405) return { status: 'absent' };
  if (answer.status < 200 || answer.status >= 300) {
    const failed = failure(answer);
    return failed.status === 'retry' ? failed : { status: failed.status, code: failed.code };
  }
  const data = answer.data;
  const status = READ_STATUSES.get(data?.status);
  if (!status) return { status: 'failed', code: 'unexpected_answer' };
  const until = Date.parse(String(data.hide_until ?? ''));
  const hideUntil = Number.isFinite(until) ? until : null;
  if (status !== 'requests') return { status, requests: [], hideUntil };
  const requests = [];
  for (const entry of Array.isArray(data.requests) ? data.requests : []) {
    const request = readRequest(entry);
    if (request && !requests.some((known) => known.statement === request.statement)) requests.push(request);
    if (requests.length >= MAX_READ_REQUESTS) break;
  }
  if (requests.length === 0) return { status: 'failed', code: 'unexpected_answer' };
  return { status: 'requests', requests, hideUntil };
}

// Codes after which a plan must be prepared again: it expired, the scope
// changed under it, or the erasure budget it was bound to is spent. The
// forget routes answer all of them as 422 `operation_conflict`; the internal
// names are accepted too.
const PREPARE_AGAIN = new Set(['operation_conflict', 'intent_expired', 'reception_stale', 'budget_exceeded']);

const EXCLUSIONS = new Set(['other_subject', 'negated']);

/**
 * A forget's counts, summed over its rounds. `earlier` counts memories and
 * `earlierSentences` sentences that were gone before this forget. `lost`:
 * the memories outside the plan's targets that the forget left unreadable or
 * reworded, as [memory id, effect] (see addLost).
 */
function tally() {
  return { forgotten: 0, sentences: 0, earlier: 0, earlierSentences: 0, changed: 0, bundled: [], excluded: [], lost: [] };
}

// The effects of `affected` a forget counts, and the count each one gives;
// any other effect is not counted.
export const LOST_EFFECTS = new Map([['forgotten', 'dependents'], ['unreadable', 'unreadable'], ['reworded', 'reworded']]);

/**
 * Count the effects a forget had on memories outside its targets, each
 * given when not 0: `dependents` (forgotten with it), `unreadable` (stored,
 * but cannot be read) and `reworded` (stored, rewritten to leave out what was
 * forgotten). Any other effect is not counted.
 */
export function effectCounts(effects) {
  const out = {};
  for (const [effect, field] of LOST_EFFECTS) {
    const n = effects.filter((value) => value === effect).length;
    if (n > 0) out[field] = n;
  }
  return out;
}

/** A key of a memory id: it names a memory a forget affected, without the id. */
export function memoryKey(id) {
  return sha16(['memory', String(id)]);
}

// The service's `affected` list as [memory id, effect], without the words a
// prepare gives with it: `forgotten`, a memory that relied only on what the
// forget removes, so it goes too; `unreadable`, one that stays stored but
// cannot be read; `reworded`, one that stays stored, rewritten to leave out
// what is forgotten. Any other effect is left out.
function affectedOf(list) {
  return (Array.isArray(list) ? list : [])
    .filter((entry) => typeof entry?.memory_id === 'string' && LOST_EFFECTS.has(entry.effect))
    .map((entry) => [entry.memory_id, entry.effect]);
}

// Add memories a forget left unreadable or reworded, once each; a later
// report of the same memory replaces an earlier one.
function addLost(sum, entries) {
  for (const [id, effect] of entries) {
    const at = sum.lost.findIndex(([known]) => known === id);
    if (at >= 0) sum.lost[at] = [id, effect];
    else sum.lost.push([id, effect]);
  }
}

// The entries of a plan's `affected` that are candidates the plan kept: read
// by the pick and not among its targets.
function keptAffected(plan) {
  const ids = (list) => new Set((Array.isArray(list) ? list : []).map((entry) => entry?.memory_id).filter((id) => typeof id === 'string'));
  const candidates = ids(plan.confirmation?.candidates);
  const targets = ids(plan.confirmation?.targets);
  return (plan.affected ?? []).filter(([id]) => candidates.has(id) && !targets.has(id));
}

function failure(response, extra = {}) {
  const code = codeOf(response);
  if (retryable(response)) return { status: 'retry', code, delay: retryAfterMs(response), ...extra };
  if (response.status === 401 || response.status === 403) return { status: 'auth', code };
  return { status: 'failed', code: `${response.status} ${code}` };
}

// Read a prepare answer's candidates: those the service vetoed (about another
// person or animal, or stating the opposite) are kept and reported, and the
// targets it forgets whole because they also hold other facts are named.
function readCandidates(prepared, sum) {
  const bundled = [];
  for (const candidate of Array.isArray(prepared?.candidates) ? prepared.candidates : []) {
    const statement = typeof candidate?.statement === 'string' ? candidate.statement.trim() : '';
    if (!statement) continue;
    if (!candidate.target && EXCLUSIONS.has(candidate.excluded)) {
      if (!sum.excluded.some((item) => item.statement === statement)) sum.excluded.push({ statement, why: candidate.excluded });
    } else if (candidate.target && candidate.bundled === true && typeof candidate.memory_id === 'string') {
      bundled.push([candidate.memory_id, statement]);
    }
  }
  return bundled;
}

// Add one confirmation's outcomes. Only `verified` counts as forgotten now:
// a memory outcome forgets that memory, and the outcome whose memory_id is
// null (a fact only the user's sentences stated) forgets `withheld_spans`
// sentences. `forgotten_earlier` was gone before; `changed` was kept.
// `left_readable` (no memory) says the service's own check found part of
// what it forgot still readable: the forget is not complete (`left`).
// `resent`: this plan was confirmed once already and that answer was lost or
// was an error (the service may have forgotten some targets before it).
// Every target was current when the plan was prepared, so one gone now was
// forgotten for this same request: it counts as forgotten, and a bundled one
// is named.
function addOutcomes(sum, outcomes, plan, resent) {
  const named = new Map(plan.bundled ?? []);
  let memories = 0;
  let sentences = 0;
  for (const item of Array.isArray(outcomes) ? outcomes : []) {
    const now = item?.outcome === 'verified' || (resent && item?.outcome === 'forgotten_earlier');
    if (now) {
      if (item.memory_id !== null) {
        memories += 1;
        const statement = named.get(item.memory_id);
        if (statement && !sum.bundled.includes(statement)) sum.bundled.push(statement);
        // A bundled target whose words were not kept on disk (carryOnDisk): counted.
        else if (statement === '') sum.whole = (Number(sum.whole) || 0) + 1;
      } else {
        const n = Number(item.withheld_spans);
        const planned = Number(plan.spans);
        sentences += Number.isInteger(n) && n > 0 ? n : Number.isInteger(planned) && planned > 0 ? planned : 1;
      }
    } else if (item?.outcome === 'forgotten_earlier') {
      sum.earlier += 1;
    } else if (item?.outcome === 'changed') {
      sum.changed += 1;
    } else if (item?.outcome === 'left_readable') {
      sum.left = true;
    }
  }
  return { memories, sentences };
}

// Add what one confirmation forgot now. An agent-mode service also answers
// its own counts (`forgotten`: every memory it removed, the cascade's
// included; `withheld_spans`: the plan's sentences it withheld, with the first
// forgotten memory or alone, never the targets' own quotes, which each
// outcome's receipt counts instead), which are taken when this is the
// plan's first confirmation. Otherwise (a repeated confirmation, whose own
// counts say only what it did this time, or a service without them) the
// outcomes are counted, and a forgotten memory withheld the plan's
// sentences with it unless the sentences had an outcome of their own.
//
// The memories outside the targets that the confirmation left unreadable
// come from its `affected` (an agent-mode service's `forgotten` never counts
// them). A repeated confirmation finds them gone already and lists none, and
// a service without its own counts lists none either: the plan's prepare
// named them beforehand, so that list is taken then. A repeated confirmation
// takes only the candidates it kept (keptAffected): the prepare's list also
// names targets and memories its cascade removes, which the outcomes and the
// service's record count already.
function addConfirmed(sum, data, plan, resent) {
  const own = addOutcomes(sum, data?.outcomes, plan, resent);
  const count = (value) => (Number.isInteger(value) && value >= 0 ? value : null);
  const spans = Number.isInteger(plan.spans) && plan.spans > 0 ? plan.spans : 0;
  const memories = count(data?.forgotten);
  if (data?.photo_notice) sum.photo_notice = data.photo_notice;
  const photos = count(data?.photos_removed);
  if (photos) sum.photos = (sum.photos ?? 0) + photos;
  if (resent) addLost(sum, keptAffected(plan));
  else if (memories === null) addLost(sum, plan.affected ?? []);
  addLost(sum, affectedOf(data?.affected));
  const withheld = count(data?.withheld_spans);
  sum.forgotten += !resent && memories !== null ? Math.max(memories, own.memories) : own.memories;
  if (!resent && withheld !== null) sum.sentences += Math.max(withheld, own.sentences);
  else sum.sentences += own.memories > 0 && own.sentences === 0 ? spans : own.sentences;
}

// Whether a service's `earlier` record says something was forgotten for the request.
function recordDone(record) {
  return Boolean(record && typeof record === 'object' && (record.in_chat === 'forgotten' || record.statement === 'forgotten'));
}

// Note, at this forget's first prepare, whether either forget path had
// already forgotten something for the request (`prior`). Later records
// also count this forget's own confirmations, so only the first one tells.
function notePrior(sum, data) {
  if (sum.prior === undefined) sum.prior = recordDone(data?.earlier);
}

// What the service's `earlier` record (FORGET-ONE: an agent-mode service
// answers it on prepare and confirm) adds to a forget's counts. The record
// sums what both forget paths removed for this request, this forget's own
// confirmations included. What the record holds beyond this forget's own
// counts was gone before only when another path had done something: the
// in-chat forget of an Add holding the same request, or a forget by
// statement before this one (`prior`). Otherwise all of it is this forget's
// own (a confirmation whose answer was lost, or the memories its cascade
// removed), and it counts as forgotten now. Memories and sentences are kept
// apart. A service without the record adds nothing.
function addEarlier(sum, data) {
  const record = data?.earlier;
  if (!recordDone(record)) return;
  const n = (value) => (Number.isInteger(value) && value > 0 ? value : 0);
  const memories = Math.max(0, n(record.forgotten) - sum.forgotten);
  const sentences = Math.max(0, n(record.withheld) - sum.sentences);
  if (record.in_chat === 'forgotten' || sum.prior === true) {
    sum.earlier = Math.max(sum.earlier, memories);
    sum.earlierSentences = Math.max(sum.earlierSentences, sentences);
  } else {
    sum.forgotten += memories;
    sum.sentences += sentences;
  }
}

// The result of a finished forget from its counts and the service's last status.
/**
 * A retry's carry as it is written to the queue file: ids, counts and the
 * plan (the service's confirmation names memory ids and hashes, no words),
 * without the statements of bundled or kept memories, which only a note
 * given at once quotes. A forgotten-whole memory is then only counted
 * (`whole`). The stored statement a match is forgotten by (`matched`, its
 * request `body`) stays while the job waits: the retry prepares it again.
 */
export function carryOnDisk(carry) {
  if (!carry || typeof carry !== 'object') return carry ?? null;
  const out = { ...carry };
  if (carry.sum) out.sum = { ...carry.sum, whole: (Number(carry.sum.whole) || 0) + (carry.sum.bundled?.length ?? 0), bundled: [], excluded: [] };
  if (carry.plan) out.plan = { ...carry.plan, bundled: (carry.plan.bundled ?? []).map(([id]) => [id, '']) };
  return out;
}

// `dependents`, `unreadable` and `reworded` count `lost` by effect
// (effectCounts); `affectedKeys` lists them as [memoryKey, effect], so the
// service's in-chat outcome of the same request does not count them again
// (DiskQueue.takeChatForgets). A reworded memory is kept, but it no longer
// shows what was forgotten, so the forget did something.
// The kinds of what a forget answer says remains (`remains`: surface, row, kind
// and count, never text), sorted and unique; none for an answer without them.
function remainKinds(data) {
  const remains = Array.isArray(data?.remains) ? data.remains : [];
  return [...new Set(remains.map((row) => String(row?.kind ?? '')).filter(Boolean))].sort();
}

function finished(sum, status) {
  const { prior: _prior, lost = [], ...counts } = sum;
  const others = effectCounts(lost.map(([, effect]) => effect));
  Object.assign(counts, others);
  if (lost.length > 0) counts.affectedKeys = lost.map(([id, effect]) => [memoryKey(id), effect]);
  const done = counts.forgotten + counts.sentences + (others.dependents ?? 0) + (others.reworded ?? 0);
  // Part of it was left readable: never reported as forgotten, whatever came after.
  if (counts.left === true) return { status: 'incomplete', ...counts };
  if (status === 'incomplete' && counts.changed > 0) return { status: 'incomplete', ...counts };
  if (done > 0) return { status: 'forgotten', ...counts };
  if (counts.earlier + counts.earlierSentences > 0) return { status: 'already', ...counts };
  return { status: 'nothing', ...counts };
}

/**
 * One forget: prepare a plan, then confirm it exactly as prepared. The plan
 * is prepared once more when the service asks for that (it expired, or the
 * scope changed) or when a target changed meanwhile.
 * @param {{plan?: object, sum?: object}} carry - a plan whose confirmation
 *   failed retryably, with the counts so far: it is confirmed again first (a
 *   repeated confirmation resumes it).
 */
async function forgetOnce(settings, body, signal, carry = {}) {
  const sum = { ...tally(), ...(carry.sum ?? {}) };
  sum.bundled = [...(carry.sum?.bundled ?? [])];
  sum.excluded = [...(carry.sum?.excluded ?? [])];
  sum.lost = [...(carry.sum?.lost ?? [])];
  let plan = carry.plan && typeof carry.plan.confirmation === 'object' ? carry.plan : null;
  // A carried plan was sent before: its confirmation failed after it may
  // have reached the service.
  let resent = plan !== null;
  let again = false;
  for (;;) {
    if (!plan) {
      let prepared;
      try {
        prepared = await postJson(settings, '/memory/forget/prepare', body, signal);
      } catch (error) {
        return { status: 'retry', code: errKind(error), delay: null, transport: true, ...(error?.code === 'ELISTENER' ? { held: true } : {}), carry: { sum } };
      }
      if (prepared.status < 200 || prepared.status >= 300) {
        if (prepared.status === 422 && PREPARE_AGAIN.has(codeOf(prepared))) {
          if (!again) {
            again = true;
            continue;
          }
          // Still in conflict: tried again later, a bounded number of times.
          return { status: 'retry', code: codeOf(prepared), delay: null, conflict: true, carry: { sum } };
        }
        return failure(prepared, { carry: { sum } });
      }
      if (prepared.data?.status === 'completed') {
        const { receipt } = prepared.data;
        if (receipt?.status !== 'verified' && receipt?.status !== 'incomplete') {
          return { status: 'failed', code: 'unexpected_answer' };
        }
        maskForgotten(settings, receipt.forgotten_value_digests, receipt.forgotten_value_windows);
        // The receipt covers the entire request, including any outcomes already seen on retry.
        const replay = tally();
        addConfirmed(replay, receipt, {}, false);
        if (prepared.data.photo_notice) replay.photo_notice = prepared.data.photo_notice;
        addEarlier(replay, receipt);
        const result = finished(replay, receipt.status);
        if (receipt.status === 'incomplete') {
          return { ...result, status: 'incomplete', remains: remainKinds(receipt), completed: true };
        }
        return { ...result, completed: true };
      }
      if (prepared.data?.photo_notice) sum.photo_notice = prepared.data.photo_notice;
      const bundled = readCandidates(prepared.data, sum);
      notePrior(sum, prepared.data);
      if (prepared.data?.status === 'which_one') {
        return { status: 'which_one', completed: true };
      }
      if (prepared.data?.status === 'nothing_matched') {
        // Nothing left to forget: the in-chat forget of the request may have
        // carried it out first, and then it is already gone.
        addEarlier(sum, prepared.data);
        return finished(sum, 'verified');
      }
      const confirmation = prepared.data?.confirmation;
      if (prepared.data?.status !== 'confirmation_required' || !confirmation || typeof confirmation !== 'object') {
        return { status: 'failed', code: 'unexpected_answer' };
      }
      const spans = (Array.isArray(prepared.data?.spans) ? prepared.data.spans : []).filter((span) => span?.target === true).length;
      plan = { confirmation, bundled, spans, affected: affectedOf(prepared.data?.affected) };
      resent = false;
    }
    let confirmed;
    try {
      confirmed = await postJson(settings, '/memory/forget/confirm', plan.confirmation, signal);
    } catch (error) {
      // The confirmation may have reached the service: a retry resumes this
      // plan, and must not forget a neighbour when it finds it already gone.
      // One not sent (the listener failed its check) did not.
      if (error?.code === 'ELISTENER') return { status: 'retry', code: errKind(error), delay: null, transport: true, held: true, carry: { plan, sum } };
      return { status: 'retry', code: errKind(error), delay: null, transport: true, maybeDone: true, carry: { plan, sum } };
    }
    if (confirmed.status >= 200 && confirmed.status < 300) maskForgotten(settings, confirmed.data?.forgotten_value_digests, confirmed.data?.forgotten_value_windows);
    if (confirmed.status < 200 || confirmed.status >= 300) {
      if (confirmed.status === 422 && PREPARE_AGAIN.has(codeOf(confirmed))) {
        if (!again) {
          again = true;
          plan = null;
          continue;
        }
        return { status: 'retry', code: codeOf(confirmed), delay: null, conflict: true, maybeDone: true, carry: { sum } };
      }
      // A busy service (another forget, a rebuilt index) may have forgotten
      // some targets already; the same confirmation resumes the plan later.
      return failure(confirmed, { maybeDone: true, carry: { plan, sum } });
    }
    if (confirmed.data?.photos_pending) {
      return { status: 'retry', code: 'photos_settling', delay: null, maybeDone: true, carry: { plan, sum } };
    }
    const changedBefore = sum.changed;
    addConfirmed(sum, confirmed.data, plan, resent);
    addEarlier(sum, confirmed.data);
    const stopped = remainKinds(confirmed.data);
    if (confirmed.data?.status === 'incomplete' && stopped.length > 0) {
      // The service stopped the forget and said what remains (the user's own name kept, a
      // memory that would go whole): a final answer. Prepared again, it stops the same way.
      return { ...finished(sum, 'incomplete'), status: 'incomplete', remains: stopped };
    }
    if (confirmed.data?.status === 'incomplete' && sum.changed > changedBefore && !again) {
      // A target changed after the plan: prepare once more for its new head.
      again = true;
      sum.changed = changedBefore;
      plan = null;
      continue;
    }
    if (confirmed.data?.status === 'incomplete' && sum.left === true && !again) {
      // The service found part of what it forgot still readable: prepare once
      // more, which may take what is left. The forget stays incomplete
      // (`finished`): a later plan's check covers only what it takes.
      again = true;
      plan = null;
      continue;
    }
    return finished(sum, confirmed.data?.status === 'verified' ? 'verified' : 'incomplete');
  }
}

// As many as recall asks for: a short list is not the head of a longer one.
const FALLBACK_HITS = 10;
const CLOSEST = 3;
const ENTITIES = { '&lt;': '<', '&gt;': '>', '&amp;': '&' };
const STOP = new Set(('a an the and or but of to in on at for from with by as is am are was were be been being it its this that these those '
  + 'i me my mine myself we us our you your user user\'s users please forget remember about something thing things fact anything do does did '
  + 'not no never any all some just also really very').split(' '));
const CJK = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]+/gu;
const CJK_FILLER = /我们|你们|咱们|这件事|那件事|这个|那个|用户|我|你|的|了|吧|呢|啊|请|把|给/gu;

/**
 * The statements of /memory/search hits, in rank order: evidence hits are skipped.
 * Both hit renderings are read (hitMemory): the agent service's compact hit,
 * whose statement is followed by a `Status:` line, and the full one with a
 * `Statement:` line.
 */
export function statementsOf(hits) {
  const out = [];
  for (const hit of Array.isArray(hits) ? hits : []) {
    const statement = hitMemory(hit?.content)?.statement.replace(/&(lt|gt|amp);/g, (m) => ENTITIES[m]).trim();
    if (statement && !out.includes(statement)) out.push(statement);
  }
  return out;
}

// The content terms of a text: Latin words without function words (a plural
// or third-person "s" dropped), and the character pairs of CJK runs.
function terms(text) {
  const t = fold(String(text ?? '')).toLowerCase();
  const out = new Set();
  for (const word of t.replace(CJK, ' ').match(/[\p{L}\p{N}][\p{L}\p{N}'_-]*/gu) ?? []) {
    if (STOP.has(word) || word.length < 2) continue;
    out.add(word.length > 3 && word.endsWith('s') && !word.endsWith('ss') ? word.slice(0, -1) : word);
  }
  for (const run of t.match(CJK) ?? []) {
    const chars = [...run.replace(CJK_FILLER, '')];
    if (chars.length === 1) out.add(chars[0]);
    for (let i = 0; i + 1 < chars.length; i += 1) out.add(chars[i] + chars[i + 1]);
  }
  return out;
}

const NEGATION = /\b(?:not|no|never|none|nor|without|cannot)\b|n't\b|[不没别未无]/iu;
// People and animals: "my sister" and "the user's brother" are other facts,
// however many other words they share.
const ROLES_EN = new Set(('mother mom mum mommy father dad daddy parent wife husband spouse partner girlfriend boyfriend fiance fiancee '
  + 'son daughter child children kid baby sister brother sibling twin grandmother grandma grandfather grandpa grandparent grandson '
  + 'granddaughter aunt uncle cousin niece nephew friend roommate flatmate neighbor neighbour boss manager colleague coworker teacher '
  + 'doctor dentist landlord landlady dog cat puppy kitten pet bird fish hamster rabbit horse parrot').split(' '));
const ROLES_ZH = ['女朋友', '男朋友', '妈妈', '母亲', '爸爸', '父亲', '父母', '老婆', '妻子', '老公', '丈夫', '对象', '儿子', '女儿',
  '孩子', '姐姐', '妹妹', '哥哥', '弟弟', '爷爷', '奶奶', '外公', '外婆', '姥姥', '姥爷', '叔叔', '阿姨', '舅舅', '姑姑', '表哥',
  '表姐', '表弟', '表妹', '堂哥', '堂姐', '朋友', '室友', '邻居', '老板', '同事', '老师', '医生', '房东', '宠物', '狗', '猫'];

function rolesOf(text) {
  const out = new Set();
  for (const term of terms(text)) if (ROLES_EN.has(term)) out.add(term);
  let rest = String(text ?? '');
  for (const role of ROLES_ZH) {
    if (rest.includes(role)) {
      out.add(role);
      rest = rest.split(role).join(' ');
    }
  }
  return [...out].sort().join(' ');
}

function covered(part, whole) {
  let shared = 0;
  for (const term of part) if (whole.has(term)) shared += 1;
  return shared;
}

/**
 * Whether a stored statement says what the user's words name, and nothing
 * else. Both ways: at least 60% of the words' content terms (and at least
 * two, when there are two) appear in the statement, and at least 60% of the
 * statement's content terms appear in the words. Both name the same people
 * and animals, and both are negated or neither is. Deliberately strict: a
 * statement that only shares a topic, or says more, is left for the user to
 * choose.
 */
export function sameFact(words, statement) {
  const wanted = terms(words);
  const have = terms(statement);
  if (wanted.size === 0 || have.size === 0) return false;
  if (NEGATION.test(fold(String(words))) !== NEGATION.test(fold(String(statement)))) return false;
  if (rolesOf(words) !== rolesOf(statement)) return false;
  const shared = covered(wanted, have);
  return shared >= Math.min(2, wanted.size) && shared / wanted.size >= 0.6 && covered(have, wanted) / have.size >= 0.6;
}

// A result of the forget of a stored statement found by /memory/search: it says
// which statement was forgotten, and what a retry carries keeps that
// statement's own body, so a resumed or re-prepared plan is for the match,
// never for the user's original words.
function withMatched(result, matched, body) {
  if (['forgotten', 'incomplete', 'already'].includes(result.status)) return { ...result, matched };
  if (result.status === 'retry') return { ...result, carry: { ...(result.carry ?? {}), matched, body } };
  return result;
}

// The forget body of a stored statement found for the user's words.
function matchBodyOf(body, match) {
  return { ...body, request_id: `${body.request_id.slice(0, MAX_ID_CHARS - 3)}:m1`, statement: bounded(match) };
}

/**
 * Carry out one forget: prepare the plan, then confirm it exactly as
 * prepared. A plan that expired or changed before the confirmation is
 * prepared once more. The user's own request is the consent.
 *
 * When the service finds nothing for the user's words (they were cut), the
 * words are looked up with /memory/search. A stored statement that says the
 * same thing (sameFact) is then forgotten by its own text; otherwise the
 * closest statements come back in `closest`, so the note can show them and
 * claims nothing. A memory is never forgotten because only its quoted message
 * shares words with the request: the service's own search and judge read the
 * quotes already, and a memory a request found only so states more than it named. A statement the
 * service kept because it is about another person or animal, or states the
 * opposite (`excluded`), is never forgotten in its place nor offered.
 * @param {object} body - from forgetBody.
 * @param {{signal?: AbortSignal, substitute?: boolean, carry?: object}} options -
 *   `signal` aborts every call. `substitute: false` skips the lookup: an
 *   earlier attempt may have forgotten the statement already, so "nothing
 *   matched" then means done, and a neighbour must not be forgotten instead.
 *   `carry`: what a `retry` result carried, to resume its plan.
 * @returns {Promise<{status: 'forgotten'|'incomplete'|'already'|'nothing', forgotten: number,
 *     sentences: number, earlier: number, earlierSentences: number, changed: number, bundled: string[],
 *     left?: boolean, dependents?: number, unreadable?: number, reworded?: number,
 *     affectedKeys?: [string, string][],
 *     excluded: {statement: string, why: string}[], matched?: string, closest?: string[]}
 *   | {status: 'retry', code: string, delay: number|null, maybeDone?: boolean, held?: boolean, carry: object}
 *   | {status: 'auth'|'failed', code: string}>}
 *   `forgotten` counts the memories the service verified forgotten now,
 *   `sentences` the sentences of the saved conversation that stated it,
 *   `earlier` the memories and `earlierSentences` the sentences already gone
 *   (forgotten before, by this request's in-chat forget or an earlier forget
 *   of the same words), and `changed` those kept because they changed
 *   meanwhile. `left`: the service's own check found part of what it forgot
 *   still readable (status `incomplete`). `bundled`: forgotten memories that also held other
 *   facts, so they went whole. `dependents`: memories outside the targets
 *   that relied only on what was forgotten, so they were forgotten too;
 *   `unreadable`: memories outside the targets that stay stored but cannot be read;
 *   `reworded`: memories outside the targets that stay stored,
 *   rewritten to leave out what was forgotten (each only when not 0).
 *   `affectedKeys`: all of these memories, as [memoryKey, effect].
 *   `already`: everything it named was gone before. `retry`: the service was
 *   busy or unreachable; try again later with `carry`.
 */
export async function runForget(settings, body, { signal, substitute = true, carry = null } = {}) {
  if (carry?.matched) {
    // A forget of a stored statement found by /memory/search resumes as one: its
    // plan, or else a new plan, is for that statement, never for the user's
    // original words. (A carry written before the match's body was kept is
    // given that body from the matched statement.)
    const own = carry.body && typeof carry.body.statement === 'string' && typeof carry.body.request_id === 'string'
      ? carry.body
      : matchBodyOf(body, carry.matched);
    const { completed: _completed, ...resumed } = await forgetOnce(settings, own, signal, carry);
    return withMatched(resumed, carry.matched, own);
  }
  const { completed, ...first } = await forgetOnce(settings, body, signal, carry ?? {});
  if (completed || first.status !== 'nothing' || !substitute) return first;
  const kept = new Set(first.excluded.map((item) => item.statement));
  let closest = [];
  try {
    const found = await postJson(settings, '/memory/search', { user_id: body.user_id, query: body.statement, top_k: FALLBACK_HITS }, signal);
    if (found.status >= 200 && found.status < 300) {
      const hits = Array.isArray(found.data?.data) ? found.data.data : [];
      closest = statementsOf(hits).filter((statement) => !kept.has(statement));
    }
  } catch {
    // the lookup is a best effort: the answer stays "nothing matched"
  }
  const match = closest.find((statement) => sameFact(body.statement, statement)) ?? null;
  if (!match) return { ...first, closest: closest.slice(0, CLOSEST) };
  const matchBody = matchBodyOf(body, match);
  // The look-alikes the first prepare kept are carried into the match's
  // counts, so they are still reported after a retry.
  const { completed: matchCompleted, ...again } = await forgetOnce(settings, matchBody, signal, { sum: { excluded: first.excluded } });
  if (!matchCompleted && again.status === 'nothing') return { ...first, closest: closest.slice(0, CLOSEST) };
  return withMatched(again, match, matchBody);
}
