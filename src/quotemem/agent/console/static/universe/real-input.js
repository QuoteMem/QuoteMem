/* One set of directions for a walk or drive. Only the finger that took a control
   moves it or lets it go. The fixed pad follows the keyboard. */
import { thumbPad } from "./real-pad.js";
import { editing, placeOf } from "./keys.js";

const SECTOR = Math.tan(Math.PI / 8);
const axis = (x, y) => Math.abs(x) > Math.abs(y) * SECTOR ? Math.sign(x) : 0;

const TYPED_MS = 250; // a character arrives pressed and released at once: held until its repeat

// look: a mouse turns the view at once. sweep: a thumb on the phone's pad does.
export function walkInput(surface, hud, look, zoom, sweep = look) {
  const { stick, knob, fast, brake, jump } = hud;
  const pad = thumbPad(surface, hud, sweep, zoom, leap);
  const mobile = ev => hud.handheld && ev.pointerType === "touch";
  const keys = new Map(); // a place on the board → until when it is held
  const hands = new Map();
  const taps = new Map();
  let pinch = null;
  let x = 0, y = 0, queued = false;
  function leap() { queued = true; }
  jump.addEventListener("click", ev => {
    if (!ev.detail && !ev.pointerType) { leap(); }
  });

  function push(dx, dy, radius) {
    const distance = Math.hypot(dx, dy);
    const k = distance ? Math.min(1, radius / distance) : 0;
    knob.style.transform = `translate(${dx * k}px, ${dy * k}px)`;
    x = distance < 8 ? 0 : axis(dx, dy);
    y = distance < 8 ? 0 : axis(-dy, dx);
  }
  function release(control) {
    hands.delete(control);
    if (control === stick) { push(0, 0, 0); }
    if (control !== surface) { control.classList.remove("is-held"); }
  }
  function take(ev) {
    if (ev.button !== 0 || surface.hidden || editing(ev)) { return; }
    if (mobile(ev)) { pad.take(ev); return; }
    const button = ev.target.closest("button");
    if (button && ![stick, fast, brake, jump].includes(button)) {
      // Only the primary touch gets a browser click.
      if (ev.pointerType === "touch" && !ev.isPrimary) { taps.set(ev.pointerId, button); }
      return;
    }
    if (ev.target.closest(".roam-card,.roam-map")) { return; }
    const control = button || surface;
    if (control === surface && hands.has(surface) && ev.pointerType === "touch" && !pinch) {
      surface.setPointerCapture(ev.pointerId);
      pinch = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
      return;
    }
    if (hands.has(control)) { return; }
    const hand = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
    control.setPointerCapture(hand.id);
    hands.set(control, hand);
    if (control === surface) {
      surface.parentElement.focus({ preventScroll: true });
    } else {
      control.classList.add("is-held");
      if (control === jump) { leap(); }
      if (control === stick) {
        const r = stick.getBoundingClientRect();
        hand.x = r.left + r.width / 2;
        hand.y = r.top + r.height / 2;
        hand.radius = r.width * 0.30;
        push(ev.clientX - hand.x, ev.clientY - hand.y, hand.radius);
      }
    }
  }
  function move(ev) {
    if (mobile(ev)) { pad.move(ev); return; }
    const { clientX, clientY } = ev;
    if (clientX < 0 || clientY < 0 || clientX >= window.innerWidth ||
        clientY >= window.innerHeight || (ev.pointerType === "mouse" && !(ev.buttons & 1))) {
      end(ev);
      return;
    }
    const thumb = hands.get(stick);
    if (thumb?.id === ev.pointerId) {
      push(clientX - thumb.x, clientY - thumb.y, thumb.radius);
    }
    const drag = hands.get(surface);
    if (drag && pinch && (drag.id === ev.pointerId || pinch.id === ev.pointerId)) {
      const span = () => Math.max(8, Math.hypot(pinch.x - drag.x, pinch.y - drag.y));
      const before = span();
      const finger = drag.id === ev.pointerId ? drag : pinch;
      finger.x = clientX;
      finger.y = clientY;
      zoom(before / span());
    } else if (drag?.id === ev.pointerId) {
      look(clientX - drag.x, clientY - drag.y);
      drag.x = clientX;
      drag.y = clientY;
    }
  }
  function end(ev) {
    if (mobile(ev)) { pad.end(ev); return; }
    for (const [control, hand] of hands) {
      if (hand.id === ev.pointerId) { release(control); }
    }
    if (pinch && !hands.has(surface)) { hands.set(surface, pinch); pinch = null; }
    if (pinch?.id === ev.pointerId) { pinch = null; }
    const button = taps.get(ev.pointerId);
    taps.delete(ev.pointerId);
    if (button && ev.type === "pointerup" &&
        button.contains(document.elementFromPoint(ev.clientX, ev.clientY))) {
      button.click();
    }
  }
  surface.addEventListener("pointerdown", take, true);
  surface.addEventListener("pointermove", move);
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
    surface.addEventListener(event, end);
  }

  function press(ev) { keys.set(placeOf(ev), Infinity); }
  function lift(ev) {
    const place = placeOf(ev);
    if (ev.code && ev.code !== "Unidentified") { keys.delete(place); }
    else if (keys.has(place)) { keys.set(place, performance.now() + TYPED_MS); }
  }
  const held = (...places) => Number(places.some(p => keys.get(p) > performance.now()));
  const combine = (a, b) => Math.max(-1, Math.min(1, a + b));
  const stopping = () => hands.has(brake) || pad.brake || Boolean(held("Space")); // pressed at the wheel only
  return {
    press, lift, leap,
    takeJump() { const pressed = queued; queued = false; return pressed; },
    get turn() { return held("ArrowRight") - held("ArrowLeft"); },
    get tilt() { return held("ArrowDown") - held("ArrowUp"); },
    get looking() { return hands.has(surface) || pad.looking; },
    get reversing() { return pad.forward < 0 && !stopping(); },
    get braking() { return stopping(); },
    get across() {
      return combine(x + pad.across, held("KeyD", "ArrowRight") - held("KeyA", "ArrowLeft"));
    },
    get forward() {
      if (stopping()) { return 0; }
      return combine(y + pad.forward, held("KeyW", "ArrowUp") - held("KeyS", "ArrowDown"));
    },
    get ducking() { return Boolean(held("ControlLeft", "ControlRight")); },
    get brisk() { return pad.brisk || hands.has(fast) || held("Shift", "ShiftLeft", "ShiftRight"); },
    clear() {
      queued = false;
      pad.clear();
      keys.clear();
      taps.clear();
      pinch = null;
      for (const control of hands.keys()) { release(control); }
    },
  };
}
