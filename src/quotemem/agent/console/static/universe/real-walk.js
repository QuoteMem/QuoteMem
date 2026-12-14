/* QuoteMem memory universe: how one person or pet walks in the real skin (real.js); plain data in
   metres on the ground, no three.js, so it is tested in Node. Who gathers where, and who greets
   whom, is real-meet.js.

   A walk: the body turns toward its way first, sets off once it faces it (TURN_OK), follows a
   rounded way round whoever stands between, slows down over the last steps, stops on the spot and
   turns to whom it came for. The feet hold the ground because the body moves exactly as far as the
   legs carry it: each clip's own stride (strideOf) is taken out of the clip and given to the body,
   at the clip's rate and in the share the clip is blended over standing (gait).

   strideOf(times, values, scale) → stride: {duration, length, natural (m/s), travel(t, dt)}
   evenStride(natural, duration) → a stride of one steady speed (a pet's legs, petLegs)
   gait(v, natural) → {weight, rate}: the walk's share over standing and its clip's rate at v m/s
   approach(dist, v, dt, {speed, accel, brake}) → {v, step}: one step of a walk of `dist` left
   turn(yaw, spin, want, dt) → {yaw, spin}: one step of turning on the spot, the short way round
   route(from, to, {around, lead}) → way: round the circles in `around` ([{x, z, r}]), its corners
     rounded; `lead`: corners it goes by first (where a walker under way was going anyway). way: {points, at: distances, length}
   along(way, s) → {x, z, heading} · createWalker({x, z, yaw}) → walker (below) */

const TAU = Math.PI * 2;
export const TURN_OK = (25 * Math.PI) / 180; // facing its way this well, a body sets off
const TURN_BACK = (70 * Math.PI) / 180;      // a new way farther round than this: stop and turn first
const WALK = Object.freeze({ accel: 1.3, brake: 0.95 }); // m/s²: the last two steps or so slow down
const HARD = 2.4;        // m/s²: how fast a body can stop for somebody in its way
const SLOW = 0.78;       // the slowest pace of the walk clip: below it the stride shortens instead
const SPIN = 2.9;        // rad/s at most while turning on the spot
const CORNER = 0.75;     // m: how far before and after a corner the way bends
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

/* the angle from a to b, the short way round (-π..π) */
export function angleTo(a, b) { const d = (b - a) % TAU; return d > Math.PI ? d - TAU : d < -Math.PI ? d + TAU : d; }

export function strideOf(times, values, scale = 1) {
  const n = times.length;
  const duration = times[n - 1] - times[0];
  const length = (values[n - 1] - values[0]) * scale;
  const at = (t) => { // the distance covered t seconds into the clip (t within it)
    const x = t + times[0];
    let i = 1;
    while (i < n - 1 && times[i] < x) { i += 1; }
    const k = clamp((x - times[i - 1]) / Math.max(1e-9, times[i] - times[i - 1]), 0, 1);
    return (values[i - 1] + (values[i] - values[i - 1]) * k - values[0]) * scale;
  };
  const total = (t) => { const loops = Math.floor(t / duration); return loops * length + at(t - loops * duration); };
  return { duration, length, natural: length / duration, travel: (t, dt) => total(t + dt) - total(t) };
}
export function evenStride(natural, duration) { return { duration, length: natural * duration, natural, travel: (t, dt) => natural * dt }; }

export function gait(v, natural) {
  if (!(v > 0)) { return { weight: 0, rate: SLOW }; }
  const pace = v / natural;
  return pace < SLOW ? { weight: pace / SLOW, rate: SLOW } : { weight: 1, rate: pace };
}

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

/* The way ----------------------------------------------------------------------------------- */
const gapTo = (o, a, b) => { // how near the centre of o comes to the line from a to b
  const dx = b.x - a.x; const dz = b.z - a.z; const l2 = dx * dx + dz * dz;
  const t = l2 < 1e-12 ? 0 : clamp(((o.x - a.x) * dx + (o.z - a.z) * dz) / l2, 0, 1);
  return Math.hypot(o.x - a.x - dx * t, o.z - a.z - dz * t);
};
// the shortest way from a to b that keeps out of the circles, as corners (b last); a circle it
// cannot keep out of costs more than any way round
function bend(a, b, around, depth) {
  let hit = null; let worst = 1e-6;
  for (const o of around) { const deep = o.r - gapTo(o, a, b); if (deep > worst) { worst = deep; hit = o; } }
  const direct = { corners: [b], cost: Math.hypot(b.x - a.x, b.z - a.z) + (hit ? 8 + 10 * worst : 0), blocked: Boolean(hit) };
  if (!hit || depth === 0) { return direct; }
  const len = Math.hypot(b.x - a.x, b.z - a.z) || 1;
  const nx = -(b.z - a.z) / len; const nz = (b.x - a.x) / len;
  const near = (hit.x - a.x) * nx + (hit.z - a.z) * nz; // which side of the line the circle's centre is on
  let best = direct;
  for (const side of near > 0 ? [-1, 1] : [1, -1]) {
    const w = { x: hit.x + nx * side * hit.r * 1.18, z: hit.z + nz * side * hit.r * 1.18 };
    const first = bend(a, w, around, depth - 1);
    if (first.cost >= best.cost) { continue; }
    const rest = bend(w, b, around, depth - 1);
    const cost = first.cost + rest.cost;
    if (cost < best.cost - 1e-9) { best = { corners: [...first.corners, ...rest.corners], cost, blocked: first.blocked || rest.blocked }; }
  }
  return best;
}
/* The way out of a crowd, where going round one after the other finds none: the shortest way over a
   fine grid that keeps out of every circle, its corners pulled straight; null when there is none. */
const CELL = 0.14;
function thread(a, b, around) {
  const x0 = Math.min(a.x, b.x) - 2.6; const z0 = Math.min(a.z, b.z) - 2.6;
  const nx = Math.ceil((Math.max(a.x, b.x) + 2.6 - x0) / CELL) + 1; const nz = Math.ceil((Math.max(a.z, b.z) + 2.6 - z0) / CELL) + 1;
  const cell = (p) => Math.round((p.z - z0) / CELL) * nx + Math.round((p.x - x0) / CELL);
  const at = (c) => ({ x: x0 + (c % nx) * CELL, z: z0 + Math.floor(c / nx) * CELL });
  const shut = new Uint8Array(nx * nz); const from = cell(a); const to = cell(b);
  for (const o of around) {
    const i0 = Math.max(0, Math.floor((o.x - o.r - x0) / CELL)); const i1 = Math.min(nx - 1, Math.ceil((o.x + o.r - x0) / CELL));
    const j0 = Math.max(0, Math.floor((o.z - o.r - z0) / CELL)); const j1 = Math.min(nz - 1, Math.ceil((o.z + o.r - z0) / CELL));
    for (let j = j0; j <= j1; j++) { for (let i = i0; i <= i1; i++) { if (Math.hypot(x0 + i * CELL - o.x, z0 + j * CELL - o.z) < o.r) { shut[j * nx + i] = 1; } } }
  }
  shut[from] = 0; shut[to] = 0;
  const cost = new Float32Array(nx * nz).fill(Infinity); const back = new Int32Array(nx * nz).fill(-1);
  const line = new Map(); // the open cells by their cost in steps of a cell: the nearest first
  const far = (c) => { const p = at(c); return Math.hypot(p.x - b.x, p.z - b.z); };
  const push = (c, least) => { const k = Math.max(least, Math.floor((cost[c] + far(c)) / CELL * 2)); if (!line.has(k)) { line.set(k, []); } line.get(k).push(c); return k; };
  cost[from] = 0; let k = push(from, 0); let most = k;
  for (; k <= most && cost[to] === Infinity; k++) {
    const cells = line.get(k) || []; // (a cell may join it while it is walked)
    for (let n = 0; n < cells.length; n++) {
      const c = cells[n]; const i = c % nx; const j = Math.floor(c / nx);
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          if ((!di && !dj) || i + di < 0 || i + di >= nx || j + dj < 0 || j + dj >= nz) { continue; }
          const d = (j + dj) * nx + i + di; const g = cost[c] + CELL * Math.hypot(di, dj);
          if (shut[d] || g >= cost[d] - 1e-6) { continue; }
          cost[d] = g; back[d] = c; most = Math.max(most, push(d, k));
        }
      }
    }
  }
  if (cost[to] === Infinity) { return null; }
  const steps = []; for (let c = back[to]; c >= 0 && c !== from; c = back[c]) { steps.push(at(c)); }
  steps.reverse(); steps.push(b);
  const clear = (p, q) => around.every((o) => gapTo(o, p, q) >= Math.min(o.r - 0.03, Math.hypot(p.x - o.x, p.z - o.z) - 0.02, Math.hypot(q.x - o.x, q.z - o.z) - 0.02));
  const corners = []; let here = a;
  for (let i = 0; i < steps.length;) { let j = steps.length - 1; while (j > i && !clear(here, steps[j])) { j -= 1; } corners.push(steps[j]); here = steps[j]; i = j + 1; }
  return corners;
}
export function route(from, to, { around = [], lead = [] } = {}) {
  const a = { x: from.x, z: from.z }; const b = { x: to.x, z: to.z };
  // one that already stands within a circle, or whose place is in one, only keeps from going deeper
  const circles = around.map((o) => ({ x: o.x, z: o.z, r: Math.min(o.r, Math.hypot(o.x - a.x, o.z - a.z) - 0.01, Math.hypot(o.x - b.x, o.z - b.z) - 0.01) })).filter((o) => o.r > 0.05);
  const corners = [a, ...lead];
  const start = corners[corners.length - 1]; const round = bend(start, b, circles, 4); let wide = CORNER;
  const through = round.blocked ? thread(start, b, circles) : null;
  if (through) { wide = 0.25; } // in a crowd the corners are tight
  corners.push(...(through || round.corners));
  const points = [a];
  const add = (x, z) => { const p = points[points.length - 1]; if (Math.hypot(x - p.x, z - p.z) > 1e-4) { points.push({ x, z }); } };
  for (let i = 1; i < corners.length - 1; i++) { // each corner a short curve
    const p = corners[i - 1]; const c = corners[i]; const n = corners[i + 1];
    const la = Math.hypot(c.x - p.x, c.z - p.z) || 1; const lb = Math.hypot(n.x - c.x, n.z - c.z) || 1;
    const ca = Math.min(wide, la * 0.48) / la; const cb = Math.min(wide, lb * 0.48) / lb;
    const s = { x: c.x + (p.x - c.x) * ca, z: c.z + (p.z - c.z) * ca }; const e = { x: c.x + (n.x - c.x) * cb, z: c.z + (n.z - c.z) * cb };
    for (let k = 0; k <= 8; k++) { const t = k / 8; const u = 1 - t; add(u * u * s.x + 2 * u * t * c.x + t * t * e.x, u * u * s.z + 2 * u * t * c.z + t * t * e.z); }
  }
  add(b.x, b.z);
  return measure(points);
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

/* A pet's legs (its models bring no walk): a trot, each pair of opposite legs in step. phase in
   cycles, `swing` the widest angle at the hip (rad) → [left fore, right fore, left hind, right hind],
   each {angle: forward positive, lift: 0..1}. A foot on the ground goes back evenly, so it holds it. */
export function petLegs(phase, swing) {
  return [0, 0.5, 0.5, 0].map((off) => {
    const p = (((phase + off) % 1) + 1) % 1;
    if (p < 0.5) { return { angle: swing * (1 - 4 * p), lift: 0 }; }
    const u = (p - 0.5) * 2;
    return { angle: -swing * Math.cos(Math.PI * u), lift: Math.sin(Math.PI * u) };
  });
}

/* One walker --------------------------------------------------------------------------------
   walker.go(place, around): walk to {x, z} and there turn to place.yaw, round the circles around()
     gives when the way is laid; called again while it walks it carries on from where it is, in stride
     when the new way lies ahead, else stopping first (short of whoever stands there). again(): the
     same walk by a new way.
   walker.step(dt, {stride, yieldTo (0..1 of its speed), reduced}) → metres moved. It keeps: x, z, yaw,
     moving (on its way, the turn before the first step included), walking (a step was taken), held
     (standing on its way, to let another pass), weight and rate (the walk clip's share and pace),
     time (where the clip is). ahead(m): where it is `m` metres on.
   walker.put(x, z): set down there, standing. */
export function createWalker({ x = 0, z = 0, yaw = 0 } = {}) {
  const w = { x, z, yaw, spin: 0, v: 0, weight: 0, rate: SLOW, time: 0, moving: false, walking: false, held: false, phase: "stand" };
  let goal = { x, z, yaw: null }; let circles = () => []; let way = null; let s = 0; let stale = false; let brake = WALK.brake;
  function plan() {
    stale = false; brake = WALK.brake;
    const around = circles();
    const dist = Math.hypot(goal.x - w.x, goal.z - w.z);
    if (w.v > 0.12 && way) { // under way: carry on, or stop first when the new way lies behind
      // either way a few more steps where it was going: that way was clear of everybody
      const stop = Math.max(0.02, Math.min((w.v * w.v) / (2 * WALK.brake), way.length - s));
      const lead = part(way, s, Math.min(way.length, s + Math.min(0.4, 0.15 + 0.2 * w.v, dist * 0.3))).slice(1);
      const from = lead[lead.length - 1]; const next = dist > 0.05 ? route(from, goal, { around }) : null;
      if (!next || next.length < 0.05 || dist < stop || Math.abs(angleTo(w.yaw, along(next, 0).heading)) > TURN_BACK) {
        way = measure(part(way, s, s + stop)); brake = (w.v * w.v) / (2 * stop); w.phase = "stop";
      } else { way = route(w, goal, { around, lead }); w.phase = "walk"; }
      s = 0;
      return;
    }
    w.v = 0;
    if (dist < 0.02) { way = null; w.phase = "stand"; return; }
    way = route(w, goal, { around }); s = 0; w.phase = "turn";
  }
  w.go = (place, around = () => []) => {
    const moved = Math.hypot(place.x - goal.x, place.z - goal.z) > 0.01;
    goal = { x: place.x, z: place.z, yaw: Number.isFinite(place.yaw) ? place.yaw : null };
    circles = around;
    if (moved || (!way && Math.hypot(goal.x - w.x, goal.z - w.z) >= 0.02)) { stale = true; w.moving = true; }
  };
  w.again = () => { if (way) { stale = true; } };
  w.ahead = (m) => (way ? along(way, Math.min(way.length, s + m)) : w);
  w.put = (px, pz) => { w.x = px; w.z = pz; w.v = 0; w.weight = 0; w.moving = false; w.walking = false; w.held = false; w.phase = "stand"; way = null; stale = false; goal = { x: px, z: pz, yaw: goal.yaw }; };
  w.goal = () => goal;
  w.way = () => way;
  w.left = () => (way ? way.length - s : 0);
  // how it stands toward `goal.yaw`: the angle still to turn
  w.off = () => (goal.yaw === null ? 0 : Math.abs(angleTo(w.yaw, goal.yaw)));
  w.step = (dt, { stride, yieldTo = 1, reduced = false } = {}) => {
    w.walking = false; w.held = false;
    if (reduced) { // nobody walks: where they stand, turned to whom they look at
      if (way || stale) { way = null; stale = false; }
      w.v = 0; w.weight = 0; w.spin = 0; w.moving = false; w.phase = "stand"; goal = { x: w.x, z: w.z, yaw: goal.yaw };
      if (goal.yaw !== null) { w.yaw = goal.yaw; }
      return 0;
    }
    if (dt <= 0) { return 0; }
    if (stale) { plan(); }
    let moved = 0;
    if (w.phase === "turn" || w.phase === "stand") {
      const want = w.phase === "turn" ? along(way, 0).heading : goal.yaw === null ? w.yaw : goal.yaw;
      const r = turn(w.yaw, w.spin, want, dt); w.yaw = r.yaw; w.spin = r.spin;
      // a body turning on the spot shifts its feet: a little of the walk, no way covered
      const shift = Math.min(0.3, Math.abs(w.spin) * 0.16);
      w.weight += clamp(shift - w.weight, -1.3 * dt, 3 * dt); w.rate = 0.95; w.time += w.rate * dt;
      if (w.phase === "turn" && Math.abs(angleTo(w.yaw, want)) < TURN_OK) { w.phase = "walk"; }
    } else {
      const left = way.length - s;
      // unhurried, a little brisker when the way is long
      const speed = stride.natural * (1.06 + 0.16 * clamp((way.length - 4) / 8, 0, 1)) * clamp(yieldTo, 0, 1);
      const r = approach(left, w.v, dt, { speed, accel: WALK.accel, brake });
      const v = r.v > 0 || yieldTo <= 0 ? r.v : w.v;
      const g = gait(v, stride.natural);
      w.weight += clamp(g.weight - w.weight, -3.5 * dt, 3.5 * dt);
      w.rate = clamp(v / Math.max(0.05, w.weight * stride.natural), yieldTo > 0 ? 0.5 : 0.2, 1.35);
      moved = Math.min(left, Math.max(0, stride.travel(w.time, w.rate * dt)) * w.weight);
      w.time += w.rate * dt; s += moved; w.v = r.v; w.walking = moved > 0; w.held = yieldTo <= 0 && w.v < 0.05;
      const p = along(way, s); w.x = p.x; w.z = p.z;
      const t = turn(w.yaw, w.spin, p.heading, dt, 3.4); w.yaw = t.yaw; w.spin = t.spin;
      if (way.length - s < 0.004) {
        w.v = 0; way = null;
        if (w.phase === "stop") { plan(); } else { w.x = goal.x; w.z = goal.z; w.phase = "stand"; }
      }
    }
    w.moving = w.phase !== "stand";
    return moved;
  };
  return w;
}
