// A zero-dependency JSON client for the QuoteMem HTTP service.
//
// node:http rather than fetch: /memory/add answers only when the memories are
// searchable, which can outlast fetch's default header timeout.
import { AsyncLocalStorage } from 'node:async_hooks';

import { ensureService, refused, olderState } from './autostart.mjs';
import { CLIENT_HEADER, datasetName } from './config.mjs';
import { checkListener, listenerConnection, onThisComputer, requestOn } from './listener.mjs';
import { GENERATION_HEADER, noteGeneration } from './history-kept.mjs';
import {
  declaredHeaders, leaving, noteLeftOut, privacyRequest, SECRETS_HEADER,
} from './secrets.mjs';
import { currentStore, serviceToken } from './token.mjs';

export { checkListener, listenerConnection, listenerProof, onThisComputer, pinnedUrl, requestOn } from './listener.mjs';

const MAX_RESPONSE_BYTES = 16 * 1024 * 1024;
const MAX_RETRY_AFTER_MS = 600_000;

/** The request header of a tool that keeps its users apart (the service's USER_SCOPE_HEADER). */
export const USER_SCOPE_HEADER = 'x-quotemem-user-scope';

/**
 * The header that names the tool a request comes from (`settings.client`,
 * resolveSettings), or none. Sent with every request that carries the token,
 * never with the listener check or /health.
 */
export function clientHeaders(settings) {
  const client = typeof settings?.client === 'string' && settings.client ? { [CLIENT_HEADER]: settings.client } : {};
  // A tool that keeps its users apart (OpenClaw's per-sender mode): a one-user
  // service refuses its requests (403 multi_user_required) instead of merging them.
  return settings?.userScope === 'separate' ? { ...client, [USER_SCOPE_HEADER]: 'separate' } : client;
}

// The id the service gave a request: the name of its line in the service's log.
const REQUEST_HEADER = 'x-quotemem-request';
const REQUEST_ID = /^[a-z]{10}$/;
const lastAnswer = new AsyncLocalStorage();

/**
 * Run `work`, which asks the service once or more, and add to its result `request`: the id of
 * the last request the service answered, when it gave one.
 * @template T
 * @param {() => Promise<T>} work
 * @returns {Promise<T & {request?: string}>}
 */
export async function withRequest(work) {
  const last = {};
  const result = await lastAnswer.run(last, work);
  return last.request ? { ...result, request: last.request } : result;
}

/** The auth header for the configured mode; the token is never logged. */
export function authHeaders(settings) {
  if (!settings.token) return {};
  if (settings.authMode === 'x-api-key') return { 'x-api-key': settings.token };
  return { authorization: `${settings.authMode === 'token' ? 'Token' : 'Bearer'} ${settings.token}` };
}

/**
 * The error of a request that was not sent because the listener failed
 * checkListener (`code` ELISTENER, `kind` the verdict's). `autostart`, for
 * the hooks to tell the user once (setupNote): `older` for services
 * the plugins started, `older-hand` for one the user
 * started, `listener` when another program answered without the token
 * (`foreign`). A listener that stalled or broke off (`no-answer`), as a
 * busy or paused service does, and one that cannot be checked yet
 * (`no-token`) get none: memory is just unavailable for now.
 */
function listenerRefusal(settings, verdict) {
  const older = verdict.kind === 'older' ? olderState(settings) : null;
  const message = `no token and no memory data were sent to ${settings.url}: the program `
    + `on its port is not shown to be this user's QuoteMem service: ${verdict.why} `
    + `(run \`quotemem doctor\`)`;
  settings.autostartLog?.warnOnce?.('listener', { code: verdict.kind });
  const autostart = older ?? (verdict.kind === 'foreign' ? 'listener' : undefined);
  return Object.assign(new Error(message), { code: 'ELISTENER', kind: verdict.kind, ...(autostart ? { autostart } : {}) });
}

/**
 * Nothing listens at a loopback URL: start the local service if it may be
 * started (`error.autostart` says how it went, `error.reason` why the last
 * start failed). This call still fails;
 * later calls find it. Returns `error`.
 */
function startOnRefusal(settings, error) {
  if (refused(error) && settings.localService) {
    try {
      const started = ensureService(settings, { log: settings.autostartLog });
      error.autostart = started.state;
      if (started.reason) error.reason = started.reason;
    } catch {
      // starting it is best effort
    }
  }
  return error;
}

function forStore(settings, verdict) {
  if (!verdict.ok || currentStore(settings)) return verdict;
  return { ok: false, kind: 'foreign', why: 'the selected data folder has changed stores' };
}

/** Redacting a dataset name would select a different store. In that case nothing leaves. */
export function remoteBody(body) {
  const dataset = datasetName(body?.user_id);
  return dataset !== null && leaving(dataset).kinds.length ? null : leaving(body);
}

/**
 * POST a JSON body to `settings.url + route`.
 * A private dataset name on a remote request gives a local 400 (private_dataset).
 * No network attempt is made. A queued save waits for its original user.
 * @param {object} [headers] - extra request headers (e.g. `prefer`).
 * @returns {Promise<{status: number, data: any, retryAfter?: string,
 *   forgets?: string, request?: string}>} `forgets`: the answer's
 *   x-quotemem-forgets header (a Search answer's: whether its user has a forget on record);
 *   `request`: the id of the request in the service's log. Rejects on a transport error or
 *   when `signal` aborts. The error's `sent`: the request may have reached the service, which
 *   may still be answering it (requestOn).
 */
export async function postJson(settings, route, body, signal, headers = {}) {
  try {
    return await postOnce(settings, route, body, signal, headers);
  } catch (error) {
    // The connection the check proved closed before the request went (a
    // service that is stopping): the request was not sent. Once more, checked anew
    // on a new connection.
    if (error?.code !== 'ELISTENER_CLOSED') throw error;
    return postOnce(settings, route, body, signal, headers);
  }
}

/**
 * GET `route` with the token, as `quotemem doctor` and `status` read
 * /agent/status: from a service on this computer only once the program on
 * its port proved it holds the token, on the connection the check went on.
 * @returns {Promise<{verdict: object, status?: number, body?: Buffer, data?: object, error?: string}>}
 *   `verdict`: checkListener's; `status` (0 with `error` on a transport
 *   failure) and the answer's `body` only when it passed; `data`, a 200
 *   answer's JSON.
 */
export async function checkedGet(settings, route, {
  timeoutMs = 3000, headersOnly = false, watch = false,
} = {}) {
  const connection = onThisComputer(settings.url) ? listenerConnection(settings.url) : null;
  try {
    const signal = AbortSignal.timeout(timeoutMs);
    const verdict = forStore(settings, await checkListener(settings, { connection, signal }));
    if (!verdict.ok) return { verdict };
    try {
      const get = () => requestOn(connection, verdict.url + route, {
        method: 'GET',
        headers: {
          accept: 'application/json', ...clientHeaders(settings), ...authHeaders(settings),
          ...(headersOnly ? { 'x-quotemem-status': 'headers' } : {}),
          ...(watch && connection ? { 'x-quotemem-watch': '1' } : {}),
        },
        signal,
      });
      const answer = route === '/agent/status' ? await privacyRequest(settings, get) : await get();
      let data;
      try {
        data = answer.status === 200 ? JSON.parse(answer.body.toString('utf8')) : undefined;
      } catch {
        data = undefined;
      }
      return { verdict, status: answer.status, body: answer.body, data };
    } catch (error) {
      return { verdict, status: 0, error: error?.code ?? error?.name ?? 'error' };
    }
  } finally {
    connection?.close();
  }
}

/** A header-only status check never starts the service. */
export async function statusAnswered(settings, observe) {
  try {
    if (!settings.token && settings.localService) {
      settings.token = serviceToken(process.env, settings.localService);
    }
    if (settings.token) {
      const timeoutMs = Math.min(settings.recallTimeoutMs ?? 1000, 1000);
      const reply = await checkedGet(settings, '/agent/status', {
        headersOnly: true, timeoutMs, watch: Boolean(observe),
      });
      const proof = reply.data?.after_write;
      if (observe && Array.isArray(proof) && proof.length === 3
          && Number.isSafeInteger(proof[0]) && Number.isSafeInteger(proof[1])
          && typeof proof[2] === 'string' && proof[2].length <= 128) observe(proof);
      return reply.status === 200;
    }
  } catch {
    // The listener may be starting or stopped.
  }
  return false;
}

/** Ask the checked local service before keeping words. Silence leaves its last answer in force. */
export async function refreshPrivacy(settings, observe) {
  return onThisComputer(settings.url) && statusAnswered(settings, observe);
}

// The routes whose successful answers say whether the service keeps secrets.
const NOTED_ROUTES = new Set(['/memory/add', '/memory/search', '/memory/forget/prepare', '/memory/forget/confirm']);

// OpenCode can spend a full event-loop turn starting the model after
// chat.message. Start only the listener challenge during prompt handling.
// Keep the verified socket through recall and model startup (often over
// a second on resume). This idle expiry does not extend either request's
// timeout. Use it once on that same socket or close it.
const upcoming = new WeakMap();

export function prepareHistory(settings) {
  if (!settings?.token || !onThisComputer(settings.url)) return;
  if (upcoming.has(settings)) return;
  const { url, token } = settings;
  const connection = listenerConnection(url);
  const proof = checkListener({ url, token }, { connection, timeoutMs: 1000 }).catch(() => null);
  const expiry = setTimeout(() => {
    upcoming.delete(settings);
    connection.close();
  }, 5000);
  expiry.unref?.();
  upcoming.set(settings, { url, token, connection, proof, expiry });
}

export async function postHistory(settings, texts, signal) {
  const body = { user_id: settings.userId, texts };
  const route = '/agent/history';
  const pending = upcoming.get(settings);
  if (pending) {
    upcoming.delete(settings);
    clearTimeout(pending.expiry);
    const verdict = await pending.proof;
    if (verdict?.ok && !signal.aborted && pending.url === settings.url
        && pending.token === settings.token) {
      try {
        return await postOnce(settings, route, body, signal, {}, {
          connection: pending.connection, verdict,
        });
      } catch (error) {
        if (error?.code !== 'ELISTENER_CLOSED') throw error;
      }
    } else {
      pending.connection.close();
    }
  }
  return postJson(settings, route, body, signal);
}

async function postOnce(sender, route, body, signal, headers, prepared = null) {
  // History checks never start the service or pick up a new token.
  const settings = route === '/agent/history' ? { ...sender, localService: null } : sender;
  if (!settings.token && settings.localService) {
    settings.token = serviceToken(process.env, settings.localService);
  }
  let base = settings.url;
  // A service on this computer gets a request only once the program on its
  // port proved it holds the token, at the address it checked (pinnedUrl:
  // `localhost` is 127.0.0.1), and on the connection the check went on
  // (listenerConnection). Without a token only the check goes there, and it
  // carries no token.
  const connection = prepared?.connection ?? (onThisComputer(settings.url) ? listenerConnection(settings.url) : null);
  try {
    if (connection) {
      const proof = prepared?.verdict ?? await checkListener(settings, { signal, connection });
      const verdict = forStore(sender, proof);
      // Nothing listens: no request is sent; the refusal is this call's own.
      if (verdict.refused) throw startOnRefusal(settings, verdict.refused);
      if (!verdict.ok) throw listenerRefusal(settings, verdict);
      base = verdict.url;
    }
    // To another computer a request leaves without its privacy data, so none
    // of its headers says that it was kept (send.mjs).
    const said = { ...(connection ? declaredHeaders(settings) : {}), ...headers };
    let sent = body;
    if (!connection) {
      delete said[SECRETS_HEADER];
      const words = remoteBody(body);
      if (!words || words.kinds.length) noteLeftOut(settings);
      if (!words) return { status: 400, data: { code: 'private_dataset' } };
      sent = words.body;
    }
    let answer;
    try {
      const post = () => requestOn(connection, base + route, {
        method: 'POST',
        signal,
        body: JSON.stringify(sent),
        headers: { accept: 'application/json', 'content-type': 'application/json', ...clientHeaders(settings), ...said, ...authHeaders(settings) },
        maxBytes: MAX_RESPONSE_BYTES,
      });
      answer = connection && NOTED_ROUTES.has(route)
        ? await privacyRequest(settings, post) : await post();
    } catch (error) {
      throw startOnRefusal(settings, error);
    }
    let data = null;
    try {
      const text = answer.body.toString('utf8');
      data = text ? JSON.parse(text) : null;
    } catch {
      data = null;
    }
    // A completed forget says that ranges kept from earlier checks may be incomplete.
    if (connection && answer.status === 200 && answer.headers[GENERATION_HEADER]) {
      await noteGeneration(settings, answer.headers[GENERATION_HEADER]);
    }
    const named = answer.headers[REQUEST_HEADER];
    const request = REQUEST_ID.test(named ?? '') ? named : undefined;
    const last = lastAnswer.getStore();
    if (last) last.request = request;
    return {
      status: answer.status, data, retryAfter: answer.headers['retry-after'],
      ...(answer.status === 429 && route === '/memory/add'
        ? { acceptedMessages: answer.headers['x-quotemem-accepted-messages'] } : {}),
      forgets: answer.headers['x-quotemem-forgets'], request,
    };
  } finally {
    connection?.close();
  }
}

/**
 * Whether the service answers `GET /health` with 2xx within `timeoutMs`.
 * A local listener must first prove the token on the same connection. No
 * token is sent and nothing is started.
 */
export async function healthOk(settings, timeoutMs) {
  const connection = onThisComputer(settings.url) ? listenerConnection(settings.url) : null;
  try {
    const signal = AbortSignal.timeout(timeoutMs);
    const token = settings.token || (settings.localService && serviceToken(process.env, settings.localService));
    const verdict = await checkListener({ ...settings, token }, { signal, connection });
    if (!verdict.ok) return false;
    const answer = await requestOn(connection, `${verdict.url}/health`, { signal, maxBytes: 4096 });
    return answer.status >= 200 && answer.status < 300;
  } catch {
    return false;
  } finally {
    connection?.close();
  }
}

/** A short, content-free name for an error, for logs. */
export function errKind(error) {
  if (!error) return 'unknown';
  if (typeof error.code === 'string') return error.code;
  if (error.name === 'AbortError' || error.name === 'TimeoutError') return 'timeout';
  return error.name || 'error';
}

/** The error code of a response: the service's `code`, else `http_<status>`. */
export function codeOf(response) {
  return typeof response?.data?.code === 'string' ? response.data.code : `http_${response?.status ?? 0}`;
}

/**
 * Whether a response may succeed if sent again: 429 and 503 (busy, a forget
 * or an index rebuild in progress, a provider outage), another 5xx unless
 * the service says otherwise, and any answer the service marks retryable.
 */
export function retryable(response) {
  const { status, data } = response;
  return status === 429 || status === 503 || (status >= 500 && data?.retryable !== false) || data?.retryable === true;
}

/** The Retry-After hint in ms (capped), or null. */
export function retryAfterMs(response) {
  const seconds = Number.parseInt(String(response?.retryAfter ?? ''), 10);
  return Number.isFinite(seconds) && seconds >= 0 ? Math.min(MAX_RETRY_AFTER_MS, seconds * 1000) : null;
}

/** Wait `ms`; rejects with the signal's reason when it aborts first. */
export function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason);
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * POST with a deadline and bounded retries. Transport errors, 429, 503 and
 * retryable 5xx answers are sent again with the same body, honouring
 * Retry-After, while the deadline allows; otherwise the last answer is
 * returned. Use it only for requests that are safe to repeat.
 * @param {object} options - `deadlineMs` (total budget), `signal` (extra abort),
 *   `attempts` (default 3), `retryBaseMs` (default 250).
 * @returns {Promise<{status, data, retryAfter}>} rejects when no answer came in time.
 */
export async function callJson(settings, route, body, { deadlineMs = 10_000, signal, attempts = 3, retryBaseMs = 250 } = {}) {
  const deadline = AbortSignal.timeout(Math.max(1, deadlineMs));
  const all = signal ? AbortSignal.any([deadline, signal]) : deadline;
  const end = Date.now() + deadlineMs;
  let lastError = null;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    let response = null;
    try {
      response = await postJson(settings, route, body, all);
    } catch (error) {
      if (all.aborted) throw error;
      lastError = error;
    }
    if (response && !retryable(response)) return response;
    if (attempt === attempts) {
      if (response) return response;
      throw lastError;
    }
    const wait = (response && retryAfterMs(response)) ?? retryBaseMs * 2 ** (attempt - 1);
    if (Date.now() + wait >= end) {
      if (response) return response;
      throw lastError;
    }
    await sleep(wait, all);
  }
  throw lastError ?? new Error('unreachable');
}
