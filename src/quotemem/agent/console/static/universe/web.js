/* Memory web: every entity at one moment, joined by the memories they share.

   Two materials, never confused (memory and time must not both be lines
   of light):
   - MEMORY is the only crisp, precise light: thin, warm paper-white arcs (a memory about one
     entity, in its planet's ring system) and filaments (a memory shared by two or more), with
     an amber core when the user said it again in their own words. A memory that is new at the
     moment draws itself with a shimmer; one that becomes past, or does not exist yet when the
     moment moves back, dissolves into dust.
   - TIME is never a line: each planet trails a diffuse, turbulent wake of cool blue-violet dust
     that drifts back along the time axis and fades; the chosen moment is a spacetime fabric
     under the web, rippling outward from the user's star, with a monospace coordinate
     ("T YYYY.MM.DD") on it and in the telemetry.

   Space: the web is a disc of planets (the user a star at the centre) floating above the
   fabric, which dips into a gravity well under each planet (deeper for heavier ones) and
   into troughs along strong bonds, so bonded planets share the fabric. A soft violet sky
   (common.js createDeepSky through the reference lens: nebula pools, thin gas streaks, no galaxies or round glows), still
   pinpoint stars; no god rays, no depth haze or mist, no depth of field (no fog, no DOF,
   nothing ball-like in the background). Labels, the HUD and the telemetry are DOM above everything.

   Layout: a 3D force layout (flattened into the disc) solved at keyframes every two weeks,
   each warm-started from the one before and held to a global layout by a weak spring, so the
   web grows without jumping; the shown moment glides to the chosen one. 2D has its own
   arrangement in the plane (solveFlat), started from that layout seen from above and kept near it.

   Interface: create(container, state, {look, landing}) → {show(), hide(), resize(), dispose(),
   receive(handover)}. look: the look to build (skin.js by default); the real skin's easter egg builds
   the Cosmos web with landing (its camera starts there, gather.js arrives) and hands it its world
   with receive() (real-egg.js, main.js prepareLook).
   Keys while the view has focus: ↑/↓ move the focus between planets (largest first), Enter
   opens the focused planet's card, Shift+Enter its Universe trace. */

import {
  THREE, PALETTE, DAY, NOISE_GLSL, createStage, createPlanet, createArcField,
  createFilamentField, createSpriteField, createBodyMask, underBodies, createLabelLayer, createHud,
  LIGHT_LAYER, onLightLayer, stageHaze, typeColor, arcLook, arcOrbit, filamentLook, planetRadius,
  nebulaMix, nebulaTexture, pickPlanet, strength, hash01, createChatter, PIXEL_FABRIC, createCloudLayer, ISLAND_CAP,
  calendarKeysOf, createCountPlates, createBucketList, plankSlotOf, layIslesOf, relaxOnScreenOf,
} from "./web-kit.js";
import { createDeepSky, skyTurn, createStarfield as createStillStars, entityHues, ownFromQuotes, phoneFrame } from "./common.js"; // the Universe's calm sky and still stars; the identity hues (the real skin's cards); the own-words rule; a narrow phone's free part of the view
import { cue } from "./sound.js";
import { shortcut } from "./keys.js";
import { clearAssistant, onAssistant, panelOffset, panelSpace } from "./assist.js";
import { COMIC, PIXEL, REAL as REAL_LOOK } from "./skin.js";
import { ISLES } from "./skin.js";
import { createArrival } from "./gather.js";
import { createRecall } from "./recall.js";
import { matchingMemories } from "./recall-query.js";
import { HOME_FRAME, SUN_DIR } from "./home.js";

/* The comic skin's shaders for the fabric and the wakes, fetched only when that skin is on. */
const { COMIC_U, FABRIC_FRAG, WEB_WAKE_FRAG, WEB_DUST_FRAG } = COMIC ? await import("./comic.js") : {};
/* The real skin (real.js): the web drawn as a place, fetched only when that skin is on. */
const { createRealWorld, createRoam, createEgg, placeQuality, createPlaces } = REAL_LOOK ? await import("./real.js") : {};
/* The Cloud Isles skin draws this view as a low-poly diorama of floating islands (isles.js),
   fetched only then. */
const ISL = ISLES ? await import("./isles.js") : null;
const { planIsles } = ISLES ? await import("./isles-layout.js") : {}; // where its islands stand

const MONTH = 30.44 * DAY;
const KEY_STEP = 14 * DAY;   // keyframe spacing of the force layout (at least; a long history: span / KEY_FRAMES)
const KEY_FRAMES = 150;      // at most this many keyframes
const TRAIL = 0.9;           // world units of wake per month into the past
const WAKE_MONTHS = 12;      // how much of the past a wake shows
const GLIDE_RATE = 5.5;      // 1/s: how fast the shown moment follows the chosen one
const LOOK_EVERY = 0.12;     // s: strengths and looks are recomputed at most this often while moving
const FADE_RATE = 3.2;       // 1/s: how fast a planet appears or leaves
const ARC_WIDEN = 1.15;      // the overview is farther than the lab: ribbons a little wider
const BOND_WIDEN = 1.5;
const DIRECT_GAIN = 0.75;    // the user's one-to-one memories: a little dimmer than the web between others
const SPOKE_GAIN = 0.28;     // the faint spoke from the star to a shared memory's junction
const ARC_CROWD = 800;       // arcs round one body before their light is shared (measureCrowd)
const BOND_CROWD = 1100;     // bonds ending at one body before their light is shared
const BOND_SLOTS = 4096;     // filament slots: a memory takes one, or two with its spoke
const FACE_BONDS = COMIC ? 160 : 600; // at most this many bonds of one ball cross its face (Comic's strokes are opaque)
const ARC_SLOTS = 1024;      // arc slots: one per memory about one entity
// Past these, the strongest at the moment are drawn, focus first (never the oldest first).
const CANDIDATES = 80;       // entities laid out and given a worldline, a wake, a nebula and (once drawn) a planet:
                             // the user and the heaviest as of now, plus the focus entity, the picks and the selection
const SPARE = 16;            // room for entities that join later (a pick or a selection outside the candidates)
const PLANET_CAP = 60;       // planets drawn at once: the user, the focus, picks and selection, then the heaviest at the moment
const LABEL_CAP = 40;        // planet names at once, by priority (focus, picks, mass); the rest on hover
const PULSE_GAP = 1.1;       // s between two moment ripples
const ISLE_FIG_PHONE = 1.6;  // the Cloud Isles skin: the figures' size on a portrait screen
const WALKS_WHOLE = 8;       // the Cloud Isles skin: plazas of the islands in focus whose walkways are all laid; with more, each focused island's own
const BIRTH_NONE = -1e6;

/* The frame. The web is a disc in the x-z plane (up is y); the default camera looks down on it
   from the front at about 30° (56° on a portrait screen); the time axis PAST is horizontal,
   away from the camera and to the left, so wakes stream back into depth. */
const UP = new THREE.Vector3(0, 1, 0);
const AZ = THREE.MathUtils.degToRad(-24);
const TOWARD = new THREE.Vector3(Math.sin(AZ), 0, Math.cos(AZ));
const SCREEN_RIGHT = new THREE.Vector3().crossVectors(UP, TOWARD).normalize();
const PAST = TOWARD.clone().multiplyScalar(-0.72).addScaledVector(SCREEN_RIGHT, -0.7).normalize();

/* Two modes, as in the Universe (2D, 3D and a best view):
   3D, the default, is the angled view with the free orbit; 2D is the web seen straight from above as a
   flat graph through a long lens (near-orthographic: pan and zoom only), its screen-up the far side
   of the angled view, so the switch tilts the camera up over the web while the lens narrows. Seen from
   above, the 3D layout tangles (ring systems that miss each other in depth overlap, lines run through
   planets), so 2D lays the planets out again in the plane near where 3D has them (solveFlat), and
   during the switch each planet slides the short way between its two places, as the Universe's
   lanes swing between the plane and their arms. */
const MODE_MS = 1500;         // the live switch (camera, lens, planets and wakes together, eased), as in the Universe
const FOV_FLAT = 14;          // 2D: the long lens; the disc's slight depth barely scales anything
const WAKE_MONTHS_FLAT = 4;   // 2D: each wake a short tail in the plane
const TOP_UP = TOWARD.clone().negate(); // 2D: the screen's up (the far side of the angled view)
const FLAT_RIGHT = new THREE.Vector3().crossVectors(TOP_UP, UP).normalize(); // 2D: the screen's right
const tanHalf = (fov) => Math.tan(THREE.MathUtils.degToRad(fov) / 2);
// The sky: a soft violet nebula, the reference gain through the reference lens
// (FOV3, 46°: the 2D view's 14° sees one magnified patch), its gas streaks thin (never round). Over the
// top or underneath, away from the mode's best view, it fades to SKY_TURNED (no violet cloud).
const SKY_GAIN = 1.25;
const SKY_CLOUDS = 0.22;
const SKY_TURNED = 0.45;

const COLORS = {
  warm: new THREE.Color(PALETTE.paper),
  amber: new THREE.Color(PALETTE.amber),
  past: new THREE.Color(PALETTE.past),
  hazy: new THREE.Color(PALETTE.hazy),
  // the pixel skin's meadow: time drifts as pale pollen over the grass, never dark specks
  wakeHead: new THREE.Color(PIXEL ? "#fff7e2" : "#93a0f2"),
  wakeTail: new THREE.Color(PIXEL ? "#cfd3dc" : "#5b4cc4"),
  dust: new THREE.Color(PIXEL ? "#fff7e2" : "#6f78c0"),
  fabric: new THREE.Color("#4a6a9c"),
  ripple: new THREE.Color("#8b94ea"),
};

/* Force layout ---------------------------------------------------------------------------
   Nodes: entities with a memory by τ, the user pinned at the origin. Forces: pairwise
   repulsion (charge grows with mass) plus a collision push that keeps ring systems apart;
   springs along shared memories (weight Σ strength · 2/k for a memory with k anchors, split
   over its pairs); weak gravity; a flattening force toward the disc (y = 0); and, for
   keyframes, a weak spring to the global layout. */
const F = Object.freeze({
  rep: 30, coll: 0.7, gap: 0.6, rest: 1.4, link: 0.055, grav: 0.02, flat: 0.16, step: 0.6,
});

function ringReach(mass) { return 2.1 * planetRadius(mass) + 1.2; }

// E holds the candidates only (at most CANDIDATES + 1 and the forced ones), so a relax is bounded
// whatever the store's size; cap ≥ E.length leaves room for entities added later (addNode).
function solveLayout(data, E, M, userK, camDir, cap = E.length) {
  const n = E.length;
  const step = Math.max(KEY_STEP, (data.now - data.range.from) / KEY_FRAMES);
  const times = [];
  for (let tau = data.range.from + step; tau < data.now; tau += step) { times.push(tau); }
  times.push(data.now);

  function graph(tau) {
    const mass = new Float64Array(cap);
    const present = new Uint8Array(cap);
    if (E[userK]?.first <= tau) { present[userK] = 1; }
    const pairs = new Map();
    for (const mm of M) {
      if (mm.m.created_at_ms > tau) { break; } // memories are ordered by creation
      const s = strength(mm.m, tau).value;
      const a = mm.anchors;
      for (const k of a) { mass[k] += s; present[k] = 1; }
      if (a.length < 2) { continue; }
      const w = (s * 2) / a.length;
      for (let x = 0; x < a.length; x++) {
        for (let y = x + 1; y < a.length; y++) {
          const lo = Math.min(a[x], a[y]);
          const hi = Math.max(a[x], a[y]);
          pairs.set(lo * n + hi, (pairs.get(lo * n + hi) || 0) + w);
        }
      }
    }
    const links = [];
    pairs.forEach((w, key) => links.push([Math.floor(key / n), key % n, w]));
    return { mass, present, links };
  }

  const force = new Float64Array(n * 3);
  function relax(P, g, iters, home, homeK, move0) {
    const reach = new Float64Array(n);
    // Nothing sits in the star's glow: every planet keeps a clear radius from the centre, so
    // no planet or label lands on the bloom.
    const clearR = g.present[userK] ? 2.6 * planetRadius(g.mass[userK]) + 2.2 : 4;
    const charge = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      reach[i] = g.present[i] ? ringReach(g.mass[i]) : 0;
      charge[i] = 1 + 0.12 * Math.sqrt(g.mass[i]);
    }
    for (let it = 0; it < iters; it++) {
      force.fill(0);
      for (let i = 0; i < n; i++) {
        if (!g.present[i]) { continue; }
        for (let j = i + 1; j < n; j++) {
          if (!g.present[j]) { continue; }
          let dx = P[i * 3] - P[j * 3];
          let dy = P[i * 3 + 1] - P[j * 3 + 1];
          let dz = P[i * 3 + 2] - P[j * 3 + 2];
          let d2 = dx * dx + dy * dy + dz * dz;
          if (d2 < 1e-6) { dx = hash01(String(i), j) - 0.5; dy = 0.1; dz = hash01(String(j), i) - 0.5; d2 = dx * dx + dy * dy + dz * dz; }
          const d = Math.sqrt(d2);
          let f = (F.rep * charge[i] * charge[j]) / d2;
          const gap = reach[i] + reach[j] + F.gap;
          if (d < gap) { f += F.coll * (gap - d); }
          dx /= d; dy /= d; dz /= d;
          force[i * 3] += dx * f; force[i * 3 + 1] += dy * f; force[i * 3 + 2] += dz * f;
          force[j * 3] -= dx * f; force[j * 3 + 1] -= dy * f; force[j * 3 + 2] -= dz * f;
        }
      }
      for (const [a, b, w] of g.links) {
        let dx = P[b * 3] - P[a * 3];
        let dy = P[b * 3 + 1] - P[a * 3 + 1];
        let dz = P[b * 3 + 2] - P[a * 3 + 2];
        const d = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-3;
        const rest = reach[a] + reach[b] + F.rest;
        const f = F.link * Math.min(2.5, 0.35 + Math.sqrt(w)) * (d - rest);
        dx /= d; dy /= d; dz /= d;
        force[a * 3] += dx * f; force[a * 3 + 1] += dy * f; force[a * 3 + 2] += dz * f;
        force[b * 3] -= dx * f; force[b * 3 + 1] -= dy * f; force[b * 3 + 2] -= dz * f;
      }
      const move = move0 * (1 - it / iters) + 0.04;
      for (let i = 0; i < n; i++) {
        if (!g.present[i] || i === userK) { continue; }
        const x = P[i * 3];
        const y = P[i * 3 + 1];
        const z = P[i * 3 + 2];
        let fx = force[i * 3] - F.grav * x;
        let fy = force[i * 3 + 1] - F.grav * y - F.flat * y;
        let fz = force[i * 3 + 2] - F.grav * z;
        if (home) {
          fx += homeK * (home[i * 3] - x);
          fy += homeK * (home[i * 3 + 1] - y);
          fz += homeK * (home[i * 3 + 2] - z);
        }
        fx *= F.step; fy *= F.step; fz *= F.step;
        const len = Math.sqrt(fx * fx + fy * fy + fz * fz);
        const k = len > move ? move / len : 1;
        P[i * 3] = x + fx * k;
        P[i * 3 + 1] = y + fy * k;
        P[i * 3 + 2] = z + fz * k;
      }
      for (let i = 0; i < n; i++) {
        if (!g.present[i] || i === userK) { continue; }
        const rr = Math.hypot(P[i * 3], P[i * 3 + 2]);
        const want = clearR + 0.6 * reach[i];
        if (rr < want) { const k = want / Math.max(rr, 1e-3); P[i * 3] *= k; P[i * 3 + 2] *= k; }
      }
      P[userK * 3] = 0; P[userK * 3 + 1] = 0; P[userK * 3 + 2] = 0;
    }
  }

  // Nothing hides behind the star or in front of it as the default camera sees it (a planet a
  // few px from that line, behind the star, would show through the soft star).
  // Applied to each solved keyframe only, so the layout is otherwise unchanged.
  function clearSightLine(P, g, only = -1) { // only: that one entity (one added later)
    const starR = g.present[userK] ? planetRadius(g.mass[userK]) : 0.5;
    for (let i = only >= 0 ? only : 0; i < (only >= 0 ? only + 1 : n); i++) {
      if (!g.present[i] || i === userK) { continue; }
      const along = P[i * 3] * camDir.x + P[i * 3 + 1] * camDir.y + P[i * 3 + 2] * camDir.z;
      let qx = P[i * 3] - along * camDir.x;
      let qy = P[i * 3 + 1] - along * camDir.y;
      let qz = P[i * 3 + 2] - along * camDir.z;
      const rr = Math.hypot(qx, qy, qz);
      const want = 1.4 * starR + 1.2 * planetRadius(g.mass[i]) + 0.8;
      if (rr >= want) { continue; }
      if (rr < 1e-3) { qx = camDir.z; qy = 0; qz = -camDir.x; } // straight behind: push sideways
      const k = want / Math.max(Math.hypot(qx, qy, qz), 1e-3);
      P[i * 3] = along * camDir.x + qx * k;
      P[i * 3 + 1] = along * camDir.y + qy * k;
      P[i * 3 + 2] = along * camDir.z + qz * k;
    }
  }

  // The global layout: everything as of now, from a deterministic sunflower start in the disc,
  // heaviest entities nearest the star.
  const finalGraph = graph(data.now);
  const order = E.map((e, k) => k).filter((k) => k !== userK).sort((a, b) => finalGraph.mass[b] - finalGraph.mass[a]);
  const home = new Float64Array(cap * 3);
  order.forEach((k, i) => {
    const a = i * 2.39996323;
    const r = 7 + 9 * Math.sqrt((i + 0.5) / order.length);
    home.set([Math.cos(a) * r, (hash01(E[k].id, 71) - 0.5) * 6, Math.sin(a) * r], k * 3);
  });
  relax(home, finalGraph, 420, null, 0, 1.6);

  // Keyframes, each warm-started from the previous one (a new entity starts at its home).
  const frames = [];
  let P = null;
  let wasPresent = new Uint8Array(n);
  for (const tau of times) {
    const g = graph(tau);
    const next = new Float64Array(cap * 3);
    for (let k = 0; k < n; k++) {
      const from = P && wasPresent[k] ? P : home;
      next[k * 3] = from[k * 3]; next[k * 3 + 1] = from[k * 3 + 1]; next[k * 3 + 2] = from[k * 3 + 2];
    }
    relax(next, g, P ? 36 : 120, home, 0.06, 0.5);
    const shown = Float64Array.from(next); // the next keyframe still warm-starts from the unadjusted solution
    clearSightLine(shown, g);
    frames.push({ tau, P: shown, present: g.present, mass: g.mass });
    P = next;
    wasPresent = g.present;
  }
  let extent = 0;
  let slab = 0;
  for (let k = 0; k < n; k++) {
    if (!finalGraph.present[k]) { continue; }
    extent = Math.max(extent, Math.hypot(home[k * 3], home[k * 3 + 2]) + ringReach(finalGraph.mass[k]));
  }
  for (const f of frames) {
    for (let k = 0; k < n; k++) { if (f.present[k]) { slab = Math.max(slab, Math.abs(f.P[k * 3 + 1]) + planetRadius(finalGraph.mass[k])); } }
  }
  // An entity added later (index k ≥ n: a pick or a selection outside the candidates): a home past
  // the others in the sunflower, then at each keyframe a short relax of that one body against the
  // others where they are (they do not move), warm-started from its place at the keyframe before.
  let added = 0;
  function addNode(k) {
    const mine = M.filter((mm) => mm.anchors.includes(k)); // in order of creation
    const i = order.length + added;
    added += 1;
    const a = i * 2.39996323;
    const r = 7 + 9 * Math.sqrt((i + 0.5) / Math.max(1, order.length));
    home.set([Math.cos(a) * r, (hash01(E[k].id, 71) - 0.5) * 6, Math.sin(a) * r], k * 3);
    let from = home;
    for (const f of frames) {
      let mass = 0;
      let here = false;
      for (const mm of mine) {
        if (mm.m.created_at_ms > f.tau) { break; }
        mass += strength(mm.m, f.tau).value;
        here = true;
      }
      f.mass[k] = mass;
      f.present[k] = here ? 1 : 0;
      if (!here) { continue; }
      f.P[k * 3] = from[k * 3]; f.P[k * 3 + 1] = from[k * 3 + 1]; f.P[k * 3 + 2] = from[k * 3 + 2];
      relaxOne(f, k, 30);
      clearSightLine(f.P, f, k);
      from = f.P;
      if (f.P2) { flatOne(f, k); } // the 2D layout is already made: a place in it too
    }
    finalGraph.mass[k] = frames[frames.length - 1].mass[k];
    finalGraph.present[k] = frames[frames.length - 1].present[k];
  }
  // The 2D layout (solveFlat), made once, when 2D is first needed, in slices of work (flatStep). Its
  // input: every entity laid out so far (the candidates and any added since) and the memories drawn
  // now, grouped by their anchors as the filaments group them; unit: world units per px at the 2D
  // best view of this viewport (the size of the names).
  let flatStats = null;
  let flatJob = null;
  function flatStart(unit) {
    const count = E.length;
    const groups = new Map();
    for (const mm of M) {
      if (mm.m.created_at_ms > data.now) { break; }
      if (mm.off || mm.anchors.length < 2) { continue; }
      const st = strength(mm.m, data.now);
      if (!st || st.value <= 0) { continue; }
      const members = mm.anchors.filter((k) => k !== userK).sort((a, b) => a - b);
      const hub = members.length < mm.anchors.length;
      const key = (hub ? "h" : "w") + members.join(".");
      if (!groups.has(key)) { groups.set(key, { members, hub, w: 0 }); }
      groups.get(key).w += st.value;
    }
    const names = E.map((ent) => String(data.displayName(ent.id)));
    flatJob = { count, ms: 0, steps: flatSteps({ frames, count, userK, extent, unit, names, bundles: [...groups.values()] }) };
  }
  // Works on the 2D layout for about `ms` (Infinity: to the end; the result does not depend on how it
  // is sliced) and says whether it is made. Then every keyframe has its P2, and an entity added while
  // it was being made gets its place in it as addNode gives one (flatOne).
  const flatClock = typeof performance === "object" ? () => performance.now() : () => Date.now();
  function flatStep(ms, unit) {
    if (flatStats) { return true; }
    if (!flatJob) { flatStart(unit); flatJob.startedAt = flatClock(); }
    const t0 = flatClock();
    let r = flatJob.steps.next();
    while (!r.done && flatClock() - t0 < ms) { r = flatJob.steps.next(); }
    const spent = flatClock() - t0;
    flatJob.ms += spent;
    flatJob.slices = (flatJob.slices || 0) + 1;
    flatJob.longest = Math.max(flatJob.longest || 0, spent);
    if (!r.done) { return false; }
    frames.forEach((f, i) => { f.P2 = r.value.P2[i]; });
    for (let k = flatJob.count; k < E.length; k++) {
      for (const f of frames) { if (f.present[k]) { flatOne(f, k); } }
    }
    const round = (v) => Math.round(v * 1000) / 1000;
    // ms: the work in all; slices, longest: how it was spread (the longest slice in ms); startedAt,
    // madeAt: the page clock when it began and ended
    flatStats = {
      ...r.value.stats, ms: round(flatJob.ms), slices: flatJob.slices, longest: round(flatJob.longest),
      startedAt: round(flatJob.startedAt), madeAt: round(flatClock()),
    };
    flatStats.planets = frames[frames.length - 1].present.reduce((a, b) => a + b, 0);
    flatJob = null;
    return true;
  }
  // An entity added after the 2D layout: at each keyframe its place seen from above, then a short
  // push off the others in the plane (they do not move), held near that place.
  function flatOne(f, k) {
    const x0 = f.P[k * 3] * FLAT_RIGHT.x + f.P[k * 3 + 2] * FLAT_RIGHT.z;
    const y0 = f.P[k * 3] * TOP_UP.x + f.P[k * 3 + 2] * TOP_UP.z;
    let x = x0;
    let y = y0;
    const reachK = ringReach(f.mass[k]);
    const clearR = f.present[userK] ? 2.6 * planetRadius(f.mass[userK]) + 2.2 : 4;
    const P2 = f.P2;
    for (let it = 0; it < 12; it++) {
      let fx = 0.08 * (x0 - x);
      let fy = 0.08 * (y0 - y);
      for (let j = 0; j < E.length; j++) {
        if (j === k || !f.present[j]) { continue; }
        const dx = x - (P2[j * 3] * FLAT_RIGHT.x + P2[j * 3 + 2] * FLAT_RIGHT.z);
        const dy = y - (P2[j * 3] * TOP_UP.x + P2[j * 3 + 2] * TOP_UP.z);
        const gap = (reachK + ringReach(f.mass[j])) * 0.8 + 0.3;
        if (Math.abs(dx) >= gap || Math.abs(dy) >= gap) { continue; }
        const d = Math.sqrt(dx * dx + dy * dy) || 1e-3;
        if (d < gap) { fx += (dx / d) * (gap - d) * 0.5; fy += (dy / d) * (gap - d) * 0.5; }
      }
      x += fx; y += fy;
      const rr = Math.hypot(x, y);
      const want = clearR + 0.6 * reachK;
      if (rr < want) { const q = want / Math.max(rr, 1e-3); x *= q; y *= q; }
    }
    P2[k * 3] = x * FLAT_RIGHT.x + y * TOP_UP.x;
    P2[k * 3 + 1] = f.P[k * 3 + 1];
    P2[k * 3 + 2] = x * FLAT_RIGHT.z + y * TOP_UP.z;
  }
  function relaxOne(f, k, iters) {
    const P = f.P;
    const reachK = ringReach(f.mass[k]);
    const chargeK = 1 + 0.12 * Math.sqrt(f.mass[k]);
    const clearR = f.present[userK] ? 2.6 * planetRadius(f.mass[userK]) + 2.2 : 4;
    for (let it = 0; it < iters; it++) {
      let fx = 0; let fy = 0; let fz = 0;
      for (let j = 0; j < E.length; j++) {
        if (j === k || !f.present[j]) { continue; }
        let dx = P[k * 3] - P[j * 3];
        let dy = P[k * 3 + 1] - P[j * 3 + 1];
        let dz = P[k * 3 + 2] - P[j * 3 + 2];
        let d2 = dx * dx + dy * dy + dz * dz;
        if (d2 < 1e-6) { dx = hash01(String(k), j) - 0.5; dy = 0.1; dz = hash01(String(j), k) - 0.5; d2 = dx * dx + dy * dy + dz * dz; }
        const d = Math.sqrt(d2);
        let push = (F.rep * chargeK * (1 + 0.12 * Math.sqrt(f.mass[j]))) / d2;
        const gap = reachK + ringReach(f.mass[j]) + F.gap;
        if (d < gap) { push += F.coll * (gap - d); }
        fx += (dx / d) * push; fy += (dy / d) * push; fz += (dz / d) * push;
      }
      const x = P[k * 3]; const y = P[k * 3 + 1]; const z = P[k * 3 + 2];
      fx = (fx - F.grav * x + 0.06 * (home[k * 3] - x)) * F.step;
      fy = (fy - F.grav * y - F.flat * y + 0.06 * (home[k * 3 + 1] - y)) * F.step;
      fz = (fz - F.grav * z + 0.06 * (home[k * 3 + 2] - z)) * F.step;
      const move = 0.5 * (1 - it / iters) + 0.04;
      const len = Math.sqrt(fx * fx + fy * fy + fz * fz);
      const s = len > move ? move / len : 1;
      P[k * 3] = x + fx * s; P[k * 3 + 1] = y + fy * s; P[k * 3 + 2] = z + fz * s;
      const rr = Math.hypot(P[k * 3], P[k * 3 + 2]);
      const want = clearR + 0.6 * reachK;
      if (rr < want) { const q = want / Math.max(rr, 1e-3); P[k * 3] *= q; P[k * 3 + 2] *= q; }
    }
  }
  // flatStep(ms, unit): works on the 2D layout (frames[i].P2), true once it is made; flatStats(): its
  // counts, or null before it is made
  return { frames, extent, slab, mass: finalGraph.mass, addNode, flatStep, flatStats: () => flatStats };
}

/* The 2D layout --------------------------------------------------------------------------------
   The 3D layout seen from straight above tangles: ring systems that miss each other in depth
   overlap, lines run through planets and names, and nothing in it looks at crossings. 2D lays the
   planets out again in the plane, starting from the 3D web seen from above (as of now) and staying
   near it, so the switch moves each planet only a short way, and every planet keeps its side of the
   star and its neighbours:
   1. a short collision relax in the plane, held to the projection by a spring;
   2. a local search, planet by planet (the worst placed first, then the heaviest, then by index),
      over a few spots round each, that lowers crossings (between the web's lines 1, a line from the
      star against one 0.35), ring systems and names on each other or on a body, lines through a body
      or a name, plus the squared distance from the projection; at most 3 passes, bounded by a count
      of operations (not a clock), so the same store always gives the same picture. A large store
      counts crossings among its strongest lines only (FLAT_SEGMENTS), and there a move costs more
      (by the square root of all its lines over those counted), as the lines it does not count cross
      what they cross wherever the planet goes;
   3. back in time, keyframe by keyframe: each starts from its projection plus the correction of the
      keyframe after it (a planet's 2D place minus its projection), then a short relax off ring
      systems, bodies and names, the correction changing by at most FLAT_STEP per keyframe, so the 2D
      web changes over time as calmly as the 3D one and an earlier moment gets no overlaps the
      correction would bring.
   Lines are modelled straight (the filaments bow a little), a name as a box under its body at the
   size it has in this viewport's 2D best view (unit), a little apart from the other names; the
   label layer still places the names.
   In: frames ({P, present, mass} per keyframe, the last one now), count (the entities laid out),
   userK, extent (the web's radius), unit (world units per px at the 2D best view; by default the
   desktop's), names (by index), bundles ({members (sorted, not the user),
   hub (the user is an anchor too), w (summed strength)}: the memories drawn now, grouped as the
   filaments group them). Out: {P2 (per keyframe: x, z in the plane, y kept from 3D), stats}. */
const FLAT_SEGMENTS = 220;   // lines in the crossing count (the star's own lines first, then the strongest)
const FLAT_BUDGET = 6e6;     // operations of the local search (pair tests), whatever the store's size
const FLAT_REACH = 2.2;      // the farthest a planet moves from its projection, in ring reaches
const FLAT_STEP = 0.5;       // the most a planet's correction changes from one keyframe to the one before
const FLAT_NAME_GAP = 4;     // px between two names
const FLAT_WEIGHTS = Object.freeze({
  cross: 1, crossStar: 0.35, ring: 2, name: 1.5, thruBody: 0.5, thruName: 0.3, thruNameStar: 0.15, move: 0.12,
});
export function solveFlat(opts) {
  const clock = typeof performance === "object" ? () => performance.now() : () => Date.now();
  const tStart = clock();
  const steps = flatSteps(opts);
  let r = steps.next();
  while (!r.done) { r = steps.next(); }
  r.value.stats.ms = Math.round((clock() - tStart) * 1000) / 1000;
  return r.value;
}
// solveFlat's work as a generator: it yields after each step (a ring of spots or a planet in the
// search, a keyframe), so the page can spread it over idle moments (flatStep)
function* flatSteps({ frames, count: n, userK, extent, unit, names, bundles: groups }) {
  const W = FLAT_WEIGHTS;
  const last = frames[frames.length - 1];
  const cap = last.present.length;
  const mass = last.mass;
  const pres = last.present;
  const RX = FLAT_RIGHT;
  const TU = TOP_UP;
  const sx = (P, k) => P[k * 3] * RX.x + P[k * 3 + 2] * RX.z;
  const sy = (P, k) => P[k * 3] * TU.x + P[k * 3 + 2] * TU.z;

  // footprints: the ring system as the best view frames it, the body, the name's box below it
  const u = unit > 0 ? unit : extent / 370; // world units per px at the 2D best view (the desktop's: about extent / 370)
  const nameGap = (FLAT_NAME_GAP * u) / 2; // each name's half of the room kept between two names
  const reach = new Float64Array(n);
  const body = new Float64Array(n);
  const nameW = new Float64Array(n);
  const nameOff = new Float64Array(n);
  const nameH = 17 * u;
  for (let k = 0; k < n; k++) {
    reach[k] = ringReach(mass[k]) * 0.8;
    body[k] = planetRadius(mass[k]);
    let px = 10;
    for (const ch of names[k] || "") { px += ch.codePointAt(0) > 0x2e80 ? 13 : 7.4; }
    nameW[k] = Math.min(px, 300) * u;
    nameOff[k] = body[k] * 1.12 + 0.25;
  }
  const clearR = pres[userK] ? 2.6 * planetRadius(mass[userK]) + 2.2 : 4;
  const clearOf = (k) => clearR + 0.6 * ringReach(mass[k]);
  const shown = [];
  for (let k = 0; k < n; k++) { if (pres[k]) { shown.push(k); } }

  // the lines: a memory with the user and one other is a line from the star; two others, a line
  // between them; more, or the user and two or more, branches to a junction (id cap + bundle), the
  // user's with a spoke from the star
  const radial = groups.filter((g) => g.hub && g.members.length === 1);
  const rest = groups.filter((g) => g.members.length >= 2)
    .sort((a, b) => b.w - a.w || (a.members.join(".") < b.members.join(".") ? -1 : 1));
  const bundles = [];
  let segN = radial.length;
  let segAll = radial.length;
  for (const g of rest) {
    const add = !g.hub && g.members.length === 2 ? 1 : g.members.length + (g.hub ? 1 : 0);
    segAll += add;
    if (segN + add > FLAT_SEGMENTS) { continue; }
    bundles.push(g);
    segN += add;
  }
  // a store with more lines than the search sees: moving a planet far costs more, as the lines it
  // does not see cross what they cross wherever it goes
  const moveW = W.move * Math.sqrt(segAll / Math.max(1, segN));
  const sA = []; const sB = []; const sK = [];
  bundles.forEach((g, bi) => {
    if (!g.hub && g.members.length === 2) { sA.push(g.members[0]); sB.push(g.members[1]); sK.push(0); return; }
    for (const k of g.members) { sA.push(k); sB.push(cap + bi); sK.push(0); }
    if (g.hub) { sA.push(userK); sB.push(cap + bi); sK.push(1); }
  });
  for (const g of radial) { sA.push(userK); sB.push(g.members[0]); sK.push(1); }
  const S = sA.length;
  // the lines that move with each planet: its own and those of every junction it branches to
  const segOf = Array.from({ length: n }, () => []);
  const junctionsOf = Array.from({ length: n }, () => []);
  bundles.forEach((g, bi) => { if (g.members.length > 2 || g.hub) { for (const k of g.members) { junctionsOf[k].push(bi); } } });
  for (let s = 0; s < S; s++) {
    const seen = new Set();
    for (const e of [sA[s], sB[s]]) {
      for (const k of e < cap ? [e] : bundles[e - cap].members) { if (!seen.has(k)) { seen.add(k); segOf[k].push(s); } }
    }
  }

  const X = new Float64Array(n); const Y = new Float64Array(n);
  const pX = new Float64Array(n); const pY = new Float64Array(n);
  for (let k = 0; k < n; k++) { X[k] = pX[k] = sx(last.P, k); Y[k] = pY[k] = sy(last.P, k); }
  const JX = new Float64Array(bundles.length); const JY = new Float64Array(bundles.length);
  function placeJ(bi) {
    const ms = bundles[bi].members;
    let x = 0; let y = 0;
    for (const k of ms) { x += X[k]; y += Y[k]; }
    x /= ms.length; y /= ms.length;
    if (bundles[bi].hub) { x *= 0.84; y *= 0.84; } // as placeBonds: a hub junction leans 0.16 toward the star
    JX[bi] = x; JY[bi] = y;
  }
  const ex = (e) => (e < cap ? X[e] : JX[e - cap]);
  const ey = (e) => (e < cap ? Y[e] : JY[e - cap]);
  // each line's box, kept up to date as its ends move
  const bx0 = new Float64Array(S); const bx1 = new Float64Array(S); const by0 = new Float64Array(S); const by1 = new Float64Array(S);
  function boxSeg(s) {
    const ax = ex(sA[s]); const ay = ey(sA[s]); const bx = ex(sB[s]); const by = ey(sB[s]);
    bx0[s] = Math.min(ax, bx); bx1[s] = Math.max(ax, bx); by0[s] = Math.min(ay, by); by1[s] = Math.max(ay, by);
  }
  function moved(i) {
    for (const bi of junctionsOf[i]) { placeJ(bi); }
    for (const s of segOf[i]) { boxSeg(s); }
  }

  let ops = 0;
  const orient = (ax, ay, bx, by, cx, cy) => (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
  function crossW(s, t) { // two lines that cross (not at a shared end; two lines from the star never count)
    const a1 = sA[s]; const b1 = sB[s]; const a2 = sA[t]; const b2 = sB[t];
    if (a1 === a2 || a1 === b2 || b1 === a2 || b1 === b2 || (sK[s] && sK[t])) { return 0; }
    if (bx1[s] < bx0[t] || bx1[t] < bx0[s] || by1[s] < by0[t] || by1[t] < by0[s]) { return 0; }
    const ax = ex(a1); const ay = ey(a1); const bx = ex(b1); const by = ey(b1);
    const cx = ex(a2); const cy = ey(a2); const dx = ex(b2); const dy = ey(b2);
    if (orient(ax, ay, bx, by, cx, cy) * orient(ax, ay, bx, by, dx, dy) >= 0) { return 0; }
    if (orient(cx, cy, dx, dy, ax, ay) * orient(cx, cy, dx, dy, bx, by) >= 0) { return 0; }
    return sK[s] || sK[t] ? W.crossStar : W.cross;
  }
  function through(s, j) { // the line passes through body j (not one of its ends) or the name under it
    if (sA[s] === j || sB[s] === j) { return 0; }
    let c = 0;
    const r = body[j] * 1.3 + 0.2;
    const x = X[j]; const y = Y[j];
    if (bx0[s] < x + r && bx1[s] > x - r && by0[s] < y + r && by1[s] > y - r) {
      const ax = ex(sA[s]); const ay = ey(sA[s]); const vx = ex(sB[s]) - ax; const vy = ey(sB[s]) - ay;
      const l2 = vx * vx + vy * vy || 1e-9;
      const q = Math.max(0, Math.min(1, ((x - ax) * vx + (y - ay) * vy) / l2));
      const dx = ax + q * vx - x; const dy = ay + q * vy - y;
      if (dx * dx + dy * dy < r * r) { c += W.thruBody; }
    }
    // the name's box (Liang-Barsky clip of the line against it)
    const nx0 = x - nameW[j] / 2; const nx1 = x + nameW[j] / 2; const ny1 = y - nameOff[j]; const ny0 = ny1 - nameH;
    if (bx1[s] < nx0 || bx0[s] > nx1 || by1[s] < ny0 || by0[s] > ny1) { return c; }
    const ax = ex(sA[s]); const ay = ey(sA[s]); const dx = ex(sB[s]) - ax; const dy = ey(sB[s]) - ay;
    let t0 = 0; let t1 = 1;
    const clip = (p, q) => {
      if (p === 0) { return q >= 0; }
      const r2 = q / p;
      if (p < 0) { if (r2 > t1) { return false; } if (r2 > t0) { t0 = r2; } } else { if (r2 < t0) { return false; } if (r2 < t1) { t1 = r2; } }
      return true;
    };
    if (clip(-dx, ax - nx0) && clip(dx, nx1 - ax) && clip(-dy, ay - ny0) && clip(dy, ny1 - ay)) { c += sK[s] ? W.thruNameStar : W.thruName; }
    return c;
  }
  const ovl = (ax0, ax1, ay0, ay1, bx0_, bx1_, by0_, by1_) => {
    const w = Math.min(ax1, bx1_) - Math.max(ax0, bx0_); const h = Math.min(ay1, by1_) - Math.max(ay0, by0_);
    if (w <= 0 || h <= 0) { return 0; }
    return (w * h) / Math.min((ax1 - ax0) * (ay1 - ay0), (bx1_ - bx0_) * (by1_ - by0_));
  };
  function overlap(i, j) { // ring systems on each other, a name on the other's body, names on each other
    const ri = reach[i]; const rj = reach[j];
    const hi = Math.max(ri, nameW[i] / 2 + nameGap); const hj = Math.max(rj, nameW[j] / 2 + nameGap);
    if (Math.abs(X[i] - X[j]) >= hi + hj) { return 0; }
    const lowI = Math.max(ri, nameOff[i] + nameH + nameGap); const lowJ = Math.max(rj, nameOff[j] + nameH + nameGap);
    if (Y[i] - lowI >= Y[j] + rj || Y[j] - lowJ >= Y[i] + ri) { return 0; }
    let c = W.ring * ovl(X[i] - ri, X[i] + ri, Y[i] - ri, Y[i] + ri, X[j] - rj, X[j] + rj, Y[j] - rj, Y[j] + rj);
    const ix0 = X[i] - nameW[i] / 2; const ix1 = X[i] + nameW[i] / 2; const iy1 = Y[i] - nameOff[i]; const iy0 = iy1 - nameH;
    const jx0 = X[j] - nameW[j] / 2; const jx1 = X[j] + nameW[j] / 2; const jy1 = Y[j] - nameOff[j]; const jy0 = jy1 - nameH;
    c += W.name * ovl(ix0, ix1, iy0, iy1, X[j] - body[j], X[j] + body[j], Y[j] - body[j], Y[j] + body[j]);
    c += W.name * ovl(jx0, jx1, jy0, jy1, X[i] - body[i], X[i] + body[i], Y[i] - body[i], Y[i] + body[i]);
    c += W.name * ovl(ix0 - nameGap, ix1 + nameGap, iy0 - nameGap, iy1 + nameGap, jx0 - nameGap, jx1 + nameGap, jy0 - nameGap, jy1 + nameGap);
    return c;
  }
  const meanReach = reach.reduce((a, b) => a + b, 0) / Math.max(1, n);
  const sc2 = meanReach * meanReach || 1;
  const mark = new Int32Array(S);
  let stamp = 0;
  function nodeCost(i, withMove) { // everything planet i takes part in
    stamp += 1;
    const mine = segOf[i];
    for (const s of mine) { mark[s] = stamp; }
    let c = 0;
    for (const s of mine) {
      for (let t = 0; t < S; t++) { if (mark[t] !== stamp || t > s) { c += crossW(s, t); } }
      for (const j of shown) { c += through(s, j); }
      ops += S + shown.length;
    }
    for (let t = 0; t < S; t++) { if (mark[t] !== stamp) { c += through(t, i); } }
    for (const j of shown) { if (j !== i) { c += overlap(i, j); } }
    ops += S + shown.length;
    if (withMove) { c += (moveW * ((X[i] - pX[i]) ** 2 + (Y[i] - pY[i]) ** 2)) / sc2; }
    return c;
  }
  function totals() { // the counts, for the debug readout and the tests
    let crossWeb = 0; let crossStar = 0; let rings = 0; let thru = 0; let thruName = 0;
    for (let s = 0; s < S; s++) { for (let t = s + 1; t < S; t++) { const w = crossW(s, t); if (w === W.cross) { crossWeb += 1; } else if (w) { crossStar += 1; } } }
    for (let a = 0; a < shown.length; a++) {
      for (let b = a + 1; b < shown.length; b++) {
        const i = shown[a]; const j = shown[b];
        const ri = reach[i]; const rj = reach[j];
        if (ovl(X[i] - ri, X[i] + ri, Y[i] - ri, Y[i] + ri, X[j] - rj, X[j] + rj, Y[j] - rj, Y[j] + rj) > 0) { rings += 1; }
      }
    }
    for (let s = 0; s < S; s++) {
      for (const j of shown) {
        const c = through(s, j);
        if (c >= W.thruBody) { thru += 1; }
        if (c > 0 && Math.abs(c - W.thruBody) > 1e-9) { thruName += 1; }
      }
    }
    return { crossWeb, crossStar, rings, thru, thruName };
  }

  // 1. a collision relax in the plane (footprints that missed each other only in depth), held near
  // the projection
  function collide(Xa, Ya, ax, ay, iters, present, ms) {
    const rch = new Float64Array(n);
    for (let k = 0; k < n; k++) { rch[k] = ringReach(ms[k]); }
    const cr = present[userK] ? 2.6 * planetRadius(ms[userK]) + 2.2 : 4;
    for (let it = 0; it < iters; it++) {
      for (let i = 0; i < n; i++) {
        if (!present[i] || i === userK) { continue; }
        let fx = 0.08 * (ax[i] - Xa[i]); let fy = 0.08 * (ay[i] - Ya[i]);
        for (let j = 0; j < n; j++) {
          if (j === i || !present[j]) { continue; }
          const dx = Xa[i] - Xa[j]; const dy = Ya[i] - Ya[j];
          const gap = (rch[i] + rch[j]) * 0.8 + 0.3;
          if (dx >= gap || dx <= -gap || dy >= gap || dy <= -gap) { continue; }
          const d = Math.sqrt(dx * dx + dy * dy) || 1e-3;
          if (d < gap) { fx += (dx / d) * (gap - d) * 0.5; fy += (dy / d) * (gap - d) * 0.5; }
        }
        Xa[i] += fx; Ya[i] += fy;
        const rr = Math.hypot(Xa[i], Ya[i]); const want = cr + 0.6 * rch[i];
        if (rr < want) { const q = want / Math.max(rr, 1e-3); Xa[i] *= q; Ya[i] *= q; }
      }
    }
  }
  // a keyframe's relax (step 3): ring systems off each other, each name off the other bodies and
  // names (pushed the shorter way out), the star's clear disc kept, held to (ax, ay). Only overlaps
  // that the 3D web seen from above (qx, qy) does not have are undone (two ring systems that overlap
  // there need only be as far apart as they are there): the correction must not add any, and a
  // crowded store is not pushed about at every keyframe.
  function settle(Xa, Ya, ax, ay, qx, qy, present, ms) {
    const rch = new Float64Array(n); const bod = new Float64Array(n); const low = new Float64Array(n);
    const hw = new Float64Array(n); const up = new Float64Array(n); const dn = new Float64Array(n); // each footprint's box
    for (let k = 0; k < n; k++) {
      rch[k] = ringReach(ms[k]) * 0.8;
      bod[k] = planetRadius(ms[k]);
      low[k] = bod[k] * 1.12 + 0.25;
      hw[k] = Math.max(rch[k] + 0.15, nameW[k] / 2 + nameGap, bod[k] * 1.1);
      up[k] = Math.max(rch[k] + 0.15, bod[k] * 1.1);
      dn[k] = Math.max(rch[k] + 0.15, low[k] + nameH + nameGap);
    }
    const cr = present[userK] ? 2.6 * planetRadius(ms[userK]) + 2.2 : 4;
    const acc = new Float64Array(2); // the push on the planet being moved (x, y)
    // box a (x a0..a1, y b0..b1) out of box c (c0..c1, d0..d1), unless a moved by (rx, ry), as it
    // sits against c seen from above, overlaps c too
    const push = (a0, a1, b0, b1, c0, c1, d0, d1, rx, ry) => {
      const w = Math.min(a1, c1) - Math.max(a0, c0); const h = Math.min(b1, d1) - Math.max(b0, d0);
      if (w <= 0 || h <= 0) { return; }
      if (Math.min(a1 + rx, c1) - Math.max(a0 + rx, c0) > 0 && Math.min(b1 + ry, d1) - Math.max(b0 + ry, d0) > 0) { return; }
      if (w < h) { acc[0] += 0.5 * w * (a0 + a1 >= c0 + c1 ? 1 : -1); } else { acc[1] += 0.5 * h * (b0 + b1 >= d0 + d1 ? 1 : -1); }
    };
    // the first pass looks at every planet, each later one only at those still pushed off another
    const live = [];
    for (let k = 0; k < n; k++) { if (present[k]) { live.push(k); } }
    let active = live.filter((k) => k !== userK);
    for (let it = 0; it < 6 && active.length; it++) {
      const next = [];
      for (const i of active) {
        acc[0] = 0; acc[1] = 0;
        const xi = Xa[i]; const yi = Ya[i];
        const ix0 = xi - nameW[i] / 2 - nameGap; const ix1 = xi + nameW[i] / 2 + nameGap;
        const iy1 = yi - low[i] + nameGap; const iy0 = yi - low[i] - nameH - nameGap;
        for (const j of live) {
          if (j === i) { continue; }
          const xj = Xa[j]; const yj = Ya[j];
          const dx = xi - xj; const dy = yi - yj; const lim = hw[i] + hw[j];
          if (dx >= lim || dx <= -lim || dy >= dn[i] + up[j] || -dy >= dn[j] + up[i]) { continue; }
          const rx = qx[i] - xi - (qx[j] - xj); const ry = qy[i] - yi - (qy[j] - yj);
          const full = rch[i] + rch[j] + 0.3; const d2 = dx * dx + dy * dy;
          if (d2 < full * full) {
            const qdx = qx[i] - qx[j]; const qdy = qy[i] - qy[j];
            const gap = Math.min(full, Math.sqrt(qdx * qdx + qdy * qdy));
            const d = Math.sqrt(d2) || 1e-3;
            if (d < gap) { acc[0] += (dx / d) * (gap - d) * 0.5; acc[1] += (dy / d) * (gap - d) * 0.5; }
          }
          const bj = bod[j] * 1.1; const bi = bod[i] * 1.1;
          const jx0 = xj - nameW[j] / 2 - nameGap; const jx1 = xj + nameW[j] / 2 + nameGap;
          const jy1 = yj - low[j] + nameGap; const jy0 = yj - low[j] - nameH - nameGap;
          push(ix0, ix1, iy0, iy1, xj - bj, xj + bj, yj - bj, yj + bj, rx, ry); // i's name off j's body
          push(xi - bi, xi + bi, yi - bi, yi + bi, jx0, jx1, jy0, jy1, rx, ry); // i's body off j's name
          push(ix0, ix1, iy0, iy1, jx0, jx1, jy0, jy1, rx, ry); // the two names apart
        }
        let still = Math.abs(acc[0]) < 1e-4 && Math.abs(acc[1]) < 1e-4;
        Xa[i] += acc[0] + 0.05 * (ax[i] - xi); Ya[i] += acc[1] + 0.05 * (ay[i] - yi);
        const rr = Math.hypot(Xa[i], Ya[i]); const want = cr + 0.75 * rch[i];
        if (rr < want) { const q = want / Math.max(rr, 1e-3); Xa[i] *= q; Ya[i] *= q; still = false; }
        if (!still) { next.push(i); }
      }
      active = next;
    }
  }
  bundles.forEach((g, bi) => placeJ(bi));
  for (let s = 0; s < S; s++) { boxSeg(s); }
  const before = totals();
  collide(X, Y, pX, pY, 40, pres, mass);
  for (const k of shown) { // never farther than FLAT_REACH from the projection
    const far = FLAT_REACH * ringReach(mass[k]);
    const d = Math.hypot(X[k] - pX[k], Y[k] - pY[k]);
    if (d > far) { X[k] = pX[k] + ((X[k] - pX[k]) * far) / d; Y[k] = pY[k] + ((Y[k] - pY[k]) * far) / d; }
  }
  bundles.forEach((g, bi) => placeJ(bi));
  for (let s = 0; s < S; s++) { boxSeg(s); }

  yield;

  // 2. the local search: each planet tries its projection and spots round where it is (8
  // directions; 4 radii in the first pass, the 2 nearest after), within reach of its projection
  const RADII = [0.3, 0.6, 1.0, 1.6];
  let passes = 0;
  for (let pass = 0; pass < 3 && ops < FLAT_BUDGET; pass++) {
    passes += 1;
    const order = [];
    for (const i of shown) { if (i !== userK) { order.push([nodeCost(i, false), mass[i], i]); } }
    order.sort((a, b) => b[0] - a[0] || b[1] - a[1] || a[2] - b[2]);
    const radii = pass === 0 ? RADII : RADII.slice(0, 2);
    let improved = 0;
    for (const [bad, , i] of order) {
      if (bad <= 1e-9 || ops >= FLAT_BUDGET) { continue; }
      const x0 = X[i]; const y0 = Y[i];
      let best = nodeCost(i, true); let bx = x0; let by = y0;
      const far = FLAT_REACH * ringReach(mass[i]);
      const step = reach[i] * 2;
      const tryAt = (cx, cy) => {
        if (Math.hypot(cx, cy) < clearOf(i) || Math.hypot(cx - pX[i], cy - pY[i]) > far) { return; }
        X[i] = cx; Y[i] = cy;
        moved(i);
        const c = nodeCost(i, true);
        if (c < best - 1e-6) { best = c; bx = cx; by = cy; }
      };
      if (x0 !== pX[i] || y0 !== pY[i]) { tryAt(pX[i], pY[i]); }
      for (const r of radii) {
        for (let a = 0; a < 8; a++) { tryAt(x0 + Math.cos((a * Math.PI) / 4) * r * step, y0 + Math.sin((a * Math.PI) / 4) * r * step); }
        yield; // (a pause between rings of spots: nothing outside reads X, Y meanwhile)
      }
      X[i] = bx; Y[i] = by;
      moved(i);
      if (bx !== x0 || by !== y0) { improved += 1; }
      yield;
    }
    if (!improved) { break; }
  }
  const after = totals();
  let moveSum = 0; let moveMax = 0; let moveN = 0;
  for (const k of shown) {
    if (k === userK) { continue; }
    const d = Math.hypot(X[k] - pX[k], Y[k] - pY[k]);
    moveSum += d; moveMax = Math.max(moveMax, d); moveN += 1;
  }

  // 3. back in time from now (see above): the correction now is the search's result
  const offX = new Float64Array(n); const offY = new Float64Array(n);
  for (let k = 0; k < n; k++) { offX[k] = X[k] - pX[k]; offY[k] = Y[k] - pY[k]; }
  const fx = new Float64Array(n); const fy = new Float64Array(n);
  const ax = new Float64Array(n); const ay = new Float64Array(n);
  const qx = new Float64Array(n); const qy = new Float64Array(n); // the keyframe seen from above
  const P2 = new Array(frames.length);
  let changeSum = 0; let changeMax = 0; let changeN = 0;
  for (let fi = frames.length - 1; fi >= 0; fi--) {
    const f = frames[fi];
    if (fi === frames.length - 1) {
      fx.set(X); fy.set(Y);
    } else {
      for (let k = 0; k < n; k++) {
        qx[k] = sx(f.P, k); qy[k] = sy(f.P, k);
        ax[k] = fx[k] = qx[k] + offX[k];
        ay[k] = fy[k] = qy[k] + offY[k];
      }
      settle(fx, fy, ax, ay, qx, qy, f.present, f.mass);
      for (let k = 0; k < n; k++) {
        if (!f.present[k] || k === userK) { continue; }
        let cx = fx[k] - qx[k] - offX[k]; let cy = fy[k] - qy[k] - offY[k];
        const c = Math.hypot(cx, cy);
        if (c > FLAT_STEP) { cx *= FLAT_STEP / c; cy *= FLAT_STEP / c; }
        let ox = offX[k] + cx; let oy = offY[k] + cy;
        const far = FLAT_REACH * ringReach(mass[k]); const d = Math.hypot(ox, oy);
        if (d > far) { ox *= far / d; oy *= far / d; }
        const ch = Math.hypot(ox - offX[k], oy - offY[k]);
        changeSum += ch; changeMax = Math.max(changeMax, ch); changeN += 1;
        offX[k] = ox; offY[k] = oy;
        fx[k] = qx[k] + ox; fy[k] = qy[k] + oy;
      }
    }
    const out = Float64Array.from(f.P);
    for (let k = 0; k < n; k++) {
      out[k * 3] = fx[k] * RX.x + fy[k] * TU.x;
      out[k * 3 + 2] = fx[k] * RX.z + fy[k] * TU.z;
    }
    P2[fi] = out;
    yield;
  }
  const round = (v) => Math.round(v * 1000) / 1000;
  return {
    P2,
    stats: {
      before, after, passes, ops, segments: S, nodes: shown.length,
      moveMean: round(moveSum / Math.max(1, moveN)), moveMax: round(moveMax),
      // how much the corrections changed from keyframe to keyframe going back in time (step 3)
      carryMean: round(changeSum / Math.max(1, changeN)), carryMax: round(changeMax),
    },
  };
}

/* Each entity's worldline: its keyframe positions, each pushed into the past along the time
   axis by how long before now it was. The planet sits on it; its wake follows it back.
   key "P2": the same through the 2D layout's keyframes. */
function buildPath(entity, frames, k, now, key = "P") {
  const pts = [];
  const times = [];
  const push = (tau, P) => {
    const back = ((now - tau) / MONTH) * TRAIL;
    pts.push(new THREE.Vector3(P[k * 3], P[k * 3 + 1], P[k * 3 + 2]).addScaledVector(PAST, back));
    times.push(tau);
  };
  let started = false;
  for (const f of frames) {
    if (!f.present[k]) { continue; }
    if (!started) {
      started = true;
      if (entity.first < f.tau - DAY) { push(entity.first, f[key]); }
    }
    push(f.tau, f[key]);
  }
  if (pts.length < 2) { // known only for the last few days: a short stub into the past
    pts.unshift(pts[0].clone().addScaledVector(PAST, 0.4));
    times.unshift(times[0] - (0.4 / TRAIL) * MONTH);
  }
  return { pts, times, curve: new THREE.CatmullRomCurve3(pts, false, "centripetal") };
}

/* Where along the worldline (curve parameter) an entity is at time τ. */
function pathU(path, tau) {
  const ts = path.times;
  const n = ts.length - 1;
  if (tau <= ts[0]) { return 0; }
  if (tau >= ts[n]) { return 1; }
  let lo = 0;
  let hi = n;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (ts[mid] <= tau) { lo = mid; } else { hi = mid; } }
  return (lo + (tau - ts[lo]) / Math.max(1, ts[hi] - ts[lo])) / n;
}

/* "T 2026.10.01": the moment as a spacetime coordinate, at the moment's granularity. */
function momentCode(ms, granularity) {
  const d = new Date(ms);
  const pad = (v) => String(v).padStart(2, "0");
  if (granularity === "year") { return `T ${d.getFullYear()}`; }
  if (granularity === "month") { return `T ${d.getFullYear()}.${pad(d.getMonth() + 1)}`; }
  return `T ${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
}

function ensureStyles() {
  if (document.querySelector("link[data-web-view]")) { return; }
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./web.css", import.meta.url).href;
  link.dataset.webView = "1";
  document.head.appendChild(link);
}

/* Spacetime fabric ------------------------------------------------------------------------
   A faint cool grid under the web (a dense plane displaced on the GPU): a gravity well under
   each planet (depth and width from its radius), troughs along the strongest bonds, light
   pooling under the bodies, and ripples: slow rings expanding from the star, plus a stronger
   pulse whenever the moment changes. Lines are anti-aliased (fwidth) and thin out where they
   would crowd; the rim fades into the dark. */
const MAX_WELLS = 32;
const MAX_TROUGHS = 40;

function createFabric(stage, { radius, y, grid }) {
  const geo = new THREE.PlaneGeometry(radius * 2, radius * 2, 220, 220);
  geo.rotateX(-Math.PI / 2);
  const wells = Array.from({ length: MAX_WELLS }, () => new THREE.Vector4(0, 0, 0, 1));
  const pools = Array.from({ length: MAX_WELLS }, () => new THREE.Vector3());
  const ta = Array.from({ length: MAX_TROUGHS }, () => new THREE.Vector4(0, 0, 0, 1));
  const tb = Array.from({ length: MAX_TROUGHS }, () => new THREE.Vector2());
  const uniforms = {
    uWells: { value: wells }, uPools: { value: pools }, uWellN: { value: 0 },
    uTA: { value: ta }, uTB: { value: tb }, uTroughN: { value: 0 },
    uTime: stage.uniforms.uTime, uPulse: { value: new THREE.Vector4(-1e6, 0, 9, 1.6) },
    uRadius: { value: radius }, uGrid: { value: grid }, uOpacity: { value: 1 },
    uColor: { value: COLORS.fabric.clone().multiplyScalar(0.05) },
    uRing: { value: COLORS.ripple.clone().multiplyScalar(0.3) },
    uHaze: stageHaze(stage),
    ...(COMIC ? COMIC_U : {}),
    ...(PIXEL ? { uMist: { value: 0 } } : {}), // the pixel skin: haze over the land far below
  };
  const RIPPLE = `
    uniform float uTime; uniform vec4 uPulse; uniform float uRadius;
    float ripple(float r) {
      float s = 0.0;
      for (int k = 0; k < 4; k++) {
        float R = mod(uTime * 1.4 + float(k) * uRadius * 0.25, uRadius);
        float x = (r - R) / 0.85;
        s += exp(-x * x) * (1.0 - R / uRadius) * smoothstep(0.0, 5.0, R);
      }
      float age = uTime - uPulse.x;
      if (age > 0.0) {
        float x = (r - age * uPulse.z) / uPulse.w;
        s += exp(-x * x) * uPulse.y * exp(-age * 0.55) * 2.2;
      }
      return s;
    }`;
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      #define MAX_WELLS ${MAX_WELLS}
      #define MAX_TROUGHS ${MAX_TROUGHS}
      uniform vec4 uWells[MAX_WELLS]; uniform vec3 uPools[MAX_WELLS]; uniform int uWellN;
      uniform vec4 uTA[MAX_TROUGHS]; uniform vec2 uTB[MAX_TROUGHS]; uniform int uTroughN;
      ${RIPPLE}
      varying vec2 vPlane; varying float vDepth; varying vec3 vPool; varying float vViewZ; varying float vRing;
      void main() {
        vec4 world = modelMatrix * vec4(position, 1.0);
        vec2 p = world.xz;
        float h = 0.0;
        vec3 pool = vec3(0.0);
        for (int i = 0; i < MAX_WELLS; i++) {
          if (i >= uWellN) { break; }
          vec4 w = uWells[i];
          vec2 d = p - w.xy;
          float q = dot(d, d) / (w.w * w.w);
          h -= w.z * exp(-0.5 * q);
          pool += uPools[i] * exp(-0.8 * q);
        }
        for (int i = 0; i < MAX_TROUGHS; i++) {
          if (i >= uTroughN) { break; }
          vec4 a = uTA[i];
          vec2 ab = uTB[i] - a.xy;
          float k = clamp(dot(p - a.xy, ab) / max(dot(ab, ab), 1e-4), 0.0, 1.0);
          vec2 q = a.xy + ab * k - p;
          h -= a.z * exp(-0.5 * dot(q, q) / (a.w * a.w)) * (0.45 + 0.55 * sin(3.14159 * k));
        }
        float ring = ripple(length(p));
        h += ring * 0.06;
        world.y += h;
        vec4 mv = viewMatrix * world;
        vPlane = p; vDepth = -h; vPool = pool; vRing = ring; vViewZ = -mv.z;
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: PIXEL_FABRIC || (COMIC ? FABRIC_FRAG : `
      uniform float uGrid; uniform float uRadius; uniform float uOpacity; uniform vec3 uColor; uniform vec3 uRing;
      uniform vec3 uHaze;
      varying vec2 vPlane; varying float vDepth; varying vec3 vPool; varying float vViewZ; varying float vRing;
      float gridLines(vec2 g) {
        vec2 fw = max(fwidth(g), vec2(1e-4));
        vec2 l = abs(fract(g - 0.5) - 0.5) / (fw * 1.8); // soft, a little wide: a fabric, not a lattice
        return (1.0 - min(min(l.x, l.y), 1.0)) * (1.0 - smoothstep(0.16, 0.5, max(fw.x, fw.y)));
      }
      void main() {
        vec2 g = vPlane / uGrid;
        float lines = gridLines(g) * 0.14 + gridLines(g * 0.25) * 0.4;
        float edge = 1.0 - smoothstep(uRadius * 0.3, uRadius * 0.9, length(vPlane));
        float well = smoothstep(0.3, 7.0, vDepth);
        vec3 col = uColor * lines * (0.45 + 1.2 * well);
        col += uRing * (lines * 0.5 + 0.04) * vRing;
        col += vPool * (0.05 + 0.15 * lines);
        float haze = 1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, vViewZ);
        gl_FragColor = vec4(col * edge * haze * uOpacity, 1.0);
      }`),
    // the pixel skin: opaque grass, drawn first (after the sky) so every body and bridge stands on it
    transparent: !PIXEL, depthWrite: false, blending: COMIC || PIXEL ? THREE.NormalBlending : THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.y = y;
  mesh.frustumCulled = false;
  mesh.renderOrder = -2;
  return {
    object: mesh,
    y,
    setWell(i, x, z, depth, sigma, pool) {
      wells[i].set(x, z, depth, sigma);
      pools[i].set(pool.r, pool.g, pool.b);
    },
    setWellCount(n) { uniforms.uWellN.value = Math.min(n, MAX_WELLS); },
    setTrough(i, a, b, depth, sigma) { ta[i].set(a.x, a.z, depth, sigma); tb[i].set(b.x, b.z); },
    setTroughCount(n) { uniforms.uTroughN.value = Math.min(n, MAX_TROUGHS); },
    pulse(time, strength = 1) { uniforms.uPulse.value.x = time; uniforms.uPulse.value.y = strength; },
    setOpacity(v) { uniforms.uOpacity.value = v; },
    setMist(v) { if (uniforms.uMist) { uniforms.uMist.value = v; } },
    depthAt(x, z) { // the fabric's dip at a point (CPU, for labels)
      let h = 0;
      for (let i = 0; i < uniforms.uWellN.value; i++) {
        const w = wells[i];
        const dx = x - w.x;
        const dz = z - w.y;
        h += w.z * Math.exp(-0.5 * (dx * dx + dz * dz) / (w.w * w.w));
      }
      return h;
    },
    dispose() { geo.dispose(); material.dispose(); },
  };
}

/* Wakes: time behind each planet ----------------------------------------------------------
   GPU dust, no line. Each entity's recent worldline (eight points over the last year, at the
   current moment) lives in one row of a small float texture; its particles are shed at the
   planet, drift back along that path for about half a minute, spread and churn (value-noise
   turbulence) and fade. One particle in ten is a large faint puff, so the wake reads as a
   diffuse volume. Cool blue-violet: the colour of time. Drawn under the bodies (mask). */
function createWakes(stage, rows, perRow, mask) {
  const COLS = 8;
  const texData = new Float32Array(COLS * rows * 4);
  const tex = new THREE.DataTexture(texData, COLS, rows, THREE.RGBAFormat, THREE.FloatType);
  tex.needsUpdate = true;
  const counts = Array.from({ length: rows }, (_, k) => perRow(k));
  const maxPer = Math.max(...counts);
  const total = counts.reduce((a, b) => a + b, 0);
  const aRow = new Float32Array(total);
  const aSeed = new Float32Array(total * 4);
  let n = 0;
  for (let j = 0; j < maxPer; j++) { // interleaved, so a partial draw range thins every wake evenly
    for (let k = 0; k < rows; k++) {
      if (j >= counts[k]) { continue; }
      aRow[n] = k;
      aSeed.set([hash01(`w${k}:${j}`, 1), hash01(`w${k}:${j}`, 2), hash01(`w${k}:${j}`, 3), hash01(`w${k}:${j}`, 4)], n * 4);
      n += 1;
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(total * 3), 3));
  geo.setAttribute("aRow", new THREE.BufferAttribute(aRow, 1));
  geo.setAttribute("aSeed", new THREE.BufferAttribute(aSeed, 4));
  const uniforms = {
    uPath: { value: tex }, uTime: stage.uniforms.uTime, uDpr: { value: 1 }, uPuff: { value: 1 },
    uHead: { value: COLORS.wakeHead }, uTail: { value: COLORS.wakeTail }, uHaze: stageHaze(stage), uGain: { value: 1 },
    ...(COMIC ? COMIC_U : {}),
    ...mask.uniforms,
  };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute float aRow; attribute vec4 aSeed;
      uniform sampler2D uPath; uniform float uTime; uniform float uDpr; uniform float uPuff; uniform float uGain;
      uniform vec3 uHead; uniform vec3 uTail; uniform vec3 uHaze;
      varying vec3 vColor; varying float vAlpha; varying float vPuff;
      ${NOISE_GLSL}
      vec3 pathAt(int row, float s) {
        float x = clamp(s, 0.0, 1.0) * 7.0;
        int i0 = int(floor(x));
        int i1 = min(i0 + 1, 7);
        return mix(texelFetch(uPath, ivec2(i0, row), 0).xyz, texelFetch(uPath, ivec2(i1, row), 0).xyz, x - float(i0));
      }
      void main() {
        int row = int(aRow + 0.5);
        float presence = texelFetch(uPath, ivec2(0, row), 0).w;
        float span = texelFetch(uPath, ivec2(1, row), 0).w;
        float radius = texelFetch(uPath, ivec2(2, row), 0).w;
        float emph = texelFetch(uPath, ivec2(3, row), 0).w;
        float puff = step(0.9, aSeed.y);
        float s = fract(aSeed.x + uTime * (0.028 + 0.022 * aSeed.z));
        vec3 p = pathAt(row, s);
        vec3 dir = normalize(vec3(aSeed.z, aSeed.w, fract(aSeed.x * 13.7)) - 0.5 + 1e-3);
        float spread = (0.3 + 0.5 * radius) * (0.3 + 2.1 * s) * (0.4 + 0.9 * fract(aSeed.y * 7.1));
        vec3 q = p * 0.3 + vec3(uTime * 0.05, -uTime * 0.04, uTime * 0.03);
        vec3 turb = vec3(qmNoise(q), qmNoise(q + 17.1), qmNoise(q + 31.7)) - 0.5;
        p += dir * spread + turb * (0.6 + 3.2 * s) * (0.7 + 0.3 * radius);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        float depth = max(-mv.z, 0.5);
        float dust = (1.3 + 2.2 * aSeed.w) * uDpr;
        float cloud = (18.0 + 30.0 * aSeed.w) * uDpr * clamp(40.0 / depth, 0.3, 2.2);
        gl_PointSize = mix(dust, cloud * uPuff, puff);
        float exist = 1.0 - smoothstep(span - 0.06, span + 0.001, s);
        float fade = pow(1.0 - s, 1.3) * smoothstep(0.0, 0.05, s) * exist;
        float haze = 1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, depth);
        vAlpha = presence * fade * haze * emph * uGain * mix(0.95, 0.07, puff);
        vColor = mix(uHead, uTail, smoothstep(0.0, 0.85, s));
        vPuff = puff;
      }`,
    fragmentShader: underBodies(COMIC ? WEB_WAKE_FRAG : `
      varying vec3 vColor; varying float vAlpha; varying float vPuff;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float r2 = dot(d, d);
        float prof = mix(exp(-r2 * 18.0), exp(-r2 * 9.0) * (1.0 - smoothstep(0.12, 0.25, r2)), vPuff);
        gl_FragColor = vec4(vColor * prof * vAlpha, 1.0);
      }`, mask),
    transparent: true, depthWrite: false, blending: COMIC ? THREE.NormalBlending : THREE.AdditiveBlending,
  });
  if (PIXEL) { material.userData.pxCover = true; } // the pixel skin: brightness is coverage (sparse pale pollen over the meadow)
  const points = new THREE.Points(geo, material);
  mask.watch(points);
  points.frustumCulled = false;
  points.renderOrder = 0;
  const offF = stage.onFrame(() => { uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  return {
    object: points,
    setRow(k, col, x, y, z, w) {
      const i = (k * COLS + col) * 4;
      texData[i] = x; texData[i + 1] = y; texData[i + 2] = z; texData[i + 3] = w;
    },
    commit() { tex.needsUpdate = true; },
    setQuality(fraction, puffs) { geo.setDrawRange(0, Math.round(total * fraction)); uniforms.uPuff.value = puffs ? 1 : 0; },
    dispose() { offF(); geo.dispose(); material.dispose(); tex.dispose(); },
  };
}

/* Dust: what a memory dissolves into -----------------------------------------------------
   A ring buffer of GPU particles. spawn() releases a few along a memory's light, in its warm
   colour; they drift apart, cool to blue-violet and fade within two seconds. Drawn under the
   bodies (mask). */
function createDust(stage, mask, capacity = 1800) {
  const start = new Float32Array(capacity * 3);
  const vel = new Float32Array(capacity * 3);
  const info = new Float32Array(capacity * 4);
  const color = new Float32Array(capacity * 3);
  for (let i = 0; i < capacity; i++) { info[i * 4] = BIRTH_NONE; info[i * 4 + 1] = 1; }
  const geo = new THREE.BufferGeometry();
  const aStart = new THREE.BufferAttribute(start, 3).setUsage(THREE.DynamicDrawUsage);
  const aVel = new THREE.BufferAttribute(vel, 3).setUsage(THREE.DynamicDrawUsage);
  const aInfo = new THREE.BufferAttribute(info, 4).setUsage(THREE.DynamicDrawUsage);
  const aColor = new THREE.BufferAttribute(color, 3).setUsage(THREE.DynamicDrawUsage);
  geo.setAttribute("position", aStart);
  geo.setAttribute("aVel", aVel);
  geo.setAttribute("aInfo", aInfo);
  geo.setAttribute("aColor", aColor);
  const uniforms = { uTime: stage.uniforms.uTime, uDpr: { value: 1 }, uCool: { value: COLORS.dust }, uHaze: stageHaze(stage), ...mask.uniforms };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec3 aVel; attribute vec4 aInfo; attribute vec3 aColor;
      uniform float uTime; uniform float uDpr; uniform vec3 uCool; uniform vec3 uHaze;
      varying vec3 vColor; varying float vAlpha;
      ${NOISE_GLSL}
      void main() {
        float age = uTime - aInfo.x;
        float k = age / aInfo.y;
        if (k < 0.0 || k > 1.0) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; vAlpha = 0.0; vColor = vec3(0.0); return; }
        vec3 q = position * 0.5 + vec3(uTime * 0.2);
        vec3 p = position + aVel * (1.0 - exp(-age * 1.3)) / 1.3 + (vec3(qmNoise(q), qmNoise(q + 7.7), qmNoise(q + 3.3)) - 0.5) * age * 0.9;
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        gl_PointSize = aInfo.z * uDpr * (1.0 + 0.8 * k);
        vAlpha = pow(1.0 - k, 1.6) * smoothstep(0.0, 0.08, k) * (1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, -mv.z));
        vColor = mix(aColor, uCool, smoothstep(0.0, 0.75, k)) * aInfo.w;
      }`,
    fragmentShader: underBodies(COMIC ? WEB_DUST_FRAG : `
      varying vec3 vColor; varying float vAlpha;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        gl_FragColor = vec4(vColor * exp(-dot(d, d) * 16.0) * vAlpha, 1.0);
      }`, mask),
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  if (PIXEL) { material.userData.pxCover = true; } // the pixel skin: brightness is coverage (sparse pale pollen over the meadow)
  const points = new THREE.Points(geo, material);
  mask.watch(points);
  points.frustumCulled = false;
  points.renderOrder = 3;
  let head = 0;
  let touched = false;
  const offF = stage.onFrame(() => {
    uniforms.uDpr.value = stage.renderer.getPixelRatio();
    if (touched) { [aStart, aVel, aInfo, aColor].forEach((a) => { a.needsUpdate = true; }); touched = false; }
  });
  return {
    object: points,
    spawn(p, v, time, life, size, c, gain) {
      const i = head;
      head = (head + 1) % capacity;
      start[i * 3] = p.x; start[i * 3 + 1] = p.y; start[i * 3 + 2] = p.z;
      vel[i * 3] = v.x; vel[i * 3 + 1] = v.y; vel[i * 3 + 2] = v.z;
      info[i * 4] = time; info[i * 4 + 1] = life; info[i * 4 + 2] = size; info[i * 4 + 3] = gain;
      color[i * 3] = c.r; color[i * 3 + 1] = c.g; color[i * 3 + 2] = c.b;
      touched = true;
    },
    dispose() { offF(); geo.dispose(); material.dispose(); },
  };
}

/* Telemetry: a thin monospace HUD (bottom left) --------------------------------- */
const SVG = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG, tag);
  Object.keys(attrs).forEach((k) => node.setAttribute(k, String(attrs[k])));
  return node;
}

function createTelemetry(container, wakes) { // wakes: the look draws them, so the scale bar measures something
  const div = (cls, text) => { const d = document.createElement("div"); d.className = cls; if (text) { d.textContent = text; } return d; };
  const span = (cls) => { const s = document.createElement("span"); s.className = cls; return s; };
  const root = div("web-hud");
  root.setAttribute("aria-hidden", "true");

  const tele = div("web-tele");
  tele.setAttribute("data-label-avoid", ""); // labels keep clear of it (common.js label layer)
  const tLine = div("tele-t");
  const gLine = div("tele-g");
  const counts = div("tele-counts");
  const cells = ["ent", "mem", "shared", "past"].map((key) => {
    const cell = span("tele-cell");
    const k = span("tele-k");
    const v = span("tele-v");
    cell.append(k, v);
    counts.appendChild(cell);
    return { key, k, v };
  });
  const scale = div("tele-scale");
  const bar = span("tele-bar");
  const barLabel = span("tele-bar-label");
  scale.append(bar, barLabel);
  tele.append(tLine, gLine, counts);
  if (wakes) { tele.append(scale); }
  root.append(tele);
  container.appendChild(root);

  const last = { t: "", g: "", bar: -1, barText: "", card: null };
  return {
    setTime(text) { if (text !== last.t) { tLine.textContent = text; last.t = text; } },
    setLine(text) { if (text !== last.g) { gLine.textContent = text; last.g = text; } },
    setCounts(labels, values) {
      cells.forEach((c, i) => {
        if (c.k.textContent !== labels[i]) { c.k.textContent = labels[i]; }
        const v = String(values[i]);
        if (c.v.textContent !== v) { c.v.textContent = v; }
      });
    },
    setScale(px, text) {
      const w = Math.round(px);
      if (w !== last.bar) { bar.style.width = `${w}px`; last.bar = w; }
      if (text !== last.barText) { barLabel.textContent = text; last.barText = text; }
    },
    setCardOpen(open) { if (open !== last.card) { root.classList.toggle("is-card", open); last.card = open; } },
    dispose() { root.remove(); },
  };
}

/* The view ---------------------------------------------------------------------------------- */
export function create(container, state, opts = {}) {
  ensureStyles();
  const REAL = opts.look ? opts.look === "real" : REAL_LOOK; // this view's look (the egg builds a Cosmos one beside the town)
  let townReady = false;
  const { data } = state;
  const { t, tn } = state.i18n;
  const stage = createStage(container, {
    // A twin validates the saved foothold asynchronously. Keep the loading
    // screen until the first frame at that spot, or the normal fallback.
    firstFrameReady: REAL ? () => !world.resuming || world.env.twin?.failed || world.env.city?.failed || !E[userK]?.present : null,
    idleReady: REAL ? () => townReady && world.loaded() : null,
    quality: state.options.quality, debug: state.options.debug, grain: state.options.grain,
    reducedMotion: state.reducedMotion, maxDistance: 240, exposure: REAL ? 0.7 : 1.0, bloomStrength: REAL ? 0.2 : 0.68, real: REAL, isles: ISLES,
    ...(REAL ? placeQuality(opts.choice) : {}),
  });
  const BLOOM = REAL ? 0.2 : 0.68;
  stage.bloom.threshold = REAL ? 0.92 : 0.72;
  stage.controls.autoRotateSpeed = 0.12;
  stage.resize();
  const startSize = stage.size();
  const EL = THREE.MathUtils.degToRad(startSize.width < startSize.height ? (REAL ? 15 : ISLES ? 47 : 56) : (REAL ? 11 : ISLES ? 32 : 30)); // the real skin: a little above eye level, over the crowd to the water; the islands: high enough to see each bridge from end to end, low enough for their cones and the sky
  const CAM_DIR = TOWARD.clone().multiplyScalar(Math.cos(EL)).addScaledVector(UP, Math.sin(EL)).normalize();
  // The pixel skin looks from lower (20 degrees, 40 on a portrait screen), so the islands' cones and
  // the sky show; the layout keeps CAM_DIR.
  const ELV = THREE.MathUtils.degToRad(startSize.width < startSize.height ? 40 : 20);
  const local = opts.choice?.site;
  // Keep the layout's projection separate from the pedestrian's line of sight.
  const slope = (3 - 1.65) / 24;
  // the Cloud Isles skin: on a portrait screen the figures and their props stand larger, so a person,
  // a pet and a building still read at a glance (isles.js reads it each frame)
  const isleFigK = () => { const { width, height } = stage.size(); return width < height ? ISLE_FIG_PHONE : 1; };
  if (ISLES) { stage.isleFigK = isleFigK; }
  // the mode: "3d" (the angled view, free orbit; the default) or "2d" (straight from above, pan and zoom);
  // mb blends them for the switch: 0 flat … 1 angled (eased with the camera)
  if (local) {
    state.webMode = "3d"; // enter at eye level without changing the saved mode
    stage.camera.fov = 62;
    stage.camera.updateProjectionMatrix();
  }
  const FOV3 = stage.camera.fov;
  const MAX_DIST = stage.controls.maxDistance; // 3D; 2D allows the same frame through its long lens
  let mode = state.webMode === "2d" ? "2d" : "3d";
  let mb = mode === "3d" ? 1 : 0;
  if (mode === "2d") { stage.camera.fov = FOV_FLAT; stage.camera.updateProjectionMatrix(); }

  /* Space ---------------------------------------------------------------------------------- */
  // the Cloud Isles skin: a clear day over the islands, the sun high on the left behind the web
  const SUN = ISLES ? SCREEN_RIGHT.clone().multiplyScalar(-0.62).addScaledVector(UP, 0.62).addScaledVector(TOWARD, 0.48).normalize() : null;
  const GLOW = ISLES ? SCREEN_RIGHT.clone().multiplyScalar(-0.62).addScaledVector(UP, 0.1).addScaledVector(TOWARD, -0.77).normalize() : null; // the sun low on the upper left of the view
  const sky = ISLES ? ISL.createIsleSky(stage, { sun: GLOW }) : createDeepSky(stage, { meadow: true }); // the pixel skin: the daytime sky over the meadow (other looks ignore it)
  const stars = createStillStars(stage, {
    seed: 23, twinkle: false, // still pinpoints: only memories sparkle
    layers: [
      { count: 2600, radius: 1500, size: 1.1, parallax: 0.0, alpha: 0.5 },
      { count: 700, radius: 800, size: 1.5, parallax: 0.05, alpha: 0.55 },
    ],
  });
  // The sky, turned so its nebula pools and dust lanes sit behind the disc (the Web
  // looks down on it; the Universe looks along the time axis); 2D turns it with the camera, so the
  // view from above sees what the angled view sees (skyFrame). No galaxies, bokeh discs or round clouds:
  // nothing ball-like behind it.
  const SKY_Q3 = new THREE.Quaternion().setFromUnitVectors(
    new THREE.Vector3(-0.72, -0.2, -0.9).normalize(), CAM_DIR.clone().negate());
  const SKY_Q2 = skyTurn(CAM_DIR, UP, UP, TOP_UP).multiply(SKY_Q3);
  const skyQ = new THREE.Quaternion();
  sky.setOrientation(skyQ.slerpQuaternions(SKY_Q2, SKY_Q3, mb));
  sky.setGain(SKY_GAIN);
  sky.setCloudGain(SKY_CLOUDS);
  sky.setLens(FOV3);
  if (!REAL) { [sky, stars].forEach((x) => stage.scene.add(x.object)); } // the real skin draws its own sky
  if (ISLES) { stars.object.visible = false; } // the islands: a clear day, no stars
  const starShells = stars.object.children.map((p) => ({ u: p.material.uniforms.uAlpha, base: p.material.uniforms.uAlpha.value }));
  const haze = stageHaze(stage);
  haze.value.set(1e6, 2e6, 0); // no depth haze: far bodies stay as clear as near ones
  stage.camera.layers.enable(LIGHT_LAYER); // memories, wakes and the fabric (one render: no depth-of-field pass splits the layers)

  /* Data ------------------------------------------------------------------------------------- */
  // The candidates (CANDIDATES): every entity of a small store; in a larger one the user, the focus
  // entity, the picks, the selection and the heaviest as of now. Only they are laid out and get a
  // worldline, a wake, a nebula and a planet, so the cost of the view does not grow with the store.
  let laidFirst = null; // the Cloud Isles skin, a large store: the islands laid out together (islePlan)
  const candidates = (() => {
    if (data.entities.length <= CANDIDATES + 1) { return data.entities; }
    const finalAt = new Map();
    for (const m of data.memories) {
      const st = strength(m, data.now);
      if (!st) { continue; }
      for (const id of data.anchors(m)) { finalAt.set(id, (finalAt.get(id) || 0) + st.value); }
    }
    const keep = new Set(["user"]);
    const heaviest = (a, b) => (finalAt.get(b.id) || 0) - (finalAt.get(a.id) || 0) || (a.id < b.id ? -1 : 1);
    if (ISLES) { // the islands: laid out without the ones a link or a pick asks for, so those change no other island's place
      for (const e of data.entities.filter((x) => x.id !== "user").sort(heaviest).slice(0, CANDIDATES)) { keep.add(e.id); }
      laidFirst = new Set(keep);
      for (const id of forcedIds()) { keep.add(id); }
      return data.entities.filter((e) => keep.has(e.id));
    }
    for (const id of forcedIds()) { keep.add(id); }
    const rest = data.entities.filter((e) => !keep.has(e.id)).sort(heaviest);
    for (let i = 0; i < CANDIDATES && i < rest.length; i++) { keep.add(rest[i].id); }
    return data.entities.filter((e) => keep.has(e.id));
  })();
  const big = candidates !== data.entities;
  const cap = big ? candidates.length + SPARE : candidates.length; // rows: wakes, nebulae, the pair matrix
  // the entities a person is looking at: always candidates, always drawn
  function forcedIds() {
    const ids = [];
    if (state.entityId) { ids.push(state.entityId); }
    for (const p of state.picks) { ids.push(p.id); }
    const sel = state.selection;
    if (sel && sel.kind === "entity") { ids.push(sel.id); }
    if (sel && sel.kind === "memory" && data.memory(sel.id)) { ids.push(...data.anchors(data.memory(sel.id))); }
    return ids.filter((id) => data.entity(id));
  }
  const entIndex = new Map(candidates.map((e, k) => [e.id, k]));
  const userK = entIndex.get("user");
  const black = new THREE.Color(0, 0, 0); // the user's filament branches: starlight only, dimmer
  const newEntity = (e, k) => ({
    muted: Boolean(state.recall && !state.recall.subjects.has(e.id)),
    e, id: e.id, k, color: typeColor(e.type), pos: new THREE.Vector3(), present: false, presence: 0,
    radius: 0.4, mass: 0, count: 0, first: Infinity, created: data.memoriesOf(e.id).map((m) => m.created_at_ms),
    planet: null, path: null, dim: 0, label: { text: "", sub: "", position: new THREE.Vector3(), priority: 0, kind: "planet" },
    labelled: false, drawn: true, nameOff: false,
  });
  const E = candidates.map(newEntity);
  // How a memory is drawn as filaments:
  //   pair    two entities, neither the user: one curve between them
  //   web     three or more, without the user: branches meet at one junction per anchor set
  //   direct  the user and one other: one curve from the star, a little dimmer
  //   hub     the user and two or more others: the others branch to a junction and a faint
  //           spoke runs from the star to it. Nearly every memory is the user's, so the star's
  //           branches stay faint and the web between the other planets stays readable.
  const junctionColor = new THREE.Color(PALETTE.paper);
  function bondModel(anchors) {
    const others = anchors.filter((k) => k !== userK);
    const hasUser = others.length < anchors.length;
    const mode = !hasUser ? (anchors.length > 2 ? "web" : "pair") : others.length > 1 ? "hub" : "direct";
    const junction = mode === "web" || mode === "hub" ? new THREE.Vector3() : null;
    const main = mode === "hub" ? others : anchors;
    return {
      mode, others, junction, main,
      ends: main.map((k) => E[k].pos),
      colors: main.map(() => new THREE.Color()),
      colors0: main.map(() => new THREE.Color()), // the light before a pick recolours its end
      spokeEnds: mode === "hub" ? [E[userK].pos, junction] : null,
      spokeColors: mode === "hub" ? [black, junctionColor] : null,
      spokeDraw: { width: 0, brightness: 0, haze: 0, bow: 1 },
      slots: [-1, -1],
    };
  }
  // A memory's anchors among the candidates. One anchored to an entity that is not a candidate is
  // still weighed (strength, the mass of its candidate anchors) but never drawn when that leaves a
  // shared memory with fewer than two ends (off).
  function anchorModel(m) {
    const all = data.anchors(m);
    const anchors = all.filter((id) => entIndex.has(id)).map((id) => entIndex.get(id));
    return { anchors, shared: all.length > 1, off: anchors.length === 0 || (all.length > 1 && anchors.length < 2) };
  }
  const M = data.memories.map((m) => {
    const am = anchorModel(m);
    return {
      m, ...am, st: null, base: null, orbit: null, color: new THREE.Color(), color0: new THREE.Color(),
      draw: { width: 0, sweep: 0, brightness: 0, haze: 0, drift: 1, bow: 1 },
      ...bondModel(am.anchors),
      birth: BIRTH_NONE, highlight: 0, arcSlot: -1, slotRank: 0, slotIn: true,
      jitter: new THREE.Vector3(hash01(m.id, 81) - 0.5, hash01(m.id, 82) - 0.5, hash01(m.id, 83) - 0.5),
    };
  });
  for (const mm of M) { for (const k of mm.anchors) { E[k].first = Math.min(E[k].first, mm.m.created_at_ms); } }
  // The viewer lives in the square even before anyone mentions them.
  if (REAL) { E[userK].first = data.range.from; }
  // every entity's first told time, sorted: the HUD counts the store's entities by a moment, not
  // only the candidates (a large store lays out a few of them)
  const entFirst = data.entities.map((e) => { const own = data.memoriesOf(e.id); return own.length ? own[0].created_at_ms : Infinity; })
    .sort((a, b) => a - b);
  function entitiesAt(at) {
    let lo = 0;
    let hi = entFirst.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (entFirst[mid] <= at) { lo = mid + 1; } else { hi = mid; } }
    return lo;
  }
  const memById = new Map(M.map((mm) => [mm.m.id, mm]));
  const setKeyOf = (anchors) => [...anchors].sort((a, b) => a - b).join(","); // a set of entities, in any order
  const scratchI = new THREE.Vector3();

  const layout = ISLES ? islePlan() : solveLayout(data, E, M, userK, CAM_DIR, cap);
  const { frames, extent, slab, mass: finalMass } = layout;
  const finalFrame = frames[frames.length - 1];

  /* The Cloud Isles skin: each island keeps one place and one height at every moment, in 3D and in
     2D (isles-layout.js): planned once from who shares how many memories with whom, so islands never
     meet, every bridge is one straight line clear of the other islands, and nothing moves while time
     plays. The interface of solveLayout, with the last frame only (the frames differ in nothing but
     who is there). */
  function islePlan() {
    const portrait = startSize.width < startSize.height;
    const narrow = startSize.width <= 430; // (a narrow phone's plates are smaller: isles.css)
    // the window the opening view is worked out for: one for every wide one, so that the places are the same in each
    const view = { tan: tanHalf(FOV3), ...(portrait ? { w: narrow ? 390 : 800, h: narrow ? 652 : 900, side: 0.95, top: 0.8, bottom: -0.5 } : { w: 1280, h: 672, side: 0.95, top: 0.84, bottom: -0.9 }), plateH: narrow ? 24 : 28 };
    // a name plate's width, px ("You" the same in any language, so that the places are too)
    const plateOf = (id) => { if (id === "user") { return 72; } let w = 44; for (const ch of String(data.displayName(id))) { w += ch.codePointAt(0) > 0x2e80 ? 14 : 8; } return Math.min(w, 240) * (narrow ? 0.85 : 1); };
    const at = new Map(); // an entity's index -> its island in the plan
    const ks = []; // and back
    const join = (k) => { at.set(k, ks.length); ks.push(k); };
    const told = { nodes: [], links: [], groups: [] };
    function tell() { // what the plan is made from: the islands, the pairs and the plazas' sets
      const count = new Float64Array(E.length); const share = new Float64Array(E.length);
      const pairs = new Map(); const sets = new Map();
      for (const mm of M) {
        const a = mm.anchors;
        for (const k of a) { count[k] += 1; if (a.length > 1 && a.includes(userK)) { share[k] += 1; } }
        if (mm.off || a.length < 2 || !a.every((k) => at.has(k))) { continue; }
        const key = setKeyOf(a);
        const to = a.length === 2 ? pairs : sets;
        let g = to.get(key);
        if (!g) { g = { key, members: a.map((k) => at.get(k)), n: 0 }; to.set(key, g); }
        g.n += 1;
      }
      told.nodes = ks.map((k) => ({ r: ISL.isleRadius(planetRadius(count[k]), k === userK), least: ISL.isleRadius(planetRadius(0), k === userK), y: ISL.isleHeight(E[k].id, k === userK), share: share[k], plate: plateOf(E[k].id) }));
      told.links = [...pairs.values()].map((g) => {
        const kind = ISL.bridgeKind(g.members.map((i) => E[ks[i]].id));
        return { a: g.members[0], b: g.members[1], n: g.n, kind, width: ISL.bridgeWidth(g.n), plaza: ISL.plazaRadius(g.n) };
      });
      told.groups = [...sets.values()].map((g) => ({ ...g, r: ISL.plazaRadius(g.n) }));
      return told;
    }
    for (let k = 0; k < E.length; k++) { if (!laidFirst || laidFirst.has(E[k].id)) { join(k); } }
    const plan = planIsles({ ...tell(), keyOf: (a, b) => setKeyOf([ks[a], ks[b]]), home: userK === undefined ? -1 : at.get(userK), deep: portrait ? 1.75 : 0.85, tilt: EL, figure: 1.7 * isleFigK(), view });
    const P = new Float64Array(cap * 3); const mass = new Float64Array(cap); const present = new Uint8Array(cap);
    const place = (k) => {
      const i = at.get(k);
      scratchI.copy(SCREEN_RIGHT).multiplyScalar(plan.x[i]).addScaledVector(TOP_UP, plan.z[i]).setY(plan.y[i]);
      P[k * 3] = scratchI.x; P[k * 3 + 1] = scratchI.y; P[k * 3 + 2] = scratchI.z;
      E[k].place = scratchI.clone();
    };
    const weigh = (k) => {
      mass[k] = 0;
      for (const mm of M) {
        if (mm.m.created_at_ms > data.now || !mm.anchors.includes(k)) { continue; }
        mass[k] += strength(mm.m, data.now).value;
        present[k] = 1;
      }
    };
    function addNode(k) { join(k); plan.extend(tell()); place(k); weigh(k); }
    for (const mm of M) {
      if (mm.m.created_at_ms > data.now) { break; }
      const value = strength(mm.m, data.now).value;
      for (const k of mm.anchors) { mass[k] += value; present[k] = 1; }
    }
    for (const k of ks) { place(k); }
    for (let k = 0; k < E.length; k++) { if (!at.has(k)) { addNode(k); } }
    let extent = 8;
    for (const k of ks) { extent = Math.max(extent, Math.hypot(P[k * 3], P[k * 3 + 2]) + 3); }
    return {
      frames: [{ tau: data.now, P, present, mass }], extent, slab: 1, mass, addNode, flatStats: () => null,
      plan: plan.stats,
      curve: (a, b) => plan.curve(at.get(a), at.get(b)), // the curve of the bridge between two entities (a share of its length)
      plaza(key, out) { // where the plaza of a set of entities floats
        const p = plan.plaza(key);
        return out.copy(SCREEN_RIGHT).multiplyScalar(p.x).addScaledVector(TOP_UP, p.z).setY(p.y);
      },
    };
  }

  /* The pixel skin's arrangement for its low view (ELV, pixel.js layIsles). Seen just above the
     horizon, a layout's heights and depth turn into drops on screen: islands stand stacked and
     bridges climb as ladders. So in 3D the layout keeps only a share of its heights (LAY_HEIGHT),
     turns about the vertical to the heading that fills the screen best and nudges islands sideways
     until no two meet on screen and no bridge climbs steeper than LAY_STEEP; the best view frames
     the result (lay.target). The 2D layout turns with it (the switch between the modes stays short)
     but takes no nudge. A portrait screen looks from higher (40 degrees) and is narrow: it keeps
     more height, or the archipelago would shrink to a thin band of names. Other looks: null. */
  const PORTRAIT = startSize.width < startSize.height;
  const LAY_HEIGHT = PORTRAIT ? 0.7 : 0.3;
  const LAY_STEEP = PORTRAIT ? 1.3 : 1.0;
  const LAY_GAP = 1.25;
  const LAY_TURNS = 72;
  const lay = PIXEL ? chooseLay() : null;
  let clearWant = null; // the pixel skin: an entity to bring into view at the next settled frame (clearLineTo)
  function layTurn(out) {
    const x = out.x;
    out.x = x * lay.cos - out.z * lay.sin;
    out.z = x * lay.sin + out.z * lay.cos;
    return out;
  }
  // an entity's place in the final frame as the pixel 3D view stands it (the island's own height too)
  function layFinal(ent, out) {
    out.set(finalFrame.P[ent.k * 3], finalFrame.P[ent.k * 3 + 1] * LAY_HEIGHT, finalFrame.P[ent.k * 3 + 2]);
    layTurn(out).addScaledVector(SCREEN_RIGHT, ent.layNudge || 0);
    out.y += isleHeight(ent);
    return out;
  }
  // The pixel skin, 3D: that arrangement holds for the best view's camera. Turned (a drag, the idle
  // spin) or tilted, a bridge pointing at the camera climbs as a ladder and an island in front of
  // another stands over it. So, each time the camera has turned or tilted by LIVE_STEP since the
  // last time, the islands are projected with the camera as it is (perspective and all) and nudged
  // along its right on screen (pixel.js relaxOnScreen), and each island eases sideways to its new
  // place; back near the best view, they ease back to the best view's places. Bridges are held to
  // LIVE_STEEP only within LIVE_LOW of the horizon: seen from higher up (or from below) they read as
  // walkways on a map, not climbs; islands keep apart from every angle. The islands are laid for where
  // the camera comes to rest, not for every pose on the way: a hand on the view (and the drag's ease
  // out) or a glide or flight waits, so a drag does not rebuild every bridge on every frame, and the
  // idle spin waits while the pointer rests on an island or a bridge, so it does not slide away; the
  // arrival, "Best view" and the switch to 3D end at the best view, so its places are the goal as
  // they start (liveHome).
  const LIVE_STEP = THREE.MathUtils.degToRad(3);
  const LIVE_LOW = THREE.MathUtils.degToRad(50);
  const LIVE_STEEP = 1.0; // up per across, rim to rim, on screen (a phone too: it is measured in perspective here)
  const LIVE_RATE = 5; // 1/s: how fast an island eases to its new place
  const liveView = {
    right: SCREEN_RIGHT.clone(), toward: TOWARD.clone(), cosE: Math.cos(ELV), sinE: Math.sin(ELV), az: AZ, el: ELV, wait: 0,
  };
  const liveDir = new THREE.Vector3();
  const liveP = new THREE.Vector3();
  function liveLay(dt) {
    if (mode !== "3d" || mb < 0.5) { return false; }
    const cam = stage.camera;
    liveDir.copy(cam.position).sub(stage.controls.target);
    const len = liveDir.length();
    liveView.wait = Math.max(0, liveView.wait - dt);
    // a hand on the view or its ease out (under a degree still to turn: laid now), a glide, a flight, and the idle spin under a
    // pointer resting on an island or a bridge
    const busy = stage.flying || orbit.glide || orbit.pointers.size > 0 || Math.abs(orbit.pending.x) + Math.abs(orbit.pending.y) > 1e-2 || (hoverHit !== null && stage.controls.autoRotate);
    if (len > 1e-6 && liveView.wait <= 0 && !busy) {
      liveDir.divideScalar(len);
      const el = Math.asin(Math.max(-1, Math.min(1, liveDir.y)));
      const az = Math.hypot(liveDir.x, liveDir.z) > 1e-3 ? Math.atan2(liveDir.x, liveDir.z) : liveView.az; // straight above or below: the heading kept
      const dAz = Math.abs(Math.atan2(Math.sin(az - liveView.az), Math.cos(az - liveView.az)));
      if (dAz > LIVE_STEP || Math.abs(el - liveView.el) > LIVE_STEP) {
        liveView.az = az; liveView.el = el; liveView.wait = 0.12;
        liveView.toward.set(Math.sin(az), 0, Math.cos(az));
        liveView.right.crossVectors(UP, liveView.toward).normalize();
        liveView.cosE = Math.cos(el); liveView.sinE = Math.sin(el);
        const home = Math.abs(Math.atan2(Math.sin(az - AZ), Math.cos(az - AZ))) <= LIVE_STEP && Math.abs(el - ELV) <= LIVE_STEP;
        if (home) { for (const ent of lay.ents) { ent.layGoal.copy(SCREEN_RIGHT).multiplyScalar(ent.layNudge); } } else { liveSolve(el); }
      }
    }
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * LIVE_RATE);
    let moving = false;
    for (const ent of lay.ents) {
      const d2 = ent.layNudgeV.distanceToSquared(ent.layGoal);
      if (d2 === 0) { continue; }
      if (d2 < 1e-4) { ent.layNudgeV.copy(ent.layGoal); } else { ent.layNudgeV.lerp(ent.layGoal, k); } // the last hundredth (well under a pixel) at once
      moving = true;
    }
    return moving;
  }
  // a glide or a flight to the best view (3D): its places are the goal from the start
  function liveHome() {
    if (!lay) { return; }
    liveView.az = AZ; liveView.el = ELV; liveView.wait = 0;
    liveView.toward.copy(TOWARD); liveView.right.copy(SCREEN_RIGHT);
    liveView.cosE = Math.cos(ELV); liveView.sinE = Math.sin(ELV);
    for (const ent of lay.ents) { ent.layGoal.copy(SCREEN_RIGHT).multiplyScalar(ent.layNudge); }
  }
  // the islands (the arrangement's points, without nudges) on screen with the live camera, in px (y up),
  // their reach in px; the nudges go along the camera's own right, so they move the islands across
  // the screen only
  function liveSolve(el) {
    const cam = stage.camera;
    cam.updateMatrixWorld();
    const { height } = stage.size();
    const pxAt1 = height / (2 * Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2));
    const n = lay.isles.length;
    const sx = new Float64Array(n); const sy = new Float64Array(n); const r = new Float64Array(n); const s = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const p = lay.isles[i];
      liveP.set(p.x, p.y + p.lift, p.z).applyMatrix4(cam.matrixWorldInverse);
      const depth = -liveP.z;
      if (depth < 1e-3) { s[i] = 0; sx[i] = 1e7 + i * 1e4; sy[i] = 0; r[i] = 0; continue; } // behind the camera: left out
      s[i] = pxAt1 / depth;
      sx[i] = liveP.x * s[i]; sy[i] = liveP.y * s[i]; r[i] = p.r * s[i];
    }
    const nud = relaxOnScreenOf(sx, sy, r, lay.bridges, lay.user, Math.abs(el) <= LIVE_LOW ? LIVE_STEEP : Infinity, LAY_GAP);
    liveP.setFromMatrixColumn(cam.matrixWorld, 0).normalize();
    lay.ents.forEach((ent, i) => { ent.layGoal.copy(liveP).multiplyScalar(s[i] > 0 ? nud[i] / s[i] : 0); });
  }
  function chooseLay() {
    const present = finalFrame.present;
    const P = finalFrame.P;
    const ents = E.filter((ent) => present[ent.k]); // (the worldlines are built later)
    const at = new Map(ents.map((ent, i) => [ent.k, i]));
    let most = 0;
    for (const ent of ents) { if (ent.k !== userK) { most = Math.max(most, planetRadius(finalMass[ent.k])); } }
    const isles = ents.map((ent) => ({
      x: P[ent.k * 3], y: P[ent.k * 3 + 1] * LAY_HEIGHT, z: P[ent.k * 3 + 2], lift: isleHeight(ent),
      r: ISLAND_CAP * (ent.k === userK && most > 0 ? Math.min(planetRadius(finalMass[ent.k]), 1.5 * most) : planetRadius(finalMass[ent.k])),
    }));
    // the bridges: every memory joins its anchors, and the user's island by its spoke
    const seen = new Set();
    const bridges = [];
    for (const mm of M) {
      if (mm.off) { continue; }
      const ends = [...new Set(userK === undefined ? mm.anchors : [...mm.anchors, userK])].filter((k) => at.has(k)).map((k) => at.get(k));
      for (let i = 0; i < ends.length; i++) {
        for (let j = i + 1; j < ends.length; j++) {
          const key = Math.min(ends[i], ends[j]) * ents.length + Math.max(ends[i], ends[j]);
          if (!seen.has(key)) { seen.add(key); bridges.push([ends[i], ends[j]]); }
        }
      }
    }
    const best = layIslesOf(isles, bridges, userK === undefined || !at.has(userK) ? -1 : at.get(userK), {
      cosE: Math.cos(ELV), sinE: Math.sin(ELV), right: [SCREEN_RIGHT.x, SCREEN_RIGHT.z], toward: [TOWARD.x, TOWARD.z],
      steep: LAY_STEEP, gap: LAY_GAP, aspect: Math.max(0.3, startSize.width / Math.max(1, startSize.height)), turns: LAY_TURNS,
    });
    ents.forEach((ent, i) => {
      ent.layNudge = best.nudge[i];
      ent.layNudgeV = SCREEN_RIGHT.clone().multiplyScalar(best.nudge[i]); // as drawn (eases toward layGoal)
      ent.layGoal = ent.layNudgeV.clone();
    });
    // the live arrangement (liveLay) relaxes the same islands, turned to this heading, for the camera as it is
    const c = Math.cos(best.th); const s = Math.sin(best.th);
    const turned = isles.map((p) => ({ ...p, x: p.x * c - p.z * s, z: p.x * s + p.z * c }));
    const target = new THREE.Vector3().copy(SCREEN_RIGHT).multiplyScalar(best.cx).addScaledVector(UP, best.cy / Math.cos(ELV)); // the framed middle
    return { cos: c, sin: s, target, ents, isles: turned, bridges, user: userK === undefined || !at.has(userK) ? -1 : at.get(userK) };
  }

  /* Scene ------------------------------------------------------------------------------------ */
  // the pixel skin: the fabric is a meadow landscape far below the floating islands, wide enough to
  // reach into the haze, with a layer of clouds drifting halfway down
  const fabric = PIXEL ? createFabric(stage, { radius: extent * 4, y: -(slab + 3.2) - extent * 1.6, grid: 2.0 })
    : createFabric(stage, { radius: extent * 1.5, y: -(slab + 3.2), grid: 2.0 });
  const DENT = PIXEL ? 0 : 1; // the pixel skin: the land is too far below for wells and troughs
  const clouds = createCloudLayer(stage, { radius: extent * 2.6, y: -(slab + 3.2) - extent * 0.7 }); // the pixel skin only (null otherwise)
  if (clouds) { stage.scene.add(clouds.object); }
  // Bodies over lines (createBodyMask): a wake, dust, an arc or a bond passes behind every body it
  // has nothing to do with; a body's own rings go round it and its own bonds leave its surface.
  const mask = createBodyMask(stage, (visit) => {
    for (const ent of E) { if (ent.planet && ent.planet.object.visible) { visit(ent.planet.object.position, ent.planet.radius, ent); } }
  });
  const wakes = createWakes(stage, cap, (k) => (k === userK ? 360 : 190), mask);
  const dust = createDust(stage, mask);
  const arcs = createArcField(stage, ARC_SLOTS, { mask });
  // the Cloud Isles skin: the memories two subjects share are the planks of rope, timber and stone bridges
  // between their islands, those of three or more the tiles of a floating plaza (isles.js)
  const bonds = ISLES ? ISL.createIsleBridges(stage, BOND_SLOTS) : createFilamentField(stage, BOND_SLOTS, { mask: PIXEL ? null : mask });
  const nebula = createSpriteField(stage, cap, { texture: nebulaTexture() });
  if (!REAL) { [fabric, wakes, dust, arcs, bonds, nebula].forEach((f) => stage.scene.add(onLightLayer(f.object))); } // the real skin: its memory layer instead (real.js)
  // the real skin's world: the plaza, its subjects and the memory layer, at the layout's final places
  const world = REAL ? createRealWorld(stage, {
    choice: opts.choice,
    positions: E.map((ent) => (finalFrame.present[ent.k] ? new THREE.Vector3(finalFrame.P[ent.k * 3], 0, finalFrame.P[ent.k * 3 + 2]) : null)),
    people: E.map((ent) => ({ id: ent.id, type: ent.e.type, first: ent.first })),
    toward: TOWARD,
    // a tap on a deck opens its shown memory; a flip under a still pointer refreshes the hover
    open: (id) => state.select({ kind: "memory", id }),
    meet: (g) => state.emit("meet", g), // the group's hellos, once they stand together (sound.js gives them a voice)
    preference: state.figures?.preference,
    figure: state.figures?.of,
    closeCard: () => { if (state.selection) { state.select(null); } }, // a place model's card opens alone (real-models.js)
    recall: (id) => matchingMemories(data, id ? [id] : [], -Infinity, state.moment.at)
      .filter(m => !state.recall || state.recall.ids.has(m.id)),
    user: state.photoUser, // whose place models (the user the page shows)
    shopping: state.shopping, // what a place's shop may read (real-shop.js)
    subject: (id) => ({ name: data.displayName(id), hue: entityHues(data).css.get(id) }), // a card's chips: names and identity hues
    rehover: () => { const h = hoverHit; if (h && h.card && h.card.rep && h.card.rep.m.id !== h.id) { setHover({ ...h, id: h.card.rep.m.id, point: h.card.world.clone() }); } },
  }) : null;
  const REAL_AIM = local ? TOWARD.clone().multiplyScalar(-5 * world.M).setY((1.65 + 5 * slope) * world.M)
    : REAL ? new THREE.Vector3(0, world.chestY, 0) : null; // the real skin looks at chest height, the sky above the skyline
  if (REAL) { world.ready.then(() => { townReady = true; }); }
  if (local) { world.groundReady.then(() => { lookDirty = true; labelsDirty = true; }); }
  if (REAL) { stage.controls.minDistance = Math.max(stage.controls.minDistance, world.minView); } // no face fills the frame: the real skin's faces hold up at a few metres, not at portrait distance
  if (REAL && state.options.debug) { window.__qm_real = world; } // #debug=1 only: a probe for the still shots (readiness, counts)
  // the Cloud Isles skin: no fabric, wakes, dust or glow round the islands; coins instead of arcs; the sun,
  // the sky fill and a rim light; the cloud sea, falls and life below and between the islands
  const coins = ISLES ? ISL.createIsleCoins(stage, ARC_SLOTS) : null;
  const isleLights = ISLES ? ISL.createIsleLights(stage, { sun: SUN, rim: GLOW.clone().setY(0.45) }) : null;
  const env = ISLES ? ISL.createIsleEnvironment(stage, { extent, seaY: -Math.max(14, extent * 1.1) }) : null;
  if (ISLES) {
    bonds.setCrowded(layout.plan.crowd);
    [fabric, wakes, dust, arcs, nebula].forEach((f) => { f.object.visible = false; });
    mask.dispose(); // nothing is drawn under the islands' bodies: no mask pass each frame
    stage.scene.add(coins.object, isleLights.object, env.object);
    const back = new THREE.Scene(); // the sky, the clouds and the birds: drawn first, never over an island or a bridge (isles.js isleRender)
    back.add(sky.object, env.backdrop, ISL.createIsleFill({ sun: SUN, rim: GLOW.clone().setY(0.45) }));
    stage.scene.userData.backdrop = { scene: back, camera: null };
    isleLights.frame(new THREE.Vector3(0, 0, 0), extent * 1.15);
    stage.onQuality((tier) => env.setTier(tier.name)); // grass, birds, motes and mist by the quality tier
    ISL.setIsleFacing(Math.atan2(TOWARD.x, TOWARD.z));
  }
  const heads = REAL ? [] : null;
  const labels = createLabelLayer(container, { heads, decorate: state.portraits?.decorate });
  if (PIXEL) { labels.setLines((out) => bonds.screenLines(out)); } // the pixel skin: a picked plate's sub-line keeps off the bridges
  const hover = createHud(container);
  const chosen = createHud(container, { variant: "selection" });
  const chatter = createChatter(stage, container); // the pixel skin only (null otherwise)
  // the pixel skin only: count plates on the bridges, kept off the islands on screen (fitIsles)
  const plates = createCountPlates(stage, container, () => isles.map((b) => ({ pos: b.pos, r: b.planet.radius * b.planet.isle * ISLAND_CAP })));
  const bucketList = createBucketList(container, { onPick: (id) => state.select({ kind: "memory", id }), closeLabel: () => t("bridge.close") }); // the pixel skin only
  const tele = createTelemetry(container, !PIXEL && !ISLES && !REAL);

  // planets: one per candidate with a memory, made up front (an entity admitted later gets its own
  // when first drawn, in placeAll)
  const planetList = new Array(cap).fill(null);
  const figureOf = (id) => (state.figures ? (free) => state.figures.of(id, free) : undefined);
  function makePlanet(ent) {
    ent.planet = REAL ? world.makeSubject(ent) : createPlanet(stage, { color: PALETTE.type[ent.e.type] || PALETTE.type.other, star: ent.id === "user", seed: ent.id, type: ent.e.type, figure: figureOf(ent.id) });
    ent.planet.object.children.forEach((c) => { if (c !== ent.planet.body) { onLightLayer(c); } });
    ent.planet.object.visible = false;
    stage.scene.add(ent.planet.object);
    planetList[ent.k] = ent.planet;
    return ent.planet;
  }
  const pathOf = (ent) => (ISLES ? { still: true } : buildPath(ent, frames, ent.k, data.now)); // the islands stay where they are (ent.place)
  for (const ent of E) {
    if (!Number.isFinite(ent.first)) { continue; }
    ent.path = pathOf(ent);
    makePlanet(ent);
  }
  // The 2D layout's worldlines (ent.flat), made when 2D is first needed: at once when the view
  // opens in 2D or switches to it, else a few ms at a time in idle moments while the 3D view is shown
  // and no intro or fly-to is under way (so the work never holds up a frame of the intro). Nothing is
  // drawn from them until the view leaves 3D (mb < 1).
  let flatMade = ISLES; // the islands: 2D is the same plan seen from above
  let flatIdle = null;
  let flatMay = false; // the first frame is drawn: idle work may start
  // world units per px at this viewport's 2D best view (as fitFlat frames a web of the layout's
  // radius): the size the names have there
  function flatUnit() {
    const { width, height } = stage.size();
    if (!(width > 0 && height > 0)) { return 0; }
    const aspect = width / height;
    const phone = aspect < 0.9;
    return (Math.max(1 / (phone ? 0.66 : 0.82), 1 / ((phone ? 0.94 : 0.88) * aspect)) * layout.extent) / (height / 2);
  }
  function flatDone() {
    flatMade = true;
    for (const ent of E) { if (ent.path) { ent.flat = buildPath(ent, frames, ent.k, data.now, "P2"); } }
  }
  function makeFlat() {
    if (flatMade) { return; }
    flatStop();
    layout.flatStep(Infinity, flatUnit());
    flatDone();
  }
  function flatStop() {
    if (flatIdle) { flatIdle.cancel.call(window, flatIdle.id); flatIdle = null; }
  }
  function makeFlatSoon() {
    if (flatMade || flatIdle || !flatMay) { return; }
    const idle = typeof window.requestIdleCallback === "function";
    const run = (deadline) => {
      flatIdle = null;
      if (flatMade) { return; }
      if (stage.flying) { flatIdle = { cancel: window.clearTimeout, id: window.setTimeout(() => { flatIdle = null; makeFlatSoon(); }, 250) }; return; }
      const ms = deadline ? Math.min(8, Math.max(1, deadline.timeRemaining() - 1)) : 4;
      if (layout.flatStep(ms, flatUnit())) { flatDone(); return; }
      makeFlatSoon();
    };
    flatIdle = idle
      ? { cancel: window.cancelIdleCallback, id: window.requestIdleCallback(run, { timeout: 1000 }) }
      : { cancel: window.clearTimeout, id: window.setTimeout(run, 50) };
  }
  // An entity a person turns to (a pick, the selection, the focus) that is not a candidate joins
  // them while there is room (SPARE): its memories reach it and it gets its own worldline.
  function admit(id) {
    if (!big || entIndex.has(id) || !data.entity(id) || E.length >= cap) { return false; }
    const ent = newEntity(data.entity(id), E.length);
    E.push(ent);
    entIndex.set(id, ent.k);
    for (const m of data.memoriesOf(id)) {
      const mm = memById.get(m.id);
      if (!mm) { continue; }
      Object.assign(mm, anchorModel(m));
      Object.assign(mm, bondModel(mm.anchors), { setKey: undefined, who: undefined, curve: undefined });
      ent.first = Math.min(ent.first, m.created_at_ms);
    }
    if (!Number.isFinite(ent.first)) { return true; }
    layout.addNode(ent.k);
    ent.path = pathOf(ent);
    if (flatMade && !ISLES) { ent.flat = buildPath(ent, frames, ent.k, data.now, "P2"); }
    return true;
  }
  function admitForced() {
    let added = false;
    for (const id of forcedIds()) { if (admit(id)) { added = true; } }
    if (added) { lookDirty = true; labelsDirty = true; moved = true; }
  }

  /* Time -------------------------------------------------------------------------------------- */
  let shownAt = state.moment.at;      // the moment being drawn (glides toward state.moment.at)
  let lookAt = NaN;                   // the moment the looks were last computed for
  let lookClock = 0;
  let moved = true;
  let arrival = null; // the arrival from the real skin's easter egg (gather.js), set below
  const trans = new THREE.Vector3();
  const scratch = new THREE.Vector3();
  const scratch2 = new THREE.Vector3();
  const scratchF = new THREE.Vector3();
  const camUp = new THREE.Vector3();

  function translationAt(at, out) { return out.copy(PAST).multiplyScalar(-((data.now - at) / MONTH) * TRAIL); }

  // A worldline point at `at` into `out`: in 3D the 3D layout's, in 2D the 2D layout's, and during the
  // switch between them as far along as the camera (mb). The pixel skin stands both as its low view
  // wants them (lay: turned, the 3D one flattened and nudged sideways).
  function pathPoint(ent, at, out) {
    ent.path.curve.getPoint(pathU(ent.path, at), out);
    if (lay) { out.y *= LAY_HEIGHT; layTurn(out); if (ent.layNudgeV) { out.add(ent.layNudgeV); } }
    if (mb < 1 && ent.flat) {
      ent.flat.curve.getPoint(pathU(ent.flat, at), scratchF);
      out.lerp(lay ? layTurn(scratchF) : scratchF, 1 - mb);
    }
    return out;
  }
  // Where an entity is at `at`: its worldline point, pulled back into the present slice.
  function placeEntity(ent, at) {
    if (!ent.path || at < ent.first) { return false; }
    if (ISLES) { ent.pos.copy(ent.place); return true; } // one place at every moment, in both modes
    ent.pos.copy(pathPoint(ent, at, scratch)).add(translationAt(at, trans));
    if (PIXEL) { ent.pos.y += isleHeight(ent) * mb; } // the pixel skin: its island's own height (3D only)
    // the real skin: everyone stands on the plaza (held at chest, a pet at its back), and one out
    // walking or in a group stands off its spot
    if (REAL) { ent.pos.y = world.anchorY(ent); world.walkOffset(ent, ent.pos); }
    return true;
  }
  // The pixel skin: the islands float at gently varied heights, a small offset by id (the user's a
  // little higher), only in 3D (mb: none seen from straight above). It goes into the body's
  // position, so the island, its figure, coins, name, picking, the HUD arrow, the bridges' posts
  // and the decks all follow; the layout in the plane is unchanged.
  function isleHeight(ent) {
    if (ent.lift === undefined) {
      const amp = Math.min(2.4, extent * 0.045);
      ent.lift = ent.id === "user" ? amp * 0.7 : (hash01(ent.id, 61) * 2 - 1) * amp;
    }
    return ent.lift;
  }
  // Where an entity is in the 2D layout at the shown moment (the 2D best view frames these).
  const flatP = new THREE.Vector3();
  function flatPos(ent) {
    if (!ent.flat || local || (REAL && ent.e.type === "organization")) { return ent.pos; }
    ent.flat.curve.getPoint(pathU(ent.flat, shownAt), flatP);
    if (REAL) { flatP.add(world.webOffset); }
    return (lay ? layTurn(flatP) : flatP).add(translationAt(shownAt, trans));
  }

  /* Looks: strengths, sizes, colours, arcs and filaments as of shownAt -------------------- */
  let arcCount = 0;
  let bondCount = 0;
  const arcMem = new Array(ARC_SLOTS);
  const bondMem = new Array(BOND_SLOTS);
  const bondRole = new Uint8Array(BOND_SLOTS); // 0 the memory's filament, 1 its spoke to the star
  const pairW = new Float32Array(cap * cap); // candidates only; row stride cap
  const troughs = [];
  const counts = { ent: 0, mem: 0, shared: 0, past: 0 };
  let hoverEnt = -1;
  let hoverHit = null;

  // Memory light: warm paper-white, a breath of its planet's colour, amber as the user said it
  // again in their own words; past fades toward grey, possibly outdated toward haze.
  function lightColor(typeCol, st, out) {
    out.copy(COLORS.warm).lerp(typeCol, 0.12);
    const repeat = Math.min(1, Math.max(0, (st.quotes - 1) / 4));
    out.lerp(COLORS.amber, 0.05 + 0.5 * Math.pow(repeat, 0.7));
    if (st.status === "past") { out.lerp(COLORS.past, 0.55); } else if (st.status === "possibly_outdated") { out.lerp(COLORS.hazy, 0.4); }
    return out;
  }
  // The user's own words (the pixel skin's gold coins and amber core rows): the memory's light is
  // amber-led, from the same quote count, before any pick colour tints it.
  function ownWords(st) { return ownFromQuotes(st.quotes); } // (common.js: one rule for every view)

  const spawnVel = new THREE.Vector3();
  const spawnPos = new THREE.Vector3();
  // Release dust along a memory's light (it dissolves, or sheds as it becomes past).
  function dissolve(mm, n, gain) {
    if (ISLES) { return; } // the islands draw no dust
    const time = stage.uniforms.uTime.value;
    const col = mm.shared ? mm.colors[0] : mm.color;
    for (let i = 0; i < n; i++) {
      const u = (i + hash01(mm.m.id, 90 + i)) / n;
      if (!mm.shared && mm.orbit) {
        const o = mm.orbit;
        const th = o.theta0 + u * o.sweep;
        spawnPos.copy(E[mm.anchors[0]].pos).addScaledVector(o.axisX, Math.cos(th) * o.radius).addScaledVector(o.axisY, Math.sin(th) * o.radius);
      } else {
        const a = E[mm.main[i % mm.main.length]].pos;
        const b = mm.junction || E[mm.main[(i + 1) % mm.main.length]].pos;
        spawnPos.lerpVectors(a, b, 0.1 + 0.8 * u);
      }
      spawnVel.set(hash01(mm.m.id, 120 + i) - 0.5, hash01(mm.m.id, 150 + i) - 0.3, hash01(mm.m.id, 180 + i) - 0.5).multiplyScalar(1.6).addScaledVector(PAST, 0.9);
      dust.spawn(spawnPos, spawnVel, time, 1.4 + 0.8 * hash01(mm.m.id, 210 + i), 2.2, col, gain);
    }
  }

  // More entities have memories by `at` than PLANET_CAP: the user, the focus entity, the picks, the
  // selection and the hovered planet are drawn, then the heaviest at the moment; the rest fade out.
  const drawSeq = [];
  function chooseDrawn() {
    const forced = new Set([userK, hoverEnt]);
    for (const id of forcedIds()) { if (entIndex.has(id)) { forced.add(entIndex.get(id)); } }
    drawSeq.length = 0;
    let room = PLANET_CAP;
    for (const ent of E) {
      if (ent.count === 0 && !(REAL && ent.k === userK)) { ent.drawn = false; continue; }
      if (forced.has(ent.k)) { ent.drawn = true; room -= 1; continue; }
      drawSeq.push(ent);
    }
    drawSeq.sort((a, b) => a.muted - b.muted || b.mass - a.mass || a.k - b.k);
    drawSeq.forEach((ent, i) => { ent.drawn = i < room; });
  }
  const drawable = (mm) => {
    if (mm.off) { return false; }
    for (const k of mm.anchors) { if (!E[k].drawn) { return false; } }
    return true;
  };
  // More arcs (or filaments) than slots: the selected memory, then those of a planet in focus, then
  // the strongest at the moment take them (mm.slotIn); the others are not drawn. The arcs are chosen
  // with a quickselect (no full sort of thousands each time the looks are recomputed); filaments,
  // which take one or two slots, in order of rank.
  const arcSeq = [];
  const bondSeq = [];
  function rankSlots(overArcs, overBonds) {
    computeFocus();
    const sel = selectedId();
    arcSeq.length = 0;
    bondSeq.length = 0;
    for (const mm of M) {
      mm.slotIn = true;
      if (!mm.st || !drawable(mm) || (mm.shared ? !overBonds : !overArcs)) { continue; }
      const lit = inFocus(mm);
      mm.slotRank = (mm.m.id === sel ? 4 : 0) + (lit ? 2 : 0) + mm.st.value;
      mm.slotIn = false;
      (mm.shared ? bondSeq : arcSeq).push(mm);
    }
    if (overArcs) {
      topK(arcSeq, ARC_SLOTS);
      for (let i = 0; i < ARC_SLOTS; i++) { arcSeq[i].slotIn = true; }
    }
    if (overBonds) {
      bondSeq.sort((a, b) => b.slotRank - a.slotRank);
      let used = 0;
      for (const mm of bondSeq) {
        const need = mm.mode === "hub" ? 2 : 1;
        if (used + need > BOND_SLOTS) { break; }
        used += need;
        mm.slotIn = true;
      }
    }
  }
  // Puts the k items with the highest slotRank first (in no particular order): a quickselect.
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

  // Crowding: the light drawn at one body adds up. Past ARC_CROWD arcs round a body, or BOND_CROWD
  // bonds ending at it (the star's spokes count), each of them keeps only that many's share, so a
  // large store's star and its busiest planets keep their look instead of washing out to white.
  const arcShare = new Float32Array(cap).fill(1);
  const bondShare = new Float32Array(cap).fill(1);
  const bondCrowd = new Float32Array(cap); // the bonds ending at each body now
  const crowdNow = { arcs: 0, bonds: 0 };
  function measureCrowd() {
    arcShare.fill(0);
    bondShare.fill(0);
    for (let i = 0; i < arcCount; i++) { arcShare[arcMem[i].anchors[0]] += 1; }
    for (let i = 0; i < bondCount; i++) {
      if (bondRole[i]) { bondShare[userK] += 1; continue; }
      for (const k of bondMem[i].main) { bondShare[k] += 1; }
    }
    crowdNow.arcs = 0;
    crowdNow.bonds = 0;
    for (let k = 0; k < cap; k++) {
      crowdNow.arcs = Math.max(crowdNow.arcs, arcShare[k]);
      crowdNow.bonds = Math.max(crowdNow.bonds, bondShare[k]);
      bondCrowd[k] = bondShare[k];
      arcShare[k] = arcShare[k] > ARC_CROWD ? ARC_CROWD / arcShare[k] : 1;
      bondShare[k] = bondShare[k] > BOND_CROWD ? BOND_CROWD / bondShare[k] : 1;
    }
  }
  // Past FACE_BONDS bonds at one ball, only that many of them (the same ones from frame to frame, by the
  // memory's id) may cross its face; the others start at its edge, so the star of a large store stays in sight.
  function onFace(mm, k) {
    const n = bondCrowd[k];
    if (n <= FACE_BONDS) { return true; }
    if (mm.face === undefined) { mm.face = hash01(mm.m.id, 83); }
    return mm.face < FACE_BONDS / n;
  }
  function bondShareOf(mm) {
    let s = 1;
    for (const k of mm.main) { s = Math.min(s, bondShare[k]); }
    return s;
  }

  function measure(at) {
    const animate = Number.isFinite(lookAt) && !stage.reducedMotion;
    const forward = at > lookAt;
    const time = stage.uniforms.uTime.value;
    let dissolving = 0;
    for (const ent of E) { ent.mass = 0; }
    pairW.fill(0);
    counts.mem = 0; counts.shared = 0; counts.past = 0;
    const n = E.length;
    for (const mm of M) {
      const prev = mm.st;
      const was = mm.arcSlot >= 0 || mm.slots[0] >= 0; // drawn until now
      if (mm.m.created_at_ms > at) {
        if (prev && was && animate && dissolving < 120) { dissolve(mm, 6, 1.1); dissolving += 1; }
        if (PIXEL && prev && was && animate && mm.plank && mm.slots[0] >= 0 && mm.slots[0] < bondCount) { bonds.leave(mm.slots[0]); } // the pixel skin: its plank is lifted away
        mm.st = null;
        mm.birth = BIRTH_NONE;
        continue;
      }
      const st = strength(mm.m, at);
      mm.st = st;
      if (REAL && !prev && animate && forward) { world.birth(mm); } // the real skin: the card forms, its people glance at their phones
      if (!prev && animate && forward) {
        mm.birth = time;
        if (chatter && mm.shared && mm.anchors.length >= 2) { chatter.say(E[mm.anchors[0]].pos, E[mm.anchors[1]].pos); }
        if (ISLES && mm.shared) { for (const k of mm.anchors) { if (E[k].planet) { E[k].planet.wave(); } } } // the islands: its figures wave
      }
      if (prev && was && animate && forward && st.status === "past" && prev.status !== "past" && dissolving < 120) { dissolve(mm, 5, 0.8); dissolving += 1; }
      if (PIXEL) { mm.pastAt = prev && animate && forward && st.status === "past" && prev.status !== "past" ? time : st.status === "past" && mm.pastAt !== undefined ? mm.pastAt : BIRTH_NONE; } // the pixel skin: a plank weathers as it becomes past while time plays
      for (const k of mm.anchors) { E[k].mass += st.value; }
      counts.mem += 1;
      if (st.status === "past") { counts.past += 1; }
      if (mm.shared) {
        counts.shared += 1;
        const w = (st.value * 2) / mm.anchors.length;
        for (let x = 0; x < mm.anchors.length; x++) {
          for (let y = x + 1; y < mm.anchors.length; y++) {
            const lo = Math.min(mm.anchors[x], mm.anchors[y]);
            const hi = Math.max(mm.anchors[x], mm.anchors[y]);
            pairW[lo * cap + hi] += w;
          }
        }
      }
    }
    let present = 0;
    for (const ent of E) {
      ent.radius = planetRadius(ent.mass);
      let c = 0;
      while (c < ent.created.length && ent.created[c] <= at) { c += 1; }
      ent.count = c;
      ent.drawn = true;
      if (c > 0) { present += 1; }
    }
    counts.ent = entitiesAt(at);
    if (present > PLANET_CAP) { chooseDrawn(); }
    arcCount = 0;
    bondCount = 0;
    let needArcs = 0;
    let needBonds = 0;
    for (const mm of M) {
      mm.arcSlot = -1;
      mm.slots[0] = -1;
      mm.slots[1] = -1;
      if (!mm.st || !drawable(mm)) { continue; }
      if (mm.shared) { needBonds += mm.mode === "hub" ? 2 : 1; } else { needArcs += 1; }
    }
    const over = needArcs > ARC_SLOTS || needBonds > BOND_SLOTS;
    if (over) { rankSlots(needArcs > ARC_SLOTS, needBonds > BOND_SLOTS); }
    for (const mm of M) {
      if (!mm.st || !drawable(mm) || (over && !mm.slotIn)) { continue; }
      if (mm.shared) {
        if (bondCount + 2 > bondMem.length) { continue; }
        mm.slots[0] = bondCount;
        bondMem[bondCount] = mm;
        bondRole[bondCount++] = 0;
        if (mm.mode === "hub") {
          mm.slots[1] = bondCount;
          bondMem[bondCount] = mm;
          bondRole[bondCount++] = 1;
        }
        mm.base = filamentLook(mm.st);
        mm.main.forEach((k, i) => { if (k === userK) { mm.colors0[i].copy(black); } else { lightColor(E[k].color, mm.st, mm.colors0[i]); } });
        mm.own = ownWords(mm.st);
      } else if (arcCount < arcMem.length) {
        mm.arcSlot = arcCount;
        arcMem[arcCount++] = mm;
        mm.base = arcLook(mm.st);
        const ent = E[mm.anchors[0]];
        if (!ISLES) { mm.orbit = arcOrbit(mm.m.id, ent.id, PIXEL ? ent.radius * 1.6 : ent.radius, mm.base); } // Pixel coins ring the wide island; Cloud Isles uses rim coins.
        lightColor(ent.color, mm.st, mm.color0);
        mm.own = ownWords(mm.st);
      }
    }
    if (PIXEL) { assignPlanks(); }
    if (ISLES) { assignIsleSets(); }
    measureCrowd();
    // The strongest bonds carve troughs in the fabric (the star's own bonds count half).
    troughs.length = 0;
    if (!ISLES) { // the islands have no fabric
      for (let a = 0; a < n; a++) {
        for (let b = a + 1; b < n; b++) {
          const w = pairW[a * cap + b] * (a === userK || b === userK ? 0.5 : 1);
          if (w > 0.6) { troughs.push(a * cap + b, w); }
        }
      }
    }
    lookAt = at;
  }

  // The pixel skin: the memories of one anchor set with two ends (pair, direct) are the planks of one
  // bridge, numbered in time order (bondMem is filled in creation order); its width grows with the
  // count (log scale, capped: a light rope bridge of one deck row for a weak tie, up to four rows for
  // a strong one). Each plank memory also gets its calendar buckets on that bridge (pixel.js
  // plankSlot): per level (day, week, month, year) its bucket among the set's buckets that hold
  // memories, how many there are, and its bucket's size, negative unless it is the bucket's newest.
  // Recomputed with the looks, never per frame; the per-set state lives in typed arrays allocated
  // once (plankSets maps a set to its slot and is cleared, never rebuilt).
  // The memories of one anchor set with a junction (web, hub) are the boards of one square deck at
  // the junction, numbered the same way.
  const plankSets = PIXEL ? new Map() : null;
  const deckSets = PIXEL ? new Map() : null;
  const setCount = PIXEL ? new Int32Array(BOND_SLOTS) : null;
  const setLast = PIXEL ? new Float64Array(BOND_SLOTS * 4) : null; // per set and level: the last bucket key seen
  const setBuckets = PIXEL ? new Int32Array(BOND_SLOTS * 4) : null; // ... how many buckets so far
  const setRun = PIXEL ? new Float64Array(BOND_SLOTS * 4) : null; // ... the bucket being walked
  const setRunAt = PIXEL ? new Int32Array(BOND_SLOTS * 4) : null; // ... its first (forwards) or newest (backwards) plank
  // the bond slots the planks were last worked out for (bondMem in order, the roles, junctions): while
  // they stand (a hover, a selection, the same memories at another moment) the planks stand too
  const plankMemo = PIXEL ? { n: -1, mem: new Array(BOND_SLOTS), role: new Uint8Array(BOND_SLOTS), deck: new Uint8Array(BOND_SLOTS) } : null;
  function plankSlotsSame() {
    if (plankMemo.n !== bondCount) { return false; }
    for (let i = 0; i < bondCount; i++) {
      if (plankMemo.mem[i] !== bondMem[i] || plankMemo.role[i] !== bondRole[i] || plankMemo.deck[i] !== (bondMem[i].junction ? 1 : 0)) { return false; }
    }
    return true;
  }
  function assignPlanks() {
    if (plankSlotsSame()) { return; }
    plankMemo.n = bondCount;
    for (let i = 0; i < bondCount; i++) { plankMemo.mem[i] = bondMem[i]; plankMemo.role[i] = bondRole[i]; plankMemo.deck[i] = bondMem[i].junction ? 1 : 0; }
    plankSets.clear();
    deckSets.clear();
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      mm.isPlank = false;
      if (!bondRole[i] && mm.junction) {
        if (!mm.setKey) { mm.setKey = [...mm.anchors].sort((a, b) => a - b).join(","); }
        mm.deckK = deckSets.get(mm.setKey) || 0;
        deckSets.set(mm.setKey, mm.deckK + 1);
      }
      if (bondRole[i] || mm.junction || mm.main.length !== 2) { mm.plank = null; continue; }
      mm.isPlank = true;
      const [a, b] = mm.main;
      mm.plankKey = a < b ? a * cap + b : b * cap + a;
      let s = plankSets.get(mm.plankKey);
      if (s === undefined) {
        s = plankSets.size;
        plankSets.set(mm.plankKey, s);
        setCount[s] = 0;
        for (let l = 0; l < 4; l++) { setLast[s * 4 + l] = NaN; setBuckets[s * 4 + l] = 0; setRun[s * 4 + l] = NaN; }
      }
      mm.plankSet = s;
      mm.plankK = setCount[s]++;
      if (!mm.calKeys) { mm.calKeys = calendarKeysOf(mm.m.created_at_ms, new Float64Array(4)); mm.cal = new Float32Array(12); }
      for (let l = 0; l < 4; l++) {
        const q = s * 4 + l;
        if (mm.calKeys[l] !== setLast[q]) { setLast[q] = mm.calKeys[l]; setBuckets[q] += 1; setRunAt[q] = mm.plankK; }
        mm.cal[l] = setBuckets[q] - 1;
        mm.cal[8 + l] = setRunAt[q]; // for now: its bucket's first plank
      }
    }
    for (let i = bondCount - 1; i >= 0; i--) { // backwards: each bucket's newest, then every member's bucket size
      const mm = bondMem[i];
      if (!mm.isPlank) { continue; }
      const s = mm.plankSet;
      const count = setCount[s];
      if (!mm.plank) { mm.plank = [0, 0, 0, 0]; mm.trim = [0.0, 1.0]; } // the planks run post to post
      mm.plank[0] = mm.plankK;
      mm.plank[1] = count;
      mm.plank[2] = Math.min(4, 1 + Math.floor(0.75 * Math.log2(count))) + 4; // the deck (1 to 4 art px), two rows of hangers, the rope and a shadow row
      for (let l = 0; l < 4; l++) {
        const q = s * 4 + l;
        const newest = mm.cal[l] !== setRun[q];
        if (newest) { setRun[q] = mm.cal[l]; setRunAt[q] = mm.plankK; }
        const size = setRunAt[q] - mm.cal[8 + l] + 1;
        mm.cal[4 + l] = setBuckets[q];
        mm.cal[8 + l] = newest ? size : -size;
      }
    }
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      if (bondRole[i] || !mm.junction) { if (!bondRole[i]) { mm.deck = null; } continue; }
      if (!mm.deck) { mm.deck = [0, 0, 0, 0]; }
      mm.deck[0] = mm.deckK;
      mm.deck[1] = deckSets.get(mm.setKey);
    }
  }

  // The Cloud Isles skin: the keys of each memory's bridge (its pair of subjects) or plaza (its
  // anchor set), and the slots the focus dimming writes into (plank[3], deck[3]); isles.js orders
  // the planks of a bridge by time itself. Kept apart from the pixel skin's numbering above.
  function assignIsleSets() {
    for (let i = 0; i < bondCount; i++) {
      if (bondRole[i]) { continue; }
      const mm = bondMem[i];
      if (mm.junction) {
        if (!mm.setKey) { mm.setKey = setKeyOf(mm.anchors); layout.plaza(mm.setKey, mm.junction); }
        mm.plank = null;
        if (!mm.deck) { mm.deck = [0, 0, 0, 0]; }
        continue;
      }
      mm.deck = null;
      if (mm.main.length !== 2) { mm.plank = null; continue; }
      const [a, b] = mm.main;
      mm.plankKey = a < b ? a * cap + b : b * cap + a;
      if (mm.curve === undefined) {
        mm.curve = layout.curve(a, b);
        if (mm.curve === undefined) { // a crowded store: no clear line for their bridge, their memories lie on a small plaza
          mm.setKey = setKeyOf(mm.main);
          mm.junction = layout.plaza(mm.setKey, new THREE.Vector3());
          i -= 1;
          continue;
        }
      }
      if (!mm.plank) { mm.plank = [0, 0, 0, 0]; }
    }
  }

  function topTroughs() { // pairs sorted by weight, at most MAX_TROUGHS (in place, small)
    const list = [];
    for (let i = 0; i < troughs.length; i += 2) { list.push([troughs[i], troughs[i + 1]]); }
    list.sort((x, y) => y[1] - x[1]);
    return list.slice(0, 10);
  }
  let troughList = [];

  function selectedId() { return state.selection && state.selection.kind === "memory" ? state.selection.id : null; }

  const arcOpt = { center: null, orbit: null, look: null, color: null, highlight: 0, id: null, birth: BIRTH_NONE, own: false };
  // The focus: the hovered planet, the selected planet and the
  // picked planets. With a focus, their memories light and everything else dims (as hover
  // does); a picked planet's arcs and its ends of filaments take its pick colour. No focus: the calm default.
  const focusK = new Set();
  function inFocus(mm) {
    if (state.recall) { return state.recall.ids.has(mm.m.id); }
    return mm.anchors.some(k => focusK.has(k));
  }
  function computeFocus() {
    focusK.clear();
    if (hoverEnt >= 0) { focusK.add(hoverEnt); }
    const sel = state.selection;
    if (sel && sel.kind === "entity" && entIndex.has(sel.id)) { focusK.add(entIndex.get(sel.id)); }
    for (const p of state.picks) { if (entIndex.has(p.id)) { focusK.add(entIndex.get(p.id)); } }
    if (state.recall) {
      focusK.clear();
      for (const ent of E) { if (!ent.muted) { focusK.add(ent.k); } }
    }
    for (const ent of E) {
      const c = state.pickColor(ent.id);
      if (c !== ent.pickCss) { ent.pickCss = c; ent.pickCol = c ? new THREE.Color(c) : null; }
    }
  }
  function shownColor(k, base, out) {
    const pc = E[k].pickCol;
    return pc ? out.copy(base).lerp(pc, k === userK ? 0.8 : 0.78) : out.copy(base);
  }
  const bodyOf = (k) => (E[k].planet ? E[k].planet.radius : 0);
  function drawLooks() {
    const sel = selectedId();
    computeFocus();
    if (REAL) {
      world.setLooks({ E, M, userK, focusK, selId: sel, matches: state.recall?.ids,
        picks: state.picks.map(p => p.id), at: state.moment.at });
    }
    const focusing = Boolean(state.recall || focusK.size);
    for (let i = 0; i < arcCount; i++) {
      if (ISLES) { break; } // the islands: coins instead of arcs (placeCoins below)
      const mm = arcMem[i];
      const d = mm.draw;
      Object.assign(d, mm.base);
      d.width = mm.base.width * ARC_WIDEN;
      const mine = !focusing || inFocus(mm);
      d.brightness = mm.base.brightness * (!focusing ? 1 : mine ? 1.2 : 0.2) * arcShare[mm.anchors[0]];
      shownColor(mm.anchors[0], mm.color0, mm.color);
      arcOpt.center = E[mm.anchors[0]].pos; arcOpt.orbit = mm.orbit; arcOpt.look = d; arcOpt.color = mm.color;
      arcOpt.highlight = mm.m.id === sel ? 2 : 0; arcOpt.id = mm.m.id; arcOpt.birth = mm.birth; arcOpt.own = mm.own; arcOpt.body = bodyOf(mm.anchors[0]);
      arcs.set(i, arcOpt);
    }
    arcs.setCount(arcCount);
    arcs.commit();
    if (coins) { placeCoins(); }
    for (let i = 0; i < bondCount; i++) {
      if (bondRole[i]) { continue; }
      const mm = bondMem[i];
      const d = mm.draw;
      Object.assign(d, mm.base);
      d.width = mm.base.width * BOND_WIDEN;
      const mine = inFocus(mm);
      const dim = !focusing ? 1 : mine ? 1 : 0.15;
      if (mm.plank) { mm.plank[3] = dim < 0.5 ? 1 : 0; } // the pixel skin: an out-of-focus bridge or deck fades
      if (mm.deck) { mm.deck[3] = dim < 0.5 ? 1 : 0; }
      d.brightness = mm.base.brightness * dim * (mm.mode === "direct" ? DIRECT_GAIN : 1) * bondShareOf(mm);
      mm.highlight = mm.m.id === sel ? 2 : hoverEnt >= 0 && mm.anchors.includes(hoverEnt) ? 1 : 0;
      mm.main.forEach((k, j) => { shownColor(k, mm.colors0[j], mm.colors[j]); });
      if (mm.mode === "hub") {
        const s = mm.spokeDraw;
        s.width = d.width * 0.7;
        s.haze = d.haze;
        s.bow = 0.6;
        const gain = focusK.has(userK) && !state.recall ? 2.2 : dim;
        s.brightness = mm.base.brightness * SPOKE_GAIN * gain * bondShare[userK];
        mm.spokeColors[0] = E[userK].pickCol || black;
      }
    }
    placeBonds();
    if (PIXEL) { choosePlates(); }
    if (hoverHit && hoverHit.kind === "memory") { applyHoverHighlight(hoverHit, true); }
  }

  // The pixel skin: the point of an island's grass rim facing `toward` (a bridge's post stands there),
  // a little inside the cap's edge (pixel.js CONE_CAP) at the height the characters stand on; with
  // `angle` (spreadPosts) the post stands at that bearing instead.
  function rimPoint(ent, toward, out, angle = null) {
    const r = ent.planet ? ent.planet.radius : ent.radius;
    const k = ent.planet ? ent.planet.isle : 1;
    if (angle !== null) {
      out.set(Math.cos(angle), 0, Math.sin(angle));
    } else {
      out.set(toward.x - ent.pos.x, 0, toward.z - ent.pos.z);
      const l = out.length();
      if (l < 1e-6) { out.set(1, 0, 0); } else { out.multiplyScalar(1 / l); }
    }
    return out.multiplyScalar(r * k * ISLAND_CAP * 0.9).add(ent.pos).setY(ent.pos.y + 0.3 * r * k);
  }
  // The pixel skin: where several bridges, walkways or the spoke leave one island toward nearly the
  // same side, their posts are spread round its rim so no two share a spot: the bearings of the
  // island's links (one per bridge or deck, however many memories it carries) are pushed apart to
  // at least min(2 pi / links, 0.5 rad), keeping their order. Recomputed with the bridges (pooled
  // entries; the map is cleared, never rebuilt).
  const postOf = PIXEL ? new Map() : null; // "<entity>|<link>" -> bearing
  const postPool = [];
  const postsBy = PIXEL ? new Map() : null; // entity -> its entries this round
  // One link per bridge, deck set or spoke (shared by all of its memories, kept across rounds): its
  // posts' ids ("<entity>|<link>") and rim points per member, and the bridge's lift, worked out once
  // per round (postRound) however many memories it carries.
  const links = PIXEL ? new Map() : null;
  let postRound = 0;
  function linkOf(mm, spoke) {
    const kind = spoke ? "s" : mm.plank ? "p" : "d";
    const key = kind === "p" ? mm.plankKey : mm.setKey;
    let c = spoke ? mm.spokeLink : mm.link;
    if (!c || c.kind !== kind || c.key !== key) {
      const tag = kind + key;
      c = links.get(tag);
      if (!c) { c = { kind, key, tag, seen: 0, placed: 0, arch: 0, ids: new Map(), rim: new Map() }; links.set(tag, c); }
      if (spoke) { mm.spokeLink = c; } else { mm.link = c; }
    }
    return c;
  }
  function postId(c, k) { let id = c.ids.get(k); if (!id) { id = k + "|" + c.tag; c.ids.set(k, id); } return id; }
  function rimOf(c, k) { let p = c.rim.get(k); if (!p) { p = new THREE.Vector3(); c.rim.set(k, p); } return p; }
  function addPost(id, k, toward) {
    postOf.set(id, 0);
    const e = postPool[postOf.size - 1] || (postPool[postOf.size - 1] = { id: "", a: 0 });
    e.id = id;
    e.a = Math.atan2(toward.z - E[k].pos.z, toward.x - E[k].pos.x);
    let list = postsBy.get(k);
    if (!list) { list = []; postsBy.set(k, list); }
    list.push(e);
  }
  function spreadPosts() {
    postOf.clear();
    postsBy.forEach((list) => { list.length = 0; });
    postRound += 1;
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      const spoke = bondRole[i] === 1;
      if (!spoke && !mm.plank && !mm.deck) { continue; }
      const c = linkOf(mm, spoke);
      if (c.seen === postRound) { continue; }
      c.seen = postRound;
      if (spoke) { addPost(postId(c, userK), userK, mm.junction); continue; }
      if (mm.plank) { addPost(postId(c, mm.main[0]), mm.main[0], E[mm.main[1]].pos); addPost(postId(c, mm.main[1]), mm.main[1], E[mm.main[0]].pos); continue; }
      for (const k of mm.main) { addPost(postId(c, k), k, mm.junction); }
    }
    postsBy.forEach((list) => {
      const n = list.length;
      if (n >= 2) {
        list.sort((x, y) => x.a - y.a);
        const gap = Math.min((2 * Math.PI) / n, 0.5);
        for (let pass = 0; pass < 12; pass++) {
          let moved = false;
          for (let j = 0; j < n; j++) {
            const x = list[j];
            const y = list[(j + 1) % n];
            let d = y.a - x.a;
            if (j === n - 1) { d += 2 * Math.PI; }
            if (d < gap - 1e-4) { const push = (gap - d) * 0.5; x.a -= push; y.a += push; moved = true; }
          }
          if (!moved) { break; }
        }
      }
      for (const e of list) { postOf.set(e.id, e.a); }
    });
  }
  function postAngle(id) { const a = postOf.get(id); return a === undefined ? null : a; }
  // The pixel skin: a junction's deck floats in the open, never on an island: one inside a cap is
  // moved out past its rim.
  function keepOffIsles(p) {
    for (const e of isles) { // the islands on screen (fitIsles)
      if (!e.planet || !e.present) { continue; }
      const R = e.planet.radius * e.planet.isle * ISLAND_CAP * 1.2;
      const dx = p.x - e.pos.x;
      const dz = p.z - e.pos.z;
      const d = Math.hypot(dx, dz);
      if (d >= R) { continue; }
      if (d < 1e-6) { p.x = e.pos.x + R; continue; }
      p.x = e.pos.x + (dx * R) / d;
      p.z = e.pos.z + (dz * R) / d;
    }
  }
  // The pixel skin: how far a bridge's middle must rise (or sink) so it passes over another island
  // and its figure (or under its cone's tip) instead of through it: for each island whose cap
  // reaches the bridge's line in the plane, the bridge's height there (the same sag as web-kit
  // archFor) against the cap's top plus a figure and the cone's tip, the smaller move wins; capped
  // at 0.35 of the span so a bridge never becomes a tall arch.
  const deckAt = PIXEL ? new Map() : null; // this round's junction per deck set
  function clearIsles(a, b, ka, kb) {
    const len = a.distanceTo(b);
    const dx = b.x - a.x;
    const dz = b.z - a.z;
    const L2 = dx * dx + dz * dz;
    if (len < 1e-6 || L2 < 1e-9) { return 0; }
    const sag = Math.max(0.03, 0.1 - (0.5 * Math.abs(a.y - b.y)) / len) * len;
    let up = 0;
    let down = 0;
    for (const e of isles) { // the islands on screen (fitIsles)
      if (e.k === ka || e.k === kb || !e.planet || !e.present) { continue; }
      const t = ((e.pos.x - a.x) * dx + (e.pos.z - a.z) * dz) / L2;
      if (t <= 0.05 || t >= 0.95) { continue; }
      const rr = e.planet.radius * e.planet.isle;
      if (Math.hypot(e.pos.x - (a.x + dx * t), e.pos.z - (a.z + dz * t)) > rr * ISLAND_CAP * 1.05) { continue; }
      const w = 2 * t * (1 - t);
      const y = a.y + (b.y - a.y) * t - sag * w;
      const top = e.pos.y + rr * 1.5;
      const bottom = e.pos.y - rr * 3.0;
      if (y > top || y < bottom) { continue; }
      if (top - y <= y - bottom) { up = Math.max(up, (top - y) / w); } else { down = Math.max(down, (y - bottom) / w); }
    }
    const most = 0.35 * len;
    return up > 0 ? Math.min(up, most) : -Math.min(down, most);
  }
  const bondOpt = { ends: null, colors: null, look: null, highlight: 0, id: null, junction: null, birth: BIRTH_NONE, own: false };
  // Junctions: one per anchor set, so memories of the same entities braid into one bundle
  // through one knot. In hub mode the knot sits among the others, pulled a little toward the
  // star, and the spoke (the bond's second slot) runs from the star to it.
  // The pixel skin: the islands' geometry round the bridges (decks kept off the islands, posts
  // spread round the rims, each bridge's lift) is worked out in full when the looks change and on
  // every third frame while things move; in between the rims and decks ride along with their
  // islands as the offsets kept from the last full round (geoTick).
  let geoTick = 0;
  let placeRound = 0;
  const deckOff = PIXEL ? new Map() : null; // deck set -> its junction's offset from the members' centre
  let isleLate = false;
  // the Cloud Isles skin: the islands in focus are told to the bridges, and whether the others' plazas
  // (the user's apart) are few enough for all their walkways to be laid whole (WALKS_WHOLE)
  const focusSets = new Set();
  function focusWalks() {
    bonds.setFocus([...focusK].map((k) => E[k].pos));
    focusSets.clear();
    for (let i = 0; i < bondCount && focusK.size; i++) {
      const mm = bondMem[i];
      if (!bondRole[i] && mm.junction && mm.others.some((k) => focusK.has(k))) { focusSets.add(mm.setKey); }
    }
    return focusSets.size <= WALKS_WHOLE;
  }
  function placeBonds(full = true) { // full: the looks changed (every call outside the pixel skin)
    // the Cloud Isles skin: the bridges are laid every few frames while the islands glide; between
    // those frames nothing is handed over (the frame loop hands the latest when the next is due)
    if (ISLES && !bonds.due()) { isleLate = true; return; }
    isleLate = false;
    const U = E[userK].pos;
    geoTick += 1;
    const geo = !PIXEL || full || geoTick % 3 === 0;
    placeRound += 1;
    if (PIXEL) { deckAt.clear(); }
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      if (ISLES || bondRole[i] === 1 || !mm.junction) { continue; } // (an island's plaza has its own place: assignIsleSets)
      if (PIXEL && mm.setKey && deckAt.has(mm.setKey)) { mm.junction.copy(deckAt.get(mm.setKey)); continue; } // the pixel skin: one deck per set, placed once
      scratch.set(0, 0, 0);
      for (const k of mm.others) { scratch.add(E[k].pos); }
      scratch.multiplyScalar(1 / mm.others.length);
      let spread = 0;
      if (!PIXEL) { for (const k of mm.others) { spread = Math.max(spread, E[k].pos.distanceTo(scratch)); } }
      if (mm.mode === "hub") { scratch.lerp(U, 0.16); }
      // the pixel skin: one deck per anchor set, so its memories share one junction (no braid)
      mm.junction.copy(scratch).addScaledVector(mm.jitter, PIXEL ? 0 : 0.1 + spread * 0.05);
      if (PIXEL) {
        let off = mm.setKey ? deckOff.get(mm.setKey) : null;
        if (geo || !off) {
          keepOffIsles(mm.junction);
          if (mm.setKey) { if (!off) { off = new THREE.Vector3(); deckOff.set(mm.setKey, off); } off.copy(mm.junction).sub(scratch); }
        } else {
          mm.junction.add(off);
        }
        if (mm.setKey) { deckAt.set(mm.setKey, mm.junction); }
      }
    }
    if (PIXEL && geo) { spreadPosts(); }
    const fewPlazas = ISLES && focusWalks();
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      const spoke = bondRole[i] === 1;
      bondOpt.ends = spoke ? mm.spokeEnds : mm.ends;
      bondOpt.colors = spoke ? mm.spokeColors : mm.colors;
      bondOpt.look = spoke ? mm.spokeDraw : mm.draw;
      bondOpt.highlight = mm.highlight || 0;
      bondOpt.id = mm.m.id;
      bondOpt.junction = spoke ? null : mm.junction;
      bondOpt.birth = mm.birth;
      bondOpt.own = mm.own;
      if (PIXEL) { // the pixel skin: bridges, walkways and the spoke run from the islands' rims, on posts
        bondOpt.plank = spoke ? null : mm.plank;
        bondOpt.deck = spoke ? null : mm.deck;
        bondOpt.cal = bondOpt.plank ? mm.cal : null;
        bondOpt.past = mm.pastAt ?? -1e6;
        bondOpt.arch = 0;
        if (bondOpt.plank || bondOpt.deck || spoke) {
          const c = linkOf(mm, spoke);
          if (c.placed !== placeRound) { // once per bridge, deck set or spoke this round
            c.placed = placeRound;
            if (!geo && c.geo) { // between full rounds: each post rides along with its island
              c.rim.forEach((p, k) => { const o = c.off.get(k); if (o) { p.copy(E[k].pos).add(o); } });
            } else {
              if (spoke) {
                rimPoint(E[userK], mm.junction, rimOf(c, userK), postAngle(postId(c, userK)));
              } else if (bondOpt.plank) {
                const [a, b] = mm.main;
                rimPoint(E[a], E[b].pos, rimOf(c, a), postAngle(postId(c, a)));
                rimPoint(E[b], E[a].pos, rimOf(c, b), postAngle(postId(c, b)));
                c.arch = clearIsles(rimOf(c, a), rimOf(c, b), a, b);
              } else {
                for (const k of mm.main) { rimPoint(E[k], mm.junction, rimOf(c, k), postAngle(postId(c, k))); }
              }
              if (!c.off) { c.off = new Map(); }
              c.rim.forEach((p, k) => { let o = c.off.get(k); if (!o) { o = new THREE.Vector3(); c.off.set(k, o); } o.copy(p).sub(E[k].pos); });
              c.geo = true;
            }
          }
          if (spoke) {
            if (!mm.spokeRim) { mm.spokeRim = [new THREE.Vector3(), mm.junction]; }
            mm.spokeRim[0].copy(rimOf(c, userK));
            bondOpt.ends = mm.spokeRim;
          } else {
            if (!mm.rimEnds || mm.rimEnds.length !== mm.main.length) { mm.rimEnds = mm.main.map(() => new THREE.Vector3()); }
            mm.main.forEach((k, j) => { mm.rimEnds[j].copy(rimOf(c, k)); });
            bondOpt.ends = mm.rimEnds;
            if (bondOpt.plank) { bondOpt.arch = c.arch; }
          }
        }
        bondOpt.trim = bondOpt.plank ? mm.trim : null;
      }
      if (!PIXEL) { // the bodies' sizes at its ends (islands in the Cloud Isles skin): it joins them at their surface
        if (!mm.radii) { mm.radii = mm.main.map(() => 0); mm.spokeRadii = [0, 0]; }
        mm.main.forEach((k, j) => { mm.radii[j] = (E[k].planet ? E[k].planet.radius : E[k].radius) * (ISLES || onFace(mm, k) ? 1 : -1); });
        mm.spokeRadii[0] = (E[userK].planet ? E[userK].planet.radius : E[userK].radius) * (ISLES || onFace(mm, userK) ? 1 : -1);
        bondOpt.radii = spoke ? mm.spokeRadii : mm.radii;
      }
      if (ISLES) { // the Cloud Isles skin: the bridge or plaza of this memory's set, its state
        bondOpt.set = mm.junction ? mm.setKey : mm.plankKey;
        bondOpt.who = mm.who || (mm.who = mm.anchors.map((k) => E[k].id)); // the kind of its bridge is theirs (isles.js bridgeKind)
        bondOpt.spoke = spoke;
        bondOpt.curve = mm.curve || 0; // how its bridge hangs or rises (the plan's: clear of those it crosses)
        // a plaza's walkways: all of them while one of its memories is selected, or while one of its
        // members other than the user is in focus and those in focus have only a few plazas; else those in focus have their own
        const here = mm.junction && mm.anchors.some((k) => focusK.has(k));
        bondOpt.walks = !mm.junction ? null : mm.highlight === 2 || (here && fewPlazas && mm.others.some((k) => focusK.has(k))) ? "all" : here ? "own" : null;
        bondOpt.status = mm.st ? mm.st.status : "current";
        bondOpt.dim = Boolean((mm.plank && mm.plank[3]) || (mm.deck && mm.deck[3]));
        bondOpt.at = mm.m.created_at_ms;
      }
      bonds.setBond(i, bondOpt);
    }
    bonds.setCount(bondCount);
    bonds.commit();
  }

  /* Per-frame placement ------------------------------------------------------------------------ */
  const selPoint = new THREE.Vector3();
  let selDirty = true;
  let langDirty = true;
  let labelsDirty = true;

  function placeAll(dt) {
    let structure = false;
    for (const ent of E) {
      if (!ent.path) { continue; }
      const here = ent.drawn && placeEntity(ent, shownAt);
      if (!ent.planet) { if (!here) { continue; } makePlanet(ent); } // an entity admitted later
      const target = here ? 1 : 0;
      if (ent.presence !== target) {
        ent.presence = stage.reducedMotion ? target : target > ent.presence
          ? Math.min(1, ent.presence + dt * FADE_RATE) : Math.max(0, ent.presence - dt * FADE_RATE * 1.4);
      }
      const visible = ent.presence > 0.002;
      if (visible !== ent.present) { ent.present = visible; structure = true; }
      ent.planet.object.visible = visible;
      if (!visible) { continue; }
      const k = 1 - Math.pow(1 - ent.presence, 3);
      ent.planet.object.position.copy(ent.pos);
      ent.planet.setRadius(Math.max(0.02, ent.radius * k));
    }
    if (PIXEL) { fitPixelIsles(); }
    if (clearWant && !orbit.glide && !stage.flying && mode === "3d") { // the pixel skin: a chosen island hidden behind a nearer one, once it stands (still the choice)
      const sel = state.selection;
      const k = sel && sel.kind === "entity" && sel.id === clearWant ? entIndex.get(clearWant) : undefined;
      clearWant = null;
      if (k !== undefined) { clearLineTo(E[k]); }
    }
    return structure;
  }
  // The pixel skin: a floating island's grass cap reaches ISLAND_CAP body radii; where two drawn
  // islands stand closer than their caps, both shrink so they never cut into each other. The
  // user's island is at most 1.5 times the largest other one (its body keeps its size for picking,
  // the HUD and the layout; only the island and its figure are drawn smaller).
  const isles = []; // the pixel skin: the islands on screen this frame (fitPixelIsles), reused
  // how far apart two islands stand as the low angled view sees them (world units): across the
  // screen, and up it stretched by the view's flattening of a cap, so an island in front of
  // another one counts as close as it looks
  const gapRel = new THREE.Vector3();
  function screenGap(p, q) {
    gapRel.subVectors(p, q);
    const across = gapRel.dot(liveView.right);
    const up = gapRel.y * liveView.cosE - (gapRel.x * liveView.toward.x + gapRel.z * liveView.toward.z) * liveView.sinE;
    return Math.hypot(across, up / Math.max(Math.abs(liveView.sinE), 0.35));
  }
  function fitPixelIsles() {
    isles.length = 0;
    let most = 0;
    for (const b of E) {
      if (!b.planet || !b.present) { continue; }
      isles.push(b);
      if (b.k !== userK) { most = Math.max(most, b.planet.radius); }
    }
    const user = E[userK].planet;
    const homeK = user && most > 0 ? Math.min(1, (1.5 * most) / Math.max(user.radius, 1e-6)) : 1;
    for (const a of isles) {
      const own = a.k === userK ? homeK : 1;
      let k = own;
      const ra = a.planet.radius * own;
      for (const b of isles) {
        if (b === a) { continue; }
        let d = Math.hypot(a.pos.x - b.pos.x, a.pos.z - b.pos.z);
        if (mb > 0.5) { d = Math.min(d, screenGap(a.pos, b.pos)); } // 3D: islands that meet on screen shrink too
        k = Math.min(k, (d * 0.92 * own) / (ISLAND_CAP * (ra + b.planet.radius * (b.k === userK ? homeK : 1)) + 1e-6));
      }
      a.planet.setIsle(Math.max(0.45 * own, k));
    }
  }

  let coinLate = false; // the Cloud Isles skin: coins follow gliding islands every other frame
  let coinSkip = false;
  let arcFrame = false;
  function placeArcs() {
    arcFrame = true;
    if (!ISLES) { // the islands: coins instead of arcs
      for (let i = 0; i < arcCount; i++) { const k = arcMem[i].anchors[0]; arcs.setCenter(i, E[k].pos, bodyOf(k)); }
      arcs.commit();
    }
    if (coins) {
      coinSkip = !coinSkip;
      if (coinSkip) { coinLate = true; } else { placeCoins(); }
    }
  }
  // the Cloud Isles skin: each memory about one subject is a coin near its island's rim
  const coinOpt = { center: null, r: 1, id: "", own: false, status: "current", highlight: 0, dim: false };
  function placeCoins() {
    coinLate = false;
    const sel = selectedId();
    for (let i = 0; i < arcCount; i++) {
      const mm = arcMem[i];
      const ent = E[mm.anchors[0]];
      coinOpt.center = ent.pos; coinOpt.r = ent.planet ? ent.planet.radius : ent.radius; coinOpt.id = mm.m.id; coinOpt.own = mm.own;
      coinOpt.status = mm.st ? mm.st.status : "current"; coinOpt.highlight = mm.m.id === sel ? 2 : 0;
      coinOpt.dim = Boolean(state.recall || focusK.size) && !inFocus(mm);
      coins.set(i, coinOpt);
    }
    coins.setCount(arcCount);
    coins.commit();
  }

  function placeNebula() {
    if (ISLES) { return; } // the islands have no glow round the bodies
    for (const ent of E) {
      nebula.set(ent.k, {
        position: ent.pos, size: ent.radius * 7, color: scratchColor.copy(COLORS.warm).lerp(ent.color, 0.35), alpha: 0, rotation: hash01(ent.id, 5) * 6,
      });
    }
    nebula.setCount(E.length);
    nebula.commit();
  }
  const scratchColor = new THREE.Color();
  const poolColor = new THREE.Color();

  // The fabric under the planets and the wakes behind them (on every move; cheap).
  const wellSeq = [];
  // the Cloud Isles skin: the environment (grass, flowers, trees, falls) follows the islands
  const isleList = [];
  function placeIsles() {
    let n = 0;
    for (const ent of E) {
      if (!ent.planet || !ent.present) { continue; }
      const it = isleList[n] || (isleList[n] = { x: 0, y: 0, z: 0, r: 1, id: "", falls: false, bare: false });
      it.x = ent.pos.x; it.y = ent.pos.y; it.z = ent.pos.z; it.r = ent.planet.radius; it.id = ent.id;
      it.falls = ent.k !== userK && ent.radius > 0.9 && hash01(ent.id, 77) < 0.35;
      it.bare = ent.k !== userK && (ent.e.type === "organization" || ent.e.type === "project"); // its building fills the cap
      n += 1;
    }
    isleList.length = n;
    env.setIslands(isleList);
  }
  function placeWorld() {
    if (env) { placeIsles(); return; } // the islands: no fabric or wakes to update
    let w = 0;
    // more planets than wells: the heaviest dent the fabric
    let wellList = E;
    let present = 0;
    for (const ent of E) { if (ent.present) { present += 1; } }
    if (present > MAX_WELLS) {
      wellSeq.length = 0;
      for (const ent of E) { if (ent.present) { wellSeq.push(ent); } }
      wellList = wellSeq.sort((a, b) => b.radius - a.radius || a.k - b.k);
    }
    for (const ent of wellList) {
      if (!ent.present || w >= MAX_WELLS) { continue; }
      const k = ent.presence;
      const R = ent.radius;
      if (ent.k === userK) { poolColor.copy(COLORS.warm).multiplyScalar(0.3 * k); } else { poolColor.copy(ent.color).multiplyScalar(0.1 * k); }
      fabric.setWell(w, ent.pos.x, ent.pos.z, (0.25 + 1.25 * R * R) * k * DENT, 0.9 + 1.35 * R, poolColor); // heavy bodies dent spacetime, light ones barely
      w += 1;
    }
    fabric.setWellCount(w);
    let c = 0;
    for (const [key, weight] of troughList) {
      const a = E[Math.floor(key / cap)];
      const b = E[key % cap];
      if (!a.present || !b.present) { continue; }
      fabric.setTrough(c, a.pos, b.pos, Math.min(0.8, 0.15 + 0.22 * Math.sqrt(weight)) * Math.min(a.presence, b.presence) * DENT, 1.2 + 0.3 * Math.sqrt(weight));
      c += 1;
    }
    fabric.setTroughCount(c);
    // wakes: eight points over the last year of each worldline, at the shown moment (2D: the last
    // few months, a short tail in the plane, along the 2D layout's worldline)
    translationAt(shownAt, trans);
    const wakeMonths = WAKE_MONTHS_FLAT + (WAKE_MONTHS - WAKE_MONTHS_FLAT) * mb;
    for (const ent of E) {
      if (!ent.path) { continue; }
      const span = Math.min(1, Math.max(0, (shownAt - ent.first) / (wakeMonths * MONTH)));
      for (let col = 0; col < 8; col++) {
        const tau = Math.max(ent.first, shownAt - (col / 7) * wakeMonths * MONTH);
        pathPoint(ent, tau, scratch2).add(trans);
        const meta = col === 0 ? ent.presence : col === 1 ? span : col === 2 ? ent.radius : col === 3 ? wakeEmphasis(ent) : 0;
        wakes.setRow(ent.k, col, scratch2.x, scratch2.y, scratch2.z, meta);
      }
    }
    wakes.commit();
  }
  function wakeEmphasis(ent) { return !focusK.size ? 1 : focusK.has(ent.k) ? 2.4 : 0.35; }

  // the user, the focus, the selection, the hovered planet and the picks: always named
  const looked = (ent) => ent.k === userK || ent.k === hoverEnt || ent.id === state.entityId || Boolean(ent.pickCol)
    || Boolean(state.selection && state.selection.id === ent.id);
  function focusPriority(ent) {
    if (REAL) {
      if (ent.k === hoverEnt) { return 4; }
      if (ent.pickCol || state.selection?.id === ent.id) { return 3; }
      if (ent.k === userK) { return 2; }
      // The tie to the user, independent of the size of this person's own store.
      const tie = userK === undefined ? ent.mass : pairW[Math.min(userK, ent.k) * cap + Math.max(userK, ent.k)];
      return tie / (1 + tie);
    }
    if (ent.k === userK) { return 1000; }
    if (ent.id === state.entityId) { return 900; }
    if (state.selection && state.selection.id === ent.id) { return 850; }
    if (ent.k === hoverEnt) { return 800; }
    if (ent.pickCol) { return 780; }
    return ent.mass;
  }

  const nameSeq = [];
  const timeLabel = { text: "", sub: "", position: new THREE.Vector3(), priority: REAL ? -1 : 1100, kind: "time" };
  const timeAnchor = TOWARD.clone().multiplyScalar(extent * 0.5);
  const timeDir = TOWARD.clone(); // the side of the star facing the camera, on the disc (free orbit: it turns with the camera)
  // the Cloud Isles skin: the heaviest bridges and the hovered one carry a small plate with their memory count
  const plateLabels = new Map();
  function placePlates() {
    const list = bonds.plates();
    for (const key of plateLabels.keys()) {
      if (!list.some((r) => "plate:" + r.key === key)) { labels.remove(key); plateLabels.delete(key); }
    }
    for (const r of list) {
      const key = "plate:" + r.key;
      let L = plateLabels.get(key);
      if (!L) { L = { text: "", sub: "", position: r.mid, priority: 200, kind: "time", dot: false }; plateLabels.set(key, L); }
      L.position = r.mid;
      L.text = String(r.members.length);
      labels.set(key, L);
    }
  }
  function placeLabels() {
    camUp.setFromMatrixColumn(stage.camera.matrixWorld, 1);
    if (REAL) { heads.length = 0; }
    const named3d = mode === "3d" && !(PIXEL || REAL || ISLES); // the planets (the other looks place their own plates)
    // at most LABEL_CAP names, by focusPriority (the user, the focus, the selection, the hovered planet,
    // the picks, then mass); the others are named on hover
    let named = 0;
    for (const ent of E) { ent.nameOff = false; if (ent.planet && ent.present && ent.presence > 0.35) { named += 1; } }
    if (named > LABEL_CAP) {
      nameSeq.length = 0;
      for (const ent of E) { if (ent.planet && ent.present && ent.presence > 0.35) { nameSeq.push(ent); } }
      nameSeq.sort((a, b) => focusPriority(b) - focusPriority(a) || a.k - b.k);
      for (let i = LABEL_CAP; i < nameSeq.length; i++) { nameSeq[i].nameOff = true; }
    }
    for (const ent of E) {
      if (!ent.planet) { continue; }
      // All visible heads compete, even those below the name cap or fading out.
      if (REAL && ent.planet.object.visible && ent.presence > 0) {
        const pos = ent.label.position;
        ent.planet.headPosition(pos);
        const head = ent.label.head ||= {};
        stage.project(pos, head);
        head.r = Math.max(4, 0.18 * world.M * stage.pxPerUnit(pos));
        ent.label.behind = world.hides(pos, ent.id);
        if (head.visible && !ent.label.behind) { heads.push(head); }
      }
      const behind = named3d && ent.covered && !looked(ent); // hidden by a nearer body: so is its name
      const show = ent.present && ent.presence > 0.35 && !ent.nameOff && !behind && !(arrival && arrival.hides(ent)); // (the arrival: names come with their planets)
      if (!show) {
        if (ent.labelled) { labels.remove(ent.id); ent.labelled = false; }
        continue;
      }
      const L = ent.label;
      if (langDirty || labelsDirty || !ent.labelled) {
        const focus = ent.id === state.entityId;
        L.text = data.displayName(ent.id);
        L.type = ent.e.type; // the Cloud Isles name plates start with the type's icon (web-kit createLabelLayer)
        L.kind = focus ? "focus" : "planet";
        L.sub = focus && ent.k !== userK ? `${t("type." + ent.e.type)} · ${tn("hover.memories", ent.count)}` : "";
        if (!REAL) { L.priority = focusPriority(ent); }
        const slot = state.pickSlot(ent.id);
        L.mark = slot >= 0 ? { color: ent.pickCss, text: String(slot + 1) } : null;
      }
      L.strong = Boolean(state.selection && state.selection.kind === "entity" && state.selection.id === ent.id); // selected: a bolder name
      if (REAL) {
        L.priority = focusPriority(ent);
        L.keepBright = L.priority >= 2;
        labels.set(ent.id, L);
        ent.labelled = true;
        continue;
      }
      L.position.copy(ent.pos).addScaledVector(camUp, -(ent.planet.radius * 1.12 + 0.25));
      if (!L.around) { const planet = ent.planet; L.around = { position: ent.pos, get radius() { return PIXEL ? planet.radius * planet.isle : planet.radius; }, get figure() { return ISLES ? planet.figure : 0; } }; } // the pixel skin: the island as drawn // taken below: above, right, left
      if (ent.k === userK) { labels.keepOff(ent.id, ent.pos, ent.planet.radius); } // other names keep off the sun at any angle
      labels.set(ent.id, L);
      ent.labelled = true;
    }
    // The spacetime coordinate, written on the fabric in front of the star (3D; 2D has it in the telemetry
    // only: seen from above it would lie among the names)
    if (ISLES) { placePlates(); }
    if (ISLES || mb < 0.5) { if (labels.has("web:time")) { labels.remove("web:time"); } return; } // the islands have no fabric to write on
    if (langDirty || labelsDirty || !labels.has("web:time")) { timeLabel.text = momentCode(state.moment.at, state.granularity); }
    scratch2.copy(stage.camera.position).sub(stage.controls.target).setY(0);
    if (scratch2.lengthSq() > 1e-4) { timeDir.copy(scratch2).normalize(); } // looking straight down or up: keep the last side
    timeAnchor.copy(timeDir).multiplyScalar(extent * 0.5);
    timeLabel.position.set(timeAnchor.x, fabric.y - fabric.depthAt(timeAnchor.x, timeAnchor.z), timeAnchor.z);
    if (REAL) {
      timeLabel.position.add(world.webOffset);
      timeLabel.behind = world.hides(timeLabel.position, "web:time");
    }
    labels.set("web:time", timeLabel);
  }

  function showSelection() {
    const sel = state.selection;
    E.forEach((ent) => {
      if (!ent.planet) { return; }
      const selected = sel && sel.kind === "entity" && sel.id === ent.id;
      ent.planet.setEmphasis(selected ? 1 : ent.pickCol ? 0.7 : 0, ent.pickCol); // a picked planet's rim in its colour
    });
    if (!sel) { chosen.hide(); return; }
    if (sel.kind === "entity") {
      const ent = E[entIndex.get(sel.id)];
      if (!ent || !ent.present) { chosen.hide(); return; }
      chosen.show({ position: ent.pos, headY: ent.planet.headY, radius: PIXEL ? ent.planet.radius * ent.planet.isle : ent.radius, meta: hudMetaEntity(ent), title: data.displayName(ent.id), sub: hudSubEntity(ent), avoid: bodiesBut(ent) });
      chosen.track(ent.pos);
      return;
    }
    const mm = memById.get(sel.id);
    if (!mm || !mm.st) { chosen.hide(); return; }
    pointOfMemory(mm, selPoint);
    chosen.show({ position: selPoint, radius: 0, meta: hudMetaMemory(mm), title: mm.m.statement, sub: anchorNames(mm), avoid: mm.anchors.map((k) => ({ position: E[k].pos, radius: E[k].radius * 1.4 })) });
    chosen.track(selPoint);
  }

  function pointOfMemory(mm, out) {
    if (!mm.anchors.length) { return out.copy(controls.target); }
    if (REAL && world.cardPoint(mm.m.id, out)) { return out; } // the real skin: its card
    if (mm.shared) {
      const i = mm.slots[0];
      return i >= 0 && i < bondCount ? bonds.midpointOf(i, out) : out.copy(E[mm.anchors[0]].pos);
    }
    const i = mm.arcSlot;
    if (coins) { return i >= 0 && i < arcCount ? coins.pointOf(i, out) : out.copy(E[mm.anchors[0]].pos); }
    return i >= 0 && i < arcCount ? arcs.pointOn(i, 0.5, out) : out.copy(E[mm.anchors[0]].pos);
  }

  // a planet's HUD label keeps off the sun (names keep off it) and, where it can, off the other
  // bodies, as a memory's keeps off its planets
  // (called on a hover or selection change, not per frame: a fresh list each time)
  function bodiesBut(ent) {
    const list = [];
    for (const x of E) {
      if (x === ent || !x.present || !x.planet) { continue; }
      list.push({ position: x.pos, radius: x.planet.radius * (x.k === userK ? 1.5 : 1.3) });
    }
    return list.length ? list : null;
  }
  function hudMetaEntity(ent) {
    const role = t(ent.k === userK ? "web.star" : "web.planet"); const type = t("type." + ent.e.type);
    return role === type ? role : `${role} · ${type}`; // the same word twice (Parallel City: You · You) is said once
  }
  function hudSubEntity(ent) {
    let shared = 0;
    for (let i = 0; i < bondCount; i++) { if (!bondRole[i] && bondMem[i].anchors.includes(ent.k)) { shared += 1; } }
    return `${tn("hover.memories", ent.count)} · ${tn("web.shared", shared)}`;
  }
  function hudMetaMemory(mm) {
    const st = mm.st;
    const kind = t(mm.shared ? "card.shared_memory" : "card.memory") + (mm.m.photoBadge || "");
    return st ? `${kind} · ${t("status." + st.status)} · ${st.value.toFixed(2)}` : kind;
  }
  function anchorNames(mm) { return mm.anchors.map((k) => data.displayName(E[k].id)).join(" · "); }

  /* Telemetry ----------------------------------------------------------------------------------- */
  const SCALE_MONTHS = [1, 2, 3, 6, 12];
  const scaleCache = { m: 0, lang: "", text: "" };
  const countLabels = [];
  function updateTelemetry() {
    tele.setTime(momentCode(state.moment.at, state.granularity));
    tele.setLine(`${t("web.hud.moment")} · ${t("time." + state.granularity)}`);
    countLabels.length = 0;
    countLabels.push(t("web.hud.entities"), t("web.hud.memories"), t("web.hud.shared"), t("web.hud.past"));
    tele.setCounts(countLabels, [counts.ent, counts.mem, counts.shared, counts.past]);
  }
  function updateScale() {
    const ppu = stage.pxPerUnit(stage.controls.target) * TRAIL;
    let m = SCALE_MONTHS[SCALE_MONTHS.length - 1];
    for (const v of SCALE_MONTHS) { if (v * ppu >= 40) { m = v; break; } }
    if (m !== scaleCache.m || scaleCache.lang !== state.lang) { scaleCache.m = m; scaleCache.lang = state.lang; scaleCache.text = tn("web.hud.wake", m); }
    tele.setScale(Math.min(140, m * ppu), scaleCache.text);
    tele.setCardOpen(Boolean(state.selection));
  }

  /* Focus: the stars dim a little and the other planets step back while something is in focus.
     No depth of field, depth haze, mist or god rays (no fog, no DOF): every body stays
     as clear far away as near. ----------------------------------------------------------------- */
  const focus = { amount: 0.5 };
  function updateFocus(dt) {
    const sel = state.selection;
    const has = (hoverEnt >= 0 && E[hoverEnt].present)
      || Boolean(sel && sel.kind === "entity" && E[entIndex.get(sel.id)] && E[entIndex.get(sel.id)].present)
      || Boolean(sel && sel.kind === "memory" && memById.get(sel.id) && memById.get(sel.id).st);
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 5);
    focus.amount += ((has ? 1 : 0.5) - focus.amount) * k;
    for (const s of starShells) { s.u.value = s.base * (1 - 0.6 * focus.amount); }
    if (REAL) { return; }
    for (const ent of E) {
      if (!ent.present) { continue; }
      const dim = ent.muted || (focusK.size && !focusK.has(ent.k)) ? 0.55 : 0;
      if (Math.abs(dim - ent.dim) > 0.01) { ent.dim = dim; ent.planet.setDim(dim); }
    }
  }

  /* Frame loop ------------------------------------------------------------------------------------ */
  let lookDirty = true;
  let lastPulse = -1e6;
  let momentKey = state.moment.from + state.granularity;
  // The sky follows the switch (each mode's best view sees what the angled view sees) and fades as the camera
  // climbs or sinks away from the mode's elevation (over the top, underneath); round the disc it stays as is.
  let skyMb = mb;
  const skyOff = new THREE.Vector3();
  function skyFrame() {
    if (skyMb !== mb) { skyMb = mb; sky.setOrientation(skyQ.slerpQuaternions(SKY_Q2, SKY_Q3, mb)); }
    skyOff.copy(stage.camera.position).sub(controls.target);
    if (skyOff.lengthSq() < 1e-12) { return; }
    const el = Math.asin(Math.min(1, Math.max(-1, skyOff.normalize().dot(UP))));
    const off = Math.abs(el - (Math.PI / 2 + (EL - Math.PI / 2) * mb));
    const k = 1 - (1 - SKY_TURNED) * THREE.MathUtils.smoothstep(off, 0.5, 1.2);
    sky.setGain(SKY_GAIN * k);
    sky.setCloudGain(SKY_CLOUDS * k);
  }
  stage.onFrame((dt, elapsed) => {
    if (roam?.active) { roam.frame(dt, elapsed); skyFrame(); cityStep = dt; return; }
    orbitFrame(dt);
    introFrame();
    if (arrival && arrival.frame(dt)) { moved = true; orbit.pending.set(0, 0); } // the arrival owns the camera
    skyFrame();
    if (!ISLES) { fadeFabric(); }
    const target = state.moment.at;
    if (shownAt !== target) {
      if (stage.reducedMotion || state.playing || Math.abs(target - shownAt) < 3600000) {
        shownAt = target;
      } else {
        shownAt += (target - shownAt) * (1 - Math.exp(-dt * GLIDE_RATE));
      }
      moved = true;
    }
    if (lay && liveLay(dt)) { moved = true; } // the pixel skin: the islands keep clear of each other as the camera turns
    const key = state.moment.from + state.granularity;
    if (key !== momentKey) {
      momentKey = key;
      labelsDirty = true;
      const now = stage.uniforms.uTime.value;
      if (!ISLES && !stage.reducedMotion && now - lastPulse > PULSE_GAP) { fabric.pulse(now, state.playing ? 0.5 : 1); lastPulse = now; }
    }
    lookClock += dt;
    let fading = false;
    for (const ent of E) { if (ent.path && ent.presence !== (ent.drawn && shownAt >= ent.first ? 1 : 0)) { fading = true; break; } }
    if (moved || fading || lookDirty) { // (the real skin moves the ones who walk itself)
      if (lookDirty || (shownAt !== lookAt && (lookClock >= LOOK_EVERY || shownAt === target))) {
        measure(shownAt);
        troughList = topTroughs();
        lookClock = 0;
        lookDirty = true;
        labelsDirty = true;
      }
      const structure = placeAll(dt);
      if (arrival) { arrival.displace(); } // the other planets on their way in
      if (structure) { labelsDirty = true; }
      if (lookDirty) { drawLooks(); placeNebula(); lookDirty = false; selDirty = true; updateTelemetry(); } else { placeArcs(); placeBonds(false); placeNebula(); }
      placeWorld();
      if (state.selection && state.selection.kind === "memory") {
        const mm = memById.get(state.selection.id);
        if (mm && mm.st) { pointOfMemory(mm, selPoint); }
      }
      moved = false;
    }
    if (isleLate && bonds.due()) { placeBonds(); } // the Cloud Isles skin: a build that waited
    if (coinLate && !arcFrame) { placeCoins(); } // the Cloud Isles skin: the coins' last places once the islands rest
    arcFrame = false;
    if (selDirty) { selDirty = false; showSelection(); }
    for (const ent of E) {
      if (ISLES) { break; } // the islands have no glow round the bodies
      if (!ent.present) { nebula.setAlpha(ent.k, 0); continue; }
      nebula.setAlpha(ent.k, 0.3 * ent.presence * nebulaMix(ent.radius * 3.4 * stage.pxPerUnit(ent.pos)));
    }
    // a slow cinematic breath while the camera idles (the stage's idle orbit is on)
    if (stage.controls.autoRotate) {
      scratch.copy(stage.camera.position).sub(stage.controls.target).multiplyScalar(1 + Math.sin(elapsed * 0.13) * 0.0024 * dt);
      stage.camera.position.copy(stage.controls.target).add(scratch);
    }
    updateFocus(dt);
    // A twin's walkable grid can finish between layout updates.
    if (world?.resuming) { roam.restore(); }
    if (REAL) { world.frame(dt, elapsed, { reduced: stage.reducedMotion }); }
    if (langDirty) { updateTelemetry(); }
    if (REAL) { cityStep = dt; } else { updateNames(); }
    applyOffset(dt);
    updateScale();
    // Bloom eases off as the camera closes in on the star: the centre never whites out.
    stage.bloom.strength = REAL ? BLOOM : BLOOM * (0.42 + 0.58 * THREE.MathUtils.smoothstep(stage.camera.position.distanceTo(E[userK].pos), 8, 42));
    if (!REAL && !PIXEL) { updateHuds(); }
  });
  function updateNames() {
    placeLabels();
    langDirty = false;
    labelsDirty = false;
    labels.update(stage);
  }
  function updateHuds() {
    hover.update(stage, panels.space);
    chosen.update(stage, panels.space);
  }
  // Project once the orbit and the open panels have moved the camera for this frame.
  if (PIXEL) { stage.onRender(updateHuds); }
  stage.onRender(() => {
    if (!roam?.active && !orbit.glide && !stage.flying && !orbit.pointers.size) { clearAssistant(stage, planetList, orbit.best && !controls.autoRotate); }
  });
  let cityStep = 0;
  if (REAL) {
    stage.onRender(() => {
      if (roam.active && !world.fading) { return; } // the names and the memories go gently
      if (!roam.active) { roam.available(!stage.flying && !orbit.glide?.lock && world.canWalk()); }
      updateNames();
      world.placeMemories(cityStep, mb < 0.5);
      updateHuds();
    });
  }

  /* Hover, click, keys ------------------------------------------------------------------------- */
  function pick(x, y) {
    // the real skin: a glass card first (cards float in front of and above the people), then a subject
    const card = REAL ? world.pickCard(x, y) : null;
    if (card) { return { kind: "memory", id: card.rep.m.id, point: card.world.clone(), card }; }
    const p = pickPlanet(stage, planetList, x, y);
    if (ISLES) { return islePick(x, y, p); }
    if (p >= 0) { return { kind: "entity", id: E[p].id, k: p }; }
    if (REAL) { return null; }
    if (coins) { const c = coins.pick(x, y); if (c >= 0) { return { kind: "memory", id: arcMem[c].m.id, coin: c, point: coins.pickedPoint.clone() }; } }
    const a = coins ? -1 : arcs.pick(x, y, 6);
    if (a >= 0) { return { kind: "memory", id: arcMem[a].m.id, arc: a, u: arcs.pickedU }; }
    const b = bonds.pick(x, y, 7);
    if (b >= 0) { return { kind: "memory", id: bondMem[b].m.id, bond: b, point: bonds.pickedPoint.clone(), ...(PIXEL ? { slot: { ...bonds.pickedSlot } } : {}) }; } // the pixel skin: its plank or calendar bucket
    return null;
  }

  // The Cloud Isles skin: a plank or coin in front of an island (nearer the camera than the
  // island's middle) is picked before it; otherwise the island, then a coin, then a plank
  function islePick(x, y, p) {
    const c = coins.pick(x, y);
    const b = bonds.pick(x, y, 7);
    const coinHit = c >= 0 ? { kind: "memory", id: arcMem[c].m.id, coin: c, point: coins.pickedPoint.clone() } : null;
    const bondHit = b >= 0 ? { kind: "memory", id: bondMem[b].m.id, bond: b, point: bonds.pickedPoint.clone() } : null;
    if (p < 0) { return coinHit || bondHit; }
    const cam = stage.camera.position;
    const near = E[p].pos.distanceTo(cam) - E[p].planet.radius * 0.5;
    if (coinHit && coinHit.point.distanceTo(cam) < near) { return coinHit; }
    if (bondHit && bondHit.point.distanceTo(cam) < near) { return bondHit; }
    return { kind: "entity", id: E[p].id, k: p };
  }

  function applyHoverHighlight(hit, on) {
    const sel = selectedId();
    if (hit.arc !== undefined && hit.arc < arcCount) { arcs.setHighlight(hit.arc, hit.id === sel ? 2 : on ? 1 : 0); }
    if (hit.coin !== undefined && hit.coin < arcCount) { coins.setHighlight(hit.coin, hit.id === sel ? 2 : on ? 1 : 0); }
    if (hit.bond !== undefined && hit.bond < bondCount) {
      const mm = bondMem[hit.bond];
      for (const i of mm.slots) { if (i >= 0) { bonds.setHighlight(i, hit.id === sel ? 2 : on ? 1 : (mm.highlight || 0)); } }
      if (ISLES) { bonds.refresh(); } else { bonds.commit(); } // the islands: only the touched bridges are laid again
    }
  }

  const hoverPoint = new THREE.Vector3();
  function setHover(hit) {
    const prev = hoverHit;
    hoverHit = hit;
    if (PIXEL && (hit && hit.bond) !== (prev && prev.bond)) { choosePlates(); } // the pixel skin: the hovered bridge's count plate
    if (REAL) { world.hoverCard(hit && hit.card); }
    if (prev && prev.kind === "memory") { applyHoverHighlight(prev, false); }
    const nextEnt = hit && hit.kind === "entity" ? hit.k : -1;
    if (nextEnt !== hoverEnt) {
      hoverEnt = nextEnt;
      if (ISLES && nextEnt >= 0 && E[nextEnt].planet) { E[nextEnt].planet.wave(); } // the islands: a hovered figure waves
      drawLooks();
      placeWorld();
      labelsDirty = true;
    }
    if (!hit) { hover.hide(); return; }
    cue("hover", { id: hit.id, entity: hit.kind === "entity", s: hit.kind === "memory" && memById.get(hit.id) ? (strength(memById.get(hit.id).m, state.moment.at) || {}).value : undefined });
    // The selection HUD already names what is selected: no second label on top of it.
    if (state.selection && state.selection.id === hit.id) { applyHoverHighlight(hit, true); hover.hide(); return; }
    if (hit.kind === "entity") {
      const ent = E[hit.k];
      hover.show({ position: ent.pos, headY: ent.planet.headY, radius: PIXEL ? ent.planet.radius * ent.planet.isle : ent.planet.radius, meta: hudMetaEntity(ent), title: data.displayName(ent.id), sub: hudSubEntity(ent), avoid: bodiesBut(ent) });
      hover.track(ent.pos);
      return;
    }
    const mm = memById.get(hit.id);
    applyHoverHighlight(hit, true);
    if (REAL) { hover.hide(); return; } // the real skin: the hovered deck itself comes forward and shows its card
    if (hit.arc !== undefined) { arcs.pointOn(hit.arc, hit.u, hoverPoint); } else { hoverPoint.copy(hit.point); }
    const more = PIXEL && hit.slot && hit.slot.size > 1 ? ` · ${tn("bridge.more", hit.slot.size - 1)}` : ""; // the pixel skin: a bucket shows its newest memory and how many more it holds
    hover.show({ position: hoverPoint, radius: 0, meta: hudMetaMemory(mm), title: mm.m.statement, sub: anchorNames(mm) + more, avoid: mm.anchors.map((k) => ({ position: E[k].pos, radius: E[k].radius * 1.4 })), ...(ISLES ? isleHoverExtras(hit, mm) : {}) });
  }

  // The pixel skin: the memories of the clicked plank's bucket (the same slot on its bridge as
  // plankSlot gives it at the room it had on screen), newest first, in a small list by the pointer.
  const bucketSlot = {};
  function openBucket(hit, x, y) {
    const mm0 = bondMem[hit.bond];
    const items = [];
    for (let i = bondCount - 1; i >= 0; i--) {
      const mm = bondMem[i];
      if (bondRole[i] || !mm.isPlank || mm.plankKey !== mm0.plankKey) { continue; }
      if (plankSlotOf(mm.plank[0], mm.plank[1], mm.cal, hit.slot.room, bucketSlot).k !== hit.slot.k) { continue; }
      items.push({ id: mm.m.id, text: mm.m.statement, meta: `${state.i18n.formatDate(mm.m.created_at_ms, mm.m.granularity || "day")} · ${t("status." + mm.st.status)}` });
    }
    setHover(null);
    bucketList.open({ x, y, title: tn("bridge.bucket", items.length), items });
  }
  // The pixel skin: which bridges carry a count plate: the hovered one, those with a picked or
  // selected end (3 memories or more), then the heaviest (at least 6; only one while something is
  // in focus or on a phone), six at most. Chosen when the looks, the hover or the picks change; the
  // plates follow the bridges every frame.
  const plateSets = [];
  const plateKeys = new Set();
  let plateKey = ""; // the plates last shown (bond slot and count each): the same choice keeps them as they are
  function choosePlates() {
    if (!plates) { return; }
    plateSets.length = 0;
    plateKeys.clear();
    const ends = new Set(focusK);
    const hk = hoverHit && hoverHit.bond !== undefined && bondMem[hoverHit.bond] ? bondMem[hoverHit.bond].plankKey : -1;
    const add = (i) => {
      const mm = bondMem[i];
      if (plateKeys.has(mm.plankKey) || plateSets.length >= 6) { return; }
      plateKeys.add(mm.plankKey);
      plateSets.push({ i, at: (out) => bonds.midpointOf(i, out), n: mm.plank[1] });
    };
    const heavy = [];
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      if (bondRole[i] || !mm.isPlank || mm.plank[0] !== mm.plank[1] - 1) { continue; } // one entry per bridge (its newest)
      if (mm.plankKey === hk) { if (mm.plank[1] >= 2) { add(i); } continue; }
      if (ends.has(mm.main[0]) || ends.has(mm.main[1])) { if (mm.plank[1] >= 3) { heavy.unshift(i); } continue; }
      if (mm.plank[1] >= 6) { heavy.push(i); }
    }
    const forced = heavy.filter((i) => ends.has(bondMem[i].main[0]) || ends.has(bondMem[i].main[1]));
    forced.forEach(add);
    heavy.filter((i) => !forced.includes(i)).sort((a, b) => bondMem[b].plank[1] - bondMem[a].plank[1]).slice(0, ends.size || container.clientWidth < 760 ? 1 : 3).forEach(add); // with a focus or on a phone, only the heaviest other
    const key = plateSets.map((p) => `${p.i}:${p.n}`).join(",");
    if (key === plateKey) { return; }
    plateKey = key;
    plates.set(plateSets);
  }

  // The Cloud Isles skin: a plank or tile holding a calendar bucket says how many more memories
  // it holds besides the newest (shown); a memory that replaced an earlier one, now past, shows
  // that one in a line of its own
  function isleHoverExtras(hit, mm) {
    const n = hit.bond !== undefined ? bonds.bucketSize(hit.bond) : 0;
    return { more: n > 1 ? `+${tn("hover.memories", n - 1)}` : "", note: isleBefore(mm) };
  }
  function isleBefore(mm) {
    for (const id of mm.m.supersedes || []) {
      const old = memById.get(id);
      if (old && old.st && old.st.status === "past") { return t("isles.hover.before", { text: old.m.statement }); }
    }
    return "";
  }
  // The Cloud Isles skin: a click on a plank or tile of several memories hands their list to the
  // card (state.bucket: the memory ids oldest first, the calendar unit that grouped them, whether a
  // plaza holds them; null otherwise; event "bucket") before its newest is selected
  function isleBucket(hit) {
    const info = hit && hit.bond !== undefined ? bonds.bucket(hit.bond) : null;
    const next = info && info.bonds.length > 1
      ? { ids: info.bonds.map((i) => bondMem[i].m.id), unit: info.unit, plaza: info.plaza } : null;
    if (!next && !state.bucket) { return; }
    state.bucket = next;
    state.emit("bucket", next);
  }

  function sameHit(a, b) { return (!a && !b) || (a && b && a.id === b.id && a.arc === b.arc && a.bond === b.bond && a.coin === b.coin); }

  function openTrace(id) { state.setEntity(id); state.setView("universe"); }

  const offPointer = stage.onPointer({
    hover(x, y) {
      const hit = pick(x, y);
      if (sameHit(hit, hoverHit)) { return; }
      setHover(hit);
    },
    leave() { setHover(null); },
    click(x, y, ev) {
      if (ev.button !== 0 || ev.ctrlKey || recall.consumed()) { return; }
      const hit = pick(x, y);
      // the real skin: no subject and no card there, then a place model (its card), else nothing is selected
      if (REAL && !hit) { if (world.models.click(x, y)) { return; } world.models.close(false); }
      // picks: a planet joins the picks (its colour, its number) and its card opens; again: it leaves
      if (hit && hit.kind === "entity") { if (state.clickPlanet(hit.id)) { state.setEntity(hit.id); } return; }
      if (PIXEL && hit && hit.slot && hit.slot.size > 1) { openBucket(hit, x, y); return; } // the pixel skin: a bucket of several memories lists them
      if (ISLES) { isleBucket(hit); }
      state.select(hit ? { kind: hit.kind, id: hit.id } : null);
    },
    dblclick(x, y) {
      const hit = pick(x, y);
      if (hit && hit.kind === "entity") { openTrace(hit.id); return; }
      if (hit) { stage.flyTo(hit.arc !== undefined ? arcs.pointOn(hit.arc, hit.u) : hit.point, 16 * lensK()); return; }
      bestView();
      cue("sweep", { best: true });
    },
  });

  // ↑/↓ move the focus between planets (largest first), Enter opens its card, Shift+Enter its trace.
  function onKey(ev) {
    if (roam?.active || ev.target !== container || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {
      ev.preventDefault();
      const list = E.filter((ent) => ent.present).sort((a, b) => b.mass - a.mass);
      if (!list.length) { return; }
      const at = list.findIndex((ent) => ent.id === state.entityId);
      const next = list[(at + (ev.key === "ArrowDown" ? 1 : list.length - 1)) % list.length];
      state.setEntity(next.id);
      setHover({ kind: "entity", id: next.id, k: next.k });
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      if (ev.shiftKey) { openTrace(state.entityId); } else { state.select({ kind: "entity", id: state.entityId }); }
    }
  }
  container.addEventListener("keydown", onKey);

  /* Free orbit: a full 360° drag ------------------------------------------------------------------
     Dragging turns the web any way: across the screen round the disc's axis without end, up and
     down over the top and underneath it, so the disc can be seen from above, from the side and
     from below. The camera carries its own up through every turn (never the world's up), so
     nothing flips at the poles; a drag keeps the left-right sense it had when it began, so
     dragging across the top never reverses. OrbitControls keeps the zoom, the pan and the
     damping feel (the drag eases out the same way); its own clamped rotation is off. "Best view",
     Home, and Esc when no card is open glide back to the angled view.
     2D (the switch, "2D / 3D" or V): the free orbit stops; a drag pans, the wheel or a pinch zooms
     (toward the pointer), with the camera straight above the web; "Best view" frames every planet. */
  const controls = stage.controls;
  const ROTATE_SPEED = controls.rotateSpeed;
  const DAMPING = controls.dampingFactor;
  const IDLE_SPIN = ((2 * Math.PI) / 60) * controls.autoRotateSpeed; // the idle orbit, rad/s
  controls.enableRotate = false;
  controls.minPolarAngle = 0;
  controls.maxPolarAngle = Math.PI;
  controls.autoRotateSpeed = 0; // the idle orbit turns here, carrying the camera's up
  const ORIGIN = new THREE.Vector3();
  const orbit = { pending: new THREE.Vector2(), sign: 1, pointers: new Map(), glide: null, best: true };
  const oOff = new THREE.Vector3();
  const oUp = new THREE.Vector3();
  const oAxis = new THREE.Vector3();
  const oQ = new THREE.Quaternion();
  const oM = new THREE.Matrix4();
  function orbitFrom() { // the camera's offset from the target and the up it really has
    oOff.copy(stage.camera.position).sub(controls.target);
    oUp.copy(stage.camera.up);
    const l2 = oOff.lengthSq();
    if (l2 > 1e-12) { oUp.addScaledVector(oOff, -oUp.dot(oOff) / l2); }
    if (oUp.lengthSq() < 1e-10) { oUp.set(0, 1, 0).applyQuaternion(stage.camera.quaternion); }
    oUp.normalize();
  }
  function orbitTurn(axis, angle) { oQ.setFromAxisAngle(axis, angle); oOff.applyQuaternion(oQ); oUp.applyQuaternion(oQ); }
  function orbitApply() { stage.camera.position.copy(controls.target).add(oOff); stage.camera.up.copy(oUp); }
  const easeGlide = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  function orbitFrame(dt) {
    const g = orbit.glide;
    if (g) {
      g.t = Math.min(1, g.t + (dt * 1000) / g.ms);
      const k = easeGlide(g.t);
      oQ.slerpQuaternions(g.qa, g.qb, k);
      // the lens and the distance change together so the frame's size eases evenly (a dolly zoom)
      const fov = g.f0 + (g.f1 - g.f0) * k;
      if (fov !== stage.camera.fov) { stage.camera.fov = fov; stage.camera.updateProjectionMatrix(); }
      const h = g.d0 * tanHalf(g.f0) + (g.d1 * tanHalf(g.f1) - g.d0 * tanHalf(g.f0)) * k;
      oOff.set(0, 0, 1).applyQuaternion(oQ).multiplyScalar(h / tanHalf(fov));
      oUp.set(0, 1, 0).applyQuaternion(oQ);
      controls.target.lerpVectors(g.t0, g.t1, k);
      if (g.mb0 !== g.mb1) { mb = g.mb0 + (g.mb1 - g.mb0) * k; moved = true; } // the wakes follow the switch
      orbitApply();
      if (g.t >= 1) {
        orbit.glide = null;
        stage.camera.up.copy(mode === "3d" ? UP : TOP_UP);
        if (g.lock) { controls.enabled = true; }
        applyModeControls();
      }
      return;
    }
    if (stage.flying || mode === "2d") { return; } // an intro or a fly-to owns the camera; 2D does not orbit
    const spin = controls.autoRotate ? IDLE_SPIN * dt : 0;
    if (Math.abs(orbit.pending.x) < 1e-6 && Math.abs(orbit.pending.y) < 1e-6 && !spin) { return; }
    const f = stage.reducedMotion ? 1 : 1 - Math.pow(1 - DAMPING, Math.min(6, dt * 60));
    const ax = orbit.pending.x * f;
    const ay = orbit.pending.y * f;
    orbit.pending.x -= ax;
    orbit.pending.y -= ay;
    orbitFrom();
    orbitTurn(UP, -ax * orbit.sign - spin);                                   // across: round the disc's axis
    if (ay) { orbitTurn(oAxis.crossVectors(oOff, oUp).normalize(), ay); }     // down: over the top; up: underneath
    orbitApply();
  }
  function onOrbitDown(ev) {
    if (orbit.glide && orbit.glide.lock) { return; } // the switch between the modes is never cut short
    if (mode === "2d") { orbit.glide = null; return; } // 2D: OrbitControls pans
    if (ev.pointerType === "mouse" && (ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey)) { return; } // those pan (OrbitControls)
    orbit.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    orbit.glide = null;
    orbitFrom();
    orbit.sign = oUp.dot(UP) < -1e-3 ? -1 : 1; // upside down past a pole: across stays the way the hand moves
  }
  function onOrbitMove(ev) {
    if (ev.buttons && !orbit.glide?.lock) { orbit.best = false; }
    const p = orbit.pointers.get(ev.pointerId);
    if (!p) { return; }
    if (ev.pointerType === "mouse" && !(ev.buttons & 1)) { orbit.pointers.delete(ev.pointerId); return; }
    if (orbit.pointers.size === 1) { // two fingers zoom and pan (OrbitControls)
      const k = ((2 * Math.PI) / Math.max(1, stage.canvas.clientHeight)) * ROTATE_SPEED;
      orbit.pending.x += (ev.clientX - p.x) * k;
      orbit.pending.y += (ev.clientY - p.y) * k;
    }
    p.x = ev.clientX;
    p.y = ev.clientY;
  }
  function onOrbitUp(ev) { orbit.pointers.delete(ev.pointerId); }
  function onOrbitWheel() { if (!(orbit.glide && orbit.glide.lock)) { orbit.glide = null; orbit.best = false; } }
  stage.canvas.addEventListener("pointerdown", onOrbitDown);
  stage.canvas.addEventListener("pointermove", onOrbitMove);
  stage.canvas.addEventListener("pointerup", onOrbitUp);
  stage.canvas.addEventListener("pointercancel", onOrbitUp);
  stage.canvas.addEventListener("wheel", onOrbitWheel, { passive: true });
  // the real skin's still shots finish a glide or a fly-to at once (a software renderer crawls through them)
  if (REAL) { world.hooks({ settle() { if (orbit.glide) { orbitFrame(1e6); } stage.settle(); } }); }

  /* The two modes and the best view ---------------------------------------------------------------- */
  const lensK = () => tanHalf(FOV3) / tanHalf(stage.camera.fov); // distances in the 3D lens → the current lens
  const quatOf = (dir, up) => new THREE.Quaternion().setFromRotationMatrix(oM.lookAt(dir, ORIGIN, up));
  const VIEW_DIR = world?.env.twin?.season?.direction(TOWARD)
    ?? (local ? TOWARD.clone().setY(-slope).normalize()
      : PIXEL ? TOWARD.clone().multiplyScalar(Math.cos(ELV))
        .addScaledVector(UP, Math.sin(ELV)).normalize() : CAM_DIR);
  const Q3 = quatOf(VIEW_DIR, UP);
  const Q2 = quatOf(UP, TOP_UP);
  // OrbitControls per mode: 2D pans with one finger or the left button and zooms toward the pointer;
  // 3D leaves the left button to the free orbit (above) and zooms toward the centre, as A did
  function applyModeControls() {
    const flat = mode === "2d";
    controls.mouseButtons.LEFT = flat ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
    controls.touches.ONE = flat ? THREE.TOUCH.PAN : THREE.TOUCH.ROTATE;
    controls.zoomToCursor = flat;
    controls.maxDistance = MAX_DIST * (flat ? tanHalf(FOV3) / tanHalf(FOV_FLAT) : 1);
  }
  /* A narrow phone (phoneFrame): every best view fits the part of the view that is free of the look switch, the time
     card and the assistant's button, and the projection is moved up so that its middle is the picture's (applyOffset:
     the centre of every turn stays where it is). A local square keeps its eye-level entrance. */
  const NAME_PX = 24; // a name below its body
  const freeFrame = () => { const { width, height } = stage.size(); return local && mode === "3d" ? null : phoneFrame(width, height); };
  const underButton = (free, right, y, r) => right > free.button.x && y + r + NAME_PX > free.button.y && y - r < free.button.end; // a body (its right side, its middle, its radius, px) or its name
  // 2D's best view: straight above the web, every present planet (its ring system and its name below
  // it) inside the frame between the caption and the telemetry
  const fitR = new THREE.Vector3();
  const fitU = new THREE.Vector3();
  function fitFlat() {
    const { width, height } = stage.size();
    const aspect = width / Math.max(1, height);
    oM.lookAt(UP, ORIGIN, TOP_UP);
    fitR.setFromMatrixColumn(oM, 0);
    fitU.setFromMatrixColumn(oM, 1);
    let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity;
    const free = freeFrame();
    const took = [];
    const take = (p, reach) => {
      const x = p.dot(fitR); const y = p.dot(fitU);
      x0 = Math.min(x0, x - reach); x1 = Math.max(x1, x + reach);
      y0 = Math.min(y0, y - reach - (free ? 0 : 1.6)); y1 = Math.max(y1, y + reach); // the name sits below the body
      if (free) { took.push(x, y, reach); }
    };
    // where the planets are in 2D (during the switch from 3D they are not there yet)
    for (const ent of E) { if (ent.planet && ent.present) { take(flatPos(ent), ISLES ? ent.planet.radius * 1.1 : (2.1 * ent.radius + 1.2) * 0.8); } }
    if (x0 === Infinity) { // nothing yet at this moment: the web as it is now
      const P = finalFrame.P2 || finalFrame.P;
      for (const ent of E) {
        if (!ent.path || !finalFrame.present[ent.k]) { continue; }
        fitP.set(P[ent.k * 3], P[ent.k * 3 + 1], P[ent.k * 3 + 2]);
        if (lay) { layTurn(fitP); }
        if (REAL) { fitP.add(world.webOffset); }
        take(fitP, ringReach(finalMass[ent.k]) * 0.8);
      }
    }
    const phone = aspect < 0.9;
    let half = Math.max((y1 - y0) / 2 / (free ? (free.bottom - free.top - NAME_PX) / height : phone ? 0.66 : 0.82), (x1 - x0) / 2 / ((phone ? 0.94 : 0.88) * aspect));
    const target = new THREE.Vector3().addScaledVector(fitR, (x0 + x1) / 2).addScaledVector(fitU, (y0 + y1) / 2);
    if (free) { // a narrow phone: in the middle of the free part (applyOffset), the lowest name in it too, and nobody under the assistant's button
      const px = () => height / (2 * half); // of a world unit
      const under = () => {
        for (let i = 0; i < took.length; i += 3) {
          if (underButton(free, width / 2 + (took[i] + took[i + 2] - (x0 + x1) / 2) * px(), (free.top + free.bottom - NAME_PX) / 2 - (took[i + 1] - (y0 + y1) / 2) * px(), took[i + 2] * px())) { return true; }
        }
        return false;
      };
      for (let k = 0; k < 20 && under(); k++) { half *= 1.02; }
      target.addScaledVector(fitU, -NAME_PX / 2 / px());
    } else if (phone) { target.addScaledVector(fitU, -half * 0.06); } // phones: a little above the middle (the telemetry and the controls below)
    target.y = 0;
    return { target, d: half / tanHalf(FOV_FLAT) };
  }
  function layTarget() { return lay ? lay.target : ORIGIN; } // the pixel skin frames its turned archipelago
  // The pixel skin, 3D: an entity chosen while a nearer island stands in front of its own (a hidden
  // island and figure) turns the camera the least way about the vertical that clears it (steps of
  // 12 degrees, up to 72 either way); the distance, lens and target stay.
  const clearR = new THREE.Vector3();
  const clearU = new THREE.Vector3();
  const clearD = new THREE.Vector3();
  const clearG = new THREE.Vector3();
  function hiddenFrom(ent, dir) {
    clearR.crossVectors(UP, dir).normalize();
    clearU.crossVectors(dir, clearR);
    const rs = ent.planet.radius * ent.planet.isle * ISLAND_CAP;
    for (const b of E) {
      if (b === ent || !b.planet || !b.present || b.presence <= 0.35) { continue; }
      clearG.subVectors(b.pos, ent.pos);
      if (clearG.dot(dir) <= 0) { continue; } // behind it
      const reach = rs + b.planet.radius * b.planet.isle * ISLAND_CAP;
      if (Math.abs(clearG.dot(clearR)) < reach && Math.abs(clearG.dot(clearU)) < reach) { return true; }
    }
    return false;
  }
  function clearLineTo(ent) {
    if (!ent || !ent.present || !ent.planet || orbit.glide) { return; }
    orbitFrom();
    const dist = oOff.length();
    if (!(dist > 0)) { return; }
    clearD.copy(oOff).divideScalar(dist);
    if (!hiddenFrom(ent, clearD)) { return; }
    for (let s = 1; s <= 6; s++) {
      for (const sign of [1, -1]) {
        clearD.copy(oOff).divideScalar(dist).applyAxisAngle(UP, sign * s * THREE.MathUtils.degToRad(12));
        if (!hiddenFrom(ent, clearD)) {
          glideTo({ q: quatOf(clearD.clone(), UP), d: dist, fov: stage.camera.fov, target: controls.target.clone() }, 900);
          return;
        }
      }
    }
  }
  function bestPose(m) {
    if (m === "2d") { const f = fitFlat(); return { q: Q2, d: f.d, fov: FOV_FLAT, target: f.target }; }
    if (local) { return { q: Q3, d: Math.hypot(5, 5 * slope) * world.M, fov: FOV3, target: REAL_AIM }; }
    if (REAL) {
      // On a narrow phone keep the full fit. Moving closer cuts off the outer people.
      const distance = fitDistance();
      const d = world.frameDistance(REAL_AIM, CAM_DIR, freeFrame() ? distance : distance * 0.55, FOV3);
      return { q: Q3, d, fov: FOV3, target: REAL_AIM };
    }
    if (ISLES) { const f = fitIsles(); return { q: Q3, d: f.d, fov: FOV3, target: f.target }; } // the islands: their own centre
    return { q: Q3, d: fitDistance(), fov: FOV3, target: layTarget() };
  }
  // a glide to a pose: the orientation (a quaternion slerp, so no pole is crossed badly), the target,
  // the lens and the distance (a dolly zoom) and, between the modes, the wakes; a switch (lock) is
  // never cut short by a drag or the wheel
  function glideTo(pose, ms, lock = false) {
    orbit.best = pose.q === Q2 || pose.q === Q3;
    orbit.pending.set(0, 0);
    // OrbitControls' damping would keep adding a drag's or a pan's remaining glide after this one ends
    // (2D: the best view landed off centre): settle it first, one frame's worth, then glide
    controls.enableDamping = false;
    controls.update();
    controls.enableDamping = true;
    orbitFrom();
    const qa = new THREE.Quaternion().setFromRotationMatrix(oM.lookAt(oOff, ORIGIN, oUp));
    orbit.glide = {
      qa, qb: pose.q, d0: oOff.length(), d1: pose.d, f0: stage.camera.fov, f1: pose.fov,
      t0: controls.target.clone(), t1: pose.target.clone(), mb0: mb, mb1: mode === "3d" ? 1 : 0,
      t: 0, ms: stage.reducedMotion ? 1 : ms, lock,
    };
    if (lock) { controls.enabled = false; controls.maxDistance = MAX_DIST * tanHalf(FOV3) / tanHalf(FOV_FLAT); }
    if (stage.reducedMotion) { orbitFrame(1); }
  }
  // "Best view" (Home; Esc with no card open; a double-click on empty space): 2D frames every planet
  // from straight above, 3D returns to the default angle
  function bestView(ms = 1100) { if (arrival) { arrival.toBest(); return; } if (mode === "3d") { liveHome(); } glideTo(bestPose(mode), ms); }
  // the live switch: the camera tilts up over the web (or back down to the angled view) while the lens
  // narrows (or widens), the planets slide to their 2D (or 3D) places, the wakes shorten (or lengthen)
  function setMode(m) {
    if (m === mode || (m !== "2d" && m !== "3d")) { return; }
    if (m === "2d") { makeFlat(); }
    mode = m;
    offset.dirty = true;
    labelControls();
    stage.setIdleDrift(!local && mode === "3d" && !world?.anchored); // 2D and a walker's view hold still
    orbit.pointers.clear();
    if (mode === "3d") { liveHome(); }
    glideTo(bestPose(mode), MODE_MS, true);
  }
  // shown from a hidden view, the stage still has its hidden size when the fly-in is framed: while it
  // runs, a new size frames the best view again and the fly-in ends there (introFrame)
  let introSize = null;
  function introFrame() {
    if (!introSize) { return; }
    if (!stage.flying) { introSize = null; return; }
    const s = stage.size();
    if (s.width === introSize.width && s.height === introSize.height) { return; }
    introSize = s;
    const pose = bestPose(mode);
    stage.retargetIntro(pose.target.clone(), pose.d);
  }
  // the intro (and the arrival from the Universe) flies in to the mode's best view: along the angled view with
  // the world's up, or (2D) down onto the web from above
  function introTo(ms, far) {
    orbit.best = true;
    orbit.glide = null;
    orbit.pending.set(0, 0);
    const pose = bestPose(mode);
    if (mode === "3d") { liveHome(); }
    stage.camera.up.copy(mode === "3d" ? UP : TOP_UP);
    stage.intro(pose.target.clone(), pose.d, ms, mode === "3d" ? VIEW_DIR : UP, far);
    introSize = stage.size();
  }
  function onOrbitKey(ev) {
    if (roam?.active || state.view !== "web") { return; }
    const key = shortcut(ev);
    if (key === "Home" || (key === "Escape" && !state.selection)) {
      ev.preventDefault(); bestView(); cue("sweep", { best: true });
    } else if (key === "v") {
      ev.preventDefault();
      if (!ev.repeat) { state.setWebMode(mode === "3d" ? "2d" : "3d"); }
    }
  }
  document.addEventListener("keydown", onOrbitKey);
  // The controls, as in the Universe (same place and look, app.css): bottom right of the view, the
  // mode switch ("2D / 3D", V) and "Best view" (Home).
  const ctrl = document.createElement("div");
  ctrl.className = "u-controls";
  ctrl.setAttribute("data-label-avoid", "");
  const modeBtn = document.createElement("button");
  modeBtn.className = "u-mode";
  modeBtn.type = "button";
  const mode2 = document.createElement("span");
  mode2.className = "u-mode-opt";
  mode2.textContent = "2D";
  const mode3 = document.createElement("span");
  mode3.className = "u-mode-opt";
  mode3.textContent = "3D";
  modeBtn.append(mode2, mode3);
  const bestBtn = document.createElement("button");
  bestBtn.className = "u-best";
  bestBtn.type = "button";
  {
    const svg = svgEl("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" });
    svg.append(svgEl("path", { d: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5" }), svgEl("circle", { class: "dot", cx: 12, cy: 12, r: 1.6 }));
    bestBtn.appendChild(svg);
  }
  const bestText = document.createElement("span");
  bestText.className = "u-best-text";
  bestBtn.appendChild(bestText);
  const places = REAL ? createPlaces(ctrl, stage, world.env, opts.choice, (choice) =>
    state.replacePlace((section) => create(section, state, { choice }))) : null;
  ctrl.append(modeBtn, bestBtn);
  container.appendChild(ctrl);
  const roam = REAL ? createRoam(container, stage, world, t, () => {
    const going = orbit.glide;
    if (stage.flying || going?.lock || !world.canWalk()) { return false; }
    orbit.glide = null;
    state.pause();
    if (state.selection) { state.select(null); }
    world.models.close(false);
    setHover(null);
    orbit.pending.set(0, 0);
    orbit.pointers.clear();
    return going ? { eye: new THREE.Vector3(0, 0, going.d1).applyQuaternion(going.qb).add(going.t1), target: going.t1 } : true;
  }, (shift, back) => {
    REAL_AIM.add(shift);
    orbit.best = false;
    stage.setIdleDrift(false);
    moved = lookDirty = labelsDirty = offset.dirty = true;
    if (back) {
      const eye = back.eye.sub(back.target);
      glideTo({
        q: quatOf(eye.clone().normalize(), UP), d: eye.length(),
        fov: stage.camera.fov, target: back.target,
      }, 3000);
    }
  }, () => mode, () => Boolean(orbit.glide)) : null;
  const recall = createRecall(container, state, {
    canvas: stage.canvas,
    hue: id => entityHues(data).css.get(id),
    hit(x, y) {
      if (!roam?.active) {
        for (const label of container.querySelectorAll(".label[data-label]:not(.is-hidden)")) {
          const b = label.getBoundingClientRect();
          if (x >= b.left && x <= b.right && y >= b.top && y <= b.bottom &&
              data.entity(label.dataset.label)) { return label.dataset.label; }
        }
      }
      const r = stage.canvas.getBoundingClientRect();
      if (REAL) { return world.subjectAt(x - r.left, y - r.top); }
      return E[pickPlanet(stage, planetList, x - r.left, y - r.top)]?.id ?? null;
    },
    pause(on) {
      if (roam?.active) { roam.pause(on); return; }
      if (on) {
        setHover(null);
        if (state.selection) { state.select(null); }
        world?.models.close(false);
      }
      stage.setIdleDrift(!on && !local && mode === "3d" && !world?.anchored);
    },
    change(filter) {
      if (!roam?.active && big) {
        for (const id of filter?.who || []) { admit(id); }
      }
      for (const ent of E) {
        const muted = Boolean(filter && !filter.subjects.has(ent.id));
        if (muted === ent.muted) { continue; }
        ent.muted = muted;
        if (REAL) { ent.planet?.setDim(); }
      }
      lookDirty = labelsDirty = true;
    },
    choose(m, who) {
      if (roam?.active) {
        const id = [...who, ...data.anchors(m)].find(id => world.walking(id));
        roam.guide(id, id && data.displayName(id), m);
        return;
      }
      state.select({ kind: "memory", id: m.id });
      // Selection can admit new subjects. Aim once their deck or arc has a world position.
      const off = stage.onRender(() => {
        off();
        if (state.selection?.id !== m.id) { return; }
        const mm = memById.get(m.id);
        if (!mm?.st || !mm.anchors.length) { return; }
        const target = new THREE.Vector3();
        if (!world?.cardPoint(m.id, target, true)) { pointOfMemory(mm, target); }
        orbit.best = false;
        stage.flyTo(target, REAL ? 8 * world.M : 16 * lensK(), 750);
      });
    },
  });
  function labelControls() {
    bestText.textContent = t("web.best");
    bestBtn.setAttribute("aria-label", t("web.best"));
    bestBtn.title = t("web.best_tip");
    const three = mode === "3d";
    mode2.classList.toggle("is-on", !three);
    mode3.classList.toggle("is-on", three);
    modeBtn.setAttribute("aria-label", t(three ? "web.mode_to_2d" : "web.mode_to_3d"));
    modeBtn.title = t(three ? "web.mode_to_2d" : "web.mode_to_3d");
  }
  labelControls();
  applyModeControls();
  bestBtn.addEventListener("click", () => { bestView(); cue("sweep", { best: true }); });
  modeBtn.addEventListener("click", () => state.setWebMode(mode === "3d" ? "2d" : "3d"));
  // The fabric lies under the web: seen edge-on or from below it fades away, so it never lies over a planet.
  let fabricFade = 1;
  function fadeFabric() {
    const cam = stage.camera.position;
    const elev = (cam.y - fabric.y) / Math.max(1e-3, cam.distanceTo(controls.target));
    // 2D: seen straight from above the fabric is only a faint ground under the graph
    const v = THREE.MathUtils.smoothstep(elev, 0.03, 0.22) * (PIXEL ? 1 : 0.35 + 0.65 * mb); // the pixel skin: the land stays whole in 2D
    if (PIXEL) { fabric.setMist(0.35 * (1 - mb)); } // ... and hazier seen straight from above
    if (Math.abs(v - fabricFade) > 0.004 || (v !== fabricFade && (v === 0 || v === 1))) { fabricFade = v; fabric.setOpacity(v); if (clouds) { clouds.setOpacity(v); } }
  }

  /* Camera ---------------------------------------------------------------------------------------- */
  const offset = { y: 0, ty: 0, w: 0, h: 0, dirty: true };
  const panels = panelOffset(stage, state, (id) => {
    const ent = E[entIndex.get(id)];
    return ent && ent.present ? ent.pos : null;
  });
  function measureOffset() {
    offset.dirty = false;
    const free = arrival ? null : freeFrame(); // (the arrival lands in the pose handed to it)
    const space = panelSpace(container, state.selection);
    const { width, height } = stage.size();
    offset.ty = space.lift || (free ? (height - free.top - free.bottom) / 2 : 0);
    panels.aim(space, (width - space.left - space.right) / 2);
  }
  function applyOffset(dt) {
    if (orbit.pointers.size || (!freeFrame() && (orbit.glide || stage.flying || arrival))) { return; }
    const { width, height } = stage.size();
    // The card changes its side when a phone is turned: measure again at every new size.
    if (offset.dirty || offset.w !== width || offset.h !== height) { measureOffset(); }
    const k = stage.reducedMotion || (offset.w === 0 && freeFrame()) ? 1 : 1 - Math.exp(-dt * 6); // (a narrow phone's first frame: there at once)
    offset.w = width;
    offset.h = height;
    offset.y = Math.abs(offset.ty - offset.y) < 0.5 ? offset.ty : offset.y + (offset.ty - offset.y) * k;
    panels.apply(k, offset.y);
  }

  // The camera distance that frames the whole web (as of now) along CAM_DIR in the 3D lens, labels included.
  const fitCam = new THREE.PerspectiveCamera();
  const fitP = new THREE.Vector3();
  function fitDistance(dir = VIEW_DIR) {
    if (ISLES) { return fitIsles().d; }
    const { width, height } = stage.size();
    fitCam.fov = FOV3;
    fitCam.aspect = width / Math.max(1, height);
    fitCam.near = 0.1;
    fitCam.far = 3000;
    fitCam.updateProjectionMatrix();
    const tanHalf = Math.tan(THREE.MathUtils.degToRad(fitCam.fov) / 2);
    const free = freeFrame();
    const high = free ? (free.bottom - free.top) / height : 0.84; // the free part's half height (applyOffset puts its middle in the picture's)
    const low = free ? high - (2 * NAME_PX) / height : lay && !PORTRAIT ? 0.62 : 0.84; // the pixel skin: clear of the moment panel
    let lo = 10;
    let hi = 240;
    for (let it = 0; it < 22; it++) {
      const d = (lo + hi) / 2;
      fitCam.position.copy(dir).multiplyScalar(d).add(layTarget());
      fitCam.lookAt(layTarget());
      fitCam.updateMatrixWorld();
      let ok = true;
      for (const ent of E) {
        if (!ent.path || !finalFrame.present[ent.k]) { continue; }
        if (lay) { layFinal(ent, fitP); } else { fitP.set(finalFrame.P[ent.k * 3], finalFrame.P[ent.k * 3 + 1], finalFrame.P[ent.k * 3 + 2]); }
        const depth = -fitP.clone().applyMatrix4(fitCam.matrixWorldInverse).z;
        fitP.project(fitCam);
        const r = (ringReach(finalMass[ent.k]) * 0.8) / (Math.max(depth, 1) * tanHalf);
        if (Math.abs(fitP.x) + r / fitCam.aspect > 0.92 || fitP.y + r > high || fitP.y - r < -low
          || (free && underButton(free, (fitP.x + r / fitCam.aspect + 1) * width / 2, (free.top + free.bottom - fitP.y * height) / 2, (r * height) / 2))) { ok = false; break; }
      }
      if (ok) { hi = d; } else { lo = d; }
    }
    return hi;
  }
  // The Cloud Isles skin: the islands' own extents on screen (the grass cap's real radius beside it,
  // the figure and its name above, the cone and a name below), and the target moved so their
  // projected box sits at the frame's centre (the low view leaves no empty sky over the web).
  const isleR = new THREE.Vector3();
  const isleU = new THREE.Vector3();
  const isleT = new THREE.Vector3();
  const isleQ = new THREE.Vector3();
  const ISLE_FIG_TOP = 1.7; // world units above an island's centre: the figure (and its flag)
  const ISLE_CONE = 1.05; // an island's cone below its cap, in cap radii
  let isleFitLast = null;
  function fitIsles() {
    const { width, height } = stage.size();
    // a hidden view's stage is 1 x 1 (shown again, it flies in before its first real frame): the
    // fit of its last real size stands
    if ((width < 2 || height < 2) && isleFitLast) { return { d: isleFitLast.d, target: isleFitLast.target.clone() }; }
    const aspect = width / Math.max(1, height);
    const phone = aspect < 0.9;
    fitCam.fov = FOV3;
    fitCam.aspect = aspect;
    fitCam.near = 0.1;
    fitCam.far = 3000;
    fitCam.updateProjectionMatrix();
    const tanH = Math.tan(THREE.MathUtils.degToRad(fitCam.fov) / 2);
    const plate = 30 / Math.max(1, height / 2); // a name plate's height (NDC)
    // phones: the telemetry and the skin switch cover the bottom of the frame
    const xMax = 0.95;
    const free = freeFrame();
    const yTop = free ? (free.bottom - free.top) / height : phone ? 0.8 : 0.84;
    const yBot = free ? -yTop : phone ? -0.5 : -0.9;
    const figTop = ISLE_FIG_TOP * isleFigK();
    isleT.set(0, 0, 0);
    let best = 60;
    const box = { x0: 0, x1: 0, y0: 0, y1: 0, hit: false }; // hit: an island or its name under the assistant's button
    const drawnOnly = E.some((ent) => ent.drawn && ent.path && finalFrame.present[ent.k]); // the islands drawn (a candidate not drawn leaves no gap)
    const measure = (d) => { // the islands' box on screen from distance d round isleT (false: none shown)
      fitCam.position.copy(isleT).addScaledVector(CAM_DIR, d);
      fitCam.lookAt(isleT);
      fitCam.updateMatrixWorld();
      isleR.setFromMatrixColumn(fitCam.matrixWorld, 0);
      box.x0 = Infinity; box.x1 = -Infinity; box.y0 = Infinity; box.y1 = -Infinity; box.hit = false;
      for (const ent of E) {
        if (!ent.path || !finalFrame.present[ent.k] || (drawnOnly && !ent.drawn)) { continue; }
        const star = ent.k === userK;
        const r = ISL.isleRadius(planetRadius(finalMass[ent.k]), star) * 1.1;
        const y = finalFrame.P[ent.k * 3 + 1];
        const px = finalFrame.P[ent.k * 3];
        const pz = finalFrame.P[ent.k * 3 + 2];
        isleQ.set(px, y, pz).addScaledVector(isleR, -r).project(fitCam); box.x0 = Math.min(box.x0, isleQ.x);
        isleQ.set(px, y, pz).addScaledVector(isleR, r).project(fitCam); box.x1 = Math.max(box.x1, isleQ.x);
        if (free && !box.hit) {
          const right = (isleQ.x + 1) * width / 2; const at = (free.top + free.bottom - isleQ.y * height) / 2;
          box.hit = underButton(free, right, at, right - (isleQ.set(px, y, pz).project(fitCam).x + 1) * width / 2);
        }
        isleQ.set(px, y + figTop, pz).project(fitCam); box.y1 = Math.max(box.y1, isleQ.y + plate);
        isleQ.set(px, y - r * ISLE_CONE, pz).project(fitCam); box.y0 = Math.min(box.y0, isleQ.y - plate);
      }
      return box.x0 <= box.x1;
    };
    for (let pass = 0; pass < 3; pass++) {
      let lo = 6;
      let hi = 240;
      for (let it = 0; it < 22; it++) {
        const d = (lo + hi) / 2;
        const ok = !measure(d) || (box.x0 >= -xMax && box.x1 <= xMax && box.y1 <= yTop && box.y0 >= yBot && !box.hit);
        if (ok) { hi = d; } else { lo = d; }
      }
      best = hi;
      if (!measure(best)) { break; }
      // move the target so the box's centre meets the middle of the allowed area (in the plane at the target)
      isleU.setFromMatrixColumn(fitCam.matrixWorld, 1);
      const hh = best * tanH;
      isleT.addScaledVector(isleR, ((box.x0 + box.x1) / 2) * hh * aspect)
        .addScaledVector(isleU, ((box.y0 + box.y1) / 2 - (yTop + yBot) / 2) * hh);
    }
    if (width >= 2 && height >= 2) { isleFitLast = { d: best, target: isleT.clone() }; }
    return { d: best, target: isleT.clone() };
  }

  const offs = [
    onAssistant(() => { offset.dirty = true; }),
    state.on("time", () => { roam?.exit(); moved = true; }),
    state.on("moment", () => { moved = true; labelsDirty = true; }),
    state.on("select", (sel) => {
      if (sel) { roam?.exit(); }
      admitForced();
      if (REAL && sel) { world.models.close(false); } // one card at a time
      lookDirty = true; selDirty = true; labelsDirty = true; offset.dirty = true;
      if (hoverHit && sel && hoverHit.id === sel.id) { hover.hide(); }
      clearWant = null; // the pixel skin: a turn asked for an earlier choice is dropped (cleared or changed)
      // Phones: the card is a sheet over the bottom; fly so the chosen planet sits in the open top.
      const { width, height } = stage.size();
      if (sel && sel.kind === "entity" && width < height) {
        const ent = E[entIndex.get(sel.id)];
        if (ent && ent.present) { stage.flyTo(ent.pos.clone(), Math.min(stage.camera.position.distanceTo(stage.controls.target), bestPose(mode).d * 0.62), 900); }
      } else if (PIXEL && mode === "3d" && sel && sel.kind === "entity") { // the pixel skin: a chosen island hidden behind a nearer one comes into view
        clearWant = sel.id;
      }
    }),
    state.on("entity", () => { roam?.exit(); labelsDirty = true; if (big) { admitForced(); lookDirty = true; } }),
    state.on("wmode", (m) => { roam?.exit(); setMode(m); }),
    state.on("picks", () => { admitForced(); lookDirty = true; labelsDirty = true; selDirty = true; }),
    state.on("greet", (g) => { // the Cloud Isles skin: a greeting figure turns toward the viewer and waves (sound.js)
      if (!ISLES || !g || !entIndex.has(g.id)) { return; }
      const ent = E[entIndex.get(g.id)];
      if (ent && ent.planet && ent.planet.greet) { ent.planet.greet(stage.camera.position); }
    }),
    state.on("figures", (id) => { // another figure was chosen for one person
      const ent = id && entIndex.has(id) ? E[entIndex.get(id)] : null;
      if (ent && ent.planet && ent.planet.refigure) { ent.planet.refigure(); }
    }),
    state.on("portrait", id => labels.redecorate(id)),
    state.on("lang", () => { langDirty = true; selDirty = true; labelControls(); roam?.label(); if (hoverHit) { const h = hoverHit; hoverHit = null; setHover(h); } }),
    state.on("motion", (v) => { stage.setReducedMotion(v); offset.dirty = true; M.forEach((mm) => { mm.birth = BIRTH_NONE; }); lookDirty = true; }),
  ];

  // Quality tiers: below high, the sky's drift and gas streaks go first.
  const offQ = stage.onQuality((q) => {
    const top = q.name === "high";
    sky.setVolumetric(top);
    wakes.setQuality(q.particles, top);
  });

  // First placement before the first frame, so the intro already shows the web.
  if (mode === "2d") { makeFlat(); }
  measure(shownAt);
  troughList = topTroughs();
  placeAll(1);
  // Restore the web and camera together, before drawing anything at the old origin.
  const restoredView = roam?.restore();
  for (const ent of E) { if (ent.planet && ent.present) { ent.presence = 1; ent.planet.setRadius(ent.radius); } }
  drawLooks();
  placeNebula();
  placeWorld();
  updateTelemetry();
  lookDirty = false;

  // built by the real skin's easter egg beside the town (main.js prepareLook): the camera starts at
  // the pose the egg lands in
  const landing = !REAL && mode === "3d" && opts.landing && opts.landing.pose ? opts.landing : null;
  const handed = landing && landing.pose;
  if (handed && handed.position && handed.target) {
    stage.controls.target.fromArray(handed.target);
    stage.camera.position.fromArray(handed.position);
    stage.camera.up.fromArray(handed.up || [0, 1, 0]);
    stage.camera.lookAt(stage.controls.target);
  } else if (!restoredView) {
    if (local || world?.resuming || world?.anchored || state.options.intro === false) {
      const pose = bestPose(mode);
      stage.controls.target.copy(pose.target);
      stage.camera.position.copy(pose.target).addScaledVector(mode === "3d" ? VIEW_DIR : UP, pose.d);
      stage.camera.up.copy(mode === "3d" ? UP : TOP_UP);
    } else {
      introTo(3200);
    }
  }
  stage.setIdleDrift(!local && mode === "3d" && !world?.anchored && !world?.resuming);
  stage.onFirstFrame(() => { state.markReady("web"); flatMay = true; makeFlatSoon(); });
  // the arrival after the real skin's easter egg (gather.js): the egg's world, still moving away, gives
  // way to the user's body while the camera goes on pulling back and the other planets gather in
  const settled = () => { if (landing && landing.onSettled) { landing.onSettled(); } }; // the town can go
  arrival = landing && landing.gather ? createArrival({
    stage, container, pose: landing.pose, dir: CAM_DIR,
    user: () => E[userK],
    others: () => E.filter((ent) => ent.k !== userK && ent.planet && ent.present),
    lights: () => [fabric, wakes, dust, arcs, bonds, nebula].map((f) => f.object), // the memory light, faded in late
    bestPose: () => { const p = bestPose("3d"); return { target: p.target, dist: p.d }; },
    onDone: () => { arrival = null; offset.dirty = true; moved = true; labelsDirty = true; settled(); },
  }) : null;
  // the egg hands its world over (its overlay, its clock, its speed) just before the swap: this
  // frame is drawn now, so the swap shows it in the same frame as the egg's last
  function receive(handover) {
    const user = E[userK];
    let body = null;
    if (user && user.present) {
      const at = stage.project(user.pos, {});
      body = { x: at.x, y: at.y, r: user.radius * stage.pxPerUnit(user.pos) };
    }
    if (state.options.debug) { window.__qm_handoff = { egg: handover.body || null, landed: body }; } // #debug=1 only: the hand-off check
    if (arrival) {
      arrival.receive(handover);
    } else if (handover.overlay) { // reduced motion: the egg's space fades off the normal view
      const gl = handover.overlay;
      container.appendChild(gl.canvas);
      const ms = 300;
      gl.canvas.style.transition = `opacity ${ms}ms cubic-bezier(0.33, 0, 0.2, 1)`;
      void gl.canvas.offsetWidth;
      gl.canvas.style.opacity = "0";
      window.setTimeout(() => { gl.dispose(); settled(); }, ms + 80);
    }
    stage.render();
  }
  if (landing) { stage.render(); } // built while the egg rises: its shaders ready before the swap
  if (!REAL && state.options.debug) { window.__qm_arrival = () => arrival; } // #debug=1 only: a probe for the stills and the clip
  if (state.options.debug) { // inspection only (#debug=1): the screenshot tool freezes a materialization still with it
    // the free orbit's pose: {dEl, dAz} (radians, from the angled view; elevation may pass ±90°), {dist} × the
    // framing distance; returns the pose and the camera's up (y < 0: upside down past a pole)
    window.__qmu_web_camera = (opts) => {
      const EL0 = Math.asin(VIEW_DIR.y);
      if (opts) {
        orbit.glide = null;
        orbit.pending.set(0, 0);
        const el = EL0 + (opts.dEl || 0);
        const az = AZ + (opts.dAz || 0);
        const h = new THREE.Vector3(Math.sin(az), 0, Math.cos(az));
        const fit = ISLES ? fitIsles() : null; // the Cloud Isles skin: round the islands' own centre
        const d = (fit ? fit.d : fitDistance()) * lensK() * (opts.dist || 1);
        controls.target.copy(fit ? fit.target : layTarget());
        stage.camera.position.copy(controls.target).addScaledVector(h, Math.cos(el) * d).addScaledVector(UP, Math.sin(el) * d);
        stage.camera.up.copy(h).multiplyScalar(-Math.sin(el)).addScaledVector(UP, Math.cos(el));
        controls.update();
      }
      orbitFrom();
      return { el: THREE.MathUtils.radToDeg(Math.asin(oOff.y / oOff.length())), az: THREE.MathUtils.radToDeg(Math.atan2(oOff.x, oOff.z)), upY: oUp.y, fabric: fabricFade, h: stage.canvas.clientHeight };
    };
    window.__quotemem_web = {
      E, M, stage, fabric, isles: ISLES ? { env, bonds, coins, plan: layout.plan, pick: (x, y) => pick(x, y) } : null, redraw() { lookDirty = true; }, state, get mode() { return mode; }, get mb() { return mb; },
      // the 2D layout's counts (crossings, overlaps, lines through bodies and names, before and after),
      // how far it moved the planets and its time; null until it is made
      flatInfo: () => layout.flatStats(),
      // what is built and drawn (the scale bench reads it)
      crowd: () => ({ ...crowdNow }), // the most arcs round one body and bonds ending at one body, drawn now
      objects: () => ({
        candidates: E.length, rows: cap, planets: E.filter((ent) => ent.planet).length,
        drawn: E.filter((ent) => ent.drawn && ent.planet && ent.planet.object.visible).length,
        fading: E.filter((ent) => !ent.drawn && ent.planet && ent.planet.object.visible).length, arcs: arcCount, bonds: bondCount, hudEntities: counts.ent,
        labels: [...container.querySelectorAll(".label-planet, .label-focus")].filter((el) => !el.classList.contains("is-hidden")).length,
        keyframes: frames.length,
      }),
    };
    // the names at the current pose: present planets against their names shown whole, names on names
    // and names cut by the frame; logs `bench names {…}`
    window.__qmu_web_names = () => {
      const present = E.filter((ent) => ent.planet && ent.present && ent.presence > 0.35).length;
      const box = container.getBoundingClientRect();
      const rects = [];
      container.querySelectorAll(".label-planet, .label-focus").forEach((el) => {
        if (el.classList.contains("is-hidden") || el.classList.contains("is-dot")) { return; }
        const main = el.querySelector(".label-main") || el;
        const r = main.getBoundingClientRect();
        rects.push({ text: main.textContent, x0: r.left - box.left, y0: r.top - box.top, x1: r.right - box.left, y1: r.bottom - box.top });
      });
      let overlaps = 0;
      for (let i = 0; i < rects.length; i++) {
        for (let j = i + 1; j < rects.length; j++) {
          const a = rects[i]; const b = rects[j];
          if (a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1) { overlaps += 1; }
        }
      }
      const cut = rects.filter((r) => r.x0 < 0 || r.y0 < 0 || r.x1 > box.width || r.y1 > box.height).length;
      const out = { mode, present, names: rects.length, overlaps, cut, figures: labels.figureHits(), fov: Math.round(stage.camera.fov * 10) / 10 };
      console.log("bench names " + JSON.stringify(out));
      return out;
    };
    // the pixel skin's bridges on screen: each drawn pair's rim ends, steepest first ({a, b, dx, dy,
    // steep: |dy| / |dx|}); a bridge to the camera's side must not stand as a ladder
    window.__qmu_web_bridges = () => {
      const out = [];
      const seen = new Set();
      for (let i = 0; i < bondCount; i++) {
        const mm = bondMem[i];
        if (!mm || bondRole[i] || !mm.main || mm.main.length !== 2 || !mm.rimEnds) { continue; }
        const key = mm.main.join(":");
        if (seen.has(key)) { continue; }
        seen.add(key);
        const a = stage.project(mm.rimEnds[0], {});
        const b = stage.project(mm.rimEnds[1], {});
        if (!a.visible || !b.visible) { continue; }
        const dx = Math.abs(b.x - a.x);
        const dy = Math.abs(b.y - a.y);
        out.push({ a: E[mm.main[0]].id, b: E[mm.main[1]].id, dx: Math.round(dx), dy: Math.round(dy), steep: dy / Math.max(1, dx) });
      }
      return out.sort((p, q) => q.steep - p.steep);
    };
    // the pixel skin: each drawn island's screen box (its cap, the cone below and the figure above,
    // CSS px) and whether a nearer island's box cuts into the user's
    window.__qmu_web_isles = () => {
      const out = [];
      for (const ent of E) {
        if (!ent.planet || !ent.present || ent.presence <= 0.35) { continue; }
        const p = stage.project(ent.pos, {});
        if (!p.visible) { continue; }
        const r = ent.planet.radius * (ent.planet.isle || 1) * ISLAND_CAP * stage.pxPerUnit(ent.pos);
        out.push({ id: ent.id, x: Math.round(p.x), y: Math.round(p.y), r: Math.round(r), depth: p.depth, box: [p.x - r, p.y - 1.1 * r, p.x + r, p.y + 0.6 * r] });
      }
      const u = out.find((o) => o.id === "user");
      const meets = (a, b) => a.box[0] < b.box[2] && b.box[0] < a.box[2] && a.box[1] < b.box[3] && b.box[1] < a.box[3];
      const covers = u ? out.filter((o) => o !== u && o.depth < u.depth && meets(o, u)).map((o) => o.id) : [];
      return { isles: out, covers, lay: lay && { th: Math.atan2(lay.sin, lay.cos), nudge: Object.fromEntries(E.filter((e) => e.layNudge).map((e) => [e.id.slice(-4), +e.layNudge.toFixed(2)])) } };
    };
    // where a planet is on screen (page coordinates), for the screenshot tool to point at
    stage.probe = (kind, text) => {
      if (kind !== "entity") { return null; }
      const k = entIndex.get(data.findEntity(text));
      if (k === undefined || !E[k].present) { return null; }
      const out = {};
      stage.project(E[k].pos, out);
      const r = stage.canvas.getBoundingClientRect();
      return { x: out.x + r.left, y: out.y + r.top };
    };
  } // inspection only (#debug=1)

  /* The real skin's easter egg (real-egg.js): pushing past the farthest zoom rises into space and lands
     on the Cosmos look. It lands where the Cosmos web will draw the user's body on its first frame:
     along the Cosmos 3D view's direction (its elevation for this window's shape, the same lens), at
     the user's place in the Cosmos layout at the shown moment (the plaza holds everyone at chest
     height instead), with the camera close (the body large in the view: gather.js pulls back from
     there) or, under reduced motion, in the normal framing. */
  const landCam = new THREE.PerspectiveCamera();
  const landP = new THREE.Vector3();
  const landM = new THREE.Matrix4(); const landM2 = new THREE.Matrix4(); const landM3 = new THREE.Matrix4();
  const CLOSE_R = 0.4; // the body's radius in the close view, as a share of the view's shorter side
  function cosmosLanding() {
    const user = E[userK];
    if (!user || !user.present || !user.path) { return null; }
    const { width, height } = stage.size();
    const el = THREE.MathUtils.degToRad(width < height ? 56 : 30); // the Cosmos web's elevation (EL)
    const dir = TOWARD.clone().multiplyScalar(Math.cos(el)).addScaledVector(UP, Math.sin(el)).normalize();
    pathPoint(user, shownAt, landP).add(translationAt(shownAt, trans)); // placeEntity without the plaza's height
    const view = (target, d) => {
      landCam.copy(stage.camera); // the lens, the aspect and any view offset (an open card)
      landCam.fov = FOV3;
      landCam.position.copy(target).addScaledVector(dir, d);
      landCam.up.copy(UP);
      landCam.lookAt(target);
      landCam.updateProjectionMatrix();
      landCam.updateMatrixWorld();
      const dist = landCam.position.distanceTo(landP);
      const at = landP.clone().project(landCam);
      // the home planet as this view sees it (home.js): its turn and its sun in the camera's axes
      const toCam = landM.extractRotation(landCam.matrixWorldInverse);
      const rot = new THREE.Matrix3().setFromMatrix4(landM2.makeRotationFromQuaternion(HOME_FRAME).transpose().multiply(landM3.copy(toCam).transpose()));
      return {
        pose: { position: landCam.position.toArray(), target: target.toArray(), up: [0, 1, 0], fov: FOV3 },
        body: { x: (at.x * 0.5 + 0.5) * width, y: (-at.y * 0.5 + 0.5) * height, r: user.radius * height / (2 * tanHalf(FOV3) * dist), dist: dist / user.radius },
        globe: { rot: rot.toArray(), light: SUN_DIR.clone().applyMatrix4(toCam).toArray() },
      };
    };
    const near = user.radius * height / (2 * tanHalf(FOV3) * CLOSE_R * Math.min(width, height));
    return { best: view(ORIGIN, fitDistance(dir)), close: view(landP.clone(), near) };
  }
  const egg = REAL ? createEgg({
    stage, container, landing: cosmosLanding,
    canStart: () => !roam.active && mode === "3d" && state.view === "web" && !orbit.glide && !stage.flying,
    // the Cosmos web, built beside the town while the egg rises and swapped in where it lands
    prepare: (land) => (state.prepareLook ? state.prepareLook("cosmos", (section) => create(section, state, { look: "cosmos", landing: land })) : null),
  }) : null;
  if (REAL && state.options.debug) { window.__qm_egg = egg; } // #debug=1 only: a probe for the stills and the clip
  let shown = false;
  function webVisibility() { world.env.setVisible(shown && !document.hidden); }
  if (REAL) { document.addEventListener("visibilitychange", webVisibility); }

  /* Where a memory is drawn at the shown moment (its plank, coin, arc or card, as the selection marks
     it), in page px; null when it is not drawn then or is off the picture (together.js). */
  const memPoint = new THREE.Vector3();
  const memScreen = {};
  function memoryPoint(id) {
    const mm = memById.get(id);
    if (!mm || !mm.st) { return null; }
    stage.project(pointOfMemory(mm, memPoint), memScreen);
    if (!memScreen.visible) { return null; }
    const r = stage.canvas.getBoundingClientRect();
    return { x: memScreen.x + r.left, y: memScreen.y + r.top };
  }

  return {
    stage,
    memoryPoint,
    show(opts = {}) {
      shown = true;
      places?.show();
      state.greetsOnMeeting = REAL; // the real skin: a pick stays quiet, people greet when they meet (sound.js)
      if (REAL) { webVisibility(); }
      // Arriving from the Universe view: a short fly-in to the whole web, framed at the size the stage
      // has now (it was shrunk to its empty section while hidden; under reduced motion the view is set at
      // once, with no flight left to correct it when the size comes back)
      if (opts.arrive && !world?.anchored && !world?.resuming) { stage.resize(); introTo(700, 2.2); }
      stage.start();
      makeFlatSoon();
    },
    hide({ contextLost = false } = {}) {
      recall.hide();
      roam?.exit();
      stage.stop();
      places?.hide();
      if (contextLost && egg) { egg.dispose(); }
      shown = false;
      if (REAL) { webVisibility(); }
      setHover(null); flatStop();
    },
    receive,
    resize() { stage.resize(); offset.dirty = true; offset.w = 0; if (arrival) { arrival.resize(); } },
    dispose() {
      flatStop();
      recall.dispose();
      roam?.dispose();
      places?.dispose();
      if (REAL) { document.removeEventListener("visibilitychange", webVisibility); }
      if (chatter) { chatter.dispose(); }
      if (plates) { plates.dispose(); }
      if (bucketList) { bucketList.dispose(); }
      offs.forEach((off) => off());
      offQ();
      offPointer();
      container.removeEventListener("keydown", onKey);
      document.removeEventListener("keydown", onOrbitKey);
      ["pointerdown", "pointermove", "pointerup", "pointercancel"].forEach((n, i) => stage.canvas.removeEventListener(n, [onOrbitDown, onOrbitMove, onOrbitUp, onOrbitUp][i]));
      stage.canvas.removeEventListener("wheel", onOrbitWheel);
      ctrl.remove();
      labels.dispose(); hover.dispose(); chosen.dispose(); tele.dispose();
      E.forEach((ent) => { if (ent.planet) { ent.planet.dispose(); } });
      [arcs, bonds, nebula, wakes, dust, fabric, sky, stars, mask].forEach((x) => x.dispose());
      if (clouds) { clouds.dispose(); }
      if (egg) { egg.dispose(); }
      if (arrival) { arrival.dispose(); }
      if (world) { world.dispose(); }
      if (window.__qm_real === world) { delete window.__qm_real; } // the probes let go of the town and the egg
      if (window.__qm_egg === egg) { delete window.__qm_egg; }
      stage.dispose();
    },
  };
}
