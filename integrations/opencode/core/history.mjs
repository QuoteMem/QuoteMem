// Project historical message text onto a request copy. Only the local, verified
// listener sees it. The answer contains character ranges, never values, and
// nothing here is written to a session, a queue or a transcript.
import { isLoopbackUrl, SERVICE_RELEASE } from './autostart.mjs';
import { keepRanges, keptRanges, noteUnchecked } from './history-kept.mjs';
import { errKind, postHistory, postJson, prepareHistory } from './http.mjs';
import { pauseEpoch } from './lifecycle.mjs';

// Visit only model content. Protocol ids, tool names, signatures, attachments
// and session metadata must survive the projection byte for byte.
function project(value, visit, payload = false) {
  if (typeof value === 'string') return visit(value);
  if (Array.isArray(value)) return value.map((item) => project(item, visit, payload));
  if (!value || typeof value !== 'object') return value;
  const copy = { ...value };
  for (const [key, child] of Object.entries(value)) {
    const data = payload || ['input', 'output', 'arguments', 'result', 'response'].includes(key);
    if (data || ['parts', 'content', 'text', 'reasoning', 'reasoning_content', 'thinking', 'state', 'error', 'tool_calls', 'function', 'functionCall', 'functionResponse', 'args', 'summary'].includes(key)) {
      copy[key] = project(child, visit, data);
    }
  }
  return copy;
}

function enabled(settings) {
  if (!isLoopbackUrl(settings?.url) || settings.problem) return false;
  const serviceDir = settings.localService?.dir;
  return !serviceDir || !pauseEpoch(serviceDir, { release: SERVICE_RELEASE });
}

export function prepareRequestHistory(settings) {
  if (enabled(settings)) prepareHistory(settings);
}

// The text of each message as the service checks it. `latest`: the index of
// the new human input, which is left alone (-1 checks every message).
function collect(messages, latest) {
  const texts = [];
  const rows = [];
  for (const [index, message] of messages.entries()) {
    // A later tool step can contain results and assistant messages after
    // the new input, which are still checked.
    if (index === latest || message?.role === 'system' || message?.role === 'developer') continue;
    const chunks = [];
    project(message, (text) => { chunks.push(text); return text; });
    if (!chunks.length) continue;
    // Literal fields have their own word boundaries. Also inspect the
    // joined text when the host split a word between adjacent parts.
    rows.push({ index, gap: 0 });
    texts.push(chunks.join(''));
    if (chunks.length > 1) {
      rows.push({ index, gap: 1 });
      texts.push(chunks.join('\n'));
    }
  }
  return { texts, rows };
}

// The service's well-formed answer for these texts, or null.
function answered(response, texts) {
  const ranges = response?.data?.ranges;
  return response?.status === 200 && Array.isArray(ranges) && ranges.length === texts.length ? ranges : null;
}

// Mask `ranges` on a copy. Null on any malformed span.
function masked(messages, rows, texts, ranges) {
  let copy = messages;
  for (const [i, spans] of ranges.entries()) {
    if (!Array.isArray(spans)) return null;
    if (!spans.length) continue;
    const { index, gap } = rows[i];
    const chars = Array.from(texts[i]);
    let last = 0;
    for (const [start, end] of spans) {
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < last || end <= start || end > chars.length) return null;
      chars.fill('█', start, end);
      last = end;
    }
    let offset = 0;
    if (copy === messages) copy = messages.slice();
    copy[index] = project(copy[index], (text) => {
      const start = offset;
      const original = Array.from(text);
      offset += original.length;
      for (let j = start; j < offset; j++) {
        if (chars[j] === '█') original[j - start] = '█';
      }
      offset += gap;
      return original.join('');
    });
  }
  return copy;
}

// A host that hands over its request while it starts the model (OpenCode)
// reads the plugin's socket only when its own event loop is free again,
// tens of milliseconds later, however fast the service answered. A host
// that can read the session at prompt time therefore has the same check
// made then: the same request to the same local service, kept as
// text -> ranges for the one model request that follows, for at most this
// long after the answer. Only texts the host already holds are kept.
const AHEAD_MS = 5000;
const ahead = new WeakMap();

/**
 * Check the session's messages before the host builds its request.
 * @param {() => Promise<object[]|null>} load - the session's messages, in the
 *   shape the host later passes to requestHistory.
 */
export function checkHistoryAhead(settings, load) {
  if (!enabled(settings) || typeof load !== 'function') return;
  const entry = { known: null, until: 0, pending: null };
  entry.pending = (async () => {
    try {
      const messages = await load();
      if (!Array.isArray(messages)) return;
      const { texts } = collect(messages, -1);
      if (!texts.length) return;
      const started = Date.now();
      const response = await postJson({ ...settings, localService: null }, '/agent/history',
        { user_id: settings.userId, texts }, AbortSignal.timeout(2000));
      const ranges = answered(response, texts);
      if (!ranges) return;
      const kept = await keep(settings, texts, ranges, response, started);
      entry.known = new Map(texts.map((text, i) => [text, kept[i]]));
      entry.until = Date.now() + AHEAD_MS;
    } catch {
      // The request itself is checked as before.
    }
  })();
  ahead.set(settings, entry);
}

// Ranges for exactly these texts from the check made ahead, else null.
function known(entry, texts) {
  if (!entry?.known || Date.now() >= entry.until) return null;
  const ranges = [];
  for (const text of texts) {
    const spans = entry.known.get(text);
    if (spans === undefined) return null;
    ranges.push(spans);
  }
  return ranges;
}

// Keep an answer (history-kept.mjs) and return what to mask for each text. A
// text whose ranges were malformed goes without them, alone: note it.
async function keep(settings, texts, ranges, response, started) {
  const kept = await keepRanges(settings, texts, ranges, {
    generation: response.data.generation, complete: response.data.complete, started,
  });
  if (kept.bad) {
    await noteUnchecked(settings, {
      unchecked: kept.bad, stale: 0, held: texts.length - kept.bad, uncheckedKeys: kept.badKeys, reason: 'answer_part',
    });
  }
  return kept.ranges;
}

// The check could not be made. Mask what the service said of these very
// texts the last time it answered, kept as ranges alone (history-kept.mjs).
// A text it never answered for goes as it is: say so once, and log it.
// `reason` null: the user stopped memory, which has its own notice.
async function fromKept(settings, messages, rows, texts, reason) {
  try {
    const kept = keptRanges(settings, texts);
    if (reason !== null && (kept.unchecked || kept.stale)) await noteUnchecked(settings, { ...kept, reason });
    return masked(messages, rows, texts, kept.ranges) ?? messages;
  } catch {
    return messages;
  }
}

/**
 * The messages with what the service withholds masked on a copy. When the
 * service cannot answer (stopped, slow, down, an error), the ranges kept
 * from its earlier answers are applied instead; messages it never answered
 * for are returned as they are.
 */
export async function requestHistory(settings, messages) {
  // One use: a later step of the turn is checked by its own request.
  const entry = ahead.get(settings);
  ahead.delete(settings);
  if (!Array.isArray(messages)) return messages;
  const local = isLoopbackUrl(settings?.url) && !settings.problem;
  if (!local) return messages;
  const latest = messages.findLastIndex((m) => (m?.info?.role ?? m?.role ?? m?.type) === 'user' && (!m.source?.kind || m.source.kind === 'user'));
  const { texts, rows } = collect(messages, latest);
  if (!texts.length) return messages;
  if (!enabled(settings)) return fromKept(settings, messages, rows, texts, null);
  const controller = new AbortController();
  let timer;
  let reason = 'timeout';
  try {
    // A transport may fail to settle even after cancellation. Bound the
    // wait independently so the host always regains control of its turn.
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => {
        resolve({});
        controller.abort();
      }, 200);
    });
    // No await when the check made ahead covers every text of this request.
    let ranges = known(entry, texts);
    if (!ranges && entry && !entry.known) {
      await Promise.race([entry.pending, timeout]);
      if (!controller.signal.aborted) ranges = known(entry, texts);
    }
    if (!ranges && !controller.signal.aborted) {
      const started = Date.now();
      const response = await Promise.race([
        postHistory(settings, texts, controller.signal),
        timeout,
      ]);
      ranges = answered(response, texts);
      if (ranges) ranges = await keep(settings, texts, ranges, response, started);
      else if (!controller.signal.aborted) reason = `http_${response?.status ?? 0}`;
    }
    const copy = ranges && masked(messages, rows, texts, ranges);
    if (copy) return copy;
    if (ranges) reason = 'answer';
  } catch (error) {
    reason = errKind(error);
  } finally {
    clearTimeout(timer);
  }
  return fromKept(settings, messages, rows, texts, reason);
}
