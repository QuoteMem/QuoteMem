/* The identity hue of every subject. The memory web, the memory universe and the console's
   Memories table colour one subject alike: they read the same graph and colour it here. Pure
   (no THREE): common.js builds the views' colours from it, and the console loads it with
   import().

   Every entity has a stable identity hue. It shows as the planet's rim light, the swatch on its
   label, the tint of its arcs, its end of every strand, its chip on the card and its chip in the
   Memories table. The user is warm cream, and no one else gets cream.
   Pastels at one lightness and saturation look alike and name no one, so there are
   HUE_FAMILIES well-separated families in OKLCH
   (L ≈ 0.70-0.80, C ≈ 0.13), and amber is left out (it marks the user's words and the
   selection). Entities are coloured greedily, heaviest ties first, so that entities that
   share memories get different families. When a family is used again, it comes back at
   another lightness. Deterministic: the result depends only on the entities and each memory's
   anchors, not on their order. */
export const HUE_FAMILIES = [12, 44, 118, 152, 188, 226, 262, 300, 338]; // OKLCH hue angles; amber (≈ 75°) left free
export const HUE_SHADES = [[0.76, 0.135], [0.69, 0.13], [0.82, 0.11]];  // [L, C] for a family's 1st, 2nd, 3rd use
export const USER_HUE = "#efe3c8";

/* OKLCH → linear sRGB [r, g, b] (Björn Ottosson's OKLab), with chroma reduced until it is in
   gamut. */
export function oklchLinear(L, C, hDeg) {
  const h = (hDeg * Math.PI) / 180;
  for (let c = C; c >= 0; c -= 0.005) {
    const a = c * Math.cos(h);
    const b = c * Math.sin(h);
    const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
    const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
    const s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
    const r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
    const g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
    const bb = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s;
    if (r >= 0 && r <= 1 && g >= 0 && g <= 1 && bb >= 0 && bb <= 1) { return [r, g, bb]; }
  }
  return [L ** 3, L ** 3, L ** 3];
}

/* A linear sRGB colour as "#rrggbb" (the sRGB transfer, then 8 bits a channel). */
export function linearCss(rgb) {
  return "#" + rgb.map((c) => {
    const v = c < 0.0031308 ? c * 12.92 : 1.055 * c ** 0.41666 - 0.055;
    return Math.round(Math.min(1, Math.max(0, v)) * 255).toString(16).padStart(2, "0");
  }).join("");
}

// Only the HUE_SHARED busiest entities are coloured against their neighbours (a candidate-sized
// matrix, never n × n); the rest, which no view draws at once with all of them, take the least used
// family. Every demo-sized store is coloured in full.
const HUE_SHARED = 96;

/* hueSpecs(data) → Map(id → [L, C, hue angle]) for every entity but the user, from
   data.entities (each {id}) and data.memories (each {entity_id, about_entity_ids}). */
export function hueSpecs(data) {
  const n = data.entities.length;
  const index = new Map(data.entities.map((e, k) => [e.id, k]));
  const degree = new Float64Array(n);
  const anchorsOf = (m) => [m.entity_id, ...m.about_entity_ids].filter((id) => id !== "user" && index.has(id)).map((id) => index.get(id));
  for (const m of data.memories) { for (const k of anchorsOf(m)) { degree[k] += 1; } }
  const order = data.entities.map((e, k) => k).filter((k) => data.entities[k].id !== "user")
    .sort((p, q) => degree[q] - degree[p] || (data.entities[p].id < data.entities[q].id ? -1 : 1));
  // the graph of shared memories between the candidates (the user is cream: left out)
  const c = Math.min(order.length, HUE_SHARED);
  const slot = new Int32Array(n).fill(-1);
  order.slice(0, c).sort((p, q) => p - q).forEach((k, s) => { slot[k] = s; });
  const cands = [];
  for (let k = 0; k < n; k++) { if (slot[k] >= 0) { cands.push(k); } }
  const w = new Float64Array(c * c);
  for (const m of data.memories) {
    const a = anchorsOf(m).filter((k) => slot[k] >= 0).map((k) => slot[k]);
    for (let x = 0; x < a.length; x++) {
      for (let y = x + 1; y < a.length; y++) { w[a[x] * c + a[y]] += 1; w[a[y] * c + a[x]] += 1; }
    }
  }
  const family = new Int32Array(n).fill(-1);
  const used = new Int32Array(HUE_FAMILIES.length);
  const specs = new Map();
  for (const k of order) {
    let best = 0;
    let bestCost = Infinity;
    const s = slot[k];
    for (let f = 0; f < HUE_FAMILIES.length; f++) {
      let cost = used[f] * 2.5; // spread the families evenly
      if (s >= 0) { for (const j of cands) { if (family[j] === f) { cost += w[s * c + slot[j]] * 4; } } }
      if (cost < bestCost) { bestCost = cost; best = f; }
    }
    family[k] = best;
    const [L, C] = HUE_SHADES[used[best] % HUE_SHADES.length];
    used[best] += 1;
    specs.set(data.entities[k].id, [L, C, HUE_FAMILIES[best]]);
  }
  return specs;
}

/* hueCss(data) → Map(id → "#rrggbb") for every entity, the user's cream included. */
export function hueCss(data, specs = hueSpecs(data)) {
  const css = new Map();
  for (const e of data.entities) {
    const spec = specs.get(e.id);
    css.set(e.id, spec ? linearCss(oklchLinear(...spec)) : USER_HUE);
  }
  return css;
}

/* hueData(graph) → the {entities, memories} the hues are read from, for a MemoryGraphV1 answer
   as the views index it (universe/main.js): its entities, the user, and any id a memory is
   anchored to that the graph does not list; each memory's entity (the user when it has none)
   and its other subjects, each once. */
export function hueData(graph) {
  const ids = new Set(["user"]);
  const text = (v) => typeof v === "string" && v !== "";
  const list = (v) => (Array.isArray(v) ? v : []);
  for (const e of list(graph && graph.entities)) { if (e && text(e.entity_id)) { ids.add(e.entity_id); } }
  const memories = [];
  const kept = new Set();
  for (const m of list(graph && graph.memories)) {
    if (!m || !text(m.memory_id) || kept.has(m.memory_id)) { continue; }
    kept.add(m.memory_id);
    const entity = text(m.entity_id) ? m.entity_id : "user";
    const about = [];
    for (const id of list(m.about_entity_ids)) {
      if (text(id) && id !== entity && !about.includes(id)) { about.push(id); }
    }
    for (const id of [entity, ...about]) { ids.add(id); }
    memories.push({ entity_id: entity, about_entity_ids: about });
  }
  return { entities: Array.from(ids, (id) => ({ id })), memories };
}
