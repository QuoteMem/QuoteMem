/* The real skin's card decks, as plain data (no drawing, no three.js).

   One deck per tie: the memories shared by exactly two subjects ("pair"), by three or more
   ("group"), or about one subject alone ("self"). A deck holds its memories newest first; the
   card in front is the one shown. Flipping moves through them one by one toward the oldest and
   back, never past either end. Only memories the page's forget-respecting reads returned reach
   here; a memory without a live state (not yet told at the moment, hidden, or any status but
   current, possibly outdated and past) never becomes a card.

   buildDecks(list, isPresent, userK) → decks · cardState(mm) · reindex(oldIds, oldIndex, newIds)
   flipTo(index, steps, count) · wheelSteps(acc, deltaY, deltaMode) → {steps, acc}
   position(index, count) → "13 / 15" (1 = the oldest) · declutter(decks, full) → Set of the keys shown as cards
   autoPace / autoStart / autoStep: the slow turning through a deck in time order (below)
   wrapText(measure, text, width, max) → lines: a card's text, broken between words (below)
   deal / stackOrder: the deck as a stack; cardFields(m, subjects): what a card says (below)
   stackSlot(i) / dealPose(e, behind): where the cards of a stack sit and move (below)
   scrollPlan(over): a long statement scrolling in its box (below) */

export const LIVE = Object.freeze(new Set(["current", "possibly_outdated", "past"]));

// a memory's look on a card: the user's own words, past, possibly outdated
export function cardState(mm) {
  const status = mm && mm.st ? mm.st.status : "";
  return { own: Boolean(mm && mm.own), past: status === "past", outdated: status === "possibly_outdated" };
}

function newestFirst(a, b) {
  return b.m.created_at_ms - a.m.created_at_ms || (a.m.id < b.m.id ? -1 : a.m.id > b.m.id ? 1 : 0);
}

// the moment's memories → decks, strongest first. `list` holds {m, st, anchors, shared, own, off}.
export function buildDecks(list, isPresent, userK = -1, matches = null, selected = null) {
  const decks = new Map();
  for (const mm of list) {
    if (!mm || !mm.m || !mm.st || mm.off || mm.m.forgotten || !LIVE.has(mm.st.status)) { continue; }
    const ks = [...new Set(mm.anchors)].filter((k) => isPresent(k)).sort((a, b) => a - b);
    if (!ks.length || (mm.shared && ks.length < 2)) { continue; }
    const kind = ks.length === 1 ? "self" : ks.length === 2 ? "pair" : "group";
    const key = kind + ":" + ks.join("-");
    if (!decks.has(key)) { decks.set(key, { key, kind, ks, items: [], weight: 0, user: ks.includes(userK) }); }
    const d = decks.get(key);
    d.items.push(mm);
    d.weight += Number.isFinite(mm.st.value) ? mm.st.value : 0;
  }
  const out = [...decks.values()];
  for (const d of out) {
    // A shared stack may straddle a date boundary. Never turn back to an excluded card.
    const found = matches && d.items.filter(mm => matches.has(mm.m.id));
    d.match = Boolean(found?.length);
    if (d.match) { d.items = found; }
    d.items.sort(newestFirst);
    d.ids = d.items.map(mm => mm.m.id);
    d.priority = selected && d.ids.includes(selected) ? 2 : Number(d.match);
  }
  return out.sort((a, b) => b.priority - a.priority || b.weight - a.weight ||
    (a.key < b.key ? -1 : 1));
}

// after a rebuild, keep showing the memory that was in front (it may have moved: a newer one
// arrived); if it is gone, stay at the same depth, within the new deck
export function reindex(oldIds, oldIndex, newIds) {
  if (!newIds.length) { return 0; }
  const shown = oldIds && oldIndex >= 0 && oldIndex < oldIds.length ? oldIds[oldIndex] : null;
  if (oldIndex <= 0) { return 0; } // at the newest: stay at the newest (a new memory comes to the front)
  const at = shown === null ? -1 : newIds.indexOf(shown);
  return at >= 0 ? at : Math.min(Math.max(0, oldIndex), newIds.length - 1);
}

// `steps` forward (toward older, positive) or back (toward newer, negative), clamped to the deck
export function flipTo(index, steps, count) {
  if (count <= 0) { return 0; }
  return Math.min(count - 1, Math.max(0, index + steps));
}

// wheel deltas (a mouse notch, or a trackpad's many small ones) → whole flips; the rest carries on
const LINE = 33; const PAGE = 400; const STEP = 90;
export function wheelSteps(acc, deltaY, deltaMode = 0) {
  const px = deltaY * (deltaMode === 1 ? LINE : deltaMode === 2 ? PAGE : 1);
  // a reversal starts afresh; a mouse notch (about 100 px) is one flip, never two
  let total = Math.sign(acc) === -Math.sign(px) ? px : acc + px;
  let steps = 0;
  while (Math.abs(total) >= STEP && Math.abs(steps) < 3) { const s = Math.sign(total); steps += s; total -= s * STEP; }
  return { steps, acc: steps ? 0 : total };
}

// who takes a wheel event over the scene: "flip" (the deck under the pointer turns, and the page keeps
// the event) or "zoom" (the camera's controls get it). Only a shown card turns, never a far deck's tab;
// a wheel that zoomed within ZOOM_LATCH_MS keeps zooming when a card slides under the pointer; at the
// farthest zoom a wheel down still goes out (the way past the limit); and a deck that cannot turn
// that way (its end) lets the wheel zoom on
export const ZOOM_LATCH_MS = 300;
export function wheelRoute({ card = false, count = 0, canFlip = true, now = 0, zoomedAt = -Infinity, atLimit = false, deltaY = 0 } = {}) {
  if (!card || count < 2 || !canFlip) { return "zoom"; }
  if (now - zoomedAt < ZOOM_LATCH_MS) { return "zoom"; }
  if (atLimit && deltaY > 0) { return "zoom"; }
  return "flip";
}

// a card's place in its deck in time order (1 = the oldest); indexes count newest first
export function position(index, count) { return `${Math.max(1, count - index)} / ${count}`; }

// which decks show their front card: the ones that must (hovered, selected, talking, a new card),
// then the nearest (by `rank` when given: a distance that favours decks with more memories),
// up to `full` in all; every other deck is a small tab with its count. Each
// deck carries {key, must, dist, px, user} (its camera distance and its card's width in pixels). When
// nothing would show a card, the best deck at least `floorPx` wide shows one, the user's first, so a
// view never opens on tabs alone (far off, under the floor, every deck stays a tab).
export function declutter(decks, full, minPx = 70, floorPx = minPx) {
  const shown = new Set();
  const must = decks.filter((d) => d.must);
  must.forEach((d) => shown.add(d.key));
  const near = (d) => (d.rank === undefined ? d.dist : d.rank);
  const rest = decks.filter((d) => !d.must && d.visible !== false && d.px >= minPx).sort((a, b) => near(a) - near(b));
  for (const d of rest) { if (shown.size >= Math.max(full, must.length)) { break; } shown.add(d.key); }
  if (!shown.size) {
    const one = decks.filter((d) => d.visible !== false && d.px >= floorPx).sort((a, b) => (b.user ? 1 : 0) - (a.user ? 1 : 0) || near(a) - near(b))[0];
    if (one) { shown.add(one.key); }
  }
  return shown;
}

// Screen rectangles use their top left corner. Lift the board above the
// first obstruction, then try beside the beam if the skyline runs out.
export function boardPlace(x, y, w, h, width, blocked) {
  const left = Math.max(4, Math.min(width - w - 4, x - w / 2));
  for (const dx of [0, w * 0.6, -w * 0.6, w, -w]) {
    const box = { x: left + dx, y: y - h / 2, w, h };
    if (box.x < 4 || box.x + w > width - 4) { continue; }
    while (box.y >= 4) {
      const hit = blocked.find((b) => touches(box, b));
      if (!hit) { return box; }
      box.y = hit.y - h - 7;
    }
  }
  return null;
}

export function touches(a, b) {
  return a.x < b.x + b.w + 4 && a.x + a.w + 4 > b.x && a.y < b.y + b.h + 4 && a.y + a.h + 4 > b.y;
}

/* Auto-advance: each deck slowly shows its memories in time order, oldest to newest, one card every
   few seconds, holds the newest a little longer, then starts again from the oldest. Its pace and
   its starting place come from the deck's key, so neighbours never turn together, and at most
   MAX_TURNING decks start a turn at once. It waits while the user handles the deck (and RESUME_S
   after), while the page is hidden and while the deck is only a tab or off screen; under reduced
   motion it never turns, and the newest stays in front. A card whose text is still scrolling
   (ctx.reading) is not turned until it has been read: the dwell runs alongside the scroll.

   autoPace(key) → {dwell, hold, start} · autoStart(count, pace, reduced) → {index, left}
   autoStep(index, left, dt, count, pace, ctx) → {index, left, turned}; indexes count newest first. */
export const RESUME_S = 8;
export const MAX_TURNING = 2;

function unit(str, salt) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return (h >>> 0) / 4294967296;
}

export function autoPace(key) {
  const dwell = 4.2 + 1.6 * unit(key, 11);
  return { dwell, hold: dwell * 2, start: unit(key, 23) };
}

// where a deck starts: a stable place in its cycle (the newest under reduced motion)
export function autoStart(count, pace, reduced = false) {
  if (count < 2 || reduced) { return { index: 0, left: pace.hold }; }
  const steps = (count - 1) * pace.dwell;
  const at = pace.start * (steps + pace.hold);
  if (at >= steps) { return { index: 0, left: steps + pace.hold - at }; }
  const k = Math.floor(at / pace.dwell);
  return { index: count - 1 - k, left: pace.dwell - (at - k * pace.dwell) };
}

// `dt` seconds on: `idle` is the time since the user last handled the deck, `held` a turn of its
// own (a new card arriving), `busy` the decks turning now, `active` whether its card is read
export function autoStep(index, left, dt, count, pace, ctx = {}) {
  const { reduced = false, hidden = false, active = true, held = false, idle = Infinity, busy = 0, reading = false } = ctx;
  const dwellAt = (i) => (i === 0 ? pace.hold : pace.dwell);
  if (count < 2) { return { index: 0, left: pace.hold, turned: false }; }
  const at = Math.min(Math.max(0, index), count - 1);
  const handled = idle < RESUME_S;
  if (reduced) { return { index: handled ? at : 0, left: dwellAt(0), turned: false }; }
  if (handled || held) { return { index: at, left: dwellAt(at), turned: false }; }
  if (hidden || !active) { return { index: at, left, turned: false }; }
  const rest = left - dt;
  if (rest > 0) { return { index: at, left: rest, turned: false }; }
  if (reading) { return { index: at, left: 0, turned: false }; } // a long card still scrolling: turn once it has been read
  if (busy >= MAX_TURNING) { return { index: at, left: 0.25 + 0.3 * pace.start, turned: false }; } // a moment later
  const next = deal(at, count, 1);
  return { index: next, left: dwellAt(next), turned: true };
}

/* A card's text in lines of at most `width` (measured by `measure`): Latin words stay whole, CJK
   text breaks between characters, closing punctuation never starts a line, a word wider than a
   line breaks by characters, and the last line ends with "…" when the text runs on. */
const CLOSING = /^[，。、！？；：”’）》」』,.!?;:)\]]$/;
export function wrapText(measure, text, width, max) {
  const units = text.match(/[　-鿿＀-￯]|[^\s　-鿿＀-￯]+|\s+/g) || [];
  const lines = [];
  let line = "";
  const push = () => { lines.push(line.trim()); line = ""; };
  for (let u of units) {
    if (lines.length === max) { break; }
    if (/^\s+$/.test(u)) { if (line) { line += " "; } continue; }
    if (measure(line + u) <= width || !line.trim() || CLOSING.test(u)) {
      while (!line.trim() && measure(u) > width && u.length > 1) {
        let k = u.length - 1;
        while (k > 1 && measure(u.slice(0, k)) > width) { k -= 1; }
        line = u.slice(0, k); u = u.slice(k); push();
        if (lines.length === max) { break; }
      }
      if (lines.length < max) { line += u; }
      continue;
    }
    push();
    if (lines.length < max) { line = u; }
  }
  if (lines.length < max && line.trim()) { push(); }
  if (lines.length && lines.join("").replace(/\s/g, "").length < text.replace(/\s/g, "").length) {
    let last = lines[lines.length - 1];
    while (last.length > 1 && measure(last + "…") > width) { last = last.slice(0, -1); }
    lines[lines.length - 1] = last.replace(/[\s,，、]+$/, "") + "…";
  }
  return lines;
}

/* A deck is a stack. A deal sends the front card to the back and brings the next card, in time
   order, forward (after the newest comes the oldest); the reverse brings the back card to the
   front. deal(index, count, +1 | -1) → the new front's index. */
export function deal(index, count, dir) {
  if (count < 1) { return 0; }
  return (((index - dir) % count) + count) % count;
}

/* What a card says: the memory's statement as the main text, the first thing said by the shown
   moment `at` as a short quote under it (not when it only repeats the statement; words said later
   are not shown as said), its kind, and its subjects as chips (at most `maxChips`, the rest
   counted). `subjects` lists {id, name, hue, type}. saidBy(m, at) → the quotes said by then (an
   unknown time counts as said, as on the Cosmos card). */
const squash = (s) => s.toLowerCase().replace(/[\s“”"'‘’.,，。!?！？…]/g, "");
export function saidBy(m, at = Infinity) {
  return (Array.isArray(m.quotes) ? m.quotes : []).filter((q) => q && (q.said_at_ms === null || q.said_at_ms === undefined || q.said_at_ms <= at));
}
export function cardFields(m, subjects, maxChips = 3, at = Infinity) {
  const statement = (m.statement || "").trim();
  let quote = "";
  for (const one of saidBy(m, at)) {
    const text = one && (one.text || (Array.isArray(one.parts) ? one.parts.map((p) => p.text).join(" … ") : ""));
    if (text && text.trim()) { quote = text.trim(); break; }
  }
  const main = statement || quote;
  if (!statement || squash(quote) === squash(statement)) { quote = ""; }
  return {
    kind: m.kind === "event" ? "event" : "state",
    main, quote,
    chips: subjects.slice(0, maxChips),
    more: Math.max(0, subjects.length - maxChips),
  };
}

/* The stack's places, front first, in card widths (a card is 1 wide): each card behind sits a
   little up, to the right and back. A deal is a small move inside the card's own footprint: the
   front card lifts a touch and slides back to the last place, fading, while the next card steps
   forward from the second place. dealPose(e, behind) → {mover, under} at e (0..1) of a deal, each
   {x, y, z, s, a}; the mover's `top` says whether it is still in front. Going back is the same
   path run backwards. */
export function stackSlot(i) { return { x: 0.03 * i, y: 0.036 * i, z: -0.004 * i, s: 1 - 0.035 * i }; }
export function dealPose(e, behind) {
  const at = (p, q, u) => ({ x: p.x + (q.x - p.x) * u, y: p.y + (q.y - p.y) * u, z: p.z + (q.z - p.z) * u, s: p.s + (q.s - p.s) * u });
  const lift = Math.sin(Math.PI * e);
  const mover = at(stackSlot(0), stackSlot(Math.max(1, behind)), e);
  mover.y += 0.05 * lift; mover.z += 0.02 * lift; mover.s *= 1 + 0.02 * lift;
  // the mover stays clear while in front and fades once behind; the next card brightens late, so
  // the two texts barely overlap
  const ma = e < 0.5 ? 1 - 0.5 * e : 0.75 * (2 - 2 * e) ** 1.6;
  const k = Math.min(1, Math.max(0, (e - 0.4) / 0.6));
  const ua = 0.12 + 0.88 * k * k * (3 - 2 * k);
  return { mover: { ...mover, a: ma, top: e < 0.5 }, under: { ...at(stackSlot(1), stackSlot(0), e), a: ua } };
}

/* A teleprompter for a statement longer than its box: it holds at the start, scrolls up at a calm
   reading pace, holds at the end, then fades out and comes back in at the start, and so on.
   scrollPlan(over) for `over` lines more than the box holds → {done, total, at(t)}: at(t) →
   {y: lines scrolled, a: alpha, done: whether the whole text has been shown and rested on}. */
export const SCROLL = Object.freeze({ hold0: 1.2, pace: 0.5, hold1: 1.6, fade: 0.45 });
export function scrollPlan(over, s = SCROLL) {
  const n = Math.max(0, over);
  const run = n / s.pace;
  const done = s.hold0 + run + s.hold1;
  const total = n > 0 ? done + 2 * s.fade : 0;
  function at(t) {
    if (n <= 0) { return { y: 0, a: 1, done: true }; }
    const u = ((t % total) + total) % total;
    const read = t >= done;
    if (u < s.hold0) { return { y: 0, a: 1, done: read }; }
    if (u < s.hold0 + run) { const p = (u - s.hold0) / run; return { y: n * p * p * (3 - 2 * p), a: 1, done: read }; }
    if (u < done) { return { y: n, a: 1, done: read }; }
    if (u < done + s.fade) { return { y: n, a: 1 - (u - done) / s.fade, done: read }; }
    return { y: 0, a: (u - done - s.fade) / s.fade, done: read };
  }
  return { done, total, at };
}
