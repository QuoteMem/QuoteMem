/* A touch keeps its job until release. In particular the stick isn't a
   participant in a pinch, and a pedal doesn't become a tap on the street.
   The left thumb goes, backs and steers, as in the usual phone games. Nothing the right
   thumb does is needed to get along, so it is free for the boost, the brake and the view. */
import { walkPoint } from "./real-screen.js";

const TAP_MS = 300;
const LOCK = 2.1; // times the stick's reach: pushed up this far, a walk goes on by itself
const ramp = (v, still, full) =>
  Math.sign(v) * Math.min(1, Math.max(0, (Math.abs(v) - still) / (full - still)));

export function tilt(dx, dy, radius, driving) {
  const length = Math.hypot(dx, dy);
  const reach = Math.min(1, length / radius);
  if (driving) {
    // One thumb holds the throttle and the wheel. Each has its own slack, so a push that leans
    // a little goes straight on, and a bend keeps the throttle open.
    const k = reach / (length || 1);
    return { across: ramp(dx * k, 0.16, 1), forward: ramp(-dy * k, 0.24, 0.6), run: false };
  }
  const k = Math.min(1, Math.max(0, (reach - 0.16) / 0.54)) / (length || 1);
  return { across: dx * k, forward: -dy * k, run: reach >= 0.93 };
}

export function thumbPad(surface, hud, look, zoom, leap) {
  const { stick, knob, fast, brake, jump, crouch } = hud;
  const fingers = new Map();
  let motion = null;
  let cruise = false; // a tapped boost stays on while the stick keeps the car going
  let march = false; // a walk that goes on without the thumb
  function owner(button) {
    for (const f of fingers.values()) { if (f.button === button) { return f; } }
  }
  function keep(boost, walk = false) {
    if (cruise !== boost) { cruise = boost; fast.setAttribute("aria-pressed", String(boost)); }
    if (march !== walk) { march = walk; stick.classList.toggle("is-locked", walk); }
  }
  function boosting() {
    if (cruise && !hud.driving) { keep(false); }
    return Boolean(hud.driving && (cruise || owner(fast)));
  }
  function marching() {
    if (march && hud.engaged) { keep(cruise); }
    return march && !owner(stick);
  }
  function take(ev) {
    const button = ev.target.closest("button");
    const scroll = ev.target.closest(".roam-card,.recall-note,.qm-twin-credits");
    const map = ev.target.closest(".roam-map");
    if (ev.target.closest("a,summary,select") || map && !button || hud.mapOpen() && !map) { return; }
    const point = walkPoint(ev, surface);
    const left = !button && !scroll && point.x < surface.clientWidth * 0.44 && !stick.hidden;
    const control = left ? stick : button;
    if (control && owner(control)) { return; }
    const f = { ...point, start: point, button: control, scroll, tap: true };
    fingers.set(ev.pointerId, f);
    if (map) { return; } // leave capture to the map
    (control || surface).setPointerCapture(ev.pointerId);
    if (!control && !scroll) {
      surface.parentElement.focus({ preventScroll: true });
      for (const other of fingers.values()) {
        if (other !== f && !other.button && !other.scroll) { other.tap = f.tap = false; }
      }
    }
    if (control === fast) { f.was = cruise; f.since = performance.now(); }
    if (control === brake || control === hud.action) { keep(false); }
    if (control === stick) {
      keep(cruise);
      const radius = stick.offsetWidth / 2;
      stick.style.left = (point.x - radius) + "px";
      stick.style.top = (point.y - radius) + "px";
      f.radius = radius * 0.67;
    }
    if (control === jump) { leap(); }
    if (control === crouch) {
      f.timer = setTimeout(() => { f.long = true; hud.prone.click(); }, 500);
    }
    control?.classList.add("is-held");
  }
  function move(ev) {
    const f = fingers.get(ev.pointerId);
    if (!f) { return; }
    const { x, y } = walkPoint(ev, surface);
    const dx = x - f.start.x, dy = y - f.start.y;
    if (Math.hypot(dx, dy) > 6) { f.tap = false; }
    if (f.button === stick) {
      const k = Math.min(1, f.radius / (Math.hypot(dx, dy) || 1));
      knob.style.transform = `translate(${dx * k}px, ${dy * k}px)`;
      motion = tilt(dx, dy, f.radius, hud.driving);
      if (motion.forward < 0) { keep(false); }
      if (!hud.driving) { keep(false, -dy > f.radius * LOCK && Math.abs(dx) < -dy / 2); }
    } else if (f.scroll) {
      f.scroll.scrollTop += f.y - y;
    } else if (!f.button) {
      const other = [...fingers.values()].find(g => g !== f && !g.button && !g.scroll);
      if (other) {
        const span = (a, b) => Math.max(8, Math.hypot(other.x - a, other.y - b));
        zoom(span(f.x, f.y) / span(x, y));
      } else { look(x - f.x, y - f.y); }
    } else if ([jump, crouch, fast, brake, hud.action].includes(f.button)) {
      look(x - f.x, y - f.y);
    }
    f.x = x;
    f.y = y;
  }
  function release(id, up) {
    const f = fingers.get(id);
    if (!f) { return; }
    fingers.delete(id);
    clearTimeout(f.timer);
    const button = f.button;
    button?.classList.remove("is-held");
    if (button === stick) {
      stick.style.left = stick.style.top = knob.style.transform = "";
      motion = null;
      keep(false, Boolean(up && march && !hud.driving));
    }
    if (button === fast && hud.driving) {
      const tapped = up && performance.now() - f.since < TAP_MS;
      keep(Boolean(tapped && !f.was && owner(stick) && !owner(brake)));
    }
    if (!up || f.long) { return; }
    if (!button || button === stick) {
      if (f.tap && !f.scroll && !hud.mapOpen()) { hud.tap(up); }
    } else if (button === crouch || (f.tap && ![jump, fast, brake].includes(button))) {
      button.click();
    }
  }
  return {
    take, move, end(ev) { release(ev.pointerId, ev.type === "pointerup" && ev); },
    clear() { for (const id of fingers.keys()) { release(id, false); } keep(false); },
    get looking() {
      for (const f of fingers.values()) { if (!f.scroll && (!f.button || !f.tap && f.button !== stick)) { return true; } }
      return false;
    },
    get across() { return motion?.across || 0; },
    get forward() { return motion?.forward || Number(boosting() || marching()); },
    get brisk() { return boosting() || marching() || Boolean(motion?.run); },
    get brake() { return Boolean(owner(brake)); },
  };
}
