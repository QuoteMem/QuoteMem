/* A stopped car with somebody at the wheel is asked for before anybody gets in: the user
   opens the door, steps back and says a few words, the driver gets out and walks off, and
   the door stands open for the user. All places are in district metres. */
import { boardingSpot, opening } from "./real-boarding.js";
import { CAR } from "./real-cars.js";
import { angleTo } from "./real-walk.js";

const { min, max, abs, hypot, atan2, sin, cos } = Math;
const gap = (a, b) => hypot(b.x - a.x, b.z - a.z);
const PULL = 0.34;        // of a transfer: the door is wide open, the hand is off it
const AJAR = 0.13;        // where a transfer begins when the door stands open already
const WORDS = [0.55, 1.2]; // s: the question, then the answer
const COMING = 4;         // s at most to wait for the driver's figure to load
const CLEAR = 0.82;       // m: the driver is far enough from the door
const LEAVING = 4;        // s at most until the user takes the seat anyway
const BACK = 1.9;         // m/s, a few steps back
const ASIDE = 0.75;       // rad, from straight at the car

// Beside the open door first, where the two see each other; else behind the doorway.
// Ahead of the back edge of the door, and out from the side of the car.
const BESIDE = [[0.22, 1.28], [-0.12, 1.36], [-0.55, 1.42], [-1.2, 0.9], [-1.42, 0.4], [-1.75, 0.4]];

export const place = (o, x, z) => {
  const c = cos(o.yaw), s = sin(o.yaw);
  return { x: o.x + x * c + z * s, z: o.z - x * s + z * c };
};

function besideDoor(city, o, p, free) {
  for (const [x, out] of BESIDE) {
    const lx = p.door.rear + x;
    const to = place(o, lx, -p.side * (CAR.wide + out));
    const y = city.footing(to.x, to.z), n = Math.ceil(gap(p.spot, to) / 0.11);
    const yCar = (o.y ?? 0) + lx * Math.sin(o.pitch || 0);
    if (y == null || abs(y - yCar) > 0.28) { continue; }
    let open = true;
    for (let i = 1; open && i <= n; i++) {
      open = free(p.spot.x + (to.x - p.spot.x) * i / n, p.spot.z + (to.z - p.spot.z) * i / n, 0.32);
    }
    if (open) { return to; }
  }
  return null;
}

/* handOver(city, car, p, walk, people, rider) → ask, or null where nobody drives. p: the way
   through the door (real-ride.js passage). rider.host(who) → the driver's own figure for the
   fleet, null while it loads, false where it never comes.
   ask.step(dt, gait, rate) → true once the seat is free and the user stands at the open door.
   ask.hand: how the user's figure opens the door. words: what is being said. look: the way to
   the driver, in the world. view: the way a camera behind the user looks, from the tail of
   the car, where neither the user nor the door hides the driver.
   ask.stop(): the driver drives on, or goes on on foot once out. */
export function handOver(city, o, p, walk, people, rider) {
  const yaw = p.yaw - city.angle, who = city.hail(o, p.spot, yaw);
  if (!who) { return null; }
  const { door, side } = p, seat = place(o, door.seat.x, door.seat.z);
  const own = { t: 1, side, door, ground: p.ground, held: true, look: 0 };
  who.seat = own;
  let stage = "open", clock = 0, hand = null, wait = null, shown = false;

  // The street's own copy of the driver makes way for the figure that can move.
  function appear() {
    if (shown) { return true; }
    const figure = rider.host?.(who);
    if (figure === null) { return false; }
    if (o.body) { o.body.driven = figure || { sit() {} }; }
    return shown = true;
  }
  const driver = () => ({ x: seat.x + (p.spot.x - seat.x) * (1 - own.t),
    z: seat.z + (p.spot.z - seat.z) * (1 - own.t) });
  function toward(q) {
    const a = city.local(walk.x, walk.z);
    return atan2(q.x - a.x, q.z - a.z) + city.angle;
  }
  // Steps straight to `to` with the eyes on `heading`; how far it is still.
  function go(to, heading, speed, dt, gait) {
    const a = city.local(walk.x, walk.z), d = gap(a, to), before = walk.yaw;
    const step = min(d, min(speed, Math.sqrt(9 * d) + 0.2) * dt), k = d ? step / d : 0;
    Object.assign(walk, city.world(a.x + (to.x - a.x) * k, a.z + (to.z - a.z) * k));
    walk.yaw += max(-8 * dt, min(8 * dt, angleTo(before, heading)));
    walk.v = dt ? step / dt : 0;
    walk.legs.step(dt, gait, step, dt ? (walk.yaw - before) / dt : 0);
    return d - step;
  }
  function swing(t) { if (o.body) { o.body.door = -side * t; } }
  function stepOut(still) {
    const { x, z } = city.local(walk.x, walk.z), shut = [];
    for (let r = 0.3; r < door.hinge[0] - door.rear; r += 0.3) {
      shut.push({ ...place(o, door.hinge[0] - r * 0.21, -side * (door.hinge[2] + r * 0.98)), r: 0.12 });
    }
    who.seat = null;
    city.alight(o, who, true, [{ x, z, r: 0.6 }, ...shut], still);
    if (o.body) { o.body.driven = { sit() {} }; } // the engine runs on
  }
  const ask = {
    view: o.yaw + city.angle + (side > 0 ? ASIDE : Math.PI - ASIDE),
    get hand() { return hand; },
    get words() {
      return stage === "talk" ? clock < WORDS[0] ? "ask" : "lend"
        : stage === "out" || stage === "off" ? "lend" : null;
    },
    get talks() { return stage === "talk"; },
    get look() { return toward(who.seat ? driver() : who); },
    step(dt, gait, rate) {
      const free = city.room(o, people);
      if (stage === "open") {
        appear();
        if (!hand) {
          hand = { ...p, t: 0, wait: true };
          if (o.body) { o.body.guest = rider; }
        }
        hand.t = min(PULL, hand.t + rate * dt / 1.62);
        swing(hand.t === PULL ? opening(0, { ajar: true }) : opening(hand.t));
        walk.v = 0;
        walk.legs.step(dt, gait, 0, 0);
        if (hand.t < PULL) { return false; }
        hand = null;
        if (o.body) { o.body.guest = null; }
        stage = "talk";
        return false;
      }
      clock += rate * dt;
      if (stage === "talk") {
        // With others all round the door, the user waits for one of them to move.
        wait ??= besideDoor(city, o, p, free);
        const left = go(wait || p.spot, toward(driver()), BACK * min(rate, 1.5), dt, gait);
        const a = city.local(walk.x, walk.z);
        // from straight ahead of the seat, to the left
        const heading = atan2(a.x - seat.x, a.z - seat.z) - (o.yaw + Math.PI / 2);
        const k = min(1, clock / 0.4);
        own.look = max(-1.25, min(1.25, angleTo(0, heading))) * k;
        own.nod = clock > WORDS[0] ? sin(min(1, (clock - WORDS[0]) / 0.6) * Math.PI) : 0;
        const ready = appear() || clock > COMING;
        if (!wait) {
          if (clock > COMING) { stepOut(true); return true; } // no room for two: they are off at once
          return false;
        }
        if (left > 0.02 || clock < WORDS[1] || !ready) { return false; }
        if (!shown && o.body) { o.body.driven = { sit() {} }; }
        stage = "out";
      } else if (stage === "out") {
        own.t = max(0, own.t - rate * dt / 1.5);
        go(wait, toward(driver()), BACK, dt, gait);
        if (own.t) { return false; }
        stepOut(false);
        stage = "off";
        clock = 0;
      } else if (stage === "off") {
        go(wait, toward(who), BACK, dt, gait);
        if (gap(who, p.spot) > CLEAR || clock > LEAVING) { stage = "in"; }
      } else {
        const near = gap(city.local(walk.x, walk.z), p.spot) < 0.7;
        const left = go(p.spot, near ? p.yaw : toward(p.spot), 2.2 * min(rate, 1.5), dt, gait);
        return left < 0.01 && abs(angleTo(walk.yaw, p.yaw)) < 0.05;
      }
      return false;
    },
    stop(still = true) {
      if (o.body) { o.body.guest = null; }
      hand = null;
      swing(0);
      if (!who.seat) { return; }
      if (stage === "out") { stepOut(still); } else { who.seat = null; city.alight(o, who, false); }
    },
    // The user takes the seat without a word: nothing moves (reduced motion).
    skip() { stepOut(true); },
  };
  return ask;
}
// How the user's way in goes on from there.
export const ajar = (p) => Object.assign(p, { t: AJAR, ajar: true });
