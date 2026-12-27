import "./prefs.js";
/* Parallel City: a temporary third-person view. The surface catches drags and keeps clicks
   away from the web, including the memory cards and the zoom-out transition.

   From far off (FAR) the camera glides up behind the user when a walk starts, so that whoever comes walks
   into the picture, and back out to its old distance and angle when the walk is switched off, as far as
   the houses there leave room. Whatever the user drags or turns meanwhile stays the user's; one who
   changed the distance keeps the camera. */
import * as THREE from "./three.js";
import { memoryDate } from "./i18n.js";
import { createAreaMap } from "./real-map.js";
import { walkInput } from "./real-input.js";

const moves = new Set(["KeyW", "KeyA", "KeyS", "KeyD", "ArrowUp", "ArrowLeft", "ArrowDown", "ArrowRight"]);
const MIN_PITCH = 0.04, MAX_PITCH = 1.12;
// Metres and seconds. The view behind the user, and how steep it may look down.
const FAR = 7, BEHIND = 4.4, SHOULDER = 1.12, STEEP = 0.35, GLIDE_S = 1.6;
const LOW = 0.12; // rad: behind a car, low enough to see through its rear window who drives
const eased = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);

// The eye and target are relative to the feet in metres. Graph units can change
// between visits as people are added or removed.
const pageWalks = new Map();
function validView(view) {
  const vector = (v) => Array.isArray(v) && v.length === 3 && v.every(Number.isFinite) && Math.hypot(...v) < 1e5;
  return (view.mode === "3d" || view.mode === "2d") &&
    vector(view.eye) && vector(view.target) && vector(view.up) && Math.hypot(...view.up) > 0.001 &&
    Math.hypot(...view.eye.map((n, i) => n - view.target[i])) > 0.001 &&
    Number.isFinite(view.fov) && view.fov > 0 && view.fov < 180 &&
    Number.isFinite(view.zoom) && view.zoom > 0 && view.zoom < 100;
}
export function walkMemory(user, place) {
  const key = "quotemem.universe.roam.v1." + JSON.stringify([user, place]);
  return {
    read(clear = () => true) {
      let pose = pageWalks.get(key);
      if (!pose) {
        try { pose = JSON.parse(QMPrefs.getItem(key)); } catch { return null; }
      }
      if (!pose) { return null; }
      const { x, z, yaw, view, viewYaw, pitch } = pose;
      if (![x, z, yaw].every(Number.isFinite) || !clear(x, z)) { return null; }
      if (view) { return validView(view) ? pose : null; }
      // The original walk camera stored only its two angles.
      if (![viewYaw, pitch].every(Number.isFinite) || pitch < MIN_PITCH || pitch > MAX_PITCH) { return null; }
      return pose;
    },
    save({ x, z, yaw }, view) {
      const pose = { x, z, yaw, view };
      if (QMPrefs.setItem(key, JSON.stringify(pose))) { pageWalks.delete(key); }
      else { pageWalks.set(key, pose); } // blocked or full: still resume within this page
    },
  };
}

// All interaction controls live inside the walk surface. Cards use textContent
// only and are discarded when leaving a conversation or the current moment.
function streetHud(surface, hint, world, t, run, clear) {
  const node = (tag, parent, cls) => {
    const el = document.createElement(tag);
    if (cls) { el.className = cls; }
    parent.append(el);
    return el;
  };
  const bar = node("div", surface, "roam-guide");
  const arrow = node("b", bar);
  arrow.textContent = "↑";
  const goal = node("select", bar);
  const metres = node("small", bar);
  const instruction = node("div", bar, "roam-instruction");
  const status = node("div", surface, "roam-status");
  const compass = ["ahead", "aheadRight", "right", "backRight", "behind", "backLeft", "left", "aheadLeft"];
  const box = node("div", surface, "roam-box");
  const card = node("div", box, "roam-card");
  for (const el of [bar, status, card]) { el.setAttribute("data-float-avoid", ""); }
  const heading = node("strong", card), content = node("p", card);
  const more = node("button", card);
  const action = node("button", box, "roam-action");
  const key = node("kbd", action);
  key.textContent = "E";
  const title = node("strong", action);
  const stick = node("button", surface, "roam-stick");
  const knob = node("span", stick);
  const fast = node("button", surface, "roam-fast");
  const brake = node("button", surface, "roam-brake");
  const jump = node("button", surface, "roam-jump");
  for (const button of [stick, fast, brake, jump]) { button.type = "button"; }
  const tr = k => t("real.city." + k);
  const goals = ["library", "clock", "car", "coffee", "seat", "person", "home"];
  let records = null, current = -1, view = null, friend = null;
  const set = (el, value) => { if (el.textContent !== value) { el.textContent = value; } };
  function showRecord() {
    if (!records || !view) { return; }
    if (view.kind === "visitor") {
      heading.textContent = tr("visitor");
      content.textContent = tr("tip." + view.tip);
      more.hidden = false;
      more.textContent = tr("show") + " · " + tr(view.tip === "home" ? "start" : view.tip);
      return;
    }
    const talk = view.kind === "person";
    const record = records[current];
    heading.textContent = (talk ? view.name : tr(view.kind)) +
      (record ? "   ·   " + memoryDate(record) + "   " + (current + 1) + "/" + records.length : "");
    content.textContent = record ? record.statement : talk && records.length ? tr("hello") : tr("empty");
    content.scrollTop = 0;
    more.hidden = !records.length || (current === 0 && records.length === 1);
    more.textContent = tr(current < 0 ? "ask" : "next");
  }
  function label() {
    const selected = goal.value;
    goal.replaceChildren();
    goal.setAttribute("aria-label", tr("goal"));
    const choices = world.env.city?.goals ?? goals;
    for (const id of choices) {
      const opt = node("option", goal);
      opt.value = id;
      opt.textContent = tr(world.env.twin && id === "home" ? "start" : id);
    }
    if (friend) {
      const opt = node("option", goal);
      opt.value = friend.id;
      opt.textContent = friend.name;
    }
    if (choices.includes(selected) || friend?.id === selected) { goal.value = selected; }
    showRecord();
  }
  // A destination chosen on the area map: one of the select's own, or a person ("person:" and the id).
  function go(id, name) {
    if (id.startsWith("person:")) { friend = { id, name }; label(); }
    if ([...goal.options].some((o) => o.value === id)) { goal.value = id; }
  }
  let touch = false;
  function instructions() {
    const driving = view?.held && view.kind === "car";
    set(hint, touch ? t("real.roam.touch") : driving ? tr("drive") : t("real.roam.keys"));
    key.hidden = touch || action.disabled;
    stick.hidden = fast.hidden = !touch || Boolean(view?.held && !driving);
    brake.hidden = !touch || !driving;
    jump.hidden = !touch || Boolean(view?.held);
    set(jump, t("real.roam.jump"));
    stick.setAttribute("aria-label", t(driving ? "real.roam.steer" : "real.roam.move"));
    set(fast, t(driving ? "real.roam.faster" : "real.roam.run"));
    set(brake, t("real.roam.brake"));
  }
  function pad(show) {
    if (touch === show) { return; }
    touch = show;
    if (touch) { surface.classList.add("is-touch"); }
    else { surface.classList.remove("is-touch"); }
    instructions();
  }
  function reset() {
    records = view = null;
    content.textContent = heading.textContent = "";
    card.hidden = bar.hidden = box.hidden = status.hidden = true;
    instructions();
  }
  function update(yaw) {
    const heldBefore = view?.held;
    view = world.options(goal.value);
    if (!view) { return; }
    const { held, kind, tokens, boost, speed, edge, bearing, metres: d } = view;
    const driving = held && kind === "car";
    const direction = Math.round((yaw + Math.PI - bearing) / (Math.PI / 4));
    const message = view.arrived ? tr("arrived") : tr(compass[(direction % 8 + 8) % 8]);
    const intent = goal.value === "coffee" ? "cup" : "use." + (friend?.id === goal.value ? "person" : goal.value);
    const city = world.env.city;
    const loading = city && !city.ready && !city.failed;
    set(instruction, Number.isFinite(d) ? message + " · " + tr(intent)
      : loading ? t("twin.loading") : tr("none"));
    set(arrow, view.arrived ? "✓" : "↑");
    bar.hidden = false;
    status.hidden = Boolean(world.env.twin && !driving);
    arrow.hidden = !Number.isFinite(d);
    arrow.style.transform = view.arrived ? "none" : "rotate(" + (yaw + Math.PI - bearing) + "rad)";
    set(metres, Number.isFinite(d) && !view.arrived ? Math.round(d) + " m" : "");
    set(status, (edge ? tr("edge") + "  ·  " : "") + (driving ? speed + " km/h" : tr("coins") + " " + tokens) +
      (boost ? "  ·  " + tr("boost") + " " + boost + "s" : ""));
    const disabled = kind === "coffee" && (tokens < 3 || boost > 0);
    if (heldBefore !== held || action.disabled !== disabled) {
      action.disabled = disabled;
      instructions();
    }
    card.hidden = !records;
    box.hidden = !kind;
    if (!kind) { return; }
    const id = held ? driving ? "out" : kind === "seat" ? "stand" : "close"
      : kind === "coffee" ? boost ? "enjoy" : tokens < 3 ? "short" : "buy" : "use." + kind;
    set(title, tr(id) + (!held && view.name ? " · " + view.name : ""));
  }
  function use() {
    if (!view?.kind || action.disabled) { return; }
    clear();
    records = run() || null;
    current = view.kind === "person" ? -1 : 0;
    if (records) { showRecord(); }
    card.hidden = !records;
    if (!records) { heading.textContent = content.textContent = ""; }
  }
  action.addEventListener("click", use);
  more.addEventListener("click", () => {
    if (view.kind === "visitor") {
      goal.value = view.tip;
      use();
      surface.parentElement.focus({ preventScroll: true });
    } else { current = (current + 1) % records.length; showRecord(); }
  });
  goal.addEventListener("change", () => surface.parentElement.focus({ preventScroll: true }));
  reset();
  label();
  return { update, use, label, reset, go, pad, instructions, stick, knob, fast, brake, jump,
    get goal() { return goal.value; }, get engaged() { return view?.held; } };
}

// enter(): may a walk start now? A glide of the web's own that it cuts short comes back as its goal,
// {eye, target}. leave(shift, back): the web moved; `back`: the camera glides there. settling(): it does.
export function createRoam(container, stage, world, t, enter, leave, mode, settling = () => false) {
  const { camera, controls } = stage;
  const toggle = document.createElement("button");
  toggle.disabled = true;
  toggle.type = "button";
  toggle.className = "roam-toggle";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", "false");
  toggle.setAttribute("data-label-avoid", "");
  const surface = document.createElement("div");
  surface.className = "roam-surface";
  surface.hidden = true;
  const hint = document.createElement("span");
  hint.setAttribute("role", "status");
  surface.append(hint);
  container.append(surface, toggle);
  let active = false;
  let enabled = true;
  const feet = controls.target.clone();
  const offset = feet.clone();
  const up = feet.clone().set(0, 1, 0);
  const right = feet.clone();
  let orbitLength = 0;
  let glide = null; // the way up behind the user: {t, target (from the feet), up, length: [from, to], pitch: [from, to]}
  let steep = null; // in a car: how steep the view was outside it
  let before = null; // where the camera was, from the feet: {eye, target, feet}
  const hud = streetHud(surface, hint, world, t, () => {
    world.walkFeet(feet);
    const result = world.interact();
    world.freeFrame(0, 0, 0, 0, 0, false);
    follow();
    hud.update(viewYaw());
    return result;
  }, clear);
  const input = walkInput(surface, hud, look);
  const map = world.areaMap && createAreaMap(surface, world.areaMap, t, {
    choose: hud.go, focus: () => container.focus({ preventScroll: true }), still: () => stage.reducedMotion,
  });
  function label() {
    hud.label();
    map?.label();
    toggle.textContent = t("real.roam");
    hud.instructions();
  }
  label();
  function clear() { input.clear(); map?.cancel(); }
  // A view on its way somewhere is kept as it will be: `to`, from the feet.
  function remember(to = glide && ahead()) {
    if (!active && (!world.anchored || stage.flying || settling() || !stage.running || !controls.enabled)) { return; }
    world.walkFeet(feet);
    const view = to || { eye: camera.position.clone().sub(feet), target: controls.target.clone().sub(feet) };
    const metres = (p) => p.clone().divideScalar(world.M).toArray();
    world.saveWalk({ mode: mode(), eye: metres(view.eye), target: metres(view.target),
      up: camera.up.toArray(), fov: camera.fov, zoom: camera.zoom });
  }
  const round = (yaw, pitch, length) => feet.clone().set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).multiplyScalar(length);
  function pitchNow() {
    offset.copy(camera.position).sub(controls.target);
    return Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
  }
  function ahead() { // where the glide ends
    const target = up.clone().multiplyScalar(SHOULDER * world.M);
    const yaw = viewYaw();
    return { target, eye: round(yaw, glide.pitch ? glide.pitch[1] : pitchNow(), glide.length ? glide.length[1] : orbitLength).add(target) };
  }
  function approach(dt) { // its next step, round wherever the user is now
    const yaw = viewYaw(), pitch = pitchNow();
    glide.t = Math.min(1, glide.t + dt / GLIDE_S);
    const k = eased(glide.t);
    if (glide.length) { orbitLength = glide.length[0] * Math.pow(glide.length[1] / glide.length[0], k); }
    world.walkFeet(controls.target).addScaledVector(glide.target, 1 - k).addScaledVector(up, SHOULDER * world.M * k);
    camera.position.copy(controls.target).add(round(yaw, glide.pitch ? glide.pitch[0] + (glide.pitch[1] - glide.pitch[0]) * k : pitch, orbitLength));
    camera.up.lerpVectors(glide.up, up, k).normalize();
    camera.lookAt(controls.target);
    if (glide.t === 1) { glide = null; }
  }
  // Into a car the camera comes down, and out of it up again, unless the user has set the angle since.
  function lean() {
    const { inCar } = world, pitch = pitchNow();
    if (mode() !== "3d" || Boolean(inCar) === (steep !== null)) { return; }
    world.walkFeet(feet);
    const to = inCar ? Math.min(pitch, LOW) : Math.abs(pitch - LOW) < 0.02 ? steep : pitch;
    steep = inCar ? pitch : null;
    if (to === pitch) { return; }
    glide = { t: 0, target: controls.target.clone().sub(feet), up: camera.up.clone(),
      length: glide?.length && [orbitLength, glide.length[1]], pitch: [pitch, to] };
  }
  // The view of before the walk, from where the user is now: turned round the user as little and as far
  // out as it can be with no house between them, there and on the way out. None: the camera stays.
  function wayOut() {
    if (world.walkFeet(feet).distanceTo(before.feet) < 0.5 * world.M) { return before; }
    // as the page glides: the turn on the shortest arc, the distance and the target straight on
    const pose = (eye, target) => ({ q: new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().lookAt(eye, target, up)), d: eye.distanceTo(target), target });
    const a = pose(camera.position.clone().sub(feet), controls.target.clone().sub(feet));
    const turned = ({ turn, share }) => ({ eye: before.eye.clone().applyAxisAngle(up, turn).multiplyScalar(share), target: before.target.clone().applyAxisAngle(up, turn) });
    const q = new THREE.Quaternion(), aim = new THREE.Vector3();
    const choices = [];
    for (const share of [1, 0.85, 0.7, 0.55, 0.4]) {
      for (let k = 0; k <= 18; k++) {
        for (const turn of k % 18 ? [k, -k] : [k]) { choices.push({ share, turn: turn * Math.PI / 18, cost: k / 18 + 0.8 * (1 - share) }); }
      }
    }
    const best = choices.sort((m, n) => m.cost - n.cost).find((choice) => {
      const { eye, target } = turned(choice), b = pose(eye, target);
      if (world.leafy(eye) || ![-0.12, 0, 0.12].every((side) => world.sight(offset.copy(eye).applyAxisAngle(up, side)) === 1)) { return false; }
      for (let k = 1; k < 40; k++) {
        const s = k / 40;
        offset.set(0, 0, a.d + (b.d - a.d) * s).applyQuaternion(q.slerpQuaternions(a.q, b.q, s)).add(aim.lerpVectors(a.target, b.target, s));
        if (world.sight(offset) < 1) { return false; }
      }
      return true;
    });
    return best ? turned(best) : null;
  }
  // Reduced motion: the picture changes at once, with a short fade.
  function blink() { if (stage.reducedMotion) { stage.canvas?.animate?.([{ opacity: 0.2 }, { opacity: 1 }], { duration: 450, easing: "ease-out" }); } }
  function restore() {
    const restored = world.restoreWalk();
    if (!restored) { return false; }
    const { pose, shift } = restored;
    leave(shift);
    const { view } = pose;
    if (mode() !== (view?.mode ?? "3d")) {
      camera.position.add(shift);
      controls.target.add(shift);
      return false;
    }
    world.walkFeet(feet);
    if (view) {
      camera.position.fromArray(view.eye).multiplyScalar(world.M).add(feet);
      controls.target.fromArray(view.target).multiplyScalar(world.M).add(feet);
      camera.up.fromArray(view.up);
      camera.fov = view.fov;
      camera.zoom = view.zoom;
    } else {
      const { viewYaw, pitch } = pose;
      controls.target.copy(feet).y += 1.12 * world.M;
      camera.position.set(Math.sin(viewYaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(viewYaw) * Math.cos(pitch))
        .multiplyScalar(4.4 * world.M).add(controls.target);
      camera.up.copy(up);
      camera.fov = 50;
    }
    camera.updateProjectionMatrix();
    camera.lookAt(controls.target);
    return true;
  }
  // `back`: switched off by the user, not by something else that moves the camera itself.
  function exit(back = false) {
    if (!active) { return; }
    if (hud.engaged) { hud.use(); }
    hud.reset();
    const to = back && before && mode() === "3d" ? wayOut() : null;
    remember(to || undefined);
    glide = before = steep = null;
    map?.rest();
    clear();
    const shift = world.endWalk();
    controls.enabled = enabled;
    active = false;
    surface.hidden = true;
    toggle.setAttribute("aria-checked", "false");
    container.classList.remove("is-roaming");
    if (to) { world.walkFeet(feet); }
    leave(shift, to && { eye: to.eye.clone().add(feet), target: to.target.clone().add(feet) });
    blink();
  }
  function start(touched) {
    const free = enter();
    if (!free) { return; }
    // Flush any leftover pan/zoom damping without changing the visible frame.
    const eye = camera.position.clone();
    const target = controls.target.clone();
    const damping = controls.enableDamping;
    controls.enableDamping = false;
    controls.update();
    controls.enableDamping = damping;
    camera.position.copy(eye);
    controls.target.copy(target);
    camera.lookAt(target);
    active = true;
    orbitLength = eye.distanceTo(target);
    enabled = controls.enabled;
    stage.setIdleDrift(false);
    controls.enabled = false;
    world.walkFeet(feet);
    before = null;
    if (mode() === "3d" && world.M * FAR < orbitLength && camera.up.y > 0) {
      before = { eye: (free.eye || eye).clone().sub(feet), target: (free.target || target).clone().sub(feet), feet: feet.clone() };
      const pitch = pitchNow();
      glide = { t: 0, target: target.clone().sub(feet), up: camera.up.clone(), length: [orbitLength, BEHIND * world.M],
        pitch: [pitch, Math.max(MIN_PITCH, Math.min(STEEP, pitch))] };
    }
    world.beginWalk(glide && viewYaw() + Math.PI); // seen from behind, looking at whoever comes
    if (glide && stage.reducedMotion) { approach(GLIDE_S); }
    blink();
    hud.label();
    hud.pad(touched || Boolean(window.matchMedia?.("(pointer: coarse)").matches));
    map?.reset();
    surface.hidden = false;
    toggle.setAttribute("aria-checked", "true");
    container.classList.add("is-roaming");
    container.focus({ preventScroll: true });
  }
  function down(ev) {
    if (ev.key === "Tab") { pointed = null; }
    if (!active || ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey ||
        ev.target.isContentEditable || ev.target.closest?.("input, textarea, select, [role=textbox], [role=dialog]")) { return; }
    if (ev.code === "Space" || ev.key === " ") {
      if (ev.target.closest?.("button") && ev.target !== pointed) { return; }
      if (!ev.repeat && !hud.engaged) { input.leap(); }
    }
    else if (map && ev.code === "KeyM") { if (!ev.repeat) { map.toggle(); } }
    else if (ev.key === "Escape" || ev.code === "KeyE") {
      if (!ev.repeat) {
        if (ev.key === "Escape") { exit(true); }
        else { hud.use(); }
      }
    }
    else if (moves.has(ev.code)) { input.keys.add(ev.code); }
    else if (ev.key === "Shift") { input.keys.add(ev.code); return; }
    else { return; }
    ev.preventDefault();
    ev.stopPropagation();
  }
  function frame(dt, elapsed) {
    const yaw = viewYaw();
    world.walkFeet(feet);
    const jump = input.takeJump();
    world.freeFrame(dt, elapsed, input.across, input.forward, yaw, input.brisk, jump);
    if (!jump || !stage.reducedMotion) { follow(); }
    const near = camera.position.distanceTo(controls.target);
    const gliding = Boolean(glide);
    lean();
    if (glide) { approach(stage.reducedMotion ? GLIDE_S : dt); }
    if (mode() === "3d" && world.env.city) {
      offset.copy(camera.position).sub(controls.target).setLength(orbitLength);
      const heading = world.drivingYaw;
      if (heading != null && !input.looking && !stage.reducedMotion) {
        const diff = heading + Math.PI - yaw;
        const turn = Math.atan2(Math.sin(diff), Math.cos(diff)) * (1 - Math.exp(-dt * 4));
        offset.applyAxisAngle(up, turn);
        camera.up.applyAxisAngle(up, turn);
      }
      const limit = world.sight(offset);
      const wanted = Math.max(Math.min(orbitLength, world.minView), orbitLength * limit);
      const now = gliding ? Math.min(near, orbitLength) : near;
      if (wanted < orbitLength || Math.abs(now - wanted) > 0.0001 || heading != null) {
        const distance = (wanted < now && !gliding) || stage.reducedMotion ? wanted : now + (wanted - now) * (1 - Math.exp(-dt * 6));
        camera.position.copy(controls.target).add(offset.setLength(distance));
        camera.lookAt(controls.target);
      }
    }
    hud.update(viewYaw());
    map?.update(dt, viewYaw(), hud.goal);
  }
  function viewYaw() {
    offset.copy(camera.position).sub(controls.target);
    return Math.hypot(offset.x, offset.z) < 1e-4
      ? Math.atan2(-camera.up.x, -camera.up.z) : Math.atan2(offset.x, offset.z);
  }
  function follow() {
    // One camera for both modes. Follow just the displacement, including slopes.
    const delta = world.walkFeet(offset).sub(feet);
    controls.target.add(delta);
    camera.position.add(delta);
  }
  const events = new AbortController();
  const opt = { signal: events.signal, capture: true };
  // Pointer focus survives a click. A Tab or a new focus destination belongs to the keyboard.
  let pointed = null;
  window.addEventListener("pointerdown", ev => {
    pointed = ev.target.closest?.("button");
  }, opt);
  window.addEventListener("focusin", ev => {
    if (ev.target !== pointed) { pointed = null; }
  }, opt);
  window.addEventListener("keydown", down, opt);
  window.addEventListener("keyup", (ev) => input.keys.delete(ev.code), opt);
  for (const event of ["blur", "resize", "orientationchange"]) {
    window.addEventListener(event, clear, { signal: events.signal });
  }
  window.screen?.orientation?.addEventListener("change", clear, { signal: events.signal });
  window.addEventListener("pagehide", () => { clear(); remember(); }, opt);
  document.addEventListener("visibilitychange", () => {
    clear();
    if (document.hidden) { remember(); }
  }, opt);
  document.addEventListener("focusin", (ev) => { if (!container.contains(ev.target)) { clear(); } }, opt);
  surface.addEventListener("pointerdown", (ev) => {
    if (ev.pointerType === "touch") { hud.pad(true); }
  }, true);
  function look(dx, dy) {
    if (glide) { glide.pitch = null; } // from here on the angle is the user's
    const turn = -dx * 0.006;
    const tilt = dy * 0.005;
    offset.copy(camera.position).sub(controls.target).applyAxisAngle(up, turn);
    camera.up.applyAxisAngle(up, turn);
    if (mode() === "3d") {
      right.crossVectors(offset, camera.up).normalize();
      const pitch = Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
      const next = Math.max(Math.min(MIN_PITCH, pitch), Math.min(Math.max(MAX_PITCH, pitch), pitch + tilt));
      offset.applyAxisAngle(right, next - pitch);
      camera.up.applyAxisAngle(right, next - pitch);
    }
    camera.position.copy(controls.target).add(offset);
    camera.lookAt(controls.target);
  }
  surface.addEventListener("wheel", (ev) => {
    if (!active || ev.target.closest(".roam-card,select") || ev.ctrlKey || mode() !== "3d") { return; }
    ev.preventDefault();
    offset.copy(camera.position).sub(controls.target);
    if (glide) { glide.length = null; }
    before = null;
    const length = orbitLength * Math.exp(Math.sign(ev.deltaY) * 0.12);
    orbitLength = Math.max(world.minView, Math.min(controls.maxDistance, length));
    offset.setLength(orbitLength);
    camera.position.copy(controls.target).add(offset);
  }, { passive: false });
  toggle.addEventListener("click", (ev) => {
    if (active) { exit(true); }
    else { start(ev?.pointerType === "touch"); }
  });
  return {
    get active() { return active; },
    available(ready) { if (toggle.disabled !== !ready) { toggle.disabled = !ready; } },
    exit: () => exit(), label, frame, restore,
    dispose() { exit(); events.abort(); map?.dispose(); surface.remove(); toggle.remove(); },
  };
}
