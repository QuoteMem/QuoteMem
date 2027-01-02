/* Twelve wearable forms of the shop (shoes, bags, accessories and the dog's harness), built to the
   measure of whatever figure tries them on (real-shop-body.js) from the helpers of real-shop-pieces.js. */

import * as THREE from "./three.js";
import { spline, modeller, normal, shoe, buckle, onto, pouch, ease, bell, oval, wave } from "./real-shop-pieces.js";

const { PI, sin, cos, abs, min, max, hypot, floor, round, sign, sqrt, ceil, atan2 } = Math;
const TAU = 2 * PI, SIDES = [1, -1], BRASS = 0xc9a25c, STEEL = 0xc4c8cc, COGNAC = 0x643f2b, NAVY = 0x192133;
const mix = (a, b, t) => a + (b - a) * t, clamp = (x, a = 0, b = 1) => min(b, max(a, x));
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k], sub = (a, b) => add(a, b, -1);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const long = (a) => hypot(a[0], a[1], a[2]), unit = (a) => { const l = long(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const lerp = (a, b, t) => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)];
const pow = (c, k) => sign(c) * abs(c) ** k, across = (sq) => (u, v, U, V) => [0.5 + 0.5 * pow(cos(u * TAU), sq), V];
const isLow = (k) => k === "low" || k?.tier === "low" || k?.low === true || (typeof k?.q === "number" && k.q < 0.8);
const isHuman = (b) => Boolean(b?.joint("L_Finger1") && b?.joint("R_Foot"));
const isDog = (b) => Boolean(b && !b.joint("L_Finger1") && b.limbs.some((l) => /(^|_)Tail\d*$/i.test(l)));
const RAYS = Array.from({ length: 16 }, (_, i) => { const y = 1 - (i + 0.5) / 8,
  r = sqrt(1 - y * y); return [r * cos(i * 2.39996), y, r * sin(i * 2.39996)]; });

function underOf(kit) {
  const [shoulder, chest, wrist] = kit?.under ?? [0, 0, 0];
  return { shoulder, chest, wrist, over: kit?.over ?? ((p) => p) };
}

function shadeOpen(o) {
  const p = o.p, idx = o.i, nrm = o.n, col = o.c, nv = p.length / 3;
  let x0 = 1e9, y0 = 1e9, z0 = 1e9, x1 = -1e9, y1 = -1e9, z1 = -1e9;
  for (let i = 0; i < p.length; i += 3) {
    if (p[i] < x0) { x0 = p[i]; } if (p[i] > x1) { x1 = p[i]; }
    if (p[i + 1] < y0) { y0 = p[i + 1]; } if (p[i + 1] > y1) { y1 = p[i + 1]; }
    if (p[i + 2] < z0) { z0 = p[i + 2]; } if (p[i + 2] > z1) { z1 = p[i + 2]; }
  }
  const c = max(0.006, max(x1 - x0, y1 - y0, z1 - z0) / 48), inv = 1 / c;
  const X = ceil((x1 - x0) * inv) + 1, Y = ceil((y1 - y0) * inv) + 1, Z = ceil((z1 - z0) * inv) + 1, XY = X * Y;
  const full = new Uint8Array(XY * Z);
  for (let t = 0; t < idx.length; t += 3) {
    const a = idx[t] * 3, b = idx[t + 1] * 3, d = idx[t + 2] * 3, ax = p[a], ay = p[a + 1], az = p[a + 2];
    const bx = p[b] - ax, by = p[b + 1] - ay, bz = p[b + 2] - az, dx = p[d] - ax, dy = p[d + 1] - ay, dz = p[d + 2] - az;
    const steps = ceil(max(hypot(bx, by, bz), hypot(dx, dy, dz)) * inv), den = steps || 1;
    for (let i = 0; i <= steps; i++) {
      const si = i / den;
      for (let j = 0; j <= steps - i; j++) {
        const sj = j / den;
        full[floor((az + bz * si + dz * sj - z0) * inv) * XY + floor((ay + by * si + dy * sj - y0) * inv) * X + floor((ax
          + bx * si + dx * sj - x0) * inv)] = 1;
      }
    }
  }
  for (let v = 0; v < nv; v++) {
    const v3 = v * 3, nx = nrm[v3], ny = nrm[v3 + 1], nz = nrm[v3 + 2];
    const ox = p[v3] + nx * c * 1.8 - x0, oy = p[v3 + 1] + ny * c * 1.8 - y0, oz = p[v3 + 2] + nz * c * 1.8 - z0;
    let sum = 0, all = 0;
    for (let r = 0; r < 16; r++) {
      const [rx, ry, rz] = RAYS[r], w = rx * nx + ry * ny + rz * nz + 0.15;
      if (w <= 0) { continue; }
      all += w; let free = 1;
      for (let s = 0.4; s < 9; s *= 1.5) {
        const sc = s * c, gx = floor((ox + rx * sc) * inv), gy = floor((oy + ry * sc) * inv), gz = floor((oz + rz * sc) * inv);
        if (gx < 0 || gy < 0 || gz < 0 || gx >= X || gy >= Y || gz >= Z) { break; }
        if (full[gz * XY + gy * X + gx]) { free = min(1, s / 12); break; }
      }
      sum += w * free;
    }
    col[v * 4 + 3] = round(255 * mix(0.25, 1, sum / (all || 1)));
  }
}

function toGeometry(k, skipOpen = false) {
  const o = k.out; if (!skipOpen) { shadeOpen(o); }
  const box = [0, 1, 2].map((a) => { let lo = 1e9, hi = -1e9; for (let i = a; i < o.p.length; i += 3) { lo = min(lo,
    o.p[i]); hi = max(hi, o.p[i]); } return [lo, hi]; });
  const nb = new Int8Array((o.n.length / 3) * 4);
  for (let i = 0, j = 0; i < o.n.length; i += 3, j += 4) { const u = unit([o.n[i], o.n[i + 1], o.n[i
    + 2]]); nb[j] = round(u[0] * 127); nb[j + 1] = round(u[1] * 127); nb[j + 2] = round(u[2] * 127); }
  const g = new THREE.BufferGeometry(), set = (n, arr, sz, norm = false) => g.setAttribute(n, new THREE.BufferAttribute(arr, sz,
    norm));
  set("position", new Float32Array(o.p), 3); set("normal", nb, 4, true); set("uv", new Float32Array(o.t), 2);
  set("color", new Uint8Array(o.c), 4, true); set("surf", new Uint8Array(o.s), 4);
  g.setIndex(new THREE.BufferAttribute(new Uint32Array(o.i), 1));
  g.boundingBox = new THREE.Box3(new THREE.Vector3(box[0][0], box[1][0], box[2][0]), new THREE.Vector3(box[0][1], box[1][1],
    box[2][1]));
  g.boundingSphere = g.boundingBox.getBoundingSphere(new THREE.Sphere());
  return g;
}

function tallOf(body) {
  let lo = 1e9, hi = -1e9;
  for (let i = 1; i < body.points.length; i += 3) { lo = min(lo, body.points[i]); hi = max(hi, body.points[i]); }
  return max(0.4, hi - lo);
}

/* Footwear ---- */

const SHOE_SPECS = {
  runner: { surf: "knit", colour: 0xe4e2da, foam: 0xf0eee6, sole: 0xb07a34, heel: 0.03, toe: 0.05, dip: 0.022, lining: 0xc9c5ba,
    soft: "velvet", rim: [0.0055, "knit", 0xd6d2c6], laces: [0xf7f5ef], stripe: 0xc98222, trim: ["shell", 0xd8d5cb], up: 0.03 },
  oxford: { slim: 0.2, colour: COGNAC, sole: 0x3c2417, cap: true, laces: [0x3b2114], trim: ["leather", 0x5b3826] },
  boot: { colour: 0x5a402e, sole: 0x2b1c13, open: [-0.082, 0.05, 0.036, 0.1, 0.108], shaft: 0.07, dip: 0.004, toe: 0.05,
    heel: 0.034, welt: 0.007, lugs: true, rim: [0.007, "leather", 0x4b2d1a], laces: [0xa87a3a, 7], eyes: true, lining: 0x9a7650,
    trim: ["leather", 0x523927] },
  slipper: { surf: "wool", colour: 0x85868a, sole: 0x9c6f45, heel: 0.006, toe: 0.05, open: [-0.05, 0.078, 0.036, 0.056, 0.07],
    dip: 0.009, welt: 0.003, soft: "velvet", lining: 0xe8dfcd, rim: [0.0065, "velvet", 0xe8dfcd] },
};

const feetCache = new WeakMap();
function measureFeet(body) {
  if (feetCache.has(body)) { return feetCache.get(body); }
  const out = { moldedTallBoots: false, moldedMidBoots: false };
  for (const [side, flip] of [["L", 1], ["R", -1]]) {
    const fL = `${side}_Foot`, tL = `${side}_Toe0`, cL = `${side}_Calf`;
    const ankle = body.joint(fL), toe = body.joint(tL), knee = body.joint(cL);
    const fwd = unit([toe[0] - ankle[0], 0, toe[2] - ankle[2]]), lat = [fwd[2], 0, -fwd[0]];
    let soleY = 1e9, minF = 1e9, maxF = -1e9, minL = 1e9, maxL = -1e9;
    for (let i = 0; i < body.count; i++) {
      if (body.limbs[i] !== fL && body.limbs[i] !== tL) { continue; }
      const x = body.points[i * 3], y = body.points[i * 3 + 1], z = body.points[i * 3 + 2];
      soleY = min(soleY, y);
      if (y <= ankle[1] * 0.66) {
        const dx = x - ankle[0], dz = z - ankle[2], pf = dx * fwd[0] + dz * fwd[2], pl = dx * lat[0] + dz * lat[2];
        minF = min(minF, pf); maxF = max(maxF, pf); minL = min(minL, pl); maxL = max(maxL, pl);
      }
    }
    const legCut = body.girth(ankle[1] * 1.25, [cL, fL]);
    let ankL = 0, ankF = 0, cuffW = 0.042;
    if (legCut) {
      const dx = legCut[3] - ankle[0], dz = legCut[4] - ankle[2];
      ankF = dx * fwd[0] + dz * fwd[2]; ankL = dx * lat[0] + dz * lat[2]; cuffW = min(legCut[1], legCut[2]);
    }
    const scale = ankle[1] / 0.1, trousers = cuffW > 0.0442 * scale;
    if (!trousers && knee) {
      let maxDrop = 0, prevW = null;
      for (let s = 0; s <= 10; s++) {
        const g = body.girth(mix(ankle[1], knee[1], 0.58 + 0.34 * (s / 10)), [cL]);
        if (g) { if (prevW !== null) { maxDrop = max(maxDrop, prevW - g[1]); } prevW = g[1]; }
      }
      if (maxDrop > 0.0024 * scale) { out.moldedTallBoots = true; }
    }
    out[side] = { flip, ankle, fwd, lat, soleY, len: max(0.16, maxF - minF), wid: max(0.065, maxL - minL), ankL, ankF, cuffW,
      trousers, scale, midF: (minF + maxF) / 2, midL: (minL + maxL) / 2 };
  }
  if (!out.L.trousers && !out.R.trousers && (out.L.cuffW / out.L.scale
    + out.R.cuffW / out.R.scale) * 0.5 > 0.036) { out.moldedMidBoots = true; }
  feetCache.set(body, out); return out;
}

function makeShoes(kind) {
  const spec = SHOE_SPECS[kind], openZ = (spec.open ?? [-0.07])[0], isBoot = Boolean(spec.shaft), isLowCut = kind === "slipper";
  const fitsShoe = (b) => isHuman(b) && !measureFeet(b).moldedTallBoots && (isBoot || !measureFeet(b).moldedMidBoots);
  const limbs = isBoot ? ["L_Foot", "L_Toe0", "L_Calf", "R_Foot", "R_Toe0", "R_Calf"] : ["L_Foot", "L_Toe0", "R_Foot", "R_Toe0"];
  return {
    place: "feet", fits: fitsShoe,
    make(body, kit) {
      if (!fitsShoe(body)) { return []; }
      const feet = measureFeet(body), low = isLow(kit), q = low ? 0.2 : 0.82;
      const one = modeller(q); shoe(one, low && spec.laces ? { ...spec, laces: [spec.laces[0], 3] } : spec); shadeOpen(one.out);
      const src = one.out, nV = src.p.length / 3;
      let srcMinY = 1e9; for (let v = 1; v < src.p.length; v += 3) { srcMinY = min(srcMinY, src.p[v]); }
      const k = modeller(q), dst = k.out;
      for (const side of ["L", "R"]) {
        const f = feet[side], base = dst.p.length / 3, flip = f.flip, kz = (f.len + 0.009) / 0.298;
        const kx = max(kz * 0.93, (f.wid + 0.007) / 0.116), ky = mix(kz, 1, 0.3);
        const colSc = clamp(f.trousers ? min(0.95, (f.cuffW - 0.009) / (0.044 * kx)) : 1, 0.72, 1.04);
        for (let v = 0; v < nV; v++) {
          const sx = src.p[v * 3] * flip, sy = src.p[v * 3 + 1] - srcMinY;
          let sz = src.p[v * 3 + 2];
          if (isBoot && f.trousers && sy > 0.105 && sz > openZ + 0.046) { sz = openZ + 0.046 + (sz - openZ - 0.046) * 0.25; }
          const t = ease(0.02, 0.082, sy), sc = mix(1, colSc, ease(0.052, 0.135, sy));
          const pl = mix(f.midL + sx * kx, f.ankL + sx * kx * sc, t), pf = mix(f.midF + sz * kz, f.ankF
            + (sz - openZ) * kz * sc, t);
          dst.p.push(f.ankle[0] + f.lat[0] * pl + f.fwd[0] * pf, f.soleY + sy * ky, f.ankle[2] + f.lat[2] * pl + f.fwd[2] * pf);
          const nx = src.n[v * 3] * flip, ny = src.n[v * 3 + 1], nz = src.n[v * 3 + 2];
          const wn = unit([f.lat[0] * nx + f.fwd[0] * nz, ny, f.lat[2] * nx + f.fwd[2] * nz]);
          dst.n.push(wn[0], wn[1], wn[2]); dst.t.push(src.t[v * 2], src.t[v * 2 + 1]);
          dst.c.push(src.c[v * 4], src.c[v * 4 + 1], src.c[v * 4 + 2], src.c[v * 4 + 3]);
          dst.s.push(src.s[v * 4], src.s[v * 4 + 1], src.s[v * 4 + 2], src.s[v * 4 + 3]);
        }
        for (let t = 0; t < src.i.length; t += 3) {
          const a = base + src.i[t], b = base + src.i[t + 1], c = base + src.i[t + 2];
          if (flip > 0) { dst.i.push(a, b, c); } else { dst.i.push(a, c, b); }
        }
      }
      return [{ geometry: toGeometry(k, true), limbs }];
    },
    covers(x, y, z, limb, body) {
      if (!/^[LR]_(Foot|Toe0|Calf)$/.test(limb) || !fitsShoe(body)) { return false; }
      if (limb.endsWith("Toe0")) { return true; }
      const f = measureFeet(body)[limb[0]], kz = (f.len + 0.009) / 0.298, kx = max(kz * 0.93, (f.wid + 0.007) / 0.116);
      const ky = mix(kz, 1, 0.3), h = y - f.soleY;
      if (h < 0.048 * ky) { return true; }
      const dx = x - f.ankle[0], dz = z - f.ankle[2], pf = dx * f.fwd[0] + dz * f.fwd[2] - f.ankF, pl = dx * f.lat[0]
        + dz * f.lat[2] - f.ankL;
      if (f.trousers) {
        if (h > 0.148 * ky) { return false; }
        if (limb.endsWith("Foot") && abs(pl) < f.cuffW - 0.008 && abs(pf) < 0.082 * kz) { return true; }
        if (h > 0.125 * ky) { return false; }
        if (pf > 0.042 * kz && h < 0.112 * ky) { return true; }
        return limb.endsWith("Foot") && h < 0.106 * ky && !(abs(pl) > max(f.cuffW - 0.005, 0.058 * kx) && h > 0.048 * ky);
      }
      return h <= (isBoot ? 0.158 : isLowCut ? 0.058 : 0.088) * ky;
    },
  };
}

/* Right-hand carry pieces: Tote, Clutch, Umbrella ---- */

function carryJoints({ arm = [0, 0.05, 0.03], elbow = [0, 0, -0.1], wrist = [0.04, 0, 0.05], curl = 0.74, thumb = [0.24, -0.34,
  0.36] }) {
  const j = { R_UpperArm: arm, R_Forearm: elbow, R_Hand: wrist, R_Finger0: thumb, R_Finger01: [0.12, -0.2, 0.35],
    R_Finger02: [0, -0.1, 0.28] };
  for (let f = 1; f <= 4; f++) { j[`R_Finger${f}`] = [0, 0, curl]; j[`R_Finger${f}1`] = [0, 0,
    curl * 1.05]; j[`R_Finger${f}2`] = [0, 0, curl * 0.85]; }
  return j;
}

function rightHandFrame(body) {
  const wr = body.joint("R_Hand"), f1 = body.joint("R_Finger1"), f2 = body.joint("R_Finger2"), f4 = body.joint("R_Finger4"),
    f21 = body.joint("R_Finger21");
  const uHand = unit(sub(f2, wr)), raw = sub(f1, f4), uThumb = unit(add(raw, uHand, -dot(raw, uHand))),
    uPalm = unit(cross(uThumb, uHand));
  const grip = add(lerp(f2, f21, 0.42), uPalm, 0.017 * (long(sub(f2, wr)) / 0.095));
  return { uHand, uThumb, uPalm, grip, scale: clamp(tallOf(body) / 1.75, 0.78, 1.04) };
}

const tote = {
  place: "carry", fits: isHuman,
  carry: Object.freeze({ arm: "R", swing: 0.24, lag: 0.16, joints: Object.freeze(carryJoints({ arm: [0, 0.05, 0.02], elbow: [0,
    0, -0.08], curl: 0.76 })) }),
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    const { chest } = underOf(kit), { uHand, uThumb, uPalm, grip, scale } = rightHandFrame(body);
    const down = unit(add(add(uHand, uPalm, 0.06 - chest * 2.6), uThumb, -0.22)), out = unit(cross(uThumb, down)),
      up = down.map((c) => -c), fwd = unit(cross(up, out));
    const drop = 0.425 * scale, base = add(add(grip, down, drop), out, 0.018), k = modeller(isLow(kit) ? 0.5 : 0.9);
    k.put({ at: base, axes: [fwd, up, out], size: scale }, () => {
      const D = 0x5a3c2a, hide = () => k.paint("strap", D);
      const S = pouch(k.paint("leather", 0x775541), [[0.006, 0.13, 0.048], [0.007, 0.158, 0.064], [0.03, 0.168, 0.072], [0.15,
        0.176, 0.068], [0.285, 0.184, 0.052]], { thick: 0.0035, back: ["velvet", 0x6a4a32], sag: 0.007 });
      k.slab(0.3, 0.004, 0.116, [0, 0.004, 0], 0.03);
      hide().band(S, (t) => [t, 0.04], 0.018, 0.003, { m: 42, n: 6, loop: true }).band(S, (t) => [t, 0.09], 0.05, 0.003,
        { m: 42, n: 6, loop: true });
      const apexY = drop / scale;
      for (const z of [0, 0.5]) {
        const sideZ = (z ? -1 : 1) * 0.0055, [a, b] = [0.17, 0.33].map((u) => {
          hide().band(S, [[u + z, 0.5], [u + z, 0.3], [u + z, 0.13]], 0.024, 0.004, { m: 8 }); k.paint("brass", BRASS);
          onto(k, S, u + z, 0.13, 0.002, () => k.ring([0, 0.006, 0], 0.011, 0.011, 0.0022, { flat: true, m: 14 }));
          onto(k, S, u + z, 0.42, 0.003, () => k.stud([0, 0, 0], [0, 1, 0], 0.004, 0.003));
          return add(S(u + z, 0.13), normal(S, u + z, 0.13), 0.007);
        });
        k.paint("leather", D).tube([a, [mix(a[0], -0.026, 0.38), mix(a[1], apexY - 0.008, 0.38), mix(a[2], sideZ, 0.42)], [-0.022,
          apexY - 0.002, sideZ], [0, apexY + 0.002, sideZ * 0.7], [0.022, apexY - 0.002, sideZ], [mix(b[0], 0.026, 0.38),
          mix(b[1], apexY - 0.008, 0.38), mix(b[2], sideZ, 0.42)], b], 0.0058, { m: 22 });
      }
      const p = add(S(0.17, 0.13), [0.004, -0.115, 0.016]);
      k.paint("leather", 0x775541).slab(0.034, 0.055, 0.004, p, 0.003, 0.001).tube([add(p, [0, 0.05, 0.002]), add(p, [-0.004,
        0.115, -0.002])], [0.003, 0.0012], { m: 3, n: 6, up: [0, 0, 1] });
    });
    return [{ geometry: toGeometry(k), bone: "R_Hand" }];
  },
  covers: () => false,
};

const clutch = {
  place: "carry", fits: isHuman,
  carry: Object.freeze({ arm: "R", swing: 0.28, lag: 0.13, joints: Object.freeze(carryJoints({ arm: [0, 0.05, 0.04], elbow: [0,
    0, -0.2], wrist: [0.04, 0, 0.04], curl: 0.44, thumb: [0.18, -0.22, 0.28] })) }),
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    const { chest } = underOf(kit), { uHand, uThumb, uPalm, grip, scale } = rightHandFrame(body);
    const down = unit(add(add(uHand, uPalm, 0.06 - chest * 1.6), uThumb, -0.18)), out = unit(cross(uThumb, down)),
      up = down.map((c) => -c), fwd = unit(cross(up, out));
    const k = modeller(isLow(kit) ? 0.52 : 0.94);
    k.put({ at: add(add(grip, down, 0.132 * scale), out, 0.01), axes: [fwd, up, out], size: scale }, () => {
      const S = pouch(k.paint("leather", 0x571a27), [[0, 0.012, 0.002], [0.003, 0.116, 0.017], [0.022, 0.127, 0.024], [0.09,
        0.129, 0.021], [0.138, 0.124, 0.015], [0.15, 0.106, 0.008], [0.154, 0.008, 0.001]], { sq: 0.36, nv: 16, soft: 0.01 });
      k.patch(S, 24, 10, (a, b) => [mix(0.012, 0.488, a), b * (0.56 - 0.24 * abs(2 * a - 1) ** 1.7)], 0.003).paint("brass",
        BRASS);
      onto(k, S, 0.25, 0.51, 0.004, () => k.lathe([[0, 0], [0.013, 0], [0.013, 0.003], [0.008, 0.0045], [0.007, 0.008], [0,
        0.01]], 20, 0.001));
      const at = spline([[-0.118, 0.142, 0.004], [-0.112, 0.095, 0.024], [-0.072, 0.044, 0.031], [0, 0.026, 0.033], [0.072,
        0.044, 0.031], [0.112, 0.095, 0.024], [0.118, 0.142, 0.004]]), n = k.q < 1 ? 28 : 42;
      for (let i = 0; i < n; i++) {
        const p0 = at(i / n), p1 = at((i + 1) / n), p = lerp(p0, p1, 0.5), d = sub(p1, p0), L = max(0.0052, long(d) * 0.68),
          T = unit(d), a = unit(cross(T, [0, 0, 1])), b = i & 1 ? a : cross(T, a);
        k.tube((t) => add(add(p, T, L * cos(t * TAU)), b, 0.003 * sin(t * TAU)), 0.001, { loop: true, m: 6, n: 4, up: cross(T,
          b) });
      }
    });
    return [{ geometry: toGeometry(k), bone: "R_Hand" }];
  },
  covers: () => false,
};

const umbrella = {
  place: "carry", fits: isHuman,
  carry: Object.freeze({ arm: "R", swing: 0.2, lag: 0.16, joints: Object.freeze(carryJoints({ arm: [0, 0.05, 0.02], elbow: [0,
    0, -0.34], wrist: [0.02, 0.05, -0.04], curl: 0.78 })) }),
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    const { chest } = underOf(kit), { uHand, uThumb, uPalm, grip, scale } = rightHandFrame(body);
    const stickUp = unit(add(add(uThumb, uHand, -0.48), uPalm, -0.22)), crookBack = unit(add(uHand, stickUp, -dot(uHand,
      stickUp))), side = unit(cross(stickUp, crookBack));
    const umbSc = clamp(scale, 0.8, 1), tipAt = add(add(grip, stickUp, -0.775 * umbSc), side, -(0.022 + chest * 0.5)),
      k = modeller(isLow(kit) ? 0.52 : 1);
    k.put({ at: tipAt, axes: [crookBack, stickUp, side], size: umbSc }, () => {
      k.paint("steel", STEEL).tube([[0, 0, 0], [0, 0.1, 0]], 0.0042, { m: 3, n: 10, round: true }).tube([[0, 0.7, 0], [0, 0.77,
        0]], 0.005, { m: 2, round: true }).paint("brass", BRASS).lathe([[0, 0.075], [0.008, 0.075], [0.0095, 0.1], [0, 0.1]], 16);
      const at = spline([[0.09, 0.01], [0.12, 0.014], [0.35, 0.021], [0.55, 0.026], [0.68, 0.029], [0.705, 0.027]]),
        on = (t) => [cos(t * TAU), 0, sin(t * TAU)];
      k.paint("silk", NAVY, 0.55).skin(k.s(56), k.s(16), (u, v) => { const [y, r] = at(v), g = (u * 8 + v * 0.7) % 1; return add([
        0, y + 0.012 * v * v * (1 - abs(2 * ((u * 8) % 1) - 1)), 0], on(u), r * (1 - 0.2 * g ** 3 - 0.18 * bell(y, 0.52, 0.018)
        + 0.02 * wave(v * 30 + u * 20))); }, { wrap: true });
      k.tube((t) => add([0, 0.52, 0], on(t), 0.0265), [0.011, 0.0016], { loop: true, round: true, m: 24, n: 6,
        up: on }).paint("brass", BRASS).stud([0, 0.52, 0.0275], [0, 0, 1], 0.006, 0.003).lathe([[0, 0.76], [0.0105, 0.76],
        [0.0105, 0.785], [0, 0.785]], 16);
      for (let i = 0; i < 8; i++) { const d = on(i / 8 + 0.05); k.tube([add([0, 0.7, 0], d, 0.026), add([0, 0.722, 0], d,
        0.02)], 0.0017, { n: 5, m: 2 }); }
      k.paint("wood", 0x8c5a2e).tube([[0, 0.78, 0], [0, 0.85, 0], [0.004, 0.885, 0], [0.03, 0.915, 0], [0.065, 0.9, 0], [0.078,
        0.865, 0], [0.074, 0.84, 0]], (t) => 0.0105 - 0.0008 * ease(0.8, 1, t), { m: 28, n: 12, round: true });
    });
    return [{ geometry: toGeometry(k), bone: "R_Hand" }];
  },
  covers: () => false,
};

/* Backpack and Camera Strap ---- */

const TORSO_LIMBS = ["Pelvis", "Spine", "Spine1", "Spine2", "Neck", "L_Clavicle", "R_Clavicle"];
const PACK_LIMBS = [...TORSO_LIMBS, "L_UpperArm", "R_UpperArm"];
const STRAP_LIMBS = ["Spine1", "Spine2", "Neck", "Head", "L_Clavicle", "R_Clavicle"];

function torsoSurface(body, xTarget, y, front, band = 0.032) {
  let best = front ? -1e9 : 1e9, hit = false;
  for (const [x, z] of body.cut(y, PACK_LIMBS)) { if (abs(x - xTarget) <= band) { best = front ? max(best, z) : min(best,
    z); hit = true; } }
  if (hit) { return best; }
  const g = body.girth(y, TORSO_LIMBS); return g ? g[4] + (front ? g[2] : -g[2]) : 0;
}

function trueBackZ(body, y) {
  const ref = torsoSurface(body, 0, mix(body.joint("Pelvis")[1], body.joint("Spine2")[1], 0.45), false, 0.09);
  const pts = body.cut(y, TORSO_LIMBS).filter(([x]) => abs(x) < 0.1).map(([, z]) => z);
  if (!pts.length) { return ref; }
  const near = pts.filter((z) => z > ref - 0.048); return near.length ? min(...near) : max(min(...pts), ref - 0.03);
}

function shoulderRidge(body, xAbs) {
  const sp2Y = body.joint("Spine2")[1], headY = body.joint("Head")[1];
  let topY = sp2Y + 0.075, topZ = body.joint("L_Clavicle")[2];
  for (let i = 0; i < body.count; i++) {
    if (!PACK_LIMBS.includes(body.limbs[i])) { continue; }
    const x = body.points[i * 3], y = body.points[i * 3 + 1];
    if (abs(abs(x) - xAbs) < 0.022 && y > sp2Y && y < headY && y > topY) { topY = y; topZ = body.points[i * 3 + 2]; }
  }
  return [topY, topZ];
}

function shoulderHeightAtZ(body, xAbs, zTarget, fallbackY) {
  const sp2Y = body.joint("Spine2")[1], headY = body.joint("Head")[1];
  let best = -1e9;
  for (let i = 0; i < body.count; i++) {
    if (!PACK_LIMBS.includes(body.limbs[i])) { continue; }
    const x = body.points[i * 3], y = body.points[i * 3 + 1], z = body.points[i * 3 + 2];
    if (abs(abs(x) - xAbs) < 0.024 && abs(z - zTarget) < 0.028 && y > sp2Y - 0.02 && y < headY) { best = max(best, y); }
  }
  return best > -1e8 ? best : fallbackY;
}

const backPackCache = new WeakMap();
function measureBackpack(body) {
  if (backPackCache.has(body)) { return backPackCache.get(body); }
  const pel = body.joint("Pelvis"), sp2 = body.joint("Spine2"), neck = body.joint("Neck"), lSh = body.joint("L_UpperArm");
  const scale = clamp((neck[1] - pel[1]) / 0.61, 0.72, 1.02), topY = sp2[1] + 0.055 * scale, botY = topY - 0.4 * scale;
  const lowBack = trueBackZ(body, mix(botY, topY, 0.22)), highBack = trueBackZ(body, mix(botY, topY, 0.82)), midBack = (lowBack
    + highBack) / 2;
  const strapX = max(0.068 * scale, abs(lSh[0]) * 0.54), [shY, shZ] = shoulderRidge(body, strapX);
  const info = { scale, topY, botY, lowBack, highBack, midBack, backTilt: clamp(atan2(highBack - lowBack, 0.24 * scale), -0.22,
    0.16), strapX, shY, shZ, armPitY: sp2[1] - 0.038 * scale };
  backPackCache.set(body, info); return info;
}

const backpack = {
  place: "carry", fits: isHuman,
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    const { shoulder, chest, over } = underOf(kit), m = measureBackpack(body), sc = m.scale, backWallZ = m.lowBack - chest - 0.002;
    const k = modeller(isLow(kit) ? 0.52 : 0.9), L = () => k.paint("strap", 0x583b2a), belt = { sq: 0.45, uv: across(0.45) };
    k.put({ at: [0, m.botY, backWallZ - 0.063 * sc], yaw: PI, pitch: -m.backTilt - 0.04, size: sc }, () => {
      const S = pouch(k.paint("canvas", 0x4f533b), [[0, 0.09, 0.04], [0.004, 0.13, 0.062], [0.04, 0.147, 0.078], [0.2, 0.15,
        0.08], [0.33, 0.142, 0.07], [0.385, 0.115, 0.05], [0.4, 0.03, 0.01]], { sq: 0.5, nv: 20, soft: 0.04 });
      k.patch(S, 22, 12, (a, b) => [mix(0.01, 0.49, a), b * (0.43 - 0.07 * abs(2 * a - 1) ** 4)], 0.005);
      pouch(k, [[0.05, 0.085, 0.012, 0.074], [0.055, 0.1, 0.03, 0.074], [0.1, 0.104, 0.036, 0.074], [0.15, 0.1, 0.03, 0.074],
        [0.158, 0.08, 0.01, 0.074]], { sq: 0.45, nv: 10, nu: 28 });
      L().band(S, (t) => [t, 0.9], 0.05, 0.003, { m: 36, loop: true }).band(S, (t) => [mix(0.015, 0.485, t),
        0.43 - 0.07 * abs(2 * t - 1) ** 4], 0.016, 0.012, { m: 22, n: 6 });
      for (const x of [-0.065, 0.065]) {
        const u = 0.25 - x * 0.5, on = (v, d) => { const p = S(u, v), n = normal(S, u, v); return [x, p[1] + n[1] * d, p[2]
          + n[2] * d]; };
        L().tube([[x, 0.391, -0.015], on(0.05, 0.0075), on(0.15, 0.0075), on(0.28, 0.0075), on(0.41, 0.013), [x, 0.2, 0.087],
          [x, 0.162, 0.095], [x, 0.142, 0.107], [x, 0.095, 0.112]], [0.011, 0.002], { m: 18, up: (t) => [0, 1 - t * 1.4, 1],
          ...belt });
        k.put({ at: [x, 0.184, 0.089], pitch: PI / 2 - 0.16 }, () => buckle(k, 0.015, 0.012));
      }
      L().tube([[-0.035, 0.388, -0.03], [-0.03, 0.428, -0.035], [0.03, 0.428, -0.035], [0.035, 0.388, -0.03]], 0.0055, { m: 14 });
    });
    const padSh = shoulder + 0.0038, padCh = max(shoulder, chest) + 0.0045;
    for (const s of SIDES) {
      const sx = s * m.strapX, yBackUp = mix(m.topY, m.shY, 0.58), zClav = torsoSurface(body, sx * 1.02, m.shY - 0.024 * sc,
        true, 0.026);
      const ySlope = shoulderHeightAtZ(body, abs(sx * 1.02), mix(m.shZ, zClav, 0.6), m.shY - 0.012 * sc);
      const yMid = mix(m.shY - 0.024 * sc, m.armPitY, 0.52), zMid = torsoSurface(body, sx * 1.08, yMid, true, 0.028);
      const zArmF = torsoSurface(body, sx * 1.2, m.armPitY, true, 0.03), zArmB = trueBackZ(body, m.armPitY - 0.03 * sc);
      const line = spline([[s * 0.056 * sc, m.topY - 0.022 * sc, m.highBack - chest - 0.012], [sx * 0.86, yBackUp,
        trueBackZ(body, yBackUp) - padSh], [sx, m.shY + padSh, m.shZ], [sx * 1.02, ySlope + padSh * 0.7, mix(m.shZ, zClav, 0.6)
        + padSh * 0.65], [sx * 1.05, m.shY - 0.026 * sc, zClav + padCh], [sx * 1.1, yMid, zMid + padCh], [sx * 1.26, m.armPitY,
        zArmF + padCh + 0.005], [sx * 1.28, m.armPitY - 0.052 * sc, mix(zArmF, zArmB, 0.52) + 0.004], [s * 0.114 * sc, m.botY
        + 0.042 * sc, backWallZ - 0.01]]), curve = (t) => over(line(t), 0.0045);
      L().tube(curve, (t) => [mix(0.021, 0.014, ease(0.68, 1, t)) * sc, 0.0036 * sc], {
        m: 26, n: 6, ...belt,
        up: (t) => { const p = curve(t), tan = unit(sub(curve(min(1, t + 0.01)), curve(max(0, t - 0.01)))),
          away = unit([p[0] * 0.3, max(0, p[1] - m.armPitY) * 0.65, p[2] - (m.midBack + 0.045)]); return unit(add(away, tan,
          -dot(away, tan))); },
      });
    }
    return [{ geometry: toGeometry(k), limbs: PACK_LIMBS }];
  },
  covers(x, y, z, limb, body) {
    if (!isHuman(body) || !["Neck", "Head", "Spine2", "Spine1"].includes(limb)) { return false; }
    const m = measureBackpack(body); return abs(x) < 0.135 * m.scale && y > m.botY + 0.02 && y < m.topY + 0.01
      && z < m.midBack - 0.02;
  },
};

const strap = {
  place: "carry", fits: isHuman,
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    const { shoulder, chest, over } = underOf(kit), neck = body.joint("Neck"), sp2 = body.joint("Spine2"), sp1 = body.joint("Spine1");
    const sc = clamp((neck[1] - body.joint("Pelvis")[1]) / 0.61, 0.74, 1.02);
    const nPts = body.cut(neck[1] + 0.005 * sc, ["Neck", "Head", "Spine2"]).filter(([x, z]) => abs(x) < 0.082 * sc
      && z > neck[2] - 0.068 * sc);
    const nHW = nPts.length > 4 ? clamp((max(...nPts.map((p) => p[0])) - min(...nPts.map((p) => p[0]))) / 2, 0.046 * sc,
      0.068 * sc) : 0.056 * sc;
    const nBZ = (nPts.length > 4 ? max(min(...nPts.map((p) => p[1])), neck[2] - 0.058 * sc)
      : neck[2] - 0.05 * sc) - shoulder - 0.0045;
    const nSX = nHW + shoulder * 0.65 + 0.006, neckY = neck[1] + 0.004 * sc, [shY, shZ] = shoulderRidge(body, nSX);
    const camY = mix(sp1[1], sp2[1], 0.42), camBZ = torsoSurface(body, 0, camY, true, 0.055) + chest + 0.004;
    const pitch = clamp(atan2(torsoSurface(body, 0, camY + 0.04 * sc, true, 0.055) + chest + 0.004 - camBZ, 0.04 * sc), -0.35,
      0.25);
    const lugX = 0.056 * sc, lugY = camY + 0.033 * sc, lugZ = camBZ + 0.017 * sc, padSh = shoulder + 0.0032,
      padCh = max(shoulder, chest) + 0.0038;
    const yClav = mix(lugY, shY, 0.78), xClav = mix(lugX, nSX, 0.82), zClav = torsoSurface(body, xClav, yClav, true, 0.025)
      + padCh;
    const yMid = mix(lugY, shY, 0.44), xMid = mix(lugX, nSX, 0.48), zMid = max(mix(lugZ, zClav, 0.48), torsoSurface(body, xMid,
      yMid, true, 0.025) + padCh);
    const zNS = mix(shZ, zClav, 0.32), yNS = shoulderHeightAtZ(body, nSX, zNS, shY - 0.004 * sc) + padSh;
    const line = spline([[-lugX, lugY + 0.022 * sc, lugZ], [-xMid, yMid, zMid], [-xClav, yClav, zClav], [-nSX, yNS, zNS],
      [-nSX * 0.78, mix(yNS, neckY, 0.65), mix(zNS, nBZ, 0.68)], [0, neckY, nBZ], [nSX * 0.78, mix(yNS, neckY, 0.65), mix(zNS,
      nBZ, 0.68)], [nSX, yNS, zNS], [xClav, yClav, zClav], [xMid, yMid, zMid], [lugX, lugY + 0.022 * sc, lugZ]]);
    const at = (t) => over(line(t), 0.0035);
    const k = modeller(isLow(kit) ? 0.54 : 1);
    k.paint("strap", COGNAC).tube(at, (t) => [(0.0112 + 0.0062 * bell(t, 0.5, 0.15)) * sc, 0.0018 * sc], {
      m: 64, round: true, sq: 0.45, uv: across(0.45),
      up: (t) => { const p = at(t), tan = unit(sub(at(min(1, t + 0.01)), at(max(0, t - 0.01)))), out = unit([p[0] * 0.45, 0.3,
        p[2] - (neck[2] - 0.015)]); return unit(add(out, tan, -dot(out, tan))); },
    });
    for (const s of SIDES) {
      const top = [s * lugX, lugY + 0.022 * sc, lugZ], ringAt = [s * lugX, lugY + 0.003 * sc, lugZ];
      k.paint("leather", 0x5a321f).tube([top, lerp(top, ringAt, 0.55), add(ringAt, [0, 0.003 * sc, 0])], [0.0055 * sc, 0.0021 *
        sc], { m: 5, up: [0, 0, 1], sq: 0.6 }).paint("steel", STEEL).ring(ringAt, 0.0064 * sc, 0.0064 * sc, 0.0011 * sc,
        { m: 16, n: 6 });
    }
    k.put({ at: [0, camY - 0.036 * sc, camBZ + 0.017 * sc], pitch, size: sc }, () => {
      const w = 0.116, h = 0.068, d = 0.032;
      k.paint("steel", STEEL, 0.22).slab(w, 0.006, d, [0, 0, 0], 0.007, 0.0015, 2).slab(w, 0.015, d, [0, h - 0.015, 0], 0.007,
        0.002, 2);
      k.paint("leather", 0x1e1d20, 0.58).slab(w - 0.0015, h - 0.021, d - 0.001, [0, 0.006, 0], 0.0065, 0.001, 2);
      k.paint("steel", 0xd8dce0, 0.18).stud([-0.036, h, 0.002], [0, 1, 0], 0.011, 0.0055, 0.1).stud([-0.036, h + 0.0055, 0.002], [
        0, 1, 0], 0.0038, 0.0025, 0.2).stud([-0.014, h, -0.002], [0, 1, 0], 0.0085, 0.0045, 0.05).stud([0.041, h, 0.001], [0, 1,
        0], 0.007, 0.006, 0.1);
      k.paint("lacquer", 0x141820, 0.08).slab(0.018, 0.01, 0.002, [0.032, h - 0.013, d / 2], 0.0015, 0.0005, 1).slab(0.009, 0.008,
        0.002, [0.008, h - 0.012, d / 2], 0.001, 0.0004, 1);
      k.put({ at: [-0.004, h * 0.46, d / 2], pitch: PI / 2 }, () => {
        k.paint("steel", STEEL, 0.2).lathe([[0, 0], [0.027, 0], [0.027, 0.006], [0.025, 0.008], [0.025, 0.014], [0, 0.014]], 28,
          0.0006);
        k.paint("lacquer", 0x1b1c20, 0.36).lathe([[0.0245, 0.013], [0.0248, 0.025], [0.0232, 0.027], [0.0232, 0.035], [0.0205,
          0.0355], [0.0192, 0.032], [0, 0.032]], 28, 0.0005);
        k.paint("steel", 0xd6dade, 0.18).lathe([[0.0252, 0.017], [0.0252, 0.021]], 28, 0).paint("lacquer", 0x0c1624, 0.04).lathe([
          [0, 0.0332], [0.012, 0.033], [0.0188, 0.0318]], 24, 0);
      });
    });
    return [{ geometry: toGeometry(k), limbs: STRAP_LIMBS }];
  },
  covers: () => false,
};

/* Watch on the left wrist ---- */

const watchCache = new WeakMap();
function measureLeftWrist(body) {
  if (watchCache.has(body)) { return watchCache.get(body); }
  const el = body.joint("L_Forearm"), wr = body.joint("L_Hand"), f1 = body.joint("L_Finger1"), f4 = body.joint("L_Finger4");
  const uArm = unit(sub(wr, el)), raw = sub(f1, f4), uThumb = unit(add(raw, uArm, -dot(raw, uArm)));
  const uDorsal = unit(cross(uThumb, uArm)), uLateral = unit(cross(uArm, uDorsal)), sc = clamp(tallOf(body) / 1.76, 0.76, 1.04);
  let sleeveMaxT = -0.05;
  for (let i = 0; i < body.count; i++) {
    const l = body.limbs[i]; if (l !== "L_Forearm" && l !== "L_Hand") { continue; }
    const d = sub([body.points[i * 3], body.points[i * 3 + 1], body.points[i * 3 + 2]], wr), t = dot(d, uArm);
    if (t > -0.04 && t < 0.042 && hypot(dot(d, uLateral), dot(d, uDorsal)) > 0.037 * sc) { sleeveMaxT = max(sleeveMaxT, t); }
  }
  const offsetT = sleeveMaxT > -0.008 ? clamp(sleeveMaxT - 0.003, -0.006, 0.016) : -0.011 * sc, cBase = add(wr, uArm, offsetT);
  let minL = 1e9, maxL = -1e9, minD = 1e9, maxD = -1e9, found = 0;
  for (let i = 0; i < body.count; i++) {
    const l = body.limbs[i]; if (l !== "L_Forearm" && l !== "L_Hand") { continue; }
    const d = sub([body.points[i * 3], body.points[i * 3 + 1], body.points[i * 3 + 2]], cBase);
    if (abs(dot(d, uArm)) <= 0.014) {
      const pl = dot(d, uLateral), pd = dot(d, uDorsal);
      if (hypot(pl, pd) < 0.037 * sc) { minL = min(minL, pl); maxL = max(maxL, pl); minD = min(minD, pd); maxD = max(maxD,
        pd); found++; }
    }
  }
  const rLat = found > 4 ? clamp((maxL - minL) / 2, 0.021 * sc, 0.032 * sc) : 0.027 * sc;
  const rDor = found > 4 ? clamp((maxD - minD) / 2, 0.015 * sc, 0.025 * sc) : 0.02 * sc;
  const center = found > 4 ? add(add(cBase, uLateral, (minL + maxL) / 2), uDorsal, (minD + maxD) / 2) : cBase;
  const info = { uArm, uDorsal, uLateral, sc, offsetT, sleeveMaxT, rLat, rDor, center };
  watchCache.set(body, info); return info;
}

const watch = {
  place: "wrist", fits: isHuman,
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    // under a sleeve it lies close, just below the cuff
    const wI = measureLeftWrist(body), { uArm, uDorsal, uLateral, sc } = wI, sleeve = underOf(kit).wrist > 0;
    const center = sleeve ? add(wI.center, uArm, 0.021 * sc - wI.offsetT) : wI.center;
    const rLat = wI.rLat + (sleeve ? 0.0045 : 0.0018), rDor = wI.rDor + 0.0018, k = modeller(isLow(kit) ? 0.54 : 0.94);
    const steel = (r = 0.16, c = STEEL) => k.paint("steel", c, r), bar = (a, r0, r1, w, y, c = 0x26282c) => k.put({ yaw: -a },
      () => steel(0.3, c).skin(1, 1, (u, v) => [(0.5 - u) * w, y + 0.0002, -mix(r0, r1, v)], { flip: -1 }));
    k.put({ at: center, axes: [uArm, uDorsal, uLateral] }, () => {
      const links = k.q < 0.8 ? 16 : 24, arc0 = 0.42, span = TAU - 2 * arc0, linkLen = max(0.0058, (TAU * hypot(rDor,
        rLat) * 0.72 * (span / TAU)) / links * 0.96), linkW = 0.0094 * sc;
      for (let i = 0; i < links; i++) {
        const a = arc0 + (i / (links - 1)) * span, up = unit([0, cos(a) / rDor, sin(a) / rLat]), tan = unit([0, -up[2], up[1]]),
          w = linkW * mix(1.02, 0.84, sin(a / 2));
        k.put({ at: [0, rDor * cos(a), rLat * sin(a)], axes: [[1, 0, 0], up, tan] }, () => { steel(0.32).slab(w * 2,
          0.0025 * sc, linkLen, [0, 0, 0], 0.001 * sc, 0.0007 * sc, 1); steel(0.1, 0xe2e4e6).slab(w * 0.78, 0.003 * sc, linkLen,
          [0, 0, 0], 0.001 * sc, 0.0007 * sc, 1); });
      }
      k.put({ at: [0, -rDor - 0.0004, 0], axes: [[1, 0, 0], [0, -1, 0], [0, 0, -1]] }, () => steel(0.24).slab(linkW * 1.85,
        0.0032 * sc, 0.015 * sc, [0, 0, 0], 0.0013 * sc, 0.0007 * sc, 1));
      k.put({ at: [0, rDor - 0.0008, 0], size: sc }, () => {
        steel().lathe([[0, 0], [0.0175, 0], [0.02, 0.003], [0.02, 0.0062], [0.0185, 0.0082], [0.0172, 0.0086], [0.0168, 0.0076],
          [0.0168, 0.0068], [0, 0.0068]], 34, 0.0005).tube([[0.0195, 0.0045, 0], [0.0215, 0.0045, 0], [0.0235, 0.0045, 0]],
          (t) => (t < 0.4 ? 0.0014 : 0.0027), { n: 10, m: 5, round: true });
        for (const x of SIDES) { for (const z of SIDES) { k.tube([[x * 0.0118, 0.0045, z * 0.0135], [x * 0.0118, 0.002,
          z * 0.0185], [x * 0.0114, -0.0038, z * 0.022]], [0.0018, 0.0014], { m: 5 }); } }
        k.paint("lacquer", 0xe9dfc8, 0.45).lathe([[0, 0.0071], [0.0167, 0.0071], [0.0168, 0.0066]], 32, 0).lathe([[0.0168,
          0.0074], [0.0166, 0.0072]], 32, 0);
        for (let i = 0; i < 60; i++) { if (i % 5) { if (k.q > 0.8) { bar(i * TAU / 60, 0.0152, 0.016, 0.0002,
          0.0071); } } else { bar(i * TAU / 60, i % 15 ? 0.0128 : 0.0116, 0.0158, i ? 0.00075 : 0.0016, 0.0071); } }
        k.put({ at: [0, 0.0072, 0.007] }, () => { k.paint("lacquer", 0xcfc3a8).lathe([[0, 0], [0.0036, 0], [0.0038, 0.0002],
          [0.0038, 0]], 18, 0); bar(2.3, -0.0008, 0.0032, 0.0003, 0.0002); });
        bar(TAU * 10.15 / 12, -0.002, 0.0088, 0.0012, 0.0076); bar(TAU * 9 / 60, -0.0025, 0.0138, 0.0009,
          0.008); bar(TAU * 0.58, -0.004, 0.0145, 0.00025, 0.0084, 0x7a1f1f); k.stud([0, 0.0074, 0], [0, 1, 0], 0.0009, 0.0016);
      });
    });
    return [{ geometry: toGeometry(k), bone: wI.offsetT > 0.004 ? "L_Hand" : "L_Forearm" }];
  },
  covers(x, y, z, limb, body) {
    if (!isHuman(body) || (limb !== "L_Forearm" && limb !== "L_Hand")) { return false; }
    const wI = measureLeftWrist(body); if (wI.sleeveMaxT <= -0.008) { return false; }
    const d = sub([x, y, z], wI.center), t = dot(d, wI.uArm);
    return t > -0.007 * wI.sc && t < 0.025 * wI.sc && hypot(dot(d, wI.uLateral), dot(d, wI.uDorsal)) > wI.rLat + 0.001;
  },
};

/* Leather gloves on both hands, every finger and a cuff ---- */

const HAND_BONES = (s) => [`${s}_Forearm`, `${s}_Hand`, ...[0, 1, 2, 3, 4].flatMap((i) => [`${s}_Finger${i}`,
  `${s}_Finger${i}1`, `${s}_Finger${i}2`])];
const GLOVE_LIMBS = [...HAND_BONES("L"), ...HAND_BONES("R")], gloveCache = new WeakMap();

function measureHands(body) {
  if (gloveCache.has(body)) { return gloveCache.get(body); }
  const out = {};
  for (const side of ["L", "R"]) {
    const wr = body.joint(`${side}_Hand`), f1 = body.joint(`${side}_Finger1`), f2 = body.joint(`${side}_Finger2`),
      f4 = body.joint(`${side}_Finger4`);
    const uHand = unit(sub(f2, wr)), raw = sub(f1, f4), uAcross = unit(add(raw, uHand, -dot(raw, uHand)));
    const uBack = unit(cross(uAcross, uHand)).map((c) => c * (side === "L" ? 1 : -1)), sc = clamp(long(sub(f2, wr)) / 0.095,
      0.68, 1.08);
    let wAcross = 0.031 * sc, wBack = 0.022 * sc; const wA = [], wB = [];
    for (let i = 0; i < body.count; i++) {
      const l = body.limbs[i]; if (l !== `${side}_Hand` && l !== `${side}_Forearm`) { continue; }
      const d = sub([body.points[i * 3], body.points[i * 3 + 1], body.points[i * 3 + 2]], wr), t = dot(d, uHand);
      if (t > -0.02 && t < 0.02) { const pa = dot(d, uAcross), pb = dot(d, uBack); if (hypot(pa, pb) < 0.043 * sc
        + 0.008) { wA.push(pa); wB.push(pb); } }
    }
    if (wA.length > 5) { wAcross = clamp((max(...wA) - min(...wA)) / 2, 0.022 * sc,
      0.038 * sc); wBack = clamp((max(...wB) - min(...wB)) / 2, 0.016 * sc, 0.029 * sc); }
    const fingers = [0, 1, 2, 3, 4].map((idx) => {
      const j0 = body.joint(`${side}_Finger${idx}`), j1 = body.joint(`${side}_Finger${idx}1`),
        j2 = body.joint(`${side}_Finger${idx}2`), dir2 = unit(sub(j2, j1));
      let tipProj = long(sub(j2, j1)) * 0.92, r0 = (idx === 0 ? 0.0115 : idx === 4 ? 0.0088 : 0.01) * sc; const rads = [];
      for (let i = 0; i < body.count; i++) {
        const l = body.limbs[i], p = [body.points[i * 3], body.points[i * 3 + 1], body.points[i * 3 + 2]];
        if (l === `${side}_Finger${idx}2`) { tipProj = max(tipProj, dot(sub(p, j2), dir2)); }
        if (l === `${side}_Finger${idx}` || l === `${side}_Finger${idx}1`) { const seg = sub(j2, j0); rads.push(long(sub(p,
          add(j0, seg, clamp(dot(sub(p, j0), seg) / (dot(seg, seg) || 1)))))); }
      }
      if (rads.length > 3) { rads.sort((a, b) => a - b); r0 = clamp(rads[floor(rads.length * 0.85)], 0.007 * sc, 0.0145 * sc); }
      return { root: idx === 0 ? lerp(wr, j0, 0.55) : add(j0, uHand, -0.014 * sc), j0, j1, j2, tip: add(j2, dir2, tipProj
        + 0.002 * sc), r0: r0 + 0.0014 };
    });
    out[side] = { wr, f1, f4, uHand, uAcross, uBack, sc, wAcross, wBack, fingers };
  }
  gloveCache.set(body, out); return out;
}

const gloves = {
  place: "hands", fits: isHuman,
  make(body, kit) {
    if (!isHuman(body)) { return []; }
    // under a sleeve the cuff lies close and ends inside it
    const tuck = underOf(kit).wrist > 0, cuffGrow = tuck ? -0.004 : 0, back = tuck ? -0.014 : -0.024, hands = measureHands(body), k = modeller(isLow(kit) ? 0.52 : 0.92),
      leather = () => k.paint("leather", 0x3b2418);
    for (const side of ["L", "R"]) {
      const h = hands[side], sc = h.sc, kMid = lerp(h.f1, h.f4, 0.5), kHW = long(sub(h.f1, h.f4)) * 0.5 + 0.011 * sc,
        kTh = 0.0145 * sc;
      const wristC = add(h.wr, h.uBack, -0.001 * sc), cuffC = add(wristC, h.uHand, back * sc), midP = add(lerp(wristC, kMid,
        0.52), h.uAcross, 0.004 * sc);
      const secAt = spline([[...cuffC, h.wAcross + 0.0045 * sc + cuffGrow, h.wBack + 0.0035 * sc + cuffGrow, 0.72], [...wristC,
        h.wAcross + 0.0028 * sc + cuffGrow * 0.4, h.wBack + 0.0025 * sc + cuffGrow * 0.4, 0.76], [...midP, max(h.wAcross * 1.12,
        kHW * 0.94), kTh * 1.18, 0.68], [...kMid, kHW, kTh, 0.62], [...add(kMid, h.uHand, 0.008 * sc), kHW * 0.88, kTh * 0.45,
        0.6], [...add(kMid, h.uHand, 0.01 * sc), 0.001, 0.001, 0.8]]);
      leather().skin(k.r(24), k.s(14), (u, v) => { const [cx, cy, cz, a, b, sq] = secAt(v), [ox, oy] = oval(u, a, b,
        sq); return add(add([cx, cy, cz], h.uAcross, ox), h.uBack, oy); }, { wrap: true });
      for (let idx = 0; idx < 5; idx++) { const f = h.fingers[idx]; leather().tube([f.root, f.j0, f.j1, f.j2, f.tip],
        (t) => { const r = f.r0 * (1 - 0.2 * ease(0.2, 1, t)); return [r * (idx === 0 ? 1.04 : 0.98), r * 0.93]; },
        { n: idx === 0 ? 12 : 10, m: 12, up: h.uBack, dome: 0.55 }); }
      for (const s of [-0.42, 0, 0.42]) {
        const p0 = add(add(lerp(wristC, midP, 0.32), h.uAcross, s * h.wAcross * 0.72), h.uBack, h.wBack + 0.0025 * sc),
          p1 = add(add(lerp(midP, kMid, 0.78), h.uAcross, s * kHW * 0.66), h.uBack, kTh * 1.08);
        leather().tube([p0, lerp(p0, p1, 0.5), p1], [0.0014 * sc, 0.001 * sc], { n: 5, m: 5, up: h.uBack });
      }
      const cA = h.wAcross + 0.0048 * sc + cuffGrow, cB = h.wBack + 0.0038 * sc + cuffGrow;
      k.paint("knit", 0xa88d6d).tube([add(cuffC, h.uHand, 0.002 * sc), add(cuffC, h.uHand, -0.008 * sc)], [cA * 0.96, cB * 0.96],
        { up: h.uBack, sq: 0.72, n: 20, m: 2, round: true, dome: 0.04 });
      k.paint("leather", 0x33200f).tube((t) => { const [ox, oy] = oval(t, cA, cB, 0.72); return add(add(cuffC, h.uAcross, ox),
        h.uBack, oy); }, 0.0022 * sc, { loop: true, round: true, m: 24, n: 6, up: h.uHand });
    }
    return [{ geometry: toGeometry(k), limbs: GLOVE_LIMBS }];
  },
  covers(x, y, z, limb, body) {
    if (!isHuman(body)) { return false; }
    const m = /^([LR])_(Hand|Finger\d+)$/.exec(limb); if (!m) { return false; }
    if (m[2].startsWith("Finger")) { return true; }
    const h = measureHands(body)[m[1]], d = sub([x, y, z], h.wr), t = dot(d, h.uHand);
    return t > 0.032 * h.sc || (t > -0.018 * h.sc && hypot(dot(d, h.uAcross), dot(d, h.uBack)) < h.wAcross + 0.01 * h.sc);
  },
};

/* Dog's leather harness ---- */

function measureDog(body) {
  const uniq = [...new Set(body.limbs)], find = (re) => uniq.find((l) => re.test(l));
  const pelL = find(/(^|_)Pelvis$/i), nk2L = find(/(^|_)Neck2$/i) || find(/(^|_)Neck1?$/i);
  const skinLimbs = uniq.filter((l) => /(^|_)(Pelvis|Spine\d*|Neck\d*|L_Clavicle|R_Clavicle|L_UpperArm|R_UpperArm)$/i.test(l));
  const cutLimbs = uniq.filter((l) =>
    /(^|_)(Pelvis|Spine\d*|Neck\d*|L_Clavicle|R_Clavicle|L_UpperArm|R_UpperArm|L_Thigh|R_Thigh)$/i.test(l));
  const pelY = body.joint(pelL)[1], nk2Y = body.joint(nk2L)[1], nv = 12, nu = 24, centers = [], rings = [];
  for (let j = 0; j < nv; j++) {
    const y = mix(pelY, nk2Y, j / (nv - 1)), pts = body.cut(y, cutLimbs);
    if (!pts.length) { centers.push(centers.at(-1) || [0, y, 0]); rings.push(rings.at(-1) || Array(nu).fill(0.095)); continue; }
    const zs = pts.map((p) => p[1]), midZ = (min(...zs) + max(...zs)) / 2, hW = max(0.04, max(...pts.map((p) => abs(p[0])))),
      hH = max(0.04, (max(...zs) - min(...zs)) / 2);
    centers.push([0, y, midZ]);
    const raw = Array.from({ length: nu }, (_, i) => {
      const a = (i / nu) * TAU; let r = hypot(hW * cos(a), hH * sin(a)) * 0.86, hit = 0;
      for (const [px, pz] of pts) {
        const dz = pz - midZ, da = min(abs(((atan2(dz, px) - a + 3 * PI) % TAU) - PI), abs(((atan2(dz, -px) - a
          + 3 * PI) % TAU) - PI));
        if (da < TAU / nu * 1.45) { r = max(r, hypot(px, dz)); hit++; }
      }
      return (hit ? r : hypot(hW * cos(a), hH * sin(a))) + 0.0028;
    });
    rings.push(raw.map((_, i) => raw[(i + nu - 1) % nu] * 0.24 + raw[i] * 0.52 + raw[(i + 1) % nu] * 0.24));
  }
  const ringCurves = rings.map((r) => { const c = spline(r.map((x) => [x]), true); return (u) => c(u)[0]; });
  const radAt = (u, v) => {
    const fv = clamp(v) * (nv - 1), j = min(floor(fv), nv - 2), t = fv - j;
    const r0 = ringCurves[max(0, j - 1)](u), r1 = ringCurves[j](u), r2 = ringCurves[j + 1](u), r3 = ringCurves[min(nv - 1, j
      + 2)](u);
    return r1 + 0.5 * t * (r2 - r0 + t * (2 * r0 - 5 * r1 + 4 * r2 - r3 + t * (3 * (r1 - r2) + r3 - r0)));
  };
  return { skinLimbs, path: spline(centers), radAt, sc: clamp(rings[6][0] / 0.096, 0.72, 1.42) };
}

const harness = {
  place: "garment", fits: isDog,
  make(body, kit) {
    if (!isDog(body)) { return []; }
    const { skinLimbs, path, radAt, sc } = measureDog(body), k = modeller(isLow(kit) ? 0.54 : 1);
    const S = (u, v) => { const c = path(v), r = radAt(((u % 1) + 1) % 1, v), a = u * TAU; return [c[0] + r * cos(a), c[1],
      c[2] + r * sin(a)]; };
    const B = (list, loop) => k.paint("strap", COGNAC).band(S, list, 0.021 * sc, 0.004 * sc, { m: loop ? 42 : 14, loop }),
      vC = 0.52, vN = 0.8;
    B((t) => [t, vN + 0.05 * cos((t - 0.25) * TAU)], true); B((t) => [t, vC], true);
    B([[0.25, vC], [0.25, mix(vC, vN, 0.35)], [0.25, mix(vC, vN, 0.7)], [0.25, vN + 0.046]]);
    B([[0.75, vC], [0.75, mix(vC, vN, 0.5)], [0.75, vN - 0.046]]);
    for (const u of [0.02, 0.48]) { onto(k, S, u, vC, 0.0055 * sc, () => k.put({ yaw: PI / 2, size: sc }, () => buckle(k, 0.015,
      0.012))); }
    for (const v of [vC + 0.015, vN + 0.032]) { onto(k, S, 0.25, v, 0.0045 * sc, () => k.stud([0, 0, 0], [0, 1, 0], 0.005 * sc,
      0.003 * sc)); }
    onto(k, S, 0.25, mix(vC, vN, 0.28), 0.004 * sc, () => k.ring([0, 0.01 * sc, 0], 0.013 * sc, 0.011 * sc, 0.0024 * sc));
    k.paint("leather", 0x6d3c22).patch(S, 10, 8, (a, b) => [0.75 + (a - 0.5) * 0.095 * (1 - 0.25 * (2 * b - 1) ** 4), vC + 0.025
      + b * (vN - vC - 0.09)], 0.0045 * sc);
    return [{ geometry: toGeometry(k), limbs: skinLimbs }];
  },
  covers: () => false,
};

export const THINGS = Object.freeze({
  runner: makeShoes("runner"), oxford: makeShoes("oxford"), boot: makeShoes("boot"), slipper: makeShoes("slipper"),
  tote: Object.freeze(tote), clutch: Object.freeze(clutch), backpack: Object.freeze(backpack), strap: Object.freeze(strap),
  watch: Object.freeze(watch), gloves: Object.freeze(gloves), umbrella: Object.freeze(umbrella), harness: Object.freeze(harness),
});
