/* QuoteMem memory universe: the data loader and adapter.

   loadGraph() reads the memory graph of the user the console tab shows, through the console's
   own signed-in routes (api/users, then api/graph), and adaptGraph() turns the graph into the
   shape the views draw. adaptGraph() is pure (no DOM, storage or network), so a test can run it
   outside the browser on the same fixtures the dev server serves.

   Memory text and names live only in this page's memory. Only the viewer's choices are
   cached by figure-choice.js. The user id goes in a request body, never in a URL. */

const API = "../api/";
const KEY_STORE = "quotemem.console.key"; // the console's page key (sessionStorage, per tab)
const VIEW_USER = "quotemem.console.view_user"; // the user the console tab shows (sessionStorage)
const SAVED_USER = "quotemem.console.user"; // the viewer's saved choice of user (localStorage)

export const DAY_MS = 86400000;
const YEAR_MS = 365 * DAY_MS;
const RANGE_BACK_MS = 30 * YEAR_MS; // the time bar reaches at most 30 years back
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

/* The time bar: from local midnight on the 1st of the first told month (at most 30 years
   before now, and at least 180 days before it) to the last second of now's month (…:59.000). */
export function viewRange(nowMs, toldTimes, offset = null) {
  const told = toldTimes.filter(isTime);
  if (!isTime(nowMs) || !told.length) { return null; }
  const cal = calendar(offset);
  let from = Math.max(cal.monthStart(Math.min(...told)), cal.monthStart(nowMs - RANGE_BACK_MS));
  if (from > nowMs - RANGE_MIN_MS) { from = cal.monthStart(nowMs - RANGE_MIN_MS); }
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
   answer's truncated flag, forget mark and forgotten count. The views draw a memory at the
   time it was told (told_at_ms): the store's row time moves when the store is rebuilt. Kept
   as given: the entity order, and ids the graph left out (a truncated graph can name a
   predecessor it does not list); the shell's index tolerates both. */
export function adaptGraph(graph, options = {}) {
  const offset = Number.isFinite(options.tzOffsetMs) ? options.tzOffsetMs : null;
  const nowMs = graph && isTime(graph.now_ms) ? graph.now_ms : null;
  if (nowMs === null) { throw new Error("graph without a valid now_ms"); }
  const seen = new Set();
  const entities = [];
  (Array.isArray(graph.entities) ? graph.entities : []).forEach((e) => {
    if (!e || !isText(e.entity_id) || seen.has(e.entity_id)) { return; }
    seen.add(e.entity_id);
    entities.push({
      id: e.entity_id,
      type: ENTITY_TYPES.has(e.entity_type) ? e.entity_type : "other",
      names: names(e.names),
    });
  });
  const memories = [];
  const kept = new Set();
  (Array.isArray(graph.memories) ? graph.memories : []).forEach((m) => {
    if (!m || !isText(m.memory_id) || kept.has(m.memory_id)) { return; }
    kept.add(m.memory_id);
    const told = isTime(m.told_at_ms) ? m.told_at_ms : isTime(m.created_at_ms) ? m.created_at_ms : nowMs;
    const status = STATUSES.has(m.status) ? m.status : "current";
    const history = [{ status: "current", from_ms: told }];
    if (status !== "current") {
      const since = isTime(m.status_since_ms) ? m.status_since_ms : nowMs; // unknown: shown only at the present
      history.push({ status, from_ms: Math.max(told, since) });
    }
    memories.push({
      id: m.memory_id,
      statement: typeof m.statement === "string" ? m.statement : "",
      status,
      kind: KINDS.has(m.kind) ? m.kind : "state",
      created_at_ms: told,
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
    range: viewRange(nowMs, memories.map((m) => m.created_at_ms), offset),
    entities,
    memories,
    truncated: graph.truncated === true,
    forget_mark: typeof graph.forget_mark === "string" ? graph.forget_mark : null,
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

function readStore(area, key) {
  try { return window[area].getItem(key); } catch (e) { return null; }
}

async function call(method, route, body, signal) {
  const headers = { Accept: "application/json" };
  const key = readStore("sessionStorage", KEY_STORE);
  if (key) { headers["x-quotemem-console"] = key; }
  const init = { method, credentials: "same-origin", cache: "no-store", headers, signal };
  if (route === "places") { init.redirect = "error"; }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try { res = await fetch(API + route, init); } catch (err) { throw new LoadError("data", 0); }
  if (!res.ok) {
    // Read a refusal's body to its end: one left unread stays open until the read's signal
    // fires (readNeighbourhood's timeout), which cancels it as a second, aborted request.
    const detail = await res.json().catch(() => null);
    if (res.status === 401) {
      if (sessionOver) { sessionOver(); }
      throw new LoadError("session", 401);
    }
    const error = new LoadError("data", res.status);
    if (route === "places" && method === "POST") {
      error.code = detail?.code;
      error.field = detail?.field;
      error.retryAfter = detail?.retry_after_ms;
    }
    if (route.startsWith("place-model")) {
      const body = await res.json().catch(() => null);
      const detail = body?.error && typeof body.error === "object" ? body.error : body; // {code, message, ...}
      error.code = typeof detail?.code === "string" ? detail.code : undefined;
      error.detail = detail && typeof detail === "object" ? detail : null;
    }
    throw error;
  }
  return res;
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

/* A graph the service could not deliver because forgets kept changing it while it was built
   (429 delivery_busy) is asked for again, calmly: GRAPH_RETRIES more times, a moment apart. */
const GRAPH_RETRIES = 3;
const GRAPH_RETRY_MS = 800;

async function readGraph(user) {
  for (let attempt = 0; ; attempt += 1) {
    let res;
    try {
      res = await call("POST", "graph", { schema_version: 1, user_id: user });
    } catch (err) {
      if (!(err instanceof LoadError) || err.status !== 429 || attempt >= GRAPH_RETRIES) { throw err; }
      await new Promise((resolve) => { setTimeout(resolve, GRAPH_RETRY_MS * (attempt + 1)); });
      continue;
    }
    const text = await res.text();
    let graph;
    try { graph = JSON.parse(text); } catch (err) { throw new LoadError("data", res.status); }
    return { graph, text };
  }
}

/* Keep the graph independent of the optional figure request, including its retries. */
export const figureSyncKey = (user) => "quotemem.universe.figure-sync." + user;

export function figureVersion(user) {
  try { return JSON.parse(readStore("localStorage", figureSyncKey(user)))?.version || 0; }
  catch (err) { return 0; }
}

export async function readFigures(user) {
  const stamp = figureVersion(user);
  try {
    const response = await call("POST", "figures/index", { user_id: user }, AbortSignal.timeout(8000));
    const answer = await response.json();
    const figures = answer?.figures;
    if (figures && typeof figures === "object" && !Array.isArray(figures)) { return { stamp, figures }; }
  } catch (err) { /* The browser's copy still works. */ }
  return null;
}

export async function writeFigure(user, subject, look, n) {
  const body = { user_id: user, entity_id: subject, look, figure: n };
  return (await call("POST", "figures", body, AbortSignal.timeout(8000))).json();
}

/* The shown user's graph, adapted, and the still independent promise for the choices. */
export async function loadGraph() {
  const answer = await (await call("GET", "users")).json().catch(() => { throw new LoadError("data", 200); });
  const { user, count } = pickUser(answer, readStore("sessionStorage", VIEW_USER), readStore("localStorage", SAVED_USER));
  if (!user) { throw new LoadError("data", 200); }
  const listing = readGraph(user);
  const figures = readFigures(user);
  const { graph, text } = await listing;
  let data;
  try { data = adaptGraph(graph); } catch (err) { throw new LoadError("data", 200); }
  shown = { user, mark: data.forget_mark, memoryIds: data.memories.map((m) => m.id) };
  return { user, users: count, data, digest: await digest(text), figures };
}

/* The user, forget mark and memory ids of the graph this page loaded (null before it loads). */
let shown = null;
export function shownGraph() { return shown; }

/* The digest of a fresh read of the same user's graph. */
export async function graphDigest(user) {
  const { text } = await readGraph(user);
  return digest(text);
}

/* The graph has no pending flag. Read the smallest list page, even for an empty graph. */
export async function readPending(user) {
  const res = await call("POST", "memories", { user_id: user, status: "all", limit: 1 });
  return window.QMUniverse.pendingForget(await res.json());
}

/* The forget mark now (changed by every committed forget or erasure); undefined on failure. */
export async function readMark(user) {
  try {
    const res = await call("POST", "graph_mark", { schema_version: 1, user_id: user });
    const body = await res.json();
    return body && (typeof body.mark === "string" || body.mark === null) ? body.mark : undefined;
  } catch (err) { return undefined; }
}

/* What lies around one memory (the console's neighbourhood read): the other memories its message
   formed, those about the same subjects, and its changes. One call per selection (together.js),
   which drops an answer for an older selection or one read across a forget. */
export async function readNeighbourhood(user, memoryId) {
  const res = await call("POST", "neighbourhood", { user_id: user, memory_id: memoryId }, AbortSignal.timeout(8000));
  return res.json();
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

/* Keep the graph independent of photo availability. Only an open card asks for pixels. */
export async function photoIndex(user, memoryIds, subject) {
  const res = await call("POST", "attachments/index", {
    user_id: user, memory_ids: memoryIds, subject_id: subject,
  });
  return res.json();
}

export async function photoThumbs(user, itemIds) {
  const res = await call("POST", "attachments/thumbs", { user_id: user, item_ids: itemIds });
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
    batch.forEach(m => {
      const photos = data.memories[m.id] || [], n = photos.length;
      if (!n) { return; }
      const shapes = photos.filter(p => p.state === "shown").map(photoShape);
      m.photos = { shapes, hidden: n - shapes.length }; // the card's frames, before its own answer
      m.photoBadge = " · 📎 " + n;
    });
  }
}
