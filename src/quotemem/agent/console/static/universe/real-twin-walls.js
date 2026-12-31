/* The walls of a real place's houses, put right as they arrive (imported by real-twin.js only).

   A survey's outline may run either way round, so some walls of a built place face into their own rooms: from
   the street nothing stands there. And a house of one storey may come with bare walls, because a photograph
   from the air holds nothing of them.

   surveyed(meshes, frame) → the parts, their corners in metres (frame: the world to east, up, south)
   roofsOver(parts) → { lay(part), over(x, z) }: the roofs, laid part by part; how high the highest over a spot is
     (-Infinity: open sky)
   turnOut(parts, roof) → how many walls' triangles faced a roof with open air behind them. They are turned round;
     such a wall was baked in the dark of its room, so it takes the light of the nearest right wall that looks its way
   windowsOf(panes) → where the panes are, for
   dressLow(part, windows, roof) → { panes, trim } if the part has bare low walls, else null: plain vertex data for the
     casements (as real-twin-parts.js draws them) and the stone round them, the foot and the cornice */

const WALL = 0.15; // a wall leans no more than this (its normal's height)

export function surveyed(meshes, frame) {
  return meshes.map((mesh) => {
    const g = mesh.geometry; const p = g.attributes.position; const m = frame.clone().multiply(mesh.matrixWorld).elements;
    const at = new Float32Array(p.count * 3);
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i); const y = p.getY(i); const z = p.getZ(i);
      at[i * 3] = m[0] * x + m[4] * y + m[8] * z + m[12]; at[i * 3 + 1] = m[1] * x + m[5] * y + m[9] * z + m[13]; at[i * 3 + 2] = m[2] * x + m[6] * y + m[10] * z + m[14];
    }
    return { mesh, g, at, idx: g.index.array };
  });
}

/* one triangle: its corners' places in `at`, its normal, its area and its middle */
function face(part, i, t) {
  const { at, idx } = part; const a = t.a = idx[i] * 3; const b = t.b = idx[i + 1] * 3; const c = t.c = idx[i + 2] * 3;
  const ux = at[b] - at[a]; const uy = at[b + 1] - at[a + 1]; const uz = at[b + 2] - at[a + 2]; const vx = at[c] - at[a]; const vy = at[c + 1] - at[a + 1]; const vz = at[c + 2] - at[a + 2];
  const x = uy * vz - uz * vy; const y = uz * vx - ux * vz; const z = ux * vy - uy * vx; const l = Math.hypot(x, y, z) || 1e-12;
  t.area = l / 2; t.nx = x / l; t.ny = y / l; t.nz = z / l;
  t.x = (at[a] + at[b] + at[c]) / 3; t.y = (at[a + 1] + at[b + 1] + at[c + 1]) / 3; t.z = (at[a + 2] + at[b + 2] + at[c + 2]) / 3;
  return t;
}

export function roofsOver(parts) {
  let x0 = Infinity; let z0 = Infinity; let x1 = -Infinity; let z1 = -Infinity;
  for (const { at } of parts) { for (let i = 0; i < at.length; i += 3) { x0 = Math.min(x0, at[i]); x1 = Math.max(x1, at[i]); z0 = Math.min(z0, at[i + 2]); z1 = Math.max(z1, at[i + 2]); } }
  if (!(x1 > x0)) { return { lay() {}, over: () => -Infinity }; }
  const cell = Math.max(0.4, Math.sqrt((x1 - x0) * (z1 - z0) / 6e6)); const w = Math.ceil((x1 - x0) / cell) + 1; const h = Math.ceil((z1 - z0) / cell) + 1;
  const top = new Float32Array(w * h).fill(-Infinity); const t = {}; const step = cell * 0.75;
  function lay(part) {
    const { at, idx } = part; const side = (p, q) => Math.sqrt((at[q] - at[p]) ** 2 + (at[q + 2] - at[p + 2]) ** 2);
    for (let i = 0; i < idx.length; i += 3) {
      face(part, i, t); if (t.ny < 0.3 || t.area < 0.15) { continue; }
      // spots along its shortest side, and from each of them along the next: few for a long thin one
      let { a, b, c } = t; const ab = side(a, b); const bc = side(b, c); const ca = side(c, a);
      if (bc < ab && bc <= ca) { [a, b, c] = [b, c, a]; } else if (ca < ab) { [a, b, c] = [c, a, b]; }
      const m = Math.ceil(side(a, b) / step) + 1; const n = Math.ceil(side(a, c) / step) + 1; const [ax, ay, az] = [at[a] - x0, at[a + 1], at[a + 2] - z0];
      const bx = (at[b] - at[a]) / m; const by = (at[b + 1] - ay) / m; const bz = (at[b + 2] - at[a + 2]) / m; const cx = (at[c] - at[a]) / n; const cy = (at[c + 1] - ay) / n; const cz = (at[c + 2] - at[a + 2]) / n;
      for (let j = 0; j <= m; j++) {
        for (let k = 0, last = n * (1 - j / m) + 1e-6; k <= last; k++) {
          const q = Math.floor((ax + bx * j + cx * k) / cell) + w * Math.floor((az + bz * j + cz * k) / cell); const y = ay + by * j + cy * k; if (y > top[q]) { top[q] = y; }
        }
      }
    }
  }
  return { lay, over: (x, z) => { const i = Math.floor((x - x0) / cell); const j = Math.floor((z - z0) / cell); return i < 0 || j < 0 || i >= w || j >= h ? -Infinity : top[j * w + i]; } };
}

// a roof over the wall's middle on its own side (front) and behind it (back), looked for at three steps
const STEPS = [0.5, 0.9, 1.4];
function sides(t, roof) {
  let front = 0; let back = 0;
  for (const d of STEPS) { if (roof(t.x + t.nx * d, t.z + t.nz * d) > t.y) { front += 1; } if (roof(t.x - t.nx * d, t.z - t.nz * d) > t.y) { back += 1; } }
  return { front, back };
}

const BLOCK = 24; const block = (x, z) => Math.floor(x / BLOCK) + 4096 * Math.floor(z / BLOCK);
// the wall's plane, the same from either side: how it looks and how far it lies from the origin
const plane = (t) => { const s = t.nx > 1e-3 || (Math.abs(t.nx) <= 1e-3 && t.nz > 0) ? 1 : -1; return `${Math.round(t.nx * s * 25)},${Math.round(t.nz * s * 25)},${Math.round((t.x * t.nx + t.z * t.nz) * s * 4)}`; };

export function turnOut(parts, roof) {
  let turned = 0; const t = {};
  for (const part of parts) {
    const { g, at, idx } = part; const wrong = []; const planes = new Map(); const trim = []; const right = new Map(); const uv = g.attributes.uv1;
    for (let i = 0; i < idx.length; i += 3) {
      face(part, i, t); if (Math.abs(t.ny) > WALL || t.area < 1e-4) { continue; }
      if (t.area < 0.5) { trim.push(i); continue; }
      const { front, back } = sides(t, roof);
      if (front >= 2 && !back) { wrong.push(i); const key = plane(t); if (!planes.has(key)) { planes.set(key, []); } planes.get(key).push([t.nx, t.nz, t.x, t.y, t.z, Math.sqrt(t.area) * 2]); }
      else if (uv && back >= 2 && !front && t.area > 2) { const key = block(t.x, t.z); if (!right.has(key)) { right.set(key, []); } right.get(key).push(i); }
    }
    if (!wrong.length) { continue; }
    // the small pieces of such a wall turn with it
    for (const i of trim) {
      face(part, i, t); const list = planes.get(plane(t));
      if (list && list.some(([nx, nz, x, y, z, far]) => nx * t.nx + nz * t.nz > 0.99 && Math.hypot(t.x - x, t.y - y, t.z - z) < far)) { wrong.push(i); }
    }
    const normal = g.attributes.normal; const done = new Set();
    for (const i of wrong) {
      face(part, i, t); const like = uv ? lightFrom(part, t, right) : null;
      for (const v of [idx[i], idx[i + 1], idx[i + 2]]) {
        if (done.has(v)) { continue; } done.add(v);
        normal.setXYZ(v, -normal.getX(v), -normal.getY(v), -normal.getZ(v));
        if (like) { const q = like(at[v * 3 + 1]); uv.setXY(v, q[0], q[1]); }
      }
      const b = idx[i + 1]; idx[i + 1] = idx[i + 2]; idx[i + 2] = b;
    }
    normal.needsUpdate = true; g.index.needsUpdate = true; if (uv) { uv.needsUpdate = true; } turned += wrong.length;
  }
  return turned;
}

/* the light map's place for a height on the wall that the turned one is most like: near it, looking its way, as high */
function lightFrom(part, t, right) {
  const { at, idx } = part; const s = {}; let best = null; let least = Infinity; const cx = Math.floor(t.x / BLOCK); const cz = Math.floor(t.z / BLOCK);
  for (let r = 1; r <= 4 && !best; r++) {
    for (let j = -r; j <= r; j++) {
      for (let k = -r; k <= r; k++) {
        for (const i of right.get(cx + j + 4096 * (cz + k)) || []) {
          face(part, i, s); const cost = Math.hypot(s.x - t.x, s.z - t.z) + 14 * (1 + s.nx * t.nx + s.nz * t.nz) + 3 * Math.abs(s.y - t.y);
          if (cost < least) { least = cost; best = i; }
        }
      }
    }
  }
  if (best === null) { return null; }
  const light = across(part, best); const [a, b, c] = [idx[best], idx[best + 1], idx[best + 2]].map((v) => at[v * 3 + 1]); const lo = Math.min(a, b, c); const hi = Math.max(a, b, c); face(part, best, s);
  return (y) => light(s.x, Math.max(lo + 0.15, Math.min(hi - 0.15, y)), s.z);
}

/* (x, y, z) on the triangle's plane → its place in the light map */
function across(part, i) {
  const { g, at } = part; const uv = g.attributes.uv1; const t = face(part, i, {}); const v = [t.a / 3, t.b / 3, t.c / 3]; const rx = t.nz; const rz = -t.nx; const s = (k) => at[k * 3] * rx + at[k * 3 + 2] * rz; const y = (k) => at[k * 3 + 1];
  const [a, b, c] = v; const d = (s(b) - s(a)) * (y(c) - y(a)) - (s(c) - s(a)) * (y(b) - y(a));
  return (px, py, pz) => {
    const ds = px * rx + pz * rz - s(a); const dy = py - y(a); const m = (ds * (y(c) - y(a)) - (s(c) - s(a)) * dy) / d; const n = ((s(b) - s(a)) * dy - ds * (y(b) - y(a))) / d; const l = 1 - m - n;
    return [uv.getX(a) * l + uv.getX(b) * m + uv.getX(c) * n, uv.getY(a) * l + uv.getY(b) * m + uv.getY(c) * n];
  };
}

/* The bare walls of the houses of one storey: whole rectangles from the ground up to their own low roof, with no pane in them */
function bareWalls(part, windows, roof) {
  const { at, idx } = part; const t = {}; const out = []; const seen = new Set();
  for (let i = 0; i < idx.length; i += 3) {
    face(part, i, t); if (Math.abs(t.ny) > WALL || t.area < 2) { continue; }
    const rx = t.nz; const rz = -t.nx; const v = [t.a, t.b, t.c].map((k) => [at[k] * rx + at[k + 2] * rz, at[k + 1]]);
    const s0 = Math.min(...v.map((q) => q[0])); const s1 = Math.max(...v.map((q) => q[0])); const y0 = Math.min(...v.map((q) => q[1])); const y1 = Math.max(...v.map((q) => q[1])); const long = s1 - s0; const high = y1 - y0;
    if (long < 1.8 || high < 2.2 || high > 4.6 || t.area < long * high * 0.44) { continue; } // (half of a rectangle, its top level but for a hand)
    const { nx, nz } = t; const o = t.x * nx + t.z * nz; const place = (s, y, off = 0) => [rx * s + nx * (o + off), y, rz * s + nz * (o + off)];
    const key = place((s0 + s1) / 2, y0).map((q) => Math.round(q * 2)).join(); if (seen.has(key)) { continue; } seen.add(key);
    const { front, back } = sides(t, roof); if (front || !back) { continue; }
    const mid = place((s0 + s1) / 2, y1); let tall = -Infinity;
    for (let d = 0.5; d <= 3.5; d += 0.5) { for (const e of [-0.3, 0, 0.3]) { tall = Math.max(tall, roof(mid[0] - t.nx * d + rx * e * long, mid[2] - t.nz * d + rz * e * long)); } }
    if (tall > y1 + 3) { continue; }
    if (paned(windows, place, s0, s1, (q) => Math.abs(q[0] * t.nx + q[2] * t.nz - o) < 0.7 && q[0] * rx + q[2] * rz > s0 - 0.2 && q[0] * rx + q[2] * rz < s1 + 0.2 && q[1] > y0 && q[1] < y1 + 0.5)) { continue; }
    out.push({ i, s0, s1, y0, y1: y0 + Math.min(high, 2 * t.area / long), n: [t.nx, 0, t.nz], r: [rx, 0, rz], place });
  }
  return out;
}

const STONE = [0.76, 0.735, 0.675, 1]; const FOOT = [0.42, 0.41, 0.385, 1]; const PAINT = [[0.30, 0.36, 0.33], [0.44, 0.42, 0.38], [0.24, 0.29, 0.34]];

export function windowsOf(panes) {
  const out = new Map(); const t = {};
  for (const part of panes) { for (let i = 0; i < part.idx.length; i += 6) { face(part, i, t); const key = block(t.x, t.z); if (!out.has(key)) { out.set(key, []); } out.get(key).push([t.x, t.y, t.z]); } }
  return out;
}
// whether one of the panes in the blocks that the wall runs through is within it
function paned(windows, place, s0, s1, within) {
  const [a, b] = [place(s0, 0), place(s1, 0)]; const cut = (k, side) => Math.floor((side < 0 ? Math.min(a[k], b[k]) - 1 : Math.max(a[k], b[k]) + 1) / BLOCK);
  for (let j = cut(0, -1); j <= cut(0, 1); j++) { for (let k = cut(2, -1); k <= cut(2, 1); k++) { if ((windows.get(j + 4096 * k) || []).some(within)) { return true; } } }
  return false;
}

export function dressLow(part, windows, roof) {
  if (!part.g.attributes.uv1) { return null; }
  const panes = sheet(); const trim = sheet();
  for (const wall of bareWalls(part, windows, roof)) { dress(wall, across(part, wall.i), panes, trim); }
  return trim.position.length ? { panes, trim } : null;
}

const sheet = () => ({ position: [], normal: [], uv1: [], at: [], look: [], kind: [], index: [] });
function quad(to, corners, normal, light, at, look, kind) {
  const n = to.position.length / 3;
  corners.forEach((p, k) => { to.position.push(...p); to.normal.push(...normal); to.uv1.push(...light); to.at.push(...at[k]); to.look.push(...look); to.kind.push(...kind); });
  to.index.push(n, n + 1, n + 2, n, n + 2, n + 3);
}

function dress({ s0, s1, y0, y1, n, r, place }, light, glass, trim) {
  const long = s1 - s0; const high = y1 - y0; const lit = (s, y) => { const p = place(Math.max(s0 + 0.1, Math.min(s1 - 0.1, s)), Math.max(y0 + 0.1, Math.min(y1 - 0.1, y))); return light(...p); };
  // a bar of stone, `out` metres before the wall: its face, its top, its underside and its two ends
  const bar = (a, b, lo, hi, out, look) => {
    const w = b - a; const h = hi - lo; const at = [[0, 0, w, h], [w, 0, w, h], [w, h, w, h], [0, h, w, h]]; const l = lit((a + b) / 2, (lo + hi) / 2); const none = [0, 0, 0, 0];
    quad(trim, [place(a, lo, out), place(b, lo, out), place(b, hi, out), place(a, hi, out)], n, l, at, look, none);
    quad(trim, [place(a, hi, out), place(b, hi, out), place(b, hi, 0), place(a, hi, 0)], [0, 1, 0], l, at, look, none);
    quad(trim, [place(a, lo, 0), place(b, lo, 0), place(b, lo, out), place(a, lo, out)], [0, -1, 0], l, at, look, none);
    quad(trim, [place(a, lo, 0), place(a, lo, out), place(a, hi, out), place(a, hi, 0)], r.map((q) => -q), l, at, look, none);
    quad(trim, [place(b, lo, out), place(b, lo, 0), place(b, hi, 0), place(b, hi, out)], r, l, at, look, none);
  };
  bar(s0 - 0.04, s1 + 0.04, y0, y0 + 0.62, 0.045, FOOT); // (half a metre of it may stand in the ground)
  bar(s0 - 0.09, s1 + 0.09, y1 - 0.20, y1 + 0.02, 0.10, STONE); bar(s0 - 0.05, s1 + 0.05, y1 - 0.29, y1 - 0.20, 0.055, STONE);
  const seed = Math.abs(Math.sin(place(s0, 0)[0] * 12.9898 + place(s0, 0)[2] * 78.233) * 43758.5453) % 1;
  let bays = Math.max(1, Math.round((long - 0.8) / 2.4)); if (long > 5 && !(bays % 2)) { bays += bays > 3 ? -1 : 1; }
  const step = long / bays; const w = Math.min(1.35, step - 0.75); const top = y1 - 0.52; if (w < 0.6) { return; }
  const paint = [...PAINT[Math.floor(seed * 2.999)], 0.2];
  for (let k = 0; k < bays; k++) {
    const mid = s0 + step * (k + 0.5); const a = mid - w / 2; const b = mid + w / 2; const door = long > 5 && k === (bays - 1) / 2 && seed > 0.35; const lo = door ? y0 + 0.1 : y0 + Math.min(1.25, high * 0.4); const h = top - lo; if (h < 0.7) { continue; }
    const one = Math.round(((seed * 7.13 + k * 0.37) % 1) * 255) / 255; const l = lit(mid, (lo + top) / 2);
    quad(glass, [place(a, lo, 0.012), place(b, lo, 0.012), place(b, top, 0.012), place(a, top, 0.012)], n, l, [[0, 0, w, h], [w, 0, w, h], [w, h, w, h], [0, h, w, h]], paint, [one, 1 / 8, 0.07, 1]);
    bar(a - 0.15, a, lo, top, 0.07, STONE); bar(b, b + 0.15, lo, top, 0.07, STONE); bar(a - 0.19, b + 0.19, top, top + 0.17, 0.09, STONE);
    if (!door) { bar(a - 0.21, b + 0.21, lo - 0.11, lo, 0.12, STONE); }
  }
}
