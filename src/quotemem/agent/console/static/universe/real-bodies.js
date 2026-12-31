/* A walk's moving bodies. Positions and velocities are in site axes, metres and seconds.
   Geometry belongs to the district. Only bodies given a material can receive momentum. */
import { PACE } from "./real-walk.js";

const { min, max, hypot, sin, cos, abs, atan2 } = Math;
const H = 1 / 120;
const G = 15;
export const TAKEOFF = 7.25; // apex 1.75 m
export const PUSH_OFF = 8 * H; // s with the feet still on the ground
// The dip belongs to the jump. Keep its total duration, reach and apex.
const FLIGHT_RATE = TAKEOFF / (TAKEOFF - G * PUSH_OFF / 2);
export const LAND = 0.28; // s to absorb the impact

// Strength is the impulse (N s) needed to release a body. Grip is sliding deceleration.
export const VEHICLE = Object.freeze({
  mass: 1280, strength: 580, grip: 4, lift: 0.78, threshold: 4.4, carries: true,
});
export const WALKER = Object.freeze({
  mass: 72, strength: 112, grip: 10, lift: 0.34, threshold: -6, recovery: 2.6,
});
// A parked bicycle gives to the gentlest push, falls over and can be pushed on.
export const CYCLE = Object.freeze({
  mass: 18, strength: 0, grip: 6, lift: 0.26, threshold: 4, loose: true,
});
const FLAT = 1.36; // rad: on its pedal and the end of its bars
export const WOOD = Object.freeze({ mass: 310, strength: 850, pivot: true }); // a car breaks it from 10 km/h

export function motion(y, vx = 0, vz = 0, vy = 0) {
  return { y, vx, vz, vy, spin: 0, age: 0, rest: 0, left: 0, tilt: 0, grounded: false };
}

// Normal momentum at contact. A surface approached from above supports both feet.
export function contact(a, b, nx, nz, above = false) {
  const m = b.material;
  if (above && m?.carries) { return "carry"; }
  if (!m || !a || ((!a.driven || b.motion) && !m.carries && !m.loose)) { return "stop"; }
  const v = a.motion, w = b.motion;
  const speed = m.carries ? b.speed || 0 : 0;
  const vx = w ? w.vx : cos(b.yaw) * speed;
  const vz = w ? w.vz : -sin(b.yaw) * speed;
  const closing = (v.vx - vx) * nx + (v.vz - vz) * nz;
  if (closing <= 0) { return w && m.loose ? "give" : "stop"; }
  const impulse = 1.22 * closing / (1 / a.material.mass + 1 / m.mass);
  if (!w && impulse < m.strength) { return "stop"; }
  const kick = impulse / m.mass;
  v.vx -= nx * impulse / a.material.mass;
  v.vz -= nz * impulse / a.material.mass;
  const u = b.motion ??= motion(b.y || 0, vx, vz);
  u.vx += nx * kick;
  u.vz += nz * kick;
  if (m.lift) { u.vy = max(u.vy, min(6.4, (kick - m.threshold) * m.lift)); }
  if (m.recovery) {
    u.duration = 2 * u.vy / G;
    u.recovery = m.recovery;
    u.heading = atan2(nx, nz);
  }
  const lever = (a.z - b.z) * nx - (a.x - b.x) * nz;
  u.spin += min(4, max(-4, kick * lever * 0.34));
  u.rest = 0;
  return m.pivot ? "break" : "give";
}

// The last fraction of a tick belongs to the next frame, even on landing.
export function advance(u, dt, step) {
  u.left += min(dt, 0.25);
  while (u.left + 1e-10 >= H) {
    u.left -= H;
    u.age += H;
    if (step(u, H)) { return true; }
  }
  return false;
}

export function gravity(u, h, floor) {
  u.y += (u.vy - G * h / 2) * h;
  u.vy -= G * h;
  u.grounded = u.y <= floor && u.vy <= 0;
  if (u.grounded) { u.y = floor; u.vy = 0; }
  return u.grounded;
}

// Take-off keeps ground velocity. In flight the stick can only bend that path a little.
export function flight(walk, dt, push, angle, sweep) {
  const { across, forward, view } = push;
  const yaw = view - angle;
  const n = hypot(across, forward);
  const x = across * cos(yaw) - forward * sin(yaw);
  const z = -across * sin(yaw) - forward * cos(yaw);
  const u = walk.air;
  const landed = advance(u, dt, (_, h) => {
    if (n) {
      const speed = max(walk.v, push.run ? PACE.run : PACE.walk);
      const dx = x * speed / n - u.vx, dz = z * speed / n - u.vz;
      const share = min(1, h * 6 / (hypot(dx, dz) || 1));
      u.vx += dx * share;
      u.vz += dz * share;
    }
    const time = u.jumping ? h * FLIGHT_RATE : h;
    const floor = sweep(u, h, (u.vy - G * time / 2) * time);
    if (u.jumping && u.age <= PUSH_OFF + 1e-8) { return false; }
    u.clearance = max(0, u.y - floor);
    return gravity(u, time, floor);
  });
  const speed = hypot(u.vx, u.vz);
  u.planted = u.jumping && u.age <= PUSH_OFF + 1e-8;
  if (speed > 0.05) { walk.yaw = atan2(u.vx, u.vz) + angle; }
  if (landed) {
    walk.v = speed;
    walk.air = null;
    walk.landing = LAND;
  }
}

function topple(o, u, h) {
  const a = min(FLAT, abs(o.lean) + u.tip * h);
  u.tip += G * 0.9 * sin(a) * h;
  if (a === FLAT) { u.tip = u.tip > 1 ? -0.22 * u.tip : 0; }
  o.lean = u.side * a;
  o.y = u.y;
}

// A body sleeps only after its last slide, swing or recovery. No scan of sleeping bodies.
export function createBodies({ move, ground, finish, reset, pose }) {
  const awake = new Set(), changed = new Map();
  const clock = { age: 0, left: 0 };
  function step(body, h) {
    const u = body.motion, m = body.material;
    u.age += h;
    if (m.pivot) {
      u.spin += 3 * G * sin(u.tilt) * h / (2 * body.height);
      u.tilt = min(Math.PI / 2, u.tilt + u.spin * h);
      return u.tilt >= Math.PI / 2;
    }
    if (u.rest) {
      u.rest += h;
      return u.rest >= m.recovery;
    }
    if (!move(body, h)) { u.vx = u.vz = u.spin = 0; }
    const falling = !u.grounded;
    const landed = gravity(u, h, ground(body.x, body.z));
    if (m.loose) { topple(body, u, h); }
    if (!landed) { return false; }
    if (falling && m.recovery) { u.vx *= 0.32; u.vz *= 0.32; }
    const speed = hypot(u.vx, u.vz);
    const f = speed > 0 ? max(0, 1 - m.grip * h / speed) : 0;
    u.vx *= f;
    u.vz *= f;
    u.spin *= 1 - 5 * h;
    if (f || abs(u.spin) > 0.05 || u.tip) { return false; }
    u.spin = 0;
    u.rest = h;
    return !m.recovery;
  }
  function tick(_, h) {
    for (const o of awake) {
      if (step(o, h)) { sleep(o); }
    }
    return !awake.size;
  }
  function sleep(o) {
    awake.delete(o);
    finish(o);
    o.motion = null;
  }
  function remember(o, from = o) {
    if (changed.has(o)) { return false; }
    const { x, z, y, yaw, speed, s, path } = from;
    const at = { x, z, y, yaw, speed, s, path };
    if (o.material.loose) {
      const { pitch, lean, steer } = from;
      Object.assign(at, { pitch, lean, steer });
    }
    changed.set(o, at);
    return true;
  }
  return {
    remember,
    forget(o) { changed.delete(o); },
    hit(a, b, nx, nz, reduced = false) {
      const response = contact(a, b, nx, nz);
      if (response === "stop") { return response; }
      remember(b);
      const u = b.motion;
      if (response === "break") {
        u.spin = 2 * hypot(u.vx, u.vz) / b.height;
        u.tilt = reduced ? Math.PI / 2 : 0;
      }
      if (b.material.loose && u.side === undefined) {
        // It falls the way it is pushed; struck end on, the way it leans.
        const left = -nx * sin(b.yaw) - nz * cos(b.yaw);
        u.side = Math.sign(abs(b.lean) > 0.6 || abs(left) < 0.15 ? b.lean : left) || 1;
        u.tip = min(5, 1.2 + 0.3 * hypot(u.vx, u.vz));
        if (reduced) { b.lean = u.side * FLAT; }
      }
      if (reduced) { sleep(b); } else { awake.add(b); }
      return response;
    },
    step(dt) {
      if (!awake.size) { return; }
      if (advance(clock, dt, tick)) { clock.left = 0; }
      for (const o of awake) { if (o.material.pivot) { pose(o); } }
    },
    settle() {
      for (const o of awake) {
        if (o.material.pivot) { o.motion.tilt = Math.PI / 2; }
        sleep(o);
      }
      clock.left = 0;
    },
    restore(when) {
      if (!when) { clock.left = 0; awake.clear(); }
      for (const [o, original] of changed) {
        if (when && (awake.has(o) || !when(o, original))) { continue; }
        o.motion = null;
        reset(o, original);
        changed.delete(o);
      }
    },
    get changed() { return changed.size; },
    get count() { return awake.size; },
  };
}
