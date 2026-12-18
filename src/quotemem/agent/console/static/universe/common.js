/* QuoteMem memory universe: the shared scene kit both views build on.

   Vocabulary:
   - planet    an entity, the ONLY solid body: a planet (the user is a star) with a fresnel
               atmosphere, slow surface noise and a faint emissive core, sized by how much is
               remembered about it (planetRadius). createPlanet.
   - arc       a memory about one entity: a band of light on an inclined orbit around its
               planet, a segment of its ring system, like an aurora band. createArcField.
   - filament  a memory shared by two or more entities: a luminous filament of stardust between
               their planets; three or more branch through a soft junction. createFilamentField.
   - trace     an entity's path through time: a comet-like trail with a bright head, a tapered
               tail, shed particles and light flowing forward along it. createTrace.
   - stream    the galactic light stream: GPU particles drifting along the time axis. createLightStream.
   - nebula    only a level of detail: from afar, dense arcs and filaments blur into a glow
               (ribbons conserve their light below 1.6 px; nebulaMix + createSpriteField).
   - space     deep teal-black space: parallax starfield with twinkle (createStarfield) and a
               faint galaxy band and nebula backdrop (createBackdrop).
   - hud       hover feedback: a thin reticle around the hovered body, a monospace label with a
               leader line; the hovered arc or filament carries a travelling light pulse. createHud.
   Memories are light, never balls.

   Rendering: scene → UnrealBloomPass (HDR) → OutputPass (ACES filmic tone mapping, sRGB) →
   LensPass (vignette, film grain, light chromatic aberration at the edges). Colours given to
   shaders are linear (THREE.Color converts sRGB hex). Values above 1 bloom.
   Quality tiers high / medium / low are chosen from the measured frame time (QUALITY).

   DOM: only createStage (its canvas), createLabelLayer and createHud. They position elements
   with element.style (CSSOM), which the page CSP allows; text goes in through textContent. */

import * as THREE from "./three.js";
import { OrbitControls } from "./three.js";
import { createHome, SUN_GLSL } from "./home.js"; // the user: a home planet in the Cosmos look
import { EffectComposer } from "./three.js";
import { RenderPass } from "./three.js";
import { UnrealBloomPass } from "./three.js";
import { OutputPass } from "./three.js";
import { ShaderPass } from "./three.js";
import { FullScreenQuad } from "./three.js";
import { COMIC, PIXEL, stageTime } from "./skin.js";
import { hueSpecs, hueCss, oklchLinear, USER_HUE } from "./hues.js";
import { ISLES } from "./skin.js";

/* The comic skin's drawing (comic.js) is fetched only when that skin is on: the cosmos skin
   loads nothing of it, and every use below sits behind COMIC. */
const {
  COMIC_U, comicFrame, comicPassFrame, installComicPass, ensureComicStyles, comicRibbon,
  createComicPlanet, createComicSun, createComicSky, STAR_VERT, STAR_FRAG, starColors, RIB_FRAG, ribVert, STRAND_FRAG,
  GLINT_FRAG, AXIS_FRAG, WAKE_FRAG, wakeVert, currentHazeFrag, currentDustVert, CURRENT_DUST_FRAG,
} = COMIC ? await import("./comic.js") : {};

/* The pixel skin's drawing (pixel.js) likewise, only when that skin is on; every use sits behind PIXEL. */
const {
  installPixelPass, ensurePixelStyles, pixelFrame, pixelArt, pixelHead, createPixelPlanet, createPixelSky, createPixelStars,
  PIXEL_TYPE, PIXEL_ARC_FRAG, PIXEL_FILAMENT_FRAG, PIXEL_STRAND_FRAG, pixelRibbon, PIXEL_HAZE_FRAG, pixelRibVert, PIXEL_U,
} = PIXEL ? await import("./pixel.js") : {};

/* The Cloud Isles skin's subject colours (isles-skin.js), only when that skin is on. */
const { ISLES_TYPE } = ISLES ? await import("./isles-skin.js") : {};
/* The Cloud Isles skin's Memory universe (isles-universe.js: the road walked together), likewise only
   when that skin is on; every use sits behind ISLES. */
const { setupRoadRenderer, renderRoad, roadSoftwareGL } = ISLES ? await import("./isles-universe.js") : {};

export { THREE };

export const DAY = 86400000;
export const PLAY_DAYS_PER_SECOND = 45; // how fast Play moves time

/* Palette ------------------------------------------------------------------ */

export const PALETTE = Object.freeze({
  space: "#04090b",       // deep space, the brand's teal-black
  spaceGlow: "#0c1d23",
  ink: "#1f4e5f",         // brand teal ink
  inkLight: "#7fb6c4",    // teal ink on dark
  paper: "#f4f1e8",       // brand paper: starlight, current light
  amber: "#e0a73a",       // the user's own words, selection and highlights only
  amberSoft: "#f0c879",
  past: "#7f8d94",        // past memories fade toward this
  hazy: "#a7b8bf",        // possibly outdated memories blur toward this
  type: PIXEL ? PIXEL_TYPE : Object.freeze({ // the pixel skin has its own colours (pixel.js PIXEL_TYPE), same mapping
    user: "#f7ecd0", person: "#7fb6c4", pet: "#9cc9a3", place: "#8fa2dc",
    organization: "#cf9bb0", project: "#6fc8c4", group: "#ab9fd6", activity: "#d3bd92",
    object: "#9fb0bb", event: "#dc9f8b", other: "#9fb0bb",
  }),
  ...(ISLES ? { type: ISLES_TYPE } : {}), // the Cloud Isles skin paints its own colours (isles-skin.js), same mapping
  // The colours of planets picked in sequence (up to four) and of all their
  // memories. Saturated, luminous on teal-black, and far in hue from amber (the user's words,
  // the selection), from time's pale blue-violet and from the identity hues (pastel); every
  // pick also carries its number (chips and labels), so colour is never the only cue.
  pick: Object.freeze(["#4cc6ff", "#45e0a2", "#f06ad6", "#c8ee5c"]),
});

/* The number of planets that can be picked at once. */
export const PICK_MAX = 4;

export function typeColor(type) {
  return new THREE.Color(PALETTE.type[type] || PALETTE.type.other);
}

/* The light of a memory: its planet's colour lifted toward starlight, then toward the
   status colour. Returns a new THREE.Color. */
export function memoryColor(baseColor, status) {
  const c = new THREE.Color(baseColor).lerp(new THREE.Color(PALETTE.paper), 0.22);
  if (status === "past") { c.lerp(new THREE.Color(PALETTE.past), 0.55); }
  if (status === "possibly_outdated") { c.lerp(new THREE.Color(PALETTE.hazy), 0.45); }
  return c;
}

/* The light of a memory as both views draw it: warm paper-white with a breath of its planet's
   colour, turning amber as the user said it again in their own words (amber is the user's
   words, nothing else); past fades toward grey, possibly outdated toward haze.
   memoryLight(typeColor: THREE.Color, st: strength(), out: THREE.Color) → out */
const LIGHT_PAPER = new THREE.Color(PALETTE.paper);
const LIGHT_AMBER = new THREE.Color(PALETTE.amber);
const LIGHT_PAST = new THREE.Color(PALETTE.past);
const LIGHT_HAZY = new THREE.Color(PALETTE.hazy);
export function memoryLight(typeCol, st, out) {
  out.copy(LIGHT_PAPER).lerp(typeCol, 0.12);
  const repeat = Math.min(1, Math.max(0, (st.quotes - 1) / 4));
  out.lerp(LIGHT_AMBER, 0.05 + 0.5 * Math.pow(repeat, 0.7));
  if (st.status === "past") { out.lerp(LIGHT_PAST, 0.55); } else if (st.status === "possibly_outdated") { out.lerp(LIGHT_HAZY, 0.4); }
  return out;
}

/* Strength ------------------------------------------------------------------
   strength(m, t) = W_status(t) × (0.20 + 0.45·f_quotes + 0.35·f_recency), in [0.05, 1]
     f_quotes  = min(1, ln(1 + n) / ln(1 + 6))   n = the user's quotes said by t (≥ 1)
     f_recency = 0.5 ^ (days since the last quote by t / 180)
     W_status  = current 1.0 · possibly_outdated 0.5 · past 0.25   (status as of t)
   A memory not yet made at t has no strength (null). */

export const STRENGTH = Object.freeze({
  base: 0.2, wQuotes: 0.45, wRecency: 0.35, quotesFull: 6, halfLifeDays: 180,
  status: Object.freeze({ current: 1, possibly_outdated: 0.5, past: 0.25 }),
});

export function statusAt(m, t) {
  if (t < m.created_at_ms) { return null; }
  let status = "current";
  for (const h of m.status_history) { if (h.from_ms <= t) { status = h.status; } }
  return status;
}

// The user's own words: a quote in the user role (or with no role) and no other speaker. An
// assistant's quote, or another person's line in a pasted conversation, is not counted.
export function ownQuote(q) { return (q.role == null || q.role === "user") && q.speaker == null; }

export function quotesAt(m, t) {
  let n = 0;
  let last = m.created_at_ms;
  for (const q of m.quotes) {
    if (q.said_at_ms !== null && q.said_at_ms <= t && ownQuote(q)) { n += 1; last = Math.max(last, q.said_at_ms); }
  }
  return { n: Math.max(1, n), last: Math.min(last, t) };
}

// Said in the user's own words: four or more of their own quotes, the threshold at which a memory's
// light (memoryLight) is more than 0.4 amber. Every view that marks the user's words (planks,
// coins, rows) uses this one rule.
export function ownFromQuotes(n) { return 0.05 + 0.5 * Math.pow(Math.min(1, Math.max(0, (n - 1) / 4)), 0.7) >= 0.4; }
export function ownAt(m, t) { return ownFromQuotes(quotesAt(m, t).n); }

export function strength(m, t) {
  const status = statusAt(m, t);
  if (status === null) { return null; }
  const q = quotesAt(m, t);
  return strengthFrom(status, q.n, q.last, t, {});
}

const F_QUOTES = []; // f_quotes by quote count, each worked out once
function fQuotesOf(n) {
  let f = F_QUOTES[n];
  if (f === undefined) {
    f = Math.min(1, Math.log1p(n) / Math.log1p(STRENGTH.quotesFull));
    if (Number.isInteger(n) && n >= 0 && n < 256) { F_QUOTES[n] = f; }
  }
  return f;
}

/* strength() from its parts: the status at t, the quote count n and the last quote time (as
   quotesAt gives them). Fills and returns out, so a caller that keeps the parts per memory (the
   Universe's time scrub) gets the same numbers without a new object per memory and step. */
export function strengthFrom(status, n, last, t, out) {
  const fQuotes = fQuotesOf(n);
  const fRecency = Math.pow(0.5, Math.max(0, t - last) / DAY / STRENGTH.halfLifeDays);
  const raw = STRENGTH.base + STRENGTH.wQuotes * fQuotes + STRENGTH.wRecency * fRecency;
  out.value = STRENGTH.status[status] * raw; out.status = status; out.quotes = n; out.lastConfirmedMs = last;
  out.fQuotes = fQuotes; out.fRecency = fRecency; out.raw = raw; out.weight = STRENGTH.status[status];
  return out;
}

/* Everything remembered at a time: each memory made by `at` with its strength, and each
   entity's mass (Σ strength of its memories; a shared memory counts fully for each).
   measureAt(data, at) → {strengths: Map(memoryId → strength()), mass: Map(entityId → number)} */
export function measureAt(data, at) {
  const strengths = new Map();
  const mass = new Map();
  for (const m of data.memories) {
    if (m.created_at_ms > at) { continue; }
    const st = strength(m, at);
    strengths.set(m.id, st);
    for (const id of data.anchors(m)) { mass.set(id, (mass.get(id) || 0) + st.value); }
  }
  return { strengths, mass };
}

/* How strength and status look. st is a strength() result; out (optional) is filled instead of a
   new object. */
export function arcLook(st, out = {}) {
  const s = st.value;
  const past = st.status === "past";
  const hazy = st.status === "possibly_outdated";
  out.width = (0.05 + 0.16 * s) * (past ? 0.55 : 1);          // band thickness, world units
  out.sweep = 0.45 + 1.55 * Math.sqrt(s);                      // arc length, radians
  out.brightness = (0.2 + 0.85 * s) * (past ? 0.45 : hazy ? 0.75 : 1);  // the strongest bloom softly
  out.haze = hazy ? 1 : past ? 0.3 : 0;                         // 0 crisp … 1 blurred
  out.drift = past ? 1.32 : hazy ? 1.12 : 1;                    // orbit radius factor: past drifts out
  return out;
}

export function filamentLook(st) {
  const s = st.value;
  const past = st.status === "past";
  const hazy = st.status === "possibly_outdated";
  return {
    width: (0.035 + 0.09 * s) * (past ? 0.6 : 1),
    brightness: (0.12 + 0.6 * s) * (past ? 0.45 : hazy ? 0.75 : 1),
    haze: hazy ? 1 : past ? 0.3 : 0,
    bow: past ? 1.6 : 1,                                     // past filaments bow outward
  };
}

/* mass = Σ strength of the memories about the entity at t. */
export function planetRadius(mass) {
  return Math.min(2.6, 0.35 + 0.17 * Math.sqrt(Math.max(0, mass)));
}

/* Deterministic layout helpers ---------------------------------------------- */

export function hash01(text, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return (h >>> 0) / 4294967296;
}

/* The plane of an entity's ring system: two unit axes, tilted 12-38° from the ecliptic
   (the x-z plane), turned by a hash of the entity id. */
export function ringPlane(entityId) {
  const tilt = THREE.MathUtils.degToRad(12 + 26 * hash01(entityId, 1));
  const turn = 2 * Math.PI * hash01(entityId, 2);
  const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(tilt, turn, 0, "YXZ"));
  return {
    axisX: new THREE.Vector3(1, 0, 0).applyQuaternion(q),
    axisY: new THREE.Vector3(0, 0, 1).applyQuaternion(q),
  };
}

/* One arc's orbit around a planet of radius R: one of seven lanes, a start angle and a
   small inclination of its own, all from the memory id; past arcs drift outward. */
export function arcOrbit(memoryId, entityId, planetR, look, lanes = 7) {
  const plane = ringPlane(entityId);
  const lane = Math.floor(hash01(memoryId, 3) * lanes);
  const pitch = (0.16 + 0.07 * planetR) * Math.sqrt(7 / lanes); // more lanes: the same ring width, finer spacing
  const radius = (planetR * 1.55 + 0.35 + lane * pitch) * look.drift;
  const incline = THREE.MathUtils.degToRad((hash01(memoryId, 4) - 0.5) * 10);
  const q = new THREE.Quaternion().setFromAxisAngle(plane.axisX, incline);
  return {
    radius,
    theta0: 2 * Math.PI * hash01(memoryId, 5),
    sweep: look.sweep,
    axisX: plane.axisX.clone(),
    axisY: plane.axisY.clone().applyQuaternion(q),
  };
}

/* GLSL ----------------------------------------------------------------------- */

function noiseGLSL(octaves, scale) {
  return `
  float qmHash3(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
  float qmNoise(vec3 x) {
    vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(qmHash3(i), qmHash3(i + vec3(1, 0, 0)), f.x),
                   mix(qmHash3(i + vec3(0, 1, 0)), qmHash3(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(qmHash3(i + vec3(0, 0, 1)), qmHash3(i + vec3(1, 0, 1)), f.x),
                   mix(qmHash3(i + vec3(0, 1, 1)), qmHash3(i + vec3(1, 1, 1)), f.x), f.y), f.z);
  }
  float qmFbm(vec3 p) {
    float a = 0.5; float s = 0.0;
    for (int i = 0; i < ${octaves}; i++) { s += a * qmNoise(p); p = p * ${scale} + vec3(1.7, 9.2, 3.1); a *= 0.5; }
    return s;
  }
`;
}

export const NOISE_GLSL = noiseGLSL(4, 2.03);

/* Textures (drawn once on a canvas, cached; the shape lives in the alpha channel) ---- */

const textureCache = new Map();

function canvasTexture(key, size, draw) {
  if (textureCache.has(key)) { return textureCache.get(key); }
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  draw(canvas.getContext("2d"), size);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.NoColorSpace;
  textureCache.set(key, texture);
  return texture;
}

/* A soft round glow: bright core, long falloff. */
export function glowTexture() {
  return canvasTexture("glow", 128, (g, n) => {
    const grad = g.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(0.1, "rgba(255,255,255,0.6)");
    grad.addColorStop(0.3, "rgba(255,255,255,0.18)");
    grad.addColorStop(0.65, "rgba(255,255,255,0.04)");
    grad.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = grad;
    g.fillRect(0, 0, n, n);
  });
}

/* A lumpy, wispy cloud for the nebula level of detail (deterministic). */
export function nebulaTexture() {
  return canvasTexture("nebula", 256, (g, n) => {
    let seed = 7;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
    for (let i = 0; i < 110; i++) {
      const a = rnd() * Math.PI * 2;
      const r = Math.pow(rnd(), 0.8) * n * 0.3;
      const x = n / 2 + Math.cos(a) * r;
      const y = n / 2 + Math.sin(a) * r * 0.7;
      const s = n * (0.05 + rnd() * 0.15);
      const grad = g.createRadialGradient(x, y, 0, x, y, s);
      grad.addColorStop(0, "rgba(255,255,255,0.12)");
      grad.addColorStop(1, "rgba(255,255,255,0)");
      g.fillStyle = grad;
      g.fillRect(x - s, y - s, 2 * s, 2 * s);
    }
    g.globalCompositeOperation = "destination-in";
    const fade = g.createRadialGradient(n / 2, n / 2, n * 0.08, n / 2, n / 2, n / 2);
    fade.addColorStop(0, "rgba(255,255,255,1)");
    fade.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = fade;
    g.fillRect(0, 0, n, n);
  });
}

/* Quality tiers --------------------------------------------------------------
   high: full pixel ratio (≤ 2), bloom, lens pass, backdrop, all particles.
   medium: pixel ratio ≤ 1.5, 60% particles.  low: pixel ratio 1, 30% particles, no lens
   pass, no backdrop (bloom stays). The stage starts at `high` (or the forced tier); the automatic
   tier steps down after two slow 2 s windows and back up after a fast stretch that grows with
   each step down (sampleFrame). */
export const QUALITY = Object.freeze({
  high: Object.freeze({ name: "high", dpr: 2, particles: 1, lens: true, backdrop: true, bloom: true }),
  medium: Object.freeze({ name: "medium", dpr: 1.5, particles: 0.6, lens: true, backdrop: true, bloom: true }),
  low: Object.freeze({ name: "low", dpr: 1, particles: 0.3, lens: false, backdrop: false, bloom: true }),
});
const TIERS = ["high", "medium", "low"];

/* The lens: vignette and film grain. No chromatic aberration: it fringes and softens
   arcs and bodies near the edges, and the look stays clean. */
const LensShader = {
  uniforms: {
    tDiffuse: { value: null },
    uTime: { value: 0 },
    uResolution: { value: new THREE.Vector2(1, 1) },
    uVignette: { value: 0.42 },
    uGrain: { value: 0.035 },
  },
  vertexShader: `
    varying vec2 vUv;
    void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: `
    uniform sampler2D tDiffuse; uniform float uTime; uniform vec2 uResolution;
    uniform float uVignette; uniform float uGrain;
    varying vec2 vUv;
    void main() {
      vec2 d = vUv - 0.5;
      float r2 = dot(d, d);
      vec3 col = texture2D(tDiffuse, vUv).rgb;
      float vig = smoothstep(0.85, 0.2, sqrt(r2) * 1.15);
      col *= mix(1.0 - uVignette, 1.0, vig);
      vec2 px = floor(vUv * uResolution);
      float g = fract(sin(dot(px + fract(uTime * 7.31) * 113.0, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
      col += g * uGrain * (0.6 + 0.4 * (1.0 - dot(col, vec3(0.333))));
      gl_FragColor = vec4(col, 1.0);
    }`,
};

// Reject bad HDR samples in the existing bright pass, before the blur spreads them.
export function createBloom(strength = 0.85) {
  const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), strength, 0.4, 0.7);
  const filter = bloom.materialHighPassFilter;
  const sample = "vec4 texel = texture2D( tDiffuse, vUv );";
  if (!filter.fragmentShader.includes(sample)) { throw new Error("Missing bloom input sample"); }
  // Some drivers miss NaNs with isnan. In magnitude bits, infinity and every NaN
  // sort above all finite floats.
  filter.fragmentShader = filter.fragmentShader.replace(sample, `${sample}
    if (any(greaterThanEqual(floatBitsToUint(abs(texel)), uvec4(0x7f800000u)))) texel = vec4(0.0);`);
  return bloom;
}

/* Stage --------------------------------------------------------------------------
   createStage(container, {quality, reducedMotion, fov, minDistance, maxDistance, bloomStrength}) → stage
   stage.scene · camera · controls · renderer · canvas · uniforms.uTime (frozen under reduced motion)
   stage.onFrame(fn(dt, elapsed)) → off     every frame while running
   stage.onPointer({hover(x, y), click(x, y), dblclick(x, y), leave()}) → off   (a drag is not a click)
   stage.onQuality(fn(tier)) → off          called now and whenever the tier changes
   stage.quality                            the current tier object (QUALITY.*)
   stage.setQuality("auto" | "high" | "medium" | "low")
   stage.start() / stop() / resize() / size() / render()
   stage.pxPerUnit(worldPos) · stage.project(worldPos, out) → {x, y, visible, depth} (CSS px)
   stage.flyTo(target, distance, ms)        eased move of the orbit target and camera
   stage.intro(target, distance, ms, direction, far)  a cinematic fly-in from deep space (from `far` × distance, default 5.5), ending along `direction`
                                            (default: the scaffold's view direction; skipped with reduced motion)
   stage.setIdleDrift(bool)                 slow auto-orbit after 8 s untouched (never with reduced motion)
   stage.setReducedMotion(bool) · stage.reducedMotion · stage.dispose() */
export function hasWebGL() {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch (e) { return false; }
}

export function createStage(container, opts = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setClearColor(new THREE.Color(PALETTE.space), 1);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = opts.exposure ?? 1.05;
  renderer.info.autoReset = false; // one reset per frame, so stats count every pass
  const canvas = renderer.domElement;
  canvas.classList.add("stage-canvas");
  // The stage sizes the canvas, even before its stylesheet takes effect.
  canvas.style.position = "absolute";
  container.appendChild(canvas);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(PALETTE.space);
  const camera = new THREE.PerspectiveCamera(opts.fov || 46, 1, opts.near || 0.05, opts.far || 4000);
  camera.position.set(0, 6, 22);

  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.07;
  controls.rotateSpeed = 0.55;
  controls.zoomSpeed = 0.9;
  controls.minDistance = opts.minDistance || 2;
  controls.maxDistance = opts.maxDistance || 600;
  controls.screenSpacePanning = true;
  controls.autoRotateSpeed = 0.22;

  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = createBloom(opts.bloomStrength);
  composer.addPass(bloom);
  // Memory strands render AFTER bloom (the overlay scene, depth-tested against the
  // bodies), so where many overlap they add brightness but never a glowing cloud or halo.
  const overlay = new THREE.Scene();
  const overlayPass = new RenderPass(overlay, camera);
  overlayPass.clear = false;
  composer.addPass(overlayPass);
  composer.addPass(new OutputPass());
  const lens = new ShaderPass(LensShader);
  if (opts.grain === false) { lens.uniforms.uGrain.value = 0; } // stills: grain is motion texture and bloats PNGs
  composer.addPass(lens);
  // the comic skin: no bloom, no lens; one combined print pass (comic.js)
  const comic = COMIC ? installComicPass(renderer, scene, composer, ShaderPass, { grain: opts.grain !== false }) : null;
  if (COMIC) { ensureComicStyles(); }
  // the pixel skin: no bloom, no lens; the scene drawn small, then palette, dither and outline (pixel.js)
  const pixel = PIXEL ? installPixelPass(renderer, scene, overlay, { fullFigures: Boolean(opts.pixelFull) }) : null; // pixelFull: the Memory universe (pixel.js installPixelPass)
  if (PIXEL) { ensurePixelStyles(); }
  // the Cloud Isles skin: its Memory universe (opts.isles) is a full-resolution diorama: no bloom, no lens, soft shadows
  const DIORAMA = ISLES && Boolean(opts.isles);
  if (DIORAMA) { setupRoadRenderer(renderer); }

  const uniforms = { uTime: { value: 0 } };
  const frameFns = new Set();
  const firstFrameFns = new Set();
  const qualityFns = new Set();
  let running = false;
  let raf = 0;
  let last = 0;
  let elapsed = 0;
  let reduced = Boolean(opts.reducedMotion);
  let rendered = false;
  let width = 1;
  let height = 1;
  let flight = null;
  let tier = QUALITY.high;
  let auto = !opts.quality || opts.quality === "auto";
  if (!auto && QUALITY[opts.quality]) { tier = QUALITY[opts.quality]; }
  if (DIORAMA && auto && roadSoftwareGL(renderer)) { tier = QUALITY.low; } // the Cloud Isles skin: a software renderer starts low (no real-time shadows)
  const sampler = { n: 0, sum: 0, warm: 0, lo: Infinity, hi: 0, slow: 0, fast: 0, downs: 0 };
  const meter = createFrameMeter(container, Boolean(opts.debug), renderer, () => tier.name);
  let idle = false;
  let lastInput = performance.now();

  function applyQuality() {
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, tier.dpr));
    lens.enabled = COMIC || PIXEL || opts.real ? false : tier.lens; // the real skin's Memory web (real.js): no lens grain or vignette
    bloom.enabled = COMIC || PIXEL ? false : tier.bloom;
    resize();
    qualityFns.forEach((fn) => fn(tier));
  }

  function setQuality(name) {
    auto = name === "auto";
    if (!auto && QUALITY[name]) { tier = QUALITY[name]; }
    applyQuality();
  }

  function size() { return { width, height }; }

  function resize() {
    const rect = container.getBoundingClientRect();
    width = Math.max(1, Math.round(rect.width));
    height = Math.max(1, Math.round(rect.height));
    if (PIXEL) { // one art pixel is a whole block of CSS px: the canvas is a whole number of them
      const art = pixelArt(width);
      renderer.setPixelRatio(1 / art);
      width = Math.max(art, Math.floor(width / art) * art);
      height = Math.max(art, Math.floor(height / art) * art);
    }
    renderer.setSize(width, height, PIXEL);
    composer.setPixelRatio(renderer.getPixelRatio());
    composer.setSize(width, height);
    if (PIXEL) { pixel.setSize(); }
    lens.uniforms.uResolution.value.set(width * renderer.getPixelRatio(), height * renderer.getPixelRatio());
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    // Setting the size clears the canvas. Draw again at once, or the browser shows that cleared
    // (black) canvas for a frame: the flash seen when the quality tier or the window size changed.
    if (rendered) { renderOnce(); }
  }

  function pxPerUnit(pos) {
    const dist = camera.position.distanceTo(pos);
    return camera.zoom * height / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * Math.max(dist, 1e-3));
  }

  const tmp = new THREE.Vector3();
  function project(pos, out = {}) {
    tmp.copy(pos).applyMatrix4(camera.matrixWorldInverse);
    const depth = -tmp.z;
    tmp.applyMatrix4(camera.projectionMatrix);
    out.x = (tmp.x * 0.5 + 0.5) * width;
    out.y = (-tmp.y * 0.5 + 0.5) * height;
    out.depth = depth;
    out.visible = depth > 0 && tmp.x > -1.2 && tmp.x < 1.2 && tmp.y > -1.2 && tmp.y < 1.2;
    return out;
  }

  const easeInOut = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  const easeOut = (k) => 1 - Math.pow(1 - k, 5);

  function flyTo(target, distance, ms = 900) {
    const dir = camera.position.clone().sub(controls.target).normalize();
    const dist = distance || camera.position.distanceTo(controls.target);
    const toCam = target.clone().add(dir.multiplyScalar(dist));
    if (reduced || ms <= 0) {
      controls.target.copy(target);
      camera.position.copy(toCam);
      flight = null;
      if (!running && rendered) { renderOnce(); }
      return;
    }
    flight = { from: controls.target.clone(), fromCam: camera.position.clone(), to: target.clone(), toCam, t: 0, ms, ease: easeInOut };
  }

  function intro(target, distance, ms = 2800, direction = null, far = 5.5) {
    const dir = direction ? direction.clone().normalize() : new THREE.Vector3(-0.55, 0.32, 1).normalize();
    const toCam = target.clone().add(dir.clone().multiplyScalar(distance));
    if (reduced) { controls.target.copy(target); camera.position.copy(toCam); return; }
    const away = direction ? dir.clone().add(new THREE.Vector3(-0.35, 0.3, 0.25)) : new THREE.Vector3(-1.4, 1.1, 2.2);
    const fromCam = target.clone().add(away.normalize().multiplyScalar(distance * far));
    camera.position.copy(fromCam);
    controls.target.copy(target);
    flight = { from: target.clone(), fromCam, to: target.clone(), toCam, t: 0, ms, ease: easeOut };
  }

  // The automatic tier judges the GPU from 2 s windows of frame intervals. It waits out the
  // start (shader compiles and first layouts are not the GPU's pace), drops a tier only after
  // two slow windows in a row, and ignores windows paced at a steady 1/20 or 1/15 s: that is
  // a browser throttling a page it does not show, not this GPU. It steps back up after a stretch
  // of headroom: 10 s after the first step down, twice as long after each later one, at most
  // 80 s, so it never flips between two tiers, and a passing slow stretch, early or late, never
  // leaves the view on a low tier for good.
  function sampleFrame(dt) {
    if (!auto || document.hidden) { sampler.sum = 0; sampler.n = 0; sampler.lo = Infinity; sampler.hi = 0; return; }
    sampler.warm += dt;
    if (sampler.warm < 4) { return; }
    sampler.sum += dt;
    sampler.n += 1;
    sampler.lo = Math.min(sampler.lo, dt);
    sampler.hi = Math.max(sampler.hi, dt);
    if (sampler.sum < 2) { return; }
    const mean = sampler.sum / sampler.n;
    const throttled = mean > 1 / 25 && sampler.hi - sampler.lo < 0.004;
    sampler.sum = 0;
    sampler.n = 0;
    sampler.lo = Infinity;
    sampler.hi = 0;
    if (throttled) { sampler.slow = 0; sampler.fast = 0; return; }
    const i = TIERS.indexOf(tier.name);
    if (mean > 1 / 45) {
      sampler.fast = 0;
      sampler.slow += 1;
      if (sampler.slow >= 2 && i < TIERS.length - 1) {
        tier = QUALITY[TIERS[i + 1]];
        sampler.slow = 0;
        sampler.downs += 1;
        sampler.warm = 2;
        applyQuality();
      }
    } else {
      sampler.slow = 0;
      sampler.fast = mean < 1 / 55 ? sampler.fast + 1 : 0;
      const need = Math.min(40, 5 * 2 ** Math.max(0, sampler.downs - 1)); // 2 s windows: 10 s, 20, 40, 80
      if (sampler.fast >= need && i > 0) {
        tier = QUALITY[TIERS[i - 1]];
        sampler.fast = 0;
        sampler.warm = 2;
        applyQuality();
      }
    }
  }

  function step(now) {
    raf = window.requestAnimationFrame(step);
    const cpuStart = performance.now();
    const raw = last ? (now - last) / 1000 : 0;
    const dt = Math.min(0.1, raw || 0.016);
    last = now;
    renderer.info.reset();
    elapsed += dt;
    if (!reduced) {
      uniforms.uTime.value = COMIC || PIXEL ? stageTime(elapsed, reduced) : elapsed;
      lens.uniforms.uTime.value = elapsed;
    }
    if (COMIC) { comicFrame(renderer, width, height, elapsed, reduced); comicPassFrame(comic, renderer, width, height, reduced); }
    if (flight) {
      flight.t = Math.min(1, flight.t + (dt * 1000) / flight.ms);
      const k = flight.ease(flight.t);
      controls.target.lerpVectors(flight.from, flight.to, k);
      camera.position.lerpVectors(flight.fromCam, flight.toCam, k);
      if (flight.t >= 1) { flight = null; }
    }
    controls.autoRotate = idle && !reduced && !flight && now - lastInput > 8000;
    if (PIXEL) { pixel.bind(); } // this stage's size in the shared pixel uniforms before any frame function reads them
    frameFns.forEach((fn) => fn(dt, elapsed));
    controls.update(dt);
    const jsEnd = performance.now();
    if (DIORAMA) { renderRoad(renderer, scene, camera); } else // the Cloud Isles Memory universe: no post pass
    if (PIXEL) { pixelFrame(camera); pixel.render(camera); } else { composer.render(dt); }
    sampleFrame(raw || dt);
    meter.frame(raw, jsEnd - cpuStart, performance.now() - jsEnd);
    if (!rendered) { rendered = true; firstFrameFns.forEach((fn) => fn()); }
  }

  function renderOnce() {
    if (PIXEL) { pixel.bind(); }
    if (COMIC) { comicFrame(renderer, width, height, elapsed, reduced); comicPassFrame(comic, renderer, width, height, reduced); }
    controls.update();
    frameFns.forEach((fn) => fn(0, elapsed));
    if (DIORAMA) { renderRoad(renderer, scene, camera, true); } else // the Cloud Isles Memory universe: no post pass
    if (PIXEL) { pixelFrame(camera); pixel.render(camera); } else { composer.render(0); }
  }

  function start() {
    if (running) { return; }
    running = true;
    last = 0;
    raf = window.requestAnimationFrame(step);
  }

  function stop() {
    running = false;
    window.cancelAnimationFrame(raf);
  }

  function onVisibility() {
    if (document.hidden && running) { window.cancelAnimationFrame(raf); }
    else if (!document.hidden && running) { last = 0; raf = window.requestAnimationFrame(step); }
  }
  document.addEventListener("visibilitychange", onVisibility);

  const ro = new ResizeObserver(() => resize());
  ro.observe(container);

  const pointerFns = new Set();
  let down = null;
  function local(ev) {
    const r = canvas.getBoundingClientRect();
    return { x: ev.clientX - r.left, y: ev.clientY - r.top };
  }
  function touched() { lastInput = performance.now(); flight = flight && flight.ease === easeOut ? null : flight; }
  function onMove(ev) {
    if (down && (Math.abs(ev.clientX - down.x) > 4 || Math.abs(ev.clientY - down.y) > 4)) { down.drag = true; }
    if (ev.buttons) { touched(); return; }
    const p = local(ev);
    pointerFns.forEach((h) => h.hover && h.hover(p.x, p.y, ev));
  }
  function onDown(ev) { touched(); down = { x: ev.clientX, y: ev.clientY, at: performance.now(), drag: false }; }
  function onUp(ev) {
    if (!down) { return; }
    const wasClick = !down.drag && performance.now() - down.at < 600;
    down = null;
    if (!wasClick) { return; }
    const p = local(ev);
    pointerFns.forEach((h) => h.click && h.click(p.x, p.y, ev));
  }
  function onDbl(ev) {
    const p = local(ev);
    pointerFns.forEach((h) => h.dblclick && h.dblclick(p.x, p.y, ev));
  }
  function onLeave() { pointerFns.forEach((h) => h.leave && h.leave()); }
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("dblclick", onDbl);
  canvas.addEventListener("pointerleave", onLeave);
  canvas.addEventListener("wheel", touched, { passive: true });
  container.addEventListener("keydown", touched);

  applyQuality();

  return {
    scene, overlay, camera, controls, renderer, composer, bloom, lens, canvas, uniforms,
    isles: DIORAMA, // the Cloud Isles Memory universe (its bodies are walkers on the road, isles-universe.js)
    get flying() { return Boolean(flight); },
    onFrame(fn) { frameFns.add(fn); return () => frameFns.delete(fn); },
    onFirstFrame(fn) { if (rendered) { fn(); } else { firstFrameFns.add(fn); } },
    onPointer(handlers) { pointerFns.add(handlers); return () => pointerFns.delete(handlers); },
    onQuality(fn) { qualityFns.add(fn); fn(tier); return () => qualityFns.delete(fn); },
    stats: () => meter.stats(),
    resetStats: () => meter.reset(),
    get quality() { return tier; },
    setQuality,
    start, stop, resize, size, pxPerUnit, project, flyTo, intro, render: renderOnce,
    setIdleDrift(value) { idle = Boolean(value); },
    get running() { return running; },
    get reducedMotion() { return reduced; },
    setReducedMotion(value) {
      reduced = Boolean(value);
      controls.enableDamping = !reduced;
      if (reduced) { flight = null; }
    },
    dispose() {
      stop();
      ro.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      meter.dispose();
      controls.dispose();
      composer.dispose();
      [scene, overlay].forEach((root) => root.traverse((o) => {
        if (o.geometry && o.geometry !== SPHERE && o.geometry !== QUAD) { o.geometry.dispose(); }
        if (o.material) { (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose()); }
      }));
      renderer.dispose();
      canvas.remove();
    },
  };
}

/* Starfield: three parallax shells with a gentle twinkle ------------------------
   createStarfield(stage, {seed}) → stars; stars.object; it follows the camera by itself. */
export function createStarfield(stage, { seed = 11, layers, twinkle = true } = {}) { // twinkle false: still pinpoints (the 3D lanes)
  if (PIXEL) { return createPixelStars(stage); } // the pixel sky carries its own stars
  const group = new THREE.Group();
  group.name = "starfield";
  const spec = layers || [
    { count: 3200, radius: 1500, size: 1.3, parallax: 0.0, alpha: 0.75 },
    { count: 1100, radius: 800, size: 1.8, parallax: 0.05, alpha: 0.9 },
    { count: 260, radius: 420, size: 2.6, parallax: 0.14, alpha: 1.0 },
  ];
  let s = seed;
  const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  const [warm, cool, white] = COMIC ? starColors() : [new THREE.Color(PALETTE.amberSoft), new THREE.Color(PALETTE.inkLight), new THREE.Color(PALETTE.paper)];
  const timeU = stage.uniforms.uTime;
  const shells = spec.map((layer) => {
    const pos = new Float32Array(layer.count * 3);
    const col = new Float32Array(layer.count * 3);
    const mag = new Float32Array(layer.count * 2);
    for (let i = 0; i < layer.count; i++) {
      const u = rnd() * 2 - 1;
      const a = rnd() * Math.PI * 2;
      const band = Math.pow(rnd(), 1.8) * 0.5 * (rnd() < 0.5 ? -1 : 1); // denser toward the galactic band
      const y = rnd() < 0.55 ? band : u;
      const r = Math.sqrt(1 - y * y);
      // the band is tilted like the backdrop's galaxy plane
      const v = new THREE.Vector3(Math.cos(a) * r, y, Math.sin(a) * r).applyAxisAngle(new THREE.Vector3(1, 0, 0.3).normalize(), 0.42);
      pos.set([v.x * layer.radius, v.y * layer.radius, v.z * layer.radius], i * 3);
      const pick = rnd();
      const c = pick < 0.07 ? warm : pick < 0.42 ? cool : white;
      col.set([c.r, c.g, c.b], i * 3);
      mag.set([0.3 + Math.pow(rnd(), 3) * 0.7, rnd() * 100], i * 2);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setAttribute("aColor", new THREE.BufferAttribute(col, 3));
    geo.setAttribute("aMag", new THREE.BufferAttribute(mag, 2));
    const mat = new THREE.ShaderMaterial({
      uniforms: { uSize: { value: layer.size }, uAlpha: { value: layer.alpha }, uTime: timeU, uDpr: { value: 1 }, uTwinkle: { value: twinkle ? 1 : 0 } },
      vertexShader: COMIC ? STAR_VERT : `
        attribute vec3 aColor; attribute vec2 aMag;
        uniform float uSize; uniform float uTime; uniform float uDpr; uniform float uTwinkle;
        varying vec3 vColor; varying float vMag;
        void main() {
          float tw = 1.0 - uTwinkle * (0.28 - 0.28 * sin(uTime * (0.6 + aMag.x * 1.7) + aMag.y));
          vColor = aColor; vMag = aMag.x * tw;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
          gl_Position.z = gl_Position.w * 0.99999; // at the back of everything, so no star shows on a body
          // stars are pinpoints, never discs: at most about 3 CSS px
          gl_PointSize = min(uSize * (0.6 + 1.1 * aMag.x), 3.0) * uDpr;
        }`,
      fragmentShader: COMIC ? STAR_FRAG : `
        uniform float uAlpha; varying vec3 vColor; varying float vMag;
        void main() {
          vec2 d = gl_PointCoord - 0.5;
          float r2 = dot(d, d);
          float a = (exp(-r2 * 34.0) * 0.6 + exp(-r2 * 150.0)) * uAlpha * vMag;
          gl_FragColor = vec4(vColor * a * 2.8, a);
        }`,
      transparent: true, depthWrite: false, blending: COMIC ? THREE.NormalBlending : THREE.AdditiveBlending,
    });
    const points = new THREE.Points(geo, mat);
    points.frustumCulled = false;
    points.renderOrder = -10;
    group.add(points);
    return { points, parallax: layer.parallax, count: layer.count };
  });
  const offQ = stage.onQuality((q) => {
    shells.forEach((sh, i) => sh.points.geometry.setDrawRange(0, Math.round(sh.count * (i === 0 ? Math.max(0.5, q.particles) : 1))));
  });
  const offF = stage.onFrame(() => {
    const dpr = stage.renderer.getPixelRatio();
    shells.forEach((sh) => {
      sh.points.position.copy(stage.camera.position).multiplyScalar(1 - sh.parallax);
      sh.points.material.uniforms.uDpr.value = dpr;
    });
  });
  return {
    object: group,
    dispose() { offQ(); offF(); shells.forEach((sh) => { sh.points.geometry.dispose(); sh.points.material.dispose(); }); },
  };
}

/* Backdrop: a faint distant galaxy band and nebula clouds on the sky sphere -------
   createBackdrop(stage) → {object, dispose()}; follows the camera; off in the low tier. */
export function createBackdrop(stage, { seed = 3.7 } = {}) {
  const mat = new THREE.ShaderMaterial({
    uniforms: {
      uSeed: { value: seed },
      uInk: { value: new THREE.Color(PALETTE.ink) },
      uTeal: { value: new THREE.Color(PALETTE.inkLight) },
      uPaper: { value: new THREE.Color(PALETTE.paper) },
      uAmber: { value: new THREE.Color(PALETTE.amber) },
      uBand: { value: new THREE.Vector3(0, 1, 0).applyAxisAngle(new THREE.Vector3(1, 0, 0.3).normalize(), 0.42).normalize() },
      uGalaxy: { value: new THREE.Vector3(-0.62, 0.38, -0.69).normalize() },
      uGain: { value: 3.5 },
    },
    vertexShader: `
      varying vec3 vDir;
      void main() {
        vDir = normalize(position);
        vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        gl_Position = p.xyww;
      }`,
    fragmentShader: `
      uniform float uSeed; uniform vec3 uInk; uniform vec3 uTeal; uniform vec3 uPaper; uniform vec3 uAmber;
      uniform vec3 uBand; uniform vec3 uGalaxy; uniform float uGain;
      varying vec3 vDir;
      ${NOISE_GLSL}
      void main() {
        vec3 d = normalize(vDir);
        float lat = dot(d, uBand);
        float band = exp(-lat * lat / 0.045);
        float clouds = qmFbm(d * 3.2 + uSeed);
        float wisps = qmFbm(d * 7.0 - uSeed * 1.3);
        float dust = smoothstep(0.45, 0.75, qmFbm(d * 5.0 + 11.0));
        vec3 col = uInk * band * (0.16 + 0.34 * clouds);
        col += uTeal * band * pow(clouds, 3.0) * 0.16;
        col += uPaper * exp(-lat * lat / 0.006) * 0.035 * (0.5 + wisps);
        col *= 1.0 - dust * band * 0.55;
        col += uTeal * pow(max(qmFbm(d * 2.2 + 5.0) - 0.35, 0.0), 2.0) * 0.12;
        gl_FragColor = vec4(col * uGain, 1.0);
      }`,
    side: THREE.BackSide, depthWrite: false, depthTest: false,
  });
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(1000, 48, 24), mat);
  mesh.frustumCulled = false;
  mesh.renderOrder = -20;
  const offF = stage.onFrame(() => mesh.position.copy(stage.camera.position));
  const offQ = stage.onQuality((q) => { mesh.visible = q.backdrop; });
  return {
    object: mesh,
    setGain(g) { mat.uniforms.uGain.value = g; },
    dispose() { offF(); offQ(); mesh.geometry.dispose(); mat.dispose(); },
  };
}

/* Planet: the only solid body -------------------------------------------------
   createPlanet(stage, {color, radius, star, seed}) → planet
   planet.object (Group at the planet's position) · radius · setRadius(r) · setColor(c)
   planet.setEmphasis(0..1) (amber rim: hover, selection) · setDim(0..1) (out of focus) · dispose()
   The user (star: true) is the home planet (home.js), lit like every body by one distant sun out of
   view; the comic look keeps its sun. */
const SPHERE = new THREE.SphereGeometry(1, 64, 40);
const QUAD = new THREE.PlaneGeometry(2, 2);

export function createPlanet(stage, { color = PALETTE.type.other, radius = 1, star = false, seed = "", lit = false, figure } = {}) { // lit: the lit worlds (the Universe's partners); figure(free): the figure a look that has people draws (figures.js)
  if (PIXEL) { return createPixelPlanet(stage, { color, radius, id: seed, star, figure }); } // a character on its floating island (pixel.js; the same inverted cone as the Memory web)
  // the user: a home planet (home.js) in the Cosmos look, the same in both views; the comic look keeps its
  // sun; the star branches below stay unused
  if (star) { return COMIC ? createComicSun(stage, { radius, seed: hash01(seed || "planet") * 40, amber: PALETTE.amber }) : createHome(stage, { radius }); }
  if (COMIC) { return createComicPlanet(stage, { color, radius, seed: hash01(seed || "planet") * 40, amber: PALETTE.amber, useRim: lit }); }
  const group = new THREE.Group();
  const base = new THREE.Color(color);
  const uniforms = {
    uColor: { value: base.clone() },
    uRim: { value: base.clone() },   // the thin rim light, in the entity's identity hue (setRim)
    uAmber: { value: new THREE.Color(PALETTE.amber) },
    uEmphasis: { value: 0 },
    uDim: { value: 0 },
    uStar: { value: star ? 1 : 0 },
    uSeed: { value: hash01(seed || "planet") * 40 },
    uRadius: { value: radius },
    uTime: stage.uniforms.uTime,
    uLit: { value: lit && !star ? 1 : 0 },
  };
  const body = new THREE.Mesh(SPHERE, new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      varying vec3 vN; varying vec3 vView; varying vec3 vObj; varying vec3 vWorldN;
      void main() {
        vObj = position;
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vN = normalize(normalMatrix * normal);
        vWorldN = normalize(mat3(modelMatrix) * normal);
        vView = normalize(-mv.xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform vec3 uRim; uniform vec3 uAmber; uniform float uEmphasis; uniform float uDim;
      uniform float uStar; uniform float uSeed; uniform float uTime; uniform float uLit;
      varying vec3 vN; varying vec3 vView; varying vec3 vObj; varying vec3 vWorldN;
      ${NOISE_GLSL}
      void main() {
        vec3 n = normalize(vN);
        float facing = clamp(dot(n, normalize(vView)), 0.0, 1.0);
        vec3 L = normalize(${SUN_GLSL}); // one distant sun for every body (home.js)
        float diff = clamp(dot(normalize(vWorldN), L) * 0.6 + 0.4, 0.0, 1.0);
        vec3 p = vObj * 1.8 + vec3(uSeed, uSeed * 0.37, uTime * 0.015);
        float warp = qmFbm(p * 1.4);
        float bands = qmFbm(vec3(p.x * 0.7, p.y * 3.4 + warp * 1.6, p.z * 0.7));
        vec3 deep = uColor * 0.22;
        vec3 high = mix(uColor, vec3(1.0), 0.18);
        vec3 surf = mix(deep, high, smoothstep(0.28, 0.78, bands));
        // entities are the anchors, memories the content: a darker, matte body with a
        // thin rim light (no emissive glow), so no planet outshines a memory
        vec3 col = surf * (0.04 + 0.6 * pow(diff, 1.5));
        col += uColor * pow(facing, 5.0) * 0.03;
        float rim = pow(1.0 - facing, 7.0);
        col += mix(uRim, vec3(1.0), 0.2) * rim * (0.45 + 0.6 * diff);   // thin rim light, in its identity hue
        // lit: the banded surface at full albedo, bright enough to read as a world,
        // a soft emissive core, and a soft, broad rim light in its identity hue on the body itself (a
        // bright pale fresnel edge would read as a shell)
        vec3 litCol = surf * (0.05 + 0.95 * pow(diff, 1.5)) + uColor * pow(facing, 5.0) * 0.10;
        litCol += mix(uColor, uRim, 0.65) * pow(1.0 - facing, 2.0) * (0.12 + 0.3 * diff);
        col = mix(col, litCol, uLit);
        float gran = qmFbm(vObj * 7.0 + vec3(0.0, 0.0, uTime * 0.06));
        // a warm star with capped luminance (peak ≈ 1.0, so it blooms only a little
        // and never washes out its neighbours, its streams or a label): cream at the centre,
        // limb-darkened to a deep warm orange, granulated
        // up close an even, self-lit cream at every zoom, never a grey cloudy planet (the
        // granulation is faint and the limb stays warm)
        vec3 starCol = mix(vec3(1.0, 0.64, 0.36) * 0.46, vec3(1.0, 0.9, 0.74) * 0.7, pow(facing, 0.45));
        starCol *= 0.95 + 0.1 * gran;
        col = mix(col, starCol, uStar);
        col += uAmber * pow(1.0 - facing, 2.4) * uEmphasis * 2.2;
        col *= 1.0 - 0.75 * uDim * (1.0 - 0.7 * uStar); // a dimmed star stays a star, never a grey planet
        gl_FragColor = vec4(col, 1.0);
      }`,
  }));
  group.add(body);

  // Atmosphere: a camera-facing glow just outside the limb, brighter on the lit side.
  const atmosphere = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      uniform float uRadius; uniform float uStar; uniform float uLit;
      varying vec2 vP; varying vec3 vLight;
      void main() {
        float s = uRadius * mix(mix(1.4, 1.75, uLit), 2.2, uStar);
        vec4 mv = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
        mv.xy += position.xy * s;
        vP = position.xy * mix(mix(1.4, 1.75, uLit), 2.2, uStar);
        vLight = normalize((viewMatrix * vec4(normalize(${SUN_GLSL}), 0.0)).xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform vec3 uAmber; uniform float uEmphasis; uniform float uDim; uniform float uStar; uniform float uTime; uniform float uLit; uniform vec3 uRim;
      varying vec2 vP; varying vec3 vLight;
      ${NOISE_GLSL}
      void main() {
        float r = length(vP);
        if (r < 0.98) { discard; }
        float h = r - 1.0;
        float glow = exp(-h * mix(9.0, 4.2, uStar)) * (1.0 - smoothstep(mix(0.25, 1.0, uStar), mix(0.4, 1.2, uStar), h)) * mix(0.45, 1.0, uStar);
        float lit = 0.45 + 0.55 * clamp(dot(normalize(vP), normalize(vLight.xy)) * 0.5 + 0.5, 0.0, 1.0);
        vec3 c = mix(uColor, vec3(1.0), 0.3) * mix(lit, 1.0, uStar) * mix(0.9, 0.6, uStar) + uAmber * uEmphasis * 1.5;
        // lit: a soft falloff in a blend of its colour and its identity hue, faint at the limb and gone well
        // inside the quad (never a ring or a shell at any zoom)
        glow = mix(glow, 0.3 * exp(-h * 3.6) * (1.0 - smoothstep(0.1, 0.62, h)), uLit);
        c = mix(c, mix(mix(uColor, uRim, 0.5), vec3(1.0), 0.08) * lit * 0.9 + uAmber * uEmphasis * 1.5, uLit);
        // the star's corona: modest and warm, with a few slow soft streamers, so
        // it reads as the special centre by its shape and colour, not by blinding light
        float ang = atan(vP.y, vP.x);
        float streak = qmNoise(vec3(cos(ang) * 2.2, sin(ang) * 2.2, uTime * 0.03)) * 0.7 + 0.3 * qmNoise(vec3(cos(ang) * 6.0, sin(ang) * 6.0, 3.0));
        float corona = exp(-h * mix(3.2, 1.9, streak)) * (1.0 - smoothstep(0.7, 1.2, h)) * (0.55 + 0.6 * streak);
        glow = mix(glow, corona * 0.42, uStar);
        c = mix(c, mix(vec3(1.0, 0.62, 0.3), vec3(1.0, 0.86, 0.62), exp(-h * 3.0)) * 0.8 + uAmber * uEmphasis * 1.5, uStar);
        float a = glow * (1.0 - 0.8 * uDim);
        gl_FragColor = vec4(c * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  atmosphere.frustumCulled = false;
  group.add(atmosphere);

  const halo = new THREE.Sprite(new THREE.SpriteMaterial({
    map: glowTexture(), color: base.clone().lerp(new THREE.Color(PALETTE.paper), 0.3),
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: star ? 0.06 : lit ? 0.08 : 0.05,
  }));
  group.add(halo);
  const amber = new THREE.Color(PALETTE.amber);

  let r = radius;
  function apply() {
    body.scale.setScalar(r);
    uniforms.uRadius.value = r;
    halo.scale.setScalar(r * (star ? 3.2 : 3.2));
  }
  apply();
  return {
    object: group,
    body,
    get radius() { return r; },
    setRadius(value) { r = value; apply(); },
    setColor(value) {
      uniforms.uColor.value.set(value);
      halo.material.color.set(value).lerp(new THREE.Color(PALETTE.paper), 0.3);
    },
    // the rim: amber (a selection) or a picked planet's own colour
    setRim(color) { uniforms.uRim.value.copy(color); },
    setEmphasis(value, color = null) { uniforms.uEmphasis.value = value; if (color) { uniforms.uAmber.value.copy(color); } else { uniforms.uAmber.value.copy(amber); } },
    setDim(value) {
      uniforms.uDim.value = value;
      halo.material.opacity = (star ? 0.06 : lit ? 0.08 : 0.05) * (1 - 0.8 * value);
    },
    dispose() { body.material.dispose(); atmosphere.material.dispose(); halo.material.dispose(); },
  };
}

/* Ribbons: shared by arcs, filaments and traces ---------------------------------
   A ribbon is a camera-facing band of light. Its width never drops below MIN_PX on screen;
   when the true width is thinner, the band keeps MIN_PX and dims in proportion, so its light
   is conserved: from afar, dense arcs and filaments blur into a nebula-like glow instead of
   flickering away. */
const MIN_PX = 1.6;

const RIBBON_GLSL_COSMOS = `
  uniform float uPxScale;   // drawing-buffer height / (2 tan(fov/2))
  uniform float uMinPx;
  uniform float uMaxPx;     // the widest a ribbon may get on screen (drawing-buffer px)
  uniform float uNearFade;  // view depth below which a ribbon fades out (the camera is inside it)
  vec3 ribbonOffset(vec4 mv, vec3 tangentView, float side, float widthWorld, out float energy) {
    vec3 toCam = normalize(-mv.xyz);
    vec3 across = normalize(cross(tangentView, toCam) + vec3(1e-5, 0.0, 0.0));
    float pxPerUnit = uPxScale / max(-mv.z, 1e-3);
    float px = widthWorld * pxPerUnit;
    energy = 1.0;
    float w = widthWorld;
    if (px < uMinPx) { energy = px / uMinPx; w = uMinPx / pxPerUnit; }
    // Clear up close: a ribbon never swells past uMaxPx (its light stays a thread, never a lance),
    // and fades out as the camera passes through it.
    if (px > uMaxPx) { w = uMaxPx / pxPerUnit; energy = mix(1.0, uMaxPx / px, 0.35); }
    energy *= smoothstep(uNearFade * 0.35, uNearFade, -mv.z);
    return across * side * w * 0.5;
  }
`;

const RIBBON_GLSL = COMIC ? comicRibbon(RIBBON_GLSL_COSMOS) : PIXEL ? pixelRibbon(RIBBON_GLSL_COSMOS) : RIBBON_GLSL_COSMOS;

function ribbonUniforms(stage, { maxPx = 1e6, nearFade = 0 } = {}) {
  return {
    ...(COMIC ? COMIC_U : {}),
    uTime: stage.uniforms.uTime,
    uPxScale: { value: 1 },
    uMinPx: { value: MIN_PX },
    uMaxPx: { value: maxPx },
    uMaxCss: { value: maxPx },
    uNearFade: { value: nearFade },
    uAmber: { value: new THREE.Color(PALETTE.amber) },
  };
}

/* Materialize: a memory that is new at this moment draws itself along its length with a
   bright leading spark and a brief shimmer (birth = stage.uniforms.uTime when it appeared;
   the default, -1e6, is "always there"). Shared by arcs and filaments. */
const BIRTH_GLSL = `
  float birthMask(float u, float age, float seed, float time, out float flare) {
    float grow = clamp(age / 0.9, 0.0, 1.0);
    float front = grow * 1.12;
    float drawn = 1.0 - smoothstep(front - 0.08, front, u);
    float fresh = 1.0 - smoothstep(0.0, 1.6, age);
    float offset = (u - front) * 16.0;
    float spark = exp(-offset * offset) * (1.0 - grow) * 3.0;
    float glint = fresh * (0.55 + 0.45 * sin(time * 31.0 + u * 70.0 + seed * 40.0));
    flare = (spark + glint * 0.9) * drawn;
    return drawn;
  }
`;

function trackPxScale(stage, uniforms) {
  return stage.onFrame(() => {
    const { height } = stage.size();
    const dpr = stage.renderer.getPixelRatio();
    uniforms.uPxScale.value = (height * dpr) / (2 * Math.tan(THREE.MathUtils.degToRad(stage.camera.fov) / 2));
    uniforms.uMinPx.value = PIXEL ? (uniforms.uPixMin ? uniforms.uPixMin.value : 1) : MIN_PX * dpr; // the pixel skin: whole art pixels
    if (uniforms.uMaxCss) { uniforms.uMaxPx.value = uniforms.uMaxCss.value * dpr; }
  });
}

// Uploads the first n instances of each attribute (every slot written since the last upload, and
// every slot drawn), not the whole capacity; returns 0, the slots written since this upload.
function uploadPrefix(attrs, n) {
  if (n <= 0) { return 0; } // nothing written and nothing drawn
  for (const a of attrs) {
    a.addUpdateRange(0, n * a.itemSize);
    a.needsUpdate = true;
  }
  return 0;
}

function stripIndex(segments) {
  const index = [];
  for (let i = 0; i < segments; i++) {
    const a = i * 2;
    index.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
  }
  return index;
}

function stripUV(segments) {
  const uv = new Float32Array((segments + 1) * 2 * 2);
  for (let i = 0; i <= segments; i++) { uv.set([i / segments, -1, i / segments, 1], i * 4); }
  return uv;
}

function distToSegment(px, py, ax, ay, bx, by) {
  const dx = bx - ax;
  const dy = by - ay;
  const len = dx * dx + dy * dy;
  let k = len > 0 ? ((px - ax) * dx + (py - ay) * dy) / len : 0;
  k = Math.max(0, Math.min(1, k));
  const x = ax + k * dx - px;
  const y = ay + k * dy - py;
  return { d: Math.sqrt(x * x + y * y), k };
}

/* Ring arcs: memories about one entity ------------------------------------------
   createArcField(stage, capacity) → field
   field.set(i, {center, orbit, look, color, highlight, id, birth})
       center     Vector3, the planet's position (field.setCenter moves one arc cheaply)
       orbit      {radius, theta0, sweep, axisX, axisY} from arcOrbit()
       look       {width, brightness, haze} from arcLook(); color: memoryColor()
       highlight  0 none · 1 hover (a light pulse runs along it) · 2 selected (amber)
   field.setHighlight(i, h) · setCount(n) · commit() (after a batch of changes)
   field.pick(x, y, tolPx = 7) → index or -1; field.pickedU is where along it (0..1)
   field.pointOn(i, u, out) · field.idOf(i) · field.object · field.dispose()
   The shader: soft-edged additive band, aurora shimmer from animated noise, light flowing
   forward along the orbit, a hover pulse. */
export function createArcField(stage, capacity = 512, { crisp = 0, white = 0.06 } = {}) { // crisp: 0 aurora … 1 a steady band; white: the white in the core (0.18 for a bright ring)
  const SEG = 56;
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex(stripIndex(SEG));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SEG + 1) * 2 * 3), 3));
  geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(SEG), 2));
  const attr = (name, size) => {
    const a = new THREE.InstancedBufferAttribute(new Float32Array(capacity * size), size);
    a.setUsage(THREE.DynamicDrawUsage);
    geo.setAttribute(name, a);
    return a;
  };
  const iCenter = attr("iCenter", 3);
  const iAxisX = attr("iAxisX", 3);
  const iAxisY = attr("iAxisY", 3);
  const iOrbit = attr("iOrbit", 4);  // radius, theta0, sweep, width
  const iLook = attr("iLook", 4);    // brightness, haze, highlight, seed
  const iColor = attr("iColor", 3);
  const iBirth = attr("iBirth", 1);   // stage time the memory appeared (materialize shimmer); -1e6: always there
  iBirth.array.fill(-1e6);
  const iOwn = COMIC || PIXEL ? attr("iOwn", 1) : null; // comic and pixel only: look.own (1 + strength for the subject's own memories, 2 more when dimmed by a focus), else 0
  geo.instanceCount = 0;

  const uniforms = ribbonUniforms(stage, { maxPx: 18, nearFade: 1.4 });
  uniforms.uCrisp = { value: crisp };
  uniforms.uWhite = { value: white };
  if (PIXEL) { uniforms.uPxBuf = PIXEL_U.uPxBuf; uniforms.uPixMin = { value: 5 }; } // the pixel skin: one coin at each memory's point (pixel.js)
  const material = new THREE.ShaderMaterial({
    uniforms,
    ...(PIXEL ? { defines: { PX_ONE_COIN: 1 } } : {}), // the pixel skin: one coin per memory, at its point
    vertexShader: (COMIC ? ribVert : PIXEL ? pixelRibVert : (v) => v)(`
      attribute vec2 aUV;
      attribute vec3 iCenter; attribute vec3 iAxisX; attribute vec3 iAxisY; attribute vec3 iColor;
      attribute vec4 iOrbit; attribute vec4 iLook; attribute float iBirth;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;
      ${RIBBON_GLSL}
      void main() {
        vBirth = iBirth;
        float th = iOrbit.y + aUV.x * iOrbit.z;
        vec3 p = iCenter + (iAxisX * cos(th) + iAxisY * sin(th)) * iOrbit.x;
        vec3 tangent = -iAxisX * sin(th) + iAxisY * cos(th);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        vec3 tv = normalize((modelViewMatrix * vec4(tangent, 0.0)).xyz);
        float energy;
        float width = iOrbit.w * (1.0 + iLook.y * 1.8) * 1.4;
        mv.xyz += ribbonOffset(mv, tv, aUV.y, width, energy);
        gl_Position = projectionMatrix * mv;
        vUV = aUV; vColor = iColor; vHaze = iLook.y; vHi = iLook.z; vSeed = iLook.w;
        vAlpha = iLook.x * energy;
        vLen = iOrbit.x * iOrbit.z;
      }`),
    fragmentShader: PIXEL ? PIXEL_ARC_FRAG : COMIC ? RIB_FRAG : `
      uniform float uTime; uniform vec3 uAmber;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;
      uniform float uCrisp; uniform float uWhite;
      ${NOISE_GLSL}
      ${BIRTH_GLSL}
      void main() {
        float v = vUV.y;
        float core = exp(-v * v * mix(34.0, 4.0, vHaze));
        float glow = exp(-v * v * 3.2) * 0.38;
        // At a rasterized tip the sine can dip below zero. A fractional power would poison bloom.
        float ends = pow(max(0.0, sin(3.14159265 * vUV.x)), mix(0.9, 1.8, vHaze));
        float n = qmNoise(vec3(vUV.x * vLen * 2.2 + vSeed * 17.0, v * 1.3, uTime * 0.22 + vSeed));
        float aurora = mix(0.55 + 0.75 * n, 1.0, vHaze * 0.7);
        aurora = mix(aurora, 0.92 + 0.12 * n, uCrisp);
        float flow = pow(fract(vUV.x * 1.6 - uTime * 0.11 + vSeed), 7.0);
        float pulse = step(0.5, vHi) * (1.0 - step(1.5, vHi)) * pow(fract(vUV.x - uTime * 0.55), 16.0) * 3.0;
        float flare;
        float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
        float a = vAlpha * ends * (drawn * ((core + glow) * aurora + core * (flow * 0.8 + pulse)) + core * flare);
        vec3 c = mix(vColor, uAmber, step(0.5, vHi) * 0.45 + step(1.5, vHi) * 0.4);
        c += vec3(core * core * uWhite); // a hint of white only (0.06), so an arc keeps its planet's hue
        gl_FragColor = vec4(c * a, a);
      }`,
    transparent: true, depthWrite: PIXEL, blending: COMIC || PIXEL ? THREE.NormalBlending : THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 2;
  const offFrame = trackPxScale(stage, uniforms);

  const params = new Array(capacity);
  let count = 0;
  let written = 0; // slots written since the last upload
  const attrs = [iCenter, iAxisX, iAxisY, iOrbit, iLook, iColor, iBirth];
  if (iOwn) { attrs.push(iOwn); }
  const tmp = new THREE.Vector3();

  function pointOn(i, u, out = new THREE.Vector3()) {
    const p = params[i];
    const th = p.orbit.theta0 + u * p.orbit.sweep;
    return out.copy(p.center)
      .addScaledVector(p.orbit.axisX, Math.cos(th) * p.orbit.radius)
      .addScaledVector(p.orbit.axisY, Math.sin(th) * p.orbit.radius);
  }

  const screen = {};
  const field = {
    object: mesh,
    pickedU: 0.5,
    set(i, { center, orbit, look, color, highlight = 0, id = null, birth = -1e6 }) {
      const p = params[i] || (params[i] = { center: new THREE.Vector3(), seedOf: undefined, seed: 0 });
      if (p.seedOf !== (id || i)) { p.seedOf = id || i; p.seed = hash01(String(id || i), 9); } // hashed once per memory in this slot
      p.center.copy(center); p.orbit = orbit; p.look = look; p.id = id;
      iBirth.setX(i, birth);
      iCenter.setXYZ(i, center.x, center.y, center.z);
      iAxisX.setXYZ(i, orbit.axisX.x, orbit.axisX.y, orbit.axisX.z);
      iAxisY.setXYZ(i, orbit.axisY.x, orbit.axisY.y, orbit.axisY.z);
      iOrbit.setXYZW(i, orbit.radius, orbit.theta0, orbit.sweep, look.width);
      iLook.setXYZW(i, look.brightness, look.haze, highlight, p.seed);
      iColor.setXYZ(i, color.r, color.g, color.b);
      if (iOwn) { iOwn.setX(i, look.own || 0); }
      if (i >= written) { written = i + 1; }
    },
    setCenter(i, center) {
      params[i].center.copy(center);
      iCenter.setXYZ(i, center.x, center.y, center.z);
      if (i >= written) { written = i + 1; }
    },
    setHighlight(i, highlight) { if (i >= 0 && i < count) { iLook.setZ(i, highlight); iLook.addUpdateRange(i * 4, 4); iLook.needsUpdate = true; } },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { written = uploadPrefix(attrs, Math.max(written, count)); },
    pointOn,
    idOf(i) { return params[i] ? params[i].id : null; },
    pick(x, y, tolPx = 7) {
      let best = -1;
      let bestD = Infinity;
      for (let i = 0; i < count; i++) {
        const p = params[i];
        if (!p) { continue; }
        let prev = null;
        const tol = tolPx + p.look.width * stage.pxPerUnit(p.center) * 0.5;
        for (let k = 0; k <= 12; k++) {
          stage.project(pointOn(i, k / 12, tmp), screen);
          if (prev && screen.visible) {
            const hit = distToSegment(x, y, prev.x, prev.y, screen.x, screen.y);
            if (hit.d < tol && hit.d < bestD) { bestD = hit.d; best = i; field.pickedU = (k - 1 + hit.k) / 12; }
          }
          prev = screen.visible ? { x: screen.x, y: screen.y } : null;
        }
      }
      return best;
    },
    dispose() { offFrame(); geo.dispose(); material.dispose(); },
  };
  return field;
}

/* Filament bonds: memories shared by two or more entities ----------------------------
   createFilamentField(stage, capacity) → field
   field.setBond(i, {ends: [Vector3, …], colors: [Color, …], look, highlight, id, junction, birth})
       ends    the planets' positions (2 or more); three or more branch through a junction
       colors  each planet's colour: each branch blends from its planet's colour into starlight
       look    filamentLook(); highlight as for arcs; id seeds the braid and is returned by pick
       birth     stage time it appeared: the filament draws itself out from its planets (default: always there)
       junction  optional Vector3: where the branches meet (default for three or more: their centroid
                 nudged by a hash of the id; two ends without one make a single curve). The Web view passes one per anchor set so they bundle
   field.setCount(n) · commit() · pick(x, y, tol) → bond index or -1 (field.pickedPoint is where)
   field.junctionOf(i) → Vector3 | null · field.midpointOf(i, out) · field.idOf(i) · dispose()
   Each branch is a quadratic Bezier whose control point is pushed sideways by a hash of the
   memory id, so the bonds between two planets braid into a bundle. The shader: a thin bright
   core inside a wide, grainy halo of stardust, a slow shimmer, light flowing along it, and the
   hover pulse. Junctions are drawn by the field itself as soft knots of light. */
export function createFilamentField(stage, capacity = 512) {
  const SEG = 48;
  const maxSegments = capacity * 3;
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex(stripIndex(SEG));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SEG + 1) * 2 * 3), 3));
  geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(SEG), 2));
  const attr = (name, size) => {
    const a = new THREE.InstancedBufferAttribute(new Float32Array(maxSegments * size), size);
    a.setUsage(THREE.DynamicDrawUsage);
    geo.setAttribute(name, a);
    return a;
  };
  const iP0 = attr("iP0", 3);
  const iP1 = attr("iP1", 3);
  const iP2 = attr("iP2", 3);
  const iColA = attr("iColA", 3);
  const iColB = attr("iColB", 3);
  const iLook = attr("iLook", 4); // width, brightness, haze, highlight
  const iEnds = attr("iEnds", 2); // fade at the start (planet), fade at the end (1 planet, 0 junction)
  const iSeed = attr("iSeed", 2); // seed, reach (1 full; below 1 a stub that fades out by that fraction)
  const iBirth = attr("iBirth", 1); // materialize shimmer, as for arcs
  iBirth.array.fill(-1e6);
  geo.instanceCount = 0;

  const uniforms = ribbonUniforms(stage, { maxPx: 26, nearFade: 3.0 });
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec2 aUV;
      attribute vec3 iP0; attribute vec3 iP1; attribute vec3 iP2;
      attribute vec3 iColA; attribute vec3 iColB; attribute vec4 iLook; attribute vec2 iEnds;
      attribute vec2 iSeed; attribute float iBirth;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying vec2 vEnds; varying float vBirth;
      varying float vReach;
      ${RIBBON_GLSL}
      void main() {
        vBirth = iBirth;
        float t = aUV.x; float s = 1.0 - t;
        vec3 p = s * s * iP0 + 2.0 * s * t * iP1 + t * t * iP2;
        vec3 tangent = 2.0 * s * (iP1 - iP0) + 2.0 * t * (iP2 - iP1);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        vec3 tv = normalize((modelViewMatrix * vec4(tangent, 0.0)).xyz);
        float energy;
        // Tapered like a tidal bridge: widest at its planets, waisted between them; a branch
        // narrows into its junction.
        float taper = iEnds.y > 0.5 ? 0.5 + 0.5 * pow(abs(2.0 * t - 1.0), 1.4) : 1.0 - 0.45 * t;
        float width = iLook.x * (5.0 + iLook.z * 2.0) * taper;
        mv.xyz += ribbonOffset(mv, tv, aUV.y, width, energy);
        gl_Position = projectionMatrix * mv;
        vUV = aUV; vHaze = iLook.z; vHi = iLook.w; vSeed = iSeed.x; vReach = iSeed.y; vEnds = iEnds;
        vColor = mix(iColA, iColB, smoothstep(0.0, 1.0, t));
        vAlpha = iLook.y * energy;
        vLen = length(iP2 - iP0);
      }`,
    fragmentShader: `
      uniform float uTime; uniform vec3 uAmber;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying vec2 vEnds; varying float vBirth;
      varying float vReach;
      ${NOISE_GLSL}
      ${BIRTH_GLSL}
      float hash2(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
      void main() {
        float v = vUV.y;
        float along = vUV.x * vLen;
        // Stardust, not a wire: a dim, broken core of fine grains inside a clumpy halo of specks.
        float grain = qmNoise(vec3(along * 3.2 - uTime * 0.25 + vSeed * 9.0, v * 3.0, vSeed));
        float core = exp(-v * v * mix(60.0, 14.0, vHaze)) * (0.35 + 0.95 * grain * grain);
        float dust = exp(-v * v * 2.4);
        vec2 cellUV = vec2(along * 18.0 - uTime * 0.35, v * 7.0 + vSeed * 13.0);
        vec2 inCell = fract(cellUV) - 0.5;   // a soft dot per cell, so specks never read as squares up close
        float speck = smoothstep(0.86, 1.0, hash2(floor(cellUV) + vSeed)) * exp(-dot(inCell, inCell) * 16.0);
        float cloud = qmNoise(vec3(along * 0.7 + vSeed * 7.0, v * 2.0, uTime * 0.1));
        float clump = smoothstep(0.25, 0.85, cloud);
        float startFade = mix(1.0, smoothstep(0.0, 0.12, vUV.x), vEnds.x);
        float endFade = mix(1.0, smoothstep(1.0, 0.88, vUV.x), vEnds.y);
        // Into a junction the core dissolves first, so branches meet in a soft knot, never a corner.
        float knotFade = mix(smoothstep(1.0, 0.78, vUV.x), 1.0, vEnds.y);
        float stub = vReach > 0.999 ? 1.0 : 1.0 - smoothstep(vReach * 0.35, vReach, vUV.x);
        float flow = pow(fract(along * 0.12 - uTime * 0.09 + vSeed), 9.0);
        float pulse = step(0.5, vHi) * (1.0 - step(1.5, vHi)) * pow(fract(vUV.x - uTime * 0.5), 14.0) * 3.5;
        float flare;
        float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
        float a = vAlpha * startFade * endFade * stub *
          (drawn * (core * knotFade * (0.6 + flow * 1.1 + pulse) + dust * (0.05 + 0.22 * clump + 0.85 * speck)) + core * flare);
        vec3 c = mix(vColor, uAmber, step(0.5, vHi) * 0.45 + step(1.5, vHi) * 0.4);
        c += vec3(core * 0.2);
        gl_FragColor = vec4(c * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 1;
  const group = new THREE.Group();
  group.add(mesh);
  const knots = createSpriteField(stage, capacity, { renderOrder: 1 });
  group.add(knots.object);
  const offFrame = trackPxScale(stage, uniforms);

  const bonds = new Array(capacity);
  let count = 0;
  let segCount = 0;
  const paper = new THREE.Color(PALETTE.paper);

  function bendFor(a, b, id, k, bow) {
    const mid = a.clone().add(b).multiplyScalar(0.5);
    const axis = b.clone().sub(a);
    const len = axis.length() || 1;
    axis.normalize();
    const ref = Math.abs(axis.y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
    const u = new THREE.Vector3().crossVectors(axis, ref).normalize();
    const w = new THREE.Vector3().crossVectors(axis, u).normalize();
    const angle = 2 * Math.PI * hash01(String(id), 21 + k);
    const amount = len * (0.04 + 0.12 * hash01(String(id), 31 + k)) * bow;
    return mid.addScaledVector(u, Math.cos(angle) * amount).addScaledVector(w, Math.sin(angle) * amount);
  }

  function rebuild() {
    segCount = 0;
    let knotCount = 0;
    for (let i = 0; i < count; i++) {
      const b = bonds[i];
      if (!b) { continue; }
      b.segments = [];
      const push = (p0, p1, p2, colA, colB, endsA, endsB) => {
        const j = segCount++;
        iP0.setXYZ(j, p0.x, p0.y, p0.z);
        iP1.setXYZ(j, p1.x, p1.y, p1.z);
        iP2.setXYZ(j, p2.x, p2.y, p2.z);
        iColA.setXYZ(j, colA.r, colA.g, colA.b);
        iColB.setXYZ(j, colB.r, colB.g, colB.b);
        iLook.setXYZW(j, b.look.width, b.look.brightness, b.look.haze, b.highlight);
        iEnds.setXY(j, endsA, endsB);
        iSeed.setXY(j, hash01(String(b.id), 41 + (j % 7)), b.look.reach ?? 1);
        iBirth.setX(j, b.birth);
        b.segments.push([p0, p1, p2]);
      };
      if (b.ends.length === 2 && !b.junctionAt) {
        const [a, c] = b.ends;
        push(a, bendFor(a, c, b.id, 0, b.look.bow || 1), c,
          b.colors[0].clone().lerp(paper, 0.3), b.colors[1].clone().lerp(paper, 0.3), 1, 1);
        b.junction = null;
      } else {
        const j = new THREE.Vector3();
        b.ends.forEach((p) => j.add(p));
        j.multiplyScalar(1 / b.ends.length);
        const spread = b.ends.reduce((m, p) => Math.max(m, p.distanceTo(j)), 0);
        if (b.junctionAt) {
          j.copy(b.junctionAt);
        } else {
          j.add(new THREE.Vector3(hash01(String(b.id), 51) - 0.5, hash01(String(b.id), 52) - 0.5,
            hash01(String(b.id), 53) - 0.5).multiplyScalar(spread * 0.25));
        }
        b.ends.forEach((p, k) => {
          push(p, bendFor(p, j, b.id, k + 1, (b.look.bow || 1) * 0.7), j,
            b.colors[k].clone().lerp(paper, 0.3), paper.clone(), 1, 0);
        });
        b.junction = j;
        knots.set(knotCount, {
          position: j, size: 0.55 + b.look.width * 7, alpha: (0.14 + 0.3 * b.look.brightness) * (b.look.reach ?? 1),
          color: b.highlight === 2 ? new THREE.Color(PALETTE.amber) : paper,
        });
        knotCount += 1;
      }
    }
    geo.instanceCount = segCount;
    [iP0, iP1, iP2, iColA, iColB, iLook, iEnds, iSeed, iBirth].forEach((a) => { a.needsUpdate = true; });
    knots.setCount(knotCount);
    knots.commit();
  }

  const tmp = new THREE.Vector3();
  const screen = {};
  function bezier(seg, t, out) {
    const s = 1 - t;
    return out.set(0, 0, 0).addScaledVector(seg[0], s * s).addScaledVector(seg[1], 2 * s * t).addScaledVector(seg[2], t * t);
  }

  const field = {
    object: group,
    pickedPoint: new THREE.Vector3(),
    setBond(i, { ends, colors, look, highlight = 0, id = null, junction = null, birth = -1e6 }) {
      bonds[i] = { ends: ends.map((p) => p.clone()), colors, look, highlight, id, junctionAt: junction ? junction.clone() : null, birth };
    },
    setHighlight(i, highlight) { if (bonds[i]) { bonds[i].highlight = highlight; } },
    setCount(n) { count = Math.min(n, capacity); },
    get count() { return count; },
    commit: rebuild,
    idOf(i) { return bonds[i] ? bonds[i].id : null; },
    junctionOf(i) { return bonds[i] ? bonds[i].junction : null; },
    midpointOf(i, out = new THREE.Vector3()) {
      const b = bonds[i];
      if (!b || !b.segments) { return out.set(0, 0, 0); }
      return b.junction ? out.copy(b.junction) : bezier(b.segments[0], 0.5, out);
    },
    pick(x, y, tolPx = 7) {
      let best = -1;
      let bestD = Infinity;
      for (let i = 0; i < count; i++) {
        const b = bonds[i];
        if (!b || !b.segments) { continue; }
        for (const seg of b.segments) {
          const tol = tolPx + Math.min(10, b.look.width * stage.pxPerUnit(seg[1]) * 0.6);
          const r = b.look.reach ?? 1;
          const reach = r >= 0.999 ? 0.94 : Math.max(0.12, r * 0.7);
          let prev = null;
          for (let k = 1; k <= 14; k++) { // skip t = 0: inside the planet; a stub only as far as it is drawn
            const t = 0.06 + (k / 14) * (reach - 0.06);
            stage.project(bezier(seg, t, tmp), screen);
            if (prev && screen.visible) {
              const hit = distToSegment(x, y, prev.x, prev.y, screen.x, screen.y);
              if (hit.d < tol && hit.d < bestD) {
                bestD = hit.d; best = i;
                bezier(seg, t - (1 - hit.k) * ((reach - 0.06) / 14), field.pickedPoint);
              }
            }
            prev = screen.visible ? { x: screen.x, y: screen.y } : null;
          }
        }
      }
      return best;
    },
    dispose() { offFrame(); geo.dispose(); material.dispose(); knots.dispose(); },
  };
  return field;
}

/* Sprite field: soft camera-facing glows (junction knots, the nebula level of detail) ---
   createSpriteField(stage, capacity, {texture, renderOrder}) → field
   field.set(i, {position, size, color, alpha, rotation}) · setAlpha(i, a) · setCount(n) · commit() · dispose() */
export function createSpriteField(stage, capacity = 128, { texture = glowTexture(), renderOrder = 0 } = {}) {
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex([0, 1, 2, 0, 2, 3]);
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
  const attr = (name, size) => {
    const a = new THREE.InstancedBufferAttribute(new Float32Array(capacity * size), size);
    a.setUsage(THREE.DynamicDrawUsage);
    geo.setAttribute(name, a);
    return a;
  };
  const iPos = attr("iPos", 3);
  const iColor = attr("iColor", 3);
  const iMisc = attr("iMisc", 3); // size, alpha, rotation
  geo.instanceCount = 0;
  const material = new THREE.ShaderMaterial({
    uniforms: { uMap: { value: texture } },
    vertexShader: `
      attribute vec3 iPos; attribute vec3 iColor; attribute vec3 iMisc;
      varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() {
        float c = cos(iMisc.z); float s = sin(iMisc.z);
        vec2 corner = vec2(c * position.x - s * position.y, s * position.x + c * position.y);
        vec4 mv = modelViewMatrix * vec4(iPos, 1.0);
        mv.xy += corner * iMisc.x;
        gl_Position = projectionMatrix * mv;
        vUv = position.xy * 0.5 + 0.5; vColor = iColor;
        vAlpha = iMisc.y;
      }`,
    fragmentShader: `
      uniform sampler2D uMap;
      varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() {
        float a = texture2D(uMap, vUv).a * vAlpha;
        gl_FragColor = vec4(vColor * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = renderOrder;
  let count = 0;
  return {
    object: mesh,
    set(i, { position, size = 1, color = new THREE.Color(PALETTE.paper), alpha = 1, rotation = 0 }) {
      iPos.setXYZ(i, position.x, position.y, position.z);
      iColor.setXYZ(i, color.r, color.g, color.b);
      iMisc.setXYZ(i, size, alpha, rotation);
    },
    setAlpha(i, alpha) { iMisc.setY(i, alpha); iMisc.needsUpdate = true; },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { [iPos, iColor, iMisc].forEach((a) => { a.needsUpdate = true; }); },
    dispose() { geo.dispose(); material.dispose(); },
  };
}

/* Nebula level of detail: how much of a ring system should read as a nebula, from its outer
   radius on screen in px. 0 = all arcs, 1 = all glow. */
export function nebulaMix(pxRadius, near = 14, far = 60) {
  return 1 - THREE.MathUtils.smoothstep(pxRadius, near, far);
}

/* Comet trace: an entity's path through time ------------------------------------------
   createTrace(stage, {points, color, width, particles}) → trace
     points   Vector3[] along the entity's worldline, oldest first (≥ 2)
   trace.setPath(points) · trace.setHead(u) (0..1, where "now" is; nothing is drawn ahead of it)
   trace.pointAt(u, out) (put the planet at pointAt(head)) · setTail(u) (tail length, default 0.6)
   trace.setColor(c) · setWidth(w) · setEmphasis(0..1) · object · dispose()
   The shader: a tapered tail fading into the past, light pulses flowing forward toward the
   head, a bright head; particles are shed behind the head and drift away as they fade. */
export function createTrace(stage, { points, color = PALETTE.inkLight, width = 0.22, particles = 220 } = {}) {
  const uniforms = {
    ...ribbonUniforms(stage),
    uColor: { value: new THREE.Color(color) },
    uHead: { value: 1 },
    uTail: { value: 0.6 },
    uWidth: { value: width },
    uEmphasis: { value: 0 },
  };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec3 aTangent; attribute float aU; attribute float aSide; attribute float aLen;
      uniform float uHead; uniform float uTail; uniform float uWidth;
      varying float vU; varying float vSide; varying float vEnergy; varying float vTail; varying float vLen;
      ${RIBBON_GLSL}
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vec3 tv = normalize((modelViewMatrix * vec4(aTangent, 0.0)).xyz);
        float behind = uHead - aU;
        float tail = clamp(1.0 - behind / max(uTail, 1e-3), 0.0, 1.0);
        float w = uWidth * (0.12 + 0.88 * pow(tail, 2.2)) * (1.0 + 2.5 * exp(-max(behind, 0.0) * 260.0));
        float energy;
        mv.xyz += ribbonOffset(mv, tv, aSide, w, energy);
        gl_Position = projectionMatrix * mv;
        vU = aU; vSide = aSide; vEnergy = energy; vTail = tail; vLen = aLen;
      }`,
    fragmentShader: `
      uniform float uTime; uniform float uHead; uniform vec3 uColor; uniform vec3 uAmber; uniform float uEmphasis;
      varying float vU; varying float vSide; varying float vEnergy; varying float vTail; varying float vLen;
      void main() {
        if (vU > uHead + 0.0015) { discard; }
        float behind = max(uHead - vU, 0.0);
        float core = exp(-vSide * vSide * 7.0);
        float halo = exp(-vSide * vSide * 1.8) * 0.25;
        float pulse = pow(fract(vLen * 0.35 - uTime * 0.6), 12.0);
        float streak = pow(fract(vLen * 0.09 - uTime * 0.21 + 0.37), 30.0) * 1.2;
        float head = exp(-behind * 140.0) * 2.4;
        float base = 0.04 + 0.55 * pow(max(0.0, vTail), 2.4);
        float a = ((base + (pulse + streak) * (0.15 + 0.85 * vTail)) * (core + halo) + head * core) * vEnergy;
        vec3 c = mix(uColor, vec3(1.0, 0.97, 0.92), clamp(0.25 + 0.5 * pulse + head * 0.3, 0.0, 1.0)) + uAmber * uEmphasis * 0.6;
        gl_FragColor = vec4(c * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(new THREE.BufferGeometry(), material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 0;
  const group = new THREE.Group();
  group.add(mesh);

  // Shed particles: positions computed on the CPU each frame (a few hundred).
  const pGeo = new THREE.BufferGeometry();
  const pPos = new Float32Array(particles * 3);
  const pData = new Float32Array(particles * 2); // age, size
  pGeo.setAttribute("position", new THREE.BufferAttribute(pPos, 3).setUsage(THREE.DynamicDrawUsage));
  pGeo.setAttribute("aData", new THREE.BufferAttribute(pData, 2).setUsage(THREE.DynamicDrawUsage));
  const seeds = Array.from({ length: particles }, (_, i) => [hash01("p" + i, 1), hash01("p" + i, 2), hash01("p" + i, 3), hash01("p" + i, 4)]);
  const pMat = new THREE.ShaderMaterial({
    uniforms: { uColor: uniforms.uColor, uDpr: { value: 1 } },
    vertexShader: `
      attribute vec2 aData; uniform float uDpr; varying float vA;
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_Position = projectionMatrix * mv;
        float age = aData.x;
        vA = pow(1.0 - age, 2.0);
        gl_PointSize = clamp(aData.y * uDpr * 60.0 / max(-mv.z, 0.5), 1.0, 5.0 * uDpr);
      }`,
    fragmentShader: `
      uniform vec3 uColor; varying float vA;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float a = exp(-dot(d, d) * 14.0) * vA;
        gl_FragColor = vec4(mix(uColor, vec3(1.0), 0.5) * a * 1.4, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const shed = new THREE.Points(pGeo, pMat);
  shed.frustumCulled = false;
  group.add(shed);
  let shedCount = particles;
  const offQ = stage.onQuality((q) => { shedCount = Math.round(particles * Math.max(0.4, q.particles)); pGeo.setDrawRange(0, shedCount); });

  const offFrame = trackPxScale(stage, uniforms);
  let curve = null;
  let samples = [];
  let head = 1;
  const tmp = new THREE.Vector3();
  const offShed = stage.onFrame(() => {
    pMat.uniforms.uDpr.value = stage.renderer.getPixelRatio();
    if (!samples.length) { return; }
    const time = stage.uniforms.uTime.value;
    const n = samples.length - 1;
    for (let i = 0; i < shedCount; i++) {
      const s = seeds[i];
      const age = (s[0] + time * (0.08 + 0.06 * s[1])) % 1;
      const u = Math.max(0, head - age * 0.035 - s[2] * 0.004);
      const p = samples[Math.min(n, Math.round(u * n))];
      const spread = age * age * 0.9 * (0.4 + s[3]);
      tmp.set(Math.sin(s[1] * 40), Math.cos(s[2] * 40), Math.sin(s[3] * 40)).normalize().multiplyScalar(spread);
      pPos[i * 3] = p.x + tmp.x;
      pPos[i * 3 + 1] = p.y + tmp.y;
      pPos[i * 3 + 2] = p.z + tmp.z;
      pData[i * 2] = age;
      pData[i * 2 + 1] = 0.04 + 0.05 * s[3];
    }
    pGeo.attributes.position.needsUpdate = true;
    pGeo.attributes.aData.needsUpdate = true;
  });

  function setPath(pts) {
    curve = new THREE.CatmullRomCurve3(pts, false, "centripetal");
    const n = Math.max(64, Math.min(1600, pts.length * 10));
    samples = curve.getSpacedPoints(n);
    const total = curve.getLength();
    const pos = new Float32Array((n + 1) * 2 * 3);
    const tan = new Float32Array((n + 1) * 2 * 3);
    const u = new Float32Array((n + 1) * 2);
    const len = new Float32Array((n + 1) * 2);
    const side = new Float32Array((n + 1) * 2);
    for (let i = 0; i <= n; i++) {
      const p = samples[i];
      const t = curve.getTangentAt(i / n);
      for (let k = 0; k < 2; k++) {
        const j = i * 2 + k;
        pos.set([p.x, p.y, p.z], j * 3);
        tan.set([t.x, t.y, t.z], j * 3);
        u[j] = i / n;
        len[j] = (i / n) * total;
        side[j] = k === 0 ? -1 : 1;
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setAttribute("aTangent", new THREE.BufferAttribute(tan, 3));
    geo.setAttribute("aU", new THREE.BufferAttribute(u, 1));
    geo.setAttribute("aLen", new THREE.BufferAttribute(len, 1));
    geo.setAttribute("aSide", new THREE.BufferAttribute(side, 1));
    geo.setIndex(stripIndex(n));
    mesh.geometry.dispose();
    mesh.geometry = geo;
  }
  if (points) { setPath(points); }

  return {
    object: group,
    setPath,
    setHead(u) { head = u; uniforms.uHead.value = u; },
    setTail(u) { uniforms.uTail.value = u; },
    setColor(c) { uniforms.uColor.value.set(c); },
    setWidth(w) { uniforms.uWidth.value = w; },
    setEmphasis(e) { uniforms.uEmphasis.value = e; },
    setParticles(on) { shed.visible = Boolean(on); },
    pointAt(u, out = new THREE.Vector3()) { return curve ? out.copy(curve.getPointAt(Math.max(0, Math.min(1, u)))) : out; },
    dispose() { offFrame(); offQ(); offShed(); mesh.geometry.dispose(); material.dispose(); pGeo.dispose(); pMat.dispose(); },
  };
}

/* Galactic light stream: time flowing -----------------------------------------------
   createLightStream(stage, {from, to, radius, count, flatten, speed}) → stream
   A broad, softly twisting band of GPU particles drifting from `from` (the past) to `to` (the
   future) along the time axis, denser and whiter at the core, teal at the edges, their size
   and brightness faded by depth. stream.object · setSpeed(v) · setOpacity(a) · dispose()
   The flow follows stage.uniforms.uTime (frozen under reduced motion); the quality tier sets
   how many particles are drawn. */
export function createLightStream(stage, { from, to, radius = 6, count = 12000, flatten = 0.32, speed = 0.01, seed = 5 } = {}) {
  const axis = to.clone().sub(from);
  const ref = Math.abs(axis.clone().normalize().y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
  const u = new THREE.Vector3().crossVectors(axis, ref).normalize();
  const w = new THREE.Vector3().crossVectors(axis, u).normalize();
  let s = seed;
  const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  const aSeed = new Float32Array(count * 4);
  for (let i = 0; i < count; i++) {
    const r = Math.pow(rnd(), 1.6);
    aSeed.set([rnd(), r, rnd() * Math.PI * 2, 0.35 + Math.pow(rnd(), 5) * 2.2], i * 4);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geo.setAttribute("aSeed", new THREE.BufferAttribute(aSeed, 4));
  const uniforms = {
    uTime: stage.uniforms.uTime,
    uFrom: { value: from.clone() }, uAxis: { value: axis.clone() },
    uU: { value: u }, uW: { value: w },
    uRadius: { value: radius }, uFlatten: { value: flatten }, uSpeed: { value: speed },
    uOpacity: { value: 1 },
    uCore: { value: new THREE.Color(PALETTE.paper) },
    uEdge: { value: new THREE.Color(PALETTE.ink).lerp(new THREE.Color(PALETTE.inkLight), 0.55) },
    uWarm: { value: new THREE.Color(PALETTE.amberSoft) },
    uDpr: { value: 1 },
  };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec4 aSeed;
      uniform float uTime; uniform vec3 uFrom; uniform vec3 uAxis; uniform vec3 uU; uniform vec3 uW;
      uniform float uRadius; uniform float uFlatten; uniform float uSpeed; uniform float uDpr;
      uniform vec3 uCore; uniform vec3 uEdge; uniform vec3 uWarm;
      varying vec3 vColor; varying float vAlpha;
      void main() {
        float s = fract(aSeed.x + uTime * uSpeed * (0.6 + 0.8 * (1.0 - aSeed.y)));
        float twist = aSeed.z + s * 7.0;
        float r = aSeed.y * uRadius * (0.8 + 0.2 * sin(s * 23.0 + aSeed.z * 3.0));
        vec3 p = uFrom + uAxis * s + (uU * cos(twist) + uW * sin(twist) * uFlatten) * r;
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        float depth = max(-mv.z, 0.5);
        gl_PointSize = clamp(aSeed.w * uDpr * 24.0 / depth, 0.8, 3.2 * uDpr);
        float near = smoothstep(1.5, 6.0, depth);           // fade particles that pass the lens
        vColor = mix(uCore, uEdge, smoothstep(0.0, 0.75, aSeed.y));
        vColor = mix(vColor, uWarm, step(0.985, fract(aSeed.z * 13.7)) * 0.6);
        vAlpha = smoothstep(0.0, 0.07, s) * smoothstep(1.0, 0.93, s) * (0.14 + 0.5 * (1.0 - aSeed.y)) * near;
      }`,
    fragmentShader: `
      uniform float uOpacity; varying vec3 vColor; varying float vAlpha;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float a = exp(-dot(d, d) * 16.0) * vAlpha * uOpacity;
        gl_FragColor = vec4(vColor * a * 1.5, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, material);
  points.frustumCulled = false;
  points.renderOrder = -1;
  const offF = stage.onFrame(() => { uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  const offQ = stage.onQuality((q) => geo.setDrawRange(0, Math.round(count * q.particles)));
  return {
    object: points,
    setSpeed(v) { uniforms.uSpeed.value = v; },
    setOpacity(a) { uniforms.uOpacity.value = a; },
    dispose() { offF(); offQ(); geo.dispose(); material.dispose(); },
  };
}

/* Labels: DOM text pinned to world points -------------------------------------------
   createLabelLayer(container) → labels
   labels.set(id, {text, sub, position, priority, kind, dot})  kind: "planet" | "focus" | "time" | …
   labels.remove(id) · clear() · update(stage) (every frame: project, hide what is behind the
   camera, off screen or overlapping a label of higher priority) · dispose()
   De-overlap at every zoom, by priority: a label that collides first drops its sub line
   ("12 shared memories"); if it still collides it is culled, and a body label (dot: true, the
   default for planet kinds) leaves a small dot marker where its name would be, so a culled
   planet is never silently nameless (the hover HUD names it). Labels also keep clear of the
   page's panels marked data-label-avoid (the view caption, the telemetry, the gesture hint):
   their boxes are re-measured twice a second, not every frame. The placed boxes are shared
   with the HUDs of the same container (labelBoxes), which put their own label in the
   emptiest place. */
const LABEL_BOXES = new WeakMap(); // container → {boxes, n}
export function labelBoxes(container) { return LABEL_BOXES.get(container) || null; }
const DOT_KINDS = new Set(["planet", "focus", "upartner"]);
export function createLabelLayer(container) {
  const layer = document.createElement("div");
  layer.className = "label-layer";
  layer.setAttribute("aria-hidden", "true");
  container.appendChild(layer);
  const items = new Map();
  const screen = {};
  const altScreen = {};
  let order = [];
  let dirty = false;
  const boxes = [];
  const shared = labelBoxes(container) || { boxes, n: 0, huds: [] };
  shared.boxes = boxes; shared.n = 0;
  LABEL_BOXES.set(container, shared);
  const avoid = [];
  let avoidN = 0;
  let avoidAge = 1e9;
  function measureAvoid() {
    avoidN = 0;
    const base = layer.getBoundingClientRect();
    const root = layer.closest("main") || document;
    [...root.querySelectorAll("[data-label-avoid]"), ...phonePanels(root)].forEach((node) => {
      if (!node.offsetWidth) { return; } // hidden (another view's panel)
      if (getComputedStyle(node).opacity === "0") { return; } // faded out (the gesture hint once dismissed)
      const r = node.getBoundingClientRect();
      if (!r.width || !r.height) { return; }
      if (!avoid[avoidN]) { avoid[avoidN] = { x: 0, y: 0, w: 0, h: 0 }; }
      const a = avoid[avoidN];
      a.x = r.left - base.left; a.y = r.top - base.top; a.w = r.width; a.h = r.height;
      avoidN += 1;
    });
  }

  // `hue` (a CSS colour) puts a small swatch of the entity's identity hue before
  // the name; `mark` ({color, text}) a picked planet's numbered badge; `anchor: "right"` puts a
  // memory snippet to the right of its point; `handlers` ({enter, leave, click}) make the label
  // answer the pointer itself (snippets). `anchor: "column"` aligns right of the point
  // without flipping. `anchor: "above"` puts the label's
  // bottom at its point; `alt` (a world point) is a second place to try (the other side of the
  // body) before a label is cut to its name or a dot, and the sides of the default point are
  // tried after that, so a label that matters (a shown bundle's end) keeps its name. `along` (a live
  // world point): where its own place is taken, the label slides from there toward this point, to the first
  // clear place, before it tries the others. `fits(x, y, w, h, where)`: whether a clear place may take it
  // (where: "own", "side", "along", "alt" or "lane"). The "lane" anchor keeps a fixed offset
  // beside a moving figure. For that anchor, `along` marks the road end the name must clear.
  // `quiet` fades it (its size and place are kept).
  function set(id, { text, sub = "", position, priority = 0, kind = "planet", dot = DOT_KINDS.has(kind), hue = "", mark = null, anchor = "below", altAnchor = null, handlers = null, alt = null, live = false, strong = false, along = null, fits = null, quiet = false, body = null }) {
    let item = items.get(id);
    const made = !item;
    if (!item) {
      const el = document.createElement("div");
      const main = document.createElement("span");
      main.className = "label-main";
      const swatch = document.createElement("span");
      swatch.className = "label-hue";
      swatch.hidden = true;
      const badge = document.createElement("span");
      badge.className = "label-mark";
      badge.hidden = true;
      const textNode = document.createTextNode("");
      main.append(swatch, badge, textNode);
      const small = document.createElement("span");
      small.className = "label-sub";
      const marker = document.createElement("span");
      marker.className = "label-dot";
      el.append(main, small, marker);
      layer.appendChild(el);
      item = {
        el, main, small, swatch, badge, textNode, hue: "", markKey: "", anchor: "below", handlers: null,
        w: 0, h: 0, wMain: 0, hMain: 0, x: NaN, y: NaN, shown: null, mode: "", position: new THREE.Vector3(),
        alt: new THREE.Vector3(), hasAlt: false,
      };
      el.addEventListener("pointerenter", () => { if (item.handlers && item.handlers.enter) { item.handlers.enter(); } });
      el.addEventListener("pointerleave", () => { if (item.handlers && item.handlers.leave) { item.handlers.leave(); } });
      el.addEventListener("click", (ev) => { if (item.handlers && item.handlers.click) { ev.stopPropagation(); item.handlers.click(); } });
      items.set(id, item);
      dirty = true;
    }
    if (item.kind !== kind) { item.el.className = "label label-" + kind; item.kind = kind; item.strong = undefined; item.quiet = false; item.w = 0; item.shown = null; item.mode = ""; item.handlers = undefined; } // className reset drops the state classes: re-apply
    if (made) { item.el.classList.add("is-hidden"); item.mode = "hidden"; } // it shows only once it has a place, so it never fades out from the layer's corner
    if (PIXEL && (kind === "planet" || kind === "focus") && !item.el.classList.contains("px-name")) { item.el.classList.add("px-name"); } // the pixel skin: a name plate
    if (ISLES && (kind === "unow" || String(kind).startsWith("upartner")) && !item.el.classList.contains("isl-name")) { item.el.classList.add("isl-name"); } // the Cloud Isles skin: a name plate
    if (item.strong !== strong) { item.strong = strong; item.el.classList.toggle("is-strong", strong); item.w = 0; } // the selected body's name, bolder
    if (item.text !== text) { item.textNode.nodeValue = text; item.text = text; item.w = 0; }
    if (item.hue !== hue) { item.hue = hue; item.swatch.hidden = !hue; item.swatch.style.backgroundColor = hue; item.w = 0; }
    const markKey = mark ? mark.color + mark.text : "";
    if (item.markKey !== markKey) {
      item.markKey = markKey;
      item.badge.hidden = !mark;
      item.badge.textContent = mark ? mark.text : "";
      item.badge.style.backgroundColor = mark ? mark.color : "";
      item.w = 0;
    }
    if (item.anchor !== anchor) { item.laneOffset = 0; }
    if (item.anchor !== anchor || priority > item.priority) { item.retryAt = 0; }
    item.anchor = anchor;
    item.altAnchor = altAnchor; // where the label goes at `alt` (default: the side opposite `anchor`)
    if (item.handlers !== handlers) { item.handlers = handlers; item.el.classList.toggle("is-action", Boolean(handlers)); }
    if (item.sub !== sub) { item.small.textContent = sub; item.sub = sub; item.w = 0; }
    item.dot = dot;
    item.position.copy(position);
    item.hasAlt = Boolean(alt);
    if (alt) { item.alt.copy(alt); }
    // live (3D lanes): the label follows these vectors as the caller moves them each frame
    item.livePos = live ? position : null;
    item.body = body;
    item.liveAlt = live && alt ? alt : null;
    item.along = along;
    item.fits = fits;
    if (Boolean(item.quiet) !== quiet) { item.quiet = quiet; item.el.classList.toggle("is-quiet", quiet); }
    if (item.priority !== priority) { item.priority = priority; dirty = true; }
  }

  // Bodies (setBodies: planets with .object.position and .radius): a snippet, which answers the
  // pointer, never sits on one, or it would catch the pointer meant for that planet.
  let bodies = null;
  const bodyBox = [];
  let bodyN = 0;
  function measureBodies(stage) {
    bodyN = 0;
    if (!bodies) { return; }
    const width = PIXEL ? stage.size().width : 0;
    for (const b of bodies) {
      if (!b || !b.object || !b.object.visible) { continue; }
      stage.project(b.object.position, screen);
      if (!screen.visible) { continue; }
      const ppu = b.radius * stage.pxPerUnit(b.object.position);
      const r = ISLES && b.top ? Math.max(6, 0.3 * b.top * stage.pxPerUnit(b.object.position)) : Math.max(6, ppu * 1.1); // (the Cloud Isles skin: the island under its figure)
      if (!bodyBox[bodyN]) { bodyBox[bodyN] = { x: 0, y: 0, r: 0, head: 0, half: 0 }; }
      bodyBox[bodyN].x = screen.x; bodyBox[bodyN].y = screen.y; bodyBox[bodyN].r = r;
      // the pixel skin: the body's character stands above it, head px tall (a name keeps off it too)
      // (the Cloud Isles skin: its low-poly figure, narrower)
      bodyBox[bodyN].head = PIXEL ? pixelHead(b.object.position, ppu, width, b.small) : ISLES && b.top ? b.top * stage.pxPerUnit(b.object.position) : 0;
      // half as wide as the hats and arms reach (the pixel skin's mini picture: as drawn, pixelBoxes, or
      // the names at the column's place, a step and this half past "now", would never be clear of it)
      const { head } = bodyBox[bodyN];
      bodyBox[bodyN].half = ISLES ? Math.max(4, head * 0.26) : PIXEL && head < 12 * pixelArt() ? 4 * pixelArt() : Math.max(10, head * 0.4);
      bodyN += 1;
    }
  }
  // Every Universe label kind keeps off the bodies (partners and the subject
  // too, not only snippets and months), and a crowded one tries its other sides first.
  const BODY_SHY = /^(snippet|utick|uyear|upartner|unow)/;
  function clearOfBodies(x, y, w, h) {
    for (let b = 0; b < bodyN; b += 1) {
      const o = bodyBox[b];
      const cx = Math.max(x, Math.min(o.x, x + w));
      const cy = Math.max(y, Math.min(o.y, y + h));
      if ((cx - o.x) * (cx - o.x) + (cy - o.y) * (cy - o.y) < o.r * o.r) { return false; }
      if (o.head) { // the character, from its feet to its head
        if (x < o.x + o.half && x + w > o.x - o.half && y < o.y && y + h > o.y - o.head) { return false; }
      }
    }
    return true;
  }
  const fits = (item, x, y, w, h, where) => !item.fits || item.fits(x, y, w, h, where);
  function free(x, y, w, h, placed, item) {
    if (x < 4 || x + w > layerW - 4 || y < 2 || y + h > layerH - 2) { return false; }
    if (item && BODY_SHY.test(item.kind) && !clearOfBodies(x, y, w, h)) { return false; } // snippets, and month labels (3D lanes)
    for (let b = 0; b < avoidN; b += 1) {
      const o = avoid[b];
      if (x < o.x + o.w + 4 && x + w + 4 > o.x && y < o.y + o.h + 2 && y + h + 2 > o.y) { return false; }
    }
    for (let b = 0; b < shared.huds.length; b += 1) { // a HUD label on screen: labels under it step aside
      const o = shared.huds[b];
      if (o.on && x < o.x + o.w + 4 && x + w + 4 > o.x && y < o.y + o.h + 2 && y + h + 2 > o.y) { return false; }
    }
    const air = item && item.anchor === "column" && layerW <= PHONE_ROWS ? 1 : 3; // (a narrow phone's column of names: a list, its lines close)
    for (let b = 0; b < placed; b += 1) {
      const o = boxes[b];
      if (x < o.x + o.w + 6 && x + w + 6 > o.x && y < o.y + o.h + air && y + h + air > o.y) { return false; }
    }
    return true;
  }
  function mark(item, mode) {
    if (mode === item.mode) { return; }
    item.el.classList.toggle("is-hidden", mode === "hidden");
    item.el.classList.toggle("no-sub", mode === "main");
    item.el.classList.toggle("is-dot", mode === "dot");
    item.mode = mode;
  }

  // No allocation per frame: the priority order is cached, boxes come from a pool, and a
  // label element is written only when its rounded position or visibility changes.
  let layerW = 1;
  let layerH = 1;
  const OPPOSITE = { above: "below", below: "above", left: "right", right: "left" };
  const laneOffsets = Array.from({ length: 15 }, (_, k) => 10 + 6 * k); // 10 to 94 CSS px from the feet
  const laneSides = laneOffsets.concat(laneOffsets.map((dx) => -dx));
  const TRIES = [[0, 0, ""], [0, 0, ""], [0, 0, ""]];
  const spot = { x: 0, y: 0 };
  // Labels whose text changed are measured together: each shown whole, every size read, then each
  // put back. Reading one label's size right after another's class changed would lay the page out
  // once per label (time scrubbing changes many counts in one frame).
  const toMeasure = [];
  let measured = 0; // how many times labels were measured: a caller that lays out by their widths looks again when it moves
  function measureChanged() {
    toMeasure.length = 0;
    for (const item of order) { if (!item.w || item.unsized) { toMeasure.push(item); } } // (the Cloud Isles plates: measured again once shown)
    if (!toMeasure.length) { return; }
    measured += 1;
    for (const item of toMeasure) { item.was = item.mode; if (item.was !== "full") { mark(item, "full"); } }
    for (const item of toMeasure) {
      item.w = item.el.offsetWidth || 80; item.h = item.el.offsetHeight || 18;
      item.unsized = ISLES && !item.el.offsetWidth; // a hidden view's plate has no size yet: the default holds until it shows
      item.wMain = Math.max(item.main.offsetWidth || 40, 8) ; item.hMain = item.main.offsetHeight || 16;
    }
    for (const item of toMeasure) { if (item.was !== "full") { mark(item, item.was || "hidden"); } }
  }
  function update(stage) {
    if (dirty) { order = Array.from(items.values()).sort((a, b) => b.priority - a.priority); dirty = false; }
    measureChanged();
    const { width, height } = stage.size();
    layerW = width; layerH = height;
    avoidAge += 1;
    if (avoidAge > 30) { measureAvoid(); avoidAge = 0; }
    measureBodies(stage);
    let placed = 0;
    for (let k = 0; k < order.length; k += 1) {
      const item = order[k];
      if (item.livePos) { item.position.copy(item.livePos); if (item.liveAlt) { item.alt.copy(item.liveAlt); } }
      stage.project(item.position, screen);
      const onScreen = screen.visible && screen.x > -40 && screen.x < width + 40 && screen.y > -20 && screen.y < height + 20;
      let mode = "hidden";
      let x = 0;
      let y = 0;
      let w = 0;
      let h = 0;
      if (item.anchor === "lane") {
        // A crowded road: stay level with the figure's feet, keeping the same
        // screen offset as it moves. Require extra clearance to enter a gap so
        // a rounding pixel cannot keep switching the plate off and on.
        const held = item.laneOffset;
        item.laneOffset = 0;
        if (onScreen && performance.now() >= item.retryAt) {
          // Sloping phone rows put the name at the end of the road, including
          // a held figure's rope. Keep the horizontal offset from the figure.
          if (item.along) { stage.project(item.along, altScreen); }
          y = Math.round((item.along ? altScreen.y : screen.y) - item.h / 2);
          const offsets = item.along ? laneOffsets : laneSides;
          // Once placed, never jump to another gap. After losing this one,
          // let the view move clear before trying again. Priority changes
          // (pointing at or picking a figure) cancel the wait in set().
          const pad = held ? 0 : 1;
          for (let i = 0; i < (held ? 1 : offsets.length); i++) {
            const offset = held || offsets[i];
            x = Math.round(screen.x + offset - (offset < 0 ? item.w : 0));
            if (item.along && (altScreen.depth <= 0 || x < Math.round(altScreen.x + 10))) { continue; }
            if (free(x - pad, y - pad, item.w + 2 * pad, item.h + 2 * pad, placed, item)
                && fits(item, x - pad, y - pad, item.w + 2 * pad, item.h + 2 * pad, "lane")) {
              item.laneOffset = offset;
              mode = "full"; w = item.w; h = item.h;
              break;
            }
          }
          if (held && !item.laneOffset) { item.retryAt = performance.now() + 150; }
        }
      } else if (onScreen) {
        if (!item.w || item.unsized) {
          // Measure with the sub line shown, then the name alone.
          measured += 1;
          const was = item.mode;
          if (was !== "full") { mark(item, "full"); }
          item.w = item.el.offsetWidth || 80; item.h = item.el.offsetHeight || 18;
          item.unsized = ISLES && !item.el.offsetWidth; // a hidden view's plate has no size yet: the default holds until it shows
          item.wMain = Math.max(item.main.offsetWidth || 40, 8) ; item.hMain = item.main.offsetHeight || 16;
          if (was !== "full") { mark(item, was || "hidden"); }
        }
        const right = item.anchor === "right"; // a snippet sits to the right of its memory
        const kindAnchor = item.anchor;
        // where a box of w × h goes for an anchor at (sx, sy): right / left of the point, above or below it
        const at = (sx, sy, anchor, w, h, o) => {
          if (anchor === "right" || anchor === "column") { o.x = Math.round(sx + 10); o.y = Math.round(sy - h / 2); }
          else if (anchor === "left") { o.x = Math.round(sx - 10 - w); o.y = Math.round(sy - h / 2); }
          else { o.x = Math.round(sx - w / 2); o.y = Math.round(anchor === "above" ? sy - h : sy); }
          return o;
        };
        // A label is shown whole or not at all: never cut by the edge of the view.
        at(screen.x, screen.y, kindAnchor, item.w, item.h, spot);
        x = spot.x; y = spot.y;
        // Keep the Pixel subject's whole plate beside its figure. Slide past a sleeve
        // along the road first, then up or down by at most one plate before trying the other side.
        if (PIXEL && item.kind === "unow") {
          const edge = width - item.w - 4;
          x = Math.max(4, Math.min(x, edge));
          for (let d = 0; d <= item.h; d += 4) {
            const side = x + (right ? d : -d);
            if (free(side, y, item.w, item.h, placed, item)) { x = side; break; }
            if (free(x, y + d, item.w, item.h, placed, item)) { y += d; break; }
            if (free(x, y - d, item.w, item.h, placed, item)) { y -= d; break; }
          }
        }
        if (right && x + item.w > width - 4) { x = Math.round(screen.x - 10 - item.w); } // no room on the right: flip left
        if (free(x, y, item.w, item.h, placed, item) && fits(item, x, y, item.w, item.h, "own")) { mode = "full"; w = item.w; h = item.h; }
        else if (right) { // a snippet whose right side is taken (a body, a label) tries its left side
          const xl = Math.round(screen.x - 10 - item.w);
          if (xl !== x && free(xl, y, item.w, item.h, placed, item) && fits(item, xl, y, item.w, item.h, "side")) { mode = "full"; x = xl; w = item.w; h = item.h; }
        } else if (item.sub) {
          at(screen.x, screen.y, kindAnchor, item.wMain, item.hMain, spot);
          if (free(spot.x, spot.y, item.wMain, item.hMain, placed, item)) { mode = "main"; x = spot.x; y = spot.y; w = item.wMain; h = item.hMain; }
        }
        if (mode === "hidden" && item.along) {
          stage.project(item.along, altScreen);
          for (let s = 1; s <= 12 && altScreen.depth > 0; s += 1) {
            at(screen.x + ((altScreen.x - screen.x) * s) / 12, screen.y + ((altScreen.y - screen.y) * s) / 12, kindAnchor, item.wMain, item.hMain, spot);
            if (free(spot.x, spot.y, item.wMain, item.hMain, placed, item) && fits(item, spot.x, spot.y, item.wMain, item.hMain, "along")) { mode = "main"; x = spot.x; y = spot.y; w = item.wMain; h = item.hMain; break; }
          }
        }
        if (mode === "hidden" && item.hasAlt) {
          const sx = screen.x;
          const sy = screen.y;
          stage.project(item.alt, altScreen);
          const flip = item.altAnchor || OPPOSITE[kindAnchor] || "below";
          const side = kindAnchor === "left" || kindAnchor === "right";
          const tries = TRIES;
          tries[0][0] = altScreen.x; tries[0][1] = altScreen.y; tries[0][2] = flip;
          tries[1][0] = sx; tries[1][1] = sy + (side ? 0 : 0); tries[1][2] = side ? "above" : "right";
          tries[2][0] = sx; tries[2][1] = sy; tries[2][2] = side ? "below" : "left";
          for (const [tx, ty, an] of tries) {
            at(tx, ty, an, item.wMain, item.hMain, spot);
            if (altScreen.visible && free(spot.x, spot.y, item.wMain, item.hMain, placed, item) && fits(item, spot.x, spot.y, item.wMain, item.hMain, "alt")) { mode = "main"; x = spot.x; y = spot.y; w = item.wMain; h = item.hMain; break; }
          }
        }
        if (mode === "hidden" && item.dot && x > -10 && x < width + 10) { mode = "dot"; }
      }
      if (mode === "full" || mode === "main") {
        // A name follows its body immediately. If it has to change sides, fade it
        // in at the clear spot without travelling across the intervening figures.
        if (item.body) {
          stage.project(item.body, altScreen);
          const dx = x + w / 2 - altScreen.x;
          const dy = y - altScreen.y;
          if (item.bw && Math.hypot(dx - item.dx, dy - item.dy) > 11) {
            item.el.animate([{ opacity: 0 }, {}], 160);
          }
          item.dx = dx; item.dy = dy;
        }
        if (!boxes[placed]) { boxes[placed] = { x: 0, y: 0, w: 0, h: 0 }; }
        const box = boxes[placed];
        box.x = x; box.y = y; box.w = w; box.h = h;
        placed += 1;
      }
      if (mode === "dot") { x = Math.round(screen.x - 2); y = Math.round(screen.y); }
      item.bx = x; item.by = y; item.bw = w; item.bh = h;
      if (mode !== "hidden" && (x !== item.x || y !== item.y)) { item.el.style.transform = `translate(${x}px, ${y}px)`; item.x = x; item.y = y; }
      mark(item, mode);
    }
    shared.n = placed;
  }

  return {
    element: layer,
    set,
    setBodies(list) { bodies = list; },
    // inspection (#debug=1): names shown over a character (the pixel skin), as the last update placed them
    figureHits() {
      let n = 0;
      for (const item of items.values()) {
        if ((item.mode !== "full" && item.mode !== "main") || !BODY_SHY.test(item.kind)) { continue; }
        const { bx: x, by: y, bw: w, bh: h } = item;
        for (let b = 0; b < bodyN; b += 1) {
          const o = bodyBox[b];
          if (o.head && x < o.x + o.half && x + w > o.x - o.half && y < o.y && y + h > o.y - o.head) { n += 1; }
        }
      }
      return n;
    },
    remove(id) { const item = items.get(id); if (item) { item.el.remove(); items.delete(id); dirty = true; } },
    has(id) { return items.has(id); },
    // the box a label took in the last update (null when hidden or a dot)
    boxOf(id) { const it = items.get(id); return it && (it.mode === "full" || it.mode === "main") ? { x: it.bx, y: it.by, w: it.bw, h: it.bh } : null; },
    // a label's measured size, sub line included (0 × 0 before it is first shown)
    sizeOf(id) { const it = items.get(id); return it ? { w: it.w || 0, h: it.h || 0 } : null; },
    // its measured width alone (0 before it is first shown), without an object per call
    widthOf(id) { const it = items.get(id); return it ? it.w || 0 : 0; },
    get measured() { return measured; },
    clear() { items.forEach((item) => item.el.remove()); items.clear(); dirty = true; },
    update,
    dispose() { layer.remove(); items.clear(); LABEL_BOXES.delete(container); },
  };
}

/* The free part of a view on a narrow phone, where the look switch stands in its own row above 2D / 3D and the
   time card (app.css, max-width: 520px) and the round assistant button over its right end: px of the view.
   phoneFrame(width, height) → {top, bottom, button: {x, y, end}} or null (a wider or a very low view). The controls join a
   view only once it is shown, after its first fit, so this says where they will stand instead of measuring them:
   their foot 10 px, the buttons 34, a gap of 6, the space for the card 68 and the look 34; then the button, 52 px wide,
   10 px from the side and 12 px above them. (One dragged elsewhere is the viewer's own choice; the names still keep
   off it, phonePanels.) */
export const PHONE_ROWS = 520;
export function phoneFrame(width, height) {
  if (width > PHONE_ROWS || height < 340) { return null; }
  const look = height - 152;
  return { top: 56, bottom: look - 4, button: { x: width - 66, y: look - 68, end: look - 12 } };
}
/* What the names keep off there besides the panels marked data-label-avoid: the look switch, wider than the
   controls that hold it, and the assistant's button, outside the view. */
export function phonePanels(root) {
  if (window.innerWidth > PHONE_ROWS) { return []; }
  return [root.querySelector(".u-look"), document.querySelector(".u-fab:not([hidden])")].filter((node) => node && node.offsetWidth);
}

/* HUD: sci-fi hover and selection feedback ----------------------------------------------
   createHud(container, {variant}) → hud      variant "hover" (paper-white) or "selection" (amber)
   hud.show({position, radius, meta, title, sub, avoid})
       position  world point: a planet's centre, field.pointOn(i, field.pickedU) for an arc,
                 or field.pickedPoint for a filament (copied; follow a moving body by calling
                 show() again or hud.track(vector) once with a vector you keep updating)
       radius    world radius of the body (0 for a point on an arc or filament)
       meta      short monospace line, e.g. "PLANET · PERSON" or "MEMORY · CURRENT · 0.78"
       title     the name or the statement (cut to two lines by CSS); sub: an optional line
   hud.track(vector3) · hud.hide() · hud.update(stage) (every frame) · hud.dispose()
   A thin four-corner reticle closes in around the body; a leader line runs from its corner
   to a monospace label. DOM elements, so they sit above the WebGL canvas and outside bloom:
   always crisp. Writes to the DOM only when a rounded value changes (no per-frame churn). */
export function createHud(container, { variant = "hover" } = {}) {
  const inset = { r: 0, b: 0, age: 1e9 };
  function measureInset() {
    inset.age = 0; inset.r = 0; inset.b = 0;
    const base = container.getBoundingClientRect();
    document.querySelectorAll("[data-hud-avoid]").forEach((node) => {
      if (node.hidden || node.offsetParent === null) { return; }
      const p = node.getBoundingClientRect();
      if (p.left > base.left + base.width * 0.5) { inset.r = Math.max(inset.r, base.right - p.left + 8); }
      else if (p.top > base.top + base.height * 0.35) { inset.b = Math.max(inset.b, base.bottom - p.top + 8); }
    });
  }
  const root = document.createElement("div");
  root.className = "hud hud-" + variant;
  root.setAttribute("aria-hidden", "true");
  const reticle = document.createElement("div");
  reticle.className = "hud-reticle";
  ["tl", "tr", "bl", "br"].forEach((c) => {
    const corner = document.createElement("span");
    corner.className = "hud-corner hud-" + c;
    if (ISLES) { corner.classList.add("isl-hud"); }
    if (PIXEL) { corner.classList.add("px-hud"); }
    reticle.appendChild(corner);
  });
  const dot = document.createElement("span");
  dot.className = "hud-dot";
  reticle.appendChild(dot);
  const leader = document.createElement("div");
  leader.className = "hud-leader";
  const label = document.createElement("div");
  label.className = "hud-label";
  let pxArrow = null;
  if (PIXEL) { // the pixel skin: the label is a speech bubble with a stepped tail, a small arrow over the body
    label.classList.add("px-bubble");
    const tail = document.createElement("span");
    tail.className = "px-bubble-tail";
    label.appendChild(tail);
    pxArrow = document.createElement("span");
    pxArrow.className = "px-arrow";
    reticle.appendChild(pxArrow);
  }
  const meta = document.createElement("span");
  meta.className = "hud-meta";
  const title = document.createElement("span");
  title.className = "hud-title";
  const sub = document.createElement("span");
  sub.className = "hud-sub";
  label.append(meta, title, sub);
  root.append(reticle, leader, label);
  container.appendChild(root);
  const target = { on: false, position: new THREE.Vector3(), tracked: null, radius: 0, title: "", meta: "", avoid: null };
  // This HUD's label box, shared with the label layer of the same container (labels step aside).
  const sharedBox = { on: false, x: 0, y: 0, w: 0, h: 0 };
  { let s = labelBoxes(container); if (!s) { s = { boxes: [], n: 0, huds: [] }; LABEL_BOXES.set(container, s); } s.huds.push(sharedBox); }
  const avoidScreen = {};
  const screen = {};
  const last = { choice: 0, next: 0, rx: NaN, ry: NaN, rs: NaN, lw: 0, lh: 0, len: NaN, ax: NaN, ay: NaN, ang: NaN, bx: NaN, by: NaN, visible: null };

  function setVisible(v) {
    if (!v) { sharedBox.on = false; }
    if (v !== last.visible) { root.classList.toggle("is-on", v); last.visible = v; }
  }

  return {
    element: root,
    show(t) {
      const changed = !target.on || target.title !== (t.title || "") || target.meta !== (t.meta || "");
      if (changed) { inset.age = 1e9; } // re-measure the panels at once (the card may just have opened)
      target.on = true;
      target.position.copy(t.position);
      target.tracked = null;
      target.radius = t.radius || 0;
      target.avoid = t.avoid || null; // [{position, radius}]: bodies the label must not cover (the planet of a hovered arc)
      if (changed) {
        target.title = t.title || "";
        target.meta = t.meta || "";
        meta.textContent = target.meta;
        title.textContent = target.title;
        sub.textContent = t.sub || "";
        last.lw = 0;
        root.classList.remove("is-on");
        last.visible = false;
        void root.offsetWidth; // restart the entrance animation
      }
      root.classList.toggle("is-point", !target.radius);
    },
    track(vector) { target.tracked = vector; },
    hide() { target.on = false; target.tracked = null; setVisible(false); },
    get visible() { return target.on; },
    update(stage, space) {
      if (!target.on) { return; }
      stage.project(target.tracked || target.position, screen);
      if (!screen.visible) { setVisible(false); return; }
      setVisible(true);
      const { width, height } = stage.size();
      // Keep the label off panels marked data-hud-avoid (the card): re-measured every 20 frames.
      if (++inset.age > 20) { measureInset(); }
      const left = space && space.left ? space.left + 8 : 0;
      const right = space && space.right < width ? space.right - 8 : width - inset.r;
      const bottom = height - inset.b;
      const r = Math.round(target.radius ? Math.max(12, target.radius * stage.pxPerUnit(target.tracked || target.position) * 1.22) : 9);
      const rx = Math.round(screen.x - r);
      const ry = Math.round(screen.y - r);
      if (rx !== last.rx || ry !== last.ry) { reticle.style.transform = `translate(${rx}px, ${ry}px)`; last.rx = rx; last.ry = ry; }
      if (r !== last.rs) { reticle.style.width = reticle.style.height = `${2 * r}px`; last.rs = r; }
      if (pxArrow) { // the pixel skin: the arrow just above the character's head (none for a point)
        const at = target.tracked || target.position;
        const top = target.radius ? Math.round(r - pixelHead(at, target.radius * stage.pxPerUnit(at), width) - 12) : 0;
        if (top !== last.arrow) { pxArrow.style.top = `${top}px`; last.arrow = top; }
      }
      if (!last.lw) { last.lw = label.offsetWidth || 160; last.lh = label.offsetHeight || 40; }
      const lw = last.lw;
      const lh = last.lh;
      // The label goes to the emptiest of the four diagonal places: scored by how much of the
      // view's labels it would cover and whether it fits; the previous choice is kept unless
      // another is clearly better (no flicker while the body moves).
      const lb = labelBoxes(container);
      let bestScore = Infinity;
      let dir = 1;
      let up = -1;
      for (let c = 0; c < 4; c++) {
        const cd = c & 1 ? -1 : 1;
        const cu = c & 2 ? 1 : -1;
        const cax = screen.x + cd * r * 0.72;
        const cay = screen.y + cu * r * 0.72;
        const clx = cax + cd * 46;
        const cly = cay + cu * 26;
        const rawX = cd > 0 ? clx + 4 : clx - lw - 4;
        const rawY = cu < 0 ? cly - lh + 6 : cly - 6;
        let score = 0;
        if (rawX < left + 4 || rawX + lw > right - 4) { score += 1e6; }
        if (rawY < 4 || rawY + lh > bottom - 4) { score += 1e6; }
        if (lb) {
          for (let b = 0; b < lb.n; b++) {
            const o = lb.boxes[b];
            const ox = Math.min(rawX + lw, o.x + o.w) - Math.max(rawX, o.x);
            const oy = Math.min(rawY + lh, o.y + o.h) - Math.max(rawY, o.y);
            if (ox > 0 && oy > 0) { score += ox * oy; }
          }
        }
        if (lb && lb.huds) { // never on top of the other HUD's label (hover and selection)
          for (const o of lb.huds) {
            if (o === sharedBox || !o.on) { continue; }
            const ox = Math.min(rawX + lw, o.x + o.w) - Math.max(rawX, o.x);
            const oy = Math.min(rawY + lh, o.y + o.h) - Math.max(rawY, o.y);
            if (ox > 0 && oy > 0) { score += 4 * ox * oy; }
          }
        }
        if (target.avoid) {
          for (const a of target.avoid) {
            stage.project(a.position, avoidScreen);
            if (!avoidScreen.visible) { continue; }
            const ar = a.radius * stage.pxPerUnit(a.position);
            const ox = Math.min(rawX + lw, avoidScreen.x + ar) - Math.max(rawX, avoidScreen.x - ar);
            const oy = Math.min(rawY + lh, avoidScreen.y + ar) - Math.max(rawY, avoidScreen.y - ar);
            if (ox > 0 && oy > 0) { score += 2 * ox * oy; }
          }
        }
        if (c === last.choice) { score -= 400; }
        if (score < bestScore) { bestScore = score; dir = cd; up = cu; last.next = c; }
      }
      last.choice = last.next;
      if (PIXEL && last.choice !== last.tailAt) { last.tailAt = last.choice; label.dataset.tail = (up < 0 ? "b" : "t") + (dir > 0 ? "l" : "r"); } // the pixel bubble's tail points back at its speaker
      const ax = Math.round(screen.x + dir * r * 0.72);
      const ay = Math.round(screen.y + up * r * 0.72);
      const lx = ax + dir * 46;
      const ly = ay + up * 26;
      const len = Math.round(Math.hypot(lx - ax, ly - ay));
      const ang = Math.atan2(ly - ay, lx - ax);
      if (len !== last.len) { leader.style.width = `${len}px`; last.len = len; }
      if (ax !== last.ax || ay !== last.ay || ang !== last.ang) {
        leader.style.transform = `translate(${ax}px, ${ay}px) rotate(${ang}rad)`;
        last.ax = ax; last.ay = ay; last.ang = ang;
      }
      const bx = Math.round(Math.max(left + 4, Math.min(right - lw - 4, dir > 0 ? lx + 4 : lx - lw - 4)));
      const by = Math.round(Math.max(4, Math.min(bottom - lh - 4, up < 0 ? ly - lh + 6 : ly - 6)));
      if (bx !== last.bx || by !== last.by) { label.style.transform = `translate(${bx}px, ${by}px)`; last.bx = bx; last.by = by; }
      sharedBox.on = !(width < 761 && document.body.classList.contains("has-card")); // phones hide it under the card sheet
      sharedBox.x = bx; sharedBox.y = by; sharedBox.w = lw; sharedBox.h = lh;
    },
    dispose() { root.remove(); },
  };
}

/* Picking planets: the nearest planet whose disc (plus a margin) contains the pointer. */
const PICK_SCREEN = {};
const PICK_POS = new THREE.Vector3();
export function pickPlanet(stage, planets, x, y, marginPx = 6, figures = false) {
  let best = -1;
  let bestD = Infinity;
  const screen = PICK_SCREEN;
  const pos = PICK_POS;
  planets.forEach((p, i) => {
    if (!p || !p.object.visible) { return; }
    p.object.getWorldPosition(pos);
    stage.project(pos, screen);
    if (!screen.visible) { return; }
    if (ISLES && p.pickAt) { const d = p.pickAt(screen, x, y, marginPx); if (d < bestD) { bestD = d; best = i; } return; } // the Cloud Isles skin's walkers: their own shape on screen
    const r = Math.max(8, p.radius * stage.pxPerUnit(pos)) + marginPx;
    let d = Math.hypot(screen.x - x, screen.y - y);
    if (PIXEL && figures) { // the pixel skin, upright on screen (the 2D universe): the character standing on the body is part of it (feet to head)
      const head = pixelHead(pos, p.radius * stage.pxPerUnit(pos), stage.size().width, p.small);
      if (head > 0) { d = Math.hypot(screen.x - x, Math.max(screen.y - head, Math.min(screen.y, y)) - y); }
    }
    if (d < r && d < bestD) { bestD = d; best = i; }
  });
  return best;
}

/* The pixel skin: where a body's character and its island stand on screen were the body at pos
   (world) with radius r: fig, the character's picture from its feet to its head (pixelHead; the
   mini picture on a small body), isle, round the island's voxels (its geometry's bounds, turned
   and sized as drawn); boxes {x, y, w, h} in CSS px, w 0 where nothing is drawn. False when pos is
   off screen; isle null: the character alone. */
const BOX_SCR = {};
const BOX_C = new THREE.Vector3();
const BOX_W = new THREE.Vector3();
export function pixelBoxes(stage, planet, pos, r, fig, isle) {
  fig.w = 0;
  if (isle) { isle.w = 0; }
  stage.project(pos, BOX_SCR);
  if (!BOX_SCR.visible) { return false; }
  const sx = BOX_SCR.x;
  const sy = BOX_SCR.y;
  const rpx = r * stage.pxPerUnit(pos);
  const head = pixelHead(pos, rpx, stage.size().width, planet.small);
  if (head > 0) {
    const tall = head - 0.3 * rpx; // the picture above its feet: 9 art px (mini) or 15 per size step
    const w = tall < 12 * pixelArt() ? 8 * pixelArt() : Math.round(tall * 0.8);
    fig.x = sx - w / 2; fig.y = sy - head; fig.w = w; fig.h = tall;
  }
  const geo = isle && planet.body && planet.body.geometry;
  if (!geo) { return true; }
  if (!geo.boundingBox) { geo.computeBoundingBox(); }
  const b = geo.boundingBox;
  let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
  for (let c = 0; c < 8; c++) {
    BOX_C.set(c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z).multiplyScalar(r * (planet.isle || 1));
    BOX_W.copy(BOX_C).applyQuaternion(planet.body.quaternion).applyQuaternion(planet.object.quaternion).add(pos);
    stage.project(BOX_W, BOX_SCR);
    x0 = Math.min(x0, BOX_SCR.x); x1 = Math.max(x1, BOX_SCR.x); y0 = Math.min(y0, BOX_SCR.y); y1 = Math.max(y1, BOX_SCR.y);
  }
  isle.x = x0; isle.y = y0; isle.w = x1 - x0; isle.h = y1 - y0;
  return true;
}

/* Frame meter: measured smoothness ---------------------------------------------------
   Every stage measures its frames in a fixed ring of the last 240 (no per-frame allocation).
   stage.stats() → {fps, ms, p95, worst, cpuMs, frames, tier, calls, triangles, points}; stage.resetStats() starts a new window
     ms / p95 / worst: frame interval (what the eye sees); jsMs: main-thread time in the frame
     callbacks (scene updates); cpuMs: jsMs plus draw submission (composer.render); calls/triangles/points: the last frame's draws.
   With createStage(…, {debug: true}) (the shell passes #debug=1) a small readout in the corner
   shows the same numbers twice a second and carries them as JSON in data-stats. */
function createFrameMeter(container, visible, renderer, tierName) {
  const N = 240;
  const dts = new Float32Array(N);
  const cpus = new Float32Array(N);
  const jss = new Float32Array(N);
  const sorted = new Float32Array(N);
  let i = 0;
  let filled = 0;
  let since = 0;
  let el = null;
  if (visible) {
    el = document.createElement("div");
    el.className = "fps-readout";
    el.setAttribute("aria-hidden", "true");
    container.appendChild(el);
  }
  const out = { fps: 0, ms: 0, p95: 0, worst: 0, cpuMs: 0, jsMs: 0, jsP95: 0, frames: 0, tier: "", calls: 0, triangles: 0, points: 0 };
  function stats() {
    const n = filled;
    if (!n) { return { ...out }; }
    let sum = 0;
    let cpu = 0;
    let js = 0;
    let worst = 0;
    for (let k = 0; k < n; k++) { js += jss[k]; sorted[k] = jss[k]; }
    out.jsP95 = sorted.subarray(0, n).sort()[Math.min(n - 1, Math.floor(n * 0.95))];
    for (let k = 0; k < n; k++) { sum += dts[k]; cpu += cpus[k]; worst = Math.max(worst, dts[k]); sorted[k] = dts[k]; }
    const view = sorted.subarray(0, n).sort();
    out.ms = (sum / n) * 1000;
    out.fps = n / sum;
    out.p95 = view[Math.min(n - 1, Math.floor(n * 0.95))] * 1000;
    out.worst = worst * 1000;
    out.cpuMs = cpu / n;
    out.jsMs = js / n;
    out.frames = n;
    out.tier = tierName();
    out.calls = renderer.info.render.calls;
    out.triangles = renderer.info.render.triangles;
    out.points = renderer.info.render.points;
    return { ...out };
  }
  return {
    frame(dt, jsMs, renderMs) {
      if (dt <= 0) { return; }
      dts[i] = dt;
      cpus[i] = jsMs + renderMs;
      jss[i] = jsMs;
      i = (i + 1) % N;
      filled = Math.min(N, filled + 1);
      since += dt;
      if (el && since >= 0.5) {
        since = 0;
        const s = stats();
        el.textContent = `${s.fps.toFixed(0)} fps · ${s.ms.toFixed(1)} ms · p95 ${s.p95.toFixed(1)} · js ${s.jsMs.toFixed(1)} · cpu ${s.cpuMs.toFixed(1)} · ${s.tier} · ${s.calls} calls`;
        el.dataset.stats = JSON.stringify(s);
      }
    },
    stats,
    reset() { i = 0; filled = 0; },
    dispose() { if (el) { el.remove(); } },
  };
}

/* ==========================================================================================
   Spacetime: memories and time must never read alike, and the scene keeps a sense of mystery.

   Time must never look like memory. Memories stay the ONLY crisp, warm light (arcs and
   filaments above, glints below). Time is soft, cool and slow:
   - createTimeCurrent  the time axis: a wide, soft, cool current of fine grains and a faint
                        band flowing slowly forward (no line).
   - createWake         an entity's trace: the diffuse, turbulent wake it leaves in the current.
   - createAxisArcs     faint partial arcs round the axis at months, quarters, years and now
                        (the 3D lanes: never a ring, always on the camera's side of the tube).
   Space: createDeepSky (a soft violet nebula behind everything) and pinpoint stars.
   Clean, never foggy, so the memories stand out: no depth haze,
   mist, god rays or depth of field anywhere; far things only get smaller.
   createGlintField (four-point glints: the user's words, a memory's scan-in tip) and
   createDissolveDust (a past memory dissolving into drifting dust) are memory light.
   ========================================================================================== */

export const SPACETIME = Object.freeze({
  cool: "#8f98cc",      // the current: pale blue-violet, low saturation
  coolDeep: "#2e3563",  // its edges
  pale: "#c3c8e4",      // its core and finest dust
});

/* createTimeCurrent(stage, {from, to, sigma, flatten, count}) → current
   The time axis as a current: the axis runs along x from `from` to `to` (through from.y,
   from.z): a wide soft band (its density the integral of a gaussian profile along each view
   ray, with wisps flowing forward) and fine grains drifting with it, gaussian around the axis.
   Grains stay grains at every distance (never discs).
   current.setNow(x) (ahead of now the current is fainter) · setFocus(distance) · setOpacity(a) ·
   object · dispose() */
export function createTimeCurrent(stage, { from, to, sigma = 5.5, flatten = 0.74, count = 16000, seed = 5, grainAlpha = 1, gain = 0.095, minPx = 0 } = {}) { // minPx: grains drawn at least this wide, their light spread (calm in motion)
  const len = to.x - from.x;
  const group = new THREE.Group();
  const shared = {
    uTime: stage.uniforms.uTime, uO: { value: from.clone() }, uLen: { value: len }, uSigma: { value: sigma },
    uFlat: { value: flatten }, uNowX: { value: to.x }, uOpacity: { value: 1 },
    uCool: { value: new THREE.Color(SPACETIME.cool) }, uDeep: { value: new THREE.Color(SPACETIME.coolDeep) },
    uPale: { value: new THREE.Color(SPACETIME.pale) },
  };
  // the comic: the band's now and length are shared with the ribs (they fade to halftone away from now)
  if (COMIC) { COMIC_U.uCNowX.value = to.x; COMIC_U.uCBand.value = len; shared.uNowX = COMIC_U.uCNowX; }
  // The wide, soft band: it reads more clearly as time than a particle-only flow, as time
  // flowing, and it is additive behind everything, so nothing in front of it is softened.
  const hazeMat = new THREE.ShaderMaterial({
    uniforms: { ...shared, uGain: { value: gain }, ...(COMIC ? COMIC_U : {}) },
    vertexShader: `
      varying vec3 vWorld;
      void main() { vec4 w = modelMatrix * vec4(position, 1.0); vWorld = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }`,
    fragmentShader: COMIC ? currentHazeFrag(NOISE_GLSL) : PIXEL ? PIXEL_HAZE_FRAG : `
      uniform float uTime; uniform vec3 uO; uniform float uLen; uniform float uSigma; uniform float uFlat;
      uniform float uNowX; uniform float uOpacity; uniform float uGain;
      uniform vec3 uCool; uniform vec3 uDeep; uniform vec3 uPale;
      varying vec3 vWorld;
      ${NOISE_GLSL}
      void main() {
        vec3 C = cameraPosition;
        vec3 r = normalize(vWorld - C);
        vec2 o2 = vec2((C.y - uO.y) / uFlat, C.z - uO.z);
        vec2 r2 = vec2(r.y / uFlat, r.z);
        float rr = max(dot(r2, r2), 1e-4);
        float t = -dot(o2, r2) / rr;
        vec2 c2 = o2 + r2 * t;
        float d2 = dot(c2, c2);
        float s2 = uSigma * uSigma;
        float sp = sqrt(rr);
        float dens = exp(-d2 / s2) * uSigma * 1.7725 / max(sp, 0.65);
        dens *= smoothstep(-uSigma / sp, uSigma / sp, t);   // the part behind the camera does not count
        float xq = C.x + r.x * t;
        // the wisps from the closest point itself (sampling its direction would flip where a ray
        // crosses the axis and leave a seam along the trace), so they are continuous
        float n = qmFbm(vec3((xq - uO.x) * 0.06 - uTime * 0.018, c2 * 0.24));
        float wisps = smoothstep(0.3, 0.85, n);
        wisps *= wisps;
        float pulse = 0.82 + 0.18 * sin(xq * 0.11 - uTime * 0.16);
        float ends = smoothstep(uO.x, uO.x + 14.0, xq) * smoothstep(uO.x + uLen, uO.x + uLen - 14.0, xq);
        float future = mix(1.0, 0.42, smoothstep(uNowX, uNowX + 8.0, xq));
        vec3 col = mix(uDeep, mix(uCool, uPale, 0.2), exp(-d2 / (s2 * 0.3)));
        float a = dens * (0.12 + 0.88 * wisps) * pulse * ends * future * uGain * uOpacity;
        a = 1.0 - exp(-a * 1.4);   // soft saturation: a long look down the current never blows out
        gl_FragColor = vec4(col * a, a);
      }`,
    side: THREE.BackSide, transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const tube = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 64, 1, true).rotateZ(-Math.PI / 2), hazeMat);
  const Rg = sigma * 2.6;
  // the mesh runs 120 units past both ends (the haze fades out at the ends, `ends`): a camera beyond
  // the range's end (a view from ahead of now, the overview) never sees the open end's rim as an edge
  tube.scale.set(len + 240, Rg * flatten, Rg);
  tube.position.set(from.x + len / 2, from.y, from.z);
  tube.frustumCulled = false;
  tube.renderOrder = -5;
  group.add(tube);

  let sd = seed * 7919;
  const rnd = () => { sd = (sd * 16807) % 2147483647; return sd / 2147483647; };
  const aSeed = new Float32Array(count * 4);
  for (let i = 0; i < count; i++) { aSeed.set([rnd(), rnd(), rnd(), rnd()], i * 4); }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geo.setAttribute("aSeed", new THREE.BufferAttribute(aSeed, 4));
  const dustMat = new THREE.ShaderMaterial({
    uniforms: { ...shared, uDpr: { value: 1 }, uFocus: { value: 40 }, uGrain: { value: grainAlpha }, uMinPx: { value: minPx } },
    vertexShader: (COMIC ? currentDustVert : (v) => v)(`
      attribute vec4 aSeed;
      uniform float uTime; uniform vec3 uO; uniform float uLen; uniform float uSigma; uniform float uFlat;
      uniform float uNowX; uniform float uOpacity; uniform float uDpr; uniform float uFocus; uniform float uGrain; uniform float uMinPx;
      uniform vec3 uCool; uniform vec3 uPale; uniform vec3 uDeep;
      varying vec3 vColor; varying float vAlpha; varying float vBokeh;
      void main() {
        float s = fract(aSeed.x + uTime * 0.0021 * (0.55 + aSeed.w));
        float x = uO.x - 6.0 + s * (uLen + 12.0);
        float rad = uSigma * sqrt(-log(1.0 - aSeed.y * 0.985)) * 0.95;
        float ang = aSeed.z * 6.2831853 + s * 2.2 + sin(uTime * 0.05 + aSeed.x * 31.0) * 0.22;
        vec3 p = vec3(x, uO.y + sin(ang) * rad * uFlat, uO.z + cos(ang) * rad);
        p.y += sin(x * 0.21 + uTime * 0.09 + aSeed.w * 6.0) * 0.3;
        p.z += cos(x * 0.17 - uTime * 0.07 + aSeed.y * 9.0) * 0.3;
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        float depth = max(-mv.z, 0.1);
        float coc = clamp(abs(depth - uFocus) / depth - 0.3, 0.0, 3.0);
        float base = (0.75 + 1.0 * aSeed.w) * uDpr;
        // grains stay grains out of focus (a little softer and fainter), never bokeh discs
        float size = max(min(base + coc * 1.2 * uDpr, 3.4 * uDpr), uMinPx * uDpr);
        // (a sub-pixel grain blinks as it crosses pixels; drawn wider with the same light (conserve) it glides)
        gl_PointSize = size;
        vBokeh = 0.0;
        vColor = mix(uPale, uCool, smoothstep(0.0, 1.3, rad / uSigma));
        vColor = mix(vColor, uDeep * 2.2, step(0.9, fract(aSeed.z * 17.0)) * 0.5);
        float ends = smoothstep(0.0, 0.06, s) * smoothstep(1.0, 0.94, s);
        float future = mix(1.0, 0.45, smoothstep(uNowX, uNowX + 8.0, x));
        float conserve = max((base * base) / (size * size), 0.05);
        vAlpha = ends * future * (0.28 + 0.6 * exp(-rad * rad / (uSigma * uSigma))) * (0.55 + 0.45 * aSeed.w) * conserve * uOpacity * uGrain;
      }`),
    fragmentShader: COMIC ? CURRENT_DUST_FRAG : `
      varying vec3 vColor; varying float vAlpha; varying float vBokeh;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float r = length(d);
        float soft = exp(-r * r * 18.0);
        float a = soft * smoothstep(0.5, 0.3, r) * vAlpha;
        gl_FragColor = vec4(vColor * a * 1.5, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const dust = new THREE.Points(geo, dustMat);
  dust.frustumCulled = false;
  group.add(dust);
  const offF = stage.onFrame(() => { dustMat.uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  const offQ = stage.onQuality((q) => geo.setDrawRange(0, Math.round(count * q.particles)));
  return {
    object: group,
    setNow(x) { shared.uNowX.value = x; },
    setFocus(distance) { dustMat.uniforms.uFocus.value = distance; },
    setOpacity(a) { shared.uOpacity.value = a; },
    dispose() { offF(); offQ(); tube.geometry.dispose(); hazeMat.dispose(); geo.dispose(); dustMat.dispose(); },
  };
}

/* createWake(stage, {count, glowCount, color, samples}) → wake
   An entity's path through time drawn as the wake it leaves in the current: drifting,
   turbulent particles laid along the path behind the head, denser and brighter near it,
   spreading and cooling as they age, fading far back (a faint floor keeps the whole path
   readable). Two layers share the motion: fine grains (sharp) and a soft glow plume (large
   faint sprites that fade out before their edge). Everything is computed on the GPU from a path texture: moving the head costs
   one uniform. wake.setPath(points) (oldest first) · setHead(u) · setFade(u) (e-fold length in
   path units) · setColor(c) · pointAt(u, out) · object · dispose() */
export function createWake(stage, { count = 4200, glowCount = 1100, color = SPACETIME.cool, samples = 512, minPx = 0 } = {}) { // the wake: the fine particles and the soft plume; minPx as createTimeCurrent
  const pathData = new Float32Array(samples * 4);
  const tex = new THREE.DataTexture(pathData, samples, 1, THREE.RGBAFormat, THREE.FloatType);
  tex.minFilter = THREE.NearestFilter;
  tex.magFilter = THREE.NearestFilter;
  tex.needsUpdate = true;
  const uniforms = {
    uTime: stage.uniforms.uTime, uPath: { value: tex }, uN: { value: samples }, uHead: { value: 1 },
    uFade: { value: 0.25 }, uOpacity: { value: 1 },
    uColor: { value: new THREE.Color(color) }, uCool: { value: new THREE.Color(SPACETIME.cool) },
  };
  const vertex = `
    attribute vec4 aSeed;
    uniform sampler2D uPath; uniform float uN; uniform float uHead; uniform float uFade; uniform float uTime;
    uniform float uOpacity; uniform float uDpr; uniform float uGlow; uniform vec3 uColor; uniform vec3 uCool; uniform float uMinPx;
    varying vec3 vColor; varying float vAlpha;
    vec3 pathAt(float u) {
      float f = clamp(u, 0.0, 1.0) * (uN - 1.0);
      float i = floor(f);
      vec3 a = texture2D(uPath, vec2((i + 0.5) / uN, 0.5)).xyz;
      vec3 b = texture2D(uPath, vec2((min(i + 1.0, uN - 1.0) + 0.5) / uN, 0.5)).xyz;
      return mix(a, b, f - i);
    }
    void main() {
      float back = pow(aSeed.x, 1.9) * uHead;
      float u = uHead - back;
      float age = back / max(uFade, 1e-4);
      vec3 c = pathAt(u);
      vec3 t = normalize(pathAt(u + 0.003) - pathAt(u - 0.003) + vec3(1e-5, 0.0, 0.0));
      vec3 n1 = normalize(cross(t, vec3(0.0, 1.0, 0.0)) + vec3(0.0, 0.0, 1e-4));
      vec3 n2 = cross(t, n1);
      float spread = (0.1 + 2.6 * pow(min(age, 3.0) / 3.0, 0.6)) * (0.25 + aSeed.y);
      float ang = aSeed.z * 6.2831853 + uTime * (aSeed.w - 0.5) * 0.3 + sin(uTime * 0.11 + aSeed.x * 50.0) * 0.5;
      float drift = fract(aSeed.w * 7.13 + uTime * 0.03);
      vec3 p = c + (n1 * cos(ang) + n2 * sin(ang)) * spread + t * (drift - 0.35) * (0.3 + 1.3 * min(age, 1.0));
      p += vec3(sin(uTime * 0.2 + aSeed.y * 20.0), cos(uTime * 0.17 + aSeed.z * 20.0), sin(uTime * 0.15 + aSeed.x * 30.0)) * 0.14 * min(age, 2.0);
      vec4 mv = modelViewMatrix * vec4(p, 1.0);
      gl_Position = projectionMatrix * mv;
      float depth = max(-mv.z, 0.5);
      float head = exp(-age * 10.0);
      float fine = 1.1 + 1.6 * aSeed.y + head * 1.8;
      // the plume: sprites 1.3 times wider, so the profile (below) reaches zero at their edge
      float glow = (9.0 + 22.0 * aSeed.y) * (0.5 + 0.5 * min(age * 2.0, 1.0)) * 34.0 / depth * 1.3;
      // a fine grain is drawn at least uMinPx wide with its light spread over it (the same light, no blinking in motion)
      float px = mix(fine, glow, uGlow);
      float drawn = max(px, uMinPx * (1.0 - uGlow));
      gl_PointSize = clamp(drawn * uDpr, 1.0, 94.0 * uDpr);
      float fade = max(exp(-age), 0.13 * exp(-age * 0.12));
      float alive = step(0.0, u) * step(back, uHead) * sin(3.14159265 * drift);
      vAlpha = alive * fade * (0.35 + 0.65 * head) * uOpacity * mix(1.0, 0.16, uGlow) * (px * px) / (drawn * drawn);
      // Time's colour only: cool, low-saturation violet (never the warm white of memory light).
      vColor = mix(mix(uColor, uCool, 0.85), uCool, clamp(age * 0.45, 0.0, 1.0));
      vColor = mix(vColor, vec3(0.78, 0.8, 0.95), head * 0.3);
    }`;
  const fragment = `
    uniform float uGlow; varying vec3 vColor; varying float vAlpha;
    void main() {
      vec2 d = gl_PointCoord - 0.5;
      float r2 = dot(d, d);
      // the profile (the plume: exp(-7 r2) on sprites 1.3 times wider, so about 5% is left at the
      // edge, eased to zero there): the whole glow, and never a disc rim without a blur pass
      float a = exp(-r2 * mix(16.0, 11.83, uGlow)) * (1.0 - uGlow * smoothstep(0.19, 0.25, r2)) * vAlpha;
      gl_FragColor = vec4(vColor * a * 1.5, a);
    }`;
  function points(n, glow, seedSalt) {
    const seeds = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) {
      seeds.set([hash01("w" + i, seedSalt), hash01("w" + i, seedSalt + 1), hash01("w" + i, seedSalt + 2), hash01("w" + i, seedSalt + 3)], i * 4);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
    geo.setAttribute("aSeed", new THREE.BufferAttribute(seeds, 4));
    const mat = new THREE.ShaderMaterial({
      uniforms: { ...uniforms, uDpr: { value: 1 }, uGlow: { value: glow }, uMinPx: { value: minPx }, ...(COMIC ? COMIC_U : {}) },
      vertexShader: COMIC ? wakeVert(vertex) : vertex, fragmentShader: COMIC ? WAKE_FRAG : fragment,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const p = new THREE.Points(geo, mat);
    p.frustumCulled = false;
    return { p, geo, mat, n };
  }
  const fine = points(count, 0, 60);
  const glow = points(glowCount, 1, 70);
  const group = new THREE.Group();
  group.add(glow.p, fine.p);
  const offF = stage.onFrame(() => {
    const dpr = stage.renderer.getPixelRatio();
    fine.mat.uniforms.uDpr.value = dpr;
    glow.mat.uniforms.uDpr.value = dpr;
  });
  const offQ = stage.onQuality((q) => {
    fine.geo.setDrawRange(0, Math.round(fine.n * Math.max(0.4, q.particles)));
    glow.geo.setDrawRange(0, Math.round(glow.n * Math.max(0.4, q.particles)));
  });
  let curve = null;
  return {
    object: group,
    setPath(pts) {
      curve = new THREE.CatmullRomCurve3(pts, false, "centripetal");
      const spaced = curve.getSpacedPoints(samples - 1);
      for (let i = 0; i < samples; i++) { pathData.set([spaced[i].x, spaced[i].y, spaced[i].z, 1], i * 4); }
      tex.needsUpdate = true;
    },
    setHead(u) { uniforms.uHead.value = u; },
    setFade(u) { uniforms.uFade.value = u; },
    setColor(c) { uniforms.uColor.value.set(c); },
    setOpacity(a) { uniforms.uOpacity.value = a; },
    pointAt(u, out = new THREE.Vector3()) { return curve ? out.copy(curve.getPointAt(Math.max(0, Math.min(1, u)))) : out; },
    dispose() { offF(); offQ(); tex.dispose(); fine.geo.dispose(); fine.mat.dispose(); glow.geo.dispose(); glow.mat.dispose(); },
  };
}

/* createAxisArcs(stage, capacity) → arcs
   The 3D lanes' time marks (the lanes need not share one plane; they can stand in 3D): a faint, thin
   partial arc around the time axis (x) at each month, never a full ring. Every arc is centred on
   the side facing the camera (setRoll(angle) each frame: the camera's angle around the axis), so
   from any orbit it reads as a short bent tick across the tube; its band runs along the axis,
   so it never collapses where it faces the camera. Time's language: soft, cool, still (no
   shimmer). arcs.set(i, {x, radius, span (half-angle, radians), strength, color}) ·
   setCount(n) · commit() · setRoll(angle) · setTunnel(e, fadeFrom) (looking down the axis, e → 1:
   the arcs turn to the bottom of the screen, the tunnel's floor ribs, and fade with distance
   beyond fadeFrom) · object · dispose() */
export function createAxisArcs(stage, capacity = 96) {
  const SEG = 48;
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex(stripIndex(SEG));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SEG + 1) * 2 * 3), 3));
  geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(SEG), 2));
  const iArc = new THREE.InstancedBufferAttribute(new Float32Array(capacity * 4), 4);
  const iCol = new THREE.InstancedBufferAttribute(new Float32Array(capacity * 3), 3);
  geo.setAttribute("iArc", iArc);
  geo.setAttribute("iCol", iCol);
  geo.instanceCount = 0;
  const uniforms = { uRoll: { value: 0 }, uTunnel: { value: 0 }, uFadeFrom: { value: 1e6 } };
  const mat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec2 aUV; attribute vec4 iArc; attribute vec3 iCol;
      uniform float uRoll; uniform float uTunnel; uniform float uFadeFrom;
      varying float vA; varying float vV; varying vec3 vColor;
      void main() {
        float u = aUV.x;
        float th = uRoll - uTunnel * 1.5707963 + (u * 2.0 - 1.0) * iArc.z;
        float w = 0.05 + 0.012 * iArc.y;
        vec3 p = vec3(iArc.x + aUV.y * w, sin(th) * iArc.y, cos(th) * iArc.y);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        float ends = sin(u * 3.14159265);
        float far = max(0.0, distance(cameraPosition, (modelMatrix * vec4(p, 1.0)).xyz) - uFadeFrom);
        vA = iArc.w * ends * ends * mix(1.0, exp(-far / 70.0), uTunnel);
        vV = aUV.y;
        vColor = iCol;
      }`,
    fragmentShader: COMIC ? AXIS_FRAG : `
      varying float vA; varying float vV; varying vec3 vColor;
      void main() {
        float a = exp(-vV * vV * 2.4) * vA;
        gl_FragColor = vec4(vColor * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.frustumCulled = false;
  mesh.renderOrder = -4;
  let count = 0;
  return {
    object: mesh,
    set(i, { x, radius, span, strength, color }) {
      if (i >= capacity) { return; }
      iArc.setXYZW(i, x, radius, span, strength);
      iCol.setXYZ(i, color.r, color.g, color.b);
    },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { iArc.needsUpdate = true; iCol.needsUpdate = true; },
    setRoll(angle) { uniforms.uRoll.value = angle; },
    setTunnel(e, fadeFrom) { uniforms.uTunnel.value = e; uniforms.uFadeFrom.value = fadeFrom; },
    dispose() { geo.dispose(); mat.dispose(); },
  };
}

/* Deep sky: the universe behind everything ------------------------------------------------
   createDeepSky(stage, {seed, resolution}) → sky
   - A sky sphere sampling an equirectangular map baked once on the GPU from domain-warped fbm:
     teal-black depth, faint teal and violet nebulae, a galactic band crossed by dark dust
     lanes, a few warm cores. Two samples drift slowly against each other, so the nebula churns.
   - Parallax clouds: a few huge, faint nebula billboards hundreds of units out, so the sky has
     depth when the camera orbits (volumetric look).
   - No galaxies, no discs: the background is gas and pinpoint stars; only
     entities are spheres. The parallax clouds are long thin streaks, never round glows.
   - The reference lens (setLens): a view with a longer lens than the reference 46° would see only
     a small, magnified patch of the nebula (one smooth blob, or plain dark); with setLens(46) the dome
     always shows the sky the reference lens shows round the view's direction, whatever the lens (the
     clouds, real billboards, fade by the same ratio).
   sky.object · setVolumetric(bool) (parallax clouds and drift: the quality tiers drop them
   first) · setGain(g) · setCloudGain(g) · setOrientation(q) · setLens(fov) · dispose(). All on the
   solid layer (0), behind the scene.
   skyTurn(fromDir, fromUp, toDir, toUp, out) → the rotation that carries one camera frame (the
   direction toward the camera, its screen-up) onto another: a view turns the sky with it so a view
   it frames differently still sees what the reference camera sees. */
const SCREEN_VS = `varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

// Keep the sky's noise loops small at compile time. A literal bound makes some drivers
// unroll every octave of every sample before the first picture.
function bakeTexture(renderer, target, fragmentShader, uniforms = {}) {
  const material = new THREE.ShaderMaterial({ uniforms, vertexShader: SCREEN_VS, fragmentShader, depthTest: false, depthWrite: false });
  const quad = new FullScreenQuad(material);
  const previous = renderer.getRenderTarget();
  renderer.setRenderTarget(target);
  quad.render(renderer);
  renderer.setRenderTarget(previous);
  quad.dispose();
  material.dispose();
  return target.texture;
}

export function createDeepSky(stage, { seed = 8.1, resolution = 2048, meadow = false } = {}) { // meadow: the pixel skin's daytime sky (the Memory web)
  if (COMIC) { return createComicSky(stage, { seed }); }
  if (PIXEL) { return createPixelSky(stage, { meadow }); }
  const { renderer } = stage;
  const group = new THREE.Group();
  group.name = "deep-sky";
  const sky = new THREE.WebGLRenderTarget(resolution, resolution / 2, {
    type: THREE.HalfFloatType, depthBuffer: false, generateMipmaps: false,
    minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, wrapS: THREE.RepeatWrapping,
  });
  const band = new THREE.Vector3(0, 1, 0).applyAxisAngle(new THREE.Vector3(1, 0, 0.3).normalize(), 0.42).normalize();
  // The nebula (one formula for both views): mostly darkness, light in pools of deep blue and
  // violet with a breath of the brand's teal, warm cores in the galactic band, dark dust lanes
  // cutting through. Baked once; the dome's two drifting samples make it churn.
  bakeTexture(renderer, sky, `
    uniform float uSeed; uniform vec3 uBand; uniform vec3 uDeep; uniform vec3 uViolet; uniform vec3 uTeal;
    uniform vec3 uWarm; uniform vec3 uPaper;
    varying vec2 vUv;
    uniform int uOctaves;
    ${noiseGLSL("uOctaves", 2.03)}
    void main() {
      float lon = (vUv.x - 0.5) * 6.2831853;
      float lat = (vUv.y - 0.5) * 3.1415927;
      vec3 d = vec3(cos(lat) * sin(lon), sin(lat), cos(lat) * cos(lon));
      float h = dot(d, uBand);
      float band = exp(-h * h / 0.09);
      vec3 p = d * 2.3 + vec3(uSeed, uSeed * 0.7, -uSeed);
      vec3 q = vec3(qmFbm(p + vec3(0.0, 1.3, 2.1)), qmFbm(p + vec3(5.2, 1.3, 7.7)), qmFbm(p + vec3(1.7, 9.2, 3.4))) - 0.5;
      float n = qmFbm(p * 1.25 + q * 2.4);
      float pool = smoothstep(0.48, 0.92, n + band * 0.1);
      float lanes = smoothstep(0.44, 0.7, qmFbm(d * 5.2 + q * 2.2 + vec3(9.1, 2.3, 5.5)));
      float fine = qmFbm(d * 9.0 + q * 2.2);
      vec3 col = mix(uDeep, uViolet, clamp(q.x * 2.2 + 0.45, 0.0, 1.0));
      col = mix(col, uTeal, clamp(q.y * 2.0 + 0.35, 0.0, 1.0) * 0.55);
      col *= pool * pool * (0.35 + 0.95 * band);
      col += uWarm * pow(max(n - 0.7, 0.0), 2.0) * 3.2 * band;
      col *= 1.0 - lanes * 0.82 * (0.35 + 0.65 * band);
      col += uDeep * band * 0.035 * (1.0 - lanes);
      col += uPaper * band * 0.025 * pow(fine, 2.5) * (1.0 - lanes);
      gl_FragColor = vec4(col * 1.2, 1.0);
    }`, {
    uOctaves: { value: 4 }, uSeed: { value: seed }, uBand: { value: band },
    uDeep: { value: new THREE.Color("#28306a") }, uViolet: { value: new THREE.Color("#4e3f86") },
    uTeal: { value: new THREE.Color(PALETTE.ink) }, uWarm: { value: new THREE.Color("#a8794c") },
    uPaper: { value: new THREE.Color(PALETTE.paper) },
  });
  const skyMat = new THREE.ShaderMaterial({
    uniforms: {
      tSky: { value: sky.texture }, uTime: stage.uniforms.uTime, uDrift: { value: 1 }, uGain: { value: 1 },
      uFwd: { value: new THREE.Vector3(0, 0, -1) }, uZoom: { value: 1 },
    },
    vertexShader: `
      varying vec3 vDir;
      void main() { vDir = position; vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }`,
    fragmentShader: `
      uniform sampler2D tSky; uniform float uTime; uniform float uDrift; uniform float uGain;
      uniform vec3 uFwd; uniform float uZoom;
      varying vec3 vDir;
      vec2 toUV(vec3 d) { d = normalize(d); return vec2(atan(d.x, d.z) * 0.15915494 + 0.5, asin(clamp(d.y, -1.0, 1.0)) * 0.31830989 + 0.5); }
      vec3 rotY(vec3 d, float a) { float c = cos(a); float s = sin(a); return vec3(c * d.x + s * d.z, d.y, -s * d.x + c * d.z); }
      void main() {
        vec3 d = normalize(vDir);
        // the reference lens: the ray's offset from the view's direction, scaled as the wider reference lens would see it
        float f = max(dot(d, uFwd), 1e-3);
        d = normalize(uFwd + (d / f - uFwd) * uZoom);
        float t = uTime * uDrift;
        vec3 a = texture2D(tSky, toUV(rotY(d, t * 0.0016))).rgb;
        vec3 wob = 0.02 * vec3(sin(t * 0.05 + d.y * 5.0), sin(t * 0.04 + d.z * 4.0), cos(t * 0.045 + d.x * 5.0));
        vec3 b = texture2D(tSky, toUV(rotY(d + wob, -t * 0.0011))).rgb;
        float m = (0.5 + 0.5 * sin(t * 0.03 + d.x * 2.3 + d.y * 1.7)) * uDrift;
        gl_FragColor = vec4(mix(a, b, m) * uGain, 1.0);
      }`,
    side: THREE.BackSide, depthWrite: false, depthTest: false,
  });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(1000, 64, 32), skyMat);
  dome.frustumCulled = false;
  dome.renderOrder = -20;
  group.add(dome);

  // Parallax clouds.
  const cloudRT = new THREE.WebGLRenderTarget(512, 512, { type: THREE.HalfFloatType, depthBuffer: false, generateMipmaps: false, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
  bakeTexture(renderer, cloudRT, `
    uniform float uSeed; varying vec2 vUv;
    uniform int uOctaves;
    ${noiseGLSL("uOctaves", 2.02)}
    void main() {
      vec2 p = vUv * 2.0 - 1.0;
      float r = length(p);
      vec3 q = vec3(p * 1.9, uSeed);
      vec3 w = vec3(qmFbm(q + 1.0), qmFbm(q + 4.0), 0.0);
      float n = qmFbm(q * 1.3 + w * 1.4);
      float shape = smoothstep(1.0, 0.15, r + 0.3 * (n - 0.5));
      float density = smoothstep(0.38, 0.85, n) * shape;
      float wisps = pow(qmFbm(q * 3.1 + w * 2.0 + 7.0), 3.0) * shape;
      gl_FragColor = vec4(density, wisps, shape, 1.0);
    }`, { uOctaves: { value: 6 }, uSeed: { value: seed * 3.1 } });
  const CLOUDS = 7;
  const cGeo = new THREE.InstancedBufferGeometry();
  cGeo.setIndex([0, 1, 2, 0, 2, 3]);
  cGeo.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
  const cPos = new Float32Array(CLOUDS * 3);
  const cMisc = new Float32Array(CLOUDS * 4);
  const cCol = new Float32Array(CLOUDS * 3);
  const tints = ["#2b6b80", "#4b3f96", "#22406e", "#2b6b80", "#5a3d58", "#365b8a", "#4b3f96"].map((h) => new THREE.Color(h));
  for (let i = 0; i < CLOUDS; i++) {
    const a = 2 * Math.PI * hash01("cloud" + i, Math.round(seed * 10));
    const y = (hash01("cloud" + i, 3) - 0.5) * 1.1;
    const dist = 300 + 320 * hash01("cloud" + i, 4);
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    cPos.set([Math.cos(a) * r * dist, y * dist, Math.sin(a) * r * dist], i * 3);
    // each cloud a long thin streak of gas (aspect 0.22-0.36), never a round glow that could read as a body
    cMisc.set([dist * (0.8 + 0.5 * hash01("cloud" + i, 5)), 2 * Math.PI * hash01("cloud" + i, 6), 0.55 + 0.45 * hash01("cloud" + i, 7), 0.22 + 0.14 * hash01("cloud" + i, 8)], i * 4);
    cCol.set([tints[i].r, tints[i].g, tints[i].b], i * 3);
  }
  cGeo.setAttribute("iPos", new THREE.InstancedBufferAttribute(cPos, 3));
  cGeo.setAttribute("iMisc", new THREE.InstancedBufferAttribute(cMisc, 4));
  cGeo.setAttribute("iColor", new THREE.InstancedBufferAttribute(cCol, 3));
  cGeo.instanceCount = CLOUDS;
  const cloudMat = new THREE.ShaderMaterial({
    uniforms: { tCloud: { value: cloudRT.texture }, uTime: stage.uniforms.uTime, uGain: { value: 0.22 } },
    vertexShader: `
      attribute vec3 iPos; attribute vec4 iMisc; attribute vec3 iColor;
      uniform float uTime;
      varying vec2 vA; varying vec2 vB; varying vec3 vColor; varying float vAlpha;
      void main() {
        vec4 mv = modelViewMatrix * vec4(iPos, 1.0);
        float ca = cos(iMisc.y * 0.7); float sa = sin(iMisc.y * 0.7);
        vec2 q = vec2(position.x, position.y * iMisc.w) * iMisc.x;
        mv.xy += vec2(ca * q.x - sa * q.y, sa * q.x + ca * q.y);
        gl_Position = projectionMatrix * mv;
        float r1 = iMisc.y + uTime * 0.004; float r2 = -iMisc.y * 1.3 - uTime * 0.003;
        vec2 p = position.xy;
        vA = vec2(cos(r1) * p.x - sin(r1) * p.y, sin(r1) * p.x + cos(r1) * p.y) * 0.5 + 0.5;
        vB = vec2(cos(r2) * p.x - sin(r2) * p.y, sin(r2) * p.x + cos(r2) * p.y) * 0.42 + 0.5;
        vColor = iColor; vAlpha = iMisc.z;
      }`,
    fragmentShader: `
      uniform sampler2D tCloud; uniform float uGain;
      varying vec2 vA; varying vec2 vB; varying vec3 vColor; varying float vAlpha;
      void main() {
        vec4 a = texture2D(tCloud, vA); vec4 b = texture2D(tCloud, vB);
        float d = a.r * 0.65 + b.r * 0.45 + (a.g + b.g) * 0.35;
        gl_FragColor = vec4(vColor * d * vAlpha * uGain * min(a.b, 1.0), 1.0);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const clouds = new THREE.Mesh(cGeo, cloudMat);
  clouds.frustumCulled = false;
  clouds.renderOrder = -16;
  group.add(clouds);

  // The dome sits at the camera (in the group's frame: a view may turn the whole sky).
  const camLocal = new THREE.Vector3();
  const invTurn = new THREE.Quaternion();
  const offF = stage.onFrame(() => {
    camLocal.copy(stage.camera.position).applyQuaternion(invTurn);
    dome.position.copy(camLocal);
    if (lens > 0) { // the reference lens: the view's direction in the sky's frame, and how much longer this lens is
      const zoom = Math.tan(THREE.MathUtils.degToRad(lens) / 2) / Math.tan(THREE.MathUtils.degToRad(stage.camera.fov) / 2);
      skyMat.uniforms.uZoom.value = zoom;
      stage.camera.getWorldDirection(skyMat.uniforms.uFwd.value).applyQuaternion(invTurn);
      cloudFade = Math.min(1, 1 / zoom);
      cloudMat.uniforms.uGain.value = cloudGain * cloudFade;
    }
  });
  let volumetric = true;
  let lens = 0;
  let cloudGain = cloudMat.uniforms.uGain.value;
  let cloudFade = 1; // the clouds are real billboards: a longer lens than the reference fades them by the same ratio
  const offQ = stage.onQuality((q) => { group.visible = true; clouds.visible = volumetric && q.backdrop; });
  return {
    object: group,
    setVolumetric(on) {
      volumetric = Boolean(on);
      clouds.visible = volumetric && stage.quality.backdrop;
      skyMat.uniforms.uDrift.value = volumetric ? 1 : 0;
    },
    setGain(g) { skyMat.uniforms.uGain.value = g; },
    setCloudGain(g) { cloudGain = g; cloudMat.uniforms.uGain.value = g * cloudFade; },
    // Show the sky as a lens of this many degrees would (0: as the camera's own lens does).
    setLens(fov) { lens = fov > 0 ? fov : 0; if (!lens) { skyMat.uniforms.uZoom.value = 1; cloudFade = 1; cloudMat.uniforms.uGain.value = cloudGain; } },
    // Turn the whole sky (the Web looks down on its disc: it turns the nebula pools into view).
    setOrientation(q) { group.quaternion.copy(q); invTurn.copy(q).invert(); },
    dispose() {
      offF(); offQ(); sky.dispose(); cloudRT.dispose();
      dome.geometry.dispose(); skyMat.dispose(); cGeo.dispose(); cloudMat.dispose();
    },
  };
}

// skyTurn: the rotation carrying the camera frame (fromDir toward the camera, fromUp its screen-up) onto
// another; premultiply a sky's orientation with it and the new frame sees what the old one saw.
const turnM = new THREE.Matrix4();
const turnQ = new THREE.Quaternion();
const turnO = new THREE.Vector3();
export function skyTurn(fromDir, fromUp, toDir, toUp, out = new THREE.Quaternion()) {
  turnQ.setFromRotationMatrix(turnM.lookAt(fromDir, turnO, fromUp)).invert();
  return out.setFromRotationMatrix(turnM.lookAt(toDir, turnO, toUp)).multiply(turnQ);
}

/* createGlintField(stage, capacity) → glints (foreground: memory light)
   Small four-point glints (a crisp cross with a bright core), never balls: the user's own
   words on the timeline, the scanning tip of a memory as it materialises.
   glints.set(i, {position, size (CSS px), color, alpha}) · setCount(n) · commit() · object · dispose() */
export function createGlintField(stage, capacity = 256) {
  const pos = new Float32Array(capacity * 3);
  const colr = new Float32Array(capacity * 3);
  const misc = new Float32Array(capacity * 2);
  const geo = new THREE.BufferGeometry();
  const aPos = new THREE.BufferAttribute(pos, 3).setUsage(THREE.DynamicDrawUsage);
  const aCol = new THREE.BufferAttribute(colr, 3).setUsage(THREE.DynamicDrawUsage);
  const aMisc = new THREE.BufferAttribute(misc, 2).setUsage(THREE.DynamicDrawUsage);
  geo.setAttribute("position", aPos);
  geo.setAttribute("aColor", aCol);
  geo.setAttribute("aMisc", aMisc);
  geo.setDrawRange(0, 0);
  const mat = new THREE.ShaderMaterial({
    uniforms: { uDpr: { value: 1 }, uTime: stage.uniforms.uTime },
    vertexShader: `
      attribute vec3 aColor; attribute vec2 aMisc; uniform float uDpr;
      varying vec3 vColor; varying float vA;
      void main() {
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        gl_PointSize = aMisc.x * uDpr;
        vColor = aColor; vA = aMisc.y;
      }`,
    fragmentShader: COMIC ? GLINT_FRAG : `
      varying vec3 vColor; varying float vA;
      void main() {
        vec2 d = (gl_PointCoord - 0.5) * 2.0;
        // An anamorphic sparkle: a long thin horizontal streak, a short faint vertical one and only a
        // pinpoint centre, so it never reads as a ball (a body).
        float streak = exp(-abs(d.y) * 46.0) * exp(-abs(d.x) * 2.4);
        float spike = exp(-abs(d.x) * 40.0) * exp(-abs(d.y) * 7.0) * 0.32;
        float core = exp(-dot(d, d) * 140.0) * 0.6;
        float a = (streak + spike + core) * vA;
        gl_FragColor = vec4(vColor * a * 1.6, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, mat);
  points.frustumCulled = false;
  points.renderOrder = 5;
  const offF = stage.onFrame(() => { mat.uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  let count = 0;
  return {
    object: points,
    set(i, { position, size = 10, color, alpha = 1 }) {
      pos[i * 3] = position.x; pos[i * 3 + 1] = position.y; pos[i * 3 + 2] = position.z;
      colr[i * 3] = color.r; colr[i * 3 + 1] = color.g; colr[i * 3 + 2] = color.b;
      misc[i * 2] = size; misc[i * 2 + 1] = alpha;
    },
    setCount(n) { count = Math.min(n, capacity); geo.setDrawRange(0, count); },
    get count() { return count; },
    commit() { aPos.needsUpdate = true; aCol.needsUpdate = true; aMisc.needsUpdate = true; },
    dispose() { offF(); geo.dispose(); mat.dispose(); },
  };
}

/* createDissolveDust(stage, capacity) → dust (foreground: memory light)
   A past memory dissolving: grains leave the arc and drift outward, fading, in a slow loop.
   dust.set(i, {offset (from the centre), dir (outward unit), color, alpha}) · setCenter(v)
   (all grains move with their planet) · setCount(n) · commit() · object · dispose() */
export function createDissolveDust(stage, capacity = 1024) {
  const base = new Float32Array(capacity * 3);
  const dir = new Float32Array(capacity * 3);
  const colr = new Float32Array(capacity * 4);
  const seeds = new Float32Array(capacity * 2);
  for (let i = 0; i < capacity; i++) { seeds[i * 2] = hash01("d" + i, 1); seeds[i * 2 + 1] = hash01("d" + i, 2); }
  const geo = new THREE.BufferGeometry();
  const aBase = new THREE.BufferAttribute(base, 3).setUsage(THREE.DynamicDrawUsage);
  const aDir = new THREE.BufferAttribute(dir, 3).setUsage(THREE.DynamicDrawUsage);
  const aCol = new THREE.BufferAttribute(colr, 4).setUsage(THREE.DynamicDrawUsage);
  geo.setAttribute("position", aBase);
  geo.setAttribute("aDir", aDir);
  geo.setAttribute("aColor", aCol);
  geo.setAttribute("aSeed", new THREE.BufferAttribute(seeds, 2));
  geo.setDrawRange(0, 0);
  const mat = new THREE.ShaderMaterial({
    uniforms: { uTime: stage.uniforms.uTime, uCenter: { value: new THREE.Vector3() }, uDpr: { value: 1 } },
    vertexShader: `
      attribute vec3 aDir; attribute vec4 aColor; attribute vec2 aSeed;
      uniform float uTime; uniform vec3 uCenter; uniform float uDpr;
      varying vec4 vColor;
      void main() {
        float life = fract(aSeed.x + uTime * (0.04 + 0.05 * aSeed.y));
        vec3 p = uCenter + position + aDir * life * (0.5 + 1.1 * aSeed.y);
        p += vec3(sin(uTime * 0.3 + aSeed.x * 40.0), cos(uTime * 0.25 + aSeed.y * 40.0), sin(uTime * 0.2 + aSeed.x * 17.0)) * 0.08 * life;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        gl_PointSize = (1.2 + 1.4 * aSeed.y) * uDpr;
        vColor = vec4(aColor.rgb, aColor.a * sin(3.14159265 * life) * (1.0 - 0.5 * life));
      }`,
    fragmentShader: `
      varying vec4 vColor;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float a = exp(-dot(d, d) * 14.0) * vColor.a;
        gl_FragColor = vec4(vColor.rgb * a * 1.4, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, mat);
  points.frustumCulled = false;
  points.renderOrder = 2;
  const offF = stage.onFrame(() => { mat.uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  let count = 0;
  return {
    object: points,
    set(i, { offset, dir: d, color, alpha = 1 }) {
      base[i * 3] = offset.x; base[i * 3 + 1] = offset.y; base[i * 3 + 2] = offset.z;
      dir[i * 3] = d.x; dir[i * 3 + 1] = d.y; dir[i * 3 + 2] = d.z;
      colr[i * 4] = color.r; colr[i * 4 + 1] = color.g; colr[i * 4 + 2] = color.b; colr[i * 4 + 3] = alpha;
    },
    setCenter(v) { mat.uniforms.uCenter.value.copy(v); },
    setCount(n) { count = Math.min(n, capacity); geo.setDrawRange(0, count); },
    get count() { return count; },
    commit() { aBase.needsUpdate = true; aDir.needsUpdate = true; aCol.needsUpdate = true; },
    dispose() { offF(); geo.dispose(); mat.dispose(); },
  };
}

/* Memories first ---------------------------------------------------------------------------
   The line encoding (an arc belongs to the planet it circles; a strand's ends ARE its
   entities) with legibility: memories outshine planets, every entity has an identity hue
   that its memories carry, memories can be counted, and the web is bundled, not a hairball. */

/* The size a body is DRAWN at: a narrow range, so planets stay calm anchors and the memory
   light is what the eye goes to (planetRadius still drives the web's layout spacing). */
export function bodyRadius(mass) {
  return Math.min(1.05, 0.36 + 0.07 * Math.sqrt(Math.max(0, mass)));
}

/* entityHues(data) → {colors: THREE.Color[] by entity index, css: Map(id → "#rrggbb"), index: Map(id → k)}
   Every entity's stable identity hue (hues.js, shared with the console's Memories table): the
   planet's rim light, the swatch on its label, the tint of its arcs, its end of every strand and
   its chip on the card. Cached per data object. */
const hueCache = new WeakMap();
export function entityHues(data) {
  let out = hueCache.get(data);
  if (out) { return out; }
  const specs = hueSpecs(data);
  const index = new Map(data.entities.map((e, k) => [e.id, k]));
  const colors = [];
  const css = hueCss(data, specs);
  data.entities.forEach((e) => {
    const spec = specs.get(e.id);
    const c = new THREE.Color();
    if (spec) { c.setRGB(...oklchLinear(...spec), THREE.LinearSRGBColorSpace); } else { c.set(USER_HUE); }
    colors.push(c);
  });
  out = { colors, css, index };
  hueCache.set(data, out);
  return out;
}

/* A memory statement shortened for a floating snippet (an ellipsis when cut). */
export function snippetText(statement) {
  let s = String(statement || "").trim().replace(/[.。]$/, "");
  const cjk = /[㐀-鿿]/.test(s);
  const max = cjk ? 15 : 34;
  if (s.length <= max) { return s; }
  if (cjk) { return s.slice(0, max) + "…"; }
  let cut = s.lastIndexOf(" ", max);
  if (cut < max * 0.6) { cut = max; }
  return s.slice(0, cut).replace(/[,;:(]+$/, "") + "…";
}

/* Strength in three clear steps (0 faint, 1 medium, 2 strong): a stub's thickness and
   brightness step together, so a strong memory reads as strong at a glance. */
export function lineStep(st) { const s = st.value; return s >= 0.6 ? 2 : s >= 0.36 ? 1 : 0; }
export const STRAND_STEP = Object.freeze({
  width: [0.05, 0.075, 0.105],
  bright: [0.34, 0.56, 0.86],  // modest: a bundle's strands add up, and its hues must not wash out to white
});
/* strandLookPlus(st, out): the steps above with status applied (past: thin and faded; possibly
   outdated: soft). */
export function strandLookPlus(st, out = {}) {
  const k = lineStep(st);
  const past = st.status === "past";
  const hazy = st.status === "possibly_outdated";
  out.step = k;
  out.width = STRAND_STEP.width[k] * (past ? 0.65 : 1);
  out.brightness = STRAND_STEP.bright[k] * (past ? 0.35 : hazy ? 0.65 : 1);
  out.haze = hazy ? 1 : past ? 0.35 : 0;
  return out;
}

/* createStrandField(stage, capacity) → field
   Crisp memory strands: one quadratic ribbon per memory (or per branch of a memory of three or
   more), a steady bright core with a thin soft edge and a slow bead of light, its colour a
   GRADIENT from one end's hue to the other's, so its entities read from its colours as well as
   its ends. Never stardust: memory is the only crisp light.
   field.set(i, {p0, p1, p2, colA, colB, width, brightness, haze, highlight, seed, birth, fadeA, fadeB, pick})
       fadeA/fadeB 0..1: soften the start/end (1 at a junction or a planet's surface); pick: priority
       (fadeB 0.3 marks a dashed trail instead: a tie still held with no new memory since, universe.js)
   field.setCount(n) · commit() · pick(x, y, tolPx) → index or -1 (field.pickedPoint): any strand drawn,
       a higher pick priority first, then the closest ·
   field.pointOn(i, t, out) · object · dispose() */
export function createStrandField(stage, capacity = 1024, { calm = false } = {}) { // calm: no travelling beads or shimmer (the 3D lanes: nothing twinkles behind them)
  const SEG = 40;
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex(stripIndex(SEG));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SEG + 1) * 2 * 3), 3));
  geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(SEG), 2));
  const attr = (name, size) => {
    const a = new THREE.InstancedBufferAttribute(new Float32Array(capacity * size), size);
    a.setUsage(THREE.DynamicDrawUsage);
    geo.setAttribute(name, a);
    return a;
  };
  const iP0 = attr("iP0", 3);
  const iP1 = attr("iP1", 3);
  const iP2 = attr("iP2", 3);
  const iColA = attr("iColA", 3);
  const iColB = attr("iColB", 3);
  const iLook = attr("iLook", 4);  // width, brightness, haze, highlight
  const iMisc = attr("iMisc", 4);  // seed, birth, fadeA, fadeB
  geo.instanceCount = 0;
  const uniforms = ribbonUniforms(stage, { maxPx: 9, nearFade: 1.6 });
  uniforms.uCalm = { value: calm ? 1 : 0 };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec2 aUV;
      attribute vec3 iP0; attribute vec3 iP1; attribute vec3 iP2;
      attribute vec3 iColA; attribute vec3 iColB; attribute vec4 iLook; attribute vec4 iMisc;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying vec4 vMisc; varying float vLen;
      ${RIBBON_GLSL}
      void main() {
        float t = aUV.x; float s = 1.0 - t;
        vec3 p = s * s * iP0 + 2.0 * s * t * iP1 + t * t * iP2;
        vec3 tangent = 2.0 * s * (iP1 - iP0) + 2.0 * t * (iP2 - iP1);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        vec3 tv = normalize((modelViewMatrix * vec4(tangent, 0.0)).xyz + vec3(1e-6));
        float energy;
        float width = iLook.x * (2.6 + iLook.z * 1.6);
        mv.xyz += ribbonOffset(mv, tv, aUV.y, width, energy);
        gl_Position = projectionMatrix * mv;
        vUV = aUV; vHaze = iLook.z; vHi = iLook.w; vMisc = iMisc;
        vColor = mix(iColA, iColB, smoothstep(0.3, 0.7, t)); // each end keeps its entity's hue over its outer 30%
        vAlpha = iLook.y * energy;
        vLen = length(iP2 - iP0);
      }`,
    fragmentShader: PIXEL ? PIXEL_STRAND_FRAG : COMIC ? STRAND_FRAG : `
      uniform float uTime; uniform vec3 uAmber; uniform float uCalm;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying vec4 vMisc; varying float vLen;
      ${BIRTH_GLSL}
      void main() {
        float v = vUV.y;
        if (abs(vMisc.w - 0.3) < 0.01) { // a tie still held, no new memory since: a faint dotted trail of light to now (still)
          float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
          float d = abs(fract(vUV.x * lpx / 9.0) - 0.5) * 9.0; // px from the nearest dot, one every 9 px
          float dotA = (1.0 - smoothstep(1.0, 2.0, d)) * exp(-v * v * 3.0);
          float ta = vAlpha * dotA * mix(1.0, 0.8, vUV.x); // a little fainter toward now
          gl_FragColor = vec4(vColor * ta, ta);
          return;
        }
        float core = exp(-v * v * mix(16.0, 4.5, vHaze));
        float edge = exp(-v * v * 2.2) * 0.16;
        float seed = vMisc.x;
        float shimmer = 1.0 - (1.0 - uCalm) * (0.08 - 0.08 * sin(uTime * 1.1 + seed * 40.0 + vUV.x * 9.0));
        float bead = (1.0 - uCalm) * pow(fract(vUV.x * 1.2 - uTime * 0.07 + seed), 18.0) * 0.7;
        float pulse = step(0.5, vHi) * (1.0 - step(1.5, vHi)) * pow(fract(vUV.x - uTime * 0.5), 14.0) * 2.5;
        float startFade = mix(1.0, smoothstep(0.0, 0.1, vUV.x), vMisc.z);
        float endFade = mix(1.0, smoothstep(1.0, 0.9, vUV.x), vMisc.w);
        float flare;
        float drawn = birthMask(vUV.x, uTime - vMisc.y, seed, uTime, flare);
        float a = vAlpha * startFade * endFade * (drawn * ((core + edge) * shimmer + core * (bead + pulse)) + core * flare * 1.4);
        vec3 c = mix(vColor, uAmber, step(1.5, vHi) * 0.85);
        c += vec3(core * core * 0.04); // a hint of white in the core only: the hues must stay hues
        gl_FragColor = vec4(c * a, a);
      }`,
    transparent: true, depthWrite: false, blending: COMIC || PIXEL ? THREE.NormalBlending : THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 2;
  const offFrame = trackPxScale(stage, uniforms);
  const P = new Float32Array(capacity * 9);   // control points, for picking
  const vis = new Float32Array(capacity);     // brightness, for picking (nothing hidden is picked; every strand drawn is)
  const pri = new Uint8Array(capacity);       // pick priority: within the tolerance a higher one wins, then the closest
  let count = 0;
  let written = 0; // slots written since the last upload
  const attrs = [iP0, iP1, iP2, iColA, iColB, iLook, iMisc];
  const tmp = new THREE.Vector3();
  const screen = {};
  let px = 0;
  let py = 0;
  function pointOn(i, t, out = new THREE.Vector3()) {
    const s = 1 - t;
    const o = i * 9;
    return out.set(
      s * s * P[o] + 2 * s * t * P[o + 3] + t * t * P[o + 6],
      s * s * P[o + 1] + 2 * s * t * P[o + 4] + t * t * P[o + 7],
      s * s * P[o + 2] + 2 * s * t * P[o + 5] + t * t * P[o + 8]);
  }
  // A quick reject for picking: in front of the camera a strand lies inside its control points' box on screen.
  const ctl = {};
  function farFrom(i, x, y, tol) {
    let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity;
    for (let c = 0; c < 9; c += 3) {
      stage.project(tmp.set(P[i * 9 + c], P[i * 9 + c + 1], P[i * 9 + c + 2]), ctl);
      if (!(ctl.depth > 0)) { return false; }
      x0 = Math.min(x0, ctl.x); x1 = Math.max(x1, ctl.x); y0 = Math.min(y0, ctl.y); y1 = Math.max(y1, ctl.y);
    }
    return x < x0 - tol || x > x1 + tol || y < y0 - tol || y > y1 + tol;
  }
  const field = {
    object: mesh,
    pickedPoint: new THREE.Vector3(),
    pickedT: 0,
    set(i, { p0, p1, p2, colA, colB, width, brightness, haze = 0, highlight = 0, seed = 0, birth = -1e6, fadeA = 1, fadeB = 1, pick = 0 }) {
      if (i >= capacity) { return; }
      iP0.setXYZ(i, p0.x, p0.y, p0.z);
      iP1.setXYZ(i, p1.x, p1.y, p1.z);
      iP2.setXYZ(i, p2.x, p2.y, p2.z);
      const o = i * 9;
      P[o] = p0.x; P[o + 1] = p0.y; P[o + 2] = p0.z; P[o + 3] = p1.x; P[o + 4] = p1.y; P[o + 5] = p1.z;
      P[o + 6] = p2.x; P[o + 7] = p2.y; P[o + 8] = p2.z;
      iColA.setXYZ(i, colA.r, colA.g, colA.b);
      iColB.setXYZ(i, colB.r, colB.g, colB.b);
      iLook.setXYZW(i, width, brightness, haze, highlight);
      iMisc.setXYZW(i, seed, birth, fadeA, fadeB);
      vis[i] = brightness;
      pri[i] = pick;
      if (i >= written) { written = i + 1; }
    },
    setHighlight(i, h) { if (i < count) { iLook.setW(i, h); if (i >= written) { written = i + 1; } } },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { written = uploadPrefix(attrs, Math.max(written, count)); },
    pointOn,
    pick(x, y, tolPx = 6) {
      let best = -1;
      let bestD = Infinity;
      let bestP = -1;
      for (let i = 0; i < count; i++) {
        if (vis[i] <= 0 || pri[i] < bestP) { continue; }
        if (farFrom(i, x, y, tolPx)) { continue; }
        let prev = false;
        for (let k = 0; k <= 12; k++) { // from its start: a lane's first stretch and a tick's foot answer too
          const t = (k / 12) * 0.96;
          stage.project(pointOn(i, t, tmp), screen);
          if (prev && screen.visible) {
            const hit = distToSegment(x, y, px, py, screen.x, screen.y);
            if (hit.d < tolPx && (pri[i] > bestP || hit.d < bestD)) { bestD = hit.d; bestP = pri[i]; best = i; field.pickedT = t - (1 - hit.k) * (0.96 / 12); }
          }
          prev = screen.visible; px = screen.x; py = screen.y;
        }
      }
      if (best >= 0) { pointOn(best, field.pickedT, field.pickedPoint); }
      return best;
    },
    dispose() { offFrame(); geo.dispose(); material.dispose(); },
  };
  return field;
}

/* countLabel(t, name, own, shared) → "Tim · 5 + 8 shared"
   A planet's label counts its own memories (the arcs on its ring, which can be counted against
   it) and then its shared ones (strands, mostly hidden in the calm default). */
export function countLabel(t, name, own, shared) {
  if (!shared) { return `${name} · ${own}`; }
  if (!own) { return t("label.shared_only", { name, shared }); }
  return t("label.counts", { name, own, shared });
}
