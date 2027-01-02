/* Every car of the real skin, parked, driving by or driven by a visitor:
   its shape, its paint and glass, its lamps, and how a scene's cars are drawn.

   Shape. A car stands on y = 0 with its nose along +x, its right side along +z and its steering
   wheel on the left. Its body is one cubic spline surface: a few curves along the car (half width,
   sill, waist, wing, bonnet) give the net, and everything else asks that surface where it is: the
   arches and the cabin are cut from it, the wings run out to the headlamps, and grille, trim, seams
   and handles lie on it, as finely or as coarsely as it is drawn. The glasshouse is a second
   surface from the cabin's edge to the crown of the roof, with rounded windows cut into it. DESIGNS
   holds the curves, one design a car.
   CAR is the outline of every car, bumpers and mirrors included: for the shapes here and for the
   rule that keeps people and cars apart (real-life.js, real-city.js).
   carKit() → {design: {base, radius, reach, lamps, seat, levels, lining}}, arrays (a worker makes
   them: the job "cars" of real-grow-jobs.js), the rich shape first, then a middle one with all its
   parts, then the simplest; a level is {position, normal, part, hub, index, glass}. base: m between
   its axles, radius: of its wheels, reach: from its middle to its bumpers, lamps: the middle of a
   headlamp and of a rear one, seat: where the driver sits (seatOf). The lined panels and jambs
   draw only when a door opens. doorOf(design) and swing(…) give the hands their targets.

   Drawing. createFleet(…) → fleet, further down: one material for all of a car, near or far, one
   for its panes, one for whoever drives it (real-seat.js), and one each for its shade, its beam and
   the glow round its lamps. */

import * as THREE from "./three.js";
import { ADULTS } from "./figure-cast.js";
import { hyper, buildHyper } from "./real-hyper.js";

// m: half the length and half the width; rad: the front wheels' full lock, still inside them
export const CAR = Object.freeze({ long: 2.18, wide: 0.94, lock: 0.42 });

// what a car is made of: colour (null: the car's own paint), roughness, metal
const SURFACES = {
  body: [null, 0.07, 0.2], roof: [null, 0.07, 0.2], wheel: [null, 0.22, 0], seat: [null, 0.5, 0],
  chrome: [0xe4e6e8, 0.06, 1], steel: [0x8d9092, 0.3, 1], rubber: [0x161617, 0.82, 0],
  white: [0xcfc8b8, 0.6, 0], dark: [0x0c0c0d, 0.7, 0], trim: [0x111113, 0.45, 0],
  cloth: [0x82796a, 0.95, 0], lens: [0xa9b0b2, 0.08, 0.55], tail: [0x6a0606, 0.12, 0],
  amber: [0x9c4208, 0.12, 0], plate: [0xcfcabb, 0.4, 0], glass: [0x0a0e10, 0.04, 0],
  well: [0x060606, 1, 0], mesh: [0x101115, 0.52, 0.32], caliper: [0x49bcfa, 0.24, 0.22],
};
export const PARTS = Object.freeze(Object.keys(SURFACES));
const OWN = 4; // the first parts wear the car's own colours

const { PI, abs, sin, cos, min, max, sign, hypot, round, floor } = Math;
const mix = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => min(b, max(a, x));
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const sub = (a, b) => add(a, b, -1);
const cross = (a, b) =>
  [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a) => { const l = hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const steps = (n, a = 0, b = 1) => Array.from({ length: n + 1 }, (_, i) => mix(a, b, i / n));
const between = (a, b, t) => a.map((v, i) => mix(v, b[i], t));
const ramp = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const X = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], NONE = [0, 0, 0];
const root = (f, a, b) => { // where f, falling or rising over a..b, is nought
  const up = f(b) > f(a);
  for (let i = 0; i < 26; i++) {
    const m = (a + b) / 2;
    if (f(m) > 0 === up) { b = m; } else { a = m; }
  }
  return (a + b) / 2;
};
// a smooth curve through [x, value] knots, level beyond them
function curve(knots) {
  const last = knots.length - 1;
  const slope = (k) => {
    const [a, b] = [knots[max(0, k - 1)], knots[min(last, k + 1)]];
    return (b[1] - a[1]) / (b[0] - a[0]);
  };
  return (x) => {
    if (x <= knots[0][0]) { return knots[0][1]; }
    if (x >= knots[last][0]) { return knots[last][1]; }
    let i = 1;
    while (knots[i][0] < x) { i++; }
    const [x0, y0] = knots[i - 1], [x1, y1] = knots[i];
    const h = x1 - x0, t = (x - x0) / h, s = 1 - t;
    return y0 * s * s * (1 + 2 * t) + y1 * t * t * (3 - 2 * t)
      + h * t * s * (slope(i - 1) * s - slope(i) * t);
  };
}
const spline = (t) => { // the weights of a uniform cubic B-spline
  const s = 1 - t;
  return [s * s * s / 6, (3 * t * t * t - 6 * t * t + 4) / 6,
    (3 * s * s * s - 6 * s * s + 4) / 6, t * t * t / 6];
};

// n + 1 values of t along path(t), a..b: as even as its length and its bends (each radian counts as
// `bend` m) let them lie
function spread(path, n, a = 0, b = 1, bend = 0.25) {
  const ts = steps(240, a, b), ps = ts.map(path), sum = [0];
  for (let i = 1; i < ps.length; i++) {
    const way = sub(ps[i], ps[i - 1]), last = i > 1 ? sub(ps[i - 1], ps[i - 2]) : way;
    const turn = Math.acos(clamp(dot(unit(way), unit(last)), -1, 1));
    sum.push(sum[i - 1] + hypot(...way) + bend * turn);
  }
  let i = 1;
  return steps(n, 0, sum[sum.length - 1]).map((far) => {
    while (i < sum.length - 1 && sum[i] < far) { i++; }
    return mix(ts[i - 1], ts[i], clamp((far - sum[i - 1]) / (sum[i] - sum[i - 1] || 1)));
  });
}

/* What a shape is made with ---- */

const circle = (r, segs) => steps(segs - 1, 0, 1 - 1 / segs)
  .map((t) => [r * cos(t * 2 * PI), r * sin(t * 2 * PI)]);
const BEAD = (w, h, d = 0) => [[-w, -d], [0, h], [w, -d]]; // a half-round strip
const swell = (t, end) => ramp(0, end, min(t, 1 - t)); // from 0 at both ends of 0..1 to 1 between
const cushions = new Map();
// a quarter-turn's worth of a cushion's outline, `soft` 0 (square) to 1 (round), in n steps from a
// to b: [cos, sin, and those of its normal]
function cushion(soft, n, a, b) {
  const key = [soft, n, a].join();
  if (!cushions.has(key)) {
    const pow = (c, e) => sign(c) * abs(c) ** e;
    cushions.set(key, spread((t) => [pow(cos(t), soft), pow(sin(t), soft), 0], n, a, b, 0.4)
      .map((t) => [soft, 2 - soft].flatMap((e) => [pow(cos(t), e), pow(sin(t), e)])));
  }
  return cushions.get(key);
}

// Growing arrays. `side` -1 mirrors what is added to the other side of the car, `axle` is what a
// part turns with: [x, y, z of its pivot, 1 rear wheel, 2 front, 3 steering wheel, 4 front door];
// `shade`: how much sky reaches it.
class Shape {
  constructor() {
    Object.assign(this, { position: [], normal: [], part: [], hub: [], index: [] });
    Object.assign(this, { n: 0, side: 1, axle: [0, 0, 0, 0] });
  }
  vert(p, n, part, shade = 1) {
    const byte = (c) => round(clamp(c, -1, 1) * 127), { side, axle } = this;
    this.position.push(p[0], p[1], p[2] * side);
    this.normal.push(byte(n[0]), byte(n[1]), byte(n[2] * side), 0);
    this.part.push(PARTS.indexOf(part), round(clamp(shade) * 255), 0, 0);
    this.hub.push(axle[0], axle[1], axle[2] * side, axle[3]);
    return this.n++;
  }
  // a face, turned the way its corners' normals look
  face(a, b, c) {
    // Read the packed rows in place. Slicing them for every triangle
    // made the worker collect thousands of temporary vectors.
    const p = this.position, n = this.normal, i = 3 * a, j = 3 * b, k = 3 * c;
    const u = p[j] - p[i], v = p[j + 1] - p[i + 1], w = p[j + 2] - p[i + 2];
    const l = p[k] - p[i], m = p[k + 1] - p[i + 1], h = p[k + 2] - p[i + 2];
    const x = v * h - w * m, y = w * l - u * h, z = u * m - v * l;
    if (x * x + y * y + z * z < 1e-16) { return; }
    const sum = d => n[4 * a + d] + n[4 * b + d] + n[4 * c + d];
    const flip = x * sum(0) + y * sum(1) + z * sum(2) < 0;
    this.index.push(a, flip ? c : b, flip ? b : c);
  }
  // rows of points, joined: at(row, column) → [point, normal, shade]
  sheet(rows, cols, part, at, loop = false) {
    const id = [];
    for (let i = 0; i < rows; i++) {
      const row = [];
      for (let j = 0; j < cols; j++) {
        const [p, n, shade] = at(i, j);
        row.push(this.vert(p, n, part, shade));
      }
      id.push(row);
    }
    for (let i = 0; i + 1 < rows; i++) {
      for (let j = 0; j + (loop ? 0 : 1) < cols; j++) {
        const k = (j + 1) % cols;
        this.face(id[i][j], id[i][k], id[i + 1][k]);
        this.face(id[i][j], id[i + 1][k], id[i + 1][j]);
      }
    }
    return id;
  }
  // a profile of [across, out] points drawn along frames {p, out, across}
  sweep(frames, profile, part, how = {}) {
    const { closed = false, loop = false, size = () => 1, shade = 1, cap = false } = how;
    const m = profile.length, f = loop ? [...frames, frames[0]] : frames;
    const normals = profile.map((_, i) => {
      const a = profile[closed ? (i + m - 1) % m : max(0, i - 1)];
      const b = profile[closed ? (i + 1) % m : min(m - 1, i + 1)];
      const l = hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return [(a[1] - b[1]) / l, (b[0] - a[0]) / l];
    });
    const area = profile.reduce((s, a, i) => {
      const b = profile[(i + 1) % m];
      return s + a[0] * b[1] - a[1] * b[0];
    }, 0);
    const turn = closed && area > 0 ? -1 : 1;
    const id = this.sheet(f.length, m, part, (i, j) => {
      const { p, out, across } = f[i], k = size(i / (f.length - 1));
      const [x, y] = profile[j], [nx, ny] = normals[j];
      const n = add(add(NONE, across, nx * turn), out, ny * turn);
      return [add(add(p, across, x * k), out, y * k), unit(n), shade];
    }, closed);
    for (const e of cap ? [0, f.length - 1] : []) {
      const way = unit(sub(f[e].p, f[e ? e - 1 : 1].p)), P = this.position;
      const ring = id[e].map((v) =>
        this.vert([P[v * 3], P[v * 3 + 1], P[v * 3 + 2] * this.side], way, part, shade));
      for (let j = 1; j + 1 < m; j++) { this.face(ring[0], ring[j], ring[j + 1]); }
    }
  }
  tube(points, r, part, segs = 6) {
    const frames = points.map((p, i) => {
      const way = unit(sub(points[min(points.length - 1, i + 1)], points[max(0, i - 1)]));
      const across = unit(cross(way, abs(way[1]) > 0.95 ? X : Y));
      return { p, across, out: unit(cross(across, way)) };
    });
    this.sweep(frames, circle(r, segs), part, { closed: true });
  }
  // a profile of [radius, along] points turned round an axis, from its rear end to its front one
  lathe(at, axis, profile, segs, part, shade = 1) {
    const u = unit(cross(axis, abs(axis[1]) > 0.9 ? X : Y)), v = cross(axis, u);
    this.sheet(profile.length, segs, part, (i, j) => {
      const a = profile[max(0, i - 1)], b = profile[min(profile.length - 1, i + 1)];
      const t = (j / segs) * 2 * PI, way = add(add(NONE, u, cos(t)), v, sin(t));
      const l = hypot(b[0] - a[0], b[1] - a[1]) || 1, [r, along] = profile[i];
      const n = add(add(NONE, way, (b[1] - a[1]) / l), axis, (a[0] - b[0]) / l);
      return [add(add(at, axis, along), way, r), n, shade];
    }, true);
  }
  // a cushion: a box with round edges (`soft` 1: a ball, 0: a box), leaning back by `lean`
  pad(at, half, part, [segs, rings], { soft = 0.35, lean = 0, shade = 1 } = {}) {
    const cl = cos(lean), sl = sin(lean);
    const tilt = ([x, y, z]) => [x * cl - y * sl, x * sl + y * cl, z];
    const up = cushion(soft, rings - 1, -PI / 2, PI / 2), about = cushion(soft, segs, 0, 2 * PI);
    this.sheet(rings, segs, part, (i, j) => {
      const [ca, sa, na, ma] = up[i], [cb, sb, nb, mb] = about[j];
      return [add(at, tilt([half[0] * ca * cb, half[1] * sa, half[2] * ca * sb])),
        unit(tilt([na * nb / half[0], ma / half[1], na * mb / half[2]])), shade];
    }, true);
  }
  both(make) {
    for (const side of [1, -1]) { this.side = side; make(); }
    this.side = 1;
  }
  arrays() {
    return { position: new Float32Array(this.position), normal: new Int8Array(this.normal),
      part: new Uint8Array(this.part), hub: new Float32Array(this.hub),
      index: new Uint16Array(this.index) };
  }
}

/* The body ---- */

// The rails of a section run from under the sill (0) over the waist and the wing to the middle.
const WAIST = 3, SHOULDER = 5, WING = 6, MIDDLE = 9;

function bodyOf(d) {
  const [wide, sill, waist, wing, centre, dip] =
    ["wide", "sill", "waist", "wing", "centre", "dip"].map((k) => curve(d[k]));
  const section = (x) => {
    const w = wide(x), s = sill(x), m = waist(x), c = wing(x), h = centre(x);
    return [[s, w - 0.15], [s + 0.015, w - 0.06], [mix(s, m, 0.45), w - 0.012], [m, w],
      [mix(m, c, 0.6), w - 0.014], [c - 0.03, w - 0.055], [c, w - 0.17],
      [min(c, h) - dip(x), w * 0.6], [h - 0.012, w * 0.33], [h, 0]];
  };
  // The net's rows: evenly along the car, then closing over the nose and the tail. Towards an end
  // the hollow between wing and bonnet fills up: a hollow section, closed, would fold over itself.
  const row = (x) => {
    const full = ramp(0.8, 0.1, min(d.nose.x - x, x - d.tail.x));
    return section(x).map(([y, z], j, all) => {
      let top = y;
      for (const [ya, za] of all.slice(WAIST, max(WAIST, j))) {
        for (const [yb, zb] of all.slice(j + 1)) {
          top = max(top, mix(ya, yb, (za - z) / (za - zb)));
        }
      }
      return [x, mix(y, top, full), z];
    });
  };
  const shut = (end) => {
    const e = d[end > 0 ? "nose" : "tail"], w = wide(e.x), whole = row(e.x);
    const last = [[0.45 * e.r, 1], [0.06, 0.99], [0.014, 0.94], [0, 0.8], [0, 0.43], [0, 0]];
    return [[e.r, 1], ...last].map(([back, close]) => whole.map(([, y, z]) => {
      const zz = z * close, yy = y > e.y ? mix(e.y, y, close) : y;
      return [e.x - end * (back + e.sweep * (zz / w) ** 2) + e.lean * (yy - e.y), yy, zz];
    }));
  };
  const a = d.tail.x + d.tail.r + 0.22, b = d.nose.x - d.nose.r - 0.22;
  const net = [...shut(-1).reverse(), ...steps(round((b - a) / 0.27), a, b).map(row), ...shut(1)];
  const rows = net.length, end = rows - 1;
  const past = (p, q) => add(p, sub(p, q)); // the net carried on beyond its edge
  const knot = (i, j) => {
    if (i < 0) { return past(knot(0, j), knot(1, j)); }
    if (i >= rows) { return past(knot(end, j), knot(end - 1, j)); }
    if (j < 0) { return past(net[i][0], net[i][1]); }
    if (j <= MIDDLE) { return net[i][j]; }
    const [x, y, z] = net[i][2 * MIDDLE - j];
    return [x, y, -z];
  };
  const grid = Array.from({ length: rows + 2 }, (_, i) =>
    Array.from({ length: MIDDLE + 3 }, (__, j) => knot(i - 1, j - 1)));
  const point = (u, v) => {
    const i = clamp(floor(v), 0, end - 1), j = clamp(floor(u), 0, MIDDLE - 1);
    const vs = spline(v - i), us = spline(u - j), p = [0, 0, 0];
    for (let r = 0; r < 4; r++) {
      for (let c = 0; c < 4; c++) {
        const k = vs[r] * us[c], q = grid[i + r][j + c];
        p[0] += k * q[0]; p[1] += k * q[1]; p[2] += k * q[2];
      }
    }
    return p;
  };
  const normal = (u, v) => {
    const e = 2e-3, w = clamp(v, 0.05, end - 0.05);
    const along = sub(point(u, w + e), point(u, w - e));
    return unit(cross(along, sub(point(min(MIDDLE, u + e), w), point(max(0, u - e), w))));
  };
  // What lies on the body lies on its skin as it is drawn, flat faces and all, and shares its
  // normals: {vs, us: per column, spots: per row and column}.
  let skin = null;
  const at = (u, v) => ({ p: point(u, v), n: normal(u, v) });
  const lay = (u, v) => {
    if (!skin) { return { ...at(u, v), u, v }; }
    const { vs, us, spots } = skin;
    let j = 0, i = 0;
    while (j < vs.length - 2 && vs[j + 1] < v) { j++; }
    const f = clamp((v - vs[j]) / (vs[j + 1] - vs[j])), row = (k) => mix(us[j][k], us[j + 1][k], f);
    while (i < spots.length - 2 && row(i + 1) < u) { i++; }
    const g = clamp((u - row(i)) / (row(i + 1) - row(i) || 1));
    const a = spots[i][j], b = spots[i + 1][j + 1], c = f > g ? spots[i][j + 1] : spots[i + 1][j];
    const [s, t] = f > g ? [f, g] : [g, f]; // from a to c, then from c to b
    const on = (k) => add(add(a[k], sub(c[k], a[k]), s), sub(b[k], c[k]), t);
    return { p: on("p"), n: unit(on("n")), u, v };
  };
  const along = (x, u = WAIST) => root((v) => point(u, v)[0] - x, 0, end);
  const solve = (x, u, next) => { // the place over x whose rail `next` finds
    let v = along(x, u);
    for (let i = 0; i < 3; i++) { u = next(v); v = along(x, u); }
    return lay(u, v);
  };
  const REACH = 4.95; // the rows that make the nose, or the tail
  const from = { 1: end - 5, "-1": 0.05 };
  const spots = Object.fromEntries([1, -1].map((way) => [way,
    steps(16, from[way], from[way] + REACH).flatMap((v) =>
      steps(12, 0, MIDDLE).map((u) => [u, v, ...point(u, v)]))]));
  return {
    end, point, at, lay, along,
    wear(made) { skin = made; },
    // over the skin, straight on from a place, setting out `way`: n + 1 places in `length` m
    walk({ u, v }, way, length, n) {
      const e = 1e-3, places = [];
      for (let i = 0; ; i++) {
        const here = at(u, v), { p, n: up } = here;
        way = unit(add(way, up, -dot(way, up)));
        places.push({ p, n: up, u, v, way });
        if (i === n) { return places; }
        const du = sub(point(u + e, v), p), dv = sub(point(u, v + e), p), k = length / n * e;
        const a = dot(du, du), b = dot(du, dv), c = dot(dv, dv), f = dot(du, way), g = dot(dv, way);
        const det = (a * c - b * b) || 1;
        u = clamp(u + k * (f * c - g * b) / det, 0, MIDDLE);
        v = clamp(v + k * (g * a - f * b) / det, 0, end);
      }
    },
    side(x, y) {
      const { p, n } = solve(x, WAIST, (v) => root((u) => point(u, v)[1] - y, 0, WING - 0.2));
      return { p: [x, y, p[2]], n };
    },
    top(x, z) {
      const { p, n } = solve(x, WING, (v) =>
        root((u) => point(u, v)[2] - abs(z), WAIST + 1, MIDDLE));
      return { p: [x, p[1], abs(z)], n };
    },
    // on the nose (way 1) or the tail (way -1), looking along the car
    face(y, z, way = 1) {
      const zz = max(0.03, abs(z)), first = from[way];
      let near = Infinity, u = 0, v = 0;
      for (const q of spots[way]) {
        const off = (q[3] - y) ** 2 + (q[4] - zz) ** 2;
        if (off < near) { near = off; [u, v] = q; }
      }
      for (let i = 0; i < 12; i++) {
        const e = 1e-3, p = point(u, v), fy = y - p[1], fz = zz - p[2];
        if (abs(fy) + abs(fz) < 1e-6) { break; }
        const du = sub(point(u + e, v), p), dv = sub(point(u, v + e), p);
        const det = (du[1] * dv[2] - du[2] * dv[1]) / e;
        if (abs(det) < 1e-9) { break; }
        u = clamp(u + (fy * dv[2] - fz * dv[1]) / det, 0, MIDDLE);
        v = clamp(v + (du[1] * fz - du[2] * fy) / det, first, first + REACH);
      }
      const { p, n } = lay(u, v), k = clamp(z / 0.03, -1, 1);
      return { p: [p[0], y, z], n: unit([n[0], n[1], n[2] * k]), u, v };
    },
  };
}

const ARCH = 2.3; // how square a wheel's arch is: 2 an ellipse

// a rounded oblong seen from above: round the angle t, and half its width at x
const loopAt = ({ x, a, b, n }, t) => {
  const r = (abs(cos(t) / a) ** n + abs(sin(t) / b) ** n) ** (-1 / n);
  return [x + r * cos(t), r * sin(t)];
};
const halfAt = ({ x: at, a, b, n }, x) => b * (1 - min(1, abs(x - at) / a) ** n) ** (1 / n);
const WELL = 0.4; // m from the middle of the car to the walls of the wheel wells

function buildBody(s, d, body, fine, door, lining) {
  const { base } = d.house, vs = [];
  const put = (v, room) => { if (vs.every((o) => abs(o - v) > room)) { vs.push(v); } };
  const over = (list, x, r, u, room) =>
    list.forEach((t) => put(body.along(x - r * cos(t * PI), u), room));
  over([0, 1], base.x, base.a, MIDDLE, 0);
  for (const { x, r } of d.arches) {
    over([0, 1], x, r, WAIST, 1e-3);
    over(steps(fine.arch), x, r, WAIST, 0.02);
  }
  const cut = door && [door.rear, door.front].map(x => body.along(x));
  cut?.forEach(v => put(v, 0));
  const edge = (t) => { const [x, z] = loopAt(base, t); return [x, 0, z]; }; // the cabin's
  for (const t of spread(edge, fine.cabin, 0, PI)) {
    const x = edge(t)[0];
    if (door && min(abs(x - door.front), abs(x - door.rear)) < fine.room * 0.3) { continue; }
    put(body.along(x, MIDDLE), fine.room / 4);
  }
  for (const t of steps(fine.ends)) {
    put(t * 3.4, fine.room / 2);
    put(body.end - t * 3.4, fine.room / 2);
  }
  steps(fine.along, 0, body.end).forEach((v) => put(v, fine.room * 1.4));
  vs.sort((a, b) => a - b);
  const under = vs.map((v) => { // the sill, or the arch over a wheel
    const x = body.point(1, v)[0], arch = d.arches.find((o) => abs(x - o.x) < o.r - 1e-3);
    if (!arch) { return 0; }
    const low = body.point(0, v)[1], k = 1 - abs((x - arch.x) / arch.r) ** ARCH;
    const y = low + (arch.top - low) * k ** (1 / ARCH);
    return root((u) => body.point(u, v)[1] - y, 0, SHOULDER);
  });
  const edgeAt = (v) => { // the bonnet's middle, or the cabin's edge
    const off = (u) => {
      const p = body.point(u, v);
      return (abs(p[0] - base.x) / base.a) ** base.n + (abs(p[2]) / base.b) ** base.n - 1;
    };
    return off(MIDDLE) >= 0 ? MIDDLE : root(off, SHOULDER, MIDDLE);
  };
  const upto = vs.map(edgeAt);
  const us = vs.map((_, j) => [
    ...steps(fine.lower).map((t) => max(under[j], SHOULDER * t ** 0.75)),
    ...steps(fine.upper).slice(1).map((t) => min(upto[j], mix(SHOULDER, MIDDLE, t ** 1.3)))]);
  const [a, b] = cut?.map(v => vs.indexOf(v)) || [];
  if (door) {
    for (let j = a; j <= b; j++) {
      us[j][1] = root(u => body.point(u, vs[j])[1] - door.foot, 0, WAIST);
    }
  }
  const spots = us[0].map((_, i) => vs.map((v, j) => body.at(us[j][i], v)));
  if (door) { // carry the seams from the wing to the two posts of the window
    const aft = max(d.arches[0].x + d.arches[0].r, base.x - base.a);
    const fore = min(d.arches[1].x - d.arches[1].r, base.x + base.a);
    const post = loopAt(base, d.house.front.to)[0], glass = loopAt(base, d.house.front.from)[0];
    const to = x => x < door.rear ? mix(aft, post, (x - aft) / (door.rear - aft))
      : x > door.front ? mix(glass, fore, (x - door.front) / (fore - door.front))
      : mix(post, glass, (x - door.rear) / (door.front - door.rear));
    for (const [j, v] of vs.entries()) {
      const x = body.point(WAIST, v)[0];
      if (x <= aft || x >= fore) { continue; }
      for (let i = fine.lower + 1; i < spots.length; i++) {
        const k = (us[j][i] - SHOULDER) / (upto[j] - SHOULDER || 1);
        const w = body.along(mix(x, to(x), k));
        spots[i][j] = body.at(mix(SHOULDER, edgeAt(w), k), w);
      }
    }
  }
  body.wear({ vs, us, spots });
  if (lining) { lineDoor(lining, d, door, spots, a, b); }
  s.both(() => {
    const patch = (from, to, low, high) =>
      s.sheet(high - low + 1, to - from + 1, "body", (i, j) => {
        const { p, n } = spots[i + low][j + from];
        return [p, n, mix(0.45, 1, ramp(0.12, 0.62, p[1]))];
      });
    const top = spots.length - 1, end = vs.length - 1;
    if (door) { // duplicate just the edges. No triangle straddles the joint.
      patch(0, a, 0, top);
      patch(b, end, 0, top);
      patch(a, b, 0, 1);
      s.axle = hinge(door);
      patch(a, b, 1, top);
      s.axle = [0, 0, 0, 0];
    } else { patch(0, end, 0, top); }
    for (const { x, r } of d.arches) { // the arch's rolled lip and the well behind it
      const js = [...vs.keys()].filter((j) => abs(body.point(1, vs[j])[0] - x) < r + 1e-3);
      const edge = js.map((j) => body.point(under[j], vs[j]));
      const inward = edge.map((p) => unit([x - p[0], 0.3 - p[1], 0]));
      if (fine.far) { continue; }
      s.sheet(2, js.length, "body", (i, k) => [add(edge[k], Z, i * -0.03), inward[k], 0.5]);
      s.sheet(3, js.length, "well", (i, k) => {
        const [px, py, pz] = edge[k];
        return i < 2 ? [[px, py, i ? WELL : pz - 0.028], inward[k], 0.25]
          : [[px, 0.235, WELL], Z, 0.2];
      });
    }
  });
  const [rear, front] = d.arches.map((o) => o.x); // the floor
  s.sheet(2, 2, "well", (i, j) =>
    [[i ? front + 0.25 : rear - 0.25, 0.25, j ? 0.5 : -0.5], [0, -1, 0], 0.2]);
}

/* The glasshouse ---- */

const CROWN = 5; // the glasshouse's height runs from 0 at the cabin's edge to here

function houseOf({ house: { base, cant, crown, bulge } }, body) {
  // the cabin's edge lies on the body: its height round the loop, looked up between N places
  const N = 180;
  const feet = Array.from({ length: N }, (_, i) =>
    body.top(...loopAt(base, i * 2 * PI / N)).p[1]);
  const height = (t) => {
    const k = ((t / (2 * PI)) % 1 + 1) % 1 * N, i = floor(k);
    return spline(k - i).reduce((y, w, j) => y + w * feet[(i + j - 1 + N) % N], 0);
  };
  const known = new Map();
  const ribs = (t) => {
    const key = round(t * 1e6);
    if (known.has(key)) { return known.get(key); }
    const [bx, bz] = loopAt(base, t), [cx, cz] = loopAt(cant, t);
    const foot = [bx, height(t), bz], edge = [cx, cant.y + cant.rise * cos(t), cz];
    const middle = add(add(NONE, foot, 0.5), edge, 0.5), out = unit([cx - crown.x, 0, cz]);
    const roof = (k) => [mix(crown.x, cx, k), crown.y - (crown.y - edge[1]) * k ** 2.7, cz * k];
    const q = [foot, add(middle, out, bulge), edge, roof(0.74), roof(0.36), [crown.x, crown.y, 0]];
    known.set(key, q);
    return q;
  };
  const point = (t, h) => {
    const q = ribs(t), i = clamp(floor(h), 0, CROWN - 1), p = [0, 0, 0];
    spline(h - i).forEach((w, k) => {
      const j = i + k - 1;
      const a = j < 0 ? add(q[0], sub(q[0], q[1])) : j > CROWN ? ribs(t + PI)[CROWN - 1] : q[j];
      p[0] += w * a[0]; p[1] += w * a[1]; p[2] += w * a[2];
    });
    return p;
  };
  const normal = (t, h) => {
    const e = 1e-3, g = min(h, CROWN - 0.04);
    const up = sub(point(t, g + e), point(t, max(0, g - e)));
    return unit(cross(up, sub(point(t + e, g), point(t - e, g))));
  };
  return { point, normal };
}

function buildHouse(s, glass, d, body, house, fine, door, lining) {
  const { eaves, screen, front, rear, back } = d.house, { across, updown } = fine;
  const spot = (t, h, out = 0) => add(house.point(t, h), house.normal(t, h), out);
  const roof = ([t, h]) => [house.point(t, h), house.normal(t, h), 1];
  const other = (w) => ({ ...w, from: -w.to, to: -w.from, before: w.after, after: w.before });
  const windows = [{ ...screen, from: -screen.to }, { ...front, side: 1 }, rear,
    { ...other(front), side: -1 }, other(rear),
    { ...back, to: 2 * PI - back.from, over: 0.016 }]; // the back one reaches higher up
  const cols = [], open = [];
  for (const w of windows) {
    const { from, to, over = 0.04 } = w, mid = (from + to) / 2, e = 1e-3;
    const span = (a, b) => hypot(...sub(house.point(...a), house.point(...b))) / (2 * e);
    const mt = span([mid + e, 0.9], [mid - e, 0.9]), mh = span([mid, 0.9 + e], [mid, 0.9 - e]);
    // the opening's half size and middle, in metres on the surface, inside its pillars
    const x0 = from * mt + (w.before ?? w.post), x1 = to * mt - (w.after ?? w.post);
    const y0 = 0.035, y1 = eaves * mh - over;
    const half = [(x1 - x0) / 2, (y1 - y0) / 2], at = [(x0 + x1) / 2, (y0 + y1) / 2];
    const soft = min(w.round, ...half);
    const xs = across(half[0] * 2), ys = updown;
    const ring = [...xs.map((k) => [k, 0]), ...ys.slice(1).map((k) => [1, k]),
      ...xs.slice(0, -1).reverse().map((k) => [k, 1]),
      ...ys.slice(1, -1).reverse().map((k) => [0, k])];
    const inner = ring.map((k) => { // the ring drawn in to the opening, its corners round
      const q = k.map((c, i) => mix(-half[i], half[i], c));
      const m = q.map((c, i) => clamp(c, soft - half[i], half[i] - soft));
      const g = soft / (hypot(q[0] - m[0], q[1] - m[1]) || 1);
      return [(at[0] + mix(m[0], q[0], g)) / mt, (at[1] + mix(m[1], q[1], g)) / mh];
    });
    const outer = ring.map(([a, c]) => [mix(from, to, a), eaves * c]);
    const axle = door && w.side ? hinge(door, w.side) : [0, 0, 0, 0];
    if (lining && w.side) { // the rubber seals around the opening and on the window frame
      const rail = [...outer.slice(xs.length - 1), outer[0]];
      const frames = rail.map(([t, h], i) => {
        const before = house.point(...rail[max(0, i - 1)]);
        const after = house.point(...rail[min(rail.length - 1, i + 1)]);
        const out = house.normal(t, h);
        return { p: house.point(t, h), out, across: unit(cross(out, sub(after, before))) };
      });
      lining.sweep(frames, [[0, 0], [0.008, -0.005], [0.014, -0.009]], "rubber");
      lining.axle = axle;
      lining.sweep(frames, [[0, 0], [-0.003, -0.013], [-0.013, -0.017]], "trim");
      lining.axle = [0, 0, 0, 0];
    }
    s.axle = axle;
    s.sheet(2, ring.length, "roof", (i, j) => roof((i ? inner : outer)[j]), true);
    cols.push(...xs.slice(0, -1).map((k) => mix(from, to, k)));
    open.push({ inner, middle: [at[0] / mt, at[1] / mh], wide: Boolean(w.post), axle });
  }
  s.axle = [0, 0, 0, 0];
  for (const [a, b] of [[rear.to, back.from], [-back.from, -rear.to]]) { // the rear pillars
    s.sheet(updown.length, 3, "roof", (i, j) => roof([mix(a, b, j / 2), eaves * updown[i]]));
    cols.push(a, (a + b) / 2);
  }
  const turn = cols.map((t) => (t + 2 * PI) % (2 * PI)).sort((a, b) => a - b);
  s.sheet(fine.roof + 1, turn.length, "roof", (i, j) =>
    roof([turn[j], mix(eaves, CROWN, (i / fine.roof) ** 0.9)]), true);
  if (fine.far) { s.axle = driverHead(seatOf(d, body)); }
  for (const { inner, middle, wide, axle } of open) {
    if (glass) { s.axle = glass.axle = axle; }
    const rings = glass && wide ? [1, 0.55, 0] : [1, 0];
    (glass || s).sheet(rings.length, inner.length, "glass", (i, j) => {
      const [t, h] = inner[j].map((c, k) => mix(middle[k], c, rings[i]));
      return [spot(t, h, glass ? -0.007 : -0.002), house.normal(t, h), 1];
    }, true);
    if (fine.far) { continue; }
    const m = inner.length, frames = inner.map(([t, h], i) => {
      const [a, b] = [inner[(i + m - 1) % m], inner[(i + 1) % m]].map((q) => house.point(...q));
      const out = house.normal(t, h), way = unit(sub(b, a));
      return { p: house.point(t, h), out, across: unit(cross(out, way)) };
    });
    s.sweep(frames, fine.rich ? [[-0.007, -0.014], [0.001, 0.008], [0.011, 0]]
      : [[-0.007, -0.01], [0.009, 0.006]], "chrome", { loop: true });
  }
  s.axle = [0, 0, 0, 0];
  if (fine.far) { return; }
  // the strip round the cabin's foot, on the bodywork that meets it there
  const { base } = d.house, foot = (t) => {
    const p = house.point(t, 0), skin = body.top(...loopAt(base, t)).p;
    return { p: [p[0], max(p[1], skin[1]) + 0.003, p[2]], out: house.normal(t, 0.05), across: Y };
  };
  const feet = spread((t) => house.point(t, 0), fine.foot / 2, 0, PI);
  s.both(() => acrossDoor(s, door, feet, front.from, front.to,
    list => s.sweep(list.map(foot), BEAD(0.011, 0.007), "chrome")));
  for (const way of [1, -1]) { // the gutters over the doors
    const over = steps(fine.trim, screen.to * 0.86, rear.to + 0.12).map((t) => way * t);
    // clear of the roof, whose lining they would cut through between two of their points
    s.sweep(over.map((t) => ({ p: spot(t, eaves + 0.06, 0.005), across: Y,
      out: house.normal(t, eaves + 0.06) })), BEAD(0.005, 0.008), "chrome",
    { size: (k) => 0.2 + 0.8 * swell(k, 0.08) });
  }
  if (!fine.rich) { return; }
  for (const from of [0.4, 0]) { // the wipers at rest: side by side, low along the glass
    const on = (list, r, part) =>
      s.tube(list.map(([t, h]) => spot((from - t) * screen.to, h, 0.012)), r, part, 4);
    on([[0, 0.05], [0.12, 0.13], [0.34, 0.2]], 0.0035, "steel");
    on([[0.04, 0.13], [0.34, 0.2], [0.64, 0.22]], 0.0045, "trim");
  }
}

/* Wheels, lamps, bright work and the cabin ---- */

// what a [radius, along] profile has at a radius
const alongAt = (list, r) => {
  const i = max(1, list.findIndex((q, k) => k && (q[0] - r) * (list[k - 1][0] - r) <= 0));
  const [a, b] = [list[i - 1], list[i]];
  return mix(a[1], b[1], (r - a[0]) / (b[0] - a[0]));
};
const DISC = [[0.181, 0.045], [0.166, 0.028], [0.142, 0.029], [0.09, 0.056]]; // a steel wheel

function buildWheels(s, d, fine) {
  const { r, half, z, white } = d.tyre, k = r / 0.31, { hub: segs } = fine;
  d.arches.forEach(({ x }, i) => s.both(() => {
    const at = [x, r, z];
    s.axle = [...at, i ? 2 : 1];
    const run = (part, list, shade, n = segs) =>
      s.lathe(at, Z, list.map(([a, b]) => [a * k, b * half / 0.082]), n, part, shade);
    if (fine.far) {
      run("rubber", [[0.31, -0.06], [0.305, 0.06], [white ? 0.258 : 0.2, 0.078]], 0.8);
      if (white) { run("white", [[0.258, 0.078], [0.225, 0.075]]); }
      run(d.wire ? "steel" : "wheel", [[white ? 0.225 : 0.2, 0.075], [0, 0.07]], 0.8);
      return;
    }
    const thin = (rich, poor) => (fine.rich ? rich : poor);
    run("rubber", thin([[0.3, -0.07], [0.31, 0.02], [0.296, 0.069], [0.262, 0.082], [0.2, 0.056]],
      [[0.302, -0.07], [0.306, 0.05], [0.262, 0.082], [0.2, 0.056]]), 0.9, fine.wheel);
    if (white) { run("white", [[0.258, 0.0832], [0.232, 0.0762]], 1, fine.wheel); }
    run("chrome", thin([[0.206, 0.066], [0.198, 0.07], [0.18, 0.045]],
      [[0.206, 0.068], [0.18, 0.045]]));
    if (d.wire) {
      run("steel", [[0.184, 0.046], [0.17, -0.03]], 0.7);
      run("chrome", thin([[0.036, 0.02], [0.036, 0.078], [0.03, 0.09], [0.018, 0.096], [0, 0.097]],
        [[0.036, 0.02], [0.034, 0.084], [0, 0.097]]), 1, segs / 2);
      const spot = (a, radius, deep) => add(at, [cos(a) * radius * k, sin(a) * radius * k, deep]);
      for (let j = 0; j < fine.spokes; j++) { // crossed, from the hub's two ends to the rim
        const a = (j / fine.spokes) * 2 * PI, lean = (j % 2 ? 1 : -1) * 0.42, deep = j % 4 < 2;
        const p = spot(a + lean, 0.036, deep ? 0.03 : 0.072);
        const q = spot(a, 0.182, deep ? 0.012 : 0.036), way = unit(sub(q, p));
        const thick = 0.104 / fine.spokes, w = [-way[1] * thick, way[0] * thick, 0];
        const v = [add(p, w), sub(p, w), sub(q, w), add(q, w)]
          .map((c) => s.vert(c, Z, "chrome", 0.9));
        s.face(v[0], v[1], v[2]);
        s.face(v[0], v[2], v[3]);
      }
      return;
    }
    run("wheel", DISC);
    run("chrome", thin([[0.098, 0.054], [0.09, 0.066], [0.056, 0.081], [0, 0.088]],
      [[0.098, 0.054], [0.07, 0.076], [0, 0.088]]), 1, round(segs * 0.7));
    for (let j = 0; j < 8; j++) { // the vents of a steel wheel, on its disc
      const a = (j / 8) * 2 * PI, u = [cos(a), sin(a), 0], v = [-sin(a), cos(a), 0];
      const rim = circle(1, fine.vent).map(([p, q]) => {
        const out = 0.147 + p * 0.011, deep = alongAt(DISC, out) * half / 0.082 + 0.0015;
        return s.vert(add(add(add(at, u, out * k), v, q * 0.021), Z, deep), Z, "well", 0.2);
      });
      for (let t = 1; t + 1 < rim.length; t++) { s.face(rim[0], rim[t], rim[t + 1]); }
    }
  }));
  s.axle = [0, 0, 0, 0];
}

// The wing drawn out to a headlamp: from the ring of radius r round `at` it runs back over the body
// and sinks into it, far back along the wing, at once below and towards the grille.
function buildPod(s, body, face, at, r, [segs, rings]) {
  const N = 40;
  const lines = steps(segs - 1, 0, 2 * PI * (1 - 1 / segs)).map((t) => {
    const out = [0, sin(t), cos(t)], back = ramp(-0.35, 0.95, 0.62 * sin(t) + 0.78 * cos(t));
    const far = r * mix(1.5, 4.2, back), way = body.walk(face, out, far, N), rim = add(at, out, r);
    const off = way.map(({ p }) => dot(sub(rim, p), sub(rim, p)));
    const from = min(off.indexOf(min(...off)), N - 4), { p, n, way: on } = way[from];
    const over = sub(rim, p), high = dot(over, n), aside = add(over, n, -high);
    // it leaves the ring straight back, as steeply as the body under it lies
    const fall = clamp(n[0] / max(1e-3, -on[0]) * far * (1 - from / N) / max(1e-3, high), 0.5, 3);
    return (k) => { // on the smooth body, and on its skin
      const i = mix(from, N, k), j = min(N - 1, floor(i)), q = 1 - k;
      const [a, b] = [way[j], way[j + 1]], mid = (key) => between(a[key], b[key], i - j);
      const up = unit(mid("n")), lift = add(aside.map((c) => c * q * q), up,
        high * q * q * (1 + 2 * k - fall * k));
      const skin = body.lay(mix(a.u, b.u, i - j), mix(a.v, b.v, i - j));
      const on = add(add(skin.p, lift), up, 0.003 * k * q - 0.001 * k);
      return { p: add(mid("p"), lift), on, skin, out };
    };
  });
  s.sheet(rings + 1, segs, "body", (j, i) => {
    const k = (j / rings) ** 1.3, { on, skin, out } = lines[i](k);
    const near = [1, segs - 1].map((o) => lines[(i + o) % segs](k).p);
    const [a, b] = [max(0, k - 0.02), min(1, k + 0.02)].map((o) => lines[i](o).p);
    const up = unit(cross(sub(near[0], near[1]), sub(b, a)));
    const own = add(NONE, up, dot(up, between(out, skin.n, k)) < 0 ? -1 : 1);
    return [on, unit(between(own, skin.n, k ** 3)), 1];
  }, true);
}

// where a car's lamps are: the middle of each on its right side, as the glow round them needs it
const lampsOf = ({ lamps: { head, tail } }, body) => ({
  head: add([body.face(head.y, head.z).p[0], head.y, head.z], X, head.out),
  tail: body.face(tail.y, tail.z, -1).p,
});

function buildLamps(s, d, body, fine) {
  const { head, tail, turn } = d.lamps, { head: at } = lampsOf(d, body);
  s.both(() => {
    const k = head.r / 0.1;
    const run = (part, list) =>
      s.lathe(at, X, list.map(([a, b]) => [a * k, b * k]), fine.lamp, part);
    buildPod(s, body, body.face(head.y, head.z), at, 0.114 * k, fine.pod);
    if (fine.far) {
      run("chrome", [[0.12, 0], [0.092, 0.028]]);
      run("lens", [[0.094, 0.028], [0, 0.05]]);
    } else {
      const more = (...list) => (fine.rich ? list : []);
      run("chrome", [[0.112, -0.012], [0.12, 0.009], ...more([0.112, 0.027]), [0.094, 0.024]]);
      run("lens", [[0.0945, 0.025], ...more([0.075, 0.039]), [0.04, 0.05], [0, 0.053]]);
      const { p, n } = body.face(turn.y, turn.z), out = unit(add(n, X)), m = fine.turn;
      s.lathe(p, out, [[0.036, -0.012], ...more([0.036, 0.008]), [0.03, 0.012]], m, "chrome");
      s.lathe(p, out, [[0.03, 0.011], ...more([0.022, 0.024]), [0, 0.03]], m, "amber");
    }
    const { p, n } = body.face(tail.y, tail.z, -1), out = unit(sub(n, X)), segs = fine.tail;
    const rings = fine.far ? [[1, 0], [0, 1]]
      : [[1, 0], [0.96, 0.6], ...(fine.rich ? [[0.7, 0.92]] : []), [0, 1]];
    const lamp = (grow, part, deep) => s.sheet(rings.length, segs, part, (i, j) => {
      const t = (j / segs) * 2 * PI, [a, h] = rings[i];
      const q = add(p, [0, sin(t) * tail.tall * a * grow, cos(t) * tail.broad * a * grow]);
      const up = unit([0, sin(t) / tail.tall, cos(t) / tail.broad]);
      return [add(q, out, deep * h - 0.012), unit(add(out, up, 1.4 * a * a)), 1];
    }, true);
    if (!fine.far) { lamp(1.2, "chrome", 0.024); }
    lamp(1, "tail", 0.042);
  });
}

function buildGrille(s, { y, tall, broad, n, flare = 0, bars, posts }, body, fine) {
  const { grille: segs } = fine;
  const rim = (t, k = 1) => { // an oval, wider at its top by `flare`
    const r = (abs(cos(t)) ** n + abs(sin(t)) ** n) ** (-1 / n) * k;
    return body.face(y + sin(t) * r * tall, cos(t) * r * broad * (1 + flare * sin(t)));
  };
  const round = spread((t) => rim(t).p, segs, 0, 2 * PI).slice(0, -1);
  s.sheet(3, segs, fine.far ? "steel" : "dark", (i, j) => { // from afar, bars and dark in one
    const { p, n: out } = rim(round[j], 1 - i / 2);
    return [add(p, out, 0.011), out, 0.45];
  }, true);
  const bar = (a, b, across, w, h) => s.sweep(steps(fine.bar).map((t) => {
    const { p, n: out } = body.face(mix(a[0], b[0], t), mix(a[1], b[1], t));
    return { p: add(p, out, 0.011), out, across };
  }), BEAD(w, h), "chrome");
  const reach = (k) => (1 - min(1, abs(k)) ** n) ** (1 / n);
  for (let i = 1; i < (fine.far ? 0 : bars); i++) {
    const k = (i / bars) * 2 - 1, w = broad * reach(k) * (1 + flare * k), at = y + k * tall;
    bar([at, -w], [at, w], Y, 0.0045, 0.012);
  }
  for (let i = 1; i < (fine.far ? 0 : posts); i++) {
    const k = (i / posts) * 2 - 1, h = tall * reach(k);
    bar([y - h, k * broad], [y + h, k * broad], Z, 0.004, 0.016);
  }
  s.sweep(round.map((t) => {
    const { p, n: out } = rim(t, 1.03), way = unit(sub(rim(t + 0.02).p, rim(t - 0.02).p));
    return { p, out, across: unit(cross(out, way)) };
  }), BEAD(0.017, 0.022, 0.01), "chrome", { loop: true });
}

function buildEnds(s, d, body, fine) { // the bumpers and the number plates
  const { bumper } = d;
  [1, -1].forEach((way, end) => {
    const reach = bumper.reach[end], h = bumper.tall / 2, { half } = bumper;
    const path = (t) => { // round the corners of the car
      const [x, z] = loopAt({ x: reach - bumper.wrap, a: bumper.wrap, b: half, n: 4.4 }, t);
      return [way * x, bumper.y[end], z];
    };
    const frames = spread(path, fine.bumper, -1.52, 1.52).map((t) => {
      const p = path(t), out = unit(cross(Y, sub(path(t + 0.01), path(t - 0.01))));
      return { p, across: Y, out: out[0] * way < 0 ? out.map((c) => -c) : out };
    });
    const slim = { size: (t) => 0.4 + 0.6 * swell(t, 0.09) };
    if (fine.rich) {
      const blade = [[-h, -0.03], [-h * 0.9, -0.01], [0, 0.002], [h * 0.9, -0.01], [h, -0.03]];
      s.sweep(frames, [...blade, [0, -0.036]], "chrome", { closed: true, cap: true, ...slim });
    } else {
      const rear = fine.far ? [] : [[0, -0.036]];
      s.sweep(frames, [[-h, -0.03], [0, 0], [h, -0.03], ...rear], "chrome",
        { closed: !fine.far, ...slim });
    }
    if (fine.far) { return; }
    s.both(() => s.pad(add(path(Math.asin(bumper.posts / half)), [-way * 0.012, 0.012, 0]),
      [0.026, h * 1.9, 0.026], "chrome", fine.post, { soft: fine.rich ? 0.6 : 0.3 }));
    // the front plate hangs from the bumper, the other one is on the tail
    const y = way > 0 ? bumper.y[end] - h - 0.058 : d.plate;
    const x = way > 0 ? reach - 0.03 : body.face(y, 0, way).p[0] - 0.012;
    const card = (y0, y1, z0, z1, part, lift) => {
      const v = [[y0, z0], [y0, z1], [y1, z1], [y1, z0]].map(([a, c]) =>
        s.vert([x + way * lift, y + a, -way * c], [way, 0, 0], part, 0.95));
      s.face(v[0], v[1], v[2]);
      s.face(v[0], v[2], v[3]);
    };
    card(-0.055, 0.055, -0.217, 0.217, "chrome", 0);
    card(-0.048, 0.048, -0.21, 0.21, "trim", 0.003);
    if (!fine.rich) { // the marks as one sees them from afar: two lines, as light as the strokes
      for (const [a, b] of [[-0.18, -0.1], [-0.03, 0.18]]) {
        card(-0.011, 0.011, a, b, "plate", 0.006);
      }
      return;
    }
    [-0.165, -0.115, -0.02, 0.025, 0.07, 0.115, 0.165].forEach((z, i) => { // strokes, no letters
      card(-0.026, 0.026, z - 0.013, z - 0.006, "plate", 0.0045);
      card(i % 2 ? 0.019 : -0.026, i % 2 ? 0.026 : -0.019, z - 0.006, z + 0.012, "plate", 0.0045);
      if (i % 3) { card(-0.004, 0.026, z + 0.006, z + 0.013, "plate", 0.0045); }
    });
  });
}

// A door's moving hardware in car axes, on the right. Mirror z to work on the left.
export const OPEN = 1.36; // rad
const doors = new Map();
const beltAt = (d, body, x) => body.top(x, d.house.base.b * 0.985).p[1] - 0.012;
function gripOf(d, body, rear) {
  const { p, n } = body.side(rear + 0.13, beltAt(d, body, rear) - 0.115);
  return { p, n, handle: add(p, n, 0.026) };
}
export const doorOf = (design) => frontDoor(DESIGNS[design]);
function frontDoor(d, skin) {
  if (!doors.has(d)) {
    if (d.doors[0].hinge) {
      doors.set(d, { ...d.doors[0], seat: seatOf(d) });
      return doors.get(d);
    }
    const body = skin || bodyOf(d), { front, rear, foot } = d.doors[0];
    const { handle } = gripOf(d, body, rear);
    const hinge = add(body.side(front, 0.56).p, Z, -0.035);
    const pull = [mix(front, rear, 0.44), handle[1] - 0.06, d.house.base.b - 0.072];
    doors.set(d, { front, rear, foot, hinge, handle, pull, seat: seatOf(d, body) });
  }
  return doors.get(d);
}

// The hand follows the very same pivot as the panel, side -1 left, +1 right.
export function swing(door, side, angle, inside = false) {
  const [x, , z] = door.hinge, [a, y, b] = inside ? door.pull : door.handle;
  return [x + (a - x) * cos(angle) + (b - z) * sin(angle), y,
    side * (z + (b - z) * cos(angle) - (a - x) * sin(angle))];
}

function hinge({ hinge: [x, y, z] }, side = 1) { return [x, y, z * side, 4]; }
const firewall = seat => seat.x + seat.feet + 0.25;

// The jamb and a lined door, from the exact edges cut in the body. Drawn only when open.
function lineDoor(s, d, door, spots, a, b) {
  const { front, rear, foot, pull, seat } = door;
  const z = min(door.hinge[2] - 0.04, door.handle[2] - 0.095);
  const top = door.handle[1] + 0.067, low = foot + 0.034;
  const x0 = rear + 0.04, x1 = front - 0.04, across = (x1 - x0) / 2;
  const jamb = (j) => spots.slice(1).map(row => row[j].p);
  const sill = spots[1].slice(a, b + 1).map(o => o.p);
  const belt = spots.at(-1).slice(a, b + 1).map(o => o.p);
  const edge = (line, inward, n, part) => {
    s.sheet(2, line.length, part, (i, j) =>
      [i ? inward(line[j], j / (line.length - 1)) : line[j], n, i ? 0.56 : 0.85]);
  };
  s.both(() => {
    for (const [j, way] of [[a, -1], [b, 1]]) {
      const post = jamb(j);
      edge(post, ([x, y]) => [x + way * 0.055, y, z - 0.02], [-way, 0, 0], "trim");
      s.axle = hinge(door);
      edge(post, ([, y]) => [way < 0 ? x0 : x1, clamp(y, low, top), z], [way, 0, 0], "body");
      s.axle = [0, 0, 0, 0];
    }
    const wall = min(firewall(seat), d.arches[1].x - d.arches[1].r);
    const bend = [wall, d.cabin.floor, z - 0.02];
    edge([[front + 0.055, d.cabin.floor, bend[2]], bend, [wall, d.cabin.floor, WELL]],
      ([x, , w]) => [x, top, w], unit([-1, 0, -1]), "dark");
    edge(sill, ([x]) => [x, d.cabin.floor, z - 0.01], Y, "body");
    s.pad([(x0 + x1) / 2, foot - 0.013, door.hinge[2] - 0.044],
      [across, 0.01, 0.024], "steel", [8, 4]);
    s.axle = hinge(door);
    const latch = [rear + 0.018, pull[1] - 0.024, (door.hinge[2] + z) / 2];
    s.pad(latch, [0.013, 0.043, 0.024], "steel", [8, 4]);
    s.pad(add(latch, X, -0.013), [0.004, 0.014, 0.018], "rubber", [6, 4]);
    edge(sill, (_, t) => [mix(x0, x1, t), low, z], [0, -1, 0], "body");
    edge(belt, (_, t) => [mix(x0, x1, t), top, z], Y, "trim");
    s.sheet(2, 2, "seat", (i, j) =>
      [[i ? x1 : x0, j ? top : low, z], [0, 0, -1], j ? 0.85 : 0.55]);
    const [x, y] = pull; // the pull, armrest and kick plate
    s.pad([x - 0.065, y - 0.09, z - 0.024], [0.19, 0.035, 0.039], "seat", [10, 6]);
    s.tube([[-0.11, z], [-0.085, pull[2]], [0.085, pull[2]], [0.11, z]]
      .map(([dx, at]) => [x + dx, y, at]), 0.011, "chrome");
    s.pad([x0 + across, low + 0.062, z], [across, 0.063, 0.015], "trim", [8, 4]);
    for (const h of [low + 0.13, top - 0.036]) {
      s.tube([[x0, h, z], [x1, h, z]], 0.005, "chrome", 4);
    }
    s.axle = [0, 0, 0, 0];
  });
}

// Snap two samples of a strip to the joints so the chrome leaves with the door.
function acrossDoor(s, door, ts, from, to, make) {
  const near = value => ts.reduce((n, v, i) => abs(v - value) < abs(ts[n] - value) ? i : n, 0);
  const a = near(from), b = near(to);
  const cuts = ts.slice();
  cuts[a] = from;
  cuts[b] = to;
  make(cuts.slice(0, a + 1));
  make(cuts.slice(b));
  s.axle = hinge(door);
  make(cuts.slice(a, b + 1));
  s.axle = [0, 0, 0, 0];
}

function buildPanels(s, d, body, fine, door) { // the trim, seams, handles and mirrors
  const strip = ({ y, from, to, w }) => {
    const at = curve(y), sample = (x) => {
      const { p, n: out } = body.side(x, at(x));
      return { p: add(p, out, 0.004), out, across: Y };
    };
    const bead = BEAD(w, w * 0.8, 0.006);
    const make = list => {
      const at = t => (mix(list[0], list.at(-1), t) - from) / (to - from);
      s.sweep(list.map(sample), fine.far ? [bead[0], bead[2]] : bead, "chrome",
        { size: t => 0.35 + 0.65 * swell(at(t), 0.07) });
    };
    const ts = steps(fine.trim, from, to);
    if (door && at(door.rear) > door.foot) {
      acrossDoor(s, door, ts, door.rear, door.front, make);
    } else { make(ts); }
  };
  const seam = (points, on) => { // laid on the body, halved until it no longer turns away below
    const laid = (a, b, deep) => {
      const p = on(...a);
      if (!deep || dot(p.n, on(...b).n) > 0.985) { return [p]; }
      const m = between(a, b, 0.5);
      return [...laid(a, m, deep - 1), ...laid(m, b, deep - 1)];
    };
    const last = points.length - 1;
    const spots = points.flatMap((q, i) =>
      (i < last ? laid(q, points[i + 1], fine.seam) : [on(...q)]));
    s.sweep(spots.map(({ p, n: out }, i) => {
      const next = spots[min(spots.length - 1, i + 1)], way = sub(next.p, spots[max(0, i - 1)].p);
      return { p: add(p, out, 0.006), out, across: unit(cross(out, unit(way))) };
    }), [[-fine.line, 0], [fine.line, 0]], "trim", { shade: 0.4 });
  };
  const bend = (list) => { // a path with round corners, its long stretches in short pieces
    const out = [list[0]];
    for (let i = 1; i + 1 < list.length; i++) {
      const b = list[i], [p, q] = [list[i - 1], list[i + 1]].map((e) =>
        between(b, e, min(0.45, 0.07 / hypot(e[0] - b[0], e[1] - b[1]))));
      steps(fine.corner).forEach((t) => out.push(between(between(p, b, t), between(b, q, t), t)));
    }
    out.push(list[list.length - 1]);
    return out.flatMap((p, i) => {
      const q = out[i + 1];
      if (!q) { return [p]; }
      const n = max(1, round(hypot(q[0] - p[0], q[1] - p[1]) / fine.piece));
      return steps(n).slice(0, -1).map((t) => between(p, q, t));
    });
  };
  const beside = ([x, y]) => { // a door ends before a wheel's arch and goes round it
    for (const arch of d.arches) {
      const low = body.point(0, body.along(x))[1], dx = x - arch.x, dy = max(0, y - low);
      const [a, b] = [arch.r, arch.top - low].map((r) => r + 0.04);
      const k = (abs(dx / a) ** ARCH + (dy / b) ** ARCH) ** (1 / ARCH);
      const out = (1 + k ** 9) ** (1 / 9) / k; // to 1, softly, for what is well clear of it
      if (k < 1.8) { return [arch.x + dx * out, low + dy * out]; }
    }
    return [x, y];
  };
  s.both(() => {
    d.trims.forEach(strip);
    if (fine.far) { return; }
    d.doors.forEach(({ front, rear, foot, lean = 0, next = false }, i) => {
      if (!i) { s.axle = hinge(door); }
      const top = (x) => beltAt(d, body, x);
      const start = next ? [] : [[front, top(front)]]; // `next`: the seam of the one before it
      const path = bend([...start, [front + lean, foot], [rear, foot], [rear, top(rear)]]);
      seam(path.map(beside), body.side);
      const { p, n } = gripOf(d, body, rear); // the handle and its button
      s.tube([-0.075, -0.06, 0.05, 0.062].map((x, i) =>
        add(add(p, X, x), n, i % 3 ? 0.026 : 0.004)), 0.0075, "chrome", fine.tube);
      s.lathe(add(p, X, -0.085), n, [[0.013, 0], [0.012, 0.012], [0, 0.015]], fine.tube, "chrome");
      s.axle = [0, 0, 0, 0];
    });
    d.lids.forEach((path) => seam(bend(path), body.top));
    const m = d.mirror, belt = body.top(m.x, d.house.base.b).p[1];
    if (m.on === "door") { s.axle = hinge(door); }
    const { p, n } = m.on === "door" ? body.side(m.x, belt - 0.03) : body.top(m.x, m.z);
    const head = [m.x + m.lean, p[1] + m.up, m.at], arm = sub(head, p);
    s.lathe(p, n, [[0.017, 0], [0.013, 0.007], [0.005, 0.009]], fine.mirror / 2, "chrome");
    s.tube([add(p, n, -0.01), add(p, [m.lean * 0.4, arm[1] * 0.55, arm[2] * 0.45]),
      add(head, [0.012, -0.012, -0.01])], 0.0065, "chrome", fine.tube);
    s.lathe(head, unit([-1, 0.03, -0.12]),
      [[0, -0.05], [0.032, -0.043], [0.053, -0.018], [0.054, 0.004], [0, 0.005]], fine.mirror,
      "chrome");
    s.axle = [0, 0, 0, 0];
  });
}

// How wide the cabin is at (x, y), half of it: where its sides stand and, over them, lean in.
const topOf = ({ house: { base } }, body, x) => body.top(x, halfAt(base, x) - 0.045).p[1];
function halfRoom(d, body, x, y) {
  const { base, cant } = d.house, edge = topOf(d, body, x);
  return mix(halfAt(base, x), halfAt(cant, x), clamp((y - edge) / (cant.y - edge))) - 0.045;
}

// The steering wheel: its axis points at the driver. rad it turns at the front wheels' full lock.
const DIAL = { axis: unit([-0.86, 0.5, 0]), r: 0.195, turn: 0.95 };
DIAL.up = unit(cross(DIAL.axis, Z));

// A painted pane knows where the driver's head is behind it.
function driverHead({ x, z, hip, lean }) {
  return [x + 0.03 - 0.605 * sin(lean), hip + 0.14 + 0.605 * cos(lean), z, 0];
}

/* Where the driver sits, the same way in every design: the head at the height of the windows, the
   back as upright as that allows, an arm's length behind the steering wheel, the feet on the floor
   before it. → {x, z: the hips over the ground, and for one who sits there (real-seat.js), in the
   driver's own frame, y up from the ground, z ahead of the hips: hip, lean, crown (of the head),
   floor, feet, wheel}. The numbers are a tall man's: 0.605 m from the hips to the neck, 0.285 on to
   the hair, 0.52 to the shoulders, 0.53 of arm. */
function seatOf(d, body) {
  const { floor: low, dash } = d.cabin, hub = [dash.x - 0.2, dash.y - 0.015];
  const about = hub[0] - 0.36, half = 0.235; // of the seat; an elbow needs a little more
  const z = d.cabin.z ?? -(halfRoom(d, body, about - 0.27, dash.y + 0.1) - 0.29);
  const crown = d.house.cant.y - 0.05, neck = crown - 0.285, upright = 0.31;
  const hip = max(low + 0.16, neck - 0.605 * cos(upright)), lean = Math.acos((neck - hip) / 0.605);
  const x = hub[0] - 0.535 + 0.52 * sin(lean + 0.04), { axis, up, r, turn } = DIAL;
  const own = ([ax, ay]) => [0, ay, ax]; // from the car's frame into the driver's
  return { x, z, hip, lean, crown, floor: low, feet: 0.64, half: min(half, -z - 0.01),
    wheel: { at: [hub[1], hub[0] - x], axis: own(axis), up: own(up), r, turn } };
}

function buildCabin(s, d, body, fine, lining) {
  const { floor: low, rear, dash } = d.cabin, { base, cant } = d.house, seat = seatOf(d, body);
  const wide = base.b - 0.05, shelf = rear.x - 0.24;
  const room = (x) => halfAt(base, x) - 0.045; // half the cabin's width there
  const top = (x) => topOf(d, body, x);
  const aft = d.arches[0].x + d.arches[0].r, fore = d.arches[1].x - d.arches[1].r;
  const wall = firewall(seat); // before the feet, under the bonnet
  const plan = [[base.x - base.a, WELL], [aft, WELL], [aft, wide + 0.08], [fore, wide + 0.08],
    [max(fore, wall), WELL]];
  s.sheet(5, 2, "dark", (i, j) => [[plan[i][0], low, (j ? 1 : -1) * plan[i][1]], Y, 0.4]);
  for (const [x, z, way] of [[wall, WELL, -1], [shelf, room(shelf), 1]]) { // before and behind
    s.sheet(2, 2, "dark", (i, j) =>
      [[x, i ? body.top(x, z).p[1] - 0.02 : low, (j ? 1 : -1) * z], [way, 0, 0], 0.4]);
  }
  s.pad([dash.x + 0.08, dash.y - 0.07, 0], [0.13, 0.08, room(dash.x + 0.1)], dash.part ?? "trim",
    fine.pad, { soft: 0.4, shade: 0.7 });
  for (const [part, a, b, shade] of [["dark", dash.x + 0.08, base.x + base.a - 0.015, 0.6],
    ["cloth", shelf + 0.06, base.x - base.a + 0.015, 0.7]]) { // under the two big windows
    s.sheet(2, 4, part, (i, j) => {
      const x = mix(a, b, j / 3);
      return [[x, top(x) - 0.004, (i ? 1 : -1) * room(x)], Y, shade];
    });
  }
  frontSeats(s, seat, fine, lining);
  // the rear seat lies between the wheel wells, its back above them
  const foot = max(rear.y, d.arches[0].top + 0.02), rest = (rear.y + 0.49 - foot) / 2;
  s.pad([rear.x + 0.05, rear.y, 0], [0.25, 0.09, WELL - 0.01], "seat", fine.pad,
    { shade: 0.5, soft: 0.25 });
  const across = halfRoom(d, body, shelf, rear.y + 0.49) - 0.02;
  s.pad([rear.x - 0.17, foot + rest, 0], [0.07, rest, across], "seat",
    fine.pad, { shade: 0.75, soft: 0.25, lean: 0.24 });
  if (fine.rich) {
    s.pad([cant.x + cant.a - 0.1, cant.y - 0.1, 0], [0.012, 0.03, 0.1], "trim", // the inside mirror
      fine.post, { soft: 0.6 });
  }
}

function frontSeats(s, seat, fine, lining, flat = false) {
  const { hip, lean, half, floor: low } = seat, thick = min(0.17, hip - 0.115 - low) / 2;
  if (lining) { // the cushion hinges and the bases under the front seats
    lining.both(() => {
      const pin = [seat.x - 0.19, hip - 0.094, half - seat.z];
      lining.pad([pin[0], (low + pin[1]) / 2, -seat.z],
        [0.105, (pin[1] - low) / 2 + 0.017, half], "seat", [8, 4], { shade: 0.55 });
      lining.lathe(pin, Z, [[0.036, -0.04], [0.033, 0], [0, 0.003]], 8, "steel");
    });
  }
  s.both(() => { // the front seats: a cushion that gives a little, and a back
    s.pad([seat.x + 0.08, hip - 0.115 - thick, -seat.z], [0.25, thick, half], "seat", fine.pad,
      { shade: 0.6, lean: 0.12 });
    const [out, along] = [-0.235, 0.27]; // from the hips, across the back and up it
    s.pad([seat.x + out * cos(lean) - along * sin(lean),
      hip + out * sin(lean) + along * cos(lean), -seat.z], [0.06, 0.3, half], "seat", fine.pad,
    { shade: 0.85, soft: 0.6, lean });
  });
  // the steering wheel
  const { axis, up, r: R } = DIAL, hub = [seat.x + seat.wheel.at[1], seat.wheel.at[0], seat.z];
  s.axle = [...hub, 3];
  if (flat) {
    const ring = steps(fine.dial, -PI, PI).map(a =>
      add(add(hub, up, max(-0.82, cos(a)) * R), Z, sin(a) * R));
    s.tube(ring, 0.016, "wheel", fine.rich ? 5 : 3);
  } else {
    s.lathe(hub, axis, steps(fine.rich ? 4 : 3).map((t) =>
      [R + 0.0105 * cos(t * 2 * PI), 0.0105 * sin(t * 2 * PI)]), fine.dial, "wheel", 0.9);
  }
  if (!fine.rich) { s.axle = [0, 0, 0, 0]; return; }
  s.lathe(hub, axis, [[0.045, -0.02], [0.042, 0], [0, 0.008]], 16, "chrome");
  for (const a of [0, PI * 0.72, PI * 1.28]) {
    const end = flat && !a ? 0.82 * R : R;
    s.tube([add(hub, axis, -0.008), add(add(hub, up, -cos(a) * end), Z, sin(a) * end)],
      flat ? 0.013 : 0.0065, "chrome", 5);
  }
  s.axle = [0, 0, 0, 0];
  // The short steering column angles up at the boss, leaving the knees room below.
  s.lathe(hub, unit([-1, 0.15, 0]), [[0.024, -0.21], [0.021, -0.016]], 8, "steel");
}

/* The designs ---- */

// Curves are [x, value] knots in metres. arches: middle, half width and top. tyre: radius, half
// width, middle. house: the cabin's edge (base) and the roof's (cant) as rounded oblongs, its
// windows by the angle round the cabin. y, z: where a thing sits on the nose, the tail or the side.
const { long: L, wide: B } = CAR;
export const DESIGNS = Object.freeze({
  saloon: {
    wide: [[-2.05, 0.7], [-1.6, 0.77], [-1, 0.802], [0, 0.812], [1, 0.808], [1.6, 0.785],
      [2.05, 0.72]],
    sill: [[-2.05, 0.35], [-1.75, 0.28], [-1.2, 0.205], [1.3, 0.205], [1.75, 0.285], [2.05, 0.36]],
    waist: [[-2, 0.6], [0, 0.55], [2, 0.6]],
    wing: [[-2.05, 0.8], [-1.75, 0.845], [-1.3, 0.87], [-0.7, 0.855], [0.1, 0.845], [0.9, 0.87],
      [1.4, 0.875], [1.75, 0.85], [2.05, 0.81]],
    centre: [[-2.05, 0.85], [-1.7, 0.905], [-1.25, 0.925], [0, 0.925], [0.85, 0.93], [1.3, 0.915],
      [1.7, 0.87], [2.05, 0.79]],
    dip: [[-1.9, 0], [-1.4, 0], [0.9, 0.006], [1.5, 0.022], [2, 0.02]],
    nose: { x: L - 0.135, y: 0.55, r: 0.3, sweep: -0.03, lean: -0.03 },
    tail: { x: 0.115 - L, y: 0.56, r: 0.3, sweep: 0.05, lean: 0.12 },
    arches: [{ x: -1.27, r: 0.365, top: 0.605 }, { x: 1.31, r: 0.37, top: 0.66 }],
    tyre: { r: 0.316, half: 0.08, z: 0.672, white: true },
    house: {
      base: { x: -0.225, a: 1.12, b: 0.69, n: 3.2 },
      cant: { x: -0.34, a: 0.78, b: 0.572, n: 3.3, y: 1.325, rise: -0.008 },
      crown: { x: -0.36, y: 1.402 }, bulge: 0.022, eaves: 1.9,
      screen: { to: 0.57, post: 0.032, round: 0.1 },
      front: { from: 0.57, to: 1.6, before: 0.03, after: 0.022, round: 0.06 },
      rear: { from: 1.6, to: 2.5, before: 0.022, after: 0.045, round: 0.08 },
      back: { from: 2.64, post: 0.04, round: 0.13 },
    },
    lamps: { head: { y: 0.685, z: 0.592, r: 0.093, out: 0.02 }, turn: { y: 0.52, z: 0.61 },
      tail: { y: 0.66, z: 0.585, tall: 0.085, broad: 0.043 } },
    grille: { y: 0.6, tall: 0.12, broad: 0.35, n: 2.7, bars: 9, posts: 0, flare: 0.1 },
    bumper: { reach: [L - 0.022, L - 0.022], y: [0.405, 0.415], wrap: 0.52, half: 0.815, tall: 0.09,
      posts: 0.33 },
    plate: 0.6,
    trims: [{ y: [[-1.95, 0.672], [-1.3, 0.68], [0, 0.67], [1.3, 0.68], [1.95, 0.672]], from: -1.8,
      to: 1.78, w: 0.009 }, { y: [[-1, 0.235], [1, 0.235]], from: -0.86, to: 0.9, w: 0.014 }],
    doors: [{ front: 0.66, rear: -0.22, foot: 0.275, lean: 0.03 },
      { front: -0.24, rear: -0.98, foot: 0.275, next: true }],
    lids: [[[0.96, 0], [0.96, 0.52], [1.3, 0.53], [1.86, 0.44]],
      [[-1.4, 0], [-1.4, 0.56], [-1.7, 0.55], [-1.97, 0.46]]],
    mirror: { on: "door", x: 0.6, at: B - 0.075, up: 0.1, lean: 0.03 },
    cabin: { floor: 0.225, rear: { x: -0.86, y: 0.5 },
      dash: { x: 0.55, y: 0.9 } },
  },
  coupe: {
    wide: [[-2, 0.63], [-1.6, 0.735], [-1.1, 0.79], [-0.3, 0.775], [0.6, 0.77], [1.2, 0.785],
      [1.65, 0.755], [2.02, 0.64]],
    sill: [[-2, 0.36], [-1.7, 0.27], [-1.15, 0.195], [1.25, 0.195], [1.7, 0.25], [2.02, 0.34]],
    waist: [[-2, 0.58], [-1.1, 0.55], [0, 0.5], [1.2, 0.52], [2, 0.53]],
    wing: [[-2, 0.72], [-1.65, 0.81], [-1.15, 0.875], [-0.5, 0.815], [0.2, 0.79], [0.9, 0.82],
      [1.35, 0.835], [1.7, 0.81], [2.02, 0.745]],
    centre: [[-2, 0.7], [-1.6, 0.83], [-1.1, 0.9], [-0.3, 0.88], [0.4, 0.875], [1, 0.86],
      [1.5, 0.81], [1.8, 0.755], [2.02, 0.69]],
    dip: [[-1.8, 0], [-1.2, 0.006], [0.5, 0.008], [1.2, 0.028], [1.9, 0.03]],
    nose: { x: L - 0.15, y: 0.49, r: 0.34, sweep: -0.05, lean: -0.07 },
    tail: { x: 0.18 - L, y: 0.57, r: 0.4, sweep: 0.05, lean: 0.16 },
    arches: [{ x: -1.19, r: 0.362, top: 0.635 }, { x: 1.24, r: 0.365, top: 0.65 }],
    tyre: { r: 0.31, half: 0.078, z: 0.655, white: true }, wire: true,
    house: {
      base: { x: -0.54, a: 0.99, b: 0.625, n: 2.7 },
      cant: { x: -0.47, a: 0.6, b: 0.505, n: 2.8, y: 1.185, rise: 0.015 },
      crown: { x: -0.4, y: 1.258 }, bulge: 0.022, eaves: 1.88,
      screen: { to: 0.62, post: 0.03, round: 0.09 },
      front: { from: 0.62, to: 1.78, before: 0.028, after: 0.02, round: 0.06 },
      rear: { from: 1.78, to: 2.42, before: 0.02, after: 0.04, round: 0.07 },
      back: { from: 2.58, post: 0.04, round: 0.12 },
    },
    lamps: { head: { y: 0.63, z: 0.535, r: 0.089, out: 0.024 }, turn: { y: 0.46, z: 0.545 },
      tail: { y: 0.64, z: 0.5, tall: 0.05, broad: 0.05 } },
    grille: { y: 0.475, tall: 0.09, broad: 0.32, n: 2.2, bars: 6, posts: 12 },
    bumper: { reach: [L - 0.05, L - 0.06], y: [0.37, 0.42], wrap: 0.5, half: 0.745, tall: 0.07,
      posts: 0.4 },
    plate: 0.56,
    trims: [{ y: [[-1, 0.225], [1, 0.225]], from: -0.77, to: 0.82, w: 0.012 }],
    doors: [{ front: 0.4, rear: -0.52, foot: 0.27, lean: 0.05 }],
    lids: [[[0.52, 0], [0.52, 0.42], [0.9, 0.46], [1.86, 0.36]],
      [[-1.6, 0], [-1.6, 0.42], [-1.72, 0.42], [-1.92, 0.34]]],
    mirror: { on: "wing", x: 0.82, z: 0.66, at: 0.7, up: 0.1, lean: 0.01 },
    cabin: { floor: 0.225, rear: { x: -0.98, y: 0.5 },
      dash: { x: 0.2, y: 0.86, part: "wheel" } },
  },
  town: {
    wide: [[-1.62, 0.55], [-1.25, 0.635], [-0.8, 0.675], [0, 0.69], [0.8, 0.68], [1.25, 0.64],
      [1.62, 0.55]],
    sill: [[-1.62, 0.34], [-1.3, 0.255], [-0.95, 0.2], [0.95, 0.2], [1.3, 0.255], [1.62, 0.34]],
    waist: [[-1.6, 0.56], [0, 0.53], [1.6, 0.56]],
    wing: [[-1.62, 0.7], [-1.35, 0.81], [-0.9, 0.87], [-0.3, 0.855], [0.4, 0.84], [0.95, 0.845],
      [1.3, 0.81], [1.62, 0.76]],
    centre: [[-1.62, 0.76], [-1.35, 0.885], [-0.95, 0.94], [0, 0.94], [0.65, 0.93], [1, 0.9],
      [1.35, 0.835], [1.62, 0.76]],
    dip: [[-1.4, 0], [-1, 0.01], [0.7, 0.01], [1.1, 0.035], [1.5, 0.02]],
    nose: { x: 1.61, y: 0.53, r: 0.32, sweep: -0.02, lean: -0.05 },
    tail: { x: -1.6, y: 0.56, r: 0.36, sweep: 0.07, lean: 0.12 },
    arches: [{ x: -0.98, r: 0.315, top: 0.545 }, { x: 1.02, r: 0.32, top: 0.57 }],
    tyre: { r: 0.268, half: 0.066, z: 0.562 },
    house: {
      base: { x: -0.21, a: 0.94, b: 0.565, n: 2.9 },
      cant: { x: -0.24, a: 0.66, b: 0.47, n: 3, y: 1.31, rise: -0.012 },
      crown: { x: -0.24, y: 1.393 }, bulge: 0.025, eaves: 1.9,
      screen: { to: 0.6, post: 0.03, round: 0.11 },
      front: { from: 0.6, to: 1.72, before: 0.028, after: 0.02, round: 0.09 },
      rear: { from: 1.72, to: 2.48, before: 0.02, after: 0.035, round: 0.1 },
      back: { from: 2.64, post: 0.035, round: 0.13 },
    },
    lamps: { head: { y: 0.645, z: 0.468, r: 0.083, out: 0.02 }, turn: { y: 0.5, z: 0.49 },
      tail: { y: 0.6, z: 0.47, tall: 0.05, broad: 0.032 } },
    grille: { y: 0.505, tall: 0.036, broad: 0.25, n: 2.2, bars: 3, posts: 0 },
    bumper: { reach: [1.73, 1.73], y: [0.37, 0.39], wrap: 0.42, half: 0.655, tall: 0.075,
      posts: 0.27 },
    plate: 0.575,
    trims: [{ y: [[-1.4, 0.69], [0, 0.7], [1.4, 0.67]], from: -1.4, to: 1.36, w: 0.008 },
      { y: [[-1, 0.225], [1, 0.225]], from: -0.6, to: 0.63, w: 0.011 }],
    doors: [{ front: 0.56, rear: -0.36, foot: 0.265, lean: 0.03 }],
    lids: [[[0.76, 0], [0.76, 0.4], [1, 0.42], [1.42, 0.34]],
      [[-1.22, 0], [-1.22, 0.4], [-1.32, 0.4], [-1.48, 0.34]]],
    mirror: { on: "door", x: 0.46, at: 0.76, up: 0.11, lean: 0.03 },
    cabin: { floor: 0.225, rear: { x: -0.74, y: 0.53 },
      dash: { x: 0.42, y: 0.91, part: "body" } },
  },
  hyper,
});

// How finely each level is cut: columns over an arch, the cabin, the ends and the length, `room` m
// between them, rows of the lower and the upper body and the roof; steps round the cabin's foot, a
// tyre, its hub and vents, a lamp, its pod, the others, the grille, a bar, a bumper and its posts;
// along a trim, a seam (`corner`, `piece` m, `seam` halvings, `line` m half its width), round a
// tube, a cushion, the steering wheel, a mirror; and the points round a window `w` m wide.
const pane = (reach, bends, gap) => (w) => {
  const e = min(0.3, reach / w), corner = bends.map((k) => k * e);
  return [...corner, ...steps(max(1, round(w / gap)), e, 1 - e),
    ...corner.map((k) => 1 - k).reverse()];
};
const LEVELS = [
  { rich: true, arch: 18, cabin: 22, ends: 9, along: 16, room: 0.22, lower: 5, upper: 5, roof: 5,
    foot: 36, wheel: 36, hub: 26, vent: 6, spokes: 40, lamp: 24, pod: [22, 4], turn: 12, tail: 14,
    grille: 32, bar: 3, bumper: 22, post: [8, 5], trim: 15, corner: 4, piece: 0.1, seam: 2,
    line: 0.0028, tube: 5, pad: [10, 7], dial: 22, mirror: 14,
    updown: [0, 0.09, 0.19, 0.32, 0.68, 0.81, 0.91, 1], across: pane(0.1, [0, 0.35, 0.7], 0.24) },
  { arch: 8, cabin: 11, ends: 5, along: 9, room: 0.42, lower: 4, upper: 3, roof: 3,
    foot: 24, wheel: 18, hub: 12, vent: 4, spokes: 20, lamp: 14, pod: [12, 3], turn: 6, tail: 8,
    grille: 16, bar: 2, bumper: 12, post: [6, 4], trim: 14, corner: 2, piece: 0.2, seam: 1,
    line: 0.004, tube: 3, pad: [8, 5], dial: 10, mirror: 8,
    updown: [0, 0.16, 0.5, 0.84, 1], across: pane(0.09, [0, 0.6], 0.6) },
  { far: true, arch: 3, cabin: 5, ends: 2, along: 3, room: 1.2, lower: 2, upper: 1, roof: 1,
    hub: 8, lamp: 6, pod: [6, 1], tail: 4, grille: 6, bumper: 5, trim: 3,
    updown: [0, 1], across: () => [0, 1] },
];

export function buildCar(d, level, lining = null) {
  const fine = LEVELS[level];
  const s = new Shape(), glass = fine.far ? null : new Shape(); // one sees through it but from afar
  if (d === hyper) {
    buildHyper(s, glass, d, fine, frontDoor(d), lining,
      { curve, steps, unit, add, sub, cross, between, lineDoor, frontSeats, driverHead });
    return { ...s.arrays(), glass: glass && glass.arrays() };
  }
  const body = bodyOf(d), house = houseOf(d, body);
  const door = glass && frontDoor(d, body);
  buildBody(s, d, body, fine, door, lining);
  buildHouse(s, glass, d, body, house, fine, door, lining);
  buildWheels(s, d, fine);
  buildLamps(s, d, body, fine);
  buildGrille(s, d.grille, body, fine);
  buildEnds(s, d, body, fine);
  buildPanels(s, d, body, fine, door);
  if (glass) { buildCabin(s, d, body, fine, lining); }
  return { ...s.arrays(), glass: glass && glass.arrays() };
}

export function carKit() {
  return Object.fromEntries(Object.entries(DESIGNS).map(([name, d]) => {
    const body = d === hyper ? null : bodyOf(d), lining = new Shape();
    return [name, {
      base: d.arches[1].x - d.arches[0].x, radius: d.tyre.r, reach: max(...d.bumper.reach),
      lamps: d.lights ?? lampsOf(d, body), seat: seatOf(d, body),
      levels: LEVELS.map((_, level) => buildCar(d, level, level ? null : lining)),
      lining: lining.arrays(),
    }];
  }));
}

/* Paint, glass and lamps ---- */

const PAINTS = [ // body, roof, wheels, seats
  [0x0c0d10, 0x0c0d10, 0x0c0d10, 0x47150f], [0x0f1728, 0x0f1728, 0x8d9296, 0x5e2118],
  [0x43090e, 0x43090e, 0x43090e, 0x7d5a3a], [0x5d6366, 0x2c3134, 0x5d6366, 0x47150f],
  [0xb5a988, 0x3f3026, 0xb5a988, 0x6f4326], [0x12291c, 0x12291c, 0x12291c, 0x7d5a3a],
  [0x8b9092, 0x8b9092, 0x8b9092, 0x6b1a14], [0x5a0b0e, 0x5a0b0e, 0x5a0b0e, 0x17130f],
  [0x17363d, 0x17363d, 0x17363d, 0x76533a], [0x486675, 0xbdb49d, 0xbdb49d, 0x74302a],
  [0x5b6e55, 0xbdb49d, 0x5b6e55, 0x6f4326], [0xbdb49d, 0xbdb49d, 0xbdb49d, 0x7a2019],
  [0x1265a3, 0x041331, 0x1b1c23, 0x402819], [0x08090b, 0x393c42, 0x171819, 0x682416],
  [0xe9edee, 0x061733, 0x17181a, 0x734729],
];
const WEARS = { // which of them each design comes in
  hyper: [12, 13, 14],
  saloon: [0, 3, 2, 4, 1, 5], coupe: [6, 7, 5, 11, 8, 0], town: [9, 11, 10, 7, 8, 3],
};
const NAMES = Object.keys(DESIGNS);
const FOLK = ADULTS.length, DYES = 4; // outfits per driver (real-seat.js)

// The same crown, roof edge and bonnet curves as the mesh, under the middle of a shoe.
const tops = new Map();
export function carTop(car, x, z, margin = 0) {
  const name = car.design;
  const d = DESIGNS[name];
  const { base, cant, crown } = d.house;
  const c = cos(car.yaw), s = sin(car.yaw), dx = x - car.x, dz = z - car.z;
  const a = dx * c - dz * s, b = abs(dx * s + dz * c);
  if (!tops.has(name)) { tops.set(name, { deck: curve(d.centre), width: curve(d.wide) }); }
  const { deck, width } = tops.get(name);
  if (a < d.tail.x - margin || a > d.nose.x + margin || b > width(a) + margin) {
    return -Infinity;
  }
  const r = (p) => (abs((a - p.x) / p.a) ** p.n + (b / p.b) ** p.n) ** (1 / p.n);
  const edge = r(cant), foot = r(base);
  const roof = mix(crown.y, cant.y, min(1, edge) ** 2.7);
  const h = edge <= 1 ? roof : foot >= 1 ? deck(a)
    : mix(deck(a), roof, (1 - foot) / (edge - foot));
  const pitch = car.pitch || 0;
  return (car.yBase ?? car.y ?? 0) + h * cos(pitch) + a * sin(pitch);
}

// Axle pitch and wheel-grounded origin height on a sloped street.
export function pitchCar(car, floor) {
  if (!floor) { return car; }
  const arches = DESIGNS[car.design]?.arches;
  const x0 = arches ? arches[0].x : -1.32, x1 = arches ? arches[1].x : 1.35;
  const c = cos(car.yaw), s = sin(car.yaw);
  const y0 = floor(car.x + x0 * c, car.z - x0 * s);
  const y1 = floor(car.x + x1 * c, car.z - x1 * s);
  if (Number.isFinite(y0) && Number.isFinite(y1) && abs(y1 - y0) < (x1 - x0) * 0.45) {
    const pitch = Math.atan2(y1 - y0, x1 - x0);
    car.pitch = pitch;
    car.yBase = 0.5 * (y0 + y1) - 0.5 * (x0 + x1) * sin(pitch);
  } else {
    car.pitch = 0;
    car.yBase = car.y ?? 0;
  }
  return car;
}

// design, paint and driver (one number for a figure and its clothes) of the car with this number,
// always the same for the same number; the next whole number is another design, and another figure
// at the wheel (steps of the golden ratio)
export function lookOf(seed, preferred) {
  const part = (x) => x - floor(x), kind = part(seed * 987.618034 + 0.3);
  const r = (k) => part(sin(seed * 127.1 + k * 311.7) * 43758.5453);
  const design = preferred ?? NAMES[kind < 0.38 ? 0 : kind < 0.64 ? 1 : kind < 0.975 ? 2 : 3];
  const paints = WEARS[design];
  const who = floor(part(seed * 0.618034 + 0.1) * FOLK) + FOLK * floor(r(4) * DYES);
  return { design, paint: paints[preferred ? 0 : floor(r(2) * paints.length)], turn: r(3) * 6.28, who };
}

// Per copy: aCar = its paint, plus as many paints again for each driver, one more than `who` (none:
// nobody drives), how much of it shows (below 0: the other half of the dots), the roll of its
// wheels and the lock of the front ones. aLit = brake lamps, headlamps, a turn in the reflections
// and a signed door angle. A driver's own copy has `who` for the paint.
const VERTEX = /* glsl */ `
  attribute vec4 part; attribute vec4 aCar; attribute vec4 aLit;
  flat varying vec3 vCar; flat varying vec3 vLit; varying vec3 vSpot;
  #ifdef QM_TOWN
    varying vec3 vTown; varying vec3 vTownN;
  #endif
  #ifdef QM_DRIVER
    attribute vec3 bend; attribute vec3 bow; varying vec2 vPicture;
  #else
    attribute vec4 hub; uniform vec3 qmEye; varying vec3 vFrom; varying vec3 vRay;
    flat varying float vWho;
  #endif
  #ifndef QM_DRIVER
  vec3 qmTurn(vec3 p) {
    if (hub.w < 0.5) { return p; }
    if (hub.w > 3.5) { // hinge on the side that opens
      if (aLit.w * hub.z > 0.0) {
        float c = cos(aLit.w), s = sin(aLit.w);
        p.xz = vec2(p.x * c + p.z * s, p.z * c - p.x * s);
      }
      return p;
    }
    if (hub.w > 2.5) { // the steering wheel
      const vec3 axis = vec3(${DIAL.axis.map((c) => c.toFixed(5)).join()});
      float a = aCar.w * ${(DIAL.turn / CAR.lock).toFixed(4)}, c = cos(a);
      return p * c + cross(axis, p) * sin(a) + axis * dot(axis, p) * (1.0 - c);
    }
    float c = cos(aCar.z), s = sin(aCar.z);
    p.xy = vec2(p.x * c + p.y * s, p.y * c - p.x * s);
    if (hub.w > 1.5) {
      c = cos(aCar.w); s = sin(aCar.w);
      p.xz = vec2(p.x * c + p.z * s, p.z * c - p.x * s);
    }
    return p;
  }
  #endif
`;
const PLACE = /* glsl */ `
  #ifdef QM_DRIVER // hands and arms go with the wheel
    float turned = aCar.w * ${(1 / CAR.lock).toFixed(4)};
    vec3 transformed = position + turned * (bend + turned * bow);
    vPicture = uv; vCar = vec3(part.x, aCar.xy);
  #else
    vec3 transformed = hub.xyz + qmTurn(position - hub.xyz);
    vWho = floor(aCar.x / ${PAINTS.length}.0) - 1.0;
    vCar = vec3(part.x, mod(aCar.x, ${PAINTS.length}.0), aCar.y);
    vFrom = transformed - hub.xyz; // what a painted pane needs to show who sits behind it
    vRay = transformed - transpose(mat3(instanceMatrix)) * (qmEye - instanceMatrix[3].xyz);
  #endif
  vLit = aLit.xyz; vSpot = vec3(position.z, part.y / 255.0, position.y);
  #ifdef QM_TOWN
    vTown = (instanceMatrix * vec4(transformed, 1.0)).xyz;
    vTownN = mat3(instanceMatrix) * objectNormal;
  #endif
`;
const FRAGMENT = /* glsl */ `
  uniform vec4 qmSurface[QM_PARTS]; uniform float qmMetal[QM_PARTS];
  uniform vec3 qmPaint[QM_PAINTS]; uniform vec2 qmStreet;
  #ifdef QM_DRIVER
    uniform sampler2D qmPeople; uniform vec3 qmDye[QM_FOLK]; varying vec2 vPicture;
  #else
    uniform vec3 qmAfar[QM_FOLK]; varying vec3 vFrom; varying vec3 vRay; flat varying float vWho;
    float qmBall(vec3 at, vec3 size) { // how much of an egg there one sees along the ray
      vec3 o = (vFrom - at) / size, d = vRay / size;
      return 1.0 - smoothstep(0.8, 1.15, length(o - d * min(0.0, dot(o, d) / dot(d, d))));
    }
  #endif
  flat varying vec3 vCar; flat varying vec3 vLit; varying vec3 vSpot;
  #ifdef QM_TOWN
    varying vec3 vTown; varying vec3 vTownN;
  #endif
  // what the paint mirrors: the scene's own sky over a line of houses and the road, lit as the car
  vec3 qmMirror(vec3 viewDir, vec3 normal, float rough, vec3 light) {
    vec3 sky = getIBLRadiance(viewDir, normal, rough);
    vec3 r = transformDirectionByInverseViewMatrix(reflect(-viewDir, normal), viewMatrix);
    float a = atan(r.z, r.x) + vLit.z, soft = 0.02 + rough;
    float roofs = 1.0 + 0.3 * sin(a * 3.0) + 0.22 * sin(a * 7.0 + 1.3) + 0.12 * sin(a * 17.0);
    roofs *= qmStreet.x;
    float house = 1.0 - smoothstep(roofs - soft, roofs + soft, r.y);
    float road = 1.0 - smoothstep(-soft, soft * 0.6, r.y);
    float bays = 0.8 + 0.2 * smoothstep(-0.25, 0.25, sin(a * 19.0));
    bays = mix(1.0, bays, 1.0 - smoothstep(0.05, 0.4, rough));
    vec3 seen = mix(vec3(0.5, 0.45, 0.39) * bays, vec3(0.2, 0.195, 0.19), road);
    return mix(sky, seen * light * RECIPROCAL_PI * qmStreet.y, max(house, road));
  }
`;
const DOTS = /* glsl */ `
  { // a car that changes to its simpler shape, or fades in or out, by a fixed pattern of dots
    float dots = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
    if (vCar.z >= 0.0 ? dots >= vCar.z : dots < -vCar.z) { discard; }
  }
`;
const IS = (part) => `qp == ${PARTS.indexOf(part)}`;
const COLOUR = /* glsl */ `
  int qp = int(vCar.x + 0.5); vec4 qs = qmSurface[qp]; float metal = qmMetal[qp];
  if (qp < ${OWN}) { qs.rgb = qmPaint[int(vCar.y + 0.5) * ${OWN} + qp]; }
  if (${IS("glass")}) { // what is behind it, as one sees it from afar: some street, some seat
    qs.rgb = mix(vec3(0.07), qmPaint[int(vCar.y + 0.5) * ${OWN} + ${PARTS.indexOf("seat")}], 0.25);
    if (vWho >= 0.0) { // and who drives: the shoulders and the head
      int who = int(vWho + 0.5) * 2;
      float body = qmBall(vec3(0.05, -0.42, 0.0), vec3(0.15, 0.27, 0.23));
      qs.rgb = mix(qs.rgb, qmAfar[who] * 0.6, body);
      qs.rgb = mix(qs.rgb, qmAfar[who + 1] * 0.6, qmBall(vec3(0.0), vec3(0.11, 0.14, 0.09)));
    }
  }
  if (!gl_FrontFacing) { // the inside of a panel: the roof's lining, else bare dark metal
    qs = vec4(${IS("roof")} ? vec3(0.2, 0.18, 0.15) : vec3(0.02), 0.9); metal = 0.0;
  }
  diffuseColor = vec4(qs.rgb, 1.0);
  if (vCar.y >= 12.0 && ${IS("plate")}) { diffuseColor.rgb *= 0.035; }
  if (${IS("mesh")}) {
    vec2 uv = vSpot.xz * 56.0;
    float weave = sin(uv.x * 3.14) * sin(uv.y * 3.14);
    diffuseColor.rgb *= 0.45 + 2.5 * (1.0 - smoothstep(0.05, 0.36, abs(weave)))
      * (1.0 - smoothstep(0.4, 1.0, length(fwidth(uv))));
  }
`;
// a driver: the picture of the figure, in its own fabrics
const PERSON = /* glsl */ `
  vec4 qs = texture2D(qmPeople, vPicture); float metal = 0.0; int who = int(vCar.y + 0.5) * 2;
  if (qs.a < 0.4) { discard; }
  diffuseColor = vec4(qmDyed(qs.rgb, vCar.x, qmDye[who], qmDye[who + 1]), 1.0);
  qs.a = 0.75;
`;
const FLUTES = /* glsl */ `
  if (${IS("lens")}) { // the ribs of a lamp's glass
    float near = 1.0 - smoothstep(0.2, 0.9, fwidth(vSpot.x * 420.0));
    vec3 across = mat3(viewMatrix) * vec3(0.0, 0.0, sin(vSpot.x * 420.0) * 0.16 * near);
    normal = normalize(normal + across);
  }
`;
const GLOW = /* glsl */ `
  if (vCar.y >= 12.0) {
    if (${IS("seat")}) { totalEmissiveRadiance += vec3(0.045, 0.018, 0.006) * vLit.y; }
    if (${IS("lens")}) { totalEmissiveRadiance += vec3(0.4, 0.56, 0.72); }
    if (${IS("tail")}) { totalEmissiveRadiance += vec3(0.22, 0.003, 0.001); }
  }
  if (${IS("lens")}) {
    float at = saturate(dot(normal, normalize(vViewPosition)));
    totalEmissiveRadiance += vec3(1.0, 0.8, 0.5) * vLit.y * (0.9 + 4.6 * at * at);
  }
  if (${IS("tail")}) {
    // its bulb shows in the middle; after dark, where the eye is wide open, less light is as bright
    float at = saturate(dot(normal, normalize(vViewPosition)));
    totalEmissiveRadiance += vec3(1.0, 0.01, 0.004) * (vLit.x * 0.75 + vLit.y * 0.2
      - vLit.x * vLit.y * 0.45) + vec3(1.0, 0.16, 0.05) * vLit.x * (1.6 - vLit.y) * pow(at, 14.0);
  }
`;
const SHADE = /* glsl */ ` // the sun on a thin edge stays a glint, not a row of glowing dots
  vec3 sunGlint = reflectedLight.directSpecular;
  reflectedLight.directSpecular /= 1.0 + max(sunGlint.r, max(sunGlint.g, sunGlint.b)) / 1.4;
  reflectedLight.indirectDiffuse *= vSpot.y;
  reflectedLight.indirectSpecular *= mix(0.3, 1.0, vSpot.y);
`;
const PANE = /* glsl */ ` // what the glass mirrors, and the dark it lays over what is behind it
  float edge = 0.04 + 0.96 * pow(1.0 - saturate(dot(geometryNormal, geometryViewDir)), 5.0);
  gl_FragColor = vec4(totalSpecular, mix(vCar.y >= 12.0 ? 0.79 : 0.36, 1.0, edge));
`;

// One material for a whole car, near or far (kind "car"), one for the panes one sees through near
// by ("pane") and one for the drivers ("driver", `code`: qmDyed).
// `sunlit`: {uniforms, code, lights} of a scene whose houses shade the street (real-town.js).
function carMaterial(uniforms, sunlit, kind = "car", code = "") {
  const pane = kind === "pane", driver = kind === "driver";
  const m = new THREE.MeshStandardMaterial({ side: pane ? THREE.FrontSide : THREE.DoubleSide,
    transparent: pane, depthWrite: !pane, premultipliedAlpha: pane });
  m.name = kind === "car" ? kind : "car-" + kind;
  m.onBeforeCompile = (sh) => {
    const defines = `#define QM_PARTS ${PARTS.length}\n#define QM_PAINTS ${PAINTS.length * OWN}\n`
      + `#define QM_FOLK ${FOLK * DYES * 2}\n` + (sunlit ? "#define QM_TOWN\n" : "")
      + (driver ? "#define QM_DRIVER\n" : "");
    Object.assign(sh.uniforms, uniforms, sunlit?.uniforms);
    const put = (code, list) => list.reduce((text, [name, own]) => text.replace(name, own), code);
    sh.vertexShader = defines + put(sh.vertexShader, [
      ["#include <common>", "#include <common>\n" + VERTEX],
      ["#include <beginnormal_vertex>",
        `vec3 objectNormal = ${driver ? "normal" : "qmTurn(normal)"};`],
      ["#include <begin_vertex>", PLACE]]);
    const mirror = THREE.ShaderChunk.lights_fragment_maps.replace(
      "getIBLRadiance( geometryViewDir, geometryNormal, material.roughness )",
      "qmMirror(geometryViewDir, geometryNormal, material.roughness, irradiance + iblIrradiance)");
    sh.fragmentShader = defines + put(sh.fragmentShader, [
      ["void main() {", (sunlit?.code || "") + code + FRAGMENT + "void main() {\n" + DOTS],
      ["#include <color_fragment>", driver ? PERSON : COLOUR],
      ["#include <roughnessmap_fragment>", "float roughnessFactor = qs.a;"],
      ["#include <metalnessmap_fragment>", "float metalnessFactor = metal;"],
      ...(driver ? [] : [["#include <normal_fragment_maps>", FLUTES],
        ["#include <emissivemap_fragment>", GLOW]]),
      ["#include <lights_fragment_begin>", sunlit ? sunlit.lights("vTown", "normalize(vTownN)")
        : "#include <lights_fragment_begin>"],
      ["#include <lights_fragment_maps>", mirror],
      ["#include <aomap_fragment>", SHADE],
      ...(pane ? [["#include <opaque_fragment>", PANE],
        ["#include <premultiplied_alpha_fragment>", ""]] : [])]);
  };
  m.customProgramCacheKey = () => `qm-${m.name}${sunlit ? "-town" : ""}`;
  return m;
}

// On the ground: a soft shade in the outline of the car, and the pool of light before its lamps.
// Both follow the ground at four places along each side, show through what rises less than `over` m
// above them (the ground between those places is not flat), and are drawn before any car is.
const GROUND = 1; // the order of drawing: the scene, what lies on the ground, the cars
function groundMaterial(light) {
  const over = light ? "0.3" : "0.09";
  const m = new THREE.MeshBasicMaterial({ color: light ? 0xffd9a0 : 0, depthWrite: false,
    blending: light ? THREE.AdditiveBlending : THREE.CustomBlending });
  m.name = light ? "car-beam" : "car-shade";
  const drawn = light ? /* glsl */ `
    vec2 q = vec2(vAt.x * 0.5 + 0.5, abs(vAt.y));
    // (at its rim q.x can pass 1 by a hair, and a power of less than nothing is no number: a black dot)
    float beam = smoothstep(0.0, 0.14, q.x) * pow(max(0.0, 1.0 - q.x), 1.6);
    beam *= 1.0 - smoothstep(0.12 + 0.5 * q.x, 0.3 + 0.7 * q.x, q.y);
    diffuseColor.a = beam * vShown * 0.5;` : /* glsl */ `
    vec2 q = abs(vAt) - vec2(0.74, 0.62);
    float d = length(max(q, 0.0) / vec2(0.26, 0.38)) + min(max(q.x, q.y), 0.0);
    diffuseColor.a = vShown * 0.86 * (1.0 - smoothstep(-0.2, 0.8, d));`;
  m.onBeforeCompile = (sh) => {
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", `#include <common>
        attribute float aShown; attribute vec4 aLeft; attribute vec4 aRight;
        varying vec2 vAt; varying float vShown;`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        vAt = uv * 2.0 - 1.0; vShown = aShown;
        vec4 at = max(vec4(0.0), 1.0 - abs(vec4(0.0, 1.0, 2.0, 3.0) - uv.x * 3.0));
        transformed.y += mix(dot(aRight, at), dot(aLeft, at), uv.y);`)
      .replace("#include <project_vertex>", `#include <project_vertex>
        float eye = dot(-mvPosition.xyz, viewMatrix[1].xyz) / length(modelMatrix[0].xyz);
        mvPosition.xyz *= 1.0 - min(0.5, ${over} / max(eye, 0.01)); // the same place on the screen
        gl_Position = projectionMatrix * mvPosition;`);
    sh.fragmentShader = sh.fragmentShader
      .replace("void main() {", "varying vec2 vAt; varying float vShown;\nvoid main() {")
      .replace("#include <opaque_fragment>", drawn + "\n#include <opaque_fragment>");
  };
  m.customProgramCacheKey = () => m.name;
  return m;
}

// The glow round a lamp that burns, for an eye the lamp looks at: aGlow = red or not, how strong,
// and the way the lamp looks (x, z).
function glowMaterial() {
  const m = new THREE.ShaderMaterial({ transparent: true, depthWrite: false,
    blending: THREE.AdditiveBlending,
    vertexShader: /* glsl */ `
      attribute vec4 aGlow; varying vec2 vAt; varying vec3 vGlow;
      void main() {
        vec4 at = modelViewMatrix * instanceMatrix * vec4(0.0, 0.0, 0.0, 1.0);
        vec3 way = normalize((modelViewMatrix * vec4(aGlow.z, 0.0, aGlow.w, 0.0)).xyz);
        float faced = smoothstep(0.05, 0.8, dot(way, normalize(-at.xyz)));
        float m = length(modelMatrix[0].xyz);
        vAt = position.xy;
        vGlow = mix(vec3(1.0, 0.72, 0.4), vec3(1.0, 0.03, 0.015), aGlow.x) * aGlow.y * faced;
        at.xyz *= max(0.5, 1.0 - 0.2 * m / length(at.xyz));
        at.xy += position.xy * m * mix(0.6, 0.42, aGlow.x);
        gl_Position = projectionMatrix * at;
      }`,
    fragmentShader: /* glsl */ `
      varying vec2 vAt; varying vec3 vGlow;
      void main() {
        float r = length(vAt), away = max(0.0, 1.0 - r); // round the lamp, not over it
        gl_FragColor = vec4(vGlow * away * away * away * smoothstep(0.0, 0.2, r), 1.0);
      }` });
  m.name = "car-glow";
  return m;
}

/* The cars of a scene ---- */

// At the horizon keep the painted outline, cabin and tyres of the same design.
function outline(d) {
  const s = new Shape(), body = bodyOf(d), house = houseOf(d, body);
  const width = curve(d.wide), sill = curve(d.sill), wing = curve(d.wing);
  const { x, a } = d.house.base;
  const ring = [0, 0.47, 1.06, 2.08, 2.67, PI];
  s.both(() => {
    const rim = ring.map(t => {
      const end = cos(t) > 0 ? d.nose.x : d.tail.x;
      const k = mix(x + a * cos(t), end, abs(cos(t)) ** 3);
      const z = width(k) * min(1, 2.1 * sin(t));
      return [[k, sill(k), z], [k, wing(k), z], house.point(t, 0)];
    });
    s.sheet(3, ring.length, "body", (i, j) => {
      const t = ring[j], n = unit([cos(t) ** 5, i === 2 ? 3 : i * 0.65, sin(t)]);
      return [rim[j][i], n, i ? 1 : 0.55];
    });
    for (const [part, heights] of [["glass", [0, 2]], ["roof", [2, CROWN]]]) {
      s.sheet(2, ring.length, part, (i, j) =>
        [house.point(ring[j], heights[i]), house.normal(ring[j], heights[i])]);
    }
    for (const { x } of d.arches) {
      const { r } = d.tyre;
      s.lathe([x, r, width(x)], Z, [[r, -0.12], [r, 0.01], [0, 0.02]], 6, "rubber", 0.6);
    }
  });
  return s.arrays();
}
const REACH = { high: [18, 56, 180], medium: [14, 42, 115], low: [10, 28, 66] };
const SLACK = 1.07; // how much farther than its reach a shape stays, once it is shown
const CHANGE = 0.6; // s a car takes from one shape to the next, dot by dot
const ROOM = [48, 256, 512, 1024]; // most copies of a design at each level
// half the length, half the width and how far ahead of the car's middle, m
const SHADE_AT = [CAR.long + 0.3, CAR.wide + 0.24, 0];
const BEAM_AT = [5.5, 3.2, CAR.long + 5.2];
const angle = (a) => Math.atan2(sin(a), cos(a));

/* createFleet({parent, camera, street}) → fleet. `parent`'s frame is metres; `street`: how high the
   houses stand round a car (the sine of the angle) and how light they are.
   add(at, look) → car: a car where `at` {x, z, yaw, y} is. `at` is read every frame, so whatever
     moves it drives the car: its wheels roll and turn and its brake lamps light from how it moved.
     look: {design, paint, turn, who} (lookOf), `driven`, `shown` 0..1 and `ground` (x, z) → m,
     where a street is not flat. All may be changed on the car; car.remove() takes it away.
     driven: who is at the wheel. false: nobody. true: one of the street's people, `who`. A rider
     {sit(frame, seat, turn)}: a figure of the caller's own, which is told every frame where it sits
     (real-seat.js createSitter). Somebody at the wheel is seen there, the car's lamps burn at
     night, and its brake lamps while it slows down or stands.
     guest: another figure told the same, who opens the door from outside.
     door: opening in radians, negative left, positive right, zero closed.
   build(kit, sunlit, drivers) → the group with carKit()'s meshes (sunlit: see carMaterial; drivers:
     the street's people, of real-seat.js).
   update(dt) once a frame before the scene is drawn: which cars are in view, and which shape each
     shows. night(0..1) burns the headlamps, quality(name) sets the distances (and `level` holds
     every car to one shape); stats(), dispose(). */
export function createFleet({ parent, camera, air, street = [0.3, 1] }) {
  const group = new THREE.Group(), cars = new Set(), seen = [];
  group.name = "cars";
  parent.add(group);
  const frustum = new THREE.Frustum(), view = new THREE.Matrix4(), eye = new THREE.Vector3();
  const behind = new THREE.Matrix4();
  const ball = new THREE.Sphere(undefined, hypot(CAR.long, CAR.wide) + 0.4);
  let sets = null, shades = null, beams = null, glows = null, reach = REACH.high, only = null;
  let materials = [], night = 0, tick = 0;

  function copies(name, geometry, material, room, own) {
    const mesh = new THREE.InstancedMesh(geometry, material, room);
    for (const [k, size] of Object.entries(own)) {
      const data = new THREE.InstancedBufferAttribute(new Float32Array(room * size), size);
      geometry.setAttribute(k, data.setUsage(THREE.DynamicDrawUsage));
    }
    mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    Object.assign(mesh, { name, count: 0, frustumCulled: false, matrixAutoUpdate: false });
    group.add(mesh);
    return mesh;
  }
  function geometryOf(level) {
    const g = new THREE.BufferGeometry();
    for (const [k, size] of [["position", 3], ["normal", 4], ["part", 4], ["hub", 4]]) {
      g.setAttribute(k, new THREE.BufferAttribute(level[k], size, k === "normal"));
    }
    g.setIndex(new THREE.BufferAttribute(level.index, 1));
    return g;
  }
  function build(kit, sunlit = null, drivers = null) {
    const colour = (c) => new THREE.Color(c), rows = Object.values(SURFACES);
    const uniforms = {
      qmSurface: { value: rows.map(([c, rough]) => {
        const { r, g, b } = colour(c ?? 0xffffff);
        return new THREE.Vector4(r, g, b, rough);
      }) },
      qmMetal: { value: rows.map((r) => r[2]) }, qmPaint: { value: PAINTS.flat().map(colour) },
      qmStreet: { value: new THREE.Vector2(...street) }, qmEye: { value: eye },
      qmAfar: { value: Array.from({ length: FOLK * DYES * 2 }, () => colour(0x3a3a3a)) },
    };
    const [solid, pane, shade, beam, glow] = materials = [carMaterial(uniforms, sunlit),
      carMaterial(uniforms, sunlit, "pane"), groundMaterial(false), groundMaterial(true),
      glowMaterial()];
    air?.(solid, "car");
    if (drivers) {
      uniforms.qmPeople = { value: drivers.map };
      uniforms.qmDye = { value: drivers.dyes };
      uniforms.qmAfar.value = drivers.afar;
      materials.push(carMaterial(uniforms, sunlit, "driver", drivers.code));
    }
    sets = Object.fromEntries(NAMES.map((name) => {
      const part = (arrays, end, i, material = solid, order = GROUND + 1) => {
        const mesh = copies(`cars-${name}-${end}`, geometryOf(arrays), material, ROOM[i],
          { aCar: 4, aLit: 4 });
        mesh.receiveShadow = true;
        mesh.renderOrder = order;
        return mesh;
      };
      // A rare shape keeps its last mesh to the horizon in one draw.
      const shapes = kit[name].levels.slice();
      if (DESIGNS[name] !== hyper) { shapes.push(outline(DESIGNS[name])); }
      const levels = shapes.map((level, i) => ({
        mesh: part(level, i, i), // the nearest panes last
        glass: level.glass && part(level.glass, "glass" + i, i, pane, 1 - i),
      }));
      return [name, { ...kit[name], levels, lining: part(kit[name].lining, "lining", 0) }];
    }));
    // A driver wears one small skin. Fit it only to cars in which it comes into view.
    for (const name of drivers ? NAMES : []) {
      const set = sets[name];
      set.prepare = drivers.prepare;
      set.driver = (i, level) => {
        const ready = set.levels[level].drivers?.[i];
        if (ready) { return ready; }
        const pair = drivers.bake(i, set.seat);
        if (!pair) { return null; }
        pair.forEach((geometry, k) => {
          const mesh = copies(`driver-${name}-${i}-${["near", "middle"][k]}`, geometry,
            materials.at(-1), ROOM[k], { aCar: 4, aLit: 4 });
          mesh.receiveShadow = true;
          mesh.renderOrder = GROUND + 1;
          (set.levels[k].drivers ??= [])[i] = mesh;
        });
        return set.levels[level].drivers[i];
      };
    }
    for (const car of cars) { prepareDriver(car); }
    const flat = (l, w, x) =>
      new THREE.PlaneGeometry(2 * l, 2 * w, 3, 1).rotateX(-PI / 2).translate(x, 0, 0);
    const own = { aShown: 1, aLeft: 4, aRight: 4 };
    shades = copies("cars-shade", flat(...SHADE_AT), shade, ROOM[3], own);
    beams = copies("cars-beam", flat(...BEAM_AT), beam, ROOM[0], own);
    glows = copies("cars-glow", new THREE.PlaneGeometry(2, 2), glow, ROOM[1], { aGlow: 4 });
    shades.renderOrder = beams.renderOrder = GROUND;
    glows.renderOrder = 2;
    return group;
  }
  function prepareDriver(car) {
    if (car.driven === true) { car.expect(); }
  }
  function add(at, look) {
    const car = { at, shown: 1, driven: false, turn: 0, door: 0, ...look,
      x: at.x, z: at.z, yaw: at.yaw,
      speed: 0, pace: 0, roll: 0, lock: 0, brake: 0, slows: false, elapsed: 0,
      far: 0, level: 3, was: 3, mix: 1, tick: -1,
      // The driver needs this frame's hands and eyes before culling the street.
      seatDriver(dt) {
        if (!sets) { return; }
        move(car, dt);
        seat(car);
        car.seated = true;
      },
      expect(who) { // their skin, before they take the wheel
        car.who = who ?? car.who;
        sets?.[car.design].prepare?.((car.who ?? 0) % FOLK);
      },
      remove() { cars.delete(car); } };
    cars.add(car);
    prepareDriver(car);
    return car;
  }
  // wheels and brake lamps, from how far the car has come since the last update
  function move(car, dt) {
    const { at } = car, dx = at.x - car.x, dz = at.z - car.z;
    if (dt <= 0 || (!dx && !dz && !car.speed && !car.driven && !car.brake)) { return; }
    const turned = angle(at.yaw - car.yaw);
    Object.assign(car, { x: at.x, z: at.z, yaw: at.yaw });
    // A dropped frame at speed can cover more than three metres.
    const travel = car.driven ? (DESIGNS[car.design].drive?.top ?? 0) * dt : 0;
    if (hypot(dx, dz) > max(3, travel + 0.01)) { // put somewhere else, not driven there
      car.speed = car.pace = 0;
      return;
    }
    const { base, radius } = sets[car.design], was = car.speed, soon = (k) => 1 - Math.exp(-k * dt);
    const way = dx * cos(at.yaw) - dz * sin(at.yaw);
    car.roll = (car.roll + way / radius) % (2 * PI);
    car.speed += (way / dt - was) * soon(12);
    if (!way && abs(car.speed) < 0.02) { car.speed = 0; }
    if (abs(way) > 1e-3) {
      car.lock += (clamp(Math.atan(base * turned / way), -CAR.lock, CAR.lock) - car.lock) * soon(9);
    }
    // `pace` is how fast it went of late: it rises with the speed at once and sinks after it. A car
    // slows down while it is well below that; the corrections of one that follows another, a hard
    // touch and a little throttle by turns, stay near it and light no lamp.
    car.pace = max(abs(car.speed), mix(car.pace, abs(car.speed), soon(2)));
    car.slows = car.pace - abs(car.speed) > (car.slows ? 0.3 : 0.8);
    const on = car.driven && (car.slows || abs(car.speed) < 0.2 || at.braking) ? 1 : 0;
    car.brake += (on - car.brake) * soon(18);
    if (car.brake < 0.004) { car.brake = 0; }
  }
  // Which shape a car shows for its distance. While it changes, `was` is the previous one and
  // `mix` how much of the new one. One that comes into view shows its shape at once.
  function shape(car, dt) {
    const near = reach.findIndex((m, i) => car.far < (i === car.level ? m * SLACK : m));
    const wanted = min(sets[car.design].levels.length - 1, only ?? (near < 0 ? 3 : near));
    if (car.tick !== tick - 1 || dt <= 0) { Object.assign(car, { level: wanted, mix: 1 }); }
    else if (car.mix < 1) { car.mix = min(1, car.mix + dt / CHANGE); }
    else if (wanted !== car.level) { car.was = car.level; car.level = wanted; car.mix = 0; }
    car.tick = tick;
  }
  function ensureStrip(car, name, [half, side, ahead]) {
    if (!car.ground) { return null; }
    const { at } = car, long = sets[car.design].reach / CAR.long;
    const strip = car[name] ??= { left: [], right: [] };
    if (strip.x !== at.x || strip.z !== at.z || strip.yaw !== at.yaw ||
        strip.y !== at.y || strip.long !== long || strip.floor !== car.ground) {
      const c = cos(at.yaw), s = sin(at.yaw);
      for (let k = 0; k < 4; k++) {
        const x = (ahead + half * (k * 2 / 3 - 1)) * long;
        const u = at.x + x * c, v = at.z - x * s;
        strip.left[k] = car.ground(u - side * s, v - side * c) - (at.y ?? 0);
        strip.right[k] = car.ground(u + side * s, v + side * c) - (at.y ?? 0);
      }
      strip.x = at.x; strip.z = at.z; strip.y = at.y; strip.yaw = at.yaw;
      strip.long = long; strip.floor = car.ground;
    }
    return strip;
  }
  function carPose(car) {
    const { at } = car;
    const pose = car.pose ??= { x: NaN, z: NaN, yaw: NaN, y: NaN, pitch: 0, base: 0, floor: null };
    if (pose.x !== at.x || pose.z !== at.z || pose.yaw !== at.yaw ||
        pose.y !== at.y || pose.floor !== car.ground) {
      pose.x = at.x; pose.z = at.z; pose.yaw = at.yaw; pose.y = at.y; pose.floor = car.ground;
      const strip = ensureStrip(car, "shade", SHADE_AT);
      if (strip) {
        const dx = (2 / 3) * SHADE_AT[0] * strip.long;
        const y0 = (at.y ?? 0) + 0.5 * (strip.left[1] + strip.right[1]);
        const y1 = (at.y ?? 0) + 0.5 * (strip.left[2] + strip.right[2]);
        if (Number.isFinite(y0) && Number.isFinite(y1) && abs(y1 - y0) < dx * 0.45) {
          pose.pitch = Math.atan2(y1 - y0, dx);
          pose.base = 0.5 * (y0 + y1);
          at.pitch = pose.pitch;
          at.yBase = pose.base;
          return pose;
        }
      }
      pose.pitch = at.pitch || 0;
      pose.base = at.yBase ?? at.y ?? 0;
    }
    return pose;
  }
  function place(mesh, car, lift = 0, long = 1) {
    const { at } = car;
    const m = mesh.instanceMatrix.array, i = mesh.count++, c = cos(at.yaw), s = sin(at.yaw);
    const k = i * 16;
    const u = at.motion;
    const pose = lift ? null : carPose(car);
    const base = pose ? pose.base : (at.y ?? 0);
    const slopePitch = pose ? pose.pitch : 0;
    if (at.impact && !lift) {
      const { speed, age } = at.impact;
      const pitch = slopePitch - 0.004 * speed * sin(22 * age) * Math.exp(-9 * age);
      view.makeRotationY(at.yaw).multiply(behind.makeRotationZ(pitch));
      view.setPosition(at.x, base + abs(pitch - slopePitch), at.z).toArray(m, k);
      return i;
    }
    if (u && !lift) {
      const rock = min(0.32, (abs(u.spin) + 0.4) * 0.075) * sin(u.age * 11)
        * Math.exp(-2.1 * u.age);
      view.makeRotationY(at.yaw).multiply(behind.makeRotationX(rock));
      view.multiply(behind.makeRotationZ(slopePitch + rock * 0.48));
      const y = max(u.y, base + 1.38 * abs(rock));
      view.setPosition(at.x, y, at.z).toArray(m, k);
      return i;
    }
    if (slopePitch) {
      view.makeRotationY(at.yaw).multiply(behind.makeRotationZ(slopePitch));
      view.setPosition(at.x, base, at.z).toArray(m, k);
      return i;
    }
    m[k + 1] = m[k + 4] = m[k + 6] = m[k + 9] = 0;
    m[k] = c * long; m[k + 2] = -s * long; m[k + 5] = m[k + 15] = 1; m[k + 8] = s; m[k + 10] = c;
    m[k + 12] = at.x; m[k + 13] = (at.y ?? 0) + lift; m[k + 14] = at.z;
    return i;
  }
  function draw(car, level, shown) {
    if (!shown) { return; }
    const set = sets[car.design], { who = 0, paint } = car;
    const seated = car.driven === true && level < 2 && set.driver;
    const driver = seated && set.driver(who % FOLK, level);
    if (seated && !driver) { level = 2; } // the painted driver while the skin arrives
    const { mesh, glass } = set.levels[level];
    if (mesh.count === ROOM[level]) { return; }
    put(mesh, car, shown, paint + (car.driven ? (who + 1) * PAINTS.length : 0));
    if (glass) { put(glass, car, shown, paint); }
    if (glass && car.door) { put(sets[car.design].lining, car, shown, paint); }
    if (driver) { put(driver, car, shown, who); }
  }
  function put(mesh, car, shown, paint) {
    const i = place(mesh, car), { aCar, aLit } = mesh.geometry.attributes;
    aCar.setXYZW(i, paint, shown, car.roll, car.lock);
    aLit.setXYZW(i, car.brake, car.driven ? night : 0, car.turn, car.door);
  }
  function ground(mesh, car, shown, lift, spec) {
    if (mesh.count === mesh.instanceMatrix.count) { return; }
    const long = sets[car.design].reach / CAR.long, i = place(mesh, car, lift, long);
    const { aShown, aLeft, aRight } = mesh.geometry.attributes;
    aShown.setX(i, shown);
    const strip = ensureStrip(car, mesh === shades ? "shade" : "beam", spec);
    if (!strip) {
      aLeft.setXYZW(i, 0, 0, 0, 0);
      aRight.setXYZW(i, 0, 0, 0, 0);
      return;
    }
    aLeft.array.set(strip.left, 4 * i);
    aRight.array.set(strip.right, 4 * i);
  }
  function seat(car) { // the caller's own figures, about the wheel
    const { at, driven, guest, design, lock } = car;
    const pose = carPose(car);
    const { x, z, ...own } = sets[design].seat;
    view.makeRotationY(at.yaw).multiply(behind.makeRotationZ(pose.pitch))
      .setPosition(at.x, pose.base, at.z).premultiply(parent.matrixWorld);
    view.multiply(behind.makeRotationY(PI / 2).setPosition(x, 0, z));
    driven?.sit?.(view, own, lock / CAR.lock);
    guest?.sit(view, own, lock / CAR.lock);
  }
  function glow(car, shown) { // round its brake lamps and, at night, all its lamps
    const { at } = car, lit = car.driven ? night : 0, c = cos(at.yaw), s = sin(at.yaw);
    const pose = carPose(car), cp = cos(pose.pitch), sp = sin(pose.pitch);
    const { head, tail } = sets[car.design].lamps, m = glows.instanceMatrix.array;
    const back = car.brake * (0.15 + 0.45 * night) + lit * 0.12;
    for (const [[x, y, z], red, power] of [[tail, 1, back], [head, 0, lit * 0.6]]) {
      const xp = x * cp - y * sp, yp = x * sp + y * cp;
      for (const w of [z, -z]) {
        if (power * shown < 0.01 || glows.count === glows.instanceMatrix.count) { continue; }
        const i = glows.count++, k = i * 16, way = red ? -1 : 1;
        m[k] = m[k + 5] = m[k + 10] = m[k + 15] = 1;
        m[k + 12] = at.x + xp * c + w * s;
        m[k + 13] = pose.base + yp;
        m[k + 14] = at.z - xp * s + w * c;
        glows.geometry.attributes.aGlow.setXYZW(i, red, power * shown, way * c, -way * s);
      }
    }
  }
  function send(data, n) { // only the copies there are
    data.clearUpdateRanges();
    data.addUpdateRange(0, n * data.itemSize);
    data.needsUpdate = true;
  }
  function update(dt) {
    if (!sets) { return; }
    tick++;
    view.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    frustum.setFromProjectionMatrix(view.multiply(parent.matrixWorld));
    eye.setFromMatrixPosition(camera.matrixWorld);
    eye.applyMatrix4(view.copy(parent.matrixWorld).invert());
    group.children.forEach((m) => { m.count = 0; });
    seen.length = 0;
    const distanceScale = 1 / (camera.userData.walkDetail ?? 1);
    for (const car of cars) {
      if (car.arriving) { car.arriving = max(0, car.arriving - dt); }
      ball.center.set(car.at.x, (car.at.y ?? 0) + 0.7, car.at.z);
      const visible = car.shown && frustum.intersectsSphere(ball);
      if (visible) { car.far = eye.distanceTo(ball.center) * distanceScale; }
      // Wheels and brakes follow at 15 Hz far away and 6 Hz out of sight. Positions stay live.
      const near = visible && (car.tick !== tick - 1 || car.far < reach[1]);
      if (car.seated) { car.seated = false; }
      else if (!car.shown && !car.driven?.sit && !car.guest) {
        car.x = car.at.x; car.z = car.at.z; car.yaw = car.at.yaw; car.elapsed = 0;
      } else {
        car.elapsed += dt;
        if (dt > 0 && (car.driven?.sit || near || car.elapsed >= (visible ? 1 / 15 : 1 / 6))) {
          move(car, car.elapsed);
          car.elapsed = 0;
        }
        if (car.shown && (car.driven?.sit || car.guest)) { seat(car); }
      }
      if (visible) { shape(car, dt); seen.push(car); }
    }
    seen.sort((a, b) => b.far - a.far); // the farthest first, for the panes
    for (const car of seen) {
      const { level, was, mix } = car;
      let shown = car.shown;
      if (car.arriving) { shown *= 1 - (car.arriving / 0.36) ** 2; }
      if (shown < 1 || mix === 1) { draw(car, level, shown); } else {
        draw(car, was, 1 - mix);
        draw(car, level, mix - 1);
      }
      ground(shades, car, shown, 0.012, SHADE_AT);
      if (car.driven && night > 0) { ground(beams, car, shown * night, 0.02, BEAM_AT); }
      if (!car.at.motion && (car.brake || car.driven)) { glow(car, shown); }
    }
    for (const m of group.children) {
      m.visible = m.count > 0;
      if (!m.visible) { continue; }
      send(m.instanceMatrix, m.count);
      for (const a of Object.values(m.geometry.attributes)) {
        if (a.isInstancedBufferAttribute) { send(a, m.count); }
      }
    }
  }
  return {
    group, cars, seen, add, build, update,
    // Compile the shared shader before the first individual skin comes into view.
    driverSample() {
      const material = materials.find(m => m.name === "car-driver");
      if (!material) { return null; }
      // As on a seated driver, normals and instancing both affect the program.
      const sample = new THREE.InstancedMesh(group.children[0].geometry, material, 0);
      sample.receiveShadow = true;
      return sample;
    },
    night(value) { night = value; },
    quality(name, level = null) { reach = REACH[name] || REACH.high; only = level; },
    stats() {
      const drawn = group.children.filter((m) => m.count);
      return { cars: cars.size, seen: seen.length, draws: drawn.length,
        triangles: drawn.reduce((n, m) => n + m.count * m.geometry.index.count / 3, 0) };
    },
    dispose() {
      group.removeFromParent();
      group.children.forEach((m) => { m.geometry.dispose(); m.dispose(); });
      materials.forEach((m) => m.dispose());
    },
  };
}
