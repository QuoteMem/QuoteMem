/* Where the people picked in the real skin gather, and who greets whom
   (real.js); plain data in metres on the ground, no three.js, so it is tested in Node.

   Everyone picked forms one group. The people and pets walk (real-walk.js); the user and things
   never do, and the others gather round them. Without one, the meeting point is the one that makes
   everybody walk the least from where they stand now: the geometric median of the group, and on
   it a small circle, NEIGHBOURS apart (a pet nearer), turned and shared out so that the ways are
   shortest: no two of them cross, and two who already stand together hardly move when a third joins.

   median(points) → {x, z}: the geometric median (Weiszfeld)
   gather(members, {blocked}) → {x, z, places: Map(id → {x, z, yaw})}: members are [{id, x, z, yaw,
     stays, thing, pet, user, r}] (r: a thing's reach); blocked(x, z) says how deep a place is inside
     somebody or something that is not of the group (0: free). Everyone of the group has a place (one
     that stays, its own); yaw is whom it faces there.
   facing(members) → the same shape for reduced motion: nobody leaves its spot, all turn to the middle
   company(members, {x, z, toward, taken, clear, stand, first}) → Map(id → {x, z, yaw}): places round somebody who is
     out for a walk (below)
   createStreet({fixed}) → street: everyone's walking together: who gathers, who walks home, and nobody
     through anybody else (below)
   createGreetings() → greetings: who says hello, in turn, once they stand together (below) */

import { createParty } from "./real-escort.js";
import { evenStride, gaitOf } from "./real-gait.js";
import { createWalker } from "./real-walk.js";

export const NEIGHBOURS = 1.15;   // m between two people side by side or face to face
const PET = 0.95;                 // m between a pet and a person
const PET_IN = 0.82;              // a pet stands this share of the circle's radius from its centre
const AT_THING = 0.55;            // m from a thing's edge to who stands at it
const APART = 2.0;                // m between neighbours at a thing at most, so that they still talk
const NEAR = 0.28;                // m: this near its place one simply stays where it stands
const TAU = Math.PI * 2;
const dist = (a, b) => Math.sqrt((a.x - b.x) ** 2 + (a.z - b.z) ** 2); // much faster than Math.hypot
const bearing = (from, to) => Math.atan2(to.x - from.x, to.z - from.z); // a yaw: 0 is +z, as the bodies turn
const turned = (a, b) => { const d = (b - a) % TAU; return d > Math.PI ? d - TAU : d < -Math.PI ? d + TAU : d; };

export function median(points, steps = 60) {
  const n = points.length;
  if (!n) { return { x: 0, z: 0 }; }
  let x = points.reduce((a, p) => a + p.x, 0) / n; let z = points.reduce((a, p) => a + p.z, 0) / n;
  if (n < 3) { return { x, z }; } // two: anywhere between them is as good, so the middle
  const sum = (c) => points.reduce((a, p) => a + dist(p, c), 0);
  for (let i = 0; i < steps; i++) {
    let wx = 0; let wz = 0; let w = 0;
    for (const p of points) { const k = 1 / Math.max(1e-6, Math.hypot(p.x - x, p.z - z)); wx += p.x * k; wz += p.z * k; w += k; }
    const nx = wx / w; const nz = wz / w; const done = Math.hypot(nx - x, nz - z) < 1e-7;
    x = nx; z = nz;
    if (done) { break; }
  }
  // the median can be one of the points themselves, which the steps only creep up to
  const own = points.reduce((a, p) => (sum(p) < sum(a) ? p : a), points[0]);
  return sum(own) <= sum({ x, z }) + 1e-9 ? { x: own.x, z: own.z } : { x, z };
}

/* The circle ---- */
function orders(n) { // every way round the circle (the first keeps the first place: the circle turns anyway)
  const out = [];
  const go = (got, left) => { if (!left.length) { out.push(got); return; } left.forEach((k, i) => go([...got, k], left.filter((_, j) => j !== i))); };
  go([0], Array.from({ length: n - 1 }, (_, i) => i + 1));
  return out;
}
function ring(members) { // each one's distance from the middle
  const n = members.length;
  if (n === 2) { const gap = members.some((m) => m.pet) ? PET : NEIGHBOURS; return members.map(() => gap / 2); }
  const r = NEIGHBOURS / (2 * Math.sin(Math.PI / n));
  return members.map((m) => (m.pet ? r * PET_IN : r));
}
// the circle's places as a rigid shape laid over where they stand, so that the ways add up to the
// least: the weighted least-squares fit, each weight one over the way left (the same steps as the
// median's, for a shape instead of a point)
function fit(members, shape, heavy) {
  const n = members.length;
  let w = members.map((_, i) => (heavy.includes(i) ? 60 : 1)); let at = null;
  for (let step = 0; step < 40; step++) {
    const sum = w.reduce((a, b) => a + b, 0);
    let px = 0; let pz = 0; let qx = 0; let qz = 0;
    for (let i = 0; i < n; i++) { px += w[i] * members[i].x; pz += w[i] * members[i].z; qx += w[i] * shape[i].x; qz += w[i] * shape[i].z; }
    px /= sum; pz /= sum; qx /= sum; qz /= sum;
    let a = 0; let b = 0;
    for (let i = 0; i < n; i++) {
      const mx = members[i].x - px; const mz = members[i].z - pz; const sx = shape[i].x - qx; const sz = shape[i].z - qz;
      a += w[i] * (sx * mx + sz * mz); b += w[i] * (sx * mz - sz * mx);
    }
    const t = Math.hypot(a, b) < 1e-9 ? 0 : Math.atan2(b, a); const c = Math.cos(t); const s = Math.sin(t);
    const x = px - (c * qx - s * qz); const z = pz - (s * qx + c * qz);
    const spots = shape.map((q) => ({ x: x + c * q.x - s * q.z, z: z + s * q.x + c * q.z }));
    const ways = spots.map((p, i) => dist(p, members[i])); const cost = ways.reduce((u, v) => u + v, 0);
    if (!at || cost < at.cost - 1e-9) { at = { x, z, t, cost, spots }; }
    w = ways.map((d) => 1 / Math.max(0.01, d));
  }
  return at;
}
function circle(members, blocked) {
  const n = members.length; const radii = ring(members);
  const pairs = [[]];
  for (let i = 0; i < n; i++) { for (let j = i + 1; j < n; j++) { if (n > 2) { pairs.push([i, j]); } } }
  let best = null;
  const shapes = orders(n).map((order) => { const q = []; order.forEach((m, k) => { const a = (k / n) * TAU; q[m] = { x: Math.sin(a) * radii[m], z: Math.cos(a) * radii[m] }; }); return q; });
  for (const shape of shapes) {
    for (const heavy of pairs) { const f = fit(members, shape, heavy); if (!best || f.cost < best.cost - 1e-6) { best = { ...f, shape }; } }
  }
  const free = (spots) => spots.reduce((a, p) => a + blocked(p.x, p.z), 0);
  if (free(best.spots) > 1e-6) { // somebody or something stands there: the nearest clear spot beside it
    const lay = (x, z, t, shape) => { const c = Math.cos(t); const s = Math.sin(t); return shape.map((q) => ({ x: x + c * q.x - s * q.z, z: z + s * q.x + c * q.z })); };
    let pick = null;
    for (let r = 0.3; r < 5 && !pick; r += 0.3) {
      for (let k = 0; k < 16; k++) {
        const x = best.x + Math.sin((k / 16) * TAU) * r; const z = best.z + Math.cos((k / 16) * TAU) * r;
        for (const shape of shapes) {
          for (let j = 0; j < 4; j++) {
            const spots = lay(x, z, best.t + (j / 4) * (TAU / n), shape);
            if (free(spots) > 1e-6) { continue; }
            const cost = spots.reduce((a, p, i) => a + dist(p, members[i]), 0);
            if (!pick || cost < pick.cost) { pick = { x, z, cost, spots }; }
          }
        }
      }
    }
    best = pick || best;
  }
  return best;
}

/* Round one that stays ---- */
// each at its own side of it, near enough to each other to talk and no nearer than neighbours
function round(anchor, movers, blocked) {
  const reach = movers.map((m) => (anchor.thing ? anchor.r + AT_THING - (m.pet ? 0.2 : 0) : m.pet ? PET : NEIGHBOURS));
  const list = movers.map((m, i) => ({ i, r: reach[i], a: dist(m, anchor) > 1e-3 ? bearing(anchor, m) : 0, hold: 1 })).sort((p, q) => p.a - q.a);
  list.forEach((p) => { if (Math.abs(dist(movers[p.i], anchor) - p.r) < NEAR) { p.hold = 0.04; } }); // already there: the others make room
  const n = list.length;
  if (n > 1) { // start after the widest gap, so the row runs on from there
    let wide = 0; let most = -1;
    for (let k = 0; k < n; k++) { const gap = (((list[(k + 1) % n].a - list[k].a) % TAU) + TAU) % TAU; if (gap > most) { most = gap; wide = (k + 1) % n; } }
    list.push(...list.splice(0, wide));
    for (let k = 1; k < n; k++) { while (list[k].a < list[k - 1].a) { list[k].a += TAU; } }
    for (let pass = 0; pass < 200; pass++) {
      let moved = 0;
      for (let k = 1; k < n; k++) {
        const p = list[k - 1]; const q = list[k]; const r = (p.r + q.r) / 2;
        const least = Math.min(TAU / n, 2 * Math.asin(Math.min(1, NEIGHBOURS / (2 * r)))); const far = Math.max(least, 2 * Math.asin(Math.min(1, APART / (2 * r))));
        const gap = q.a - p.a; const by = gap < least ? least - gap : gap > far ? far - gap : 0;
        if (Math.abs(by) < 1e-6) { continue; }
        const share = p.hold / (p.hold + q.hold);
        p.a -= by * share; q.a += by * (1 - share); moved = Math.max(moved, Math.abs(by));
      }
      if (moved < 1e-5) { break; }
    }
  }
  const spots = (by) => { const out = []; for (const p of list) { out[p.i] = { x: anchor.x + Math.sin(p.a + by) * p.r, z: anchor.z + Math.cos(p.a + by) * p.r }; } return out; };
  const held = (s) => s.reduce((a, p) => a + blocked(p.x, p.z), 0);
  let best = null;
  for (let k = 0; k <= 18; k++) { // a blocked side: all of them a little farther round
    for (const side of k ? [1, -1] : [1]) {
      const s = spots(side * k * (Math.PI / 18)); const cost = held(s) * 100 + s.reduce((a, p, i) => a + dist(p, movers[i]), 0);
      if (!best || cost < best.cost - 1e-9) { best = { cost, spots: s }; }
    }
    if (held(best.spots) < 1e-6) { break; }
  }
  return best;
}

export function gather(members, { blocked = () => 0 } = {}) {
  const movers = members.filter((m) => !m.stays); const still = members.filter((m) => m.stays);
  const places = new Map();
  still.forEach((m) => places.set(m.id, { x: m.x, z: m.z, yaw: m.yaw || 0 }));
  let centre; let spots = [];
  // whom they gather round: the user; else the thing that costs the least way
  const anchor = still.find((m) => m.user) || still.reduce((best, m) => { const cost = movers.reduce((a, p) => a + dist(p, m), 0); return !best || cost < best.cost - 1e-6 ? { ...m, cost } : best; }, null);
  if (anchor) {
    centre = { x: anchor.x, z: anchor.z };
    if (movers.length) { spots = round(anchor, movers, blocked).spots; }
  } else if (movers.length > 1) {
    const c = circle(movers, blocked); centre = { x: c.x, z: c.z }; spots = c.spots;
  } else {
    centre = movers.length ? { x: movers[0].x, z: movers[0].z } : { x: 0, z: 0 };
    spots = movers.map((m) => ({ x: m.x, z: m.z }));
  }
  // one that already stands at its place (or near enough, and nobody's way) stays where it is
  spots = spots.map((p, i) => (dist(p, movers[i]) < NEAR && blocked(movers[i].x, movers[i].z) < 1e-6 ? { x: movers[i].x, z: movers[i].z } : p));
  movers.forEach((m, i) => {
    const yaw = dist(spots[i], centre) > 0.05 ? bearing(spots[i], centre) : m.yaw || 0;
    places.set(m.id, { x: spots[i].x, z: spots[i].z, yaw });
  });
  // at a thing they turn half to it and half to each other; the user looks at whoever came
  if (anchor && movers.length) {
    const mid = { x: 0, z: 0 }; spots.forEach((p) => { mid.x += p.x / spots.length; mid.z += p.z / spots.length; });
    if (anchor.thing && movers.length > 1) {
      movers.forEach((m, i) => {
        const p = places.get(m.id); const others = { x: 0, z: 0 };
        spots.forEach((q, j) => { if (j !== i) { others.x += q.x / (spots.length - 1); others.z += q.z / (spots.length - 1); } });
        p.yaw += turned(p.yaw, bearing(p, others)) * 0.55;
      });
    }
    if (dist(mid, anchor) > 0.05) { places.get(anchor.id).yaw = bearing(anchor, mid); }
  }
  return { x: centre.x, z: centre.z, places };
}

export function facing(members) {
  const still = members.filter((m) => m.stays);
  const anchor = still.find((m) => m.user) || still[0];
  const centre = anchor ? { x: anchor.x, z: anchor.z } : median(members);
  const places = new Map();
  for (const m of members) {
    const rest = members.filter((o) => o !== m);
    const mid = { x: rest.reduce((a, o) => a + o.x, 0) / Math.max(1, rest.length), z: rest.reduce((a, o) => a + o.z, 0) / Math.max(1, rest.length) };
    const to = dist(m, centre) > 0.05 ? centre : mid; // the one in the middle looks at the others
    places.set(m.id, { x: m.x, z: m.z, yaw: rest.length && dist(m, to) > 0.05 ? bearing(m, to) : m.yaw || 0 });
  }
  return { ...centre, places };
}

/* Company ----
   Places round the user, who is out for a walk at (x, z): in rows, the pets first and nearest, each on
   the side it comes from. Nobody stands between the user and the camera (at the bearing `toward`) nor
   right behind the user, where the camera could not see them: those two ways stay open, and between
   any two neighbours the user can walk out too. members: [{id, x, z, pet}]; taken: who already stands,
   [{x, z}]; clear(x, z, r): room for a circle there; stand(x, z): one may stay there (not on a road);
   first: the first row's distance. Whoever finds no place is not in the answer. */
export const WAY_OUT = 1.7;       // m between two who stand round the user: a body gets through
const FIRST = 2.1; const ROW = 1.5; const ROWS = 9; const PET_ROW = 1.3; const PET_OUT = 1.3; // m
const TO_CAMERA = (52 * Math.PI) / 180; // half of the side left open to the camera
const LANE = 0.8;                 // m: half the way kept open straight ahead
export function company(members, { x, z, toward, taken = [], clear = () => true, stand: free = () => true, first = FIRST }) {
  const places = new Map(); const stand = taken.map((o) => ({ x: o.x, z: o.z, pet: false }));
  const apart = (pet) => (pet ? PET_OUT : WAY_OUT);
  const fits = (seat) => { // it is free, and nothing stands between it and the user (nor under the user: a bench, a car)
    if (seat.fits === undefined) {
      const n = Math.ceil(seat.r / 0.3); seat.fits = clear(seat.x, seat.z, 0.4) && free(seat.x, seat.z);
      for (let i = 0; seat.fits && i < n && (1 - i / n) * seat.r > 0.9; i++) { seat.fits = clear(seat.x + (x - seat.x) * i / n, seat.z + (z - seat.z) * i / n, 0.3); }
    }
    return seat.fits;
  };
  for (const pet of [true, false]) {
    const list = members.filter((m) => Boolean(m.pet) === pet).map((m) => ({ m, d: Math.hypot(m.x - x, m.z - z) })).sort((a, b) => a.d - b.d || (a.m.id < b.m.id ? -1 : 1));
    if (!list.length) { continue; }
    let seats = [];
    for (let row = 0; row < ROWS; row++) {
      const r = (pet ? PET_ROW + (first - FIRST) : first) + row * ROW; const n = Math.ceil((TAU * r) / 0.35);
      for (let k = 0; k < n; k++) {
        const a = turned(0, (k / n) * TAU);
        if (Math.abs(a) < TO_CAMERA || (Math.cos(a) < 0 && Math.abs(Math.sin(a)) * r < (pet ? LANE * 0.8 : LANE))) { continue; }
        const seat = { x: x + Math.sin(toward + a) * r, z: z + Math.cos(toward + a) * r, r, row };
        if (stand.every((o) => dist(o, seat) >= apart(pet || o.pet))) { seats.push(seat); }
      }
    }
    const got = [];
    for (const { m } of list) {
      for (const s of seats) { s.cost = dist(m, s) + 2.5 * s.row; }
      // the ground is looked up only where somebody would go
      let best = seats.reduce((a, s) => (a && a.cost <= s.cost ? a : s), null);
      if (best && !fits(best)) { best = seats.sort((a, b) => a.cost - b.cost).find(fits); }
      if (!best) { break; }
      got.push({ m, seat: best }); stand.push({ x: best.x, z: best.z, pet });
      seats = seats.filter((s) => s.fits !== false && dist(s, best) >= apart(pet));
    }
    for (let again = true, pass = 0; again && pass < 8; pass++) { // two whose ways cross change places
      again = false;
      for (let i = 0; i < got.length; i++) {
        for (let j = i + 1; j < got.length; j++) {
          const p = got[i]; const q = got[j];
          if (dist(p.m, q.seat) + dist(q.m, p.seat) < dist(p.m, p.seat) + dist(q.m, q.seat) - 1e-6) { [p.seat, q.seat] = [q.seat, p.seat]; again = true; }
        }
      }
    }
    got.forEach(({ m, seat }) => places.set(m.id, { x: seat.x, z: seat.z, yaw: bearing(seat, { x, z }) }));
  }
  return places;
}

/* The street ----
   street.add({id, type, reach}) → body: {home, homed, present, yaw, look() (the way it looks at home),
     gait (real-gait.js), walk (its walker), out (in a group or on its way), place (its place in the group)}; a
     thing's `reach` is its radius. `fixed`: other circles nobody walks through, [{x, z, r}].
     street.passing([{x, z}]): others about, who look after themselves: walked round like one who stands.
     street.walls(walls, road): from now on every way keeps off what stands in the town (real-walk.js
     createWalls), and whoever crosses a road minds the cars. road: {crossing, onRoad} (real-life.js streetLife).
   street.pick(ids, reduced): who is picked, in order; worked out again only when that changes.
   street.step(dt, reduced): one step of everybody who is out. street.members: the group's bodies.

   Nobody walks through anybody. A way goes round everyone who stands, also one who is about to leave
   (it is where it is until it goes), and round where the others will stand. On the way each looks
   REACH_S ahead: somebody standing in the way is walked round; of two whose ways cross, the one added
   later stops until the other has passed; one that stands waiting is walked round like anybody else,
   so no two wait for each other. Two who each want to go where the other stands, with no room to go
   round: the later one steps aside for a moment. At a road each waits beside it until the cars let it
   over, goes round a car that stands across its way, and nobody stays on ground that cars sweep.

   Out for a walk (real.js beginWalk): street.visit(user) says whom they come to, a body that moves on its
   own (drift: its way in m/s, wide: how far it keeps the others off, eye: the camera, which they walk
   round). street.invite(body, at): it joins from where it is (or from `at`, nobody looking),
   comes to its place in the company and stands there a while, turned to the user; until
   it has arrived it follows the user's present place. One left far behind stops where it is, and so does
   one the user speaks to (street.halt(body)). Then each goes about on its own: a stroll to a clear spot
   not far from the user, or over to somebody who stands (`mate`: they face each other, and `talks` says
   whose turn it is), a while there, and on. One the user has just come up to waits, and one the user
   speaks to (street.talkTo(body), null: to nobody) stays. A body's `guest`: "coming", "here" (it
   stands), "away" (on a stroll), "with" (it walks with the user: real-escort.js) or "waits".
   street.accompany(body, at) → whether it can: from now on this one walks with the user too, any number
   of them. It comes from where it is, or appears at `at` ({x, z, yaw}), or as near to it as there is
   room; called again for the same one with a new `at`, it goes on from there, as when the user is set
   down far away. One who has not joined the walk yet does so as soon as it can (body.arrives: where).
   street.hold(body, at): it goes there (from too far off it is set down there) and waits, still a
   companion, until accompany is called for it again; without `at` it waits where it is.
   street.companions() → all of them in the order they were asked, also those who wait (guest "waits").
   street.part(body): that is all for this one, and it strolls on; street.part(): for everybody, as the
   end of the walk is.
   The user's `sweep` ({x, z, w}: as far as there, w to each side) is the ground a car or bicycle takes
   as it sets off: whoever stands on it steps out of the way.
   street.homeward(body, at): it goes home from where it is (or from `at`);
   the walk is over with street.rebase(dx, dz, walking), which gives every home its new place. */
const ROOM = 0.64;       // m: a way keeps this far from the middle of whoever stands
const PASS = 0.6;        // m: two who walk keep this far apart
const CLOSE = 0.52;      // m: nearer than this to one who stands, nobody goes on
// one shut in by people who stand squeezes through: after so long (s), [a way's room, how near it goes on]
const SQUEEZE = [[4, 0.47, 0.455], [1.2, 0.54, 0.5]];
// Leave time for turning and for the last steps to slow to a standstill.
const TRIP = { accel: 5.5, brake: 5, spin: 3.4 };
const tripSpeed = metres => Math.min(5.4, Math.max(1.9, 0.5 + metres / 1.7));
const REACH_S = 1.8;     // s: how far ahead each looks
const LEAVING = 3;       // m: this near, one who is about to leave is still in the way
const LEFT_BEHIND = 25;  // m from the user: one still on its way comes no farther
const MOVED_ON = 1;      // m the user walks before the places are looked for again, FOLLOW_S apart
const FOLLOW_S = 0.5;
const ROADSIDE = 0.8;    // m: whoever stands keeps the middle this far from where cars drive
const JAM_S = 3;         // s: on the road before a car that stands there, one leaves the road
const SET_OFF = 3;       // new ways laid in one step at most
const LOST_S = 2;        // s until one who found no way tries again
const LOOKS = 4.5;       // m: whoever stands this near the user looks at the user
const CALLED = 2.4;      // m: one the user comes up to this near waits
const VISIT = 0.4;       // share of the strolls that lead to somebody
const TURN_S = 5;        // s: two who talk take turns
const NEXT_TO = 1.9;     // m: near enough to talk while they wait

// Choose a foothold in camera metres (x to the right, d forward). A
// difference in x / d keeps faces apart on screen even at different depths.
export function squareSpot({ cap, wide, preferred, depth, radius, homes, clear }) {
  let best = Infinity, spot = null;
  // After the first rows, use the rest of the square too. Keep the search
  // for empty space bounded on a large square with a dense web.
  const front = Math.min(cap, 18);
  for (let d = Math.min(5.45, cap * 0.67); d < front; d += 0.32) {
    if (d > depth + best) { break; }
    for (let x = -d * wide; x <= d * wide; x += 0.24) {
      if (x * x + d * d > cap * cap) { continue; }
      const slope = x / d;
      let cost = Math.abs(slope - preferred) * 3 + Math.abs(d - depth);
      for (const other of homes.values()) {
        if (cost >= best) { break; }
        const gap = radius + other.radius + 0.23;
        if ((x - other.x) ** 2 + (d - other.d) ** 2 < gap ** 2) { cost = Infinity; break; }
        // A tighter squeeze costs more than sharing the gap on both sides.
        const squeeze = Math.max(0, 0.166 - Math.abs(slope - other.slope));
        cost += squeeze * (75 + 600 * squeeze);
      }
      if (cost >= best || !clear(x, d, radius)) { continue; }
      best = cost;
      spot = { x, d, slope, radius };
    }
  }
  if (spot) { return spot; }
  // A building can fill the view. Look around the eye, then farther out.
  // A clear point must also have room for this person.
  const rings = [];
  for (let r = Math.min(6, cap); r >= 1.5; r -= 0.5) { rings.push(r); }
  for (let r = 6.5; r <= cap; r += 0.5) { rings.push(r); }
  for (const r of rings) {
    const count = Math.max(96, Math.ceil(TAU * r / 0.5));
    for (let k = 0; k < count; k++) {
      const angle = Math.ceil(k / 2) * TAU / count * (k % 2 ? 1 : -1);
      const x = r * Math.sin(angle), d = r * Math.cos(angle);
      if (!clear(x, d, radius)) { continue; }
      let gap = Infinity;
      for (const o of homes.values()) { gap = Math.min(gap, Math.hypot(x - o.x, d - o.d) - o.radius); }
      if (gap >= radius) { return { x, d, radius, slope: d > 0 ? x / d : Infinity }; }
    }
  }
  return spot;
}

export function createStreet({ fixed = [], clear = null } = {}) {
  const bodies = []; const byId = new Map(); let key = ""; let members = [];
  let passers = []; let walls = null; let road = null; let host = null; let aimed = null; let since = 0; // whom the guests come to, and where that was when they last looked
  let clock = 0; let heard = null; let seed = 1; // heard: whom the user speaks to
  let was = null; // where the user was a step ago
  const party = createParty(); let asked = []; // asked: who comes along, also those who wait
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const living = (b) => b.type === "person" || b.type === "pet" || b.type === "user";
  const stays = (b) => b.fixed || (b.type !== "person" && b.type !== "pet");
  const spot = (b) => (b.out ? b.walk : b.home);
  const there = (b) => b.present && b.homed;
  const bound = (b) => b.aside || b.place || b.home; // where it stands, or is going
  const walks = (b) => b.out && !party.has(b) && (b.walk.phase === "walk" || b.walk.phase === "stop") && !b.walk.held;
  const radius = (b, room) => (living(b) ? Math.max(room, b.wide) : b.reach + room * 0.5);
  const go = (b, place) => b.walk.go(place, () => circles(b), walls);
  const offRoad = (x, z) => !road || !road.onRoad(x, z, ROADSIDE);
  const room = (x, z, r) => (walls ? walls.open(x, z, r) : !clear || clear(x, z, r));
  function add(body) {
    const b = { home: { x: 0, z: 0 }, homed: false, present: true, yaw: 0, look: () => 0, gait: gaitOf([evenStride(1.1, 1.2)]), reach: 0, ...body, walk: createWalker(), out: false, place: null, rest: 0, hold: 0, shut: 0, tight: null, aside: null,
      wide: 0, drift: null, sweep: null, yields: false, guest: null, trip: null, seat: null, far: 0, lost: 0,
      pause: 0, near: false, fresh: false, mate: null, talks: false,
      seen: null, cars: null, jam: 0, arrives: null, placed: false, post: null, glance: 0 };
    bodies.push(b); byId.set(b.id, b);
    return b;
  }
  // whoever is in the way of `me`, as it lays its way now
  function circles(me) {
    const list = [...fixed]; const at = spot(me);
    if (host?.eye) { list.push(host.eye); }
    if (me.cars) { list.push(...me.cars); }
    for (const p of passers) { list.push({ x: p.x, z: p.z, r: ROOM }); }
    for (const o of bodies) {
      if (o === me || !there(o) || (me.yields && o === host)) { continue; }
      const p = spot(o); const r = radius(o, me.tight ? me.tight[1] : ROOM);
      if (!o.out || o.walk.phase === "stand") { list.push({ x: p.x, z: p.z, r }); continue; }
      const to = bound(o); list.push({ x: to.x, z: to.z, r });
      if (!walks(o) && dist(p, at) < LEAVING) { list.push({ x: p.x, z: p.z, r }); }
    }
    return list;
  }
  // where it will be in the next moments, worked out once until it takes its next step
  function ahead(o, k) {
    const t = k * 0.12;
    if (o.drift) { const p = spot(o); return { x: p.x + o.drift.x * t, z: p.z + o.drift.z * t }; }
    o.seen ??= []; return (o.seen[k] ??= o.walk.ahead(Math.max(o.walk.v, 0.5) * t));
  }
  // → {pace: 0..1 of its speed, round: somebody who stands is in the way}
  function heed(me, i, dt) {
    const w = me.walk; const out = { pace: 1, round: false, by: null, most: Infinity };
    if (!walks(me) && !w.held) { return out; }
    const v = Math.max(w.v, 0.7);
    const stop = w.v * w.v / (me.trip ? 2 * TRIP.brake : 4.2) + 0.25;
    const mine = []; for (let t = 0; t <= REACH_S; t += 0.12) { mine.push(w.ahead(v * t)); }
    const end = bound(me);
    const step = Math.max(1, w.v + TRIP.accel * dt) * dt + 0.005;
    const space = me.tight ? me.tight[2] : CLOSE;
    bodies.forEach((o, j) => {
      if (o === me || !there(o) || (me.yields && o === host)) { return; }
      const p = spot(o); const now = dist(p, w);
      const closing = o.drift ? Math.hypot(o.drift.x, o.drift.z) * REACH_S : o.walk.v;
      if (now > Math.max(5, v + closing) + o.reach) { return; }
      const moving = walks(o) || Boolean(o.drift);
      // They step in turn. Even if the other stops or changes course this frame,
      // leave room for their body before taking a full running stride.
      if (me.trip && now < step + space && dist(w.on(step), p) < Math.min(now, space)) {
        out.most = Math.min(out.most, Math.max(0, now - space));
        out.by = o.id; out.round = true; out.pace = 0;
        return;
      }
      // never asked for more room than it has now, or than there is at its own place (if the other stays there)
      const here = !o.out || (dist(bound(o), p) < 0.05 && !(o.guest === "coming" && o.seat));
      const margin = moving ? Math.max(o.wide, PASS) + (w.held ? 0.1 : 0) :
        living(o) ? Math.max(o.wide, space) : o.reach + 0.15;
      const room = Math.min(margin, now - 0.02, here ? dist(p, end) - 0.02 : Infinity);
      for (let k = 1; k < mine.length; k++) {
        const t = k * 0.12; const q = moving ? ahead(o, k) : p;
        if (dist(q, mine[k]) >= room) { continue; }
        const far = v * t; out.by = o.id;
        if (!moving) { out.round = true; out.pace = far < stop + 0.1 ? 0 : far < stop + 0.6 ? Math.min(out.pace, 0.5) : out.pace; } else if (j < i || o.drift || far < stop + 0.1) { out.pace = far < stop + 0.7 ? 0 : Math.min(out.pace, 0.4); }
        break;
      }
    });
    for (const p of passers) {
      const now = dist(p, w); if (now > 4) { continue; }
      const k = mine.findIndex((q, i) => i && dist(p, q) < Math.min(CLOSE, now - 0.02)); if (k < 0) { continue; }
      out.round = true; if (v * k * 0.12 < stop + 0.1) { out.pace = 0; }
    }
    return out;
  }
  // How far it may go before it has to wait for a car (m). One that stands across the way is gone round;
  // whoever finds no way round it leaves the road.
  function minding(b, dt) {
    const w = b.walk; b.cars = null;
    if (!road || !w.moving) { b.jam = 0; return Infinity; }
    const speed = b.trip?.speed ?? b.gait.natural * 1.06;
    const { metres, why, around, aside: beside } = road.crossing(b, w.on, { speed, v: w.v });
    b.cars = around;
    if (why === "car" && metres < 1.5) {
      b.jam += dt;
      const to = b.jam > JAM_S && beside && !b.aside ? alone(b, beside) ? beside : aside(b, b) : null;
      if (to) { b.jam = 0; b.aside = { x: to.x, z: to.z, left: 1.5 }; go(b, to); } else if (b.rest <= 0) { w.again(); b.rest = 1.2; }
    } else if (w.v > 0.3) { b.jam = 0; }
    return metres;
  }
  function setOut(b) {
    if (b.out) { return; }
    b.walk.put(b.home.x, b.home.z); b.walk.yaw = b.yaw; b.walk.spin = 0; b.out = true; b.rest = 0; b.shut = 0; b.tight = null; b.aside = null;
  }
  function sendHome(b) { go(b, { x: b.home.x, z: b.home.z, yaw: b.look() }); }
  // nobody else stands at p or is on the way there
  const alone = (b, p) => !bodies.some((q) => q !== b && there(q) && Math.min(dist(spot(q), p), dist(bound(q), p)) < radius(q, 0.75));
  const offWay = (p, a, b) => { // how far p is from the way from a to b
    const t = Math.min(1, Math.max(0, ((p.x - a.x) * (b.x - a.x) + (p.z - a.z) * (b.z - a.z)) / Math.max(1e-6, dist(a, b) ** 2)));
    return Math.hypot(p.x - a.x - (b.x - a.x) * t, p.z - a.z - (b.z - a.z) * t);
  };
  // a clear spot near b, `free` m off the way of `o`
  function aside(b, o, to = bound(o), free = 0.8) {
    const me = spot(b); const it = spot(o); let best = null;
    for (let far = 0.5; far < 2.8 && !best; far += 0.25) {
      for (let k = 0; k < 16; k++) {
        const p = { x: me.x + Math.sin((k / 16) * TAU) * far, z: me.z + Math.cos((k / 16) * TAU) * far };
        const off = offWay(p, it, to);
        if (off < free || fixed.some((f) => dist(f, p) < f.r) || !room(p.x, p.z, 0.4) || !offRoad(p.x, p.z)) { continue; }
        if (!alone(b, p)) { continue; }
        if (!best || off > best.off) { best = { ...p, off }; }
      }
    }
    return best;
  }
  function pick(ids, reduced = false) {
    const now = ids.map((id) => byId.get(id)).filter((b) => b && there(b));
    // (one that stays and drifts with the time takes its group along, half a metre at a time)
    const k = (reduced ? "r" : "") + now.map((b) => b.id + (stays(b) ? `@${Math.round(b.home.x * 2)},${Math.round(b.home.z * 2)}` : "")).join("|");
    if (k === key) { return; }
    key = k; members = now.length > 1 ? now : [];
    const list = members.map((b) => ({ id: b.id, x: spot(b).x, z: spot(b).z, yaw: b.out ? b.walk.yaw : b.yaw, stays: stays(b), user: b.type === "user", thing: !living(b), pet: b.type === "pet", r: living(b) ? 0 : b.reach }));
    const withUser = members.some((b) => b.type === "user"); // they gather round the user, so a picked thing is in the way like any other
    const others = bodies.filter((b) => there(b) && !(members.includes(b) && (living(b) || !withUser))).map((b) => ({ ...b.home, r: radius(b, 0.75) })).concat(fixed);
    const blocked = (x, z) => !room(x, z, 0.4) || !offRoad(x, z) ? 10 : others.reduce((a, o) => a + Math.max(0, o.r - Math.hypot(x - o.x, z - o.z)), 0);
    let { places } = reduced ? facing(list) : gather(list, { blocked });
    if (clear && [...places.values()].some((p) => !clear(p.x, p.z, 0.4))) { places = facing(list).places; }
    for (const b of bodies) { b.place = members.includes(b) ? places.get(b.id) : null; }
    for (const b of bodies) {
      if (!living(b) || !there(b)) { continue; }
      b.aside = null;
      b.trip = null;
      if (b.place) { setOut(b); go(b, b.place); } else if (b.out) { sendHome(b); }
    }
  }
  /* the company of somebody out for a walk */
  function startTrip(b, at) {
    if (at) {
      b.walk.put(at.x, at.z); b.walk.yaw = at.yaw; b.walk.spin = 0; b.out = true;
    } else { setOut(b); }
    b.walk.goal().yaw = b.walk.yaw;
    Object.assign(b, {
      trip: { ...TRIP }, yaw: b.walk.yaw, place: null, aside: null, tight: null,
      shut: 0, rest: 0, lost: 0, hold: 0, jam: 0,
    });
  }
  function stay(b) { // where it can stop without a jolt
    const w = b.walk;
    const at = w.v > 0.05 ? w.ahead(w.v * w.v / (2 * TRIP.brake) + 0.05) : w;
    b.guest = "here"; b.seat = null; b.aside = null; b.yields = false;
    b.place = { x: at.x, z: at.z, yaw: bearing(at, host.home) };
    go(b, b.place);
  }
  function aim(who) { // places for these; the others keep theirs
    let list = who.map((b) => ({ id: b.id, x: b.walk.x, z: b.walk.z, pet: b.type === "pet" })); let places;
    const taken = bodies.filter((b) => b !== host && there(b) && !who.includes(b)).map((b) => b.seat || (b.out ? bound(b) : b.home));
    for (let k = 0; k < 3; k++) { // whoever finds none stays where it is, so nobody else is sent there
      places = company(list, { ...host.home, toward: host.toward || 0, taken, clear: room, stand: offRoad, first: Math.max(FIRST, host.wide + 1.2) });
      const rest = list.filter((m) => !places.has(m.id));
      if (!rest.length) { break; }
      taken.push(...rest); list = list.filter((m) => places.has(m.id));
    }
    for (const b of who) { b.seat = places.get(b.id) || null; b.aim = Boolean(b.seat); }
  }
  function unpair(b) { // two who stood together, no longer
    const { mate } = b;
    b.mate = null; b.talks = false;
    if (mate?.mate === b) { mate.mate = null; mate.talks = false; mate.pause = Math.min(mate.pause, 1 + rand() * 3); }
  }
  function stroll(b) {
    const w = b.walk; const pet = b.type === "pet";
    unpair(b); b.pause = 2; b.fresh = b.yields = false; // no clear spot: another look then
    const free = (o) => o !== b && o !== heard && o.type === "person" && o.guest === "here" && !o.mate && !o.walk.moving;
    const others = pet || rand() > VISIT ? [] : bodies.filter((o) => free(o) && dist(o.walk, w) < LEFT_BEHIND);
    const mate = others[Math.floor(rand() * others.length)];
    // a user who has gone far is not run after
    const about = dist(w, host.home) < 2 * LEFT_BEHIND ? host.home : w;
    for (let i = 0; i < 16; i++) {
      const by = mate && i < 9 ? mate.walk : about;
      const far = by !== about ? NEIGHBOURS : pet ? 2 + rand() * 6 : 3.5 + rand() * 12;
      const a = by !== about ? bearing(by, w) + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 0.4 : rand() * TAU;
      const p = { x: by.x + Math.sin(a) * far, z: by.z + Math.cos(a) * far };
      if ((by === about && (dist(p, w) < 2.5 || dist(p, w) > LEFT_BEHIND)) || !alone(b, p) || !room(p.x, p.z, 0.45) || !offRoad(p.x, p.z)
        || fixed.some((f) => dist(f, p) < f.r) || passers.some((o) => dist(o, p) < ROOM) || (host.eye && offWay(p, host.eye, host.home) < 1.6)) { continue; }
      if (by !== about) { b.mate = mate; mate.pause = Math.max(mate.pause, 4 + dist(p, w)); }
      Object.assign(b, { guest: "away", place: { ...p }, seat: null, trip: null, shut: 0, tight: null });
      go(b, b.place);
      return;
    }
  }
  // The user's car stops for whoever stands before it, and they wait for the user: one of the two has to
  // go. Straight aside, past the front of the car and not in a wide curve round it.
  function giveWay(reduced) {
    const { home, sweep } = host;
    if (!sweep) { return; }
    const on = (p) => offWay(p, home, sweep) < sweep.w;
    for (const b of bodies) {
      if (!b.guest || party.has(b) || !there(b) || b.walk.v > 0.1 || !on(b.walk) || (b.walk.moving && b.shut < 0.5 && !on(bound(b)))) { continue; }
      const p = aside(b, host, sweep, sweep.w + 0.25);
      if (!p) { continue; }
      unpair(b);
      if (waits(b)) { settle(b, { x: p.x, z: p.z, yaw: b.walk.yaw }, reduced); continue; }
      Object.assign(b, { guest: "away", place: { x: p.x, z: p.z }, seat: null, aside: null, trip: null, shut: 0, tight: null, yields: true });
      if (reduced) { b.walk.put(p.x, p.z); b.guest = "here"; } else { go(b, b.place); }
    }
  }
  // once they have come, each goes about on its own; one new way in a step
  function goAbout(dt) {
    let off = false;
    clock += dt;
    for (const b of bodies) {
      if ((b.guest !== "here" && b.guest !== "away") || !there(b)) { continue; }
      const near = dist(b.walk, host.home) < CALLED;
      if (near && !b.near) { b.pause = Math.max(b.pause, 4); }
      b.near = near;
      if (b === heard) {
        unpair(b); b.pause = 4;
        if (b.guest === "away") { stay(b); }
      } else if (b.guest === "away") {
        if (b.aside) { continue; }
        if (b.walk.lost || b.shut > 5) { unpair(b); stay(b); b.pause = 1 + rand() * 2; } else if (!b.walk.moving && dist(b.walk, b.place) < 0.02) {
          const { mate } = b;
          b.guest = "here"; b.yields = false; b.pause = b.type === "pet" ? 1 + rand() * 4 : 3 + rand() * 7;
          if (mate?.guest === "here" && !mate.mate && !mate.walk.moving && dist(mate.walk, b.walk) < 2) {
            mate.mate = b; b.pause = 2 * TURN_S + rand() * 8; mate.pause = b.pause + 2;
          } else { b.mate = null; }
        }
      } else {
        b.pause -= dt;
        if (b.pause <= 0 && !off && !b.walk.moving) { off = true; stroll(b); }
      }
    }
    for (const b of bodies) {
      b.talks = Boolean(b.mate?.mate === b) && Math.floor(clock / TURN_S) % 2 === Number(bodies.indexOf(b) < bodies.indexOf(b.mate));
    }
  }
  /* those who come along */
  const waits = (b) => b.guest === "waits";
  function accompany(b, at = null) {
    if (!(host && b && b !== host && there(b) && living(b))) { return false; }
    if (!party.has(b)) {
      if (!asked.includes(b)) { asked.push(b); }
      unpair(b);
      Object.assign(b, { guest: "with", trip: null, seat: null, aside: null, shut: 0, tight: null, arrives: null });
      party.take(b);
    }
    if (at && b.out) { party.put(b, beside(b, at)); b.placed = true; } else if (at) { b.arrives = at; }
    return true;
  }
  function hold(b, at = null) {
    if (!asked.includes(b) && !accompany(b)) { return false; }
    const to = at || b.arrives || { x: spot(b).x, z: spot(b).z, yaw: b.walk.yaw };
    party.drop(b); unpair(b);
    Object.assign(b, { guest: "waits", pause: 2 + rand() * 6, aside: null, arrives: null, glance: 0 });
    if (b.out) { settle(b, to); } else { b.arrives = to; }
    return true;
  }
  function settle(b, at, now = false) { // it goes to where it waits, or is there at once
    if (now || dist(b.walk, at) > LEFT_BEHIND) { startTrip(b, at); b.placed = true; }
    Object.assign(b, { trip: { ...TRIP }, post: at, place: { ...at } });
    go(b, b.place);
  }
  // The place nearest to `at` where nobody stands yet.
  function beside(b, at) {
    const taken = bodies.filter((o) => o !== b && there(o) && dist(spot(o), at) < 5).map(spot);
    for (const r of [0, 0.85, 1.3, 1.8, 2.4]) {
      for (let k = 0; k < (r ? 12 : 1); k++) {
        const a = at.yaw + (k % 2 ? 1 : -1) * Math.ceil(k / 2) * (TAU / 12);
        const p = { x: at.x + Math.sin(a) * r, z: at.z + Math.cos(a) * r, yaw: at.yaw };
        if (taken.every((o) => dist(o, p) > 0.8) && (!r || (room(p.x, p.z, 0.36) && offRoad(p.x, p.z) && (!walls || walls.lane(at, p))))) { return p; }
      }
    }
    return at;
  }
  function leave(b) {
    if (!asked.includes(b)) { return; }
    asked = asked.filter((o) => o !== b);
    party.drop(b); unpair(b);
    if (b.out) { // it strolls on
      stay(b); Object.assign(b, { trip: { ...TRIP }, near: true, fresh: false, pause: 1.5 + rand() * 2 });
    } else { b.guest = b.arrives = null; } // it had not come yet: it does as the others do
  }
  function forsake() { asked = []; party.reset(); }
  // Those who stand and wait look about, and talk to a neighbour for a while.
  function linger(dt) {
    const still = (b) => b.out && there(b) && b.walk.v < 0.05 && b !== heard
      && (waits(b) ? dist(b.walk, b.place) < 0.1 : !host.drift && party.crowd(b));
    const idle = asked.filter(still);
    for (const b of asked) {
      if (b.mate && !(idle.includes(b) && idle.includes(b.mate))) { unpair(b); }
    }
    for (const b of idle) {
      b.pause -= dt;
      if (b.pause > 0) { continue; }
      if (b.mate) { unpair(b); b.pause = 4 + rand() * 8; continue; }
      const mate = b.type === "person" && idle.find((o) => o !== b && o.type === "person" && !o.mate && dist(o.walk, b.walk) < NEXT_TO);
      if (mate) {
        b.mate = mate; mate.mate = b; b.pause = 2 * TURN_S + rand() * 8; mate.pause = b.pause + 2;
      } else { b.pause = 5 + rand() * 7; b.glance = (rand() - 0.5) * 1.6; }
    }
    for (const b of asked) {
      if (!waits(b) || !b.out || b.walk.phase !== "stand") { continue; }
      const to = b === heard ? host.home : b.mate?.walk;
      b.place.yaw = b.walk.goal().yaw = to ? bearing(b.walk, to) : (b.post.yaw ?? b.walk.yaw) + b.glance;
    }
  }
  let seen = []; // everybody but the user, as those who come along see them
  function leadParty(dt) {
    const at = host.home;
    if (was && dist(was, at) > LEFT_BEHIND) { // the user is elsewhere: who was on the way to wait is there
      for (const b of asked) { if (waits(b) && b.out && b.walk.moving) { settle(b, b.post, true); } }
    }
    seen = bodies.filter((o) => o !== host && there(o)).map((o) => {
      const { x, z } = spot(o); const v = o.out && o.walk.walking ? o.walk.v : 0;
      return { o, at: { x, z, vx: o.drift?.x ?? Math.sin(o.walk.yaw) * v, vz: o.drift?.z ?? Math.cos(o.walk.yaw) * v } };
    });
    const near = (p) => dist(p, at) < 16;
    const others = seen.filter(({ o, at: p }) => !party.has(o) && near(p)).map((e) => e.at);
    party.lead(dt, { host, walls, road, others: [...others, ...passers.filter(near), ...fixed.filter(near)] });
  }
  function walkAlong(b, dt, reduced) {
    const near = (p) => dist(p, b.walk) < 9; const others = [];
    for (const { o, at } of seen) {
      if (o === b) { continue; }
      const { x, z } = spot(o); at.x = x; at.z = z;
      if (near(at)) { others.push(at); }
    }
    for (const p of passers) { if (near(p)) { others.push(p); } }
    for (const f of fixed) { if (near(f)) { others.push(f); } }
    party.step(b, dt, { host, walls, road, others, talking: b === heard, reduced });
  }
  function visitors(dt, reduced) {
    let sought = false;
    const at = host.home; const coming = bodies.filter((b) => b.guest === "coming" && there(b));
    if (reduced && coming.length) { // nobody walks: at their places at once
      aim(coming);
      for (const b of coming) { b.guest = "here"; if (b.seat) { b.place = b.seat; b.walk.put(b.seat.x, b.seat.z); } }
      coming.length = 0;
    }
    since += dt;
    if (dist(at, aimed) > MOVED_ON && since > FOLLOW_S) {
      since = 0; aimed = { x: at.x, z: at.z };
      // one spoken to on the road does not stay there
      for (const b of bodies) { if (b.guest === "here" && dist(b.walk, at) > 3 && !offRoad(b.walk.x, b.walk.z)) { b.guest = "coming"; b.yields = false; coming.push(b); } }
      if (coming.length) { aim(coming); sought = true; }
    } else { const fresh = coming.filter((b) => b.seat === undefined); if (fresh.length) { aim(fresh); sought = true; } }
    let laid = sought ? SET_OFF : 0; // places in one step, the ways to them from the next on
    for (const b of coming) {
      const far = dist(b.walk, at);
      // The user has gone on. A way round houses may lead farther off at first too: that one still comes.
      if (far > LEFT_BEHIND && far > b.far + 4 && far > dist(b.walk, b.called) + 4 && offRoad(b.walk.x, b.walk.z)) { stay(b); continue; }
      if (b.aside) { continue; }
      if (b.aim && laid < SET_OFF) { laid += 1; b.aim = false; b.place = b.seat; go(b, b.place); }
      else if (b.seat && b.place === b.seat && !b.walk.moving && dist(b.walk, b.place) < 0.02) { b.guest = "here"; }
    }
    giveWay(reduced);
    if (!reduced) { goAbout(dt); }
    for (const b of bodies) { // whoever has come looks at the user, later only nearby, or at whom it talks to
      if (!b.guest || b.guest === "with" || waits(b) || b.walk.moving) { continue; }
      const to = b.mate?.mate === b ? b.mate.walk : b.fresh || dist(b.walk, at) < LOOKS ? at : null;
      if (to && dist(b.walk, to) > 0.3) { b.place.yaw = b.walk.goal().yaw = bearing(b.walk, to); }
    }
  }
  function stepOne(b, i, dt, reduced) {
    const w = b.walk; const { home } = b; const off = dist(home, w);
    if (b.aside && !reduced) { // out of the other's way: then on again
      b.aside.left -= w.moving ? dt * 0.3 : dt;
      if (b.aside.left <= 0) { b.aside = null; if (b.place) { go(b, b.place); } else { sendHome(b); } }
    } else if (w.lost && !reduced) { // no way there from here: another try after a while
      b.lost += dt; if (b.lost > LOST_S) { b.lost = 0; if (b.place) { go(b, b.place); } else { sendHome(b); } }
    } else if (!b.place && !reduced) { // on its way home, which may move with the time
      if (w.moving ? dist(home, w.goal()) > 0.15 : off > 0.15) { sendHome(b); } else if (!w.moving && off > 0) { const k = Math.min(1, dt * 3 + (off < 0.004 ? 1 : 0)); w.put(w.x + (home.x - w.x) * k, w.z + (home.z - w.z) * k); } else if (!w.moving) { w.goal().yaw = b.look(); }
    } else if ((b.type === "user" || !b.place) && off > 1e-4) { w.put(home.x, home.z); }
    if (b.trip && w.moving) {
      // Visitors gather at a stop. They don't race after a moving player.
      b.trip.speed = host?.drift ? b.gait.natural * 1.1 : tripSpeed(w.way()?.length ?? off);
    }
    const h = heed(b, i, dt); b.by = h.by;
    b.rest -= dt; b.hold -= dt;
    if (h.pace <= 0) { b.hold = 0.3; } else if (b.hold > 0) { h.pace = 0; } // stopped for somebody: not off again at once
    if (h.round && w.v < 0.05) { b.shut += dt; b.tight = SQUEEZE.find(([after]) => b.shut > after) || b.tight; } else if (w.v > 0.3) { b.shut = Math.max(0, b.shut - dt); if (!b.shut) { b.tight = null; } }
    if (h.round && b.rest <= 0) { w.again(); b.rest = 0.6; }
    const most = reduced ? Infinity : Math.min(h.most, minding(b, dt));
    const brake = b.trip ? TRIP.brake : 1.5;
    const pace = Math.sqrt(2 * brake * Math.max(0, most - 0.05)) /
      (b.trip?.speed ?? b.gait.natural * 1.22);
    w.step(dt, {
      gait: b.gait, motion: b.trip ?? undefined, most, reduced,
      yieldTo: Math.min(h.pace, pace < 0.05 ? 0 : pace),
    });
    b.yaw = w.yaw; b.seen = null;
    if (!b.place && !w.lost && !w.moving && w.off() < 0.03 &&
        w.legs.weight < 0.01 && dist(home, w) < 0.005) {
      b.out = false; b.trip = null; w.legs.rest();
    }
  }
  // two of a group in each other's way: the places are given out again from where everybody stands now
  function untangle() {
    bodies.forEach((b, i) => {
      const o = b.out && b.shut > 2 && !b.aside ? byId.get(b.by) : null;
      if (!o || o.shut < 1 || o.aside || bodies.indexOf(o) > i || dist(spot(o), bound(o)) < 0.05) { return; }
      const p = aside(b, o);
      if (p) { b.aside = { x: p.x, z: p.z, left: 2.5 }; b.shut = 0; go(b, p); }
    });
    if (members.some((b) => b.place && b.shut > 2.5)) { key = ""; members.forEach((b) => { b.shut = 0; }); }
  }
  return {
    add, pick, bodies, spot,
    walls(by, roads = null) { walls = by; road = roads; },
    passing(list) { passers = list; },
    visit(user) {
      forsake(); was = null;
      key = ""; members = []; host = user; aimed = { x: user.home.x, z: user.home.z }; since = 0;
      heard = null; seed = 1 + Math.abs(Math.round(user.home.x * 100) * 31 + Math.round(user.home.z * 100)) % 99991;
      for (const b of bodies) { b.place = b.aside = b.guest = b.mate = b.arrives = null; b.talks = false; if (b === user) { b.out = false; } }
    },
    invite(b, at = null) {
      if (party.has(b)) {
        setOut(b); party.put(b, b.arrives ? beside(b, b.arrives) : at ?? { x: b.walk.x, z: b.walk.z, yaw: b.walk.yaw });
        b.arrives = null; b.placed = true;
        return;
      }
      if (waits(b)) {
        const to = b.arrives ?? b.post; b.arrives = null;
        setOut(b); settle(b, to, Boolean(at));
        return;
      }
      startTrip(b, at);
      const { x, z } = b.walk.moving ? b.walk.goal() : b.walk;
      unpair(b);
      b.guest = "coming"; b.seat = undefined; b.aim = false; b.pause = 4 + rand() * 6; b.near = b.fresh = true;
      b.far = dist(b.walk, host.home); b.called = { x: host.home.x, z: host.home.z }; b.place = { x, z, yaw: b.walk.yaw };
    },
    halt(b) { if (host && (b.guest === "coming" || b.guest === "away")) { stay(b); } },
    talkTo(b) { heard = b; },
    companions: () => [...asked], accompany, hold,
    part(b = null) { for (const o of b ? [b] : [...asked]) { leave(o); } },
    // Reopen at the new homes without any routes or meeting places left over from the previous square
    // position. Whoever is in `walking` goes there from where it is, the others stand there at once.
    rebase(dx, dz, walking = []) {
      forsake();
      key = ""; members = []; host = heard = null;
      for (const b of bodies) {
        if (b.homed) { b.home.x += dx; b.home.z += dz; }
        b.place = b.aside = b.guest = b.seat = b.drift = b.sweep = b.mate = b.arrives = null; b.wide = 0; b.talks = false;
        if (b.out && !walking.includes(b)) {
          b.walk.put(b.home.x, b.home.z); b.out = false; b.trip = null;
        }
      }
    },
    homeward: startTrip,
    get members() { return members; },
    step(dt, reduced = false) {
      walls?.refill();
      for (const b of bodies) { b.seen = null; }
      if (host) { visitors(dt, reduced); }
      for (const b of asked.filter((o) => !o.present)) { // gone from the moment
        asked = asked.filter((o) => o !== b);
        party.drop(b); unpair(b); b.guest = null;
      }
      if (host && asked.length) {
        if (!reduced) { linger(dt); }
        leadParty(dt);
      }
      was = host && { x: host.home.x, z: host.home.z };
      bodies.forEach((b, i) => {
        if (!b.out) { return; }
        if (host && party.has(b)) { walkAlong(b, dt, reduced); return; }
        if (!b.present) { b.out = false; b.place = null; b.walk.legs.rest(); return; } // gone from the moment: back on its spot
        stepOne(b, i, dt, reduced);
      });
      if (!reduced) { untangle(); }
    },
  };
}

/* Greetings ----
   greetings.step(t, group) → [{id, to, answer}]: the hellos due now. group: [{id, type: "person" |
   "pet" | "user" | other, here}], in the order they were picked; `here`: it stands at its place, turned
   to the others. Nobody greets alone. The first who meet greet one after the other, the next a beat
   after the one before (`answer`); one who joins, or is still on its way then, greets when it arrives and one of the group
   answers: one who has not spoken for the longest time, the user only when nobody else is there.
   Whoever has said hello stays quiet until it leaves the group and comes back.
   greetings.speaker(t, group) → the id of who talks now (they take turns, once the hellos are said). */
const BEAT = 1.7;        // s from one hello to the answer: the longest line is a little longer
const WAIT = 4;          // s: an answer later than this is not given any more
const TALK = 6.5;        // s before another takes over
export function createGreetings() {
  const greeted = new Set(); const spoke = new Map();
  let queue = []; let next = 0; let quiet = 0; let talker = null; let until = 0; // who talks, and until when
  const living = (g) => g.type === "person" || g.type === "pet" || g.type === "user";
  return {
    step(t, group) {
      const ids = new Set(group.map((g) => g.id));
      for (const id of greeted) { if (!ids.has(id)) { greeted.delete(id); } }
      queue = queue.filter((q) => ids.has(q.id) && ids.has(q.to));
      const alive = group.filter(living);
      if (alive.length < 2) { greeted.clear(); queue = []; return []; }
      const there = alive.filter((g) => g.here); // one still on its way greets when it comes
      if (!queue.length && there.length > 1) {
        const fresh = there.filter((g) => g.type !== "user" && !greeted.has(g.id));
        if (fresh.length) {
          const old = there.filter((g) => !fresh.includes(g)).sort((a, b) => (a.type === "user" ? 1 : 0) - (b.type === "user" ? 1 : 0) || (spoke.get(a.id) ?? -1e9) - (spoke.get(b.id) ?? -1e9));
          const row = fresh.length > 1 ? fresh : [fresh[0], old[0]];
          queue = row.map((g, i) => ({ id: g.id, to: row[i ? i - 1 : 1].id, answer: i > 0 }));
          fresh.forEach((g) => greeted.add(g.id));
          next = Math.max(next, t + 0.15);
        }
      }
      if (!queue.length || t < next) { return []; }
      if (!group.find((g) => g.id === queue[0].id).here) { // on its feet again (the circle opens for another): it says it when it stands
        if (t > next + WAIT) { queue.shift(); }
        return [];
      }
      const said = queue.shift();
      spoke.set(said.id, t); next = t + BEAT; quiet = t + BEAT + 0.6;
      return [said];
    },
    speaker(t, group) {
      const here = group.filter((g) => g.here && (g.type === "person" || g.type === "user"));
      if (queue.length || t < quiet || group.filter((g) => g.here && living(g)).length < 2 || !here.length || here.some((g) => g.type !== "user" && !greeted.has(g.id))) { until = 0; return null; }
      const now = here.findIndex((g) => g.id === talker);
      if (now < 0 || t >= until) { talker = here[(now + 1) % here.length].id; until = t + TALK; } // the next in the row
      return talker;
    },
  };
}
