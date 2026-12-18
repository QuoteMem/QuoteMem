/* QuoteMem memory universe: Parallel City's place models (imported by real.js only).

   A place model is a textured 3D model of something real (a facade, a statue, a fountain) that
   the user's own computer reconstructed from 20 to 200 of the user's photos (the service's
   place-model routes). Each one belongs to one place and stands there at its placement:

   - its bottom-centre ((min.x + max.x) / 2, min.y, (min.z + max.z) / 2) of the bounds on the ground
     at (lat, lon), turned heading_deg clockwise from north (seen from above) about +Y, so that the
     model's -Z faces that bearing, and scaled by scale_m (metres per model unit);
   - on Lyon and a local square the place's own frame turns lat/lon into the plaza's metres (the
     pack's origin and north: place-frame.js, shared with the place menu), and the ground is the photographed ground
     under it; the waterfront is invented and has no coordinates: its plaza centre (where the web
     stands) is lat 0, lon 0, north is the quay (-z of the plaza's frame), and a point farther than
     the plaza reaches (a real GPS fix) stands on the plaza's edge in its direction; a placement
     without lat/lon (the service's place_center) stands at the scene's origin, where the web stands;
   - a model whose memory photo is held is not listed while it is (the service hides it): it leaves
     like a deleted one and comes back with the list once the photo is shown again;
   - it is lit and shadowed as everything else on the plaza (the sun, its shadow maps, the sky and
     the light probes), never baked into the probes or the still shadow maps, so nothing of it is
     left behind when it goes.

   Limits: a model's file is at most 40 MiB (the contract's own limit); at most 8 models and about
   150 MB of GPU memory are drawn at once, the nearest to the plaza's centre first; one plain line
   names how many more there are. A model that does not load (refused, broken, too large) is a small
   plain label at its point and never breaks the scene.

   Removal: the bytes of a GLB live only in this page's memory, keyed by model id and build (a rename or a moved placement keeps them and moves the model in place), and
   are fetched with cache "no-store", so the browser keeps no copy. The list is asked again when the
   place menu says it changed (the window event "quotemem:place-models"), when another tab changed
   the store (the storage key "quotemem.console.changed": an Add, a forget or a user's deletion: every
   model is dropped at once, before main.js reloads the page), when the page comes back into view and
   every 30 s while it is visible. A model the list no longer has leaves the scene at once, with its
   meshes, materials, textures and bytes; an answer that started before a newer ask is dropped.

   Selection: a click on a model (web.js asks after the subjects and cards) or Enter on its label
   (each model has one, reached by Tab) opens a card in the card panel's style: its name, the photos
   it was built from, how it was built and when; "Adjust placement" sends the window event
   "quotemem:place-model-adjust" with {model_id, place} (the place menu opens its own editor).

   Pure helpers (exported for the tests): geoMetres, placeFrame, placementOf, chooseShown, gpuBytes,
   disposeObject. createPlaceModels(ctx) → models: frame(), click(x, y), close(), refresh(),
   dropAll(), probe(), stats(), dispose(). */

import * as THREE from "./three.js";
import { GLTFLoader } from "./three-gltf-loader.js";
import { t, tn, formatDate, onLang } from "./i18n.js";

export const LIMITS = Object.freeze({
  file: 40 * 1048576,   // bytes: one model's GLB (the contract's limit)
  models: 8,            // drawn at once
  gpu: 150e6,           // bytes of GPU memory for all drawn models together (an estimate)
  poll: 30000,          // ms: the list is asked again this often while the page is visible
});
export const CHANGED_KEY = "quotemem.console.changed"; // the console writes it after an Add, a forget or a user's deletion
export const CHANGED_EVENT = "quotemem:place-models";   // the place menu: a model was added, moved, renamed or deleted
export const ADJUST_EVENT = "quotemem:place-model-adjust"; // to the place menu: open the placement editor
// where a lat/lon stands in the place, and back (place-frame.js, shared with the place menu)
export { WATERFRONT, geoMetres, placeFrame } from "./place-frame.js";
import { shareFrame, sharedFrame } from "./place-frame.js";
const RAD = Math.PI / 180;
const finite = (x) => typeof x === "number" && Number.isFinite(x);

/* placementOf(model, frame) → { x, z, yaw, scale, offset: [x, y, z], height, radius } (metres and
   radians in the plaza's frame; offset in model units: the bottom-centre to the origin), or null for a
   placement or bounds the contract does not allow */
export function placementOf(model, frame) {
  const p = model && model.placement; const b = model && model.bounds;
  if (!p || !b || !Array.isArray(b.min) || !Array.isArray(b.max)) { return null; }
  // no lat/lon (a place_center placement): the origin of the place's scene, where the web stands
  const origin = p.lat === null && p.lon === null;
  const nums = [p.heading_deg, p.scale_m, ...b.min, ...b.max, ...(origin ? [] : [p.lat, p.lon])];
  if (b.min.length !== 3 || b.max.length !== 3 || !nums.every(finite)) { return null; }
  if (!origin && (Math.abs(p.lat) > 90 || Math.abs(p.lon) > 180)) { return null; }
  if (!(p.scale_m > 0) || b.min.some((v, i) => v > b.max[i])) { return null; }
  const here = origin ? frame.fromSite(0, 0) : { lat: p.lat, lon: p.lon };
  const [x, z] = origin ? [0, 0] : frame.toSite(p.lat, p.lon);
  const { north, east } = frame.axes(here.lat, here.lon);
  const h = p.heading_deg * RAD;
  const dx = north[0] * Math.cos(h) + east[0] * Math.sin(h);
  const dz = north[1] * Math.cos(h) + east[1] * Math.sin(h);
  return {
    x, z, yaw: Math.atan2(-dx, -dz), scale: p.scale_m,
    offset: [-(b.min[0] + b.max[0]) / 2, -b.min[1], -(b.min[2] + b.max[2]) / 2],
    height: (b.max[1] - b.min[1]) * p.scale_m,
    radius: (Math.hypot(b.max[0] - b.min[0], b.max[2] - b.min[2]) / 2) * p.scale_m,
  };
}

/* chooseShown(items, limits) → { shown: [id], rest: [id], large: [id] }: items {id, distance, bytes,
   gpu?} nearest first; a file over the limit is `large` (its label says so); the others are drawn while
   the count and the memory (the GPU estimate once known, else the file's size) stay within the limits */
export function chooseShown(items, limits = LIMITS) {
  const out = { shown: [], rest: [], large: [] };
  let used = 0;
  const order = [...items].sort((a, b) => a.distance - b.distance || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  for (const it of order) {
    const cost = finite(it.gpu) ? it.gpu : finite(it.bytes) ? it.bytes : 0;
    if (!finite(it.bytes) || it.bytes > limits.file) { out.large.push(it.id); continue; }
    if (out.shown.length >= limits.models || used + cost > limits.gpu) { out.rest.push(it.id); continue; }
    out.shown.push(it.id); used += cost;
  }
  return out;
}

const TEXTURE_KEYS = ["map", "normalMap", "roughnessMap", "metalnessMap", "aoMap", "emissiveMap", "alphaMap", "bumpMap",
  "displacementMap", "lightMap", "envMap", "clearcoatMap", "clearcoatNormalMap", "clearcoatRoughnessMap", "sheenColorMap",
  "sheenRoughnessMap", "specularColorMap", "specularIntensityMap", "transmissionMap", "thicknessMap", "iridescenceMap",
  "iridescenceThicknessMap", "anisotropyMap"];
function each(root, fn) {
  root.traverse((o) => {
    const mats = !o.material ? [] : Array.isArray(o.material) ? o.material : [o.material];
    fn(o, mats);
  });
}
function texturesOf(mat, out) {
  for (const key of TEXTURE_KEYS) { const tex = mat[key]; if (tex && tex.isTexture) { out.add(tex); } }
  return out;
}

/* gpuBytes(root) → an estimate of the GPU memory a loaded model takes: its vertex and index buffers,
   and its pictures at four bytes a pixel with their mipmaps */
export function gpuBytes(root) {
  const geos = new Set(); const texs = new Set();
  each(root, (o, mats) => { if (o.geometry) { geos.add(o.geometry); } mats.forEach((m) => texturesOf(m, texs)); });
  let n = 0;
  for (const g of geos) {
    for (const a of Object.values(g.attributes)) { if (a.array) { n += a.array.byteLength; } }
    if (g.index && g.index.array) { n += g.index.array.byteLength; }
  }
  for (const tex of texs) {
    const img = tex.image || (tex.source && tex.source.data);
    if (img && img.width && img.height) { n += Math.round(img.width * img.height * 4 * (4 / 3)); }
  }
  return n;
}

/* disposeObject(root) → { geometries, materials, textures }: every geometry, material and picture of a
   loaded model let go (GPU memory, and an ImageBitmap's pixels closed), each counted once */
export function disposeObject(root) {
  const geos = new Set(); const mats = new Set(); const texs = new Set();
  each(root, (o, list) => { if (o.geometry) { geos.add(o.geometry); } list.forEach((m) => { mats.add(m); texturesOf(m, texs); }); });
  geos.forEach((g) => g.dispose());
  texs.forEach((tex) => {
    tex.dispose();
    const img = tex.source && tex.source.data;
    if (img && typeof img.close === "function") { img.close(); }
  });
  mats.forEach((m) => m.dispose());
  if (root.parent) { root.parent.remove(root); }
  return { geometries: geos.size, materials: mats.size, textures: texs.size };
}

/* A GLB's own pictures (inside its binary buffer) decoded from their bytes: three.js would load them
   from a blob: URL, which the console's policy refuses (real-twin.js does the same for the packs). */
function bytesImages(loader) {
  loader.register((parser) => {
    const own = parser.loadImageSource.bind(parser);
    parser.loadImageSource = (index, imageLoader) => {
      const def = parser.json.images[index];
      if (def.bufferView === undefined || typeof createImageBitmap !== "function") { return own(index, imageLoader); }
      if (parser.sourceCache[index] !== undefined) { return parser.sourceCache[index].then((tex) => tex.clone()); }
      const made = parser.getDependency("bufferView", def.bufferView).then(async (view) => {
        const bitmap = await createImageBitmap(new Blob([view], { type: def.mimeType }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
        const tex = new THREE.Texture(bitmap); tex.needsUpdate = true; tex.userData.mimeType = def.mimeType; return tex;
      });
      parser.sourceCache[index] = made;
      return made;
    };
    return { name: "qm_place_model_bytes_images" };
  });
  // nothing outside the file: a model that names another file is refused, never fetched
  loader.manager = new THREE.LoadingManager();
  loader.manager.setURLModifier(() => "data:,");
  return loader;
}

/* createPlaceModels(ctx) → models (module comment). ctx: { place, site (THREE.Group, metres), stage,
   env (arrivals, coreReady, debug.sunShadows), frame() → a placeFrame or null while the place is not in,
   ground(worldPoint) → metres over the plaza (undefined: not yet; null: none), bakeHidden,
   api: { list(place, signal) → answer, glb(id, limit, signal) → ArrayBuffer }, container (DOM),
   cardHost (DOM) and closeOthers() (the main card closes when this one opens) } */
export function createPlaceModels(ctx) {
  const { place, site, stage, env, api, container } = ctx;
  const bakeHidden = ctx.bakeHidden || [];
  const entries = new Map(); // model id → { model, key, status, root, holder, tag, abort, gpu, ground }
  const bytes = new Map();   // `${id}@${rev}` → ArrayBuffer (in this page's memory only)
  let gen = 0; let asking = null; let disposed = false; let frame = null; let ready = false;
  let note = null; let card = null; let cardFor = null; let lastFocus = null;
  const counts = { lists: 0, glbs: 0, dropped: 0, disposed: { geometries: 0, materials: 0, textures: 0 } };
  const layer = document.createElement("div");
  layer.className = "place-models";
  container.append(layer);

  // what a model is made of: a rename or a new placement (the service bumps `rev` for both) keeps it, its
  // meshes and its bytes; only a new build (its size, build time or job) is fetched again
  const keyOf = (m) => `${m.model_id}@${m.bytes}|${(m.provenance && m.provenance.built_at) || ""}|${m.job_id || ""}`;
  const reshade = () => { const s = env && env.debug && env.debug.sunShadows; if (s && s.reset) { s.reset(); } };
  function placement(entry) { return frame ? placementOf(entry.model, frame) : null; }

  /* the DOM: a label per model (keyboard focus; the plain line of a model that did not load), the note */
  function tagFor(entry) {
    if (entry.tag) { return entry.tag; }
    const b = document.createElement("button");
    b.type = "button";
    b.className = "place-model-tag";
    b.dataset.model = entry.model.model_id;
    b.addEventListener("click", () => open(entry.model.model_id, b));
    layer.append(b);
    entry.tag = b;
    return b;
  }
  function label(entry) {
    const b = tagFor(entry);
    const failed = entry.status === "failed";
    b.classList.toggle("is-failed", failed);
    b.textContent = failed ? t(entry.reason === "large" ? "model3d.too_large" : "model3d.failed") : entry.model.name;
    b.setAttribute("aria-label", failed ? `${entry.model.name}: ${b.textContent}` : t("model3d.tag", { name: entry.model.name }));
    b.hidden = entry.status === "rest" || entry.status === "loading" && !entry.root;
  }
  function writeNote() {
    const rest = [...entries.values()].filter((e) => e.status === "rest").length;
    if (!rest) { if (note) { note.remove(); note = null; } return; }
    if (!note) { note = document.createElement("p"); note.className = "place-models-note"; note.setAttribute("role", "status"); container.append(note); }
    note.textContent = tn("model3d.rest", rest);
  }
  const offLang = onLang(() => { entries.forEach(label); writeNote(); if (cardFor) { renderCard(cardFor); } });

  /* the card */
  function close(returnFocus = true) {
    if (!card) { return; }
    card.remove(); card = null; cardFor = null;
    if (returnFocus && lastFocus && lastFocus.isConnected) { lastFocus.focus({ preventScroll: true }); }
    lastFocus = null;
  }
  function row(box, head, text) {
    const s = document.createElement("section"); s.className = "card-section";
    const h = document.createElement("h3"); h.className = "card-h"; h.textContent = head;
    const p = document.createElement("p"); p.className = "place-model-fact"; p.textContent = text;
    s.append(h, p); box.append(s);
  }
  function methodText(prov) {
    if (prov.method === "imported") { return t(prov.format === "usdz" ? "model3d.method.imported_usdz" : "model3d.method.imported"); }
    const key = "model3d.method." + prov.method;
    const text = t(key);
    return text === key ? t("model3d.method.other") : text;
  }
  function renderCard(id) {
    const entry = entries.get(id);
    if (!entry || !card) { close(false); return; }
    const m = entry.model; const prov = m.provenance || {};
    card.replaceChildren();
    const top = document.createElement("div"); top.className = "card-top";
    const kind = document.createElement("span"); kind.className = "card-kind"; kind.textContent = t("model3d.kind");
    const x = document.createElement("button"); x.type = "button"; x.className = "icon-btn card-close";
    x.setAttribute("aria-label", t("card.close"));
    const mark = document.createElement("span"); mark.className = "close-x"; mark.textContent = "×"; x.append(mark);
    x.addEventListener("click", () => close());
    top.append(kind, x);
    const h = document.createElement("h2"); h.className = "card-title"; h.id = "place-model-heading"; h.textContent = m.name;
    card.append(top, h);
    const photos = finite(prov.photos_used) ? prov.photos_used : null;
    if (photos) { row(card, t("model3d.photos"), tn("model3d.photos_n", photos)); }
    const kept = prov.frames && finite(prov.frames.kept) ? prov.frames.kept : 0;
    if (kept) { row(card, t("model3d.frames"), tn("model3d.frames_n", kept)); }
    row(card, t("model3d.method"), methodText(prov));
    const at = Date.parse(prov.built_at);
    if (Number.isFinite(at)) { row(card, t("model3d.built"), formatDate(at)); }
    if (prov.metric === false) { row(card, t("model3d.size"), t("model3d.size_unknown")); }
    if (entry.status === "failed") { row(card, t("model3d.state"), t(entry.reason === "large" ? "model3d.too_large" : "model3d.failed")); }
    const actions = document.createElement("div"); actions.className = "card-section place-model-actions";
    const adjust = document.createElement("button"); adjust.type = "button"; adjust.className = "btn ghost";
    adjust.dataset.action = "adjust"; adjust.textContent = t("model3d.adjust");
    adjust.addEventListener("click", () => {
      window.dispatchEvent(new CustomEvent(ADJUST_EVENT, { detail: { model_id: m.model_id, place } }));
    });
    actions.append(adjust); card.append(actions);
  }
  function open(id, from = null) {
    if (!entries.has(id)) { return false; }
    if (ctx.closeOthers) { ctx.closeOthers(); }
    if (!card) {
      card = document.createElement("aside");
      card.className = "card-panel place-model-card";
      card.tabIndex = -1;
      card.setAttribute("role", "dialog");
      card.setAttribute("aria-labelledby", "place-model-heading");
      card.setAttribute("data-hud-avoid", "");
      card.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); close(); } });
      if (ctx.cardHost) { ctx.cardHost.after(card); } else { container.append(card); }
    }
    lastFocus = from || (document.activeElement !== document.body ? document.activeElement : null);
    cardFor = id;
    renderCard(id);
    card.focus({ preventScroll: true });
    return true;
  }

  /* loading one model */
  function fail(entry, reason) {
    entry.status = "failed"; entry.reason = reason;
    bytes.delete(entry.key); // never drawn: nothing of it is kept
    if (entry.root) { drop3d(entry); }
    label(entry);
  }
  function drop3d(entry) {
    if (entry.holder) {
      const at = bakeHidden.indexOf(entry.holder); if (at >= 0) { bakeHidden.splice(at, 1); }
      entry.holder.removeFromParent();
    }
    if (entry.root) {
      const n = disposeObject(entry.root);
      for (const k in n) { counts.disposed[k] += n[k]; }
    }
    entry.root = null; entry.holder = null;
  }
  function remove(id) {
    const entry = entries.get(id);
    if (!entry) { return; }
    entries.delete(id);
    entry.gone = true;
    if (entry.abort) { entry.abort.abort(); }
    drop3d(entry);
    if (entry.tag) { entry.tag.remove(); }
    for (const k of [...bytes.keys()]) { if (k.startsWith(id + "@")) { bytes.delete(k); } }
    if (cardFor === id) { close(false); }
    counts.dropped += 1;
    entries.forEach((e) => { e.overBudget = false; }); // room was made: the others may fit now
  }
  function put(entry) {
    const p = placement(entry);
    if (!p || !entry.holder) { return; }
    const h = entry.holder; const inner = entry.root;
    inner.position.set(p.offset[0], p.offset[1], p.offset[2]);
    h.scale.setScalar(p.scale);
    h.rotation.set(0, p.yaw, 0);
    h.position.set(p.x, entry.ground || 0, p.z);
    entry.place = p;
    entry.needsGround = Boolean(ctx.ground);
    h.updateMatrixWorld(true);
  }
  const foot = new THREE.Vector3();
  function settle(entry) {
    if (!entry.needsGround || !entry.place || !ctx.ground) { return; }
    foot.set(entry.place.x, 0, entry.place.z); site.localToWorld(foot);
    const y = ctx.ground(foot);
    if (y === undefined) { return; } // not in yet: asked again next frame
    entry.needsGround = false;
    entry.ground = y || 0;
    entry.holder.position.y = entry.ground;
    entry.holder.updateMatrixWorld(true);
    reshade();
  }
  async function load(entry) {
    const m = entry.model; const key = entry.key;
    const stale = () => entry.gone || entry.key !== key || disposed || entry.status !== "loading"; // removed, replaced or moved to the rest meanwhile
    entry.status = "loading";
    label(entry);
    try {
      let buffer = bytes.get(key);
      if (!buffer) {
        entry.abort = new AbortController();
        counts.glbs += 1;
        buffer = await api.glb(m.model_id, LIMITS.file, entry.abort.signal);
        entry.abort = null;
        if (stale()) { return; }
        bytes.set(key, buffer);
      }
      const gltf = await bytesImages(new GLTFLoader()).parseAsync(buffer.slice(0), "");
      const root = gltf.scene || (gltf.scenes && gltf.scenes[0]);
      if (!root) { throw new Error("empty"); }
      if (stale()) { disposeObject(root); return; }
      entry.gpu = gpuBytes(root);
      const used = [...entries.values()].reduce((s, e) => s + (e !== entry && e.root ? e.gpu || 0 : 0), 0);
      if (used + entry.gpu > LIMITS.gpu) { disposeObject(root); entry.status = "rest"; entry.overBudget = true; bytes.delete(key); label(entry); writeNote(); return; }
      root.traverse((o) => {
        if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; o.frustumCulled = true; }
        if (o.isLight || o.isCamera) { o.visible = false; } // the scene's own sun and sky light it
      });
      const holder = new THREE.Group();
      holder.name = "place-model:" + m.model_id;
      holder.add(root);
      entry.root = root; entry.holder = holder;
      put(entry);
      holder.visible = false;
      site.add(holder);
      bakeHidden.push(holder); // never in the light probes: nothing of it stays when it goes
      if (env && env.arrivals) { await env.arrivals.bring(holder, 1); } else { holder.visible = true; }
      if (stale()) { if (entry.root === root) { drop3d(entry); } else { disposeObject(root); } return; }
      holder.visible = true;
      entry.status = "shown";
      label(entry);
      reshade();
    } catch (error) {
      entry.abort = null;
      if (stale()) { return; }
      if (error && error.name === "AbortError") { return; }
      fail(entry, error && error.code === "too_large" ? "large" : "error");
    }
  }

  /* the list: asked, compared with what is drawn, the stale answers dropped */
  function apply(models) {
    const wanted = new Map(models.filter((m) => m && typeof m.model_id === "string" && m.place === place).map((m) => [m.model_id, m]));
    for (const id of [...entries.keys()]) {
      const e = entries.get(id); const m = wanted.get(id);
      if (!m || keyOf(m) !== e.key) { remove(id); }
    }
    for (const [id, m] of wanted) {
      const e = entries.get(id);
      if (e) {
        const moved = JSON.stringify(e.model.placement) !== JSON.stringify(m.placement);
        e.model = m;
        if (moved && e.holder) { e.ground = 0; put(e); reshade(); }
        label(e);
        continue;
      }
      entries.set(id, { model: m, key: keyOf(m), status: "waiting", root: null, holder: null, tag: null, abort: null, gpu: null, ground: 0 });
    }
    // what is drawn: the nearest within the limits; a model already in keeps its place
    const items = [...entries.values()].map((e) => {
      const p = placement(e);
      return { id: e.model.model_id, distance: p ? Math.hypot(p.x, p.z) : Infinity, bytes: e.model.bytes, gpu: e.gpu };
    });
    const choice = chooseShown(items, LIMITS);
    const large = new Set(choice.large); const shown = new Set(choice.shown);
    for (const e of entries.values()) {
      const id = e.model.model_id;
      if (large.has(id)) { fail(e, "large"); continue; }
      if (!placement(e)) { fail(e, "error"); continue; }
      if (shown.has(id)) {
        if (e.status === "waiting" || e.status === "rest" && !e.overBudget) { load(e); }
      } else if (e.status !== "failed") {
        if (e.abort) { e.abort.abort(); e.abort = null; }
        drop3d(e); bytes.delete(e.key); e.status = "rest"; label(e);
      }
    }
    writeNote();
    if (cardFor) { if (entries.has(cardFor)) { renderCard(cardFor); } else { close(false); } }
  }
  async function refresh() {
    if (disposed || !ready) { return; }
    const mine = ++gen;
    if (asking) { asking.abort(); }
    const abort = new AbortController(); asking = abort;
    counts.lists += 1;
    let answer;
    try { answer = await api.list(place, abort.signal); } catch (error) {
      if (mine !== gen || disposed) { return; }
      // the session ended or the place is gone: nothing of it stays drawn; a passing failure keeps what is drawn
      if (error && (error.status === 401 || error.status === 403 || error.status === 404)) { apply([]); }
      return;
    } finally { if (asking === abort) { asking = null; } }
    if (mine !== gen || disposed) { return; } // a newer ask (or a drop) came meanwhile
    apply(Array.isArray(answer && answer.models) ? answer.models : []);
  }
  // a change anywhere (an Add, a forget, a user's deletion): everything goes at once, then the list again
  function dropAll() {
    gen += 1;
    if (asking) { asking.abort(); asking = null; }
    for (const id of [...entries.keys()]) { remove(id); }
    bytes.clear();
    writeNote();
    reshade();
    refresh();
  }

  const onChanged = () => { refresh(); };
  const onStorage = (ev) => { if (ev.key === null || ev.key === CHANGED_KEY) { dropAll(); } };
  const onVisible = () => { if (document.visibilityState === "visible") { refresh(); } };
  window.addEventListener(CHANGED_EVENT, onChanged);
  window.addEventListener("storage", onStorage);
  document.addEventListener("visibilitychange", onVisible);
  const timer = setInterval(() => { if (document.visibilityState === "visible") { refresh(); } }, LIMITS.poll);

  // lazily: once the place itself is in (its frame and ground), never before the look is shown
  Promise.resolve(ctx.whenReady).then(() => {
    if (disposed) { return; }
    frame = ctx.frame();
    if (!frame) { return; }
    shareFrame(ctx.place, frame); // the place menu moves points in this frame too
    ready = true;
    refresh();
  }).catch(() => {});

  /* every frame (after the camera moved): the labels over their models, the ground under a new one */
  const at = new THREE.Vector3(); const pr = {};
  function onFrame() {
    if (!entries.size) { return; }
    const { width, height } = stage.size();
    for (const e of entries.values()) {
      if (e.holder) { settle(e); }
      const b = e.tag;
      if (!b || b.hidden) { continue; }
      const p = e.place || placement(e);
      if (!p) { b.style.visibility = "hidden"; continue; }
      at.set(p.x, (e.ground || 0) + (e.status === "failed" ? 0.4 : Math.max(0.4, p.height + 0.3)), p.z);
      site.localToWorld(at);
      stage.project(at, pr);
      const on = pr.visible && pr.x > -40 && pr.y > -20 && pr.x < width + 40 && pr.y < height + 20;
      b.style.visibility = on ? "" : "hidden";
      if (on) { b.style.transform = `translate(${Math.round(pr.x)}px, ${Math.round(pr.y)}px) translate(-50%, -100%)`; }
    }
  }

  /* a click on the canvas that hit no subject and no card: the nearest model under it */
  const ray = new THREE.Raycaster(); const ndc = new THREE.Vector2();
  function click(x, y) {
    const shown = [...entries.values()].filter((e) => e.holder && e.holder.visible);
    if (!shown.length) { return false; }
    const { width, height } = stage.size();
    ndc.set((x / width) * 2 - 1, -(y / height) * 2 + 1);
    ray.setFromCamera(ndc, stage.camera);
    const hits = ray.intersectObjects(shown.map((e) => e.holder), true);
    if (!hits.length) { return false; }
    let o = hits[0].object;
    while (o && !(o.name || "").startsWith("place-model:")) { o = o.parent; }
    return o ? open(o.name.slice("place-model:".length)) : false;
  }

  function probe() {
    const names = new Set();
    stage.scene.traverse((o) => { if ((o.name || "").startsWith("place-model:")) { names.add(o.name.slice(12)); } });
    return {
      ready, place, gen, lists: counts.lists, glbs: counts.glbs, dropped: counts.dropped, disposed: { ...counts.disposed },
      inScene: [...names].sort(), bytes: [...bytes.keys()].sort(), note: note ? note.textContent : null, card: cardFor,
      models: [...entries.values()].map((e) => {
        const w = new THREE.Vector3(); const s = {};
        if (e.holder) { e.holder.getWorldPosition(w); }
        if (e.place) { at.set(e.place.x, (e.ground || 0) + e.place.height / 2, e.place.z); site.localToWorld(at); stage.project(at, s); }
        return { id: e.model.model_id, status: e.status, reason: e.reason || null, gpu: e.gpu, place: e.place ? { x: +e.place.x.toFixed(3), z: +e.place.z.toFixed(3), yaw: +e.place.yaw.toFixed(4), scale: e.place.scale } : null,
          world: e.holder ? w.toArray().map((v) => +v.toFixed(3)) : null, screen: e.place ? { x: Math.round(s.x), y: Math.round(s.y), visible: s.visible } : null, ground: e.ground || 0, tag: e.tag ? { text: e.tag.textContent, hidden: e.tag.hidden } : null };
      }),
    };
  }

  return {
    frame: onFrame, click, close, refresh, dropAll, probe, open,
    geo: () => frame, // the place's lat/lon ↔ plaza metres (placeFrame), once the place is in: for the place menu's picking
    stats() { return { models: entries.size, shown: [...entries.values()].filter((e) => e.status === "shown").length, gpu: [...entries.values()].reduce((s, e) => s + (e.root ? e.gpu || 0 : 0), 0) }; },
    dispose() {
      disposed = true; gen += 1;
      if (frame && sharedFrame(ctx.place) === frame) { shareFrame(ctx.place, null); }
      if (asking) { asking.abort(); }
      clearInterval(timer);
      window.removeEventListener(CHANGED_EVENT, onChanged);
      window.removeEventListener("storage", onStorage);
      document.removeEventListener("visibilitychange", onVisible);
      offLang();
      for (const id of [...entries.keys()]) { remove(id); }
      bytes.clear();
      close(false);
      if (note) { note.remove(); }
      layer.remove();
    },
  };
}
