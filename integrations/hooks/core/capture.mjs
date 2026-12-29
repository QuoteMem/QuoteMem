// Turning finished turns into /memory/add batches.
//
// A capture state is a plain JSON-safe object, so a long-lived host keeps it
// in memory and a short-lived hook process keeps it in a session file. One
// finished user turn is recorded with `recordTurn`; `cutBatch` turns what is
// pending into /memory/add jobs with deterministic request ids.
import { createHash, createHmac } from 'node:crypto';

import { DEFAULT_PORT, EARLIER_DEFAULT_PORT } from './autostart.mjs';
import { MAX_ID_CHARS } from './config.mjs';
import { endsWithQuestion, isCommand, isTrivial } from './gate.mjs';
import { stateKey } from './lock.mjs';
import { redactText } from './redact.mjs';
import { keepsSecrets, redactHead } from './secrets.mjs';

const MAX_MESSAGES = 256;
// How long a session file is kept (hooks.mjs): its pending turns are queued
// at the latest when it is closed, a week after it was last touched.
export const SESSION_KEEP_MS = 7 * 86_400_000;
const MAX_CONTENT_BYTES = 1_048_576;
// A user message this short after an assistant question is saved with it.
const SHORT_ANSWER_CHARS = 24;

/** The text of a message content: a string, or the `text` blocks of a block list. */
export function textOf(content) {
  if (typeof content === 'string') return content.trim();
  if (!Array.isArray(content)) return '';
  return content
    .filter((block) => block && block.type === 'text' && typeof block.text === 'string')
    .map((block) => block.text)
    .join('\n')
    .trim();
}

/** The first 16 hex digits of the SHA-256 of a value's JSON. */
export function sha16(value) {
  return createHash('sha256').update(JSON.stringify(value)).digest('hex').slice(0, 16);
}

/** Such a hash under this state folder's own key, so no guess can be tested against it. */
export function keyedHash(settings, value) {
  return createHmac('sha256', stateKey(settings.stateDir))
    .update('quotemem-message\0').update(JSON.stringify(value)).digest('hex').slice(0, 16);
}

// Whether no string in a value holds privacy data.
function plain(value) {
  if (typeof value === 'string') return redactText(value).text === value;
  return !value || typeof value !== 'object' || Object.values(value).every(plain);
}

/**
 * What tells a message again, at every retry and every reading of its chat, so
 * that it keeps its request id: `sha16`, the same in every state folder. Only
 * one that holds privacy data gets a hash under this folder's key.
 * @param {any} [words] - what `value` says, where that is not `value` itself.
 */
export function messageHash(settings, value, words = value) {
  return plain(words) ? sha16(value) : keyedHash(settings, value);
}

// The service on this computer at the default port and at the earlier
// default port is one owner, kept under the earlier default's address: what
// was queued or recorded for that address stays this service's.
const LOCAL_DEFAULT = new RegExp(`^(http://(?:127\\.0\\.0\\.1|localhost|\\[::1\\]|0\\.0\\.0\\.0|\\[::\\])):${DEFAULT_PORT}$`, 'i');

/** The owner of a user's memory at one service: what keeps users and services apart in one state folder. */
export function ownerKey(url, userId, store) {
  const text = store ?? String(url ?? '').replace(LOCAL_DEFAULT, `$1:${EARLIER_DEFAULT_PORT}`);
  return sha16(['owner', text, String(userId ?? '')]);
}

/** A millisecond timestamp from a number or a date string; now when invalid. */
export function timeOf(value) {
  const t = typeof value === 'number' ? value : Date.parse(value);
  return Number.isFinite(t) && t >= 0 ? Math.trunc(t) : Date.now();
}

/**
 * This machine's UTC offset in minutes at a millisecond time: 480 in UTC+8, -300
 * in UTC-5. 0 when it is UTC or not a whole number of minutes within 18 hours.
 */
export function localOffset(ms) {
  const offset = -new Date(ms).getTimezoneOffset();
  return Number.isInteger(offset) && Math.abs(offset) <= 1080 ? offset + 0 : 0;
}

/** What ends a message cut to `maxMessageChars`; `label` names the plugin, e.g. "DSH plugin". */
export const cutMark = (label) => `\n[truncated by the QuoteMem ${label}]`;

/**
 * One /memory/add message: redacted, cut to `maxMessageChars`. Null for a slash
 * command, an empty text or a text that is mostly a secret.
 * @param {any} time - when it was said; `null`: unknown, and the message
 *   carries no time (the service takes the time it receives it), so the
 *   same words give the same message every time. A timed message also
 *   carries this machine's UTC offset at that time (`utc_offset_minutes`,
 *   left out in UTC), so the service reads "tomorrow" on the user's calendar.
 * @param {string} label - names the plugin in the truncation marker (cutMark).
 */
export function wireMessage(settings, role, text, time, label = 'plugin') {
  if (!text || isCommand(text)) return null;
  // A text the hook already cut (hooks.mjs stored) ends with the mark.
  const mark = cutMark(label);
  const before = text.endsWith(mark);
  const said = redactHead(settings, (before ? text.slice(0, -mark.length) : text).trim(), settings.maxMessageChars);
  if (said.secretOnly) return null;
  let content = said.text.trim();
  if (!content) return null;
  if (said.cut || before) content = `${content}${mark}`;
  // Kept as written for a service that keeps privacy data: the message remembers
  // it (`kept`, never sent), so its batch says so even if the service's answer
  // changes before the batch is cut (buildJobs).
  const kept = said.kept ? { kept: true } : {};
  if (time === null) return { role, content, ...kept };
  const timestamp = timeOf(time);
  const offset = localOffset(timestamp);
  return offset === 0 ? { role, content, timestamp, ...kept } : { role, content, timestamp, utc_offset_minutes: offset, ...kept };
}

/** An empty capture state. */
export function newCaptureState() {
  return { pending: [], turns: 0, firstTurn: null, lastTurn: null, question: null, questionSent: false };
}

/**
 * Record one finished user turn.
 * @param {object} state - a capture state (changed in place).
 * @param {{users: {text: string, time?: any, forgetTurnKey?: string}[], assistant?: {text: string, time?: any}|null,
 *   turn?: number|null, completed?: boolean}} input - what the user said in the
 *   turn and the final assistant reply. The reply is kept only for a
 *   completed turn; an interrupted or failed turn keeps the user's words.
 * @param {{label?: string}} options - see wireMessage.
 * @returns {boolean} true when a batch is due (`captureEvery` user turns pending).
 */
export function recordTurn(settings, state, { users = [], assistant = null, turn = null, completed = true }, { label } = {}) {
  const reply = completed && settings.captureAssistant === 'final' && assistant
    ? wireMessage(settings, 'assistant', assistant.text, assistant.time, label)
    : null;
  const question = state.question;
  const questionSent = Boolean(state.questionSent);
  state.question = reply && endsWithQuestion(assistant.text) ? reply : null;
  state.questionSent = false;
  // A short answer ("no", "对") to the assistant's question is kept, with the
  // question when it was not stored yet: neither in the pending batch nor in
  // a batch already sent (the service reads that one as context).
  const answered = question !== null && question !== undefined;
  const said = users.filter((u) => (answered ? String(u.text ?? '').trim().length > 0 : !isTrivial(u.text)))
    .map((u) => {
      const message = wireMessage(settings, 'user', u.text, u.time, label);
      if (message && u.afterWrite) message.afterWrite = u.afterWrite;
      return message && u.forgetTurnKey && message.content === u.text
        ? { ...message, forget_turn_key: u.forgetTurnKey } : message;
    }).filter(Boolean);
  if (said.length === 0) return false; // nothing the user said is worth storing
  const messages = [];
  if (answered && !questionSent && said.every((m) => [...m.content].length <= SHORT_ANSWER_CHARS) && state.pending.at(-1)?.content !== question.content) {
    messages.push(question);
  }
  messages.push(...said);
  if (reply) messages.push(reply);
  state.pending.push(...messages);
  state.turns += 1;
  if (state.firstTurn === null) state.firstTurn = turn ?? state.turns;
  state.lastTurn = turn ?? state.firstTurn + state.turns - 1;
  return state.turns >= settings.captureEvery;
}

/**
 * Split collected messages into /memory/add bodies within the service limits. The
 * request_id is derived from the session, the turn range and the content, so
 * a resend or a replay after restart carries the same id.
 * @param {string} sessionId - the full session id sent to the service, e.g. `dsh:<id>`.
 * @param {{untimed?: boolean}} [options] - `untimed`: the id is derived from
 *   the words only, not the message times, and marks the range with `x`
 *   (`:x3-3:`): for turns read again from a transcript, whose times may
 *   differ from one reading to the next.
 */
export function buildJobs(settings, sessionId, firstTurn, lastTurn, messages, now = Date.now(), { untimed = false } = {}) {
  const chunks = [];
  let current = [];
  let bytes = 0;
  for (const message of messages) {
    const size = Buffer.byteLength(message.content, 'utf8');
    if (current.length > 0 && (current.length >= MAX_MESSAGES || bytes + size > MAX_CONTENT_BYTES)) {
      chunks.push(current);
      current = [];
      bytes = 0;
    }
    current.push(message);
    bytes += size;
  }
  if (current.length > 0) chunks.push(current);
  const session = String(sessionId).slice(0, MAX_ID_CHARS);
  const declared = keepsSecrets(settings);
  return chunks.map((taken, index) => {
    // A message captured as written carries `kept` on disk only.
    const verbatim = taken.some((message) => message.kept === true);
    const prompts = taken.filter(m => m.role === 'user');
    const afterWrite = !untimed && prompts.length === 1 && prompts[0].afterWrite;
    const chunk = taken.map(({ kept, afterWrite, ...message }) => message);
    const part = chunks.length > 1 ? `:p${index + 1}` : '';
    const key = messageHash(settings,
      untimed ? chunk.map(({ role, content }) => [role, content]) : chunk);
    const suffix = `:${untimed ? 'x' : 't'}${firstTurn}-${lastTurn}${part}:${key}`;
    const requestId = `${session.slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
    return {
      request_id: requestId,
      body: { user_id: settings.userId, session_id: session, request_id: requestId, messages: chunk },
      url: settings.url, store: settings.store,
      // Captured as written for a service that keeps privacy data: sent saying so.
      ...(verbatim || declared ? { secrets: 'kept' } : {}),
      ...(afterWrite ? { afterWrite } : {}),
      created: now,
      attempts: 0,
      nextAt: 0,
      maybeSent: false,
      rotated: false,
    };
  });
}

/**
 * Turn the pending messages into /memory/add jobs and reset the batch.
 *
 * A batch holds only turns not sent before. A batch cut early (before a
 * forget, at a session end, after idle time) needs no earlier turns: the
 * service reads the session's previous batch as context by itself, and a
 * turn sent twice would be stored twice.
 * @returns {object[]} the jobs; empty when nothing is pending.
 */
export function cutBatch(settings, state, sessionId, { now = Date.now(), untimed = false } = {}) {
  if (state.pending.length === 0) return [];
  const jobs = buildJobs(settings, sessionId, state.firstTurn, state.lastTurn, state.pending, now, { untimed });
  const question = state.question;
  if (question && state.pending.some((m) => m.role === 'assistant' && m.content === question.content)) state.questionSent = true;
  state.pending = [];
  state.turns = 0;
  state.firstTurn = null;
  state.lastTurn = null;
  return jobs;
}
