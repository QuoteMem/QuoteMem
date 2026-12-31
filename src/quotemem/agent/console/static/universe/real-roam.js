import "./prefs.js";
/* One walk, seen from behind or through the user's eyes. The surface catches
   drags and keeps clicks away from the web and its memory cards.

   From far off (FAR) the camera glides up behind the user when a walk starts, so that whoever comes walks
   into the picture, and back out to its old distance and angle when the walk is switched off, as far as
   the houses there leave room. Whatever the user drags or turns meanwhile stays the user's; one who
   changed the distance keeps the camera. */
import * as THREE from "./three.js";
import { memoryDate } from "./i18n.js";
import { createAreaMap } from "./real-map.js";
import { walkInput } from "./real-input.js";
import { editing, placeOf, shortcut } from "./keys.js";

const moves = new Set(["KeyW", "KeyA", "KeyS", "KeyD", "ArrowUp", "ArrowLeft", "ArrowDown", "ArrowRight"]);
const MIN_PITCH = 0.04, MAX_PITCH = 1.12;
// Metres and seconds. The view behind the user, and how steep it may look down.
const FAR = 7, BEHIND = 4.4, SHOULDER = 1.12, STEEP = 0.35, GLIDE_S = 1.6;
const VIEW = "quotemem.universe.firstPerson";
const CHANGE = 0.28; // seconds to move between the shoulder and the eyes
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
// Ctrl crouches only in a window of its own, as the desktop app opens. In a browser's tab,
// Ctrl+W closes the page before it hears of the key.
const ownWindow = () => Boolean(window.matchMedia?.("(display-mode: standalone)").matches);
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
  action.setAttribute("aria-live", "polite");
  const key = node("kbd", action);
  const title = node("strong", action);
  const stick = node("button", surface, "roam-stick");
  const knob = node("span", stick);
  const fast = node("button", surface, "roam-fast");
  const brake = node("button", surface, "roam-brake");
  const jump = node("button", surface, "roam-jump");
  const bring = node("button", surface, "roam-bring");
  bring.setAttribute("aria-keyshortcuts", "H");
  const eyes = node("button", surface, "roam-eyes");
  eyes.setAttribute("aria-keyshortcuts", "V");
  const crouch = node("button", surface, "roam-crouch");
  const prone = node("button", surface, "roam-prone");
  crouch.addEventListener("click", () => world.posture("crouch"));
  prone.addEventListener("click", () => world.posture("prone"));
  for (const button of [stick, fast, brake, jump, bring, eyes, crouch, prone]) {
    button.type = "button";
  }
  const tr = k => t("real.city." + k);
  const goals = ["library", "clock", "car", "bike", "coffee", "seat", "person", "home"];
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
    if ([...goal.options].some((o) => o.value === id)) { goal.value = id; instructions(); }
  }
  let touch = false;
  let messageUntil = 0;
  function announce(ok) {
    messageUntil = performance.now() + 2400;
    const key = goal.value === "bike" ? "real.roam.bikeReady" : "real.roam.ready";
    set(hint, t(ok ? key : "real.roam.noRoom"));
  }
  function instructions() {
    const riding = view?.held && view.kind === "bike";
    box.classList[riding ? "add" : "remove"]("on-bike");
    const driving = riding || (view?.held && view.kind === "car");
    const label = t(goal.value === "bike" ? "real.roam.bringBike" : "real.roam.bring");
    if (!messageUntil || view?.held) {
      const crouch = ownWindow() ? "C / Ctrl" : "C";
      const keys = driving ? tr("drive") : view?.low ? t("real.roam.low", { crouch })
        : t("real.roam.keys", { bring: label.toLowerCase(), crouch });
      set(hint, view?.noRoom ? t("real.roam.room") : view?.stuck ? t("real.roam.stuck") : riding ? tr(touch ? "pedalTouch" : "pedal")
        : touch ? t("real.roam.touch") : keys);
    }
    bring.hidden = Boolean(view?.held || view?.low);
    set(bring, label);
    set(eyes, t("real.roam.first"));
    eyes.setAttribute("aria-label", t("real.roam.first"));
    key.hidden = touch || action.disabled;
    stick.hidden = fast.hidden = !touch || Boolean(view?.held && !driving);
    brake.hidden = !touch || !driving;
    jump.hidden = crouch.hidden = prone.hidden = !touch || Boolean(view?.held);
    set(jump, t(view?.low ? "real.roam.rise" : "real.roam.jump"));
    set(crouch, t("real.roam.crouch"));
    set(prone, t("real.roam.prone"));
    crouch.setAttribute("aria-pressed", String(view?.stance === 1));
    prone.setAttribute("aria-pressed", String(view?.stance === 2));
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
    messageUntil = 0;
    records = view = null;
    content.textContent = heading.textContent = "";
    card.hidden = bar.hidden = box.hidden = status.hidden = true;
    instructions();
  }
  function update(yaw) {
    if (messageUntil && performance.now() >= messageUntil) {
      messageUntil = 0;
      instructions();
    }
    const previous = view;
    view = world.options(goal.value);
    if (!view) { return; }
    const { held, kind, tokens, boost, speed, edge, bearing, metres: d } = view;
    const driving = held && (kind === "car" || kind === "bike");
    const direction = Math.round((yaw + Math.PI - bearing) / (Math.PI / 4));
    const message = view.arrived ? tr("arrived") : tr(compass[(direction % 8 + 8) % 8]);
    const intent = goal.value === "coffee" ? "cup" : "use." + (friend?.id === goal.value ? "person" : goal.value);
    const city = world.env.city;
    const loading = city && !city.ready && !city.failed;
    const aboard = driving && kind === goal.value;
    set(instruction, aboard ? tr(view.busy ? "hurry" : kind === "bike" ? "off" : "out")
      : Number.isFinite(d) ? message + " · " + tr(intent)
      : loading ? t("twin.loading") : tr("none"));
    set(arrow, view.arrived ? "✓" : "↑");
    bar.hidden = false;
    const mapped = world.env.twin && !driving;
    status.hidden = Boolean(mapped && !edge);
    arrow.hidden = aboard || !Number.isFinite(d);
    arrow.style.transform = view.arrived ? "none" : "rotate(" + (yaw + Math.PI - bearing) + "rad)";
    set(metres, !aboard && Number.isFinite(d) && !view.arrived ? Math.round(d) + " m" : "");
    set(status, mapped ? tr("edge") : (edge ? tr("edge") + "  ·  " : "") +
      (driving ? speed + " km/h" : tr("coins") + " " + tokens) +
      (boost ? "  ·  " + tr("boost") + " " + boost + "s" : ""));
    const disabled = kind === "coffee" && (tokens < 3 || boost > 0);
    if (previous?.held !== held || previous?.busy !== view.busy || action.disabled !== disabled ||
        previous?.low !== view.low || previous?.stance !== view.stance ||
        previous?.noRoom !== view.noRoom || previous?.stuck !== view.stuck) {
      action.disabled = disabled;
      instructions();
    }
    // what is said to a driver whose car is asked for, and the answer
    if (view.words) {
      set(heading, tr(view.words === "ask" ? "you" : "driver"));
      set(content, tr(view.words + ".car"));
      more.hidden = true;
    }
    card.hidden = !records && !view.words;
    box.hidden = !kind;
    if (!kind) { return; }
    set(key, kind === "car" || kind === "bike" ? "F" : "E"); // either one works
    const id = view.busy ? "hurry" : view.blocked ? "blocked"
      : held ? kind === "bike" ? "off" : driving ? "out" : kind === "seat" ? "stand" : "close"
      : kind === "coffee" ? boost ? "enjoy" : tokens < 3 ? "short" : "buy" : "use." + kind;
    set(title, tr(id) + (!held && view.name ? " · " + view.name : ""));
  }
  function use(ending = false) {
    if (!view?.kind || action.disabled) { return; }
    if (!view.busy) { clear(); }
    records = run(ending) || null;
    current = view.kind === "person" ? -1 : 0;
    if (records) { showRecord(); }
    card.hidden = !records;
    if (!records) { heading.textContent = content.textContent = ""; }
  }
  action.addEventListener("click", () => use());
  more.addEventListener("click", () => {
    if (view.kind === "visitor") {
      goal.value = view.tip;
      use();
      surface.parentElement.focus({ preventScroll: true });
    } else { current = (current + 1) % records.length; showRecord(); }
  });
  goal.addEventListener("change", () => {
    instructions();
    surface.parentElement.focus({ preventScroll: true });
  });
  reset();
  label();
  return { update, use, label, reset, go, pad, instructions, stick, knob, fast, brake, jump,
    bring, eyes, announce,
    get goal() { return goal.value; }, get engaged() { return view?.held; },
    get busy() { return view?.busy; } };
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
  let paused = false;
  let note = null;
  function dismiss() { note?.remove(); note = null; }
  let enabled = true;
  const feet = controls.target.clone();
  const offset = feet.clone();
  const up = feet.clone().set(0, 1, 0);
  const right = feet.clone();
  let orbitLength = 0;
  let closest = 0;
  let pitchBeforeCover = null;
  let glide = null; // the way up behind the user: {t, target (from the feet), up, length: [from, to], pitch: [from, to]}
  let steep = null; // in a car: how steep the view was outside it
  let before = null; // where the camera was, from the feet: {eye, target, feet}
  const hud = streetHud(surface, hint, world, t, (ending) => {
    world.walkFeet(feet);
    const was = world.inCar || world.onBike;
    const result = world.interact(ending);
    if (!ending && was !== (world.inCar || world.onBike)) { blink(); }
    world.freeFrame(0, 0, 0, 0, 0, false);
    follow();
    hud.update(viewYaw());
    return result;
  }, clear);
  const input = walkInput(surface, hud, look, zoom);
  const own = ownWindow();
  let ducked = false; // crouching for as long as Ctrl is down
  let first = QMPrefs.getItem(VIEW, true) === "1";
  let outside = null; // the orbit to resume, including its lens
  let glance = 0, lastSeat = null, lastTalk = false;
  function choose(value) {
    if (!active || paused || first === value) { return; }
    first = value;
    QMPrefs.setItem(VIEW, first ? "1" : "0", true);
    hud.eyes.setAttribute("aria-pressed", String(first));
  }
  hud.eyes.addEventListener("click", () => choose(!first));
  function summon() {
    if (!active || paused || hud.engaged || hud.busy || hud.bring.hidden ||
        document.querySelector?.('dialog[open], [role="dialog"]:not(dialog, [hidden])')) { return; }
    const ok = world.bringVehicle(viewYaw() + Math.PI, hud.goal === "bike");
    if (ok == null) { return; }
    hud.update(viewYaw());
    hud.announce(ok);
  }
  hud.bring.addEventListener("click", summon);
  const map = world.areaMap && createAreaMap(surface, world.areaMap, t, {
    choose: hud.go, focus: () => container.focus({ preventScroll: true }), still: () => stage.reducedMotion,
  });
  function label() {
    hud.label();
    hud.eyes.setAttribute("aria-pressed", String(first));
    map?.label();
    toggle.textContent = t("real.roam");
    hud.instructions();
  }
  label();
  function clear() { input.clear(); map?.cancel(); }
  // A view on its way somewhere is kept as it will be: `to`, from the feet.
  function remember(to = null) {
    if (!active && (!world.anchored || stage.flying || settling() || !stage.running || !controls.enabled)) { return; }
    world.walkFeet(feet);
    const view = to || (outside && orbitPose()) || (glide && ahead()) || {
      eye: camera.position.clone().sub(feet), target: controls.target.clone().sub(feet),
    };
    const metres = (p) => p.clone().divideScalar(world.M).toArray();
    world.saveWalk({ mode: mode(), eye: metres(view.eye), target: metres(view.target),
      up: (outside?.up || camera.up).toArray(), fov: outside?.fov ?? camera.fov,
      zoom: outside?.zoom ?? camera.zoom });
  }
  const round = (yaw, pitch, length) => feet.clone().set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).multiplyScalar(length);
  function pitchNow() {
    offset.copy(camera.position).sub(controls.target);
    return Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
  }
  function orbitPose() {
    if (outside.flat) { return outside.flat; }
    const target = outside.target;
    const eye = round(viewYaw(), outside.pitch, orbitLength).add(target);
    return { target, eye };
  }
  function lens(fov, zoom) {
    if (camera.fov === fov && camera.zoom === zoom) { return; }
    camera.fov = fov;
    camera.zoom = zoom;
    camera.updateProjectionMatrix();
  }
  function change(on, instant = stage.reducedMotion) {
    const yaw = viewYaw();
    world.walkFeet(feet);
    world.firstPerson(on && (instant || world.seated));
    if (on) {
      const target = controls.target.clone().sub(feet);
      const eye = camera.position.clone().sub(feet);
      const pitch = pitchBeforeCover ?? pitchNow();
      const flat = mode() === "2d" ? { target, eye } : null;
      outside = { up: camera.up.clone(), fov: camera.fov, zoom: camera.zoom, flat,
        pitch: glide?.pitch?.[1] ?? pitch,
        target: glide ? up.clone().multiplyScalar(SHOULDER * world.M) : target };
      orbitLength = glide?.length?.[1] ?? orbitLength;
      glide = instant ? null : { t: 0, eye };
      lastSeat = null;
      lastTalk = false;
      glance = 0;
      controls.minDistance = 0;
      camera.up.copy(up);
      aim(yaw, 0.1);
    } else {
      const { target, eye } = orbitPose();
      const { fov, zoom, flat, pitch } = outside;
      lens(fov, zoom);
      delete camera.userData.walkDetail;
      controls.minDistance = closest;
      camera.up.copy(outside.up);
      controls.target.copy(target).add(feet);
      camera.position.copy(eye).add(feet);
      glide = null;
      if (!instant && !flat && !world.inCar) {
        const length = orbitLength;
        orbitLength = Math.min(length, 1.25 * world.M);
        camera.position.copy(controls.target).add(round(yaw, pitch, orbitLength));
        glide = { t: 0, seconds: CHANGE, target, up: camera.up.clone(),
          length: [orbitLength, length] };
      }
      camera.lookAt(controls.target);
      outside = null;
    }
    pitchBeforeCover = null;
  }
  // The target is one metre ahead. Its azimuth still drives movement and the map.
  function aim(yaw, pitch) {
    const c = Math.cos(pitch);
    offset.set(Math.sin(yaw) * c, Math.sin(pitch), Math.cos(yaw) * c);
    controls.target.copy(camera.position).addScaledVector(offset, -world.M);
    camera.lookAt(controls.target);
  }
  const arc = a => Math.atan2(Math.sin(a), Math.cos(a));
  function eyeFrame(dt) {
    let yaw = viewYaw(), pitch = pitchNow();
    const seat = world.seated, heading = world.facing;
    const riding = world.inCar || world.onBike;
    const level = world.onBike ? 0.52 : world.inCar ? 0.15 : 0.1;
    if (input.looking) { glance = 0.8; }
    else { glance = Math.max(0, glance - dt); }
    const followSeat = seat && lastSeat !== null;
    if (followSeat) { yaw += arc(heading - lastSeat); }
    const talking = world.talking;
    if (talking && !lastTalk) { glance = 0; }
    const auto = world.boarding || talking || (seat && (!followSeat || world.drivingYaw != null));
    if (!glance && auto) {
      const to = world.boarding ? world.drivingYaw ?? heading : heading;
      const k = stage.reducedMotion || (seat && !followSeat && !world.boarding)
        ? 1 : 1 - Math.exp(-dt * 8);
      yaw += arc(to + Math.PI - yaw) * k;
      pitch += (level - pitch) * k;
    }
    if (seat) {
      const limit = riding ? 1.92 : 2.12;
      const turn = arc(yaw - heading - Math.PI);
      yaw = heading + Math.PI + Math.max(-limit, Math.min(limit, turn));
      // When looking over a shoulder the chin meets it sooner.
      pitch = Math.min(pitch, (world.onBike ? 1.49 : 1.26) - 0.27 * Math.abs(turn));
    }
    lastSeat = seat ? heading : null;
    lastTalk = talking;
    world.walkEyes(camera.position, pitch);
    let fov = camera.aspect < 1 ? 82 : world.onBike ? 75 : 68;
    if (glide) {
      const k = progress(dt, CHANGE);
      let inside = true;
      fov = outside.fov + (fov - outside.fov) * k;
      // Stop short of the skull. Never interpolate through the roof of a vehicle.
      if (!seat && !outside.flat && k < 1) {
        world.walkFeet(feet);
        controls.target.copy(camera.position);
        offset.copy(glide.eye).add(feet).sub(camera.position).multiplyScalar(1 - k);
        const limit = world.sight(offset, "walk");
        if (offset.length() * limit > 1.05 * world.M) {
          camera.position.addScaledVector(offset, limit);
          inside = false;
        }
      }
      world.firstPerson(inside);
      if (k === 1) { glide = null; }
    }
    if (camera.fov !== fov || camera.zoom !== 1) {
      // Match the projected size at which the street changes its models.
      const angle = Math.PI / 360;
      // The overhead map's long lens does not set detail at street level.
      const street = outside.flat ? 46 : outside.fov;
      camera.userData.walkDetail = Math.min(1,
        Math.tan(street * angle) / (outside.zoom * Math.tan(fov * angle)));
      lens(fov, 1);
    }
    aim(yaw, pitch);
  }
  function progress(dt, seconds) {
    glide.t = stage.reducedMotion ? 1 : Math.min(1, glide.t + dt / seconds);
    return eased(glide.t);
  }
  function ahead() { // where the glide ends
    const target = glide.seconds ? glide.target : up.clone().multiplyScalar(SHOULDER * world.M);
    const yaw = viewYaw();
    return { target, eye: round(yaw, glide.pitch ? glide.pitch[1] : pitchNow(), glide.length ? glide.length[1] : orbitLength).add(target) };
  }
  function approach(dt) { // its next step, round wherever the user is now
    const yaw = viewYaw(), pitch = pitchNow();
    const k = progress(dt, glide.seconds ?? GLIDE_S);
    if (glide.length) { orbitLength = glide.length[0] * Math.pow(glide.length[1] / glide.length[0], k); }
    world.walkFeet(controls.target).add(glide.target);
    if (!glide.seconds) {
      controls.target.addScaledVector(glide.target, -k).addScaledVector(up, SHOULDER * world.M * k);
    }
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
    dismiss();
    paused = false;
    if (hud.engaged) { hud.use(true); }
    hud.reset();
    if (outside) { change(false, true); }
    const to = back && before && mode() === "3d" ? wayOut() : null;
    remember(to || undefined);
    glide = before = steep = null;
    map?.rest();
    clear();
    const shift = world.endWalk();
    controls.minDistance = closest;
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
    // Let the browser finish any composition before the walk takes keyboard input.
    container.focus({ preventScroll: true });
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
    pitchBeforeCover = null;
    orbitLength = eye.distanceTo(target);
    closest = controls.minDistance;
    enabled = controls.enabled;
    stage.setIdleDrift(false);
    controls.enabled = false;
    world.walkFeet(feet);
    before = null;
    const far = free.eye ? free.eye.distanceTo(free.target) : orbitLength;
    if (mode() === "3d" && world.M * FAR < far && camera.up.y > 0) {
      before = { eye: (free.eye || eye).clone().sub(feet), target: (free.target || target).clone().sub(feet), feet: feet.clone() };
      const pitch = pitchNow();
      glide = { t: 0, target: target.clone().sub(feet), up: camera.up.clone(), length: [orbitLength, BEHIND * world.M],
        pitch: [pitch, Math.max(MIN_PITCH, Math.min(STEEP, pitch))] };
    }
    world.beginWalk(glide && viewYaw() + Math.PI);
    if (first && stage.reducedMotion) { change(true, true); eyeFrame(0); }
    if (glide && stage.reducedMotion) { approach(GLIDE_S); }
    blink();
    hud.label();
    hud.pad(touched || Boolean(window.matchMedia?.("(pointer: coarse)").matches));
    map?.reset();
    surface.hidden = false;
    toggle.setAttribute("aria-checked", "true");
    container.classList.add("is-roaming");
  }
  function down(ev) {
    if (ev.key === "Tab") { pointed = null; }
    if (!active || paused || ev.defaultPrevented || ev.altKey || ev.metaKey || editing(ev)) { return; }
    const place = placeOf(ev);
    // While Ctrl is down every key of the walk stays with it. Ctrl+C still copies.
    if (ev.ctrlKey && (!own || place === "KeyC")) { return; }
    const letter = ev.ctrlKey ? place.slice(3).toLowerCase() : shortcut(ev);
    if (place === "Space") {
      if (ev.target.closest?.("button") && ev.target !== pointed) { return; }
      if (world.inCar || world.onBike) { input.press(ev); }
      else if (!ev.repeat && !hud.engaged) { input.leap(); }
    }
    else if (place === "KeyC" || place === "KeyZ") {
      if (!ev.repeat && !hud.engaged) { world.posture(place === "KeyC" ? "crouch" : "prone"); }
    }
    else if (map && place === "KeyM") { if (!ev.repeat) { map.toggle(); } }
    else if (letter === "v") { if (!ev.repeat) { choose(!first); } }
    else if (letter === "h") { if (!ev.repeat) { summon(); } }
    else if (place === "Escape" || place === "KeyE" || letter === "f") {
      if (!ev.repeat) {
        if (place === "Escape") { exit(true); }
        else { hud.use(); }
      }
    }
    else if (moves.has(place)) {
      input.press(ev);
      if (hud.busy && !ev.repeat) { hud.use(); }
    }
    else if (place === "Shift" || place === "ShiftLeft" || place === "ShiftRight" ||
        (own && /^Control(Left|Right)$/.test(place))) {
      input.press(ev);
    }
    else { return; }
    ev.preventDefault();
    ev.stopPropagation();
  }
  function frame(dt, elapsed) {
    if (paused) { return; }
    if (first && !outside && !world.recovering) { change(true); }
    const yaw = viewYaw();
    const was = world.inCar || world.onBike;
    world.walkFeet(feet);
    const duck = input.ducking;
    if (duck !== ducked && world.posture("crouch", duck) !== false) { ducked = duck; }
    const jump = input.takeJump();
    const rise = world.low;
    const forward = world.onBike && input.braking ? -1 : input.forward;
    world.freeFrame(dt, elapsed, input.across, forward, yaw, input.brisk, jump);
    if (was !== (world.inCar || world.onBike)) { blink(); }
    if (rise || !jump || !stage.reducedMotion) { follow(); }
    if (outside && (!first || world.recovering)) { change(false); }
    if (outside) { eyeFrame(dt); }
    else { orbitFrame(dt, yaw); }
    hud.update(viewYaw());
    map?.update(dt, viewYaw(), hud.goal);
  }
  function orbitFrame(dt, yaw) {
    const near = glide?.seconds ? glide.length?.[1] ?? orbitLength
      : camera.position.distanceTo(controls.target);
    const gliding = Boolean(glide);
    lean();
    if (glide) { approach(stage.reducedMotion ? GLIDE_S : dt); }
    if (mode() === "3d" && world.env.city) {
      offset.copy(camera.position).sub(controls.target).setLength(orbitLength);
      const current = Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
      const pitch = pitchBeforeCover ?? current;
      if (pitchBeforeCover !== null) { offset.copy(round(yaw, pitch, orbitLength)); }
      const heading = world.behindYaw;
      if (heading != null && !input.looking && !stage.reducedMotion) {
        const diff = heading + Math.PI - yaw;
        const turn = Math.atan2(Math.sin(diff), Math.cos(diff)) * (1 - Math.exp(-dt * 4));
        offset.applyAxisAngle(up, turn);
        camera.up.applyAxisAngle(up, turn);
      }
      const limit = world.sight(offset, "walk");
      const minimum = Math.min(orbitLength, world.low ? 3.15 * world.M : world.minView);
      const wanted = Math.max(minimum, orbitLength * limit);
      const now = gliding ? Math.min(near, orbitLength) : near;
      if (limit < 1 || Math.abs(now - wanted) > 0.0001 || heading != null ||
          pitchBeforeCover !== null) {
        const distance = (wanted < now && !gliding) || stage.reducedMotion ? wanted
          : now + (wanted - now) * (1 - Math.exp(-dt * 6));
        offset.setLength(distance);
        // Start tilting before the closest zoom. Otherwise the first centimetres
        // inside that circle move the eye through a large angle in a single frame.
        const lift = Math.min(orbitLength, 1.45 * minimum);
        const blocked = orbitLength * limit < lift;
        if (blocked || pitchBeforeCover !== null) {
          const space = Math.max(0.02 * world.M, orbitLength * limit);
          const slope = pitch + (Math.PI / 2 - pitch) * (1 - space / lift);
          const radius = space * Math.cos(pitch) / minimum;
          const safe = Math.max(slope, Math.acos(Math.min(1, radius)));
          const back = stage.reducedMotion ? pitch : pitch + (current - pitch) * Math.exp(-dt * 6);
          const turn = stage.reducedMotion ? safe : Math.min(safe, current + 3 * dt);
          const next = Math.max(back, turn, Math.acos(Math.min(1, radius * 1.35)));
          offset.copy(round(Math.atan2(offset.x, offset.z), next, distance));
          // A shop awning can be above the unobstructed horizontal view.
          const raised = world.sight(offset, "lift");
          if (raised < 1) { offset.setLength(Math.max(world.M * 0.65, distance * raised)); }
          pitchBeforeCover = next - pitch > 0.001 ? pitch : null;
        }
        controls.minDistance = Math.min(closest, offset.length());
        camera.position.copy(controls.target).add(offset);
        camera.lookAt(controls.target);
      }
    }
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
  window.addEventListener("keyup", input.lift, opt);
  for (const event of ["blur", "resize", "orientationchange"]) {
    window.addEventListener(event, clear, { signal: events.signal });
  }
  window.screen?.orientation?.addEventListener("change", clear, { signal: events.signal });
  window.addEventListener("pagehide", () => { clear(); remember(); }, opt);
  document.addEventListener("visibilitychange", () => {
    clear();
    if (document.hidden) { remember(); }
  }, opt);
  document.addEventListener("focusin", ev => {
    if (!container.contains(ev.target) || editing(ev)) { clear(); }
  }, opt);
  surface.addEventListener("pointerdown", (ev) => {
    if (ev.pointerType === "touch") { hud.pad(true); }
  }, true);
  function look(dx, dy) {
    if (outside) {
      glance = 0.8;
      const pitch = Math.max(-1.24, Math.min(1.49, pitchNow() + dy * 0.005));
      aim(viewYaw() - dx * 0.006, pitch);
      return;
    }
    if (dy) { pitchBeforeCover = null; }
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
  function zoom(factor) {
    if (!active || paused || factor === 1) { return; }
    if (first) { if (factor > 1) { choose(false); } return; }
    if (outside) { return; }
    if (mode() === "2d") {
      // The overhead view has just one height.
      if (factor < 1) { choose(true); }
      return;
    }
    offset.copy(camera.position).sub(controls.target);
    if (glide) { glide.length = null; }
    before = null;
    const length = orbitLength * factor;
    orbitLength = Math.max(world.minView, Math.min(controls.maxDistance, length));
    offset.setLength(orbitLength);
    camera.position.copy(controls.target).add(offset);
    if (length < world.minView) { choose(true); }
  }
  surface.addEventListener("wheel", ev => {
    if (!active || ev.target.closest(".roam-card,select") || ev.ctrlKey || ev.metaKey) { return; }
    ev.preventDefault();
    zoom(Math.exp(Math.sign(ev.deltaY) * 0.12));
  }, { passive: false });
  toggle.addEventListener("click", (ev) => {
    if (active) { exit(true); }
    else { start(ev?.pointerType === "touch"); }
  });
  return {
    get active() { return active; },
    pause(value) {
      paused = value;
      clear();
      if (!value) { return; }
      dismiss();
      if (world.low) {
        world.walkFeet(feet);
        world.standClear();
        world.freeFrame(0, 0, 0, 0, 0, false);
        follow();
        hud.update(viewYaw());
      }
    },
    guide(id, name, memory) {
      dismiss();
      if (id) { hud.go("person:" + id, name); }
      else {
        // A memory of You alone or of a stationary object has no walking destination.
        note = document.createElement("button");
        note.className = "recall-note";
        note.textContent = memoryDate(memory) + " · " + memory.statement + "  ×";
        note.title = t("card.close");
        note.addEventListener("click", dismiss);
        surface.append(note);
      }
    },
    available(ready) { if (toggle.disabled !== !ready) { toggle.disabled = !ready; } },
    exit: () => exit(), label, frame, restore,
    dispose() { exit(); events.abort(); map?.dispose(); surface.remove(); toggle.remove(); },
  };
}
