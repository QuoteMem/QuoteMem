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
function squared(mask, w, h) {
  const near = new Float32Array(w * h), out = new Float32Array(w * h), far = w + h;
  for (let k = 0; k < near.length; k++) { near[k] = mask[k] ? (k < w ? far : min(far, near[k - w] + 1)) : 0; }
  for (let k = near.length - w - 1; k >= 0; k--) { near[k] = min(near[k], near[k + w] + 1); }
  const low = new Int32Array(w), from = new Float32Array(w + 1);
  for (let row = 0; row < near.length; row += w) {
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
function pieces(mask, w, h) {
  const of = new Int32Array(mask.length).fill(-1), sizes = [], queue = new Int32Array(mask.length);
  for (let first = 0; first < mask.length; first++) {
    if (!mask[first] || of[first] >= 0) { continue; }
    let a = 0, b = 1;
    queue[0] = first; of[first] = sizes.length;
    while (a < b) {
      const k = queue[a++], i = k % w;
      for (const n of [i ? k - 1 : -1, i < w - 1 ? k + 1 : -1, k - w, k + w]) {
        if (n >= 0 && n < mask.length && mask[n] && of[n] < 0) { of[n] = sizes.length; queue[b++] = n; }
      }
    }
    sizes.push(b);
  }
  return { of, sizes };
}

export function roadway(streets, x0, z0, step, w, h) {
  const mask = new Uint8Array(w * h);
  for (const [width, ...line] of streets) {
    const r = width / 2 + VERGE;
    for (let i = 0; i + 3 < line.length; i += 2) {
      const [ax, az, bx, bz] = line.slice(i, i + 4), dx = bx - ax, dz = bz - az, long = dx * dx + dz * dz || 1;
      for (let v = max(0, floor((min(az, bz) - r - z0) / step)); v < min(h, (max(az, bz) + r - z0) / step); v++) {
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

export function network({ box: [x0, z0, x1, z1], streets, clear, seen }) {
  const w = ceil(x1 - x0) + 2 * OUT, h = ceil(z1 - z0) + 2 * OUT, n = w * h;
  const left = x0 - OUT, top = z0 - OUT;
  const grow = (mask, r) => { const d = squared(where(n, k => !mask[k]), w, h); return where(n, k => d[k] <= r * r); };
  const shrink = (mask, r) => { const d = squared(mask, w, h); return where(n, k => d[k] > r * r); };
  const within = new Uint8Array(n), road = roadway(streets, left, top, 1, w, h);
  for (let k = 0; k < n; k++) {
    const u = k % w, v = floor(k / w), x = left + u + 0.5, z = top + v + 0.5;
    within[k] = x > x0 && x < x1 && z > z0 && z < z1 ? 1 : 0;
    // No post stands between four of these cells unseen. The edge itself is like the ground beside it.
    road[k] &= within[k] ? clear(max(x0 + 1, min(x1 - 1, x)), max(z0 + 1, min(z1 - 1, z)), 0.72)
      : u > 2 && v > 2 && u < w - 3 && v < h - 3 && !seen(x, z);
  }
  basins();
  const bars = pieces(where(n, k => !road[k]), w, h);
  const thing = where(n, k => !road[k] && (!within[k] || bars.sizes[bars.of[k]] < THING));
  const wall = squared(where(n, k => road[k] || thing[k]), w, h);

  // Room to turn at the end of every street that goes on past the grid.
  function basins() {
    const room = BASIN + 3, inside = (x, z) => x > left + room && z > top + room && x < left + w - room && z < top + h - room;
    for (const [, ...line] of streets) {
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
  function roads(region, turn) {
    const middle = squared(region, w, h);
    const [passed, wide] = [PAIR, turn].map(r => squared(where(n, k => middle[k] <= r * r), w, h));
    const net = where(n, k => region[k] && wide[k] <= turn * turn);
    const rest = pieces(where(n, k => !net[k] && region[k] && passed[k] <= PAIR * PAIR), w, h).of;
    const beside = k => [k - 1, k + 1, k - w, k + w];
    const doors = pieces(grow(where(n, k => rest[k] >= 0 && beside(k).some(q => net[q])), 1.5), w, h).of;
    const ends = new Map(); // of each piece: its cells beside every place where it meets the net
    for (let k = 0; k < n; k++) {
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

  const post = squared(where(n, k => !thing[k]), w, h);
  const clean = where(n, k => post[k] > POST * POST);
  const inner = shrink(within, 3); // at the edge itself there is no room to measure
  const free = (x, z) => !inner[floor(z) * w + floor(x)] || clear(left + x, top + z, ROOM);
  const placed = []; // the lanes that are done, which the next ones keep off
  const may = where(n, k => road[k] && clean[k] && wall[k] > 1.4 * 1.4);
  const front = squared(where(n, k => road[k] || thing[k] || !within[k]), w, h);
  const lanes = [];
  // A row of parked cars along a front, first on one side of a road, then on the other if there is room.
  let region = where(n, k => wall[k] > KEEP * KEEP), off = null; // off: from the lanes that are done
  const strip = new Uint8Array(n), near = (KEEP + STRIP) ** 2;
  for (const way of [1, -1]) {
    const middle = squared(where(n, k => region[k] && clean[k]), w, h);
    const fits = PARKING.map(two => two.map(r => r && squared(where(n, k => middle[k] <= r * r), w, h)));
    for (let k = 4 * w; k < n - 4 * w; k++) {
      if (front[k] > near || way * (front[k + 4] - front[k - 4] + 0.4 * (front[k + 4 * w] - front[k - 4 * w])) <= 0) { continue; }
      if (PARKING.some(([a, b], i) => fits[i][0][k] <= a * a && (!b || fits[i][1][k] > b * b))) { strip[k] = 1; region[k] = 0; }
    }
    const rows = pieces(strip, w, h);
    for (let k = 0; k < n; k++) { if (strip[k] && rows.sizes[rows.of[k]] < 16) { strip[k] = 0; region[k] = 1; } }
    // They leave where the road would be closed by them.
    const open = mask => grow(shrink(mask, PAIR + 0.5), PAIR + 0.5);
    const before = open(where(n, k => (region[k] || strip[k]) && clean[k]));
    for (let turn = 0; turn < 4; turn++) {
      const after = open(where(n, k => region[k] && clean[k]));
      const lost = pieces(where(n, k => before[k] && !after[k] && !strip[k]), w, h);
      const back = grow(where(n, k => lost.sizes[lost.of[k]] > 3), 6);
      for (let k = 0; k < n; k++) { if (strip[k] && back[k]) { strip[k] = 0; region[k] = 1; } }
    }
  }
  // A lane at the kerb needs a road without trunks in it. Those further in may have a row of trees on their
  // left; where one of them stands in the way, it is taken for a wall and the lane is drawn again.
  for (let rank = 0; rank < RANKS; rank++) {
    const solid = where(n, k => !rank && !clean[k]);
    let found = [], inside;
    for (let turn = 0; turn < 6; turn++) {
      const net = roads(where(n, k => region[k] && !solid[k]), TURN[min(rank, 1)]);
      for (let k = 0; k < n; k++) { net[k] &= clean[k]; }
      const parts = pieces(net, w, h), holes = pieces(where(n, k => !net[k]), w, h);
      // A yard among the houses is no part of the network. A trunk between two lanes gets none of its own.
      const most = parts.sizes.reduce((a, b) => max(a, b), 0), least = rank ? 300 : most / 2;
      if (!most) { found = []; break; }
      const whole = where(n, k => net[k] ? parts.sizes[parts.of[k]] >= least : holes.sizes[holes.of[k]] < 400);
      const deep = squared(whole, w, h), beside = new Set();
      for (let k = 0; k < n; k++) { if (whole[k] && !net[k] && deep[k] < (RIM + ROOM + 0.5) ** 2) { beside.add(holes.of[k]); } }
      inside = squared(where(n, k => whole[k] && !(beside.has(holes.of[k]) && !net[k])), w, h);
      const round = shrink(grow(where(n, k => inside[k] > RIM * RIM), BEND), BEND);
      const area = where(n, k => inside[k] > RIM * RIM || (round[k] && may[k]));
      const d = squared(area, w, h), e = squared(where(n, k => !area[k]), w, h);
      // One that goes round in the middle of a junction leads nowhere.
      const at = ([x, z]) => floor(z) * w + floor(x), long = ring => ring.filter(p => within[at(p)]).length;
      found = outlines(Float32Array.from(d, (v, k) => sqrt(v) - sqrt(e[k])), w, h).map(ring => even(ring, 1))
        .filter(ring => long(ring) >= LOOP || (!rank && long(ring) < ring.length && ring.length >= SHORTEST))
        .map(ring => ease(even(soften(soften(ring, 12), 60, p => area[at(p)] && !(off?.[at(p)] < PASS ** 2)), 1), p => may[at(p)]));
      const met = new Set();
      for (const line of found) {
        for (const [x, z] of line) {
          for (let v = -2; v < 3; v++) { for (let u = -2; u < 3; u++) {
            const k = floor(z + v) * w + floor(x + u);
            if (!clean[k] && !solid[k] && u * u + v * v < 3) { met.add(k); }
          } }
        }
      }
      if (!met.size) { break; }
      const blocks = pieces(where(n, k => !clean[k]), w, h), hit = new Set([...met].map(k => blocks.of[k]));
      for (let k = 0; k < n; k++) { if (hit.has(blocks.of[k])) { solid[k] = 1; } }
    }
    for (const row of found) {
      const line = swerve(row, free, placed);
      placed.push(line);
      lanes.push({ rank, points: line.map(([x, z]) => [left + x, top + z]),
        away: line.map(([x, z]) => !within[floor(z) * w + floor(x)]) });
    }
    if (!found.length) { break; }
    const line = new Uint8Array(n).fill(1);
    for (const row of placed) { for (const [x, z] of row) { line[floor(z) * w + floor(x)] = 0; } }
    off = squared(line, w, h);
    region = where(n, k => inside[k] > LANE * LANE && off[k] > (LANE - RIM) ** 2);
  }

  // Kerbside places on the straight parts of a front.
  const bays = [], cell = (x, z) => floor(z) * w + floor(x);
  const used = new Uint8Array(n).fill(1);
  for (const { points } of lanes) { for (const [x, z] of points) { used[cell(x - left, z - top)] = 0; } }
  const lane = squared(used, w, h);
  for (const ring of outlines(Float32Array.from(front, d => sqrt(d) - SIDE), w, h)) {
    if (ring.length < SHORTEST) { continue; }
    const line = even(soften(even(ring, 1), 30), 1), m = line.length;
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
  return { lanes, bays, mouths: openings() };

  // The stretches of the edge that lanes cross, on a slant over more of it.
  function openings() {
    const sides = [[0, -1, z0], [0, 1, z1], [-1, 0, x0], [1, 0, x1]].map(([nx, nz, at]) => ({ nx, nz, at, spans: [] }));
    for (const { points, away } of lanes) {
      points.forEach(([x, z], i) => {
        const o = (i + 1) % points.length, [u, v] = points[o];
        if (away[i] === away[o]) { return; }
        const side = sides.reduce((a, b) => abs((b.nx ? x : z) - b.at) < abs((a.nx ? x : z) - a.at) ? b : a);
        const across = abs((side.nx ? u - x : v - z) / hypot(u - x, v - z));
        const half = 1.4 / max(0.15, across) + 1.2, middle = side.nx ? z : x;
        side.spans.push([middle - half, middle + half]);
      });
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
function swerve(points, room, placed) {
  const n = points.length, key = (x, z) => floor(x / PASS) + floor(z / PASS) * 4096;
  for (let turn = 0; turn < 8; turn++) {
    const near = new Map();
    for (const line of [...placed, points]) {
      line.forEach(([x, z], i) => {
        const k = key(x, z), o = { x, z, i: line === points ? i : -n };
        if (near.has(k)) { near.get(k).push(o); } else { near.set(k, [o]); }
      });
    }
    const free = (x, z, i) => {
      for (let v = -4096; v <= 4096; v += 4096) {
        for (let u = -1; u < 2; u++) {
          for (const o of near.get(key(x, z) + u + v) || []) {
            const along = o.i < 0 ? n : min((o.i - i + n) % n, (i - o.i + n) % n);
            if (along > 12 && (o.x - x) ** 2 + (o.z - z) ** 2 < PASS * PASS) { return false; }
          }
        }
      }
      return room(x, z);
    };
    const met = points.map(([x, z], i) => !free(x, z, i));
    if (!met.includes(true)) { break; }
    const across = points.map((p, i) => {
      const a = points[(i + n - 2) % n], b = points[(i + 2) % n], long = hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return [(b[1] - a[1]) / long, (a[0] - b[0]) / long];
    });
    const moved = new Float32Array(n);
    // A post and the next one within its swerve are passed on the same side, and so is what it meets there.
    const first = met.findIndex((v, i) => v && !Array.from({ length: SWERVE[0] }, (_, d) => met[(i + n - 1 - d) % n]).includes(true));
    for (let from = max(0, first), done = 0; done < n;) {
      const i = (from + done) % n;
      if (!met[i]) { done++; continue; }
      let size = 1;
      for (let d = 1; d < min(n - done, size + SWERVE[0]); d++) { if (met[(i + d) % n]) { size = d + 1; } }
      const [way] = ASIDE.map((most, j) => [1, -1].map(side => around(i, size, side, most, SWERVE[j]))
        .filter(Boolean).sort((a, b) => a.most - b.most)[0]).filter(Boolean);
      way?.far.forEach((far, d) => {
        const k = (i + d + n) % n;
        if (abs(far) > abs(moved[k])) { moved[k] = far; }
      });
      done += size;
    }
    if (!moved.some(v => v)) { break; }
    points = points.map(([x, z], i) => [x + moved[i] * across[i][0], z + moved[i] * across[i][1]]);

    // How far each point goes to one side, or null where that leads nowhere.
    function around(i, size, side, limit, ramp) {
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
        for (let d = low - (t ? ramp : 0); d <= high + (t ? ramp : 0); d++) {
          const k = (i + d + n) % n, [x, z] = points[k], [u, v] = across[k], was = aside(d);
          let far = was;
          while (far < limit && !free(x + side * far * u, z + side * far * v, k)) { far += 0.2; }
          if (far >= limit || high - low > 90) { return null; }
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
function ease(points, free) {
  const n = points.length, reach = 3;
  const sharp = i => {
    const a = points[(i + n - reach) % n], p = points[i], b = points[(i + reach) % n];
    const u = p[0] - a[0], v = p[1] - a[1], x = b[0] - p[0], z = b[1] - p[1];
    return abs(atan2(u * z - v * x, u * x + v * z)) * BEND > reach;
  };
  for (let t = 0; t < 200; t++) {
    const pull = new Uint8Array(n);
    let any = false;
    for (let i = 0; i < n; i++) {
      if (sharp(i)) { any = true; for (let d = -6; d <= 6; d++) { pull[(i + d + n) % n] = 1; } }
    }
    if (!any) { break; }
    points = points.map((p, i) => {
      if (!pull[i]) { return p; }
      const a = points[(i + n - 1) % n], b = points[(i + 1) % n];
      const q = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      return free(q) || !free(p) ? q : p;
    });
  }
  return even(points, 1);
}

// The closed lines on which a field is 0, with what is below it on their right as seen on a map.
function outlines(field, w, h) {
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
    for (let i = 0; i < w - 1; i++) {
      const a = j * w + i, b = a + 1, c = b + w, d = a + w;
      const top = [a, b], right = [b, c], bottom = [d, c], left = [a, d];
      const code = (field[a] > 0) + 2 * (field[b] > 0) + 4 * (field[c] > 0) + 8 * (field[d] > 0);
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

// The same closed line in equal steps, and with its corners rounded off.
function even(ring, step) {
  const sums = [0], n = ring.length;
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
function soften(points, times, free = () => true) {
  const n = points.length;
  for (; times > 0; times--) {
    points = points.map((p, i) => {
      const a = points[(i + n - 1) % n], b = points[(i + 1) % n];
      const q = [(a[0] + 2 * p[0] + b[0]) / 4, (a[1] + 2 * p[1] + b[1]) / 4];
      return free(q, i) ? q : p;
    });
  }
  return points;
}

const LONG = CAR.long, WIDE = CAR.wide;
const TILE = 4;
const loop = (s, n) => ((s % n) + n) % n;
const turned = (a, b) => atan2(sin(b - a), cos(b - a));
const tile = (x, z, size) => floor(x / size) + floor(z / size) * 65536;
function put(map, key, value) { if (!map.has(key)) { map.set(key, []); } map.get(key).push(value); }

export function curve({ points, rank = 0, away = [] }) {
  const n = points.length, tiles = new Map();
  let length = 0, x = 0, z = 0;
  points.forEach((p, i) => {
    const q = points[(i + 1) % n];
    length += hypot(q[0] - p[0], q[1] - p[1]);
    x += p[0] / n; z += p[1] / n;
    put(tiles, tile(p[0], p[1], TILE), i);
  });
  const step = length / n, round = i => (i + 2 * n) % n;
  const yaws = points.map((_, i) => {
    const a = points[round(i - 1)], b = points[round(i + 1)];
    return atan2(a[1] - b[1], b[0] - a[0]);
  });
  // The nose and the tail swing out where the lane turns.
  const bends = yaws.map((_, i) => min(0.6, abs(turned(yaws[round(i - 2)], yaws[round(i + 2)])) / (4 * step) * LONG * LONG / 2));
  const swing = bends.map((_, i) => { let most = 0; for (let d = -3; d < 4; d++) { most = max(most, bends[round(i + d)]); } return most; });
  function at(s) {
    const t = loop(s, length) / step, i = min(n - 1, floor(t)), k = t - i, a = points[i], b = points[(i + 1) % n];
    return { x: a[0] + k * (b[0] - a[0]), z: a[1] + k * (b[1] - a[1]), yaw: yaws[i] + k * turned(yaws[i], yaws[(i + 1) % n]) };
  }
  function beside(px, pz, out, within = TILE) {
    let best = (within + step / 2) ** 2, near = -1;
    const look = i => {
      const d = (points[i][0] - px) ** 2 + (points[i][1] - pz) ** 2;
      if (d < best) { best = d; near = i; }
    };
    const far = ceil((within + step / 2) / TILE);
    if (far > 6) { for (let i = 0; i < n; i++) { look(i); } }
    else {
      for (let v = -far; v <= far; v++) {
        for (let u = -far; u <= far; u++) { tiles.get(tile(px + u * TILE, pz + v * TILE, TILE))?.forEach(look); }
      }
    }
    if (near < 0) { out.off = within - WIDE - 0.6; return; }
    let gap = Infinity;
    for (const i of [round(near - 1), near]) {
      const a = points[i], b = points[(i + 1) % n], dx = b[0] - a[0], dz = b[1] - a[1];
      const k = max(0, min(1, ((px - a[0]) * dx + (pz - a[1]) * dz) / (dx * dx + dz * dz)));
      const d = hypot(a[0] + k * dx - px, a[1] + k * dz - pz);
      if (d < gap) { gap = d; out.s = (i + k) * step; }
    }
    out.off = gap - WIDE - swing[near];
  }
  const wide = points.reduce((most, p) => max(most, hypot(p[0] - x, p[1] - z)), 0) + LONG;
  return { at, beside, length, x, z, wide, rank, away: s => Boolean(away[min(n - 1, floor(loop(s, length) / step))]) };
}

export const STEP = 0.5; // m between two poses of a link
export const SLOT = 6;   // m of a lane that share the turns found from it
const TIGHT = 3;         // m: the sharpest bend of a link

export function links(lanes, clear) {
  const marks = new Map(), found = new Map(), spot = { s: 0, off: 0 };
  for (const lane of lanes) {
    for (let s = 0; s < lane.length - 1; s += 3) {
      const p = lane.at(s);
      put(marks, tile(p.x, p.z, 8), { lane, s, ...p });
    }
  }
  // Poses at equal steps along a row of points, or nothing where a car cannot follow it.
  function row(points, start, end) {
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
  // `from`, `s`: where it leaves; `lane`, `to`: where it arrives.
  function link(way, from, s, lane, to) {
    const long = (way.length - 1) * STEP, cuts = [];
    for (const o of lanes) {
      let cut = null;
      for (let i = 0; i < way.length; i += 2) {
        const m = i * STEP;
        o.beside(way[i].x, way[i].z, spot);
        const apart = (a, b) => { const d = loop(a - b, o.length); return min(d, o.length - d); };
        if (spot.off > WIDE + 0.4 || (o === from && apart(spot.s, s + m) < 5) || (o === lane && apart(spot.s, to - long + m) < 5)) { continue; }
        if (!cut || apart(spot.s, cut.s) > cut.half + 6) { cuts.push(cut = { lane: o, s: spot.s, half: 0, from: m, to: m }); }
        const d = loop(spot.s - cut.s + o.length / 2, o.length) - o.length / 2;
        if (abs(d) > cut.half) { const grown = (abs(d) - cut.half) / 2; cut.s += d > 0 ? grown : -grown; cut.half += grown; }
        cut.to = m;
      }
    }
    // Beside the lane it leads to, a car there may be ahead of it. Else nobody may be there before its end.
    const p = lane.at(to - long), beside = hypot(p.x - way[0].x, p.z - way[0].z) < 5;
    return { way, long, from, begin: s, lane, to, cuts, room: beside ? 0 : long, round: beside && lane === from };
  }
  function arc(a, b) { // from a pose to a pose, as wide as they allow
    const reach = 0.39 * hypot(b.x - a.x, b.z - a.z), points = [];
    const c = [a.x + reach * cos(a.yaw), a.z - reach * sin(a.yaw)], d = [b.x - reach * cos(b.yaw), b.z + reach * sin(b.yaw)];
    for (let i = 0; i <= 48; i++) {
      const t = i / 48, u = 1 - t, [p, q, r, s] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
      points.push([p * a.x + q * c[0] + r * d[0] + s * b.x, p * a.z + q * c[1] + r * d[1] + s * b.z]);
    }
    return row(points, a.yaw, b.yaw);
  }
  const KINDS = {
    on: (u, v, t) => abs(t) < 0.5 && u > 10 && u < 30 && abs(v) < 4.5 ? abs(v) + 5 * abs(t) + abs(u - 17) / 4 : Infinity,
    left: (u, v, t) => t > 0.9 && t < 2.2 && u > 6 && u < 22 && v < -5 && v > -22 ? abs(v + 11) + abs(u - 11) + 4 * abs(t - 1.57) : Infinity,
    right: (u, v, t) => t < -0.9 && t > -2.2 && u > 5 && u < 18 && v > 5 && v < 18 ? abs(v - 8) + abs(u - 8) + 4 * abs(t + 1.57) : Infinity,
  };
  function turns(lane, s) {
    const slot = floor(loop(s, lane.length) / SLOT), key = lanes.indexOf(lane) * 65536 + slot;
    if (found.has(key)) { return found.get(key); }
    const result = {}, begin = slot * SLOT, a = lane.at(begin);
    found.set(key, result);
    if (lane.away(begin)) { return result; }
    const c = cos(a.yaw), d = sin(a.yaw), lists = { on: [], left: [], right: [] };
    for (let i = -4; i <= 4; i++) {
      for (let j = -4; j <= 4; j++) {
        for (const o of marks.get(tile(a.x + 8 * i, a.z + 8 * j, 8)) ?? []) {
          const x = o.x - a.x, z = o.z - a.z, u = x * c - z * d, v = x * d + z * c, t = turned(a.yaw, o.yaw);
          for (const kind in KINDS) {
            const cost = KINDS[kind](u, v, t);
            // The lane itself leads there as directly, or it is the one next to it.
            if (cost === Infinity || (o.lane === lane && loop(o.s - begin, lane.length) < 1.4 * hypot(u, v) + 8)) { continue; }
            if (o.lane !== lane && kind === "on") {
              o.lane.beside(a.x, a.z, spot, 5);
              if (spot.off < 3.4 && cos(o.lane.at(spot.s).yaw - a.yaw) > 0.8) { continue; }
            }
            lists[kind].push({ o, cost });
          }
        }
      }
    }
    for (const kind in lists) {
      for (const { o } of lists[kind].sort((a, b) => a.cost - b.cost).slice(0, 8)) {
        const way = !o.lane.away(o.s) && arc(a, o);
        if (way) { result[kind] = link(way, lane, begin, o.lane, o.s); break; }
      }
    }
    return result;
  }
  const smooth = k => k * k * (3 - 2 * k);
  function side(lane, s, d) {
    const a = lane.at(s), result = [];
    for (const o of lanes) {
      if (o === lane) { continue; }
      const p = lane.at(s + d);
      o.beside(p.x, p.z, spot, 6);
      const to = spot.s, q = spot.off < 4.4 ? o.at(to) : null;
      if (!q || cos(q.yaw - p.yaw) < 0.85 || hypot(q.x - p.x, q.z - p.z) < 2) { continue; }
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
    return result;
  }
  function over(lane, s, d, on) {
    const whole = 2 * d + on;
    for (const far of [3.1, 2.7]) {
      const points = [];
      for (let i = 0; i <= 64; i++) {
        const m = whole * i / 64, p = lane.at(s + m), w = far / 2 * (1 - cos(PI * min(1, m / d, (whole - m) / d)));
        points.push([p.x - w * sin(p.yaw), p.z - w * cos(p.yaw)]);
      }
      // Without the bends of the lane itself.
      const way = row(soften(points, 30, (_, i) => i > 1 && i < 63), lane.at(s).yaw, lane.at(s + whole).yaw);
      if (way) { return [link(way, lane, s, lane, loop(s + whole, lane.length))]; }
    }
    return [];
  }
  return { turns, side, over };
}
