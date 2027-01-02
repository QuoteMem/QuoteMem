/* Those the user asked to come along in the real skin (real-meet.js accompany); plain data in
   metres on the ground, no three.js, so it is tested in Node.

   Each goes on the user's own legs (real-walk.js createFreeWalk), steered here: the first four beside
   the user and a little behind, the others as a loose crowd farther back on the user's way, everybody
   at the user's pace. Whose place is not free takes another; where it is narrow they fall back, down
   to one behind the other. They stay out of the picture between the user and the camera, make way for
   the user, wait at a kerb until the cars let them over and follow the user's own way round a corner.
   While the user stands they stand near by, turned to the user. While the user rides they wait where
   they are, clear of the vehicle.

   createParty() → party: {has(body), crowd(body): not one of the first four, take(body), drop(body), put(body, {x, z, yaw}), lead(dt, scene),
     step(body, dt, scene)}. In a frame lead first, once: it follows the user and gives out the places.
     lead's scene: {host (the user's body: home, drift, push (yaw: where it does not get on), eye, wide,
     rides, sweep: {x, z, w}, the ground
     a vehicle takes as it sets off, as far as there and w to each side), walls (createWalls), road
     (real-life.js), others: [{x, z, vx, vz}], whoever does not come along}. step's: the same, with
     everybody else in others, talking and reduced. A step moves body.walk and says how
     it goes in body.drift. body.walk.lost: it finds no way, so it may come from elsewhere. */

import { angleTo, createFreeWalk, route, turn } from "./real-walk.js";

const TAU = Math.PI * 2;
// [beside the user, behind the user] (m), the best first
const PLACES = [[1.08, 0.35], [0.88, 0.75], [0.62, 1.2], [0.32, 1.5], [0, 1.7]];
const FIRST = 4;         // so many go there, the others farther back
const BETWEEN = 0.9;     // m between the places of two
const SWAP = 0.7;        // m of way it has to spare before two change places
const FAR = 3;           // m: near enough to stand with the user
const NEAR = 0.95;       // m: nearer to a user who stands is too near
const KEEP = 0.62;       // m: and it never goes nearer than this to anybody
const OTHERS = 0.56;     // m from the middle of anybody else
const TOP = 7.2;         // m/s: to catch up with one who runs
const UP = 5; const DOWN = 7; // m/s²
const LEAN = 16;         // m/s² to the side
const VIEW = 0.7;        // m beside the line from the camera to the user
const LOST_S = 3;        // s without a way
const COMES = 9;         // m: from farther off it comes to meet the user, and at a run
const GONE = 24;         // m: too far to run after
const MARK = 0.4;        // m between two marks of the user's way
const MARKS = 150;
const FAN = Math.PI / 14;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const dist = (a, b) => Math.sqrt((a.x - b.x) ** 2 + (a.z - b.z) ** 2);
const bearing = (a, b) => Math.atan2(b.x - a.x, b.z - a.z);
const on = (p, yaw, m) => ({ x: p.x + Math.sin(yaw) * m, z: p.z + Math.cos(yaw) * m });

/* Where they go: {key, first: for the first four (null: for anybody), side, back, cost}. */
function places(n) {
  const list = [];
  const add = (first, side, back, cost) => {
    for (const x of side ? [side, -side] : [0]) {
      list.push({ key: `${first}${x}:${back}`, first, side: x, back, cost, free: 0, held: 0 });
    }
  };
  PLACES.forEach(([side, back], i) => add(true, side, back, i * 0.5));
  if (n > 1) { add(true, 1.2, 1.75, 0.9); }
  for (let k = 0; k < n - 1; k++) { // where it is narrow: in pairs, or one behind the other
    if (k < n / 2) { add(null, 0.6, 2.5 + 1.3 * k, 2.6 + 0.3 * k); }
    add(null, 0, 3 + 1.3 * k, 3.4 + 0.3 * k);
  }
  for (let k = 0; k * 2.5 < n - FIRST + 5 && n > FIRST; k++) { // a loose crowd in twos and threes
    const back = 3 + 1.3 * k;
    if (k % 2) { add(false, back > 5.5 ? 0.15 : 0.95, back + 0.3, 1.2 + 0.35 * k); add(false, 2.5, back, 1.2 + 0.35 * k); }
    else { add(false, 1.45, back, 1 + 0.35 * k); }
  }
  return list;
}

export function createParty() {
  const list = []; // in the order they were asked
  // how the user goes; marks: the way it came, `past` of them already forgotten
  const way = { vx: 0, vz: 0, pace: 0, heading: null, still: 1, marks: [], past: 0, laid: [], next: 0, look: 0, clock: 0, slots: [], n: 0 };
  const find = (body) => list.find((e) => e.body === body);
  function forget() { way.past += way.marks.length; way.marks.length = 0; }
  function follow(dt, { host, road }) {
    way.clock += dt;
    const user = host.home; const { marks } = way; const k = 1 - Math.exp(-dt / 0.1);
    way.vx += ((host.drift?.x ?? 0) - way.vx) * k; way.vz += ((host.drift?.z ?? 0) - way.vz) * k;
    way.pace = host.rides ? 0 : Math.hypot(way.vx, way.vz);
    way.still = way.pace < 0.3 ? way.still + dt : 0;
    if (way.pace > (way.heading === null ? 0.3 : 0.5)) {
      const to = Math.atan2(way.vx, way.vz);
      way.heading = way.heading === null ? to : way.heading + angleTo(way.heading, to) * (1 - Math.exp(-dt / 0.16));
    }
    if (host.rides) { forget(); return; }
    const last = marks[marks.length - 1];
    if (last && dist(last, user) <= MARK) { return; }
    if (last && dist(last, user) > 3) { forget(); } // set down elsewhere
    const mark = { x: user.x, z: user.z };
    const floor = road?.tier?.(user.x, user.z);
    if (floor) { mark.shoe = floor.shoe; mark.narrow = floor.narrow; }
    marks.push(mark);
    if (marks.length > MARKS) { marks.shift(); way.past += 1; }
  }
  // The point so many metres behind the user, on the way it came: from points MARK apart, laid once a frame.
  function trail(user, metres) {
    const { laid } = way; const t = metres / MARK; const n = Math.floor(t);
    while (laid.length < n + 2) {
      let at = laid[laid.length - 1] ?? user; let left = laid.length ? MARK : 0;
      while (left > 0 && way.next >= 0) {
        const q = way.marks[way.next]; const d = dist(at, q);
        if (d >= left) { break; }
        left -= d; at = q; way.next -= 1;
      }
      const q = way.marks[way.next];
      laid.push(q && left > 0 ? on(at, bearing(at, q), left) : on(at, way.heading ?? 0, -left));
    }
    const a = laid[n]; const b = laid[n + 1];
    return { x: a.x + (b.x - a.x) * (t - n), z: a.z + (b.z - a.z) * (t - n) };
  }
  // A place now, or as the user will have it so many metres on: {x, z, yaw: which way it goes there}
  way.place = (user, { side, back }, ahead = 0) => {
    const more = 0.55 * clamp((way.pace - 3) / 3.5, 0, 1); // at a run it is farther back
    const m = back + more * Math.max(1, back / 2) - ahead;
    let yaw = way.heading ?? 0; let p;
    if (back < 2 || m < 1) { p = on(user, yaw, -m); } else {
      const a = trail(user, m + 0.9); const b = trail(user, m - 0.9);
      p = trail(user, m); if (dist(a, b) > 0.3) { yaw = bearing(a, b); }
    }
    return Object.assign(on(p, yaw + Math.PI / 2, side), { yaw });
  };
  // Which places are free now and a moment on, and who goes to which.
  function giveOut(scene) {
    const { host, walls, road, others } = scene; const user = host.home;
    const going = list.filter((e) => e.body.out);
    if (way.n !== going.length) {
      const old = new Map(way.slots.map((o) => [o.key, o]));
      way.n = going.length; way.slots = places(way.n).map((o) => old.get(o.key) ?? o);
      for (const e of going) { if (!way.slots.includes(e.slot)) { e.slot = null; } }
    }
    const onRoad = (p, r) => Boolean(road?.onRoad(p.x, p.z, r));
    const road2 = onRoad(user, 0.3); const holders = new Set(going.map((e) => e.slot));
    for (const o of way.slots) {
      let shut = 0;
      for (let m = 0; m <= 0.6 + way.pace * 1.1 && shut < 3; m += o.back < 2 ? 0.5 : 0.8) { // as far on as the user soon comes
        const q = way.place(user, o, m);
        if ((walls && !walls.open(q.x, q.z, 0.34)) || (!road2 && onRoad(q, 0.35))) { shut += 1; }
      }
      const p = o.at = way.place(user, o); const held = holders.has(o);
      // One post is walked round, a wall not. A gap between two is not yet room beside the user.
      const ok = shut < 3 && (shut ? held : !walls || walls.lane(o.back < 2 ? user : trail(user, o.back), p))
        && others.every((q) => dist(q, p) > 0.7) && (o.back < 2 || dist(p, user) > 1.2);
      o.free = ok ? Math.max(0, o.free) + 0.1 : held ? Math.min(0, o.free) - 0.1 : 0;
      const before = inView(p, host); o.view = before && 1.5 + 4 * before;
    }
    const cost = (e, o) => {
      const now = e.slot === o;
      if (o.first !== null && o.first !== e.rank < FIRST) { return Infinity; }
      if (now ? o.free < -0.15 : o.free <= 0 || (e.slot && o.free < 0.55)) { return Infinity; }
      return o.cost + o.view + 0.45 * Math.min(dist(o.at, e.free), 12);
    };
    const apart = (o, but = null) => going.every((e) => e === but || !e.slot || e.slot === o || dist(e.slot.at, o.at) > BETWEEN);
    going.forEach((e, i) => { e.rank = i; });
    going.forEach((e) => { // whose place is no longer free gives it up, and of two too near each other the later one
      if (e.slot && (cost(e, e.slot) === Infinity || going.some((q) => q.rank < e.rank && q.slot && dist(q.slot.at, e.slot.at) < 0.6))) {
        e.slot = null;
      }
    });
    for (const e of going) { // a better one, or any
      let best = null; let least = e.slot ? cost(e, e.slot) - 0.35 : Infinity;
      for (const o of way.slots) {
        if (o === e.slot || o.cost >= least || going.some((q) => q.slot === o)) { continue; }
        const c = cost(e, o);
        if (c < least && apart(o, e)) { best = o; least = c; }
      }
      if (best) { e.slot = best; }
    }
    going.forEach((a, i) => { // two who would cross change places
      for (const b of going.slice(i + 1)) {
        if (!a.slot || !b.slot || a.rank < FIRST !== b.rank < FIRST && (a.slot.first !== null || b.slot.first !== null)) { continue; }
        const way1 = dist(a.free, a.slot.at) + dist(b.free, b.slot.at);
        if (dist(a.free, b.slot.at) + dist(b.free, a.slot.at) < way1 - SWAP) { [a.slot, b.slot] = [b.slot, a.slot]; }
      }
    });
    for (const e of going) { if (!e.slot && !e.goes) { e.goes = { side: 0, back: 1.7 + 1.2 * e.rank }; } }
    for (const e of going) { if (e.slot) { e.goes = e.slot; } }
  }
  return {
    crowd: (body) => find(body)?.rank >= FIRST,
    has: (body) => Boolean(find(body)),
    take(body) { list.push(createEscort(way, body, list)); },
    drop(body) { const i = list.findIndex((e) => e.body === body); if (i >= 0) { list[i].end(); list.splice(i, 1); } },
    put(body, at) { find(body).put(at); },
    reset() { while (list.length) { list.pop().end(); } forget(); Object.assign(way, { vx: 0, vz: 0, pace: 0, heading: null, still: 1 }); },
    lead(dt, scene) {
      follow(dt, scene);
      way.laid.length = 0; way.next = way.marks.length - 1;
      way.look -= dt;
      if (way.look > 0 || !list.length) { return; }
      way.look = 0.1;
      if (scene.host.rides || way.still > 0.12 || way.heading === null) {
        for (const e of list) { e.slot = e.goes = null; }
        for (const o of way.slots) { o.free = Math.max(0, o.free); }
        list.filter((e) => e.body.out).forEach((e, i) => { e.rank = i; });
      } else { giveOut(scene); }
    },
    step(body, dt, scene) { find(body).step(dt, scene); },
  };
}

// The picture of the user stays open: 0, or how deep (m) a place is before it.
function inView(p, { eye, home }, open = VIEW) {
  if (!eye) { return 0; }
  const ex = eye.x - home.x; const ez = eye.z - home.z; const far = Math.hypot(ex, ez);
  if (far < 0.8) { return 0; }
  const along = ((p.x - home.x) * ex + (p.z - home.z) * ez) / far;
  if (along < 0 || along > far + 0.6) { return 0; }
  return Math.max(0, open - Math.abs((p.x - home.x) * ez - (p.z - home.z) * ex) / far);
}

function createEscort(lead, me, all) {
  let free = null; let s = null;
  const self = { body: me, rank: all.length, slot: null, goes: null, step, put, end, get free() { return free; }, get spot() { return s.spot; } };
  function fresh() {
    s = { spin: 0, look: 0.02 * (all.length % 5), spot: null, path: null, bad: 0,
      rested: 0, via: null, search: null, mark: -1, lost: 0, hand: 0, jam: 0, around: null, passes: 0, leads: 0 };
  }
  function begin() {
    const w = me.walk;
    free = createFreeWalk(w.x, w.z, w.yaw);
    free.legs = w.legs; free.v = w.v; free.travel = w.yaw;
    fresh();
  }
  function tell(scene) { // what the others and the figure read
    const w = me.walk;
    Object.assign(w, { x: free.x, z: free.z, yaw: free.yaw, v: free.v, spin: free.spin,
      walking: free.v > 0, moving: free.moving, held: false, lost: s.lost > LOST_S && !scene.reduced });
    const way = free.travel ?? free.yaw;
    me.drift = free.v > 0.1 ? { x: Math.sin(way) * free.v, z: Math.cos(way) * free.v } : null;
    me.yaw = free.yaw;
    me.place = { x: free.x, z: free.z, yaw: free.yaw };
  }
  // On overlapping paths the latest point close in plan can be on another
  // flight. Follow the line of footprints in order, one place apart.
  function single(dt, scene) {
    const { road } = scene, { marks } = lead;
    const at = road.tier(free.x, free.z, me.walk.shoe);
    if (!at) { me.walk.shoe = undefined; return false; }
    me.walk.shoe = at.shoe;
    let i = marks.length - 1, best = 5;
    for (let j = i; j >= 0 && j > marks.length - 48; j--) {
      const p = marks[j];
      const d = Math.hypot(p.x-free.x, p.z-free.z, (p.shoe ?? 0)-at.shoe);
      if (d < best) { i = j; best = d; }
    }
    if (best > 3 || (!at.narrow && !marks.slice(i).some(p => p.narrow))) return false;
    const last = marks.length - 1 - 2 * (1+self.rank);
    const goal = marks[Math.min(i+2, Math.max(i,last))];
    if (!goal || scene.talking || scene.host.rides) return false;
    const forward = i < last && dist(free,goal) > .08 ? 1 : 0;
    const view = (forward ? bearing(free,goal) : free.yaw) - Math.PI;
    const pace = Math.min(5.1, (last-i)*.92);
    free.step(dt, me.gait, { forward, across:0, view, pace },
      (x,z) => road.open(x,z,.28,at.shoe));
    me.walk.shoe = road.tier(free.x, free.z, at.shoe)?.shoe;
    s.lost = 0;
    tell(scene);
    return true;
  }
  function step(dt, scene) {
    if (scene.road?.tier && single(dt, scene)) return;
    const { host, walls, road, others, talking, reduced } = scene;
    const user = host.home; const { gait } = me;
    const open = (x, z, r) => !walls || walls.open(x, z, r);
    const lane = (a, b) => !walls || walls.lane(a, b);
    const onRoad = (p, r = 0.6) => Boolean(road?.onRoad(p.x, p.z, r));
    const far = dist(free, user);
    const { rank } = self; const crowd = Math.max(0, rank - FIRST + 1);
    const { pace } = lead; const { vx, vz, heading } = lead;

    // Where a place to stand is: near the user, off the road, out of the picture's way.
    const least = host.wide >= 0.9 ? host.wide + 0.5 : NEAR;
    const cleared = (p) => !host.sweep || across(user, host.sweep, p) > host.sweep.w + 0.2;
    const about = crowd ? 2.3 + 0.2 * crowd : 1.3; // how far from the user it likes to stand
    const stands = (p, view = VIEW, gap = 0.85) => dist(p, user) >= least && cleared(p) && open(p.x, p.z, 0.36) && !onRoad(p, 0.8)
      && !road?.byVehicle?.(p.x, p.z) && !inView(p, host, view) && others.every((o) => dist(o, p) > gap)
      && (gap < 0.85 || all.every((e) => e === self || !e.spot || dist(e.spot, p) > gap));
    function restingPlace() {
      let best = null; let least2 = Infinity;
      for (const r of host.rides ? [least + 0.1, least + 1, least + 2.2, least + 4]
        : [1.25, 1.6, 2.1, 2.7, 3.4, 4.2, 5, 6, 7]) {
        if (crowd && r < about - 0.5) { continue; }
        for (let k = 0; k < 24; k++) {
          const p = on(user, (k / 24) * TAU, r);
          const cost = dist(p, free) + 0.8 * Math.abs(r - about) + (across(free, p, user) < 0.8 ? 2 : 0);
          if (cost >= least2 || !stands(p) || (r < 3 && !lane(user, p))) { continue; }
          best = p; least2 = cost;
        }
        if (best && r > about + 1.2) { break; }
      }
      s.path = null; s.bad = best ? 0 : -2;
      return best;
    }
    const reach = host.rides ? Infinity : Math.max(onRoad(user) ? 8 : 0, FAR + (crowd ? 0.8 + 0.4 * crowd : 0.3 * rank));
    if (reduced) { // nobody walks: it stands with the user again once the user has gone on
      if (!host.rides && (far > reach + 1 || (far > reach || !stands(free, VIEW, 0.5)) && !host.drift)) {
        const p = restingPlace();
        if (p) { free.put(p.x, p.z, bearing(p, user)); }
      }
      if (!host.rides && far > 0.3) { free.yaw = bearing(free, user); }
      free.v = 0; free.legs.rest(); tell(scene);
      return;
    }

    s.look -= dt;
    const looks = s.look <= 0; if (looks) { s.look = 0.1; }

    /* where to: a place beside a user who walks, or one to stand at */
    let aim = null; let follows = false;
    const stop = on(free, free.travel ?? free.yaw, (free.v * free.v) / (2 * DOWN));
    if (talking) { s.spot = null; s.bad = 0; } else if (host.rides || lead.still > 0.12 || heading === null || !self.goes) {
      const fine = dist(stop, user) < reach && stands(stop, 0.4, 0.7);
      if (s.spot && (looks && !stands(s.spot) || dist(s.spot, user) > Math.max(reach, 8) && !host.rides)) { s.spot = null; }
      if (s.spot) {
        if (dist(free, s.spot) < 0.12) { s.spot = null; s.bad = -1; }
      } else if (fine) { s.bad = Math.min(0, s.bad + dt); } else {
        // It moves at once when too near or on the road, and calmly when the camera has turned.
        const soon = dist(stop, user) < least || dist(stop, user) > reach || onRoad(stop, 0.8)
          || !cleared(stop) || free.v > 0.5;
        s.bad = soon ? Math.max(0, s.bad) + dt : s.bad + dt;
        if (looks && s.bad > (soon ? 0.05 : 0.8)) { s.spot = restingPlace(); }
      }
      aim = s.spot;
      if (!aim && !fine && !host.rides && far > reach) { aim = { x: user.x, z: user.z }; }
    } else {
      s.spot = null; s.bad = 0;
      aim = lead.place(user, self.goes); follows = true;
      if (self.goes.first === false) { // nobody in the crowd marches in step
        const t = lead.clock + rank * 2.1; const sway = 0.3 * Math.sin(t * 0.45);
        aim = Object.assign(on(on(aim, aim.yaw, 0.4 * Math.sin(t * 0.33)), aim.yaw + Math.PI / 2, sway), { yaw: aim.yaw });
      }
    }

    /* the way there: straight, else the user's own way, else round the walls */
    let to = aim; let direct = true;
    if (aim && aim === s.spot) { // round the user and everybody else, on one way
      if (!s.path) {
        const circles = others.map((o) => ({ x: o.x, z: o.z, r: OTHERS + 0.08 })).concat({ x: user.x, z: user.z, r: Math.max(0.85, host.wide) });
        const way = route(free, aim, { around: circles, walls });
        if (way) { s.path = { points: way.points, i: 0 }; } else if (way === null) { s.spot = null; s.bad = -2; }
      }
      const { points, i } = s.path ?? { points: [free], i: 0 };
      if (s.path && i < points.length - 1 && dist(free, points[i]) < 0.35) { s.path.i += 1; }
      to = s.path ? points[s.path.i] : null; direct = !s.path || s.path.i === points.length - 1;
    } else if (aim) {
      direct = lane(free, aim);
      if (!direct) { to = looks || !s.via ? (s.via = round(aim)) : s.via; follows = false; } else { s.via = null; s.search = null; s.mark = -1; }
    }
    function round(goal) {
      const { marks, past } = lead; const n = marks.length - 1;
      if (s.mark < past || !lane(free, marks[s.mark - past])) { s.mark = -1; }
      for (let i = n; i >= 0 && i > s.mark - past; i -= 2) { // the latest one it can go straight to
        if (dist(marks[i], free) < 14 && lane(free, marks[i])) { s.mark = i + past; break; }
      }
      if (s.mark >= 0) { s.search = null; return marks[s.mark - past]; }
      if (s.search?.by) {
        const { by } = s.search;
        while (by.length > 1 && lane(free, by[1])) { by.shift(); }
        if (by.length && dist(by[by.length - 1], goal) < 6 && lane(free, by[0])) { return by[0]; }
        s.search = null;
      }
      s.search ??= { from: { x: free.x, z: free.z }, to: { x: goal.x, z: goal.z } };
      const by = walls.way(s.search.from, s.search.to, [], me);
      if (by === undefined) { return null; } // the search goes on in the next steps
      if (by === null) { s.search = null; return null; }
      s.search.by = [...by, s.search.to];
      return s.search.by[0];
    }

    /* how fast and which way */
    let dx = 0; let dz = 0; let dodge = false;
    if (to) {
      let ex = to.x - free.x; let ez = to.z - free.z;
      // never through the user: round behind
      if (follows && across(free, to, user) < 0.85 && far < 3.5) {
        const p = on(user, heading + Math.PI, 1.35);
        ex = p.x - free.x; ez = p.z - free.z;
      }
      const e = Math.hypot(ex, ez);
      if (follows) {
        // Over to its side it goes faster than up to the user: a wall may come.
        // One the user comes toward waits; on a bend each goes the way of its own place.
        const passed = (free.x - user.x) * Math.sin(heading) + (free.z - user.z) * Math.cos(heading) < 0.2;
        const yaw = passed ? aim.yaw : heading; const hx = Math.sin(yaw); const hz = Math.cos(yaw);
        const gx = passed ? hx * pace : vx; const gz = passed ? hz * pace : vz;
        const pull = e < 0.12 ? 0 : 1.5; const beside = ex * hz - ez * hx; const most2 = 0.8 + 0.3 * pace;
        const over = pull && clamp(3 * beside, -most2, most2) - pull * beside;
        dx = gx + pull * ex + over * hz; dz = gz + pull * ez - over * hx;
        // It waits for the user rather than walk back, unless it is far off.
        const b = dx * hx + dz * hz;
        if (b < 0 && far < COMES) { dx -= hx * b; dz -= hz * b; }
        const most = Math.min(TOP, Math.max(4.2, pace * 1.25 + 0.6) + 0.25 * Math.max(0, far - COMES)); const v = Math.hypot(dx, dz);
        if (v > most) { dx *= most / v; dz *= most / v; }
      } else if (e > 0.02) {
        const left = far + (direct ? 0 : 3); // the user may be running on
        const fast = aim === s.spot ? clamp(1 + 0.6 * dist(free, aim), 1.4, 5)
          : direct && pace < 0.3 ? clamp(0.7 + 0.75 * e, 0.8, 5)
          : clamp(1.6 + 0.6 * left, pace * 1.2 + 0.8, TOP);
        const v = Math.min(fast, direct ? Math.sqrt(2 * 3 * e) : TOP);
        dx = ex / e * v; dz = ez / e * v;
      }
    }
    const pushes = pace < 0.6 && host.push != null; // held up, by one of them perhaps
    if ((pace > 0.3 || pushes) && !talking) { // out of the way the user takes
      const pace = pushes ? 1.6 : lead.pace;
      const ux = pushes ? Math.sin(host.push) : vx / pace; const uz = pushes ? Math.cos(host.push) : vz / pace; const rx = free.x - user.x; const rz = free.z - user.z;
      const ahead = rx * ux + rz * uz; const side = rx * uz - rz * ux;
      const sign = Math.abs(side) > 0.05 ? Math.sign(side) : self.goes?.side < 0 ? -1 : 1;
      const both = ahead > 0 && Math.abs(side) < 0.82 && ([sign, -sign].find((d) => open(free.x + uz * d * 0.6, free.z - ux * d * 0.6, 0.32)) ?? 0);
      // Where there is no side to step to, all of them go on ahead of the user until they are well out of there.
      s.leads = both === 0 ? 2 : s.leads - dt;
      if (both !== false && ahead < pace * (all.length > FIRST ? 1.3 : 0.8) + 1 + (s.leads > 0 ? 1.3 * all.length : 0)) {
        const v = 1.2 + 2.2 * (0.9 - Math.abs(side)) + pace * 0.25;
        dx = uz * both * v + ux * pace * (both ? 0.35 : 1.1); dz = -ux * both * v + uz * pace * (both ? 0.35 : 1.1);
        dodge = true;
      }
    }
    let speed = Math.hypot(dx, dz); let way = Math.atan2(dx, dz);

    /* round whoever and whatever stands there */
    const people = [...others, { x: user.x, z: user.z, vx, vz, r: Math.max(0.72, host.wide) }]
      .filter((o) => { o.off = dist(o, free); return o.off < 2 + free.v + (o.r || 0) + Math.hypot(o.vx || 0, o.vz || 0) * 0.9; });
    const clearing = (heading, metres, v) => {
      const n = Math.ceil(metres / 0.22);
      for (let i = 1; i <= n; i++) {
        const m = metres * i / n; const p = on(free, heading, m); const t = m / Math.max(v, 0.8);
        if (!open(p.x, p.z, 0.32) || s.around?.some((o) => dist(o, p) < Math.min(o.r, dist(o, free) - 0.02))
          || people.some((o) => within(o, t, p.x, p.z, Math.min(o.r ?? OTHERS + 0.06, o.off - 0.03)))) { return m - metres / n; }
      }
      return metres;
    };
    if (speed > 0.15) {
      const sight = Math.min(clamp(speed * 0.85, 0.6, 2.8), follows || !to ? Infinity : Math.max(0.3, dist(free, to)));
      let best = clearing(way, sight, speed); let turned = 0;
      // Round a wall it goes on the user's side.
      const outward = follows && Math.sign((free.x - user.x) * Math.cos(heading) - (free.z - user.z) * Math.sin(heading));
      if (best < sight) {
        let least2 = 2.4 * (sight - best) / sight + 0.3;
        for (let i = 1; i <= 7; i++) {
          for (const sign of [1, -1]) {
            const cost0 = i * 0.2 + (s.hand && sign !== s.hand ? 0.45 : 0) + (sign === outward ? 0.35 : 0);
            if (cost0 >= least2) { continue; }
            const m = clearing(way + sign * i * FAN, sight, speed); const cost = cost0 + 2.4 * (sight - m) / sight;
            if (cost < least2) { least2 = cost; best = m; turned = sign * i; }
          }
        }
        s.hand = Math.sign(turned) || s.hand;
      } else { s.hand = 0; }
      way += turned * FAN;
      if (best < sight) { speed = Math.min(speed, Math.sqrt(2 * DOWN * Math.max(0, best - 0.02)) + 0.2); }
    }

    /* the road: at a kerb it waits for the cars */
    let held = false;
    s.passes -= dt; // it goes on round a car that stands there until it is past
    if (s.passes <= 0) { s.around = null; }
    if (road && speed > 0.15) {
      const end = follows || !to ? 6 : Math.max(0.4, dist(free, to));
      const answer = road.crossing(me, (m) => on(free, way, Math.min(m, end)), { speed: Math.max(speed, 1.2), v: free.v });
      if (answer.metres < Infinity) {
        speed = Math.min(speed, Math.sqrt(2 * DOWN * Math.max(0, answer.metres - 0.18)));
        if (answer.around) { s.around = answer.around; s.passes = 0.8; }
        held = answer.metres < 0.3;
      }
      s.jam = held && onRoad(free, 0.34) ? s.jam + dt : 0;
      if (s.jam > 1.5 && answer.aside) { way = bearing(free, answer.aside); speed = 1.6; }
    }

    /* the body: it turns to its way, goes and stops as the user does */
    const travel = free.travel ?? free.yaw; const v = free.v;
    let push = speed > 0.12 && !(talking && v < 0.05);
    if (talking) { push = false; }
    let going = way;
    if (push && v > 0.4) {
      const d = angleTo(travel, way);
      if (Math.abs(d) > 1.9) { push = false; } else { going = travel + clamp(d, -Math.min(9, LEAN / v) * dt, Math.min(9, LEAN / v) * dt); }
    }
    let face = free.yaw;
    if (push || v > 0.3) { face = push ? going : travel; s.rested = 0; } else {
      s.rested += dt;
      if (s.rested > 0.15 && far > 0.3 && !held) {
        // After a while it looks half where the user looks.
        const share = talking || host.rides || me.mate ? 0 : 0.3 * clamp((s.rested - 5) / 2, 0, 1);
        const at = bearing(free, me.mate?.mate === me ? me.mate.walk : user); face = at + clamp(angleTo(at, heading ?? at), -1.6, 1.6) * share;
      }
    }
    // On the move it faces its way, standing it turns as anybody does.
    let r = { yaw: free.yaw + clamp(angleTo(free.yaw, face), -8 * dt, 8 * dt), spin: 0 };
    if (v < 0.8) { r = turn(free.yaw, s.spin, face, dt, push ? 7 : 3); }
    s.spin = r.spin;
    if (push) {
      const off = Math.abs(angleTo(r.yaw, going));
      if (dodge) { speed = Math.min(speed, off > 0.8 ? 1.5 : TOP); }
      else { speed *= off > 1.15 && v < 0.8 ? 0 : clamp(1.25 * Math.cos(off), 0.1, 1); }
      speed = clamp(speed, v - DOWN * dt, v + (far > FAR ? 8 : UP) * dt);
      push = speed > 0.02;
    }
    const out = !open(free.x, free.z, 0.3);
    const clear = (x, z) => (open(x, z, 0.3) || (out && open(x, z, 0.1)))
      && people.every((o) => { // where they are when it comes there
        const m = Math.hypot(x - free.x, z - free.z); const t = m < 0.3 ? 0 : m / Math.max(v, 0.8);
        return !within(o, t, x, z, Math.min(o.r ? KEEP : OTHERS - 0.06, dist(o, free))); });
    const turnBy = angleTo(r.yaw, going);
    const was = { x: free.x, z: free.z };
    free.step(dt, gait, { across: push ? -Math.sin(turnBy) : 0, forward: push ? Math.cos(turnBy) : 0,
      view: r.yaw - Math.PI, strafe: true, pace: speed }, clear);

    /* lost: no way, or nothing of it done for a while */
    const wants = to && !talking && !host.rides ? dist(free, aim) > 2.5 : false;
    const stuck = !to && aim ? true : wants && dist(was, free) < 0.15 * dt;
    if (far > GONE && !host.rides) { s.lost += 4 * dt; }
    else if (stuck && (!held || far > 6)) { s.lost += held && far < 12 ? dt / 2 : dt; }
    else { s.lost = Math.max(0, s.lost - dt); }
    tell(scene);
  }
  function put(at) { const w = me.walk; w.put(at.x, at.z); w.yaw = at.yaw; begin(); }
  function end() { me.drift = null; me.walk.lost = false; me.walk.coast(); }
  begin();
  return self;
}
// whether o comes nearer than r to a point in t seconds
function within(o, t, x, z, r) {
  const dx = o.x + (o.vx || 0) * t - x; const dz = o.z + (o.vz || 0) * t - z;
  return r > 0 && dx * dx + dz * dz < r * r;
}
// how near (m) the way from a to b comes to p
function across(a, b, p) {
  const x = b.x - a.x; const z = b.z - a.z;
  const t = clamp(((p.x - a.x) * x + (p.z - a.z) * z) / Math.max(1e-9, x * x + z * z), 0, 1);
  return Math.hypot(p.x - a.x - x * t, p.z - a.z - z * t);
}
