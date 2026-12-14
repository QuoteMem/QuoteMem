/* QuoteMem memory universe: the real skin's town surfaces (imported by real-town.js only).

   Every surface of the town is computed here at load time from seeded, tileable noise: no image
   files. Each surface is one layer of two texture arrays: its colour (sRGB) and its relief and
   finish (normal x, normal y, roughness, cavity). Colour layers that the town tints per building
   (plaster, painted wood, fabric) are near-white; the others carry their own colour.

   townTextureData({size, seed}) → {albedo, surface} (plain arrays: no THREE, so a
     worker or Node makes them)
   LAYER: name → layer index; TILE: metres one layer's texture spans. */

export const LAYERS = Object.freeze([
  "plaster", "brick", "stone", "tile", "slate", "asphalt", "paving", "wood",
  "zinc", "gravel", "granite", "paint", "louvre", "fabric", "garden", "macro",
]);
export const LAYER = Object.freeze(Object.fromEntries(LAYERS.map((n, i) => [n, i])));
// metres covered by one repeat of each layer (brick: 4 bricks by 15 courses; tile: 8 by 6 ...)
export const TILE = Object.freeze({
  plaster: 2.0, brick: 1.0, stone: 2.4, tile: 2.0, slate: 1.2, asphalt: 4.0, paving: 2.4, wood: 1.0,
  zinc: 2.0, gravel: 2.0, granite: 1.2, paint: 1.0, louvre: 0.6, fabric: 1.0, garden: 3.0, macro: 64.0,
});

/* Seeded, periodic value noise ------------------------------------------------------------- */
function hash3(x, y, s) {
  let h = (Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(s, 1442695041)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}
const mod = (a, p) => ((a % p) + p) % p;
// each lattice (period p, seed s) is hashed once per texture build, then read from a table
let lattices = new Map();
function lattice(p, s) {
  const key = p * 1000003 + s;
  let t = lattices.get(key);
  if (!t) {
    t = new Float32Array(p * p);
    for (let j = 0; j < p; j++) { for (let i = 0; i < p; i++) { t[j * p + i] = hash3(i, j, s); } }
    lattices.set(key, t);
  }
  return t;
}
// smooth value noise on a lattice of period p cells (x, y in cells)
function vnoise(x, y, p, s) {
  const t = lattice(p, s);
  const xi = Math.floor(x); const yi = Math.floor(y);
  const fx = x - xi; const fy = y - yi;
  const x0 = mod(xi, p); const y0 = mod(yi, p); const x1 = x0 + 1 === p ? 0 : x0 + 1; const y1 = y0 + 1 === p ? 0 : y0 + 1;
  const u = fx * fx * (3 - 2 * fx); const v = fy * fy * (3 - 2 * fy);
  const a = t[y0 * p + x0]; const b = t[y0 * p + x1]; const c = t[y1 * p + x0]; const d = t[y1 * p + x1];
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
}
// fractal sum over a tile: (u, v) in [0, 1), p cells at the base octave
function fbm(u, v, p, s, oct = 4, gain = 0.5) {
  let sum = 0; let amp = 0.5; let norm = 0; let f = p;
  for (let o = 0; o < oct; o++) { sum += amp * vnoise(u * f, v * f, f, s + o * 101); norm += amp; amp *= gain; f *= 2; }
  return sum / norm;
}
// a cell id's own random number (tileable: ids are taken modulo the counts by the caller)
const cell = (i, j, s) => hash3(i, j, s + 7919);
const clamp01 = (x) => (x < 0 ? 0 : x > 1 ? 1 : x);
const smooth = (a, b, x) => { const t = clamp01((x - a) / (b - a)); return t * t * (3 - 2 * t); };

/* The layers: each returns [r, g, b, height, roughness] for a point (u, v) of its tile -------- */
// a running-bond grid: column, row and the position inside the unit (0..1 each)
function bond(u, v, cols, rows, stagger = 0.5) {
  const row = Math.floor(v * rows);
  const off = (row % 2) * stagger;
  const x = u * cols + off;
  const col = Math.floor(x);
  return { col: mod(col, cols), row: mod(row, rows), fx: x - col, fy: v * rows - row };
}
// distance to a unit's edge, in fractions of its width and height
const edgeDist = (fx, fy, ax, ay) => Math.min(fx * ax, (1 - fx) * ax, fy * ay, (1 - fy) * ay);

const MAKERS = {
  plaster(u, v, s) {
    const big = fbm(u, v, 3, s, 4);
    const mid = fbm(u, v, 12, s + 1, 3);
    const grain = vnoise(u * 256, v * 256, 256, s + 2);
    // hairline cracks: the zero line of a ridged noise, in places
    const ridge = Math.abs(fbm(u, v, 5, s + 3, 3) - 0.5);
    const crack = (1 - smooth(0.0, 0.012, ridge)) * smooth(0.55, 0.7, fbm(u, v, 2, s + 4, 2));
    const l = 0.8 + 0.09 * (big - 0.5) + 0.05 * (mid - 0.5) + 0.05 * (grain - 0.5) - 0.18 * crack;
    const h = 0.55 + 0.25 * (mid - 0.5) + 0.12 * (grain - 0.5) - 0.3 * crack;
    return [l, l * 0.995, l * 0.985, h, 0.9 + 0.06 * (big - 0.5)];
  },
  brick(u, v, s) {
    const b = bond(u, v, 4, 15);
    const id = cell(b.col, b.row, s);
    const id2 = cell(b.col, b.row, s + 5);
    // the brick's own colour: reds and browns, a few dark burnt ones and a few pale ones
    let r = 0.47 + 0.12 * (id - 0.5); let g = 0.22 + 0.06 * (id2 - 0.5); let bl = 0.15 + 0.04 * (id - 0.5);
    if (id2 > 0.88) { r *= 0.62; g *= 0.6; bl *= 0.62; } else if (id2 < 0.08) { r = 0.6; g = 0.42; bl = 0.33; }
    const e = edgeDist(b.fx, b.fy, 0.25, 1 / 15);
    const mortar = 1 - smooth(0.004, 0.0075, e);
    const n = vnoise(u * 160, v * 160, 160, s + 2);
    const f = 0.86 + 0.28 * n;
    const m = 0.62 + 0.1 * (vnoise(u * 90, v * 90, 90, s + 3) - 0.5);
    const rr = r * f * (1 - mortar) + m * mortar;
    const gg = g * f * (1 - mortar) + m * 0.96 * mortar;
    const bb = bl * f * (1 - mortar) + m * 0.88 * mortar;
    const h = (1 - mortar) * (0.75 + 0.2 * smooth(0.0, 0.02, e) + 0.08 * (n - 0.5)) + mortar * 0.15;
    return [rr, gg, bb, h, 0.86 + 0.08 * mortar];
  },
  stone(u, v, s) {
    // ashlar: six courses of 0.4 m, blocks of 0.6 to 1.2 m, joints of a few millimetres
    const rows = 6; const row = Math.floor(v * rows);
    const fy = v * rows - row;
    const jr = cell(row, 0, s);
    const units = jr < 0.5 ? [0.25, 0.5, 0.75, 1] : [0.33, 0.58, 1];
    const off = cell(row, 1, s) * 0.25;
    const x = mod(u - off, 1);
    let c = 0; let prev = 0;
    while (x > units[c]) { prev = units[c]; c += 1; }
    const fx = (x - prev) / (units[c] - prev);
    const id = cell(c, row, s + 3);
    const e = edgeDist(fx, fy, (units[c] - prev) * 2.4, 2.4 / rows);
    const joint = 1 - smooth(0.006, 0.012, e);
    const n = fbm(u, v, 24, s + 4, 3);
    const speck = vnoise(u * 300, v * 300, 300, s + 6);
    const tone = 0.95 + 0.12 * (id - 0.5) + 0.08 * (n - 0.5) + 0.04 * (speck - 0.5);
    const l = tone * (1 - joint * 0.35);
    const h = (1 - joint) * (0.7 + 0.25 * smooth(0, 0.03, e) + 0.06 * (n - 0.5)) + joint * 0.2;
    return [0.8 * l, 0.74 * l, 0.63 * l, h, 0.82];
  },
  tile(u, v, s) {
    // pantiles: 8 columns of curved tiles, 6 courses down the slope (v grows up the slope)
    const cols = 8; const rows = 6;
    const row = Math.floor(v * rows); const fy = v * rows - row;
    const x = u * cols + (row % 2) * 0.12;
    const col = Math.floor(x); const fx = x - col;
    const id = cell(mod(col, cols), mod(row, rows), s);
    const id2 = cell(mod(col, cols), mod(row, rows), s + 9);
    const arch = Math.sin(Math.PI * fx); // the barrel across the tile
    const lip = 1 - smooth(0.0, 0.16, fy); // the thick lower edge of each course
    const gap = 1 - smooth(0.02, 0.12, Math.min(fx, 1 - fx));
    let r = 0.6 + 0.1 * (id - 0.5); let g = 0.31 + 0.06 * (id2 - 0.5); let b = 0.19 + 0.04 * (id - 0.5);
    if (id > 0.9) { r *= 0.72; g *= 0.7; b *= 0.72; } else if (id < 0.12) { r = 0.68; g = 0.45; b = 0.34; }
    const n = fbm(u, v, 10, s + 3, 3);
    const lichen = smooth(0.68, 0.78, fbm(u, v, 6, s + 4, 4)) * 0.8;
    const dark = 0.62 + 0.38 * arch * (1 - 0.5 * gap) - 0.25 * lip * (1 - arch);
    const f = (0.88 + 0.24 * (n - 0.5)) * dark;
    r = r * f; g = g * f; b = b * f;
    r = r * (1 - lichen) + 0.52 * lichen; g = g * (1 - lichen) + 0.5 * lichen; b = b * (1 - lichen) + 0.38 * lichen;
    const h = 0.25 + 0.6 * arch + 0.2 * lip - 0.3 * gap;
    return [r, g, b, h, 0.72 + 0.1 * lichen];
  },
  slate(u, v, s) {
    const b = bond(u, v, 6, 8);
    const id = cell(b.col, b.row, s);
    const e = edgeDist(b.fx, b.fy, 0.2, 0.15);
    const gap = 1 - smooth(0.002, 0.006, e);
    const lip = 1 - smooth(0.0, 0.1, b.fy);
    const n = fbm(u, v, 20, s + 2, 3);
    const l = (0.9 + 0.2 * (id - 0.5) + 0.12 * (n - 0.5)) * (1 - 0.45 * gap) * (1 - 0.15 * lip);
    return [0.27 * l, 0.29 * l, 0.32 * l, 0.6 + 0.3 * lip - 0.4 * gap + 0.05 * (n - 0.5), 0.55];
  },
  asphalt(u, v, s) {
    const agg = vnoise(u * 700, v * 700, 700, s);
    const agg2 = vnoise(u * 330, v * 330, 330, s + 1);
    const patch = fbm(u, v, 3, s + 2, 3);
    // a few hairline cracks only (closed loops of a ridged noise read as drawn shapes)
    const ridge = Math.abs(fbm(u, v, 9, s + 3, 2) - 0.5);
    const crack = (1 - smooth(0.0, 0.0035, ridge)) * smooth(0.64, 0.74, fbm(u, v, 3, s + 4, 2));
    const stone = smooth(0.74, 0.84, agg) * 0.45 + smooth(0.76, 0.86, agg2) * 0.25;
    const l = 0.13 + 0.035 * (patch - 0.5) + 0.1 * stone - 0.05 * crack;
    return [l * 1.02, l, l * 0.96, 0.5 + 0.3 * stone - 0.4 * crack, 0.88 - 0.12 * stone];
  },
  paving(u, v, s) {
    // concrete slabs of 0.6 by 0.4 m
    const b = bond(u, v, 4, 6, 0);
    const id = cell(b.col, b.row, s);
    const e = edgeDist(b.fx, b.fy, 0.6, 0.4);
    const joint = 1 - smooth(0.003, 0.007, e);
    const n = fbm(u, v, 16, s + 2, 4);
    const stain = smooth(0.6, 0.8, fbm(u, v, 4, s + 3, 3));
    const l = (0.66 + 0.07 * (id - 0.5) + 0.06 * (n - 0.5) - 0.08 * stain) * (1 - 0.4 * joint);
    return [l, l * 0.98, l * 0.94, (1 - joint) * (0.7 + 0.1 * (n - 0.5)) + 0.1, 0.86];
  },
  wood(u, v, s) {
    // painted vertical boards, the paint worn through here and there
    const x = u * 8; const col = Math.floor(x); const fx = x - col;
    const grain = vnoise(u * 160 + cell(col, 0, s) * 13, v * 6, 160, s + 1);
    const seam = 1 - smooth(0.02, 0.07, Math.min(fx, 1 - fx));
    const wear = smooth(0.74, 0.8, fbm(u, v, 8, s + 2, 4));
    const paint = 0.86 + 0.05 * (grain - 0.5);
    const l = paint * (1 - 0.4 * seam);
    const r = l * (1 - wear) + 0.32 * wear; const g = l * (1 - wear) + 0.22 * wear; const b = l * (1 - wear) + 0.14 * wear;
    return [r, g, b, 0.6 - 0.4 * seam + 0.1 * (grain - 0.5) - 0.1 * wear, 0.55 + 0.3 * wear];
  },
  zinc(u, v, s) {
    const x = u * 4; const fx = x - Math.floor(x);
    const seam = 1 - smooth(0.0, 0.04, Math.abs(fx - 0.5));
    const ox = fbm(u, v, 6, s, 4);
    const l = 0.48 + 0.1 * (ox - 0.5) + 0.1 * seam;
    return [l * 0.97, l, l * 1.02, 0.4 + 0.5 * seam, 0.42 + 0.2 * ox];
  },
  gravel(u, v, s) {
    const a = vnoise(u * 400, v * 400, 400, s); const b = vnoise(u * 180, v * 180, 180, s + 1);
    const blot = fbm(u, v, 4, s + 2, 3);
    const l = 0.3 + 0.12 * (a - 0.5) + 0.08 * (b - 0.5) - 0.06 * (blot - 0.5);
    return [l, l * 0.97, l * 0.92, 0.5 + 0.4 * (a - 0.5), 0.95];
  },
  granite(u, v, s) {
    const a = vnoise(u * 360, v * 360, 360, s); const b = vnoise(u * 140, v * 140, 140, s + 1);
    const dark = smooth(0.7, 0.75, a); const lite = smooth(0.78, 0.82, b);
    const l = 0.56 - 0.25 * dark + 0.15 * lite + 0.04 * (fbm(u, v, 6, s + 2, 3) - 0.5);
    return [l, l * 0.985, l * 0.96, 0.6 + 0.1 * (a - 0.5), 0.68];
  },
  paint(u, v, s) {
    const wear = smooth(0.55, 0.75, fbm(u, v, 6, s, 4)) * 0.7 + 0.3 * smooth(0.6, 0.8, vnoise(u * 90, v * 90, 90, s + 1));
    const l = 0.82 * (1 - wear) + 0.22 * wear;
    return [l, l * 0.99, l * 0.95, 0.55, 0.7 + 0.2 * wear];
  },
  louvre(u, v, s) {
    // shutter slats every 5 cm, a frame stile at each side of the repeat
    const y = v * 12; const fy = y - Math.floor(y);
    const slat = fy; // each slat tilts: bright upper edge, shadowed lower edge
    const stile = 1 - smooth(0.0, 0.03, Math.min(u, 1 - u));
    const l = (0.62 + 0.36 * slat) * (1 - stile) + 0.9 * stile;
    const wear = smooth(0.75, 0.82, fbm(u, v, 6, s, 3));
    return [l * (1 - wear) + 0.3 * wear, l * (1 - wear) + 0.22 * wear, l * (1 - wear) + 0.15 * wear, 0.2 + 0.6 * slat, 0.6];
  },
  fabric(u, v, s) {
    const w = 0.5 + 0.25 * Math.sin(u * 2 * Math.PI * 120) * Math.sin(v * 2 * Math.PI * 120);
    const n = fbm(u, v, 8, s, 3);
    const l = 0.88 + 0.06 * (n - 0.5) - 0.04 * (w - 0.5);
    return [l, l * 0.98, l * 0.95, 0.5 + 0.3 * (w - 0.5), 0.92];
  },
  garden(u, v, s) {
    const a = fbm(u, v, 6, s, 5); const b = vnoise(u * 220, v * 220, 220, s + 1);
    const soil = smooth(0.62, 0.72, fbm(u, v, 3, s + 2, 3));
    const r = (0.17 + 0.08 * (a - 0.5) + 0.05 * (b - 0.5)) * (1 - soil) + 0.3 * soil;
    const g = (0.25 + 0.1 * (a - 0.5) + 0.06 * (b - 0.5)) * (1 - soil) + 0.24 * soil;
    const bl = (0.11 + 0.04 * (a - 0.5)) * (1 - soil) + 0.17 * soil;
    return [r, g, bl, 0.5 + 0.3 * (b - 0.5), 0.95];
  },
};

// the macro layer (surface array only, linear): broad patches, finer patches, vertical streaks, speckle
function macro(u, v, s) {
  return [
    fbm(u, v, 4, s, 5),
    fbm(u, v, 16, s + 1, 4),
    vnoise(u * 256, v * 6, 256, s + 2) * 0.7 + vnoise(u * 512, v * 12, 512, s + 3) * 0.3,
    vnoise(u * 128, v * 128, 128, s + 4),
  ];
}

const NORMAL_STRENGTH = Object.freeze({
  plaster: 1.2, brick: 3.2, stone: 2.4, tile: 3.6, slate: 2.6, asphalt: 1.4, paving: 2.2, wood: 1.6,
  zinc: 1.4, gravel: 2.0, granite: 1.0, paint: 0.6, louvre: 3.0, fabric: 0.8, garden: 1.2, macro: 0,
});

/* The texture data ------------------------------------------------------------------------- */
// size: texels per layer side (a power of two); every byte depends on size and seed only
export function townTextureData({ size = 256, seed = 11 } = {}) {
  const S = size; const P = S * S; const L = LAYERS.length;
  lattices = new Map();
  const albedo = new Uint8Array(P * 4 * L);
  const surface = new Uint8Array(P * 4 * L);
  const height = new Float32Array(P);
  const enc = (x) => Math.max(0, Math.min(255, Math.round(x * 255)));
  // linear values to sRGB bytes: the colour layers are authored as linear reflectance
  const srgb = (x) => enc(x <= 0.0031308 ? 12.92 * Math.max(0, x) : 1.055 * Math.pow(Math.min(1, x), 1 / 2.4) - 0.055);
  LAYERS.forEach((name, li) => {
    const base = li * P * 4; const s = seed * 131 + li * 977;
    if (name === "macro") {
      for (let y = 0; y < S; y++) {
        for (let x = 0; x < S; x++) {
          const m = macro((x + 0.5) / S, (y + 0.5) / S, s); const i = base + (y * S + x) * 4;
          surface[i] = enc(m[0]); surface[i + 1] = enc(m[1]); surface[i + 2] = enc(m[2]); surface[i + 3] = enc(m[3]);
          albedo[i] = albedo[i + 1] = albedo[i + 2] = 128; albedo[i + 3] = 255;
        }
      }
      return;
    }
    const make = MAKERS[name];
    const rough = new Float32Array(P);
    for (let y = 0; y < S; y++) {
      for (let x = 0; x < S; x++) {
        const [r, g, b, h, ro] = make((x + 0.5) / S, (y + 0.5) / S, s);
        const k = y * S + x; const i = base + k * 4;
        albedo[i] = srgb(r); albedo[i + 1] = srgb(g); albedo[i + 2] = srgb(b); albedo[i + 3] = 255;
        height[k] = h; rough[k] = ro;
      }
    }
    // the normal from the height's slope (wrapping, so it tiles), the cavity from the local dip
    const k = NORMAL_STRENGTH[name] * (S / 256);
    for (let y = 0; y < S; y++) {
      const ym = ((y - 1 + S) % S) * S; const yp = ((y + 1) % S) * S; const y0 = y * S;
      for (let x = 0; x < S; x++) {
        const xm = (x - 1 + S) % S; const xp = (x + 1) % S;
        const dx = (height[y0 + xp] - height[y0 + xm]) * k;
        const dy = (height[yp + x] - height[ym + x]) * k;
        const nz = 1 / Math.sqrt(dx * dx + dy * dy + 1);
        const around = (height[y0 + xp] + height[y0 + xm] + height[yp + x] + height[ym + x]) * 0.25;
        const cav = clamp01(1 - Math.max(0, around - height[y0 + x]) * 2.2);
        const i = base + (y0 + x) * 4;
        surface[i] = enc(-dx * nz * 0.5 + 0.5); surface[i + 1] = enc(-dy * nz * 0.5 + 0.5);
        surface[i + 2] = enc(rough[y0 + x]); surface[i + 3] = enc(cav);
      }
    }
  });
  lattices = new Map();
  return { albedo, surface, size: S, layers: L };
}

// the iron railing's pattern (alpha): bars, a rail top and bottom, a scroll in every other panel
export function railingData(w = 256, h = 128) {
  const a = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const u = x / w; const v = y / h;
      const bar = Math.abs(((u * 16) % 1) - 0.5) < 0.065;
      const rail = v < 0.06 || v > 0.9 || Math.abs(v - 0.16) < 0.02;
      const pu = (u * 4) % 1; const pv = (v - 0.53) / 0.3;
      const ring = Math.abs(Math.hypot((pu - 0.5) * 2.2, pv) - 0.55) < 0.07 && Math.floor(u * 4) % 2 === 0;
      const on = bar || rail || ring;
      const i = (y * w + x) * 4;
      a[i] = a[i + 1] = a[i + 2] = 255; a[i + 3] = on ? 255 : 0;
    }
  }
  return { data: a, width: w, height: h };
}
