/* Street life in site-local metres. Only parked vehicles belong to the
   interaction index. Traffic and passers-by never become memory entities.

   Cars and people keep clear of each other from both sides. A car stops for whoever is on the ground
   it sweeps next; whoever walks asks before it steps on the road. What streetLife returns, besides
   its lists:
   step(dt, player, driving, people, talking, showPeople): `people` are all who stand or walk there,
     {x, z, vx, vz, r, who}: velocity in m/s (standing without one), radius in m, and `who` the key
     they ask crossing() with (the entry itself without one). `player` alone is somebody too while
     showPeople is on, the car that is driven while `driving` is on (then `talking` is that car).
   crossing(who, way, {speed, v, r, driven}) → {metres, why, around, aside}: how far `who` may go along its
     way before it must stand and wait, Infinity when nothing is in its way. Ask in every step before
     moving. way: the points to walk by, the first where it stands now, or metres ahead → {x, z}.
     speed: its pace (m/s), v: how fast it goes now, driven: the car the player drives. why:
     "traffic": wait there for the cars; "driven": the player's car comes by; "car": a car stands
     across the way like a wall, and `around` holds circles ([{x, z, r}]) for a way round it. Whoever
     is on the road then and finds none goes to `aside` ({x, z}), beside the road: the car may wait for it.
     The cars' step keeps the time: while nobody calls it, or with a dt of 0, whoever waits goes on waiting.
   onRoad(x, z, r): whether a circle there reaches ground that cars sweep. */
import * as THREE from "./three.js";
import { WALKER } from "./real-bodies.js";
import { CAR } from "./real-cars.js";

const far = (x, z) => Math.sqrt(x * x + z * z); // much faster than Math.hypot
const gap = (a, b) => far(a.x - b.x, a.z - b.z);
const wrap = (s, n) => ((s % n) + n) % n;
const halfPi = Math.PI / 2;

const LONG = CAR.long, WIDE = CAR.wide; // m: half a car
const BODY = 0.34;       // m: somebody's radius, unless they bring their own
const SPARE = 0.25;      // m a car keeps from anybody
const KERB = 0.45;       // m between the road's swept ground and whoever waits beside it
const ONTO = 0.3;        // m: nearer than this somebody counts as on the road (more than SPARE)
const AHEAD = 0.9;       // m between a car that stands for somebody and that body
const LOOK = 4;          // m ahead at which a walker decides about a crossing
const FAR = 34;          // m: a longer way along a road is judged by its first part
const PATIENCE = 6;      // s somebody waits before the next car gives way
const TIRED = 8;         // s: before a car that has stood this long only those who waited PATIENCE set off
const STILL = 0.3;       // m/s: slower than this a car counts as standing
export const FREE = Object.freeze({ metres: Infinity, why: null, around: null, aside: null });

const NOBODY = Object.freeze([]);
// From a point to a car's body, negative inside it: as deep as it lies under the nearest side.
// `on`: metres the car has driven on straight ahead.
function reach(x, z, car, on = 0) {
  const c = Math.cos(car.yaw), s = Math.sin(car.yaw), dx = x - car.x, dz = z - car.z;
  const u = Math.abs(dx * c - dz * s - on / 2) - LONG - Math.abs(on) / 2, v = Math.abs(dz * c + dx * s) - WIDE;
  return u > 0 || v > 0 ? far(Math.max(0, u), Math.max(0, v)) : Math.max(u, v);
}
// Whether a car has `length` metres of its lane behind it well before somebody gets there in `t` s.
const passes = (car, length, t) => length / car.cruise + (car.cruise - car.speed) ** 2 / (4.8 * car.cruise) + 1.5 < t;
// Three circles that cover a car, `r` wider.
const discs = (car, r) => [-1.453, 0, 1.453].map(a =>
  ({ x: car.x + a * Math.cos(car.yaw), z: car.z - a * Math.sin(car.yaw), r: 1.19 + r }));

// Each block keeps its own lane. Follow the surveyed kerbs, joining successive
// straight stretches with tangent arcs. Adjacent blocks run in opposite lanes.
export function lane(corners, radius = 4.25) {
  let length = 0;
  const n = corners.length;
  const runs = corners.map(([x, z], i) => {
    const [u, v] = corners[(i + 1) % n];
    const angle = Math.atan2(v - z, u - x);
    return { x, z, angle, cos: Math.cos(angle), sin: Math.sin(angle), span: far(u - x, v - z) };
  });
  runs.forEach((r, i) => {
    r.start = length;
    const turn = wrap(r.angle - runs[(i + 1) % n].angle, 2 * Math.PI);
    length += r.span + radius * turn;
  });
  function at(s) {
    const t = wrap(s, length);
    let i = n - 1;
    while (i > 0 && runs[i].start > t) { i--; }
    const r = runs[i], d = t - r.start;
    const a = r.angle - Math.max(0, d - r.span) / radius;
    const k = Math.min(d, r.span);
    return { x: r.x + r.cos * k - radius * Math.sin(a),
      z: r.z + r.sin * k + radius * Math.cos(a), yaw: -a };
  }
  // Into `out`: the car position `s` beside a point, and how far `off` the ground that cars sweep it
  // is, negative on it. The nose and the tail swing out where the lane turns.
  function beside(x, z, out) {
    let best = Infinity, corner = Infinity, side = 0;
    for (let i = 0; i < n; i++) {
      const r = runs[i], c = r.cos, s = r.sin, dx = x - r.x, dz = z - r.z;
      const k = dx * c + dz * s, gone = Math.max(0, Math.min(r.span, k));
      const d = far(dx - gone * c, dz - gone * s);
      corner = Math.min(corner, far(dx, dz));
      if (n === 2 && k > 0 && k < r.span && dz * c - dx * s < 0) { continue; }
      if (d >= best) { continue; }
      best = d;
      if (k > 0 && k < r.span) {
        side = dz * c - dx * s;
        out.s = r.start + k;
      } else {
        const j = k > 0 ? i : (i + n - 1) % n, last = runs[j], end = runs[(j + 1) % n];
        side = d;
        const turned = wrap(last.angle - Math.atan2(end.x - x, z - end.z), 2 * Math.PI);
        out.s = last.start + last.span + radius * (turned > 5 ? 0 : turned);
      }
    }
    out.off = Math.max(radius - WIDE - side, Math.min(side - radius - WIDE, corner - far(radius + WIDE, LONG)));
  }
  const x = corners.reduce((sum, p) => sum + p[0], 0) / n;
  const z = corners.reduce((sum, p) => sum + p[1], 0) / n;
  const wide = Math.max(...corners.map(p => Math.hypot(p[0] - x, p[1] - z))) + radius + LONG;
  return { at, length, beside, x, z, wide };
}

export function streetLife({ streets = [], parkX, parkZ, quayZ, clear, inRange, strikes, spots,
  survey, ground, home = { x: 0, z: 0 }, people = [], crossings = survey?.crossings ?? [],
  tips = ["coffee", "clock", "library", "car"] }) {
  let seed = 501;
  const random = () => (seed = Math.imul(1664525, seed) + 1013904223 >>> 0) / 4294967296;
  const cars = [], walkers = [], visible = [], lanes = [], spot = { s: 0, off: 0 };
  const displaced = new Set(), parked = new WeakMap();
  const addWalk = (x, z, yaw, path = null, s = 0) => {
    const point = { x, z };
    if (!clear(x, z, 0.4) || gap(point, home) < 3 || onRoad(x, z, 0.95) ||
        people.some(p => gap(p, point) < 1.2) || walkers.some(p => gap(p, point) < 3.2)) { return; }
    walkers.push({ x, z, yaw, path, s, origin: point, sign: random() > 0.5 ? 1 : -1,
      speed: 1.05 + random() * 0.55, distance: 0, wait: 0, turn: random() * 6 + 2,
      kind: "visitor", material: WALKER, tip: tips[walkers.length % tips.length],
      w: 0.22, d: 0.22, moving: false, r: BODY, vx: 0, vz: 0 });
  };
  const blocks = streets.filter(({ corners }) => corners.every(([x, z]) => inRange(x, z, -3)));
  for (const path of survey?.routes ?? blocks.map(b => lane(b.corners))) {
    lanes.push(path);
    path.cars = [];
    const count = Math.max(2, Math.floor(path.length / 60 + random()));
    const phase = random(), first = cars.length;
    for (let i = 0; i < count; i++) {
      const s = path.length * (i + phase) / count;
      const cruise = 5.8 + random() * 2.2;
      const p = path.at(s);
      if (ground) { p.y = ground(p.x, p.z); }
      cars.push({ ...p, kind: "car", s, path, next: first + (i + 1) % count, cruise, speed: cruise,
        w: LONG, d: WIDE, held: false, waited: 0, yields: NOBODY });
      path.cars.push(cars[cars.length - 1]);
    }
  }
  // A stopped car keeps its body when a passer-by takes the wheel.
  function release(car) {
    const line = car.path.cars;
    line.splice(line.indexOf(car), 1);
    cars.splice(cars.indexOf(car), 1);
    car.path = null;
    for (const lane of lanes) {
      lane.cars.forEach((o, i, row) => { o.next = cars.indexOf(row[(i + 1) % row.length]); });
    }
  }
  const roads = new Map();
  const tile = (x, z) => Math.floor(x / 8) + Math.floor(z / 8) * 65536;
  for (const path of lanes) {
    for (let d = 0; d < path.length; d += 4) {
      const p = path.at(d), k = tile(p.x, p.z);
      for (let i = k - 65536; i <= k + 65536; i += 65536) {
        for (let j = i - 1; j <= i + 1; j++) {
          if (!roads.has(j)) { roads.set(j, []); }
          const list = roads.get(j);
          if (list.at(-1) !== path) { list.push(path); }
        }
      }
    }
  }
  // One person per patch of paving. A narrow pavement is measured along its kerb.
  const area = 210;
  if (survey) {
    const stride = Math.round(area / survey.area);
    for (let i = 0; i < survey.ground.length; i += stride) {
      const end = Math.min(i + stride, survey.ground.length);
      const count = walkers.length;
      for (let n = 0; n < 6 && count === walkers.length; n++) {
        const p = survey.ground[i + Math.floor(random() * (end - i))];
        addWalk(p.x, p.z, random() * Math.PI * 2);
      }
    }
  } else {
    for (const { corners } of blocks) {
      const inner = corners.map(([x, z], i) => {
        const [u, v] = corners[(i + 2) % 4];
        return [x + Math.sign(u - x) * 1.95, z + Math.sign(v - z) * 1.95];
      });
      const walk = lane(inner, 0.85);
      const count = Math.ceil(walk.length * 8 / area);
      for (let i = 0; i < count; i++) {
        const s = walk.length * (i + random()) / count;
        const p = walk.at(s);
        addWalk(p.x, p.z, p.yaw + halfPi, walk, s);
      }
    }
    if (spots) {
      for (const p of spots) { addWalk(p.x, p.z, p.yaw); }
    } else {
      const width = Math.sqrt(area);
      for (let z = quayZ; z < parkZ; z += width) {
        for (let x = -parkX; x < parkX; x += width) {
          const count = walkers.length;
          for (let n = 0; n < 4 && count === walkers.length; n++) {
            addWalk(x + random() * width, z + random() * width, random() * 2 * Math.PI);
          }
        }
      }
      for (const side of [-1, 1]) {
        for (let x = 5; x < parkX + 165; x += area / 16) {
          addWalk(x * side, quayZ + 1 + random() * 4, halfPi * side);
        }
      }
    }
  }

  // Who is on foot, as the cars see them this step, and what is known of each who asks to cross: since
  // when it waits, when it last asked, whether it may go, whether it is on the road, and the places
  // where cars stand for it: {path, s, long, at}, `long` metres that it needs from `at` on.
  const bodies = [], askers = new Map();
  let clock = 0;

  // How far a car may drive along its lane before it is `spare` from somebody, up to `most` metres.
  // `soon`: also from where they will be within a second. It may always leave whoever it is
  // nearer to already, and never goes nearer.
  function room(car, most, spare, soon) {
    let free = most;
    for (const b of bodies) {
      if (b.car === car) { continue; }
      const vx = soon ? b.vx : 0, vz = soon ? b.vz : 0;
      const near = free + LONG + WIDE + b.r + spare + Math.abs(vx) + Math.abs(vz);
      if ((b.x - car.x) ** 2 + (b.z - car.z) ** 2 > near * near) { continue; }
      for (let k = 0; k < (vx || vz ? 4 : 1); k++) {
        const x = b.x + vx * k / 3, z = b.z + vz * k / 3;
        const now = reach(x, z, car) - b.r, keep = Math.min(spare, now - 1e-6);
        if (k && now <= 0) { break; }
        for (let u = 0, last = 0; ; ) {
          const left = reach(x, z, u ? car.path.at(car.s + u) : car) - b.r - keep;
          if (left < 0) { free = last; break; }
          if (u >= free) { break; }
          last = u;
          // The outer corner of the nose goes faster than the middle of the car in a bend.
          u = Math.min(free, u + Math.max(0.04, left / 1.35));
        }
      }
    }
    return free;
  }
  function gather(player, driving, people, driven, showPeople) {
    bodies.length = 0;
    for (const o of people) {
      const waits = askers.get(o.who ?? o);
      const goes = !waits || waits.go || waits.on;
      bodies.push({ x: o.x, z: o.z, vx: goes && o.vx || 0, vz: goes && o.vz || 0, r: o.r ?? BODY });
    }
    for (const o of walkers) {
      if (showPeople && (o.cross || o.motion || o.roaming)) { bodies.push(o); }
    }
    if (displaced.size) {
      for (const car of displaced) {
        let outline = parked.get(car);
        if (!outline || outline.x !== car.x || outline.z !== car.z || outline.yaw !== car.yaw) {
          const cover = car.kind === "bike" ? [{ x: car.x, z: car.z, r: car.w }] : discs(car, 0);
          const circles = cover.map(d => ({ ...d, car, vx: 0, vz: 0 }));
          outline = { x: car.x, z: car.z, yaw: car.yaw, circles };
          parked.set(car, outline);
        }
        bodies.push(...outline.circles);
      }
    }
    // Reserve the swept door and the rider's foothold for the whole transfer.
    if (player.passage) {
      const { sector, spot } = player.passage;
      for (const q of sector) { bodies.push({ ...q, r: 0.27, vx: 0, vz: 0 }); }
      bodies.push({ ...spot, r: BODY, vx: 0, vz: 0 });
    }
    if (driving && driven?.yaw !== undefined) {
      const vx = Math.cos(driven.yaw) * (driven.speed || 0), vz = -Math.sin(driven.yaw) * (driven.speed || 0);
      for (const o of discs(driven, 0)) { bodies.push({ ...o, vx, vz }); }
    } else if (showPeople && !player.riding) {
      bodies.push({ x: player.x, z: player.z, vx: player.vx || 0, vz: player.vz || 0,
        r: player.r ?? BODY + (player.reach || 0) });
    }
  }
  function traffic(dt, player, driving, showPeople, rejoin) {
    clock += dt;
    for (const [who, o] of askers) { if (clock - o.asked > 1) { askers.delete(who); } }
    for (const car of cars) {
      if (car.motion) { continue; }
      if (car.returning) { rejoin(car, dt); continue; }
      const close = showPeople && car !== player.riding && gap(car, player) < 90;
      const ahead = car.path.at(car.s + 3.1 + car.speed * 0.38);
      const leader = cars[car.next];
      const headway = leader === car ? car.path.length : wrap(leader.s - car.s, car.path.length);
      const slow = !clear(ahead.x, ahead.z, 1.03, true) ||
        (close && gap(ahead, player) < (driving ? 4.1 : 2.25)) ||
        headway < 6.5 + car.speed * 0.5;
      let speed = Math.max(0, Math.min(car.cruise, car.speed + dt * (slow ? -11 : 2.4)));
      const most = car.speed * car.speed / 10 + 2 * dt * car.speed + 1;
      let top = Infinity;
      if (survey) {
        const bend = car.path.at(car.s + 4);
        if (Math.cos(bend.yaw - car.yaw) < 0.99) { top = 3.5; }
        top = Math.min(top, Math.sqrt(6 * Math.max(0, headway - 6) + leader.speed ** 2));
      }
      const free = room(car, most, SPARE, true);
      if (free < most) { top = Math.min(top, Math.sqrt(10 * Math.max(0, free - AHEAD + SPARE))); }
      // Whoever has waited long enough is let across.
      let yields = NOBODY;
      for (const o of askers.values()) {
        for (const c of o.claims) {
          if (c.path !== car.path) { continue; }
          let d = wrap(c.s - car.s, c.path.length);
          if (d > c.path.length - 0.5) { d = 0; }
          // A car that is over the place long before they come goes on, and so does one that cannot
          // stop smoothly any more. Whoever it has begun to brake for may rely on it.
          if (d > 25 || (car.speed * car.speed > 6 * d && !car.yields.includes(o)) ||
              passes(car, d + c.long, c.at - clock)) { continue; }
          top = Math.min(top, Math.sqrt(5 * d));
          if (yields === NOBODY) { yields = []; }
          yields.push(o);
        }
      }
      car.yields = yields;
      speed = Math.min(speed, Math.max(top, car.speed - 11 * dt));
      car.held = slow || top < car.cruise;
      let step = dt * speed;
      const left = room(car, step, 0.04, false);
      if (left < step) { step = left; speed = step / dt; }
      car.speed = speed;
      car.waited = speed < STILL ? car.waited + dt : speed > 2.5 ? 0 : car.waited;
      if (!speed) { continue; }
      const s = car.s + step;
      const p = car.path.at(s);
      if (ground) { p.y = ground(p.x, p.z); }
      if (strikes?.(car, p.x, p.z, p.yaw, p.y) ||
          (close && gap(p, player) < (driving ? 4.6 : 2.95) && gap(p, player) < gap(car, player))) {
        car.speed = 0;
        car.held = true;
        continue;
      }
      car.s = s;
      Object.assign(car, p);
    }
  }

  // How far along a way somebody may go before the next step comes nearer to a car than `spare`.
  function meet(at, from, most, car, spare, on = 0) {
    const start = at(from), keep = Math.min(spare, reach(start.x, start.z, car, on) - 1e-6);
    let last = from, before = start;
    for (let m = from; m < most; ) {
      m += Math.max(0.05, reach(before.x, before.z, car, on) - spare);
      const p = at(m);
      if (reach(p.x, p.z, car, on) < keep) { return last; }
      if (p.x === before.x && p.z === before.z) { break; }
      last = m;
      before = p;
    }
    return Infinity;
  }
  // Where a way meets a car that stands across it: far enough off to walk round it from there.
  function across(at, from, most, car, r) {
    if (meet(at, from, most, car, r + 0.1) === Infinity) { return Infinity; }
    const round = discs(car, r + 0.25);
    for (let m = from; m < most; m += 0.1) {
      const p = at(m);
      if (round.some(o => gap(p, o) < o.r)) { return Math.max(from, m - 0.1); }
    }
    return most;
  }
  function crossing(who, way, { speed = 1.2, v = speed, r = BODY, driven = null } = {}) {
    if (!cars.length && !driven) { return FREE; }
    const at = typeof way === "function" ? way : follow(way);
    const here = at(0);
    let metres = Infinity, why = null, block = null;
    const stop = (m, reason, car) => { if (m < metres) { metres = m; why = reason; block = car; } };
    if (driven && gap(here, driven) < 32) {
      const on = Math.abs(driven.speed || 0) > STILL ? driven.speed * 1.2 : 0;
      if (on) { stop(meet(at, 0, LOOK, driven, r + KERB, on), "driven", driven); }
      else { stop(across(at, 0, LOOK, driven, r), "car", driven); }
    }
    let near = lanes;
    if (lanes.some(o => gap(here, o) < o.wide + LOOK)) {
      near = lanes.filter(o => gap(here, o) < o.wide + LOOK + FAR);
      stop(...cross(who, at, near, speed, v, r));
    } else { askers.delete(who); }
    if (!why) { return FREE; }
    // Other cars that stand near by are in the way round it.
    const wall = why === "car" && (driven ? [...cars, driven] : cars)
      .filter(o => o === block || (Math.abs(o.speed || 0) < STILL && gap(o, here) < 14));
    const state = wall && askers.get(who);
    if (state?.on && !(clock < state.look)) { // a wide search, so not in every step
      state.look = clock + 0.4;
      state.aside = aside(here, near, driven, r);
    }
    return { metres, why, around: wall ? wall.flatMap(o => discs(o, r + 0.4)) : null, aside: state?.on ? state.aside : null };
  }
  // The nearest spot off the road with a straight way to it, past every car that stands there.
  function aside(here, near, driven, r) {
    const bodies = near.flatMap(o => o.cars).filter(o => gap(here, o) < 14);
    if (driven) { bodies.push(driven); }
    let best = null, most = 9;
    for (let i = 0; i < 24; i++) {
      const c = Math.cos(i * Math.PI / 12), s = Math.sin(i * Math.PI / 12);
      const at = m => ({ x: here.x + c * m, z: here.z + s * m });
      for (let m = 0.25; m < most; m += 0.25) {
        const p = at(m);
        if (!clear(p.x, p.z, r)) { break; }
        if (near.some(o => { o.beside(p.x, p.z, spot); return spot.off < r + KERB; })) { continue; }
        if (bodies.every(o => meet(at, 0, m, o, r + 0.1) === Infinity)) { best = p; most = m; }
        break;
      }
    }
    return best;
  }
  /* The way over the road, stretch by stretch: each lies between two spots with room to stand, and may
     take several lanes. The first that may not be begun now is where to wait. */
  function cross(who, at, near, speed, v, r) {
    // The body of any car, wherever it goes, is never stepped into.
    const here = at(0);
    let answer = [Infinity, null, null];
    for (const lane of near) {
      for (const car of lane.cars) {
        if (gap(here, car) > 6 + r) { continue; }
        const stands = car.speed < STILL, m = stands ? across(at, 0, LOOK, car, r) : meet(at, 0, 1.2, car, r + 0.08);
        if (m < answer[0]) { answer = [m, stands ? "car" : "traffic", car]; }
      }
    }
    let state = askers.get(who);
    if (!state) { state = { since: 0, asked: clock, go: false, on: false, claims: [], look: 0, aside: null }; askers.set(who, state); }
    state.asked = clock;
    // A car already astride the crossing can hold someone before the gap test does.
    if (answer[1] === "traffic" && answer[0] < 0.5) { state.since ||= clock || 1e-6; }
    const claims = state.claims;
    state.claims = [];
    const lag = speed > v ? (speed - v) ** 2 / (2.6 * speed) : 0; // setting off takes a moment
    let spans = [], hold = 0, clear = false, on = false, before = null, asks = false;
    for (let m = 0; ; ) {
      const p = at(m), end = before && p.x === before.x && p.z === before.z;
      let off = Infinity;
      for (const lane of near) {
        const wide = gap(p, lane) - lane.wide - r;
        if (wide > 3) { off = Math.min(off, wide); continue; }
        lane.beside(p.x, p.z, spot);
        const o = spot.off - r;
        off = Math.min(off, o);
        if (o >= 0) { continue; }
        let span = spans.find(q => q.lane === lane);
        if (!span) { spans.push(span = { lane, from: m, to: m, s: spot.s, low: 0, high: 0 }); }
        const d = wrap(spot.s - span.s + lane.length / 2, lane.length) - lane.length / 2;
        span.low = Math.min(span.low, d);
        span.high = Math.max(span.high, d);
        span.to = m;
      }
      if (!m) { state.on = on = off < ONTO; }
      const stands = off >= KERB;
      if ((stands || end || m > LOOK + FAR) && spans.length) {
        asks = true;
        const [stopAt, reason, car] = judge(state, claims, at, spans, on, hold, m, speed, lag, r);
        if (stopAt < answer[0]) { answer = [stopAt, reason, car]; }
        if (reason) { return answer; }
        spans = [];
      }
      if (end || m > LOOK + FAR || (m > LOOK && !spans.length)) { break; }
      if (stands) { hold = m; clear = true; on = false; }
      else if (!clear && off >= ONTO && !spans.length) { hold = m; }
      before = p;
      m += Math.max(0.05, stands ? off - KERB : Math.min(0.25, KERB - off));
    }
    if (state.on || !asks) { state.since = 0; }
    return answer;
  }
  // Whether these lanes may be crossed in one go: [metres to stop at, why, the car in the way], from
  // where it stands (`on` the road) or from the last spot off it (`hold`).
  function judge(state, claims, at, spans, on, hold, end, speed, lag, r) {
    const marks = [], due = state.since && clock - state.since > PATIENCE;
    let bad = false, stopAt = Infinity;
    for (const span of spans) {
      const { lane } = span, length = lane.length;
      const first = span.s + span.low - LONG - r - AHEAD, long = span.high - span.low + 2 * (LONG + r + AHEAD);
      // The lane somebody is on already is theirs until they are over it.
      const mine = on && !span.from, t = span.from / speed + lag;
      // leans: the crossing relies on a car that gives way
      let leans = false, next = null, d = Infinity;
      for (const car of lane.cars) {
        // A displaced car blocks its actual footprint, checked by cross().
        // Its planned merge point is not the position of an approaching car.
        if (car.motion || car.returning) { continue; }
        const past = wrap(car.s - first, length), stands = car.speed < STILL && car.held;
        if (stands && past < long + 1) {
          const m = across(at, on ? 0 : hold, end, car, r);
          if (m < Infinity) { return [on ? m : hold, "car", car]; }
        }
        if (past >= long || (past < 0.5 && car.yields.includes(state))) {
          if (past < 0.5 || length - past < d) { d = past < 0.5 ? 0 : length - past; next = car; }
        } else if (on && !mine && !stands) { stopAt = Math.min(stopAt, Math.max(0, span.from - 0.1)); }
        else if (!on && !stands && (long - past) / Math.max(car.speed, 0.5) > t - 0.3) { bad = true; }
      }
      // Nobody passes the next car, so it alone decides.
      if (next && !mine) {
        const v = next.speed;
        if (on) {
          // Somebody on the road goes on in front of every car that can still brake.
          if (v > STILL && d < v * v / 18 + 0.1 * v) { stopAt = Math.min(stopAt, Math.max(0, span.from - 0.1)); }
        } else if (due && (passes(next, d + long, t) || (v * v < 5 * d && (span.from > spans[0].from + 1 || d / next.cruise > t + 3)))) {
          // It is gone by then, or gives way in time: it is far off still, or they have nearer lanes to walk over first.
          leans = true;
        } else if ((v < STILL && next.held && (due || next.waited < TIRED)) || (v < 1 && next.yields.includes(state))) { leans = true; }
        else if (d / next.cruise < span.to / speed + lag + (state.go ? 0.25 : 1)) { bad = true; }
      }
      marks.push({ path: lane, s: wrap(first, length), long, at: clock + t, leans });
    }
    if (on) {
      state.claims.push(...marks.filter(o => claims.some(c => c.path === o.path)));
      return [stopAt, stopAt < Infinity ? "traffic" : null, null];
    }
    state.go = !bad;
    if (!bad) {
      // The cars that stand for this crossing stand until it is over.
      state.claims.push(...marks.filter(o => o.leans || claims.some(c => c.path === o.path)));
      return [Infinity, null, null];
    }
    if (hold < 0.5) { state.since ||= clock || 1e-6; }
    if (due) { state.claims.push(...marks); }
    return [hold, "traffic", null];
  }
  function onRoad(x, z, r = BODY) {
    const near = r <= 3 ? roads.get(tile(x, z)) ?? NOBODY : lanes;
    return near.some(lane => {
      if ((x - lane.x) ** 2 + (z - lane.z) ** 2 > (lane.wide + r) ** 2) { return false; }
      lane.beside(x, z, spot);
      return spot.off < r;
    });
  }
  // The unparked ends of a kerb, or the two ends of a painted zebra crossing.
  function atKerb(x, z) {
    return (!survey?.pavement || survey.pavement(x, z)) && !onRoad(x, z, BODY + KERB);
  }
  const ways = [];
  for (const [[x, z], [u, v]] of crossings) {
    const a = { x, z }, b = { x: u, z: v };
    if (!clear(x, z, BODY) || !clear(u, v, BODY) || !atKerb(x, z) || !atKerb(u, v)) { continue; }
    const steps = Math.ceil(gap(a, b) / 0.5);
    let road = false;
    for (let i = 1; i < steps; i++) {
      const px = x + (u - x) * i / steps, pz = z + (v - z) * i / steps;
      if (!clear(px, pz, BODY)) { road = false; break; }
      if (onRoad(px, pz)) { road = true; }
    }
    if (road) { ways.push({ a, b }, { a: b, b: a }); }
  }
  // Index both those ahead in this step and those yet to move.
  const neighbours = new Map();
  const cell = (x, z) => Math.floor(x / 6) + 65536 * Math.floor(z / 6);
  function crowded(o, p) {
    // Two metres cover a fallen body plus one full step across a cell edge.
    const left = Math.floor((p.x - 2) / 6), right = Math.floor((p.x + 2) / 6);
    const bottom = Math.floor((p.z + 2) / 6);
    for (let i = Math.floor((p.z - 2) / 6); i <= bottom; i++) {
      for (let j = i * 65536 + left; j <= i * 65536 + right; j++) {
        for (let v = neighbours.get(j); v; v = v.link) {
          if (v !== o && gap(p, v) < BODY + v.r + 0.1 && gap(p, v) < gap(o, v)) { return true; }
        }
      }
    }
    return false;
  }
  function stroll(dt, player, driving, people, talking, things) {
    neighbours.clear();
    for (const o of walkers) {
      const k = cell(o.x, o.z);
      o.link = neighbours.get(k);
      neighbours.set(k, o);
    }
    visible.length = 0;
    for (const o of walkers) {
      const dist = gap(player, o);
      o.far = dist;
      if (dist < 52 || o === talking || o.motion) { visible.push(o); }
      if (!dt) { continue; }
      o.moving = false;
      if (o.motion) { continue; }
      if (o === talking) {
        o.yaw = Math.atan2(player.x - o.x, player.z - o.z);
        continue;
      }
      o.wait -= dt;
      if (o.wait > 0) { continue; }
      o.turn -= dt;
      if (o.turn <= 0 && !o.cross) {
        o.turn = 3 + random() * 7;
        if (!o.way && random() < 0.45) {
          const way = ways.find(w => gap(w.a, o) < 8 && gap(w.b, o.origin) < 32);
          if (way) { o.path = null; o.roaming = true; o.way = way; o.aim = way.a; }
        }
        if (!o.path) {
          const d = gap(o.origin, o);
          if (d > 19) { o.yaw = Math.atan2(o.origin.x - o.x, o.origin.z - o.z); }
          o.yaw += random() * 1.6 - 0.8;
        }
        if (random() < 0.32) { o.wait = 0.8 + random() * 2; continue; }
      }
      const step = dt * o.speed;
      if (o.way) {
        if (gap(o, o.aim) < 0.3) {
          if (o.aim === o.way.a) { o.aim = o.way.b; }
          else if (atKerb(o.x, o.z)) { o.way = null; o.turn = 0; }
        }
        if (o.way) { o.yaw = Math.atan2(o.aim.x - o.x, o.aim.z - o.z); }
      }
      const s = o.s + step * o.sign;
      const p = o.path ? o.path.at(s) : { x: o.x + step * Math.sin(o.yaw), z: o.z + step * Math.cos(o.yaw) };
      const crossingNow = o.way && o.aim === o.way.b;
      const nearRoad = onRoad(p.x, p.z, BODY + KERB + 0.45);
      o.cross = nearRoad || Boolean(crossingNow);
      if (crossingNow) {
        const signal = crossing(o, [o, o.aim], { speed: o.speed });
        if (signal.metres < step && signal.why === "traffic") { continue; }
      }
      const outside = !o.way && !spots && !survey && !o.path && !o.roaming && p.z > quayZ + 7 &&
        (Math.abs(p.x) > parkX - 1 || p.z > parkZ - 1);
      if (ground) { p.y = ground(p.x, p.z); }
      if (outside || !clear(p.x, p.z, BODY, false, null, { from: o, y: p.y }) ||
          (!crossingNow && survey?.pavement && !survey.pavement(p.x, p.z) &&
            survey.pavement(o.x, o.z)) ||
          (nearRoad && !crossingNow && onRoad(p.x, p.z, BODY + KERB)
            && !onRoad(o.x, o.z, BODY + KERB)) ||
          ((o.cross || displaced.size) && cars.some(car =>
            Math.abs(p.x - car.x) < 4 && Math.abs(p.z - car.z) < 4 &&
            reach(p.x, p.z, car) < Math.min(BODY + 0.1, reach(o.x, o.z, car)))) ||
          gap(p, player) < Math.min(dist, driving ? 2.9
            : player.r ? player.r + BODY : 0.92 + (player.reach || 0)) ||
          things.some(v => Math.abs(p.x - v.x) < v.w + v.d + BODY &&
            gap(p, v) < far(v.w, v.d) + BODY && gap(p, v) < gap(o, v)) ||
          (player.passage && (gap(p, player.passage.spot) < 0.78 ||
            player.passage.sector.some(v => gap(p, v) < BODY + 0.27))) ||
          people.some(v => gap(p, v) < 0.78 && gap(p, v) < gap(o, v)) ||
          crowded(o, p)) {
        if (crossingNow && !atKerb(o.x, o.z)) {
          o.way = { a: o.way.b, b: o.way.a };
          o.aim = o.way.b;
          o.wait = 0.3;
          continue;
        }
        o.sign *= -1;
        o.way = null;
        o.yaw += Math.PI * (0.72 + random() * 0.56);
        o.wait = 0.3 + random() * 0.7;
        continue;
      }
      o.yaw = Math.atan2(p.x - o.x, p.z - o.z);
      o.x = p.x; o.z = p.z; o.s = s;
      if (ground) { o.footing = p; }
      o.distance += step;
      o.moving = true;
    }
    visible.sort((a, b) => a.far - b.far);
  }
  return { cars, walkers, visible, displaced, release, crossing, onRoad,
    step(dt, player, driving, people, talking, showPeople = true, rejoin, things = NOBODY) {
    if (dt > 0 && cars.length) {
      gather(player, driving, people, talking, showPeople);
      traffic(dt, player, driving, showPeople, rejoin);
    }
    if (showPeople) { stroll(dt, player, driving, people, talking, things); }
  } };
}

// Points to walk by, as metres ahead → {x, z}.
function follow(points) {
  return m => {
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1], b = points[i], d = gap(a, b);
      if (m < d) { return { x: a.x + (b.x - a.x) * m / d, z: a.z + (b.z - a.z) * m / d }; }
      m -= d;
    }
    return points[points.length - 1];
  };
}

// A small, bounded search through the same clearances the walk uses.
// Find a reachable spot by the door or kerb, never the centre of a wall.
// With `later` a search that is not over yet goes on when later.go() is called.
export function directions(start, goal, clear, arrived, later = null) {
  const queue = [], cost = new Map();
  function push(x, z, prev, g) {
    const key = Math.round(x - start.x) + Math.round(z - start.z) * 65536;
    if ((cost.get(key) ?? Infinity) <= g) { return; }
    cost.set(key, g);
    const item = { x, z, prev, key, g, score: g + Math.hypot(goal.x - x, goal.z - z) * 1.12 };
    let i = queue.length;
    while (i && queue[(i - 1) >> 1].score > item.score) {
      queue[i] = queue[(i - 1) >> 1];
      i = (i - 1) >> 1;
    }
    queue[i] = item;
  }
  function pop() {
    const first = queue[0], tail = queue.pop();
    if (queue.length) {
      let i = 0;
      while (2 * i + 1 < queue.length) {
        let child = 2 * i + 1;
        if (queue[child + 1]?.score < queue[child].score) { child++; }
        if (tail.score <= queue[child].score) { break; }
        queue[i] = queue[child];
        i = child;
      }
      queue[i] = tail;
    }
    return first;
  }
  push(start.x, start.z, null, 0);
  const moves = [[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [-1, 1], [-1, -1], [1, -1]];
  function go() {
    for (let n = 0; n < 3600 && queue.length; n++) {
      const p = pop();
      if (cost.get(p.key) < p.g) { continue; }
      if (arrived(p)) {
        const path = [];
        for (let a = p; a; a = a.prev) { path.push({ x: a.x, z: a.z }); }
        return path.reverse();
      }
      for (const [dx, dz] of moves) {
        if (clear(p.x + dx, p.z + dz, 0.4) && clear(p.x + dx / 2, p.z + dz / 2, 0.4)) {
          push(p.x + dx, p.z + dz, p, p.g + (dx && dz ? Math.SQRT2 : 1));
        }
      }
    }
    if (later) { later.go = queue.length ? go : null; }
    return [];
  }
  return go();
}

export function trail(parent) {
  const shape = new THREE.Shape();
  shape.moveTo(-0.31, -0.14);
  for (const [x, y] of [[0, 0.08], [0.31, -0.14], [0.31, 0.01], [0, 0.24], [-0.31, 0.01]]) { shape.lineTo(x, y); }
  const geo = new THREE.ShapeGeometry(shape);
  geo.rotateX(-Math.PI / 2);
  const mat = new THREE.MeshBasicMaterial({ color: 0xffcc66, transparent: true, opacity: 0.86, depthWrite: false });
  const marks = new THREE.InstancedMesh(geo, mat, 7);
  marks.frustumCulled = false;
  marks.count = 0;
  parent.add(marks);
  const matrix = new THREE.Matrix4();
  return {
    show(path, floor) {
      let count = 0;
      for (let i = 1; i < path.length && count < 7; i += 2) {
        const a = path[i], b = path[i + 1] || a, p = path[i - 1];
        const yaw = Math.atan2(p.x - b.x, p.z - b.z);
        marks.setMatrixAt(count++, matrix.makeRotationY(yaw).setPosition(a.x, floor(a.x, a.z) + 0.04, a.z));
      }
      marks.count = count;
      marks.instanceMatrix.needsUpdate = true;
    },
    dispose() { marks.removeFromParent(); marks.dispose(); mat.dispose(); geo.dispose(); },
  };
}
