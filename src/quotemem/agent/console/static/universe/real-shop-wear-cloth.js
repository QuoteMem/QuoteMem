/* The twelve cloth forms of the shop, tailored to each figure's measured body (real-shop-wear.js).
   Order: coat, blazer, raincoat, puffer, shirt, knit, lounge, linen, gown, scarf, square, raincoat-small. */

import { spline, modeller, normal, level, drape } from "./real-shop-pieces.js";

const { PI, sin, cos, abs, min, max, hypot, floor, round, sign } = Math;
const TAU = 2 * PI;
const SIDES = [1, -1];
const mix = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => min(b, max(a, x));
const ease = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const bell = (x, c, w) => Math.exp(-(((x - c) / w) ** 2));
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const sub = (a, b) => add(a, b, -1);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const long = (a) => hypot(a[0], a[1], a[2]);
const unit = (a) => { const l = long(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const lerp = (a, b, t) => a.map((x, i) => mix(x, b[i], t));
const pow = (c, k) => sign(c) * abs(c) ** k;
const oval = (u, a, b, k = 1) => [a * pow(cos(u * TAU), k), b * pow(sin(u * TAU), k)];
const wave = (x, s = 0) => (sin(x * 1.7 + s) + sin(x * 2.9 + s * 2.3) + sin(x * 5.3 + s * 4.1)) / 3;
const count = (n, f) => Array.from({ length: n }, (_, i) => f(i));

/* The cloth S of a garment as a mesh of nu by nv, and what lies on it. → On(u, v), where such a thing
   goes: on S, or on the mesh where that, straight across a hollow, stands out from S. across, rows: as
   many steps as it has columns and rows. */
function ground(k, nu, nv, S, o) {
  const { out } = k, from = out.p.length, tri = out.i.length, get = (list, i, j) => {
    const a = from + 3 * (j * (nu + 1) + i);
    return [list[a], list[a + 1], list[a + 2]];
  };
  k.skin(nu, nv, S, o);
  out.ground = [tri, tri + nu * nv * 6];
  const On = (u, v) => {
    const p = S(u, v), x = clamp(u) * nu, y = clamp(v) * nv, i = min(floor(x), nu - 1), j = min(floor(y), nv - 1);
    const f = x - i, g = y - j, [b, c] = f > g ? [1, 0] : [0, 1], spot = (list) => {
      const q = get(list, i + b, j + c);
      return add(lerp(get(list, i, j), q, max(f, g)), sub(get(list, i + 1, j + 1), q), min(f, g));
    };
    const way = unit(spot(out.n));
    return add(p, way, max(0, dot(sub(spot(out.p), p), way)));
  };
  return Object.assign(On, { smooth: S, across: nu / k.q, rows: nv / k.q });
}
// What fn makes lies on that cloth and moves as it does (real-shop-wear.js); free: it darkens nothing around it.
function lie(k, fn, free) {
  const { out } = k, from = out.p.length / 3, tri = out.i.length;
  fn();
  (out.lies ??= []).push([from, out.p.length / 3]);
  if (free) { out.free = [tri, out.i.length]; }
}

// from (u, v), x metres round and y metres down along the skin
function step(S, u, v, x, y) {
  for (let i = 0; i < 5; i++) {
    const a = min(u, 0.99), b = min(v, 0.99), p = S(a, b);
    u = clamp(u + x / 500 / (long(sub(S(a + 0.01, b), p)) + 1e-5));
    v = clamp(v + y / 500 / (long(sub(S(a, b + 0.01), p)) + 1e-5));
  }
  return [u, v];
}

/* A collar along the upper edge of S, folded over (still: standing). low: how far down it follows
   the lapels in front, either one (the fronts overlap, so these differ). */
function collar(k, S, { low, tall = 0.032, fall = 0.042, end, still, cut = 0.008 }) {
  const q = low ? 0.17 : 0, c0 = low ? 0 : cut, nu = k.r(28);
  const rows = count(nu + 1, (i) => {
    const e = i / nu, m = min(e, 1 - e), g = e < 0.5 ? 0 : 1;
    const at = m < q ? [g, low[g] * (1 - m / q)] : [mix(c0, 1 - c0, (e - q) / (1 - 2 * q)), 0];
    const back = low ? ease(0.03, 0.36, m) : ease(0.02, 0.22, m);
    const way = lerp([end[0] * (g ? -1 : 1), end[1]], [0, fall], back);
    const p = S(...at), to = step(S, ...at, ...way), n0 = normal(S, ...at), n = normal(S, ...to);
    const T = tall * (still ? mix(0.78, 1, back) : mix(low ? 0.28 : 0.56, 1, back));
    const out0 = unit([n0[0], 0, n0[2]]);
    const up = unit(add([0, 1, 0], out0, low ? mix(0.18, -0.14, ease(0.04, 0.22, m)) : -0.1));
    const P = (y, z) => add(add(p, up, T * y), out0, z);
    const d = add(S(...to), n, 0.0024 + (1 - k.q) * 0.0014 + (low ? (0.0032 + (1 - k.q) * 0.0035) * (1 - back) : 0)); // (over the lapel's top)
    return spline(still
      ? [P(-0.08, 0.001), P(0.35, 0.0045), P(0.82, 0.0035), P(1, 0), P(0.8, -0.004), P(0.1, -0.004)]
      : [p, P(0.58, 0.0005), P(1, 0.0018), P(0.92, 0.0055), add(lerp(P(0.52, 0), d, 0.66), n, 0.0042 + (1 - k.q) * 0.005), d]);
  });
  return k.skin(nu, max(6, k.s(8)), (u, v, i) => rows[i](v),
    { thick: still ? 0 : 0.0024, flip: still ? -1 : 1 });
}

const UPPER_LIMBS = ["Neck", "Spine2", "Spine1", "Spine", "Pelvis", "L_Clavicle", "R_Clavicle", "L_UpperArm", "R_UpperArm"];
const TORSO_CUT = ["Neck", "Spine2", "Spine1", "Spine", "Pelvis", "L_Clavicle", "R_Clavicle", "L_Thigh", "R_Thigh"];
const armLimbs = (s) => {
  const p = s > 0 ? "L_" : "R_";
  return ["Neck", "Spine2", "Spine1", p + "Clavicle", p + "UpperArm", p + "Forearm"];
};
const legLimbs = (s) => ["Pelvis", "Spine", (s > 0 ? "L_" : "R_") + "Thigh", (s > 0 ? "L_" : "R_") + "Calf"];
const isTopCloth = (c) => c === 1 || (c >= 3 && c <= 6);
const isLegCloth = (c) => c === 2 || c === 7;
const posKey = (x, y, z) => (round(x * 4000) * 73856093) ^ (round(y * 4000) * 19349663) ^ (round(z * 4000) * 83492791);

const profiles = new WeakMap();

/* Anatomical profile of a figure, measured once per figure shape ---- */

export function profileOf(body) {
  if (profiles.has(body)) { return profiles.get(body); }
  const J = (n) => body.joint(n), sym = (l, r) => {
    const a = J(l), b = J(r);
    return [(abs(a[0]) + abs(b[0])) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
  };
  const neck = [0, J("Neck")[1], J("Neck")[2]], head = [0, J("Head")[1], J("Head")[2]];
  const sp2 = [0, J("Spine2")[1], J("Spine2")[2]], sp1 = [0, J("Spine1")[1], J("Spine1")[2]];
  const sp0 = [0, J("Spine")[1], J("Spine")[2]], pelv = [0, J("Pelvis")[1], J("Pelvis")[2]];
  const clav = sym("L_Clavicle", "R_Clavicle"), sh = sym("L_UpperArm", "R_UpperArm");
  const el = sym("L_Forearm", "R_Forearm"), wr = sym("L_Hand", "R_Hand");
  const hip = sym("L_Thigh", "R_Thigh"), knee = sym("L_Calf", "R_Calf"), ank = sym("L_Foot", "R_Foot");
  const toe = J("L_Toe0") ? sym("L_Toe0", "R_Toe0") : add(ank, [0, 0, 0.12]);
  const U = neck[1] - ank[1], S = U / 1.38;

  let hasLegsCloth = false, bareCalfHi = -9, bareCalfLo = 9, legClothLo = 9;
  let bareForeLo = 9, bareForeHi = -9, topArmHi = -9, ribX = sh[0] * 0.76;
  let shoeTopY = ank[1] * 0.65;
  let minBackHeadY = head[1], throatFrontZ = neck[2] + 0.05 * S, neckBackZ = neck[2] - 0.045 * S, neckHalfX = 0.052 * S;
  const waist = new Float64Array(8).fill(-9); // the trousers' upper edge, all round
  const { points, limbs, cloth, head: isHead } = body;
  const dUp = sub(el, sh), lUp2 = dot(dUp, dUp) || 1, dFo = sub(wr, el), lFo2 = dot(dFo, dFo) || 1;
  // where nothing marks the clothes: what hangs together with an upper arm but has no fingers
  const sewn = new Set();
  if (!cloth.some(isTopCloth)) {
    limbs.forEach((l, i) => { if (/UpperArm/.test(l)) { sewn.add(body.island(i)); } });
    limbs.forEach((l, i) => { if (/Finger/.test(l)) { sewn.delete(body.island(i)); } });
  }
  const vCloth = new Uint8Array(body.count);
  const clothMap = new Map(), armPts = [], legPts = [], legClothPts = [], headBib = [], throat = [];
  let neckSkinHits = 0, neckXMax = 0.046 * S, neckZF = -9, neckZB = 9;
  for (let i = 0; i < body.count; i++) {
    const x = points[i * 3], y = points[i * 3 + 1], z = points[i * 3 + 2], l = limbs[i];
    const c = cloth[i] || (!isHead[i] && sewn.has(body.island(i)) ? 1 : 0);
    vCloth[i] = c;
    if (isHead[i]) {
      if (isHead[i] === 1 && y > clav[1] + 0.02 * S && y < head[1] - 0.008 * S && abs(x) < 0.075 * S && z > neck[2] - 0.075 * S) {
        throat.push([x, y, z]);
        if (y < head[1] - 0.026 * S && z < neck[2] + 0.095 * S) {
          neckSkinHits++;
          if (abs(x) > neckXMax && abs(x) < 0.068 * S) { neckXMax = abs(x); }
          if (z > neckZF) { neckZF = z; }
          if (z < neckZB) { neckZB = z; }
        }
        if (z < neck[2] - 0.015 * S && abs(x) < 0.045 * S && y < minBackHeadY) { minBackHeadY = y; }
      }
      // What of a headcloth hangs in front stays there, and a garment goes over it (nape draws in the rest).
      if (y < neck[1] - 0.01 * S && y > sp2[1] - 0.06 * S && abs(x) < 0.048 * S && z > neck[2]) {
        headBib.push([abs(x), y, z]);
      }
      continue;
    }
    const k = posKey(x, y, z);
    if (!clothMap.has(k) || c > clothMap.get(k)) { clothMap.set(k, c); }
    if ((l === "Spine2" || l === "Spine1") && y > sp1[1] && y < sh[1] - 0.02 * S && abs(x) < sh[0] - 0.01 * S) {
      if (abs(x) > ribX) { ribX = abs(x); }
    }
    if (isLegCloth(c)) {
      hasLegsCloth = true;
      if (y < sp0[1] + 0.04 * S) { legClothPts.push([abs(x), y, z]); }
      const side = floor((Math.atan2(z - pelv[2], x) / TAU + 1) * 8) % 8;
      waist[side] = max(waist[side], y);
      if (/Thigh|Calf|Foot/.test(l) && y < legClothLo) { legClothLo = y; }
    }
    if (isTopCloth(c) && (l === "L_UpperArm" || l === "R_UpperArm" || l === "L_Forearm" || l === "R_Forearm")) {
      const t = dot([abs(x) - sh[0], y - sh[1], z - sh[2]], sub(wr, sh)) / (dot(sub(wr, sh), sub(wr, sh)) || 1);
      if (t > topArmHi) { topArmHi = t; }
    }
    if (/^L_(UpperArm|Forearm|Hand)$/.test(l)) {
      const tUp = dot([x - sh[0], y - sh[1], z - sh[2]], dUp) / lUp2;
      if (l !== "L_UpperArm" || tUp > 0.18 || x > sh[0] + 0.01 * S) { armPts.push([x, y, z]); }
    }
    if (/^L_(Thigh|Calf|Foot)$/.test(l) && x >= 0.012 * S) { legPts.push([x, y, z, c]); }
    if (c === 0) {
      if (/Calf/.test(l) && y > ank[1] + 0.04 && y < knee[1] - 0.02) {
        if (y > bareCalfHi) { bareCalfHi = y; }
        if (y < bareCalfLo) { bareCalfLo = y; }
      }
      if (/Foot|Toe/.test(l) && y < ank[1] + 0.06 && y > shoeTopY) { shoeTopY = y; }
      if (l === "L_Forearm" || l === "R_Forearm") {
        const t = dot([abs(x) - el[0], y - el[1], z - el[2]], dFo) / lFo2;
        if (t < bareForeLo) { bareForeLo = t; }
        if (t > bareForeHi) { bareForeHi = t; }
      }
    }
  }
  if (neckSkinHits > 4) {
    neckHalfX = clamp(neckXMax, 0.044 * S, 0.064 * S);
    throatFrontZ = neckZF;
    neckBackZ = min(neckZB, throatFrontZ - 0.088 * S);
  }
  const neckZMid = (throatFrontZ + neckBackZ) / 2, neckHalfZ = max(0.044 * S, (throatFrontZ - neckBackZ) / 2);
  let chinY = head[1] - 0.028 * S;
  for (let i = 0; i < body.count; i++) {
    if (!isHead[i]) { continue; }
    const x = abs(points[i * 3]), y = points[i * 3 + 1], z = points[i * 3 + 2];
    if (z > throatFrontZ + 0.018 * S && x < 0.036 * S && y > clav[1] + 0.04 * S && y < chinY) { chinY = y; }
  }
  chinY = clamp(chinY, clav[1] + 0.068 * S, head[1] - 0.024 * S);
  const neckBaseY = min(neck[1] + 0.002 * S, clav[1] + 0.046 * S, chinY - 0.042 * S);
  const napeTopY = clamp(max(neckBaseY + 0.006 * S, minBackHeadY - 0.003 * S), neckBaseY, chinY - 0.008 * S);
  const bareCalves = bareCalfHi > knee[1] - 0.13 && bareCalfLo < ank[1] + 0.12 && legClothLo > knee[1] - 0.12;
  // Short-sleeve tops carry dyed cloth onto the upper arm and stop above the elbow, leaving bare forearms.
  const bareForearms = bareForeLo < 0.35 && bareForeHi > 0.72 && topArmHi > 0.16 && topArmHi < 0.56;
  const hasSkirt = hasLegsCloth && legClothLo > knee[1] - 0.18 * S;
  ribX = clamp(ribX, sh[0] * 0.68, sh[0] - 0.024 * S);

  // Straight anatomical bone axis sh -> el -> armEnd with signed asymmetric radii (B points up/out, -B into armpit).
  const armEnd = add(wr, unit(sub(wr, el)), 0.016 * S);
  const lenUp = long(sub(el, sh)) || 0.25, lenFo = long(sub(armEnd, el)) || 0.25;
  const tEl = lenUp / (lenUp + lenFo);
  const armBoneAt = (t) => (t <= tEl ? lerp(sh, el, t / max(1e-4, tEl)) : lerp(el, armEnd, (t - tEl) / max(1e-4, 1 - tEl)));
  const NS = 15, armSec = count(NS, (k) => {
    const t = k / (NS - 1), c = armBoneAt(t);
    const T = unit(sub(armBoneAt(min(1, t + 0.03)), armBoneAt(max(0, t - 0.03))));
    const F = unit(add([0, 0, 1], T, -T[2])), B = unit(cross(F, T));
    let rUp = 0.032 * S, rDn = 0.048 * S, rFr = 0.036 * S, rBk = 0.036 * S;
    for (let m = 0; m < armPts.length; m++) {
      const p = armPts[m], d = [p[0] - c[0], p[1] - c[1], p[2] - c[2]];
      if (abs(dot(d, T)) > 0.034 * S) { continue; }
      const db = dot(d, B), df = dot(d, F);
      if (db > rUp) { rUp = db; } else if (-db > rDn) { rDn = -db; }
      if (df > rFr) { rFr = df; } else if (-df > rBk) { rBk = -df; }
    }
    return {
      c, T, F, B,
      rUp: clamp(rUp, mix(0.033, 0.024, t) * S, mix(0.042, 0.03, t) * S),
      rDn: clamp(rDn, mix(0.058, 0.028, t) * S, mix(0.076, 0.037, t) * S),
      rFr: clamp(rFr, mix(0.044, 0.028, t) * S, mix(0.06, 0.037, t) * S),
      rBk: clamp(rBk, mix(0.045, 0.029, t) * S, mix(0.062, 0.038, t) * S),
    };
  });
  for (let pass = 0; pass < 2; pass++) {
    for (let k = 1; k < NS - 1; k++) {
      for (const key of ["rUp", "rDn", "rFr", "rBk"]) {
        armSec[k][key] = 0.25 * armSec[k - 1][key] + 0.5 * armSec[k][key] + 0.25 * armSec[k + 1][key];
      }
    }
  }
  for (let k = 0; k < floor(NS * 0.45); k++) {
    armSec[k].rUp = max(armSec[k].rUp, armSec[k + 1].rUp * 1.01);
  }
  const armAt = (t) => {
    const x = clamp(t) * (NS - 1), i = min(floor(x), NS - 2), f = x - i, a = armSec[i], b = armSec[i + 1];
    const T = unit(lerp(a.T, b.T, f)), F = unit(add(lerp(a.F, b.F, f), T, -dot(lerp(a.F, b.F, f), T)));
    return {
      c: armBoneAt(t), T, F, B: unit(cross(F, T)),
      rUp: mix(a.rUp, b.rUp, f), rDn: mix(a.rDn, b.rDn, f),
      rFr: mix(a.rFr, b.rFr, f), rBk: mix(a.rBk, b.rBk, f),
    };
  };
  const shCrownY = sh[1] + armSec[0].rUp * 0.82 + 0.003 * S;

  // True neck skin contour for close-fitting collars and scarves.
  const neckShell = (a, y, pad = 0) => {
    const ang = ((a % 1) + 1) % 1 * TAU, ca = cos(ang), sa = sin(ang);
    const flare = max(0, neckBaseY - y) * 0.35;
    const rx = neckHalfX + flare + pad, rz = neckHalfZ + flare * 0.65 + pad;
    const x = rx * ca, dz = rz * sa;
    return [x, y, neckZMid + dz, hypot(x, dz), neckZMid];
  };

  const torsoWanted = new Set(TORSO_CUT);
  const cutTorso = (y, dropOldJacket) => {
    if (!dropOldJacket) { return body.cut(y, TORSO_CUT); }
    const raw = body.cut(y, ["Spine1", "Spine", "Pelvis", "L_Thigh", "R_Thigh"]);
    const pts = [];
    for (let i = 0; i < body.count; i++) {
      if (isHead[i] || isTopCloth(vCloth[i]) || !torsoWanted.has(limbs[i])) { continue; }
      const py = points[i * 3 + 1];
      if (abs(py - y) < 0.032 * S) { pts.push([points[i * 3], points[i * 3 + 2]]); }
    }
    return pts.length >= 6 ? pts : raw;
  };

  const measureRow = (y, capX, neckW, onlyLegs) => {
    let legCapX = Infinity;
    if (onlyLegs) {
      let mx = hip[0] * 1.65;
      for (let m = 0; m < legClothPts.length; m++) {
        if (abs(legClothPts[m][1] - y) < 0.045 * S && legClothPts[m][0] > mx) { mx = legClothPts[m][0]; }
      }
      legCapX = mx + 0.006 * S;
    }
    const raw = cutTorso(y, onlyLegs), pts = [];
    for (const [px, pz] of raw) {
      if (abs(px) <= min(capX, legCapX)) { pts.push([abs(px), pz]); }
    }
    if (!onlyLegs && y < neckBaseY - 0.006 * S) {
      for (const [bx, by, bz] of headBib) {
        if (abs(by - y) < 0.024 * S && bx <= capX + 0.006 * S) { pts.push([bx + 0.004 * S, bz]); }
      }
    }
    if (!pts.length) { return null; }
    const zs = pts.map((p) => p[1]), z0 = mix((min(...zs) + max(...zs)) / 2, neckZMid, neckW);
    const bins = new Float64Array(NA);
    for (const [px, pz] of pts) {
      for (const sx of [px, -px]) {
        let a = Math.atan2(pz - z0, sx) / TAU; if (a < 0) { a += 1; }
        const bi = floor(a * NA) % NA, r = hypot(sx, pz - z0);
        if (r > bins[bi]) { bins[bi] = r; }
      }
    }
    const maxX = min(capX, max(...pts.map((p) => p[0]), neckHalfX)), maxZ = max((max(...zs) - min(...zs)) / 2, neckHalfZ);
    for (let b = 0; b < NA; b++) {
      const ang = (b + 0.5) / NA * TAU, base = hypot(maxX * 0.92 * cos(ang), maxZ * 0.92 * sin(ang));
      if (bins[b] < base) { bins[b] = base; }
    }
    let cur = bins;
    for (let pass = 0; pass < 3; pass++) {
      const next = new Float64Array(NA);
      for (let b = 0; b < NA; b++) {
        const prev = cur[(b + NA - 1) % NA], nxt = cur[(b + 1) % NA];
        next[b] = max(cur[b] * 0.995, 0.22 * prev + 0.56 * cur[b] + 0.22 * nxt);
      }
      cur = next;
    }
    if (neckW > 0.001) {
      for (let b = 0; b < NA; b++) { cur[b] = mix(cur[b], neckShell((b + 0.5) / NA, y, 0.002 * S)[3], neckW); }
    }
    return { z0, cur };
  };

  // Exact horizontal plane cuts with smooth waist taper when stripping flaring base jackets over trousers.
  const NA = 24, NY = 26, yTop = max(neckBaseY, napeTopY) + 0.02 * S, yBot = knee[1] - 0.1 * S;
  const buildShell = (trimOldTop) => {
    const zMids = new Float64Array(NY), rads = Array.from({ length: NY }, () => new Float64Array(NA));
    const canTrim = trimOldTop && hasLegsCloth && !hasSkirt;
    const hipRef = canTrim ? measureRow(pelv[1] - 0.015 * S, hip[0] * 2.35, 0, true) : null;
    for (let j = 0; j < NY; j++) {
      const y = mix(yTop, yBot, j / (NY - 1));
      const neckW = ease(shCrownY, neckBaseY - 0.002 * S, y);
      if (neckW > 0.995) {
        zMids[j] = neckZMid;
        for (let b = 0; b < NA; b++) { rads[j][b] = neckShell((b + 0.5) / NA, y, 0.002 * S)[3]; }
        continue;
      }
      const capX = y >= shCrownY
        ? mix(neckHalfX + 0.004 * S, sh[0] + 0.004 * S, ease(neckBaseY - 0.002 * S, shCrownY, y))
        : y >= sp1[1] ? sh[0] + 0.008 * S
          : mix(sh[0] + 0.008 * S, hip[0] * 2.35, ease(sp1[1], pelv[1], y));
      const wTrim = hipRef ? ease(sp2[1] - 0.01 * S, pelv[1] - 0.01 * S, y) : 0;
      const fullRow = wTrim < 0.999 ? measureRow(y, capX, neckW, false) : null;
      const legRow = wTrim > 0.001 ? (y <= pelv[1] - 0.01 * S ? measureRow(y, capX, 0, true) : hipRef) : null;
      const row = fullRow && legRow ? {
        z0: mix(fullRow.z0, legRow.z0, wTrim),
        cur: fullRow.cur.map((r, b) => mix(r, min(r, legRow.cur[b] + 0.012 * S), wTrim)),
      } : (legRow || fullRow);
      if (!row) {
        zMids[j] = j ? zMids[j - 1] : neckZMid;
        for (let b = 0; b < NA; b++) { rads[j][b] = j ? rads[j - 1][b] : neckHalfX; }
        continue;
      }
      zMids[j] = row.z0;
      rads[j].set(row.cur);
    }
    const jSh = max(2, round(((yTop - shCrownY) / (yTop - yBot)) * (NY - 1)));
    const jWaist = max(jSh + 2, round(((yTop - sp0[1]) / (yTop - yBot)) * (NY - 1)));
    for (let b = 0; b < NA; b++) {
      if (trimOldTop) {
        for (let j = jWaist; j < NY; j++) {
          const maxDrop = rads[j - 1][b] - 0.008 * S;
          if (rads[j][b] < maxDrop && j < jWaist + 5) { rads[j][b] = mix(rads[j][b], maxDrop, 0.7); }
        }
      }
      const col = count(NY, (j) => rads[j][b]);
      for (let j = jSh; j < NY - 1; j++) {
        rads[j][b] = 0.22 * col[j - 1] + 0.56 * col[j] + 0.22 * col[j + 1];
      }
    }
    const zSmooth = zMids.slice();
    for (let j = jSh; j < NY - 1; j++) { zMids[j] = 0.2 * zSmooth[j - 1] + 0.6 * zSmooth[j] + 0.2 * zSmooth[j + 1]; }

    const zAt = (y) => {
      const ty = clamp((y - yTop) / (yBot - yTop)) * (NY - 1), j0 = min(floor(ty), NY - 2);
      return mix(zMids[j0], zMids[j0 + 1], ty - j0);
    };
    const sample = (a, y, pad = 0) => {
      const ty = clamp((y - yTop) / (yBot - yTop)) * (NY - 1), j0 = min(floor(ty), NY - 2), fy = ty - j0;
      const ua = ((a % 1) + 1) % 1, ta = ua * NA, b0 = floor(ta) % NA, b1 = (b0 + 1) % NA, fa = ta - floor(ta);
      const r0 = mix(rads[j0][b0], rads[j0][b1], fa), r1 = mix(rads[j0 + 1][b0], rads[j0 + 1][b1], fa);
      const r = mix(r0, r1, fy) + pad, zm = mix(zMids[j0], zMids[j0 + 1], fy), ang = ua * TAU;
      return [r * cos(ang), y, zm + r * sin(ang), r, zm];
    };
    sample.zAt = zAt;
    sample.keep = (lowY, pad = 0) => (p, room = 1) => {
      if (p[1] < lowY) { return; }
      const zm = zAt(p[1]);
      let ua = Math.atan2(p[2] - zm, p[0]) / TAU; if (ua < 0) { ua += 1; }
      const [, , , r] = sample(ua, p[1], pad), want = r * room, have = hypot(p[0], p[2] - zm);
      if (have < want && have > 1e-4) {
        const f = ease(lowY, lowY + 0.08 * S, p[1]), k = want / have;
        p[0] = mix(p[0], p[0] * k, f); p[2] = mix(p[2], zm + (p[2] - zm) * k, f);
      }
    };
    return sample;
  };

  // Straight anatomical leg centerline from hip joint through knee joint to shoe top.
  // own trousers may fall lower over a shoe, which ends where they hid it
  const cuffEndY = min(max(0.046 * S, min(ank[1] - 0.025 * S, shoeTopY - 0.008 * S)), max(0.03 * S, legClothLo + 0.004 * S));
  const legTop = [hip[0], pelv[1] + 0.01 * S, hip[2]];
  const legBot = [ank[0], cuffEndY, ank[2]];
  const legBoneAt = (t) => (t < 0.5 ? lerp(legTop, knee, t * 2) : lerp(knee, legBot, (t - 0.5) * 2));
  const NL = 13, legSec = count(NL, (k) => {
    const t = k / (NL - 1), c = legBoneAt(t);
    let rx = mix(0.068, 0.038, t) * S, rz = mix(0.072, 0.042, t) * S;
    const cap = mix(0.088, 0.052, t) * S;
    for (let m = 0; m < legPts.length; m++) {
      const [px, py, pz, cl] = legPts[m];
      if (hasSkirt && isLegCloth(cl)) { continue; }
      if (abs(py - c[1]) > 0.035 * S) { continue; }
      if (abs(px - c[0]) > rx) { rx = abs(px - c[0]); }
      if (abs(pz - c[2]) > rz) { rz = abs(pz - c[2]); }
    }
    return { cx: c[0], y: c[1], cz: c[2], rx: min(rx, cap), rz: min(rz, cap * 1.05) };
  });
  for (let k = 1; k < NL - 1; k++) {
    legSec[k].rx = 0.25 * legSec[k - 1].rx + 0.5 * legSec[k].rx + 0.25 * legSec[k + 1].rx;
    legSec[k].rz = 0.25 * legSec[k - 1].rz + 0.5 * legSec[k].rz + 0.25 * legSec[k + 1].rz;
  }
  const legAt = (t) => {
    const x = clamp(t) * (NL - 1), i = min(floor(x), NL - 2), f = x - i, a = legSec[i], b = legSec[i + 1];
    return { cx: mix(a.cx, b.cx, f), y: mix(a.y, b.y, f), cz: mix(a.cz, b.cz, f),
      rx: mix(a.rx, b.rx, f), rz: mix(a.rz, b.rz, f) };
  };

  // how far the skin of the neck reaches that way at that height
  const throatAt = (dx, dz, y) => {
    let far = 0;
    for (const [x, py, z] of throat) {
      const r = hypot(x, z - neck[2]);
      if (abs(py - y) < 0.016 * S && x * dx + (z - neck[2]) * dz > 0.9 * r && r > far) { far = r; }
    }
    return far;
  };

  const P = { neck, head, sp2, sp1, sp0, pelv, clav, sh, el, wr, hip, knee, ank, toe, U, S,
    neckBaseY, napeTopY, chinY, shCrownY, ribX, neckZMid, neckHalfX, neckHalfZ, neckShell,
    waistY: hasLegsCloth ? min(...waist) : 9, hasLegsCloth, bareCalves, bareForearms, topArmHi,
    shoeTopY, cuffEndY,
    throatAt, clothAt: (x, y, z) => clothMap.get(posKey(x, y, z)) ?? 0,
    fullShell: buildShell(false), coreShell: buildShell(true), armAt, legAt,
    armAxis: { sh, wr, dir: sub(wr, sh), len2: dot(sub(wr, sh), sub(wr, sh)) || 1 } };
  profiles.set(body, P);
  return P;
}

/* Shared tailoring builders ---- */

function armProgress(P, x, y, z) {
  const { sh, dir, len2 } = P.armAxis;
  return ((abs(x) - sh[0]) * dir[0] + (y - sh[1]) * dir[1] + (z - sh[2]) * dir[2]) / len2;
}

function makeSleeve(q, P, s, { surf, colour, lining = colour, end = 1, easeR = 0.006, easeBody = 0.01,
  fat = 1, thick = 0.003, cuff = 0, horn = 0x2f2018, quilt = 0, rib = null, shell = P.coreShell, seed = 1 }) {
  const k = modeller(q), { S } = P, nBaf = quilt ? max(4, round(end * 10)) : 0;
  const shade = (n) => (u, v) => (n ? mix(0.62, 1, ease(0, 0.2, 0.5 - abs((v * n) % 1 - 0.5))) : 1);
  const nkEdgeY = P.neckBaseY + 0.002 * S, nkEdgeX = P.neckHalfX + 0.004 * S;
  const shTopX = P.sh[0] + 0.002 * S, shTopY = P.shCrownY + easeBody * 0.72 * S;
  const shSlope = min(-0.18, (shTopY - nkEdgeY) / max(0.04 * S, shTopX - nkEdgeX));
  k.put({ flip: s }, () => {
    const A = (u, v) => {
      const tRaw = mix(-0.13, end, v), t = max(0, tRaw), sec = P.armAt(t);
      const ca = pow(cos(u * TAU), 0.92), sa = pow(sin(u * TAU), 0.92);
      const g = nBaf ? (v * nBaf) % 1 : 0;
      const loft = nBaf
        ? 0.009 * S * (1 - (2 * g - 1) ** 4) ** 0.5 * ease(0.16, 0.36, v) * (1 - 0.35 * ease(0.85, 1, v))
        : 0.002 * S * wave(t * 8 + 1.4 * sin(u * TAU + s), seed + s) * (0.25 * ease(0.18, 0.34, t) + bell(t, 0.54, 0.14));
      const grow = mix(min(fat, 1.03) * 0.97, cuff > 0 ? 0.98 : 0.93, ease(0.18, 1, t));
      // (a short sleeve is wider at its end, where the elbow bends)
      const pad = (easeR + (cuff > 0 ? 0.0025 * ease(0.62, 0.94, t) : 0) + (end < 0.9 ? 0.011 * ease(0.25, end, t) : 0)) * S;
      const rB = (ca >= 0 ? sec.rUp : sec.rDn) * grow + pad + loft * (ca >= 0 ? 0.5 : 1);
      const rF = (sa >= 0 ? sec.rFr : sec.rBk) * grow + pad + loft;
      const cShift = tRaw < 0 ? add(P.sh, sec.T, tRaw * 0.26 * S) : sec.c;
      const pArm = add(add(cShift, sec.B, ca * rB), sec.F, sa * rF);

      const wCap = ease(0.25, -0.1, tRaw);
      if (wCap > 0.001) {
        const yScye = clamp(pArm[1], P.sh[1] - 0.125 * S, P.shCrownY - 0.001 * S);
        const zm = shell.zAt(yScye);
        let ua = Math.atan2(pArm[2] - zm, max(0.02 * S, pArm[0])) / TAU; if (ua < 0) { ua += 1; }
        const trunkPad = (easeBody * mix(0.45, 0.98, ease(-0.13, 0.05, tRaw)) - 0.022 * ease(0.0, -0.13, tRaw)) * S;
        const pScye = shell(ua, yScye, trunkPad);
        const p = lerp(pArm, [pScye[0], yScye, pScye[2]], wCap);
        const maxSlopeY = shTopY + shSlope * max(0, p[0] - shTopX) + 0.002 * S;
        if (p[1] > maxSlopeY) { p[1] = mix(p[1], maxSlopeY, ease(0.34, 0.04, t)); }
        return p;
      }
      return pArm;
    };
    const outSign = sign(dot(normal(A, 0.6, 0.5), sub(A(0.6, 0.5), P.armAt(0.5 * end).c))) || 1;
    const N = (u, v) => normal(A, u, v).map((x) => x * outSign);
    const B = Object.assign((u, v) => A(u, v), { side: outSign });
    // Let wrap orient outward by itself so the inner lining stays inside the cuff.
    k.paint(surf, colour).skin(max(12, k.s(18)), nBaf ? nBaf * max(3, k.s(4)) : max(15, k.s(24)), A,
      { wrap: true, thick: thick * S, back: ["silk", lining], inner: 0.1, tint: shade(nBaf) });
    if (rib) {
      k.paint(rib[0], rib[1]).band(B, (t) => [t, 0.97], 0.048 * S, 0.004 * S, { m: 18, n: 6, loop: true });
    } else if (cuff > 0) {
      const cw = (cuff > 0.92 ? 0.046 : 0.026) * S;
      k.paint(surf, colour).band(B, (t) => [t, cuff], cw, 0.004 * S, { m: 18, n: 6, loop: true });
    }
    if (cuff) {
      k.paint("lacquer", horn, 0.5);
      for (const v of cuff > 0 ? [cuff] : [0.965, 0.935, 0.905]) {
        k.stud(add(A(0.72, v), N(0.72, v), 0.0012 * S), N(0.72, v), 0.0054 * S, 0.0022 * S);
      }
    }
  });
  return { geometry: k.out, limbs: armLimbs(s) };
}

/* Tailored open or buttoned coat, jacket, shirt or shirt-dress on a figure ---- */

function tailoredGarment(q, body, { surf, colour, lining = colour, hemY, flare = 1.1, over = 0.02,
  deepY = 9, lapel = null, neckSpec, sleeve = [1, 1, 0], easeBody = 0.01, easeArm = 0.006,
  thick = 0.003, wide = 1, buttons = [], horn = 0x2f2018, pockets = [], quilt = 0, tail = 0,
  placket = 0, strideEase = 0, trimTop = true, scarf = false, waist = 0, cutaway = null, seed = 1 }) {
  const P = profileOf(body), { S } = P, k = modeller(q);
  hemY = min(hemY, P.waistY - 0.025 * S);
  const longHem = hemY < P.pelv[1] - 0.055 * S, skirted = hemY < P.pelv[1] - 0.15 * S;
  const shell = trimTop ? P.coreShell : P.fullShell;
  const topY = P.neckBaseY + 0.004 * S, napeExtra = min(0.014 * S, max(0, P.napeTopY - topY));
  const frontDip = deepY < topY ? 0.016 * S : 0.018 * S;
  const openW = 0.046 * S, ov = over * S, waistY = mix(P.sp0[1], P.sp1[1], 0.4);
  const lowHalf = max(0.14 * S, shell(0, hemY, easeBody * S)[0]) * wide;
  const topHalf = max(0.048 * S, shell(0, topY, 0.0035 * S)[0]);
  const xh = Math.asin(clamp(ov / lowHalf, 0, 0.88)) / TAU, lap = (2 * xh) / (1 + 2 * xh);
  const xt = Math.asin(clamp(ov / topHalf, 0, 0.88)) / TAU, cut = xt / (1 + 2 * xt) + 0.006;

  const hipYRef = max(hemY, P.pelv[1] - 0.01 * S);
  const rowY = (a, v) => {
    const sa = sin(a * TAU), neckEdge = topY - frontDip * max(0, sa) ** 3 + napeExtra * max(0, -sa) ** 4;
    return mix(neckEdge, hemY, v);
  };
  const plumbShell = (a, y, pad) => {
    const base = shell(a, y, pad);
    if (y >= hipYRef || quilt) { return base; }
    const hipB = shell(a, hipYRef, pad), tDown = ease(hipYRef, hemY, y);
    const ang = ((a % 1) + 1) % 1 * TAU, ca = cos(ang), sa = sin(ang);
    const zm = mix(base[4], hipB[4], 0.88 * tDown);
    const bx = base[0], bz = base[2] - zm, have = hypot(bx, bz);
    const hipDz = hipB[2] - zm, hipR = hypot(hipB[0], hipDz);
    const minR = hipR * mix(1, max(1, wide * 0.99), tDown);
    if (have >= minR) { return [bx, y, zm + bz, have, zm]; }
    return [minR * ca, y, zm + minR * sa, minR, zm];
  };
  const f = (u, v) => {
    const yMid = mix(topY, hemY, v), half = max(0.05 * S, shell(0, yMid, easeBody * S)[0]);
    const openT = yMid < deepY ? 0 : clamp((yMid - deepY) / max(0.04, topY - deepY));
    // Down to the knees the lower front ends just inside the other's edge: further in, between the legs, the
    // cloth turns over in a stride, and what lies under it would come out on top.
    const underTrim = deepY < topY
      ? ease(deepY - 0.01 * S, deepY - 0.09 * S, yMid)
      : ease(topY - 0.04 * S, topY - 0.14 * S, yMid);
    // (below the last button the fronts part, rounded towards the hem)
    const part = cutaway ? cutaway[0] * S * ease(cutaway[1], hemY - 0.05 * S, yMid) ** 1.4 : 0;
    const ovOut = mix(ov, -openW, openT) - part, ovIn = mix(ovOut, min(ovOut, 0.006 * S - (skirted ? ovOut : 0)), underTrim);
    const xOut = Math.asin(clamp(ovOut / half, -0.9, 0.9)) / TAU;
    const xIn = Math.asin(clamp(ovIn / half, -0.9, 0.9)) / TAU;
    const a = 0.25 - xIn + u * (1 + xIn + xOut), y = rowY(a, v);
    const pad = mix(0.0035, easeBody, ease(0, 0.16, v)) * S;
    const base = plumbShell(a, y, pad);
    const spread = mix(1, wide, ease(0.38, 1, v)) * (1 - waist * bell(y, waistY, 0.1 * S));
    const stride = strideEase * S * ease(P.pelv[1], P.knee[1], y) * (0.35 + 0.65 * max(0, sin(a * TAU)));
    const p = [base[0] * spread, y, base[4] + (base[2] - base[4]) * spread + stride * sign(sin(a * TAU) || 1)];
    if (quilt) { p[0] *= 1 - 0.04 * cos(a * TAU) ** 6 * bell(y, P.sh[1] - 0.05 * S, 0.07 * S); }
    const flat = 1 - 0.92 * ease(lap + 0.18, lap * 0.5, min(u, 1 - u));
    const ripple = quilt ? 0
      : (0.0032 * S * ease(0.54, 1, v) * wave(u * 7.5, seed) + 0.0006 * S * wave(u * 11 + v * 5, seed + 2)) * flat;
    return add(p, unit([p[0], 0, p[2] - base[4]]), ripple);
  };
  const keep = shell.keep(max(hemY - 0.05 * S, P.knee[1] - 0.08 * S), easeBody * 0.94 * S);
  const C = drape(38, 22, f, {
    wide: (v) => mix(1, max(1, (flare - 1) * 0.45 + 1), ease(0.45, 1, v)),
    solid: (p, u) => {
      keep(p, (mix(1, 1.006, ease(0, 0.18, (topY - p[1]) / max(0.1, topY - hemY))) + 0.014 * ease(0.28, 0.44, u - 0.5))
        * (1 - waist * bell(p[1], waistY, 0.1 * S)));
      if (!quilt && p[1] < hipYRef) {
        let ua = Math.atan2(p[2] - shell.zAt(p[1]), p[0]) / TAU; if (ua < 0) { ua += 1; }
        const pl = plumbShell(ua, p[1], easeBody * 0.94 * S), zm = pl[4], have = hypot(p[0], p[2] - zm);
        if (have < pl[3] && have > 1e-4) {
          const kPlumb = pl[3] / have;
          p[0] *= kPlumb; p[2] = zm + (p[2] - zm) * kPlumb;
        }
      }
    },
    steps: quilt ? 0 : 20,
    hold: (u, v) => max(ease(0.54, 0.18, v), 0.55 * ease(0.16, 0, min(u, 1 - u))),
  });
  const Srf = (u, v) => {
    const p = C(u, v), g = quilt ? (v * quilt) % 1 : 0;
    const arm = quilt ? cos((0.25 + u) * TAU) ** 6 * bell(p[1], P.sh[1] - 0.05 * S, 0.08 * S) : 0;
    const zipFlat = quilt ? ease(0.008, 0.048, min(u, 1 - u)) : 1;
    const zm = shell.zAt(p[1]);
    const r = quilt
      ? 0.0145 * S * zipFlat * (1 - (2 * g - 1) ** 4) ** 0.5 * (0.93 + 0.07 * wave(u * 24 + floor(v * quilt) * 5))
        * mix(0.35, 1, ease(0, 0.14, v)) * (1 - 0.65 * arm)
      : u > 0.5 ? (thick + 0.002) * S * ease(0.1, 0.02, 1 - u)
        : -mix(thick + 0.0018, 0.0012, skirted ? ease(0.45, 0.6, v) : 0) * S * ease(0.08, 0.01, u);
    p[1] += tail * S * ease(0.52, 1, v) * sin(u * TAU) ** 4;
    return add(p, unit([p[0], 0, p[2] - zm]), r);
  };
  const paintBody = () => k.paint(surf, colour), nu = max(28, k.s(44));
  // The under front is darker along the edge of the front that lies on it.
  const edgeAt = new Map(), from = deepY < topY ? level(Srf, 1, deepY) + 0.02 : 0.03;
  const shaded = (u, v) => {
    if (u > 0.24 || v < from) { return 1; }
    if (!edgeAt.has(v)) {
      const p = Srf(1, v), gaps = count(41, (i) => long(sub(Srf(i * 0.006, v), p)));
      edgeAt.set(v, gaps.indexOf(min(...gaps)) * 0.006);
    }
    const e = edgeAt.get(v), one = long(sub(Srf(0.06, v), Srf(0, v))) / 0.06;
    const off = (u - e) * one; // (what is under the other front fades out fast: a stride may show it)
    return mix(placket ? 0.84 : 0.64, 1, clamp(max(off, -2.4 * off) / max(0.014 * S, one / nu)) ** 0.7);
  };
  const padded = (u, v) => mix(0.6, 1, ease(0, 0.2, 0.5 - abs((v * quilt) % 1 - 0.5)));
  const On = ground(paintBody(), nu, quilt ? quilt * max(3, k.s(4)) : max(16, k.s(24)), Srf,
    { thick: thick * S, back: ["silk", lining], inner: min(0.18, 0.11 * S / (topY - hemY)), tint: quilt ? padded : shaded });

  // the soft dark line where one layer lies on another: from the edge, w metres on
  const duskOff = (0.0019 + (1 - k.q) * 0.0008) * S;
  const dusk = (n, edge, w, dark = 0.5) => lie(k, () => paintBody().skin(3, max(4, k.s(n)), (a, b) => {
    const [u0, v0, way = 1] = edge(b), [u, v] = step(Srf, u0, v0, way * (a * w - 0.003) * S, 0);
    return add(On(u, v), normal(Srf, u, v), duskOff);
  }, { tint: (a) => mix(dark, 1, a ** 0.7) }));
  const edged = (a) => mix(1.16, 0.72, ease(0.72, 1, a));
  if (lapel) {
    const [W, gorgeDrop, rise] = lapel, gorgeY = topY - gorgeDrop * S;
    const vg = (s) => level(Srf, s, gorgeY);
    for (const s of [0, 1]) {
      const from = level(Srf, s, deepY);
      // how far a point of the under front's lapel is under the other front
      const under = (p) => (s ? -9 : (p[0] - Srf(1, level(Srf, 1, p[1]))[0]) / S);
      const at = (A, b) => {
        const t = 1 - b; // (the top goes up a little under the collar)
        return step(Srf, s, mix(vg(s) - 0.022 * (1 - A), from, b),
          (s ? -1 : 1) * A * W * S * t ** 0.85 * (1 + 0.15 * sin(PI * t)), -A * rise * S * t ** 3);
      };
      let end = 0.96;
      while (end > 0.1 && under(Srf(...at(1, end))) > -0.012) { end -= 0.04; }
      dusk(20, (b) => [...at(1, b * end), s ? -1 : 1], 0.02, 0.42);
      paintBody().skin(max(6, k.s(8)), max(8, k.s(12)), (a, b) => {
        const A = s ? 1 - a : a, [u, v] = at(A, b), p = Srf(u, v), d = under(p);
        const roll = 0.008 * sin(PI * A ** 0.6) * ease(0, 0.3, 1 - b) * ease(-0.06, 0.2, b) * ease(0, -0.03, d);
        return add(p, normal(Srf, u, v), (0.003 + (1 - k.q) * 0.004 + roll - 0.011 * ease(0, 0.014, d)) * S);
      }, { thick: 0.0024 * S, tint: (a) => edged(s ? 1 - a : a) });
    }
    if (!scarf) {
      collar(k, Srf, {
        tall: neckSpec.tall * S, fall: neckSpec.fall * S,
        end: [neckSpec.end[0] * S, neckSpec.end[1] * S], low: [vg(0) - 0.006, vg(1) - 0.006],
      });
    }
  } else if (!scarf) {
    collar(k, Srf, { tall: neckSpec.tall * S, fall: neckSpec.fall * S,
      end: [neckSpec.end[0] * S, neckSpec.end[1] * S], still: neckSpec.still, cut });
  }

  if (placket) {
    const pw = placket * S, [a] = step(Srf, 1, 0.4, -pw / 2 - 0.001, 0);
    lie(k, () => paintBody().patch(On, 5, On.rows, (x, v) => step(Srf, a, clamp(v, 0.015, 0.985), (x - 0.5) * pw, 0), 0.0024 * S));
  }
  const lift = (0.0028 + (placket ? 0.0025 : 0) + (1 - k.q) * 0.0032) * S;
  for (const [d, y, r] of buttons) {
    if (y < hemY + 0.03 * S || y > topY - 0.02 * S) { continue; }
    const [u] = step(Srf, 1, level(Srf, 1, y), -d * S, 0), v = level(Srf, u, y), n = normal(Srf, u, v);
    k.paint("lacquer", horn, 0.5).stud(add(On(u, v), n, lift), n, r * S, 0.0022 * S, 0.3);
  }
  paintBody();
  for (const [u, y, w, h, tilt = 0] of pockets) {
    if (y - h * S < hemY + 0.02 * S) { continue; }
    const s = sign(u - 0.5), flap = (grow, drop) => (a, b) => {
      const py = y - drop * S - b * h * S * (1 - 0.03 * (2 * a - 1) ** 4) - (a - 0.5) * s * tilt * w * S;
      const [x] = step(Srf, u, level(Srf, u, py), (a - 0.5) * w * grow * S, 0);
      return [x, level(Srf, x, py), 0.0008 * S * sin(PI * a) * sin(PI * b)];
    };
    const cols = 10 / k.q, rows = max(5, round(h / 0.02)) / k.q, lift = (1 - k.q) * 0.003 * S; // (as fine at low quality)
    lie(k, () => k.patch(On, cols, rows, flap(1.04, 0.006), 0.0011 * S + lift, { tint: () => 0.5 })
      .patch(On, cols, rows, flap(1, 0), 0.0026 * S + 2 * lift, { tint: (a, b) => 1.1 - 0.3 * ease(0.8, 1, max(b, abs(2 * a - 1))) }));
  }

  const bodyPart = { geometry: k.out, limbs: UPPER_LIMBS,
    ...(longHem && { skirt: { hipY: P.pelv[1] + 0.01 * S, kneeY: P.knee[1] } }) };
  const [end, fat, cuff = 0] = sleeve;
  const sleeves = end > 0 ? SIDES.map((s) => makeSleeve(q, P, s, {
    surf, colour, lining, end, easeR: easeArm, easeBody, fat, thick, cuff, horn, quilt, shell, seed })) : [];
  return { k, Srf, On, P, parts: [bodyPart, ...sleeves] };
}

function hideTop(x, y, z, limb, body, { hemCut, sleeveEnd = 0.985, openDeep = null, openHalf = 0.052 }) {
  if (/Foot|Toe/.test(limb)) { return false; }
  const P = profileOf(body), { S } = P, c = P.clothAt(x, y, z);
  if (/Finger/.test(limb)) { return sleeveEnd > 0.85 && isTopCloth(c) && armProgress(P, x, y, z) < 1.12; }
  const front = mix(P.sp2[2] - 0.01 * S, P.neckZMid + 0.032 * S, ease(P.neckBaseY - 0.05 * S, P.neckBaseY, y));
  if (openDeep !== null && z > front && y > openDeep && !/UpperArm|Forearm|Hand/.test(limb)) {
    const t = clamp((y - openDeep) / max(0.05, P.neckBaseY - openDeep), 0, 0.82);
    if (abs(x) < openHalf * S * (0.22 + 0.82 * t)) { return false; }
  }
  if (/Hand/.test(limb)) { return sleeveEnd > 0.85 && (isTopCloth(c) || armProgress(P, x, y, z) < 1.015); }
  if (/UpperArm|Forearm/.test(limb)) {
    if (sleeveEnd > 0.85 && isTopCloth(c)) { return true; }
    return armProgress(P, x, y, z) < sleeveEnd;
  }
  if (isTopCloth(c)) {
    // Remove the figure's old top completely (collars, cuffs, coat tails), keeping a one-piece skirt below hem.
    return P.hasLegsCloth || y >= hemCut;
  }
  if (isLegCloth(c)) { return y >= hemCut; }
  // Real neck skin lives in the protected head group; body vertices above hemCut are torso or shirt collars.
  return y >= hemCut;
}

/* Trouser or tight leg builder ---- */

function makeLegTube(q, P, s, { surf, colour, rough, topT = 0, endT = 1, easeR = 0.006,
  sag = 0.0025, cuffRib = false, tuck = (p) => p, nu = 18, nv = 20, seed = 1 }) {
  const k = modeller(q), { S } = P;
  const L = (u, v) => {
    const t = mix(topT, endT, v), sec = P.legAt(t);
    const taper = cuffRib ? mix(1.08, 0.88, ease(0.2, 0.96, v)) : 1;
    const wv = wave(v * 9 + sin(u * TAU) * 1.5, seed + s);
    const fold = sag * S * wv * ease(0.08, 0.35, v) * (1 - 0.5 * ease(0.85, 1, v));
    const pad = easeR * S + fold, [ox, oz] = oval(u, sec.rx * taper + pad, sec.rz * taper + pad, 0.92);
    return tuck([s * sec.cx + ox, sec.y, sec.cz + oz]);
  };
  k.paint(surf, colour, rough).skin(max(12, k.s(nu)), max(12, k.s(nv)), L, { wrap: true });
  if (cuffRib) {
    const outSign = sign(dot(normal(L, 0, 0.9), [1, 0, 0])) || 1;
    const B = Object.assign((u, v) => L(u, v), { side: outSign });
    k.paint(surf, colour, rough).band(B, (t) => [t, 0.97], 0.04 * S, 0.0038 * S, { m: 16, n: 6, loop: true });
  }
  return { geometry: k.out, limbs: legLimbs(s) };
}

/* 1. coat (coat-camel): open double-breasted camel wool overcoat ---- */

const coat = {
  place: "garment",
  under: [0.018, 0.021, 0.011],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.knee[1] + 0.01 * S, deepY = P.sp2[1] - 0.05 * S;
    const bTop = deepY - 0.04 * S, bStep = min(0.115 * S, (bTop - P.pelv[1] - 0.18 * S) / 2); // (above where the legs bend it)
    const rows = [0, 1, 2].map((i) => bTop - i * bStep);
    return tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "wool", colour: 0xb08a62, lining: 0x6b4a2c, hemY, flare: 1.12, over: 0.072, deepY,
      lapel: [0.088, 0.072, 0.02], neckSpec: { tall: 0.032, fall: 0.036, end: [0.068, -0.012] },
      sleeve: [1, 1.02, 0.86], easeBody: 0.015, easeArm: 0.008, strideEase: 0.018, wide: 1.04, trimTop: true,
      buttons: rows.flatMap((y) => [[0.022, y, 0.013], [0.122, y, 0.013]]),
      pockets: [[0.195, P.pelv[1] + 0.015 * S, 0.135, 0.046, 0.06], [0.805, P.pelv[1] + 0.015 * S, 0.135, 0.046, 0.06]],
    }).parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, {
      hemCut: P.knee[1] + 0.05 * S, sleeveEnd: 0.985, openDeep: P.sp2[1] - 0.06 * S, openHalf: 0.058,
    });
  },
};

/* 2. blazer (blazer-ink): single-breasted ink-blue tailored blazer, open at the lapels ---- */

const blazer = {
  place: "garment",
  under: [0.015, 0.016, 0.009],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.pelv[1] - 0.075 * S, deepY = P.sp2[1] - 0.09 * S;
    const b1 = deepY - 0.03 * S, b2 = b1 - 0.078 * S;
    return tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "wool", colour: 0x222a39, lining: 0x5a1f2c, hemY, flare: 1.03, over: 0.018, deepY,
      lapel: [0.074, 0.068, 0.006], neckSpec: { tall: 0.03, fall: 0.032, end: [0.054, -0.008] },
      sleeve: [0.99, 0.98, -1], horn: 0x14161d, easeBody: 0.012, easeArm: 0.006, waist: 0.085, cutaway: [0.075, b2 - 0.012 * S],
      buttons: [[0.017, b1, 0.0105], [0.017, b2, 0.0105]],
      pockets: [[0.15, P.pelv[1] + 0.035 * S, 0.14, 0.048, 0.08], [0.85, P.pelv[1] + 0.035 * S, 0.14, 0.048, 0.08],
        [0.9, P.sp2[1] + 0.02 * S, 0.088, 0.024, 0.1]],
    }).parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    // (the trousers show where the fronts part)
    if (isLegCloth(P.clothAt(x, y, z)) && z > P.pelv[2] && abs(x) < 0.1 * S && y < P.sp2[1] - 0.24 * S) { return false; }
    return hideTop(x, y, z, limb, body, {
      hemCut: P.pelv[1] - 0.057 * S, sleeveEnd: 0.98, openDeep: P.sp2[1] - 0.1 * S, openHalf: 0.054,
    });
  },
};

/* 3. raincoat (coat-rain-navy): closed navy Mackintosh raincoat ---- */

const raincoat = {
  place: "garment",
  under: [0.018, 0.02, 0.011],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.knee[1] + 0.11 * S, topB = P.neckBaseY - 0.055 * S, botB = P.pelv[1] + 0.1 * S;
    return tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "shell", colour: 0x192133, lining: 0x8fa0b5, hemY, flare: 1.12, over: 0.03,
      neckSpec: { tall: 0.032, fall: 0.022, end: [0.038, 0.044] },
      sleeve: [1, 1.03, 0.9], horn: 0xe9e4d8, easeBody: 0.015, easeArm: 0.008, strideEase: 0.018, wide: 1.04,
      buttons: count(4, (i) => [0.026, mix(topB, botB, i / 3), 0.0105]),
      pockets: [[0.17, P.pelv[1] + 0.05 * S, 0.135, 0.15, 0], [0.83, P.pelv[1] + 0.05 * S, 0.135, 0.15, 0]],
    }).parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, { hemCut: P.knee[1] + 0.15 * S, sleeveEnd: 0.985 });
  },
};

/* 4. puffer (jacket-down): closed dark-green quilted down jacket with steel zip ---- */

const puffer = {
  place: "garment",
  under: [0.03, 0.036, 0.014],
  make(body, kit) {
    const P = profileOf(body), { S } = P, hemY = P.pelv[1] - 0.05 * S;
    const colTall = min(0.04, max(0.026, (P.chinY - P.neckBaseY - 0.016 * S) / S));
    const built = tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "shell", colour: 0x2f3a33, lining: 0xb86f2c, hemY, flare: 1.02, over: 0.004,
      wide: 1.02, quilt: 8, thick: 0.004, easeBody: 0.012, easeArm: 0.008,
      neckSpec: { tall: colTall, end: [0, 0], fall: 0.032, still: true }, sleeve: [0.99, 1.03, 0],
    });
    const { k, Srf } = built;
    const zLine = count(26, (i) => {
      const v = 0.008 + 0.98 * (i / 25), p = lerp(Srf(0.006, v), Srf(0.994, v), 0.5);
      return [0, p[1], p[2] + 0.0014 * S];
    });
    const zipRise = kit.scarf ? 0.002 * S : colTall * 0.76 * S;
    const zipTop = add(zLine[0], [0, zipRise, 0.0005 * S]);
    k.paint("steel", 0x4d5356, 0.54)
      .tube([zipTop, ...zLine], [0.0038 * S, 0.0015 * S], { m: 28, n: 6, sq: 0.6, up: [0, 0, 1] })
      .slab(0.0052 * S, 0.022 * S, 0.002 * S, add(zipTop, [0, -0.022 * S, 0.0026 * S]));
    return built.parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, { hemCut: P.pelv[1] - 0.01 * S, sleeveEnd: 0.985 });
  },
};

/* 5. shirt (shirt-white): crisp white cotton dress shirt with placket and curved tail ---- */

const shirt = {
  place: "garment",
  under: [0.012, 0.012, 0.007],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.pelv[1] - 0.115 * S, topB = P.neckBaseY - 0.042 * S, botB = hemY + 0.2 * S;
    return tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "cotton", colour: 0xf3f1ea, hemY, flare: 1.04, over: 0.014, thick: 0.002,
      neckSpec: { tall: 0.035, fall: 0.012, end: [0.028, 0.044] },
      sleeve: [0.99, 0.95, 0.95], horn: 0xe8e4da, easeBody: 0.01, easeArm: 0.005,
      buttons: count(6, (i) => [0.015, mix(topB, botB, i / 5), 0.0052]),
      pockets: [[0.885, P.sp2[1] + 0.03 * S, 0.09, 0.1, 0]], tail: 0.046, placket: 0.028,
    }).parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, { hemCut: P.pelv[1] - 0.035 * S, sleeveEnd: 0.985 });
  },
};

/* 6. knit (knit-cream): thick cream cable-knit sweater with high soft ribbed collar ---- */

/* Tights: a leg of its own, not the measure of the trousers it stands in for, down into the shoe. */
function makeTights(q, P, s) {
  const { S } = P, k = modeller(q);
  const foot = [[0.5, 0.042], [0.95, 0.03]].map(([t, y]) => {
    const [x, , z] = lerp(P.ank, P.toe, t);
    return [x, y * S, z];
  });
  const pts = [lerp(P.hip, P.knee, 0.55), lerp(P.hip, P.knee, 0.8), P.knee,
    add(lerp(P.knee, P.ank, 0.32), [0, 0, -0.012 * S]), lerp(P.knee, P.ank, 0.72),
    add(P.ank, [0, 0.012 * S, -0.004 * S]), add(P.ank, [0, -0.03 * S, 0.012 * S]), ...foot];
  const at = spline(pts.map(([x, y, z]) => [s * x, y, z]));
  // (slim above the knee, where the skirt hides it: a thigh would come through the cloth in a stride)
  const wide = spline([0.044, 0.046, 0.048, 0.053, 0.038, 0.031, 0.034, 0.034, 0.026].map((r) => [r * S, r * S, 0]));
  const rad = (t) => { const [r] = wide(t); return [r, r * mix(1, 0.72, ease(0.76, 0.92, t))]; };
  k.paint("silk", 0x262120, 0.68).tube(at, rad, {
    m: max(18, k.s(28)), n: max(10, k.s(16)), round: true, up: [0, 0.3, 1], dome: 0.5,
  });
  return { geometry: k.out, limbs: [...legLimbs(s), (s > 0 ? "L_" : "R_") + "Foot", (s > 0 ? "L_" : "R_") + "Toe0"] };
}
function makePullover(q, P, { surf, ribSurf = "knit", colour, hemY, highNeck = true,
  easeBody = 0.012, easeArm = 0.007, fat = 1.02, seed = 2 }) {
  const { S } = P, k = modeller(q), shell = P.coreShell;
  hemY = min(hemY, P.waistY - 0.025 * S);
  const topY = P.neckBaseY + 0.002 * S, napeExtra = min(0.012 * S, max(0, P.napeTopY - topY));
  const dip = (highNeck ? 0.012 : 0.02) * S;
  const f = (u, v) => {
    const sa = sin(u * TAU), neckEdge = topY - dip * max(0, sa) ** 3 + napeExtra * max(0, -sa) ** 4;
    const y = mix(neckEdge, hemY, v);
    const pad = mix(0.0035, easeBody * 1.12, ease(0, 0.22, v)) * S;
    const p = shell(u, y, pad);
    const fold = 0.003 * S * wave(u * 9 + v * 4, seed) * ease(0.28, 0.9, v);
    return add([p[0], p[1], p[2]], unit([p[0], 0, p[2] - p[4]]), fold);
  };
  const keep = shell.keep(hemY - 0.05 * S, easeBody * 0.96 * S);
  const Srf = drape(38, 20, f, { wrap: true, wide: (v) => 1 + 0.03 * sin(PI * v),
    hold: (u, v) => max(ease(0.48, 0.16, v), 0.35 * ease(0.88, 1, v)), steps: 28,
    solid: (p) => keep(p, mix(1, 1.008, ease(0, 0.2, (topY - p[1]) / max(0.1, topY - hemY)))) });
  k.paint(surf, colour).skin(max(28, k.s(42)), max(14, k.s(22)), Srf, { wrap: true, thick: 0.0032 * S, inner: 0.08 });
  k.paint(ribSurf, colour).band(Srf, (t) => [t, 0.965], 0.05 * S, 0.0042 * S, { m: 36, n: 6, loop: true });
  const frontTop = min(P.neckBaseY + 0.028 * S, P.chinY - 0.017 * S);
  const backTop = min(max(P.napeTopY + 0.012 * S, P.neckBaseY + 0.034 * S), P.chinY - 0.008 * S);
  const C = (u, v) => {
    const base = Srf(u, 0), front = 0.5 + 0.5 * sin(u * TAU);
    const targetTop = highNeck ? mix(backTop, frontTop, front) : base[1] + 0.014 * S;
    const colH = max(0.012 * S, targetTop - base[1]);
    const lift = colH * sin(v * PI * (highNeck ? 0.62 : 0.5));
    const y = base[1] + lift;
    const nk = P.neckShell(u, y, (highNeck ? 0.0045 : 0.003) * S);
    const blend = ease(0, 0.45, v);
    const px = mix(base[0], nk[0], blend), pz = mix(base[2], nk[2], blend);
    const dir = unit([px, 0, pz - P.neckZMid]);
    const roll = highNeck ? 0.004 * S * sin(v * PI) - 0.002 * S * ease(0.7, 1, v) : -0.002 * S * v;
    return [px + dir[0] * roll, y, pz + dir[2] * roll];
  };
  k.paint(ribSurf, colour).skin(max(24, k.s(36)), highNeck ? max(5, k.s(8)) : 4, C,
    { wrap: true, thick: 0.0034 * S, inner: highNeck ? 0.4 : 0.18 });
  const sleeves = SIDES.map((s) => makeSleeve(q, P, s, {
    surf, colour, end: 0.99, easeR: easeArm, easeBody, fat, thick: 0.0032, rib: [ribSurf, colour], shell, seed }));
  return [{ geometry: k.out, limbs: UPPER_LIMBS }, ...sleeves];
}

const knit = {
  place: "garment",
  under: [0.015, 0.016, 0.01],
  make: (body, kit) => makePullover(kit.q, profileOf(body), {
    surf: "cable", ribSurf: "knit", colour: 0xe6dcc6, hemY: profileOf(body).pelv[1] - 0.065 * profileOf(body).S,
    highNeck: true, easeBody: 0.012, easeArm: 0.007, fat: 1.03, seed: 3,
  }),
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, { hemCut: P.pelv[1] - 0.025 * S, sleeveEnd: 0.985 });
  },
};

/* 7. lounge (knit-lounge): soft grey knit jumper and drawstring knit trousers ---- */

const lounge = {
  place: "garment",
  under: [0.014, 0.015, 0.01],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const jumperHem = min(P.pelv[1] - 0.05 * S, P.waistY - 0.025 * S);
    const topParts = makePullover(kit.q, P, {
      surf: "knit", ribSurf: "knit", colour: 0x9b9da1, hemY: jumperHem,
      highNeck: false, easeBody: 0.011, easeArm: 0.007, fat: 1.02, seed: 5,
    });
    // High-rise seat and waistband tucked well under the jumper hem + cream canvas drawstrings.
    const wk = modeller(kit.q), waistTop = jumperHem + 0.07 * S, crotchY = P.hip[1] - 0.08 * S;
    const W = (u, v) => {
      const y = mix(waistTop, crotchY, v), p = P.coreShell(u, y, 0.006 * S);
      const narrow = mix(1, 0.86, ease(0.5, 1, v));
      return [p[0] * narrow, y, p[4] + (p[2] - p[4]) * narrow];
    };
    wk.paint("knit", 0x85878b).skin(max(22, wk.s(32)), max(6, wk.s(8)), W, { wrap: true });
    const frontP = P.coreShell(0.25, jumperHem - 0.004 * S, 0.012 * S);
    wk.paint("canvas", 0xe9e6de);
    for (const s of SIDES) {
      const x0 = s * 0.022 * S, y0 = frontP[1], z0 = frontP[2];
      wk.tube([[x0, y0, z0], [x0 * 1.35, y0 - 0.035 * S, z0 + 0.008 * S],
        [x0 * 1.5, y0 - 0.085 * S, z0 + 0.005 * S]], 0.0028 * S, { n: 5, m: 8 });
    }
    // the legs begin inside the jumper
    const tuck = (p) => {
      const [, , , now, mid] = P.coreShell(Math.atan2(p[2] - P.coreShell.zAt(p[1]), p[0]) / TAU, p[1], 0.004 * S);
      const r = hypot(p[0], p[2] - mid), f = mix(1, min(1, now / r), ease(jumperHem - 0.07 * S, jumperHem - 0.01 * S, p[1]));
      return [p[0] * f, p[1], mid + (p[2] - mid) * f];
    };
    const legs = SIDES.map((s) => makeLegTube(kit.q, P, s, { tuck,
      surf: "knit", colour: 0x85878b, topT: 0, endT: 1, easeR: 0.009, sag: 0.0025, cuffRib: true, seed: 6,
    }));
    return [...topParts, { geometry: wk.out, limbs: ["Pelvis", "Spine", "L_Thigh", "R_Thigh"] }, ...legs];
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P, c = P.clothAt(x, y, z);
    if (/Finger/.test(limb)) { return isTopCloth(c) && armProgress(P, x, y, z) < 1.12; }
    if (isTopCloth(c) || isLegCloth(c)) { return true; }
    if (/Hand/.test(limb)) { return armProgress(P, x, y, z) < 1.015; }
    if (/Foot|Toe|Calf/.test(limb) && y <= P.shoeTopY + 0.008 * S) { return false; }
    return y > P.cuffEndY + 0.008 * S; // the neck's own skin goes with the head
  },
};

/* 8. linen (dress-linen): sand linen day dress with waist sash, tights when figure has no bare calves ---- */

const linen = {
  place: "garment",
  under: [0.014, 0.015, 0.008],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.knee[1] - 0.045 * S, waistY = P.sp0[1] - 0.01 * S;
    const topB = P.neckBaseY - 0.048 * S, botB = P.pelv[1] - 0.04 * S;
    const slEnd = P.bareForearms ? max(0.51, P.topArmHi + 0.09) : 0.995;
    const built = tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "linen", colour: 0xb3a58c, hemY, flare: 1.34, over: 0.014, wide: 1.09, thick: 0.0022,
      neckSpec: { tall: 0.033, fall: 0.012, end: [0.036, 0.038] },
      sleeve: [slEnd, P.bareForearms ? 1.1 : 1, P.bareForearms ? 0 : 0.94],
      // (none below the belt: its bow hangs there)
      buttons: count(6, (i) => [0.015, mix(topB, botB, i / 5), 0.006]).filter(([, y]) => y > waistY + 0.03 * S),
      horn: 0x7c5b36, placket: 0.028, easeBody: 0.012, easeArm: 0.006, strideEase: 0.044,
    });
    const { k, Srf, On } = built, vw = level(Srf, 0.95, waistY);
    const knot = add(Srf(0.955, vw), normal(Srf, 0.955, vw), 0.01 * S);
    lie(k, () => k.paint("linen", 0x988a70).band(On, (t) => [0.01 + 0.98 * t, level(Srf, 0.01 + 0.98 * t, waistY)],
      0.034 * S, 0.0052 * S, { m: On.across, round: true, n: 6 }));
    lie(k, () => {
      for (const s of SIDES) {
        k.tube([[0, 0, 0], [s * 0.018 * S, -0.055 * S, 0.009 * S], [s * 0.025 * S, -0.17 * S, 0.011 * S],
          [s * 0.032 * S, -0.25 * S, 0.005 * S]].map((d) => add(knot, d)),
          [0.01 * S, 0.0016 * S], { m: 9, n: 6, up: [0, 0, 1] });
        k.tube([[0, 0, 0.006 * S], [s * 0.032 * S, 0.007 * S, 0.021 * S], [s * 0.068 * S, 0.002 * S, 0.016 * S],
          [s * 0.07 * S, -0.002 * S, 0.006 * S], [s * 0.032 * S, 0, 0.002 * S], [0, 0, 0]].map((d) => add(knot, d)),
          (t) => [mix(0.006, 0.018, sin(t * PI)) * S, 0.0015 * S],
          { m: 12, n: 6, up: (t) => [s * sin(t * PI), 0, cos(t * PI)] });
      }
      k.tube([add(knot, [0, -0.01 * S, 0.008 * S]), add(knot, [0, 0.01 * S, 0.008 * S])],
        [0.0086 * S, 0.0052 * S], { m: 3, n: 8, up: [0, 0, 1], dome: 0.5 });
    }, true); // (a bow is too small to darken the wide faces of the cloth behind it)

    const parts = [...built.parts];
    if (!P.bareCalves) {
      for (const s of SIDES) { parts.push(makeTights(kit.q, P, s)); }
    }
    return parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P, c = P.clothAt(x, y, z);
    if (/Finger/.test(limb)) { return !P.bareForearms && isTopCloth(c) && armProgress(P, x, y, z) < 1.12; }
    if (isTopCloth(c) || isLegCloth(c)) { return true; }
    if (/Hand/.test(limb)) { return !P.bareForearms && armProgress(P, x, y, z) < 1.015; }
    if (/UpperArm|Forearm/.test(limb)) { return armProgress(P, x, y, z) < (P.bareForearms ? 0.43 : 0.995); }
    if (/Foot|Toe|Calf/.test(limb) && y <= P.shoeTopY + 0.008 * S) { return false; }
    if (P.bareCalves && y < P.knee[1] - 0.01 * S) { return false; }
    return y > P.cuffEndY + 0.008 * S;
  },
};

/* 9. gown (dress-evening): black silk floor-length evening dress with velvet waist and silk straps ---- */

const gown = {
  place: "garment",
  under: [0.005, 0.008, 0.005],
  make(body, kit) {
    const P = profileOf(body), { S } = P, k = modeller(kit.q);
    const bodiceTop = P.sp2[1] + 0.055 * S, waistY = P.sp0[1] - 0.01 * S, hemY = 0.012 * S;
    const shell = P.coreShell;
    // how far the bodice's upper edge dips, all round
    const scoop = (ang) => {
      const xAbs = abs(cos(ang));
      return S * mix(0.052 + 0.042 * bell(xAbs, 0, 0.35),
        0.03 + 0.036 * bell(xAbs, 0, 0.22) - 0.02 * bell(xAbs, 0.55, 0.22), ease(-0.2, 0.4, sin(ang)));
    };
    const f = (u, v) => {
      const yLinear = mix(bodiceTop, hemY, v), ang = u * TAU;
      const y = max(hemY, yLinear - (1 - ease(0, 0.22, v)) * scoop(ang));
      if (y >= P.knee[1] - 0.02 * S) {
        const p = shell(u, y, 0.008 * S);
        return [p[0], y, p[2]];
      }
      const kP = shell(u, P.knee[1] - 0.02 * S, mix(0.008, 0.034, ease(P.knee[1] - 0.02 * S, P.knee[1] - 0.12 * S, y)) * S);
      const lowT = ease(P.knee[1] - 0.02 * S, hemY, y);
      const flare = 1 + 0.72 * lowT, train = -0.065 * S * lowT;
      const flute = 0.024 * S * ease(0.36, 1, v) * (0.6 * sin(u * TAU * 7 + 1) + 0.4 * sin(u * TAU * 11));
      const px = kP[0] * flare, pz = (kP[2] - kP[4]) * flare;
      return add([px, y, kP[4] + train + pz], unit([px, 0, pz]), flute);
    };
    const keepHip = shell.keep(P.knee[1] - 0.02 * S, 0.008 * S);
    const Srf = drape(48, 26, f, {
      wrap: true, wide: (v) => 1 + 0.48 * ease(0.4, 0.96, v),
      hold: (u, v) => ease(0.46, 0.26, v), stiff: 0.05, steps: 36,
      solid: (p) => { keepHip(p, 1.005); p[1] = max(p[1], hemY); },
    });
    const vw = level(Srf, 0.25, waistY);
    const On = ground(k.paint("silk", 0x1c1a22, 0.56), max(38, k.s(64)), max(20, k.s(30)), Srf,
      { wrap: true, thick: 0.002 * S, inner: 0 });
    lie(k, () => k.paint("velvet", 0x1c1a22).band(On, (t) => [t, mix(vw, level(Srf, t, waistY), 0.7)],
      0.028 * S, 0.0038 * S, { m: On.across, n: 6, loop: true }));

    const yk = modeller(kit.q);
    const yTop = P.neckBaseY + 0.004 * S, napeExtra = min(0.01 * S, max(0, P.napeTopY - yTop)), yBot = bodiceTop - 0.095 * S;
    const Y = (u, v) => {
      const sa = sin(u * TAU), sideAmt = abs(cos(u * TAU));
      const neckEdge = yTop - 0.015 * S * max(0, sa) ** 3 + napeExtra * max(0, -sa) ** 4;
      const y = mix(neckEdge, yBot, v);
      // it stays as wide as the bodice up to the edge, or there is a gap under the arm
      const edge = bodiceTop - scoop(u * TAU), tuckIn = 0.0115 * ease(edge + 0.004 * S, edge - 0.03 * S, y);
      const pad = (mix(0.0022, 0.0042 + 0.0016 * sideAmt ** 3, ease(0, 0.25, v)) - tuckIn) * S;
      const p = y > P.neckBaseY ? P.neckShell(u, y, pad) : shell(u, y, pad);
      return [p[0], y, p[2]];
    };
    yk.paint("silk", 0x2c2630, 0.66).skin(max(24, yk.s(36)), max(8, yk.s(11)), Y, { wrap: true });
    const parts = [
      { geometry: k.out, limbs: UPPER_LIMBS, skirt: { hipY: P.pelv[1] + 0.02 * S, kneeY: P.knee[1], ankY: P.ank[1] } },
      { geometry: yk.out, limbs: UPPER_LIMBS },
    ];
    for (const s of SIDES) {
      parts.push(makeSleeve(kit.q, P, s, {
        surf: "silk", colour: 0x2c2630, end: 0.99, easeR: 0.003, easeBody: 0.0042, fat: 0.95, thick: 0.0014, shell, seed: 8,
      }));
    }
    return parts;
  },
  covers(x, y, z, limb, body) { // it reaches the floor: nothing of the legs shows
    const P = profileOf(body), c = P.clothAt(x, y, z);
    if (/Finger/.test(limb)) { return isTopCloth(c) && armProgress(P, x, y, z) < 1.12; }
    return !/Hand/.test(limb) || isTopCloth(c) || armProgress(P, x, y, z) < 1.015;
  },
};

/* 10. scarf (scarf-wool-red): red wool scarf wrapped twice round the neck with fringed front tail ---- */

const scarf = {
  place: "neck",
  make(body, kit) {
    const P = profileOf(body), { S } = P, k = modeller(kit.q);
    const coatPad = (kit.under?.[0] ?? 0) * 0.35;
    k.paint("knit", 0x611f23);
    const neckSample = (u, coil, v) => {
      const a = u * TAU, front = 0.5 + 0.5 * sin(a);
      const yBack = min(P.napeTopY + (0.008 - coil * 0.014) * S, P.chinY - 0.012 * S);
      const yFront = P.neckBaseY - (0.006 + coil * 0.014) * S;
      const yRing = mix(yBack, yFront, front ** 1.6);
      const y = yRing + (0.5 - v) * 0.036 * S;
      const nk = P.neckShell(u, y, 0);
      const shB = P.coreShell(u, min(P.neckBaseY, y), coatPad);
      const onShoulder = coil * 0.45 * ease(P.neckBaseY + 0.004 * S, P.neckBaseY - 0.026 * S, y);
      const bx = mix(nk[0], shB[0], onShoulder), bz = mix(nk[2], shB[2], onShoulder);
      const dir = unit([bx, 0, bz - P.neckZMid]);
      const swell = (0.0055 + coil * 0.0085 + (0.003 + coil * 0.004) * front ** 2) * S
        + 0.0065 * S * sin(v * PI) + 0.0018 * S * sin(a * 3 + coil * 2) + coatPad * coil * 0.45;
      return kit.over([bx + dir[0] * swell, y, bz + dir[2] * swell], 0.0075);
    };
    for (const coil of [0, 1]) {
      k.skin(max(24, k.s(36)), max(6, k.s(9)), (u, v) => neckSample(u, coil, v),
        { wrap: true, thick: 0.0042 * S, inner: 0.3 });
    }
    const topFront = neckSample(0.24, 1, 0.76), tailLen = 0.23 * S, tailW = 0.048 * S;
    const tail = (u, v) => {
      const y = topFront[1] - v * tailLen;
      const xCenter = 0.016 * S + 0.01 * S * v, x = xCenter + (2 * u - 1) * tailW * (1 + 0.05 * v);
      let ua = Math.atan2(1, x / max(0.1 * S, P.sh[0] * 0.85)) / TAU; if (ua < 0) { ua += 1; }
      const chest = P.coreShell(ua, y, 0.018 * S);
      const z = mix(topFront[2] + 0.006 * S, chest[2], ease(0, 0.3, v));
      const ripple = 0.0025 * S * wave((2 * u - 1) * 3.5 + v * 7, 4) * ease(0.08, 0.45, v);
      const raw = [x, y, z + ripple];
      return kit.over(raw, 0.008 + max(0, ripple));
    };
    k.skin(max(8, k.s(14)), max(12, k.s(20)), tail, { thick: 0.0055 * S });
    const nFringe = kit.low ? 10 : 16;
    for (let i = 0; i < nFringe; i++) {
      const u = 0.05 + (0.9 * i) / (nFringe - 1), p0 = tail(u, 0.99);
      const sway = 0.005 * S * wave(i * 1.9, 2);
      k.tube([p0, add(p0, [sway * 0.5, -0.02 * S, 0.0015 * S]), add(p0, [sway, -0.04 * S, 0.001 * S])],
        (t) => (0.002 + 0.0009 * bell(t, 0.1, 0.15)) * S, { n: 4, m: 4 });
    }
    return [{ geometry: k.out, limbs: ["Neck", "Spine2", "Spine1", "L_Clavicle", "R_Clavicle"] }];
  },
  covers: () => false,
};

/* 11. square (scarf-silk-blue): printed sea-blue silk square knotted closely at the neck ---- */

const square = {
  place: "neck",
  make(body, kit) {
    const P = profileOf(body), { S } = P, k = modeller(kit.q);
    const K = (u, v) => {
      const a = (0.2 + u) % 1, ang = a * TAU;
      const backPt = max(0, -sin(ang)) ** 1.8, frontPt = max(0, sin(ang - 0.25)) ** 2;
      const drop = (0.036 + 0.044 * backPt + 0.042 * frontPt) * S;
      const yTop = min(P.chinY - 0.018 * S, P.neckBaseY + 0.022 * S) - 0.014 * S * (0.5 + 0.5 * sin(ang)) ** 2;
      const y = yTop - v * drop;
      const neckB = P.neckShell(a, y, 0);
      const lowB = P.coreShell(a, min(P.neckBaseY, y), 0);
      const base = lerp(neckB, lowB, ease(0.12, 0.82, v * (0.45 + 0.55 * max(backPt, frontPt))));
      const dir = unit([base[0], 0, base[2] - P.neckZMid]);
      const pad = (0.0045 + 0.0075 * v + 0.005 * frontPt) * S + 0.0016 * S * wave(u * 10 + v * 4, 2) * v;
      const raw = [base[0] + dir[0] * pad, y, base[2] + dir[2] * pad];
      return lerp(raw, kit.over(raw, 0.007), ease(0.04, 0.26, v));
    };
    k.paint("print", 0xffffff).skin(max(22, k.s(36)), max(8, k.s(12)), K, {
      thick: 0.0014 * S, inner: 0,
      uv: (u, v) => [clamp(0.06 + 0.88 * u), clamp(0.06 + 0.88 * (0.48 * u + 0.52 * v))],
    });
    k.paint("silk", 0x16406b).tube((t) => K(t, 1), 0.0022 * S, { m: 42, n: 5, round: true });
    const knot = add(K(0.99, 0.72), [0, 0, 0.005 * S]);
    k.paint("silk", 0x16406b).tube([
      add(knot, [-0.008 * S, 0.003 * S, 0]), add(knot, [0.008 * S, -0.003 * S, 0.003 * S])],
      [0.013 * S, 0.0095 * S], { m: 4, n: 8, dome: 0.5 });
    for (const [side, len, spread, uOff] of [[1, 0.125, 0.025, 0.14], [-1, 0.105, -0.015, 0.6]]) {
      const T = (u, v) => {
        const w = sin(clamp(v * 1.12, 0.07, 0.96) * PI) * 0.022 * S;
        const y = knot[1] - 0.006 * S - v * len * S;
        const x = knot[0] + spread * S * v + (2 * u - 1) * w;
        const cz = mix(knot[2], P.coreShell(0.21, y, (0.018 + 0.005 * (side > 0 ? 1 : 0.4)) * S)[2], ease(0, 0.4, v));
        const raw = [x, y, cz + 0.002 * S * sin(u * PI) + 0.0018 * S * wave(v * 8 + side)];
        return kit.over(raw, 0.0075 + 0.0025 * (side > 0));
      };
      k.paint("print", 0xffffff).skin(max(6, k.s(9)), max(8, k.s(12)), T, {
        thick: 0.0013 * S, inner: 0,
        uv: (u, v) => [clamp(uOff + 0.26 * u), clamp(0.14 + 0.8 * v)],
      });
      k.paint("silk", 0x16406b).tube((t) => (t < 0.5 ? T(0, t * 2) : T(1, (1 - t) * 2)), 0.0021 * S, { m: 20, n: 5 });
    }
    return [{ geometry: k.out, limbs: ["Neck", "Spine2", "L_Clavicle", "R_Clavicle"] }];
  },
  covers: () => false,
};

/* 12. raincoat-small (raincoat-child): yellow raincoat for children only ---- */

const raincoatSmall = {
  place: "garment",
  under: [0.018, 0.02, 0.012],
  make(body, kit) {
    const P = profileOf(body), { S } = P;
    const hemY = P.knee[1] + 0.04 * S, topB = P.neckBaseY - 0.042 * S, botB = P.pelv[1] + 0.08 * S;
    return tailoredGarment(kit.q, body, {
      scarf: kit.scarf, surf: "shell", colour: 0xcf9a30, lining: 0xf0e2b8, hemY, flare: 1.22, over: 0.028, wide: 1.07,
      neckSpec: { tall: 0.034, fall: 0.022, end: [0.042, 0.046] },
      sleeve: [0.98, 1.12, 0], horn: 0xf5f0e4, easeBody: 0.016, easeArm: 0.009, strideEase: 0.04,
      buttons: count(4, (i) => [0.028, mix(topB, botB, i / 3), 0.014]),
      pockets: [[0.19, P.pelv[1] + 0.02 * S, 0.145, 0.125, 0], [0.81, P.pelv[1] + 0.02 * S, 0.145, 0.125, 0]],
    }).parts;
  },
  covers(x, y, z, limb, body) {
    const P = profileOf(body), { S } = P;
    return hideTop(x, y, z, limb, body, { hemCut: P.knee[1] + 0.07 * S, sleeveEnd: 0.985 });
  },
};

// What of a neck goes inside what every collar is cut to: (x, y, z) → where a corner of the skin that
// is added there goes, own(x, y, z) → where one of its own goes (wide shoulders begin above a neckline),
// cut(y, z, scarf) → metres over the edge where the collar the figure came in ends.
export function nape(body) {
  const { neckShell, neckBaseY, neckZMid: mid, sp2, S } = profileOf(body);
  // all but the front, which an open collar shows
  const side = (x, z) => max(ease(mid + 0.035 * S, mid + 0.005 * S, z), ease(0.034 * S, 0.048 * S, abs(x)));
  const slim = (x, y, z) => {
    const r = hypot(x, z - mid), most = neckShell(Math.atan2(z - mid, x) / TAU, y, -0.002 * S)[3];
    // (a thin neck widens to it at the sides and behind, or one looks down between the two)
    const k = r > most ? mix(0.94, 1, ease(mid - 0.02 * S, mid + 0.03 * S, z)) * (most / r)
      : mix(1, most / max(r, 1e-4), side(x, z));
    return [x * k, y, mid + (z - mid) * k];
  };
  slim.own = (x, y, z) => {
    // (well under the neckline a back may be narrower than the neck is taken to be)
    const r = hypot(x, z - mid), deep = mix(1, 0.8, ease(neckBaseY, neckBaseY - 0.04 * S, y));
    const most = neckShell(Math.atan2(z - mid, x) / TAU, y, -0.003 * S)[3] * deep;
    const k = r > most ? mix(1, most / r, side(x, z) * ease(neckBaseY + 0.045 * S, neckBaseY + 0.018 * S, y)) : 1;
    return [x * k, y, mid + (z - mid) * k];
  };
  slim.cut = (y, z, scarf) => max(
    y - (scarf ? neckBaseY - 0.038 * S : neckBaseY - 0.003 * S),
    y > sp2[1] + 0.015 * S ? mid + 0.026 * S - z : -1,
  );
  return slim;
}

export const CLOTH = Object.freeze({
  coat, blazer, raincoat, puffer, shirt, knit, lounge, linen, gown, scarf, square,
  "raincoat-small": raincoatSmall,
});
