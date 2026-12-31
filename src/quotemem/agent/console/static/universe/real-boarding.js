/* One clock for the moving parts and the figure. t runs from standing beside the vehicle
   to sitting in it. side is +1 for the left, -1 for the right. */
import * as cars from "./real-cars.js";
import { BIKE, bikeContact, bikeLift } from "./real-bikes.js";

function ease(t, a, b) {
  const k = Math.max(0, Math.min(1, (t - a) / (b - a)));
  return k * k * (3 - 2 * k);
}

// ajar: it stands open already and whoever gets in shuts it. held: it also stays open.
export function opening(t, { ajar, held } = {}) {
  return cars.OPEN * (ajar || held ? 1 : ease(t, 0.115, 0.345))
    * (held ? 1 : 1 - ease(t, 0.725, 0.9));
}

// In vehicle axes, +x forward, +z right. Yaw from straight ahead.
export function boardingSpot(door, side) {
  return door
    ? { x: door.rear - 0.285, z: -side * (cars.CAR.wide + 0.35), yaw: -side * 0.79 }
    : { x: -0.12, z: -side * 0.7, yaw: -side * 0.65 };
}

const { sin, cos } = Math;
const mix = (a, b, k) => a + (b - a) * k;
const path = (from, to, k) => from.map((v, i) => mix(v, to[i], k));
const add = (a, b, k = 1) => a.map((v, i) => v + b[i] * k);
const turn = ([x, y, z], a) => [x * cos(a) + z * sin(a), y, z * cos(a) - x * sin(a)];

// Pose targets are in the rider's frame, +x left, +z ahead. An arm starts at rest.
function reach(hip, yaw, size, s, goal, fingers, palm, k, wheel = 0) {
  const rest = turn([s * 0.26 * size, -0.1 * size, 0.06], yaw);
  return { at: path(add(hip, rest), goal, k),
    fingers: path(turn([0, -1, 0.21], yaw), fingers, k),
    palm: path(turn([-s, 0, 0], yaw), palm, k), curl: 0.28 + 0.72 * k, wheel };
}

function shoe(start, yaw, size, s) {
  return add(start, turn([s * 0.113 * size, 0.104 * size, -0.012], yaw));
}

// Lead with the inside leg. Pivot on the other foot, sit, then clear the sill with that shoe.
// wait: the hand opens the door while the body stays where it stands.
export function atDoor(transfer, size, height, back, slide) {
  const { t, side, door, ground = 0, ajar, held, wait } = transfer;
  const { seat } = door, spot = boardingSpot(door, side);
  const step = (a, b) => wait ? 0 : ease(t, a, b);
  const take = ajar || held ? 0 : ease(t, 0, 0.115), pull = take * (1 - ease(t, 0.142, 0.247));
  const turnIn = step(0.14, 0.34), move = step(0.275, 0.49), lower = step(0.36, 0.59);
  const sit = step(0.42, 0.69), settle = step(0.5, 0.68);
  const across = side < 0 ? step(0.805, 0.995) : 1;
  const angle = opening(t, transfer), close = step(0.75, 0.92);
  const start = [-spot.z, ground, spot.x], lane = -seat.z * mix(side, 1, across);
  const yaw = spot.yaw * (1 - turnIn) + side * (0.18 * move * (1 - settle)
    - 0.19 * settle * (1 - close));
  const edge = Math.max(door.rear + 0.254, seat.x - 0.022);
  const ahead = seat.x + slide + 0.08 * (1 - close);
  const stretch = (1 - ease(size, 0.93, 1.025)) * step(0.58, 0.676) * (1 - close);
  const hip = [
    mix(mix(start[0] - side * 0.078 * pull, side * 1.04, move), lane, sit) + side * 0.082 * stretch,
    mix(ground + size * (0.887 - 0.198 * pull - 0.054 * move), height, lower)
      - 0.014 * step(0.612, 0.72) * (1 - close)
      + 0.052 * step(0.515, 0.556) * (1 - step(0.556, 0.611)),
    mix(mix(start[2], edge, move), ahead, step(0.48, 0.635)) - 0.011 * stretch,
  ];
  const own = ([x, y, z]) => [x + seat.z, y, z - seat.x];
  function leg(s) {
    const outside = s === side;
    const plant = outside ? step(0.202, 0.366) : 0;
    const foot = path(shoe(start, spot.yaw, size, s), [side * 1.15, ground + 0.104 * size,
      seat.x - 0.116], plant);
    foot[1] += 0.085 * sin(Math.PI * plant);
    const lift = outside ? step(0.52, 0.62) : step(0.36, 0.485);
    const clear = outside ? step(0.61, 0.745) : step(0.465, 0.605);
    const over = [side * 0.792, door.foot + 0.187 * size, seat.x + (outside ? 0.04 : 0.214)];
    const to = [lane + s * 0.12, seat.floor + 0.125 * size, seat.x + seat.feet];
    const at = path(path(foot, over, lift), to, clear), sweep = sin(Math.PI * clear);
    if (outside) { at[0] -= side * 0.076 * sweep; }
    at[2] += (outside ? 0.063 : 0.04) * sweep;
    at[1] += 0.065 * sin(Math.PI * lift) - 0.042 * sweep;
    // The inside knee turns in under the rim while the outside shoe clears the sill.
    return { at: own(at), pitch: 0.7 * clear,
      yaw: mix(mix(spot.yaw, side * 0.21, plant), -side * (outside ? 0.71 : 0.36), lift)
        * (1 - clear),
      width: 0.16 + (outside ? 1.11 : 1.38 * seat.lean - 0.68) * sweep
        - (outside ? 0 : 0.632) * step(0.542, 0.574) * (1 - step(0.814, 0.94)),
      bend: mix(0.12, 1, (lift + clear) / 2) };
  }
  function arm(s) {
    let hand;
    if (s !== side) {
      const brace = step(0.28, 0.49);
      const wheel = side > 0 ? step(0.455, 0.655) : step(0.82, 0.985);
      // The steering column stays put as the driver slides the seat forward.
      const braceZ = seat.wheel.at[1] - slide - 0.2;
      hand = reach(hip, yaw, size, s, add(hip, [s * 0.24, 0.43, braceZ]),
        [0, -0.24, 1], [0, -1, -0.24], brace, wheel);
    } else {
      const inside = t > 0.34, a = -side * angle;
      const [x, y, z] = cars.swing(door, -side, angle, inside);
      const at = [-z, y, x];
      if (!inside) {
        // The fingers let go round the free edge, clear of its moving face.
        const release = ease(t, 0.17, 0.245);
        const goal = add(at, turn([side * (0.016 + 0.03 * release), 0, -0.225 * release], a));
        hand = reach(hip, yaw, size, s, goal, [0, -1, 0], turn([-side, 0, 0], a),
          take * (1 - ease(t, 0.225, 0.34)));
      } else {
        hand = reach(hip, yaw, size, s, at, turn([side, 0, 0], a), [0, -1, 0],
          step(0.34, 0.64), step(0.891, 1));
      }
    }
    hand.at = own(hand.at);
    // Reach around the steering column before curling the fingers round the rim.
    const arc = hand.wheel * (s === side ? 0.58 : 0.37);
    hand.at[1] += arc * 0.6;
    hand.at[2] -= arc;
    return hand;
  }
  return { hip: own(hip), yaw, back: mix(-0.65 * pull + 0.23 * move, back, settle)
      - 0.189 * step(0.505, 0.616) * (1 - step(0.75, 0.97 - seat.lean * 0.18)),
    tilt: side * (0.58 * step(0.35, 0.555) - 0.18 * step(0.57, 0.73)) * (1 - close),
    chin: 0.21 * move * (1 - close), arm, leg };
}

// A step through the low frame. At a stop the rider moves off the saddle onto one foot.
export function pedalling(bike, transfer, size) {
  const { lean = 0, pitch = 0, steer = 0, fall = 0, speed = 0, crank = 0 } = bike;
  const { t = 1, ground = 0, side = bike.side ?? 1 } = transfer ?? {};
  const spot = boardingSpot(null, side), step = (a, b) => ease(t, a, b);
  const rolling = Math.max(ease(Math.abs(speed), 0.16, 1.25),
    ease(bike.recover || 0, 1.34, 1.6));
  const lift = bikeLift(bike), reachBar = step(0, 0.26), through = step(0.23, 0.72);
  const grip = step(0.17, 0.63), settle = step(0.51, 0.88);
  // Undo the roll for points planted on the road.
  const upright = ([x, y, z]) => [x * cos(lean) - (y - lift) * sin(lean),
    (y - lift) * cos(lean) + x * sin(lean), z];
  const start = [-spot.z, ground, spot.x];
  const beside = upright(add(start, [-0.23 * side * reachBar,
    size * (0.89 - 0.082 * reachBar), 0.05 * reachBar]));
  const straddle = [side * (0.09 - 0.07 * fall), 0.86 * size, 0.03];
  const saddle = [0, (bike.saddle ?? BIKE.saddle[1]) + 0.114 * size, BIKE.saddle[2]];
  const hip = path(path(beside, straddle, through), saddle, rolling);
  const yaw = mix(spot.yaw, steer * 0.42, grip);
  function arm(s) {
    const { grip: at } = bikeContact(bike, s), k = side === s ? reachBar : grip;
    const goal = add(at, turn([0, 0.003, 0.009], steer));
    const hand = reach(hip, yaw, size, s, goal, turn([0, -0.33, 1], steer),
      turn([0, -1, -0.33], steer), k);
    if (s !== side) { hand.at[1] += 0.23 * reachBar * (1 - grip); }
    hand.curl *= 0.9;
    return hand;
  }
  function leg(s) {
    const outside = s === side, from = upright(shoe(start, spot.yaw, size, s));
    const { pedal } = bikeContact(bike, s);
    const rock = -0.07 * sin(crank) * s;
    const foot = add(pedal, [s * 0.034, (0.118 - 0.11 * rock) * size, -0.106 * size]);
    let at;
    if (outside) {
      const stepIn = step(0.025, 0.31);
      const planted = upright([side * (0.387 + 0.83 * fall), size * 0.112, -0.013 - 0.235 * fall]);
      at = path(from, planted, stepIn);
      at[1] += 0.055 * sin(Math.PI * stepIn);
      at = path(at, foot, rolling);
    } else {
      const up = step(0.27, 0.46), cross = step(0.42, 0.65);
      const above = path([side * 0.305, 0.69, -0.005], [-side * 0.27, 0.69, -0.005], cross);
      at = path(path(from, above, up), foot, step(0.621, 0.826));
    }
    const pedalDown = outside ? rolling : settle;
    return { at, pitch: mix(-pitch, rock, pedalDown), roll: lean * (1 - pedalDown),
      yaw: mix(spot.yaw, -s * 0.115, outside ? step(0, 0.32) : step(0.27, 0.45)),
      bend: 0.13, width: 0.469 };
  }
  return { hip, yaw, back: mix(-pitch, -0.56, reachBar) + settle * (0.32 - 0.225 * rolling),
    tilt: -lean * (1 - 0.81 * rolling - 0.4 * fall) + 0.025 * sin(crank) * rolling,
    chin: 0.09 * grip, arm, leg };
}
