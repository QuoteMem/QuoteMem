/* QuoteMem memory universe: the Cloud Isles skin's Memory web as a bright low-poly diorama of floating
   islands (full-resolution 3D, soft shadows, no post pass).

   - subject   a low-poly figure (isles-figures.js) on its own floating island, amid its kind's
               signature props (a bench, a kennel, a forecourt and a flag, ...): a faceted grass cap
               with an overhanging rim over an inverted cone of earth and rock in tilted strata,
               hanging roots and a few loose stones under it, a small pennant in the type's hue;
               the island's size carries the body's mass in a narrow range (figures keep one size
               per kind), its height floats a little per id; the user's is the largest and highest
   - memory    about one subject: a coin floating near its island's rim (amber for the user's own
               words); shared by two: a plank of ONE bridge from rim to rim, in time order from the
               left end on screen; three or more: a tile of a small floating stone plaza near the
               members' islands. A bridge is one straight line seen from above, and no island or
               bridge ever moves (isles-layout.js). The kind of a pair's bridge (a rope bridge, a
               timber bridge, a stone arch with a timber deck) is the pair's own (bridgeKind): it
               never changes with time, with new memories or after a reload. How much they share
               shows as growth of that same kind: a wider deck with more planks, stronger rails,
               more posts or stones, then lanterns
   - light     a warm sun with soft shadows, a sky and ground fill, a warm rim light from behind;
               a clear sky dome with a sun glow (isles-env.js adds the cloud sea, falls and life)

   Everything here is used only when ISLES is on, by the Memory web; the cosmos, comic and pixel
   skins never load it. It imports only three.js and the isles modules. */

import * as THREE from "./three.js";
import { createFigure } from "./isles-figures.js";
import { CURVES } from "./isles-layout.js";

export { createIsleEnvironment } from "./isles-env.js";

/* Colours (sRGB): wood, stone, rope and the plank states. */
const C = Object.freeze({
  wood0: "#b87a44", wood1: "#a86c3a", wood2: "#c98f55", woodDark: "#6e4426", rope: "#d9b77c",
  stone0: "#bcb7ab", stone1: "#a8a397", stone2: "#cdc8bb", moss: "#7fa65a", amber: "#ffbf4a",
  past: "#97a184", pastMoss: "#86a066", cracked: "#8a6440", gold: "#ffd35a", lit: "#fff2c4",
  dim: "#dfe5ec", lantern: "#ffd27a", earth: "#8a5a34", rock: "#6c6e7c",
});
const col = (hex) => new THREE.Color(hex);
const COL = Object.fromEntries(Object.entries(C).map(([k, v]) => [k, col(v)]));

function hash32(text, salt = 0) {
  let h = (2166136261 ^ salt) >>> 0;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}
function rngOf(seed) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
}

/* How high an island floats (world units, deterministic per id): the user's a little above the rest. */
export function isleHeight(id, star) { return star ? 0.95 : ((hash32(String(id), 5) % 1000) / 1000 - 0.5) * 1.5; }

/* The direction the figures face at rest (the default camera's side), set once by the Memory web. */
let facing = 0;
export function setIsleFacing(angle) { facing = angle; }

/* The renderer for this look: soft shadows, gentle tone mapping. The shadow map is drawn again
   only when something that casts a shadow (or the sun) moved: isleRender. */
export function setupIsleRenderer(renderer) {
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.shadowMap.autoUpdate = false;
  renderer.shadowMap.needsUpdate = true;
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.toneMappingExposure = 1.0;
}

/* One frame of this look. The casters' places, the sun's frame and the map size are summed into
   one number; when it changes the shadow map is drawn again, at most every third frame while
   things keep moving (a walker's shadow trails by two frames at most; a breath or a turn in place
   does not count), at once after a still spell. The scene's matrices are brought up to date
   once, here.
   The surroundings are a scene of their own (scene.userData.backdrop: { scene, camera }, its camera
   the view's own when it names none): they are drawn first and the depth is cleared after them, so no
   cloud, mist, far island, bird or mote ever covers an island, a bridge, a path or a figure, from
   any angle and at any time. */
const SHADOW_EVERY = 3;
const snapTo = (v, s) => Math.round(v * s); // (a breath moves a shadow too little to redraw it for)
const shadowState = new WeakMap();
export function isleRender(renderer, scene, camera, once = false) { // once: a single frame drawn on its own (always fresh shadows)
  let st = shadowState.get(renderer);
  if (!st) { st = { sum: NaN, dirty: true, ago: SHADOW_EVERY }; shadowState.set(renderer, st); }
  scene.updateMatrixWorld();
  let sum = 0;
  let k = 1;
  scene.traverseVisible((o) => {
    if (o.isLight) {
      if (o.shadow) { sum += k * (o.shadow.mapSize.x + (o.castShadow ? 1 : 0) + o.shadow.camera.right * 3); }
      const e = o.matrixWorld.elements;
      sum += k * (e[12] + 3 * e[13] + 7 * e[14]);
      k = (k % 97) + 1;
      return;
    }
    if (!o.castShadow || !o.isMesh) { return; }
    const e = o.matrixWorld.elements;
    // where it stands and how big it is (a figure turning in place keeps its shadow)
    const sx = Math.hypot(e[0], e[1], e[2]);
    const sy = Math.hypot(e[4], e[5], e[6]);
    const sz = Math.hypot(e[8], e[9], e[10]);
    sum += k * (snapTo(sx, 20) + 3 * snapTo(sy, 20) + 7 * snapTo(sz, 20) + 11 * snapTo(e[12], 30) + 13 * snapTo(e[13], 30) + 17 * snapTo(e[14], 30));
    if (o.isInstancedMesh) { sum += k * (19 * o.count + 23 * o.instanceMatrix.version); }
    k = (k % 97) + 1;
  });
  if (sum !== st.sum) { st.sum = sum; st.dirty = true; }
  st.ago += 1;
  if (once || (st.dirty && st.ago >= SHADOW_EVERY)) { renderer.shadowMap.needsUpdate = true; st.dirty = false; st.ago = 0; }
  const back = scene.userData.backdrop;
  const clears = renderer.autoClear;
  const ground = scene.background; // (a scene's own background would clear what is drawn)
  if (back) {
    scene.background = null;
    renderer.render(back.scene, back.camera || camera);
    renderer.clearDepth();
    renderer.autoClear = false;
  }
  const auto = scene.matrixWorldAutoUpdate;
  scene.matrixWorldAutoUpdate = false;
  renderer.render(scene, camera);
  scene.matrixWorldAutoUpdate = auto;
  renderer.autoClear = clears;
  scene.background = ground;
}

/* A merged, flat-shaded, vertex-coloured geometry from triangles (outward faces told by a hint). */
function builder() {
  const pos = [];
  const colr = [];
  const va = new THREE.Vector3();
  const vb = new THREE.Vector3();
  const n = new THREE.Vector3();
  const m = new THREE.Vector3();
  function tri(a, b, c, color, inside) {
    va.subVectors(b, a); vb.subVectors(c, a); n.crossVectors(va, vb);
    m.set((a.x + b.x + c.x) / 3 - inside.x, (a.y + b.y + c.y) / 3 - inside.y, (a.z + b.z + c.z) / 3 - inside.z);
    const order = n.dot(m) >= 0 ? [a, b, c] : [a, c, b];
    for (const p of order) { pos.push(p.x, p.y, p.z); colr.push(color.r, color.g, color.b); }
  }
  function geo(g, matrix, color) {
    const src = g.index ? g.toNonIndexed() : g;
    const p = src.getAttribute("position");
    const v = new THREE.Vector3();
    for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).applyMatrix4(matrix); pos.push(v.x, v.y, v.z); colr.push(color.r, color.g, color.b); }
  }
  function build() {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute("color", new THREE.Float32BufferAttribute(colr, 3));
    g.computeVertexNormals();
    g.computeBoundingSphere();
    return g;
  }
  return { tri, geo, build };
}

const GRASS = [col("#6cc24a"), col("#5db43f"), col("#7fd055"), col("#55a83a")];
const GRASS_RIM = col("#93d862");
const GRASS_SIDE = col("#4c9a35");
const UNDER = col("#5f3c22");
const STRATA = [col("#a2703f"), col("#c79158"), col("#84552f"), col("#9a5f34"), col("#8f919c"), col("#737584"), col("#55556a")];
const ROCK_MID = col("#a3a8b6");
const ROCK_LIGHT = col("#bfc3cd");
const ROOT = [col("#4f7a2a"), col("#6b4a2a"), col("#3f6b2c")];

/* One island of unit cap radius, top at y = 0 (per id: sides, rim, strata tilt, roots, stones). */
const islandCache = new Map();
function islandGeometry(id, star) {
  const key = star ? "star" : String(hash32(String(id), 11) % 24);
  if (islandCache.has(key)) { return islandCache.get(key); }
  const rnd = rngOf(hash32(key, 3));
  const B = builder();
  const N = star ? 16 : 11 + Math.floor(rnd() * 4);
  const ang = [];
  const rho = [];
  for (let i = 0; i < N; i++) { ang.push(((i + (rnd() - 0.5) * 0.35) / N) * Math.PI * 2); rho.push(1 + (rnd() - 0.5) * 0.16); }
  const P = (r, y, i, twist = 0) => new THREE.Vector3(Math.cos(ang[i % N] + twist) * r * rho[i % N], y, Math.sin(ang[i % N] + twist) * r * rho[i % N]);
  const top = new THREE.Vector3(0, 0.05, 0);
  const above = new THREE.Vector3(0, -2, 0);
  const shade = (c, k) => c.clone().multiplyScalar(k);
  // the grass cap: a gentle dome in two rings, a light bevel at the rim, a darker side band
  for (let i = 0; i < N; i++) {
    const j = i + 1;
    const g0 = GRASS[Math.floor(rnd() * GRASS.length)];
    const g1 = GRASS[Math.floor(rnd() * GRASS.length)];
    const g2 = GRASS[Math.floor(rnd() * GRASS.length)];
    const m0 = P(0.5, 0.042, i); const m1 = P(0.5, 0.042, j);
    const t0 = P(0.88, 0.018, i); const t1 = P(0.88, 0.018, j);
    const b0 = P(1.0, -0.03, i); const b1 = P(1.0, -0.03, j);
    const s0 = P(0.985, -0.17, i); const s1 = P(0.985, -0.17, j);
    const u0 = P(0.84, -0.25, i); const u1 = P(0.84, -0.25, j);
    B.tri(top, m0, m1, g0, above);
    B.tri(m0, t0, t1, g1, above); B.tri(m0, t1, m1, g2, above);
    B.tri(t0, b0, b1, GRASS_RIM, above); B.tri(t0, b1, t1, shade(GRASS_RIM, 0.94), above);
    const side = new THREE.Vector3(0, -0.1, 0);
    B.tri(b0, s0, s1, GRASS_SIDE, side); B.tri(b0, s1, b1, shade(GRASS_SIDE, 0.9), side);
    const lip = new THREE.Vector3(0, 0.3, 0);
    B.tri(s0, u0, u1, UNDER, lip); B.tri(s0, u1, s1, shade(UNDER, 0.9), lip);
  }
  // the cone: rings of layered earth and rock to an off-centre tip, coloured by tilted strata
  const K = 5;
  const depth = star ? 1.7 : 1.25 + rnd() * 0.45;
  const tilt = (rnd() - 0.5) * 0.5;
  const tip = new THREE.Vector3((rnd() - 0.5) * 0.25, -0.25 - depth, (rnd() - 0.5) * 0.25);
  let prev = [];
  for (let i = 0; i < N; i++) { prev.push(P(0.84, -0.25, i)); }
  for (let k = 1; k <= K; k++) {
    const f = k / K;
    const ring = [];
    const y = -0.25 - depth * Math.pow(f, 0.85);
    const twist = (rnd() - 0.5) * 0.12;
    for (let i = 0; i < N; i++) {
      if (k === K) { ring.push(tip); continue; }
      const r = 0.84 * Math.pow(1 - f, 1.05) * (1 + (rnd() - 0.5) * 0.18);
      const p = P(r, y + (rnd() - 0.5) * 0.06, i, twist);
      p.x += tip.x * f; p.z += tip.z * f;
      ring.push(p);
    }
    for (let i = 0; i < N; i++) {
      const j = (i + 1) % N;
      const a = prev[i]; const b = prev[j]; const c = ring[i]; const d = ring[j];
      const cy = (a.y + b.y + c.y) / 3;
      const s = -cy + tilt * (a.x + b.x) * 0.5;
      const band = Math.max(0, Math.min(STRATA.length - 1, Math.floor((s - 0.2) / (depth / STRATA.length) + 0.3)));
      const tone = 0.92 + rnd() * 0.12;
      const inside = new THREE.Vector3(tip.x * f, cy, tip.z * f);
      B.tri(a, c, b, shade(STRATA[band], tone), inside);
      if (k < K) { B.tri(b, c, d, shade(STRATA[band], tone * 0.95), inside); }
    }
    prev = ring;
  }
  // hanging roots and vines under the rim, and a couple of loose stones below
  const mat = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const roots = star ? 7 : 3 + Math.floor(rnd() * 3);
  for (let r = 0; r < roots; r++) {
    const a = rnd() * Math.PI * 2;
    const len = 0.25 + rnd() * 0.45;
    const g = new THREE.ConeGeometry(0.03 + rnd() * 0.02, len, 3);
    q.setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI + (rnd() - 0.5) * 0.3);
    mat.compose(new THREE.Vector3(Math.cos(a) * 0.72, -0.24 - len * 0.5, Math.sin(a) * 0.72), q, new THREE.Vector3(1, 1, 1));
    B.geo(g, mat, ROOT[r % ROOT.length]);
  }
  for (let s = 0; s < 2; s++) {
    const a = rnd() * Math.PI * 2;
    const g = new THREE.DodecahedronGeometry(0.08 + rnd() * 0.08, 0);
    q.setFromEuler(new THREE.Euler(rnd() * 3, rnd() * 3, rnd() * 3));
    mat.compose(new THREE.Vector3(Math.cos(a) * (0.75 + rnd() * 0.25), -0.7 - rnd() * 0.8, Math.sin(a) * (0.75 + rnd() * 0.25)), q, new THREE.Vector3(1, 0.8, 1));
    B.geo(g, mat, s ? ROCK_LIGHT : ROCK_MID);
  }
  const out = B.build();
  islandCache.set(key, out);
  return out;
}

/* A small pennant on a pole at the rim, in the type's hue (merged; per hue). */
const pennantCache = new Map();
function pennantGeometry(hue) {
  if (pennantCache.has(hue)) { return pennantCache.get(hue); }
  const B = builder();
  const m = new THREE.Matrix4();
  m.makeTranslation(0, 0.3, 0);
  B.geo(new THREE.CylinderGeometry(0.018, 0.022, 0.6, 5), m, COL.woodDark);
  const cloth = col(hue);
  const a = new THREE.Vector3(0.01, 0.58, 0);
  const b = new THREE.Vector3(0.01, 0.38, 0);
  const c = new THREE.Vector3(0.3, 0.5, 0.03);
  B.tri(a, b, c, cloth, new THREE.Vector3(0, 0.48, -1));
  B.tri(a, c, b, cloth.clone().multiplyScalar(0.8), new THREE.Vector3(0, 0.48, 1));
  const out = B.build();
  pennantCache.set(hue, out);
  return out;
}

/* An island's cap radius from the body it stands for (the cosmos planet radius, 0.35 to 2.6): a gentle
   capped curve over a narrow range, so a heavy subject's island never dwarfs its figure (a person
   stands about half as tall as the smallest island's cap is wide). The user's island is the
   largest. Below the smallest body (fading in) the island grows from nothing. */
const ISLE_MIN = 1.4;
const ISLE_SPAN = 1.05;
const GREET_S = 2.4; // a greeting: the turn toward the viewer, the wave and the turn back
const ISLE_USER = 3.1;
export function isleRadius(radius, star) {
  const grow = Math.min(1, Math.max(0, radius) / 0.35);
  if (star) { return ISLE_USER * grow; }
  return (ISLE_MIN + ISLE_SPAN * (1 - Math.exp(-Math.max(0, radius - 0.35) / 0.8))) * grow;
}
const RING = new THREE.TorusGeometry(1.0, 0.035, 4, 32).rotateX(Math.PI / 2);
const PUFF = new THREE.IcosahedronGeometry(1, 0);
const picks = [];
const tmpA = new THREE.Vector3();
const tmpB = new THREE.Vector3();

/* The grass cap's height at a distance rho (in cap radii) from the centre, for a unit island. */
function capHeight(rho) {
  if (rho < 0.5) { return 0.05 - 0.016 * rho; }
  if (rho < 0.88) { return 0.042 - ((rho - 0.5) / 0.38) * 0.024; }
  return 0.018;
}

/* A subject (the same interface as the kits' planets): an island, its figure, the kind's signature
   props round it and a pennant. The figure and its props keep one size whatever the island's. */
export function createIslePlanet(stage, { type = "other", hue = "#7c8398", radius = 1, id = "", star = false, figure: style } = {}) {
  const group = new THREE.Group();
  const h = hash32(String(id), 1);
  const mat = new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.86, metalness: 0 });
  const island = new THREE.Mesh(islandGeometry(id, star), mat);
  island.castShadow = false; // (figures and their sets cast the shadows; an island's own would fall into the clouds)
  island.receiveShadow = true;
  island.rotation.y = ((h >>> 3) % 360) * (Math.PI / 180);
  const sy = star ? 1 : 0.9 + ((h >>> 5) % 20) / 100;
  const fig = createFigure(star ? "user" : type, String(id), { hue, style });
  const figure = fig.object;
  // one material per subject: the dim and emphasis act on all its parts
  figure.material = mat;
  if (fig.eyes) { fig.eyes.material = mat; }
  if (fig.arm) { fig.arm.material = mat; }
  if (fig.set) { fig.set.material = mat; }
  if (fig.ground) { fig.ground.material = mat; }
  const stand = new THREE.Group(); // the figure and its props, turned toward the default view
  const holder = new THREE.Group();
  holder.add(figure);
  stand.add(holder);
  if (fig.set) { stand.add(fig.set); }
  // contact blobs on the island under the figure and its props, shown while no real-time shadow is drawn
  const contacts = [createContactBlob(stage, Math.max(0.24, 0.55 * fig.height))];
  contacts[0].position.set(fig.at[0], 0.03, fig.at[1]);
  if (fig.set) {
    const box = fig.set.geometry.boundingBox || (fig.set.geometry.computeBoundingBox(), fig.set.geometry.boundingBox);
    const blob = createContactBlob(stage, Math.max(0.2, 0.42 * Math.max(box.max.x - box.min.x, box.max.z - box.min.z)), 0.6);
    blob.position.set((box.min.x + box.max.x) / 2, 0.025, (box.min.z + box.max.z) / 2);
    contacts.push(blob);
  }
  for (const c of contacts) { stand.add(c); }
  const ground = fig.ground;
  const pennant = new THREE.Mesh(pennantGeometry(star ? "#e0a73a" : hue), mat);
  pennant.castShadow = false;
  pennant.visible = !fig.flag; // an organisation and the user fly their own flag
  const pa = ((h >>> 7) % 100) / 100 * Math.PI * 2;
  const ringMat = new THREE.MeshStandardMaterial({ color: col(hue), emissive: col(hue), emissiveIntensity: 0.6, flatShading: true, roughness: 0.6 });
  const ring = new THREE.Mesh(RING, ringMat);
  ring.visible = false;
  group.add(island, stand, pennant, ring);
  if (ground) { group.add(ground); }
  // campfire smoke: a few soft puffs rising and fading
  const puffs = [];
  if (fig.smoke) {
    for (let i = 0; i < 4; i++) {
      const m = new THREE.MeshStandardMaterial({ color: col("#f2efe8"), flatShading: true, roughness: 1, transparent: true, opacity: 0.5, depthWrite: false });
      const p = new THREE.Mesh(PUFF, m);
      stand.add(p);
      puffs.push(p);
    }
  }
  const phase = (h % 1000) / 159;
  const look = ((h >>> 11) % 2) === 0;
  const blinkEvery = 3.2 + ((h >>> 13) % 100) / 40;
  let r = isleRadius(radius, star);
  let hopAt = -1;
  let waveAt = -1;
  let emphasis = 0;
  let pick = null;
  let face = null;
  let greetAt = -1; // a greeting (sound.js "greet"): it turns toward the viewer while it waves
  let greetYaw = 0;
  let now = 0;
  const base = new THREE.Color(1, 1, 1);
  const dimTo = col("#e4ecf4");
  const offF = stage.onFrame((dt, elapsed) => {
    now = elapsed;
    if (stage.isleFigK) { stand.scale.setScalar(figScale()); } // (a phone turned: the figures follow)
    const t = stage.uniforms.uTime.value;
    const calm = stage.reducedMotion;
    stand.rotation.y = facing;
    if (ground) { ground.rotation.y = facing; }
    // idle: breathing and a slow look round (people and pets), a hop on select, a wave on hover
    const breathe = fig.living && !calm ? 1 + 0.022 * Math.sin(t * 1.7 + phase) : 1;
    holder.scale.set(1, breathe, 1);
    let yaw = fig.living && !calm ? (look ? 0.35 * Math.sin(t * 0.37 + phase) : 0.12 * Math.sin(t * 0.23 + phase)) : 0;
    if (face) { yaw = Math.atan2(face.x, face.z) - facing; }
    if (greetAt >= 0) { // turn toward the viewer, wave, then turn back (eased both ways)
      const k = (elapsed - greetAt) / GREET_S;
      if (k >= 1 || calm) { greetAt = -1; } else { const s = Math.min(1, k / 0.18, (1 - k) / 0.25); const d = Math.atan2(Math.sin(greetYaw - yaw), Math.cos(greetYaw - yaw)); yaw += d * s * s * (3 - 2 * s); }
    }
    holder.rotation.y = yaw;
    let hop = 0;
    if (hopAt >= 0) {
      const k = (elapsed - hopAt) / 0.5;
      if (k >= 1 || calm) { hopAt = -1; } else { hop = Math.sin(Math.PI * k) * 0.3; }
    }
    let wig = 0;
    let lift = 0;
    if (waveAt >= 0) {
      const k = (elapsed - waveAt) / 1.4;
      if (k >= 1 || calm) { waveAt = -1; } else if (fig.arm) { // the right arm goes up and waves
        const up = Math.min(1, k * 5, (1 - k) * 5);
        lift = up * (2.55 + 0.35 * Math.sin(k * Math.PI * 6));
      } else { // no arm: a little bounce and a sway
        hop += Math.sin(Math.PI * k) * 0.1; wig = Math.sin(k * Math.PI * 4) * 0.12 * (1 - k);
      }
    }
    if (fig.arm) { fig.arm.rotation.z = fig.armRest + lift; }
    holder.rotation.z = wig;
    holder.position.y = hop;
    if (fig.eyes) { // a blink every few seconds
      const b = calm ? 1 : (t + phase) % blinkEvery;
      fig.eyes.scale.y = !calm && b < 0.13 ? 0.15 : 1;
    }
    for (let i = 0; i < puffs.length; i++) {
      const p = puffs[i];
      const k = calm ? (i + 0.5) / puffs.length : ((t * 0.22 + i / puffs.length) % 1);
      p.position.set(fig.smoke[0] + Math.sin(k * 5 + i) * 0.07 * k, fig.smoke[1] + k * 1.1, fig.smoke[2] + k * 0.08);
      p.scale.setScalar(0.05 + k * 0.13);
      p.material.opacity = 0.45 * Math.min(1, k * 6) * (1 - k);
    }
    if (ring.visible) { ringMat.emissiveIntensity = 0.55 + 0.2 * Math.sin(t * 2.0); }
  });
  // full size once the island is grown (the web may stand them larger on a portrait screen: stage.isleFigK)
  function figScale() { return Math.min(1, r / ISLE_MIN) * (stage.isleFigK ? stage.isleFigK() : 1); }
  function apply() {
    island.scale.set(r, r * sy, r);
    if (ground) { ground.scale.set(r, r * sy, r); }
    const rho = Math.min(0.8, Math.hypot(fig.at[0], fig.at[1]) / Math.max(1e-3, r));
    stand.position.y = capHeight(rho) * r * sy - 0.01;
    holder.position.x = fig.at[0];
    holder.position.z = fig.at[1];
    stand.scale.setScalar(figScale());
    pennant.position.set(Math.cos(pa) * r * 0.8, 0.02 * r, Math.sin(pa) * r * 0.8);
    pennant.scale.setScalar(Math.min(1.3, 0.7 + 0.25 * r));
    ring.scale.set(r * 1.02, r, r * 1.02);
    ring.position.y = -0.03 * r;
  }
  apply();
  const planet = {
    object: group,
    body: island,
    get radius() { return r; },
    get figure() { return fig.height * figScale(); }, // how tall its figure stands (names keep off it)
    setRadius(value) { const next = isleRadius(value, star); if (next !== r) { r = next; apply(); } },
    refigure() { // another figure was chosen: skin, colours, eyes and arm stay
      const next = createFigure(star ? "user" : type, String(id), { hue, style });
      figure.geometry = next.object.geometry;
      fig.height = next.height;
    },
    setColor() {},
    setRim() {},
    setEmphasis(value, c = null) {
      if (value >= 0.5 && emphasis < 0.5 && !stage.reducedMotion) { hopAt = now; }
      emphasis = value;
      ring.visible = value > 0.05;
      const e = c ? (c.isColor ? c : col(c)) : COL.amber;
      ringMat.color.copy(e); ringMat.emissive.copy(e);
      pick = c && value > 0.5 && value < 0.95 ? group : null;
      const at = picks.indexOf(planet);
      if (pick && at < 0) { picks.push(planet); }
      if (!pick && at >= 0) { picks.splice(at, 1); }
      if (!pick) { face = null; }
    },
    setDim(value) { mat.color.copy(base).lerp(dimTo, Math.min(1, value) * 0.7); },
    setNudge() {},
    setFront() {},
    wave() { if (!stage.reducedMotion && waveAt < 0) { waveAt = now; } }, // hovered, or a new memory tied it
    greet(toward) { // clicked and greeting: turn toward the camera (a world position) and wave; nothing with reduced motion
      if (stage.reducedMotion) { return; }
      holder.getWorldPosition(tmpA);
      greetYaw = Math.atan2(toward.x - tmpA.x, toward.z - tmpA.z) - facing;
      greetAt = now;
      waveAt = now;
    },
    face(other) { // turn toward another picked body
      if (!other) { face = null; return; }
      holder.getWorldPosition(tmpA); other.getWorldPosition(tmpB);
      face = face || new THREE.Vector3();
      face.subVectors(tmpB, tmpA); face.y = 0;
    },
    get picked() { return pick; },
    // the island's shape on screen (its grass top seen at the camera's elevation, the figure and
    // the cone below), so bridges next to it stay pickable: a distance, Infinity when outside
    pickAt(screen, x, y, margin) {
      group.getWorldPosition(tmpA);
      const ppu = stage.pxPerUnit(tmpA);
      tmpB.subVectors(stage.camera.position, tmpA).normalize();
      const sinEl = Math.max(0.2, Math.abs(tmpB.y));
      const rx = Math.max(8, r * ppu) + margin;
      const ry = Math.max(6, r * ppu * sinEl) + margin;
      const dx = x - screen.x;
      const dy = y - screen.y;
      const e = Math.hypot(dx / rx, dy / ry);
      if (e <= 1) { return e * rx; }
      const tall = fig.height * figScale() * 1.15 * ppu * Math.sqrt(1 - Math.min(0.9, sinEl * sinEl));
      if (Math.abs(dx) < 0.45 * fig.height * figScale() * ppu + margin && dy < 0 && -dy < tall + margin) { return Math.abs(dx); }
      const cone = r * 1.1 * ppu * Math.sqrt(1 - Math.min(0.9, sinEl * sinEl));
      if (dy > 0 && dy < ry + cone && Math.abs(dx) < rx * (1 - dy / (ry + cone + 1e-3))) { return rx; }
      return Infinity;
    },
    stage,
    dispose() {
      offF(); const at = picks.indexOf(planet); if (at >= 0) { picks.splice(at, 1); }
      mat.dispose(); ringMat.dispose();
      for (const c of contacts) { c.userData.dispose(); }
      for (const p of puffs) { p.material.dispose(); }
    },
  };
  return planet;
}

/* Two or more picks: each picked figure turns to its nearest other pick (once a frame, cheap). */
export function isleFacing(camera) {
  if (picks.length < 2) { return; }
  for (const p of picks) {
    if (p.stage.camera !== camera) { continue; }
    let best = null;
    let bd = Infinity;
    p.picked.getWorldPosition(tmpA);
    for (const q of picks) {
      if (q === p || q.stage.camera !== camera) { continue; }
      const d = q.picked.getWorldPosition(tmpB).distanceToSquared(tmpA);
      if (d < bd) { bd = d; best = q.picked; }
    }
    p.face(best);
  }
}

/* The sky dome (the interface of createDeepSky): a deep sky blue overhead to a pale warm horizon,
   a soft haze below it (the cloud sea fills that), and the sun's glow. camera: whose sky it is (the
   stage's); colors: { top, mid, horizon, low }, another day's. */
const DAY_SKY = Object.freeze({ top: "#2a78d6", mid: "#79bdf0", horizon: "#eaf2f6", low: "#b9d8f3" });
export function createIsleSky(stage, { sun = new THREE.Vector3(-0.5, 0.6, -0.6), camera = stage.camera, colors = DAY_SKY } = {}) {
  const group = new THREE.Group();
  group.name = "isle-sky";
  const mat = new THREE.ShaderMaterial({
    uniforms: {
      uSun: { value: sun.clone().normalize() },
      uTop: { value: col(colors.top) }, uMid: { value: col(colors.mid) }, uHor: { value: col(colors.horizon) },
      uLow: { value: col(colors.low) }, uGlow: { value: col("#fff1c8") },
    },
    vertexShader: "varying vec3 vDir; void main() { vDir = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position.z = gl_Position.w * 0.99999; }",
    fragmentShader: `
      uniform vec3 uSun; uniform vec3 uTop; uniform vec3 uMid; uniform vec3 uHor; uniform vec3 uLow; uniform vec3 uGlow;
      varying vec3 vDir;
      void main() {
        vec3 d = normalize(vDir);
        float h = d.y;
        vec3 c = mix(uHor, uMid, smoothstep(-0.005, 0.035, h));
        c = mix(c, uTop, smoothstep(0.06, 0.42, h));
        c = mix(c, uLow, smoothstep(-0.005, -0.08, h));
        float s = max(dot(d, normalize(uSun)), 0.0);
        c += uGlow * (pow(s, 3.0) * 0.3 + pow(s, 40.0) * 0.55) + vec3(1.0, 0.98, 0.9) * smoothstep(0.9993, 0.9996, s) * 1.2;
        gl_FragColor = vec4(c, 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
    side: THREE.BackSide, depthWrite: false, depthTest: false, toneMapped: true,
  });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(900, 48, 24), mat);
  dome.frustumCulled = false;
  dome.renderOrder = -100;
  group.add(dome);
  const offF = stage.onFrame(() => { dome.position.copy(camera.position); });
  return {
    object: group,
    setVolumetric() {}, setGain() {}, setCloudGain() {}, setLens() {}, setOrientation() {},
    dispose() { offF(); dome.geometry.dispose(); mat.dispose(); },
  };
}

/* Shadows by the quality tier: soft (filtered, a 2048 map) on high, hard (one unfiltered 1024 map)
   on medium, none on low, where a baked contact blob under each figure keeps it standing on its
   ground (createContactBlob; stage.isleShadows says which). A software renderer (no GPU) starts
   the automatic tier at low (isleSoftwareGL, read by the stages). */
export const ISLE_SHADOWS = Object.freeze({
  high: Object.freeze({ mode: "soft", size: 2048 }),
  medium: Object.freeze({ mode: "hard", size: 1024 }),
  low: Object.freeze({ mode: "none", size: 0 }),
});
const SOFTWARE_GL = /swiftshader|llvmpipe|softpipe|software|basic render/i;
export function isleSoftwareGL(renderer) {
  try {
    const gl = renderer.getContext();
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const name = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER) || "");
    return SOFTWARE_GL.test(name);
  } catch (err) {
    return false;
  }
}
export function isSoftwareRendererName(name) { return SOFTWARE_GL.test(String(name || "")); }

/* Contact blobs: a soft dark disc on the ground under a figure (radius 1, lying flat), drawn only
   while no real-time shadow is (stage.isleShadows "none"). A blob is an anchor placed in its
   figure's frame; every blob of a stage is one instance of that stage's single blob layer (one
   draw call), placed from its anchor each frame while shown; a hidden anchor (its island not
   drawn) draws none. */
const CONTACT_GEO = new THREE.CircleGeometry(1, 20).rotateX(-Math.PI / 2);
const CONTACT_MAT = new THREE.ShaderMaterial({
  uniforms: { uColor: { value: col("#2a2015") }, uOpacity: { value: 0.62 } },
  vertexShader: "varying vec2 vUv; varying float vK; void main() { vUv = uv; vK = 1.0;\n#ifdef USE_INSTANCING_COLOR\nvK = instanceColor.r;\n#endif\ngl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0); }",
  fragmentShader: "uniform vec3 uColor; uniform float uOpacity; varying vec2 vUv; varying float vK; void main() { float r = length(vUv - vec2(0.5)) * 2.0; float a = (1.0 - smoothstep(0.45, 1.0, r)) * uOpacity * vK; gl_FragColor = vec4(uColor, a); }",
  transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
});
const CONTACT_CAP = 1024;
const contactLayers = new WeakMap();
const contactTint = new THREE.Color();
function contactLayer(stage) {
  let layer = contactLayers.get(stage);
  if (layer) { return layer; }
  const mesh = new THREE.InstancedMesh(CONTACT_GEO, CONTACT_MAT, CONTACT_CAP);
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  mesh.setColorAt(0, contactTint.setRGB(1, 1, 1));
  mesh.count = 0;
  mesh.frustumCulled = false;
  mesh.renderOrder = 1;
  mesh.visible = false;
  mesh.name = "isle-contacts";
  stage.scene.add(mesh);
  const anchors = new Set();
  const shown = (a) => { for (let o = a; o; o = o.parent) { if (!o.visible) { return false; } if (o === stage.scene) { return true; } } return false; };
  stage.onFrame(() => {
    const on = stage.isleShadows === "none";
    mesh.visible = on && anchors.size > 0;
    if (!mesh.visible) { return; }
    let n = 0;
    for (const a of anchors) {
      if (n >= CONTACT_CAP || !shown(a)) { continue; }
      a.updateWorldMatrix(true, false);
      mesh.setMatrixAt(n, a.matrixWorld);
      mesh.setColorAt(n, contactTint.setRGB(a.userData.opacity, 1, 1));
      n += 1;
    }
    mesh.count = n;
    mesh.instanceMatrix.needsUpdate = true;
    mesh.instanceColor.needsUpdate = true;
  });
  layer = { add(a) { anchors.add(a); }, remove(a) { anchors.delete(a); }, mesh };
  contactLayers.set(stage, layer);
  return layer;
}
// a blob's anchor (add it to the figure's frame; dispose() when the figure goes)
export function createContactBlob(stage, radius = 1, opacity = 1) {
  const anchor = new THREE.Object3D();
  anchor.name = "isle-contact";
  anchor.scale.set(radius, 1, radius * 0.85);
  anchor.userData.opacity = opacity;
  const layer = contactLayer(stage);
  layer.add(anchor);
  anchor.userData.dispose = () => layer.remove(anchor);
  return anchor;
}

/* The lights: a warm sun with shadows over the web's extent, a sky and ground fill, a warm
   rim light from behind; the shadows by the quality tier (ISLE_SHADOWS). */
const FILL = () => new THREE.HemisphereLight(col("#cfe6ff"), col("#f1dfbf"), 1.35);
const SUN = () => new THREE.DirectionalLight(col("#fff0d6"), 2.5);
const RIM = () => new THREE.DirectionalLight(col("#ffd3a0"), 1.1);
/* The same light for the surroundings' own scene, without shadows. */
export function createIsleFill({ sun, rim }) {
  const group = new THREE.Group();
  const key = SUN();
  const back = RIM();
  key.position.copy(sun);
  back.position.copy(rim);
  group.add(FILL(), key, back);
  return group;
}
export function createIsleLights(stage, { sun, rim }) {
  const group = new THREE.Group();
  const hemi = FILL();
  const key = SUN();
  key.castShadow = true;
  key.shadow.bias = -0.0004;
  key.shadow.normalBias = 0.03;
  key.shadow.camera.layers.enableAll();
  const back = RIM();
  group.add(hemi, key, key.target, back, back.target);
  const dir = sun.clone().normalize();
  const rimDir = rim.clone().normalize();
  let span = 20;
  const center = new THREE.Vector3();
  const turn = new THREE.Quaternion();
  const way = new THREE.Vector3();
  function place() {
    hemi.position.set(0, 1, 0).applyQuaternion(turn);
    key.target.position.copy(center);
    key.position.copy(center).addScaledVector(way.copy(dir).applyQuaternion(turn), span * 2.2);
    back.target.position.copy(center);
    back.position.copy(center).addScaledVector(way.copy(rimDir).applyQuaternion(turn), span * 2);
    const cam = key.shadow.camera;
    cam.left = -span; cam.right = span; cam.top = span; cam.bottom = -span;
    cam.near = 0.5; cam.far = span * 5;
    cam.updateProjectionMatrix();
  }
  place();
  let shadowType = null;
  const offQ = stage.onQuality((tier) => {
    const s = ISLE_SHADOWS[tier.name] || ISLE_SHADOWS.high;
    const renderer = stage.renderer;
    key.castShadow = s.mode !== "none";
    stage.isleShadows = s.mode; // (the contact blobs show while it is "none")
    const type = s.mode === "hard" ? THREE.BasicShadowMap : THREE.PCFShadowMap;
    if (renderer && renderer.shadowMap.type !== type) {
      renderer.shadowMap.type = type;
      if (shadowType !== null) { stage.scene.traverse((o) => { if (o.material) { for (const m of [].concat(o.material)) { m.needsUpdate = true; } } }); } // (their shaders sample the map anew)
    }
    shadowType = type;
    if (s.size && key.shadow.mapSize.x !== s.size) {
      key.shadow.mapSize.set(s.size, s.size);
      if (key.shadow.map) { key.shadow.map.dispose(); key.shadow.map = null; }
    }
    if (renderer) { renderer.shadowMap.needsUpdate = true; }
  });
  return {
    object: group,
    // the shadows' extent, s about c; q: how far the whole day is turned (the Memory universe's figures stay upright on the screen)
    frame(c, s, q = null) {
      if (center.distanceToSquared(c) <= 0.01 && Math.abs(s - span) <= 0.05 && (!q || turn.angleTo(q) < 0.005)) { return; }
      center.copy(c); span = s; if (q) { turn.copy(q); } place();
    },
    dispose() { offQ(); },
  };
}

/* Bridges ------------------------------------------------------------------------------------
   The same interface as the kits' filament field (setBond, setCount, commit, pick, pickedPoint,
   setHighlight, midpointOf, object). The memories of one anchor set with two ends are the planks
   of ONE bridge from rim to rim. Its kind, rope, timber or a stone arch with a timber deck, is
   fixed by who it joins (bridgeKind: a stable hash of their ids); its growth (growthOf: from 0 for
   one memory to 1 for GROWN or more, eased as memories come and go) says at a glance how much they
   share, the same for every kind (LEAST, MOST: the width over all its parts; posts, rails and parapets
   stand inside it): a narrow light walk with air between its boards for a memory or two, then a wider,
   closer deck, rails, more posts or stones and lanterns, each part growing in, never appearing at once. Planks run in time
   order from the end on the left of the screen (the upper end when the bridge stands nearly
   upright), re-laid when a turn of the camera swaps the ends; when a bridge is too short for one
   plank per memory, one plank holds a calendar bucket (the finest of day, week, month and year
   that fits), drawn as a stack of one to three boards. The heaviest carry a count plate.
   Sets with three or more members have a small floating plaza near them whose tiles are the memories,
   bucketed the same way and laid in rows from the screen's top left (again after a camera turn). At
   rest a few stepping stones lead off it toward each member; its whole walkways are laid only while
   the plaza or one of its memories is pointed at or picked, or one of its members that has only a
   FEW plazas; a member with more shows its own walkway to each (web.js).

   A bridge is one straight line seen from above, from the rim of one island to the rim of the other:
   never bent sideways. The plan (isles-layout.js) stands the islands so that this line passes no third
   island, and gives each bridge its curve in height, always the same way for a kind (rope hangs,
   timber is level, stone rises a little), so that where two must cross one passes clearly over the other. */
const UP = new THREE.Vector3(0, 1, 0);
const BOX = new THREE.BoxGeometry(1, 1, 1);
const ROPE = new THREE.CylinderGeometry(1, 1, 1, 5, 1);
const LANTERN = new THREE.OctahedronGeometry(1, 0);
const PLAZA = new THREE.CylinderGeometry(1, 1.06, 1, 10, 1);
const ROCK = new THREE.ConeGeometry(1, 1, 7, 1).rotateX(Math.PI);
const MIN_PITCH = 0.085; // world units per plank at the least
const PLAZA_TILES = 49; // tiles on a plaza at the most (a 7 x 7 grid)
const BUILD_GAP = 3; // frames between layings of the bridges while the islands glide
const TURN_BUDGET = 8; // bridges (a plaza counts two) laid again per check while the camera turns
const UNITS = ["day", "week", "month", "year", "run"];
const KINDS = ["rope", "timber", "stone"]; // rec.kind: an index into this
const GROWN = 64; // memories shared by a full-grown bridge or plaza
const GROW_RATE = 5; // growth eased by this share a second while memories come and go
const LEAST = 0.2; // a bridge's width over all, whatever its kind: for one memory ...
const MOST = 1.0; // ... and full-grown: three times the memories, half as wide again

/* The kind of bridge two subjects share: fixed by their ids alone, in any order, so the same at every
   shown time, after a reload and after new memories. */
export function bridgeKind(ids) { return hash32([...ids].map(String).sort().join("\n"), 53) % KINDS.length; }
/* A bridge's growth from the number of memories on it: 0 for one, 1 for GROWN or more. */
export function growthOf(n) { return Math.min(1, Math.log2(Math.max(1, n)) / Math.log2(GROWN)); }
const widthOf = (grow) => LEAST * (MOST / LEAST) ** grow;
const plazaR = (grow) => 0.36 + 0.36 * grow; // its tiles stay inside: one to a hundred or more memories
/* The room a bridge or a plaza of n memories takes (the plan keeps it free). */
export function bridgeWidth(n) { return widthOf(growthOf(n)); }
export function plazaRadius(n) { return plazaR(growthOf(n)); }
// how far a part that comes in at growth `at` has grown in by growth g (0 to 1)
const grownIn = (g, at) => Math.max(0, Math.min(1, (g - at) / 0.12));

export function createIsleBridges(stage, capacity = 4096) {
  const group = new THREE.Group();
  group.name = "isle-bridges";
  const std = (opts = {}) => new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.85, metalness: 0, ...opts });
  function inst(geo, material, max, shadow = true) {
    const m = new THREE.InstancedMesh(geo, material, max);
    m.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    m.setColorAt(0, COL.wood0);
    m.instanceColor.setUsage(THREE.DynamicDrawUsage);
    m.count = 0;
    m.castShadow = shadow;
    m.receiveShadow = true;
    m.frustumCulled = false;
    group.add(m);
    return { mesh: m, n: 0, max };
  }
  // bridges receive the sun's shadows but cast none (the shadow pass stays as cheap as the islands)
  const planks = inst(BOX, std(), capacity * 3 + 2048, false);
  const glow = inst(BOX, new THREE.MeshBasicMaterial(), capacity + 64, false); // the user's own words: warm, unlit
  const wood = inst(BOX, std(), 24000, false);
  const ropes = inst(ROPE, std({ roughness: 0.95 }), 24000, false);
  const stones = inst(BOX, std({ roughness: 0.95 }), 16000, false);
  const lamps = inst(LANTERN, new THREE.MeshBasicMaterial(), 4000, false);
  const plazas = inst(PLAZA, std({ roughness: 0.95 }), 8192, false); // (no shadows from the bridges' parts: they are laid again as the camera turns, and each laying would redraw the shadow map)
  const rocks = inst(ROCK, std(), 512, false);
  const all = [planks, glow, wood, ropes, stones, lamps, plazas, rocks];
  // a soft warm halo round every lantern (additive points, no depth write)
  const HALOS = 4000;
  const haloPos = new Float32Array(HALOS * 3);
  const haloSize = new Float32Array(HALOS);
  const haloGeo = new THREE.BufferGeometry();
  haloGeo.setAttribute("position", new THREE.BufferAttribute(haloPos, 3).setUsage(THREE.DynamicDrawUsage));
  haloGeo.setAttribute("aSize", new THREE.BufferAttribute(haloSize, 1).setUsage(THREE.DynamicDrawUsage));
  const haloMat = new THREE.ShaderMaterial({
    uniforms: { uScale: { value: 400 }, uColor: { value: col("#ffcf7a") } },
    vertexShader: "uniform float uScale; attribute float aSize; void main() { vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_Position = projectionMatrix * mv; gl_PointSize = min(aSize * uScale / max(-mv.z, 0.1), 96.0); }",
    fragmentShader: "uniform vec3 uColor; void main() { float d = length(gl_PointCoord - vec2(0.5)) * 2.0; float a = pow(max(0.0, 1.0 - d), 2.2) * 0.6; gl_FragColor = vec4(uColor * a, a); }",
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const halos = new THREE.Points(haloGeo, haloMat);
  halos.frustumCulled = false;
  halos.renderOrder = 3;
  group.add(halos);
  let haloN = 0;
  function halo(center, size) {
    if (haloN >= HALOS) { return; }
    haloPos[haloN * 3] = center.x; haloPos[haloN * 3 + 1] = center.y; haloPos[haloN * 3 + 2] = center.z;
    haloSize[haloN] = size;
    haloN++;
  }

  const bonds = new Array(capacity);
  let count = 0;
  const recs = new Map(); // set key -> bridge or plaza
  let stamp = 0;
  // picking: one entry per drawn plank or tile (a slot: one memory or a calendar bucket): its
  // newest memory's bond index, its slot's members, its centre and its half extents along and across
  const ENTRIES = capacity * 2;
  const pickBond = new Int32Array(ENTRIES);
  const pickPos = new Float32Array(ENTRIES * 3);
  const pickAlong = new Float32Array(ENTRIES * 3);
  const pickAcross = new Float32Array(ENTRIES * 3);
  const pickHalf = new Float32Array(ENTRIES);
  const pickInst = new Int32Array(ENTRIES); // the plank's instance (in planks or glow: glow as -1 - index)
  const pickLo = new Int32Array(ENTRIES);
  const pickHi = new Int32Array(ENTRIES);
  const pickRec = new Array(ENTRIES).fill(null);
  let pickN = 0;
  const entryOf = new Int32Array(capacity).fill(-1);
  let crowded = false; // a crowded store: its many plazas lie without their stepping stones at rest
  const focus = new Set(); // the places of the islands pointed at or picked
  let hoverRec = null;
  let hoverAt = 0;

  const m4 = new THREE.Matrix4();
  const v = new THREE.Vector3();
  const tA = new THREE.Vector3();
  const tB = new THREE.Vector3();
  const tT = new THREE.Vector3();
  const tS = new THREE.Vector3();
  const tU = new THREE.Vector3();
  const tc = new THREE.Color();
  const scr = {};
  const scr2 = {};
  const scr3 = {};

  function put(target, center, along, up, side, sx, sy, sz, color) {
    if (target.n >= target.max) { return -1; }
    m4.makeBasis(along, up, side);
    m4.scale(v.set(sx, sy, sz));
    m4.setPosition(center);
    target.mesh.setMatrixAt(target.n, m4);
    target.mesh.setColorAt(target.n, color);
    return target.n++;
  }
  // a segment of rope or beam between two points
  const segD = new THREE.Vector3();
  const segM = new THREE.Vector3();
  const segQ = new THREE.Quaternion();
  function seg(target, a, b, thick, color) {
    if (target.n >= target.max) { return; }
    segD.subVectors(b, a);
    const len = segD.length();
    if (len < 1e-4) { return; }
    segQ.setFromUnitVectors(UP, segD.multiplyScalar(1 / len));
    segM.addVectors(a, b).multiplyScalar(0.5);
    m4.compose(segM, segQ, v.set(thick, len, thick));
    target.mesh.setMatrixAt(target.n, m4);
    target.mesh.setColorAt(target.n, color);
    target.n++;
  }
  function blob(target, center, s, color, sy = s) {
    if (target.n >= target.max) { return -1; }
    if (target === lamps && color !== COL.dim) { halo(center, s * 9); }
    m4.makeScale(s, sy, s);
    m4.setPosition(center);
    target.mesh.setMatrixAt(target.n, m4);
    target.mesh.setColorAt(target.n, color);
    return target.n++;
  }

  function wood3(key) { const k = key % 3; return k === 0 ? COL.wood0 : k === 1 ? COL.wood1 : COL.wood2; }
  // a memory's plank colour by its state (selected, hovered, own words, past, possibly outdated, dimmed)
  function plankColor(b, slotKey, lit, out) {
    if (b.highlight === 2) { return out.copy(COL.gold); }
    if (b.status === "past") { out.copy(slotKey % 2 ? COL.past : COL.pastMoss); } else if (b.status === "possibly_outdated") { out.copy(COL.cracked); } else { out.copy(wood3(slotKey)); }
    if (b.highlight === 1 || lit) { out.lerp(COL.lit, 0.75); }
    if (b.dim) { out.lerp(COL.dim, 0.6); }
    return out;
  }

  // The deck of a bridge: straight from rim to rim, hanging (rope), level (timber) or rising a little
  // (stone) by rec.sag
  function deckAt(rec, t, out) {
    out.lerpVectors(rec.pa, rec.pb, t);
    out.y -= rec.sag * 4 * t * (1 - t);
    return out;
  }
  function tangentAt(rec, t, out) {
    out.subVectors(rec.pb, rec.pa);
    out.y -= rec.sag * 4 * (1 - 2 * t);
    return out.normalize();
  }
  function frameAt(rec, t) { // tT along, tS across (horizontal), tU up (tS is square to tT: no third normalize)
    tangentAt(rec, t, tT);
    const h = Math.hypot(tT.x, tT.z) || 1;
    tS.set(-tT.z / h, 0, tT.x / h);
    tU.crossVectors(tS, tT);
  }

  function screenFlip(rec) {
    stage.project(rec.pa, scr);
    stage.project(rec.pb, scr2);
    const dx = scr2.x - scr.x;
    const dy = scr2.y - scr.y;
    return Math.abs(dx) > Math.abs(dy) * 0.3 ? dx < 0 : dy < 0;
  }

  // Calendar buckets for a bridge too short for one plank per memory (or a plaza with more
  // memories than tiles): the finest of day, week, month and year whose buckets fit (the time
  // bar's units), else consecutive runs by count; a bucket of several memories is a stack of
  // boards. bStart[s] is the first member of slot s; the unit used goes to rec.unit.
  const bStart = new Int32Array(capacity + 1);
  const DAY_MS = 86400000;
  function unitKey(at, unit) {
    const day = Math.floor(at / DAY_MS);
    if (unit === 0) { return day; }
    if (unit === 1) { return Math.floor((day + 3) / 7); } // weeks from a Monday
    const d = new Date(at); // months and years: the calendar's own lengths
    return unit === 2 ? d.getUTCFullYear() * 12 + d.getUTCMonth() : d.getUTCFullYear();
  }
  function bucketize(rec, room) {
    const m = rec.members;
    const n = m.length;
    rec.unit = -1;
    if (n <= room) { for (let i = 0; i <= n; i++) { bStart[i] = i; } return n; }
    for (let unit = 0; unit < 4; unit++) {
      let count = 1;
      let prev = unitKey(bonds[m[0]].at, unit);
      for (let i = 1; i < n && count <= room; i++) { const k = unitKey(bonds[m[i]].at, unit); if (k !== prev) { count++; prev = k; } }
      if (count > room) { continue; }
      let s = 0;
      bStart[0] = 0;
      prev = unitKey(bonds[m[0]].at, unit);
      for (let i = 1; i < n; i++) { const k = unitKey(bonds[m[i]].at, unit); if (k !== prev) { bStart[++s] = i; prev = k; } }
      bStart[++s] = n;
      rec.unit = unit;
      return s;
    }
    const g = Math.ceil(n / room);
    let s = 0;
    for (let i = 0; i < n; i += g) { bStart[s++] = i; }
    bStart[s] = n;
    rec.unit = 4;
    return s;
  }
  // one pick entry: a slot's newest memory, its members, its centre and half extents
  function entry(rec, lo, hi, first, center, along, alongHalf, across, acrossHalf) {
    if (pickN >= ENTRIES) { return; }
    const e = pickN++;
    const newest = rec.members[hi - 1];
    pickBond[e] = newest;
    pickPos[e * 3] = center.x; pickPos[e * 3 + 1] = center.y; pickPos[e * 3 + 2] = center.z;
    pickAlong[e * 3] = along.x * alongHalf; pickAlong[e * 3 + 1] = along.y * alongHalf; pickAlong[e * 3 + 2] = along.z * alongHalf;
    pickAcross[e * 3] = across.x * acrossHalf; pickAcross[e * 3 + 1] = across.y * acrossHalf; pickAcross[e * 3 + 2] = across.z * acrossHalf;
    pickHalf[e] = Math.max(alongHalf, acrossHalf);
    pickInst[e] = first;
    pickLo[e] = lo; pickHi[e] = hi; pickRec[e] = rec;
    for (let k = lo; k < hi; k++) { entryOf[rec.members[k]] = e; }
  }
  const bb = { highlight: 0, status: "current", dim: false };
  function lay(rec) {
    const L = rec.pa.distanceTo(rec.pb);
    const kind = rec.kind;
    const g = rec.grow;
    const W = rec.width;
    const flip = rec.flip;
    // the deck: planks (memories) between the posts
    const t0 = 0.05;
    const t1 = 0.95;
    const room = Math.max(1, Math.floor((L * (t1 - t0)) / MIN_PITCH));
    const slots = bucketize(rec, room);
    const step = (t1 - t0) / slots;
    const thick = (kind === 0 ? 0.035 : 0.04) + 0.015 * g;
    const closed = Math.min(1, g / 0.6); // the boards nearly touch from about a dozen memories on
    const fill = (kind === 2 ? 0.74 : 0.6) + (kind === 2 ? 0.2 : 0.34) * closed;
    const wallW = Math.min(0.08, 0.16 * W); // stone: its parapet, beside the boards
    const deckW = kind === 2 ? W - 2 * wallW : W;
    rec.first = pickN;
    for (let s = 0; s < slots; s++) {
      const u = t0 + (s + 0.5) * step;
      const t = flip ? 1 - u : u;
      deckAt(rec, t, tA);
      frameAt(rec, t);
      const lo = bStart[s];
      const hi = bStart[s + 1];
      const newest = rec.members[hi - 1];
      const b = bonds[newest];
      let hl = 0;
      for (let k = lo; k < hi; k++) { hl = Math.max(hl, bonds[rec.members[k]].highlight); }
      const layers = Math.min(3, hi - lo);
      bb.highlight = hl; bb.status = b.status; bb.dim = b.dim;
      const lit = rec === hoverRec && litAt(rec, s, slots);
      plankColor(bb, b.tone, lit, tc);
      // hovered: lifted; new while time plays: laid with a short drop from above
      const age = stage.uniforms.uTime.value - b.birth;
      const lift = (hl === 1 ? 0.06 : 0) + (age >= 0 && age < 0.8 ? (1 - age / 0.8) * (1 - age / 0.8) * 0.7 : 0);
      const len = step * L * fill;
      let first = -1;
      for (let y = 0; y < layers; y++) {
        tB.copy(tA).addScaledVector(tU, thick * 0.5 + lift + y * thick * 1.02);
        const wy = deckW * (1 - y * 0.12);
        const cracked = b.status === "possibly_outdated" && hl !== 2;
        let at;
        if (b.own && hl !== 2) {
          at = put(glow, tB, tT, tU, tS, len, thick, wy, tc.copy(b.dim ? COL.dim : hl === 1 ? COL.lit : COL.amber));
          if (at >= 0) { at = -1 - at; }
        } else if (cracked) {
          tB.addScaledVector(tS, wy * 0.26);
          at = put(planks, tB, tT, tU, tS, len, thick, wy * 0.46, tc);
          tB.addScaledVector(tS, -wy * 0.53).addScaledVector(tU, -thick * 0.25);
          put(planks, tB, tT, tU, tS, len * 0.9, thick, wy * 0.44, tc.multiplyScalar(0.85));
        } else {
          at = put(planks, tB, tT, tU, tS, len, thick, wy, tc);
        }
        if (y === 0) { first = at; }
      }
      if (!relaying && age >= 0 && age < 0.6) { blob(lamps, tB.copy(tA).addScaledVector(tU, 0.12), 0.09 * (1 - age / 0.6), COL.lit); } // a small spark as it lands
      // the pick area: the whole slot (no gaps between planks), the deck's width, its top
      tB.copy(tA).addScaledVector(tU, thick * Math.min(3, hi - lo));
      entry(rec, lo, hi, first, tB, tT, step * L * 0.5, tS, W * 0.5);
    }
    rec.last = pickN;
    rec.slots = slots;
    // the build (scratch vectors and colours only: no allocation while laying)
    const segN = Math.max(3, Math.min(10, Math.round(L / 0.6)));
    const dim = rec.dim;
    const wc = cW.copy(COL.woodDark);
    if (dim) { wc.lerp(COL.dim, 0.6); }
    const lc = dim ? COL.dim : COL.lantern;
    // lanterns on a pair of posts, grown in by k
    const lanterns = (a, b, up, k) => {
      blob(lamps, tB.copy(a).addScaledVector(UP, up), 0.045 * k, lc, 0.07 * k);
      blob(lamps, tB.copy(b).addScaledVector(UP, up), 0.045 * k, lc, 0.07 * k);
    };
    if (kind === 0) { // rope: a post pair at each end, two sagging rope rails with hangers; then closer hangers, a lower rope, lanterns at the ends and at the middle
      const ropeC = cR.copy(COL.rope);
      if (dim) { ropeC.lerp(COL.dim, 0.6); }
      const post = 0.035 + 0.04 * g;
      const half = (W - post) / 2;
      const lampK = grownIn(g, 0.5);
      for (let e = 0; e < 2; e++) {
        const t = e ? 0.98 : 0.02;
        deckAt(rec, t, tA); frameAt(rec, t);
        for (let sd = -1; sd <= 1; sd += 2) {
          tB.copy(tA).addScaledVector(tS, sd * half).addScaledVector(UP, 0.16);
          put(wood, tB, tT, UP, tS, post, 0.36, post, wc);
        }
        if (lampK > 0) { lanterns(q0.copy(tA).addScaledVector(tS, -half), q1.copy(tA).addScaledVector(tS, half), 0.4, lampK); }
      }
      const closer = grownIn(g, 0.3); // hangers between the hangers
      const lower = grownIn(g, 0.6); // a second rope half way down
      for (let sd = -1; sd <= 1; sd += 2) {
        for (let k = 0; k <= segN; k++) {
          const t = 0.02 + (0.96 * k) / segN;
          deckAt(rec, t, tA); frameAt(rec, t);
          q1.copy(tA).addScaledVector(tS, sd * half);
          q0.copy(q1).addScaledVector(UP, 0.3 - 0.06 * 4 * t * (1 - t));
          q2.lerpVectors(q1, q0, 0.5);
          if (k > 0) { seg(ropes, p0, q0, 0.011 + 0.01 * g, ropeC); }
          if (k > 0 && lower > 0) { seg(ropes, p1, q2, 0.012 * lower, ropeC); }
          if (k > 0 && k < segN && (k % 2 === 0 || closer > 0)) { seg(ropes, q1, q0, 0.007 * (k % 2 ? closer : 1), ropeC); }
          p0.copy(q0); p1.copy(q2);
        }
      }
      const mid = grownIn(g, 0.8);
      if (mid > 0 && L > 3) {
        deckAt(rec, 0.5, tA); frameAt(rec, 0.5);
        lanterns(q0.copy(tA).addScaledVector(tS, -half), q1.copy(tA).addScaledVector(tS, half), 0.28, mid);
      }
    } else if (kind === 1) { // timber: stringers; then handrails and posts, posts between the posts, lanterns at the ends, at the middle, and a middle rail
      const railed = grownIn(g, 0.15);
      const between = grownIn(g, 0.3);
      const lampK = grownIn(g, 0.45);
      const midLamp = grownIn(g, 0.65);
      const rail = grownIn(g, 0.8);
      const beam = 0.045 + 0.025 * g;
      const hand = 0.026 + 0.018 * g;
      const midK = Math.round(segN / 2);
      const half = (W - beam) / 2;
      for (let k = 0; k <= segN; k++) {
        const t = 0.02 + (0.96 * k) / segN;
        deckAt(rec, t, tA); frameAt(rec, t);
        q0.copy(tA).addScaledVector(tS, -half).addScaledVector(tU, -0.03);
        q1.copy(tA).addScaledVector(tS, half).addScaledVector(tU, -0.03);
        q2.copy(q0).addScaledVector(UP, 0.3 * railed);
        q3.copy(q1).addScaledVector(UP, 0.3 * railed);
        if (k > 0) {
          seg(wood, p0, q0, beam, wc); seg(wood, p1, q1, beam, wc);
          if (railed > 0) { seg(wood, p2, q2, hand * railed, wc); seg(wood, p3, q3, hand * railed, wc); }
          if (rail > 0) { seg(wood, r0.lerpVectors(p0, p2, 0.55), r1.lerpVectors(q0, q2, 0.55), 0.022 * rail, wc); seg(wood, r0.lerpVectors(p1, p3, 0.55), r1.lerpVectors(q1, q3, 0.55), 0.022 * rail, wc); }
        }
        const own = railed <= 0 ? 0 : k % 2 === 0 || k === segN ? railed : between; // a post between two posts rises to the rail
        if (own > 0) {
          const th = (0.036 + 0.014 * g) * (0.5 + 0.5 * own);
          seg(wood, q0, tB.copy(q0).addScaledVector(UP, 0.34 * own), th, wc); seg(wood, q1, tB.copy(q1).addScaledVector(UP, 0.34 * own), th, wc);
        }
        const lit = k === 0 || k === segN ? lampK : k === midK && L > 3 ? midLamp : 0;
        if (lit > 0) { lanterns(q2, q3, 0.1, lit); }
        p0.copy(q0); p1.copy(q1); p2.copy(q2); p3.copy(q3);
      }
    } else { // stone arch: deep at the ends, thin at the crown, a parapet, moss on old stones; then a deeper arch, a higher parapet, capstones on it, and lanterns on its pillars
      const deepEnd = Math.min(0.75, 0.2 + 0.07 * L) * g * Math.sqrt(g); // (a thin slab for a few memories)
      const wall = 0.03 + 0.09 * g;
      const half = (W - wallW) / 2;
      const caps = grownIn(g, 0.65);
      const lampK = grownIn(g, 0.4);
      const key = String(rec.who);
      for (let k = 0; k < segN; k++) {
        const ta = k / segN;
        const tb = (k + 1) / segN;
        const tm = (ta + tb) / 2;
        deckAt(rec, tm, tA); frameAt(rec, tm);
        const x = 2 * tm - 1;
        const depth = 0.05 + 0.09 * g + deepEnd * x * x * x * x * 1.3 + deepEnd * 0.12 * x * x;
        const sc = cS.copy(hash32(key, k) % 3 === 0 ? COL.stone1 : k % 2 ? COL.stone0 : COL.stone2);
        if (hash32(key, k + 40) % 4 === 0) { sc.lerp(COL.moss, 0.55); }
        if (dim) { sc.lerp(COL.dim, 0.6); }
        tB.copy(tA).addScaledVector(tU, -0.02 - depth * 0.5);
        const segLen = L * (tb - ta) * 1.02;
        put(stones, tB, tT, tU, tS, segLen * 0.97, depth, W, sc);
        for (let sd = -1; sd <= 1; sd += 2) {
          tB.copy(tA).addScaledVector(tS, sd * half).addScaledVector(tU, wall * 0.5 - 0.005);
          put(stones, tB, tT, tU, tS, segLen * 0.9, wall, wallW, sc);
          if (caps > 0 && k > 0 && k < segN - 1) { tB.addScaledVector(tU, wall * 0.5 + 0.03 * caps); put(stones, tB, tT, tU, tS, 0.12 * caps, 0.07 * caps, 0.11 * caps, sc); }
        }
      }
      const stood = grownIn(g, 0.4); // the pillars at its ends
      const pillar = (0.2 + 0.1 * g) * stood;
      for (let e = 0; e < 2 && stood > 0; e++) {
        const t = e ? 0.97 : 0.03;
        deckAt(rec, t, tA); frameAt(rec, t);
        for (let sd = -1; sd <= 1; sd += 2) {
          tB.copy(tA).addScaledVector(tS, sd * (W / 2 - 0.055)).addScaledVector(UP, pillar * 0.5 + 0.12 * stood);
          put(stones, tB, tT, UP, tS, 0.11 * stood, pillar, 0.11 * stood, COL.stone1);
          if (lampK > 0) { blob(lamps, tB.addScaledVector(UP, pillar * 0.5 + 0.06), 0.05 * lampK, lc, 0.08 * lampK); }
        }
      }
    }
  }
  const p0 = new THREE.Vector3(); const p1 = new THREE.Vector3(); const p2 = new THREE.Vector3(); const p3 = new THREE.Vector3();
  const r0 = new THREE.Vector3(); const r1 = new THREE.Vector3();
  const q0 = new THREE.Vector3(); const q1 = new THREE.Vector3(); const q2 = new THREE.Vector3(); const q3 = new THREE.Vector3();
  const cW = new THREE.Color(); const cR = new THREE.Color(); const cS = new THREE.Color();

  // a plaza: a small round stone platform on a rock, the memories as tiles, stepping stones toward
  // its members, or whole walkways and a lamp while it is open (rec.open); it grows with its memories (rec.grow)
  function layPlaza(rec) {
    const g = rec.grow;
    const slots = bucketize(rec, PLAZA_TILES);
    const R = plazaR(g);
    const J = rec.j;
    const sc = rec.dim ? cS.copy(COL.stone0).lerp(COL.dim, 0.6) : COL.stone0;
    blob(plazas, tA.copy(J).addScaledVector(UP, -0.07), R, sc, 0.14);
    blob(rocks, tA.copy(J).addScaledVector(UP, -0.14 - R * 0.6), R * 0.95, rec.dim ? COL.dim : COL.earth, R * 1.2);
    // tiles in a square grid, row by row from the screen's top left in time order
    const cols = Math.ceil(Math.sqrt(slots));
    const rows = Math.ceil(slots / cols);
    const cell = (R * 1.3) / Math.max(cols, rows);
    const right = rec.right;
    const fwd = rec.fwd;
    rec.first = pickN;
    for (let s = 0; s < slots; s++) {
      const c = s % cols;
      const r = Math.floor(s / cols);
      const lo = bStart[s];
      const hi = bStart[s + 1];
      const newest = rec.members[hi - 1];
      const b = bonds[newest];
      let hl = 0;
      for (let k = lo; k < hi; k++) { hl = Math.max(hl, bonds[rec.members[k]].highlight); }
      const lit = rec === hoverRec && litAt(rec, s, slots);
      bb.highlight = hl; bb.status = b.status; bb.dim = b.dim;
      plankColor(bb, b.tone, lit, tc);
      tA.copy(J).addScaledVector(right, (c - (cols - 1) / 2) * cell).addScaledVector(fwd, ((rows - 1) / 2 - r) * cell).addScaledVector(UP, 0.015 + (hl === 1 ? 0.05 : 0));
      const layers = Math.min(3, hi - lo);
      let first = -1;
      const cracked = b.status === "possibly_outdated" && hl !== 2;
      for (let y = 0; y < layers; y++) {
        tB.copy(tA).addScaledVector(UP, y * 0.045);
        let at;
        if (b.own && hl !== 2) {
          at = put(glow, tB, right, UP, fwd, cell * 0.86, 0.04, cell * 0.86, tc.copy(b.dim ? COL.dim : hl === 1 ? COL.lit : COL.amber));
          if (at >= 0) { at = -1 - at; }
        } else if (cracked) { // a tile split in two halves, one a little sunk
          tB.addScaledVector(fwd, cell * 0.22);
          at = put(planks, tB, right, UP, fwd, cell * 0.86, 0.04, cell * 0.4, tc);
          tB.addScaledVector(fwd, -cell * 0.45).addScaledVector(UP, -0.012);
          put(planks, tB, right, UP, fwd, cell * 0.8, 0.04, cell * 0.38, tc.multiplyScalar(0.85));
        } else {
          at = put(planks, tB, right, UP, fwd, cell * 0.86, 0.04, cell * 0.86, tc);
        }
        if (y === 0) { first = at; }
      }
      tB.copy(tA).addScaledVector(UP, 0.045 * layers);
      entry(rec, lo, hi, first, tB, right, cell * 0.5, fwd, cell * 0.5);
    }
    rec.last = pickN;
    rec.slots = slots;
    if (rec.open) { // the lamp at the plaza's back edge
      tA.copy(J).addScaledVector(fwd, R * 0.82).addScaledVector(right, R * 0.5);
      seg(wood, tA, tB.copy(tA).addScaledVector(UP, 0.55), 0.04, COL.woodDark);
      blob(lamps, tB.addScaledVector(UP, 0.06), 0.06, rec.dim ? COL.dim : COL.lantern, 0.09);
    }
    // straight toward each member: a few small stones, or the whole walk to its rim (plain planks, no memories)
    for (const end of rec.ends) {
      v.subVectors(end.p, J); v.y = 0;
      const d = v.length();
      if (d < 1e-3) { continue; }
      tT.copy(v).multiplyScalar(1 / d);
      if (rec.open !== "all" && !(rec.open && focus.has(end.p))) {
        const room = d - R - end.r;
        for (let i = 0; !crowded && i < 3 && 0.24 + i * 0.3 < room; i++) {
          blob(plazas, tA.copy(J).addScaledVector(tT, R + 0.24 + i * 0.3).addScaledVector(UP, -0.07), 0.1 - i * 0.018, sc, 0.07);
        }
        continue;
      }
      walk.pa.copy(J).addScaledVector(tT, R * 0.95);
      walk.pb.copy(end.p).addScaledVector(tT, -Math.min(end.r * 0.95, d * 0.45));
      const L = walk.pa.distanceTo(walk.pb);
      const k = Math.max(2, Math.floor(L / 0.2));
      const wc = rec.dim ? cW.copy(COL.wood1).lerp(COL.dim, 0.6) : COL.wood2;
      for (let i = 0; i < k; i++) {
        const t = (i + 0.5) / k;
        deckAt(walk, t, tA); frameAt(walk, t);
        put(planks, tA, tT, tU, tS, (L / k) * 0.6, 0.03, 0.24, wc);
      }
    }
  }
  const walk = { pa: new THREE.Vector3(), pb: new THREE.Vector3(), sag: 0 };

  // the hovered bridge's timeline: its planks light one after another from the oldest
  function litAt(rec, s, slots) {
    const t = (stage.uniforms.uTime.value - hoverAt) * Math.max(6, slots / 2.2);
    const head = t % (slots + 6);
    return s <= head && s > head - 3;
  }

  // the few heaviest bridges (and the hovered one) carry a small plate with their memory count
  const plateList = [];
  function pickPlates() {
    plateList.length = 0;
    for (const rec of recs.values()) { if (!rec.plaza && rec.members.length > 1) { plateList.push(rec); } }
    plateList.sort((a, b) => b.members.length - a.members.length);
    if (plateList.length > 3) { plateList.length = 3; }
    if (hoverRec && !hoverRec.plaza && hoverRec.members.length && !plateList.includes(hoverRec)) { plateList.push(hoverRec); }
    for (const rec of plateList) { deckAt(rec, 0.5, rec.mid); rec.mid.y += 0.45; }
  }

  // the rim points of a bridge: on the straight line between its two islands, at each one's grass rim
  // (short of half the gap)
  function anchorPoints(rec) {
    const a = rec.ca;
    const c = rec.cb;
    const dx = c.x - a.x;
    const dz = c.z - a.z;
    const d = Math.max(1e-3, Math.hypot(dx, dz));
    const ra = Math.min(rec.ra * 0.95, d * 0.45) / d;
    const rb = Math.min(rec.rb * 0.95, d * 0.45) / d;
    rec.pa.set(a.x + dx * ra, a.y - 0.01, a.z + dz * ra);
    rec.pb.set(c.x - dx * rb, c.y - 0.01, c.z - dz * rb);
    rec.sag = rec.curve * Math.hypot(rec.pb.x - rec.pa.x, rec.pb.z - rec.pa.z);
  }

  let grownAt = 0; // the clock when the growth was last eased (rebuild)
  let growing = false; // some bridge or plaza has not reached its growth yet
  const camRight = new THREE.Vector3();
  const camFwd = new THREE.Vector3();
  function cameraAxes() {
    camRight.setFromMatrixColumn(stage.camera.matrixWorld, 0);
    camRight.y = 0;
    if (camRight.lengthSq() < 1e-6) { camRight.set(1, 0, 0); }
    camRight.normalize();
    camFwd.crossVectors(UP, camRight).normalize(); // away from the camera: up the screen
  }
  const byAt = (a, b) => bonds[a].at - bonds[b].at || a - b;
  function rebuild() {
    stamp++;
    haloN = 0;
    for (const t of all) { t.n = 0; }
    pickN = 0;
    entryOf.fill(-1);
    // group the memories by set
    for (const rec of recs.values()) { rec.members.length = 0; rec.ends.length = 0; }
    for (let i = 0; i < count; i++) {
      const b = bonds[i];
      if (!b || !b.used) { continue; }
      let rec = recs.get(b.key);
      if (!rec) {
        const ids = b.who || [b.key];
        rec = { key: b.key, kind: bridgeKind(ids), who: [...ids].map(String).sort().join("\n"), grow: NaN, members: [], ends: [], open: null, pa: new THREE.Vector3(), pb: new THREE.Vector3(), j: new THREE.Vector3(),
          right: new THREE.Vector3(), fwd: new THREE.Vector3(), flip: false, sag: 0, curve: 0,
          width: 0.3, dim: false, seen: 0, first: 0, last: 0, slots: 0, plaza: false, firstAt: 0, unit: -1,
          ca: null, cb: null, ra: 0.5, rb: 0.5, mid: new THREE.Vector3() };
        recs.set(b.key, rec);
      }
      if (rec.seen !== stamp) {
        rec.seen = stamp;
        rec.plaza = Boolean(b.junction);
        rec.dim = true;
        rec.firstAt = b.at;
        if (rec.plaza) {
          rec.j.copy(b.junction);
          rec.open = rec === hoverRec ? "all" : null;
          for (let e = 0; e < b.ends.length; e++) { rec.ends.push({ p: b.ends[e], r: b.radii[e] }); }
        } else {
          rec.ca = b.ends[0]; rec.cb = b.ends[1];
          rec.ra = b.radii[0]; rec.rb = b.radii[1];
          rec.curve = Number.isFinite(b.curve) ? b.curve : CURVES[rec.kind][0];
        }
      }
      if (b.walks && rec.open !== "all") { rec.open = b.walks; } // ("own": those of the islands in focus)
      if (b.spoke) { // the user's walkway to a hub's plaza
        if (rec.plaza && !rec.ends.some((e) => e.p === b.ends[0])) { rec.ends.push({ p: b.ends[0], r: b.radii[0] }); }
        continue;
      }
      if (!b.dim) { rec.dim = false; }
      rec.members.push(i);
    }
    // each set's memories oldest first (the bonds come in the web's own order, not always by time):
    // the planks and the tiles are laid, bucketed and answered (a bucket by its newest) in that order
    for (const rec of recs.values()) { if (rec.seen === stamp && rec.members.length > 1) { rec.members.sort(byAt); } }
    // each bridge's and plaza's growth, eased toward its memories' while time animates (a new one
    // and reduced motion: at once)
    const clock = stage.uniforms.uTime.value;
    const step = stage.reducedMotion ? 1 : 1 - Math.exp(-GROW_RATE * Math.max(0, Math.min(0.25, clock - grownAt)));
    grownAt = clock;
    growing = false;
    cameraAxes();
    for (const [key, rec] of recs) {
      if (rec.seen !== stamp) { recs.delete(key); continue; }
      if (!rec.members.length) { continue; }
      const want = growthOf(rec.members.length);
      if (!(rec.grow >= 0) || Math.abs(want - rec.grow) < 0.004) { rec.grow = want; } else { rec.grow += (want - rec.grow) * step; growing = true; }
      if (rec.plaza) { continue; }
      rec.width = widthOf(rec.grow);
      anchorPoints(rec);
    }
    for (const rec of recs.values()) {
      if (!rec.members.length) { continue; }
      if (!rec.at) { rec.at = new Int32Array(all.length + 1); }
      for (let q = 0; q < all.length; q++) { rec.at[q] = all[q].n; }
      rec.at[all.length] = haloN;
      if (rec.plaza) {
        rec.right.copy(camRight); rec.fwd.copy(camFwd);
        layPlaza(rec);
        ends(rec);
        continue;
      }
      rec.flip = screenFlip(rec);
      lay(rec);
      ends(rec);
    }
    for (const t of all) { t.mesh.count = t.n; }
    uploaded(0);
    pickPlates();
    haloGeo.setDrawRange(0, haloN);
  }

  // One bridge or plaza laid again in place (the same instances: its slots and build do not
  // change), for a camera turn that swaps its ends or turns its rows, or the hovered one's light.
  const relayN = new Int32Array(all.length);
  let relaying = false;
  // where a record's instances end in each mesh (and its halos), kept for its uploads
  function ends(rec) {
    if (!rec.end) { rec.end = new Int32Array(all.length); }
    for (let q = 0; q < all.length; q++) { rec.end[q] = all[q].n; }
    rec.haloEnd = haloN;
  }
  function relay(rec) {
    if (!rec.at || rec.seen !== stamp) { return; }
    const keepPick = pickN;
    const keepHalo = haloN;
    for (let q = 0; q < all.length; q++) { relayN[q] = all[q].n; all[q].n = rec.at[q]; }
    haloN = rec.at[all.length];
    pickN = rec.first;
    relaying = true; // no sparks: the same instance count as when it was laid
    if (rec.plaza) { layPlaza(rec); } else { lay(rec); }
    relaying = false;
    for (let q = 0; q < all.length; q++) { all[q].n = relayN[q]; }
    haloN = keepHalo;
    pickN = keepPick;
    uploaded(rec);
  }
  // upload what changed: everything drawn (rec 0) or one record's instances
  function mark(attr, itemSize, from, to) {
    if (to <= from) { return; }
    attr.addUpdateRange(from * itemSize, (to - from) * itemSize);
    attr.needsUpdate = true;
  }
  function uploaded(rec) {
    for (let q = 0; q < all.length; q++) {
      const t = all[q];
      const from = rec ? rec.at[q] : 0;
      const to = rec ? rec.end[q] : t.n;
      mark(t.mesh.instanceMatrix, 16, from, to);
      if (t.mesh.instanceColor) { mark(t.mesh.instanceColor, 3, from, to); }
    }
    const hFrom = rec ? rec.at[all.length] : 0;
    const hTo = rec ? rec.haloEnd : haloN;
    mark(haloGeo.attributes.position, 3, hFrom, hTo);
    mark(haloGeo.attributes.aSize, 1, hFrom, hTo);
  }

  // Commits come once a frame while the islands glide (time moving): the bridges are laid again at
  // most every third frame then (a commit in between waits for a later render).
  let frameNo = 0;
  let lastBuild = -1e9;
  let pending = false;
  function commitSoon() {
    if (frameNo - lastBuild < BUILD_GAP) { pending = true; return; }
    pending = false;
    lastBuild = frameNo;
    rebuild();
  }
  // a turn of the camera that swaps a bridge's left and right ends, or turns a plaza's rows away
  // from the screen's, lays it again
  let turnCheck = 0;
  const lastCam = new Float64Array(16);
  let turning = false; // a turn ran out of budget: check again even if the camera rests
  const offR = stage.onRender(() => {
    haloMat.uniforms.uScale.value = stage.canvas.height / (2 * Math.tan(THREE.MathUtils.degToRad(stage.camera.fov) / 2));
    frameNo += 1;
    if (pending || growing) { commitSoon(); } // (a bridge still growing is laid again)
    turnCheck = (turnCheck + 1) % 3;
    if (turnCheck !== 0) { return; }
    // a camera that has not moved since the last check turns nothing (unless a turn is still being laid)
    const cam = stage.camera.matrixWorld.elements;
    let still = !turning;
    for (let k = 0; k < 16 && still; k++) { if (cam[k] !== lastCam[k]) { still = false; } }
    if (still) { return; }
    for (let k = 0; k < 16; k++) { lastCam[k] = cam[k]; }
    turning = false;
    // at most a few laid again per check (a turn that swaps many at once spreads over frames)
    let axes = false;
    let budget = TURN_BUDGET;
    for (const rec of recs.values()) {
      if (budget <= 0) { break; }
      if (!rec.members.length) { continue; }
      if (rec.plaza) {
        if (!axes) { cameraAxes(); axes = true; }
        if (rec.right.dot(camRight) < 0.92) { rec.right.copy(camRight); rec.fwd.copy(camFwd); relay(rec); budget -= 2; }
        if (budget <= 0) { turning = true; }
        continue;
      }
      const flip = screenFlip(rec);
      if (flip !== rec.flip) { rec.flip = flip; relay(rec); budget -= 1; }
      if (budget <= 0) { turning = true; }
    }
  });
  // the hovered bridge's running light
  const offF = stage.onFrame(() => {
    if (!hoverRec || stage.reducedMotion) { return; }
    relay(hoverRec);
  });

  function drawnWidth(rec) {
    const ax = rec.pb.z - rec.pa.z; const az = rec.pa.x - rec.pb.x;
    const l = Math.hypot(ax, az) || 1;
    let most = 0;
    for (const t of [planks, glow, wood, ropes, stones]) {
      const q = all.indexOf(t);
      const e = t.mesh.instanceMatrix.array;
      const half = t === ropes ? [1, 0.5, 1] : [0.5, 0.5, 0.5];
      for (let i = rec.at[q] * 16; i < rec.end[q] * 16; i += 16) {
        let w = Math.abs((e[i + 12] - rec.pa.x) * ax + (e[i + 14] - rec.pa.z) * az) / l;
        for (let c = 0; c < 3; c++) { w += (half[c] * Math.abs(e[i + c * 4] * ax + e[i + c * 4 + 2] * az)) / l; }
        most = Math.max(most, 2 * w);
      }
    }
    return most;
  }
  // the memories of one pick entry (a plank or tile), oldest first, and their calendar unit
  function entryInfo(e) {
    const rec = pickRec[e];
    const members = [];
    for (let k = pickLo[e]; k < pickHi[e]; k++) { members.push(rec.members[k]); }
    return { bonds: members, unit: pickHi[e] - pickLo[e] > 1 ? UNITS[rec.unit] || null : null, plaza: rec.plaza };
  }
  const touched = new Set();
  let hard = false;
  const sA = {};
  const sB = {};
  const pv = new THREE.Vector3();
  const field = {
    object: group,
    pickedPoint: new THREE.Vector3(),
    setBond(i, { ends, highlight = 0, id = null, junction = null, own = false, status = "current", radii = null, set = null, who = null, spoke = false, dim = false, at = 0, birth = -1e6, curve = NaN, walks = null }) {
      let b = bonds[i];
      if (!b) { b = bonds[i] = { ends: [], radii: [], junction: null }; }
      b.used = true;
      b.key = set;
      b.who = who; // its subjects' ids: the kind of its bridge or plaza
      b.spoke = spoke;
      b.curve = curve; // how a bridge hangs or rises, as a share of its length (NaN: its kind's own)
      b.walks = walks; // a plaza's walkways laid whole: "all", "own" (the members' in focus: setFocus), or null (stepping stones)
      if (b.id !== id || b.tone === undefined) { b.tone = hash32(String(id ?? i), 7); } // the plank's wood tone, hashed once
      b.id = id; b.highlight = highlight; b.own = own; b.status = status; b.dim = dim; b.at = at; b.birth = birth;
      b.ends.length = ends.length;
      b.radii.length = ends.length;
      for (let e = 0; e < ends.length; e++) { b.ends[e] = ends[e]; b.radii[e] = radii ? radii[e] : 0.5; }
      b.junction = junction;
    },
    setHighlight(i, highlight) {
      const b = bonds[i];
      if (!b) { return; }
      if ((b.highlight === 2) !== (highlight === 2)) { hard = true; } // a selection changes the build (glow, cracks)
      b.highlight = highlight;
      const at = recs.get(b.key);
      if (at) { touched.add(at); }
      if (highlight === 1) {
        const rec = recs.get(b.key);
        if (rec && rec !== hoverRec) { hoverRec = rec; hoverAt = stage.uniforms.uTime.value; if (rec.plaza && rec.open !== "all") { hard = true; } } // (its walkways are laid)
      } else if (hoverRec && recs.get(b.key) === hoverRec) { if (hoverRec.plaza) { hard = true; } hoverRec = null; }
    },
    setCount(n) {
      for (let i = n; i < count; i++) { if (bonds[i]) { bonds[i].used = false; } }
      count = Math.min(n, capacity);
    },
    setCrowded(on) { crowded = on; },
    setFocus(places) { focus.clear(); for (const p of places) { focus.add(p); } }, // the places (vectors) of the islands in focus
    commit() { commitSoon(); },
    // whether a commit now would lay the bridges (else it waits for a later frame)
    due() { return frameNo - lastBuild >= BUILD_GAP; },
    // after hover highlights only: the touched bridges laid again in place (a selection: all)
    refresh() {
      if (hard) { hard = false; touched.clear(); commitSoon(); return; }
      for (const rec of touched) { relay(rec); }
      touched.clear();
    },
    // the plank or tile under the pointer: its slot's quad on screen (the whole slot along the
    // deck, the deck's width across, a few px of margin), the most central hit first
    pick(x, y) {
      let best = -1;
      let bestD = Infinity;
      for (let e = 0; e < pickN; e++) {
        v.set(pickPos[e * 3], pickPos[e * 3 + 1], pickPos[e * 3 + 2]);
        stage.project(v, scr);
        if (!scr.visible) { continue; }
        const dx = x - scr.x;
        const dy = y - scr.y;
        const ppu = stage.pxPerUnit(v);
        const reach = pickHalf[e] * ppu * 1.5 + 8;
        if (dx * dx + dy * dy > reach * reach) { continue; }
        stage.project(pv.set(v.x + pickAlong[e * 3], v.y + pickAlong[e * 3 + 1], v.z + pickAlong[e * 3 + 2]), sA);
        stage.project(pv.set(v.x + pickAcross[e * 3], v.y + pickAcross[e * 3 + 1], v.z + pickAcross[e * 3 + 2]), sB);
        const ux = sA.x - scr.x; const uy = sA.y - scr.y;
        const wx = sB.x - scr.x; const wy = sB.y - scr.y;
        const det = ux * wy - uy * wx;
        const lu = Math.hypot(ux, uy);
        const lw = Math.hypot(wx, wy);
        let score;
        if (Math.abs(det) < 6 || lu < 2 || lw < 2) { // seen edge-on or tiny: a small circle
          const d = Math.hypot(dx, dy);
          if (d > 6) { continue; }
          score = 1 + d / 6;
        } else {
          const a = Math.abs((dx * wy - dy * wx) / det);
          const b = Math.abs((ux * dy - uy * dx) / det);
          if (a > 1 + 3 / lu || b > 1 + 3 / lw) { continue; }
          score = Math.max(a, b);
        }
        if (score < bestD) { bestD = score; best = e; }
      }
      if (best < 0) { return -1; }
      field.pickedPoint.set(pickPos[best * 3], pickPos[best * 3 + 1], pickPos[best * 3 + 2]);
      return pickBond[best];
    },
    // the plank or tile a memory lies on: its memories (bond indices, oldest first), how many and
    // the calendar unit that grouped them (null for a plank of one memory); null when not drawn
    bucket(i) {
      const e = i >= 0 && i < capacity ? entryOf[i] : -1;
      return e < 0 ? null : entryInfo(e);
    },
    bucketSize(i) {
      const e = i >= 0 && i < capacity ? entryOf[i] : -1;
      return e < 0 ? 0 : pickHi[e] - pickLo[e];
    },
    midpointOf(i, out = new THREE.Vector3()) {
      const e = entryOf[i];
      if (e < 0) { const b = bonds[i]; return b && b.ends.length ? out.copy(b.ends[0]) : out.set(0, 0, 0); }
      return out.set(pickPos[e * 3], pickPos[e * 3 + 1], pickPos[e * 3 + 2]);
    },
    plates() { return plateList; },
    // for checks: every drawn plank (its memory's bond index, centre, members) ...
    planks() {
      const list = [];
      for (let e = 0; e < pickN; e++) {
        v.set(pickPos[e * 3], pickPos[e * 3 + 1], pickPos[e * 3 + 2]);
        stage.project(v, scr);
        list.push({ bond: pickBond[e], x: pickPos[e * 3], y: pickPos[e * 3 + 1], z: pickPos[e * 3 + 2], n: pickHi[e] - pickLo[e], plaza: pickRec[e].plaza, sx: scr.x, sy: scr.y, on: Boolean(scr.visible) });
      }
      return list;
    },
    // ... and every bridge and plaza (walks: how many walkways are laid whole; drawn: a bridge's width
    // over every part laid, read back from the instances)
    bridges() {
      const list = [];
      for (const rec of recs.values()) {
        if (!rec.members.length) { continue; }
        list.push({ plaza: rec.plaza, who: rec.who, kind: KINDS[rec.kind], grow: rec.grow, width: rec.width, drawn: rec.plaza ? 0 : drawnWidth(rec), n: rec.members.length, slots: rec.slots, flip: rec.flip, unit: UNITS[rec.unit] || null,
          walks: !rec.plaza || !rec.open ? 0 : rec.open === "all" ? rec.ends.length : rec.ends.filter((e) => focus.has(e.p)).length,
          sag: rec.plaza ? 0 : rec.sag, pa: rec.plaza ? null : rec.pa.toArray(), pb: rec.plaza ? null : rec.pb.toArray() });
      }
      return list;
    },
    dispose() {
      offR(); offF();
      for (const t of all) { t.mesh.material.dispose(); t.mesh.dispose(); }
      haloGeo.dispose(); haloMat.dispose();
    },
  };
  return field;
}

/* Coins: the memories about one subject, floating near its island's rim (gold for the user's own
   words, pale silver for the rest, faded grey-green when past; possibly outdated: chipped, a bite
   out of its rim, and dimmed), turning slowly; the same pick interface as the bridges. */
function coinGeometry() {
  // a ten-sided disc in the xy plane, 0.22 thick; aNotch marks the rim corner a chip pulls in
  const N = 10;
  const pos = [];
  const notch = [];
  const ring = [];
  for (let i = 0; i < N; i++) { const a = (i / N) * Math.PI * 2 + Math.PI / 2; ring.push([Math.cos(a), Math.sin(a), i === 0 ? 1 : 0]); }
  const add = (p, z) => { pos.push(p[0], p[1], z); notch.push(p[2]); };
  const C = [0, 0, 0];
  for (let i = 0; i < N; i++) {
    const a = ring[i];
    const b = ring[(i + 1) % N];
    add(C, 0.11); add(a, 0.11); add(b, 0.11); // front face (toward +z)
    add(C, -0.11); add(b, -0.11); add(a, -0.11); // back face
    add(a, 0.11); add(a, -0.11); add(b, -0.11); // the rim
    add(a, 0.11); add(b, -0.11); add(b, 0.11);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("aNotch", new THREE.Float32BufferAttribute(notch, 1));
  g.computeVertexNormals();
  return g;
}
export function createIsleCoins(stage, capacity = 1024) {
  const material = new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.45, metalness: 0.1, emissive: col("#5a4a24") });
  const uTime = stage.uniforms.uTime;
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uTime = uTime;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nuniform float uTime; attribute float aPhase; attribute float aChip; attribute float aNotch;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\ntransformed.xy *= 1.0 - 0.55 * aChip * aNotch;\n{ float a = uTime * 0.9 + aPhase; float c = cos(a); float s = sin(a); transformed.xz = mat2(c, -s, s, c) * transformed.xz; transformed.y += 0.6 * sin(uTime * 1.3 + aPhase); }")
      .replace("#include <beginnormal_vertex>", "#include <beginnormal_vertex>\n{ float a = uTime * 0.9 + aPhase; float c = cos(a); float s = sin(a); objectNormal.xz = mat2(c, -s, s, c) * objectNormal.xz; }");
  };
  const geometry = coinGeometry();
  const mesh = new THREE.InstancedMesh(geometry, material, capacity);
  const phase = new THREE.InstancedBufferAttribute(new Float32Array(capacity), 1);
  const chip = new THREE.InstancedBufferAttribute(new Float32Array(capacity), 1);
  geometry.setAttribute("aPhase", phase);
  geometry.setAttribute("aChip", chip);
  mesh.setColorAt(0, COL.gold);
  mesh.count = 0;
  mesh.castShadow = false; // (a coin's shadow is a speck, and its frequent commits would redraw the shadow map)
  mesh.frustumCulled = false;
  const items = new Array(capacity);
  let count = 0;
  const m4 = new THREE.Matrix4();
  const c = new THREE.Color();
  const scr = {};
  const SILVER = col("#fff0cc");
  const GOLDC = col("#ffc63d");
  const PAST = col("#9aa58e");
  const DULL = col("#8d8778"); // possibly outdated: dimmed toward a dull grey-brown
  function place(i) {
    const it = items[i];
    const s = it.size * (it.highlight === 1 ? 1.35 : 1);
    m4.makeScale(s, s, s);
    m4.setPosition(it.pos);
    mesh.setMatrixAt(i, m4);
    c.copy(it.own ? GOLDC : SILVER);
    if (it.status === "past") { c.lerp(PAST, 0.6); }
    if (it.status === "possibly_outdated") { c.lerp(DULL, 0.55); }
    if (it.highlight === 1) { c.lerp(COL.lit, 0.6); }
    if (it.highlight === 2) { c.copy(COL.gold); }
    if (it.dim) { c.lerp(COL.dim, 0.7); }
    mesh.setColorAt(i, c);
    chip.setX(i, it.status === "possibly_outdated" && it.highlight !== 2 ? 1 : 0);
  }
  const api = {
    object: mesh,
    pickedPoint: new THREE.Vector3(),
    // a coin round a body at `center` (radius r): its place from the memory id
    set(i, { center, r, id, own = false, status = "current", highlight = 0, dim = false }) {
      let it = items[i];
      if (!it) { it = items[i] = { pos: new THREE.Vector3(), size: 0.1, id: null, h: 0 }; }
      if (it.id !== id) { it.id = id; it.h = hash32(String(id), 21); } // hashed once per memory, not per frame
      const h = it.h;
      const a = ((h % 3600) / 3600) * Math.PI * 2;
      const rr = r * (0.97 + ((h >>> 12) % 100) / 900); // a ring of coins just over the grass rim
      it.pos.set(center.x + Math.cos(a) * rr, center.y + 0.16 + ((h >>> 20) % 100) / 700, center.z + Math.sin(a) * rr);
      it.size = 0.055 + Math.min(0.04, r * 0.02);
      it.own = own; it.status = status; it.highlight = highlight; it.dim = dim;
      phase.setX(i, (h % 628) / 100);
      place(i);
    },
    setHighlight(i, h) {
      if (!items[i]) { return; }
      items[i].highlight = h;
      place(i);
      mesh.instanceMatrix.needsUpdate = true; mesh.instanceColor.needsUpdate = true; chip.needsUpdate = true;
    },
    setCount(n) { count = Math.min(n, capacity); mesh.count = count; },
    commit() {
      for (const a of [mesh.instanceMatrix, mesh.instanceColor, phase, chip]) {
        a.clearUpdateRanges();
        if (count) { a.addUpdateRange(0, count * a.itemSize); a.needsUpdate = true; }
      }
    },
    pick(x, y) {
      let best = -1;
      let bestD = Infinity;
      for (let i = 0; i < count; i++) {
        stage.project(items[i].pos, scr);
        if (!scr.visible) { continue; }
        const tol = Math.max(6, Math.min(16, items[i].size * 1.6 * stage.pxPerUnit(items[i].pos)));
        const d = Math.hypot(scr.x - x, scr.y - y);
        if (d < tol && d < bestD) { bestD = d; best = i; }
      }
      if (best >= 0) { api.pickedPoint.copy(items[best].pos); }
      return best;
    },
    pointOf(i, out = new THREE.Vector3()) { return items[i] ? out.copy(items[i].pos) : out; },
    // for checks: every coin (place, state, chipped)
    coins() {
      const list = [];
      for (let i = 0; i < count; i++) { list.push({ status: items[i].status, own: items[i].own, chip: chip.getX(i), x: items[i].pos.x, y: items[i].pos.y, z: items[i].pos.z }); }
      return list;
    },
    dispose() { material.dispose(); geometry.dispose(); mesh.dispose(); },
  };
  return api;
}
