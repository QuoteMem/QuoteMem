/* QuoteMem memory universe: the shell. It loads the user's memories, owns the shared state,
   the top bar, the time bar, the card panel, the hover label and the URL hash, and hands
   the state to the three views. */

import { t, tn, applyLang, getLang, onLang, formatDate, number } from "./i18n.js";
import { hasWebGL, DAY, PALETTE, PICK_MAX, PLAY_DAYS_PER_SECOND } from "./common.js";
import { renderCard } from "./card.js";
import { wireSound } from "./sound.js";
import { loadGraph, readMark, graphDigest, LoadError } from "./data.js";
import { SKIN, TWOS, COMIC, switchSkin } from "./skin.js";

const VIEW_MODULES = { // in the tabs' order: wide to close
  web: () => import("./web.js"),
  universe: () => import("./universe.js"),
  transit: () => import("./transit.js"),
};
const MODE_KEY = "quotemem.universe.mode"; // this viewer's last Universe mode (2D or 3D)
const WEB_MODE_KEY = "quotemem.web.mode"; // this viewer's last Memory web mode (2D or 3D)
const LANG_KEY = "quotemem.universe.lang"; // this viewer's language on this page
const CONSOLE_LANG_KEY = "quotemem.console.lang"; // the console's language (the same "en" / "zh" values)
const CHANGED_KEY = "quotemem.console.changed"; // the console writes a time here after an Add, a forget or a user's deletion
const MARK_POLL_MS = 30000; // how often a visible page asks whether a forget happened elsewhere
const LONG_HIDDEN_MS = 60000; // hidden at least this long: read the graph again and compare
const $ = (id) => document.getElementById(id);

/* Data index ----------------------------------------------------------------- */

const LABEL_MAX = 40; // graphemes in a planet's label; the card shows the full name
const UNNAMED = { person: "entity.unnamed.person", pet: "entity.unnamed.pet", project: "entity.unnamed.project" };
const graphemes = (() => {
  try {
    const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
    return (text) => Array.from(seg.segment(text), (s) => s.segment);
  } catch (e) { return (text) => Array.from(text); }
})();
function cut(text, max = LABEL_MAX) {
  const parts = graphemes(text);
  return parts.length > max ? parts.slice(0, max - 1).join("") + "…" : text;
}
// A name inside a longer line (an ordinal, a count, a type, another name) is a bidi isolate
// (FSI … PDI): a right-to-left name keeps what follows it, and its own ellipsis, in their place.
const isolate = (text) => "\u2068" + text + "\u2069";

/* The views' index over the adapted data. Tolerant of what real stores hold: an anchor the
   graph does not list gets a nameless stand-in, a memory without anchors belongs to the user,
   and a label is never a raw id (nameless entities are "A person", "A pet" ...; equal labels
   get " · 2", " · 3" in order of first mention; long ones are cut). Ids stay the identity:
   nothing is keyed on name text. */
function indexData(raw) {
  const entities = [];
  const entityById = new Map();
  const add = (e) => { entities.push(e); entityById.set(e.id, e); };
  raw.entities.forEach((e) => { if (!entityById.has(e.id)) { add(e); } });
  if (!entityById.has("user")) {
    const user = { id: "user", type: "user", names: [] };
    entities.unshift(user);
    entityById.set("user", user);
  }
  const memories = raw.memories.slice().sort((a, b) => a.created_at_ms - b.created_at_ms || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  for (const m of memories) {
    if (typeof m.entity_id !== "string" || !m.entity_id) { m.entity_id = "user"; }
    const about = [];
    for (const id of m.about_entity_ids || []) {
      if (typeof id === "string" && id && id !== m.entity_id && !about.includes(id)) { about.push(id); }
    }
    m.about_entity_ids = about;
    for (const id of anchors(m)) {
      if (!entityById.has(id)) { add({ id, type: "other", names: [] }); }
    }
  }
  const memoryById = new Map(memories.map((m) => [m.id, m]));
  const byEntity = new Map(entities.map((e) => [e.id, []]));
  for (const m of memories) {
    for (const id of anchors(m)) { byEntity.get(id).push(m); }
  }
  function anchors(m) { return [m.entity_id, ...m.about_entity_ids]; }
  function primaryEntry(e) { return e.names.find((n) => n.kind === "name") || e.names[0] || null; }
  function primaryText(e) { const n = primaryEntry(e); return n ? n.name : null; }

  let labels = null; // per language: each entity's base label, ordinal suffix and cut label
  function labelsNow() {
    const lang = getLang();
    if (labels && labels.lang === lang) { return labels; }
    const base = new Map();
    const groups = new Map();
    entities.forEach((e, k) => {
      const name = primaryText(e);
      const text = e.id === "user" ? t("entity.you") : name !== null ? name : t(UNNAMED[e.type] || "entity.unnamed.other");
      base.set(e.id, text);
      if (e.id === "user") { return; }
      const key = text.normalize("NFC").toLowerCase();
      if (!groups.has(key)) { groups.set(key, []); }
      const mine = byEntity.get(e.id);
      groups.get(key).push({ id: e.id, k, first: mine.length ? mine[0].created_at_ms : Infinity });
    });
    const suffix = new Map();
    groups.forEach((list) => {
      if (list.length < 2) { return; }
      list.sort((a, b) => a.first - b.first || a.k - b.k);
      list.forEach((x, i) => { if (i) { suffix.set(x.id, ` · ${i + 1}`); } });
    });
    labels = { lang, base, suffix, shown: new Map(), short: new Map() };
    return labels;
  }
  function fullName(id) {
    const L = labelsNow();
    return L.base.has(id) ? isolate(L.base.get(id)) + (L.suffix.get(id) || "") : isolate(t("entity.unnamed.other"));
  }
  // max: a shorter cut for a crowded place (the tube's names), else LABEL_MAX graphemes
  function displayName(id, max = LABEL_MAX) {
    const L = labelsNow();
    if (!L.base.has(id)) { return isolate(t("entity.unnamed.other")); }
    const cache = max === LABEL_MAX ? L.shown : L.short;
    const key = max === LABEL_MAX ? id : `${max}:${id}`;
    let text = cache.get(key);
    if (text === undefined) {
      text = isolate(cut(L.base.get(id), max)) + (L.suffix.get(id) || "");
      cache.set(key, text);
    }
    return text;
  }
  // The entity's own name, cut for a label (the user's name, not "You"); a stand-in when nameless.
  function primaryName(e) {
    const name = primaryText(e);
    if (e.id !== "user") { return displayName(e.id); }
    return isolate(name !== null ? cut(name) : t("entity.you"));
  }
  function partners(id, at = Infinity) {
    const out = new Map();
    for (const m of byEntity.get(id) || []) {
      if (m.created_at_ms > at) { continue; }
      for (const other of anchors(m)) {
        if (other !== id) { out.set(other, (out.get(other) || 0) + 1); }
      }
    }
    return out;
  }
  function findEntity(text) {
    if (!text) { return null; }
    if (entityById.has(text)) { return text; }
    const norm = text.trim().toLowerCase();
    const hit = entities.find((e) => e.names.some((n) => n.name.toLowerCase() === norm));
    return hit ? hit.id : null;
  }
  return {
    raw, entities, memories,
    range: { from: raw.range.from_ms, to: raw.range.to_ms },
    now: raw.now_ms,
    entity: (id) => entityById.get(id) || null,
    memory: (id) => memoryById.get(id) || null,
    anchors,
    memoriesOf: (id) => byEntity.get(id) || [],
    displayName, primaryName, primaryText, fullName, partners, findEntity,
  };
}

/* Shared state ---------------------------------------------------------------- */

function createState(data) {
  const handlers = new Map();
  const motion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const state = {
    data,
    view: "web",        // the first tab: a hash without a view opens it
    universeMode: "2d", // the Universe view's mode: "2d" (one flat plane, the default) or "3d" (the tube of time)
    webMode: "3d",      // the Memory web's mode: "3d" (the free orbit, the default) or "2d" (the web seen straight from above)
    entityId: "user",
    time: data.now,
    granularity: "day",
    moment: null,
    selection: null,
    picks: [],          // planets picked in sequence, oldest first: [{id, slot}] (slot: its colour, PALETTE.pick)
    playing: false,
    options: { quality: "auto", debug: false, intro: true, grain: true },
    reducedMotion: Boolean(motion && motion.matches),
    get lang() { return getLang(); },
    i18n: { t, tn, formatDate },

    on(event, fn) {
      if (!handlers.has(event)) { handlers.set(event, new Set()); }
      handlers.get(event).add(fn);
      return () => handlers.get(event).delete(fn);
    },
    emit(event, payload) {
      (handlers.get(event) || []).forEach((fn) => {
        try { fn(payload); } catch (err) { console.error(err); }
      });
    },
    setView(view) {
      if (!Object.hasOwn(VIEW_MODULES, view) || (svgOnly && view !== "transit")) { return; }
      if (view === state.view) { return; }
      state.view = view;
      state.emit("view", view);
    },
    setUniverseMode(mode) {
      if ((mode !== "2d" && mode !== "3d") || mode === state.universeMode) { return; }
      state.universeMode = mode;
      try { window.localStorage.setItem(MODE_KEY, mode); } catch (e) { /* storage may be blocked */ }
      state.emit("umode", mode);
    },
    setWebMode(mode) {
      if ((mode !== "2d" && mode !== "3d") || mode === state.webMode) { return; }
      state.webMode = mode;
      try { window.localStorage.setItem(WEB_MODE_KEY, mode); } catch (e) { /* storage may be blocked */ }
      state.emit("wmode", mode);
    },
    setEntity(id) {
      if (!data.entity(id) || id === state.entityId) { return; }
      state.entityId = id;
      state.emit("entity", id);
    },
    setTime(ms) {
      const clamped = Math.max(data.range.from, Math.min(data.range.to, Math.round(ms)));
      if (clamped === state.time) { return; }
      state.time = clamped;
      state.moment = momentOf(clamped, state.granularity, data.now);
      state.emit("time", clamped);
    },
    setGranularity(g) {
      if (!["year", "month", "day"].includes(g) || g === state.granularity) { return; }
      state.granularity = g;
      state.moment = momentOf(state.time, g, data.now);
      state.emit("moment", state.moment);
      state.emit("time", state.time);
    },
    select(selection) {
      const next = selection && selection.id ? { kind: selection.kind, id: selection.id } : null;
      if (next && next.kind === "memory" && !data.memory(next.id)) { return; }
      if (next && next.kind === "entity" && !data.entity(next.id)) { return; }
      state.selection = next;
      state.emit("select", next);
    },
    // Picking planets in sequence. A pick keeps its colour slot while it
    // stays picked; a fifth pick drops the oldest (whose slot it takes).
    pickSlot(id) { const p = state.picks.find((x) => x.id === id); return p ? p.slot : -1; },
    pickColor(id) { const slot = state.pickSlot(id); return slot >= 0 ? PALETTE.pick[slot] : null; },
    togglePick(id) {
      if (!data.entity(id)) { return false; }
      if (state.pickSlot(id) >= 0) { state.removePick(id); return false; }
      let list = state.picks.slice();
      if (list.length >= PICK_MAX) { list = list.slice(1); }
      let slot = 0;
      while (list.some((p) => p.slot === slot)) { slot += 1; }
      list.push({ id, slot });
      state.picks = list;
      state.emit("picks", list);
      return true;
    },
    removePick(id) {
      if (state.pickSlot(id) < 0) { return; }
      state.picks = state.picks.filter((p) => p.id !== id);
      state.emit("picks", state.picks);
      const sel = state.selection;
      if (sel && sel.kind === "entity" && sel.id === id) { // the card moves to the latest pick left
        const last = state.picks[state.picks.length - 1];
        state.select(last ? { kind: "entity", id: last.id } : null);
      }
    },
    clearPicks() {
      if (!state.picks.length) { return; }
      const sel = state.selection;
      const wasPick = sel && sel.kind === "entity" && state.pickSlot(sel.id) >= 0;
      state.picks = [];
      state.emit("picks", state.picks);
      if (wasPick) { state.select(null); }
    },
    // What clicking a planet does in either view: it joins the picks and its card opens (the
    // card shows the planet clicked last); clicking a picked planet again drops it.
    clickPlanet(id) {
      if (state.togglePick(id)) { state.select({ kind: "entity", id }); return true; }
      return false;
    },
    markReady(view) {
      if (view === state.view) { document.body.dataset.ready = "1"; state.emit("ready", view); }
    },
  };
  state.moment = momentOf(state.time, state.granularity, data.now);
  if (motion && motion.addEventListener) {
    motion.addEventListener("change", (ev) => { state.reducedMotion = ev.matches; state.emit("motion", ev.matches); });
  }
  return state;
}

/* The moment of the Web view: a whole year, month or day; `at` is when its status and
   strength are read (the moment's end, but never later than the data's "now"). */
export function momentOf(ms, granularity, now) {
  const d = new Date(ms);
  let from;
  let to;
  if (granularity === "year") {
    from = new Date(d.getFullYear(), 0, 1);
    to = new Date(d.getFullYear() + 1, 0, 1);
  } else if (granularity === "month") {
    from = new Date(d.getFullYear(), d.getMonth(), 1);
    to = new Date(d.getFullYear(), d.getMonth() + 1, 1);
  } else {
    from = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    to = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1);
  }
  const end = to.getTime() - 1;
  return { granularity, from: from.getTime(), to: end, at: Math.min(end, now) };
}

/* URL hash: view, mode, wmode, entity, t, g, sel, lang, legend ------------------------- */

function readHash() {
  const out = {};
  new URLSearchParams(window.location.hash.replace(/^#/, "")).forEach((v, k) => { out[k] = v; });
  return out;
}

function isoDay(ms) {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function parseDay(text) {
  const m = /^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?$/.exec(text || "");
  if (!m) { return null; }
  return new Date(Number(m[1]), m[2] ? Number(m[2]) - 1 : 11, m[3] ? Number(m[3]) : (m[2] ? 28 : 31), 12).getTime();
}

/* Boot ------------------------------------------------------------------------- */

function readStore(key) {
  try { return window.localStorage.getItem(key); } catch (e) { return null; } // storage may be blocked
}

/* The language: the hash, else the console's choice, else this page's last one, else the
   browser's. The toggle keeps the console and this page in step (both use "en" and "zh"). */
function wireLang(hash) {
  let lang = hash.lang || null;
  for (const key of [CONSOLE_LANG_KEY, LANG_KEY]) {
    if (!lang) { const saved = readStore(key); lang = saved === "en" || saved === "zh" ? saved : null; }
  }
  if (!lang) { lang = (navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en"; }
  applyLang(lang);
  updateTitle();
  onLang(() => {
    try {
      window.localStorage.setItem(LANG_KEY, getLang());
      window.localStorage.setItem(CONSOLE_LANG_KEY, getLang());
    } catch (e) { /* storage may be blocked */ }
    updateTitle();
  });
  $("lang-toggle").addEventListener("click", () => applyLang(getLang() === "zh" ? "en" : "zh"));
  // the look: cosmos or comic (skin.js); choosing the other one reloads the page. It sits with the
  // shown view's own controls (showView moves it there), not among the view tabs.
  document.querySelectorAll("#skin-switch [data-skin]").forEach((btn) => {
    btn.setAttribute("aria-checked", String(btn.dataset.skin === SKIN));
    btn.classList.toggle("is-on", btn.dataset.skin === SKIN);
    btn.addEventListener("click", () => switchSkin(btn.dataset.skin));
  });
}

let titleView = "web";
function updateTitle(view) {
  if (view) { titleView = view; }
  document.title = `QuoteMem · ${t(Object.hasOwn(VIEW_MODULES, titleView) ? "view." + titleView : "view.universe")}`;
}

/* The full-screen states instead of the views: no memories yet, signed out, or a failed load
   (without WebGL the transit map opens instead). Their texts carry data-i18n, so the language
   toggle still works on them. */
function showState(kind) {
  const screen = $("screen");
  const line = $("screen-line");
  const sub = $("screen-sub");
  const link = $("screen-link");
  const keys = {
    empty: ["empty.title", "empty.line"],
    data: ["error.data", null],
    session: [null, null],
  }[kind];
  while (line.firstChild) { line.removeChild(line.firstChild); }
  line.removeAttribute("data-i18n");
  if (keys[0]) {
    line.dataset.i18n = keys[0];
    line.textContent = t(keys[0]);
  } else { // signed out: the line is the way back to the console's sign-in
    const a = document.createElement("a");
    a.className = "screen-signin";
    a.href = "../";
    a.dataset.i18n = "error.session";
    a.textContent = t("error.session");
    line.appendChild(a);
  }
  sub.removeAttribute("data-i18n");
  sub.hidden = !keys[1];
  if (keys[1]) { sub.dataset.i18n = keys[1]; sub.textContent = t(keys[1]); }
  link.hidden = kind === "session";
  screen.classList.toggle("is-error", kind !== "empty");
  screen.hidden = false;
  document.body.dataset.state = kind;
  document.body.dataset.ready = "1";
}

/* Quiet lines under the caption: a truncated graph, and whose memories these are when the
   store holds more than one user. */
function wireNotices(loaded) {
  const note = $("caption-note");
  const fill = () => {
    const lines = [];
    if (loaded.data.truncated) { lines.push(t("notice.truncated", { count: number(loaded.data.memories.length) })); }
    if (loaded.users > 1) { lines.push(t("notice.user", { user: loaded.user })); }
    note.textContent = lines.join(" · ");
    note.hidden = !lines.length;
  };
  fill();
  onLang(fill);
}

/* Refresh is a reload. Forgotten text leaves the screen at once, even if the reload fails. */
let reloading = false;
function clearAndReload() {
  if (reloading) { return; }
  reloading = true;
  const empty = (node) => { while (node.firstChild) { node.removeChild(node.firstChild); } };
  ["view-universe", "view-web", "view-transit"].forEach((id) => { $(id).hidden = true; });
  const panel = $("card-panel");
  empty(panel);
  panel.hidden = true;
  document.body.classList.remove("has-card");
  empty($("picks"));
  $("picks").hidden = true;
  empty($("entity-select"));
  document.querySelectorAll(".gesture-hint").forEach((node) => node.remove());
  const line = $("screen-line");
  empty(line);
  line.dataset.i18n = "app.loading";
  line.textContent = t("app.loading");
  $("screen-sub").hidden = true;
  $("screen-link").hidden = true;
  $("screen").classList.remove("is-error");
  $("screen").hidden = false;
  document.body.dataset.ready = "0";
  window.location.reload();
}

/* Reload when what was loaded may be stale: another console tab changed the store (the storage
   signal), the page comes back from the back/forward cache or into view, a forget happened
   anywhere (the forget mark, read every 30 s while visible), or, after a long time hidden, the
   graph itself reads differently. */
function watchChanges(loaded) {
  const atLoad = readStore(CHANGED_KEY);
  const mark = loaded.data.forget_mark;
  let busy = false;
  let hiddenAt = document.visibilityState === "hidden" ? Date.now() : 0;
  async function check(full) {
    if (reloading || busy) { return; }
    busy = true;
    try {
      if (readStore(CHANGED_KEY) !== atLoad) { clearAndReload(); return; }
      const now = await readMark(loaded.user);
      if (now !== undefined && now !== mark) { clearAndReload(); return; }
      if (full) {
        const again = await graphDigest(loaded.user).catch(() => null);
        if (again && again !== loaded.digest) { clearAndReload(); }
      }
    } finally { busy = false; }
  }
  window.addEventListener("storage", (ev) => {
    if (ev.key === null || (ev.key === CHANGED_KEY && ev.newValue !== atLoad)) { clearAndReload(); }
  });
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) { check(false); } });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { hiddenAt = Date.now(); return; }
    const long = hiddenAt > 0 && Date.now() - hiddenAt >= LONG_HIDDEN_MS;
    hiddenAt = 0;
    check(long);
  });
  window.setInterval(() => { if (document.visibilityState === "visible") { check(false); } }, MARK_POLL_MS);
}

async function boot() {
  // the comic skin's stylesheet before any label is measured (comic.js is already loaded by then)
  if (COMIC) { (await import("./comic.js")).ensureComicStyles(); }
  const hash = readHash();
  if (Object.hasOwn(VIEW_MODULES, hash.view || "")) { titleView = hash.view; }
  wireLang(hash);

  let loaded;
  try {
    loaded = await loadGraph();
  } catch (err) {
    showState(err instanceof LoadError && err.kind === "session" ? "session" : "data");
    return;
  }
  watchChanges(loaded);
  if (!loaded.data.memories.length || !loaded.data.range) { showState("empty"); return; }
  wireNotices(loaded);
  const data = indexData(loaded.data);
  const state = createState(data);
  const debug = hash.debug === "1";
  const bench = debug && hash.bench === "1"; // the smoothness pass runs only under #debug=1
  if (debug) { window.__quotemem_universe = state; } // #debug=1 only: for debugging and the screenshot tool; never data entry

  const webgl = hasWebGL();
  // without WebGL only the transit map (plain SVG) can be drawn: it opens instead of a fallback screen
  svgOnly = !webgl;

  // Initial state from the hash.
  if (Object.hasOwn(VIEW_MODULES, hash.view || "")) { state.view = hash.view; }
  if (svgOnly) {
    state.view = "transit";
    // the URL says what is shown (and the transit map's first show reads it to pick its subject)
    if (hash.view !== "transit") {
      const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
      params.set("view", "transit");
      window.history.replaceState(null, "", "#" + params.toString());
    }
    // the 3D views' tabs stay, disabled, with the reason
    const reason = () => ["universe", "web"].forEach((v) => { $("tab-" + v).title = t("fallback.title"); });
    ["universe", "web"].forEach((v) => { $("tab-" + v).disabled = true; });
    reason();
    onLang(reason);
  }
  let mode = hash.mode || null; // the Universe's mode: the hash, else this viewer's last choice, else 2D
  try { mode = mode || window.localStorage.getItem(MODE_KEY); } catch (e) { /* storage may be blocked */ }
  if (mode === "2d" || mode === "3d") { state.universeMode = mode; }
  let wmode = hash.wmode || null; // the Memory web's mode: the hash, else this viewer's last choice, else 3D
  try { wmode = wmode || window.localStorage.getItem(WEB_MODE_KEY); } catch (e) { /* storage may be blocked */ }
  if (wmode === "2d" || wmode === "3d") { state.webMode = wmode; }
  const entity = data.findEntity(hash.entity);
  if (entity) { state.entityId = entity; }
  if (["year", "month", "day"].includes(hash.g)) { state.granularity = hash.g; }
  if (["auto", "high", "medium", "low"].includes(hash.q)) { state.options.quality = hash.q; }
  state.options.debug = hash.debug === "1";
  state.options.intro = hash.intro !== "0";
  state.options.grain = hash.grain !== "0";
  const day = parseDay(hash.t);
  if (day !== null) { state.time = Math.max(data.range.from, Math.min(data.range.to, day)); }
  if (hash.sel) {
    const colon = hash.sel.indexOf(":");
    const kind = hash.sel.slice(0, colon);
    const id = hash.sel.slice(colon + 1);
    const sel = { kind: kind === "e" ? "entity" : "memory", id: kind === "e" ? (data.findEntity(id) || id) : id };
    if ((sel.kind === "entity" && data.entity(sel.id)) || (sel.kind === "memory" && data.memory(id))) { state.selection = sel; }
    // A memory opened from the table (sel=m:<id> alone): its primary anchor at the time it was told.
    const m = sel.kind === "memory" ? data.memory(id) : null;
    if (m && !entity) { state.entityId = m.entity_id; }
    if (m && day === null) { state.time = Math.max(data.range.from, Math.min(data.range.to, m.created_at_ms)); }
  }
  state.moment = momentOf(state.time, state.granularity, data.now);

  if (hash.picks) { // "picks=<id or name>,<id or name>" (in pick order, at most PICK_MAX)
    for (const text of hash.picks.split(",").slice(-PICK_MAX)) {
      const id = data.findEntity(text);
      if (id && state.pickSlot(id) < 0) { state.picks.push({ id, slot: state.picks.length }); }
    }
  }
  wireTopbar(state);
  wireTimebar(state);
  wireCard(state);
  wirePicks(state);
  wireLegend(state, hash.legend === "1");
  wireKeys(state);
  sound = wireSound(state, $("sound-toggle"), t); // the cosmic soundscape: off by default (sound.js)
  wireHash(state);
  if (webgl && !bench) { wireHint(state, hash.hint === "1"); }
  onLang(() => {
    state.emit("lang", getLang());
  });

  await showView(state, state.view);
  $("screen").hidden = true;
  if (bench && webgl) {
    // #debug=1&bench=1: the scripted smoothness pass on this machine's GPU (a private dev module).
    try {
      const { runBench } = await import("./bench.js");
      window.setTimeout(() => runBench(state, () => (views[state.view] ? views[state.view].stage : null),
        (on) => (on ? startPlay(state) : stopPlay(state))), 1500);
    } catch (err) { /* the bench module ships only with the dev tooling */ }
  }
  state.on("view", (v) => { showView(state, v); });
}

/* Views ------------------------------------------------------------------------ */

let sound = null; // the soundscape's control (M toggles it)
let svgOnly = false; // no WebGL: the transit map alone
const views = {};
let shownOnce = false;

/* Switching views: the entering view fades in from the dark while its camera arrives (a short
   fly-in, shorter than the first-load intro). The first view of a visit plays the full intro. */
async function showView(state, name) {
  // a look button with focus (keys 1/2/3 pressed there) keeps it when the switch moves below;
  // noted now, before hiding the old view blurs it
  const lookFocus = $("skin-switch").contains(document.activeElement) ? document.activeElement : null;
  document.body.dataset.view = name;
  fitTopbar(); // a view's stylesheet may change the bar
  updateTitle(name);
  document.body.dataset.ready = "0";
  const arriving = shownOnce;
  shownOnce = true;
  for (const other of Object.keys(VIEW_MODULES)) {
    const section = $("view-" + other);
    const active = other === name;
    section.hidden = !active;
    $("tab-" + other).setAttribute("aria-selected", String(active));
    if (!active && views[other]) { views[other].hide(); }
  }
  updateCaption(state);
  const first = !views[name];
  if (first) {
    const mod = await VIEW_MODULES[name]();
    views[name] = mod.create($("view-" + name), state);
  }
  if (state.view !== name) { return; }
  const section = $("view-" + name);
  // the look switch sits at the head of the shown view's own controls (the transit map has none)
  const controls = section.querySelector(".u-controls");
  if (controls) {
    controls.prepend($("skin-switch"));
    if (lookFocus) { lookFocus.focus({ preventScroll: true }); }
  }
  section.classList.remove("is-entering");
  if (arriving && !state.reducedMotion) {
    void section.offsetWidth; // restart the fade
    section.classList.add("is-entering");
  }
  views[name].show({ arrive: arriving });
  views[name].resize();
  if (!first) { state.markReady(name); } // a view shown again is ready at once (its first frame is long past)
}

/* First-load hint: how to move around, shown once the intro has landed; gone on the first
   drag, wheel or key, or after a while. Built with createElement/textContent (CSP). */
function wireHint(state, force) {
  if (!force && (!state.options.intro || state.options.debug)) { return; } // #hint=1 forces it (stills, the tour)
  const coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
  const hint = document.createElement("div");
  hint.className = "gesture-hint";
  hint.setAttribute("data-label-avoid", ""); // labels keep clear of it while it is up
  hint.setAttribute("role", "status");
  const SVG = "http://www.w3.org/2000/svg";
  const icon = (d) => {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "icon");
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
    return svg;
  };
  const items = [
    ["hint.drag", "M4 12c3-5 13-5 16 0M4 12c3 5 13 5 16 0M17 8l3 4-3 4M7 8l-3 4 3 4"],
    [coarse ? "hint.zoom_touch" : "hint.zoom", "M9 4h6a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H9a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3zM12 7.5v3"],
    [coarse ? "hint.focus_touch" : "hint.focus", "M12 3v4M12 17v4M3 12h4M17 12h4M12 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z"],
  ];
  if (!coarse) { items.push(["hint.play", "M8 5.5v13l10.5-6.5z"]); }
  const texts = [];
  for (const [key, d] of items) {
    const item = document.createElement("span");
    item.className = "gesture-item";
    item.appendChild(icon(d));
    const text = document.createElement("span");
    item.appendChild(text);
    hint.appendChild(item);
    texts.push([text, key]);
  }
  const close = document.createElement("button");
  close.type = "button";
  close.className = "gesture-close";
  hint.appendChild(close);
  // a view in 2D pans where 3D orbits
  const keyOf = (key) => (key === "hint.drag" && isFlat(state) ? "hint.drag_pan" : key);
  const fill = () => { texts.forEach(([node, key]) => { node.textContent = t(keyOf(key)); }); close.textContent = t("hint.close"); };
  fill();
  ["lang", "view", "umode", "wmode"].forEach((ev) => state.on(ev, fill));
  $("stage").appendChild(hint);
  let timer = 0;
  const dismiss = () => {
    window.clearTimeout(timer);
    hint.classList.remove("is-on");
    ["pointerdown", "wheel", "keydown"].forEach((ev) => document.removeEventListener(ev, onUse, true));
  };
  const onUse = (ev) => { if (ev.target !== close) { dismiss(); } };
  close.addEventListener("click", dismiss);
  // Counted from the first frame of the first view, so the intro has landed first.
  const offReady = state.on("ready", () => {
    offReady();
    window.setTimeout(() => {
      hint.classList.add("is-on");
      ["pointerdown", "wheel", "keydown"].forEach((ev) => document.addEventListener(ev, onUse, true));
      if (!force) { timer = window.setTimeout(dismiss, 9000); } // #hint=1 keeps it until used (stills)
    }, state.reducedMotion ? 600 : state.options.intro ? 3300 : 200);
  });
}

// the current view is in 2D (it pans; the other mode orbits)
function isFlat(state) { return state.view === "web" ? state.webMode === "2d" : state.universeMode === "2d"; }

function updateCaption(state) {
  $("caption-title").textContent = t(state.view === "web" ? "view.web_hint" : "view.universe_hint");
  // either view in 2D pans (no orbit); in 3D the camera orbits
  const hint = document.querySelector(".caption-hint");
  if (hint) {
    hint.dataset.i18n = isFlat(state) ? "hint.controls_pan" : "hint.controls";
    hint.textContent = t(hint.dataset.i18n);
  }
}

/* Top bar ---------------------------------------------------------------------- */

function wireTopbar(state) {
  const { data } = state;
  document.querySelectorAll(".view-switch [data-view]").forEach((btn) => {
    btn.addEventListener("click", () => state.setView(btn.dataset.view));
  });
  const select = $("entity-select");
  function fill() {
    while (select.firstChild) { select.removeChild(select.firstChild); }
    const sorted = data.entities.slice().sort((a, b) => {
      if (a.id === "user") { return -1; }
      if (b.id === "user") { return 1; }
      return data.memoriesOf(b.id).length - data.memoriesOf(a.id).length;
    });
    for (const e of sorted) {
      const option = document.createElement("option");
      option.value = e.id;
      if (e.id === "user") {
        option.textContent = data.primaryText(e) !== null ? t("entity.you_named", { name: data.primaryName(e) }) : t("entity.you");
      } else {
        option.textContent = `${data.displayName(e.id)} · ${t("type." + e.type)}`;
      }
      select.appendChild(option);
    }
    select.value = state.entityId;
  }
  fill();
  select.addEventListener("change", () => state.setEntity(select.value));
  state.on("entity", (id) => { select.value = id; });
  state.on("lang", () => { fill(); updateCaption(state); fitTopbar(); });
  state.on("view", () => updateCaption(state));
  window.addEventListener("resize", fitTopbar);
  // a view's own stylesheet (linked when it is first shown) may hide or show parts of the bar
  document.addEventListener("load", (ev) => { if (ev.target && ev.target.tagName === "LINK") { fitTopbar(); } }, true);
  fitTopbar();
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(fitTopbar); }
  state.on("umode", () => updateCaption(state));
  state.on("wmode", () => updateCaption(state));
}

/* The tabs take their short labels wherever a long one would be cut: the bar's width, the language,
   the entity names and a view's own stylesheet all change the room they have.
   Measured with the long labels in place and settled before the next paint. */
function fitTopbar() {
  const bar = document.querySelector(".topbar");
  if (!bar) { return; }
  bar.classList.remove("is-compact");
  const cut = Array.from(bar.querySelectorAll(".view-switch .seg > span:not(.seg-short)"))
    .some((s) => s.getClientRects().length > 0 && s.scrollWidth > s.clientWidth + 1);
  bar.classList.toggle("is-compact", cut || bar.scrollWidth > bar.clientWidth + 1);
}

/* Time bar --------------------------------------------------------------------- */

function wireTimebar(state) {
  const { data } = state;
  const scrubber = $("scrubber");
  const days = Math.round((data.range.to - data.range.from) / DAY);
  scrubber.max = String(days);
  const momentSwitch = $("moment-switch");

  // A density strip: memories made per month, drawn on a canvas behind the slider.
  const track = $("scrub-track");
  const canvas = document.createElement("canvas");
  canvas.className = "density";
  track.appendChild(canvas);
  const perMonth = new Map();
  for (const m of data.memories) {
    const d = new Date(m.created_at_ms);
    const key = d.getFullYear() * 12 + d.getMonth();
    perMonth.set(key, (perMonth.get(key) || 0) + 1);
  }
  // The track's size is read when it changes (the observer below), not on every time step: a read
  // after the time label changed would lay the page out again on each frame of a scrub.
  let trackRect = null;
  function drawDensity() {
    const rect = trackRect || (trackRect = track.getBoundingClientRect());
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(1, Math.round(rect.width * dpr));
    const h0 = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== w) { canvas.width = w; }
    if (canvas.height !== h0) { canvas.height = h0; }
    const g = canvas.getContext("2d");
    g.clearRect(0, 0, canvas.width, canvas.height);
    const start = new Date(data.range.from);
    const first = start.getFullYear() * 12 + start.getMonth();
    const end = new Date(data.range.to);
    const last = end.getFullYear() * 12 + end.getMonth();
    const max = Math.max(1, ...perMonth.values()); // 1 keeps an empty strip finite
    const span = data.range.to - data.range.from;
    for (let k = first; k <= last; k++) {
      const from = new Date(Math.floor(k / 12), k % 12, 1).getTime();
      const to = new Date(Math.floor(k / 12), k % 12 + 1, 1).getTime();
      const x0 = ((from - data.range.from) / span) * canvas.width;
      const x1 = ((to - data.range.from) / span) * canvas.width;
      const h = ((perMonth.get(k) || 0) / max) * canvas.height * 0.9;
      const past = from <= state.time;
      const inMoment = state.view === "web" && to > state.moment.from && from <= state.moment.to;
      if (COMIC) { // the comic: flat print colours, each bar inked (1 px), so the bar meets the stage's look
        const bw = Math.max(1, x1 - x0 - 2 * dpr);
        g.fillStyle = inMoment ? "#ff3d97" : past ? "#18a9c9" : "rgba(24,169,201,0.22)";
        g.fillRect(x0 + dpr, canvas.height - h, bw, h);
        if (h >= 1) { g.lineWidth = dpr; g.strokeStyle = "#0a0616"; g.strokeRect(x0 + dpr + dpr / 2, canvas.height - h + dpr / 2, Math.max(0, bw - dpr), Math.max(0, h - dpr)); }
        continue;
      }
      g.fillStyle = inMoment ? "rgba(224,167,58,0.75)" : past ? "rgba(127,182,196,0.55)" : "rgba(127,182,196,0.18)";
      g.fillRect(x0 + dpr, canvas.height - h, Math.max(1, x1 - x0 - 2 * dpr), h);
    }
  }

  const ticks = $("scrub-ticks");
  function drawTicks() {
    while (ticks.firstChild) { ticks.removeChild(ticks.firstChild); }
    const span = data.range.to - data.range.from;
    const start = new Date(data.range.from);
    for (let y = start.getFullYear(); y <= new Date(data.range.to).getFullYear(); y++) {
      for (const mo of [0, 6]) {
        const at = new Date(y, mo, 1).getTime();
        if (at < data.range.from || at > data.range.to) { continue; }
        const tick = document.createElement("span");
        tick.className = mo === 0 ? "tick tick-year" : "tick";
        tick.textContent = mo === 0 ? String(y) : formatDate(at, "mon");
        tick.style.left = `${((at - data.range.from) / span) * 100}%`;
        ticks.appendChild(tick);
      }
    }
  }

  function sync() {
    scrubber.value = String(Math.round((state.time - data.range.from) / DAY));
    const g = state.view === "web" ? state.granularity : "day";
    $("time-label").textContent = formatDate(state.view === "web" ? state.moment.at : state.time, g);
    scrubber.setAttribute("aria-valuetext", $("time-label").textContent);
    momentSwitch.hidden = state.view !== "web";
    momentSwitch.querySelectorAll("[data-g]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.g === state.granularity)));
    drawDensity();
  }

  scrubber.addEventListener("input", () => {
    stopPlay(state);
    state.setTime(data.range.from + Number(scrubber.value) * DAY + DAY / 2);
  });
  momentSwitch.querySelectorAll("[data-g]").forEach((b) => b.addEventListener("click", () => state.setGranularity(b.dataset.g)));
  $("play").addEventListener("click", () => (state.playing ? stopPlay(state) : startPlay(state)));
  state.on("time", sync);
  state.on("view", sync);
  state.on("moment", sync);
  state.on("lang", () => { sync(); drawTicks(); });
  new ResizeObserver(() => { trackRect = track.getBoundingClientRect(); drawDensity(); }).observe(track);
  drawTicks();
  sync();
}

let playRaf = 0;
function startPlay(state) {
  const { data } = state;
  if (state.time >= data.range.to - DAY) { state.setTime(data.range.from); }
  state.playing = true;
  $("play").setAttribute("aria-pressed", "true");
  $("play").setAttribute("aria-label", t("time.pause"));
  document.body.classList.add("is-playing");
  let last = performance.now();
  const tick = (now) => {
    const dt = Math.min(0.1, (now - last) / 1000);
    last = now;
    state.setTime(state.time + dt * PLAY_DAYS_PER_SECOND * DAY);
    if (state.time >= data.range.to) { stopPlay(state); return; }
    playRaf = window.requestAnimationFrame(tick);
  };
  playRaf = window.requestAnimationFrame(tick);
  state.emit("play", true);
}

function stopPlay(state) {
  if (!state.playing) { return; }
  state.playing = false;
  window.cancelAnimationFrame(playRaf);
  $("play").setAttribute("aria-pressed", "false");
  $("play").setAttribute("aria-label", t("time.play"));
  document.body.classList.remove("is-playing");
  state.emit("play", false);
}

/* Card panel ------------------------------------------------------------------- */

function wireCard(state) {
  const panel = $("card-panel");
  function render() {
    document.body.classList.toggle("has-card", Boolean(state.selection));
    if (!state.selection) { panel.hidden = true; renderCard(panel, state, null); return; }
    renderCard(panel, state, () => state.select(null));
    panel.hidden = false;
  }
  state.on("select", (sel) => { render(); if (sel) { panel.focus({ preventScroll: true }); } });
  // A time step re-renders only when what the card says changed; otherwise renderCard updates
  // the numbers in place (the card stays clickable while time plays).
  state.on("time", () => { if (state.selection) { render(); } });
  state.on("moment", () => { if (state.selection) { render(); } });
  state.on("view", () => { if (state.selection) { render(); } });
  state.on("lang", render);
  render();
}

function wireLegend(state, open) {
  const legend = $("legend");
  const btn = $("legend-toggle");
  function set(value) {
    legend.hidden = !value;
    if (value) { legend.scrollTop = 0; } // opens at its heading
    document.body.classList.toggle("has-legend", Boolean(value)); // the telemetry steps aside under it
    btn.setAttribute("aria-expanded", String(value));
  }
  set(open);
  btn.addEventListener("click", () => set(legend.hidden));
  state.on("legend", (value) => set(value));
}

/* The picked planets as a row of chips (each in its colour, with its number), each removable,
   and "Clear". Clicking a chip's name opens its card. */
function wirePicks(state) {
  const row = $("picks");
  const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) { n.className = cls; } if (text) { n.textContent = text; } return n; };
  function render() {
    while (row.firstChild) { row.removeChild(row.firstChild); }
    row.hidden = state.picks.length === 0;
    if (!state.picks.length) { return; }
    row.appendChild(mk("span", "picks-label", t("picks.label")));
    const sel = state.selection;
    for (const p of state.picks) {
      const name = state.data.displayName(p.id);
      const color = PALETTE.pick[p.slot];
      const chip = mk("span", "pick-chip");
      if (sel && sel.kind === "entity" && sel.id === p.id) { chip.classList.add("is-current"); }
      chip.style.borderColor = color;
      const open = mk("button", "pick-open");
      open.type = "button";
      open.setAttribute("aria-label", t("picks.open", { name }));
      const dot = mk("span", "pick-dot", String(p.slot + 1));
      dot.style.backgroundColor = color;
      dot.style.boxShadow = `0 0 10px ${color}`;
      open.append(dot, mk("span", "pick-name", name));
      open.addEventListener("click", () => state.select({ kind: "entity", id: p.id }));
      const drop = mk("button", "pick-drop", "×");
      drop.type = "button";
      drop.setAttribute("aria-label", t("picks.remove", { name }));
      drop.addEventListener("click", () => state.removePick(p.id));
      chip.append(open, drop);
      row.appendChild(chip);
    }
    const clear = mk("button", "pick-clear", t("picks.clear"));
    clear.type = "button";
    clear.addEventListener("click", () => state.clearPicks());
    row.appendChild(clear);
  }
  ["picks", "select", "lang"].forEach((ev) => state.on(ev, render));
  render();
}

/* Keyboard: Space play/pause · ←/→ step (Shift: a month) · 1/2/3 views · M sound · Esc close. */
function wireKeys(state) {
  document.addEventListener("keydown", (ev) => {
    const tag = (ev.target && ev.target.tagName) || "";
    const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(tag) && !(tag === "INPUT" && ev.target.type === "range" && ev.key === " ");
    if (ev.key === "Escape") {
      if (state.selection || state.picks.length) { state.select(null); state.clearPicks(); ev.preventDefault(); return; }
      if (!$("legend").hidden) { state.emit("legend", false); ev.preventDefault(); }
      return;
    }
    if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    if (ev.key === " " && tag !== "BUTTON") {
      ev.preventDefault();
      if (state.playing) { stopPlay(state); } else { startPlay(state); }
    } else if ((ev.key === "ArrowLeft" || ev.key === "ArrowRight") && tag !== "BUTTON") {
      ev.preventDefault();
      stopPlay(state);
      const sign = ev.key === "ArrowLeft" ? -1 : 1;
      let stepDays = ev.shiftKey ? 30 : 1;
      if (state.view === "web") { stepDays = state.granularity === "year" ? 365 : state.granularity === "month" ? 30.5 : stepDays; }
      state.setTime(state.time + sign * stepDays * DAY);
    } else if (ev.key === "1") {
      state.setView("web");
    } else if (ev.key === "2") {
      state.setView("universe");
    } else if (ev.key === "3") {
      state.setView("transit");
    } else if ((ev.key === "m" || ev.key === "M") && sound && !ev.repeat) {
      sound.toggle();
    }
  });
}

function wireHash(state) {
  let timer = 0;
  function write() {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      const params = new URLSearchParams();
      params.set("view", state.view);
      params.set("entity", state.entityId);
      params.set("mode", state.universeMode);
      params.set("wmode", state.webMode);
      params.set("t", isoDay(state.time));
      if (state.view === "web") { params.set("g", state.granularity); }
      if (state.selection) { params.set("sel", (state.selection.kind === "entity" ? "e:" : "m:") + state.selection.id); }
      if (state.picks.length) { params.set("picks", state.picks.map((p) => p.id).join(",")); }
      params.set("lang", getLang());
      if (!$("legend").hidden) { params.set("legend", "1"); }
      if (state.options.quality !== "auto") { params.set("q", state.options.quality); }
      if (state.options.debug) { params.set("debug", "1"); }
      if (!state.options.intro) { params.set("intro", "0"); }
      if (!state.options.grain) { params.set("grain", "0"); }
      if (COMIC) { params.set("skin", SKIN); if (!TWOS) { params.set("twos", "0"); } }
      window.history.replaceState(null, "", "#" + params.toString());
    }, state.playing ? 400 : 120);
  }
  ["view", "umode", "wmode", "entity", "time", "moment", "select", "picks", "lang", "legend"].forEach((ev) => state.on(ev, write));
  $("legend-toggle").addEventListener("click", write);
}

boot();
