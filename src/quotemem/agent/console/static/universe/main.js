import "./prefs.js";
/* QuoteMem memory universe: the shell. It loads the user's memories, owns the shared state,
   the top bar, the time bar, the card panel, the hover label and the URL hash, and hands
   the state to the three views. */

import { createFrameLoop } from "./frames.js";
import { t, tn, applyLang, getLang, onLang, formatDate, number } from "./i18n.js";
import { graphicsSupport, DAY, PALETTE, PICK_MAX, PLAY_DAYS_PER_SECOND } from "./common.js";
import { renderCard, createCardHistory } from "./card.js";
import { wireSound } from "./sound.js";
import { editing, guardText, shortcut } from "./keys.js";
import { createFigures } from "./figures.js";
import { createPortraits } from "./portraits.js";
import { onChoice, dropChoices, syncChoices, retryChoices } from "./figure-choice.js";
import { demoRequest } from "./data.js";
import { countPhotos, readForgets, readMark, graphDigest, readNeighbourhood, readShop, LoadError, followConsoleLinks, onGraphBusy, onSessionOver } from "./data.js";
import { createTogether } from "./together.js";
import { graph, changedBefore } from "./early.js";
import { readyShaders } from "./warm.js";
import { SKIN, TWOS, COMIC, PIXEL, REAL, switchSkin, adoptSkin } from "./skin.js";
import { renderGuide } from "./guide.js";
import { ISLES } from "./skin.js";
import { attachAssistant, addAssistantButton, assistantAtWork, assistantLang, assistantSelection, dropAssistant, placeAssistantButton, showKeptResult } from "./assist.js";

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
const LIST_ENTRY_KEY = "quotemem.console.list_entry"; // per tab: the history entry of the console list this tab left
const SEEN_KEY = "quotemem.universe.seen"; // per tab: this page was entered before, so the full intro has played
const RELOADED_KEY = "quotemem.universe.reloaded"; // per tab: the page files this page reloaded itself for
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
  const subjects = entities.slice().sort((a, b) => {
    if (a.id === "user") { return -1; }
    if (b.id === "user") { return 1; }
    return byEntity.get(b.id).length - byEntity.get(a.id).length;
  });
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
      const key = nameKey(text);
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
  function nameKey(text) { return text.normalize("NFC").toLowerCase(); }
  function named(e, match) { return e.names.some(n => match(nameKey(n.name))); }
  function subjectsMatching(text) {
    const key = nameKey(text.trim());
    if (!key) { return subjects; }
    const match = name => name.includes(key);
    return subjects.filter(e => match(nameKey(fullName(e.id))) || named(e, match));
  }
  function findEntity(text) {
    if (!text) { return null; }
    if (entityById.has(text)) { return text; }
    const norm = nameKey(text.trim());
    const hit = entities.find(e => named(e, name => name === norm));
    return hit ? hit.id : null;
  }
  return {
    raw, entities, subjects, memories,
    range: { from: raw.range.from_ms, to: raw.range.to_ms },
    now: raw.now_ms,
    entity: (id) => entityById.get(id) || null,
    memory: (id) => memoryById.get(id) || null,
    anchors,
    memoriesOf: (id) => byEntity.get(id) || [],
    displayName, primaryName, primaryText, fullName, partners, findEntity, subjectsMatching,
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
    recall: null,
    picks: [],          // planets picked in sequence, oldest first: [{id, slot}] (slot: its colour, PALETTE.pick)
    figures: null,      // figures for people and animals (figures.js)
    voiceHints: { get: (id) => (state.figures ? state.figures.hint(id) : null) }, // subject id -> {female, age, species} or null: a voice for that figure (sound-voices.js)
    playing: false,
    options: { quality: "auto", debug: false, intro: true, introOff: false, grain: true },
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
      try { QMPrefs.setItem(MODE_KEY, mode); } catch (e) { /* storage may be blocked */ }
      state.emit("umode", mode);
    },
    setWebMode(mode) {
      if ((mode !== "2d" && mode !== "3d") || mode === state.webMode) { return; }
      state.webMode = mode;
      try { QMPrefs.setItem(WEB_MODE_KEY, mode); } catch (e) { /* storage may be blocked */ }
      state.emit("wmode", mode);
    },
    setEntity(id) {
      if (!data.entity(id) || id === state.entityId) { return; }
      state.entityId = id;
      state.emit("entity", id);
    },
    pause() { stopPlay(state); },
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
      if (view === state.view) { document.body.dataset.ready = "1"; pictureDrawn(); state.emit("ready", view); }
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
  try { return QMPrefs.getItem(key); } catch (e) { return null; } // storage may be blocked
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
      QMPrefs.setItem(LANG_KEY, getLang());
      QMPrefs.setItem(CONSOLE_LANG_KEY, getLang());
    } catch (e) { /* storage may be blocked */ }
    updateTitle();
  });
  $("lang-toggle").addEventListener("click", () => applyLang(getLang() === "zh" ? "en" : "zh"));
  // the look: Cloud Isles, Parallel City (real), pixel, cosmos or comic (skin.js); choosing another
  // one loads the page again, the old picture held meanwhile (preload.js), so the chosen button is
  // marked at once. It sits with the shown view's own controls (showView moves it there), not
  // among the view tabs.
  markLook();
  document.querySelectorAll("#skin-switch [data-skin]").forEach((btn) => {
    btn.addEventListener("click", () => switchSkin(btn.dataset.skin));
    btn.addEventListener("click", () => { if (btn.dataset.skin !== SKIN) { markChoice(btn); } });
  });
}
// the look just chosen: its button is lit while the page loads again
function markChoice(chosen) {
  document.querySelectorAll("#skin-switch [data-skin]").forEach((btn) => {
    btn.setAttribute("aria-checked", String(btn === chosen));
    btn.classList.toggle("is-on", btn === chosen);
    btn.classList.toggle("is-busy", btn === chosen);
  });
}
// the look shown, on its button (again after the real skin's easter egg has swapped the Cosmos web in)
function markLook() {
  document.body.classList.toggle("skin-real", REAL);
  document.querySelectorAll("#skin-switch [data-skin]").forEach((btn) => {
    btn.setAttribute("aria-checked", String(btn.dataset.skin === SKIN));
    btn.classList.toggle("is-on", btn.dataset.skin === SKIN);
  });
  markLegend();
}
// the guide follows the shown view and its look (guide.js); Parallel City draws only the Memory web, so
// on the Memory universe tab the look's button says so
function markLegend(view = document.body.dataset.view) {
  renderGuide($("legend"), view);
  const btn = document.querySelector('#skin-switch [data-skin="real"]');
  if (view === "universe") {
    btn.setAttribute("data-i18n-title", "real.legend.universe");
    btn.setAttribute("title", t("real.legend.universe"));
  } else {
    btn.removeAttribute("data-i18n-title");
    btn.removeAttribute("title");
  }
}

let titleView = "web";
function updateTitle(view) {
  if (view) { titleView = view; }
  const name = Object.hasOwn(VIEW_MODULES, titleView) ? titleView : "universe";
  const viewName = t("view." + name);
  document.title = (QMPrefs.sample ? t("sample.name") + " · " : "") + "QuoteMem · " + viewName;
}

/* The full-screen states instead of the views: no memories yet, signed out, or a failed load
   (without WebGL the transit map opens instead). Their texts carry data-i18n, so the language
   toggle still works on them. */
function showState(kind, error) {
  const screen = $("screen");
  const line = $("screen-line");
  const sub = $("screen-sub");
  const link = $("screen-link");
  const keys = {
    empty: ["empty.title", QMPrefs.sample ? "empty.sample_line" : "empty.line"],
    data: ["error.data", error?.status === 0 ? "error.connection" : null],
    session: [null, error?.missingKey ? "error.storage" : null],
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
  $("screen-sample").hidden = kind !== "empty" || QMPrefs.sample || QMPrefs.phone;
  screen.classList.toggle("is-error", kind !== "empty");
  screen.hidden = false;
  document.body.dataset.state = kind;
  document.body.dataset.ready = "1";
  showPending();
  pictureDrawn();
}
function hideScreen() {
  $("screen").hidden = true;
  showPending();
}

// The animated counters are hidden from assistive technology. Announce the notice once,
// outside both counters, and show it on the full screen while that stands: over a graph still
// waited for, or with no memories.
let pending = false; // whether a forget is running, as the last read said
function setPending(running) { pending = running; showPending(); }
function showPending() {
  const text = pending ? t("notice.pending") : "";
  const live = $("forget-status");
  const screen = $("screen");
  if (screen.hidden === screen.contains(live)) { // inside a hidden screen nothing is announced
    if (screen.hidden) { screen.after(live); } else { screen.insertBefore(live, $("screen-link")); }
  }
  live.className = screen.hidden ? "sr-only" : "screen-sub";
  if (live.textContent !== text) { live.textContent = text; }
  document.querySelectorAll(".tele-pending").forEach((line) => { line.textContent = text; });
}

/* Quiet lines under the caption: a truncated graph, and whose memories these are when the
   store holds more than one user. */
function wireNotices(loaded) {
  const note = $("caption-note");
  const fill = () => {
    const lines = [];
    if (loaded.data.truncated) { lines.push(t("notice.truncated", { count: number(loaded.data.memories.length) })); }
    if (loaded.users > 1) { lines.push(t("notice.user", { user: loaded.name })); }
    note.textContent = lines.join(" · ");
    note.hidden = !lines.length;
  };
  fill();
  onLang(fill);
}

/* Refresh is a reload. Forgotten text leaves the screen at once, even if the reload fails. A forget
   confirmed in the assistant's panel moves the mark before its answer is there: the panel, which
   watches the mark itself, then stands over the emptied page until the viewer has read what the
   next page cannot show again (assistantAtWork). */
const PANEL_LOOK_MS = 200;
let reloading = false;
let portraits;
function clearAndReload() {
  if (reloading) { return; }
  reloading = true;
  portraits?.drop();
  const atWork = assistantAtWork();
  // first: the framed panel shows memory text above the loading screen
  if (!atWork) { dropAssistant(); }
  if (window.QMUniverse) { window.QMUniverse.drop(); } // and so may the old picture still held over this page
  const empty = (node) => { while (node.firstChild) { node.removeChild(node.firstChild); } };
  ["view-universe", "view-web", "view-transit"].forEach((id) => { $(id).hidden = true; });
  const panel = $("card-panel");
  empty(panel);
  panel.hidden = true;
  document.body.classList.remove("has-card");
  empty($("picks"));
  $("picks").hidden = true;
  empty($("entity-select"));
  document.querySelectorAll(".recall-panel").forEach((node) => node.remove());
  document.querySelectorAll(".roam-card").forEach((node) => node.remove());
  document.querySelectorAll(".gesture-hint").forEach((node) => node.remove());
  showLoading();
  if (!atWork) { window.location.reload(); return; }
  const wait = window.setInterval(() => {
    if (assistantAtWork()) { return; }
    window.clearInterval(wait);
    dropAssistant();
    window.location.reload();
  }, PANEL_LOOK_MS);
}

function showLoading() {
  const line = $("screen-line");
  line.dataset.i18n = "app.loading";
  line.textContent = t("app.loading");
  $("screen-sub").hidden = true;
  $("screen-sample").hidden = true;
  $("screen-link").hidden = true;
  $("screen").classList.remove("is-error");
  $("screen").hidden = false;
  document.body.dataset.ready = "0";
  showPending();
}

/* Reload when what was loaded may be stale: another console tab changed the store (the storage
   signal), the page comes back from the back/forward cache or into view, a forget happened
   anywhere (the forget mark, watched as on every page, preload.js, and looked at whenever another
   view is opened: views are kept as they were built), or, after a long time hidden, the graph
   itself reads differently. So it does when the console session has ended: the page empties itself
   and, loaded again, finds no graph to read and says so. A graph read while a forget runs leaves
   out all that forget takes, so its later steps reload the page once, not one by one (markStale).
   Returns the check. */
function watchChanges(loaded) {
  const atLoad = changedBefore; // noted before the graph was asked for
  const held = { mark: loaded.data.forget_mark, during: loaded.data.pending_forget, at: Date.now() };
  let hiddenAt = document.visibilityState === "hidden" ? Date.now() : 0;
  setPending(held.during);
  // Long absences share a follow-up read. Forget marks do not wait for the graph.
  let comparing = false, compareAgain = false;
  function compare() {
    if (comparing) { compareAgain = true; return; }
    comparing = true;
    graphDigest(loaded.user).then((again) => {
      if (!reloading && again !== loaded.digest) { clearAndReload(); }
    }, () => {}).finally(() => {
      comparing = false;
      if (compareAgain && !reloading) { compareAgain = false; compare(); }
    });
  }
  async function check() {
    if (!reloading && readStore(CHANGED_KEY) !== atLoad) { clearAndReload(); }
    const long = hiddenAt > 0 && Date.now() - hiddenAt >= LONG_HIDDEN_MS;
    hiddenAt = 0;
    const now = await readForgets(loaded.user);
    if (!reloading) { portraits?.mark(now); }
    $("connection-status").hidden = !!now || reloading;
    if (now) { setPending(window.QMUniverse.pendingForget(now)); } // the emptied page says it too
    if (reloading) { return; }
    if (now) {
      if (window.QMUniverse.markStale(held, now)) { clearAndReload(); return; }
      if (now.mark !== held.mark) { return; }
      retryChoices(loaded.user);
    }
    if (long) { compare(); }
  }
  const look = window.QMUniverse.watchMark(check);
  onSessionOver(clearAndReload);
  window.addEventListener("storage", (ev) => {
    if (QMPrefs.sample) { return; }
    if (ev.key === null || (ev.key === CHANGED_KEY && ev.newValue !== atLoad)) { clearAndReload(); }
  });
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) { look(); } });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { hiddenAt = Date.now(); }
  });
  if (readStore(CHANGED_KEY) !== atLoad) { clearAndReload(); } // changed while the page was loading
  return look;
}

/* The tab the address names is selected at once, before the views load. */
function selectTab(view) {
  for (const v of Object.keys(VIEW_MODULES)) { $("tab-" + v).setAttribute("aria-selected", String(v === view)); }
}

/* Back to the list: the List tab and the brand go back in history when the entry before this
   page is the console's list this tab left (the console keeps that entry's key when it leaves;
   with no referrer the entries carry no address), so the list comes back as it was left and the
   history does not grow. Any other way here follows the link. */
function wireBack() {
  const back = (ev) => {
    const nav = window.navigation;
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    if (!nav || !nav.currentEntry || typeof nav.currentEntry.index !== "number") { return; }
    const previous = nav.entries()[nav.currentEntry.index - 1];
    let left = null;
    try { left = QMPrefs.tab.getItem(LIST_ENTRY_KEY); } catch (e) { left = null; } // storage may be blocked
    if (!previous || !left || previous.key !== left) { return; }
    ev.preventDefault();
    window.history.back();
  };
  $("tab-list").addEventListener("click", back);
  document.querySelector(".topbar .brand").addEventListener("click", back);
}

/* A cross-document view transition (app.css) lasts about 250 ms; a first frame that is slow to
   draw (a weak GPU) cuts it short instead of holding the old picture. */
const TRANSITION_MAX_MS = 600;
const lookSwitched = Boolean(window.QMUniverse && window.QMUniverse.switched); // this page is another look of the one before
function pictureDrawn() { if (window.QMUniverse) { window.QMUniverse.drawn(); } } // preload.js lets the old picture go
function wireReveal() {
  window.addEventListener("pagereveal", (ev) => {
    const transition = ev.viewTransition;
    if (!transition) { return; }
    if (lookSwitched) { return; } // preload.js holds the old picture itself
    const timer = window.setTimeout(() => transition.skipTransition(), TRANSITION_MAX_MS);
    const done = () => window.clearTimeout(timer);
    transition.finished.then(done, done);
  });
}

async function boot() {
  // Before the first paint (index.html loads this module render-blocking): the language, the tab
  // the address names and the way back, so the switch is right in the first frame.
  const hash = readHash();
  if (Object.hasOwn(VIEW_MODULES, hash.view || "")) { titleView = hash.view; }
  if (window.location.search) {
    // Drop the look switch's temporary query (skin.js). The real view reads its site after boot.
    const query = new URLSearchParams(window.location.search);
    const keep = new URLSearchParams();
    const site = query.get("twin");
    if (REAL && site === "lyon-bellecour") {
      keep.set("twin", site);
      const at = query.get("twinAt");
      if (at && Number.isFinite(Date.parse(at))) { keep.set("twinAt", at); }
      if (query.get("twinStats") === "1") { keep.set("twinStats", "1"); }
    }
    window.history.replaceState(window.history.state, "", window.location.pathname + (keep.size ? "?" + keep : "") + window.location.hash);
  }
  wireLang(hash);
  selectTab(titleView);
  followConsoleLinks(); // framed over the console: its links close the frame (data.js)
  wireBack();
  if (QMPrefs.trial) {
    QMPrefs.trial.mount(onLang, getLang);
  } else if (QMPrefs.sample) {
    (await QMPrefs.demo()).mount(t, onLang, demoRequest);
  } else {
    $("screen-sample").addEventListener("click", () => {
      QMPrefs.openDemo(t, demoRequest);
    });
  }
  // The web also imports the menu when building the scene. A missing module
  // goes through buildView's normal retry path.
  const places = REAL && titleView === "web" ? await import("./real-places.js").catch(() => null) : null;
  if (places?.beginOpening()) { pictureDrawn(); await painted(); }
  // the comic skin's stylesheet before any label is measured (comic.js is already loaded by then)
  if (COMIC) { (await import("./comic.js")).ensureComicStyles(); }
  // likewise the pixel skin's stylesheet (pixel.js is fetched only when the pixel skin is on)
  if (PIXEL) { (await import("./pixel.js")).ensurePixelStyles(); }
  // likewise the Cloud Isles stylesheet (isles-skin.js is fetched only when that skin is on)
  if (ISLES) { (await import("./isles-skin.js")).ensureIslesStyles(); }

  onGraphBusy(setPending);
  let loaded;
  try {
    loaded = await graph;
  } catch (err) {
    showState(err instanceof LoadError && err.kind === "session" ? "session" : "data", err);
    return;
  }
  const recheck = watchChanges(loaded);
  onLang(showPending);
  if (reloading) { return; }
  // A cut listing does not say whose figures are gone.
  const subjects = loaded.data.entities
    .filter((e) => e.type === "person" || e.type === "pet").map((e) => e.id);
  if (!loaded.data.truncated) { dropChoices(loaded.user, subjects); }
  if (!loaded.data.memories.length || !loaded.data.range) {
    showState("empty");
    attachAssistant({ changed: clearAndReload, user: () => loaded.user, lang: getLang, select() {} });
    showKeptResult(t("assist.name")); // the last memory may just have been forgotten
    return;
  }
  wireNotices(loaded);
  const data = indexData(loaded.data);
  const state = createState(data);
  state.figures = createFigures({ data, user: loaded.user, look: () => SKIN, drawn: () => state.emit("figures", null) });
  onChoice((c) => { if (c.user === loaded.user) { state.emit("figures", c.subject); } });
  const refreshChoices = syncChoices(loaded.user, subjects, loaded.figures);
  window.addEventListener("online", refreshChoices);
  document.addEventListener("visibilitychange", () => {
    if (!reloading && document.visibilityState === "visible") { refreshChoices(); }
  });
  state.photoUser = loaded.user;
  // the shop in Parallel City (real-shop.js): the console names ids, the words are this graph's
  state.shopping = {
    user: loaded.user, mark: loaded.data.forget_mark, readMark: () => readMark(loaded.user),
    read: (what) => readShop(loaded.user, what),
    memory: (id) => state.data.memory(id), open: (id) => state.select({ kind: "memory", id }),
  };
  portraits = state.portraits = createPortraits(state);
  if (!QMPrefs.phone) { countPhotos(loaded.user, data.memories).catch(() => { /* Cards can still read their own index. */ }); }
  // Local squares live only in this tab's running scene. Release the old
  // canvas and its render targets before building the next web.
  state.replacePlace = (build) => {
    const section = $("view-web");
    const old = views.web;
    if (!REAL || !old || webContext) { return; }
    const controls = $("skin-switch");
    if (section.contains(controls)) { $("stage").append(controls); }
    old.hide();
    old.dispose();
    section.replaceChildren();
    const view = build(section);
    views.web = view;
    building.set("web", Promise.resolve(view));
    watchWebContext(state, view);
    if (state.view !== "web") { return; }
    section.querySelector(".u-controls").prepend(controls);
    const line = document.createElement("div");
    line.className = "tele-pending";
    section.querySelector(".web-tele")?.append(line);
    showPending();
    view.show();
    view.resize();
  };
  state.prepareLook = (look, build) => prepareLook(state, look, build); // the real skin's easter egg (web.js)
  const debug = hash.debug === "1";
  const bench = debug && hash.bench === "1"; // the smoothness pass runs only under #debug=1
  // #debug=1&warm=0: the views not shown are not built at idle. A screenshot waits for the graphics
  // card, which a warm-up keeps busy for seconds without a GPU (the screenshot tools)
  const warm = !bench && !(debug && hash.warm === "0");
  if (debug) { // #debug=1 only: for debugging and the screenshot tool; never data entry
    window.__quotemem_universe = state;
    // A hidden stage can be built at idle. Follow the picture on screen, even during a switch.
    window.__qmu_probe = (kind, text) => views[onScreen]?.stage?.probe?.(kind, text) ?? null;
  }

  const { webgl, software } = graphicsSupport();
  state.options.software = software;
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
  try { mode = mode || QMPrefs.getItem(MODE_KEY); } catch (e) { /* storage may be blocked */ }
  if (mode === "2d" || mode === "3d") { state.universeMode = mode; }
  let wmode = hash.wmode || null; // the Memory web's mode: the hash, else this viewer's last choice, else 3D
  try { wmode = wmode || QMPrefs.getItem(WEB_MODE_KEY); } catch (e) { /* storage may be blocked */ }
  if (wmode === "2d" || wmode === "3d") { state.webMode = wmode; }
  const entity = data.findEntity(hash.entity);
  if (entity) { state.entityId = entity; }
  if (["year", "month", "day"].includes(hash.g)) { state.granularity = hash.g; }
  if (["auto", "high", "medium", "low"].includes(hash.q)) { state.options.quality = hash.q; }
  state.options.debug = hash.debug === "1";
  // The full intro (and the gesture hint after it) on the first entry to this page in a tab; a
  // later entry (from the list and back) arrives with the short fly-in and fade, as switching
  // views does. #intro=0 (stills, the tour) turns both off and stays in the address.
  state.options.introOff = hash.intro === "0";
  let seen = false;
  try { seen = QMPrefs.tab.getItem(SEEN_KEY) === "1"; } catch (e) { seen = false; } // storage may be blocked
  state.options.intro = !state.options.introOff && !seen;
  if (seen && !state.options.introOff && !lookSwitched) { shownOnce = true; } // another look of the same view: no fly-in
  try { QMPrefs.tab.setItem(SEEN_KEY, "1"); } catch (e) { /* storage may be blocked */ }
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
  wireTogether(state, loaded);
  wireAssistant(state, loaded.user);
  showKeptResult(t("assist.name"));
  wirePicks(state);
  wireLegend(state, hash.legend === "1");
  wireKeys(state);
  sound = wireSound(state, $("sound-toggle"), t); // the cosmic soundscape: off by default (sound.js)
  wireHash(state);
  if (webgl && !bench) { wireHint(state, hash.hint === "1"); }
  onLang(() => {
    state.emit("lang", getLang());
  });

  state.on("view", (v) => { showView(state, v); recheck(); });
  await showView(state, state.view);
  assistantSelection(); // a panel opened before the view makes way for its controls
  if (!reloading && (state.view !== "web" || !webContext)) { hideScreen(); }
  if (warm) { state.on("ready", () => warmViews(state)); }
  if (bench && webgl) {
    // #debug=1&bench=1: the scripted smoothness pass on this machine's GPU (a private dev module).
    try {
      const { runBench } = await import("./bench.js");
      window.setTimeout(() => runBench(state, () => (views[state.view] ? views[state.view].stage : null),
        (on) => (on ? startPlay(state) : stopPlay(state))), 1500);
    } catch (err) { /* the bench module ships only with the dev tooling */ }
  }
}

/* Views ------------------------------------------------------------------------ */

let sound = null; // the soundscape's control (M toggles it)
let svgOnly = false; // no WebGL: the transit map alone
const views = {};
let shownOnce = false;
let webContext = null;

function watchWebContext(state, view) {
  const { canvas } = view.stage;
  canvas.addEventListener("webglcontextlost", (event) => {
    if (views.web !== view) { return; }
    event.preventDefault();
    webContext = "lost";
    view.hide({ contextLost: true });
    if (state.view === "web") { showLoading(); }
  });
  canvas.addEventListener("webglcontextrestored", () => {
    if (views.web !== view || webContext !== "lost") { return; }
    webContext = "restored";
    // Start with fresh data and scene resources, including the baked lighting.
    if (state.view === "web") { clearAndReload(); }
  });
}

/* The real skin's easter egg ends in the Cosmos look without a reload (real-egg.js). While it rises,
   the Cosmos web is built for its look in a section of its own under the shown one, hidden:
   build(section) → the view (web.js create with its look). commit() swaps it in within the frame it
   is called in: the look becomes the Cosmos one (skin.js adoptSkin), the new section takes the old
   one's place and controls (the look switch moves with them), and the new view runs; nothing else on
   the page changes. retire() frees the old view and its section later (a long task: the arrival
   calls it once it has settled); cancel() drops the new one (the egg glided back down). Null when
   there is nothing to swap. */
function prepareLook(state, look, build) {
  const old = $("view-web");
  const oldView = views.web;
  if (look !== "cosmos" || !REAL || !old || !oldView) { return null; }
  const section = old.cloneNode(false); // the same tab panel, empty
  section.removeAttribute("id");
  section.classList.remove("is-entering");
  section.style.visibility = "hidden";
  section.inert = true;
  old.before(section); // under the shown one
  let view = null;
  try { view = build(section); } catch (err) { section.remove(); return null; }
  let phase = "ready";
  return {
    view,
    commit() {
      if (phase !== "ready") { return false; }
      phase = "on";
      adoptSkin(look);
      old.removeAttribute("id");
      old.hidden = true;
      old.inert = true;
      oldView.hide();
      section.id = "view-web";
      section.style.visibility = "";
      section.inert = false;
      views.web = view;
      building.set("web", Promise.resolve(view));
      markLook();
      state.emit("figures", null); // the open card: this look draws no people
      if (state.view !== "web") { section.hidden = true; return true; } // another tab was opened meanwhile: shown when it comes back
      const controls = section.querySelector(".u-controls");
      if (controls) { controls.prepend($("skin-switch")); }
      view.show();
      return true;
    },
    retire() {
      if (phase !== "on") { return; }
      phase = "done";
      oldView.dispose();
      old.remove();
    },
    cancel() {
      if (phase !== "ready") { return; }
      phase = "gone";
      view.dispose();
      section.remove();
    },
  };
}

/* A view is built once and kept: its module, its scene, then its shaders (warm.js). A hidden one
   draws nothing and its stage has the size of its empty section, so it holds its scene but none of
   the screen-sized buffers. The Parallel City web builds and warms itself (real.js). */
const building = new Map(); // view -> the promise of its scene, ready to draw
const standing = new Set(); // the views built: showing one takes a frame, not a wait
const drawn = new Set(); // the views that have shown a picture on this page
function buildView(state, name) {
  if (!building.has(name)) {
    building.set(name, (async () => {
      let mod;
      try { mod = await VIEW_MODULES[name](); } catch (err) {
        building.delete(name); // the next click tries again
        if (await serviceAnswers()) { reloadForFiles(); }
        throw err;
      }
      const view = mod.create($("view-" + name), state);
      views[name] = view;
      if (REAL && name === "web") { watchWebContext(state, view); } else if (view.stage) { await readyShaders(view.stage, state.options.debug); }
      standing.add(name);
      return view;
    })());
  }
  return building.get(name);
}

/* Whether the service is there: a stopped one cannot give this page again either. */
async function serviceAnswers() {
  const late = new AbortController();
  const timer = window.setTimeout(() => late.abort(), 3000);
  try { return (await window.fetch(window.location.pathname, { cache: "no-store", signal: late.signal })).ok; } catch (e) { return false; } finally { window.clearTimeout(timer); }
}

/* A module that does not load though the service answers: the service was updated while this page
   stood open, and its files have new addresses. The page loads itself again, once per set of files. */
function reloadForFiles() {
  const before = QMPrefs.tab.getItem(RELOADED_KEY);
  if (before === import.meta.url) { showState("data"); return; }
  QMPrefs.tab.setItem(RELOADED_KEY, import.meta.url);
  if (QMPrefs.tab.getItem(RELOADED_KEY) !== import.meta.url) { showState("data"); return; }
  clearAndReload();
}

/* The next frame has been painted (or a page that shows none has waited a little). */
function painted() {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, 120);
    window.requestAnimationFrame(() => window.setTimeout(() => { window.clearTimeout(timer); resolve(); }, 0));
  });
}

/* The view left stays as it was, still and out of reach, until the one entered has its first
   picture, and fades into it. */
const FADE_MS = 160; // app.css: .view.is-gone
let onScreen = null; // the view whose picture is on screen
function releaseLeft(state, name) {
  onScreen = name;
  for (const other of Object.keys(VIEW_MODULES)) {
    const section = $("view-" + other);
    if (other === name || !section.classList.contains("is-leaving") || section.classList.contains("is-gone")) { continue; }
    const hide = () => {
      if (!section.classList.contains("is-gone")) { return; } // entered again meanwhile
      section.classList.remove("is-leaving", "is-gone");
      section.hidden = true;
    };
    section.classList.add("is-gone");
    if (state.reducedMotion) { hide(); } else { window.setTimeout(hide, FADE_MS); }
  }
}

/* The view asked for could not be built (the service is stopped): the one on screen stays, its tab lit. */
let staying = false;
function stayHere(state) {
  if (reloading || document.body.dataset.state === "data") { return; }
  if (!onScreen) { showState("data"); return; }
  staying = true;
  state.setView(onScreen);
  staying = false;
}

/* Switching views. The tab lights up at once; a view opened for the first time is then built while
   the picture before stays (warmViews has usually built it already). Its camera arrives with a
   short fly-in, shorter than the first-load intro, which the first view of a visit plays. */
async function showView(state, name) {
  // a look button with focus (keys 1/2/3 pressed there) keeps it when the switch moves below;
  // noted now, before hiding the old view blurs it
  const lookFocus = $("skin-switch").contains(document.activeElement) ? document.activeElement : null;
  document.body.dataset.view = name;
  markLegend(name);
  updateTitle(name);
  document.body.dataset.ready = "0";
  if (name !== "web" && webContext && !reloading) { hideScreen(); }
  const arriving = shownOnce && !staying;
  shownOnce = true;
  const left = onScreen !== name && !$("view-" + (onScreen || name)).hidden ? onScreen : null;
  for (const other of Object.keys(VIEW_MODULES)) {
    const section = $("view-" + other);
    const active = other === name;
    const leaving = other === left;
    section.hidden = !active && !leaving;
    section.inert = leaving;
    section.classList.toggle("is-leaving", leaving);
    section.classList.remove("is-gone", "is-entering");
    section.classList.toggle("is-building", active && !drawn.has(name)); // no empty stage over the picture before
    $("tab-" + other).setAttribute("aria-selected", String(active));
    if (!active && views[other]) { views[other].hide(); }
  }
  updateCaption(state);
  if (left && !standing.has(name)) { await painted(); }
  if (state.view !== name) { return; }
  let view;
  try { view = await buildView(state, name); } catch (err) {
    console.error(err);
    building.delete(name);
    if (state.view === name) { stayHere(state); }
    return;
  }
  if (state.view !== name || reloading) { return; }
  const section = $("view-" + name);
  if (name === "web" && webContext) {
    section.classList.remove("is-building");
    releaseLeft(state, name);
    if (webContext === "restored") { clearAndReload(); }
    else { showLoading(); }
    return;
  }
  // the look switch sits at the head of the shown view's own controls (the transit map has none)
  const controls = section.querySelector(".u-controls");
  if (controls) {
    controls.prepend($("skin-switch"));
    if (lookFocus) { lookFocus.focus({ preventScroll: true }); }
  }
  if (arriving && !left && !state.reducedMotion && !section.querySelector(".place-opening")) {
    void section.offsetWidth; // restart the fade
    section.classList.add("is-entering");
  }
  const counter = section.querySelector(".web-tele, .u-telemetry");
  if (counter && !counter.querySelector(".tele-pending")) {
    const line = document.createElement("div");
    line.className = "tele-pending";
    counter.appendChild(line);
    showPending();
  }
  views[name].show({ arrive: arriving });
  views[name].resize();
  const first = !drawn.has(name);
  const show = () => {
    drawn.add(name);
    section.classList.remove("is-building");
    if (state.view === name) { releaseLeft(state, name); }
  };
  if (first && view.stage) { view.stage.onFirstFrame(show); } else { show(); }
  if (!first) { state.markReady(name); } // a view shown again is ready at once (its first frame is long past)
}

/* The views not opened yet, built while the page is idle, so a first switch finds them standing:
   one after another, once the shown one has arrived and the viewer has let go. Only their files
   are fetched where memory is short or rendering uses the CPU. The Parallel City town
   is never built unasked. */
const WARM_AFTER_MS = 1200; // the fly-in is over
const WARM_AFTER_INTRO_MS = 3600; // the first visit's intro is
const WARM_AFTER_TOWN_MS = 8000; // the Parallel City scene has most of its parts
const WARM_QUIET_MS = 600;
let warming = false;
function warmViews(state) {
  if (warming || svgOnly) { return; }
  warming = true;
  let touched = performance.now();
  const touch = () => { touched = performance.now(); };
  ["pointerdown", "pointermove", "wheel", "keydown"].forEach((ev) => document.addEventListener(ev, touch, { capture: true, passive: true }));
  state.on("time", touch); // the shown date moves: the view in front has the page to itself
  const small = state.options.software || (navigator.deviceMemory || 8) < 4
    || window.innerWidth <= 760;
  const idle = () => new Promise((resolve) => {
    const ask = () => {
      const busy = state.playing || document.hidden || performance.now() - touched < WARM_QUIET_MS;
      if (busy) { window.setTimeout(ask, WARM_QUIET_MS); } else if (window.requestIdleCallback) { window.requestIdleCallback(resolve, { timeout: 1000 }); } else { resolve(); }
    };
    ask();
  });
  const run = async () => {
    for (const name of Object.keys(VIEW_MODULES)) {
      if (building.has(name)) { continue; }
      await idle();
      if (reloading) { return; }
      if (building.has(name) || state.view === name) { continue; }
      try {
        if (small || (REAL && name !== "transit")) { await VIEW_MODULES[name](); continue; }
        // in its place and at its size, but not to be seen, so what is made ready is what will be
        // shown; after one frame, which brings its textures and geometry to the graphics card, it is
        // put away and lets go of its buffers
        const section = $("view-" + name);
        section.classList.add("is-building");
        section.inert = true;
        section.hidden = false;
        const view = await buildView(state, name);
        await idle();
        if (state.view === name || reloading) { continue; } // opened meanwhile (showView has it)
        if (view.stage && !section.hidden) {
          view.stage.render();
          view.stage.renderer.getContext().flush(); // now, not with the frame that shows it
        }
        section.hidden = true;
      } catch (err) { console.error(err); $("view-" + name).hidden = state.view !== name; return; }
    }
  };
  window.setTimeout(run, REAL ? WARM_AFTER_TOWN_MS : state.options.intro ? WARM_AFTER_INTRO_MS : WARM_AFTER_MS);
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
    for (const e of data.subjects) {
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
  state.on("lang", () => { fill(); updateCaption(state); });
  state.on("view", () => updateCaption(state));
  state.on("umode", () => updateCaption(state));
  state.on("wmode", () => updateCaption(state));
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
  // Before the stylesheet arrives, the canvas must not size the track we measure to draw it.
  canvas.style.position = "absolute";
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
      if (PIXEL) { // the pixel skin: flat palette blocks in whole art pixels (2 CSS px), a lighter cap row, no alpha
        const art = 2 * dpr;
        const bw = Math.max(dpr, Math.floor((x1 - x0) / dpr) * dpr - dpr);
        const bh = h > 0 ? Math.max(art, Math.round(h / art) * art) : 0;
        if (bh <= 0) { continue; }
        const x = Math.round(x0 / dpr) * dpr;
        g.fillStyle = inMoment ? "#e0a73a" : past ? "#56b947" : "#cfd3dc"; // pixel.js PX: amber, grass, stoneLight
        g.fillRect(x, canvas.height - bh, bw, bh);
        g.fillStyle = inMoment ? "#ffd35a" : past ? "#9cd45a" : "#fff7e2"; // gold, grassLight, paper
        g.fillRect(x, canvas.height - bh, bw, Math.min(bh, dpr * 2));
        continue;
      }
      if (ISLES) { // the Cloud Isles skin: flat soft bars in the islands' colours (grass, amber), a lighter cap, no alpha
        if (h < 1) { continue; }
        const bw = Math.max(dpr, x1 - x0 - 2 * dpr);
        g.fillStyle = inMoment ? "#e0a73a" : past ? "#56b947" : "#cfd3dc";
        g.fillRect(x0 + dpr, canvas.height - h, bw, h);
        g.fillStyle = inMoment ? "#ffd35a" : past ? "#9cd45a" : "#fff7e2";
        g.fillRect(x0 + dpr, canvas.height - h, bw, Math.min(h, dpr * 2));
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

let playLoop;
function startPlay(state) {
  const { data } = state;
  if (state.time >= data.range.to - DAY) { state.setTime(data.range.from); }
  state.playing = true;
  $("play").setAttribute("aria-pressed", "true");
  $("play").setAttribute("aria-label", t("time.pause"));
  document.body.classList.add("is-playing");
  let last = performance.now();
  const tick = (now) => {
    const dt = Math.max(0, Math.min(0.1, (now - last) / 1000));
    last = now;
    state.setTime(state.time + dt * PLAY_DAYS_PER_SECOND * DAY);
    if (state.time >= data.range.to) { stopPlay(state); return; }
  };
  playLoop = createFrameLoop(tick, {
    playback: true, resume: () => { last = performance.now(); },
  });
  playLoop.start();
  state.emit("play", true);
}

function stopPlay(state) {
  if (!state.playing) { return; }
  state.playing = false;
  playLoop.dispose();
  $("play").setAttribute("aria-pressed", "false");
  $("play").setAttribute("aria-label", t("time.play"));
  document.body.classList.remove("is-playing");
  state.emit("play", false);
}

/* The assistant: opened in place from a memory's card (assist.js); a memory an answer cites is
   shown here, in the view the viewer is in. */
function wireAssistant(state, user) {
  if (QMPrefs.trial) { return; }
  attachAssistant({
    changed: clearAndReload,
    user: () => user,
    lang: () => getLang(),
    where: () => ({ page: state.view === "web" ? "web" : "universe", view: SKIN }),
    select: (id) => { if (state.data.memory(id)) { state.select({ kind: "memory", id }); } },
    // what a question is about: the open memory, else the picked subjects, else the open card's
    selection: () => {
      const open = state.selection;
      const memory = open && open.kind === "memory" ? state.data.memory(open.id) : null;
      if (memory) { return { memoryId: memory.id, label: memory.statement, saidMs: memory.told_at_ms }; }
      const ids = state.picks.length ? state.picks.map((p) => p.id) : open && open.kind === "entity" ? [open.id] : [];
      return ids.length ? { subjects: ids.map((id) => ({ id, name: state.data.displayName(id, 60).replace(/[\u2066-\u2069]/g, "") })) } : null;
    },
  });
  // after the card has drawn itself, whose place the panel keeps clear of
  ["select", "picks"].forEach((ev) => state.on(ev, () => window.setTimeout(assistantSelection, 0)));
  ["ready", "view", "lang"].forEach((ev) => {
    state.on(ev, () => window.setTimeout(placeAssistantButton, 0));
  });
  addAssistantButton(() => ({ name: t("assist.name"), hint: t("assist.hint") }));
  onLang(() => assistantLang(getLang()));
}

/* Card panel ------------------------------------------------------------------- */

function wireCard(state) {
  const panel = $("card-panel");
  // The back stack listens to "select" before the card does, so the card it renders shows the
  // arrow for the stack as it now stands.
  const history = createCardHistory(state);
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
  state.on("figures", () => { if (state.selection) { render(); } }); // people were drawn, or one was given another figure
  state.on("together", () => { if (state.selection) { render(); } }); // the line naming what the same message formed
  state.on("lang", render);
  render();
  // Back: Alt+Left anywhere, or Backspace while the focus is in the card (not in a text field).
  document.addEventListener("keydown", (ev) => {
    if (!state.selection || !history.depth || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.shiftKey) { return; }
    const target = ev.target;
    const typing = editing(ev);
    const altLeft = ev.altKey && ev.key === "ArrowLeft";
    const backspace = !ev.altKey && ev.key === "Backspace" && panel.contains(target) && !typing;
    if ((altLeft && !typing) || backspace) { ev.preventDefault(); history.back(); }
  });
}

/* "Said together" (together.js): the memories the selected one's message also formed, a strand to
   each in the view on screen, as that view draws them (its memoryPoint). */
function wireTogether(state, loaded) {
  createTogether(state, {
    user: loaded.user, mark: loaded.data.forget_mark, read: readNeighbourhood, readMark, host: $("stage"),
    pointOf: (id, near) => {
      const view = views[state.view];
      if (!view || !view.memoryPoint || $("view-" + state.view).hidden) { return null; }
      const p = view.memoryPoint(id, near);
      // a memory the open card covers (the transit map's right pane, a phone's sheet) gets no strand
      const card = $("card-panel");
      if (!p || card.hidden) { return p; }
      const r = card.getBoundingClientRect();
      return p.x >= r.left && p.x <= r.right && p.y >= r.top && p.y <= r.bottom ? null : p;
    },
  });
}

function wireLegend(state, open) {
  const legend = $("legend");
  const btn = $("legend-toggle");
  function set(value) {
    legend.hidden = !value;
    if (value) { legend.scrollTop = 0; } // opens at its heading
    document.body.classList.toggle("has-legend", Boolean(value)); // the telemetry steps aside under it
    btn.setAttribute("aria-expanded", String(value));
    // On a phone the guide hides the assistant button: if it had the focus, this control takes it.
    const at = document.activeElement;
    if (value && at && at.matches(".u-fab") && !at.offsetWidth) { btn.focus({ preventScroll: true }); }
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
  // What stands under the row starts below its last line, however many lines the chips take.
  new ResizeObserver(() => {
    row.parentElement.style.setProperty("--picks-high", `${row.offsetHeight}px`);
  }).observe(row);
}

/* Keyboard: Space play/pause · ←/→ step (Shift: a month) · 1/2/3 views · M sound · Esc close. */
function wireKeys(state) {
  document.addEventListener("focusin", ev => {
    if (ev.target.matches(".view")) { window.getSelection()?.removeAllRanges(); }
  });
  for (const event of ["compositionstart", "beforeinput"]) {
    document.addEventListener(event, guardText, true);
  }
  document.addEventListener("keydown", (ev) => {
    const tag = ev.target?.tagName;
    const play = tag === "INPUT" && ev.target.type === "range" && ev.key === " ";
    const key = play && !ev.metaKey && !ev.ctrlKey && !ev.altKey ? " " : shortcut(ev);
    if (key === "Escape") {
      if (state.selection || state.picks.length) { state.select(null); state.clearPicks(); ev.preventDefault(); return; }
      if (!$("legend").hidden) { state.emit("legend", false); ev.preventDefault(); }
      return;
    }
    if (key === " " && tag !== "BUTTON") {
      ev.preventDefault();
      if (state.playing) { stopPlay(state); } else { startPlay(state); }
    } else if ((key === "ArrowLeft" || key === "ArrowRight") && tag !== "BUTTON") {
      ev.preventDefault();
      stopPlay(state);
      const sign = key === "ArrowLeft" ? -1 : 1;
      let stepDays = ev.shiftKey ? 30 : 1;
      if (state.view === "web") { stepDays = state.granularity === "year" ? 365 : state.granularity === "month" ? 30.5 : stepDays; }
      state.setTime(state.time + sign * stepDays * DAY);
    } else if (key === "1") {
      state.setView("web");
      ev.preventDefault();
    } else if (key === "2") {
      state.setView("universe");
      ev.preventDefault();
    } else if (key === "3") {
      state.setView("transit");
      ev.preventDefault();
    } else if (key === "m" && sound) {
      ev.preventDefault();
      if (!ev.repeat) { sound.toggle(); }
    }
  });
}

function wireHash(state) {
  let timer = 0;
  function put() {
    window.clearTimeout(timer);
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
    if (state.options.introOff) { params.set("intro", "0"); }
    if (!state.options.grain) { params.set("grain", "0"); }
    if (COMIC || PIXEL) { params.set("skin", SKIN); if (!TWOS) { params.set("twos", "0"); } }
    if (REAL) { params.set("skin", SKIN); }
    if (ISLES) { params.set("skin", SKIN); }
    window.history.replaceState(null, "", "#" + params.toString());
  }
  function write() {
    window.clearTimeout(timer);
    timer = window.setTimeout(put, state.playing ? 400 : 120);
  }
  state.on("view", put); // at once: the page may load itself again right after (a forget made meanwhile)
  ["umode", "wmode", "entity", "time", "moment", "select", "picks", "lang", "legend"].forEach((ev) => state.on(ev, write));
  $("legend-toggle").addEventListener("click", write);
}

wireReveal();
boot();
