import "./prefs.js";
/* Parallel City: one place per scene. The service owns the files and download;
   this browser alone keeps the choice, and only this visit can switch on completion. */
import { handheld } from "./real-budget.js";
import { places } from "./data.js";
import { t, onLang, number, getLang } from "./i18n.js";
import { reloadLook } from "./skin.js";
import { placeModels } from "./real-place-models.js";
import { placeFrame, framePack, sharedFrame } from "./place-frame.js";
import { LYON_WAY } from "./real-way-lyon.js";
import { LYON_FRONTS } from "./real-fronts-lyon.js";
import { LYON_HALLS } from "./real-hall-lyon.js";
import { createWayFronts } from "./real-way-fronts.js";

const LYON = "lyon-bellecour";
export const PLACE_WAYS = Object.freeze({ [LYON]: Object.freeze([LYON_WAY]) });
export const PLACE_FRONTS = Object.freeze({ [LYON]: LYON_FRONTS });
export const PLACE_HALLS = Object.freeze({ [LYON]: LYON_HALLS });
export const PLACE_PALACES = Object.freeze({
  [LYON]: async () => {
    const [{ site }, { palace }] = await Promise.all([import("./real-palace-lyon.js"), import("./real-palace.js")]);
    return options => palace(site, options);
  },
});
export const PLACE_CABLES = Object.freeze({
  [LYON]: async () => {
    const [data, lift] = await Promise.all([import("./real-cable-lyon.js"), import("./real-cable-model.js")]);
    return { ...data, ...lift };
  },
});
export { createWayFronts };
const HOME = "waterfront";
const LYON_CENTER = { lat: 45.7578, lon: 4.8327, radius: 120 }; // the gravel of Place Bellecour
// The waterfront is not a real place: the city view draws it around latitude 0, longitude 0.
const WATERFRONT_FRAME = { lat: 0, lon: 0, radius: 60 };
// A paired phone visits the places its computer holds. Getting, building and removing them is done there.
const visitor = () => QMPrefs.phone;
const littleMemory = () => (window.navigator?.deviceMemory || 8) <= 4;
const BUILT_IN = { id: HOME, built_in: true, state: "ready" };
const KEY = "quotemem.universe.place";
const PROVIDERS = { geofabrik: "Geofabrik", vk: "VK Maps", coffee: "Private.coffee" };
const providerOrder = Object.keys(PROVIDERS);
const mainlandZones = new Set(["Asia/Shanghai", "Asia/Urumqi", "Asia/Chongqing",
  "Asia/Chungking", "Asia/Harbin", "Asia/Kashgar", "PRC"]);
// A suggestion only. The next submission still needs a click on Send and build.
export function nextMapOperator(build, selected) {
  if (build?.state !== "failed" ||
      !["unreachable", "network", "busy_service", "timeout"].includes(build.error)) { return; }
  const current = build.operator || selected;
  if (!providerOrder.includes(current)) { return; }
  const failed = new Set((build.failures || []).map(failure => failure.operator));
  const start = providerOrder.indexOf(current) + 1;
  return [...providerOrder.slice(start), ...providerOrder.slice(0, start - 1)]
    .find(key => !failed.has(key));
}
const LIGHT = {
  morning: Date.UTC(2026, 6, 5, 7), noon: Date.UTC(2026, 6, 5, 11, 40),
  sunset: Date.UTC(2026, 6, 5, 18, 15), dusk: Date.UTC(2026, 6, 5, 19, 40), now: null,
};
// A held developer date also holds the calendar for repeatable views.
const EDITIONS = new Map([[LYON, {
  key: "christmas", load: () => import("./real-season.js"),
  light: {
    morning: Date.UTC(2026, 11, 24, 8, 45), noon: Date.UTC(2026, 11, 24, 11, 40),
    sunset: Date.UTC(2026, 11, 24, 15, 50), dusk: Date.UTC(2026, 11, 24, 16, 24), now: null,
  },
  active: date => date.getMonth() === 11 || date.getMonth() === 0 ||
    (date.getMonth() === 1 && date.getDate() === 1),
}]]);

// A shop behind a front of the place. Its doorway: the middle of the sill in the pack's own metres
// (e, n, y), the way it faces (degrees from the pack's north) and its size. The display windows
// beside it have the same height; u: metres from the door along the front, to a visitor's right.
const SHOPS = new Map([[LYON, {
  name: "Maison Souvenir", load: () => import("./real-shop.js"),
  door: { e: 7.41, n: 74.34, y: -0.63, yaw: 201.3, width: 2.95, height: 3.03 },
  windows: [{ u: 3.51, width: 2.67 }, { u: 6.71, width: 2.38 }],
}]]);

function editionFor(id, date) {
  const edition = EDITIONS.get(id);
  if (!edition) { return; }
  const saved = read("." + edition.key);
  if (saved === "on" || (saved !== "off" && edition.active(date))) { return edition; }
}

const active = (row) => row.state === "downloading" || row.state === "checking";
const size = (bytes) => number(bytes < 10_000_000 ? Math.round(bytes / 100_000) / 10 :
  Math.round(bytes / 1_000_000)) + " MB";
const nameOf = (id) => {
  const key = "place." + id;
  return t(key) === key ? id : t(key);
};

const localId = /^local-[0-9a-f]{32}$/;
const credit = "© OpenStreetMap contributors · ODbL 1.0";
const labelOf = (row) => row.local ? row.site?.names[getLang()] || t("place.unavailable") : nameOf(row.id);

// Only an installed row returned by this console can introduce a site. Never
// interpret a saved preference, query string or pack field as its address.
export async function localPlace(row) {
  if (row.local !== true || !localId.test(row.id) || row.state !== "ready") { throw new Error("place"); }
  const response = await fetch(QMPrefs.places + row.id + "/pack.json", {
    cache: "no-store", credentials: "same-origin", redirect: "error",
  });
  if (!response.ok) { throw new Error("place"); }
  const doc = await response.json();
  const s = doc?.site;
  const anchor = doc?.frame?.web_anchor;
  if (doc?.name !== row.id || s?.name !== row.id || s.style !== 2 || doc.version !== row.version ||
      ![s.lat, s.lon, s.radius, s.bearing, s.maxPlaza, s.haze?.near, s.haze?.far, anchor?.e, anchor?.n].every(Number.isFinite) ||
      Math.abs(s.lat) > 90 || Math.abs(s.lon) > 180 || s.bearing < 0 || s.bearing >= 360 ||
      s.radius < 40 || s.radius > 350 || s.maxPlaza <= 0 || s.maxPlaza > s.radius ||
      Math.max(Math.abs(anchor.e), Math.abs(anchor.n)) >= s.radius ||
      s.haze.near <= 0 || s.haze.near >= s.haze.far || typeof s.zone !== "string" || !s.zone ||
      !["en", "zh"].every((key) => typeof s.names?.[key] === "string" && s.names[key].trim() && s.source?.[key] === credit)) {
    throw new Error("place");
  }
  const names = { en: s.names.en.trim(), zh: s.names.zh.trim() };
  return { ...row, doc, site: { ...s, names, get place() { return names[getLang()]; } } };
}

function read(key) { return QMPrefs.getItem(KEY + key, true); }
function keep(key, value) { QMPrefs.setItem(KEY + key, value, true); }

export function supportsPlace(gl) {
  // The ground uses a texture array and 4096 px maps. The lights and shadows share the fragment units.
  return Boolean((globalThis.window?.navigator?.deviceMemory || 8) >= 4 && gl && gl.texImage3D && gl.getParameter(gl.MAX_TEXTURE_SIZE) >= 4096
    && gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) >= 4096 && gl.getParameter(gl.MAX_TEXTURE_IMAGE_UNITS) >= 16);
}

export function progress(row) {
  return Math.min(100, Math.max(0, Math.floor(100 * (row.bytes_done || 0) / row.bytes)));
}

export function problem(row) {
  if (row.error === "disk_full" && row.bytes_needed > 0) { return t("place.space", { size: size(row.bytes_needed) }); }
  const code = ["disk_full", "network", "checksum", "refused", "cancelled"].includes(row.error) ? row.error : "error";
  return t("place." + code);
}

// Decimal degrees, or whole degrees with minutes and optional seconds.
function angle(text) {
  const parts = /^([NSEW])?\s*([+-]?)(\d{1,3}(?:\.\d+)?|\.\d+)\s*(?:°\s*([^NSEW]*))?([NSEW])?$/.exec(text);
  if (!parts) { return null; }
  const [, before, sign, degrees, fraction, after] = parts;
  if (before && after) { return null; }
  let value = Number(degrees);
  if (fraction) {
    const dms = /^(\d{1,2}(?:\.\d+)?)\s*'(?:\s*(\d{1,2}(?:\.\d+)?)\s*")?$/.exec(fraction.trim());
    if (!dms || degrees.includes(".") || dms[2] && dms[1].includes(".")) { return null; }
    const minutes = Number(dms[1]), seconds = Number(dms[2] || 0);
    if (minutes >= 60 || seconds >= 60) { return null; }
    value += minutes / 60 + seconds / 3600;
  }
  const direction = before || after;
  const negative = direction === "S" || direction === "W";
  return { direction, conflict: direction && sign && negative !== (sign === "-"),
    value: negative || sign === "-" ? -value : value };
}

export function parsePoint(input) {
  const invalid = { error: "point" };
  if (input.length > 160) { return invalid; }
  let text = input.trim().toUpperCase().replace(/，/g, ",").replace(/−/g, "-")
    .replace(/[′’]/g, "'").replace(/″|”|''/g, '"').replace(/º/g, "°");
  if (/^\(.*\)$|^\[.*\]$|^（.*）$/s.test(text)) { text = text.slice(1, -1).trim(); }
  // Try only explicit separators. Never infer a missing sign or silently swap axes.
  const cuts = text.includes(",") ? /,/g : /\s+|(?<=[NS])(?=[+-]?\d)|(?<=["'°])(?=[EW])/g;
  let error = "point";
  for (const cut of text.matchAll(cuts)) {
    const lat = angle(text.slice(0, cut.index).trim());
    const lon = angle(text.slice(cut.index + cut[0].length).trim());
    if (!lat || !lon) { continue; }
    const latitude = lat.value, longitude = lon.value;
    if (lat.conflict || lon.conflict) { return { error: "sign" }; }
    if (/[EW]/.test(lat.direction) || /[NS]/.test(lon.direction) ||
        Math.abs(latitude) > 90 && Math.abs(longitude) <= 90) {
      error = "order";
      continue;
    }
    if (Math.abs(latitude) > 85 || Math.abs(longitude) > 179.95) { return { error: "range" }; }
    return { latitude, longitude };
  }
  return { error };
}

async function catalogue() {
  const { places: rows, build } = await places();
  if (!Array.isArray(rows)) { throw new Error("places"); }
  const known = rows.filter((r) => r.id === HOME && r.built_in ||
    (r.bytes > 0 && r.installed_bytes > 0 && (r.local === true ? localId.test(r.id) :
      !r.local && (r.id === LYON || r.id === HOME))));
  if (!known.some((r) => r.id === HOME)) { throw new Error("places"); }
  return { build, rows: known };
}

// A phone's browser closes a page that takes too much memory and loads it again by itself. The mark of
// an opening that never finished then leads to the waterfront instead of the same end once more.
const opens = {
  begin() {
    const unfinished = QMPrefs.tab.getItem(KEY + ".opening");
    if (unfinished) { opens.end(); return false; }
    QMPrefs.tab.setItem(KEY + ".opening", "1");
    window.addEventListener("pagehide", opens.end, { once: true });
    return true;
  },
  end() { QMPrefs.tab.removeItem(KEY + ".opening"); },
};

export async function choosePlace(today = new Date()) {
  const choice = {};
  if (typeof window === "undefined") { return choice; }
  const query = new URLSearchParams(window.location.search);
  const override = query.get("twin") === LYON;
  const id = read("");
  if (!override) {
    try {
      choice.notice = QMPrefs.tab.getItem(KEY + ".notice");
      choice.focus = QMPrefs.tab.getItem(KEY + ".focus") === "1";
      QMPrefs.tab.removeItem(KEY + ".focus");
      QMPrefs.tab.removeItem(KEY + ".notice");
    } catch (error) { /* optional */ }
    if (id && id !== LYON && id !== HOME || !id && littleMemory()) { return choice; }
  }
  // Keep the preference through a graphics failure, even on a direct visit.
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    const supported = supportsPlace(gl);
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    if (!supported) { return choice; }
  } catch (error) { return choice; }
  if (override) {
    const at = Date.parse(query.get("twinAt"));
    const edition = editionFor(LYON, Number.isFinite(at) ? new Date(at) : today);
    return { search: window.location.search, override: true, edition, shop: SHOPS.get(LYON) };
  }
  try {
    Object.assign(choice, await catalogue());
    const home = choice.rows.find((row) => row.id === HOME);
    if (home?.state === "ready") {
      choice.waterfrontProps = home.built_in ? "shipped" :
        new URL(QMPrefs.places + HOME + "/props/", window.location.href).href;
    }
    if (id === HOME) { return choice; }
    const saved = choice.rows.find((row) => row.id === LYON);
    if (!id && !saved?.built_in) { return choice; }
    if (saved?.state === "ready") {
      if (handheld() && !opens.begin()) { choice.notice = "heavy"; return choice; }
      const light = read(".light");
      choice.edition = editionFor(saved.id, today);
      choice.shop = SHOPS.get(saved.id);
      choice.light = Object.hasOwn(LIGHT, light) ? light : choice.edition ? "dusk" : "morning";
      const params = new URLSearchParams({ twin: saved.id });
      const at = (choice.edition?.light || LIGHT)[choice.light];
      if (at !== null) { params.set("twinAt", new Date(at).toISOString()); }
      choice.search = "?" + params;
      return choice;
    }
    if (saved?.update) { choice.notice = "updateAvailable"; return choice; }
  } catch (error) { /* keep the preference through a temporary service failure */ }
  choice.notice = "fallback";
  return choice;
}

export function editionRow(current, choice, busy) {
  const edition = EDITIONS.get(current);
  if (!edition) { return; }
  const on = Boolean(choice.edition);
  const toggle = button(edition.key, t("place." + edition.key), () => {
    keep("." + edition.key, on ? "off" : "on");
    switchPlace(current);
  });
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", String(on));
  toggle.disabled = busy;
  const row = element("div", "place-row");
  row.append(toggle);
  return row;
}

function switchPlace(id, notice) {
  if (id !== HOME && id !== LYON) { return; }
  if (!notice || notice === "removed") { keep("", id); }
  try {
    if (notice) { QMPrefs.tab.setItem(KEY + ".notice", notice); }
    QMPrefs.tab.setItem(KEY + ".focus", "1");
  } catch (error) { /* optional */ }
  reloadLook("real");
}

export function waterfront(notice) { switchPlace(HOME, notice); }

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text) { node.textContent = text; }
  return node;
}

function button(key, text, click) {
  const node = element("button", "place-action", text);
  node.type = "button";
  node.dataset.placeAction = key;
  node.addEventListener("click", click);
  return node;
}

// A step is reported by the worker. A slow map request never advances the bar on a timer.
const phases = ["map", "layout", "ground", "buildings", "lighting", "packing", "verify", "ready"];
export function squareProgress(build) {
  const step = build?.state === "ready" ? phases.length : phases.indexOf(build?.phase) + 1;
  if (build?.state !== "ready" && (build?.state !== "running" || step < 1 || step === phases.length)) { return null; }
  return { step, total: phases.length, label: t("square.phase." + phases[step - 1]) };
}

function updateMeter(target, build) {
  const stage = squareProgress(build);
  if (!stage) { return; }
  let box = target.querySelector(".square-progress");
  if (!box) {
    box = element("div", "square-progress");
    const label = element("span");
    label.setAttribute("role", "status");
    const meter = element("progress");
    meter.max = stage.total;
    meter.setAttribute("aria-label", t("place.build"));
    box.append(label, element("b"), meter);
    target.append(box);
  }
  const [label, count, meter] = box.children;
  if (label.textContent === stage.label) { return; }
  label.textContent = stage.label;
  count.textContent = stage.step + " / " + stage.total;
  meter.value = stage.step;
  meter.setAttribute("aria-valuetext", stage.label + " · " + count.textContent);
}

const radii = [[40, "compact"], [60, "small"], [100, "medium"], [160, "large"]];

function squareForm(dialog, draft, send, alternative) {
  const title = element("h2", "", t("place.build"));
  title.id = "place-heading";
  const fields = element("div", "square-fields");
  function field(key, options) {
    const label = element("label", "square-" + key, t("square." + key));
    const input = element(options ? "select" : "input");
    input.id = "square-" + key;
    if (options) {
      for (const [value, text] of options) { input.add(new Option(t("square." + text), value)); }
    } else {
      input.autocomplete = "off";
      input.spellcheck = false;
      input.required = true;
    }
    label.append(input);
    fields.append(label);
    return input;
  }
  const name = field("name");
  name.value = draft?.name || "";
  const center = field("center");
  center.dir = "ltr";
  center.placeholder = "43.3192, 11.3303";
  center.value = draft?.center || "";
  const hint = element("div", "square-hint");
  hint.id = "square-hint";
  hint.setAttribute("role", "status");
  center.setAttribute("aria-describedby", hint.id);
  fields.append(hint);
  const radius = field("radius", radii);
  radius.value = draft?.radius ?? 100;
  const bearing = field("bearing", [["auto", "auto"],
    ...["n", "ne", "e", "se", "s", "sw", "w", "nw"].map((k, i) => [45 * i, k])]);
  bearing.value = draft?.bearing ?? "auto";
  const zone = field("zone");
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  zone.value = draft?.zone || localZone;
  const operator = field("operator", providerOrder.map(key => [key, key]));
  operator.value = alternative || draft?.operator || (mainlandZones.has(localZone) ? "vk" : "geofabrik");
  const notice = element("p", "square-notice");
  notice.id = "place-detail";
  function explain() {
    notice.textContent = t("square.notice", { operator: t("square." + operator.value) });
  }
  operator.addEventListener("change", explain);
  explain();

  function preview(required = false) {
    const point = parsePoint(center.value);
    const { latitude: lat, longitude: lon, error } = point;
    const empty = !required && !center.value.trim();
    center.setAttribute("aria-invalid", String(!empty && Boolean(error)));
    if (error) {
      hint.textContent = t(empty ? "square.hint" : "square." + error);
    } else {
      hint.textContent = t("square.preview", {
        lat: +lat.toFixed(7), lon: +lon.toFixed(7),
        ns: t(lat < 0 ? "square.s" : "square.n"), ew: t(lon < 0 ? "square.w" : "square.e"),
      });
      // Approximate coverage for a hint only. Never move the pin.
      if (lat >= 18 && lat <= 54 && lon >= 73 && lon <= 135 &&
          (lat >= 27 || lon >= 97 && lon <= 120) && (lat >= 40 || lon <= 124) &&
          (lat <= 43 || lon < 91 || lon > 111)) {
        hint.append(element("div", "", t("square.china")));
      }
    }
    return point;
  }
  center.addEventListener("input", () => preview());
  preview();
  const error = element("div", "square-error");
  error.id = "square-error";
  error.setAttribute("role", "alert");
  function report(message, target) {
    error.textContent = message;
    if (target) {
      target.setAttribute("aria-invalid", "true");
      target.setAttribute("aria-errormessage", error.id);
      target.focus();
    }
  }
  fields.addEventListener("input", (event) => {
    error.textContent = "";
    if (event.target !== center) { event.target.removeAttribute("aria-invalid"); }
  });
  const actions = element("div", "place-buttons");
  const later = button("later", t("place.later"), () => dialog.close());
  // Only activating this button grants consent. Enter in a text field cannot submit.
  const yes = button("send", t("square.send"), async () => {
    const label = name.value.trim(), tz = zone.value.trim();
    if (!label || [...label].length > 64 || /[\p{C}\p{Zl}\p{Zp}]|\/\/|^[a-z][a-z0-9+.-]*:\S/iu.test(label)) {
      report(t("square.invalidName"), name); return;
    }
    const point = preview(true);
    if (point.error) { center.focus(); return; }
    try { new Intl.DateTimeFormat("en", { timeZone: tz }); }
    catch { report(t("square.invalidZone"), zone); return; }
    yes.disabled = true;
    yes.textContent = t("square.sending");
    later.textContent = t("card.close");
    fields.inert = true;
    later.focus();
    const result = await send({ name: label, ...point, radius: +radius.value,
      bearing: bearing.value === "auto" ? "auto" : +bearing.value, zone: tz, operator: operator.value, consent: true }, center.value);
    if (!result || !dialog.contains(yes) || !dialog.open) { return; }
    yes.disabled = false;
    yes.textContent = t("square.send");
    later.textContent = t("place.later");
    fields.inert = false;
    const inputs = { name, zone, latitude: center, longitude: center, radius, bearing, operator };
    const target = Object.hasOwn(inputs, result.field) && inputs[result.field];
    report(result.message, target);
    if (!target) { later.focus(); }
  });
  yes.classList.add("place-primary");
  yes.setAttribute("aria-describedby", notice.id);
  actions.append(later, yes);
  dialog.classList.add("square-form");
  dialog.replaceChildren(title, fields, error, notice, actions);
  if (!dialog.open) { dialog.showModal(); }
  if (alternative) { later.setAttribute("aria-describedby", notice.id); }
  (alternative ? later : name).focus();
}

// A second live town would double up on textures, shadows and render targets.
// Keep one status node from the first paint through the first drawn ground.
let opening = null;
function openingLine(container, id, light = false, site = null) {
  const box = element("div", light ? "place-opening is-light" : "place-opening");
  const text = element("span");
  text.setAttribute("aria-live", "polite");
  text.setAttribute("aria-atomic", "true");
  const meter = element("progress");
  meter.setAttribute("aria-hidden", "true");
  meter.value = 0;
  meter.hidden = light;
  box.append(text, meter);
  container.append(box);
  const label = () => {
    const name = site?.place || (id ? nameOf(id) : t("skin.real"));
    text.textContent = t("place.opening", { name });
  };
  label();
  const off = onLang(label);
  return { meter, show(place) { id = place; label(); }, remove() { off(); box.remove(); } };
}

// Before graph, catalogue and scene construction, give the viewer a way back.
export function beginOpening() {
  const id = read("");
  if ((id ? id !== LYON : littleMemory()) ||
      new URLSearchParams(window.location.search).has("twin")) { return false; }
  const view = document.getElementById("view-web");
  const bar = element("div", "u-controls place-early");
  const back = button(HOME, "", () => waterfront());
  back.className = "u-best";
  const label = () => { back.textContent = t("place.label") + " · " + nameOf(HOME); };
  label();
  const off = onLang(label);
  bar.append(back, document.getElementById("skin-switch"));
  view.append(bar);
  document.getElementById("screen").hidden = true;
  opening = openingLine(view, id);
  opening.retire = () => {
    off();
    if (bar.contains(document.getElementById("skin-switch"))) {
      document.getElementById("stage").append(document.getElementById("skin-switch"));
    }
    bar.remove();
  };
  return true;
}

// Static uploads may no longer have CPU copies. Reopen the same address with a fresh renderer.
export function watchGraphics(stage) {
  const canvas = stage.renderer.domElement;
  let dialog;
  function lost(event) {
    event.preventDefault();
    stage.stop();
    if (dialog) { return; }
    dialog = element("dialog", "place-dialog");
    dialog.setAttribute("role", "alertdialog");
    dialog.setAttribute("aria-label", t("place.lost"));
    dialog.addEventListener("cancel", e => e.preventDefault());
    const reopen = button("reopen", t("place.reopen"), () => window.location.reload());
    reopen.classList.add("place-primary");
    dialog.append(element("p", "", t("place.lost")), reopen);
    (document.fullscreenElement || document.body).append(dialog);
    dialog.showModal();
  }
  canvas.addEventListener("webglcontextlost", lost);
  return () => {
    canvas.removeEventListener("webglcontextlost", lost);
    dialog?.remove();
  };
}

export function placeMenu(controls, gl, twin, current = HOME, choice, firstPicture, visit, fallback, unavailable) {
  const view = document.getElementById("view-web");
  opening?.retire();
  const line = twin ? opening || openingLine(view, current, false, choice.site) : null;
  line?.show(current);
  if (!twin) { opening?.remove(); }
  opening = null;
  let stopProgress = null, lightTimer = 0, lightLine = null;
  function finishOpening() {
    if (!stopProgress) { return; }
    stopProgress();
    stopProgress = null;
    line.remove();
  }
  if (line) {
    stopProgress = twin.onOpeningProgress((part) => { line.meter.value = part; });
    firstPicture.then(finishOpening, finishOpening);
    if (!choice.site) {
      twin.ready.then(() => { opens.end(); if (!disposed && twin.failed) { fallback(current); } });
    }
  }
  function endLight() {
    clearTimeout(lightTimer);
    lightLine?.remove();
    lightLine = null;
  }
  function waitForLight() {
    if (disposed || !shown || !twin.lighting) { endLight(); return; }
    if (!stopProgress && !lightLine) { lightLine = openingLine(view, current, true, choice.site); }
    lightTimer = setTimeout(waitForLight, 100);
  }
  const supported = supportsPlace(gl);
  const available = () => supported && !choice.override;
  const root = element("div", "place");
  const lightScheme = window.matchMedia("(prefers-color-scheme: light)");
  function theme() {
    let saved;
    try { saved = QMPrefs.getItem("quotemem.console.theme"); } catch { /* system theme */ }
    root.classList.toggle("is-light", saved === "light" || saved !== "dark" && lightScheme.matches);
  }
  theme();
  window.addEventListener("storage", theme);
  lightScheme.addEventListener("change", theme);
  const trigger = button("open", "", () => setOpen(menu.hidden));
  trigger.className = "place-toggle";
  trigger.setAttribute("aria-controls", "place-menu");
  trigger.setAttribute("aria-expanded", "false");
  const menu = element("div", "place-panel");
  menu.setAttribute("data-float-avoid", "");
  menu.id = "place-menu";
  menu.setAttribute("role", "group");
  menu.hidden = true;
  const note = element("div", "place-line");
  const live = element("span", "sr-only");
  live.setAttribute("role", "status");
  const dialog = element("dialog", "place-dialog");
  dialog.setAttribute("aria-labelledby", "place-heading");
  dialog.setAttribute("aria-describedby", "place-detail");
  root.append(trigger, menu, note, live, dialog);
  controls.append(root);
  // The models built from the user's photos, listed under their places (real-place-models.js).
  const models = placeModels({
    root, parsePoint, changed: () => render(), back: () => trigger.focus({ preventScroll: true }),
    labelOf: (id) => labelOf(rows.find((r) => r.id === id) || { id, local: localId.test(id) }),
    // The frame the city view draws the place with (place-frame.js): the one it shares once the
    // place is in; before that the waterfront around lat 0, lon 0, or a local square's pack.
    frameOf: (id) => {
      const drawn = sharedFrame(id);
      if (drawn) { return drawn; }
      if (id === HOME) { return placeFrame({ waterfront: true }); }
      const row = rows.find((r) => r.id === id);
      const pack = row?.doc ? framePack(row.doc) : null;
      return row?.site && pack ? placeFrame({ site: row.site, pack }) : null;
    },
    centerOf: (id) => {
      const site = rows.find((r) => r.id === id)?.site;
      if (site) { return { lat: site.lat, lon: site.lon, radius: site.radius }; }
      if (id === HOME) { return WATERFRONT_FRAME; }
      return id === LYON ? LYON_CENTER : null;
    },
  });

  let loaded = Boolean(choice.rows) && !choice.rows.some((r) => r.local && !r.site);
  let rows = loaded ? choice.rows : [BUILT_IN];
  let shown = false, disposed = false, busy = false, reading = false, timer = 0;
  let revision = 0, signature = "";
  let wanted = null, retry = null, notice = choice.notice, last = "";
  let build = choice.build, draft = null, issue = "", statusKey = "", notify = false;
  const running = () => !visitor() && build?.state === "running";
  const resultRow = () => rows.find((row) => row.local && row.id === build?.place && row.state === "ready");
  function openForm(alternative, values = draft) {
    statusKey = "";
    dialog.classList.remove("square-status");
    squareForm(dialog, values, send, alternative);
  }
  dialog.addEventListener("close", () => {
    if (dialog.open) { return; }
    dialog.classList.remove("square-form", "square-status");
    dialog.replaceChildren();
    statusKey = "";
    if (shown && !menu.hidden && !menu.contains(document.activeElement)) {
      (menu.querySelector(".place-build button:enabled") || trigger).focus();
    }
  });

  function buildLine() {
    if (issue) { return issue; }
    if (running()) { return t("square.running"); }
    if (build?.state === "cancelled") { return t("square.cancelled"); }
    if (build?.state === "failed") {
      if (build.error === "all_failed") { return t("square.all_failed"); }
      if (build.error === "unreachable") {
        const key = build.operator || draft?.operator;
        const next = nextMapOperator(build, key);
        return next ? t("square.unreachable", {
          operator: PROVIDERS[key], next: PROVIDERS[next],
        }) : t("square.network");
      }
      if (build.error === "no_clear_view" && draft?.radius === radii.at(-1)[0]) { return t("square.blocked"); }
      if (build.error === "too_dense" && draft?.radius === radii[0][0]) { return t("square.crowded"); }
      const known = ["network", "busy_service", "too_dense", "no_clear_view", "nothing_there", "disk_full", "timeout", "refused"];
      return t(known.includes(build.error) ? "square." + build.error : "square.unknown");
    }
    const row = resultRow();
    if (!row || current === row.id && !dialog.open) { return ""; }
    return t("square.ready", { name: labelOf(row) }) + (build.sparse ? " " + t("square.sparse") : "");
  }

  async function send(values, center) {
    if (busy || !available() || !shown) { return { message: t("square.busy") }; }
    busy = true;
    revision++;
    issue = "";
    try {
      const reply = await places("build", values);
      if (reply.build?.state !== "running") { throw new Error("build"); }
      build = reply.build;
      const { name, radius, bearing, zone, operator } = values;
      draft = { name, center, radius, bearing, zone, operator };
      notice = retry = null;
      if (dialog.open && dialog.classList.contains("square-form")) {
        dialog.classList.replace("square-form", "square-status");
      }
    } catch (error) {
      const { code, field, retryAfter } = error;
      const keys = { name: "invalidName", latitude: "range", longitude: "range", zone: "invalidZone" };
      let key = "unknown";
      if (code === "invalid_request") { key = Object.hasOwn(keys, field) ? keys[field] : "invalid"; }
      else if (["busy", "stopping", "unknown_operator", "consent_required", "rate_limited"].includes(code)) { key = code; }
      else if (error.status === 401) { key = "session"; }
      const message = t("square." + key, { n: Math.ceil((retryAfter || 10000) / 1000) });
      if (!dialog.open) { issue = message; }
      if (key === "busy" || key === "unknown") { setTimeout(refresh, 0); }
      return { message, field };
    } finally { busy = false; update(); }
  }

  async function cancelBuild() {
    if (busy || !running()) { return; }
    busy = true;
    revision++;
    issue = "";
    try {
      const reply = await places("cancel", "build");
      if (reply.build?.state !== "cancelled") { throw new Error("cancel"); }
      build = reply.build;
      draft = null;
    } catch (error) {
      if (error.code !== "nothing_running") { issue = t("square.unknown"); }
    } finally { busy = false; update(); }
    if (running()) { refresh(); }
  }

  function buildAction() {
    if (retry === refresh) { return button("check", t("place.retry"), refresh); }
    if (running()) { return button("cancel-build", t("square.cancel"), cancelBuild); }
    if (build?.state === "failed" && draft) {
      const index = radii.findIndex(([n]) => n === draft.radius);
      const option = build.error === "too_dense" ? radii[index - 1]
        : build.error === "no_clear_view" ? radii[index + 1] : null;
      if (option) {
        const [radius] = option;
        return button("edit", t("square.resize", { n: radius }), () => {
          openForm(null, { ...draft, radius });
        });
      }
    }
    const other = nextMapOperator(build, draft?.operator);
    if (other) {
      return button("switch", t("square.try", { operator: t("square." + other) }), () => openForm(other));
    }
    const row = resultRow();
    if (row && row.id !== current) {
      return button("visit", t("square.open"), () => {
        if (dialog.open) { dialog.close(); }
        select(row.id);
      });
    }
    return null;
  }

  function showBuild(line) {
    const key = [line, getLang(), Boolean(retry), busy].join("|");
    const showMeter = !retry && line && !issue;
    if (key === statusKey) {
      if (showMeter) { updateMeter(dialog, build); }
      return;
    }
    statusKey = key;
    const title = element("h2", "", t("place.build"));
    title.id = "place-heading";
    const detail = element("p", "", retry ? t("place.error") : line || t("square.unknown"));
    detail.id = "place-detail";
    detail.setAttribute("role", "status");
    if (running() && !retry && !issue) { detail.textContent = t("square.background"); }
    const actions = element("div", "place-buttons");
    const close = button("close", t("card.close"), () => dialog.close());
    close.setAttribute("aria-describedby", detail.id);
    actions.append(close);
    const next = buildAction() || (build?.state === "failed" && button("edit", t("place.retry"), () => openForm()));
    if (next) {
      next.disabled = busy;
      if (!running()) { next.classList.add("place-primary"); }
      actions.append(next);
    }
    dialog.replaceChildren(title);
    if (showMeter) { updateMeter(dialog, build); }
    dialog.append(detail, actions);
    close.focus();
  }
  // A tab that reopens can report completion, but only the tab that asked switches automatically.
  let following = read(".install");
  function follow(id) {
    following = id;
    keep(".install", id || "");
  }
  const act = (action, row) => async () => {
    if (busy || (row.local && action !== "remove")) { return; }
    busy = true;
    revision++; // a list requested before this action must not restore the old row
    wanted = action === "install" ? row.id : null;
    if (wanted) { follow(wanted); }
    notice = retry = null;
    render();
    try {
      const next = await places(action, row.id);
      if (disposed) { return; }
      if (next.id !== row.id || !next.state) { throw new Error("place"); }
      if (row.local === true && next.state !== "absent") { throw new Error("place"); }
      rows = row.local ? rows.filter((r) => r.id !== row.id) : rows.map((r) => r.id === row.id ? next : r);
      if (action !== "install" && following === row.id) { follow(null); }
      if (row.local) { unavailable.delete(row.id); }
      if (action === "remove" && row.id !== HOME) { models.placeRemoved(row.id); }
      if (action === "remove" && current === row.id) {
        if (row.local) { fallback(null); } else { waterfront("removed"); }
        return;
      }
      if (action === "remove") { notice = "removed"; }
      if (action === "cancel") { notice = "cancelled"; }
      settle();
    } catch (error) { retry = act(action, row); }
    finally { busy = false; update(); }
  };

  async function select(id) {
    const row = rows.find((r) => r.id === id);
    if (!available() || !row || row.state !== "ready" || (busy && row.local)) { return; }
    wanted = null;
    setOpen(false, true);
    if (row.local) {
      if (current === id) { return; }
      busy = true;
      revision++;
      try {
        const open = await visit(row);
        if (!disposed && shown && available()) { open(); }
      } catch (error) {
        if (!disposed && shown) { fallback(id); }
      } finally { busy = false; }
      return;
    }
    if (id !== current || id === HOME && !choice.waterfrontProps) { switchPlace(id); }
    else if (available()) { keep("", id); }
  }

  function settle() {
    const row = rows.find((r) => !r.local && r.id === following);
    if (row && active(row)) { return; }
    if (following) { follow(null); }
    if (row?.state === "ready") {
      if (wanted === row.id && shown && available() && !document.hidden && !dialog.open) { select(row.id); }
      else if (row.id !== current) { notice = "ready"; }
    }
    wanted = null;
  }

  async function refresh() {
    if (!shown || disposed || busy || reading || !available()) { return; }
    reading = true;
    const start = revision;
    try {
      const listing = await catalogue();
      const next = await Promise.all(listing.rows.map(async (row) => {
        if (!row.local) {
          return row.built_in && unavailable.has(row.id) ? { ...row, state: "failed" } : row;
        }
        if (running() && listing.build?.state === "running") {
          const known = rows.find((r) => r.id === row.id && r.version === row.version && r.site);
          if (known && known.state === row.state) { return known; }
        }
        try {
          const installed = await localPlace(row);
          return unavailable.has(row.id) ? { ...installed, state: "failed" } : installed;
        }
        catch (error) { return { ...row, state: "failed" }; }
      }));
      if (disposed || start !== revision) { return; }
      if (running() && menu.hidden) { notify = true; }
      if (build?.started_at_ms !== listing.build?.started_at_ms) { draft = null; }
      build = listing.build;
      if (build?.state !== "failed" && !running()) { draft = null; }
      issue = "";
      rows = next;
      loaded = true;
      retry = null;
      if (current !== HOME && !rows.some((r) => r.id === current && r.state === "ready")) {
        fallback(current);
        return;
      }
      settle();
    } catch (error) { if (start === revision) { retry = refresh; } }
    finally { reading = false; update(); }
  }

  function update() {
    clearTimeout(timer);
    if (disposed) { return; }
    render();
    if (shown && available() && !busy && !retry && (running() || rows.some(active))) {
      timer = setTimeout(refresh, 1000);
    }
  }

  function ask(row, remove) {
    dialog.classList.remove("square-form", "square-status");
    const vars = { name: labelOf(row), size: size(row.bytes), disk: size(row.installed_bytes) };
    const title = element("h2", "", t(remove ? "place.removeTitle" : "place.downloadTitle", vars));
    title.id = "place-heading";
    const removal = row.update ? "place.removePrevious" :
      row.id === HOME ? "place.removeFurniture" : "place.removeDetail";
    const download = row.id === HOME ? "place.furniture" : "place.downloadDetail";
    const detail = element("p", "", t(remove ? removal : download, vars));
    detail.id = "place-detail";
    const actions = element("div", "place-buttons");
    const later = button("later", t("place.later"), () => dialog.close());
    const yes = button("yes", t(remove ? "place.remove" : "place.download"), () => {
      dialog.close();
      act(remove ? "remove" : "install", row)();
    });
    yes.classList.add("place-primary");
    actions.append(later, yes);
    dialog.replaceChildren(title, detail, actions);
    dialog.showModal();
  }

  function rowPanel(row) {
    const box = element("div", "place-row");
    const ready = row.state === "ready";
    const isCurrent = row.id === current;
    const name = labelOf(row);
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", name);
    if (ready || (!visitor() && !row.local && row.state === "absent")) {
      const pick = button(row.id, row.local ? "" : name, () => ready ? select(row.id) : ask(row, false));
      if (row.local) { pick.append(element("bdi", "", name)); }
      pick.className = "place-pick";
      if (isCurrent) { pick.setAttribute("aria-current", "true"); }
      pick.disabled = busy || Boolean(choice.override) || (!ready && running());
      if (row.built_in) {
        pick.append(element("span", "", t("place.included")));
      } else if (!ready) {
        const download = size(row.bytes);
        pick.append(element("span", "", row.update ? t("place.update", { size: download }) : t("place.download") + " · " + download));
      }
      box.append(pick);
    } else { box.append(element("strong", "", name)); }
    if (!visitor() && (ready || row.local || row.update) && !row.built_in) {
      const label = t("place.remove") + (ready || row.local ? " · " + size(row.installed_bytes) : "");
      const remove = button("remove-" + row.id, label, () => ask(row, true));
      remove.setAttribute("aria-label", t("place.remove") + " · " + name);
      remove.disabled = busy;
      box.append(remove);
    }
    if (row.id === HOME && !ready && current !== HOME) {
      const basic = button("basic", t("place.basic"), () => waterfront());
      basic.disabled = busy;
      box.append(basic);
    }
    if (ready || row.id === HOME) {
      const part = models.rowPart(row);
      if (part) { box.append(part); }
    }
    if (active(row)) {
      if (!visitor()) {
        const cancel = button("cancel-" + row.id, t("place.cancel"), act("cancel", row));
        cancel.disabled = busy;
        box.append(cancel);
      }
      const meter = element("progress");
      meter.dataset.id = row.id;
      meter.max = 100;
      if (row.state === "downloading") { meter.value = progress(row); }
      meter.setAttribute("aria-label", name);
      box.append(meter, element("span", "place-detail", status(row)));
    }
    if (row.local && !ready) {
      box.append(element("span", "place-detail", t("place.damaged")));
    } else if (row.built_in && !ready) {
      box.append(element("span", "place-detail", t("place.reinstall")));
    } else if (row.state === "failed") {
      if (!visitor()) { box.append(button("retry-" + row.id, t("place.retry"), act("install", row))); }
      box.append(element("span", "place-detail", problem(row)));
      if (!visitor() && row.error === "network") { box.append(element("code", "place-detail", "quotemem place install " + row.id + " --file <zip>")); }
    }
    return box;
  }

  function lighting() {
    const label = element("label", "place-row", t("place.light"));
    const select = element("select");
    select.dataset.placeAction = "light";
    for (const key of Object.keys(LIGHT)) { select.add(new Option(t(choice.site && key === "now" ? "place.localNow" : "place." + key), key)); }
    select.value = choice.light;
    select.addEventListener("change", () => {
      choice.light = select.value;
      if (!choice.site) { keep(".light", choice.light); }
      const times = choice.edition?.light || LIGHT;
      twin.setTime(choice.site ? choice.time(choice.light) : times[choice.light]);
      endLight();
      lightTimer = setTimeout(waitForLight, 1000);
    });
    label.append(select);
    return label;
  }

  function status(row) {
    return row.state === "checking" ? t("place.checking") : t("place.progress", { n: progress(row) });
  }

  function render() {
    const here = choice.site?.place || nameOf(current);
    if (trigger.textContent !== t("place.label") + here) {
      const label = choice.site ? element("bdi", "", here) : document.createTextNode(here);
      trigger.replaceChildren(element("span", "", t("place.label")), label);
      trigger.setAttribute("aria-label", t("place.label") + " · " + here);
    }
    menu.setAttribute("aria-label", t("place.label"));
    const pending = rows.find(active);
    const failed = rows.find((row) => !row.local && row.state === "failed");
    const result = available() && !visitor() ? buildLine() : "";
    if (dialog.open && dialog.classList.contains("square-status")) { showBuild(result); }
    let line = notice ? t("place." + notice) : "";
    if (failed && notice !== "fallback") { line = problem(failed); }
    if (pending) { line = nameOf(pending.id) + " · " + status(pending); }
    if (result && (running() || notify || issue)) { line = result; }
    if (retry) { line = t("place.error"); }
    if (running() && !retry && !issue) {
      const stage = squareProgress(build);
      if (stage) { line = stage.label + " · " + stage.step + "/" + stage.total; }
    }
    note.textContent = line;
    note.hidden = !line || !menu.hidden;
    const milestone = pending?.state === "downloading" && !retry ? pending.id + Math.floor(progress(pending) / 25) : line;
    if (milestone !== last) { live.textContent = line; last = milestone; }
    if (menu.hidden) { signature = ""; return; }
    // Keep focus, pointer targets and an open light picker stable across progress polls.
    const key = JSON.stringify([t("place.label"), available(), loaded, busy, Boolean(retry), notice, result,
      rows.map((r) => [r.id, r.state, r.error, r.bytes, r.installed_bytes, r.bytes_needed, r.update, r.site?.place]), models.key()]);
    if (key === signature) {
      if (running() && !retry && !issue && available()) {
        const hint = menu.querySelector(".place-build");
        if (hint) { updateMeter(hint, build); }
      }
      menu.querySelectorAll("progress[data-id]").forEach((meter) => {
        const row = rows.find((r) => r.id === meter.dataset.id);
        if (row.state === "downloading") {
          meter.value = progress(row);
          meter.nextElementSibling.textContent = status(row);
        }
      });
      return;
    }
    signature = key;
    const focus = menu.contains(document.activeElement) && document.activeElement.dataset.placeAction;
    menu.replaceChildren();
    if (!available()) {
      if (!choice.override) { menu.append(rowPanel(BUILT_IN)); }
      menu.append(element("p", "", t(choice.override ? "place.address" : "place.graphics")));
      if (!choice.override) { const footer = models.footer(current); if (footer) { menu.append(footer); } }
    } else {
      if (handheld()) { menu.append(element("p", "place-power", t("place.power"))); }
      for (const row of rows) {
        menu.append(rowPanel(row));
        const edition = row.id === current && twin && editionRow(current, choice, busy);
        if (edition) { menu.append(edition); }
      }
      if (!loaded && !retry) { menu.append(element("p", "place-loading", t("place.loading"))); }
      const footer = models.footer(current);
      if (footer) { menu.append(footer); }
      if (twin) { menu.append(lighting()); }
      if (loaded && !retry && !visitor()) {
        const hint = element("div", "place-row place-build");
        if (result) {
          if (running() && !issue) { updateMeter(hint, build); }
          if (!hint.childElementCount) { hint.append(element("span", "square-line", result)); }
          const next = buildAction();
          if (next) { next.disabled = busy; hint.append(next); }
        }
        if (!running()) {
          const create = button("build", t("place.build"), () => openForm());
          create.disabled = busy;
          create.setAttribute("aria-haspopup", "dialog");
          hint.append(create);
        }
        const docs = element("a");
        docs.href = "https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-your-own-place";
        docs.target = "_blank";
        docs.rel = "noopener noreferrer";
        docs.append(element("code", "", "quotemem place build"));
        if (!running()) { hint.append(docs); }
        menu.append(hint);
      }
      if (retry) { menu.append(element("p", "", line), button("retry", t("place.retry"), retry)); }
      else if (!result && !pending && notice && (!failed || notice === "fallback")) { menu.append(element("p", "", line)); }
    }
    if (focus) {
      const same = Array.from(menu.querySelectorAll("[data-place-action]")).find((node) => node.dataset.placeAction === focus);
      (same && !same.disabled ? same : trigger).focus({ preventScroll: true });
    }
  }

  function setOpen(open, focus = false) {
    menu.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    render();
    if (open) {
      notify = false;
      models.opened();
      const chosen = menu.querySelector("button[aria-current]:enabled");
      (chosen || menu.querySelector("button:enabled"))?.focus();
      if (!retry) { refresh(); }
    } else {
      if (focus) { trigger.focus({ preventScroll: true }); }
      models.closed();
      if (shown && notice && !retry) { notice = null; note.hidden = true; }
    }
  }
  function outside(event) {
    if (!menu.hidden && !dialog.open && !root.contains(event.target)) { setOpen(false); }
  }
  root.addEventListener("keydown", (event) => {
    if (dialog.open) {
      event.stopPropagation();
      if (event.key === "Tab") {
        const items = dialog.querySelectorAll("button:enabled, :not([inert]) > label > :is(input, select):enabled");
        const first = items[0], end = items[items.length - 1];
        if (event.target === (event.shiftKey ? first : end)) {
          event.preventDefault();
          (event.shiftKey ? end : first).focus();
        }
      }
      return;
    }
    if (menu.hidden) { return; }
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); setOpen(false, true); }
    if (event.target.tagName === "BUTTON" && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      const items = Array.from(menu.querySelectorAll("button:not(:disabled), select"));
      const step = event.key === "ArrowDown" ? 1 : -1;
      items[(items.indexOf(event.target) + items.length + step) % items.length]?.focus();
    }
  });
  function visible() {
    if (choice.site && !document.hidden) { refresh(); }
  }
  document.addEventListener("visibilitychange", visible);
  document.addEventListener("pointerdown", outside);
  document.addEventListener("focusin", outside);
  const off = onLang(render);
  render();
  return {
    show() {
      shown = true;
      if (choice.focus) {
        choice.focus = false;
        requestAnimationFrame(() => { if (shown && !disposed) { trigger.focus({ preventScroll: true }); } });
      }
      // Opening a local square can block the main thread while the first shaders
      // compile. Start the catalogue timeout after that frame, not during it.
      if (choice.site && stopProgress) { firstPicture.then(refresh, refresh); }
      else if (following || running() || rows.some(active) || choice.site || (twin && !loaded)) { refresh(); }
      choice.rows = null;
    },
    hide() {
      endLight();
      shown = false; wanted = null; clearTimeout(timer);
      models.hide();
      if (dialog.open) { dialog.close(); }
      setOpen(false);
    },
    dispose() {
      finishOpening(); endLight();
      disposed = true; clearTimeout(timer); off();
      models.dispose();
      document.removeEventListener("visibilitychange", visible);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      window.removeEventListener("storage", theme);
      lightScheme.removeEventListener("change", theme);
    },
  };
}
