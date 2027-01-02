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
   onRoad(x, z, r): whether a circle there reaches ground that cars sweep.

   On a network of roads (real-roads.js) a car follows its lane, and now and then takes a link to another:
   straight on over the mouth of a side street, a turn, the lane next to it, or a way round something
   that stands. While `car.link` is set it is on that way, and in the row of the lane it leads to.
   It begins one only when nobody it would cut off is near, waits for that at the line for a while
   (`car.turn`), and else goes on in its lane. `car.away`: it turns round out of sight beyond the edge. */
import * as THREE from "./three.js";
import { WALKER } from "./real-bodies.js";
import { CAR } from "./real-cars.js";
import { finish } from "./real-grow.js";
import { clearance } from "./real-merge.js";
import { SLOT, STEP, links } from "./real-roads.js";
import { STEP as RISE } from "./real-solid.js";

const far = (x, z) => Math.sqrt(x * x + z * z); // much faster than Math.hypot
const gap = (a, b) => far(a.x - b.x, a.z - b.z);
export const wrap = (s, n) => ((s % n) + n) % n;
export const aheadOf = (lane, a, b) => lane.open ? (b >= a ? b - a : Infinity) : wrap(b - a, lane.length);
export const behindOf = (lane, a, b) => lane.open ? (a >= b ? a - b : Infinity) : wrap(a - b, lane.length);
const halfPi = Math.PI / 2;

const LONG = CAR.long, WIDE = CAR.wide; // m: half a car
const BODY = 0.34;       // m: somebody's radius, unless they bring their own
const SPARE = 0.25;      // m a car keeps from anybody
// Cuts span centre positions. Leave room for both noses and the corner
// of the turning car, even when just one sample crosses the other lane.
const SETBACK = 2 * LONG + WIDE + SPARE;
// The same for one that backs out of a blocked street: its swept ground, and the line before it.
const SWEPT = LONG + 1.2, BACKLINE = LONG + 2;
const KERB = 0.45;       // m between the road's swept ground and whoever waits beside it
const ONTO = 0.3;        // m: nearer than this somebody counts as on the road (more than SPARE)
const AHEAD = 0.9;       // m between a car that stands for somebody and that body
const LOOK = 4;          // m ahead at which a walker decides about a crossing
const FAR = 34;          // m: a longer way along a road is judged by its first part
const PATIENCE = 6;      // s somebody waits before the next car gives way
const TIRED = 8;         // s: before a car that has stood this long only those who waited PATIENCE set off
const STILL = 0.3;       // m/s: slower than this a car counts as standing
const APART = 90;        // m of a network's lane for each car
const HILL_APART = 210;  // m of each hill lane for a car (~1 car per 105 m of two-way hill road)
const ROUND = 7.6;       // m from the front of a car to one that it goes round
const BEHIND = 10.5;     // m between a car and one that has stood long: it can pull out from there
const LONGER = 5;        // s that a car stands before others go round it
const CHOICES = [["on", 0.3], ["left", 0.12], ["right", 0.12]]; // how often a turn is taken where it can be
const CHANGES = [0.02, 0.1]; // how often, each SLOT, the lane at the kerb is changed for the next one, and the others
const FULL = 32;         // m of a lane for each car, at least, or nobody else turns into it
const BACKS = 1.2;       // m/s of a car that backs away from what it stands before
const REVERSES = 1.85;   // m/s of a car that backs out of a blocked street to the last junction
const EDGE = 0.6;        // m from the middle of its lane: a bicycle keeps to the kerb
export const FREE = Object.freeze({ metres: Infinity, why: null, around: null, aside: null });

const NOBODY = Object.freeze([]);
// From a point to a car's body, negative inside it: as deep as it lies under the nearest side.
// `on`: metres the car has driven on straight ahead.
function reachBox(x, z, cx, cz, cyaw, cw, cd, on = 0) {
  const c = Math.cos(cyaw), s = Math.sin(cyaw), dx = x - cx, dz = z - cz;
  const u = Math.abs(dx * c - dz * s - on / 2) - cw - Math.abs(on) / 2;
  const v = Math.abs(dz * c + dx * s) - cd;
  return u > 0 || v > 0 ? far(Math.max(0, u), Math.max(0, v)) : Math.max(u, v);
}
function reach(x, z, car, on = 0) {
  return reachBox(x, z, car.x, car.z, car.yaw, car.w ?? LONG, car.d ?? WIDE, on);
}
// Whether a car has `length` metres of its lane behind it well before somebody gets there in `t` s.
const paceOf = car => car.path?.hill ? (car.hillCruise || car.cruise) : car.cruise;
const passes = (car, length, t) => {
  const cr = paceOf(car);
  return length / cr + Math.max(0, cr - car.speed) ** 2 / (4.8 * cr) + 1.5 < t;
};
// Circles that cover a car or a bicycle, `r` wider.
const discs = (car, r) => (car.kind === "bike" ? [-0.55, 0.55] : [-1.453, 0, 1.453]).map(a =>
  ({ x: car.x + a * Math.cos(car.yaw), z: car.z - a * Math.sin(car.yaw), r: (car.kind === "bike" ? 0.5 : 1.19) + r }));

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

export function streetLife(options) {
  return finish(streetLifeSteps(options));
}

export function* streetLifeSteps({ streets = [], parkX, parkZ, quayZ, clear, inRange, strikes, spots,
  survey, ground, density = 1, home = { x: 0, z: 0 }, people = [], crossings = survey?.crossings ?? [],
  tips = ["coffee", "clock", "library", "car"], seed = 501 }) {
  const random = () => (seed = Math.imul(1664525, seed) + 1013904223 >>> 0) / 4294967296;
  const cars = [], walkers = [], visible = [], lanes = [], spot = { s: 0, off: 0 };
  const displaced = new Set(), displacedList = [], parked = new WeakMap();
  const rawAdd = displaced.add.bind(displaced), rawDel = displaced.delete.bind(displaced), rawClr = displaced.clear.bind(displaced);
  displaced.add = v => { if (!displaced.has(v)) { displacedList.push(v); } return rawAdd(v); };
  displaced.delete = v => {
    const ok = rawDel(v);
    if (ok) { const idx = displacedList.indexOf(v); if (idx >= 0) { displacedList.splice(idx, 1); } }
    return ok;
  };
  displaced.clear = () => { displacedList.length = 0; rawClr(); };
  const doors = new Set(); // those that passers-by are using (real-trips.js), like player.passage
  const addWalk = (x, z, yaw, path = null, s = 0) => {
    const point = { x, z };
    if (!clear(x, z, 0.4) || gap(point, home) < 3 || onRoad(x, z, 0.95) ||
        people.some(p => gap(p, point) < 1.2) || walkers.some(p => gap(p, point) < 3.2)) { return; }
    walkers.push(passer(point, yaw, path, s));
  };
  function passer(origin, yaw, path = null, s = 0) {
    return { ...origin, yaw, path, s, origin, sign: random() > 0.5 ? 1 : -1,
      speed: 1.05 + random() * 0.55, distance: 0, wait: 0, turn: random() * 6 + 2,
      kind: "visitor", material: WALKER, tip: tips[walkers.length % tips.length],
      w: 0.22, d: 0.22, moving: false, r: BODY, vx: 0, vz: 0 };
  }
  // Somebody who got out of a car walks off the road first, to where they can go on like anybody.
  // free(x, z, r): the way there. With `still` they are there at once.
  function join(who, free, still) {
    const to = goal => directions(who, who, free, goal, null, { level: ground }).slice(1);
    let way = to(p => atKerb(p.x, p.z) && roomy(p.x, p.z));
    if (!way.length) { way = to(p => atKerb(p.x, p.z)); }
    const end = way.at(-1);
    if (end) { who.origin = { x: end.x, z: end.z }; }
    if (still && end) { Object.assign(who, who.origin); }
    Object.assign(who, { roaming: true, trail: still || !end ? null : way, tries: 0, wait: 0 });
    if (!walkers.includes(who)) { walkers.push(who); }
  }
  const blocks = streets.filter(({ corners }) => corners.every(([x, z]) => inRange(x, z, -3)));
  const hillGates = [], hasHill = Boolean(survey?.routes?.some(r => r.hill));
  for (const path of survey?.routes ?? blocks.map(b => lane(b.corners))) {
    lanes.push(path);
    path.cars = [];
    if (path.hill && ground && path.bakeHeight) { yield; path.bakeHeight(ground); }
    if (path.hill > 0 && path.gates) { hillGates.push(...path.gates); }
    const span = path.open ? Math.max(0, path.length - 18) : path.length;
    const apart = (path.hill ? HILL_APART : APART) / density;
    const count = path.open ? (span > 10 ? Math.max(1, Math.floor(path.length / apart + random())) : 0)
      : path.away ? Math.max(path.rank ? 0 : 2, Math.floor(path.length * density / APART + random()))
      : Math.max(2, Math.floor(path.length * density / 60 + random()));
    const phase = random(), first = cars.length;
    for (let i = 0; i < count; i++) {
      let s = path.open ? 4 + span * (i + phase) / count : path.length * (i + phase) / count;
      if (path.gates) {
        for (const g of path.gates) {
          const [g0, g1] = path === g.up ? [g.up0 - 2, g.up1 + 2] : [g.dn0 - 2, g.dn1 + 2];
          if (s >= g0 && s <= g1) { s = g0 > 12 ? g0 - 4 : Math.min(path.length - 6, g1 + 4); }
        }
      }
      const cruise = 5.8 + random() * 2.2, hillCruise = hasHill ? 7.15 + random() * 3.65 : cruise;
      const startSpeed = path.hill ? hillCruise : cruise;
      const p = path.at(s);
      if (ground && p.y === undefined) { p.y = ground(p.x, p.z); }
      if (p.yBase === undefined && p.y !== undefined) { p.yBase = p.y; }
      cars.push({ ...p, pitch: p.pitch || 0, braking: false, kind: "car", s, path,
        next: first + (i + 1) % count, cruise, hillCruise, speed: startSpeed,
        w: LONG, d: WIDE, held: false, waited: 0, yields: NOBODY, yieldLists: [[], []],
        turnObj: { link: null, look: 0, go: false, wait: 0, must: false },
        link: null, turn: null, entry: null, reverse: null, slot: -1, back: 0, look: 0, away: false });
      path.cars.push(cars[cars.length - 1]);
    }
  }
  order();
  // A stopped car keeps its body when a passer-by takes the wheel.
  function release(car) {
    const line = car.path.cars;
    line.splice(line.indexOf(car), 1);
    cars.splice(cars.indexOf(car), 1);
    car.path = car.link = car.turn = car.reverse = null;
    order();
  }
  function order() {
    for (let li = 0; li < lanes.length; li++) {
      const lane = lanes[li], row = lane.cars, len = row.length;
      for (let i = 0; i < len; i++) {
        row[i].next = lane.open && i === len - 1 ? -1 : cars.indexOf(row[(i + 1) % len]);
      }
    }
  }
  // A car pushed along the road may have passed others in its row.
  function refile(car, previous) {
    const line = previous?.cars, at = line?.indexOf(car);
    if (at >= 0) { line.splice(at, 1); }
    file(car, car.path, car.s);
    order();
  }
  // A car or a bicycle that stands at `s` of a lane goes on from there with the traffic.
  function enter(car, path, s, cruise) {
    file(car, path, s);
    cars.push(car);
    if (!car.hillCruise) { car.hillCruise = hasHill ? 7.15 + random() * 3.65 : cruise; }
    car.yieldLists ??= [[], []];
    if (!car.turnObj) { car.turnObj = { link: null, look: 0, go: false, wait: 0, must: false }; }
    Object.assign(car, { path, s, cruise, braking: false, held: false, waited: 0, yields: NOBODY,
      link: null, turn: null, entry: path.defaultEntry || null, reverse: null, slot: -1, back: 0, look: 0 });
    order();
  }
  // Where a car, or a bicycle nearer to the kerb, is `s` metres along a lane.
  function along(car, s, path = car.path, out = null) {
    const { link } = car;
    const p = link && path === car.path && s < car.until
      ? poseOn(link, link.long - car.until + s, out)
      : path.at(s, out);
    p.w = car.w; p.d = car.d;
    if (car.kind === "bike") { // a block's lane runs round its kerb, a surveyed one inside of it
      const side = survey ? EDGE : -EDGE;
      p.x += side * Math.sin(p.yaw);
      p.z += side * Math.cos(p.yaw);
    }
    return p;
  }
  function setTurn(car, link, go = false, must = false) {
    let t = car.turnObj;
    if (!t) { t = car.turnObj = { link: null, look: 0, go: false, wait: 0, must: false }; }
    t.link = link; t.look = 0; t.go = go; t.wait = 0; t.must = must;
    car.turn = t;
  }
  function poseOn({ way }, m, out = null) {
    const i = Math.max(0, Math.min(way.length - 2, Math.floor(m / STEP))), k = Math.max(0, m / STEP - i);
    const a = way[i], b = way[i + 1], t = Math.atan2(Math.sin(b.yaw - a.yaw), Math.cos(b.yaw - a.yaw));
    const px = a.x + k * (b.x - a.x), pz = a.z + k * (b.z - a.z), pyaw = a.yaw + k * t;
    if (out) {
      out.x = px; out.z = pz; out.yaw = pyaw; out.hasY = false;
      return out;
    }
    return { x: px, z: pz, yaw: pyaw };
  }
  const net = lanes.some(path => path.away || path.open) ? links(lanes, (x, z, r) => clear(x, z, r, true)) : null;
  if (net) {
    for (const path of lanes) {
      path.blocked = null;
      if (!path.open) { continue; }
      const p0 = path.at(0);
      let bestEntry = null;
      for (const o of lanes) {
        if (o === path) { continue; }
        if (o.open) {
          const pe = o.at(o.length);
          if ((pe.x - p0.x) ** 2 + (pe.z - p0.z) ** 2 < 36 * 36) {
            yield;
            for (const ex of net.exits(o)) {
              if (ex.lane === path && ex.to < 16 && (!bestEntry || ex.to < bestEntry.to)) { bestEntry = ex; }
            }
          }
        }
        for (let s = 0; s < o.length; s += SLOT) {
          const ps = o.at(s);
          if ((ps.x - p0.x) ** 2 + (ps.z - p0.z) ** 2 > 34 * 34) { continue; }
          yield;
          for (const l of Object.values(net.turns(o, s))) {
            if (l.lane === path && l.to < 16 && (!bestEntry || l.to < bestEntry.to)) { bestEntry = l; }
          }
        }
      }
      path.defaultEntry = bestEntry;
    }
    for (const car of cars) {
      if (car.path.open && !car.entry) { car.entry = car.path.defaultEntry || null; }
    }
  }
  yield;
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
  const area = 210 / density;
  if (survey) {
    const stride = Math.round(area / survey.area);
    for (let i = 0; i < survey.ground.length; i += stride) {
      if (i % (stride * 32) === 0) { yield; }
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
  const bodies = [], bodyPool = [], roomPool = [], turning = [], crossers = [], askers = new Map();
  let bodyCount = 0, clock = 0;
  const poseA = { x: 0.1, z: 0.1, yaw: 0.1, y: 0.1, pitch: 0.1, hasY: false, w: 0.1, d: 0.1 };
  const poseB = { x: 0.1, z: 0.1, yaw: 0.1, y: 0.1, pitch: 0.1, hasY: false, w: 0.1, d: 0.1 };
  const poseR = { x: 0.1, z: 0.1, yaw: 0.1, y: 0.1, pitch: 0.1, hasY: false, w: 0.1, d: 0.1 };
  const CAR_OFFS = [-1.453, 0, 1.453], BIKE_OFFS = [-0.55, 0.55];

  function pushBody(x, z, vx, vz, r, car = null) {
    let b = bodyPool[bodyCount];
    if (!b) { b = bodyPool[bodyCount] = { x: 0, z: 0, vx: 0, vz: 0, r: 0, car: null }; }
    b.x = x; b.z = z; b.vx = vx; b.vz = vz; b.r = r; b.car = car;
    bodies[bodyCount++] = b;
  }

  // How far a car may drive along its lane before it is `spare` from somebody, up to `most` metres.
  // `soon`: also from where they will be within a second. It may always leave whoever it is
  // nearer to already, and never goes nearer. `blocker`: who that is.
  let blocker = null;
  function room(car, most, spare, soon) {
    let free = most, extra = 0;
    blocker = null;
    // On its way over other lanes a car looks out for those that drive there.
    if (car.link) {
      for (let i = 0; i < cars.length; i++) {
        const o = cars[i];
        if (o === car || o.link || o.motion || gap(o, car) >= 14) { continue; }
        const offs = o.kind === "bike" ? BIKE_OFFS : CAR_OFFS;
        const rad = o.kind === "bike" ? 0.5 : 1.15;
        const c = Math.cos(o.yaw), s = Math.sin(o.yaw);
        for (let j = 0; j < offs.length; j++) {
          let b = roomPool[extra];
          if (!b) { b = roomPool[extra] = { x: 0, z: 0, vx: 0, vz: 0, r: 0, car: null }; }
          b.x = o.x + offs[j] * c; b.z = o.z - offs[j] * s; b.vx = 0; b.vz = 0; b.r = rad; b.car = o;
          extra++;
        }
      }
    }
    const baseLen = bodies.length, total = baseLen + extra;
    for (let idx = 0; idx < total; idx++) {
      const b = idx < baseLen ? bodies[idx] : roomPool[idx - baseLen];
      if (b.car === car) { continue; }
      const vx = soon ? b.vx : 0, vz = soon ? b.vz : 0;
      const near = free + LONG + WIDE + b.r + spare + Math.abs(vx) + Math.abs(vz);
      if ((b.x - car.x) ** 2 + (b.z - car.z) ** 2 > near * near) { continue; }
      for (let k = 0; k < (vx || vz ? 4 : 1); k++) {
        const x = b.x + vx * k / 3, z = b.z + vz * k / 3;
        const now = reachBox(x, z, car.x, car.z, car.yaw, car.w, car.d) - b.r, keep = Math.min(spare, now - 1e-6);
        if (k && now <= 0) { break; }
        for (let u = 0, last = 0; ; ) {
          let left;
          if (u) {
            const p = along(car, car.s + u, car.path, poseR);
            left = reachBox(x, z, p.x, p.z, p.yaw, car.w, car.d) - b.r - keep;
          } else {
            left = now - keep;
          }
          if (left < 0) { free = last; blocker = b; break; }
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
    bodyCount = 0;
    for (let i = 0; i < people.length; i++) {
      const o = people[i], waits = askers.get(o.who ?? o);
      const goes = !waits || waits.go || waits.on;
      pushBody(o.x, o.z, goes && o.vx || 0, goes && o.vz || 0, o.r ?? BODY, null);
    }
    turning.length = 0;
    if (net && showPeople) {
      for (let i = 0; i < cars.length; i++) {
        if (cars[i].link || cars[i].turn || cars[i].reverse) { turning.push(cars[i]); }
      }
    }
    for (let i = 0; i < walkers.length; i++) {
      const o = walkers[i];
      if (showPeople && (o.cross || o.motion || o.roaming)) {
        pushBody(o.x, o.z, o.vx || 0, o.vz || 0, o.r ?? BODY, null);
      } else if (turning.length) {
        for (let j = 0; j < turning.length; j++) {
          const c = turning[j];
          if (Math.abs(c.x - o.x) < 24 && Math.abs(c.z - o.z) < 24) {
            pushBody(o.x, o.z, 0, 0, o.r ?? BODY, null); // a turn may cut the corner where they stand
            break;
          }
        }
      }
    }
    if (displacedList.length) {
      for (let i = 0; i < displacedList.length; i++) {
        const car = displacedList[i];
        let outline = parked.get(car);
        if (!outline || outline.x !== car.x || outline.z !== car.z || outline.yaw !== car.yaw) {
          const circles = discs(car, 0).map(d => ({ ...d, car, vx: 0, vz: 0 }));
          outline = { x: car.x, z: car.z, yaw: car.yaw, circles };
          parked.set(car, outline);
        }
        for (let j = 0; j < outline.circles.length; j++) {
          const d = outline.circles[j];
          pushBody(d.x, d.z, 0, 0, d.r, d.car);
        }
      }
    }
    // Reserve the swept door and the rider's foothold for the whole transfer.
    for (let i = 0; i < cars.length; i++) {
      const car = cars[i];
      const waitingExit = car.path.open && !car.link && car.speed < STILL && car.path.length - car.s < 8;
      const activeRev = car.reverse && (car.reverse.stage === "arc" || car.speed < -0.05);
      if ((!car.link && !activeRev && !waitingExit) || car.motion) { continue; }
      const c = Math.cos(car.yaw), s = Math.sin(car.yaw);
      const vx = c * car.speed, vz = -s * car.speed;
      const offs = car.kind === "bike" ? BIKE_OFFS : CAR_OFFS;
      const rad = car.kind === "bike" ? 0.5 : 1.15;
      for (let j = 0; j < offs.length; j++) {
        pushBody(car.x + offs[j] * c, car.z - offs[j] * s, vx, vz, rad, car);
      }
    }
    const reserve = ({ sector, spot: sp }) => {
      for (let j = 0; j < sector.length; j++) { pushBody(sector[j].x, sector[j].z, 0, 0, 0.27, null); }
      pushBody(sp.x, sp.z, 0, 0, BODY, null);
    };
    if (player.passage) { reserve(player.passage); }
    if (doors.size) { doors.forEach(reserve); }
    if (driving && driven?.yaw !== undefined) {
      const c = Math.cos(driven.yaw), s = Math.sin(driven.yaw);
      const vx = c * (driven.speed || 0), vz = -s * (driven.speed || 0);
      const offs = driven.kind === "bike" ? BIKE_OFFS : CAR_OFFS;
      const rad = driven.kind === "bike" ? 0.5 : 1.19;
      for (let j = 0; j < offs.length; j++) {
        pushBody(driven.x + offs[j] * c, driven.z - offs[j] * s, vx, vz, rad, null);
      }
    } else if (showPeople && !player.riding) {
      pushBody(player.x, player.z, player.vx || 0, player.vz || 0,
        player.r ?? BODY + (player.reach || 0), null);
    }
    bodies.length = bodyCount;
  }
  // Whether a car stands beyond the edge as a whole, or in part.
  const beyond = (car, all) => {
    if (car.link) { return false; }
    const aw = car.path.away;
    if (!aw) { return false; }
    const s = car.s;
    return Boolean(all ? aw(s) && aw(s - 3) && aw(s + 3) : aw(s) || aw(s - 4) || aw(s + 4));
  };
  // The street goes on level beyond the edge.
  function level(path, s, p) {
    if (p.hasY) { return p.y; }
    if (path.away?.(s)) {
      for (let m = 0; m < 60; m++) {
        if (!path.away(s + m)) { const q = path.at(s + m, poseB); return ground(q.x, q.z); }
        if (m && !path.away(s - m)) { const q = path.at(s - m, poseB); return ground(q.x, q.z); }
      }
    }
    return ground(p.x, p.z);
  }
  // Whether a car may take a way now: nobody drives into it, stands in it or needs to brake for it.
  function open(car, link) {
    const { way, long, lane, to, cuts, round } = link, late = car.speed < 1 ? 1.2 : 0.3;
    const tired = Math.max(car.waited, car.turn?.wait ?? 0) > LONGER / 2;
    const entry = round ? to : to - long;
    for (const o of lane.cars) {
      if (o === car) { continue; }
      const past = aheadOf(lane, entry, o.s), before = behindOf(lane, entry, o.s);
      // Only what stands is passed, nobody who is about to go on.
      if (round && (o.link || o.back || o.speed > STILL) &&
          aheadOf(lane, car.s, o.link?.round ? o.until : o.s) < aheadOf(lane, car.s, to)) { return false; }
      if (past < 7.5 + link.room || (!round && before < 6.5 + 1.6 * Math.max(0, o.speed))) { return false; }
    }
    // It does not end right before something that stands there: from so near nobody gets round it.
    for (const b of bodies) {
      if (!b.car || b.vx || b.vz || b.car.link) { continue; }
      spot.s = null;
      lane.beside(b.x, b.z, spot, 1 + BODY + SPARE);
      if (spot.s !== null && aheadOf(lane, to, spot.s) < ROUND + LONG + 1) { return false; }
    }
    for (const { lane: o, s, half, to: end } of cuts) {
      const time = late + (end + 2 * LONG) / 4 + 0.8, wide = Math.max(half + LONG + 1, SETBACK);
      for (const c of o.cars) {
        if (c === car || c.link) { continue; }
        const past = o.open ? c.s - (s - wide) : wrap(c.s - s + wide, o.length);
        const before = o.open ? (s - wide) - c.s : o.length - past;
        // Those who come stop for it (see `giveWay`), but only one that has waited makes them.
        const v = Math.max(0, c.speed), stops = 2 + v + v * v / 5;
        if ((past >= 0 && past < 2 * wide) || (before > 0 && before < (c.waited > LONGER ? 1 : tired ? stops : paceOf(c) * time))) { return false; }
      }
    }
    for (const o of cars) {
      if (o === car || gap(o, car) > long + 24) { continue; }
      const after = o.link && o.link.lane === lane && Math.abs(o.link.to - to) < 1;
      // One that has stood for long on its way keeps only the place where it stands: two that wait for each
      // other would wait for ever.
      if (o.reverse?.stage === "arc") {
        const revWay = o.reverse.entry.way, last = Math.min(revWay.length, Math.ceil((o.reverse.m + LONG) / STEP) + 1);
        for (let i = 0; i < last; i += 2) {
          for (let k = 0; k < way.length; k += 2) {
            if (gap(way[k], revWay[i]) < 4.3) { return false; }
          }
        }
      }
      if (o.link && !after && o.waited <= LONGER) {
        const first = Math.max(0, Math.floor((o.link.long - o.until + o.s - LONG) / STEP));
        for (let i = first; i < o.link.way.length; i += 2) {
          for (let k = 0; k < way.length; k += 2) {
            if (gap(way[k], o.link.way[i]) < 3.2) { return false; }
          }
        }
      }
      if (o.speed < (o.path === car.path ? 2.5 : 1) || o.motion) {
        const offs = o.kind === "bike" ? BIKE_OFFS : CAR_OFFS;
        const rad = (o.kind === "bike" ? 0.5 : 1.19) - 0.19;
        const co = Math.cos(o.yaw), so = Math.sin(o.yaw);
        for (let k = 0; k < way.length; k += 2) {
          const p = way[k];
          for (let di = 0; di < offs.length; di++) {
            if (reachBox(o.x + offs[di] * co, o.z - offs[di] * so, p.x, p.z, p.yaw, LONG, WIDE) - rad < SPARE) { return false; }
          }
        }
      }
    }
    for (let k = 0; k < way.length; k += 2) {
      const p = way[k];
      for (let j = 0; j < bodies.length; j++) {
        const b = bodies[j];
        if (b.car === car || b.car?.link) { continue; }
        if (reachBox(b.x + b.vx, b.z + b.vz, p.x, p.z, p.yaw, LONG, WIDE) - b.r <= SPARE ||
            reachBox(b.x, b.z, p.x, p.z, p.yaw, LONG, WIDE) - b.r <= SPARE) {
          return false;
        }
      }
    }
    return true;
  }
  // How far a car may go before a stretch of its lane that another one is about to cross or to use.
  function giveWay(car) {
    let free = Infinity;
    for (const o of crossers) {
      if (o === car) { continue; }
      if (o.link !== null) {
        const gone = o.link.long - o.until + o.s;
        for (const { lane: path, s, half, to } of o.link.cuts) {
          if (path !== car.path || gone > to + 2 * LONG) { continue; }
          const d = aheadOf(path, car.s, s - Math.max(half + LONG + 1, SETBACK));
          // A merge can end less than a braking distance from a crossing.
          // Only the part beyond the merge follows this lane.
          if (car.link && d <= car.until - car.s) { continue; }
          if (d < 40 && car.speed * car.speed <= 7 * d + 0.5) { free = Math.min(free, d); }
        }
      } else if (!car.link && o.reverse?.kind === "entry" && (o.reverse.stage === "arc" || o.reverse.go || o.reverse.wait > LONGER / 2)) {
        const e = o.reverse.entry;
        if (e.from === car.path) {
          const d = aheadOf(car.path, car.s, e.begin - 2 * LONG - 3);
          if (d < 40 && car.speed * car.speed <= 7 * d + 0.5) { free = Math.min(free, d); }
        }
        for (const { lane: path, s, half } of e.cuts) {
          if (path !== car.path) { continue; }
          const d = aheadOf(path, car.s, s - half - BACKLINE);
          if (d < 40 && car.speed * car.speed <= 7 * d + 0.5) { free = Math.min(free, d); }
        }
      }
    }
    return free;
  }
  // It leaves its lane, `m` metres along the way already. In the row it goes behind those ahead of its end.
  function take(car, link, m) {
    const { path } = car, { lane, to, long } = link;
    if (lane !== path) { car.entry = link; }
    path.cars.splice(path.cars.indexOf(car), 1);
    const initS = to - long + m;
    file(car, lane, link.round ? to : to - long, initS);
    car.path = lane; car.link = link; car.reverse = null;
    car.s = initS; car.until = to; car.turn = null; car.slot = -1; car.waited = 0;
    order();
    if (!crossers.includes(car)) { crossers.push(car); }
  }
  function file(car, path, s, rawS = s) {
    const line = path.cars;
    if (path.open) {
      let at = line.length;
      for (let i = 0; i < line.length; i++) {
        const o = line[i], p = o.link?.round ? o.until : o.s;
        if (p > s + 1e-4 || (Math.abs(p - s) <= 1e-4 && o.s >= rawS)) { at = i; break; }
      }
      line.splice(at, 0, car);
      return;
    }
    // One that goes round something has its place where it comes back, whoever follows it is behind it.
    let best = -1, bestAhead = Infinity;
    for (let i = 0; i < line.length; i++) {
      const o = line[i];
      const ah = o.link?.round
        ? wrap(o.until + 1 - s, path.length) - (o.until - o.s) / 1000
        : wrap(o.s - s, path.length);
      if (best < 0 || ah < bestAhead) { best = i; bestAhead = ah; }
    }
    line.splice(Math.max(0, best), 0, car);
  }
  const standingDiscs = [];
  let drivenStill = 0, nextBlockScan = 0;

  function wayHitsStanding(way) {
    if (!standingDiscs.length) { return false; }
    for (let i = 0; i < way.length; i += 2) {
      const p = way[i];
      for (let j = 0; j < standingDiscs.length; j++) {
        const d = standingDiscs[j];
        if (reach(d.x, d.z, p) - d.r <= SPARE) { return true; }
      }
    }
    return false;
  }
  function isLaneBlockedAt(lane, fromS) {
    if (!lane.blocked) { return false; }
    if (lane.open) { return fromS <= lane.blocked.s + 2; }
    return aheadOf(lane, fromS, lane.blocked.s) < 75;
  }
  function blockedEntry(link) {
    return isLaneBlockedAt(link.lane, link.to) || wayHitsStanding(link.way);
  }
  function hasBypassAt(lane, obsS) {
    const tryS = lane.open ? Math.max(1, obsS - 11) : wrap(obsS - 11, lane.length);
    if (lane.open && obsS < 3) { return false; }
    for (const d of [9, 13]) {
      if (net.side(lane, tryS, d).some(l => !isLaneBlockedAt(l.lane, l.to) && !wayHitsStanding(l.way))) { return true; }
    }
    for (const d of [8, 11, 14]) {
      if (net.over(lane, tryS, d, 8).some(l => !wayHitsStanding(l.way))) { return true; }
    }
    if (lane.open && lane.length - obsS < 18) {
      if (net.exits(lane).some(l => l.begin <= obsS - 2 && !isLaneBlockedAt(l.lane, l.to) && !wayHitsStanding(l.way))) {
        return true;
      }
    }
    return false;
  }
  function updateBlocked(dt, driving, driven) {
    if (driving && driven?.yaw !== undefined && Math.abs(driven.speed || 0) < STILL) { drivenStill += dt; }
    else { drivenStill = 0; }
    const hasObstacles = displaced.size > 0 || drivenStill > 2.2;
    let anyMarked = false;
    for (let i = 0; i < lanes.length; i++) { if (lanes[i].blocked) { anyMarked = true; break; } }
    if (!hasObstacles && !anyMarked) { return; }
    if (clock < nextBlockScan) { return; }
    nextBlockScan = clock + 0.5;

    standingDiscs.length = 0;
    if (displacedList.length) {
      for (let i = 0; i < displacedList.length; i++) {
        const o = displacedList[i];
        if (o.motion || (o.trip && o.trip.stage !== "rest")) { continue; }
        for (const d of discs(o, 0)) { standingDiscs.push(d); }
      }
    }
    if (drivenStill > 2.2 && driven?.yaw !== undefined) {
      for (const d of discs(driven, 0)) { standingDiscs.push(d); }
    }
    if (!standingDiscs.length) {
      for (let i = 0; i < lanes.length; i++) { lanes[i].blocked = null; }
      return;
    }
    for (let i = 0; i < lanes.length; i++) {
      const l = lanes[i];
      let hitS = -1;
      for (let j = 0; j < standingDiscs.length; j++) {
        const d = standingDiscs[j];
        if ((d.x - l.x) ** 2 + (d.z - l.z) ** 2 > (l.wide + 4) ** 2) { continue; }
        spot.s = null;
        l.beside(d.x, d.z, spot, d.r + SPARE + 1.5);
        if (spot.s !== null && spot.off < d.r + SPARE) {
          if (hitS < 0 || (l.open && spot.s < hitS)) { hitS = spot.s; }
        }
      }
      if (hitS >= 0 && (!net || !hasBypassAt(l, hitS))) {
        l.blocked = { s: hitS };
      } else {
        l.blocked = null;
      }
    }
    // Transitively mark an open lane blocked if every exit from it is blocked right at the merge.
    if (net) {
      const mergeBlocked = e => wayHitsStanding(e.way) || Boolean(e.lane.blocked &&
        (e.lane.open ? e.lane.blocked.s - e.to < 25 : aheadOf(e.lane, e.to, e.lane.blocked.s) < 25));
      for (let pass = 0; pass < 2; pass++) {
        for (let i = 0; i < lanes.length; i++) {
          const l = lanes[i];
          if (!l.open || l.blocked) { continue; }
          const ex = net.exits(l);
          if (ex.length && ex.every(mergeBlocked)) {
            l.blocked = { s: l.length };
          }
        }
      }
    }
  }

  const exitScratchA = [], exitScratchB = [];
  function ensureExit(car) {
    const all = net?.exits(car.path);
    if (!all?.length) { return; }
    exitScratchA.length = 0;
    let hasUnblockedPrimary = false;
    for (let i = 0; i < all.length; i++) {
      const l = all[i];
      if (l.begin >= car.path.length - 4.5) {
        exitScratchA.push(l);
        if (!blockedEntry(l)) { hasUnblockedPrimary = true; }
      }
    }
    exitScratchB.length = 0;
    const src = hasUnblockedPrimary ? exitScratchA : all;
    for (let i = 0; i < src.length; i++) {
      if (!blockedEntry(src[i])) { exitScratchB.push(src[i]); }
    }
    const list = exitScratchB.length ? exitScratchB : (exitScratchA.length ? exitScratchA : all);
    let roomCount = 0;
    for (let i = 0; i < list.length; i++) {
      const l = list[i];
      if (l.lane.cars.length < Math.max(1, Math.floor(l.lane.length / FULL))) { roomCount++; }
    }
    let link = list[0];
    if (roomCount) {
      let pick = Math.floor(random() * roomCount);
      for (let i = 0; i < list.length; i++) {
        const l = list[i];
        if (l.lane.cars.length < Math.max(1, Math.floor(l.lane.length / FULL)) && pick-- === 0) { link = l; break; }
      }
    } else {
      link = list[Math.floor(random() * list.length)];
    }
    setTurn(car, link, false, true);
  }
  function hillMayEnter(upLane) {
    if (upLane.blocked) { return 0; }
    const dnLane = upLane.pair;
    const total = upLane.cars.length + (dnLane ? dnLane.cars.length : 0);
    const maxTotal = Math.max(2, Math.floor(upLane.length / 92));
    if (total >= maxTotal) { return 0; }
    for (let i = 0; i < upLane.cars.length; i++) {
      if (upLane.cars[i].s < Math.min(68, upLane.length * 0.25)) { return 0; }
    }
    const minTotal = Math.max(1, Math.ceil(upLane.length / 132));
    if (total < minTotal) { return 0.85; }
    return 0.36 * Math.max(0.18, (maxTotal - total) / Math.max(1, maxTotal - minTotal));
  }
  // Every few metres a car makes up its mind about the turns that come.
  function choose(car) {
    const { path } = car;
    if (path.open && path.length - car.s < 36) { ensureExit(car); return; }
    if (path.hill) { return; }
    const lookAt = path.open ? Math.min(path.length - 0.1, car.s + 14 + car.speed) : wrap(car.s + 14 + car.speed, path.length);
    const slot = Math.floor(lookAt / SLOT);
    if (slot === car.slot) { return; }
    car.slot = slot;
    if (path.hold) { return; }
    const unseen = path.away(slot * SLOT);
    const hereBlocked = isLaneBlockedAt(path, car.s);
    let link = null;
    if (!unseen && (hereBlocked || random() < CHANGES[Math.min(1, path.rank)])) {
      const sideLinks = net.side(path, slot * SLOT, 14);
      let okCount = 0;
      for (let i = 0; i < sideLinks.length; i++) { if (!blockedEntry(sideLinks[i])) { okCount++; } }
      if (okCount) {
        let pick = Math.floor(random() * okCount);
        for (let i = 0; i < sideLinks.length; i++) {
          if (!blockedEntry(sideLinks[i]) && pick-- === 0) { link = sideLinks[i]; break; }
        }
      }
    }
    if (!link) {
      const turns = net.turns(path, slot * SLOT);
      for (let ci = 0; ci < CHOICES.length; ci++) {
        const kind = CHOICES[ci][0], chance = CHOICES[ci][1];
        const cand = turns[kind];
        if (!cand || link || blockedEntry(cand)) { continue; }
        const p = cand.lane.hill > 0 ? hillMayEnter(cand.lane) : (hereBlocked ? 1 : unseen ? 0.35 : chance);
        if (p > 0 && random() < p) { link = cand; }
      }
    }
    const cap = link?.lane.hill ? Math.max(2, Math.ceil(link.lane.length / 140)) : Math.max(1, Math.floor((link?.lane.length || 0) / FULL));
    if (link && (hereBlocked || link.lane.cars.length < cap)) {
      setTurn(car, link, false, false);
    }
  }
  // What a car stands before: metres to the near and the far end of it, along its lane.
  function queue(car) {
    const { path } = car, row = [];
    for (const b of bodies) {
      if (b.car === car || gap(b, car) > 40) { continue; }
      path.beside(b.x, b.z, spot);
      if (spot.off < b.r + SPARE) { row.push([aheadOf(path, car.s, spot.s), b.r]); }
    }
    for (const o of path.cars) {
      if (o !== car && o.speed < STILL) { row.push([aheadOf(path, car.s, o.s), LONG]); }
    }
    let near = 0, end = 0;
    for (const [d, r] of row.sort((a, b) => a[0] - b[0])) {
      if (d - r > (end ? end + 2 * LONG + 3 : LONG + BEHIND)) { break; }
      near ||= d - r;
      end = Math.max(end, d + r);
    }
    return end && [near - LONG, end];
  }
  function clearBetween(path, fromS, toS) {
    if (!standingDiscs.length) { return true; }
    for (let j = 0; j < standingDiscs.length; j++) {
      const d = standingDiscs[j];
      spot.s = null;
      path.beside(d.x, d.z, spot, d.r + SPARE + 1.2);
      if (spot.s === null || spot.off >= d.r + SPARE) { continue; }
      const between = path.open ? spot.s >= fromS - 2 && spot.s <= toS + 2
        : aheadOf(path, fromS, spot.s) <= aheadOf(path, fromS, toS) + 4;
      if (between) { return false; }
    }
    return true;
  }
  // In a blocked street with no room to pass, cars back out in order (the last one first) to the last junction.
  function startReverse(car) {
    const { path, s } = car;
    for (let i = 0; i < cars.length; i++) {
      const o = cars[i];
      if (o !== car && o.reverse?.fromLane === path) { return false; }
    }
    const maxBack = path.open ? Math.min(s, 360) : 135;
    for (let i = 0; i < path.cars.length; i++) {
      const o = path.cars[i];
      if (o === car) { continue; }
      if (path.open ? o.s <= s && s - o.s < 360 : (!o.link && behindOf(path, s, o.s) < maxBack)) { return false; }
    }
    for (let back = 2; back <= maxBack; back += SLOT) {
      const rawS = path.open ? s - back : wrap(s - back, path.length);
      if (path.open && rawS < 1) { break; }
      const slotS = Math.floor(rawS / SLOT) * SLOT;
      if (!clearBetween(path, slotS, s)) { break; }
      const cands = [...Object.values(net.turns(path, slotS)), ...net.side(path, slotS, 14)]
        .filter(l => l.lane !== path && !blockedEntry(l));
      if (cands.length) {
        car.reverse = { stage: "lane", kind: "slot", targetS: slotS, link: cands[0], fromLane: path, wait: 0 };
        car.turn = null;
        car.back = 0;
        return true;
      }
    }
    if (path.open && s < 360) {
      const cand = [car.entry, path.defaultEntry].find(e => e && e.from !== path && !e.from.hill &&
        e.to <= s + 0.3 && !isLaneBlockedAt(e.from, e.begin) && !wayHitsStanding(e.way) &&
        clearBetween(path, Math.max(0, e.to), s));
      if (cand) {
        const endS = Math.min(s, Math.max(0, cand.to));
        const waitS = Math.min(s, Math.max(endS, 3.4));
        car.reverse = { stage: "lane", kind: "entry", targetS: waitS, endS, go: false, entry: cand, fromLane: path, wait: 0 };
        car.turn = null;
        car.back = 0;
        return true;
      }
    }
    return false;
  }
  function canBackIntoEntry(car, e) {
    const tired = (car.reverse ? car.reverse.wait : car.waited) > LONGER;
    for (let i = 0; i < e.from.cars.length; i++) {
      const o = e.from.cars[i];
      if (o === car) { continue; }
      const past = aheadOf(e.from, e.begin, o.s), before = behindOf(e.from, e.begin, o.s);
      if (past < e.long + 3 || before < (tired ? 6.2 + Math.max(0, o.speed) : 8.5 + 1.6 * Math.max(0, o.speed))) {
        return false;
      }
    }
    for (let i = 0; i < cars.length; i++) {
      const o = cars[i];
      if (o === car || gap(o, car) > e.long + 12) { continue; }
      const outline = discs(o, 0);
      for (let k = 0; k < e.way.length; k += 2) {
        const p = e.way[k];
        for (let j = 0; j < outline.length; j++) {
          if (reach(outline[j].x, outline[j].z, p) - outline[j].r <= SPARE + 0.12) { return false; }
        }
      }
    }
    for (const { lane: cutLane, s, half } of e.cuts) {
      const wide = half + SWEPT;
      for (let i = 0; i < cutLane.cars.length; i++) {
        const c = cutLane.cars[i];
        if (c === car || c.link) { continue; }
        const past = cutLane.open ? c.s - (s - wide) : wrap(c.s - s + wide, cutLane.length);
        const before = cutLane.open ? (s - wide) - c.s : cutLane.length - past;
        const v = Math.max(0, c.speed), stops = 3 + v + v * v / 5;
        // One that stands at its line waits for this very car (see `giveWay`).
        if (tired && !v && before > BACKLINE - SWEPT - 0.01) { continue; }
        if ((past >= 0 && past < 2 * wide) || (before > 0 && before < (tired ? stops : paceOf(c) * 2.2))) {
          return false;
        }
      }
    }
    for (let i = 0; i < crossers.length; i++) {
      const o = crossers[i];
      if (o === car || !o.link) { continue; }
      const first = Math.max(0, Math.floor((o.link.long - o.until + o.s - LONG) / STEP));
      for (let m = first; m < o.link.way.length; m += 2) {
        for (let k = 0; k < e.way.length; k += 2) {
          if (gap(e.way[k], o.link.way[m]) < 4.3) { return false; }
        }
      }
    }
    for (let k = 0; k < e.way.length; k += 2) {
      const p = e.way[k];
      for (let j = 0; j < bodies.length; j++) {
        const b = bodies[j];
        if (b.car === car) { continue; }
        if (reach(b.x, b.z, p) - b.r <= 0.04) { return false; }
      }
    }
    return true;
  }
  function stepReverse(car, dt) {
    const rev = car.reverse;
    if (rev.stage === "lane") {
      if (!isLaneBlockedAt(car.path, car.s) && !standingDiscs.length) {
        car.reverse = null;
        car.speed = 0;
        return;
      }
      const rem = car.path.open ? car.s - rev.targetS : behindOf(car.path, car.s, rev.targetS);
      if (rem <= 0.06) {
        car.s = rev.targetS;
        if (rev.kind === "slot") {
          setTurn(car, rev.link, false, true);
          car.reverse = null;
          car.speed = 0;
          car.waited = 0;
          return;
        }
        const e = rev.entry;
        if (!rev.go) {
          if (!canBackIntoEntry(car, e)) {
            car.speed = 0;
            car.braking = true;
            rev.wait += dt;
            return;
          }
          rev.go = true;
          rev.targetS = rev.endS;
          if (car.s - rev.targetS > 0.06) { return; }
        } else if (!canBackIntoEntry(car, e)) {
          car.speed = 0;
          car.braking = true;
          rev.wait += dt;
          return;
        }
        let bestK = e.way.length - 1, bestD = Infinity;
        for (let k = 0; k < e.way.length; k++) {
          const d = gap(car, e.way[k]);
          if (d < bestD) { bestD = d; bestK = k; }
        }
        if (bestD > 0.45) { car.reverse = null; car.speed = 0; return; }
        const holdS = e.from.open ? Math.max(0, e.begin - 2.5) : wrap(e.begin - 2.5, e.from.length);
        car.path.cars.splice(car.path.cars.indexOf(car), 1);
        file(car, e.from, holdS);
        car.path = e.from;
        car.s = holdS;
        order();
        rev.stage = "arc";
        rev.m = bestK * STEP;
        if (!crossers.includes(car)) { crossers.push(car); }
        return;
      }
      const step = Math.min(rem, REVERSES * dt);
      const nextS = car.path.open ? Math.max(0, car.s - step) : wrap(car.s - step, car.path.length);
      const p = car.path.at(nextS, poseA);
      const tailS = car.path.open ? Math.max(0, nextS - 2.6) : wrap(nextS - 2.6, car.path.length);
      const tail = car.path.at(tailS, poseB);
      if (!car.path.away?.(tailS) && !clear(tail.x, tail.z, 1.0, true)) {
        car.speed = 0;
        return;
      }
      for (let i = 0; i < car.path.cars.length; i++) {
        const o = car.path.cars[i];
        if (o !== car && behindOf(car.path, car.s, o.s) < 2 * LONG + 0.8 + step) { car.speed = 0; return; }
      }
      for (let j = 0; j < bodies.length; j++) {
        const b = bodies[j];
        if (b.car === car) { continue; }
        if (reach(b.x, b.z, p) - b.r <= Math.min(0.04, reach(b.x, b.z, car) - b.r - 1e-6)) { car.speed = 0; return; }
      }
      car.s = nextS;
      car.x = p.x; car.z = p.z; car.yaw = p.yaw;
      if (p.hasY) { car.y = car.yBase = p.y; car.pitch = p.pitch || 0; }
      else if (ground) { car.y = car.yBase = level(car.path, nextS, p); }
      car.speed = -REVERSES;
      car.away = Boolean(beyond(car, true));
      return;
    }
    const e = rev.entry, step = Math.min(rev.m, REVERSES * dt), nextM = rev.m - step;
    const p = poseOn(e, nextM, poseA);
    for (let j = 0; j < bodies.length; j++) {
      const b = bodies[j];
      if (b.car === car) { continue; }
      if (reach(b.x, b.z, p) - b.r <= Math.min(0.04, reach(b.x, b.z, car) - b.r - 1e-6)) {
        car.speed = 0;
        car.braking = true;
        return;
      }
    }
    for (let i = 0; i < cars.length; i++) {
      const o = cars[i];
      if (o === car || gap(o, p) > 7) { continue; }
      for (const d of discs(o, 0)) {
        if (reach(d.x, d.z, p) - d.r <= Math.min(SPARE, reach(d.x, d.z, car) - d.r - 1e-6)) {
          car.speed = 0;
          car.braking = true;
          return;
        }
      }
    }
    rev.m = nextM;
    car.x = p.x; car.z = p.z; car.yaw = p.yaw;
    if (ground) { car.y = car.yBase = level(car.path, car.s, p); }
    if (nextM <= 1e-4) {
      car.s = e.begin;
      car.path.cars.splice(car.path.cars.indexOf(car), 1);
      file(car, car.path, car.s);
      order();
      car.reverse = null;
      car.turn = null;
      car.slot = -1;
      car.waited = 0;
      car.speed = 0;
      car.braking = false;
    } else {
      car.speed = -REVERSES;
    }
    car.away = Boolean(beyond(car, true));
  }

  // One that has stood for long looks for a way round, and backs out where there is no room.
  function pass(car) {
    const { path, s } = car, before = queue(car);
    if (!before) { return; }
    const [near, end] = before;
    const go = link => !blockedEntry(link) && open(car, link) && (take(car, link, 0), true);
    if ([9, 13].some(d => net.side(path, s, d).some(go))) { return; }
    if (path.open && path.length - s < 22) {
      const early = net.exits(path).find(l => l.begin <= s + 1.2 && !blockedEntry(l) && open(car, l));
      if (early) { take(car, early, Math.max(0, s - early.begin)); return; }
    }
    if (car.waited < 2 * LONGER) { return; }
    if (end < 36 && [8, 11, 14].some(d => net.over(path, s, d, Math.max(0, end + LONG + 1 - d)).some(go))) { return; }
    if (car.waited >= 2.2 * LONGER && isLaneBlockedAt(path, s)) {
      startReverse(car);
      return;
    }
    if (near < ROUND - 0.6) { car.back = ROUND - near; }
  }
  function backUp(car, dt) {
    const step = Math.min(car.back, BACKS * dt);
    if (car.path.open && car.s - step < 0.5) { car.back = car.speed = 0; return; }
    const p = along(car, car.s - step);
    const tail = along(car, car.s - step - 3.1);
    // Not into the way of one that already goes round it.
    const ways = crossers.filter(o => o !== car && o.link && gap(o, car) < 24)
      .flatMap(o => o.link.way.slice(Math.max(0, Math.floor((o.link.long - o.until + o.s) / STEP))));
    const outline = discs({ ...car, ...p }, -0.19);
    const free = !beyond(car) && clear(tail.x, tail.z, 1.03, true) &&
      ways.every(q => outline.every(d => reach(d.x, d.z, q) - d.r > SPARE)) &&
      car.path.cars.every(o => o === car || behindOf(car.path, car.s, o.s) > 2 * LONG + 1 + step) &&
      [...bodies, ...cars.filter(o => o !== car && gap(o, car) < 8).flatMap(o => discs(o, -0.19))].every(b => b.car === car ||
        reach(b.x, b.z, p) - b.r > Math.min(SPARE, reach(b.x, b.z, car) - b.r - 1e-6));
    if (ground) { p.y = ground(p.x, p.z); }
    if (!free || (!net && strikes?.(car, p.x, p.z, p.yaw, p.y))) { car.back = car.speed = 0; return; }
    car.back -= step;
    car.s -= step;
    Object.assign(car, p);
    car.speed = car.back > 1e-6 ? -BACKS : 0;
    car.back = Math.max(0, car.back > 1e-6 ? car.back : 0);
  }
  function updateGates() {
    for (let gi = 0; gi < hillGates.length; gi++) {
      const g = hillGates[gi];
      let inUp = false, inDn = false, dUp = Infinity, dDn = Infinity, waitUp = false, waitDn = false;
      for (let i = 0; i < g.up.cars.length; i++) {
        const c = g.up.cars[i];
        if (c.s > g.up0 + 0.3 && c.s < g.up1) { inUp = true; }
        else if (c.s <= g.up0 + 0.3 && g.up0 - c.s < 42) {
          const d = Math.max(0, g.up0 - c.s);
          if (d < dUp) { dUp = d; waitUp = d < 4.5 && c.speed < 1.2; }
        }
      }
      for (let i = 0; i < g.dn.cars.length; i++) {
        const c = g.dn.cars[i];
        if (c.s > g.dn0 + 0.3 && c.s < g.dn1) { inDn = true; }
        else if (c.s <= g.dn0 + 0.3 && g.dn0 - c.s < 42) {
          const d = Math.max(0, g.dn0 - c.s);
          if (d < dDn) { dDn = d; waitDn = d < 4.5 && c.speed < 1.2; }
        }
      }
      if (inUp && !inDn) {
        g.last = 1;
        g.go = waitDn || dDn + 1 < dUp ? 0 : 1;
      } else if (inDn && !inUp) {
        g.last = -1;
        g.go = waitUp || dUp + 1 < dDn ? 0 : -1;
      } else if (inUp && inDn) {
        g.go = 0;
      } else if (dUp === Infinity && dDn === Infinity) {
        g.go = 0;
        g.last = 0;
      } else if ((waitUp && waitDn) || (dUp < 3.5 && dDn < 3.5)) {
        g.go = g.last === 1 ? -1 : 1;
      } else {
        g.go = dUp <= dDn ? 1 : -1;
      }
    }
  }
  function hillBendSpeed(car) {
    const { path, s, yaw } = car;
    const y0 = along(car, s + 4, path, poseA).yaw;
    let bend = Math.acos(Math.min(1, Math.cos(y0 - yaw)));
    if (path.hill && !car.link) {
      const y1 = path.at(Math.min(path.length, s + 10), poseA).yaw;
      const y2 = path.at(Math.min(path.length, s + 16), poseB).yaw;
      const b1 = Math.acos(Math.min(1, Math.cos(y1 - y0))) * (4 / 6);
      const b2 = Math.acos(Math.min(1, Math.cos(y2 - y1))) * (4 / 6);
      bend = Math.max(bend, 0.85 * b1, 0.7 * b2);
      return bend > 0.08 ? Math.max(2.8, Math.sqrt(9.6 / bend)) : Infinity;
    }
    return bend > 0.14 ? Math.max(2.6, Math.sqrt(10 / bend)) : Infinity;
  }
  function nearDisplaced(car) {
    for (let i = 0; i < displacedList.length; i++) {
      const o = displacedList[i];
      if ((o.x - car.x) ** 2 + (o.z - car.z) ** 2 < 48 * 48) { return true; }
    }
    return false;
  }
  function traffic(dt, player, driving, showPeople, rejoin, driven = null) {
    if (displacedList.some(o => o.returning)) {
      for (const o of cars) {
        const from = o.beforeMerge ??= {};
        from.x = o.x; from.z = o.z; from.yaw = o.yaw; from.w = o.w; from.d = o.d;
      }
    }
    clock += dt;
    if (askers.size) {
      for (const [who, o] of askers) { if (clock - o.asked > 1) { askers.delete(who); } }
    }
    updateBlocked(dt, driving, driven);
    crossers.length = 0;
    if (net) {
      for (let i = 0; i < cars.length; i++) {
        const rev = cars[i].reverse;
        if (cars[i].link || (rev?.kind === "entry" && (rev.stage === "arc" || rev.go || rev.wait > LONGER / 2))) {
          crossers.push(cars[i]);
        }
      }
    }
    if (hillGates.length) { updateGates(); }
    for (let ci = 0; ci < cars.length; ci++) {
      const car = cars[ci];
      if (car.motion || car.returning) { car.link = car.turn = car.reverse = null; car.back = 0; car.braking = false; }
      if (car.motion) { continue; }
      // Its driver is being spoken to (real-handover.js).
      if (car.hailed) { car.speed = 0; car.held = true; car.braking = true; continue; }
      if (car.returning) {
        const previous = car.path;
        rejoin(car, dt);
        if (!car.returning) { refile(car, previous); }
        continue;
      }
      if (car.reverse) { stepReverse(car, dt); continue; }
      if (car.back) { backUp(car, dt); continue; }

      const isHill = Boolean(car.path.hill);
      const wantCruise = isHill ? (car.hillCruise || car.cruise) : car.cruise;
      // A returning car occupies its actual footprint, not its old place in line.
      let leader = cars[car.next];
      while (leader?.returning || leader?.motion) { leader = cars[leader.next]; }

      // Fast path for hill cars far from the user, junctions, narrow gates and parked cars.
      if (isHill && !car.link && !car.turn && !car.path.hold && !car.path.gates && !car.path.blocked &&
          car.s > 28 && car.path.length - car.s > 44 &&
          (car.x - player.x) ** 2 + (car.z - player.z) ** 2 > 115 * 115 &&
          !nearDisplaced(car)) {
        const headway = !leader || leader === car ? Infinity : aheadOf(car.path, car.s, leader.s);
        const pace = leader ? Math.max(0, leader.speed) : 0;
        const slow = headway < 6.5 + car.speed * 0.5;
        let speed = Math.max(0, Math.min(wantCruise, car.speed + dt * (slow ? -11 : 2.4)));
        let top = hillBendSpeed(car);
        const pitch = car.pitch || 0;
        if (pitch < -0.035) {
          top = Math.min(top, wantCruise * (1 - Math.min(0.2, (-pitch - 0.025) * 1.2)));
        }
        if (headway < Infinity) {
          top = Math.min(top, Math.sqrt(6 * Math.max(0, headway - 6) + pace * pace));
        }
        const wasSpeed = car.speed;
        speed = Math.min(speed, Math.max(top, wasSpeed - 11 * dt));
        car.braking = (pitch < -0.035 && speed > 0.4) || (speed > 0.4 && wasSpeed - speed > 0.45 * dt);
        car.held = slow || top < wantCruise;
        car.speed = speed;
        car.waited = speed < STILL ? car.waited + dt : speed > 2.5 ? 0 : car.waited;
        if (!speed) { continue; }
        const s = car.s + dt * speed;
        const p = car.path.at(s, poseA);
        car.s = s;
        car.x = p.x; car.z = p.z; car.yaw = p.yaw;
        if (p.hasY) { car.y = car.yBase = p.y; car.pitch = p.pitch || 0; }
        else if (ground) { car.y = car.yBase = ground(p.x, p.z); }
        car.away = false;
        continue;
      }

      const out = beyond(car), free = net && car.kind !== "bike";
      if (free && !car.link && car.path.open && (!car.turn || car.path.length - car.s < 36)) {
        if (!car.turn) { ensureExit(car); }
        else if (car.turn.must && (car.turn.wait > LONGER || blockedEntry(car.turn.link))) {
          const list = net.exits(car.path);
          if (list.length > 1) {
            let alt = null;
            for (let i = 0; i < list.length; i++) {
              const l = list[i];
              if (l !== car.turn.link && !blockedEntry(l) && l.begin >= car.s - 1.5 && open(car, l)) { alt = l; break; }
            }
            if (!alt) {
              for (let i = 0; i < list.length; i++) {
                const l = list[i];
                if (l !== car.turn.link && l.begin >= car.s - 1.5 && open(car, l)) { alt = l; break; }
              }
            }
            if (alt) { setTurn(car, alt, true, true); }
          }
        }
      }
      if (free && !car.link && !car.turn && car.speed > 1) { choose(car); }
      const close = showPeople && !car.link && car !== player.riding && gap(car, player) < 90;
      const bike = car.kind === "bike";
      const ahead = along(car, car.s + 3.1 + car.speed * 0.38, car.path, poseA);
      let headway = !leader || leader === car ? (car.path.open ? Infinity : car.path.length)
        : aheadOf(car.path, car.s, leader.s);
      let pace = leader ? Math.max(0, leader.speed) : 0;
      // One that is going round it comes back into the lane there: it stays where it is until then.
      if (leader && !car.link && leader.link?.from === car.path && leader.link.lane === car.path &&
          (car.path.open ? leader.s < car.s && leader.until > car.s : headway > car.path.length / 2)) {
        headway = aheadOf(car.path, car.s, leader.until);
        pace = 0;
      }
      // The lanes of a network were drawn round what stands there.
      const slow = (!net && !clear(ahead.x, ahead.z, bike ? 0.5 : 1.03, true)) ||
        (close && gap(ahead, player) < (driving ? 4.1 : 2.25)) ||
        headway < 6.5 + car.speed * 0.5;
      let speed = Math.max(0, Math.min(wantCruise, car.speed + dt * (slow ? -11 : 2.4)));
      const most = car.speed * car.speed / 10 + 2 * dt * car.speed + 1;
      let top = Infinity;
      if (survey) {
        top = hillBendSpeed(car);
        if (isHill && (car.pitch || 0) < -0.035) {
          top = Math.min(top, wantCruise * (1 - Math.min(0.2, (-(car.pitch || 0) - 0.025) * 1.2)));
        }
        const behind = net && leader && leader.waited > LONGER && headway > BEHIND - 1 ? BEHIND : 6;
        if (headway < Infinity) { top = Math.min(top, Math.sqrt(6 * Math.max(0, headway - behind) + pace * pace)); }
      }
      let gateStop = Infinity;
      if (car.path.gates && !car.link) {
        for (let gi = 0; gi < car.path.gates.length; gi++) {
          const g = car.path.gates[gi], dir = car.path === g.up ? 1 : -1;
          const stopS = dir > 0 ? g.up0 : g.dn0;
          if (car.s <= stopS + 0.3 && g.go !== dir) {
            const d = Math.max(0, stopS - car.s);
            if (d < gateStop) { gateStop = d; }
          }
        }
        if (gateStop < 45) { top = Math.min(top, Math.sqrt(5 * gateStop)); }
      }
      const yieldLine = crossers.length ? giveWay(car) : Infinity;
      top = Math.min(top, Math.sqrt(5 * yieldLine));
      // One is about to back into its place: it stops beyond, those behind leave it the room.
      const { hold } = car.path, parks = hold?.car === car;
      let last = Infinity;
      if (hold) {
        last = aheadOf(car.path, car.s, parks ? hold.at : hold.from);
        if (!car.path.open && last > car.path.length - 0.5) { last = 0; }
        if (!Number.isFinite(last) && parks) { last = 0; }
        if (parks || last < 0.5 || (last < 40 && car.speed * car.speed <= 10 * last)) {
          top = Math.min(top, Math.sqrt(5 * last));
        }
      }
      const left = room(car, most + (net ? ROUND : 0), SPARE, true);
      // From a car that stands on its lane it keeps the room to go round it.
      const keep = net && blocker?.car && !car.link && !blocker.vx && !blocker.vz && left > ROUND - 1.2 ? ROUND : AHEAD - SPARE;
      if (left < most + keep) { top = Math.min(top, Math.sqrt(10 * Math.max(0, left - keep))); }
      // Whoever has waited long enough is let across.
      let yields = NOBODY;
      if (askers.size) {
        // The list of the step before is still asked below, so the two take turns.
        const list = car.yieldLists[car.yields === car.yieldLists[0] ? 1 : 0];
        list.length = 0;
        for (const o of askers.values()) {
          for (const c of o.claims) {
            if (c.path !== car.path) { continue; }
            let d = aheadOf(car.path, car.s, c.s);
            if (!car.path.open && d > car.path.length - 0.5) { d = 0; }
            // A car that is over the place long before they come goes on, and so does one that cannot
            // stop smoothly any more. Whoever it has begun to brake for may rely on it.
            if (d > 25 || (car.speed * car.speed > 6 * d && !car.yields.includes(o)) ||
                passes(car, d + c.long, c.at - clock)) { continue; }
            top = Math.min(top, Math.sqrt(5 * d));
            list.push(o);
          }
        }
        if (list.length) { yields = list; }
      }
      car.yields = yields;
      // A turn waits at its line until the way is free, but not for ever.
      const { turn } = car;
      let line = Infinity;
      if (turn) {
        line = car.path.open ? Math.max(0, turn.link.begin - car.s) : wrap(turn.link.begin - car.s, car.path.length);
        if (!turn.must && (line > 40 || car.path.hold || turn.wait > LONGER || blockedEntry(turn.link))) {
          car.turn = null; line = Infinity;
        } else if (turn.must || car.speed * car.speed > 5 * line - 8) {
          if (clock > turn.look) { turn.look = clock + 0.2; turn.go = open(car, turn.link); }
          if (!turn.go) { top = Math.min(top, Math.sqrt(5 * line)); }
          if (speed < STILL) { turn.wait += dt; }
        }
      } else if (car.path.open) {
        line = Math.max(0, car.path.length - car.s);
        top = Math.min(top, Math.sqrt(5 * line));
      }
      const wasSpeed = car.speed;
      speed = Math.min(speed, Math.max(top, wasSpeed - 11 * dt));
      car.held = slow || top < wantCruise;
      let step = dt * speed;
      if (gateStop < step) { step = gateStop; speed = step / dt; }
      // Even a fraction of a step past the line puts it a lap away, so it
      // stops a hair short: the sum of the steps is rounded too. There it
      // stands for good, since others only go round what does not move at all.
      if (yieldLine < step + 1e-6) { step = yieldLine < 1e-5 ? 0 : yieldLine - 1e-6; speed = step / dt; }
      if (parks && last < step) { step = last; speed = step / dt; }
      const rest = room(car, step, 0.04, false);
      if (rest < step) { step = rest; speed = step / dt; }
      if (turn && line <= step + 0.02) {
        if (open(car, turn.link)) { take(car, turn.link, Math.max(0, step - line)); step = 0; }
        else { step = Math.min(step, line); speed = step / dt; turn.go = false; }
      } else if (!turn && car.path.open && line <= step) {
        step = line; speed = step / dt;
      }
      if (net && speed <= wasSpeed && speed < 0.08 && (slow || top < 0.08 || step < 1e-4)) { step = 0; speed = 0; }
      car.speed = speed;
      car.braking = isHill && ((car.pitch || 0) < -0.035 && speed > 0.4 || speed > 0.4 && wasSpeed - speed > 0.45 * dt);
      car.waited = speed < STILL ? car.waited + dt : speed > 2.5 ? 0 : car.waited;
      if (free && !car.link && gateStop > 6 && car.waited > LONGER / 2 && !yields.length && !car.path.hold &&
          (!out || isLaneBlockedAt(car.path, car.s)) && !(clock < car.look)) {
        car.look = clock + 0.7;
        pass(car);
      } else if (free && car.link && !car.link.round && car.link.from !== car.path && !car.link.from.hill &&
          car.waited >= 2.2 * LONGER && isLaneBlockedAt(car.path, Math.max(0, car.until)) && !(clock < car.look)) {
        car.look = clock + 0.7;
        const e = car.link, fromPath = car.path;
        const noOther = cars.every(o => o === car || o.reverse?.fromLane !== fromPath) &&
          fromPath.cars.every(o => o === car || !(fromPath.open ? o.s < car.s : behindOf(fromPath, car.s, o.s) < 30));
        if (noOther && !isLaneBlockedAt(e.from, e.begin) && !wayHitsStanding(e.way) && canBackIntoEntry(car, e)) {
          const m = Math.max(0, Math.min(e.long, e.long - car.until + car.s));
          const holdS = e.from.open ? Math.max(0, e.begin - 2.5) : wrap(e.begin - 2.5, e.from.length);
          fromPath.cars.splice(fromPath.cars.indexOf(car), 1);
          file(car, e.from, holdS);
          car.path = e.from;
          car.s = holdS;
          car.link = null;
          order();
          car.reverse = { stage: "arc", kind: "entry", entry: e, fromLane: fromPath, m, wait: 0 };
          if (!crossers.includes(car)) { crossers.push(car); }
        }
      }
      if (!speed) { continue; }
      const s = car.s + step;
      const p = along(car, s, car.path, poseA);
      const py = p.hasY ? p.y : (ground ? level(car.path, s, p) : undefined);
      if (displacedList.some(o => o !== car && o.returning && gap(p, o) < 6 && clearance(p, o, car, o.beforeMerge) < 0) ||
          (!net && strikes?.(car, p.x, p.z, p.yaw, py)) ||
          (close && gap(p, player) < (driving ? 4.6 : 2.95) && gap(p, player) < gap(car, player))) {
        car.speed = 0;
        car.held = true;
        continue;
      }
      car.s = s;
      car.x = p.x; car.z = p.z; car.yaw = p.yaw;
      if (py !== undefined) { car.y = car.yBase = py; }
      if (p.hasY) { car.pitch = p.pitch; }
      else if (isHill && ground) {
        const yF = ground(p.x + 1.35 * Math.cos(p.yaw), p.z - 1.35 * Math.sin(p.yaw));
        const yR = ground(p.x - 1.32 * Math.cos(p.yaw), p.z + 1.32 * Math.sin(p.yaw));
        if (Number.isFinite(yF) && Number.isFinite(yR)) { car.pitch = Math.atan2(yF - yR, 2.67); }
      } else {
        car.pitch = 0;
      }
      if (car.link && s >= car.until) { car.link = null; }
      car.away = Boolean(beyond(car, true));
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
        // Both ways of a narrow street are one lane.
        const from = q => lane.open ? spot.s - q.s : wrap(spot.s - q.s + lane.length / 2, lane.length) - lane.length / 2;
        let span = spans.find(q => q.lane === lane && Math.abs(from(q)) < FAR);
        if (!span) { spans.push(span = { lane, from: m, to: m, s: spot.s, low: 0, high: 0 }); }
        const d = from(span);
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
    const same = (a, b) => a.path === b.path && Math.abs(a.path.open ? a.s - b.s : wrap(a.s - b.s + a.path.length / 2, a.path.length) - a.path.length / 2) < FAR;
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
        const past = lane.open ? car.s - first : wrap(car.s - first, length), stands = car.speed < STILL && car.held;
        if (stands && past >= 0 && past < long + 1) {
          const m = across(at, on ? 0 : hold, end, car, r);
          if (m < Infinity) { return [on ? m : hold, "car", car]; }
        }
        if ((lane.open ? past < 0 : past >= long) || (past >= 0 && past < 0.5 && car.yields.includes(state))) {
          const dist = past >= 0 && past < 0.5 ? 0 : lane.open ? -past : length - past;
          if (dist < d) { d = dist; next = car; }
        } else if (past >= 0 && past < long) {
          if (on && !mine && !stands) { stopAt = Math.min(stopAt, Math.max(0, span.from - 0.1)); }
          else if (!on && !stands && (long - past) / Math.max(car.speed, 0.5) > t - 0.3) { bad = true; }
        }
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
      marks.push({ path: lane, s: lane.open ? Math.max(0, first) : wrap(first, length), long, at: clock + t, leans });
    }
    if (on) {
      state.claims.push(...marks.filter(o => claims.some(c => same(c, o))));
      return [stopAt, stopAt < Infinity ? "traffic" : null, null];
    }
    state.go = !bad;
    if (!bad) {
      // The cars that stand for this crossing stand until it is over.
      state.claims.push(...marks.filter(o => o.leans || claims.some(c => same(c, o))));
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
      lane.beside(x, z, spot, Math.max(4, r + 2.2));
      return spot.off < r;
    });
  }
  // The unparked ends of a kerb, or the two ends of a painted zebra crossing.
  function atKerb(x, z) {
    const checkPave = survey?.pavement && (!hasHill || !survey.inBox || survey.inBox(x, z));
    return (!checkPave || survey.pavement(x, z)) && !onRoad(x, z, BODY + KERB);
  }
  // Whether somebody can walk on from there, and does not stand between parked cars and the road.
  function roomy(x, z) {
    for (let i = 0; i < 8; i++) {
      const u = Math.sin(i * Math.PI / 4), v = Math.cos(i * Math.PI / 4);
      let d = 0.6;
      while (d < 5 && clear(x + d * u, z + d * v, BODY) && atKerb(x + d * u, z + d * v)) { d += 0.6; }
      if (d >= 5) { return true; }
    }
    return false;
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
  // Where somebody goes who cannot go on: where the way is open farthest, rather ahead than back, and
  // off the road by the shortest way. They turn there and stop only where there is hardly any room.
  function look(o, barred) {
    const street = survey?.pavement && !survey.pavement(o.x, o.z), lost = onRoad(o.x, o.z, BODY + KERB);
    const first = random() * 0.5;
    let yaw = o.yaw + Math.PI, most = 0, room = 0;
    for (let i = 0; i < 12; i++) {
      const a = o.yaw + first + i * Math.PI / 6, u = Math.sin(a), v = Math.cos(a);
      let far = 0, off = false;
      if (barred(o, { x: o.x + 0.1 * u, z: o.z + 0.1 * v })) { continue; }
      for (let d = 0.6; d < (lost ? 14 : 8) && !off; d += 0.6) {
        const x = o.x + d * u, z = o.z + d * v, road = onRoad(x, z, BODY + KERB);
        if (!clear(x, z, BODY) || (road && !lost) || (survey?.pavement && !street && !survey.pavement(x, z))) { break; }
        far = d;
        off = lost && !road;
      }
      const worth = off ? 50 - far : far * (lost ? 0.1 : 1.4 + Math.cos(a - o.yaw)) * (0.7 + 0.6 * random());
      if (worth > most) { most = worth; yaw = a; room = far; }
    }
    o.yaw = yaw;
    return room;
  }
  function stroll(dt, player, driving, people, talking) {
    const held = player.passage ? [player.passage, ...doors] : [...doors];
    // Whether something is in the way of a step to p. Whoever is too close to it already may step away.
    const barred = (o, p, crossing = false) => !clear(p.x, p.z, BODY, false, null, { from: o, y: p.y }) ||
      (!crossing && survey?.pavement && !survey.pavement(p.x, p.z) && survey.pavement(o.x, o.z)) ||
      (!crossing && onRoad(p.x, p.z, BODY + KERB) && !onRoad(o.x, o.z, BODY + KERB)) ||
      ((o.cross || displaced.size || crossers.length) && cars.some(car =>
        Math.abs(p.x - car.x) < 4 && Math.abs(p.z - car.z) < 4 &&
        reach(p.x, p.z, car) < Math.min(BODY + 0.1, reach(o.x, o.z, car)))) ||
      gap(p, player) < Math.min(gap(o, player), driving ? 2.9
        : player.r ? player.r + BODY : 0.92 + (player.reach || 0)) ||
      held.some(({ spot, sector, who }) => who !== o && (gap(p, spot) < Math.min(0.78, gap(o, spot)) ||
        sector.some(v => gap(p, v) < Math.min(BODY + 0.27, gap(o, v))))) ||
      people.some(v => gap(p, v) < 0.78 && gap(p, v) < gap(o, v)) || crowded(o, p);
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
      if (o.busy) { continue; } // at the door of a car (real-trips.js)
      o.wait -= dt;
      if (o.wait > 0) { continue; }
      o.turn -= dt;
      if (o.trail && gap(o, o.trail[0]) < (o.trip ? 0.05 : 0.3)) { // round a vehicle no corner is cut
        o.trail.shift();
        if (!o.trail.length) { o.trail = null; }
      }
      if (o.turn <= 0 && !o.cross && !o.trail) {
        o.turn = 3 + random() * 7;
        if (!o.way && random() < 0.45) {
          const way = ways.find(w => gap(w.a, o) < 8 && gap(w.b, o.origin) < 32);
          if (way) { o.path = null; o.roaming = true; o.way = way; o.aim = way.a; }
        }
        if (!o.path) {
          const d = gap(o.origin, o);
          if (d > 19) { o.yaw = Math.atan2(o.origin.x - o.x, o.origin.z - o.z); }
          if (survey?.pavement) { look(o, barred); } else { o.yaw += random() * 1.6 - 0.8; }
        }
        if (random() < 0.32) { o.wait = 0.8 + random() * 2; continue; }
      }
      const step = o.trip && o.trail ? Math.min(dt * o.speed, gap(o, o.trail[0])) : dt * o.speed;
      if (o.way) {
        if (gap(o, o.aim) < 0.3) {
          if (o.aim === o.way.a) { o.aim = o.way.b; }
          else if (atKerb(o.x, o.z)) { o.way = null; o.turn = 0; }
        }
        if (o.way) { o.yaw = Math.atan2(o.aim.x - o.x, o.aim.z - o.z); }
      }
      if (o.trail) { o.yaw = Math.atan2(o.trail[0].x - o.x, o.trail[0].z - o.z); }
      const s = o.s + step * o.sign;
      const p = o.path ? o.path.at(s) : { x: o.x + step * Math.sin(o.yaw), z: o.z + step * Math.cos(o.yaw) };
      const crossingNow = o.trail || (o.way && o.aim === o.way.b);
      const nearRoad = onRoad(p.x, p.z, BODY + KERB + 0.45);
      o.cross = nearRoad || Boolean(crossingNow);
      if (crossingNow) {
        const signal = crossing(o, [o, ...(o.trail || [o.aim])], { speed: o.speed });
        if (signal.metres < step && signal.why === "traffic") { continue; }
      }
      const outside = !o.way && !spots && !survey && !o.path && !o.roaming && p.z > quayZ + 7 &&
        (Math.abs(p.x) > parkX - 1 || p.z > parkZ - 1);
      if (ground) { p.y = ground(p.x, p.z); }
      if (outside || barred(o, p, crossingNow)) {
        if (o.trail) { // somebody passes: try again, then give the way up
          o.wait = 0.25;
          o.tries = (o.tries || 0) + 1;
          if (o.tries > 12) { o.trail = null; }
          continue;
        }
        if (crossingNow && !atKerb(o.x, o.z)) {
          o.way = { a: o.way.b, b: o.way.a };
          o.aim = o.way.b;
          o.wait = 0.3;
          continue;
        }
        o.sign *= -1;
        o.way = null;
        if (o.path) { o.yaw += Math.PI; }
        if (o.path || look(o, barred) < 1.5) { o.wait = 0.3 + random() * 0.7; }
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
  return { cars, walkers, visible, displaced, lanes, doors, release, enter, refile, along, crossing, onRoad, passer, join,
    step(dt, player, driving, people, talking, showPeople = true, rejoin) {
    if (dt > 0 && cars.length) {
      gather(player, driving, people, talking, showPeople);
      traffic(dt, player, driving, showPeople, rejoin, talking);
    }
    if (showPeople) { stroll(dt, player, driving, people, talking); }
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
// For the first `tight` metres it also takes half steps: out of a corner where whole ones do not fit.
// level(x, z): the height of the ground. A ledge bars only a strip at its foot, narrower than a step,
// so where the ground rises or falls the way is looked at closely.
export function directions(start, goal, clear, arrived, later = null, { tight = 0, level = null } = {}) {
  const queue = [], cost = new Map();
  function push(x, z, prev, g, back = false) {
    const i2 = Math.round(2 * (x - start.x)), j2 = Math.round(2 * (z - start.z));
    const key = i2 + j2 * 65536, whole = !((i2 | j2) & 1);
    if ((back && !whole) || (cost.get(key) ?? Infinity) <= g) { return; }
    const y = level ? level(x, z) : 0;
    if (prev && Math.abs(y - prev.y) > RISE && !even(prev, x, z)) { return; }
    cost.set(key, g);
    const item = { x, z, y, prev, key, whole, g, score: g + Math.hypot(goal.x - x, goal.z - z) * 1.12 };
    let i = queue.length;
    while (i && queue[(i - 1) >> 1].score > item.score) {
      queue[i] = queue[(i - 1) >> 1];
      i = (i - 1) >> 1;
    }
    queue[i] = item;
  }
  function even(a, x, z) {
    const n = Math.ceil(Math.hypot(x - a.x, z - a.z) / 0.18);
    for (let i = 1; i < n; i++) {
      if (!clear(a.x + (x - a.x) * i / n, a.z + (z - a.z) * i / n, 0.4)) { return false; }
    }
    return true;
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
      const near = p.g < tight;
      for (const [dx, dz] of moves) {
        const far = dx && dz ? Math.SQRT2 : 1, half = clear(p.x + dx / 2, p.z + dz / 2, 0.4);
        if (!half) { continue; }
        if (near || !p.whole) { push(p.x + dx / 2, p.z + dz / 2, p, p.g + far / 2, !near); }
        if (p.whole && clear(p.x + dx, p.z + dz, 0.4)) { push(p.x + dx, p.z + dz, p, p.g + far); }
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
