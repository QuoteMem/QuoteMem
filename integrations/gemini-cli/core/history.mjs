// Project historical message text onto a request copy. Only the local, verified
// listener sees it. The answer contains character ranges, never values, and
// nothing here is written to a session, a queue or a transcript.
import { isLoopbackUrl, SERVICE_RELEASE } from './autostart.mjs';
import { postJson } from './http.mjs';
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

/** Return the original array on a miss, unsupported service, timeout or outage. */
export async function requestHistory(settings, messages) {
  if (!Array.isArray(messages) || !isLoopbackUrl(settings?.url) || settings.problem) return messages;
  const serviceDir = settings.localService?.dir;
  if (serviceDir && pauseEpoch(serviceDir, { release: SERVICE_RELEASE })) return messages;
  const controller = new AbortController();
  let timer;
  try {
    // A transport may fail to settle even after cancellation. Bound the
    // wait independently so the host always regains control of its turn.
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => {
        resolve({});
        controller.abort();
      }, 200);
    });
    const latest = messages.findLastIndex((m) => (m?.info?.role ?? m?.role ?? m?.type) === 'user' && (!m.source?.kind || m.source.kind === 'user'));
    const texts = [];
    const rows = [];
    for (const [index, message] of messages.entries()) {
      // Leave the new human input alone. A later tool step can contain
      // results and assistant messages after it, which are still checked.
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
    if (!texts.length || controller.signal.aborted) return messages;
    const { status, data } = await Promise.race([
      postJson({ ...settings, localService: null }, '/agent/history', { user_id: settings.userId, texts }, controller.signal),
      timeout,
    ]);
    const ranges = data?.ranges;
    if (status !== 200 || !Array.isArray(ranges) || ranges.length !== texts.length) return messages;
    let copy = messages;
    for (const [i, spans] of ranges.entries()) {
      if (!Array.isArray(spans)) return messages;
      if (!spans.length) continue;
      const { index, gap } = rows[i];
      const chars = Array.from(texts[i]);
      let last = 0;
      for (const [start, end] of spans) {
        if (!Number.isInteger(start) || !Number.isInteger(end) || start < last || end <= start || end > chars.length) return messages;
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
  } catch {
    return messages;
  } finally {
    clearTimeout(timer);
  }
}
