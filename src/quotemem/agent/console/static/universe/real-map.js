/* The area map of the free walk (real-roam.js): a small card under the switch that turns with the
   camera, and the same map larger, north up, to look around and choose a destination.

   - The ground is drawn from the place's own plan (real-city.js plan()): the waterfront town's
     blocks, houses, park and quay, or the cells of a real place (its occupancy grid, or a survey of
     the city round it) turned into outlines.
     What it shows as open can be walked, what it shows as built or wet cannot.
   - Map metres: x east, z south. A real place uses its pack's frame, the waterfront its site's,
     whose north is the quay.
   - The ground is painted once into a sheet, and close up into sharper tiles, each while the page
     is idle. A frame draws what is there, turned, then what moves.
   - A choice on the map goes to the guide's select, the only place a destination is kept. */

import { walkPoint } from "./real-screen.js";
import { getLang } from "./i18n.js";

const TAU = Math.PI * 2;
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));

/* The view ---- */
// aim: the ground point (x, z) at the screen point (sx, sy), `scale` pixels to a metre, with the
// heading (clockwise from north) pointing up.
export function aim(view, x, z, sx, sy, scale, heading) {
  view.x = x; view.z = z; view.sx = sx; view.sy = sy; view.scale = scale;
  view.cos = Math.cos(heading) * scale; view.sin = Math.sin(heading) * scale;
  return view;
}
export function toScreen(v, x, z, out) {
  const dx = x - v.x, dz = z - v.z;
  out.x = v.sx + dx * v.cos + dz * v.sin;
  out.y = v.sy + dz * v.cos - dx * v.sin;
  return out;
}

// pin: a point kept within the card, `inset` from its rim, whose corners are round by `radius`.
// One beyond it moves to the rim on its line from (cx, cy). out.off says so, out.angle where it lies.
export function pin(x, y, cx, cy, size, inset, radius, out) {
  const a = inset, b = size - inset, r = Math.max(0, radius - inset);
  const dx = x - cx, dy = y - cy;
  out.angle = Math.atan2(dy, dx);
  let t = Infinity;
  if (dx) { t = Math.min(t, ((dx > 0 ? b : a) - cx) / dx); }
  if (dy) { t = Math.min(t, ((dy > 0 ? b : a) - cy) / dy); }
  if (t < Infinity) {
    const px = cx + dx * t, py = cy + dy * t;
    const ox = px < a + r ? a + r : px > b - r ? b - r : px;
    const oy = py < a + r ? a + r : py > b - r ? b - r : py;
    if (ox !== px && oy !== py) { // the ray leaves through a round corner
      const fx = cx - ox, fy = cy - oy, n = dx * dx + dy * dy;
      const h = fx * dx + fy * dy;
      const d = h * h - n * (fx * fx + fy * fy - r * r);
      if (d > 0) { t = (Math.sqrt(d) - h) / n; }
    }
  }
  out.off = t < 1;
  out.x = out.off ? cx + dx * t : x;
  out.y = out.off ? cy + dy * t : y;
  return out;
}

/* Outlines of a grid ---- */
// outline(field, nx, nz): the closed lines where a field of 0 to 1 at the cells' middles crosses a
// half, as flat rings [i, j, i, j, ...] in cells. Outside the field is 0. Holes are rings of their own.
export function outline(field, nx, nz) {
  const steps = outlineSteps(field, nx, nz);
  for (;;) { const { done, value } = steps.next(); if (done) { return value; } }
}
function* outlineSteps(field, nx, nz) {
  const W = nx + 2;
  const level = new Float32Array(W * (nz + 2)); // with a rim of nothing
  for (let j = 0; j < nz; j++) { level.set(field.subarray(j * nx, (j + 1) * nx), (j + 1) * W + 1); }
  // an edge of the net: from the node k to the right (even) or down (odd)
  const next = new Int32Array(2 * level.length).fill(-1), starts = [];
  for (let k = 0; k + W + 1 < level.length; k++) {
    if (k && !(k % 262144)) yield;
    const c = (level[k] >= 0.5 ? 1 : 0) + (level[k + 1] >= 0.5 ? 2 : 0) + (level[k + W + 1] >= 0.5 ? 4 : 0) + (level[k + W] >= 0.5 ? 8 : 0);
    if (c === 0 || c === 15) { continue; }
    const T = 2 * k, L = T + 1, R = T + 3, B = T + 2 * W;
    const go = (from, to) => { next[from] = to; starts.push(from); };
    // the solid side always lies to the right of the way
    if (c === 1 || c === 5) { go(T, L); }
    if (c === 2 || c === 10) { go(R, T); }
    if (c === 4 || c === 5) { go(B, R); }
    if (c === 8 || c === 10) { go(L, B); }
    if (c === 3) { go(R, L); }
    if (c === 6) { go(B, T); }
    if (c === 12) { go(L, R); }
    if (c === 9) { go(T, B); }
    if (c === 7) { go(B, L); }
    if (c === 14) { go(L, T); }
    if (c === 13) { go(T, R); }
    if (c === 11) { go(R, B); }
  }
  const rings = [];
  for (const first of starts) {
    if (next[first] < 0) { continue; }
    const ring = [];
    for (let e = first; next[e] >= 0;) {
      const k = e >> 1, i = k % W, j = (k - i) / W, down = e & 1;
      const t = (0.5 - level[k]) / (level[down ? k + W : k + 1] - level[k]);
      ring.push(i - 0.5 + (down ? 0 : t), j - 0.5 + (down ? t : 0));
      const to = next[e];
      next[e] = -1;
      e = to;
    }
    rings.push(ring);
  }
  return rings;
}
// area: of a ring, below 0 for a hole
function area(ring) {
  let sum = 0;
  for (let i = 0, j = ring.length - 2; i < ring.length; j = i, i += 2) { sum += ring[j] * ring[i + 1] - ring[i] * ring[j + 1]; }
  return sum / 2;
}
// simplify: a closed ring with the points left out that lie within `slack` of it, so a wall that
// crosses the cells at an angle is one line again
export function simplify(ring, slack) {
  const n = ring.length / 2;
  if (n < 5) { return ring; }
  let far = 0, best = -1;
  for (let i = 1; i < n; i++) {
    const d = (ring[2 * i] - ring[0]) ** 2 + (ring[2 * i + 1] - ring[1]) ** 2;
    if (d > best) { best = d; far = i; }
  }
  const keep = new Uint8Array(n + 1);
  keep[0] = keep[far] = keep[n] = 1;
  const stack = [0, far, far, n];
  while (stack.length) {
    const b = stack.pop(), a = stack.pop();
    const ax = ring[2 * a], az = ring[2 * a + 1], bx = ring[2 * (b % n)], bz = ring[2 * (b % n) + 1];
    const len = Math.hypot(bx - ax, bz - az) || 1e-9;
    let worst = slack, at = -1;
    for (let i = a + 1; i < b; i++) {
      const d = Math.abs((bx - ax) * (ring[2 * i + 1] - az) - (bz - az) * (ring[2 * i] - ax)) / len;
      if (d > worst) { worst = d; at = i; }
    }
    if (at > 0) { keep[at] = 1; stack.push(a, at, at, b); }
  }
  const out = [];
  for (let i = 0; i < n; i++) { if (keep[i]) { out.push(ring[2 * i], ring[2 * i + 1]); } }
  return out;
}

/* The ground's shapes ---- */
const box = (x0, z0, x1, z1) => [x0, z0, x1, z0, x1, z1, x0, z1];
function disc(x, z, r, n = 64) {
  const ring = [];
  for (let i = 0; i < n; i++) { ring.push(x + r * Math.cos(i * TAU / n), z + r * Math.sin(i * TAU / n)); }
  return ring;
}
function hall({ x, z, yaw, w, d }) {
  const c = Math.cos(yaw), s = Math.sin(yaw);
  return [[-w, -d], [w, -d], [w, d], [-w, d]].flatMap(([u, v]) => [x + u * c + v * s, z + v * c - u * s]);
}

/* chartOf(plan) → { shapes, trees, roofs, yards, bounds, box, ... }: the plan as shapes from the
   lowest to the topmost, { tone, solid, rings } in map metres. `solid`: nobody walks there.
   chartSteps is the same work in short steps. */
const chartSteps = (plan) => (plan.grid ? gridChart(plan) : townChart(plan));
export function chartOf(plan) {
  const steps = chartSteps(plan);
  for (;;) { const { done, value } = steps.next(); if (done) { return value; } }
}

const SHORE = 20; // m of open water drawn in full before it fades
const EDGE = 46;  // m drawn past the walk's limit, fading
function* townChart(p) {
  const [x0, z0, x1, z1] = p.bounds;
  const outer = [x0 - EDGE, z0 - SHORE - 60, x1 + EDGE, z1 + EDGE];
  const within = ([x, z]) => x > outer[0] && x < outer[2] && z > outer[1] && z < outer[3];
  const near = p.blocks.filter((b) => b.corners.some(within));
  const built = near.filter((b) => b.walls);
  const flat = (quad) => quad.flat();
  const back = p.quayZ + 7.4; // where the quay's deck ends and the grass begins
  const wall = p.quayZ - 1.9; // the railing
  const halls = p.items.filter((o) => o.kind === "library" || o.kind === "clock" || o.kind === "palace");
  const shapes = [
    { tone: "street", rings: [box(...outer)] },
    { tone: "water", solid: true, rings: [box(outer[0], outer[1], outer[2], wall)] },
    { tone: "quay", rings: [box(outer[0], wall, outer[2], back)] },
    { tone: "lawn", rings: [box(-p.parkX, back, p.parkX, p.parkZ)] },
    { tone: "plaza", rings: [disc(0, 0, p.plazaR, 120)] },
    { tone: "walk", rings: near.map((b) => flat(b.corners)) },
    { tone: "lawn", rings: near.filter((b) => !b.walls).map((b) => flat(b.corners)) },
    { tone: "hedge", solid: true, rings: p.hedges.map((h) => box(h.x0 - 0.4, h.z0, h.x0 + 0.4, h.z1)) },
    { tone: "house", solid: true, rings: built.map((b) => flat(b.walls)) },
    { tone: "stone", solid: true, rings: [disc(p.fountain.x, p.fountain.z, p.fountain.r)] },
    { tone: "hall", solid: true, rings: halls.map(hall) },
    { tone: "beyond", solid: true, rings: [box(...outer), box(x0, z0 - SHORE, x1, z1)] },
  ];
  return {
    shapes, box: outer, bounds: p.bounds, ringR: p.plazaR, pool: p.fountain, shore: wall,
    trees: p.trees.filter((t) => within([t.x, t.z])).map((t) => ({ x: t.x, z: t.z, r: 2.9 * (t.scale || 1) })),
    roofs: built.flatMap((b) => b.roofs ?? []).map(flat),
    yards: built.filter((b) => b.yard).map((b) => flat(b.yard)),
    items: p.items, home: p.home, turn: 0, x: 0, z: 0,
  };
}

// What a cell of a real place holds. The first four are the kinds of open ground of its `surface`.
export const CELL = Object.freeze({ PAVED: 0, ASPHALT: 1, GRASS: 2, WET: 3, LOW: 4, BUILT: 5, NOTHING: 6 });
const { PAVED, ASPHALT, GRASS, WET, LOW, BUILT, NOTHING } = CELL;
function cellsOf({ grid: g, grown }) {
  const { nx, nz, cell, top, floor, surface } = g;
  if (g.kinds) { return g.kinds; }
  const kinds = new Uint8Array(nx * nz);
  // the level of the ground where the grid has none of its own
  let level = 0, seen = 0;
  for (let k = 0; k < floor.length; k += 7) { if (floor[k] > -Infinity) { level += floor[k]; seen++; } }
  level /= seen || 1;
  for (let k = 0; k < kinds.length; k++) {
    const open = floor[k] > -Infinity, rise = top[k] - (open ? floor[k] : level);
    kinds[k] = rise > 2.2 ? BUILT : !open ? NOTHING : rise > 0.04 ? LOW : surface ? surface[k] : PAVED;
  }
  const line = (v, origin, n) => clamp(Math.floor((v - origin) / cell), 0, n - 1);
  for (const t of grown) { // a crown fills its square of the grid: here is the ground under it
    const height = t.y + t.height + 0.01;
    for (let j = line(-t.n - t.radius, g.z0, nz); j <= line(-t.n + t.radius, g.z0, nz); j++) {
      for (let i = line(t.e - t.radius, g.x0, nx); i <= line(t.e + t.radius, g.x0, nx); i++) {
        const k = j * nx + i;
        if (kinds[k] === BUILT && top[k] <= height && floor[k] > -Infinity) { kinds[k] = surface ? surface[k] : PAVED; }
      }
    }
  }
  return kinds;
}
function* gridChart(p) {
  const g = p.grid, kinds = cellsOf(p);
  yield;
  // half a metre is fine enough, and a thousand cells across: a coarser one holds the share of its parts
  const f = Math.max(1, Math.round(0.5 / g.cell), Math.ceil(Math.max(g.nx, g.nz) / 1000));
  const nx = Math.ceil(g.nx / f), nz = Math.ceil(g.nz / f), cell = g.cell * f, n = nx * nz;
  const parts = new Uint8Array(n * 7);
  for (let j = 0, k = 0; j < g.nz; j++) {
    if (j && !(j % 256)) yield;
    const row = Math.floor(j / f) * nx;
    for (let i = 0; i < g.nx; i++, k++) { parts[kinds[k] * n + row + Math.floor(i / f)]++; }
  }
  const field = new Float32Array(n), soft = new Float32Array(n);
  function* trace(kind, least, blur, slack, whole, swell) {
    const from = kind * n;
    for (let k = 0; k < n; k++) { field[k] = parts[from + k] / (f * f); }
    // the mean of the neighbourhood: paving is speckled where it lies in shade
    for (let pass = 0; pass < blur; pass++) {
      yield;
      for (const step of [1, nx]) {
        soft.set(field);
        for (let k = step; k < n - step; k++) { field[k] = (soft[k - step] + soft[k] + soft[k + step]) / 3; }
      }
    }
    yield;
    if (swell) { for (let k = 0; k < n; k++) { field[k] *= swell; } }
    return (yield* outlineSteps(field, nx, nz))
      .map((ring) => simplify(ring.map((v, i) => (i % 2 ? g.z0 : g.x0) + (v + 0.5) * cell), slack))
      .filter((ring) => ring.length > 5 && (whole ? area(ring) : Math.abs(area(ring))) >= least);
  }
  const outer = [g.x0, g.z0, g.x0 + g.nx * g.cell, g.z0 + g.nz * g.cell];
  const { limits, ways, halls, palace } = p; // of the walk, where the cells reach past them
  let limitRings = limits ? [box(...limits)] : null;
  let wayRings = null, endRings = null, hallRings = null, places = [];
  if (limits && (ways || halls || palace)) {
    const [lx0, lz0, lx1, lz1] = limits;
    const toWorldRings = rings => rings
      .map((ring) => simplify(ring.map((v, i) => (i % 2 ? g.z0 : g.x0) + (v + 0.5) * cell), 0.35))
      .filter((ring) => ring.length > 5 && Math.abs(area(ring)) >= 6);
    // Testing the limits against the road and the halls can cost more than
    // drawing the map. Let an idle pass stop between strips of the survey.
    for (let j = 0, k = 0; j < nz; j++) {
      if (j && !(j % 64)) yield;
      const z = g.z0 + (j + 0.5) * cell;
      for (let i = 0; i < nx; i++, k++) {
        const x = g.x0 + (i + 0.5) * cell;
        const inBox = x >= lx0 && x <= lx1 && z >= lz0 && z <= lz1;
        field[k] = inBox || (palace && palace.distance(x, z) >= 0) || (ways ? ways.distance(x, z, 0) >= 0 : false) ||
          (halls ? halls.distance(x, z, 0, 0, true) >= 0 : false) ? 1 : 0;
      }
    }
    yield;
    const merged = toWorldRings(yield* outlineSteps(field, nx, nz));
    if (merged.length) { limitRings = merged; }
    if (ways) {
      for (let j = 0, k = 0; j < nz; j++) {
        if (j && !(j % 64)) yield;
        const z = g.z0 + (j + 0.5) * cell;
        for (let i = 0; i < nx; i++, k++) {
          const x = g.x0 + (i + 0.5) * cell;
          const inBox = x >= lx0 && x <= lx1 && z >= lz0 && z <= lz1;
          field[k] = !inBox && ways.distance(x, z, 0) >= 0 ? 1 : 0;
        }
      }
      yield;
      wayRings = toWorldRings(yield* outlineSteps(field, nx, nz));
      endRings = ways.list.filter((w) => w.end).map((w) => disc(w.end.x, w.end.z, w.end.r, 48));
      places = ways.list.filter((w) => w.end && w.name).map((w) => ({
        id: w.id, name: w.name, kind: "church", x: w.end.x, z: w.end.z,
      }));
    }
    if (halls) {
      for (let j = 0, k = 0; j < nz; j++) {
        if (j && !(j % 64)) yield;
        const z = g.z0 + (j + 0.5) * cell;
        for (let i = 0; i < nx; i++, k++) {
          const x = g.x0 + (i + 0.5) * cell;
          field[k] = halls.distance(x, z, 0, 0, true) >= 0 ? 1 : 0;
        }
      }
      yield;
      hallRings = toWorldRings(yield* outlineSteps(field, nx, nz));
    }
  }
  // [tone, solid, kind, least area (m²), blur, slack (m), without its holes, swell]. A roof swells by
  // a hand or two: a walker's shoulder stops that much before the wall.
  const layers = limits ? [["plaza", false, PAVED, 30, 1, 0.3, true], ["dusk"], ["water", true, WET, 150, 1, 0.5], ["stone", true, LOW, 2, 0, 0.3],
    ["house", true, BUILT, 12, 1, 0.5, false, 1.4], ["beyond", true, NOTHING, 4, 0, 0.3]]
    : [["street", false, ASPHALT, 12, 2, 0.3], ["lawn", false, GRASS, 6, 2, 0.3], ["water", true, WET, 4, 1, 0.3], ["stone", true, LOW, 0.4, 0, 0.3],
      ["house", true, BUILT, 1, 0, 0.3], ["beyond", true, NOTHING, 4 * cell * cell, 0, 0.3]];
  const shapes = [{ tone: limits ? "street" : "plaza", rings: [box(...outer)] }];
  for (const [tone, solid, ...how] of layers) {
    yield;
    shapes.push(tone === "dusk" ? { tone, solid: true, rings: [box(...outer), ...limitRings] } : { tone, solid, rings: yield* trace(...how) });
  }
  if (wayRings?.length) { shapes.push({ tone: "street", solid: false, rings: wayRings }); }
  if (endRings?.length) { shapes.push({ tone: "plaza", solid: false, rings: endRings }); }
  palace?.chart(shapes);
  if (hallRings?.length) { shapes.push({ tone: "hall", solid: false, rings: hallRings }); }
  yield;
  const cos = Math.cos(p.turn), sin = Math.sin(p.turn);
  return {
    shapes, box: outer, bounds: limits || outer, limitRings, places, traced: true, roofs: [], yards: [],
    // a crown blocks its square: a circle of about the same area
    trees: p.grown.map((t) => ({ x: t.e, z: -t.n, r: t.radius * 1.12, solid: true })),
    // from the site's metres: turned back, then moved to the frame's own middle
    items: p.items, home: p.home, turn: p.turn, x: p.x * cos - p.z * sin, z: p.z * cos + p.x * sin,
  };
}

/* Names on the larger map ---- */
const hits = (a, b, gap) => a.left < b.left + b.w + gap && b.left < a.left + a.w + gap &&
  a.top < b.top + b.h + gap && b.top < a.top + a.h + gap;
/* spread(labels, size): gives each label ({ x, y, r, w, h, rank }: its mark and the size of its
   text) a free side of its mark (left, top), or hides it (shown false). A lower rank goes first,
   among equals one already shown, and it keeps its side while that is free: names neither overlap
   nor jump about as the map moves. */
export function spread(labels, size) {
  for (const a of labels) { a.done = false; a.was = a.shown; }
  for (let rank = 0; rank < 3; rank++) {
    for (let pass = 0; pass < 2; pass++) {
      for (const a of labels) {
        if (a.done || a.rank !== rank || Boolean(a.was) === Boolean(pass)) { continue; }
        a.done = true;
        a.shown = false;
        const first = a.side || 0;
        for (let k = 0; k < 4 && !a.shown; k++) {
          const side = k === 0 ? first : k <= first ? k - 1 : k;
          const reach = a.r + 4;
          a.left = side === 0 ? a.x + reach : side === 1 ? a.x - reach - a.w : a.x - a.w / 2;
          a.top = side < 2 ? a.y - a.h / 2 : side === 2 ? a.y + reach - 1 : a.y - reach + 1 - a.h;
          if (a.left < 6 || a.top < 6 || a.left + a.w > size - 6 || a.top + a.h > size - 6) { continue; }
          a.shown = true;
          for (const b of labels) {
            if (b === a) { continue; }
            const mark = a.left < b.x + b.r + 1 && a.left + a.w > b.x - b.r - 1 && a.top < b.y + b.r + 1 && a.top + a.h > b.y - b.r - 1;
            if (mark || (b.done && b.shown && hits(a, b, a.was ? 1 : 5))) { a.shown = false; break; }
          }
          if (a.shown) { a.side = side; }
        }
      }
    }
  }
  return labels;
}

/* Painting the ground ---- */
const TONES = Object.freeze({
  street: "#3a4853", water: "#1d4a5f", quay: "#6d6c64", lawn: "#4b6b4b", plaza: "#8b8573", walk: "#56636b",
  hedge: "#2f4c37", house: "#c4b69c", stone: "#a9a08b", hall: "#e9dcc0", beyond: "#101c27",
  dusk: "rgba(16,28,39,.5)", // over the streets nobody walks in
});
const LIT = "#efe4cb", ROOFS = ["#c8bba2", "#c0b399", "#c5b698", "#bcb09a"];

// A gentle bend is drawn as a curve, a building's corner stays a corner.
function pathOf(rings, bend = false) {
  const path = new Path2D();
  for (const ring of rings) {
    const n = ring.length;
    if (!bend) {
      path.moveTo(ring[0], ring[1]);
      for (let i = 2; i < n; i += 2) { path.lineTo(ring[i], ring[i + 1]); }
    } else {
      path.moveTo((ring[n - 2] + ring[0]) / 2, (ring[n - 1] + ring[1]) / 2);
      for (let i = 0; i < n; i += 2) {
        const px = ring[(i + n - 2) % n], pz = ring[(i + n - 1) % n], x = ring[i], z = ring[i + 1];
        const qx = ring[(i + 2) % n], qz = ring[(i + 3) % n];
        const cos = ((x - px) * (qx - x) + (z - pz) * (qz - z)) / (Math.hypot(x - px, z - pz) * Math.hypot(qx - x, qz - z) || 1);
        if (cos > 0.72) { path.quadraticCurveTo(x, z, (x + qx) / 2, (z + qz) / 2); }
        else { path.lineTo(x, z); path.lineTo((x + qx) / 2, (z + qz) / 2); }
      }
    }
    path.closePath();
  }
  return path;
}
function boxOf(ring) {
  let x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
  for (let i = 0; i < ring.length; i += 2) {
    x0 = Math.min(x0, ring[i]); x1 = Math.max(x1, ring[i]);
    z0 = Math.min(z0, ring[i + 1]); z1 = Math.max(z1, ring[i + 1]);
  }
  return [x0, z0, x1, z1];
}
// pathsIn(chart, x0, z0, x1, z1): the paths of what reaches into a part of the ground
function pathsIn(chart, x0, z0, x1, z1) {
  const boxes = chart.boxes ??= new Map();
  const seen = (ring) => {
    let b = boxes.get(ring);
    if (!b) { boxes.set(ring, b = boxOf(ring)); }
    return b[0] < x1 && b[2] > x0 && b[1] < z1 && b[3] > z0;
  };
  const crowns = chart.trees.filter((t) => t.x - t.r < x1 && t.x + t.r > x0 && t.z - t.r < z1 && t.z + t.r > z0);
  const circles = (dx, k) => {
    const path = new Path2D();
    for (const t of crowns) { const x = t.x + dx * t.r, z = t.z + dx * t.r; path.moveTo(x + t.r * k, z); path.arc(x, z, t.r * k, 0, TAU); }
    return path;
  };
  return {
    shapes: chart.shapes.flatMap((s) => {
      const rings = s.rings.filter(seen);
      return rings.length ? [{ tone: s.tone, path: pathOf(rings, chart.traced) }] : [];
    }),
    roofs: ROOFS.map((_, i) => pathOf(chart.roofs.filter((ring, n) => (n * 7 + (n >> 2)) % 4 === i && seen(ring)))),
    yards: pathOf(chart.yards.filter(seen)), trees: circles(0, 1), leaves: circles(-0.2, 0.56),
  };
}

// paint(ctx, chart, x0, z0, scale): the ground with (x0, z0) at the canvas's corner
function paint(ctx, chart, x0, z0, scale) {
  const far = 6; // m: the longest shadow
  const paths = pathsIn(chart, x0 - far, z0 - far, x0 + ctx.canvas.width / scale + far, z0 + ctx.canvas.height / scale + far);
  const [bx0, bz0, bx1, bz1] = chart.box;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = TONES.beyond;
  ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  ctx.setTransform(scale, 0, 0, scale, -x0 * scale, -z0 * scale);
  ctx.lineJoin = "round";
  const shadow = (metres, blur, alpha) => {
    ctx.shadowColor = alpha ? "rgba(6,14,22," + alpha + ")" : "transparent";
    ctx.shadowOffsetX = ctx.shadowOffsetY = metres * scale;
    ctx.shadowBlur = blur * scale;
  };
  const raised = (path, body, height) => {
    // the light comes from the north-west: a cast shadow, a bright rim, the roof
    shadow(height, height * 1.2, 0.5);
    ctx.fillStyle = LIT;
    ctx.fill(path, "evenodd");
    shadow(0, 0, 0);
    ctx.save();
    ctx.clip(path, "evenodd");
    ctx.translate(0.38, 0.38);
    ctx.fillStyle = body;
    ctx.fill(path, "evenodd");
    ctx.restore();
  };
  for (const { tone, path } of paths.shapes) {
    if (tone === "beyond") { continue; }
    if (tone === "house" || tone === "hall") {
      raised(path, TONES[tone], tone === "house" ? 1.7 : 1.1);
      if (tone === "house") {
        ctx.save();
        ctx.clip(path, "evenodd");
        ctx.translate(0.38, 0.38);
        paths.roofs.forEach((roof, i) => { ctx.fillStyle = ROOFS[i]; ctx.fill(roof); });
        ctx.restore();
        ctx.fillStyle = "#7d7768";
        ctx.fill(paths.yards);
      }
      continue;
    }
    ctx.fillStyle = TONES[tone];
    if (tone === "water" && chart.shore !== undefined) {
      const g = ctx.createLinearGradient(0, chart.shore, 0, bz0);
      g.addColorStop(0, "#2a6379"); g.addColorStop(0.3, TONES.water); g.addColorStop(1, TONES.beyond);
      ctx.fillStyle = g;
    }
    if (tone === "stone" || tone === "hedge") { shadow(0.5, 0.8, 0.4); }
    ctx.fill(path, "evenodd");
    shadow(0, 0, 0);
    if (tone === "water" && chart.shore !== undefined) { // the quay's edge
      ctx.fillStyle = "rgba(214,235,240,.45)";
      ctx.fillRect(bx0, chart.shore - 0.35, bx1 - bx0, 0.7);
    } else if (tone === "water" || tone === "lawn" || (tone === "street" && chart.traced)) { // a kerb
      ctx.strokeStyle = tone === "water" ? "rgba(214,235,240,.4)" : "rgba(240,232,212,.2)";
      ctx.lineWidth = tone === "water" ? 0.7 : 0.45;
      ctx.stroke(path);
    }
  }
  if (chart.ringR) { // the plaza's border of large slabs, and the water in its fountain
    ctx.strokeStyle = "rgba(255,246,226,.42)";
    ctx.lineWidth = 0.5;
    for (const r of [chart.ringR, chart.ringR - 1.4]) { ctx.beginPath(); ctx.arc(0, 0, r, 0, TAU); ctx.stroke(); }
    ctx.fillStyle = "#3f8299";
    ctx.beginPath(); ctx.arc(chart.pool.x, chart.pool.z, chart.pool.r - 0.6, 0, TAU); ctx.fill();
  }
  shadow(0.7, 1.1, 0.35);
  ctx.fillStyle = "rgba(84,122,80,.86)";
  ctx.fill(paths.trees);
  shadow(0, 0, 0);
  ctx.fillStyle = "rgba(141,172,116,.5)";
  ctx.fill(paths.leaves);
  // past the walk's limit the ground sinks into the dark
  const [x, z, u, v] = chart.bounds;
  if (chart.shore !== undefined) {
    const sides = [[x, 0, bx0, 0, bx0, bz0, x - bx0, bz1 - bz0], [u, 0, bx1, 0, u, bz0, bx1 - u, bz1 - bz0], [0, v, 0, bz1, bx0, v, bx1 - bx0, bz1 - v]];
    for (const [a, b, c, d, ...rect] of sides) {
      const g = ctx.createLinearGradient(a, b, c, d);
      g.addColorStop(0, "rgba(16,28,39,.62)"); g.addColorStop(1, TONES.beyond);
      ctx.fillStyle = g;
      ctx.fillRect(...rect);
    }
  } else {
    ctx.fillStyle = TONES.beyond;
    for (const s of paths.shapes) { if (s.tone === "beyond") { ctx.fill(s.path, "evenodd"); } }
  }
  const limit = pathOf(chart.limitRings || [box(x, z, u, v)], Boolean(chart.limitRings));
  ctx.save();
  ctx.lineWidth = Math.max(1.3, 2.6 / scale);
  ctx.strokeStyle = INK;
  ctx.stroke(limit);
  ctx.lineWidth *= 0.6;
  ctx.setLineDash([3, 2]);
  ctx.strokeStyle = ACCENT;
  ctx.stroke(limit);
  ctx.restore();
}

/* Marks ---- */
const INK = "#16222d", CREAM = "#faf7ef", ACCENT = "#ffc85e", FONT = "system-ui, sans-serif";
// Small pictures in a square of -1 to 1, drawn with the line they stand in
const GLYPHS = Object.freeze({
  library(c) { // an open book
    for (const s of [-1, 1]) {
      c.moveTo(0, -0.42); c.quadraticCurveTo(s * 0.4, -0.72, s * 0.86, -0.5);
      c.lineTo(s * 0.86, 0.5); c.quadraticCurveTo(s * 0.4, 0.3, 0, 0.6);
    }
    c.moveTo(0, -0.42); c.lineTo(0, 0.6);
  },
  clock(c) { c.moveTo(0.8, 0); c.arc(0, 0, 0.8, 0, TAU); c.moveTo(0, -0.46); c.lineTo(0, 0.04); c.lineTo(0.36, 0.22); },
  coffee(c) {
    c.moveTo(-0.66, -0.3); c.lineTo(0.4, -0.3); c.lineTo(0.4, 0.2); c.quadraticCurveTo(0.4, 0.66, -0.13, 0.66);
    c.quadraticCurveTo(-0.66, 0.66, -0.66, 0.2); c.closePath();
    c.moveTo(0.4, -0.14); c.quadraticCurveTo(0.9, -0.14, 0.9, 0.12); c.quadraticCurveTo(0.9, 0.36, 0.36, 0.34);
    c.moveTo(-0.32, -0.56); c.lineTo(-0.32, -0.8); c.moveTo(0.08, -0.56); c.lineTo(0.08, -0.8);
  },
  shop(c) { // a bag with its handles
    c.moveTo(-0.66, -0.24); c.lineTo(0.66, -0.24); c.lineTo(0.76, 0.78);
    c.lineTo(-0.76, 0.78); c.closePath(); c.moveTo(-0.32, 0); c.lineTo(-0.32, -0.4); c.arc(0, -0.4, 0.32, Math.PI, 0); c.lineTo(0.32, 0);
  },
  car(c) {
    c.moveTo(-0.84, 0.36); c.lineTo(-0.84, -0.02); c.lineTo(-0.56, -0.12); c.lineTo(-0.34, -0.54); c.lineTo(0.34, -0.54);
    c.lineTo(0.56, -0.12); c.lineTo(0.84, -0.02); c.lineTo(0.84, 0.36); c.closePath();
    c.moveTo(-0.3, 0.4); c.arc(-0.46, 0.4, 0.16, 0, TAU); c.moveTo(0.62, 0.4); c.arc(0.46, 0.4, 0.16, 0, TAU);
  },
  cable(c) {
    c.moveTo(-1, -0.66); c.lineTo(1, -0.98); c.moveTo(0, -0.82); c.lineTo(0, -0.37);
    c.roundRect(-0.78, -0.37, 1.56, 1.15, 0.27);
    c.moveTo(-0.78, 0.41); c.lineTo(0.78, 0.41); c.moveTo(0, 0.41); c.lineTo(0, -0.37);
  },
  bike(c) {
    for (const x of [-0.61, 0.61]) {
      c.moveTo(x + 0.34, 0.25); c.arc(x, 0.25, 0.34, 0, TAU);
    }
    c.moveTo(-0.61, 0.25); c.lineTo(-0.22, -0.3); c.lineTo(0.41, -0.3);
    c.lineTo(-0.06, 0.25); c.closePath();
    c.moveTo(-0.06, 0.25); c.lineTo(-0.31, -0.55); c.lineTo(-0.5, -0.55);
    c.moveTo(0.61, 0.25); c.lineTo(0.31, -0.63); c.lineTo(0.56, -0.63);
  },
  seat(c) { c.moveTo(-0.8, 0); c.lineTo(0.8, 0); c.moveTo(-0.6, 0); c.lineTo(-0.6, 0.55); c.moveTo(0.6, 0); c.lineTo(0.6, 0.55); c.moveTo(-0.7, -0.45); c.lineTo(0.7, -0.45); },
  home(c) { c.moveTo(-0.44, 0.8); c.lineTo(-0.44, -0.74); c.lineTo(0.62, -0.36); c.lineTo(-0.44, 0.04); },
  palace(c) {
    c.moveTo(-0.8, 0.56); c.lineTo(-0.8, -0.55); c.lineTo(-0.34, 0.05); c.lineTo(0, -0.75);
    c.lineTo(0.34, 0.05); c.lineTo(0.8, -0.55); c.lineTo(0.8, 0.56); c.closePath();
    c.moveTo(-0.8, 0.3); c.lineTo(0.8, 0.3);
  },
  church(c) {
    c.moveTo(-0.72, 0.76); c.lineTo(-0.72, -0.44); c.lineTo(-0.42, -0.78); c.lineTo(-0.42, 0.76);
    c.moveTo(0.42, 0.76); c.lineTo(0.42, -0.78); c.lineTo(0.72, -0.44); c.lineTo(0.72, 0.76);
    c.moveTo(-0.42, -0.18); c.lineTo(0, -0.52); c.lineTo(0.42, -0.18);
    c.moveTo(-0.78, 0.76); c.lineTo(0.78, 0.76);
    c.moveTo(-0.18, 0.76); c.lineTo(-0.18, 0.28); c.arc(0, 0.28, 0.18, Math.PI, 0); c.lineTo(0.18, 0.76);
  },
  person(c) { c.moveTo(0.34, -0.36); c.arc(0, -0.36, 0.34, 0, TAU); c.moveTo(-0.62, 0.72); c.quadraticCurveTo(-0.62, 0.16, 0, 0.16); c.quadraticCurveTo(0.62, 0.16, 0.62, 0.72); },
});

function sheet(side = 0) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = side;
  return { canvas, ctx: canvas.getContext("2d", { alpha: false }), x: 0, z: 0, scale: 0 };
}
const TILE = 512, TILES = 40; // px of one, and how many are kept
const later = (job, timeout = 600) => (window.requestIdleCallback ? window.requestIdleCallback(job, { timeout }) : window.setTimeout(job, 60));
const never = (job) => (window.cancelIdleCallback ?? window.clearTimeout)(job);

/* The card ----
   createAreaMap(surface, world, t, { choose, focus, still }) → { update, toggle, reset, rest, label, dispose }
   world: real.js areaMap. choose(goal, name): a destination for the guide. focus(): the keys go back
   to the walk. still(): reduced motion.
   update(dt, yaw, goal): once a frame, with the camera's yaw (from the walker to the eye) and the
   guide's destination. */
export function createAreaMap(surface, world, t, { choose, focus, still }) {
  const node = (tag, parent, cls) => {
    const el = document.createElement(tag);
    el.className = cls;
    parent.append(el);
    return el;
  };
  const card = node("div", surface, "roam-map");
  card.setAttribute("data-float-avoid", "");
  const canvas = node("canvas", card, "roam-map-ground");
  canvas.setAttribute("aria-hidden", "true");
  const title = node("strong", card, "roam-map-name");
  const open = node("button", card, "roam-map-open");
  const close = node("button", card, "roam-map-close");
  for (const b of [open, close]) { b.type = "button"; b.setAttribute("aria-keyshortcuts", "M"); }
  const ctx = canvas.getContext("2d");
  const things = { x: 0, z: 0, yaw: 0, driving: false, count: 0, people: [] };
  const view = {}, p = { x: 0, y: 0 }, q = { x: 0, z: 0 }, edge = {}, lastView = {};
  let stops = [];
  let plan = null, chart = null, whole = null, job = 0, tiles = [], wanted = [], tiling = 0;
  let large = false, width = 0, small = 0, full = 0, dpr = 1, dirty = true;
  let wait = 0, heading = null, turned = 0, ease = 0;   // ease: 0 on foot, 1 at the wheel
  let near = 1, scale = 0, follow = true;  // the zoom, small and large
  const middle = { x: 0, z: 0 };
  let goalNow = null, course = null, route = [], names = new Map();
  const labels = [];

  function label() {
    title.textContent = world.names?.[getLang()] ?? t("place." + world.place);
    open.setAttribute("aria-label", t("real.map.open"));
    open.setAttribute("aria-pressed", String(large));
    open.textContent = t("real.map");
    close.setAttribute("aria-label", t("real.map.close"));
    if (large) { card.setAttribute("aria-label", t("real.map")); }
    names.clear();
    dirty = true;
  }

  /* the ground, made step by step while the page has nothing else to do */
  function prepare() {
    const now = world.plan();
    if (now === plan || job) { return; }
    plan = now;
    if (!now) { return; }
    const steps = chartSteps(now);
    job = later(function step(idle) {
      let next;
      do { next = steps.next(); } while (!next.done && idle?.timeRemaining?.() > 12);
      if (!next.done) { job = later(step); return; }
      job = 0;
      chart = next.value;
      stops = chart.items.filter(o => o.kind === "cable");
      const [x0, z0, x1, z1] = chart.box;
      whole ??= sheet();
      whole.x = x0; whole.z = z0;
      whole.scale = Math.min(5, 4096 / Math.max(x1 - x0, z1 - z0), Math.sqrt(5e6 / ((x1 - x0) * (z1 - z0))));
      whole.canvas.width = Math.ceil((x1 - x0) * whole.scale);
      whole.canvas.height = Math.ceil((z1 - z0) * whole.scale);
      paint(whole.ctx, chart, x0, z0, whole.scale);
      tiles = [];
      dirty = true;
    });
  }
  // Close up, `reach` metres round x, z: which sharper tiles the view wants, nearest first. Their
  // scale goes in steps, so a zoom or the wider view of a drive keeps using the same ones. Once all
  // of them are there it returns that scale, and nothing else needs drawing.
  function sharpen(x, z, reach) {
    const steps = Math.ceil(Math.log2(view.scale * dpr / whole.scale / 1.05) * 2);
    wanted = [];
    if (steps <= 0) { return 0; }
    const at = whole.scale * 2 ** (steps / 2), span = TILE / at, [x0, z0, x1, z1] = chart.box;
    const held = new Map(tiles.map((o) => [o.key, o]));
    for (let j = Math.floor((Math.max(z - reach, z0) - z0) / span); z0 + j * span < Math.min(z + reach, z1); j++) {
      for (let i = Math.floor((Math.max(x - reach, x0) - x0) / span); x0 + i * span < Math.min(x + reach, x1); i++) {
        const key = steps + ":" + i + ":" + j, tile = held.get(key);
        if (tile) { tiles.splice(tiles.indexOf(tile), 1); tiles.push(tile); continue; } // used last, on top
        const tx = x0 + i * span, tz = z0 + j * span;
        wanted.push({ key, x: tx, z: tz, scale: at, far: Math.hypot(tx + span / 2 - x, tz + span / 2 - z) });
      }
    }
    if (!wanted.length) { return at; }
    wanted.sort((a, b) => a.far - b.far);
    tiling ||= later(fill, 120);
    return 0;
  }
  function fill(idle) {
    tiling = 0;
    do {
      const next = wanted.shift();
      if (!next) { break; }
      const tile = tiles.length < TILES ? sheet(TILE + 2) : tiles.shift();
      const rim = 1 / next.scale; // a pixel more on every side, so no seam shows between two
      Object.assign(tile, { key: next.key, scale: next.scale, x: next.x - rim, z: next.z - rim });
      paint(tile.ctx, chart, tile.x, tile.z, tile.scale);
      tiles.push(tile);
      dirty = true;
    } while (idle?.timeRemaining?.() > 8);
    if (wanted.length) { tiling = later(fill, 120); }
  }

  /* from the world's and the site's metres to the map's */
  function turnBack(x, z, yaw, out) {
    const c = Math.cos(yaw), s = Math.sin(yaw);
    out.x = x * c - z * s - chart.x;
    out.z = z * c + x * s - chart.z;
    return out;
  }
  const fromWorld = (x, z, out) => turnBack(x, z, world.angle + chart.turn, out);
  const fromSite = (x, z, out) => turnBack(x, z, chart.turn, out);
  const place = (o, out) => { fromSite(o.x, o.z, q); return toScreen(view, q.x, q.z, out); };

  /* the frame */
  // Above the controls or beside them, whichever leaves more room.
  const obstacles = [".roam-box", ".roam-stick", ".roam-fast", ".roam-brake"]
    .map((selector) => surface.querySelector(selector)).filter(Boolean);
  function largest() {
    if (surface.closest(".is-handheld")) {
      // The expanded map takes the controls’ place, inside the safe edges.
      return Math.min(560, surface.clientWidth - 20, surface.clientHeight - 20);
    }
    const { clientHeight: h } = surface, right = card.offsetLeft + card.offsetWidth;
    const top = parseFloat(getComputedStyle(card).getPropertyValue("--top"));
    let most = Math.min(560, h * 0.72, h - top - 12, right - 10);
    const s = surface.getBoundingClientRect();
    for (const control of obstacles) {
      const r = control.getBoundingClientRect();
      if (!r.height) { continue; }
      most = Math.min(most, Math.max(r.top - s.top - top - 8, right - (r.right - s.left) - 8));
    }
    return 2 * Math.floor(Math.max(small, most) / 2);
  }
  const limits = () => [full / Math.max(chart.box[2] - chart.box[0], chart.box[3] - chart.box[1]), 9];
  function measure() {
    width = card.clientWidth;
    if (!large && !full) { small = full = width; }
    if (!large && small && Math.abs(width - small) < 0.5) { full = small; }
    dirty = true;
  }
  function fit() {
    if (!large) { return; }
    const size = largest();
    if (size !== full) { grow(size); }
  }
  const watch = new ResizeObserver(() => {
    fit();
    if (!large && card.clientWidth && !card.classList.contains("is-moving")) { small = full = card.clientWidth; }
    measure();
  });
  for (const el of [card, surface, ...obstacles]) { watch.observe(el); }
  // a panel that opens beside the scene moves the card without a change of size
  const panels = new MutationObserver(fit);
  panels.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  function grow(size) {
    full = size;
    card.style.width = card.style.height = size + "px";
  }
  function toggle(on = !large) {
    if (on === large || (on && !chart)) { return; }
    large = on;
    world.overview = on;
    card.classList.toggle("is-large", on);
    card.classList.toggle("is-still", still());
    card.classList.add("is-moving");
    if (on) {
      small = card.clientWidth;
      follow = true;
      grow(largest());
      scale = clamp(full / 165, ...limits());
      card.setAttribute("role", "group");
    } else {
      card.style.width = card.style.height = "";
      card.removeAttribute("role");
      card.removeAttribute("aria-label");
      canvas.classList.remove("is-over");
    }
    label();
    if (still()) { card.classList.remove("is-moving"); measure(); }
    focus();
  }
  card.addEventListener("transitionend", (ev) => {
    if (ev.target === card && ev.propertyName === "width") { card.classList.remove("is-moving"); measure(); }
  });

  // Redraw at most thirty times a second, and only for something that shows.
  function changed(yaw, goal) {
    let moved = dirty || goal !== goalNow || world.course.path !== course || devicePixelRatio !== dpr;
    if (large && world.life && !still()) { moved = true; }
    const check = (key, value, least) => { if (!(Math.abs(value - lastView[key]) < least)) { lastView[key] = value; moved = true; } };
    check("x", things.x, 0.03); check("z", things.z, 0.03); check("yaw", things.yaw, 0.01); check("heading", yaw, 0.002);
    check("count", things.count, 0.5); check("driving", Number(things.driving), 0.5);
    if (world.personal) {
      check("carX", world.personal.x, 0.03); check("carZ", world.personal.z, 0.03);
    }
    if (world.bicycle) {
      check("bikeX", world.bicycle.x, 0.03); check("bikeZ", world.bicycle.z, 0.03);
    }
    check("cycling", Number(Boolean(things.cycling)), 0.5);
    for (let i = 0; i < things.count; i++) {
      const o = things.people[i];
      if (!(Math.abs(o.x - o.atX) + Math.abs(o.z - o.atZ) < 0.03)) { o.atX = o.x; o.atZ = o.z; moved = true; }
    }
    return moved;
  }
  function update(dt, yaw, goal) {
    wait += dt;
    if (wait < 0.0325 && dt) { return; }
    const step = wait;
    wait = 0;
    prepare();
    if (!width) { measure(); }
    if (!chart || !width) { return; }
    world.read(things);
    let moving = changed(yaw, goal);
    for (let i = 0; i < things.count; i++) { // whoever joins grows in
      const o = things.people[i];
      if (o.who !== o.sub) { o.who = o.sub; o.grown = still() ? 1 : 0; }
      if (o.grown < 1) { o.grown = Math.min(1, o.grown + step / 0.4); moving = true; }
    }
    // what is still on its way: the turn, the wider view of a drive
    const want = world.angle + chart.turn - yaw;
    if (heading === null || still()) { heading = want; ease = Number(things.driving); }
    const off = wrap(want - heading), wide = Number(things.driving) - ease;
    heading += Math.abs(off) < 0.002 ? off : off * (1 - Math.exp(-step * 16));
    ease += Math.abs(wide) < 0.002 ? wide : wide * (1 - Math.exp(-step * 2.2));
    if (!moving && !off && !wide) { return; }
    if (world.course.path !== course) { course = world.course.path; route = smooth(course); }
    goalNow = goal;
    dirty = false;
    draw();
  }
  // The search steps from metre to metre. The mean of neighbours takes its corners off.
  function smooth(path) {
    if (!path || path.length < 2) { return []; }
    const out = path.map((o) => ({ x: o.x, z: o.z }));
    for (let n = 0; n < 3; n++) {
      for (let i = 1; i < out.length - 1; i++) {
        out[i].x = (out[i - 1].x + 2 * out[i].x + out[i + 1].x) / 4;
        out[i].z = (out[i - 1].z + 2 * out[i].z + out[i + 1].z) / 4;
      }
    }
    return out;
  }

  const me = { x: 0, z: 0, sx: 0, sy: 0 };
  const self = { x: 0, y: 0, r: 10, w: 0, h: 0 }; // no name is written over the walker
  function draw() {
    if (devicePixelRatio !== dpr || canvas.width !== Math.round(full * devicePixelRatio)) {
      dpr = devicePixelRatio;
      canvas.width = canvas.height = Math.round(full * dpr);
      canvas.style.width = canvas.style.height = full + "px";
    }
    const k = large || width > small + 0.5 ? clamp((width - small) / Math.max(1, (large ? full : largestWas) - small), 0, 1) : 0;
    if (large) { largestWas = full; }
    fromWorld(things.x, things.z, me);
    // the small view: the walker a little below the middle, more room ahead
    const s0 = small / (100 + 110 * ease) * near, y0 = 0.62;
    if (large && follow) { middle.x = me.x; middle.z = me.z; }
    const [least, most] = limits();
    if (large) { scale = clamp(scale, least, most); hold(); }
    const s = k ? Math.exp(Math.log(s0) * (1 - k) + Math.log(scale) * k) : s0;
    const sx = width / 2 + k * (me.x - middle.x) * s, sy = width * (y0 + (0.5 - y0) * k) + k * (me.z - middle.z) * s;
    aim(view, me.x, me.z, sx, sy, s, wrap(heading) * (1 - k));
    turned = wrap(heading) * (1 - k);
    me.sx = sx; me.sy = sy;

    const inset = (full - width) / 2;
    let only = 0;
    if (k === 1) { only = sharpen(middle.x, middle.z, full / s / 2); }
    else if (!k) { only = sharpen(me.x, me.z, 0.8 * small / s); }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = TONES.beyond;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const sharp = view.scale * dpr > whole.scale * 1.05;
    ctx.imageSmoothingQuality = sharp ? "low" : "high"; // a tile is near its own size
    for (let i = -1; i < (sharp ? tiles.length : 0); i++) {
      const from = i < 0 ? whole : tiles[i], half = from.canvas.width / 2 / from.scale;
      if (only && from.scale !== only) { continue; }
      toScreen(view, from.x + half, from.z + half, p);
      const out = width / 2 + 1.42 * half * view.scale;
      if (i >= 0 && Math.max(Math.abs(p.x - width / 2), Math.abs(p.y - width / 2)) > out) { continue; }
      const c = view.cos / from.scale * dpr, n = view.sin / from.scale * dpr;
      toScreen(view, from.x, from.z, p);
      ctx.setTransform(c, -n, n, c, (inset + p.x) * dpr, (inset + p.y) * dpr);
      ctx.drawImage(from.canvas, 0, 0);
    }
    ctx.setTransform(dpr, 0, 0, dpr, inset * dpr, inset * dpr);
    marks(k);
    card.classList.add("is-drawn");
  }
  let largestWas = 1;
  // the larger map stops at the edge of what is drawn
  function hold() {
    const half = full / scale / 2, [x0, z0, x1, z1] = chart.box;
    middle.x = x1 - x0 < 2 * half ? (x0 + x1) / 2 : clamp(middle.x, x0 + half, x1 - half);
    middle.z = z1 - z0 < 2 * half ? (z0 + z1) / 2 : clamp(middle.z, z0 + half, z1 - half);
  }

  function marks(k) {
    const big = k > 0.5, r = big ? 11 : Math.max(7.5, small * 0.045);
    labels.length = 0;
    if (k > 0) { ctx.globalAlpha = k; vehicles(); ctx.globalAlpha = 1; }
    if (stops.length === 2) {
      ctx.beginPath();
      place(stops[0], p); ctx.moveTo(p.x, p.y);
      place(stops[1], p); ctx.lineTo(p.x, p.y);
      ctx.strokeStyle = "#113f43"; ctx.lineWidth = 3; ctx.stroke();
      ctx.strokeStyle = "#84e3c5"; ctx.lineWidth = 1.4; ctx.stroke();
    }
    trail();
    cone(k);
    for (const o of stops) {
      place(o, p);
      if (p.x < -r || p.y < -r || p.x > width + r || p.y > width + r) { continue; }
      // Leave the title strip free even with the entire route on the card.
      const y = big ? p.y + (p.y > 7 * r ? -3.1 : 3.1) * r : p.y + (p.y > 4 * r ? -2.3 : 2.3) * r;
      ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x, y); ctx.strokeStyle = INK; ctx.stroke();
      chip("cable", p.x, y, r, isGoal(o));
      if (big) { tag(o, p.x, y, r, 0, o.stopName, o.kind); }
      else {
        ctx.font = "600 11px " + FONT; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.lineWidth = 3; ctx.strokeStyle = INK; ctx.fillStyle = CREAM;
        const x = clamp(p.x, 32, width - 32), label = clamp(y + (y > p.y ? 16 : -16), 9, width - 10);
        ctx.strokeText(o.stopName, x, label); ctx.fillText(o.stopName, x, label);
      }
    }
    // where things are: the two halls always, on the larger map also the nearest of the others
    for (const o of chart.items) { if (o.kind === "library" || o.kind === "clock" || o.kind === "palace") { landmark(o, r, k); } }
    if (k > 0) {
      for (const kind of ["shop", "coffee", "car", "bike"]) {
        const o = nearest(kind);
        if (o) { landmark(o, r - 1, k); }
      }
      landmark(chart.home, r - 1, k);
    }
    for (const pl of chart.places || []) {
      toScreen(view, pl.x, pl.z, p);
      const onCard = p.x >= -r && p.y >= -r && p.x <= width + r && p.y <= width + r;
      if (onCard) {
        chip(pl.kind, p.x, p.y, r, false);
        if (k > 0) { tag(pl, p.x, p.y, r, 0, t(pl.name), "way:" + pl.id); }
      } else if (k > 0) {
        pin(p.x, p.y, width / 2, width / 2, width, r + 6, 18, edge);
        ctx.save();
        ctx.translate(edge.x, edge.y); ctx.rotate(edge.angle);
        ctx.beginPath(); ctx.moveTo(r + 5, 0); ctx.lineTo(r - 1, -4); ctx.lineTo(r - 1, 4); ctx.closePath();
        ctx.fillStyle = CREAM; ctx.fill();
        ctx.restore();
        chip(pl.kind, edge.x, edge.y, r - 1, false);
        tag(pl, edge.x, edge.y, r - 1, 0, t(pl.name), "way:" + pl.id);
      }
    }
    for (let i = 0; i < things.count; i++) { person(things.people[i], k); }
    destination(r, k);
    for (const o of [world.personal, world.bicycle]) {
      if (!o || o.riding || o.body?.driven) { continue; }
      place(o, p);
      const dy = p.y > 3 * r ? -2.6 * r : 2.6 * r;
      ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x, p.y + dy);
      ctx.strokeStyle = ACCENT; ctx.lineWidth = 2; ctx.stroke();
      chip(o.kind, p.x, p.y + dy, r, true);
      const name = o.kind === "bike" ? "real.roam.myBike" : "real.roam.mine";
      if (big) { tag(o, p.x, p.y + dy, r, 0, t(name), o.kind); }
    }
    walker(big);
    north(k);
    if (k > 0) {
      self.x = me.sx; self.y = me.sy;
      labels.push(self);
      ctx.globalAlpha = clamp(k * 2 - 1, 0, 1);
      write(); ruler();
      ctx.globalAlpha = 1;
    }
  }
  const isGoal = (o) => world.course.to === o;
  function nearest(kind) {
    let best = null, least = Infinity;
    turnBack(things.x, things.z, world.angle, q);
    const x = q.x + chart.x, z = q.z + chart.z; // the walker in the site's metres
    for (const o of chart.items) {
      const d = o !== world.personal && o !== world.bicycle && o.kind === kind ? Math.hypot(o.x - x, o.z - z) : Infinity;
      if (d < least) { least = d; best = o; }
    }
    return best;
  }
  function tag(o, x, y, r, rank, text, goal) {
    const whose = o.sub ?? o; // a person's place in the list may change
    let a = names.get(whose);
    if (!a || a.raw !== text) {
      ctx.font = "600 12px " + FONT;
      const short = text.length > 22 ? text.slice(0, 21) + "…" : text;
      names.set(whose, a = { raw: text, text: short, w: ctx.measureText(short).width, h: 15, side: a?.side ?? 0, shown: false });
    }
    a.x = x; a.y = y; a.r = r; a.goal = goal; a.lit = isGoal(o) || (o.sub && world.course.to?.sub === o.sub);
    a.rank = a.lit ? 0 : rank;
    labels.push(a);
  }
  function chip(kind, x, y, r, lit) {
    ctx.beginPath(); ctx.arc(x, y, r + 1.5, 0, TAU);
    ctx.fillStyle = "rgba(10,18,26,.55)"; ctx.fill();
    ctx.beginPath(); ctx.arc(x, y, r, 0, TAU);
    ctx.fillStyle = lit ? ACCENT : CREAM; ctx.fill();
    ctx.save();
    ctx.translate(x, y);
    const s = r * 0.62;
    ctx.scale(s, s);
    ctx.beginPath();
    GLYPHS[kind](ctx);
    ctx.lineWidth = Math.max(1.15, r * 0.13) / s;
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.strokeStyle = INK;
    ctx.stroke();
    ctx.restore();
  }
  function landmark(o, r, k) {
    const lit = isGoal(o);
    if (lit && k < 1) { return; } // drawn last, or pinned to the rim
    place(o, p);
    if (p.x < -r || p.y < -r || p.x > width + r || p.y > width + r) { return; }
    const hallmark = o.kind === "library" || o.kind === "clock" || o.kind === "palace";
    if (!hallmark) { ctx.globalAlpha = k; }
    chip(o.kind, p.x, p.y, r, lit);
    ctx.globalAlpha = 1;
    if (k > 0) { tag(o, p.x, p.y, r, 1, t("real.city." + (o.kind === "home" && world.goals ? "start" : o.kind)), o.kind); }
  }
  function vehicles() {
    const a = view.scale;
    function vehicle(o, paint) {
      place(o, p);
      if (p.x < -8 || p.y < -8 || p.x > width + 8 || p.y > width + 8) { return; }
      if (o.kind === "bike") {
        if (!o.riding) { chip("bike", p.x, p.y, 7.5); }
        return;
      }
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(chart.turn - o.yaw - turned);
      ctx.fillStyle = paint;
      ctx.beginPath(); ctx.roundRect(-2.1 * a, -0.92 * a, 4.2 * a, 1.84 * a, 0.6 * a); ctx.fill();
      ctx.restore();
    }
    for (const o of chart.items) {
      if (!o.path && (o.kind === "car" || (o.kind === "bike" && o !== world.bicycle))) {
        vehicle(o, "rgba(226,233,238,.5)");
      }
    }
    if (!world.life) { return; }
    for (const o of world.life.cars) { if (!o.away) { vehicle(o, "rgba(255,245,207,.88)"); } }
    ctx.fillStyle = "rgba(42,46,52,.66)";
    ctx.beginPath();
    const r = Math.max(0.85, 0.34 * a);
    for (const o of world.life.walkers) {
      place(o, p);
      if (p.x < -r || p.y < -r || p.x > width + r || p.y > width + r) { continue; }
      ctx.moveTo(p.x + r, p.y);
      ctx.arc(p.x, p.y, r, 0, 2 * Math.PI);
    }
    ctx.fill();
  }
  function trail() {
    if (route.length < 2) { return; }
    // from the walker's own place, past the part already behind
    let first = 0, least = Infinity;
    for (let i = 0; i < route.length; i++) {
      fromSite(route[i].x, route[i].z, q);
      const d = Math.hypot(q.x - me.x, q.z - me.z);
      if (d < least) { least = d; first = i; }
    }
    ctx.beginPath();
    ctx.moveTo(me.sx, me.sy);
    for (let i = first + 2; i < route.length; i++) { place(route[i], p); ctx.lineTo(p.x, p.y); }
    if (world.course.to) { place(world.course.to, p); ctx.lineTo(p.x, p.y); }
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.strokeStyle = "rgba(24,20,8,.5)"; ctx.lineWidth = 5.5; ctx.stroke();
    ctx.strokeStyle = ACCENT; ctx.lineWidth = 3; ctx.stroke();
  }
  let beam = null;
  function cone(k) {
    if (!beam) {
      beam = ctx.createRadialGradient(0, 0, 4, 0, 0, 46);
      beam.addColorStop(0, "rgba(255,255,255,.7)"); beam.addColorStop(1, "rgba(255,255,255,0)");
    }
    ctx.save();
    ctx.translate(me.sx, me.sy);
    ctx.rotate(wrap(heading) - turned); // straight up on the turning map
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.arc(0, 0, 46, -Math.PI / 2 - 0.5, -Math.PI / 2 + 0.5); ctx.closePath();
    ctx.fillStyle = beam;
    ctx.fill();
    ctx.restore();
  }
  function person(o, k) {
    fromWorld(o.x, o.z, q);
    toScreen(view, q.x, q.z, p);
    if (p.x < -6 || p.y < -6 || p.x > width + 6 || p.y > width + 6) { return; }
    const r = (o.pet ? 2.4 : 3.5) + k * 1.2, a = o.grown;
    ctx.beginPath(); ctx.arc(p.x, p.y, (r + 1.4) * a, 0, TAU); ctx.fillStyle = INK; ctx.fill();
    ctx.beginPath(); ctx.arc(p.x, p.y, (r + 0.6) * a, 0, TAU); ctx.fillStyle = CREAM; ctx.fill();
    ctx.beginPath(); ctx.arc(p.x, p.y, (r - 0.5) * a, 0, TAU); ctx.fillStyle = o.hue || "#7fb6c4"; ctx.fill();
    if (k > 0) { tag(o, p.x, p.y, r, 2, o.name || "", o.pet ? null : "person:" + o.id); }
  }
  function destination(r, k) {
    const o = world.course.to;
    if (!o) { return; }
    place(o, p);
    pin(p.x, p.y, k ? clamp(me.sx, r, width - r) : me.sx, k ? clamp(me.sy, r, width - r) : me.sy, width, r + 5, 18, edge);
    const { x, y } = edge;
    if (edge.off) { // it lies that way
      ctx.save();
      ctx.translate(x, y); ctx.rotate(edge.angle);
      ctx.beginPath(); ctx.moveTo(r + 5.5, 0); ctx.lineTo(r - 1, -4.5); ctx.lineTo(r - 1, 4.5); ctx.closePath();
      ctx.fillStyle = ACCENT; ctx.fill();
      ctx.restore();
    }
    if (!edge.off && (o === world.personal || o === world.bicycle || o.kind === "cable")) { return; }
    if (o.kind === "person" && !edge.off) {
      ctx.beginPath(); ctx.arc(x, y, 7 + k * 1.2, 0, TAU); ctx.strokeStyle = ACCENT; ctx.lineWidth = 2.4; ctx.stroke();
    } else { chip(GLYPHS[o.kind] ? o.kind : "person", x, y, r, true); }
  }
  function walker(big) {
    const a = big ? 1.15 : small < 160 ? 0.85 : 1;
    if (things.cycling) { chip("bike", me.sx, me.sy + 14, 9 * a, true); }
    ctx.save();
    ctx.translate(me.sx, me.sy);
    // a yaw of 0 looks along the world's +z, which is down on the turned map
    ctx.rotate(Math.PI - (things.yaw - world.angle - chart.turn) - turned);
    ctx.scale(a, a);
    ctx.shadowColor = "rgba(4,10,16,.6)"; ctx.shadowBlur = 5 * dpr; ctx.shadowOffsetY = dpr;
    ctx.beginPath();
    if (things.driving) { ctx.roundRect(-4.6, -8.5, 9.2, 17, 3.4); }
    else { ctx.moveTo(0, -9.5); ctx.lineTo(7, 7.2); ctx.quadraticCurveTo(0, 2.6, -7, 7.2); ctx.closePath(); }
    ctx.lineJoin = "round";
    ctx.strokeStyle = INK; ctx.lineWidth = 3; ctx.stroke();
    ctx.shadowColor = "transparent";
    ctx.fillStyle = "#fff"; ctx.fill();
    if (things.driving) {
      ctx.fillStyle = INK;
      ctx.beginPath(); ctx.roundRect(-3.1, -4.4, 6.2, 3.2, 1); ctx.roundRect(-3.1, 3.6, 6.2, 2.2, 0.8); ctx.fill();
    }
    ctx.restore();
  }
  function north(k) {
    const up = -turned - Math.PI / 2;
    const half = width / 2;
    pin(half + Math.cos(up) * width, half + Math.sin(up) * width, half, half, width, 13, 18, edge);
    ctx.globalAlpha = 1 - k;
    ctx.beginPath(); ctx.arc(edge.x, edge.y, 7.5, 0, TAU); ctx.fillStyle = "rgba(13,22,32,.82)"; ctx.fill();
    ctx.font = "700 9.5px " + FONT;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillStyle = CREAM;
    ctx.fillText("N", edge.x, edge.y + 0.5);
    ctx.globalAlpha = 1;
  }
  function write() {
    spread(labels, width);
    ctx.font = "600 12px " + FONT;
    ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    for (const a of labels) {
      if (!a.shown) { continue; }
      ctx.strokeStyle = "rgba(13,22,32,.85)"; ctx.lineWidth = 3.4;
      ctx.strokeText(a.text, a.left, a.top + a.h / 2);
      ctx.fillStyle = a.lit ? ACCENT : a.rank === 2 ? "#e9eef1" : CREAM;
      ctx.fillText(a.text, a.left, a.top + a.h / 2);
    }
  }
  const LENGTHS = [5, 10, 20, 50, 100, 200, 500];
  function ruler() {
    let metres = LENGTHS[0];
    for (const m of LENGTHS) { if (m * scale <= 110) { metres = m; } }
    const x = 16, y = width - 16, w = metres * scale;
    ctx.beginPath(); ctx.moveTo(x, y - 5); ctx.lineTo(x, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y - 5);
    ctx.lineCap = "round";
    ctx.strokeStyle = "rgba(13,22,32,.8)"; ctx.lineWidth = 4; ctx.stroke();
    ctx.strokeStyle = CREAM; ctx.lineWidth = 1.6; ctx.stroke();
    ctx.font = "600 11px " + FONT;
    ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
    ctx.strokeStyle = "rgba(13,22,32,.85)"; ctx.lineWidth = 3.2;
    ctx.strokeText(metres + " m", x + 5, y - 6);
    ctx.fillStyle = CREAM;
    ctx.fillText(metres + " m", x + 5, y - 6);
  }

  /* the pointer: nothing on the card reaches the camera under it */
  const contacts = new Map();
  let slid = false, beside = null;
  function cancel() {
    contacts.clear();
    beside = null;
    slid = false;
  }
  function zoom(by, centre) {
    if (!chart) { return; }
    if (!large) { near = clamp(near * by, 0.5, 2.6); }
    else {
      const next = clamp(scale * by, ...limits());
      if (!follow) {
        middle.x += (centre.x - full / 2) * (1 / scale - 1 / next);
        middle.z += (centre.y - full / 2) * (1 / scale - 1 / next);
      }
      scale = next;
    }
    dirty = true;
  }
  const spot = ev => walkPoint(ev, canvas);
  function under(x, y) {
    let best = null, least = surface.closest(".is-handheld") ? 18 : 14;
    for (const a of labels) {
      if (!a.goal) { continue; }
      const named = a.shown && x > a.left - 2 && x < a.left + a.w + 2 && y > a.top - 1 && y < a.top + a.h + 1;
      const d = named ? 0 : Math.hypot(a.x - x, a.y - y) - a.r;
      if (d < least) { least = d; best = a; }
    }
    return best;
  }
  card.addEventListener("pointerdown", (ev) => {
    ev.stopPropagation();
    if (contacts.size >= 2 || ev.target === close) { return; }
    slid = contacts.size > 0;
    contacts.set(ev.pointerId, spot(ev));
    if (large && ev.target === canvas) { canvas.setPointerCapture(ev.pointerId); }
  });
  card.addEventListener("pointermove", (ev) => {
    const drag = contacts.get(ev.pointerId);
    if (!drag) {
      if (large && ev.target === canvas) { const p = spot(ev); canvas.classList.toggle("is-over", Boolean(under(p.x, p.y))); }
      return;
    }
    const { x, y } = spot(ev);
    const dx = x - drag.x, dy = y - drag.y;
    if (!slid && Math.hypot(dx, dy) < 5) { return; }
    slid = true;
    if (contacts.size === 2) {
      const [a, b] = contacts.values();
      const other = a === drag ? b : a;
      const gap = (x, y) => Math.max(1, Math.hypot(x - other.x, y - other.y));
      zoom(gap(x, y) / gap(drag.x, drag.y), {
        x: (x + other.x) / 2, y: (y + other.y) / 2,
      });
    } else if (large) {
      follow = false;
      middle.x -= dx / scale; middle.z -= dy / scale;
      dirty = true;
    }
    drag.x = x; drag.y = y;
  });
  card.addEventListener("pointerup", (ev) => {
    if (contacts.delete(ev.pointerId) && large && !slid && ev.target === canvas) {
      const p = spot(ev);
      const a = under(p.x, p.y);
      if (a) {
        const wayPlace = typeof a.goal === "string" && a.goal.startsWith("way:")
          ? chart.places?.find((pl) => "way:" + pl.id === a.goal) : null;
        if (wayPlace) {
          follow = false;
          middle.x = (me.x + wayPlace.x) / 2;
          middle.z = (me.z + wayPlace.z) / 2;
          const span = Math.max(Math.abs(me.x - wayPlace.x), Math.abs(me.z - wayPlace.z)) * 1.28 + 90;
          scale = clamp(full / span, ...limits());
          dirty = true;
        } else {
          choose(a.goal, a.text);
          dirty = true;
        }
      }
    }
    focus();
  });
  for (const name of ["pointercancel", "lostpointercapture"]) {
    card.addEventListener(name, (ev) => contacts.delete(ev.pointerId));
  }
  open.addEventListener("click", () => { if (!slid) { toggle(true); } slid = false; });
  close.addEventListener("click", () => toggle(false));
  card.addEventListener("wheel", (ev) => {
    ev.stopPropagation();
    if (ev.ctrlKey || !chart) { return; }
    ev.preventDefault();
    zoom(Math.exp(-clamp(ev.deltaY * (ev.deltaMode ? 16 : 1), -120, 120) * 0.0022), spot(ev));
  }, { passive: false });
  // a click beside the larger map puts it away; a drag there still turns the camera
  const events = new AbortController();
  // a press on the card let go of elsewhere is over too, and no click follows it
  window.addEventListener("pointerup", (ev) => {
    if (!card.contains(ev.target) && contacts.delete(ev.pointerId) && !contacts.size) {
      slid = false;
    }
  }, { capture: true, signal: events.signal });
  surface.addEventListener("pointerdown", (ev) => {
    if (large && !ev.target.closest("button,select,.roam-card")) {
      beside = { id: ev.pointerId, ...walkPoint(ev, surface) };
    }
  }, { signal: events.signal });
  surface.addEventListener("pointerup", (ev) => {
    if (!beside || beside.id !== ev.pointerId) { return; }
    const { x, y } = walkPoint(ev, surface);
    if (Math.hypot(x - beside.x, y - beside.y) < 5) { toggle(false); }
    beside = null;
  }, { signal: events.signal });

  label();
  return {
    update, toggle, label, cancel,
    get large() { return large; },
    // the walk is over: the card fades with the surface as it is, only its sharp ground goes
    rest() {
      tiles = []; wanted = [];
      if (tiling) { never(tiling); tiling = 0; }
    },
    // a walk begins: the small card at once
    reset() {
      world.overview = false;
      card.classList.add("is-still");
      if (large) { large = false; card.classList.remove("is-large"); card.style.width = card.style.height = ""; card.removeAttribute("role"); card.removeAttribute("aria-label"); }
      card.classList.remove("is-moving");
      full = width = 0;
      heading = null;
      near = 1;
      cancel();
      for (const o of things.people) { o.who = null; }
    },
    dispose() {
      watch.disconnect();
      panels.disconnect();
      events.abort();
      if (job) { never(job); }
      if (tiling) { never(tiling); }
      card.remove();
    },
  };
}
