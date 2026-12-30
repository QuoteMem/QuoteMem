/* QuoteMem memory universe: the memory assistant, opened in place beside the 3D view.

   One entry point for every look: openAssistant({ memoryId, label, question, saidMs }) opens
   the console's own assistant panel (../assist.html, framed by this origin only) on the right,
   with that memory as what the viewer is talking about; the Memory web and the Memory universe
   keep running beside it. The shared memory card (card.js) calls it, and so may any look's own
   cards. attachAssistant(host) is called once by the shell: host.user() is the user this page
   shows, host.lang() the language, host.where() the page and look ({page, view}),
   host.selection() what is selected there ({memoryId, label, saidMs} or {subjects: [{id, name}]},
   null for nothing), and host.select(id) shows a memory that an answer cites (a click on its card
   in the answer). While the panel is open, assistantSelection() tells it of every new selection.

   addAssistantButton() puts the console's floating button (assist-float.js) over the view: it
   opens the same panel as a small window, about whatever is selected in the view. The viewer drags the button out
   of the way, and it steps aside while the panel is open.

   Only ids, the label or names the page already shows and the said time cross into the frame; the
   service reads each memory's own text from the listing, so the frame never carries text
   this page holds. Messages from anywhere but the frame on this origin are ignored.

   A forget in the panel makes the page load itself again, and the panel goes with it. How the
   forget ended stays: dropAssistant() keeps the open result's state and the ids it names (never a
   text) for this tab, and showKeptResult() opens the panel with it on the page that follows. */

import { floatButton, PHONE } from "./assist-float.js";

// this page's origin, read when a message goes or comes (not on import: tests import the shell)
const origin = () => window.location.origin;
let host = null;
let frame = null;
let ready = false;
let pending = null;
let opened = false;
let returnTo = null; // what had the focus when the panel opened: it gets it back on close
let fab = null;      // the floating button {node, handle, words}
let floating = false; // the panel stands as a small window over the button, not beside the view
let box = null;      // where that window stands, {x, y, w, h}, and where a drag of it began
let dragFrom = null;
let moved = false;   // the viewer dragged the window since it opened
let stood = "";      // the free room the button and the window were last placed in
const FLOAT = { w: 460, h: 780 }; // where there is room; the console's pages have the same (views-assist.js)
const KEPT_KEY = "quotemem.universe.forgotten"; // per tab: the result this page was showing when it loaded itself again
const KEPT_MS = 120000; // an older one is not shown any more
const listeners = new Set();
const NARROW = 1280; // px: below it the open panel hides the card (app.css)

function post(message) {
  if (frame && frame.contentWindow) { frame.contentWindow.postMessage(message, origin()); }
}

/* The focus goes back where the viewer was: the control that opened the panel, else the open
   card's own "Ask the assistant" button. */
function restoreFocus() {
  const back = returnTo && returnTo.isConnected ? returnTo
    : document.querySelector ? document.querySelector("#card-panel .card-ask") : null;
  returnTo = null;
  // The card may show another memory by now, from its first line: the focus does not scroll it.
  if (back && typeof back.focus === "function") { back.focus({ preventScroll: true }); }
}

function setOpen(on, { focus = true } = {}) {
  const was = opened;
  opened = on;
  if (frame) { frame.hidden = !on; }
  document.body.classList.toggle("has-assist", on && !floating); // beside the view: its controls and card make room
  if (fab) { fab.node.hidden = on; if (!on) { fab.handle.refresh(); } }
  listeners.forEach((fn) => fn(on));
  if (was && !on && focus) { restoreFocus(); }
}

function onMessage(event) {
  if (!frame || event.origin !== origin() || event.source !== frame.contentWindow) { return; }
  const data = event.data && typeof event.data === "object" ? event.data : {};
  if (data.type === "assist-ready") {
    ready = true;
    if (pending) { post(pending); pending = null; }
    tellShape();
  } else if (data.type === "assist-chat-failed" && QMPrefs.sample) {
    QMPrefs.demo().then(demo => demo.chatFailed());
  } else if (data.type === "assist-closed") {
    setOpen(false);
  } else if (data.type === "assist-changed" && host && host.changed) {
    host.changed();
  } else if (data.type === "assist-drag" && floating && Number.isFinite(data.dx) && Number.isFinite(data.dy)) {
    if (!dragFrom || (data.dx === 0 && data.dy === 0)) { dragFrom = { ...box }; }
    if (!moved && (data.dx !== 0 || data.dy !== 0)) {
      moved = true;
      listeners.forEach((fn) => fn(opened)); // leave a hand-placed window alone from here on
    }
    place({ ...box,
      x: Math.round(Math.max(8, Math.min(dragFrom.x + data.dx, window.innerWidth - box.w - 8))),
      y: Math.round(Math.max(8, Math.min(dragFrom.y + data.dy, window.innerHeight - box.h - 8))) });
  } else if (data.type === "assist-select" && typeof data.memoryId === "string" && host) {
    host.select(data.memoryId);
    // Where the panel covers the card (a narrow window), it steps aside so the memory shows,
    // and the focus goes to that memory's card.
    if (floating ? !cardRoom() : window.innerWidth < NARROW) { closeAssistant(); }
  }
}

function ensureFrame(title) {
  if (frame) { return frame; }
  frame = document.createElement("iframe");
  frame.className = "u-assist";
  frame.src = "../assist.html";
  frame.title = title;
  frame.setAttribute("allow", "clipboard-write");
  frame.hidden = true;
  window.addEventListener("message", onMessage);
  document.body.appendChild(frame);
  return frame;
}

export function attachAssistant(next) { host = next; }

/* The panel's shape: a small window over the button, or the full panel (the style sheet's). */
function shape(as) {
  floating = as === "float" && Boolean(fab) && window.innerWidth > PHONE;
  if (!frame || !frame.classList) { return; }
  frame.classList.toggle("is-float", floating);
  // Beside a card, give the view at least three fifths of what remains when possible.
  const beside = floating && cardRoom();
  const w = beside ? Math.min(FLOAT.w, Math.max(340, Math.floor((window.innerWidth - beside) * 0.4))) : FLOAT.w;
  place(floating ? fab.handle.box({ ...FLOAT, w }) : null);
  moved = false;
  tellShape();
}
function place(to) {
  box = to;
  [["left", "x"], ["top", "y"], ["width", "w"], ["height", "h"]].forEach(([side, k]) => { frame.style[side] = to ? `${to[k]}px` : ""; });
}
function tellShape() { if (ready) { post({ type: "assist-shape", floating }); } }

/* Where the open card stands; null when there is none. */
function cardAt() {
  const card = document.querySelector("#card-panel");
  const at = card && !card.hidden && card.getBoundingClientRect ? card.getBoundingClientRect() : null;
  return at && at.width ? at : null;
}
/* The width that card takes at the right, when the window fits beside it; 0 otherwise. */
function cardRoom() {
  const at = cardAt();
  return at && at.left >= FLOAT.w + 32 ? window.innerWidth - at.left : 0;
}

/* The room the button and its window keep free: the top bar, the view's own controls at the lower
   right, and an open card (they stand beside it). */
function room() {
  const phone = window.innerWidth <= PHONE;
  const gap = phone ? 10 : 16;
  const stage = document.querySelector(".stage").getBoundingClientRect();
  // each view has its own; the one being left or built ahead may still have a size
  const controls = document.querySelector(
    `#view-${document.body.dataset.view} :is(.u-controls, .transit-legend)`);
  // On phones the card has its own Ask button. Keep the floating one parked for when it returns.
  const at = controls && controls.offsetHeight ? controls.getBoundingClientRect().top : window.innerHeight - 68;
  return {
    left: stage.left + gap, right: Math.max(window.innerWidth - stage.right, cardRoom()) + gap,
    top: 72, bottom: Math.max(gap, window.innerHeight - at + 12),
  };
}

/* The console's "ask" icon, a speech bubble with a question mark. */
function bubble() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  ["M5 5.5h14a1.5 1.5 0 0 1 1.5 1.5v8.5A1.5 1.5 0 0 1 19 17h-7l-4.5 3.5V17H5a1.5 1.5 0 0 1-1.5-1.5V7A1.5 1.5 0 0 1 5 5.5z",
    "M10 9.5a2 2 0 1 1 2.5 1.9c-.3.1-.5.4-.5.7v.4", "M12 14.3v.01"].forEach((d) => {
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
  });
  return svg;
}

/* The floating button, once per loaded page; `words` gives its name and its hint in the language
   shown ({name, hint}). */
export function addAssistantButton(words) {
  removeButton();
  const node = document.createElement("button");
  node.type = "button";
  node.className = "u-fab";
  node.appendChild(bubble());
  document.body.appendChild(node);
  const handle = floatButton({ button: node, inset: room, onOpen: () => openAssistant({ as: "float", title: words().name }) });
  fab = { node, handle, words };
  window.addEventListener("resize", reshape);
  labelButton();
}
/* A view was shown, with its controls: the button takes its place clear of them. */
export function placeAssistantButton() { if (fab && !fab.node.hidden) { fab.handle.refresh(); } }

/* Fit the button to the visible scene after projection, including the shift for
   an open card. Keep the new spot even when the old spot clears. */
export function clearAssistant(stage, planets, best) {
  if (!fab || opened || stage.canvas.parentElement?.id !== "view-" + document.body.dataset.view) { return; }
  const at = fab.handle.parked;
  const now = performance.now();
  if (!at || (!best && at === fab.checked && now < fab.next)) { return; }
  fab.checked = at;
  fab.next = now + 100;
  const size = fab.node.offsetWidth;
  if (!size) { return; }
  const rect = stage.canvas.getBoundingClientRect();
  const point = {};
  stage.camera.updateMatrixWorld();
  const under = (x, y, pad) => {
    for (const body of planets) {
      if (!body || !body.object.visible) { continue; }
      stage.project(body.object.position, point);
      if (point.visible && Math.abs(point.x + rect.left - x - size / 2) <= size / 2 + pad
          && Math.abs(point.y + rect.top - y - size / 2) <= size / 2 + pad) { return body; }
    }
    return null;
  };
  const body = under(at.x, at.y, 2);
  if (!body) { fab.wait = null; return; }
  // A turn can take many bodies past the button. Wait for one to rest there.
  const w = fab.wait;
  if (!w || w.body !== body || w.at !== at || Math.hypot(point.x - w.x, point.y - w.y) > 3) {
    fab.wait = { body, at, x: point.x, y: point.y, since: now };
  }
  if (!best && now - fab.wait.since < 1000) { return; }
  const inset = room();
  const avoid = fab.handle.obstacles();
  const inward = at.x > window.innerWidth / 2 ? -1 : 1;
  for (let d = 16; d < Math.max(rect.width, rect.height); d += 16) {
    for (const [x, y] of [[at.x, at.y - d], [at.x + inward * d, at.y], [at.x, at.y + d]]) {
      if (x < inset.left || x + size > window.innerWidth - inset.right || y < inset.top || y + size > window.innerHeight - inset.bottom) { continue; }
      if (avoid.some((r) => x < r.right && x + size > r.left && y < r.bottom && y + size > r.top) || under(x, y, 10)) { continue; }
      fab.handle.stepAside(x, y, !best && !stage.reducedMotion);
      fab.wait = null;
      return;
    }
  }
}
function labelButton() {
  if (!fab) { return; }
  const { name, hint } = fab.words();
  fab.node.setAttribute("aria-label", name);
  fab.node.title = hint;
}
function removeButton() {
  if (!fab) { return; }
  fab.handle.dispose();
  fab.node.remove();
  window.removeEventListener("resize", reshape);
  fab = null;
}
function reshape() { if (opened) { shape(floating ? "float" : "side"); } }

/* Whether the panel is open, and a listener for changes to the room it takes. */
export function assistantOpen() { return opened; }
export function onAssistant(fn) { listeners.add(fn); return () => listeners.delete(fn); }

/* The horizontal strip left between the panels, in view pixels. A button parked on
   the left opens its window there too. A sheet keeps the view's own phone framing. */
export function panelSpace(container, selection) {
  const bounds = container.getBoundingClientRect();
  const card = selection && cardAt();
  let left = 0;
  let right = bounds.width;
  if (card && card.left > bounds.left + 0.4 * bounds.width) { right = card.left - bounds.left; }
  const sheet = card && card.top > bounds.top + 0.2 * bounds.height && card.left <= bounds.left + 0.4 * bounds.width;
  if (opened && !moved && !sheet && bounds.width > PHONE) {
    const at = frame.getBoundingClientRect();
    if (floating && at.left - bounds.left < 32) { left = at.right - bounds.left; }
    else { right = Math.min(right, at.left - bounds.left); }
  }
  return { left, right, lift: sheet ? Math.max(0, bounds.bottom - card.top) / 2 : 0 };
}

/* Move the projection, keeping the viewer's orbit, pan and distance intact. Measure
   once per change of panels or selection, undoing even a half-finished shift first.
   Only widen the lens when the people of a memory cannot fit side by side. */
export function panelOffset(stage, state, positionOf) {
  const { camera } = stage;
  let x = 0;
  let tx = 0;
  let zoom = 1;
  let last = "";
  let space = null;
  function aim(bounds, preferred) {
    const { left, right } = bounds;
    tx = 0;
    zoom = 1;
    const { width } = stage.size();
    const room = right - left;
    space = room >= 300 && room < width - 1 ? bounds : null;
    if (stage.reducedMotion || !space) { return; }
    tx = preferred;
    const sel = state.selection;
    if (!sel) { return; }
    const memory = sel.kind === "memory" && state.data.memory(sel.id);
    const ids = memory ? state.data.anchors(memory) : [sel.id];
    let lo = Infinity;
    let hi = -Infinity;
    camera.updateMatrixWorld();
    for (const id of ids) {
      const pos = positionOf(id);
      if (!pos) { continue; }
      const point = stage.project(pos);
      if (point.depth <= 0) { continue; }
      const u = (point.x + Math.round(x) - width / 2) / camera.zoom;
      lo = Math.min(lo, u);
      hi = Math.max(hi, u);
    }
    if (lo > hi) { return; }
    const pad = Math.min(140, room / 4);
    if (hi > lo) { zoom = Math.min(1, (room - 2 * pad) / (hi - lo)); }
    tx = Math.max(width / 2 + hi * zoom - right + pad, Math.min(tx, width / 2 + lo * zoom - left - pad));
  }
  function apply(k, y) {
    x = Math.abs(tx - x) < 0.5 ? tx : x + (tx - x) * k;
    const z = Math.abs(zoom - camera.zoom) < 0.0005 ? zoom : camera.zoom + (zoom - camera.zoom) * k;
    const { width, height } = stage.size();
    const dx = Math.round(x);
    const dy = Math.round(y);
    const key = dx || dy || z !== 1 ? `${width} ${height} ${dx} ${dy} ${z}` : "";
    if (key === last) { return false; }
    last = key;
    camera.zoom = z;
    if (dx || dy) { camera.setViewOffset(width, height, dx, dy, width, height); }
    else { camera.clearViewOffset(); }
    return true;
  }
  return { aim, apply, get space() { return space; } };
}

/* A selection as it crosses into the frame, with the user, page and look it stands on. */
function selected(now) {
  const where = host.where ? host.where() : {};
  const { memoryId = null, label = null, saidMs = null, subjects = [] } = now || {};
  return {
    user: host.user(),
    memoryId,
    label: typeof label === "string" ? label : null,
    saidMs: typeof saidMs === "number" && Number.isFinite(saidMs) ? saidMs : null,
    subjects,
    page: where.page === "web" ? "web" : "universe",
    view: typeof where.view === "string" ? where.view : null,
  };
}

/* Something else was selected in the view (or nothing is any more): the open panel follows, and the
   button or the window makes way for the card that opened or takes its place back. */
export function assistantSelection() {
  if (!host || !host.selection) { return; }
  if (opened && !ready && pending) { pending = { ...pending, ...selected(host.selection()) }; }
  if (opened && ready) { post({ ...selected(host.selection()), type: "assist-context" }); }
  if (!fab) { return; }
  const free = JSON.stringify(room());
  if (free === stood) { return; }
  stood = free;
  if (!opened) { placeAssistantButton(); return; }
  // a window the viewer put somewhere stays there unless the card is under it now
  if (floating && !(moved && box.x + box.w <= window.innerWidth - cardRoom())) {
    shape("float");
    listeners.forEach((fn) => fn(opened));
  }
}

export function openAssistant(options = {}) {
  if (!host) { return false; }
  if (QMPrefs.sample) {
    QMPrefs.demo().then(demo => {
      if (!demo.needsChat(() => showAssistant(options))) { showAssistant(options); }
    });
    return true;
  }
  return showAssistant(options);
}

function showAssistant({ memoryId = null, label = null, question = "", saidMs = null,
  title = "", as = "side", forgot = "" }) {
  const message = {
    ...selected(typeof memoryId === "string" ? { memoryId, label, saidMs } : host.selection ? host.selection() : null),
    type: "assist-open", lang: host.lang(), question: typeof question === "string" ? question : "",
    ...(forgot ? { forgot } : {}),
  };
  const active = document.activeElement;
  if (!opened && active && active !== frame && active !== document.body) { returnTo = active; }
  ensureFrame(title);
  shape(as);
  setOpen(true);
  if (ready) { post(message); } else { pending = message; }
  frame.focus();
  return true;
}

export function closeAssistant() {
  if (!opened) { return; }
  post({ type: "assist-close" });
  setOpen(false);
}

/* The result of a forget that the panel shows now, as views-memories.js marks it (data-forgot). */
function keepResult() {
  const head = opened && frame?.contentDocument?.querySelector("#overlays .backdrop:not(.out) [data-forgot]");
  if (!head) { return; }
  const kept = { at: Date.now(), user: host.user(), as: floating ? "float" : "side", forgot: head.dataset.forgot };
  QMPrefs.tab.setItem(KEPT_KEY, JSON.stringify(kept));
}
/* Opens the panel with the result kept for this page, once; `title` names the panel. */
export function showKeptResult(title) {
  let kept = null;
  try {
    kept = JSON.parse(QMPrefs.tab.getItem(KEPT_KEY));
    QMPrefs.tab.removeItem(KEPT_KEY);
  } catch (e) { kept = null; }
  if (!kept || !host || kept.user !== host.user() || !(Date.now() - kept.at < KEPT_MS)) { return; }
  openAssistant({ as: kept.as, title, forgot: kept.forgot });
}

/* Whether a dialog in which the viewer confirmed a forget (views-memories.js, data-confirmed) stands
   in the panel and would be lost with it: its answer is due, or it shows an error, a changed plan
   or how far the forget is. How a forget ended is not lost (keepResult). */
export function assistantAtWork() {
  const asked = opened && frame?.contentDocument?.querySelector("#overlays .backdrop:not(.out) [data-confirmed]");
  return Boolean(asked && !asked.querySelector("[data-forgot]"));
}

/* The page is clearing itself (a forget may have run, or the store changed): the frame goes with
   everything it shows (the "Talking about" statement, the transcript, the cited memories), and
   the next openAssistant builds a fresh one. */
export function dropAssistant() {
  keepResult();
  window.removeEventListener("message", onMessage);
  removeButton();
  if (frame) { frame.remove(); }
  frame = null;
  ready = false;
  pending = null;
  returnTo = null;
  setOpen(false, { focus: false });
}

/* The language changed on this page: the panel follows it. */
export function assistantLang(lang) { labelButton(); if (ready) { post({ type: "assist-lang", lang }); } }
