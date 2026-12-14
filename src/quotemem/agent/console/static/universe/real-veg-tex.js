/* QuoteMem memory universe: the real skin's plant textures, drawn in code (imported by the real
   skin's plant modules only). Plain JavaScript with no DOM, so Node runs and tests it.

   leafAtlas(seed): a 512 x 512 atlas of 4 x 4 cells. Each tree kind (plane, lime, maple, birch)
   has two sprays (a shoot with several of its leaves, overlapping) and one single leaf; four cells
   hold shrub and hedge leaves. A leaf's outline is a function of the angle round its petiole
   (palmate lobes with teeth) or of the position along its midrib; its veins are stamped along
   their paths. The colour mips keep each cell's alpha coverage, so leaves neither thin out nor
   swell with distance; the empty texels take their neighbours' colour so no dark fringe bleeds in.
   Returns colour (sRGB, alpha) with its mips and a normal map whose alpha is the blade's
   translucency (veins and overlapping leaves pass less light).

   barkTexture(kind, seed): a tileable 256 x 256 bark, colour and normal map: the camouflage of a
   plane tree (jigsaw patches from grey-olive to cream), the interlaced ridges of a lime, the finer
   fissures of a maple, the white bark of a birch with its dark lenticels and scars. */

import { lattice, rng } from "./real-veg-grow.js";

const TAU = Math.PI * 2;
const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const mix = (a, b, t) => a + (b - a) * t;
const hex = (h) => [((h >> 16) & 255) / 255, ((h >> 8) & 255) / 255, (h & 255) / 255];

// tileable value noise: period px by py lattice cells over the unit square
function tileNoise(seed, px, py) {
  const L = lattice(seed);
  const f = (t) => t * t * (3 - 2 * t);
  return (x, y) => {
    const gx = x * px; const gy = y * py;
    const ix = Math.floor(gx); const iy = Math.floor(gy);
    const u = f(gx - ix); const v = f(gy - iy);
    const x0 = ((ix % px) + px) % px; const x1 = (x0 + 1) % px;
    const y0 = ((iy % py) + py) % py; const y1 = (y0 + 1) % py;
    const a = L(x0, y0, 0); const b = L(x1, y0, 0); const c = L(x0, y1, 0); const d = L(x1, y1, 0);
    return mix(mix(a, b, u), mix(c, d, u), v);
  };
}
function tileFbm(seed, px, py, oct = 4) {
  const ns = []; for (let o = 0; o < oct; o++) { ns.push(tileNoise(seed + o * 101, px << o, py << o)); }
  return (x, y) => { let s = 0; let a = 0.5; let n = 0; for (const f of ns) { s += f(x, y) * a; n += a; a *= 0.5; } return s / n; };
}
// a height field's normal map (wrapped), tangent space, +y up the texture
function normalMap(h, W, H, strength) {
  const out = new Uint8Array(W * H * 4);
  for (let y = 0; y < H; y++) {
    const ym = (y - 1 + H) % H; const yp = (y + 1) % H;
    for (let x = 0; x < W; x++) {
      const xm = (x - 1 + W) % W; const xp = (x + 1) % W;
      const dx = (h[y * W + xp] - h[y * W + xm]) * strength;
      const dy = (h[yp * W + x] - h[ym * W + x]) * strength;
      // rows run down the image while v runs up: the y slope flips
      const nx = -dx; const ny = dy; const nz = 1; const l = Math.hypot(nx, ny, nz);
      const i = (y * W + x) * 4;
      out[i] = Math.round((nx / l * 0.5 + 0.5) * 255); out[i + 1] = Math.round((ny / l * 0.5 + 0.5) * 255);
      out[i + 2] = Math.round((nz / l * 0.5 + 0.5) * 255); out[i + 3] = 255;
    }
  }
  return out;
}

/* Leaves --------------------------------------------------------------------------------------- */
// palm: lobes [angle from the tip's direction, length, half width (rad), roundness] round the
// junction J; heart/ovate: a cardioid round J with a drawn-out tip; profile: a half width along
// the midrib. Colours in sRGB: top, veins; teeth: [count over a half turn, depth].
const LEAF_KINDS = {
  plane: { form: "palm", J: 0.3, body: 0.26, lobes: [[0, 0.66, 0.6, 1.25], [0.95, 0.57, 0.54, 1.25], [1.95, 0.28, 0.5, 1.5]],
    teeth: [9, 0.07], col: 0x4c6526, vein: 0x9aa46a, veinW: 0.011, mottle: 0.1 },
  maple: { form: "palm", J: 0.3, body: 0.3, lobes: [[0, 0.64, 0.5, 0.8], [1.02, 0.6, 0.46, 0.8], [2.0, 0.38, 0.42, 0.9]],
    teeth: [6, 0.16], col: 0x3f5c22, vein: 0x6f8a44, veinW: 0.008, mottle: 0.07 },
  lime: { form: "heart", J: 0.17, len: 0.6, power: 0.55, tip: [0.32, 0.22], asym: 0.08, teeth: [22, 0.035], col: 0x55762b, vein: 0x83a05a, veinW: 0.007, mottle: 0.08 },
  birch: { form: "heart", J: 0.14, len: 0.56, power: 0.75, tip: [0.48, 0.3], base: 2.15, asym: 0.03, teeth: [14, 0.06], teeth2: [34, 0.025], col: 0x67862d, vein: 0x8fa75c, veinW: 0.006, mottle: 0.07 },
  laurel: { form: "profile", v0: 0.07, v1: 0.97, w: 0.27, power: 0.7, col: 0x2f4a1d, vein: 0x6c844a, veinW: 0.007, mottle: 0.05 },
  privet: { form: "profile", v0: 0.08, v1: 0.95, w: 0.22, power: 0.85, col: 0x3d5a22, vein: 0x6f8a4a, veinW: 0.006, mottle: 0.06 },
  chestnut: { form: "profile", v0: 0.02, v1: 0.98, w: 0.17, power: 0.9, bulge: 1.75, col: 0x46662a, vein: 0x7f9a52, veinW: 0.01, mottle: 0.08 }, // one leaflet of seven
  sprig: { form: "sprig", n: 13, col: 0x3a5a20, vein: 0x5d7a3c, veinW: 0.004, mottle: 0.08 },
  sprig2: { form: "sprig", n: 10, col: 0x44632a, vein: 0x6a8645, veinW: 0.004, mottle: 0.08 },
};
// the atlas cells: [kind, variant, spray]; a spray is a shoot with several of the kind's leaves
// (its leaf count, each leaf's length as a share of the cell, how far they swing off the shoot)
const SPRAY = { plane: [4, 0.46, 1.0], maple: [5, 0.42, 1.05], lime: [6, 0.36, 0.95], birch: [9, 0.27, 1.5] };
const ATLAS = [
  ["plane", 0, true], ["plane", 1, true], ["plane", 2], ["laurel", 0],
  ["lime", 0, true], ["lime", 1, true], ["lime", 2], ["privet", 0],
  ["maple", 0, true], ["maple", 1, true], ["maple", 2], ["sprig", 0],
  ["birch", 0, true], ["birch", 1, true], ["birch", 2], ["sprig2", 0],
];
export const ATLAS_CELLS = Object.freeze(ATLAS.map(([kind, , spray]) => kind + (spray ? ":spray" : "")));
const smax = (a, b, k) => { const h = Math.max(k - Math.abs(a - b), 0) / k; return Math.max(a, b) + h * h * k * 0.25; };
const tooth = (x) => { const f = x - Math.floor(x); return f < 0.7 ? f / 0.7 : (1 - f) / 0.3; };

// one leaf's outline: the signed distance-like value d(u, v) (negative inside) in cell units
function outline(k, vr) {
  const s = 1 + (vr - 1) * 0.04;
  if (k.form === "palm") {
    const lobes = k.lobes.flatMap(([a, l, w, p], i) => (a === 0 ? [[0, l, w, p, i]] : [[a, l, w, p, i], [-a, l, w, p, i]]));
    const jit = lobes.map((_, i) => 1 + 0.06 * Math.sin(vr * 7.1 + i * 2.3));
    return (u, v) => {
      const x = u - 0.5; const y = v - k.J; const rho = Math.hypot(x, y);
      const th = Math.atan2(x, y);
      let R = k.body * (0.85 + 0.15 * Math.cos(th));
      for (let i = 0; i < lobes.length; i++) {
        const [a, l, w, p] = lobes[i];
        const d = Math.abs(th - a) / w;
        if (d >= 1) { continue; }
        R = smax(R, l * jit[i] * s * (1 - Math.pow(d, p)), 0.06);
      }
      R *= 1 + k.teeth[1] * (tooth((th / Math.PI) * k.teeth[0] * 2) - 0.45) * smooth(0.12, 0.3, rho);
      return rho - R;
    };
  }
  if (k.form === "heart") {
    const asym = 1 + k.asym * (vr % 2 ? 1 : -1);
    return (u, v) => {
      const x = u - 0.5; const y = v - k.J; const rho = Math.hypot(x, y);
      const th = Math.atan2(x, y);
      let R = k.len * s * Math.pow((1 + Math.cos(th)) / 2, k.power) * (1 + k.tip[0] * Math.exp(-((th / k.tip[1]) ** 2)));
      if (th < 0) { R *= asym; }
      if (k.base) { R *= smooth(k.base + 0.25, k.base - 0.35, Math.abs(th)); }
      R *= 1 + k.teeth[1] * (tooth((th / Math.PI) * k.teeth[0] * 2) - 0.45);
      if (k.teeth2) { R *= 1 + k.teeth2[1] * (tooth((th / Math.PI) * k.teeth2[0] * 2) - 0.45); }
      return rho - R;
    };
  }
  if (k.form === "profile") {
    return (u, v) => {
      const y = (v - k.v0) / (k.v1 - k.v0);
      const bend = 0.04 * Math.sin(y * Math.PI) * (vr % 2 ? 1 : -1);
      const w = y <= 0 || y >= 1 ? 0 : k.w * s * Math.pow(Math.sin(Math.PI * Math.pow(y, k.bulge || 0.9)), k.power);
      return Math.abs(u - 0.5 - bend) - w + (y < 0 ? -y * 0.5 : 0);
    };
  }
  // a sprig: small leaves in pairs along a short twig
  const r = rng(91 + vr * 17);
  const parts = [];
  for (let i = 0; i < k.n; i++) {
    const t = 0.12 + (i / k.n) * 0.78; const side = i % 2 ? 1 : -1;
    const ang = side * (0.7 + r() * 0.5) * (1 - t * 0.4); const L = 0.17 + r() * 0.07 - t * 0.04;
    parts.push([0.5 + side * 0.01 + Math.sin(t * 3) * 0.03, t, Math.sin(ang), Math.cos(ang), L, 0.33 + r() * 0.1]);
  }
  parts.push([0.5 + Math.sin(0.95 * 3) * 0.03, 0.9, 0, 1, 0.1, 0.4]);
  return (u, v) => {
    let best = Math.abs(u - 0.5 - Math.sin(v * 3) * 0.03) - 0.006 + (v > 0.92 ? 1 : 0);
    for (const [x0, y0, sx, sy, L, w] of parts) {
      const dx = u - x0; const dy = v - y0;
      const a = dx * sx + dy * sy; const b = -dx * sy + dy * sx;
      const t = a / L;
      const half = t <= 0 || t >= 1 ? 0 : L * w * Math.sin(Math.PI * Math.pow(t, 0.85));
      best = Math.min(best, Math.abs(b) - half + (t < 0 ? -t * L : t > 1 ? (t - 1) * L : 0));
    }
    return best;
  };
}
// a leaf's veins: segments [u0, v0, u1, v1, width]
function veins(k, vr, r) {
  const out = [];
  const line = (x0, y0, x1, y1, w) => out.push([x0, y0, x1, y1, w]);
  if (k.form === "palm") {
    line(0.5, 0, 0.5, k.J, k.veinW * 1.3);
    for (const [a, l] of k.lobes.flatMap(([a, l]) => (a === 0 ? [[0, l]] : [[a, l], [-a, l]]))) {
      const ex = 0.5 + Math.sin(a) * l * 0.92; const ey = k.J + Math.cos(a) * l * 0.92;
      line(0.5, k.J, ex, ey, k.veinW);
      const n = Math.round(l / 0.085);
      for (let i = 1; i < n; i++) {
        const t = i / n; const px = 0.5 + (ex - 0.5) * t; const py = k.J + (ey - k.J) * t;
        for (const side of [-1, 1]) {
          const b = a + side * (0.85 + r() * 0.25); const len = l * (0.16 + 0.1 * (1 - t));
          line(px, py, px + Math.sin(b) * len, py + Math.cos(b) * len, k.veinW * 0.45);
        }
      }
    }
  } else if (k.form === "heart" || k.form === "profile") {
    const v0 = k.form === "heart" ? k.J : k.v0; const v1 = k.form === "heart" ? Math.min(0.97, k.J + k.len * (1 + k.tip[0]) * 0.95) : k.v1 - 0.02;
    line(0.5, 0, 0.5, v1, k.veinW * 1.3);
    const n = k.form === "heart" ? 7 : 8;
    for (let i = 0; i < n; i++) {
      const t = 0.1 + (i / n) * 0.8; const y = v0 + (v1 - v0) * t;
      for (const side of [-1, 1]) {
        const off = (side > 0 ? 0 : 0.03) + (r() - 0.5) * 0.02;
        const len = (0.2 + 0.18 * Math.sin(Math.PI * Math.min(1, t * 1.1))) * (k.form === "profile" ? 0.8 : 1);
        const a = side * (0.95 - 0.25 * t);
        const mx = 0.5 + Math.sin(a) * len * 0.55; const my = y + off + Math.cos(a) * len * 0.55;
        line(0.5, y + off, mx, my, k.veinW * 0.6);
        line(mx, my, 0.5 + Math.sin(a * 1.25) * len, my + Math.cos(a * 1.25) * len * 0.5, k.veinW * 0.45);
      }
    }
    if (k.form === "heart" && !k.base) { for (const side of [-1, 1]) { line(0.5, k.J, 0.5 + side * 0.25, k.J + 0.08, k.veinW * 0.6); } }
  } else {
    line(0.5, 0, 0.5, 0.92, k.veinW * 1.5);
  }
  return out;
}

export const LEAF_ATLAS_SIZE = 512;
// one leaf drawn into its own S x S square (petiole at the foot, tip at the top): alpha, colour,
// height (for the normal map) and translucency
export function drawLeaf(kind, vr, S, seed, cell) {
  const alpha = new Float32Array(S * S); const col = new Float32Array(S * S * 3);
  const height = new Float32Array(S * S); const trans = new Float32Array(S * S);
  const vein = new Float32Array(S * S);
  const N = S; const ox = 0; const oy = 0;
  {
    const k = LEAF_KINDS[kind];
    const r = rng(seed * 977 + cell * 31);
    const d = outline(k, vr);
    const mot = tileFbm(seed + cell * 13, 6, 6, 3); const fine = tileNoise(seed + cell * 7, 48, 48);
    // veins, stamped as soft discs along each segment
    vein.fill(0);
    for (const [x0, y0, x1, y1, w] of veins(k, vr, r)) {
      const len = Math.hypot(x1 - x0, y1 - y0) * S; const steps = Math.max(1, Math.ceil(len));
      const rad = Math.max(0.6, (w * S) / 2);
      for (let i = 0; i <= steps; i++) {
        const t = i / steps; const cx = (x0 + (x1 - x0) * t) * S; const cy = (y0 + (y1 - y0) * t) * S;
        const rr = rad * (1 - 0.5 * t);
        for (let py = Math.floor(cy - rr - 1); py <= Math.ceil(cy + rr + 1); py++) {
          if (py < 0 || py >= S) { continue; }
          for (let px = Math.floor(cx - rr - 1); px <= Math.ceil(cx + rr + 1); px++) {
            if (px < 0 || px >= S) { continue; }
            const v = clamp(rr + 0.5 - Math.hypot(px + 0.5 - cx, py + 0.5 - cy), 0, 1);
            if (v > vein[py * S + px]) { vein[py * S + px] = v; }
          }
        }
      }
    }
    // a few damaged spots on the third variant
    const spots = [];
    if (vr === 2) { for (let i = 0; i < 4; i++) { spots.push([0.3 + r() * 0.4, 0.35 + r() * 0.45, 0.012 + r() * 0.025, r() < 0.35]); } }
    const base = hex(k.col); const vc = hex(k.vein);
    const tone = [1 + (r() - 0.5) * 0.1, 1 + (r() - 0.5) * 0.08, 1 + (r() - 0.5) * 0.12];
    let cov = 0;
    for (let py = 0; py < S; py++) {
      for (let px = 0; px < S; px++) {
        const u = (px + 0.5) / S; const v = (py + 0.5) / S;
        let dd = d(u, v);
        // the petiole: a stalk from the cell's foot to the blade
        const stalk = Math.abs(u - 0.5) - 0.007 * (1 + (0.2 - v) * 2);
        if (v < (k.J || k.v0 || 0.1) + 0.02) { dd = Math.min(dd, stalk); }
        let a = clamp(0.5 - dd * S, 0, 1);
        let hole = 0; let brown = 0;
        for (const [sx, sy, sr, isHole] of spots) {
          const q = Math.hypot(u - sx, v - sy);
          if (isHole) { hole = Math.max(hole, clamp((sr - q) * S + 0.5, 0, 1)); } else { brown = Math.max(brown, smooth(sr * 1.6, sr * 0.6, q)); }
        }
        a *= 1 - hole;
        const i = (oy + py) * N + ox + px;
        alpha[i] = a; cov += a >= 0.5 ? 1 : 0;
        const vv = vein[py * S + px];
        const m = mot(u, v); const f = fine(u, v);
        const edge = smooth(0, 0.05, -dd);
        let cr = base[0] * tone[0] * (1 + k.mottle * m * 1.6 + 0.05 * f) * (0.82 + 0.18 * edge);
        let cg = base[1] * tone[1] * (1 + k.mottle * m * 1.4 + 0.05 * f) * (0.86 + 0.14 * edge);
        let cb = base[2] * tone[2] * (1 + k.mottle * m * 1.2) * (0.85 + 0.15 * edge);
        cr = mix(cr, vc[0], vv * 0.75); cg = mix(cg, vc[1], vv * 0.75); cb = mix(cb, vc[2], vv * 0.75);
        // late summer: a scorched rim and brown spots on some
        const rim = vr === 1 ? smooth(0.018, 0, -dd) * 0.6 : 0;
        const br = Math.max(rim, brown);
        cr = mix(cr, 0.42, br); cg = mix(cg, 0.31, br); cb = mix(cb, 0.14, br);
        col[i * 3] = cr; col[i * 3 + 1] = cg; col[i * 3 + 2] = cb;
        height[i] = -0.9 * vv + 0.03 * f + 0.22 * m + 0.4 * smooth(0, 0.06, -dd);
        trans[i] = (1 - 0.65 * vv) * (1 - 0.6 * br);
      }
    }
    if (cov < 0) { return null; }
  }
  return { S, alpha, col, height, trans };
}
// bilinear read of a leaf square at (u, v) in 0..1
function sample(arr, S, u, v, ch = 1, c = 0) {
  const x = u * S - 0.5; const y = v * S - 0.5;
  const x0 = clamp(Math.floor(x), 0, S - 1); const y0 = clamp(Math.floor(y), 0, S - 1);
  const x1 = Math.min(S - 1, x0 + 1); const y1 = Math.min(S - 1, y0 + 1);
  const fx = clamp(x - x0, 0, 1); const fy = clamp(y - y0, 0, 1);
  const a = arr[(y0 * S + x0) * ch + c]; const b = arr[(y0 * S + x1) * ch + c];
  const p = arr[(y1 * S + x0) * ch + c]; const q = arr[(y1 * S + x1) * ch + c];
  return mix(mix(a, b, fx), mix(p, q, fx), fy);
}

export function leafAtlas(seed = 1) {
  const N = LEAF_ATLAS_SIZE; const C = 4; const S = N / C;
  const col = new Float32Array(N * N * 3); const alpha = new Float32Array(N * N);
  const height = new Float32Array(N * N); const trans = new Float32Array(N * N);
  const coverage = new Float64Array(C * C);
  ATLAS.forEach(([kind, vr, spray], cell) => {
    const ox = (cell % C) * S; const oy = Math.floor(cell / C) * S;
    const leaf = drawLeaf(kind, vr, S, seed, cell);
    let cov = 0;
    if (!spray) {
      for (let y = 0; y < S; y++) {
        for (let x = 0; x < S; x++) {
          const j = y * S + x; const i = (oy + y) * N + ox + x;
          alpha[i] = leaf.alpha[j]; height[i] = leaf.height[j]; trans[i] = leaf.trans[j];
          col[i * 3] = leaf.col[j * 3]; col[i * 3 + 1] = leaf.col[j * 3 + 1]; col[i * 3 + 2] = leaf.col[j * 3 + 2];
          if (leaf.alpha[j] >= 0.5) { cov++; }
        }
      }
      coverage[cell] = cov / (S * S);
      return;
    }
    // a spray: a shoot rising from the cell's foot, the leaves set alternately along it and one at
    // its tip; leaves overlap (light through two leaves is dimmer), the lower ones a little darker
    const [n, L, swing] = SPRAY[kind];
    const r = rng(seed * 131 + cell * 7);
    const bend = (r() - 0.5) * 0.16; const top = 0.62 + r() * 0.1;
    const shoot = (t) => [0.5 + bend * t * t, 0.01 + t * top];
    const hang = kind === "birch";
    const leaves = [];
    for (let i = 0; i < n; i++) {
      const last = i === n - 1;
      const t = last ? 1 : 0.12 + (i / Math.max(1, n - 1)) * 0.82;
      const side = i % 2 ? 1 : -1;
      const ang = last ? bend * 1.5 + (r() - 0.5) * 0.25 : side * swing * (hang ? 1.1 + 0.7 * r() : 0.5 + 0.5 * r()) * (1 - 0.25 * t);
      const [bx, by] = shoot(t);
      leaves.push({ bx, by, sa: Math.sin(ang), ca: Math.cos(ang), s: L * (0.78 + 0.32 * r()) * (last ? 1.08 : 1), tone: 0.84 + 0.26 * r(), t });
    }
    // draw order: lower leaves first; the tip leaf over its neighbours
    const order = leaves.slice().sort((a, b) => a.t - b.t + (r() - 0.5) * 0.3);
    const bark = hex(0x5d5136);
    for (let y = 0; y < S; y++) {
      for (let x = 0; x < S; x++) {
        const u = (x + 0.5) / S; const v = (y + 0.5) / S;
        let aA = 0; let cr = 0; let cg = 0; let cb = 0; let hh = 0; let tt = 0; let layers = 0;
        for (let li = order.length - 1; li >= 0 && aA < 0.995; li--) {
          const f = order[li];
          const dx = u - f.bx; const dy = v - f.by;
          const lu = 0.5 + (dx * f.ca - dy * f.sa) / f.s; const lv = (dx * f.sa + dy * f.ca) / f.s;
          if (lu <= 0 || lu >= 1 || lv <= 0 || lv >= 1) { continue; }
          const a = sample(leaf.alpha, S, lu, lv);
          if (a <= 0.002) { continue; }
          const w = (1 - aA) * a; const k = f.tone * (0.9 + 0.1 * f.t);
          cr += w * sample(leaf.col, S, lu, lv, 3, 0) * k; cg += w * sample(leaf.col, S, lu, lv, 3, 1) * k; cb += w * sample(leaf.col, S, lu, lv, 3, 2) * k;
          hh += w * (sample(leaf.height, S, lu, lv) + 0.3 * layers); tt += w * sample(leaf.trans, S, lu, lv) * Math.pow(0.35, layers);
          aA += w; layers++;
        }
        // the shoot under the leaves
        if (aA < 0.995 && v < top + 0.02) {
          const t = clamp((v - 0.01) / top, 0, 1); const [sx] = shoot(t);
          const a = clamp(0.5 - (Math.abs(u - sx) - 0.006 * (1.4 - t)) * S, 0, 1);
          const w = (1 - aA) * a;
          cr += w * bark[0]; cg += w * bark[1]; cb += w * bark[2]; hh += w * 0.2; tt += w * 0.05; aA += w;
        }
        const i = (oy + y) * N + ox + x;
        alpha[i] = aA; height[i] = aA > 0 ? hh / aA : 0; trans[i] = aA > 0 ? tt / aA : 0;
        if (aA > 0) { col[i * 3] = cr / aA; col[i * 3 + 1] = cg / aA; col[i * 3 + 2] = cb / aA; }
        if (aA >= 0.5) { cov++; }
      }
    }
    coverage[cell] = cov / (S * S);
  });
  // the empty texels take their opaque neighbours' colour (eight passes of spreading)
  const known = new Uint8Array(N * N); for (let i = 0; i < N * N; i++) { known[i] = alpha[i] > 0.02 ? 1 : 0; }
  for (let pass = 0; pass < 8; pass++) {
    const add = [];
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const i = y * N + x; if (known[i]) { continue; }
        let r = 0; let g = 0; let b = 0; let n = 0;
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const xx = x + dx; const yy = y + dy;
          if (xx < 0 || yy < 0 || xx >= N || yy >= N) { continue; }
          const j = yy * N + xx; if (!known[j]) { continue; }
          r += col[j * 3]; g += col[j * 3 + 1]; b += col[j * 3 + 2]; n++;
        }
        if (n) { add.push(i, r / n, g / n, b / n); }
      }
    }
    for (let q = 0; q < add.length; q += 4) { const i = add[q]; col[i * 3] = add[q + 1]; col[i * 3 + 1] = add[q + 2]; col[i * 3 + 2] = add[q + 3]; known[i] = 1; }
  }
  // the rest: the cell's mean leaf colour
  for (let i = 0; i < N * N; i++) { if (!known[i]) { col[i * 3] = 0.28; col[i * 3 + 1] = 0.36; col[i * 3 + 2] = 0.16; } }
  // colour mips; alpha rescaled per cell so as many texels stay above the cut as at full size
  const levels = [];
  let w = N; let c = col; let a = alpha;
  for (;;) {
    const data = new Uint8Array(w * w * 4);
    for (let i = 0; i < w * w; i++) {
      data[i * 4] = Math.round(clamp(c[i * 3], 0, 1) * 255); data[i * 4 + 1] = Math.round(clamp(c[i * 3 + 1], 0, 1) * 255);
      data[i * 4 + 2] = Math.round(clamp(c[i * 3 + 2], 0, 1) * 255); data[i * 4 + 3] = Math.round(clamp(a[i], 0, 1) * 255);
    }
    levels.push({ data, width: w, height: w });
    if (w === 1) { break; }
    const h = w / 2; const nc = new Float32Array(h * h * 3); const na = new Float32Array(h * h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < h; x++) {
        const o = y * h + x; let s = 0;
        for (const [dx, dy] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
          const j = (y * 2 + dy) * w + x * 2 + dx;
          nc[o * 3] += c[j * 3] / 4; nc[o * 3 + 1] += c[j * 3 + 1] / 4; nc[o * 3 + 2] += c[j * 3 + 2] / 4; s += a[j];
        }
        na[o] = s / 4;
      }
    }
    // coverage: per cell, the scale that keeps the share of texels at or above 0.5
    const cs = h / C;
    if (cs >= 1) {
      for (let cell = 0; cell < C * C; cell++) {
        const ox = (cell % C) * cs; const oy = Math.floor(cell / C) * cs;
        const target = coverage[cell] * cs * cs;
        let lo = 0.5; let hi = 4;
        for (let it = 0; it < 14; it++) {
          const m = (lo + hi) / 2; let n = 0;
          for (let y = 0; y < cs; y++) { for (let x = 0; x < cs; x++) { if (na[(oy + y) * h + ox + x] * m >= 0.5) { n++; } } }
          if (n < target) { lo = m; } else { hi = m; }
        }
        const m = (lo + hi) / 2;
        for (let y = 0; y < cs; y++) { for (let x = 0; x < cs; x++) { const o = (oy + y) * h + ox + x; na[o] = Math.min(1, na[o] * m); } }
      }
    }
    w = h; c = nc; a = na;
  }
  const nrm = normalMap(height, N, N, (2.2 * N) / 1024);
  for (let i = 0; i < N * N; i++) { nrm[i * 4 + 3] = Math.round(clamp(trans[i], 0, 1) * 255); }
  return { size: N, cells: C, levels, normal: nrm, coverage: Array.from(coverage) };
}

/* Bark ---------------------------------------------------------------------------------------- */
export const BARK_SIZE = 256;
export function barkTexture(kind, seed = 1) {
  const N = BARK_SIZE;
  const col = new Uint8Array(N * N * 4); const h = new Float32Array(N * N);
  const put = (i, r, g, b) => { col[i * 4] = Math.round(clamp(r, 0, 1) * 255); col[i * 4 + 1] = Math.round(clamp(g, 0, 1) * 255); col[i * 4 + 2] = Math.round(clamp(b, 0, 1) * 255); col[i * 4 + 3] = 255; };
  let strength = 3;
  if (kind === "plane") {
    // camouflage: the old grey-olive bark flakes off in jigsaw patches, baring cream and pale
    // yellow-green; each patch an iso-band of warped noise (organic edges, no cracks between them),
    // older bark a little raised, its flaking edge catching a thin shadow
    const warp = tileFbm(seed, 4, 3, 4); const big = tileFbm(seed + 2, 5, 4, 4); const mid = tileFbm(seed + 5, 10, 8, 3);
    const fine = tileFbm(seed + 9, 40, 32, 3); const grain = tileFbm(seed + 13, 6, 40, 2);
    const PAL = [0x7f735f, 0x978b70, 0xb3a586, 0xd2c8a8, 0xc6bf8e].map(hex); // oldest to freshest
    const TH = [-0.2, -0.04, 0.1, 0.24];
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const u = x / N; const v = y / N;
        const wx = u + 0.07 * warp(u, v); const wy = v + 0.07 * warp(v + 0.37, u + 0.11);
        const t = big(wx, wy) * 0.7 + mid(wx, wy) * 0.3;
        let lv = 0; while (lv < TH.length && t > TH[lv]) { lv++; }
        // distance to the nearest band edge: the flaking rim
        let edge = 9; for (const th of TH) { edge = Math.min(edge, Math.abs(t - th)); }
        const p = PAL[lv];
        const f = fine(u, v); const g = grain(u, v);
        const rim = 1 - smooth(0, 0.018, edge);
        const k = (0.9 + 0.16 * f + 0.06 * g) * (1 - 0.18 * rim);
        put(y * N + x, p[0] * k, p[1] * k, p[2] * k);
        h[y * N + x] = (TH.length - lv) * 0.22 - 0.35 * rim + 0.18 * f + 0.08 * g;
      }
    }
    strength = 2.4;
  } else if (kind === "lime" || kind === "maple") {
    // interlaced vertical ridges, broken here and there; lichen in patches
    const lime = kind === "lime";
    const meander = tileFbm(seed, 3, 1, 4); const brk = tileFbm(seed + 5, 10, 3, 3);
    const fine = tileFbm(seed + 7, 40, 24, 3); const lichen = tileFbm(seed + 13, 5, 4, 4);
    const freq = lime ? 11 : 17;
    const dark = hex(lime ? 0x3a332c : 0x403d38); const top = hex(lime ? 0x8a8174 : 0x77736b); const li = hex(0x9aa184);
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const u = x / N; const v = y / N;
        const w = u * freq + (lime ? 2.4 : 1.6) * meander(u, v);
        let ridge = 1 - Math.abs(2 * (w - Math.floor(w)) - 1);
        ridge = Math.pow(ridge, lime ? 0.55 : 0.8);
        const b = brk(u, v); ridge *= 1 - 0.8 * smooth(0.25, 0.45, b) * (1 - ridge);
        const f = fine(u, v);
        const hh = ridge * (0.75 + 0.25 * f);
        const t = smooth(0.15, 0.85, hh);
        let r = mix(dark[0], top[0], t); let g = mix(dark[1], top[1], t); let bb = mix(dark[2], top[2], t);
        const l = smooth(0.32, 0.55, lichen(u, v)) * t * (lime ? 0.55 : 0.35);
        r = mix(r, li[0], l); g = mix(g, li[1], l); bb = mix(bb, li[2], l);
        const k = 0.92 + 0.16 * f;
        put(y * N + x, r * k, g * k, bb * k);
        h[y * N + x] = hh + 0.15 * f;
      }
    }
    strength = lime ? 4.5 : 3;
  } else {
    // birch: chalk white, dark lenticels across, a few black scars and grey bands
    const shade = tileFbm(seed, 4, 8, 4); const fine = tileFbm(seed + 3, 32, 48, 2); const scar = tileFbm(seed + 7, 3, 6, 4);
    const L = lattice(seed + 11);
    const CX = 5; const CY = 36;
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const u = x / N; const v = y / N;
        const s = shade(u, v); const f = fine(u, v);
        let r = 0.9 + 0.05 * s; let g = 0.885 + 0.05 * s; let b = 0.85 + 0.06 * s;
        // grey-pink bands where the papery bark peels
        const band = smooth(0.2, 0.5, Math.sin(v * TAU * 7 + 3 * s) * 0.5 + 0.5) * 0.08;
        r -= band * 0.4; g -= band * 0.6; b -= band * 0.5;
        // lenticels: short dark dashes across the stem
        let len = 0;
        const gx = u * CX; const gy = v * CY; const ix = Math.floor(gx); const iy = Math.floor(gy);
        for (let j = -1; j <= 1; j++) {
          for (let i = -1; i <= 1; i++) {
            const cx = (((ix + i) % CX) + CX) % CX; const cy = (((iy + j) % CY) + CY) % CY;
            if (L(cx, cy, 5) < -0.25) { continue; }
            const fx = ix + i + 0.5 + 0.4 * L(cx, cy, 1); const fy = iy + j + 0.5 + 0.3 * L(cx, cy, 2);
            const wl = 0.25 + 0.35 * (L(cx, cy, 3) * 0.5 + 0.5); const hl = 0.12 + 0.12 * (L(cx, cy, 4) * 0.5 + 0.5);
            const q = Math.hypot((gx - fx) / wl, (gy - fy) / hl);
            len = Math.max(len, smooth(1.1, 0.7, q));
          }
        }
        const sc = smooth(0.42, 0.52, scar(u, v));
        const dk = Math.max(len * 0.85, sc * 0.9);
        r = mix(r, 0.2, dk); g = mix(g, 0.19, dk); b = mix(b, 0.18, dk);
        const k = 0.96 + 0.08 * f;
        put(y * N + x, r * k, g * k, b * k);
        h[y * N + x] = -0.6 * len - 0.5 * sc + 0.12 * f + 0.1 * s;
      }
    }
    strength = 2.2;
  }
  return { size: N, color: col, normal: normalMap(h, N, N, (strength * N) / 512) };
}
