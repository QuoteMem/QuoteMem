/* How one person or pet walks in the real skin (real.js); plain data in
   metres on the ground, no three.js, so it is tested in Node. Who gathers where, and who greets
   whom, is real-meet.js.

   A walk: the body turns toward its way first, sets off once it faces it (TURN_OK), follows a
   rounded way round whoever stands between, slows down over the last steps, stops on the spot and
   turns to whom it came for. The body goes its way here and its legs follow it (real-gait.js), so the
   feet hold the ground at any speed.

   approach(dist, v, dt, {speed, accel, brake}) → {v, step}: one step of a walk of `dist` left
   turn(yaw, spin, want, dt) → {yaw, spin}: one step of turning on the spot, the short way round
   route(from, to, {around, lead, walls}) → way: round the circles in `around` ([{x, z, r}]), its corners
     rounded; `lead`: corners it goes by first (where a walker under way was going anyway); `walls`
     (createWalls): round them too, else what walls.way answered. way: {points, at: distances, length}
   createWalls(open, search) → walls: the ways through a town (below)
   along(way, s) → {x, z, heading} · createWalker({x, z, yaw}) → walker (below)
   createFreeWalk(x, z, yaw) → the user's own walk, steered by hand (at the end) */

import { createLegs } from "./real-gait.js";
import { createStance } from "./real-stance.js";

const TAU = Math.PI * 2;
export const TURN_OK = (25 * Math.PI) / 180; // facing its way this well, a body sets off
const TURN_BACK = (70 * Math.PI) / 180;      // a new way farther round than this: stop and turn first
const WALK = Object.freeze({ accel: 1.3, brake: 0.95 }); // m/s²: the last two steps or so slow down
const HARD = 2.4;        // m/s²: how fast a body can stop for somebody in its way
const SPIN = 2.9;        // rad/s at most while turning on the spot
const CORNER = 0.75;     // m: how far before and after a corner the way bends
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

/* the angle from a to b, the short way round (-π..π) */
export function angleTo(a, b) { const d = (b - a) % TAU; return d > Math.PI ? d - TAU : d < -Math.PI ? d + TAU : d; }

export function approach(dist, v, dt, { speed, accel, brake = accel }) {
  if (dist <= 0 || dt <= 0) { return { v: dist <= 0 ? 0 : v, step: 0 }; }
  const top = Math.min(speed, Math.sqrt(2 * brake * dist));
  const slower = Math.max(top, v - Math.max(brake, HARD) * dt); // asked to slow down (a yield): never at once
  const nv = Math.max(Math.min(slower, v + accel * dt), Math.min(top, 0.15 * speed));
  const step = Math.min(dist, nv * dt);
  return { v: step >= dist ? 0 : nv, step };
}

export function turn(yaw, spin, want, dt, most = SPIN) {
  const d = angleTo(yaw, want);
  if (dt <= 0) { return { yaw, spin }; }
  const ask = clamp(d * 4.5, -most, most);
  const s = spin + clamp(ask - spin, -14 * dt, 14 * dt);
  const step = s * dt;
  if (Math.abs(step) >= Math.abs(d) && step * d >= 0) { return { yaw: want, spin: 0 }; } // never past it
  return { yaw: yaw + step, spin: s };
}

/* The way ---- */
const gapTo = (o, a, b) => { // how near the centre of o comes to the line from a to b
  const dx = b.x - a.x; const dz = b.z - a.z; const l2 = dx * dx + dz * dz;
  const t = l2 < 1e-12 ? 0 : clamp(((o.x - a.x) * dx + (o.z - a.z) * dz) / l2, 0, 1);
  return Math.sqrt((o.x - a.x - dx * t) ** 2 + (o.z - a.z - dz * t) ** 2); // much faster than Math.hypot
};
// the shortest way from a to b that keeps out of the circles, as corners (b last); a circle it
// cannot keep out of costs more than any way round
function bend(a, b, around, depth, free = () => true) {
  let hit = null; let worst = 1e-6;
  for (const o of around) { const deep = o.r - gapTo(o, a, b); if (deep > worst) { worst = deep; hit = o; } }
  const wall = !hit && !free(a, b);
  const direct = { corners: [b], cost: Math.hypot(b.x - a.x, b.z - a.z) + (hit ? 8 + 10 * worst : wall ? 12 : 0), blocked: Boolean(hit) || wall };
  if (!hit || depth === 0) { return direct; }
  const len = Math.hypot(b.x - a.x, b.z - a.z) || 1;
  const nx = -(b.z - a.z) / len; const nz = (b.x - a.x) / len;
  const near = (hit.x - a.x) * nx + (hit.z - a.z) * nz; // which side of the line the circle's centre is on
  let best = direct;
  for (const side of near > 0 ? [-1, 1] : [1, -1]) {
    const w = { x: hit.x + nx * side * hit.r * 1.18, z: hit.z + nz * side * hit.r * 1.18 };
    const first = bend(a, w, around, depth - 1, free);
    if (first.cost >= best.cost) { continue; }
    const rest = bend(w, b, around, depth - 1, free);
    const cost = first.cost + rest.cost;
    if (cost < best.cost - 1e-9) { best = { corners: [...first.corners, ...rest.corners], cost, blocked: first.blocked || rest.blocked }; }
  }
  return best;
}
/* The way out of a crowd, where going round one after the other finds none: the shortest way over a
   fine grid that keeps out of every circle, its corners pulled straight; null when there is none. */
const GRIDS = [[0.14, 2.6], [0.14, 7], [0.08, 2.6]]; // [its step, how far beside the line it looks] (m): the last for one who squeezes through
function thread(a, b, around, free, open, wide) {
  const squeezes = around.some((o) => o.r < 0.5);
  for (const [cell, beside] of !wide ? GRIDS.slice(0, 1) : squeezes ? GRIDS : GRIDS.slice(0, 2)) {
    const corners = threadOn(cell, beside, a, b, around, free, open);
    if (corners) { return corners; }
  }
  return null;
}
function threadOn(CELL, beside, a, b, around, free = () => true, open = () => true) {
  const x0 = Math.min(a.x, b.x) - beside; const z0 = Math.min(a.z, b.z) - beside;
  const nx = Math.ceil((Math.max(a.x, b.x) + beside - x0) / CELL) + 1; const nz = Math.ceil((Math.max(a.z, b.z) + beside - z0) / CELL) + 1;
  const cell = (p) => Math.round((p.z - z0) / CELL) * nx + Math.round((p.x - x0) / CELL);
  const at = (c) => ({ x: x0 + (c % nx) * CELL, z: z0 + Math.floor(c / nx) * CELL });
  const shut = new Uint8Array(nx * nz); const from = cell(a); const to = cell(b);
  for (const o of around) {
    const i0 = Math.max(0, Math.floor((o.x - o.r - x0) / CELL)); const i1 = Math.min(nx - 1, Math.ceil((o.x + o.r - x0) / CELL));
    const j0 = Math.max(0, Math.floor((o.z - o.r - z0) / CELL)); const j1 = Math.min(nz - 1, Math.ceil((o.z + o.r - z0) / CELL));
    for (let j = j0; j <= j1; j++) { for (let i = i0; i <= i1; i++) { if ((x0 + i * CELL - o.x) ** 2 + (z0 + j * CELL - o.z) ** 2 < o.r * o.r) { shut[j * nx + i] = 1; } } }
  }
  shut[from] = 0; shut[to] = 0;
  const seen = new Uint8Array(nx * nz); // the walls are only looked up where the way comes by
  const wall = (c) => { if (!seen[c]) { const p = at(c); seen[c] = c === from || c === to || open(p.x, p.z) ? 1 : 2; } return seen[c] === 2; };
  const cost = new Float32Array(nx * nz).fill(Infinity); const back = new Int32Array(nx * nz).fill(-1);
  const line = new Map(); // the open cells by their cost in steps of a cell: the nearest first
  const far = (c) => { const x = x0 + (c % nx) * CELL - b.x; const z = z0 + Math.floor(c / nx) * CELL - b.z; return Math.sqrt(x * x + z * z); };
  const push = (c, least) => { const k = Math.max(least, Math.floor((cost[c] + far(c)) / CELL * 2)); if (!line.has(k)) { line.set(k, []); } line.get(k).push(c); return k; };
  cost[from] = 0; let k = push(from, 0); let most = k;
  for (; k <= most && cost[to] === Infinity; k++) {
    const cells = line.get(k) || []; // (a cell may join it while it is walked)
    for (let n = 0; n < cells.length; n++) {
      const c = cells[n]; const i = c % nx; const j = Math.floor(c / nx);
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          if ((!di && !dj) || i + di < 0 || i + di >= nx || j + dj < 0 || j + dj >= nz) { continue; }
          const d = (j + dj) * nx + i + di; const g = cost[c] + (di && dj ? CELL * Math.SQRT2 : CELL);
          if (shut[d] || g >= cost[d] - 1e-6 || wall(d)) { continue; }
          cost[d] = g; back[d] = c; most = Math.max(most, push(d, k));
        }
      }
    }
  }
  if (cost[to] === Infinity) { return null; }
  const steps = []; for (let c = back[to]; c >= 0 && c !== from; c = back[c]) { steps.push(at(c)); }
  steps.reverse(); steps.push(b);
  const clear = (p, q) => around.every((o) => gapTo(o, p, q) >= Math.min(o.r - 0.03, Math.hypot(p.x - o.x, p.z - o.z) - 0.02, Math.hypot(q.x - o.x, q.z - o.z) - 0.02)) && free(p, q);
  const corners = []; let here = a;
  for (let i = 0; i < steps.length;) { let j = steps.length - 1; while (j > i && !clear(here, steps[j])) { j -= 1; } corners.push(steps[j]); here = steps[j]; i = j + 1; }
  return corners;
}
export function route(from, to, { around = [], lead = [], walls = null } = {}) {
  const a = { x: from.x, z: from.z }; const b = { x: to.x, z: to.z };
  const start = lead.length ? lead[lead.length - 1] : a;
  const by = walls ? walls.way(start, b, around, to) : [];
  if (!by) { return by; }
  // one that already stands within a circle, or whose place is in one, only keeps from going deeper
  const circles = around.map((o) => ({ x: o.x, z: o.z, r: Math.min(o.r, Math.hypot(o.x - a.x, o.z - a.z) - 0.01, Math.hypot(o.x - b.x, o.z - b.z) - 0.01) })).filter((o) => o.r > 0.05);
  const corners = [a, ...lead];
  const free = walls ? (p, q) => walls.lane(p, q, a, b) : undefined;
  const open = walls ? (x, z) => walls.free(x, z, a, b) : undefined;
  let here = start; const tight = new Set();
  for (const next of [...by, b]) {
    const round = bend(here, next, circles, 4, free);
    if (round.blocked && walls && !walls.turn(to)) { return undefined; }
    const through = round.blocked ? thread(here, next, circles, free, open, walls?.wide()) : null;
    if (through) { through.forEach((p) => tight.add(p)); } // in a crowd the corners are tight
    // No way round the crowd that keeps off the walls: the one the walls leave, and it waits before whoever stands there.
    const cut = walls && !through && round.corners.some((c, i, all) => !free(all[i - 1] || here, c));
    corners.push(...(through || (cut ? [next] : round.corners))); here = next;
  }
  const points = [a];
  const add = (x, z) => { const p = points[points.length - 1]; if (Math.hypot(x - p.x, z - p.z) > 1e-4) { points.push({ x, z }); } };
  for (let i = 1; i < corners.length - 1; i++) { // each corner a short curve
    const p = corners[i - 1]; const c = corners[i]; const n = corners[i + 1]; const wide = tight.has(c) || by.includes(c) ? 0.25 : CORNER;
    const la = Math.hypot(c.x - p.x, c.z - p.z) || 1; const lb = Math.hypot(n.x - c.x, n.z - c.z) || 1;
    const ca = Math.min(wide, la * 0.48) / la; const cb = Math.min(wide, lb * 0.48) / lb;
    const s = { x: c.x + (p.x - c.x) * ca, z: c.z + (p.z - c.z) * ca }; const e = { x: c.x + (n.x - c.x) * cb, z: c.z + (n.z - c.z) * cb };
    for (let k = 0; k <= 8; k++) { const t = k / 8; const u = 1 - t; add(u * u * s.x + 2 * u * t * c.x + t * t * e.x, u * u * s.z + 2 * u * t * c.z + t * t * e.z); }
  }
  add(b.x, b.z);
  return measure(points);
}
/* Walls: where the open ground is known (open(x, z, r): room for a circle there), a way keeps off
   everything that stands on it. Where the straight line is not free, `search` finds the way round
   (real-life.js directions). Searches are slow, so in one step only one body searches, and it takes one
   look after the other in as many steps, a look at a long way in several (while the body stands):
   refill() begins a step, turn(who) says whether it is who's.
   walls.way(from, to, around, who) → the corners between them; null: there is no way; undefined: ask again
   next step. A body that already stands too near a wall, or whose place is, may leave and reach it. */
const CLEARANCE = 0.34;  // m from a wall to the middle of who walks along it
// [how near a wall an end is, how far (m) from there the way may be as near]; in a wall: it does not count there
const EDGE = 0.6; const TIGHT = [[CLEARANCE, 1.5], [0.29, 1.5], [0.24, 1.5], [0.12, EDGE], [0, EDGE]];
// [grid (m), how much longer than the straight line, round whoever stands there]: a narrow way shows only
// in the finer steps, looked for near the straight line. A place shut in by people is reached as far as
// the walls allow: they are walked round once it is there.
const LOOKS = [[1, 90, true], [0.5, 8, true], [1, 90, false], [0.5, 8, false]];
const LONG = 40;         // m in a straight line: from here on one look may take LONG_STEPS steps
const LONG_STEPS = 10;
export function createWalls(open, search) {
  let whose = null; let last = null; let rest = 0; // a wide look round a crowd costs: one in so many steps
  const looked = new WeakMap(); // the look it is at, and the rest of a long one
  const near = (x, z, p) => {
    const d = Math.hypot(x - p.x, z - p.z);
    if (d >= TIGHT[0][1]) { return false; }
    const end = TIGHT.find(([m]) => open(p.x, p.z, m));
    return end ? d < end[1] && open(x, z, end[0]) : d < EDGE;
  };
  const free = (x, z, from, to) => open(x, z, CLEARANCE) || near(x, z, from) || near(x, z, to);
  const lane = (a, b, from = a, to = b) => {
    const n = Math.ceil(Math.hypot(b.x - a.x, b.z - a.z) / 0.25);
    for (let i = 1; i <= n; i++) { if (!free(a.x + (b.x - a.x) * i / n, a.z + (b.z - a.z) * i / n, from, to)) { return false; } }
    return true;
  };
  // → the corners, null: none, or a function: the look goes on in the next step
  function find(from, to, around, [cell, detour, crowd]) {
    const straight = Math.hypot(to.x - from.x, to.z - from.z);
    const others = !crowd ? [] : around.map((o) => ({ x: o.x, z: o.z, r2: (Math.min(o.r, Math.hypot(from.x - o.x, from.z - o.z)) - 0.05) ** 2 }));
    const known = new Map();
    const look = (x, z) => Math.hypot(x - from.x, z - from.z) + Math.hypot(x - to.x, z - to.z) < straight + detour
      && !others.some((o) => (x - o.x) ** 2 + (z - o.z) ** 2 < o.r2) && (open(x, z, 0.4) || near(x, z, from));
    const clear = (u, v) => {
      const key = Math.round((u - from.x / cell) * 2) + 65536 * Math.round((v - from.z / cell) * 2);
      let ok = known.get(key); if (ok === undefined) { ok = look(u * cell, v * cell); known.set(key, ok); }
      return ok;
    };
    const later = {}; let left = straight > LONG && cell === 1 ? LONG_STEPS : 1;
    const told = (path) => {
      left -= 1;
      if (!path.length) { return left && later.go ? () => told(later.go()) : null; }
      const steps = [...path.slice(1).map((p) => ({ x: p.x * cell, z: p.z * cell })), to]; const corners = []; let here = from;
      for (let i = 0; i < steps.length;) { let j = Math.min(steps.length - 1, i + 60); while (j > i && !lane(here, steps[j], from, to)) { j -= 1; } corners.push(steps[j]); here = steps[j]; i = j + 1; }
      return corners.slice(0, -1);
    };
    return told(search({ x: from.x / cell, z: from.z / cell }, { x: to.x / cell, z: to.z / cell }, clear, (p) => Math.hypot(p.x * cell - to.x, p.z * cell - to.z) < 1.3 && lane({ x: p.x * cell, z: p.z * cell }, to, from, to), later));
  }
  const turn = (who) => { whose ??= who; return whose === who; };
  return {
    open, free, lane, turn,
    refill() { whose = last = null; rest -= 1; },
    wide() { if (rest > 0) { return false; } rest = 12; return true; },
    way(from, to, around = [], who = to) {
      if (lane(from, to)) { looked.delete(who); return []; }
      const key = [from.x, from.z, to.x, to.z].join();
      if (last?.key === key) { return last.by; }
      if (!turn(who)) { return undefined; }
      const at = looked.get(who) ?? { n: 0 }; const on = at.key === key && at.go; const n = on ? at.n : at.n + 1;
      let by = on ? on() : n > LOOKS.length ? null : find(from, to, around, LOOKS[n - 1]);
      const go = typeof by === "function" && by;
      if (!go && (by || n >= LOOKS.length)) { looked.delete(who); } else { looked.set(who, { n, key, go }); by = undefined; }
      last = { key, by };
      return by;
    },
  };
}

function spot(way, s) {
  const { points, at } = way; const n = points.length;
  if (n < 2) { return { ...points[0], i: 0 }; }
  let i = 1;
  while (i < n - 1 && at[i] < s) { i += 1; }
  const k = clamp((s - at[i - 1]) / Math.max(1e-9, at[i] - at[i - 1]), 0, 1);
  return { x: points[i - 1].x + (points[i].x - points[i - 1].x) * k, z: points[i - 1].z + (points[i].z - points[i - 1].z) * k, i };
}
// the way from distance a to b, as corners
function part(way, a, b) {
  const p = spot(way, a); const q = spot(way, b);
  return [{ x: p.x, z: p.z }, ...way.points.filter((_, i) => way.at[i] > a + 1e-3 && way.at[i] < b - 1e-3), { x: q.x, z: q.z }];
}
function measure(points) {
  const at = [0];
  for (let i = 1; i < points.length; i++) { at.push(at[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].z - points[i - 1].z)); }
  return { points, at, length: at[at.length - 1] };
}
export function along(way, s) {
  const p = spot(way, s);
  // it looks a little ahead, so the body leans into a bend before it
  const q = spot(way, Math.min(way.length, s + 0.3)); const back = spot(way, Math.max(0, Math.min(s, way.length - 0.05)));
  return { x: p.x, z: p.z, heading: Math.atan2(q.x - back.x, q.z - back.z) };
}

/* One walker ----
   walker.go(place, around): walk to {x, z} and there turn to place.yaw, round the circles around()
     gives when the way is laid; called again while it walks it carries on from where it is, in stride
     when the new way lies ahead, else stopping first (short of whoever stands there). again(): the
     same walk by a new way. With `walls` (createWalls) the way keeps off them; lost: there is none, and
     it stands where it could stop.
   walker.step(dt, {gait, motion, yieldTo (0..1 of its speed), most (metres at most), reduced})
     → metres moved. Optional motion sets speed, accel, brake and spin. It keeps: x, z, yaw,
     moving (on its way, the turn before the first step included), walking (a step was taken), held
     (standing on its way, to let another pass), legs (real-gait.js). ahead(m): where it is `m` metres on (on(m): without its heading).
     comes(o, r, end): whether it still comes within r of o on its way, or on the straight line to `end`
     while it has none.
   walker.put(x, z): set down there, standing. walker.coast(): one that somebody else moved stops from
     its speed, straight ahead. */
export function createWalker({ x = 0, z = 0, yaw = 0 } = {}) {
  const w = { x, z, yaw, spin: 0, v: 0, legs: createLegs(), moving: false, walking: false, held: false, lost: false, phase: "stand" };
  let goal = { x, z, yaw: null }; let circles = () => []; let walls = null; let way = null; let s = 0; let stale = false; let brake = WALK.brake;
  function plan(motion) {
    const around = circles();
    const dist = Math.hypot(goal.x - w.x, goal.z - w.z);
    if (w.v > 0.12 && way) { // under way: carry on, or stop first when the new way lies behind
      // either way a few more steps where it was going: that way was clear of everybody
      const stop = Math.max(0.02, Math.min((w.v * w.v) / (2 * motion.brake), way.length - s));
      const lead = part(way, s, Math.min(way.length, s + Math.min(0.4, 0.15 + 0.2 * w.v, dist * 0.3))).slice(1);
      const from = lead[lead.length - 1]; const next = dist > 0.05 ? route(from, goal, { around, walls }) : null;
      const halt = !next || next.length < 0.05 || dist < stop || Math.abs(angleTo(w.yaw, along(next, 0).heading)) > TURN_BACK;
      const on = halt ? null : route(w, goal, { around, lead, walls });
      if (next === undefined || on === undefined) { return; } // the search waits its turn: on as before
      stale = false; brake = motion.brake;
      if (halt) {
        way = measure(part(way, s, s + stop)); brake = (w.v * w.v) / (2 * stop); w.phase = "stop";
      } else { way = on; w.phase = "walk"; }
      s = 0;
      return;
    }
    const next = dist < 0.02 ? null : route(w, goal, { around, walls });
    if (next === undefined) { return; }
    stale = false; brake = motion.brake; w.v = 0; way = next; s = 0;
    w.lost = !next && dist >= 0.02; w.phase = next ? "turn" : "stand";
  }
  w.go = (place, around = () => [], by = null) => {
    const moved = Math.hypot(place.x - goal.x, place.z - goal.z) > 0.01;
    goal = { x: place.x, z: place.z, yaw: Number.isFinite(place.yaw) ? place.yaw : null };
    circles = around; walls = by; w.lost = false;
    if (moved || (!way && Math.hypot(goal.x - w.x, goal.z - w.z) >= 0.02)) { stale = true; w.moving = true; }
  };
  w.again = () => { if (way) { stale = true; } };
  w.ahead = (m) => (way ? along(way, Math.min(way.length, s + m)) : w);
  w.on = (m) => (way ? spot(way, Math.min(way.length, s + m)) : w);
  w.comes = (o, r, end) => (way ? part(way, s, way.length) : [w, end]).some((p, i, list) => gapTo(o, list[i - 1] || p, p) < r);
  w.put = (px, pz) => { w.x = px; w.z = pz; w.v = 0; w.legs.rest(); w.moving = false; w.walking = false; w.held = false; w.lost = false; w.phase = "stand"; way = null; stale = false; goal = { x: px, z: pz, yaw: goal.yaw }; };
  w.coast = () => {
    if (w.v < 0.05) { w.v = 0; way = null; w.phase = "stand"; return; }
    brake = 6;
    const m = (w.v * w.v) / (2 * brake);
    way = measure([{ x: w.x, z: w.z }, { x: w.x + Math.sin(w.yaw) * m, z: w.z + Math.cos(w.yaw) * m }]);
    s = 0; w.phase = "stop"; w.moving = true;
  };
  w.goal = () => goal;
  w.way = () => way;
  w.left = () => (way ? way.length - s : 0);
  // how it stands toward `goal.yaw`: the angle still to turn
  w.off = () => (goal.yaw === null ? 0 : Math.abs(angleTo(w.yaw, goal.yaw)));
  w.step = (dt, {
    gait, motion = WALK, yieldTo = 1, most = Infinity, reduced = false,
  } = {}) => {
    w.walking = false; w.held = false;
    if (reduced) { // nobody walks: where they stand, turned to whom they look at
      if (way || stale) { way = null; stale = false; }
      w.v = 0; w.legs.rest(); w.spin = 0; w.moving = false; w.phase = "stand"; goal = { x: w.x, z: w.z, yaw: goal.yaw };
      if (goal.yaw !== null) { w.yaw = goal.yaw; }
      return 0;
    }
    if (dt <= 0) { return 0; }
    if (stale) { plan(motion); }
    let moved = 0;
    if (w.phase === "turn" || w.phase === "stand") {
      const want = w.phase === "turn" ? along(way, 0).heading : goal.yaw === null || stale ? w.yaw : goal.yaw;
      const r = turn(w.yaw, w.spin, want, dt, motion.spin); w.yaw = r.yaw; w.spin = r.spin;
      if (w.phase === "turn" && Math.abs(angleTo(w.yaw, want)) < TURN_OK) { w.phase = "walk"; }
    } else {
      const left = way.length - s;
      const top = motion.speed ?? gait.natural * (1.06 + 0.16 * clamp((way.length - 4) / 8, 0, 1));
      const speed = top * clamp(yieldTo, 0, 1);
      const r = approach(left, w.v, dt, { speed, accel: motion.accel, brake });
      moved = Math.min(r.step, most); s += moved; w.v = r.v; w.walking = moved > 0; w.held = yieldTo <= 0 && w.v < 0.05;
      const p = along(way, s); w.x = p.x; w.z = p.z;
      const t = turn(w.yaw, w.spin, p.heading, dt, 3.4); w.yaw = t.yaw; w.spin = t.spin;
      if (way.length - s < 0.004) {
        w.v = 0; way = null;
        if (w.phase === "stop") { stale = true; w.phase = "stand"; plan(motion); }
        else if (stale) { w.phase = "stand"; }
        else { w.x = goal.x; w.z = goal.z; w.phase = "stand"; }
      }
    }
    w.legs.step(dt, gait, moved, w.walking ? 0 : w.spin);
    w.moving = w.phase !== "stand" || stale;
    return moved;
  };
  return w;
}

/* The user's own walk (and that of who comes along, real-escort.js) ----
   free.step(dt, gait, {across, forward (-1..1 on the screen), view, run, coffee, pace}, clear): one step the way
     the keys push, at `pace` m/s if it is given. `view`: the camera's yaw, from the user to the eye. clear(x, z): room for a body there.
     The body turns to where it is pushed and walks the way it faces: the faster, the wider it turns. Its
     speed comes and goes evenly: it brakes before what stands there, and goes along a wall or round a post.
   free.look: the way it turns to while nobody pushes (null: it stays as it is)
   free.put(x, z, yaw): set down there, standing. It keeps: x, z, yaw, v (m/s), legs, moving. */
export const PACE = Object.freeze({ walk: 3, coffee: 3.3, run: 6.5 }); // m/s
const PUSH = Object.freeze({ accel: 8, brake: 12 }); // m/s²
const LEAN = 18;         // m/s² to the side at most
export const WHIRL = 12; // rad/s at most
const FEEL = 0.35;       // m: it feels this far ahead at least, and as far as it needs to stop
const STEP = 0.12;       // m: the ground is looked at this often
const ASIDE = Math.PI / 12; const ASIDES = 5; // it goes round what stands in its way by up to so many of these
const KEEPS = 3;         // and to the other side only where that is so many of them nearer
export function createFreeWalk(x, z, yaw) {
  const posture = createStance();
  const walk = { x, z, yaw, v: 0, spin: 0, look: null, legs: createLegs(), get moving() { return walk.v > 0 || walk.legs.weight > 0; } };
  walk.posture = posture;
  let hand = 0; // the side it goes round on: the other one has to be a good deal nearer
  walk.put = (px, pz, to = walk.yaw) => {
    Object.assign(walk, { x: px, z: pz, yaw: to, travel: null, v: 0, spin: 0, look: null });
    walk.legs.rest();
    posture.reset();
    walk.air = walk.support = walk.over = null;
    walk.lift = walk.follow = walk.landing = 0;
  };
  // the metres that are free that way, `far` at most
  const room = (heading, far, clear) => {
    const n = Math.ceil(far / STEP); const sx = Math.sin(heading); const sz = Math.cos(heading);
    for (let i = 1; i <= n; i++) { const d = (far * i) / n; if (!clear(walk.x + sx * d, walk.z + sz * d)) { return (far * (i - 1)) / n; } }
    return far;
  };
  // the way nearest to `to` that is free (null: none)
  function beside(to, far, clear) {
    const open = (heading) => room(heading, far, clear) >= far;
    if (open(to)) { hand = 0; return to; }
    for (let i = 1; i <= ASIDES + KEEPS; i++) {
      for (const [side, n] of hand ? [[hand, i], [-hand, i - KEEPS]] : [[1, i], [-1, i]]) {
        if (n < 1 || n > ASIDES || !open(to + side * n * ASIDE)) { continue; }
        let free = n * ASIDE;
        for (let shut = free - ASIDE, k = 0; k < 4; k++) { const mid = (shut + free) / 2; if (open(to + side * mid)) { free = mid; } else { shut = mid; } }
        hand = side;
        return to + side * free;
      }
    }
    return null;
  }
  walk.step = (dt, gait, push, clear) => {
    if (dt <= 0) { return; }
    const { across, forward, view, strafe = false, run = false, coffee = false } = push;
    let top = 0; let went = 0; const from = walk.yaw;
    let reverse = 0;
    // The body faces the view. The feet keep their last travel direction while braking.
    if (strafe) {
      walk.yaw = view + Math.PI;
      walk.look = null;
      if (walk.v && walk.travel != null) { reverse = angleTo(walk.yaw, walk.travel); }
    }
    // the way it needs at a speed: what it goes in this step, and to stop after it
    const needs = (v) => v * dt + (v * v) / (2 * PUSH.brake);
    const stop = needs(walk.v); const far = Math.max(FEEL, needs(walk.v + PUSH.accel * dt));
    if (across || forward) {
      walk.look = null;
      const to = Math.atan2(across * Math.cos(view) - forward * Math.sin(view), -across * Math.sin(view) - forward * Math.cos(view));
      // no way at all: it stays as it stands before what is there, or turns away from it
      const heading = beside(to, far, clear) ?? (Math.abs(angleTo(walk.yaw, to)) > ASIDES * ASIDE ? to : walk.yaw);
      // A crawler in a passage can back out even without room to turn around.
      if (strafe) { reverse = angleTo(walk.yaw, heading); }
      else if (posture.prone && Math.abs(angleTo(walk.yaw, to)) > 2.35) { reverse = Math.PI; }
      const left = angleTo(walk.yaw + reverse, heading);
      const most = Math.min(7 - 5 * posture.prone, LEAN / Math.max(0.1, walk.v)) * dt;
      const pace = posture.active ? posture.speed
        : push.pace ?? (run ? PACE.run : coffee ? PACE.coffee : PACE.walk);
      top = pace * Math.min(1, Math.hypot(across, forward)) * Math.max(0, Math.cos(left)) * Math.cos(angleTo(heading, to));
      const yaw = walk.yaw + clamp(left, -most, most);
      // never toward what it could not stop before any more: it slows down first
      if (room(yaw + reverse, stop, clear) >= stop ||
          room(walk.yaw + reverse, stop, clear) < stop) {
        walk.yaw = yaw;
      } else { top = 0; }
    } else if (walk.look !== null) {
      const r = turn(walk.yaw, walk.spin, walk.look, dt); walk.yaw = r.yaw; walk.spin = r.spin;
      if (Math.abs(angleTo(walk.yaw, walk.look)) < 0.02) { walk.look = null; }
    }
    if (posture.prone && from !== walk.yaw) {
      const delta = angleTo(from, walk.yaw), n = Math.ceil(Math.abs(delta) / 0.1);
      for (let i = 1; i <= n; i++) {
        if (!clear(walk.x, walk.z, from + delta * i / n)) {
          walk.yaw = from + delta * (i - 1) / n;
          top = 0;
          break;
        }
      }
    }
    walk.spin = angleTo(from, walk.yaw) / dt;
    const direction = walk.yaw + reverse;
    walk.travel = strafe ? direction : null;
    if (top > 0) {
      const free = room(direction, far, clear);
      if (free < far) {
        top = Math.min(top, PUSH.brake * (Math.sqrt(dt * dt + (2 * free) / PUSH.brake) - dt));
      }
    }
    walk.v += clamp(top - walk.v, -PUSH.brake * dt, PUSH.accel * dt);
    const n = Math.ceil((walk.v * dt) / STEP); const step = (walk.v * dt) / n;
    for (let i = 0; i < n; i++) {
      // a corner it brushes against moves it aside
      const heading = room(direction, step, clear) < step
        ? beside(direction, step, clear) : direction;
      if (heading === null) { walk.v = 0; break; }
      walk.x += Math.sin(heading) * step; walk.z += Math.cos(heading) * step; went += step;
    }
    walk.legs.step(dt, gait, went, went > 0 ? 0 : walk.spin);
    if (posture.depth) {
      posture.stride(dt, Math.cos(reverse) < 0 ? -went : went, went > 0 ? 0 : walk.spin);
    }
  };
  return walk;
}
