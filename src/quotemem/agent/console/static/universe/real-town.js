/* QuoteMem memory universe: the real skin's town (imported by the real skin's modules only).

   The waterfront town round the plaza, made here in code: a street grid that bends a little the
   farther it runs, perimeter blocks of narrow houses on lots along every street (each its own
   colour, storeys, windows and roof), streets with kerbs, pavements, crossings, lamps and
   bollards. Four families of house share one grammar: plastered houses with shutters and tiled
   roofs, brick houses with sash windows and slate, stone houses with carved surrounds, balconies
   and mansards, and plain modern infill with flat roofs. Every surface comes from the texture
   arrays of real-town-tex.js; the shaders are in real-town-glsl.js.

   Detail falls with the distance from the plaza, fixed per house (nothing switches while the
   camera moves, so nothing pops): near houses are full geometry (window reveals, frames, sills,
   shutters, balconies, cornices, shop fronts with awnings and signs, dormers, chimneys), the
   ring beyond keeps its roofs and cornices but draws its windows by ray in the shader, and the
   far town is two instanced blocks per street side fading into the haze.

   townKit({plazaR, quayZ, quality, seed}) → the town as plain arrays (made in a worker, real-grow.js).
   createTown({site, plazaR, quayZ, sunDir, renderer, quality, seed, ownShadows, ...}, kit) → town:
     builds     with `sliced`, the steps that make its meshes, for the caller to run a few at a time
     group      the town (added to site; site-local metres, the plaza's centre at the origin,
                -z toward the water)
     treeSpots  [{x, z, r, kind}] where street trees, pocket parks and courtyards want trees
     frame(camera, reduced)  per frame: the camera for the window rooms (the boats rock unless
                reduced motion holds them still); with `ownShadows`, for a directional light
                only, renders the town's sun shadows again whenever the sun has moved
     stats()    {triangles, draws, lots, ms: {plan, build, textures, shadows}}
     dispose()
   planTown(opts) → the plan alone (blocks, lots, streets; plain data, no THREE objects). */

import * as THREE from "./three.js";
import { LAYER, TILE, LAYERS, townTextureData, railingData } from "./real-town-tex.js";
import * as G from "./real-town-glsl.js";

const now = () => (typeof performance !== "undefined" ? performance : Date).now();
export function townHash(str, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return h >>> 0;
}
function rngOf(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const pick = (r, list) => list[Math.floor(r() * list.length) % list.length];
const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

/* Palettes (sRGB hex, converted to linear when used) ------------------------------------------ */
const STUCCO = [0xd9a35a, 0xc9774a, 0xb8603f, 0xe8d2a6, 0xefcf86, 0xe09a7a, 0xd8a39a, 0xc9bca8,
  0xb9c0a4, 0xb3bfc4, 0xefe6d2, 0xd7b98e, 0xcf8e5c, 0xe3c07a];
const MODERN = [0xd8d1c4, 0xcfc5b4, 0xc2b9aa, 0xdfd2ba, 0xb8b5ab, 0xc9b49a];
const STONE = [0xe6dcc6, 0xd9ccb2, 0xcfc4b0, 0xe9e2d4];
const TRIM = [0xe4dac4, 0xeee8da, 0xd6c8ab, 0xc9bfae];
const SHUTTER = [0x3f5b40, 0x5e7660, 0x5a3c2a, 0x6b2c24, 0x56687a, 0x4b7772, 0x8a8f7a, 0x2f4a3a];
const FRAME = [0xebe7de, 0xe1d6bd, 0x2f3c31, 0x4b3628, 0x6e716f, 0xd9d2c4];
const DOOR = [0x4a2f22, 0x2e4434, 0x5e2722, 0x2a3346, 0x1f1f1f, 0x6b4a2c];
const AWNING = [0x9a2b22, 0x2e5c3b, 0x253b5c, 0x6a1f2b, 0xb3852f, 0xd8ccb2, 0x7a3f22, 0x3e4f4a];
const SIGN_BOARD = [0x1f2a24, 0x2a2420, 0x6b1f22, 0x1c2638, 0xe8e0cc, 0x30402f, 0x433024];
const ROOF_TILE = [0xffffff, 0xf2e4dc, 0xe8d7cc, 0xffe9d8, 0xd9bfae, 0xc7a593, 0xfff2e2, 0xe6c9b4];
const lin = (hex) => { const c = new THREE.Color(hex); return [c.r, c.g, c.b]; };
const packColor = (rgb) => Math.round(clamp(rgb[0], 0, 1) * 31) * 1024 + Math.round(clamp(rgb[1], 0, 1) * 31) * 32 + Math.round(clamp(rgb[2], 0, 1) * 31);
const shade = (rgb, k) => [rgb[0] * k, rgb[1] * k, rgb[2] * k];

// generic shop words only (no brands, no real places)
export const SIGNS = Object.freeze(["CAFÉ", "BAKERY", "BOOKS", "FLOWERS", "WINE BAR", "BISTRO", "PHARMACY",
  "GELATO", "DELI", "BARBER", "HARDWARE", "HOTEL", "OPTICIAN", "ANTIQUES", "TAILOR", "GROCER",
  "SEAFOOD", "TRATTORIA", "PÂTISSERIE", "GALLERY", "NEWSAGENT", "CHEESE", "TEA ROOM", "BICYCLES",
  "RECORDS", "OSTERIA", "BUTCHER", "STATIONERY", "CERAMICS", "LAUNDRY", "COFFEE", "FISHMONGER"]);

/* The plan ------------------------------------------------------------------------------------ */
// the same frame the plaza's place uses (real-env.js): the quay deck's back edge, the park round
// the plaza, the street grid's cell and its streets
export function townFrame({ plazaR, quayZ = -(plazaR + 4), block = 44, road = 12 }) {
  const zc = quayZ + 7.4;
  const parkX = 22 * Math.ceil((plazaR + 22) / 22) - 6;
  const parkZ = zc + block * Math.ceil((plazaR + 10 - zc) / block);
  return { zc, parkX, parkZ, block, road, quayZ };
}

// value noise for the street grid's bend (not periodic)
function vnoise2(x, y, s) {
  const h = (i, j) => { let k = Math.imul(i, 374761393) + Math.imul(j, 668265263) + Math.imul(s, 1442695041); k = Math.imul(k ^ (k >>> 13), 1274126177); return ((k ^ (k >>> 16)) >>> 0) / 4294967296; };
  const xi = Math.floor(x); const yi = Math.floor(y); const fx = x - xi; const fy = y - yi;
  const u = fx * fx * (3 - 2 * fx); const v = fy * fy * (3 - 2 * fy);
  const a = h(xi, yi); const b = h(xi + 1, yi); const c = h(xi, yi + 1); const d = h(xi + 1, yi + 1);
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
}

// a convex quad's edges moved inward by d[i] each, as the new corners
function insetQuad(c, d) {
  const n = c.length; const lines = [];
  const cx = c.reduce((s, p) => s + p[0], 0) / n; const cz = c.reduce((s, p) => s + p[1], 0) / n;
  for (let i = 0; i < n; i++) {
    const a = c[i]; const b = c[(i + 1) % n];
    let dx = b[0] - a[0]; let dz = b[1] - a[1]; const L = Math.hypot(dx, dz); dx /= L; dz /= L;
    let nx = -dz; let nz = dx; // a normal; turned to point inward
    if ((cx - a[0]) * nx + (cz - a[1]) * nz < 0) { nx = -nx; nz = -nz; }
    lines.push([a[0] + nx * d[i], a[1] + nz * d[i], dx, dz]);
  }
  const out = [];
  for (let i = 0; i < n; i++) {
    const l1 = lines[(i - 1 + n) % n]; const l2 = lines[i];
    const den = l1[2] * l2[3] - l1[3] * l2[2];
    if (Math.abs(den) < 1e-9) { out.push([l2[0], l2[1]]); continue; }
    const t = ((l2[0] - l1[0]) * l2[3] - (l2[1] - l1[1]) * l2[2]) / den;
    out.push([l1[0] + l1[2] * t, l1[1] + l1[3] * t]);
  }
  return out;
}

// two tall buildings break the roofline: a bell tower in a square, a domed church farther in
const LANDMARKS = [{ kind: "tower", at: [150, 250] }, { kind: "church", at: [-250, 560] }];
const FAMILY = ["stucco", "brick", "ashlar", "modern"];
function chooseFamily(r, dist, front, district) {
  const w = front === "water" ? [0.66, 0.1, 0.22, 0.02] : dist < 260 ? [0.56, 0.22, 0.18, 0.04] : [0.44, 0.24, 0.12, 0.2];
  const ww = w.slice(); if (district < 3 || dist >= 260) { ww[district] += 0.45; } // no modern quarter round the park
  const s = ww.reduce((a, b) => a + b, 0); let x = r() * s;
  for (let i = 0; i < 4; i++) { x -= ww[i]; if (x <= 0) { return FAMILY[i]; } }
  return "stucco";
}

// one house's design: everything the builders need, decided from its own random numbers
function designLot(r, { dist, front, district, W, d, corner, capH }) {
  const fam = chooseFamily(r, dist, front, district);
  const L = { family: fam, corner, seed: r() };
  if (fam === "stucco") {
    L.wallLayer = LAYER.plaster; L.wall = lin(pick(r, STUCCO));
    L.gH = 3.7 + r() * 0.5; L.sH = 3.1 + r() * 0.25; L.bay = 2.7 + r() * 0.7;
    L.ww = 1.0 + r() * 0.2; L.wh = 1.55 + r() * 0.25; L.sill = 0.9; L.rd = 0.24;
    L.shutters = r() < 0.75; L.surround = r() < 0.35; L.head = r() < 0.2 ? "cornice" : "none";
    L.roof = corner ? (r() < 0.6 ? "hip" : "flat") : r() < 0.88 ? "gable" : "flat";
    L.roofLayer = LAYER.tile; L.pitch = 0.36 + r() * 0.1; L.ov = 0.5; L.glaze = [2, 3];
    L.cornice = "eave";
  } else if (fam === "brick") {
    L.wallLayer = LAYER.brick; const k = 0.86 + r() * 0.2; L.wall = [k, k * (0.95 + r() * 0.08), k * (0.92 + r() * 0.1)];
    L.gH = 3.6 + r() * 0.4; L.sH = 3.0 + r() * 0.2; L.bay = 2.5 + r() * 0.5;
    L.ww = 0.95 + r() * 0.15; L.wh = 1.7 + r() * 0.2; L.sill = 0.85; L.rd = 0.2;
    L.shutters = r() < 0.08; L.surround = false; L.head = "lintel";
    L.roof = corner ? "hip" : r() < 0.82 ? "gable" : "flat";
    L.roofLayer = r() < 0.6 ? LAYER.slate : LAYER.tile; L.pitch = L.roofLayer === LAYER.slate ? 0.7 + r() * 0.12 : 0.55 + r() * 0.1; L.ov = 0.3; L.glaze = [2, 4];
    L.cornice = "band";
  } else if (fam === "ashlar") {
    L.wallLayer = LAYER.stone; L.wall = lin(pick(r, STONE));
    L.gH = 4.4 + r() * 0.6; L.sH = 3.5 + r() * 0.35; L.bay = 3.1 + r() * 0.6;
    L.ww = 1.2 + r() * 0.2; L.wh = 2.0 + r() * 0.3; L.sill = 0.85; L.rd = 0.3;
    L.shutters = r() < 0.2; L.surround = true; L.head = r() < 0.6 ? "pediment" : "cornice";
    L.roof = r() < 0.62 ? "mansard" : "flat"; L.roofLayer = LAYER.slate; L.pitch = 0.3; L.ov = 0.15; L.glaze = [2, 3];
    L.balcony = r() < 0.75 ? (r() < 0.5 ? "each" : "run") : "none"; L.cornice = "grand";
  } else {
    L.wallLayer = LAYER.plaster; L.wall = lin(pick(r, MODERN));
    L.gH = 4.0; L.sH = 3.05; L.bay = 3.4 + r() * 0.6;
    L.ww = 2.0 + r() * 0.4; L.wh = 1.6 + r() * 0.2; L.sill = 0.8; L.rd = 0.14;
    L.shutters = false; L.surround = false; L.head = "none"; L.roof = "flat"; L.roofLayer = LAYER.gravel;
    L.pitch = 0; L.ov = 0; L.glaze = [2, 1]; L.balcony = r() < 0.5 ? "run" : "none"; L.cornice = "coping";
  }
  if (!L.balcony) { L.balcony = r() < 0.22 ? "each" : "none"; }
  L.trim = lin(pick(r, TRIM)); L.shutter = lin(pick(r, SHUTTER)); L.frame = lin(fam === "modern" ? 0x3a3d40 : pick(r, FRAME));
  L.door = lin(pick(r, DOOR)); L.awning = lin(pick(r, AWNING)); L.board = lin(pick(r, SIGN_BOARD));
  L.roofTint = lin(pick(r, ROOF_TILE));
  L.grime = 0.45 + r() * 0.45;
  L.lit = 0.1 + r() * 0.22;
  // storeys: low by the water and the park, higher inland, a few tall ones far out; never above
  // the line from the plaza to an orbiting camera (the bowl), so the people stay in sight
  let n = front === "water" ? 4 + Math.floor(r() * 3) : dist < 300 ? 3 + Math.floor(r() * 3) : 4 + Math.floor(r() * 4);
  if (dist > 600 && r() < 0.015) { n = 9 + Math.floor(r() * 7); L.family = "modern"; L.roof = "flat"; L.roofLayer = LAYER.gravel; L.wallLayer = LAYER.plaster; L.wall = lin(pick(r, MODERN)); L.ww = 2.0; L.bay = 3.6; L.shutters = false; L.surround = false; L.head = "none"; L.cornice = "coping"; L.glaze = [2, 1]; }
  const roofRise = (roofType) => (roofType === "gable" ? (d / 2) * Math.tan(L.pitch) : roofType === "hip" ? Math.min(W, d) * 0.4 * Math.tan(L.pitch) : roofType === "mansard" ? 3.4 : 1.0);
  // fit under the bowl: a gentler pitch first, then one storey fewer; a mansard too tall for the
  // spot becomes a slate roof of the same house; a flat roof only as the last resort
  const n0 = n;
  const fit = () => {
    const pitched = L.roof === "gable" || L.roof === "hip";
    for (;;) {
      const H = L.gH + (n - 1) * L.sH + 0.6;
      if (H + roofRise(L.roof) <= capH) { return true; }
      if (pitched && L.pitch > 0.3) {
        const room = capH - H; const span = L.roof === "gable" ? d / 2 : Math.min(W, d) * 0.4;
        const p = Math.atan(Math.max(0, room) / span);
        if (p >= 0.3) { L.pitch = Math.min(L.pitch, p); return true; }
      }
      if (n <= 1) { return false; }
      n -= 1;
    }
  };
  let fits = fit();
  if (L.roof === "mansard" && (!fits || n < n0)) { n = n0; L.roof = corner ? "hip" : "gable"; L.roofLayer = LAYER.slate; L.pitch = 0.6; fits = fit(); }
  if (!fits && L.roof !== "flat") { L.roof = "flat"; L.roofLayer = LAYER.gravel; }
  if (n <= 1 && L.gH + 0.6 + 1.0 > capH) { L.gH = Math.max(3.2, capH - 1.6); }
  L.storeys = n;
  L.H = L.gH + (n - 1) * L.sH + 0.6; // the wall's top: the last storey and a frieze
  L.rise = roofRise(L.roof);
  return L;
}

export function planTown(opts) {
  const t0 = now();
  const { plazaR, cityX = 1800, cityZ = 1500, seed = 1, nearR = 165, midR = 520 } = opts;
  const F = townFrame(opts);
  const { zc, parkX, parkZ, block: B, road: R } = F;
  const sidewalk = 2.4;
  const warp = (x, z) => {
    const dist = Math.hypot(x, z);
    const a = smooth(220, 900, dist) * 16;
    const wz = smooth(0, 70, z - zc);
    return [x + a * (vnoise2(x / 330, z / 330, seed + 1) - 0.5) * 2, z + a * wz * (vnoise2(x / 330, z / 330, seed + 2) - 0.5) * 2];
  };
  const blocks = []; const lots = []; const treeSpots = []; const far = [];
  // the bowl: no roof above the line from the plaza to an orbiting camera (a little higher along the water, which the camera looks past)
  const capOf = (dist, water = false) => (water ? 0.3 * Math.max(0, dist - 20) + 3.0 : 0.24 * Math.max(0, dist - 20) + 2.5);
  for (let j = 0; zc + j * B < cityZ; j++) {
    for (let k = -Math.ceil((cityX + parkX) / B); parkX + k * B < cityX; k++) {
      const x0 = parkX + k * B + R; const x1 = parkX + (k + 1) * B;
      const z0 = zc + j * B + R; const z1 = zc + (j + 1) * B;
      if (x1 > -parkX && x0 < parkX && z0 < parkZ) { continue; } // the plaza's park
      const r = rngOf(townHash(`block:${j}:${k}`, seed));
      const cx = (x0 + x1) / 2; const cz = (z0 + z1) / 2;
      const dist = Math.hypot(cx, cz);
      // corners counter-clockwise seen from above: edge 0 the x0 side, 1 the inland side, 2 the x1 side, 3 the side toward the water
      const corners = [[x0, z0], [x0, z1], [x1, z1], [x1, z0]].map(([x, z]) => warp(x, z));
      const minD = Math.min(...corners.map(([x, z]) => Math.hypot(x, z)));
      const cellOf = (x, z) => [Math.floor((z - zc) / B), Math.floor((x - parkX) / B)];
      const landmark = LANDMARKS.find((lm) => { const [lj, lk] = cellOf(lm.at[0], lm.at[1]); return lj === j && lk === k; });
      const kind = landmark ? "landmark" : j > 0 && dist > 140 && r() < 0.075 ? "park" : "built";
      const district = Math.floor(vnoise2(cx / 260, cz / 260, seed + 9) * 3.99);
      const blk = { j, k, corners, dist, minD, kind, tier: minD < nearR ? 0 : minD < midR ? 1 : 2, edges: [] };
      blocks.push(blk);
      if (landmark) { blk.landmark = landmark.kind; }
      if (kind === "park" || kind === "landmark") {
        const q = insetQuad(corners, [3, 3, 3, 3]);
        if (landmark) { q.forEach(([x, z]) => treeSpots.push({ x, z, r: 0.8, kind: "square" })); }
        for (let i = 0; i < (landmark ? 0 : 10); i++) {
          const a = r(); const b = r();
          const x = lerp(lerp(q[0][0], q[1][0], a), lerp(q[3][0], q[2][0], a), b); const z = lerp(lerp(q[0][1], q[1][1], a), lerp(q[3][1], q[2][1], a), b);
          treeSpots.push({ x, z, r: 0.85 + r() * 0.5, kind: "park" });
        }
        continue;
      }
      // the building line: the sidewalk's width in from the kerb (a wide promenade by the water)
      const sw = [sidewalk, sidewalk, sidewalk, j === 0 ? 4.6 : sidewalk];
      const outer = insetQuad(corners, sw);
      const side = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
      const minSide = Math.min(side(outer[0], outer[1]), side(outer[1], outer[2]), side(outer[2], outer[3]), side(outer[3], outer[0]));
      const depth = Math.min(10 + r() * 5, minSide / 2 - 1.5);
      const inner = insetQuad(outer, [depth, depth, depth, depth]);
      blk.outer = outer; blk.inner = inner; blk.depth = depth;
      // what each street side faces: the water, the park, or another street
      const faces = (i) => {
        if (i === 3) { return j === 0 ? "water" : x1 > -parkX - R && x0 < parkX + R && z0 - R <= parkZ + 1 ? "park" : "street"; }
        if (i === 2 && Math.abs(x1 + parkX + R) < 1 && z0 < parkZ) { return "park"; }
        if (i === 0 && Math.abs(x0 - parkX - R) < 1 && z0 < parkZ) { return "park"; }
        return "street";
      };
      if (blk.tier === 2) {
        // the far town: two or three runs of houses per street side, as plain blocks
        for (let i = 0; i < 4; i++) {
          const a = outer[i]; const b = outer[(i + 1) % 4];
          const L = side(a, b); const n = Math.max(1, Math.round(L / (14 + r() * 10)));
          const ux = (b[0] - a[0]) / L; const uz = (b[1] - a[1]) / L;
          const trim = i % 2 ? Math.min(0.45, depth / L) : 0; // odd sides stop short of the corners the even sides fill
          for (let s = 0; s < n; s++) {
            const t0s = lerp(trim, 1 - trim, s / n); const t1s = lerp(trim, 1 - trim, (s + 1) / n);
            const pa = [lerp(a[0], b[0], t0s), lerp(a[1], b[1], t0s)]; const pb = [lerp(a[0], b[0], t1s), lerp(a[1], b[1], t1s)];
            const rr = rngOf(townHash(`far:${j}:${k}:${i}:${s}`, seed));
            const L2 = designLot(rr, { dist, front: faces(i), district, W: L / n, d: depth, corner: false, capH: capOf(dist) });
            far.push({ a: pa, b: pb, ux, uz, d: depth, design: L2, front: faces(i) });
          }
        }
        // courtyard trees
        continue;
      }
      // lots: a corner house at each corner, a row of narrow houses between them
      const edgeInfo = [];
      for (let i = 0; i < 4; i++) {
        const a = outer[i]; const b = outer[(i + 1) % 4]; const L = side(a, b);
        const ux = (b[0] - a[0]) / L; const uz = (b[1] - a[1]) / L;
        let nx = -uz; let nz = ux; // the outward normal (U x up)
        const ccx = (outer[0][0] + outer[2][0]) / 2; const ccz = (outer[0][1] + outer[2][1]) / 2;
        const outward = (a[0] - ccx) * nx + (a[1] - ccz) * nz > 0;
        if (!outward) { nx = -nx; nz = -nz; }
        const s0 = (inner[i][0] - a[0]) * ux + (inner[i][1] - a[1]) * uz;
        const s1 = (inner[(i + 1) % 4][0] - a[0]) * ux + (inner[(i + 1) % 4][1] - a[1]) * uz;
        edgeInfo.push({ a, b, L, ux, uz, nx, nz, s0, s1, front: faces(i) });
      }
      blk.edges = edgeInfo;

      for (let i = 0; i < 4; i++) {
        const e = edgeInfo[i];
        // the middle lots
        const span = e.s1 - e.s0;
        if (span > 3) {
          const widths = []; let left = span;
          while (left > 0) {
            let w = (e.front === "water" ? 7 : 6.2) + r() * 6.5;
            if (left - w < 5.5) { w = left; }
            widths.push(w); left -= w;
          }
          let s = e.s0;
          for (const w of widths) {
            const lr = rngOf(townHash(`lot:${j}:${k}:${i}:${Math.round(s * 10)}`, seed));
            const ox = e.a[0] + e.ux * s; const oz = e.a[1] + e.uz * s;
            const ld = Math.hypot(ox + e.ux * w / 2, oz + e.uz * w / 2);
            const design = designLot(lr, { dist: ld, front: e.front, district, W: w, d: depth, corner: false, capH: Math.min(capOf(Math.hypot(ox, oz), e.front === "water"), capOf(Math.hypot(ox + e.ux * w, oz + e.uz * w), e.front === "water")) });
            const tier = Math.min(Math.hypot(ox, oz), Math.hypot(ox + e.ux * w, oz + e.uz * w)) < nearR ? 0 : 1;
            lots.push({ kind: "row", tier, block: blocks.length - 1, edge: i, ox, oz, ux: e.ux, uz: e.uz, W: w, d: depth, front: e.front, design, dist: ld, id: lots.length });
            s += w;
          }
        }
        // the corner house at corner i: the end of edge i-1 and the start of edge i
        const p = edgeInfo[(i + 3) % 4]; const c = outer[i];
        const cr = rngOf(townHash(`corner:${j}:${k}:${i}`, seed));
        const poly = [[p.a[0] + p.ux * p.s1, p.a[1] + p.uz * p.s1], c, [e.a[0] + e.ux * e.s0, e.a[1] + e.uz * e.s0], inner[i]];
        const ld = Math.hypot(c[0], c[1]);
        const front = e.front === "water" || p.front === "water" ? "water" : e.front === "park" || p.front === "park" ? "park" : "street";
        const design = designLot(cr, { dist: ld, front, district, W: depth, d: depth, corner: true, capH: capOf(Math.min(...poly.map(([x, z]) => Math.hypot(x, z))), front === "water") });
        const tier = Math.min(...poly.map(([x, z]) => Math.hypot(x, z))) < nearR ? 0 : 1;
        lots.push({ kind: "corner", tier, block: blocks.length - 1, corner: i, poly, edgeA: (i + 3) % 4, edgeB: i, front, design, dist: ld, id: lots.length });
      }
      // trees in the courtyard when it is big enough
      const cw = Math.min(side(inner[0], inner[1]), side(inner[1], inner[2]));
      if (cw > 9 && blk.tier <= 1) {
        const ccx = (inner[0][0] + inner[2][0]) / 2; const ccz = (inner[0][1] + inner[2][1]) / 2;
        const n = 1 + Math.floor(r() * 2);
        for (let t = 0; t < n; t++) { treeSpots.push({ x: ccx + (r() - 0.5) * cw * 0.4, z: ccz + (r() - 0.5) * cw * 0.4, r: 0.7 + r() * 0.4, kind: "court" }); }
      }
    }
  }
  // street trees: along the waterfront street and down every fifth avenue (on the sidewalk)
  for (let x = parkX + 8; x < cityX; x += 10) {
    for (const sx of [-1, 1]) {
      const [wx, wz] = warp(sx * x, zc + R + 1.3);
      treeSpots.push({ x: wx, z: wz, r: 0.9, kind: "street" });
    }
  }
  for (let k = 0; parkX + k * B < cityX; k += 5) {
    for (const sx of [-1, 1]) {
      const x = sx * (parkX + k * B + R + 1.2);
      for (let z = zc + R + 6; z < cityZ; z += 11) {
        if (Math.abs(x) <= parkX + 2 && z <= parkZ) { continue; }
        const onCross = ((((z - zc) / B) % 1) + 1) % 1 < (R + 2) / B;
        if (onCross) { continue; }
        const [wx, wz] = warp(x, z);
        treeSpots.push({ x: wx, z: wz, r: 0.85, kind: "street" });
      }
    }
  }
  return { frame: F, warp, blocks, lots, far, treeSpots, cityX, cityZ, sidewalk, nearR, midR, seed, ms: now() - t0 };
}

/* Geometry builders ----------------------------------------------------------------------------- */
const BASE_ATTRS = { position: 3, normal: 3, aUvM: 2, color: 3, aMat: 4, aAO: 1 };
class Geo {
  constructor(extra = {}) {
    this.spec = { ...BASE_ATTRS, ...extra };
    this.n = 0; this.ni = 0; this.cap = 4096; this.icap = 8192;
    this.a = {}; for (const k in this.spec) { this.a[k] = new Float32Array(this.cap * this.spec[k]); }
    this.idx = new Uint32Array(this.icap);
    this.col = [1, 1, 1]; this.mat = [0, 0, 0, 0]; this.ext = {};
    for (const k in extra) { this.ext[k] = new Array(extra[k]).fill(0); }
  }
  ensure(nv, ni) {
    if (this.n + nv > this.cap) {
      while (this.n + nv > this.cap) { this.cap *= 2; }
      for (const k in this.spec) { const b = new Float32Array(this.cap * this.spec[k]); b.set(this.a[k]); this.a[k] = b; }
    }
    if (this.ni + ni > this.icap) { while (this.ni + ni > this.icap) { this.icap *= 2; } const b = new Uint32Array(this.icap); b.set(this.idx); this.idx = b; }
  }
  vert(p, n, u, v, ao) {
    const i = this.n++; const a = this.a;
    a.position[i * 3] = p[0]; a.position[i * 3 + 1] = p[1]; a.position[i * 3 + 2] = p[2];
    a.normal[i * 3] = n[0]; a.normal[i * 3 + 1] = n[1]; a.normal[i * 3 + 2] = n[2];
    a.aUvM[i * 2] = u; a.aUvM[i * 2 + 1] = v;
    a.color[i * 3] = this.col[0]; a.color[i * 3 + 1] = this.col[1]; a.color[i * 3 + 2] = this.col[2];
    a.aMat[i * 4] = this.mat[0]; a.aMat[i * 4 + 1] = this.mat[1]; a.aMat[i * 4 + 2] = this.mat[2]; a.aMat[i * 4 + 3] = this.mat[3];
    a.aAO[i] = ao;
    for (const k in this.ext) { const s = this.spec[k]; const e = this.ext[k]; for (let c = 0; c < s; c++) { a[k][i * s + c] = e[c]; } }
    return i;
  }
  // a quad p0..p3 counter-clockwise seen from its front; uv: 8 numbers; ao: 4 numbers
  // want: a direction the front should face (the winding is turned round if it does not)
  quad(p0, p1, p2, p3, uv, ao = ONE4, want = null) {
    const ax = p2[0] - p0[0]; const ay = p2[1] - p0[1]; const az = p2[2] - p0[2];
    const bx = p3[0] - p1[0]; const by = p3[1] - p1[1]; const bz = p3[2] - p1[2];
    let nx = ay * bz - az * by; let ny = az * bx - ax * bz; let nz = ax * by - ay * bx;
    if (want && nx * want[0] + ny * want[1] + nz * want[2] < 0) {
      return this.quad(p0, p3, p2, p1, [uv[0], uv[1], uv[6], uv[7], uv[4], uv[5], uv[2], uv[3]], [ao[0], ao[3], ao[2], ao[1]]);
    }
    const l = Math.hypot(nx, ny, nz) || 1; nx /= l; ny /= l; nz /= l;
    const n = [nx, ny, nz];
    this.ensure(4, 6);
    const i0 = this.vert(p0, n, uv[0], uv[1], ao[0]); this.vert(p1, n, uv[2], uv[3], ao[1]);
    this.vert(p2, n, uv[4], uv[5], ao[2]); this.vert(p3, n, uv[6], uv[7], ao[3]);
    const I = this.idx; const k = this.ni;
    I[k] = i0; I[k + 1] = i0 + 1; I[k + 2] = i0 + 2; I[k + 3] = i0; I[k + 4] = i0 + 2; I[k + 5] = i0 + 3; this.ni += 6;
  }
  // a convex polygon (fan), its normal from Newell's method; flip: reverse the winding
  poly(pts, uvs, ao = 1, want = null) {
    let nx = 0; let ny = 0; let nz = 0;
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i]; const b = pts[(i + 1) % pts.length];
      nx += (a[1] - b[1]) * (a[2] + b[2]); ny += (a[2] - b[2]) * (a[0] + b[0]); nz += (a[0] - b[0]) * (a[1] + b[1]);
    }
    if (want && nx * want[0] + ny * want[1] + nz * want[2] < 0) { pts = pts.slice().reverse(); uvs = uvs.slice().reverse(); nx = -nx; ny = -ny; nz = -nz; }
    const l = Math.hypot(nx, ny, nz) || 1; const n = [nx / l, ny / l, nz / l];
    this.ensure(pts.length, (pts.length - 2) * 3);
    const i0 = this.n;
    pts.forEach((p, i) => this.vert(p, n, uvs[i][0], uvs[i][1], Array.isArray(ao) ? ao[i] : ao));
    for (let i = 1; i < pts.length - 1; i++) { this.idx[this.ni++] = i0; this.idx[this.ni++] = i0 + i; this.idx[this.ni++] = i0 + i + 1; }
  }
  get triangles() { return this.ni / 3; }
  geometry() {
    const g = new THREE.BufferGeometry();
    for (const k in this.spec) { g.setAttribute(k, new THREE.BufferAttribute(this.a[k].slice(0, this.n * this.spec[k]), this.spec[k])); }
    g.setIndex(new THREE.BufferAttribute(this.idx.slice(0, this.ni), 1));
    g.computeBoundingSphere(); g.computeBoundingBox();
    return g;
  }
}
const ONE4 = [1, 1, 1, 1];
const UPW = [0, 1, 0];

// a facade's frame: origin (ground, left end), U along it, N out of it (U x up), base height y0
const fr = (ox, oz, ux, uz, y0) => ({ ox, oz, ux, uz, nx: -uz, nz: ux, y0 });
const P = (f, u, v, w) => [f.ox + f.ux * u + f.nx * w, f.y0 + v, f.oz + f.uz * u + f.nz * w];
const shiftF = (f, du, dw) => ({ ...f, ox: f.ox + f.ux * du + f.nx * dw, oz: f.oz + f.uz * du + f.nz * dw });

// an axis box in a facade's frame; faces: 1 front 2 back 4 right 8 left 16 top 32 bottom
function boxF(g, f, u0, u1, v0, v1, w0, w1, faces = 63, aoB = 1, aoT = 1) {
  const A = [aoB, aoB, aoT, aoT];
  if (faces & 1) { g.quad(P(f, u0, v0, w1), P(f, u1, v0, w1), P(f, u1, v1, w1), P(f, u0, v1, w1), [u0, v0, u1, v0, u1, v1, u0, v1], A); }
  if (faces & 2) { g.quad(P(f, u1, v0, w0), P(f, u0, v0, w0), P(f, u0, v1, w0), P(f, u1, v1, w0), [-u1, v0, -u0, v0, -u0, v1, -u1, v1], A); }
  if (faces & 4) { g.quad(P(f, u1, v0, w1), P(f, u1, v0, w0), P(f, u1, v1, w0), P(f, u1, v1, w1), [-w1, v0, -w0, v0, -w0, v1, -w1, v1], A); }
  if (faces & 8) { g.quad(P(f, u0, v0, w0), P(f, u0, v0, w1), P(f, u0, v1, w1), P(f, u0, v1, w0), [w0, v0, w1, v0, w1, v1, w0, v1], A); }
  if (faces & 16) { g.quad(P(f, u0, v1, w1), P(f, u1, v1, w1), P(f, u1, v1, w0), P(f, u0, v1, w0), [u0, -w1, u1, -w1, u1, -w0, u0, -w0], [aoT, aoT, aoT, aoT]); }
  if (faces & 32) { g.quad(P(f, u0, v0, w0), P(f, u1, v0, w0), P(f, u1, v0, w1), P(f, u0, v0, w1), [u0, w0, u1, w0, u1, w1, u0, w1], [aoB, aoB, aoB, aoB]); }
}
// a profile (pairs of [w, v] from the wall outward and back) run along u0..u1, ends capped
function profileF(g, f, u0, u1, v0, prof, ao = 1) {
  for (let i = 0; i < prof.length - 1; i++) {
    const [wa, va] = prof[i]; const [wb, vb] = prof[i + 1];
    if (wa === wb && va === vb) { continue; }
    const d = Math.hypot(wb - wa, vb - va);
    // seen from outside: going outward/up along the profile, U to the right
    g.quad(P(f, u0, v0 + va, wa), P(f, u1, v0 + va, wa), P(f, u1, v0 + vb, wb), P(f, u0, v0 + vb, wb), [u0, 0, u1, 0, u1, d, u0, d], [ao, ao, ao, ao]);
  }
  const cap = (u, want) => {
    const pts = prof.map(([w, v]) => P(f, u, v0 + v, w));
    g.poly(pts, prof.map(([w, v]) => [w, v]), ao, want);
  };
  cap(u0, [-f.ux, 0, -f.uz]); cap(u1, [f.ux, 0, f.uz]);
}

/* The town's builder -------------------------------------------------------------------------- */
const SOLID_FLAG = { wall: 3, lamp: 2, stripe: 1, paint: 4, glassy: 6, clean: 7 };

function buildTown(plan, { signCount = SIGNS.length } = {}) {
  const solid = new Geo();                                   // near geometry, roofs, streets
  const facade = new Geo({ aF0: 4, aF1: 4, aF2: 4, aF3: 4, aTan: 3 }); // flat facades (windows in the shader)
  const glass = new Geo({ aWin: 4, aWin2: 4, aTan: 3 });     // the near windows' panes
  const rail = new Geo();                                    // iron railings (alpha tested)
  const sign = new Geo();                                    // shop signs (the sign atlas)
  const counts = { lots: 0, near: 0, mid: 0, far: plan.far.length, windows: 0, shops: 0, balconies: 0, dormers: 0, chimneys: 0 };
  const Y0 = 0.11; // the pavement's top: houses stand on it
  const setM = (g, layer, metal = 0, grime = 0, flag = 0) => { g.mat = [layer, metal, grime, flag]; };

  /* windows, doors and shop fronts of the near houses ---------------------------------------- */
  function pane(f, u0, u1, v0, v1, w, o) {
    glass.col = o.bars || [0.9, 0.9, 0.88];
    glass.mat = [LAYER.paint, 0, 0, 0];
    glass.ext.aWin = [u1 - u0, v1 - v0, o.sill, o.seed];
    glass.ext.aWin2 = [o.lit ? 1 : 0, o.shop ? 1 : 0, o.cols || 1, o.rows || 1];
    glass.ext.aTan = [f.ux, 0, f.uz];
    glass.quad(P(f, u0, v0, w), P(f, u1, v0, w), P(f, u1, v1, w), P(f, u0, v1, w), [0, 0, u1 - u0, 0, u1 - u0, v1 - v0, 0, v1 - v0], [0.9, 0.9, 0.9, 0.9]);
    counts.windows += 1;
  }
  function reveal(f, o, rd, L) {
    setM(solid, o.revealLayer ?? L.wallLayer, 0, L.grime * 0.4, SOLID_FLAG.wall); solid.col = o.revealCol || L.wall;
    const { u0, u1, v0, v1 } = o; const ai = 0.55; const ao = 0.86;
    solid.quad(P(f, u0, v0, 0), P(f, u0, v0, -rd), P(f, u0, v1, -rd), P(f, u0, v1, 0), [0, v0, rd, v0, rd, v1, 0, v1], [ao, ai, ai, ao]);
    solid.quad(P(f, u1, v0, -rd), P(f, u1, v0, 0), P(f, u1, v1, 0), P(f, u1, v1, -rd), [rd, v0, 0, v0, 0, v1, rd, v1], [ai, ao, ao, ai]);
    solid.quad(P(f, u0, v1, -rd), P(f, u1, v1, -rd), P(f, u1, v1, 0), P(f, u0, v1, 0), [u0, rd, u1, rd, u1, 0, u0, 0], [ai * 0.9, ai * 0.9, ao * 0.9, ao * 0.9]);
    if (!o.noBottom) { solid.quad(P(f, u0, v0, 0), P(f, u1, v0, 0), P(f, u1, v0, -rd), P(f, u0, v0, -rd), [u0, 0, u1, 0, u1, rd, u0, rd], [ao, ao, ai, ai]); }
  }
  // a window frame (outer ring, a centre post and a transom) and its pane(s) at depth wf
  function frameAndPane(f, o, wf, L, { mullion = true, transom = 0, cols = 1, rows = 1, lit = false, shop = false, sill = 0.9, seed = 0 }) {
    const ft = shop ? 0.09 : 0.065; const fd = 0.06;
    setM(solid, LAYER.paint, 0, 0.15, SOLID_FLAG.glassy); solid.col = o.frameCol || L.frame;
    const { u0, u1, v0, v1 } = o;
    boxF(solid, f, u0, u0 + ft, v0, v1, wf - fd, wf, 1 | 4, 0.75, 0.85);
    boxF(solid, f, u1 - ft, u1, v0, v1, wf - fd, wf, 1 | 8, 0.75, 0.85);
    boxF(solid, f, u0 + ft, u1 - ft, v0, v0 + ft, wf - fd, wf, 1 | 16, 0.75, 0.8);
    boxF(solid, f, u0 + ft, u1 - ft, v1 - ft, v1, wf - fd, wf, 1 | 32, 0.8, 0.85);
    const mid = (u0 + u1) / 2;
    const tv = transom ? v0 + (v1 - v0) * transom : null;
    if (mullion) { boxF(solid, f, mid - 0.035, mid + 0.035, v0 + ft, (tv ?? v1 - ft), wf - fd, wf + 0.005, 1 | 4 | 8, 0.8, 0.85); }
    if (tv) { boxF(solid, f, u0 + ft, u1 - ft, tv - 0.03, tv + 0.03, wf - fd, wf + 0.005, 1 | 16 | 32, 0.8, 0.85); }
    const pw = { bars: solid.col, sill, seed, lit, shop, cols, rows };
    const gz = wf - fd * 0.6;
    if (mullion && !tv) {
      pane(f, u0 + ft, mid - 0.035, v0 + ft, v1 - ft, gz, { ...pw, cols: Math.max(1, cols - 1) });
      pane(f, mid + 0.035, u1 - ft, v0 + ft, v1 - ft, gz, { ...pw, cols: Math.max(1, cols - 1), seed: seed + 0.001 });
    } else if (tv) {
      if (mullion) {
        pane(f, u0 + ft, mid - 0.035, v0 + ft, tv - 0.03, gz, { ...pw, cols: Math.max(1, cols - 1) });
        pane(f, mid + 0.035, u1 - ft, v0 + ft, tv - 0.03, gz, { ...pw, cols: Math.max(1, cols - 1), seed: seed + 0.001 });
      } else { pane(f, u0 + ft, u1 - ft, v0 + ft, tv - 0.03, gz, pw); }
      pane(f, u0 + ft, u1 - ft, tv + 0.03, v1 - ft, gz, { ...pw, cols: cols, rows: 1, sill: sill + (tv - v0), seed: seed + 0.002 });
    } else { pane(f, u0 + ft, u1 - ft, v0 + ft, v1 - ft, gz, pw); }
  }
  function windowNear(f, o, L, st) {
    const rd = L.rd;
    reveal(f, o, rd, L);
    const closed = L.shutters && o.seed < 0.12;
    if (closed) {
      setM(solid, LAYER.louvre, 0, 0.2, 0); solid.col = L.shutter;
      boxF(solid, f, o.u0, o.u1, o.v0, o.v1, -rd + 0.02, -rd + 0.07, 1, 0.8, 0.85);
    } else {
      const g = L.family === "brick" ? { mullion: false, transom: 0.5, cols: 3, rows: 2 }
        : L.family === "modern" ? { mullion: false, transom: 0, cols: 1, rows: 1 }
          : L.family === "ashlar" ? { mullion: true, transom: 0.76, cols: 3, rows: 3 }
            : { mullion: true, transom: 0, cols: 2, rows: 3 };
      frameAndPane(f, o, -rd + 0.08, L, { ...g, lit: o.lit, sill: o.sillY, seed: o.seed });
    }
    // the sill
    if (!o.french) {
      setM(solid, L.family === "brick" || L.family === "ashlar" ? LAYER.stone : L.wallLayer, 0, L.grime * 0.5, 0);
      solid.col = L.family === "stucco" ? shade(L.trim, 0.98) : L.trim;
      boxF(solid, f, o.u0 - 0.08, o.u1 + 0.08, o.v0 - 0.07, o.v0, -rd + 0.06, 0.07, 1 | 4 | 8 | 16 | 32, 0.8, 1);
    }
    // a flower box on some sills (geraniums, greenery)
    if (!o.french && !closed && st >= 1 && L.family !== "modern" && o.seed > 0.62) {
      setM(solid, LAYER.tile, 0, 0.6, 0); solid.col = [0.95, 0.7, 0.55];
      boxF(solid, f, o.u0 + 0.04, o.u1 - 0.04, o.v0, o.v0 + 0.17, 0.08, 0.27, 63 ^ 32, 0.75, 0.9);
      const k = (o.seed * 7.3) % 1;
      setM(solid, LAYER.garden, 0, 0, 0); solid.col = k < 0.45 ? [1.0, 1.05, 0.9] : [1.25, 1.1, 1.0];
      boxF(solid, f, o.u0 + 0.02, o.u1 - 0.02, o.v0 + 0.17, o.v0 + 0.36, 0.06, 0.31, 63 ^ 32 ^ 2, 0.7, 0.95);
      if (k > 0.3) {
        setM(solid, LAYER.fabric, 0, 0, 0); solid.col = k < 0.6 ? [0.62, 0.06, 0.05] : k < 0.8 ? [0.75, 0.25, 0.45] : [0.85, 0.8, 0.72];
        for (let u = o.u0 + 0.1; u < o.u1 - 0.12; u += 0.19) { boxF(solid, f, u, u + 0.09, o.v0 + 0.3, o.v0 + 0.4, 0.14 + ((u * 13) % 0.1), 0.24 + ((u * 13) % 0.1), 1 | 16 | 4 | 8, 0.85, 1); }
      }
    }
    // the surround and the head
    if (L.surround) {
      setM(solid, L.family === "ashlar" ? LAYER.stone : L.wallLayer, 0, L.grime * 0.5, SOLID_FLAG.wall); solid.col = L.family === "ashlar" ? shade(L.wall, 1.03) : L.trim;
      const s = 0.16; const pr = L.family === "ashlar" ? 0.05 : 0.025;
      boxF(solid, f, o.u0 - s, o.u0, o.v0, o.v1 + s, 0, pr, 1 | 8 | 16, 0.9, 1);
      boxF(solid, f, o.u1, o.u1 + s, o.v0, o.v1 + s, 0, pr, 1 | 4 | 16, 0.9, 1);
      boxF(solid, f, o.u0, o.u1, o.v1, o.v1 + s, 0, pr, 1 | 32, 0.9, 1);
    }
    const head = o.head || L.head;
    if (head === "cornice" || head === "pediment") {
      setM(solid, L.family === "ashlar" ? LAYER.stone : L.wallLayer, 0, L.grime * 0.6, 0); solid.col = L.family === "ashlar" ? shade(L.wall, 1.04) : L.trim;
      const top = o.v1 + (L.surround ? 0.16 : 0.06);
      boxF(solid, f, o.u0 - 0.24, o.u1 + 0.24, top, top + 0.1, 0, 0.16, 63 ^ 2, 0.75, 1);
      if (head === "pediment") {
        const m = (o.u0 + o.u1) / 2; const hw = (o.u1 - o.u0) / 2 + 0.24; const ph = 0.38; const b = top + 0.1;
        solid.poly([P(f, m - hw, b, 0.14), P(f, m + hw, b, 0.14), P(f, m, b + ph, 0.14)], [[m - hw, b], [m + hw, b], [m, b + ph]], 0.95);
        const sl = Math.hypot(hw, ph);
        solid.quad(P(f, m - hw, b, 0.16), P(f, m, b + ph, 0.16), P(f, m, b + ph, 0), P(f, m - hw, b, 0), [0, 0, sl, 0, sl, 0.16, 0, 0.16], [0.95, 1, 1, 0.95]);
        solid.quad(P(f, m, b + ph, 0.16), P(f, m + hw, b, 0.16), P(f, m + hw, b, 0), P(f, m, b + ph, 0), [0, 0, sl, 0, sl, 0.16, 0, 0.16], [1, 0.95, 0.95, 1]);
      }
    } else if (head === "lintel") {
      setM(solid, LAYER.stone, 0, L.grime * 0.5, 0); solid.col = L.trim;
      boxF(solid, f, o.u0 - 0.1, o.u1 + 0.1, o.v1, o.v1 + 0.22, 0, 0.02, 1 | 4 | 8 | 32, 0.9, 1);
    }
    // open shutters folded back against the wall
    if (L.shutters && !closed && o.room >= (o.u1 - o.u0) / 2 + 0.06) {
      setM(solid, LAYER.louvre, 0, 0.25, 0); solid.col = L.shutter;
      const sw = (o.u1 - o.u0) / 2;
      boxF(solid, f, o.u0 - sw - 0.03, o.u0 - 0.03, o.v0, o.v1, 0.02, 0.055, 1 | 4 | 8 | 16, 0.8, 0.9);
      boxF(solid, f, o.u1 + 0.03, o.u1 + sw + 0.03, o.v0, o.v1, 0.02, 0.055, 1 | 4 | 8 | 16, 0.8, 0.9);
    }
  }
  function balcony(f, u0, u1, floor, depth, L) {
    setM(solid, L.family === "modern" ? LAYER.plaster : LAYER.stone, 0, L.grime * 0.6, 0);
    solid.col = L.family === "modern" ? L.wall : L.trim;
    boxF(solid, f, u0, u1, floor - 0.16, floor, 0, depth, 63 ^ 2, 0.7, 1);
    if (L.family !== "modern") {
      for (const u of [u0 + 0.25, u1 - 0.25]) { boxF(solid, f, u - 0.08, u + 0.08, floor - 0.5, floor - 0.16, 0, depth * 0.75, 1 | 4 | 8 | 32, 0.7, 0.8); }
    }
    // the railing: a pattern on a sheet at the edge, a handrail on top
    rail.col = [1, 1, 1]; rail.mat = [0, 0, 0, 0];
    const h = 1.0; const w = depth - 0.04;
    rail.quad(P(f, u0, floor, w), P(f, u1, floor, w), P(f, u1, floor + h, w), P(f, u0, floor + h, w), [u0, 0, u1, 0, u1, 1, u0, 1]);
    rail.quad(P(f, u0, floor, 0), P(f, u0, floor, w), P(f, u0, floor + h, w), P(f, u0, floor + h, 0), [0, 0, w, 0, w, 1, 0, 1]);
    rail.quad(P(f, u1, floor, w), P(f, u1, floor, 0), P(f, u1, floor + h, 0), P(f, u1, floor + h, w), [0, 0, w, 0, w, 1, 0, 1]);
    setM(solid, LAYER.zinc, 0.6, 0, 0); solid.col = [0.08, 0.08, 0.085];
    boxF(solid, f, u0 - 0.02, u1 + 0.02, floor + h, floor + h + 0.045, w - 0.03, w + 0.02, 1 | 16 | 4 | 8, 0.9, 1);
    counts.balconies += 1;
  }
  function shopFront(f, u0, u1, gH, L, r, signIdx, withAwning) {
    const top = Math.min(gH - 0.75, 3.1);
    const o = { u0, u1, v0: 0.45, v1: top };
    reveal(f, { ...o, revealCol: L.board, revealLayer: LAYER.paint }, 0.22, L);
    // the stall riser below the glass
    setM(solid, LAYER.wood, 0, 0.5, 0); solid.col = L.board;
    boxF(solid, f, u0, u1, 0, 0.45, -0.22, -0.12, 1 | 16, 0.6, 0.8);
    const door = u1 - u0 > 2.4;
    if (door) {
      const du = u1 - 1.05;
      frameAndPane(f, { u0, u1: du, v0: 0.45, v1: top, frameCol: L.board }, -0.14, L, { mullion: false, transom: 0.82, cols: 2, rows: 1, lit: r() < 0.7, shop: true, sill: 0.45, seed: r() });
      frameAndPane(f, { u0: du, u1, v0: 0.0, v1: top, frameCol: L.board }, -0.14, L, { mullion: false, transom: 0.82, cols: 1, rows: 1, lit: r() < 0.7, shop: true, sill: 0.0, seed: r() });
    } else {
      frameAndPane(f, { ...o, frameCol: L.board }, -0.14, L, { mullion: false, transom: 0.82, cols: 2, rows: 1, lit: r() < 0.7, shop: true, sill: 0.45, seed: r() });
    }
    counts.shops += 1;
    if (withAwning) {
      const ou = 0.12; const out = 1.15 + r() * 0.5; const drop = 0.5; const val = 0.24;
      const a0 = top + 0.12;
      setM(solid, LAYER.fabric, 0, 0.3, r() < 0.6 ? SOLID_FLAG.stripe : 0); solid.col = L.awning;
      const s = Math.hypot(out, drop);
      // the top (facing up and out) and the underside
      solid.quad(P(f, u1 + ou, a0, 0.04), P(f, u0 - ou, a0, 0.04), P(f, u0 - ou, a0 - drop, out), P(f, u1 + ou, a0 - drop, out), [u1, s, u0, s, u0, 0, u1, 0], [0.95, 0.95, 1, 1]);
      solid.quad(P(f, u0 - ou, a0, 0.03), P(f, u1 + ou, a0, 0.03), P(f, u1 + ou, a0 - drop, out - 0.01), P(f, u0 - ou, a0 - drop, out - 0.01), [u0, s, u1, s, u1, 0, u0, 0], [0.6, 0.6, 0.75, 0.75]);
      // the valance, both sides
      solid.quad(P(f, u0 - ou, a0 - drop - val, out), P(f, u1 + ou, a0 - drop - val, out), P(f, u1 + ou, a0 - drop, out), P(f, u0 - ou, a0 - drop, out), [u0, 0, u1, 0, u1, val, u0, val], [0.9, 0.9, 1, 1]);
      solid.quad(P(f, u1 + ou, a0 - drop - val, out - 0.01), P(f, u0 - ou, a0 - drop - val, out - 0.01), P(f, u0 - ou, a0 - drop, out - 0.01), P(f, u1 + ou, a0 - drop, out - 0.01), [u1, 0, u0, 0, u0, val, u1, val], [0.6, 0.6, 0.7, 0.7]);
      // the side cheeks
      for (const [uu, want] of [[u0 - ou, [-f.ux, 0, -f.uz]], [u1 + ou, [f.ux, 0, f.uz]]]) {
        solid.poly([P(f, uu, a0, 0.04), P(f, uu, a0 - drop, out), P(f, uu, a0 - drop - val, out), P(f, uu, a0 - drop - 0.05, 0.04)], [[0, 0], [out, -drop], [out, -drop - val], [0, -drop]], 0.85, want);
      }
    }
    return signIdx;
  }
  function fascia(f, u0, u1, gH, L, signIdx) {
    const v0 = gH - 0.66; const v1 = gH - 0.14;
    setM(solid, LAYER.wood, 0, 0.3, 0); solid.col = L.board;
    boxF(solid, f, u0, u1, v0, v1, 0, 0.09, 63 ^ 2, 0.8, 1);
    if (signIdx >= 0) {
      const w = Math.min(u1 - u0 - 0.4, 4.2); const m = (u0 + u1) / 2;
      const col = signIdx % 2; const row = Math.floor(signIdx / 2);
      const su0 = col * 0.5; const su1 = su0 + 0.5; const sv1 = 1 - row / 16; const sv0 = sv1 - 1 / 16;
      sign.col = [1, 1, 1]; sign.mat = [0, 0, 0, 0];
      sign.quad(P(f, m - w / 2, v0 + 0.06, 0.092), P(f, m + w / 2, v0 + 0.06, 0.092), P(f, m + w / 2, v1 - 0.06, 0.092), P(f, m - w / 2, v1 - 0.06, 0.092), [su0, sv0, su1, sv0, su1, sv1, su0, sv1]);
    }
  }
  function doorNear(f, u0, u1, h, L) {
    const rd = L.rd + 0.06;
    reveal(f, { u0, u1, v0: 0, v1: h, noBottom: true }, rd, L);
    setM(solid, LAYER.wood, 0, 0.35, 0); solid.col = L.door;
    const leafTop = h - (h > 2.6 ? 0.55 : 0);
    boxF(solid, f, u0, u1, 0, leafTop, -rd, -rd + 0.06, 1, 0.55, 0.75);
    const m = (u0 + u1) / 2;
    for (const [a, b] of [[u0 + 0.1, m - 0.04], [m + 0.04, u1 - 0.1]]) {
      boxF(solid, f, a, b, 0.25, leafTop * 0.45, -rd + 0.06, -rd + 0.085, 1 | 16, 0.6, 0.7);
      boxF(solid, f, a, b, leafTop * 0.52, leafTop - 0.15, -rd + 0.06, -rd + 0.085, 1 | 16, 0.65, 0.75);
    }
    if (h > 2.6) { frameAndPane(f, { u0, u1, v0: leafTop, v1: h, frameCol: L.door }, -rd + 0.08, L, { mullion: false, cols: 3, rows: 1, lit: false, sill: leafTop, seed: 0.37 }); }
    // the step
    setM(solid, LAYER.granite, 0, 0.6, 0); solid.col = [0.85, 0.83, 0.8];
    boxF(solid, f, u0 - 0.1, u1 + 0.1, -0.11, 0.06, -rd, 0.28, 1 | 4 | 8 | 16, 0.7, 0.9);
  }

  /* one facade of a near house: the wall with its openings and every detail on it ----------- */
  function facadeNear(f, W, L, front, r, opts = {}) {
    const H = L.H; const ops = []; const breaks = [];
    const m = Math.max(0.7, Math.min(1.1, W * 0.1));
    const usable = W - 2 * m - (opts.cornerL ? 0.6 : 0) - (opts.cornerR ? 0.6 : 0);
    const n = Math.max(1, Math.round(usable / L.bay));
    const bay = usable / n; const off = m + (opts.cornerL ? 0.6 : 0);
    const centres = Array.from({ length: n }, (_, i) => off + bay * (i + 0.5));
    const ww = Math.min(L.ww, bay - 0.55);
    const shop = front !== "street" ? r() < 0.9 : r() < 0.38;
    const doorBay = n === 1 ? 0 : (n % 2 ? (n - 1) / 2 : (r() < 0.5 ? 0 : n - 1));
    // ground floor
    const ground = [];
    if (shop) {
      let i = 0;
      while (i < n) {
        const span = i + 1 < n && r() < 0.35 ? 2 : 1;
        const a = centres[i] - bay / 2 + 0.25; const b = centres[i + span - 1] + bay / 2 - 0.25;
        ground.push({ kind: "shop", u0: a, u1: b });
        ops.push({ u0: a, u1: b, v0: 0, v1: Math.min(L.gH - 0.75, 3.1) });
        i += span;
      }
    } else {
      centres.forEach((c, i) => {
        if (i === doorBay) { const hw = L.family === "ashlar" ? 0.75 : 0.62; const h = Math.min(L.gH - 0.55, 3.1); ground.push({ kind: "door", u0: c - hw, u1: c + hw, h }); ops.push({ u0: c - hw, u1: c + hw, v0: 0, v1: h }); }
        else { const o = { kind: "win", u0: c - ww / 2, u1: c + ww / 2, v0: L.sill + 0.25, v1: Math.min(L.sill + 0.25 + L.wh, L.gH - 0.45) }; ground.push(o); ops.push(o); }
      });
    }
    // the storeys above
    const upper = [];
    for (let s = 1; s < L.storeys; s++) {
      const floor = L.gH + (s - 1) * L.sH;
      const nobile = s === 1 && (L.family === "ashlar" || L.balcony !== "none");
      const attic = L.family === "ashlar" && s === L.storeys - 1 && L.storeys > 3;
      centres.forEach((c, i) => {
        const french = nobile && L.balcony !== "none";
        const v0 = french ? floor + 0.02 : floor + L.sill;
        let v1 = french ? floor + Math.min(L.sH - 0.55, L.sill + L.wh + 0.2) : floor + L.sill + L.wh * (attic ? 0.62 : 1);
        v1 = Math.min(v1, floor + L.sH - 0.4);
        const rr = r();
        const o = { kind: "win", u0: c - ww / 2, u1: c + ww / 2, v0, v1, french, floor, s, i, seed: rr, lit: rr < L.lit, sillY: french ? 0.02 : L.sill, room: bay - ww, head: nobile && L.head === "pediment" ? (i % 2 ? "cornice" : "pediment") : (L.head === "pediment" ? "cornice" : L.head) };
        upper.push(o); ops.push(o);
        breaks.push(v0 - 0.9);
      });
    }
    breaks.push(0.9, 2.2, L.gH, H - 0.9);
    // the wall, cut by the openings; its AO: the street's dust low down, the shade under the eaves
    setM(solid, L.wallLayer, 0, L.grime, SOLID_FLAG.wall); solid.col = L.wall;
    const aoAt = (u, v) => {
      let a = (0.74 + 0.26 * smooth(0, 1.6, v)) * (1 - 0.22 * smooth(H - 1.1, H, v));
      for (const o of ops) { if (o.v0 > 0.05 && Math.abs(v - o.v0) < 1e-4 && u > o.u0 - 1e-3 && u < o.u1 + 1e-3) { a *= 0.8; } }
      return a;
    };
    wallOpenings(solid, f, 0, W, 0, H, ops, breaks, aoAt);
    // plinth, string course, frieze and cornice (run past the corners they turn)
    const ext0 = opts.cornerL ? 0.18 : 0; const ext1 = opts.cornerR ? 0.18 : 0;
    const plinthH = L.family === "modern" ? 0.35 : 0.6 + (L.family === "ashlar" ? 0.4 : 0);
    setM(solid, L.family === "stucco" || L.family === "modern" ? LAYER.plaster : LAYER.granite, 0, L.grime * 1.2, SOLID_FLAG.wall);
    solid.col = L.family === "stucco" ? shade(L.wall, 0.7) : L.family === "modern" ? shade(L.wall, 0.8) : [0.82, 0.8, 0.77];
    let u = -ext0;
    const cuts = ops.filter((o) => o.v0 < plinthH).sort((a, b) => a.u0 - b.u0);
    for (const o of cuts) { if (o.u0 > u + 0.05) { boxF(solid, f, u, o.u0, 0, plinthH, 0, 0.04, 1 | 16 | (u > 0 ? 8 : 0) | 4, 0.72, 0.85); } u = Math.max(u, o.u1); }
    if (u < W + ext1 - 0.05) { boxF(solid, f, u, W + ext1, 0, plinthH, 0, 0.04, 1 | 16 | (u > 0 ? 8 : 0), 0.72, 0.85); }
    if (L.family !== "modern") {
      setM(solid, L.family === "stucco" ? L.wallLayer : LAYER.stone, 0, L.grime * 0.7, 0); solid.col = L.family === "stucco" ? L.trim : shade(L.trim, 0.98);
      boxF(solid, f, -ext0, W + ext1, L.gH - 0.04, L.gH + 0.16, 0, 0.08, 63 ^ 2, 0.85, 1);
    }
    cornice(f, -ext0, W + ext1, H, L);
    // quoins at a house's outer corners
    if ((opts.cornerL || opts.cornerR) && (L.family === "stucco" || L.family === "brick")) {
      setM(solid, LAYER.stone, 0, L.grime * 0.6, SOLID_FLAG.wall); solid.col = L.trim;
      for (let v = plinthH; v < H - 0.6; v += 0.6) {
        const long = Math.round(v / 0.6) % 2 === 0;
        if (opts.cornerL) { boxF(solid, f, -0.02, long ? 0.62 : 0.34, v + 0.02, v + 0.56, 0, 0.03, 1 | 4 | 16 | 32, 0.92, 1); }
        if (opts.cornerR) { boxF(solid, f, W - (long ? 0.62 : 0.34), W + 0.02, v + 0.02, v + 0.56, 0, 0.03, 1 | 8 | 16 | 32, 0.92, 1); }
      }
    }
    // the openings' contents
    let signIdx = Math.floor(r() * 1e6);
    for (const o of ground) {
      if (o.kind === "shop") { shopFront(f, o.u0, o.u1, L.gH, L, r, signIdx, r() < (front === "water" ? 0.85 : 0.55)); }
      else if (o.kind === "door") { doorNear(f, o.u0, o.u1, o.h, L); }
      else { const rr = r(); windowNear(f, { ...o, seed: rr, lit: rr < L.lit * 0.7, sillY: o.v0, room: bay - ww }, L, 0); }
    }
    if (shop) { fascia(f, -ext0 + 0.05, W + ext1 - 0.05, L.gH, L, (signIdx % signCount)); }
    for (const o of upper) { windowNear(f, o, L, o.s); }
    // balconies
    if (L.balcony !== "none" && L.storeys > 1) {
      const floor = L.gH;
      if (L.balcony === "run") { balcony(f, centres[0] - ww / 2 - 0.45, centres[n - 1] + ww / 2 + 0.45, floor, L.family === "modern" ? 1.3 : 0.85, L); }
      else { for (const c of centres) { balcony(f, c - ww / 2 - 0.3, c + ww / 2 + 0.3, floor, 0.62, L); } }
      if (L.family === "modern" && L.storeys > 3 && L.balcony === "run") {
        for (let s = 2; s < L.storeys; s++) { balcony(f, centres[0] - ww / 2 - 0.45, centres[n - 1] + ww / 2 + 0.45, L.gH + (s - 1) * L.sH, 1.3, L); }
      }
    }
    // the rain-water pipe down one end
    if (L.roof !== "flat" || r() < 0.4) {
      setM(solid, LAYER.zinc, 0.5, 0.3, 0); solid.col = [0.42, 0.42, 0.43];
      const pu = opts.cornerR ? 0.25 : W - 0.22;
      boxF(solid, f, pu - 0.05, pu + 0.05, 0.15, H - 0.1, 0.03, 0.12, 1 | 4 | 8, 0.85, 0.95);
    }
    return { bay, off, n, shop, centres };
  }

  function cornice(f, u0, u1, H, L) {
    let prof;
    if (L.cornice === "grand") { prof = [[0, -0.6], [0.06, -0.6], [0.06, -0.5], [0.12, -0.42], [0.18, -0.3], [0.2, -0.3], [0.2, -0.2], [0.42, -0.1], [0.5, -0.02], [0.5, 0.08], [0, 0.08]]; }
    else if (L.cornice === "eave") { prof = [[0, -0.42], [0.05, -0.42], [0.08, -0.34], [0.2, -0.24], [0.32, -0.08], [0.32, 0.0], [0, 0.0]]; }
    else if (L.cornice === "band") { prof = [[0, -0.35], [0.06, -0.35], [0.06, -0.15], [0.12, -0.12], [0.12, 0.0], [0, 0.0]]; }
    else { prof = [[0, -0.12], [0.04, -0.12], [0.04, 0.05], [0, 0.05]]; }
    setM(solid, L.family === "brick" || L.family === "ashlar" ? LAYER.stone : L.wallLayer, 0, L.grime * 0.9, 0);
    solid.col = L.family === "ashlar" ? shade(L.wall, 1.03) : L.family === "modern" ? [0.5, 0.5, 0.5] : L.trim;
    if (L.cornice === "coping") { setM(solid, LAYER.zinc, 0.4, 0.2, 0); }
    profileF(solid, f, u0, u1, H, prof, 0.9);
  }

  /* roofs ---------------------------------------------------------------------------------- */
  // a row house's roof over (0..W) x (-d..0) in its frame f, wall top H; returns the side profile
  function roofRow(f, W, d, L, near, r) {
    const H = L.H;
    if (L.roof === "gable") {
      const t = Math.tan(L.pitch); const rise = (d / 2) * t; const ov = L.ov;
      const eave = H - ov * t;
      setM(solid, L.roofLayer, 0, 0.6, 0); solid.col = L.roofTint;
      const sl = Math.hypot(d / 2 + ov, rise + ov * t);
      solid.quad(P(f, 0, eave, ov), P(f, W, eave, ov), P(f, W, H + rise, -d / 2), P(f, 0, H + rise, -d / 2), [0, 0, W, 0, W, sl, 0, sl], [0.85, 0.85, 1, 1]);
      solid.quad(P(f, W, eave, -d - ov), P(f, 0, eave, -d - ov), P(f, 0, H + rise, -d / 2), P(f, W, H + rise, -d / 2), [W, 0, 0, 0, 0, sl, W, sl], [0.85, 0.85, 1, 1]);
      // ridge, eave boards and soffits
      setM(solid, L.roofLayer === LAYER.slate ? LAYER.zinc : LAYER.tile, L.roofLayer === LAYER.slate ? 0.4 : 0, 0.6, 0); solid.col = L.roofLayer === LAYER.slate ? [0.5, 0.5, 0.52] : shade(L.roofTint, 0.85);
      boxF(solid, f, 0, W, H + rise - 0.04, H + rise + 0.1, -d / 2 - 0.13, -d / 2 + 0.13, 1 | 2 | 16, 0.9, 1);
      setM(solid, LAYER.wood, 0, 0.4, 0); solid.col = L.family === "brick" ? [0.85, 0.84, 0.8] : shade(L.trim, 0.9);
      boxF(solid, f, 0, W, eave - 0.2, eave, ov - 0.04, ov, 1 | 32, 0.7, 0.8);
      solid.quad(P(f, 0, eave - 0.2, 0), P(f, W, eave - 0.2, 0), P(f, W, eave - 0.2, ov - 0.04), P(f, 0, eave - 0.2, ov - 0.04), [0, 0, W, 0, W, ov, 0, ov], [0.4, 0.4, 0.6, 0.6]);
      const bf = { ...f, ox: P(f, W, 0, -d)[0], oz: P(f, W, 0, -d)[2], ux: -f.ux, uz: -f.uz, nx: -f.nx, nz: -f.nz };
      boxF(solid, bf, 0, W, eave - 0.2, eave, ov - 0.04, ov, 1 | 32, 0.7, 0.8);
      if (near) {
        setM(solid, LAYER.zinc, 0.5, 0.3, 0); solid.col = [0.45, 0.45, 0.46];
        boxF(solid, f, 0, W, eave - 0.14, eave - 0.02, ov - 0.02, ov + 0.11, 1 | 16 | 32, 0.8, 0.9);
      }
      // roof windows: dark glass set into the slopes of some roofs
      if (r() < 0.35) {
        const n = 1 + Math.floor(r() * 2);
        for (let i = 0; i < n; i++) {
          const c = 0.9 + r() * Math.max(0.1, W - 1.8); const back = r() < 0.5;
          const at = (t, du) => { const w = ov + (-d / 2 - ov) * t; const v = eave + (H + rise - eave) * t; return back ? P(f, W - (c + du), v + 0.04, -d - w) : P(f, c + du, v + 0.04, w); };
          setM(solid, LAYER.paint, 0.3, 0, SOLID_FLAG.glassy); solid.col = [0.07, 0.08, 0.1];
          solid.quad(at(0.42, -0.38), at(0.42, 0.38), at(0.62, 0.38), at(0.62, -0.38), [0, 0, 1, 0, 1, 1, 0, 1], [0.9, 0.9, 0.9, 0.9], [back ? -f.nx : f.nx, 1, back ? -f.nz : f.nz]);
        }
      }
      chimneys(f, W, d, H, rise, L, r);
      return [[0, 0], [0, H], [-d / 2, H + rise], [-d, H], [-d, 0]];
    }
    if (L.roof === "mansard") {
      const lowW = 0.95; const lowH = 2.7; const t2 = Math.tan(0.22); const rise2 = (d / 2 - lowW) * t2;
      const top = H + lowH;
      setM(solid, LAYER.slate, 0, 0.5, 0); solid.col = [0.95, 0.97, 1.0];
      const s1 = Math.hypot(lowW, lowH);
      solid.quad(P(f, 0, H, 0.05), P(f, W, H, 0.05), P(f, W, top, -lowW), P(f, 0, top, -lowW), [0, 0, W, 0, W, s1, 0, s1], [0.8, 0.8, 1, 1]);
      solid.quad(P(f, W, H, -d - 0.05), P(f, 0, H, -d - 0.05), P(f, 0, top, -d + lowW), P(f, W, top, -d + lowW), [W, 0, 0, 0, 0, s1, W, s1], [0.8, 0.8, 1, 1]);
      setM(solid, LAYER.zinc, 0.55, 0.3, 0); solid.col = [0.55, 0.57, 0.58];
      const s2 = Math.hypot(d / 2 - lowW, rise2);
      solid.quad(P(f, 0, top, -lowW), P(f, W, top, -lowW), P(f, W, top + rise2, -d / 2), P(f, 0, top + rise2, -d / 2), [0, 0, W, 0, W, s2, 0, s2]);
      solid.quad(P(f, W, top, -d + lowW), P(f, 0, top, -d + lowW), P(f, 0, top + rise2, -d / 2), P(f, W, top + rise2, -d / 2), [W, 0, 0, 0, 0, s2, W, s2]);
      boxF(solid, f, 0, W, top - 0.05, top + 0.06, -lowW - 0.06, -lowW + 0.05, 1 | 16, 0.9, 1);
      if (near) { dormers(f, W, H, L, r); }
      chimneys(f, W, d, top, rise2, L, r);
      return [[0, 0], [0, H], [-lowW, top], [-d / 2, top + rise2], [-d + lowW, top], [-d, H], [-d, 0]];
    }
    // flat: gravel, or a tiled roof terrace on the older houses; a parapet with its coping; things on it
    const terrace = L.family !== "modern" && (near || r() < 0.75); // the near ones, seen from above, always lived on
    const green = !terrace && near; // a planted roof on the near modern ones
    if (terrace) { setM(solid, LAYER.paving, 0, 0.5, 0); solid.col = [1.0, 0.68, 0.52]; } else if (green) { setM(solid, LAYER.garden, 0, 0, 0); solid.col = [0.95, 0.88, 0.62]; } else { setM(solid, LAYER.gravel, 0, 0.9, 0); solid.col = [0.62, 0.58, 0.54]; }
    solid.quad(P(f, 0, H - 0.05, 0), P(f, W, H - 0.05, 0), P(f, W, H - 0.05, -d), P(f, 0, H - 0.05, -d), [0, 0, W, 0, W, d, 0, d], [0.8, 0.8, 0.8, 0.8]);
    const ph = L.family === "modern" ? 0.9 : 0.75;
    setM(solid, L.wallLayer, 0, L.grime, SOLID_FLAG.wall); solid.col = L.wall;
    boxF(solid, f, 0, W, H - 0.05, H + ph, -0.25, 0, 1 | 2 | 16, 1, 1);
    boxF(solid, f, 0, W, H - 0.05, H + ph, -d, -d + 0.25, 1 | 2 | 16, 1, 1);
    setM(solid, L.family === "modern" ? LAYER.zinc : LAYER.stone, L.family === "modern" ? 0.4 : 0, 0.3, 0); solid.col = L.family === "modern" ? [0.55, 0.56, 0.57] : L.trim;
    boxF(solid, f, -0.02, W + 0.02, H + ph, H + ph + 0.07, -0.29, 0.04, 63 ^ 32, 0.9, 1);
    boxF(solid, f, -0.02, W + 0.02, H + ph, H + ph + 0.07, -d - 0.04, -d + 0.29, 63 ^ 32, 0.9, 1);
    if (terrace && near) { roofTerrace(f, W, d, H, r); } else if (near || r() < 0.5) { roofClutter(f, W, d, H, L, r, near); }
    return [[0, 0], [0, H + ph], [-d, H + ph], [-d, 0]];
  }
  function chimneys(f, W, d, H, rise, L, r) {
    const n = r() < 0.75 ? 1 + (r() < 0.3 ? 1 : 0) : 0;
    for (let i = 0; i < n; i++) {
      const u = i === 0 ? 0.05 + 0.4 : W - 0.45; const w = -d / 2 + (r() - 0.5) * 2.2;
      const tall = H + rise + 0.7 + r() * 0.7;
      setM(solid, L.family === "brick" || r() < 0.4 ? LAYER.brick : LAYER.plaster, 0, 0.9, SOLID_FLAG.wall);
      solid.col = L.family === "brick" ? [1, 0.96, 0.94] : shade(L.wall, 0.92);
      boxF(solid, f, u - 0.4, u + 0.4, H - 0.2, tall, w - 0.3, w + 0.3, 63 ^ 32, 0.8, 1);
      setM(solid, LAYER.stone, 0, 0.9, 0); solid.col = [0.7, 0.68, 0.64];
      boxF(solid, f, u - 0.46, u + 0.46, tall, tall + 0.09, w - 0.36, w + 0.36, 63 ^ 32, 0.85, 1);
      setM(solid, LAYER.tile, 0, 0.8, 0); solid.col = [0.9, 0.75, 0.7];
      const pots = 1 + Math.floor(r() * 2);
      for (let p = 0; p < pots; p++) { const pu = u - 0.15 + p * 0.3; boxF(solid, f, pu - 0.09, pu + 0.09, tall + 0.09, tall + 0.42, w - 0.09, w + 0.09, 63 ^ 32, 0.85, 1); }
      counts.chimneys += 1;
    }
  }
  function dormers(f, W, H, L, r) {
    const n = Math.max(1, Math.round((W - 1.6) / 3.2));
    for (let i = 0; i < n; i++) {
      const c = (W / n) * (i + 0.5); const hw = 0.58;
      const df = shiftF(f, 0, -0.32);
      const v0 = H + 0.25; const v1 = H + 2.05;
      setM(solid, L.wallLayer, 0, L.grime * 0.8, SOLID_FLAG.wall); solid.col = shade(L.wall, 1.02);
      const o = { u0: c - 0.38, u1: c + 0.38, v0: v0 + 0.3, v1: v1 - 0.12 };
      wallOpenings(solid, df, c - hw, c + hw, v0, v1, [o], [], (u, v) => 0.95);
      boxF(solid, df, c - hw, c + hw, v0, v1, -1.1, 0, 4 | 8, 0.8, 0.95);
      const rr = r();
      windowNear(df, { ...o, seed: rr, lit: rr < L.lit, sillY: 0.6, room: 0, head: "none" }, { ...L, shutters: false, surround: false, rd: 0.12 }, 9);
      setM(solid, LAYER.zinc, 0.5, 0.4, 0); solid.col = [0.55, 0.57, 0.58];
      const ph = 0.4; const s = Math.hypot(hw + 0.1, ph);
      solid.quad(P(df, c - hw - 0.1, v1, 0.1), P(df, c, v1 + ph, 0.1), P(df, c, v1 + ph, -1.2), P(df, c - hw - 0.1, v1, -1.2), [0, 0, s, 0, s, 1.3, 0, 1.3]);
      solid.quad(P(df, c, v1 + ph, 0.1), P(df, c + hw + 0.1, v1, 0.1), P(df, c + hw + 0.1, v1, -1.2), P(df, c, v1 + ph, -1.2), [0, 0, s, 0, s, 1.3, 0, 1.3]);
      setM(solid, L.wallLayer, 0, L.grime, 0); solid.col = L.trim;
      solid.poly([P(df, c - hw, v1, 0.02), P(df, c + hw, v1, 0.02), P(df, c, v1 + ph - 0.02, 0.02)], [[0, 0], [1, 0], [0.5, 0.4]], 0.9);
      counts.dormers += 1;
    }
  }
  // a roof terrace: a timber pergola, potted plants and a table under a parasol
  function roofTerrace(f, W, d, H, r) {
    const u0 = 0.8; const u1 = Math.min(W - 0.8, u0 + 3.2 + r() * 2); const w0 = -0.9; const w1 = -Math.min(d - 1.2, 3.6);
    setM(solid, LAYER.wood, 0, 0.4, 0); solid.col = [0.55, 0.4, 0.27];
    for (const u of [u0, u1 - 0.1]) { for (const w of [w0 - 0.1, w1]) { boxF(solid, f, u, u + 0.1, H, H + 2.3, w, w + 0.1, 63 ^ 32, 0.8, 1); } }
    for (let u = u0; u < u1; u += 0.45) { boxF(solid, f, u, u + 0.06, H + 2.3, H + 2.42, w1 - 0.2, w0 + 0.1, 63 ^ 32, 0.85, 1); }
    boxF(solid, f, u0 - 0.1, u1 + 0.1, H + 2.18, H + 2.3, w0 - 0.1, w0, 63 ^ 32, 0.85, 1);
    boxF(solid, f, u0 - 0.1, u1 + 0.1, H + 2.18, H + 2.3, w1, w1 + 0.1, 63 ^ 32, 0.85, 1);
    const pots = 2 + Math.floor(r() * 4);
    for (let i = 0; i < pots; i++) {
      const u = 0.6 + r() * Math.max(0.2, W - 1.2); const w = -0.55 - r() * 0.3 - (i % 2 ? d - 1.6 : 0);
      setM(solid, LAYER.tile, 0, 0.5, 0); solid.col = [0.95, 0.7, 0.55];
      boxF(solid, f, u - 0.22, u + 0.22, H, H + 0.45, w - 0.22, w + 0.22, 63 ^ 32, 0.75, 0.9);
      setM(solid, LAYER.garden, 0, 0, 0); solid.col = [1.0, 1.1, 0.9];
      boxF(solid, f, u - 0.3, u + 0.3, H + 0.45, H + 0.95 + r() * 0.5, w - 0.3, w + 0.3, 63 ^ 32, 0.75, 1);
    }
  }
  function roofClutter(f, W, d, H, L, r, near) {
    const n = near ? 3 + Math.floor(r() * 5) : 1 + Math.floor(r() * 2);
    for (let i = 0; i < n; i++) {
      const u = 0.8 + r() * Math.max(0.1, W - 1.6); const w = -0.8 - r() * Math.max(0.1, d - 1.6);
      const k = r();
      if (k < 0.5) { setM(solid, LAYER.zinc, 0.5, 0.3, 0); solid.col = [0.78, 0.79, 0.8]; boxF(solid, f, u - 0.45, u + 0.45, H, H + 0.75, w - 0.35, w + 0.35, 63 ^ 32, 0.7, 1); }
      else if (k < 0.7) { setM(solid, LAYER.plaster, 0, 0.6, SOLID_FLAG.wall); solid.col = shade(L.wall, 0.95); boxF(solid, f, u - 1.2, u + 1.2, H, H + 2.5, w - 1.1, w + 1.1, 63 ^ 32, 0.7, 1); }
      else if (k < 0.85) { setM(solid, LAYER.zinc, 0.6, 0.5, 0); solid.col = [0.5, 0.5, 0.5]; boxF(solid, f, u - 0.08, u + 0.08, H, H + 1.3, w - 0.08, w + 0.08, 63 ^ 32, 0.8, 1); }
      else { setM(solid, LAYER.paint, 0.2, 0, SOLID_FLAG.glassy); solid.col = [0.06, 0.08, 0.12]; const s = 1.6; solid.quad(P(f, u - s, H + 0.25, w - 0.5), P(f, u + s, H + 0.25, w - 0.5), P(f, u + s, H + 0.85, w + 0.4), P(f, u - s, H + 0.85, w + 0.4), [0, 0, 1, 0, 1, 1, 0, 1]); }
    }
  }
  // the side walls of a row house: party walls, seen where the neighbour is lower
  function sideWalls(f, W, d, prof, L) {
    setM(solid, L.wallLayer, 0, L.grime * 0.8, SOLID_FLAG.wall);
    solid.col = L.family === "stucco" ? shade(L.wall, 0.94) : L.wall;
    for (const [u, sgn] of [[0, -1], [W, 1]]) {
      const pts = prof.map(([w, v]) => P(f, u, v, w));
      const uvs = prof.map(([w, v]) => [-w * sgn, v]);
      const ao = prof.map(([, v]) => (v < 0.01 ? 0.7 : 1));
      solid.poly(pts, uvs, ao, [f.ux * sgn, 0, f.uz * sgn]);
    }
  }

  /* far facades: one flat wall, windows drawn by the shader ---------------------------------- */
  function facadeFlat(f, W, L, front, { shop = false, back = false } = {}) {
    const H = L.H;
    const m = Math.max(0.7, Math.min(1.1, W * 0.1));
    const usable = W - 2 * m; const n = Math.max(1, Math.round(usable / L.bay)); const bay = usable / n;
    facade.col = L.wall; facade.mat = [L.wallLayer, 0, L.grime, SOLID_FLAG.wall];
    facade.ext.aF0 = [bay, m, L.sH, L.gH];
    facade.ext.aF1 = [Math.min(L.ww, bay - 0.55), back ? Math.min(L.wh, 1.4) : L.wh, L.sill, H];
    facade.ext.aF2 = [L.seed * 97.0 % 1, L.lit, L.shutters && !back ? packColor(L.shutter) + 1 : 0, n];
    facade.ext.aF3 = [shop ? 1 : 0, L.rd, packColor(shop ? L.board : L.frame), front === "water" ? 1 : 0];
    facade.ext.aTan = [f.ux, 0, f.uz];
    const vs = [0, 1.2, Math.min(L.gH, H), H].filter((v, i, a) => v <= H && (i === 0 || v > a[i - 1]));
    for (let i = 0; i < vs.length - 1; i++) {
      const a = vs[i]; const b = vs[i + 1];
      const ao = (v) => (0.76 + 0.24 * smooth(0, 1.6, v)) * (1 - 0.2 * smooth(H - 1.1, H, v));
      facade.quad(P(f, 0, a, 0), P(f, W, a, 0), P(f, W, b, 0), P(f, 0, b, 0), [0, a, W, a, W, b, 0, b], [ao(a), ao(a), ao(b), ao(b)]);
    }
  }

  /* the houses ----------------------------------------------------------------------------- */
  for (const lot of plan.lots) {
    counts.lots += 1;
    const L = lot.design; const near = lot.tier === 0;
    if (near) { counts.near += 1; } else { counts.mid += 1; }
    const r = rngOf(townHash("build:" + lot.id, plan.seed));
    if (lot.kind === "row") {
      const f = fr(lot.ox, lot.oz, lot.ux, lot.uz, Y0);
      if (near) { facadeNear(f, lot.W, L, lot.front, r); }
      else {
        facadeFlat(f, lot.W, L, lot.front, { shop: lot.front !== "street" ? true : r() < 0.3 });
        cornice(f, 0, lot.W, L.H, { ...L, cornice: L.cornice === "grand" ? "band" : L.cornice });
        if (L.family !== "modern") { setM(solid, L.family === "stucco" ? L.wallLayer : LAYER.stone, 0, L.grime * 0.7, 0); solid.col = L.trim; boxF(solid, f, 0, lot.W, L.gH - 0.04, L.gH + 0.16, 0, 0.08, 63 ^ 2 ^ 32, 0.85, 1); }
        if (lot.front !== "street") { // awnings over the shops, even far away
          setM(solid, LAYER.fabric, 0, 0.3, SOLID_FLAG.stripe); solid.col = L.awning;
          const top = Math.min(L.gH - 0.75, 3.1) + 0.12;
          solid.quad(P(f, lot.W - 0.5, top, 0.04), P(f, 0.5, top, 0.04), P(f, 0.5, top - 0.5, 1.3), P(f, lot.W - 0.5, top - 0.5, 1.3), [lot.W - 0.5, 1.4, 0.5, 1.4, 0.5, 0, lot.W - 0.5, 0]);
        }
      }
      const back = fr(...(() => { const p = P(f, lot.W, 0, -lot.d); return [p[0], p[2]]; })(), -lot.ux, -lot.uz, Y0);
      facadeFlat(back, lot.W, L, "court", { back: true });
      const prof = roofRow(f, lot.W, lot.d, L, near, r);
      sideWalls(f, lot.W, lot.d, prof, L);
    } else {
      cornerHouse(lot, L, near, r);
    }
  }
  function cornerHouse(lot, L, near, r) {
    const [pA, c, pB, q] = lot.poly; // the end of edge A, the corner, the start of edge B, the courtyard corner
    const blk = plan.blocks[lot.block];
    const eA = blk.edges[lot.edgeA]; const eB = blk.edges[lot.edgeB];
    const WA = Math.hypot(c[0] - pA[0], c[1] - pA[1]); const WB = Math.hypot(pB[0] - c[0], pB[1] - c[1]);
    const fA = fr(pA[0], pA[1], eA.ux, eA.uz, Y0); const fB = fr(c[0], c[1], eB.ux, eB.uz, Y0);
    if (near && WA > 2.5 && WB > 2.5) {
      facadeNear(fA, WA, L, lot.front === "water" && eA.front === "water" ? "water" : eA.front, r, { cornerR: true });
      facadeNear(fB, WB, L, lot.front === "water" && eB.front === "water" ? "water" : eB.front, r, { cornerL: true });
    } else {
      facadeFlat(fA, WA, L, eA.front, { shop: eA.front !== "street" });
      facadeFlat(fB, WB, L, eB.front, { shop: eB.front !== "street" });
      cornice(fA, 0, WA + 0.2, L.H, { ...L, cornice: L.cornice === "grand" ? "band" : L.cornice });
      cornice(fB, -0.2, WB, L.H, { ...L, cornice: L.cornice === "grand" ? "band" : L.cornice });
    }
    // the two inner walls (toward the neighbours and the courtyard)
    const H = L.H; const top = L.roof === "flat" ? H + 0.75 : H;
    setM(solid, L.wallLayer, 0, L.grime * 0.8, SOLID_FLAG.wall); solid.col = L.family === "stucco" ? shade(L.wall, 0.94) : L.wall;
    const wallQ = (a, b) => {
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      solid.quad([a[0], Y0, a[1]], [b[0], Y0, b[1]], [b[0], Y0 + top, b[1]], [a[0], Y0 + top, a[1]], [0, 0, len, 0, len, top, 0, top], [0.7, 0.7, 1, 1]);
    };
    wallQ(pB, q); wallQ(q, pA);
    const cen = [(pA[0] + c[0] + pB[0] + q[0]) / 4, (pA[1] + c[1] + pB[1] + q[1]) / 4];
    if (L.roof === "flat" || L.roof === "mansard") {
      const terrace = L.family !== "modern" && (near || r() < 0.75);
      if (terrace) { setM(solid, LAYER.paving, 0, 0.5, 0); solid.col = [1.0, 0.68, 0.52]; } else if (near) { setM(solid, LAYER.garden, 0, 0, 0); solid.col = [0.95, 0.88, 0.62]; } else { setM(solid, LAYER.gravel, 0, 0.9, 0); solid.col = [0.62, 0.58, 0.54]; }
      solid.poly(lot.poly.map(([x, z]) => [x, Y0 + H - 0.05, z]), lot.poly.map(([x, z]) => [x, z]), 0.8, [0, 1, 0]);
      setM(solid, L.wallLayer, 0, L.grime, SOLID_FLAG.wall); solid.col = L.wall;
      boxF(solid, fA, 0, WA, H - 0.05, H + 0.75, -0.25, 0, 1 | 2 | 16, 1, 1);
      boxF(solid, fB, 0, WB, H - 0.05, H + 0.75, -0.25, 0, 1 | 2 | 16, 1, 1);
      setM(solid, LAYER.stone, 0, 0.3, 0); solid.col = L.trim;
      boxF(solid, fA, -0.02, WA + 0.04, H + 0.75, H + 0.82, -0.29, 0.04, 63 ^ 32, 0.9, 1);
      boxF(solid, fB, -0.04, WB + 0.02, H + 0.75, H + 0.82, -0.29, 0.04, 63 ^ 32, 0.9, 1);
      if (near && terrace) { roofTerrace(fB, WB, Math.min(WA, 8), H, r); } else if (near) { roofClutter(fB, WB, Math.min(WA, 8), H, L, r, near); }
    } else {
      // a hipped roof: four slopes to a short ridge over the middle
      const t = Math.tan(L.pitch); const ov = L.ov * 0.8;
      const rise = Math.min(WA, WB) * 0.4 * t;
      const apex = [cen[0], Y0 + H + rise, cen[1]];
      const ring = lot.poly.map(([x, z]) => { const dx = x - cen[0]; const dz = z - cen[1]; const l = Math.hypot(dx, dz) || 1; const k = (l + ov * 1.3) / l; return [cen[0] + dx * k, Y0 + H - ov * t, cen[1] + dz * k]; });
      setM(solid, L.roofLayer, 0, 0.6, 0); solid.col = L.roofTint;
      for (let i = 0; i < 4; i++) {
        const a = ring[i]; const b = ring[(i + 1) % 4];
        const len = Math.hypot(b[0] - a[0], b[2] - a[2]);
        const mx = (a[0] + b[0]) / 2; const mz = (a[2] + b[2]) / 2; const sl = Math.hypot(apex[0] - mx, apex[2] - mz, apex[1] - a[1]);
        solid.poly([a, b, apex], [[0, 0], [len, 0], [len / 2, sl]], [0.85, 0.85, 1], [mx - cen[0], 1, mz - cen[1]]);
      }
      setM(solid, LAYER.wood, 0, 0.4, 0); solid.col = shade(L.trim, 0.9);
      for (let i = 0; i < 4; i++) {
        const a = ring[i]; const b = ring[(i + 1) % 4];
        const len = Math.hypot(b[0] - a[0], b[2] - a[2]);
        const out = [(a[0] + b[0]) / 2 - cen[0], 0, (a[2] + b[2]) / 2 - cen[1]];
        solid.poly([[a[0], a[1] - 0.18, a[2]], [b[0], b[1] - 0.18, b[2]], b, a], [[0, 0], [len, 0], [len, 0.18], [0, 0.18]], [0.75, 0.75, 0.85, 0.85], out);
        const ia = lot.poly[i]; const ib = lot.poly[(i + 1) % 4];
        solid.poly([[ia[0], a[1] - 0.18, ia[1]], [ib[0], b[1] - 0.18, ib[1]], [b[0], b[1] - 0.18, b[2]], [a[0], a[1] - 0.18, a[2]]], [[0, 0], [len, 0], [len, 0.5], [0, 0.5]], [0.45, 0.45, 0.6, 0.6], [0, -1, 0]);
      }
      if (r() < 0.6) { const cf = fr(cen[0] - 0.4, cen[1], 1, 0, Y0); setM(solid, LAYER.brick, 0, 0.9, SOLID_FLAG.wall); solid.col = [1, 0.95, 0.93]; boxF(solid, cf, 0, 0.8, H, H + rise + 0.9, -0.3, 0.3, 63 ^ 32, 0.8, 1); counts.chimneys += 1; }
    }
  }

  /* streets: asphalt, raised pavements with granite kerbs, crossings and lane marks ----------- */
  const { zc, parkX, parkZ, block: B, road: R } = plan.frame;
  const cityX = plan.cityX; const cityZ = plan.cityZ;
  setM(solid, LAYER.asphalt, 0, 0.5, 0); solid.col = [1, 1, 1];
  const ground = (x0, x1, z0, z1) => {
    // a coarse grid so the haze and the shadows have vertices to work with
    const nx = Math.max(1, Math.ceil((x1 - x0) / 160)); const nz = Math.max(1, Math.ceil((z1 - z0) / 160));
    for (let i = 0; i < nx; i++) {
      for (let k = 0; k < nz; k++) {
        const a = x0 + ((x1 - x0) * i) / nx; const b = x0 + ((x1 - x0) * (i + 1)) / nx;
        const c = z0 + ((z1 - z0) * k) / nz; const d = z0 + ((z1 - z0) * (k + 1)) / nz;
        solid.quad([a, -0.03, d], [b, -0.03, d], [b, -0.03, c], [a, -0.03, c], [a, d, b, d, b, c, a, c], ONE4, UPW);
      }
    }
  };
  ground(-cityX - 1200, -parkX, zc, cityZ + 1500);
  ground(parkX, cityX + 1200, zc, cityZ + 1500);
  ground(-parkX, parkX, parkZ, cityZ + 1500);
  const KY = 0.11;
  for (const blk of plan.blocks) {
    if (blk.tier === 2 && blk.kind !== "park") { // far: the pavement is a flat slab
      setM(solid, LAYER.paving, 0, 0.5, 0); solid.col = [0.9, 0.9, 0.9];
      solid.poly(blk.corners.map(([x, z]) => [x, KY, z]), blk.corners.map(([x, z]) => [x, z]), 1, [0, 1, 0]);
      continue;
    }
    const c = blk.corners; const inK = insetQuad(c, [0.3, 0.3, 0.3, 0.3]);
    const bcx = (c[0][0] + c[2][0]) / 2; const bcz = (c[0][1] + c[2][1]) / 2;
    // kerb tops and faces, the gutter's darker asphalt
    setM(solid, LAYER.granite, 0, 0.5, 0); solid.col = [0.86, 0.85, 0.83];
    for (let i = 0; i < 4; i++) {
      const a = c[i]; const b = c[(i + 1) % 4]; const ia = inK[i]; const ib = inK[(i + 1) % 4];
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      solid.quad([a[0], KY, a[1]], [ia[0], KY, ia[1]], [ib[0], KY, ib[1]], [b[0], KY, b[1]], [0, 0, 0, 0.3, len, 0.3, len, 0], [0.9, 0.95, 0.95, 0.9], UPW);
      solid.quad([b[0], -0.03, b[1]], [b[0], KY, b[1]], [a[0], KY, a[1]], [a[0], -0.03, a[1]], [len, 0, len, 0.14, 0, 0.14, 0, 0], [0.7, 0.9, 0.9, 0.7], [(a[0] + b[0]) / 2 - bcx, 0, (a[1] + b[1]) / 2 - bcz]);
    }
    const g0 = insetQuad(c, [-0.7, -0.7, -0.7, -0.7]);
    setM(solid, LAYER.asphalt, 0, 0.9, 0); solid.col = [0.92, 0.92, 0.92];
    for (let i = 0; i < 4; i++) {
      const a = c[i]; const b = c[(i + 1) % 4]; const ga = g0[i]; const gb = g0[(i + 1) % 4];
      solid.quad([ga[0], -0.027, ga[1]], [gb[0], -0.027, gb[1]], [b[0], -0.027, b[1]], [a[0], -0.027, a[1]], [ga[0], ga[1], gb[0], gb[1], b[0], b[1], a[0], a[1]], [1, 1, 0.72, 0.72], UPW);
    }
    if (blk.kind === "park" || blk.kind === "landmark") {
      setM(solid, LAYER.paving, 0, 0.6, 0); solid.col = [0.95, 0.95, 0.95];
      const q = insetQuad(inK, [2.2, 2.2, 2.2, 2.2]);
      for (let i = 0; i < 4; i++) { const a = inK[i]; const b = inK[(i + 1) % 4]; const qa = q[i]; const qb = q[(i + 1) % 4]; solid.quad([a[0], KY, a[1]], [qa[0], KY, qa[1]], [qb[0], KY, qb[1]], [b[0], KY, b[1]], [a[0], a[1], qa[0], qa[1], qb[0], qb[1], b[0], b[1]], ONE4, UPW); }
      if (blk.landmark) { setM(solid, LAYER.stone, 0, 0.7, 0); solid.col = [0.9, 0.88, 0.84]; } else { setM(solid, LAYER.garden, 0, 0, 0); solid.col = [1, 1, 1]; }
      solid.poly(q.map(([x, z]) => [x, KY + 0.01, z]), q.map(([x, z]) => [x, z]), 0.95, [0, 1, 0]);
      if (blk.landmark) { landmarkOn(q, blk.landmark); }
      continue;
    }
    // the pavement: from the kerb to the houses (the ring between the kerb and the building line)
    setM(solid, LAYER.paving, 0, 0.8, 0); solid.col = [0.8, 0.77, 0.72];
    const o = blk.outer;
    for (let i = 0; i < 4; i++) {
      const a = inK[i]; const b = inK[(i + 1) % 4]; const oa = o[i]; const ob = o[(i + 1) % 4];
      solid.quad([a[0], KY, a[1]], [oa[0], KY, oa[1]], [ob[0], KY, ob[1]], [b[0], KY, b[1]], [a[0], a[1], oa[0], oa[1], ob[0], ob[1], b[0], b[1]], [1, 0.72, 0.72, 1], UPW);
    }
    // the courtyard
    setM(solid, LAYER.garden, 0, 0, 0); solid.col = [0.9, 0.9, 0.85];
    solid.poly(blk.inner.map(([x, z]) => [x, KY + 0.005, z]), blk.inner.map(([x, z]) => [x, z]), 0.6, [0, 1, 0]);
  }
  // lane marks and zebra crossings: near and middle streets only
  setM(solid, LAYER.paint, 0, 0.3, SOLID_FLAG.paint); solid.col = [0.8, 0.79, 0.76];
  const warp = plan.warp;
  const mark = (x0, z0, x1, z1, w) => {
    const a = warp(x0, z0); const b = warp(x1, z1);
    let dx = b[0] - a[0]; let dz = b[1] - a[1]; const l = Math.hypot(dx, dz); dx /= l; dz /= l;
    const nx = -dz * w / 2; const nz = dx * w / 2;
    solid.quad([a[0] - nx, -0.02, a[1] - nz], [a[0] + nx, -0.02, a[1] + nz], [b[0] + nx, -0.02, b[1] + nz], [b[0] - nx, -0.02, b[1] - nz], [0, 0, w, 0, w, l, 0, l], ONE4, UPW);
  };
  const reach = plan.midR;
  for (let k = -Math.ceil((cityX + parkX) / B); parkX + k * B < cityX; k++) {
    const x = parkX + k * B + R / 2;
    if (Math.abs(x) > reach) { continue; }
    for (let j = 0; zc + j * B < Math.min(cityZ, reach); j++) {
      const z0 = zc + j * B + R; const z1 = zc + (j + 1) * B;
      if (Math.abs(x) < parkX && z1 < parkZ + 1) { continue; }
      if (Math.hypot(x, (z0 + z1) / 2) > reach) { continue; }
      for (let z = z0 + 6.5; z < z1 - 6.5; z += 6) { mark(x, z, x, z + 3, 0.13); }
      if (Math.hypot(x, z0) < 330) { for (let s = -R / 2 + 1; s < R / 2 - 0.6; s += 1.1) { mark(x + s, z0 + 0.8, x + s, z0 + 3.8, 0.55); } }
    }
  }
  for (let j = 0; zc + j * B < Math.min(cityZ, reach); j++) {
    const z = zc + j * B + R / 2;
    for (let k = -Math.ceil((cityX + parkX) / B); parkX + k * B < cityX; k++) {
      const x0 = parkX + k * B + R; const x1 = parkX + (k + 1) * B;
      if (x1 > -parkX && x0 < parkX && z < parkZ) { continue; }
      if (Math.hypot((x0 + x1) / 2, z) > reach) { continue; }
      for (let x = x0 + 6.5; x < x1 - 6.5; x += 6) { mark(x, z, x + 3, z, 0.13); }
      if (Math.hypot(x0, z) < 330) { for (let s = -R / 2 + 1; s < R / 2 - 0.6; s += 1.1) { mark(x0 + 0.8, z + s, x0 + 3.8, z + s, 0.55); } }
    }
  }

  /* street furniture positions: lamps along the pavements, bollards on the waterfront ---------- */
  const lamps = []; const bollards = [];
  for (const blk of plan.blocks) {
    if (blk.tier === 2 || !blk.edges.length) { continue; }
    for (const e of blk.edges) {
      for (let s = 6; s < e.L - 4; s += 24) {
        const x = e.a[0] + e.ux * s + e.nx * (plan.sidewalk - 0.6); const z = e.a[1] + e.uz * s + e.nz * (plan.sidewalk - 0.6);
        lamps.push([x, z, Math.atan2(e.nx, e.nz)]);
      }
    }
  }
  for (let x = parkX + 2; x < Math.min(cityX, 700); x += 3.2) { for (const sx of [-1, 1]) { const [wx, wz] = warp(sx * x, zc - 0.45); bollards.push([wx, wz, 0]); } }
  /* street life on the waterfront: cafe tables and umbrellas before the shops, benches on the quay,
     boats moored along it */
  const cafes = []; const umbrellas = []; const benches = []; const boats = [];
  for (const lot of plan.lots) {
    if (lot.kind !== "row" || lot.front !== "water") { continue; }
    const rr = rngOf(townHash("cafe:" + lot.id, plan.seed));
    if (rr() < 0.35) { continue; }
    const yaw = Math.atan2(-lot.uz, lot.ux);
    for (let s = 1.3; s < lot.W - 1.0; s += 2.5) {
      const x = lot.ox + lot.ux * s + (-lot.uz) * 2.2; const z = lot.oz + lot.uz * s + lot.ux * 2.2;
      cafes.push([x, z, yaw + (rr() - 0.5) * 0.5]);
      if (Math.round(s / 2.5) % 2 === 0) { umbrellas.push([x, z, rr() * 6.28, rr()]); }
    }
  }
  for (let x = parkX + 9; x < Math.min(cityX, 640); x += 17) { for (const sx of [-1, 1]) { const [wx, wz] = warp(sx * x, zc - 1.7); benches.push([wx, wz, 0]); } }
  {
    const rr = rngOf(townHash("boats", plan.seed));
    for (let x = parkX + 16; x < 560; x += 7 + rr() * 9) {
      for (const sx of [-1, 1]) {
        if (rr() < 0.3) { continue; }
        boats.push([sx * x, plan.frame.quayZ - 4.3 - rr() * 2.2, (rr() < 0.5 ? 0 : Math.PI) + (rr() - 0.5) * 0.25, rr(), 0.8 + rr() * 0.45]);
      }
    }
  }

  // cars parked along the kerbs of the near and middle streets (none at the crossings)
  const cars = [];
  for (const blk of plan.blocks) {
    if (blk.tier === 2 || blk.minD > 330) { continue; }
    const c = blk.corners; const bx = (c[0][0] + c[2][0]) / 2; const bz = (c[0][1] + c[2][1]) / 2;
    const rr = rngOf(townHash(`cars:${blk.j}:${blk.k}`, plan.seed));
    for (let i = 0; i < 4; i++) {
      if (blk.j === 0 && i === 3) { continue; } // not on the waterfront promenade's side
      const a = c[i]; const b = c[(i + 1) % 4]; const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const ux = (b[0] - a[0]) / L; const uz = (b[1] - a[1]) / L;
      let nx = -uz; let nz = ux; if ((a[0] - bx) * nx + (a[1] - bz) * nz < 0) { nx = -nx; nz = -nz; }
      for (let s = 7.5; s < L - 7.5; s += 5.4 + rr() * 0.8) {
        if (rr() < 0.38) { continue; }
        cars.push([a[0] + ux * s + nx * 1.15, a[1] + uz * s + nz * 1.15, Math.atan2(-uz, ux) + (rr() - 0.5) * 0.05, rr()]);
      }
    }
  }
  /* the two landmarks: a brick bell tower with a clock and a belfry, a stone church with a dome */
  function landmarkOn(q, kind) {
    const cx = (q[0][0] + q[1][0] + q[2][0] + q[3][0]) / 4; const cz = (q[0][1] + q[1][1] + q[2][1] + q[3][1]) / 4;
    const ring = (x, z, r, y0, y1, n, layer, col, metal = 0) => { // an n-sided upright prism's sides
      setM(solid, layer, metal, 0.5, SOLID_FLAG.wall); solid.col = col;
      for (let i = 0; i < n; i++) {
        const a = (i / n) * Math.PI * 2; const b = ((i + 1) / n) * Math.PI * 2;
        const pa = [x + Math.cos(a) * r, z + Math.sin(a) * r]; const pb = [x + Math.cos(b) * r, z + Math.sin(b) * r];
        const s0 = (i / n) * Math.PI * 2 * r; const s1 = ((i + 1) / n) * Math.PI * 2 * r;
        solid.quad([pa[0], Y0 + y0, pa[1]], [pb[0], Y0 + y0, pb[1]], [pb[0], Y0 + y1, pb[1]], [pa[0], Y0 + y1, pa[1]], [s0, y0, s1, y0, s1, y1, s0, y1], ONE4, [Math.cos((a + b) / 2), 0, Math.sin((a + b) / 2)]);
      }
    };
    const dome = (x, z, r, y0, k, layer, col, metal) => { // a slightly pointed dome, ribs of light stone
      const n = 20; const m = 7;
      setM(solid, layer, metal, 0.4, 0); solid.col = col;
      const pt = (i, j) => { const a = (i / n) * Math.PI * 2; const t = (j / m) * Math.PI / 2; const rr = Math.cos(t) * r; return [x + Math.cos(a) * rr, Y0 + y0 + Math.sin(t) * r * k, z + Math.sin(a) * rr]; };
      for (let j = 0; j < m; j++) {
        for (let i = 0; i < n; i++) {
          const a = pt(i, j); const b = pt(i + 1, j); const c = pt(i + 1, j + 1); const d = pt(i, j + 1);
          const out = [(a[0] + c[0]) / 2 - x, (a[1] + c[1]) / 2 - (Y0 + y0) + 0.01, (a[2] + c[2]) / 2 - z];
          if (j === m - 1) { solid.poly([a, b, c], [[i, j], [i + 1, j], [i + 0.5, j + 1]], 1, out); } else { solid.quad(a, b, c, d, [i, j, i + 1, j, i + 1, j + 1, i, j + 1], ONE4, out); }
        }
      }
    };
    if (kind === "tower") {
      const s = 7.5; const f = fr(cx + s / 2, cz - s / 2, -1, 0, Y0); // its face toward the water
      setM(solid, LAYER.brick, 0, 0.8, SOLID_FLAG.wall); solid.col = [1.0, 0.93, 0.88];
      boxF(solid, f, 0, s, 0, 38, -s, 0, 63 ^ 32, 0.75, 1);
      setM(solid, LAYER.stone, 0, 0.7, 0); solid.col = [0.86, 0.82, 0.74];
      for (const [u0, w0] of [[-0.25, -0.35], [s - 0.35, -0.35], [-0.25, -s - 0.25], [s - 0.35, -s - 0.25]]) { boxF(solid, f, u0, u0 + 0.6, 0, 38, w0, w0 + 0.6, 63 ^ 32, 0.8, 1); }
      for (const h of [0, 12, 24, 31.5]) { boxF(solid, f, -0.35, s + 0.35, h, h + (h ? 0.45 : 1.4), -s - 0.35, 0.35, 63 ^ 32, 0.8, 1); }
      // the belfry: corner piers round a dark open core, arches as dark bays, a cornice above
      boxF(solid, f, -0.35, s + 0.35, 38, 38.4, -s - 0.35, 0.35, 63 ^ 32, 0.9, 1);
      setM(solid, LAYER.brick, 0, 0.8, SOLID_FLAG.wall); solid.col = [1.0, 0.93, 0.88];
      for (const [u0, w0] of [[0, -1.6], [s - 1.6, -1.6], [0, -s], [s - 1.6, -s]]) { boxF(solid, f, u0, u0 + 1.6, 38.4, 45, w0, w0 + 1.6, 63 ^ 32, 0.85, 1); }
      for (const [u0, u1, w0, w1] of [[1.6, s - 1.6, -0.5, 0], [1.6, s - 1.6, -s, -s + 0.5], [0, 0.5, -s + 1.6, -1.6], [s - 0.5, s, -s + 1.6, -1.6]]) { boxF(solid, f, u0, u1, 43.6, 45, w0, w1, 63 ^ 32, 0.9, 1); }
      setM(solid, LAYER.paint, 0, 0, 0); solid.col = [0.05, 0.045, 0.04];
      boxF(solid, f, 0.5, s - 0.5, 38.4, 43.6, -s + 0.5, -0.5, 63 ^ 32, 0.4, 0.4);
      setM(solid, LAYER.stone, 0, 0.7, 0); solid.col = [0.86, 0.82, 0.74];
      profileF(solid, f, -0.4, s + 0.4, 45, [[0, 0], [0.3, 0.1], [0.45, 0.35], [0.45, 0.6], [0, 0.6]], 0.9);
      // the clock faces
      for (const [fu, fw, ux] of [[0, 0, 1], [s, -s, -1]]) {
        const cf = fr(f.ox + f.ux * fu + f.nx * fw, f.oz + f.uz * fu + f.nz * fw, ux * f.ux, ux * f.uz, Y0);
        const c = s / 2; const yc = 28; const R1 = 1.6;
        setM(solid, LAYER.paint, 0, 0.2, 0); solid.col = [0.9, 0.86, 0.76];
        const pts = []; const uvs = [];
        for (let i = 0; i < 24; i++) { const a = (i / 24) * Math.PI * 2; pts.push(P(cf, c + Math.cos(a) * R1, yc + Math.sin(a) * R1, 0.06)); uvs.push([Math.cos(a), Math.sin(a)]); }
        solid.poly(pts, uvs, 1, [cf.nx, 0, cf.nz]);
        setM(solid, LAYER.zinc, 0.6, 0, 0); solid.col = [0.06, 0.06, 0.06];
        boxF(solid, cf, c - 0.05, c + 0.05, yc, yc + 1.2, 0.06, 0.1, 1, 1, 1);
        boxF(solid, cf, c - 0.04, c + 0.9, yc - 0.04, yc + 0.04, 0.06, 0.1, 1, 1, 1);
      }
      // the spire: four slopes of green copper and a finial
      const top = 45.6; const apex = [cx, Y0 + top + 9.5, cz]; const e = 0.45;
      const cs = [P(f, -e, top, e), P(f, s + e, top, e), P(f, s + e, top, -s - e), P(f, -e, top, -s - e)];
      setM(solid, LAYER.zinc, 0.5, 0.4, 0); solid.col = [0.42, 0.62, 0.54];
      for (let i = 0; i < 4; i++) { const a = cs[i]; const b = cs[(i + 1) % 4]; solid.poly([a, b, apex], [[0, 0], [s, 0], [s / 2, 9.5]], [0.9, 0.9, 1], [(a[0] + b[0]) / 2 - cx, 0.4, (a[2] + b[2]) / 2 - cz]); }
      boxF(solid, fr(cx - 0.08, cz - 0.08, 1, 0, Y0), 0, 0.16, top + 9.3, top + 11.2, -0.16, 0, 63 ^ 32, 1, 1);
    } else {
      // the church: a nave toward the water, a drum and dome over its crossing, a lantern on top
      const Wn = 13; const Ln = 26; const Hn = 16;
      const g2 = fr(cx + Wn / 2, cz - Ln / 2, -1, 0, Y0); // front toward -z
      setM(solid, LAYER.stone, 0, 0.6, SOLID_FLAG.wall); solid.col = [0.93, 0.88, 0.8];
      boxF(solid, g2, 0, Wn, 0, Hn, -Ln, 0, 63 ^ 32, 0.75, 1);
      // tall dark windows down the nave's sides and a round window in the front
      setM(solid, LAYER.paint, 0, 0, 0); solid.col = [0.06, 0.06, 0.07];
      for (let w = -4; w > -Ln + 3; w -= 4.5) { boxF(solid, g2, -0.05, 0, 5, 11, w - 1.0, w, 8, 1, 1); boxF(solid, g2, Wn, Wn + 0.05, 5, 11, w - 1.0, w, 4, 1, 1); }
      const rose = []; const ruv = [];
      for (let i = 0; i < 24; i++) { const a = (i / 24) * Math.PI * 2; rose.push(P(g2, Wn / 2 + Math.cos(a) * 1.8, 11 + Math.sin(a) * 1.8, 0.05)); ruv.push([Math.cos(a), Math.sin(a)]); }
      solid.poly(rose, ruv, 1, [g2.nx, 0, g2.nz]);
      boxF(solid, g2, Wn / 2 - 1.3, Wn / 2 + 1.3, 0, 4.6, 0, 0.05, 1, 0.8, 1);
      setM(solid, LAYER.stone, 0, 0.6, 0); solid.col = [0.95, 0.9, 0.82];
      profileF(solid, g2, -0.3, Wn + 0.3, Hn, [[0, 0], [0.25, 0.1], [0.4, 0.3], [0.4, 0.55], [0, 0.55]], 0.9);
      for (const u of [0.6, Wn - 1.4, Wn / 2 - 3.2, Wn / 2 + 2.4]) { boxF(solid, g2, u, u + 0.8, 0, Hn, 0, 0.35, 1 | 4 | 8, 0.8, 1); }
      // the pediment and the nave's roof
      const pr = Hn + 0.55; const ph = 4.2;
      solid.poly([P(g2, -0.3, pr, 0.4), P(g2, Wn + 0.3, pr, 0.4), P(g2, Wn / 2, pr + ph, 0.4)], [[0, 0], [Wn, 0], [Wn / 2, ph]], 0.95, [g2.nx, 0, g2.nz]);
      setM(solid, LAYER.tile, 0, 0.5, 0); solid.col = [0.95, 0.85, 0.8];
      solid.quad(P(g2, -0.3, pr, 0.4), P(g2, -0.3, pr, -Ln - 0.3), P(g2, Wn / 2, pr + ph, -Ln - 0.3), P(g2, Wn / 2, pr + ph, 0.4), [0, 0, Ln, 0, Ln, 7, 0, 7], ONE4, [-g2.ux, 1, -g2.uz]);
      solid.quad(P(g2, Wn + 0.3, pr, -Ln - 0.3), P(g2, Wn + 0.3, pr, 0.4), P(g2, Wn / 2, pr + ph, 0.4), P(g2, Wn / 2, pr + ph, -Ln - 0.3), [0, 0, Ln, 0, Ln, 7, 0, 7], ONE4, [g2.ux, 1, g2.uz]);
      setM(solid, LAYER.stone, 0, 0.6, 0); solid.col = [0.93, 0.88, 0.8];
      solid.poly([P(g2, Wn + 0.3, pr, -Ln - 0.3), P(g2, -0.3, pr, -Ln - 0.3), P(g2, Wn / 2, pr + ph, -Ln - 0.3)], [[0, 0], [Wn, 0], [Wn / 2, ph]], 0.95, [-g2.nx, 0, -g2.nz]);
      // the drum, the dome and the lantern over the crossing
      const dc = P(g2, Wn / 2, 0, -Ln * 0.62);
      ring(dc[0], dc[2], 5.6, Hn - 1, Hn + 6.5, 20, LAYER.stone, [0.93, 0.88, 0.8]);
      setM(solid, LAYER.paint, 0, 0, 0); solid.col = [0.07, 0.07, 0.08];
      for (let i = 0; i < 8; i++) { const a = (i / 8) * Math.PI * 2; const wf = fr(dc[0] + Math.cos(a) * 5.62 - Math.sin(a) * 0.5, dc[2] + Math.sin(a) * 5.62 + Math.cos(a) * 0.5, Math.sin(a), -Math.cos(a), Y0); boxF(solid, wf, 0, 1.0, Hn + 1.6, Hn + 4.6, 0, 0.02, 1, 1, 1); }
      ring(dc[0], dc[2], 5.95, Hn + 6.5, Hn + 7.1, 20, LAYER.stone, [0.97, 0.92, 0.84]);
      dome(dc[0], dc[2], 5.8, Hn + 7.1, 1.18, LAYER.zinc, [0.5, 0.6, 0.58], 0.4);
      ring(dc[0], dc[2], 0.95, Hn + 7.1 + 5.8 * 1.18 - 0.2, Hn + 7.1 + 5.8 * 1.18 + 2.4, 8, LAYER.stone, [0.95, 0.9, 0.82]);
      dome(dc[0], dc[2], 1.1, Hn + 7.1 + 5.8 * 1.18 + 2.4, 1.6, LAYER.zinc, [0.5, 0.6, 0.58], 0.4);
    }
  }

  return { solid, facade, glass, rail, sign, far: plan.far, lamps, bollards, cafes, umbrellas, benches, boats, cars, counts };
}

// the wall of a facade between u0..u1 and v0..v1, cut by rectangular openings, split at breaks
function wallOpenings(g, f, u0, u1, v0, v1, ops, breaks, aoAt) {
  const vs = [v0, v1];
  for (const o of ops) { vs.push(o.v0, o.v1); }
  for (const b of breaks) { vs.push(b); }
  const ys = [...new Set(vs.map((v) => Math.round(clamp(v, v0, v1) * 1000) / 1000))].sort((a, b) => a - b);
  for (let i = 0; i < ys.length - 1; i++) {
    const a = ys[i]; const b = ys[i + 1]; if (b - a < 1e-3) { continue; }
    const mid = (a + b) / 2;
    const cut = ops.filter((o) => o.v0 <= mid && o.v1 >= mid).sort((p, q) => p.u0 - q.u0);
    let u = u0;
    const seg = (x0, x1) => { if (x1 - x0 < 1e-3) { return; } g.quad(P(f, x0, a, 0), P(f, x1, a, 0), P(f, x1, b, 0), P(f, x0, b, 0), [x0, a, x1, a, x1, b, x0, b], [aoAt(x0, a), aoAt(x1, a), aoAt(x1, b), aoAt(x0, b)]); };
    for (const o of cut) { seg(u, Math.max(u, o.u0)); u = Math.max(u, o.u1); }
    seg(u, u1);
  }
}

/* The far town: instanced blocks --------------------------------------------------------------- */
function unitSlab() {
  // four walls and a top, 1 x 1 x 1 with its base at the origin; aUnit: (u, v, which scale u spans)
  const g = new THREE.BufferGeometry();
  const pos = []; const nor = []; const unit = []; const tan = []; const idx = [];
  const face = (p, n, t, axis) => {
    const b = pos.length / 3;
    p.forEach((q, i) => { pos.push(...q); nor.push(...n); tan.push(...t); unit.push([0, 1, 1, 0][i], [0, 0, 1, 1][i], axis); });
    idx.push(b, b + 1, b + 2, b, b + 2, b + 3);
  };
  face([[-0.5, 0, 0.5], [0.5, 0, 0.5], [0.5, 1, 0.5], [-0.5, 1, 0.5]], [0, 0, 1], [1, 0, 0], 0);
  face([[0.5, 0, -0.5], [-0.5, 0, -0.5], [-0.5, 1, -0.5], [0.5, 1, -0.5]], [0, 0, -1], [-1, 0, 0], 0);
  face([[0.5, 0, 0.5], [0.5, 0, -0.5], [0.5, 1, -0.5], [0.5, 1, 0.5]], [1, 0, 0], [0, 0, -1], 1);
  face([[-0.5, 0, -0.5], [-0.5, 0, 0.5], [-0.5, 1, 0.5], [-0.5, 1, -0.5]], [-1, 0, 0], [0, 0, 1], 1);
  face([[-0.5, 1, 0.5], [0.5, 1, 0.5], [0.5, 1, -0.5], [-0.5, 1, -0.5]], [0, 1, 0], [1, 0, 0], 2);
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute("aUnit", new THREE.Float32BufferAttribute(unit, 3));
  g.setAttribute("aTan", new THREE.Float32BufferAttribute(tan, 3));
  g.setAttribute("aUvM", new THREE.Float32BufferAttribute(new Array((pos.length / 3) * 2).fill(0), 2));
  g.setAttribute("color", new THREE.Float32BufferAttribute(new Array(pos.length).fill(1), 3));
  g.setIndex(idx);
  return g;
}
function unitGable() {
  // a gabled roof over 1 x 1 (ridge along x), height 1
  const g = new THREE.BufferGeometry();
  const pos = []; const nor = []; const unit = []; const idx = [];
  const add = (p, uv) => { pos.push(...p); unit.push(uv[0], uv[1], 0); return pos.length / 3 - 1; };
  const quad = (a, b, c, d) => { const i = [a, b, c, d].map(([p, uv]) => add(p, uv)); idx.push(i[0], i[1], i[2], i[0], i[2], i[3]); };
  quad([[-0.5, 0, 0.5], [0, 0]], [[0.5, 0, 0.5], [1, 0]], [[0.5, 1, 0], [1, 1]], [[-0.5, 1, 0], [0, 1]]);
  quad([[0.5, 0, -0.5], [0, 0]], [[-0.5, 0, -0.5], [1, 0]], [[-0.5, 1, 0], [1, 1]], [[0.5, 1, 0], [0, 1]]);
  const tri = (a, b, c) => { idx.push(add(a, [0, 0]), add(b, [1, 0]), add(c, [0.5, 0.5])); };
  tri([0.5, 0, 0.5], [0.5, 0, -0.5], [0.5, 1, 0]); tri([-0.5, 0, -0.5], [-0.5, 0, 0.5], [-0.5, 1, 0]);
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx); g.computeVertexNormals();
  g.setAttribute("aUnit", new THREE.Float32BufferAttribute(unit, 3));
  g.setAttribute("aUvM", new THREE.Float32BufferAttribute(new Array((pos.length / 3) * 2).fill(0), 2));
  g.setAttribute("color", new THREE.Float32BufferAttribute(new Array(pos.length).fill(1), 3));
  return g;
}
// a street lamp: a fluted post, a curved arm and a lantern (one unit geometry, instanced)
function unitLamp() {
  const g = new Geo();
  const f = fr(0, 0, 1, 0, 0);
  g.mat = [LAYER.zinc, 0.7, 0.2, 0]; g.col = [0.07, 0.075, 0.08];
  boxF(g, f, -0.14, 0.14, 0, 0.5, -0.14, 0.14, 63 ^ 32, 0.7, 0.9);
  boxF(g, f, -0.06, 0.06, 0.5, 4.2, -0.06, 0.06, 63 ^ 32 ^ 16, 0.9, 1);
  boxF(g, f, -0.04, 0.04, 4.1, 4.16, -0.04, 1.0, 63, 1, 1);
  boxF(g, f, -0.16, 0.16, 3.62, 3.66, 0.68, 1.02, 63, 1, 1);
  boxF(g, f, -0.2, 0.2, 4.0, 4.06, 0.64, 1.06, 63, 1, 1);
  g.mat = [LAYER.paint, 0, 0, SOLID_FLAG.lamp]; g.col = [1.0, 0.86, 0.62];
  boxF(g, f, -0.13, 0.13, 3.66, 4.0, 0.72, 0.98, 63 ^ 32 ^ 16, 1, 1);
  return g.geometry();
}
function unitBollard() {
  const g = new Geo();
  const f = fr(0, 0, 1, 0, 0);
  g.mat = [LAYER.zinc, 0.6, 0.3, 0]; g.col = [0.1, 0.1, 0.11];
  boxF(g, f, -0.09, 0.09, 0, 0.75, -0.09, 0.09, 63 ^ 32, 0.75, 1);
  boxF(g, f, -0.11, 0.11, 0.75, 0.82, -0.11, 0.11, 63 ^ 32, 1, 1);
  return g.geometry();
}

// an upright n-sided prism (sides and top) into a Geo
function prism(g, x, z, r, y0, y1, n, top = true) {
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2; const b = ((i + 1) / n) * Math.PI * 2;
    const pa = [x + Math.cos(a) * r, z + Math.sin(a) * r]; const pb = [x + Math.cos(b) * r, z + Math.sin(b) * r];
    g.quad([pa[0], y0, pa[1]], [pb[0], y0, pb[1]], [pb[0], y1, pb[1]], [pa[0], y1, pa[1]], [0, y0, 1, y0, 1, y1, 0, y1], ONE4, [Math.cos((a + b) / 2), 0, Math.sin((a + b) / 2)]);
  }
  if (top) { const pts = []; for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2; pts.push([x + Math.cos(a) * r, y1, z + Math.sin(a) * r]); } g.poly(pts, pts.map((p) => [p[0], p[2]]), 1, UPW); }
}
// a cafe table with two chairs
function unitCafe() {
  const g = new Geo(); const f = fr(0, 0, 1, 0, 0);
  g.mat = [LAYER.zinc, 0.6, 0.2, 0]; g.col = [0.12, 0.12, 0.13];
  prism(g, 0, 0, 0.035, 0, 0.72, 6, false); prism(g, 0, 0, 0.22, 0, 0.03, 8);
  g.mat = [LAYER.granite, 0, 0.1, 0]; g.col = [0.95, 0.94, 0.92];
  prism(g, 0, 0, 0.36, 0.72, 0.75, 12);
  for (const s of [-1, 1]) {
    g.mat = [LAYER.wood, 0, 0.2, 0]; g.col = s > 0 ? [0.55, 0.38, 0.22] : [0.5, 0.34, 0.2];
    boxF(g, f, -0.21, 0.21, 0.44, 0.48, s * 0.48 - 0.21, s * 0.48 + 0.21, 63 ^ 32, 0.8, 1);
    boxF(g, f, -0.21, 0.21, 0.48, 0.9, s > 0 ? 0.67 : -0.69, s > 0 ? 0.69 : -0.67, 63 ^ 32, 0.85, 1);
    g.mat = [LAYER.zinc, 0.6, 0.2, 0]; g.col = [0.12, 0.12, 0.13];
    for (const u of [-0.18, 0.18]) { for (const w of [0.3, 0.66]) { boxF(g, f, u - 0.012, u + 0.012, 0, 0.44, s * w - 0.012, s * w + 0.012, 63 ^ 32 ^ 16, 0.7, 0.9); } }
  }
  return g.geometry();
}
// a market umbrella: a pole, an eight-sided canopy and its valance (coloured per copy)
function unitUmbrella() {
  const g = new Geo();
  g.mat = [LAYER.wood, 0, 0.1, 0]; g.col = [0.9, 0.86, 0.8];
  prism(g, 0, 0, 0.03, 0, 2.45, 6, false);
  g.mat = [LAYER.fabric, 0, 0.3, 0]; g.col = [1, 1, 1];
  const n = 8; const R = 1.35; const rim = 2.12; const apex = 2.5;
  for (let i = 0; i < n; i++) {
    const a = ((i + 0.5) / n) * Math.PI * 2; const b = ((i + 1.5) / n) * Math.PI * 2;
    const pa = [Math.cos(a) * R, rim, Math.sin(a) * R]; const pb = [Math.cos(b) * R, rim, Math.sin(b) * R];
    const mid = [(pa[0] + pb[0]) / 2, 0.3, (pa[2] + pb[2]) / 2];
    g.poly([pa, pb, [0, apex, 0]], [[0, 0], [1, 0], [0.5, 1.4]], [0.95, 0.95, 1], mid);
    g.poly([pb, pa, [0, apex - 0.02, 0]], [[0, 0], [1, 0], [0.5, 1.4]], [0.55, 0.55, 0.7], [-mid[0], -1, -mid[2]]);
    g.quad([pa[0], rim - 0.2, pa[2]], [pb[0], rim - 0.2, pb[2]], pb, pa, [0, 0, 1, 0, 1, 0.2, 0, 0.2], [0.9, 0.9, 1, 1], [mid[0], 0, mid[2]]);
  }
  return g.geometry();
}
// a quay bench: wooden slats on two cast-iron ends
function unitBench() {
  const g = new Geo(); const f = fr(0, 0, 1, 0, 0);
  g.mat = [LAYER.zinc, 0.6, 0.3, 0]; g.col = [0.09, 0.1, 0.1];
  for (const u of [-0.8, 0.8]) { boxF(g, f, u - 0.03, u + 0.03, 0, 0.45, -0.25, 0.25, 63 ^ 32, 0.7, 0.9); boxF(g, f, u - 0.03, u + 0.03, 0.45, 0.85, 0.2, 0.28, 63 ^ 32, 0.8, 0.9); }
  g.mat = [LAYER.wood, 0, 0.4, 0]; g.col = [0.5, 0.33, 0.2];
  for (let i = 0; i < 4; i++) { const w = -0.22 + i * 0.12; boxF(g, f, -0.95, 0.95, 0.43, 0.47, w, w + 0.09, 63 ^ 32, 0.8, 1); }
  for (let i = 0; i < 3; i++) { const v = 0.55 + i * 0.1; boxF(g, f, -0.95, 0.95, v, v + 0.07, 0.24, 0.27, 63 ^ 32, 0.85, 1); }
  return g.geometry();
}
// a small wooden boat: a lofted hull (coloured per copy) and its deck and thwarts
function unitBoat() {
  const hull = new Geo(); const deck = new Geo();
  hull.mat = [LAYER.paint, 0, 0.6, SOLID_FLAG.glassy]; hull.col = [1, 1, 1];
  const N = 14; const Lb = 6.2; const B2 = 1.05; const D = 0.9;
  const sec = (t) => {
    const b = B2 * Math.pow(Math.max(0, 1 - Math.pow(t, 2.6)), 0.5) * (0.86 + 0.14 * Math.min(1, t * 6));
    const sh = 0.3 * t * t; const d = D * (1 - 0.2 * t); const x = -Lb / 2 + t * Lb;
    return [[x, sh, b], [x, sh - d * 0.55, b * 0.82], [x, -d + sh * 0.4, 0]];
  };
  for (let i = 0; i < N; i++) {
    const a = sec(i / N); const b = sec((i + 1) / N);
    for (const side of [1, -1]) {
      for (let k = 0; k < 2; k++) {
        const p = (s, j) => [s[j][0], s[j][1], s[j][2] * side];
        hull.quad(p(a, k), p(b, k), p(b, k + 1), p(a, k + 1), [a[0][0], k, b[0][0], k, b[0][0], k + 1, a[0][0], k + 1], k ? [0.8, 0.8, 0.75, 0.75] : [1, 1, 0.85, 0.85], [0, -0.3, side]);
      }
    }
  }
  const s0 = sec(0);
  hull.poly([s0[0], s0[1], s0[2], [s0[1][0], s0[1][1], -s0[1][2]], [s0[0][0], s0[0][1], -s0[0][2]]], [[1, 0], [0.8, -0.5], [0, -0.9], [-0.8, -0.5], [-1, 0]], 0.9, [-1, 0, 0]);
  deck.mat = [LAYER.wood, 0, 0.4, 0]; deck.col = [0.55, 0.4, 0.26];
  for (let i = 0; i < N; i++) {
    const a = sec(i / N); const b = sec((i + 1) / N); const y = (q) => q[0][1] - 0.1;
    deck.quad([a[0][0], y(a), a[0][2]], [b[0][0], y(b), b[0][2]], [b[0][0], y(b), -b[0][2]], [a[0][0], y(a), -a[0][2]], [a[0][0], 0, b[0][0], 0, b[0][0], 1, a[0][0], 1], [0.7, 0.7, 0.7, 0.7], UPW);
  }
  const f = fr(0, 0, 1, 0, 0);
  for (const x of [-1.6, 0.1]) { boxF(deck, f, x, x + 0.25, 0.0, 0.06, -0.9, 0.9, 63 ^ 32, 0.8, 1); }
  return { hull: hull.geometry(), deck: deck.geometry() };
}

// a parked car: an extruded body and glasshouse from side profiles, four wheels (body coloured per copy)
function unitCar() {
  const g = new Geo();
  const extrude = (prof, half, layer, col, flag) => {
    g.mat = [layer, flag === SOLID_FLAG.glassy ? 0.2 : 0.3, 0.3, flag]; g.col = col;
    const L = prof.map(([x, y]) => [x, y, half]); const R = prof.map(([x, y]) => [x, y, -half]);
    g.poly(L, prof.map(([x, y]) => [x, y]), 0.95, [0, 0, 1]);
    g.poly(R, prof.map(([x, y]) => [x, y]), 0.95, [0, 0, -1]);
    for (let i = 0; i < prof.length; i++) {
      const a = prof[i]; const b = prof[(i + 1) % prof.length];
      const out = [b[1] - a[1], -(b[0] - a[0]), 0]; // the profile runs clockwise seen from +z: (dy, -dx) points out
      g.quad([a[0], a[1], half], [a[0], a[1], -half], [b[0], b[1], -half], [b[0], b[1], half], [0, 0, 1, 0, 1, 1, 0, 1], [0.9, 0.9, 0.9, 0.9], out);
    }
  };
  extrude([[-2.15, 0.32], [-2.18, 0.74], [-1.95, 0.9], [1.45, 0.94], [2.12, 0.74], [2.16, 0.36], [1.75, 0.3], [-1.75, 0.3]].reverse(), 0.88, LAYER.paint, [1, 1, 1], SOLID_FLAG.clean);
  extrude([[-1.62, 0.92], [-1.2, 1.4], [0.42, 1.44], [1.18, 0.95]].reverse(), 0.74, LAYER.paint, [0.06, 0.07, 0.08], SOLID_FLAG.glassy);
  g.mat = [LAYER.asphalt, 0, 0.2, 0]; g.col = [0.35, 0.35, 0.36];
  for (const x of [-1.35, 1.35]) {
    for (const s of [-1, 1]) {
      const n = 7; const r = 0.33; const z0 = s * 0.8; const z1 = s * 0.93;
      for (let i = 0; i < n; i++) {
        const a = (i / n) * Math.PI * 2; const b = ((i + 1) / n) * Math.PI * 2;
        const pa = [x + Math.cos(a) * r, 0.33 + Math.sin(a) * r]; const pb = [x + Math.cos(b) * r, 0.33 + Math.sin(b) * r];
        g.quad([pa[0], pa[1], z0], [pb[0], pb[1], z0], [pb[0], pb[1], z1], [pa[0], pa[1], z1], [0, 0, 1, 0, 1, 1, 0, 1], ONE4, [Math.cos((a + b) / 2), Math.sin((a + b) / 2), 0]);
      }
      const rim = []; for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2; rim.push([x + Math.cos(a) * r, 0.33 + Math.sin(a) * r, z1]); }
      g.poly(rim, rim.map((p) => [p[0], p[1]]), 0.8, [0, 0, s]);
    }
  }
  return g.geometry();
}

/* The sign atlas: generic shop words on painted boards (a canvas; none without a document) ---- */
function signAtlas() {
  if (typeof document === "undefined") { return null; }
  const W = 1024; const H = 1024; const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d");
  const r = rngOf(4242);
  SIGNS.forEach((word, i) => {
    const x = (i % 2) * 512; const y = Math.floor(i / 2) * 64;
    const board = SIGN_BOARD[i % SIGN_BOARD.length];
    const bc = "#" + board.toString(16).padStart(6, "0");
    g.fillStyle = bc; g.fillRect(x, y, 512, 64);
    const light = (board >> 16) > 0xa0;
    g.strokeStyle = light ? "rgba(60,40,20,0.7)" : "rgba(220,190,120,0.7)"; g.lineWidth = 2; g.strokeRect(x + 6, y + 6, 500, 52);
    const serif = r() < 0.6;
    g.font = `${serif ? "bold" : "600"} 38px ${serif ? "'Nimbus Roman', 'Times New Roman', Georgia, serif" : "Lato, 'Helvetica Neue', Arial, sans-serif"}`;
    g.textAlign = "center"; g.textBaseline = "middle";
    g.fillStyle = light ? "#2a2018" : r() < 0.5 ? "#e8c77a" : "#efe8d8";
    const spaced = word.split("").join(String.fromCharCode(8202));
    g.fillText(spaced, x + 256, y + 34, 470);
  });
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}

/* Districts: the town cut into squares, smaller near the plaza, so what lies out of view is left out --- */
function districtOf(x, z) {
  const r = Math.max(Math.abs(x), Math.abs(z)); const size = r < 110 ? 110 : r < 440 ? 220 : 600;
  return size * 1e4 + Math.floor(x / size) * 100 + Math.floor(z / size);
}
// a merged surface as one part per district, each with its own vertices (so a part is sent to the GPU
// when it is first seen): {attributes: {name: Float32Array}, index, sphere: [x, y, z, r]}
function byDistrict(geo) {
  const pos = geo.a.position; const lists = new Map();
  for (let i = 0; i < geo.ni; i += 3) {
    const a = geo.idx[i]; const b = geo.idx[i + 1]; const c = geo.idx[i + 2];
    const k = districtOf((pos[a * 3] + pos[b * 3] + pos[c * 3]) / 3, (pos[a * 3 + 2] + pos[b * 3 + 2] + pos[c * 3 + 2]) / 3);
    let l = lists.get(k); if (!l) { l = []; lists.set(k, l); }
    l.push(a, b, c);
  }
  const to = new Int32Array(geo.n).fill(-1); const box = new THREE.Box3(); const v = new THREE.Vector3(); const ball = new THREE.Sphere();
  return [...lists.values()].map((l) => {
    const from = []; const index = new Uint32Array(l.length);
    l.forEach((i, j) => { if (to[i] < 0) { to[i] = from.length; from.push(i); } index[j] = to[i]; });
    const attributes = {};
    for (const k in geo.spec) {
      const s = geo.spec[k]; const src = geo.a[k]; const out = new Float32Array(from.length * s);
      for (let j = 0; j < from.length; j++) { for (let c = 0; c < s; c++) { out[j * s + c] = src[from[j] * s + c]; } }
      attributes[k] = out;
    }
    box.makeEmpty();
    for (const i of from) { to[i] = -1; box.expandByPoint(v.fromArray(pos, i * 3)); }
    box.getBoundingSphere(ball);
    return { attributes, index, sphere: [...ball.center.toArray(), ball.radius] };
  });
}
// copies of one thing, one group per district: {n, matrices, tints, attributes: {name: [size, data]}, sphere}
function copiesOf(unit, list, { at, place, tint = null, attrs = {} }) {
  const groups = new Map();
  list.forEach((it) => { const [x, z] = at(it); const k = districtOf(x, z); if (!groups.has(k)) { groups.set(k, []); } groups.get(k).push(it); });
  const m4 = new THREE.Matrix4(); const col = new THREE.Color(); const ball = new THREE.Sphere(); const all = new THREE.Sphere();
  if (!unit.boundingSphere) { unit.computeBoundingSphere(); }
  return [...groups.values()].map((its) => {
    const n = its.length; const matrices = new Float32Array(n * 16); const tints = tint ? new Float32Array(n * 3) : null; const attributes = {};
    all.makeEmpty();
    its.forEach((it, i) => {
      place(it, m4); m4.toArray(matrices, i * 16); all.union(ball.copy(unit.boundingSphere).applyMatrix4(m4));
      if (tint) { tint(it, col); col.toArray(tints, i * 3); }
    });
    for (const k in attrs) { const [size, of] = attrs[k]; const data = new Float32Array(n * size); its.forEach((it, i) => data.set(of(it), i * size)); attributes[k] = [size, data]; }
    return { n, matrices, tints, attributes, sphere: [...all.center.toArray(), all.radius] };
  });
}

/* The kit: everything the town is made of, as plain arrays (a worker makes it, so the page never waits
   for it); the same options make the same kit. ---------------------------------------------------- */
const UNIT = {
  "town-far-walls": unitSlab, "town-far-roofs": unitGable, "town-lamps": unitLamp, "town-bollards": unitBollard,
  "town-cafes": unitCafe, "town-benches": unitBench, "town-umbrellas": unitUmbrella, "town-cars": unitCar,
};
export function townKit(opts) {
  const o = { cityX: 1800, cityZ: 1500, seed: 1, quality: "high", ...opts };
  const plan = planTown(o);
  const tBuild = now();
  const built = buildTown(plan);
  const surfaces = {};
  for (const k of ["solid", "facade", "glass", "rail", "sign"]) { surfaces[k] = { spec: built[k].spec, parts: byDistrict(built[k]) }; }
  const copies = {}; const q = new THREE.Quaternion(); const s = new THREE.Vector3(); const p = new THREE.Vector3(); const UPV = new THREE.Vector3(0, 1, 0);
  const add = (name, list, how) => { copies[name] = copiesOf(UNIT[name](), list, how); };
  // the far town
  const blocks = plan.far.map((b) => {
    const L = b.design; const len = Math.hypot(b.b[0] - b.a[0], b.b[1] - b.a[1]);
    const nx = -b.uz; const nz = b.ux; // outward
    const mm = Math.max(0.7, Math.min(1.1, len * 0.1)); const nb = Math.max(1, Math.round((len - 2 * mm) / L.bay));
    return { b, L, len, mm, nb, bay: (len - 2 * mm) / nb, yaw: Math.atan2(-b.uz, b.ux), x: (b.a[0] + b.b[0]) / 2 - nx * b.d / 2, z: (b.a[1] + b.b[1]) / 2 - nz * b.d / 2 };
  });
  add("town-far-walls", blocks, {
    at: (k) => [k.x, k.z], place: (k, m4) => m4.compose(p.set(k.x, 0.11, k.z), q.setFromAxisAngle(UPV, k.yaw), s.set(k.len, k.L.H, k.b.d)), tint: (k, c) => c.setRGB(k.L.wall[0], k.L.wall[1], k.L.wall[2]),
    attrs: {
      aMat: [4, ({ L }) => [L.wallLayer, 0, L.grime, 3]], aAO: [1, () => [1]],
      aF0: [4, ({ L, bay, mm }) => [bay, mm, L.sH, L.gH]], aF1: [4, ({ L, bay }) => [Math.min(L.ww, bay - 0.55), L.wh, L.sill, L.H]],
      aF2: [4, ({ L, nb }) => [(L.seed * 97) % 1, L.lit, L.shutters ? packColor(L.shutter) + 1 : 0, nb]],
      aF3: [4, ({ L, b }) => [b.front !== "street" ? 1 : 0, L.rd, packColor(L.frame), b.front === "water" ? 1 : 0]],
    },
  });
  add("town-far-roofs", blocks.filter((k) => k.L.roof !== "flat"), {
    at: (k) => [k.x, k.z], place: (k, m4) => m4.compose(p.set(k.x, 0.11 + k.L.H, k.z), q.setFromAxisAngle(UPV, k.yaw), s.set(k.len, k.L.roof === "mansard" ? 2.6 : Math.max(1.5, k.L.rise), k.b.d + 0.6)),
    tint: (k, c) => c.setRGB(k.L.roofTint[0], k.L.roofTint[1], k.L.roofTint[2]),
    attrs: { aMat: [4, ({ L }) => [L.roof === "mansard" ? LAYER.slate : L.roofLayer, 0, 0.6, 0]], aAO: [1, () => [1]] },
  });
  // lamps, bollards, café sets, benches; umbrellas and parked cars, each its own colour
  const furniture = (name, list, y = 0.11, colours = null) => add(name, list, {
    at: ([x, z]) => [x, z], place: ([x, z, yaw], m4) => m4.compose(p.set(x, y, z), q.setFromAxisAngle(UPV, yaw), s.set(1, 1, 1)),
    tint: colours ? (it, c) => c.set(colours[Math.floor(it[3] * colours.length)]) : null,
  });
  furniture("town-lamps", built.lamps);
  furniture("town-bollards", built.bollards);
  furniture("town-cafes", built.cafes);
  furniture("town-benches", built.benches);
  furniture("town-umbrellas", built.umbrellas, 0.11, [0xe9e1cf, 0x9a2b22, 0x2e5c3b, 0xe9e1cf, 0x253b5c, 0xcfb27a]);
  // silver, white, black, greys, a few colours
  furniture("town-cars", built.cars, -0.03, [0xb9bcc0, 0xe9e9e6, 0x1d1f22, 0x5d6166, 0x8e9196, 0x24344f, 0x7b1e1e, 0xd9d6cc, 0x3c4a3a, 0xa7a29a]);
  const build = now() - tBuild; const tTex = now();
  const textures = townTextureData({ size: o.quality === "low" ? 128 : 256, seed: o.seed + 10 });
  return { frame: plan.frame, nearR: plan.nearR, midR: plan.midR, treeSpots: plan.treeSpots, counts: built.counts, boats: built.boats, surfaces, copies, textures, ms: { plan: plan.ms, build, textures: now() - tTex } };
}

/* Materials -------------------------------------------------------------------------------------- */
function townMaterial(kind, U, extraIn = {}) {
  const { qmDebug, ...extra } = extraIn;
  const m = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, metalness: 0, vertexColors: kind !== "sign" && kind !== "rail", ...extra });
  const defines = { solid: "", facade: "#define QM_FACADE\n", glass: "#define QM_GLASS\n", farwall: "#define QM_FACADE\n#define QM_UNIT\n", farroof: "#define QM_UNIT\n", sign: "#define QM_PLAIN\n", rail: "#define QM_PLAIN\n" }[kind];
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, U);
    const plain = kind === "sign" || kind === "rail";
    sh.vertexShader = defines + sh.vertexShader
      .replace("#include <common>", "#include <common>\n" + (plain ? "varying vec4 vMat; varying float vAO; varying vec2 vUvM; varying vec3 vTP; varying vec3 vTN;" : G.VERT_DECL))
      .replace("#include <begin_vertex>", "#include <begin_vertex>\n" + (plain ? "vMat = vec4(0.0); vAO = 1.0; vUvM = vec2(0.0); { vec4 qp = vec4(transformed, 1.0); vec3 qn = objectNormal; vTP = qp.xyz; vTN = normalize(qn); }" : G.VERT_MAIN));
    let fsh = defines + sh.fragmentShader
      .replace("#include <common>", "#include <common>\n" + G.COMMON + (kind === "facade" || kind === "farwall" ? "varying vec4 vF0; varying vec4 vF1; varying vec4 vF2; varying vec4 vF3; varying vec3 vTan;\n" : "") + (kind === "glass" ? "varying vec4 vWin; varying vec4 vWin2; varying vec3 vTan;\n" : ""));
    if (!plain) {
      fsh = fsh.replace("#include <color_fragment>", "#include <color_fragment>\n" + G.SURFACE + (kind === "facade" || kind === "farwall" ? G.FACADE : "") + (kind === "glass" ? G.GLASS : ""))
        .replace("#include <roughnessmap_fragment>", "#include <roughnessmap_fragment>\n" + G.ROUGH + (kind === "facade" || kind === "farwall" ? G.FACADE_ROUGH : "") + (kind === "glass" ? G.GLASS_ROUGH : ""))
        .replace("#include <metalnessmap_fragment>", "#include <metalnessmap_fragment>\n" + (kind === "facade" || kind === "farwall" ? "if (qmKind == 1.0) { metalnessFactor = 0.0; }" : kind === "glass" ? "metalnessFactor = 0.0;" : "metalnessFactor = vMat.y;"))
        .replace("#include <normal_fragment_maps>", "#include <normal_fragment_maps>\n" + G.NORMAL + (kind === "glass" ? G.GLASS_NORMAL : ""))
        .replace("#include <emissivemap_fragment>", "#include <emissivemap_fragment>\n" + (kind === "facade" || kind === "farwall" ? G.FACADE_EMIT : "") + (kind === "glass" ? G.GLASS_EMIT : "") + "if (abs(vMat.w - 2.0) < 0.5) { totalEmissiveRadiance += vec3(1.0, 0.7, 0.4) * 3.0; }")
        .replace("#include <aomap_fragment>", G.AO);
    }
    fsh = fsh.replace("#include <lights_fragment_begin>", G.SUN + THREE.ShaderChunk.lights_fragment_begin.replace("getDirectionalLightInfo( directionalLight, directLight );", "getDirectionalLightInfo( directionalLight, directLight );\n\t\tdirectLight.color *= qmSun;"));
    if (qmDebug === "sun") { fsh = "#define QM_DEBUG_SUN\n" + fsh.replace("#include <opaque_fragment>", "#ifdef QM_DEBUG_SUN\n  outgoingLight = vec3(qmSun);\n#endif\n#include <opaque_fragment>"); }
    sh.fragmentShader = fsh;
  };
  m.customProgramCacheKey = () => "qm-town-" + kind + (qmDebug ? "-" + qmDebug : "");
  return m;
}

/* The town ------------------------------------------------------------------------------------------ */
// the kit's two texture arrays, mipmapped
function townTextures({ albedo, surface, size, layers }) {
  const arr = (bytes, srgb) => {
    const t = new THREE.DataArrayTexture(bytes, size, size, layers);
    t.format = THREE.RGBAFormat; t.type = THREE.UnsignedByteType;
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter;
    t.generateMipmaps = true; t.anisotropy = 4;
    if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
    t.needsUpdate = true;
    return t;
  };
  return { albedo: arr(albedo, true), surface: arr(surface, false) };
}
export function createTown(opts, kit = townKit(opts)) {
  const t0 = now();
  const o = { cityX: 1800, cityZ: 1500, seed: 1, quality: "high", keep: (x) => x, ...opts };
  const tex = townTextures(kit.textures);
  const keep = o.keep;
  const disposables = [];
  const own = (x) => { disposables.push(x); return x; };
  const blank = own(new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1));
  blank.needsUpdate = true;
  const U = {
    qmAlb: { value: own(tex.albedo) }, qmSrf: { value: own(tex.surface) },
    qmTile: { value: LAYERS.map((n) => TILE[n]) },
    qmShN: { value: blank }, qmShNM: { value: new THREE.Matrix4() }, qmShNP: { value: new THREE.Vector4(0, 0, 0, 0) },
    qmShW: { value: blank }, qmShWM: { value: new THREE.Matrix4() }, qmShWP: { value: new THREE.Vector4(0, 0, 0, 0) },
    qmSunL: { value: new THREE.Vector3(0, 1, 0) }, qmCamL: { value: new THREE.Vector3(0, 50, 100) },
  };
  const mats = {
    solid: own(townMaterial("solid", U, { qmDebug: o.debug })),
    facade: own(townMaterial("facade", U, { qmDebug: o.debug })),
    glass: own(townMaterial("glass", U, { envMapIntensity: 1.0 })),
    farwall: own(townMaterial("farwall", U, { qmDebug: o.debug })),
    farroof: own(townMaterial("farroof", U)),
  };
  const railTex = railingData();
  const rt = own(new THREE.DataTexture(railTex.data, railTex.width, railTex.height));
  rt.wrapS = rt.wrapT = THREE.RepeatWrapping; rt.needsUpdate = true; rt.generateMipmaps = true; rt.minFilter = THREE.LinearMipmapLinearFilter;
  mats.rail = own(townMaterial("rail", U, { color: 0x262a27, alphaMap: rt, alphaTest: 0.5, alphaToCoverage: true, metalness: 0.6, roughness: 0.45, side: THREE.DoubleSide }));
  const atlas = signAtlas();
  if (atlas) { own(atlas); }
  mats.sign = own(townMaterial("sign", U, { map: atlas || null, color: atlas ? 0xffffff : 0x2a2622, roughness: 0.6 }));

  const group = new THREE.Group();
  group.name = "town";
  const meshes = [];
  const put = (m, name, shadow = true) => { m.name = name; m.matrixAutoUpdate = false; m.userData.townShadow = shadow; group.add(m); meshes.push(m); return m; };
  const ball = (s) => new THREE.Sphere(new THREE.Vector3(s[0], s[1], s[2]), s[3]);
  // one mesh per district, so a district out of view is not drawn; each made by a step of its own
  const builds = [];
  for (const [key, name] of [["solid", "town-solid"], ["facade", "town-facades"], ["glass", "town-glass"], ["rail", "town-railings"], ["sign", "town-signs"]]) {
    const { spec, parts } = kit.surfaces[key];
    for (const part of parts) { builds.push(() => {
      const g = own(new THREE.BufferGeometry());
      for (const k in spec) { g.setAttribute(k, new THREE.BufferAttribute(part.attributes[k], spec[k])); }
      if (key === "rail" || key === "sign") { g.setAttribute("uv", g.getAttribute("aUvM")); }
      g.setIndex(new THREE.BufferAttribute(part.index, 1)); g.boundingSphere = ball(part.sphere);
      put(new THREE.Mesh(g, mats[key]), name, key !== "rail");
    }); }
  }
  for (const name in kit.copies) {
    let unit = null; const mat = name === "town-far-walls" ? mats.farwall : name === "town-far-roofs" ? mats.farroof : mats.solid;
    for (const c of kit.copies[name]) { builds.push(() => {
      unit ||= own(UNIT[name]());
      let g = unit;
      if (Object.keys(c.attributes).length) { // per-copy attributes: a geometry of its own over the same vertices
        g = own(new THREE.BufferGeometry()); g.setIndex(unit.index);
        for (const k in unit.attributes) { g.setAttribute(k, unit.attributes[k]); }
        for (const k in c.attributes) { g.setAttribute(k, new THREE.InstancedBufferAttribute(c.attributes[k][1], c.attributes[k][0])); }
      }
      const im = new THREE.InstancedMesh(g, mat, 0);
      im.count = c.n; im.instanceMatrix = new THREE.InstancedBufferAttribute(c.matrices, 16);
      if (c.tints) { im.instanceColor = new THREE.InstancedBufferAttribute(c.tints, 3); }
      im.boundingSphere = ball(c.sphere);
      put(im, name);
    }); }
  }
  // boats on the water by the quay, rocking a little (not in the shadow pass: they move)
  const boatState = { list: kit.boats, meshes: [], t0: now() };
  if (kit.boats.length) { builds.push(() => {
    const ub = unitBoat();
    const HULLS = [0xf2efe8, 0x23324a, 0x2f4d3a, 0x7a2e24, 0x6f93a6, 0xe8dcc0, 0xf2efe8];
    const hulls = new THREE.InstancedMesh(own(ub.hull), mats.solid, kit.boats.length);
    const decks = new THREE.InstancedMesh(own(ub.deck), mats.solid, kit.boats.length);
    const c = new THREE.Color();
    kit.boats.forEach((b, i) => { hulls.setColorAt(i, c.set(HULLS[Math.floor(b[3] * HULLS.length)])); });
    put(hulls, "town-boats", false); put(decks, "town-boat-decks", false);
    boatState.meshes = [hulls, decks];
    rockBoats(0);
    boatState.meshes.forEach((m) => m.computeBoundingSphere()); // they rock a hand's breadth: the sphere stays good
  }); }
  const bm = new THREE.Matrix4(); const bq = new THREE.Quaternion(); const be = new THREE.Euler(); const bp = new THREE.Vector3(); const bs = new THREE.Vector3();
  function rockBoats(t) {
    if (!boatState.meshes.length) { return; }
    boatState.list.forEach(([x, z, yaw, k, sc], i) => {
      const ph = k * 40;
      be.set(Math.sin(t * 0.9 + ph) * 0.035, yaw + Math.sin(t * 0.21 + ph) * 0.03, Math.sin(t * 0.7 + ph * 1.3) * 0.02);
      bm.compose(bp.set(x, -0.12 + Math.sin(t * 1.1 + ph) * 0.035, z), bq.setFromEuler(be), bs.set(sc, sc, sc));
      for (const m of boatState.meshes) { m.setMatrixAt(i, bm); }
    });
    for (const m of boatState.meshes) { m.instanceMatrix.needsUpdate = true; }
  }
  if (!o.sliced) { builds.splice(0).forEach((b) => b()); }
  if (o.site) { o.site.add(group); }
  group.updateMatrixWorld(true);

  /* the sun's shadows, rendered once from the town itself ------------------------------------ */
  const shadow = { near: null, wide: null, sun: new THREE.Vector3(), ms: 0, baked: 0, coverage: {} };
  const depthMat = own(new THREE.MeshDepthMaterial({ side: THREE.DoubleSide }));
  function makeMap(region, longSide, sunL) {
    const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
    const centre = new THREE.Vector3((region[0] + region[1]) / 2, 20, (region[2] + region[3]) / 2);
    cam.position.copy(centre).addScaledVector(sunL, 3000);
    cam.up.set(0, 1, 0); cam.lookAt(centre); cam.updateMatrixWorld(true);
    const inv = cam.matrixWorldInverse; const v = new THREE.Vector3();
    let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity; let z0 = Infinity; let z1 = -Infinity;
    for (const x of [region[0], region[1]]) { for (const z of [region[2], region[3]]) { for (const y of [0, region[4]]) { v.set(x, y, z).applyMatrix4(inv); x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x); y0 = Math.min(y0, v.y); y1 = Math.max(y1, v.y); z0 = Math.min(z0, v.z); z1 = Math.max(z1, v.z); } } }
    Object.assign(cam, { left: x0, right: x1, bottom: y0, top: y1, near: -z1 - 400, far: -z0 + 50 });
    cam.updateProjectionMatrix();
    const w = longSide; const h = Math.max(256, Math.min(longSide, Math.round((longSide * (y1 - y0)) / (x1 - x0))));
    return { cam, w, h, texel: [1 / w, 1 / h], depthRange: cam.far - cam.near };
  }
  function bake() {
    const renderer = o.renderer;
    if (!renderer) { return; }
    const t = now();
    const sunW = (o.sunDir || new THREE.Vector3(0, 1, 0)).clone().normalize();
    // the sun in town space: the inverse of the town's world rotation
    const qW = new THREE.Quaternion(); group.getWorldQuaternion(qW);
    const sunL = sunW.clone().applyQuaternion(qW.invert()).normalize();
    U.qmSunL.value.copy(sunL);
    const parent = group.parent; const mw = group.matrix.clone();
    const scene = new THREE.Scene(); scene.add(group); group.updateMatrixWorld(true);
    scene.overrideMaterial = depthMat;
    const hidden = meshes.filter((m) => !m.userData.townShadow);
    hidden.forEach((m) => { m.visible = false; });
    const prevTarget = renderer.getRenderTarget(); const prevAuto = renderer.autoClear; const prevXr = renderer.xr && renderer.xr.enabled;
    const prevShadow = renderer.shadowMap.autoUpdate; renderer.shadowMap.autoUpdate = false;
    const hi = o.quality === "high";
    const zc0 = kit.frame.zc - 6;
    const regions = [
      ["near", [-kit.nearR - 10, kit.nearR + 10, zc0, kit.nearR + 10, 45], hi ? 4096 : 2048, U.qmShN, U.qmShNM, U.qmShNP],
      ["wide", [-kit.midR - 10, kit.midR + 10, zc0, kit.midR + 10, 70], hi ? 4096 : 2048, U.qmShW, U.qmShWM, U.qmShWP],
    ];
    for (const [key, region, size, tU, mU, pU] of regions) {
      const mp = makeMap(region, size, sunL);
      let target = shadow[key];
      if (!target || target.width !== mp.w || target.height !== mp.h) {
        if (target) { target.dispose(); }
        target = new THREE.WebGLRenderTarget(mp.w, mp.h, { depthBuffer: true, format: o.probe ? THREE.RGBAFormat : THREE.RedFormat }); // only its depth is read
        target.depthTexture = new THREE.DepthTexture(mp.w, mp.h, THREE.UnsignedIntType);
        target.depthTexture.minFilter = THREE.NearestFilter; target.depthTexture.magFilter = THREE.NearestFilter;
        shadow[key] = target;
      }
      renderer.setRenderTarget(target); renderer.autoClear = true;
      renderer.clear(true, true, true);
      renderer.render(scene, mp.cam);
      if (o.probe) { // how much of the map the town covers (a mid row): a check that the pass drew (stalls the GPU once)
        const row = new Uint8Array(mp.w * 4); renderer.readRenderTargetPixels(target, 0, Math.floor(mp.h / 2), mp.w, 1, row);
        let hit = 0; for (let i = 0; i < mp.w; i++) { if (row[i * 4] > 0) { hit += 1; } }
        shadow.coverage[key] = Math.round((1000 * hit) / mp.w) / 1000;
      }
      tU.value = target.depthTexture;
      mU.value.multiplyMatrices(mp.cam.projectionMatrix, mp.cam.matrixWorldInverse);
      pU.value.set(mp.texel[0], mp.texel[1], 1, 0.12 / mp.depthRange);
    }
    renderer.setRenderTarget(prevTarget); renderer.autoClear = prevAuto; renderer.shadowMap.autoUpdate = prevShadow;
    if (renderer.xr) { renderer.xr.enabled = prevXr; }
    hidden.forEach((m) => { m.visible = true; });
    scene.overrideMaterial = null; scene.remove(group);
    if (parent) { parent.add(group); }
    group.matrix.copy(mw); group.updateMatrixWorld(true);
    shadow.sun.copy(sunW); shadow.ms = now() - t; shadow.baked += 1;
  }
  const camL = new THREE.Vector3();
  function frame(camera, reduced = false) {
    if (!reduced) { rockBoats((now() - boatState.t0) / 1000); } // reduced motion: the boats lie still
    if (camera) { camL.copy(camera.position); group.worldToLocal(camL); U.qmCamL.value.copy(camL); }
    if (o.renderer && o.sunDir && o.ownShadows && (!shadow.near || shadow.sun.distanceToSquared(o.sunDir) > 1e-8)) { bake(); }
  }
  function stats() {
    let triangles = 0;
    for (const m of meshes) {
      const g = m.geometry; const t = (g.index ? g.index.count : g.attributes.position.count) / 3;
      triangles += m.isInstancedMesh ? t * m.count : t;
    }
    return { triangles: Math.round(triangles), draws: meshes.length, lots: kit.counts, ms: { ...kit.ms, shadows: shadow.ms, total: totalMs }, baked: shadow.baked, coverage: shadow.coverage, trees: kit.treeSpots.length };
  }
  // a digest of every surface's bytes (for the same-seed-same-town check)
  function digest() {
    return Object.values(kit.surfaces).map(({ parts }) => {
      let h = 2166136261; const mix = (x) => { h ^= x; h = Math.imul(h, 16777619); };
      for (const p of parts) {
        for (const k in p.attributes) { const v = p.attributes[k]; for (let i = 0; i < v.length; i += 7) { mix(Math.round(v[i] * 1000) | 0); } }
        for (let i = 0; i < p.index.length; i += 5) { mix(p.index[i]); }
      }
      return (h >>> 0).toString(16);
    }).join("-");
  }
  function releaseShadows() {
    for (const key of ["near", "wide"]) {
      if (shadow[key]) { shadow[key].dispose(); shadow[key] = null; }
    }
    U.qmShN.value = null; U.qmShW.value = null;
    U.qmShNP.value.z = 0; U.qmShWP.value.z = 0;
  }
  function dispose() {
    if (group.parent) { group.parent.remove(group); }
    disposables.forEach((d) => d.dispose && d.dispose());
    releaseShadows();
  }
  keep({ dispose });
  const totalMs = now() - t0;
  return { group, meshes, builds, treeSpots: kit.treeSpots, frame, bake, stats, digest, releaseShadows, dispose, materials: mats, uniforms: U };
}
