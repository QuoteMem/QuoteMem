/* The feet of a figure in the real skin (real.js): its legs play the recordings real-gait.js asks for, and a
   foot on the ground stays where it came down.

   A recording holds the ground only at its own speed, straight ahead and on level ground. In between, in a
   bend, on a kerb, setting off and stopping, the body goes another way than the recorded one did. So a foot
   keeps its spot from the moment it comes down until the gait lifts it; hip, knee and heel give way for it,
   and in the air it returns to where the recording has it, past the other leg. No hip or knee jumps for it.
   Whoever stands with a foot out of place, or turns on the spot, takes a step with it, one foot at a time.

   takeStride(scene, clip) → {times, way, start, down} for strideOf (real-gait.js)
   createFeet(figure) → feet; figure: {person (Rocketbox's skeleton in its first pose), mixer, actions, walks,
     steps, gait, posture}. feet.step(dt, legs, at, floor): one step of all its clips, then its feet.
     at: {x, y, z, yaw, slope} in metres, or null where no ground holds it.
     A mapped slope gives the rise per metre in x and z. The town has floor(x, z) for kerbs.
     figure.tread(foot), if there is one, hears of every foot that comes down: {ball, heel, level, side}. */

import * as THREE from "./three.js";
import { strideStart } from "./real-gait.js";
import { createPoses } from "./real-poses.js";

const { abs, acos, atan2, cos, exp, hypot, max, min, sin, sqrt } = Math;
const clamp = (x, a, b) => min(b, max(a, x));
const smooth = (x) => { const t = clamp(x, 0, 1); return t * t * (3 - 2 * t); };
const v3 = () => new THREE.Vector3(); const quat = () => new THREE.Quaternion();
const UP = new THREE.Vector3(0, 1, 0); const HINGE = new THREE.Vector3(0, 0, 1); // (a knee's own axis)
const LOW = 2.5; const STILL = 130; // cm, cm/s: a recorded foot this near its lowest and this slow over the ground is down
const NEAR = 0.012; const FACING = 0.1; // m, rad: a foot this near its place is there
const REACH = [0.94, 0.99]; // of a leg's length: it gives way from the first on, and never gets as long as the second
const ROLL = 0.6;        // rad: for that the heel comes up over the ball, so far at most,
const SINK = 0.04; const GIVE = 8; // m, 1/s: then the hips come down, so far at most and no faster
const TWIST = 0.8;       // rad: a foot turns against the body so far, then on its ball
const LEAD = 0.08;       // m: it comes down so far ahead of the recording at most
const LIFT = [0.025, 0.2, 0.07]; // m: how high a step goes: at least, by its length, at most
const LEAVE = [0.15, 0.4]; // of its way through the air a foot still goes from its spot, on the move and standing
const SOON = 0.12;       // cycles: a foot that comes down again before that stays down
const CLIMB = 0.8;       // m/s: a foot in the air goes up to a kerb
const RISE = 9;          // 1/s: how fast the body follows a kerb under it
const OVER = 0.02;       // m: a foot does not stand farther over on the other leg's side of the body,
const NARROW = 0.1;      // and in the air it passes the other foot so far on its own side
const STEP = 0.3;        // s: a step of one who stands
const FADE = 0.02;       // m/s, and rad/s ten times that: what is left of a step goes
const BEND = 22;         // rad/s: a knee turns no faster (in the recordings up to 20)
const DROP = 4.6;        // m/s down from a high backswing while the stride shortens
const JUMP = 0.3;        // m at once: it was set down there

/* A recording of a walk or a run: its way forward is taken out of the clip and goes to the body (left in,
   the figure runs ahead of its place and jumps back with every loop), and its feet say where a stride begins
   and, in cycles from the moment one stands under the body, from when to when it is down. `scene`: its bones */
export function takeStride(scene, clip) {
  const root = clip.tracks.find((t) => t.name === "Bip01.position");
  if (!root) { return null; }
  const times = Array.from(root.times); const way = times.map((_, i) => root.values[i * 3 + 2]);
  for (let i = 2; i < root.values.length; i += 3) { root.values[i] = 0; }
  const chain = legsOf(scene); const moments = 60; const mixer = new THREE.AnimationMixer(scene);
  const tracks = clip.tracks.filter((t) => /^Bip01(_Pelvis|_Spine|_[LR]_(Thigh|Calf|Foot))?\./.test(t.name));
  const action = mixer.clipAction(new THREE.AnimationClip("", clip.duration, tracks)).play();
  const rows = Array.from({ length: moments }, (_, i) => {
    action.time = clip.duration * i / moments; mixer.update(0); chain.read();
    return chain.legs.map(({ ankle, ball, heel }) => ({ ankle: ankle.z, ball: ball.clone(), heel: heel.clone() }));
  });
  mixer.stopAllAction(); mixer.uncacheRoot(scene);
  const start = strideStart(rows.map(([l, r]) => l.ankle - r.ankle));
  const ahead = (way[way.length - 1] - way[0]) / moments; const still = STILL * clip.duration / moments;
  const down = [0, 1].map((k) => {
    const row = (n) => rows[(Math.round((start + k / 2) * moments) + n + moments) % moments][k];
    const low = min(...rows.map((r) => min(r[k].ball.y, r[k].heel.y))) + LOW;
    return [-1, 1].map((to) => {
      let n = 0;
      for (; abs(n) < moments / 2; n += to) {
        const a = row(n); const b = row(n + to); const on = b.ball.y < b.heel.y ? "ball" : "heel";
        if (b[on].y > low || abs(b[on].z - a[on].z + to * ahead) > still) { break; }
      }
      return n / moments;
    });
  });
  const speed = (way[way.length - 1] - way[0]) / (100 * clip.duration);
  if (speed > 1.5) { balance(scene, clip, times, speed); }
  return { times, way, start, down };
}

// Match the arm drive to the opposite foot on the same sample of the recording.
// Work in figure axes (cm). Neither the mixer nor the foot solver needs a second clock.
function balance(scene, clip, times, speed) {
  const bone = name => scene.getObjectByName("Bip01_" + name);
  const back = bone("Spine1"), head = bone("Head");
  const run = smooth((speed - 2) / 3);
  const arms = [bone("L_UpperArm"), bone("R_UpperArm")];
  const elbows = [bone("L_Forearm"), bone("R_Forearm")];
  const hands = [bone("L_Hand"), bone("R_Hand")];
  const feet = [bone("L_Foot"), bone("R_Foot")];
  const curves = [back, head, ...arms, ...elbows].map(b => ({
    bone: b, track: clip.tracks.find(t => t.name === b.name + ".quaternion"),
    saved: quat(), keys: [],
  }));
  const mixer = new THREE.AnimationMixer(scene);
  const action = mixer.clipAction(clip).play();
  action.setLoop(THREE.LoopOnce, 1);
  action.clampWhenFinished = true;
  const across = new THREE.Vector3(1, 0, 0), v = v3(), q = quat();
  const z = b => b.getWorldPosition(v).z;
  const y = b => b.getWorldPosition(v).y;
  const gap = pair => z(pair[1]) - z(pair[0]);
  const rotate = (b, axis, angle) => {
    v.copy(axis).applyQuaternion(b.parent.getWorldQuaternion(q).invert());
    b.quaternion.premultiply(q.setFromAxisAngle(v, angle));
  };
  // Remove the average backward tilt, keeping the recorded rise and nod.
  let lean = 0;
  for (const t of times) {
    action.time = t; mixer.update(0);
    lean += z(head) - z(back);
  }
  const pitch = clamp((4 + run * 6 - lean / times.length) / 41, 0, 0.28);
  action.reset().play();
  for (const t of times) {
    action.time = t; mixer.update(0);
    for (const c of curves) { c.saved.copy(c.bone.quaternion); }
    const stride = gap(feet);
    rotate(back, across, pitch);
    const twist = clamp((gap(arms) + (0.07 + run * 0.06) * stride) / 36, -0.24, 0.24);
    rotate(back, UP, -twist);
    rotate(head, UP, twist * 0.8);
    rotate(head, across, -pitch * 0.48);
    const span = y(arms[0]) + y(arms[1]) - y(hands[0]) - y(hands[1]);
    const drive = clamp((0.66 * stride + gap(hands)) / max(span, 42), -0.56, 0.56);
    rotate(arms[0], across, -drive);
    rotate(arms[1], across, drive);
    // An elbow swept back above the ribs brings its hand up behind the shoulder.
    // Keep that hand low and let the other complete the forward swing.
    if (run) {
      const lift = arms.map((a, i) => atan2(z(elbows[i]) - z(a), y(a) - y(elbows[i])));
      for (let i = 0; i < 2; i++) {
        const reach = max(0, -1 - lift[1 - i]) * 0.65;
        rotate(arms[i], across, run * (lift[i] - clamp(lift[i] + reach, -1, 0.83)));
        rotate(elbows[i], across, run * max(0, -1 - lift[i]) * 0.62);
      }
    }
    for (const c of curves) { c.keys.push(...c.bone.quaternion.toArray()); }
    // The mixer only writes changed tracks, including at the loop seam.
    for (const c of curves) { c.bone.quaternion.copy(c.saved); }
  }
  mixer.stopAllAction();
  mixer.uncacheRoot(scene);
  for (const c of curves) {
    c.track.times = new Float32Array(times);
    c.track.values = new Float32Array(c.keys);
  }
}

/* The bones that carry the feet, followed by hand from the figure's own origin (cm): a frame needs these few only,
   long before three.js works out all of them. `sole`: how high a ball is over flat ground */
function legsOf(person) {
  const bone = (name) => person.getObjectByName("Bip01" + name);
  const trunk = ["", "_Pelvis", "_Spine"].map(bone); const at = v3(); const turned = quat(); const v = v3();
  const legs = ["L", "R"].map((side) => {
    const [thigh, calf, foot, toe] = ["Thigh", "Calf", "Foot", "Toe0"].map((k) => bone(`_${side}_${k}`));
    return { thigh, calf, foot, toe, hip: v3(), knee: v3(), ankle: v3(), ball: v3(), heel: v3(), qThigh: quat(), qCalf: quat(), qFoot: quat(), upper: 0, lower: 0 };
  });
  function read() {
    at.set(0, 0, 0); turned.identity();
    for (const b of trunk) { at.add(v.copy(b.position).applyQuaternion(turned)); turned.multiply(b.quaternion); }
    for (const l of legs) {
      l.upper = l.calf.position.length(); l.lower = l.foot.position.length();
      l.hip.copy(l.thigh.position).applyQuaternion(turned).add(at); l.qThigh.copy(turned).multiply(l.thigh.quaternion);
      l.knee.copy(l.calf.position).applyQuaternion(l.qThigh).add(l.hip); l.qCalf.copy(l.qThigh).multiply(l.calf.quaternion);
      l.ankle.copy(l.foot.position).applyQuaternion(l.qCalf).add(l.knee); l.qFoot.copy(l.qCalf).multiply(l.foot.quaternion);
      l.ball.copy(l.toe.position).applyQuaternion(l.qFoot).add(l.ankle);
      l.heel.set(l.toe.position.x, -0.45 * l.toe.position.y, 0).applyQuaternion(l.qFoot).add(l.ankle);
    }
  }
  read();
  return { legs, turned, root: trunk[0], read, sole: min(...legs.map((l) => l.ball.y)) };
}

export function createFeet(figure) {
  const { person } = figure; const chain = legsOf(person); const { root } = chain;
  const feet = chain.legs.map((b, side) => ({
    b, side, outward: side ? -1 : 1,                 // (across, its own side is this way)
    down: true, x: 0, z: 0, twist: 0,                // how far it is off the recording (m, in the figure's own axes; rad)
    from: { x: 0, z: 0, twist: 0 }, lead: { x: 0, z: 0, twist: 0 }, // where that was when it was lifted, and where it goes
    part: 0, next: 0, early: false, fell: false,     // of its way through the air; cycles left; down before the gait says so; just now
    reach: 0.3, above: 0, bent: 0,                   // m before the body where it came down last; cm over the ground; its knee (rad)
    level: 0, ball: { x: 0, z: 0 }, heel: { x: 0, z: 0 }, // the ground it is on, and where it was drawn last (m)
    to: v3(), size: 0, roll: quat(), rolls: false,   // where its ankle goes (cm), the leg's length for it, and the heel's way up
  }));
  const moved = [root.position, ...chain.legs.flatMap((b) => [b.thigh, b.calf, b.foot, b.toe].map((o) => o.quaternion))];
  const arms = ["L", "R"].map(side => ["UpperArm", "Forearm"].map(name =>
    person.getObjectByName("Bip01_" + side + "_" + name)));
  for (const bone of arms.flat()) { if (bone) { moved.push(bone.quaternion); } }
  let poses;
  moved.push(root.quaternion);
  const given = moved.map((o) => o.clone()); // what the clips gave them: a mixer writes only what changes
  let held = false; let known = false; let idle = true; let flew = false;
  let low = 0; let late = 0; // how far the hips are down for a foot (cm), and the body behind the ground under it (m)
  const last = { x: 0, y: 0, z: 0, yaw: 0 }; const ahead = { x: 0, z: 0 };
  const spot = v3(); const aim = v3(); const v = v3(); const q = quat(); const p = quat(); const calf = quat();

  // the recordings of its legs, each in its share and at the moment of the stride, over whatever else plays
  function play({ mixer, actions, walks, steps, gait }, legs) {
    const share = legs && gait ? legs.weight : 0;
    // (their time is set by hand, so isRunning() is always false for them)
    if (!share && !steps.some((a) => a?.isScheduled())) { return; }
    for (const key in actions) { actions[key].weight = 1 - share; }
    walks.forEach((clip, i) => {
      const part = share && legs.shares[i];
      if (!part) { if (steps[i]?.isScheduled()) { steps[i].stop(); } return; }
      const a = steps[i] ??= mixer.clipAction(clip);
      if (!a.isScheduled()) { a.reset(); a.timeScale = 0; a.play(); }
      a.weight = part; a.time = gait.time(i, legs.phase);
    });
  }

  const off = (f) => abs(f.x) + abs(f.z); const amiss = (f) => off(f) > NEAR || abs(f.twist) > FACING;
  const knee = ({ upper, lower }, d) => acos(clamp((d * d - upper * upper - lower * lower) / (2 * upper * lower), -1, 1));
  // (where a wall begins, or the ground is not known yet, it is as high as under the body)
  const ground = (o, y, floor) => { const h = floor ? floor(o.x, o.z) : y; return abs(h - y) < 0.35 ? h : y; };
  // Height of the pivot when the lower end of the tilted sole touches the street.
  function support(f, pivot, at, s) {
    return max(ground(f.ball, at.y, at.surface) - (f.b.ball.y - pivot.y) * s,
      ground(f.heel, at.y, at.surface) - (f.b.heel.y - pivot.y) * s);
  }
  // ball and heel as they are drawn, turned round `pivot` (cm from the figure's origin → m), and the ground under them
  function put(f, pivot, at, floor) {
    const s = person.scale.x; const a = cos(f.twist); const b = sin(f.twist); const c = cos(at.yaw); const n = sin(at.yaw);
    for (const k of ["ball", "heel"]) {
      const x = f.b[k].x - pivot.x; const z = f.b[k].z - pivot.z;
      const u = (pivot.x + x * a + z * b) * s + f.x; const w = (pivot.z - x * b + z * a) * s + f.z;
      f[k].x = at.x + u * c + w * n; f[k].z = at.z - u * n + w * c;
    }
    if (at.surface) { return support(f, pivot, at, s); }
    if (at.slope) {
      const point = pivot === f.b.ball ? f.ball : f.heel;
      return at.y + at.slope.x * (point.x - at.x) + at.slope.z * (point.z - at.z);
    }
    return max(ground(f.ball, at.y, floor), ground(f.heel, at.y, floor));
  }

  function hold(dt, at, legs, floor) {
    const way = hypot(at.x - last.x, at.z - last.z);
    const { gait } = figure; const goes = legs && gait ? legs.weight : 0; const s = person.scale.x;
    if (!known || way > JUMP + 8 * dt) {
      low = late = 0; known = idle = true; Object.assign(last, at);
    }
    const turn = atan2(sin(at.yaw - last.yaw), cos(at.yaw - last.yaw));
    const tilted = at.slope && (at.slope.x || at.slope.z);
    const still = !goes && way < 1e-5 && abs(turn) < 1e-5;
    if (dt <= 0 || (idle && still && at.y === last.y && !tilted)) { return; }
    chain.read();
    if (idle) { // its feet are where the clips have them
      for (const f of feet) {
        Object.assign(f, { down: true, x: 0, z: 0, twist: 0 }); Object.assign(f.lead, { x: 0, z: 0, twist: 0 });
        f.level = put(f, f.b.ball, last, floor); f.bent = knee(f.b, f.b.ankle.distanceTo(f.b.hip));
        if (flew) { figure.tread?.(f); }
      }
      idle = flew = false;
    }
    const c = cos(at.yaw); const n = sin(at.yaw); let sink = 0; let done = true;
    const dx = tilted ? at.slope.x * c - at.slope.z * n : 0;
    const dz = tilted ? at.slope.x * n + at.slope.z * c : 0;
    const rise = at.y - last.y; const before = late;
    late = floor ? (late - rise) * exp(-RISE * dt) : 0; // (without a floor of its own the ground under it goes up evenly)
    const climb = CLIMB * dt + abs(rise + late - before); // no foot falls behind on a slope
    for (const f of feet) {
      const { b } = f; const pivot = b.ball.y < b.heel.y ? b.ball : b.heel; const was = f.next;
      const recorded = pivot.y;
      const tip = min(0, b.ball.y + (b.ball.y - b.heel.y) / 3 - recorded);
      if (tilted) {
        // Bend turns the planted shoe about vertical. Tilt in the shoe's frame.
        q.setFromUnitVectors(UP, v.set(-dx, 1, -dz).applyAxisAngle(UP, -f.twist).normalize());
        b.qFoot.premultiply(q);
        b.ball.sub(b.ankle).applyQuaternion(q).add(b.ankle);
        b.heel.sub(b.ankle).applyQuaternion(q).add(b.ankle);
      }
      f.next = goes ? gait.lands(legs.shares, legs.phase, f.side) : 0;
      if (f.down) {
        const other = feet[1 - f.side]; const up = goes && f.next > SOON && !gait.stands(legs.shares, legs.phase, f.side);
        const across = f.outward * (b.ankle.x * s + f.x) < -OVER; f.early &&= up;
        const pivoting = other.down && abs(turn) > dt && abs(f.twist) > TWIST * 0.75;
        if (goes ? across || pivoting || (up && (!f.early || hypot(f.x, f.z) > LEAD))
          : amiss(f) && other.down && (f.side || off(f) + abs(f.twist) / 4 > off(other) + abs(other.twist) / 4)) {
          f.down = false; f.part = 0;
          for (const k in f.from) { // it comes down as far ahead as it stays behind while it stands
            const most = k === "twist" ? TWIST / 2 : LEAD; f.from[k] = f[k]; f.lead[k] = goes ? clamp((f.lead[k] - f[k]) / 2, -most, most) : 0;
          }
        }
      } else { // as far as the gait says; one who comes to a stand does not wait for it
        const own = (dt / STEP) * (1 - goes) + abs(turn) / (4 * STEP);
        const walked = !goes || !was ? 0 : f.next > was + 0.5 ? 1 : (1 - f.part) * max(0, 1 - f.next / was);
        f.early = own > walked; f.part += max(own, walked);
        // A low heel can touch in the last frame before the recorded landing.
        if (f.part >= 1 || (goes && f.next <= was - f.next && f.above * s <= LIFT[0])) {
          f.down = f.fell = true; f.reach = b.ball.z * s;
        }
      }
      const { part } = f; const stays = f.down ? 1 : 1 - smooth(part / (LEAVE[0] * goes + LEAVE[1] * (1 - goes)));
      const on = pivot === b.ball ? f.ball : f.heel; let x = on.x - at.x; let z = on.z - at.z; // off the recording, if it stays there
      // Hold the shoe's direction too. A pivot at the heel alone lets the toes sweep.
      const delta = atan2(f.ball.x - f.heel.x, f.ball.z - f.heel.z)
        - at.yaw - atan2(b.ball.x - b.heel.x, b.ball.z - b.heel.z);
      const stay = { x: x * c - z * n - pivot.x * s, z: x * n + z * c - pivot.z * s,
        twist: clamp(atan2(sin(delta), cos(delta)), -TWIST, TWIST) };
      let up = 0;
      if (f.down && still && !amiss(f)) { // the rest of a step
        const left = 1 - FADE * dt / max(1e-9, off(f), abs(f.twist) / 10); for (const k in stay) { f[k] *= left < 0.02 ? 0 : left; }
      } else if (f.down) { Object.assign(f, stay); } else {
        // Let the recording pass the other leg freely between release and landing.
        for (const k in stay) {
          const free = f.from[k] * (1 - smooth(2 * part))
            + f.lead[k] * goes * smooth(2 * part - 1);
          f[k] = free + (stay[k] - free) * stays;
        }
        const other = feet[1 - f.side]; const room = f.outward * ((b.ankle.x - other.b.ankle.x) * s + f.x - other.x);
        if (room < NARROW) { f.x += f.outward * (NARROW - room) * (1 - stays) * (other.down ? 1 : 0.5); }
        up = min(LIFT[2], LIFT[0] + LIFT[1] * hypot(f.from.x, f.from.z)) * (1 - stays) * (part < 0.5 ? 1 : goes * (1 - (2 * part - 1) ** 4) + (1 - goes) * smooth(2 - 2 * part));
      }
      let level = put(f, pivot, at, floor);
      if (floor && !f.down && was > f.next) { // up to where it will come down
        const soon = f.next / (was - f.next); ahead.x = at.x + (at.x - last.x) * soon + n * f.reach; ahead.z = at.z + (at.z - last.z) * soon + c * f.reach;
        level = max(level, ground(ahead, at.y, floor));
      }
      f.level = floor ? f.level + clamp(level - f.level, -climb, climb) : level;
      const a = cos(f.twist); const d = sin(f.twist); x = b.ankle.x - pivot.x; z = b.ankle.z - pivot.z;
      const high = (recorded + tip * (1 - stays) - chain.sole) * s;
      f.above = max(high, up, f.down ? 0 : f.above * s - DROP * dt) / s;
      f.to.set(pivot.x + x * a + z * d + f.x / s,
        b.ankle.y + recorded - pivot.y + (f.level - at.y - high) / s + f.above,
        pivot.z - x * d + z * a + f.z / s);
      // the leg gives way: the heel, then the hips
      const long = b.upper + b.lower; const now = b.ankle.distanceTo(b.hip);
      const soft = max(now, REACH[0] * long); const most = min(long - 0.05, max(now, REACH[1] * long));
      v.copy(b.hip); v.y += late / s; const far = v.distanceTo(f.to);
      f.size = far > soft && most - soft > 0.01 ? most - (most - soft) * exp((soft - far) / (most - soft)) : max(soft, most);
      f.rolls = far > f.size;
      if (f.rolls && !f.down && part > 0.5) { // it comes down no farther off than the leg reaches
        x = f.to.x - v.x; z = f.to.z - v.z;
        // The line back towards the hip follows the slope. Stop where the leg reaches.
        const rise = dx * x + dz * z, span = x * x + z * z;
        const length = span + rise * rise, dot = span + rise * (f.to.y - v.y);
        const left = dot * dot - length * (far * far - f.size * f.size);
        const less = length ? clamp((dot - sqrt(max(0, left))) / length, 0, 1) : 0;
        x *= less; z *= less;
        f.to.x -= x; f.to.z -= z; x *= s; z *= s; f.x -= x; f.z -= z; f.rolls = !less;
        for (const o of [f.ball, f.heel]) { o.x -= x * c + z * n; o.z -= z * c - x * n; }
        if (less && at.surface) {
          const y = support(f, pivot, at, s);
          f.to.y += (y - f.level) / s;
          f.level = y;
        } else { f.to.y -= rise * less; }
      }
      if (f.rolls) {
        spot.copy(b.ball).sub(b.ankle).applyAxisAngle(UP, f.twist); aim.copy(f.to).add(spot); spot.negate(); v.sub(aim); // from the ball
        const r = spot.length(); const h = v.length();
        const angle = max(0, spot.angleTo(v) - acos(clamp((r * r + h * h - f.size * f.size) / (2 * r * h), -1, 1)));
        f.roll.setFromAxisAngle(v.cross(spot).normalize().negate(), min(ROLL, angle));
        f.to.copy(aim).add(spot.applyQuaternion(f.roll));
      }
      if (f.down) {
        const deep = sqrt(max(0, f.size * f.size - (f.to.x - b.hip.x) ** 2 - (f.to.z - b.hip.z) ** 2)); // as low as the leg reaches there
        sink = max(sink, min(SINK / s, b.hip.y + late / s - f.to.y - deep));
      }
      if (!f.down || f.x || f.z || f.twist || f.level !== level) { done = false; }
      if (f.fell) { f.fell = false; figure.tread?.(f); }
    }
    low += (sink - low) * (1 - exp(-GIVE * dt));
    if (abs(late) < 1e-4) { late = 0; }
    if (!sink && low < 0.01) { low = 0; }
    Object.assign(last, at); idle = done && !goes && !low && !late;
    root.position.y += late / s - low;
    for (const f of feet) { bend(f, late / s - low, BEND * dt); }
  }

  // hip and knee bring the ankle where it belongs; the foot keeps its own slant, and its toes stay flat when it rolls
  // (each bone is written once: with every write three.js works out its Euler angles)
  function bend(f, raised, most) {
    const { b, to, twist, size, roll, rolls } = f;
    spot.copy(b.hip); spot.y += raised; aim.copy(to).sub(spot); const long = min(aim.length(), size); aim.normalize();
    // (the knee takes its time, but no foot goes into the ground for it)
    f.bent = max(clamp(knee(b, long), f.bent - most, f.bent + most), knee(b, long - f.above / aim.y));
    calf.copy(b.calf.quaternion).multiply(q.setFromAxisAngle(HINGE, knee(b, b.ankle.distanceTo(b.hip)) - f.bent));
    v.copy(b.foot.position).applyQuaternion(calf).add(b.calf.position).applyQuaternion(b.qThigh).normalize();
    p.setFromUnitVectors(v, aim).premultiply(q.setFromAxisAngle(aim, -twist / 2)).multiply(b.qThigh); // the thigh, from the figure's origin
    b.thigh.quaternion.copy(q.copy(chain.turned).invert().multiply(p)); b.calf.quaternion.copy(calf);
    p.multiply(calf).invert(); q.setFromAxisAngle(UP, twist).multiply(b.qFoot);
    if (rolls) { p.multiply(roll); b.toe.quaternion.copy(calf.copy(q).invert().multiply(roll.invert()).multiply(q).multiply(b.toe.quaternion)); }
    b.foot.quaternion.copy(p.multiply(q));
  }

  // Rotation about the hips. A loose arm trails the shoulder, then pushes the body up.
  function tumble(u) {
    const fly = min(1, u.age / u.duration);
    const rise = smooth((u.rest - u.recovery + 1.15) / 1.1);
    const turn = Math.PI * (u.duration > 0.55 ? 2.5 : 0.5);
    const roll = smooth(fly) * turn - rise * Math.PI / 2;
    const down = smooth(fly) * (1 - rise);
    const brace = sin(rise * Math.PI);
    const loose = sin(fly * Math.PI);
    chain.read();
    chain.legs.forEach((b, i) => {
      const lag = sin(13 * u.age + i * 3.1) * loose;
      const knee = (0.28 + 0.22 * i) * down + loose + lag * 0.4 + brace * (i ? 1 : 1.6);
      v.set(1, 0, 0).applyQuaternion(q.copy(chain.turned).invert());
      b.thigh.quaternion.premultiply(p.setFromAxisAngle(v, -knee * (i ? 0.44 : 0.84)));
      b.calf.rotateZ(-knee);
      b.foot.rotateZ(knee * 0.35);
      arms[i][0]?.rotateY((i ? 1 : -1) * (0.57 * down + lag * 0.6 + loose));
      arms[i][0]?.rotateZ(0.92 * brace + 0.6 * lag);
      arms[i][1]?.rotateZ(-down * 0.55 - (loose + brace) * 0.76);
    });
    root.quaternion.premultiply(q.setFromAxisAngle(v.set(1, 0, 0), roll));
    root.rotateY(0.48 * loose + 0.11 * down);
    root.position.y *= 1 - 0.78 * down - 0.12 * brace;
  }

  return {
    step(dt, legs, at, floor, air, walk) {
      if (held && !dt && at && !walk?.posture?.depth) { return; }
      if (held) { held = false; moved.forEach((o, i) => o.copy(given[i])); }
      play(figure, legs); figure.mixer.update(dt);
      figure.posture?.apply(1 - (legs?.weight || 0));
      const pose = walk?.posture;
      if (!poses && ((air && !air.recovery) || walk?.landing || pose?.depth)) {
        poses = createPoses(person);
        for (const b of poses.extra) {
          moved.push(b.quaternion);
          given.push(b.quaternion.clone());
        }
      }
      if (at || air || walk?.landing || pose?.depth) {
        moved.forEach((o, i) => given[i].copy(o));
        held = true;
      }
      flew ||= Boolean(air);
      if (at && !(pose?.depth >= 1)) { hold(dt, at, legs, floor); }
      else { known = false; }
      if (air?.recovery) { tumble(air); }
      else if (pose?.depth) { poses.low(pose, at, floor); }
      else if (air || walk?.landing) { poses.jump(air, walk?.landing); }
    },
  };
}
