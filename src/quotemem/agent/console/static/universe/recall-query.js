/* One query on the web's chronological index. Bounds include both local calendar days. */
import { DAY_MS } from "./data.js";

// Calendar arithmetic stays in whole days even across a daylight saving change.
export function dayOf(ms) {
  const d = new Date(ms);
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / DAY_MS;
}

export function midnight(day) {
  const d = new Date(day * DAY_MS);
  return new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()).getTime();
}

function since(end, period) {
  if (period === "week") { return end - 6; }
  const d = new Date(end * DAY_MS);
  const back = period === "month" ? 1 : 12;
  const last = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1 - back, 0));
  last.setUTCDate(Math.min(last.getUTCDate(), d.getUTCDate()));
  return last.getTime() / DAY_MS + 1;
}

export function bounds(data, at, { period, from, to }) {
  const min = dayOf(data.range.from);
  const max = dayOf(at);
  if (period === "range") {
    to = Math.max(min, Math.min(max, to));
    from = Math.max(min, Math.min(to, from));
  } else {
    from = period === "all" ? min : Math.max(min, since(max, period));
    to = max;
  }
  return { min, max, from, to };
}

export function matchingMemories(data, who, from, until) {
  const source = who.length ? data.memoriesOf(who[0]) : data.memories;
  return source.filter(m => m.created_at_ms >= from && m.created_at_ms <= until &&
    m.statement && !m.forgotten && !m.source_removed &&
    who.every(id => m.entity_id === id || m.about_entity_ids.includes(id)));
}

export function query(data, at, options) {
  const { who, period } = options;
  const range = bounds(data, at, options);
  const rows = matchingMemories(data, who, midnight(range.from),
    Math.min(at, midnight(range.to + 1) - 1)).reverse();
  const ids = new Set();
  const subjects = new Set();
  for (const m of rows) {
    ids.add(m.id);
    for (const id of data.anchors(m)) { subjects.add(id); }
  }
  return { who, period, ...range, rows, ids, subjects };
}
