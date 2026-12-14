/* QuoteMem memory universe: the street trees of a real place, grown in code (imported by the real
   skin's worker and by real-twin-trees.js only). Plain JavaScript with no DOM and no three.js, so Node
   runs and tests it.

   growCrown(kind, seed) → { height, width, crown, lods: [near, middle] }: one tree. A street tree seen
   from across a square is light and shade in large masses, so the crown is made of leaf clumps: balls
   of foliage spread over the species' outline, a few missing (the bays), a few inside. A trunk and its
   limbs grow from the nearest wood already there to every clump (the cheapest way, its length from the
   root counted too, which gives limbs that fork and bend as limbs do). Each clump carries cards, most of
   them laid over it like shingles and some standing out of it; a card is a twig with its leaves
   (twigAtlas). Its shading normal is the clump's and the crown's, not its own: a clump then has a lit
   side and a dark side from any distance.

   Every vertex carries the light its own crown leaves it: the open sky's share, and how much of the sun
   comes through from fifteen directions (SUN_LOW bearings under a low sun, SUN_MID under a middle one,
   the zenith), marched through a grid of the crown's leaf area. The shader reads the two or three
   nearest the sun: a tree shades itself right at any hour, without a shadow map.

   twigAtlas(seed) → the twigs' picture: for each kind two twigs, drawn leaf by leaf, each leaf turned,
   foreshortened and toned on its own; { width, height, levels (colour and alpha, sRGB, with its mips;
   alpha keeps its coverage, so a far crown neither thins out nor swells), normal (the leaves' own tilt,
   x and y; z: how much light a leaf lets through) }. */

import { hashString, noise3, rng } from "./real-veg-grow.js";
import { drawLeaf } from "./real-veg-tex.js";

const TAU = Math.PI * 2;
const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
const mix = (a, b, t) => a + (b - a) * t;
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const norm = (v) => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/* Kinds ----------------------------------------------------------------------------------------- */
// metres. height and width of the whole tree; base: where the crown begins and lead: how high the stem goes
// on (both a share of the height); shape: the outline; clump: a clump's radius; cards: cards on a clump; card: a twig's length; bays: the share of
// clumps missing; trunk: the radius at breast height; uneven: how far the outline strays; apart: how loosely the clumps are packed; twigs: its cells in the atlas; tint: its green.
export const CROWNS = Object.freeze({
  plane: { height: 18, width: 12, base: 0.3, lead: 0.5, shape: "broad", clump: 1.45, cards: 22, card: 1.35, bays: 0.2, uneven: 1.9, apart: 0.86, trunk: 0.36, bark: "plane", twigs: [0, 1], tint: [1.04, 1.02, 0.9], open: 1 },
  planeyoung: { height: 8.5, width: 6, base: 0.28, lead: 0.5, shape: "broad", clump: 1.0, cards: 21, card: 1.15, bays: 0.16, trunk: 0.14, bark: "plane", twigs: [0, 1], tint: [1.06, 1.04, 0.9], open: 1 },
  lime: { height: 9, width: 6.8, base: 0.23, lead: 0.8, shape: "ovoid", clump: 0.98, cards: 23, card: 1.05, bays: 0.14, trunk: 0.15, bark: "lime", twigs: [2, 3], tint: [1, 1, 1], open: 0.95 },
  limetall: { height: 13.5, width: 8.4, base: 0.2, lead: 0.84, shape: "ovoid", clump: 1.2, cards: 25, card: 1.2, bays: 0.14, trunk: 0.23, bark: "lime", twigs: [2, 3], tint: [0.98, 1, 1], open: 0.95 },
  egg: { height: 8, width: 4.8, base: 0.24, lead: 0.86, shape: "egg", clump: 0.78, cards: 24, card: 0.86, bays: 0.06, trunk: 0.1, bark: "lime", twigs: [2, 3], tint: [0.76, 0.82, 0.82], open: 0.8 },
  chestnut: { height: 8.6, width: 6.8, base: 0.25, lead: 0.5, shape: "dome", clump: 1.05, cards: 20, card: 1.3, bays: 0.1, trunk: 0.2, bark: "maple", twigs: [4, 5], tint: [0.9, 0.96, 0.95], open: 0.85 },
  chestnuttall: { height: 12.8, width: 8, base: 0.22, lead: 0.6, shape: "dome", clump: 1.25, cards: 23, card: 1.4, bays: 0.1, trunk: 0.27, bark: "maple", twigs: [4, 5], tint: [0.9, 0.96, 0.95], open: 0.85 },
  round: { height: 6.6, width: 4.4, base: 0.27, lead: 0.55, shape: "dome", clump: 0.76, cards: 20, card: 0.9, bays: 0.14, trunk: 0.09, bark: "maple", twigs: [6, 7], tint: [0.98, 0.98, 1], open: 0.95 },
});

// crownFor(genus, height, hash) → the kind that stands for an inventory's tree (null: an empty pit or a stump). Where the
// genus is unknown (a crown the laser saw), its height and its place's hash choose.
const GENERA = { platanus: "plane", tilia: "lime", aesculus: "chestnut", acer: "round", quercus: "egg", carpinus: "egg", prunus: "round", alnus: "round", pirus: "round", malus: "round", fraxinus: "round", magnolia: "round" };
export function crownFor(genus, height, hash = 0) {
  const g = String(genus || "").trim().split(/\s+/)[0].toLowerCase();
  if (g === "emplacement" || g === "souche") { return null; }
  const h = height > 0 ? height : 8;
  const kind = GENERA[g] || (h > 14 ? "plane" : h < 6 ? "egg" : ["lime", "chestnut", "lime"][hash % 3]);
  if (kind === "plane") { return h > 12 ? "plane" : "planeyoung"; }
  if (kind === "round") { return h > 9 ? "lime" : "round"; }
  if (kind === "egg") { return "egg"; }
  return h > 11 ? kind + "tall" : kind;
}

// the crown's radius (a share of its widest) at height h (0 its base, 1 its top)
export function outline(shape, h) {
  if (h <= 0 || h >= 1) { return 0; }
  if (shape === "ovoid") { return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.66)), 0.62) * (1 - 0.12 * h); }
  if (shape === "egg") { return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.6)), 0.72) * (1 - 0.1 * h); }
  if (shape === "dome") { return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.82)), 0.5); }
  return Math.pow(Math.sin(Math.PI * Math.pow(h, 1.05)), 0.46);
}

/* The sun's directions -------------------------------------------------------------------------- */
export const SUN_LOW = 8; export const SUN_MID = 6; export const LOW_EL = 0.2; export const MID_EL = 0.78;
const ring = (n, el) => Array.from({ length: n }, (_, i) => { const a = (i / n) * TAU; return [Math.cos(el) * Math.cos(a), Math.sin(el), Math.cos(el) * Math.sin(a)]; });
const SUNS = [...ring(SUN_LOW, LOW_EL), ...ring(SUN_MID, MID_EL), [0, 1, 0]];
const SKIES = [[0, 1, 0], ...ring(4, 0.95), ...ring(6, 0.4)];

/* Growing ----------------------------------------------------------------------------------------- */
export function growCrown(kind, seed) {
  const sp = CROWNS[kind];
  if (!sp) { throw new Error("unknown tree: " + kind); }
  const r = rng(seed); const R1 = (k) => (r() * 2 - 1) * k;
  const nLobe = noise3(seed ^ 0x51); const nWob = noise3(seed ^ 0x2f);
  const H = sp.height; const y0 = sp.base * H; const rx = sp.width / 2;
  const ball = () => { for (;;) { const v = [R1(1), R1(1), R1(1)]; const l = Math.hypot(...v); if (l > 0.1 && l < 1) { return norm(v); } } };
  const bend = [R1(0.035) * H, R1(0.035) * H]; // the stem's sway: where the crown's middle hangs over the root
  const axis = (y) => { const t = clamp(y / H, 0, 1); return [bend[0] * t * t * 1.4, bend[1] * t * t * 1.4]; };
  const rough = sp.uneven || 1; // how far its outline strays
  // how far out the crown reaches at a height and a bearing: bulges and bays a few metres wide
  const reach = (h, a) => rx * outline(sp.shape, h) * clamp(0.96 - 0.02 * rough + 0.42 * rough * nLobe(Math.cos(a) * 1.15 + 3, h * 2.6, Math.sin(a) * 1.15) + 0.08 * Math.sin(a * 2 + seed), 0.3, 1.14);

  // clumps: packed over the outline, then a few inside
  const clumps = [];
  const apart = (c, k) => clumps.every((d) => (d.x - c.x) ** 2 + ((d.y - c.y) * 1.15) ** 2 + (d.z - c.z) ** 2 > ((d.r + c.r) * k) ** 2);
  for (let miss = 0; miss < 900;) {
    const h = r(); const a = r() * TAU; const rc = sp.clump * (0.62 + 0.75 * r() * r() + 0.1 * r());
    const out = reach(h, a); const y = y0 + h * (H - y0);
    if (out < 0.2 * rx && h < 0.5) { miss++; continue; }
    const [ax, az] = axis(y); const d = Math.max(0, out - rc * 0.72);
    const c = { x: ax + Math.cos(a) * d, y: clamp(y, y0 + rc * 0.45, H - rc * 0.75), z: az + Math.sin(a) * d, r: rc, inner: false };
    if (apart(c, sp.apart || 0.68)) { clumps.push(c); miss = 0; } else { miss++; }
  }
  const full = clumps.length;
  for (let i = 0; i < full; i++) { if (r() < sp.bays && clumps[i].y < H * 0.86) { clumps[i].gone = true; } }
  for (let i = 0, n = Math.round(full * 0.3); i < n * 6 && clumps.length < full + n; i++) {
    const h = 0.15 + 0.7 * r(); const a = r() * TAU; const d = reach(h, a) * 0.5 * Math.sqrt(r()); const y = y0 + h * (H - y0); const [ax, az] = axis(y);
    const c = { x: ax + Math.cos(a) * d, y, z: az + Math.sin(a) * d, r: sp.clump * 0.9, inner: true };
    if (apart(c, 0.55)) { clumps.push(c); }
  }
  const live = clumps.filter((c) => !c.gone);

  // the wood: the stem, then a limb to every clump, the nearest to the stem first
  const X = []; const Y = []; const Z = []; const P = []; const L = []; const C = []; const K = [];
  const add = (x, y, z, p, k) => { X.push(x); Y.push(y); Z.push(z); P.push(p); C.push([]); K.push(k); L.push(p < 0 ? 0 : L[p] + Math.hypot(x - X[p], y - Y[p], z - Z[p])); if (p >= 0) { C[p].push(X.length - 1); } return X.length - 1; };
  const STEP = 0.4;
  let at = add(0, 0, 0, -1, 0);
  const top = sp.lead * H; const steps = Math.max(3, Math.round(top / STEP));
  for (let i = 1; i <= steps; i++) {
    const y = (i / steps) * top; const [ax, az] = axis(y); const w = 0.05 * Math.min(1, y / 2);
    at = add(ax + w * nWob(0, y * 0.5, 0) * 2, y, az + w * nWob(5, y * 0.5, 0) * 2, at, 0);
  }
  const fork = y0 * 0.86; const stemNodes = X.length;
  const order = live.map((c) => ({ c, d: Math.hypot(c.x - axis(c.y)[0], c.z - axis(c.y)[1]) + 0.5 * (c.y - y0) })).sort((p, q) => p.d - q.d).map((o) => o.c);
  for (const c of order) {
    let best = 0; let cost = Infinity;
    for (let n = 1; n < X.length; n++) {
      if (Y[n] < fork || (n >= stemNodes && C[n].length > 2)) { continue; }
      const dx = c.x - X[n]; const dy = c.y - Y[n]; const dz = c.z - Z[n]; const flat = Math.hypot(dx, dz);
      const k = Math.hypot(dx, dy, dz) + 0.3 * L[n] + 2.2 * Math.max(0, 0.35 * flat - dy); // (a limb climbs)
      if (k < cost) { cost = k; best = n; }
    }
    const p = [X[best], Y[best], Z[best]]; const q = [c.x, c.y - c.r * 0.12, c.z]; const d = [q[0] - p[0], q[1] - p[1], q[2] - p[2]]; const len = Math.hypot(...d) || 0.1;
    const up = P[best] >= 0 ? norm([p[0] - X[P[best]], p[1] - Y[P[best]], p[2] - Z[P[best]]]) : [0, 1, 0];
    const t0 = norm([d[0] / len + up[0] * 0.7, d[1] / len * 0.6 + up[1] * 0.5, d[2] / len + up[2] * 0.7]); const t1 = norm([d[0] / len, d[1] / len + 0.45, d[2] / len]);
    const n = Math.max(2, Math.round(len / STEP)); let from = best; const s0 = r() * 99;
    for (let i = 1; i <= n; i++) {
      const t = i / n; const t2 = t * t; const t3 = t2 * t; const h00 = 2 * t3 - 3 * t2 + 1; const h10 = t3 - 2 * t2 + t; const h01 = -2 * t3 + 3 * t2; const h11 = t3 - t2;
      const w = 0.05 * len * Math.sin(Math.PI * t);
      const v = [0, 1, 2].map((j) => h00 * p[j] + h10 * len * t0[j] + h01 * q[j] + h11 * len * t1[j] + w * nWob(s0 + j * 7, t * 2.4, j));
      from = add(v[0], v[1], v[2], from, 1);
    }
    c.node = from;
    // a few twigs inside the clump
    for (let i = 0; i < (c.inner ? 2 : 4); i++) { const v = norm([c.x - axis(c.y)[0], 0, c.z - axis(c.y)[1]]); const u = ball(); const g = norm([u[0] + v[0] * 0.5, u[1] + 0.3, u[2] + v[2] * 0.5]); const m = add(X[from] + g[0] * c.r * 0.4, Y[from] + g[1] * c.r * 0.4, Z[from] + g[2] * c.r * 0.4, from, 2); add(X[m] + g[0] * c.r * 0.35, Y[m] + (g[1] - 0.15) * c.r * 0.35, Z[m] + g[2] * c.r * 0.35, m, 2); }
  }
  // thickness: a parent carries its children's section; the stem brought to the species' own
  const N = X.length; const R = new Float64Array(N); const PIPE = 2.35;
  for (let n = N - 1; n >= 0; n--) { let s = 0; for (const c of C[n]) { s += Math.pow(R[c], PIPE); } R[n] = C[n].length ? Math.pow(s, 1 / PIPE) : 0.0085; }
  { let n = 0; while (Y[n] < 1.3 && C[n].length) { n = C[n][0]; } const ref = R[n]; const k = sp.trunk / ref; for (let i = 0; i < N; i++) { const t = clamp(R[i] / ref, 0, 1); R[i] *= 1 + (k - 1) * Math.pow(t, 0.8); } }
  for (let n = 0; n < stemNodes; n++) { R[n] *= 1 + 0.45 * Math.exp(-Y[n] / 0.3); }

  // the cards: { c: its middle, a: along the twig, n: its face, s: its length, clump, cell, tone }
  const cards = [];
  const mid = y0 + (H - y0) * 0.42;
  live.forEach((c, ci) => {
    const [ax, az] = axis(c.y); const out = norm([(c.x - ax) / rx, ((c.y - mid) / (H - y0)) * 1.5 + 0.12, (c.z - az) / rx]);
    const tone = 1 + R1(0.11); const n = Math.round(sp.cards * (c.r / sp.clump) ** 2 * (c.inner ? 0.5 : 1)); const spin = r() * TAU;
    for (let i = 0; i < n; i++) {
      const y = 1 - (2 * (i + 0.5)) / n; const a = spin + i * 2.399963; const q = Math.sqrt(1 - y * y);
      const d = norm([q * Math.cos(a) + R1(0.25), y + R1(0.25), q * Math.sin(a) + R1(0.25)]);
      if (!c.inner && dot(d, out) < -0.35 - 0.3 * r()) { continue; } // (the side to the stem is bare)
      const size = sp.card * (0.78 + 0.44 * r()); const stands = r() < 0.3;
      let face; let along;
      if (stands) { // a shoot out of the clump
        along = norm([d[0] + R1(0.45) + out[0] * 0.3, d[1] + 0.12 + R1(0.45), d[2] + R1(0.45) + out[2] * 0.3]);
        const f = norm([out[0] * 0.5 + R1(1), 0.7 + R1(0.6), out[2] * 0.5 + R1(1)]); const k = dot(f, along); face = norm([f[0] - along[0] * k, f[1] - along[1] * k, f[2] - along[2] * k]);
      } else { // a shingle, its tip hanging outward
        face = norm([d[0] + R1(0.42), d[1] + R1(0.42) + 0.16, d[2] + R1(0.42)]);
        const g = [d[0] * 0.5 + R1(0.9), -0.75 + R1(0.7), d[2] * 0.5 + R1(0.9)]; const k = dot(g, face); along = norm([g[0] - face[0] * k, g[1] - face[1] * k, g[2] - face[2] * k]);
      }
      const far = c.r * (stands ? 0.62 + 0.3 * r() : 0.66 + 0.24 * r());
      cards.push({ x: c.x + d[0] * far, y: c.y + d[1] * far * 0.88, z: c.z + d[2] * far, a: along, n: face, s: size, c, ci, out, cell: sp.twigs[r() < 0.5 ? 0 : 1], flip: r() < 0.5, tone: tone * (1 + R1(0.1)), warm: R1(1), phase: r() });
    }
  });

  const tree = { kind, seed, sp, H, rx, axis, X, Y, Z, P, C, K, R, L, cards, live, mid, y0 };
  const light = lightOf(tree);
  const lods = [build(tree, light, 0), build(tree, light, 1)];
  const c0 = axis(mid + 0.1 * (H - y0));
  return { height: H, width: sp.width, crown: { x: c0[0], y: (y0 + H) / 2, z: c0[1], rx: rx * 1.14, ry: ((H - y0) / 2) * 1.1 }, lods };
}

/* Light through the crown ------------------------------------------------------------------------- */
function lightOf({ X, Y, Z, P, R, cards, sp }) {
  let lo = [Infinity, Infinity, Infinity]; let hi = [-Infinity, -Infinity, -Infinity];
  const see = (x, y, z) => { lo = [Math.min(lo[0], x), Math.min(lo[1], y), Math.min(lo[2], z)]; hi = [Math.max(hi[0], x), Math.max(hi[1], y), Math.max(hi[2], z)]; };
  for (const c of cards) { see(c.x - c.s / 2, c.y - c.s / 2, c.z - c.s / 2); see(c.x + c.s / 2, c.y + c.s / 2, c.z + c.s / 2); }
  const vs = Math.max(...hi.map((v, i) => v - lo[i])) / 34; const n = hi.map((v, i) => Math.ceil((v - lo[i]) / vs) + 1);
  const grid = new Float32Array(n[0] * n[1] * n[2]); const inv = 1 / (vs * vs * vs);
  const cell = (x, y, z) => { const i = Math.floor((x - lo[0]) / vs); const j = Math.floor((y - lo[1]) / vs); const k = Math.floor((z - lo[2]) / vs); return i < 0 || j < 0 || k < 0 || i >= n[0] || j >= n[1] || k >= n[2] ? -1 : (k * n[1] + j) * n[0] + i; };
  // a card's leaf area spread over its own square (half of it crosses a ray at a random angle)
  for (const c of cards) {
    const s = cross(c.a, c.n);
    for (let i = 0; i < 3; i++) { for (let j = 0; j < 3; j++) { const u = ((i - 1) / 3) * c.s * 0.8; const v = ((j - 1) / 3) * c.s * 0.95; const q = cell(c.x + s[0] * u + c.a[0] * v, c.y + s[1] * u + c.a[1] * v, c.z + s[2] * u + c.a[2] * v); if (q >= 0) { grid[q] += (0.5 * 0.55 * c.s * c.s * inv) / 9; } } }
  }
  for (let i = 1; i < X.length; i++) { const p = P[i]; const q = cell((X[i] + X[p]) / 2, (Y[i] + Y[p]) / 2, (Z[i] + Z[p]) / 2); if (q >= 0) { grid[q] += 2 * R[i] * Math.hypot(X[i] - X[p], Y[i] - Y[p], Z[i] - Z[p]) * inv; } }
  const through = (x, y, z, d, j, k) => { let tau = 0; let t = vs * (0.7 + 0.6 * j); for (let s = 0; s < 90; s++) { const q = cell(x + d[0] * t, y + d[1] * t, z + d[2] * t); if (q < 0) { if (t > vs * 3) { break; } } else { tau += grid[q]; } t += vs * 1.4; } return Math.exp(-tau * vs * 1.4 * k); };
  // leaves bunch on their twigs: a crown lets through more than an even fog of them would
  return (x, y, z, j) => {
    const out = new Float32Array(16); let sky = 0; let w = 0;
    for (const d of SKIES) { const k = 0.35 + 0.65 * d[1]; sky += through(x, y, z, d, j, 0.62 * sp.open) * k; w += k; }
    out[15] = sky / w;
    SUNS.forEach((d, i) => { out[i] = through(x, y, z, d, j, 0.6 * sp.open); });
    return out;
  };
}

/* Meshes ------------------------------------------------------------------------------------------ */
const BARK_TILE = { plane: [0.9, 1.1], lime: [0.6, 1.0], maple: [0.6, 1.0] };
const LOD = [
  { minR: 0.0084, sides: (r) => clamp(Math.round(3 + r * 34), 3, 12), step: (r) => (r > 0.05 ? 1 : 2), share: 1, grow: 1, rows: 3 },
  { minR: 0.03, sides: (r) => clamp(Math.round(2.5 + r * 20), 3, 7), step: (r) => (r > 0.08 ? 2 : 3), share: 0.42, grow: 1.42, rows: 2 },
];
function build(tree, light, lod) {
  const T = LOD[lod]; const { X, Y, Z, P, C, R, sp, rx, axis } = tree;
  const phase = (n) => (hashString(tree.seed + ":" + n) % 997) / 997;
  const flex = (x, y, z) => { const [ax, az] = axis(y); return clamp(Math.pow(Math.hypot(x - ax, z - az) / rx, 1.3), 0, 1.1) * smooth(tree.y0 * 0.6, tree.y0 * 1.6, y); };
  const bytes = (v) => Math.round(clamp(v, 0, 1) * 255);

  // the wood, in runs: from every fork on along the thickest child
  const bumps = noise3(tree.seed ^ 0x77); const pos = []; const nor = []; const uv = []; const wind = []; const lit = []; const idx = []; const tile = BARK_TILE[sp.bark];
  const starts = [0];
  while (starts.length) {
    const s = starts.pop(); const run = P[s] >= 0 ? [P[s]] : [];
    for (let n = s; ;) { run.push(n); if (!C[n].length) { break; } let m = C[n][0]; for (const c of C[n]) { if (R[c] > R[m]) { m = c; } } for (const c of C[n]) { if (c !== m) { starts.push(c); } } n = m; }
    const own = P[s] >= 0 ? run[1] : run[0]; if (R[own] < T.minR) { continue; }
    const st = T.step(R[own]); const keep = [];
    for (let i = 0; i < run.length; i++) { const rr = i === 0 && P[s] >= 0 ? R[run[1]] : R[run[i]]; if (i > 1 && rr < T.minR * 0.9) { break; } if (i < 2 || i % st === 0 || i === run.length - 1) { keep.push([run[i], rr]); } }
    if (keep.length < 2) { continue; }
    const sides = T.sides(R[own]); const wraps = Math.max(1, Math.round((TAU * R[own]) / tile[0])); const rs = keep.map((k) => k[1]);
    if (P[s] >= 0 && rs.length > 2) { rs[0] *= 1.5; rs[1] *= 1.12; }
    for (let k = 0; k < 2; k++) { for (let i = 1; i < rs.length - 1; i++) { rs[i] = rs[i] * 0.5 + (rs[i - 1] + rs[i + 1]) * 0.25; } }
    let f = [1, 0, 0]; let along = 0; const base = pos.length / 3; const ph = phase(own); const lobe = own * 0.37;
    keep.forEach(([n], i) => {
      const a = keep[Math.max(0, i - 1)][0]; const b = keep[Math.min(keep.length - 1, i + 1)][0]; const t = norm([X[b] - X[a], Y[b] - Y[a], Z[b] - Z[a]]);
      if (i === 0) { f = Math.abs(t[0]) > 0.9 ? [0, 0, 1] : [1, 0, 0]; } else { const p = keep[i - 1][0]; along += Math.hypot(X[n] - X[p], Y[n] - Y[p], Z[n] - Z[p]); }
      const k = dot(f, t); f = norm([f[0] - t[0] * k, f[1] - t[1] * k, f[2] - t[2] * k]); const g = cross(t, f); const li = light(X[n], Y[n], Z[n], (n * 0.618) % 1); const fl = flex(X[n], Y[n], Z[n]);
      const last = i === keep.length - 1; const rad = last ? rs[i] * 0.4 : rs[i];
      for (let s2 = 0; s2 <= sides; s2++) {
        const an = ((s2 % sides) / sides) * TAU; const c = Math.cos(an); const sn = Math.sin(an); const o = [f[0] * c + g[0] * sn, f[1] * c + g[1] * sn, f[2] * c + g[2] * sn];
        let rb = rad; if (rad > 0.06) { rb *= 1 + 0.08 * bumps(c * 2.2 + lobe, sn * 2.2, along * 0.8); } if (s === 0) { rb *= 1 + 0.24 * Math.exp(-Y[n] / 0.28) * Math.pow(Math.max(0, Math.cos(an * 5 + 1.1)), 2); }
        pos.push(X[n] + o[0] * rb, Y[n] + o[1] * rb, Z[n] + o[2] * rb); nor.push(...o, 0); uv.push((s2 / sides) * wraps, along / tile[1]); wind.push(ph, fl, 0, 0); for (let q = 0; q < 16; q++) { lit.push(li[q]); }
      }
      if (i > 0) { const r0 = base + (i - 1) * (sides + 1); const r1 = r0 + sides + 1; for (let s2 = 0; s2 < sides; s2++) { idx.push(r0 + s2, r0 + s2 + 1, r1 + s2, r0 + s2 + 1, r1 + s2 + 1, r1 + s2); } }
    });
  }

  // the cards
  const lp = []; const ln = []; const lu = []; const lw = []; const ll = []; const lc = []; const li = [];
  tree.cards.forEach((c, i) => {
    if (T.share < 1 && (i * 0.6180339) % 1 >= T.share) { return; }
    const s = c.s * T.grow * 0.5; const side = cross(c.a, c.n); const v0 = lp.length / 3; const col = c.cell % TWIG_COLS; const row = Math.floor(c.cell / TWIG_COLS); const at = light(c.x + c.n[0] * 0.1, c.y + c.n[1] * 0.1, c.z + c.n[2] * 0.1, (i * 0.618) % 1);
    for (let k = 0; k < T.rows; k++) {
      const v = k / (T.rows - 1); const t = (v * 2 - 1) * s; const lift = (T.rows > 2 ? 0.2 * s * (1 - (v * 2 - 1) ** 2) : 0) - 0.18 * s * v * v;
      for (const e of [-1, 1]) {
        const p = [c.x + c.a[0] * t + side[0] * e * s * 0.92 + c.n[0] * lift, c.y + c.a[1] * t + side[1] * e * s * 0.92 + c.n[1] * lift, c.z + c.a[2] * t + side[2] * e * s * 0.92 + c.n[2] * lift];
        lp.push(...p);
        // rounded by its clump and by the crown, a little its own
        const q = [(p[0] - c.c.x) / c.c.r, (p[1] - c.c.y) / c.c.r, (p[2] - c.c.z) / c.c.r]; const n = norm([0, 1, 2].map((j) => q[j] * 0.8 + c.out[j] * 0.22 + c.n[j] * 0.34 + (j === 1 ? 0.12 : 0))); ln.push(...n, 0);
        lu.push((col + (c.flip === e > 0 ? 0.004 : 0.996)) / TWIG_COLS, (row + 0.004 + 0.992 * v) / TWIG_ROWS);
        lw.push(phase("c" + c.ci), flex(c.x, c.y, c.z), v, c.phase);
        const l = T.rows > 2 ? light(p[0], p[1], p[2], (i * 0.618) % 1) : at; const deep = smooth(0.35, 1.15, Math.hypot(...q) + 0.25 * q[1]); for (let j = 0; j < 16; j++) { ll.push((l[j] * 0.6 + at[j] * 0.4) * (j < 15 ? 0.4 + 0.6 * deep : 0.3 + 0.7 * deep)); } // (between the clumps it is dark)
        const sun = at[15]; const y = clamp((c.y - tree.y0) / (tree.H - tree.y0), 0, 1);
        const g = c.tone * (0.88 + 0.16 * sun); lc.push((g * sp.tint[0] * (1 + 0.07 * c.warm + 0.07 * y)) / 1.6, (g * sp.tint[1] * (1 + 0.02 * c.warm + 0.02 * y)) / 1.6, (g * sp.tint[2] * (1 - 0.1 * c.warm - 0.05 * y)) / 1.6, 1);
      }
      if (k > 0) { const a = v0 + (k - 1) * 2; li.push(a, a + 1, a + 3, a, a + 3, a + 2); }
    }
  });
  const pack = (p, n, u, w, l, i, c) => ({
    position: new Float32Array(p), normal: Int8Array.from(n, (x) => Math.round(clamp(x, -1, 1) * 127)), uv: new Float32Array(u), wind: Uint8Array.from(w, (x, k) => bytes(k % 4 === 1 ? x / 1.1 : x)),
    light: Uint8Array.from(l, bytes), color: c ? Uint8Array.from(c, bytes) : null, index: p.length / 3 > 65535 ? new Uint32Array(i) : new Uint16Array(i),
  });
  return { bark: pack(pos, nor, uv, wind, lit, idx, null), leaves: pack(lp, ln, lu, lw, ll, li, lc), stats: { cards: lp.length / 3 / (T.rows * 2), clumps: tree.live.length, barkTris: idx.length / 3, leafTris: li.length / 3 } };
}

/* The twigs' picture -------------------------------------------------------------------------------- */
export const TWIG_COLS = 4; export const TWIG_ROWS = 2;
const CELL = 512;
// per kind: the leaf's own drawing (real-veg-tex.js), its length as a share of the twig, how many, how many side
// shoots; a chestnut's leaf is a hand of seven leaflets
const TWIGS = [
  { leaf: "plane", size: 0.215, n: 84, shoots: 8 }, { leaf: "lime", size: 0.15, n: 125, shoots: 9 },
  { leaf: "chestnut", size: 0.19, n: 34, shoots: 8, hand: 7 }, { leaf: "plane", size: 0.15, n: 130, shoots: 9 },
];
export function twigAtlas(seed = 1, size = CELL) {
  const W = TWIG_COLS * size; const H = TWIG_ROWS * size;
  const col = new Float32Array(W * H * 3); const alpha = new Float32Array(W * H); const nx = new Float32Array(W * H); const ny = new Float32Array(W * H); const tr = new Float32Array(W * H);
  const LS = 160; // a leaf's own square
  const over = (i, a, c, n, t) => { const k = 1 - a; for (let j = 0; j < 3; j++) { col[i * 3 + j] = col[i * 3 + j] * k + c[j] * a; } nx[i] = nx[i] * k + n[0] * a; ny[i] = ny[i] * k + n[1] * a; tr[i] = tr[i] * (1 - a * 0.65) * k + t * a; alpha[i] = alpha[i] * k + a; };
  for (let cell = 0; cell < TWIG_COLS * TWIG_ROWS; cell++) {
    const t = TWIGS[cell >> 1]; const r = rng(seed * 769 + cell * 101); const R1 = (k) => (r() * 2 - 1) * k;
    const ox = (cell % TWIG_COLS) * size; const oy = Math.floor(cell / TWIG_COLS) * size;
    const leaves = [0, 1, 2].map((v) => drawLeaf(t.leaf, v, LS, seed + v * 5, cell));
    // the shoots: the twig itself and its sides, as points with a direction
    const shoots = []; const curve = R1(0.12);
    const main = (k) => [0.5 + curve * Math.sin(k * 2.2), 0.01 + 0.8 * k];
    shoots.push({ at: main, len: 0.5, w: 0.0055 });
    for (let i = 0; i < t.shoots; i++) {
      const k = 0.01 + (0.8 * (i + 0.5 * r())) / t.shoots; const [x, y] = main(k); const a = (i % 2 ? 1 : -1) * (0.85 + 0.45 * r()) * (1 - 0.35 * k); const len = (0.45 - 0.2 * k) * (0.85 + 0.25 * r()); const b = R1(0.5);
      shoots.push({ at: (q) => [x + Math.sin(a + b * q) * len * q, y + Math.cos(a + b * q) * len * q], len, w: 0.004 });
    }
    const line = (f, w, shade) => { const n = Math.ceil(size * 1.2); for (let i = 0; i <= n; i++) { const k = i / n; const [x, y] = f(k); const rad = w * size * (1.15 - 0.75 * k); for (let py = Math.floor(y * size - rad - 1); py <= y * size + rad + 1; py++) { for (let px = Math.floor(x * size - rad - 1); px <= x * size + rad + 1; px++) { if (px < 1 || py < 0 || px >= size - 1 || py >= size) { continue; } const a = clamp(rad + 0.5 - Math.hypot(px + 0.5 - x * size, py + 0.5 - y * size), 0, 1); if (a > 0.02) { over((oy + py) * W + ox + px, a, [0.33 * shade, 0.3 * shade, 0.2 * shade], [clamp((px + 0.5 - x * size) / rad, -0.8, 0.8), 0], 0.04); } } } } };
    // the leaves, from the back to the front: the lower ones darker, for they lie in the shade of the rest
    const total = shoots.reduce((s, q) => s + q.len, 0); const list = [];
    for (let i = 0; i < t.n; i++) {
      let q = r() * total; let s = shoots[0]; for (const c of shoots) { s = c; if (q < c.len) { break; } q -= c.len; }
      const k = clamp(0.12 + 0.95 * Math.sqrt(r()), 0, 1); const [x, y] = s.at(k); const [x1, y1] = s.at(Math.min(1.02, k + 0.04)); const dir = Math.atan2(x1 - x, y1 - y);
      const a = k > 0.96 ? dir + R1(0.5) : dir + (r() < 0.5 ? -1 : 1) * (0.5 + 0.85 * r()); const s1 = t.size * (0.68 + 0.5 * r()); const pet = s1 * (t.hand ? 0.5 : 0.28);
      const m = s1 * (t.hand ? 0.95 : 0.6); list.push({ x: clamp(x + Math.sin(a) * pet * 0.6, m, 1 - m), y: clamp(y + Math.cos(a) * pet * 0.6, m * 0.6, 1 - m * 1.5), x0: x, y0: y, a, s: s1, z: r(), flat: 0.5 + 0.5 * Math.sqrt(r()), tip: 0.62 + 0.38 * r(), tilt: [R1(0.62), R1(0.62)], v: Math.floor(r() * 3), tone: 1 + R1(0.1), warm: R1(1) });
    }
    list.sort((p, q) => p.z - q.z);
    line(shoots[0].at, shoots[0].w, 0.8); shoots.slice(1).forEach((s) => line(s.at, s.w, 0.75));
    const blade = (L, leaf) => { // one blade: turned by a, foreshortened across (flat) and along (tip)
      const { S } = leaf; const ca = Math.cos(L.a); const sa = Math.sin(L.a); const reach = L.s * 1.05; const shade = 0.5 + 0.5 * smooth(0, 0.75, L.z);
      const x0 = Math.max(1, Math.floor((L.x - reach) * size)); const x1 = Math.min(size - 2, Math.ceil((L.x + reach) * size)); const yy0 = Math.max(0, Math.floor((L.y - reach) * size)); const yy1 = Math.min(size - 2, Math.ceil((L.y + reach) * size));
      for (let py = yy0; py <= yy1; py++) {
        for (let px = x0; px <= x1; px++) {
          const dx = (px + 0.5) / size - L.x; const dy = (py + 0.5) / size - L.y; const u = 0.5 + (dx * ca - dy * sa) / (L.s * L.flat); const v = (dx * sa + dy * ca) / (L.s * L.tip);
          if (u <= 0.01 || u >= 0.99 || v <= 0.01 || v >= 0.99) { continue; }
          const fx = u * S - 0.5; const fy = v * S - 0.5; const ix = clamp(Math.floor(fx), 0, S - 2); const iy = clamp(Math.floor(fy), 0, S - 2); const gx = clamp(fx - ix, 0, 1); const gy = clamp(fy - iy, 0, 1); const j = iy * S + ix;
          const bi = (arr, ch = 1, c = 0) => mix(mix(arr[j * ch + c], arr[(j + 1) * ch + c], gx), mix(arr[(j + S) * ch + c], arr[(j + S + 1) * ch + c], gx), gy);
          const a = bi(leaf.alpha); if (a < 0.02) { continue; }
          const hx = (leaf.height[j + 1] - leaf.height[j]) * 0.5; const hy = (leaf.height[j + S] - leaf.height[j]) * 0.5; const lx = L.tilt[0] - hx + (u - 0.5) * 0.9 * L.flat; const ly = L.tilt[1] - hy; // (a blade folds a little along its midrib)
          const k = shade * L.tone; over((oy + py) * W + ox + px, a, [bi(leaf.col, 3, 0) * k * (1 + 0.1 * L.warm), bi(leaf.col, 3, 1) * k * (1 + 0.03 * L.warm), bi(leaf.col, 3, 2) * k * (1 - 0.12 * L.warm)], [lx * ca + ly * sa, -lx * sa + ly * ca], bi(leaf.trans) * (0.55 + 0.45 * shade));
        }
      }
    };
    for (const L of list) {
      line((k) => [mix(L.x0, L.x, k), mix(L.y0, L.y, k)], 0.0022, 1);
      if (!t.hand) { blade(L, leaves[L.v]); continue; }
      for (const j of [0, 6, 1, 5, 2, 4, 3]) { const f = (j - 3) / 3; blade({ ...L, a: L.a + f * 1.75, s: L.s * (1.12 - 0.5 * Math.abs(f)), flat: 0.8 + 0.2 * L.flat, tip: L.tip * (0.9 + 0.1 * Math.cos(f)), tilt: [L.tilt[0] + R1(0.22), L.tilt[1] + R1(0.22)] }, leaves[L.v]); }
    }
  }
  // the mips: a texel's colour is its leaves' alone (weighted by alpha), its alpha brought back to each cell's coverage
  const share = (a, w, cx, cy, s, k = 1) => { let n = 0; for (let y = 0; y < s; y++) { for (let x = 0; x < s; x++) { if (a[(cy * s + y) * w + cx * s + x] * k >= 0.5) { n++; } } } return n / (s * s); };
  const cover = []; for (let c = 0; c < TWIG_COLS * TWIG_ROWS; c++) { cover.push(share(alpha, W, c % TWIG_COLS, Math.floor(c / TWIG_COLS), size)); }
  // (the accumulated colours are already weighted by alpha)
  const chain = [{ w: W, h: H, c: col, a: alpha, raw: alpha, n: [nx, ny, tr] }];
  while (chain[chain.length - 1].w > 1 || chain[chain.length - 1].h > 1) {
    const p = chain[chain.length - 1]; const w = Math.max(1, p.w >> 1); const h = Math.max(1, p.h >> 1); const c = new Float32Array(w * h * 3); const raw = new Float32Array(w * h); const n = [new Float32Array(w * h), new Float32Array(w * h), new Float32Array(w * h)];
    for (let y = 0; y < h; y++) { for (let x = 0; x < w; x++) { const o = y * w + x; for (let q = 0; q < 4; q++) { const j = Math.min(p.h - 1, y * 2 + (q >> 1)) * p.w + Math.min(p.w - 1, x * 2 + (q & 1)); raw[o] += p.raw[j] / 4; for (let k = 0; k < 3; k++) { c[o * 3 + k] += p.c[j * 3 + k] / 4; n[k][o] += p.n[k][j] / 4; } } } }
    const a = raw.slice(); const s = w / TWIG_COLS;
    if (s >= 2) { for (let q = 0; q < TWIG_COLS * TWIG_ROWS; q++) { const cx = q % TWIG_COLS; const cy = Math.floor(q / TWIG_COLS); let lo = 0.4; let hi = 5; for (let i = 0; i < 12; i++) { const m = (lo + hi) / 2; if (share(raw, w, cx, cy, s, m) < cover[q]) { lo = m; } else { hi = m; } } for (let y = 0; y < s; y++) { for (let x = 0; x < s; x++) { const o = (cy * s + y) * w + cx * s + x; a[o] = Math.min(1, raw[o] * hi); } } } }
    chain.push({ w, h, c, a, raw, n });
  }
  // an empty texel takes the colour of the coarser one over it
  for (let l = chain.length - 1; l >= 0; l--) {
    const m = chain[l]; const up = chain[l + 1];
    for (let y = 0; y < m.h; y++) { for (let x = 0; x < m.w; x++) { const i = y * m.w + x; const w = m.raw[i]; const j = up ? Math.min(up.h - 1, y >> 1) * up.w + Math.min(up.w - 1, x >> 1) : -1; const k = smooth(0.02, 0.3, w); const d = 1 / Math.max(w, 1e-4); for (let c = 0; c < 3; c++) { m.c[i * 3 + c] = mix(j < 0 ? m.c[i * 3 + c] * d : up.c[j * 3 + c], m.c[i * 3 + c] * d, j < 0 ? 1 : k); m.n[c][i] = mix(j < 0 ? 0 : up.n[c][j], m.n[c][i] * d, j < 0 ? 1 : k); } } }
  }
  const b = (v) => Math.round(clamp(v, 0, 1) * 255);
  const levels = []; const normal = [];
  for (const m of chain) {
    const d = new Uint8Array(m.w * m.h * 4); const n = new Uint8Array(m.w * m.h * 4);
    for (let i = 0; i < m.w * m.h; i++) { d[i * 4] = b(m.c[i * 3]); d[i * 4 + 1] = b(m.c[i * 3 + 1]); d[i * 4 + 2] = b(m.c[i * 3 + 2]); d[i * 4 + 3] = b(m.a[i]); n[i * 4] = b(m.n[0][i] * 0.5 + 0.5); n[i * 4 + 1] = b(m.n[1][i] * 0.5 + 0.5); n[i * 4 + 2] = b(m.n[2][i]); n[i * 4 + 3] = 255; }
    levels.push({ data: d, width: m.w, height: m.h }); normal.push({ data: n, width: m.w, height: m.h });
  }
  return { width: W, height: H, levels, normal, coverage: cover };
}
