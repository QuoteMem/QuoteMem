/* QuoteMem memory universe: the real skin's easter egg, from Parallel City out to the Cosmos look
   (skin.js REAL; real.js hands createEgg to web.js, so it is fetched only with #skin=real).

   At the Memory web's farthest zoom the town stops, as before. Keep zooming out there (the wheel or
   a trackpad, a two-finger pinch, or the minus key) and the push builds up as overscroll; it drains
   away when the pushing stops. While it builds, the haze at the top of the view thins and a few
   stars show (no text). After about 1.5 s of steady pushing the egg starts:

   - the town falls away below as the haze thickens; the haze clears on the world seen from high
     above: a curved horizon under a thin blue rim of air, the view along the coast;
   - the sky turns to space and its stars come out; the world, an invented globe (oceans, land, ice,
     wisps of cloud, the city's lights on the night side), turns into the pose of the Cosmos look's
     central body, the user's home planet (home.js: the same world, lit by the same distant sun), and
     keeps moving away; it passes the place and size that body has with the Cosmos camera close
     still moving, and there the look changes without a stop:
   - the Cosmos web, built beside the town while the egg rose (main.js prepareLook, web.js), is
     swapped in within one frame with the same view, moment and selection, and takes the world over
     (its canvas, its clock, its speed and the user's push): the camera goes on pulling back, the
     other planets gather in, the world gives way to the home planet (gather.js). No reload: the top
     bar, the time bar and the page stay as they are; the look becomes the Cosmos one (skin.js
     adoptSkin) and the town is freed once the arrival has settled.

   The climb is one motion: the town camera eases off the ground and gathers pace, the world's
   altitude takes that pace on under the haze (the log of the height per second), and the rise lands
   at END_PACE of its mean pace, which the arrival carries on. Zooming in during the rise glides back
   down to the town (and the Cosmos web built for it is dropped). Reduced motion: no rise, a short
   crossfade to space, the swap to the normal Cosmos view and the space fading off it. A hidden tab
   pauses it. The rise is one full-screen pass on its own small canvas over the view (globe.js; the
   town's renderer stops once the haze hides it). Nothing of the memories is drawn or changed.

   createEgg({stage, container, landing, canStart, prepare}) → egg: egg.dispose(), egg.state(), and
   for the stills and the clip egg.seek(t), egg.hint(p), egg.land(). landing() → {close, best} or
   null (web.js), each {pose: {position, target, up, fov}, body: {x, y, r, dist}, globe}: where the
   Cosmos web draws the user's body with its camera close and in its normal framing (CSS px of the
   view, the camera's distance in body radii). prepare({pose, gather, onSettled}) → the Cosmos web
   being built ({view, commit(), retire(), cancel()}, main.js) or null: then the egg ends with a
   plain switch. Pure parts for tests: createOverscroll, eggPlan, landingFrame, townLift,
   riseAltitude, landSpeed. */

import * as THREE from "./three.js";
import { switchSkin } from "./skin.js";
import { createGlobeOverlay, CITY, EAST } from "./globe.js";

/* Overscroll: how long the user has kept pushing past the limit -------------------------------- */
export const PUSH_HOLD = 1.5;   // s of steady pushing that start the egg
const PUSH_GAP = 0.3;           // s: a push keeps "pushing" this long (wheel notches, key repeats)
const PUSH_DRAIN = 1.4;         // the built-up push drains this many times faster than it builds

/* createOverscroll() → {push(now), tick(now), reset(), progress, triggered}: push() on every zoom-out
   input at the limit, tick() once a frame (now in seconds). The time between pushes no more than
   PUSH_GAP apart builds up; time without a push drains it. Counted from the inputs' own times, so a
   slow frame rate neither speeds nor slows it; progress 0…1, triggered once it reaches 1. */
export function createOverscroll({ hold = PUSH_HOLD, gap = PUSH_GAP, drain = PUSH_DRAIN } = {}) {
  let held = 0;
  let last = -Infinity;    // the last push
  let until = -Infinity;   // pushing counts until then
  let drained = -Infinity; // idle time up to here is already taken off
  let fired = false;
  function drainTo(now) {
    const from = Math.max(until, drained);
    if (now > from) { held = Math.max(0, held - (now - from) * drain); drained = now; }
  }
  return {
    push(now) {
      if (fired) { return; }
      drainTo(now);
      if (now < until) { held += now - last; }
      last = now; until = now + gap; drained = now;
      if (held >= hold - 1e-6) { held = hold; fired = true; }
    },
    tick(now) {
      if (!fired) { drainTo(now); }
      return held / hold;
    },
    reset() { held = 0; last = -Infinity; until = -Infinity; drained = -Infinity; fired = false; },
    get progress() { return held / hold; },
    get triggered() { return fired; },
  };
}

/* The rise's timeline (s) ------------------------------------------------------------------------- */
const T = Object.freeze({
  climb: 3.4,      // the town camera eases off the ground and the haze thickens until here
  clear: 4.6,      // the haze has thinned away on the world from high above
  turn0: 5.6,      // the view turns from the horizon toward the whole globe
  land: 9.0,       // the globe has turned into the home planet's pose and is centred
  end: 9.6,        // still moving away, it reaches the close view's distance: the swap
});
const CROSSFADE = 0.6; // s: reduced motion's crossfade to space
const TOWN_LIFT = 4.5;  // the town camera's distance grows by this factor under the haze
const H0 = 0.0055;      // the world's altitude when the haze is thickest (globe radii)
export const END_PACE = 0.8; // the rise lands at this share of its mean pace, still moving away

/* The climb's pace is the log of the height per second (rate): the town camera's distance from the
   plaza (lift: its factor, k: its share of the climb), then the world's altitude above its ground.
   townLift(tt) for 0…T.climb: eased off the ground, gathering pace into the haze. */
export function townLift(tt) {
  const x = clamp01(tt / T.climb);
  const k = 1 - Math.cos(x * Math.PI / 2);
  const kRate = tt >= 0 && tt <= T.climb ? (Math.PI / (2 * T.climb)) * Math.sin(x * Math.PI / 2) : 0;
  return { k, lift: Math.exp(Math.log(TOWN_LIFT) * k), rate: Math.log(TOWN_LIFT) * kRate };
}
/* riseAltitude(tt, alt1) for T.climb…T.end: the altitude (globe radii) from H0 to alt1, the close
   view's (its distance less one radius), in log scale along a cubic that starts at the town's pace
   (the swap under the haze shows no change of pace) and lands at END_PACE of its mean pace. */
export function riseAltitude(tt, alt1) {
  const u0 = Math.log(H0); const du = Math.log(Math.max(alt1, H0 * 1.01)) - u0;
  const span = T.end - T.climb;
  const c0 = townLift(T.climb).rate * span / du; const c1 = END_PACE;
  const x = clamp01((tt - T.climb) / span);
  const e = c0 * (x * x * x - 2 * x * x + x) + (3 * x * x - 2 * x * x * x) + c1 * (x * x * x - x * x);
  const de = c0 * (3 * x * x - 4 * x + 1) + (6 * x - 6 * x * x) + c1 * (3 * x * x - 2 * x);
  const inside = tt >= T.climb && tt <= T.end;
  return { alt: Math.exp(u0 + du * e), rate: inside ? (du * de) / span : 0 };
}
/* The speed the rise lands with: the log of the camera's distance from the world's centre per
   second (the arrival's own measure), for a close view at `dist` body radii. */
export function landSpeed(dist) {
  const alt1 = dist - 1;
  return riseAltitude(T.end, alt1).rate * (alt1 / dist);
}
/* eggPlan(reduced) → {kind: "rise" | "crossfade", duration} */
export function eggPlan(reduced) {
  return reduced ? { kind: "crossfade", duration: CROSSFADE } : { kind: "rise", duration: T.end };
}

const UP_Y = new THREE.Vector3(0, 1, 0);
const clamp01 = (x) => Math.min(1, Math.max(0, x));
const smooth = (a, b, x) => { const k = clamp01((x - a) / (b - a)); return k * k * (3 - 2 * k); };

/* Where the globe (radius 1) sits in the egg camera's space so that it lands on `body` (CSS px:
   centre x, y; the Cosmos camera's distance to the body in body radii, dist) in a view of size
   w × h through a lens of `fov` degrees: the direction through that pixel, at that distance. The
   projected radius is then the Cosmos web's (its pxPerUnit rule). */
export function landingFrame(body, w, h, fov) {
  const ty = Math.tan(THREE.MathUtils.degToRad(fov) / 2);
  const tx = ty * (w / h);
  const dir = new THREE.Vector3(((body.x / w) * 2 - 1) * tx, (1 - (body.y / h) * 2) * ty, -1).normalize();
  const dist = body.dist > 1.001 ? body.dist : Math.max(1.01, h / (2 * ty * Math.max(0.5, body.r)));
  return { dir, dist, r: h / (2 * ty * dist) };
}

/* The egg ------------------------------------------------------------------------------------------ */
export function createEgg({ stage, container, landing, canStart = () => true, prepare = null }) {
  const { camera, controls } = stage;
  const push = createOverscroll();
  let phase = "idle"; // idle · rise · back (gliding down) · done
  let t = 0;
  let plan = null;
  let land = null;     // the landing: {pose, body, frame} (the close view; the normal one under reduced motion)
  let city0 = null;    // the town camera when the egg started
  let maxD0 = 0;
  let raf = 0;
  let last = 0;
  let stageStopped = false;
  let gl = null;       // the overlay (globe.js), made on first need and freed before the switch
  let manual = false;  // a still being shot (seek, hint): no clock of its own
  let ticks = 0;
  let prep = null;     // the Cosmos web being built beside the town (main.js prepareLook)
  let swapped = null;  // … and once swapped in: the town is freed when its arrival has settled
  let rush = 0;        // the user's zoom out during the rise not yet let out (k, as the arrival counts it)
  const RUSH_LAG = 0.25; // gather.js createPull's lag

  function atLimit() {
    if (!canStart()) { return false; }
    return camera.position.distanceTo(controls.target) >= controls.maxDistance * 0.97;
  }

  /* inputs: zoom out at the limit pushes (and during the rise it is counted, for the arrival to carry
     on: dk in the arrival's measure); zoom in during the rise glides back */
  const now = () => performance.now() / 1000;
  function zoomOut(dk) {
    if (phase === "idle" && atLimit()) { push.push(now()); wake(); } else if (phase === "rise") { rush += dk; }
  }
  function zoomIn() { if (phase === "idle") { push.reset(); } else if (phase === "rise" && !(plan && plan.kind === "crossfade")) { phase = "back"; rush = 0; } }
  function onWheel(ev) { if (ev.deltaY > 0) { zoomOut(ev.deltaY * 0.0005); } else if (ev.deltaY < 0) { zoomIn(); } }
  const touches = new Map();
  let span = 0;
  function onDown(ev) { if (ev.pointerType === "touch") { touches.set(ev.pointerId, [ev.clientX, ev.clientY]); span = spread(); } }
  function onMove(ev) {
    if (!touches.has(ev.pointerId)) { return; }
    touches.set(ev.pointerId, [ev.clientX, ev.clientY]);
    const s = spread();
    if (touches.size === 2 && span > 0) {
      if (s < span - 2) { zoomOut((span - s) / 500); } else if (s > span + 2) { zoomIn(); }
    }
    span = s;
  }
  function onUp(ev) { touches.delete(ev.pointerId); span = spread(); }
  function spread() {
    if (touches.size !== 2) { return 0; }
    const [a, b] = [...touches.values()];
    return Math.hypot(a[0] - b[0], a[1] - b[1]);
  }
  function onKey(ev) {
    if (ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    const tag = (ev.target && ev.target.tagName) || "";
    if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) { return; }
    if (ev.key === "-" || ev.key === "_") { zoomOut(0.08); } else if (ev.key === "+" || ev.key === "=") { zoomIn(); }
  }
  stage.canvas.addEventListener("wheel", onWheel, { passive: true });
  stage.canvas.addEventListener("pointerdown", onDown);
  stage.canvas.addEventListener("pointermove", onMove);
  stage.canvas.addEventListener("pointerup", onUp);
  stage.canvas.addEventListener("pointercancel", onUp);
  document.addEventListener("keydown", onKey);

  /* the overlay canvas and its one full-screen pass */
  function ensureGL() {
    if (gl) { return gl; }
    gl = createGlobeOverlay(container, { zIndex: 30, backdrop: 1 });
    // over the town during the rise it takes the zoom in that glides back (pointer events on only then)
    GL_EVENTS.forEach(([name, fn]) => gl.canvas.addEventListener(name, fn, { passive: true }));
    sizeGL();
    return gl;
  }
  const GL_EVENTS = [["wheel", onWheel], ["pointerdown", onDown], ["pointermove", onMove], ["pointerup", onUp], ["pointercancel", onUp]];
  // the overlay leaves the egg (handed to the Cosmos web at the swap): its listeners stay behind
  function releaseGL() {
    const g = gl;
    if (g) { GL_EVENTS.forEach(([name, fn]) => g.canvas.removeEventListener(name, fn)); }
    gl = null;
    return g;
  }
  function sizeGL() {
    if (!gl) { return; }
    const { width, height } = stage.size();
    gl.resize(width, height, camera.fov);
  }
  function freeGL() {
    const g = releaseGL();
    if (g) { g.dispose(); }
  }

  /* the globe's pose along the rise (the egg camera's space) */
  const HORIZON_UP = THREE.MathUtils.degToRad(10); // the horizon this far above the middle of the view
  const PHI0 = Math.asin(1 / (1 + H0)) - HORIZON_UP; // the centre's angle below the view's axis then
  const A0 = new THREE.Vector3(0, Math.sin(PHI0), Math.cos(PHI0)); // centre → camera, at the start
  const dirPhi = new THREE.Vector3();
  const LIGHT0 = new THREE.Vector3(0.55, 0.14, -0.82).normalize(); // the late sun ahead and to the right, over the sea
  const rot0 = new THREE.Matrix3();
  const lightLocal = new THREE.Vector3();
  {
    // the start: the city right under the camera, the view looking along the coast
    const e1 = A0.clone(); const e2 = new THREE.Vector3(0, 0, -1).sub(A0.clone().multiplyScalar(-A0.z)).normalize(); const e3 = new THREE.Vector3().crossVectors(e1, e2);
    // the view runs along the coast, the land on the left and the sea on the right
    const eT = EAST.clone().sub(CITY.clone().multiplyScalar(EAST.dot(CITY))).normalize();
    const l1 = CITY.clone(); const l2 = new THREE.Vector3().crossVectors(CITY, eT).multiplyScalar(0.85).addScaledVector(eT, 0.35).normalize(); const l3 = new THREE.Vector3().crossVectors(l1, l2);
    const cam = new THREE.Matrix3().set(e1.x, e2.x, e3.x, e1.y, e2.y, e3.y, e1.z, e2.z, e3.z);
    const loc = new THREE.Matrix3().set(l1.x, l2.x, l3.x, l1.y, l2.y, l3.y, l1.z, l2.z, l3.z);
    rot0.copy(loc).multiply(cam.clone().transpose());
    lightLocal.copy(LIGHT0).add(A0.clone().multiplyScalar(0.4 - LIGHT0.dot(A0))).normalize().applyMatrix3(rot0);
  }
  const qAlign = new THREE.Quaternion();
  const mAlign = new THREE.Matrix4();
  const m3 = new THREE.Matrix3();
  const aNow = new THREE.Vector3();
  const tmpL = new THREE.Vector3();
  const SIDE = new THREE.Vector3(-0.9, 0.35, 0); // the light at the end: from the left, the city just past dusk
  function poseAt(tt, out) {
    const f = land.frame;
    // altitude above the ground in log scale: from just above the city on past the turn, still moving
    // away when it reaches the close view's distance (riseAltitude)
    const dist = 1 + riseAltitude(tt, f.dist - 1).alt;
    // the view keeps the horizon a little above the middle while the globe is large (the centre
    // HORIZON_UP below the globe's top), then turns the centre onto the landing ray
    const alpha = Math.asin(Math.min(1, 1 / dist)); // the globe's angular radius
    const phi = Math.max(0, alpha - HORIZON_UP);
    dirPhi.set(0, -Math.sin(phi), -Math.cos(phi));
    const w = smooth(T.turn0, T.land, tt);
    aNow.copy(dirPhi).lerp(f.dir, w).normalize().negate(); // centre → camera
    out.center.copy(aNow).multiplyScalar(-dist);
    // the globe turns with the view: the city stays under the camera
    qAlign.setFromUnitVectors(aNow, A0);
    mAlign.makeRotationFromQuaternion(qAlign);
    m3.setFromMatrix4(mAlign);
    out.rot.copy(rot0).multiply(m3);
    out.light.copy(lightLocal).applyMatrix3(out.rot.clone().transpose());
    // once it is small, the light comes from the left: half the world lit, the city just past dusk
    const wl = 1 - smooth(0.12, 0.9, alpha);
    out.light.lerp(tmpL.copy(aNow).multiplyScalar(-0.12).add(SIDE).normalize(), wl).normalize();
    // on the way to the close view the world turns, and its sun comes round, into the very pose the
    // Cosmos look draws the user's home planet in from that view (home.js): one object, one sun
    if (land.globe) {
      const we = smooth(T.turn0, T.land, tt);
      qFrom.setFromRotationMatrix(m4.setFromMatrix3(out.rot));
      qTo.setFromRotationMatrix(m4.setFromMatrix3(endRot.fromArray(land.globe.rot)));
      qFrom.slerp(qTo, we);
      out.rot.setFromMatrix4(m4.makeRotationFromQuaternion(qFrom));
      out.light.lerp(tmpL.fromArray(land.globe.light), we).normalize();
    }
    out.dist = dist;
    return out;
  }
  const qFrom = new THREE.Quaternion(); const qTo = new THREE.Quaternion(); const m4 = new THREE.Matrix4(); const endRot = new THREE.Matrix3();
  const pose = { center: new THREE.Vector3(), rot: new THREE.Matrix3(), light: new THREE.Vector3(), dist: 1 };

  /* the city camera's climb (phase one, under the thickening haze) */
  const tmp = new THREE.Vector3();
  function cityCamera(tt) {
    if (!city0) { return; }
    // eased off the ground: a slow start that keeps gathering pace into the haze (no stop under it),
    // the distance growing by a factor (log scale) while the view tilts toward looking down
    const { k, lift } = townLift(tt);
    tmp.copy(city0.pos).sub(city0.target);
    const d = tmp.length();
    tmp.normalize().lerp(UP_Y, 0.5 * k).normalize();
    camera.position.copy(city0.target).addScaledVector(tmp, d * lift);
    camera.lookAt(city0.target);
  }


  /* drawing one moment of the egg */
  function draw(tt) {
    const g = ensureGL();
    const u = g.u;
    u.uTime.value = tt;
    if (plan.kind === "crossfade") {
      u.uScene.value = 1; u.uGlobe.value = 0; u.uHaze.value = 0; u.uHint.value = 0; u.uStars.value = 1;
      u.uOpacity.value = smooth(0, CROSSFADE, tt);
    } else {
      poseAt(tt, pose);
      u.uC.value.copy(pose.center);
      u.uRot.value.copy(pose.rot);
      u.uL.value.copy(pose.light);
      u.uGlobe.value = 1;
      u.uOpacity.value = 1;
      u.uHint.value = Math.max(0, 1 - tt / 1.0) * 0.85;
      u.uHaze.value = tt < T.climb ? smooth(T.climb * 0.4, T.climb, tt) : 1 - smooth(T.climb, T.clear, tt); // whole only at the swap under it
      u.uScene.value = tt >= T.climb ? 1 : 0;
      u.uStars.value = smooth(T.clear - 0.3, T.land - 1.0, tt);
    }
    g.canvas.style.pointerEvents = "auto";
    g.render();
  }
  // the hint alone (before the egg starts)
  function drawHint(p) {
    if (p <= 0.001) { if (gl) { gl.canvas.style.display = "none"; } return; }
    const g = ensureGL();
    g.canvas.style.display = "block";
    const u = g.u;
    u.uScene.value = 0; u.uHaze.value = 0; u.uHint.value = 0.85 * smooth(0, 1, p); u.uOpacity.value = 1;
    g.canvas.style.pointerEvents = "none";
    g.render();
  }

  /* the clock */
  function wake() { if (!raf) { last = 0; raf = window.requestAnimationFrame(tick); } }
  // a still (seek, hint): the town's own renderer rests and the egg draws each frame on demand
  function hold() { if (!stageStopped) { stage.stop(); stageStopped = true; } }
  function tick(ms) {
    raf = 0;
    ticks += 1;
    const tnow = ms / 1000;
    const dt = last ? Math.min(0.1, tnow - last) : 0.016; // the rise in smooth steps, never a jump
    last = tnow;
    if (manual) { return; }
    if (document.hidden) { wake(); return; } // paused: a hidden page gets no frames until it shows again
    if (phase === "idle") {
      if (!atLimit() && push.progress === 0) { drawHint(0); return; }
      const p = push.tick(now());
      drawHint(stage.reducedMotion ? Math.min(p, 0.6) : p);
      if (push.triggered) { begin(); } else if (p > 0) { wake(); return; } else { return; }
    }
    if (phase === "rise") {
      rush *= Math.exp(-dt / RUSH_LAG); // let out as the arrival would: what is left is still to come
      t = Math.min(plan.duration, t + dt);
      step(t);
      if (t >= plan.duration) { finish(); return; }
    } else if (phase === "back") {
      t = Math.max(0, t - dt * 2.2);
      step(t);
      if (t <= 0) { settle(); return; }
    }
    wake();
  }
  function step(tt) {
    if (plan.kind === "rise") {
      cityCamera(tt);
      // the town's renderer rests once the haze hides it (and wakes when gliding back below it)
      if (tt >= T.climb && !stageStopped) { stage.stop(); stageStopped = true; }
      if (tt < T.climb && stageStopped && !manual) { stage.start(); stageStopped = false; }
    }
    draw(tt);
  }

  function begin() {
    const l = landing();
    plan = eggPlan(stage.reducedMotion);
    const at = l && (plan.kind === "crossfade" ? l.best : l.close);
    if (!at || !at.body) { push.reset(); drawHint(0); plan = null; return; }
    const { width, height } = stage.size();
    land = { ...at, frame: landingFrame(at.body, width, height, camera.fov) };
    const far = (p) => Math.hypot(p.position[0] - p.target[0], p.position[1] - p.target[1], p.position[2] - p.target[2]);
    land.reach = l.best && l.close ? Math.log(far(l.best.pose) / far(l.close.pose)) : 0; // the arrival's whole pull-back (log of the distance)
    // the Cosmos web, built now beside the town (the motion is at rest here, so building costs no
    // visible frame) and swapped in where the rise lands
    rush = 0;
    try {
      prep = prepare ? prepare({ pose: at.pose, gather: plan.kind === "rise", onSettled: () => { if (swapped) { swapped.retire(); swapped = null; } } }) : null;
    } catch (e) { prep = null; }
    city0 = { pos: camera.position.clone(), target: controls.target.clone() };
    maxD0 = controls.maxDistance;
    controls.enabled = false;
    controls.maxDistance = Infinity;
    stage.setIdleDrift(false);
    phase = "rise";
    t = 0;
    const g = ensureGL();
    sizeGL();
    g.canvas.style.display = "block";
  }
  // glided back down to the town: everything as it was
  function settle() {
    phase = "idle";
    t = 0;
    push.reset();
    if (stageStopped) { stage.start(); stageStopped = false; }
    if (city0) { camera.position.copy(city0.pos); controls.target.copy(city0.target); camera.lookAt(city0.target); }
    controls.maxDistance = maxD0;
    controls.enabled = true;
    stage.setIdleDrift(true);
    controls.update();
    if (gl) { gl.canvas.style.display = "none"; gl.canvas.style.pointerEvents = "none"; }
    city0 = null;
    if (prep) { prep.cancel(); prep = null; } // the Cosmos web built for it is dropped
    rush = 0;
  }
  // landed, still moving: hand the world over to the Cosmos web built beside the town (its canvas as
  // it is, its clock, its speed and the user's push still to come) and swap it in, all in this frame
  function finish() {
    phase = "done";
    const rise = plan.kind === "rise";
    if (prep) {
      const p = prep;
      prep = null;
      const overlay = releaseGL();
      p.view.receive({
        overlay, clock: overlay ? overlay.u.uTime.value : 0, manual, body: land.body,
        speed: rise ? landSpeed(land.frame.dist) : 0, push: rise ? Math.max(0, rush) : 0,
      });
      p.commit();
      swapped = p;
      if (!rise) { window.setTimeout(() => { if (swapped) { swapped.retire(); swapped = null; } }, 1000); } // no arrival to wait for
      return;
    }
    freeGL();
    if (!manual) { switchSkin("cosmos"); } // nothing was built: a plain switch
  }

  function onResize() { sizeGL(); }
  window.addEventListener("resize", onResize);

  return {
    /* for the stills and the clip: where the egg is, and a moment of it drawn on demand */
    state() {
      // the camera for the speed graph: the town camera's distance from the plaza, then the world's altitude
      const cam = !land ? null : t < T.climb && city0 ? { kind: "town", d: camera.position.distanceTo(city0.target), lift: townLift(t).lift } : { kind: "globe", alt: riseAltitude(t, land.frame.dist - 1).alt };
      return {
        phase, t, progress: phase === "idle" ? push.tick(now()) : push.progress, limit: atLimit(), ticks, plan, body: land && land.body,
        frame: land && { dist: land.frame.dist, r: land.frame.r }, cam, rush, built: Boolean(prep),
        speed: land ? landSpeed(land.frame.dist) : null, reach: land ? land.reach : null, // the landing's speed and the pull-back after it
      };
    },
    seek(tt) { // the egg at `tt` s, held there (no clock of its own); starts it if needed
      manual = true;
      hold();
      if (phase === "idle") { begin(); }
      if (!land) { return null; }
      const next = Math.max(0, Math.min(plan.duration, tt));
      rush *= Math.exp(-Math.max(0, next - t) / RUSH_LAG); // the user's push let out as the clock would
      t = next;
      step(t);
      if (plan.kind === "rise" && t < T.climb) { stage.render(); } // the town camera drawn now
      return this.state();
    },
    hint(p) { manual = true; hold(); drawHint(p); }, // the faint hint at the limit, held at p (0…1)
    land() { // the last frame handed over as a real egg would, then the swap (the arrival shot frame by frame)
      if (!land) { return false; }
      t = plan.duration;
      step(t); // the last frame, as the clock would end on it
      finish();
      return true;
    },
    dispose() {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      stage.canvas.removeEventListener("wheel", onWheel);
      stage.canvas.removeEventListener("pointerdown", onDown);
      stage.canvas.removeEventListener("pointermove", onMove);
      stage.canvas.removeEventListener("pointerup", onUp);
      stage.canvas.removeEventListener("pointercancel", onUp);
      document.removeEventListener("keydown", onKey);
      freeGL();
      if (prep) { prep.cancel(); prep = null; }
    },
  };
}
