/* QuoteMem memory universe: what the real skin may spend on a frame (real-post.js, real-env.js,
   web-kit.js); plain data and arithmetic, no three.js, so it is tested in Node.

   PIXELS[tier]: the most pixels the scene is drawn with, whatever the window's size: [for a small
     window, for a large one]; between the two, one for each CSS pixel.
   canvasRatio(width, height, dpr) → the canvas's pixels per CSS pixel, on every tier: what the memory
     cards are drawn at.
   sceneScale(width, height, ratio, tier) → the scene's size as a share of the canvas (0 to 1): a
     window small enough is drawn one to one, a large one within the tier's pixels and scaled up by
     the last pass, so a 5K window costs what a laptop's does.
   cascadePlan(state) → {near, far}: which of the sun's two shadow cascades are drawn this frame. The
     near one every second frame (every frame while someone walks), the far one every eighth (every
     fourth while the camera moves), both about twice a second when nothing moves; never both in one
     frame unless a view leaves what they cover.
   createBakePace() → {due(now), done(now, took)}: how many light probes a frame bakes while the place loads.
   createTierChooser() → {sample(dt, tier), reset()}: the automatic tier, from the frame intervals. */

export const PIXELS = Object.freeze({ high: [4.5e6, 4.5e6], medium: [2.3e6, 2.5e6], low: [1.8e6, 1.8e6] });

// the canvas itself: as fine as the screen (twice the CSS pixels at most), but no more than a 4K screen's
// pixels, which the last pass and the browser's own compositing both pay for every frame
const CANVAS = 3840 * 2160;
export function canvasRatio(width, height, dpr) {
  return Math.min(Math.max(1, dpr || 1), 2, Math.max(1, Math.sqrt(CANVAS / (Math.max(1, width) * Math.max(1, height)))));
}
export function sceneScale(width, height, ratio, tier) {
  const css = Math.max(1, width) * Math.max(1, height); const [least, most] = PIXELS[tier] || PIXELS.medium;
  return Math.min(1, Math.sqrt(Math.min(most, Math.max(least, css)) / (css * ratio * ratio)));
}

/* The sun's cascades are fitted to a slightly wider view than the camera's (COVER), so a map drawn a
   few frames ago still covers what is in view. `turn` (radians) and `shift` (a share of the view's
   distance) are how far the camera has moved since that map was drawn. */
export const COVER = Object.freeze({ widen: 1.12, turn: 0.05, shift: 0.05 });
export function cascadePlan({ sinceNear, sinceFar, nearTurn = 0, nearShift = 0, farTurn = 0, farShift = 0, moving = false, walking = false, still = false }) {
  const lost = (turn, shift) => turn > COVER.turn || shift > COVER.shift;
  if (!Number.isFinite(sinceNear) || !Number.isFinite(sinceFar)) { return { near: true, far: true }; }
  const rest = still && !moving; // nothing moves: only what has just finished loading can change a shadow
  const far = lost(farTurn, farShift) || sinceFar >= (rest ? 45 : moving ? 4 : 8);
  const nearLost = lost(nearTurn, nearShift);
  const near = nearLost || (walking ? sinceNear >= 1 : sinceNear >= (rest ? 30 : 2));
  // the two take turns: the far one waits for a frame without the near one, which then waits a frame
  if (near && far && !nearLost && !lost(farTurn, farShift) && !walking) { return sinceNear >= (rest ? 31 : 3) ? { near: true, far: false } : { near: false, far: true }; }
  return { near, far };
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
export function createTierChooser() {
  let frames = []; let sum = 0; let rest = 0.5; let slow = 0; let calm = 0; let wait = TRY_AFTER; let trial = 0; let up = Infinity; // s since it last went up
  const down = (tier) => { trial = 0; if (up < 60) { wait = Math.min(TRY_MAX, wait * 4); } up = Infinity; return change(tier); };
  const change = (tier) => { frames = []; sum = 0; rest = 0.4; slow = 0; calm = 0; return tier; };
  return {
    sample(dt, tier) {
      if (!(dt > 0)) { return null; }
      if (rest > 0) { rest -= Math.min(dt, 0.1); return null; } // the first frames after a change build its targets
      frames.push(dt); sum += dt; up += dt;
      if (sum < WINDOW_S || frames.length < 6) { return null; }
      const sorted = [...frames].sort((a, b) => a - b); const kept = sorted.slice(0, Math.max(1, Math.ceil(sorted.length * 0.9)));
      const mean = kept.reduce((a, b) => a + b, 0) / kept.length; const paced = [1 / 20, 1 / 15].some((p) => Math.abs(mean - p) < 0.0015) && kept[kept.length - 1] - kept[0] < 0.004;
      const spent = sum;
      frames = []; sum = 0;
      if (paced) { slow = 0; calm = 0; return null; }
      const i = TIER_ORDER.indexOf(tier);
      if (mean > (trial > 0 ? TRY_SLOW[tier] || SLOW : SLOW)) {
        calm = 0; slow += 1;
        return (trial > 0 || slow >= 2) && i < 2 ? down(TIER_ORDER[i + 1]) : null;
      }
      slow = 0;
      if (trial > 0) { trial -= 1; }
      calm = mean < FAST ? calm + spent : 0;
      if (calm >= wait && i > 0) { trial = 4; up = 0; return change(TIER_ORDER[i - 1]); }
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
