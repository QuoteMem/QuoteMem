/* QuoteMem memory universe: "said together".

   One message can form several memories: the extraction keeps every statement atomic, so a forget
   can take one back alone ("I studied in Nanjing, now I study in Shanghai" is two memories). When
   one memory is selected, this module asks the console's neighbourhood read once for that
   selection (data.js: readNeighbourhood) and keeps the other memories its message formed
   (same_message) that this page's graph holds, in the message's order. Then
   - the card names them in one line ("2 more memories from the same message", card.js); a click
     moves the selection on to the next one, round the message (next());
   - every view that draws the selection lends a point per memory (view.memoryPoint(id, near),
     page px; null when it is not drawn at the shown time), and one overlay above the picture draws
     a "said together" strand from the selected memory to each sibling: a dotted thread in the
     look's own style (app.css .together), unlike any link the views draw themselves. It fades in
     and drifts calmly; under reduced motion it simply stands.
   Nothing is drawn, and the card says nothing, when the message formed no other memory.

   Nothing forgotten ever appears: an answer for an older selection is dropped, and so is one
   read while a forget was made (the forget mark, read after the answer, must still be the one
   the graph was read at; a moved mark reloads the page anyway, main.js), and only memories the
   page's graph holds are kept. */

import { createFrameLoop } from "./frames.js";
import { t } from "./i18n.js";
import { SKIN, REAL } from "./skin.js";

export const SIBLINGS_MAX = 12; // the read lists at most this many
const STATUSES = new Set(["current", "past", "possibly_outdated"]);
const SVG = "http://www.w3.org/2000/svg";
const BOW = 0.22; // a strand bows away from the straight line by this share of its length
const BOW_MAX = 64; // px
const BOW_MIN = 16; // px: siblings told together sit close in a timeline; a short strand still reads as a loop

/* The siblings an answer names for `selected`, in its order: each once, never the selected one,
   never one the page's graph does not hold (forgotten, withheld, or newer than this page), at most
   SIBLINGS_MAX. An answer that is not about `selected` names none. */
export function siblingIds(answer, selected, has) {
  if (!answer || typeof answer !== "object" || answer.memory_id !== selected || !Array.isArray(answer.same_message)) { return []; }
  const out = [];
  for (const item of answer.same_message) {
    const id = item && typeof item.memory_id === "string" ? item.memory_id : "";
    if (!id || id === selected || out.includes(id) || !STATUSES.has(item.status) || !has(id)) { continue; }
    out.push(id);
    if (out.length >= SIBLINGS_MAX) { break; }
  }
  return out;
}

/* A strand from a to b (page px): a quadratic curve that bows upward, and its middle. */
export function strandPath(a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  let nx = -dy / len;
  let ny = dx / len;
  if (ny > 0) { nx = -nx; ny = -ny; } // the bow goes up the screen
  const bow = Math.min(BOW_MAX, Math.max(BOW_MIN, len * BOW));
  const cx = (a.x + b.x) / 2 + nx * bow;
  const cy = (a.y + b.y) / 2 + ny * bow;
  const r = (v) => Math.round(v * 10) / 10;
  return {
    d: `M${r(a.x)} ${r(a.y)} Q${r(cx)} ${r(cy)} ${r(b.x)} ${r(b.y)}`,
    mid: { x: 0.25 * a.x + 0.5 * cx + 0.25 * b.x, y: 0.25 * a.y + 0.5 * cy + 0.25 * b.y },
  };
}

/* The look a strand is drawn in: the transit map has its own; Parallel City draws only the Memory
   web as the town (its universe keeps the Cosmos look). */
export function lookOf(view, skin = SKIN, real = REAL) {
  if (view === "transit") { return "transit"; }
  if (real && view !== "web") { return "cosmos"; }
  return skin;
}

/* The controller. opts: user; mark (the forget mark the graph was read at); read(user, id) and
   readMark(user) (data.js); host (the element the overlay goes in; none: no drawing, as in a test);
   pointOf(id, near) (the view on screen's point for a memory, page px, or null). Keeps
   state.together = {id, ids, next} for the selected memory once its answer came, else null, and
   says "together" on the state when it changes. */
export function createTogether(state, opts) {
  const { user, mark, read, readMark, host, pointOf } = opts;
  let asked = 0; // the selection the last request was for (an answer for another is dropped)
  const visited = new Set(); // the memories of this message the card's line has gone through
  let stepping = false; // the selection is moving along the message (the card's line)
  const overlay = host ? createOverlay(state, host, pointOf) : null;

  function set(value) {
    state.together = value;
    state.emit("together", value);
    if (overlay) { overlay.update(); }
  }

  async function ask(id) {
    const mine = ++asked;
    let answer = null;
    try { answer = await read(user, id); } catch (err) {
      // Nothing is drawn. A memory forgotten since the graph was read answers 404, and a read for
      // a selection already left is no one's concern: both are normal. Any other failure is told.
      if (mine === asked && !(err && err.status === 404)) {
        console.warn(`said together: the neighbourhood read failed (${err && err.status ? err.status : "no answer"})`);
      }
      return;
    }
    if (mine !== asked || !answer) { return; }
    let now;
    try { now = await readMark(user); } catch (err) { now = undefined; }
    // a forget was made since the graph was read (or the mark cannot be told): drop it
    if (mine !== asked || now === undefined || now !== mark) { return; }
    const ids = siblingIds(answer, id, (x) => Boolean(state.data.memory(x)));
    if (!ids.length) { return; }
    set({
      id, ids,
      // the next memory of the message: one not gone through yet, else round again from the first
      next() {
        visited.add(id);
        const left = ids.filter((x) => !visited.has(x));
        if (!left.length) { visited.clear(); visited.add(id); }
        stepping = true;
        return left[0] || ids[0];
      },
    });
  }

  function onSelect(sel) {
    if (!stepping) { visited.clear(); }
    stepping = false;
    asked += 1; // any answer on its way is for another selection now
    if (state.together) { set(null); } else if (overlay) { overlay.update(); }
    if (sel && sel.kind === "memory") { ask(sel.id); }
  }

  const offs = [state.on("select", onSelect)];
  if (overlay) {
    ["view", "time", "moment", "entity", "lang", "ready"].forEach((ev) => offs.push(state.on(ev, () => overlay.update())));
    offs.push(state.on("motion", () => overlay.update()));
  }
  if (state.selection && state.selection.kind === "memory") { ask(state.selection.id); } // opened with sel=m:<id>

  return {
    dispose() { asked += 1; offs.forEach((off) => off()); if (overlay) { overlay.dispose(); } },
  };
}

/* The overlay: one SVG strand per sibling, redrawn every frame while there is one (the views move
   their picture: the camera, play, a pan), and a small "said together" tag under the first sibling. */
function createOverlay(state, host, pointOf) {
  const doc = host.ownerDocument;
  const box = doc.createElement("div");
  box.className = "together";
  box.setAttribute("aria-hidden", "true"); // the card says it in words
  const svg = doc.createElementNS(SVG, "svg");
  svg.setAttribute("class", "together-svg");
  box.appendChild(svg);
  const tag = doc.createElement("div");
  tag.className = "together-tag";
  box.appendChild(tag);
  host.appendChild(box);
  const strands = new Map(); // sibling id → {g, under, line, end}
  function drift(value) {
    for (const { line } of strands.values()) { line.style.animationPlayState = value; }
  }
  const loop = createFrameLoop(draw, {
    still: () => state.reducedMotion,
    pause: () => drift("paused"),
    resume: () => drift(""),
  });

  function strand(id) {
    let s = strands.get(id);
    if (s) { return s; }
    const g = doc.createElementNS(SVG, "g");
    g.setAttribute("class", "together-strand");
    const under = doc.createElementNS(SVG, "path");
    under.setAttribute("class", "together-under");
    const line = doc.createElementNS(SVG, "path");
    line.setAttribute("class", "together-line");
    const end = doc.createElementNS(SVG, "circle");
    end.setAttribute("class", "together-end");
    end.setAttribute("r", "4");
    g.append(under, line, end);
    svg.appendChild(g);
    s = { g, under, line, end };
    strands.set(id, s);
    return s;
  }

  function drop(keep) {
    for (const [id, s] of strands) {
      if (!keep.has(id)) { s.g.remove(); strands.delete(id); }
    }
  }

  function draw() {
    const tg = state.together;
    const sel = state.selection;
    const live = tg && sel && sel.kind === "memory" && sel.id === tg.id;
    const cls = `together look-${lookOf(state.view)}` + (state.reducedMotion ? " is-reduced" : "");
    if (box.className !== cls) { box.className = cls; }
    const keep = new Set();
    let first = null;
    if (live) {
      const origin = host.getBoundingClientRect();
      const a = pointOf(tg.id, null);
      if (a) {
        for (const id of tg.ids) {
          const b = pointOf(id, a);
          if (!b || Math.hypot(b.x - a.x, b.y - a.y) < 6) { continue; } // not drawn now, or on the same spot
          const p = strandPath({ x: a.x - origin.left, y: a.y - origin.top }, { x: b.x - origin.left, y: b.y - origin.top });
          const s = strand(id);
          if (s.d !== p.d) { // a still picture changes nothing
            s.d = p.d;
            s.under.setAttribute("d", p.d);
            s.line.setAttribute("d", p.d);
            s.end.setAttribute("cx", String(Math.round((b.x - origin.left) * 10) / 10));
            s.end.setAttribute("cy", String(Math.round((b.y - origin.top) * 10) / 10));
          }
          keep.add(id);
          // the tag sits under the first sibling, clear of the selection's own label
          if (!first) { first = { x: b.x - origin.left, y: b.y - origin.top }; }
        }
      }
    }
    drop(keep);
    if (box.hidden !== !keep.size) { box.hidden = !keep.size; }
    if (first) {
      const words = t("together.label");
      if (tag.textContent !== words) { tag.textContent = words; }
      const move = `translate(${Math.round(first.x)}px, ${Math.round(first.y)}px) translate(-50%, 9px)`;
      if (tag.style.transform !== move) { tag.style.transform = move; }
    }
    if (live) { loop.start(); } else { loop.stop(); }
  }

  return {
    update: draw,
    dispose() { loop.dispose(); box.remove(); },
  };
}
