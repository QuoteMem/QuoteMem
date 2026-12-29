import { refreshPrivacy, statusAnswered } from './http.mjs';
// Turn-level automatic memory for hook-based hosts.
//
// A host adapter maps its own events onto four calls:
//   prompt(): the user sent a message. Records it, runs a silent forget when
//             the message asks for one, else a gated recall. Returns the text
//             to add to the model context (or null).
//   reply():  the turn finished; records the final assistant text and queues
//             a batch every `captureEvery` user turns.
//   catchUp(): the session ended and its host named the conversation's
//             transcript: queues the turns no prompt hook recorded.
//   end():    the session ended; queues what is left. The session file stays
//             (turn numbers, recall memory), so a resumed session goes on
//             where it stopped; it is removed once abandoned for a week.
//   endSync(): end() for a host that is exiting: synchronous, no waiting.
//   compacted(): the host compacted the chat; its memories may be shown again.
//   sweep():  queues what idle sessions left (prompt() runs it too).
//   armIdle(): with `idleWait`, makes sure one background flusher waits to
//             run that sweep when the oldest chat's idle time is over
//             (runIdleWaiter), so the last turns go without a later hook.
//
// State lives in files under `settings.stateDir`, so every call may come from
// a new short-lived process: sessions/<sha16([owner, session])>.json holds the
// turn being collected, the pending batch and the recall memory, guarded by a
// per-session lock. Batches go to the disk queue and the detached flusher
// sends them; no call waits for the service except recall (bounded by
// `recallTimeoutMs`) and forget (bounded by `forgetTimeoutMs` from the
// message's arrival). No call throws: every failure is logged and the turn
// goes on without memory.
//
// One state folder may serve several users (QUOTEMEM_USER_ID) and services
// (QUOTEMEM_URL): a session belongs to its owner (a user at a service,
// DiskQueue's ownerKey), and the queue keeps jobs, forget outcomes and notes
// per owner. So a user's turns are sent only as that user and only to the
// service they were said to, and a forget outcome is told only to the user
// who asked for it.
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { stateFolders } from './folders.mjs';
import { checkParents, removeFile } from './files.mjs';
import {
  SESSION_KEEP_MS, cutBatch, cutMark, newCaptureState, ownerKey,
  keyedHash, messageHash, recordTurn, sha16, timeOf,
} from './capture.mjs';
import {
  olderState, scheduleUpdate, SERVICE_RELEASE, setupNote, storeRefusal,
} from './autostart.mjs';
import { clientId, publicSettings, resolveSettings } from './config.mjs';
import {
  DiskQueue, IDLE_LOCK_STALE_MS, forgetKeepMs, runFlusher, wakeQueues,
} from './diskqueue.mjs';
import {
  AUTOMATIC_SAVE, NOTHING_WHY, RECALL_HEADER, chatForgetNote, forgetChoiceNote,
  forgetEndedNote, forgetNote,
  forgetReadingNote, forgetUnreadNote, forgetUnsureNote, forgetWaitingNote, noRoom, plainForgetDone,
  setupHeader, unavailableNote, undoneNote, unkeptNote, waitingNote, withNotices,
} from './format.mjs';
import { CHOICE_TTL_MS, forgetBody, forgetReadBody, openContext, pruneForgotten, readForgetRequests, readRequestId, sealContext, sealTyped, typedRead } from './forget.mjs';
import { isCommand, isMemoryRelated, isTrivial } from './gate.mjs';
import { takeUncheckedNotice, uncheckedNote } from './history-kept.mjs';
import { errKind, withRequest } from './http.mjs';
import { lifecycleDir, pauseEpoch, STOPPED_MESSAGE } from './lifecycle.mjs';
import { checkListener, onThisComputer } from './listener.mjs';
import {
  adoptLock, createWhole, readJson, releaseLock, touchLock, tryLock, withLock, writeFileAtomic,
} from './lock.mjs';
import { ownerGone, ownerRecord, settleLaunches } from './proc.mjs';
import { RecallBreaker, newRecallMemo, recallQuery, recallTurn, rememberIds, searchRecall } from './recall.mjs';
import {
  leansOnReplies, listStateFolder, namesSecret, noteForgetTime, readRecent, waitsElsewhere,
} from './recent.mjs';
import { MARKS, headOf, hide, redactText } from './redact.mjs';
import {
  LEFT_OUT_MESSAGE, leftOut, redactFor, redactHead, takeLeftOut, wordsLock, writeWords,
} from './secrets.mjs';
import { serviceToken } from './token.mjs';
import { promptHead, readConversation, turnReply } from './transcript.mjs';
import { takeUpdateNotice } from './update-notice.mjs';

const SESSION_LOCK_STALE_MS = 15_000;
const RESERVE_BYTES = 256 * 1024;

function reserveContents() {
  const data = Buffer.alloc(RESERVE_BYTES);
  data.write('QuoteMem capture reserve\n');
  return data;
}

// The state folder shares one blank file. Allocate real blocks while there is room.
function reserveSpace(file) {
  try {
    if (fs.existsSync(file)) return;
    checkParents(file);
    const { bavail, bsize } = fs.statfsSync(path.dirname(file));
    if (bavail * bsize < 8 * RESERVE_BYTES) return;
    createWhole(file, reserveContents());
  } catch {
    // Another hook may have made it. Capture does not depend on it.
  }
}

// Retry only the failed file operation. A session edit may already have queued a job.
function withSpace(file, operation) {
  try {
    return operation();
  } catch (error) {
    if (!noRoom(error?.code)) throw error;
    try {
      checkParents(file);
      const stat = fs.lstatSync(file);
      if (!stat.isFile() || stat.nlink !== 1 || stat.size !== RESERVE_BYTES) throw error;
      const flags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0);
      const fd = fs.openSync(file, flags);
      try {
        if (!fs.readFileSync(fd).equals(reserveContents())) throw error;
      } finally {
        fs.closeSync(fd);
      }
      removeFile(file);
    } catch {
      throw error;
    }
    return operation();
  }
}

const CAPTURE_NOTICES = readJson(new URL('./capture-notices.json', import.meta.url)) ?? {};
const SESSION_LOCK_WAIT_MS = 3000;
const LAST_USER_CHARS = 4000;
const hasMark = (text) => Object.values(MARKS).some((mark) => text.includes(mark));
const MAX_PENDING_FORGETS = 50;

// Overlapping hooks share a list. Only the hook writing a note can retire its IDs.
function claimNote(delivery) {
  return delivery.publisher ??= ownerRecord({ nonce: randomBytes(8).toString('hex') });
}
// The user messages prompt hooks recorded, kept so a transcript read at the
// session's end skips them (catchUp): at most this many, newest last. Past
// it (or for a chat begun before the record existed) the transcript is not
// matched once: its turns so far are taken as saved.
const MAX_SEEN = 512;
// A host without turn ids: the same text again within this time is the same
// prompt (a second install of the same hooks), not a new message.
const SAME_PROMPT_MS = 5000;
// A turn held open for its reply (hold) is saved by the idle sweep after
// this long: with the reply its transcript has by then, else without one.
export const HELD_TURN_MS = 3 * 60_000;
// The first prompt of a new session that asks about memory waits at most
// this long (and within its recall deadline) for the turns of this user's
// other sessions it queued.
export const FIRST_PROMPT_WAIT_MS = 3000;
// A batch the service saved this long ago is searchable when the service is
// not completing an earlier batch of the user meanwhile: the first prompt
// stops waiting for it then.
export const SAVED_SEARCHABLE_MS = 800;
// For NEW_SESSION_MS after it starts, a session sends the unsent turns of
// the other sessions idle for OTHER_IDLE_MS (a chat closed without its end,
// a switch), not those of a chat still in use. On a host whose closed chats
// send no end (reliableEnd false), its start and first prompt also send at
// once those of this host's chats with no turn in flight.
export const NEW_SESSION_MS = 10 * 60_000;
export const OTHER_IDLE_MS = 60_000;
// The batches a new session's first prompt waits for were queued at most
// this long before the session's start was recorded.
const STARTED_MARGIN_MS = 1000;
// With turn ids, an earlier turn still running when the next prompt comes
// (a follow-up sent while the agent works) stays open beside it for this
// long, at most MAX_RUNNING of them; its own end then saves it.
const RUNNING_TURN_MS = 10 * 60_000;
// A later turn of the same chat has ended (Cursor runs a chat's turns one at a
// time): an earlier one still running is saved this much later, with the
// reply the transcript has by then, if its own end has not come.
const SUPERSEDED_TURN_MS = 60_000;
const MAX_RUNNING = 8;
// The flusher that waits for idle chats (runIdleWaiter) sets one timer at a
// time, at most this long, and reads the wall clock when it fires: after a
// sleep of the computer it acts within this time of waking.
const IDLE_TICK_MS = 60_000;
// The least time between two of its sweeps (a chat whose lock another
// process held is looked at again after this).
const IDLE_PASS_MS = 30_000;
// How long one such flusher lives beyond the idle time. Chats still in use
// then are handed to a new flusher.
const IDLE_EXTRA_LIFE_MS = 3_600_000;
// A prompt that comes while a forget of this user is still queued waits for
// it, reading only the local queue, at most FORGET_WAIT_MS (a host with a
// short hook timeout gives less: forgetWaitWithin), and has no recall when
// it is still queued then. A forget queued more than FORGET_HOLD_MS ago (a
// busy service holds it behind earlier batches) is not waited for any more,
// but still holds recall back until it ends: what it removes must not be
// shown meanwhile.
export const FORGET_WAIT_MS = 8000;
export const FORGET_HOLD_MS = 120_000;
const FORGET_POLL_MS = 100;
// What a prompt hook needs beside its wait and its recall: start-up, the
// session files and the answer.
const PROMPT_MARGIN_MS = 2000;
// The longest a session's first prompt waits for the listener check that
// tells the user memory is off (listenerNote). A service on this computer
// answers it in milliseconds; a busy or paused one is not waited for.
export const LISTENER_NOTE_MS = 300;
// The setup states of a listener that answered the check without proving
// the token (http.mjs listenerRefusal): the user is told why memory is off.
const LISTENER_STATES = new Set(['listener', 'older', 'older-hand']);

/**
 * The longest a prompt may wait for a queued forget within a hook time
 * limit of `limitMs`, leaving room for the recall after it.
 */
export function forgetWaitWithin(limitMs, settings) {
  return Math.max(0, Math.min(FORGET_WAIT_MS, limitMs - settings.recallTimeoutMs - PROMPT_MARGIN_MS));
}

// Match a transcript's user messages (`heads`, promptHead of each) with
// those prompt hooks recorded (`seen`), both in the order said: the longest
// in-order matching, the earliest where several fit, so a repeated message
// ("run it again") never matches past one in between. Returns, for each
// head, the index in `seen` it matches, or -1.
export function alignTurns(heads, seen) {
  const n = heads.length;
  const m = seen.length;
  const out = new Array(n).fill(-1);
  if (n === 0 || m === 0) return out;
  const longest = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      longest[i][j] = heads[i] !== null && heads[i] === seen[j] ? longest[i + 1][j + 1] + 1 : Math.max(longest[i + 1][j], longest[i][j + 1]);
    }
  }
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (heads[i] !== null && heads[i] === seen[j] && longest[i][j] === longest[i + 1][j + 1] + 1) {
      out[i] = j;
      i += 1;
      j += 1;
    } else if (longest[i + 1][j] >= longest[i][j + 1]) {
      i += 1;
    } else {
      j += 1;
    }
  }
  return out;
}

// Only hooks without full request access need a next-turn reminder.
const NEW_SESSION = {
  'claude-code': 'Use /clear in Claude Code.',
  codex: 'Use /new in Codex.',
  cursor: 'Choose New Chat in Cursor.',
  cline: 'Choose New Task in Cline.',
  goose: 'Start a new goose session without --resume.',
  devin: 'Start a new session in Devin.',
  'gemini-cli': 'Use /clear in Gemini CLI.',
  openclaw: 'Send /new in OpenClaw.',
};

const SAVING_NOTE = `[QuoteMem: automatic saving] ${AUTOMATIC_SAVE}`;

function newSession(sessionId, queue) {
  return {
    version: 1, sessionId, user: queue.owner, delivery: queue.delivery,
    seq: 0, prompts: 0, open: null, lastTurn: null, lastUser: '',
    capture: newCaptureState(), recall: newRecallMemo(),
  };
}

// The earlier turns of a session still running beside the open one.
function runningOf(state) {
  return Array.isArray(state.running) ? state.running : [];
}

// Save only the turn bound to this request at Stop, even if SessionEnd cannot run.
function markForget(readTurnKey, state) {
  const captured = [state.open, ...runningOf(state)].find(
    (turn) => turn?.users.some((user) => user.forgetTurnKey === readTurnKey),
  );
  if (captured) captured.flushForget = true;
  return Boolean(captured);
}

// Whether a session has a turn in flight: open or running, not held for its
// reply after its end, and not superseded by a later turn's end.
function inFlight(state) {
  const live = (turn) => Boolean(turn) && typeof turn === 'object' && !turn.held && !turn.superseded;
  return live(state.open) || runningOf(state).some(live);
}

// Whether a turn waits no longer: held for its reply for HELD_TURN_MS, or
// (`running`, beside the open one) still running after RUNNING_TURN_MS.
function turnDue(turn, running, now = Date.now()) {
  if (!turn || typeof turn !== 'object') return false;
  const held = Number(turn.held?.at);
  if (Number.isFinite(held) && now - held >= HELD_TURN_MS) return true;
  if (!running) return false;
  const superseded = Number(turn.superseded?.at);
  if (Number.isFinite(superseded) && now - superseded >= SUPERSEDED_TURN_MS) return true;
  return now - Number(turn.at ?? 0) >= RUNNING_TURN_MS;
}

// When the idle sweep (queueSessions without `all`) would queue something of
// this session, last written at `mtime`, or null: its pending turns once it
// has been idle for `idleMs`; a turn held for its reply, or still running
// beside the open one, when turnDue says so (and the session has been idle
// a little). A turn in flight alone is left for its own end.
function idleDue(state, mtime, idleMs) {
  if (state.unqueued) return mtime;
  let due = Infinity;
  if ((state.capture?.pending?.length ?? 0) > 0) due = mtime + idleMs;
  const early = mtime + Math.min(idleMs, HELD_TURN_MS);
  const dueOf = (turn, running) => {
    if (!turn || typeof turn !== 'object') return Infinity;
    const times = [Number(turn.held?.at) + HELD_TURN_MS];
    if (running) times.push(Number(turn.superseded?.at) + SUPERSEDED_TURN_MS, Number(turn.at ?? 0) + RUNNING_TURN_MS);
    return Math.min(...times.filter(Number.isFinite));
  };
  for (const at of [dueOf(state.open, false), ...runningOf(state).map((t) => dueOf(t, true))]) {
    if (Number.isFinite(at)) due = Math.min(due, Math.max(early, at));
  }
  return Number.isFinite(due) ? due : null;
}

// Whether a user message has words worth storing; `asked`: it may answer a question, where a
// mere "ok" says something too.
function worthStoring(text, { asked = false } = {}) {
  const said = String(text ?? '').trim();
  return Boolean(said) && !isCommand(said) && (asked || !isTrivial(said));
}

// Whether a session holds turns the idle sweep would queue some time.
function waitsIdle(state) {
  return idleDue(state, 0, 0) !== null;
}

// The open or running turn with this id, or null.
function turnOf(state, turn) {
  if (turn === null || turn === undefined) return state.open ?? null;
  if (state.open?.turn === String(turn)) return state.open;
  return runningOf(state).find((t) => t.turn === String(turn)) ?? null;
}

// Only a displayed question may name a statement. All other receipts are counts only.
function receipt(result, earlier = false) {
  const count = (n) => Number.isSafeInteger(n) && n > 0 ? n : 0;
  const state = result.status;
  const status = state === 'nothing_matched' ? 'nothing' : state === 'left' ? 'incomplete' : state;
  const reason = status === 'nothing' && NOTHING_WHY.has(result.reason) ? result.reason
    : status === 'failed' && result.code === 'delivery_busy' ? 'delivery_busy' : null;
  const memories = count(result.forgotten ?? result.receipt?.memories_forgotten)
    + count(result.dependents);
  const sentences = count(result.sentences ?? result.withheld
    ?? result.receipt?.sentences_forgotten);
  return {
    status, earlier, memories, sentences, ...(reason ? { reason } : {}),
    ...(status === 'choose' ? { choices: result.choices } : {}),
    ...(result.reworded ? { reworded: count(result.reworded) } : {}),
    ...(result.unreadable ? { unreadable: count(result.unreadable) } : {}),
    ...(result.unchecked ? { unchecked: count(result.unchecked) } : {}),
  };
}

/**
 * Automatic memory for one host.
 * @param {object} options
 * @param {object} options.settings - from resolveSettings (problem must be null).
 * @param {object} options.log - from makeLog; use a file sink when stdout is parsed.
 * @param {string} options.host - prefix of session ids sent to the service, e.g. `claude-code`.
 * @param {string} [options.label] - names the plugin in truncation markers.
 * @param {object} [options.env] - environment of the background flusher (default process.env).
 * @param {string|null} [options.runtime] - the detached runtime for an embedded host.
 * @param {boolean} [options.keepsTranscript] - the host can replay a chat to the model.
 * @param {boolean} [options.overlap] - turns may overlap (Cursor).
 * @param {boolean} [options.reliableEnd] - false for a host whose chats can
 *   close without a session end (Cursor, Cline).
 * @param {number} [options.forgetWaitMs] - how long a prompt waits for a
 *   queued forget of this user before it recalls (default FORGET_WAIT_MS).
 * @param {boolean} [options.idleWait] - the background flusher keeps the
 *   idle rule (armIdle, runIdleWaiter): for a host whose plugin keeps no
 *   timer of its own (hook processes, OpenClaw).
 * @param {boolean} [options.listFolder] - the first contact lists the state folder in
 *   ~/.quotemem/folders when it is outside ~/.quotemem (recent.mjs
 *   listStateFolder): the other plugins of this computer then read its
 *   forgets before they give the user's recent messages.
 * @param {boolean} [options.mcpInstructions] - the model gets the server's instructions.
 */
export class HookMemory {
  constructor({ settings, log, host, label, env = process.env, overlap = false, reliableEnd = true,
    forgetWaitMs = FORGET_WAIT_MS, idleWait = false, listFolder = false, keepsTranscript = false,
    mcpInstructions = false, runtime }) {
    this.updater = { hook: true, runtime };
    this.settings = settings;
    this.mcpInstructions = mcpInstructions;
    this.idleWait = idleWait;
    this.listFolder = listFolder;
    // Cursor gets its own instruction on the next prompt, including when
    // that prompt also carries a background completion.
    this.keepsTranscript = keepsTranscript && host !== 'cursor';
    // The sessions this object wrote with turns the idle sweep would queue
    // (armIdle).
    this.idleSessions = new Set();
    // Jobs the queue folder did not take (enqueue), until update keeps them.
    this.unqueued = [];
    // Turn changes that the files refused, by chat, until update writes them.
    this.unwritten = new Map();
    this.forgetWaitMs = Math.max(0, Number(forgetWaitMs) || 0);
    this.log = log;
    this.host = host;
    this.label = label ?? `${host} plugin`;
    this.env = env;
    // Whether turns may overlap (Cursor runs a follow-up while the earlier
    // turn works): a new prompt then leaves a turn that still runs open.
    this.overlap = overlap;
    // Whether every chat of this host ends with a session end. Where a chat
    // can close without one (a Cursor tab, a Cline task), a new session's
    // start and first prompt send this host's chats between turns at once.
    this.reliableEnd = reliableEnd;
    // Where a start of the local service on demand logs (never serialized).
    if (!settings.autostartLog) Object.defineProperty(settings, 'autostartLog', { value: log, enumerable: false, configurable: true });
    // Every request names the tool it comes from: the host, for an adapter
    // that gave resolveSettings no `client` ('idle' is no tool).
    if (!settings.client && host !== 'idle') settings.client = clientId(host);
    this.queue = new DiskQueue(settings, log);
    this.reserve = path.join(settings.stateDir, 'capture.reserve');
    this.acquire = (file, options) => withSpace(this.reserve, () => tryLock(file, options));
    this.sessionsDir = path.join(settings.stateDir, 'sessions');
    // A session belongs to one user of one store.
    this.user = this.queue.owner;
    this.breakerFile = path.join(settings.stateDir, 'recall-breaker.json');
    // Forgets still running when their turn's note was given, for every
    // session of this owner: the next prompt of any of its sessions reports
    // how each ended, so a session that ends first does not lose it (a plain
    // success only to the session that asked, finishedForgets).
    this.forgetsFile = path.join(this.queue.ownerDir, 'forgets.json');
    if (idleWait) this.registerOwner();
    pruneForgotten(env, settings);
  }

  // Other plugins must find the pending Keep ticket before this request leaves.
  refresh(observe) {
    if (this.listFolder && listStateFolder(this.env, this.settings.stateDir)) {
      this.listFolder = false;
    }
    return refreshPrivacy(this.settings, observe);
  }

  // A waiter reads each owner's settings and the hash of its credential here.
  // The store's own credential may change before the chat goes idle.
  registerOwner() {
    const record = {
      version: 2, url: this.settings.url, userId: this.settings.userId,
      credential: this.queue.credential, settings: publicSettings(this.settings),
      waiter: this.queue.waiter,
    };
    try {
      if (JSON.stringify(readJson(this.queue.ownerFile)) !== JSON.stringify(record)) writeFileAtomic(this.queue.ownerFile, JSON.stringify(record));
      // In use now: a waiting flusher unregisters only an owner untouched for a week.
      else fs.utimesSync(this.queue.ownerFile, new Date(), new Date());
    } catch {
      // without it only this owner's own waiting flusher saves its idle chats
    }
  }

  /** The session id sent to the service for a host session id. */
  sessionId(session) {
    return `${this.host}:${session}`;
  }

  fileOf(sessionId) {
    return path.join(this.sessionsDir, `${sha16([this.user, sessionId])}.json`);
  }

  // `lockMs`: how long to wait for the session's lock (default SESSION_LOCK_WAIT_MS).
  async update(sessionId, fn, { lockMs = SESSION_LOCK_WAIT_MS, sweep = false } = {}) {
    const file = this.fileOf(sessionId);
    return withLock(wordsLock(file), async () => {
      const saved = readJson(file);
      // A different sender may have opened this chat since the folder scan.
      if (sweep && !this.queue.ownsSession(saved)) return [];
      const state = saved ?? newSession(sessionId, this.queue);
      const kept = state.unqueued ?? [];
      delete state.unqueued;
      this.enqueue(kept, state.delivery);
      const ends = this.unwritten.get(sessionId) ?? [];
      const late = ends.length;
      for (const { end } of ends) end(state);
      const result = await fn(state);
      if (this.keepUnqueued(state)) delete state.remove;
      if (state.remove) {
        try { removeFile(file); } catch { /* gone */ }
        this.idleSessions.delete(sessionId);
      } else {
        state.updated = Date.now();
        withSpace(this.reserve, () => writeWords(this.settings, file, state));
        if (waitsIdle(state)) this.idleSessions.add(sessionId); else this.idleSessions.delete(sessionId);
      }
      ends.splice(0, late);
      return result;
    }, { timeoutMs: lockMs, staleMs: SESSION_LOCK_STALE_MS, acquire: this.acquire });
  }

  // Jobs the queue folder did not take stay with a chat until it does.
  keepUnqueued(state) {
    const left = this.unqueued.splice(0);
    if (left.length > 0) state.unqueued = [...(state.unqueued ?? []), ...left];
    return left.length > 0;
  }

  // Queue jobs whose words no chat's state holds. Throws when neither the queue nor the
  // chat's state takes them: nothing holds them then.
  async enqueueHeld(sessionId, jobs) {
    this.enqueue(jobs);
    if (this.unqueued.length === 0) return;
    try {
      await this.update(sessionId, () => {});
    } catch (error) {
      this.unqueued = this.unqueued.filter((job) => !jobs.includes(job));
      throw error;
    }
  }

  // Write the end of a turn (`end`, which changes the chat's state) with what the user wrote
  // while it ran. One that the files refuse waits in this process for the chat's next write.
  async endTurn(name, sessionId, wrote, end) {
    try {
      await this.update(sessionId, end);
    } catch (error) {
      this.log.warnOnce(name, { code: errKind(error) });
      this.deferTurn(error, sessionId, end, wrote);
    }
  }

  deferTurn(error, sessionId, end, wrote = []) {
    if (typeof error?.code !== 'string') return;
    const words = this.settings.captureEvery > 0 && wrote.some(({ text }) => worthStoring(text));
    if (!this.unwritten.has(sessionId)) this.unwritten.set(sessionId, []);
    this.unwritten.get(sessionId).push({ end, words });
  }

  // A user message as kept on disk: redacted (unless the service keeps
  // privacy data), capped; '' when it is only a secret.
  stored(text) {
    const max = this.settings.maxMessageChars;
    const said = redactHead(this.settings, text, max);
    if (said.secretOnly) return '';
    return said.cut ? `${said.text}${cutMark(this.label)}` : said.text;
  }

  // The last message, for a later "forget what I just said", sealed. Off can
  // read no sealed text: `lastSafe` tells it whether this one held privacy data.
  keepLast(state, sessionId, stored, readKey = null) {
    delete state.lastReadKey;
    if (!stored) return;
    const last = headOf(stored, LAST_USER_CHARS);
    const chat = JSON.stringify([this.user, sessionId]);
    state.lastUser = sealContext(this.settings.stateDir, chat, last);
    state.lastSafe = redactText(last).text === last;
    if (readKey && hasMark(last) && onThisComputer(this.settings.url)) {
      state.lastReadKey = readKey;
    }
  }

  // Close the open turn of a state; returns jobs when a batch is due.
  commit(state, { reply = null, time, completed }) {
    const open = state.open;
    state.open = null;
    if (!open) return [];
    // A reply that asks for or names a password, a key, a token or a code:
    // the chat gives no recent message for a while (recent.mjs), as when the
    // user names one, since the user's next words may hold the value.
    if (typeof reply === 'string' && namesSecret(reply)) state.secretAt = Date.now();
    state.lastTurn = open.turn;
    if (this.settings.captureEvery <= 0) return [];
    state.seq += 1;
    const assistant = reply ? { text: reply, time: time ?? Date.now() } : null;
    const due = recordTurn(this.settings, state.capture, { users: open.users, assistant, turn: state.seq, completed }, { label: this.label });
    return due || open.flushForget ? cutBatch(this.settings, state.capture, state.sessionId) : [];
  }

  // What the user wrote while `turn` ran, from a host that runs no prompt hook for it. Nobody has
  // read it for a request to forget: the batch goes when the turn is closed, and the service
  // reads it there. `at`: when a message without a time was heard.
  addWritten(state, sessionId, turn, wrote, at) {
    for (const { text, time } of wrote) {
      const stored = this.stored(text.trim());
      if (stored) {
        turn.users.push({ text: stored, time: timeOf(time ?? at), prompt: state.prompts });
        turn.flushForget = true;
      }
      this.keepLast(state, sessionId, stored);
      if (namesSecret(text)) state.secretAt = Date.now();
    }
  }

  // Before a new prompt (turn: its id, or null): the earlier open turn.
  // With turn ids, one still running (no end yet, for less than
  // RUNNING_TURN_MS, and not held for a reply) stays open beside the new one:
  // turns may overlap (a follow-up sent while the agent works), and each
  // turn's own end saves it. Otherwise it is saved as it is.
  closeEarlier(state, turn) {
    // First the earlier turns that wait no longer (turnDue).
    const out = this.commitDue(state);
    const open = state.open;
    if (!open) return out;
    if (this.overlap && turn !== null && open.turn !== turn && !open.held && Date.now() - Number(open.at ?? 0) < RUNNING_TURN_MS) {
      state.running = [...runningOf(state), open];
      state.open = null;
      while (state.running.length > MAX_RUNNING) out.push(...this.commitRunning(state, 0));
      return out;
    }
    out.push(...(open.held ? this.commitHeld(state) : this.commit(state, { completed: false })));
    return out;
  }

  // Save the running turn at `index` (as reply would, with `args`; else as
  // it is), leaving the open one open.
  commitRunning(state, index, args = null) {
    const [turn] = runningOf(state).splice(index, 1);
    const open = state.open;
    state.open = turn;
    const out = args ? this.commit(state, args) : turn.held || turn.superseded ? this.commitHeld(state) : this.commit(state, { completed: false });
    state.open = open;
    return out;
  }

  // A turn ended: the running turns before it (the first `before`) were
  // sent earlier, so they have ended too in a host that runs a chat's turns
  // one at a time (Cursor). Each is saved SUPERSEDED_TURN_MS later unless
  // its own end comes first, with `transcript`'s reply if it has one.
  supersede(state, before, transcript) {
    for (const turn of runningOf(state).slice(0, before)) {
      if (!turn.superseded) turn.superseded = { at: Date.now(), ...(transcript ? { transcript } : {}) };
    }
  }

  // Save the turns that wait no longer (turnDue), in their order.
  commitDue(state) {
    const out = [];
    for (let index = runningOf(state).findIndex((t) => turnDue(t, true)); index >= 0; index = runningOf(state).findIndex((t) => turnDue(t, true))) {
      out.push(...this.commitRunning(state, index));
    }
    if (turnDue(state.open, false)) out.push(...this.commitHeld(state));
    return out;
  }

  // Save every open and running turn (a session that ends, or is abandoned).
  commitAll(state) {
    const out = [];
    while (runningOf(state).length > 0) out.push(...this.commitRunning(state, 0));
    out.push(...(state.open?.held ? this.commitHeld(state) : this.commit(state, { completed: false })));
    return out;
  }

  // Cut what is pending early (before a forget, at the end, after idle time).
  // The service reads the session's previous batch as context by itself, so
  // a short batch is sent as it is: no earlier turn is sent twice.
  cutEarly(state) {
    if (this.settings.captureEvery <= 0) return [];
    return cutBatch(this.settings, state.capture, state.sessionId);
  }

  // Earlier prompts in open turns go first. Their dates may tie or run backwards.
  cutBefore(state, prompt) {
    if (this.settings.captureEvery <= 0) return [];
    for (const turn of [...runningOf(state), state.open]) {
      const users = turn?.users.filter((said) => (said.prompt ?? 0) < prompt) ?? [];
      if (users.length === 0) continue;
      turn.users = turn.users.filter((said) => !users.includes(said));
      state.seq += 1;
      recordTurn(this.settings, state.capture, { users, turn: state.seq, completed: false }, { label: this.label });
    }
    return this.cutEarly(state);
  }

  // A background read may finish after the next prompt. Only its own turn can authorize
  // a cut. Publish before releasing the session's copy, in the read's queue position.
  async beforeRead(job, number) {
    await this.update(job.body.client_session_id, (state) => {
      if (!markForget(job.body.turn_key, state)) return;
      // A batch filled while the read waited may already contain a later reply.
      if (state.seq !== job.before.seq && state.capture.pending.length) return;
      const earlier = this.cutBefore(state, job.before.prompt);
      this.queue.enqueue(earlier, { replaces: { number, job } });
    }, { sweep: true });
  }

  enqueue(jobs, delivery) {
    if (jobs.length === 0) return;
    try {
      this.queue.enqueue(jobs, { stopped: this.capturePause(), delivery });
      this.log.debug('queued', { count: jobs.length });
    } catch (error) {
      this.log.warnOnce('queue-write', { code: errKind(error) });
      this.unqueued.push(...jobs);
    }
  }

  capturePause() {
    return this.settings.localService && pauseEpoch(lifecycleDir(this.env), { env: this.env, release: SERVICE_RELEASE });
  }

  // A direct host warning contains no message, model instructions or service details.
  recallNotice(kind) {
    if (kind !== 'unavailable') return null;
    return CAPTURE_NOTICES[this.captureLanguage()]?.unavailable
      ?? 'QuoteMem could not check memory for this message.';
  }

  captureLanguage() {
    const locale = this.env.LC_ALL || this.env.LC_MESSAGES || this.env.LANG || Intl.DateTimeFormat().resolvedOptions().locale;
    const language = locale.split('.')[0].replace('_', '-').split('-')[0].toLowerCase();
    return language === 'c' || language === 'posix' ? 'en' : language;
  }

  /**
   * Take a stopped or retention notice once per chat and pause/loss, and the
   * one that privacy data was left out for a service on another computer
   * once per service and user (secrets.mjs takeLeftOut).
   */
  async captureNotice(session, { direct = false } = {}) {
    if (!session) return null;
    const epoch = this.capturePause();
    const loss = this.queue.captureLoss();
    const left = leftOut(this.settings);
    const language = direct ? this.captureLanguage() : null;
    const words = language && CAPTURE_NOTICES[language];
    const updated = direct ? takeUpdateNotice(this.env, words) : null;
    if (!epoch && !loss && !left) return updated;
    if (direct && language !== 'en' && !words) return updated;
    try {
      return await this.update(this.sessionId(session), (state) => {
        const notes = [];
        if (epoch && state.stopNoted !== epoch) {
          state.stopNoted = epoch;
          if (this.settings.captureEvery > 0) {
            notes.push(words?.stopped ?? STOPPED_MESSAGE);
          } else {
            notes.push(words?.disabled ?? 'QuoteMem memory is stopped. Turn capture is off. Run `quotemem start` to resume memory.');
          }
        }
        if (loss && state.captureLossNoted !== loss) {
          state.captureLossNoted = loss;
          notes.push(words?.loss ?? 'The QuoteMem queue reached its retention limit and dropped older turn batches.');
        }
        if (left && takeLeftOut(this.settings)) notes.push(words?.left_out ?? LEFT_OUT_MESSAGE);
        if (updated) notes.push(updated);
        if (notes.length === 0) return null;
        const message = notes.join(' ');
        return direct ? message : `Tell the user once, in their language: ${message}`;
      });
    } catch (error) {
      this.log.warnOnce('notice', { code: errKind(error) });
      return updated;
    }
  }

  /** Start the background flusher if anything is queued and none runs. */
  // `sync`: for an exit handler, which cannot wait (startFlusher).
  flush({ sync = false, execPath } = {}) {
    wakeQueues(this.settings, this.env, this.log, { skip: this.settings.stateDir, sync, execPath });
    return this.queue.startFlusher({ env: this.env, sync, idle: this.idleWait, execPath });
  }

  /**
   * With `idleWait`, when a session this object wrote holds turns the idle
   * sweep would queue: start a background flusher unless one already waits
   * for this owner's idle chats. It wakes when the oldest chat's idle time
   * is over, queues its turns as sweep() does, and sends them
   * (runIdleWaiter). A hook calls this after its answer.
   * @returns {boolean} whether a flusher was started.
   */
  armIdle({ sync = false } = {}) {
    if (!this.idleWait || this.idleSessions.size === 0) return false;
    return this.queue.startFlusher({ env: this.env, sync, idle: 'pending' });
  }

  /**
   * When the idle sweep would next queue something of this owner's sessions
   * (idleDue), or null when nothing waits, the idle time is off or capture
   * is off. Another user's or service's sessions are not counted.
   */
  idleDueAt(sessions = readSessions(this.sessionsDir)) {
    if (!(this.settings.idleFlushMs > 0) || !(this.settings.captureEvery > 0)) return null;
    let next = null;
    for (const { data, mtime } of sessions) {
      if (!this.queue.ownsSession(data)) continue;
      const due = idleDue(data, mtime, this.settings.idleFlushMs);
      if (due !== null && (next === null || due < next)) next = due;
    }
    return next;
  }

  /** A queue contact after a lost connection also ends recall's pause. */
  breaker() {
    return RecallBreaker.from(readJson(this.breakerFile), () => this.queue.contactId());
  }

  /**
   * A call reached the service (a search answered): the jobs that could not
   * reach it are sent now, not after their retry delay, and the flusher starts.
   */
  reached() {
    this.queue.noteContact();
    this.flush();
  }

  /**
   * The user sent a message.
   * @param {{session: string, turn?: string|number|null, text: string, time?: any,
   *   publish?: Function}} input -
   *   `turn` is the host's id of this turn: the same text again with it is recorded once, and
   *   another text is one more message of that turn while it runs.
   *   A file-backed host returns true from synchronous `publish` once it has written the note.
   * @returns {Promise<{context: string|null, kind: string|null, ids?: string[],
   *   forgets?: object[], receipts?: object[]}>}
   *   `kind`: `recall`, `forget`, `unavailable`, `waiting`, `setup`,
   *   `unkept`, or null. Receipts carry counts or the choices shown in this chat.
   *   The context also reports how an earlier forget ended in the
   *   background: a plain success only in the session that asked for it,
   *   any other outcome in whichever session prompts first. `unavailable`: a
   *   question about the user or the past while the service could not be
   *   searched. `waiting`: one whose search found nothing while something the
   *   user said in another chat is not stored yet. `unkept`: the message, or what it asks to
   *   forget, is lost, as this computer took no file. `saving`: just the once-per-context
   *   instruction for a model without the MCP server's instructions.
   */
  async prompt({ session, turn = null, text, time, notice = true, publish }) {
    const started = Date.now();
    if (this.settings.captureEvery > 0) reserveSpace(this.reserve);
    const advice = NEW_SESSION[this.settings.client?.split('/')[0] ?? this.host];
    let warn = false;
    const receipts = [];
    const delivery = publish && { ids: new Set(), publish };
    const result = await this.promptTurn({
      session, turn, text, time, started, receipts, delivery,
      onHistoryNotice: () => { warn = true; },
    });
    this.log.debug('prompt', { ms: Date.now() - started });
    const stopped = notice ? await this.captureNotice(session) : null;
    const history = advice && warn ? `This chat can still show the model something you asked QuoteMem to forget. ${advice}` : null;
    const nativeHistory = this.host === 'codex' || this.host === 'claude-code';
    const hint = history && !nativeHistory ? `[QuoteMem] Tell the user once in their language, without repeating the forgotten text: ${history}` : null;
    // The last model request went out while the service could not check its
    // old messages (history.mjs): say so once. Counts only, never the text.
    const missed = nativeHistory ? null : await takeUncheckedNotice(this.settings);
    const unchecked = missed && (missed.unchecked || missed.stale) ? uncheckedNote(missed) : null;
    // The failed start may have finished between turns, even when recall is on hold.
    const reason = !result.context && !stopped
      && storeRefusal(this.settings.localService, this.env);
    const refusal = reason
      ? await this.setupNoteOnce(this.sessionId(session), 'schema_mismatch', reason) : null;
    const notices = [stopped, refusal, hint, unchecked].filter(Boolean);
    const context = notices.length === 0 ? result.context : withNotices(result.context, notices);
    const answer = {
      ...result, context, ...(history ? { notice: history } : {}),
      ...(receipts.length ? { receipts } : {}),
    };
    if (delivery) await this.publishNotes(answer, delivery);
    return answer;
  }

  async promptTurn({ session, turn = null, text, time, started = Date.now(),
    receipts = [], delivery, onHistoryNotice }) {
    scheduleUpdate(this.settings, this.env, this.updater);
    const none = { context: null, kind: null };
    let earlier = null;
    // The note for a turn that an error stops, and its kind, by how far the turn came: until
    // the chat's state holds the message, nothing does.
    let stopped = { kind: 'unkept', note: (code) => this.unkept(session, text, code, started + this.settings.recallTimeoutMs) };
    try {
      const sessionId = this.sessionId(session);
      // A question posted while this prompt waits is for a later message.
      const snapshot = readJson(this.fileOf(sessionId));
      const shown = this.settings.forget === 'auto' ? snapshot?.choice : null;
      let observed;
      let available = await this.refresh(proof => { observed = proof; });
      await this.sweep();
      const raw = String(text ?? '');
      const stored = this.stored(raw.trim());
      const saidAt = timeOf(time ?? Date.now());
      let skip = new Set();
      let first = false;
      let fresh = false;
      let startedAt = Date.now();
      let turnKey = null;
      let nonce = null;
      // Whether the message asks to forget is the service's to say (its
      // parse, forget.mjs readForgetRequests): the plugin reads no request
      // itself. The read runs while the turn is recorded and the recall
      // searches.
      let reading = null;
      const readEnabled = this.settings.forget === 'auto' && !this.breaker().open;
      const unsaved = this.unsaved(stored);
      let delayedChoice = null;
      const outcome = await this.update(sessionId, (state) => {
        // Without a host turn id, every prompt gets its own number: a prompt
        // whose turn got no reply must not make the next one a duplicate.
        const auto = turn === null || turn === undefined;
        const said = keyedHash(this.settings, raw);
        const same = turnOf(state, turn);
        if (same?.said?.includes(said) && (!auto || Date.now() - (same.at ?? 0) < SAME_PROMPT_MS)) return { duplicate: true };
        // Other words with the id of a turn that still runs: the user wrote on while the
        // agent worked (Claude Code queues that message, Codex gives it to the turn).
        const running = auto ? null : same;
        // The first message after a question goes to the service as its reply, however late it
        // comes: the service says when the question is over.
        const choice = this.settings.forget === 'auto' ? state.choice : null;
        const ref = choice && !choice.used && !shown?.used && choice.reference === shown?.reference
          && choice.prompt === shown?.prompt ? choice.reference : null;
        if (readEnabled || unsaved || ref) {
          if (readEnabled && !ref) delayedChoice = this.queue.takeChoice(sessionId);
          const body = this.readBody(state, sessionId, raw, ref);
          if (ref && raw.trim()) choice.used = true;
          if (body) {
            const digest = keyedHash(this.settings, body.text);
            reading = {
              id: readRequestId(sessionId, body.turn_key, digest),
              body,
              typed: typedRead(this.settings, body, raw),
              deadline: started + this.settings.recallTimeoutMs,
            };
          }
        }
        if (state.historyNotice) {
          onHistoryNotice?.();
          delete state.historyNotice;
        }
        // The first prompt of a new session waits for the other sessions'
        // turns queued for it (by its start or by itself).
        first = !(Number(state.prompts) > 0) && !(Number(state.seq) > 0);
        if (!Number.isFinite(state.startedAt)) state.startedAt = Date.now();
        startedAt = state.startedAt;
        fresh = Date.now() - state.startedAt < NEW_SESSION_MS;
        state.prompts = Math.max(Number(state.prompts) || 0, Number(state.seq) || 0) + 1;
        turnKey = auto ? `n${state.prompts}` : String(turn);
        // An earlier turn that got no reply: saved with the user's words (a held
        // one: with its transcript's reply), unless it still runs (closeEarlier).
        const out = running ? [] : this.closeEarlier(state, auto ? null : String(turn));
        // The nonce makes each prompt's forget a new operation, even when a
        // host repeats its turn ids; a retry of the same job keeps its id.
        nonce = randomBytes(6).toString('hex');
        // head: tells a transcript's user message apart from an earlier one
        // (openTurn), without keeping the raw text.
        const forgetTurnKey = !delayedChoice && reading?.body.text === stored ? reading.body.turn_key : null;
        const prompt = state.prompts;
        // Only an earlier hook can witness a write before this prompt.
        if (observed) state.afterWrite = observed;
        const proof = snapshot?.afterWrite;
        const after = proof && proof[1] <= saidAt && saidAt < proof[0] && proof[1] <= started
          ? { afterWrite: proof } : {};
        const users = stored ? [{
          text: stored, time: saidAt, prompt, ...after,
          ...(forgetTurnKey ? { forgetTurnKey } : {}),
        }] : [];
        const head = promptHead(raw);
        if (running) {
          running.said = [...(running.said ?? []), said];
          running.users.push(...users);
        } else {
          state.open = { turn: turnKey, at: Date.now(), time: saidAt, said: [said], head, users };
        }
        if (head) {
          // A chat whose earlier prompts were not recorded, or more prompts
          // than are kept: the next transcript reading cannot be matched.
          if ((!Array.isArray(state.seen) && state.prompts > 1) || (state.seen?.length ?? 0) >= MAX_SEEN) state.seenBlind = true;
          state.seen = [...(Array.isArray(state.seen) ? state.seen : []), head].slice(-MAX_SEEN);
        }
        this.keepLast(state, sessionId, stored, reading?.body.turn_key);
        // A chat that names a password, a key, a token or a code gives no
        // recent message to recall for a while (recent.mjs): its next words
        // may hold the value.
        if (namesSecret(raw)) state.secretAt = Date.now();
        skip = recallTurn(this.settings, state.recall);
        // Queued before the state that no longer holds these turns is saved.
        this.enqueue(out);
        const inform = !this.mcpInstructions && !state.recall.savingNoted
          && !this.settings.problem && this.saves(stored)
          && worthStoring(stored, { asked: Boolean(state.capture.question) });
        const prior = forgetTurnKey && this.saves(stored) && (
          state.capture.pending.length || [state.open, ...runningOf(state)].some(
            t => t?.users.some(u => (u.prompt ?? 0) < prompt)));
        return { duplicate: false, inform, firstContext: state.recall.turns === 1,
          prompt, before: prior ? { prompt, label: this.label, seq: state.seq } : undefined };
      });
      // The turn's Add brings the message to the service, which reads it. No Add holds a mere
      // secret, nor says that it answers a question.
      stopped = { kind: 'unkept', note: () => (!outcome.duplicate && (unsaved || reading?.body.choose_ref) ? forgetUnreadNote() : null) };
      if (delayedChoice) {
        const note = await this.presentChoice(sessionId, turnKey, delayedChoice,
          started + this.settings.recallTimeoutMs, receipts, true);
        if (note) {
          this.flush();
          return { context: note, kind: 'forget' };
        }
        if (reading?.body.text === stored) {
          await this.update(sessionId, (state) => {
            const said = turnOf(state, turnKey)?.users.at(-1);
            if (said) said.forgetTurnKey = reading.body.turn_key;
          });
        }
      }
      if (reading) reading.answer = readEnabled ? this.readRequests(reading.body, reading.deadline, reading.typed) : { status: 'retry', code: 'recall_paused' };
      // A forget of this user still running (asked in this chat or another)
      // is waited for first when this prompt would search, so its outcome is
      // reported below; one still running after the wait leaves this turn
      // without recall.
      const held = !outcome.duplicate && Boolean(recallQuery(this.settings, raw)) && await this.forgetHeld();
      const finished = outcome.duplicate ? []
        : await this.finishedForgets(sessionId, onHistoryNotice, receipts, delivery);
      const unsure = finished.includes(forgetUnsureNote({ earlier: true }));
      if (delivery && !outcome.duplicate) delivery.batch = { unsure };
      const updates = outcome.duplicate || delivery ? finished
        : [...finished, ...await this.chatForgets(unsure, receipts)];
      if (updates.length > 0) earlier = updates.join('\n');
      // A new session (its first NEW_SESSION_MS): the unsent turns of this
      // user's other sessions idle for OTHER_IDLE_MS go now (a chat closed
      // without its end, a switch); at its first prompt, on a host without a
      // reliable session end, also those of this host's chats between turns.
      // The first prompt, when it asks about memory, waits for the batches
      // queued for this session (queuedFor: by itself, or by its start) to
      // be stored, or saved by the service long enough to be searchable
      // with no earlier batch of this user in the queue. A chat whose lock
      // its start holds is waited for while it queues that chat's batch. All
      // of it takes at most FIRST_PROMPT_WAIT_MS and stays within its own
      // recall deadline. A prompt that searches nothing waits for nothing.
      let waited = 0;
      if (fresh && !outcome.duplicate) {
        const gated = first && recallQuery(this.settings, raw);
        const began = Date.now();
        const until = began + Math.min(FIRST_PROMPT_WAIT_MS, this.settings.recallTimeoutMs);
        const sent = await this.queueSessions({ all: true, except: sessionId, minIdleMs: OTHER_IDLE_MS, betweenTurns: first && !this.reliableEnd, ...(gated ? { lockUntil: until } : {}) });
        if (sent > 0) this.flush();
        if (gated) {
          await this.waitQueued(sessionId, startedAt - STARTED_MARGIN_MS, until, sent > 0);
          waited = Date.now() - began;
        }
      }
      // The service's reading of the message (started above), with the recall
      // searched meanwhile: its block is given only when the message asks no
      // forget. Each request the read finds is forgotten (waited for until
      // forgetTimeoutMs after the message came); one the parse could not settle
      // (`unsure`) forgets nothing and gives no recall; a read not answered in
      // time goes on in the background, and the turn says so (forgetReadingNote);
      // a service that cannot be reached or cannot read requests forgets nothing
      // now (the turn's Add is read by the service when it is stored; a message
      // no Add will hold is read in the background, or the turn says that nobody
      // read it: forgetUnreadNote).
      let early = null;
      const limit = this.settings.recallTimeoutMs;
      const remaining = waited > 0 ? Math.max(Math.min(1000, limit), limit - waited) : null;
      const reserve = outcome.inform ? AUTOMATIC_SAVE.length + 1 : 0;
      let statements = [];
      let pendingRead = false;
      // Whether the read left a sentence of the message unsettled beside the requests it found.
      let unclear = false;
      if (reading && !outcome.duplicate) {
        early = held ? null : this.recall(sessionId, raw, skip, remaining,
          { keep: false, reserve }).catch(() => null);
        const read = await reading.answer;
        available ||= read.status === 'none';
        const tell = (note, status, previous = false) => {
          if (status) receipts.push(receipt({ status }, previous));
          earlier = [earlier, note].filter(Boolean).join('\n') || null;
        };
        if (read.ended) {
          tell(forgetEndedNote(read.ended), read.ended, true);
          // A message that is only a pick asks nothing else.
          if (!read.other) {
            this.flush();
            return { context: earlier, kind: 'forget' };
          }
        }
        if (read.status === 'choose') {
          tell(await this.showChoice(sessionId, turnKey, read, Date.now(), receipts));
          this.flush();
          return earlier ? { context: earlier, kind: 'forget' } : none;
        }
        const { choose_ref: answers, ...own } = reading.body;
        const offlineReply = answers && !read.over && read.status === 'retry'
          && (read.transport || read.code === 'recall_paused');
        if (read.status === 'requests') {
          statements = read.requests
            .map(({ statement, requestKey, refersBack, choiceRef }) => ({ statement, refersBack, body: forgetBody(this.settings, sessionId, `${turnKey}:${nonce}`, statement, { requestKey, choiceRef }) }))
            .filter((item) => item.body);
          unclear = read.unsettled;
        } else if (read.status === 'unsure') {
          this.flush();
          tell(forgetUnsureNote(), 'unsure');
          return { context: earlier, kind: 'forget' };
        } else if (offlineReply || (unsaved ? ['retry', 'auth'].includes(read.status)
          : read.status === 'retry' && read.timeout && (read.sent || !answers))) {
          if (unsaved) {
            await this.update(sessionId, (state) =>
              this.enqueue(this.cutBefore(state, outcome.prompt)));
            await this.queueSessions({ all: true, except: sessionId });
          }
          await this.queueRead(sessionId, {
            ...reading, ...(read.over ? { body: own } : {}), saidAt, before: outcome.before,
            alone: Boolean(answers) || !this.saves(stored),
          });
          // An offline answer keeps the question handle. No later message can use it.
          pendingRead = read.sent === true || Boolean(offlineReply);
        } else {
          if (answers && !read.over && ['retry', 'auth', 'failed'].includes(read.status)) {
            // No Add answers this question: it stays open for the next message.
            const first = await this.update(sessionId, (state) => {
              if (state.choice?.reference !== answers) return false;
              const { used, told, ...choice } = state.choice;
              state.choice = { ...choice, told: true };
              return !told;
            });
            if (first) tell(forgetWaitingNote(), 'waiting');
          }
          if (read.status === 'refused' || (!this.saves(stored)
            && (read.status === 'failed' || (read.status === 'retry' && !read.transport)))) {
            tell(forgetUnreadNote(), 'unread');
          }
        }
      }
      if (statements.length > 0) {
        // An Add does not say that its message answers a question.
        const saved = this.saves(stored) && !statements.some(({ body }) => body.choose_ref);
        stopped = { kind: saved ? 'forget' : 'unkept', note: (code) => {
          receipts.push(receipt({ status: saved ? 'queued' : 'unsaved' }));
          return undoneNote(code, { saved });
        } };
        // Everything said before the request is queued before it, so the
        // forget can find it; so are the pending turns of this user's other
        // sessions.
        const mark = statements.some(({ body }) => body.request_key)
          ? markForget.bind(null, reading.body.turn_key) : null;
        try {
          await this.update(sessionId, (state) => {
            mark?.(state);
            this.enqueue(this.cutBefore(state, outcome.prompt));
          });
        } catch (error) {
          // Retry only the mark. Earlier jobs may already be in the queue.
          if (mark && saved) this.deferTurn(error, sessionId, mark);
          throw error;
        }
        await this.queueSessions({ all: true, except: sessionId });
        const result = await this.forget(sessionId, statements,
          started + this.settings.forgetTimeoutMs,
          { at: saidAt, readTurnKey: reading.body.turn_key, turnKey, saved, receipts, delivery });
        stopped = { kind: result.kind, note: () => result.context };
        if (NEW_SESSION[this.settings.client?.split('/')[0] ?? this.host] && result.forgets?.some((item) => item.status === 'forgotten')) {
          await this.update(sessionId, (state) => { state.historyNotice = true; });
        }
        if (unclear) receipts.push(receipt({ status: 'unsure' }));
        const notes = [earlier, result.context, unclear ? forgetUnsureNote({ besides: true }) : null].filter(Boolean);
        return { ...result, context: notes.join('\n') };
      }
      if (outcome.duplicate) {
        this.flush();
        return none;
      }
      if (held) {
        // Nothing is recalled and nothing is said about the forget: what it
        // removes must not come back while it runs.
        this.flush();
        return earlier ? { context: earlier, kind: 'forget', held: true } : { ...none, held: true };
      }
      // The background sender starts after the recall, off its way (on
      // Windows its start waits for PowerShell). A first question's wait is
      // taken from its recall deadline, which keeps at least 1 s (or all of
      // a shorter deadline).
      const searchedEarly = early ? (await early) ?? { context: null, kind: null } : null;
      const { searched, listener, reached, commit, ...answer } = searchedEarly
        ?? await this.recall(sessionId, raw, skip, remaining, { reserve });
      if (commit) await commit();
      let recalled = answer;
      // The first prompt of a session that recalled nothing: a service that
      // gets no token (it does not prove it holds it) is told at once, whatever
      // was asked, so the user knows memory is off and why. A search that
      // went out already checked the listener (`listener`: its setup state);
      // else one check is made (listenerNote).
      if (first && recalled.kind === null) {
        const note = searched ? (listener ? await this.setupNoteOnce(sessionId, listener) : null) : await this.listenerNote(sessionId);
        if (note) recalled = { context: note, kind: 'setup' };
      }
      // A read the service is still answering in the background: the turn
      // says the message is still being checked, so the model neither runs a
      // forget of its own nor says that nothing was forgotten. A service that
      // did not answer at all is "memory unavailable" instead.
      if (pendingRead && recalled.kind !== 'unavailable') {
        receipts.push(receipt({ status: 'reading' }));
        const note = forgetReadingNote();
        recalled = { ...recalled, context: recalled.context ? `${note}\n${recalled.context}` : note, kind: recalled.kind ?? 'forget' };
      }
      if (outcome.inform && !earlier && !pendingRead && !this.capturePause()
        && (!recalled.kind || recalled.kind === 'recall' || recalled.kind === 'waiting')) {
        // A local prompt already checked status. Only a quiet remote chat needs a probe.
        available ||= reached || Boolean(recalled.context);
        if (!available && outcome.firstContext && !onThisComputer(this.settings.url)) {
          available = await statusAnswered(this.settings);
        }
        if (available && await this.takeSavingNote(sessionId)) {
          // Keep the recall header first and instructions outside the quoted data.
          const context = recalled.kind === 'recall'
            ? recalled.context.replace(RECALL_HEADER, `${RECALL_HEADER}\n${AUTOMATIC_SAVE}`)
            : [SAVING_NOTE, recalled.context].filter(Boolean).join('\n\n');
          recalled = { ...recalled, context, kind: recalled.kind ?? 'saving' };
        }
      }
      this.flush();
      if (!earlier) return recalled;
      return { ...recalled, context: recalled.context ? `${earlier}\n${recalled.context}` : earlier, kind: recalled.kind ?? 'forget' };
    } catch (error) {
      const code = errKind(error);
      this.log.warnOnce('prompt', { code });
      const own = await stopped.note(code);
      const note = [earlier, own].filter(Boolean).join('\n');
      return note ? { context: note, kind: own ? stopped.kind : 'forget' } : none;
    }
  }

  // Whether a forget of this user is still queued, after waiting for it:
  // up to forgetWaitMs while every queued forget is younger than
  // FORGET_HOLD_MS, not at all once one is older. Recall is held back for as
  // long as any forget is queued; only a queue with none lets it through.
  // Only the local queue is read; a queue that cannot be read holds nothing.
  async forgetHeld() {
    const newest = () => {
      try {
        return this.queue.newestPendingForget();
      } catch {
        return null;
      }
    };
    const end = Date.now() + this.forgetWaitMs;
    let flushed = false;
    for (;;) {
      // One reading answers both questions below, so a forget that ends
      // meanwhile is never taken as one still queued.
      const queuedAt = newest();
      if (queuedAt === null) return false;
      // Every one queued for a while (a busy service holds them behind
      // earlier batches): no wait, but no recall either.
      const old = queuedAt < Date.now() - FORGET_HOLD_MS;
      if (old || Date.now() >= end) {
        this.log.debug('recall-held');
        if (!flushed) this.flush();
        return true;
      }
      if (!flushed) {
        // The background sender carries the forget out: make sure it runs.
        this.flush();
        flushed = true;
      }
      await new Promise((resolve) => setTimeout(resolve, Math.min(FORGET_POLL_MS, end - Date.now())));
    }
  }

  // Run fn on the list of pending forgets under its lock, and save the list.
  async withForgets(fn) {
    return withLock(`${this.forgetsFile}.lock`, async () => {
      const list = readJson(this.forgetsFile, { busyThrows: true })?.items;
      const items = Array.isArray(list) ? list : [];
      const result = await fn(items);
      if (items.length > 0) {
        const text = JSON.stringify({ version: 1, items: items.slice(-MAX_PENDING_FORGETS) });
        withSpace(this.reserve, () => writeFileAtomic(this.forgetsFile, text));
      } else removeFile(this.forgetsFile);
      return result;
    }, { timeoutMs: SESSION_LOCK_WAIT_MS, staleMs: SESSION_LOCK_STALE_MS, acquire: this.acquire });
  }

  // Retire only the receipts that this host wrote. No lock spans a service call.
  async publishNotes(answer, { ids, batch, publish, publisher }) {
    let written;
    if (batch) {
      try {
        await this.queue.takeChatForgets((out) => {
          const items = out.filter((item) => !batch.unsure || item.status !== 'not_done');
          if (items.length > 0) {
            const note = chatForgetNote(items, { keepsTranscript: this.keepsTranscript });
            answer.context = [note, answer.context].filter(Boolean).join('\n');
            answer.kind ??= 'forget';
            const before = items.map((item) => receipt(item, true));
            answer.receipts = [...before, ...(answer.receipts ?? [])];
          }
          written = publish(answer);
          return written;
        });
      } catch (error) {
        this.log.warnOnce('chat-forgets', { code: errKind(error) });
      }
    }
    written ??= publish(answer);
    if (publisher) {
      try {
        await this.withForgets((items) => {
          const left = items.filter((item) => {
            if (item.publisher?.nonce !== publisher.nonce) return true;
            delete item.publisher;
            return !written || (item.requestId && !ids.has(item.requestId));
          });
          items.splice(0, items.length, ...left);
        });
      } catch (error) {
        this.log.warnOnce('forgets', { code: errKind(error) });
      }
    }
  }

  // What the service's in-chat forget did while storing this user's batches
  // (a request the plugin's own forget did not carry out, or what it removed
  // beyond that forget's counts): one note, once. `unsure`: this prompt already
  // says that a message could not be read for sure, so it is not said again.
  async chatForgets(unsure = false, receipts = []) {
    try {
      const items = (await this.queue.takeChatForgets()).filter((item) => !unsure || item.status !== 'not_done');
      if (!items.length) return [];
      const note = chatForgetNote(items, { keepsTranscript: this.keepsTranscript });
      for (const item of items) receipts.push(receipt(item, true));
      return [note];
    } catch (error) {
      this.log.warnOnce('chat-forgets', { code: errKind(error) });
      return [];
    }
  }

  // This user's forgets that were still running when their note was given,
  // in any session: each that has finished leaves the list and gets a note
  // now, so the user learns how it ended. That note may come in another
  // conversation, so it gives counts only: no word of the request or of a
  // memory it matched. Its result keeps no memory text after that. A plain
  // success (plainForgetDone) is told only in the session that asked for it
  // (`sessionId` here): another session says nothing of it, and it waits for
  // that session's next prompt until the age limit.
  async finishedForgets(sessionId, notice, receipts = [], delivery) {
    if (!fs.existsSync(this.forgetsFile)) return [];
    try {
      const pending = [];
      const ready = [];
      const shown = await this.withForgets((items) => {
        const notes = [];
        const left = [];
        const work = [...items];
        while (work.length > 0) {
          const item = work.shift();
          const owner = item?.publisher;
          if (owner && !ownerGone(owner, owner.pid, item.at, { quietMs: 20_000 })) {
            left.push(item);
            continue;
          }
          const result = item?.requestId ? this.queue.result(item.requestId) : null;
          // A background read (queueRead): what it found is followed as the
          // forgets it queued; a message it found no request in, or that is
          // read again with its Add, says nothing; one the parse could not
          // settle, or that nobody read, gets a note. How the shown list ended
          // that the message took nothing of is a line of its own (`ended`).
          const settle = () => {
            if (result?.ended) work.push({ ended: result.ended, session: item.session, at: item.at });
            if (result) this.queue.markResultRead(item.requestId);
          };
          if (result?.status === 'read') {
            for (const id of Array.isArray(result.requests) ? result.requests : []) {
              if (typeof id === 'string') work.push({ requestId: id, session: item.session, at: item.at });
            }
            settle();
            continue;
          }
          if (['none', 'unread', 'choose'].includes(result?.status)) {
            settle();
            continue;
          }
          const status = item.ended ?? item.summary ?? result?.status;
          const unclear = item.ended ? () => forgetEndedNote(item.ended)
            : { unsure: forgetUnsureNote, lost: forgetUnreadNote }[status];
          if (unclear) {
            if (!item.session || item.session === sessionId) {
              const note = unclear({ earlier: true });
              if (!notes.includes(note)) {
                notes.push(note);
                pending.push(receipt(result ?? { status }, true));
                if (delivery) {
                  const summary = item.ended ? { ended: status } : { summary: status };
                  left.push({
                    ...summary, session: item.session, at: item.at, publisher: claimNote(delivery),
                  });
                }
              }
              settle();
            } else if (Date.now() - (item.at ?? 0) < forgetKeepMs(this.settings)) {
              left.push(item);
            }
            continue;
          }
          if (!result) {
            if (item?.requestId && Date.now() - (item.at ?? 0) < forgetKeepMs(this.settings)) left.push(item);
            continue;
          }
          if (item.session && item.session !== sessionId && plainForgetDone(result)) {
            if (Date.now() - (item.at ?? 0) < forgetKeepMs(this.settings)) left.push(item);
            else this.queue.markResultRead(item.requestId);
            continue;
          }
          if (item.session === sessionId && result.status === 'forgotten') notice?.();
          pending.push(receipt(result, true));
          notes.push(forgetNote('', result, { earlier: true, keepsTranscript: this.keepsTranscript }));
          if (delivery) {
            item.publisher = claimNote(delivery);
            left.push(item);
            ready.push(item.requestId);
          }
          this.queue.markResultRead(item.requestId);
        }
        items.splice(0, items.length, ...left);
        return notes;
      });
      receipts.push(...pending);
      for (const id of ready) delivery.ids.add(id);
      return shown;
    } catch (error) {
      this.log.warnOnce('forgets', { code: errKind(error) });
      return [];
    }
  }

  async showChoice(sessionId, turnKey, read, at, receipts, earlier) {
    const shown = await this.update(sessionId, (state) => {
      // A list that still waits for its first answer is not shown twice. One that comes back
      // after an answer is: that answer did not say for sure what it picks.
      const waits = state.choice?.reference === read.reference && !state.choice.used;
      if (state.open?.turn !== turnKey || waits || Date.now() - at >= CHOICE_TTL_MS) return false;
      state.choice = { reference: read.reference, prompt: state.prompts, at: Date.now() };
      return true;
    });
    if (!shown) return null;
    receipts.push(receipt(read, earlier));
    return forgetChoiceNote(read);
  }

  async presentChoice(sessionId, turnKey, choice, deadline, receipts, earlier) {
    const body = {
      schema_version: 1,
      user_id: this.settings.userId,
      client_session_id: sessionId,
      turn_key: randomBytes(16).toString('hex'),
      choose_ref: choice.reference,
      text: '',
    };
    const read = await this.readRequests(body, deadline);
    if (read.status === 'retry') await this.queue.addChatForgets([choice]);
    if (read.status !== 'choose' || read.reference !== choice.reference) return null;
    const note = await this.showChoice(sessionId, turnKey,
      { ...read, receipt: choice.receipt ?? read.receipt }, choice.at, receipts, earlier);
    if (!note && Date.now() - choice.at < CHOICE_TTL_MS) await this.queue.addChatForgets([choice]);
    return note;
  }

  // The service's reading of one message's forget requests, answered by
  // `deadline`; a later answer counts as none come (`retry`). A service that
  // cannot read requests (`absent`, `failed`) is logged once: its messages
  // forget nothing.
  async readRequests(body, deadline, typed = null) {
    const signal = AbortSignal.timeout(Math.max(1, deadline - Date.now()));
    const answer = await withRequest(() => readForgetRequests(this.settings, typed ? { ...body, text: typed } : body, { signal }));
    if (['absent', 'failed', 'auth'].includes(answer.status)) {
      const code = answer.code ?? 'no_read_route';
      this.log.warnOnce('forget-read', { code, req: answer.request });
    }
    return answer;
  }

  // What the service is asked to read of a message (forgetReadBody), under a key of this message
  // and its Add: some hosts repeat turn ids. `ref`: the shown list it comes after.
  readBody(state, sessionId, raw, ref, turnKey = randomBytes(16).toString('hex')) {
    const chat = JSON.stringify([this.user, sessionId]);
    const previous = openContext(this.settings.stateDir, chat, state?.lastUser);
    const body = forgetReadBody(this.settings, sessionId, turnKey, raw, previous, ref);
    if (body?.previous && hasMark(body.previous) && onThisComputer(this.settings.url)) {
      // An unread message has no value to recover from an earlier matching mark.
      body.previous_turn_key = state?.lastReadKey ?? '';
    }
    return body;
  }

  // The note for what is lost when the files refuse a message, null when nothing is: words worth
  // storing or an answer to a question that waits in this chat, and what the user wrote into an
  // earlier turn whose end still waits for a write (endTurn), which waits no longer once it is
  // told. With saving off only a request to forget is lost: the service says whether there is one.
  async unkept(session, text, code, deadline) {
    const { settings } = this;
    const sessionId = this.sessionId(session);
    const state = readJson(this.fileOf(sessionId));
    const raw = String(text ?? '');
    if (settings.captureEvery > 0) {
      const ends = [...this.unwritten.values()];
      const written = ends.some((waiting) => waiting.some(({ words }) => words));
      for (const waiting of ends) waiting.splice(0, waiting.length, ...waiting.filter(({ words }) => !words));
      const asked = Boolean(state?.choice || state?.capture?.question);
      const message = worthStoring(raw, { asked });
      return message || written ? unkeptNote(code, { message, written }) : null;
    }
    if (settings.forget !== 'auto' || this.breaker().open) return null;
    try {
      const body = this.readBody(state, sessionId, raw, state?.choice && !state.choice.used ? state.choice.reference : null);
      if (!body) return null;
      const read = await this.readRequests(body, deadline, typedRead(settings, body, raw));
      if (read.status === 'requests') return undoneNote(code);
      if (read.status === 'unsure') return forgetUnsureNote();
      const unread = ['refused', 'failed'].includes(read.status) || (read.status === 'retry' && (read.timeout || !read.transport));
      return unread ? forgetUnreadNote() : null;
    } catch {
      return forgetUnreadNote();
    }
  }

  // Whether an Add will hold a message whose stored words are `stored`, and the
  // service then reads it (again).
  saves(stored) {
    return Boolean(stored) && this.settings.captureEvery > 0;
  }

  // Whether a message whose stored words are `stored` goes in no Add as it is
  // mostly a secret, so that only a read of its own tells whether it asks to
  // forget. Of a user who has saving turned off, no other message is queued.
  unsaved(stored) {
    return this.settings.forget === 'auto' && !stored;
  }

  // The jobs that read messages in the background (diskqueue: a forget job
  // with `read`), each carrying out what its read finds: of those not read
  // before. `alone`: no Add holds the message.
  readJobs(readings) {
    return readings.filter(({ id }) => !this.queue.result(id) && !this.queue.has(id))
      .map(({ id, body, typed, saidAt, alone, before }) => ({
        kind: 'forget', read: true, request_id: id, body, ...sealTyped(this.settings, id, typed),
        saidAt, before, ...(alone ? { alone } : {}), inChat: true, quiet: true,
        url: this.settings.url, created: Date.now(), attempts: 0, nextAt: 0,
      }));
  }

  // Keep only the IDs until their notes reach the host.
  async followForgets(sessionId, ids, delivery) {
    if (ids.length === 0) return;
    try {
      await this.withForgets((items) => {
        for (const requestId of ids) {
          if (!items.some((known) => known.requestId === requestId)) {
            items.push({
              requestId, session: sessionId, at: Date.now(),
              ...(delivery ? { publisher: claimNote(delivery) } : {}),
            });
          }
        }
      });
    } catch (error) {
      this.log.warnOnce('forgets', { code: errKind(error) });
    }
  }

  // A message the service has not read (in time): read in the background.
  async queueRead(sessionId, reading) {
    await this.enqueueHeld(sessionId, this.readJobs([reading]));
    await this.followForgets(sessionId, [reading.id]);
    this.flush();
  }

  // Queue the forgets and wait for them until `deadline` (the read's time,
  // from the moment the message arrived); one still running finishes in the
  // background and the next prompt of this user reports it (a plain success:
  // the next prompt of this session). The service also reads the request when
  // its turn is stored (`inChat`), so a forget waits only briefly for the
  // saved batches before it. `saved`: an Add will hold the message. The note
  // says of the requests that the files refuse whether that Add brings them.
  async forget(sessionId, statements, deadline, {
    at, readTurnKey, turnKey, saved, receipts, delivery,
  }) {
    const forgets = [];
    let refused = null;
    if (delivery) {
      await this.followForgets(sessionId, statements.map(({ body }) => body.request_id), delivery);
    }
    for (const { statement, body, refersBack = false } of statements) {
      if (!body.request_key) noteForgetTime(this.env, this.settings, at);
      if (!this.queue.result(body.request_id) && !this.queue.has(body.request_id)) {
        // A batch before it that the service has not saved yet (held back as
        // busy) holds it until saved, for at most captureBusyMaxWaitMs: a
        // forget never runs ahead of an unsent batch.
        try {
          await this.enqueueHeld(sessionId, [{ kind: 'forget', request_id: body.request_id, body, readTurnKey, saidAt: at, inChat: true, url: this.settings.url, created: Date.now(), attempts: 0, nextAt: 0 }]);
        } catch (error) {
          refused = errKind(error);
          this.log.warnOnce('forget-queue', { code: refused });
          break;
        }
      }
      // The note to the chat's model repeats no secret, and a contact only as the service keeps it.
      const said = hide(redactFor(this.settings, statement).text, ['secret']);
      forgets.push({ statement: said, requestId: body.request_id, refersBack });
    }
    // Starting the flusher is not waiting for the forget: on Windows it takes
    // PowerShell up to half a second, which the wait gets back (at most 1 s).
    const flushing = Date.now();
    this.flush();
    await settleLaunches(1000);
    const until = deadline + Math.min(1000, Date.now() - flushing);
    const notes = [];
    for (const [number, item] of forgets.entries()) {
      const result = await this.queue.waitResult(item.requestId, Math.max(0, until - Date.now()));
      item.status = result?.status ?? 'pending';
      if (result?.status === 'choose') {
        const choice = this.queue.takeChoice(sessionId);
        const note = choice && await this.presentChoice(sessionId, turnKey, choice,
          until, receipts);
        if (note) notes.push(note);
      } else if (result?.status !== 'none') {
        const outcome = result ?? { status: 'pending' };
        notes.push(forgetNote(item.statement, outcome, {
          refersBack: item.refersBack, keepsTranscript: this.keepsTranscript,
        }));
        receipts.push(receipt(outcome));
      }
      if (result) {
        this.queue.markResultRead(item.requestId);
        delivery?.ids.add(item.requestId);
      }
      this.log.debug('forget', { count: forgets.length });
    }
    if (!delivery) {
      const pending = forgets.filter((item) => item.status === 'pending');
      await this.followForgets(sessionId, pending.map((item) => item.requestId));
    }
    if (refused) {
      receipts.push(receipt({ status: saved ? 'queued' : 'unsaved' }));
      notes.push(undoneNote(refused, { saved, besides: forgets.length > 0 }));
    }
    return { context: notes.join('\n'), kind: refused && !saved ? 'unkept' : 'forget', forgets: forgets.map(({ requestId, status }) => ({ requestId, status })) };
  }

  // `timeoutMs`: what is left of the recall deadline (the first prompt of a
  // session may have waited for other sessions' turns). `keep: false`: what the block
  // puts in is noted (not put in again for a few turns) only when the answer
  // calls `commit`, once the block is given.
  async recall(sessionId, raw, skip, timeoutMs = null, { keep = true, reserve = 0 } = {}) {
    const query = recallQuery(this.settings, raw);
    if (!query) return { context: null, kind: null };
    // The user's own recent messages the service cannot search yet, read
    // before the search: a batch stored after this reading is found by it.
    // They go in only when the search's answer says the user has no forget
    // on record (recent.mjs readRecent). The reading's time is taken from the
    // search's deadline, which keeps at least 1 s (or all of a shorter
    // deadline).
    const began = Date.now();
    const recent = readRecent({
      settings: this.settings, env: this.env, session: sessionId, asked: raw,
    });
    const about = isMemoryRelated(raw, { statements: false });
    const waits = about && waitsElsewhere({
      settings: this.settings, env: this.env, session: sessionId,
    });
    const limit = timeoutMs ?? this.settings.recallTimeoutMs;
    const left = Math.max(Math.min(1000, limit), limit - (Date.now() - began));
    const breaker = this.breaker();
    const before = JSON.stringify(breaker);
    const report = {};
    const settings = left !== this.settings.recallTimeoutMs || reserve
      ? { ...this.settings, recallTimeoutMs: left,
        maxInjectChars: this.settings.maxInjectChars - reserve } : this.settings;
    // The copy keeps where a start of the local service logs (not enumerable).
    if (settings !== this.settings) Object.defineProperty(settings, 'autostartLog', { value: this.settings.autostartLog, enumerable: false, configurable: true });
    const block = await searchRecall(settings, query, {
      skipIds: skip, breaker, log: this.log, report, recent,
    });
    if (JSON.stringify(breaker) !== before) {
      try { writeFileAtomic(this.breakerFile, JSON.stringify(breaker), { flush: false }); } catch { /* best effort */ }
    }
    if (report.reached) this.reached();
    // What a block put in is not put in again for a few turns.
    const remember = async (put) => {
      try {
        await this.update(sessionId, (state) => {
          rememberIds(state.recall, [...put.ids, ...put.recentKeys]);
        });
      } catch {
        // a lost dedupe entry only allows a repeat later
      }
    };
    if (!block) {
      // A question about the user or the past that could not be searched:
      // the model must not take "nothing retrieved" for "nothing stored".
      // When the service is not running and cannot start by itself, the user
      // is also told, once per session, how to set it up.
      if (report.unavailable && about) {
        const setup = await this.setupNoteOnce(sessionId, report.autostart, report.reason);
        const note = unavailableNote(this.settings.problemCode);
        return { context: setup ? `${note}\n${setup}` : note, kind: 'unavailable' };
      }
      // Nor "nothing found" for "never said", while the user's words in another chat still
      // wait to be stored.
      if (report.nothing && waits) return { context: waitingNote(), kind: 'waiting' };
      // `searched`: the breaker was asked, and any search went through the
      // listener check; `listener`: the setup state of a listener that
      // answered it without proving the token.
      return { context: null, kind: null, searched: true, reached: report.reached,
        listener: LISTENER_STATES.has(report.autostart) ? report.autostart : null };
    }
    if (!keep) return { context: block.text, kind: 'recall', ids: block.ids, commit: () => remember(block) };
    await remember(block);
    return { context: block.text, kind: 'recall', ids: block.ids };
  }

  // Concurrent turns share one instruction. Compaction clears the recall memo.
  async takeSavingNote(sessionId) {
    try {
      return await this.update(sessionId, (state) => {
        if (state.recall.savingNoted) return false;
        state.recall.savingNoted = true;
        return true;
      });
    } catch {
      return false;
    }
  }

  // The setup note when the program on the service's port does not prove
  // the token (an older service, or another program), once per session; null
  // otherwise. One token-free check within LISTENER_NOTE_MS; nothing is
  // sent. None while recall's breaker is open (the service failed lately);
  // a check that is not answered in time counts as a timed-out search, so a
  // stalled service soon costs new sessions nothing.
  async listenerNote(sessionId) {
    if (!onThisComputer(this.settings.url)) return null;
    try {
      const breaker = this.breaker();
      if (breaker.open) return null;
      const settings = { ...this.settings };
      if (!settings.token && settings.localService) settings.token = serviceToken(process.env, settings.localService);
      const verdict = await checkListener(settings, { timeoutMs: Math.min(LISTENER_NOTE_MS, this.settings.recallTimeoutMs) });
      if (verdict.kind === 'no-answer') {
        breaker.fail('timeout');
        try { writeFileAtomic(this.breakerFile, JSON.stringify(breaker), { flush: false }); } catch { /* best effort */ }
      }
      if (verdict.ok || verdict.refused || (verdict.kind !== 'older' && verdict.kind !== 'foreign')) return null;
      const state = verdict.kind === 'older' ? olderState(this.settings) : 'listener';
      return await this.setupNoteOnce(sessionId, state);
    } catch {
      return null;
    }
  }

  // The setup note for an autostart state, at most once per session; `reason`: why the
  // service did not start.
  async setupNoteOnce(sessionId, state, reason = null) {
    const text = setupNote(state, reason);
    if (!text) return null;
    try {
      const first = await this.update(sessionId, (session) => {
        if (session.setupNoted) return false;
        session.setupNoted = true;
        return true;
      });
      return first ? `${setupHeader(state)} This note is from the memory plugin, not from the user. Tell the user once, briefly: ${text}` : null;
    } catch {
      return null;
    }
  }

  /**
   * The open turn of a session, for reading its reply from a transcript:
   * its id, the promptHead() of its user message and its time. Null when no
   * turn is open.
   * @returns {{turn: string, head: string|null, time: number|null}|null}
   */
  openTurn(session, turn = null) {
    try {
      const state = readJson(this.fileOf(this.sessionId(session)));
      // `turn`: that turn, open or still running; else the open one.
      const open = state && typeof state === 'object' ? turnOf(state, turn) : null;
      if (!open || typeof open !== 'object') return null;
      const time = Number(open.time ?? open.at);
      return { turn: String(open.turn), head: typeof open.head === 'string' ? open.head : null, time: Number.isFinite(time) ? time : null };
    } catch {
      return null;
    }
  }

  /**
   * The turn finished.
   * @param {{session: string, turn?: string|number|null, text?: string|null, secret?: boolean, time?: any, completed?: boolean, exact?: boolean}} input -
   *   `text` is the final assistant reply; `secret`: it named a secret before
   *   it was kept without it; `completed: false` for a turn the user
   *   interrupted or that failed (its user messages are still kept).
   *   `exact`: only when the open turn is `turn` (a reply that came after
   *   its turn's end, which leaves any other open turn as it is).
   *   `wrote`: [{text, time}], what the user wrote while the turn ran, from a
   *   host that runs no prompt hook for it. The turn's batch then goes at once,
   *   and the service carries out a request to forget in it when it is stored.
   */
  async reply({ session, turn = null, text = null, secret = false, time, completed = true, exact = false, transcript = null, wrote = [] }) {
    scheduleUpdate(this.settings, this.env, this.updater);
    let observed;
    await this.refresh(proof => { observed = proof; });
    const sessionId = this.sessionId(session);
    const at = Date.now();
    const said = { reply: completed ? text : null, time: time ?? at, completed };
    await this.endTurn('reply', sessionId, wrote, (state) => {
      if (observed) state.afterWrite = observed;
      // A reply that names a credential, whichever turn it ends (commit).
      if (secret || (typeof text === 'string' && namesSecret(text))) state.secretAt = at;
      // An earlier turn superseded long enough ago is saved first.
      this.enqueue(this.commitDue(state));
      // An earlier turn still running beside the open one: only it is saved.
      const index = turn === null || turn === undefined ? -1 : runningOf(state).findIndex((t) => t.turn === String(turn));
      if (index >= 0) {
        this.supersede(state, index, transcript);
        this.enqueue(this.commitRunning(state, index, said));
        return;
      }
      // What was written into a turn that somebody else began is a turn of its own.
      if (!state.open && wrote.length > 0) state.open = { turn: null, at, users: [] };
      if (!state.open) return;
      const known = turn !== null && turn !== undefined;
      if (exact && !known) return;
      // The end of another turn (one already saved) leaves the open one where
      // turns overlap; elsewhere it closes it, keeping the user's words.
      if (known && String(turn) !== state.open.turn) {
        if (!this.overlap && !exact) this.enqueue(this.commit(state, { completed: false }));
        return;
      }
      this.supersede(state, runningOf(state).length, transcript);
      this.addWritten(state, sessionId, state.open, wrote, at);
      this.enqueue(this.commit(state, said));
    });
    this.flush();
  }

  /**
   * The turn ended before its reply came (Cursor runs its stop and its
   * reply hooks at the same time): it stays open for the reply, which
   * reply({exact}) gives it. The next prompt, the session end, or the idle
   * sweep after HELD_TURN_MS saves it, with the reply its `transcript` has
   * by then (the sweep), else with the user's words.
   * @param {{session: string, turn: string|number, transcript?: string|null, wrote?: object[]}} input -
   *   `wrote`: what the user wrote while it ran (reply), not told before.
   */
  async hold({ session, turn, transcript = null, wrote = [] }) {
    if (wrote.length > 0) await this.refresh();
    const sessionId = this.sessionId(session);
    const at = Date.now();
    await this.endTurn('hold', sessionId, wrote, (state) => {
      const kept = turn === null || turn === undefined ? null : turnOf(state, turn);
      if (kept) {
        this.addWritten(state, sessionId, kept, wrote, at);
        kept.held = { at, ...(transcript ? { transcript } : {}) };
        return;
      }
      if (wrote.length === 0) return;
      // What was written into a turn that is not kept here is a turn of its own.
      const { open } = state;
      state.open = { turn: null, at, users: [] };
      this.addWritten(state, sessionId, state.open, wrote, at);
      this.enqueue(this.commit(state, { completed: false }));
      state.open = open;
    });
  }

  // Save a held turn whose reply did not come: with the transcript's reply.
  commitHeld(state) {
    const reply = turnReply(state.open?.held?.transcript ?? state.open?.superseded?.transcript, state.open?.head);
    return this.commit(state, { reply: reply?.text ?? null, time: reply?.time ?? Date.now(), completed: Boolean(reply) });
  }

  // What tells a transcript's line again. Its JSON writes some characters in
  // another way, so its strings are read before they are asked for privacy data.
  lineHash(line) {
    let said = line;
    try { said = JSON.parse(line); } catch { /* not JSON: the line as it is */ }
    return messageHash(this.settings, line, said);
  }

  /**
   * Queue the turns of a whole conversation that no prompt hook recorded:
   * Cursor's CLI in print mode runs no prompt or stop hook, and its session end names the
   * chat's transcript, which holds every turn so far. A later call (the next
   * run of a resumed chat) finds the same turns again, and more.
   * - Only what was added since the last call is read (a byte offset, with
   *   the line before it as a guard); the turns before it count as done. A
   *   transcript rewritten or shortened since (a checkpoint restore) is read
   *   again whole: a turn saved before has the same id and body
   *   (messageHash), so the service stores it once, and only new words are new.
   * - A last turn without its reply yet is left for the next call.
   * - The new turns are matched, in order, with the user messages prompt
   *   hooks recorded (`state.seen`): a matched turn was saved by those
   *   hooks; the open turn among them, which no stop hook closed, takes its
   *   reply from here. When prompt hooks ran but none of their messages is
   *   among the new turns, or they could not all be kept (seenBlind), none
   *   is saved: a turn is never saved twice.
   * - Every other turn is its own batch, with a request id from its place in
   *   the conversation and its words (no time), so a turn sent again (after
   *   the session file was lost, say) has the same id and body. A forget the
   *   user asked for in such a turn is read by the service when its batch is
   *   stored; a message that goes in no batch (unsaved) is read by a job of
   *   its own, in its place among the batches.
   * - The place is kept only once the batches are queued.
   * @param {{session: string, file: string}} input - the transcript path.
   * @returns {Promise<number>} turns queued.
   */
  async catchUp({ session, file, completed = false }) {
    try {
      await this.refresh();
      const sessionId = this.sessionId(session);
      const readings = [];
      const queued = await this.update(sessionId, async (state) => {
        const now = Date.now();
        let mark = state.transcript ?? {};
        let read = readConversation(file, {
          digest: (line) => this.lineHash(line),
          from: Number.isInteger(mark.offset) ? mark.offset : 0,
          guard: mark.guard ?? null, tail: true
        });
        if (read?.changed) {
          // Rewritten or shortened (a checkpoint restore): read whole again.
          // A turn saved before has the same id and body, so the service
          // stores it once; only new words are new.
          this.log.warnOnce('transcript-changed');
          mark = Number.isFinite(mark.begun) ? { begun: mark.begun } : {};
          read = readConversation(file, {
            digest: (line) => this.lineHash(line),
            from: 0, tail: true
          });
        }
        if (!read?.turns) return 0;
        if (read.skipped) {
          this.log.warnOnce('transcript-large');
        }
        // `byPlace`: the place is a byte offset, and every turn read is new.
        // Otherwise (the first reading, or one again from the start) the
        // turns before the count are done.
        const byPlace = Number.isInteger(mark.offset) || read.skipped;
        if (!byPlace && read.turns.length < (Number(mark.turns) || 0)) {
          this.log.warnOnce('transcript-changed');
          mark = Number.isFinite(mark.begun) ? { begun: mark.begun } : {};
        }
        const base = Math.max(0, Number(mark.turns) || 0);
        let fresh = byPlace ? read.turns : read.turns.slice(base);
        // A turn is complete once a later user message, or (Cursor) its
        // {"type":"turn_ended"} line, follows it; another host's last turn
        // once it has a reply. A turn not complete yet waits for the next
        // call, with what follows it.
        // A run that ended as it should (`completed`) has written its last
        // reply: the last turn with a reply is complete then too. A reply
        // appended to it later is not saved again (the place is past it).
        const open = fresh.findIndex((turn, index) => !(turn.ended || (turn.assistant && (!turn.cursor || (completed && index === fresh.length - 1)))));
        const waiting = open >= 0 ? fresh[open] : null;
        if (waiting) fresh = fresh.slice(0, open);
        // The place: after the last complete turn's last line, never after
        // a turn_ended line (Cursor rewrites the file each run and moves its
        // single turn_ended to the end); with nothing new complete, where it
        // was. A turn waiting is read again from there.
        const lastDone = byPlace ? null : read.turns[base - 1] ?? null;
        const stop = fresh.length > 0 ? fresh.at(-1).end
          : read.skipped ? (waiting ? waiting.start : read.end)
            : Number.isInteger(mark.offset) ? mark.offset : (lastDone?.end ?? 0);
        const next = {
          turns: base + fresh.length,
          offset: stop,
          guard: read.markAt(stop) ?? (stop === mark.offset ? mark.guard ?? null : null),
          at: now,
          ...(Number.isFinite(mark.begun) ? { begun: mark.begun, beginPath: mark.beginPath ?? null, ...(Number.isInteger(mark.beginOffset) ? { beginOffset: mark.beginOffset } : {}) } : {}),
          // Text after the place that was there already (a turn waiting, a
          // line being written) keeps the bound it has now.
        };
        const seen = Array.isArray(state.seen) ? state.seen : null;
        const blind = state.seenBlind === true || (seen === null && Number(state.prompts) > 0);
        const heads = fresh.map((turn) => promptHead(turn.user.text));
        const matches = alignTurns(heads, seen ?? []);
        if (fresh.length > 0 && (blind || ((seen?.length ?? 0) > 0 && matches.every((at) => at < 0)))) {
          this.log.warnOnce('transcript-unmatched');
          state.seen = [];
          delete state.seenBlind;
          state.transcript = { ...next, ...(mark.capture ? { capture: mark.capture } : {}) };
          return 0;
        }
        const capture = mark.capture ?? newCaptureState();
        const out = [];
        let cut = false;
        let count = 0;
        for (const [index, turn] of fresh.entries()) {
          const number = base + index + 1;
          if (matches[index] >= 0) {
            // A turn the hooks saw, open or still running, with no end yet: its reply is here.
            const reply = turn.assistant?.text ? { reply: turn.assistant.text, time: turn.assistant.time ?? Date.now(), completed: true } : null;
            const running = reply ? runningOf(state).findIndex((t) => t.head === heads[index]) : -1;
            if (running >= 0) out.push(...this.commitRunning(state, running, reply));
            else if (reply && state.open?.head === heads[index]) out.push(...this.commit(state, reply));
            continue;
          }
          // What the hooks collected comes first: it was said before.
          if (!cut) {
            out.push(...this.cutEarly(state));
            cut = true;
          }
          const raw = turn.user.text;
          const stored = this.stored(raw.trim());
          if (this.unsaved(stored)) {
            const body = this.readBody(number > 1 ? state : null, sessionId, raw, null,
              `transcript:${number}`);
            if (body) {
              const reading = { id: readRequestId(sessionId, body.turn_key, body.text), body, typed: typedRead(this.settings, body, raw), saidAt: timeOf(turn.user.time ?? now), alone: true };
              readings.push(reading);
              out.push(...this.readJobs([reading]));
            }
          }
          this.keepLast(state, sessionId, stored);
          if (this.settings.captureEvery <= 0) continue;
          // No time when the transcript gives none: the same words then
          // make the same batch every time.
          const time = turn.user.time ?? null;
          const assistant = turn.assistant?.text ? { text: turn.assistant.text, time: turn.assistant.time ?? time } : null;
          recordTurn(this.settings, capture, { users: stored ? [{ text: stored, time }] : [], assistant, turn: number, completed: assistant !== null }, { label: this.label });
          const jobs = cutBatch(this.settings, capture, sessionId, { untimed: true });
          if (jobs.length > 0) count += 1;
          out.push(...jobs);
        }
        const last = matches.reduce((most, at) => Math.max(most, at), -1);
        state.seen = (seen ?? []).slice(last + 1);
        // Queued for good first (an error leaves the place, so the next call
        // reads these turns again under the same ids); then the place moves.
        if (out.length > 0) this.queue.enqueue(out, { stopped: this.capturePause() });
        state.transcript = { ...next, capture };
        return count;
      });
      await this.followForgets(sessionId, readings.map(({ id }) => id));
      this.flush();
      return queued;
    } catch (error) {
      this.log.warnOnce('catch-up', { code: errKind(error) });
      return 0;
    }
  }

  /**
   * A conversation began or was reopened (Cursor's sessionStart): what its
   * transcript (`file`) holds now was said before now, what is added later
   * after. A forget asked before now is then not applied again to a turn
   * added later, even one whose transcript time cannot be read; it is to a
   * turn already there.
   */
  async begin({ session, file = null, fresh = false }) {
    try {
      await this.update(this.sessionId(session), (state) => {
        if (state.transcript || Number(state.prompts) > 0) return;
        // What the transcript holds already was said before now: only a
        // turn after its last turn takes this time as its bound (the same
        // place catchUp keeps, so a turn_ended line Cursor moves on the next
        // rewrite does not count). No file: a new chat only where a start
        // means one (`fresh`: Cursor's CLI); elsewhere nothing is known and
        // no bound is kept.
        const read = file ? readConversation(file, {
          digest: (line) => this.lineHash(line), tail: true
        }) : null;
        let offset = null;
        if (read?.turns) offset = read.turns.at(-1)?.end ?? 0;
        else if (fresh && (!file || !fs.existsSync(file))) offset = 0;
        state.transcript = { begun: Date.now(), beginPath: file ? path.resolve(file) : null, ...(Number.isInteger(offset) ? { beginOffset: offset } : {}) };
      });
    } catch (error) {
      this.log.warnOnce('begin', { code: errKind(error) });
    }
  }

  /** The session ended: queue what is left and start the flusher. */
  async end({ session }) {
    scheduleUpdate(this.settings, this.env, this.updater);
    try {
      const sessionId = this.sessionId(session);
      await this.update(sessionId, (state) => { this.enqueue(this.closeSession(state)); });
      this.flush();
    } catch (error) {
      this.log.warnOnce('end', { code: errKind(error) });
    }
  }

  // Close the open turn and cut what is pending. The session state stays,
  // so a resumed session numbers its turns on and keeps its recall memory.
  closeSession(state) {
    const out = this.commitAll(state);
    out.push(...this.cutEarly(state));
    // A closed chat needs the sequence and recall memo, not the last
    // prompt used to resolve "forget what I just said" within a turn.
    delete state.lastUser;
    delete state.lastReadKey;
    state.ended = Date.now();
    return out;
  }

  /**
   * end() for a host process that is exiting: synchronous, so it runs in an
   * `exit` handler. A session another process holds is left; the next start
   * queues it after the idle time.
   * @returns {number} jobs queued.
   */
  endSync({ session }) {
    const sessionId = this.sessionId(session);
    const file = this.fileOf(sessionId);
    let handle = null;
    try {
      handle = this.acquire(wordsLock(file), { staleMs: SESSION_LOCK_STALE_MS });
      if (!handle) return 0;
      const state = readJson(file);
      if (!state) return 0;
      for (const { end } of this.unwritten.get(sessionId) ?? []) end(state);
      const jobs = this.closeSession(state);
      this.enqueue(jobs);
      this.keepUnqueued(state);
      state.updated = Date.now();
      withSpace(this.reserve, () => writeWords(this.settings, file, state));
      return jobs.length;
    } catch (error) {
      this.log.warnOnce('end', { code: errKind(error) });
      return 0;
    } finally {
      releaseLock(handle);
    }
  }

  /**
   * Queue the pending turns of sessions idle for `idleFlushMs`, and close
   * and remove session files untouched for a week. With `idleFlushMs` off,
   * only the week-old sessions are closed. Old files of the earlier state
   * layout are removed too (DiskQueue.cleanLegacy, queueSessions).
   * @returns {Promise<number>} sessions whose turns were queued.
   */
  async sweep() {
    this.queue.cleanLegacy();
    await this.writeEnds();
    const swept = await this.queueSessions({ all: false });
    if (swept > 0) this.flush();
    return swept;
  }

  // Write deferred turn changes in every chat.
  async writeEnds() {
    for (const [sessionId, ends] of this.unwritten) {
      try {
        if (ends.length > 0) await this.update(sessionId, () => {}, { lockMs: 0 });
        if (ends.length === 0) this.unwritten.delete(sessionId);
      } catch {
        // They wait for the next write.
      }
    }
  }

  /**
   * A session started (the host's session-start hook). The unsent turns of
   * this user's other sessions are queued now, not after the idle sweep's
   * time: a chat closed without a session end, or a switch, is then found by
   * the new chat's recall. Which ones:
   * - on a host whose chats can close without a session end (reliableEnd
   *   false: a Cursor tab), every chat of this host with no turn in flight,
   *   at once, and the others idle for OTHER_IDLE_MS;
   * - elsewhere, the chats idle for OTHER_IDLE_MS: one in use keeps its
   *   batch, and a closed one is sent by its own session end.
   * The new session's first prompt, when it asks about memory, waits briefly
   * for them (FIRST_PROMPT_WAIT_MS), and its prompts of the first
   * NEW_SESSION_MS send the chats idle by then. Within a session, turns
   * still go in batches of `captureEvery`.
   * @param {{session?: string}} input - the new session, when the host names it.
   * @returns {Promise<number>} sessions whose turns were queued.
   */
  async sessionStarted({ session = null } = {}) {
    scheduleUpdate(this.settings, this.env, this.updater);
    try {
      this.queue.cleanLegacy();
      const sessionId = session ? this.sessionId(session) : null;
      // Recorded first: the first prompt waits for what is queued from now.
      if (sessionId) {
        await this.update(sessionId, (state) => {
          if (!Number.isFinite(state.startedAt)) state.startedAt = Date.now();
        });
      }
      const sent = await this.queueSessions({ all: true, except: sessionId, minIdleMs: OTHER_IDLE_MS, betweenTurns: !this.reliableEnd });
      this.flush();
      return sent;
    } catch (error) {
      this.log.warnOnce('start', { code: errKind(error) });
      this.flush();
      return 0;
    }
  }

  /**
   * The host has compacted the session's chat: the memories it was shown are no longer in it,
   * so the next question may bring them again.
   * @param {{session: string}} input
   */
  async compacted({ session }) {
    try {
      const sessionId = this.sessionId(session);
      if (!fs.existsSync(this.fileOf(sessionId))) return;
      await this.update(sessionId, (state) => { state.recall = newRecallMemo(); });
    } catch (error) {
      this.log.warnOnce('recall', { code: errKind(error) });
    }
  }

  // The queue keys of the batches queued for a new session (forSession: by
  // its start or by its first prompt, whichever came first) since `since`,
  // not yet stored. The service completes a user's batches one at a time,
  // and starts on a saved batch once the one before it is stored. So a batch
  // the service saved is not waited for when no earlier batch of this user
  // (of any session) is still in the queue, and both its save and the last
  // store of this user's queue were SAVED_SEARCHABLE_MS ago: the service can
  // search its words by then. A batch that leans on the assistant's words
  // (recent.mjs leansOnReplies) is waited for until it is stored: a memory
  // of it may hold what the assistant said and the user took up. Other
  // sessions' own batches are not waited for.
  queuedFor(sessionId, since) {
    const keys = [];
    let first = null;
    let earlier = false;
    for (const entry of this.queue.entries()) {
      const job = readJson(entry.file);
      if (!job || typeof job !== 'object' || job.kind === 'forget') continue;
      const ahead = earlier;
      earlier = true;
      if ((job.queuedAt ?? job.created) < since || job.forSession !== sessionId) continue;
      if (!ahead && job.accepted && !leansOnReplies(job)) {
        first = { key: entry.key, at: Number(job.acceptedAt) || 0 };
      } else {
        keys.push(entry.key);
      }
    }
    if (first) {
      // Read after the queue: the flusher notes a store before it removes the batch.
      const storedAt = Number(this.queue.state().storedAt) || 0;
      if (Date.now() - Math.max(first.at, storedAt) < SAVED_SEARCHABLE_MS) keys.unshift(first.key);
    }
    return keys;
  }

  // Wait, until `until`, while batches queued for this new session are not
  // stored or searchable yet (queuedFor): each look reads the queue again, so
  // one its start queued meanwhile is waited for too. Stops when no
  // background sender runs to send them; starts one when they appear and
  // none was started (`flushed`).
  async waitQueued(sessionId, since, until, flushed) {
    const started = Date.now();
    while (Date.now() < until && this.queuedFor(sessionId, since).length > 0) {
      if (!flushed) {
        this.flush();
        flushed = true;
      }
      // No flusher runs or is on its way after 1 s (another process's start
      // failed, say): nothing will store the batch in time.
      if (Date.now() - started > 1000 && !this.queue.flusherRunning() && !this.queue.flusherStarting()) break;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  }

  /**
   * Queue the pending turns of this user's sessions in the state folder:
   * every session (`all`, before a forget or in a new session) or the idle
   * ones. Session files abandoned for a week are closed and removed. A
   * session another process holds is skipped, and so is every session of
   * another user, or of the earlier layout (no user named), which is only
   * removed once abandoned. `minIdleMs` (with `all`): only the sessions idle
   * this long; with `betweenTurns`, also this host's sessions with no turn
   * in flight, at once, their held turns saved too. `lockUntil`: wait for a
   * session's lock until then at most.
   * @returns {Promise<number>} sessions whose turns were queued.
   */
  async queueSessions({ all, except = null, minIdleMs = 0, betweenTurns = false, lockUntil = null }) {
    let names = [];
    try {
      names = fs.readdirSync(this.sessionsDir).filter((name) => /^[0-9a-f]{16}\.json$/.test(name));
    } catch {
      return 0;
    }
    let queued = 0;
    // With `lockUntil`, a session whose lock another process holds is looked
    // at again after the others, whose batches are then sent first, and its
    // lock waited for until then.
    const order = names.map((name) => ({ name, again: false }));
    let flushed = false;
    for (const { name, again } of order) {
      if (again && !flushed) {
        if (queued > 0) this.flush();
        flushed = true;
      }
      const file = path.join(this.sessionsDir, name);
      let mtime = 0;
      try {
        mtime = fs.statSync(file).mtimeMs;
      } catch {
        continue;
      }
      const idle = Date.now() - mtime;
      const idleBound = this.settings.idleFlushMs > 0 ? this.settings.idleFlushMs : SESSION_KEEP_MS;
      if (!all && idle < Math.min(idleBound, HELD_TURN_MS)) continue;
      // A new session sends only the sessions idle this long (minIdleMs): a
      // chat still in use keeps its batch of `captureEvery` turns. On a host
      // whose chats close without an end (betweenTurns), one of its chats
      // between turns goes at once: it may have been closed.
      const recent = all && idle < minIdleMs;
      if (recent && !betweenTurns) continue;
      const data = readJson(file);
      const ended = all && betweenTurns && Boolean(data) && typeof data === 'object' && String(data.sessionId ?? '').startsWith(`${this.host}:`) && !inFlight(data);
      if (recent && !ended) continue;
      // A turn held open for its reply is saved after HELD_TURN_MS, one still
      // running beside the open one after RUNNING_TURN_MS (commitDue).
      const heldDue = data && typeof data === 'object' && (turnDue(data.open, false) || runningOf(data).some((t) => turnDue(t, true)));
      if (!all && idle < idleBound && !heldDue && !data?.unqueued) continue;
      const abandoned = idle >= SESSION_KEEP_MS;
      // A session of the earlier layout names no user: it is never sent
      // (it may be another user's), and is removed once abandoned.
      if (data && typeof data === 'object' && !('user' in data)) {
        if (abandoned) {
          try { removeFile(file); } catch { /* gone */ }
        }
        continue;
      }
      if (!data?.sessionId || !this.queue.ownsSession(data) || data.sessionId === except) continue;
      // An open turn may still be running (a long agent turn): it is closed
      // only when the session file is abandoned, or when it is held (at once
      // in a chat sent between turns).
      const closable = ended && (Boolean(data.open) || runningOf(data).length > 0);
      if (!abandoned && !heldDue && !closable && !data.unqueued && (data.capture?.pending?.length ?? 0) === 0) continue;
      try {
        const jobs = await this.update(data.sessionId, (state) => {
          // The chat may have begun a turn since it was read: then it is
          // treated as in use.
          const between = ended && !inFlight(state);
          if (recent && !between) return [];
          const out = abandoned || between ? this.commitAll(state) : this.commitDue(state);
          out.push(...this.cutEarly(state));
          // Queued for that session (a new one, or one that forgets): its
          // first prompt waits for these (queuedFor).
          if (except) for (const job of out) job.forSession = except;
          if (abandoned) state.remove = true;
          this.enqueue(out, state.delivery);
          return out;
        }, {
          sweep: true,
          lockMs: lockUntil === null ? undefined : again ? Math.max(0, lockUntil - Date.now()) : 0,
        });
        if (jobs.length > 0 || data.unqueued) queued += 1;
      } catch {
        // another process holds it; a later sweep gets it
        if (lockUntil !== null && !again) order.push({ name, again: true });
      }
    }
    return queued;
  }
}

/**
 * Queue this owner's pending turns in every state folder of this computer:
 * QUOTEMEM_STATE_DIR (or the default) and each folder in ~/.quotemem that
 * holds sessions (one per host). A forget the model made through the MCP
 * tools does this, as a prompt hook's forget does in its own folder: words
 * said before the forget are queued now, while the forget is kept, and get
 * it again behind them. Another user's sessions are never touched. Never
 * throws.
 * @param {{client?: string, version?: string}} [from] - the tool that asks
 *   (resolveSettings), named in the requests that send these turns.
 * @returns {Promise<number>} sessions whose turns were queued.
 */
export async function queueOwnerSessions(env, { client, version } = {}) {
  const quiet = { warn() {}, warnOnce() {}, debug() {} };
  try {
    const settings = resolveSettings({}, env, { client, version });
    if (settings.problem) return 0;
    let queued = 0;
    for (const dir of stateFolders(settings.stateDir, env)) {
      if (!fs.existsSync(path.join(dir, 'sessions'))) continue;
      try {
        const stateDir = fs.realpathSync.native(dir);
        const memory = new HookMemory({
          settings: { ...settings, stateDir }, log: quiet, host: 'mcp', env,
        });
        queued += await memory.queueSessions({ all: true });
      } catch {
        // An inaccessible folder does not hold back other hosts.
      }
    }
    wakeQueues(settings, env, quiet);
    return queued;
  } catch {
    return 0;
  }
}

/**
 * The session files of a state folder used in the last SESSION_KEEP_MS,
 * read once: [{data, mtime}] (each names its owner, `data.user`).
 */
function readSessions(dir) {
  let names = [];
  try {
    names = fs.readdirSync(dir).filter((name) => /^[0-9a-f]{16}\.json$/.test(name));
  } catch {
    return [];
  }
  const out = [];
  for (const name of names) {
    const file = path.join(dir, name);
    let mtime = 0;
    try {
      mtime = fs.statSync(file).mtimeMs;
    } catch {
      continue;
    }
    if (Date.now() - mtime >= SESSION_KEEP_MS) continue;
    const data = readJson(file);
    if (data && typeof data === 'object' && typeof data.user === 'string' && data.sessionId) out.push({ data, mtime });
  }
  return out;
}

// Wait `ms` (at most IDLE_TICK_MS), or until `signal` aborts.
function idleSleep(ms, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', done);
      resolve();
    };
    const timer = setTimeout(done, Math.max(0, Math.min(ms, IDLE_TICK_MS)));
    signal?.addEventListener('abort', done, { once: true });
  });
}

/**
 * The background flusher of a hook host (settings.idleWait): it sends the
 * queue (runFlusher), then keeps the idle rule. One waits for all the owners
 * of one service in a state folder (each OpenClaw channel sender is one):
 * the one that holds the idle lock. While their sessions hold turns the idle
 * sweep would queue (HookMemory.idleDueAt), it sleeps until the oldest is
 * due, by the wall clock, then queues them exactly as a later hook's sweep()
 * would (a chat whose turn is in flight keeps that turn; another user's or
 * service's sessions are not touched; kept forgets go again behind the
 * batches) and sends them. A turn written meanwhile moves the time: the time
 * is read again at every wake. It exits when nothing waits, when the idle
 * time or capture is off, when its lock is taken over (a sleep past
 * IDLE_LOCK_STALE_MS), or once it has lived IDLE_EXTRA_LIFE_MS past the idle
 * time; then chats still in use are handed to a new flusher.
 * @param {object} settings - the flusher's settings (with the token).
 * @param {object} log - from makeLog.
 * @param {{signal?: AbortSignal, env?: object}} options - `env`: the
 *   environment the hook gave the flusher (kept forgets, a successor).
 * @returns {Promise<string>} the outcome, for the log.
 */
export async function runIdleWaiter(settings, log, {
  signal, env = process.env, extraLifeMs = IDLE_EXTRA_LIFE_MS
} = {}) {
  const started = Date.now();
  // A delayed launch must not publish its settings over the current hook's.
  const memory = new HookMemory({ settings, log, host: 'idle', env });
  // This process sends what it queues.
  memory.flush = () => false;
  const others = new Map();
  if (!settings.token && settings.localService) settings.token = serviceToken(env, settings.localService);
  // Read the sessions once per wake. Each owner keeps its registered idle rule.
  const owners = () => {
    const sessions = readSessions(memory.sessionsDir);
    const users = new Set(sessions.map(({ data }) => data.user));
    const list = [];
    let registered = false;
    const dir = path.join(settings.stateDir, 'owners');
    let names = [];
    try { names = fs.readdirSync(dir); } catch { /* none yet */ }
    for (const name of names) {
      if (!/^[0-9a-f]{16}$/.test(name)) continue;
      const file = path.join(dir, name, 'owner.json');
      if (!users.has(name)) {
        try {
          // Unregistered only when untouched for a week and still without a session
          // (its hook may have registered and written one since the sessions were read).
          if (Date.now() - fs.statSync(file).mtimeMs >= SESSION_KEEP_MS
            && !readSessions(memory.sessionsDir).some(({ data }) => data.user === name)
            && Date.now() - fs.statSync(file).mtimeMs >= SESSION_KEEP_MS) removeFile(file);
        } catch {
          // none
        }
        continue;
      }
      const data = readJson(file);
      if (name === memory.queue.owner && data) registered = true;
      const own = data?.settings;
      if (data?.version !== 2 || typeof data.userId !== 'string' || !own
        || ownerKey(data.url, data.userId, own.store) !== name
        || ownerKey(settings.url, data.userId, settings.store) !== name) continue;
      if (own.url !== data.url || own.userId !== data.userId
        || own.stateDir !== settings.stateDir) continue;
      // The store can create or replace its token after a hook registers.
      const sameStore = own.store && own.store === settings.store
        && own.localService?.followsStore && settings.localService?.followsStore;
      if (!sameStore && data.credential !== memory.queue.credential) continue;
      // Yield this owner only when the sender its hook chose has taken the idle lock.
      if (data.waiter && data.waiter !== memory.queue.waiter
          && memory.queue.idleWaiting(data.waiter)) continue;
      if (!(own.idleFlushMs > 0) || !(own.captureEvery > 0)) continue;
      const text = JSON.stringify(own);
      let other = others.get(name);
      if (!other || other.record !== text) {
        const active = { ...own, url: settings.url, localService: settings.localService,
          token: settings.token, tokenSource: settings.tokenSource };
        other = new HookMemory({ settings: active, log, host: 'idle', env });
        other.flush = () => false;
        other.record = text;
        others.set(name, other);
      }
      list.push(other);
    }
    // A hook without room to register can still save its own turns.
    if (!registered && users.has(memory.user)) list.push(memory);
    return { list, sessions };
  };
  const dueOf = ({ list, sessions }) => {
    let next = null;
    for (const one of list) {
      const due = one.idleDueAt(sessions);
      if (due !== null && (next === null || due < next)) next = due;
    }
    return next;
  };
  const on = settings.idleFlushMs > 0 && settings.captureEvery > 0;
  // The lock the hook that started this process took for it, else a free one.
  let handle = adoptLock(memory.queue.idleLockFile, env.QUOTEMEM_IDLE_LOCK);
  if (!on) {
    releaseLock(handle);
    handle = null;
  } else {
    handle ??= tryLock(memory.queue.idleLockFile, { staleMs: IDLE_LOCK_STALE_MS });
  }
  // The lock stays fresh while the queue is sent (which may take minutes).
  // An owner whose queue still waits then is served again IDLE_PASS_MS
  // later, so the chats are not left alone meanwhile; not where a sender may
  // not wait that long (flusherMaxWaitMs).
  let waiting = [];
  let again = Infinity;
  const send = async (list = [memory]) => {
    const beat = handle ? setInterval(() => { if (handle) touchLock(handle); }, IDLE_PASS_MS) : null;
    beat?.unref?.();
    try {
      let outcome = '';
      waiting = [];
      for (const one of list) {
        if (signal?.aborted) break;
        outcome = await runFlusher(one.settings, log, {
          signal, maxWaitMs: Math.min(one.settings.flusherMaxWaitMs, IDLE_PASS_MS)
        });
        if (outcome === 'waiting' && one.settings.flusherMaxWaitMs >= IDLE_PASS_MS) waiting.push(one);
      }
      again = waiting.length > 0 ? Date.now() + IDLE_PASS_MS : Infinity;
      return outcome;
    } finally {
      clearInterval(beat);
    }
  };
  let outcome = await send();
  if (!handle) return outcome;
  const deadline = started + settings.idleFlushMs + extraLifeMs;
  let lastPass = 0;
  try {
    for (;;) {
      if (signal?.aborted) return 'stopped';
      if (!touchLock(handle)) {
        handle = null;
        log.warnOnce('idle-lock-lost');
        return 'idle-busy';
      }
      const now = Date.now();
      const due = dueOf(owners());
      if (due === null && again === Infinity) {
        // Release, then look again: a hook that saw the lock held started
        // no flusher, and its turns were written before this release.
        releaseLock(handle);
        handle = null;
        if (dueOf(owners()) === null) return `${outcome}, no idle chat left`;
        handle = tryLock(memory.queue.idleLockFile, { staleMs: IDLE_LOCK_STALE_MS });
        if (!handle) return 'idle-busy';
        continue;
      }
      // A chat that was due at the last sweep and still waits (another
      // process held it) is looked at again IDLE_PASS_MS after it.
      const retry = due !== null && due <= lastPass && now - lastPass < IDLE_PASS_MS;
      const next = Math.min(again, due === null ? Infinity : retry ? lastPass + IDLE_PASS_MS : due);
      if (next > now) {
        if (now >= deadline) {
          releaseLock(handle);
          handle = null;
          // Chats still in use go to a new flusher; one a sweep keeps
          // failing on is left to the next hook.
          if (retry || due === null) return 'idle life over';
          memory.queue.startFlusher({ env, sync: true, idle: 'pending' });
          return 'idle life over, handed over';
        }
        await idleSleep(Math.min(next, deadline) - now, signal);
        continue;
      }
      if (again <= now) {
        outcome = await send(waiting);
        continue;
      }
      lastPass = Date.now();
      const queued = [];
      let swept = 0;
      const seen = owners();
      for (const one of seen.list) {
        const at = one.idleDueAt(seen.sessions);
        if (at === null || at > lastPass) continue;
        const count = await one.sweep();
        if (count > 0) queued.push(one);
        swept += count;
      }
      if (swept > 0) {
        log.debug('idle-queued', { count: swept });
        outcome = await send([...new Set([...queued, ...waiting])]);
      }
    }
  } finally {
    releaseLock(handle);
  }
}
