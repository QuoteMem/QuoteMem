/* A vehicle moves only after the door is shut. Until then the same clock places
   the door, the sitter and the camera. All clearance is in district metres. */
import { doorOf, OPEN } from "./real-cars.js";
import { boardingSpot, opening } from "./real-boarding.js";
import { ajar, handOver, place as at } from "./real-handover.js";
import { angleTo } from "./real-walk.js";
import { BIKE } from "./real-bikes.js";

const { sin, cos, min, max, abs, hypot, atan2, PI } = Math;
const gap = (a, b) => hypot(b.x - a.x, b.z - a.z);
function ease(t, a, b) {
  const k = min(1, max(0, (t - a) / (b - a)));
  return k * k * (3 - 2 * k);
}

// The four ways past the ends of a parked vehicle. Test every chord, even the
// short cut round a bumper, with the same radius as a free step.
export function route(o, start, end, free) {
  function open(a, b) {
    const n = Math.ceil(gap(a, b) / 0.11);
    for (let i = 1; i <= n; i++) {
      if (!free(a.x + (b.x - a.x) * i / n, a.z + (b.z - a.z) * i / n, 0.32)) {
        return false;
      }
    }
    return true;
  }
  if (gap(start, end) < 0.001) { return { points: [], length: 0 }; }
  if (open(start, end)) { return { points: [end], length: gap(start, end) }; }
  const nodes = [start, end];
  for (const x of [-1, 1]) {
    for (const z of [-1, 1]) {
      const p = at(o, x * (o.w + 0.44), z * (o.d + 0.44));
      if (free(p.x, p.z, 0.32)) { nodes.push(p); }
    }
  }
  const costs = nodes.map(() => Infinity), prev = [], used = new Set();
  costs[0] = 0;
  for (let n = 0; n < nodes.length; n++) {
    let i = -1;
    for (let j = 0; j < nodes.length; j++) {
      if (!used.has(j) && costs[j] < (costs[i] ?? Infinity)) { i = j; }
    }
    if (i === -1) { return null; }
    if (i === 1) {
      const points = [];
      for (let k = 1; k; k = prev[k]) { points.unshift(nodes[k]); }
      return { points, length: costs[1] };
    }
    used.add(i);
    for (let j = 1; j < nodes.length; j++) {
      const d = costs[i] + gap(nodes[i], nodes[j]);
      if (!used.has(j) && d < costs[j] && open(nodes[i], nodes[j])) {
        prev[j] = i;
        costs[j] = d;
      }
    }
  }
  return null;
}

// The whole sector from the jamb to the tip of the open door.
function sweep(o, door, side) {
  const [x, , z] = door.hinge, sector = [];
  const n = Math.ceil((x - door.rear) / 0.31);
  for (let i = 1; i <= n; i++) {
    const r = (x - door.rear) * i / n, m = Math.ceil(OPEN * r / 0.31);
    for (let j = 0; j <= m; j++) {
      const a = OPEN * j / m;
      sector.push(at(o, x - cos(a) * r, -side * (z + sin(a) * r)));
    }
  }
  return sector;
}

export function passage(city, o, people, walk) {
  const door = o.kind === "car" ? doorOf(o.design) : null;
  const from = walk && city.local(walk.x, walk.z);
  const free = city.room(o, people);
  let best = null;
  const preferred = !from && !door ? o.side : 1;
  for (const side of [preferred, -preferred]) {
    const { x, z, yaw } = boardingSpot(door, side), spot = at(o, x, z);
    if (!free(spot.x, spot.z, 0.32)) { continue; }
    const y = city.footing(spot.x, spot.z);
    if (y == null || abs(y - (o.y ?? 0)) > 0.22) { continue; }
    const sector = door ? sweep(o, door, side) : [at(o, -0.08, -side * 0.47)];
    if (!sector.every(p => free(p.x, p.z, 0.26, true))) { continue; }
    const path = from && route(o, from, spot, free);
    if (from && (!path || (best && path.length >= best.path.length - 0.1))) { continue; }
    const heading = o.yaw + city.angle + PI / 2;
    best = { vehicle: o, door, side, spot, path, sector, heading, yaw: heading + yaw,
      ground: y - (o.y ?? 0), steer: o.steer, t: from ? 0 : 1 };
    // A driver is spoken to at their own door.
    if (!from || path.length < 1.5 || o.body?.driven === true) { break; }
  }
  return best;
}

// The direction of the last stride blends into the turn to the handle.
function stride(city, walk, gait, p, free, dt, rate) {
  const { path } = p, a = city.local(walk.x, walk.z);
  const before = walk.yaw;
  const speed = min(4.7, max(2.2, path.length / 0.78)) * min(rate, 1.5);
  let left = min(speed, Math.sqrt(28 * gap(a, p.spot))) * dt, moved = 0;
  let yaw = p.yaw;
  while (path.points.length && left > 0) {
    const b = path.points[0], d = gap(a, b), step = min(d, left, 0.1);
    if (d > 0.001) {
      yaw = atan2(b.x - a.x, b.z - a.z) + city.angle;
      a.x += (b.x - a.x) * step / d;
      a.z += (b.z - a.z) * step / d;
      if (!free(a.x, a.z, 0.32)) { return false; }
    }
    if (step === d) { path.points.shift(); }
    moved += step;
    left -= step;
  }
  Object.assign(walk, city.world(a.x, a.z));
  yaw += angleTo(yaw, p.yaw) * (1 - ease(gap(a, p.spot), 0, 0.48));
  const turn = 11 * dt * min(rate, 2);
  walk.yaw += max(-turn, min(turn, angleTo(before, yaw)));
  walk.v = dt ? moved / dt : 0;
  walk.legs.step(dt, gait, moved, dt ? (walk.yaw - before) / dt : 0);
  return true;
}

export function takeVehicle(city, o, walk, people, rider, reduced) {
  if (walk.support || o.motion || o.speed || o.taken || (o.body?.driven && !o.path)) { return null; }
  let p = passage(city, o, people, walk);
  if (!p) { return null; }
  // Whoever sits at the wheel is asked for the car first (real-handover.js).
  let ask = handOver(city, o, p, walk, people, rider);
  const keptRunning = Boolean(ask);
  if (o.path && !ask) { city.claim(o); }
  const bike = o.kind === "bike", duration = bike ? 1.12 : 1.62;
  let stuck = 0; // s with the pedal down and no way to go
  let aboard = false, stopping = false, rushed = false, blocked = false, done = false;
  let near = false; // the user has come to the door
  const lay = bike && abs(o.lean) > 0.6 ? o.lean : 0; // a bicycle that lies there is stood up first
  let raised = lay ? 0 : 1;
  function aim() {
    const k = ease(p.t, 0.24, 0.85);
    Object.assign(walk, city.world(p.spot.x + (o.x - p.spot.x) * k,
      p.spot.z + (o.z - p.spot.z) * k), { yaw: p.heading });
    if (bike) {
      o.side = p.side;
      o.stand = 1 - ease(p.t, 0.2, 0.52);
      o.steer = p.steer * (1 - o.stand);
      o.lean = BIKE.rest * o.stand + p.side * 0.12 * (1 - o.stand);
    } else if (o.body) { o.body.door = -p.side * opening(p.t, p); }
  }
  function board() {
    city.board(o, rider);
    if (bike) { o.saddle = rider.saddle ?? BIKE.saddle[1]; }
    aboard = true;
    walk.put(walk.x, walk.z, p.heading);
    aim();
  }
  function settle() {
    p.t = 1;
    if (!aboard) { board(); } else { aim(); }
    p = null;
    stopping = rushed = false;
  }
  function leave(spot) {
    ask?.stop();
    if (aboard) {
      if (bike) {
        Object.assign(o, { stand: 1, steer: 0, lean: BIKE.rest, fall: 0, recover: 0 });
      } else if (o.body) { o.body.door = 0; }
      city.park(o);
    } else if (raised < 1) { o.lean = lay; }
    walk.put(spot.x, spot.z, spot.yaw);
    done = true;
  }
  function outside() {
    return { ...city.world(p.spot.x, p.spot.z), yaw: p.yaw };
  }
  function stop(still) {
    p = passage(city, o, people);
    blocked = !p;
    if (!p) { stopping = rushed = false; }
    else if (still) { leave(outside()); }
  }
  if (reduced) {
    ask?.skip();
    ask = null;
    settle();
  }
  return {
    get aboard() { return aboard && !done; },
    get leaving() { return Boolean(stopping); },
    get running() { return keptRunning; },
    get door() { return p && !bike ? opening(p.t, p) : ask?.hand ? opening(ask.hand.t) : 0; },
    get transfer() { return aboard ? p : ask?.hand ?? null; },
    // What is said to the driver or answered, and whether the user is speaking.
    get words() { return ask?.words ?? null; },
    get talks() { return Boolean(ask?.talks); },
    get clearance() { return p; },
    get done() { return done; },
    get blocked() { return blocked; },
    get stuck() { return stuck > 1.5; },
    get busy() { return Boolean(p || stopping); },
    get view() { return ask && near ? ask.view : this.heading; },
    get heading() {
      if (ask && near) { return ask.look; }
      if (p) { return p.heading - p.side * (1 - ease(p.t, 0.59, 1)) * 1.15; }
      return o.speed > 0.3 ? walk.yaw : null;
    },
    use(still) {
      if (p || stopping) { rushed = true; return; }
      stopping = true;
      if (!o.speed && !o.recover) { stop(still); }
    },
    // Free walk itself has ended. Release the fleet before the web moves.
    end(fallback) {
      if (!aboard) { leave(walk); return; }
      o.speed = 0;
      p = passage(city, o, people);
      leave(p ? outside() : city.landing(o, people) || fallback);
    },
    step(dt, gait, across, forward, brisk, still) {
      if (!p) {
        city.drive(o, walk, dt, stopping ? 0 : across, stopping ? (bike ? -1 : 0) : forward,
          brisk, people, still);
        if (o.speed) { blocked = false; }
        stuck = forward && !stopping && !o.recover && abs(o.speed) < 1 ? stuck + dt : 0;
        if (stopping && !o.speed && !o.recover) { stop(still); }
        return;
      }
      // Keys still held from the walk there do not cut a talk short.
      if ((across || forward) && !ask) { rushed = true; }
      const rate = rushed ? 3.6 : 1;
      const free = city.room(o, people);
      const safe = free(p.spot.x, p.spot.z, 0.32) &&
        p.sector.every(q => free(q.x, q.z, 0.26, true));
      if (!aboard) {
        if (o.motion) { leave(walk); return; }
        if (!near) {
          if (!safe || !stride(city, walk, gait, p, free, dt, rate)) { leave(walk); return; }
          if (!still && (p.path.points.length || abs(angleTo(walk.yaw, p.yaw)) > 0.05)) {
            return;
          }
          near = true;
        }
        if (raised < 1) {
          raised = still ? 1 : min(1, raised + dt * rate / 0.6);
          o.lean = lay + (BIKE.rest - lay) * ease(raised, 0, 1);
          if (raised < 1) { return; }
        }
        if (ask) {
          if (still) { ask.skip(); } else if (!ask.step(dt, gait, rate)) { return; }
          ask = null;
          ajar(p);
        }
        board();
      }
      if (!safe) {
        if (!stopping && p.t < 0.38 && free(p.spot.x, p.spot.z, 0.32)) {
          leave(outside());
        } else { blocked = stopping; settle(); }
        return;
      }
      const change = still ? 1 : rate * dt / duration;
      p.t = min(1, max(0, p.t + (stopping ? -change : change)));
      if (stopping && !p.t) { leave(outside()); }
      else if (!stopping && p.t === 1) { settle(); }
      else { aim(); }
    },
  };
}
