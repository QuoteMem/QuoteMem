/* One set of directions for a walk or drive. Only the finger that took a control
   moves it or lets it go. The eight sectors match the eight keyboard directions. */
const SECTOR = Math.tan(Math.PI / 8);
const axis = (x, y) => Math.abs(x) > Math.abs(y) * SECTOR ? Math.sign(x) : 0;

/* A key by its place on the board, so that a layout keeps the shape of WASD. Remote
   desktops and on-screen keyboards may send a letter without its place. */
const position = code => code === "Unidentified" ? "" : code;
export function placeOf({ code, key }) {
  if (key === " ") { return "Space"; }
  if (key === "Escape") { return key; }
  if (position(code)) { return code; }
  const typed = key.normalize("NFKC");
  return /^[a-z]$/i.test(typed) ? "Key" + typed.toUpperCase() : typed;
}
const TYPED_MS = 250; // a character arrives pressed and released at once: held until its repeat

export function walkInput(surface, { stick, knob, fast, brake, jump }, look) {
  const keys = new Map(); // a place on the board → until when it is held
  const hands = new Map();
  const taps = new Map();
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
    if (ev.button !== 0 || surface.hidden) { return; }
    const button = ev.target.closest("button");
    if (button && ![stick, fast, brake, jump].includes(button)) {
      // Only the primary touch gets a browser click.
      if (ev.pointerType === "touch" && !ev.isPrimary) { taps.set(ev.pointerId, button); }
      return;
    }
    if (ev.target.closest("select,.roam-card,.roam-map")) { return; }
    const control = button || surface;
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
    if (drag?.id === ev.pointerId) {
      look(clientX - drag.x, clientY - drag.y);
      drag.x = clientX;
      drag.y = clientY;
    }
  }
  function end(ev) {
    for (const [control, hand] of hands) {
      if (hand.id === ev.pointerId) { release(control); }
    }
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
    if (position(ev.code)) { keys.delete(place); }
    else if (keys.has(place)) { keys.set(place, performance.now() + TYPED_MS); }
  }
  const held = (...places) => Number(places.some(p => keys.get(p) > performance.now()));
  const combine = (a, b) => Math.sign(a + b);
  return {
    press, lift, leap,
    takeJump() { const pressed = queued; queued = false; return pressed; },
    get looking() { return hands.has(surface); },
    get across() {
      return combine(x, held("KeyD", "ArrowRight") - held("KeyA", "ArrowLeft"));
    },
    get forward() {
      if (hands.has(brake)) { return 0; }
      return combine(y, held("KeyW", "ArrowUp") - held("KeyS", "ArrowDown"));
    },
    get brisk() { return hands.has(fast) || held("Shift", "ShiftLeft", "ShiftRight"); },
    clear() {
      queued = false;
      keys.clear();
      taps.clear();
      for (const control of hands.keys()) { release(control); }
    },
  };
}
