import "./prefs.js";
/* QuoteMem: the memory assistant's floating button, the same on the console's pages
   (views-assist.js loads it with import()) and on the memory universe page (assist.js).

   The button stands at the lower right until the viewer drags it: it follows the pointer, then
   rests at the nearer side, at the height it was let go, and that place is remembered in this
   browser for both pages. A press that does not travel opens the assistant in a small window
   over the button. From the keyboard, Enter opens it and the arrow keys move it. Only the place
   is stored ({side, y}: the side and the height as a share of the free height), never what was
   asked.

   placeOf, spot, dropped and windowBox are plain arithmetic, tested in Node. `view` is
   {w, h}; `inset` is the room the page keeps free of the button on each side. */

export const PLACE_STORE = "quotemem.console.assist.place";
export const PHONE = 760;   // px: below it the window is the whole screen
const TRAVEL = 6;           // px: a shorter press is a click, not a drag
const NUDGE = 32;           // px: one arrow key
const HOME = Object.freeze({ side: "right", y: 1 });
const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/* The remembered place, or the lower right when there is none to trust. */
export function placeOf(saved) {
  let p = null;
  try { p = JSON.parse(saved); } catch (e) { p = null; }
  if (!p || (p.side !== "left" && p.side !== "right") || typeof p.y !== "number" || !Number.isFinite(p.y)) { return { ...HOME }; }
  return { side: p.side, y: clamp(p.y, 0, 1) };
}

const span = (size, view, inset) => Math.max(0, view.h - inset.top - inset.bottom - size);

/* Where a button of `size` stands: its top left corner. */
export function spot(place, size, view, inset) {
  const x = place.side === "left" ? inset.left : view.w - inset.right - size;
  return { x: Math.round(clamp(x, 0, view.w - size)), y: Math.round(inset.top + place.y * span(size, view, inset)) };
}

/* The place a button let go with its corner at (x, y) goes to: the nearer side, the same height. */
export function dropped(x, y, size, view, inset) {
  const middle = (inset.left + (view.w - inset.right)) / 2;
  const free = span(size, view, inset);
  return { side: x + size / 2 < middle ? "left" : "right", y: free > 0 ? clamp((y - inset.top) / free, 0, 1) : 1 };
}

// A floating button yields to controls and panels, including another float.
const reserved = [
  "a[href]", "button", "input", "textarea", "select", "summary", "label[for]",
  "[role=button]", "[role=link]", "[role=slider]", "[contenteditable=true]",
  "[data-float-avoid]", "[data-label-avoid]", "[data-hud-avoid]",
].join(",");
const GAP = 6;

// Subtract occupied intervals from each edge. Keep the nearest free height on
// the preferred edge, then try the other one. No gap leaves the page in charge.
function vacant(preferred, size, view, inset, blocks) {
  const top = inset.top, bottom = view.h - inset.bottom - size;
  const left = inset.left, right = view.w - inset.right - size;
  if (bottom < top || right < left) { return null; }
  for (const x of [preferred.x, preferred.x === left ? right : left]) {
    const ranges = blocks.filter((r) => x < r.right + GAP && x + size > r.left - GAP)
      .sort((a, b) => a.top - b.top);
    let start = top, best = null;
    function gap(end) {
      if (start > end) { return; }
      const y = clamp(preferred.y, start, end);
      if (best === null || Math.abs(y - preferred.y) < Math.abs(best - preferred.y)) {
        best = y;
      }
    }
    for (const r of ranges) {
      gap(Math.min(bottom, Math.floor(r.top - GAP - size)));
      start = Math.max(start, Math.ceil(r.bottom + GAP));
    }
    gap(bottom);
    if (best !== null) { return { x, y: best }; }
  }
  return null;
}

/* The window opened from the button: on its side, its foot level with the button's, all of it
   inside the free room. */
export function windowBox(place, size, view, inset, want) {
  const at = spot(place, size, view, inset);
  const w = Math.min(want.w, view.w - inset.left - inset.right);
  const h = Math.min(want.h, view.h - inset.top - inset.bottom);
  return {
    x: place.side === "left" ? inset.left : view.w - inset.right - w,
    y: Math.round(clamp(at.y + size - h, inset.top, view.h - inset.bottom - h)), w, h,
  };
}

/* button: the element (a <button>, positioned fixed at left/top 0 by its style sheet);
   inset(): the room kept free now; onOpen(): a click. Returns {refresh(), box(want), dispose()}. */
export function floatButton({ button, inset, onOpen }) {
  let place = placeOf(read());
  let parked = null;
  let borrowed = null;
  let drag = null;
  let skipClick = false;
  const view = () => ({ w: document.documentElement.clientWidth, h: window.innerHeight });
  const size = () => button.offsetWidth || 52;
  function read() { try { return QMPrefs.getItem(PLACE_STORE); } catch (e) { return null; } }
  function keep() {
    try { QMPrefs.setItem(PLACE_STORE, JSON.stringify({ side: place.side, y: Math.round(place.y * 1000) / 1000 })); } catch (e) { /* kept for this page */ }
  }
  /* It glides only when it is let go or moved by key; a new page or window size puts it there at once. */
  function put(x, y, glide) {
    parked = { x, y };
    button.style.transition = glide ? "" : "none";
    button.style.transform = `translate(${x}px, ${y}px)`;
  }
  function obstacles() {
    const blocks = [];
    for (const el of document.querySelectorAll(reserved)) {
      if (el === button) { continue; }
      const r = el.getBoundingClientRect();
      if (r.width && r.height && r.bottom > 0 && r.top < window.innerHeight &&
          el.checkVisibility({ visibilityProperty: true })) { blocks.push(r); }
    }
    return blocks;
  }
  function fit(glide = false) {
    if (drag || button.hidden) { return; }
    const v = view(), n = size(), room = inset(), blocks = obstacles();
    const preferred = borrowed || spot(place, n, v, room);
    const at = vacant(preferred, n, v, room, blocks);
    button.style.visibility = at ? "" : "hidden";
    if (!at) { parked = null; return; }
    if (at.x === parked?.x && at.y === parked.y) { return; }
    put(at.x, at.y, glide === true && !blocks.some((r) =>
      Math.min(at.x, parked?.x) < r.right && Math.max(at.x, parked?.x) + n > r.left &&
      Math.min(at.y, parked?.y) < r.bottom && Math.max(at.y, parked?.y) + n > r.top));
  }
  function refresh(glide) {
    borrowed = null;
    fit(glide);
  }
  function down(event) {
    if (event.button !== undefined && event.button !== 0) { return; }
    const box = button.getBoundingClientRect();
    drag = { id: event.pointerId, dx: event.clientX - box.left, dy: event.clientY - box.top, x0: event.clientX, y0: event.clientY, x: box.left, y: box.top, moved: false };
    skipClick = false;
    try { button.setPointerCapture(event.pointerId); } catch (e) { /* the pointer is already gone */ }
  }
  function move(event) {
    if (!drag || event.pointerId !== drag.id) { return; }
    if (!drag.moved && Math.hypot(event.clientX - drag.x0, event.clientY - drag.y0) < TRAVEL) { return; }
    drag.moved = true;
    button.classList.add("is-dragging");
    const v = view(); const n = size();
    drag.x = clamp(event.clientX - drag.dx, 0, v.w - n);
    drag.y = clamp(event.clientY - drag.dy, 0, v.h - n);
    put(drag.x, drag.y);
  }
  function up(event) {
    if (!drag || event.pointerId !== drag.id) { return; }
    const was = drag;
    drag = null;
    button.classList.remove("is-dragging");
    if (!was.moved) { return; }
    skipClick = event.type === "pointerup"; // the click that ends a drag opens nothing
    if (event.type === "pointerup") { place = dropped(was.x, was.y, size(), view(), inset()); keep(); }
    refresh(true);
  }
  function click(event) {
    if (skipClick) { skipClick = false; event.preventDefault(); return; }
    onOpen();
  }
  function key(event) {
    if (event.altKey || event.ctrlKey || event.metaKey) { return; }
    const free = span(size(), view(), inset()) || 1;
    if (event.key === "ArrowUp") { place = { side: place.side, y: clamp(place.y - NUDGE / free, 0, 1) }; }
    else if (event.key === "ArrowDown") { place = { side: place.side, y: clamp(place.y + NUDGE / free, 0, 1) }; }
    else if (event.key === "ArrowLeft") { place = { side: "left", y: place.y }; }
    else if (event.key === "ArrowRight") { place = { side: "right", y: place.y }; }
    else { return; }
    event.preventDefault();
    event.stopPropagation(); // the universe's own arrow keys move its time line
    keep();
    refresh(true);
  }
  const events = { pointerdown: down, pointermove: move, pointerup: up, pointercancel: up, click, keydown: key };
  Object.keys(events).forEach((name) => button.addEventListener(name, events[name]));
  // The document and nested lists both scroll. Ignore the scene's per-frame
  // transforms and text updates. A resize also follows a panel as it expands.
  window.addEventListener("scroll", fit, true);
  window.addEventListener("resize", refresh);
  const sizes = new ResizeObserver(fit);
  function watch() {
    sizes.disconnect();
    sizes.observe(document.body);
    for (const el of document.querySelectorAll(reserved)) {
      if (el !== button) { sizes.observe(el); }
    }
  }
  const changes = new MutationObserver((records) => {
    if (records.some((r) => r.type === "childList" &&
        [...r.addedNodes, ...r.removedNodes].some((n) => n.nodeType === 1))) {
      watch();
    } else if (records.some((r) => r.type === "attributes" &&
        r.oldValue !== r.target.getAttribute(r.attributeName))) { fit(); }
  });
  changes.observe(document.body, {
    subtree: true, childList: true, attributeFilter: ["hidden", "open"], attributeOldValue: true,
  });
  watch();
  refresh();
  return {
    refresh,
    // A scene may borrow another spot until the next refresh. Only a drag
    // or a key changes the remembered place, and the hand always wins.
    get parked() { return drag ? null : parked; },
    obstacles,
    stepAside(x, y, glide) {
      if (!drag) { borrowed = { x, y }; fit(glide); }
    },
    box: (want) => windowBox(place, size(), view(), inset(), want),
    dispose() {
      Object.keys(events).forEach((name) => button.removeEventListener(name, events[name]));
      window.removeEventListener("resize", refresh);
      window.removeEventListener("scroll", fit, true);
      changes.disconnect();
      sizes.disconnect();
    },
  };
}
