/* Place models: 3D models the service builds from 20 to 200 of the user's own photos of a real
   thing at a place (a facade, a statue), listed in the Place menu under their place.

   The browser reads each picked photo's GPS (photo-gps.js), then draws the photo again as a
   JPEG of at most 2048 pixels a side (as the console's subject photos are drawn: the bytes sent
   are new pixels, with no metadata) and sends it with the GPS, one photo at a time, each with a
   key of its own so that sending it again adds nothing. Memory photos are added by reference.

   Everything shown here lives only in this page. A listing that began before a change (a
   deletion here, a removed place, another tab's change signal, a forget) is dropped, never shown,
   and the list is read again. */
import { placeModel, photoIndex, photoThumbs, shownGraph, readMark } from "./data.js";
import { readGps } from "./photo-gps.js";
import { t, tn, number, getLang, formatDate } from "./i18n.js";

const MAX_SIDE = 2048;
const MIN_SIDE = 256;
const THUMB_SIDE = 96;
const MAX_BYTES = 11 * 1024 * 1024; // the service takes at most 12 MiB a picture
const POLL_MS = 1000;
const MEMORY_PHOTOS = 120; // the newest memory photos offered for a model
const PAD = 220; // the placement pad's size in CSS pixels
const CHANGED_KEY = "quotemem.console.changed";
const HOME = "waterfront"; // the built-in place (not a real place)
const ACTIVE = new Set(["queued", "running"]);
const ENGINE_ACTIVE = new Set(["downloading", "verifying"]);
const ENGINE_STEPS = new Set(["needs_download", "downloading", "verifying", "download_failed"]);
const IMAGE = /\.(jpe?g|png|webp|heic|heif)$/i;
const HEIC = /\.(heic|heif)$/i;
const VIDEO = /\.(mov|mp4|m4v)$/i;
const MODEL = /\.(glb|usdz)$/i;
const CHUNK = 3 * 1024 * 1024; // a video or model file goes in chunks (4 MiB of base64 at most)
const LAST_CHUNK_MS = 10 * 60 * 1000; // the last chunk waits for the service to check the whole file
const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const SVG = "http://www.w3.org/2000/svg";
const M_PER_DEG = 111320;

// Every stable code of the service has a sentence of its own; anything else reads as "unknown".
export const ERRORS = [
  "invalid_request", "capture_not_found", "model_not_found", "job_not_found", "place_not_found",
  "photo_not_found", "job_finished", "capture_busy", "too_many_photos", "photo_too_large",
  "photo_type_refused", "photo_unreadable", "photo_size_refused", "too_few_photos",
  "engine_not_ready", "engine_busy", "download_not_confirmed", "engine_file_refused", "upload_finishing", "model_space_full", "store_unavailable",
  "reconstruction_failed", "insufficient_memory", "disk_full", "helper_crashed", "helper_missing",
  "interrupted", "timeout", "model_too_large", "model_invalid", "photos_gone", "place_gone", "network",
];

export function errorText(code) {
  return t(ERRORS.includes(code) ? "pmodel.err." + code : code === "session" ? "pmodel.err.session" : "pmodel.err.unknown");
}

/* The code an answer or an exception carries. */
export function codeOf(error) {
  if (error?.status === 401) { return "session"; }
  if (error?.status === 0) { return "network"; }
  return typeof error?.code === "string" ? error.code : "unknown";
}

export function sizeText(bytes) {
  if (!(bytes > 0)) { return number(0) + " MB"; }
  if (bytes < 1_000_000) { return number(Math.max(1, Math.round(bytes / 1000))) + " KB"; }
  return number(Math.round(bytes / 100_000) / 10) + " MB";
}

export function etaText(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) { return ""; }
  if (seconds < 90) { return t("pmodel.eta_s", { n: number(Math.max(1, Math.round(seconds))) }); }
  if (seconds < 90 * 60) { return t("pmodel.eta_min", { n: number(Math.round(seconds / 60)) }); }
  return t("pmodel.eta_h", { n: number(Math.round(seconds / 360) / 10) });
}

/* One line for a job: what it does now, how far, and how long it may still take. */
export function jobLine(job, others = []) {
  if (job.state === "queued") {
    return others.some((o) => o.job_id !== job.job_id && o.state === "running") ? t("pmodel.waiting") : t("pmodel.queued");
  }
  if (job.state === "running") {
    const stage = job.stage ? t("pmodel.stage." + job.stage) : t("pmodel.stage.preparing");
    const eta = etaText(job.eta_s);
    return [stage, number(Math.floor(job.percent || 0)) + "%", eta, framesText(job.frames)].filter(Boolean).join(" · ");
  }
  if (job.state === "done") { return [t("pmodel.done"), framesText(job.frames)].filter(Boolean).join(" "); }
  if (job.state === "cancelled") { return t("pmodel.cancelled"); }
  return errorText(job.error?.code);
}

/* Why this computer builds nothing, in the page's language (the service's own sentence is English). */
export const REASONS = ["not_macos", "macos_too_old", "unsupported_hardware", "helper_missing",
  "unsupported_platform", "glibc_too_old", "insufficient_memory", "runtime_missing"];
export function reasonText(engine) {
  if (engine?.state !== "unsupported" || !REASONS.includes(engine.reason)) { return ""; }
  return t("pmodel.reason." + engine.reason, { version: engine.min_glibc });
}

/* How many video frames a build kept (null when it used no video). */
export function framesText(frames) {
  if (!frames || !(frames.videos > 0)) { return ""; }
  return tn("pmodel.frames", frames.videos, { kept: number(frames.kept || 0) });
}

/* The mean of points (each {lat, lon}), or null. */
export function meanPoint(points) {
  const good = points.filter((p) => p && Number.isFinite(p.lat) && Number.isFinite(p.lon));
  if (!good.length) { return null; }
  return { lat: good.reduce((s, p) => s + p.lat, 0) / good.length, lon: good.reduce((s, p) => s + p.lon, 0) / good.length };
}

/* Metres east and north of a reference point, and back. */
export function toMetres(ref, p) {
  return { e: (p.lon - ref.lon) * M_PER_DEG * Math.cos(ref.lat * Math.PI / 180), n: (p.lat - ref.lat) * M_PER_DEG };
}
export function fromMetres(ref, e, n) {
  return { lat: ref.lat + n / M_PER_DEG, lon: ref.lon + e / (M_PER_DEG * Math.cos(ref.lat * Math.PI / 180)) };
}

/* What a new build sends as its placement, always (without one the service would use the photos'
   GPS): a point, or the place's centre (lat and lon null, source place_center) turned and scaled. */
export function startPlacement(placement) {
  return { placement };
}

/* A name of 1 to 64 visible characters without links, as a square's. */
export function validName(text) {
  const label = text.trim();
  return Boolean(label) && [...label].length <= 64 && !/[\p{C}\p{Zl}\p{Zp}]|\/\/|^[a-z][a-z0-9+.-]*:\S/iu.test(label);
}

function requestKey() {
  if (globalThis.crypto?.randomUUID) { return globalThis.crypto.randomUUID(); }
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text) { node.textContent = text; }
  return node;
}
function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) { node.setAttribute(k, String(v)); }
  return node;
}
function button(key, text, click, cls = "place-action") {
  const node = element("button", cls, text);
  node.type = "button";
  if (key) { node.dataset.placeAction = key; }
  node.addEventListener("click", click);
  return node;
}

/* Draw a canvas at most `side` pixels a side; encode it as JPEG base64 (the subject photos' way). */
function draw(bitmap, side) {
  const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return canvas;
}
function encode(canvas, quality) {
  return canvas.toDataURL("image/jpeg", quality).split(",")[1] || "";
}

export function isHeic(file) {
  return /^image\/hei[cf]/.test(file.type || "") || HEIC.test(file.name || "");
}

/* What a picked file is: a photo, a video or a model file to import (by type, else by name). */
export function fileKind(file) {
  const name = file.name || "", type = file.type || "";
  if (/^video\//.test(type) || VIDEO.test(name)) { return "video"; }
  if (MODEL.test(name) || /^model\//.test(type)) { return "model"; }
  if (/^image\//.test(type) || IMAGE.test(name)) { return "photo"; }
  return null;
}

/* What the engine takes (Engine.inputs) as the file picker's list of types. */
export function acceptFor(inputs = ["photo"]) {
  const types = ["image/jpeg", "image/png", "image/webp", "image/heic", "image/heif", ".heic", ".heif"];
  if (inputs.includes("video")) { types.push("video/quicktime", "video/mp4", ".mov", ".mp4", ".m4v"); }
  if (inputs.includes("glb")) { types.push(".glb", "model/gltf-binary"); }
  if (inputs.includes("usdz")) { types.push(".usdz", "model/vnd.usdz+zip"); }
  return types.join(",");
}

/* A video or model file's type from its first bytes, as the service reads it: {kind, ext} with
   the dotted extension the later chunks must name, or null (not a file the service takes). */
const HEIF_BRANDS = new Set(["heic", "heix", "hevc", "hevx", "heim", "heis", "mif1", "msf1"]);
export function sniffFile(head) {
  const text = (from, to) => String.fromCharCode(...head.subarray(from, to));
  if (text(0, 4) === "glTF") { return { kind: "model", ext: ".glb" }; }
  if (head.length >= 30 && head[0] === 0x50 && head[1] === 0x4b && head[2] === 3 && head[3] === 4) {
    const size = head[26] | (head[27] << 8);
    const inner = text(30, 30 + size).split(".").pop();
    return ["usdc", "usda", "usd"].includes(inner) ? { kind: "model", ext: ".usdz" } : null;
  }
  if (head.length < 12 || text(4, 8) !== "ftyp") { return null; }
  const brand = text(8, 12);
  if (HEIF_BRANDS.has(brand)) { return null; } // a HEIC photo goes as a photo
  return { kind: "video", ext: brand === "qt  " ? ".mov" : ".mp4" };
}

/* The largest file of each kind the service takes, in bytes (videos and model files). */
export function fileLimit(file) {
  if (fileKind(file) === "video") { return 512 * 1024 * 1024; }
  return /\.usdz$/i.test(file.name || "") ? 100 * 1024 * 1024 : 40 * 1024 * 1024;
}

function base64(bytes) {
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) { text += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); }
  return btoa(text);
}

/* A picked file: its GPS (read first, the drawing drops it), new JPEG pixels and a thumbnail.
   Where the engine takes HEIC (a Mac), a HEIC photo is sent as it is: the service keeps its depth
   and gravity and reads its GPS itself. */
async function prepare(file, inputs = []) {
  if (isHeic(file) && inputs.includes("heic")) {
    if (file.size > MAX_BYTES) { throw Object.assign(new Error("large"), { code: "photo_too_large" }); }
    const picture = base64(new Uint8Array(await file.arrayBuffer()));
    let thumb = null;
    try {
      const bitmap = await window.createImageBitmap(file);
      thumb = "data:image/jpeg;base64," + encode(draw(bitmap, THUMB_SIDE), 0.8);
      bitmap.close?.();
    } catch (error) { /* this browser cannot draw HEIC: the tile shows a number */ }
    return { picture, thumb, gps: null };
  }
  const gps = await readGps(file);
  let bitmap;
  try { bitmap = await window.createImageBitmap(file); }
  catch (error) { throw Object.assign(new Error("decode"), { code: isHeic(file) ? "heic" : "photo_unreadable" }); }
  try {
    if (Math.min(bitmap.width, bitmap.height) < MIN_SIDE) { throw Object.assign(new Error("small"), { code: "photo_size_refused" }); }
    const big = draw(bitmap, MAX_SIDE);
    let picture = "", quality = 0.9;
    do { picture = encode(big, quality); quality -= 0.15; } while (picture.length * 3 / 4 > MAX_BYTES && quality > 0.3);
    if (picture.length * 3 / 4 > MAX_BYTES) { throw Object.assign(new Error("large"), { code: "photo_too_large" }); }
    const thumb = "data:image/jpeg;base64," + encode(draw(bitmap, THUMB_SIDE), 0.8);
    big.width = big.height = 0;
    return { picture, thumb, gps };
  } finally { bitmap.close?.(); }
}

/* Files from a drop: folders are walked where the browser lets a page read them. */
async function droppedFiles(transfer) {
  const entries = Array.from(transfer.items || []).map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.length) { return Array.from(transfer.files || []); }
  const files = [];
  async function walk(entry, depth) {
    if (files.length > 400 || depth > 4) { return; }
    if (entry.isFile) {
      files.push(await new Promise((resolve) => { entry.file(resolve, () => resolve(null)); }));
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((resolve) => { reader.readEntries(resolve, () => resolve([])); });
        if (!batch.length) { break; }
        for (const child of batch) { await walk(child, depth + 1); }
      }
    }
  }
  for (const entry of entries) { await walk(entry, 0); }
  return files.filter(Boolean);
}

/* The section of the Place menu. options: labelOf(placeId), centerOf(placeId) → {lat, lon,
   radius} or null, parsePoint(text), changed() (the menu draws again), root (the menu's node). */
export function placeModels(options) {
  const { labelOf, centerOf, parsePoint, changed, root } = options;
  let capability = null, models = [], jobs = [], captures = [];
  let loaded = false, failed = "", reading = false, generation = 0, timer = 0, open = false, disposed = false;
  let stale = false; // a forget happened after this page loaded: nothing more is read or shown
  const meters = new Map(); // job id → the nodes that show its progress
  const thumbs = new Map(); // photo id → a thumbnail drawn in this page
  const dialog = element("dialog", "place-dialog pmodel-dialog");
  dialog.setAttribute("aria-labelledby", "pmodel-heading");
  dialog.addEventListener("keydown", (event) => { event.stopPropagation(); });
  dialog.addEventListener("close", () => {
    session = null;
    dialog.replaceChildren();
    schedule();
    if (!root.contains(document.activeElement)) { options.back?.(); }
  });
  root.append(dialog);
  let session = null; // the dialog's own work (a build being prepared, a job being followed)

  const signal = () => { window.dispatchEvent(new CustomEvent("quotemem:place-models")); };

  /* Forget what this page holds and read again: nothing read before the change is shown. */
  function invalidate(close = false) {
    generation++;
    if (close && dialog.open) { dialog.close(); }
    if (close) { // a change elsewhere: show nothing of the old lists while they are read again
      thumbs.clear();
      models = jobs = captures = [];
      loaded = false;
      changed();
    }
    if (open) { refresh(); }
  }
  function storage(event) {
    if (event.key === null || event.key === CHANGED_KEY) { invalidate(true); }
  }
  function shown(event) { if (event.persisted) { invalidate(true); } }
  window.addEventListener("storage", storage);
  window.addEventListener("pageshow", shown);
  const forgot = () => invalidate(true);
  window.addEventListener("quotemem:memories-changed", forgot);
  // The city view asks to place a model it shows: {model_id, place}. When the list must be read
  // first, the editor opens only if the person has not moved on meanwhile: a key or a pointer
  // press after the request (Escape, Tab, a click) drops it, so it never opens late and never
  // takes the focus from where the person went. It never replaces a dialog already open.
  let adjustTicket = 0;
  const dropAdjust = () => { adjustTicket++; };
  document.addEventListener("keydown", dropAdjust, true);
  document.addEventListener("pointerdown", dropAdjust, true);
  async function adjustAsked(event) {
    const id = event.detail?.model_id;
    if (typeof id !== "string" || disposed || stale) { return; }
    const ticket = ++adjustTicket;
    if (!models.some((m) => m.model_id === id)) {
      await refresh();
      while (reading && !disposed && ticket === adjustTicket) { await pause(100); }
    }
    const model = models.find((m) => m.model_id === id);
    if (model && !disposed && ticket === adjustTicket && !dialog.open) { adjust(model); }
  }
  window.addEventListener("quotemem:place-model-adjust", adjustAsked);

  async function refresh() {
    if (disposed || reading || stale) { return; }
    reading = true;
    const start = generation;
    const graph = shownGraph();
    try {
      const [{ body }, mark] = await Promise.all([placeModel("place-models", {}),
        graph ? readMark(graph.user) : Promise.resolve(undefined)]);
      if (graph && mark !== undefined && mark !== graph.mark) {
        // A forget happened since this page loaded: show nothing of the answer; the page reloads.
        models = jobs = captures = [];
        thumbs.clear();
        stale = true;
        return;
      }
      if (start !== generation || disposed) { return; }
      capability = body.capability && typeof body.capability === "object" ? body.capability : null;
      models = Array.isArray(body.models) ? body.models : [];
      jobs = Array.isArray(body.jobs) ? body.jobs : [];
      captures = Array.isArray(body.captures) ? body.captures : [];
      loaded = true;
      failed = "";
    } catch (error) {
      if (start === generation) { failed = errorText(codeOf(error)); }
    } finally {
      reading = false;
      if (!disposed) {
        if (start !== generation && open && !stale) { setTimeout(refresh, 0); }
        changed();
        schedule();
      }
    }
  }

  function schedule() {
    clearTimeout(timer);
    if (disposed || stale || !(open || dialog.open)) { return; }
    if (!jobs.some((j) => ACTIVE.has(j.state)) && !fetching()) { return; }
    timer = setTimeout(poll, POLL_MS);
  }

  async function poll() {
    const start = generation;
    if (fetching()) {
      await pollEngine();
      if (start !== generation || disposed) { return; }
    }
    const active = jobs.filter((j) => ACTIVE.has(j.state));
    let ended = false;
    for (const job of active) {
      try {
        const { body } = await placeModel("place-model/job", { job_id: job.job_id });
        if (start !== generation || disposed) { return; }
        const next = body.job;
        if (!next || next.job_id !== job.job_id) { continue; }
        if (next.state !== job.state) { ended = ended || !ACTIVE.has(next.state); }
        jobs = jobs.map((j) => j.job_id === next.job_id ? next : j);
      } catch (error) {
        const code = codeOf(error);
        if (code === "job_not_found") { ended = true; }
        if (code === "session") { failed = errorText(code); changed(); return; }
      }
    }
    if (start !== generation || disposed) { return; }
    for (const job of jobs) { paint(job); }
    session?.job && session.repaint?.();
    if (ended) { signal(); await refresh(); return; }
    schedule();
  }

  function paint(job, fresh = false) {
    const nodes = meters.get(job.job_id);
    if (!nodes || !(fresh || nodes.text.isConnected)) { return; }
    nodes.text.textContent = jobLine(job, jobs);
    if (job.state === "running") { nodes.meter.value = job.percent || 0; }
    else { nodes.meter.removeAttribute("value"); }
  }

  /* The modelling engine ----
     On a Mac it is built in. Elsewhere it is a one-time download the user asks for here (the
     size and sources are shown on the button and beside it); until it is ready nothing builds. */

  function ready() { return capability?.engine?.state === "ready"; }
  // A model file is imported as it is: no engine needed, so Build stays open where GLB is taken.
  function canBuild() {
    const engine = capability?.engine;
    return ready() || (engine?.state !== "unsupported" && (engine?.inputs || []).includes("glb"));
  }
  const fetching = () => ENGINE_ACTIVE.has(capability?.engine?.state);

  function engineStep() {
    const engine = capability?.engine;
    if (!engine || !ENGINE_STEPS.has(engine.state)) { return null; }
    const box = element("div", "pmodel-engine");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", t("pmodel.engine_label"));
    const bytes = engine.download?.bytes || 0;
    const sources = [...new Set((engine.download?.items || []).map((item) => item.source).filter(Boolean))];
    box.append(element("p", "", t("pmodel.engine_about", {
      size: sizeText(bytes), sources: sources.join(", ") || t("pmodel.engine_sources") })));
    if (fetching()) {
      const meter = element("progress");
      meter.max = 100;
      meter.setAttribute("aria-hidden", "true");
      const line = element("p", "pmodel-engine-line");
      line.setAttribute("role", "status");
      engineNodes = { meter, line };
      paintEngine();
      const stop = button("pm-engine-cancel", t("pmodel.engine_cancel"), () => engineCall("place-model/engine/cancel", {}));
      stop.disabled = engineBusy;
      box.append(meter, line, stop);
      return box;
    }
    if (engine.state === "download_failed") {
      const reason = ["network", "checksum", "disk_full", "cancelled"].includes(engine.reason) ? engine.reason : "unknown";
      box.append(element("p", "pmodel-note", t("pmodel.engine_failed." + reason)));
    }
    const label = t(engine.state === "download_failed" ? "pmodel.engine_retry" : "pmodel.engine_download", { size: sizeText(bytes) });
    const go = button("pm-engine-install", label, () => engineCall("place-model/engine/install", { confirm_bytes: bytes }),
      "place-action place-primary");
    go.disabled = engineBusy || !(bytes > 0);
    box.append(go, byHand(engine));
    return box;
  }

  /* A file of the engine the user downloaded by hand (a slow connection): its official address,
     and the path where it now is on this computer. The service takes it only if it matches. */
  function byHand(engine) {
    const items = (engine.download?.items || []).filter((item) => /^https:\/\//.test(item.url || ""));
    const more = element("details", "pmodel-hand");
    more.append(element("summary", "", t("pmodel.hand_title")));
    if (items.length) {
      const list = element("ul", "pmodel-links");
      for (const item of items) {
        const link = element("a", "", item.name + " · " + sizeText(item.bytes));
        link.href = item.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        const row = element("li");
        row.append(link);
        list.append(row);
      }
      more.append(list);
    }
    const label = element("label", "pmodel-field", t("pmodel.hand_path"));
    const input = element("input");
    input.dir = "ltr";
    input.autocomplete = "off";
    input.spellcheck = false;
    label.append(input);
    const add = button("pm-engine-file", t("pmodel.hand_add"), () => {
      const path = input.value.trim();
      if (path) { engineCall("place-model/engine/file", { path }); }
    });
    add.disabled = engineBusy;
    more.append(element("p", "", t("pmodel.hand_about")), label, add);
    return more;
  }

  let engineNodes = null, engineBusy = false;
  function paintEngine() {
    const engine = capability?.engine;
    if (!engineNodes || !engine) { return; }
    const { meter, line } = engineNodes;
    if (engine.state === "downloading" && Number.isFinite(engine.percent)) { meter.value = engine.percent; }
    else { meter.removeAttribute("value"); }
    const d = engine.download || {};
    // Bytes and rate (a slow connection can take long; no guessed end time), else the percent.
    const got = Number.isFinite(d.received_bytes) && d.bytes > 0
      ? t("pmodel.engine_bytes", { got: sizeText(d.received_bytes), all: sizeText(d.bytes) })
      : number(Math.floor(engine.percent || 0)) + "%";
    const rate = Number.isFinite(d.bytes_per_second) && d.bytes_per_second > 0 ? " · " + sizeText(d.bytes_per_second) + "/s" : "";
    line.textContent = engine.state === "verifying" ? t("pmodel.engine_verifying")
      : Number.isFinite(d.retry_in) ? t("pmodel.engine_waiting", { n: got, s: number(Math.ceil(d.retry_in)) })
      : t("pmodel.engine_downloading", { n: got + rate });
  }

  async function engineCall(route, body) {
    if (engineBusy) { return; }
    engineBusy = true;
    changed();
    const start = generation;
    try {
      const { body: answer } = await placeModel(route, body);
      if (start === generation && answer.engine) { capability = { ...capability, engine: answer.engine }; }
      failed = "";
    } catch (error) {
      const engine = error.detail?.engine;
      if (engine && start === generation) { capability = { ...capability, engine }; }
      else { failed = errorText(codeOf(error)); }
    } finally {
      engineBusy = false;
      changed();
      schedule();
      if (ready()) { refresh(); }
    }
  }

  async function pollEngine() {
    const start = generation, before = capability?.engine?.state;
    try {
      const { body } = await placeModel("place-model/engine", {});
      if (start !== generation || disposed || !body.engine) { return; }
      capability = { ...capability, engine: body.engine };
    } catch (error) { if (codeOf(error) === "session") { failed = errorText("session"); changed(); return; } }
    if (capability?.engine?.state !== before) { changed(); } else { paintEngine(); }
    if (ready()) { refresh(); }
  }

  /* Dialogs ---- */

  function showDialog(title, ...body) {
    const heading = element("h2", "", title);
    heading.id = "pmodel-heading";
    dialog.removeAttribute("aria-describedby");
    dialog.replaceChildren(heading, ...body);
    if (!dialog.open) { dialog.showModal(); }
  }
  function actions(...items) {
    const row = element("div", "place-buttons");
    row.append(...items.filter(Boolean));
    return row;
  }
  function errorLine() {
    const line = element("p", "pmodel-error");
    line.id = "pmodel-error";
    line.setAttribute("role", "alert");
    return line;
  }

  function placeName(id) { return labelOf(id); }

  /* Placement: a point, a heading and a scale. The pad is a plain local frame (metres east and
     north, north up) around the place's centre or the photos' point: no map and no requests. */
  function placementEditor(start, place, proposal) {
    const center = centerOf(place);
    const draft = { ...start };
    const box = element("fieldset", "pmodel-placement");
    box.append(element("legend", "", t("pmodel.placement")));
    const where = element("p", "pmodel-where");
    where.id = "pmodel-where-" + Math.random().toString(36).slice(2);
    where.setAttribute("role", "status");
    const field = element("label", "pmodel-field", t("pmodel.point"));
    const input = element("input");
    input.dir = "ltr";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.placeholder = "43.3192, 11.3303";
    input.setAttribute("aria-describedby", where.id);
    field.append(input);
    // The city view's own frame of the place (place-frame.js) when there is one: the pad is the
    // plaza seen from above, its forward (-z) up; else metres east and north of a reference point.
    const frame = options.frameOf?.(place) || null;
    const range = frame ? Math.max(20, frame.radius) : center?.radius ? Math.max(60, center.radius * 1.25) : 150;
    const pad = svg("svg", { viewBox: `${-PAD / 2} ${-PAD / 2} ${PAD} ${PAD}`, class: "pmodel-pad", role: "img" });
    const ref = () => center || proposal() || (Number.isFinite(draft.lat) ? { lat: draft.lat, lon: draft.lon } : null);
    const unit = (PAD / 2 - 12) / range;
    const canPad = () => Boolean(frame || ref());
    const toPad = (p) => {
      if (!frame) { return toMetres(ref(), p); }
      const [x, z] = frame.toSite(p.lat, p.lon);
      return { e: x, n: -z };
    };
    const fromPad = (e, n) => (frame ? frame.fromSite(e, -n) : fromMetres(ref(), e, n));
    for (const r of [0.5, 1]) { pad.append(svg("circle", { r: r * range * unit, class: "pmodel-ring" })); }
    pad.append(svg("path", { d: `M0 ${-PAD / 2 + 4} l-5 9 h10 z`, class: "pmodel-north" }));
    const north = svg("text", { x: 9, y: -PAD / 2 + 13, class: "pmodel-north-label" });
    north.textContent = t("pmodel.north_short");
    pad.append(north, svg("path", { d: "M-6 0 H6 M0 -6 V6", class: "pmodel-center" }));
    if (frame) { // north as the plaza lies
      const at = center || { lat: 0, lon: 0 };
      const [nx, nz] = frame.axes(at.lat, at.lon).north;
      const turnNorth = `rotate(${(Math.atan2(nx, -nz) * 180 / Math.PI).toFixed(1)})`;
      pad.querySelector?.(".pmodel-north")?.setAttribute("transform", turnNorth);
      north.setAttribute("transform", turnNorth);
    }
    const photosDot = svg("circle", { r: 4, class: "pmodel-gps" });
    // A point on a plane, not a slider: an application region with its own keys and a live position.
    const marker = svg("g", { class: "pmodel-marker", tabindex: 0, role: "application", "aria-describedby": where.id });
    marker.append(svg("circle", { r: 9 }), svg("path", { d: "M0 -20 L-5 -9 H5 Z", class: "pmodel-heading-arrow" }));
    pad.append(photosDot, marker);
    const scaleLine = element("p", "pmodel-scale-note", t("pmodel.pad_scale", { n: number(Math.round(range)) }));
    const dial = element("div", "pmodel-numbers");
    function numberField(key, min, max, step, value) {
      const label = element("label", "pmodel-field", t("pmodel." + key));
      const node = element("input");
      node.type = "number";
      node.min = String(min);
      if (max !== null) { node.max = String(max); }
      node.step = String(step);
      node.value = String(value);
      node.inputMode = "decimal";
      label.append(node);
      dial.append(label);
      return node;
    }
    const heading = numberField("heading", 0, 359, 1, Math.round(draft.heading_deg || 0));
    const scale = numberField("scale", 0.01, 1000, 0.1, draft.scale_m || 1);
    const compass = svg("svg", { viewBox: "-24 -24 48 48", class: "pmodel-dial", "aria-hidden": "true" });
    const needle = svg("path", { d: "M0 -19 L-5 -4 H5 Z" });
    compass.append(svg("circle", { r: 21 }), needle);
    dial.prepend(compass);

    function describe() {
      const r = ref();
      if (!Number.isFinite(draft.lat) || !canPad()) {
        where.textContent = t("pmodel.at_center");
        marker.setAttribute("transform", "translate(0 0)");
          return;
      }
      const m = toPad(draft);
      const c = r ? toMetres(r, draft) : m; // the words say true east and north
      const x = Math.max(-range, Math.min(range, m.e)) * unit, y = -Math.max(-range, Math.min(range, m.n)) * unit;
      marker.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${draft.heading_deg || 0})`);
      const from = center ? "pmodel.from_center" : "pmodel.from_photos";
      const text = t(from, {
        e: number(Math.abs(Math.round(c.e))), n: number(Math.abs(Math.round(c.n))),
        ew: t(c.e < 0 ? "pmodel.dir.w" : "pmodel.dir.e"), ns: t(c.n < 0 ? "pmodel.dir.s" : "pmodel.dir.n"),
      });
      // On the reference point itself the source alone says where it is.
      const there = Math.hypot(c.e, c.n) < 0.5;
      where.textContent = t("pmodel.source." + draft.source) + (there ? "" : " · " + text);
      if (document.activeElement !== input) { input.value = `${+draft.lat.toFixed(6)}, ${+draft.lon.toFixed(6)}`; }
      const p = proposal();
      photosDot.setAttribute("visibility", p ? "visible" : "hidden");
      if (p) {
        const g = toPad(p);
        photosDot.setAttribute("cx", (Math.max(-range, Math.min(range, g.e)) * unit).toFixed(1));
        photosDot.setAttribute("cy", (-Math.max(-range, Math.min(range, g.n)) * unit).toFixed(1));
      }
    }
    marker.setAttribute("aria-label", t("pmodel.marker"));
    pad.setAttribute("aria-label", t("pmodel.pad"));
    function moveTo(e, n) {
      if (!canPad()) { return; }
      Object.assign(draft, fromPad(Math.max(-range, Math.min(range, e)), Math.max(-range, Math.min(range, n))), { source: "user" });
      describe();
    }
    function fromPointer(event) {
      const box = pad.getBoundingClientRect();
      const x = (event.clientX - box.left) / box.width * PAD - PAD / 2, y = (event.clientY - box.top) / box.height * PAD - PAD / 2;
      moveTo(x / unit, -y / unit);
    }
    let dragging = false;
    pad.addEventListener("pointerdown", (event) => {
      if (!canPad()) { return; }
      dragging = true;
      pad.setPointerCapture(event.pointerId);
      fromPointer(event);
      marker.focus({ preventScroll: true });
    });
    pad.addEventListener("pointermove", (event) => { if (dragging) { fromPointer(event); } });
    pad.addEventListener("pointerup", () => { dragging = false; });
    marker.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 10 : 1;
      const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[event.key];
      if (!d || !canPad()) { return; }
      event.preventDefault();
      const m = Number.isFinite(draft.lat) ? toPad(draft) : { e: 0, n: 0 };
      moveTo(m.e + d[0], m.n + d[1]);
    });
    input.addEventListener("change", () => {
      const point = parsePoint(input.value);
      if (point.error) { where.textContent = t("square." + point.error); return; }
      Object.assign(draft, { lat: point.latitude, lon: point.longitude, source: "user" });
      describe();
    });
    function turn(deg) {
      draft.heading_deg = ((Math.round(deg) % 360) + 360) % 360;
      heading.value = String(draft.heading_deg);
      needle.setAttribute("transform", `rotate(${draft.heading_deg})`);
      describe();
    }
    heading.addEventListener("input", () => { if (heading.value !== "" && Number.isFinite(+heading.value)) { turn(+heading.value); } });
    compass.addEventListener("pointerdown", (event) => {
      const box = compass.getBoundingClientRect();
      const x = event.clientX - box.left - box.width / 2, y = event.clientY - box.top - box.height / 2;
      turn(Math.atan2(x, -y) * 180 / Math.PI);
    });
    scale.addEventListener("input", () => { if (+scale.value > 0) { draft.scale_m = +scale.value; } });
    turn(draft.heading_deg || 0);
    box.append(field, where, pad, scaleLine, dial);
    return {
      node: box,
      follow() { // the photos' point moved; a point the user chose stays
        const p = proposal();
        if (draft.source !== "user" && p) { Object.assign(draft, p, { source: "exif" }); }
        describe();
      },
      value() {
        const turn = { heading_deg: draft.heading_deg || 0, scale_m: draft.scale_m > 0 ? draft.scale_m : 1 };
        // No point: the place's own origin (the middle of its scene), turned and scaled as chosen.
        if (!Number.isFinite(draft.lat)) { return { lat: null, lon: null, ...turn, source: "place_center" }; }
        return { lat: draft.lat, lon: draft.lon, ...turn, source: draft.source || "user" };
      },
      lang() { describe(); },
    };
  }

  /* Build: photos, placement, name and detail, then the job. */
  function build(place, resume = null) {
    if (!canBuild()) { return; }
    const min = capability.min_photos || 20, max = capability.max_photos || 200;
    const inputs = Array.isArray(capability.engine?.inputs) ? capability.engine.inputs : ["photo"];
    const s = session = { place, capture: resume, queue: [], uploading: false, local: new Map(), errors: [], job: null,
      resend: [] };
    const count = element("p", "pmodel-count");
    count.setAttribute("role", "status");
    const meter = element("progress", "pmodel-meter");
    meter.max = min;
    meter.setAttribute("aria-hidden", "true");
    const note = element("p", "pmodel-note");
    note.setAttribute("aria-live", "polite");
    const strip = element("ul", "pmodel-strip");
    strip.setAttribute("aria-label", t("pmodel.photos"));
    const drop = element("div", "pmodel-drop");
    const more = inputs.includes("video") ? " " + t("pmodel.drop_mac") : inputs.includes("glb") ? " " + t("pmodel.drop_glb") : "";
    drop.append(element("p", "", t("pmodel.drop") + more));
    const pick = (folder) => () => {
      const input = element("input");
      input.type = "file";
      input.multiple = true;
      input.accept = acceptFor(inputs);
      if (folder) { input.webkitdirectory = true; }
      input.addEventListener("change", () => add(Array.from(input.files || [])));
      input.click();
    };
    const pickers = element("div", "pmodel-pickers");
    pickers.append(button("pm-files", t("pmodel.pick"), pick(false)));
    if ("webkitdirectory" in HTMLInputElement.prototype) { pickers.append(button("pm-folder", t("pmodel.folder"), pick(true))); }
    const fromMemories = button("pm-memories", t("pmodel.from_memories"), () => chooseMemories());
    if (shownGraph()) { pickers.append(fromMemories); }
    drop.append(pickers);
    drop.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("is-over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
    drop.addEventListener("drop", async (event) => {
      event.preventDefault();
      drop.classList.remove("is-over");
      add(await droppedFiles(event.dataTransfer));
    });
    const chooser = element("div", "pmodel-chooser");
    chooser.hidden = true;

    const proposal = () => {
      // The waterfront is not a real place: photos' GPS means nothing there (the middle by default).
      if (place === HOME) { return null; }
      const p = s.capture?.proposed_placement;
      if (p && Number.isFinite(p.lat)) { return { lat: p.lat, lon: p.lon }; }
      return meanPoint([...s.local.values()].map((x) => x.gps));
    };
    const first = proposal(); // else no point: the service puts the model at the place's origin
    const editor = placementEditor({ lat: first?.lat, lon: first?.lon, heading_deg: 0, scale_m: 1,
      source: proposal() ? "exif" : "place_center" }, place, proposal);

    const fields = element("div", "pmodel-fields");
    const nameLabel = element("label", "pmodel-field", t("pmodel.name"));
    const name = element("input");
    name.autocomplete = "off";
    name.required = true;
    nameLabel.append(name);
    const detailLabel = element("label", "pmodel-field", t("pmodel.detail"));
    const detail = element("select");
    for (const d of capability.details || ["preview", "reduced", "medium", "full"]) { detail.add(new Option(t("pmodel.detail." + d), d)); }
    detail.value = (capability.details || []).includes("medium") ? "medium" : detail.options[0]?.value;
    detailLabel.append(detail);
    fields.append(nameLabel, detailLabel);
    const time = t(capability.engine?.id === "object_capture" ? "pmodel.time_mac" : "pmodel.time_cpu");
    const timeNote = element("p", "pmodel-time", time);
    const local = element("p", "pmodel-local", t("pmodel.local_only"));
    const error = errorLine();
    const start = button("pm-start", t("pmodel.start"), () => begin(), "place-action place-primary");
    const again = button("pm-resend", "", () => {
      s.queue.push(...s.resend.splice(0));
      s.errors = [];
      draw();
      pump();
    });
    again.hidden = true;
    const close = button("pm-close", t("card.close"), () => dialog.close());

    function draw() {
      const n = s.capture?.count || 0, videos = s.capture?.videos || 0, files = s.capture?.model_files || 0;
      const pending = s.queue.length + (s.uploading ? 1 : 0);
      const parts = [t("pmodel.count", { n: number(n), min: number(min), max: number(max) })];
      if (videos) { parts.push(tn("pmodel.n_videos", videos)); }
      if (files) { parts.push(tn("pmodel.n_models", files)); }
      if (s.sending) {
        parts.push(t("pmodel.sending", { name: s.sending.name,
          n: number(Math.floor(100 * s.sending.done / Math.max(1, s.sending.total))) }));
      } else if (pending) { parts.push(tn("pmodel.adding", pending)); }
      count.textContent = parts.join(" · ");
      meter.value = videos || files ? min : Math.min(n, min);
      const photos = s.capture?.photos || [];
      strip.replaceChildren(...photos.map((p, i) => {
        const item = element("li", "pmodel-photo");
        const src = thumbs.get(p.photo_id);
        const file = p.kind === "video" || p.kind === "model";
        if (src) {
          const image = element("img");
          image.src = src;
          image.alt = "";
          item.append(image);
        } else if (file) {
          const what = t(p.kind === "video" ? "pmodel.tile_video" : "pmodel.tile_model");
          const done = p.complete === false && p.total_bytes > 0
            ? " " + number(Math.floor(100 * (p.bytes || 0) / p.total_bytes)) + "%" : "";
          item.append(element("span", "pmodel-blank pmodel-file", what + done));
        } else { item.append(element("span", "pmodel-blank", number(i + 1))); }
        if (p.has_gps) { item.append(element("span", "pmodel-pin")); } // a dot: the photo has a location
        const label = file ? t(p.kind === "video" ? "pmodel.tile_video" : "pmodel.tile_model")
          : t(p.source === "memory" ? "pmodel.photo_memory" : "pmodel.photo_n", { n: number(i + 1) });
        const remove = button("pm-remove-" + p.photo_id, "×", () => removePhoto(p.photo_id), "pmodel-x");
        remove.setAttribute("aria-label", t("pmodel.remove_photo", { name: label }));
        remove.disabled = s.busy || Boolean((s.capture?.used_by || []).length);
        item.append(remove);
        return item;
      }));
      note.textContent = s.errors.length ? s.errors.join(" ") : "";
      // Files that got no answer go again only when the person says so (with the same request key).
      again.hidden = !s.resend.length || s.uploading;
      again.textContent = tn("pmodel.resend", s.resend.length);
      // A model file alone is imported as it is; otherwise 20+ photos or a video are built.
      const imported = files > 0 && n === 0 && videos === 0;
      const enough = imported || (ready() && (videos > 0 || (n >= min && n <= max)));
      start.textContent = t(imported ? "pmodel.import" : "pmodel.start");
      timeNote.textContent = imported ? t("pmodel.time_import") : ready() ? time : t("pmodel.engine_first");
      detailLabel.hidden = imported;
      start.disabled = s.busy || pending > 0 || !enough || !name.value.trim();
      editor.follow();
    }
    s.repaint = () => {};
    name.addEventListener("input", draw);

    // One capture for this dialog, even when a drop and a memory-photo Add ask at once.
    function ensureCapture() {
      if (s.capture) { return Promise.resolve(s.capture); }
      s.creating ||= placeModel("place-model/capture", {}).then(({ body }) => {
        s.capture = s.capture || body.capture;
        return s.capture;
      }).finally(() => { s.creating = null; });
      return s.creating;
    }

    function add(files) {
      if (session !== s) { return; }
      s.errors = [];
      const usable = [];
      let other = 0;
      for (const file of files) {
        const kind = fileKind(file);
        const ext = (file.name.match(MODEL) || [])[1]?.toLowerCase();
        if (!kind) { other++; }
        else if (kind === "video" && !inputs.includes("video")) { s.errors.push(t("pmodel.video_needs_mac", { name: file.name })); }
        else if (kind === "model" && !inputs.includes(ext)) { s.errors.push(t("pmodel.model_refused", { name: file.name })); }
        else if (kind !== "photo" && file.size > fileLimit(file)) {
          s.errors.push(t("pmodel.photo_failed", { name: file.name, reason: t("pmodel.file_too_large") }));
        } else { usable.push({ file, kind }); }
      }
      if (other) { s.errors.push(t("pmodel.skipped", { n: number(other) })); }
      const waiting = s.queue.filter((q) => q.kind === "photo").length + (s.uploading ? 1 : 0);
      let room = Math.max(0, max - (s.capture?.count || 0) - waiting);
      if (usable.filter((u) => u.kind === "photo").length > room) { s.errors.push(t("pmodel.full", { max: number(max) })); }
      for (const item of usable) {
        if (item.kind === "photo" && room-- <= 0) { continue; }
        s.queue.push({ ...item, key: requestKey() });
      }
      draw();
      pump();
    }

    async function pump() {
      if (s.uploading || session !== s) { return; }
      s.uploading = true;
      const start = generation;
      let heic = false;
      while (s.queue.length && session === s && start === generation) {
        const item = s.queue.shift();
        draw();
        if (item.kind !== "photo") { await sendFile(item, start); continue; }
        let prepared;
        try { prepared = await prepare(item.file, inputs); }
        catch (error) {
          if (error.code === "heic") { heic = true; } else { s.errors.push(t("pmodel.photo_failed", { name: item.file.name, reason: errorText(error.code) })); }
          continue;
        }
        let sent = null;
        for (let attempt = 0; attempt < 8 && !sent; attempt++) {
          try {
            const capture = await ensureCapture();
            const { body } = await placeModel("place-model/photo/put", { capture_id: capture.capture_id,
              request_key: item.key, picture: prepared.picture, gps: prepared.gps ? { lat: prepared.gps.lat, lon: prepared.gps.lon } : null });
            sent = body;
          } catch (error) {
            const code = codeOf(error);
            if (code === "network" && attempt === 0) { continue; } // the same key again adds nothing twice
            if (code === "upload_finishing") { await pause(2000); continue; } // still being checked
            s.errors.push(t("pmodel.photo_failed", { name: item.file.name, reason: errorText(code) }));
            if (code === "too_many_photos" || code === "session") { s.queue.length = 0; }
            break;
          }
        }
        if (sent && session === s && start === generation) {
          s.capture = sent.capture;
          thumbs.set(sent.photo.photo_id, prepared.thumb);
          s.local.set(sent.photo.photo_id, { gps: prepared.gps });
        }
      }
      if (heic) { s.errors.push(t("pmodel.heic")); }
      s.uploading = false;
      signal(); // the photo set changed
      if (session === s) { draw(); }
    }

    /* A video or model file, in order, in chunks; a lost answer resumes from what arrived. */
    async function sendFile(item, start) {
      const file = item.file, total = file.size;
      // Later chunks name the type as the service read it from the first bytes (".glb", ".mov").
      const sniffed = sniffFile(new Uint8Array(await file.slice(0, 64).arrayBuffer()));
      if (!sniffed) { s.errors.push(t("pmodel.photo_failed", { name: file.name, reason: errorText("photo_type_refused") })); return; }
      let offset = 0, kind = sniffed.kind, fileId = item.fileId || null, tries = 0;
      s.sending = { name: file.name, done: 0, total };
      while (offset < total && session === s && start === generation) {
        const bytes = new Uint8Array(await file.slice(offset, offset + CHUNK).arrayBuffer());
        const last = offset + bytes.length >= total; // the service checks the whole file then
        try {
          const capture = await ensureCapture();
          const { body } = await placeModel("place-model/file/put", { capture_id: capture.capture_id,
            request_key: item.key, offset, total_bytes: total, data: base64(bytes),
            ...(offset > 0 ? { kind, ext: sniffed.ext } : {}) }, last ? LAST_CHUNK_MS : undefined);
          fileId = body.file_id || fileId;
          item.fileId = fileId;
          s.capture = body.capture || s.capture;
          if (body.finishing && ++tries < 60) { await pause(2000); continue; } // checked by an earlier send
          kind = (body.capture?.photos || []).find((p) => p.photo_id === fileId)?.kind || kind;
          offset = Number.isFinite(body.received_bytes) ? body.received_bytes : offset + bytes.length;
          s.sending.done = offset;
          if (body.complete) { break; }
        } catch (error) {
          const code = codeOf(error);
          if (code !== "network") { // the service's own reason (a resend gets the first refusal again)
            s.errors.push(t("pmodel.photo_failed", { name: file.name, reason: errorText(code) }));
            break;
          }
          // No answer. Send again only knowing what arrived; else the person sends it again.
          const entry = fileId ? await fileNow(fileId) : undefined;
          if (entry === undefined || ++tries > 3) { s.resend.push(item); break; }
          if (entry?.complete) { break; }
          if (entry) { offset = entry.bytes; } // else the check refused it: the same send says why
        }
        if (session === s) { draw(); }
      }
      s.sending = null;
    }

    /* The upload as the service has it: its entry, null when the capture no longer holds it, or
       undefined when the capture could not be read. */
    async function fileNow(fileId) {
      try {
        const { body } = await placeModel("place-models", {});
        const capture = (body.captures || []).find((c) => c.capture_id === s.capture?.capture_id);
        if (!capture) { return undefined; }
        if (session === s) { s.capture = capture; }
        return capture.photos.find((p) => p.photo_id === fileId) || null;
      } catch (error) { return undefined; }
    }

    async function removePhoto(id) {
      if (!s.capture || s.busy) { return; }
      s.busy = true;
      draw();
      try {
        const { body } = await placeModel("place-model/photo/remove", { capture_id: s.capture.capture_id, photo_id: id });
        s.capture = body.capture;
        s.local.delete(id);
        thumbs.delete(id);
        s.errors = [];
        signal();
      } catch (error) { s.errors = [errorText(codeOf(error))]; }
      s.busy = false;
      if (session === s) { draw(); }
    }

    async function chooseMemories() {
      const graph = shownGraph();
      if (!graph) { return; }
      chooser.hidden = false;
      chooser.replaceChildren(element("p", "", t("pmodel.memories_loading")));
      const start = generation;
      try {
        const ids = graph.memoryIds.slice().reverse();
        const found = [];
        for (let i = 0; i < ids.length && found.length < MEMORY_PHOTOS; i += 200) {
          const data = await photoIndex(graph.user, ids.slice(i, i + 200));
          for (const id of ids.slice(i, i + 200)) {
            for (const p of data.memories?.[id] || []) {
              if (p.state === "shown" && !found.some((f) => f.item_id === p.item_id)) { found.push(p); }
            }
          }
        }
        const items = found.slice(0, MEMORY_PHOTOS);
        const images = new Map();
        for (let i = 0; i < items.length; i += 24) {
          for (const item of await photoThumbs(graph.user, items.slice(i, i + 24).map((p) => p.item_id))) {
            images.set(item.item_id, item.thumb);
          }
        }
        if (start !== generation || session !== s) { return; }
        const have = new Set((s.capture?.photos || []).map((p) => p.photo_id));
        const list = element("ul", "pmodel-strip pmodel-choose");
        const boxes = items.filter((p) => !have.has(p.item_id)).map((p, i) => {
          const item = element("li", "pmodel-photo");
          const label = element("label");
          const box = element("input");
          box.type = "checkbox";
          box.value = p.item_id;
          const image = element("img");
          if (images.get(p.item_id)) { image.src = images.get(p.item_id); }
          image.alt = t("pmodel.memory_photo", { n: number(i + 1) });
          label.append(box, image);
          item.append(label);
          list.append(item);
          return box;
        });
        const addButton = button("pm-add-memories", t("pmodel.add_memories"), async () => {
          const chosen = boxes.filter((b) => b.checked).map((b) => b.value);
          if (!chosen.length) { chooser.hidden = true; return; }
          addButton.disabled = true;
          try {
            const capture = await ensureCapture();
            const { body } = await placeModel("place-model/photo/add", { capture_id: capture.capture_id, attachment_ids: chosen });
            if (session !== s || start !== generation) { return; }
            s.capture = body.capture;
            chosen.forEach((id) => { if (images.get(id)) { thumbs.set(id, images.get(id)); } });
            signal();
            chooser.hidden = true;
          } catch (error) { s.errors = [errorText(codeOf(error))]; addButton.disabled = false; }
          draw();
        });
        chooser.replaceChildren(boxes.length ? list : element("p", "", t("pmodel.no_memory_photos")),
          actions(button("pm-memories-close", t("place.later"), () => { chooser.hidden = true; }), boxes.length ? addButton : null));
      } catch (error) {
        if (start === generation && session === s) { chooser.replaceChildren(element("p", "", errorText(codeOf(error)))); }
      }
    }

    async function begin() {
      error.textContent = "";
      if (!validName(name.value)) { error.textContent = t("square.invalidName"); name.focus(); return; }
      s.busy = true;
      draw();
      try {
        const { body } = await placeModel("place-model/start", { capture_id: s.capture.capture_id, place, name: name.value.trim(),
          detail: detail.value, ...startPlacement(editor.value()) });
        jobs = [...jobs.filter((j) => j.job_id !== body.job.job_id), body.job];
        follow(body.job);
        signal();
        refresh();
      } catch (failure) {
        s.busy = false;
        draw();
        error.textContent = errorText(codeOf(failure));
        if (failure.detail?.engine) { capability = { ...capability, engine: failure.detail.engine }; }
        if (codeOf(failure) === "engine_not_ready") { refresh(); } // the engine step shows again
      }
    }

    const photoBox = element("section", "pmodel-step");
    photoBox.append(element("h3", "", t("pmodel.photos")), count, meter, drop, chooser, strip, note, again);
    const settings = element("section", "pmodel-step");
    settings.append(element("h3", "", t("pmodel.about")), fields, editor.node, local, timeNote);
    dialog.classList.add("pmodel-build");
    showDialog(t("pmodel.title", { place: placeName(place) }), photoBox, settings, error, actions(close, start));
    draw();
    name.focus();
  }

  /* A job, followed in the dialog. */
  function follow(job) {
    const s = session = { job: job.job_id };
    dialog.classList.remove("pmodel-build");
    const line = element("p", "pmodel-line");
    line.setAttribute("role", "status");
    line.setAttribute("aria-live", "polite");
    const meter = element("progress");
    meter.max = 100;
    meter.setAttribute("aria-label", job.name || "");
    const buttons = element("div", "place-buttons");
    let last = "";
    s.repaint = () => {
      const now = jobs.find((j) => j.job_id === s.job) || job;
      const text = jobLine(now, jobs);
      line.textContent = text;
      if (now.state === "running") { meter.value = now.percent || 0; } else if (now.state === "done") { meter.value = 100; } else { meter.removeAttribute("value"); }
      meter.hidden = !ACTIVE.has(now.state) && now.state !== "done";
      if (last === now.state) { return; }
      last = now.state;
      const close = button("pm-close", t("card.close"), () => dialog.close());
      const items = [close];
      if (ACTIVE.has(now.state)) { items.push(button("pm-cancel", t("pmodel.cancel"), () => cancel(now))); }
      if (now.state === "failed" || now.state === "cancelled") {
        items.push(button("pm-restart", t("pmodel.restart"), () => restart(now), "place-action place-primary"));
      }
      buttons.replaceChildren(...items);
      // Close first: Enter on a fresh dialog never cancels a build.
      if (dialog.contains(document.activeElement) || document.activeElement === document.body) { close.focus(); }
    };
    showDialog(job.name || t("pmodel.model"), line, meter, buttons);
    s.repaint();
    schedule();
  }

  async function cancel(job) {
    try {
      const { body } = await placeModel("place-model/cancel", { job_id: job.job_id });
      jobs = jobs.map((j) => j.job_id === body.job.job_id ? body.job : j);
    } catch (error) {
      const finished = error.detail?.job;
      if (finished) { jobs = jobs.map((j) => j.job_id === finished.job_id ? finished : j); }
      else { announce(errorText(codeOf(error))); }
    }
    session?.repaint?.();
    signal();
    refresh();
  }

  async function restart(job) {
    try {
      const { body } = await placeModel("place-model/restart", { job_id: job.job_id });
      jobs = [...jobs, body.job];
      if (session?.job) { follow(body.job); }
    } catch (error) { announce(errorText(codeOf(error))); }
    refresh();
  }

  function announce(text) {
    if (dialog.open) {
      const line = dialog.querySelector(".pmodel-line, .pmodel-error");
      if (line) { line.textContent = text; return; }
    }
    failed = text;
    changed();
  }

  function rename(model) {
    session = { model: model.model_id };
    const label = element("label", "pmodel-field", t("pmodel.name"));
    const input = element("input");
    input.value = model.name;
    input.autocomplete = "off";
    label.append(input);
    const error = errorLine();
    const save = button("pm-save", t("pmodel.save"), async () => {
      if (!validName(input.value)) { error.textContent = t("square.invalidName"); input.focus(); return; }
      save.disabled = true;
      try {
        await placeModel("place-model/rename", { model_id: model.model_id, name: input.value.trim() });
        dialog.close();
        generation++;
        signal();
        refresh();
      } catch (failure) { save.disabled = false; error.textContent = errorText(codeOf(failure)); }
    }, "place-action place-primary");
    dialog.classList.remove("pmodel-build");
    showDialog(t("pmodel.rename_title"), label, error, actions(button("pm-close", t("place.later"), () => dialog.close()), save));
    input.select();
  }

  function adjust(model) {
    session = { model: model.model_id };
    const editor = placementEditor({ ...model.placement }, model.place, () => null);
    const error = errorLine();
    const save = button("pm-save", t("pmodel.save"), async () => {
      const placement = editor.value();
      save.disabled = true;
      try {
        await placeModel("place-model/placement", { model_id: model.model_id, placement });
        dialog.close();
        generation++;
        signal();
        refresh();
      } catch (failure) { save.disabled = false; error.textContent = errorText(codeOf(failure)); }
    }, "place-action place-primary");
    dialog.classList.add("pmodel-build");
    showDialog(t("pmodel.adjust_title", { name: model.name }), editor.node, error,
      actions(button("pm-close", t("place.later"), () => dialog.close()), save));
    editor.follow();
    dialog.querySelector(".pmodel-marker")?.focus();
  }

  const captureOf = (modelId) => captures.find((c) => (c.used_by || []).includes(modelId));

  function remove(model) {
    session = { model: model.model_id };
    const capture = captureOf(model.model_id);
    const uploads = capture ? capture.photos.filter((p) => p.source === "upload").length : 0;
    const built = capture ? models.filter((m) => (capture.used_by || []).includes(m.model_id)).length : 1;
    const detailLine = element("p", "", t("pmodel.delete_detail", { size: sizeText(model.bytes) }));
    detailLine.id = "pmodel-delete-detail";
    const items = [detailLine];
    let also = null;
    const more = element("p", "pmodel-also-detail");
    if (capture) {
      const label = element("label", "pmodel-check");
      also = element("input");
      also.type = "checkbox";
      label.append(also, document.createTextNode(" " + t("pmodel.also_photos")));
      const explain = () => {
        more.textContent = also.checked ? t("pmodel.also_detail", { n: number(uploads), models: number(built) }) : "";
      };
      also.addEventListener("change", explain);
      items.push(label, more);
    }
    const error = errorLine();
    const yes = button("pm-delete", t("pmodel.delete"), async () => {
      yes.disabled = true;
      try {
        const target = also?.checked ? { capture_id: capture.capture_id } : { model_id: model.model_id };
        await placeModel("place-model/delete", target);
        if (also?.checked) { capture.photos.forEach((p) => thumbs.delete(p.photo_id)); }
        models = models.filter((m) => m.model_id !== model.model_id);
        dialog.close();
        invalidate();
        signal();
      } catch (failure) { yes.disabled = false; error.textContent = errorText(codeOf(failure)); }
    }, "place-action place-primary");
    const later = button("pm-close", t("place.later"), () => dialog.close());
    dialog.classList.remove("pmodel-build");
    showDialog(t("pmodel.delete_title", { name: model.name }), ...items, error, actions(later, yes));
    dialog.setAttribute("aria-describedby", detailLine.id);
    later.focus();
  }

  function forgetCapture(capture) {
    session = { capture: capture.capture_id };
    const detailLine = element("p", "", t("pmodel.unfinished_delete", { n: number(capture.count) }));
    const error = errorLine();
    const yes = button("pm-delete", t("pmodel.delete"), async () => {
      yes.disabled = true;
      try {
        await placeModel("place-model/delete", { capture_id: capture.capture_id });
        capture.photos.forEach((p) => thumbs.delete(p.photo_id));
        dialog.close();
        invalidate();
      } catch (failure) { yes.disabled = false; error.textContent = errorText(codeOf(failure)); }
    }, "place-action place-primary");
    const later = button("pm-close", t("place.later"), () => dialog.close());
    dialog.classList.remove("pmodel-build");
    showDialog(t("pmodel.unfinished_title"), detailLine, error, actions(later, yes));
    later.focus();
  }

  async function dismissJob(job) {
    try { await placeModel("place-model/delete", { job_id: job.job_id }); }
    catch (error) { announce(errorText(codeOf(error))); }
    invalidate();
  }

  /* The menu ---- */

  function modelLine(model) {
    const item = element("li", "pmodel-item");
    item.setAttribute("aria-label", model.name);
    item.append(element("bdi", "pmodel-name", model.name));
    const p = model.provenance || {};
    const when = Date.parse(p.built_at);
    item.append(element("span", "pmodel-meta", [
      p.method === "imported" ? "" : tn("pmodel.photos_used", p.photos_used || 0),
      t(p.method === "imported" ? "pmodel.method.imported" : p.method === "object_capture" ? "pmodel.method.mac" : "pmodel.method.local"),
      p.metric === false ? t("pmodel.no_scale") : "",
      Number.isFinite(when) ? formatDate(when) : "",
      sizeText(model.bytes),
    ].filter(Boolean).join(" · ")));
    const tools = element("span", "pmodel-tools");
    const named = (node, key) => { node.setAttribute("aria-label", t(key) + " · " + model.name); return node; };
    tools.append(
      named(button("pm-rename-" + model.model_id, t("pmodel.rename"), () => rename(model)), "pmodel.rename"),
      named(button("pm-place-" + model.model_id, t("pmodel.adjust"), () => adjust(model)), "pmodel.adjust"),
      named(button("pm-delete-" + model.model_id, t("pmodel.delete"), () => remove(model)), "pmodel.delete"));
    item.append(tools);
    return item;
  }

  function jobItem(job) {
    const item = element("li", "pmodel-item pmodel-job");
    item.setAttribute("aria-label", job.name);
    item.append(element("bdi", "pmodel-name", job.name));
    const meter = element("progress");
    meter.max = 100;
    meter.setAttribute("aria-hidden", "true");
    const text = element("span", "pmodel-meta");
    meters.set(job.job_id, { meter, text });
    item.append(meter, text);
    const tools = element("span", "pmodel-tools");
    if (ACTIVE.has(job.state)) {
      tools.append(button("pm-show-" + job.job_id, t("pmodel.show"), () => follow(job)),
        button("pm-cancel-" + job.job_id, t("pmodel.cancel"), () => cancel(job)));
    } else {
      tools.append(button("pm-restart-" + job.job_id, t("pmodel.restart"), () => restart(job)),
        button("pm-dismiss-" + job.job_id, t("pmodel.dismiss"), () => dismissJob(job)));
    }
    meter.hidden = !ACTIVE.has(job.state);
    item.append(tools);
    paint(job, true);
    return item;
  }

  return {
    /* The models, jobs and build button of one place, under its row. */
    rowPart(row) {
      if (QMPrefs.phone) { return null; } // a phone sees the models in the place, and changes none
      const part = element("div", "pmodel-part");
      const own = models.filter((m) => m.place === row.id);
      const pending = jobs.filter((j) => j.place === row.id && j.state !== "done");
      if (own.length || pending.length) {
        const list = element("ul", "pmodel-list");
        list.setAttribute("aria-label", t("pmodel.list", { place: labelOf(row.id) }));
        list.append(...pending.map(jobItem), ...own.map(modelLine));
        part.append(list);
      }
      if (canBuild()) {
        const start = button("pm-build-" + row.id, t("pmodel.build"), () => build(row.id));
        start.setAttribute("aria-haspopup", "dialog");
        start.setAttribute("aria-label", t("pmodel.build") + " · " + labelOf(row.id));
        part.append(start);
      }
      return part.childNodes.length ? part : null;
    },
    /* What applies to every place: why building is off, and photo sets not built yet. */
    footer(current) {
      if (QMPrefs.phone) { return null; }
      const box = element("div", "pmodel-footer");
      if (failed) { box.append(element("p", "pmodel-note", failed)); }
      else if (loaded && capability && !ready()) {
        const step = engineStep();
        if (step) { box.append(step); }
        else {
          const why = reasonText(capability.engine);
          if (why || capability.message) { box.append(element("p", "pmodel-note", why || capability.message)); }
        }
      }
      const unfinished = captures.filter((c) => !(c.used_by || []).length && c.count > 0);
      for (const capture of unfinished) {
        const line = element("div", "pmodel-item pmodel-unfinished");
        line.append(element("span", "pmodel-meta", tn("pmodel.unfinished", capture.count)));
        const tools = element("span", "pmodel-tools");
        if (canBuild()) {
          tools.append(button("pm-continue-" + capture.capture_id, t("pmodel.continue"), () => build(current, capture)));
        }
        tools.append(button("pm-forget-" + capture.capture_id, t("pmodel.delete"), () => forgetCapture(capture)));
        line.append(tools);
        box.append(line);
      }
      return box.childNodes.length ? box : null;
    },
    /* What decides the menu's structure (progress alone is painted in place). */
    key() {
      const engine = capability?.engine;
      return JSON.stringify([getLang(), loaded, failed, engine?.id, engine?.state, engine?.reason,
        engine?.download?.bytes, capability?.message, engineBusy,
        models.map((m) => [m.model_id, m.name, m.place, m.bytes, m.rev]),
        jobs.map((j) => [j.job_id, j.state, j.place]), captures.map((c) => [c.capture_id, c.count, c.used_by])]);
    },
    opened() { open = true; refresh(); },
    closed() { open = false; schedule(); },
    placeRemoved(id) {
      models = models.filter((m) => m.place !== id);
      jobs = jobs.filter((j) => j.place !== id);
      if (session?.place === id && dialog.open) { dialog.close(); }
      invalidate();
    },
    hide() { open = false; clearTimeout(timer); if (dialog.open) { dialog.close(); } },
    dispose() {
      disposed = true;
      clearTimeout(timer);
      window.removeEventListener("storage", storage);
      window.removeEventListener("pageshow", shown);
      window.removeEventListener("quotemem:memories-changed", forgot);
      window.removeEventListener("quotemem:place-model-adjust", adjustAsked);
      document.removeEventListener("keydown", dropAdjust, true);
      document.removeEventListener("pointerdown", dropAdjust, true);
      if (dialog.open) { dialog.close(); }
      dialog.remove();
      thumbs.clear();
    },
  };
}
