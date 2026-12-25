import "./prefs.js";
/* QuoteMem memory universe: the transit map view.

   The same memories as the other two views, laid out as a transit map: the left pane is one
   subject's line over time (a magnifier that names a few consecutive stations, the rest of the
   line compressed on either side of it), the right pane is the system map at the time bar's
   moment (every subject a line from the hub, the user). transit-model.js lays both out; this
   module only draws its plans as SVG (built with createElementNS, text through textContent),
   handles pointer and keys, the theme, the phone tabs and the legend, and opens the shared card
   through state.select.

   It is calm on purpose: at most three lines and seven arms, a few named stations, a grey bar or
   two, and one fold on each side of the magnifier. */

import { t, tn, formatDate, memoryDate, number, locale } from "./i18n.js";
import { statusAt, ownQuote } from "./common.js";
import {
  calendar, subjectsIndex, sealsFor, planLine, planStrip, planSystem, quickKey, systemKey, lensStartAt, lensTarget, nowX, tailPoints, ownerOf,
  forgottenChip, BUDGET, RAMPS, PHONE_MAX,
} from "./transit-model.js";

const SVG = "http://www.w3.org/2000/svg";
const THEME_KEY = "quotemem.console.theme"; // the console's theme: "light", "dark" or absent (the system's)
const DAY = 86400000;
const AMBER = "#EF9F27";
const DOUBT = "#BA7517";
const GREY = "#888780";
const BAR = "#B4B2A9";
const CHEV = "tm-chev"; // the arc's arrowhead, defined once in the line pane

function ensureStyles() {
  if (document.querySelector("link[data-transit-view]")) { return; }
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./transit.css", import.meta.url).href;
  link.dataset.transitView = "1";
  document.head.appendChild(link);
}

/* SVG and HTML node helpers: attributes through setAttribute, text through textContent. */
function sv(tag, attrs, parent) {
  const node = document.createElementNS(SVG, tag);
  if (attrs) { for (const [k, v] of Object.entries(attrs)) { if (v !== null && v !== undefined) { node.setAttribute(k, String(v)); } } }
  if (parent) { parent.appendChild(node); }
  return node;
}
function svText(parent, x, y, text, attrs = {}) {
  const node = sv("text", { x, y, ...attrs }, parent);
  node.textContent = text;
  return node;
}
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined) { node.textContent = text; }
  return node;
}
function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }
const pathOf = (pts) => pts.map(([x, y], i) => `${i ? "L" : "M"}${x} ${y}`).join(" ");

/* The theme the console chose (or the system's), read again when either changes. */
function readTheme() {
  let saved = null;
  try { saved = QMPrefs.getItem(THEME_KEY); } catch (e) { /* storage may be blocked */ }
  if (saved === "light" || saved === "dark") { return saved; }
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

/* A seal's colours from its ramp: light fill 50 / stroke 600 / text 800, dark 800 / 200 / 100. */
function rampColours(ramp, theme) {
  const r = RAMPS[ramp] || RAMPS.slate;
  return theme === "light" ? { fill: r[0], stroke: r[2], text: r[3] } : { fill: r[3], stroke: r[1], text: r[4] };
}

/* A colour mixed toward another (#rrggbb), by f of the way. */
function mix(a, b, f) {
  const p = (hex, i) => parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16);
  const c = [0, 1, 2].map((i) => Math.round(p(a, i) + (p(b, i) - p(a, i)) * f).toString(16).padStart(2, "0"));
  return "#" + c.join("");
}

export function create(container, state) {
  ensureStyles();
  const { data } = state;
  const cal = calendar(null);
  const canvas = document.createElement("canvas").getContext("2d");
  const fontFamily = () => window.getComputedStyle(document.body).fontFamily || "sans-serif";
  const widths = new Map();
  const env = {
    statusAt, ownQuote, cal,
    monthOf: (ms) => new Date(ms).getMonth(),
    measure(text, px) {
      const key = px + "|" + text;
      let w = widths.get(key);
      if (w === undefined) {
        canvas.font = `${px}px ${fontFamily()}`;
        w = canvas.measureText(text).width;
        if (widths.size > 4000) { widths.clear(); }
        widths.set(key, w);
      }
      return w;
    },
  };
  let shortDate = null;
  function fillTexts() {
    env.you = t("entity.you");
    env.doubtMark = t("transit.doubt_mark");
    env.assistant = t("transit.assistant");
    env.foldText = (n, short) => (short ? "⋯" + number(n) : tn("transit.fold", n));
    env.moreText = (n) => tn("transit.more_lines", n);
    env.forgottenText = (n) => tn("transit.forgotten", n);
    try { shortDate = new Intl.DateTimeFormat(locale(), { month: "short", day: "numeric" }); } catch (e) { shortDate = null; }
  }
  fillTexts();
  // a day without its year when it is the time bar's year (the lens's dates under it)
  const dayText = (ms) => (shortDate && new Date(ms).getFullYear() === new Date(state.time).getFullYear()
    ? shortDate.format(new Date(ms)) : formatDate(ms, "day"));
  const index = subjectsIndex({ entities: data.entities, memories: data.memories, now: data.now, range: data.range }, env);

  // DOM: two panes, the legend, the phone tabs and a popover
  const root = el("div", "transit");
  root.dataset.tab = "line";
  const tabs = el("div", "transit-tabs");
  tabs.setAttribute("role", "tablist");
  const tabLine = el("button", "seg small");
  const tabSys = el("button", "seg small");
  const pane = (cls, id) => {
    const section = el("section", "transit-pane " + cls);
    section.id = id;
    const title = el("h2", "transit-title");
    const svg = sv("svg", { class: "transit-svg", role: "group" });
    section.append(svg, title);
    return { section, title, svg };
  };
  const left = pane("transit-pane-line", "transit-pane-line");
  const right = pane("transit-pane-system", "transit-pane-system");
  for (const [btn, name, p] of [[tabLine, "line", left], [tabSys, "system", right]]) {
    btn.type = "button";
    btn.id = "transit-tab-" + name;
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-controls", p.section.id);
    btn.dataset.tab = name;
    btn.addEventListener("click", () => setTab(name));
    tabs.appendChild(btn);
  }
  tabs.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") { return; }
    ev.preventDefault();
    ev.stopPropagation();
    const next = root.dataset.tab === "line" ? "system" : "line";
    setTab(next);
    (next === "line" ? tabLine : tabSys).focus();
  });
  const legend = el("div", "transit-legend");
  const pop = el("div", "transit-pop");
  pop.hidden = true;
  pop.setAttribute("role", "dialog");
  root.append(tabs, left.section, right.section, legend, pop);
  container.appendChild(root);

  // view-local state
  let theme = readTheme();
  let lens = null; // null: the newest stations told by T; {start}: from that place on the line
  // where time last stood still (planLine's restT): a following lens's pages are counted from the
  // stations told by then, so at rest the lens holds the newest stations, all named, and while
  // time moves (a play, a scrub) the stations already shown keep their places. Time stands still
  // when a play stops, or REST_MS after the last change of a scrub, a key step or a jump was drawn
  // (counted from the picture, so a slow frame in the middle of a scrub is no standstill)
  let restT = state.time;
  let restTimer = 0;
  const REST_MS = 450;
  let lanePick = null;
  let subjectAt = null;
  let lastLine = null;
  let lastTrace = [];
  let lastSys = null;
  let lastSysKey = "";
  let lastQuick = "";
  let raf = 0;
  let full = true;
  let shown = false;
  let firstShow = true;
  let opener = null; // the station that opened the card: focus returns to it when the card closes
  let reveal = null; // a station just selected: the next layout brings the lens to it
  const offs = [];

  const phone = () => window.innerWidth <= PHONE_MAX;
  // the legend folds into a "How to read it" row on phones, tablets and beside a card
  const LEGEND_OPEN_MIN = 1041;
  const compactLegend = () => window.innerWidth < LEGEND_OPEN_MIN;
  // on a phone the two panes are tab panels of the line/system tabs; on a wider screen both show
  function paneRoles() {
    for (const [p, btn] of [[left, tabLine], [right, tabSys]]) {
      if (phone()) {
        p.section.setAttribute("role", "tabpanel");
        p.section.setAttribute("aria-labelledby", btn.id);
      } else {
        p.section.removeAttribute("role");
        p.section.removeAttribute("aria-labelledby");
      }
    }
  }
  const name = (id) => data.displayName(id);
  const sizes = { line: null, system: null };
  const sizeOf = (svg) => {
    const r = svg.getBoundingClientRect();
    return { w: Math.max(120, Math.round(r.width)), h: Math.max(200, Math.round(r.height)) };
  };
  const measureSizes = () => { sizes.line = sizeOf(left.svg); sizes.system = sizeOf(right.svg); };

  function setTab(name) {
    root.dataset.tab = name;
    tabLine.setAttribute("aria-selected", String(name === "line"));
    tabSys.setAttribute("aria-selected", String(name === "system"));
    tabLine.tabIndex = name === "line" ? 0 : -1;
    tabSys.tabIndex = name === "system" ? 0 : -1;
    measureSizes();
    schedule(true);
  }

  /* A card opens over the system map (the line keeps its width, so nothing on it moves): on a
     desktop the card takes the system map's box (transit.css reads these sizes), so no empty band
     is left between the line and the card. */
  const DOCK = ["--tm-dock-top", "--tm-dock-right", "--tm-dock-bottom", "--tm-dock-w"];
  function dockCard() {
    const panel = document.getElementById("card-panel");
    const host = panel && panel.offsetParent;
    if (!shown || !host || phone()) { DOCK.forEach((v) => document.body.style.removeProperty(v)); return; }
    const h = host.getBoundingClientRect();
    const r = right.section.getBoundingClientRect();
    // (a pane as wide as the whole view is not laid out yet: its sheet still loading, or the
    // panes measured before the view's first layout; the next resize or frame docks it)
    if (!r.width || r.width >= root.getBoundingClientRect().width - 1) { return; }
    const px = (v) => `${Math.round(v)}px`;
    document.body.style.setProperty("--tm-dock-top", px(r.top - h.top));
    document.body.style.setProperty("--tm-dock-right", px(h.right - r.right));
    document.body.style.setProperty("--tm-dock-bottom", px(h.bottom - r.bottom));
    document.body.style.setProperty("--tm-dock-w", px(r.width));
  }

  function applyTheme() {
    theme = readTheme();
    document.body.dataset.transitTheme = theme;
  }

  /* Rendering ------------------------------------------------------------------------- */

  function schedule(rebuild) {
    if (rebuild) { full = true; }
    if (raf || !shown) { return; }
    raf = window.requestAnimationFrame(() => { raf = 0; render(); rest(); });
  }

  const visible = (p) => p.section.offsetParent !== null;
  const selectedId = () => (state.selection && state.selection.kind === "memory" ? state.selection.id : null);

  function render() {
    const T = state.time;
    if (subjectAt !== state.entityId) { // another subject: its own lens (the last plan was the other's line)
      subjectAt = state.entityId; lens = null; lanePick = null; full = true; lastLine = null; lastQuick = "";
    }
    if (!sizes.line) { measureSizes(); }
    if (!visible(left)) { renderSystem(T, full); full = true; return; }
    const quick = quickKey(index, { subjectId: state.entityId, T, lens: lastLine ? { start: lastLine.lens.start, end: lastLine.lens.end } : null }, env);
    // the cheap path while time moves: the same structure, only the now line and line ends move
    if (!full && lastLine && quick === lastQuick && sameSize(lastLine, sizes.line)) {
      const xT = nowX(lastLine.map, T);
      if (Math.abs(xT - lastLine.xT) < 24) {
        moveNow(xT, T);
        renderSystem(T, false);
        return;
      }
    }
    full = false;
    lastQuick = quick;
    const trace = state.options.debug ? [] : undefined; // #debug=1: the layout notes, for the screenshot tool
    const plan = planLine(index, {
      subjectId: state.entityId, T, restT, lens, lanePick, selectedId: selectedId(), revealId: reveal, size: sizes.line, phone: phone(), trace,
    }, env);
    lastTrace = trace || [];
    reveal = null;
    // the lens moved to the selected station: it stays there (no longer following the newest)
    if (!plan.lens.follows && !plan.empty) { lens = { start: plan.lens.start }; }
    lastLine = plan;
    drawLine(plan);
    renderSystem(T, true);
    writeHeaders(plan, T);
    if (state.options.debug) { exposeDebug(); }
  }

  function sameSize(plan, size) { return plan.W === size.w && plan.H === size.h; }

  function renderSystem(T, force) {
    if (!visible(right)) { return; } // a phone shows one pane at a time: the hidden one waits
    // the memories the line's magnifier names (the system map names others when the user is the hub)
    const lensIds = lastLine && lastLine.subjectId === state.entityId
      ? lastLine.stations.filter((s) => s.mode === "named").map((s) => s.id) : [];
    const opts = { subjectId: state.entityId, T, size: sizes.system, phone: phone(), selectedId: selectedId(), lensIds };
    right.title.title = right.title.textContent = systemTitle(T);
    const key = systemKey(index, opts, env) + "|" + theme;
    if (!force && lastSys && key === lastSysKey) { return; }
    const plan = planSystem(index, opts, env);
    lastSysKey = key;
    if (!force && lastSys && lastSys.key === plan.key && lastSys.W === plan.W && lastSys.H === plan.H) { lastSys = plan; return; }
    lastSys = plan;
    drawSystem(plan);
  }

  function lineTitle(id) {
    return id === "user" ? t("transit.line_title_you")
      : t("transit.line_title", { name: data.fullName(id) });
  }

  function writeHeaders(plan, T) {
    left.title.title = left.title.textContent = lineTitle(plan.subjectId);
    left.svg.setAttribute("aria-label", lineTitle(plan.subjectId));
    right.svg.setAttribute("aria-label", systemTitle(T));
  }

  // the system map's title: the user selected, or the subject at its hub (an id the store does not
  // know falls back to the user, as the plan's hub does)
  function systemTitle(T) {
    const hubId = index.byId.has(state.entityId) ? state.entityId : index.userId;
    const key = hubId === index.userId ? "transit.system_title" : "transit.system_title_hub";
    return t(key, { date: formatDate(T, "day"), name: data.fullName(hubId) });
  }

  /* Only the now line, its label and the line ends move. */
  function moveNow(xT, T) {
    const svg = left.svg;
    const now = svg.querySelector(".tm-now");
    if (now) { now.setAttribute("x1", xT); now.setAttribute("x2", xT); }
    const label = svg.querySelector(".tm-now-label");
    if (label) { label.textContent = nowLabel(T); label.setAttribute("x", nowLabelX(xT, label.textContent, lastLine.W)); }
    for (const path of svg.querySelectorAll("path[data-ends]")) {
      const pts = JSON.parse(path.dataset.ends);
      pts[pts.length - 1][0] = xT;
      path.setAttribute("d", pathOf(pts));
    }
    for (const path of svg.querySelectorAll("path[data-tail]")) { // a lane's return arm at the now edge
      const tail = JSON.parse(path.dataset.tail);
      path.setAttribute("d", pathOf([...tail.head, ...tailPoints(tail, xT)]));
    }
  }

  function nowLabel(T) { return data.now - T < DAY ? t("transit.now") : formatDate(T, "day"); }
  // centred over the now line, but kept inside the pane (and right of the lens's tab while the now
  // line runs through a following lens: labelFloor, set by drawLine)
  let labelFloor = 0;
  function nowLabelX(x, text, W) {
    const w = env.measure(text, 12);
    return Math.round(Math.max(w / 2 + 8, Math.min(W - 8 - w / 2, Math.max(x, labelFloor + w / 2))) * 2) / 2;
  }

  function fadeGradient(d, id, x, colour) {
    const g = sv("linearGradient", { id, gradientUnits: "userSpaceOnUse", x1: x, y1: 0, x2: x + 24, y2: 0 }, d);
    sv("stop", { offset: 0, "stop-color": colour, "stop-opacity": 0 }, g);
    sv("stop", { offset: 1, "stop-color": colour, "stop-opacity": 1 }, g);
    return `url(#${id})`;
  }

  function seal(parent, s, x, y, w, h, px, opts = {}) {
    const c = opts.faded && theme === "light" ? { fill: "#F1EFE8", stroke: "#9A988F", text: "#4F4E49" } : rampColours(s.ramp, theme);
    const g = sv("g", { class: opts.button ? "tm-seal tm-hit" : "tm-seal", "data-k": opts.button ? "e:" + s.id : null, role: opts.button ? "button" : null, tabindex: opts.button ? 0 : null, "aria-label": opts.label || null }, parent);
    sv("rect", { x, y, width: w, height: h, rx: 3, fill: c.fill, stroke: c.stroke, "stroke-width": 1 }, g);
    svText(g, x + w / 2, y + h / 2 + px * 0.36, s.text, { "text-anchor": "middle", "font-size": px, fill: c.text });
    return g;
  }

  /* A station glyph at (x, y). */
  function glyph(parent, st, x, y, colour) {
    const g = sv("g", { class: "tm-glyph" }, parent);
    const kind = st.glyph;
    if (kind === "retract") {
      sv("line", { x1: x - 6, y1: y, x2: x, y2: y, class: "tm-outline-stroke", "stroke-width": 2.5 }, g);
      sv("line", { x1: x, y1: y - 8, x2: x, y2: y + 8, class: "tm-outline-stroke", "stroke-width": 2.5, "stroke-linecap": "round" }, g);
    } else if (kind === "past") {
      sv("circle", { cx: x, cy: y, r: 6, class: "tm-surface-fill", stroke: GREY, "stroke-width": 2 }, g);
      sv("line", { x1: x - 6, y1: y + 6, x2: x + 6, y2: y - 6, stroke: GREY, "stroke-width": 1.5 }, g);
    } else if (kind === "doubt") {
      sv("circle", { cx: x, cy: y, r: 6, class: "tm-surface-fill", stroke: DOUBT, "stroke-width": 2, "stroke-dasharray": "2 2" }, g);
    } else if (kind === "interchange") {
      const h = st.capH || 22;
      sv("rect", { x: x - 9, y: y - h / 2, width: 18, height: h, rx: 9, class: "tm-surface-fill tm-outline-stroke", "stroke-width": 2 }, g);
    } else if (kind === "event") {
      sv("rect", { x: x - 1.5, y: y - 9, width: 3, height: 18, fill: colour }, g);
    } else {
      sv("circle", { cx: x, cy: y, r: 5, class: "tm-surface-fill", stroke: colour, "stroke-width": 2.5 }, g);
    }
    return { g, r: kind === "interchange" ? (st.capH || 22) / 2 : kind === "event" ? 9 : 6 };
  }

  function ring(parent, x, y, r) {
    sv("circle", { cx: x, cy: y, r: r + 4, fill: "none", stroke: AMBER, "stroke-width": 2, class: "tm-ring" }, parent);
  }

  // the user's own words: short rounded amber dashes (a grey bar is one square, longer bar)
  function amberRow(parent, x, y, n, w = 12) {
    for (let i = 0; i < n; i++) { sv("rect", { x: x + i * (w + 3), y, width: w, height: 4, rx: 2, fill: AMBER, class: "tm-amber" }, parent); }
  }

  function memoryLabel(id) {
    const m = data.memory(id);
    if (!m) { return ""; }
    const st = statusAt(m, state.time) || "current";
    return t("transit.station_label", { text: m.statement, date: memoryDate(m), status: t("status." + st) });
  }

  // the names of the lines a station meets ("Mike, Paris"), for the route strip's tooltips
  function lineList(ids) {
    const names = ids.map((id) => name(id));
    try { return new Intl.ListFormat(locale(), { type: "unit" }).format(names); } catch (e) { return names.join(", "); }
  }

  function titled(g, text) { const node = sv("title", null, g); node.textContent = text; }

  /* Focus: every control gets an amber ring around what it draws (shown on keyboard focus),
     and a rebuild gives focus back to the control with the same key. */
  function focusRings(svg) {
    for (const g of svg.querySelectorAll(".tm-hit")) {
      let b;
      try { b = g.getBBox(); } catch (e) { continue; }
      // the lens tab: its count face shows on focus (and is hidden now), so the ring takes the
      // wider of its two faces
      const faces = Array.from(g.querySelectorAll(".tm-lens-tabbox"), (r) => ({
        x: Number(r.getAttribute("x")), y: Number(r.getAttribute("y")), width: Number(r.getAttribute("width")), height: Number(r.getAttribute("height")),
      }));
      if (faces.length) { b = faces.reduce((w, f) => (f.width > w.width ? f : w)); }
      if (!b || !b.width) { continue; }
      sv("rect", { x: b.x - 3, y: b.y - 3, width: b.width + 6, height: b.height + 6, rx: 5, class: "tm-focus" }, g);
    }
  }
  function focusedKey(svg) {
    const a = document.activeElement;
    if (!a || !svg.contains(a)) { return null; }
    return a.getAttribute("data-k") || (a.getAttribute("data-lens") ? "lens" : a.getAttribute("data-strip") ? "strip" : null);
  }
  function refocus(svg, key) {
    if (!key) { return; }
    const node = key === "lens" ? svg.querySelector(".tm-lens-tab") : key === "strip" ? svg.querySelector(".tm-strip")
      : svg.querySelector(`[data-k="${CSS.escape(key)}"]`);
    if (node) { node.focus({ preventScroll: true }); } else { svg.focus({ preventScroll: true }); }
  }

  /* The left pane ------------------------------------------------------------------------ */

  // the tab says "Magnifier", as in the design; its place on the line ("71–73 / 73") shows only
  // while it is hovered, focused or dragged
  function lensCountText(start, k, total) {
    return `${t("transit.lens")} · ${t("transit.lens_count", { from: number(start + 1), to: number(start + k), total: number(total) })}`;
  }
  function lensTabText(plan) {
    const k = plan.lens.end - plan.lens.start;
    return plan.lens.total <= k ? t("transit.lens") : lensCountText(plan.lens.start, k, plan.lens.total);
  }

  function drawLine(plan) {
    const svg = left.svg;
    const keep = focusedKey(svg);
    clear(svg);
    svg.setAttribute("viewBox", `0 0 ${plan.W} ${plan.H}`);
    svg.setAttribute("tabindex", "-1");
    const d = sv("defs", null, svg);
    const marker = sv("marker", { id: CHEV, viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, d);
    sv("path", { d: "M2 1L8 5L2 9", fill: "none", stroke: GREY, "stroke-width": 1.5 }, marker);
    const selected = selectedId();

    // while the now line runs through a following lens (its page filling as time plays or is
    // scrubbed), the lens's tab stands at the lens's left edge and the now label keeps right of
    // the tab's wider face (its count, on hover or focus), so neither covers the other as the now
    // line moves
    const running = !plan.empty && plan.lens.follows && plan.now.x < plan.lens.x + plan.lens.w;
    labelFloor = running ? plan.lens.x + Math.ceil(env.measure(lensTabText(plan), 12)) + 20 + 8 : 0;

    // the route strip (the whole line in station order) over the pane
    const strip = planStrip(index, plan, env);
    if (strip) { drawStrip(svg, plan, strip); }

    // the lens box (under the now line and the lines; its tab and dates are drawn after the now
    // line, see below)
    const lensBox = plan.empty ? null : sv("g", { class: "tm-lens-g" }, svg);
    if (lensBox) {
      sv("rect", { x: plan.lens.x, y: plan.lens.top, width: plan.lens.w, height: plan.lens.bottom - plan.lens.top, rx: 6, class: "tm-lens", "data-lens": "1" }, lensBox);
    }

    // the now line and its label, the axis (the now line over the lens box: inside a following
    // lens whose page is filling it shows where time is; it takes no pointer, so the box keeps
    // the drag)
    const nowText = nowLabel(plan.T);
    const nowX0 = nowLabelX(plan.now.x, nowText, plan.W);
    const nowW = env.measure(nowText, 12);
    sv("line", { x1: plan.now.x, y1: plan.now.top, x2: plan.now.x, y2: plan.now.bottom, stroke: AMBER, "stroke-width": 1, "stroke-dasharray": "3 3", class: "tm-now", "pointer-events": "none" }, svg);
    svText(svg, nowX0, plan.now.top - 6, nowText, { "text-anchor": "middle", class: "tm-text tm-now-label", "font-size": 12 });
    for (const a of plan.axis) {
      svText(svg, a.x, plan.axisY, a.year ? String(new Date(a.ms).getFullYear()) : formatDate(a.ms, "mon"), {
        "text-anchor": "middle", class: a.year ? "tm-muted tm-year" : "tm-muted", "font-size": 12,
      });
    }
    if (plan.empty) {
      svText(svg, (plan.xs + plan.x1) / 2, plan.trunkY, t("transit.not_yet", { name: name(plan.subjectId) }), { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });
      refocus(svg, keep);
      return;
    }

    // the lens's tab (clear of the now label) and its dates under it (under the lines)
    const lensG = sv("g", { class: "tm-lens-g" }, svg);
    const memories = index.byId.get(plan.subjectId).ms;
    const lensDate = (ms, m) => m && m.created_at_ms === ms && ["year", "month"].includes(m.granularity)
      ? memoryDate(m) : dayText(ms);
    const a = lensDate(plan.lens.from, memories[plan.lens.start]);
    const b = lensDate(plan.lens.to, memories[plan.lens.end - 1]);
    const tabText = lensTabText(plan);
    const nowL = nowX0 - nowW / 2 - 8;
    const tab = sv("g", {
      class: "tm-lens-tab tm-hit", "data-lens": "1", role: "slider", tabindex: 0,
      "aria-label": t("transit.lens_label", { from: a, to: b }),
      "aria-valuemin": 1, "aria-valuemax": Math.max(1, plan.lens.total), "aria-valuenow": plan.lens.start + 1,
      "aria-valuetext": tabText,
    }, lensG);
    // two faces: the plain one, and the one with the count (hover, focus, drag; CSS swaps them)
    for (const [text, cls] of [[t("transit.lens"), "tm-tab-plain"], [tabText, "tm-tab-full"]]) {
      const tabW = Math.ceil(env.measure(text, 12)) + 20;
      let tabX = plan.lens.x + plan.lens.w / 2 - tabW / 2;
      // (running: at the lens's left edge, or further left where a narrow pane leaves the now label
      // no room right of it)
      if (running) { tabX = Math.max(8, Math.min(plan.lens.x, nowL + 2 - tabW)); } else if (tabX + tabW > nowL) { tabX = Math.max(plan.lens.x, nowL - tabW); }
      const face = sv("g", { class: cls, "data-lens": "1" }, tab);
      sv("rect", { x: tabX, y: plan.lens.tabY, width: tabW, height: 24, rx: 6, class: "tm-lens-tabbox", "data-lens": "1" }, face);
      svText(face, tabX + tabW / 2, plan.lens.tabY + 16, text, { "text-anchor": "middle", class: "tm-muted tm-lens-text", "font-size": 12, "data-lens": "1" });
    }
    svText(lensG, plan.lens.x + plan.lens.w / 2, plan.axisY, a === b ? a : `${a} – ${b}`, { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });

    // lines: lanes first, the trunk last; each a button that picks its subject
    plan.lines.forEach((line, i) => {
      const g = sv("g", {
        class: "tm-line tm-hit", "data-k": (line.role === "trunk" ? "c:" : "e:") + line.id, role: "button", tabindex: 0,
        "aria-label": tn("transit.line_label", line.n, { name: name(line.id) }),
      }, svg);
      const stroke = line.fade ? fadeGradient(d, `tm-fade-${i}`, line.points[0][0], line.colour.line) : line.colour.line;
      const path = sv("path", {
        d: pathOf(line.points), fill: "none", stroke, "stroke-width": line.w, "stroke-linecap": line.fade ? "butt" : "round", "stroke-linejoin": "round",
      }, g);
      if (line.tail) { path.dataset.tail = JSON.stringify(line.tail); } else { path.dataset.ends = JSON.stringify(line.points); }
      for (const s of line.spurs) {
        sv("line", { x1: s.x, y1: s.y1, x2: s.x, y2: s.y2, stroke: line.colour.line, "stroke-width": line.w }, g);
      }
      seal(g, line.seal, line.seal.x, line.seal.y, line.seal.w, line.seal.h, 12);
      titled(g, tn("transit.line_label", line.n, { name: name(line.id) }));
    });
    const trunk = plan.lines.find((l) => l.role === "trunk");
    const colour = trunk ? trunk.colour.line : "#888";

    // the "+N lines" chip
    if (plan.chip) {
      const g = sv("g", { class: "tm-chip tm-hit", "data-k": "more", role: "button", tabindex: 0, "aria-haspopup": "dialog", "aria-label": plan.chip.text }, svg);
      sv("rect", { x: plan.chip.x, y: plan.chip.y, width: plan.chip.w, height: plan.chip.h, rx: plan.chip.h / 2, class: "tm-chipbox" }, g);
      svText(g, plan.chip.x + plan.chip.w / 2, plan.chip.y + 14, plan.chip.text, { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });
    }

    // the supersession arc
    if (plan.arc) {
      const [p0, c1, c2, p3] = plan.arc.d;
      sv("path", {
        d: `M${p0[0]} ${p0[1]} C${c1[0]} ${c1[1]} ${c2[0]} ${c2[1]} ${p3[0]} ${p3[1]}`, fill: "none", stroke: GREY,
        "stroke-width": 1.2, "stroke-dasharray": "4 3", "marker-end": `url(#${CHEV})`, class: "tm-arc",
      }, svg);
      svText(svg, plan.arc.chip.x, plan.arc.chip.y, t("transit.rel." + plan.arc.chip.rel), { "text-anchor": "middle", class: "tm-text", "font-size": 12 });
    }

    // the folds: one on each side of the lens
    for (const f of plan.folds) {
      const label = t(f.side < 0 ? "transit.fold_before" : "transit.fold_after", { count: number(f.n), from: formatDate(f.from, "day"), to: formatDate(f.to, "day") });
      const g = sv("g", { class: "tm-fold tm-hit", "data-k": "f:" + f.side, role: "button", tabindex: 0, "aria-label": label }, svg);
      sv("rect", { x: f.x, y: f.y, width: f.w, height: f.h, rx: f.h / 2, class: "tm-surface-fill", stroke: colour, "stroke-width": 1.5 }, g);
      svText(g, f.x + f.w / 2, f.y + f.h / 2 + 4, f.text, { "text-anchor": "middle", class: "tm-text", "font-size": f.h < 14 ? 11 : 12 });
      titled(g, label);
    }

    // stations: named in the lens, grey bars outside it (folded ones are in their fold)
    for (const st of plan.stations) {
      if (st.mode === "fold") { continue; }
      const g = sv("g", { class: "tm-station tm-hit", "data-k": "m:" + st.id, role: "button", tabindex: 0, "aria-label": memoryLabel(st.id) }, svg);
      titled(g, memoryLabel(st.id));
      const gl = glyph(g, st, st.x, plan.trunkY, colour);
      if (st.id === selected) { ring(g, st.x, plan.trunkY, gl.r); }
      if (st.mode === "bar") {
        const b = st.bar.box;
        sv("rect", { x: b.x, y: b.y, width: b.w, height: b.h, fill: BAR, class: "tm-bar" }, g);
        if (st.bar.amber) { amberRow(g, b.x, b.y + b.h + 4, st.bar.amber, 7); }
      }
      if (st.mode === "named") { drawPlate(g, st, plan); }
    }
    focusRings(svg);
    refocus(svg, keep);
  }

  /* The route strip: one slider over the line's stations (the arrow keys move the magnifier a
     station at a time); a click on a station centres the magnifier on it, a click on a fold steps
     the magnifier into the folded stretch. No names and no dates: the trunk's seal and the
     trunk's glyphs, smaller. */
  function drawStrip(svg, plan, strip) {
    const trunk = plan.lines.find((l) => l.role === "trunk");
    const col = trunk ? trunk.colour.line : GREY;
    const y = strip.y;
    const g = sv("g", {
      class: "tm-strip tm-hit", "data-strip": "1", "data-slots": strip.S, role: "slider", tabindex: 0,
      "aria-label": t("transit.strip_label", { name: name(plan.subjectId) }),
      "aria-valuemin": 1, "aria-valuemax": Math.max(1, strip.total), "aria-valuenow": plan.lens.start + 1,
      "aria-valuetext": t("transit.strip_value", { n: number(plan.lens.start + 1), total: number(strip.total) }),
    }, svg);
    if (strip.lensBox) {
      sv("rect", { x: strip.lensBox.x, y: y - 12, width: strip.lensBox.w, height: 24, rx: 5, class: "tm-strip-lens" }, g);
    }
    sv("line", { x1: strip.startX, y1: y, x2: strip.endX, y2: y, stroke: col, "stroke-width": 3, "stroke-linecap": "round" }, g);
    if (trunk) { seal(g, trunk.seal, trunk.seal.x, y - 8, trunk.seal.w, 16, 12); }
    for (const f of strip.folds) {
      const w = Math.ceil(env.measure(f.text, 11)) + 12;
      const fg = sv("g", { class: "tm-strip-stop", "data-k": "rs:" + f.target }, g);
      titled(fg, t(f.side < 0 ? "transit.fold_before" : "transit.fold_after", {
        count: number(f.n), from: formatDate(index.byId.get(plan.subjectId).told[f.side < 0 ? 0 : f.target], "day"),
        to: formatDate(index.byId.get(plan.subjectId).told[f.side < 0 ? f.target : strip.total - 1], "day"),
      }));
      sv("rect", { x: f.cx - w / 2, y: y - 7, width: w, height: 14, rx: 7, class: "tm-surface-fill", stroke: col, "stroke-width": 1.2 }, fg);
      svText(fg, f.cx, y + 4, f.text, { "text-anchor": "middle", class: "tm-text", "font-size": 11 });
    }
    for (const it of strip.items) {
      const ig = sv("g", { class: "tm-strip-stop", "data-k": "rs:" + it.i }, g);
      titled(ig, it.lines.length ? t("transit.strip_stop", { label: memoryLabel(it.id), lines: lineList(it.lines) }) : memoryLabel(it.id));
      sv("rect", { x: it.x - strip.pitch / 2, y: y - 12, width: strip.pitch, height: 30, fill: "transparent" }, ig);
      if (it.glyph === "interchange" && it.inLens) { // (the capsule only where the lens names the stations; elsewhere a dot)
        sv("rect", { x: it.x - 3.5, y: y - 6, width: 7, height: 12, rx: 3.5, class: "tm-surface-fill tm-outline-stroke", "stroke-width": 1.5 }, ig);
      } else if (it.glyph === "interchange") {
        sv("circle", { cx: it.x, cy: y, r: 3.5, class: "tm-surface-fill tm-outline-stroke", "stroke-width": 1.5 }, ig);
      } else if (it.glyph === "past" || it.glyph === "doubt") {
        sv("circle", { cx: it.x, cy: y, r: 3, class: "tm-surface-fill", stroke: it.glyph === "past" ? GREY : DOUBT, "stroke-width": 1.5 }, ig);
      } else if (it.glyph === "event") {
        sv("line", { x1: it.x, y1: y - 6, x2: it.x, y2: y + 6, stroke: col, "stroke-width": 2 }, ig);
      } else {
        sv("circle", { cx: it.x, cy: y, r: 3, class: "tm-surface-fill", stroke: it.glyph === "retract" ? GREY : col, "stroke-width": 1.5 }, ig);
      }
      it.pips.forEach((p, k) => sv("circle", { cx: it.x, cy: y + 11 + k * 5, r: 1.8, fill: p.colour }, ig));
    }
    if (strip.showsNow) {
      sv("line", { x1: strip.endX, y1: y - 8, x2: strip.endX, y2: y + 8, stroke: AMBER, "stroke-width": 1.5 }, g);
    }
  }

  function drawPlate(g, st, plan) {
    const p = st.plate;
    const box = p.box;
    const px = plan.platePx;
    p.lines.forEach((line, i) => {
      svText(g, box.x, box.y + px - 1 + i * plan.lineH, line, { class: p.past ? "tm-plate tm-plate-past" : "tm-plate", "font-size": px });
    });
    if (p.rows.amber) { amberRow(g, box.x, box.y + p.rows.amber.y, p.rows.amber.n); }
    if (p.rows.assistant) {
      const y = box.y + p.rows.assistant.y;
      sv("rect", { x: box.x, y: y + 4, width: 22, height: 4, fill: "none", stroke: GREY, "stroke-width": 1 }, g);
      svText(g, box.x + 26, y + 10, t("transit.assistant"), { class: "tm-muted", "font-size": 12 });
    }
    if (p.rows.seals) {
      // the seals say who the memory is about; they are not controls of their own (the station
      // is one; the card lists its subjects)
      const y = box.y + p.rows.seals.y;
      for (const s of p.rows.seals.items) { seal(g, s, box.x + s.x, y, s.w, 14, 11); }
      if (p.rows.seals.more) { svText(g, box.x + p.rows.seals.more.x, y + 11, "+" + p.rows.seals.more.n, { class: "tm-muted", "font-size": 11 }); }
    }
  }

  /* The right pane ----------------------------------------------------------------------- */

  function drawSystem(plan) {
    const svg = right.svg;
    const keep = focusedKey(svg);
    clear(svg);
    svg.setAttribute("viewBox", `0 0 ${plan.W} ${plan.H}`);
    svg.setAttribute("tabindex", "-1");
    const selected = selectedId();
    const sel = plan.arms.find((a) => a.selected);
    // faded arms first, then the full-colour ones
    const ordered = plan.arms.slice().sort((a, b) => Number(b.faded) - Number(a.faded) || b.slot - a.slot);
    // on a subject's map an arm counts the hub's memories about that partner, not the partner's own
    const armLabel = (arm) => (plan.hub.id === "user" ? tn("transit.line_label", arm.n, { name: name(arm.id) })
      : tn("transit.arm_label_hub", arm.n, { name: name(arm.id), hub: name(plan.hub.id) }));
    for (const arm of ordered) {
      const g = sv("g", {
        class: "tm-arm tm-hit", "data-k": "e:" + arm.id, role: "button", tabindex: 0,
        "aria-label": armLabel(arm),
      }, svg);
      titled(g, armLabel(arm));
      // faded: toward the page in the dark, toward the mid-grey line colour in the light (so the
      // other lines stay legible on the pale page)
      const light = theme === "light";
      sv("path", {
        d: pathOf(arm.points), fill: "none", stroke: arm.faded && light ? mix(arm.colour.line, GREY, 0.6) : arm.colour.line, "stroke-width": arm.width,
        "stroke-linecap": "round", "stroke-linejoin": "round", opacity: arm.faded ? (light ? 0.75 : 0.3) : null,
      }, g);
      if (arm.stop) {
        sv("line", { x1: arm.stop.x1, y1: arm.stop.y1, x2: arm.stop.x2, y2: arm.stop.y2, class: "tm-outline-stroke", "stroke-width": 2.5, opacity: arm.faded ? 0.6 : null }, g);
      }
      if (arm.retractWord) {
        svText(g, arm.retractWord.x, arm.retractWord.y, t("transit.retracted"), { "text-anchor": arm.retractWord.anchor, class: "tm-muted", "font-size": 12 });
      }
      const sg = seal(g, arm.seal, arm.seal.x, arm.seal.y, arm.seal.w, arm.seal.h, 12, { faded: arm.faded });
      if (arm.faded && !light) { sg.setAttribute("opacity", "0.45"); }
    }
    if (plan.corridor) {
      const c = plan.corridor;
      const g = sv("g", { class: "tm-station tm-hit", "data-k": "m:" + c.id, role: "button", tabindex: 0, "aria-label": memoryLabel(c.id) }, svg);
      titled(g, memoryLabel(c.id));
      sv("rect", { x: c.x - c.w / 2, y: c.y - c.h / 2, width: c.w, height: c.h, rx: c.h / 2, transform: `rotate(${c.angle} ${c.x} ${c.y})`, class: "tm-surface-fill tm-outline-stroke", "stroke-width": 2 }, g);
      if (c.id === selected) { ring(g, c.x, c.y, 12); }
      if (c.plate) {
        c.plate.lines.forEach((line, i) => svText(g, c.plate.x, c.plate.y + i * c.plate.lh, line, { "text-anchor": "end", class: "tm-plate", "font-size": 12 }));
        for (const s of c.plate.seals) { seal(g, s, s.x, s.y, s.w, 14, 11); }
        if (c.plate.more) { svText(g, c.plate.more.x, c.plate.more.y, "+" + c.plate.more.n, { class: "tm-muted", "font-size": 11 }); }
      }
    }
    const colour = sel ? sel.colour.line : GREY;
    plan.items.forEach((it, i) => {
      if (it.kind === "fold") {
        const label = t("transit.fold_label", { count: number(it.n), from: formatDate(it.from, "day"), to: formatDate(it.to, "day") });
        const g = sv("g", { class: "tm-fold tm-hit", "data-k": "sf:" + i, role: "button", tabindex: 0, "aria-label": label }, svg);
        titled(g, label);
        sv("rect", { x: it.x - it.w / 2, y: it.y - it.h / 2, width: it.w, height: it.h, rx: it.h / 2, class: "tm-surface-fill", stroke: colour, "stroke-width": 1.5 }, g);
        svText(g, it.x, it.y + 4, it.text, { "text-anchor": "middle", class: "tm-text", "font-size": 11 });
        return;
      }
      const g = sv("g", { class: "tm-station tm-hit", "data-k": "m:" + it.id, role: "button", tabindex: 0, "aria-label": memoryLabel(it.id) }, svg);
      titled(g, memoryLabel(it.id));
      const gl = glyph(g, it, it.x, it.y, it.colour || colour);
      if (it.id === selected) { ring(g, it.x, it.y, gl.r); }
      if (it.plate) {
        it.plate.lines.forEach((line, k) => svText(g, it.plate.box.x, it.plate.baseline + k * it.plate.lh, line, { class: it.glyph === "past" ? "tm-plate tm-plate-past" : "tm-plate", "font-size": 12 }));
        if (it.amber) { amberRow(g, it.plate.box.x, it.plate.amberY, it.amber, 12); }
      }
    });
    // the hub: the selected subject (the user, or the subject the map is centred on, by its seal)
    const hub = sv("g", { class: "tm-hub tm-hit", "data-k": "e:" + plan.hub.id, role: "button", tabindex: 0, "aria-label": name(plan.hub.id) }, svg);
    if (plan.hub.ring) { sv("circle", { cx: plan.hub.x, cy: plan.hub.y, r: plan.hub.ringR, fill: "none", stroke: AMBER, "stroke-width": 2 }, hub); }
    sv("circle", { cx: plan.hub.x, cy: plan.hub.y, r: plan.hub.r, class: "tm-surface-fill", stroke: plan.hub.colour, "stroke-width": 4 }, hub);
    svText(hub, plan.hub.x, plan.hub.y + 5, plan.hub.id === "user" ? t("entity.you") : plan.hub.text, { "text-anchor": "middle", class: "tm-text tm-hub-text", "font-size": 14 });
    if (plan.hub.notYet) {
      svText(svg, plan.hub.x, plan.hub.y + plan.hub.r + 26, t("transit.not_yet", { name: name(plan.hub.id) }), { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });
    } else if (plan.noSubjects) {
      svText(svg, plan.hub.x, plan.hub.y + plan.hub.r + 26, t("transit.no_subjects"), { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });
    }
    // how many memories forgets removed: only the number, the same at every time and subject;
    // not a control (no data-k), so it neither takes focus nor opens anything
    const fc = forgottenChip(data.raw ? data.raw.forgotten : 0, plan.forgottenSlot, env);
    if (fc) {
      const hint = t("transit.forgotten_hint");
      const g = sv("g", { class: "tm-forgotten", role: "img", "aria-label": `${fc.text}. ${hint}` }, svg);
      titled(g, hint);
      sv("rect", { x: fc.x, y: fc.y, width: fc.w, height: fc.h, rx: fc.h / 2, class: "tm-chipbox" }, g);
      svText(g, fc.x + fc.w / 2, fc.y + 14, fc.text, { "text-anchor": "middle", class: "tm-muted", "font-size": 12 });
    }
    focusRings(svg);
    refocus(svg, keep);
  }

  /* Interactions --------------------------------------------------------------------- */

  // a move of the lens (lensTarget in transit-model.js: a move that reaches the stations a
  // following lens shows at this moment follows the newest again)
  function moveLens(move) {
    if (!lastLine) { return; }
    lens = lensTarget(lastLine, move);
    schedule(true);
  }

  function activate(key, ev) {
    const colon = key.indexOf(":");
    const kind = colon < 0 ? key : key.slice(0, colon);
    const id = colon < 0 ? "" : key.slice(colon + 1);
    if (kind === "m") {
      opener = key;
      state.select({ kind: "memory", id });
    } else if (kind === "e") {
      if (id === state.entityId) { state.select({ kind: "entity", id }); } else { state.setEntity(id); }
    } else if (kind === "c") {
      state.select({ kind: "entity", id });
    } else if (kind === "f" && lastLine) {
      // the fold before the lens shows the stations just before it; the one after, those after it
      moveLens({ page: Number(id) < 0 ? -1 : 1 });
    } else if (kind === "sf" && lastSys) {
      // the system map's fold: the line's lens shows the newest of its stations that the lens does
      // not show yet, before the lens (or the oldest of them when none is before it). Without a
      // plan of this subject's line yet (a phone that showed the system map since the subject
      // changed), the lens is where it would open: on the newest stations
      const it = lastSys.items[Number(id)];
      if (!it || !it.ids.length) { return; }
      const line = lastLine && lastLine.subjectId === state.entityId ? lastLine : null;
      const total = line ? line.lens.total : index.countBy(state.entityId, state.time);
      const k = Math.min(total, phone() ? BUDGET.phone.plates : BUDGET.desktop.plates);
      const at = line ? line.lens : { start: total - k, end: total };
      const ps = it.ids.map((mid) => index.posOf(state.entityId, mid)).filter((p) => p >= 0).sort((a, b) => a - b);
      const before = ps.filter((p) => p < at.start);
      const target = before.length ? before[before.length - 1] : ps.find((p) => p >= at.end);
      // (the lens ends at that station, or follows the newest when following shows it)
      if (target !== undefined) {
        lens = line ? (target >= line.lens.followStart ? null : { end: target + 1 }) : (target + 1 >= total ? null : { end: target + 1 });
        schedule(true);
      }
      if (phone()) { setTab("line"); }
    } else if (kind === "rs" && lastLine) {
      // the route strip: the lens centred on that station (a fold: on the station next to the window)
      moveLens({ at: Number(id) });
    } else if (kind === "more") {
      openPop(ev);
    }
  }

  function onClick(ev) {
    if (dragging) { return; }
    const hit = ev.target.closest ? ev.target.closest("[data-k]") : null;
    if (!hit) { return; }
    ev.stopPropagation();
    activate(hit.getAttribute("data-k"), ev);
  }

  function onKey(ev) {
    const target = ev.target;
    if (target.getAttribute && (target.getAttribute("data-lens") || target.getAttribute("data-strip")) && lastLine) {
      if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
        // a step is the lens's stations (the route strip: one station); Shift: ten of them (as the
        // time bar's Shift takes a bigger step)
        const n = (ev.key === "ArrowLeft" ? -1 : 1) * (ev.shiftKey ? 10 : 1);
        moveLens(target.getAttribute("data-strip") ? { by: n } : { page: n });
      } else if (ev.key === "Home") {
        moveLens({ home: true });
      } else if (ev.key === "End") {
        lens = null;
        schedule(true);
      } else if (ev.key === "Enter" && selectedId()) {
        const pos = index.posOf(state.entityId, selectedId());
        if (pos >= 0) { moveLens({ at: pos }); }
      } else { return; }
      ev.preventDefault();
      ev.stopPropagation();
      return;
    }
    if ((ev.key === "Enter" || ev.key === " ") && target.getAttribute && target.getAttribute("data-k")) {
      ev.preventDefault();
      ev.stopPropagation();
      activate(target.getAttribute("data-k"), ev);
    }
  }

  // the lens drag: the box moves with the pointer (no layout while dragging, only the tab's count);
  // on release the lens takes the stations of the time its left edge stands for
  let dragging = false;
  let drag = null;
  function onDown(ev) {
    if (!ev.target.getAttribute || !ev.target.getAttribute("data-lens") || !lastLine || lastLine.empty || ev.button !== 0) { return; }
    const r = left.svg.getBoundingClientRect();
    const scale = lastLine.W / Math.max(1, r.width);
    drag = { x: ev.clientX, scale, plan: lastLine, moved: false, dx: 0 };
    left.svg.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  }
  function dragStart(p, dx) { return lensStartAt(index, p, p.lens.x + dx); }
  function onMove(ev) {
    if (!drag) { return; }
    const p = drag.plan;
    const dx = (ev.clientX - drag.x) * drag.scale;
    if (Math.abs(dx) > 2) { drag.moved = true; dragging = true; }
    if (!drag.moved) { return; }
    drag.dx = Math.max(p.xs - p.lens.x, Math.min(p.x1 - p.lens.x - p.lens.w, dx));
    // (the lens box and, over the now line, its tab and dates: two groups that move together)
    for (const g of left.svg.querySelectorAll(".tm-lens-g")) { g.setAttribute("transform", `translate(${Math.round(drag.dx * 2) / 2} 0)`); g.classList.add("is-dragging"); }
    const label = left.svg.querySelector(".tm-tab-full .tm-lens-text");
    if (label) { label.textContent = lensCountText(dragStart(p, drag.dx), p.lens.end - p.lens.start, p.lens.total); }
  }
  function onUp(ev) {
    if (!drag) { return; }
    try { left.svg.releasePointerCapture(ev.pointerId); } catch (e) { /* already released */ }
    const d = drag;
    drag = null;
    if (d.moved) { moveLens({ start: dragStart(d.plan, d.dx) }); } // the newest end follows the newest again
    window.setTimeout(() => { dragging = false; }, 0);
  }
  // the browser took the pointer (a scroll or a system gesture): the drag is dropped, the lens stays
  function onCancel(ev) {
    if (!drag) { return; }
    try { left.svg.releasePointerCapture(ev.pointerId); } catch (e) { /* already released */ }
    drag = null;
    for (const g of left.svg.querySelectorAll(".tm-lens-g")) { g.removeAttribute("transform"); g.classList.remove("is-dragging"); }
    const label = left.svg.querySelector(".tm-tab-full .tm-lens-text");
    if (label && lastLine) { label.textContent = lensTabText(lastLine); }
    window.setTimeout(() => { dragging = false; }, 0);
  }

  /* The "+N lines" popover: the subject's partners by shared stations; one becomes the lane. */
  function openPop() {
    if (!lastLine) { return; }
    clear(pop);
    const list = el("div", "transit-pop-list");
    // the user's lane is always drawn; the list offers the other partners
    for (const p of lastLine.partners.filter((x) => x.id !== "user" || lastLine.subjectId === "user").filter((x) => x.id !== lastLine.subjectId).slice(0, 8)) {
      const btn = el("button", "transit-pop-item", `${name(p.id)} · ${number(p.n)}`);
      btn.type = "button";
      btn.addEventListener("click", () => { lanePick = p.id; closePop(); schedule(true); });
      list.appendChild(btn);
    }
    pop.setAttribute("aria-label", lastLine.chip ? lastLine.chip.text : t("transit.pick_more"));
    pop.append(list, el("p", "transit-pop-note", t("transit.pick_more")));
    const chip = left.svg.querySelector(".tm-chip");
    const box = chip ? chip.getBoundingClientRect() : left.svg.getBoundingClientRect();
    const host = root.getBoundingClientRect();
    pop.style.left = `${Math.round(box.left - host.left)}px`;
    pop.style.top = `${Math.round(box.bottom - host.top + 6)}px`;
    pop.hidden = false;
    const first = pop.querySelector("button");
    if (first) { first.focus(); }
  }
  function closePop(returnFocus = true) {
    if (pop.hidden) { return; }
    pop.hidden = true;
    if (returnFocus) {
      const chip = left.svg.querySelector(".tm-chip");
      if (chip) { chip.focus({ preventScroll: true }); }
    }
  }
  pop.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); closePop(); }
  });
  pop.addEventListener("focusout", (ev) => { if (!pop.contains(ev.relatedTarget)) { closePop(false); } });
  const onOutside = (ev) => { if (!pop.hidden && !pop.contains(ev.target)) { closePop(false); } };
  document.addEventListener("pointerdown", onOutside, true);
  offs.push(() => document.removeEventListener("pointerdown", onOutside, true));

  for (const p of [left, right]) {
    p.svg.addEventListener("click", onClick);
    p.svg.addEventListener("keydown", onKey);
  }
  left.svg.addEventListener("pointerdown", onDown);
  left.svg.addEventListener("pointermove", onMove);
  left.svg.addEventListener("pointerup", onUp);
  left.svg.addEventListener("pointercancel", onCancel);

  /* The guide of this page, under its panes (a "How to read it" row on phones, tablets and beside a
     card): one short line for each kind of mark, its key drawn as the map draws it. */
  const GREEN = "#1D9E75"; // a sample line's colour
  const KEYS = [
    ["line", (g) => { sv("line", { x1: 2, y1: 5, x2: 34, y2: 5, stroke: GREEN, "stroke-width": 2.5, "stroke-linecap": "round" }, g); sv("line", { x1: 3, y1: 13, x2: 33, y2: 13, stroke: GREEN, "stroke-width": 6, "stroke-linecap": "round" }, g); }],
    ["stop", (g) => { sv("line", { x1: 0, y1: 9, x2: 20, y2: 9, stroke: GREEN, "stroke-width": 4 }, g); glyph(g, { glyph: "stop" }, 10, 9, GREEN); sv("rect", { x: 23, y: 4, width: 12, height: 10, rx: 2, fill: GREEN, "fill-opacity": 0.35, stroke: GREEN, "stroke-width": 1 }, g); }],
    ["interchange", (g) => { sv("line", { x1: 2, y1: 5, x2: 34, y2: 5, stroke: GREEN, "stroke-width": 3 }, g); sv("line", { x1: 2, y1: 13, x2: 34, y2: 13, stroke: "#D85A30", "stroke-width": 3 }, g); sv("rect", { x: 13, y: 1, width: 10, height: 16, rx: 5, class: "tm-surface-fill tm-outline-stroke", "stroke-width": 2 }, g); }],
    ["amber", (g) => { amberRow(g, 2, 7, 3, 9); }],
    ["assistant", (g) => { sv("rect", { x: 5, y: 7, width: 26, height: 5, fill: "none", stroke: GREY, "stroke-width": 1.2 }, g); }],
    ["past", (g) => { glyph(g, { glyph: "past" }, 9, 10, GREEN); sv("path", { d: "M17 8Q25 2 32 8M28.5 7.5L32 8L32.5 4.5", fill: "none", stroke: GREY, "stroke-width": 1.2, "stroke-dasharray": "4 2" }, g); }],
    ["marks", (g) => { glyph(g, { glyph: "doubt" }, 9, 9, GREEN); glyph(g, { glyph: "retract" }, 28, 9, GREEN); }],
  ];
  let legendFolded = false;
  function fillLegend() {
    clear(legend);
    legendFolded = Boolean(state.selection);
    paneRoles();
    const body = el("ul", "transit-legend-rows");
    for (const [row, draw] of KEYS) {
      const item = el("li", "transit-legend-item");
      draw(sv("svg", { width: 36, height: 18, viewBox: "0 0 36 18", "aria-hidden": "true", focusable: "false", class: "transit-legend-key" }, item));
      item.appendChild(el("span", "", t("transit.legend." + row)));
      body.appendChild(item);
    }
    if (compactLegend() || state.selection) {
      const details = el("details", "transit-legend-fold");
      const toggle = el("summary", "", t("legend.toggle"));
      // On a phone the open guide hides the assistant button: if it had the focus, this control takes it.
      toggle.addEventListener("click", () => { if (phone() && document.activeElement?.matches(".u-fab")) { toggle.focus(); } });
      details.appendChild(toggle);
      details.appendChild(body);
      legend.appendChild(details);
    } else {
      legend.appendChild(body);
    }
    tabLine.textContent = t("transit.tab.line");
    tabSys.textContent = t("transit.tab.system");
  }

  /* The debug hook (#debug=1 only): what the screenshot tool checks against the budget. */
  function exposeDebug() {
    window.__qmu_transit = () => {
      const ln = lastLine;
      const sy = lastSys || { items: [], arms: [], corridor: null, others: null };
      if (!ln) { return null; }
      const plates = ln.stations.filter((s) => s.mode === "named").map((s) => s.plate.box);
      let overlaps = 0;
      for (let i = 0; i < plates.length; i++) {
        for (let j = i + 1; j < plates.length; j++) {
          const a = plates[i];
          const b = plates[j];
          if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) { overlaps += 1; }
        }
      }
      const lensL = ln.lens.x;
      const lensR = ln.lens.x + ln.lens.w;
      const outside = plates.filter((b) => b.x < lensL || b.x + b.w > lensR).length;
      const cut = plates.filter((b) => b.x < 0 || b.x + b.w > ln.W || b.y < 0 || b.y + b.h > ln.H).length;
      const inLens = ln.stations.filter((s) => s.side === 0);
      // a name away from its own station (another station stands nearer it), and names of 3 lines or more
      const misplaced = inLens.filter((s) => s.plate && ownerOf(s.plate.box, inLens) !== s).length;
      const tall = inLens.filter((s) => s.plate && s.plate.lines.length >= 3).length;
      // a memory named both in the magnifier and on the system map
      const lensNamed = new Set(inLens.filter((s) => s.plate).map((s) => s.id));
      const systemRepeats = sy.items.filter((i) => i.plate && lensNamed.has(i.id)).length;
      return {
        named: plates.length, systemNamed: sy.items.filter((i) => i.plate).length + (sy.corridor && sy.corridor.plate ? 1 : 0),
        bars: ln.stations.filter((s) => s.mode === "bar" && s.side !== 0).length,
        dots: ln.stations.filter((s) => s.mode === "dot").length,
        cutNames: ln.stations.filter((s) => s.plate && s.plate.cut).length,
        misplaced, tall, systemRepeats,
        systemCut: sy.items.filter((i) => i.plate && i.plate.lines.some((l) => l.endsWith("…"))).length
          + (sy.corridor && sy.corridor.plate && sy.corridor.plate.cut ? 1 : 0),
        systemFoldsOfOne: sy.items.filter((i) => i.kind === "fold" && i.n === 1).length,
        foldsOfOne: ln.folds.filter((f) => f.n === 1).length,
        arcInFold: ln.arc ? [ln.arc.from, ln.arc.to].filter((id) => { const s = ln.stations.find((x) => x.id === id); return !s || s.mode === "fold"; }).length : 0,
        platePx: ln.platePx, notes: lastTrace,
        lensBars: inLens.filter((s) => s.mode === "bar").length, lensBlank: inLens.filter((s) => s.mode === "fold").length,
        folds: ln.folds.length, folded: ln.folds.reduce((n, f) => n + f.n, 0), lines: ln.lines.length, arms: sy.arms.length,
        arcs: ln.arc ? 1 : 0, overlaps, cut, outside, stations: ln.lens.total, subject: ln.subjectId, page: ln.page,
        lens: { x: ln.lens.x, w: ln.lens.w, start: ln.lens.start, end: ln.lens.end, follows: ln.lens.follows },
        others: sy.others ? sy.others.n : 0, theme,
        sealsMax: Math.max(0, ...ln.stations.filter((s) => s.plate && s.plate.rows.seals).map((s) => s.plate.rows.seals.items.length)),
        laneMeets: ln.lines.filter((l) => l.role !== "trunk").map((l) => l.spurs.length),
      };
    };
    window.__qmu_transit_plan = () => lastLine;
    // drawn and at rest: no frame asked for and no standstill to come (the screenshot tool waits for it)
    window.__qmu_transit_idle = () => !raf && !restTimer;
    // the median time of n structural renders (both panes planned and drawn), in ms
    window.__qmu_transit_time = (n = 5) => {
      const times = [];
      for (let i = 0; i < n; i++) {
        const t0 = performance.now();
        full = true;
        lastSysKey = "";
        render();
        times.push(performance.now() - t0);
      }
      times.sort((a, b) => a - b);
      return { median: Math.round(times[n >> 1] * 10) / 10, max: Math.round(times[n - 1] * 10) / 10 };
    };
  }

  /* Wiring ---------------------------------------------------------------------------- */

  offs.push(state.on("entity", () => { closePop(false); fillLegend(); schedule(true); }));
  // time stands still: a following lens's pages are counted from here on (a new layout only when
  // that changes them: a play paused or a scrub ended halfway through a lens page)
  function settle() {
    window.clearTimeout(restTimer);
    restTimer = 0;
    if (state.playing || restT === state.time) { return; }
    const was = index.countBy(state.entityId, restT);
    restT = state.time;
    if (was !== index.countBy(state.entityId, restT)) { schedule(true); }
  }
  function rest() {
    window.clearTimeout(restTimer);
    restTimer = state.playing || restT === state.time ? 0 : window.setTimeout(settle, REST_MS);
  }
  offs.push(state.on("time", () => {
    window.clearTimeout(restTimer);
    if (shown) { schedule(false); } else { settle(); }
  }));
  offs.push(state.on("play", () => { if (!state.playing) { settle(); } }));
  offs.push(() => window.clearTimeout(restTimer));
  offs.push(state.on("select", (sel) => {
    if (Boolean(sel) !== legendFolded) { fillLegend(); }
    reveal = sel && sel.kind === "memory" ? sel.id : null;
    if (sel) { measureSizes(); dockCard(); }
    schedule(true);
    if (!sel && opener && shown) { // the card closed: focus goes back to the station that opened it
      const key = opener;
      opener = null;
      window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
        const node = root.querySelector(`[data-k="${CSS.escape(key)}"]`);
        if (node) { node.focus({ preventScroll: true }); }
      }));
    }
  }));
  offs.push(state.on("lang", () => {
    fillTexts();
    widths.clear();
    index.seals = sealsFor(index, env);
    fillLegend();
    lastSysKey = "";
    schedule(true);
  }));
  offs.push(state.on("motion", () => { root.classList.toggle("is-reduced", state.reducedMotion); }));
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
  const onTheme = () => { applyTheme(); lastSysKey = ""; schedule(true); };
  const onStorage = (ev) => { if (ev.key === THEME_KEY) { onTheme(); } };
  window.addEventListener("storage", onStorage);
  offs.push(() => window.removeEventListener("storage", onStorage));
  if (media && media.addEventListener) {
    media.addEventListener("change", onTheme);
    offs.push(() => media.removeEventListener("change", onTheme));
  }
  let wasWidth = `${phone()}|${compactLegend()}`;
  const observer = new ResizeObserver(() => {
    const now = `${phone()}|${compactLegend()}`;
    if (now !== wasWidth) { wasWidth = now; fillLegend(); }
    measureSizes();
    dockCard();
    schedule(true);
  });
  observer.observe(left.section);
  observer.observe(right.section);
  root.classList.toggle("is-reduced", state.reducedMotion);
  applyTheme();
  fillLegend();
  setTab("line");

  /* Where a memory's station is drawn (its glyph's middle), in page px; null when the map shows no
     station for it now. A memory on both panes: the station nearest `near` (together.js). */
  function memoryPoint(id, near) {
    if (!shown) { return null; }
    let best = null;
    let bestD = Infinity;
    for (const g of root.querySelectorAll(`[data-k="${CSS.escape("m:" + id)}"]`)) {
      const mark = g.querySelector("circle, rect, path, polygon") || g;
      const r = mark.getBoundingClientRect();
      if (!r.width && !r.height) { continue; } // a pane the phone does not show
      const p = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      const d = near ? Math.hypot(p.x - near.x, p.y - near.y) : 0;
      if (d < bestD) { best = p; bestD = d; }
    }
    return best;
  }

  return {
    memoryPoint,
    show() {
      shown = true;
      applyTheme();
      if (firstShow) {
        firstShow = false;
        // opened on the user with no subject asked for: the subject with the most memories by T
        const hash = new URLSearchParams(window.location.hash.replace(/^#/, ""));
        if (state.entityId === "user" && !hash.get("entity") && hash.get("view") === "transit") {
          const best = index.ranked.map((s) => ({ s, n: index.countBy(s.id, state.time) }))
            .filter((x) => x.n > 0).sort((a, b) => b.n - a.n || a.s.rank - b.s.rank)[0];
          if (best) { state.setEntity(best.s.id); }
        }
      }
      full = true;
      lastSysKey = "";
      measureSizes();
      dockCard();
      render();
      // a card already open (from another view) docks again once the panes are laid out
      window.requestAnimationFrame(() => { if (shown) { measureSizes(); dockCard(); } });
      window.requestAnimationFrame(() => window.requestAnimationFrame(() => state.markReady("transit")));
    },
    hide() {
      shown = false;
      if (raf) { window.cancelAnimationFrame(raf); raf = 0; }
      closePop(false);
      delete document.body.dataset.transitTheme;
      dockCard();
    },
    resize() { measureSizes(); schedule(true); },
    dispose() {
      this.hide();
      observer.disconnect();
      offs.forEach((off) => off());
      root.remove();
    },
  };
}
