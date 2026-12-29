import { WORD_FOLDERS, hideUnsent, keepsSecrets, wordsLock, writeWords } from './secrets.mjs';
// The cross-process capture queue, for hosts whose plugin code runs in
// short-lived hook processes (Claude Code, Codex, Gemini CLI, …).
//
// Every job belongs to one user of one store (capture.mjs ownerKey).
// Several users may share a state folder (one host profile,
// several QUOTEMEM_USER_ID values), so everything but the job files is kept
// per owner, and a flusher sends, and a hook reads, only its own owner's.
//
// Layout under the state folder (0700; every file 0600):
//   queue/<order>-0-000000-<owner>-<key>.json      one job per file, FIFO by order and part;
//                                                  key = sha16([owner, request_id])
//   owners/<owner>/state.json                      {pausedUntil} after a refused token, {storedAt},
//                                                  {cappedUntil} when the spend cap last met resets,
//                                                  {chatForgetAt} the service's last in-chat forget
//   owners/<owner>/flusher.lock                    the one running flusher of this owner
//   owners/<owner>/owner.json                      {url, userId, credential (a hash), settings
//                                                  without the token}: an owner whose chats a waiting
//                                                  flusher saves (hook hosts)
//   idle/<waiter>.lock                            one waiter per installed sender
//                                                  of every owner of one service with one credential
//   owners/<owner>/results/<sha16(request_id)>.json   outcome of a forget job
//   owners/<owner>/chat-forgets.json               what the service's in-chat forget did while
//                                                  storing a batch: counts and a hash of a request's
//                                                  words (requestKey), never the words
//   owners/<owner>/contact.json                    {at, id}: the last call that reached the service
//   owners/<owner>/probe.json                      {at}: the flusher's last /health probe
//   quotemem.log                                   warnings (no content, no token)
//
// A hook only writes new job files (atomically) and starts the flusher; it
// never waits for the service. The flusher is a detached Node process: it
// takes its owner's flusher.lock, sends that owner's jobs one at a time in
// order, and exits when they are done or the next retry is far off. Only the
// flusher changes or removes job files. A /memory/add batch asks for an early
// acknowledgement: a batch the service saved (202) stays queued, marked
// `accepted`, and is read again with the identical request (backing off from
// 1 s to 3 s, or as the service's Retry-After says) until the service answers
// it stored, while the batches behind it are sent. A batch leaves the queue
// only when the service stored it, refused it for good or held nothing of it
// by the age limit. While the service cannot be reached, refuses it as busy
// (`429 delivery_busy`: for example it holds a session's new batch while an
// earlier one completes) or takes nothing of its user, it keeps its place and
// the jobs behind it wait, with backoff (honouring Retry-After). One that
// could not be saved in `captureMaxAttempts` answered tries, or whose result
// does not come, lets the others go on (`passed`) and is sent again until it
// is stored. A forget job runs prepare and confirm, and writes its outcome
// for the hook that waits on it; it is given up after the same attempts, or
// after `captureBusyMaxWaitMs` of busy answers. One flusher sends in order,
// so every batch queued before a forget has been sent before it runs.
// A forget the service's in-chat check also reads (`inChat`) waits for those
// batches to be stored for at most FORGET_EARLIER_WAIT_MS, then runs: the
// service forgets the request again from a batch stored later, when the
// request's own turn is stored, and the plugin reports that from the batch's
// answer. Any other forget (a request only the plugin reads, such as a
// retraction) waits until they are stored, since nothing would cover a batch
// stored after it. A job whose last attempt could not reach the service
// (`unreachableAt`) is due at once when a hook has reached the service since
// (contact.json): after an outage, the queue does not wait out a retry delay
// of minutes. While such a job waits, the flusher also asks `GET /health`
// itself, at most every PROBE_EVERY_MS, and a 2xx counts as that contact; a
// hook starts a flusher for it. A probe uses no attempt, and a job the
// service held back (busy, its spend cap) is never probed for.
//
// A hook host's flusher also keeps the idle rule (`idleWait`): while chats
// hold unsent turns, one flusher per service and state folder (all its
// owners: OpenClaw keeps one owner per channel sender) takes the idle lock
// and stays until the oldest chat has been idle for QUOTEMEM_IDLE_FLUSH_MS,
// then queues those turns as a later hook's sweep would and sends them (see
// runIdleWaiter in hooks.mjs). It does not hold flusher.lock while it
// waits: a hook still starts a sender at once for a new batch or forget.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHmac, randomUUID } from 'node:crypto';

import { namesIn, stateFolders } from './folders.mjs';
import { fileBusy, readOwn, removeDirectory, removeFile } from './files.mjs';
import { ownerKey, sha16 } from './capture.mjs';
import { CAPTURE_BUSY_MAX_WAIT_MS, FLUSHER_MAX_WAIT_MS, publicSettings } from './config.mjs';
import {
  bundledRuntime, recordedAddress, SERVICE_RELEASE, storeRefusal,
} from './autostart.mjs';
import { beginWorker, cancelWorkerLaunch, lifecycleDir, paused, workerProgram } from './lifecycle.mjs';
import { noteForgetTime } from './recent.mjs';
import { CHOICE_TTL_MS, carryOnDisk, effectCounts, forgetBody, partOnly, pruneForgotten, openContext, queuedRead, readForgetRequests, requestKey, runForget, sealContext } from './forget.mjs';
import { refreshPrivacy, errKind, healthOk, withRequest } from './http.mjs';
import {
  handLock, lockHeld, lockStatus, readJson, releaseLock, stateKey,
  touchLock, tryLock, waitLock, withLock, writeFileAtomic,
} from './lock.mjs';
import { DIRECT_START_FILE, hostName, spawnDetached, spawnDetachedAsync } from './proc.mjs';
import { AUTH_PAUSE_MS, backoffMs, pollDelayMs, reconnected, rotateJob, sendAdd, validJob } from './send.mjs';
import { currentStore, serviceToken, tokenAgain } from './token.mjs';

export const FLUSHER_PATH = fileURLToPath(new URL('./flusher.mjs', import.meta.url));
/** A sortable delivery number, owner and request key. */
export const JOB_FILE = /^(\d{15})-(\d+)-(\d{6})-([0-9a-f]{16})-([0-9a-f]{16})\.json$/;
// A job file of the earlier layout, whose name names no owner.
const LEGACY_JOB_FILE = /^\d{15}-\d+-\d{6}-[0-9a-f]{16}\.json$/;
// How often one queue object looks for files of the earlier layout.
const LEGACY_CHECK_MS = 3_600_000;
const FLUSHER_STALE_MS = 60_000;
// How long a flusher just started may take to hold its lock (Node's start).
const FLUSHER_ADOPT_MS = 2000;
// The waiting flusher refreshes the idle lock at every wake (at most a minute
// apart): a lock older than this is taken as left by a crash or a sleep.
export const IDLE_LOCK_STALE_MS = 180_000;
const HEARTBEAT_MS = 10_000;
const RESULT_KEEP_MS = 86_400_000;
/** How long a forget that could not run, and what a person is told of one, is kept: a day at most. */
export const forgetKeepMs = (settings) => Math.min(settings.captureMaxAgeMs ?? RESULT_KEEP_MS, RESULT_KEEP_MS);
export const STOPPED_CAPTURE_AGE_MS = 30 * 86_400_000;
export const STOPPED_CAPTURE_BYTES = 64 * 1024 * 1024;
// How long past its forget deadline an outcome may keep memory text for the
// hook that waits on it (a hook's clock and the flusher's run together).
const RESULT_QUOTE_GRACE_MS = 2000;
const MAX_LIFETIME_MS = 3_600_000;
// A job's file is locked only while it is written.
const JOB_LOCK_STALE_MS = 15_000;
// A blocked route stops the job's age clock for at most a week.
const MAX_HELD_MS = 7 * 86_400_000;
// Reading an acknowledged batch again should answer at once (202 or 200);
// an answer slower than this is taken as "still pending", so one slow read
// does not hold the queue, and the read is sent again later.
export const ACCEPTED_READ_TIMEOUT_MS = 15_000;
// How long a saved batch may stay unconfirmed before the jobs behind it stop waiting for it.
export const ACCEPTED_MAX_WAIT_MS = 1_800_000;
// Plans a forget may prepare in conflict (the scope kept changing under it)
// before it is given up; each prepare asks the service's model.
export const FORGET_CONFLICT_ATTEMPTS = 3;
// How long a forget the service's in-chat check also reads waits for the
// batches queued before it to be stored (it runs at once when they are). A
// batch the service completes later is checked for the request by the service
// itself when the request's own turn is stored. A forget only the plugin reads
// waits until they are stored.
export const FORGET_EARLIER_WAIT_MS = 2000;
// How long an explicit forget tool (prepare) waits for this owner's queued
// batches to be stored before it is refused as "still being saved". The
// service's in-chat check may not read the user's words, so a forget that
// ran before an earlier batch is stored could miss what it holds for good.
// About the longest a batch took from saved (202) to stored in live runs.
export const FORGET_TOOL_WAIT_MS = 20_000;
const MAX_CHAT_FORGETS = 20;
// How often the flusher may ask GET /health whether a service it could not
// reach answers again, and how long it waits for the answer.
export const PROBE_EVERY_MS = 30_000;
const PROBE_TIMEOUT_MS = 3000;
// How often a flusher that waits for the service looks whether a hook reached it.
const CONTACT_CHECK_MS = 1000;
// A start that met a file another process held is tried again after 1, 2, 4 and 8 s.
const START_AGAIN_MS = 1000;
const START_TRIES = 4;
// The backoff step of a batch that was passed over (backoffMs): its longest wait.
const PASSED_BACKOFF = 8;
// While the flusher waits only to read saved batches again, it looks this
// often for a job queued meanwhile, and sends it at once: the words of a turn
// that just ended are searchable once the service has saved them.
const NEW_JOB_CHECK_MS = 100;

// The leading 1 sorts new deliveries after existing millisecond names.
const FIRST_ORDER = 100_000_000_000_000;

const sleep = (ms, signal) => new Promise((resolve) => {
  const timer = setTimeout(done, Math.max(0, ms));
  function done() {
    clearTimeout(timer);
    signal?.removeEventListener('abort', done);
    resolve();
  }
  signal?.addEventListener('abort', done, { once: true });
});

export { ownerKey };

/** The file name key of a request id of one owner. */
export function jobKey(owner, requestId) {
  return sha16([owner, requestId]);
}

// The owner of a queued job: the service it was captured for and the user its body names.
function ownerOfJob(job, url) {
  return ownerKey(job.url ?? url, job.body?.user_id, job.store);
}

/**
 * What tells owners with the same credential apart: an HMAC, under the
 * state folder's own key (stateKey), of the auth mode and the token (for a
 * service on this computer started on demand, the token as a request reads
 * it); never the token, nor a value a copy of the folder could test guesses
 * against or match elsewhere.
 */
function ownerCredential(settings, key = stateKey(settings.stateDir)) {
  let token = settings.token ?? '';
  if (!token && settings.localService) {
    try { token = serviceToken(process.env, settings.localService) ?? ''; } catch { token = ''; }
  }
  return createHmac('sha256', key)
    .update(`quotemem-owner\0${settings.authMode ?? ''}\0${token}`).digest('hex');
}

/**
 * The queue of one state folder, as one owner (the settings' user at the
 * settings' service) sees it. All methods are synchronous, small and never
 * throw on a missing folder.
 */
export class DiskQueue {
  constructor(settings, log) {
    this.settings = settings;
    this.log = log;
    this.owner = ownerKey(settings.url, settings.userId, settings.store);
    this.dir = path.join(settings.stateDir, 'queue');
    this.ownerDir = path.join(settings.stateDir, 'owners', this.owner);
    this.lockFile = path.join(this.ownerDir, 'flusher.lock');
    // One waiting flusher for every owner of this service with the same
    // credential (token and auth mode) in this state folder.
    this.credential = ownerCredential(settings);
    // Pending turns and queued jobs share the sender the chat selected.
    this.delivery = {
      credential: settings.localService?.followsStore ? undefined : this.credential,
      userScope: settings.userScope,
      maxAgeMs: settings.captureMaxAgeMs,
    };
    this.waiter = sha16([
      'idle', settings.store ?? settings.url, this.credential, SERVICE_RELEASE, FLUSHER_PATH,
    ]);
    this.idleLockFile = path.join(settings.stateDir, 'idle', this.waiter + '.lock');
    this.ownerFile = path.join(this.ownerDir, 'owner.json');
    this.resultsDir = path.join(this.ownerDir, 'results');
    this.chatForgetsFile = path.join(this.ownerDir, 'chat-forgets.json');
    this.contactFile = path.join(this.ownerDir, 'contact.json');
    this.probeFile = path.join(this.ownerDir, 'probe.json');
  }

  /** When the flusher last probed /health, in ms; 0 when never. */
  probedAt() {
    return Number(readJson(this.probeFile)?.at) || 0;
  }

  noteProbe() {
    try {
      writeFileAtomic(this.probeFile, JSON.stringify({ at: Date.now() }), { flush: false });
    } catch (error) {
      this.log.warnOnce('probe-write', { code: errKind(error) });
    }
  }

  /** Whether a job that could not reach the service may have the flusher probe for it now. */
  mayProbe(job, paused) {
    const now = Date.now();
    return Number(job?.unreachableAt) > 0 && paused <= now && now - this.probedAt() >= PROBE_EVERY_MS;
  }

  /** A call reached the service: jobs waiting out an outage are due now, and recall searches again. */
  noteContact() {
    try {
      writeFileAtomic(this.contactFile, JSON.stringify({ at: Date.now(), id: randomUUID() }), { flush: false });
    } catch (error) {
      this.log.warnOnce('contact-write', { code: errKind(error) });
    }
  }

  /** When a search, a probe or a job last reached the service, in ms; 0 when never. */
  contactAt() {
    return Number(readJson(this.contactFile)?.at) || 0;
  }

  /** Last successful call, or null. Two calls can finish in the same millisecond. */
  contactId() {
    const id = readJson(this.contactFile)?.id;
    return typeof id === 'string' ? id : null;
  }

  /**
   * Jobs in queue order: [{name, file, number, key, owner}]: this owner's, or with
   * `every` those of every owner. `number` names the job in the log: it holds nothing
   * made from the words, as `key` does.
   */
  entries({ every = false } = {}) {
    let names = [];
    try {
      names = fs.readdirSync(this.dir);
    } catch (error) {
      if (fileBusy(error)) throw error;
      return [];
    }
    // A read and its children share the whole position. Only ties need a file read.
    const parts = new Map();
    const position = entry => {
      if (!parts.has(entry)) {
        const job = readJson(entry.file, { busyThrows: true });
        const part = Number.isSafeInteger(job?.part) ? job.part : 0;
        parts.set(entry, { part, forget: Number(part > 0 && job.kind === 'forget') });
      }
      return parts.get(entry);
    };
    return names.filter(name => JOB_FILE.test(name))
      .map(name => {
        const match = JOB_FILE.exec(name);
        return { name, file: path.join(this.dir, name), number: match.slice(1, 4).join('-'),
          owner: match[4], key: match[5] };
      })
      .filter(entry => every || entry.owner === this.owner)
      .sort((a, b) => {
        const byName = a.name < b.name ? -1 : Number(a.name !== b.name);
        if (a.number !== b.number || a.owner !== b.owner) return byName;
        const left = position(a);
        const right = position(b);
        return left.forget - right.forget || left.part - right.part || byName;
      });
  }

  /** Whether a job of this owner with this request id is queued. */
  has(requestId) {
    const key = jobKey(this.owner, requestId);
    return this.entries().some((entry) => entry.key === key);
  }

  /** When the last unanswered forget in delivery order was queued. */
  newestPendingForget() {
    for (const entry of this.entries().reverse()) {
      const job = readJson(entry.file);
      if (job?.kind === 'forget' && job.read !== true
          && typeof job.request_id === 'string' && !this.result(job.request_id)) {
        return job.queuedAt ?? job.created;
      }
    }
    return null;
  }

  // Hold through publication. Another process must see the request before reserving its place.
  publish(operation) {
    const lock = waitLock(path.join(this.dir, '.publish.lock'), { timeoutMs: 3000 });
    if (!lock) throw Object.assign(new Error('Delivery order is busy'), { code: 'EBUSY' });
    try {
      return operation();
    } finally {
      releaseLock(lock);
    }
  }

  // A crash may leave a gap. No later event can reuse a published number.
  reserve(owner, removes = false) {
    const file = path.join(this.settings.stateDir, 'owners', owner, 'delivery');
    let last = { order: FIRST_ORDER, removed: 0 };
    try {
      last = JSON.parse(readOwn(file, 'utf8'));
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    const order = last.order + 1;
    if (!Number.isSafeInteger(order) || order <= FIRST_ORDER || order >= 2 * FIRST_ORDER
        || !Number.isSafeInteger(last.removed) || last.removed < 0 || last.removed >= order) {
      throw new Error('Unreadable delivery order');
    }
    writeFileAtomic(file, JSON.stringify({ order, removed: removes ? order : last.removed }));
    return order;
  }

  /**
   * Append jobs in order; a job whose request id is already queued is skipped.
   * A forget replaces its queued read in order, with that chat's scope and age limit.
   * @returns {number} jobs written.
   */
  enqueue(jobs, { stopped = null, replaces = null, delivery = this.delivery } = {}) {
    if (!jobs.length) return 0;
    const written = this.publish(() => this.append(jobs, stopped, replaces, delivery));
    if (stopped) this.trimStoppedCapture(stopped);
    return written;
  }

  append(jobs, stopped, replaces, delivery) {
    const { credential, userScope, maxAgeMs } = replaces?.job ?? delivery;
    const queued = new Set(this.entries({ every: true }).map((entry) => `${entry.owner}-${entry.key}`));
    let written = 0;
    for (const [index, job] of jobs.entries()) {
      const fresh = !job.maybeSent && !job.sending && !job.accepted;
      const local = !job.url || job.url === this.settings.url;
      const store = fresh && !job.version && local ? this.settings.store
        : job.store ?? (local ? this.settings.store : undefined);
      const owner = ownerKey(job.url ?? this.settings.url, job.body?.user_id, store);
      const key = jobKey(owner, job.request_id);
      if (queued.has(`${owner}-${key}`)) continue;
      const order = replaces?.job.order ?? this.reserve(owner);
      const number = replaces?.number ?? `${order}-0-000000`;
      const name = `${number}-${owner}-${key}.json`;
      const retention = stopped && job.kind !== 'forget' ? { stoppedCapture: stopped } : {};
      const file = path.join(this.dir, name);
      const lock = waitLock(wordsLock(file), { staleMs: JOB_LOCK_STALE_MS });
      if (!lock) throw Object.assign(new Error('Delivery file is busy'), { code: 'EBUSY' });
      try {
        // What the service of the job's own user said last counts for it.
        const url = job.url ?? this.settings.url;
        const its = { ...this.settings, url, store, userId: job.body?.user_id };
        writeWords(its, file, {
          version: 1, ...job, ...retention, key, store, credential, userScope, maxAgeMs,
          order, queuedAt: Date.now(), ...(replaces ? { part: index + 1 } : {}),
          ...(fresh && keepsSecrets(its) ? { secrets: 'kept' } : {}),
        });
      } finally {
        releaseLock(lock);
      }
      queued.add(`${owner}-${key}`);
      written += 1;
    }
    return written;
  }

  captureLoss() {
    return readJson(path.join(this.ownerDir, 'capture-loss.json'))?.id ?? null;
  }

  noteCaptureLoss(epoch) {
    if (this.captureLoss() !== epoch) {
      writeFileAtomic(path.join(this.ownerDir, 'capture-loss.json'), JSON.stringify({ id: epoch }));
    }
  }

  trimStoppedCapture(epoch, maxBytes = STOPPED_CAPTURE_BYTES) {
    const lock = tryLock(path.join(this.ownerDir, 'capture-retention.lock'), { staleMs: FLUSHER_STALE_MS });
    if (!lock) return;
    try {
      let count = 0;
      let bytes = 0;
      let noted = false;
      const cutoff = Date.now() - STOPPED_CAPTURE_AGE_MS;
      for (const entry of this.entries().reverse()) {
        const job = readJson(entry.file);
        if (!validJob(job) || job.kind === 'forget' || job.accepted || job.sending) continue;
        let size;
        try { size = fs.statSync(entry.file).size; } catch (error) {
          if (error?.code === 'ENOENT') continue;
          throw error;
        }
        if (job.created >= cutoff && count < this.settings.captureQueueMax && bytes + size <= maxBytes) {
          if (!job.stoppedCapture) {
            size = Buffer.byteLength(JSON.stringify({ ...job, stoppedCapture: epoch }));
            if (bytes + size <= maxBytes) this.markStopped(entry.file, epoch);
          }
          if (bytes + size <= maxBytes) {
            count += 1;
            bytes += size;
            continue;
          }
        }
        if (!noted) this.noteCaptureLoss(epoch);
        noted = true;
        drop(this, entry, job, 'retention');
      }
    } finally {
      releaseLock(lock);
    }
  }

  // Read again under its lock: the job may have been claimed, sent or cleaned meanwhile.
  markStopped(file, epoch) {
    const lock = waitLock(wordsLock(file), { staleMs: JOB_LOCK_STALE_MS });
    try {
      const job = lock && readJson(file);
      if (!validJob(job) || job.sending) return;
      job.stoppedCapture = epoch;
      writeWords(this.settings, file, job);
    } finally {
      releaseLock(lock);
    }
  }

  resultFile(requestId) {
    return path.join(this.resultsDir, `${sha16(requestId)}.json`);
  }

  /** The outcome of this owner's finished forget job, or null. */
  result(requestId) {
    return this.opened(readJson(this.resultFile(requestId)));
  }

  // What an outcome says beside its counts names memories. It waits for its note sealed, like
  // the previous prompt: no statement stands readable in this owner's files.
  sealed(counts, outcome) {
    if (Object.keys(outcome).every((name) => name in counts)) return counts;
    return { ...counts, sealed: sealContext(this.settings.stateDir, `outcome:${this.owner}`, JSON.stringify(outcome)) };
  }

  // Opened for the note. A later forget may have taken one of the memories that still mention
  // a forgotten value (stillOf): then none is named.
  opened(row) {
    if (!row) return row;
    const { sealed, order, startedOrder, ...counts } = row;
    if (typeof sealed !== 'string') return counts;
    try {
      const { still, stillMore, ...outcome } = JSON.parse(openContext(this.settings.stateDir, `outcome:${this.owner}`, sealed));
      const latest = still && readJson(path.join(this.ownerDir, 'delivery'))?.removed;
      const named = still && Number.isSafeInteger(latest) && latest <= order;
      return { ...outcome, at: row.at, ...(named ? { still, ...(stillMore > 0 ? { stillMore } : {}) } : {}) };
    } catch {
      return counts; // written with another key, or damaged
    }
  }

  /**
   * A hook has given the note for this outcome: the result keeps only its
   * status and counts until it ages out.
   */
  markResultRead(requestId) {
    const file = this.resultFile(requestId);
    const result = readJson(file);
    if (!result || result.read) return;
    try {
      writeFileAtomic(file, JSON.stringify({ ...countsOf(result), read: true }));
    } catch (error) {
      this.log.warnOnce('result-write', { code: errKind(error) });
    }
  }

  /** Keep a forget job's outcome. The error's code when it is not written, else null. */
  writeResult(requestId, result, startedOrder = result.startedOrder) {
    try {
      const row = this.sealed(countsOf(result), result);
      this.publish(() => {
        const order = this.reserve(this.owner, result.forgotten > 0 || result.sentences > 0);
        const data = { ...row, order, startedOrder, at: Date.now() };
        writeFileAtomic(this.resultFile(requestId), JSON.stringify(data));
      });
      return null;
    } catch (error) {
      this.log.warnOnce('result-write', { code: errKind(error) });
      return errKind(error);
    }
  }

  state() {
    return readJson(path.join(this.ownerDir, 'state.json')) ?? {};
  }

  setState(state) {
    try {
      writeFileAtomic(path.join(this.ownerDir, 'state.json'), JSON.stringify(state));
    } catch (error) {
      this.log.warnOnce('queue-write', { code: errKind(error) });
    }
  }

  // Only a matching sender can turn the chat's pending words into jobs. A chat that
  // names none belongs to the plugins that use the service's own token.
  ownsSession(state) {
    const { credential, userScope } = state?.delivery ?? {};
    return state?.user === this.owner && credential === this.delivery.credential
      && userScope === this.delivery.userScope;
  }

  owns(job) {
    return ownerOfJob(job, this.settings.url) === this.owner
      && (!job.credential || job.credential === this.credential);
  }

  // A refused credential holds no later one back.
  pausedUntil() {
    const state = this.state();
    if (state.refused && state.refused !== this.credential) return 0;
    return dueAfter(state.pausedUntil, state.pauseClock);
  }

  // A route blocked on this computer stays paused across credential changes.
  pause(refused) {
    this.setState({
      ...this.state(), refused, pausedUntil: Date.now() + AUTH_PAUSE_MS, pauseClock: timerStart(),
    });
  }

  /** Whether a live flusher holds the lock. */
  flusherRunning() {
    return lockHeld(this.lockFile, { staleMs: FLUSHER_STALE_MS });
  }

  /**
   * Whether a flusher this process started is still on its way: its start
   * is under way (on Windows PowerShell can take seconds on a busy
   * machine), or it started within `ms` and may not hold its lock yet.
   */
  flusherStarting(ms = FLUSHER_ADOPT_MS) {
    return Boolean(this.launching) || (this.launchedAt > 0 && Date.now() - this.launchedAt < ms);
  }

  /** Whether a live flusher waits for the idle chats of this service's owners (the idle lock). */
  idleWaiting(waiter = this.waiter) {
    if (typeof waiter !== 'string' || !/^[0-9a-f]{16}$/.test(waiter)) return false;
    const file = path.join(this.settings.stateDir, 'idle', waiter + '.lock');
    return lockHeld(file, { staleMs: IDLE_LOCK_STALE_MS });
  }

  /**
   * Start the background flusher unless one is running. It runs detached
   * with no stdio and none of the hook's handles (spawnDetached), so it
   * outlives the hook process and never blocks it, nor a caller that reads
   * the agent tool's output through a pipe.
   * @param {{env?: object, execPath?: string}} options - the child's
   *   environment (default this process's; the settings and the token are
   *   added to it), and the JavaScript runtime that runs it (default this
   *   process's). A host compiled into one executable (OpenCode is a Bun
   *   binary) must pass a real `node` or `bun`: its own execPath would start
   *   the host itself. `sync`: start it before returning (an exit handler,
   *   which cannot wait); else it starts while the caller goes on.
   *   `idle`: the flusher keeps the idle rule (runIdleWaiter), and one is
   *   started when chats of this owner hold unsent turns (`idle` 'pending')
   *   and no flusher waits for them yet, even with nothing to send.
   *   `launch` (tests): spawnDetached's `platform` and `powershell`.
   *   `tries`: how often this start met a file or a gate another process held.
   * @returns {boolean} whether a flusher was started.
   */
  startFlusher({ env = process.env, execPath = process.execPath, sync = false, idle = false, launch = {}, tries = 0 } = {}) {
    const serviceDir = lifecycleDir(env);
    const runtime = bundledRuntime()?.python;
    let handle = null;
    try {
      if (paused(serviceDir, runtime, { env, release: SERVICE_RELEASE })) return false;
      // One start at a time; an exit handler starts one anyway (the other dies with the process).
      if (this.launching && !sync) {
        // The flusher on its way (on Windows PowerShell can take seconds to
        // start it) may have read the queue before this call's jobs were
        // added, and exited: the start is tried again once that one is done.
        // It starts nothing when a flusher still runs or nothing is queued.
        if (!this.startAgain) {
          this.launching.finally(() => {
            const again = this.startAgain;
            this.startAgain = null;
            if (again) this.startFlusher(again);
          });
        }
        this.startAgain = { env, execPath, idle, launch };
        return false;
      }
      // Chats wait for their idle time and no flusher waits for them: one
      // starts, whatever the queue holds (it sends that first). This process
      // takes idle.lock for it first and hands it over (handLock, adoptLock),
      // so two hooks at once start one.
      handle = idle === 'pending' && this.settings.idleFlushMs > 0 && this.settings.captureEvery > 0
        ? tryLock(this.idleLockFile, { staleMs: IDLE_LOCK_STALE_MS }) : null;
      if (!handle) {
        const entries = this.entries();
        if (entries.length === 0) return false;
        // A detached flusher can wait for a partial record without holding up the hook.
        const { held, retryAfterMs } = lockStatus(this.lockFile, { staleMs: FLUSHER_STALE_MS });
        if (held && retryAfterMs === null) return false;
        // Nothing is due soon (a paused queue, a far retry): a flusher would
        // exit at once, so none is started; a later hook tries again.
        const paused = this.pausedUntil();
        if (paused > Date.now()) return false;
        const { due, blocking } = nextDue(this, entries, paused, this.contactId());
        // Unless the job that holds the others could not reach the service and a /health probe is due.
        if (due - Date.now() > (this.settings.flusherMaxWaitMs ?? FLUSHER_MAX_WAIT_MS) && !this.mayProbe(blocking, paused)) return false;
      }
      // It starts while the hook goes on (on Windows PowerShell takes up to
      // half a second); the hook waits for it before it exits (settleLaunches).
      const ticket = beginWorker(serviceDir, this.settings.stateDir, env, workerProgram(import.meta.url), SERVICE_RELEASE, runtime);
      if (!ticket) {
        releaseLock(handle);
        return false;
      }
      const options = {
        label: 'quotemem flusher',
        env: {
          ...env,
          QUOTEMEM_FLUSHER_SETTINGS: JSON.stringify({ ...publicSettings(this.settings), idleWait: Boolean(idle) }),
          QUOTEMEM_TOKEN: this.settings.token,
          QUOTEMEM_IDLE_LOCK: handle ? handle.nonce : '',
          QUOTEMEM_WORKER_ID: ticket.id,
          QUOTEMEM_WORKER_EPOCH: ticket.epoch,
        },
        log: this.log,
        mark: path.join(this.settings.stateDir, DIRECT_START_FILE),
        ...launch,
      };
      const failed = (error) => this.log.warnOnce('flusher-spawn', { code: errKind(error) });
      // The lock lives with the started process until it takes it over; a
      // start that failed leaves it to the next hook.
      const started = (child) => {
        if (handle && !(Number.isInteger(child?.pid) && handLock(handle, child.pid)) && !child?.started) releaseLock(handle);
        if (!Number.isInteger(child?.pid) && !child?.started) cancelWorkerLaunch(this.settings.stateDir, ticket.id);
        return child;
      };
      if (sync) {
        try {
          started(spawnDetached(execPath, [FLUSHER_PATH], options)).on('error', failed);
        } catch (error) {
          releaseLock(handle);
          cancelWorkerLaunch(this.settings.stateDir, ticket.id);
          throw error;
        }
        return true;
      }
      this.launching = spawnDetachedAsync(execPath, [FLUSHER_PATH], options)
        .then((child) => { this.launchedAt = Date.now(); return started(child).on('error', failed); }, (error) => {
          releaseLock(handle);
          cancelWorkerLaunch(this.settings.stateDir, ticket.id);
          failed(error);
        })
        .finally(() => { this.launching = null; });
      return true;
    } catch (error) {
      releaseLock(handle);
      this.log.warnOnce('flusher-spawn', { code: errKind(error) });
      // Another process held a file or the gate for longer than a hook may wait: a host that
      // stays open tries again, else the next hook does.
      if (!sync && !this.startLater && fileBusy(error) && tries < START_TRIES) {
        this.startLater = setTimeout(() => {
          this.startLater = null;
          this.startFlusher({ env, execPath, idle, launch, tries: tries + 1 });
        }, START_AGAIN_MS * 2 ** tries);
        this.startLater.unref?.();
      }
      return false;
    }
  }

  /**
   * Wait for a forget job's outcome.
   * @returns {Promise<object|null>} the outcome, or null when it is not done in time.
   */
  async waitResult(requestId, timeoutMs) {
    const end = Date.now() + timeoutMs;
    for (;;) {
      const result = this.result(requestId);
      if (result) return result;
      if (Date.now() >= end) return null;
      await sleep(Math.min(50, end - Date.now()));
    }
  }

  // The sender can die after it publishes counts and before it unlinks the batch.
  // A reader can consume those counts while the batch is still on disk.
  publishedBatches(file) {
    if (!Array.isArray(file?.published)) return [];
    return file.published.slice(-MAX_CHAT_FORGETS).filter((name) =>
      typeof name === 'string' && JOB_FILE.exec(name)?.[4] === this.owner
        && fs.existsSync(path.join(this.dir, name)));
  }

  /**
   * Keep what the service's in-chat forget did while storing a batch, for
   * this owner's next prompt (chatForgetsOf: counts only). An outcome the
   * plugin's own forget of the same request also gave (`earlier`) is kept
   * only when it removed something and names its request's key:
   * takeChatForgets then tells what that forget did not.
   * @returns {Promise<string|null>} the error's code when they are not written.
   */
  async addChatForgets(items, batch = null) {
    const fresh = items.filter((item) => !item.earlier || (
      item.key && (item.status === 'incomplete' || removedBy(item) > 0)
    ))
      .map(({ earlier, key, still, stillMore, ...item }) => ({
        at: Date.now(), ...this.sealed(item, still?.length ? { ...item, still, stillMore } : item), ...(earlier ? { earlier, key } : {}),
      }));
    if (fresh.length === 0) return null;
    try {
      await withLock(`${this.chatForgetsFile}.lock`, () => {
        const kept = readJson(this.chatForgetsFile, { busyThrows: true });
        const published = this.publishedBatches(kept);
        if (batch) {
          if (published.includes(batch)) return;
          published.push(batch);
        }
        this.publish(() => {
          const items = Array.isArray(kept?.items) ? kept.items : [];
          const told = Array.isArray(kept?.told) ? kept.told : [];
          const removes = fresh.some(row => {
            if (!(row.forgotten > 0 || row.withheld > 0)) return false;
            if (!row.earlier) return true;
            const own = this.statementForgets(row.key);
            const { memories, sentences } = additionalCounts(row, own, told, items);
            return memories > 0 || sentences > 0;
          });
          const order = this.reserve(this.owner, removes);
          for (const item of fresh) items.push({ ...item, order });
          writeFileAtomic(this.chatForgetsFile, JSON.stringify({
            version: 1, items: items.slice(-MAX_CHAT_FORGETS), told,
            published: published.slice(-MAX_CHAT_FORGETS),
          }));
        });
      }, { timeoutMs: 3000, staleMs: 15_000 });
      return null;
    } catch (error) {
      this.log.warnOnce('chat-forgets', { code: errKind(error) });
      return errKind(error);
    }
  }

  /** Take a delayed choice reference from the session that asked for it. */
  takeChoice(sessionId) {
    if (!fs.existsSync(this.chatForgetsFile)) return null;
    const lock = tryLock(this.chatForgetsFile + '.lock', { staleMs: 15_000 });
    if (!lock) return null;
    try {
      const file = readJson(this.chatForgetsFile);
      if (!Array.isArray(file?.items)) return null;
      const now = Date.now();
      let latest = null;
      const items = file.items.filter((item) => {
        if (item?.status !== 'choose') return true;
        if (now - item.at >= CHOICE_TTL_MS) return false;
        if (item.session !== sessionId) return true;
        latest = item;
        return false;
      });
      if (items.length !== file.items.length) writeFileAtomic(this.chatForgetsFile, JSON.stringify({ ...file, items }));
      return this.opened(latest);
    } finally {
      releaseLock(lock);
    }
  }

  /**
   * Take this owner's in-chat forget outcomes not yet reported: each is
   * returned once, and outcomes older than the capture age limit are dropped.
   *
   * One forget is counted once. An outcome of a request the plugin's own
   * forget by statement also handled (`earlier`) counts both paths' memories
   * and sentences, so only what it holds beyond that forget's counts (its
   * result, found by the request's key, plus what an earlier outcome of the
   * same request added; kept in `told`) is reported, as `more`: its
   * memories, sentences and memories forgotten whole (`bundled`), and the
   * other memories it affected that neither of those reported (by
   * memoryKey). The same words asked again later are another request: only
   * the latest forget of them that started before the outcome, and what was
   * told since it started, are taken from it. A forget that failed counts
   * nothing, so the outcome is told in full. While that forget still runs,
   * the outcome waits for a later prompt. One with no such forget was
   * handled by another path that told the user (the forget tool), and is
   * not reported.
   */
  async takeChatForgets(publish) {
    if (!fs.existsSync(this.chatForgetsFile)) return [];
    return withLock(`${this.chatForgetsFile}.lock`, () => {
      const file = readJson(this.chatForgetsFile, { busyThrows: true });
      if (!file) return [];
      const maxAge = forgetKeepMs(this.settings);
      const live = (list) => (Array.isArray(list) ? list : []).filter((item) => item && Date.now() - (Number(item.at) || 0) < maxAge);
      const told = live(file?.told);
      const waiting = [];
      const out = [];
      for (const item of live(file?.items)) {
        if (item.status === 'choose') {
          if (Date.now() - item.at < CHOICE_TTL_MS) waiting.push(item);
          continue;
        }
        if (!item.earlier) {
          // The plugin's own forget of this very request asked the user already.
          const { asked, ...outcome } = item;
          if (!asked || !this.hasAsked(asked)) out.push(this.opened(outcome));
          continue;
        }
        if (this.statementQueued(item.key, item.order)) {
          waiting.push(item);
          continue;
        }
        const own = this.statementForgets(item.key, item.order);
        if (own.results.length === 0) continue;
        const { before, memories, sentences } = additionalCounts(item, own, told);
        const bundled = Math.min(memories, Math.max(0, (Number(item.bundled) || 0) - sumOf(before, 'whole')));
        const known = new Set(before.flatMap((entry) => (Array.isArray(entry.affectedKeys) ? entry.affectedKeys : []).map(([key]) => key)));
        const affected = (Array.isArray(item.affectedKeys) ? item.affectedKeys : []).filter(([key]) => key === null || !known.has(key));
        const others = effectCounts(affected.map(([, effect]) => effect));
        const status = ['incomplete', 'left'].includes(item.status) ? item.status : 'forgotten';
        const newIncomplete = status === 'incomplete' && !before.some((entry) => entry.status === status);
        const photos = Number(item.photos) || 0;
        if (memories + sentences + affected.length + photos === 0 && !newIncomplete) continue;
        // Named once: what the plugin's own forget of the request listed is not asked about again.
        const listed = new Set(before.flatMap((entry) => (Array.isArray(entry.stillKeys) ? entry.stillKeys : [])));
        const { still: kept = [], stillMore } = this.opened(item);
        const still = kept.filter(({ key }) => !listed.has(key));
        told.push({
          order: item.order, stillKeys: kept.map(({ key }) => key), key: item.key, status,
          memories, sentences, whole: bundled, affectedKeys: affected, at: item.at,
        });
        out.push({ status, forgotten: memories, withheld: sentences, bundled, ...others,
          ...(item.photo_notice ? { photo_notice: item.photo_notice } : {}),
          ...(still.length ? { still, ...(stillMore > 0 ? { stillMore } : {}) } : {}),
          ...(photos ? { photos } : {}), more: true, at: item.at });
      }
      // A file-backed host publishes under this lock before consuming any counts.
      if (out.length && publish && !publish(out)) return [];
      const published = this.publishedBatches(file);
      if (!waiting.length && !told.length && !published.length) {
        try { removeFile(this.chatForgetsFile); } catch { /* gone */ }
      } else {
        writeFileAtomic(this.chatForgetsFile, JSON.stringify({
          version: 1, items: waiting, told: told.slice(-MAX_CHAT_FORGETS), published,
        }));
      }
      return out;
    }, { timeoutMs: 3000, staleMs: 15_000 });
  }

  /**
   * This owner's forgets by statement of a request the service's in-chat
   * check reads too, by the request's key (requestKey), for an in-chat
   * outcome at `order`: the counts the latest one started before it
   * gave the user (`results`: memories and sentences, those already gone
   * included, memories forgotten whole, and the other memories it affected
   * as `affectedKeys`) and its place (`since`, 0 when unknown).
   */
  statementForgets(key, order = Infinity) {
    const found = [];
    let names = [];
    try {
      // Only outcomes: a `.tmp` file is one being written, renamed into place when complete.
      names = fs.readdirSync(this.resultsDir).filter((name) => name.endsWith('.json'));
    } catch {
      // no results yet
    }
    for (const name of names) {
      const result = readJson(path.join(this.resultsDir, name));
      if (!result || result.key !== key) continue;
      const start = result.startedOrder ?? (result.created ? result.order : 0) ?? 0;
      if (start > order) continue;
      found.push({
        start,
        status: result.status,
        memories: (Number(result.forgotten) || 0) + (Number(result.earlier) || 0),
        sentences: (Number(result.sentences) || 0) + (Number(result.earlierSentences) || 0),
        whole: wholeOf(result),
        affectedKeys: Array.isArray(result.affectedKeys) ? result.affectedKeys : [],
        stillKeys: stillKeysOf(result),
      });
    }
    const since = Math.max(0, ...found.map((result) => result.start));
    return { results: found.filter((result) => result.start >= since), since };
  }

  statementQueued(key, order = Infinity) {
    return this.entries().some((entry) => {
      const job = readJson(entry.file);
      return job?.kind === 'forget' && job.inChat === true
        && requestKey(job.body?.statement) === key && (job.order ?? 0) <= order;
    });
  }

  /** Whether a forget by statement of the request the service issued `requestKey` for ended in a question. */
  hasAsked(requestKey) {
    let names = [];
    try {
      names = fs.readdirSync(this.resultsDir).filter((name) => name.endsWith('.json'));
    } catch {
      // no results yet
    }
    return names.some((name) => readJson(path.join(this.resultsDir, name))?.asked === requestKey);
  }

  /**
   * Remove what the earlier layout (before owners) left in the state folder:
   * job files whose name names no owner, the queue's state, the flusher lock,
   * the list of running forgets and the forget outcomes. They are never sent
   * or read: that layout could label one user's turns with another user's id.
   * Each goes once it is a day old, so an earlier version still running on the
   * folder finishes with its own first. So does a copy of a file of words that
   * a killed process never put in its place, and a digest of the earlier layout
   * (`.txt`). Runs at most once an hour per queue.
   */
  cleanLegacy() {
    const now = Date.now();
    if (now - (this.legacyCheckedAt ?? 0) < LEGACY_CHECK_MS) return;
    this.legacyCheckedAt = now;
    const removeOld = (file) => {
      try {
        if (now - fs.statSync(file).mtimeMs > RESULT_KEEP_MS) removeFile(file);
      } catch {
        // gone, or not a file
      }
    };
    const list = (dir) => {
      try { return fs.readdirSync(dir); } catch { return []; }
    };
    for (const name of list(this.dir)) {
      if (LEGACY_JOB_FILE.test(name) || name === 'state.json') removeOld(path.join(this.dir, name));
    }
    const root = this.settings.stateDir;
    for (const folder of WORD_FOLDERS) {
      const dir = path.join(root, folder);
      for (const name of list(dir)) {
        if (/\.(?:tmp|txt)$/.test(name)) removeOld(path.join(dir, name));
      }
    }
    for (const name of ['flusher.lock', 'forgets.json', 'forgets.json.lock']) removeOld(path.join(root, name));
    const results = path.join(root, 'results');
    for (const name of list(results)) removeOld(path.join(results, name));
    try { removeDirectory(results); } catch { /* not empty, or none */ }
  }

  cleanResults() {
    let names = [];
    try {
      names = fs.readdirSync(this.resultsDir);
    } catch {
      return;
    }
    for (const name of names) {
      const file = path.join(this.resultsDir, name);
      try {
        const age = Date.now() - fs.statSync(file).mtimeMs;
        if (age > RESULT_KEEP_MS) removeFile(file);
        // Expiring quoted words does not deliver the note.
        else if (age > RESULT_QUOTE_GRACE_MS * 30) {
          const row = readJson(file);
          if (row?.sealed) writeFileAtomic(file, JSON.stringify(countsOf(row)));
        }
      } catch {
        // gone
      }
    }
  }
}

// What an in-chat forget outcome did: memories and sentences it removed, and
// the other memories it left unreadable or reworded.
function removedBy(item) {
  return (Number(item.forgotten) || 0) + (Number(item.withheld) || 0) + (Number(item.dependents) || 0)
    + (Number(item.unreadable) || 0) + (Number(item.reworded) || 0) + (Number(item.photos) || 0);
}

const sumOf = (list, field) => list.reduce((total, entry) => total + (Number(entry[field]) || 0), 0);

// A saved turn reports cumulative totals. Notices already given hold increments.
// At publication, pending totals also cover removals that have already retired quotes.
function additionalCounts(item, own, told, pending = []) {
  const same = entry => entry?.key === item.key && (entry.order ?? 0) >= own.since;
  const before = [...own.results, ...told.filter(same)];
  const waiting = pending.filter(entry => entry?.earlier && same(entry));
  const extra = (total, field) => {
    const covered = Math.max(sumOf(before, field), ...waiting.map(row => Number(row[total]) || 0));
    return Math.max(0, (Number(item[total]) || 0) - covered);
  };
  return {
    before, memories: extra('forgotten', 'memories'), sentences: extra('withheld', 'sentences'),
  };
}

// The memories a forget outcome forgot whole: named (`bundled`) or counted (`whole`).
function wholeOf(result) {
  return (Array.isArray(result.bundled) ? result.bundled.filter(Boolean).length : 0) + (Number(result.whole) || 0);
}

// The memories an outcome said still mention the forgotten value, by memoryKey.
function stillKeysOf(result) {
  return Array.isArray(result.stillKeys) ? result.stillKeys : (Array.isArray(result.still) ? result.still : []).map(({ key }) => key);
}

/**
 * A forget outcome without any memory text: its status, `reason` and counts (`whole`:
 * memories forgotten whole; `dependents`, `unreadable`, `reworded`: other
 * memories the forget affected, and `affectedKeys`, those memories by
 * memoryKey), and for a request the in-chat check reads too, its `key` and
 * when its forget started (`created`); a background read's forgets by request id (`requests`).
 */
function countsOf(result) {
  const { status, forgotten, sentences, earlier, earlierSentences, changed, code, at, created, dependents, unreadable, reworded, affectedKeys, key, requests } = result;
  const whole = wholeOf(result);
  return {
    status, forgotten, sentences, earlier, earlierSentences, changed, code, at, created, key, affectedKeys,
    order: result.order, startedOrder: result.startedOrder,
    ...(stillKeysOf(result).length ? { stillKeys: stillKeysOf(result) } : {}),
    ...partOnly(result), ...(result.asked ? { asked: result.asked } : {}), ...(result.reason ? { reason: result.reason } : {}),
    ...(result.photo_notice ? { photo_notice: result.photo_notice } : {}),
    ...(result.photos > 0 ? { photos: result.photos } : {}),
    ...(whole > 0 ? { whole } : {}), ...(dependents > 0 ? { dependents } : {}), ...(unreadable > 0 ? { unreadable } : {}),
    ...(reworded > 0 ? { reworded } : {}), ...(Array.isArray(requests) ? { requests } : {}),
    ended: ['declined', 'expired'].includes(result.ended) ? result.ended : undefined,
    read: result.read,
  };
}

// A forget of a request the service's in-chat check reads too: its
// request's key and when it started, kept with its outcome so the in-chat
// outcome of the same request is told only beyond it (takeChatForgets).
function inChatTag(job) {
  return job?.inChat === true && typeof job.body?.statement === 'string'
    ? { inChat: true, key: requestKey(job.body.statement), created: job.created }
    : {};
}

// The service's key of a request whose forget ended in a question (hasAsked).
function askedTag(job) {
  return typeof job.body?.request_key === 'string' ? { asked: job.body.request_key } : {};
}

// ---------------------------------------------------------------- flusher

// How the log names a job: the number of its file, and the last request about it that the
// service answered (`request`, noted on the entry), which has a line in the service's log.
const jobFields = (entry) => ({ job: entry.number, req: entry.request });

// What becomes of a read that could not be made. The service reads the message
// again when its turn is stored, so the user hears nothing (`unread`); one that no
// Add holds (`alone`), or that the model refuses to read, is `lost`, which is told.
const unreadOf = (job, read) => (job.alone === true || read?.status === 'refused' ? 'lost' : 'unread');

// A job leaves the queue once what became of it is written: its outcome (`result`) and what the
// service forgot by itself (`forgets`). Else the same request is sent again later, and the
// service answers it as before. Returns whether the job is gone.
async function finish(queue, entry, job, { result = null, forgets = [] } = {}) {
  const unwritten = await queue.addChatForgets(forgets, entry.name)
    ?? (result && queue.writeResult(job.request_id, result, job.order));
  if (unwritten) retryLater(queue, entry, job, unwritten, backoffMs(queue.settings, job));
  else removeFile(entry.file);
  return !unwritten;
}

// A dropped forget leaves a failed outcome, which counts nothing; it stays while that cannot be
// written. Returns whether the job is gone.
function drop(queue, entry, job, why, status) {
  if (job?.kind === 'forget') {
    const unwritten = queue.writeResult(job.request_id, job.read === true
      ? { status: unreadOf(job), requests: [], ended: job.ended }
      : { status: 'failed', code: why.split(' ')[0], ...inChatTag(job) }, job.order);
    if (unwritten && why !== 'unreadable') {
      retryLater(queue, entry, job, unwritten, backoffMs(queue.settings, job));
      return false;
    }
  }
  removeFile(entry.file);
  const failure = /^(\d{3}) ([a-z_]+)$/.exec(why);
  queue.log.warn(job?.kind === 'forget' ? 'forget-drop' : 'drop', {
    ...jobFields(entry), code: failure?.[2] ?? why, status: status ?? Number(failure?.[1]),
    attempts: job?.attempts, plans: job?.conflicts,
  });
  return true;
}

// A batch the service saved (it answered 202) and never confirmed stored by
// the age limit: the service still holds it and completes it by itself; the
// queue only stops reading it, and says so.
function letGo(queue, entry) {
  removeFile(entry.file);
  queue.log.warn('abandoned', jobFields(entry));
}

// The jobs behind a batch no longer wait for it: it could not be saved for a
// reason of its own, or the service saved it and its result does not come.
// It stays queued and is sent again until the service has stored it. Its
// messages keep their time, so a forget that goes before it still takes them.
function passOver(queue, entry, job, why) {
  if (!job.passed) {
    queue.log.warn('passed', { ...jobFields(entry), code: why, attempts: job.attempts });
    noteFailure(job, why);
  }
  job.passed = true;
  retryLater(queue, entry, job, why, backoffMs(queue.settings, { attempts: PASSED_BACKOFF }));
}

// Write a job whose lock is held.
function write(queue, entry, job) {
  try {
    writeWords(queue.settings, entry.file, job);
    return true;
  } catch (error) {
    queue.log.warnOnce('queue-write', { code: errKind(error) });
    if (fileBusy(error)) throw error;
    return false;
  }
}

// Write a job this flusher claimed: no other process changes it while its file
// says `sending`, so it is written also when the lock cannot be taken.
function save(queue, entry, job) {
  if (job.nextAt > Date.now()) job.retryClock = timerStart();
  let lock = null;
  try {
    lock = waitLock(wordsLock(entry.file), { staleMs: JOB_LOCK_STALE_MS });
  } catch {
    // the write below says what is wrong
  }
  write(queue, entry, job);
  releaseLock(lock);
}

function retryOrDrop(queue, entry, job, why, delay) {
  if (job.attempts < queue.settings.captureMaxAttempts) retryLater(queue, entry, job, why, delay);
  else if (job.kind === 'forget') drop(queue, entry, job, why);
  else passOver(queue, entry, job, why);
}

// Why the last try did not save the job (an error kind or code): a person is told so
// (folders.mjs queuedLine), and a forget tool waits for no job the service could not even
// be reached for (dsh/automem.mjs).
function noteFailure(job, why) {
  job.lastFailure = String(why ?? '');
  job.lastFailureAt = Date.now();
}

// The first try of a job that fails for a reason leaves a warning: without it nothing says why
// a turn is not saved while the service cannot be reached. The tries after it are details.
function retryLater(queue, entry, job, why, delay) {
  job.nextAt = Date.now() + delay;
  const before = job.lastFailure;
  noteFailure(job, why);
  const fields = { ...jobFields(entry), ms: delay, code: why };
  if (job.lastFailure === before) queue.log.debug('retry', fields);
  else queue.log.warnOnce('retry', fields);
  save(queue, entry, job);
}

// The service answered `429 delivery_busy`: it holds the job back for now
// (a session's new batch while an earlier one completes, a forget or a
// completion of the same user in progress, a receiver not ready). That is a
// wait, not a failure: the job keeps its attempts and its place, so the jobs
// behind it wait and the service receives them in order. A forget is given up,
// and its user told, after `captureBusyMaxWaitMs` of such answers; any other
// answer starts that clock again (endBusy). A batch waits for as long as it takes.
function waitBusy(queue, entry, job, delay) {
  const at = Date.now();
  noteFailure(job, 'delivery_busy');
  job.attempts = Math.max(0, job.attempts - 1);
  job.busySince ??= at;
  job.busyTries = (job.busyTries || 0) + 1;
  const waited = at - job.busySince;
  if (job.kind === 'forget' && waited > (queue.settings.captureBusyMaxWaitMs ?? CAPTURE_BUSY_MAX_WAIT_MS)) {
    drop(queue, entry, job, 'delivery_busy');
    return;
  }
  const wait = delay ?? backoffMs(queue.settings, { attempts: job.busyTries });
  job.nextAt = at + wait;
  save(queue, entry, job);
  queue.log.debug('busy', { ...jobFields(entry), ms: wait });
}

// A blocked route costs no attempt. The job keeps its place, and time held
// does not count toward its age (heldOf, up to MAX_HELD_MS).
function hold(queue, entry, job, why) {
  const at = Date.now();
  if (Number.isFinite(job.heldAt)) job.heldMs = (Number(job.heldMs) || 0) + Math.max(0, at - job.heldAt);
  job.heldAt = at;
  noteFailure(job, why);
  job.attempts = Math.max(0, job.attempts - 1);
  job.nextAt = Date.now() + backoffMs(queue.settings, { attempts: Math.min(job.held = (job.held || 0) + 1, 6) });
  save(queue, entry, job);
  queue.log.debug('held', { ...jobFields(entry), code: why });
}

function endBusy(job) {
  delete job.busySince;
  delete job.busyTries;
}

// Any outcome other than a hold ends the time held: it is kept in heldMs.
function endHeld(job) {
  if (!Number.isFinite(job.heldAt)) return;
  job.heldMs = (Number(job.heldMs) || 0) + Math.max(0, Date.now() - job.heldAt);
  delete job.heldAt;
}

/** Time held back from delivery, excluded from the job's age up to MAX_HELD_MS. */
function heldOf(job, now = Date.now()) {
  const open = Number.isFinite(job?.heldAt) ? Math.max(0, now - job.heldAt) : 0;
  return Math.min(MAX_HELD_MS, (Number(job?.heldMs) || 0) + open);
}

// Whether a job's attempt reached the service. One that did is a contact: recall and the
// other jobs do not wait out the delays of an outage.
function noteReach(queue, job, reached) {
  if (!reached) {
    job.unreachableAt = Date.now();
    job.lastContact = queue.contactId();
    return;
  }
  delete job.unreachableAt;
  delete job.lastContact;
  queue.noteContact();
}

// On this host the increase in uptime is a lower bound on elapsed time, even
// across a reboot. A corrected clock cannot extend a relative wait for a year.
function timerStart() {
  return { host: hostName(), at: Date.now(), up: Math.round(os.uptime() * 1000) };
}

function dueAfter(deadline, start) {
  const end = Number(deadline) || 0;
  if (!end || !start || start.host !== hostName()) return end;
  const up = Math.round(os.uptime() * 1000);
  const elapsed = up < start.up ? up : up - start.up;
  const lag = elapsed - (Date.now() - start.at);
  return lag > 1000 ? end - lag : end;
}

// When a job is due: its retry time, not before a pause (a refused token).
// A job whose last attempt could not reach the service is due at once when a
// hook has reached it since; a job the service held back (busy, its spend
// cap) keeps the time the service gave.
function dueAt(job, paused, contact) {
  const next = dueAfter(job?.nextAt, job?.retryClock);
  return reconnected(job?.lastContact, contact) ? paused : Math.max(paused, next);
}

// When a job is next due, of those that none holds back (Infinity for none), and the one
// that holds the others: the first batch neither saved nor passed over, or a forget.
function nextDue(queue, entries, paused, contact) {
  let due = Infinity;
  for (const entry of entries) {
    const job = readJson(entry.file);
    if (!validJob(job)) return { due: 0, blocking: null };
    if (!queue.owns(job)) continue;
    due = Math.min(due, dueAt(job, paused, contact));
    if (job.kind === 'forget' || !(job.accepted || job.passed)) return { due, blocking: job };
  }
  return { due, blocking: null };
}

function capQueue(queue, entries) {
  const adds = entries.filter((entry) => {
    const job = readJson(entry.file, { busyThrows: true });
    return validJob(job) && queue.owns(job)
      && job.kind !== 'forget' && !job.accepted && !job.sending;
  });
  const over = adds.length - queue.settings.captureQueueMax;
  if (over <= 0) return;
  for (const entry of adds.slice(0, over)) {
    const epoch = readJson(entry.file)?.stoppedCapture;
    if (epoch) queue.noteCaptureLoss(epoch);
    removeFile(entry.file);
  }
  queue.log.warn('overflow', { count: over });
}

// Reporting never creates a missing state key.
function recordedCredential(settings, stateDir) {
  try {
    const file = path.join(stateDir, 'state.key');
    const stat = fs.lstatSync(file);
    if (stat.isFile() && stat.size === 32) {
      return ownerCredential(settings, readOwn(file));
    }
  } catch {
    return null;
  }
  return null;
}

/** Count jobs by their delivery state without copying names or message text to the report. */
export function queueReport(settings, env) {
  const current = ownerKey(settings.url, settings.userId, settings.store);
  const counts = new Map();
  function count(reason) {
    counts.set(reason, (counts.get(reason) ?? 0) + 1);
  }
  for (const stateDir of stateFolders(settings.stateDir, env)) {
    const owners = path.join(stateDir, 'owners');
    const state = readJson(path.join(owners, current, 'state.json'));
    const refused = state?.pausedUntil > Date.now() && state.refused;
    let credential;
    for (const name of namesIn(owners)) {
      const folder = path.join(owners, name);
      const chat = readJson(path.join(folder, 'chat-forgets.json'))?.items;
      const held = readJson(path.join(folder, 'forgets.json'))?.items;
      const waiting = Array.isArray(held) && held.some(item => {
        if (item?.ended || item?.summary) return true;
        if (typeof item?.requestId !== 'string') return false;
        const file = path.join(folder, 'results', sha16(item.requestId) + '.json');
        // Reading erases private words. Publication removes the pending item.
        return Boolean(readJson(file));
      });
      if (waiting || (Array.isArray(chat) && chat.length)) {
        count('folder with a reply waiting for its original chat');
      }
    }
    const dir = path.join(stateDir, 'queue');
    for (const name of namesIn(dir)) {
      if (name.endsWith('.tmp')) {
        count('unfinished write, not sent');
        continue;
      }
      if (!name.endsWith('.json')) continue;
      const match = JOB_FILE.exec(name);
      const job = readJson(path.join(dir, name));
      if (!match || !validJob(job) || ownerOfJob(job, settings.url) !== match[4]) {
        count('unreadable job, not sent');
        continue;
      }
      const kind = job.accepted ? 'receipt' : job.kind === 'forget' ? 'forget' : 'save';
      if (!job.store && settings.store) {
        count(kind + ' with only an address, waiting for its original sender');
      } else if (match[4] !== current) {
        count(kind + ' for another store or user, waiting for its settings');
      } else if (settings.problem) {
        count(kind + ' waiting for valid settings');
      } else {
        if ((job.credential || refused) && credential === undefined) {
          credential = recordedCredential(settings, stateDir);
        }
        if (job.credential && job.credential !== credential) {
          count(kind + ' waiting for the original credential');
        } else if (refused && refused === credential) {
          count(kind + ' paused because the service refused the credential');
        } else if (job.lastFailure === 'private_dataset') {
          count(kind + ' held here because of a private dataset name');
        } else if (job.unreachableAt) {
          count(kind + ' waiting for the service to answer');
        } else {
          count(kind + ' waiting for delivery');
        }
      }
    }
  }
  return [...counts].map(([reason, n]) => n + ' x ' + reason).join(', ');
}

/** Wake this user's senders even when the host that queued the job no longer runs. */
export function wakeQueues(settings, env, log, { skip, sync = false, execPath } = {}) {
  if (settings.problem || !settings.url) return;
  const owner = ownerKey(settings.url, settings.userId, settings.store);
  for (const stateDir of stateFolders(settings.stateDir, env)) {
    if (stateDir === skip) continue;
    if (!namesIn(path.join(stateDir, 'queue')).some(name => JOB_FILE.exec(name)?.[4] === owner)) {
      continue;
    }
    try {
      const dir = fs.realpathSync.native(stateDir);
      const queue = new DiskQueue({ ...settings, stateDir: dir, redelivery: true }, log);
      queue.startFlusher({ env, sync, execPath });
    } catch (error) {
      log.warnOnce('flusher-spawn', { code: errKind(error) });
    }
  }
}

// Whether this user's jobs for another service were left in the folder: a
// changed QUOTEMEM_URL. They stay for that service's flusher.
function leftElsewhere(queue, settings, log) {
  const others = queue.entries({ every: true });
  if (others.length === 0) return false;
  const mine = others.some((entry) => {
    const data = readJson(entry.file);
    return validJob(data) && data.body.user_id === settings.userId
      && ownerOfJob(data, settings.url) !== queue.owner;
  });
  if (mine) log.warnOnce('queue-elsewhere');
  return mine;
}

/**
 * Send the settings owner's queued jobs in order until none is left, the
 * next retry is further off than `settings.flusherMaxWaitMs`, or `signal`
 * aborts. Only one flusher runs per owner. A partial lock gets one retry
 * after its write window. A held lock returns `busy`, as does a flusher
 * that finds its lock taken over before its next job.
 * Other owners' jobs (another user, another service) are never sent: each
 * owner's own flusher sends them, with that owner's settings.
 * @returns {Promise<'empty'|'busy'|'waiting'|'paused'|'stopped'|'foreign'>} `foreign`:
 *   nothing of this owner is left, but this user's jobs for another service are.
 */
// Sleep for `ms`, or until a job of this owner not among `entries` is queued.
async function sleepUntilQueued(queue, entries, ms, signal) {
  const known = new Set(entries.map((entry) => entry.name));
  const end = Date.now() + ms;
  while (!signal?.aborted && Date.now() < end) {
    await sleep(Math.min(NEW_JOB_CHECK_MS, end - Date.now()), signal);
    if (queue.entries().some((entry) => !known.has(entry.name))) return;
  }
}

// A sender can outlive the listener. Use only its own store's live address record.
function followStore(settings) {
  if (!currentStore(settings)) return false;
  if (!settings.store || !settings.localService?.followsStore) return true;
  const { dataDir } = settings.localService;
  const token = tokenAgain(settings);
  if (token) settings.token = token;
  const record = recordedAddress(process.env, dataDir, null, { known: settings.url });
  if (!record || record.url === settings.url) return true;
  const { hostname, port } = new URL(record.url);
  settings.url = record.url;
  settings.localService = {
    ...settings.localService, host: hostname.replace(/^\[|\]$/g, ''), port: Number(port),
  };
  return true;
}

// A job is due when its service answers a probe again.
async function reached(queue, job, paused) {
  if (!queue.mayProbe(job, paused)) return false;
  queue.noteProbe();
  if (!followStore(queue.settings)) return false;
  if (!await healthOk(queue.settings, PROBE_TIMEOUT_MS)) return false;
  queue.noteContact();
  queue.log.debug('recovered');
  return true;
}

// Sleep for `ms`, or until the service the blocking job could not reach answers a hook or a probe.
async function sleepUntilReached(queue, job, paused, ms, signal) {
  const end = Date.now() + ms;
  while (!signal?.aborted && Date.now() < end) {
    if (job.unreachableAt && reconnected(job.lastContact, queue.contactId())) return;
    if (await reached(queue, job, paused)) return;
    await sleep(Math.min(CONTACT_CHECK_MS, end - Date.now()), signal);
  }
}

export async function runFlusher(settings, log, { signal, maxLifetimeMs = MAX_LIFETIME_MS, maxWaitMs = settings.flusherMaxWaitMs } = {}) {
  if (signal?.aborted) return 'stopped';
  if (!followStore(settings)) return 'foreign';
  const queue = new DiskQueue(settings, log);
  const lockOptions = { staleMs: FLUSHER_STALE_MS };
  let handle = tryLock(queue.lockFile, lockOptions);
  if (!handle) {
    const { held, retryAfterMs } = lockStatus(queue.lockFile, lockOptions);
    if (held && retryAfterMs === null) return 'busy';
    await sleep(retryAfterMs ?? NEW_JOB_CHECK_MS, signal);
    if (signal?.aborted) return 'stopped';
    handle = tryLock(queue.lockFile, lockOptions);
    if (!handle) {
      if (lockStatus(queue.lockFile, lockOptions).held) return 'busy';
      throw Object.assign(new Error('the flusher lock could not be written'), { code: 'EBUSY' });
    }
  }
  const heartbeat = setInterval(() => { if (handle) touchLock(handle); }, HEARTBEAT_MS);
  heartbeat.unref?.();
  const started = Date.now();
  queue.cleanResults();
  queue.cleanLegacy();
  try {
    for (;;) {
      if (signal?.aborted) return 'stopped';
      // A flusher whose lock was broken (the machine slept past the stale
      // time, and a second flusher took over) stops at once, so two never
      // send the same queue.
      if (handle && !touchLock(handle)) {
        handle = null;
        log.warnOnce('flusher-lock-lost');
        return 'busy';
      }
      let entries = queue.entries();
      if (entries.length === 0) {
        // Release, then look again: a hook that saw the lock held did not
        // start a flusher, and its job was written before this release.
        releaseLock(handle);
        handle = null;
        if (queue.entries().length === 0) return leftElsewhere(queue, settings, log) ? 'foreign' : 'empty';
        handle = tryLock(queue.lockFile, { staleMs: FLUSHER_STALE_MS });
        if (!handle) return 'busy';
        continue;
      }
      // Leave every job in place until its service answers or the store changes.
      if (storeRefusal(settings.localService)
          && !await healthOk(settings, PROBE_TIMEOUT_MS)) return 'paused';
      if (!settings.redelivery && entries.length > settings.captureQueueMax) {
        capQueue(queue, entries);
        entries = queue.entries();
      }
      // The next job to act on, in queue order. A batch the service has
      // acknowledged (202, saved and completing by itself) is only read again
      // when its poll is due, and the batches behind it are sent meanwhile; a
      // job not yet acknowledged holds everything behind it, and a forget
      // waits until every batch before it is stored, so it finds what was
      // said before it.
      const now = Date.now();
      const queueState = queue.state();
      const paused = queue.pausedUntil();
      // The service completes one user's batches one at a time, in order: a
      // saved batch waits while the ones before it complete. So the time a
      // saved batch may stay unconfirmed runs from the last batch stored, and
      // never while the service's daily spend cap may hold its batches (it
      // starts no completion then): it runs from the cap's reset.
      const progress = Math.max(Number(queueState.storedAt) || 0, Number(queueState.cappedUntil) || 0);
      const contact = queue.contactId();
      let entry = null;
      let job = null;
      let wake = Infinity;
      const heldBatches = [];
      let foreign = false;
      // The job that holds the queue until its retry, when it is one that
      // could not reach the service.
      let blocking = null;
      for (const candidate of entries) {
        const data = readJson(candidate.file, { busyThrows: true });
        if (!data && !fs.existsSync(candidate.file)) continue; // taken out meanwhile
        if (!validJob(data)) {
          drop(queue, candidate, data, 'unreadable');
          continue;
        }
        if (!queue.owns(data)) {
          foreign = true;
          continue;
        }
        if (data.sending && data.kind === 'forget' && Number.isSafeInteger(data.order)) {
          const receipt = readJson(queue.resultFile(data.request_id), { busyThrows: true });
          if (receipt?.startedOrder === data.order && receipt.status) {
            removeFile(candidate.file);
            continue;
          }
        }
        if (data.sending && data.kind !== 'forget') {
          const file = readJson(queue.chatForgetsFile, { busyThrows: true });
          if (queue.publishedBatches(file).includes(candidate.name)) {
            removeFile(candidate.file);
            continue;
          }
        }
        // A saved batch's time held by the spend cap does not age it: the
        // service starts its completion only on a resend after the cap ended.
        const capped = data.accepted ? Number(data.cappedMs) || 0 : 0;
        // Nor does the time a blocked route held it back (heldOf).
        const age = settings.redelivery && Number.isFinite(data.maxAgeMs)
          ? data.maxAgeMs : settings.captureMaxAgeMs;
        const maxAge = data.kind === 'forget' ? forgetKeepMs({ captureMaxAgeMs: age })
          : data.stoppedCapture ? Math.max(age, STOPPED_CAPTURE_AGE_MS) : age;
        if (now - data.created - capped - heldOf(data, now) > maxAge) {
          if (data.accepted) letGo(queue, candidate);
          else {
            if (data.stoppedCapture) queue.noteCaptureLoss(data.stoppedCapture);
            if (!drop(queue, candidate, data, 'expired')) return 'waiting';
          }
          continue;
        }
        // A batch the service saved but has not confirmed while no batch was
        // stored for a long time (its reads keep hanging, or the service is
        // held) is passed over: the service still has it, and the forgets
        // behind it must not wait for a day.
        if (data.accepted && !data.passed && now - Math.max(Number(data.acceptedAt) || data.created, progress) > (settings.acceptedMaxWaitMs ?? ACCEPTED_MAX_WAIT_MS)) {
          passOver(queue, candidate, data);
          continue;
        }
        const due = dueAt(data, paused, contact);
        if (data.kind !== 'forget' && (data.accepted || data.passed)) {
          if (due <= now) {
            entry = candidate;
            job = data;
            break;
          }
          wake = Math.min(wake, due);
          if (!data.passed) heldBatches.push(data.body);
          continue;
        }
        // A keyed prepare can finalize a no-match shared with the turn's Add.
        // Wait for earlier Adds from this session to finish before preparing it.
        // A batch that starts at the forget turn can settle the same request.
        if (data.kind === 'forget' && heldBatches.length > 0) {
          if (data.inChat !== true) break;
          if (data.body.request_key && heldBatches.some((batch) => batch.session_id === data.body.client_session_id
            && (!data.readTurnKey || batch.messages[0]?.forget_turn_key !== data.readTurnKey))) break;
          if (now - data.created < FORGET_EARLIER_WAIT_MS) {
            wake = Math.min(wake, Math.max(due, data.created + FORGET_EARLIER_WAIT_MS));
            break;
          }
        }
        if (due <= now) {
          entry = candidate;
          job = data;
        } else {
          wake = Math.min(wake, due);
          blocking = data;
        }
        break;
      }
      if (!entry) {
        if (foreign && !Number.isFinite(wake)) {
          log.warnOnce('queue-elsewhere');
          return 'foreign';
        }
        if (Number.isFinite(wake)) {
          const wait = wake - now;
          // A later flusher checks the settings again.
          if (paused > now) return 'paused';
          if (wait > maxWaitMs || now + wait - started > maxLifetimeMs) {
            // A service that could not be reached may answer again: one
            // probe, at most every PROBE_EVERY_MS; a 2xx makes that job due.
            if (await reached(queue, blocking, paused)) continue;
            return 'waiting';
          }
          // Nothing unsent holds the queue: a job queued during the wait is
          // sent when it appears, not after the wait. One that could not
          // reach the service goes on as soon as the service answers.
          if (blocking === null) await sleepUntilQueued(queue, entries, wait, signal);
          else await sleepUntilReached(queue, blocking, paused, wait, signal);
          continue;
        }
        continue;
      }
      if (now - started > maxLifetimeMs) return 'waiting';
      if (!followStore(settings)) return 'foreign';
      if (!job.sending && !job.maybeSent && !job.accepted
        && (job.secrets || keepsSecrets(settings))) {
        await refreshPrivacy(settings);
        if (signal?.aborted) return 'stopped';
        if (!touchLock(handle)) return 'busy';
      }
      // Claim the current body, including any cleanup since the directory scan.
      // The lock covers the change to sending, never a network wait.
      const claim = tryLock(wordsLock(entry.file), { staleMs: JOB_LOCK_STALE_MS });
      if (!claim) {
        await sleep(10, signal);
        continue;
      }
      try {
        job = readJson(entry.file);
        if (!validJob(job) || !queue.owns(job)) continue;
        if (job.sending) job.maybeSent = true;
        if (job.secrets && !keepsSecrets(settings)) hideUnsent(job);
        job.attempts = (job.attempts || 0) + 1;
        job.sending = true;
        if (!write(queue, entry, job)) return 'waiting';
      } finally {
        releaseLock(claim);
      }
      const reading = job.kind !== 'forget' && job.accepted;
      const readLimit = Math.min(settings.captureTimeoutMs, settings.acceptedReadTimeoutMs ?? ACCEPTED_READ_TIMEOUT_MS);
      const attempt = AbortSignal.timeout(reading ? readLimit : settings.captureTimeoutMs);
      const all = signal ? AbortSignal.any([attempt, signal]) : attempt;
      job.sending = false;
      const target = settings.userScope === job.userScope
        ? settings : { ...settings, userScope: job.userScope };
      if (job.kind === 'forget' && job.read === true) {
        // A message the hook could not have read in time (HookMemory.queueRead):
        // the service reads it now, and each request it finds is queued as a
        // forget of its own in this job's place: what the user said later is
        // sent after it. The outcome lists them (`read`), or says the message
        // asks none (`none`), that the parse could not settle it (`unsure`) or
        // that nobody read it (`unreadOf`): nothing is forgotten then.
        const read = await withRequest(() => readForgetRequests(
          target, queuedRead(target, job), { signal: all }));
        entry.request = read.request;
        if (signal?.aborted) return 'stopped';
        const busy = read.status === 'retry' && read.code === 'delivery_busy';
        if (!busy) endBusy(job);
        if (!read.held) endHeld(job);
        noteReach(queue, job, !(read.status === 'retry' && read.transport));
        // The service can close a question before it can read the message itself.
        if (read.ended) job.ended = read.ended;
        if (read.over) delete job.body.choose_ref;
        if (read.status === 'retry') {
          if (busy) waitBusy(queue, entry, job, read.delay);
          else if (read.held) hold(queue, entry, job, read.code);
          else retryOrDrop(queue, entry, job, read.code, read.delay ?? backoffMs(settings, job));
          continue;
        }
        if (read.status === 'auth') {
          queue.pause(queue.credential);
          log.warnOnce('capture-auth', jobFields(entry));
          retryOrDrop(queue, entry, job, read.code, 0);
          continue;
        }
        const ids = [];
        if (read.status === 'requests') {
          const session = job.body?.client_session_id;
          const forgets = [];
          for (const { statement, requestKey: key, choiceRef } of read.requests) {
            const body = forgetBody(settings, session, job.request_id, statement, { requestKey: key, choiceRef });
            if (!body) continue;
            forgets.push({
              kind: 'forget', request_id: body.request_id, body,
              readTurnKey: job.body.turn_key, saidAt: job.saidAt, inChat: true, quiet: true,
              url: settings.url, created: Date.now(), attempts: 0, nextAt: 0,
            });
            ids.push(body.request_id);
          }
          if (job.before && forgets.length) {
            const { HookMemory } = await import('./hooks.mjs');
            const memory = new HookMemory({
              settings: target, log, host: 'idle', label: job.before.label,
            });
            await memory.beforeRead(job, entry.number);
          }
          queue.enqueue(forgets, { replaces: { number: entry.number, job } });
        }
        const answered = ['requests', 'none', 'unsure', 'choose'].includes(read.status);
        const status = !answered ? unreadOf(job, read) : read.status === 'requests' ? 'read' : read.status;
        if (!answered) log.warn('unread', { ...jobFields(entry), code: read.code });
        const gone = await finish(queue, entry, job, {
          result: { status, requests: ids, ended: job.ended },
          forgets: read.status === 'choose' ? [{ status: 'choose', reference: read.reference, session: job.body.client_session_id }] : [],
        });
        if (gone) log.debug('read', { ...jobFields(entry), count: ids.length });
        continue;
      }
      if (job.kind === 'forget') {
        // An older queue may contain a background replay with no source.
        // Never let it fall through as a fresh, unrestricted request.
        if (job.quiet && !job.inChat) {
          drop(queue, entry, job, 'missing_source');
          continue;
        }
        const { request, ...result } = await withRequest(() => runForget(
          target, job.body, { signal: all, carry: job.carry ?? null }));
        entry.request = request;
        if (signal?.aborted) return 'stopped';
        const busy = result.status === 'retry' && result.code === 'delivery_busy';
        if (!busy) endBusy(job);
        if (!result.held) endHeld(job);
        noteReach(queue, job, !(result.status === 'retry' && result.transport));
        if (result.status === 'choose') {
          await finish(queue, entry, job, {
            result: { status: 'choose', ...askedTag(job) },
            forgets: [{ status: 'choose', reference: result.reference, session: job.body.client_session_id }],
          });
        } else if (['forgotten', 'incomplete', 'already', 'nothing', 'which_one', 'none'].includes(result.status)) {
          if (job.body.request_key && !job.body.choose_ref && ['forgotten', 'already'].includes(result.status)) {
            noteForgetTime(process.env, settings, job.saidAt ?? job.created);
          }
          // An outcome keeps memory text only while the hook that asked may
          // still be waiting to quote it (until its forget deadline); one no
          // note quotes (from a transcript or too late) is kept
          // as counts only.
          const waited = job.quiet !== true && Date.now() - Number(job.created) < (settings.forgetTimeoutMs ?? 1800) + RESULT_QUOTE_GRACE_MS;
          // The request's key: the service's in-chat outcome of the same
          // request is told only beyond these counts (takeChatForgets).
          const keyed = { ...result, ...inChatTag(job), ...(result.status === 'which_one' ? askedTag(job) : {}) };
          const stays = stillKeysOf(keyed);
          // What still mentions it is kept (sealed) for a later note too, until that is given.
          const gone = await finish(queue, entry, job, { result: {
            ...(!waited ? { ...countsOf(keyed), read: true } : keyed),
            ...(stays.length ? { still: keyed.still, stillKeys: stays, ...(keyed.stillMore ? { stillMore: keyed.stillMore } : {}), read: false } : {}),
          } });
          if (gone) log.debug('forget', {
            ...jobFields(entry), forgotten: result.forgotten, sentences: result.sentences,
            earlier: result.earlier,
          });
        } else if (result.status === 'retry') {
          if (result.maybeDone) job.maybeSent = true;
          // A plan whose confirmation failed retryably is confirmed again
          // (the service resumes it); the counts so far are kept with it.
          job.carry = carryOnDisk(result.carry ?? null);
          job.conflicts = (job.conflicts || 0) + (result.conflict ? 1 : 0);
          if (job.conflicts >= FORGET_CONFLICT_ATTEMPTS) {
            drop(queue, entry, job, result.code);
            continue;
          }
          if (busy) waitBusy(queue, entry, job, result.delay);
          else if (result.held) hold(queue, entry, job, result.code);
          else retryOrDrop(queue, entry, job, result.code, result.delay ?? backoffMs(settings, job));
        } else if (result.status === 'auth') {
          queue.pause(queue.credential);
          log.warnOnce('capture-auth', jobFields(entry));
          retryOrDrop(queue, entry, job, result.code, 0);
        } else {
          drop(queue, entry, job, result.code);
        }
        continue;
      }
      const result = await withRequest(() => sendAdd(target, job, all));
      entry.request = result.request;
      // A batch the service has not saved and holds back as busy waits
      // (waitBusy); a saved one being read is never dropped anyway.
      const busy = result.kind === 'retry' && result.why === 'delivery_busy' && !reading;
      if (!busy) endBusy(job);
      if (result.kind !== 'held') endHeld(job);
      // A local refusal says nothing about connectivity. A probe cannot clear it.
      if (result.kind === 'held' && result.why === 'private_dataset') {
        delete job.unreachableAt;
        delete job.lastContact;
        if (job.lastFailure !== result.why) {
          log.warnOnce('held', { ...jobFields(entry), code: result.why });
        }
        queue.pause();
        hold(queue, entry, job, result.why);
        continue;
      }
      // Not reached (refused, reset, a network error, a listener that failed
      // its check): the next call that reaches the service makes it due at
      // once (dueAt). Any answer clears it.
      noteReach(queue, job, !((result.kind === 'error' && !(reading && attempt.aborted)) || result.kind === 'held'));
      if (result.kind === 'error' && reading && attempt.aborted && !signal?.aborted) {
        // A slow read of a batch the service already holds: still pending.
        const delay = pollDelayMs((job.polls = (job.polls || 0) + 1));
        job.attempts = 0;
        job.nextAt = Date.now() + delay;
        save(queue, entry, job);
        log.debug('pending', { ...jobFields(entry), ms: delay });
      } else if (result.kind === 'error') {
        if (signal?.aborted) return 'stopped'; // the job stays queued, marked as maybe sent
        if (result.sent) job.maybeSent = true;
        if (reading) {
          // The service holds the batch: a failed read (it is restarting, say)
          // is retried with backoff and never dropped for it; the age limit
          // still applies.
          const delay = backoffMs(settings, job);
          job.nextAt = Date.now() + delay;
          save(queue, entry, job);
          log.debug('retry-read', { ...jobFields(entry), ms: delay, code: result.why });
        } else {
          // One the service was not even reached for is no batch of its own trouble.
          const later = result.sent ? retryOrDrop : retryLater;
          later(queue, entry, job, result.why, backoffMs(settings, job));
        }
      } else if (result.kind === 'deleted') {
        // Final: the service stored nothing (the user was deleted after these turns were
        // said). Not noted as stored, so no prompt waits on it.
        removeFile(entry.file);
        log.warn('deleted', jobFields(entry));
      } else if (result.kind === 'stored') {
        // Noted before the batch is removed: a reader that finds it gone
        // reads the time of its store (HookMemory.queuedFor), and of the
        // service's own forget of a request in it, after which no earlier
        // message is recalled from this computer's files (recent.mjs).
        const at = Date.now();
        const heard = result.asked > 0 ? { chatForgetAt: at } : {};
        queue.setState({ ...queue.state(), storedAt: at, ...heard });
        // The service's in-chat forget of a request in this batch: the next
        // prompt of this user tells the user what it did.
        const gone = await finish(queue, entry, job, { forgets: [...result.forgets, ...(result.choices ?? [])] });
        if (gone) log.debug('stored', { ...jobFields(entry), count: result.forgets.length });
      } else if (result.kind === 'pending') {
        // Saved by the service, which completes it by itself; the identical
        // request is sent again later to read the result, never a new one,
        // when the service's Retry-After says, else on the poll schedule.
        const delay = job.passed ? backoffMs(settings, { attempts: PASSED_BACKOFF })
          : result.delay ?? pollDelayMs(job.accepted ? (job.polls = (job.polls || 0) + 1) : 0);
        if (!job.accepted) job.acceptedAt = Date.now();
        job.accepted = true;
        job.attempts = 0;
        job.nextAt = Date.now() + delay;
        save(queue, entry, job);
        log.debug('pending', { ...jobFields(entry), ms: delay });
      } else if (result.kind === 'deferred') {
        // The service's daily spend cap is reached (it answers so to a new
        // batch and to the resend of a saved one not yet stored). It ends at
        // the reset, or when the user raises the cap: the batch asks again as
        // often as the service says, without using up its attempts. A batch
        // not yet saved keeps its age limit. A saved one stays held, so the
        // forgets behind it keep waiting; its time up to the reset is not
        // counted toward its age (once, however often it asks) or its
        // unconfirmed time, which starts again at the reset.
        const at = Date.now();
        const reset = at + result.reset;
        job.attempts = Math.max(0, job.attempts - 1);
        job.nextAt = at + result.delay;
        if (job.accepted) {
          const counted = Math.max(at, Number(job.acceptedAt) || 0);
          job.cappedMs = (Number(job.cappedMs) || 0) + Math.max(0, reset - counted);
          job.acceptedAt = Math.max(counted, reset);
        }
        save(queue, entry, job);
        const capped = Number(queue.state().cappedUntil) || 0;
        if (reset > capped) queue.setState({ ...queue.state(), cappedUntil: reset });
        log.warnOnce('capture-deferred', jobFields(entry));
      } else if (result.kind === 'retry' && reading) {
        const delay = result.delay ?? backoffMs(settings, job);
        job.nextAt = Date.now() + delay;
        save(queue, entry, job);
        log.debug('retry-read', { ...jobFields(entry), ms: delay, code: result.why });
      } else if (busy) {
        waitBusy(queue, entry, job, result.delay);
      } else if (result.kind === 'held') {
        if (result.why === 'repair_required') {
          log.warnOnce('capture-repair', jobFields(entry));
        }
        if (result.why === 'multi_user_required') {
          log.warnOnce('multi-user', jobFields(entry));
        }
        hold(queue, entry, job, result.why);
      } else if (result.kind === 'retry') {
        retryOrDrop(queue, entry, job, result.why, result.delay ?? backoffMs(settings, job));
      } else if (result.kind === 'auth') {
        queue.pause(queue.credential);
        log.warnOnce('capture-auth', { ...jobFields(entry), status: result.status });
        retryLater(queue, entry, job, result.why, 0);
      } else if (result.kind === 'rotate') {
        rotateJob(job);
        save(queue, entry, job);
      } else {
        drop(queue, entry, job, result.why, result.status);
      }
    }
  } finally {
    clearInterval(heartbeat);
    releaseLock(handle);
    pruneForgotten(process.env, settings);
  }
}
