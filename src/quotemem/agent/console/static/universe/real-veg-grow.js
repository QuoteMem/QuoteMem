/* QuoteMem memory universe: the real skin's trees and plants, grown in code (imported by
   real-veg.js only). Plain JavaScript with no DOM and no three.js, so Node runs and tests it.

   growTree(kind, seed) grows one plant. A trunk and its scaffold limbs come first (or a leader
   with laterals, or several stems for a shrub); then twigs grow by space colonisation toward
   attraction points that fill the species' crown, lobed and clumped so light passes through
   gaps. Radii follow the pipe model (a parent's cross-section carries its children's), with a
   flare at the root. Leaves sit along the twigs near every tip, facing the light and the outside.

   buildTree(tree, lod) turns a plant into typed arrays: bark tubes and leaves (one bent quad
   each). Every vertex carries its wind weights and its baked light: sky occlusion and the low
   sun's transmittance through the crown at eight bearings, marched through a voxel grid of the
   crown's own leaf area, so a crown shades itself without a shadow map.

   The grass is drawn by the shader alone (real-veg.js). */

const TAU = Math.PI * 2;

/* Random numbers and noise --------------------------------------------------------------------- */
export function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
export function hashString(str, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return h >>> 0;
}
// a value in -1..1 for an integer lattice point
export function lattice(seed) {
  return (x, y, z) => {
    let h = Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(z, 1440662683)
      + Math.imul(seed, 2246822519);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    h ^= h >>> 16;
    return (h >>> 0) / 2147483647.5 - 1;
  };
}
const fade = (t) => t * t * t * (t * (t * 6 - 15) + 10);
// smooth value noise in 3D, about -1..1
export function noise3(seed) {
  const L = lattice(seed);
  return (x, y, z) => {
    const ix = Math.floor(x); const iy = Math.floor(y); const iz = Math.floor(z);
    const u = fade(x - ix); const v = fade(y - iy); const w = fade(z - iz);
    const a = L(ix, iy, iz) + (L(ix + 1, iy, iz) - L(ix, iy, iz)) * u;
    const b = L(ix, iy + 1, iz) + (L(ix + 1, iy + 1, iz) - L(ix, iy + 1, iz)) * u;
    const c = L(ix, iy, iz + 1) + (L(ix + 1, iy, iz + 1) - L(ix, iy, iz + 1)) * u;
    const d = L(ix, iy + 1, iz + 1) + (L(ix + 1, iy + 1, iz + 1) - L(ix, iy + 1, iz + 1)) * u;
    const ab = a + (b - a) * v; const cd = c + (d - c) * v;
    return ab + (cd - ab) * w;
  };
}
const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
const lerp = (a, b, t) => a + (b - a) * t;
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const span = (r, [a, b]) => a + (b - a) * r();

/* Species ------------------------------------------------------------------------------------ */
// Lengths in metres. shape: the crown's outline; leader: the height (of the total) a central
// stem reaches, 0 when the trunk forks into scaffold limbs; lateral: branches set along a leader;
// stems: a shrub's stems from the ground; pendulous: the share of tips that hang in strands.
// leafCells: this plant's cells in the leaf atlas; bark: its bark texture.
export const SPECIES = Object.freeze({
  plane: {
    height: [11.5, 14.5], base: [0.25, 0.31], width: 0.84, shape: "broad", leader: 0,
    limbs: [3, 5], limbAngle: [0.42, 0.8], limbLen: [0.34, 0.46], seg: 0.32, attractors: 3000,
    influence: 2.5, kill: 0.62, tropism: 0.12, lobes: 0.24, clump: 0.3, trunkR: [0.23, 0.3],
    tipR: 0.006, leafSize: 0.25, leaves: 4300, leafReach: 1.8, leafCells: [2], spray: { cells: [0, 1], size: 0.56, share: 0.85 },
    bark: "plane", density: 1,
  },
  lime: {
    height: [12, 15], base: [0.17, 0.23], width: 0.62, shape: "ovoid", leader: 0.84,
    lateral: { every: [0.42, 0.75], angle: [0.85, 1.15], len: 0.62 }, seg: 0.3, attractors: 3000,
    influence: 2.3, kill: 0.6, tropism: 0.22, lobes: 0.34, clump: 0.32, trunkR: [0.2, 0.26],
    tipR: 0.005, leafSize: 0.18, leaves: 4700, leafReach: 1.6, leafCells: [6], spray: { cells: [4, 5], size: 0.5, share: 0.85 },
    bark: "lime", density: 1.05,
  },
  maple: {
    height: [9.5, 12], base: [0.2, 0.26], width: 0.96, shape: "round", leader: 0,
    limbs: [4, 6], limbAngle: [0.5, 0.95], limbLen: [0.3, 0.42], seg: 0.3, attractors: 2800,
    influence: 2.3, kill: 0.6, tropism: 0.1, lobes: 0.36, clump: 0.34, trunkR: [0.2, 0.25],
    tipR: 0.005, leafSize: 0.21, leaves: 4500, leafReach: 1.7, leafCells: [10], spray: { cells: [8, 9], size: 0.52, share: 0.85 },
    bark: "maple", density: 1.1,
  },
  birch: {
    height: [11, 14], base: [0.22, 0.3], width: 0.5, shape: "narrow", leader: 0.9,
    lateral: { every: [0.32, 0.55], angle: [0.8, 1.1], len: 0.55 }, seg: 0.26, attractors: 2600,
    influence: 2.0, kill: 0.5, tropism: 0.04, droop: 0.22, pendulous: 0.65, lobes: 0.22,
    clump: 0.34, trunkR: [0.13, 0.17], tipR: 0.004, leafSize: 0.13, leaves: 5200, spray: { cells: [12, 13], size: 0.46, share: 0.85 },
    leafReach: 2.0, leafCells: [14], bark: "birch", density: 0.8,
  },
  // a broadleaf shrub (laurel-like): several stems, a dome
  shrub: {
    height: [1.2, 1.7], base: [0.0, 0.04], width: 1.45, shape: "dome", leader: 0, stems: [9, 13],
    seg: 0.12, attractors: 1100, influence: 0.7, kill: 0.18, tropism: 0.12, lobes: 0.24,
    clump: 0.2, trunkR: [0.025, 0.035], tipR: 0.003, leafSize: 0.15, leaves: 2400,
    leafReach: 0.7, leafCells: [3, 7], bark: "maple", density: 1.4,
  },
  // a clipped hedge block: dense small leaves near the box's surface
  hedge: {
    height: [1.05, 1.15], base: [0.04, 0.06], width: 0.85, shape: "box", length: 2.2, leader: 0,
    stems: [7, 9], seg: 0.12, attractors: 1300, influence: 0.6, kill: 0.16, tropism: 0.18,
    lobes: 0.04, clump: 0.05, trunkR: [0.02, 0.03], tipR: 0.0025, leafSize: 0.24,
    leaves: 1900, leafReach: 0.3, leafCells: [11, 15], bark: "maple", density: 2.4, shell: 0.16,
  },
});

// the crown's radius (a fraction of its widest) at height h (0 its base, 1 its top)
function envelope(shape, h) {
  if (h <= 0 || h >= 1) { return 0; }
  switch (shape) {
    case "broad": return Math.pow(Math.sin(Math.PI * Math.pow(h, 1.25)), 0.5);
    case "ovoid": return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.72)), 0.72);
    case "round": return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.9)), 0.62);
    case "narrow": return Math.pow(Math.sin(Math.PI * Math.pow(h, 0.85)), 0.8);
    case "dome": return Math.pow(1 - h * h, 0.6) * smooth(0, 0.18, h) * 0.85 + 0.15 * (1 - h);
    default: return 1;
  }
}

/* Growing ------------------------------------------------------------------------------------- */
export function growTree(kind, seed, opts = {}) {
  const sp = SPECIES[kind];
  if (!sp) { throw new Error("unknown plant: " + kind); }
  const r = rng(seed);
  const nLobe = noise3(seed ^ 0x51);
  const nClump = noise3(seed ^ 0x93);
  const nWob = noise3(seed ^ 0x2f);
  const H = span(r, sp.height) * (opts.scale || 1);
  const cb = H * span(r, sp.base);
  const box = sp.shape === "box";
  const rx = box ? sp.width / 2 : (sp.width * H) / 2 * (0.9 + 0.2 * r());
  const lenZ = box ? sp.length / 2 : rx;
  const leanX = (r() - 0.5) * 0.08 * H; const leanZ = (r() - 0.5) * 0.08 * H;
  const seg = sp.seg;

  // the nodes: positions, parent, kind (0 trunk, 1 limb or stem, 2 grown, 3 hanging strand)
  const X = []; const Y = []; const Z = []; const P = []; const K = []; const C = [];
  const add = (x, y, z, parent, k) => {
    X.push(x); Y.push(y); Z.push(z); P.push(parent); K.push(k); C.push([]);
    if (parent >= 0) { C[parent].push(X.length - 1); }
    return X.length - 1;
  };
  // a stem or limb: n steps of seg from node `from` along dir, bending as told
  const stem = (from, dir, n, k, bend) => {
    let at = from; const d = dir.slice();
    for (let i = 0; i < n; i++) {
      bend(d, i, n);
      const l = Math.hypot(d[0], d[1], d[2]); d[0] /= l; d[1] /= l; d[2] /= l;
      at = add(X[at] + d[0] * seg, Y[at] + d[1] * seg, Z[at] + d[2] * seg, at, k);
    }
    return at;
  };
  const root = add(0, 0, 0, -1, 0);
  let top = root;
  if (sp.stems) {
    // a shrub: stems fanning out from the ground
    const n = Math.round(span(r, sp.stems));
    for (let i = 0; i < n; i++) {
      const az = (i / n) * TAU + r() * 0.6; const tilt = box ? 0.25 + r() * 0.5 : 0.55 + r() * 0.6;
      const sx = box ? (r() - 0.5) * sp.length * 0.8 : Math.cos(az) * 0.06;
      const s0 = add(sx, 0, box ? (r() - 0.5) * 0.2 : Math.sin(az) * 0.06, root, 1);
      const len = H * (0.45 + 0.3 * r());
      stem(s0, [Math.cos(az) * Math.sin(tilt), Math.cos(tilt), Math.sin(az) * Math.sin(tilt)],
        Math.max(2, Math.round(len / seg)), 1, (d) => { d[1] += 0.05; });
    }
  } else {
    // the trunk: up to the leader's top, or to the crown's base where it forks
    const yT = sp.leader ? sp.leader * H : cb + 0.7;
    const n = Math.max(2, Math.round(yT / seg));
    top = stem(root, [0, 1, 0], n, 0, (d, i) => {
      const y = (i / n) * yT;
      d[0] = d[0] * 0.6 + 0.09 * nWob(0, y * 0.5, 0) + (leanX / H) * 0.6;
      d[2] = d[2] * 0.6 + 0.09 * nWob(5, y * 0.5, 0) + (leanZ / H) * 0.6;
      d[1] = 1;
    });
    if (!sp.leader) {
      // scaffold limbs from the fork, spread round the compass, ascending
      const n2 = Math.round(span(r, sp.limbs)); const az0 = r() * TAU;
      for (let i = 0; i < n2; i++) {
        const az = az0 + (i / n2) * TAU + (r() - 0.5) * 0.9;
        const th = span(r, sp.limbAngle);
        const len = (H - cb) * span(r, sp.limbLen);
        let from = top; for (let k = 0; k < (i % 3) && P[from] >= 0; k++) { from = P[from]; }
        stem(from, [Math.cos(az) * Math.sin(th), Math.cos(th), Math.sin(az) * Math.sin(th)],
          Math.max(3, Math.round(len / seg)), 1, (d, j) => {
            d[1] += sp.tropism * 0.35;
            d[0] += 0.12 * nWob(i * 3, j * 0.4, 1); d[2] += 0.12 * nWob(i * 3, j * 0.4, 7);
          });
      }
    } else {
      // laterals along the leader, a golden angle apart, shorter toward the top
      let az = r() * TAU; let y = cb;
      let at = root;
      while (at < top && Y[at] < y) { at++; }
      while (y < sp.leader * H - 0.6) {
        while (at < top && Y[at] < y) { at++; }
        const h = (y - cb) / (H - cb);
        const th = span(r, sp.lateral.angle) * (1 - 0.35 * h);
        const len = sp.lateral.len * rx * Math.max(0.25, envelope(sp.shape, h)) * (0.8 + 0.4 * r());
        az += 2.39996 + (r() - 0.5) * 0.5;
        stem(at, [Math.cos(az) * Math.sin(th), Math.cos(th), Math.sin(az) * Math.sin(th)],
          Math.max(2, Math.round(len / seg)), 1, (d, j, m) => {
            d[1] += sp.tropism * 0.3 - (sp.droop || 0) * (j / m);
            d[0] += 0.1 * nWob(az * 3, j * 0.5, 2); d[2] += 0.1 * nWob(az * 3, j * 0.5, 9);
          });
        y += span(r, sp.lateral.every);
      }
    }
  }

  // attraction points filling the crown: lobed (bulges and bays), clumped (gaps for the light),
  // denser toward the outside where the leaves are
  const AX = []; const AY = []; const AZ = [];
  const cy0 = cb; const cy1 = H;
  const want = sp.attractors;
  for (let tries = 0; AX.length < want && tries < want * 60; tries++) {
    const x = (r() * 2 - 1) * (box ? lenZ : rx) * 1.25; const z = (r() * 2 - 1) * (box ? rx : rx) * 1.25;
    const y = cy0 + r() * (cy1 - cy0);
    const h = (y - cy0) / (cy1 - cy0);
    let rad;
    if (box) {
      // a rounded box: its clipped faces; only a shell near the surface
      const q = Math.max(Math.abs(x) / lenZ, Math.abs(z) / rx, Math.abs(h * 2 - 1));
      rad = q + 0.05 * nLobe(x * 3, y * 3, z * 3);
      if (rad > 1 || rad < 1 - sp.shell * 2.2 / (rx * 2)) { continue; }
    } else {
      const lx = x - leanX * h; const lz = z - leanZ * h;
      const f = envelope(sp.shape, h) * (1 + sp.lobes * nLobe(lx * 0.32, y * 0.32, lz * 0.32));
      rad = Math.hypot(lx, lz) / (rx * f + 1e-6);
      // the top and bottom of the crown also follow the lobes
      if (rad > 1) { continue; }
      const shell = 0.3 + 0.7 * Math.pow(rad, 0.9);
      const gap = smooth(-sp.clump - 0.25, 0.22, nClump(lx * 0.55, y * 0.55, lz * 0.55));
      if (r() > shell * gap) { continue; }
    }
    AX.push(x); AY.push(y); AZ.push(z);
  }

  // space colonisation: each attraction point pulls its nearest node; a pulled node grows one step
  const nA = AX.length;
  const alive = new Uint8Array(nA).fill(1);
  const near = new Int32Array(nA).fill(-1);
  const nearD = new Float64Array(nA).fill(Infinity);
  const di = sp.influence; const dk = sp.kill; const di2 = di * di; const dk2 = dk * dk;
  const cell = di / 2; const key = (i, j, k) => ((i + 512) * 1024 + (j + 512)) * 1024 + (k + 512);
  const grid = new Map();
  for (let a = 0; a < nA; a++) {
    const kk = key(Math.floor(AX[a] / cell), Math.floor(AY[a] / cell), Math.floor(AZ[a] / cell));
    if (!grid.has(kk)) { grid.set(kk, []); } grid.get(kk).push(a);
  }
  const eligible = (n) => !(K[n] === 0 && Y[n] < cb - 0.3);
  const visit = (n) => {
    if (!eligible(n)) { return; }
    const ci = Math.floor(X[n] / cell); const cj = Math.floor(Y[n] / cell); const ck = Math.floor(Z[n] / cell);
    for (let i = ci - 2; i <= ci + 2; i++) {
      for (let j = cj - 2; j <= cj + 2; j++) {
        for (let k = ck - 2; k <= ck + 2; k++) {
          const list = grid.get(key(i, j, k)); if (!list) { continue; }
          for (const a of list) {
            if (!alive[a]) { continue; }
            const dx = AX[a] - X[n]; const dy = AY[a] - Y[n]; const dz = AZ[a] - Z[n];
            const d2 = dx * dx + dy * dy + dz * dz;
            if (d2 < dk2) { alive[a] = 0; continue; }
            if (d2 < di2 && d2 < nearD[a]) { nearD[a] = d2; near[a] = n; }
          }
        }
      }
    }
  };
  for (let n = 0; n < X.length; n++) { visit(n); }
  const maxNodes = opts.maxNodes || 9000;
  const trop = sp.tropism;
  for (let iter = 0; iter < 220 && X.length < maxNodes; iter++) {
    const gx = new Map();
    for (let a = 0; a < nA; a++) {
      if (!alive[a] || near[a] < 0) { continue; }
      const n = near[a];
      const dx = AX[a] - X[n]; const dy = AY[a] - Y[n]; const dz = AZ[a] - Z[n];
      const l = Math.sqrt(nearD[a]) || 1;
      const g = gx.get(n);
      if (g) { g[0] += dx / l; g[1] += dy / l; g[2] += dz / l; g[3]++; } else { gx.set(n, [dx / l, dy / l, dz / l, 1]); }
    }
    if (!gx.size) { break; }
    const fresh = [];
    for (const [n, g] of gx) {
      const maxC = K[n] === 2 ? 3 : 5;
      if (C[n].length >= maxC) { continue; }
      let l = Math.hypot(g[0], g[1], g[2]);
      if (l < 0.15) { continue; } // pulled from opposite sides: wait
      let dx = g[0] / l; let dy = g[1] / l + trop; let dz = g[2] / l;
      if (sp.pendulous && Y[n] > cb) { dy -= (sp.droop || 0) * 0.6; }
      l = Math.hypot(dx, dy, dz); dx /= l; dy /= l; dz /= l;
      const p = P[n];
      if (p >= 0) {
        const px = X[n] - X[p]; const py = Y[n] - Y[p]; const pz = Z[n] - Z[p];
        const pl = Math.hypot(px, py, pz) || 1;
        if ((px * dx + py * dy + pz * dz) / pl < -0.2) { continue; } // never a hairpin
      }
      const x = X[n] + dx * seg; const y = Y[n] + dy * seg; const z = Z[n] + dz * seg;
      let dup = false;
      for (const c of C[n]) { if ((X[c] - x) ** 2 + (Y[c] - y) ** 2 + (Z[c] - z) ** 2 < (seg * 0.45) ** 2) { dup = true; break; } }
      if (dup) { continue; }
      fresh.push(add(x, y, z, n, 2));
    }
    if (!fresh.length) { break; }
    for (const n of fresh) { visit(n); }
  }

  // hanging strands (birch): thin shoots that fall from the outer tips
  if (sp.pendulous) {
    const tips = [];
    for (let n = 0; n < X.length; n++) { if (!C[n].length && K[n] === 2 && Y[n] > cb + 0.6) { tips.push(n); } }
    for (const t of tips) {
      if (r() > sp.pendulous) { continue; }
      const p = P[t]; const dx = X[t] - X[p]; const dz = Z[t] - Z[p];
      const len = 0.5 + r() * 1.2; const n = Math.max(3, Math.round(len / (seg * 0.6)));
      let at = t; let ax = dx; let ay = 0.15; let az = dz;
      for (let i = 0; i < n; i++) {
        const k = (i + 1) / n;
        let vx = ax * (1 - k); let vy = ay * (1 - k) - 1.1 * k; let vz = az * (1 - k);
        const l = Math.hypot(vx, vy, vz) || 1; vx /= l; vy /= l; vz /= l;
        at = add(X[at] + vx * seg * 0.6, Y[at] + vy * seg * 0.6, Z[at] + vz * seg * 0.6, at, 3);
        ax = vx; ay = vy; az = vz;
      }
    }
  }

  // radii by the pipe model from the tips down; thick parts brought to the species' trunk
  const N = X.length;
  const R = new Float64Array(N);
  const PIPE = 2.45;
  for (let n = N - 1; n >= 0; n--) {
    if (!C[n].length) { R[n] = sp.tipR * (K[n] === 3 ? 0.7 : 1); continue; }
    let s = 0; for (const c of C[n]) { s += Math.pow(R[c], PIPE); }
    R[n] = Math.pow(s, 1 / PIPE);
  }
  if (!sp.stems) {
    let at = 0; while (at < N - 1 && Y[at] < 1.3 && C[at].length) { at = C[at][0]; }
    const target = span(r, sp.trunkR) * (opts.scale || 1);
    const k = target / Math.max(R[at], 1e-4);
    const ref = R[at];
    for (let n = 0; n < N; n++) { const t = clamp(R[n] / ref, 0, 1); R[n] *= 1 + (k - 1) * t; }
    // a flare where the trunk meets the ground
    for (let n = 0; n < N && K[n] === 0; n++) { R[n] *= 1 + 0.5 * Math.exp(-Y[n] / 0.32); }
  }
  // smooth the kinks of every run of single-child nodes (junctions and the root stay put)
  for (let pass = 0; pass < 2; pass++) {
    for (let n = 1; n < N; n++) {
      if (C[n].length !== 1 || K[n] === 0 && Y[n] < 1.5) { continue; }
      const p = P[n]; const c = C[n][0];
      X[n] = X[n] * 0.5 + (X[p] + X[c]) * 0.25; Y[n] = Y[n] * 0.5 + (Y[p] + Y[c]) * 0.25; Z[n] = Z[n] * 0.5 + (Z[p] + Z[c]) * 0.25;
    }
  }
  // each node's distance to the nearest tip beyond it
  const tipD = new Float64Array(N).fill(Infinity);
  for (let n = N - 1; n >= 0; n--) {
    if (!C[n].length) { tipD[n] = 0; continue; }
    for (const c of C[n]) { tipD[n] = Math.min(tipD[n], tipD[c] + Math.hypot(X[c] - X[n], Y[c] - Y[n], Z[c] - Z[n])); }
  }
  // chains: from every junction follow the thickest child; the others start chains of their own
  const chains = []; const chainOf = new Int32Array(N).fill(-1);
  const stack = [[0, -1]];
  while (stack.length) {
    const [start, parentChain] = stack.pop();
    const id = chains.length;
    const nodes = []; let forked = false;
    if (P[start] >= 0) { nodes.push(P[start]); }
    let n = start;
    for (;;) {
      nodes.push(n); chainOf[n] = id;
      if (!C[n].length) { break; }
      let main = C[n][0];
      for (const c of C[n]) { if (R[c] > R[main]) { main = c; } }
      // a fork: the stem ends where no child carries on along its line and with its girth
      let ends = false;
      if (P[n] >= 0 && R[main] < 0.72 * R[n]) {
        const p = P[n]; const ax = X[n] - X[p]; const ay = Y[n] - Y[p]; const az = Z[n] - Z[p];
        const bx = X[main] - X[n]; const by = Y[main] - Y[n]; const bz = Z[main] - Z[n];
        ends = (ax * bx + ay * by + az * bz) / (Math.hypot(ax, ay, az) * Math.hypot(bx, by, bz) || 1) < 0.87;
      }
      for (const c of C[n]) { if (c !== main || ends) { stack.push([c, id]); } }
      if (ends) { forked = true; break; }
      n = main;
    }
    const limb = parentChain < 0 ? -1 : parentChain === 0 && !sp.stems ? id : chains[parentChain].limb < 0 ? id : chains[parentChain].limb;
    chains.push({ nodes, parent: parentChain, limb, forked });
  }
  // the crown the leaves fill
  const crown = { cx: leanX * 0.5, cy: box ? H / 2 : (cb + H) / 2, cz: leanZ * 0.5, rx, ry: box ? H / 2 : (H - cb) / 2, lz: lenZ };
  const tree = { kind, seed, sp, H, cb, crown, X, Y, Z, P, K, C, R, tipD, chains, chainOf, attractors: nA };
  tree.leaves = placeLeaves(tree, r, opts.leaves);
  return tree;
}

/* Leaves --------------------------------------------------------------------------------------- */
// each leaf: its base, its axis (base to tip), its blade's normal, its size, its atlas cell, its
// tint and whether it is a shade leaf; on the twigs within reach of a tip, more toward the tip
function placeLeaves(tree, r, count) {
  const { sp, X, Y, Z, P, R, tipD, crown, K } = tree;
  const want = count || sp.leaves;
  const twigR = sp.spray ? 0.032 : Math.max(sp.tipR * 3.2, 0.014);
  const cand = []; let wsum = 0;
  for (let n = 1; n < X.length; n++) {
    if (R[n] > twigR || tipD[n] > sp.leafReach) { continue; }
    const w = 1 + 1.6 * (1 - tipD[n] / sp.leafReach) + (K[n] === 3 ? 0.6 : 0);
    cand.push(n, w); wsum += w;
  }
  const leaves = [];
  const per = want / Math.max(1, wsum);
  const box = sp.shape === "box";
  for (let i = 0; i < cand.length; i += 2) {
    const n = cand[i]; let m = cand[i + 1] * per;
    let k = Math.floor(m); if (r() < m - k) { k++; }
    const p = P[n];
    let tx = X[n] - X[p]; let ty = Y[n] - Y[p]; let tz = Z[n] - Z[p];
    const tl = Math.hypot(tx, ty, tz) || 1; tx /= tl; ty /= tl; tz /= tl;
    // two axes across the twig
    let ux = -tz; let uy = 0; let uz = tx; let ul = Math.hypot(ux, uy, uz);
    if (ul < 1e-3) { ux = 1; uy = 0; uz = 0; ul = 1; }
    ux /= ul; uy /= ul; uz /= ul;
    const vx = ty * uz - tz * uy; const vy = tz * ux - tx * uz; const vz = tx * uy - ty * ux;
    // outward from the crown's middle (from the hedge's nearest face)
    let ox; let oy; let oz;
    if (box) {
      const qx = X[n] / crown.lz; const qy = (Y[n] - crown.cy) / crown.ry; const qz = Z[n] / crown.rx;
      const ax = Math.abs(qx); const ay = Math.abs(qy); const az = Math.abs(qz);
      ox = ax >= ay && ax >= az ? Math.sign(qx) : 0; oy = ay > ax && ay >= az ? Math.sign(qy) : 0; oz = az > ax && az > ay ? Math.sign(qz) : 0;
    } else {
      ox = (X[n] - crown.cx) / crown.rx; oy = (Y[n] - crown.cy) / crown.ry; oz = (Z[n] - crown.cz) / crown.rx;
      const ol = Math.hypot(ox, oy, oz) || 1; ox /= ol; oy /= ol; oz /= ol;
    }
    const depth = box ? 0 : clamp(1 - Math.hypot((X[n] - crown.cx) / crown.rx, (Y[n] - crown.cy) / crown.ry, (Z[n] - crown.cz) / crown.rx), 0, 1);
    for (let j = 0; j < k; j++) {
      const t = r();
      const bx = X[p] + (X[n] - X[p]) * t; const by = Y[p] + (Y[n] - Y[p]) * t; const bz = Z[p] + (Z[n] - Z[p]) * t;
      const ph = r() * TAU; const c = Math.cos(ph); const s = Math.sin(ph);
      const spray = sp.spray && r() < sp.spray.share;
      const size = (spray ? sp.spray.size : sp.leafSize) * (0.78 + 0.44 * r()) * (1 + 0.18 * depth);
      const pet = size * (spray ? 0.04 + 0.05 * r() : 0.18 + 0.12 * r());
      // the petiole sticks out of the twig, a little forward
      let qx = c * ux + s * vx + tx * 0.45; let qy = c * uy + s * vy + ty * 0.45; let qz = c * uz + s * vz + tz * 0.45;
      let ql = Math.hypot(qx, qy, qz); qx /= ql; qy /= ql; qz /= ql;
      // the blade: along the petiole, out of the crown, sagging; hanging on a strand
      const hang = K[n] === 3 ? 1.3 : 0.25;
      let ax = qx * 0.8 + ox * 0.45 + (r() - 0.5) * 0.5; let ay = qy * 0.8 + oy * 0.45 - hang + (r() - 0.5) * 0.5;
      let az = qz * 0.8 + oz * 0.45 + (r() - 0.5) * 0.5;
      if (box) { ax = ox * 0.9 + (r() - 0.5) * 1.1; ay = oy * 0.9 + (r() - 0.5) * 1.1 + 0.25; az = oz * 0.9 + (r() - 0.5) * 1.1; }
      let al = Math.hypot(ax, ay, az) || 1; ax /= al; ay /= al; az /= al;
      // the face turns to the sky and the outside
      let nx = ox * 0.7 + (r() - 0.5) * 1.3; let ny = 1.0 + (r() - 0.5) * 0.9; let nz = oz * 0.7 + (r() - 0.5) * 1.3;
      if (box) { nx = ox * 1.4 + (r() - 0.5) * 1.2; ny = oy * 1.4 + 0.5 + (r() - 0.5) * 1.2; nz = oz * 1.4 + (r() - 0.5) * 1.2; }
      const dn = nx * ax + ny * ay + nz * az; nx -= ax * dn; ny -= ay * dn; nz -= az * dn;
      let nl = Math.hypot(nx, ny, nz);
      if (nl < 1e-3) { nx = ay * 0 - az * 1; ny = az * 0 - ax * 0; nz = ax * 1 - ay * 0; nl = Math.hypot(nx, ny, nz) || 1; }
      nx /= nl; ny /= nl; nz /= nl;
      const cells = spray ? sp.spray.cells : sp.leafCells;
      leaves.push({
        x: bx + qx * pet, y: by + qy * pet, z: bz + qz * pet, ax, ay, az, nx, ny, nz, size,
        cell: cells[Math.floor(r() * cells.length)], flip: r() < 0.5, node: n,
        tint: r(), shade: depth, phase: r(), sick: r(), fill: spray ? 0.5 : 0.42,
      });
    }
  }
  return leaves;
}

/* Baked light ------------------------------------------------------------------------------------ */
// the sun's bearings the transmittance is baked at (its height: SUN_ELEVATION), and the sky's
const SUN_ELEVATION = 0.22;
const SKY_DIRS = (() => {
  const out = [[0, 1, 0]];
  for (const [el, n, off] of [[0.95, 3, 0.4], [0.4, 5, 0]]) {
    for (let i = 0; i < n; i++) { const a = off + (i / n) * TAU; out.push([Math.cos(el) * Math.cos(a), Math.sin(el), Math.cos(el) * Math.sin(a)]); }
  }
  return out;
})();
export const SUN_BINS = 8;
// a voxel grid of the plant's leaf and bark area; returns light(x, y, z) → [ao, t0..t7]
function lightField(tree) {
  const { X, Y, Z, P, R, leaves, sp } = tree;
  let x0 = Infinity; let y0 = Infinity; let z0 = Infinity; let x1 = -Infinity; let y1 = -Infinity; let z1 = -Infinity;
  for (const l of leaves) { x0 = Math.min(x0, l.x); y0 = Math.min(y0, l.y); z0 = Math.min(z0, l.z); x1 = Math.max(x1, l.x); y1 = Math.max(y1, l.y); z1 = Math.max(z1, l.z); }
  for (let n = 0; n < X.length; n++) { x0 = Math.min(x0, X[n]); y0 = Math.min(y0, Y[n]); z0 = Math.min(z0, Z[n]); x1 = Math.max(x1, X[n]); y1 = Math.max(y1, Y[n]); z1 = Math.max(z1, Z[n]); }
  const ext = Math.max(x1 - x0, y1 - y0, z1 - z0);
  const vs = clamp(ext / 30, 0.08, 0.5);
  x0 -= vs; y0 -= vs; z0 -= vs; x1 += vs; y1 += vs; z1 += vs;
  const nx = Math.ceil((x1 - x0) / vs); const ny = Math.ceil((y1 - y0) / vs); const nz = Math.ceil((z1 - z0) / vs);
  const grid = new Float32Array(nx * ny * nz);
  const at = (x, y, z) => {
    const i = Math.floor((x - x0) / vs); const j = Math.floor((y - y0) / vs); const k = Math.floor((z - z0) / vs);
    return i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz ? -1 : (k * ny + j) * nx + i;
  };
  const inv = 1 / (vs * vs * vs);
  // leaf area: the blade covers about 0.55 of its square; G = 0.5 for leaves at random angles
  for (const l of leaves) { const c = at(l.x + l.ax * l.size * 0.5, l.y + l.ay * l.size * 0.5, l.z + l.az * l.size * 0.5); if (c >= 0) { grid[c] += 0.5 * l.fill * l.size * l.size * inv; } }
  for (let n = 1; n < X.length; n++) {
    const p = P[n]; const c = at((X[n] + X[p]) / 2, (Y[n] + Y[p]) / 2, (Z[n] + Z[p]) / 2);
    if (c >= 0) { grid[c] += 2 * R[n] * Math.hypot(X[n] - X[p], Y[n] - Y[p], Z[n] - Z[p]) * 0.8 * inv; }
  }
  const dens = sp.density || 1;
  // clumping: leaves bunch on their shoots, so a crown passes more light than an even fog of the
  // same leaf area (the sun at 0.5, the diffuse sky at 0.8 of the even-fog optical depth)
  const march = (x, y, z, dx, dy, dz, j, clump) => {
    let tau = 0; let t = vs * (0.6 + 0.8 * j);
    for (let s = 0; s < 400; s++) {
      const c = at(x + dx * t, y + dy * t, z + dz * t);
      if (c < 0) { break; }
      tau += grid[c] * vs * 1.5; t += vs * 1.5;
    }
    return Math.exp(-tau * dens * clump);
  };
  const sun = [];
  for (let b = 0; b < SUN_BINS; b++) { const a = (b / SUN_BINS) * TAU; sun.push([Math.cos(SUN_ELEVATION) * Math.cos(a), Math.sin(SUN_ELEVATION), Math.cos(SUN_ELEVATION) * Math.sin(a)]); }
  return (x, y, z, j) => {
    const out = new Float32Array(1 + SUN_BINS);
    let ao = 0;
    for (const d of SKY_DIRS) { ao += march(x, y, z, d[0], d[1], d[2], j, 0.8); }
    out[0] = ao / SKY_DIRS.length;
    for (let b = 0; b < SUN_BINS; b++) { out[1 + b] = march(x, y, z, sun[b][0], sun[b][1], sun[b][2], j, 0.5); }
    return out;
  };
}

/* Meshes ------------------------------------------------------------------------------------- */
// the bark's tile: metres round and along
const BARK_TILE = { plane: [0.9, 1.1], lime: [0.6, 1.0], maple: [0.6, 1.0], birch: [0.8, 0.8] };
const LOD = [
  { minR: 0.009, sides: (r) => clamp(Math.round(3 + r * 36), 3, 12), step: (r) => (r > 0.035 ? 1 : 2), leaves: 1 },
  { minR: 0.035, sides: (r) => clamp(Math.round(2 + r * 18), 3, 7), step: (r) => (r > 0.08 ? 1 : 3), leaves: 0.24 },
];
// the cells of the leaf atlas: CELLS x CELLS cells
const CELLS = 4;
// a plant's wind phase for a limb, 0..1
const limbPhase = (tree, limb) => (limb < 0 ? 0 : (hashString(tree.seed + ":" + limb) % 1000) / 1000);

export function buildTree(tree, lod = 0) {
  const t0 = Date.now();
  const L = LOD[lod];
  const { X, Y, Z, R, chains, chainOf, crown, sp } = tree;
  const bumps = noise3(tree.seed ^ 0x77);
  if (!tree.light) {
    const field = lightField(tree);
    const nodeLight = new Array(X.length);
    for (let n = 0; n < X.length; n++) { nodeLight[n] = field(X[n], Y[n], Z[n], ((n * 0.618) % 1)); }
    const leafLight = tree.leaves.map((l, i) => field(l.x + l.ax * l.size * 0.5, l.y + l.ay * l.size * 0.5, l.z + l.az * l.size * 0.5, (i * 0.618) % 1));
    tree.light = { nodeLight, leafLight, ms: Date.now() - t0 };
  }
  const { nodeLight, leafLight } = tree.light;
  // flexibility: how far a node is out from the trunk, and how thin
  const flex = (n) => {
    if (tree.K[n] === 0) { return 0; }
    const hd = Math.hypot(X[n] - crown.cx, Z[n] - crown.cz) / crown.rx;
    return Math.pow(Math.min(1.2, hd), 1.3) * (0.3 + 0.7 * (1 - smooth(0.012, 0.16, R[n])));
  };

  // bark tubes
  const pos = []; const nor = []; const uv = []; const wind = []; const lit = []; const idx = [];
  const tile = BARK_TILE[sp.bark] || [0.7, 1];
  for (let ci = 0; ci < chains.length; ci++) {
    const ch = chains[ci];
    const own = ch.nodes[ch.parent < 0 ? 0 : 1];
    if (own === undefined || R[own] < L.minR) { continue; }
    // the rings: every node, every second or third on thin runs; stop where it gets too thin
    const keep = [];
    const pts = ch.nodes;
    const st = L.step(R[own]);
    for (let i = 0; i < pts.length; i++) {
      const n = pts[i];
      const rr = i === 0 && ch.parent >= 0 ? R[pts[1]] : R[n];
      if (i > 0 && rr < L.minR * 0.6) { break; }
      if (i === 0 || i === pts.length - 1 || i % st === 0) { keep.push([n, rr]); }
    }
    if (keep.length < 2) { continue; }
    const sides = L.sides(R[own]);
    // radii eased through forks (no step where a limb leaves the trunk), a collar where a branch starts
    const rs = keep.map((k) => k[1]);
    if (ch.parent >= 0 && rs.length > 2) { rs[0] = rs[1] * 1.5; rs[1] *= 1.12; }
    for (let pass = 0; pass < 3; pass++) { for (let i = 1; i < rs.length - 1; i++) { rs[i] = rs[i] * 0.5 + (rs[i - 1] + rs[i + 1]) * 0.25; } }
    const lobe = ci * 7.3;
    const wraps = Math.max(1, Math.round((TAU * R[own]) / tile[0]));
    const phase = limbPhase(tree, ch.limb) + (ci % 7) * 0.013;
    // parallel transport frames
    let fx = 0; let fy = 0; let fz = 0; let along = 0;
    const base = pos.length / 3;
    for (let i = 0; i < keep.length; i++) {
      const n = keep[i][0]; const rr = rs[i];
      const a = keep[Math.max(0, i - 1)][0]; const b = keep[Math.min(keep.length - 1, i + 1)][0];
      let tx = X[b] - X[a]; let ty = Y[b] - Y[a]; let tz = Z[b] - Z[a];
      const tl = Math.hypot(tx, ty, tz) || 1; tx /= tl; ty /= tl; tz /= tl;
      if (i === 0) {
        fx = -tz; fy = 0; fz = tx; if (Math.hypot(fx, fy, fz) < 1e-3) { fx = 1; fy = 0; fz = 0; }
      } else {
        const p = keep[i - 1][0];
        along += Math.hypot(X[n] - X[p], Y[n] - Y[p], Z[n] - Z[p]);
      }
      const d = fx * tx + fy * ty + fz * tz; fx -= tx * d; fy -= ty * d; fz -= tz * d;
      const fl = Math.hypot(fx, fy, fz) || 1; fx /= fl; fy /= fl; fz /= fl;
      const gx = ty * fz - tz * fy; const gy = tz * fx - tx * fz; const gz = tx * fy - ty * fx;
      const li = nodeLight[n]; const fl2 = flex(n);
      for (let s = 0; s <= sides; s++) {
        const an = (s / sides) * TAU; const c = Math.cos(an); const sn = Math.sin(an);
        const ox = fx * c + gx * sn; const oy = fy * c + gy * sn; const oz = fz * c + gz * sn;
        // bark lobes on the thicker wood, and the root buttress
        let rb = rr;
        if (rr > 0.035) { rb *= 1 + 0.07 * bumps(c * 2.2 + lobe, sn * 2.2, along * 0.8); }
        if (ci === 0 && !sp.stems) { rb *= 1 + 0.26 * Math.exp(-Y[n] / 0.3) * Math.pow(Math.max(0, Math.cos(an * 5 + 1.1)), 2); }
        pos.push(X[n] + ox * rb, Y[n] + oy * rb, Z[n] + oz * rb);
        nor.push(ox, oy, oz);
        uv.push((s / sides) * wraps, along / tile[1]);
        wind.push(phase, fl2, li[0], 0);
        for (let k = 1; k <= SUN_BINS; k++) { lit.push(li[k]); }
      }
      if (i > 0) {
        const r0 = base + (i - 1) * (sides + 1); const r1 = base + i * (sides + 1);
        // wound so the outside faces out: (ring, next angle, next ring)
        for (let s = 0; s < sides; s++) { idx.push(r0 + s, r0 + s + 1, r1 + s, r0 + s + 1, r1 + s + 1, r1 + s); }
      }
    }
    // a cone over the cut end
    const [ln, lr] = keep[keep.length - 1];
    const lp = keep[keep.length - 2][0];
    let tx = X[ln] - X[lp]; let ty = Y[ln] - Y[lp]; let tz = Z[ln] - Z[lp]; const tl = Math.hypot(tx, ty, tz) || 1;
    tx /= tl; ty /= tl; tz /= tl;
    const tip = pos.length / 3; const li = nodeLight[ln];
    const cap = ch.forked ? 1.1 : 2.5; // a stem that forks ends in a dome inside its limbs
    pos.push(X[ln] + tx * lr * cap, Y[ln] + ty * lr * cap, Z[ln] + tz * lr * cap); nor.push(tx, ty, tz);
    uv.push(0.5 * wraps, (along + lr * cap) / tile[1]); wind.push(phase, flex(ln), li[0], 0);
    for (let k = 1; k <= SUN_BINS; k++) { lit.push(li[k]); }
    const last = base + (keep.length - 1) * (sides + 1);
    for (let s = 0; s < sides; s++) { idx.push(last + s, last + s + 1, tip); }
  }

  // leaves: a quad each, bent along the midrib by its normals, its tip sagging
  const lpos = []; const lnor = []; const luv = []; const lwind = []; const llit = []; const lcol = []; const lidx = [];
  const leaves = tree.leaves;
  const pick = L.leaves;
  const grow = pick < 1 ? 1.18 / Math.sqrt(pick) : 1; // the reduced crown a little overfilled: it reads as dense as the full one
  const cs = 1 / CELLS;
  for (let i = 0; i < leaves.length; i++) {
    const f = leaves[i];
    if (pick < 1 && ((i * 0.6180339) % 1) >= pick) { continue; }
    const size = f.size * grow;
    const sx = f.ay * f.nz - f.az * f.ny; const sy = f.az * f.nx - f.ax * f.nz; const sz = f.ax * f.ny - f.ay * f.nx;
    const h = size / 2; const sag = size * 0.14; const cup = 0.42; const tilt = 0.28;
    const v = lpos.length / 3;
    const bx = f.x; const by = f.y; const bz = f.z;
    const tx = bx + f.ax * size - f.nx * sag; const ty = by + f.ay * size - f.ny * sag; const tz = bz + f.az * size - f.nz * sag;
    lpos.push(bx - sx * h, by - sy * h, bz - sz * h, bx + sx * h, by + sy * h, bz + sz * h,
      tx + sx * h, ty + sy * h, tz + sz * h, tx - sx * h, ty - sy * h, tz - sz * h);
    const nrm = (a, b) => {
      const x = f.nx + sx * a + f.ax * b; const y = f.ny + sy * a + f.ay * b; const z = f.nz + sz * a + f.az * b;
      const l = Math.hypot(x, y, z) || 1; lnor.push(x / l, y / l, z / l);
    };
    nrm(cup, 0); nrm(-cup, 0); nrm(-cup, tilt); nrm(cup, tilt);
    const cu = (f.cell % CELLS) * cs; const cv = Math.floor(f.cell / CELLS) * cs;
    const u0 = f.flip ? cu + cs : cu; const u1 = f.flip ? cu : cu + cs;
    luv.push(u0, cv, u1, cv, u1, cv + cs, u0, cv + cs);
    const li = leafLight[i]; const ph = limbPhase(tree, chains[chainOf[f.node]].limb); const fl = flex(f.node);
    for (let k = 0; k < 4; k++) {
      lwind.push(ph, fl, li[0], k < 2 ? 0 : 1 + f.phase * 0.999);
      for (let b = 1; b <= SUN_BINS; b++) { llit.push(li[b]); }
    }
    // tint: sun leaves lighter and yellower, shade leaves darker and bluer; a few tired leaves
    const tired = f.sick < 0.03 ? 1 : f.sick < 0.07 ? 0.5 : 0;
    const sunny = li[0];
    const tr = (0.86 + 0.22 * f.tint) * (0.9 + 0.2 * sunny) + tired * 0.35;
    const tg = (0.88 + 0.18 * f.tint) * (0.92 + 0.12 * sunny) + tired * 0.05;
    const tb = (0.84 + 0.2 * (1 - f.tint)) * (0.95 - 0.1 * sunny) - tired * 0.2;
    for (let k = 0; k < 4; k++) { lcol.push(clamp(tr / 1.5, 0, 1), clamp(tg / 1.5, 0, 1), clamp(tb / 1.5, 0, 1)); }
    lidx.push(v, v + 1, v + 2, v, v + 2, v + 3);
  }
  const pack = (p, n, u, w, l, i, c) => ({
    position: new Float32Array(p), normal: new Float32Array(n), uv: new Float32Array(u),
    wind: new Float32Array(w), light: Uint8Array.from(l, (x) => Math.round(clamp(x, 0, 1) * 255)),
    color: c ? Uint8Array.from(c, (x) => Math.round(x * 255)) : null,
    index: p.length / 3 > 65535 ? new Uint32Array(i) : new Uint16Array(i),
  });
  return {
    bark: pack(pos, nor, uv, wind, lit, idx, null),
    leaves: pack(lpos, lnor, luv, lwind, llit, lidx, lcol),
    height: tree.H, crown: { ...crown },
    radius: Math.max(crown.rx, crown.lz || 0) * 1.25,
    stats: { nodes: X.length, chains: chains.length, leaves: lidx.length / 6, barkTris: idx.length / 3, leafTris: lidx.length / 3, lightMs: tree.light.ms, ms: Date.now() - t0 },
  };
}
