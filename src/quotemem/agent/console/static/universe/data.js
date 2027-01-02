import "./prefs.js";
/* QuoteMem memory universe: the data loader and adapter.

   loadGraph() reads the memory graph of the user the console tab shows, through the console's
   own signed-in routes (api/users, then api/graph), and adaptGraph() turns the graph into the
   shape the views draw. adaptGraph() is pure (no DOM, storage or network), so a test can run it
   outside the browser on the same fixtures the dev server serves.

   Memory text and names live only in this page's memory. Only the viewer's choices are
   cached by figure-choice.js. The user id goes in a request body, never in a URL. */

const API = "../api/";
const VIEW_USER = "quotemem.console.view_user"; // the user the console tab shows (sessionStorage)
const SAVED_USER = "quotemem.console.user"; // the viewer's saved choice of user (localStorage)

export const DAY_MS = 86400000;
const RANGE_MIN_MS = 180 * DAY_MS; // and always shows at least about half a year
const DATE_LIMIT = 8.64e15; // the largest time a JS Date can hold
const JOIN = " … "; // the parts of one message, quoted by one memory

const ENTITY_TYPES = new Set(["user", "person", "pet", "project", "place", "organization", "group",
  "activity", "object", "event", "other"]);
const STATUSES = new Set(["current", "past", "possibly_outdated"]);
const KINDS = new Set(["state", "event"]);
// The graph lists an entity's names in this order, so a label is the first ("descriptive": a
// subject without a proper name, described as the user would, such as "my neighbor")
const NAME_KINDS = new Set(["name", "alias", "former", "descriptive"]);
const RELATIONS = new Set(["update", "correct", "retract"]);
const ROLES = new Set(["user", "assistant"]);

/* Adapter ------------------------------------------------------------------------ */

const isTime = (v) => typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= DATE_LIMIT;
const isText = (v) => typeof v === "string" && v.length > 0;

/* Calendar months, either in the browser's own time zone (offset null) or at a fixed offset
   from UTC (a test pins it, so it reads the same anywhere). */
export function calendar(offset) {
  if (offset === null) {
    return {
      monthStart(ms, back = 0) { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth() - back, 1).getTime(); },
      monthEnd(ms) { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth() + 1, 1).getTime() - 1000; },
    };
  }
  return {
    monthStart(ms, back = 0) { const d = new Date(ms + offset); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - back, 1) - offset; },
    monthEnd(ms) { const d = new Date(ms + offset); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1) - offset - 1000; },
  };
}

/* Calendar bounds are dates encoded at UTC midnight, not instants. Put the same date
   on the viewer's calendar so a January 1 start never moves into the preceding year. */
function factStart(time, offset) {
  if (!time || !isTime(time.valid_from_ms)) { return null; }
  const ms = time.valid_from_ms;
  if (time.granularity === "HOUR") { return ms; }
  if (!["YEAR", "MONTH", "DAY"].includes(time.granularity)) { return null; }
  if (offset !== null) { return ms - offset; }
  const date = new Date(ms);
  return new Date(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()).getTime();
}

/* Include the earliest event, even a childhood memory recorded decades later. */
export function viewRange(nowMs, times, offset = null) {
  const starts = times.filter(isTime);
  if (!isTime(nowMs) || !starts.length) { return null; }
  const cal = calendar(offset);
  const from = cal.monthStart(Math.min(nowMs - RANGE_MIN_MS, ...starts));
  const to = cal.monthEnd(nowMs);
  return Number.isFinite(from) && Number.isFinite(to) && from < to ? { from_ms: from, to_ms: to } : null;
}

/* One quote per message: the message's parts joined, said when its first part was said. */
function messages(quotes) {
  const groups = new Map();
  (Array.isArray(quotes) ? quotes : []).forEach((q) => {
    if (!q || typeof q.text !== "string") { return; }
    const key = Number.isInteger(q.message) ? q.message : -1 - groups.size; // a quote without one stands alone
    if (!groups.has(key)) { groups.set(key, []); }
    groups.get(key).push(q);
  });
  const out = Array.from(groups, ([key, parts]) => {
    const said = parts.map((q) => q.said_at_ms).filter(isTime);
    return { key, parts, said: said.length ? Math.min(...said) : null };
  });
  // said ones first, oldest first; then the undated ones in message order
  out.sort((a, b) => (a.said === null) - (b.said === null) || (a.said ?? 0) - (b.said ?? 0) || a.key - b.key);
  return out.map(({ parts, said }) => ({
    role: ROLES.has(parts[0].role) ? parts[0].role : null,
    speaker: isText(parts[0].speaker) ? parts[0].speaker : null,
    said_at_ms: said,
    text: parts.map((q) => q.text).join(JOIN),
  }));
}

function names(list) {
  return (Array.isArray(list) ? list : [])
    .filter((n) => n && isText(n.name))
    .map((n) => ({ name: n.name, kind: NAME_KINDS.has(n.kind) ? n.kind : "alias" }));
}

const ids = (list) => (Array.isArray(list) ? list.filter(isText) : []);

/* A MemoryGraphV1 answer → the views' data (now_ms, range, entities, memories), plus the
   answer's truncated flag, forget mark and forgotten count. In the view model created_at_ms
   is the timeline position and granularity its precision: a fact stands at its own date
   (event_at_ms, event_granularity) once that date has begun, and where it was told until
   then, since the time bar ends with the present month. Telling and recording times stay
   separate for provenance. Kept as given: the entity order, and ids the graph left out (a
   truncated graph can name a predecessor it does not list); the shell's index tolerates
   both. */
export function adaptGraph(graph, options = {}) {
  const offset = Number.isFinite(options.tzOffsetMs) ? options.tzOffsetMs : null;
  let nowMs = graph && isTime(graph.now_ms) ? graph.now_ms : null;
  if (nowMs === null) { throw new Error("graph without a valid now_ms"); }
  if (options.demo && graph.memories?.length) {
    // End at the last day in the story, including anything the visitor has added.
    const latest = graph.memories.reduce((end, row) => Math.max(end,
      ...[row?.told_at_ms, row?.created_at_ms, row?.status_since_ms].filter(isTime)), 0);
    if (latest) { nowMs = Math.min(nowMs, latest); }
  }
  const seen = new Set();
  const entities = [];
  (Array.isArray(graph.entities) ? graph.entities : []).forEach((e) => {
    if (!e || !isText(e.entity_id) || seen.has(e.entity_id)) { return; }
    seen.add(e.entity_id);
    entities.push({
      id: e.entity_id,
      type: ENTITY_TYPES.has(e.entity_type) ? e.entity_type : "other",
      names: names(e.names),
      ...(["merge", "part"].includes(e.undo) ? { undo: e.undo } : {}),
      ...(e.entity_type === "pet" && e.species ? { species: e.species } : {}),
    });
  });
  const memories = [];
  const kept = new Set();
  (Array.isArray(graph.memories) ? graph.memories : []).forEach((m) => {
    if (!m || m.forgotten || !isText(m.memory_id) || kept.has(m.memory_id)) { return; }
    kept.add(m.memory_id);
    const told = isTime(m.told_at_ms) ? m.told_at_ms : isTime(m.created_at_ms) ? m.created_at_ms : nowMs;
    const start = factStart(m.time, offset);
    const begun = start !== null && start <= nowMs;
    const at = begun ? start : told;
    const precision = start === null ? null : m.time.granularity.toLowerCase();
    const status = STATUSES.has(m.status) ? m.status : "current";
    const history = [{ status: "current", from_ms: at }];
    if (status !== "current") {
      const since = isTime(m.status_since_ms) ? m.status_since_ms : nowMs; // unknown: shown only at the present
      history.push({ status, from_ms: Math.max(at, since) });
    }
    memories.push({
      id: m.memory_id,
      statement: typeof m.statement === "string" ? m.statement : "",
      status,
      kind: KINDS.has(m.kind) ? m.kind : "state",
      created_at_ms: at,
      granularity: begun ? precision : null, // null: the time it was told, shown as a day
      event_at_ms: start,
      event_granularity: precision,
      told_at_ms: told,
      recorded_at_ms: isTime(m.created_at_ms) ? m.created_at_ms : null,
      updated_at_ms: isTime(m.updated_at_ms) ? m.updated_at_ms : null,
      quotes: messages(m.quotes),
      source_removed: m.source_removed === true, // a forget removed its original words
      entity_id: isText(m.entity_id) ? m.entity_id : "user",
      about_entity_ids: ids(m.about_entity_ids),
      supersedes: ids(m.supersedes),
      superseded_by: isText(m.superseded_by) ? m.superseded_by : null,
      relation: RELATIONS.has(m.relation) ? m.relation : null,
      status_history: history,
    });
  });
  memories.sort((a, b) => a.created_at_ms - b.created_at_ms || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return {
    now_ms: nowMs,
    ...(Number.isSafeInteger(graph.scope_seq) ? { scope_seq: graph.scope_seq } : {}),
    range: viewRange(nowMs, memories.map((m) => m.created_at_ms), offset),
    entities,
    memories,
    truncated: graph.truncated === true,
    forget_mark: typeof graph.forget_mark === "string" ? graph.forget_mark : null,
    pending_forget: graph.pending_forget === true, // it leaves out what a running forget takes
    // How many memories forgets removed: a bare number, the same at every time and subject.
    // Absent (an older service) or not a positive whole number reads as none.
    forgotten: Number.isSafeInteger(graph.forgotten) && graph.forgotten > 0 ? graph.forgotten : 0,
  };
}

/* The way back to the console ---------------------------------------------------- */

/* The console opens this page over its memory drawer in a frame of this origin ("Open the
   universe here", views-memories.js), and the console's own page refuses to be framed. So a
   link back to the console from a framed page (the List tab, the brand, "Open in the table",
   the sign-in and "Back to the console" links) is not followed in the frame: the console is
   asked to close the frame and follow it (CONSOLE_LINK). The page on its own follows it. */
export const CONSOLE_LINK = "quotemem.console.link";

export function framedByConsole() {
  try {
    return window.parent !== window && window.parent.location.origin === window.location.origin;
  } catch (e) { return false; } // a frame of another origin: not the console's
}

export function toConsole(href) {
  const url = new URL(href, window.location.href).href;
  if (framedByConsole()) {
    window.parent.postMessage({ type: CONSOLE_LINK, href: url }, window.location.origin);
  } else {
    window.location.assign(url);
  }
}

/* A plain click on a link to the console's page (../, any fragment), when framed: before any
   other listener (the List tab's way back in history does not apply in a frame). */
export function followConsoleLinks() {
  if (!framedByConsole()) { return; }
  const home = new URL("../", window.location.href).href;
  document.addEventListener("click", (ev) => {
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    const a = ev.target && ev.target.closest ? ev.target.closest("a[href]") : null;
    if (!a) { return; }
    const url = new URL(a.getAttribute("href"), window.location.href);
    if (url.origin + url.pathname + url.search !== home) { return; }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    toConsole(url.href);
  }, true);
}

/* Loader ------------------------------------------------------------------------- */

export class LoadError extends Error {
  constructor(kind, status) { super(kind); this.kind = kind; this.status = status; } // kind: "session" or "data"
}

/* What to do when the service says that the console session is over, whichever read hears it. */
let sessionOver = null;
export function onSessionOver(fn) { sessionOver = fn; }

async function call(method, route, body, signal) {
  const headers = { Accept: "application/json" };
  const key = QMPrefs.pageKey();
  if (key) { headers["x-quotemem-console"] = key; }
  const init = { method, credentials: "same-origin", cache: "no-store", headers, signal };
  if (route === "places") { init.redirect = "error"; }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await (QMPrefs.trial ? QMPrefs.trial.answer(route, body) : fetch(API + route, init));
  } catch (err) { throw new LoadError("data", 0); }
  if (!res.ok) {
    // Read a refusal's body to its end: one left unread stays open until the read's signal
    // fires (readNeighbourhood's timeout), which cancels it as a second, aborted request.
    const detail = await res.json().catch(() => null);
    if (res.status === 401) {
      if (sessionOver) { sessionOver(); }
      const error = new LoadError("session", 401);
      error.missingKey = !key;
      throw error;
    }
    const error = new LoadError("data", res.status);
    error.code = detail?.code;
    if (route === "demo") { error.item = detail?.item; }
    if (route.startsWith("subject-photo") && detail?.message?.includes("quotemem doctor")) {
      error.needsDoctor = true;
    }
    error.retryAfter = Number(res.headers?.get("Retry-After")) || 0;
    if (route === "places" && method === "POST") {
      error.field = detail?.field;
      error.retryAfter = detail?.retry_after_ms;
    }
    if (route.startsWith("place-model")) {
      error.detail = detail && typeof detail === "object" ? detail : null;
    }
    throw error;
  }
  return res;
}

export async function demoRequest(body) {
  return (await call(body ? "POST" : "GET", "demo", body)).json();
}

/* A place operation starts work in the service. Reading the list never starts a download. */
export async function places(action, place) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const body = action === "build" ? { action, build: place } : action ? { action, place } : undefined;
    const response = await call(action ? "POST" : "GET", "places", body, controller.signal);
    return await response.json();
  } finally { clearTimeout(timer); }
}

/* A place model route (the models built from the user's photos). An error carries the service's
   stable code and its body (error.detail). */
export async function placeModel(route, body = {}, timeoutMs = 30000) {
  // The shown user's models (without user_id the service would use its default user).
  const request = shown?.user ? { user_id: shown.user, ...body } : body;
  const response = await call("POST", route, request, AbortSignal.timeout(timeoutMs));
  return { status: response.status, body: await response.json() };
}

/* The user the console tab shows; else the console's own pick (its saved choice, else the
   default user when the store holds it, else the first stored user, else the default).
   count: the users the store holds. The default user, listed for the pick when the store has
   none of it, holds no memories, so it is not counted. */
export function pickUser(answer, shown, saved) {
  const stored = (Array.isArray(answer && answer.users) ? answer.users : [])
    .map((u) => (u && isText(u.user_id) ? u.user_id : null)).filter(Boolean);
  const def = answer && isText(answer.default_user_id) ? answer.default_user_id : null;
  const listed = def && !stored.includes(def) ? [def, ...stored] : stored;
  const has = (id) => isText(id) && listed.includes(id);
  let user = null;
  if (has(shown)) { user = shown; }
  else if (has(saved)) { user = saved; }
  else if (def && stored.includes(def)) { user = def; }
  else { user = stored[0] || def; }
  return { user, count: stored.length };
}

/* A digest of a graph answer, to tell whether a later read says the same. The read's clock
   (now_ms) moves on every read, so it is left out. */
export async function digest(text) {
  const bytes = new TextEncoder().encode(text.replace(/"now_ms":\s*-?\d+/g, '"now_ms":0'));
  if (globalThis.crypto && globalThis.crypto.subtle) {
    const buf = await globalThis.crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  let h = 0x811c9dc5; // FNV-1a where Web Crypto is unavailable (a page not on a secure origin)
  for (const b of bytes) { h = Math.imul(h ^ b, 0x01000193) >>> 0; }
  return `fnv-${bytes.length}-${h.toString(16)}`;
}

/* Each attempt has its own timeout. The mark itself never waits on another mark. */
function read(route, body, timeout, told) {
  const send = () => call(body ? "POST" : "GET", route, body,
    timeout && AbortSignal.timeout(timeout));
  const look = body && (() => readForgets(body.user_id));
  return window.QMUniverse ? window.QMUniverse.delivered(send, look, told) : send();
}

async function readGraph(user, told) {
  const res = await read("graph", { schema_version: 1, user_id: user }, undefined, told);
  const text = await res.text();
  try {
    return { graph: JSON.parse(text), text };
  } catch (err) { throw new LoadError("data", res.status); }
}

/* The page is told, while a forget keeps the service from delivering the graph (preload.js),
   whether one runs. */
let graphBusy = null;
export function onGraphBusy(fn) { graphBusy = fn; }

/* Keep the graph independent of the optional figure request, including its retries. */
export const figureSyncKey = (user) => "quotemem.universe.figure-sync." + user;

export function figureVersion(user) {
  try { return JSON.parse(QMPrefs.getItem(figureSyncKey(user)))?.version || 0; }
  catch (err) { return 0; }
}

export async function readFigures(user) {
  const stamp = figureVersion(user);
  try {
    const response = await read("figures/index", { user_id: user }, 8000);
    const answer = await response.json();
    const figures = answer?.figures;
    if (figures && typeof figures === "object" && !Array.isArray(figures)) { return { stamp, figures }; }
  } catch (err) { /* The browser's copy still works. */ }
  return null;
}

export async function changePerson(user, body) {
  const response = await call("POST", "people", { user_id: user, ...body },
    AbortSignal.timeout(30000));
  const changed = await response.json();
  try { QMPrefs.setItem("quotemem.console.changed", String(Date.now())); } catch {}
  return changed;
}

export async function writeFigure(user, subject, look, n) {
  const body = { user_id: user, entity_id: subject, look, figure: n };
  return (await call("POST", "figures", body, AbortSignal.timeout(8000))).json();
}

/* The shown user's graph, adapted, and the still independent promise for the choices. */
export async function loadGraph() {
  const users = await read("users");
  const answer = await users.json().catch(() => { throw new LoadError("data", 200); });
  const { user, count } = pickUser(answer, QMPrefs.tab.getItem(VIEW_USER), QMPrefs.getItem(SAVED_USER));
  if (!user) { throw new LoadError("data", 200); }
  const listing = readGraph(user, (running) => graphBusy?.(running));
  const figures = readFigures(user);
  const { graph, text } = await listing;
  let data;
  try { data = adaptGraph(graph, { demo: QMPrefs.sample }); }
  catch (err) { throw new LoadError("data", 200); }
  shown = { user, mark: data.forget_mark, memoryIds: data.memories.map((m) => m.id) };
  const name = answer.users?.find((one) => one && one.user_id === user)?.label || user;
  return { user, name, users: count, data, digest: await digest(text), figures };
}

/* The user, forget mark and memory ids of the graph this page loaded (null before it loads). */
let shown = null;
export function shownGraph() { return shown; }

/* The digest of a fresh read of the same user's graph. */
export async function graphDigest(user) {
  const { text } = await readGraph(user);
  return digest(text);
}

/* The forget mark now (moved by every forget accepted, ended or committed, and every erasure) and
   whether a forget runs (pending_forget); null on failure. */
export async function readForgets(user) {
  try {
    const res = await call("POST", "graph_mark", { schema_version: 1, user_id: user });
    const body = await res.json();
    return body && (typeof body.mark === "string" || body.mark === null) ? body : null;
  } catch (err) { return null; }
}
/* The mark alone; undefined on failure. */
export async function readMark(user) { return (await readForgets(user))?.mark; }

/* What lies around one memory (the console's neighbourhood read): the other memories its message
   formed, those about the same subjects, and its changes. One call per selection (together.js),
   which drops an answer for an older selection or one read across a forget. */
export async function readNeighbourhood(user, memoryId) {
  const res = await read("neighbourhood", { user_id: user, memory_id: memoryId }, 8000);
  return res.json();
}

/* What a shop in Parallel City may recommend (real-shop.js): ids of memories only. `for`: for this
   one person alone; `picks` false: the pieces' names alone; `check`: reviewed indoors. */
export async function readShop(user, { picks = true, for: whom, check = false } = {}) {
  return (await read("shop", { user_id: user, ...(picks ? {} : { picks }),
    ...(whom ? { for: whom } : {}), ...(check ? { check: true } : {}) },
    check ? 25000 : 8000)).json();
}

/* Parallel City's place models: the list for one place, and one model's GLB. The bytes stay in this
   page's memory only (call() asks for no-store); a body over `limit` bytes is refused before it is
   all read. The user is the one the page shows, in the body as for every other route. */
export async function placeModels(place, user, signal) {
  return (await call("POST", "place-models", { place, ...(user ? { user_id: user } : {}) }, signal)).json();
}

export async function placeModelGlb(modelId, user, limit, signal) {
  const res = await call("POST", "place-model/glb", { model_id: modelId, ...(user ? { user_id: user } : {}) }, signal);
  const tooLarge = () => Object.assign(new Error("too_large"), { code: "too_large" });
  if (Number(res.headers.get("content-length")) > limit) { await res.body?.cancel(); throw tooLarge(); }
  if (!res.body || !res.body.getReader) {
    const whole = await res.arrayBuffer();
    if (whole.byteLength > limit) { throw tooLarge(); }
    return whole;
  }
  const reader = res.body.getReader();
  const parts = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) { break; }
    size += value.byteLength;
    if (size > limit) { await reader.cancel(); throw tooLarge(); }
    parts.push(value);
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const part of parts) { out.set(part, at); at += part.byteLength; }
  return out.buffer;
}

/* Use the console session of the graph the page shows for both portrait controls. */
export const portraitApi = {
  async readPhotos(route, body, current) {
    return (await read(route, body, 30000, current)).json();
  },
  async changePhotos(route, body) {
    return (await call("POST", route, body, AbortSignal.timeout(30000))).json();
  },
};

/* Keep the graph independent of photo availability. Only an open card asks for pixels. */
export async function photoIndex(user, memoryIds, subject) {
  const res = await read("attachments/index", {
    user_id: user, memory_ids: memoryIds, subject_id: subject,
  });
  return res.json();
}

export async function photoThumbs(user, itemIds) {
  const res = await read("attachments/thumbs", { user_id: user, item_ids: itemIds });
  return (await res.json()).items;
}

/* A frame's width over its height; a very long or tall picture is cut to fit. */
export function photoShape(photo) {
  return Math.min(1.6, Math.max(0.7, photo.w / photo.h || 1));
}

export async function countPhotos(user, memories) {
  for (let i = 0; i < memories.length; i += 200) {
    const batch = memories.slice(i, i + 200);
    const data = await photoIndex(user, batch.map(m => m.id));
    if (!data.has_attachments) { return; }
    batch.forEach(m => {
      const photos = data.memories[m.id] || [], n = photos.length;
      if (!n) { return; }
      const shapes = photos.filter(p => p.state === "shown").map(photoShape);
      m.photos = { shapes, hidden: n - shapes.length }; // the card's frames, before its own answer
      m.photoBadge = " · 📎 " + n;
    });
  }
}
