/* Roads that leave a place's square and climb into the surrounding pack.
   Coordinates are pack metres: x east, y up, z south. */
import * as THREE from "./three.js";
import { STEP, steep } from "./real-solid.js";

const CELL = 12;
const COLLAR = 16;
const BLEND_OUT = 3.6;
const KERB_H = 0.09;
const KERB_W = 0.22;
const WALL_THICK = 0.42;
const PARAPET_H = 1.04;
const PLINTH_H = 0.38;
const MASK_CLEAR_H = 7.2;

const smooth = (a, b, x) => {
  const t = Math.max(0, Math.min(1, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const clamp = (x, lo, hi) => (x < lo ? lo : x > hi ? hi : x);

function hash2(x, y, seed) {
  let h = (Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(seed, 1442695041)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
const mod = (a, p) => ((a % p) + p) % p;
function pnoise(u, v, p, seed) {
  const x = u * p, y = v * p;
  const xi = Math.floor(x), yi = Math.floor(y);
  const fx = x - xi, fy = y - yi;
  const x0 = mod(xi, p), y0 = mod(yi, p);
  const x1 = (x0 + 1) % p, y1 = (y0 + 1) % p;
  const sx = fx * fx * (3 - 2 * fx), sy = fy * fy * (3 - 2 * fy);
  const a = hash2(x0, y0, seed), b = hash2(x1, y0, seed);
  const c = hash2(x0, y1, seed), d = hash2(x1, y1, seed);
  return a + (b - a) * sx + (c - a) * sy + (a - b - c + d) * sx * sy;
}
function fbm(u, v, p, seed, oct = 3) {
  let sum = 0, amp = 0.5, norm = 0, freq = p;
  for (let o = 0; o < oct; o++) {
    sum += amp * pnoise(u, v, freq, seed + o * 97);
    norm += amp; amp *= 0.5; freq *= 2;
  }
  return sum / norm;
}

// Tileable procedural albedo + normal DataTextures so no image files are added.
function makeSurfaceTextures(size, strength, pixelFn) {
  const alb = new Uint8Array(size * size * 4);
  const nrm = new Uint8Array(size * size * 4);
  const hgt = new Float32Array(size * size);
  for (let y = 0; y < size; y++) {
    const v = (y + 0.5) / size;
    for (let x = 0; x < size; x++) {
      const u = (x + 0.5) / size;
      const [r, g, b, h] = pixelFn(u, v);
      const i = (y * size + x) * 4;
      alb[i] = clamp(Math.round(r * 255), 0, 255);
      alb[i + 1] = clamp(Math.round(g * 255), 0, 255);
      alb[i + 2] = clamp(Math.round(b * 255), 0, 255);
      alb[i + 3] = 255;
      hgt[y * size + x] = h;
    }
  }
  for (let y = 0; y < size; y++) {
    const ym = ((y - 1 + size) % size) * size, yp = ((y + 1) % size) * size, yc = y * size;
    for (let x = 0; x < size; x++) {
      const xm = (x - 1 + size) % size, xp = (x + 1) % size;
      const dx = (hgt[yc + xm] - hgt[yc + xp]) * strength;
      const dy = (hgt[ym + x] - hgt[yp + x]) * strength;
      const len = Math.hypot(dx, dy, 1);
      const i = (yc + x) * 4;
      nrm[i] = Math.round((dx / len * 0.5 + 0.5) * 255);
      nrm[i + 1] = Math.round((dy / len * 0.5 + 0.5) * 255);
      nrm[i + 2] = Math.round((1 / len * 0.5 + 0.5) * 255);
      nrm[i + 3] = 255;
    }
  }
  const prep = (arr, srgb) => {
    const t = new THREE.DataTexture(arr, size, size, THREE.RGBAFormat, THREE.UnsignedByteType);
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    t.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace;
    t.generateMipmaps = true;
    t.minFilter = THREE.LinearMipmapLinearFilter;
    t.magFilter = THREE.LinearFilter;
    t.anisotropy = 8;
    t.needsUpdate = true;
    return t;
  };
  return { map: prep(alb, true), normalMap: prep(nrm, false) };
}

let sharedSurfaces = null;
function streetSurfaces() {
  if (sharedSurfaces) { return sharedSurfaces; }
  // Worn French urban asphalt with fine mineral aggregate and subtle patching.
  const asphalt = makeSurfaceTextures(128, 1.9, (u, v) => {
    const grit = pnoise(u, v, 128, 11) * 0.6 + pnoise(u, v, 64, 17) * 0.4;
    const macro = fbm(u, v, 4, 23, 3);
    const stone = smooth(0.70, 0.86, grit);
    const ridge = Math.abs(fbm(u, v, 8, 31, 2) - 0.5);
    const seam = (1 - smooth(0, 0.006, ridge)) * smooth(0.62, 0.75, fbm(u, v, 3, 37, 2));
    const l = 0.205 + 0.05 * (macro - 0.5) + 0.09 * stone - 0.05 * seam;
    return [l * 1.02, l, l * 0.99, 0.5 + 0.28 * stone - 0.35 * seam];
  });
  // Running-bond granite setts for old-town streets and the hilltop parvis.
  const setts = makeSurfaceTextures(128, 2.8, (u, v) => {
    const cols = 10, rows = 14;
    const row = Math.floor(v * rows), fy = v * rows - row;
    const x = u * cols + (row % 2) * 0.5;
    const col = Math.floor(x), fx = x - col;
    const cId = mod(col, cols), rId = mod(row, rows);
    const tone = hash2(cId, rId, 53), warm = hash2(cId, rId, 61);
    const edge = Math.min(fx, 1 - fx, fy * 0.75, (1 - fy) * 0.75);
    const joint = 1 - smooth(0.04, 0.13, edge);
    const crown = smooth(0.05, 0.26, edge);
    const grain = pnoise(u, v, 96, 67);
    const base = 0.36 + 0.10 * (tone - 0.5) + 0.045 * (grain - 0.5);
    const r = base * (1.06 + 0.06 * (warm - 0.5));
    const g = base * (0.99 + 0.03 * (warm - 0.5));
    const b = base * (0.92 - 0.04 * (warm - 0.5));
    const m = 0.18 + 0.04 * grain;
    return [
      r * (1 - joint) + m * joint,
      g * (1 - joint) + m * 0.96 * joint,
      b * (1 - joint) + m * 0.92 * joint,
      (1 - joint) * (0.55 + 0.35 * crown + 0.08 * grain) + joint * 0.12,
    ];
  });
  // Dressed stone sidewalk slabs and kerbstones calibrated to the square's paving.
  const paving = makeSurfaceTextures(128, 2.0, (u, v) => {
    const cols = 4, rows = 6;
    const row = Math.floor(v * rows), fy = v * rows - row;
    const x = u * cols + (row % 2) * 0.25;
    const col = Math.floor(x), fx = x - col;
    const id = hash2(mod(col, cols), mod(row, rows), 79);
    const edge = Math.min(fx * 0.5, (1 - fx) * 0.5, fy * 0.35, (1 - fy) * 0.35);
    const joint = 1 - smooth(0.007, 0.022, edge);
    const n = fbm(u, v, 16, 83, 3);
    const l = (0.45 + 0.055 * (id - 0.5) + 0.045 * (n - 0.5)) * (1 - 0.28 * joint);
    return [l * 1.04, l * 0.99, l * 0.92, (1 - joint) * (0.72 + 0.1 * n) + 0.15];
  });
  // Weathered coursed warm limestone masonry for retaining walls and bridge parapets.
  const masonry = makeSurfaceTextures(128, 2.6, (u, v) => {
    const rows = 9, row = Math.floor(v * rows), fy = v * rows - row;
    const off = hash2(row, 1, 101) * 0.35;
    const cols = row % 2 ? 5 : 6;
    const x = mod(u - off, 1) * cols;
    const col = Math.floor(x), fx = x - col;
    const id = hash2(mod(col, cols), mod(row, rows), 107);
    const warm = hash2(mod(col, cols), mod(row, rows), 113);
    const edge = Math.min(fx / cols * 2.2, (1 - fx) / cols * 2.2, fy * 0.26, (1 - fy) * 0.26);
    const mortar = 1 - smooth(0.007, 0.022, edge);
    const rock = fbm(u, v, 20, 127, 3);
    const stain = fbm(u, v, 4, 139, 3);
    const base = 0.43 + 0.08 * (id - 0.5) + 0.065 * (rock - 0.5) - 0.06 * (stain - 0.5);
    const r = base * (1.07 + 0.04 * (warm - 0.5));
    const g = base * 0.99;
    const b = base * (0.87 - 0.04 * (warm - 0.5));
    const m = 0.35 + 0.05 * rock;
    return [
      r * (1 - mortar) + m * mortar,
      g * (1 - mortar) + m * 0.96 * mortar,
      b * (1 - mortar) + m * 0.89 * mortar,
      (1 - mortar) * (0.64 + 0.22 * smooth(0.008, 0.05, edge) + 0.12 * rock) + mortar * 0.24,
    ];
  });
  sharedSurfaces = { asphalt, setts, paving, masonry };
  return sharedSurfaces;
}

// Distance outside [left, top, right, bottom]; 0 inside or on the border.
function boxOutside(u, v, limits) {
  if (!limits) { return Infinity; }
  const [l, t, r, b] = limits;
  const dx = u < l ? l - u : u > r ? u - r : 0;
  const dz = v < t ? t - v : v > b ? v - b : 0;
  return Math.hypot(dx, dz);
}

// Clip a convex polygon against a half-plane f(p) >= 0.
function clipHalfPlane(poly, evalFn) {
  const out = [];
  const n = poly.length;
  if (!n) { return out; }
  let prev = poly[n - 1];
  let fPrev = evalFn(prev);
  for (let i = 0; i < n; i++) {
    const cur = poly[i];
    const fCur = evalFn(cur);
    if ((fPrev >= 0) !== (fCur >= 0)) {
      const k = fPrev / (fPrev - fCur);
      const hit = new Array(prev.length);
      for (let j = 0; j < prev.length; j++) { hit[j] = prev[j] + (cur[j] - prev[j]) * k; }
      out.push(hit);
    }
    if (fCur >= 0) { out.push(cur); }
    prev = cur;
    fPrev = fCur;
  }
  return out;
}

// Subtract a pack rectangle [left, top, right, bottom] from a triangle, so nothing
// overlaps the square's own ground inside the box.
export function subtractBox(a, b, c, limits) {
  if (!limits) { return [[a, b, c]]; }
  const [left, top, right, bottom] = limits;
  if (Math.max(a[0], b[0], c[0]) <= left || Math.min(a[0], b[0], c[0]) >= right ||
      Math.max(a[2], b[2], c[2]) <= top || Math.min(a[2], b[2], c[2]) >= bottom) {
    return [[a, b, c]];
  }
  if (Math.min(a[0], b[0], c[0]) >= left && Math.max(a[0], b[0], c[0]) <= right &&
      Math.min(a[2], b[2], c[2]) >= top && Math.max(a[2], b[2], c[2]) <= bottom) {
    return [];
  }
  const pieces = [];
  let rem = [a, b, c];
  const cuts = [
    [p => left - p[0], p => p[0] - left],
    [p => p[0] - right, p => right - p[0]],
    [p => top - p[2], p => p[2] - top],
    [p => p[2] - bottom, p => bottom - p[2]],
  ];
  for (const [outsideFn, insideFn] of cuts) {
    if (rem.length < 3) { break; }
    const out = clipHalfPlane(rem, outsideFn);
    if (out.length >= 3) {
      for (let i = 1; i + 1 < out.length; i++) { pieces.push([out[0], out[i], out[i + 1]]); }
    }
    rem = clipHalfPlane(rem, insideFn);
  }
  return pieces;
}

function buildWay(def, limits, boxFloor) {
  const src = def.rows;
  if (!Array.isArray(src) || src.length < 2) { return null; }
  const dx0 = src[1][0] - src[0][0], dz0 = src[1][2] - src[0][2];
  const len0 = Math.hypot(dx0, dz0) || 1;
  const tx0 = dx0 / len0, tz0 = dz0 / len0;

  const nodes = [];
  const nearBox = limits && boxOutside(src[0][0], src[0][2], limits) < 4;
  if (nearBox) {
    for (const back of [COLLAR, COLLAR * 0.75, COLLAR * 0.5, COLLAR * 0.25]) {
      const x = src[0][0] - tx0 * back, z = src[0][2] - tz0 * back;
      const y0 = boxFloor ? boxFloor(x, z) : null;
      const y = Number.isFinite(y0) ? y0 : src[0][1];
      nodes.push({ x, y, z, wL: src[0][3], wR: src[0][4], yL: y, yR: y, s: -back, collar: true });
    }
  }
  let acc = 0;
  for (let i = 0; i < src.length; i++) {
    const r = src[i];
    if (i > 0) { acc += Math.hypot(r[0] - src[i - 1][0], r[2] - src[i - 1][2]); }
    nodes.push({ x: r[0], y: r[1], z: r[2], wL: r[3], wR: r[4], yL: r[5], yR: r[6], s: acc, collar: false });
  }

  const n = nodes.length;
  for (let i = 0; i < n; i++) {
    const prev = nodes[Math.max(0, i - 1)], next = nodes[Math.min(n - 1, i + 1)];
    let tx = next.x - prev.x, tz = next.z - prev.z;
    const tl = Math.hypot(tx, tz) || 1;
    tx /= tl; tz /= tl;
    const nx = tz, nz = -tx;
    const p = nodes[i];
    p.tx = tx; p.tz = tz; p.nx = nx; p.nz = nz;
    p.cx = p.x + nx * 0.5 * (p.wL - p.wR);
    p.cz = p.z + nz * 0.5 * (p.wL - p.wR);
    p.cr = 0.5 * (p.wL + p.wR);
  }

  const end = def.end && def.end.r > 0 ? {
    x: def.end.x, y: def.end.y, z: def.end.z, r: def.end.r,
    gx: def.end.gx || 0, gz: def.end.gz || 0,
    entrance: def.end.entrance || null, facing: def.end.facing || null,
  } : null;

  const segs = [];
  for (let i = 0; i < n - 1; i++) {
    const a = nodes[i], b = nodes[i + 1];
    const dcx = b.cx - a.cx, dcz = b.cz - a.cz;
    const cl2 = dcx * dcx + dcz * dcz;
    const dx = b.x - a.x, dz = b.z - a.z;
    const len = Math.hypot(dx, dz) || 1e-6;
    const midS = 0.5 * (a.s + b.s);
    const isBridge = Boolean(def.bridge && midS >= def.bridge[0] - 2 && midS <= def.bridge[1] + 2);
    segs.push({
      a, b, dcx, dcz, invCl2: cl2 > 1e-9 ? 1 / cl2 : 0,
      tx: dx / len, tz: dz / len, nx: dz / len, nz: -dx / len, len,
      capStart: i === 0, capEnd: i === n - 2 && !end,
      collar: a.collar && b.collar,
      isBridge,
    });
  }

  let x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
  for (const p of nodes) {
    const pad = Math.max(p.wL, p.wR) + 3;
    x0 = Math.min(x0, p.x - pad); x1 = Math.max(x1, p.x + pad);
    z0 = Math.min(z0, p.z - pad); z1 = Math.max(z1, p.z + pad);
  }
  if (end) {
    const pad = end.r + 3;
    x0 = Math.min(x0, end.x - pad); x1 = Math.max(x1, end.x + pad);
    z0 = Math.min(z0, end.z - pad); z1 = Math.max(z1, end.z + pad);
  }

  return {
    id: def.id || "way", pedestrian: def.pedestrian, turning: def.turning,
    name: def.name || "",
    bridge: def.bridge || null,
    cobble: def.cobble || null,
    nodes, segs, end, length: acc,
    box: [x0, z0, x1, z1],
  };
}

export function createWays(defs, { limits = null, boxFloor = null, access = null } = {}) {
  if (!Array.isArray(defs) || !defs.length) { return null; }
  const ways = defs.map(d => buildWay(d, limits, boxFloor)).filter(Boolean);
  if (!ways.length) { return null; }

  let bx0 = Infinity, bz0 = Infinity, bx1 = -Infinity, bz1 = -Infinity;
  const allSegs = [];
  for (let w = 0; w < ways.length; w++) {
    const way = ways[w];
    bx0 = Math.min(bx0, way.box[0]); bz0 = Math.min(bz0, way.box[1]);
    bx1 = Math.max(bx1, way.box[2]); bz1 = Math.max(bz1, way.box[3]);
    for (const seg of way.segs) {
      seg.wayIndex = w;
      seg.index = allSegs.length;
      allSegs.push(seg);
    }
  }

  const gx0 = Math.floor(bx0 / CELL) * CELL - CELL;
  const gz0 = Math.floor(bz0 / CELL) * CELL - CELL;
  const gnx = Math.max(1, Math.ceil((bx1 + CELL - gx0) / CELL));
  const gnz = Math.max(1, Math.ceil((bz1 + CELL - gz0) / CELL));
  const counts = new Int32Array(gnx * gnz);

  function visitItemCells(minX, minZ, maxX, maxZ, fn) {
    const i0 = Math.max(0, Math.floor((minX - gx0) / CELL));
    const i1 = Math.min(gnx - 1, Math.floor((maxX - gx0) / CELL));
    const j0 = Math.max(0, Math.floor((minZ - gz0) / CELL));
    const j1 = Math.min(gnz - 1, Math.floor((maxZ - gz0) / CELL));
    for (let j = j0; j <= j1; j++) {
      for (let i = i0; i <= i1; i++) { fn(j * gnx + i); }
    }
  }

  for (const s of allSegs) {
    const r = Math.max(s.a.cr, s.b.cr) + 1;
    visitItemCells(
      Math.min(s.a.cx, s.b.cx) - r, Math.min(s.a.cz, s.b.cz) - r,
      Math.max(s.a.cx, s.b.cx) + r, Math.max(s.a.cz, s.b.cz) + r,
      k => { counts[k] += 1; },
    );
  }
  for (let w = 0; w < ways.length; w++) {
    const e = ways[w].end;
    if (!e) { continue; }
    visitItemCells(e.x - e.r - 1, e.z - e.r - 1, e.x + e.r + 1, e.z + e.r + 1, k => { counts[k] += 1; });
  }
  const head = new Int32Array(gnx * gnz + 1);
  for (let k = 0; k < counts.length; k++) { head[k + 1] = head[k] + counts[k]; }
  const entries = new Int32Array(head[counts.length]);
  const fill = head.slice(0, counts.length);
  for (const s of allSegs) {
    const r = Math.max(s.a.cr, s.b.cr) + 1;
    visitItemCells(
      Math.min(s.a.cx, s.b.cx) - r, Math.min(s.a.cz, s.b.cz) - r,
      Math.max(s.a.cx, s.b.cx) + r, Math.max(s.a.cz, s.b.cz) + r,
      k => { entries[fill[k]++] = s.index; },
    );
  }
  for (let w = 0; w < ways.length; w++) {
    const e = ways[w].end;
    if (!e) { continue; }
    visitItemCells(e.x - e.r - 1, e.z - e.r - 1, e.x + e.r + 1, e.z + e.r + 1,
      k => { entries[fill[k]++] = -1 - w; });
  }

  const seen = new Int32Array(allSegs.length + ways.length);
  let stamp = 1;
  const clampOut = { u: 0, v: 0, margin: -Infinity };

  function segClearance(s, u, v, rx, rz, outPoint) {
    const du = u - s.a.cx, dv = v - s.a.cz;
    let t = (du * s.dcx + dv * s.dcz) * s.invCl2;
    if (t < 0) { t = 0; } else if (t > 1) { t = 1; }
    const mu = s.a.cx + t * s.dcx, mv = s.a.cz + t * s.dcz;
    const r = s.a.cr + t * (s.b.cr - s.a.cr);
    const eu = u - mu, ev = v - mv;
    const d = Math.hypot(eu, ev);
    if (outPoint) { outPoint.u = mu; outPoint.v = mv; outPoint.r = r; outPoint.d = d; }
    if (rx === 0 && rz === 0) { return r - d; }
    if (rx === rz) { return r - d - rx; }
    const rLat = Math.abs(s.nx) * rx + Math.abs(s.nz) * rz;
    if ((s.capStart && t === 0) || (s.capEnd && t === 1)) {
      const rLon = Math.abs(s.tx) * rx + Math.abs(s.tz) * rz;
      const lat = Math.abs(eu * s.nx + ev * s.nz) + rLat;
      const lon = Math.abs(eu * s.tx + ev * s.tz) + rLon;
      return r - Math.hypot(lat, lon);
    }
    return r - d - rLat;
  }

  function endClearance(e, u, v, rx, rz, outPoint) {
    const eu = u - e.x, ev = v - e.z;
    const d = Math.hypot(eu, ev);
    if (outPoint) { outPoint.u = e.x; outPoint.v = e.z; outPoint.r = e.r; outPoint.d = d; }
    if (rx === rz) { return e.r - d - rx; }
    return e.r - Math.hypot(Math.abs(eu) + rx, Math.abs(ev) + rz);
  }

  function distance(u, v, rx = 0, rz = rx) {
    const pad = Math.max(rx, rz) + 4;
    const i0 = Math.max(0, Math.floor((u - pad - gx0) / CELL));
    const i1 = Math.min(gnx - 1, Math.floor((u + pad - gx0) / CELL));
    const j0 = Math.max(0, Math.floor((v - pad - gz0) / CELL));
    const j1 = Math.min(gnz - 1, Math.floor((v + pad - gz0) / CELL));
    if (i0 > i1 || j0 > j1) { return -Infinity; }
    stamp = (stamp + 1) | 0;
    if (stamp <= 0) { seen.fill(0); stamp = 1; }
    let best = -Infinity;
    for (let j = j0; j <= j1; j++) {
      for (let i = i0; i <= i1; i++) {
        const k = j * gnx + i;
        for (let p = head[k]; p < head[k + 1]; p++) {
          const id = entries[p];
          const tag = id >= 0 ? id : allSegs.length - 1 - id;
          if (seen[tag] === stamp) { continue; }
          seen[tag] = stamp;
          const m = id >= 0 ? segClearance(allSegs[id], u, v, rx, rz, null)
            : endClearance(ways[-1 - id].end, u, v, rx, rz, null);
          if (m > best) { best = m; }
        }
      }
    }
    return best;
  }

  const probe = { u: 0, v: 0, r: 0, d: 0 };
  function nearestInside(u, v, r = 0) {
    let best = -Infinity;
    let bu = ways[0].nodes[0].cx, bv = ways[0].nodes[0].cz;
    for (let i = 0; i < allSegs.length; i++) {
      const m = segClearance(allSegs[i], u, v, r, r, probe);
      if (m > best) {
        best = m;
        const allow = Math.max(0, probe.r - r);
        if (probe.d <= allow || probe.d < 1e-6) { bu = u; bv = v; }
        else {
          const k = allow / probe.d;
          bu = probe.u + (u - probe.u) * k;
          bv = probe.v + (v - probe.v) * k;
        }
      }
    }
    for (let i = 0; i < ways.length; i++) {
      const e = ways[i].end;
      if (!e) { continue; }
      const m = endClearance(e, u, v, r, r, probe);
      if (m > best) {
        best = m;
        const allow = Math.max(0, probe.r - r);
        if (probe.d <= allow || probe.d < 1e-6) { bu = u; bv = v; }
        else {
          const k = allow / probe.d;
          bu = probe.u + (u - probe.u) * k;
          bv = probe.v + (v - probe.v) * k;
        }
      }
    }
    clampOut.u = bu;
    clampOut.v = bv;
    clampOut.margin = best;
    return clampOut;
  }

  const sampleOut = { y: 0, margin: -Infinity, bridge: false };
  function sampleAt(u, v, minMargin = -8) {
    sampleOut.margin = -Infinity;
    sampleOut.bridge = false;
    const pad = Math.max(4, -minMargin + 2);
    const i0 = Math.max(0, Math.floor((u - pad - gx0) / CELL));
    const i1 = Math.min(gnx - 1, Math.floor((u + pad - gx0) / CELL));
    const j0 = Math.max(0, Math.floor((v - pad - gz0) / CELL));
    const j1 = Math.min(gnz - 1, Math.floor((v + pad - gz0) / CELL));
    if (i0 > i1 || j0 > j1) { return null; }
    stamp = (stamp + 1) | 0;
    if (stamp <= 0) { seen.fill(0); stamp = 1; }
    let bestMargin = minMargin, bestY = null, bestBridge = false;
    for (let j = j0; j <= j1; j++) {
      for (let i = i0; i <= i1; i++) {
        const k = j * gnx + i;
        for (let p = head[k]; p < head[k + 1]; p++) {
          const id = entries[p];
          const tag = id >= 0 ? id : allSegs.length - 1 - id;
          if (seen[tag] === stamp) { continue; }
          seen[tag] = stamp;
          if (id < 0) {
            const e = ways[-1 - id].end;
            const m = e.r - Math.hypot(u - e.x, v - e.z);
            if (m > bestMargin) {
              bestMargin = m;
              bestY = e.y + e.gx * (u - e.x) + e.gz * (v - e.z);
              bestBridge = false;
            }
            continue;
          }
          const s = allSegs[id];
          const m = segClearance(s, u, v, 0, 0, null);
          if (m > bestMargin) {
            const t = clamp(((u - s.a.x) * s.tx + (v - s.a.z) * s.tz) / s.len, 0, 1);
            let y = s.a.y + t * (s.b.y - s.a.y);
            const dOut = boxOutside(u, v, limits);
            if (boxFloor && dOut < BLEND_OUT) {
              const bu = clamp(u, limits[0], limits[2]);
              const bv = clamp(v, limits[1], limits[3]);
              const yb = boxFloor(bu, bv);
              if (Number.isFinite(yb)) { y = yb + (y - yb) * smooth(0, BLEND_OUT, dOut); }
            }
            bestMargin = m;
            bestY = y;
            bestBridge = s.isBridge;
          }
        }
      }
    }
    if (bestY === null) { return null; }
    sampleOut.y = bestY;
    sampleOut.margin = bestMargin;
    sampleOut.bridge = bestBridge;
    return sampleOut;
  }

  function surfaceHeight(u, v, slope, minMargin = -0.25) {
    if (slope) { slope.x = 0; slope.z = 0; }
    const got = sampleAt(u, v, minMargin);
    if (!got) { return null; }
    const y = got.y;
    if (slope) {
      const hx = sampleAt(u + 0.25, v, minMargin - 0.5)?.y ?? y;
      const hz = sampleAt(u, v + 0.25, minMargin - 0.5)?.y ?? y;
      slope.x = (hx - y) / 0.25;
      slope.z = (hz - y) / 0.25;
    }
    return y;
  }

  function edgeIntervals(a, b, c, d) {
    const steps = 256;
    const raw = [];
    let openAt = -1;
    const insideWay = t => distance(a + (c - a) * t, b + (d - b) * t, 0) > -0.36;
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const on = insideWay(t);
      if (on && openAt < 0) { openAt = t; }
      else if (!on && openAt >= 0) { raw.push([openAt, (i - 1) / steps]); openAt = -1; }
    }
    if (openAt >= 0) { raw.push([openAt, 1]); }
    return raw.map(([lo0, hi0]) => {
      let lo = Math.max(0, lo0 - 1 / steps), hi = lo0;
      if (!insideWay(lo)) {
        for (let k = 0; k < 12; k++) { const mid = (lo + hi) / 2; if (insideWay(mid)) { hi = mid; } else { lo = mid; } }
        lo0 = hi;
      } else { lo0 = 0; }
      lo = hi0; hi = Math.min(1, hi0 + 1 / steps);
      if (!insideWay(hi)) {
        for (let k = 0; k < 12; k++) { const mid = (lo + hi) / 2; if (insideWay(mid)) { lo = mid; } else { hi = mid; } }
        hi0 = lo;
      } else { hi0 = 1; }
      return [lo0, hi0];
    });
  }

  // Height & SDF mask texture (RGBA8): (R,G) = 16-bit road height, B = signed distance, A = bridge flag.
  let maskState = null;
  function ensureMask() {
    if (maskState) { return maskState; }
    const pad = 10;
    const mx0 = bx0 - pad, mz0 = bz0 - pad;
    const spanX = Math.max(16, bx1 + pad - mx0);
    const spanZ = Math.max(16, bz1 + pad - mz0);
    const W = 768;
    const H = Math.max(64, Math.min(768, Math.round((W * spanZ) / spanX / 4) * 4));
    const dx = spanX / W, dz = spanZ / H;
    const data = new Uint8Array(W * H * 4);

    // Only touch texels within active spatial hash cells (~10% of the grid).
    const visited = new Uint8Array(W * H);
    for (let cj = 0; cj < gnz; cj++) {
      for (let ci = 0; ci < gnx; ci++) {
        const ck = cj * gnx + ci;
        if (head[ck] === head[ck + 1]) { continue; }
        const wx0 = gx0 + ci * CELL - 8.5, wx1 = wx0 + CELL + 17;
        const wz0 = gz0 + cj * CELL - 8.5, wz1 = wz0 + CELL + 17;
        const i0 = Math.max(0, Math.floor((wx0 - mx0) / dx));
        const i1 = Math.min(W - 1, Math.ceil((wx1 - mx0) / dx));
        const j0 = Math.max(0, Math.floor((wz0 - mz0) / dz));
        const j1 = Math.min(H - 1, Math.ceil((wz1 - mz0) / dz));
        for (let j = j0; j <= j1; j++) {
          const v = mz0 + (j + 0.5) * dz;
          for (let i = i0; i <= i1; i++) {
            const p = j * W + i;
            if (visited[p]) { continue; }
            visited[p] = 1;
            const u = mx0 + (i + 0.5) * dx;
            const dBox = boxOutside(u, v, limits);
            if (dBox <= 0) { continue; }
            const got = sampleAt(u, v, -8.5);
            if (!got) { continue; }
            const sdf = Math.min(got.margin, dBox - 0.04);
            const hCode = clamp(Math.round((got.y + 40) * 200), 0, 65535);
            const bCode = clamp(Math.round((0.5 + sdf / 18) * 255), 0, 255);
            const idx = p * 4;
            data[idx] = (hCode >> 8) & 255;
            data[idx + 1] = hCode & 255;
            data[idx + 2] = bCode;
            data[idx + 3] = got.bridge ? 255 : 0;
          }
        }
      }
    }

    const tex = new THREE.DataTexture(data, W, H, THREE.RGBAFormat, THREE.UnsignedByteType);
    tex.minFilter = THREE.NearestFilter;
    tex.magFilter = THREE.NearestFilter;
    tex.wrapS = THREE.ClampToEdgeWrapping;
    tex.wrapT = THREE.ClampToEdgeWrapping;
    tex.colorSpace = THREE.NoColorSpace;
    tex.generateMipmaps = false;
    tex.needsUpdate = true;
    maskState = {
      texture: tex,
      box: new THREE.Vector4(mx0, mz0, 1 / spanX, 1 / spanZ),
      size: new THREE.Vector2(W, H),
    };
    return maskState;
  }

  // Patch a pack material's fragment shader (after withAir has added vAirDir) to hide
  // terrain, trees and obstacles standing in or up to 6 m over the road.
  function patchMaterial(mat, key, frameUniform) {
    // Ortho ground inside the square uses all 16 fragment samplers in winter and never overlaps the way.
    if (!mat || !frameUniform || (typeof key === "string" && key.includes("D"))) { return mat; }
    const m = ensureMask();
    const own = mat.onBeforeCompile;
    mat.onBeforeCompile = (sh, r) => {
      if (own && own !== THREE.Material.prototype.onBeforeCompile) { own(sh, r); }
      if (!sh.fragmentShader.includes("vAirDir")) { return; }
      sh.uniforms.uQmWayMask = { value: m.texture };
      sh.uniforms.uQmWayBox = { value: m.box };
      sh.uniforms.uQmWaySize = { value: m.size };
      sh.uniforms.uQmWayFrame = frameUniform;
      const grove = typeof key === "string" && key.includes("grove");
      const tree = grove || (typeof key === "string" && key.includes("tree")) ||
        key === "twin-leaf" || key === "twin-bark";
      const ground = typeof key === "string" && key.includes("ground");
      const minSdf = grove ? "-7.60" : tree ? "-1.25" : ground ? "-0.30" : "-0.08";
      const clearTop = (grove ? 26.0 : tree ? 16.0 : 6.2).toFixed(2);
      const clearLow = grove ? "2.60" : "1.45";
      sh.fragmentShader = `
uniform sampler2D uQmWayMask;
uniform vec4 uQmWayBox;
uniform vec2 uQmWaySize;
uniform mat4 uQmWayFrame;
void qmClipWay(vec3 airDir) {
  // The canopy of a wooded slope is one coarse shell, made to be seen from afar.
  ${grove ? `float off = length((uQmWayFrame * vec4(airDir, 0.0)).xyz);
  if (off < 90.0 && smoothstep(78.0, 90.0, off) <= fract(dot(floor(gl_FragCoord.xy), vec2(0.75488, 0.56984)))) { discard; }` : ""}
  vec3 wp = (uQmWayFrame * vec4(airDir + cameraPosition, 1.0)).xyz;
  vec2 uv = (wp.xz - uQmWayBox.xy) * uQmWayBox.zw;
  if (uv.x <= 0.0 || uv.x >= 1.0 || uv.y <= 0.0 || uv.y >= 1.0) { return; }
  vec2 px = uv * uQmWaySize - 0.5;
  vec2 ij = floor(px);
  vec2 f = px - ij;
  vec2 inv = 1.0 / uQmWaySize;
  vec4 c00 = texture2D(uQmWayMask, (ij + vec2(0.5, 0.5)) * inv);
  vec4 c10 = texture2D(uQmWayMask, (ij + vec2(1.5, 0.5)) * inv);
  vec4 c01 = texture2D(uQmWayMask, (ij + vec2(0.5, 1.5)) * inv);
  vec4 c11 = texture2D(uQmWayMask, (ij + vec2(1.5, 1.5)) * inv);
  float sdf = (mix(mix(c00.b, c10.b, f.x), mix(c01.b, c11.b, f.x), f.y) - 0.5) * 18.0;
  if (sdf <= ${minSdf}) { return; }
  ${grove ? `if (sdf < -5.80 && smoothstep(-7.60, -5.80, sdf) <= fract(dot(floor(gl_FragCoord.xy), vec2(0.75488, 0.56984)))) { return; }` : ""}
  float h00 = (c00.r * 65280.0 + c00.g * 255.0) * 0.005 - 40.0;
  float h10 = (c10.r * 65280.0 + c10.g * 255.0) * 0.005 - 40.0;
  float h01 = (c01.r * 65280.0 + c01.g * 255.0) * 0.005 - 40.0;
  float h11 = (c11.r * 65280.0 + c11.g * 255.0) * 0.005 - 40.0;
  float roadY = mix(mix(h00, h10, f.x), mix(h01, h11, f.x), f.y);
  float bridge = mix(mix(c00.a, c10.a, f.x), mix(c01.a, c11.a, f.x), f.y);
  float lo = mix(${clearLow}, 0.65, bridge);
  if (wp.y >= roadY - lo && wp.y <= roadY + ${clearTop}) { discard; }
}
` + sh.fragmentShader.replace(/void\s+main\s*\(\s*\)\s*\{/, "void main() {\n  qmClipWay(vAirDir);");
    };
    const ownKey = mat.customProgramCacheKey ? mat.customProgramCacheKey.bind(mat) : () => "";
    mat.customProgramCacheKey = () => ownKey() + "|waymask";
    return mat;
  }

  // Build street, cobbles, kerbs, pavements, walls, railings, forecourt and dusk lamps.
  function buildGeometry() {
    const bucket = () => ({ pos: [], uv: [], col: [], wear: [], lamp: [] });
    const asphaltB = bucket(), settsB = bucket(), paveB = bucket(), wallB = bucket(), ironB = bucket();
    const glassPos = [], glassCol = [], poolPos = [], poolCol = [];
    const floorTris = [], solidTris = [];
    const lampSpots = []; // [x, y, z, nx, nz]

    // First choose lamp locations every ~56 m along the climb and around the forecourt.
    for (const w of ways) {
      if (w.pedestrian) { continue; }
      let nextLamp = 22;
      for (const p of w.nodes) {
        if (p.collar || p.s < nextLamp) { continue; }
        if (w.end && Math.hypot(p.x - w.end.x, p.z - w.end.z) < w.end.r + 3) { continue; }
        const side = (lampSpots.length % 2 === 0 ? 1 : -1);
        const lat = side * ((side > 0 ? p.wL : p.wR) - 0.24);
        const lx = p.x + p.nx * lat, lz = p.z + p.nz * lat;
        if (boxOutside(lx, lz, limits) > 2.5) {
          lampSpots.push([lx, p.y + KERB_H, lz, -p.nx * side, -p.nz * side]);
          nextLamp = p.s + 56;
        }
      }
      if (w.end) {
        const e = w.end;
        for (let k = 0; k < 6; k++) {
          const ang = (k + 0.5) * (Math.PI / 3);
          const dx = Math.cos(ang) * (e.r - 0.35), dz = Math.sin(ang) * (e.r - 0.35);
          // Leave the east approach directly in front of the church porch open.
          if (e.facing && (dx * -e.facing[0] + dz * -e.facing[1]) > e.r * 0.78) { continue; }
          const lx = e.x + dx, lz = e.z + dz;
          if (ways.some(p => p.pedestrian && p.end && Math.hypot(lx - p.end.x, lz - p.end.z) < p.end.r)) { continue; }
          const ly = e.y + e.gx * dx + e.gz * dz + KERB_H;
          lampSpots.push([lx, ly, lz, -Math.cos(ang), -Math.sin(ang)]);
        }
      }
    }

    function lampLightAt(x, y, z) {
      let sum = 0;
      for (let i = 0; i < lampSpots.length; i++) {
        const L = lampSpots[i];
        const dx = x - (L[0] + L[3] * 0.55), dz = z - (L[2] + L[4] * 0.55);
        const d2 = dx * dx + dz * dz;
        if (d2 > 196 || Math.abs(y - L[1]) > 6) { continue; }
        sum += Math.exp(-d2 / 42);
      }
      return Math.min(1.25, sum);
    }

    function blendY(u, v, yRoad, offset) {
      const dOut = boxOutside(u, v, limits);
      let y = yRoad;
      if (boxFloor && dOut < BLEND_OUT) {
        const bu = clamp(u, limits[0], limits[2]);
        const bv = clamp(v, limits[1], limits[3]);
        const yb = boxFloor(bu, bv);
        if (Number.isFinite(yb)) { y = yb + (yRoad - yb) * smooth(0, BLEND_OUT, dOut); }
      }
      return y + offset * smooth(0.2, 1.8, dOut);
    }

    // Vertex tuple: [x, yBase, z, u, v, offset, r, g, b, wear]
    function pushClipped(dst, triOut, p0, p1, p2) {
      for (const [a, b, c] of subtractBox(p0, p1, p2, limits)) {
        const ay = blendY(a[0], a[2], a[1], a[5]);
        const by = blendY(b[0], b[2], b[1], b[5]);
        const cy = blendY(c[0], c[2], c[1], c[5]);
        dst.pos.push(a[0], ay, a[2], b[0], by, b[2], c[0], cy, c[2]);
        dst.uv.push(a[3], a[4], b[3], b[4], c[3], c[4]);
        dst.col.push(a[6], a[7], a[8], b[6], b[7], b[8], c[6], c[7], c[8]);
        dst.wear.push(a[9], b[9], c[9]);
        dst.lamp.push(lampLightAt(a[0], ay, a[2]), lampLightAt(b[0], by, b[2]), lampLightAt(c[0], cy, c[2]));
        if (triOut) { triOut.push([a[0], ay, a[2], b[0], by, b[2], c[0], cy, c[2]]); }
      }
    }
    function quad(dst, triOut, a, b, c, d) {
      pushClipped(dst, triOut, a, b, c);
      pushClipped(dst, triOut, a, c, d);
    }

    // Extruded 3D bar between two 3D endpoints for iron railings and lamp posts.
    function addBar(dst, x0, y0, z0, x1, y1, z1, halfW, shade = 1) {
      const dx = x1 - x0, dy = y1 - y0, dz = z1 - z0;
      const len = Math.hypot(dx, dy, dz) || 1e-4;
      let ux = -dz, uz = dx;
      const ul = Math.hypot(ux, uz);
      if (ul < 1e-4) { ux = 1; uz = 0; } else { ux /= ul; uz /= ul; }
      const vx = (dy * uz) / len, vy = (dz * ux - dx * uz) / len, vz = (-dy * ux) / len;
      const c = 0.22 * shade;
      const corners = (x, y, z) => [
        [x + ux * halfW, y, z + uz * halfW, 0, 0, 0, c, c * 1.02, c * 1.05, 0],
        [x + vx * halfW, y + vy * halfW, z + vz * halfW, 0.25, 0, 0, c * 1.15, c * 1.16, c * 1.2, 0],
        [x - ux * halfW, y, z - uz * halfW, 0.5, 0, 0, c, c * 1.02, c * 1.05, 0],
        [x - vx * halfW, y - vy * halfW, z - vz * halfW, 0.75, 0, 0, c * 0.8, c * 0.82, c * 0.85, 0],
      ];
      const A = corners(x0, y0, z0), B = corners(x1, y1, z1);
      for (let k = 0; k < 4; k++) {
        const nk = (k + 1) % 4;
        quad(dst, null, A[k], B[k], B[nk], A[nk]);
      }
    }

    for (const w of ways) {
      const end = w.end;
      const startIdx = 0;
      const prof = [];
      for (let i = startIdx; i < w.nodes.length; i++) {
        const p = w.nodes[i];
        const distEnd = end ? Math.hypot(p.x - end.x, p.z - end.z) : Infinity;
        const inParvis = distEnd < (end ? end.r - 0.1 : -1);
        const hasPaveL = p.wL >= 3.65 && !inParvis;
        const hasPaveR = p.wR >= 3.65 && !inParvis;
        const cL = hasPaveL ? Math.max(2.65, p.wL - 1.18) : p.wL;
        const cR = hasPaveR ? Math.max(2.65, p.wR - 1.18) : p.wR;
        const patchTone = 0.96 + 0.045 * Math.sin(p.s * 0.063) + 0.025 * Math.cos(p.s * 0.19);

        const pt = (lat, off, tileScale, r, g, b, wear = 0) => {
          const ux = p.x + p.nx * lat, uz = p.z + p.nz * lat;
          let base = p.y;
          if (end) {
            const de = Math.hypot(ux - end.x, uz - end.z);
            if (de < end.r + 3.5) {
              const ep = end.y + end.gx * (ux - end.x) + end.gz * (uz - end.z);
              base = base + (ep - base) * (1 - smooth(end.r - 0.2, end.r + 3.5, de));
              // Tuck the road lip 4 cm below the opaque parvis slab inside end.r so coplanar flicker is impossible.
              if (de < end.r) { base -= 0.04 * smooth(end.r, end.r - 0.75, de); }
            }
          }
          return [ux, base, uz, p.s / tileScale, lat / tileScale, off, r, g, b, wear];
        };
        prof.push({
          p, cL, cR, distEnd, patchTone,
          hL: hasPaveL ? KERB_H : 0,
          hR: hasPaveR ? KERB_H : 0,
          pt,
        });
      }

      for (let i = 0; i + 1 < prof.length; i++) {
        const A = prof[i], B = prof[i + 1];
        if (end && A.distEnd < end.r - 0.85 && B.distEnd < end.r - 0.85) { continue; }

        const midS = 0.5 * (A.p.s + B.p.s);
        const cobbled = Boolean(w.cobble && midS >= w.cobble[0] && midS <= w.cobble[1]);
        const roadDst = cobbled ? settsB : asphaltB;
        const tile = cobbled ? 1.6 : 3.6;

        // 4-strip carriageway cross-section: gutter AO at kerbs, worn wheel ruts, natural crown in middle.
        const strips = [-1, -0.58, 0, 0.58, 1];
        for (let s = 0; s < strips.length - 1; s++) {
          const f0 = strips[s], f1 = strips[s + 1];
          const roadVert = (P, f) => {
            const lat = f >= 0 ? f * P.cL : f * P.cR;
            const edge = Math.abs(f);
            const rut = Math.exp(-((edge - 0.52) ** 2) / 0.045);
            const shade = P.patchTone * (1 - 0.19 * smooth(0.75, 1.0, edge) + 0.07 * rut);
            const wear = clamp(0.48 + 0.48 * rut - 0.25 * smooth(0.82, 1.0, edge), 0, 1);
            const crown = (1 - edge * edge) * 0.018;
            return P.pt(lat, crown, tile, shade, shade, shade * (1 + 0.02 * rut), wear);
          };
          quad(roadDst, floorTris, roadVert(A, f0), roadVert(B, f0), roadVert(B, f1), roadVert(A, f1));
        }

        // Left & right granite kerbs + sidewalks.
        if (A.hL > 0 || B.hL > 0) {
          quad(paveB, floorTris,
            A.pt(A.cL, 0, 2.0, 0.78, 0.77, 0.75, 0.2), B.pt(B.cL, 0, 2.0, 0.78, 0.77, 0.75, 0.2),
            B.pt(B.cL + KERB_W, B.hL, 2.0, 1.04, 1.03, 1.0, 0.05), A.pt(A.cL + KERB_W, A.hL, 2.0, 1.04, 1.03, 1.0, 0.05));
          quad(paveB, floorTris,
            A.pt(A.cL + KERB_W, A.hL, 2.0, 1.02, 1.01, 0.99, 0.05), B.pt(B.cL + KERB_W, B.hL, 2.0, 1.02, 1.01, 0.99, 0.05),
            B.pt(B.p.wL, B.hL, 2.0, 0.86, 0.85, 0.83, 0.02), A.pt(A.p.wL, A.hL, 2.0, 0.86, 0.85, 0.83, 0.02));
        }
        if (A.hR > 0 || B.hR > 0) {
          quad(paveB, floorTris,
            A.pt(-A.cR, 0, 2.0, 0.78, 0.77, 0.75, 0.2), A.pt(-A.cR - KERB_W, A.hR, 2.0, 1.04, 1.03, 1.0, 0.05),
            B.pt(-B.cR - KERB_W, B.hR, 2.0, 1.04, 1.03, 1.0, 0.05), B.pt(-B.cR, 0, 2.0, 0.78, 0.77, 0.75, 0.2));
          quad(paveB, floorTris,
            A.pt(-A.cR - KERB_W, A.hR, 2.0, 1.02, 1.01, 0.99, 0.05), A.pt(-A.p.wR, A.hR, 2.0, 0.86, 0.85, 0.83, 0.02),
            B.pt(-B.p.wR, B.hR, 2.0, 0.86, 0.85, 0.83, 0.02), B.pt(-B.cR - KERB_W, B.hR, 2.0, 1.02, 1.01, 0.99, 0.05));
        }

        // Retaining walls, bridge stone parapets, belvedere iron railings, and deep foundation skirts.
        const isBridge = Boolean(w.bridge && midS >= w.bridge[0] - 2 && midS <= w.bridge[1] + 2);
        for (const side of [1, -1]) {
          const wA = side > 0 ? A.p.wL : A.p.wR;
          const wB = side > 0 ? B.p.wL : B.p.wR;
          const uxA = A.p.x + A.p.nx * side * wA, uzA = A.p.z + A.p.nz * side * wA;
          const uxB = B.p.x + B.p.nx * side * wB, uzB = B.p.z + B.p.nz * side * wB;
          if (end && (Math.hypot(uxA - end.x, uzA - end.z) < end.r - 0.05 ||
              Math.hypot(uxB - end.x, uzB - end.z) < end.r - 0.05)) { continue; }

          const yTerrA = side > 0 ? A.p.yL : A.p.yR;
          const yTerrB = side > 0 ? B.p.yL : B.p.yR;
          const dTerr = Math.max(yTerrA - A.p.y, yTerrB - B.p.y);
          const drop = Math.min(yTerrA - A.p.y, yTerrB - B.p.y);
          const baseOffA = side > 0 ? A.hL : A.hR;
          const baseOffB = side > 0 ? B.hL : B.hR;

          let kind = "skirt";
          let topA = baseOffA, topB = baseOffB;
          if (dTerr > 0.18) {
            kind = "retaining";
            topA = Math.max(0.62, Math.min(4.6, yTerrA - A.p.y + 0.28));
            topB = Math.max(0.62, Math.min(4.6, yTerrB - B.p.y + 0.28));
          } else if (isBridge) {
            kind = "parapet";
            topA = PARAPET_H; topB = PARAPET_H;
          } else if (drop < -0.40) {
            kind = "railing";
            topA = PLINTH_H; topB = PLINTH_H;
          }

          const skirtA = isBridge ? -0.58 : Math.min(-2.4, yTerrA - A.p.y - 1.1);
          const skirtB = isBridge ? -0.58 : Math.min(-2.4, yTerrB - B.p.y - 1.1);

          // At a side entrance keep the foundation, leaving the pavement flush with the drive.
          if (access && access(uxA, uzA, uxB, uzB)) { kind = "skirt"; }
          if (kind !== "skirt") {
            const wVert = (P, lat, yOff, vUv, shade) => {
              const ux = P.p.x + P.p.nx * lat, uz = P.p.z + P.p.nz * lat;
              return [ux, P.p.y, uz, P.p.s / 2.4, vUv / 2.4, yOff, shade, shade * 0.99, shade * 0.97, 0];
            };
            const inA0 = wVert(A, side * wA, -0.45, -0.45, 0.74);
            const inB0 = wVert(B, side * wB, -0.45, -0.45, 0.74);
            const inA1 = wVert(A, side * wA, topA + 0.05, topA + 0.05, 0.98);
            const inB1 = wVert(B, side * wB, topB + 0.05, topB + 0.05, 0.98);
            const cpF0 = A.pt(side * (wA - 0.03), topA, 2.0, 0.88, 0.87, 0.85, 0);
            const cpF1 = B.pt(side * (wB - 0.03), topB, 2.0, 0.88, 0.87, 0.85, 0);
            const cpA0 = A.pt(side * (wA - 0.03), topA + 0.05, 2.0, 1.04, 1.03, 1.0, 0);
            const cpB0 = B.pt(side * (wB - 0.03), topB + 0.05, 2.0, 1.04, 1.03, 1.0, 0);
            const cpA1 = A.pt(side * (wA + WALL_THICK + 0.03), topA + 0.05, 2.0, 0.98, 0.97, 0.95, 0);
            const cpB1 = B.pt(side * (wB + WALL_THICK + 0.03), topB + 0.05, 2.0, 0.98, 0.97, 0.95, 0);
            const outA1 = wVert(A, side * (wA + WALL_THICK), topA + 0.05, topA + 0.05, 0.94);
            const outB1 = wVert(B, side * (wB + WALL_THICK), topB + 0.05, topB + 0.05, 0.94);
            const outA0 = wVert(A, side * (wA + WALL_THICK), skirtA, skirtA, 0.68);
            const outB0 = wVert(B, side * (wB + WALL_THICK), skirtB, skirtB, 0.68);

            // Collision wall reaches full PARAPET_H even when topped by an open iron railing.
            const colTopA = kind === "railing" ? PARAPET_H : topA;
            const colTopB = kind === "railing" ? PARAPET_H : topB;
            const cA1 = wVert(A, side * wA, colTopA, colTopA, 1);
            const cB1 = wVert(B, side * wB, colTopB, colTopB, 1);

            if (side > 0) {
              quad(wallB, null, inA0, inB0, inB1, inA1);
              quad(paveB, null, cpF0, cpF1, cpB0, cpA0);
              quad(paveB, null, cpA0, cpB0, cpB1, cpA1);
              quad(wallB, solidTris, outA1, outB1, outB0, outA0);
              pushClipped({ pos: [], uv: [], col: [], wear: [], lamp: [] }, solidTris, inA0, inB0, cB1);
              pushClipped({ pos: [], uv: [], col: [], wear: [], lamp: [] }, solidTris, inA0, cB1, cA1);
            } else {
              quad(wallB, null, inA0, inA1, inB1, inB0);
              quad(paveB, null, cpF0, cpA0, cpB0, cpF1);
              quad(paveB, null, cpA0, cpA1, cpB1, cpB0);
              quad(wallB, solidTris, outA1, outA0, outB0, outB1);
              pushClipped({ pos: [], uv: [], col: [], wear: [], lamp: [] }, solidTris, inA0, cA1, cB1);
              pushClipped({ pos: [], uv: [], col: [], wear: [], lamp: [] }, solidTris, inA0, cB1, inB0);
            }

            if (kind === "railing" && boxOutside(uxA, uzA, limits) > 1.8) {
              const rLatA = side * (wA + WALL_THICK * 0.45);
              const rLatB = side * (wB + WALL_THICK * 0.45);
              const rxA = A.p.x + A.p.nx * rLatA, rzA = A.p.z + A.p.nz * rLatA;
              const rxB = B.p.x + B.p.nx * rLatB, rzB = B.p.z + B.p.nz * rLatB;
              const ryA = A.p.y + topA + 0.05, ryB = B.p.y + topB + 0.05;
              addBar(ironB, rxA, ryA + 0.66, rzA, rxB, ryB + 0.66, rzB, 0.026, 1.1);
              addBar(ironB, rxA, ryA + 0.14, rzA, rxB, ryB + 0.14, rzB, 0.018, 0.9);
              const bars = Math.max(2, Math.round(Math.hypot(rxB - rxA, rzB - rzA) / 0.45));
              for (let b = 0; b < bars; b++) {
                const t = b / bars;
                const bx = rxA + (rxB - rxA) * t, bz = rzA + (rzB - rzA) * t, by = ryA + (ryB - ryA) * t;
                addBar(ironB, bx, by, bz, bx, by + 0.66, bz, b === 0 ? 0.024 : 0.012, b === 0 ? 1.05 : 0.92);
              }
            }
          } else {
            // Deep stone foundation skirt seals under every adjacent house base with zero gaps.
            const eA = [uxA, A.p.y, uzA, A.p.s / 2.2, 0, baseOffA, 0.85, 0.84, 0.82, 0];
            const eB = [uxB, B.p.y, uzB, B.p.s / 2.2, 0, baseOffB, 0.85, 0.84, 0.82, 0];
            const sA = [A.p.x + A.p.nx * side * (wA + 0.36), A.p.y, A.p.z + A.p.nz * side * (wA + 0.36), A.p.s / 2.2, skirtA / 2.2, skirtA, 0.68, 0.67, 0.65, 0];
            const sB = [B.p.x + B.p.nx * side * (wB + 0.36), B.p.y, B.p.z + B.p.nz * side * (wB + 0.36), B.p.s / 2.2, skirtB / 2.2, skirtB, 0.68, 0.67, 0.65, 0];
            if (side > 0) { quad(wallB, null, eA, eB, sB, sA); }
            else { quad(wallB, null, eA, sA, sB, eB); }
          }
        }
      }

      // Paved circular forecourt before the Basilica entrance, with stone border kerb & foundation apron.
      if (end) {
        const rings = 6, slices = 64;
        const innerR = end.r - 0.55;
        const diskPt = (rad, ang, dy, tile, shade, wear = 0.12) => {
          const dx = Math.cos(ang) * rad, dz = Math.sin(ang) * rad;
          const ux = end.x + dx, uz = end.z + dz;
          const y = end.y + end.gx * dx + end.gz * dz;
          return [ux, y, uz, ux / tile, uz / tile, dy, shade, shade * 0.99, shade * 0.97, wear];
        };
        const center = diskPt(0, 0, 0, 1.6, 1.02, 0.18);
        for (let s = 0; s < slices; s++) {
          const a0 = (s / slices) * Math.PI * 2, a1 = ((s + 1) / slices) * Math.PI * 2;
          const band = s % 8 === 0 ? 1.05 : 0.98;
          pushClipped(settsB, floorTris, center, diskPt(innerR / rings, a1, 0, 1.6, band), diskPt(innerR / rings, a0, 0, 1.6, band));
          for (let r = 1; r < rings; r++) {
            const r0 = (innerR * r) / rings, r1 = (innerR * (r + 1)) / rings;
            const ringShade = band * (r === rings - 1 ? 0.93 : 0.99 + 0.03 * (r % 2));
            quad(settsB, floorTris,
              diskPt(r0, a0, 0, 1.6, ringShade, 0.2), diskPt(r0, a1, 0, 1.6, ringShade, 0.2),
              diskPt(r1, a1, 0, 1.6, ringShade, 0.15), diskPt(r1, a0, 0, 1.6, ringShade, 0.15));
          }
          // Stone border ring and deep foundation skirt around the parvis perimeter.
          quad(paveB, floorTris,
            diskPt(innerR, a0, 0, 2.0, 1.03, 0.05), diskPt(innerR, a1, 0, 2.0, 1.03, 0.05),
            diskPt(end.r, a1, 0.03, 2.0, 1.0, 0.03), diskPt(end.r, a0, 0.03, 2.0, 1.0, 0.03));
          quad(wallB, null,
            diskPt(end.r, a0, 0.03, 2.4, 0.92, 0), diskPt(end.r, a1, 0.03, 2.4, 0.92, 0),
            diskPt(end.r + 0.4, a1, -2.2, 2.4, 0.68, 0), diskPt(end.r + 0.4, a0, -2.2, 2.4, 0.68, 0));
        }
      }
    }

    // Build cast-iron street lamps, glowing lantern glass, and warm ground pools.
    for (const [lx, ly, lz, dx, dz] of lampSpots) {
      addBar(ironB, lx, ly - 0.2, lz, lx, ly + 0.85, lz, 0.075, 0.95);
      addBar(ironB, lx, ly + 0.85, lz, lx, ly + 3.55, lz, 0.045, 1.0);
      const ax = lx + dx * 0.55, az = lz + dz * 0.55, ay = ly + 3.72;
      addBar(ironB, lx, ly + 3.45, lz, ax, ay, az, 0.028, 1.05);
      addBar(ironB, ax, ay + 0.20, az, ax, ay + 0.34, az, 0.14, 0.88);
      addBar(ironB, ax, ay - 0.18, az, ax, ay - 0.12, az, 0.08, 0.9);

      // Glowing lantern panes (6-sided).
      const sides = 6, rTop = 0.11, rBot = 0.075, yTop = ay + 0.19, yBot = ay - 0.12;
      for (let k = 0; k < sides; k++) {
        const a0 = (k / sides) * Math.PI * 2, a1 = ((k + 1) / sides) * Math.PI * 2;
        const c0x = Math.cos(a0), c0z = Math.sin(a0), c1x = Math.cos(a1), c1z = Math.sin(a1);
        const p0 = [ax + c0x * rBot, yBot, az + c0z * rBot];
        const p1 = [ax + c1x * rBot, yBot, az + c1z * rBot];
        const p2 = [ax + c1x * rTop, yTop, az + c1z * rTop];
        const p3 = [ax + c0x * rTop, yTop, az + c0z * rTop];
        glassPos.push(...p0, ...p1, ...p2, ...p0, ...p2, ...p3);
        for (let v = 0; v < 6; v++) { glassCol.push(1, 0.92, 0.76, 1); }
      }

      // Additive warm ground pool draped onto the sloped street around the lamp.
      const pushPool = (p0, p1, p2) => {
        for (const [a, b, c] of subtractBox(p0, p1, p2, limits)) {
          poolPos.push(a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]);
          poolCol.push(1, 1, 1, a[3], 1, 1, 1, b[3], 1, 1, 1, c[3]);
        }
      };
      const poolR = 6.8, segs = 16;
      const cx = ax, cz = az, cy = (surfaceHeight(cx, cz, null, -6) ?? ly) + 0.035;
      for (let k = 0; k < segs; k++) {
        const a0 = (k / segs) * Math.PI * 2, a1 = ((k + 1) / segs) * Math.PI * 2;
        const x0 = cx + Math.cos(a0) * poolR, z0 = cz + Math.sin(a0) * poolR;
        const x1 = cx + Math.cos(a1) * poolR, z1 = cz + Math.sin(a1) * poolR;
        const y0 = (surfaceHeight(x0, z0, null, -8) ?? (cy - 0.035)) + 0.035;
        const y1 = (surfaceHeight(x1, z1, null, -8) ?? (cy - 0.035)) + 0.035;
        const xm0 = 0.5 * (cx + x0), zm0 = 0.5 * (cz + z0), ym0 = (surfaceHeight(xm0, zm0, null, -7) ?? cy) + 0.035;
        const xm1 = 0.5 * (cx + x1), zm1 = 0.5 * (cz + z1), ym1 = (surfaceHeight(xm1, zm1, null, -7) ?? cy) + 0.035;
        pushPool([cx, cy, cz, 0.85], [xm0, ym0, zm0, 0.28], [xm1, ym1, zm1, 0.28]);
        pushPool([xm0, ym0, zm0, 0.28], [x0, y0, z0, 0], [x1, y1, z1, 0]);
        pushPool([xm0, ym0, zm0, 0.28], [x1, y1, z1, 0], [xm1, ym1, zm1, 0.28]);
      }
    }

    function toGeom(b) {
      if (!b.pos.length) { return null; }
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(b.pos, 3));
      g.setAttribute("uv", new THREE.Float32BufferAttribute(b.uv, 2));
      g.setAttribute("color", new THREE.Float32BufferAttribute(b.col, 3));
      g.setAttribute("aWayWear", new THREE.Float32BufferAttribute(b.wear, 1));
      g.setAttribute("aWayLamp", new THREE.Float32BufferAttribute(b.lamp, 1));
      g.computeVertexNormals();
      g.computeBoundingSphere();
      return g;
    }
    function toGlowGeom(pos, col) {
      if (!pos.length) { return null; }
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute("color", new THREE.Float32BufferAttribute(col, 4));
      g.computeBoundingSphere();
      return g;
    }

    return {
      asphalt: toGeom(asphaltB),
      setts: toGeom(settsB),
      paving: toGeom(paveB),
      wall: toGeom(wallB),
      iron: toGeom(ironB),
      glass: toGlowGeom(glassPos, glassCol),
      pool: toGlowGeom(poolPos, poolCol),
      lampCount: lampSpots.length,
      floorTris,
      solidTris,
    };
  }

  let cachedGeom = null;
  const ensureGeometry = () => (cachedGeom ||= buildGeometry());
  const lampUniform = { value: 0 };
  const lampLights = [];
  const WARM = new THREE.Color(1, 0.71, 0.42);

  function dressStreetMaterial(mat, name, wearSnow) {
    mat.onBeforeCompile = (sh) => {
      sh.uniforms.uWayLamp = lampUniform;
      sh.vertexShader = `attribute float aWayWear;\nattribute float aWayLamp;\nvarying float vWayWear;\nvarying float vWayLamp;\n` +
        sh.vertexShader.replace("#include <begin_vertex>", "#include <begin_vertex>\n  vWayWear = aWayWear;\n  vWayLamp = aWayLamp;");
      sh.fragmentShader = `${wearSnow ? "#define QM_WAY_WEAR\n" : ""}uniform float uWayLamp;\nvarying float vWayWear;\nvarying float vWayLamp;\n` +
        sh.fragmentShader.replace("#include <emissivemap_fragment>",
          `#include <emissivemap_fragment>\n  totalEmissiveRadiance += diffuseColor.rgb * vec3(1.0, 0.69, 0.38) * (uWayLamp * vWayLamp * 0.62);`);
    };
    mat.customProgramCacheKey = () => name;
    return mat;
  }

  function buildMeshes({ air = m => m, keep = x => x } = {}) {
    const g = ensureGeometry();
    const tex = streetSurfaces();
    const group = new THREE.Group();
    group.name = "ways";
    lampLights.length = 0;

    const polyBias = { polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -2 };
    const specs = [
      [g.asphalt, "way-asphalt", {
        map: tex.asphalt.map, normalMap: tex.asphalt.normalMap, normalScale: new THREE.Vector2(0.55, 0.55),
        roughness: 0.87, vertexColors: true, fog: true, ...polyBias,
      }, true],
      [g.setts, "way-setts", {
        map: tex.setts.map, normalMap: tex.setts.normalMap, normalScale: new THREE.Vector2(0.85, 0.85),
        roughness: 0.80, vertexColors: true, fog: true, ...polyBias,
      }, true],
      [g.paving, "way-paving", {
        map: tex.paving.map, normalMap: tex.paving.normalMap, normalScale: new THREE.Vector2(0.5, 0.5),
        roughness: 0.83, vertexColors: true, fog: true, ...polyBias,
      }, false],
      [g.wall, "way-wall", {
        map: tex.masonry.map, normalMap: tex.masonry.normalMap, normalScale: new THREE.Vector2(0.85, 0.85),
        roughness: 0.86, vertexColors: true, fog: true,
      }, false],
      [g.iron, "way-iron", {
        color: 0xffffff, roughness: 0.48, metalness: 0.62, vertexColors: true, fog: true,
      }, false],
    ];

    for (const [geom, name, opts, wearSnow] of specs) {
      if (!geom) { continue; }
      const rawMat = dressStreetMaterial(new THREE.MeshStandardMaterial({ name, ...opts }), name, wearSnow);
      const mat = keep(air(rawMat, name));
      const mesh = new THREE.Mesh(keep(geom), mat);
      mesh.name = name;
      mesh.receiveShadow = name !== "way-iron";
      mesh.castShadow = false;
      mesh.matrixAutoUpdate = false;
      group.add(mesh);
    }

    if (g.glass) {
      const mat = keep(new THREE.MeshBasicMaterial({ vertexColors: true, fog: true }));
      const mesh = new THREE.Mesh(keep(g.glass), mat);
      mesh.name = "way-lamp-glass";
      mesh.visible = false;
      mesh.matrixAutoUpdate = false;
      group.add(mesh);
      lampLights.push([mesh, 1.5]);
    }
    if (g.pool) {
      const mat = keep(new THREE.MeshBasicMaterial({
        vertexColors: true, transparent: true, depthWrite: false, fog: false,
        blending: THREE.AdditiveBlending, polygonOffset: true, polygonOffsetFactor: 0, polygonOffsetUnits: -60,
      }));
      const mesh = new THREE.Mesh(keep(g.pool), mat);
      mesh.name = "way-lamp-pool";
      mesh.renderOrder = 2;
      mesh.visible = false;
      mesh.matrixAutoUpdate = false;
      group.add(mesh);
      lampLights.push([mesh, 0.26]);
    }
    return group;
  }

  function setHour({ night = 0, lamp = 0 } = {}) {
    lampUniform.value = night > 0.02 ? lamp : 0;
    for (const [mesh, share] of lampLights) {
      mesh.visible = night > 0.02;
      if (mesh.visible) { mesh.material.color.copy(WARM).multiplyScalar(lamp * share); }
    }
  }

  function addSurfaces(paving, stonework, groupMatrix) {
    const g = ensureGeometry();
    const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
    for (const t of g.floorTris) {
      a.set(t[0], t[1], t[2]).applyMatrix4(groupMatrix);
      b.set(t[3], t[4], t[5]).applyMatrix4(groupMatrix);
      c.set(t[6], t[7], t[8]).applyMatrix4(groupMatrix);
      paving.add(a, b, c);
      if (Math.max(a.y, b.y, c.y) - Math.min(a.y, b.y, c.y) > STEP && steep(a, b, c)) {
        stonework.add(a, b, c);
      }
    }
    for (const t of g.solidTris) {
      a.set(t[0], t[1], t[2]).applyMatrix4(groupMatrix);
      b.set(t[3], t[4], t[5]).applyMatrix4(groupMatrix);
      c.set(t[6], t[7], t[8]).applyMatrix4(groupMatrix);
      stonework.add(a, b, c);
    }
  }

  function carveGrid(cameraGrid, planGrid) {
    for (const grid of [cameraGrid, planGrid]) {
      if (!grid) { continue; }
      const margin = grid === cameraGrid ? -grid.cell * 1.15 : -0.15;
      const i0 = Math.max(0, Math.floor((bx0 - 6 - grid.x0) / grid.cell));
      const i1 = Math.min(grid.nx - 1, Math.ceil((bx1 + 6 - grid.x0) / grid.cell));
      const j0 = Math.max(0, Math.floor((bz0 - 6 - grid.z0) / grid.cell));
      const j1 = Math.min(grid.nz - 1, Math.ceil((bz1 + 6 - grid.z0) / grid.cell));
      for (let j = j0; j <= j1; j++) {
        const z = grid.z0 + (j + 0.5) * grid.cell;
        for (let i = i0; i <= i1; i++) {
          const x = grid.x0 + (i + 0.5) * grid.cell;
          if (boxOutside(x, z, limits) <= 0) { continue; }
          const d = distance(x, z, 0);
          if (d < margin) { continue; }
          const y = surfaceHeight(x, z, null, margin);
          if (y === null) { continue; }
          const k = j * grid.nx + i;
          if (d >= -0.35) {
            grid.floor[k] = y;
            if (grid.top[k] <= y + 6.2) { grid.top[k] = y; }
          } else if (y > grid.floor[k]) {
            grid.floor[k] = y;
          }
        }
      }
    }
  }

  // Whether a face of the place's own model reaches across a way, where it is not drawn: a long one can
  // do so with all its corners beside it. Such a face stops nobody.
  function crosses(a, b, c) {
    const x = (a.x + b.x + c.x) / 3, z = (a.z + b.z + c.z) / 3;
    const far = Math.max(Math.hypot(a.x - x, a.z - z), Math.hypot(b.x - x, b.z - z), Math.hypot(c.x - x, c.z - z));
    if (distance(x, z, 0) <= -far) { return false; }
    const n = Math.min(60, Math.ceil(far / 0.3));
    for (let i = 0; i <= n; i++) {
      for (let j = 0; j <= n - i; j++) {
        const u = n ? i / n : 0, v = n ? j / n : 0, w = 1 - u - v;
        const px = w * a.x + u * b.x + v * c.x, pz = w * a.z + u * b.z + v * c.z;
        if (boxOutside(px, pz, limits) <= 0 || distance(px, pz, 0) <= 0.02) { continue; }
        const y = w * a.y + u * b.y + v * c.y - surfaceHeight(px, pz);
        if (y > -1.45 && y < 6.2) { return true; }
      }
    }
    return false;
  }

  return {
    list: ways.filter(w => !w.pedestrian),
    crosses,
    box: [bx0, bz0, bx1, bz1],
    distance,
    nearestInside,
    clear(u, v, radius = 0) { return distance(u, v, radius, radius) >= 0; },
    height: surfaceHeight,
    edgeIntervals,
    ensureMask,
    patchMaterial,
    buildMeshes,
    setHour,
    addSurfaces,
    carveGrid,
  };
}
