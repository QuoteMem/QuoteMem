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
import { createCipheriv, createDecipheriv, createHmac, randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { readOwn, removeFile } from './files.mjs';
import { MAX_ID_CHARS } from './config.mjs';
import { SESSION_KEEP_MS, ownerKey, sha16 } from './capture.mjs';
import { NOTHING_WHY, hitMemory } from './format.mjs';
import { isCommand } from './gate.mjs';
import { codeOf, errKind, postJson, retryAfterMs, retryable } from './http.mjs';
import { namesIn } from './folders.mjs';
import { onThisComputer } from './listener.mjs';
import { readJson, releaseLock, stateKey, tryLock, writeFileAtomic } from './lock.mjs';
import { homeDir } from './proc.mjs';
import { headOf, saysMore } from './redact.mjs';
import { maskForgotten, redactFor, redactHead } from './secrets.mjs';

export const MAX_FORGET_STATEMENT_CHARS = 1000;

const fold = (text) => text.replace(/[’ʼ]/g, "'");

// A statement as sent: white space folded, at most MAX_FORGET_STATEMENT_CHARS
// (cut at a space when there is one, and never inside a value: headOf).
function wordsOf(text) {
  return String(text).split(/\s+/).filter(Boolean);
}

function bounded(text) {
  const t = wordsOf(text).join(' ');
  if (t.length <= MAX_FORGET_STATEMENT_CHARS) return t;
  const space = t.slice(0, MAX_FORGET_STATEMENT_CHARS).lastIndexOf(' ');
  return headOf(t, space < 0 ? MAX_FORGET_STATEMENT_CHARS : space).trimEnd();
}

// --------------------------------------------------------------- the flow

// Only the time is retained for recent-message recall.
export const FORGOTTEN_KEEP_MS = SESSION_KEEP_MS;

function homeOf(env) {
  return homeDir(env ?? {});
}

export function forgottenFiles(env, { url, userId, store }) {
  const name = `${ownerKey(url, userId, store)}.json`;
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

function localKey(dir, purpose) {
  return createHmac('sha256', stateKey(dir)).update('quotemem:' + purpose).digest();
}

// The metadata is bound to the owner and operation. A copy of ciphertext
// alone cannot be opened. The local profile still holds the key.
export function sealContext(dir, purpose, text) {
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', localKey(dir, purpose), iv);
  return Buffer.concat([iv, cipher.update(text, 'utf8'), cipher.final(), cipher.getAuthTag()]).toString('base64');
}

export function openContext(dir, purpose, sealed) {
  if (!sealed) return '';
  try {
    const data = Buffer.from(sealed, 'base64');
    const cipher = createDecipheriv('aes-256-gcm', localKey(dir, purpose), data.subarray(0, 12));
    cipher.setAuthTag(data.subarray(-16));
    return Buffer.concat([cipher.update(data.subarray(12, -16)), cipher.final()]).toString('utf8');
  } catch {
    return '';
  }
}

function keptIn(file, now = Date.now()) {
  const items = readJson(file)?.items;
  return (Array.isArray(items) ? items : []).filter((item) =>
    Number.isFinite(item?.at) && item.at > now - FORGOTTEN_KEEP_MS);
}

// Use the matching words from the late message itself. Never substitute a
// Drop any legacy replay material. Keep only the time for recent-message recall.
export function pruneForgotten(env, owner, now = Date.now()) {
  const current = new Set(forgottenFiles(env, owner));
  const files = new Set(current);
  // A switch of user or port must not leave a past owner's replay forever.
  for (const dir of [...current].map((file) => path.dirname(file))) {
    for (const name of namesIn(dir)) {
      if (name.length === 21 && name.endsWith('.json')
          && [...name.slice(0, 16)].every((c) => '0123456789abcdef'.includes(c))) files.add(path.join(dir, name));
    }
  }
  for (const file of files) {
    if (!fs.existsSync(file)) continue;
    let lock;
    try {
      lock = tryLock(file + '.lock', { staleMs: 15_000 });
      if (!lock) continue;
      const items = keptIn(file, now);
      if (!items.length) {
        removeFile(file);
        continue;
      }
      const text = JSON.stringify({ version: 1, items: items.map(({ at }) => ({ at })) });
      if (readOwn(file, 'utf8') !== text) writeFileAtomic(file, text);
    } catch {
      // A busy or read-only folder is retried by the next hook.
    } finally {
      releaseLock(lock);
    }
  }
}

function trimEdges(text) {
  return text.replace(/^[\s\p{P}]+|(?:\s|(?![#%])\p{P}|(?<![\p{L}\p{N}_#%])[#%])+$/gu, '');
}

// A request's words as requestKey compares them.
function requestWords(words) {
  return trimEdges(fold(String(words ?? '')).normalize('NFKC').toLowerCase().replace(/\s+/g, ' '));
}

/**
 * Whether `sentence` is the request `words`, or holds them whole: an Add can report a
 * sentence it could not read beside the outcome of the request in it.
 */
export function holdsRequest(sentence, words) {
  const [whole, part] = [requestWords(sentence), requestWords(words)];
  if (!part) return false;
  // Words of a script without spaces stand anywhere; others between spaces.
  return ` ${whole} `.includes(` ${part} `) || (part >= '\u3400' && whole.includes(part));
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
  const text = requestWords(words);
  return text ? sha16(['forget-request', text]) : null;
}

export function forgetRequestId(sessionId, turnKey, statement) {
  const suffix = `:forget:${sha16([String(turnKey ?? ''), statement])}`;
  return `${String(sessionId).slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
}

/**
 * The prepare body of one forget, with the statement redacted (as written
 * when the service keeps privacy data, so it can match a value). One of which little stands
 * beside a secret ("forget password: ...") goes too: what it asks is answered.
 * @returns {object|null} null for a statement without words.
 */
export function forgetBody(settings, sessionId, turnKey, statement, { requestKey: key = null, choiceRef = null } = {}) {
  const text = bounded(redactFor(settings, statement).text);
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
    ...(typeof key === 'string' && key ? { request_key: key, ...(choiceRef ? { choose_ref: choiceRef } : {}) } : {}),
  };
}

// ------------------------------------------- the service reads the request
// Whether a user message asks to forget, and what, is the service's to say:
// POST /memory/forget/read sends the message (and the previous one, for "forget what I just
// said") and the service's parse answers `yes` with its requests (each with the statement to
// forget, the service's key of the request, whether it refers back and whether its sentence
// also tells a new fact that is stored: keeps_rest), `no` (no request) or `unsure` (the parse
// could not settle a sentence that may be one: nothing is forgotten or hidden on it). An
// `unsure` that lists no sentence is of a message the model refuses to read.
// readForgetRequests names them `requests`, `none`, `unsure` and `refused`. `unsettled`:
// whether a sentence stayed unsettled, also beside the requests that were settled.

/** The route of the service's reading of a message's forget requests. */
export const FORGET_READ_ROUTE = '/memory/forget/read';
/** The most characters of a message sent to be read. */
const MAX_FORGET_READ_CHARS = 4000;
// The statuses a read answers, as readForgetRequests names them, and the most requests taken
// from one answer.
const READ_STATUSES = new Map([['yes', 'requests'], ['no', 'none'], ['unsure', 'unsure']]);
const MAX_READ_REQUESTS = 8;
// How a shown list ended without a pick, by the read's `pick`, in the account's words.
const PICKS = new Map([['none', 'declined'], ['other', 'declined'], ['expired', 'expired']]);
const MAX_FORGET_CHOICES = 5;
// What choosing a row does, when the service says it (`takes`): `part` removes only the
// asked detail and its statement is the text that stays, `whole` forgets a memory that
// says more than was asked, `nothing` changes nothing. An ordinary list carries none.
const CHOICE_TAKES = new Set(['part', 'whole', 'nothing']);
// A `whole` row of no memory takes only words of a message, and is passed on as `words`.
const choiceTakes = (row) => (row.takes === 'whole' && row.memory_id === null ? 'words' : row.takes);
export const CHOICE_TTL_MS = 10 * 60_000;

/** The service's opaque choice handle. Deliver it only in the same session. */
export function choiceReference(data) {
  const ref = data?.choose_ref;
  return data?.status === 'choose' && typeof ref === 'string' && ref.length > 0 && ref.length <= 256 ? ref : null;
}

/** Keep counts next to the question, never the request, its message or a memory id. */
export function receiptCounts(row) {
  const count = (value) => Number.isSafeInteger(value) && value > 0 ? value : 0;
  const memories = count(row?.forgotten);
  const sentences = count(row?.withheld_spans);
  return memories || sentences ? { memories_forgotten: memories, sentences_forgotten: sentences } : undefined;
}

/**
 * Only the approved ordinals, projected statements and known effects are offered to the assistant,
 * and beside them what the service says of the memories no line takes.
 */
export function forgetChoiceOf(data) {
  const reference = choiceReference(data);
  if (!reference || !Array.isArray(data.choices) || data.choices.length === 0 || data.choices.length > MAX_FORGET_CHOICES) return null;
  if (!data.choices.every((row, index) => row?.n === index + 1 && typeof row.statement === 'string' && row.statement.trim()
    && (row.takes == null || CHOICE_TAKES.has(row.takes)))) return null;
  const choices = data.choices.map((row) => ({
    n: row.n, statement: row.statement, ...(row.takes == null ? {} : { takes: choiceTakes(row) }),
  }));
  const receipt = receiptCounts(data);
  return { status: 'choose', reference, choices, ...(receipt ? { receipt } : {}), ...saidOf(data) };
}

// A message as the read is sent it: redacted (unless the service keeps privacy data), cut to
// MAX_FORGET_READ_CHARS. One that is not stored, as little stands beside its secret, is read
// all the same: it may ask to forget that secret.
const readText = (settings, text) => redactHead(settings, text, MAX_FORGET_READ_CHARS, MAX_FORGET_READ_CHARS).text;

/** The deterministic id of one read of a message: by its session, its turn and its words. */
export function readRequestId(sessionId, turnKey, text) {
  const suffix = `:read:${sha16([String(turnKey ?? ''), String(text ?? '')])}`;
  return `${String(sessionId).slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
}

/**
 * The body of a read of one user message, or null when it holds nothing to read: a message
 * of nothing but values left out asks nothing.
 * @param {string} previous - the user's previous message ('' for none).
 * @param {string|null} choiceRef - the shown list the message came after: the service says
 *   whether it is a reply to it.
 */
export function forgetReadBody(settings, sessionId, turnKey, text, previous = '', choiceRef = null) {
  const projected = readText(settings, text);
  const said = projected.trim();
  if (!said || (!choiceRef && (isCommand(said) || !saysMore(said)))) return null;
  const before = readText(settings, previous).trim();
  const session = String(sessionId).slice(0, MAX_ID_CHARS);
  return {
    schema_version: 1,
    user_id: settings.userId,
    client_session_id: session,
    turn_key: String(turnKey ?? '').slice(0, 256) || 'turn',
    text: choiceRef ? projected : said,
    ...(choiceRef ? { choose_ref: choiceRef } : {}),
    ...(before ? { previous: before } : {}),
  };
}

/**
 * A read's message as the person typed it, for a service on this computer, which finds by it
 * what it stored; null when the body already says it. The body, which the plugin keeps, has a
 * mark for each value (`readText`). A message cut for its length is sent as the body has it.
 * One that comes after a question may be a request of its own, so it is sent as typed too.
 */
export function typedRead(settings, body, text) {
  const said = String(text ?? '');
  const typed = body.choose_ref ? said : said.trim();
  return onThisComputer(settings.url) && typed.length <= MAX_FORGET_READ_CHARS
    && typed !== body.text ? typed : null;
}

const typedPurpose = (id) => `read:${id}`;
/** What a queued read keeps of `typedRead`: sealed, so no file of the plugin shows a value. */
export const sealTyped = (settings, id, typed) => (
  typed ? { typed: sealContext(settings.stateDir, typedPurpose(id), typed) } : {});
/** The body a queued read sends. */
export function queuedRead(settings, job) {
  const typed = openContext(settings.stateDir, typedPurpose(job.request_id), job.typed);
  return typed && onThisComputer(settings.url) ? { ...job.body, text: typed } : job.body;
}

// One request of a read's answer, or null when it is not one.
function readRequest(entry) {
  const statement = typeof entry?.statement === 'string' ? bounded(entry.statement) : '';
  const key = typeof entry?.request_key === 'string' ? entry.request_key : '';
  if (!statement || !key) return null;
  const choiceRef = typeof entry.choose_ref === 'string' && entry.choose_ref.length <= 256 ? entry.choose_ref : null;
  return { statement, requestKey: key, refersBack: entry.refers_back === true, keepsRest: entry.keeps_rest === true,
    ...(choiceRef ? { choiceRef } : {}) };
}

/**
 * Ask the service whether a message asks to forget, and what.
 * @returns {Promise<{status: 'requests'|'none'|'unsure'|'refused', requests: {statement: string,
 *     requestKey: string, refersBack: boolean, keepsRest: boolean, choiceRef?: string}[], unsettled: boolean, ended?: 'declined'|'expired', other?: true}
 *   | {status: 'choose', reference: string, choices: {n: number, statement: string, takes?: 'part'|'whole'|'words'|'nothing'}[], ended?: 'declined'|'expired', other?: true}
 *   | {status: 'absent'} | {status: 'retry', code: string, delay: number|null, transport?: boolean, held?: boolean, timeout?: boolean, sent?: boolean, over?: true}
 *   | {status: 'auth'|'failed', code: string}>}
 *   `absent`: the service has no such route. `requests` lists only the requests to carry out;
 *   `unsure` lists none (the plugin forgets nothing on a sentence the parse did not settle).
 *   `refused`: no model reads the message, now or later. `ended`: how the shown list ended that
 *   the message took nothing of. `other`: the message is about something else, and the answer
 *   says what it asks itself; without it the message is only a pick. `over`: the shown list is
 *   over, though nobody reads now what the message itself asks.
 */
export async function readForgetRequests(settings, body, { signal } = {}) {
  let answer;
  try {
    answer = await postJson(settings, FORGET_READ_ROUTE, body, signal);
  } catch (error) {
    return { status: 'retry', code: errKind(error), delay: null, transport: true, ...(error?.code === 'ELISTENER' ? { held: true } : {}), ...(signal?.aborted ? { timeout: true } : {}), ...(error?.sent ? { sent: true } : {}) };
  }
  if (answer.status === 404 || answer.status === 405) return { status: 'absent' };
  if (answer.status < 200 || answer.status >= 300) {
    const failed = failure(answer);
    return failed.status === 'retry' ? failed : { status: failed.status, code: failed.code };
  }
  const data = answer.data;
  const ended = PICKS.has(data?.pick) ? { ended: PICKS.get(data.pick), ...(data.pick === 'other' ? { other: true } : {}) } : {};
  if (data?.status === 'choose') {
    const choice = forgetChoiceOf(data);
    return choice ? { ...choice, ...ended } : { status: 'failed', code: 'unexpected_answer' };
  }
  // The shown list is over, and what the message itself asks can be read later.
  if (data?.status === 'unread') return { status: 'retry', code: 'provider_unavailable', delay: null, over: true, ...ended };
  const status = READ_STATUSES.get(data?.status);
  if (!status) return { status: 'failed', code: 'unexpected_answer' };
  const unsettled = data.unsettled === true;
  const named = Array.isArray(data.requests) && data.requests.length > 0;
  if (status !== 'requests') return { status: status === 'unsure' && !named ? 'refused' : status, requests: [], unsettled, ...ended };
  const requests = [];
  for (const entry of Array.isArray(data.requests) ? data.requests : []) {
    const request = readRequest(entry);
    if (request?.choiceRef && request.choiceRef !== body.choose_ref) continue;
    if (request && !requests.some((known) => known.statement === request.statement)) requests.push(request);
    if (requests.length >= MAX_READ_REQUESTS) break;
  }
  if (requests.length === 0) return { status: 'failed', code: 'unexpected_answer' };
  return { status: 'requests', requests, unsettled, ...ended };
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

const MAX_STILL = 5;

/**
 * The memories a finished forget kept although they mention the forgotten value
 * (`still_mentions`, at most five readable ones, and `still_mentions_more`, how many others):
 * the user did not ask to forget them. A malformed row is dropped; nothing is added without one.
 * @returns {{still?: {key: string, statement: string}[], stillMore?: number}}
 */
export function stillOf(data) {
  const rows = new Map();
  for (const row of Array.isArray(data?.still_mentions) ? data.still_mentions : []) {
    if (typeof row?.memory_id !== 'string' || !row.memory_id || typeof row.statement !== 'string' || !row.statement.trim()) continue;
    const key = memoryKey(row.memory_id);
    if (!rows.has(key)) rows.set(key, { key, statement: row.statement });
  }
  if (rows.size === 0) return {};
  const named = Number.isSafeInteger(data.still_mentions_more) && data.still_mentions_more > 0 ? data.still_mentions_more : 0;
  const more = named + Math.max(0, rows.size - MAX_STILL);
  return { still: [...rows.values()].slice(0, MAX_STILL), ...(more > 0 ? { stillMore: more } : {}) };
}

/**
 * What the service itself says a request did and what can still be read
 * (`account.message`), or nothing. It may quote current memories, so like the
 * other statements it is kept only until the note that shows it.
 * `short`: its search did not reach every memory, which no count shows.
 */
export function saidOf(data) {
  const said = data?.account?.message;
  return typeof said === 'string' && said.trim() ? { said: said.trim(), ...(data.account.search ? { short: true } : {}) } : {};
}

/** Whether the search for a topic left memories that the same request goes on with. */
export const goesOn = (data) => data?.account?.search?.near === true;

/** Why a request forgot nothing: the closed `account.reason`, a word and no text of a memory. */
function reasonOf(data) {
  const reason = goesOn(data) ? 'unfinished' : data?.account?.reason;
  return NOTHING_WHY.has(reason) ? { reason } : {};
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

// Both `verified` and `taken_whole` count as forgotten now.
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
    const now = item?.outcome === 'verified' || item?.outcome === 'taken_whole'
      || (resent && item?.outcome === 'forgotten_earlier');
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

// On first confirmation, take the larger of the service and outcome counts.
// In agent mode, forgotten includes the cascade. withheld_spans counts each
// newly withheld sentence once, including the targets' own quotes and sentences
// saved after prepare. Two targets can quote the same sentence.
// On a retry or without service counts, use the outcomes and, if a memory
// went and no sentence was counted separately, the plan's span count.
//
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
  // Only the latest answer says what still mentions it now.
  delete sum.still;
  delete sum.stillMore;
  delete sum.said;
  delete sum.short;
  Object.assign(sum, saidOf(data));
  Object.assign(sum, stillOf(data));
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
 * without the statements of bundled, kept or still mentioning memories, which only a note
 * given at once quotes. A forgotten-whole memory is then only counted
 * (`whole`).
 */
export function carryOnDisk(carry) {
  if (!carry || typeof carry !== 'object') return carry ?? null;
  const out = { ...carry };
  if (carry.sum) out.sum = { ...carry.sum, still: undefined, stillMore: undefined, said: undefined, short: undefined, whole: (Number(carry.sum.whole) || 0) + (carry.sum.bundled?.length ?? 0), bundled: [], excluded: [] };
  if (carry.plan) out.plan = { ...carry.plan, bundled: (carry.plan.bundled ?? []).map(([id]) => [id, '']) };
  return out;
}

/**
 * The mark of a question about a part of a memory, copied from a service answer or a
 * kept outcome. Only the closed value passes; an answer without it carries nothing.
 */
export function partOnly(row) {
  return row?.status === 'which_one' && row.part_only === true ? { part_only: true } : {};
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
  if (carry.progress) {
    const retry = { status: 'retry', code: 'delivery_busy', maybeDone: true, delay: 5000,
      carry: { progress: carry.progress } };
    let read;
    try {
      read = await postJson(settings, FORGET_READ_ROUTE, {
        schema_version: 1, user_id: body.user_id, client_session_id: body.client_session_id,
        turn_key: body.request_id, text: '', progress: carry.progress,
      }, signal);
    } catch { return retry; }
    const state = read.data?.progress;
    if (read.status !== 200 || state?.plan_binding !== carry.progress || state.status === 'pending') {
      return { ...retry, progress: state };
    }
    sum.forgotten = state.forgotten;
    if (state.status === 'verified' && state.total === state.forgotten) {
      return { ...finished(sum, state.status), progress: state };
    }
    return { ...finished(sum, 'incomplete'), status: 'incomplete', progress: state };
  }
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
        return {
          status: 'retry', code: errKind(error), delay: null, transport: true, carry: { sum },
          ...(error?.code === 'ELISTENER' ? { held: true } : {}),
          ...(error?.sent ? { maybeDone: true } : {}),
        };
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
      const choice = choiceReference(prepared.data);
      if (choice) return { status: 'choose', reference: choice };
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
        return { status: 'which_one', ...partOnly(prepared.data), completed: true };
      }
      if (prepared.data?.status === 'nothing_matched') {
        // A terminal service explanation says this request authorized no forget.
        if (prepared.data.message) return { ...finished(sum, 'verified'), status: 'none', completed: true };
        // Nothing left to forget: the in-chat forget of the request may have
        // carried it out first, and then it is already gone.
        addEarlier(sum, prepared.data);
        Object.assign(sum, saidOf(prepared.data), reasonOf(prepared.data));
        return finished(sum, 'verified');
      }
      const confirmation = prepared.data?.confirmation;
      if (prepared.data?.status !== 'confirmation_required' || !confirmation || typeof confirmation !== 'object') {
        return { status: 'failed', code: 'unexpected_answer' };
      }
      const spans = (Array.isArray(prepared.data?.spans) ? prepared.data.spans : []).filter((span) => span?.target === true).length;
      plan = { confirmation, bundled, spans: Array.isArray(prepared.data.selected) ? prepared.data.spans?.length ?? 0 : spans,
        affected: affectedOf(prepared.data?.affected) };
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
    const progress = confirmed.data?.progress;
    if (progress?.status === 'pending') {
      return { status: 'retry', code: 'delivery_busy', delay: 5000, maybeDone: true,
        progress, carry: { progress: progress.plan_binding } };
    }
    if (progress) {
      sum.forgotten = progress.forgotten;
      if (progress.status === 'verified' && progress.total === progress.forgotten) {
        return { ...finished(sum, progress.status), progress };
      }
      return { ...finished(sum, 'incomplete'), status: 'incomplete', progress };
    }
    const changedBefore = sum.changed;
    if (Array.isArray(plan.confirmation.memory_ids)) {
      const outcomes = (confirmed.data?.outcomes ?? []).map(({ memory_id, status }) => ({ memory_id, outcome: status }));
      addConfirmed(sum, { ...confirmed.data, outcomes }, plan, resent);
      return confirmed.data?.status === 'verified'
        ? finished(sum, 'verified')
        : { ...finished(sum, 'incomplete'), status: 'incomplete' };
    }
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

const ENTITIES = { '&lt;': '<', '&gt;': '>', '&amp;': '&' };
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

/**
 * Carry out only the request the service prepared. A lost reply can
 * resume its own confirmation. A no-match never starts another request.
 * @param {object} settings
 * @param {object} body - from forgetBody.
 * @param {{signal?: AbortSignal, carry?: object}} options
 * @returns {Promise<{status: 'forgotten'|'incomplete'|'already'|'nothing', forgotten: number,
 *     sentences: number, earlier: number, earlierSentences: number, changed: number, bundled: string[],
 *     left?: boolean, dependents?: number, unreadable?: number, reworded?: number,
 *     affectedKeys?: [string, string][],
 *     excluded: {statement: string, why: string}[]}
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
export async function runForget(settings, body, { signal, carry = null } = {}) {
  // A queued substitute from an older plugin has no authority to run.
  const { completed: _completed, ...result } = await forgetOnce(settings, body, signal, carry?.matched ? {} : carry ?? {});
  return result;
}
