/* The shop's assistant (real-shop-room.js has one): out from behind the counter, up to the guest,
   a hand held out to the piece that is meant, and a few words about it. What there is to say, and
   the memory behind it, is real-shop.js's.

   createClerk({ home, start, gait, walls, others, wish }) → the way they go, plain data in
   the walk's own metres, so it is tested in Node:
     step(dt, guest, reduced): guest = { x, z, yaw, moving, narrow (the picture is) }
     enter(): a visit begins; meet(): the guest speaks to them; dismiss(): "Just looking"
     walk (real-walk.js), says (what say() gave, while it is said, or null), shows (what the hand is held out to),
     out (somewhere else than at the counter).
   wish(guest, told): what there would be to say now, or null: { key (said once in a visit),
     at (where the piece is), beside (the guest has something on: not before the camera),
     stand (wait at the piece, off it), soft (only once nothing else is being said),
     say() → { text, why, ok(): it may still be said } }.
   others(): who and what they keep off besides the guest, [{x, z, r}].

   createStaff(ctx) → Promise of the clerk with a body, or null without one. */

import * as THREE from "./three.js";
import { dressPerson, personContact } from "./real-people.js";
import { ADULTS } from "./figure-cast.js";
import { angleTo, createWalker, createWalls } from "./real-walk.js";
import { createFeet } from "./real-feet.js";
import { directions } from "./real-life.js";

const { abs, atan2, cos, exp, hypot, max, min, sin } = Math;
// rad off the way the guest looks, and m: where one stands who is spoken to, trying something on,
// or still on the way to the piece
const SIDES = [0.75, 0.5, 1.05, 1.4, 0.25, 1.9, 2.4], POSE = [1.25, 1.5, 1.05, 1.8, 2.2];
// the same in a narrow picture, which shows little beside the guest
const AHEAD = [0.5, 0.4, 0.65, 0.85, 1.05, 1.4, 1.9, 2.4], BEHIND = [2.55, 2.4, 2.7, 2.2, 1.8, 1.25];
const ROUND = [0.95, 1.3, 0.6, 1.7, 2.2], REACH = [1.35, 1.15, 1.6], STAND = [1.15, 1.4, 0.95];
const CALM = 0.5;   // s the guest has stood still before anybody comes up
const FAR = 3.4;    // m: farther off nobody is spoken to
const ROOM = 0.62;  // m they keep off everybody
const IDLE_S = 16;  // s with nobody near, and back to the counter
const SHOW_S = 7;   // s a hand is held out
// with the shirt and tie dark trousers, not denim; a suit stays as it is
const SMART = { top: { value: new THREE.Color(1, 1, 1) }, legs: { value: new THREE.Color(0.16, 0.17, 0.21) } };
const PACE = Object.freeze({ accel: 1.7, brake: 1.25 });
const gap = (a, b) => hypot(a.x - b.x, a.z - b.z);
const toward = (a, b) => atan2(b.x - a.x, b.z - a.z);
// how near p is to the line from a to b
const off = (p, a, b) => {
  const x = b.x - a.x, z = b.z - a.z, l = x * x + z * z || 1;
  const k = max(0, min(1, ((p.x - a.x) * x + (p.z - a.z) * z) / l));
  return hypot(p.x - a.x - x * k, p.z - a.z - z * k);
};

export function createClerk({ home, start = home, gait, walls, others, wish }) {
  const walk = createWalker(home), told = new Set();
  let task = null, says = null, shows = null, still = 0, rest = 0, tick = 0, wait = 0;
  let was = null, left = false, out = false, about = null, held = 0;
  const { open } = walls;
  const circles = () => [...others(), { x: about.x, z: about.z, r: ROOM }];

  // the best place to speak from: near to where they are, clear, and not between guest and piece
  function spot(guest, { at, beside, stand }) {
    const from = stand ? at : guest, turn = stand ? toward(at, guest) : guest.yaw;
    const found = [], crowd = others(), { narrow } = guest, much = narrow ? 1.5 : 0.45;
    (beside ? narrow ? BEHIND : POSE : stand ? ROUND : narrow ? AHEAD : SIDES).forEach((side, i) => {
      // (what they say is written on the left of the picture: rather on the right of it, then)
      for (const [a, less] of [[turn + side, beside ? 0 : 0.6], [turn - side, beside ? 0.6 : 0]]) {
        for (const r of stand ? STAND : REACH) {
          const p = { x: from.x + sin(a) * r, z: from.z + cos(a) * r };
          if (!open(p.x, p.z, 0.34) || gap(p, guest) < 0.9 || crowd.some((o) => gap(o, p) < o.r + 0.2) ||
              (!stand && !open((p.x + from.x) / 2, (p.z + from.z) / 2, 0.12)) ||
              (at && off(p, guest, at) < 0.45)) { continue; }
          found.push({ ...p, cost: gap(walk, p) + i * much + less });
          break;
        }
      }
    });
    const best = found.sort((a, b) => a.cost - b.cost)[0];
    return best && { x: best.x, z: best.z, yaw: look(best, guest, at) };
  }
  // to the guest, and a little to the piece
  function look(p, guest, at) {
    const yaw = toward(p, guest), aside = at ? angleTo(yaw, toward(p, at)) : 0;
    return yaw + max(-0.45, min(0.45, aside * 0.4));
  }
  function go(next, guest, reduced) {
    const at = spot(guest, next);
    if (!at) { task = null; tick = 1; return; } // no room there just now
    task = { ...next, said: false, from: { x: guest.x, z: guest.z } };
    says = shows = null; rest = 0; out = true;
    set(at, reduced);
  }
  function set(at, reduced) {
    if (reduced) { walk.put(at.x, at.z); walk.yaw = at.yaw; }
    walk.go(at, circles, walls);
  }
  function stop(guest) { // within a step
    const at = walk.moving ? walk.on(0.35) : walk;
    walk.go({ x: at.x, z: at.z, yaw: toward(at, guest) }, circles, walls);
  }
  function back(reduced) { task = says = shows = null; out = false; set(home, reduced); }

  function think(guest, reduced) {
    const next = left ? null : wish(guest, told);
    if (task && !task.said) { // on the way to somebody, who may have gone on
      if (next?.key === task.key) {
        if (still > CALM && gap(guest, task.from) > 0.6) { go(next, guest, reduced); }
        return;
      }
      task = null; stop(guest);
    }
    if (next && still > CALM && !(next.soft && says)) { go(next, guest, reduced); return; }
    if (!out) { return; }
    if (left || rest > IDLE_S) { back(reduced); return; }
    // whoever stands near is looked at
    if (!walk.moving && gap(walk, guest) < FAR + 1) {
      const yaw = look(walk, guest, shows);
      if (abs(angleTo(walk.yaw, yaw)) > 0.35) { walk.goal().yaw = yaw; }
    }
  }
  function step(dt, guest, reduced = false) {
    about = guest;
    still = guest.moving || (was !== null && abs(angleTo(was, guest.yaw)) > 0.02) ? 0 : still + dt;
    was = guest.yaw;
    if (says && ((says.left -= dt) <= 0 || gap(walk, guest) > FAR || !says.ok())) {
      says = null;
    }
    if (shows && (held -= dt) <= 0) { shows = null; }
    rest = walk.moving || says || gap(walk, guest) < FAR ? 0 : rest + dt;
    if ((tick -= dt) <= 0) { tick = 0.2; think(guest, reduced); }
    // somebody steps into their way: they wait, then find another
    const x = walk.x + sin(walk.yaw) * 0.5, z = walk.z + cos(walk.yaw) * 0.5;
    const blocked = walk.walking && [guest, ...others()].some((o) => hypot(o.x - x, o.z - z) < 0.42);
    walls.refill?.(); // (a wide look round the furniture takes a few steps)
    wait = blocked || walk.held ? wait + dt : 0;
    if (wait > 0.9) { wait = 0; walk.again(); }
    walk.step(dt, { gait, reduced, yieldTo: blocked ? 0 : 1,
      motion: { ...PACE, speed: min(2, 1.25 + walk.left() * 0.12) } });
    if (task && !task.said && !walk.moving && (walk.lost || walk.off() < 0.3)) {
      task.said = true; told.add(task.key);
      const words = gap(walk, guest) < FAR || task.stand ? task.say?.() : null;
      shows = task.at ?? null; held = SHOW_S;
      if (words) { says = { ...words, left: 6 + (words.text.length + (words.why || "").length) / 18 }; }
    }
    return Boolean(walk.moving);
  }
  return { walk, step,
    enter() {
      told.clear(); task = says = shows = null; left = false; still = rest = tick = wait = 0; was = null;
      walk.put(start.x, start.z); walk.yaw = start.yaw; walk.goal().yaw = start.yaw; out = start !== home;
    },
    leave() { task = says = shows = null; out = false; walk.put(home.x, home.z); walk.yaw = walk.goal().yaw = home.yaw; },
    meet(guest) { task = says = null; rest = 0; stop(guest); },
    dismiss() { left = true; tick = 0; },
    get says() { return says; }, get shows() { return shows; }, get out() { return out; },
    get left() { return left; } };
}

/* An arm held out. The clips move it; for as long as something is shown it goes there instead. */
function createArm(person, side) {
  const [upper, fore, hand] = ["UpperArm", "Forearm", "Hand"]
    .map((k) => person.getObjectByName(`Bip01_${side}_${k}`));
  if (!upper || !fore || !hand) { return null; }
  const bones = [upper, fore], given = bones.map((b) => b.quaternion.clone());
  const a = new THREE.Vector3(), b = new THREE.Vector3(), to = new THREE.Vector3();
  const q = new THREE.Quaternion(), p = new THREE.Quaternion(), none = new THREE.Quaternion();
  let held = false;
  function aim(bone, child, want, k) {
    child.getWorldPosition(b).sub(bone.getWorldPosition(a)).normalize();
    q.setFromUnitVectors(b, want);
    q.slerpQuaternions(none, q.clone(), k);
    bone.parent.getWorldQuaternion(p);
    bone.quaternion.premultiply(p.clone().invert().multiply(q).multiply(p));
  }
  return {
    release() { if (held) { bones.forEach((o, i) => o.quaternion.copy(given[i])); held = false; } },
    hold({ x, z }, k) { // (a mixer writes only what changes: what the clips gave is put back)
      bones.forEach((o, i) => given[i].copy(o.quaternion));
      held = true;
      aim(upper, fore, to.set(x * 0.62, -0.8, z * 0.62).normalize(), k);
      aim(fore, hand, to.set(x, -0.06, z).normalize(), k);
    },
  };
}

/* ctx: { group (the hall, AWAY from the plan's middle), away, home, start (in the hall's metres),
   city, world, look, clone, over, wish } */
export async function createStaff({ group, away, home, start, city, world, look, clone, over, wish }) {
  const { cast } = world, body = new THREE.Group(), { x: hx, z: hz } = home;
  body.position.set(hx, 0, hz); body.rotation.y = home.yaw;
  const wears = ["Business_Female_02", "Business_Female_01", "Business_Male_07"]
    .map((name) => ADULTS.findIndex((a) => a.name === name));
  const pick = wears.find((i) => !world.worn(i)) ?? wears[0], g = ADULTS[pick].female ? 1 : 0;
  const model = await Promise.all([cast.base(pick), cast.ready]).then(([b]) => b).catch(() => null);
  if (!model || over()) { return null; }
  const person = clone(model), mixer = new THREE.AnimationMixer(person);
  dressPerson(person, g ? undefined : SMART);
  person.scale.setScalar(0.01);
  body.add(person); group.add(body);
  const act = (name) => { const c = cast.clips.get(name); return c && mixer.clipAction(c); };
  const actions = { idle: act(cast.IDLES[g][0]), talk: act(cast.CLIPS.talk?.[g]) };
  if (actions.idle && actions.talk && cast.say) { actions.talk = cast.say({ actions, mixer }); }
  for (const key in actions) { if (!actions[key]) { delete actions[key]; } }
  actions.idle?.play();
  const figure = { person, mixer, actions, walks: [], steps: [], gait: null, ...cast.steps?.(g, 0.01) };
  const feet = figure.gait ? createFeet(figure) : null;
  const arms = { L: createArm(person, "L"), R: createArm(person, "R") };
  const contact = personContact(body, person, cast.contact);
  mixer.update(0); contact.update();

  const toWalk = (p) => ({ ...city.world(away + p.x, p.z), yaw: p.yaw + city.angle });
  const others = () => {
    const list = (world.visit?.people ?? []).map(({ sub: { body: { walk: w } } }) => ({ x: w.x, z: w.z, r: 0.5 }));
    const eye = look.camera?.position; // nobody walks through the picture
    if (eye) { list.push({ x: eye.x / world.M, z: eye.z / world.M, r: 0.45 }); }
    return list;
  };
  const clerk = createClerk({ home: toWalk(home), start: toWalk(start), gait: figure.gait, others, wish,
    walls: createWalls(city.open, directions) });
  const way = new THREE.Vector3();
  let now = null, ends = 0, spoke = null, held = 0, arm = null;
  function gesture(key) {
    const next = actions[key], { idle } = actions;
    if (!next || !idle || look.reducedMotion) { return; }
    now?.stop();
    next.reset().setLoop(THREE.LoopOnce).play();
    next.crossFadeFrom(idle.reset().play(), 0.35, false);
    now = next; ends = next.getClip().duration - 0.45;
  }
  function rest(fade) {
    if (!now) { return; }
    actions.idle.reset().play().crossFadeFrom(now, fade, false);
    now = null;
  }
  const meets = () => {
    const { x, z, yaw, moving } = world.visit.walk;
    return { x, z, yaw, moving, narrow: look.camera?.aspect < 0.9 };
  };
  function side() { // of the picture, where they stand
    const { position: eye, matrixWorld: m } = look.camera ?? {}, { walk } = clerk, { M } = world;
    return m && (walk.x * M - eye.x) * m.elements[0] + (walk.z * M - eye.z) * m.elements[2] < 0
      ? "left" : "right";
  }
  return {
    body, clerk, actions, gesture,
    at: { x: away + hx, z: hz }, // in the town's own metres, for who walks round them
    side: "right", // where in the picture they stood when they began to speak
    enter() { clerk.enter(); spoke = null; },
    leave() { clerk.leave(); rest(0); },
    meet() { clerk.meet(meets()); gesture("talk"); },
    step(dt) {
      const { walk } = clerk, reduced = Boolean(look.reducedMotion || !feet);
      const moves = clerk.step(dt, meets(), reduced);
      const p = city.local(walk.x, walk.z), x = p.x - away;
      Object.assign(this.at, p);
      body.position.set(x, 0, p.z); body.rotation.y = walk.yaw - city.angle;
      if (clerk.says && clerk.says !== spoke) { gesture("talk"); this.side = side(); }
      spoke = clerk.says;
      if (now && ((ends -= dt) <= 0 || moves)) { rest(moves ? 0.2 : 0.4); }
      arms.L?.release(); arms.R?.release();
      const still = reduced ? 0 : dt;
      if (feet) {
        feet.step(still, walk.legs, reduced ? null : { x, y: 0, z: p.z, yaw: body.rotation.y, slope: null }, null);
      } else { mixer.update(still); }
      // the hand on the side of the piece goes out to it, no farther round than an arm does
      const at = !walk.moving && clerk.shows;
      held += ((at ? 1 : 0) - held) * (reduced ? 1 : 1 - exp(-4.5 * dt));
      if (at) {
        const side = angleTo(walk.yaw, toward(walk, at));
        if (held < 0.1 || !arm) { arm = side > 0 ? arms.L : arms.R; }
        const yaw = body.rotation.y + max(-1.5, min(1.5, side));
        way.set(sin(yaw), 0, cos(yaw)).transformDirection(body.parent.matrixWorld);
      }
      if (arm && held > 0.01) { arm.hold(way, held * 0.92); }
      contact.update();
    },
    dispose() {
      mixer.stopAllAction();
      person.traverse((o) => {
        if (o.isMesh) { [o.material].flat().forEach((m) => m.dispose()); o.skeleton?.dispose(); }
      });
      contact.meshes.forEach((o) => {
        o.geometry.dispose();
        if (o.material !== cast.contact?.body) { o.material.dispose(); }
      });
      body.removeFromParent();
    },
  };
}
