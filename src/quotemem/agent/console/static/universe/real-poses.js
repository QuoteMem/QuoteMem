/* Short whole-body actions on Rocketbox. Coordinates are centimetres in the
   figure's frame. X points left, Y up and Z ahead. */
import * as THREE from "./three.js";
import { LAND, PUSH_OFF } from "./real-bodies.js";

const { min, max, sin, PI } = Math;
const smooth = x => {
  const t = min(1, max(0, x));
  return t * t * (3 - 2 * t);
};
const quat = () => new THREE.Quaternion();
// The long axis of each bone is X. Elbows and knees hinge in opposite directions.
const LEG = new THREE.Quaternion(0.5, -0.5, -0.5, 0.5);
const ARM = new THREE.Quaternion(-0.5, 0.5, -0.5, 0.5);
const UP = new THREE.Quaternion(0.5, 0.5, 0.5, 0.5);
const BASE = UP.clone().invert();
const PALM = new THREE.Quaternion(0, -Math.SQRT1_2, 0, Math.SQRT1_2);

export function createPoses(person) {
  const bone = name => person.getObjectByName("Bip01" + name);
  const root = bone(""), spine = bone("_Spine1"), head = bone("_Head");
  const pelvis = bone("_Pelvis"), back = bone("_Spine"), chest = bone("_Spine2");
  const neck = bone("_Neck");
  const sides = ["L", "R"].map((side, i) => {
    const get = part => bone("_" + side + "_" + part);
    return {
      sign: i ? -1 : 1, arm: get("UpperArm"), elbow: get("Forearm"), hand: get("Hand"),
      thigh: get("Thigh"), knee: get("Calf"), foot: get("Foot"), toe: get("Toe0"),
      ankle: new THREE.Vector3(), shoe: quat(),
    };
  });
  const parent = quat(), target = quat(), e = new THREE.Euler();
  function orient(b, basis, pitch, roll, weight) {
    parent.identity();
    for (let p = b.parent; p !== person; p = p.parent) { parent.premultiply(p.quaternion); }
    target.setFromEuler(e.set(pitch, 0, roll, "ZXY")).multiply(basis);
    b.quaternion.slerp(target.premultiply(parent.invert()), weight);
  }
  function arm(s, lift, spread, bend, weight) {
    orient(s.arm, ARM, -lift, s.sign * spread, weight);
    s.elbow.quaternion.slerp(target.setFromEuler(e.set(0, 0, -bend)), weight);
  }
  function leg(s, lift, bend, point, weight) {
    orient(s.thigh, LEG, -lift, 0.08 * s.sign, weight);
    s.knee.quaternion.slerp(target.setFromEuler(e.set(0, 0, -bend)), weight);
    orient(s.foot, LEG, point, 0, weight);
  }
  // Compress a leg about its loaded ankle. The forward knee leaves the foot level.
  function load(depth, weight) {
    root.position.y -= depth * weight;
    spine.rotateZ(0.25 * weight);
    head.rotateZ(-0.1 * weight);
    for (const s of sides) {
      const a = s.knee.position.length(), b = s.foot.position.length();
      const before = s.knee.quaternion.angleTo(target.identity());
      const d = Math.sqrt(a * a + b * b + 2 * a * b * Math.cos(before)) - depth * weight;
      const after = Math.acos(min(1, max(-1, (d * d - a * a - b * b) / (2 * a * b))));
      const turn = (after - before) / 2;
      s.thigh.rotateZ(turn);
      s.knee.rotateZ(-2 * turn);
      s.foot.rotateZ(turn);
    }
  }
  function jump(u, landing) {
    if (!u) {
      const t = 1 - landing / LAND;
      const impact = t < 0.32 ? smooth(t / 0.32) : smooth((1 - t) / 0.68);
      load(15, impact);
      for (const s of sides) { s.arm.rotateZ(0.26 * impact); }
      return;
    }
    const t = u.age - PUSH_OFF;
    if (!u.jumping) { return; }
    if (u.planted) {
      load(9, sin(PI * u.age / PUSH_OFF) ** 2);
      const back = (1 - u.drive) * smooth(u.age / PUSH_OFF);
      for (const s of sides) { arm(s, -0.61, 0.26, 0.47, back); }
      return;
    }
    const reach = u.vy < 0 ? smooth(u.clearance / (0.35 - 0.14 * u.vy)) : 1;
    const push = smooth(t / 0.19), weight = push * reach;
    const look = smooth((t - 0.2) / 0.4);
    const extend = smooth(-u.vy / 6);
    const fold = smooth((t - 0.03) / 0.38) * (1 - 0.68 * extend);
    const drive = u.drive;
    spine.rotateZ((0.15 + 0.2 * fold) * weight);
    head.rotateZ((0.35 * look - 0.14) * weight);
    for (const s of sides) {
      const lead = s.sign * u.lead * drive * (1 - 0.55 * extend);
      const knee = 0.22 + fold * (1.24 - lead * 0.08);
      leg(s, 0.1 + fold * 0.84 + lead * 0.72, knee, 0.36 - lead * 0.27, weight);
      const lift = (1 - drive) * (1.93 - look * 1.5) - lead * (0.68 + 0.3 * fold);
      const swing = 1 - drive * (1 - push);
      arm(s, -0.61 + (lift + 0.61) * push / swing, 0.24 + 0.35 * look,
        0.45 + 0.65 * drive, swing * reach);
    }
  }
  const axis = new THREE.Vector3(), bend = axis.clone(), hinge = axis.clone();
  const goal = axis.clone(), pole = axis.clone(), origin = axis.clone();
  const frame = new THREE.Matrix4(), q = quat();
  const up = axis.clone(), side = axis.clone();
  function locate(start, point, angle) {
    point.set(0, 0, 0);
    angle?.identity();
    for (let b = start; b !== person; b = b.parent) {
      point.applyQuaternion(b.quaternion).add(b.position);
      angle?.premultiply(b.quaternion);
    }
  }
  // Solve hip to ankle or shoulder to wrist in the same frame as the ground.
  function reach(start, middle, end, weight, floor) {
    locate(start, origin);
    const a = middle.position.length(), b = end.position.length();
    axis.subVectors(goal, origin);
    const d = min(a + b - 0.1, max(Math.abs(a - b) + 0.1, axis.length()));
    const c = (d * d + a * a - b * b) / (2 * d * a);
    axis.normalize();
    bend.copy(pole).projectOnPlane(axis).normalize();
    const sine = Math.sqrt(max(0, 1 - c * c));
    // Rotate the elbow or knee around its reach until it clears the surface.
    const low = (floor - origin.y - a * c * axis.y) / max(0.01, a * sine);
    if (bend.y < low) {
      up.set(0, 1, 0).projectOnPlane(axis);
      const v = min(1, low / max(0.001, up.length()));
      side.crossVectors(axis, up).normalize();
      if (side.dot(bend) < 0) { side.negate(); }
      bend.copy(up.normalize()).multiplyScalar(v).addScaledVector(side, Math.sqrt(1 - v * v));
    }
    hinge.crossVectors(axis, bend).normalize();
    axis.multiplyScalar(c).addScaledVector(bend, sine);
    bend.crossVectors(hinge, axis);
    orient(start, q.setFromRotationMatrix(frame.makeBasis(axis, bend, hinge)), 0, 0, weight);
    const angle = Math.acos((d * d - a * a - b * b) / (2 * a * b));
    middle.quaternion.slerp(target.setFromEuler(e.set(0, 0, -angle)), weight);
  }
  function low(pose, at, floor) {
    const w = pose.crouch, p = pose.prone;
    const m = pose.motion, cycle = 2 * PI * pose.phase;
    if (w < 1) { for (const s of sides) { locate(s.foot, s.ankle, s.shoe); } }
    const sway = m * sin(cycle);
    const c = Math.cos(at?.yaw || 0), n = sin(at?.yaw || 0);
    const scale = person.scale.x;
    const rise = (x, z) => {
      if (!at) { return 0; }
      const dx = c * x + n * z, dz = c * z - n * x;
      if (at.slope) { return at.slope.x * dx + at.slope.z * dz; }
      return floor ? (floor(at.x + dx * scale, at.z + dz * scale) - at.y) / scale : 0;
    };
    // Sink first onto the hands and knees, then extend along the street.
    const brace = sin(p * PI), lean = 0.59 + 0.84 * p + 0.36 * brace;
    const height = 56 - 41 * p - 5 * brace + m * (1 - p) * Math.cos(2 * cycle) * 1.9;
    root.position.lerp(goal.set(sway * 2.4, height, -11 + 10 * p - 6 * brace), w);
    root.quaternion.slerp(q.setFromEuler(e.set(p * PI / 2, -sway * 0.11, 0)).multiply(BASE), w);
    pelvis.quaternion.slerp(BASE, w);
    orient(back, UP, lean * (0.72 + 0.28 * p), 0, w);
    orient(spine, UP, lean, 0, w);
    orient(chest, q.setFromEuler(e.set(0, sway * 0.16, 0)).multiply(UP), lean, 0, w);
    orient(neck, UP, lean - 0.23 * p, 0, w);
    orient(head, UP, 0.28 + 0.53 * p + 0.33 * brace, 0, w);
    for (const s of sides) {
      const sign = s.sign, phase = (pose.phase + (sign < 0 ? 0.5 : 0)) % 1;
      // The loaded half travels exactly as far back as the hips move forward.
      const travel = t => (t < 0.5 ? 0.25 - t : smooth(2 * t - 1) / 2 - 0.25) * m;
      const lift = t => t < 0.5 ? 0 : sin(2 * PI * (t - 0.5)) ** 2 * m;
      const t = travel(phase), a = (phase + 0.5) % 1;
      const x = sign * (13 + (3 + 3 * m + 13 * t) * p);
      const extend = p + brace * (0.13 + sign * 0.1);
      const z = (1 - extend) * (98 * t + 5 * sign * (1 - m)) - extend * (82 - 58 * t - 13 * m);
      const pitch = 2.22 * extend + brace * 0.37;
      const toe = 10.4 * Math.cos(pitch) + 19.8 * sin(pitch);
      const y = max(10.4, toe) + (7 - p * 4) * lift(phase) + (1 - p) * rise(x, z);
      goal.set(x, y, z);
      if (w < 1) { goal.lerp(s.ankle, 1 - w); }
      pole.set(sign * (0.11 + p * 1.8), -p * 0.44 - brace * 1.25, 1 - p);
      reach(s.thigh, s.knee, s.foot, 1, 7);
      const slope = (rise(x, z + 12) - rise(x, z)) / 12;
      q.setFromEuler(e.set(pitch - (1 - p) * Math.atan(slope), 0, 0)).multiply(LEG);
      if (w < 1) { q.slerp(s.shoe, 1 - w); }
      orient(s.foot, q, 0, 0, 1);
      s.toe.quaternion.slerp(q.setFromEuler(e.set(0, 0, PI / 2)), w);
      arm(s, 0.02 - 1.8 * t, 0.36, 1.26, w);
      if (p) {
        goal.set(sign * (27 + 4 * lift(a)), 5 + 9 * lift(a) + 6 * brace,
          75 + 58 * travel(a) - brace * 35);
        pole.set(sign * 0.94, -0.8, -0.9);
        const hands = smooth(p * 2.1);
        reach(s.arm, s.elbow, s.hand, hands, 4.5);
        orient(s.hand, PALM, 0.15, 0, hands);
      }
    }
    if (p && at) {
      const along = (rise(0, 77) - rise(0, -77)) / 154;
      const across = (rise(22, 0) - rise(-22, 0)) / 44;
      root.quaternion.premultiply(q.setFromEuler(e.set(-p * Math.atan(along), 0,
        p * Math.atan(across))));
    }
  }
  const extra = [pelvis, back, spine, chest, neck, head, ...sides.map(s => s.hand)];
  return { jump, low, extra };
}
