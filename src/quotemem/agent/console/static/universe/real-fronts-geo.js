/* Batched vertex geometry builder and data reader for roadside building fronts.
   Coordinates are pack metres: x east, y up, z south. */
import * as THREE from "./three.js";
import { PART, packRgb15 } from "./real-fronts-glsl.js";

export const FRONT_KINDS = Object.freeze([
  "house", "shop", "quay", "hill", "convent", "school", "church", "wall",
]);

const KIND_CODE = Object.freeze(
  Object.fromEntries(FRONT_KINDS.map((k, i) => [k, i])),
);

const clamp = (x, lo, hi) => (x < lo ? lo : x > hi ? hi : x);
const lerp = (a, b, t) => a + (b - a) * t;
const srgbToLin = (c) => {
  const s = clamp(c / 255, 0, 1);
  return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
};
const hexLin = (hex) => [
  srgbToLin((hex >> 16) & 255),
  srgbToLin((hex >> 8) & 255),
  srgbToLin(hex & 255),
];
const hexSrgb01 = (hex) => [
  ((hex >> 16) & 255) / 255,
  ((hex >> 8) & 255) / 255,
  (hex & 255) / 255,
];

export class FrontGeo {
  constructor() {
    this.pos = [];
    this.nrm = [];
    this.col = [];
    this.uv = [];
    this.part = [];
    this.style = [];
    this.house = [];
    this.relief = [];
    this.idx = [];
    this.curPart = [0, 1, 1, 1];
    this.curStyle = [0, 0, 0.16, 0];
    this.curAngle = 0;
    this.curIndex = 0;
  }

  setHouse(tanAngle, frontIndex) {
    this.curAngle = tanAngle;
    this.curIndex = frontIndex;
  }

  setMeta(partKind, w, h, seed01, subStyle, revDepth, packedCol2) {
    const qSeed = Math.round(clamp(seed01, 0, 1) * 1024) / 1024;
    const qSub = Math.round(subStyle) / 8;
    this.curPart = [partKind, w, h, 1];
    this.curStyle = [qSeed, qSub, revDepth, packedCol2];
  }

  vert(p, nx, ny, nz, col, u, v, ao) {
    const i = this.pos.length / 3;
    this.pos.push(p[0], p[1], p[2]);
    this.nrm.push(nx, ny, nz);
    this.col.push(col[0], col[1], col[2]);
    this.uv.push(u, v);
    this.part.push(this.curPart[0], this.curPart[1], this.curPart[2], ao);
    this.style.push(this.curStyle[0], this.curStyle[1], this.curStyle[2], this.curStyle[3]);
    this.house.push(this.curAngle, this.curIndex, p[3], p[4]);
    this.relief.push(p[5], p[6]);
    return i;
  }

  quad(p0, p1, p2, p3, n, col, uv0, uv1, uv2, uv3, ao0 = 1, ao1 = 1, ao2 = 1, ao3 = 1) {
    const i0 = this.vert(p0, n[0], n[1], n[2], col, uv0[0], uv0[1], ao0);
    const i1 = this.vert(p1, n[0], n[1], n[2], col, uv1[0], uv1[1], ao1);
    const i2 = this.vert(p2, n[0], n[1], n[2], col, uv2[0], uv2[1], ao2);
    const i3 = this.vert(p3, n[0], n[1], n[2], col, uv3[0], uv3[1], ao3);
    this.idx.push(i0, i1, i2, i0, i2, i3);
  }

  quadCrest(p0, p1, p2, p3, nLo, nHi, col, uv0, uv1, uv2, uv3, ao0 = 1, ao1 = 1, ao2 = 1, ao3 = 1) {
    const i0 = this.vert(p0, nLo[0], nLo[1], nLo[2], col, uv0[0], uv0[1], ao0);
    const i1 = this.vert(p1, nLo[0], nLo[1], nLo[2], col, uv1[0], uv1[1], ao1);
    const i2 = this.vert(p2, nHi[0], nHi[1], nHi[2], col, uv2[0], uv2[1], ao2);
    const i3 = this.vert(p3, nHi[0], nHi[1], nHi[2], col, uv3[0], uv3[1], ao3);
    this.idx.push(i0, i1, i2, i0, i2, i3);
  }

  pt(f, u, y, w) {
    let ox = f.nx, oz = f.nz;
    if (w !== 0) {
      if (u <= 1e-4 && f.miterL) { ox = f.miterL[0]; oz = f.miterL[1]; }
      else if (u >= f.len - 1e-4 && f.miterR) { ox = f.miterR[0]; oz = f.miterR[1]; }
    }
    const uNorm = clamp(u / Math.max(f.len, 0.1), 0, 1);
    const vNorm = clamp((y - f.y0Mid) / Math.max(f.y1 - f.y0Mid, 1.0), 0, 1);
    const rx = w > 0 ? ox * w : 0;
    const rz = w > 0 ? oz * w : 0;
    return [f.ax + f.ux * u + ox * w, y, f.az + f.uz * u + oz * w, uNorm, vNorm, rx, rz];
  }

  box(f, u0, u1, y0, y1, w0, w1, col, faces = 31, aoLo = 0.88, aoHi = 1.0) {
    if (faces & 1) {
      const nF = [f.nx, 0, f.nz];
      const nHi = (faces & 8) && (w1 - w0 >= 0.055) ? [f.nx * 0.52, 0.854, f.nz * 0.52] : nF;
      this.quadCrest(
        this.pt(f, u0, y0, w1), this.pt(f, u1, y0, w1), this.pt(f, u1, y1, w1), this.pt(f, u0, y1, w1),
        nF, nHi, col, [u0, y0], [u1, y0], [u1, y1], [u0, y1], aoLo, aoLo, aoHi, aoHi,
      );
    }
    if (faces & 8) {
      this.quad(
        this.pt(f, u0, y1, w1), this.pt(f, u1, y1, w1), this.pt(f, u1, y1, w0), this.pt(f, u0, y1, w0),
        [0, 1, 0], col, [u0, 0], [u1, 0], [u1, w1 - w0], [0, w1 - w0], aoHi, aoHi, aoHi * 0.94, aoHi * 0.94,
      );
    }
    if (faces & 16) {
      this.quad(
        this.pt(f, u0, y0, w0), this.pt(f, u1, y0, w0), this.pt(f, u1, y0, w1), this.pt(f, u0, y0, w1),
        [0, -1, 0], col, [u0, 0], [u1, 0], [u1, w1 - w0], [0, w1 - w0], aoLo * 0.76, aoLo * 0.76, aoLo * 0.88, aoLo * 0.88,
      );
    }
    if (faces & 2) {
      this.quad(
        this.pt(f, u0, y0, w0), this.pt(f, u0, y0, w1), this.pt(f, u0, y1, w1), this.pt(f, u0, y1, w0),
        [-f.ux, 0, -f.uz], col, [0, y0], [w1 - w0, y0], [w1 - w0, y1], [0, y1], aoLo, aoLo, aoHi, aoHi,
      );
    }
    if (faces & 4) {
      this.quad(
        this.pt(f, u1, y0, w1), this.pt(f, u1, y0, w0), this.pt(f, u1, y1, w0), this.pt(f, u1, y1, w1),
        [f.ux, 0, f.uz], col, [0, y0], [w1 - w0, y0], [w1 - w0, y1], [0, y1], aoLo, aoLo, aoHi, aoHi,
      );
    }
  }

  band(f, yLoA, yLoB, yHiA, yHiB, wOut, col, aoLo = 0.88, aoHi = 1.0) {
    const L = f.len;
    const p0 = this.pt(f, 0, yLoA, wOut), p1 = this.pt(f, L, yLoB, wOut);
    const p2 = this.pt(f, L, yHiB, wOut), p3 = this.pt(f, 0, yHiA, wOut);
    const nF = [f.nx, 0, f.nz];
    const nHi = wOut >= 0.06 ? [f.nx * 0.52, 0.854, f.nz * 0.52] : nF;
    this.quadCrest(p0, p1, p2, p3, nF, nHi, col, [0, yLoA], [L, yLoB], [L, yHiB], [0, yHiA], aoLo, aoLo, aoHi, aoHi);

    const b3 = this.pt(f, 0, yHiA, 0), b2 = this.pt(f, L, yHiB, 0);
    const dyTop = yHiB - yHiA, topLen = Math.hypot(L, dyTop) || 1;
    const nTop = [-f.ux * (dyTop / topLen), L / topLen, -f.uz * (dyTop / topLen)];
    this.quad(p3, p2, b2, b3, nTop, col, [0, 0], [L, 0], [L, wOut], [0, wOut], aoHi, aoHi, aoHi * 0.94, aoHi * 0.94);

    if (wOut >= 0.055) {
      const b0 = this.pt(f, 0, yLoA, 0), b1 = this.pt(f, L, yLoB, 0);
      this.quad(b0, b1, p1, p0, [0, -1, 0], col, [0, 0], [L, 0], [L, wOut], [0, wOut], aoLo * 0.74, aoLo * 0.74, aoLo * 0.88, aoLo * 0.88);
    }
    if (!f.miterL) {
      const b0 = this.pt(f, 0, yLoA, -0.045), b3s = this.pt(f, 0, yHiA, -0.045);
      this.quad(b0, p0, p3, b3s, [-f.ux, 0, -f.uz], col, [0, yLoA], [wOut, yLoA], [wOut, yHiA], [0, yHiA], aoLo, aoLo, aoHi, aoHi);
    }
    if (!f.miterR) {
      const b1 = this.pt(f, L, yLoB, -0.045), b2s = this.pt(f, L, yHiB, -0.045);
      this.quad(p1, b1, b2s, p2, [f.ux, 0, f.uz], col, [0, yLoB], [wOut, yLoB], [wOut, yHiB], [0, yHiB], aoLo, aoLo, aoHi, aoHi);
    }
  }

  balcony(f, u0, u1, yFloor, depth, stoneCol, railStyle, seed01) {
    const span = u1 - u0;
    this.setMeta(PART.STONE, span, 0.16, seed01, 0, 0, 0);
    this.box(f, u0, u1, yFloor - 0.15, yFloor, 0, depth, stoneCol, 31, 0.80, 1.0);
    const nBrackets = Math.max(2, Math.min(6, Math.round(span / 2.2) + 1));
    for (let k = 0; k < nBrackets; k++) {
      const bu = nBrackets === 1 ? (u0 + u1) * 0.5 : lerp(u0 + 0.22, u1 - 0.22, k / (nBrackets - 1));
      this.box(f, bu - 0.07, bu + 0.07, yFloor - 0.44, yFloor - 0.15, 0, depth * 0.72, stoneCol, 1 | 2 | 4 | 16, 0.74, 0.88);
    }
    const rh = 0.98, rw = depth - 0.035;
    this.setMeta(PART.IRON, span, rh, seed01, railStyle, 0, 0);
    this.quad(
      this.pt(f, u0, yFloor, rw), this.pt(f, u1, yFloor, rw), this.pt(f, u1, yFloor + rh, rw), this.pt(f, u0, yFloor + rh, rw),
      [f.nx, 0, f.nz], stoneCol, [0, 0], [span, 0], [span, rh], [0, rh], 0.96, 0.96, 1, 1,
    );
    if (rw > 0.20) {
      this.setMeta(PART.IRON, rw, rh, seed01, railStyle, 0, 0);
      this.quad(
        this.pt(f, u0, yFloor, 0.02), this.pt(f, u0, yFloor, rw), this.pt(f, u0, yFloor + rh, rw), this.pt(f, u0, yFloor + rh, 0.02),
        [-f.ux, 0, -f.uz], stoneCol, [0, 0], [rw, 0], [rw, rh], [0, rh], 0.94, 0.96, 1, 0.98,
      );
      this.quad(
        this.pt(f, u1, yFloor, rw), this.pt(f, u1, yFloor, 0.02), this.pt(f, u1, yFloor + rh, 0.02), this.pt(f, u1, yFloor + rh, rw),
        [f.ux, 0, f.uz], stoneCol, [0, 0], [rw, 0], [rw, rh], [0, rh], 0.96, 0.94, 0.98, 1,
      );
    }
  }

  awning(f, u0, u1, yTop, seed01, pair) {
    const colA = hexLin(pair[0]);
    const striped = pair[0] !== pair[1] ? 1 : 0;
    const colBPack = packRgb15(...hexSrgb01(pair[1]));
    const out = 1.02, drop = 0.42, val = 0.19, slopeLen = Math.hypot(out, drop);
    const nSlope = [f.nx * (drop / slopeLen), out / slopeLen, f.nz * (drop / slopeLen)];
    this.setMeta(PART.AWNING, u1 - u0, slopeLen, seed01, striped, 0, colBPack);
    this.quad(
      this.pt(f, u0, yTop - drop, out), this.pt(f, u1, yTop - drop, out), this.pt(f, u1, yTop, 0.03), this.pt(f, u0, yTop, 0.03),
      nSlope, colA, [0, 0], [u1 - u0, 0], [u1 - u0, slopeLen], [0, slopeLen], 0.94, 0.94, 0.98, 0.98,
    );
    this.quad(
      this.pt(f, u0, yTop - drop - val, out), this.pt(f, u1, yTop - drop - val, out), this.pt(f, u1, yTop - drop, out), this.pt(f, u0, yTop - drop, out),
      [f.nx, 0, f.nz], colA, [0, 0], [u1 - u0, 0], [u1 - u0, val], [0, val], 0.90, 0.90, 0.96, 0.96,
    );
  }

  toBufferGeometry() {
    if (!this.idx.length) { return null; }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(this.pos, 3));
    g.setAttribute("normal", new THREE.Float32BufferAttribute(this.nrm, 3));
    g.setAttribute("color", new THREE.Float32BufferAttribute(this.col, 3));
    g.setAttribute("aFrontUv", new THREE.Float32BufferAttribute(this.uv, 2));
    g.setAttribute("aFrontPart", new THREE.Float32BufferAttribute(this.part, 4));
    g.setAttribute("aFrontStyle", new THREE.Float32BufferAttribute(this.style, 4));
    g.setAttribute("aFrontHouse", new THREE.Float32BufferAttribute(this.house, 4));
    g.setAttribute("aFrontRelief", new THREE.Float32BufferAttribute(this.relief, 2));
    const IndexArray = this.pos.length / 3 > 65535 ? Uint32Array : Uint16Array;
    g.setIndex(new THREE.BufferAttribute(new IndexArray(this.idx), 1));
    g.computeBoundingSphere();
    g.computeBoundingBox();
    const floats = this.pos.length + this.nrm.length + this.col.length + this.uv.length +
      this.part.length + this.style.length + this.house.length + this.relief.length;
    const bytes = floats * 4 + this.idx.length * IndexArray.BYTES_PER_ELEMENT;
    return { geometry: g, triangles: this.idx.length / 3, bytes };
  }
}

function parseBands(raw) {
  if (!Array.isArray(raw) || raw.length < 2) { return null; }
  if (Array.isArray(raw[0])) {
    const out = raw.filter((p) => Array.isArray(p) && p.length >= 2 && Number.isFinite(p[0]) && Number.isFinite(p[1]) && p[1] > p[0]);
    return out.length ? out : null;
  }
  const out = [];
  for (let i = 0; i + 1 < raw.length; i += 2) {
    if (Number.isFinite(raw[i]) && Number.isFinite(raw[i + 1]) && raw[i + 1] > raw[i]) {
      out.push([raw[i], raw[i + 1]]);
    }
  }
  return out.length ? out : null;
}

export function readFronts(def) {
  if (!def) { return []; }
  const kinds = Array.isArray(def.kinds) && def.kinds.length ? def.kinds : FRONT_KINDS;
  const src = Array.isArray(def) ? def : Array.isArray(def.rows) ? def.rows : [];
  if (!src.length) { return []; }

  const out = [];
  for (let i = 0; i < src.length; i++) {
    const r = src[i];
    let ax, az, bx, bz, y0a, y0b, y1, storeys, kindName, cr, cg, cb, seed;
    let bays = 0, u0 = 0, pitch = 0, winW = 0, groundDiff = 0, flags = 0, sure = 0, bands = null;
    if (Array.isArray(r)) {
      if (r.length < 10) { continue; }
      [ax, az, bx, bz, y0a, y0b, y1, storeys] = r;
      kindName = typeof r[8] === "string" ? r[8] : (kinds[r[8]] || "house");
      if (r.length >= 19 && Array.isArray(r[18])) {
        const hex = r[9] | 0;
        cr = (hex >> 16) & 255; cg = (hex >> 8) & 255; cb = hex & 255;
        seed = r[10] | 0;
        bays = r[11] | 0; u0 = +r[12]; pitch = +r[13]; winW = +r[14];
        groundDiff = r[15] | 0; flags = r[16] | 0; sure = (+r[17] || 0) / 100;
        bands = parseBands(r[18]);
      } else if (r.length >= 12) {
        cr = r[9]; cg = r[10]; cb = r[11];
        seed = r.length > 12 ? r[12] : (i * 251 + 17) & 0xfff;
      } else {
        const hex = r[9] | 0;
        cr = (hex >> 16) & 255; cg = (hex >> 8) & 255; cb = hex & 255;
        seed = r.length > 10 ? r[10] : (i * 251 + 17) & 0xfff;
      }
    } else if (r && typeof r === "object") {
      ({ ax, az, bx, bz, y1 } = r);
      y0a = Number.isFinite(r.y0a) ? r.y0a : r.y0;
      y0b = Number.isFinite(r.y0b) ? r.y0b : y0a;
      storeys = r.storeys ?? 3;
      kindName = r.kind || "house";
      const col = r.color || [190, 170, 145];
      [cr, cg, cb] = col;
      seed = r.seed ?? ((i * 251 + 17) & 0xfff);
      bays = r.bays | 0; u0 = +r.u0 || 0; pitch = +r.pitch || 0; winW = +r.winW || 0;
      groundDiff = r.groundDiff | 0; flags = r.flags | 0; sure = +r.sure || 0;
      bands = parseBands(r.bands);
    } else {
      continue;
    }
    if (![ax, az, bx, bz, y0a, y0b, y1, storeys, cr, cg, cb].every(Number.isFinite)) { continue; }
    const dx = bx - ax, dz = bz - az;
    const len = Math.hypot(dx, dz);
    if (len < 1.2 || y1 - Math.max(y0a, y0b) < 1.0) { continue; }
    const ux = dx / len, uz = dz / len, nx = -uz, nz = ux;
    const kind = Object.prototype.hasOwnProperty.call(KIND_CODE, kindName) ? kindName : "house";
    const y0Mid = 0.5 * (y0a + y0b);
    out.push({
      index: out.length,
      ax, az, bx, bz, ux, uz, nx, nz, len,
      y0a, y0b, y0Mid, y1,
      storeys: clamp(Math.round(storeys), 1, 10),
      kind, kindCode: KIND_CODE[kind],
      srgb: [clamp(cr, 0, 255), clamp(cg, 0, 255), clamp(cb, 0, 255)],
      color: [srgbToLin(cr), srgbToLin(cg), srgbToLin(cb)],
      seed: (seed | 0) & 0xfff,
      bays: bays > 0 ? bays : 0,
      u0: Number.isFinite(u0) ? u0 : 0,
      pitch: Number.isFinite(pitch) ? pitch : 0,
      winW: Number.isFinite(winW) ? winW : 0,
      groundDiff, flags, sure, bands,
      mx: 0.5 * (ax + bx), my: 0.5 * (y0Mid + y1), mz: 0.5 * (az + bz),
      miterL: null, miterR: null,
    });
  }

  const cell = 2.0, starts = new Map();
  const keyOf = (x, z) => `${Math.floor(x / cell)},${Math.floor(z / cell)}`;
  for (const f of out) {
    const k = keyOf(f.ax, f.az);
    if (!starts.has(k)) { starts.set(k, []); }
    starts.get(k).push(f);
  }
  for (const f of out) {
    const ci = Math.floor(f.bx / cell), cj = Math.floor(f.bz / cell);
    for (let di = -1; di <= 1; di++) {
      for (let dj = -1; dj <= 1; dj++) {
        const list = starts.get(`${ci + di},${cj + dj}`);
        if (!list) { continue; }
        for (const g of list) {
          if (g === f) { continue; }
          if (Math.hypot(f.bx - g.ax, f.bz - g.az) <= 0.045) {
            const denom = 1 + f.nx * g.nx + f.nz * g.nz;
            if (denom > 0.25) {
              const mx = (f.nx + g.nx) / denom, mz = (f.nz + g.nz) / denom;
              const ml = Math.hypot(mx, mz), cap = ml > 2.2 ? 2.2 / ml : 1;
              const dir = [mx * cap, mz * cap];
              f.miterR = dir;
              g.miterL = dir;
            }
          }
        }
      }
    }
  }
  return out;
}
