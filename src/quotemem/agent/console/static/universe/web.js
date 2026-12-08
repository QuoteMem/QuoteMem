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

   Interface: create(container, state) → {show(), hide(), resize(), dispose()}.
   Keys while the view has focus: ↑/↓ move the focus between planets (largest first), Enter
   opens the focused planet's card, Shift+Enter its Universe trace. */

import {
  THREE, PALETTE, DAY, NOISE_GLSL, createStage, createPlanet, createArcField,
  createFilamentField, createSpriteField, createBodyMask, underBodies, createLabelLayer, createHud,
  LIGHT_LAYER, onLightLayer, stageHaze, typeColor, arcLook, arcOrbit, filamentLook, planetRadius,
  nebulaMix, nebulaTexture, pickPlanet, strength, hash01,
} from "./web-kit.js";
import { createDeepSky, skyTurn, createStarfield as createStillStars } from "./common.js"; // the Universe's calm sky and still stars
import { exposeSunDebug } from "./sun.js";
import { cue } from "./sound.js";
import { COMIC } from "./skin.js";

/* The comic skin's shaders for the fabric and the wakes, fetched only when that skin is on. */
const { COMIC_U, FABRIC_FRAG, WEB_WAKE_FRAG, WEB_DUST_FRAG } = COMIC ? await import("./comic.js") : {};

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
const ARC_SLOTS = 1024;      // arc slots: one per memory about one entity
// Past these, the strongest at the moment are drawn, focus first (never the oldest first).
const CANDIDATES = 80;       // entities laid out and given a worldline, a wake, a nebula and (once drawn) a planet:
                             // the user and the heaviest as of now, plus the focus entity, the picks and the selection
const SPARE = 16;            // room for entities that join later (a pick or a selection outside the candidates)
const PLANET_CAP = 60;       // planets drawn at once: the user, the focus, picks and selection, then the heaviest at the moment
const LABEL_CAP = 40;        // planet names at once, by priority (focus, picks, mass); the rest on hover
const PULSE_GAP = 1.1;       // s between two moment ripples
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
  wakeHead: new THREE.Color("#93a0f2"),
  wakeTail: new THREE.Color("#5b4cc4"),
  dust: new THREE.Color("#6f78c0"),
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
    fragmentShader: COMIC ? FABRIC_FRAG : `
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
      }`,
    transparent: true, depthWrite: false, blending: COMIC ? THREE.NormalBlending : THREE.AdditiveBlending, side: THREE.DoubleSide,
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

/* Telemetry: a thin monospace HUD (bottom left) and a scanning reticle -------------------- */
const SVG = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG, tag);
  Object.keys(attrs).forEach((k) => node.setAttribute(k, String(attrs[k])));
  return node;
}

function createTelemetry(container) {
  const div = (cls, text) => { const d = document.createElement("div"); d.className = cls; if (text) { d.textContent = text; } return d; };
  const span = (cls) => { const s = document.createElement("span"); s.className = cls; return s; };
  const root = div("web-hud");
  root.setAttribute("aria-hidden", "true");

  const scan = div("web-scan");
  const ring = svgEl("svg", { viewBox: "0 0 200 200", class: "scan-layer scan-ticks" });
  for (let i = 0; i < 72; i++) {
    const long = i % 6 === 0;
    ring.appendChild(svgEl("line", { x1: 100, y1: 2, x2: 100, y2: long ? 8 : 5, transform: `rotate(${i * 5} 100 100)`, class: long ? "scan-tick is-long" : "scan-tick" }));
  }
  ring.appendChild(svgEl("path", { d: "M 100 9 A 91 91 0 0 1 164.3 35.7", class: "scan-arc" }));
  ring.appendChild(svgEl("path", { d: "M 100 191 A 91 91 0 0 1 35.7 164.3", class: "scan-arc" }));
  const sweep = svgEl("svg", { viewBox: "0 0 200 200", class: "scan-layer scan-sweep" });
  [[0, 0.55], [4, 0.32], [8, 0.18], [12, 0.08]].forEach(([deg, op]) => {
    sweep.appendChild(svgEl("line", { x1: 100, y1: 100, x2: 100, y2: 3, transform: `rotate(${-deg} 100 100)`, class: "scan-beam", "stroke-opacity": op }));
  });
  const cross = svgEl("svg", { viewBox: "0 0 200 200", class: "scan-layer scan-cross" });
  [["M 100 84 L 100 92"], ["M 100 108 L 100 116"], ["M 84 100 L 92 100"], ["M 108 100 L 116 100"]].forEach(([d]) => cross.appendChild(svgEl("path", { d, class: "scan-cross-line" })));
  scan.append(ring, sweep, cross);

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
  tele.append(tLine, gLine, counts, scale);
  root.append(scan, tele);
  container.appendChild(root);

  const last = { t: "", g: "", bar: -1, barText: "", x: NaN, y: NaN, size: NaN, card: null };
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
    setScan(x, y, size) {
      const rx = Math.round(x - size / 2);
      const ry = Math.round(y - size / 2);
      const s = Math.round(size);
      if (rx !== last.x || ry !== last.y) { scan.style.transform = `translate(${rx}px, ${ry}px)`; last.x = rx; last.y = ry; }
      if (s !== last.size) { scan.style.width = scan.style.height = `${s}px`; last.size = s; }
    },
    setCardOpen(open) { if (open !== last.card) { root.classList.toggle("is-card", open); last.card = open; } },
    // the centre cross fades out in 2D (the best view there centres the planets, not the star: a cross
    // off the star read as a stray mark)
    setScanAlpha(a) { const v = Math.round(a * 100) / 100; if (v !== last.alpha) { scan.style.opacity = v >= 1 ? "" : String(0.45 * v); last.alpha = v; } }, // "": the stylesheet's
    dispose() { root.remove(); },
  };
}

/* The view ---------------------------------------------------------------------------------- */
export function create(container, state) {
  ensureStyles();
  const { data } = state;
  const { t, tn } = state.i18n;
  const stage = createStage(container, {
    quality: state.options.quality, debug: state.options.debug, grain: state.options.grain,
    reducedMotion: state.reducedMotion, maxDistance: 240, exposure: 1.0, bloomStrength: 0.68,
  });
  const BLOOM = 0.68;
  stage.bloom.threshold = 0.72;
  stage.controls.autoRotateSpeed = 0.12;
  stage.resize();
  const startSize = stage.size();
  const EL = THREE.MathUtils.degToRad(startSize.width < startSize.height ? 56 : 30);
  const CAM_DIR = TOWARD.clone().multiplyScalar(Math.cos(EL)).addScaledVector(UP, Math.sin(EL)).normalize();
  // the mode: "3d" (the angled view, free orbit; the default) or "2d" (straight from above, pan and zoom);
  // mb blends them for the switch: 0 flat … 1 angled (eased with the camera)
  const FOV3 = stage.camera.fov;
  const MAX_DIST = stage.controls.maxDistance; // 3D; 2D allows the same frame through its long lens
  let mode = state.webMode === "2d" ? "2d" : "3d";
  let mb = mode === "3d" ? 1 : 0;
  if (mode === "2d") { stage.camera.fov = FOV_FLAT; stage.camera.updateProjectionMatrix(); }

  /* Space ---------------------------------------------------------------------------------- */
  const sky = createDeepSky(stage);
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
  [sky, stars].forEach((x) => stage.scene.add(x.object));
  const starShells = stars.object.children.map((p) => ({ u: p.material.uniforms.uAlpha, base: p.material.uniforms.uAlpha.value }));
  const haze = stageHaze(stage);
  haze.value.set(1e6, 2e6, 0); // no depth haze: far bodies stay as clear as near ones
  stage.camera.layers.enable(LIGHT_LAYER); // memories, wakes and the fabric (one render: no depth-of-field pass splits the layers)

  /* Data ------------------------------------------------------------------------------------- */
  // The candidates (CANDIDATES): every entity of a small store; in a larger one the user, the focus
  // entity, the picks, the selection and the heaviest as of now. Only they are laid out and get a
  // worldline, a wake, a nebula and a planet, so the cost of the view does not grow with the store.
  const candidates = (() => {
    if (data.entities.length <= CANDIDATES + 1) { return data.entities; }
    const finalAt = new Map();
    for (const m of data.memories) {
      const st = strength(m, data.now);
      if (!st) { continue; }
      for (const id of data.anchors(m)) { finalAt.set(id, (finalAt.get(id) || 0) + st.value); }
    }
    const keep = new Set(["user"]);
    for (const id of forcedIds()) { keep.add(id); }
    const rest = data.entities.filter((e) => !keep.has(e.id))
      .sort((a, b) => (finalAt.get(b.id) || 0) - (finalAt.get(a.id) || 0) || (a.id < b.id ? -1 : 1));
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

  const layout = solveLayout(data, E, M, userK, CAM_DIR, cap);
  const { frames, extent, slab, mass: finalMass } = layout;
  const finalFrame = frames[frames.length - 1];

  /* Scene ------------------------------------------------------------------------------------ */
  const fabric = createFabric(stage, { radius: extent * 1.5, y: -(slab + 3.2), grid: 2.0 });
  // Bodies over lines (createBodyMask): a wake, dust, an arc or a bond passes behind every body it
  // crosses, and a body's own start at its outline; the user's star always reads whole.
  const mask = createBodyMask(stage, (visit) => {
    for (const ent of E) { if (ent.planet && ent.planet.object.visible) { visit(ent.planet.object.position, ent.planet.radius); } }
  });
  const wakes = createWakes(stage, cap, (k) => (k === userK ? 360 : 190), mask);
  const dust = createDust(stage, mask);
  const arcs = createArcField(stage, ARC_SLOTS, { mask });
  const bonds = createFilamentField(stage, BOND_SLOTS, { mask });
  const nebula = createSpriteField(stage, cap, { texture: nebulaTexture() });
  [fabric, wakes, dust, arcs, bonds, nebula].forEach((f) => stage.scene.add(onLightLayer(f.object)));
  const labels = createLabelLayer(container);
  const hover = createHud(container);
  const chosen = createHud(container, { variant: "selection" });
  const tele = createTelemetry(container);

  // planets: one per candidate with a memory, made up front (an entity admitted later gets its own
  // when first drawn, in placeAll)
  const planetList = new Array(cap).fill(null);
  function makePlanet(ent) {
    ent.planet = createPlanet(stage, { color: PALETTE.type[ent.e.type] || PALETTE.type.other, star: ent.id === "user", seed: ent.id });
    ent.planet.object.children.forEach((c) => { if (c !== ent.planet.body) { onLightLayer(c); } });
    ent.planet.object.visible = false;
    stage.scene.add(ent.planet.object);
    planetList[ent.k] = ent.planet;
    return ent.planet;
  }
  for (const ent of E) {
    if (!Number.isFinite(ent.first)) { continue; }
    ent.path = buildPath(ent, frames, ent.k, data.now);
    makePlanet(ent);
  }
  // The 2D layout's worldlines (ent.flat), made when 2D is first needed: at once when the view
  // opens in 2D or switches to it, else a few ms at a time in idle moments while the 3D view is shown
  // and no intro or fly-to is under way (so the work never holds up a frame of the intro). Nothing is
  // drawn from them until the view leaves 3D (mb < 1).
  let flatMade = false;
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
      Object.assign(mm, bondModel(mm.anchors));
      ent.first = Math.min(ent.first, m.created_at_ms);
    }
    if (!Number.isFinite(ent.first)) { return true; }
    layout.addNode(ent.k);
    ent.path = buildPath(ent, frames, ent.k, data.now);
    if (flatMade) { ent.flat = buildPath(ent, frames, ent.k, data.now, "P2"); }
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
  const trans = new THREE.Vector3();
  const scratch = new THREE.Vector3();
  const scratch2 = new THREE.Vector3();
  const scratchF = new THREE.Vector3();
  const camUp = new THREE.Vector3();

  function translationAt(at, out) { return out.copy(PAST).multiplyScalar(-((data.now - at) / MONTH) * TRAIL); }

  // A worldline point at `at` into `out`: in 3D the 3D layout's, in 2D the 2D layout's, and during the
  // switch between them as far along as the camera (mb).
  function pathPoint(ent, at, out) {
    ent.path.curve.getPoint(pathU(ent.path, at), out);
    if (mb < 1 && ent.flat) { out.lerp(ent.flat.curve.getPoint(pathU(ent.flat, at), scratchF), 1 - mb); }
    return out;
  }
  // Where an entity is at `at`: its worldline point, pulled back into the present slice.
  function placeEntity(ent, at) {
    if (!ent.path || at < ent.first) { return false; }
    ent.pos.copy(pathPoint(ent, at, scratch)).add(translationAt(at, trans));
    return true;
  }
  // Where an entity is in the 2D layout at the shown moment (the 2D best view frames these).
  const flatP = new THREE.Vector3();
  function flatPos(ent) {
    if (!ent.flat) { return ent.pos; }
    return ent.flat.curve.getPoint(pathU(ent.flat, shownAt), flatP).add(translationAt(shownAt, trans));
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

  const spawnVel = new THREE.Vector3();
  const spawnPos = new THREE.Vector3();
  // Release dust along a memory's light (it dissolves, or sheds as it becomes past).
  function dissolve(mm, n, gain) {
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
      if (ent.count === 0) { ent.drawn = false; continue; }
      if (forced.has(ent.k)) { ent.drawn = true; room -= 1; continue; }
      drawSeq.push(ent);
    }
    drawSeq.sort((a, b) => b.mass - a.mass || a.k - b.k);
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
      let lit = false;
      for (const k of mm.anchors) { if (focusK.has(k)) { lit = true; break; } }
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
      arcShare[k] = arcShare[k] > ARC_CROWD ? ARC_CROWD / arcShare[k] : 1;
      bondShare[k] = bondShare[k] > BOND_CROWD ? BOND_CROWD / bondShare[k] : 1;
    }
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
        mm.st = null;
        mm.birth = BIRTH_NONE;
        continue;
      }
      const st = strength(mm.m, at);
      mm.st = st;
      if (!prev && animate && forward) { mm.birth = time; }
      if (prev && was && animate && forward && st.status === "past" && prev.status !== "past" && dissolving < 120) { dissolve(mm, 5, 0.8); dissolving += 1; }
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
      } else if (arcCount < arcMem.length) {
        mm.arcSlot = arcCount;
        arcMem[arcCount++] = mm;
        mm.base = arcLook(mm.st);
        const ent = E[mm.anchors[0]];
        mm.orbit = arcOrbit(mm.m.id, ent.id, ent.radius, mm.base);
        lightColor(ent.color, mm.st, mm.color0);
      }
    }
    measureCrowd();
    // The strongest bonds carve troughs in the fabric (the star's own bonds count half).
    troughs.length = 0;
    for (let a = 0; a < n; a++) {
      for (let b = a + 1; b < n; b++) {
        const w = pairW[a * cap + b] * (a === userK || b === userK ? 0.5 : 1);
        if (w > 0.6) { troughs.push(a * cap + b, w); }
      }
    }
    lookAt = at;
  }

  function topTroughs() { // pairs sorted by weight, at most MAX_TROUGHS (in place, small)
    const list = [];
    for (let i = 0; i < troughs.length; i += 2) { list.push([troughs[i], troughs[i + 1]]); }
    list.sort((x, y) => y[1] - x[1]);
    return list.slice(0, 10);
  }
  let troughList = [];

  function selectedId() { return state.selection && state.selection.kind === "memory" ? state.selection.id : null; }

  const arcOpt = { center: null, orbit: null, look: null, color: null, highlight: 0, id: null, birth: BIRTH_NONE };
  // The focus: the hovered planet, the selected planet and the
  // picked planets. With a focus, their memories light and everything else dims (as hover
  // does); a picked planet's arcs and its ends of filaments take its pick colour. No focus: the calm default.
  const focusK = new Set();
  function computeFocus() {
    focusK.clear();
    if (hoverEnt >= 0) { focusK.add(hoverEnt); }
    const sel = state.selection;
    if (sel && sel.kind === "entity" && entIndex.has(sel.id)) { focusK.add(entIndex.get(sel.id)); }
    for (const p of state.picks) { if (entIndex.has(p.id)) { focusK.add(entIndex.get(p.id)); } }
    for (const ent of E) {
      const c = state.pickColor(ent.id);
      if (c !== ent.pickCss) { ent.pickCss = c; ent.pickCol = c ? new THREE.Color(c) : null; }
    }
  }
  function shownColor(k, base, out) {
    const pc = E[k].pickCol;
    return pc ? out.copy(base).lerp(pc, k === userK ? 0.8 : 0.78) : out.copy(base);
  }
  function drawLooks() {
    const sel = selectedId();
    computeFocus();
    const focusing = focusK.size > 0;
    for (let i = 0; i < arcCount; i++) {
      const mm = arcMem[i];
      const d = mm.draw;
      Object.assign(d, mm.base);
      d.width = mm.base.width * ARC_WIDEN;
      const mine = !focusing || focusK.has(mm.anchors[0]);
      d.brightness = mm.base.brightness * (!focusing ? 1 : mine ? 1.2 : 0.2) * arcShare[mm.anchors[0]];
      shownColor(mm.anchors[0], mm.color0, mm.color);
      arcOpt.center = E[mm.anchors[0]].pos; arcOpt.orbit = mm.orbit; arcOpt.look = d; arcOpt.color = mm.color;
      arcOpt.highlight = mm.m.id === sel ? 2 : 0; arcOpt.id = mm.m.id; arcOpt.birth = mm.birth;
      arcs.set(i, arcOpt);
    }
    arcs.setCount(arcCount);
    arcs.commit();
    for (let i = 0; i < bondCount; i++) {
      if (bondRole[i]) { continue; }
      const mm = bondMem[i];
      const d = mm.draw;
      Object.assign(d, mm.base);
      d.width = mm.base.width * BOND_WIDEN;
      let mine = false;
      for (const k of mm.anchors) { if (focusK.has(k)) { mine = true; break; } }
      const dim = !focusing ? 1 : mine ? 1 : 0.15;
      d.brightness = mm.base.brightness * dim * (mm.mode === "direct" ? DIRECT_GAIN : 1) * bondShareOf(mm);
      mm.highlight = mm.m.id === sel ? 2 : hoverEnt >= 0 && mm.anchors.includes(hoverEnt) ? 1 : 0;
      mm.main.forEach((k, j) => { shownColor(k, mm.colors0[j], mm.colors[j]); });
      if (mm.mode === "hub") {
        const s = mm.spokeDraw;
        s.width = d.width * 0.7;
        s.haze = d.haze;
        s.bow = 0.6;
        s.brightness = mm.base.brightness * SPOKE_GAIN * (focusK.has(userK) ? 2.2 : dim) * bondShare[userK];
        mm.spokeColors[0] = E[userK].pickCol || black;
      }
    }
    placeBonds();
    if (hoverHit && hoverHit.kind === "memory") { applyHoverHighlight(hoverHit, true); }
  }

  const bondOpt = { ends: null, colors: null, look: null, highlight: 0, id: null, junction: null, birth: BIRTH_NONE };
  // Junctions: one per anchor set, so memories of the same entities braid into one bundle
  // through one knot. In hub mode the knot sits among the others, pulled a little toward the
  // star, and the spoke (the bond's second slot) runs from the star to it.
  function placeBonds() {
    const U = E[userK].pos;
    for (let i = 0; i < bondCount; i++) {
      const mm = bondMem[i];
      const spoke = bondRole[i] === 1;
      if (!spoke && mm.junction) {
        scratch.set(0, 0, 0);
        for (const k of mm.others) { scratch.add(E[k].pos); }
        scratch.multiplyScalar(1 / mm.others.length);
        let spread = 0;
        for (const k of mm.others) { spread = Math.max(spread, E[k].pos.distanceTo(scratch)); }
        if (mm.mode === "hub") { scratch.lerp(U, 0.16); }
        mm.junction.copy(scratch).addScaledVector(mm.jitter, 0.1 + spread * 0.05);
      }
      bondOpt.ends = spoke ? mm.spokeEnds : mm.ends;
      bondOpt.colors = spoke ? mm.spokeColors : mm.colors;
      bondOpt.look = spoke ? mm.spokeDraw : mm.draw;
      bondOpt.highlight = mm.highlight || 0;
      bondOpt.id = mm.m.id;
      bondOpt.junction = spoke ? null : mm.junction;
      bondOpt.birth = mm.birth;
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
    return structure;
  }

  function placeArcs() {
    for (let i = 0; i < arcCount; i++) { arcs.setCenter(i, E[arcMem[i].anchors[0]].pos); }
    arcs.commit();
  }

  function placeNebula() {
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
  function placeWorld() {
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
      fabric.setWell(w, ent.pos.x, ent.pos.z, (0.25 + 1.25 * R * R) * k, 0.9 + 1.35 * R, poolColor); // heavy bodies dent spacetime, light ones barely
      w += 1;
    }
    fabric.setWellCount(w);
    let c = 0;
    for (const [key, weight] of troughList) {
      const a = E[Math.floor(key / cap)];
      const b = E[key % cap];
      if (!a.present || !b.present) { continue; }
      fabric.setTrough(c, a.pos, b.pos, Math.min(0.8, 0.15 + 0.22 * Math.sqrt(weight)) * Math.min(a.presence, b.presence), 1.2 + 0.3 * Math.sqrt(weight));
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

  function focusPriority(ent) {
    if (ent.k === userK) { return 1000; }
    if (ent.id === state.entityId) { return 900; }
    if (state.selection && state.selection.id === ent.id) { return 850; }
    if (ent.k === hoverEnt) { return 800; }
    if (ent.pickCol) { return 780; }
    return ent.mass;
  }

  const nameSeq = [];
  const timeLabel = { text: "", sub: "", position: new THREE.Vector3(), priority: 1100, kind: "time" };
  const timeAnchor = TOWARD.clone().multiplyScalar(extent * 0.5);
  const timeDir = TOWARD.clone(); // the side of the star facing the camera, on the disc (free orbit: it turns with the camera)
  function placeLabels() {
    camUp.setFromMatrixColumn(stage.camera.matrixWorld, 1);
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
      const show = ent.present && ent.presence > 0.35 && !ent.nameOff;
      if (!show) {
        if (ent.labelled) { labels.remove(ent.id); ent.labelled = false; }
        continue;
      }
      const L = ent.label;
      if (langDirty || labelsDirty || !ent.labelled) {
        const focus = ent.id === state.entityId;
        L.text = data.displayName(ent.id);
        L.kind = focus ? "focus" : "planet";
        L.sub = focus && ent.k !== userK ? `${t("type." + ent.e.type)} · ${tn("hover.memories", ent.count)}` : "";
        L.priority = focusPriority(ent);
        const slot = state.pickSlot(ent.id);
        L.mark = slot >= 0 ? { color: ent.pickCss, text: String(slot + 1) } : null;
      }
      L.strong = Boolean(state.selection && state.selection.kind === "entity" && state.selection.id === ent.id); // selected: a bolder name
      L.position.copy(ent.pos).addScaledVector(camUp, -(ent.planet.radius * 1.12 + 0.25));
      if (!L.around) { const planet = ent.planet; L.around = { position: ent.pos, get radius() { return planet.radius; } }; } // taken below: above, right, left
      if (ent.k === userK) { labels.keepOff(ent.id, ent.pos, ent.planet.radius); } // other names keep off the sun at any angle
      labels.set(ent.id, L);
      ent.labelled = true;
    }
    // The spacetime coordinate, written on the fabric in front of the star (3D; 2D has it in the telemetry
    // only: seen from above it would lie among the names)
    if (mb < 0.5) { if (labels.has("web:time")) { labels.remove("web:time"); } return; }
    if (langDirty || labelsDirty || !labels.has("web:time")) { timeLabel.text = momentCode(state.moment.at, state.granularity); }
    scratch2.copy(stage.camera.position).sub(stage.controls.target).setY(0);
    if (scratch2.lengthSq() > 1e-4) { timeDir.copy(scratch2).normalize(); } // looking straight down or up: keep the last side
    timeAnchor.copy(timeDir).multiplyScalar(extent * 0.5);
    timeLabel.position.set(timeAnchor.x, fabric.y - fabric.depthAt(timeAnchor.x, timeAnchor.z), timeAnchor.z);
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
      chosen.show({ position: ent.pos, radius: ent.radius, meta: hudMetaEntity(ent), title: data.displayName(ent.id), sub: hudSubEntity(ent), avoid: bodiesBut(ent) });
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
    if (mm.shared) {
      const i = mm.slots[0];
      return i >= 0 && i < bondCount ? bonds.midpointOf(i, out) : out.copy(E[mm.anchors[0]].pos);
    }
    const i = mm.arcSlot;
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
  function hudMetaEntity(ent) { return `${t(ent.k === userK ? "web.star" : "web.planet")} · ${t("type." + ent.e.type)}`; }
  function hudSubEntity(ent) {
    let shared = 0;
    for (let i = 0; i < bondCount; i++) { if (!bondRole[i] && bondMem[i].anchors.includes(ent.k)) { shared += 1; } }
    return `${tn("hover.memories", ent.count)} · ${tn("web.shared", shared)}`;
  }
  function hudMetaMemory(mm) {
    const st = mm.st;
    const kind = t(mm.shared ? "card.shared_memory" : "card.memory");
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
    const { width, height } = stage.size();
    stage.project(stage.controls.target, projected);
    tele.setScan(projected.x, projected.y, Math.min(width, height) * (width < height ? 0.86 : 0.66));
    tele.setScanAlpha(Math.max(0, mb * 2 - 1));
    tele.setCardOpen(Boolean(state.selection));
  }
  const projected = {};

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
    for (const ent of E) {
      if (!ent.present) { continue; }
      const dim = focusK.size && !focusK.has(ent.k) ? 0.55 : 0;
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
    orbitFrame(dt);
    skyFrame();
    fadeFabric();
    const target = state.moment.at;
    if (shownAt !== target) {
      if (stage.reducedMotion || state.playing || Math.abs(target - shownAt) < 3600000) {
        shownAt = target;
      } else {
        shownAt += (target - shownAt) * (1 - Math.exp(-dt * GLIDE_RATE));
      }
      moved = true;
    }
    const key = state.moment.from + state.granularity;
    if (key !== momentKey) {
      momentKey = key;
      labelsDirty = true;
      const now = stage.uniforms.uTime.value;
      if (!stage.reducedMotion && now - lastPulse > PULSE_GAP) { fabric.pulse(now, state.playing ? 0.5 : 1); lastPulse = now; }
    }
    lookClock += dt;
    let fading = false;
    for (const ent of E) { if (ent.path && ent.presence !== (ent.drawn && shownAt >= ent.first ? 1 : 0)) { fading = true; break; } }
    if (moved || fading || lookDirty) {
      if (lookDirty || (shownAt !== lookAt && (lookClock >= LOOK_EVERY || shownAt === target))) {
        measure(shownAt);
        troughList = topTroughs();
        lookClock = 0;
        lookDirty = true;
        labelsDirty = true;
      }
      const structure = placeAll(dt);
      if (structure) { labelsDirty = true; }
      if (lookDirty) { drawLooks(); placeNebula(); lookDirty = false; selDirty = true; updateTelemetry(); } else { placeArcs(); placeBonds(); placeNebula(); }
      placeWorld();
      if (state.selection && state.selection.kind === "memory") {
        const mm = memById.get(state.selection.id);
        if (mm && mm.st) { pointOfMemory(mm, selPoint); }
      }
      moved = false;
    }
    if (selDirty) { selDirty = false; showSelection(); }
    for (const ent of E) {
      if (!ent.present) { nebula.setAlpha(ent.k, 0); continue; }
      nebula.setAlpha(ent.k, 0.3 * ent.presence * nebulaMix(ent.radius * 3.4 * stage.pxPerUnit(ent.pos)));
    }
    // a slow cinematic breath while the camera idles (the stage's idle orbit is on)
    if (stage.controls.autoRotate) {
      scratch.copy(stage.camera.position).sub(stage.controls.target).multiplyScalar(1 + Math.sin(elapsed * 0.13) * 0.0024 * dt);
      stage.camera.position.copy(stage.controls.target).add(scratch);
    }
    updateFocus(dt);
    if (langDirty) { updateTelemetry(); }
    placeLabels();
    langDirty = false;
    labelsDirty = false;
    labels.update(stage);
    applyOffset(dt);
    updateScale();
    // Bloom eases off as the camera closes in on the star: the centre never whites out.
    stage.bloom.strength = BLOOM * (0.42 + 0.58 * THREE.MathUtils.smoothstep(stage.camera.position.distanceTo(E[userK].pos), 8, 42));
    hover.update(stage);
    chosen.update(stage);
  });

  /* Hover, click, keys ------------------------------------------------------------------------- */
  function pick(x, y) {
    const p = pickPlanet(stage, planetList, x, y);
    if (p >= 0) { return { kind: "entity", id: E[p].id, k: p }; }
    const a = arcs.pick(x, y, 6);
    if (a >= 0) { return { kind: "memory", id: arcMem[a].m.id, arc: a, u: arcs.pickedU }; }
    const b = bonds.pick(x, y, 7);
    if (b >= 0) { return { kind: "memory", id: bondMem[b].m.id, bond: b, point: bonds.pickedPoint.clone() }; }
    return null;
  }

  function applyHoverHighlight(hit, on) {
    const sel = selectedId();
    if (hit.arc !== undefined && hit.arc < arcCount) { arcs.setHighlight(hit.arc, hit.id === sel ? 2 : on ? 1 : 0); }
    if (hit.bond !== undefined && hit.bond < bondCount) {
      const mm = bondMem[hit.bond];
      for (const i of mm.slots) { if (i >= 0) { bonds.setHighlight(i, hit.id === sel ? 2 : on ? 1 : (mm.highlight || 0)); } }
      bonds.commit();
    }
  }

  const hoverPoint = new THREE.Vector3();
  function setHover(hit) {
    const prev = hoverHit;
    hoverHit = hit;
    if (prev && prev.kind === "memory") { applyHoverHighlight(prev, false); }
    const nextEnt = hit && hit.kind === "entity" ? hit.k : -1;
    if (nextEnt !== hoverEnt) {
      hoverEnt = nextEnt;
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
      hover.show({ position: ent.pos, radius: ent.planet.radius, meta: hudMetaEntity(ent), title: data.displayName(ent.id), sub: hudSubEntity(ent), avoid: bodiesBut(ent) });
      hover.track(ent.pos);
      return;
    }
    const mm = memById.get(hit.id);
    applyHoverHighlight(hit, true);
    if (hit.arc !== undefined) { arcs.pointOn(hit.arc, hit.u, hoverPoint); } else { hoverPoint.copy(hit.point); }
    hover.show({ position: hoverPoint, radius: 0, meta: hudMetaMemory(mm), title: mm.m.statement, sub: anchorNames(mm), avoid: mm.anchors.map((k) => ({ position: E[k].pos, radius: E[k].radius * 1.4 })) });
  }

  function sameHit(a, b) { return (!a && !b) || (a && b && a.id === b.id && a.arc === b.arc && a.bond === b.bond); }

  function openTrace(id) { state.setEntity(id); state.setView("universe"); }

  const offPointer = stage.onPointer({
    hover(x, y) {
      const hit = pick(x, y);
      if (sameHit(hit, hoverHit)) { return; }
      setHover(hit);
    },
    leave() { setHover(null); },
    click(x, y) {
      const hit = pick(x, y);
      // picks: a planet joins the picks (its colour, its number) and its card opens; again: it leaves
      if (hit && hit.kind === "entity") { if (state.clickPlanet(hit.id)) { state.setEntity(hit.id); } return; }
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
    if (ev.target !== container || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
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
  const orbit = { pending: new THREE.Vector2(), sign: 1, pointers: new Map(), glide: null };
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
  function onOrbitWheel() { if (!(orbit.glide && orbit.glide.lock)) { orbit.glide = null; } }
  stage.canvas.addEventListener("pointerdown", onOrbitDown);
  stage.canvas.addEventListener("pointermove", onOrbitMove);
  stage.canvas.addEventListener("pointerup", onOrbitUp);
  stage.canvas.addEventListener("pointercancel", onOrbitUp);
  stage.canvas.addEventListener("wheel", onOrbitWheel, { passive: true });

  /* The two modes and the best view ---------------------------------------------------------------- */
  const lensK = () => tanHalf(FOV3) / tanHalf(stage.camera.fov); // distances in the 3D lens → the current lens
  const quatOf = (dir, up) => new THREE.Quaternion().setFromRotationMatrix(oM.lookAt(dir, ORIGIN, up));
  const Q3 = quatOf(CAM_DIR, UP);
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
    const take = (p, reach) => {
      const x = p.dot(fitR); const y = p.dot(fitU);
      x0 = Math.min(x0, x - reach); x1 = Math.max(x1, x + reach);
      y0 = Math.min(y0, y - reach - 1.6); y1 = Math.max(y1, y + reach); // the name sits below the body
    };
    // where the planets are in 2D (during the switch from 3D they are not there yet)
    for (const ent of E) { if (ent.planet && ent.present) { take(flatPos(ent), (2.1 * ent.radius + 1.2) * 0.8); } }
    if (x0 === Infinity) { // nothing yet at this moment: the web as it is now
      const P = finalFrame.P2 || finalFrame.P;
      for (const ent of E) {
        if (!ent.path || !finalFrame.present[ent.k]) { continue; }
        fitP.set(P[ent.k * 3], P[ent.k * 3 + 1], P[ent.k * 3 + 2]);
        take(fitP, ringReach(finalMass[ent.k]) * 0.8);
      }
    }
    const phone = aspect < 0.9;
    const half = Math.max((y1 - y0) / 2 / (phone ? 0.66 : 0.82), (x1 - x0) / 2 / ((phone ? 0.94 : 0.88) * aspect));
    const target = new THREE.Vector3().addScaledVector(fitR, (x0 + x1) / 2).addScaledVector(fitU, (y0 + y1) / 2);
    if (phone) { target.addScaledVector(fitU, -half * 0.06); } // phones: a little above the middle (the telemetry and the controls below)
    target.y = 0;
    return { target, d: half / tanHalf(FOV_FLAT) };
  }
  function bestPose(m) {
    if (m === "2d") { const f = fitFlat(); return { q: Q2, d: f.d, fov: FOV_FLAT, target: f.target }; }
    return { q: Q3, d: fitDistance(), fov: FOV3, target: ORIGIN };
  }
  // a glide to a pose: the orientation (a quaternion slerp, so no pole is crossed badly), the target,
  // the lens and the distance (a dolly zoom) and, between the modes, the wakes; a switch (lock) is
  // never cut short by a drag or the wheel
  function glideTo(pose, ms, lock = false) {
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
  function bestView(ms = 1100) { glideTo(bestPose(mode), ms); }
  // the live switch: the camera tilts up over the web (or back down to the angled view) while the lens
  // narrows (or widens), the planets slide to their 2D (or 3D) places, the wakes shorten (or lengthen)
  function setMode(m) {
    if (m === mode || (m !== "2d" && m !== "3d")) { return; }
    if (m === "2d") { makeFlat(); }
    mode = m;
    labelControls();
    stage.setIdleDrift(mode === "3d"); // 2D holds still
    orbit.pointers.clear();
    glideTo(bestPose(mode), MODE_MS, true);
  }
  // the intro (and the arrival from the Universe) flies in to the mode's best view: along the angled view with
  // the world's up, or (2D) down onto the web from above
  function introTo(ms, far) {
    orbit.glide = null;
    orbit.pending.set(0, 0);
    const pose = bestPose(mode);
    stage.camera.up.copy(mode === "3d" ? UP : TOP_UP);
    stage.intro(pose.target.clone(), pose.d, ms, mode === "3d" ? CAM_DIR : UP, far);
  }
  function onOrbitKey(ev) {
    if (state.view !== "web" || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    const tag = (ev.target && ev.target.tagName) || "";
    if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) { return; }
    if (ev.key === "Home" || (ev.key === "Escape" && !state.selection)) { ev.preventDefault(); bestView(); cue("sweep", { best: true }); }
    else if (ev.key === "v" || ev.key === "V") { ev.preventDefault(); state.setWebMode(mode === "3d" ? "2d" : "3d"); }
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
  ctrl.append(modeBtn, bestBtn);
  container.appendChild(ctrl);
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
    const v = THREE.MathUtils.smoothstep(elev, 0.03, 0.22) * (0.35 + 0.65 * mb);
    if (Math.abs(v - fabricFade) > 0.004 || (v !== fabricFade && (v === 0 || v === 1))) { fabricFade = v; fabric.setOpacity(v); }
  }

  /* Camera ---------------------------------------------------------------------------------------- */
  // While the card is open, the picture centres in the space the card leaves free (a view
  // offset of the projection, eased): right of the desktop card, above the phone sheet.
  const panel = document.getElementById("card-panel");
  const offset = { x: 0, y: 0, tx: 0, ty: 0, w: 0, h: 0, dirty: true };
  function measureOffset() {
    offset.dirty = false;
    offset.tx = 0;
    offset.ty = 0;
    if (!panel || panel.hidden || !state.selection) { return; }
    const box = container.getBoundingClientRect();
    const card = panel.getBoundingClientRect();
    if (card.left > box.left + box.width * 0.45) { offset.tx = Math.max(0, box.right - card.left) / 2; }
    else if (card.top > box.top + box.height * 0.3) { offset.ty = Math.max(0, box.bottom - card.top) / 2; }
  }
  function applyOffset(dt) {
    if (offset.dirty) { measureOffset(); }
    const { width, height } = stage.size();
    const k = stage.reducedMotion ? 1 : 1 - Math.exp(-dt * 6);
    const nx = Math.abs(offset.tx - offset.x) < 0.5 ? offset.tx : offset.x + (offset.tx - offset.x) * k;
    const ny = Math.abs(offset.ty - offset.y) < 0.5 ? offset.ty : offset.y + (offset.ty - offset.y) * k;
    if (nx === offset.x && ny === offset.y && width === offset.w && height === offset.h) { return; }
    offset.x = nx; offset.y = ny; offset.w = width; offset.h = height;
    if (nx || ny) { stage.camera.setViewOffset(width, height, Math.round(nx), Math.round(ny), width, height); }
    else { stage.camera.clearViewOffset(); }
  }

  // The camera distance that frames the whole web (as of now) along CAM_DIR in the 3D lens, labels included.
  const fitCam = new THREE.PerspectiveCamera();
  const fitP = new THREE.Vector3();
  function fitDistance() {
    const { width, height } = stage.size();
    fitCam.fov = FOV3;
    fitCam.aspect = width / Math.max(1, height);
    fitCam.near = 0.1;
    fitCam.far = 3000;
    fitCam.updateProjectionMatrix();
    const tanHalf = Math.tan(THREE.MathUtils.degToRad(fitCam.fov) / 2);
    let lo = 10;
    let hi = 240;
    for (let it = 0; it < 22; it++) {
      const d = (lo + hi) / 2;
      fitCam.position.copy(CAM_DIR).multiplyScalar(d);
      fitCam.lookAt(0, 0, 0);
      fitCam.updateMatrixWorld();
      let ok = true;
      for (const ent of E) {
        if (!ent.path || !finalFrame.present[ent.k]) { continue; }
        fitP.set(finalFrame.P[ent.k * 3], finalFrame.P[ent.k * 3 + 1], finalFrame.P[ent.k * 3 + 2]);
        const depth = -fitP.clone().applyMatrix4(fitCam.matrixWorldInverse).z;
        fitP.project(fitCam);
        const r = (ringReach(finalMass[ent.k]) * 0.8) / (Math.max(depth, 1) * tanHalf);
        if (Math.abs(fitP.x) + r / fitCam.aspect > 0.92 || fitP.y + r > 0.84 || fitP.y - r < -0.84) { ok = false; break; }
      }
      if (ok) { hi = d; } else { lo = d; }
    }
    return hi;
  }

  const offs = [
    state.on("time", () => { moved = true; }),
    state.on("moment", () => { moved = true; labelsDirty = true; }),
    state.on("select", (sel) => {
      admitForced();
      lookDirty = true; selDirty = true; labelsDirty = true; offset.dirty = true;
      if (hoverHit && sel && hoverHit.id === sel.id) { hover.hide(); }
      // Phones: the card is a sheet over the bottom; fly so the chosen planet sits in the open top.
      const { width, height } = stage.size();
      if (sel && sel.kind === "entity" && width < height) {
        const ent = E[entIndex.get(sel.id)];
        if (ent && ent.present) { stage.flyTo(ent.pos.clone(), Math.min(stage.camera.position.distanceTo(stage.controls.target), bestPose(mode).d * 0.62), 900); }
      }
    }),
    state.on("entity", () => { labelsDirty = true; if (big) { admitForced(); lookDirty = true; } }),
    state.on("wmode", (m) => setMode(m)),
    state.on("picks", () => { admitForced(); lookDirty = true; labelsDirty = true; selDirty = true; }),
    state.on("lang", () => { langDirty = true; selDirty = true; labelControls(); if (hoverHit) { const h = hoverHit; hoverHit = null; setHover(h); } }),
    state.on("motion", (v) => { stage.setReducedMotion(v); M.forEach((mm) => { mm.birth = BIRTH_NONE; }); lookDirty = true; }),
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
  for (const ent of E) { if (ent.planet && ent.present) { ent.presence = 1; ent.planet.setRadius(ent.radius); } }
  drawLooks();
  placeNebula();
  placeWorld();
  updateTelemetry();
  lookDirty = false;

  if (state.options.intro === false) { // straight to the mode's best view
    const pose = bestPose(mode);
    stage.controls.target.copy(pose.target);
    stage.camera.position.copy(pose.target).addScaledVector(mode === "3d" ? CAM_DIR : UP, pose.d);
    stage.camera.up.copy(mode === "3d" ? UP : TOP_UP);
  } else {
    introTo(3200);
  }
  stage.setIdleDrift(mode === "3d"); // 2D holds still
  stage.onFirstFrame(() => { state.markReady("web"); flatMay = true; makeFlatSoon(); });
  if (state.options.debug) { // inspection only (#debug=1): the screenshot tool freezes a materialization still with it
    exposeSunDebug(); // the sun clock, for stills and the sun clip
    // the free orbit's pose: {dEl, dAz} (radians, from the angled view; elevation may pass ±90°), {dist} × the
    // framing distance; returns the pose and the camera's up (y < 0: upside down past a pole)
    window.__qmu_web_camera = (opts) => {
      const EL0 = Math.asin(CAM_DIR.y);
      if (opts) {
        orbit.glide = null;
        orbit.pending.set(0, 0);
        const el = EL0 + (opts.dEl || 0);
        const az = AZ + (opts.dAz || 0);
        const h = new THREE.Vector3(Math.sin(az), 0, Math.cos(az));
        const d = fitDistance() * lensK() * (opts.dist || 1);
        controls.target.set(0, 0, 0);
        stage.camera.position.copy(h).multiplyScalar(Math.cos(el) * d).addScaledVector(UP, Math.sin(el) * d);
        stage.camera.up.copy(h).multiplyScalar(-Math.sin(el)).addScaledVector(UP, Math.cos(el));
        controls.update();
      }
      orbitFrom();
      return { el: THREE.MathUtils.radToDeg(Math.asin(oOff.y / oOff.length())), az: THREE.MathUtils.radToDeg(Math.atan2(oOff.x, oOff.z)), upY: oUp.y, fabric: fabricFade, h: stage.canvas.clientHeight };
    };
    window.__quotemem_web = {
      E, M, stage, fabric, redraw() { lookDirty = true; }, get mode() { return mode; }, get mb() { return mb; },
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
      const out = { mode, present, names: rects.length, overlaps, cut, fov: Math.round(stage.camera.fov * 10) / 10 };
      console.log("bench names " + JSON.stringify(out));
      return out;
    };
    // where a planet is on screen (page coordinates), for the screenshot tool to point at
    window.__qmu_probe = (kind, text) => {
      if (kind !== "entity") { return null; }
      const k = entIndex.get(data.findEntity(text));
      if (k === undefined || !E[k].present) { return null; }
      const out = {};
      stage.project(E[k].pos, out);
      const r = stage.canvas.getBoundingClientRect();
      return { x: out.x + r.left, y: out.y + r.top };
    };
  } // inspection only (#debug=1)

  return {
    stage,
    show(opts = {}) {
      // Arriving from the Universe view: a short fly-in to the whole web.
      if (opts.arrive) { introTo(1900, 2.2); }
      stage.start();
      makeFlatSoon();
    },
    hide() { stage.stop(); setHover(null); flatStop(); },
    resize() { stage.resize(); offset.dirty = true; offset.w = 0; },
    dispose() {
      flatStop();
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
      stage.dispose();
    },
  };
}
