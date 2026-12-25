/* Universe view: the TIMELINE of one entity, in two modes with a live switch.

   The two views must not look alike: this one spreads the entity's ties out over time and keeps
   the memory lines between them, as a flat 2D plane or a 3D tube with a live switch and a "Best
   view" reset. The Memory web answers "who is connected
   to whom right now"; this view answers "how did this entity's ties unfold over time".

   - 2D (the default: every lane readable at once): ONE FLAT PLANE facing the camera. Every partner's
     lane is a horizontal line, evenly spaced above and below the subject's trace (the busiest
     nearest it), every stub and name visible, names in a column past "now". A narrow lens
     (FOV_FLAT), so nothing off the plane is scaled by depth. Drag pans, wheel or pinch zooms; no
     rotation.
   - 3D: the tube of time: lanes round the time axis on two spiral arms, free 360° orbit
     (drag across the axis turns the tube, along it tilts it, as far as the tunnel of time looking
     straight down the axis), lanes that crowd a nearer one drawn turned away, a slow sway when idle.
   - The switch ("2D / 3D", V) is live: the lanes glide between their places in the plane and in the
     tube while the camera turns and the lens widens or narrows (MODE_MS, eased). The mode is kept in
     the URL hash (mode=2d|3d) and per viewer (state.universeMode). "Best view" (Home, Esc with no
     card open, double-click on empty space) glides to the mode's best view: the whole history and
     every lane in 2D, the 3/4 view of the tube in 3D.

   The scene, along the time axis x (the past to the left, "now" at the planet):
   - time      the subject's trace is a wake (a calm comet: bright head, tapered tail, slow soft
               plume, flowing back into the cool time band); a faint partial arc round the axis at
               every month (never a full ring), labelled below in monospace; "now" a soft violet arc
               and the amber date at the planet. Time is never crisp light: that is memory's.
   - planet    the subject at "now" (the user is a softened star), bare (no ring: its memories are
               on the trace); its label counts its own and shared memories ("Mike · 8 own + 49 shared").
   - ribs      every memory of the subject once, where it was made: an arc of memory light round
               the trace (a glowing corridor); its own memories the bolder ones. Hover reads it, click opens
               its card.
   - lanes     every partner has a LANE parallel to the axis, from its first shared memory to its
               last; its body (a lit world) and name just after the last (laneStand), slid back along
               the lane when it would cover another body (separateBodies; a held one moves on along its
               trail instead, never back over its last memory); while a tie still holds, a faint dashed
               trail runs on from it to "now" (laneTrail). The pixel skin: every lane is straight to its end
               and its character always stands on it, never left of its last memory (standFigures); the
               lanes' own rows keep neighbours apart (layoutFlat, tubeRows).
   - stubs     each shared memory is one short stub on its partner's lane at the moment it was made,
               pointing at the trace: countable along the lane. Hovering a memory draws one thin
               line from its stub to the trace.
   - snippets  the strongest current memories near "now" float a line of what they say.
   - space     a soft violet nebula and sparse, still pinpoint stars; nothing twinkles; nothing
               round but the bodies; no haze, mist or depth of field. The only small bright marks
               are memories (stubs and arcs).

   Smooth: state events only set flags; the frame rebuilds the looks when time, hover, selection,
   picks, language, the mode blend or (in steps) the camera changed; the wake and current move on
   the GPU. */

import {
  THREE, DAY, PLAY_DAYS_PER_SECOND, PALETTE, SPACETIME, createStage, createStarfield, createPlanet, createArcField,
  createLabelLayer, createHud, measureAt, hash01, pickPlanet, pixelBoxes,
  createDeepSky, skyTurn, createTimeCurrent, createWake, createAxisArcs,
  createGlintField, arcLook, memoryLight, labelBoxes,
  entityHues, bodyRadius, strandLookPlus, createStrandField, snippetText, countLabel, ownQuote, strengthFrom, ownFromQuotes, phoneFrame,
} from "./common.js";
import { COMIC, PIXEL } from "./skin.js";
import { cue } from "./sound.js";
import { clearAssistant, onAssistant, panelOffset, panelSpace } from "./assist.js";
import { ISLES } from "./skin.js";
/* The two looks that draw this view as the road walked together, Pixel and Cloud Isles, share one
   layout: the rows of lanes, where each figure stands, the joining and the parting, the names and the
   camera (every ROAD branch below). They differ only in how things are drawn. */
const ROAD = PIXEL || ISLES;
const LOOK = ROAD ? "road" : COMIC ? "comic" : "cosmos"; // (laneStand)

/* The Cloud Isles skin's drawing of the road (isles-universe.js), only when that skin is on; every use
   below behind ISLES. */
const ISU = ISLES ? await import("./isles-universe.js") : null;
const ISLE_FIGURE = 1.15;    // the Cloud Isles' figures are slimmer than the Pixel ones, so drawn this much taller in the same room
const ISLE_U = 11;           // px of one road unit at the best view, 2D and 3D (a lane is 0.9 of one wide)

const LENGTH = 150;          // world units across the whole time range (about 6.25 per month)
const HELIX_R = 1.3;         // the worldline's wobble around the time axis (A: 1.7; the corridor stays clear of the first lanes)
const HELIX_DAYS = 280;
const CURRENT_SIGMA = 5.2;
const CURRENT_FLAT = 1;      // a round tube: it is seen from every side
const MONTH_R = 2.0;         // the month arcs' radius around the axis
const RIB_MIN_R = 1.05;
const RIB_MAX_R = 1.8;
const PAST_RIB_SCALE = 1.25;
const MONTH_SPAN = 0.4;      // their half-angle (radians): a short bent tick on the camera's side, never a ring
const TUNNEL_SPAN = 1.25;    // end-on: the month arcs open into the tunnel's floor ribs (half-angle)
const RIB_FADE_DAYS = 300;
const OWN_LEAN = 0.6;        // 2D: the plane of the subject's own ribs leans this far (rad) toward the camera, which sees it edge-on (a hairline) otherwise
const OWN_LIFT = 0.3;        // 2D: the subject's own ribs are this much brighter, as the lean still leaves them short strokes
const CROWD_R = 1;           // ribs within this of a rib (world units along the trace) share CROWD_LIGHT of brightness
const CROWD_LIGHT = 50;      // (shareCrowd; a store of the demo's density stays far below it)
const WAKE_FADE_DAYS = 300;
const CALM_PX = 3.4;          // the band's and the wake's grains are drawn at least this wide, their light spread: no blinking in motion
const REVEAL_MS = 750;
const MODE_MS = 1500;        // the live switch between 2D and 3D (lanes and camera together, eased)
// 3D: the tube of time
const WINDOW_MONTHS = 15;    // the best 3D view frames about this much of the past up to "now" (≥ 60 px a month)
const WINDOW_MONTHS_PHONE = 6;
const FOV = 26;              // a long lens: the past keeps its width (M5)
const FOV_PHONE = 40;        // phones: a wider lens, closer, so the tube fills the portrait height
const ROLL0 = 0.45;          // the best 3D view: this far round the tube from its front, toward its top
const YAW0 = 0.35;           // and this far toward "now", looking a little back down the tube
const YAW0_PHONE = 1.1;      // phones look further down the tube (perspective fills the height)
const YAW_SLOPE_PHONE = 0.74; // leave room for a turn toward the end without looking edge-on at the sloping rows
const YAW_LIM = Math.PI / 2 - 0.01; // free tilt: straight down the axis from either end
const ARM_A0 = 0.62;         // two spiral arms (above and below the axis, best view): the first lane this far off the camera
const ARM_STEP = 0.2;        // each next lane on an arm turns this much further round the tube
const LANE_R0 = 4.0;         // and sits this much further out (radius grows with angle: a spiral)
const LANE_DR = 0.95;
const ARM_B_DR = 0.48;       // the lower arm runs half a step further out: the arms are never mirror images
const CROWD_PX = 10;         // a lane within this of a nearer one over half its length is drawn turned away
const ROLL_PER_PX = 0.0062;
const YAW_PER_PX = 0.0032;
const IDLE_MS = 15000;       // the slow sway (3D) starts after this long untouched
const IDLE_SPEED = 0.012;    // rad/s at the sway's fastest (about ±9° over IDLE_PERIOD)
const IDLE_PERIOD = 90000;
// 2D: one flat plane facing the camera (its up is camUp(ROLL0), so the switch only tilts and turns a little)
const FOV_FLAT = 12;         // near-orthographic: the lanes lie in the plane, the band and bodies barely scale with depth
const HISTORY_MIN = 6;       // the best 2D view frames the entity's whole history, at least this many months
const NOW_AT = 0.3;          // "now" this far right of the frame's centre (× the window): the names' column past it
const NOW_AT_PHONE = 0.14;
const NOW_ROOM = 320;        // px right of now for the names' columns and the subject's name (a narrower frame moves now left)
const LANE_GAP_MIN = 19.5;   // px between neighbouring lanes: a name's height and its 3 px margin
const LANE_GAP_MIN_PHONE = 18;
const LANE_GAP_MIN_NARROW = 17.5; // a narrow phone (phoneFrame), whose names stand as close as the lines of a list
const LANE_GAP_MAX = 44;     // few partners: no wider than this
const COL_GAP = 16;          // px between the two columns of names (when the lanes are closer than a name's height)
const SKY_GAIN = 1.0;        // the deep sky at the best view: a soft violet nebula
const SKY_CLOUDS = 0.22;     // its thin gas streaks (never round)
const SKY_LENS = 46;         // the sky as the reference lens shows it (the tube's 26° and the plane's 12° see one magnified patch)
const SKY_TURNED = 0.25;     // turned away from the best view (over the top, the tunnel): this share of the sky, never a violet cloud
const A_VIEW = new THREE.Vector3(0.72, 0.2, 0.9).normalize(); // the reference camera (toward it from the planet), its up the world's
const LANE_H0 = 3.3;         // the first lanes this far from the axis (world units): clear of the trace's corridor
const FOCAL_STAR = 0.95;     // the subject's body (calm)
const FOCAL_PLANET = 1.3;
const FOCAL_PX_2D = 9;       // 2D: the subject's body at least this radius in px in the best view (phones too)
const FOCAL_PX_3D = 22;      // the pixel skin, 3D: and at most this, so its island stays clear of the first rows of lanes
const PARTNER_SCALE = 0.72;
const WALK_ON_CSS = 42;      // the pixel skin: a held character another one covers walks on along its trail by at most this many px
const STEP_CSS = 26;        // and one at now a step (a character's width and a gap): neighbouring rows stand in two files there
const STEP_MINI_CSS = 18;   // ... the mini characters' step
const JOIN_CSS = 30;        // the pixel road: a partner's side path joins its lane over this many px (2D)
const PART_CSS = 48;        // and a parted partner's path runs this many px on past its last memory, to its signpost
const STAND_CSS = 6;        // the pixel road: a partner's character stands this many px (2D) past its body's room after its last shared memory
const TRAIL_MARK = 0.3;     // a strand's end fade marking the dashed trail of a tie still held (laneTrail; each look's strand shader)
const HELD_AHEAD = 4.5;     // a held body (its trail on to now) crowded at its place moves at most this far on along its trail, world units (about 20 days), never back over its memories
// the pixel road, 3D: the lanes' places round the road (layoutTube), so that the characters standing on
// them at now keep apart though every lane is straight: each arm a fan of rows at least a character
// apart, its lanes in turn nearer and farther than one another (two files, a character's width apart
// as the best view sees them), drifting back with the rows so no turn of the tube folds them together
const ROW_MAX = 2.05;        // world units between two rows at the most
const ROW_MIN = 0.1;
const ROW_SLOPE = 1;         // Cloud Isles, 3D: 45 degrees leaves as much room to turn up as down before the rows fold
const FIGURE_CSS = 32;       // a full character's height, px (12 x 16 art pixels, two px each)
const FIGURE_MINI = 20;      // a mini character's (10 art pixels)
const FIGURE_ROOM = 23;      // rows closer than this on screen: the mini characters (20 px), never one full one over another
const LANES_FRONT = 10;      // the busiest partners: full-size bodies (3D)
const LANES_FRONT_PHONE = 6; // phones: only the first this many facing lanes keep a body and a name (3D; 2D when names do not fit)
const STUB = 1.05;           // a tie's stub (3D): from its lane this far toward the axis
const TICK_MIN_DX = 0.14;    // stubs of one lane made on the same day still land apart (countable)
const BRIGHT_TICKS = 150;    // the newest this many stubs are full; older ones thin and dim (fill rate)
const STRAND_SLOTS = 4096;  // lanes, stubs and threads; past this many, the strongest at the shown time (focus first)
const RIB_SLOTS = 2048;     // the subject's memories on the trace; past this many, the strongest (focus first)
const WORD_SLOTS = 2048;    // the user's words (amber sparkles); past this many, the newest
const LANE_CAP = 48;        // lanes at once: the partners with the most ties by the shown time, plus picks and the selection
const LABEL_CAP = 40;       // partner names at once, by priority (focus, picks, rank); the rest on hover
const TUBE_NAME_MAX = 16;   // graphemes of a partner's name in the tube, where long names crowd each other (2D: the 40 of the column)
const TUBE_NAME_PHONE = 10; // name alone beyond the end of a crowded sloping row (tap for the full name and count)
const NAME_ALONG = [85, 130]; // the Cloud Isles skin, 3D: a name whose place is taken moves on along its lane, at most this many px past its lane's end and from its place (farther, it reads as nobody's)
const FOCUS_ALONG = 140;     // ... and the subject's along its road, past the figures that crowd round now (this and a figure's height)
const SNIPPETS = 4;
const MAX_TIPS = 24;
const MONTH_MS = 30.44 * DAY;

let cssLoaded = false;
function loadCss() {
  if (cssLoaded) { return; }
  cssLoaded = true;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./universe.css", import.meta.url).href;
  document.head.appendChild(link);
}

// A label's width estimate, per grapheme: Latin and other narrow scripts 7.2 px, CJK 13, an emoji
// (one cluster, however many code points it joins) 17; the bidi isolates round a name take none.
const SEGMENTER = (() => { try { return new Intl.Segmenter(undefined, { granularity: "grapheme" }); } catch (e) { return null; } })();
const PICTO = /\p{Extended_Pictographic}/u;
function textWidthGuess(text, w0 = 0) {
  let w = w0; // summed in order from w0
  for (const part of SEGMENTER ? Array.from(SEGMENTER.segment(text), (s) => s.segment) : Array.from(text)) {
    if (/^[\u2066-\u2069]+$/.test(part)) { continue; }
    w += PICTO.test(part) ? 17 : part.charCodeAt(0) > 0x2e7f ? 13 : 7.2;
  }
  return w;
}

/* How many of `list`, sorted by `at`, are at or before `time`. */
function prefixBy(list, time) {
  let lo = 0;
  let hi = list.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (list[mid].at <= time) { lo = mid + 1; } else { hi = mid; } }
  return lo;
}
const smooth01 = (a, b, x) => { const k = Math.max(0, Math.min(1, (x - a) / (b - a))); return k * k * (3 - 2 * k); };
const pad2 = (n) => String(n).padStart(2, "0");

/* The tube's frame: angles round the time axis x. radial(θ) points from the axis outward
   (θ = 0: +z, toward the default camera's side; θ = π/2: +y); the camera at turn `roll` sits on
   radial(roll), tilted by `yaw` toward +x ("now"), with its screen-up camUp(roll). */
function radial(theta, out) { return out.set(0, Math.sin(theta), Math.cos(theta)); }
function camDir(roll, yaw, out) { return out.set(Math.sin(yaw), Math.cos(yaw) * Math.sin(roll), Math.cos(yaw) * Math.cos(roll)); }
function camUp(roll, out) { return out.set(0, Math.cos(roll), -Math.sin(roll)); }

/* The plane of the subject's own ribs, turned by `lean` (rad) about the 2D view's screen-up
   camUp(ROLL0) so that its face turns toward that view's camera. At 0 it is the tube's
   cross-section, the plane of every rib (axisX +z, axisY +y), which the 2D camera sees edge-on.
   The plane's normal n then meets camDir(ROLL0, yaw) at |n·camDir| = sin(lean + yaw): the switch,
   which takes yaw to 0 while lean grows, never shows the plane edge-on. */
const leanD = new THREE.Vector3();
const leanU = new THREE.Vector3();
export function ownRibAxes(lean, axisX, axisY) {
  radial(ROLL0, leanD).multiplyScalar(Math.cos(lean));
  leanD.x = -Math.sin(lean);
  camUp(ROLL0, leanU);
  axisX.copy(leanD).multiplyScalar(Math.cos(ROLL0)).addScaledVector(leanU, -Math.sin(ROLL0));
  axisY.copy(leanD).multiplyScalar(Math.sin(ROLL0)).addScaledVector(leanU, Math.cos(ROLL0));
}

/* Where a partner's body stands on its lane at the shown time, in every look: just after its last
   shared memory so far (last: that memory's x), never past its lane's end (end), so how far right
   it stands says how recently the two shared a memory. While a memory with it still holds then
   (allPast false), a faint dashed trail runs on from it to "now" (out.trail): still in the user's
   life, no new memory since; none once every tie is past (Pixel and Cloud Isles: its path turns
   off there), nor when it already stands at its lane's end. look: "cosmos", "comic" or
   "road" (Pixel and Cloud Isles); room: its lengths at this scale, room.size (its body's radius)
   and room.px(css, w3) (the road: CSS px in the plane, world units in the tube).
   → out { x, trail } */
export function laneStand(look, last, end, allPast, room, out = { x: 0, trail: false }) {
  let gap = room.size + 0.35;
  let stop = end;
  if (look === "road") { // never left of its last memory; a parted one a little further on (its signpost)
    gap = allPast ? room.px(PART_CSS, 1.1) : room.size + room.px(STAND_CSS, 0.35);
    stop = Math.max(last, end);
  }
  out.x = Math.min(last + gap, stop);
  out.trail = !allPast && out.x < stop - 1e-6;
  return out;
}
// The leftmost a held partner's body (p.trail: its trail on to now) may stand when bodies crowd:
// never back over its last shared memory, so its place still says how recent that memory is.
function holdMin(p) { return Math.min(p.tx0, p.tickX[p.tieN - 1] + p.size); }
/* Where a partner's body stands on its lane (p.tx): where laneStand (p.tx0) and separateBodies
   (p.sepX; negative: on along its trail) put it. A held one (p.trail: its last memory before now)
   never stands over its last memory (holdMin). */
export function standX(p) {
  const x = p.tx0 - p.sepX;
  return p.trail ? Math.max(x, holdMin(p)) : x;
}

// A Pixel character whose picture meets another one walks on along its own straight lane (never
// back over its last memory): the first clear place up to `end`, or the one that covers least.
export function walkOn(start, end, pxPerUnit, overlapAt) {
  let best = start;
  let least = overlapAt(start);
  for (let x = start; least > 0 && x < end;) {
    x = Math.min(end, x + 4 / pxPerUnit);
    const area = overlapAt(x);
    if (area < least) { best = x; least = area; }
  }
  return best;
}

function el(tag, cls, parent) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (parent) { parent.appendChild(node); }
  return node;
}

export function create(container, state) {
  loadCss();
  const { data } = state;
  const { t, tn, formatDate } = state.i18n;
  const stage = createStage(container, {
    quality: state.options.quality, debug: state.options.debug, grain: state.options.grain, fov: FOV,
    reducedMotion: state.reducedMotion, minDistance: 3, maxDistance: 420, exposure: 0.95, bloomStrength: 0.6, isles: ISLES,
    pixelFull: true, // the pixel skin: the full picture on every lane on a desktop, the mini on a phone
  });
  const BLOOM = 0.68; // the wake's head and the band glow brightly enough to read
  stage.bloom.threshold = 0.74;
  const { camera, controls } = stage;
  controls.enableRotate = false; // the view turns the tube itself (around the time axis), below
  stage.lens.uniforms.uVignette.value = 0.55;
  const span = data.range.to - data.range.from;
  const timeX = (ms) => -LENGTH / 2 + ((ms - data.range.from) / span) * LENGTH;
  const hues = entityHues(data);
  const hueOf = (id) => hues.colors[hues.index.get(id)];

  /* Space and time: calm. Sparse, still pinpoint stars; the band with few grains; the wake. -- */
  const sky = createDeepSky(stage);
  // A soft violet nebula at the best view (the reference gain, through the reference lens, turned so each mode's best
  // view sees what the reference camera sees); turned away from it (over the top, down the tube) it fades to
  // SKY_TURNED, so it never fills the frame with a violet cloud (skyFrame). No fog, no round clouds.
  sky.setGain(SKY_GAIN);
  sky.setCloudGain(SKY_CLOUDS);
  sky.setLens(SKY_LENS);
  stage.scene.add(sky.object);
  const stars = createStarfield(stage, {
    twinkle: false,
    layers: [
      { count: 900, radius: 1500, size: 1.0, parallax: 0.0, alpha: 0.34 },
      { count: 260, radius: 800, size: 1.3, parallax: 0.05, alpha: 0.42 },
      { count: 60, radius: 420, size: 1.7, parallax: 0.14, alpha: 0.5 },
    ],
  });
  stage.scene.add(stars.object);
  const current = createTimeCurrent(stage, {
    from: new THREE.Vector3(timeX(data.range.from) - 16, 0, 0),
    to: new THREE.Vector3(timeX(data.range.to) + 16, 0, 0),
    // The band at its full glow, calm, with little flicker in the wake:
    // the haze carries the glow; its grains are few and faint, each drawn at least minPx wide with its
    // light spread over it, so none blinks as it drifts across pixels. Additive, behind the lanes.
    sigma: CURRENT_SIGMA, flatten: CURRENT_FLAT, count: 2000, grainAlpha: 0.5, gain: 0.19, minPx: CALM_PX,
  });
  stage.scene.add(current.object);
  const marks = createAxisArcs(stage, 80);
  stage.scene.add(marks.object);
  // The wake, calm: 3,000 fine grains, each spread over at least minPx (a comet's bright
  // head and tapered tail, a slow soft plume; nothing twinkles)
  const wake = createWake(stage, { count: 3000, minPx: CALM_PX });
  stage.scene.add(wake.object);

  /* Memory light ---------------------------------------------------------------------- */
  // its own memories: one arc each on the trace, in memory light (aurora, white core)
  const ribs = createArcField(stage, RIB_SLOTS, { white: 0.18 });
  const strands = createStrandField(stage, STRAND_SLOTS, { calm: true });
  stage.scene.add(ribs.object);
  stage.overlay.add(strands.object); // after bloom: stubs add up without a glowing cloud
  const words = createGlintField(stage, WORD_SLOTS);
  const wordSpec = { position: null, size: 11, color: null, alpha: 1 }; // one word at a time (words.set copies it)
  stage.scene.add(words.object);
  const tips = createGlintField(stage, MAX_TIPS);
  stage.scene.add(tips.object);
  // the Cloud Isles skin: no deep sky, stars, time band, wake or memory light; the day world, the road and its lanes
  const isleWorld = ISLES ? ISU.createRoadWorld(stage) : null; // (isleQ: how it stands upright)
  const road = ISLES ? ISU.createRoad(stage) : null;
  const shownParted = new Set(); // (#debug=1: partners shown as parted, __qmu_parts.parted)
  if (ISLES) {
    // out of the scene, not only hidden: the deep sky shows itself again at every quality tier, and lay over the day
    [sky, stars, current, marks, wake, ribs, strands, words, tips].forEach((x) => { x.object.visible = false; x.object.removeFromParent(); });
    stage.scene.add(isleWorld.object, road.object);
  }

  /* DOM: labels, hover and selection HUDs, telemetry ---------------------------------- */
  // No ring round the subject (a turning
  // scan reticle would be decorative): only the selection HUD's thin static bracket, while something is selected.
  const labels = createLabelLayer(container);
  const hover = createHud(container);
  const chosen = createHud(container, { variant: "selection" });
  const tele = el("div", "u-telemetry", container);
  tele.setAttribute("aria-hidden", "true");
  tele.setAttribute("data-label-avoid", "");
  const teleT = el("div", "u-tele-t", tele);
  const teleScale = el("div", "u-tele-line u-tele-scale", tele);
  const teleMem = el("div", "u-tele-line u-tele-mem", tele);
  const teleTies = el("div", "u-tele-line u-tele-ties", tele);
  // The controls, bottom right: the mode switch ("2D / 3D", V) and "Best view" (Home).
  const ctrl = el("div", "u-controls", container);
  ctrl.setAttribute("data-label-avoid", "");
  const modeBtn = el("button", "u-mode", ctrl);
  modeBtn.type = "button";
  const mode2 = el("span", "u-mode-opt", modeBtn);
  mode2.textContent = "2D";
  const mode3 = el("span", "u-mode-opt", modeBtn);
  mode3.textContent = "3D";
  const bestBtn = el("button", "u-best", ctrl);
  bestBtn.type = "button";
  {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(NS, "path"); // a frame's four corners round a centre
    path.setAttribute("d", "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5");
    const dot = document.createElementNS(NS, "circle");
    dot.setAttribute("class", "dot");
    dot.setAttribute("cx", "12"); dot.setAttribute("cy", "12"); dot.setAttribute("r", "1.6");
    svg.append(path, dot);
    bestBtn.appendChild(svg);
  }
  const bestText = el("span", "u-best-text", bestBtn);
  function labelControls() {
    bestText.textContent = t("universe.best");
    bestBtn.setAttribute("aria-label", t("universe.best"));
    bestBtn.title = t("universe.best_tip");
    const three = mode === "3d";
    mode2.classList.toggle("is-on", !three);
    mode3.classList.toggle("is-on", three);
    modeBtn.setAttribute("aria-label", t(three ? "universe.mode_to_2d" : "universe.mode_to_3d"));
    modeBtn.title = t(three ? "universe.mode_to_2d" : "universe.mode_to_3d");
  }
  bestBtn.addEventListener("click", () => { lastInput = performance.now(); cam.idleK = 0; resetCamera(); cue("sweep", { best: true }); });
  modeBtn.addEventListener("click", () => { lastInput = performance.now(); cam.idleK = 0; state.setUniverseMode(mode === "3d" ? "2d" : "3d"); });

  const paper = new THREE.Color(PALETTE.paper);
  const amber = new THREE.Color(PALETTE.amber);
  const amberSoft = new THREE.Color(PALETTE.amberSoft);
  const pastC = new THREE.Color(PALETTE.past);
  const hazyC = new THREE.Color(PALETTE.hazy);
  const tipColor = new THREE.Color(PALETTE.paper).lerp(amberSoft, 0.2);
  const monthC = new THREE.Color(SPACETIME.pale).lerp(new THREE.Color(SPACETIME.cool), 0.45);
  const nowC = new THREE.Color(SPACETIME.pale).lerp(new THREE.Color("#b49cff"), 0.55);

  /* The camera and the mode (read by the layout, the lanes and the labels). --------------- */
  // mode: "2d" (one flat plane) or "3d" (the tube); mb blends them: 0 flat … 1 tube (eased by the switch)
  let mode = state.universeMode === "3d" ? "3d" : "2d";
  let mb = mode === "3d" ? 1 : 0;
  const cam = { roll: ROLL0, yaw: YAW0, dist: 60, fov: FOV, k: 1, vRoll: 0, vYaw: 0, idleK: 0, idleAt: 0 };
  // 0 from the side … 1 looking straight down the axis (the tunnel of time; 3D only)
  const endOnAt = (yaw) => smooth01(1.0, 1.42, Math.abs(yaw));
  const endOn = () => endOnAt(cam.yaw);
  const camUpV = new THREE.Vector3();
  const camDirV = new THREE.Vector3();
  const lerp = (a, b, k) => a + (b - a) * k;

  /* Per-entity layout (built on entity change) ------------------------------------------ */
  let E = null;
  let focal = null;
  const partnerPlanets = new Map();
  let tickList = [];
  let labelLang = "";

  function helixPhase(ms) { return E.phase0 + ((ms - data.range.from) / (HELIX_DAYS * DAY)) * 2 * Math.PI; }
  function worldline(ms, out) {
    const ph = helixPhase(ms);
    if (ISLES) { return out.set(timeX(ms), 0, 0); } // the Cloud Isles skin: the subject stands on its road, which is straight
    return out.set(timeX(ms), Math.sin(ph) * HELIX_R, Math.cos(ph) * HELIX_R * 0.8);
  }
  function isPhone() { const { width, height } = stage.size(); return width / height < 0.9; }
  const yaw0 = () => (isPhone() ? (ISLES ? YAW_SLOPE_PHONE : YAW0_PHONE) : YAW0);
  // The upper end of the slope projects to the right. On a phone centre "now" to leave the
  // names room beyond it. Measure the rows and aim the camera from the same point.
  const tubeLead = () => tubeWindowUnits() * (isPhone() ? (ISLES ? 0 : 0.3) : 0.25);
  // 2D: "now" leaves room on its right for the names: NOW_ROOM (the subject's counted name too), both
  // columns' widest names when there are two; on phones the widest name (the subject's is its name alone).
  // At most NOW_AT (phones NOW_AT_PHONE) of the window right of the centre
  const FILE2 = ROAD ? 12 : 0; // the road: the second file of characters at now (STEP_CSS) stands between now and the names
  const roomPx = () => (isPhone() ? 26 + Math.max(lay.colW[0], lay.colW[1]) + 6 : lay.stagger ? 26 + lay.colW[0] + COL_GAP + lay.colW[1] + 8 + FILE2 : NOW_ROOM + FILE2);
  const nowAt = () => {
    const k = (0.5 - roomPx() / Math.max(1, stage.size().width)) * 1.1;
    return isPhone() ? Math.max(-0.2, Math.min(NOW_AT_PHONE, k)) : Math.max(0.12, Math.min(NOW_AT, k));
  };

  const RIB_AXIS_X = new THREE.Vector3(0, 0, 1);
  const RIB_AXIS_Y = new THREE.Vector3(0, CURRENT_FLAT, 0);
  // the subject's own ribs: the same plane, leant toward the 2D camera (buildRibs; none in 3D or the comic)
  const OWN_AXIS_X = RIB_AXIS_X.clone();
  const OWN_AXIS_Y = RIB_AXIS_Y.clone();
  let ownLean = 0;
  function leanOwnRibs(lean) {
    if (lean === ownLean) { return; }
    ownLean = lean;
    if (lean === 0) { // exactly the shared plane, so 3D after a switch matches a 3D load
      OWN_AXIS_X.copy(RIB_AXIS_X);
      OWN_AXIS_Y.copy(RIB_AXIS_Y);
      return;
    }
    ownRibAxes(lean, OWN_AXIS_X, OWN_AXIS_Y);
    OWN_AXIS_Y.multiplyScalar(CURRENT_FLAT);
  }

  /* Each partner's lane has two places, and the mode blend mb glides it between them:
     - in the tube (3D, layoutTube): two spiral arms. Partners alternate between the arm
       above the axis and the arm below it (as the best 3D view sees it), in order of how busy and
       recent their ties are. Along an arm each next lane turns ARM_STEP further round the tube and
       sits LANE_DR further out, from ARM_A0 off the camera's side round over the top (or under the
       bottom) to the back: a spiral cross-section, so no turn collapses the lanes into one band. The
       lower arm runs ARM_B_DR further out (never mirror images). The pixel skin: two fans of rows
       instead (tubeRows), so the characters at now keep apart on straight lanes.
     - in the plane (2D, layoutFlat): the plane through the axis that faces the camera at ROLL0
       (its up is camUp(ROLL0)). Partners alternate above and below the trace in the same order
       (the busiest nearest it), the first LANE_H0 from the axis (clear of the trace's corridor of
       memories), the rest LANE_GAP_MIN … LANE_GAP_MAX px apart in the best 2D view, all between the
       caption and the telemetry with room for the names.
     A lane's place is polar round the axis (radius r, angle theta): in the plane theta is ROLL0 ±
     90°, so the switch swings each lane round the axis to its place on the arm while its radius
     changes. */
  const lay = { gapPx: LANE_GAP_MIN, axisPx: 0, ppu: 1, all: true, top2: 0, stagger: false, colW: [0, 0], T: NaN, free: null }; // free: a narrow phone's free part of the view (phoneFrame), or null
  function frameBand(height, phone) {
    // the lanes stay below the caption and above the telemetry and the controls
    let top = phone ? 30 : 58;
    const cap = document.querySelector(".view-caption");
    const box = container.getBoundingClientRect();
    if (cap && box.height > 0) {
      const r = cap.getBoundingClientRect();
      if (r.height > 0) { top = Math.max(phone ? 24 : 40, r.bottom - box.top + 6); }
    }
    const free = phoneFrame(stage.size().width, height); // a narrow phone: above the look switch too
    const bottom = free ? free.bottom : height - (phone ? 80 : 116);
    return { top: top + 9, bottom: bottom - 9 }; // a name's half height
  }
  // More partners than LANE_CAP: each lane shown stands in its own slot (p.slotK, assignSlots), a
  // slot left by a lane stays empty (null), and a partner left without a lane (capped) goes after
  // the slots. With fewer partners the order is the slots.
  const laneSlots = (order) => (order.length > LANE_CAP ? Math.max(LANE_CAP, E.laneN || 0, E.slotN || 0) : order.length);
  const laneSeq = (order) => {
    if (!E.capping) { return order; }
    const seq = new Array(laneSlots(order)).fill(null);
    for (const p of order) { if (!p.capped) { seq[p.slotK] = p; } }
    for (const p of order) { if (p.capped) { seq.push(p); } }
    return seq;
  };
  /* The pixel skin's tube: straight lanes whose ends hold a character each, so each arm is a fan of
     rows as far apart as the frame allows at the best view (at most ROW_MAX), and its lanes take
     turns nearer and farther than their row's place, which the best view (YAW0) shows as two files a
     character's width apart. The rows drift back as they go out, so seen from above the lanes are
     spread too. → { h0, gap, drift, file, z0, slope, depth } (world units)
     The Cloud Isles skin's figures are taller than its rows are apart, so a head reaches over the next row: there the
     rows are one slope through the road, each as much farther from the viewer as it is higher (ROW_SLOPE). A path
     above a figure's feet then lies behind it, wherever the figure stands along the road. */
  const tubeBand = { key: "", top: 0, bottom: 0 };
  function tubeRows(slots) {
    const { width, height } = stage.size();
    const phone = isPhone();
    const yaw = yaw0();
    const key = `${width}x${height}`;
    if (tubeBand.key !== key) { Object.assign(tubeBand, frameBand(height, phone)); tubeBand.key = key; } // (measuring the page forces a layout)
    const depth = tubeDistance() - tubeLead() * Math.sin(yaw); // from the camera to now (desiredFor)
    const ppu = height / (2 * Math.max(1, depth) * tanHalfOf(tubeFov()));
    const arm = Math.max(1, Math.ceil(slots / 2));
    const h0 = Math.max(1.6, Math.min(3, 46 / ppu));
    const below = (phone ? height - 89 : tubeBand.bottom + 50) - height / 2; // (a desktop's controls are low: room for the lower rows above them; a narrow phone's picture is moved up whole, placeCamera)
    const room = (Math.min(height / 2 - tubeBand.top, below) - 0.8 * FIGURE_CSS) / ppu;
    const gap = Math.max(ROW_MIN, Math.min(ROW_MAX, (room - h0) / Math.max(1, arm - 1)));
    const drift = Math.min(0.8, 8 / arm);
    return { h0, gap, drift, file: Math.max(1, Math.min(3, 15 / (ppu * Math.sin(yaw)))) + drift / 2, z0: 2.6, slope: ISLES ? ROW_SLOPE : 0, depth: Math.max(30, depth), ppu };
  }
  function layoutTube(order, snap = false) {
    let outer = LANE_R0;
    const slots = laneSlots(order);
    const rows = ROAD ? tubeRows(slots) : null;
    // Phones only name the first few lanes facing the camera. Let the upper rows face it
    // through the usual half-radian turn, so their names can still stand where there is room.
    const facingLimit = isPhone() ? Math.PI / 3 : Math.PI / 2;
    E.rowGap = rows ? rows.gap : LANE_DR; // between two rows at now (rowPx)
    E.ppu3 = rows ? rows.ppu : 1; // px of a world unit at now in the best 3D view (isleU, figureU)
    E.focalMax = rows ? FOCAL_PX_3D / rows.ppu : Infinity; // the subject's island clear of the first rows (rebuild)
    laneSeq(order).forEach((p, k) => {
      if (!p) { return; }
      const arm = k % 2;
      const j = (k - arm) / 2;
      const a = ARM_A0 + j * ARM_STEP;
      p.r3T = LANE_R0 + j * LANE_DR + arm * ARM_B_DR;
      p.th3T = ROLL0 + (arm === 0 ? a : -a); // its angle round the axis (world)
      if (rows) { // the road (tubeRows): h up or down from the road, z toward the best view's side
        const out = rows.h0 + j * rows.gap;
        const z = rows.slope ? (arm === 0 ? -1 : 1) * rows.slope * out : rows.z0 - j * rows.drift + ((j + arm) % 2 ? -1 : 1) * rows.file;
        const h = out * (1 - z / rows.depth); // (the lens shows a nearer lane larger: the rows stay even)
        const turn = Math.atan2(h, z);
        p.r3T = Math.hypot(h, z);
        p.th3T = ROLL0 + (arm === 0 ? 1 : -1) * turn;
        p.lean = rows.slope ? (arm === 0 ? 1 : -1) * Math.max(0, turn - facingLimit) : 0;
      }
      // it glides there (the frame) when the lanes shown change
      if (snap || p.capped || !Number.isFinite(p.r3) || stage.reducedMotion) { p.r3 = p.r3T; p.th3 = p.th3T; }
      if (k < slots) { outer = Math.max(outer, p.r3T); }
    });
    E.outerR = outer; // the tube's outer radius (the tunnel's floor ribs pass just outside)
  }
  // a name's width in px: measured once it is shown, estimated before (textWidthGuess)
  function nameWidth(p) {
    const sz = labels.sizeOf("p:" + p.id);
    if (sz && sz.w) { return sz.w; }
    return textWidthGuess(`${data.displayName(p.id)} · ${p.ties.length}`, 14);
  }
  function layoutFlat(order, snap = false, sameBand = false) { // sameBand: the lanes shown changed, not the frame
    if (!order) { return; }
    // the partners tied by the layout's time (lay.T: the last best view or entity change) take the
    // slots nearest the trace in their order; the later ones continue outward, so a partner that
    // appears while time plays has its own line too (lanes never reshuffle in play)
    // (more partners than LANE_CAP: each lane shown in its slot, assignSlots)
    const lo = laneSeq(order);
    const seq = E.capping ? lo : lo.filter((p) => p.ties[0].m.created_at_ms <= lay.T).concat(lo.filter((p) => p.ties[0].m.created_at_ms > lay.T));
    const { width, height } = stage.size();
    const phone = isPhone();
    lay.free = phoneFrame(width, height);
    const band = sameBand && lay.band ? lay.band : frameBand(height, phone); // (measuring the page forces a layout)
    lay.band = band;
    const slots = laneSlots(order);
    const nUp = Math.ceil(slots / 2);
    const half = Math.max(60, (band.bottom - band.top) / 2);
    // lanes closer than a name's height (a short frame, many partners): the names stand in two
    // staggered columns, every other lane of an arm in the second (phones: too narrow). Decided
    // first: "now" leaves room for both columns, which sets the frame
    lay.stagger = !phone && (half - (phone ? 34 : 40)) / Math.max(1, nUp - 1) < LANE_GAP_MIN - 0.5;
    if (!sameBand) {
      lay.colW[0] = 0; lay.colW[1] = 0;
      if (E.capping) {
        // Any partner can take either column as lanes enter. Reserve their room at layout time.
        for (const p of order) { lay.colW[0] = Math.max(lay.colW[0], nameWidth(p)); }
        lay.colW[1] = lay.colW[0];
      } else {
        // (a narrow phone: the rows beside the assistant's button end before it)
        const button = lay.free && lay.free.button;
        const rowY = (k) => band.top + half + 34 + (Math.floor(k / 2) * (half - 34)) / Math.max(1, nUp - 1);
        const beside = (k) => (button && k % 2 && rowY(k) > button.y - 14 && rowY(k) < button.end + 14 ? width - button.x : 0);
        seq.forEach((p, k) => { const j = Math.floor(k / 2) % 2; lay.colW[j] = Math.max(lay.colW[j], nameWidth(p) + beside(k)); });
      }
    }
    const ppu = height / (2 * flatDistance() * Math.tan(THREE.MathUtils.degToRad(FOV_FLAT) / 2)); // px per world unit in the best 2D view
    const h0 = Math.min(half * 0.3, Math.max(phone ? 34 : 40, LANE_H0 * ppu));
    const gap = Math.max(10, Math.min(LANE_GAP_MAX, (half - h0) / Math.max(1, nUp - 1)));
    lay.gapPx = gap;
    lay.ppu = ppu;
    lay.axisPx = height / 2 - (band.top + half); // the axis this far above the frame's centre
    lay.all = gap >= (lay.free ? LANE_GAP_MIN_NARROW : phone ? LANE_GAP_MIN_PHONE : LANE_GAP_MIN) - 0.5;
    lay.top2 = (h0 + (nUp - 1) * gap) / ppu; // the top row (world units): the rows below it are nearer (standIsles)
    seq.forEach((p, k) => {
      if (!p) { return; }
      const arm = k % 2; // 0 above the trace, 1 below it
      const j = (k - arm) / 2;
      p.h2T = ((arm ? -1 : 1) * (h0 + j * gap)) / ppu; // its height in the plane (world units)
      if (snap || p.capped || !Number.isFinite(p.h2) || stage.reducedMotion) { p.h2 = p.h2T; } // else it glides there (the frame)
      p.slotJ = j;
      // bodies sized for the plane (the lit worlds must read there): 5 to 11 px, by mass, inside their slot
      p.size2 = Math.min(0.44 * gap, 11, Math.max(5, p.size3 * ppu * 2.2)) / ppu;
      p.stub2 = (0.5 * gap) / ppu; // a stub reaches half way to the next lane
      if (ISLES) { p.tone = twinTone(p.hue, k > 1 && seq[k - 2] ? seq[k - 2].hue : null); }
    });
  }
  // The Cloud Isles skin: how much deeper (under 1) or lighter a path is drawn than its hue: two rows next to each
  // other whose hues are shades of one family (hues.js) are set further apart, so colour alone tells them apart.
  const twinA = { h: 0, s: 0, l: 0 };
  const twinB = { h: 0, s: 0, l: 0 };
  function twinTone(hue, next) {
    if (!next) { return 1; }
    hue.getHSL(twinA); next.getHSL(twinB);
    const off = Math.abs(twinA.h - twinB.h);
    return Math.min(off, 1 - off) > 0.035 ? 1 : twinA.l > twinB.l ? 1.28 : 0.68;
  }
  // A lane's place for the blend mb: polar between its place in the plane and on its arm.
  function placeLane(p) {
    const r2 = Math.abs(p.h2);
    const th2 = ROLL0 + (p.h2 >= 0 ? 1 : -1) * Math.PI / 2;
    p.r = lerp(r2, p.r3, mb);
    p.theta = lerp(th2, p.th3, mb);
    p.size = lerp(p.size2, p.size3, mb);
  }
  function lanePoint(p, x, out) { return out.set(x, p.r * Math.sin(p.theta), p.r * Math.cos(p.theta)); }

  const figureOf = (id) => (state.figures ? (free) => state.figures.of(id, free) : undefined); // (figures.js)
  // A partner's body (a lit world), made once and kept while it stays a partner.
  function partnerPlanet(p) {
    let planet = partnerPlanets.get(p.id);
    if (!planet) {
      planet = ISLES ? ISU.createWalker(stage, { type: p.type, hue: PALETTE.type[p.type] || PALETTE.type.other, id: p.id, star: p.id === "user", figure: figureOf(p.id) }) : createPlanet(stage, { color: PALETTE.type[p.type] || PALETTE.type.other, star: p.id === "user", seed: p.id, lit: true, figure: figureOf(p.id) }); // the lit worlds
      planet.setRim(p.hue);
      partnerPlanets.set(p.id, planet);
      stage.scene.add(planet.object);
    }
    planet.object.visible = false;
    p.planet = planet;
    return planet;
  }
  /* More partners than LANE_CAP (E.capping): the lanes shown are the partners with the most ties by
     the shown time (p.tieN), ties broken by rank, plus every pick and the selection's partners; every
     other partner is capped (no lane, body or name; still reachable through the entity picker, and its
     shared memories still have their ribs on the trace). True when the set changed. */
  const laneRank = [];
  let laneKey = "";
  const laneForced = (p) => {
    if (state.pickSlot(p.id) >= 0) { return true; }
    const sel = state.selection;
    if (!sel) { return false; }
    if (sel.kind === "entity") { return sel.id === p.id; }
    const info = E.info.get(sel.id);
    return Boolean(info && info.others.includes(p.id));
  };
  function chooseLanes() {
    laneRank.length = 0;
    for (const p of E.partnerOrder) {
      p.capped = true;
      if (p.tieN > 0) { p.force = laneForced(p); laneRank.push(p); }
    }
    laneRank.sort((a, b) => (b.force - a.force) || (b.tieN - a.tieN) || (a.rank - b.rank));
    let n = 0;
    for (const p of laneRank) { if (n < LANE_CAP || p.force) { p.capped = false; n += 1; } }
    E.laneN = n;
    let key = "";
    for (const p of E.partnerOrder) { if (!p.capped) { key += p.rank + ","; } }
    const changed = key !== laneKey;
    laneKey = key;
    return changed;
  }
  /* The lanes' slots over LANE_CAP (p.slotK; -1 capped). The lanes never reshuffle while time moves:
     a lane still shown keeps its slot, one that goes leaves its slot empty, and one newly shown takes
     the free slot nearest the trace (a hole a lane left, else the next outward) and starts there. At
     an entity change and a new layout (Best view, the mode switch, arriving: relayFlat) the lanes
     shown are packed again in their order, the busiest nearest the trace. Between those moments the
     lanes stand in the order they came in: after a play from the first day the busiest are not all
     nearest the trace until Best view, the price of no lane moving in play. True when a slot changed. */
  function assignSlots(repack) {
    const used = [];
    let n = 0;
    let changed = false;
    for (const p of E.partnerOrder) {
      const k = p.capped ? -1 : repack ? n++ : p.slotK;
      if (k !== p.slotK) { p.slotK = k; changed = true; }
      if (k >= 0) { used[k] = true; }
    }
    let free = 0;
    for (const p of E.partnerOrder) {
      if (p.capped || p.slotK >= 0) { continue; }
      while (used[free]) { free += 1; }
      p.slotK = free; used[free] = true; changed = true;
      p.h2 = NaN; p.r3 = NaN; // (the layouts place it at once)
    }
    E.slotN = used.length;
    return changed;
  }

  function buildEntity(id) {
    const entity = data.entity(id);
    const mems = data.memoriesOf(id);
    E = {
      id, entity, mems, hue: hueOf(id), hueCss: hues.css.get(id), phase0: 2 * Math.PI * hash01(id, 7),
      typeColor: new THREE.Color(PALETTE.type[entity.type] || PALETTE.type.other),
      firstMs: mems.length ? mems[0].created_at_ms : data.now,
      singles: [], shared: [], info: new Map(), partners: new Map(), quotes: [], undated: [], own: { memories: mems, anchors: data.anchors },
    };
    for (const m of mems) { E.firstMs = Math.min(E.firstMs, m.created_at_ms); }
    const finalMass = measureAt(data, data.now).mass;
    E.scale = id === "user" ? FOCAL_STAR : FOCAL_PLANET;
    E.refR = bodyRadius(finalMass.get(id) || 0) * E.scale;

    // The wake follows the worldline from the first memory to the end of the range.
    const pts = [];
    const v = new THREE.Vector3();
    const startMs = E.firstMs - 4 * DAY;
    for (let ms = startMs; ms < data.range.to; ms += 4 * DAY) { pts.push(worldline(ms, v).clone()); }
    pts.push(worldline(data.range.to, v).clone());
    E.startMs = startMs;
    wake.setPath(pts);
    wake.setColor(new THREE.Color(SPACETIME.cool).lerp(E.typeColor, 0.12));
    wake.setFade((WAKE_FADE_DAYS * DAY) / Math.max(DAY, data.range.to - startMs));

    for (const m of mems) {
      const anchors = data.anchors(m);
      const info = {
        m, single: anchors.length === 1, others: anchors.filter((a) => a !== id), made: worldline(m.created_at_ms, new THREE.Vector3()),
        ribTheta: helixPhase(m.created_at_ms) + Math.PI * 0.5 + (hash01(m.id, 61) - 0.5) * 1.4,
        ribRadius: lerp(RIB_MIN_R, RIB_MAX_R, hash01(m.id, 62)), color: new THREE.Color(), look: {}, ribLook: {},
        ribOrbit: null, ribIndex: -1, strandN: 0, pos: new THREE.Vector3(), stubEnd: new THREE.Vector3(), recent: -1, slotRank: 0, st: null, parts: null,
        // strength at the shown time, kept per memory (measure): its own quotes' times, oldest first, and the
        // one strength object it fills; its reveal (revealOf) and whether the rib cap admits it (ribAdmit)
        qt: [], stBox: {}, revStart: 0, revGen: -10, admitMark: -1, partTick: null, partSeed: null, madeMs: m.created_at_ms,
        evLo: Infinity, evHi: -Infinity, evStatus: "current", evN: 1, evLast: 0, // its events' span (settle)
        lightGen: -1, lightQ: -1, lightS: "", // what its light (info.color) was mixed for (buildRibs)
      };
      E.info.set(m.id, info);
      if (info.single) { E.singles.push(info); } else { E.shared.push(info); }
      for (const other of info.others) {
        let p = E.partners.get(other);
        if (!p) {
          p = {
            id: other, hue: hueOf(other), hueCss: hues.css.get(other), ties: [], tickX: null, pos: new THREE.Vector3(), x: NaN,
            r: 0, theta: 0, face: 1, visible: false, planet: null, tieN: 0, tieS: 0, labelPos: new THREE.Vector3(),
            labelAlt: new THREE.Vector3(), labelAlong: new THREE.Vector3(), tone: 1, pickCol: null, major: true, handlers: null, score: 0, labelOn: false,
            crowded: false, sepX: 0, shrink: 1, edge: 0, tx0: NaN, walked: NaN, behind: 0, runFrom: 0, runS: 0, trail: false, scr: new Float32Array(18), scrN: 0,
            capped: false, force: false, nameRank: 0, type: "", r3: NaN, th3: NaN, r3T: NaN, th3T: NaN,
            radS: 0, radC: 1, laneY: 0, laneZ: 0, stubCol: null, // (buildLanes)
            em: 1, born: null, rises: false, tieMs: -Infinity, tieLast: null, // its rise from the trace (placePartners)
          };
          E.partners.set(other, p);
        }
        p.ties.push(info);
      }
      for (const q of m.quotes) {
        if (q.said_at_ms === null && ownQuote(q)) { E.undated.push({ at: m.created_at_ms }); } // told by then, with no place in time
        if (q.said_at_ms !== null && ownQuote(q)) { E.quotes.push({ m, at: q.said_at_ms, pos: new THREE.Vector3(), first: q.said_at_ms <= m.created_at_ms + 60000 }); }
        if (q.said_at_ms !== null && ownQuote(q) && typeof q.said_at_ms === "number" && q.said_at_ms === q.said_at_ms) { info.qt.push(q.said_at_ms); }
      }
      info.qt.sort((a, b) => a - b);
    }
    // The memories in the order they were made (the data's order: the memories made by a time are a
    // prefix of it, so a time step measures that prefix only); unsorted data falls back to every memory.
    E.list = Array.from(E.info.values());
    E.sorted = true;
    for (let k = 1; k < E.list.length; k++) { if (E.list[k].m.created_at_ms < E.list[k - 1].m.created_at_ms) { E.sorted = false; break; } }
    E.sharedSorted = true;
    for (let k = 1; k < E.shared.length; k++) { if (E.shared[k].m.created_at_ms < E.shared[k - 1].m.created_at_ms) { E.sharedSorted = false; break; } }
    E.liveN = 0;      // E.list[0 .. liveN) are made by the measured time (all of it when unsorted)
    E.stN = 0;        // E.list[0 .. stN) may hold a strength (cleared past liveN on the next measure)
    E.sharedLive = 0; // E.shared[0 .. sharedLive) holds those made by the measured time (all of it when unsorted)
    E.massNow = 0;
    E.sharedCount = 0; // how many of them are made by then
    E.ribEnd = 0;     // E.list[0 .. ribEnd) were walked by the last buildRibs (their ribIndex)
    E.stranded = []; // the shared memories given stubs by the last buildLanes
    // Every memory: one arc round the trace where it was made (a corridor; no ring at the planet).
    for (const info of E.info.values()) {
      const own = info.single;
      info.ribOrbit = { axisX: own ? OWN_AXIS_X : RIB_AXIS_X, axisY: own ? OWN_AXIS_Y : RIB_AXIS_Y, radius: info.ribRadius, theta0: 0, sweep: 0 };
    }
    E.quotes.sort((a, b) => a.at - b.at);
    E.undated.sort((a, b) => a.at - b.at);
    E.quotes.forEach((q, k) => {
      worldline(q.at, q.pos);
      const a = 2 * Math.PI * hash01(q.m.id + k, 17);
      const r = 0.3 + 0.4 * hash01(q.m.id + k, 18);
      q.pos.y += Math.sin(a) * r;
      q.pos.z += Math.cos(a) * r;
    });

    // Lanes: the partners with the busiest and most recent ties (as of the data's now: the lanes
    // never reshuffle as time moves) nearest the axis on the camera's side.
    for (const p of E.partners.values()) {
      p.score = p.ties.reduce((s, info) => s + 0.45 + 0.55 * Math.exp(-(data.now - info.m.created_at_ms) / DAY / 240), 0);
    }
    const order = Array.from(E.partners.values()).sort((a, b) => b.score - a.score || (a.id < b.id ? -1 : 1));
    order.forEach((p, k) => {
      const e = data.entity(p.id);
      p.rank = k;
      p.major = k < (isPhone() ? LANES_FRONT_PHONE : LANES_FRONT);
      p.size3 = Math.max(0.24, bodyRadius(finalMass.get(p.id) || 0) * (p.id === "user" ? 0.6 : PARTNER_SCALE) * (p.major ? 1 : 0.8));
      p.tickX = new Float32Array(p.ties.length);
      let prev = -Infinity;
      p.ties.forEach((info, j) => {
        const x = Math.max(info.made.x, prev + TICK_MIN_DX);
        p.tickX[j] = x;
        (info.tieAt || (info.tieAt = {}))[p.id] = j;
        prev = x;
      });
      p.handlers = {
        enter: () => setHover({ kind: "entity", id: p.id, partner: true }),
        leave: () => setHover(null),
        click: () => state.clickPlanet(p.id),
      };
      p.type = e.type;
      p.planet = null;
      if (order.length <= LANE_CAP) { partnerPlanet(p); } // more partners: a body is made when its lane is first shown
    });
    E.partnerOrder = order;
    for (const info of E.info.values()) {
      info.parts = info.others.map((o) => E.partners.get(o));
      info.partTick = info.parts.map((p) => p.tickX[info.tieAt[p.id]]); // where its stub stands on each partner's lane
      info.partSeed = info.others.map((o) => hash01(info.m.id + o, 41));
    }
    E.capping = order.length > LANE_CAP;
    lay.T = state.time;
    if (E.capping) { // the lanes of the layout's time
      for (const p of order) { p.tieN = 0; for (const info of p.ties) { if (info.m.created_at_ms <= lay.T) { p.tieN += 1; } } }
      chooseLanes();
      assignSlots(true);
      for (const p of order) { if (!p.capped) { partnerPlanet(p); } } // the bodies of the lanes shown now
    }
    layoutTube(order, true);
    layoutFlat(order, true);
    order.forEach(placeLane);
    partnerPlanets.forEach((planet, pid) => {
      if (!E.partners.has(pid)) { stage.scene.remove(planet.object); planet.dispose(); partnerPlanets.delete(pid); }
    });

    if (focal) { stage.scene.remove(focal.object); focal.dispose(); }
    focal = ISLES ? ISU.createWalker(stage, { type: entity.type, hue: PALETTE.type[entity.type] || PALETTE.type.other, id, star: id === "user", figure: figureOf(id) }) : createPlanet(stage, { color: E.typeColor, star: id === "user", seed: id, lit: true, figure: figureOf(id) }); // a lit world (the user stays a star)
    focal.setRim(E.hue);
    if (PIXEL) { focal.setFront(true); } // the pixel skin: the subject's character over every partner's
    stage.scene.add(focal.object);

    // Months along the axis: arcs and their labels (years, then each month).
    labels.clear();
    snipShown.clear();
    tickList = [];
    const start = new Date(data.range.from);
    for (let y = start.getFullYear(); y <= new Date(data.range.to).getFullYear(); y++) {
      for (let mo = 0; mo < 12; mo++) {
        const at = new Date(y, mo, 1).getTime();
        if (at < data.range.from || at > data.range.to) { continue; }
        const x = timeX(at);
        tickList.push({ at, x, year: mo === 0, quarter: mo % 3 === 0, key: `t:${y}-${mo}`, labelPos: new THREE.Vector3(x, 0, 0), future: null });
      }
    }
    labelLang = "";
    revealGen += 2; revealSwept = true; // no memory is revealed yet
    initialReveal = true;
    placeDirty = true;
    measured = false; // measured over the subject's own memories
    ribKey = "";
  }

  /* State of the scene at the current time -------------------------------------------- */
  const planetPos = new THREE.Vector3();
  let R = 1;
  let measured = false; // every memory's info.st is its strength at measuredAt
  let measuredAt = -Infinity;
  let revealing = false;
  let initialReveal = true;
  // Each memory drawn brightens and grows in over REVEAL_MS from the moment it is first drawn; drawn
  // in one rebuild, it keeps that moment through the next; not drawn in a rebuild, it starts again
  // when drawn later. Kept on the memory (info.revStart, info.revGen: the rebuild it was last drawn in):
  // revealGen counts rebuilds, and revealSwept says the current one has let go of those it did not draw.
  let revealGen = 0;
  let revealSwept = true;
  const ribMem = [];
  const strandOwner = new Array(STRAND_SLOTS);
  const strandPart = new Array(STRAND_SLOTS);
  let tipIdx = [];
  let notYet = false;
  let sub = "";
  let lastHeadX = 0;
  const standRoom = { size: 0, u: 1, px: (css, w3) => roadPx(css, w3) }; // (laneStand, rebuild)
  const laneAt = { x: 0, trail: false };
  const counts = { mem: 0, own: 0, current: 0, past: 0, outdated: 0, ties: 0, words: 0, undated: 0 };
  const tmp = new THREE.Vector3();
  const tmp2 = new THREE.Vector3();
  const focusSet = new Set();
  const pinSet = new Set(); // the focus from the selection and the picks only

  function selectedId() { return state.selection ? state.selection.id : null; }
  function selectedEntity() { return state.selection && state.selection.kind === "entity" ? state.selection.id : null; }
  function revealOf(info, now) {
    const g = info.revGen;
    if (g !== revealGen && (g !== revealGen - 1 || revealSwept)) { // not drawn since the last sweep: from now
      info.revStart = initialReveal || stage.reducedMotion ? -1e12 : now;
    }
    info.revGen = revealGen;
    const rv = Math.min(1, (now - info.revStart) / REVEAL_MS);
    if (rv < 1) { revealing = true; }
    return rv;
  }
  // The strength of one of its memories at the measured time (null when not made by then).
  function strengthOf(id) {
    const info = measured ? E.info.get(id) : null;
    return info ? info.st : null;
  }
  // Every memory's strength at T, in place (info.st). The memories are in the order they were made,
  // so those made by T are a prefix: only it is measured, and the memories that left it are cleared.
  // Its status, quote count and last quote change only at its own events (a status change, a quote):
  // each memory keeps them with the span of time they hold for (settle), so a time step reads them
  // and computes only what moves with time (the recency).
  function measure(T) {
    measured = true;
    measuredAt = T;
    const list = E.list;
    const end = E.sorted ? madeBy(list, T) : list.length;
    let mass = 0; // the subject's mass: Σ strength, in the data's order (as measureAt sums it)
    for (let k = 0; k < end; k++) {
      const info = list[k];
      if (info.madeMs > T) { info.st = null; continue; } // (unsorted data only)
      if (!(T >= info.evLo && T < info.evHi)) { settle(info, T); }
      info.st = strengthFrom(info.evStatus, info.evN, Math.min(info.evLast, T), T, info.stBox);
      mass += info.st.value;
    }
    for (let k = end; k < E.stN; k++) { list[k].st = null; }
    E.stN = end;
    E.liveN = end;
    E.massNow = mass;
    E.sharedLive = E.sharedSorted ? madeBy(E.shared, T) : E.shared.length;
    let n = 0;
    for (let k = 0; k < E.sharedLive; k++) { if (E.shared[k].st) { n += 1; } }
    E.sharedCount = n;
  }
  // A memory's status, quote count (at least 1) and last quote by T (statusAt, quotesAt), and the span
  // [evLo, evHi) round T in which none of its events falls, so they hold for every time in it.
  function settle(info, T) {
    const m = info.m;
    let lo = m.created_at_ms;
    let hi = Infinity;
    let status = "current";
    for (const h of m.status_history) {
      if (h.from_ms <= T) { status = h.status; lo = Math.max(lo, h.from_ms); } else { hi = Math.min(hi, h.from_ms); }
    }
    const qt = info.qt;
    let n = 0;
    let last = m.created_at_ms;
    for (let j = 0; j < qt.length; j++) {
      if (qt[j] <= T) { n += 1; last = Math.max(last, qt[j]); lo = Math.max(lo, qt[j]); } else { hi = Math.min(hi, qt[j]); break; } // (oldest first)
    }
    info.evStatus = status;
    info.evN = Math.max(1, n);
    info.evLast = last;
    info.evLo = lo;
    info.evHi = hi;
  }
  // how many of a list in the order made were made by T
  function madeBy(list, T) {
    let lo = 0;
    let hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (list[mid].m.created_at_ms <= T) { lo = mid + 1; } else { hi = mid; }
    }
    return lo;
  }
  // vivid() of a base colour, kept while that colour holds its value (every lane and stub asks for
  // the same few colours, thousands of times a frame on a large store)
  const vividMemo = new WeakMap();
  function endColor(base, st, out) {
    let v = vividMemo.get(base);
    if (!v || v.r !== base.r || v.g !== base.g || v.b !== base.b) {
      v = { r: base.r, g: base.g, b: base.b, color: vivid(base.clone()) };
      vividMemo.set(base, v);
    }
    out.copy(v.color);
    if (st.status === "past") { out.lerp(pastC, 0.5); } else if (st.status === "possibly_outdated") { out.lerp(hazyC, 0.3); }
    return out;
  }
  const hsl = { h: 0, s: 0, l: 0 };
  function vivid(c) { c.getHSL(hsl); return c.setHSL(hsl.h, Math.min(1, hsl.s * 1.08), hsl.l * 0.94); }
  // The focus: the hovered or selected partner, a hovered or selected shared memory's partners,
  // and the picks. With a focus, its lanes and stubs show in full and the rest dim.
  function computeFocus() {
    focusSet.clear();
    const add = (kind, id) => {
      if (!id) { return; }
      if (kind === "entity" && E.partners.has(id)) { focusSet.add(id); return; }
      const info = kind === "memory" ? E.info.get(id) : null;
      if (info && !info.single) { info.others.forEach((o) => focusSet.add(o)); }
    };
    if (state.selection) { add(state.selection.kind, state.selection.id); }
    for (const p of state.picks) { if (E.partners.has(p.id)) { focusSet.add(p.id); } }
    pinSet.clear();
    focusSet.forEach((id) => pinSet.add(id)); // the focus without the hover: its strands win the pointer (a hover never holds on to it)
    if (hoverHit) { add(hoverHit.kind, hoverHit.id); }
    for (const p of E.partnerOrder) {
      const c = state.pickColor(p.id);
      if (c !== p.pickCss) { p.pickCss = c; p.pickCol = c ? new THREE.Color(c) : null; }
    }
    const c = state.pickColor(E.id);
    if (c !== E.pickCss) { E.pickCss = c; E.pickCol = c ? new THREE.Color(c) : null; }
  }

  const arcOpt = { center: null, orbit: null, look: null, color: null, highlight: 0, id: null };
  const curve = { p0: new THREE.Vector3(), p1: new THREE.Vector3(), p2: new THREE.Vector3() };
  const colA = new THREE.Color();
  const colB = new THREE.Color();
  const strandOpt = { p0: curve.p0, p1: curve.p1, p2: curve.p2, colA, colB, width: 0, brightness: 0, haze: 0, highlight: 0, seed: 0, birth: -1e6, fadeA: 1, fadeB: 1, pick: 0 };
  const stubSeq = [];
  const laneLook = { width: 0, brightness: 0, haze: 0 };
  const threadLook = { width: 0, brightness: 0, haze: 0 };
  const tmpCol = new THREE.Color();
  const LANE_ST = { status: "current" };
  const radialV = new THREE.Vector3();
  let strandCount = 0;
  // A stub's two end colours (colA, colB): its partner's and the subject's, by its status. Within one
  // buildLanes they are the same for every stub of a partner and status, so each is mixed once
  // (stubColGen: the buildLanes they were mixed in).
  let stubColGen = 0;
  function stubColors(p, st, subjectBase) {
    const si = st.status === "past" ? 1 : st.status === "possibly_outdated" ? 2 : 0;
    let cc = p.stubCol;
    if (!cc) {
      cc = { gen: [-1, -1, -1], a: [new THREE.Color(), new THREE.Color(), new THREE.Color()], b: [new THREE.Color(), new THREE.Color(), new THREE.Color()] };
      p.stubCol = cc;
    }
    if (cc.gen[si] !== stubColGen) {
      endColor(p.pickCol || p.hue, st, cc.a[si]);
      cc.b[si].copy(cc.a[si]).lerp(endColor(subjectBase, st, tmpCol), 0.4);
      cc.gen[si] = stubColGen;
    }
    colA.copy(cc.a[si]);
    colB.copy(cc.b[si]);
  }

  // the last argument: what picking it picks (a memory, or {lane: p}); strandOpt.part: the partner whose lane or stub it is
  function pushStrand(look, hl, seed, fadeA, fadeB, owner) {
    if (strandCount >= STRAND_SLOTS) { return -1; }
    strandOpt.width = look.width;
    strandOpt.brightness = look.brightness;
    strandOpt.haze = look.haze || 0;
    strandOpt.highlight = hl;
    strandOpt.seed = seed;
    strandOpt.fadeA = fadeA;
    strandOpt.fadeB = fadeB;
    strands.set(strandCount, strandOpt);
    strandOwner[strandCount] = owner;
    strandPart[strandCount] = strandOpt.part;
    return strandCount++;
  }

  // How much a lane faces the camera at its current turn: in the tube 1 on the camera's side, 0 behind;
  // in the plane every lane faces it.
  const facing = (p) => Math.cos(p.theta - cam.roll - (p.lean || 0) * mb);
  function faceOf(p) {
    const c = facing(p);
    return lerp(1, ROAD ? smooth01(-0.8, 0, c) : smooth01(-0.3, 0.5, c), mb); // (the road's lanes stand apart in rows, tubeRows: only those well behind the road are turned away)
  }

  /* Re-measure strengths and rebuild every field's looks for time T. */
  function rebuild(T) {
    const id = E.id;
    const now = performance.now();
    if (!measured || measuredAt !== T) { measure(T); } // its memories only (nothing else is drawn); each keeps its strength at hand
    computeFocus();
    R = bodyRadius(E.massNow || 0) * E.scale;
    // 2D: at least FOCAL_PX_2D px, as the partners' bodies have their 5-11 px: on a phone the plane's
    // long window left the sun a 2 px dot lost in its wake's glow
    if (Number.isFinite(lay.ppu) && lay.ppu > 0) { R = lerp(Math.max(R, FOCAL_PX_2D / lay.ppu), R, mb); }
    if (ROAD) { R = lerp(R, Math.min(R, E.focalMax), mb); }
    focal.setRadius(Math.max(0.2, R));
    avoidPlanet[0].radius = R * 1.5;
    worldline(Math.max(T, E.firstMs), planetPos);
    lastHeadX = timeX(T);
    revealing = false;
    revealGen += 1; revealSwept = false;

    buildRibs(T, now);

    counts.mem = 0; counts.current = 0; counts.past = 0; counts.outdated = 0; counts.own = 0;
    for (let k = 0; k < E.liveN; k++) {
      const info = E.list[k];
      const st = info.st;
      if (!st) { continue; }
      counts.mem += 1;
      if (info.single) { counts.own += 1; }
      if (st.status === "current") { counts.current += 1; } else if (st.status === "past") { counts.past += 1; } else { counts.outdated += 1; }
    }
    // Partners: visible once a shared memory with them exists; the body just after its last tie so
    // far (laneStand), gliding forward as ties are made, slid back along its lane when it would
    // cover another body on screen (separateBodies).
    counts.ties = 0;
    const laneEnd = lastHeadX - 0.4;
    for (const p of E.partnerOrder) {
      p.tieN = 0; p.tieS = 0; p.tieMs = -Infinity; p.tieLast = null; p.allPast = true;
      for (const info of p.ties) {
        const st = info.st;
        if (!st) { if (E.sorted) { break; } continue; } // (in the order made: the rest are later)
        p.tieN += 1; p.tieS += st.value;
        if (st.status !== "past") { p.allPast = false; } // (the pixel road: a tie whose memories are all past has parted)
        if (info.m.created_at_ms > p.tieMs) { p.tieMs = info.m.created_at_ms; p.tieLast = info; } // its newest tie
      }
    }
    // A play step: time moved forward while playing, by no more than Play moves it in the time since
    // the last choice (at most its longest frame, 0.1 s) and a few frames more (PLAY_SLACK_S). A
    // partner shown in it that a memory made in the step ties rises from that memory (placePartners);
    // any other showing places it at once (a scrub, a jump on the time bar, a selection or a pick
    // bringing its lane back, the lane cap letting it in again with no new tie).
    const stepFrom = shownT;
    const since = (now - shownAt) / 1000;
    shownT = T; shownAt = now;
    const playStep = state.playing && T > stepFrom && T - stepFrom <= (Math.min(0.1, since) + PLAY_SLACK_S) * PLAY_DAYS_PER_SECOND * DAY;
    if (E.capping && chooseLanes()) { // other lanes now: each lane still shown keeps its slot, a new one takes a free slot
      assignSlots(false);
      layoutTube(E.partnerOrder);
      layoutFlat(E.partnerOrder, false, true);
      E.partnerOrder.forEach(placeLane);
      sepT = NaN;
      placeDirty = true;
    }
    for (const p of E.partnerOrder) {
      p.visible = p.tieN > 0 && !p.capped;
      if (p.visible && !p.planet) { partnerPlanet(p); }
      if (p.planet) { p.planet.object.visible = p.visible; }
      if (p.tieN > 0) { counts.ties += 1; } // every partner tied by now (a capped one too)
      // a body not shown forgets where it was drawn: shown again (time went back and plays on, a
      // capped lane comes back), it starts at its place, as on its first showing, never gliding
      // in from a later end of its lane
      if (!p.visible) { p.x = NaN; p.rad = NaN; p.rises = false; continue; }
      if (!Number.isFinite(p.x)) { p.rises = playStep && p.tieMs > stepFrom; } // shown now: tied in this play step?
      if (ROAD) { // the road walked together: one whose memories are all past ends just after its last
        const parted = p.allPast || shownParted.has(p.id);
        if (parted && p.parted === false && playStep && p.planet) { p.planet.wave(); } // it waves as they part
        p.parted = parted;
      }
      // every look: it stands just after its last shared memory; a tie still held runs on to now dashed
      standRoom.size = p.size;
      laneStand(LOOK, p.tickX[p.tieN - 1], laneEnd, ROAD ? p.parted : p.allPast, standRoom, laneAt);
      p.tx0 = laneAt.x; p.trail = laneAt.trail;
    }
    if (partnerPlanets.size > 2 * LANE_CAP) { // bodies of lanes no longer shown go, so a long scrub keeps a bounded number
      for (const p of E.partnerOrder) {
        if (partnerPlanets.size <= LANE_CAP + 16) { break; }
        if (p.visible || !p.planet) { continue; }
        stage.scene.remove(p.planet.object); p.planet.dispose(); partnerPlanets.delete(p.id); p.planet = null;
      }
    }
    if (T !== sepT) { separateBodies(); sepT = T; }
    placePartners();
    snapPartners = false;
    buildLanes(T, now);

    // The user's own words: an amber sparkle each time they said a memory AGAIN (the first
    // saying is the memory itself); all of a selected memory's.
    const sel = selectedId();
    let w = 0;
    counts.words = prefixBy(E.quotes, T); // the words said by T (they are in the order said)
    counts.undated = prefixBy(E.undated, T);
    const word = (q) => {
      const mine = sel === q.m.id;
      if (q.first && !mine) { return; }
      const age = (T - q.at) / DAY;
      wordSpec.position = q.pos; wordSpec.size = mine ? 22 : 11; wordSpec.color = mine ? amberSoft : amber;
      wordSpec.alpha = mine ? 1.3 : 0.5 * (0.35 + 0.65 * Math.exp(-age / 240));
      words.set(w, wordSpec);
      w += 1;
    };
    if (counts.words <= WORD_SLOTS) {
      for (const q of E.quotes) { if (q.at > T) { break; } word(q); }
    } else { // more words than slots: the selected memory's, then the newest
      if (sel !== null) { for (let k = 0; k < counts.words; k++) { if (E.quotes[k].m.id === sel) { word(E.quotes[k]); } } }
      for (let k = counts.words - 1; k >= 0 && w < WORD_SLOTS; k--) { if (E.quotes[k].m.id !== sel) { word(E.quotes[k]); } }
    }
    words.setCount(w);
    words.commit();

    setMarks(T);

    revealSwept = true; // memories not drawn in this rebuild reveal again when next drawn
    initialReveal = false;
    notYet = T < E.firstMs;
    sub = notYet ? t("universe.not_yet") : formatDate(T, "day");
    placeHead(T);
    updateLabels(T);
    teleDirty = true;
    showSelection();
  }

  // Its memories on the trace, each once, where it was made: an arc of memory light round the
  // trace (aurora, white core, flowing light), a glowing corridor.
  // Its own memories (about it alone) are the bolder arcs; a
  // shared memory has a plain rib (its stub on the partner's lane points at it). Strength sets
  // brightness, width and length; past ones dimmer and thinner, possibly outdated ones soft
  // (arcLook). The planet stays bare.
  // More of its memories made by now than RIB_SLOTS: the ones drawn are the selected and hovered
  // memory, then those shared with a partner in focus, then the strongest at the shown time (never
  // the oldest first). Null when every one fits.
  // Puts the k items with the highest slotRank first (in no particular order): a quickselect,
  // linear on average, where a full sort of thousands per frame would show while scrubbing.
  function topK(list, k) {
    let lo = 0;
    let hi = list.length - 1;
    while (lo < hi) {
      const pivot = list[(lo + hi) >> 1].slotRank;
      let i = lo;
      let j = hi;
      while (i <= j) {
        while (list[i].slotRank > pivot) { i += 1; }
        while (list[j].slotRank < pivot) { j -= 1; }
        if (i <= j) { const swap = list[i]; list[i] = list[j]; list[j] = swap; i += 1; j -= 1; }
      }
      if (k - 1 <= j) { hi = j; } else if (k - 1 >= i) { lo = i; } else { break; }
    }
  }
  const ribPool = [];
  let ribKey = "";
  let admitGen = 0; // the memories the rib cap admits carry admitMark === admitGen while admitOn
  let admitOn = false;
  function ribAdmit(sel, hov) {
    // the same time, selection, hover and focus: the same ribs (a pan or a hover elsewhere rebuilds
    // the looks, not the choice)
    let key = `${E.id}|${measuredAt}|${sel}|${hov}`;
    for (const id of focusSet) { key += "|" + id; }
    if (key === ribKey) { return admitOn; }
    ribKey = key;
    admitOn = false;
    admitGen += 1;
    ribPool.length = 0;
    for (let k = 0; k < E.liveN; k++) { const info = E.list[k]; if (info.st) { ribPool.push(info); } }
    if (ribPool.length <= RIB_SLOTS) { return false; }
    const focusing = focusSet.size > 0;
    for (const info of ribPool) {
      let lit = false;
      if (focusing) { for (const o of info.others) { if (focusSet.has(o)) { lit = true; break; } } }
      info.slotRank = (info.m.id === sel || info.m.id === hov ? 4 : 0) + (lit ? 2 : 0) + info.st.value;
    }
    topK(ribPool, RIB_SLOTS);
    for (let k = 0; k < RIB_SLOTS; k++) { ribPool[k].admitMark = admitGen; }
    admitOn = true;
    return true;
  }
  // Crowding: a rib's light adds to its neighbours'. Along the trace, the ribs within CROWD_R of a
  // rib share CROWD_LIGHT of brightness: past it, each is dimmed by CROWD_LIGHT / their sum, so a
  // large store's newest stretch keeps its arcs instead of washing out to a white band (a store of
  // the demo's density never reaches it).
  let crowdMost = 0;
  function shareCrowd(ownLift) {
    let a = 0;
    let b = 0;
    let sum = 0;
    let own = 0;
    crowdMost = 0;
    for (const info of ribMem) {
      const x = info.made.x;
      while (b < ribMem.length && ribMem[b].made.x <= x + CROWD_R) {
        const rib = ribMem[b++];
        sum += rib.ribLook.brightness;
        if (rib.single) { own += rib.ribLook.brightness; }
      }
      while (ribMem[a].made.x < x - CROWD_R) {
        const rib = ribMem[a++];
        sum -= rib.ribLook.brightness;
        if (rib.single) { own -= rib.ribLook.brightness; }
      }
      info.crowd = 1;
      if (sum > CROWD_LIGHT) {
        // Extra own light uses the spare budget. Keep the shared ribs at their unlifted level.
        const shared = sum - own;
        const baseScale = Math.min(1, CROWD_LIGHT / (shared + own / ownLift));
        info.crowd = info.single && ownLift > 1 && own > 0
          ? Math.min(1, (CROWD_LIGHT - shared * baseScale) / own)
          : baseScale;
      }
      crowdMost = Math.max(crowdMost, sum);
    }
    for (const info of ribMem) { if (info.crowd !== 1) { info.ribLook.brightness *= info.crowd; } }
  }
  const ribLookTmp = {};
  // A memory's light (memoryLight, then a picked subject's colour) is kept while its quote count, its
  // status and these colours hold: lightGen moves on when the subject's colour or pick changes.
  let lightGen = 0;
  const lightKey = { base: null, r: NaN, g: NaN, b: NaN, pick: null, pr: NaN, pg: NaN, pb: NaN };
  function lightFor(base, pick) {
    const k = lightKey;
    if (k.base === base && k.r === base.r && k.g === base.g && k.b === base.b && k.pick === pick &&
      (!pick || (k.pr === pick.r && k.pg === pick.g && k.pb === pick.b))) { return; }
    k.base = base; k.r = base.r; k.g = base.g; k.b = base.b;
    k.pick = pick; k.pr = pick ? pick.r : NaN; k.pg = pick ? pick.g : NaN; k.pb = pick ? pick.b : NaN;
    lightGen += 1;
  }
  function buildRibs(T, now) {
    // eased with the mode blend; the comic draws its own memories as a notch on the unleant arc
    leanOwnRibs(COMIC ? 0 : OWN_LEAN * (1 - mb));
    const ownLift = COMIC ? 1 : 1 + OWN_LIFT * (1 - mb); // their light, eased the same way; before shareCrowd
    const sel = selectedId();
    const hov = hoverHit ? hoverHit.id : null;
    const focusing = focusSet.size > 0;
    ribMem.length = 0;
    tipIdx = [];
    const base = E.pickCol || E.typeColor;
    lightFor(base, E.pickCol);
    const admit = ribAdmit(sel, hov);
    // the memories made by now, and those that were last time (their ribs go)
    const end = Math.max(E.liveN, E.ribEnd);
    E.ribEnd = E.liveN;
    for (let k = 0; k < end; k++) {
      const info = E.list[k];
      info.ribIndex = -1;
      const st = info.st;
      if (!st || (admit && info.admitMark !== admitGen)) { continue; }
      const rv = revealOf(info, now);
      const grow = 1 - Math.pow(1 - rv, 3);
      const flash = 1 + 1.3 * (1 - rv);
      const look = arcLook(st, ribLookTmp);
      const hl = sel === info.m.id ? 2 : hov === info.m.id ? 1 : 0;
      if (info.lightGen !== lightGen || info.lightQ !== st.quotes || info.lightS !== st.status) { // its light changes with these only
        memoryLight(base, st, info.color);
        if (E.pickCol) { info.color.lerp(E.pickCol, 0.7); } // a picked subject's memories take its colour
        info.lightGen = lightGen; info.lightQ = st.quotes; info.lightS = st.status;
      }
      const ageDays = (T - info.m.created_at_ms) / DAY;
      const bl = info.ribLook;
      // the comic marks the subject's own memories (1 + strength, 2 more while another partner is
      // focused: the notch then prints at half strength); the cosmos ignores it
      bl.own = info.single ? 1 + st.value + (focusing && !hl ? 2 : 0) : 0;
      if (info.single) {
        bl.width = Math.max(0.08, look.width * 1.35); bl.haze = look.haze; bl.drift = 1;
        bl.sweep = (0.6 + 1.1 * Math.sqrt(st.value)) * grow;
        bl.brightness = (hl ? 1.9 : 1.5) * look.brightness * (0.55 + 0.45 * Math.exp(-ageDays / RIB_FADE_DAYS)) * flash * (focusing && !hl ? 0.55 : 1) * ownLift;
      } else {
        // a plain rib: width, length and brightness of a shared memory's arc
        let lit = false;
        if (focusing) { for (const o of info.others) { if (focusSet.has(o)) { lit = true; } } }
        bl.width = Math.max(0.05, look.width * 0.8); bl.haze = look.haze; bl.drift = 1;
        bl.sweep = (0.32 + 0.5 * Math.sqrt(st.value)) * grow;
        bl.brightness = (hl ? 1.2 : 0.75) * look.brightness * (0.35 + 0.65 * Math.exp(-ageDays / RIB_FADE_DAYS)) * flash * (focusing && !hl && !lit ? 0.4 : 1);
      }
      const ro = info.ribOrbit;
      ro.radius = info.ribRadius * (st.status === "past" ? PAST_RIB_SCALE : 1);
      ro.theta0 = info.ribTheta - bl.sweep / 2;
      ro.sweep = bl.sweep;
      info.ribHl = hl;
      info.ribIndex = ribMem.length;
      ribMem.push(info);
      if (rv < 1 && tipIdx.length < MAX_TIPS) { tipIdx.push(info.ribIndex); }
    }
    if (ISLES) { // the Cloud Isles skin draws no ribs or tips: its own memories are planks on the road (buildMarks)
      tipIdx.length = 0;
      for (const info of ribMem) { if (info.single) { info.pos.copy(info.made); } }
      return;
    }
    shareCrowd(ownLift);
    for (const info of ribMem) {
      arcOpt.center = info.made; arcOpt.orbit = info.ribOrbit; arcOpt.look = info.ribLook; arcOpt.color = info.color; arcOpt.highlight = info.ribHl; arcOpt.id = info.m.id;
      ribs.set(info.ribIndex, arcOpt);
    }
    ribs.setCount(ribMem.length);
    ribs.commit();
    // a shared memory's point is its stub (buildLanes); its own memories' is their arc
    for (const info of ribMem) { if (info.single) { ribs.pointOn(info.ribIndex, 0.5, info.pos); } }
  }

  // A short bent tick round the axis at every month, on the side facing the camera (stronger at
  // quarters and years, fainter ahead of now), and "now" a soft violet one. Never a ring, no
  // hoops. Looking down the axis they open out round the lanes into the tunnel's floor ribs,
  // fading with depth.
  let marksE = 0;
  function setMarks(T) {
    const e = endOn();
    marksE = e;
    const e2 = e * e; // they open late, only when the view is nearly down the axis
    const rOut = MONTH_R + (E.outerR + 1.4 - MONTH_R) * e2;
    const span = MONTH_SPAN + (TUNNEL_SPAN - MONTH_SPAN) * e2;
    let nm = 0;
    for (const tick of tickList) {
      const ahead = (tick.at > T ? 0.45 : 1) * (1 - 0.65 * e);
      marks.set(nm++, { x: tick.x, radius: rOut * (tick.year ? 1.05 : 1), span, strength: (tick.year ? 0.42 : tick.quarter ? 0.28 : 0.18) * ahead, color: monthC });
    }
    marks.set(nm++, { x: lastHeadX, radius: rOut * 1.1, span: span * 1.25, strength: 0.55 * (1 - 0.6 * e), color: nowC });
    marks.setCount(nm);
    marks.commit();
    marks.setTunnel(e, cam.dist * cam.k * 0.85);
  }

  /* Bodies apart on screen (M3). Busiest first, each partner's body is tried at its lane's newest
     end, then slid back along its own lane (up to about 20 days: it still marks the newest end)
     (a held one, its trail on to now: first on along its trail, short of now, then back no further
     than its last memory, holdMin, so its place still says how recent that memory is) until its
     disc clears the subject's disc and label and every body placed before it by 6 px; if nothing
     clears, it shrinks toward a dot. Bodies near the frame's edges or under the telemetry shrink
     and fade too (m11). On phones only the labelled front partners keep a body; the rest are dim
     2 px dots (M6). Run when time moves and when the camera comes to rest. */
  const SEP_STEPS = 9;
  const SEP_DX = 0.5;          // world units per step (about 2.4 days); 8 steps ≈ 20 days
  const sepBoxes = [];
  const sepScr = {};
  const teleRect = { x: 0, y: 0, w: 0, h: 0 };
  let sepT = NaN;
  function separateBodies() {
    if (!E) { return; }
    camera.updateMatrixWorld();
    const { width, height } = stage.size();
    const phone = isPhone();
    let n = 0;
    const box = (x, y, r, w, h) => { if (!sepBoxes[n]) { sepBoxes[n] = { x: 0, y: 0, r: 0, w: 0, h: 0 }; } const b = sepBoxes[n++]; b.x = x; b.y = y; b.r = r; b.w = w; b.h = h; };
    stage.project(planetPos, sepScr);
    if (sepScr.visible) {
      box(sepScr.x, sepScr.y, Math.max(14, R * stage.pxPerUnit(planetPos) * 1.4), 0, 0);
      // the subject's name where it is meant to go (bodies make way for it, not the reverse)
      stage.project(focusLabelPos, sepScr);
      const sz = labels.sizeOf("now");
      const w = sz && sz.w ? sz.w : 230;
      const h = sz && sz.h ? sz.h : 36;
      if (sepScr.visible) {
        if (nowLabel.anchor === "right") { box(sepScr.x + 10, sepScr.y - h / 2, 0, w, h); }
        else if (nowLabel.anchor === "left") { box(sepScr.x - 10 - w, sepScr.y - h / 2, 0, w, h); }
        else if (nowLabel.anchor === "above") { box(sepScr.x - w / 2, sepScr.y - h, 0, w, h); }
        else { box(sepScr.x - w / 2, sepScr.y, 0, w, h); }
      }
    }
    const tr = tele.getBoundingClientRect();
    const cr = container.getBoundingClientRect();
    teleRect.x = tr.left - cr.left; teleRect.y = tr.top - cr.top; teleRect.w = tr.width; teleRect.h = tr.height;
    const hits = (x, y, r) => {
      for (let b = 0; b < n; b++) {
        const o = sepBoxes[b];
        if (o.w) { // a label box
          const cx = Math.max(o.x, Math.min(x, o.x + o.w));
          const cy = Math.max(o.y, Math.min(y, o.y + o.h));
          if ((cx - x) * (cx - x) + (cy - y) * (cy - y) < (r + 4) * (r + 4)) { return true; }
        } else if (Math.hypot(o.x - x, o.y - y) < o.r + r + 6) { return true; }
      }
      return false;
    };
    if (ROAD) { if (height > 100 && lay.ppu > 0) { standFigures(n, width, height, phone); } return; }
    for (const p of E.partnerOrder) {
      if (!p.visible || !Number.isFinite(p.tx0)) { continue; }
      let sep = 0;
      let ok = false;
      let r = 0;
      // a held body (its trail on to now) first moves on along its trail, short of now, then back,
      // never over its last memory: where it stands says how recent that memory is
      const ahead = p.trail ? Math.max(0, Math.min(Math.floor(HELD_AHEAD / SEP_DX), Math.floor((lastHeadX - 0.4 - p.tx0) / SEP_DX))) : 0;
      const backTo = p.trail ? holdMin(p) : p.tickX[0];
      for (let s = 0; s < SEP_STEPS + ahead; s++) {
        const x = Math.max(backTo, p.tx0 + (s <= ahead ? s : ahead - s) * SEP_DX);
        lanePoint(p, x, tmp);
        stage.project(tmp, sepScr);
        r = Math.max(2, p.size * stage.pxPerUnit(tmp));
        if (!sepScr.visible || !hits(sepScr.x, sepScr.y, r)) { sep = p.tx0 - x; ok = true; break; }
      }
      p.sepX = ok ? sep : 0;
      p.shrink = ok ? 1 : 0.2; // nowhere clear: toward a dot
      if (phone && !p.phoneOn) { p.shrink = Math.min(p.shrink, 1 / Math.max(1, r)); } // a 2 px dot
      // near an edge of the frame or under the telemetry: smaller and fainter
      lanePoint(p, p.tx0 - p.sepX, tmp);
      stage.project(tmp, sepScr);
      const ex = Math.min(sepScr.x, width - sepScr.x, sepScr.y, height - sepScr.y);
      const underTele = sepScr.x > teleRect.x - 40 && sepScr.x < teleRect.x + teleRect.w + 40 && sepScr.y > teleRect.y - 40 && sepScr.y < teleRect.y + teleRect.h + 40;
      p.edge = sepScr.visible ? Math.max(underTele ? 1 : 0, 1 - smooth01(20, 80, ex)) : 0;
      if (p.edge > 0) { p.shrink = Math.min(p.shrink, 1 - 0.55 * p.edge); }
      if (sepScr.visible) { box(sepScr.x, sepScr.y, r * p.shrink, 0, 0); }
    }
  }
  /* The pixel skin (separateBodies): every character stands on its own lane, a straight line along
     time to its end, just after its last shared memory (laneStand) and never left of it. The lanes'
     own places keep neighbours apart (rows in the plane, two files of rows in the tube: layoutTube).
     What still meets is settled without leaving the lane: an island is no larger than its row, and
     where the rows are much closer than a full character is tall the characters are the mini
     picture (setSmall); a character another one covers walks on along its lane (walkOn: a held one over
     its trail, one at now a single step, so neighbouring rows there stand in two files), those
     that cannot move placed first; and the nearer one is drawn in front (the lower row in the plane:
     standIsles). */
  const figPlaced = []; // character boxes placed (and the subject's name)
  const islePlaced = [];
  const figBox = { x: 0, y: 0, w: 0, h: 0 };
  const isleBox = { x: 0, y: 0, w: 0, h: 0 };
  const standV = new THREE.Vector3();
  const standScr = {};
  const putBox = (list, k, b) => { const o = list[k] || (list[k] = { x: 0, y: 0, w: 0, h: 0 }); o.x = b.x; o.y = b.y; o.w = b.w; o.h = b.h; };
  // how much of box a lies on box b, both grown by m px (0: at least m px apart)
  const cover = (a, b, m) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) + m) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) + m);
  // the px between two rows of lanes at now, as the camera stands
  function rowPx() { return lerp(lay.gapPx / Math.max(lay.ppu, 1e-3), E.rowGap, mb) * stage.pxPerUnit(planetPos); }
  function standFigures(n, width, height, phone) {
    const laneEnd = lastHeadX - 0.4;
    const row = rowPx();
    let nf = 0;
    let ni = 0;
    for (let b = 0; b < n; b++) { if (sepBoxes[b].w) { putBox(figPlaced, nf++, sepBoxes[b]); } } // the subject's name
    // px of the figures and of the rooms they need: the Pixel look's stay a size on the screen; the Cloud Isles' grow with
    // the view, so where they stand does not depend on the zoom
    const k = ISLES ? (figureU() * stage.pxPerUnit(planetPos)) / (phone ? FIGURE_MINI : FIGURE_CSS) : 1;
    const small = row < FIGURE_ROOM * k;
    const boxes = (planet, pos, r, isle) => (ISLES ? ISU.walkerBoxes(stage, pos, figureU(small) * (small || phone ? 0.9 : 0.94), r, figBox, isle) : pixelBoxes(stage, planet, pos, r, figBox, isle));
    if (boxes(focal, planetPos, focal.radius, isleBox)) {
      if (figBox.w) { putBox(figPlaced, nf++, figBox); }
      if (isleBox.w) { putBox(islePlaced, ni++, isleBox); }
    }
    const figureAt = (p, x, isle) => boxes(p.planet, lanePoint(p, x, standV), p.size * p.shrink, isle);
    for (const held of [false, true]) {
      for (const p of E.partnerOrder) {
        if (!p.visible || p.trail !== held || !Number.isFinite(p.tx0)) { continue; }
        const was = p.sepX;
        p.sepX = 0; p.shrink = 1; p.edge = 0;
        p.planet.setSmall(small);
        stage.project(lanePoint(p, p.tx0, standV), standScr);
        if (!standScr.visible) { continue; } // off screen: just after its last memory
        const ppu = stage.pxPerUnit(standV);
        // an island fits its row (on a phone a dot unless it is named); smaller and fainter near an edge of the frame or under the telemetry
        p.shrink = Math.min(1, (phone && !p.phoneOn ? 1 : Math.max(7 * k, 0.5 * row)) / Math.max(1, p.size * ppu));
        const sx = standScr.x;
        const sy = standScr.y;
        const underTele = sx > teleRect.x - 40 && sx < teleRect.x + teleRect.w + 40 && sy > teleRect.y - 40 && sy < teleRect.y + teleRect.h + 40;
        p.edge = Math.max(underTele ? 1 : 0, 1 - smooth01(20, 80, Math.min(sx, width - sx, sy, height - sy)));
        if (p.edge > 0) { p.shrink = Math.min(p.shrink, 1 - 0.55 * p.edge); }
        // covered: on along its lane, a held one over its trail, short of now; one at now a step
        const along = Math.max(1, ppu * Math.abs(Math.cos(cam.yaw)));
        const step = (small || phone ? STEP_MINI_CSS : STEP_CSS) * k;
        const reach = held ? Math.max(step, Math.min(phone ? step : WALK_ON_CSS * k, (laneEnd - p.tx0) * along)) : step; // (a phone's px hold more days)
        figureAt(p, p.tx0, isleBox);
        const isleX = isleBox.x;
        const overlap = (at) => {
          if (!figureAt(p, at, null) || !figBox.w) { return 0; }
          isleBox.x = isleX + (at - p.tx0) * along;
          let area = 0;
          for (let b = 0; b < nf; b++) { area += cover(figBox, figPlaced[b], 2) + (isleBox.w ? cover(isleBox, figPlaced[b], 0) : 0); }
          for (let b = 0; b < ni; b++) { area += cover(figBox, islePlaced[b], 0); }
          return area;
        };
        // while time plays, one that stepped aside keeps its step as long as it is clear there
        const keep = state.playing && was < 0 && -was * along <= reach && overlap(p.tx0 - was) === 0;
        p.sepX = keep ? was : p.tx0 - walkOn(p.tx0, p.tx0 + reach / along, along, overlap);
        if (!figureAt(p, p.tx0 - p.sepX, isleBox)) { continue; }
        if (figBox.w) { putBox(figPlaced, nf++, figBox); }
        if (isleBox.w) { putBox(islePlaced, ni++, isleBox); }
      }
    }
  }
  // A partner that a memory ties while time plays (p.rises, rebuild) is born at that memory's place
  // on the trace (p.born) and rises from there to its lane, growing, at the rate the bodies tied by
  // the same memory glide to their new places, so they land together. rise(p, v): the point v of its
  // lane, drawn p.em of the way from p.born. Its name's place and p.pos stay at the lane.
  const BORN_R = 0.5; // its first size, of its full size
  const BORN_NAMED = 0.6; // the share of its rise after which its name shows
  // the share after which it is picked and names keep clear of it: until it has landed, names
  // never step aside for a body still moving
  const BORN_SOLID = 0.98;
  function rise(p, v) { return v.lerpVectors(p.born, v, p.em); }
  // Partners' bodies where separateBodies put them (gliding there), and the pick list.
  function placePartners() {
    pickPlanets.length = 0;
    pickIds.length = 0;
    pickPlanets.push(focal);
    pickIds.push(E.id);
    for (const p of E.partnerOrder) {
      if (!p.visible) { continue; }
      p.tx = standX(p);
      const snap = snapPartners || stage.reducedMotion;
      const shown = !Number.isFinite(p.x); // shown now
      const born = p.rises && !snap; // tied in this play step (rebuild): it rises
      p.rises = false;
      if (shown || snap) { p.x = p.tx; p.walked = p.tx0; p.behind = 0; } // (walked, behind: the pixel road, walkWithTime)
      p.radT = p.size * p.shrink;
      if (!Number.isFinite(p.rad) || snap) { p.rad = p.radT; }
      if (born) {
        p.em = 0; p.rad = p.radT * BORN_R;
        (p.born || (p.born = new THREE.Vector3())).copy(p.tieLast.made);
        if (ROAD) { joinStart(p, p.born); p.rad = p.radT; } // the road: it jogs in along its side path, full size
      } else if (snap || shown) { p.em = 1; } // shown for any other reason: placed at once, even if it was rising when hidden
      if (ROAD && (snap || shown || !Number.isFinite(p.partK))) { p.partK = p.parted ? 1 : 0; }
      lanePoint(p, p.x, p.pos);
      p.planet.object.position.copy(p.pos);
      if (p.em < 1) { rise(p, p.planet.object.position); }
      p.planet.setRadius(p.rad);
      if (p.em < BORN_SOLID) { continue; } // still rising: not picked yet, and names do not step aside for it
      pickPlanets.push(p.planet);
      pickIds.push(p.id);
    }
  }

  /* The road walked together (the pixel skin): the subject's trace is a main road (pixel.js
     PIXEL_HAZE_FRAG); each partner joins it at its first shared memory by a side path from outside
     the road and walks beside it in its own lane, a straight line along time to its end, every
     shared memory a plank there; its character stands on it just after its last one (a tie still
     held: a sparse footpath straight on to now); where all the tie's memories are past the lane
     runs a little on and ends at a small signpost, its character standing there, parted. Lengths
     are CSS px in the plane and world units in the tube (roadPx). */
  const roadPx = (css, w3) => lerp(css / Math.max(lay.ppu, 1e-3), w3, mb);
  function joinStart(p, v) { // outside the road, before its first shared memory
    lanePoint(p, p.tickX[0] - roadPx(JOIN_CSS, 1.4), v);
    const out = lerp((0.5 * lay.gapPx) / Math.max(lay.ppu, 1e-3), 0.9, mb);
    v.y += Math.sin(p.theta) * out; v.z += Math.cos(p.theta) * out;
    return v;
  }
  const trailLook = { width: 0, brightness: 0, haze: 0 };
  // Where a partner's lane is solid to, every look: its body; but a held body moved on along its
  // trail when bodies crowd (separateBodies) keeps its solid lane, or Cloud Isles path, to its own
  // place just after its last memory (p.tx0), and its dashes run on from there, under it, to now.
  function solidTo(p) { return p.trail ? Math.min(p.x, p.tx0) : p.x; }
  /* A tie still held with no new memory since (p.trail, laneStand): a faint dashed trail from just
     past its body (solidTo) on to the now line, in its lane's hue, thinner and quieter than its lane. The
     strand shaders draw it (fadeB TRAIL_MARK), static, so reduced motion needs nothing: Cosmos a
     dotted trail of light, Comic short ink dashes, Pixel a sparse dotted footpath. Picking it picks
     its partner (it is drawn for the lane), never a memory. Cloud Isles draws its rope itself
     (buildIsles). */
  const dashLook = { width: 0, brightness: 0, haze: 0 };
  function laneTrail(p, look, ppuNow) {
    const xs = solidTo(p) + (Number.isFinite(p.rad) ? p.rad : p.size) * 1.3;
    const xe = lastHeadX - 0.4;
    if (!(xe - xs > (Number.isFinite(p.rad) ? p.rad : p.size))) { return; } // no room left before now
    lanePoint(p, xs, curve.p0);
    lanePoint(p, xe, curve.p2);
    if (p.em < 1) { rise(p, curve.p0); rise(p, curve.p2); }
    curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
    endColor(p.pickCol || p.hue, LANE_ST, colA);
    colB.copy(colA);
    // at least a few px wide in the plane and in the tube (its farther end), so its dots stay whole
    // and visible: Cosmos light is additive, and a sub-pixel ribbon loses its energy
    const floorPx = COMIC ? 1.1 : 1.5;
    const ppu3 = Math.max(Math.min(stage.pxPerUnit(curve.p0), stage.pxPerUnit(curve.p2)), 1e-3);
    dashLook.width = ROAD ? roadPx(2.2, 0.11) : lerp(Math.max(look.width * 0.7, floorPx / ppuNow), Math.max(look.width * 0.7, floorPx / ppu3), mb);
    dashLook.brightness = look.brightness * (COMIC ? 0.55 : 1);
    pushStrand(dashLook, 0, 0, 0, TRAIL_MARK, { lane: p });
  }
  const signV = new THREE.Vector3();
  const ROAD_X = new THREE.Vector3(1, 0, 0);
  function roadExtras(p, look) {
    trailLook.width = look.width * 0.75;
    trailLook.brightness = look.brightness;
    // the side path it joined by: from outside the road to its first shared memory
    joinStart(p, curve.p0);
    lanePoint(p, p.tickX[0], curve.p2);
    if (p.em < 1) { rise(p, curve.p0); rise(p, curve.p2); }
    curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
    pushStrand(trailLook, 0, 0, 0, 0.7, { lane: p });
    if (!p.parted || !(p.partK > 0.05)) { return; }
    // where they parted: a footpath runs straight on past its last shared memory, to where it stands
    lanePoint(p, p.tickX[p.tieN - 1] + roadPx(3, 0.15), curve.p0);
    curve.p2.copy(p.pos);
    curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
    pushStrand(trailLook, 0, 0, 0, 0.7, { lane: p });
    if (p.partK < 0.6) { return; }
    // and a small signpost just past it: a post and a board
    signV.copy(p.pos).addScaledVector(ROAD_X, roadPx(17, 0.85));
    trailLook.width = roadPx(2.4, 0.12);
    curve.p0.copy(signV).addScaledVector(camUpV, -roadPx(5, 0.25));
    curve.p2.copy(signV).addScaledVector(camUpV, roadPx(13, 0.65));
    curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
    pushStrand(trailLook, 0, 0, 0, 0.8, { lane: p });
    trailLook.width = roadPx(6.4, 0.32);
    signV.addScaledVector(camUpV, roadPx(9, 0.45));
    curve.p0.copy(signV).addScaledVector(ROAD_X, -roadPx(6, 0.3));
    curve.p2.copy(signV).addScaledVector(ROAD_X, roadPx(8, 0.4));
    curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
    pushStrand(trailLook, 0, 0, 0, 0.9, { lane: p });
  }

  // The pixel skin: every island stands upright on the screen whatever the camera's turn round the
  // tube (its up the camera's, leant a little toward the camera so its grass top shows), and
  // smaller than the Memory web's (ISLE_K of the body), so it hangs above the next lane down.
  // The Cloud Isles skin: the same, about the road only: the whole day (its sun, the figures and the paths' tops)
  // stands upright for a camera ROLL0 above the road, level with it once it looks down the road, and the lanes
  // turn round it.
  const isleUp = new THREE.Vector3();
  const isleBack = new THREE.Vector3();
  const isleQ = new THREE.Quaternion();
  const ISLE_Y = new THREE.Vector3(0, 1, 0);
  const ISLE_K = 0.9;
  const ROW_NEAR = 1.5; // nearer by this many world units per unit of height (a row is at least two bodies)
  function standIsles() {
    camera.updateMatrixWorld();
    isleUp.setFromMatrixColumn(camera.matrixWorld, 1);
    isleBack.setFromMatrixColumn(camera.matrixWorld, 2);
    isleUp.addScaledVector(isleBack, 0.38).normalize();
    isleQ.setFromUnitVectors(ISLE_Y, isleUp);
    if (ISLES) {
      const turn = Math.atan(Math.tan(ROLL0) * Math.cos(cam.yaw)) - cam.roll;
      isleQ.setFromAxisAngle(ROAD_X, turn);
      road.setTurn(turn);
      isleWorld.look(cam.yaw);
    }
    focal.object.quaternion.copy(isleQ);
    focal.setIsle(0.8);
    const walking = state.playing && !stage.reducedMotion; // while time plays those at now walk on together (a parted partner stands)
    focal.setWalk(walking);
    // in the plane the lower row is the nearer one: its character and island are drawn in front of
    // the rows above (a depth of their own only: nothing moves; in the tube depth is true)
    const nearOf = (h) => (1 - mb) * ROW_NEAR * (lay.top2 - h);
    focal.setNear(nearOf(0));
    for (const p of E.partnerOrder) {
      if (!p.visible || !p.planet) { continue; }
      p.planet.object.quaternion.copy(isleQ);
      p.planet.setIsle(ISLE_K);
      p.planet.setNear(nearOf(Number.isFinite(p.h2) ? p.h2 : 0));
      p.planet.setWalk(walking && !p.parted && !p.trail); // (one standing after its last memory, its trail on to now, stands)
    }
  }

  // Lanes and stubs. A lane: a thin line in the partner's hue from its first tie to its body. A
  // stub: one shared memory, from the lane toward the axis at the moment it was made, in the
  // partner's hue with a breath of the subject's at its free end. Lanes turned away are dimmer
  // and thinner and keep their stubs until pointed at, picked or turned to the front; so are lanes
  // that crowd a nearer lane (or lie over the trace) on screen (crowdLanes). The newest
  // BRIGHT_TICKS stubs are full; older ones thin and dim (they never pile up into a fill).
  let builtRoll = NaN;
  let builtYaw = NaN;
  let builtDist = NaN;
  const crowdOrder = [];
  const crowdKept = [];
  const crowdScr = {};
  const axisScr = new Float32Array(18);
  let axisN = 0;
  const byNearest = (a, b) => (b.lit - a.lit) || (b.depth - a.depth);
  // distance from (x, y) to a projected polyline (pts: x0, y0, x1, y1, …; n points)
  function distToLine(x, y, pts, n) {
    let best = Infinity;
    for (let k = 0; k + 1 < n; k++) {
      const ax = pts[2 * k]; const ay = pts[2 * k + 1];
      const bx = pts[2 * k + 2]; const by = pts[2 * k + 3];
      const dx = bx - ax; const dy = by - ay;
      const l2 = dx * dx + dy * dy;
      const u = l2 > 1e-6 ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / l2)) : 0;
      const ex = ax + u * dx - x; const ey = ay + u * dy - y;
      best = Math.min(best, ex * ex + ey * ey);
    }
    if (n === 1) { best = (pts[0] - x) * (pts[0] - x) + (pts[1] - y) * (pts[1] - y); }
    return Math.sqrt(best);
  }
  // the share of p's on-screen samples within px of a polyline
  function nearShare(p, pts, n, px) {
    if (p.scrN < 2 || n < 1) { return 0; }
    let k = 0;
    for (let s = 0; s < p.scrN; s++) { if (distToLine(p.scr[2 * s], p.scr[2 * s + 1], pts, n) < px) { k += 1; } }
    return k / p.scrN;
  }
  /* Collision-aware dimming (M4). Nearest lanes first (the lit ones before all), each lane facing
     the camera is projected at 9 points along it; one whose samples lie within CROWD_PX of a lane
     already kept (or of the trace, seen from the side) over half its visible length is drawn in
     the turned-away style. So from any turn the bright lanes are apart on screen. */
  function crowdLanes() {
    camera.updateMatrixWorld();
    const e = endOn();
    const scr = crowdScr;
    crowdOrder.length = 0;
    for (const p of E.partnerOrder) {
      p.crowded = false;
      p.scrN = 0;
      if (!p.visible) { continue; }
      const x0 = p.tickX[0];
      const x1 = Math.max(x0, (Number.isFinite(p.tx) ? p.tx : p.x) - p.size);
      for (let k = 0; k < 9; k++) {
        lanePoint(p, x0 + ((x1 - x0) * k) / 8, tmp);
        stage.project(tmp, scr);
        if (!scr.visible) { continue; }
        p.scr[2 * p.scrN] = scr.x; p.scr[2 * p.scrN + 1] = scr.y; p.scrN += 1;
      }
      p.depth = p.r * Math.cos(p.theta - cam.roll);
      crowdOrder.push(p);
    }
    axisN = 0;
    const ax0 = timeX(Math.max(data.range.from, E.firstMs));
    for (let k = 0; k < 9; k++) {
      stage.project(tmp.set(ax0 + ((lastHeadX - ax0) * k) / 8, 0, 0), scr);
      if (!scr.visible) { continue; }
      axisScr[2 * axisN] = scr.x; axisScr[2 * axisN + 1] = scr.y; axisN += 1;
    }
    crowdOrder.sort(byNearest);
    const kept = crowdKept;
    kept.length = 0;
    for (const p of crowdOrder) {
      if (p.lit || mb < 0.6) { kept.push(p); continue; } // in the plane (and most of the way to it) every lane is its own line
      if (p.face <= 0.45) { continue; } // already turned away: it blocks no one
      if (e > 0.6) { kept.push(p); continue; } // down the axis the lanes are rays from the vanishing point: apart by angle
      if (e < 0.5 && nearShare(p, axisScr, axisN, CROWD_PX * 1.2) >= 0.5) { p.crowded = true; continue; }
      for (const q of kept) { if (q.scrN >= 2 && nearShare(p, q.scr, q.scrN, CROWD_PX) >= 0.5) { p.crowded = true; break; } }
      if (!p.crowded) { kept.push(p); }
    }
  }
  function buildLanes(T, now) {
    const sel = selectedId();
    const hov = hoverHit ? hoverHit.id : null;
    const focusing = focusSet.size > 0;
    const subjectBase = E.pickCol || E.hue;
    const e = endOn();
    builtRoll = cam.roll;
    builtYaw = cam.yaw;
    builtDist = cam.dist;
    for (const p of E.partnerOrder) {
      p.face = faceOf(p) + (1 - faceOf(p)) * e; // down the axis every lane is a rail of the tunnel
      p.lit = focusSet.has(p.id) || sel === p.id || hov === p.id;
    }
    crowdLanes();
    const phone = isPhone();
    // px per world unit at the trace: in the plane every lane is at that depth (lanes and stubs keep
    // at least 1-2 px there, at any zoom)
    const ppuNow = stage.pxPerUnit(controls.target);
    const flat = 1 - mb;
    let faced = 0;
    const cap = mb < 0.5 && lay.all ? Infinity : LANES_FRONT_PHONE; // phones: every lane keeps a body and a name in the plane when the names fit
    for (const p of E.partnerOrder) { // (otherwise the first LANES_FRONT_PHONE lanes facing the camera, not crowded)
      p.phoneOn = p.visible && (p.lit || (!p.crowded && p.face > 0.6 && faced < cap));
      if (p.visible && !p.crowded && p.face > 0.6) { faced += 1; }
    }
    for (const p of E.partnerOrder) {
      if (p.crowded) { p.face = Math.min(p.face, 0.3); }
      p.stubs = p.lit || (!focusing && p.face > 0.45);
      // a stub points radially at the axis (in the plane: straight at the trace); 3D phones keep it at least 10 px
      const stub3 = phone && p.visible ? Math.max(STUB, 10 / Math.max(1e-3, stage.pxPerUnit(p.pos))) : STUB;
      p.stubLen = lerp(p.stub2, stub3, mb);
      if (!p.visible) { continue; }
      p.planet.setDim(phone && !p.phoneOn ? 0.8 : focusing && !p.lit ? 0.5 : Math.min(0.85, 0.04 + 0.3 * (1 - p.face) + 0.4 * p.edge)); // lit worlds: barely dimmed
      p.planet.setEmphasis(sel === p.id ? 1 : p.pickCol ? 0.7 : 0, p.pickCol);
    }
    const nLive = E.sharedCount; // the shared memories made by now (measure)
    const dense = Math.min(1, Math.sqrt(120 / Math.max(120, nLive)));
    strandCount = 0;
    for (const info of E.stranded) { info.strandN = 0; } // only those given stubs last time have any
    E.stranded.length = 0;
    const lead = lerp(0.4, Math.min(0.4, 4 / ppuNow), flat); // a lane starts this far before its first tie: in the plane at most 4 px (zoomed in, no bare stretch)
    for (const p of E.partnerOrder) {
      if (!p.visible) { continue; }
      const depth = 0.4 + 0.6 * p.face;
      strandOpt.part = p; // (pushStrand) its lane
      p.radS = Math.sin(p.theta); p.radC = Math.cos(p.theta); // its stubs below: lanePoint and radial, once per lane
      p.laneY = p.r * p.radS; p.laneZ = p.r * p.radC;
      lanePoint(p, p.tickX[0] - lead, curve.p0);
      lanePoint(p, solidTo(p) - (Number.isFinite(p.rad) ? p.rad : p.size) * 1.1, curve.p2);
      if (ROAD && p.parted) { lanePoint(p, p.tickX[p.tieN - 1] + roadPx(3, 0.15), curve.p2); } // the pixel road: it ends where they parted
      if (p.em < 1) { rise(p, curve.p0); rise(p, curve.p2); } // it rises with its body
      curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
      endColor(p.pickCol || p.hue, LANE_ST, colA);
      colB.copy(colA);
      // in the plane at least 1.3 px wide (2 px lit), so every lane reads as a line, not a dim haze
      const w3 = p.lit ? 0.07 : 0.035 + 0.022 * p.face;
      laneLook.width = w3 + (Math.max(w3, (p.lit ? 2 : 1.3) / ppuNow) - w3) * flat;
      // the pixel skin: a rope bridge about six or seven art pixels wide (pixel.js PIXEL_STRAND_FRAG); in
      // 3D at least about that wide where it meets its body near now, so its planks show, not a streak
      if (ROAD) { laneLook.width = lerp((p.lit ? 6.2 : 5.4) / ppuNow, Math.max(w3 * 2, (p.lit ? 6.2 : 5.4) / Math.max(stage.pxPerUnit(curve.p2), 1e-3)), mb); }
      laneLook.brightness = (p.lit ? 0.85 : lerp(0.62, 0.5, mb) * depth) * (focusing && !p.lit ? 0.35 : 1);
      strandOpt.pick = pinSet.has(p.id) ? 1 : 0; // with a focus, its lanes and stubs win the pointer over the dimmed ones near them
      pushStrand(laneLook, 0, 0, 0, 0.5, { lane: p }); // crisp from its first tie: the oldest ticks stay on the line
      if (PIXEL) { roadExtras(p, laneLook); }
      if (p.trail) { laneTrail(p, laneLook, ppuNow); } // still held, no new memory since: dashed on to now
    }
    // newest first; more stubs than STRAND_SLOTS: the selected and hovered memory, then those shared
    // with a partner in focus, then the strongest at the shown time (the newest BRIGHT_TICKS stay full)
    let need = strandCount + 8; // room for the hover and selection threads
    stubColGen += 1;
    stubSeq.length = 0;
    for (let s = E.sharedLive - 1; s >= 0; s--) {
      const info = E.shared[s];
      if (!info.st) { continue; }
      info.recent = stubSeq.length;
      stubSeq.push(info);
      for (const p of info.parts) { if (p.visible) { need += 1; } }
    }
    if (need > STRAND_SLOTS) {
      for (const info of stubSeq) {
        let lit = false;
        for (const p of info.parts) { if (p.lit) { lit = true; break; } }
        info.slotRank = (info.m.id === sel || info.m.id === hov ? 4 : 0) + (lit ? 2 : 0) + info.st.value;
      }
      stubSeq.sort((a, b) => b.slotRank - a.slotRank);
    }
    for (const info of stubSeq) {
      if (strandCount >= STRAND_SLOTS) { break; }
      const st = info.st;
      const bright = info.recent < BRIGHT_TICKS;
      const rv = revealOf(info, now);
      const hl = sel === info.m.id ? 2 : hov === info.m.id ? 1 : 0;
      for (let q = 0; q < info.others.length; q++) {
        const o = info.others[q];
        const p = info.parts[q];
        strandOpt.part = p; // (pushStrand) its stub, and the thread below it
        if (!p.visible) { continue; } // a capped partner: no lane, so no stub
        let vis = focusing ? (p.lit ? 1 : p.face > 0.45 ? 0.2 : 0) : p.stubs ? 1 : 0;
        if (hl) { vis = 1; }
        if (vis <= 0) { continue; }
        const look = strandLookPlus(st, info.look);
        if (bright || hl || (focusing && p.lit)) { look.width *= 2.1; look.brightness *= 2.1; } else { look.width = 0.04; look.brightness *= 0.8; }
        const ageK = 0.45 + 0.55 * Math.exp(-(T - info.m.created_at_ms) / DAY / 240);
        look.width *= 0.8 + 0.2 * p.face;
        look.width += (Math.max(look.width, (bright || hl ? 1.5 : 1) / ppuNow) - look.width) * flat; // in the plane at least 1-1.5 px
        look.brightness *= vis * ageK * (hl ? 1.4 : dense) * (1 + 1.2 * (1 - rv)) * (0.55 + 0.45 * p.face);
        const x = info.partTick[q];
        curve.p0.set(x, p.laneY, p.laneZ); // lanePoint(p, x)
        curve.p2.copy(curve.p0).addScaledVector(radialV.set(0, p.radS, p.radC), -p.stubLen); // radial(p.theta)
        if (ROAD) { // a plank on the lane's deck (its lower rows on the screen), 5 art px tall and 2 wide
          const half = lerp(5 / ppuNow, 0.3, mb);
          const across = mb < 0.5 ? camUpV : radialV;
          curve.p0.addScaledVector(across, -lerp(4 / ppuNow, 0, mb));
          curve.p2.copy(curve.p0).addScaledVector(across, -half);
          curve.p0.addScaledVector(across, half);
          look.width = lerp(1.6 / ppuNow, Math.max(look.width, 0.09), mb);
          look.brightness = Math.max(look.brightness, 0.26); // solid boards, never stippled
        }
        if (p.em < 1) { rise(p, curve.p0); rise(p, curve.p2); }
        curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
        stubColors(p, st, subjectBase);
        strandOpt.pick = pinSet.has(p.id) ? 1 : 0; // and its thread below
        const i = pushStrand(look, hl, info.partSeed[q], PIXEL && info.qt.length ? 0.25 : 0, 1, info); // (the pixel skin: 0.25 marks a plank in the user's own words)
        if (i >= 0) {
          info.strandN += 1;
          if (info.strandN === 1) { E.stranded.push(info); strands.pointOn(i, 0.5, info.pos); info.stubEnd.copy(curve.p2); }
        }
        // on hover or selection only: one thin line from this stub down to the trace (when)
        if (hl) {
          curve.p0.copy(curve.p2);
          curve.p2.copy(info.made);
          curve.p1.copy(curve.p0).add(curve.p2).multiplyScalar(0.5);
          endColor(p.pickCol || p.hue, st, colA);
          endColor(subjectBase, st, colB);
          threadLook.width = 0.035;
          threadLook.brightness = look.brightness * 0.45;
          threadLook.haze = look.haze;
          pushStrand(threadLook, 0, hash01(info.m.id + o, 42), PIXEL ? 0.6 : 0, 1, info); // (the pixel skin: 0.6 marks the dotted string)
        }
      }
    }
    strands.setCount(strandCount);
    strands.commit();
    if (ISLES) { buildIsles(T); } // the Cloud Isles skin: its paths and planks where the lanes and stubs are
  }

  /* The Cloud Isles skin's drawing (isles-universe.js), where the road's layout puts the lanes and their
     memories: at most, for a lane, one path, its marks, a start marker, one island, one figure, one
     name and a dashed rope (a signpost instead of the island where a tie is over). The road alone has a
     chain of islands. Sizes in road units (isleU): ISLE_U px at the best view of the plane and of the
     tube (less where the rows are close), so a lane is as wide in both. */
  const perPx = (px2, px3) => lerp(px2 / Math.max(lay.ppu, 1e-3), px3 / Math.max(E.ppu3, 1e-3), mb);
  function isleU() { return perPx(Math.min(ISLE_U, 0.8 * lay.gapPx), Math.min(ISLE_U, 0.8 * E.rowGap * E.ppu3)); }
  // a figure's height (world units): FIGURE_CSS px at the best view, FIGURE_MINI where the rows are close or on a phone
  function figureU(small = false) { const px = small || isPhone() ? FIGURE_MINI : FIGURE_CSS; return perPx(px, px); }
  const isleCol = new THREE.Color();
  const isleOwn = (st) => ownFromQuotes(st.quotes); // the one own-words rule (common.js)
  let marksKey = "";
  let marksStill = "";
  let marksWait = 0; // frames the marks have waited while only the time moved
  let marksDue = false; // they waited, and are drawn once the time stops
  let marksSeen = -1; // the frame they were last asked for
  let frameN = 0;
  const MARKS_WAIT = 2;
  const MONTH_ISLE_PX = 56; // an island a month where a month is at least this wide on screen
  const monthUnits = () => (MONTH_MS / span) * LENGTH;
  // the months between two of the road's islands: one near, a quarter or a year from afar (with the month labels)
  function isleStep() {
    const px = stage.pxPerUnit(controls.target) * monthUnits();
    return px >= MONTH_ISLE_PX ? 1 : px >= 18 ? 3 : 12;
  }
  function buildIsles(T) {
    const u = isleU();
    const focusing = focusSet.size > 0;
    isleWorld.frame(controls.target, (mb < 0.5 ? flatWindowUnits() : tubeWindowUnits()) * 0.6, isleQ); // the sun's shadows on what the camera frames
    road.beginPaths(u);
    {
      // from the first memory, or under the first month label where there is one before it (a new store)
      const x0 = Math.min(timeX(Math.max(data.range.from, E.firstMs)), tickList.length ? tickList[0].x : Infinity) - 0.8 * u;
      const x1 = Math.max(x0 + u, lastHeadX);
      road.road(x0, x1, ISU.ROAD_COLORS.road);
      const step = isleStep();
      const monthU = monthUnits();
      for (const tick of tickList) { // in the middle of its month (quarter, year), clear of the month labels
        const x = tick.x + 0.5 * step * monthU;
        if (x < x0 + u || x > x1 - 4.4 * u || (step === 3 && !tick.quarter) || (step === 12 && !tick.year)) { continue; }
        const r = Math.min(0.3 * step * monthU, ((step > 1 ? 2.1 : 1.5) + 0.6 * hash01(tick.key, 5)) * u);
        road.isle(x, 0, 0, r, 1.05 * r, 1.6 * u, tick.at / MONTH_MS, 0.3);
      }
      road.isle(planetPos.x, 0, 0, 2.2 * u, 2.2 * u, 1.9 * u, 1, 0.3); // the subject's own, at the road's end
    }
    focal.setHeight(figureU() * ISLE_FIGURE);
    for (const p of E.partnerOrder) {
      if (!p.visible || !p.tieN || !Number.isFinite(p.x)) { continue; }
      const quiet = focusing && !p.lit;
      // in its partner's hue; quiet while another is in focus, a little fainter where the view has turned it behind the road
      const behind = p.lit ? 0 : mb * (1 - smooth01(-0.95, -0.5, facing(p)));
      isleCol.copy(p.pickCol || p.hue).multiplyScalar(p.pickCol ? 1 : p.tone).lerp(ISU.ROAD_COLORS.dim, quiet ? 0.7 : 0.45 * behind);
      const end = p.parted ? p.x : solidTo(p);
      road.path(p.tickX[0], Math.max(p.tickX[0] + 0.2 * u, end), p.laneY, p.laneZ, isleCol, p.lit && focusing ? 1.35 : 1);
      road.start(p.tickX[0], p.laneY, p.laneZ, isleCol);
      if (p.trail) { road.rope(end, Math.max(p.x, lastHeadX - 0.4), p.laneY, p.laneZ, isleCol); }
      const small = p.planet.small || (isPhone() && !p.phoneOn);
      const h = figureU(small) * ISLE_FIGURE * (1 - 0.4 * (p.edge || 0)) * (isPhone() && !p.phoneOn ? 0.7 : 1);
      p.planet.setHeight(h);
      const dim = quiet ? 0.85 : 0.35 * behind;
      p.planet.setDim(dim);
      const at = p.planet.object.position;
      if (p.parted) { road.sign(at.x + 1.1 * u, at.y, at.z, isleCol); }
      else { road.isle(at.x, at.y, at.z, 0.4 * h, 0.42 * h, 0.36 * h, p.rank, 0.02, dim); }
      p.planet.turn(p.parted && !stage.reducedMotion ? 1.3 : null);
    }
    road.endPaths();
    buildMarks(T, u, focusing);
  }
  // One plank a memory: a shared one on its partner's lane, any other on the road. Drawn again only when what they
  // show changed (the paths above follow every move); while the time runs (a scrub, Play) every third frame at
  // most, and once more when it stops (the frame loop: marksDue).
  function buildMarks(T, u, focusing, force = false) {
    const sel = selectedId();
    const hov = hoverHit && hoverHit.kind === "memory" ? hoverHit.id : null;
    let sum = 0;
    let ties = 0;
    for (const p of E.partnerOrder) {
      if (!p.visible) { continue; }
      sum += p.laneY * 2.7 + p.laneZ * 3.1 + (p.lit ? 11 : 0) + p.rank * 1e-3;
      ties += p.tieN;
    }
    const still = `${E.id}|${focusSet.size}|${u}|${sum}`; // what does not move with the time
    const key = `${still}|${T}|${E.liveN}|${ties}`;
    marksSeen = frameN;
    const timeOnly = key !== marksKey && still === marksStill && !force && !stage.reducedMotion && marksWait < MARKS_WAIT;
    if (timeOnly) { marksWait += 1; marksDue = true; }
    if (key !== marksKey && !timeOnly) {
      marksKey = key; marksStill = still;
      road.beginMarks(u);
      const alone = (info) => info.st && !info.parts.some((p) => p.visible); // the subject's own, and any shared with partners that have no lane
      let n = 0;
      for (let k = 0; k < E.liveN; k++) { if (alone(E.list[k])) { n += 1; } }
      const wide = road.markAlong(lastHeadX - timeX(E.firstMs), n);
      for (let k = 0; k < E.liveN; k++) {
        const info = E.list[k];
        if (alone(info)) { road.mark(info.m.id, info.made.x, 0, 0, info.st.status, isleOwn(info.st), focusing, wide); }
      }
      for (const p of E.partnerOrder) {
        if (!p.visible) { continue; }
        const along = road.markAlong(p.tickX[p.tieN - 1] - p.tickX[0], p.tieN);
        for (let j = 0; j < p.tieN; j++) {
          const st = p.ties[j].st;
          if (st) { road.mark(p.ties[j].m.id, p.tickX[j], p.laneY, p.laneZ, st.status, isleOwn(st), focusing && !p.lit, along); }
        }
      }
      road.endMarks();
    }
    if (!timeOnly) { marksWait = 0; marksDue = false; }
    road.highlight(sel, hov);
  }

  /* Labels -------------------------------------------------------------------------------- */
  const focusLabelPos = new THREE.Vector3();
  const avoidPlanet = [{ position: planetPos, radius: 1 }];
  const focusLabelAlt = new THREE.Vector3();
  const focusLabelAlong = new THREE.Vector3();
  const nowLabel = { text: "", sub: "", position: focusLabelPos, alt: focusLabelAlt, along: null, priority: 1000, kind: "unow", hue: "", mark: null, live: true };
  const snips = [];
  const snipI = new Array(SNIPPETS).fill(null); // the strongest candidates so far (updateLabels)
  const snipW = new Float64Array(SNIPPETS);
  const nameSeq = [];
  const snipShown = new Set();
  const snipHandlers = new Map();
  const snipAlts = new Map();
  function handlersFor(info) {
    let h = snipHandlers.get(info.m.id);
    if (!h) {
      h = {
        enter: () => setHover({ kind: "memory", id: info.m.id, rib: info.ribIndex >= 0 ? info.ribIndex : undefined, u: 0.5, point: info.pos.clone() }),
        leave: () => setHover(null),
        click: () => state.select({ kind: "memory", id: info.m.id }),
      };
      snipHandlers.set(info.m.id, h);
    }
    return h;
  }
  function snipAlt(info) {
    let v = snipAlts.get(info.m.id);
    if (!v) { v = new THREE.Vector3(); snipAlts.set(info.m.id, v); }
    return v.copy(info.pos).addScaledVector(camUpV, 0.9);
  }
  // Comic: an own memory's notch is opaque and so is its snippet's caption, which centred on the
  // memory's point covered the newest notches round it (the strongest snippets are recent). There
  // the caption stands left of the memory's time (near now its right is the sun and the names, so a
  // caption flipping between the two sides would hop), just clear of the band of own notches there:
  // above the band first and below it (and below the month tags) second, and only where it covers no
  // partner's lane or stubs and its near edge stays within CAP_NEAR_PX of its own notch; with neither
  // it hides. It keeps the side it took while it stays among the shown snippets: where that side is
  // taken it hides rather than hop across the trace. Cosmos keeps the point: its veil only dims.
  const CAP_NOTCH_PX = 13; // an own notch's reach from its middle: half its length (at most 17 px, comic.js OWN_L) plus half its width and keyline
  const CAP_TOP_PX = 1.5; // a caption's ink keyline above it (comic.css)
  const CAP_BOTTOM_PX = 4; // its keyline and offset shadow below it (comic.css)
  const CAP_CLEAR_PX = 2; // between a caption's ink and a notch
  const CAP_SIDE_PX = 10; // a caption stands this far left of its point (common.js, anchor "left")
  const CAP_NEAR_PX = 40; // a caption's near edge at most this far from its own notch, or it reads as nobody's
  const CAP_TAG_PX = 20; // a month tag's height with its keyline and shadow (it hangs below its point)
  const CAP_LANE_PX = 2; // half a lane's or a stub's width on screen, at most
  const snipPlaces = new Map();
  const snipSides = new Map(); // a shown own snippet's side: 1 above the band, -1 below it
  let capBelow = 0.95; // the month tags' distance below the axis (placeLabels)
  function monthTagBelow(at) {
    // The notch extends in screen pixels beyond the underlying rib, even when zoomed out.
    if (ISLES) { // in the plane, where the road's islands are wider than the room between two labels, the labels hang under their grass
      const ppu = stage.pxPerUnit(at);
      return capBelow + (TAG_DROP_PX / Math.max(ppu, 1e-3)) * (1 - mb) * (1 - smooth01(MONTH_ISLE_PX, 1.4 * MONTH_ISLE_PX, ppu * monthUnits()));
    }
    return COMIC ? Math.max(capBelow, RIB_MAX_R * PAST_RIB_SCALE + (CAP_NOTCH_PX + CAP_CLEAR_PX) / stage.pxPerUnit(at)) : capBelow;
  }
  const TAG_DROP_PX = 9;
  const capAt = {};
  const capMem = {};
  const capNotch = {};
  const laneA = {};
  const laneB = {};
  const tipA = {};
  const tipB = {};
  const capV = new THREE.Vector3();
  // whether screen box x0..x1 × y0..y1 covers a partner's lane, or its stubs where it shows them,
  // between world times xa and xb (a lane is a straight line, so is its stubs' row of tips)
  function capOnLanes(x0, x1, y0, y1, xa, xb) {
    const yAt = (a, b, X) => a.y + ((X - a.x) * (b.y - a.y)) / (b.x - a.x);
    for (const p of E.partnerOrder) {
      if (!p.visible || !p.tickX || !p.tickX.length) { continue; }
      const a = Math.max(xa, p.tickX[0] - 0.4);
      const b = Math.min(xb, p.x);
      if (!(b > a)) { continue; }
      const inward = p.stubs || p.lit ? p.stubLen : 0;
      stage.project(lanePoint(p, a, capV), laneA);
      stage.project(lanePoint(p, b, capV), laneB);
      stage.project(lanePoint(p, a, capV).addScaledVector(radial(p.theta, radialV), -inward), tipA);
      stage.project(lanePoint(p, b, capV).addScaledVector(radialV, -inward), tipB);
      if (!(laneA.depth > 0 && laneB.depth > 0 && tipA.depth > 0 && tipB.depth > 0)) { continue; }
      const sx0 = Math.max(x0, Math.min(laneA.x, laneB.x, tipA.x, tipB.x));
      const sx1 = Math.min(x1, Math.max(laneA.x, laneB.x, tipA.x, tipB.x));
      if (sx1 < sx0) { continue; }
      // the lane and its tips at both ends of the stretch under the box (seen end on: their whole span)
      let lo0 = Infinity;
      let hi0 = -Infinity;
      let lo1 = Infinity;
      let hi1 = -Infinity;
      for (const [u, w] of [[laneA, laneB], [tipA, tipB]]) {
        const steep = Math.abs(w.x - u.x) < 1;
        const ya = steep ? Math.min(u.y, w.y) : yAt(u, w, sx0);
        const yb = steep ? Math.max(u.y, w.y) : yAt(u, w, sx1);
        lo0 = Math.min(lo0, ya); hi0 = Math.max(hi0, steep ? yb : ya);
        lo1 = Math.min(lo1, steep ? ya : yb); hi1 = Math.max(hi1, yb);
      }
      const below = lo0 - CAP_LANE_PX > y1 && lo1 - CAP_LANE_PX > y1;
      const above = hi0 + CAP_LANE_PX < y0 && hi1 + CAP_LANE_PX < y0;
      if (!below && !above) { return true; }
    }
    return false;
  }
  function snipPlace(info) {
    if (!(COMIC || ROAD) || !info.single) { return info.pos; } // the road's coins and marks are opaque too: its captions stand off them the same way
    const id = info.m.id;
    let v = snipPlaces.get(id);
    if (!v) { v = new THREE.Vector3(); snipPlaces.set(id, v); }
    stage.project(info.made, capAt);
    stage.project(capV.copy(info.made).add(camUpV), capNotch);
    const up = capAt.y - capNotch.y; // screen px a world unit up, at the memory's time
    stage.project(info.pos, capMem);
    if (capAt.visible && capMem.visible && up > 0.5) {
      const sz = labels.sizeOf("s:" + id);
      const w = sz && sz.w ? sz.w : 200;
      const h = sz && sz.h ? sz.h : 18;
      const reach = (4 * (w + CAP_SIDE_PX)) / Math.max(1e-3, stage.pxPerUnit(info.made)); // in time, before the exact tests on screen
      // the caption on screen: left of its point (its ink included)
      const x0 = capAt.x - CAP_SIDE_PX - w - CAP_TOP_PX;
      const x1 = capAt.x - CAP_SIDE_PX + CAP_BOTTOM_PX;
      // the band of own notches over that stretch, and the month tags below it
      let top = Math.min(capAt.y, capMem.y - CAP_NOTCH_PX);
      let bottom = Math.max(capAt.y, capMem.y + CAP_NOTCH_PX);
      for (const o of ribMem) {
        if (!o.single || Math.abs(o.made.x - info.made.x) > reach) { continue; }
        stage.project(o.pos, capNotch);
        if (capNotch.visible && capNotch.x > x0 - CAP_NOTCH_PX && capNotch.x < x1 + CAP_NOTCH_PX) {
          top = Math.min(top, capNotch.y - CAP_NOTCH_PX);
          bottom = Math.max(bottom, capNotch.y + CAP_NOTCH_PX);
        }
      }
      stage.project(capV.copy(info.made).addScaledVector(camUpV, -monthTagBelow(info.made)), capNotch);
      bottom = Math.max(bottom, capNotch.y + CAP_TAG_PX);
      const kept = snipSides.get(id);
      for (const side of kept ? [kept] : [1, -1]) {
        // the caption's middle on screen: its ink CAP_CLEAR_PX clear of the band
        const cy = side > 0 ? top - CAP_CLEAR_PX - CAP_BOTTOM_PX - h / 2 : bottom + CAP_CLEAR_PX + CAP_TOP_PX + h / 2;
        const y0 = cy - h / 2 - CAP_TOP_PX;
        const y1 = cy + h / 2 + CAP_BOTTOM_PX;
        const near = side > 0 ? capMem.y - y1 : y0 - capMem.y;
        if (near > CAP_NEAR_PX || capOnLanes(x0, x1, y0, y1, info.made.x - reach, info.made.x + reach)) { continue; }
        snipSides.set(id, side);
        return v.copy(info.made).addScaledVector(camUpV, (capAt.y - cy) / up);
      }
    }
    // no clear place: a point behind the camera, so the label layer leaves it hidden
    return v.copy(camera.position).sub(camera.getWorldDirection(capV));
  }
  function markOf(id) { const s = state.pickSlot(id); return s >= 0 ? { color: PALETTE.pick[s], text: String(s + 1) } : null; }
  // The spacing at the best view decides this, so zooming never switches layouts.
  function crowdedRoad() { return ROAD && (E.capping || !lay.all); }
  function updateLabels(T) {
    const fresh = state.lang !== labelLang;
    labelLang = state.lang;
    // The compact name fits the phone's column or the space above the Comic sun.
    const compact = isPhone() && (mb < 0.5 || COMIC || ISLES); // (the Cloud Isles: the whole plate would cover its road and the months on it)
    nowLabel.text = compact ? data.displayName(E.id) : countLabel(t, data.displayName(E.id), counts.own, counts.mem - counts.own);
    nowLabel.sub = compact && ISLES && mb >= 0.5 ? "" : sub; // (the date is under the view too)
    nowLabel.hue = E.pickCss || E.hueCss;
    nowLabel.mark = markOf(E.id);
    nowLabel.strong = selectedEntity() === E.id; // selected: a bolder name (the star itself lifts only slightly)
    nowLabel.body = mb >= 0.5 ? planetPos : null;
    placeLabels();
    labels.set("now", nowLabel);
    // On a crowded road let every visible figure compete for the space near it.
    // Other layouts keep at most LABEL_CAP candidates, the lit and the picks first.
    const dense = crowdedRoad();
    const phoneRows = dense && ISLES && isPhone() && mb >= 0.5;
    // Even a small figure on a sloping row can have room for its name
    // when zoomed in. The limit on full-size figures stays the same.
    const allRows = !isPhone() || phoneRows;
    let named = 0;
    for (const p of E.partnerOrder) {
      p.labelOn = p.visible && p.em >= BORN_NAMED && (allRows || p.phoneOn);
      if (p.labelOn) { named += 1; }
    }
    if (named > LABEL_CAP && !dense) {
      nameSeq.length = 0;
      for (const p of E.partnerOrder) {
        if (!p.labelOn) { continue; }
        p.nameRank = (p.lit ? 3e4 : 0) + (p.pickCol ? 2e4 : 0) + (p.face > 0.45 ? 1e4 : 0) - p.rank;
        nameSeq.push(p);
      }
      nameSeq.sort((a, b) => b.nameRank - a.nameRank);
      for (let k = LABEL_CAP; k < nameSeq.length; k++) { nameSeq[k].labelOn = false; }
    }
    for (const p of E.partnerOrder) {
      const key = "p:" + p.id;
      if (!p.labelOn) { if (labels.has(key)) { labels.remove(key); } continue; }
      // Shared memories break ties within each group without crossing into the next.
      const group = hoverHit?.id === p.id ? 980 : selectedEntity() === p.id ? 970 : p.lit ? 950 : 700;
      const priority = dense ? group + p.tieN / (data.memories.length + 1)
        : p.lit ? 950 : p.face > 0.45 || ISLES ? 700 - p.rank : 380 - p.rank;
      const along = phoneRows && p.labelAnchor === "column" ? p.labelPos
        : !dense && ISLES && mb >= 0.5 ? p.labelAlong : null;
      labels.set(key, {
        text: phoneRows ? data.displayName(p.id, TUBE_NAME_PHONE) : `${data.displayName(p.id, mb < 0.5 ? undefined : TUBE_NAME_MAX)} · ${p.tieN}`, sub: "",
        position: dense ? p.planet.object.position : p.labelPos, anchor: dense ? "lane" : p.labelAnchor, live: true,
        body: mb >= 0.5 && !dense ? p.planet.object.position : null,
        alt: mb < 0.5 || dense ? null : p.labelAlt, altAnchor: p.labelAltAnchor,
        along,
        fits: dense || (ISLES && mb >= 0.5) ? p.nameFits || (p.nameFits = (x, y, w, h, where) => nameFits(p, x, y, w, h, where)) : null,
        quiet: ISLES && focusSet.size > 0 && !p.lit,
        priority, kind: dense ? "upartner on-lane" : p.face > 0.45 || p.lit || ISLES ? "upartner" : "upartner u-minor",
        hue: p.pickCss || p.hueCss, mark: markOf(p.id), handlers: p.handlers, strong: selectedEntity() === p.id,
      });
    }
    // Snippets: the strongest current memories made in the last months. The SNIPPETS strongest, in
    // order (what a stable sort's first SNIPPETS would be), kept while the candidates are offered,
    // without a list or a sort of thousands of them each frame.
    let top = 0;
    const consider = (info, gain) => {
      const st = info.st;
      if (!st || st.status !== "current") { return; }
      // made by T, so its age is at least 0 and its weight at most this: no better than the SNIPPETS kept, it is left
      if (top === SNIPPETS && !(snipW[SNIPPETS - 1] < st.value * gain * (0.4 + 0.6 * 1))) { return; }
      const age = (T - info.m.created_at_ms) / DAY;
      const w = st.value * gain * (0.4 + 0.6 * Math.exp(-age / 200));
      let at = top;
      while (at > 0 && snipW[at - 1] < w) { at -= 1; }
      if (at >= SNIPPETS) { return; }
      for (let j = Math.min(top, SNIPPETS - 1); j > at; j--) { snipI[j] = snipI[j - 1]; snipW[j] = snipW[j - 1]; }
      snipI[at] = info;
      snipW[at] = w;
      top = Math.min(top + 1, SNIPPETS);
    };
    for (const info of ribMem) { if (info.single) { consider(info, 1.1); } }
    for (let k = 0; k < E.sharedLive; k++) { // (a memory not made by now has no stubs)
      const info = E.shared[k];
      if (!info.strandN) { continue; }
      let shown = false;
      // in the plane a shared memory's line only for a partner in focus (the lanes stay clear); in the
      // tube also for a named partner facing the camera
      for (const p of info.parts) { if (p.lit || (mb >= 0.5 && !focusSet.size && p.stubs && p.labelOn)) { shown = true; } }
      if (shown) { consider(info, 1); }
    }
    snips.length = 0;
    for (let k = 0; k < top; k++) { snips.push([snipI[k], snipW[k]]); snipI[k] = null; }
    snipShown.forEach((sid) => { if (!snips.some((s) => s[0].m.id === sid)) { labels.remove("s:" + sid); snipShown.delete(sid); snipSides.delete(sid); } });
    for (const [info, w] of snips) {
      const other = info.single ? E.id : info.others[0];
      labels.set("s:" + info.m.id, {
        text: snippetText(info.m.statement) + (info.m.photoBadge || ""), position: snipPlace(info), alt: (COMIC || ROAD) && info.single ? null : snipAlt(info), priority: 300 + w * 50, kind: "snippet", dot: false,
        hue: hues.css.get(other), anchor: (COMIC || ROAD) && info.single ? "left" : "right", handlers: handlersFor(info), live: true,
      });
      snipShown.add(info.m.id);
    }
    // Month and year labels just below the axis on screen, in the gap before the first lane
    // (narrow months, as on phones: quarters and years; narrower still: years). Down the axis they
    // sit at the lowest point of each month's rib, the nearer first: distance markers, thinned by depth.
    const phone = isPhone();
    const e = endOn();
    const camX = camera.position.x;
    const monthPx = stage.pxPerUnit(controls.target) * ((MONTH_MS / span) * LENGTH) * Math.cos(cam.yaw); // a month's width on screen at the trace
    for (const tick of tickList) {
      if (((phone || monthPx < 34) && !tick.quarter) || (monthPx * 3 < 40 && !tick.year)) { if (labels.has(tick.key)) { labels.remove(tick.key); } continue; }
      const future = tick.at > T;
      if (ISLES && future) { if (labels.has(tick.key)) { labels.remove(tick.key); } continue; } // the Cloud Isles skin: the road ends at now, and a sign ahead of it would hang in the open sky
      const depthRank = e > 0 ? Math.round(e * Math.min(40, Math.abs(tick.x - camX) / 4)) : 0;
      if (!labels.has(tick.key) || fresh || future !== tick.future || depthRank !== tick.depthRank) {
        tick.future = future;
        tick.depthRank = depthRank;
        labels.set(tick.key, {
          text: tick.year ? String(new Date(tick.at).getFullYear()) : formatDate(tick.at, "mon"), position: tick.labelPos, live: true,
          priority: (tick.year ? 480 : tick.quarter ? 460 : 450) - (future ? 15 : 0) - depthRank, // above snippets: time is always read
          kind: tick.year ? "uyear" : future ? "utick u-ahead" : "utick",
        });
      }
    }
  }
  /* A name must still read as its partner's. It may stand beside its figure or along its own lane
     (NAME_ALONG), never over another partner's lane, dashed rope or figure;
     above or under its figure only where that figure is also the nearest. Else it is left out: the lane still
     has its figure, and its name when pointed at. nameSeen: every lane and figure on screen, found once a
     frame, when the first name asks. */
  const nameSeen = [];
  let nameSeenN = -1; // -1: not found yet in this frame
  const nameEnd = {};
  function seeLanes() {
    nameSeenN = 0;
    const laneEnd = lastHeadX - 0.4;
    for (const p of E.partnerOrder) {
      if (!p.visible || !p.tieN || !Number.isFinite(p.x)) { continue; }
      const o = nameSeen[nameSeenN] || (nameSeen[nameSeenN] = { p: null, on: false, x0: 0, y0: 0, x1: 0, y1: 0, fx: 0, fy: 0, fw: 0, fh: 0 });
      nameSeenN += 1;
      o.p = p;
      const xa = p.tickX[0];
      const xb = Math.max(xa, p.trail ? Math.max(p.x, laneEnd) : p.x);
      stage.project(lanePoint(p, xa, tmpA), nameEnd);
      const da = nameEnd.depth;
      o.x0 = nameEnd.x; o.y0 = nameEnd.y;
      stage.project(lanePoint(p, xb, tmpA), nameEnd);
      const db = nameEnd.depth;
      o.x1 = nameEnd.x; o.y1 = nameEnd.y;
      o.on = da > 1 || db > 1;
      if (o.on && (da <= 1 || db <= 1)) { // it runs past the camera: the part before it
        stage.project(lanePoint(p, lerp(xa, xb, (1 - da) / (db - da)), tmpA), nameEnd);
        if (da <= 1) { o.x0 = nameEnd.x; o.y0 = nameEnd.y; } else { o.x1 = nameEnd.x; o.y1 = nameEnd.y; }
      }
      const at = p.planet.object.position;
      if (PIXEL || crowdedRoad()) {
        if (PIXEL) { pixelBoxes(stage, p.planet, at, p.planet.radius, figBox, null); }
        else { ISU.walkerBoxes(stage, at, p.planet.height, p.planet.radius, figBox, null); }
        o.fw = figBox.w; o.fh = figBox.w ? figBox.h : 0; o.fx = figBox.x; o.fy = figBox.y;
      } else {
        stage.project(at, nameEnd);
        o.fh = nameEnd.depth > 1 ? p.planet.top * stage.pxPerUnit(at) : 0;
        o.fw = 0.5 * o.fh; o.fx = nameEnd.x - 0.5 * o.fw; o.fy = nameEnd.y - o.fh;
      }
    }
  }
  // does the line of o cross the box x, y, w, h (grown by m)
  function lineOver(o, x, y, w, h, m) {
    if (!o.on || Math.max(o.x0, o.x1) < x - m || Math.min(o.x0, o.x1) > x + w + m
        || Math.max(o.y0, o.y1) < y - m || Math.min(o.y0, o.y1) > y + h + m) { return false; }
    let a = 0;
    let b = 1;
    for (const [from, to, lo, hi] of [[o.x0, o.x1, x - m, x + w + m], [o.y0, o.y1, y - m, y + h + m]]) {
      const d = to - from;
      if (Math.abs(d) < 1e-6) { if (from < lo || from > hi) { return false; } continue; }
      a = Math.max(a, Math.min((lo - from) / d, (hi - from) / d));
      b = Math.min(b, Math.max((lo - from) / d, (hi - from) / d));
    }
    return a <= b;
  }
  const offFigure = (o, x, y, w, h) => Math.hypot(Math.max(0, o.fx - x - w, x - o.fx - o.fw), Math.max(0, o.fy - y - h, y - o.fy - o.fh));
  function nameFits(p, x, y, w, h, where) {
    if (nameSeenN < 0) { seeLanes(); }
    const phoneEnd = ISLES && mb >= 0.5 && isPhone() && (where === "along" || where === "lane");
    let own = Infinity;
    let other = Infinity;
    for (let k = 0; k < nameSeenN; k++) {
      const o = nameSeen[k];
      if (o.p !== p && lineOver(o, x, y, w, h, 1)) { return false; }
      // The phone's short lens can stretch a step along a near lane. Bound it on screen too.
      if (o.p === p && phoneEnd && x - o.x1 > NAME_ALONG[0]) { return false; }
      if (!o.fh) { continue; }
      const d = offFigure(o, x, y, w, h);
      if (o.p === p) { own = d; } else { other = Math.min(other, d); }
    }
    if (where === "lane") { return own > 0 && own <= 100 && other > 0; }
    return other > 0 && (where === "own" || where === "side" || where === "along" || own < other);
  }
  function placeNames() { nameSeenN = -1; labels.update(stage); }

  // Where the labels sit for the camera and the mode (billboards: always upright). Both modes' places
  // are found and blended by mb (the anchors switch half way):
  // - 2D: every partner's name in a column just past "now" at its lane's height (the plane faces the
  //   camera, so the column is one world x for every lane; two staggered columns when the lanes are
  //   closer than a name's height); the subject's ahead of its planet (phones: at the column's head).
  // - 3D: on the outer side of the body: ahead of it along its lane seen from the side
  //   (bodies near "now" line their names up just past it), radially outward at its lane's mouth
  //   looking down the axis. In portrait the Cloud Isles leave room for names at the ends of
  //   the sloping rows. The other looks put the outer side first.
  // Cheap: vectors only; the label layer reads them live.
  let placeDirty = true;
  const offV = new THREE.Vector3();
  const altV = new THREE.Vector3();
  const camRightV = new THREE.Vector3();
  const camUpW = new THREE.Vector3();
  const colScr = {};
  const colWNow = [0, 0]; // the names' columns' widths as placed (placeLabels)
  let colMeasured = -1; // the label layer's measurements the columns were placed with
  const lxScr = {};
  const pos2 = new THREE.Vector3();
  const alt2 = new THREE.Vector3();
  // where (world x) a lane meets screen x X: a few secant steps from x0 (a lane is straight on screen)
  const axisLane = { r: 0, theta: 0 }; // the axis itself, as a lane (for the names' column)
  function laneXAtScreen(p, X, x0) {
    let xa = x0;
    let xb = x0 + 2;
    stage.project(lanePoint(p, xa, tmpA), lxScr);
    let fa = lxScr.x - X;
    for (let it = 0; it < 4; it++) {
      stage.project(lanePoint(p, xb, tmpA), lxScr);
      const fb = lxScr.x - X;
      if (lxScr.depth <= 0 || Math.abs(fb - fa) < 1e-4) { break; } // in front of the camera is enough: the column may start off screen
      const xn = xb - (fb * (xb - xa)) / (fb - fa);
      xa = xb; fa = fb; xb = xn;
      if (Math.abs(fb) < 0.3) { break; }
    }
    return xb;
  }
  function anchorFor(v) {
    const dx = v.dot(camRightV);
    const dy = v.dot(camUpW);
    if (Math.abs(dx) > Math.abs(dy) * 1.2) { return dx > 0 ? "right" : "left"; }
    return dy > 0 ? "above" : "below";
  }
  function placeLabels() {
    placeDirty = false;
    camUp(cam.roll, camUpV);
    camera.updateMatrixWorld();
    camRightV.setFromMatrixColumn(camera.matrixWorld, 0);
    camUpW.setFromMatrixColumn(camera.matrixWorld, 1);
    const e = endOn();
    const phone = isPhone();
    const flat = mb < 0.5;
    // (the Cloud Isles skin: the figure and its island grow with the zoom, so the name stands off them, whatever the turn)
    const rr = Math.max(Math.max(R, 0.4) * 1.3 + 0.35, ISLES ? Math.max(2.2 * isleU(), 0.3 * focal.top) / Math.max(0.5, Math.cos(cam.yaw)) : 0);
    // 2D: anchor the names to the frame, near where the best view puts "now".
    const colX = lastHeadX;
    stage.project(tmp.set(colX, 0, 0), colScr);
    const { width } = stage.size();
    const stag = lay.stagger;
    // The columns' widths: the layout's, or a name as it measured when wider (the layout may have had only
    // an estimate, and a font's emoji or a script can be wider than it); the widest stays clear of the
    // edge or the card by 2 px more than the label layer asks, for the column's rounding.
    colWNow[0] = lay.colW[0]; colWNow[1] = lay.colW[1];
    if (flat) {
      for (const p of E.partnerOrder) {
        if (!p.visible) { continue; }
        const j = stag && p.slotJ % 2 ? 1 : 0;
        colWNow[j] = Math.max(colWNow[j], labels.widthOf("p:" + p.id));
      }
    }
    const colsW = stag ? colWNow[0] + COL_GAP + colWNow[1] : Math.max(colWNow[0], colWNow[1]);
    const colPx = Math.min(width * (0.5 + nowAt() / 1.1) + 26 + (phone ? 0 : FILE2), width - cardShift.cover - colsW - 16);
    const ahead0 = colScr.depth > 0; // "now" may be off screen (a pan, a zoom): the column is still solved for
    const col1 = ahead0 ? laneXAtScreen(axisLane, colPx, colX) : colX;
    const col2 = ahead0 ? laneXAtScreen(axisLane, colPx + colWNow[0] + COL_GAP, colX) : colX; // past the first column's widest name
    // The subject's name. 2D: ahead of its planet at the axis's height (phones: at the head of the
    // column). 3D: ahead of it seen from the side (phones: left, or above in Comic so the trace
    // stays clear), below it looking down the axis.
    pos2.set(phone ? col1 : planetPos.x + rr, 0, 0);
    alt2.copy(planetPos).addScaledVector(camUpV, -rr);
    const side = e < 0.5;
    const comicPhone = COMIC && phone;
    focusLabelPos.copy(planetPos);
    if (comicPhone) { focusLabelPos.addScaledVector(camUpV, rr); }
    else if (side) { focusLabelPos.x += phone && !ISLES ? -rr : rr; }
    else { focusLabelPos.addScaledVector(camUpV, -rr); }
    focusLabelAlt.copy(planetPos).addScaledVector(camUpV, side || comicPhone ? -rr : rr);
    focusLabelPos.lerpVectors(pos2, focusLabelPos, mb);
    focusLabelAlt.lerpVectors(alt2, focusLabelAlt, mb);
    nowLabel.anchor = flat ? "right" : comicPhone ? "above" : side ? (phone && !ISLES ? "left" : "right") : "below";
    nowLabel.altAnchor = flat || side || comicPhone ? "below" : "above";
    nowLabel.along = ISLES || crowdedRoad() ? focusLabelAlong : null;
    if (nowLabel.along) { // where the frame (or the open card) ends before the name does, it stands left of its figure, over its road
      const sz = labels.sizeOf("now");
      stage.project(focusLabelPos, lxScr);
      let dir = 1;
      if (nowLabel.anchor === "right" && !(flat && phone) && lxScr.x + 14 + (sz && sz.w ? sz.w : 230) > width - cardShift.cover) {
        dir = -1; nowLabel.anchor = "left"; focusLabelPos.copy(planetPos); focusLabelPos.x -= rr;
      }
      const ppu = Math.max(1e-3, stage.pxPerUnit(planetPos));
      focusLabelAlong.copy(focusLabelPos);
      const top = ISLES ? focal.top : focal.radius;
      if (flat || side) { focusLabelAlong.x += (dir * (FOCUS_ALONG + top * ppu)) / (ppu * Math.max(0.4, Math.cos(cam.yaw))); }
      else { focusLabelAlong.addScaledVector(camRightV, (0.5 * (sz && sz.w ? sz.w : 230) + 1.4 * top * ppu + 60) / ppu); } // down the road: out beside its figure
    } else if (flat && !phone && cardShift.cover) {
      // The open card takes the room right of "now" (the pick held the view): the subject's name stands
      // left of its planet, over its own trace, and leaves the lanes' names their column (else it falls
      // below the planet, onto the names of the lanes nearest the axis).
      const sz = labels.sizeOf("now");
      stage.project(focusLabelPos, lxScr);
      if (lxScr.x + 14 + (sz && sz.w ? sz.w : 230) > width - cardShift.cover) {
        nowLabel.anchor = "left"; focusLabelPos.copy(planetPos); focusLabelPos.x -= rr;
      }
    }
    if (labels.has("now")) { labels.set("now", nowLabel); } // its side follows at once (a card opened without a rebuild)
    for (const p of E.partnerOrder) {
      if (!p.visible) { continue; }
      const out = Math.sin(p.theta - cam.roll) >= 0 ? 1 : -1;
      radial(p.theta, radialV);
      const d = (Number.isFinite(p.rad) ? p.rad : p.size) * 1.25 + 0.25;
      // 2D: in the column at its lane's height; its outer side as the second place
      lanePoint(p, stag && p.slotJ % 2 ? col2 : col1, pos2);
      alt2.copy(p.pos).addScaledVector(camUpV, out * d);
      // 3D: seen from the side, ahead of the body along its lane (toward the future, where nothing
      // else is drawn), the outer side as the second place; down the axis, radially outward
      offV.set(1 - e, 0, 0).addScaledVector(radialV, e);
      altV.copy(camUpV).multiplyScalar(out * (1 - e)).addScaledVector(radialV, e);
      if (altV.lengthSq() < 1e-6) { altV.copy(camUpV); }
      altV.normalize();
      if (offV.lengthSq() < 1e-6) { offV.copy(camUpV); }
      offV.normalize();
      // bodies near "now" stand in a column; their names line up just past it, each at its lane's
      // height (the free space ahead of now), so a name never has to cross a neighbouring body
      const gap = lastHeadX - p.pos.x;
      const ahead = lerp(d, Math.max(d, gap + Math.max(R, 0.5) + 0.6), 1 - smooth01(2, 10, gap));
      p.labelPos.copy(p.pos).addScaledVector(radialV, d * e);
      p.labelPos.x += ahead * (1 - e);
      // (the Cloud Isles skin: above is above the figure's head; nameFits)
      p.labelAlt.copy(p.pos).addScaledVector(altV, ISLES && out > 0 && p.planet ? Math.max(d, 1.12 * p.planet.top * (1 - e)) : d);
      let anchor3 = anchorFor(offV);
      let alt3 = anchorFor(altV);
      if (phone && ISLES && side) {
        // A close column along the ends of the sloping rows, past the rope for a held figure.
        lanePoint(p, (p.trail ? lastHeadX : p.x) + 0.5, p.labelPos);
        anchor3 = "column";
      } else if (phone && !ISLES) { // other looks have no room ahead of now on a portrait screen
        tmpA.copy(p.labelPos); p.labelPos.copy(p.labelAlt); p.labelAlt.copy(tmpA);
        [anchor3, alt3] = [alt3, anchor3];
      }
      p.labelPos.lerpVectors(pos2, p.labelPos, mb);
      p.labelAlt.lerpVectors(alt2, p.labelAlt, mb);
      if (ISLES) { // 3D: on along its own lane
        const px = 1 / Math.max(1e-3, stage.pxPerUnit(p.pos));
        const along = px / Math.max(0.4, Math.cos(cam.yaw));
        p.labelPos.x = lerp(p.labelPos.x, Math.min(p.labelPos.x, p.pos.x + NAME_ALONG[0] * along), mb); // (close up, a near row's room ahead is many px)
        p.labelAlong.copy(p.labelPos);
        p.labelAlong.x = Math.max(p.labelPos.x, Math.min((p.trail ? lastHeadX : p.x) + NAME_ALONG[0] * along, p.labelPos.x + NAME_ALONG[1] * along));
      }
      p.labelAnchor = flat ? "column" : anchor3;
      p.labelAltAnchor = flat ? (out > 0 ? "above" : "below") : alt3;
    }
    const rOut = MONTH_R + (E.outerR + 1.4 - MONTH_R) * e * e;
    capBelow = 0.95 + (rOut + 0.4 - 0.95) * e;
    for (const tick of tickList) {
      tick.labelPos.set(tick.x, 0, 0);
      tick.labelPos.addScaledVector(camUpV, -monthTagBelow(tick.labelPos));
    }
    for (const sid of snipShown) { const info = E.info.get(sid); if (info) { snipPlace(info); snipAlt(info); } }
  }

  /* The head: where "now" is ---------------------------------------------------------- */
  function placeHead(T) {
    const u = Math.max(0, Math.min(1, (T - E.startMs) / Math.max(1, data.range.to - E.startMs)));
    wake.setHead(u);
    wake.setOpacity(Math.max(0, Math.min(1, (T - E.firstMs) / (20 * DAY))));
    focal.object.position.copy(planetPos);
    current.setNow(timeX(T));
    const sel = selectedId();
    focal.setEmphasis(sel === E.id ? 1 : E.pickCol ? 0.7 : 0, E.pickCol);
    focal.setDim(notYet ? 0.7 : focusSet.size && !ISLES ? 0.3 : 0.1);
    placeDirty = true;
  }

  /* Selection ------------------------------------------------------------------------- */
  const selPoint = new THREE.Vector3();
  let selKey = "";
  let selInfo = null;
  // an entity's HUD label keeps off the other bodies where it can (the sun first: names keep off
  // it); called on a hover or selection change, not per frame
  function bodiesBut(planet) {
    const list = planet === focal ? [] : [{ position: focal.object.position, radius: focal.radius * 1.5 }];
    for (const p of E.partnerOrder) {
      if (p.visible && p.planet && p.planet !== planet) { list.push({ position: p.planet.object.position, radius: p.planet.radius * 1.3 }); }
    }
    return list.length ? list : null;
  }
  function showSelection() {
    const sel = state.selection;
    selInfo = null;
    if (!sel) { chosen.hide(); selKey = ""; return; }
    if (sel.kind === "entity") {
      const p = E.partners.get(sel.id);
      const planet = sel.id === E.id ? focal : (p && p.visible ? p.planet : null);
      if (!planet) { chosen.hide(); selKey = ""; return; }
      const key = `e|${sel.id}|${state.lang}|${E.id}`;
      chosen.track(planet.object.position);
      if (key === selKey) { return; }
      selKey = key;
      const e = data.entity(sel.id);
      chosen.show({ position: planet.object.position, radius: planet.radius, meta: `${t("card.entity")} · ${t("type." + e.type)}`, title: data.displayName(sel.id), avoid: bodiesBut(planet) });
      chosen.track(planet.object.position);
      return;
    }
    const info = E.info.get(sel.id);
    const st = strengthOf(sel.id);
    if (!info || !st) { chosen.hide(); selKey = ""; return; }
    selInfo = info;
    selPoint.copy(info.pos);
    const key = `m|${sel.id}|${st.status}|${state.lang}|${E.id}`;
    if (key === selKey) { return; }
    selKey = key;
    chosen.show({ position: selPoint, radius: 0, meta: memoryMeta(info.m.id), title: info.m.statement, sub: ownerLine(info), avoid: avoidPlanet });
    chosen.track(selPoint);
  }
  function ownerLine(info) {
    if (info.single) { return t("memory.of", { names: data.displayName(E.id) }); }
    const names = [E.id, ...info.others].map((x) => data.displayName(x)).join(info.others.length === 1 ? " ↔ " : " · ");
    if (info.others.length > 1) { return `${t("memory.of", { names })} · ${formatDate(info.m.created_at_ms, info.m.granularity || "day")}`; }
    const p = E.partners.get(info.others[0]);
    return `${t("bundle.title", { names, n: p.tieN })} · ${formatDate(info.m.created_at_ms, info.m.granularity || "day")}`;
  }

  /* Camera ------------------------------------------------------------------------------- *
     One pose (roll round the axis, yaw along it, distance, lens) and the mode blend mb. The best
     views: 2D looks straight at the plane (roll ROLL0, yaw 0, FOV_FLAT) framing the entity's whole
     history and every lane; 3D is the 3/4 view of the tube (ROLL0, YAW0, FOV 26°,
     WINDOW_MONTHS up to now). The target always follows "now" (desiredFor); a glide eases the pose,
     the blend and an offset of the target (a pan, a focus) together. */
  const follow = new THREE.Vector3();
  const desired = new THREE.Vector3();
  const stepV = new THREE.Vector3();
  const tmpA = new THREE.Vector3();
  const tmpU = new THREE.Vector3();
  let glide = null;
  let lastInput = performance.now();
  let atBest = true; // the camera is at its mode's best view (a resize keeps it there)
  const easeInOut = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  const easeOut = (k) => 1 - Math.pow(1 - k, 4);
  const tanHalfOf = (fov) => Math.tan(THREE.MathUtils.degToRad(fov) / 2);
  const aspectNow = () => { const { width, height } = stage.size(); return width / Math.max(1, height); };
  // 2D frames the entity's whole history (to the layout's time: the frame never breathes as time
  // plays) left of "now", and the names' column right of it
  const historyMonths = () => (E && Number.isFinite(lay.T) ? Math.max(HISTORY_MIN, (lay.T - E.firstMs) / MONTH_MS + 0.6) : 15);
  const flatWindowUnits = () => ((historyMonths() / (0.55 + nowAt())) * MONTH_MS / span) * LENGTH;
  const tubeWindowUnits = () => ((isPhone() ? WINDOW_MONTHS_PHONE : WINDOW_MONTHS) * MONTH_MS / span) * LENGTH;
  const tubeFov = () => (isPhone() ? FOV_PHONE : FOV);
  function flatDistance() { return (flatWindowUnits() * 0.5) / (tanHalfOf(FOV_FLAT) * aspectNow()) * 1.1; }
  function tubeDistance() {
    const tanHalf = tanHalfOf(tubeFov());
    // phones look down the tube from just beyond its near end ("now"): the near lanes fill the
    // portrait height and the months recede to the left (M6)
    if (isPhone()) { return 7.5 / (tanHalf * 0.9) + tubeWindowUnits() * 0.75 * Math.sin(yaw0()); }
    // the window of months spans the width (a long lens: little foreshortening, M5)
    return (tubeWindowUnits() * 0.5 * Math.cos(YAW0)) / (tanHalf * aspectNow()) * 1.1;
  }
  function bestPose(m) {
    return m === "3d"
      ? { roll: ROLL0, yaw: yaw0(), dist: tubeDistance(), fov: tubeFov(), mb: 1 }
      : { roll: ROLL0, yaw: 0, dist: flatDistance(), fov: FOV_FLAT, mb: 0 };
  }
  function setReach() { controls.maxDistance = Math.max(420, flatDistance() * 1.8, tubeDistance() * 2.8); } // the intro starts far back
  const cardShift = { cover: 0, y: 0, dirty: true };
  const panels = panelOffset(stage, state, (id) => {
    if (id === E.id) { return focal.object.position; }
    const p = E.partners.get(id);
    return p && p.visible && p.planet ? p.planet.object.position : null;
  });
  const cardPanel = document.getElementById("card-panel");
  if (cardPanel) { cardPanel.setAttribute("data-label-avoid", ""); } // labels flip or hide beside the open card (m10)
  function measureCard() {
    cardShift.dirty = false;
    const space = panelSpace(container, state.selection);
    const { width } = stage.size();
    cardShift.cover = width - space.right;
    cardShift.y = space.lift;
    tele.classList.toggle("is-covered", cardShift.y > 0);
    // In the plane, leave room for the names beyond "now" where the pick allows.
    let shift = (cardShift.cover - space.left) / 2;
    if (cardShift.cover && mode === "2d") {
      const ppu = stage.pxPerUnit(controls.target) / camera.zoom;
      shift = Math.max(shift, width / 2 + flatWindowUnits() * nowAt() * ppu + roomPx() - space.right);
    }
    panels.aim(space, shift);
    placeDirty = true;
  }
  const camRight = new THREE.Vector3();
  const camUpM = new THREE.Vector3();
  // Where the target belongs for a pose and blend m. 2D: "now" nowAt() right of the frame's centre,
  // the axis at the middle of the lanes' stack. 3D: "now" toward the right of the frame; looking down
  // the axis the target glides to the end the camera looks from ("now", or the first tie), so the
  // tunnel opens from there.
  function desiredFor(roll, yaw, m, out) {
    const nowX = timeX(state.time);
    const x2 = nowX - flatWindowUnits() * nowAt();
    const side = nowX - tubeLead();
    const e = endOnAt(yaw);
    const endX = yaw >= 0 ? nowX : timeX(Math.max(data.range.from, E ? E.firstMs : data.range.from));
    out.set(lerp(x2, side + (endX - side) * e, m), 0, 0);
    if (lay.axisPx) { out.addScaledVector(camUp(roll, tmpU), (-lay.axisPx / lay.ppu) * (1 - m)); }
    const lift = lay.free ? Math.max(0, cardShift.y - lay.axisPx) : cardShift.y; // (a narrow phone: the axis is above the middle already, placeCamera)
    if (lift) {
      camUpM.setFromMatrixColumn(camera.matrixWorld, 1);
      out.addScaledVector(camUpM, -lift / stage.pxPerUnit(controls.target));
    }
    return out;
  }
  // Glide to a pose {roll, yaw, dist, fov, mb}: the target follows desiredFor at every step, plus an
  // offset that eases from the camera's own (a pan, a zoom's target) to offEnd (none: the view itself).
  function glideTo(pose, ms, ease = easeInOut, offEnd = null, kind = "") {
    cam.vRoll = 0; cam.vYaw = 0;
    desiredFor(cam.roll, cam.yaw, mb, desired);
    let to = pose.roll; // the shorter way round the tube
    while (to - cam.roll > Math.PI) { to -= 2 * Math.PI; }
    while (cam.roll - to > Math.PI) { to += 2 * Math.PI; }
    const g = {
      roll0: cam.roll, roll1: to, yaw0: cam.yaw, yaw1: pose.yaw, dist0: cam.dist, dist1: pose.dist, fov0: cam.fov, fov1: pose.fov,
      mb0: mb, mb1: pose.mb, off0: controls.target.clone().sub(desired), off1: offEnd ? offEnd.clone() : new THREE.Vector3(),
      t: 0, ms, ease, kind,
    };
    glide = g;
    if (stage.reducedMotion || ms <= 0) { stepGlide(1); }
  }
  function stepGlide(dtMs) {
    const g = glide;
    g.t = Math.min(1, g.t + dtMs / g.ms);
    const e = g.t >= 1 ? 1 : g.ease(g.t);
    cam.roll = lerp(g.roll0, g.roll1, e);
    cam.yaw = lerp(g.yaw0, g.yaw1, e);
    // the lens and the distance change together so the frame's size eases evenly (a switch narrows or
    // widens the lens while the camera backs off or comes in: a dolly zoom, never a lurch)
    cam.fov = lerp(g.fov0, g.fov1, e);
    cam.dist = lerp(g.dist0 * tanHalfOf(g.fov0), g.dist1 * tanHalfOf(g.fov1), e) / tanHalfOf(cam.fov);
    mb = lerp(g.mb0, g.mb1, e);
    desiredFor(cam.roll, cam.yaw, mb, desired);
    controls.target.copy(desired).addScaledVector(g.off0, 1 - e).addScaledVector(g.off1, e);
    follow.copy(desired);
    if (g.t >= 1) { glide = null; }
    placeCamera();
  }
  // The camera's up is always the tangent of its turn round the axis (camUp: perpendicular to the
  // axis and to the view), never world-up, so nothing flips when it looks straight down the axis.
  // Looking down the axis the camera comes in (endK): the tunnel fills the frame however far the
  // side view had to stand back to fit its months. cam.dist stays the user's distance (zoom).
  function endK() {
    const fit = ((E ? E.outerR : 8) * 0.75 + 3) / (tanHalfOf(camera.fov) * 0.85);
    return Math.max(0.25, Math.min(1, fit / Math.max(1, tubeDistance())));
  }
  function placeCamera() {
    camDir(cam.roll, cam.yaw, camDirV);
    cam.k = 1 + (endK() - 1) * endOn();
    const d = cam.dist * cam.k;
    camera.position.copy(controls.target).addScaledVector(camDirV, d);
    camUp(cam.roll, camera.up);
    camera.lookAt(controls.target);
    // the lens of the pose; near and far follow the distance (the 2D view stands far back behind its narrow lens)
    const near = Math.max(0.05, Math.min(12, d * 0.004));
    const far = Math.max(4000, d + 2600);
    if (camera.fov !== cam.fov || Math.abs(camera.near / near - 1) > 0.05 || camera.far < d + 1500) {
      camera.fov = cam.fov; camera.near = near; camera.far = far;
      camera.updateProjectionMatrix();
    }
  }
  // "Best view" (the button, Home, Esc, a double-click on empty space): glide to the mode's best view,
  // eased, from wherever the camera is (a pan, a zoom, a turn, the tunnel). 2D lays the lanes out for
  // the current time first (they glide to their new lines).
  // More partners than LANE_CAP: the lanes shown are packed again in their order, in the plane and
  // in the tube (they glide there).
  function relayFlat() {
    if (!E) { return; }
    const slotsMoved = E.capping && assignSlots(true);
    if (slotsMoved) { layoutTube(E.partnerOrder); }
    if (slotsMoved || lay.T !== state.time) { lay.T = state.time; layoutFlat(E.partnerOrder); dirtyStructure = true; placeDirty = true; sepT = NaN; setReach(); }
  }
  // The sky: each mode's best view sees what the reference camera sees (the orientation follows the blend mb), and
  // the further the camera turns from that best view, the fainter the nebula (SKY_TURNED).
  const skyQ = { q2: new THREE.Quaternion(), q3: new THREE.Quaternion(), q: new THREE.Quaternion(), key: "" };
  const skyD2 = new THREE.Vector3();
  const skyD3 = new THREE.Vector3();
  const skyUp = new THREE.Vector3();
  const skyNow = new THREE.Vector3();
  const skyBest = new THREE.Vector3();
  function skyFrame() {
    const y3 = yaw0();
    const key = `${y3}|${mb}`;
    if (key !== skyQ.key) {
      skyQ.key = key;
      camUp(ROLL0, skyUp);
      skyTurn(A_VIEW, THREE.Object3D.DEFAULT_UP, camDir(ROLL0, 0, skyD2), skyUp, skyQ.q2);
      skyTurn(A_VIEW, THREE.Object3D.DEFAULT_UP, camDir(ROLL0, y3, skyD3), skyUp, skyQ.q3);
      sky.setOrientation(skyQ.q.slerpQuaternions(skyQ.q2, skyQ.q3, mb));
    }
    const best = skyBest.lerpVectors(skyD2, skyD3, mb).normalize();
    const off = Math.acos(Math.min(1, Math.max(-1, best.dot(camDir(cam.roll, cam.yaw, skyNow)))));
    const k = 1 - (1 - SKY_TURNED) * THREE.MathUtils.smoothstep(off, 0.3, 0.9);
    sky.setGain(SKY_GAIN * k);
    sky.setCloudGain(SKY_CLOUDS * k);
  }
  function resetCamera(ms = 1100) {
    relayFlat();
    glideTo(bestPose(mode), ms, easeInOut, null, "best");
    atBest = true;
  }
  // The live switch: the lanes glide between the plane and the tube while the camera turns and the
  // lens widens (to 3D) or narrows (to 2D), to the new mode's best view.
  function setMode(m) {
    if (m === mode) { return; }
    mode = m;
    cardShift.dirty = true;
    labelControls();
    relayFlat();
    glideTo(bestPose(mode), MODE_MS, easeInOut, null, "mode");
    atBest = true;
  }
  function intro() {
    const pose = bestPose(mode);
    cam.roll = pose.roll; cam.yaw = pose.yaw; cam.dist = pose.dist; cam.fov = pose.fov;
    desiredFor(cam.roll, cam.yaw, mb, desired);
    follow.copy(desired);
    controls.target.copy(desired);
    if (state.options.intro === false || stage.reducedMotion) { placeCamera(); return; }
    if (mode === "3d") { // from far behind the past end, sweeping round to the 3/4 view
      controls.target.add(tmpA.set(-LENGTH * 0.3, 0, 0));
      cam.roll = ROLL0 - 0.9; cam.yaw = 1.0; cam.dist = pose.dist * 2.6;
      placeCamera();
      glideTo(pose, 3400, easeOut, null, "best");
      return;
    }
    controls.target.add(tmpA.set(-LENGTH * 0.12, 0, 0)); // 2D: settling onto the plane from a little further out
    cam.dist = pose.dist * 1.7;
    placeCamera();
    glideTo(pose, 2800, easeOut, null, "best");
  }
  // Arriving from the Memory web: a shorter fly-in to the entity's best view.
  function arrive() {
    relayFlat();
    const pose = bestPose(mode);
    desiredFor(pose.roll, pose.yaw, mb, desired);
    follow.copy(desired);
    if (stage.reducedMotion) { glideTo(pose, 0); return; }
    if (mode === "3d") {
      controls.target.copy(desired).add(tmpA.set(-LENGTH * 0.06, 0, 0));
      cam.roll = ROLL0 - 0.35; cam.yaw = pose.yaw + 0.3; cam.dist = pose.dist * 1.7; cam.fov = pose.fov;
    } else {
      controls.target.copy(desired).add(tmpA.set(-LENGTH * 0.04, 0, 0));
      cam.roll = pose.roll; cam.yaw = pose.yaw; cam.dist = pose.dist * 1.4; cam.fov = pose.fov;
    }
    placeCamera();
    glideTo(pose, 700, easeOut, null, "best");
    // shown from a hidden view, the stage still has its hidden size here: the start is kept as a
    // share of the best distance, so the first real frame (a resize) scales it with the best view
    glide.fromBest = true;
    atBest = true;
  }
  // input stops the intro or the fly-in where it is (never the switch: the lanes must reach a mode)
  function cancelGlide() { if (glide && glide.ease === easeOut && glide.kind !== "mode") { glide = null; } }

  // Dragging. 2D: the plane follows the pointer (a pan; the trace keeps following "now"). 3D: across
  // the axis on screen turns the tube round it; along it, the tilt (free, up to looking straight down
  // the axis). Near end-on the axis shrinks to a point on screen, so the last reliable direction of
  // it is kept: the same gesture keeps the same meaning.
  const drag = { id: -1, x: 0, y: 0, at: 0, ax: 1, ay: 0 };
  const pointers = new Set();
  const scrA = {};
  const scrB = {};
  function onDown(ev) {
    if (ev.target && ev.target.closest && ev.target.closest("button")) { return; }
    pointers.add(ev.pointerId);
    lastInput = performance.now();
    cam.idleK = 0;
    if (glide && glide.kind === "mode") { drag.id = -1; return; } // the switch runs to its end
    cancelGlide();
    if (pointers.size === 1 && (ev.pointerType !== "mouse" || ev.button === 0)) {
      drag.id = ev.pointerId; drag.x = ev.clientX; drag.y = ev.clientY; drag.at = performance.now();
      if (glide) { glide = null; }
      cam.vRoll = 0; cam.vYaw = 0;
    } else { drag.id = -1; }
  }
  function onMove(ev) {
    if (ev.pointerId !== drag.id) { return; }
    const dx = ev.clientX - drag.x;
    const dy = ev.clientY - drag.y;
    const nowT = performance.now();
    const dt = Math.max(1, nowT - drag.at) / 1000;
    drag.x = ev.clientX; drag.y = ev.clientY; drag.at = nowT;
    lastInput = nowT;
    if (dx || dy) { atBest = false; }
    if (mode === "2d") {
      const ppu = stage.pxPerUnit(controls.target);
      camRight.setFromMatrixColumn(camera.matrixWorld, 0);
      camUpM.setFromMatrixColumn(camera.matrixWorld, 1);
      controls.target.addScaledVector(camRight, -dx / ppu).addScaledVector(camUpM, dy / ppu);
      return;
    }
    // the time axis on screen, at the target
    stage.project(controls.target, scrA);
    stage.project(tmpA.set(controls.target.x + 10, controls.target.y, controls.target.z), scrB);
    let ax = scrB.x - scrA.x;
    let ay = scrB.y - scrA.y;
    const len = Math.hypot(ax, ay);
    if (len > 14) { ax /= len; ay /= len; drag.ax = ax; drag.ay = ay; } else { ax = drag.ax; ay = drag.ay; }
    const across = dx * -ay + dy * ax; // + : down across the axis (the near side of the tube goes down)
    const along = dx * ax + dy * ay;   // + : toward "now"
    const dRoll = across * ROLL_PER_PX;
    const dYaw = -along * YAW_PER_PX;
    cam.roll += dRoll;
    cam.yaw = Math.max(-YAW_LIM, Math.min(YAW_LIM, cam.yaw + dYaw));
    const k = 0.35;
    cam.vRoll = cam.vRoll * (1 - k) + (dRoll / dt) * k;
    cam.vYaw = cam.vYaw * (1 - k) + (dYaw / dt) * k;
  }
  function onUp(ev) {
    pointers.delete(ev.pointerId);
    if (ev.pointerId === drag.id) {
      drag.id = -1;
      if (performance.now() - drag.at > 90 || stage.reducedMotion) { cam.vRoll = 0; cam.vYaw = 0; } // it stopped before letting go
    }
  }
  function onWheel() { lastInput = performance.now(); cam.idleK = 0; atBest = false; cancelGlide(); }
  // on the view, not only the canvas: a drag that starts on a name (labels answer the pointer)
  // still turns the tube (or pans the plane)
  container.addEventListener("pointerdown", onDown);
  container.addEventListener("pointermove", onMove);
  container.addEventListener("pointerup", onUp);
  container.addEventListener("pointercancel", onUp);
  stage.canvas.addEventListener("wheel", onWheel, { passive: true });

  function moveCamera(dt) {
    // the zoom (OrbitControls' dolly) is the only thing that changes the distance outside here
    cam.dist = camera.position.distanceTo(controls.target) / cam.k || cam.dist;
    if (glide) { stepGlide(dt * 1000); return; }
    desiredFor(cam.roll, cam.yaw, mb, desired);
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 5.5);
    stepV.subVectors(desired, follow).multiplyScalar(k);
    if (stepV.lengthSq() > 1e-12) { follow.add(stepV); controls.target.add(stepV); }
    if (mode === "3d" && drag.id < 0 && !stage.reducedMotion) {
      // after letting go: the turn glides on and settles
      if (Math.abs(cam.vRoll) > 1e-4 || Math.abs(cam.vYaw) > 1e-4) {
        cam.roll += cam.vRoll * dt;
        cam.yaw = Math.max(-YAW_LIM, Math.min(YAW_LIM, cam.yaw + cam.vYaw * dt));
        const decay = Math.exp(-dt * 4.5);
        cam.vRoll *= decay; cam.vYaw *= decay;
      }
      // a very slow sway round the tube after a long idle, eased in; any input stops it where it is
      const now = performance.now();
      if (now - lastInput > IDLE_MS && state.view === "universe") {
        if (cam.idleK === 0) { cam.idleAt = now; }
        cam.idleK = Math.min(1, cam.idleK + dt / 6);
        cam.roll += dt * cam.idleK * IDLE_SPEED * Math.sin((2 * Math.PI * (now - cam.idleAt)) / IDLE_PERIOD);
      }
    }
    placeCamera();
  }

  /* Telemetry ------------------------------------------------------------------------- */
  let teleDirty = true;
  const teleLast = { t: "", scale: "", mem: "", ties: "" };
  function setText(node, key, text) { if (teleLast[key] !== text) { node.textContent = text; teleLast[key] = text; } }
  function updateHud() {
    const ppu = stage.pxPerUnit(planetPos);
    const days = (100 / Math.max(ppu, 1e-6)) * (span / LENGTH) / DAY;
    setText(teleScale, "scale", t("universe.hud.scale", { d: days < 10 ? days.toFixed(1) : String(Math.round(days)) }));
    if (teleDirty) {
      teleDirty = false;
      const d = new Date(state.time);
      setText(teleT, "t", `T ${d.getFullYear()}.${pad2(d.getMonth() + 1)}.${pad2(d.getDate())}`);
      setText(teleMem, "mem", t("universe.hud.mem", { n: counts.mem, c: counts.current, p: counts.past, o: counts.outdated }));
      setText(teleTies, "ties", t("universe.hud.ties", { t: counts.ties, w: counts.words + counts.undated }));
    }
  }

  /* Frame ----------------------------------------------------------------------------- */
  let dirtyStructure = true;
  let snapPartners = true;
  let shownT = NaN; // the time the partners shown were last chosen for (rebuild), and when
  let shownAt = -Infinity;
  const PLAY_SLACK_S = 0.05; // a step forward longer than Play makes in the time since, by more than this, is a jump
  let lastT = NaN;
  let lastW = 0;
  let lastH = 0;
  let labelRoll = NaN;
  let labelYaw = NaN;
  let labelDist = NaN;
  const labelAt = new THREE.Vector3(NaN, NaN, NaN); // the target the labels were placed for (a 2D pan moves only the target)
  let laidMb = NaN;
  const hoverPoint = new THREE.Vector3();
  const tipVecs = Array.from({ length: MAX_TIPS }, () => new THREE.Vector3());
  const tipSpec = { position: null, size: 18, color: tipColor, alpha: 1 };
  const userPos = new THREE.Vector3();
  const pickPlanets = [];
  const pickIds = [];
  labels.setBodies(pickPlanets); // labels never sit on a planet (and snippets would catch its pointer)
  const ROLL_STEP = 0.02;        // the lanes' looks follow the turn and tilt in steps this small
  const pose = { roll: NaN, yaw: NaN, dist: NaN, x: NaN, movedAt: 0, sepRoll: NaN, sepYaw: NaN, sepDist: NaN, sepX: NaN };

  /* The pixel road while time plays: a character walks on with time, never trailing behind it. A new
     shared memory after a long gap puts its place far ahead: it runs there along its lane in RUN_S
     (p.behind: the way still to go), never set there in one frame. True while it runs. */
  const RUN_S = 0.4;
  let headWas = NaN; // the now line's x a frame ago
  function walkWithTime(p, dt, stride) {
    const on = p.tx0 - p.walked;
    p.walked = p.tx0;
    if (state.playing && !p.parted && p.em >= 1 && on > 0) {
      if (on > stride) { p.behind += on; p.runFrom = p.behind; p.runS = 0; } else { p.x += on; }
    }
    if (!(p.behind > 0)) { return false; }
    p.runS += dt;
    const left = p.runS >= RUN_S ? 0 : p.runFrom * (1 - smooth01(0, RUN_S, p.runS));
    p.x += p.behind - left;
    p.behind = left;
    return true;
  }

  stage.onFrame((dt) => {
    frameN += 1;
    const T = state.time;
    const size = stage.size();
    if (size.width !== lastW || size.height !== lastH) {
      const resized = lastW > 0;
      lastW = size.width; lastH = size.height; cardShift.dirty = true;
      // both places of every lane belong to this frame: lay them out again, and stay at the best view
      // if the camera was there (a glide under way aims at this frame's best view)
      layoutTube(E.partnerOrder, ROAD); // (the road: its rows are measured for the frame)
      layoutFlat(E.partnerOrder);
      // the bodies' sizes (px in the plane) belong to this frame too, at once: placeLane runs only
      // while a lane glides, and a lane whose place did not move would keep the size of the last
      // frame (a hidden view's stage is resized to its empty section, so that size was huge)
      E.partnerOrder.forEach(placeLane);
      setReach();
      dirtyStructure = true; placeDirty = true; sepT = NaN;
      if (glide && glide.kind) {
        const b = bestPose(mode);
        if (glide.fromBest && glide.dist1 > 0) { glide.dist0 *= b.dist / glide.dist1; } // the fly-in's start: the same share of the new best view
        glide.dist1 = b.dist; glide.fov1 = b.fov; glide.yaw1 = b.yaw;
      }
      else if (atBest || !resized) { resetCamera(0); } // the first frame's real size, or a resize at the best view
      else { cam.fov = bestPose(mode).fov; } // a phone turned: its lens
    }
    if (T !== lastT) {
      if (hoverHit && hoverHit.kind !== "entity") { setHover(null); }
      dirtyStructure = true;
      lastT = T;
    }
    moveCamera(dt);
    skyFrame();
    if (ROAD) { standIsles(); }
    marks.setRoll(cam.roll);
    // the camera at rest (150 ms) after moving: bodies apart again for this view (M3)
    const nowMs = performance.now();
    if (cam.roll !== pose.roll || cam.yaw !== pose.yaw || Math.abs(cam.dist - pose.dist) > 1e-3 || controls.target.x !== pose.x) {
      pose.roll = cam.roll; pose.yaw = cam.yaw; pose.dist = cam.dist; pose.x = controls.target.x; pose.movedAt = nowMs;
    } else if (nowMs - pose.movedAt > 150 && (pose.sepRoll !== pose.roll || pose.sepYaw !== pose.yaw || pose.sepDist !== pose.dist || pose.sepX !== pose.x)) {
      pose.sepRoll = pose.roll; pose.sepYaw = pose.yaw; pose.sepDist = pose.dist; pose.sepX = pose.x;
      separateBodies();
      for (const p of E.partnerOrder) { if (p.visible && Number.isFinite(p.tx0)) { p.tx = standX(p); p.radT = p.size * p.shrink; } }
      if (stage.reducedMotion) { dirtyStructure = true; snapPartners = true; }
    }
    // the lanes between the plane and the tube (the switch), and to new lines in the plane (a new layout)
    let gliding = false;
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 3);
    for (const p of E.partnerOrder) {
      if (Math.abs(p.h2T - p.h2) >= 0.002) { p.h2 += (p.h2T - p.h2) * k; gliding = true; if (mb === laidMb) { placeLane(p); } }
      if (Math.abs(p.r3T - p.r3) >= 0.002 || Math.abs(p.th3T - p.th3) >= 0.0005) { // a new place on its arm (the lanes shown changed)
        p.r3 += (p.r3T - p.r3) * k; p.th3 += (p.th3T - p.th3) * k; gliding = true; if (mb === laidMb) { placeLane(p); }
      }
    }
    if (mb !== laidMb) { laidMb = mb; E.partnerOrder.forEach(placeLane); gliding = true; placeDirty = true; }
    // partners glide to their newest tie as time moves (and aside, when the view changes)
    let bodiesGliding = false;
    const stride = 2 * Math.max(0, lastHeadX - headWas || 0) + roadPx(8, 0.4); // (walkWithTime: a longer step is a run)
    headWas = lastHeadX;
    for (const p of E.partnerOrder) {
      if (!p.visible || !Number.isFinite(p.tx)) { continue; }
      if (ROAD && walkWithTime(p, dt, stride)) { bodiesGliding = true; }
      const to = p.tx - p.behind; // (a step aside from a neighbour glides)
      if (Math.abs(to - p.x) >= 0.01) { p.x += (to - p.x) * k; bodiesGliding = true; }
      if (ROAD && Math.abs((p.parted ? 1 : 0) - p.partK) >= 0.005) { p.partK += ((p.parted ? 1 : 0) - p.partK) * k; bodiesGliding = true; } // its signpost (roadExtras) comes up as they part, or goes
      if (Math.abs(p.radT - p.rad) >= 0.004) { p.rad += (p.radT - p.rad) * k; bodiesGliding = true; }
      if (p.em < 1) { p.em = p.em > 0.998 ? 1 : p.em + (1 - p.em) * k; bodiesGliding = true; } // rising (placePartners)
    }
    if (ROAD && (dirtyStructure || revealing || gliding || bodiesGliding || pose.movedAt === nowMs)) { ptr.stale = true; } // (keepHover)
    if (dirtyStructure || revealing || gliding) {
      rebuild(T);
      dirtyStructure = false;
    } else if (bodiesGliding) {
      // only bodies glide along their lanes (aside after the camera came to rest, or to a newer
      // tie): the time, the focus and the memories' looks are as last built, so the bodies, the
      // lanes with their stubs and the names are placed again; the ribs and the words stay
      placePartners();
      buildLanes(T, performance.now());
      setMarks(T);
      updateLabels(T);
      showSelection();
    } else if (Math.abs(cam.roll - builtRoll) > ROLL_STEP || Math.abs(cam.yaw - builtYaw) > ROLL_STEP || Math.abs(cam.dist / builtDist - 1) > 0.04) {
      // the tube turned or tilted (or the view zoomed): re-light the lanes for their new facing (and
      // crowding), open or close the tunnel's ribs, and show or hide the partners' labels
      const now = performance.now();
      buildLanes(T, now);
      if (Math.abs(endOn() - marksE) > 0.01) { setMarks(T); }
      updateLabels(T);
    }
    if (ISLES && marksDue && marksSeen !== frameN) { buildMarks(T, isleU(), focusSet.size > 0, true); } // the Cloud Isles skin: the time stopped, the planks catch up
    if (drag.id < 0 && !glide && cardShift.dirty) { measureCard(); }
    // The narrow phone's axis rises in 3D too (the plane has its share in desiredFor).
    const slide = drag.id >= 0 ? 0 : stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 5.5);
    if (panels.apply(slide, lay.free ? lay.axisPx * mb : 0)) { placeDirty = true; }
    if (placeDirty || cam.roll !== labelRoll || cam.yaw !== labelYaw || cam.dist !== labelDist || !controls.target.equals(labelAt)) {
      placeLabels(); labelRoll = cam.roll; labelYaw = cam.yaw; labelDist = cam.dist; labelAt.copy(controls.target);
    }
    current.setFocus(camera.position.distanceTo(planetPos));
    // Bloom eases off as the camera closes in on the user's star: the frame never whites out.
    let starDist = Infinity;
    if (E.id === "user") { starDist = camera.position.distanceTo(planetPos); }
    else { const u = E.partners.get("user"); if (u && u.visible) { userPos.copy(u.pos); starDist = camera.position.distanceTo(userPos); } }
    stage.bloom.strength = BLOOM * (0.45 + 0.55 * smooth01(5, 30, starDist));
    for (let i = 0; i < tipIdx.length; i++) {
      tipSpec.position = ribs.pointOn(tipIdx[i], 1, tipVecs[i]);
      tips.set(i, tipSpec);
    }
    tips.setCount(tipIdx.length);
    if (tipIdx.length) { tips.commit(); }
    if (selInfo) { selPoint.copy(selInfo.pos); }
    placeNames();
    if (labels.measured !== colMeasured) { colMeasured = labels.measured; if (mb < 0.5) { placeDirty = true; } } // a name measured: its column follows
    hover.update(stage, panels.space);
    chosen.update(stage, panels.space);
    updateHud();
    if (!glide && drag.id < 0) { clearAssistant(stage, pickPlanets, atBest); }
    if (ROAD) { keepHover(); } // the hover under a resting pointer
  });

  /* Picking and pointer --------------------------------------------------------------- */
  let hoverHit = null;
  const pickScr = {};
  function pick(x, y) {
    const pIdx = pickPlanet(stage, pickPlanets, x, y, 6, PIXEL && mb < 0.5); // the pixel skin, 2D: its characters pick too
    if (pIdx >= 0) { return { kind: "entity", id: pickIds[pIdx], partner: pIdx > 0 }; }
    if (ISLES) { // the Cloud Isles skin: a plank, else the lane under the pointer (its partner)
      const hit = road.pick(x, y);
      if (hit) { return { kind: "memory", id: hit.id, point: hit.point }; }
      const lane = strands.pick(x, y, 5);
      return lane >= 0 && strandPart[lane] && strandPart[lane].em >= BORN_SOLID ? { kind: "entity", id: strandPart[lane].id, partner: true } : null;
    }
    const rb = ribs.pick(x, y);
    const rib = rb >= 0 ? { kind: "memory", id: ribMem[rb].m.id, rib: rb, u: ribs.pickedU } : null;
    if (rib && mb < 0.5) { return rib; }
    const s = strands.pick(x, y, 5);
    if (s < 0 || (strandPart[s] && strandPart[s].em < BORN_SOLID)) { return rib; }
    const owner = strandOwner[s];
    if (rib) {
      // In 3D a rib's hit halo can reach a stub on a lane behind it. The ink of a stub wins there.
      if (!owner.m) { return rib; }
      stage.project(strands.pickedPoint, pickScr);
      if (Math.hypot(x - pickScr.x, y - pickScr.y) > 1) { return rib; }
    }
    if (owner.lane) { return { kind: "entity", id: owner.lane.id, partner: true }; }
    return { kind: "memory", id: owner.m.id, point: strands.pickedPoint.clone() };
  }
  function memoryMeta(id) {
    const st = strengthOf(id);
    return `${t("card.memory")} · ${t("status." + (st ? st.status : "not_yet"))}${st ? " · " + st.value.toFixed(2) : ""}` + (state.data.memory(id)?.photoBadge || "");
  }
  function setHover(hit) {
    hoverHit = hit;
    dirtyStructure = true;
    if (!hit) { hover.hide(); stage.canvas.classList.remove("is-pointing"); return; }
    cue("hover", { id: hit.id, entity: hit.kind === "entity", s: hit.kind === "memory" && strengthOf(hit.id) ? strengthOf(hit.id).value : undefined });
    stage.canvas.classList.add("is-pointing");
    if (state.selection && state.selection.id === hit.id) { hover.hide(); return; }
    if (hit.kind === "entity") {
      const p = hit.partner ? E.partners.get(hit.id) : null;
      const planet = p ? p.planet : focal;
      if (ISLES && planet.wave) { planet.wave(); } // the Cloud Isles skin: a hovered figure waves
      const e = data.entity(hit.id);
      const subLine = p
        ? t("bundle.title", { names: `${data.displayName(E.id)} ↔ ${data.displayName(p.id)}`, n: p.tieN })
        : countLabel(t, data.displayName(E.id), counts.own, counts.mem - counts.own);
      hover.show({ position: planet.object.position, radius: planet.radius, meta: t("type." + e.type), title: data.displayName(hit.id), sub: subLine, avoid: bodiesBut(planet) });
      hover.track(planet.object.position);
      return;
    }
    const info = E.info.get(hit.id);
    if (hit.rib !== undefined && hit.rib < ribs.count) { ribs.pointOn(hit.rib, hit.u, hoverPoint); }
    else { hoverPoint.copy(hit.point || info.pos); }
    hover.show({ position: hoverPoint, radius: 0, meta: memoryMeta(hit.id), title: info.m.statement, sub: `${ownerLine(info)}`, avoid: avoidPlanet });
    hover.track(hoverPoint);
  }
  /* The pixel skin: the live hover follows what is under a resting pointer. The stage asks only
     when the pointer moves over the canvas, so when the bodies or the camera move under a still
     pointer (stale), or a name the pointer was on goes (a hidden name no longer takes the
     pointer, pixel.css), the hover is picked again where the pointer is (a name under it answers
     for itself). At the frame's end, only while the pointer is in the view; a moving scene is
     picked again at most every 100 ms (while time plays it moves every frame). */
  const ptr = { cx: 0, cy: 0, inView: false, onCanvas: false, stale: false, at: -Infinity };
  function onPtrMove(ev) { ptr.cx = ev.clientX; ptr.cy = ev.clientY; ptr.inView = true; ptr.at = performance.now(); }
  function onPtrLeave() { ptr.inView = false; ptr.onCanvas = false; }
  if (ROAD) { container.addEventListener("pointermove", onPtrMove); container.addEventListener("pointerleave", onPtrLeave); }
  function keepHover() {
    if (!ptr.inView || drag.id >= 0) { return; }
    const nowMs = performance.now();
    if (ptr.onCanvas && !(ptr.stale && nowMs - ptr.at >= 100)) { return; }
    ptr.stale = false;
    if (document.elementFromPoint(ptr.cx, ptr.cy) !== stage.canvas) { return; } // a name, a control or a card
    ptr.onCanvas = true;
    ptr.at = nowMs;
    const r = stage.canvas.getBoundingClientRect();
    const hit = pick(ptr.cx - r.left, ptr.cy - r.top);
    if ((hit && hoverHit && hit.id === hoverHit.id && hit.kind === hoverHit.kind) || (!hit && !hoverHit)) { return; }
    setHover(hit);
  }
  stage.onPointer({
    hover(x, y) {
      if (ROAD) { ptr.onCanvas = true; }
      if (drag.id >= 0) { return; }
      const hit = pick(x, y);
      if ((hit && hoverHit && hit.id === hoverHit.id && hit.kind === hoverHit.kind) || (!hit && !hoverHit)) { return; }
      setHover(hit);
    },
    leave() { if (ROAD) { ptr.onCanvas = false; } setHover(null); },
    click(x, y) {
      const hit = pick(x, y);
      if (hit && hit.kind === "entity") { state.clickPlanet(hit.id); return; }
      state.select(hit ? { kind: "memory", id: hit.id } : null);
    },
    dblclick(x, y) {
      const hit = pick(x, y);
      if (!hit) { resetCamera(); cue("sweep", { best: true }); return; }
      if (hit.kind === "entity" && hit.partner) { state.setEntity(hit.id); return; }
      if (hit.kind === "entity") { focusPlanet(); return; }
      focusOn((hit.point || E.info.get(hit.id).pos).clone(), 5);
    },
  });
  // A glide in to a point, the pose's turn and lens kept: the point becomes the target.
  function focusOn(where, size) {
    desiredFor(cam.roll, cam.yaw, mb, desired);
    glideTo({ roll: cam.roll, yaw: cam.yaw, dist: size / tanHalfOf(cam.fov), fov: cam.fov, mb }, 900, easeInOut, where.sub(desired));
    atBest = false;
  }
  function focusPlanet() { focusOn(planetPos.clone(), R * 2.5 + 5); } // the planet and the ribs round its recent trace
  function onKey(ev) {
    if (state.view !== "universe" || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    const tag = (ev.target && ev.target.tagName) || "";
    if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) { return; }
    lastInput = performance.now();
    cam.idleK = 0;
    if ((ev.key === "Escape" && !state.selection) || ev.key === "Home") { ev.preventDefault(); resetCamera(); cue("sweep", { best: true }); }
    else if (ev.key === "f" || ev.key === "F") { ev.preventDefault(); focusPlanet(); }
    else if (ev.key === "v" || ev.key === "V") { ev.preventDefault(); state.setUniverseMode(mode === "3d" ? "2d" : "3d"); }
  }
  document.addEventListener("keydown", onKey);

  const offs = [
    onAssistant(() => { cardShift.dirty = true; }),
    state.on("entity", () => {
      setHover(null);
      buildEntity(state.entityId);
      setReach();
      snapPartners = true;
      laidMb = NaN;
      rebuild(state.time);
      lastT = state.time;
      resetCamera(1500);
    }),
    state.on("select", () => {
      dirtyStructure = true;
      cardShift.dirty = true;
      if (hoverHit && state.selection && hoverHit.id === state.selection.id) { hover.hide(); }
      if (isPhone() && state.selection) { window.setTimeout(() => { cardShift.dirty = true; }, 60); }
    }),
    state.on("picks", () => { dirtyStructure = true; }),
    state.on("greet", (g) => { // the Cloud Isles skin: a greeting figure turns toward the viewer and waves (sound.js)
      if (!ISLES || !E || !g) { return; }
      const planet = g.id === E.id ? focal : (E.partners.get(g.id) || {}).planet;
      if (planet && planet.greet) { planet.greet(camera.position); }
    }),
    state.on("figures", (id) => { // another figure was chosen for one person
      if (focal && E && E.id === id && focal.refigure) { focal.refigure(); }
      const planet = id ? partnerPlanets.get(id) : null;
      if (planet && planet.refigure) { planet.refigure(); }
    }),
    state.on("lang", () => { // the names change width: the columns (and so the 2D frame) follow
      dirtyStructure = true; teleDirty = true; labelControls();
      if (E) { layoutFlat(E.partnerOrder); setReach(); if (atBest && !glide) { resetCamera(600); } }
    }),
    state.on("umode", (m) => setMode(m)),
    state.on("motion", (v) => { stage.setReducedMotion(v); cardShift.dirty = true; }),
  ];

  buildEntity(state.entityId);
  setReach();
  labelControls();
  intro();
  rebuild(state.time);
  lastT = state.time;
  stage.onFirstFrame(() => state.markReady("universe"));
  if (state.options.debug) {
    // #debug=1 only: where an entity, a memory (statement text) or a time on the trace is on
    // screen, for the screenshot tool to point at; and the camera's turn and tilt (the orbit clip).
    const scr0 = {};
    stage.probe = (kind, text) => {
      const out = {};
      let p = null;
      if (kind === "entity") {
        const id = data.findEntity(text);
        if (id === E.id) { p = planetPos; } else if (id && E.partners.get(id) && E.partners.get(id).visible) { p = E.partners.get(id).planet.object.position; } // where it is drawn (rising: not yet at p.pos)
      }
      if (kind === "memory") { const info = Array.from(E.info.values()).find((x) => x.m.statement.includes(text)); if (info) { p = info.pos; } }
      if (kind === "trace") { p = worldline(Number(text), new THREE.Vector3()); } // the subject's trace at a time (ms): where a memory made then sits
      if (kind === "lane") { // a point on a partner's lane, a little before its newest end
        const id = data.findEntity(text);
        const q = id && E.partners.get(id);
        if (q && q.visible) { p = lanePoint(q, Math.max(q.tickX[0], q.x - 9), new THREE.Vector3()); }
      }
      if (kind === "shown") { return { t: shownT }; } // the time the partners shown were chosen for (a play step ends there)
      if (!p) { return null; }
      stage.project(p, out);
      const r = stage.canvas.getBoundingClientRect(); // page coordinates: the pointer is moved in the page
      return { x: out.x + r.left, y: out.y + r.top };
    };
    // Every strand drawn now, in page px: its start, middle and end (lanes and stubs are straight
    // on screen), a lane's first tie and whether it is lit, a stub's memory and status; and what
    // the pointer and the selection are on; given a page point, the body picked there (bodies are
    // picked before strands). For the lane-tail and pick checks.
    window.__qmu_strands = (px, py) => {
      camera.updateMatrixWorld();
      const r = stage.canvas.getBoundingClientRect();
      const scr = {};
      const at = (P) => { stage.project(P, scr); return [scr.x + r.left, scr.y + r.top, scr.visible]; };
      const list = [];
      const misc = strands.object.geometry.getAttribute("iMisc"); // its start and end fades (0: crisp)
      for (let i = 0; i < strands.count; i++) {
        const o = strandOwner[i];
        const row = { i, a: at(strands.pointOn(i, 0, tmp)), m: at(strands.pointOn(i, 0.5, tmp)), b: at(strands.pointOn(i, 1, tmp)), fade: [misc.getZ(i), misc.getW(i)] };
        if (o && o.lane) {
          // iMisc holds the shader's trail mark at float32 precision.
          Object.assign(row, { lane: o.lane.id, trail: row.fade[1] === Math.fround(TRAIL_MARK), lit: o.lane.lit, firstTie: at(lanePoint(o.lane, o.lane.tickX[0], tmp)) });
        }
        else if (o && o.m) { Object.assign(row, { memory: o.m.id, status: o.st ? o.st.status : null }); }
        list.push(row);
      }
      const sel = state.selection;
      const body = px === undefined ? -1 : pickPlanet(stage, pickPlanets, px - r.left, py - r.top, 6, PIXEL && mb < 0.5);
      return { strands: list, hover: hoverHit ? { kind: hoverHit.kind, id: hoverHit.id } : null, selection: sel ? { kind: sel.kind, id: sel.id } : null, bodyAt: body >= 0 ? pickIds[body] : null };
    };
    window.__qmu_parts = { sky, stars, current, marks, wake, ribs, strands, words, stage, crowd: () => ({ ribs: ribMem.length, most: crowdMost }) }; // #debug=1: hide one to see what draws what (stage: the scale bench)
    if (ISLES) { // the Cloud Isles skin: the road and its planks; a partner shown as parted (by name), to check the turn-off
      window.__qmu_parts.road = road; window.__qmu_parts.isleWorld = isleWorld;
      window.__qmu_parts.parted = (name) => { const id = data.findEntity(name); if (id) { shownParted.add(id); dirtyStructure = true; } return Boolean(id); };
    }
    // {roll, yaw} relative to the mode's best view, radians; {dist}: × its distance; {distAbs}: world
    // units; {pos, target, fov?}: another version's camera exactly (the A comparison); {at: name}: look at its body
    window.__qmu_camera = (opts) => {
      if (opts) {
        glide = null; cam.vRoll = 0; cam.vYaw = 0;
        const best = bestPose(mode);
        if (opts.roll !== undefined) { cam.roll = best.roll + opts.roll; }
        if (opts.yaw !== undefined) { cam.yaw = Math.max(-YAW_LIM, Math.min(YAW_LIM, best.yaw + opts.yaw)); }
        if (opts.dist !== undefined) { cam.dist = best.dist * opts.dist; }
        if (opts.distAbs !== undefined) { cam.dist = opts.distAbs; }
        if (opts.pos && opts.target) {
          const to = new THREE.Vector3().fromArray(opts.pos).sub(tmpA.fromArray(opts.target));
          cam.dist = to.length();
          to.normalize();
          cam.yaw = Math.asin(Math.max(-1, Math.min(1, to.x)));
          cam.roll = Math.atan2(to.y, to.z);
          controls.target.fromArray(opts.target);
          if (opts.fov) { cam.fov = opts.fov; } // and its lens
          desiredFor(cam.roll, cam.yaw, mb, desired);
          follow.copy(desired); // the target keeps its offset from "now"
        }
        if (opts.at) { // look at an entity's body (close-ups)
          const id = data.findEntity(opts.at);
          const q = id && E.partners.get(id);
          controls.target.copy(id === E.id ? planetPos : q && q.visible ? q.pos : controls.target);
          desiredFor(cam.roll, cam.yaw, mb, desired);
          follow.copy(desired);
        }
        lastInput = performance.now();
        cam.idleK = 0;
        atBest = false;
        placeCamera();
      }
      const best = bestPose(mode);
      return { mode, mb, roll: cam.roll - best.roll, yaw: cam.yaw - best.yaw, dist: cam.dist / best.dist };
    };
    // The lanes check: at the current pose, every partner with a tie so far (the data's count)
    // against the lanes on screen. A lane counts as distinct when at each of 7 times across the
    // frame (where it exists) it lies inside the frame, at least 6 px from every other lane there
    // and 10 px from the trace; a name counts when its label is shown whole. Also: the closest
    // pair of lanes and of a lane and the trace, names overlapping names, names on bodies.
    // Logs "bench lanes {…}".
    // the pixel road: each shown partner, whether it has parted (all its ties past) and where it stands
    // (x), its last tie (lastTie), where it heads (tx0, and sepX on from there), whether a dashed
    // trail runs on from it to now (trail, every look)
    window.__qmu_road = () => E.partnerOrder.filter((p) => p.visible).map((p) => ({
      id: p.id, name: data.displayName(p.id), parted: Boolean(p.parted), partK: p.partK, x: p.x, ties: p.tieN,
      lastTie: p.tickX[p.tieN - 1], tx0: p.tx0, trail: Boolean(p.trail), sepX: p.sepX || 0, tx: p.tx,
      // where its body is drawn and its place on its lane (the same once it has risen, em 1) and where its side path starts
      em: p.em, drawn: p.planet ? p.planet.object.position.toArray() : null,
      start: p.tieN ? joinStart(p, new THREE.Vector3()).toArray() : null, lane: lanePoint(p, p.x, new THREE.Vector3()).toArray(),
    }));
    window.__qmu_figure_hits = () => labels.figureHits(); // the pixel skin: names over a character (0 wanted)
    // the road's looks: every character drawn now, its box from its feet to its head and its island's
    // box (page px), the subject first (the crowd check: none stands on another or on its island)
    window.__qmu_figures = () => {
      if (!ROAD) { return []; }
      camera.updateMatrixWorld();
      const r = stage.canvas.getBoundingClientRect();
      const page = (b) => ({ x: b.x + r.left, y: b.y + r.top, w: b.w, h: b.h });
      const list = [];
      const add = (id, planet) => {
        if (!planet || !planet.object.visible) { return; }
        const fig = {}; const isle = {};
        const at = planet.object.position;
        if (!(ISLES ? ISU.walkerBoxes(stage, at, planet.height, planet.radius, fig, isle) : pixelBoxes(stage, planet, at, planet.radius, fig, isle)) || !fig.w) { return; }
        list.push({ id, name: data.displayName(id), fig: page(fig), isle: page(isle) });
      };
      add(E.id, focal);
      for (const p of E.partnerOrder) { if (p.visible && p.em >= BORN_SOLID) { add(p.id, p.planet); } }
      return list;
    };
    // Every name shown: its box (px of the view), the other partners whose lane or dashed rope it lies over, how
    // far it stands from its own figure and from its own lane or rope, and the subject's own (null where it is not shown)
    window.__qmu_names = () => {
      camera.updateMatrixWorld();
      seeLanes();
      stage.project(planetPos, scr0);
      const { width, height } = stage.size();
      const inFrame = scr0.depth > 0 && scr0.x > 20 && scr0.x < width - 20 && scr0.y > 20 && scr0.y < height - 110; // (above the view's controls)
      const list = [];
      for (let k = 0; k < nameSeenN; k++) {
        const o = nameSeen[k];
        const b = labels.boxOf("p:" + o.p.id);
        if (!b) { continue; }
        const over = nameSeen.slice(0, nameSeenN).filter((q) => q !== o && lineOver(q, b.x, b.y, b.w, b.h, 0)).map((q) => data.displayName(q.p.id));
        const end = lineOver(o, b.x, b.y, b.w, b.h, 0) ? 0 : Math.hypot(Math.max(0, b.x - o.x1, o.x1 - b.x - b.w), Math.max(0, b.y - o.y1, o.y1 - b.y - b.h));
        const cx = o.fx + o.fw / 2;
        list.push({ id: o.p.id, name: data.displayName(o.p.id), box: b, over, off: offFigure(o, b.x, b.y, b.w, b.h), end,
          offset: (b.x > cx ? b.x : b.x + b.w) - cx });
      }
      return { names: list, partners: nameSeenN, subject: labels.boxOf("now"), inFrame };
    };
    window.__qmu_lanes = () => {
      camera.updateMatrixWorld();
      placeNames();
      const { width, height } = stage.size();
      const scr = {};
      const vis = E.partnerOrder.filter((p) => p.visible);
      const bad = new Set();
      let gapMin = Infinity;
      let axisMin = Infinity;
      // each lane on screen: a straight segment from its first tie to its body
      const seg = new Map();
      for (const p of vis) {
        stage.project(lanePoint(p, p.tickX[0] - 0.4, tmp), scr);
        const a = { x: scr.x, y: scr.y, v: scr.visible };
        stage.project(lanePoint(p, p.x, tmp), scr);
        seg.set(p, { ax: a.x, ay: a.y, bx: scr.x, by: scr.y, v: a.v && scr.visible });
      }
      const yAt = (s, X) => { // the segment's y at screen x X, or null where it does not reach
        if (!s.v || X < Math.min(s.ax, s.bx) || X > Math.max(s.ax, s.bx) || Math.abs(s.bx - s.ax) < 1e-3) { return null; }
        return s.ay + ((X - s.ax) * (s.by - s.ay)) / (s.bx - s.ax);
      };
      // the trace: the worldline from the first memory to now, densely
      const tr = [];
      const t0 = Math.max(E.firstMs, data.range.from);
      for (let k = 0; k <= 120; k++) { stage.project(worldline(t0 + ((state.time - t0) * k) / 120, tmp2), scr); if (scr.visible) { tr.push([scr.x, scr.y]); } }
      const traceAt = (X) => { for (let k = 1; k < tr.length; k++) { const [x0, y0] = tr[k - 1]; const [x1, y1] = tr[k]; if ((X - x0) * (X - x1) <= 0 && x1 !== x0) { return y0 + ((X - x0) * (y1 - y0)) / (x1 - x0); } } return null; };
      stage.project(planetPos, scr);
      const nowX = scr.x;
      const shown = new Set();
      // 9 places across the frame, from the left edge to just before "now"
      for (let s = 0; s < 9; s++) {
        const X = 12 + ((Math.min(width, nowX) - 30 - 12) * s) / 8;
        const ty = traceAt(X);
        const ys = [];
        for (const p of vis) {
          const y = yAt(seg.get(p), X);
          if (y === null) { continue; }
          if (y < 0 || y > height) { bad.add(p.id); continue; }
          shown.add(p.id);
          ys.push([y, p]);
          if (ty !== null) { const da = Math.abs(y - ty); axisMin = Math.min(axisMin, da); if (da < 10) { bad.add(p.id); } }
        }
        ys.sort((a, b) => a[0] - b[0]);
        for (let k = 1; k < ys.length; k++) {
          const g = ys[k][0] - ys[k - 1][0];
          gapMin = Math.min(gapMin, g);
          if (g < 6) { bad.add(ys[k][1].id); bad.add(ys[k - 1][1].id); }
        }
      }
      for (const p of vis) { if (!shown.has(p.id)) { // a short lane between two places: its own middle
        const s = seg.get(p);
        if (!s.v || s.ay < 0 || s.ay > height || s.by < 0 || s.by > height) { bad.add(p.id); }
      } }
      const boxes = [];
      let names = 0;
      for (const p of vis) {
        const b = labels.boxOf("p:" + p.id);
        if (b) { names += 1; boxes.push(b); }
      }
      let nameOverlaps = 0;
      for (let a = 0; a < boxes.length; a++) {
        for (let b = a + 1; b < boxes.length; b++) {
          const A = boxes[a]; const B = boxes[b];
          if (A.x < B.x + B.w && B.x < A.x + A.w && A.y < B.y + B.h && B.y < A.y + A.h) { nameOverlaps += 1; }
        }
      }
      let namesOnBodies = 0;
      for (let i = 0; i < pickPlanets.length; i++) {
        const body = pickPlanets[i];
        if (!body.object.visible) { continue; }
        stage.project(body.object.position, scr);
        const r = body.radius * stage.pxPerUnit(body.object.position);
        if (!scr.visible || r < 2.5) { continue; }
        for (const o of boxes) {
          const cx = Math.max(o.x, Math.min(scr.x, o.x + o.w));
          const cy = Math.max(o.y, Math.min(scr.y, o.y + o.h));
          if (Math.hypot(cx - scr.x, cy - scr.y) < r - 2) { namesOnBodies += 1; }
        }
      }
      const res = {
        entity: data.displayName(E.id), partners: vis.length, lanesDistinct: vis.length - bad.size, names,
        gapMinPx: Math.round(gapMin * 10) / 10, traceGapMinPx: Math.round(axisMin * 10) / 10, nameOverlaps, namesOnBodies,
        laneGapPx: Math.round(lay.gapPx * 10) / 10, notDistinct: Array.from(bad).map((id) => data.displayName(id)),
        unnamed: vis.filter((p) => !labels.boxOf("p:" + p.id)).map((p) => data.displayName(p.id)),
      };
      console.log("bench lanes " + JSON.stringify(res));
      return res;
    };
    // The lanes' places (laneslots.mjs): each shown lane's place in the plane (h2T in world units,
    // ppu px per unit in the best 2D view; its name column slotJ % 2) and on its arm (r3T, th3T from
    // ROLL0), with its rank and where it stands now on the way there (h2, r3, th3); the partners
    // tied by now but left without a lane (capped); the names' column widths.
    window.__qmu_slots = () => ({
      capping: E.capping, colW: lay.colW.slice(), ppu: lay.ppu,
      shown: E.partnerOrder.filter((p) => p.visible).map((p) => ({
        id: p.id, rank: p.rank, h2T: p.h2T, r3T: p.r3T, th3T: p.th3T - ROLL0, slotJ: p.slotJ, h2: p.h2, r3: p.r3, th3: p.th3 - ROLL0,
      })),
      capped: E.partnerOrder.filter((p) => p.capped && p.tieN > 0).map((p) => p.id),
    });
    // The audit sweep of the tube (run in 3D whatever the mode): rolls × tilts round the best
    // 3D view. At each pose it counts label
    // boxes on bodies, bodies on bodies (dots excluded), the bright lanes and the closest pair of
    // them on screen; at the default pose also the narrowest month on screen. Logs "bench audit".
    window.__qmu_audit = (opts = {}) => {
      const rolls = opts.rolls || 12;
      const tilts = opts.tilts || [-0.3, 0, 0.5];
      const saved = { roll: cam.roll, yaw: cam.yaw, dist: cam.dist, fov: cam.fov, mb, target: controls.target.clone() };
      mb = 1; cam.fov = tubeFov();
      E.partnerOrder.forEach(placeLane);
      const res = { poses: [], labelOnBody: 0, bodyOnBody: 0, laneMinPx: Infinity, monthMinPx: NaN, worst: [] };
      const scr = {};
      const pose1 = (roll, yaw) => {
        glide = null; cam.vRoll = 0; cam.vYaw = 0;
        cam.roll = roll; cam.yaw = Math.max(-YAW_LIM, Math.min(YAW_LIM, yaw));
        cam.dist = tubeDistance();
        desiredFor(cam.roll, cam.yaw, mb, desired); controls.target.copy(desired); follow.copy(desired);
        placeCamera(); camera.updateMatrixWorld();
        separateBodies();
        snapPartners = true;
        rebuild(state.time);
        camera.updateMatrixWorld();
        placeNames(); placeNames();
      };
      const bodiesPx = () => {
        const list = [];
        for (let i = 0; i < pickPlanets.length; i++) {
          const b = pickPlanets[i];
          if (!b.object.visible) { continue; }
          stage.project(b.object.position, scr);
          if (!scr.visible) { continue; }
          list.push({ id: pickIds[i], x: scr.x, y: scr.y, r: b.radius * stage.pxPerUnit(b.object.position) });
        }
        return list;
      };
      for (const dy of tilts) {
        for (let i = 0; i < rolls; i++) {
          pose1(ROLL0 + (2 * Math.PI * i) / rolls, yaw0() + dy);
          const bodies = bodiesPx();
          const lb = labelBoxes(container);
          let lob = 0;
          let bob = 0;
          for (let k = 0; k < lb.n; k++) {
            const o = lb.boxes[k];
            for (const b of bodies) {
              if (b.r < 2.5) { continue; }
              const cx = Math.max(o.x, Math.min(b.x, o.x + o.w));
              const cy = Math.max(o.y, Math.min(b.y, o.y + o.h));
              if (Math.hypot(cx - b.x, cy - b.y) < b.r - 2) { lob += 1; }
            }
          }
          for (let a = 0; a < bodies.length; a++) {
            for (let b = a + 1; b < bodies.length; b++) {
              const A = bodies[a]; const B = bodies[b];
              if (A.r < 2.5 || B.r < 2.5) { continue; }
              if (Math.hypot(A.x - B.x, A.y - B.y) < A.r + B.r - 1) { bob += 1; }
            }
          }
          const bright = E.partnerOrder.filter((p) => p.visible && p.face > 0.45 && p.scrN >= 2).sort((a, b) => b.face - a.face).slice(0, 6);
          let laneMin = Infinity;
          for (let a = 0; a < bright.length; a++) {
            for (let b = a + 1; b < bright.length; b++) {
              const P = bright[a]; const Q = bright[b];
              const ds = [];
              for (let s = 0; s < P.scrN; s++) { ds.push(distToLine(P.scr[2 * s], P.scr[2 * s + 1], Q.scr, Q.scrN)); }
              ds.sort((x, y) => x - y);
              laneMin = Math.min(laneMin, ds[Math.floor(ds.length / 2)]); // half their visible length apart by at least this
            }
          }
          res.labelOnBody += lob; res.bodyOnBody += bob;
          res.laneMinPx = Math.min(res.laneMinPx, laneMin);
          const rec = { roll: +(cam.roll - ROLL0).toFixed(2), yaw: +cam.yaw.toFixed(2), lob, bob, bright: bright.length, laneMin: Number.isFinite(laneMin) ? Math.round(laneMin) : null };
          res.poses.push(rec);
          if (lob || bob || bright.length < 6 || laneMin < CROWD_PX) { res.worst.push(rec); }
        }
      }
      // months on screen at the default view
      pose1(ROLL0, yaw0());
      const xs = [];
      for (const tick of tickList) {
        if (tick.at > state.time) { continue; }
        stage.project(tmp.set(tick.x, 0, 0), scr);
        if (scr.visible && scr.x > 0 && scr.x < stage.size().width) { xs.push(scr.x); }
      }
      xs.sort((a, b) => a - b);
      let mm = Infinity;
      for (let k = 1; k < xs.length; k++) { mm = Math.min(mm, xs[k] - xs[k - 1]); }
      res.monthMinPx = Math.round(mm);
      res.monthsOnScreen = xs.length;
      controls.target.copy(saved.target); follow.copy(saved.target);
      cam.roll = saved.roll; cam.yaw = saved.yaw; cam.dist = saved.dist; cam.fov = saved.fov; mb = saved.mb;
      E.partnerOrder.forEach(placeLane);
      placeCamera();
      pose.sepRoll = NaN;
      dirtyStructure = true;
      console.log("bench audit " + JSON.stringify({ labelOnBody: res.labelOnBody, bodyOnBody: res.bodyOnBody, laneMinPx: Math.round(res.laneMinPx), monthMinPx: res.monthMinPx, monthsOnScreen: res.monthsOnScreen, worst: res.worst.slice(0, 12) }));
      return res;
    };
    window.__qmu_universe_bench = (n = 120) => {
      const t0 = performance.now();
      for (let k = 0; k < n; k++) { rebuild(data.range.from + ((k + 0.5) / n) * span); }
      const ms = (performance.now() - t0) / n;
      rebuild(state.time);
      return { msPerStep: ms, ribs: ribs.count, strands: strands.count };
    };
    // what is built and drawn (the scale bench reads it)
    window.__qmu_universe_objects = () => ({
      partners: E.partnerOrder.length, lanes: E.partnerOrder.filter((p) => p.visible).length, planets: partnerPlanets.size,
      ribs: ribs.count, strands: strands.count, words: words.count,
      names: E.partnerOrder.filter((p) => p.labelOn).length,
      ...(ISLES ? { roadPlanks: road.count, parted: E.partnerOrder.filter((p) => p.visible && p.parted).length } : {}), // the Cloud Isles road
    });
  }

  /* Where a memory of this subject is drawn now (its rib or its stub, as the selection marks it), in
     page px; null when it is not drawn at the shown time or is off the picture (together.js). */
  const pointOut = {};
  function memoryPoint(id) {
    const info = E.info.get(id);
    if (!info || !strengthOf(id) || info.pos.lengthSq() === 0) { return null; }
    stage.project(info.pos, pointOut);
    if (!pointOut.visible) { return null; }
    const r = stage.canvas.getBoundingClientRect();
    return { x: pointOut.x + r.left, y: pointOut.y + r.top };
  }

  return {
    stage,
    show(opts = {}) { if (opts.arrive) { arrive(); } stage.start(); },
    memoryPoint,
    hide() { stage.stop(); setHover(null); },
    resize() { stage.resize(); cardShift.dirty = true; },
    dispose() {
      offs.forEach((off) => off());
      document.removeEventListener("keydown", onKey);
      container.removeEventListener("pointerdown", onDown);
      container.removeEventListener("pointermove", onMove);
      container.removeEventListener("pointerup", onUp);
      container.removeEventListener("pointercancel", onUp);
      if (ROAD) { container.removeEventListener("pointermove", onPtrMove); container.removeEventListener("pointerleave", onPtrLeave); }
      stage.canvas.removeEventListener("wheel", onWheel);
      [sky, stars, current, marks, wake, words, tips, ribs, strands].forEach((x) => x.dispose());
      if (ISLES) { road.dispose(); isleWorld.dispose(); }
      partnerPlanets.forEach((planet) => planet.dispose());
      if (focal) { focal.dispose(); }
      tele.remove(); ctrl.remove();
      labels.dispose(); hover.dispose(); chosen.dispose(); stage.dispose();
    },
  };
}
