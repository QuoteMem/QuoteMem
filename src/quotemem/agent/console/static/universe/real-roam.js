import "./prefs.js";
/* One walk, seen from behind or through the user's eyes. The surface catches
   drags and keeps clicks away from the web and its memory cards.

   From far off (FAR) the camera glides up behind the user when a walk starts, so that whoever comes walks
   into the picture, and back out to its old distance and angle when the walk is switched off, as far as
   the houses there leave room. Whatever the user drags or turns meanwhile stays the user's; one who
   changed the distance keeps the camera. When somebody tries a thing on in the shop, the camera
   swings round to the front of them until the user walks on.

   Outside the eyes the camera hangs on an arm behind the user's shoulders. A wall, a pillar or the
   ground behind them only shortens the arm. It never turns the view, so the user can look every
   way from everywhere. As the arm gets short its root rises to the eyes, or over the roof of a
   car, and who stands at the lens is thinned out of the picture (real-eye.js). */
import * as THREE from "./three.js";
import { memoryDate } from "./i18n.js";
import { createAreaMap } from "./real-map.js";
import { BACK_BIKE } from "./real-cycle.js";
import { walkPoint, walkScreen } from "./real-screen.js";
import { walkInput } from "./real-input.js";
import { editing, placeOf, shortcut } from "./keys.js";

const moves = new Set(["KeyW", "KeyA", "KeyS", "KeyD", "ArrowUp", "ArrowLeft", "ArrowDown", "ArrowRight"]);
const MIN_PITCH = -1.1, MAX_PITCH = 1.3;
// Metres and seconds. The view behind the user, and how steep it may look down.
const FAR = 7, BEHIND = 4.4, SHOULDER = 1.12, STEEP = 0.35, GLIDE_S = 1.6;
const ROOM = 3.2; // m: the camera's farthest distance in a room
const BESIDE = 0.55; // m: how far the camera looks past the shoulder there
const TRY_Y = 0.83, TRY_D = 3.05, TRY_S = 0.72; // who tries something on, from head to shoes
const TALL = 1.35; // that much farther off in a phone held upright, whose buttons lie over the top
const VIEW = "quotemem.universe.firstPerson";
const CHANGE = 0.28; // seconds to move between the shoulder and the eyes
const LOW = 0.12; // rad: behind a car, low enough to see through its rear window who drives
// m: how long the arm is before its root rises, and how far it rises, on foot and in a car
const SHORT = [2.2, 0.5], SHORT_CAR = [4.2, 1.05];
const AROUND = [0.16, 0.32, 0.48]; // rad: what comes near the arm from the side draws it in beforehand
const LEAST = 0.05; // m: the shortest arm still has a direction
const REST_S = 1.4; // the view stays where the user turned it this long, then goes behind the car again
const THUMB = 1.35, EVEN = 30, COAST = 12; // a thumb turns more, evenly, and the view runs on a little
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

// The warning uses a street-sized margin. Indoors that would count every
// pier, narrow passage and the end of the floor as the edge of the city.
export function cityLimit(world, edge, driving) {
  const twin = world.env.twin;
  if (!edge || (!twin?.palace && (driving || !twin?.halls))) { return edge; }
  const p = twin.group.worldToLocal(world.walkFeet(twin.group.position.clone()));
  if (twin.palace?.approach(p.x, p.z)) { return false; }
  return driving || !twin.halls || twin.halls.distance(p.x, p.z, 0, 0, true) < 0;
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
  const mate = node("div", bar, "roam-mate"); // who walks along
  mate.setAttribute("role", "status");
  const status = node("div", surface, "roam-status");
  const compass = ["ahead", "aheadRight", "right", "backRight", "behind", "backLeft", "left", "aheadLeft"];
  const box = node("div", surface, "roam-box");
  const card = node("div", box, "roam-card");
  for (const el of [bar, status, card]) { el.setAttribute("data-float-avoid", ""); }
  // a card that something of the place fills itself
  const leaf = node("div", box, "roam-card is-leaf");
  leaf.tabIndex = -1;
  leaf.setAttribute("role", "group");
  leaf.setAttribute("aria-live", "polite");
  leaf.setAttribute("data-float-avoid", "");
  const heading = node("strong", card), content = node("p", card), why = node("small", card);
  const more = node("button", card), along = node("button", card, "roam-along");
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
  let records = null, current = -1, view = null, friend = null, filled = false, roofed;
  let redraw = null;
  const set = (el, value) => { if (el.textContent !== value) { el.textContent = value; } };
  function showRecord() {
    if (!records || !view) { return; }
    const talk = view.kind === "person" || view.kind === "pet";
    along.hidden = !talk;
    along.textContent = tr(view.along ? "part" : "along");
    if (view.kind === "visitor") {
      heading.textContent = tr("visitor");
      content.textContent = tr("tip." + view.tip);
      more.hidden = false;
      more.textContent = tr("show") + " · " + tr(view.tip === "home" ? "start" : view.tip);
      return;
    }
    const record = records[current];
    heading.textContent = (talk ? view.name : tr(view.kind)) +
      (record ? "   ·   " + memoryDate(record) + "   " + (current + 1) + "/" + records.length : "");
    content.textContent = record ? record.statement : talk && records.length ? tr(view.kind === "pet" ? "petHello" : "hello") : tr("empty");
    card.scrollTop = content.scrollTop = 0;
    more.hidden = !records.length || (current === 0 && records.length === 1);
    more.textContent = tr(current < 0 ? "ask" : "next");
  }
  let destinations = 0;
  function label() {
    const selected = goal.value;
    goal.replaceChildren();
    goal.setAttribute("aria-label", tr("goal"));
    const choices = world.env.city?.goals ?? goals;
    destinations = choices.length;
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
    redraw?.();
  }
  // A destination chosen on the area map: one of the select's own, or a person ("person:" and the id).
  function go(id, name) {
    if (id.startsWith("person:")) { friend = { id, name }; label(); }
    if ([...goal.options].some((o) => o.value === id)) { goal.value = id; instructions(); }
  }
  let touch = false, handheld = false, tip = "", tipUntil = 0;
  const brief = {
    "use.visitor": "real.roam.ask", "use.clock": "real.roam.read", "use.library": "real.roam.read",
    "use.bike": "real.roam.ride", buy: "real.roam.buy", enjoy: "real.roam.enjoy", short: "real.roam.short",
    blocked: "real.roam.room", close: "card.close",
  };
  const drivingNow = () => view?.held && (view.kind === "car" || view.kind === "bike");
  // (a card of the place itself keeps the user where they stand)
  const reading = () => handheld && view?.held && !filled && !drivingNow() && view.kind !== "seat" && view.kind !== "cable";
  // What a phone is told for a few seconds, and once only if it goes by a name.
  function tell(key, name) {
    if (name && QMPrefs.getItem("quotemem.universe." + name, true)) { return; }
    if (name) { QMPrefs.setItem("quotemem.universe." + name, "1", true); }
    tip = key;
    tipUntil = performance.now() + (name ? 6500 : 9000);
    instructions();
  }
  function game(on) {
    if (handheld === on) { return; }
    handheld = on;
    tipUntil = 0;
    if (!on) {
      action.removeAttribute("aria-label");
      crouch.removeAttribute("aria-description");
      fast.removeAttribute("aria-pressed");
    }
    instructions();
    if (on) { tell("real.roam.hold", "crouchTip"); }
  }
  let messageUntil = 0;
  function announce(ok) {
    messageUntil = performance.now() + 2400;
    const key = goal.value === "bike" ? "real.roam.bikeReady" : "real.roam.ready";
    set(hint, t(ok ? key : "real.roam.noRoom"));
  }
  function instructions() {
    const riding = view?.held && view.kind === "bike";
    box.classList[riding ? "add" : "remove"]("on-bike");
    const driving = drivingNow();
    const label = t(goal.value === "bike" ? "real.roam.bringBike" : "real.roam.bring");
    if (!messageUntil || view?.held) {
      const crouch = ownWindow() ? "C / Ctrl" : "C";
      const keys = driving ? tr("drive") : view?.low ? t("real.roam.low", { crouch })
        : world.indoors ? t("real.roam.keysIn", { crouch })
          : t("real.roam.keys", { bring: label.toLowerCase(), crouch });
      set(hint, view?.toward ? handheld || touch ? "" : tr("cableKeys") : view?.noRoom ? t("real.roam.room") : view?.stuck ? t("real.roam.stuck")
        : handheld ? tipUntil && (tip !== "real.roam.hold" || !view?.held) ? t(tip) : "" : riding ? tr(touch ? "pedalTouch" : "pedal")
        : touch ? t("real.roam.touch") : keys);
    }
    bring.hidden = Boolean(view?.held || view?.low || world.indoors);
    set(bring, label);
    set(eyes, t("real.roam.first"));
    eyes.setAttribute("aria-label", t("real.roam.first"));
    key.hidden = touch || action.disabled;
    stick.hidden = !touch || Boolean(view?.held && !driving && !reading());
    fast.hidden = handheld ? !driving : stick.hidden;
    brake.hidden = !touch || !driving;
    jump.hidden = crouch.hidden = !touch || Boolean(view?.held);
    prone.hidden = handheld || jump.hidden;
    set(jump, t(view?.low ? "real.roam.rise" : "real.roam.jump"));
    set(crouch, t(handheld && view?.stance === 2 ? "real.roam.prone" : "real.roam.crouch"));
    set(prone, t("real.roam.prone"));
    crouch.setAttribute("aria-pressed", String(handheld ? Boolean(view?.stance) : view?.stance === 1));
    prone.setAttribute("aria-pressed", String(view?.stance === 2));
    stick.setAttribute("aria-label", t(driving ? "real.roam.steer" : "real.roam.move"));
    set(fast, t(!driving ? "real.roam.run" : handheld ? "real.roam.fast" : "real.roam.faster"));
    set(brake, t("real.roam.brake"));
    if (handheld) {
      surface.classList.toggle("is-driving", Boolean(driving));
      crouch.setAttribute("aria-description", t("real.roam.hold"));
    }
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
    leaf.replaceChildren(); filled = false; redraw = null;
    leaf.hidden = card.hidden = bar.hidden = box.hidden = status.hidden = true;
    instructions();
  }
  function update(yaw) {
    // A walk may have started before the district had destinations, and a house may open later.
    const count = world.env.city?.goals?.length;
    if (count && count !== destinations) { label(); }
    if (tipUntil && performance.now() >= tipUntil) { tipUntil = 0; instructions(); }
    if (messageUntil && performance.now() >= messageUntil) {
      messageUntil = 0;
      instructions();
    }
    const previous = view;
    view = world.options(goal.value);
    if (!view) { return; }
    const { held, kind, tokens, boost, speed, bearing, metres: d } = view;
    const driving = held && (kind === "car" || kind === "bike");
    // Somebody who sits is going nowhere: no limit to name.
    const edge = !(held && kind === "seat") && cityLimit(world, view.edge, driving);
    const direction = Math.round((yaw + Math.PI - bearing) / (Math.PI / 4));
    const mates = view.mates ?? [], rest = mates.length - 3;
    const names = mates.slice(0, 3).join(t("real.city.and"));
    const beside = names && t("real.city.with", { names }) + (rest > 0 ? " +" + rest : "");
    set(mate, beside);
    mate.hidden = !beside;
    const message = view.arrived ? tr("arrived") : tr(compass[(direction % 8 + 8) % 8]);
    const intent = (view.wayOut ?? world.indoors) ? "use.shopOut" : goal.value === "coffee" ? "cup"
      : "use." + (friend?.id === goal.value ? "person" : goal.value);
    const city = world.env.city;
    const loading = city && !city.ready && !city.failed;
    const aboard = driving && kind === goal.value;
    const fitting = kind === "gownTry" || kind === "gownBack" || kind === "gownFit";
    set(instruction, handheld && fitting ? view.name : view.toward ? "→ " + view.toward
      : aboard ? tr(view.busy ? "hurry" : kind === "bike" ? "off" : "out")
      : Number.isFinite(d) ? message + " · " + tr(intent)
      : loading ? t("twin.loading") : tr("none"));
    set(arrow, view.arrived ? "✓" : "↑");
    bar.hidden = false;
    goal.hidden = Boolean(view.toward);
    const mapped = world.env.twin && !driving;
    status.hidden = Boolean(mapped && !edge);
    arrow.hidden = aboard || !Number.isFinite(d);
    arrow.style.transform = view.arrived ? "none" : "rotate(" + (yaw + Math.PI - bearing) + "rad)";
    set(metres, !aboard && Number.isFinite(d) && !view.arrived ? Math.round(d) + " m" : "");
    set(status, mapped ? tr("edge") : (edge ? tr("edge") + "  ·  " : "") +
      (driving ? speed + " km/h" : tr("coins") + " " + tokens) +
      (boost ? "  ·  " + tr("boost") + " " + boost + "s" : ""));
    const disabled = handheld && !kind || kind === "coffee" && (tokens < 3 || boost > 0);
    if (previous?.held !== held || previous?.busy !== view.busy || action.disabled !== disabled ||
        previous?.low !== view.low || previous?.stance !== view.stance ||
        previous?.noRoom !== view.noRoom || previous?.stuck !== view.stuck ||
        roofed !== world.indoors) {
      roofed = world.indoors;
      action.disabled = disabled;
      instructions();
      if (handheld && !view.busy && drivingNow()) { tell("real.roam.wheel", "driveTip"); }
    }
    // what is said to a driver whose car is asked for, and the answer
    if (view.words) {
      set(heading, tr(view.words === "ask" ? "you" : "driver"));
      set(content, tr(view.words + ".car"));
    }
    // what somebody in here comes up to say
    const says = !view.words && !filled && !records && view.says;
    if (says) { set(heading, says.who); set(content, says.text); card.classList.add("is-said"); }
    else { card.classList.remove("is-said"); }
    if (says && says.side === "left") { card.classList.add("is-right"); } // (not over whoever speaks)
    else { card.classList.remove("is-right"); }
    set(why, says ? says.why : "");
    why.hidden = !says || !says.why;
    if (says || view.words) { more.hidden = along.hidden = true; }
    card.hidden = !records && !view.words && !says;
    leaf.hidden = !filled || Boolean(view.words);
    box.hidden = !kind && !handheld && !says;
    action.hidden = !kind && !handheld;
    if (handheld && !kind) {
      set(title, t("real.roam.use"));
      if (previous?.kind || !previous) { action.setAttribute("aria-label", title.textContent); }
    }
    if (!kind) { return; }
    set(key, fitting || ["cable", "car", "bike", "curtainsOpen", "curtainsClose", "keysPlay"].includes(kind) ? "F" : "E");
    const id = held && kind === "cable" ? "express" : view.busy ? "hurry" : view.blocked ? "blocked"
      : held ? kind === "bike" ? "off" : driving ? "out" : kind === "seat" ? "stand"
        : kind === "shop" ? "use.shop" : "close"
      : kind === "coffee" ? boost ? "enjoy" : tokens < 3 ? "short" : "buy" : "use." + kind;
    const short = handheld && brief[id];
    const text = short ? t(short) : tr(id);
    const full = (short && id !== "close" ? tr(id) : text) + (!held && view.name ? " · " + view.name : "");
    set(title, handheld ? text : full);
    if (handheld && action.getAttribute("aria-label") !== full) { action.setAttribute("aria-label", full); }
  }
  function use(ending = false) {
    if (!view?.kind || action.disabled) { return; }
    if (!view.busy && !(handheld && ["person", "pet", "visitor", "library", "clock"].includes(view.kind))) { clear(); }
    const hadFocus = leaf.contains?.(document.activeElement);
    const was = filled, answer = run(ending) || null;
    leaf.replaceChildren();
    filled = Boolean(answer?.draw);
    records = filled ? null : answer;
    leaf.hidden = !filled;
    const drawn = filled && answer.draw(leaf, shut);
    redraw = filled ? drawn || (() => { leaf.replaceChildren(); answer.draw(leaf, shut); }) : null;
    if (filled && !leaf.contains?.(document.activeElement)) {
      (leaf.querySelector?.("button") || leaf).focus({ preventScroll: true });
    } else if (!filled && was && hadFocus) { surface.parentElement?.focus({ preventScroll: true }); }
    current = view.kind === "person" || view.kind === "pet" ? -1 : 0;
    if (records) { showRecord(); }
    card.hidden = !records;
    if (!records) { heading.textContent = content.textContent = ""; }
  }
  // one of the card's own buttons closes it
  function shut(ending = false) {
    const keep = !leaf.contains?.(document.activeElement) && document.activeElement !== document.body && document.activeElement;
    use(ending);
    (keep || surface.parentElement)?.focus?.({ preventScroll: true });
  }
  action.addEventListener("click", () => use());
  more.addEventListener("click", () => {
    if (view.kind === "visitor") {
      goal.value = view.tip;
      use();
      surface.parentElement.focus({ preventScroll: true });
    } else { current = (current + 1) % records.length; showRecord(); }
  });
  along.addEventListener("click", () => { // asked and answered: the conversation is over
    world.accompany(!view.along);
    use();
    surface.parentElement.focus({ preventScroll: true });
  });
  goal.addEventListener("change", () => {
    instructions();
    surface.parentElement.focus({ preventScroll: true });
  });
  reset();
  label();
  return { update, use, label, reset, go, pad, instructions, stick, knob, fast, brake, jump,
    bring, eyes, announce, tell, action, crouch, prone, game,
    get handheld() { return handheld; }, get driving() { return drivingNow(); },
    get reading() { return reading(); },
    get goal() { return goal.value; }, get engaged() { return view?.held; },
    get reads() { return view?.held && filled; }, // a card of the place itself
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
  let backing = false;
  let rise = 0; // how far the root of the arm is above the shoulders
  let rest = 0;
  const thumb = { x: 0, y: 0, vx: 0, vy: 0, at: 0 }; // what a thumb has still to turn
  let glide = null; // the way up behind the user: {t, target (from the feet), up, length: [from, to], pitch: [from, to]}
  let steep = null; // in a car: how steep the view was outside it
  let before = null; // where the camera was, from the feet: {eye, target, feet}
  // A seated activity borrows the controls until its close button or the walk releases them.
  let loan, returnView;
  function release() {
    loan.leave();
    surface.style.visibility = toggle.style.visibility = "";
    container.classList.remove("is-seated");
    if (screenMode.active) screenMode.lend(false);
    loan = null;
    clear();
    if (outside) world.firstPerson(true);
  }
  const hud = streetHud(surface, hint, world, t, (ending) => {
    world.walkFeet(feet);
    const was = world.inCar || world.onBike;
    const lift = world.cable;
    const result = world.interact(ending);
    if (result?.take) {
      clear();
      straight();
      returnView = { eye: camera.position.clone(), aim: controls.target.clone(), feet: feet.clone(),
        fov: camera.fov, zoom: camera.zoom };
      if (outside) world.firstPerson(false);
      surface.style.visibility = toggle.style.visibility = "hidden";
      container.classList.add("is-seated");
      if (screenMode.active) screenMode.lend(true);
      loan = result;
      loan.take(container, camera, t, () => hud.use(), hud.handheld);
      hud.update(viewYaw());
      return;
    }
    if (loan) {
      release();
      if (ending || stage.reducedMotion) {
        camera.position.copy(returnView.eye);
        controls.target.copy(returnView.aim);
        lens(returnView.fov, returnView.zoom);
        returnView = null;
      }
      hud.update(viewYaw());
      return;
    }
    if (lift && !world.cable) { input.clear(); }
    if (!ending && was !== (world.inCar || world.onBike)) { blink(); }
    settle();
    if (result === "transfer") { blink(); faceExit(); return; }
    if (lift && !world.cable && !ending) { faceExit(); }
    return result;
  }, clear);
  // after a move that is no step: the camera comes along, and turns where the place asks it to
  function settle() {
    world.freeFrame(0, 0, 0, 0, 0, false);
    follow();
    turnView();
    hud.update(viewYaw());
  }
  // the camera's distance before it had to fit into a room, and the whole of an overhead view
  let roomy = null, tryView = null, belowRoof = false;
  const reach = () => (world.indoors ? ROOM * world.M : controls.maxDistance);
  const tall = () => (world.indoors && camera.aspect < 0.9 ? TALL : 1);
  // round to an angle, a tilt and a distance; behind: to wherever is behind the user by then
  function swingTo(toYaw, toPitch, toLen, to, behind) {
    const d = Math.max(world.minView, Math.min(reach() * tall(), camera.position.distanceTo(controls.target) || toLen));
    orbitLength = d;
    glide = { t: 0, seconds: TRY_S, behind, target: controls.target.clone().sub(feet), to,
      up: camera.up.clone(), length: [d, toLen],
      pitch: [Math.max(MIN_PITCH, Math.min(MAX_PITCH, pitchNow())), toPitch], yaw: [viewYaw(), toYaw] };
    if (stage.reducedMotion) { approach(0); }
  }
  function turnView(stopping = false) {
    let next = world.takeView?.() ?? null;
    // A roof hides the walker in plan view. Borrow the same shoulder view as
    // the shop, leaving the walk and the action key under the player's control.
    const covered = !stopping && mode() === "2d" && Boolean(world.env?.twin?.palace?.roofed);
    if (covered !== belowRoof) {
      belowRoof = covered;
      next ??= world.facing;
    }
    if (next === null) { return; }
    straight(); world.walkFeet(feet);
    if (next.kind === "back") { if (tryView) { turnBack(viewYaw()); } return; }
    // The next gown in a row is seen from where one looks already.
    if (next.far && tryView) { return; }
    tryView = next.kind || null;
    if (tryView && outside) { change(false, true); }
    let view;
    if (world.indoors || belowRoof || tryView) {
      if (!roomy && (world.indoors || belowRoof)) {
        const flat = mode() === "2d" && { up: camera.up.clone(), fov: camera.fov, zoom: camera.zoom,
          target: shoulders(), eye: camera.position.clone().sub(controls.target).add(shoulders()),
          ...(outside && { up: outside.up, fov: outside.fov, zoom: outside.zoom, ...outside.flat }) };
        roomy = { length: orbitLength, flat };
      }
      if (roomy?.flat || mode() === "2d") { overhead(null); }
      if (tryView) {
        const far = (next.far ?? (tryView === "user" ? TRY_D : 2.35)) * world.M;
        swingTo(next.yaw ?? roomiest(far), 0.06, Math.min(reach(), far) * tall(),
          up.clone().multiplyScalar((TRY_Y + (next.raise || 0)) * world.M));
        shoulder(stage.reducedMotion ? Infinity : 0); return;
      }
      orbitLength = Math.min(orbitLength, belowRoof ? ROOM * world.M : reach());
      view = { target: shoulders(), eye: round(next + Math.PI, 0.2, orbitLength).add(shoulders()) };
    } else {
      view = doorstep(next);
      if (roomy?.flat) { overhead(roomy.flat); }
      orbitLength = roomy?.length ?? orbitLength; roomy = null;
    }
    if (outside) { aim(next + Math.PI, 0.05); }
    else {
      glide = null;
      controls.target.copy(view.target).add(feet);
      camera.position.copy(view.eye).add(feet);
      camera.up.copy(view.up || up);
      camera.lookAt(controls.target);
    }
    shoulder(Infinity);
    if (!stage.reducedMotion) {
      stage.canvas?.animate?.([{ opacity: 0 }, { opacity: 1 }],
        { duration: 420, easing: "ease-out" });
    }
  }
  // The side with room for the whole figure: the front first, then ever farther round.
  function roomiest(far) {
    const front = world.facing ?? viewYaw(), way = offset.clone(); let best = front, most = 0;
    probe.copy(feet).add(shoulders());
    for (const k of [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6]) {
      const yaw = front + k * Math.PI / 6;
      offset.copy(round(yaw, 0.06, far));
      const free = sight(probe, "walk");
      if (free > most + 0.02) { most = free; best = yaw; }
      if (most === 1) { break; }
    }
    offset.copy(way);
    return best;
  }
  // from the front of what was tried on to behind the user again, or to their eyes
  function turnBack(yaw) {
    tryView = null;
    if (!first) {
      swingTo((world.facing ?? yaw) + Math.PI, 0.2,
        Math.min(reach(), Math.max(orbitLength, 2.1 * world.M)), shoulders(), 1);
    } else if (!world.recovering) { change(true); }
  }
  const shoulders = () => up.clone().multiplyScalar(SHOULDER * world.M);
  // The view once out of a room: overhead as before, or along the wall that is close behind.
  const doorstep = (yaw) => roomy?.flat || { target: shoulders(),
    eye: round(yaw + 1.6 + Math.PI, 0.2, roomy?.length ?? orbitLength).add(shoulders()) };
  // A room has a ceiling: an overhead view waits for the street.
  function overhead(flat) {
    const { fov, zoom } = flat || { fov: 50, zoom: 1 };
    if (!outside) { lens(fov, zoom); return; }
    Object.assign(outside, { fov, zoom, flat, up: (flat?.up || up).clone(), pitch: 0.2,
      target: shoulders() });
  }
  const upright = () => mode() === "3d" || belowRoof || world.indoors;
  // In a room one looks past the user's shoulder, or they would stand before what they look at.
  // The eye and what it turns round are both `aside`, only between two frames.
  const aside = new THREE.Vector3(), probe = new THREE.Vector3(), across = new THREE.Vector3();
  let beside = 0;
  function straight() {
    controls.target.sub(aside); camera.position.sub(aside);
    aside.set(0, 0, 0);
  }
  function shoulder(dt) {
    const offset = world.beside;
    if (!beside && !rise && !world.indoors && !offset) { return; }
    probe.copy(controls.target).sub(camera.position);
    across.crossVectors(probe, up).normalize();
    const w = outside || tryView === "user" ? 0 : !world.indoors ? offset ?? 0
      : camera.aspect > 1 ? offset ?? BESIDE : tryView ? BESIDE * 0.65 : 0;
    const to = w && across.lengthSq() > 0 && [w, w / 2].find((m) => world.sight(
      probe.copy(camera.position).sub(controls.target).addScaledVector(across, m * world.M), "lift") === 1) || 0;
    beside = stage.reducedMotion || Math.abs(beside - to) < 0.003 ? to
      : to + (beside - to) * Math.exp(-6 * dt);
    aside.copy(across).multiplyScalar(beside * world.M);
    if (!outside) { aside.y += rise; }
    controls.target.add(aside); camera.position.add(aside);
  }
  // out of a room, to its door in the street
  function stepOut() {
    if (!world.indoors) { return false; }
    if (hud.engaged) { hud.use(true); }
    world.walkFeet(feet);
    world.goOut();
    settle();
    return true;
  }
  const input = walkInput(surface, hud, look, zoom, sweep);
  const screenMode = walkScreen(container, surface, toggle, hud, t, clear, () => exit(true));
  hud.mapOpen = () => map?.large;
  hud.tap = ev => {
    if (hud.engaged || paused) { return; }
    const { x, y } = walkPoint(ev, stage.canvas);
    const hit = world.walkHit(x, y);
    if (hit?.use) { hud.use(); }
    else if (hit) { hud.go("person:" + hit.id, hit.name); }
  };
  const own = ownWindow();
  let ducked = false; // crouching for as long as Ctrl is down
  let first = QMPrefs.getItem(VIEW, true) === "1";
  let outside = null; // the orbit to resume, including its lens
  let glance = 0, lastSeat = null, lastTalk = false;
  let lastRide = null; // the way the car or bicycle pointed in the last picture from outside
  function choose(value) {
    if (!active || paused) { return; }
    tryView = null;
    if (first === value) { return; }
    first = value;
    QMPrefs.setItem(VIEW, first ? "1" : "0", true);
    hud.eyes.setAttribute("aria-pressed", String(first));
  }
  // out of the front view of what is tried on, the button and the key lead back to the user's eyes
  const swap = () => choose(tryView && first ? true : !first);
  hud.eyes.addEventListener("click", swap);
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
    screenMode.label();
    toggle.textContent = t("real.roam");
    hud.instructions();
  }
  label();
  function clear() {
    loan?.clear();
    input.clear(); map?.cancel();
    thumb.x = thumb.y = thumb.vx = thumb.vy = thumb.at = 0;
  }
  // A view on its way somewhere is kept as it will be: `to`, from the feet.
  function remember(to = null) {
    if (!active && (!world.anchored || stage.flying || settling() || !stage.running || !controls.enabled)) { return; }
    straight();
    world.walkFeet(feet);
    const view = to || (belowRoof && roomy?.flat) || (world.indoors && doorstep(world.doorYaw)) ||
      (outside && orbitPose()) || (glide && ahead()) || {
        eye: standOff().add(controls.target).sub(aside).sub(feet), target: controls.target.clone().sub(aside).sub(feet),
      };
    const metres = (p) => p.clone().divideScalar(world.M).toArray();
    world.saveWalk({ mode: mode(), eye: metres(view.eye), target: metres(view.target),
      up: (view.up || outside?.up || camera.up).toArray(),
      fov: view.fov ?? outside?.fov ?? camera.fov, zoom: view.zoom ?? outside?.zoom ?? camera.zoom });
  }
  const round = (yaw, pitch, length) => feet.clone().set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).multiplyScalar(length);
  function pitchNow() {
    offset.copy(camera.position).sub(controls.target);
    return Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
  }
  // A view that nobody walks in keeps its distance. Where the arm was shorter it looks from higher up.
  function standOff() {
    offset.copy(camera.position).sub(controls.target);
    const far = offset.length();
    if (!upright() || !world.env.city || world.cable || far > Math.min(closest, orbitLength) * 0.99) { return offset.clone(); }
    const yaw = viewYaw(), pitch = Math.max(0.2, pitchNow());
    for (const length of [orbitLength, closest]) {
      for (let p = pitch; p < 1.5; p += 0.25) {
        offset.copy(round(yaw, p, length));
        if (sight(controls.target, "lift") === 1) { return offset.clone(); }
      }
    }
    return round(yaw, 1.45, closest);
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
    straight();
    rise = 0;
    const yaw = viewYaw();
    world.walkFeet(feet);
    world.firstPerson(on && (instant || world.seated));
    if (on) {
      const target = controls.target.clone().sub(feet);
      const eye = camera.position.clone().sub(feet);
      const pitch = pitchNow();
      const flat = upright() ? null : { target, eye };
      outside = { up: camera.up.clone(), fov: camera.fov, zoom: camera.zoom, flat,
        pitch: glide?.pitch?.[1] ?? pitch,
        target: glide ? up.clone().multiplyScalar(SHOULDER * world.M) : target };
      orbitLength = glide?.length?.[1] ?? orbitLength;
      glide = instant ? null : { t: 0, eye };
      lastSeat = lastRide = null;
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
        const limit = sight(controls.target, "walk");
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
    const target = glide.to || (glide.seconds ? glide.target : shoulders());
    return { target, eye: round(glide.yaw ? glide.yaw[1] : viewYaw(),
      glide.pitch ? glide.pitch[1] : pitchNow(), glide.length ? glide.length[1] : orbitLength).add(target) };
  }
  function approach(dt) { // its next step, round wherever the user is now
    const yaw = viewYaw(), pitch = pitchNow(), k = progress(dt, glide.seconds ?? GLIDE_S);
    if (glide.behind && world.facing != null) { glide.yaw[1] = world.facing + Math.PI; }
    if (glide.length) { orbitLength = glide.length[0] * Math.pow(glide.length[1] / glide.length[0], k); }
    world.walkFeet(controls.target).add(glide.target);
    const to = glide.to || (!glide.seconds && shoulders());
    if (to) { controls.target.addScaledVector(glide.target, -k).addScaledVector(to, k); }
    camera.position.copy(controls.target).add(round(
      glide.yaw ? glide.yaw[0] + arc(glide.yaw[1] - glide.yaw[0]) * k : yaw,
      glide.pitch ? glide.pitch[0] + (glide.pitch[1] - glide.pitch[0]) * k : pitch, orbitLength));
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
    world.pause?.(false);
    if (loan || hud.engaged) { hud.use(true); }
    if (returnView) lens(returnView.fov, returnView.zoom);
    screenMode.stop();
    hud.game(false);
    if (outside) { change(false, true); }
    stepOut();
    if (belowRoof) { turnView(true); }
    hud.reset();
    const to = back && before && mode() === "3d" ? wayOut() : null;
    straight();
    if (!to) { camera.position.copy(standOff()).add(controls.target); camera.lookAt(controls.target); }
    remember(to || undefined);
    returnView = glide = before = steep = tryView = null;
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
    screenMode.start();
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
    rise = rest = 0;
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
    hud.game(screenMode.active);
    map?.reset();
    surface.hidden = false;
    toggle.setAttribute("aria-checked", "true");
    container.classList.add("is-roaming");
  }
  function down(ev) {
    if (ev.key === "Tab") { pointed = null; }
    if (!active || paused || ev.defaultPrevented || ev.altKey || ev.metaKey || editing(ev)) { return; }
    if (loan) { lend(ev, true); return; }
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
    else if (letter === "v") { if (!ev.repeat) { swap(); } }
    else if (letter === "h") { if (!ev.repeat) { summon(); } }
    else if (place === "Escape" || place === "KeyE" || letter === "f") {
      if (!ev.repeat) {
        if (place === "Escape") {
          if (hud.reads || (world.indoors && hud.engaged)) { hud.use(true); }
          else if (!stepOut()) { exit(true); }
        }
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
  function faceExit() {
    if (outside) { aim(world.facing + Math.PI, 0.04); }
    else if (upright()) { swingTo(world.facing + Math.PI, 0.055, Math.min(orbitLength, 3.2 * world.M), shoulders()); }
  }
  function frame(dt, elapsed) {
    if (paused) { return; }
    straight();
    if (first && !outside && !tryView && !world.recovering) { change(true, Boolean(world.cable) || stage.reducedMotion); }
    if (world.cable && (input.turn || input.tilt)) { look(240 * dt * input.turn, 200 * dt * input.tilt); }
    carry(dt);
    const yaw = viewYaw();
    const was = world.inCar || world.onBike;
    world.walkFeet(feet);
    const duck = input.ducking;
    if (duck !== ducked && world.posture("crouch", duck) !== false) { ducked = duck; }
    const jump = input.takeJump();
    const rise = world.low;
    // A narrow pedestrian entrance may leave no room to pivot. Let S
    // back the bicycle away until released. Space is always the brake.
    const twin = world.env.twin;
    if (world.onBike && input.forward < 0 && twin?.halls) {
      const p = twin.group.worldToLocal(offset.copy(feet));
      backing ||= twin.halls.blocksVehicle(p.x, p.z, 1.6);
    } else { backing = false; }
    const reverse = backing || (world.onBike && input.reversing);
    const forward = reverse ? BACK_BIKE : world.onBike && input.braking ? -1 : input.forward;
    const onLift = world.cable;
    world.freeFrame(dt, elapsed, input.across, forward, yaw, input.brisk, jump, input.braking, hud.reading);
    if (returnView) {
      // Walking can resume while the lens is still returning from a seated activity.
      // Carry the saved arm with the feet, including the first step out of the seat.
      if (!loan) {
        world.walkFeet(feet);
        offset.subVectors(feet, returnView.feet);
        returnView.eye.add(offset);
        returnView.aim.add(offset);
        returnView.feet.copy(feet);
      }
      const to = loan ? loan.view(camera) : returnView;
      const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 6);
      const fov = camera.fov + (to.fov-camera.fov)*k;
      if (Math.abs(camera.fov-to.fov)>.01) lens(fov, camera.zoom+(to.zoom-camera.zoom)*k);
      camera.position.lerp(to.eye,k);
      controls.target.lerp(to.aim,k);
      camera.lookAt(controls.target);
      if (!loan && (input.forward || input.across || camera.position.distanceTo(returnView.eye) < .002 * world.M)) {
        camera.position.copy(returnView.eye);
        controls.target.copy(returnView.aim);
        lens(returnView.fov, returnView.zoom);
        returnView = null;
      }
      return;
    }
    if (hud.handheld && world.impact >= 5 && !stage.reducedMotion) { navigator.vibrate?.(12); }
    if (was !== (world.inCar || world.onBike)) { blink(); }
    if (rise || !jump || !stage.reducedMotion) { follow(); }
    if (onLift && !world.cable) { input.clear(); faceExit(); }
    turnView();
    if (tryView && (input.forward || input.across) && !hud.engaged) { turnBack(yaw); }
    if (outside && (!first || world.recovering)) { change(false, Boolean(world.cable) || stage.reducedMotion); }
    if (outside) { eyeFrame(dt); }
    else { orbitFrame(dt, yaw); }
    shoulder(dt);
    const heading = viewYaw();
    hud.update(heading);
    map?.update(dt, world.areaMap?.heading?.(heading) ?? heading, hud.goal);
  }
  const rooms = () => world.env.twin?.cover ?? world.env.twin?.halls;
  function sight(target, mode) {
    const limit = world.sight(offset, mode), halls = rooms();
    return halls ? Math.min(limit, halls.sight(target, offset)) : limit;
  }
  // Drag and wheel events can be painted before the next walking step.
  // Shorten the final arm too, after any zoom interpolation.
  function placeOrbit() {
    const halls = rooms();
    if (halls && !world.cable) {
      // Leave a direction even at a zero-distance hit.
      const space = offset.length() * halls.sight(controls.target, offset);
      offset.setLength(Math.max(LEAST * world.M, space));
    }
    controls.minDistance = Math.min(closest, offset.length());
    camera.position.copy(controls.target).add(offset);
  }
  // How much of `offset`, the arm as the user wants it, is free from the root at controls.target.
  // `soon`: less, the nearer something beside it is, so that the arm is short by the time it is there.
  function clearance() {
    const halls = rooms(), palace = world.env.twin?.palace;
    let free = sight(controls.target, "walk");
    // A fitting mirror moves the view to one side. Check that parallel arm now,
    // or the first mouse movement finds the cabinet all at once.
    if (beside && palace) {
      across.crossVectors(up, offset).normalize();
      probe.copy(controls.target).addScaledVector(across, beside * world.M);
      free = Math.min(free, palace.sight(probe, offset));
    }
    let soon = free;
    if (halls) {
      for (const a of AROUND) {
        for (const side of [-a, a]) {
          const there = halls.sight(controls.target, probe.copy(offset).applyAxisAngle(up, side));
          soon = Math.min(soon, there + (1 - there) * a / (AROUND.at(-1) + AROUND[0]));
        }
      }
    }
    return [free, soon];
  }
  // The arm along `offset`, `near` long in the last picture.
  function reachOut(dt, near, gliding) {
    const { M } = world, whole = offset.length();
    const [short, most] = world.inCar ? SHORT_CAR : SHORT;
    let [free, soon] = clearance();
    const span = Math.min(whole, short * M);
    let to = most * M * (1 - THREE.MathUtils.smoothstep(whole * soon, 0.2 * span, span));
    if (to > 0.001 * M) { // no higher than the ceiling
      const way = offset.clone();
      offset.set(0, to, 0);
      to *= sight(controls.target, "lift");
      offset.copy(way);
    }
    rise = stage.reducedMotion ? to : to + (rise - to) * Math.exp(-9 * dt);
    if (rise < 0.001 * M) { rise = 0; }
    else {
      controls.target.y += rise;
      [free, soon] = clearance();
      controls.target.y -= rise;
    }
    const wanted = whole * soon, now = Math.min(near, whole);
    let length = wanted;
    if (!stage.reducedMotion) {
      length = now + (wanted - now) * (1 - Math.exp((wanted > now ? -5 : gliding ? -6 : -16) * dt));
      if (!gliding) { length = Math.min(length, whole * free); }
    }
    offset.setLength(Math.max(LEAST * M, length));
  }
  function orbitFrame(dt, yaw) {
    if (world.cable && upright()) {
      // The well is intentionally solid to a walker. Follow the suspended
      // floor instead. Stay under the canopy and inside the surveyed gap.
      glide = null; rise = 0;
      const { cabin, left } = world.cable.state;
      const margin = THREE.MathUtils.smoothstep(Math.min(world.cable.run - left, left), 6, 11);
      const air = margin * (1 - THREE.MathUtils.smoothstep(cabin.along / world.cable.length, 0.83, 0.92));
      const length = 4.9 + air * Math.max(3.8, Math.min(6, orbitLength / world.M));
      const pitch = Math.max(-0.13 - margin * 0.37, Math.min(0.51 + 0.68 * margin, pitchNow()));
      world.walkFeet(controls.target).add(shoulders());
      camera.position.copy(controls.target).add(round(yaw, pitch, length * world.M));
      camera.up.copy(up); camera.lookAt(controls.target);
      return;
    }
    const near = glide?.seconds ? glide.length?.[1] ?? orbitLength
      : camera.position.distanceTo(controls.target);
    const gliding = Boolean(glide);
    lean();
    if (glide) { approach(stage.reducedMotion ? GLIDE_S : dt); }
    if (upright() && world.env.city) {
      // Forwards the camera goes behind the car again. Backwards it turns with it from wherever the
      // user has put it, so one may look back, and the stick still means the same in the picture.
      const heading = world.behindYaw, ride = world.inCar || world.onBike ? world.facing : null;
      rest = Math.max(0, rest - dt);
      const turn = stage.reducedMotion ? 0
        : heading == null ? ride == null || lastRide == null ? 0 : arc(ride - lastRide)
          : rest || input.looking ? 0 : arc(heading + Math.PI - yaw) * (1 - Math.exp(-dt * 4));
      lastRide = ride;
      offset.copy(camera.position).sub(controls.target).setLength(orbitLength);
      if (turn) {
        offset.applyAxisAngle(up, turn);
        camera.up.applyAxisAngle(up, turn);
      }
      reachOut(dt, near, gliding);
      placeOrbit();
      camera.lookAt(controls.target);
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
  function lend(ev, held) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
    if (!ev.repeat) loan.key(placeOf(ev), held);
  }
  window.addEventListener("keyup", ev => loan ? lend(ev, false) : input.lift(ev), opt);
  for (const event of ["blur", "resize", "orientationchange"]) {
    window.addEventListener(event, clear, { signal: events.signal });
  }
  window.screen?.orientation?.addEventListener("change", clear, { signal: events.signal });
  function interrupt() {
    if (active && world.cable) { hud.use(true); remember(); }
  }
  stage.canvas?.addEventListener?.("webglcontextlost", interrupt, opt);
  window.addEventListener("pagehide", () => { clear(); interrupt(); remember(); }, opt);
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
      // Keep a little horizontal projection for heading at the zenith.
      const pitch = Math.max(-1.56, Math.min(1.49, pitchNow() + dy * 0.005));
      aim(viewYaw() - dx * 0.006, pitch);
      return;
    }
    if (glide?.yaw) { glide = null; }
    if (glide) { glide.pitch = null; } // from here on the angle is the user's
    rest = REST_S;
    const turn = -dx * 0.006;
    offset.copy(camera.position).sub(controls.target);
    offset.applyAxisAngle(up, turn);
    camera.up.applyAxisAngle(up, turn);
    if (upright()) {
      right.crossVectors(offset, camera.up).normalize();
      const pitch = Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
      const next = Math.max(Math.min(world.cable ? -0.5 : MIN_PITCH, pitch), Math.min(Math.max(MAX_PITCH, pitch), pitch + dy * 0.005));
      offset.applyAxisAngle(right, next - pitch);
      camera.up.applyAxisAngle(right, next - pitch);
    }
    placeOrbit();
    camera.lookAt(controls.target);
  }
  // A thumb reports its way in uneven steps. Turn it evenly, and let a flick run on.
  function sweep(dx, dy) {
    const now = performance.now(), dt = Math.max(4, now - thumb.at) / 1000, k = dt > 0.1 ? 1 : 0.4;
    thumb.at = now;
    thumb.x += dx; thumb.y += dy;
    thumb.vx += (dx / dt - thumb.vx) * k; thumb.vy += (dy / dt - thumb.vy) * k;
  }
  function carry(dt) {
    if (!thumb.at) { return; }
    const still = performance.now() - thumb.at;
    if (stage.reducedMotion || (input.looking && still > 60)) { thumb.vx = thumb.vy = 0; }
    else if (!input.looking) {
      thumb.x += thumb.vx * dt; thumb.y += thumb.vy * dt;
      const left = Math.exp(-COAST * dt);
      thumb.vx *= left; thumb.vy *= left;
    }
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-EVEN * dt), x = thumb.x * k, y = thumb.y * k;
    thumb.x -= x; thumb.y -= y;
    if (Math.abs(x) + Math.abs(y) > 0.001) { look(x * THUMB, y * THUMB); }
    else if (!input.looking) { thumb.x = thumb.y = thumb.vx = thumb.vy = thumb.at = 0; }
  }
  function zoom(factor) {
    if (!active || paused || factor === 1) { return; }
    if (first) { if (factor > 1) { choose(false); } return; }
    if (outside) { return; }
    if (!upright()) {
      // The overhead view has just one height.
      if (factor < 1) { choose(true); }
      return;
    }
    offset.copy(camera.position).sub(controls.target);
    if (glide?.yaw) { glide = null; }
    if (glide) { glide.length = null; }
    before = null;
    const length = orbitLength * factor, arm = offset.length();
    const whole = arm > orbitLength * 0.999; // nothing is in the way
    orbitLength = Math.max(world.minView, Math.min(reach(), length));
    offset.setLength(whole ? orbitLength : Math.min(arm, orbitLength));
    placeOrbit();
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
      world.pause?.(value);
      clear();
      if (!value) { return; }
      world.quietDrive?.();
      dismiss();
      if (loan || world.cable) { hud.use(true); }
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
