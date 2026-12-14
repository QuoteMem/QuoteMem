/* QuoteMem memory universe: the transit map's layout model.

   Pure: no DOM, no storage, no window. Every function takes the data and an env object and
   returns plain objects (geometry and meaning), so a test runs it under Node and the view
   (transit.js) only draws what it returns.

   Vocabulary:
   - subject   an entity with memories; one subject is drawn as a line
   - station   one memory on a line, named by its statement
   - lens      the magnifier: a window of a few consecutive stations (3; 2 on a phone or a
               tablet, or when three names would not each fit whole in 2 lines), spread evenly
               across it and every one of them named
   - plate     a station's name inside the lens, with its own words and seals, by its own
               station (no other lens station nearer it) and as wide as needed before it is tall
   - bar       a station named outside the lens: a short grey bar instead of the text
   - fold      a capsule "...N stops" standing for every other station on one side of the lens
               (at most one before the lens and one after it; never one of a single station,
               which is drawn as a plain stop, a "dot", instead)
   - lane      a partner's line beside the subject's trunk; a shared station is an interchange
               reached from the lane by a 45-degree notch and a short vertical spur
   - arm       a subject in the system map: a line from the hub (the user) with one 45-degree bend

   The left pane's x axis is time outside the lens (a 12-month page, compressed on either side of
   it) and station order inside it, so a busy month never crowds the names.

   The env object: statusAt(m, t) and ownQuote(q) (common.js), cal (data.js calendar), monthOf(ms)
   (0..11, the calendar month), measure(text, px) (a text width), you (the user's seal text),
   doubtMark, assistant, foldText(n, short), moreText(n) and forgottenText(n).

   Every number is rounded to half a pixel; ties break by told time (newer first), then by id. */

import { calendar } from "./data.js";

export { calendar };

export const BUDGET = Object.freeze({
  desktop: Object.freeze({ plates: 3, bars: 2, folds: 2, armPlates: 2 }),
  phone: Object.freeze({ plates: 2, bars: 1, folds: 2, armPlates: 1 }),
  lines: 3, arms: 7, seals: 3, amber: 4, arcs: 1, notches: 2,
});

export const PHONE_MAX = 760; // CSS px: at or below this width the view is a phone

/* Colours: the sketch's strokes and seal ramps (50, 200, 600, 800, 100). */
export const RAMPS = Object.freeze({
  teal: ["#E1F5EE", "#5DCAA5", "#0F6E56", "#085041", "#9FE1CB"],
  coral: ["#FAECE7", "#F0997B", "#993C1D", "#712B13", "#F5C4B3"],
  purple: ["#EEEDFE", "#AFA9EC", "#534AB7", "#3C3489", "#CECBF6"],
  pink: ["#FBEAF0", "#ED93B1", "#993556", "#72243E", "#F4C0D1"],
  green: ["#EAF3DE", "#97C459", "#3B6D11", "#27500A", "#C0DD97"],
  blue: ["#E6F1FB", "#85B7EB", "#185FA5", "#0C447C", "#B5D4F4"],
  slate: ["#EEF1F5", "#AEB9C8", "#4F5F75", "#36435A", "#D2D9E3"],
  brown: ["#F6EEE6", "#D2B08C", "#7E5631", "#5A3B1F", "#E8D3BC"],
  plum: ["#F5ECF7", "#CBA6D6", "#7B4688", "#562E61", "#E5CDEC"],
  olive: ["#F4F2DE", "#CFC97C", "#6D6817", "#4B470E", "#E4E0B2"],
});
const RANK_COLOURS = [
  { line: "#0F6E56", ramp: "teal" }, // the user
  { line: "#D85A30", ramp: "coral" },
  { line: "#7F77DD", ramp: "purple" },
  { line: "#D4537E", ramp: "pink" },
  { line: "#639922", ramp: "green" },
  { line: "#378ADD", ramp: "blue" },
  // the sketch's teal-2 (#1D9E75, the user's teal ramp) only ever drew a faded seventh arm; a
  // subject's map can put this rank beside the user, so it takes a hue of its own
  { line: "#9C9530", ramp: "olive" },
];
const TAIL_COLOURS = [
  { line: "#6B7F99", ramp: "slate" },
  { line: "#A0744B", ramp: "brown" },
  { line: "#9B5FA8", ramp: "plum" },
];

/* A subject's colour from its final rank (0 = the user). */
export function colourOf(rank) {
  return rank < RANK_COLOURS.length ? RANK_COLOURS[rank] : TAIL_COLOURS[(rank - RANK_COLOURS.length) % TAIL_COLOURS.length];
}

const half = (v) => Math.round(v * 2) / 2;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const graphemes = (() => {
  try {
    const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
    return (text) => Array.from(seg.segment(text), (s) => s.segment);
  } catch (e) { return (text) => Array.from(text); }
})();
const LETTER = /[\p{L}\p{N}]/u;
const CLOSING = /^[，。、；：！？）」』”’》,.;:!?)\]]/u;

/* The first index whose value is greater than v (values ascending). */
function upper(values, v) {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] <= v) { lo = mid + 1; } else { hi = mid; }
  }
  return lo;
}

/* Newer first, then id. */
function byTie(a, b) {
  return b.created_at_ms - a.created_at_ms || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
}

/* Index -------------------------------------------------------------------------------- */

/* The subjects of the data: every entity with memories, its memories in told order, its final
   rank (by memory count, then id; the user is rank 0) and colour. data: {entities, memories
   (sorted by told time), now, range: {from, to}}. */
export function subjectsIndex(data, env) {
  const userId = "user";
  const byId = new Map();
  const add = (e) => {
    const s = { id: e.id, type: e.type || "other", names: e.names || [], ms: [], told: [], rank: 0, colour: null, first: Infinity, pos: null };
    byId.set(e.id, s);
    return s;
  };
  for (const e of data.entities) { if (!byId.has(e.id)) { add(e); } }
  if (!byId.has(userId)) { add({ id: userId, type: "user", names: [] }); }
  const anchorCache = new Map();
  const anchors = (m) => {
    let list = anchorCache.get(m.id);
    if (list === undefined) {
      list = [];
      for (const id of [m.entity_id || userId, ...(m.about_entity_ids || [])]) {
        if (typeof id === "string" && id && !list.includes(id)) { list.push(id); }
      }
      anchorCache.set(m.id, list);
    }
    return list;
  };
  const memById = new Map();
  for (const m of data.memories) {
    memById.set(m.id, m);
    for (const id of anchors(m)) {
      const s = byId.get(id) || add({ id, type: "other", names: [] });
      s.ms.push(m);
      s.told.push(m.created_at_ms);
      if (m.created_at_ms < s.first) { s.first = m.created_at_ms; }
    }
  }
  const subjects = Array.from(byId.values()).filter((s) => s.ms.length > 0);
  const ranked = subjects.filter((s) => s.id !== userId)
    .sort((a, b) => b.ms.length - a.ms.length || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  ranked.forEach((s, i) => { s.rank = i + 1; });
  for (const s of byId.values()) { s.colour = colourOf(s.id === userId ? 0 : s.rank || RANK_COLOURS.length); }
  const finalPartners = new Map();
  const index = {
    userId, byId, subjects, ranked, memById, anchors,
    now: data.now, range: data.range,
    countBy(id, T) { const s = byId.get(id); return s ? upper(s.told, T) : 0; },
    // a memory's place on a subject's line (its index in told order), or -1
    posOf(id, memoryId) {
      const s = byId.get(id);
      if (!s) { return -1; }
      if (!s.pos) { s.pos = new Map(s.ms.map((m, i) => [m.id, i])); }
      const i = s.pos.get(memoryId);
      return i === undefined ? -1 : i;
    },
    // the subject's partners by T: [{id, n}], most shared first, ties by final rank
    partners(id, T = Infinity) {
      const s = byId.get(id);
      if (!s) { return []; }
      const counts = new Map();
      const end = upper(s.told, T);
      for (let i = 0; i < end; i++) {
        for (const a of anchors(s.ms[i])) { if (a !== id) { counts.set(a, (counts.get(a) || 0) + 1); } }
      }
      return Array.from(counts, ([pid, n]) => ({ id: pid, n }))
        .sort((a, b) => b.n - a.n || rankOf(a.id) - rankOf(b.id) || (a.id < b.id ? -1 : 1));
    },
    finalPartners(id) {
      if (!finalPartners.has(id)) { finalPartners.set(id, index.partners(id)); }
      return finalPartners.get(id);
    },
    // the memories of `hub` that are also about `other`, in told order: {ms, told}, cached per pair
    shared(hub, other) {
      const key = hub + "\u0000" + other;
      let out = shared.get(key);
      if (!out) {
        const s = byId.get(hub);
        const ms = s ? s.ms.filter((m) => anchors(m).includes(other)) : [];
        out = { ms, told: ms.map((m) => m.created_at_ms) };
        shared.set(key, out);
      }
      return out;
    },
  };
  const shared = new Map();
  function rankOf(id) { const s = byId.get(id); return s ? (s.id === userId ? 0 : s.rank || 1e9) : 1e9; }
  index.rankOf = rankOf;
  index.seals = sealsFor(index, env);
  return index;
}

/* Seal texts: the user's seal (env.you); a Latin name of two or more words gives its first two
   initials, one word its first two letters (the second lower case); any other name its first
   letter grapheme (a leading honorific "old" or "little" character skipped; an emoji or a symbol
   is never a seal, the first letter after it is); a subject with no letter in its name
   #1, #2 ... by first mention. On a collision the later subject (by final rank) takes its first
   and last letters, then a digit. */
export function sealsFor(index, env) {
  const out = new Map();
  const used = new Set();
  const order = [index.byId.get(index.userId), ...index.ranked].filter(Boolean);
  const nameless = index.ranked.filter((s) => !sealName(s))
    .sort((a, b) => a.first - b.first || (a.id < b.id ? -1 : 1));
  for (const s of order) {
    let text;
    let alt = null;
    if (s.id === index.userId) {
      text = env.you;
    } else {
      const name = sealName(s);
      if (!name) {
        text = "#" + (nameless.indexOf(s) + 1);
      } else if (/^[A-Za-z]/.test(name)) {
        const parts = graphemes(name);
        const words = name.split(/\s+/).filter((w) => /^[A-Za-z]/.test(w));
        text = words.length >= 2 ? (words[0][0] + words[1][0]).toUpperCase()
          : parts[0].toUpperCase() + (parts[1] && /[A-Za-z]/.test(parts[1]) ? parts[1].toLowerCase() : "");
        const letters = parts.filter((c) => /[A-Za-z]/.test(c));
        alt = letters[0].toUpperCase() + letters[letters.length - 1].toLowerCase();
      } else {
        const parts = graphemes(name).filter((c) => LETTER.test(c));
        const skip = parts.length > 1 && (parts[0] === "老" || parts[0] === "小") ? 1 : 0;
        text = parts[skip];
        alt = parts.length - skip > 1 ? parts[skip] + parts[parts.length - 1] : null;
      }
    }
    if (used.has(text) && alt && !used.has(alt)) { text = alt; }
    if (used.has(text)) {
      let k = 2;
      while (used.has(text + k)) { k += 1; }
      text = text + k;
    }
    used.add(text);
    out.set(s.id, text);
  }
  return out;
}

/* The subject's name from its first letter on (emoji and symbols before it dropped), or null. */
function sealName(s) {
  const entry = s.names.find((n) => n.kind === "name") || s.names[0];
  if (!entry || typeof entry.name !== "string") { return null; }
  const parts = graphemes(entry.name.trim());
  const first = parts.findIndex((c) => LETTER.test(c));
  return first < 0 ? null : parts.slice(first).join("");
}

/* Station facts ----------------------------------------------------------------------- */

/* The user's own words said by T (an undated own quote counts), at least 0. */
export function ownBy(m, T, env) {
  let n = 0;
  for (const q of m.quotes) { if (env.ownQuote(q) && (q.said_at_ms === null || q.said_at_ms <= T)) { n += 1; } }
  return n;
}

/* Only the assistant (or another speaker) said it: quotes, none of them the user's own. */
export function assistantOnly(m, env) {
  return m.quotes.length > 0 && !m.quotes.some((q) => env.ownQuote(q));
}

/* The station glyph at T; the first rule that matches wins. */
export function glyphOf(m, T, anchorCount, env) {
  if (m.relation === "retract") { return "retract"; }
  const st = env.statusAt(m, T);
  if (st === "past") { return "past"; }
  if (st === "possibly_outdated") { return "doubt"; }
  if (anchorCount > 1) { return "interchange"; }
  if (m.kind === "event") { return "event"; }
  return "station";
}

/* How much a station deserves a name at T (a grey bar outside the lens, a plate in the system
   map). ctx: {lanes: Set of lane ids or null, anchors}. A change (retract, update, a past or
   doubtful status) and the user's own words count most. */
export function score(m, T, ctx, env) {
  const st = env.statusAt(m, T);
  const anchors = ctx.anchors(m);
  let s = 0;
  if (m.relation === "retract") { s += 3; } else if (m.relation === "update" || m.relation === "correct") { s += 2; }
  if (st === "past" || st === "possibly_outdated") { s += 3; }
  s += 1.4 * (Math.min(BUDGET.amber, Math.max(1, ownBy(m, T, env))) - 1);
  if (m.kind === "state") { s += 1.6; }
  if (ctx.lanes && anchors.some((a) => ctx.lanes.has(a))) { s += 1.2; }
  if (anchors.length > 1) { s += 0.5; }
  return Math.round(s * 100) / 100;
}

/* Greedy word wrap (Latin words, CJK characters) to at most maxLines lines of maxW px, an
   ellipsis on overflow. A closing mark never starts a line: it hangs one glyph past maxW
   (hanging punctuation), so no word is split for it, and a last line is never one character
   alone. Returns {lines, w, cut} (w may exceed maxW by that one hanging mark). */
export function wrap(text, maxW, maxLines, env, px = 13) {
  const queue = String(text).trim().match(/[A-Za-z0-9À-ɏ'’.,;:!?%()\-–—“”"&/]+\s*|\s+|[^\s]/gu) || [];
  const lines = [];
  let cur = "";
  let overflow = false;
  while (queue.length) {
    const tok = queue.shift();
    const next = cur + tok;
    if (env.measure(next.trimEnd(), px) <= maxW) { cur = next; continue; }
    if (CLOSING.test(tok) && cur.trim() && graphemes(tok.trim()).length === 1) { cur = next; continue; }
    if (!cur.trim()) { // one token wider than the line: break it into graphemes
      const parts = graphemes(tok);
      if (parts.length > 1) { queue.unshift(...parts); continue; }
      cur = next;
      continue;
    }
    lines.push(cur.trimEnd());
    cur = tok.trimStart();
    if (lines.length === maxLines) { overflow = true; break; }
  }
  if (!overflow && cur.trim()) { lines.push(cur.trimEnd()); }
  // never one character alone on the last line (with or without its closing mark): the CJK
  // character before it moves down too (a Latin word only ever moves whole)
  if (!overflow && lines.length > 1) {
    const last = graphemes(lines[lines.length - 1]);
    const prev = graphemes(lines[lines.length - 2]);
    const core = last.filter((c) => !CLOSING.test(c));
    const tail = prev[prev.length - 1];
    if (core.length === 1 && !/[A-Za-z0-9]/.test(core[0]) && prev.length > 2 && LETTER.test(tail) && !/[A-Za-z0-9]/.test(tail)) {
      lines[lines.length - 2] = prev.slice(0, -1).join("").trimEnd();
      lines[lines.length - 1] = tail + lines[lines.length - 1];
    }
  }
  if (overflow) {
    let last = graphemes(lines[maxLines - 1]);
    while (last.length && env.measure(last.join("") + "…", px) > maxW) { last = last.slice(0, -1); }
    lines[maxLines - 1] = last.join("").trimEnd() + "…";
  }
  let w = 0;
  for (const line of lines) { w = Math.max(w, env.measure(line, px)); }
  return { lines, w: Math.ceil(w), cut: overflow };
}

/* Time window -------------------------------------------------------------------------- */

/* The left pane's page of 12 months: T always lies in its newest 6 months, so the page flips at
   most once per 6 months of play. j: the page index (0 = the page of now). */
export function windowPage(T, range, cal) {
  let b = 0;
  while (b < 600 && cal.monthStart(range.to, b) > T) { b += 1; }
  const j = Math.floor(b / 6);
  const from = Math.max(range.from, cal.monthStart(range.to, 6 * j + 11));
  const to = cal.monthEnd(cal.monthStart(range.to, 6 * j));
  const months = [];
  for (let k = 6 * j + 11; k >= 6 * j; k--) {
    const start = cal.monthStart(range.to, k);
    if (start >= from - 1000) { months.push({ start }); }
  }
  return { j, from, to, months };
}

/* Left pane: one subject's line over time ------------------------------------------------ */

const LINE = Object.freeze({
  sealX: 12, x0: 72, right: 28, top: 72, bottom: 44, axis: 22, notch: 24, gap: 10,
  lineH: 16, plateGapY: 16, barAbove: 28, barBelow: 16, foldH: 16, laneLead: 40,
  strip: 32, // the route strip's band above the plot (planStrip), when the pane is tall enough
});

/* A following lens while time moves (a page that does not end where time stood still): its
   smallest size (a step of the magnifier's growth, see planLine) and the room left after it,
   before the pane's end. */
const FOLLOW = Object.freeze({ grow: 0.08, gap: 44 });

/* Lane widths: the trunk 3–8 px by its stations, a lane 3–6 px (and thinner than the trunk). */
export function trunkWidth(n) { return half(clamp(2 + 0.8 * Math.sqrt(n), 3, 8)); }
function laneWidth(s, trunk) { return half(Math.min(trunk - 2, clamp(2 + 0.8 * Math.sqrt(s), 3, 6))); }

function overlaps(a, b, padX = 0, padY = 0) {
  return a.x < b.x + b.w + padX && b.x < a.x + a.w + padX && a.y < b.y + b.h + padY && b.y < a.y + a.h + padY;
}

/* Whether the segment p-q passes within pad of the box (sampled every 3 px). */
function segHitsBox(p, q, b, pad) {
  const steps = Math.max(1, Math.ceil(Math.hypot(q[0] - p[0], q[1] - p[1]) / 3));
  for (let i = 0; i <= steps; i++) {
    const x = p[0] + ((q[0] - p[0]) * i) / steps;
    const y = p[1] + ((q[1] - p[1]) * i) / steps;
    if (x > b.x - pad && x < b.x + b.w + pad && y > b.y - pad && y < b.y + b.h + pad) { return true; }
  }
  return false;
}

/* The lens station a name box reads as naming: the one whose x the box spans (or comes nearest
   to), the box's centre breaking a tie, and only within OWN_GAP px of the box (and centred on it
   when the box spans other stations too); null when no station is that near, or when two read
   equally. stations: [{x}]. */
const OWN_GAP = 8;
export function ownerOf(box, stations) {
  const keyOf = (s) => [s.x < box.x ? box.x - s.x : s.x > box.x + box.w ? s.x - box.x - box.w : 0,
    Math.abs(s.x - (box.x + box.w / 2))];
  let best = null;
  let bestKey = null;
  let tie = false;
  for (const s of stations) {
    const key = keyOf(s);
    const d = bestKey ? (Math.abs(key[0] - bestKey[0]) > 0.5 ? key[0] - bestKey[0] : key[1] - bestKey[1]) : -1;
    if (d < 0) { best = s; bestKey = key; tie = false; } else if (d === 0) { tie = true; }
  }
  if (!best || tie || bestKey[0] > OWN_GAP) { return null; }
  // a box over other stations as well reads as its own only when centred on it (its text starts
  // over another station otherwise): its station within the middle third
  const over = stations.some((s) => s !== best && keyOf(s)[0] === 0);
  return over && bestKey[1] > box.w / 6 ? null : best;
}

/* The plate of a station: its statement (maxLines lines at px), then its own words (amber) or
   the assistant box, then its seals for an interchange. Returns the box without a position and
   whether the statement was cut. */
function plateBody(st, maxW, env, index, subjectId, maxLines, px, lineH) {
  const doubt = st.glyph === "doubt" ? env.doubtMark : "";
  // a hanging closing mark stays inside maxW: the text is wrapped again a little narrower
  let text = wrap(st.m.statement + doubt, maxW, maxLines, env, px);
  for (let k = 0, w2 = maxW; k < 4 && text.w > maxW; k++) {
    w2 -= text.w - maxW;
    text = wrap(st.m.statement + doubt, w2, maxLines, env, px);
  }
  let w = text.w;
  let h = text.lines.length * lineH;
  const rows = {};
  if (st.amber > 0) {
    rows.amber = { y: h + 3, n: st.amber };
    w = Math.max(w, st.amber * 15 - 3);
    h += 7;
  } else if (st.assistant) {
    rows.assistant = { y: h + 4, w: 22 + 4 + env.measure(env.assistant, 12) };
    w = Math.max(w, rows.assistant.w);
    h += 16;
  }
  if (st.anchors.length > 1) {
    const seals = sealRow(st.anchors, index, subjectId, env);
    rows.seals = { y: h + 3, items: seals.items, more: seals.more, w: seals.w };
    w = Math.max(w, seals.w);
    h += 17;
  }
  return { lines: text.lines, w: Math.ceil(w), h, rows, cut: text.cut };
}

/* A station's seals: the user first, then the line's subject, then by final rank; 3, then +N. */
function sealRow(anchors, index, subjectId, env) {
  const order = anchors.slice().sort((a, b) => {
    const ra = a === index.userId ? 0 : a === subjectId ? 1 : 2;
    const rb = b === index.userId ? 0 : b === subjectId ? 1 : 2;
    return ra - rb || index.rankOf(a) - index.rankOf(b) || (a < b ? -1 : 1);
  });
  const items = [];
  let x = 0;
  for (const id of order.slice(0, BUDGET.seals)) {
    const text = index.seals.get(id) || "#";
    const w = Math.max(18, Math.ceil(env.measure(text, 11)) + 8);
    items.push({ id, text, x, w, ramp: index.byId.get(id).colour.ramp });
    x += w + 2;
  }
  const more = order.length > BUDGET.seals ? { n: order.length - BUDGET.seals, x: x + 1 } : null;
  if (more) { x += Math.ceil(env.measure("+" + more.n, 11)) + 2; }
  return { items, more, w: Math.max(0, x - 2) };
}

/* The months between from and to (month starts), newest first. */
function monthsBetween(from, to, cal) {
  const out = [];
  for (let k = 0; k < 480; k++) {
    const start = cal.monthStart(to, k);
    if (start < from - 1000) { break; }
    out.push(start);
  }
  return out;
}

/* The plan of the left pane. opts: {subjectId, T, lens (null: the newest stations told by T;
   {start}: the stations from that place on the line; {end}: the stations up to that place),
   restT (where time last stood still: a following lens's pages are counted from the stations
   told by then; the line's last station when not given), revealId (a station the lens moves to
   show), lanePick, selectedId, size {w, h}, phone,
   trace (optional: an array that collects layout notes, for the dev tools)}. */
export function planLine(index, opts, env) {
  // the magnifier grows wider (three times at most) while its names would be cut or take 3 lines or
  // more; when even the widest cannot name three whole in 2 lines, it holds two (fewer, whole names).
  // A following magnifier makes that choice once for its page: every try is laid out at the moment
  // its page is full (pageEnd), so its size and its number of stations stay the same while the page
  // fills, and the plan at T is then laid out with the chosen size
  let best = null;
  const tried = [];
  const seen = new Set(); // the magnifiers laid out (stations and width)
  search: for (const plates of [null, 2]) {
    if (plates && best.plan.lens.k < 3) { break; } // (a phone, a tablet or a short line)
    // (station bodies depend on the moment: one cache for the tries laid out at one moment)
    const cache = { bodies: new Map(), widths: new Map() };
    for (const grow of [0, 0.08, 0.16, 0.24]) {
      const trace = opts.trace ? [] : undefined;
      const plan = layLine(index, { ...opts, trace, plates, cache, seen, pageEnd: true }, env, grow);
      if (!plan) { continue; } // the same magnifier as an earlier try (its width clamped)
      if (trace) { tried.push(`magnifier ${plan.lens.k} stops ${plan.lens.w} px: fit ${plan.fit}`); }
      if (plates && plan.fit >= 100) { continue; } // two names only when they are whole in 2 lines
      if (!best || plan.fit < best.plan.fit) { best = { plan, trace, plates, grow }; }
      if (plan.fit < 100) { break search; }
    }
  }
  if (best.plan.T !== opts.T) { // the choice was laid out at its page's end: now at T itself
    const trace = opts.trace ? [] : undefined;
    const cache = { bodies: new Map(), widths: new Map() };
    best = { plan: layLine(index, { ...opts, trace, plates: best.plates, cache, sides: best.plan.sides }, env, best.grow), trace };
  }
  if (opts.trace) { opts.trace.push(...best.trace, tried.join(", ")); }
  return best.plan;
}

function layLine(index, opts, env, grow) {
  const { T, phone } = opts;
  const W = opts.size.w;
  const H = opts.size.h;
  const budget = phone ? BUDGET.phone : BUDGET.desktop;
  const note = (what) => { if (opts.trace) { opts.trace.push(what); } };
  const subject = index.byId.get(opts.subjectId) || index.byId.get(index.userId);
  const sid = subject.id;
  const page = windowPage(T, index.range, env.cal);
  // the route strip takes a band above the plot when the plot keeps its lanes' height below it
  const strip = H - LINE.bottom - LINE.top - LINE.strip >= 250;
  const top = LINE.top + (strip ? LINE.strip : 0);
  const bottom = H - LINE.bottom;
  const span = bottom - top;
  const trunkY = half(top + 0.54 * span);
  const upY = half(top + 0.18 * span);
  const downY = half(top + 0.86 * span);
  const nBy = upper(subject.told, T);
  const partners = index.partners(sid, T);
  let short = Boolean(phone); // the bare fold "⋯N" (a phone, and a tablet below)
  const foldText = (n) => env.foldText(n, short);
  const pillW = (n) => Math.ceil(env.measure(foldText(n), 12)) + 16;

  // the plot starts right of the seal column (each line's seal), at x 72 or later
  const column = [{ id: sid, n: nBy }, ...partners.slice(0, 4)].reduce((w, l) => Math.max(w,
    Math.max(22, Math.ceil(env.measure(index.seals.get(l.id) || "#", 12)) + 8)), 0);
  const x0 = Math.max(LINE.x0, LINE.sealX + column + 8);
  const xs = x0;
  const x1 = W - LINE.right;
  const plotW = x1 - xs;
  // a narrow pane (a tablet) reads two stations at a time, as a phone does, so each name keeps a
  // column of 120 px or more
  const compact = Boolean(phone) || plotW < 560;
  // (the widest magnifiers also take the bare "⋯N" folds, so they have the room for their names)
  short = compact || grow >= 0.16;
  // (fewer when even the widest magnifier cannot name them all whole in 2 lines: see planLine)
  const K = Math.min(opts.plates || Infinity, compact ? BUDGET.phone.plates : BUDGET.desktop.plates);
  const platePx = !phone && W >= 600 ? 14 : 13;
  const lineH = platePx >= 14 ? 18 : 16;
  const maxLines = 4; // more than 2 only when no place in the lens takes the name whole in fewer

  // the lens: K consecutive stations; the newest told by T unless it was moved; a station to
  // reveal (one just selected) is brought into it. A following lens holds a page of K stations
  // counted from the stations told when time last stood still (opts.restT; the line's last
  // station when not given): at rest the newest K; while time moves (a play, a scrub), a new
  // station fills the page's next column in place and the page turns only every K stations, so
  // the stations already shown keep their places
  const N = subject.told.length;
  const kPage = Math.max(1, Math.min(K, N));
  const rest = Number.isFinite(opts.restT) ? upper(subject.told, opts.restT) : N;
  // (a page ends at the rest count; the oldest page may be short)
  const pageAt = rest + kPage * Math.floor((nBy - 1 - rest) / kPage);
  const pinned = Boolean(opts.lens) && (Number.isFinite(opts.lens.start) || Number.isFinite(opts.lens.end));
  let follows = !pinned;
  // (a lens given by its end, a step back: its K stations end there, whatever K this layout holds)
  let start = follows ? Math.max(0, pageAt) : Number.isFinite(opts.lens.end) ? Math.round(opts.lens.end) - K : Math.round(opts.lens.start);
  const selIdx = opts.revealId ? index.posOf(sid, opts.revealId) : -1;
  if (selIdx >= 0 && selIdx < nBy && (selIdx < start || selIdx >= start + K)) {
    start = selIdx < start ? selIdx : selIdx - K + 1;
    follows = false;
  }
  const paged = follows && nBy > 0;
  start = paged ? start : clamp(start, 0, Math.max(0, nBy - K));
  const pageFull = Math.min(N, pageAt + kPage); // (the stations told once the page is full)
  if (paged && opts.pageEnd && pageFull > nBy) {
    // planLine chooses the lens's size at the moment its page is full
    return layLine(index, { ...opts, T: subject.told[pageFull - 1], pageEnd: false }, env, grow);
  }
  const end = Math.min(nBy, paged ? pageFull : start + K);
  const nLens = end - start;
  const cols = paged ? pageFull - start : nLens; // a following lens keeps a column for each station of its page
  const ta = nBy ? subject.told[start] : T;
  const tb = nBy ? subject.told[end - 1] : T;
  const L0 = Math.min(page.from, ta);
  const R1 = Math.max(page.to, T);

  // the x axis: [L0, ta] left of the lens, [tb, R1] right of it, each in proportion to its time
  // (with room for its fold and the now line); the lens itself by station order
  const minLeft = start > 0 ? pillW(start) + 2 * LINE.gap + 12 : 0;
  const minRight = (end < nBy ? pillW(nBy - end) + 2 * LINE.gap + 12 : 0) + 18;
  const sizeAt = (g) => (phone ? clamp((0.62 + g) * plotW, 160, 260 + 300 * g) : clamp((0.6 + g) * plotW, 240, 560 + 300 * g));
  // (a following lens on a page that does not end where time stood still, while time plays on
  // from there or is scrubbed back before it, stands still: at least the size of the second
  // growth step, ending FOLLOW.gap px before the pane's end, so its box changes only when a page
  // turns to a size planLine chose anew; the page that ends where time stood still is placed by
  // its time, as any lens at rest)
  const still = paged && pageFull !== rest;
  let lensW = sizeAt(still ? Math.max(grow, FOLLOW.grow) : grow);
  // a short line (every station in the lens) gives its names the room up to the now line
  if (start === 0 && (paged ? pageFull === N : end === nBy)) { lensW = Math.max(lensW, Math.min(plotW - minRight - 12, cols * (phone ? 180 : 260))); }
  lensW = half(Math.max(Math.min(lensW, 140), Math.min(lensW, plotW - minLeft - minRight)));
  const outside = Math.max(0, plotW - lensW);
  // (a following lens's time: from its page's first station, ta, to its last, tPage, told or
  // not; neither changes while the page fills)
  const tPage = paged ? subject.told[pageFull - 1] : tb;
  const leftT = Math.max(0, ta - L0);
  const rightT = Math.max(0, R1 - tPage);
  let leftPx = still ? outside - FOLLOW.gap : leftT + rightT > 0 ? (outside * leftT) / (leftT + rightT) : outside / 2;
  const lo = Math.min(minLeft, outside);
  leftPx = clamp(leftPx, lo, Math.max(lo, outside - minRight));
  // the newest stations in the lens with a long stretch after them where nothing was told: the lens
  // takes most of that stretch, so its names have room (the stretch keeps enough to show time
  // running on to now; the lens's left edge stays where its time puts it)
  if (still ? false : paged ? cols > 0 : end === nBy && nLens > 0) {
    const spare = outside - leftPx - Math.max(minRight, 64);
    if (spare > 0) { lensW = half(lensW + spare); }
  }
  const lensL = half(xs + leftPx);
  const lensR = half(lensL + lensW);
  if (opts.seen) { // (planLine: a magnifier an earlier try laid out is not laid out again)
    const key = `${start}|${end}|${lensL}|${lensR}`;
    if (opts.seen.has(key)) { return null; }
    opts.seen.add(key);
  }
  const leftEnd = lensL - LINE.gap;
  const rightStart = lensR + LINE.gap;
  const colW = cols ? lensW / cols : lensW;
  const txLeft = (t) => half(leftT > 0 ? xs + ((Math.max(L0, t) - L0) / leftT) * (leftEnd - xs) : (xs + leftEnd) / 2);
  // right of the lens: [tb, T] up to the now line, then the rest of the page; the now line keeps
  // room for the fold after the lens when there is one
  const needRight = end < nBy ? pillW(nBy - end) + 2 * LINE.gap + 8 : 0;
  const map = { xs, x1, L0, R1, ta, tb, lensL, lensR, leftEnd, rightStart, start, end, colW, needRight };
  // a following lens: while its page fills, the now line runs through its columns (nowX); once
  // the page is full, on in the right part's time (tPage to R1, fixed for the page), as for any
  // lens; the names are laid out as far as the lens's end whatever the now line's place, so they
  // stay put while it moves
  const txPage = (t) => half(clamp(rightStart + (R1 > tPage ? (t - tPage) / (R1 - tPage) : 1) * (x1 - rightStart), rightStart, x1));
  if (paged) {
    map.paged = { k: cols, c0: lensL + colW / 2, times: subject.told.slice(start, pageFull) };
  }
  const xT = nowX(map, T);
  const xNames = paged ? rightStart : xT;
  const txRight = (t) => (paged ? txPage(t) : half(t <= T ? (T > tb ? rightStart + ((t - tb) / (T - tb)) * (xT - rightStart) : rightStart)
    : xT + (R1 > T ? ((t - T) / (R1 - T)) * (x1 - xT) : 0)));

  const tw = trunkWidth(nBy);
  const laneGuess = new Set(partners.slice(0, 2).map((p) => p.id));
  const ctx = { lanes: laneGuess, anchors: index.anchors };

  // the stations of the page (and every lens station); those before L0 are only counted
  const firstPos = Math.min(start, upper(subject.told, L0 - 1));
  // only the stations near the lens (and the selected station's supersession links) compete for a
  // grey bar, so a long line costs no more than a short one; the others only need their place
  const NEAR = 160;
  const selM = opts.selectedId ? index.memById.get(opts.selectedId) : null;
  const links = new Set(selM ? [selM.superseded_by, ...(selM.supersedes || [])].filter(Boolean) : []);
  const stations = [];
  for (let i = firstPos; i < nBy; i++) {
    const m = subject.ms[i];
    const side = i < start ? -1 : i >= end ? 1 : 0;
    const anchors = index.anchors(m);
    const near = (i >= start - NEAR && i < end + NEAR) || links.has(m.id);
    stations.push({
      id: m.id, m, i, t: m.created_at_ms, side, anchors,
      x: side === 0 ? half(lensL + colW * (i - start + 0.5)) : side < 0 ? txLeft(m.created_at_ms) : txRight(m.created_at_ms),
      glyph: glyphOf(m, T, anchors.length, env),
      amber: near ? Math.min(BUDGET.amber, ownBy(m, T, env)) : 0,
      assistant: near ? assistantOnly(m, env) : false,
      score: near ? score(m, T, ctx, env) : -1,
      mode: side === 0 ? "named" : "fold",
      lanes: [],
    });
  }
  const byStationId = new Map(stations.map((s) => [s.id, s]));
  const priority = (a, b) => b.score - a.score || byTie(a.m, b.m);
  const lensStations = stations.filter((s) => s.side === 0);
  // a following lens's page stations not told by T: their names take the room they will take (as
  // they read when told), so the names already shown keep their places when they come; they are
  // not drawn
  const ghosts = [];
  for (let i = nBy; paged && i < pageFull; i++) {
    const m = subject.ms[i];
    const t = m.created_at_ms;
    const anchors = index.anchors(m);
    ghosts.push({
      id: m.id, m, i, t, side: 0, anchors, x: half(lensL + colW * (i - start + 0.5)), glyph: glyphOf(m, t, anchors.length, env),
      amber: Math.min(BUDGET.amber, ownBy(m, t, env)), assistant: assistantOnly(m, env), score: score(m, t, ctx, env), mode: "named", lanes: [], ghost: true,
    });
  }

  // the selected station's supersession partner (the arc's other end) gets a bar outside the lens
  let partnerId = null;
  const sel = opts.selectedId ? byStationId.get(opts.selectedId) : null;
  if (sel) {
    const next = sel.m.superseded_by ? byStationId.get(sel.m.superseded_by) : null;
    if (next && env.statusAt(sel.m, T) === "past") { partnerId = next.id; }
    else {
      const prev = (sel.m.supersedes || []).map((id) => byStationId.get(id)).find((p) => p && env.statusAt(p.m, T) === "past");
      if (prev) { partnerId = prev.id; }
    }
  }

  // grey bars: the best stations outside the lens, 48 px apart, clear of the lens and the now line.
  // The selected station's supersession partner is never folded: it always takes a bar (one of
  // the budget's, in place of the lowest-scored one), so the arc ends at its own glyph
  const barBox = (st) => {
    const w = half(clamp(0.6 * Array.from(st.m.statement).length, 18, 34));
    const left = st.anchors.length > 1 ? st.x - 8 - w : st.x - w / 2; // an interchange's spur passes right of it
    const y = st.glyph === "past" ? trunkY + LINE.barBelow : trunkY - LINE.barAbove;
    return { x: half(clamp(left, xs, Math.max(xs, xT - 6 - w))), y, w, h: 4 };
  };
  const inRoom = (st) => (st.side < 0 ? st.x >= xs + 12 && st.x <= leftEnd - 14 : st.x >= rightStart + 14 && st.x <= xT - 14);
  const cap = new Map([[-1, budget.bars], [1, budget.bars]]); // other bars a side may take (fewer when its fold needs the room)
  const partnerSt = partnerId ? byStationId.get(partnerId) : null;
  const forced = partnerSt && partnerSt.side !== 0 ? partnerSt : null;
  let bars = [];
  const pickBars = () => {
    for (const st of stations) { if (st.mode === "bar") { st.mode = "fold"; st.bar = null; } }
    bars = [];
    if (forced) {
      forced.mode = "bar";
      forced.bar = { box: barBox(forced), amber: forced.amber };
      bars.push(forced);
    }
    const cands = stations.filter((s) => s.side !== 0 && s.score >= 0 && s !== forced && inRoom(s)).sort(priority);
    for (const st of cands) {
      if (bars.length >= budget.bars) { break; }
      if (bars.filter((b) => b.side === st.side && b !== forced).length >= cap.get(st.side)) { continue; }
      if (bars.some((b) => Math.abs(b.x - st.x) < 48)) { continue; }
      st.mode = "bar";
      st.bar = { box: barBox(st), amber: st.amber };
      bars.push(st);
    }
  };

  // folds: everything else on a side of the lens, one capsule each, in the free stretch nearest
  // the lens; a side whose capsule finds no room gives up a bar, and with none left the capsule
  // stands in the middle of its side
  const leftAll = start; // stations before the lens, those before the page included
  let folds = [];
  const placeFolds = (force) => {
    folds = [];
    for (const side of [-1, 1]) {
      const sideBars = bars.filter((b) => b.side === side);
      const n = side < 0 ? leftAll - sideBars.length : nBy - end - sideBars.length;
      if (n <= 0) { continue; }
      const segLo = side < 0 ? xs - 4 : rightStart - 4;
      const segHi = side < 0 ? leftEnd + 4 : xT - 8;
      const taken = sideBars.map((b) => [b.x - 12, b.x + 12]).sort((a, b) => a[0] - b[0]);
      const free = [];
      let cur = segLo;
      for (const [a, b] of taken) { if (a > cur) { free.push([cur, a]); } cur = Math.max(cur, b); }
      if (segHi > cur) { free.push([cur, segHi]); }
      const w = pillW(n);
      const fits = free.filter(([a, b]) => b - a >= w + 8);
      if (!fits.length && !force) { return side; }
      const widest = free.slice().sort((a, b) => (b[1] - b[0]) - (a[1] - a[0]))[0] || [segLo, segHi];
      const cx = fits.length
        ? half(side < 0 ? fits[fits.length - 1][1] - 6 - w / 2 : fits[0][0] + 6 + w / 2)
        : half((widest[0] + widest[1]) / 2);
      const first = side < 0 ? 0 : end;
      const last = side < 0 ? start - 1 : nBy - 1;
      folds.push({
        side, n, w, cx, text: foldText(n), members: stations.filter((s) => s.side === side && s.mode === "fold"),
        from: subject.told[first], to: subject.told[last],
      });
    }
    return 0;
  };
  pickBars();
  for (let round = 0; round < 8; round++) {
    const bad = placeFolds(false);
    if (!bad) { break; }
    const own = bars.filter((b) => b.side === bad && b !== forced).length;
    if (!own) { note("a fold without room"); placeFolds(true); break; }
    note("a bar passed over for a fold");
    cap.set(bad, own - 1);
    pickBars();
  }
  // a fold of one station is no fold: that station is drawn as a plain glyph
  folds = folds.filter((f) => {
    if (f.n !== 1 || f.members.length !== 1) { return true; }
    f.members[0].mode = "dot";
    return false;
  });
  // a plain stop told close to a bar's station would draw over it: the side's drawn stations are
  // spread 22 px apart in their order (that side has no fold left to keep clear of)
  for (const side of [-1, 1]) {
    const drawn = stations.filter((s) => s.side === side && (s.mode === "dot" || s.mode === "bar")).sort((a, b) => a.i - b.i);
    if (!drawn.some((s) => s.mode === "dot") || drawn.length < 2) { continue; }
    const GAP = 22;
    const lo = side < 0 ? xs + 6 : rightStart + 6;
    const hi = side < 0 ? leftEnd - 6 : xT - 6;
    const xsOf = drawn.map((s) => s.x);
    for (let k = 1; k < xsOf.length; k++) { xsOf[k] = Math.max(xsOf[k], xsOf[k - 1] + GAP); }
    xsOf[xsOf.length - 1] = Math.min(xsOf[xsOf.length - 1], hi);
    for (let k = xsOf.length - 2; k >= 0; k--) { xsOf[k] = Math.min(xsOf[k], xsOf[k + 1] - GAP); }
    xsOf[0] = Math.max(xsOf[0], lo);
    drawn.forEach((s, k) => {
      if (xsOf[k] === s.x) { return; }
      s.x = half(xsOf[k]);
      if (s.mode === "bar") { s.bar.box = barBox(s); }
    });
  }
  const foldH = clamp(tw + 8, 12, LINE.foldH);

  // lanes: partners with something visible to meet (a lens station, a bar or a fold); with a
  // subject, the user up and its top other partner down; with the user, its top two
  const foldShares = (f, id) => (f.side < 0
    ? subject.ms.slice(0, start).some((m) => index.anchors(m).includes(id) && !bars.some((b) => b.id === m.id))
    : f.members.some((s) => s.anchors.includes(id)));
  const meets = (id) => {
    const out = [];
    for (const st of [...lensStations, ...bars, ...stations.filter((s) => s.mode === "dot")]) {
      if (st.anchors.includes(id)) { out.push({ x: st.x, st, prio: st.side === 0 ? 0 : 1 }); }
    }
    for (const f of folds) { if (foldShares(f, id)) { out.push({ x: f.cx, fold: f, prio: 2 }); } }
    return out;
  };
  const candidates = partners.filter((p) => p.id !== sid).slice(0, 6);
  if (opts.lanePick && !candidates.some((p) => p.id === opts.lanePick)) {
    const pick = partners.find((p) => p.id === opts.lanePick);
    if (pick) { candidates.unshift(pick); }
  }
  const meetsOf = new Map();
  const meetsFor = (id) => { if (!meetsOf.has(id)) { meetsOf.set(id, meets(id)); } return meetsOf.get(id); };
  const lanes = [];
  if (span < 250) {
    // too short a pane (a phone with the card open): the line alone, so its names keep their room
  } else if (sid !== index.userId) {
    const user = partners.find((p) => p.id === index.userId);
    if (user && meetsFor(user.id).length) { lanes.push({ id: user.id, role: "up", y: upY, n: user.n }); }
    const others = candidates.filter((p) => p.id !== index.userId);
    const ordered = [...others.filter((p) => p.id === opts.lanePick), ...others.filter((p) => p.id !== opts.lanePick)];
    const down = ordered.find((p) => meetsFor(p.id).length);
    if (down) { lanes.push({ id: down.id, role: "down", y: downY, n: down.n }); }
  } else {
    const first = candidates.find((p) => p.id !== opts.lanePick && meetsFor(p.id).length)
      || candidates.find((p) => meetsFor(p.id).length);
    if (first) { lanes.push({ id: first.id, role: "up", y: upY, n: first.n }); }
    const rest = candidates.filter((p) => !first || p.id !== first.id);
    const ordered = [...rest.filter((p) => p.id === opts.lanePick), ...rest.filter((p) => p.id !== opts.lanePick)];
    const second = ordered.find((p) => meetsFor(p.id).length);
    if (second) { lanes.push({ id: second.id, role: "down", y: downY, n: second.n }); }
  }
  const laneIds = new Set(lanes.map((l) => l.id));
  for (const st of stations) { st.lanes = st.anchors.filter((a) => laneIds.has(a)); }

  // notches (at most 2 a lane, 56 px apart): its best lens station, then a bar or a fold outside
  // the lens (so the lane runs along the line), then the other lens stations
  // (the second lane meets another lens station than the first when it can, so each name keeps
  // one side free)
  const notched = new Set();
  // the lane that meets the fewest lens stations (then the fewest in all) picks its notch first, so
  // a lane that meets more (the user's) leaves that station alone and each name keeps a side free
  // (a lane meets the lens at its station with the shortest name: the spur takes a side of that
  // name, and a short name has room beside it)
  const shortest = (a, b) => env.measure(a.m.statement, platePx) - env.measure(b.m.statement, platePx);
  const lensMeets = (lane) => meetsFor(lane.id).filter((it) => it.st && it.st.side === 0).length;
  const byChoice = (a, b) => lensMeets(a) - lensMeets(b) || meetsFor(a.id).length - meetsFor(b.id).length;
  const shapeOf = (lane) => {
    // (a following lens's page stations not told yet compete too: a notch one of them will take
    // is held for it, unseen, rather than given to a told neighbour first and moved when it comes)
    const ahead = ghosts.filter((g) => g.anchors.includes(lane.id)).map((g) => ({ x: g.x, st: g, prio: 0 }));
    const all = [...meetsFor(lane.id), ...ahead];
    const inLens = all.filter((it) => it.st && it.st.side === 0)
      .sort((a, b) => Number(notched.has(a.st.id)) - Number(notched.has(b.st.id)) || shortest(a.st, b.st) || priority(a.st, b.st));
    const rest = all.filter((it) => !(it.st && it.st.side === 0)).sort((a, b) => a.prio - b.prio || b.x - a.x);
    // a second lens notch only at a station no other lane reaches: a station reached from both
    // sides would have no free side left for its name
    // (a lens station another lane notched is met only by a lane with nothing else to meet)
    const freeIn = inLens.filter((it) => !notched.has(it.st.id));
    const items = [...freeIn.slice(0, 1), ...rest, ...freeIn.slice(1)];
    const picked = [];
    for (const it of items) {
      if (picked.length >= BUDGET.notches) { break; }
      if (it.x - LINE.notch < xs - 8 || picked.some((k) => Math.abs(k.x - it.x) < 56)) { continue; }
      // a notch at the now edge leaves no room for the lane's return arm: only as its one notch
      if (picked.length && xNames - it.x < LINE.notch) { continue; }
      picked.push(it);
      if (it.st) { notched.add(it.st.id); }
    }
    const reserved = picked.filter((k) => k.st && k.st.ghost);
    const kept = picked.filter((k) => !(k.st && k.st.ghost));
    const told = inLens.find((it) => !it.st.ghost);
    if (!kept.length && told) { kept.push(told); notched.add(told.st.id); }
    kept.sort((a, b) => a.x - b.x);
    // every line starts at the seal column, so the seals stand in one column as in the design
    return { ...lane, start: xs, fade: start > 0 && firstPos > 0, kept, reserved, w: laneWidth(lane.n, tw), colour: laneColour(index, lane.id, subject) };
  };
  const shaped = new Map(lanes.slice().sort(byChoice).map((lane) => [lane, shapeOf(lane)]));
  const laneShapes = lanes.map((lane) => shaped.get(lane));
  const dirOf = (lane) => (lane.role === "up" ? 1 : -1); // toward the trunk
  const capOf = (st) => {
    const reached = laneShapes.filter((l) => l.kept.some((k) => k.st === st)).length;
    return reached >= 2 || st.anchors.length >= 3 ? 28 : 22;
  };
  const spurs = [];
  for (const lane of laneShapes) {
    const dir = dirOf(lane);
    const tip = half(lane.y + dir * LINE.notch);
    lane.spurs = lane.kept.map((k) => {
      const reach = k.fold ? foldH / 2 : glyphReach(k.st);
      const y2 = half(trunkY - dir * reach);
      const s = { id: k.st ? k.st.id : "fold:" + k.fold.side, x: k.x, y1: tip, y2 };
      spurs.push({ x: k.x - 3, y: Math.min(tip, y2), w: 6, h: Math.abs(y2 - tip) });
      return s;
    });
    // (a notch held for a station not told yet: its spur's room is kept clear of names, undrawn)
    for (const k of lane.reserved) {
      const y2 = half(trunkY - dir * glyphReach(k.st));
      spurs.push({ x: k.x - 3, y: Math.min(tip, y2), w: 6, h: Math.abs(y2 - tip) });
    }
  }
  for (const st of stations) { st.capH = st.glyph === "interchange" ? capOf(st) : 22; }
  function glyphReach(st) {
    if (st.glyph === "interchange") { return capOf(st) / 2; }
    return { retract: 8, past: 6, doubt: 6, event: 9, station: 5 }[st.glyph];
  }

  // plates: every lens station named inside the lens, clear of the lanes, the spurs, the trunk,
  // the now line and each other, each by its own station; 2 lines in every place first, then 3, then 4
  const laneBands = laneShapes.map((l) => ({ x: l.start, y: l.y - l.w / 2 - 3, w: Math.max(0, xNames - l.start), h: l.w + 6 }));
  const trunkBand = { x: xs, y: trunkY - tw / 2 - 2, w: Math.max(0, xNames - xs), h: tw + 4 };
  const barBoxes = bars.map((b) => b.bar.box);
  const inLensBox = (box) => box.x >= lensL + 4 && box.x + box.w <= Math.min(lensR - 4, xNames - 8)
    && box.y >= top - 4 && box.y + box.h <= bottom + 4;
  const plates = [];
  const order = [...lensStations, ...ghosts].sort((a, b) => Number(b.id === opts.selectedId) - Number(a.id === opts.selectedId) || a.i - b.i);
  // the sides: each name on the side its spur leaves free, and the names spread so that the
  // narrowest gets the most room (then the newest above); each name owns the stretch of its side
  // up to halfway to its neighbour there
  const spurSide = (st) => {
    const up = laneShapes.some((l) => l.role === "up" && [...l.kept, ...l.reserved].some((k) => k.st === st));
    const down = laneShapes.some((l) => l.role === "down" && [...l.kept, ...l.reserved].some((k) => k.st === st));
    return up && !down ? false : down && !up ? true : null; // true: above
  };
  const sorted = [...lensStations, ...ghosts].sort((a, b) => a.i - b.i);
  const forcedSides = sorted.map(spurSide);
  const stretches = (above) => sorted.map((st, j) => {
    let lo = lensL + 4;
    let hi = Math.min(lensR, xNames - 4) - 4;
    for (let k = j - 1; k >= 0; k--) { if (above[k] === above[j]) { lo = (sorted[k].x + st.x) / 2 + 5; break; } }
    for (let k = j + 1; k < sorted.length; k++) { if (above[k] === above[j]) { hi = (sorted[k].x + st.x) / 2 - 5; break; } }
    for (const s of spurs) { // a spur on that side bounds the stretch too
      if ((s.y < trunkY) !== above[j] || Math.abs(s.x + 3 - st.x) < 1) { continue; }
      if (s.x + 3 < st.x) { lo = Math.max(lo, s.x + 10); } else { hi = Math.min(hi, s.x - 4); }
    }
    return [lo, hi];
  });
  const widest = phone ? 200 : 380;
  const narrow = Math.max(56, Math.floor(colW - 10));
  const lensLo = lensL + 4;
  const lensHi = Math.min(lensR - 4, xNames - 8);
  const baseBars = barBoxes.slice();
  // a station's plate body at a width and a line count (the layouts of the sides share them)
  const bodies = opts.cache ? opts.cache.bodies : new Map(); // (shared by the magnifier's widths)
  const bodyOf = (st, w, L) => {
    const key = `${st.id}|${w}|${L}`;
    let bd = bodies.get(key);
    if (!bd) { bd = plateBody(st, w, env, index, sid, L, platePx, lineH); bodies.set(key, bd); }
    return bd;
  };
  // the width a name takes in L lines: a short one on one line, a longer one as narrow as keeps it
  // whole in L lines (a compact block, so the names beside it keep their room); a name that no
  // width up to the widest keeps whole takes the widest
  const oneLine = platePx >= 14 ? 160 : 140;
  const widths = opts.cache ? opts.cache.widths : new Map();
  const widthFor = (st, L) => {
    const key = `${st.id}|${L}`;
    let w = widths.get(key);
    if (w !== undefined) { return w; }
    const one = bodyOf(st, widest, 1);
    if (!one.cut && one.w <= oneLine) {
      w = one.w;
    } else if (bodyOf(st, widest, L).cut) {
      w = widest;
    } else {
      let lo = 40;
      let hi = widest;
      while (hi - lo > 2) {
        const mid = Math.floor((lo + hi) / 2);
        if (bodyOf(st, mid, L).cut) { lo = mid; } else { hi = mid; }
      }
      w = hi;
    }
    widths.set(key, w);
    return w;
  };
  const free = (box) => inLensBox(box)
    && !plates.some((p) => overlaps(box, p.box, 10, 4))
    && !spurs.some((s) => overlaps(box, s, 2, 0))
    && !laneBands.some((b) => overlaps(box, b))
    && !barBoxes.some((b) => overlaps(box, b, 4, 2))
    && !overlaps(box, trunkBand);
  // what keeps a box from being free (the dev tools' layout notes)
  const blockedBy = (box) => (!inLensBox(box) ? `lens[${box.x}+${box.w},${box.y}+${box.h}]` : plates.some((p) => overlaps(box, p.box, 10, 4)) ? "name"
    : spurs.some((s) => overlaps(box, s, 2, 0)) ? "spur" : laneBands.some((b) => overlaps(box, b)) ? "lane"
    : barBoxes.some((b) => overlaps(box, b, 4, 2)) ? "bar" : "trunk");
  // one layout of the names for a choice of sides (above[j] for the j-th lens station): each name
  // owns the stretch of its side up to halfway to its neighbour there (and a spur on that side)
  const layoutFor = (above, ord, eager) => {
    const own = stretches(above);
    const stretchOf = new Map(sorted.map((st, j) => {
      const flipped = above.slice(); // its stretch on the other side too, as if it stood there
      flipped[j] = !above[j];
      return [st.id, { above: above[j], range: own[j], other: stretches(flipped)[j] }];
    }));
    // the tries, on its side then the other: over its station within its stretch; beside its
    // spur, the side with more room first; then (wide) across the lens wherever the other names
    // leave room; then a column wide
    // (a name beside its station stays nearer it than the next station on the trunk, either side's)
    const triesOf = (st, wide) => {
      const { above: prefAbove, range, other } = stretchOf.get(st.id);
      const w = (span2) => Math.floor(Math.min(widest, span2));
      const j = sorted.indexOf(st);
      const nbL = j > 0 ? sorted[j - 1].x : -Infinity;
      const nbR = j < sorted.length - 1 ? sorted[j + 1].x : Infinity;
      const capL = (bw) => Math.min(bw, Math.floor(st.x - nbL - 17));
      const capR = (bw) => Math.min(bw, Math.floor(nbR - st.x - 17));
      // the stretch between its neighbours, where it reads as no other station's name
      const zone = (a, b) => [Math.max(a, nbL + 9), Math.min(b, nbR - 9)];
      const tries = [];
      for (const side of [prefAbove, !prefAbove]) {
        const [a, b] = side === prefAbove ? range : other;
        tries.push([side, w(b - a), "c", a, b]);
        const [za, zb] = zone(a, b);
        if (zb - za < b - a) { tries.push([side, w(zb - za), "c", za, zb]); }
        const beside = [["l", capL(w(st.x - 8 - a))], ["r", capR(w(b - st.x - 8))]].sort((p, q) => q[1] - p[1]);
        for (const [at, bw] of beside) { tries.push([side, bw, at, a, b]); }
        if (wide) {
          // the free stretch on this side as the other names actually stand (not halfway to them)
          let fl = lensLo;
          let fh = lensHi;
          for (const p of plates) {
            if ((p.box.y < trunkY) !== side) { continue; }
            if (p.box.x + p.box.w <= st.x) { fl = Math.max(fl, p.box.x + p.box.w + 11); } else if (p.box.x >= st.x) { fh = Math.min(fh, p.box.x - 11); }
          }
          for (const s of spurs) {
            if ((s.y < trunkY) !== side || Math.abs(s.x + 3 - st.x) < 1) { continue; }
            if (s.x + 3 < st.x) { fl = Math.max(fl, s.x + 9); } else { fh = Math.min(fh, s.x - 3); }
          }
          if (fh - fl > b - a) { tries.push([side, w(fh - fl), "c", fl, fh]); }
          const [ya, yb] = zone(fl, fh);
          if (yb - ya > zb - za) { tries.push([side, w(yb - ya), "c", ya, yb]); }
          tries.push([side, w(lensHi - lensLo), "c", lensLo, lensHi]);
          const across = [["l", capL(w(st.x - 8 - lensLo))], ["r", capR(w(lensHi - st.x - 8))]].sort((p, q) => q[1] - p[1]);
          for (const [at, bw] of across) { tries.push([side, bw, at, lensLo, lensHi]); }
        }
        tries.push([side, narrow, "c", a, b]);
      }
      return tries;
    };
    // the first place where its whole name fits in at most L lines (and the first place for its
    // name cut short); a place counts only where the name reads as its own station's (ownerOf)
    const placeName = (st, wide, L, why) => {
      let cutHit = null;
      const seen = new Set();
      for (const [side, w, at, a, b] of triesOf(st, wide)) {
        const key = `${side}|${w}|${at}|${a}`;
        if (w < 56 || seen.has(key)) { continue; }
        seen.add(key);
        const bd = bodyOf(st, Math.min(w, widthFor(st, L)), L);
        const y = side ? half(trunkY - LINE.plateGapY - bd.h) : half(trunkY + LINE.plateGapY);
        const x = at === "c" ? clamp(st.x - bd.w / 2, a, b - bd.w) : at === "r" ? st.x + 8 : st.x - 8 - bd.w;
        const box = { x: half(x), y, w: bd.w, h: bd.h };
        if (!free(box)) { if (why) { why.push(`${side ? "up" : "dn"}${at}${w}x${L}:${blockedBy(box)}`); } continue; }
        if (ownerOf(box, sorted) !== st) { if (why) { why.push(`${side ? "up" : "dn"}${at}${w}x${L}:away`); } continue; }
        if (!bd.cut) { return { whole: { ...bd, box }, cut: null }; }
        if (why) { why.push(`${side ? "up" : "dn"}${at}${w}x${L}:cut`); }
        if (!cutHit) { cutHit = { ...bd, box }; }
      }
      return { whole: null, cut: cutHit };
    };
    plates.length = 0;
    barBoxes.length = 0;
    barBoxes.push(...baseBars);
    const got = new Map();
    // a name grows wide before it grows tall: every name tries every place at 2 lines (its own
    // stretch first, for all of them; then the whole lens around the others; or, eager, each name
    // every place in turn), then at 3, then at 4
    const rounds = eager ? [[true, ord]] : [[false, ord], [true, ord]];
    for (let L = 2; L <= maxLines; L++) {
      for (const [wide, list] of rounds) {
        for (const st of list) {
          if (got.has(st.id)) { continue; }
          const r = placeName(st, wide, L, null);
          if (r.whole && L > 2 && opts.trace) { // (the dev tools: what kept it from 2 lines)
            const why = [];
            placeName(st, true, 2, why);
            note(`tall name ${st.id.slice(-6)} at ${st.x}: ${why.slice(0, 30).join(" ")}`);
          }
          if (r.whole) { got.set(st.id, r.whole); plates.push(r.whole); }
        }
      }
    }
    // a name that fits nowhere whole: cut short where the most of it shows
    for (const st of ord) {
      if (got.has(st.id)) { continue; }
      const why = opts.trace ? [] : null;
      let plate = null;
      for (let L = maxLines; L >= 2 && !plate; L--) { plate = placeName(st, true, L, why).cut; }
      if (why) { note(`cut name ${st.id.slice(-6)} at ${st.x}: ${why.slice(0, 40).join(" ")}`); }
      if (plate) { got.set(st.id, plate); plates.push(plate); }
    }
    let score = 0;
    for (const st of order) {
      const p = got.get(st.id);
      score += !p ? 10000 : (p.cut ? 1000 : 0) + (p.lines.length >= 3 ? 100 : 0) + p.lines.length;
    }
    return { got, score };
  };
  // the sides: each name on the side its spur leaves free, the names spread so that the narrowest
  // gets the most room (then the newest above); when a name would still be cut or take 3 lines or
  // more, every other choice of sides is laid out too and the one that cuts the fewest names, then
  // has the fewest tall ones, wins
  const masks = [];
  for (let mask = 0; mask < 1 << sorted.length; mask++) {
    const above = sorted.map((_, j) => Boolean(mask & (1 << j)));
    const clash = forcedSides.filter((f, j) => f !== null && f !== above[j]).length;
    const room = Math.min(...stretches(above).map(([a, b]) => b - a));
    masks.push({ above, clash, geo: -1000 * clash + room + (above[sorted.length - 1] ? 1 : 0) });
  }
  masks.sort((a, b) => b.geo - a.geo);
  // a following lens keeps the sides its page's names take once the page is full (planLine lays
  // that moment out first: opts.sides), so a name does not hop to the other side when a neighbour
  // comes; only where no lane's spur now stands on that side
  const keep = opts.sides ? sorted.map((st) => opts.sides.above[st.id]) : null;
  if (keep && keep.every((v) => typeof v === "boolean")) {
    const m = masks.find((q) => q.above.every((v, j) => v === keep[j]));
    if (m && m.clash === 0) { masks.splice(masks.indexOf(m), 1); masks.unshift(m); }
  }
  // the names placed in their order on the line, then the longest first, each at once wherever it
  // fits (a long name takes its room before the short ones fill the gaps); the selected one first
  const longest = order.slice().sort((a, b) => Number(b.id === opts.selectedId) - Number(a.id === opts.selectedId)
    || widthFor(b, 2) - widthFor(a, 2) || a.i - b.i);
  const orders = opts.sides && opts.sides.eager ? [[longest, true], [order, false]] : [[order, false], [longest, true]];
  let best = null;
  let last = null;
  search: for (const m of masks) {
    for (const [ord, eager] of orders) {
      const r = layoutFor(m.above, ord, eager);
      last = r;
      r.score += 50 * m.clash;
      if (!best || r.score < best.score) { best = r; best.above = m.above; best.ord = ord; best.eager = eager; }
      if (best.score < 100) { break search; } // every name whole in 2 lines or fewer: the first such layout is kept
    }
  }
  if (best !== last) { layoutFor(best.above, best.ord, best.eager); } // the arrays hold the last layout tried
  for (const st of order) {
    if (st.ghost) { continue; }
    const plate = best.got.get(st.id);
    if (plate) { st.plate = plate; continue; }
    // no room for its name: a grey bar, as outside the lens
    note("no room in the lens " + st.id);
    const box = barBox(st);
    const down = { ...box, y: trunkY + LINE.barBelow };
    st.mode = "bar";
    st.bar = { box: [box, down].find((b) => !plates.some((p) => overlaps(b, p.box, 2, 2))) || box, amber: st.amber };
    barBoxes.push(st.bar.box);
  }

  // the lines: lanes first, the trunk last
  const lines = [];
  const sealH = 16;
  const sealOf = (id, x, y, inColumn) => {
    const text = index.seals.get(id) || "#";
    const w = Math.max(22, Math.ceil(env.measure(text, 12)) + 8);
    const sx = inColumn ? LINE.sealX : Math.max(LINE.sealX, x - 6 - w);
    return { text, x: half(sx), y: half(y - sealH / 2), w, h: sealH, ramp: index.byId.get(id).colour.ramp };
  };
  for (const lane of laneShapes) {
    const dir = dirOf(lane);
    const pts = [[lane.start, lane.y]];
    let tail = null;
    for (const k of lane.kept) {
      pts.push([half(k.x - LINE.notch), lane.y], [k.x, half(lane.y + dir * LINE.notch)]);
      if (xT - k.x < LINE.notch) {
        // the station stands at the now edge: a short return arm up to the now line (the lane never
        // ends inside the trunk); the view redraws it as the now line moves
        tail = { head: pts.slice(), x: k.x, y: lane.y, dir, notch: LINE.notch };
        pts.push(...tailPoints(tail, xT));
        break;
      }
      pts.push([half(k.x + LINE.notch), lane.y]);
    }
    if (!tail) { pts.push([xT, lane.y]); }
    lines.push({
      id: lane.id, role: lane.role, y: lane.y, w: lane.w, colour: lane.colour, fade: lane.fade, points: pts,
      spurs: lane.spurs, seal: sealOf(lane.id, lane.start, lane.y, lane.start - 40 < x0), n: lane.n, tail,
    });
  }
  const firstLens = lensStations[0];
  const trunkStart = start > 0 || lines.length ? xs : firstLens ? half(Math.max(xs, firstLens.x - 24)) : xs;
  const trunkFade = start > 0 && firstPos > 0;
  if (nBy) {
    lines.push({
      id: sid, role: "trunk", y: trunkY, w: tw, colour: subject.colour, fade: trunkFade,
      points: [[trunkStart, trunkY], [xT, trunkY]], spurs: [],
      seal: sealOf(sid, trunkStart, trunkY, trunkStart - 40 < x0), n: nBy, tail: null,
    });
  }

  const foldList = folds.map((f) => ({
    x: half(f.cx - f.w / 2), y: half(trunkY - foldH / 2), w: f.w, h: foldH, cx: f.cx, n: f.n, side: f.side,
    text: f.text, ids: f.members.map((s) => s.id), from: f.from, to: f.to,
  }));

  // the supersession arc (at most one)
  const foldAt = (id) => { const f = foldList.find((g) => g.ids.includes(id)); return f ? f.cx : null; };
  const rows = { trunkY, upY, downY, top, bottom, hasUp: lanes.some((l) => l.role === "up"), hasDown: lanes.some((l) => l.role === "down") };
  const arc = planArc(stations, byStationId, opts.selectedId, T, rows, priority, foldAt, env);

  // the axis: month labels outside the lens, 52 px apart (years first, then quarters); the lens
  // shows its own dates under it
  const axis = [];
  const marks = monthsBetween(L0, R1, env.cal).filter((ms) => ms > L0 - 1000 && (ms <= ta || ms >= tPage))
    .map((ms) => ({ ms, x: ms <= ta ? txLeft(ms) : txRight(ms), month: env.monthOf(ms) }))
    .filter((a) => a.x >= xs - 4 && a.x <= x1 + 4 && (a.x < lensL - 34 || a.x > lensR + 34));
  const rank = (a) => (a.month === 0 ? 0 : a.month % 3 === 0 ? 1 : 2);
  for (const a of marks.slice().sort((p, q) => rank(p) - rank(q) || q.ms - p.ms)) {
    if (axis.every((b) => Math.abs(b.x - a.x) >= 52)) { axis.push({ x: a.x, ms: a.ms, year: a.month === 0 }); }
  }
  axis.sort((a, b) => a.x - b.x);
  if (axis.length && !axis.some((a) => a.year)) { axis[0].year = true; }

  // the "+N lines" chip: under the lowest seal of the column
  const more = partners.filter((p) => !laneIds.has(p.id) && p.id !== sid).length;
  const chipText = more > 0 ? env.moreText(more) : "";
  const lowest = Math.max(trunkY, ...lines.filter((l) => l.seal.x === LINE.sealX).map((l) => l.y));
  const chipY = lowest + 18 + 20 <= H - LINE.axis - 18 ? half(lowest + 18) : half(Math.min(upY, trunkY) - 44);
  const chip = more > 0 ? {
    n: more, text: chipText, x: LINE.sealX - 4, y: chipY, w: Math.ceil(env.measure(chipText, 12)) + 16, h: 20,
  } : null;

  const result = {
    W, H, phone: Boolean(phone), subjectId: sid, T, page: { j: page.j, from: page.from, to: page.to },
    x0, xs, x1, top, bottom, trunkY, upY, downY, xT, map, platePx, lineH, strip,
    lines, stations: stations.map(publicStation), folds: foldList, arc,
    lens: {
      x: lensL, w: half(lensR - lensL), top, bottom, from: ta, to: tb, start, end, total: nBy,
      follows: paged, k: paged ? cols : Math.max(1, end - start), tabY: top - 24,
      // (for moves, lensTarget: the stations a full lens holds here, and where a following lens's
      // page starts at T)
      size: Math.max(1, Math.min(K, nBy)), followStart: nBy ? Math.max(0, pageAt) : 0, rest,
    },
    shortFolds: short,
    now: { x: xT, top: top - 8, bottom, isNow: index.now - T < 86400000 },
    axis, axisY: H - LINE.axis,
    counts: { stops: nBy, before: firstPos },
    partners, moreLines: more, chip,
    empty: nBy === 0,
    // (a following lens: the sides its names took, which planLine keeps while the page fills)
    sides: paged && best && best.above ? { above: Object.fromEntries(sorted.map((st, j) => [st.id, best.above[j]])), eager: best.eager } : null,
    fit: best ? best.score : 0, // the names' layout: under 100 when every name is whole in 2 lines or fewer
  };
  result.key = lineKey(result, stations);
  return result;
}

/* A lane's return arm after its last notch when that notch stands near the now line at xT:
   45 degrees back up toward the lane, cut at the now line (or the whole arm and the lane on). */
export function tailPoints(tail, xT) {
  const back = xT - tail.x;
  if (back >= tail.notch) { return [[half(tail.x + tail.notch), tail.y], [xT, tail.y]]; }
  if (back < 1) { return []; }
  return [[xT, half(tail.y + tail.dir * (tail.notch - back))]];
}

function laneColour(index, laneId, subject) {
  const c = index.byId.get(laneId).colour;
  if (c.line !== subject.colour.line) { return c; }
  return TAIL_COLOURS.find((t) => t.line !== subject.colour.line);
}

/* Where a move of the line's lens takes it, as the lens to plan with next (planLine's opts.lens;
   null: it follows the newest again). Moves: {page: ±n} n lenses on (the folds, the lens's keys;
   a step back ends the new lens where this one starts, so no station is skipped when the next
   lens holds fewer), {by: ±n} n stations on (the route strip's keys), {at: i} centred on station
   i (a click on the route strip, Enter), {start: s} from station s (a drag), {home: true} the
   line's first stations. A move that reaches the stations a following lens shows at this
   moment (its page, which may not be full yet: lens.followStart) follows the newest again. */
export function lensTarget(plan, move) {
  const L = plan.lens;
  const total = L.total;
  if (!total) { return null; }
  const k = L.size || 1; // (the stations a full lens holds)
  const last = Math.max(0, total - k); // (the last start of a full lens)
  const pin = (s) => ({ start: clamp(Math.round(s), 0, last) });
  if (move.home) { return L.followStart <= 0 ? null : pin(0); }
  if (Number.isFinite(move.at)) {
    const i = clamp(Math.round(move.at), 0, total - 1);
    return i >= L.followStart ? null : pin(i - Math.floor((k - 1) / 2));
  }
  if (Number.isFinite(move.start)) { return move.start >= L.followStart || move.start >= last ? null : pin(move.start); }
  // (a step back from a following lens that cannot go further back still follows)
  const back = (r) => (L.follows && Number.isFinite(r.start) && r.start >= L.followStart ? null : r);
  if (Number.isFinite(move.by)) {
    const s = L.start + Math.round(move.by);
    if (move.by > 0) { return s >= L.followStart || s > last ? null : pin(s); }
    return back(pin(Math.min(s, last)));
  }
  if (Number.isFinite(move.page) && move.page > 0) {
    const s = L.end + (move.page - 1) * k;
    return s >= L.followStart || s > last ? null : pin(s);
  }
  if (Number.isFinite(move.page) && move.page < 0) {
    const e = L.start + (move.page + 1) * k;
    return back(e <= 1 ? pin(0) : { end: e });
  }
  return L.follows ? null : { start: L.start };
}

/* Where the lens would start with its left edge dragged to x in a plan: the edge's place along
   the room outside the lens is its time's place along the page, as the layout puts it there (at
   the far left: the line's first station; at the far right: its newest). */
export function lensStartAt(index, plan, x) {
  const s = index.byId.get(plan.subjectId);
  const m = plan.map;
  const K = plan.lens.k || 1;
  const n = plan.lens.total;
  const outside = m.x1 - m.xs - (m.lensR - m.lensL);
  const f = outside > 0 ? clamp((x - m.xs) / outside, 0, 1) : 0;
  if (f <= 0.01) { return 0; }
  if (f >= 0.99) { return Math.max(0, n - K); }
  const ta = m.L0 + f * Math.max(0, m.R1 - m.L0 - (m.tb - m.ta));
  return clamp(upper(s.told, ta - 1), 0, Math.max(0, n - K));
}

function planArc(stations, byStationId, selectedId, T, rows, priority, foldAt, env) {
  const { trunkY } = rows;
  const visible = (s) => s && (s.mode === "named" || s.mode === "bar" || s.mode === "dot");
  const told = (s) => s && s.t <= T;
  const successorOf = (st) => (st.m.superseded_by ? byStationId.get(st.m.superseded_by) || null : null);
  // where a station is drawn: its glyph, or (for the selected pair only) the fold that holds it
  const posOf = (s, loose) => (visible(s) ? s.x : loose ? foldAt(s.id) : null);
  let pair = null;
  const sel = selectedId ? byStationId.get(selectedId) : null;
  if (sel && visible(sel)) {
    const next = successorOf(sel);
    if (env.statusAt(sel.m, T) === "past" && told(next) && posOf(next, true) !== null) { pair = [sel, next]; }
    else {
      const prev = (sel.m.supersedes || []).map((id) => byStationId.get(id))
        .find((p) => p && env.statusAt(p.m, T) === "past" && posOf(p, true) !== null);
      if (prev) { pair = [prev, sel]; }
    }
  }
  if (!pair) {
    const ok = (s) => visible(s) && env.statusAt(s.m, T) === "past" && told(successorOf(s)) && visible(successorOf(s));
    const cand = stations.filter((s) => ok(s) && s.side === 0).sort(priority)[0]
      || stations.filter((s) => ok(s) && successorOf(s).side === 0).sort(priority)[0];
    if (cand) { pair = [cand, successorOf(cand)]; }
  }
  if (!pair) { return null; }
  const [a, b] = pair;
  const ax = posOf(a, true);
  const bx = posOf(b, true);
  if (Math.abs(bx - ax) < 24) { return null; }
  // below the trunk (above when there is no room below), clear of the plates over its span. Each
  // end starts under what hangs on that side of its station (its plate or bar), as in the design.
  const lo = Math.min(ax, bx);
  const hi = Math.max(ax, bx);
  const boxes = stations.filter((s) => (s.mode === "named" && s.plate) || (s.mode === "bar" && s.bar))
    .map((s) => ({ id: s.id, box: s.plate ? s.plate.box : s.bar.box }))
    .filter(({ box }) => box.x < hi && box.x + box.w > lo);
  const sideOf = (box) => (box.y >= trunkY ? 1 : -1);
  const plan = (sign) => {
    const endY = (s) => {
      const own = boxes.find((bx2) => bx2.id === s.id && sideOf(bx2.box) === sign);
      return own ? (sign > 0 ? own.box.y + own.box.h + 4 : own.box.y - 4) : trunkY + sign * 12;
    };
    const ya = endY(a);
    const yb = endY(b);
    const reach = boxes.filter((bx2) => sideOf(bx2.box) === sign).map((bx2) => (sign > 0 ? bx2.box.y + bx2.box.h : trunkY - bx2.box.y) - (sign > 0 ? trunkY : 0) + 12);
    const need = Math.max(28, Math.abs(ya - trunkY) + 14, Math.abs(yb - trunkY) + 14, ...reach);
    const room = sign > 0 ? (rows.hasDown ? rows.downY - 16 : rows.bottom - 20) - trunkY : trunkY - (rows.hasUp ? rows.upY + 40 : rows.top + 12);
    return { sign, ya, yb, need, room };
  };
  let side = plan(1);
  if (side.need > side.room) {
    const up = plan(-1);
    if (up.need <= up.room || up.need - up.room < side.need - side.room) { side = up; }
  }
  const lowest = Math.min(side.need, side.room);
  const yLow = trunkY + side.sign * lowest;
  // a cubic whose deepest point (its middle) is yLow: (ya + 6 cy + yb) / 8 = yLow
  const cy = half((8 * yLow - side.ya - side.yb) / 6);
  const c1 = ax + (bx - ax) * 0.25;
  const c2 = ax + (bx - ax) * 0.75;
  const rel = b.m.relation === "correct" || b.m.relation === "retract" ? b.m.relation : "update";
  const chip = { x: half((ax + bx) / 2), y: half(side.sign > 0 ? yLow + 16 : yLow - 8), rel };
  return {
    from: a.id, to: b.id, side: side.sign > 0 ? "below" : "above",
    d: [[ax, half(side.ya)], [half(c1), cy], [half(c2), cy], [bx, half(side.yb)]],
    chip,
  };
}

function publicStation(s) {
  const out = {
    id: s.id, i: s.i, x: s.x, t: s.t, side: s.side, glyph: s.glyph, mode: s.mode, score: s.score, anchors: s.anchors,
    amber: s.amber, assistant: s.assistant, capH: s.capH || 22, event: s.m.kind === "event",
  };
  if (s.plate) { out.plate = { box: s.plate.box, lines: s.plate.lines, rows: s.plate.rows, past: s.glyph === "past", cut: Boolean(s.plate.cut) }; }
  if (s.bar) { out.bar = s.bar; }
  return out;
}

/* What changes the left pane's structure (the view rebuilds when it changes; otherwise it moves
   only the now line and the line ends). */
function lineKey(plan, stations) {
  return [plan.page.j, plan.subjectId, plan.counts.stops, plan.lines.length, plan.lens.start, plan.lens.end,
    stations.map((s) => s.mode[0] + s.glyph[0]).join(""), plan.now.isNow ? 1 : 0, Math.round(plan.xT / 24)].join("|");
}

/* The cheap key of the left pane at T, without laying it out (binary searches only): the status
   changes and own words told by T among the newest 400 stations and the lens's own (opts.lens
   {start, end}, the drawn lens, which may sit further back). */
export function quickKey(index, opts, env) {
  const s = index.byId.get(opts.subjectId) || index.byId.get(index.userId);
  const page = windowPage(opts.T, index.range, env.cal);
  const n = upper(s.told, opts.T);
  let changes = 0;
  let words = 0;
  const count = (i) => {
    const m = s.ms[i];
    for (let k = 1; k < m.status_history.length; k++) { if (m.status_history[k].from_ms <= opts.T) { changes += 1; } }
    for (const q of m.quotes) { if (q.said_at_ms !== null && q.said_at_ms <= opts.T && env.ownQuote(q)) { words += 1; } }
  };
  const from = Math.max(0, n - 400);
  for (let i = from; i < n; i++) { count(i); }
  if (opts.lens) {
    for (let i = Math.max(0, opts.lens.start); i < Math.min(from, opts.lens.end, n); i++) { count(i); }
  }
  return [page.j, s.id, n, changes, words, index.now - opts.T < 86400000 ? 1 : 0].join("|");
}

/* Right pane: the system map at T ------------------------------------------------------- */

const DIRS = { N: [0, -1], S: [0, 1], E: [1, 0], W: [-1, 0], NE: [1, -1], NW: [-1, -1], SE: [1, 1], SW: [-1, 1] };
/* Slots: leg 1 (direction, length in k), leg 2 (direction, length in k, or an absolute end), seal side. */
const SLOTS = [
  { d1: "NW", l1: 54, d2: "W", endX: 48, seal: "left" },
  { d1: "NW", l1: 46, d2: "N", endY: 64, seal: "top", offset: [6, -6] },
  { d1: "NE", l1: 54, d2: "E", endX: -44, seal: "right" },
  { d1: "E", l1: 90, d2: "SE", l2: 30, seal: "right" },
  { d1: "S", l1: 100, d2: null, seal: "bottom" },
  { d1: "SW", l1: 58, d2: "W", l2: 56, seal: "left" },
  { d1: "SE", l1: 40, d2: "S", l2: 50, seal: "bottom" },
];

export function armWidth(n) { return half(clamp(1.5 + 0.6 * Math.sqrt(n), 2.5, 6)); }

/* The arms in their slots at T. The selected subject is the hub. With the user, the arms are the
   subjects by final rank. With a subject, they are its partners by final shared count (the user
   first on a tie): slot 0 the strongest (the named arm), slot 1 the next (the corridor). The
   user is never a faded arm of a subject's map: when it ranks third or lower it takes slot 1 and
   the rest move down one. Final counts keep every slot while time moves. */
function armOrder(index, sid) {
  if (sid === index.userId) { return index.ranked.slice(0, BUDGET.arms); }
  const ids = index.finalPartners(sid).map((p) => p.id);
  const u = ids.indexOf(index.userId);
  if (u >= 2) { ids.splice(u, 1); ids.splice(1, 0, index.userId); }
  return ids.slice(0, BUDGET.arms).map((id) => index.byId.get(id)).filter(Boolean);
}

/* An arm's memories: with the user at the hub, the subject's own; with a subject at the hub, the
   hub's memories that are also about the arm's subject. */
function armSource(index, sid, s) {
  return sid === index.userId ? s : index.shared(sid, s.id);
}

/* The cheap key of the right pane at T (each arm's count, the selected arm's changes and own
   words, and on a subject's map the hub's own count): the view plans the system map again only
   when it changes. */
export function systemKey(index, opts, env) {
  const sid = index.byId.has(opts.subjectId) ? opts.subjectId : index.userId;
  const order = armOrder(index, sid);
  const counts = order.map((s) => (s ? upper(armSource(index, sid, s).told, opts.T) : 0));
  let changes = 0;
  let words = 0;
  const hub = index.byId.get(sid);
  const n = upper(hub.told, opts.T);
  // the memories the named leg reads: the hub's own, or on a subject's map the slot-0 arm's (the
  // hub's memories about its strongest partner), newest 400 of them as planSystem takes them
  const s = sid === index.userId || !order[0] ? hub : armSource(index, sid, order[0]);
  const ns = s === hub ? n : upper(s.told, opts.T);
  for (let i = Math.max(0, ns - 400); i < ns; i++) {
    const m = s.ms[i];
    for (let k = 1; k < m.status_history.length; k++) { if (m.status_history[k].from_ms <= opts.T) { changes += 1; } }
    for (const q of m.quotes) { if (q.said_at_ms !== null && q.said_at_ms <= opts.T && env.ownQuote(q)) { words += 1; } }
  }
  if (!index.firsts) { index.firsts = index.ranked.map((r) => r.first).sort((a, b) => a - b); }
  // with a subject at the hub, its partners not drawn (the others count) and the hub's empty state
  // follow its own count
  const present = sid === index.userId ? upper(index.firsts, opts.T) : n;
  return [sid, counts.join(","), changes, words, present, opts.selectedId || "", opts.size.w, opts.size.h, opts.phone ? 1 : 0, (opts.lensIds || []).join(",")].join("|");
}

/* The plan of the right pane. opts: {subjectId, T, selectedId, size {w, h}, phone, lensIds (the memories
   the line's magnifier names: with the user at the hub, the map names others)}. */
export function planSystem(index, opts, env) {
  const { T } = opts;
  const W = opts.size.w;
  const H = opts.size.h;
  const k = Math.min(W / 324, H / 344);
  const cx = half(0.5 * W);
  const cy = half(0.56 * H);
  const sid = index.byId.has(opts.subjectId) ? opts.subjectId : index.userId;
  const userSubject = sid === index.userId;
  const budget = opts.phone ? BUDGET.phone : BUDGET.desktop;
  const short = Boolean(opts.phone);
  // a narrow pane (a tablet): the corridor shorter and the selected arm's leg 2 longer, so it has
  // room to name a station
  const narrow = !opts.phone && W < 420;
  const order = armOrder(index, sid);
  // Reserve the arms' original hues first. Only a repeated faded hue needs a replacement.
  const taken = new Set(order.map((s) => s.colour.line));
  const fadedColours = new Set();
  const arms = [];
  let newestRetract = null;
  order.forEach((s, slot) => {
    if (!s) { return; }
    const faded = !userSubject && slot >= 2;
    let colour = s.colour;
    if (faded) {
      if (fadedColours.has(colour.line)) {
        colour = [...TAIL_COLOURS, ...RANK_COLOURS].find((c) => !taken.has(c.line));
        taken.add(colour.line);
      }
      fadedColours.add(colour.line);
    }
    const src = armSource(index, sid, s);
    const n = upper(src.told, T);
    if (n === 0) { return; }
    const def = SLOTS[slot];
    const off = def.offset || [0, 0];
    const p0 = [cx + off[0], cy + off[1]];
    const d1 = DIRS[def.d1];
    const kl = slot <= 1 ? Math.min(k, opts.phone ? 1 : narrow ? 0.6 : 1.15) : k; // the corridor stays short, so the selected arm keeps a long leg 2
    const p1 = [p0[0] + d1[0] * def.l1 * kl, p0[1] + d1[1] * def.l1 * kl];
    let p2 = null;
    if (def.d2) {
      const d2 = DIRS[def.d2];
      let len = def.l2 ? def.l2 * k : 0;
      if (def.endX !== undefined) { len = Math.abs((def.endX < 0 ? W + def.endX : opts.phone ? def.endX - 12 : narrow ? def.endX - 18 : def.endX) - p1[0]); }
      if (def.endY !== undefined) { len = Math.abs(def.endY - p1[1]); }
      p2 = [p1[0] + d2[0] * len, p1[1] + d2[1] * len];
    }
    const pts = [p0, p1, p2].filter(Boolean).map(([x, y]) => [half(x), half(y)]);
    const end = pts[pts.length - 1];
    const last = pts[pts.length - 2];
    const dir = [Math.sign(end[0] - last[0]), Math.sign(end[1] - last[1])];
    const newest = src.ms[n - 1];
    const retracted = newest.relation === "retract";
    if (retracted && (!newestRetract || newest.created_at_ms > newestRetract.t)) { newestRetract = { t: newest.created_at_ms, id: s.id }; }
    const text = index.seals.get(s.id) || "#";
    const sw = Math.max(22, Math.ceil(env.measure(text, 12)) + 8);
    let seal;
    if (retracted) {
      const len = Math.hypot(dir[0], dir[1]) || 1;
      const u = [dir[0] / len, dir[1] / len];
      let perp = [u[1], -u[0]];
      if (perp[1] > 0 || (perp[1] === 0 && perp[0] < 0)) { perp = [-perp[0], -perp[1]]; }
      const c = [end[0] - u[0] * (sw / 2 + 14) + perp[0] * 14, end[1] - u[1] * (sw / 2 + 14) + perp[1] * 14];
      seal = { x: half(c[0] - sw / 2), y: half(c[1] - 8) };
    } else {
      seal = {
        left: { x: end[0] - 2 - sw, y: end[1] - 8 }, right: { x: end[0] + 2, y: end[1] - 8 },
        top: { x: end[0] - sw / 2, y: end[1] - 2 - 16 }, bottom: { x: end[0] - sw / 2, y: end[1] + 2 },
      }[def.seal];
      seal = { x: half(clamp(seal.x, 4, W - 4 - sw)), y: half(seal.y) };
    }
    const stop = retracted ? (() => {
      const len = Math.hypot(dir[0], dir[1]) || 1;
      const px = -dir[1] / len * 7;
      const py = dir[0] / len * 7;
      return { x1: half(end[0] + px), y1: half(end[1] + py), x2: half(end[0] - px), y2: half(end[1] - py) };
    })() : null;
    arms.push({
      id: s.id, slot, n, colour, width: armWidth(n), points: pts, end, dir,
      faded, selected: !userSubject && slot === 0,
      seal: { ...seal, w: sw, h: 16, text, ramp: colour.ramp }, stop, retractWord: null,
    });
  });
  if (newestRetract) {
    const arm = arms.find((a) => a.id === newestRetract.id);
    arm.retractWord = { x: half(arm.end[0] + (arm.dir[0] >= 0 ? 8 : -8)), y: half(arm.end[1] + (arm.dir[1] >= 0 ? 18 : -10)), anchor: arm.dir[0] >= 0 ? "start" : "end" };
  }

  // names on the system map: 12 px, at most 2 lines within 190 px, clear of every arm, seal and
  // other name. A station whose name would be cut is not named: the map names fewer instead
  const PX = 12;
  const LH = 15;
  const plateMax = Math.min(190, Math.max(80, W - 16));
  const segs = [];
  for (const a of arms) { for (let i = 1; i < a.points.length; i++) { segs.push([a.points[i - 1], a.points[i], a.width / 2 + 3]); } }
  let obstacles = arms.map((a) => ({ x: a.seal.x, y: a.seal.y, w: a.seal.w, h: a.seal.h }));
  const forgottenSlot = { x: W - 16, y: H - 16 };
  obstacles.push({ x: 0, y: 0, w: W, h: 50 }, { x: cx - 26, y: cy - 26, w: 52, h: 52 });
  obstacles.push(forgottenReserve(forgottenSlot, env)); // no name lands under the forgotten chip
  const clearOf = (obs) => (b) => b.x >= 8 && b.x + b.w <= W - 8 && b.y >= 50 && b.y + b.h <= H - 8
    && !obs.some((o) => overlaps(b, o, 6, 2)) && !segs.some(([p, q, pad]) => segHitsBox(p, q, b, pad));

  // the corridor: the selected arm and its top partner leave the hub side by side
  const sel = arms.find((a) => a.slot === 0 && a.selected);
  const mate = arms.find((a) => a.slot === 1 && !userSubject);
  let corridor = null;
  let corridorBox = null;
  if (sel && mate) {
    const shared = latestShared(armSource(index, sid, index.byId.get(sel.id)), index, mate.id, T);
    if (shared) {
      // 0.4 along the shared leg, as in the sketch; on a short leg (a tablet, a phone) further out,
      // so the hub's selection ring never covers it (35 px from the hub, as on a laptop)
      const leg = Math.hypot(sel.points[1][0] - sel.points[0][0], sel.points[1][1] - sel.points[0][1]);
      const f = clamp(35 / leg, 0.4, 0.8);
      const ccx = half(sel.points[0][0] + (sel.points[1][0] - sel.points[0][0]) * f + 3);
      const ccy = half(sel.points[0][1] + (sel.points[1][1] - sel.points[0][1]) * f - 3);
      const textEnd = half(ccx - 10);
      const base = half(ccy + 24);
      const room = Math.min(plateMax, textEnd - 8); // the plate never leaves the pane
      const seals = sealRow(index.anchors(shared), index, sid, env);
      corridor = { id: shared.id, x: ccx, y: ccy, w: 24, h: 11, angle: -45, plate: null };
      // its name in 2 lines, a third when it is clear of the arms; a name that would still be
      // cut is left out (the capsule and the card say it)
      for (let n = 2; n <= 3 && room >= 48 && seals.w <= textEnd - 8; n++) {
        const body = wrap(shared.statement, room, n, env, PX);
        const last = base + (body.lines.length - 1) * LH;
        const bw = Math.max(body.w, seals.w);
        const box = { x: textEnd - bw, y: base - 13, w: bw, h: last - base + 36 };
        if (body.cut || (n > 2 && !clearOf(obstacles)(box))) { continue; }
        corridor.plate = { lines: body.lines, lh: LH, x: textEnd, y: base, anchor: "end", w: bw, cut: false,
          seals: seals.items.map((it) => ({ ...it, x: half(textEnd - seals.w + it.x), y: half(last + 6) })),
          more: seals.more ? { n: seals.more.n, x: half(textEnd - seals.w + seals.more.x), y: half(last + 17) } : null };
        // (on a narrow pane the leg is named first: this name gives way to it, see below)
        if (narrow) { corridorBox = box; } else { obstacles.push(box); }
        break;
      }
    }
  }
  const mateBand = mate ? { x: mate.end[0] - 4, y: mate.end[1], w: 8, h: Math.max(0, mate.points[1][1] - mate.end[1]) } : null;
  if (mateBand) { obstacles.push(mateBand); }
  const mateX = mateBand ? mateBand.x : W;

  // a named station on a leg at (x, y): its plate over or under a level leg, beside an upright one
  const stationItem = (m, x, y) => {
    const anchors = index.anchors(m);
    const glyph = glyphOf(m, T, anchors.length, env);
    return {
      kind: "station", id: m.id, ids: [m.id], x, y, glyph, amber: Math.min(BUDGET.amber, ownBy(m, T, env)),
      assistant: assistantOnly(m, env), anchors, from: m.created_at_ms, to: m.created_at_ms,
    };
  };
  const nameOf = (m, room = plateMax) => {
    const text = m.statement + (env.statusAt(m, T) === "possibly_outdated" && m.relation !== "retract" ? env.doubtMark : "");
    let out = wrap(text, room, 2, env, PX);
    if (out.w > room) { out = wrap(text, 2 * room - out.w, 2, env, PX); } // a hanging mark stays inside
    return out;
  };
  const placePlate = (item, text, level, obs) => {
    const h = text.lines.length * LH + (item.amber ? 7 : 0);
    const w = Math.max(text.w, item.amber ? item.amber * 15 - 3 : 0);
    const { x, y } = item;
    // over (then under) a level leg, centred on its station, then slid along the leg (the name
    // always spans its station); beside an upright leg, level with its station, then slid along it
    const shifts = [0, -20, 20, -40, 40, -60, 60, -80, 80];
    const cands = [];
    if (level) {
      for (const dy of [y - 9 - h, y + 10]) {
        for (const d of shifts) { cands.push({ x: clamp(x - w / 2 + d, Math.max(8, x - w + 12), Math.min(Math.min(W, mateX) - 8 - w, x - 12)), y: dy }); }
      }
    } else {
      for (const dx of [x + 10, x - 10 - w]) {
        for (const d of shifts) { cands.push({ x: dx, y: clamp(y - h / 2 + d / 2, y - h - 4, y + 4) }); }
      }
    }
    const box = cands.map((b) => ({ x: half(b.x), y: half(b.y), w, h })).find(clearOf(obs));
    if (!box) { return false; }
    item.plate = { lines: text.lines, lh: LH, box, baseline: half(box.y + 12), amberY: half(box.y + text.lines.length * LH + 2) };
    obs.push(box);
    return true;
  };

  // the selected arm's leg 2: its best stations whose names fit (2, 1 on a phone), newest nearest
  // the bend, then one fold for every other station at the far end (one station alone is a plain
  // stop, never a fold); when a name finds no room the leg names one fewer
  const items = [];
  if (sel && sel.points.length === 3) {
    const s = armSource(index, sid, index.byId.get(sel.id));
    const n = upper(s.told, T);
    const ctx = { lanes: null, anchors: index.anchors };
    const from = Math.max(0, n - 400); // the newest 400 compete for a name
    const pool = s.ms.slice(from, n).map((m) => ({ m, id: m.id, score: score(m, T, ctx, env) }));
    const ranked = pool.sort((a, b) => (b.id === opts.selectedId) - (a.id === opts.selectedId) || b.score - a.score || byTie(a.m, b.m));
    // a name over the leg stays left of the top partner's arm (the leg runs left from the hub)
    const legRoom = Math.max(48, Math.min(plateMax, Math.min(W, mateX) - 16));
    const gapStop = narrow ? 24 : 30; // the leg's room for each named stop
    const fitting = [];
    for (const p of ranked.slice(0, 60)) {
      if (fitting.length >= budget.armPlates) { break; }
      const text = nameOf(p.m, legRoom);
      if (!text.cut) { fitting.push({ m: p.m, text }); }
    }
    const [bx, by] = sel.points[1];
    const ex = sel.points[2][0];
    const dirX = Math.sign(ex - bx) || -1;
    const usable = Math.abs(bx - ex) - 24;
    const foldW = (count, sh) => Math.ceil(env.measure(env.foldText(count, sh), 12)) + 12;
    for (let count = fitting.length; count >= 0; count--) {
      const named = fitting.slice(0, count).sort((a, b) => b.m.created_at_ms - a.m.created_at_ms);
      const rest = n - count;
      let sh = short;
      let fw = rest > 1 ? foldW(rest, sh) : rest === 1 ? 12 : 0;
      if (count * gapStop + fw > usable && rest > 1 && !sh) { sh = true; fw = foldW(rest, sh); }
      if (count > 0 && count * gapStop + fw > usable) { continue; }
      const slots = count + (rest > 0 ? 1 : 0);
      const step = slots ? usable / slots : usable;
      const obs = obstacles.slice();
      const out = [];
      let ok = true;
      for (let i = 0; i < named.length && ok; i++) {
        const item = stationItem(named[i].m, half(bx + dirX * (12 + step * (i + 0.5))), by);
        ok = placePlate(item, named[i].text, true, obs);
        out.push(item);
      }
      if (!ok) { continue; }
      const x = half(bx + dirX * (12 + step * (count + 0.5)));
      const rem = rest > 0 ? s.ms.slice(0, n).filter((m) => !named.some((p) => p.m === m)) : [];
      if (rest === 1) {
        out.push(stationItem(rem[0], x, by));
      } else if (rest > 1) {
        const w = foldW(rest, sh);
        const cxF = half(dirX < 0 ? Math.max(x, 8 + w / 2) : Math.min(x, W - 8 - w / 2));
        out.push({ kind: "fold", ids: rem.map((m) => m.id), n: rest, text: env.foldText(rest, sh), x: cxF, y: by, w, h: 14, from: s.told[0], to: s.told[n - 1] });
      }
      items.push(...out);
      obstacles = obs;
      break;
    }
  }

  // with the user at the hub: the newest station of the top arms (2, 1 on a phone), named on its
  // leg 2 (every memory of a subject is shared with the user); an arm whose name finds no room
  // passes the name on to the next of the top four
  if (userSubject) {
    const shown = new Set(opts.lensIds || []);
    let named = 0;
    for (const arm of arms.filter((a) => a.slot < 4 && a.points.length === 3)) {
      if (named >= budget.armPlates) { break; }
      const s = index.byId.get(arm.id);
      let pick = null;
      for (let i = arm.n - 1; i >= Math.max(0, arm.n - 6) && !pick; i--) {
        if (shown.has(s.ms[i].id)) { continue; } // named in the line's magnifier already
        const text = nameOf(s.ms[i]);
        if (!text.cut) { pick = { m: s.ms[i], text }; }
      }
      if (!pick) { continue; }
      const [p1, p2] = [arm.points[1], arm.points[2]];
      const item = stationItem(pick.m, half((p1[0] + p2[0]) / 2), half((p1[1] + p2[1]) / 2));
      if (placePlate(item, pick.text, p1[1] === p2[1], obstacles)) { item.arm = arm.id; item.colour = arm.colour.line; items.push(item); named += 1; }
    }
  }

  // a narrow pane: the corridor's name only where the leg's names leave it room
  if (corridorBox) {
    if (items.some((i) => i.plate && overlaps(i.plate.box, corridorBox, 6, 2))) { corridor.plate = null; } else { obstacles.push(corridorBox); }
  }
  const drawn = new Set(arms.map((a) => a.id));
  // the subjects present by T: with a subject at the hub, its partners by T
  const present = userSubject ? index.ranked.filter((s) => s.told.length && s.told[0] <= T)
    : index.partners(sid, T).map((p) => index.byId.get(p.id));
  const others = present.filter((s) => !drawn.has(s.id)).length;
  // the hub: the selected subject (the user, or a subject by its seal in its line colour); before
  // the subject's first memory it stands alone
  const hubSubject = index.byId.get(sid);
  const hub = {
    // a subject's hub keeps a wider gap to the amber ring, so a warm line colour (coral, orange)
    // does not merge with the ring into one thick band; the user's teal hub keeps its sketch ring
    x: cx, y: cy, r: 18, ring: true, ringR: userSubject ? 23 : 25, id: sid, text: index.seals.get(sid) || "#", colour: hubSubject.colour.line,
    notYet: !userSubject && upper(hubSubject.told, T) === 0,
  };
  return {
    W, H, k, subjectId: sid, T, hub, arms, corridor, items,
    others: others > 0 ? { n: others } : null,
    forgottenSlot,
    noSubjects: present.length === 0,
    key: [sid, arms.map((a) => `${a.id}:${a.n}:${a.stop ? 1 : 0}`).join(","), corridor ? corridor.id : "", items.map((i) => i.kind + (i.ids || []).length).join(","), opts.selectedId || "", hub.notYet ? "not-yet" : present.length === 0 ? "none" : ""].join("|"),
  };
}

/* The newest memory by T of an arm's memories (s: {ms, told}) that is also about b. */
function latestShared(s, index, b, T) {
  for (let i = upper(s.told, T) - 1; i >= 0; i--) {
    if (index.anchors(s.ms[i]).includes(b)) { return s.ms[i]; }
  }
  return null;
}

/* The now line's x in a plan's axis at T (the cheap path moves it while time plays). */
export function nowX(map, T) {
  if (map.paged) {
    // a following lens whose page is filling: from the newest station told toward the next
    // column by the time to the next station (stopping short of that column until its station is
    // told); once the page is full, on right of the lens as for any lens
    const pg = map.paged;
    const j = Math.min(upper(pg.times, T) - 1, pg.k - 1);
    if (j < 0) { return half(pg.c0); }
    if (j + 1 < pg.k) {
      const here = pg.c0 + j * map.colW;
      const next = pg.times[j + 1];
      const f = next > pg.times[j] ? clamp((T - pg.times[j]) / (next - pg.times[j]), 0, 1) : 1;
      return half(here + f * (map.colW - 14));
    }
  }
  const p = map.R1 > map.tb ? (T - map.tb) / (map.R1 - map.tb) : 1;
  return half(clamp(map.rightStart + p * (map.x1 - map.rightStart), Math.min(map.x1, map.rightStart + map.needRight), map.x1));
}

/* The system map's forgotten chip: how many memories forgets removed, and nothing else (no time,
   subject or text). Right- and bottom-aligned at a system plan's forgottenSlot; the same at every
   T, subject, lens and tab, and never part of a plan key. Null when there is nothing to show:
   0, or a graph without the count (an older service). planSystem keeps the corner free of names
   (forgottenReserve). */
export function forgottenChip(n, slot, env) {
  if (!Number.isSafeInteger(n) || n <= 0) { return null; }
  const text = env.forgottenText(n);
  const w = Math.ceil(env.measure(text, 12)) + 16;
  const h = 20;
  return { n, text, x: half(slot.x - w), y: half(slot.y - h), w, h };
}

/* The widest count the reserved corner fits: a chip of up to five digits. */
const FORGOTTEN_WIDEST = 99999;

/* The corner of a system plan kept free of names for the forgotten chip, whatever the count (it
   is reserved also when nothing is shown), so the plan never depends on the count. */
function forgottenReserve(slot, env) {
  const { x, y, w, h } = forgottenChip(FORGOTTEN_WIDEST, slot, env);
  return { x, y, w, h };
}

/* The route strip above the line pane, like the strip map over a train's doors: the subject's
   stations evenly spaced in their order (not by date), the magnifier's stations boxed, and the
   now tick after the newest. A dot under a station marks a drawn lane it meets, unless that lane
   meets most of the window's stations (then the dots would only repeat one colour). It shows a
   window of S stations; windows step by half a window and are counted from the stations told
   when time last stood still (the plan's lens.rest), so at rest the newest station takes the last
   slot, a station keeps its slot while time moves, a new one takes the next slot at the now end,
   and the window steps half a window at a time. The window always shows half a window of told
   stations or more, and the magnifier's. Null when the pane has no room for it (plan.strip
   false) or the line has no station yet. */
export function planStrip(index, plan, env) {
  if (!plan || plan.empty || !plan.strip) { return null; }
  const s = index.byId.get(plan.subjectId);
  const nBy = plan.lens.total;
  const rest = Number.isFinite(plan.lens.rest) ? plan.lens.rest : s.told.length;
  const y = plan.top - LINE.strip - 18;
  const pitch = plan.phone ? 24 : 28;
  const lanes = plan.lines.filter((l) => l.role !== "trunk");
  // the folds say what the line's folds say ("⋯70 stops", or "⋯70" where the plot is short of room)
  const foldText = (n) => env.foldText(n, plan.shortFolds);
  const foldW = Math.max(40, Math.ceil(env.measure(foldText(s.told.length), 11)) + 16);
  const xa = plan.x0;
  const xb = plan.x1 - 16;
  const S = Math.max(5, Math.floor((xb - xa - 2 * foldW) / pitch));
  const lensEnd = plan.lens.end;
  let w0 = 0;
  if (nBy > S) {
    const step = Math.ceil(S / 2);
    const first = rest - S; // (a window start: the one that ends at the rest count)
    // the first window that holds the newest station told (the fewest empty slots after it); a
    // lens moved further back takes the last window that starts at or before it
    w0 = first + step * Math.ceil((nBy - S - first) / step);
    if (w0 > plan.lens.start) { w0 = first + step * Math.floor((plan.lens.start - first) / step); }
    while (w0 + S < Math.min(nBy, lensEnd)) { w0 += step; }
    w0 = Math.max(0, w0);
  }
  const sx = (i) => half(xa + foldW + (i - w0 + 0.5) * pitch);
  const items = [];
  const shown = [];
  for (let i = w0; i < Math.min(nBy, w0 + S); i++) {
    const m = s.ms[i];
    const anchors = index.anchors(m);
    shown.push(anchors);
    items.push({
      i, id: m.id, x: sx(i), glyph: glyphOf(m, plan.T, anchors.length, env), pips: [], inLens: i >= plan.lens.start && i < lensEnd,
      lines: anchors.filter((a) => a !== plan.subjectId),
    });
  }
  // (a lane that meets more than 60% of the window's stations gets no dots)
  const dotted = lanes.filter((l) => shown.filter((a) => a.includes(l.id)).length <= 0.6 * shown.length);
  items.forEach((it, j) => {
    it.pips = dotted.filter((l) => shown[j].includes(l.id)).map((l) => ({ id: l.id, colour: l.colour.line }));
  });
  // a fold steps the magnifier into its stretch: to the station just before the window, or just after it
  const folds = [];
  if (w0 > 0) { folds.push({ side: -1, n: w0, cx: half(xa + foldW / 2), text: foldText(w0), target: w0 - 1 }); }
  if (w0 + S < nBy) {
    const n = nBy - w0 - S;
    folds.push({ side: 1, n, cx: half(xa + foldW + S * pitch + foldW / 2), text: foldText(n), target: w0 + S });
  }
  const last = items.length ? items[items.length - 1] : null;
  const showsNow = nBy <= w0 + S;
  const endX = showsNow ? half((last ? last.x : sx(w0)) + pitch * 0.55) : folds[folds.length - 1].cx;
  const startX = w0 > 0 ? folds[0].cx : (items.length ? items[0].x : sx(w0));
  const ls = Math.max(plan.lens.start, w0);
  const le = Math.min(lensEnd, w0 + S);
  const lensBox = le > ls ? { x: half(sx(ls) - pitch / 2 + 2), w: half((le - ls) * pitch - 4) } : null;
  return { y, pitch, items, folds, startX, endX, showsNow, lensBox, w0, S, total: nBy };
}
