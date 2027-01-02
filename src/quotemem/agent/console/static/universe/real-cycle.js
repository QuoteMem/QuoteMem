/* A bicycle follows its rear tyre. Angles to the left and uphill are positive.
   The bars turn about the fork. Both tyres and the crank advance by wheel travel. */
import { BIKE } from "./real-bikes.js";
import { motion } from "./real-bodies.js";

const { abs, min, max, atan, sin, cos, tan } = Math;
export const BACK_BIKE = -2; // push back at walking pace, distinct from braking (-1)
const HALF = BIKE.base / 2;
const MASS = { mass: 92 };
const toward = (a, b, d) => a + max(-d, min(d, b - a));

function tip(b, free) {
  for (const side of [b.side, -b.side]) {
    const nx = -side * sin(b.yaw), nz = -side * cos(b.yaw);
    if ([0.5, 1, 1.5].every(d => free(b.x + d * nx, b.z + d * nz, 0.34))) {
      b.side = side;
      b.recover = 1.6;
      return;
    }
  }
}
function recover(b, dt, still) {
  b.recover = still ? 0 : max(0, b.recover - dt);
  const t = min(1, (1.6 - b.recover) / 0.55, b.recover / 0.8);
  b.fall = t * t * (3 - 2 * t);
  b.lean = b.side * (0.12 + b.fall * 1.03);
  b.steer = b.side * b.fall * 0.46;
}

export function pedal(b, dt, steer, throttle, fast, still, obstacle, ground, shove, room, people) {
  if (b.recover) { recover(b, dt, still); return; }
  let left = min(0.25, dt);
  while (left > 1e-9) {
    const h = min(1 / 90, left);
    left -= h;
    const back = throttle === BACK_BIKE && b.speed <= 0;
    const target = throttle > 0 ? (fast ? 25 : 15) / 3.6 : back ? -1.1 : 0;
    const accel = back ? 1.5 : throttle > 0 ? 2.6 - 6 * b.pitch : throttle < 0 ? 6.8 : 2.1;
    b.speed = toward(b.speed, target, h * max(0.8, accel));
    // Limit lateral acceleration with speed, keeping tight turns at walking pace.
    const lock = min(0.61, atan(5.8 * BIKE.base / (b.speed * b.speed + 0.01)));
    b.steer = toward(b.steer, -steer * lock, h * 2.6);
    // With a foot down, swing the front clear of a dead end about the rear tyre.
    const pivot = !b.speed && !throttle && steer && abs(b.steer) > 0.32;
    const turn = pivot ? b.steer * 2 : b.speed * tan(b.steer) / BIKE.base;
    const lean = abs(b.speed) < 0.9 ? 0.12 * b.side * (1 - abs(b.speed) / 0.9)
      : atan(turn * b.speed / 9.81);
    b.lean = toward(b.lean, still ? 0 : lean, h * 2.6);
    if (!b.speed && !pivot) { continue; }
    const travel = b.speed * h, yaw = b.yaw + turn * h;
    const nx = cos(yaw), nz = -sin(yaw);
    const x = b.x + travel * nx + HALF * (nx - cos(b.yaw));
    const z = b.z + travel * nz + HALF * (nz + sin(b.yaw));
    const hit = obstacle(b, x, z, yaw);
    const front = ground(x + HALF * nx, z + HALF * nz);
    const rear = ground(x - HALF * nx, z - HALF * nz);
    const step = front - b.y - HALF * tan(b.pitch);
    if (hit || front == null || rear == null || abs(step) > 0.16 ||
        abs(front - rear) > 0.32 || abs(rear - b.y + HALF * tan(b.pitch)) > 0.16) {
      if (b.speed > 0 && hit?.material?.recovery) {
        const u = motion(b.y, nx * b.speed, nz * b.speed);
        shove({ x: b.x, z: b.z, material: MASS, driven: true, motion: u }, hit,
          nx, nz, still);
      }
      if (b.speed > 2.75 && !still) { tip(b, room(b, people)); }
      b.speed = 0;
      return;
    }
    if (step > 0.065) { b.speed *= 0.69; }
    b.roll += travel / BIKE.radius;
    b.crank += travel / (BIKE.radius * 2.5);
    b.x = x; b.z = z; b.yaw = yaw;
    b.y = (front + rear) / 2;
    b.pitch = atan((front - rear) / BIKE.base);
  }
}
