/* The road network of a place whose streets are known. Whatever its shape, a lane keeps the kerbs,
   fronts and squares on its right: it is the outline of the roadway at one distance from them, so it
   follows a street, turns into the next one and comes back on the other side. Outlines at two
   distances never meet. A wide road holds two or three of them side by side.

   network({ box, streets, clear, seen }) → { lanes, bays, mouths }. All in the survey's metres: box
     [x0, z0, x1, z1] is where people walk, streets [[width, x, z, x, z, ...], ...] the middle lines of
     the streets, clear(x, z, r) whether a circle has room, seen(x, z) whether a place beyond the box is
     in sight.
   lanes: [{points, rank, away}], closed rows of [x, z] a metre apart, in the direction of travel. rank 0
     is the lane at the kerb. away[i]: beyond the box, where cars drive unseen: round to the next street
     that leads back, or to a place to turn.
   bays: where cars can park between a front and the lanes, [{x, z, yaw}].
   mouths: where lanes leave the box, [{x, z, nx, nz, half}]: the middle on its edge, the way out, half the width.
   roadway(streets, x0, z0, step, w, h) → which cells of such a grid are road.
   curve({points, rank, away}) → the lane as cars drive it: {at(s), beside(x, z, out, within), length,
     x, z, wide} as of real-life.js lane(), with its rank and away(s). `beside` looks no farther than
     `within`: out.off is then at least so much, and out.s unknown.
   links(lanes, clear) → the ways from one lane to another, {way, long, from, begin, lane, to, cuts}: rows
     of poses STEP apart, `long` metres, the lane and the place where they leave it, the lane they lead to
     and where they reach it, and the stretches of lanes they sweep.
     turns(lane, s): {on, left, right} that begin there, as far as there are any.
     side(lane, s, d): to the lanes next to it. over(lane, s, d, on): round something that stands in the
     way and back into the same lane. */
import { finish } from "./real-grow.js";
import { CAR } from "./real-cars.js";

const { min, max, abs, hypot, floor, ceil, round, sqrt, atan2, sin, cos, PI } = Math;

const KEEP = 1.9;    // m from a front or a kerb to the ground for the middle of a car
const RIM = 1;       // m inside of that ground runs the nearest lane
const POST = 0.8;    // m from the room round a trunk or a post
const ROOM = 1.3;    // m round the middle of a car that every place of a lane has: its corners in a bend, too
const ASIDE = [3.4, 7];   // m at most that a lane swerves for a post, and for more than one
const SWERVE = [9, 16];  // m before and after it
const PASS = 2.4;    // m at least between the middles of two lanes
const LANE = 2.8;    // m between two lanes of one direction
const TURN = [6.5, 5]; // m: half the ground on which a lane turns round, at the kerb and further in
const PAIR = 2.2;    // m: half the ground on which one lane passes another
const BEND = 5;      // m: a car turns no sharper
const THING = 40;    // m²: less is a trunk, a post or a parked trailer, not a wall
const VERGE = 5.5;   // m from the edge of a roadway to the kerb: parked cars, a bus lane
const SHORTEST = 90; // m of lane
const LOOP = 200;    // m of one that stays in the box, and of one further in that goes on beyond it
const RANKS = 3;
const OUT = 30;      // m that the lanes go on beyond the box
const BASIN = 11.5;  // m: the room to turn round there
const SIDE = 2.5;    // m from a front to the middle of a parked car
const STRIP = 2.5;   // m that parked cars take from a road
// m: half the ground for the lanes of a road where parked cars cost none of them, from and to (0: any more)
const PARKING = [[4.4, 5.1], [6.2, 0]];

// The squared distance of every cell to the nearest one outside of the mask.
function* squared(mask, w, h) {
  const near = new Float32Array(w * h), out = new Float32Array(w * h), far = w + h;
  yield;
  for (let k = 0; k < near.length; k++) { near[k] = mask[k] ? (k < w ? far : min(far, near[k - w] + 1)) : 0; }
  yield;
  for (let k = near.length - w - 1; k >= 0; k--) { near[k] = min(near[k], near[k + w] + 1); }
  const low = new Int32Array(w), from = new Float32Array(w + 1);
  for (let row = 0; row < near.length; row += w) {
    if (row % (w * 16) === 0) { yield; }
    let k = 0;
    low[0] = 0; from[0] = -Infinity; from[1] = Infinity;
    for (let q = 1; q < w; q++) {
      const f = near[row + q] ** 2 + q * q;
      let s;
      for (; ; k--) {
        const p = low[k];
        s = (f - near[row + p] ** 2 - p * p) / (2 * (q - p));
        if (s > from[k]) { break; }
      }
      k++;
      low[k] = q; from[k] = s; from[k + 1] = Infinity;
    }
    k = 0;
    for (let q = 0; q < w; q++) {
      while (from[k + 1] < q) { k++; }
      out[row + q] = (q - low[k]) ** 2 + near[row + low[k]] ** 2;
    }
  }
  return out;
}
function where(n, test) {
  const mask = new Uint8Array(n);
  for (let k = 0; k < n; k++) { mask[k] = test(k) ? 1 : 0; }
  return mask;
}
// The cells of a mask in connected pieces: which one each belongs to (-1: none), and how large they are.
function* pieces(mask, w, h) {
  const of = new Int32Array(mask.length).fill(-1), sizes = [], queue = new Int32Array(mask.length);
  for (let first = 0; first < mask.length; first++) {
    if (first % 8192 === 0) { yield; }
    if (!mask[first] || of[first] >= 0) { continue; }
    let a = 0, b = 1;
    queue[0] = first; of[first] = sizes.length;
    while (a < b) {
      if (a && a % 2048 === 0) { yield; }
      const k = queue[a++], i = k % w;
      for (const n of [i ? k - 1 : -1, i < w - 1 ? k + 1 : -1, k - w, k + w]) {
        if (n >= 0 && n < mask.length && mask[n] && of[n] < 0) { of[n] = sizes.length; queue[b++] = n; }
      }
    }
    sizes.push(b);
  }
  return { of, sizes };
}

function streetOf(row) {
  return Array.isArray(row[1])
    ? { width: row[0], way: row[1][0], count: row[1][1], line: row.slice(2) }
    : { width: row[0], way: 0, count: 0, line: row.slice(1) };
}

export function roadway(...args) {
  return finish(roadwaySteps(...args));
}

export function* roadwaySteps(streets, x0, z0, step, w, h) {
  const mask = new Uint8Array(w * h);
  for (const row of streets) {
    yield;
    const { width, line } = streetOf(row), r = width / 2 + VERGE;
    for (let i = 0; i + 3 < line.length; i += 2) {
      const [ax, az, bx, bz] = line.slice(i, i + 4), dx = bx - ax, dz = bz - az, long = dx * dx + dz * dz || 1;
      for (let v = max(0, floor((min(az, bz) - r - z0) / step)); v < min(h, (max(az, bz) + r - z0) / step); v++) {
        if (v % 32 === 0) { yield; }
        for (let u = max(0, floor((min(ax, bx) - r - x0) / step)); u < min(w, (max(ax, bx) + r - x0) / step); u++) {
          const x = x0 + (u + 0.5) * step - ax, z = z0 + (v + 0.5) * step - az;
          const t = max(0, min(1, (x * dx + z * dz) / long));
          if ((x - t * dx) ** 2 + (z - t * dz) ** 2 < r * r) { mask[v * w + u] = 1; }
        }
      }
    }
  }
  return mask;
}

export function network(options) {
  return finish(networkSteps(options));
}

export function* networkSteps({ box: [x0, z0, x1, z1], streets, clear, seen }) {
  const w = ceil(x1 - x0) + 2 * OUT, h = ceil(z1 - z0) + 2 * OUT, n = w * h;
  const left = x0 - OUT, top = z0 - OUT;
  function* grow(mask, r) {
    yield;
    const d = yield* squared(where(n, k => !mask[k]), w, h);
    return where(n, k => d[k] <= r * r);
  }
  function* shrink(mask, r) {
    const d = yield* squared(mask, w, h);
    return where(n, k => d[k] > r * r);
  }
  const within = new Uint8Array(n), road = yield* roadwaySteps(streets, left, top, 1, w, h);
  for (let k = 0; k < n; k++) {
    if (k % 128 === 0) { yield; }
    const u = k % w, v = floor(k / w), x = left + u + 0.5, z = top + v + 0.5;
    within[k] = x > x0 && x < x1 && z > z0 && z < z1 ? 1 : 0;
    // No post stands between four of these cells unseen. The edge itself is like the ground beside it.
    if (!road[k]) { continue; }
    road[k] = within[k] ? clear(max(x0 + 1, min(x1 - 1, x)), max(z0 + 1, min(z1 - 1, z)), 0.72)
      : u > 2 && v > 2 && u < w - 3 && v < h - 3 && !seen(x, z);
  }
  basins();
  yield;
  const bars = yield* pieces(where(n, k => !road[k]), w, h);
  yield;
  const barBox = Array.from({ length: bars.sizes.length }, () => [w, h, 0, 0]);
  for (let k = 0; k < n; k++) {
    if (k % 8192 === 0) { yield; }
    const id = bars.of[k];
    if (id < 0) { continue; }
    const u = k % w, v = floor(k / w), b = barBox[id];
    b[0] = min(b[0], u); b[1] = min(b[1], v); b[2] = max(b[2], u); b[3] = max(b[3], v);
  }
  const thing = where(n, k => {
    if (road[k]) { return false; }
    if (!within[k]) { return true; }
    const id = bars.of[k], b = barBox[id];
    return bars.sizes[id] < THING && (b[2] - b[0]) ** 2 + (b[3] - b[1]) ** 2 < 64;
  });
  yield;
  const wall = yield* squared(where(n, k => road[k] || thing[k]), w, h);

  // Room to turn at the end of every street that goes on past the grid.
  function basins() {
    const room = BASIN + 3, inside = (x, z) => x > left + room && z > top + room && x < left + w - room && z < top + h - room;
    for (const row of streets) {
      const { line } = streetOf(row);
      for (let i = 0; i + 3 < line.length; i += 2) {
        const [ax, az, bx, bz] = line.slice(i, i + 4);
        if (inside(ax, az) === inside(bx, bz)) { continue; }
        let [t0, t1] = inside(ax, az) ? [0, 1] : [1, 0];
        for (let turn = 0; turn < 12; turn++) {
          const t = (t0 + t1) / 2;
          if (inside(ax + t * (bx - ax), az + t * (bz - az))) { t0 = t; } else { t1 = t; }
        }
        const x = ax + t0 * (bx - ax) - left, z = az + t0 * (bz - az) - top;
        for (let v = floor(z - BASIN); v < z + BASIN; v++) {
          for (let u = floor(x - BASIN); u < x + BASIN; u++) {
            const k = v * w + u;
            if (!within[k] && hypot(u + 0.5 - x, v + 0.5 - z) < BASIN && !seen(left + u, top + v)) { road[k] = 1; }
          }
        }
      }
    }
  }

  // Where a road is wide enough to turn round, and what leads from one of these places to another.
  function* roads(region, turn) {
    const middle = yield* squared(region, w, h);
    const passed = yield* squared(where(n, k => middle[k] <= PAIR * PAIR), w, h);
    const wide = yield* squared(where(n, k => middle[k] <= turn * turn), w, h);
    const net = where(n, k => region[k] && wide[k] <= turn * turn);
    yield;
    const rest = (yield* pieces(where(n, k => !net[k] && region[k] && passed[k] <= PAIR * PAIR), w, h)).of;
    const beside = k => [k - 1, k + 1, k - w, k + w];
    const doors = (yield* pieces(yield* grow(where(n, k => rest[k] >= 0 && beside(k).some(q => net[q])), 1.5), w, h)).of;
    const ends = new Map(); // of each piece: its cells beside every place where it meets the net
    for (let k = 0; k < n; k++) {
      if (k % 8192 === 0) { yield; }
      if (rest[k] < 0 || !beside(k).some(q => net[q])) { continue; }
      const of = ends.get(rest[k]) || ends.set(rest[k], new Map()).get(rest[k]);
      of.set(doors[k], [...(of.get(doors[k]) || []), k]);
    }
    // The steps to every cell of a piece from the nearest one of a list.
    function walk(list, id) {
      const steps = new Map(list.map(k => [k, 0]));
      for (const k of steps.keys()) { for (const q of beside(k)) { if (rest[q] === id && !steps.has(q)) { steps.set(q, steps.get(k) + 1); } } }
      return steps;
    }
    // Without the mouths of streets that lead nowhere.
    for (const [id, of] of ends) {
      const walks = [...of.values()].map(door => [door, walk(door, id)]);
      walks.forEach(([door, from], i) => {
        for (const [, to] of walks.slice(0, i)) {
          const long = door.reduce((a, k) => min(a, to.get(k)), Infinity);
          for (const [k, d] of from) { if (d + to.get(k) < long + 12) { net[k] = 1; } }
        }
      });
    }
    return net;
  }

  const post = yield* squared(where(n, k => !thing[k]), w, h);
  const clean = where(n, k => post[k] > POST * POST);
  const inner = yield* shrink(within, 3); // at the edge itself there is no room to measure
  const free = (x, z) => !inner[floor(z) * w + floor(x)] || clear(left + x, top + z, ROOM);
  const placed = []; // the lanes that are done, which the next ones keep off
  const may = where(n, k => road[k] && clean[k] && wall[k] > 1.4 * 1.4);
  yield;
  const front = yield* squared(where(n, k => road[k] || thing[k] || !within[k]), w, h);
  const lanes = [];
  // A row of parked cars along a front, first on one side of a road, then on the other if there is room.
  let region = where(n, k => wall[k] > KEEP * KEEP), off = null; // off: from the lanes that are done
  const strip = new Uint8Array(n), near = (KEEP + STRIP) ** 2;
  for (const way of [1, -1]) {
    const middle = yield* squared(where(n, k => region[k] && clean[k]), w, h);
    const fits = [];
    for (const [a, b] of PARKING) {
      const first = yield* squared(where(n, k => middle[k] <= a * a), w, h);
      fits.push([first, b && (yield* squared(where(n, k => middle[k] <= b * b), w, h))]);
    }
    for (let k = 4 * w; k < n - 4 * w; k++) {
      if (k % 4096 === 0) { yield; }
      if (front[k] > near || way * (front[k + 4] - front[k - 4] + 0.4 * (front[k + 4 * w] - front[k - 4 * w])) <= 0) { continue; }
      if (PARKING.some(([a, b], i) => fits[i][0][k] <= a * a && (!b || fits[i][1][k] > b * b))) { strip[k] = 1; region[k] = 0; }
    }
    const rows = yield* pieces(strip, w, h);
    for (let k = 0; k < n; k++) { if (strip[k] && rows.sizes[rows.of[k]] < 16) { strip[k] = 0; region[k] = 1; } }
    // They leave where the road would be closed by them.
    function* open(mask) { return yield* grow(yield* shrink(mask, PAIR + 0.5), PAIR + 0.5); }
    const before = yield* open(where(n, k => (region[k] || strip[k]) && clean[k]));
    for (let turn = 0; turn < 4; turn++) {
      const after = yield* open(where(n, k => region[k] && clean[k]));
      const lost = yield* pieces(where(n, k => before[k] && !after[k] && !strip[k]), w, h);
      // Most cells have no component. Avoid looking up a negative array index.
      const back = yield* grow(where(n, k => lost.of[k] >= 0 && lost.sizes[lost.of[k]] > 3), 6);
      let changed = false;
      for (let k = 0; k < n; k++) {
        if (k % 16384 === 0) { yield; }
        if (strip[k] && back[k]) { strip[k] = 0; region[k] = 1; changed = true; }
      }
      if (!changed) { break; }
    }
  }
  // A lane at the kerb needs a road without trunks in it. Those further in may have a row of trees on their
  // left; where one of them stands in the way, it is taken for a wall and the lane is drawn again.
  for (let rank = 0; rank < RANKS; rank++) {
    const solid = where(n, k => !rank && !clean[k]);
    let found = [], inside;
    for (let turn = 0; turn < 6; turn++) {
      const net = yield* roads(where(n, k => region[k] && !solid[k]), TURN[min(rank, 1)]);
      for (let k = 0; k < n; k++) { net[k] &= clean[k]; }
      const parts = yield* pieces(net, w, h), holes = yield* pieces(where(n, k => !net[k]), w, h);
      // A yard among the houses is no part of the network. A trunk between two lanes gets none of its own.
      const most = parts.sizes.reduce((a, b) => max(a, b), 0), least = rank ? 300 : most / 2;
      if (!most) { found = []; break; }
      const whole = where(n, k => net[k] ? parts.sizes[parts.of[k]] >= least : holes.sizes[holes.of[k]] < 400);
      const deep = yield* squared(whole, w, h), beside = new Set();
      for (let k = 0; k < n; k++) { if (whole[k] && !net[k] && deep[k] < (RIM + ROOM + 0.5) ** 2) { beside.add(holes.of[k]); } }
      inside = yield* squared(where(n, k => whole[k] && !(beside.has(holes.of[k]) && !net[k])), w, h);
      const round = yield* shrink(yield* grow(where(n, k => inside[k] > RIM * RIM), BEND), BEND);
      const area = where(n, k => inside[k] > RIM * RIM || (round[k] && may[k]));
      const d = yield* squared(area, w, h), e = yield* squared(where(n, k => !area[k]), w, h);
      // One that goes round in the middle of a junction leads nowhere.
      const at = ([x, z]) => floor(z) * w + floor(x), long = ring => ring.filter(p => within[at(p)]).length;
      const field = new Float32Array(n);
      for (let k = 0; k < n; k++) { field[k] = sqrt(d[k]) - sqrt(e[k]); }
      found = [];
      for (const outline of yield* outlines(field, w, h)) {
        const ring = even(outline, 1), length = long(ring);
        if (length < LOOP && (rank || length === ring.length || ring.length < SHORTEST)) { continue; }
        const start = yield* soften(ring, 12);
        const line = yield* soften(start, 60, p => area[at(p)] && !(off?.[at(p)] < PASS ** 2));
        found.push(yield* ease(even(line, 1), p => may[at(p)]));
      }
      const met = new Set();
      for (const line of found) {
        yield;
        for (const [x, z] of line) {
          for (let v = -2; v < 3; v++) { for (let u = -2; u < 3; u++) {
            const k = floor(z + v) * w + floor(x + u);
            if (!clean[k] && !solid[k] && u * u + v * v < 3) { met.add(k); }
          } }
        }
      }
      if (!met.size) { break; }
      const blocks = yield* pieces(where(n, k => !clean[k]), w, h), hit = new Set([...met].map(k => blocks.of[k]));
      for (let k = 0; k < n; k++) { if (hit.has(blocks.of[k])) { solid[k] = 1; } }
    }
    for (const row of found) {
      const line = yield* swerve(row, free, placed);
      placed.push(line);
      lanes.push({ rank, points: line.map(([x, z]) => [left + x, top + z]),
        away: line.map(([x, z]) => !within[floor(z) * w + floor(x)]) });
    }
    if (!found.length) { break; }
    const line = new Uint8Array(n).fill(1);
    for (const row of placed) { for (const [x, z] of row) { line[floor(z) * w + floor(x)] = 0; } }
    off = yield* squared(line, w, h);
    region = where(n, k => inside[k] > LANE * LANE && off[k] > (LANE - RIM) ** 2);
  }

  if (lanes.length) { yield* strands(); }

  // Kerbside places on the straight parts of a front, and beside wide one-way strands.
  const bays = [], cell = (x, z) => floor(z) * w + floor(x);
  const used = new Uint8Array(n).fill(1);
  for (const { points } of lanes) { for (const [x, z] of points) { used[cell(x - left, z - top)] = 0; } }
  yield;
  const lane = yield* squared(used, w, h);
  const kerb = new Float32Array(n);
  for (let k = 0; k < n; k++) { kerb[k] = sqrt(front[k]) - SIDE; }
  for (const ring of yield* outlines(kerb, w, h)) {
    if (ring.length < SHORTEST) { continue; }
    const line = even(yield* soften(even(ring, 1), 30), 1), m = line.length;
    const way = i => { const a = line[(i + m - 3) % m], b = line[(i + 3) % m]; return atan2(b[1] - a[1], b[0] - a[0]); };
    let last = -9;
    for (let i = 5; i < m - 5; i++) {
      const [x, z] = line[i], a = way(i);
      if (i < last + 6 || abs(sin(way(i + 4) - way(i - 4))) > 0.24) { continue; }
      let fits = true;
      for (let u = -3; u <= 3; u++) {
        const k = cell(x + u * cos(a), z + u * sin(a));
        fits &&= road[k] && strip[k] && lane[k] > 2.2 * 2.2;
      }
      if (fits) { bays.push({ x: left + x, z: top + z, yaw: -a }); last = i; }
    }
  }
  for (const st of lanes) {
    if (!st.open) { continue; }
    const pts = st.points, m = pts.length;
    const way = i => {
      const a = pts[max(0, i - 3)], b = pts[min(m - 1, i + 3)];
      return atan2(b[1] - a[1], b[0] - a[0]);
    };
    let last = -9;
    for (let i = 9; i < m - 11; i++) {
      if (i < last + 8 || st.away[max(0, i - 7)] || st.away[i] || st.away[min(m - 1, i + 7)]) { continue; }
      const a = way(i);
      if (abs(sin(way(i + 4) - way(i - 4))) > 0.2) { continue; }
      const gx = pts[i][0] - left, gz = pts[i][1] - top;
      let placedBay = false;
      for (const side of [1, -1]) {
        for (const lat of [2.4, 2.75]) {
          const bx = gx - side * lat * sin(a), bz = gz + side * lat * cos(a);
          const px = left + bx, pz = top + bz;
          if (bays.some(q => hypot(q.x - px, q.z - pz) < 6.2)) { continue; }
          let fits = true;
          for (const u of [-2.8, -1.4, 0, 1.4, 2.8]) {
            const cx = bx + u * cos(a), cz = bz + u * sin(a), k = cell(cx, cz);
            if (!within[k] || !road[k] || lane[k] <= 2.25 * 2.25 || !clear(left + cx, top + cz, 1.12)) {
              fits = false; break;
            }
          }
          if (fits) { bays.push({ x: px, z: pz, yaw: -a }); last = i; placedBay = true; break; }
        }
        if (placedBay) { break; }
      }
    }
  }
  return { lanes, bays, mouths: openings() };

  // One-way streets wide enough for one car that have no closed lane yet.
  function* strands() {
    const inBox = (x, z, pad = 0) => x > x0 + pad && x < x1 - pad && z > z0 + pad && z < z1 - pad;
    const unseen = (x, z, pad = 5) => !inBox(x, z, -pad) &&
      x > left + 4 && x < left + w - 4 && z > top + 4 && z < top + h - 4 &&
      ![[0, 0], [2, 0], [-2, 0], [0, 2], [0, -2]].some(([u, v]) => seen(x + u, z + v));
    const covered = lanes.flatMap(({ points }) => points.map((p, i, arr) => {
      const a = arr[(i + arr.length - 1) % arr.length], b = arr[(i + 1) % arr.length];
      const l = hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return { x: p[0], z: p[1], tx: (b[0] - a[0]) / l, tz: (b[1] - a[1]) / l };
    }));
    // Only check the stretches within reach of the strand.
    const nearby = new Map();
    for (const p of covered) { put(nearby, tile(p.x, p.z, 12), p); }
    function nearLane(x, z, d, tx, tz) {
      for (let i = floor((x - d) / 12); i <= floor((x + d) / 12); i++) {
        for (let j = floor((z - d) / 12); j <= floor((z + d) / 12); j++) {
          for (const q of nearby.get(i + j * 65536) ?? []) {
            if (abs(q.x - x) < d && abs(q.z - z) < d && hypot(q.x - x, q.z - z) < d &&
                (tx === undefined || abs(q.tx * tx + q.tz * tz) > 0.72)) { return true; }
          }
        }
      }
      return false;
    }
    const pieces = [];
    for (const row of streets) {
      yield;
      const { width, way, line } = streetOf(row);
      if (!way || line.length < 4) { continue; }
      const pts = [];
      for (let i = 0; i + 1 < line.length; i += 2) { pts.push([line[i], line[i + 1]]); }
      if (way < 0) { pts.reverse(); }
      const reach = width + 5;
      let nIn = 0, nCov = 0;
      for (let i = 0; i + 1 < pts.length; i++) {
        const a = pts[i], b = pts[i + 1], len = hypot(b[0] - a[0], b[1] - a[1]);
        const tx = (b[0] - a[0]) / (len || 1), tz = (b[1] - a[1]) / (len || 1);
        for (let m = 0.5; m < len; m += 1) {
          const u = a[0] + tx * m, v = a[1] + tz * m;
          if (!inBox(u, v)) { continue; }
          nIn++;
          if (nearLane(u, v, reach, tx, tz)) { nCov++; }
        }
      }
      if (!nIn || nCov < nIn * 0.5) { pieces.push({ width, pts }); }
    }
    // Chain contiguous pieces that share one direction without branching.
    for (let more = true; more;) {
      more = false;
      for (let i = 0; i < pieces.length; i++) {
        const a = pieces[i], end = a.pts.at(-1), prev = a.pts.at(-2);
        const ax = end[0] - prev[0], az = end[1] - prev[1], al = hypot(ax, az) || 1;
        const outs = pieces.filter((b, j) => j !== i && hypot(b.pts[0][0] - end[0], b.pts[0][1] - end[1]) < 0.6);
        const ins = pieces.filter((b, j) => j !== i && hypot(b.pts.at(-1)[0] - end[0], b.pts.at(-1)[1] - end[1]) < 0.6);
        if (outs.length !== 1 || ins.length) { continue; }
        const b = outs[0], bx = b.pts[1][0] - b.pts[0][0], bz = b.pts[1][1] - b.pts[0][1], bl = hypot(bx, bz) || 1;
        if ((ax * bx + az * bz) / (al * bl) < 0.35) { continue; }
        a.pts = [...a.pts, ...b.pts.slice(1)];
        a.width = max(a.width, b.width);
        pieces.splice(pieces.indexOf(b), 1);
        more = true;
        break;
      }
    }

    const baseCurves = lanes.map(curve);
    const baseMarks = new Map();
    for (const c of baseCurves) {
      for (let s = 0; s < c.length - 1; s += 3) {
        const p = c.at(s);
        put(baseMarks, tile(p.x, p.z, 8), { lane: c, s, ...p });
      }
    }
    const validTurn = (a, b, out = false) => {
      const reach = 0.39 * hypot(b.x - a.x, b.z - a.z), pts = [];
      const c = [a.x + reach * cos(a.yaw), a.z - reach * sin(a.yaw)], d = [b.x - reach * cos(b.yaw), b.z + reach * sin(b.yaw)];
      for (let i = 0; i <= 48; i++) {
        const t = i / 48, u = 1 - t, [p, q, r, s] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
        pts.push([p * a.x + q * c[0] + r * d[0] + s * b.x, p * a.z + q * c[1] + r * d[1] + s * b.z]);
      }
      return makeRow(pts, a.yaw, b.yaw, out ? (x, z) => !seen(x, z) && !inBox(x, z, -1.5) : (x, z, r) => clear(x, z, r));
    };
    const poseOf = (pts, i) => {
      const a = pts[max(0, i - 1)], b = pts[min(pts.length - 1, i + 1)];
      return { x: pts[i][0], z: pts[i][1], yaw: atan2(a[1] - b[1], b[0] - a[0]) };
    };
    const nearMarks = (x, z) => {
      const list = [];
      for (let i = -4; i <= 4; i++) {
        for (let j = -4; j <= 4; j++) { list.push(...(baseMarks.get(tile(x + 8 * i, z + 8 * j, 8)) ?? [])); }
      }
      return list;
    };
    const fitsTurn = (from, to) => {
      const c = cos(from.yaw), d = sin(from.yaw), x = to.x - from.x, z = to.z - from.z;
      const u = x * c - z * d, v = x * d + z * c, t = turned(from.yaw, to.yaw);
      return STRAND_KINDS.on(u, v, t) < Infinity || STRAND_KINDS.left(u, v, t) < Infinity || STRAND_KINDS.right(u, v, t) < Infinity;
    };

    const found = [];
    for (const { width, pts } of pieces) {
      yield;
      const raw = even(pts, 1, true);
      // Extract each maximal stretch through the box.
      for (let from = 0; from < raw.length;) {
        while (from < raw.length && !inBox(raw[from][0], raw[from][1])) { from++; }
        if (from >= raw.length) { break; }
        let to = from;
        while (to + 1 < raw.length && inBox(raw[to + 1][0], raw[to + 1][1])) { to++; }
        const span = to - from;
        const enterOut = from > 0, exitOut = to < raw.length - 1;
        from = to + 1;
        if (span < 6) { continue; }
        const i0 = to - span, i1 = to;
        // Extend outside the box where it crosses an unseen edge.
        const head = [], tail = [];
        if (enterOut) {
          for (let k = i0 - 1; k >= max(0, i0 - 10); k--) {
            if (seen(raw[k][0], raw[k][1]) || raw[k][0] <= left + 4 || raw[k][0] >= left + w - 4 ||
                raw[k][1] <= top + 4 || raw[k][1] >= top + h - 4) { break; }
            head.unshift(raw[k]);
          }
          if (head.length < 4) { continue; }
        }
        if (exitOut) {
          for (let k = i1 + 1; k <= min(raw.length - 1, i1 + 10); k++) {
            if (seen(raw[k][0], raw[k][1]) || raw[k][0] <= left + 4 || raw[k][0] >= left + w - 4 ||
                raw[k][1] <= top + 4 || raw[k][1] >= top + h - 4) { break; }
            tail.push(raw[k]);
          }
          if (tail.length < 4) { continue; }
        }
        // Center along the clear roadway inside the box, respecting 2.6 m room (ROOM = 1.3).
        const body = raw.slice(i0, i1 + 1), limit = min(4.2, width / 2 + 2.2);
        let clearAll = true;
        const centered = [];
        for (let idx = 0; idx < body.length; idx++) {
          if (idx % 16 === 0) { yield; }
          const [u, v] = body[idx];
          const a = body[max(0, idx - 1)], b = body[min(body.length - 1, idx + 1)];
          const dl = hypot(b[0] - a[0], b[1] - a[1]) || 1, nx = (b[1] - a[1]) / dl, nz = (a[0] - b[0]) / dl;
          const gx = u - left, gz = v - top;
          if (!inner[floor(gz) * w + floor(gx)]) { centered.push([gx, gz]); continue; }
          let best = null, bestSpan = -1;
          for (let lat = -limit; lat <= limit + 1e-6;) {
            const ok = l => {
              const px = gx + nx * l, pz = gz + nz * l, k = floor(pz) * w + floor(px);
              return road[k] && free(px, pz);
            };
            if (!ok(lat)) { lat += 0.25; continue; }
            let hi = lat;
            while (hi + 0.25 <= limit + 1e-6 && ok(hi + 0.25)) { hi += 0.25; }
            const spanW = hi - lat, center = (lat + hi) / 2;
            const taper = spanW >= 4.2 ? max(0, min(1, (idx - 8) / 8, (body.length - 9 - idx) / 8)) : 0;
            const mid = center + taper * (lat + 0.45 - center);
            const sc = spanW - abs(center) * 0.15;
            if (sc > bestSpan) { bestSpan = sc; best = mid; }
            lat = hi + 0.25;
          }
          if (best === null) { clearAll = false; break; }
          centered.push([gx + nx * best, gz + nz * best]);
        }
        if (!clearAll) { continue; }
        const gridLine = [
          ...head.map(([u, v]) => [u - left, v - top]),
          ...centered,
          ...tail.map(([u, v]) => [u - left, v - top]),
        ];
        const okGrid = ([gx, gz]) => {
          const u = left + gx, v = top + gz;
          if (!inBox(u, v)) { return !seen(u, v); }
          return Boolean(road[floor(gz) * w + floor(gx)]) && free(gx, gz);
        };
        const smooth = yield* soften(gridLine, 24, okGrid, true);
        const line = yield* swerve(yield* ease(smooth, okGrid, true), free, placed, true);
        // Verify clear 2.6 m room after swerving.
        if (line.some(([gx, gz]) => inner[floor(gz) * w + floor(gx)] && (!road[floor(gz) * w + floor(gx)] || !free(gx, gz)))) {
          continue;
        }
        let packLine = line.map(([gx, gz]) => [left + gx, top + gz]);
        // Stop before crossing any existing lane, walking outward from the uncovered middle.
        let mid = floor(packLine.length / 2);
        if (nearLane(packLine[mid][0], packLine[mid][1], 3.2)) {
          mid = packLine.findIndex(([u, v]) => inBox(u, v, 3) && !nearLane(u, v, 3.6));
          if (mid < 0) { continue; }
        }
        let lo = mid, hi = mid;
        while (lo > 0 && !nearLane(packLine[lo - 1][0], packLine[lo - 1][1], 2.8)) { lo--; }
        while (hi + 1 < packLine.length && !nearLane(packLine[hi + 1][0], packLine[hi + 1][1], 2.8)) { hi++; }
        let startOut = enterOut && lo === 0 && !inBox(packLine[0][0], packLine[0][1]);
        let endOut = exitOut && hi === packLine.length - 1 && !inBox(packLine.at(-1)[0], packLine.at(-1)[1]);
        packLine = packLine.slice(lo, hi + 1);
        // Trim interior ends so turns enter and leave cleanly without cutting corners or blocking lanes.
        if (!startOut) {
          let cut = -1;
          for (let k = 0; k < min(20, packLine.length - 5); k++) {
            if (!inBox(packLine[k][0], packLine[k][1], 1) || nearLane(packLine[k][0], packLine[k][1], 3.1)) { continue; }
            const p = poseOf(packLine, k);
            const marks = nearMarks(p.x, p.z).filter(o => !o.lane.away(o.s) && fitsTurn(o, p));
            if (marks.some(o => validTurn(o, p))) { cut = k; break; }
          }
          if (cut < 0) { continue; }
          packLine = packLine.slice(cut);
        }
        if (!endOut) {
          let cut = -1;
          for (let k = packLine.length - 1; k >= max(4, packLine.length - 22); k--) {
            if (!inBox(packLine[k][0], packLine[k][1], 1) || nearLane(packLine[k][0], packLine[k][1], 3.85)) { continue; }
            const p = poseOf(packLine, k);
            const marks = nearMarks(p.x, p.z).filter(o => !o.lane.away(o.s) && fitsTurn(p, o));
            if (marks.some(o => validTurn(p, o))) { cut = k; break; }
          }
          if (cut < 0) { continue; }
          packLine = packLine.slice(0, cut + 1);
        }
        if (packLine.filter(([u, v]) => inBox(u, v)).length < 5) { continue; }
        found.push({ pts: packLine, enterOut: startOut, exitOut: endOut });
      }
    }
    if (!found.length) { return; }

    // Unseen routing outside the box so strands that leave or enter beyond the edge circulate smoothly.
    const STEP_OUT = 3, gw = floor(w / STEP_OUT), gh = floor(h / STEP_OUT);
    const allow = new Uint8Array(gw * gh);
    for (let j = 1; j < gh - 1; j++) {
      yield;
      for (let i = 1; i < gw - 1; i++) {
        const ux = left + (i + 0.5) * STEP_OUT, uz = top + (j + 0.5) * STEP_OUT;
        allow[j * gw + i] = unseen(ux, uz, 6) && !nearLane(ux, uz, 3.6) ? 1 : 0;
      }
    }
    function* outerWay(a, b) {
      const snap = (x, z) => {
        let best = -1, bestD = 400;
        const ci = round((x - left) / STEP_OUT - 0.5), cj = round((z - top) / STEP_OUT - 0.5);
        for (let dj = -5; dj <= 5; dj++) {
          for (let di = -5; di <= 5; di++) {
            const i = ci + di, j = cj + dj;
            if (i < 1 || j < 1 || i >= gw - 1 || j >= gh - 1 || !allow[j * gw + i]) { continue; }
            const ux = left + (i + 0.5) * STEP_OUT, uz = top + (j + 0.5) * STEP_OUT;
            const d = (ux - x) ** 2 + (uz - z) ** 2;
            if (d < bestD) { bestD = d; best = j * gw + i; }
          }
        }
        return best;
      };
      const s0 = snap(a.x + 5 * cos(a.yaw), a.z - 5 * sin(a.yaw));
      const g0 = snap(b.x - 5 * cos(b.yaw), b.z + 5 * sin(b.yaw));
      if (s0 < 0 || g0 < 0) { return null; }
      const dist = new Float32Array(gw * gh).fill(Infinity), prev = new Int32Array(gw * gh).fill(-1);
      const visited = new Uint8Array(gw * gh);
      dist[s0] = 0;
      const dirs = [[1, 0, 1], [-1, 0, 1], [0, 1, 1], [0, -1, 1], [1, 1, 1.414], [-1, 1, 1.414], [1, -1, 1.414], [-1, -1, 1.414]];
      for (let i = 0; ; i++) {
        if (i % 16 === 0) { yield; }
        let u = -1, best = Infinity;
        for (let k = 0; k < dist.length; k++) { if (!visited[k] && dist[k] < best) { best = dist[k]; u = k; } }
        if (u < 0 || u === g0 || best > 120) { break; }
        visited[u] = 1;
        const ui = u % gw, uj = floor(u / gw);
        for (const [di, dj, cost] of dirs) {
          const ni = ui + di, nj = uj + dj, nk = nj * gw + ni;
          if (!allow[nk] || visited[nk]) { continue; }
          if (di && dj && (!allow[uj * gw + ni] || !allow[nj * gw + ui])) { continue; }
          if (best + cost < dist[nk]) { dist[nk] = best + cost; prev[nk] = u; }
        }
      }
      if (!Number.isFinite(dist[g0])) { return null; }
      const mid = [];
      for (let cur = g0; cur >= 0; cur = prev[cur]) {
        mid.push([left + (cur % gw + 0.5) * STEP_OUT, top + (floor(cur / gw) + 0.5) * STEP_OUT]);
      }
      mid.reverse();
      const full = [[a.x, a.z], [a.x + 2.5 * cos(a.yaw), a.z - 2.5 * sin(a.yaw)], ...mid,
        [b.x - 2.5 * cos(b.yaw), b.z + 2.5 * sin(b.yaw)], [b.x, b.z]];
      const outFree = ([u, v]) => unseen(u, v, 3.5);
      const sm = yield* ease(yield* soften(even(full, 1, true), 36, outFree, true), outFree, true);
      return sm.every(([u, v]) => !inBox(u, v, -1) && !seen(u, v)) ? sm : null;
    }

    function* smoothOut(pts, open) {
      const canSoften = ([u, v]) => !inBox(u, v, 1) && !seen(u, v) &&
        u > left + 3 && u < left + w - 3 && v > top + 3 && v < top + h - 3;
      const okAny = ([u, v]) => {
        if (!inBox(u, v)) {
          return !seen(u, v) && u > left + 3 && u < left + w - 3 && v > top + 3 && v < top + h - 3;
        }
        const gx = u - left, gz = v - top;
        return Boolean(road[floor(gz) * w + floor(gx)]) && free(gx, gz);
      };
      return yield* ease(yield* soften(even(pts, 1, open), 24, canSoften, open), okAny, open);
    }
    // 1. Self-loops where one strand both enters and leaves beyond the box nearby.
    const closedStrands = [], active = [];
    for (const st of found) {
      if (st.enterOut && st.exitOut) {
        const way = yield* outerWay(poseOf(st.pts, st.pts.length - 1), poseOf(st.pts, 0));
        if (way) {
          const ring = yield* smoothOut([...st.pts, ...way.slice(1, -1)], false);
          closedStrands.push({ open: false, pts: ring });
          continue;
        }
      }
      active.push(st);
    }
    // 2. Pair remaining exterior exits with nearby exterior entries.
    for (let more = true; more;) {
      more = false;
      let bestPair = null, bestLen = Infinity;
      for (let i = 0; i < active.length; i++) {
        if (!active[i].exitOut) { continue; }
        const pOut = poseOf(active[i].pts, active[i].pts.length - 1);
        for (let j = 0; j < active.length; j++) {
          if (i === j || !active[j].enterOut) { continue; }
          const pIn = poseOf(active[j].pts, 0);
          if (hypot(pOut.x - pIn.x, pOut.z - pIn.z) > 260) { continue; }
          const way = yield* outerWay(pOut, pIn);
          if (way && way.length < bestLen) { bestLen = way.length; bestPair = [i, j, way]; }
        }
      }
      if (bestPair) {
        const [i, j, way] = bestPair, a = active[i], b = active[j];
        a.pts = yield* smoothOut([...a.pts, ...way.slice(1, -1), ...b.pts], true);
        a.exitOut = b.exitOut;
        active.splice(j, 1);
        if (a.enterOut && a.exitOut) {
          const loopWay = yield* outerWay(poseOf(a.pts, a.pts.length - 1), poseOf(a.pts, 0));
          if (loopWay) {
            closedStrands.push({ open: false, pts: yield* smoothOut([...a.pts, ...loopWay.slice(1, -1)], false) });
            active.splice(active.indexOf(a), 1);
          }
        }
        more = true;
      }
    }
    // 3. Connect any remaining exterior starts or ends to unseen stretches of existing lanes.
    const awayMarks = [];
    for (const c of [...baseCurves, ...closedStrands.map(s => curve({ points: s.pts, away: s.pts.map(([u, v]) => !inBox(u, v)) }))]) {
      for (let s = 0; s < c.length - 1; s += 4) {
        const p = c.at(s);
        if (c.away(s) && unseen(p.x, p.z, 5)) { awayMarks.push({ lane: c, s, ...p }); }
      }
    }
    for (const st of active) {
      let ok = true;
      if (st.enterOut) {
        const pIn = poseOf(st.pts, 0);
        let joined = awayMarks.some(o => fitsTurn(o, pIn) && validTurn(o, pIn, true));
        if (!joined) {
          const cands = awayMarks.slice().sort((a, b) => hypot(a.x - pIn.x, a.z - pIn.z) - hypot(b.x - pIn.x, b.z - pIn.z)).slice(0, 10);
          for (const o of cands) {
            const branch = { x: o.x + 11 * cos(o.yaw) + 4 * sin(o.yaw), z: o.z - 11 * sin(o.yaw) + 4 * cos(o.yaw), yaw: o.yaw };
            const branchL = { x: o.x + 11 * cos(o.yaw) - 4 * sin(o.yaw), z: o.z - 11 * sin(o.yaw) - 4 * cos(o.yaw), yaw: o.yaw };
            for (const bPose of [branch, branchL]) {
              if (!unseen(bPose.x, bPose.z, 4) || !fitsTurn(o, bPose) || !validTurn(o, bPose, true)) { continue; }
              const way = yield* outerWay(bPose, pIn);
              if (way) { st.pts = yield* smoothOut([...way.slice(0, -1), ...st.pts], true); joined = true; break; }
            }
            if (joined) { break; }
          }
        }
        if (!joined) { ok = false; }
      }
      if (ok && st.exitOut) {
        const pOut = poseOf(st.pts, st.pts.length - 1);
        let joined = awayMarks.some(o => fitsTurn(pOut, o) && validTurn(pOut, o, true));
        if (!joined) {
          const cands = awayMarks.slice().sort((a, b) => hypot(a.x - pOut.x, a.z - pOut.z) - hypot(b.x - pOut.x, b.z - pOut.z)).slice(0, 10);
          for (const o of cands) {
            const mergeR = { x: o.x - 11 * cos(o.yaw) + 4 * sin(o.yaw), z: o.z + 11 * sin(o.yaw) + 4 * cos(o.yaw), yaw: o.yaw };
            const mergeL = { x: o.x - 11 * cos(o.yaw) - 4 * sin(o.yaw), z: o.z + 11 * sin(o.yaw) - 4 * cos(o.yaw), yaw: o.yaw };
            for (const mPose of [mergeR, mergeL]) {
              if (!unseen(mPose.x, mPose.z, 4) || !fitsTurn(mPose, o) || !validTurn(mPose, o, true)) { continue; }
              const way = yield* outerWay(pOut, mPose);
              if (way) { st.pts = yield* smoothOut([...st.pts, ...way.slice(1)], true); joined = true; break; }
            }
            if (joined) { break; }
          }
        }
        if (!joined) { ok = false; }
      }
      if (ok) { closedStrands.push({ open: true, pts: st.pts }); }
    }
    for (const { open, pts } of closedStrands) {
      placed.push(pts.map(([u, v]) => [u - left, v - top]));
      lanes.push({ rank: 0, open, points: pts, away: pts.map(([u, v]) => !inBox(u, v)) });
    }
  }

  // The stretches of the edge that lanes cross, on a slant over more of it.
  function openings() {
    const sides = [[0, -1, z0], [0, 1, z1], [-1, 0, x0], [1, 0, x1]].map(([nx, nz, at]) => ({ nx, nz, at, spans: [] }));
    for (const { points, away, open } of lanes) {
      const limit = open ? points.length - 1 : points.length;
      for (let i = 0; i < limit; i++) {
        const [x, z] = points[i], o = (i + 1) % points.length, [u, v] = points[o];
        if (away[i] === away[o]) { continue; }
        const side = sides.reduce((a, b) => abs((b.nx ? x : z) - b.at) < abs((a.nx ? x : z) - a.at) ? b : a);
        const across = abs((side.nx ? u - x : v - z) / hypot(u - x, v - z));
        const half = 1.4 / max(0.15, across) + 1.2, middle = side.nx ? z : x;
        side.spans.push([middle - half, middle + half]);
      }
    }
    return sides.flatMap(({ nx, nz, at, spans }) => {
      const joined = [];
      for (const [a, b] of spans.sort((p, q) => p[0] - q[0])) {
        const last = joined.at(-1);
        if (last && a < last[1] + 8) { last[1] = max(last[1], b); } else { joined.push([a, b]); }
      }
      return joined.map(([a, b]) => ({ x: nx ? at : (a + b) / 2, z: nz ? at : (a + b) / 2, nx, nz, half: (b - a) / 2 }));
    });
  }
}

// Where a post stands too near to the line, it goes round it, on the side where less will do.
function* swerve(points, room, placed, open = false) {
  const n = points.length, key = (x, z) => floor(x / PASS) + floor(z / PASS) * 4096;
  const atIdx = open ? i => max(0, min(n - 1, i)) : i => (i + n) % n;
  for (let turn = 0; turn < 8; turn++) {
    const near = new Map();
    for (const line of [...placed, points]) {
      yield;
      line.forEach(([x, z], i) => {
        const k = key(x, z), o = { x, z, i: line === points ? i : -n };
        if (near.has(k)) { near.get(k).push(o); } else { near.set(k, [o]); }
      });
    }
    const free = (x, z, i) => {
      for (let v = -4096; v <= 4096; v += 4096) {
        for (let u = -1; u < 2; u++) {
          for (const o of near.get(key(x, z) + u + v) || []) {
            const along = o.i < 0 ? n : open ? abs(o.i - i) : min((o.i - i + n) % n, (i - o.i + n) % n);
            if (along > 12 && (o.x - x) ** 2 + (o.z - z) ** 2 < PASS * PASS) { return false; }
          }
        }
      }
      return room(x, z);
    };
    const met = [];
    for (let i = 0; i < n; i++) {
      if (i % 128 === 0) { yield; }
      met.push(!free(points[i][0], points[i][1], i));
    }
    if (!met.includes(true)) { break; }
    const across = points.map((p, i) => {
      const a = points[atIdx(i - 2)], b = points[atIdx(i + 2)], long = hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return [(b[1] - a[1]) / long, (a[0] - b[0]) / long];
    });
    const moved = new Float32Array(n);
    // A post and the next one within its swerve are passed on the same side, and so is what it meets there.
    const first = open ? 0 : met.findIndex((v, i) => v && !Array.from({ length: SWERVE[0] }, (_, d) => met[(i + n - 1 - d) % n]).includes(true));
    for (let from = max(0, first), done = 0; done < n;) {
      const i = (from + done) % n;
      if (!met[i]) { done++; continue; }
      let size = 1;
      for (let d = 1; d < min(n - done, size + SWERVE[0]); d++) { if (met[atIdx(i + d)]) { size = d + 1; } }
      let way;
      for (let j = 0; j < ASIDE.length && !way; j++) {
        for (const side of [1, -1]) {
          const next = yield* around(i, size, side, ASIDE[j], SWERVE[j]);
          if (next && (!way || way.most > next.most)) { way = next; }
        }
      }
      way?.far.forEach((far, d) => {
        if (open && (i + d < 0 || i + d >= n)) { return; }
        const k = atIdx(i + d);
        if (abs(far) > abs(moved[k])) { moved[k] = far; }
      });
      done += size;
    }
    if (!moved.some(v => v)) { break; }
    points = points.map(([x, z], i) => [x + moved[i] * across[i][0], z + moved[i] * across[i][1]]);

    // How far each point goes to one side, or null where that leads nowhere.
    function* around(i, size, side, limit, ramp) {
      const needs = new Map();
      let low = 0, high = size - 1, most = 0;
      const aside = d => {
        let far = 0;
        for (const [j, need] of needs) {
          const near = max(0, abs(d - j) - 1) / (ramp - 1);
          if (near < 1) { far = max(far, need * (0.5 + 0.5 * cos(PI * near))); }
        }
        return far;
      };
      for (let t = 0, more = true; more; t++) {
        more = false;
        yield;
        for (let d = low - (t ? ramp : 0); d <= high + (t ? ramp : 0); d++) {
          if (open && (i + d < 0 || i + d >= n)) { continue; }
          const k = atIdx(i + d), [x, z] = points[k], [u, v] = across[k], was = aside(d);
          // The first test at zero offset was already made for every point.
          let far = was || (met[k] ? 0.2 : 0);
          if (high - low > 90) { return null; }
          if (!far) { continue; }
          while (far < limit && !free(x + side * far * u, z + side * far * v, k)) { far += 0.2; }
          if (far >= limit) { return null; }
          if (far > was) { needs.set(d, far); most = max(most, far); more = true; }
        }
        for (const d of needs.keys()) { low = min(low, d); high = max(high, d); }
      }
      const far = new Map();
      for (let d = low - ramp; d <= high + ramp; d++) { far.set(d, side * aside(d)); }
      return { most, far };
    }
  }
  return points;
}

// Where the line bends sharper than a car can turn, it is pulled straighter, as far as there is room.
function* ease(points, free, open = false) {
  const n = points.length, reach = 3;
  if (open && n <= 2 * reach) { return even(points, 1, true); }
  const sharp = i => {
    if (open && (i < reach || i >= n - reach)) { return false; }
    const a = points[(i + n - reach) % n], p = points[i], b = points[(i + reach) % n];
    const u = p[0] - a[0], v = p[1] - a[1], x = b[0] - p[0], z = b[1] - p[1];
    return abs(atan2(u * z - v * x, u * x + v * z)) * BEND > reach;
  };
  for (let t = 0; t < 200; t++) {
    yield;
    const pull = new Uint8Array(n);
    let any = false;
    for (let i = 0; i < n; i++) {
      if (sharp(i)) {
        any = true;
        for (let d = -6; d <= 6; d++) {
          if (open && (i + d <= 0 || i + d >= n - 1)) { continue; }
          pull[(i + d + n) % n] = 1;
        }
      }
    }
    if (!any) { break; }
    const next = points.slice();
    for (let i = 0; i < n; i++) {
      if (i % 256 === 0) { yield; }
      if (!pull[i]) { continue; }
      const p = points[i];
      const a = points[(i + n - 1) % n], b = points[(i + 1) % n];
      const q = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      if (free(q, i) || !free(p, i)) { next[i] = q; }
    }
    points = next;
  }
  return even(points, 1, open);
}

// The closed lines on which a field is 0, with what is below it on their right as seen on a map.
function* outlines(field, w, h) {
  const next = new Map(), points = new Map();
  const cut = (a, b) => { // between two neighbours: one key, whichever comes first
    if (a > b) { [a, b] = [b, a]; }
    const key = 2 * a + (b - a === 1 ? 0 : 1);
    if (!points.has(key)) {
      const t = field[a] / (field[a] - field[b]), x = a % w + 0.5, z = floor(a / w) + 0.5;
      points.set(key, b - a === 1 ? [x + t, z] : [x, z + t]);
    }
    return key;
  };
  for (let j = 0; j < h - 1; j++) {
    if (j % 16 === 0) { yield; }
    for (let i = 0; i < w - 1; i++) {
      const a = j * w + i, b = a + 1, c = b + w, d = a + w;
      const code = (field[a] > 0) + 2 * (field[b] > 0) + 4 * (field[c] > 0) + 8 * (field[d] > 0);
      if (!code || code === 15) { continue; }
      const top = [a, b], right = [b, c], bottom = [d, c], left = [a, d];
      const lines = [[], [top, left], [right, top], [right, left], [bottom, right], [top, right, bottom, left],
        [bottom, top], [bottom, left], [left, bottom], [top, bottom], [left, top, right, bottom], [right, bottom],
        [left, right], [top, right], [left, top], []][code];
      for (let l = 0; l < lines.length; l += 2) { next.set(cut(...lines[l + 1]), cut(...lines[l])); }
    }
  }
  const rings = [];
  while (next.size) {
    const ring = [];
    for (let k = next.keys().next().value; next.has(k);) {
      const to = next.get(k);
      ring.push(points.get(k));
      next.delete(k);
      k = to;
    }
    if (ring.length > 7) { rings.push(ring); }
  }
  return rings;
}

// The same line in equal steps, and with its corners rounded off.
function even(ring, step, open = false) {
  const sums = [0], n = ring.length;
  if (open) {
    for (let i = 0; i < n - 1; i++) {
      const p = ring[i], q = ring[i + 1];
      sums.push(sums[i] + hypot(q[0] - p[0], q[1] - p[1]));
    }
    const whole = sums[n - 1], count = max(2, round(whole / step));
    let i = 0;
    return Array.from({ length: count + 1 }, (_, k) => {
      const s = whole * k / count;
      while (i < n - 2 && sums[i + 1] <= s) { i++; }
      const p = ring[i], q = ring[i + 1], gap = sums[i + 1] - sums[i];
      const t = gap ? min(1, (s - sums[i]) / gap) : 0;
      return [p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])];
    });
  }
  ring.forEach((p, i) => { const q = ring[(i + 1) % n]; sums.push(sums[i] + hypot(q[0] - p[0], q[1] - p[1])); });
  const count = max(8, round(sums[n] / step));
  let i = 0;
  return Array.from({ length: count }, (_, k) => {
    const s = sums[n] * k / count;
    while (sums[i + 1] <= s) { i++; }
    const p = ring[i], q = ring[(i + 1) % n], t = (s - sums[i]) / (sums[i + 1] - sums[i]);
    return [p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])];
  });
}
// Like a cord: it straightens out, as far as there is room.
function* soften(points, times, free = () => true, open = false) {
  const n = points.length;
  for (; times > 0; times--) {
    const next = points.slice();
    for (let i = open ? 1 : 0; i < n - (open ? 1 : 0); i++) {
      if (i % 128 === 0) { yield; }
      const p = points[i], a = points[(i + n - 1) % n], b = points[(i + 1) % n];
      const q = [(a[0] + 2 * p[0] + b[0]) / 4, (a[1] + 2 * p[1] + b[1]) / 4];
      if (free(q, i)) { next[i] = q; }
    }
    points = next;
    yield;
  }
  return points;
}

const LONG = CAR.long, WIDE = CAR.wide;
const TILE = 4;
const loop = (s, n) => ((s % n) + n) % n;
const turned = (a, b) => atan2(sin(b - a), cos(b - a));
const tile = (x, z, size) => floor(x / size) + floor(z / size) * 65536;
function put(map, key, value) { if (!map.has(key)) { map.set(key, []); } map.get(key).push(value); }

export function curve({ points, rank = 0, away = [], open = false, hill = 0 }) {
  const n = points.length, segs = open ? n - 1 : n, tiles = new Map();
  const ptsX = new Float64Array(n), ptsZ = new Float64Array(n), awayMask = new Uint8Array(n);
  let length = 0, x = 0, z = 0, heights = null, pitches = null;
  for (let i = 0; i < n; i++) {
    const p = points[i];
    ptsX[i] = p[0]; ptsZ[i] = p[1];
    awayMask[i] = away[i] ? 1 : 0;
    if (!open || i < n - 1) {
      const q = points[(i + 1) % n];
      length += hypot(q[0] - p[0], q[1] - p[1]);
    }
    x += p[0] / n; z += p[1] / n;
    put(tiles, tile(p[0], p[1], TILE), i);
  }
  const step = length / segs;
  const round = open ? i => max(0, min(n - 1, i)) : i => (i + 2 * n) % n;
  const yaws = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const i0 = round(i - 1), i1 = round(i + 1);
    yaws[i] = atan2(ptsZ[i0] - ptsZ[i1], ptsX[i1] - ptsX[i0]);
  }
  // The nose and the tail swing out where the lane turns.
  const bends = new Float64Array(n), swing = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    bends[i] = min(0.6, abs(turned(yaws[round(i - 2)], yaws[round(i + 2)])) / (4 * step) * LONG * LONG / 2);
  }
  for (let i = 0; i < n; i++) {
    let most = 0;
    for (let d = -3; d < 4; d++) { most = max(most, bends[round(i + d)]); }
    swing[i] = most;
  }
  function bakeHeight(ground) {
    heights = new Float32Array(n);
    pitches = new Float32Array(n);
    for (let i = 0; i < n; i++) { heights[i] = ground(ptsX[i], ptsZ[i]); }
    for (let i = 0; i < n; i++) {
      const i0 = round(i - 1), i1 = round(i + 1);
      const ds = hypot(ptsX[i1] - ptsX[i0], ptsZ[i1] - ptsZ[i0]) || 1;
      const dy = heights[i1] - heights[i0];
      pitches[i] = abs(dy) < ds * 0.45 ? atan2(dy, ds) : 0;
    }
  }
  function at(s, out) {
    const t = (open ? max(0, min(length, s)) : loop(s, length)) / step;
    const i = min(segs - 1, floor(t)), k = t - i, j = (i + 1) % n;
    const px = ptsX[i] + k * (ptsX[j] - ptsX[i]);
    const pz = ptsZ[i] + k * (ptsZ[j] - ptsZ[i]);
    const pyaw = yaws[i] + k * turned(yaws[i], yaws[j]);
    if (out) {
      out.x = px; out.z = pz; out.yaw = pyaw;
      if (heights) {
        out.y = heights[i] + k * (heights[j] - heights[i]);
        out.pitch = pitches[i] + k * (pitches[j] - pitches[i]);
        out.hasY = true;
      } else {
        out.hasY = false;
      }
      return out;
    }
    if (heights) {
      return { x: px, z: pz, yaw: pyaw, y: heights[i] + k * (heights[j] - heights[i]),
        pitch: pitches[i] + k * (pitches[j] - pitches[i]), hasY: true };
    }
    return { x: px, z: pz, yaw: pyaw };
  }
  function beside(px, pz, out, within = TILE) {
    let best = (within + step / 2) ** 2, near = -1;
    const far = ceil((within + step / 2) / TILE);
    if (far > 6) {
      for (let i = 0; i < n; i++) {
        const dx = ptsX[i] - px, dz = ptsZ[i] - pz, d = dx * dx + dz * dz;
        if (d < best) { best = d; near = i; }
      }
    } else {
      for (let v = -far; v <= far; v++) {
        for (let u = -far; u <= far; u++) {
          const list = tiles.get(tile(px + u * TILE, pz + v * TILE, TILE));
          if (!list) { continue; }
          for (let m = 0; m < list.length; m++) {
            const i = list[m], dx = ptsX[i] - px, dz = ptsZ[i] - pz, d = dx * dx + dz * dz;
            if (d < best) { best = d; near = i; }
          }
        }
      }
    }
    if (near < 0) { out.off = within - WIDE - 0.6; return; }
    let gap = Infinity;
    const i0 = open ? max(0, near - 1) : round(near - 1), i1 = open ? min(segs - 1, near) : near;
    for (let pass = 0; pass < 2; pass++) {
      const i = pass === 0 ? i0 : i1;
      if (pass === 1 && i1 === i0) { break; }
      const j = (i + 1) % n, ax = ptsX[i], az = ptsZ[i], dx = ptsX[j] - ax, dz = ptsZ[j] - az;
      const k = max(0, min(1, ((px - ax) * dx + (pz - az) * dz) / (dx * dx + dz * dz || 1)));
      const d = hypot(ax + k * dx - px, az + k * dz - pz);
      if (d < gap) { gap = d; out.s = (i + k) * step; }
    }
    out.off = gap - WIDE - swing[near];
  }
  let mostWide = 0;
  for (let i = 0; i < n; i++) { mostWide = max(mostWide, hypot(ptsX[i] - x, ptsZ[i] - z)); }
  const wide = mostWide + LONG;
  const awayAt = s => awayMask[min(n - 1, max(0, floor((open ? max(0, min(length, s)) : loop(s, length)) / step)))] !== 0;
  return { at, beside, bakeHeight, length, x, z, wide, rank, open: Boolean(open), hill, away: awayAt, gates: null, pair: null };
}

// Two open lanes, up and down each hill road (real-way.js), keeping right and circling the forecourt.
export function wayLanes(...args) {
  return finish(wayLaneSteps(...args));
}

export function* wayLaneSteps(ways, box, baseLanes = [], clear = () => true) {
  if (!ways?.list?.length) { return []; }
  const [x0, z0, x1, z1] = box;
  const inBox = (x, z, pad = 0) => x > x0 + pad && x < x1 - pad && z > z0 + pad && z < z1 - pad;
  const baseMarks = new Map();
  for (const lane of baseLanes) {
    yield;
    const c = curve(lane);
    for (let s = 0; s < c.length - 1; s += 3) {
      if (!c.away(s)) { const p = c.at(s); put(baseMarks, tile(p.x, p.z, 8), { lane: c, s, ...p }); }
    }
  }
  const nearMarks = (x, z) => {
    const list = [];
    for (let i = -4; i <= 4; i++) {
      for (let j = -4; j <= 4; j++) { list.push(...(baseMarks.get(tile(x + 8 * i, z + 8 * j, 8)) ?? [])); }
    }
    return list;
  };
  const fitsTurn = (from, to) => {
    const c = cos(from.yaw), d = sin(from.yaw), x = to.x - from.x, z = to.z - from.z;
    const u = x * c - z * d, v = x * d + z * c, t = turned(from.yaw, to.yaw);
    return STRAND_KINDS.on(u, v, t) < Infinity || STRAND_KINDS.left(u, v, t) < Infinity || STRAND_KINDS.right(u, v, t) < Infinity;
  };
  const validArc = (a, b) => {
    const reach = 0.39 * hypot(b.x - a.x, b.z - a.z), pts = [];
    const c = [a.x + reach * cos(a.yaw), a.z - reach * sin(a.yaw)], d = [b.x - reach * cos(b.yaw), b.z + reach * sin(b.yaw)];
    for (let i = 0; i <= 48; i++) {
      const t = i / 48, u = 1 - t, [p, q, r, s] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
      pts.push([p * a.x + q * c[0] + r * d[0] + s * b.x, p * a.z + q * c[1] + r * d[1] + s * b.z]);
    }
    return makeRow(pts, a.yaw, b.yaw, (x, z, r) => clear(x, z, r));
  };
  const poseAt = (pts, i) => {
    const a = pts[max(0, i - 1)], b = pts[min(pts.length - 1, i + 1)];
    return { x: pts[i][0], z: pts[i][1], yaw: atan2(a[1] - b[1], b[0] - a[0]) };
  };
  const nearBase = (x, z, d) => baseLanes.some(l => l.points.some(q =>
    abs(q[0] - x) < d && abs(q[1] - z) < d && hypot(q[0] - x, q[1] - z) < d));

  const out = [];
  for (const w of ways.list) {
    yield;
    const nodes = w.nodes, end = w.end;
    if (!nodes || nodes.length < 4) { continue; }
    let stop = nodes.length;
    if (end) {
      while (stop > 2 && hypot(nodes[stop - 1].x - end.x, nodes[stop - 1].z - end.z) < end.r + 2.5) { stop--; }
    }
    const stem = nodes.slice(0, stop);
    const prof = stem.map(p => {
      const distEnd = end ? hypot(p.x - end.x, p.z - end.z) : Infinity;
      const inParvis = distEnd < (end ? end.r - 0.1 : -1);
      const cL = p.wL >= 3.65 && !inParvis ? max(2.65, p.wL - 1.18) : p.wL;
      const cR = p.wR >= 3.65 && !inParvis ? max(2.65, p.wR - 1.18) : p.wR;
      const mid = (cL - cR) / 2, room = max(0, (cL + cR) / 2 - 1.32);
      return { p, mid, room, wide: 2 * room >= PASS };
    });
    let halfs = prof.map(o => o.wide ? min(o.room, 1.52) : 0);
    for (let pass = 0; pass < 6; pass++) {
      halfs = halfs.map((h, i) => i === 0 || i === halfs.length - 1 ? min(prof[i].room, h)
        : min(prof[i].room, (halfs[i - 1] + 2 * h + halfs[i + 1]) / 4));
    }
    const rawUp = [], rawDn = [];
    for (let i = 0; i < prof.length; i++) {
      const { p, mid } = prof[i], h = halfs[i];
      rawUp.push([p.x + p.nx * (mid - h), p.z + p.nz * (mid - h)]);
      rawDn.push([p.x + p.nx * (mid + h), p.z + p.nz * (mid + h)]);
    }
    rawDn.reverse();
    if (end && end.r > 0) {
      const last = prof.at(-1).p;
      // An offset turning circle can have its own approach across the forecourt.
      if (w.turning) {
        rawUp.push(...w.turning.up); rawDn.unshift(...w.turning.down);
      }
      const centre = w.turning || end;
      const R = w.turning?.r ?? max(5.2, min(10.5, end.r - 4.2));
      const ang0 = atan2(last.z - centre.z, last.x - centre.x);
      const delta = max(0.18, min(0.42, (halfs.at(-1) || 1.3) / R));
      const gapAng = max(0.55, min(0.95, 7.2 / R));
      const upStart = ang0 - delta, upEnd = ang0 - PI + gapAng / 2;
      const dnStart = ang0 - PI - gapAng / 2, dnEnd = ang0 - 2 * PI + delta;
      const stepsU = max(6, round(abs(upStart - upEnd) * R / 1.5));
      for (let k = 1; k <= stepsU; k++) {
        const a = upStart + (upEnd - upStart) * k / stepsU;
        rawUp.push([centre.x + R * cos(a), centre.z + R * sin(a)]);
      }
      const loopDn = [], stepsD = max(6, round(abs(dnStart - dnEnd) * R / 1.5));
      for (let k = 0; k < stepsD; k++) {
        const a = dnStart + (dnEnd - dnStart) * k / stepsD;
        loopDn.push([centre.x + R * cos(a), centre.z + R * sin(a)]);
      }
      rawDn.unshift(...loopDn);
    }

    let up = even(rawUp, 1, true), dn = even(rawDn, 1, true);
    if (baseLanes.length) {
      yield;
      let u0 = 0;
      while (u0 < min(32, up.length - 12) && (inBox(up[u0][0], up[u0][1], 0.5) || nearBase(up[u0][0], up[u0][1], 3.4))) { u0++; }
      for (let k = u0; k < min(u0 + 12, up.length - 10); k++) {
        yield;
        const p = poseAt(up, k);
        if (nearMarks(p.x, p.z).some(o => fitsTurn(o, p) && validArc(o, p))) { u0 = k; break; }
      }
      up = up.slice(u0);

      let d1 = dn.length - 1;
      while (d1 > max(12, dn.length - 34) && (inBox(dn[d1][0], dn[d1][1], 0.5) || nearBase(dn[d1][0], dn[d1][1], 3.85))) { d1--; }
      for (let k = d1; k > max(10, d1 - 12); k--) {
        yield;
        const p = poseAt(dn, k);
        if (nearMarks(p.x, p.z).some(o => fitsTurn(p, o) && validArc(p, o))) { d1 = k; break; }
      }
      dn = dn.slice(0, d1 + 1);
    }

    const narrowNodes = prof.filter(o => !o.wide).map(o => o.p);
    const wideAt = (x, z) => !narrowNodes.some(p => abs(p.x - x) < 11 && abs(p.z - z) < 11 && hypot(p.x - x, p.z - z) < 11);
    const gridOf = pts => {
      const m = new Map();
      pts.forEach((p, i) => put(m, tile(p[0], p[1], 4), p));
      return m;
    };
    const apartFrom = (x, z, map) => {
      for (let j = -1; j <= 1; j++) {
        for (let i = -1; i <= 1; i++) {
          for (const q of map.get(tile(x + 4 * i, z + 4 * j, 4)) ?? []) {
            if ((q[0] - x) ** 2 + (q[1] - z) ** 2 < 2.43 * 2.43) { return false; }
          }
        }
      }
      return true;
    };
    // A point on a straight stretch often stays put over several passes.
    // Only the other lane can move under it between passes.
    function roomForLane() {
      const last = [];
      return (otherMap) => ([x, z], i) => {
        let p = last[i];
        if (!p || p.x !== x || p.z !== z) {
          const room = (inBox(x, z, 1.2) || ways.clear(x, z, 1.2)) && clear(x, z, 1.15);
          last[i] = p = { x, z, room, wide: room && wideAt(x, z) };
        }
        return p.room && (!p.wide || apartFrom(x, z, otherMap));
      };
    }
    const upRoom = roomForLane(), dnRoom = roomForLane();

    for (let it = 0; it < 20; it++) {
      const dnMap = gridOf(dn);
      up = yield* soften(up, 1, upRoom(dnMap), true);
      const upMap = gridOf(up);
      dn = yield* soften(dn, 1, dnRoom(upMap), true);
    }
    const dnMap = gridOf(dn);
    up = yield* ease(up, upRoom(dnMap), true);
    const upMap = gridOf(up);
    dn = yield* ease(dn, dnRoom(upMap), true);

    out.push({ points: up, rank: 0, open: true, hill: 1, away: up.map(() => false) });
    out.push({ points: dn, rank: 0, open: true, hill: -1, away: dn.map(() => false) });
  }
  return out;
}

// Where a hill road narrows below two cars (< 2.4 m between lanes), pair the two directions into a shuttle gate.
export function pairHillGates(up, dn) {
  up.pair = dn;
  dn.pair = up;
  const dnGrid = new Map();
  for (let t = 0; t <= dn.length; t += 1) {
    const q = dn.at(t);
    put(dnGrid, tile(q.x, q.z, 4), { t, x: q.x, z: q.z });
  }
  const spans = [];
  for (let s = 2; s <= up.length - 2; s += 1) {
    const p = up.at(s);
    let bestD = Infinity, bestT = -1;
    for (let j = -1; j <= 1; j++) {
      for (let i = -1; i <= 1; i++) {
        for (const q of dnGrid.get(tile(p.x + 4 * i, p.z + 4 * j, 4)) ?? []) {
          const d = hypot(p.x - q.x, p.z - q.z);
          if (d < bestD) { bestD = d; bestT = q.t; }
        }
      }
    }
    if (bestD < PASS - 0.03 && bestT >= 0) {
      const last = spans.at(-1);
      if (last && s - last.u1 <= 14) {
        last.u1 = s;
        last.d0 = min(last.d0, bestT);
        last.d1 = max(last.d1, bestT);
      } else {
        spans.push({ u0: s, u1: s, d0: bestT, d1: bestT });
      }
    }
  }
  if (!spans.length) { return; }
  const gates = spans.map(sp => ({
    up,
    up0: max(2, sp.u0 - 7),
    up1: min(up.length, sp.u1 + 5),
    dn,
    dn0: max(2, sp.d0 - 7),
    dn1: min(dn.length, sp.d1 + 5),
    go: 0,
    last: 0,
  }));
  up.gates = gates;
  dn.gates = gates;
}

// Kerbside lay-bys on wide straight stretches of a hill road and around its forecourt.
export function wayBays(ways, box, hillRoutes, clearSite, toSite, turn = 0) {
  if (!ways?.list?.length || !hillRoutes.length) { return []; }
  const [x0, z0, x1, z1] = box, bays = [], spot = { s: 0, off: 0 };
  const onHillLane = (sx, sz) => hillRoutes.some(r => {
    r.beside(sx, sz, spot, 6);
    return spot.off < 1.12 || (spot.off < 4 && (spot.s < 16 || spot.s > r.length - 16));
  });
  const tryBay = (ux, uz, packYaw) => {
    if (ux > x0 - 4 && ux < x1 + 4 && uz > z0 - 4 && uz < z1 + 4) { return false; }
    const s0 = toSite(ux, uz), yaw = packYaw + turn;
    if (bays.some(b => hypot(b.x - s0.x, b.z - s0.z) < 9)) { return false; }
    for (const a of [-1.8, -0.9, 0, 0.9, 1.8]) {
      const px = ux + a * cos(packYaw), pz = uz - a * sin(packYaw);
      if (!ways.clear(px, pz, 1.24)) { return false; }
      const ps = toSite(px, pz);
      if (!clearSite(ps.x, ps.z, 1.12) || onHillLane(ps.x, ps.z)) { return false; }
    }
    bays.push({ x: s0.x, z: s0.z, yaw });
    return true;
  };
  for (const w of ways.list) {
    const nodes = w.nodes, end = w.end;
    for (let i = 10; i < nodes.length - 12; i += 6) {
      const p = nodes[i], a = nodes[i - 2], b = nodes[i + 2];
      if (a.tx * b.tx + a.tz * b.tz < 0.995) { continue; }
      const upYaw = atan2(-p.tz, p.tx);
      if (p.wR >= 4.9) { tryBay(p.x - p.nx * (p.wR - 1.32), p.z - p.nz * (p.wR - 1.32), upYaw); }
      if (p.wL >= 4.9) { tryBay(p.x + p.nx * (p.wL - 1.32), p.z + p.nz * (p.wL - 1.32), upYaw + PI); }
      if (bays.length >= 6) { break; }
    }
    if (end && end.r >= 14.5) {
      const R = max(5.2, min(10.5, end.r - 4.2)), rb = R + 2.45;
      if (rb <= end.r - 1.35) {
        for (let k = 0; k < 8 && bays.length < 8; k += 2) {
          const ang = k * PI / 4, ux = end.x + rb * cos(ang), uz = end.z + rb * sin(ang);
          tryBay(ux, uz, atan2(cos(ang), sin(ang)));
        }
      }
    }
  }
  return bays;
}

export const STEP = 0.5; // m between two poses of a link
export const SLOT = 6;   // m of a lane that share the turns found from it
const TIGHT = 3;         // m: the sharpest bend of a link

const STRAND_KINDS = {
  on: (u, v, t) => abs(t) <= 0.45 && u > 4 && u < 28 && abs(v) < 6 ? abs(v) + 4 * abs(t) + abs(u - 13) / 4 : Infinity,
  left: (u, v, t) => t > 0.35 && t < 2.45 && u > 2.4 && u < 24 && v < -1.5 && v > -24 ? abs(v + 8) / 2 + abs(u - 9) / 2 + 3 * abs(t - 1.2) : Infinity,
  right: (u, v, t) => t < -0.35 && t > -2.45 && u > 2.4 && u < 22 && v > 1.5 && v < 22 ? abs(v - 7) / 2 + abs(u - 8) / 2 + 3 * abs(t + 1.2) : Infinity,
};

function makeRow(points, start, end, clear) {
  const way = [], gaps = points.slice(1).map(([x, z], i) => hypot(x - points[i][0], z - points[i][1]));
  const whole = gaps.reduce((a, b) => a + b, 0), n = max(2, round(whole / STEP));
  for (let i = 0, k = 0, before = 0; i <= n; i++) { // the first and the last one as they are
    const m = whole * i / n;
    while (k < gaps.length - 1 && before + gaps[k] < m) { before += gaps[k++]; }
    const [x, z] = points[k], part = gaps[k] ? min(1, (m - before) / gaps[k]) : 0;
    way.push({ x: x + part * (points[k + 1][0] - x), z: z + part * (points[k + 1][1] - z), yaw: 0 });
  }
  for (let i = 0; i <= n; i++) {
    const a = way[max(0, i - 1)], b = way[min(n, i + 1)];
    way[i].yaw = atan2(a.z - b.z, b.x - a.x);
  }
  way[0].yaw = start; way[n].yaw = end;
  for (let i = 0; i < n; i++) { // over one step, and over three
    if (abs(turned(way[i].yaw, way[i + 1].yaw)) > 0.25 || abs(turned(way[i].yaw, way[min(n, i + 3)].yaw)) > 3 * STEP / TIGHT) { return null; }
  }
  return way.every(({ x, z, yaw }) => [-1.45, 0, 1.45].every(a => clear(x + a * cos(yaw), z - a * sin(yaw), 1.1))) ? way : null;
}

export function links(lanes, clear) {
  const marks = new Map(), found = new Map(), sideFound = new Map(), endLinks = new Map(), spot = { s: 0, off: 0 };
  for (const lane of lanes) {
    for (let s = 0; s < lane.length - 1; s += 3) {
      const p = lane.at(s);
      put(marks, tile(p.x, p.z, 8), { lane, s, ...p });
    }
  }
  function row(points, start, end, unseen = false) {
    return makeRow(points, start, end, unseen ? () => true : clear);
  }
  // `from`, `s`: where it leaves; `lane`, `to`: where it arrives.
  function link(way, from, s, lane, to) {
    const long = (way.length - 1) * STEP, cuts = [];
    for (const o of lanes) {
      let cut = null;
      const apart = (a, b) => {
        if (o.open) { return abs(a - b); }
        const d = loop(a - b, o.length);
        return min(d, o.length - d);
      };
      for (let i = 0; i < way.length; i += 2) {
        const m = i * STEP;
        o.beside(way[i].x, way[i].z, spot);
        if (spot.off > WIDE + 0.4 || (o === from && apart(spot.s, s + m) < 5) || (o === lane && apart(spot.s, to - long + m) < 5)) { continue; }
        if (!cut || apart(spot.s, cut.s) > cut.half + 6) { cuts.push(cut = { lane: o, s: spot.s, half: 0, from: m, to: m }); }
        const d = o.open ? spot.s - cut.s : loop(spot.s - cut.s + o.length / 2, o.length) - o.length / 2;
        if (abs(d) > cut.half) { const grown = (abs(d) - cut.half) / 2; cut.s += d > 0 ? grown : -grown; cut.half += grown; }
        cut.to = m;
      }
    }
    // Beside the lane it leads to, a car there may be ahead of it. Else nobody may be there before its end.
    const p = lane.at(to - long), beside = hypot(p.x - way[0].x, p.z - way[0].z) < 5;
    return { way, long, from, begin: s, lane, to, cuts, room: beside ? 0 : long, round: beside && lane === from };
  }
  function arc(a, b, unseen = false) { // from a pose to a pose, as wide as they allow
    const reach = 0.39 * hypot(b.x - a.x, b.z - a.z), points = [];
    const c = [a.x + reach * cos(a.yaw), a.z - reach * sin(a.yaw)], d = [b.x - reach * cos(b.yaw), b.z + reach * sin(b.yaw)];
    for (let i = 0; i <= 48; i++) {
      const t = i / 48, u = 1 - t, [p, q, r, s] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
      points.push([p * a.x + q * c[0] + r * d[0] + s * b.x, p * a.z + q * c[1] + r * d[1] + s * b.z]);
    }
    return row(points, a.yaw, b.yaw, unseen);
  }
  const KINDS = {
    on: (u, v, t) => abs(t) < 0.5 && u > 10 && u < 30 && abs(v) < 4.5 ? abs(v) + 5 * abs(t) + abs(u - 17) / 4 : Infinity,
    left: (u, v, t) => t > 0.9 && t < 2.2 && u > 6 && u < 22 && v < -5 && v > -22 ? abs(v + 11) + abs(u - 11) + 4 * abs(t - 1.57) : Infinity,
    right: (u, v, t) => t < -0.9 && t > -2.2 && u > 5 && u < 18 && v > 5 && v < 18 ? abs(v - 8) + abs(u - 8) + 4 * abs(t + 1.57) : Infinity,
  };
  function searchTurns(lane, begin, mustExit = false) {
    const result = {}, a = lane.at(begin), outA = lane.away(begin);
    const c = cos(a.yaw), d = sin(a.yaw), lists = { on: [], left: [], right: [] };
    for (let i = -4; i <= 4; i++) {
      for (let j = -4; j <= 4; j++) {
        for (const o of marks.get(tile(a.x + 8 * i, a.z + 8 * j, 8)) ?? []) {
          if (mustExit && o.lane === lane) { continue; }
          if (o.lane.open && o.s > min(12, max(4, o.lane.length - 10))) { continue; }
          const outB = o.lane.away(o.s);
          if (outA || outB) {
            const enterAway = outA && outB && o.lane.open && o.s < 10;
            const exitAway = outA && outB && lane.open && mustExit;
            if (!enterAway && !exitAway) { continue; }
          }
          const rules = lane.open || o.lane.open ? STRAND_KINDS : KINDS;
          const x = o.x - a.x, z = o.z - a.z, u = x * c - z * d, v = x * d + z * c, t = turned(a.yaw, o.yaw);
          for (const kind in rules) {
            const cost = rules[kind](u, v, t);
            const sameAhead = lane.open ? o.s - begin : loop(o.s - begin, lane.length);
            if (cost === Infinity || (o.lane === lane && (sameAhead < 0 || sameAhead < 1.4 * hypot(u, v) + 8))) { continue; }
            if (o.lane !== lane && kind === "on" && !mustExit && !o.lane.open) {
              o.lane.beside(a.x, a.z, spot, 5);
              if (spot.off < 3.4 && cos(o.lane.at(spot.s).yaw - a.yaw) > 0.8) { continue; }
            }
            lists[kind].push({ o, cost });
          }
        }
      }
    }
    for (const kind in lists) {
      for (const { o } of lists[kind].sort((p, q) => p.cost - q.cost).slice(0, 8)) {
        const unseen = outA && o.lane.away(o.s);
        const way = arc(a, o, unseen);
        if (way) { result[kind] = link(way, lane, begin, o.lane, o.s); break; }
      }
    }
    return result;
  }
  function turns(lane, s) {
    const pos = lane.open ? max(0, min(lane.length - 0.01, s)) : loop(s, lane.length);
    const slot = floor(pos / SLOT), key = lanes.indexOf(lane) * 65536 + slot;
    if (found.has(key)) { return found.get(key); }
    const begin = slot * SLOT;
    if (lane.open && begin > lane.length - SLOT) {
      const empty = {};
      found.set(key, empty);
      return empty;
    }
    const result = searchTurns(lane, begin, false);
    found.set(key, result);
    return result;
  }
  function exits(lane) {
    if (!lane.open) { return []; }
    if (endLinks.has(lane)) { return endLinks.get(lane); }
    const list = [];
    for (const back of [0, 4, 8, 12, 16]) {
      if (lane.length - back < 4) { continue; }
      const begin = max(0, lane.length - back);
      for (const l of Object.values(searchTurns(lane, begin, true))) {
        if (!list.some(e => e.lane === l.lane && abs(e.begin - l.begin) < 3 && abs(e.to - l.to) < 4)) {
          list.push(l);
        }
      }
    }
    endLinks.set(lane, list);
    return list;
  }
  const smooth = k => k * k * (3 - 2 * k);
  function side(lane, s, d) {
    if (lane.open && s + d > lane.length - 4) { return []; }
    const cacheKey = s === floor(s) ? (lanes.indexOf(lane) * 65536 + s) * 32 + d : -1;
    if (cacheKey >= 0 && sideFound.has(cacheKey)) { return sideFound.get(cacheKey); }
    const a = lane.at(s), result = [];
    for (const o of lanes) {
      if (o === lane) { continue; }
      const p = lane.at(s + d);
      o.beside(p.x, p.z, spot, 6);
      const to = spot.s, q = spot.off < 4.4 ? o.at(to) : null;
      if (!q || (o.open && (to - d < 0 || to > o.length - 6)) || cos(q.yaw - p.yaw) < 0.85 || hypot(q.x - p.x, q.z - p.z) < 2) { continue; }
      const b = o.at(to - d);
      if (hypot(b.x - a.x, b.z - a.z) > 7) { continue; }
      const points = [];
      for (let i = 0; i <= 32; i++) {
        const k = i / 32, e = lane.at(s + k * d), f = o.at(to - (1 - k) * d), w = smooth(k);
        points.push([e.x + w * (f.x - e.x), e.z + w * (f.z - e.z)]);
      }
      const way = row(points, a.yaw, q.yaw);
      if (way) { result.push(link(way, lane, s, o, to)); }
    }
    if (cacheKey >= 0) { sideFound.set(cacheKey, result); }
    return result;
  }
  function over(lane, s, d, on) {
    const whole = 2 * d + on;
    if (lane.open && s + whole > lane.length - 2) { return []; }
    const result = [];
    for (const far of [2.15, 2.45, 2.8, 3.2, 3.6, 4.1, -2.15, -2.45, -2.8, -3.2, -3.6]) {
      const points = [];
      for (let i = 0; i <= 64; i++) {
        const m = whole * i / 64, p = lane.at(s + m), w = far / 2 * (1 - cos(PI * min(1, m / d, (whole - m) / d)));
        points.push([p.x - w * sin(p.yaw), p.z - w * cos(p.yaw)]);
      }
      // Without the bends of the lane itself.
      const way = row(finish(soften(points, 30, (_, i) => i > 1 && i < 63)), lane.at(s).yaw, lane.at(s + whole).yaw);
      if (way) { result.push(link(way, lane, s, lane, lane.open ? s + whole : loop(s + whole, lane.length))); }
    }
    return result;
  }
  return { turns, exits, side, over };
}
