/* QuoteMem memory universe: the Cosmos web's arrival after the real skin's easter egg.

   The egg (real-egg.js) rises from the town into space; the Cosmos web is built beside the town while
   it rises (main.js prepareLook) with its camera close to the user's home planet (home.js), and is
   swapped in, in one frame, where the egg's world reaches that pose (the same world, the same place
   and size, still moving away). One motion goes on through the swap:

   - the camera keeps pulling back at the egg's own speed (receive: its speed and the user's push
     carried over), so the user's body keeps shrinking and the other planets start to gather in from
     the edge of the view nearest each one's place at once, staggered and eased; their memory light
     (arcs, filaments, wakes, dust, the fabric: the light layer) fades in near the end;
   - meanwhile the egg's world, handed over with its canvas (globe.js) and posed every frame from this
     camera, lets its own space go to the Cosmos sky and then gives way to the home planet drawn
     underneath, the same object (its clouds kept in step); the names fade in.

   The zoom is the user's from the first frame: zooming out (wheel, pinch, minus) drives the
   pull-back, the faster of the user's push and the egg's fading glide leading; when both stop it
   holds; zooming in stops the glide and goes back toward the close view; after about 6 s untouched
   it finishes on its own, slowly. Home or Best view carries it on to the normal framing.

   Pure parts (tested): gatherStart, stagger, morphAt, createPull, pullPose.
   createArrival({stage, container, pose, dir, user, others, lights, bestPose, onDone}) → arrival:
   arrival.receive({overlay, clock, speed, push, manual}) at the swap, arrival.frame(dt) before the
   web places anything (true while it runs: the camera is its own), arrival.displace() after the web
   placed its planets, arrival.finish(), arrival.dispose(), arrival.state() (a probe), and for the
   stills and the clip arrival.hold(t, k), arrival.step(dt), arrival.resume(). */

import * as THREE from "./three.js";
import { Pass, FullScreenQuad } from "./three.js";
import { HOME_FRAME, SUN_DIR } from "./home.js";

const LIGHT_LAYER = 1; // web-kit.js LIGHT_LAYER: memories, wakes, the fabric, atmospheres

const clamp01 = (x) => Math.min(1, Math.max(0, x));
const smooth = (a, b, x) => { const k = clamp01((x - a) / (b - a)); return k * k * (3 - 2 * k); };
const smoother = (a, b, x) => { const k = clamp01((x - a) / (b - a)); return k * k * k * (k * (k * 6 - 15) + 10); };

/* Where a planet waits before it gathers in: just past the view's edge nearest its final place
   (screen px), `margin` px outside, at the same height or column as that place. */
export function gatherStart(final, w, h, margin = 60) {
  const left = final.x; const right = w - final.x; const top = final.y; const bottom = h - final.y;
  const near = Math.min(left, right, top, bottom);
  const y = Math.min(h, Math.max(0, final.y)); const x = Math.min(w, Math.max(0, final.x));
  if (near === left) { return { x: -margin, y, edge: "left" }; }
  if (near === right) { return { x: w + margin, y, edge: "right" }; }
  if (near === top) { return { x, y: -margin, edge: "top" }; }
  return { x, y: h + margin, edge: "bottom" };
}

/* A planet's own share of the pull-back k: it starts at `delay` and takes `span`, eased. */
export function stagger(k, delay, span = 0.55) {
  return smoother(0, 1, (k - delay) / span);
}

/* The first moments after the swap, `t` s on: the egg's own space (round its world) gives way to the
   Cosmos sky (backdrop), then the egg's world (the overlay) to the home planet drawn underneath, the
   same world in the same place (overlay: its opacity), and the names fade in (names: the label
   layer). The camera moves all the while. */
export const MORPH_END = 1.2;
export function morphAt(t) {
  return {
    backdrop: 1 - smoother(0.05, 0.85, t),
    overlay: 1 - smoother(0.35, MORPH_END, t),
    names: smoother(0.4, 1.4, t),
  };
}

/* The pull-back's progress k (0 the close view … 1 the normal framing), one motion with the egg's:
   launch(speed, push, now) at the swap: it is already moving at `speed` (k per second, the egg's own),
   a glide that fades over about `coast` s, and `push` is the user's zoom out still to come (k: the
   user may be pushing as the egg lands). input(dk, now) from zoom inputs (out positive, in
   negative): a push is let out over about `lag` s (its speed: what is left of it / lag). The faster
   of the push and the glide moves it, so a push slower than the glide leaves the glide alone, a
   faster one takes over, and the speed passes from one to the other without a dip. Zooming in stops
   the glide and goes back. Without either it holds; `idle` s after the last input and the end of
   the glide it eases on to 1 by itself at `rate` per second. A push faster than the egg's speed at
   the swap takes over within `ramp` s (the camera is already moving: no jolt). tick(dt, now) once a
   frame; finish() goes to 1 at once. */
export function createPull({ idle = 6, rate = 0.085, lag = 0.25, coast = 1.2, ramp = 0.4 } = {}) {
  let k = 0;
  let glide = 0; // the egg's own motion (k per second), fading
  let push = 0;  // the user's zoom out not yet let out (k; negative: a zoom in)
  let speed = 0; // the last step's speed (a probe)
  let since = Infinity; // s since the launch
  let v0 = 0;           // the speed it was launched at
  let last = null;
  let done = false;
  return {
    open(now) { if (last === null) { last = now; } },
    launch(v, pushed, now) {
      if (done) { return; }
      glide = Math.max(0, v);
      push = Math.min(1 - k, Math.max(0, pushed || 0));
      speed = glide;
      v0 = glide;
      since = 0;
      last = now;
    },
    input(dk, now) {
      if (done) { return; }
      if (dk < 0) { glide = 0; }
      push = Math.min(1 - k, push + dk); // never past the normal framing: it eases into it
      last = now;
    },
    tick(dt, now) {
      if (done) { return 1; }
      if (glide > 0) { last = now; }
      if (last !== null && now - last >= idle) { push = Math.min(1 - k, push + dt * rate); } // on its own, slowly
      const keep = Math.exp(-dt / lag);
      let step;
      if (push < 0 || push / lag >= glide) { // the push leads: what is let out of it in dt
        step = push * (1 - keep);
        if (since < ramp && step > v0 * dt) { // just launched: from the egg's speed up to the push's
          const x = Math.min(1, (since + dt) / ramp);
          step = Math.min(step, (v0 + (step / dt - v0) * x * x * (3 - 2 * x)) * dt);
        }
        push -= step;
      } else { // the glide leads: its own distance in dt; the push it outruns is let out within it
        step = Math.min(glide * coast * (1 - Math.exp(-dt / coast)), (1 - k) * (1 - keep));
        push *= keep;
      }
      glide *= Math.exp(-dt / coast);
      if (glide < 1e-3) { glide = 0; }
      since += dt;
      if (k + step < 0) { step = -k; push = 0; }
      k += step;
      speed = dt > 0 ? step / dt : speed;
      if (glide === 0 && Math.abs(push) < 1e-4) { k = clamp01(k + push); push = 0; }
      if (k >= 0.9995) { k = 1; done = true; }
      return k;
    },
    finish() { k = 1; push = 0; glide = 0; done = true; },
    set(value) { k = clamp01(value); push = 0; glide = 0; speed = 0; done = false; }, // a held still
    get k() { return k; },
    get target() { return clamp01(k + push); },
    get speed() { return speed; },
    get glide() { return glide; },
    get done() { return done; },
  };
}

/* The camera along the pull-back: the target slides from the close view's to the normal one's and
   the distance changes by the same factor for the same push (log scale). */
export function pullPose(k, close, best, out = { target: new THREE.Vector3(), dist: 1 }) {
  out.target.copy(close.target).lerp(best.target, smooth(0, 1, k));
  out.dist = Math.exp(Math.log(close.dist) + (Math.log(best.dist) - Math.log(close.dist)) * k);
  return out;
}

/* The light layer drawn apart and added back with a gain (0…1), so the memory light fades in. */
class LightFadePass extends Pass {
  constructor(scene, camera) {
    super();
    this.scene = scene; this.camera = camera; this.gain = 0; this.clearColor = new THREE.Color();
    this.needsSwap = false;
    this.target = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, depthBuffer: true });
    this.material = new THREE.ShaderMaterial({
      uniforms: { tLight: { value: this.target.texture }, uGain: { value: 0 } },
      vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
      fragmentShader: "uniform sampler2D tLight; uniform float uGain; varying vec2 vUv; void main() { vec4 c = texture2D(tLight, vUv); gl_FragColor = vec4(c.rgb * uGain, 1.0); }",
      blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false, transparent: true,
    });
    this.quad = new FullScreenQuad(this.material);
  }
  setSize(w, h) { this.target.setSize(w, h); }
  render(renderer, writeBuffer, readBuffer) {
    if (this.gain <= 0.001) { return; }
    const mask = this.camera.layers.mask;
    const background = this.scene.background;
    const autoClear = renderer.autoClear;
    renderer.getClearColor(this.clearColor);
    const clearAlpha = renderer.getClearAlpha();
    this.scene.background = null;
    renderer.setRenderTarget(this.target);
    renderer.setClearColor(0x000000, 0);
    renderer.clear();
    renderer.setClearColor(this.clearColor, clearAlpha);
    this.camera.layers.set(LIGHT_LAYER);
    renderer.render(this.scene, this.camera);
    this.camera.layers.mask = mask;
    this.scene.background = background;
    this.material.uniforms.uGain.value = this.gain;
    renderer.autoClear = false;
    renderer.setRenderTarget(this.renderToScreen ? null : readBuffer);
    this.quad.render(renderer);
    renderer.autoClear = autoClear;
  }
  dispose() { this.target.dispose(); this.material.dispose(); this.quad.dispose(); }
}

/* The arrival in the Cosmos web (see the header). pose: the close view the egg lands in ({position,
   target}); dir: the 3D view's direction; user(): the user's entity; others(): the other present
   entities; bestPose(): {target, dist} of the normal 3D framing. */
export function createArrival({ stage, container, pose: start, user, others, lights = () => [], bestPose, dir: viewDir = null, onDone = () => {} }) {
  const { camera, controls, composer } = stage;
  const reduced = stage.reducedMotion;
  const pull = createPull();
  const close = { target: new THREE.Vector3().fromArray(start.target), dist: 1 };
  const dir = new THREE.Vector3().fromArray(start.position).sub(close.target);
  close.dist = dir.length();
  if (viewDir) { dir.copy(viewDir); } else { dir.normalize(); }
  let t = 0;
  let waiting = true; // built while the egg rises: held at the close view until the swap (receive)
  let running = true;
  let finished = false;
  let manual = false; // the stills and the clip: its clock moves only by step() (or holds)
  let queued = 0;     // the time step() asked for, taken by the next frame
  let clock = 0;      // the manual clock (s)
  let globeTime = 0;  // the world's own clock when it was handed over (its clouds)
  const now = () => (manual ? clock : performance.now() / 1000);

  let overlay = null; // the egg's world, handed over with its canvas (globe.js)
  const names = container.querySelector(".label-layer");
  if (names) { names.style.opacity = "0"; }
  // the memory light apart, faded in near the end of the pull-back
  const fade = new LightFadePass(stage.scene, camera);
  composer.insertPass(fade, 1);
  const size = new THREE.Vector2();
  stage.renderer.getDrawingBufferSize(size);
  fade.setSize(size.x, size.y);
  const userChildren = [];
  function holdLayers(on) {
    // during the arrival the camera's own render draws the solid layer; the user's air stays with it,
    // the rest of the light layer goes through the fade
    if (on) {
      camera.layers.set(0);
      const u = user();
      if (u && u.planet) { u.planet.object.children.forEach((c) => { if (c !== u.planet.body) { c.traverse((o) => { if (o.layers.isEnabled(LIGHT_LAYER)) { userChildren.push(o); o.layers.set(0); } }); } }); }
    } else {
      camera.layers.enable(LIGHT_LAYER);
      userChildren.forEach((o) => o.layers.set(LIGHT_LAYER));
      userChildren.length = 0;
    }
  }
  holdLayers(true);
  controls.enabled = false;
  stage.setIdleDrift(false);

  // the egg's world posed from this camera every frame (just before the render): the user's body in
  // the camera's space, the home planet's turn and the sun in the camera's axes (as web.js lands it)
  const toCam = new THREE.Matrix4(); const fromHome = new THREE.Matrix4().makeRotationFromQuaternion(HOME_FRAME).transpose(); const m4 = new THREE.Matrix4();
  function drawOverlay() {
    const u = user();
    if (!overlay || !u) { return; }
    camera.updateMatrixWorld();
    overlay.u.uC.value.copy(u.pos).applyMatrix4(camera.matrixWorldInverse).divideScalar(u.radius);
    toCam.extractRotation(camera.matrixWorldInverse);
    overlay.u.uRot.value.setFromMatrix4(m4.copy(fromHome).multiply(toCam.clone().transpose()));
    overlay.u.uL.value.copy(SUN_DIR).applyMatrix4(toCam).normalize();
    overlay.render();
  }
  const offRender = stage.onRender(drawOverlay);

  // inputs: the zoom is the user's from the swap on
  let pinch = new Map(); let span = 0;
  const spread = () => { if (pinch.size !== 2) { return 0; } const [a, b] = [...pinch.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); };
  const live = () => running && !waiting;
  function onWheel(ev) { if (live()) { pull.input(ev.deltaY * 0.0005, now()); } }
  function onDown(ev) { if (ev.pointerType === "touch") { pinch.set(ev.pointerId, [ev.clientX, ev.clientY]); span = spread(); } }
  function onMove(ev) {
    if (!pinch.has(ev.pointerId)) { return; }
    pinch.set(ev.pointerId, [ev.clientX, ev.clientY]);
    const s = spread();
    if (pinch.size === 2 && span > 0 && live()) { pull.input((span - s) / 500, now()); }
    span = s;
  }
  function onUp(ev) { pinch.delete(ev.pointerId); span = spread(); }
  function onKey(ev) {
    if (!live() || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    const tag = (ev.target && ev.target.tagName) || "";
    if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) { return; }
    if (ev.key === "-" || ev.key === "_") { pull.input(0.08, now()); } else if (ev.key === "+" || ev.key === "=") { pull.input(-0.08, now()); }
  }
  const el = stage.canvas;
  el.addEventListener("wheel", onWheel, { passive: true });
  el.addEventListener("pointerdown", onDown);
  el.addEventListener("pointermove", onMove);
  el.addEventListener("pointerup", onUp);
  el.addEventListener("pointercancel", onUp);
  document.addEventListener("keydown", onKey);

  // per planet: its place in the normal framing, the edge it waits at, its delay
  const finalCam = new THREE.PerspectiveCamera();
  const pose = { target: new THREE.Vector3(), dist: 1 };
  const tmp = new THREE.Vector3(); const fwd = new THREE.Vector3(); const right = new THREE.Vector3(); const up = new THREE.Vector3();
  const plan = new Map();
  function layout(best) {
    const { width, height } = stage.size();
    finalCam.copy(camera);
    finalCam.position.copy(best.target).addScaledVector(dir, best.dist);
    finalCam.up.set(0, 1, 0);
    finalCam.lookAt(best.target);
    finalCam.updateMatrixWorld();
    const list = [];
    const u = user();
    const us = u ? tmp.copy(u.pos).project(finalCam) : tmp.set(0, 0, 0);
    const ux = (us.x * 0.5 + 0.5) * width; const uy = (-us.y * 0.5 + 0.5) * height;
    for (const ent of others()) {
      tmp.copy(ent.pos).project(finalCam);
      const final = { x: (tmp.x * 0.5 + 0.5) * width, y: (-tmp.y * 0.5 + 0.5) * height };
      list.push({ ent, final, d: Math.hypot(final.x - ux, final.y - uy) });
    }
    list.sort((a, b) => a.d - b.d || (a.ent.id < b.ent.id ? -1 : 1));
    plan.clear();
    list.forEach((p, i) => {
      const jitter = (((p.ent.id.charCodeAt(0) || 0) * 37 + i * 11) % 100) / 100;
      plan.set(p.ent.id, { start: gatherStart(p.final, width, height, 0), delay: 0.38 * (list.length > 1 ? i / (list.length - 1) : 0) + 0.04 * jitter, final: p.final });
    });
  }

  function frame(dt0) {
    if (!running) { return false; }
    let dt = waiting ? 0 : dt0;
    if (manual) { dt = queued; queued = 0; clock += dt; }
    t += dt;
    const m = morphAt(t);
    if (overlay) {
      overlay.u.uBackdrop.value = m.backdrop;
      overlay.u.uOpacity.value = m.overlay;
      overlay.u.uTime.value = globeTime + t;
      if (m.overlay <= 0.001 && !manual) { overlay.dispose(); overlay = null; } // given way: freed at once
    }
    const u = user();
    if (u && u.planet && u.planet.setClock) { u.planet.setClock(globeTime + t); } // its clouds where the egg left them
    if (names) { names.style.opacity = String(waiting ? 0 : m.names); }
    const k = waiting ? 0 : pull.tick(dt, now());
    const best = bestPose();
    pullPose(k, close, best, pose);
    camera.position.copy(pose.target).addScaledVector(dir, pose.dist);
    controls.target.copy(pose.target);
    camera.lookAt(pose.target);
    // the memory light: late and steep (it is bright: a small share already shows)
    const light = smooth(0.6, 1.0, k);
    fade.gain = light * light * light;
    for (const o of lights()) { o.traverse((c) => { if (c.layers.mask !== 2) { c.layers.set(LIGHT_LAYER); } }); }
    if (pull.done) { finish(); }
    return running;
  }
  // the other planets' places for this frame: on the way in from their edge
  function displace() {
    if (!running) { return; }
    layout(bestPose()); // from the true places, before this frame moves them
    const { width, height } = stage.size();
    camera.updateMatrixWorld();
    camera.getWorldDirection(fwd);
    right.setFromMatrixColumn(camera.matrixWorld, 0);
    up.setFromMatrixColumn(camera.matrixWorld, 1);
    const ty = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2); const tx = ty * camera.aspect;
    const k = pull.k;
    for (const ent of others()) {
      const p = plan.get(ent.id);
      if (!p) { continue; }
      tmp.copy(ent.pos).project(camera);
      const sx = (tmp.x * 0.5 + 0.5) * width; const sy = (-tmp.y * 0.5 + 0.5) * height;
      const g = stagger(k, p.delay);
      p.g = g;
      if (g >= 1) { p.shown = { x: sx, y: sy }; continue; }
      // never nearer than the user's body while on the way (no planet looms over the view), and
      // waiting wholly past its edge: its own size, its rings and its name kept out
      const truth = tmp.copy(ent.pos).sub(camera.position).dot(fwd);
      const far = Math.max(truth, pose.dist);
      const depth = far + (truth - far) * g;
      const r = (ent.planet ? ent.planet.radius : 1) * height / (2 * ty * far);
      const out = 2.6 * r + 34;
      const ox = p.start.edge === "left" ? -out : p.start.edge === "right" ? out : 0;
      const oy = p.start.edge === "top" ? -out : p.start.edge === "bottom" ? out : 0;
      const qx = p.start.x + ox + (sx - p.start.x - ox) * g; const qy = p.start.y + oy + (sy - p.start.y - oy) * g;
      p.shown = { x: qx, y: qy, r };
      const nx = (qx / width) * 2 - 1; const ny = 1 - (qy / height) * 2;
      ent.pos.copy(camera.position).addScaledVector(fwd, depth).addScaledVector(right, nx * tx * depth).addScaledVector(up, ny * ty * depth);
      if (ent.planet) { ent.planet.object.position.copy(ent.pos); }
    }
  }
  function finish() {
    if (finished) { return; }
    finished = true;
    running = false;
    pull.finish();
    const best = bestPose();
    camera.position.copy(best.target).addScaledVector(dir, best.dist);
    controls.target.copy(best.target);
    camera.lookAt(best.target);
    controls.enabled = true;
    controls.update();
    stage.setIdleDrift(true);
    if (names) { names.style.opacity = ""; }
    release();
    onDone();
  }
  function release() {
    holdLayers(false);
    offRender();
    composer.removePass(fade);
    fade.dispose();
    if (overlay) { overlay.dispose(); overlay = null; }
    el.removeEventListener("wheel", onWheel);
    el.removeEventListener("pointerdown", onDown);
    el.removeEventListener("pointermove", onMove);
    el.removeEventListener("pointerup", onUp);
    el.removeEventListener("pointercancel", onUp);
    document.removeEventListener("keydown", onKey);
    pinch = new Map();
  }
  return {
    frame, displace, finish,
    /* the swap (web.js receive): the egg's world with its canvas, its clock, its speed (the log of
       the distance per second) and the user's push still to come (k); manual: shot frame by frame */
    receive({ overlay: handed = null, clock: time = 0, speed = 0, push = 0, manual: shot = false } = {}) {
      if (!running || !waiting) { if (handed) { handed.dispose(); } return; }
      waiting = false;
      manual = shot;
      globeTime = time;
      overlay = handed;
      if (overlay) {
        container.appendChild(overlay.canvas);
        Object.assign(overlay.canvas.style, { zIndex: "30", pointerEvents: "none", display: "block" });
        overlay.u.uScene.value = 1; overlay.u.uGlobe.value = 1; overlay.u.uHaze.value = 0; overlay.u.uHint.value = 0;
        overlay.resize(stage.size().width, stage.size().height, camera.fov);
      }
      const reach = Math.log(bestPose().dist / close.dist); // the whole pull-back, in the log of the distance
      pull.open(now());
      pull.launch(reach > 0.01 ? speed / reach : 0, push, now());
      if (reduced) { finish(); }
    },
    hides(ent) { const p = running && plan.get(ent.id); return Boolean(p) && !(p.g >= 0.92); }, // its name waits until it has nearly arrived
    toBest() { if (live()) { pull.open(now()); pull.input(1, now()); } }, // Home or Best view: on to the normal framing
    get running() { return running; },
    resize() { if (overlay) { overlay.resize(stage.size().width, stage.size().height, camera.fov); } stage.renderer.getDrawingBufferSize(size); fade.setSize(size.x, size.y); },
    dispose() { if (!finished) { finished = true; running = false; release(); } },
    state() {
      const u = user();
      const out = { t, k: pull.k, target: pull.target, speed: pull.speed, glide: pull.glide, done: pull.done, running, waiting, gain: fade.gain, morph: morphAt(t), planets: [] };
      // the camera's distance from the user's body (in its radii), for the speed graph
      if (u) { out.dist = camera.position.distanceTo(u.pos) / u.radius; }
      for (const [id, p] of plan) { out.planets.push({ id, start: p.start, final: p.final, delay: p.delay, g: p.g, shown: p.shown }); }
      return out;
    },
    // for the stills and the clip: held at `t` s and pull-back `k` (hold), or moved on by `dt` s on its
    // own clock (step: the user's inputs still count); resume() lets the clock run
    hold(tt, k = 0) { manual = true; queued = 0; t = tt; pull.set(k); },
    step(dt) { manual = true; queued += dt; },
    resume() { manual = false; },
  };
}
