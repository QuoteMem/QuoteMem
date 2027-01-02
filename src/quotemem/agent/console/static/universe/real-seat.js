/* People who sit, on a seat in the street or at the wheel of a car.

   One recording of somebody sitting gives the pose (SEATED, men and women). createSitter lays it on
   a figure and fits it to the place: the hips on the seat, the back as far down as the seat's own
   and the height of the windows want it, the feet on the floor and, at a wheel, the hands round its
   rim.
   loadDrivers brings the people of the street's own cars: the adults, light enough to be drawn
   many times, and how each of them sits in a given car, as plain geometry (real-cars.js draws it). */

import * as THREE from "./three.js";
import { DYED, fabric } from "./real-people.js";
import { atDoor, pedalling } from "./real-boarding.js";

export const SEATED = Object.freeze(["m_sit_chair_breathe_01", "f_sit_chair_breathe_01"]);

const HAUNCH = 0.135;      // m from the middle of the hip joints down to the seat
const RAISE = 0.07;        // m a seat goes up for a small driver
const CROWN = 0.217;       // m from the head's joint to the top of the hair
const STEEPEST = 0.78;     // rad: nobody lies farther back than this
const STRETCH = 0.93;      // how straight an arm gets before the hips slide forward
const SLIDE = 0.12;        // m they slide at most
const GRIP = 1.02;         // rad from the top of the wheel to each hand
const KNUCKLES = [0.095, 0.023]; // m from the wrist to the rim: along the hand, off the palm
const SLANT = 0.8;         // rad: how far over the rim, rather than past it, the fingers point
const CURL = [0.78, 2.27, 1.13]; // rad: a finger's first two bones off the palm, then the third
const PEDAL = 0.7;         // rad between the sole and the floor
const SOLE = 0.64;         // rad from the ankle down to the ball of a foot that stands flat

const { sin, cos, min, max, acos, atan2, sqrt } = Math;
const clamp = (x, a, b) => min(b, max(a, x));
const v3 = () => new THREE.Vector3();

/* createSitter(person, clip, crown, fit) → sitter, for a figure on Rocketbox's skeleton.
   A child uses its leg length ratio and the elbow angles for its clothes.
   sit(frame, seat, turn, time): `frame` is the seat's own in the world: metres, y up from the floor
     the seat stands on, z ahead, x to the left, the hips over its origin. seat: {hip, or `top` of
     the seat; lean (rad), crown, feet, floor, wheel}, all but the height as the seat has them; the
     wheel is {at: [y, z], axis, up, r, turn}. turn: -1..1, how far the wheel is turned to the left.
     time: s in the recording.
   stand() gives every bone back to the clip that plays, and must come before that clip's next step:
   an AnimationMixer writes only what changed. */
export function createSitter(person, clip, crown = CROWN, { ratio = 1, lap } = {}) {
  const bones = {}, still = new Set(), saved = new Map(), curves = [];
  const short = (name) => name.replace(/^Bip01_?/, "") || "Root";
  person.traverse((o) => { if (o.isBone) { bones[short(o.name)] = o; } });
  bones.Head.traverse((o) => { if (o !== bones.Head) { still.add(o); } }); // the face keeps its own
  for (const track of clip.tracks) {
    const [name, key] = track.name.split("."), bone = bones[short(name)];
    if (!bone || still.has(bone) || key === "scale" || name === "Bip01_Footsteps") { continue; }
    curves.push([bone[key], track.createInterpolant()]);
    saved.set(bone, [v3(), new THREE.Quaternion()]);
  }
  const long = clip.duration;
  let seated = false;
  // The joints may have moved since the clothes followed the walking clip.
  const poseChanged = mode => bones.Pelvis?.dispatchEvent({ type: "seatpose", mode });
  function stand() {
    if (!seated) { return; }
    seated = false;
    poseChanged("");
    for (const [bone, [p, q]] of saved) { bone.position.copy(p); bone.quaternion.copy(q); }
  }

  const O = v3(), S = v3(), Q = new THREE.Quaternion(), side = v3(), up = v3(), ahead = v3();
  const q = new THREE.Quaternion(), p = new THREE.Quaternion(), m = new THREE.Matrix4();
  const spot = (bone, out = v3()) => {
    bone.updateWorldMatrix(true, false);
    return out.setFromMatrixPosition(bone.matrixWorld);
  };
  const facing = (bone) => bone.getWorldQuaternion(new THREE.Quaternion());
  const point = (x, y, z) => v3().set(x, y, z).applyQuaternion(Q).multiplyScalar(S.x).add(O);
  const way = (a, k, b, l, c = null, n = 0) => {
    const out = v3().copy(a).multiplyScalar(k).addScaledVector(b, l);
    return (c ? out.addScaledVector(c, n) : out).normalize();
  };
  // a bone turned by a rotation of the world's
  function turned(bone, by) {
    bone.parent.getWorldQuaternion(p);
    bone.quaternion.premultiply(p).premultiply(by).premultiply(p.invert());
  }
  const swing = (bone, axis, angle) => turned(bone, q.setFromAxisAngle(axis, angle));
  const aim = (bone, from, to) => turned(bone, q.setFromUnitVectors(from.normalize(), to));
  function set(bone, world) {
    bone.quaternion.copy(world).premultiply(bone.parent.getWorldQuaternion(p).invert());
  }
  function shift(bone, by) { bone.position.copy(bone.parent.worldToLocal(spot(bone).add(by))); }
  // two bones and the joint between them, which gives way toward `pole`: the end comes to `to`
  function limb(a, b, end, to, pole) {
    const A = spot(a), B = spot(b), C = spot(end), l = A.distanceTo(B), k = B.distanceTo(C);
    const far = to.clone().sub(A), d = clamp(far.length(), Math.abs(l - k) * 1.01, (l + k) * 0.998);
    far.normalize();
    const off = pole.clone().addScaledVector(far, -pole.dot(far)).normalize();
    const c = (l * l + d * d - k * k) / (2 * l * d);
    const joint = A.clone().addScaledVector(far, l * c)
      .addScaledVector(off, l * sqrt(max(0, 1 - c * c)));
    aim(a, B.sub(A), joint.clone().sub(A).normalize());
    aim(b, spot(end).sub(spot(b)), A.addScaledVector(far, d).sub(joint).normalize());
  }
  // where a hand is that holds the rim `a` rad left of its top; `s`: 1 the left hand, -1 the right
  function grip({ at, axis, up: top, r }, a, s, size) {
    const n = v3().fromArray(axis).applyQuaternion(Q), u = v3().fromArray(top).applyQuaternion(Q);
    const out = way(u, cos(a), side, sin(a)), along = way(u, sin(a) * s, side, -cos(a) * s);
    const fingers = way(n, -cos(SLANT), out, sin(SLANT));
    const palm = way(n, -sin(SLANT), out, -cos(SLANT));
    const [reach, thick] = KNUCKLES.map((k) => k * size * S.x);
    const wrist = point(0, ...at).addScaledVector(out, r * S.x)
      .addScaledVector(fingers, -reach).addScaledVector(palm, -thick);
    return { wrist, fingers, palm, along, s };
  }
  const basis = (fingers, along) => { // the way a hand points, and across it to the thumb
    const x = fingers.clone().normalize();
    const y = along.clone().addScaledVector(x, -along.dot(x)).normalize();
    return new THREE.Quaternion().setFromRotationMatrix(
      m.makeBasis(x, y, v3().crossVectors(x, y)));
  };
  function hold(L, { fingers, palm, along }, curl = 1) {
    const hand = bones[L + "_Hand"];
    const was = basis(spot(bones[L + "_Finger2"]).sub(spot(hand)),
      spot(bones[L + "_Finger1"]).sub(spot(bones[L + "_Finger4"])));
    turned(hand, basis(fingers, along).multiply(was.invert()));
    const flex = v3().crossVectors(fingers, palm).normalize();
    for (const f of [1, 2, 3, 4]) {
      const [a, b, c] = ["", 1, 2].map((k) => bones[`${L}_Finger${f}${k}`]);
      const bent = (k) => way(fingers, cos(k), palm, sin(k));
      aim(a, spot(b).sub(spot(a)), bent(CURL[0] * curl));
      aim(b, spot(c).sub(spot(b)), bent(CURL[1] * curl));
      swing(c, flex, CURL[2] * curl);
    }
    const [a, b, c] = ["", 1, 2].map((k) => bones[`${L}_Finger0${k}`]); // the thumb, along the rim
    aim(a, spot(b).sub(spot(a)), way(fingers, 0.6, along, 0.5, palm, 0.35));
    aim(b, spot(c).sub(spot(b)), way(fingers, 0.45, along, 0.75, palm, 0.5));
  }

  // Fit the moving figure to the contacts before drawing the hands and shoes.
  function fit(pose, size, feet, hips, back, hands) {
    const { Root, Neck, Head } = bones;
    const { yaw, tilt, chin } = pose, lean = pose.back - back;
    swing(Root, side, -lean);
    swing(Root, up, yaw);
    swing(Root, ahead, -tilt);
    swing(Neck, side, 0.4 * lean);
    swing(Head, side, 0.6 * lean + chin);
    swing(Head, ahead, 0.5 * tilt);
    shift(Root, point(...pose.hip).sub(hips()));
    const axis = (v) => v3().fromArray(v).applyQuaternion(Q).normalize();
    for (const { L, foot, q: flat } of feet) {
      const s = L === "L" ? 1 : -1, leg = pose.leg(s);
      const fore = way(ahead, cos(leg.yaw), side, sin(leg.yaw)), a = leg.pitch - SOLE;
      const pole = way(fore, 1 - leg.bend, up, leg.bend, side, (leg.width ?? 0.16) * s);
      limb(bones[L + "_Thigh"], bones[L + "_Calf"], foot, point(...leg.at), pole);
      set(foot, flat);
      swing(foot, up, leg.yaw);
      aim(foot, spot(bones[L + "_Toe0"]).sub(spot(foot)),
        way(fore, cos(a), up, sin(a), side, 0.12 * s));
      if (leg.roll) { swing(foot, ahead, leg.roll); }

      const hand = pose.arm(s), fingers = axis(hand.fingers), palm = axis(hand.palm);
      const along = v3().crossVectors(palm, fingers).multiplyScalar(s).normalize();
      const wrist = point(...hand.at).addScaledVector(fingers, -KNUCKLES[0] * size * S.x)
        .addScaledVector(palm, -KNUCKLES[1] * size * S.x);
      if (hand.wheel) {
        const wheel = hands[s > 0 ? 0 : 1];
        wrist.lerp(wheel.wrist, hand.wheel);
        fingers.lerp(wheel.fingers, hand.wheel).normalize();
        palm.lerp(wheel.palm, hand.wheel).normalize();
        along.lerp(wheel.along, hand.wheel).normalize();
      }
      limb(bones[L + "_UpperArm"], bones[L + "_Forearm"], bones[L + "_Hand"], wrist,
        way(up, -1, side, 0.45 * s, ahead, -0.25));
      hold(L, { fingers, palm, along }, hand.curl);
    }
  }

  function base(frame, time) {
    stand();
    seated = true;
    for (const [bone, [b, r]] of saved) { b.copy(bone.position); r.copy(bone.quaternion); }
    for (const [value, curve] of curves) { value.fromArray(curve.evaluate(time % long)); }
    frame.decompose(O, Q, S);
    side.set(1, 0, 0).applyQuaternion(Q);
    up.set(0, 1, 0).applyQuaternion(Q);
    ahead.set(0, 0, 1).applyQuaternion(Q);
    const { Root, Neck, L_Thigh, R_Thigh } = bones;
    person.updateWorldMatrix(true, false);
    const size = person.getWorldScale(v3()).x * 100 / S.x; // 1: as tall as the recording
    turned(Root, facing(person).invert().premultiply(Q)); // the way the seat looks
    const hips = () => spot(L_Thigh).add(spot(R_Thigh)).multiplyScalar(0.5);
    const feet = ["L", "R"].map((L) => {
      const foot = bones[L + "_Foot"], at = spot(foot).sub(hips()).divideScalar(S.x);
      return { L, foot, q: facing(foot), x: at.dot(side), z: at.dot(ahead) };
    });

    const trunk = spot(Neck).sub(hips()).divideScalar(S.x), l = trunk.length();
    return { feet, hips, size, l, has: atan2(-trunk.dot(ahead), trunk.dot(up)) };
  }

  // round to whoever stands at the door, with a nod
  function gaze({ look = 0, nod = 0 }, k) {
    swing(bones.Neck, up, 0.3 * k * look);
    swing(bones.Head, up, 0.62 * k * look);
    swing(bones.Head, side, 0.16 * k * nod);
  }

  function sit(frame, seat, turn = 0, time = 0, transfer = null) {
    const { Root, Neck, Head } = bones, { wheel } = seat;
    const { feet, hips, size, l, has } = base(frame, time);
    // The seat goes up for a short driver. A taller one leans back under the roof.
    const hip = seat.hip ?? seat.top + HAUNCH * size * ratio;
    const above = spot(Head).sub(spot(Neck)).dot(up) / S.x + crown * size;
    const high = seat.crown ? seat.crown - hip - above : 0; // the neck, over the hips
    const low = seat.crown ? acos(clamp(high / l, 0, 1)) : 0;
    const back = min(STEEPEST, max(seat.lean ?? has, low));
    const lean = back - has, raise = clamp(high - l * cos(back), 0, RAISE);
    swing(Root, side, -lean);
    swing(Root, ahead, -0.05 * turn);
    swing(Neck, side, lean * 0.4);
    swing(Head, side, lean * 0.6);
    swing(Head, up, 0.22 * turn);
    shift(Root, point(0, hip + raise, 0).sub(hips()));
    const hands = wheel ? [1, -1].map((s) => {
      return grip(wheel, s * GRIP + turn * wheel.turn, s, size);
    }) : seat.hands?.map(({ x, y, z, s }) => ({
      s, wrist: point(x,y,z), fingers: way(ahead,1,up,-.27), palm: way(up,-1,ahead,-.27),
      along: side.clone().multiplyScalar(-s),
    })) ?? [];
    let slide = 0;
    for (const { wrist, s } of hands) {
      const [a, b, c] = ["UpperArm", "Forearm", "Hand"]
        .map((k) => spot(bones[(s > 0 ? "L_" : "R_") + k]));
      const reach = STRETCH * (a.distanceTo(b) + b.distanceTo(c)), to = wrist.clone().sub(a);
      const along = to.dot(ahead), across = to.lengthSq() - along * along;
      slide = max(slide, along - sqrt(max(0, reach * reach - across)));
    }
    // Extra headroom tilts the shoulders away from the wheel. Bring the seat forward.
    slide = min(slide, (SLIDE + max(0, crown - CROWN)) * S.x);
    if (transfer && transfer.t < 1) {
      const pose = atDoor(transfer, size, hip + raise, back, slide / S.x);
      fit(pose, size, feet, hips, back, hands);
      gaze(transfer, clamp((transfer.t - 0.72) / 0.28, 0, 1));
      poseChanged("drive");
      return;
    }
    if (slide) { shift(Root, ahead.clone().multiplyScalar(slide)); }
    if (transfer) { gaze(transfer, 1); }

    // the legs: on the floor under the knees, or with the soles on the pedals
    const floor = seat.floor ?? 0, pitch = wheel ? PEDAL : 0;
    for (const { L, foot, q: flat, x, z } of feet) {
      const s = L === "L" ? 1 : -1;
      if (lap) { swing(bones[L + "_Forearm"], side, -lap[L === "L" ? 0 : 1]); }
      // A short shin can swing freely above the floor.
      const sole = 0.105 * size * ratio;
      if (!wheel && ratio < 1 && spot(foot).sub(O).dot(up) / S.x > floor + sole) {
        swing(bones[L + "_Calf"], side, s * 0.09 * sin(3 * time));
        continue;
      }
      const to = wheel ? point(s * 0.12, floor + 0.125 * size, seat.feet)
        : point(x, floor + sole, z);
      limb(bones[L + "_Thigh"], bones[L + "_Calf"], foot, to, way(up, 1, side, 0.16 * s));
      set(foot, flat);
      aim(foot, spot(bones[L + "_Toe0"]).sub(spot(foot)),
        way(ahead, cos(pitch - SOLE), up, sin(pitch - SOLE), side, 0.12 * s));
    }
    for (const hand of hands) {
      const L = hand.s > 0 ? "L" : "R";
      limb(bones[L + "_UpperArm"], bones[L + "_Forearm"], bones[L + "_Hand"], hand.wrist,
        way(up, -1, side, 0.45 * hand.s, ahead, -0.25));
      hold(L, hand, seat.hands ? .36 : 1);
    }
    poseChanged(wheel ? "drive" : "sit");
  }
  function ride(frame, bike, transfer) {
    const { feet, hips, size, has } = base(frame, 0);
    fit(pedalling(bike, transfer, size), size, feet, hips, has);
    poseChanged("bike");
  }
  return { sit, stand, ride,
    get saddle() { return 0.89 + 0.77 * (person.scale.x * 100 - 1); } };
}

/* The people of the street's own cars ---- */

// Each figure's clothes and head as one sees them from afar, in the order of ADULTS.
const AFAR = [[0xb3566a, 0x9a7350], [0x3a261c, 0x4a3324], [0x8b877d, 0x6d5140],
  [0x4b4840, 0x9c8577], [0x33425c, 0x3a2820], [0x20458c, 0x5f4636],
  [0xbda079, 0x806b59], [0x662e2c, 0xb49b79], [0x2c2c2a, 0x39261d], [0x786959, 0x704e39],
  [0xd9dbe7, 0xc69777], [0x242125, 0x39241a], [0x8f2a25, 0x3d2821], [0x525c80, 0x814d39]];

// a skinned mesh as its skeleton holds it now: `out` gets its points, `turn` its normals
export function posed(mesh, out, turn) {
  const { position, normal, skinIndex, skinWeight } = mesh.geometry.attributes;
  const { boneMatrices: b } = mesh.skeleton;
  for (let i = 0; i < position.count; i++) {
    const x = position.getX(i), y = position.getY(i), z = position.getZ(i);
    const nx = normal.getX(i), ny = normal.getY(i), nz = normal.getZ(i);
    for (let k = 0; k < 4; k++) {
      const w = skinWeight.getComponent(i, k), o = skinIndex.getComponent(i, k) * 16;
      if (!w) { continue; }
      for (let c = 0; c < 3; c++) {
        out[i * 3 + c] += w * (b[o + c] * x + b[o + 4 + c] * y + b[o + 8 + c] * z + b[o + 12 + c]);
        if (!turn) { continue; }
        turn[i * 3 + c] += w * (b[o + c] * nx + b[o + 4 + c] * ny + b[o + 8 + c] * nz);
      }
    }
    if (!turn) { continue; }
    const l = Math.hypot(...turn.subarray(i * 3, i * 3 + 3)) || 1; // (the figure is in centimetres)
    for (let c = 0; c < 3; c++) { turn[i * 3 + c] /= l; }
  }
  return out;
}

/* loadDrivers(assets, people) → drivers, or null where a file did not come. people: [{name, female}].
   A driver is one of the figures in one of its ways to dress: all figures in the first way, then all
   in the second. For each driver, dyes: the top and the trousers (code, DYED: how the figure takes
   them), afar: the top and the head as one sees them from far off. map: the figures' picture.
   prepare(i) loads only an assigned driver. Until then bake returns null.
   bake(i, seat) → figure i at the wheel in this car, [near, middle]: geometry in the seat's frame,
   turned into the car's own. Its vertices move with the wheel, turned by t of its way (-1..1), by
   bend * t + bow * t * t, which keeps the hands on the rim. */
export async function loadDrivers(assets, people) {
  const clips = await Promise.all(SEATED.map((n) => assets.model(`real-clip-${n}.glb`)));
  const map = await assets.texture("real-drivers.webp");
  if (![map, ...clips].every(Boolean)) { return null; }
  map.flipY = false;
  map.anisotropy = 4;
  const figures = [], loads = [];
  function prepare(i) {
    const { name, female, crown } = people[i];
    return loads[i] ??= assets.model(`real-driver-${name}.glb`).then(model => {
      if (!model) { return; }
      model.scale.setScalar(0.01);
      const sitter = createSitter(model, clips[female ? 1 : 0].animations[0], crown);
      figures[i] = { model, sitter, levels: ["near", "far"].map(n => model.getObjectByName(n)) };
    });
  }
  function bake(i, { x, z, ...seat }) {
    if (!figures[i]) { prepare(i); return null; }
    const { model, sitter, levels } = figures[i];
    const frame = new THREE.Matrix4().makeRotationY(Math.PI / 2).setPosition(x, 0, z);
    const size = levels.map((mesh) => mesh.geometry.attributes.position.count * 3);
    const normals = size.map((n) => new Float32Array(n));
    const [middle, left, right] = [0, 1, -1].map((turn) => {
      sitter.sit(frame, seat, turn, 1.7 * i); // no two of them look quite the same way
      model.updateMatrixWorld(true);
      return levels.map((mesh, k) => {
        mesh.skeleton.update();
        return posed(mesh, new Float32Array(size[k]), turn ? null : normals[k]);
      });
    });
    sitter.stand();
    return levels.map(({ geometry: { index, attributes: { uv, _cloth: cloth } } }, k) => {
      const position = middle[k], n = size[k], part = new Uint8Array(n / 3 * 4);
      const bend = position.map((_, j) => (left[k][j] - right[k][j]) / 2);
      const bow = position.map((v, j) => (left[k][j] + right[k][j]) / 2 - v);
      for (let j = 0; j < n / 3; j++) { // the lower, the less light through the windows
        const sky = 0.35 + 0.6 * clamp((position[j * 3 + 1] - 0.55) / 0.5, 0, 1);
        part.set([cloth.getX(j), Math.round(sky * 255)], j * 4);
      }
      const g = new THREE.BufferGeometry().setIndex(index).setAttribute("uv", uv);
      for (const [name, data] of Object.entries({ position, normal: normals[k], bend, bow })) {
        g.setAttribute(name, new THREE.BufferAttribute(data, 3));
      }
      return g.setAttribute("part", new THREE.BufferAttribute(part, 4));
    });
  }
  const dyes = [], afar = [];
  for (const slot of [0, 1, 2, 3]) {
    people.forEach((_, i) => {
      const dye = fabric(i, slot), [top, head] = AFAR[i].map((hex) => new THREE.Color(hex));
      const { r, g, b } = top, light = r * 0.213 + g * 0.715 + b * 0.072;
      dyes.push(...dye);
      afar.push(dye[0].r ? dye[0].clone().multiplyScalar(light) : top, head);
    });
  }
  return { dyes, afar, code: DYED, map, prepare, bake };
}
