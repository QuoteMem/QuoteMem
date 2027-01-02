/* Trying pieces of the shop on a figure (real-shop-body.js measures and binds the mesh;
   real-shop-wear-cloth.js and real-shop-wear-things.js supply the forms). A form: place, fits(body),
   make(body, kit) → [{ geometry, limbs or bone, material }], covers(x, y, z, limb, body): what of
   the figure it hides, under: how far a garment stands off the body at the shoulder, the chest and
   the wrist (whatever goes over it gets that as kit.under, and kit.over(point, gap) moves a point
   out of the garment as it is), carry: how the arm holds it. A garment under a scarf (kit.scarf)
   leaves its collar out.

   extra: local pieces keyed by id, each a form, optionally with wearer and motion(mesh, body) → step(dt, drives).
     Its optional reset() releases any joints before the next pose or on removal.
   createWear({ goods, extra }) → { place(id), fits(id, wearer), ready(),
     put(person, id, wanted) → Promise: true once it is on, in place of what was there; false: it
       cannot be put on this figure; null: overtaken, or wanted() said no before the change,
     off(person, place), on(person) → [id], step(dt), dispose(),
     outdoors(person, out, bright, drives): whether the street's light falls on them or the hall's, and whether
     they sit in a car, where a bag is put down } */

import * as THREE from "./three.js";
import { breath, slices } from "./real-grow.js";
import { PIECES } from "./real-shop-goods.js";
import { AVATARS } from "./figure-cast.js";
import { bodyOf, shapeOf, follow, cover } from "./real-shop-body.js";
import { modeller } from "./real-shop-pieces.js";
import { CLOTH, nape, profileOf } from "./real-shop-wear-cloth.js";
import { THINGS } from "./real-shop-wear-things.js";
import { streetCloth } from "./real-shop-street.js";

const ORDER = ["garment", "neck", "feet", "hands", "wrist", "carry"];
const WANTS = Object.freeze({ "raincoat-small": "child", harness: "dog", strap: "any" });
const K_NEAR = 10, SOFT_R2 = 0.00048;
const { min, max, hypot, round, sqrt, tanh, exp, floor, atan2, acos, PI } = Math;
const clamp = (x, a = 0, b = 1) => min(b, max(a, x));
const ease = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };

const skinOf = (person) => person?.getObjectByProperty?.("isSkinnedMesh", true) ?? null;
const boneName = (bone) => bone.name.replace(/^Bip01_?/, "") || "root";

function kindOf(wearer) {
  if (wearer === "adult" || wearer === "child" || wearer === "dog") { return wearer; }
  if (typeof wearer === "string") {
    const found = AVATARS.find((a) => a.name === wearer);
    if (found) { return found.child ? "child" : "adult"; }
    return /dog|beagle|shepherd/i.test(wearer) ? "dog" : null;
  }
  if (wearer?.isObject3D) {
    const body = bodyOf(wearer), neck = body?.joint("Neck");
    if (THINGS.harness.fits(body)) { return "dog"; } // (by its tail: a model's names are its maker's)
    return neck ? (neck[1] < 1.32 ? "child" : "adult") : null;
  }
  if (wearer && typeof wearer === "object") {
    if (typeof wearer.wearer === "string") { return kindOf(wearer.wearer); }
    if (wearer.species === "dog") { return "dog"; }
    if (typeof wearer.child === "boolean") { return wearer.child ? "child" : "adult"; }
    if (wearer.person) { return kindOf(wearer.person); }
    if (typeof wearer.name === "string") { return kindOf(wearer.name); }
  }
  return null;
}

const RAYS = Array.from({ length: 16 }, (_, i) => {
  const y = 1 - (i + 0.5) / 8, r = sqrt(1 - y * y), a = i * 2.39996;
  return [r * Math.cos(a), y, r * Math.sin(a)];
});

async function bakeOpenness(o) {
  if (o.opened) { return; }
  o.opened = true;
  const p = o.p, idx = o.i, nor = o.n, col = o.c, vCount = p.length / 3;
  if (!vCount) { return; }
  let lx = 1e9, ly = 1e9, lz = 1e9, hx = -1e9, hy = -1e9, hz = -1e9;
  for (let i = 0; i < p.length; i += 3) {
    const x = p[i], y = p[i + 1], z = p[i + 2];
    if (x < lx) { lx = x; } if (x > hx) { hx = x; }
    if (y < ly) { ly = y; } if (y > hy) { hy = y; }
    if (z < lz) { lz = z; } if (z > hz) { hz = z; }
  }
  const sx = hx - lx, sy = hy - ly, sz = hz - lz;
  const cell = max(0.006, max(sx, sy, sz) / 44), inv = 1 / cell;
  const X = Math.ceil(sx * inv) + 1, Y = Math.ceil(sy * inv) + 1, Z = Math.ceil(sz * inv) + 1;
  const XY = X * Y, full = new Uint8Array(XY * Z);
  for (let t = 0; t < idx.length; t += 3) {
    if (t === o.free?.[0]) { t = o.free[1] - 3; continue; }
    const a = idx[t] * 3, b = idx[t + 1] * 3, d = idx[t + 2] * 3;
    const ax = p[a], ay = p[a + 1], az = p[a + 2];
    const bx = p[b] - ax, by = p[b + 1] - ay, bz = p[b + 2] - az;
    const dx = p[d] - ax, dy = p[d + 1] - ay, dz = p[d + 2] - az;
    const steps = Math.ceil(max(hypot(bx, by, bz), hypot(dx, dy, dz)) * inv) || 1, invS = 1 / steps;
    for (let i = 0; i <= steps; i++) {
      const fi = i * invS;
      for (let j = 0; j <= steps - i; j++) {
        const fj = j * invS;
        const gx = Math.floor((ax + bx * fi + dx * fj - lx) * inv);
        const gy = Math.floor((ay + by * fi + dy * fj - ly) * inv);
        const gz = Math.floor((az + bz * fi + dz * fj - lz) * inv);
        full[gz * XY + gy * X + gx] = 1;
      }
    }
  }
  const batch = 1200;
  await slices(Math.ceil(vCount / batch), 7, (b) => {
    const end = min(vCount, (b + 1) * batch);
    for (let v = b * batch; v < end; v++) {
      const v3 = v * 3, nx = nor[v3], ny = nor[v3 + 1], nz = nor[v3 + 2];
      const ox = p[v3] + nx * cell * 1.8, oy = p[v3 + 1] + ny * cell * 1.8, oz = p[v3 + 2] + nz * cell * 1.8;
      let sum = 0, all = 0;
      for (let r = 0; r < 16; r++) {
        const ray = RAYS[r], rx = ray[0], ry = ray[1], rz = ray[2];
        const w = rx * nx + ry * ny + rz * nz + 0.15;
        if (w <= 0) { continue; }
        all += w;
        let free = 1;
        for (let s = 0.4; s < 9; s *= 1.5) {
          const stepC = s * cell;
          const gx = Math.floor((ox + rx * stepC - lx) * inv);
          const gy = Math.floor((oy + ry * stepC - ly) * inv);
          const gz = Math.floor((oz + rz * stepC - lz) * inv);
          if (gx < 0 || gy < 0 || gz < 0 || gx >= X || gy >= Y || gz >= Z) { break; }
          if (full[gz * XY + gy * X + gx]) { free = min(1, s / 12); break; }
        }
        sum += w * free;
      }
      col[v * 4 + 3] = round(255 * (0.25 + 0.75 * (sum / (all || 1))));
    }
  });
  // One dark corner alone would cast a smudge over all the wide faces round it: none stays darker
  // than the second darkest of those beside it.
  const open = Uint8Array.from({ length: vCount }, (_, v) => col[v * 4 + 3]);
  const who = new Int32Array(vCount).fill(-1), dark = new Uint8Array(vCount).fill(255), second = dark.slice();
  const beside = (v, w) => {
    if (who[v] === w) { return; }
    if (open[w] < dark[v]) { second[v] = dark[v]; dark[v] = open[w]; who[v] = w; } else if (open[w] < second[v]) { second[v] = open[w]; }
  };
  for (let t = 0; t < idx.length; t++) { const a = idx[t], b = idx[t % 3 === 2 ? t - 2 : t + 1]; beside(a, b); beside(b, a); }
  for (let v = 0; v < vCount; v++) { col[v * 4 + 3] = max(open[v], second[v]); }
}

async function toArrays(raw) {
  if (!raw) { return null; }
  if (raw.p && raw.i) {
    await bakeOpenness(raw);
    const n = new Int8Array((raw.n.length / 3) * 4);
    for (let i = 0, j = 0; i < raw.n.length; i += 3, j += 4) {
      n[j] = round(raw.n[i] * 127); n[j + 1] = round(raw.n[i + 1] * 127); n[j + 2] = round(raw.n[i + 2] * 127);
    }
    return { position: new Float32Array(raw.p), normal: n, uv: new Float32Array(raw.t),
      color: new Uint8Array(raw.c), surf: new Uint8Array(raw.s), index: new Uint32Array(raw.i), stiff: raw.stiff, lies: raw.lies, ground: raw.ground };
  }
  if (raw.isBufferGeometry) {
    const g = raw, p = g.attributes.position, q = g.attributes.normal;
    const count = p.count, pos = new Float32Array(count * 3), nor = new Int8Array(count * 4);
    const uv = new Float32Array(count * 2), col = new Uint8Array(count * 4), surf = new Uint8Array(count * 4);
    const u = g.attributes.uv, c = g.attributes.color, s = g.attributes.surf;
    for (let i = 0; i < count; i++) {
      pos[i * 3] = p.getX(i); pos[i * 3 + 1] = p.getY(i); pos[i * 3 + 2] = p.getZ(i);
      if (q) {
        nor[i * 4] = round(q.getX(i) * 127); nor[i * 4 + 1] = round(q.getY(i) * 127);
        nor[i * 4 + 2] = round(q.getZ(i) * 127);
      } else { nor[i * 4 + 1] = 127; }
      if (u) { uv[i * 2] = u.getX(i); uv[i * 2 + 1] = u.getY(i); }
      if (c) {
        const sc = c.normalized || !(c.array instanceof Uint8Array) ? 255 : 1;
        const val = (k) => (c.itemSize > k ? round(c.getComponent(i, k) * sc) : 255);
        col.set([val(0), val(1), val(2), val(3)], i * 4);
      } else { col.set([255, 255, 255, 255], i * 4); }
      if (s) { surf.set([s.getX(i), s.getY(i), s.getZ(i), s.getW(i)], i * 4); }
      else { surf.set([9, 128, 0, 0], i * 4); }
    }
    const ix = g.index ? Uint32Array.from(g.index.array) : Uint32Array.from({ length: count }, (_, i) => i);
    const out = { position: pos, normal: nor, uv, color: col, surf, index: ix };
    if (g.attributes.skinWeight && g.attributes.skinIndex) {
      out.skinIndex = Uint8Array.from(g.attributes.skinIndex.array);
      out.skinWeight = Float32Array.from(g.attributes.skinWeight.array);
    }
    return out;
  }
  return { position: raw.position, normal: raw.normal, uv: raw.uv, color: raw.color,
    surf: raw.surf, index: raw.index, skinIndex: raw.skinIndex, skinWeight: raw.skinWeight };
}

/* The outside of a garment as distances from the middle of the chest, 64 ways round and 32 up. */
const ROUND = 64, UP = 32;
// how low a garment hangs over a point, all round
function hemOf(parts, body) {
  const [, hipY, hipZ] = body.joint("L_Thigh"), low = new Float32Array(ROUND).fill(9);
  const put = (x, y, z) => {
    if (y <= hipY + 0.1) {
      const n = floor((atan2(z - hipZ, x) / PI + 1) * ROUND / 2) % ROUND;
      low[n] = min(low[n], y);
    }
  };
  for (const { position: p, index } of parts) {
    for (let i = 0; i < index.length; i += 3) {
      const [a, b, c] = [index[i] * 3, index[i + 1] * 3, index[i + 2] * 3];
      for (let k = 0; k < 5; k++) {
        const t = k / 4;
        put(p[a] + (p[b] - p[a]) * t, p[a + 1] + (p[b + 1] - p[a + 1]) * t, p[a + 2] + (p[b + 2] - p[a + 2]) * t);
        put(p[b] + (p[c] - p[b]) * t, p[b + 1] + (p[c + 1] - p[b + 1]) * t, p[b + 2] + (p[c + 2] - p[b + 2]) * t);
      }
    }
  }
  if (Math.min(...low) < 9) {
    for (let n = 0; n < ROUND; n++) {
      if (low[n] < 9) { continue; }
      let l = 1, r = 1;
      while (l < ROUND && low[(n - l + ROUND) % ROUND] >= 9) { l++; }
      while (r < ROUND && low[(n + r) % ROUND] >= 9) { r++; }
      low[n] = (low[(n - l + ROUND) % ROUND] * r + low[(n + r) % ROUND] * l) / (l + r);
    }
  }
  return (x, z) => {
    const i = (atan2(z - hipZ, x) / PI + 1) * ROUND / 2 - 0.5, n = floor(i), at = (k) => low[(k + ROUND) % ROUND];
    return at(n) * (1 - i + n) + at(n + 1) * (i - n);
  };
}
function outsideOf(parts, body) {
  const [, y0] = body.joint("Spine2"), y = y0 - 0.03, z = body.girth(y, ["Spine1", "Spine2"])?.[4] ?? body.joint("Spine2")[2];
  let far = new Float32Array(ROUND * UP);
  for (const { position: p, index } of parts) {
    for (let i = 0; i < index.length; i += 3) {
      const [a, b, c] = [index[i] * 3, index[i + 1] * 3, index[i + 2] * 3];
      for (let k = 0; k < 15; k++) { // over the whole of the triangle
        const u = (k % 5) / 4, w = (1 - u) * floor(k / 5) / 2, v = 1 - u - w;
        const at = (o) => p[a + o] * u + p[b + o] * v + p[c + o] * w;
        const dx = at(0), dy = at(1) - y, dz = at(2) - z, r = hypot(dx, dy, dz) || 1e-6;
        const cell = min(UP - 1, floor(acos(dy / r) / PI * UP)) * ROUND + floor((atan2(dz, dx) / PI + 1) * ROUND / 2) % ROUND;
        if (r > far[cell]) { far[cell] = r; }
      }
    }
  }
  const cellOf = (list, j, i) => list[clamp(j, 0, UP - 1) * ROUND + (i + ROUND) % ROUND];
  far = far.map((r, n) => { // no dents between two folds
    const j = floor(n / ROUND), i = n % ROUND;
    return r && max(r, (cellOf(far, j, i - 1) + cellOf(far, j, i + 1)) / 2, (cellOf(far, j - 1, i) + cellOf(far, j + 1, i)) / 2);
  });
  const to = (side) => ([px, py, pz], gap = 0) => {
    const dy = py - y, dz = pz - z, r = hypot(px, dy, dz) || 1e-6;
    const j = acos(dy / r) / PI * UP - 0.5, i = (atan2(dz, px) / PI + 1) * ROUND / 2 - 0.5, j0 = floor(j), i0 = floor(i);
    const row = (n) => cellOf(far, n, i0) * (1 - i + i0) + cellOf(far, n, i0 + 1) * (i - i0);
    const k = side(1, (row(j0) * (1 - j + j0) + row(j0 + 1) * (j - j0) + gap) / r);
    return [px * k, y + dy * k, z + dz * k];
  };
  return Object.assign(to(max), { inside: to((one, k) => (k > 0.6 ? min(one, k) : one)) }); // (nothing hangs there: it stays)
}

/* How much of the figure's own leg goes with the thigh and with the calf, by height. */
const isOldTop = (c) => c === 1 || (c >= 3 && c <= 6);
function legShare(skirt, body, names, { skinIndex, skinWeight }) {
  const rows = 24, from = skirt.hipY + 0.05, tall = (from - skirt.kneeY + 0.1) / rows;
  const hasLegs = body.cloth.some((c) => c === 2 || c === 7);
  const sums = Array.from({ length: rows }, () => [0, 0, 0]);
  for (let i = 0; i < body.count; i++) {
    const n = floor((from - body.points[i * 3 + 1]) / tall);
    if (n < 0 || n >= rows || !/Pelvis|Spine$|Thigh|Calf/.test(body.limbs[i])) { continue; }
    if (hasLegs && isOldTop(body.cloth[i])) { continue; }
    sums[n][2]++;
    for (let q = 0; q < 4; q++) {
      const w = skinWeight.getComponent(i, q), name = names[skinIndex.getComponent(i, q)];
      if (/Thigh$/.test(name)) { sums[n][0] += w; } else if (/Calf$/.test(name)) { sums[n][1] += w; }
    }
  }
  let last = [0, 0];
  const share = sums.map(([thigh, calf, n]) => (last = n ? [thigh / n, calf / n] : last));
  return (y) => {
    const t = clamp((from - y) / tall - 0.5, 0, rows - 1.001), n = floor(t);
    return [0, 1].map((k) => share[n][k] * (1 - t + n) + share[n + 1][k] * (t - n));
  };
}

/* The nearest place on the figure's own legs: its triangles are large, so their corners alone do not
   tell how the cloth over them moves. Gives (x, y, z) → [three corners, their three shares]. */
function legsUnder(skirt, body, { index }) {
  const { points, limbs, cloth } = body, faces = [], xs = (at) => at.map((j) => points[j * 3]);
  const hasLegs = cloth.some((c) => c === 2 || c === 7);
  let joined = 9; // how far down one cloth goes round both legs
  const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
  for (let i = 0; i < index.count; i += 3) {
    const at = [0, 1, 2].map((k) => index.getX(i + k));
    if (!at.every((j) => /Pelvis|Spine$|Thigh|Calf/.test(limbs[j]) && points[j * 3 + 1] > skirt.kneeY - 0.3)) { continue; }
    if (hasLegs && at.some((j) => isOldTop(cloth[j]))) { continue; }
    [a, b, c].forEach((v, k) => v.fromArray(points, at[k] * 3));
    const face = new THREE.Triangle(a.clone(), b.clone(), c.clone()), mid = face.getMidpoint(new THREE.Vector3());
    if (Math.min(...xs(at)) < 0 && Math.max(...xs(at)) > 0) { joined = min(joined, mid.y); }
    if (face.getArea() > 1e-8) {
      const wide = max(mid.distanceTo(a), mid.distanceTo(b), mid.distanceTo(c));
      faces.push({ at, face, mid, out: face.getNormal(new THREE.Vector3()), wide });
    }
  }
  const p = new THREE.Vector3(), near = new THREE.Vector3(), share = new THREE.Vector3();
  return Object.assign((x, y, z) => {
    let least = Infinity, found = null, off = 0;
    p.set(x, y, z);
    for (const one of faces) {
      if (p.distanceTo(one.mid) - one.wide >= least) { continue; }
      const gap = one.face.closestPointToPoint(p, near).distanceTo(p);
      if (gap < least) { least = gap; found = one; one.face.getBarycoord(near, share); off = near.sub(p).dot(one.out); }
    }
    // cloth lies outside of it, whatever the measure of the trunk said
    return [found.at, share.toArray(), off > -0.012 && off < 0.04 ? found.out.clone().multiplyScalar(0.7 * (off + 0.012)) : null];
  }, { joined });
}

/* What lies on a cloth (a pocket, a belt, a button) goes with the faces of it that are under it: held
   to the body by itself it would dip into them wherever they bend. A button does
   not bend: all its corners are held alike, as the spot under its middle is. */
async function sew({ position, index, ground, lies = [], stiff }, at, by) {
  const face = new THREE.Triangle(), p = new THREE.Vector3(), near = new THREE.Vector3(), share = new THREE.Vector3();
  const box = new THREE.Box3(), ball = new THREE.Sphere(), set = (v, i) => v.fromArray(position, i * 3);
  const load = (t) => { set(face.a, index[t]); set(face.b, index[t + 1]); set(face.c, index[t + 2]); };
  const balls = [];
  for (let t = ground[0]; t < ground[1]; t += 3) {
    load(t); ball.setFromPoints([face.a, face.b, face.c]); balls.push([t, ball.center.clone(), ball.radius]);
  }
  let t = -1;
  const find = () => { // the face nearest to p, and its corners' shares in the spot there
    let least = Infinity; t = -1;
    for (const [one, middle, r] of under) {
      if (middle.distanceTo(p) - r >= least) { continue; }
      load(one);
      const gap = face.closestPointToPoint(p, near).distanceTo(p);
      if (gap < least) { least = gap; t = one; face.getBarycoord(near, share); }
    }
  };
  const there = () => { // how the cloth is held at that spot: [bone, weight] each
    const sum = new Map();
    share.toArray().forEach((s, k) => {
      const c = index[t + k] * 4;
      for (let q = 0; q < 4; q++) { if (by[c + q]) { sum.set(at[c + q], (sum.get(at[c + q]) ?? 0) + by[c + q] * s); } }
    });
    return [...sum].sort((a, b) => b[1] - a[1]).slice(0, 4);
  };
  const hold = (i, four) => {
    const all = four.reduce((s, [, w]) => s + w, 0);
    for (let q = 0; q < 4; q++) { at[i * 4 + q] = four[q]?.[0] ?? 0; by[i * 4 + q] = four[q] ? four[q][1] / all : 0; }
  };
  let under = [];
  const below = (from, to) => {
    box.makeEmpty();
    for (let i = from; i < to; i++) { box.expandByPoint(set(p, i)); }
    under = balls.filter(([, middle, r]) => box.distanceToPoint(middle) < r + 0.03);
  };
  for (const [from, to] of stiff) {
    below(from, to); box.getCenter(p); find();
    if (t >= 0) { const held = there(); for (let i = from; i < to; i++) { hold(i, held); } }
  }
  for (const [from, to] of lies) {
    await slices(Math.ceil((to - from) / 48), 8, (k) => {
      const a = from + k * 48, b = min(to, a + 48);
      below(a, b);
      for (let i = a; i < b; i++) { set(p, i); find(); if (t >= 0) { hold(i, there()); } }
    });
  }
}

async function skinPart(part, mesh, body, names) {
  const d = await toArrays(await part.geometry), n = d.position.length / 3;
  if (d.skinWeight && d.skinIndex) { return d; }
  const at = new Uint8Array(n * 4), by = new Float32Array(n * 4);
  if (part.bone) {
    const b = names.indexOf(part.bone);
    if (b < 0) { throw new Error("no such bone: " + part.bone); }
    for (let i = 0; i < n; i++) { at[i * 4] = b; by[i * 4] = 1; }
    return { ...d, skinIndex: at, skinWeight: by };
  }
  const wanted = new Set(part.limbs), withHead = wanted.has("Head"), near = [];
  for (let i = 0; i < body.count; i++) {
    if (wanted.has(body.limbs[i]) && (withHead || !body.head[i])) { near.push(i); }
  }
  if (!near.length) { throw new Error("no such limbs: " + part.limbs); }
  const baseShape = shapeOf(mesh); // (also while a garment covers a part of it)
  const { skinIndex, skinWeight } = baseShape.attributes, { points } = body;
  near.sort((a, b) => points[a * 3 + 1] - points[b * 3 + 1]);
  const mCount = near.length, npx = new Float32Array(mCount), npy = new Float32Array(mCount), npz = new Float32Array(mCount);
  const nIdx = new Uint8Array(mCount * 4), nWgt = new Float32Array(mCount * 4);
  for (let m = 0; m < mCount; m++) {
    const j = near[m];
    npx[m] = points[j * 3]; npy[m] = points[j * 3 + 1]; npz[m] = points[j * 3 + 2];
    for (let q = 0; q < 4; q++) {
      nIdx[m * 4 + q] = skinIndex.getComponent(j, q);
      nWgt[m * 4 + q] = skinWeight.getComponent(j, q);
    }
  }
  const bCount = names.length, acc = new Float64Array(bCount), touched = new Int32Array(bCount);
  const best = new Int32Array(K_NEAR), gaps = new Float64Array(K_NEAR);
  const skirt = part.skirt, bPelv = names.indexOf("Pelvis");
  const bLT = names.indexOf("L_Thigh"), bRT = names.indexOf("R_Thigh");
  const bLC = names.indexOf("L_Calf"), bRC = names.indexOf("R_Calf");
  const legAt = skirt && skirt.ankY === undefined && legsUnder(skirt, body, baseShape);
  const ownLeg = skirt && legShare(skirt, body, names, baseShape.attributes);
  const hipX = max(0.068, Math.abs(body.joint("L_Thigh")?.[0] ?? 0.088));
  const step = 1024;
  await slices(Math.ceil(n / step), 8, (s) => {
    const end = min(n, (s + 1) * step);
    for (let i = s * step; i < end; i++) {
      const x = d.position[i * 3], y = d.position[i * 3 + 1], z = d.position[i * 3 + 2];
      // A hem goes with the leg right under it on the sides, and smoothly with both legs across the middle.
      const low = skirt ? ease(skirt.hipY + 0.05, skirt.hipY - 0.05, y) : 0;
      const own = legAt ? low * ease(0.32 * hipX, 0.85 * hipX, Math.abs(x)) : 0, sk = low - own;
      let tLen = 0;
      const addW = (b, w) => { if (b >= 0 && w > 0) { if (acc[b] === 0) { touched[tLen++] = b; } acc[b] += w; } };
      if (own > 0.001) {
        const [at3, share] = legAt(x, y, z);
        at3.forEach((j, k) => {
          for (let q = 0; q < 4; q++) { addW(skinIndex.getComponent(j, q), skinWeight.getComponent(j, q) * share[k] * own); }
        });
      }
      if (low < 0.999) {
        gaps.fill(Infinity);
        let lo = 0, hi = mCount;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (npy[mid] < y - 0.22) { lo = mid + 1; } else { hi = mid; } }
        const startM = mCount - lo < K_NEAR ? 0 : lo;
        const limitY = startM === 0 ? Infinity : 0.22;
        for (let m = startM; m < mCount; m++) {
          const b = npy[m] - y;
          if (b > limitY) { break; }
          const a = npx[m] - x, c = npz[m] - z, dist = a * a + b * b + c * c;
          if (dist >= gaps[K_NEAR - 1]) { continue; }
          let k = K_NEAR - 1;
          for (; k && gaps[k - 1] > dist; k--) { gaps[k] = gaps[k - 1]; best[k] = best[k - 1]; }
          gaps[k] = dist; best[k] = m;
        }
        let wSum = 0;
        for (let k = 0; k < K_NEAR && gaps[k] < Infinity; k++) {
          const pull = 1 / (gaps[k] + SOFT_R2), base = best[k] * 4;
          wSum += (nWgt[base] + nWgt[base + 1] + nWgt[base + 2] + nWgt[base + 3]) * pull;
        }
        const scale = wSum > 0 ? (1 - low) / wSum : 0;
        if (scale > 0) {
          for (let k = 0; k < K_NEAR && gaps[k] < Infinity; k++) {
            const pull = (1 / (gaps[k] + SOFT_R2)) * scale, base = best[k] * 4;
            for (let q = 0; q < 4; q++) { addW(nIdx[base + q], nWgt[base + q] * pull); }
          }
        }
      }
      if (sk > 0.001 && bPelv >= 0 && bLT >= 0 && bRT >= 0) {
        const midThighY = skirt.hipY * 0.46 + skirt.kneeY * 0.54;
        const [thigh, shin] = ownLeg(y);
        const leg = min(0.99, max(ease(skirt.hipY + 0.02, midThighY, y), thigh + shin)), pelv = 1 - leg;
        const calf = skirt.ankY === undefined ? shin / max(1e-6, thigh + shin) : 0.8 * ease(skirt.kneeY, skirt.ankY, y);
        const span = hipX * (0.56 + calf);
        const left = 0.5 + 0.5 * tanh(x / span);
        addW(bPelv, sk * pelv);
        addW(bLT, sk * leg * (1 - calf) * left);
        addW(bRT, sk * leg * (1 - calf) * (1 - left));
        if (calf > 0) {
          addW(bLC, sk * leg * calf * left);
          addW(bRC, sk * leg * calf * (1 - left));
        }
      }
      // Top 4 bones by weight without sorting allocations.
      let sum = 0;
      for (let q = 0; q < 4 && q < tLen; q++) {
        let bestK = q;
        for (let m = q + 1; m < tLen; m++) { if (acc[touched[m]] > acc[touched[bestK]]) { bestK = m; } }
        const tmp = touched[q]; touched[q] = touched[bestK]; touched[bestK] = tmp;
        const b = touched[q]; at[i * 4 + q] = b; by[i * 4 + q] = acc[b]; sum += acc[b];
      }
      if (sum > 0) { for (let q = 0; q < 4 && q < tLen; q++) { by[i * 4 + q] /= sum; } }
      for (let m = 0; m < tLen; m++) { acc[touched[m]] = 0; }
    }
  });
  if (d.ground) { await sew(d, at, by); return { ...d, skinIndex: at, skinWeight: by }; }
  // A button goes with the cloth under it but does not bend: all its corners are held alike.
  for (const [from, to] of d.stiff ?? []) {
    const held = new Map();
    for (let c = from * 4; c < to * 4; c++) { if (by[c]) { held.set(at[c], (held.get(at[c]) ?? 0) + by[c]); } }
    const four = [...held].sort((a, b) => b[1] - a[1]).slice(0, 4), sum = four.reduce((s, [, w]) => s + w, 0);
    for (let i = from; i < to; i++) { for (let q = 0; q < 4; q++) { at[i * 4 + q] = four[q]?.[0] ?? 0; by[i * 4 + q] = four[q] ? four[q][1] / sum : 0; } }
  }
  return { ...d, skinIndex: at, skinWeight: by };
}

function mergeParts(list) {
  let verts = 0, indices = 0;
  for (const p of list) { verts += p.position.length / 3; indices += p.index.length; }
  const position = new Float32Array(verts * 3), normal = new Int8Array(verts * 4);
  const uv = new Float32Array(verts * 2), color = new Uint8Array(verts * 4), surf = new Uint8Array(verts * 4);
  const skinIndex = new Uint8Array(verts * 4), skinWeight = new Float32Array(verts * 4);
  const index = new Uint32Array(indices);
  let vOff = 0, iOff = 0;
  for (const p of list) {
    const n = p.position.length / 3;
    position.set(p.position, vOff * 3); normal.set(p.normal, vOff * 4); uv.set(p.uv, vOff * 2);
    color.set(p.color, vOff * 4); surf.set(p.surf, vOff * 4);
    skinIndex.set(p.skinIndex, vOff * 4); skinWeight.set(p.skinWeight, vOff * 4);
    for (let i = 0; i < p.index.length; i++) { index[iOff + i] = p.index[i] + vOff; }
    vOff += n; iOff += p.index.length;
  }
  return { position, normal, uv, color, surf, skinIndex, skinWeight, index, count: verts };
}

function buildGeometry(m) {
  const g = new THREE.BufferGeometry();
  const set = (name, arr, size, norm = false) => g.setAttribute(name, new THREE.BufferAttribute(arr, size, norm));
  set("position", m.position, 3); set("normal", m.normal, 4, true); set("uv", m.uv, 2);
  set("color", m.color, 4, true); set("surf", m.surf, 4);
  set("skinIndex", m.skinIndex, 4); set("skinWeight", m.skinWeight, 4);
  const lit = new Uint8Array(m.count * 4), aim = new Int8Array(m.count * 4);
  set("lit", lit, 4, true); set("aim", aim, 4, true);
  g.setIndex(new THREE.BufferAttribute(m.index, 1));
  return { geometry: g, lit32: new Uint32Array(lit.buffer), aim32: new Int32Array(aim.buffer) };
}

/* Scene light sampling for worn pieces ---- */

const sceneCache = new WeakMap();
const tmpPos = new THREE.Vector3(), tmpDir = new THREE.Vector3(), tmpTarget = new THREE.Vector3();

function scanScene(scene, now) {
  let info = sceneCache.get(scene);
  if (info && now - info.at < 250) { return info; }
  const lights = [], baked = [];
  scene.traverseVisible((o) => {
    if (o.isLight) { lights.push(o); }
    else if (o.isMesh && !o.isSkinnedMesh && !o.isInstancedMesh && o.material?.userData?.shop &&
        o.geometry?.attributes?.lit && o.geometry?.attributes?.aim) { baked.push(o); }
  });
  info = { at: now, lights, baked };
  sceneCache.set(scene, info);
  return info;
}

function sampleLight(person, fallbackScene) {
  let root = person;
  while (root.parent) { root = root.parent; }
  const scene = root.isScene ? root : fallbackScene;
  person.getWorldPosition(tmpPos);
  const px = tmpPos.x, py = tmpPos.y + 1.05, pz = tmpPos.z;
  if (!scene) { return { lit: [0.48, 0.43, 0.38, 0.35], aim: [0.22, 0.88, 0.42] }; }
  const { lights, baked } = scanScene(scene, performance.now());
  // Inside a baked shop room, read the baked light near the wearer so stands and clothes match.
  let bWeight = 0, bR = 0, bG = 0, bB = 0, bA = 0, aX = 0, aY = 0, aZ = 0;
  for (const o of baked) {
    const pos = o.geometry.attributes.position, lit = o.geometry.attributes.lit, aim = o.geometry.attributes.aim;
    const e = o.matrixWorld.elements, step = max(1, Math.floor(pos.count / 96));
    for (let i = 0; i < pos.count; i += step) {
      const lx = pos.getX(i), ly = pos.getY(i), lz = pos.getZ(i);
      const wx = e[0] * lx + e[4] * ly + e[8] * lz + e[12];
      const wy = e[1] * lx + e[5] * ly + e[9] * lz + e[13];
      const wz = e[2] * lx + e[6] * ly + e[10] * lz + e[14];
      const d2 = (wx - px) ** 2 + (wz - pz) ** 2 + ((wy - py) * 0.35) ** 2;
      if (d2 > 3.2) { continue; }
      const w = 1 / (d2 + 0.18), lr = lit.getX(i), lg = lit.getY(i), lb = lit.getZ(i), la = lit.getW(i);
      // Favour unshadowed samples over contact shadows under table legs.
      const boost = w * (0.3 + 2.5 * (lr + lg + lb));
      bWeight += boost; bR += lr * boost; bG += lg * boost; bB += lb * boost; bA += max(la, 0.32) * boost;
      aX += aim.getX(i) * boost; aY += aim.getY(i) * boost; aZ += aim.getZ(i) * boost;
    }
  }
  if (bWeight > 0.2) {
    const al = hypot(aX, aY, aZ) || 1;
    return { lit: [clamp(bR / bWeight), clamp(bG / bWeight), clamp(bB / bWeight), clamp(bA / bWeight, 0.12, 0.46)],
      aim: [aX / al, aY / al, aZ / al] };
  }
  // Outdoors or on a plain stage: match the lights and sky that fall on the wearer.
  let kr = 0, kg = 0, kb = 0, dx = 0, dy = 0.2, dz = 0.1;
  let amb = (scene.environment ? (scene.environmentIntensity ?? 0.8) : 0.35) * 0.36;
  let hr = 0.9, hg = 0.88, hb = 0.85;
  for (const l of lights) {
    const c = l.color, p = l.intensity ?? 1;
    if (p <= 0) { continue; }
    if (l.isDirectionalLight) {
      l.getWorldPosition(tmpDir);
      if (l.target) { l.target.getWorldPosition(tmpTarget); tmpDir.sub(tmpTarget); }
      if (tmpDir.lengthSq() < 1e-8) { tmpDir.set(0.3, 0.85, 0.4); } else { tmpDir.normalize(); }
      const e = p * 0.34;
      kr += c.r * e; kg += c.g * e; kb += c.b * e;
      dx += tmpDir.x * e; dy += tmpDir.y * e; dz += tmpDir.z * e;
    } else if (l.isHemisphereLight) {
      amb += p * 0.11;
      hr = 0.65 * c.r + 0.35 * l.groundColor.r;
      hg = 0.65 * c.g + 0.35 * l.groundColor.g;
      hb = 0.65 * c.b + 0.35 * l.groundColor.b;
    } else if (l.isAmbientLight) {
      amb += p * 0.14; hr = c.r; hg = c.g; hb = c.b;
    } else if (l.isPointLight || l.isSpotLight) {
      l.getWorldPosition(tmpDir);
      const vx = tmpDir.x - px, vy = tmpDir.y - py, vz = tmpDir.z - pz, dist = hypot(vx, vy, vz) || 1;
      if (l.distance > 0 && dist > l.distance) { continue; }
      const fall = l.distance > 0 ? clamp(1 - dist / l.distance) ** 2 : 1 / max(1, dist * dist * 0.35);
      const e = p * 0.32 * fall;
      kr += c.r * e; kg += c.g * e; kb += c.b * e;
      dx += (vx / dist) * e; dy += (vy / dist) * e; dz += (vz / dist) * e;
    }
  }
  if (kr + kg + kb < 0.08) {
    // Dusk or evening sky without direct sun: keep the sky's hue softly from above.
    const sky = amb * 0.55;
    kr += hr * sky; kg += hg * sky; kb += hb * sky; dy += 0.5;
  }
  const dl = hypot(dx, dy, dz) || 1;
  const enc = (e) => clamp(sqrt(max(0, e) / 4), 0, 1);
  return { lit: [enc(kr), enc(kg), enc(kb), clamp(amb, 0.05, 0.45)], aim: [dx / dl, dy / dl, dz / dl] };
}

function writeLight(item, lit, aim) {
  const l0 = round(clamp(lit[0]) * 255), l1 = round(clamp(lit[1]) * 255);
  const l2 = round(clamp(lit[2]) * 255), l3 = round(clamp(lit[3]) * 255);
  const packedL = (l0 | (l1 << 8) | (l2 << 16) | (l3 << 24)) >>> 0;
  const a0 = round(clamp(aim[0], -1, 1) * 127) & 255, a1 = round(clamp(aim[1], -1, 1) * 127) & 255;
  const a2 = round(clamp(aim[2], -1, 1) * 127) & 255;
  const packedA = a0 | (a1 << 8) | (a2 << 16);
  if (item.packedL !== packedL) {
    item.packedL = packedL; item.lit32.fill(packedL);
    item.geometry.attributes.lit.needsUpdate = true;
  }
  if (item.packedA !== packedA) {
    item.packedA = packedA; item.aim32.fill(packedA);
    item.geometry.attributes.aim.needsUpdate = true;
  }
}


// the arm hanging at the side, which the walk swings less with something in the hand
const HANG = {
  R_UpperArm: [-0.2, -1.14, -0.04], R_Forearm: [0, 0, -0.37], R_Hand: [1.3, 0.02, 0.05],
};

/* The arm that carries something: its turns come on top of whatever the clip made of the bones this
   frame, with a little lag, and grow and fade with weight (0 to 1). */
function carryRig(person, { joints, swing = 0.6, lag = 0.12 }, weight) {
  const e = new THREE.Euler(), q = new THREE.Quaternion();
  const turned = (a) => new THREE.Quaternion().setFromEuler(e.set(...a));
  const held = Object.entries(joints).map(([limb, turn]) => ({ limb, turn, bone: person.getObjectByName("Bip01_" + limb) }))
    .filter((j) => j.bone).map(({ limb, turn, bone }) => ({ bone, turn: turned(turn), hang: HANG[limb] && turned(HANG[limb]),
      base: bone.quaternion.clone(), lagged: null, out: new THREE.Quaternion() }));
  const rig = { weight, wanted: 1,
    step(dt) {
      rig.weight += (rig.wanted - rig.weight) * (1 - exp(-dt * 10));
      for (const j of held) {
        // a clip that stood still leaves our own turn on the bone
        if (!j.lagged || !j.bone.quaternion.equals(j.out)) { j.base.copy(j.bone.quaternion); }
        q.copy(j.base);
        if (j.hang) { q.copy(j.hang).slerp(j.base, swing); }
        if (j.lagged) { j.lagged.slerp(q, 1 - exp(-dt / lag)); } else { j.lagged = q.clone(); }
        j.out.copy(j.base).slerp(q.copy(j.lagged).multiply(j.turn), rig.weight);
        j.bone.quaternion.copy(j.out);
      }
      return rig.weight > 1e-3 || rig.wanted > 0;
    },
    drop() { for (const j of held) { if (j.lagged && j.bone.quaternion.equals(j.out)) { j.bone.quaternion.copy(j.base); } } },
  };
  return rig;
}

export function createWear({ goods, extra = {} } = {}) {
  const forms = new Map(Object.entries({ ...CLOTH, ...THINGS }));
  const local = new Map(), piece = id => PIECES[id] ?? local.get(id);
  const extend = list => {
    for (const [id, form] of Object.entries(list)) { forms.set(id, form); local.set(id, { form: id }); }
  };
  extend(extra);
  const worn = new Map(); // person → Map(place → { seq, making, active })
  const lightAt = new WeakMap(); // person → where the light on it was read last, and that light
  const templates = new WeakMap(); // body → Map(key → [{ material, merged }])
  const rigs = new Map(); // person → the arm that carries something
  const street = new Map(); // person in the street → what their pieces are drawn with there
  const driving = new WeakSet(); // who sits in a car: what they carry is put down meanwhile
  const kept = goods?.hold?.(); // (the cloths stay while somebody has them on, also without the hall)
  let over = false, stepped = false, wearMain = null, tier = "high";

  function ensureMaterial() {
    if (wearMain) { return wearMain; }
    const probe = goods?.make?.("scarf-silk-blue");
    if (probe) {
      const tris = (probe.geometry?.index?.count ?? 9999) / 3;
      if (tris > 100 && tris < 1500) { tier = "low"; }
      const pm = probe.material;
      if (pm.isShaderMaterial) {
        wearMain = new THREE.ShaderMaterial({
          name: "ShopWear", vertexShader: pm.vertexShader, fragmentShader: pm.fragmentShader,
          uniforms: { ...pm.uniforms }, side: pm.side, transparent: false, depthWrite: true, toneMapped: false,
        });
        wearMain.defaultAttributeValues = { ...pm.defaultAttributeValues };
      } else {
        wearMain = pm.clone();
      }
      wearMain.userData = {};
      probe.userData?.dispose?.();
    } else if (goods?.surface) {
      wearMain = goods.surface("wool").clone();
      wearMain.userData = {};
    } else {
      wearMain = new THREE.MeshBasicMaterial();
    }
    return wearMain;
  }

  const loading = Promise.resolve(goods?.ready).catch(() => null).then(ensureMaterial);

  function place(id) {
    const p = piece(id);
    if (!p) { return null; }
    return forms.get(p.form)?.place ?? null;
  }

  function fits(id, wearer) {
    const p = piece(id), form = p && forms.get(p.form);
    if (!form) { return false; }
    const kind = kindOf(wearer), want = form.wearer || WANTS[p.form] || "adult";
    if (!(want === "any" ? kind === "adult" || kind === "child" : kind === want)) { return false; }
    return form.fits ? Boolean(form.fits(wearer?.isObject3D ? bodyOf(wearer) : null, wearer)) : true;
  }

  function slotOf(person, at) {
    let slots = worn.get(person);
    if (!slots) { slots = new Map(); worn.set(person, slots); }
    let slot = slots.get(at);
    if (!slot) { slot = { seq: 0, making: 0, active: null }; slots.set(at, slot); }
    return slot;
  }

  function freeActive(entry) {
    if (!entry) { return; }
    entry.move?.reset?.();
    entry.undoCover?.();
    for (const item of entry.items) {
      item.mesh.removeFromParent();
      item.outside?.dispose();
      item.geometry.dispose();
    }
  }

  async function cutFor(person, name, beside, going) { // null: not wanted any more
    const form = forms.get(name), mesh = skinOf(person), body = bodyOf(person);
    const key = [tier, name, beside].join(":");
    let byBody = templates.get(body);
    if (!byBody) { byBody = new Map(); templates.set(body, byBody); }
    let groups = byBody.get(key);
    if (!groups) {
      const q = tier === "low" ? 0.52 : 1, names = mesh.skeleton.bones.map(boneName);
      const under = forms.get(beside)?.under;
      const below = under && await cutFor(person, beside, form.place === "neck" ? "scarf" : "", going);
      await breath();
      if (below === null || !going()) { return null; }
      const over = below ? below.outside : (at) => at;
      const kit = { tier, low: tier === "low", q, form: name, under, over, scarf: beside === "scarf",
        person, goods, THREE, profileOf, surface: goods?.surface, materials: goods?.materials,
        modeller: (qv = q) => modeller(qv), finish: (k) => toArrays(k.out || k) };
      const rawParts = await form.make(body, kit);
      const byMat = new Map(), trunk = [];
      for (const part of rawParts || []) {
        if (!part?.geometry) { continue; }
        await breath();
        if (!going()) { return null; }
        const skinned = await skinPart(part, mesh, body, names);
        if (under === undefined && form.under && part.limbs?.includes("Neck")) { trunk.push(skinned); }
        const mat = part.material || null;
        if (!byMat.has(mat)) { byMat.set(mat, []); }
        byMat.get(mat).push(skinned);
      }
      groups = [...byMat.entries()].map(([mat, list]) => ({ mat, merged: mergeParts(list) }));
      await breath();
      if (form.under) { groups.outside = outsideOf(trunk, body); groups.hem = hemOf(trunk, body); }
      byBody.set(key, groups);
    }
    return groups;
  }
  async function buildFor(person, form, beside, going) {
    const main = ensureMaterial(), groups = await cutFor(person, form, beside, going);
    return groups && Object.assign(
      groups.map(({ mat, merged }) => ({ mat: mat || main, ...buildGeometry(merged) })),
      { hem: groups.hem, inside: groups.outside?.inside },
    );
  }

  // what a piece is cut to besides the body: the garment under it, for a garment the scarf over it
  function besideOf(person, at) {
    const wears = (place) => piece(worn.get(person)?.get(place)?.active?.id)?.form;
    return at === "garment" ? wears("neck") ? "scarf" : "" : at === "feet" ? "" : wears("garment") ?? "";
  }
  // a piece is made anew when that changes
  async function refit(person) {
    for (const [at, { active, making }] of worn.get(person) ?? []) {
      if (active && !making && active.beside !== besideOf(person, at)) { await put(person, active.id); }
    }
  }
  function hold(person, carry) {
    const old = rigs.get(person);
    if (!carry) { if (old) { old.wanted = 0; } return; }
    old?.drop();
    const rig = carryRig(person, carry, stepped ? old?.weight ?? 0 : 1);
    rigs.set(person, rig);
    if (!stepped) { rig.step(0); }
  }

  async function put(person, id, wanted = () => true) {
    if (over || !person?.isObject3D) { return false; }
    const p = piece(id);
    if (!p) { return false; }
    if (!fits(id, person)) { return false; }
    const form = forms.get(p.form), at = form.place, slot = slotOf(person, at), token = ++slot.seq;
    const beside = besideOf(person, at);
    if (slot.active?.id === id && slot.active.beside === beside) { return true; }
    const going = () => !over && slot.seq === token && wanted();
    let built = null;
    slot.making += 1;
    try {
      await loading;
      built = going() ? await buildFor(person, p.form, beside, going) : null;
      await breath(); // (what the figure hides is worked out in a task of its own)
    } catch (err) {
      if (!going()) { return null; }
      console.warn("wear failed for " + id, err); return false;
    } finally { slot.making -= 1; }
    if (!built?.length || !going()) {
      built?.forEach((b) => b.geometry.dispose());
      return built?.length === 0 ? false : null;
    }
    const skin = skinOf(person), body = bodyOf(person);
    const state = { id, person, beside, undoCover: null, items: [], lit: null, aim: null, seeded: false };
    const snap = (scene) => {
      const target = sampleLight(person, scene);
      state.lit = [...target.lit]; state.aim = [...target.aim]; state.seeded = true;
      for (const item of state.items) { writeLight(item, state.lit, state.aim); }
    };
    for (const b of built) {
      const piece = follow(person, b.geometry, b.mat);
      if (form.motion) { state.move = form.motion(piece, body); }
      piece.castShadow = skin.castShadow;
      piece.receiveShadow = skin.receiveShadow;
      const item = { mesh: piece, indoors: b.mat, geometry: b.geometry, lit32: b.lit32, aim32: b.aim32, packedL: -1, packedA: 1e9 };
      if (form.trim) { item.outside = form.trim(streetCloth(mainUniforms())); }
      piece.onBeforeRender = (_r, sc) => { if (!state.seeded) { snap(sc); } };
      state.items.push(item);
    }
    snap(null);
    state.seeded = Boolean(person.parent);
    if (form.covers || form.tuck) {
      const { hem, inside } = built, deep = hem ? 0.4 * body.joint("L_Thigh")[0] : 0;
      const legs = /Spine$|Pelvis|Thigh|Calf/, neck = hem && nape(body);
      // under a scarf a shirt has no collar
      const top = at === "garment" && beside ? body.joint("Neck")[1] - 0.05 : 9, trunk = /Spine\d|Neck|Clavicle|^Head$/;
      const covers = (x, y, z, limb) => form.covers?.(x, y, z, limb, body) || (y > top && trunk.test(limb));
      // the legs end inside the hem, drawn in there like the wrists in a cuff, and what shows of a
      // shirt lies behind the lapels without its collar reaching round the neck
      state.undoCover = cover(person, covers, hem ? {
        neck, tuck: form.tuck,
        above: (x, y, z, limb) => (legs.test(limb) ? y - hem(x, z) - deep
          : trunk.test(limb) ? neck.cut(y, z, Boolean(beside)) : -1),
        into: (x, y, z, limb) => (trunk.test(limb) ? inside([x, y, z], -0.01) : null),
        inward: (x, y, z, limb) => (legs.test(limb) ? deep * ease(-0.8 * deep, 0.8 * deep, y - hem(x, z))
          : /Arm|Forearm|Hand/.test(limb) && covers(x, y, z, limb) ? 0.3 * deep : 0) } : { tuck: form.tuck });
    }
    const prev = slot.active;
    slot.active = state;
    drawn(person);
    if (at === "garment" || at === "head") {
      const slots = worn.get(person);
      slots.get("garment")?.active?.move?.hat?.(Boolean(slots.get("head")?.active));
    }
    freeActive(prev);
    if (at === "carry" && !(prev?.id === id && rigs.has(person))) { hold(person, form.carry); }
    await refit(person);
    return true;
  }

  const mainUniforms = () => ensureMaterial().uniforms ?? {};
  function drawn(person) {
    const cloth = street.get(person);
    for (const [at, { active }] of worn.get(person) ?? []) {
      for (const { mesh, indoors, outside } of active?.items ?? []) {
        if (outside && cloth) { outside.color = cloth.color; }
        mesh.material = cloth ? outside ?? cloth : indoors;
        mesh.visible = at !== "carry" || !driving.has(person);
      }
    }
  }
  // out of the shop or back in it; bright: 1, or less for somebody who is dimmed in the picture
  function outdoors(person, out, bright = 1, drives = false) {
    if (driving.has(person) !== drives) { driving[drives ? "add" : "delete"](person); drawn(person); }
    let cloth = street.get(person);
    if (Boolean(cloth) !== out) {
      if (out) { cloth = streetCloth(mainUniforms()); street.set(person, cloth); }
      else { cloth.dispose(); street.delete(person); }
      drawn(person);
    }
    if (out) { cloth.color.setScalar(bright); }
  }

  function clearSlot(person, slots, at) {
    const slot = slots.get(at);
    if (!slot) { return; }
    slot.seq += 1;
    freeActive(slot.active);
    slot.active = null;
    slots.delete(at);
    if (at === "head") { slots.get("garment")?.active?.move?.hat?.(false); }
    if (at === "carry") { hold(person, null); }
  }

  function dropRig(person) {
    if (rigs.get(person)?.wanted) { return; }
    rigs.get(person)?.drop();
    rigs.delete(person);
  }

  function off(person, at) {
    const slots = worn.get(person);
    if (!slots) { return; }
    if (at == null) {
      for (const k of [...slots.keys()]) { clearSlot(person, slots, k); }
    } else {
      clearSlot(person, slots, at);
      refit(person);
    }
    if (!slots.size) { worn.delete(person); street.get(person)?.dispose(); street.delete(person); }
    if (!stepped) { dropRig(person); }
  }

  function on(person) {
    const slots = worn.get(person);
    if (!slots) { return []; }
    const list = [];
    for (const k of ORDER) { const id = slots.get(k)?.active?.id; if (id) { list.push(id); } }
    for (const [k, s] of slots) { if (!ORDER.includes(k) && s.active?.id) { list.push(s.active.id); } }
    return list;
  }

  function lightOn(person) { // read anew where the person has moved, or when the scene is looked over
    let scene = person;
    while (scene.parent) { scene = scene.parent; }
    const info = scene.isScene ? scanScene(scene, performance.now()) : null, last = lightAt.get(person);
    person.getWorldPosition(tmpPos);
    if (info && last?.info === info && last.at.distanceToSquared(tmpPos) < 0.0064) { return last.light; }
    const at = tmpPos.clone(), light = sampleLight(person, null);
    lightAt.set(person, { info, at, light });
    return light;
  }

  function step(dt = 0.016) { // after the figures' own animation
    if (over) { return; }
    stepped = true;
    for (const slots of worn.values()) { for (const { active } of slots.values()) { active?.move?.reset?.(); } }
    for (const [person, rig] of [...rigs]) { if (!rig.step(dt)) { dropRig(person); } }
    const k = clamp(1 - exp(-max(0, dt) * 5), 0.02, 1);
    for (const [person, slots] of worn) {
      for (const { active } of slots.values()) { active?.move?.(dt, driving.has(person)); }
      if (street.has(person)) { continue; } // (the street's own light falls on them)
      let target = null;
      for (const slot of slots.values()) {
        const s = slot.active;
        if (!s) { continue; }
        target ??= lightOn(person);
        if (!s.lit) { s.lit = [...target.lit]; s.aim = [...target.aim]; }
        else {
          for (let i = 0; i < 4; i++) { s.lit[i] += (target.lit[i] - s.lit[i]) * k; }
          for (let i = 0; i < 3; i++) { s.aim[i] += (target.aim[i] - s.aim[i]) * k; }
          const al = hypot(s.aim[0], s.aim[1], s.aim[2]) || 1;
          s.aim[0] /= al; s.aim[1] /= al; s.aim[2] /= al;
        }
        for (const item of s.items) { writeLight(item, s.lit, s.aim); }
      }
    }
  }

  function dispose() {
    if (over) { return; }
    over = true;
    for (const person of [...worn.keys()]) { off(person); }
    rigs.forEach((rig) => rig.drop());
    rigs.clear();
    wearMain?.dispose?.();
    wearMain = null;
    kept?.close();
  }

  return { extend, place, fits, ready: () => loading, put, off, on, outdoors, step, dispose };
}
