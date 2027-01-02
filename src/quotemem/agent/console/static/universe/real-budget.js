/* What the real skin may spend on a frame (real-post.js, real-env.js,
   web-kit.js); plain data and arithmetic, no three.js, so it is tested in Node.

   PIXELS[tier]: the most pixels the scene is drawn with, whatever the window's size: [for a small
     window, for a large one]; between the two, one for each CSS pixel.
   canvasRatio(width, height, dpr) → the canvas's pixels per CSS pixel, on every tier: what the memory
     cards are drawn at.
   sceneScale(width, height, ratio, tier, moving) → scene size as a share of the canvas (0 to 1): a
     window small enough is drawn one to one, a large one within the tier's pixels and scaled up by
     the last pass, so a 5K window costs what a laptop's does.
   cascadePlan(state) -> which sun shadows need redrawing. The far map belongs to the
     scenery. Only nearby figures need a moving shadow.
   createBakePace() → {due(now), done(now, took)}: how many light probes a frame bakes while the place loads.
   createTierChooser() → {sample(dt, tier), reset()}: the automatic tier, from the frame intervals. */

// A phone or a tablet, however it is held and however large the window is: its main pointer is a finger.
// A laptop whose screen can also be touched has a mouse or a touchpad first, and keeps a computer's budget.
export const handheld = () => typeof window !== "undefined" && Boolean(window.matchMedia?.("(pointer: coarse)").matches);

export const SNOW = Object.freeze({ high: 48000, medium: 17000, low: 6000 });
export const PIXELS = Object.freeze({ high: [4.5e6, 4.5e6], medium: [2.3e6, 2.5e6], low: [1.8e6, 1.8e6] });

// Leave room for the depth and colour targets, including while rotating.
export function cityRatio(width, height, dpr) {
  return Math.min(dpr || 1, 1.25, Math.sqrt(600000 / (Math.max(1, width) * Math.max(1, height))));
}

// The desktop canvas follows the display up to two pixels per CSS pixel and 4K.
const CANVAS = 3840 * 2160;
export function canvasRatio(width, height, dpr) {
  return Math.min(Math.max(1, dpr || 1), 2, Math.max(1, Math.sqrt(CANVAS / (Math.max(1, width) * Math.max(1, height)))));
}
// Density and total pixels during movement. Cards always use the canvas.
const MOTION = { high: [1.625, 2.3e6], medium: [1.35, 1.65e6], low: [1.15, 1.1e6] };
export function sceneScale(width, height, ratio, tier, moving = false) {
  const css = Math.max(1, width) * Math.max(1, height);
  const [least, most] = PIXELS[tier] || PIXELS.medium;
  const [density, limit] = MOTION[tier] || MOTION.medium;
  const pixels = moving ? Math.min(limit, css * density ** 2) :
    Math.min(most, Math.max(least, css));
  return Math.min(1, Math.sqrt(pixels / css) / ratio);
}

// Each map covers a wider frustum. Measure translation relative to its own depth.
export const COVER = Object.freeze({ widen: 1.12, turn: 0.05, shift: 0.05 });
export function cascadePlan({
  sinceNear, sinceFar, nearTurn = 0, nearShift = 0, farTurn = 0, farShift = 0,
  walking = false, compact = false, still = false, loading = false, changed = false,
}) {
  if (changed || !Number.isFinite(sinceNear) || !Number.isFinite(sinceFar)) {
    return { near: true, far: true };
  }
  const lost = (turn, shift) => turn > COVER.turn || shift > COVER.shift;
  const far = lost(farTurn, farShift) || (loading && sinceFar >= 8);
  const idle = (loading || !still) && sinceNear >= (far ? 4 : 3);
  // Reuse a moving shadow for one frame while the camera stays inside the map.
  const moving = walking && (!compact || sinceNear >= 2);
  return { near: moving || lost(nearTurn, nearShift) || idle, far };
}

/* The automatic tier, for a page whose scene costs the GPU about what its pixels do. It judges short
   windows (WINDOW_S, the slowest tenth of the frames left out: a hitch is not the pace). Two slow windows
   in a row (under 40 frames a second) step it down; a steady fast stretch tries the next tier up, which is
   kept only where it stays smooth (high over 50, medium over 42): its first slower window takes it back.
   A tier lost within a minute of being tried comes again four times later each time. A browser
   pacing a page it does not show (a steady 1/20 or 1/15 s) is not this GPU. sample(dt, tier) → the tier
   to change to, or null. */
export const TIER_ORDER = Object.freeze(["high", "medium", "low"]);
const WINDOW_S = 0.7; const SLOW = 1 / 40; const TRY_SLOW = { high: 1 / 50, medium: 1 / 42 }; const FAST = 1 / 55; const TRY_AFTER = 3; const TRY_MAX = 240;
export function createTierChooser(compact = false) {
  // Street detail is fixed at load. Shed pixels quickly and retry medium only after sustained headroom.
  const windowTime = compact ? 0.32 : WINDOW_S;
  const tryAfter = compact ? 15 : TRY_AFTER;
  let frames = []; let sum = 0; let rest = 0.5; let slow = 0; let calm = 0; let wait = tryAfter; let trial = 0; let up = Infinity; // s since it last went up
  const down = (tier) => { trial = 0; if (up < 60) { wait = Math.min(TRY_MAX, wait * 4); } up = Infinity; return change(tier); };
  const change = (tier) => { frames = []; sum = 0; rest = 0.4; slow = 0; calm = 0; return tier; };
  return {
    sample(dt, tier) {
      if (!(dt > 0)) { return null; }
      if (rest > 0) { rest -= Math.min(dt, 0.1); return null; } // the first frames after a change build its targets
      frames.push(dt); sum += dt; up += dt;
      if (sum < windowTime || frames.length < 6) { return null; }
      const sorted = [...frames].sort((a, b) => a - b); const kept = sorted.slice(0, Math.max(1, Math.ceil(sorted.length * 0.9)));
      const mean = kept.reduce((a, b) => a + b, 0) / kept.length; const paced = [1 / 20, 1 / 15].some((p) => Math.abs(mean - p) < 0.0015) && kept[kept.length - 1] - kept[0] < 0.004;
      const spent = sum;
      frames = []; sum = 0;
      if (paced && !compact) { slow = 0; calm = 0; return null; }
      const i = TIER_ORDER.indexOf(tier);
      if (mean > (trial > 0 ? TRY_SLOW[tier] || SLOW : SLOW)) {
        calm = 0; slow += 1;
        return (compact || trial > 0 || slow >= 2) && i < 2 ? down(TIER_ORDER[i + 1]) : null;
      }
      slow = 0;
      if (trial > 0) { trial -= 1; }
      calm = mean < FAST ? calm + spent : 0;
      if (calm >= wait && i > (compact ? 1 : 0)) { trial = 4; up = 0; return change(TIER_ORDER[i - 1]); }
      return null;
    },
    reset() { change(null); },
  };
}

/* The light probes are baked a few at a time between the frames: due(now) → how many to bake in this
   frame (0: none); done(now, took) after they were. A step takes about a third of a frame and is followed
   by a rest twice its length, a frame at least, so the page keeps most of its pace while they are baked. */
export function createBakePace() {
  let count = 2; let next = 0; let pace = 0; let at = 0; let last = false; // pace: of the frames without a step (ms)
  return {
    due(now) {
      if (at && !last) { pace = pace ? pace + (now - at - pace) * 0.3 : now - at; }
      at = now;
      last = !last && now >= next;
      return last ? count : 0;
    },
    done(now, took) {
      const room = pace > 250 ? Math.min(1000, pace) : Math.max(6, 0.35 * pace); // (a renderer that slow is only kept waiting by more frames)
      if (took > 1.5 * room) { count = Math.max(1, count >> 1); } else if (took < 0.4 * room) { count = Math.min(48, count * 2); } else if (took < 0.8 * room) { count = Math.min(48, count + 1); }
      next = now + Math.min(250, 2 * took);
    },
  };
}
