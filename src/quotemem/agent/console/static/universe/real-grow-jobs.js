/* What the real skin makes in code at load, as named jobs that take and
   give plain data (real-grow.js runs them in a worker, or on the page where there is none). */

import { leafAtlas, barkTexture } from "./real-veg-tex.js";
import { growTree, buildTree, rng } from "./real-veg-grow.js";
import { townKit } from "./real-town.js";
import { carKit } from "./real-cars.js";

// the water's normal map: many small crossing waves with whole wave numbers, so it tiles
export function waterWaves(seed, waves = 48, sharp = 1) {
  const N = 256;
  const data = new Uint8ClampedArray(N * N * 4); // rounds
  const r = rng(seed);
  const list = [];
  for (let i = 0; i < waves; i++) {
    const k = 1 + Math.floor(Math.pow(r(), 1.6) * 22);
    const a = r() * Math.PI * 2;
    const kx = Math.round(Math.cos(a) * k); const ky = Math.round(Math.sin(a) * k);
    if (!kx && !ky) { continue; }
    list.push([kx, ky, 1 / Math.pow(Math.hypot(kx, ky), 1.15), r() * 6.283]);
  }
  for (let y = 0; y < N; y++) {
    for (let x = 0; x < N; x++) {
      let dx = 0; let dy = 0;
      for (const [kx, ky, a, p] of list) {
        const ph = (2 * Math.PI * (kx * x + ky * y)) / N + p;
        const d = a * Math.cos(ph);
        dx += d * kx; dy += d * ky;
      }
      const s = 0.11 * sharp;
      const nx = -dx * s; const ny = -dy * s; const nz = 1;
      const l = Math.hypot(nx, ny, nz);
      const i = (y * N + x) * 4;
      data[i] = (nx / l * 0.5 + 0.5) * 255; data[i + 1] = (ny / l * 0.5 + 0.5) * 255; data[i + 2] = (nz / l * 0.5 + 0.5) * 255; data[i + 3] = 255;
    }
  }
  return { data: new Uint8Array(data.buffer), size: N };
}

// the colour grade's lookup table: a gentle filmic contrast with lifted blacks, cool shadows and warm
// highlights (`contrast`, `warm`: less of both for a real place), a little richer mid-tone colour; N steps each of red, green and blue
export function gradeTable(N = 32, { contrast = 0.28, warm = 1 } = {}) {
  const data = new Uint8Array(N * N * N * 4);
  const lum = (r, g, b) => 0.2126 * r + 0.7152 * g + 0.0722 * b;
  for (let b = 0; b < N; b++) {
    for (let g = 0; g < N; g++) {
      for (let r = 0; r < N; r++) {
        let c = [r / (N - 1), g / (N - 1), b / (N - 1)];
        c = c.map((x) => x + (x * x * (3 - 2 * x) - x) * contrast);   // S-curve
        const l = lum(...c);
        const sh = 1 - Math.min(1, l / 0.4); const hi = Math.max(0, (l - 0.5) / 0.5);
        c = [c[0] - 0.012 * sh * warm + 0.03 * hi * warm, c[1] + 0.004 * sh * warm + 0.008 * hi * warm, c[2] + 0.022 * sh * warm - 0.035 * hi * warm];
        const l2 = lum(...c);
        const sat = 1.1 - 0.12 * hi;
        c = c.map((x) => l2 + (x - l2) * sat);
        c = c.map((x) => 0.018 + x * 0.976);                           // lifted blacks, soft whites
        const i = ((b * N + g) * N + r) * 4;
        for (let k = 0; k < 3; k++) { data[i + k] = Math.round(Math.min(1, Math.max(0, c[k])) * 255); }
        data[i + 3] = 255;
      }
    }
  }
  return data;
}

export const JOBS = Object.freeze({
  leaves: (seed) => leafAtlas(seed),
  bark: (kind, seed) => barkTexture(kind, seed),
  // one plant at its two levels of detail
  plant(kind, seed) {
    const tree = growTree(kind, seed);
    return { height: tree.H, lods: [0, 1].map((l) => { const b = buildTree(tree, l); return { bark: b.bark, leaves: b.leaves, stats: b.stats }; }) };
  },
  // a real place's street trees, fetched only there: one tree at its two levels, the twigs' picture
  crown: async (kind, seed) => (await import("./real-twin-crown.js")).growCrown(kind, seed),
  twigs: async (seed) => (await import("./real-twin-crown.js")).twigAtlas(seed),
  // the shop's goods and stands and the pictures of their cloths, fetched only with a shop
  goods: async (form, tier) => (await import("./real-shop-pieces.js")).shape(form, tier),
  cloths: async (size) => (await import("./real-shop-pieces.js")).cloths(size),
  town: (opts) => townKit(opts),
  cars: () => carKit(),
  waves: (...args) => waterWaves(...args),
  grade: (n, own) => gradeTable(n, own),
});
