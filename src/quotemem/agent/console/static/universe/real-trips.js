/* Now and then a passer-by takes a parked car, pulls out and goes with the traffic, and somebody
   in the traffic pulls into a free place, gets out and walks on. Both are one row of stages, and
   the way into a place is the way out of it, backwards. A bicycle is brought back to where it
   stood. Nothing is made and nothing is lost, and the more cars have left the kerb the likelier
   one comes back to it, so a long walk meets as much of everything as its first minute.
   All places are in district metres. A way is a row of poses, STEP apart, so that whoever finds
   it blocked can go back along it. */
import { boardingSpot, opening } from "./real-boarding.js";
import { BIKE } from "./real-bikes.js";
import { CAR } from "./real-cars.js";
import { aheadOf, behindOf, directions, wrap } from "./real-life.js";
import { passage, route } from "./real-ride.js";
import { place } from "./real-handover.js";
import { angleTo } from "./real-walk.js";

const { min, max, abs, hypot, atan, atan2, sin, cos, sqrt, PI } = Math;
const gap = (a, b) => hypot(b.x - a.x, b.z - a.z);
const toward = (a, b, d) => a + max(-d, min(d, b - a));
const smooth = (k) => k * k * (3 - 2 * k);

const MOST = 4, RIDERS = 2;  // at once, and of these on bicycles: each of those is a full figure
const EVERY = 2;             // s between two chances
const RATE = 1 / 500;        // of a trip for each passer-by, a second
const SPREAD = 4;            // cars the traffic may be up or down by
const AHEAD = [22, 75];      // m along its lane to the place somebody pulls into
const ROUNDABOUT = 170;      // m from the user: where that may be
const REACH = 40;            // m to the vehicle
const ROUND = [35, 70];      // s on a bicycle before it is brought back
const PATIENCE = 7;          // s at a door or a way that is not free
const STEP = 0.25;
// How each of them rolls, m: the axle behind its middle, how far ahead it steers for, its turning
// circle; m/s along its way and in the traffic.
const CARS = { axle: 1.3, look: 4.4, turn: 4.3, pace: 3.2, back: 1.5, cruise: [5.8, 2.2], time: 1.62 };
const BIKES = { axle: BIKE.base / 2, look: 1.5, turn: 1.5, pace: 2.6, back: 1, cruise: [3.6, 1.2], time: 1.12 };
const kindOf = o => o.kind === "bike" ? BIKES : CARS;

/* The rear axle follows `line`, points about a metre apart. done(pose) → the pose to end in, once it
   is near: what is left of the way there is spread over the whole of it. */
function track(from, line, o, done) {
  const { axle, look, turn } = kindOf(o), bike = o.kind === "bike";
  let { yaw } = from, i = 0;
  let x = from.x - axle * cos(yaw), z = from.z + axle * sin(yaw);
  const way = [{ x: from.x, z: from.z, yaw }];
  for (let n = 0; n < 480; n++) {
    while (i < line.length - 1 && hypot(line[i].x - x, line[i].z - z) < look) { i++; }
    const dx = line[i].x - x, dz = line[i].z - z, aim = angleTo(yaw, atan2(-dz, dx));
    // With a foot down a bicycle is turned on the spot.
    if (bike && abs(aim) > 0.9) { yaw += Math.sign(aim) * 0.25; }
    else {
      const bend = abs(aim) > PI / 2 ? Math.sign(aim) / turn : 2 * sin(aim) / max(look / 2, hypot(dx, dz));
      yaw += max(-1 / turn, min(1 / turn, bend)) * STEP;
      x += STEP * cos(yaw); z -= STEP * sin(yaw);
    }
    const p = { x: x + axle * cos(yaw), z: z - axle * sin(yaw), yaw };
    way.push(p);
    const end = done(p);
    if (!end) { continue; }
    const rx = end.x - p.x, rz = end.z - p.z, turned = angleTo(p.yaw, end.yaw);
    way.forEach((q, k) => {
      const share = smooth(k / (way.length - 1));
      q.x += rx * share; q.z += rz * share; q.yaw += turned * share;
    });
    return way;
  }
  return null;
}
// The pose m metres along a way, and how fast its bend may be taken.
function poseAt(way, m) {
  const i = max(0, min(way.length - 2, Math.floor(m / STEP))), k = min(1, m / STEP - i);
  const a = way[i], b = way[i + 1], turned = angleTo(a.yaw, b.yaw);
  return { x: a.x + (b.x - a.x) * k, z: a.z + (b.z - a.z) * k, yaw: a.yaw + turned * k,
    pace: sqrt(1.6 * STEP / max(1e-4, abs(turned))) };
}
const lengthOf = way => (way.length - 1) * STEP;

/* createTrips(city): city holds what a district knows (real-city.js).
   places: the poses at the kerb where a car may stand, whether one does or not.
   step(dt, user) before the street moves, roll(dt) after it. user: {at, taken(o): whether the user
   has an eye on a vehicle, talking: to whom they talk, near(p, m)}.
   figures: who has to be drawn as a full figure now. city.host(who): that figure, null while it loads.
   struck(o): something ran into a vehicle. clear(): all are back where they began. */
export function createTrips({ life, items, places, local, angle, clear, room, footing, supportAt,
  obstacle, relocate, index, bodies, clearFor, escape, host }) {
  const trips = [], figures = [], spot = { s: 0, off: 0 }, stuck = new WeakMap();
  let seed = 733, clock = 0, next = 2 * EVERY, user = null, wish = null, due = false;
  const random = () => (seed = Math.imul(1664525, seed) + 1013904223 >>> 0) / 4294967296;
  const pick = list => list[Math.floor(random() * list.length)];
  const cars = () => life.cars.filter(o => o.kind === "car"), usual = cars().length;
  const kerb = places.map(p => ({ ...p, ...laneAt(p, 9) }))
    .filter(({ lane, s }) => lane && !lane.rank && (!lane.open || (s > 9 && s < lane.length - 10)) &&
      !(lane.open ? [-8, 0, 8] : [-20, 0, 20]).some(d => lane.away?.(s + d)));

  // As the user's own way to a door, with the user standing in for the crowd.
  function doorOf(o, who) {
    o.side ??= 1;
    return passage({ local, angle, footing, room: v => around(v, who) }, o, user.people);
  }
  function around(o, who) {
    const free = room(o, user.people, null, who);
    return (x, z, r, panel) => free(x, z, r, panel) && !user.near({ x, z }, r);
  }
  function laneAt(p, most) {
    let best = null;
    for (const lane of life.lanes) {
      lane.beside(p.x, p.z, spot, most + 2);
      if (spot.off < most) { most = spot.off; best = { lane, s: spot.s, off: spot.off }; }
    }
    return best;
  }
  // Whether nobody comes along the lane towards `s` too soon to stop in good time. In front of
  // one that stands a door may be opened all the same.
  const quiet = (lane, s, o, door) => lane.cars.every(c => c === o || (door && c.speed < 0.1) ||
    (behindOf(lane, s, c.s) > 11 + 1.5 * c.speed && aheadOf(lane, s, c.s) > 8));
  // Whether nothing that stands there is in the way of a vehicle.
  function open(o, way) {
    const { x, z, yaw } = o, bike = o.kind === "bike";
    let ok = true, y = null;
    for (const p of way) {
      if (ok && p !== way[0]) { ok = !obstacle(o, p.x, p.z, p.yaw, true, true); }
      if (bike) {
        const h = supportAt(p.x, p.z);
        ok &&= Number.isFinite(h) && (y === null || abs(h - y) < 0.14);
        y = h;
      }
      if (!ok) { break; }
      o.x = p.x; o.z = p.z; o.yaw = p.yaw;
    }
    Object.assign(o, { x, z, yaw });
    return ok;
  }
  const lane = (o, at, from, n) => Array.from({ length: n }, (_, i) => life.along(o, from + i * 0.8, at));

  // Out of its place into a lane, and for a bicycle, which does not go backwards, the way back in.
  function plan(o) {
    const bike = o.kind === "bike", near = laneAt(o, bike ? 90 : 9);
    if (!near) { return null; }
    let { s } = near, walked = [];
    if (bike) {
      const goal = near.lane.at(s), far = gap(o, goal);
      const way = directions(o, goal, once((x, z, r) => gap(o, { x, z }) + gap(goal, { x, z }) < 1.3 * far + 5 &&
        clear(x, z, gap(o, { x, z }) < 1.5 ? r : 0.7, false, v => v === o)), p => {
        near.lane.beside(p.x, p.z, spot);
        s = spot.s;
        return spot.off < 0.3;
      }, null, { level: supportAt });
      if (!way.length) { return null; }
      walked = way.slice(1);
    }
    let join = 0;
    const joined = p => {
      near.lane.beside(p.x, p.z, spot);
      const to = life.along(o, spot.s, near.lane);
      join = spot.s;
      return gap(p, to) < 0.3 && abs(angleTo(p.yaw, to.yaw)) < 0.14 ? to : null;
    };
    const out = track(o, [...walked, ...lane(o, near.lane, s + 2, 40)], o, joined);
    if (!out || !open(o, out)) { return null; }
    const trip = { lane: near.lane, out, join, beside: near.s, gate: 0 };
    if (!bike) { // it backs in the way it came, where nothing lets it closer than it stood
      Object.assign(o, out.at(-1));
      const fits = open(o, out.slice().reverse());
      Object.assign(o, out[0]);
      return fits ? trip : null;
    }
    trip.gate = max(0, out.findIndex(p => { near.lane.beside(p.x, p.z, spot); return spot.off < 1; }) - 2) * STEP;
    trip.turn = s - 3;
    const home = { x: o.x, z: o.z };
    trip.back = track(life.along(o, trip.turn, near.lane),
      [...lane(o, near.lane, s - 2, 2), ...walked.slice().reverse(), home], o,
      p => gap(p, home) < 0.5 ? { ...home, yaw: p.yaw } : null);
    if (!trip.back) { return null; }
    const { yaw } = o, begin = trip.back[0], end = trip.back.at(-1);
    Object.assign(o, begin);
    const fits = open(o, trip.back);
    Object.assign(o, home, { yaw: end.yaw });
    const off = fits && doorOf(o, null);
    Object.assign(o, home, { yaw });
    return off ? trip : null;
  }

  const vacant = (x, z, r) => clear(x, z, r) && !user.people.some(o => hypot(o.x - x, o.z - z) < r + 0.35);
  const offRoad = (x, z, r) => vacant(x, z, r) && !life.onRoad(x, z, 0.36);
  // A search comes to the same half metre from eight sides.
  function once(free) {
    const seen = new Map();
    return (x, z, r) => {
      const key = Math.round(x * 2) + Math.round(z * 2) * 65536;
      let is = seen.get(key);
      if (is === undefined) { seen.set(key, is = free(x, z, r)); }
      return is;
    };
  }
  function begin(who, o) {
    const p = doorOf(o, who), trip = p && plan(o);
    if (!trip) { stuck.set(o, clock + 40); return false; }
    // Up to the vehicle, then round the end of it to the door.
    const far = gap(who, o);
    let round = null, tries = 0;
    let way;
    for (const free of [offRoad, vacant]) { // over the road only where they cannot do without
      tries = 0;
      way = directions(who, o, once((x, z, r) => gap(who, { x, z }) + gap(o, { x, z }) < 1.25 * far + 6 &&
        free(x, z, r)), q => gap(q, o) < 4 && tries++ < 8 && (round = route(o, q, p.spot, vacant)),
      null, { level: supportAt });
      if (round) { break; }
    }
    if (!round) { stuck.set(o, clock + 20); return false; }
    Object.assign(trip, { who, o, p, stage: "walk", clock: 0, wait: 0, v: 0, m: 0, from: { x: who.x, z: who.z } });
    // `origin` keeps them about there should they give it up.
    Object.assign(who, { trip, path: null, way: null, roaming: true, wait: 0, tries: 0,
      origin: { x: who.x, z: who.z }, trail: [...way.slice(1), ...round.points.map(({ x, z }) => ({ x, z }))] });
    o.trip = trip;
    trips.push(trip);
    return true;
  }
  const hasHill = life.lanes.some(l => l.hill), hasOpen = life.lanes.some(l => l.open);
  function choose() {
    if (trips.length >= MOST || (due && stopSomebody())) { return; }
    const people = life.walkers.filter(o => o.far < ROUNDABOUT && !o.motion && !o.trip && !o.way && !o.trail &&
      !o.cross && o !== user.talking && !user.near(o, 2.5));
    const out = cars().length - usual;
    if (!people.length) {
      if (hasHill && !due && out > -SPREAD && random() < 4 * RATE * EVERY) { due = true; }
      return;
    }
    if (random() > people.length * RATE * EVERY) { return; }
    if (!due && random() < 0.5 + out / (2 * SPREAD)) { due = true; return; }
    const a = pick(people), b = pick(people), who = a.far < b.far ? a : b;
    const first = random() < 0.5 ? "bike" : "car";
    const riders = trips.filter(t => t.o.kind === "bike").length;
    const near = items.filter(o => ((o.kind === "car" && out < SPREAD) || (o.kind === "bike" && riders < RIDERS)) &&
      gap(o, who) < REACH && !o.path && !o.trip && !o.motion && !o.body?.driven && !life.displaced.has(o) &&
      !(stuck.get(o) > clock) && !user.taken(o) && !user.near(o, 3.4));
    near.sort((a, b) => (b.kind === first) - (a.kind === first) || gap(a, who) - gap(b, who));
    wish = { near: near.slice(0, 3), begin: o => begin(who, o) };
  }
  const goes = o => o.path && !o.motion && !o.returning && !o.hailed;
  const comesTo = (o, p) => {
    const d = o.path === p.lane ? aheadOf(p.lane, o.s, p.s) : 0;
    const minAhead = p.lane.open ? 7 : AHEAD[0];
    return d > minAhead && d < AHEAD[1];
  };
  const isFree = p => !(stuck.get(p) > clock) && !user.near(p, 3.4) &&
    !items.some(o => !o.path && (o.kind === "car" || o.kind === "bike") && gap(o, p) < 3.4) &&
    !trips.some(t => t.out && gap(t.out[0], p) < 3.4);
  // Somebody in the traffic who comes to a free place, as soon as there is one. No lane is left empty.
  function stopSomebody() {
    const near = cars().filter(o => goes(o) && !o.trip && !o.away && !o.link &&
      (o.path.open || o.path.cars.length > 1) && gap(o, user.at) < ROUNDABOUT);
    const free = near.length ? kerb.filter(isFree) : [], from = Math.floor(random() * near.length);
    let chosen = null;
    for (let i = 0; i < near.length; i++) {
      const o = near[(from + i) % near.length], ahead = free.filter(p => comesTo(o, p));
      if (!ahead.length) { continue; }
      if (!hasOpen) { wish = { near: ahead.slice(0, 3), begin: p => pullIn(o, p) }; due = false; return true; }
      if (!chosen || gap(ahead[0], user.at) < gap(chosen.ahead[0], user.at)) {
        chosen = { o, ahead };
        if (gap(ahead[0], user.at) < 32) { break; }
      }
    }
    if (chosen) {
      wish = { near: chosen.ahead.slice(0, 3), begin: p => pullIn(chosen.o, p) };
      due = false;
      return true;
    }
    return false;
  }
  function pullIn(o, place) {
    if (!goes(o) || o.trip || o.link || !comesTo(o, place)) { return false; }
    const { x, y, z, yaw } = o;
    Object.assign(o, { x: place.x, y: supportAt(place.x, place.z), z: place.z, yaw: place.yaw });
    const trip = doorOf(o, null) && plan(o);
    Object.assign(o, { x, y, z, yaw });
    if (!trip) { stuck.set(place, clock + 120); return false; }
    const who = o.driver ??= Object.assign(life.passer({ x, z }, yaw), { look: o.body?.who ?? 0, away: true });
    o.trip = who.trip = Object.assign(trip, { who, o, place, stage: "ride", clock: 0, wait: 0, v: 0, m: 0 });
    trips.push(trip);
    return true;
  }

  // Door, bars and stand at p.t of the way in.
  function pose({ o, p }) {
    if (o.kind !== "bike") { if (o.body) { o.body.door = -p.side * opening(p.t); } return; }
    const k = smooth(max(0, min(1, (p.t - 0.2) / 0.32)));
    Object.assign(o, { side: p.side, stand: 1 - k, steer: 0, lean: BIKE.rest * (1 - k) + p.side * 0.12 * k });
  }
  function sitDown(trip) {
    const { who, o, p } = trip, bike = o.kind === "bike";
    who.seat = { t: p.t, side: p.side, door: p.door, ground: p.ground, look: 0, bike: bike ? o : null };
    if (bike) { o.riding = true; o.saddle = trip.figure?.saddle ?? BIKE.saddle[1]; }
    else if (o.body) { o.body.driven = trip.figure || { sit() {} }; }
  }
  function forget({ who, o, p, lane }) {
    trips.splice(trips.findIndex(t => t.o === o), 1);
    life.doors.delete(p);
    if (lane.hold?.car === o) { lane.hold = null; }
    o.trip = o.taken = who.trip = null;
  }
  // They go on on foot from where they are, and the vehicle stands as anybody left it.
  function part(trip) {
    const { who, o } = trip;
    forget(trip);
    o.driver = null;
    if (o.kind === "bike") {
      o.riding = false;
      if (!o.motion && abs(o.lean) < 0.6) { Object.assign(o, { stand: 1, steer: 0, lean: BIKE.rest }); }
      o.speed = 0;
    } else if (o.body && !o.path) { o.body.door = 0; o.body.driven = false; }
    Object.assign(who, { busy: false, seat: null, trail: null, turn: 2 });
  }
  function walkOff(trip) {
    const { who, o } = trip, on = who.seat;
    part(trip);
    if (on) { life.join(who, (x, z, r) => clear(x, z, r) && !life.cars.some(c => gap(c, { x, z }) < 2.4 + r), false); }
    if (trip.first && o.x === trip.x && o.z === trip.z && o.yaw === trip.yaw) { bodies.forget(o); }
    if (!life.onRoad(o.x, o.z, o.kind === "bike" ? o.d : o.w)) { life.displaced.delete(o); }
  }
  function leaveLane({ o }) {
    life.release(o);
    if (!items.includes(o)) { items.push(o); }
    index(o, true);
    life.displaced.add(o);
  }

  // One pace along the way, or back (-1) → how far it is still. It waits for whoever is in it.
  function follow(trip, way, dt, sign) {
    const { o } = trip, kind = kindOf(o), left = sign > 0 ? lengthOf(way) - trip.m : trip.m;
    const see = min(left, 0.5 + trip.v * 0.5), p = poseAt(way, trip.m + sign * see);
    // Short of the lane until there is a gap in the traffic.
    const out = trip.stage === "out";
    const halt = out && trip.m <= trip.gate && !quiet(trip.lane, trip.join, o) ? trip.gate - trip.m : Infinity;
    const most = min(sign > 0 ? kind.pace : kind.back, p.pace, poseAt(way, trip.m).pace, sqrt(2 * halt),
      out ? Infinity : sqrt(2 * left) + 0.1);
    const free = !obstacle(o, p.x, p.z, p.yaw);
    trip.v = toward(trip.v, free ? most : 0, dt * (free && trip.v < most ? 1.8 : 7));
    const step = min(left, halt, trip.v * dt), q = poseAt(way, trip.m + sign * step);
    if (!halt) { trip.v = 0; trip.wait += dt / 4; return left; }
    if (step && obstacle(o, q.x, q.z, q.yaw)) { trip.v = 0; }
    if (!trip.v || !step) { trip.wait += dt; return left; }
    trip.wait = 0;
    trip.m += sign * step;
    relocate(o, q.x, q.z, q.yaw);
    return left - step;
  }

  const stages = {
    walk(trip) {
      const { who, o, p } = trip;
      if (who === user.talking) { return; }
      if (user.taken(o) || o.motion || who.motion || life.displaced.has(o) || trip.clock > 90) { part(trip); return; }
      if (who.trail) { return; }
      if (gap(who, p.spot) > 0.8) { part(trip); return; }
      who.busy = o.taken = true;
      trip.stage = "door";
      trip.clock = 0;
    },
    // The last step to the handle, until nobody is in the way of the door and the figure is there.
    door(trip, dt) {
      const { who, o, p } = trip, free = around(o, who), d = gap(who, p.spot), step = min(d, dt * 0.9);
      if (user.taken(o) || o.motion || who.motion || trip.clock > PATIENCE + 3) { part(trip); return; }
      who.yaw += max(-5 * dt, min(5 * dt, angleTo(who.yaw, p.yaw - angle)));
      if (who === user.talking || !free(p.spot.x, p.spot.z, 0.32)) { return; }
      if (d) {
        who.x += (p.spot.x - who.x) * step / d; who.z += (p.spot.z - who.z) * step / d;
        who.distance += step;
        who.moving = true;
      }
      trip.figure = host(who);
      if (trip.figure === false) { part(trip); return; }
      if (d > 0.01 || !trip.figure || abs(angleTo(who.yaw, p.yaw - angle)) > 0.05 ||
          !p.sector.every(q => free(q.x, q.z, 0.27, true)) ||
          (o.kind !== "bike" && !quiet(trip.lane, trip.beside, o, true))) { return; }
      Object.assign(trip, { stage: "in", clock: 0, x: o.x, z: o.z, yaw: o.yaw,
        first: bodies.remember(o) }); // a new walk finds it here
      p.t = 0;
      p.who = who;
      life.doors.add(p);
      if (o.body) { o.body.expect?.(who.look); }
      sitDown(trip);
    },
    // In, or out again: sign -1. A door waits for whoever is in its way.
    in(trip, dt, sign = 1) {
      const { who, o, p } = trip;
      if (who.motion || o.motion) { walkOff(trip); return; }
      const free = around(o, who), moves = p.t > 0.12 && p.t < 0.9;
      if (moves && !p.sector.every(q => free(q.x, q.z, 0.26, true))) {
        trip.wait += dt;
        if (trip.wait < PATIENCE) { return; }
      } else { trip.wait = 0; }
      if (sign > 0 && p.t < 0.38 && user.taken(o)) { trip.stage = "off"; }
      p.t = max(0, min(1, p.t + sign * dt / kindOf(o).time));
      who.seat.t = p.t;
      pose(trip);
      if (sign < 0 && !p.t) { walkOff(trip); }
      if (sign < 0 || p.t < 1) { return; }
      life.doors.delete(p);
      life.walkers.splice(life.walkers.indexOf(who), 1);
      who.busy = false;
      if (o.kind !== "bike") { // from now on the street's own copy sits there
        who.away = true;
        o.driver = who;
        if (o.body) { o.body.driven = true; }
      }
      Object.assign(trip, { stage: "out", m: 0, v: 0, wait: -0.5 });
    },
    out(trip, dt) {
      const { o, who, lane } = trip;
      if (o.motion) { trip.stage = "rest"; return; }
      if (trip.wait < 0) { trip.wait += dt; return; }
      if (trip.m > trip.gate) { life.displaced.add(o); }
      if (follow(trip, trip.out, dt, 1)) {
        if (trip.wait < PATIENCE || (o.kind === "bike" && life.onRoad(o.x, o.z, 0.3))) { return; }
        trip.wait = 0;
        trip.stage = o.kind === "bike" ? "rest" : "park";
        return;
      }
      index(o, false);
      life.displaced.delete(o);
      const { cruise: [a, b] } = kindOf(o);
      life.enter(o, lane, trip.join, a + random() * b);
      o.speed = trip.v;
      if (o.kind === "bike") {
        Object.assign(trip, { stage: "ride", until: clock + ROUND[0] + random() * ROUND[1] });
        return;
      }
      bodies.forget(o); // from now on a car of the traffic like any other
      who.seat = null;
      forget(trip);
    },
    ride(trip) {
      const { o, lane, join } = trip;
      if (!o.path) { forget(trip); return; } // the user has it
      if (o.kind === "bike") {
        const d = aheadOf(lane, o.s, trip.turn);
        const past = behindOf(lane, o.s, trip.turn);
        if (!goes(o) || clock < trip.until || past > 0.7) { return; }
        Object.assign(trip, { stage: "park", m: past, v: o.speed, wait: 0 });
        leaveLane(trip);
        return;
      }
      const d = aheadOf(lane, o.s, join), back = behindOf(lane, o.s, join);
      const there = d < 0.01 || back < 0.01;
      // Somebody stops it, it has turned off, or it could not brake in time: it goes on.
      if (!goes(o) || o.link || o.path !== lane || trip.clock > 25 || (!there && d > AHEAD[1] + 20)) {
        forget(trip);
        return;
      }
      if (lane.hold?.car === o) {
        if (o.speed || !there) { return; }
        leaveLane(trip);
        Object.assign(trip, { stage: "park", m: lengthOf(trip.out), v: 0, wait: -0.6 });
      } else if (!lane.hold) {
        // Once whoever follows can still stop short of the room it takes.
        const zone = max(lane.open ? 10 : 18, aheadOf(lane, trip.beside, join) + (lane.open ? 1.8 : 3.2) * CAR.long);
        const minD = lane.open ? 5 : 7;
        if (d > minD && d < zone - 0.8 && (!lane.open || join - zone > 0.2) && lane.cars.every(c => c === o ||
            behindOf(lane, o.s, c.s) > zone - d + c.speed * c.speed / 8)) {
          lane.hold = { car: o, at: join, from: join - zone };
          trip.clock = 0;
        }
      }
    },
    // A car backs into its place, or goes on if that is not free after all.
    park(trip, dt) {
      const { o } = trip, bike = o.kind === "bike";
      if (o.motion) {
        if (trip.lane.hold?.car === o) { trip.lane.hold = null; }
        trip.stage = "rest";
        return;
      }
      if (trip.wait < 0) { trip.wait += dt; return; }
      const left = follow(trip, bike ? trip.back : trip.out, dt, bike ? 1 : -1);
      if (left && !bike && trip.wait > PATIENCE) { Object.assign(trip, { stage: "out", wait: 0 }); return; }
      if (!left || (bike && trip.wait > PATIENCE && !life.onRoad(o.x, o.z, 0.3))) {
        if (trip.lane.hold?.car === o) { trip.lane.hold = null; }
        trip.stage = "rest";
        trip.wait = 0;
      }
    },
    // It stands: they get out as soon as there is room for the door.
    rest(trip, dt) {
      const { o, who } = trip;
      trip.v = 0;
      if (o.motion || (trip.wait -= dt) > 0) { return; }
      trip.wait = 0.5;
      o.taken = true;
      const p = doorOf(o, who);
      if (!p) { return; }
      trip.p = p;
      p.who = who;
      Object.assign(who, { x: p.spot.x, z: p.spot.z, yaw: p.yaw - angle, busy: true, away: false, moving: false });
      if (!life.walkers.includes(who)) { life.walkers.push(who); }
      who.seat = { t: 1, side: p.side, door: p.door, ground: p.ground, look: 0, bike: o.kind === "bike" ? o : null };
      Object.assign(trip, { stage: "rise", clock: 0, wait: 0 });
    },
    rise(trip) {
      const { o, who, p } = trip;
      trip.figure = host(who);
      if (trip.figure === null && trip.clock < PATIENCE) { return; }
      life.doors.add(p);
      sitDown(trip);
      trip.stage = "off";
      if (o.motion) { walkOff(trip); }
    },
    off(trip, dt) { stages.in(trip, dt, -1); },
  };

  // Off the saddle beside the bicycle, and down like anybody who is run into.
  function spill(trip, nx, nz) {
    const { who, o } = trip, u = o.motion;
    if (o.path) { life.release(o); index(o, true); }
    let to = null;
    for (const out of [0.75, 1.15, 1.6]) {
      for (const side of [1, -1]) {
        const p = place(o, boardingSpot(null, side).x, side * out);
        if (!to && clearFor(who, p.x, p.z, 0.34)) { to = p; }
      }
    }
    to ??= escape(o, (x, z) => clearFor(who, x, z, 0.34)) ?? { x: o.x, z: o.z };
    part(trip);
    Object.assign(who, to, { away: false, origin: to, roaming: true });
    if (!life.walkers.includes(who)) { life.walkers.push(who); }
    if (u) {
      bodies.hit({ x: to.x - nx, z: to.z - nz, driven: true, material: { mass: 1e3 },
        motion: { vx: u.vx, vz: u.vz } }, who, nx, nz);
    }
  }
  return {
    figures,
    get count() { return trips.length; },
    step(dt, now) {
      user = now;
      figures.length = 0;
      if (dt > 0) {
        clock += dt;
        for (const trip of trips.slice()) {
          trip.clock += dt;
          stages[trip.stage](trip, dt);
        }
        if ((next -= dt) <= 0) { next = EVERY; choose(); }
        else if (wish) { // one search a frame
          const o = wish.near.shift();
          if (!o || wish.begin(o)) { wish = null; }
        }
      }
      // From a few steps before the door, so that the figure has come by then.
      for (const { who, stage, p } of trips) {
        if (!who.away && (stage !== "walk" || gap(who, p.spot) < 9)) { figures.push(who); }
      }
    },
    // The rider, the wheels and the bars go along with a bicycle, whoever moved it.
    roll(dt) {
      for (const trip of trips) {
        const { o: b, who, stage } = trip;
        if (b.kind !== "bike" || !who.seat) { continue; }
        const x = b.x - BIKES.axle * cos(b.yaw), z = b.z + BIKES.axle * sin(b.yaw);
        const from = trip.last ?? { x, z, yaw: b.yaw };
        trip.last = { x, z, yaw: b.yaw };
        if (who.busy || !dt) { continue; }
        const travel = hypot(x - from.x, z - from.z), turned = angleTo(from.yaw, b.yaw), v = travel / dt;
        if (stage !== "ride") { b.speed = v; }
        b.roll += travel / BIKE.radius;
        b.crank += travel / (BIKE.radius * 2.5);
        b.steer = toward(b.steer, travel > 1e-3 ? max(-0.6, min(0.6, atan(BIKE.base * turned / travel))) : 0, dt * 2.6);
        b.lean = toward(b.lean, v < 0.9 ? 0.12 * b.side * (1 - v / 0.9) : atan(turned * v / dt / 9.81), dt * 2.6);
        const c = cos(b.yaw) * BIKES.axle, s = sin(b.yaw) * BIKES.axle;
        const front = supportAt(b.x + c, b.z - s), rear = supportAt(b.x - c, b.z + s);
        if (Number.isFinite(front) && Number.isFinite(rear)) {
          b.y = (front + rear) / 2;
          b.pitch = atan((front - rear) / BIKE.base);
        }
        who.x = b.x; who.z = b.z; who.yaw = b.yaw + PI / 2;
      }
    },
    struck(o, nx, nz) {
      const { trip } = o;
      if (!trip || o.kind !== "bike" || !trip.who.seat) { return; } // a car is looked after in step()
      if (trip.who.busy) { walkOff(trip); } else { spill(trip, nx, nz); }
    },
    clear() {
      for (const trip of trips.slice()) {
        const { who, o, place } = trip;
        const on = who.seat || who.away;
        if (place) {
          if (o.path) { forget(trip); continue; } // it goes on with the traffic
          part(trip);
          relocate(o, place.x, place.z, place.yaw);
          life.displaced.delete(o);
          const p = on && doorOf(o, who);
          if (p) {
            Object.assign(who, { x: p.spot.x, z: p.spot.z, away: false });
            life.join(who, (x, z, r) => clear(x, z, r), true);
          }
          continue;
        }
        if (o.path) { life.release(o); index(o, true); }
        part(trip);
        if (on) { Object.assign(who, trip.from, { origin: trip.from, away: false }); }
        if (!life.walkers.includes(who)) { life.walkers.push(who); }
      }
      figures.length = 0;
      wish = null;
    },
  };
}
