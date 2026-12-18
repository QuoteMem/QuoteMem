/* QuoteMem memory universe: the Memory web's scene kit, kept apart from common.js so the
   Memory web keeps its own look. Its additions to the shared vocabulary below: the user's home
   planet (createPlanet hands it to home.js, shared with the Universe), a picked planet's
   rim colour (setEmphasis(value, color)), its numbered label badge (mark), a bolder selected label
   (strong), names trying the other sides of their body (around, for the web in 2D), labels keeping
   off the star's disc (keepOff, for the free orbit), stage.flying (the free orbit waits on a
   flight), and the planets' limb (createPlanet: a soft halo and a faint limb light, never a bright
   pale edge, which reads as a shell).
   The Universe builds on common.js.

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
               faint distant galaxy and nebula backdrop (createBackdrop).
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
import { OutputPass } from "./three.js";
import { ShaderPass } from "./three.js";
import { Pass, FullScreenQuad } from "./three.js";
import { COMIC, PIXEL, stageTime } from "./skin.js";
import { ISLES } from "./skin.js";
import { createBloom, phonePanels } from "./common.js";

/* The comic skin's drawing (comic.js) is fetched only when that skin is on: the cosmos skin
   loads nothing of it, and every use below sits behind COMIC. */
const {
  COMIC_U, comicFrame, comicPassFrame, installComicPass, ensureComicStyles, comicRibbon,
  createComicPlanet, createComicSun, ARC_FRAG, FILAMENT_FRAG, SPRITE_FRAG, COMIC_TYPE,
} = COMIC ? await import("./comic.js") : {};

/* The pixel skin's drawing (pixel.js) likewise, only when that skin is on; every use sits behind PIXEL. */
const {
  installPixelPass, ensurePixelStyles, pixelFrame, pixelArt, pixelHead, createPixelPlanet, createPixelSky, createPixelStars,
  PIXEL_TYPE, PIXEL_ARC_FRAG, PIXEL_FILAMENT_FRAG, pixelRibbon, createPixelChatter, PIXEL_FABRIC_FRAG, PIXEL_U, PIXEL_BRIDGE_GLSL,
  createPixelClouds, CONE_CAP, plankSlot, deckSlot, calendarKeys, layIsles, relaxOnScreen,
} = PIXEL ? await import("./pixel.js") : {};

/* The Cloud Isles skin: its palette (isles-skin.js) and the Memory web as a low-poly diorama of
   floating islands (isles.js), likewise only when that skin is on; every use sits behind ISLES. */
const { ISLES_TYPE } = ISLES ? await import("./isles-skin.js") : {};
const { createIslePlanet, setupIsleRenderer, isleFacing, isleRender, isleSoftwareGL } = ISLES ? await import("./isles.js") : {};
const ISLE_ICONS = ISLES ? await import("./isles-icons.js") : null; // the name plates' type icons

export { THREE };

export const DAY = 86400000;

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
  type: COMIC ? COMIC_TYPE : PIXEL ? PIXEL_TYPE : Object.freeze({ // the comic skin prints its own inks (comic.js COMIC_TYPE), same mapping
    user: "#f7ecd0", person: "#7fb6c4", pet: "#9cc9a3", place: "#8fa2dc",
    organization: "#cf9bb0", project: "#6fc8c4", group: "#ab9fd6", activity: "#d3bd92",
    object: "#9fb0bb", event: "#dc9f8b", other: "#9fb0bb",
  }),
  ...(ISLES ? { type: ISLES_TYPE } : {}), // the Cloud Isles skin paints its own colours (isles-skin.js), same mapping
});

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

export function strength(m, t) {
  const status = statusAt(m, t);
  if (status === null) { return null; }
  const q = quotesAt(m, t);
  const fQuotes = Math.min(1, Math.log1p(q.n) / Math.log1p(STRENGTH.quotesFull));
  const fRecency = Math.pow(0.5, Math.max(0, t - q.last) / DAY / STRENGTH.halfLifeDays);
  const raw = STRENGTH.base + STRENGTH.wQuotes * fQuotes + STRENGTH.wRecency * fRecency;
  return {
    value: STRENGTH.status[status] * raw, status, quotes: q.n, lastConfirmedMs: q.last,
    fQuotes, fRecency, raw, weight: STRENGTH.status[status],
  };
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

/* How strength and status look. st is a strength() result. */
export function arcLook(st) {
  const s = st.value;
  const past = st.status === "past";
  const hazy = st.status === "possibly_outdated";
  return {
    width: (0.05 + 0.16 * s) * (past ? 0.55 : 1),          // band thickness, world units
    sweep: 0.45 + 1.55 * Math.sqrt(s),                      // arc length, radians
    brightness: (0.2 + 0.85 * s) * (past ? 0.45 : hazy ? 0.75 : 1),  // the strongest bloom softly
    haze: hazy ? 1 : past ? 0.3 : 0,                         // 0 crisp … 1 blurred
    drift: past ? 1.32 : hazy ? 1.12 : 1,                    // orbit radius factor: past drifts out
  };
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
// What comes from the ids alone (lane, start, tilted axes) is worked out once per memory and entity:
// the looks are recomputed for every arc whenever the moment moves. The axes are shared; nothing
// writes to them.
const ORBIT_FIXED = new Map();
export function arcOrbit(memoryId, entityId, planetR, look, lanes = 7) {
  const key = `${memoryId}|${entityId}|${lanes}`;
  let fixed = ORBIT_FIXED.get(key);
  if (!fixed) {
    const plane = ringPlane(entityId);
    const incline = THREE.MathUtils.degToRad((hash01(memoryId, 4) - 0.5) * 10);
    const q = new THREE.Quaternion().setFromAxisAngle(plane.axisX, incline);
    fixed = {
      lane: Math.floor(hash01(memoryId, 3) * lanes), theta0: 2 * Math.PI * hash01(memoryId, 5),
      axisX: plane.axisX.clone(), axisY: plane.axisY.clone().applyQuaternion(q),
    };
    ORBIT_FIXED.set(key, fixed);
  }
  const pitch = (0.16 + 0.07 * planetR) * Math.sqrt(7 / lanes); // more lanes: the same ring width, finer spacing
  const radius = (planetR * 1.55 + 0.35 + fixed.lane * pitch) * look.drift;
  return { radius, theta0: fixed.theta0, sweep: look.sweep, axisX: fixed.axisX, axisY: fixed.axisY };
}

/* GLSL ----------------------------------------------------------------------- */

export const NOISE_GLSL = `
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
    for (int i = 0; i < 4; i++) { s += a * qmNoise(p); p = p * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5; }
    return s;
  }
`;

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

/* The lens: vignette, film grain and a light chromatic aberration toward the edges. */
const LensShader = {
  uniforms: {
    tDiffuse: { value: null },
    uTime: { value: 0 },
    uResolution: { value: new THREE.Vector2(1, 1) },
    uVignette: { value: 0.42 },
    uGrain: { value: 0.035 },
    uAberration: { value: 0.002 },
  },
  vertexShader: `
    varying vec2 vUv;
    void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: `
    uniform sampler2D tDiffuse; uniform float uTime; uniform vec2 uResolution;
    uniform float uVignette; uniform float uGrain; uniform float uAberration;
    varying vec2 vUv;
    void main() {
      vec2 d = vUv - 0.5;
      float r2 = dot(d, d);
      vec2 off = d * r2 * uAberration * 4.0;
      vec3 col = vec3(texture2D(tDiffuse, vUv + off).r, texture2D(tDiffuse, vUv).g, texture2D(tDiffuse, vUv - off).b);
      float vig = smoothstep(0.85, 0.2, sqrt(r2) * 1.15);
      col *= mix(1.0 - uVignette, 1.0, vig);
      vec2 px = floor(vUv * uResolution);
      float g = fract(sin(dot(px + fract(uTime * 7.31) * 113.0, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
      col += g * uGrain * (0.6 + 0.4 * (1.0 - dot(col, vec3(0.333))));
      gl_FragColor = vec4(col, 1.0);
    }`,
};

/* Stage --------------------------------------------------------------------------
   createStage(container, {quality, reducedMotion, fov, minDistance, maxDistance, bloomStrength}) → stage
   stage.scene · camera · controls · renderer · canvas · uniforms.uTime (frozen under reduced motion)
   stage.onFrame(fn(dt, elapsed)) → off     every frame while running
   stage.onRender(fn()) → off               just before each render, after the camera has moved
   stage.onPointer({hover(x, y), click(x, y), dblclick(x, y), leave()}) → off   (a drag is not a click)
   stage.onQuality(fn(tier)) → off          called now and whenever the tier changes
   stage.quality                            the current tier object (QUALITY.*)
   stage.setQuality("auto" | "high" | "medium" | "low")
   stage.start() / stop() / resize() / size() / render()
   stage.pxPerUnit(worldPos) · stage.project(worldPos, out) → {x, y, visible, depth} (CSS px)
   stage.flyTo(target, distance, ms)        eased move of the orbit target and camera
   stage.intro(target, distance, ms, direction, far)  a cinematic fly-in from deep space (from `far` × distance, default 5.5), ending along `direction`
                                            (default: the scaffold's view direction; skipped with reduced motion)
   stage.retargetIntro(target, distance)     a running fly-in ends there instead, its camera kept at the same share
                                            of the new distance (a view first framed at a hidden stage's size)
   stage.setIdleDrift(bool)                 slow auto-orbit after 8 s untouched (never with reduced motion)
   stage.settle()                           ends a fly-to or an intro at once, where it was going
   stage.setReducedMotion(bool) · stage.reducedMotion · stage.dispose() */
export function hasWebGL() {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch (e) { return false; }
}

// a phone, a small screen or a device with little memory (navigator.deviceMemory, where the browser tells it)
function lightDevice() {
  const coarse = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  const small = Math.min(window.innerWidth || 0, window.innerHeight || 0) < 600;
  const memory = Number(navigator.deviceMemory) || 8;
  return coarse || small || memory <= 4;
}
export function createStage(container, opts = {}) {
  // the Parallel City look draws its scene into its own multisampled target (real-post.js): its canvas needs no samples and no depth
  const renderer = new THREE.WebGLRenderer({ antialias: !opts.real, depth: !opts.real, powerPreference: "high-performance" });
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
  composer.addPass(new OutputPass());
  const lens = new ShaderPass(LensShader);
  if (opts.grain === false) { lens.uniforms.uGrain.value = 0; } // stills: grain is motion texture and bloats PNGs
  composer.addPass(lens);
  // the comic skin: no bloom, no lens; one combined print pass (comic.js)
  const comic = COMIC ? installComicPass(renderer, scene, composer, ShaderPass, { grain: opts.grain !== false }) : null;
  if (COMIC) { ensureComicStyles(); }
  // the pixel skin: no bloom, no lens; the scene drawn small, then palette, dither and outline (pixel.js)
  const pixel = PIXEL ? installPixelPass(renderer, scene) : null;
  if (PIXEL) { ensurePixelStyles(); }
  // the Cloud Isles skin: its Memory web (opts.isles) is a full-resolution diorama: no bloom, no lens, soft shadows (isles.js)
  const DIORAMA = ISLES && Boolean(opts.isles);
  if (DIORAMA) { setupIsleRenderer(renderer); }

  const uniforms = { uTime: { value: 0 } };
  const frameFns = new Set();
  const renderFns = new Set(); // just before each render, once the camera has moved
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
  if (DIORAMA && auto && isleSoftwareGL(renderer)) { tier = QUALITY.low; } // the Cloud Isles skin: a software renderer starts low (no real-time shadows)
  // the Parallel City look (opts.real): its scene costs what its pixels do, so it starts at medium and the
  // frame times move it up or down from there (opts.tiers, real-budget.js). Its plants and town are made
  // once, in full detail unless this is a phone, a small screen or a device with little memory
  if (opts.real && auto) { tier = QUALITY.medium; }
  const detail = opts.real && auto && !lightDevice() ? "high" : tier.name;
  let tierHeld = false; // while a heavy view loads, its frame times say nothing of the GPU
  const sampler = { n: 0, sum: 0, warm: 0, lo: Infinity, hi: 0, slow: 0, fast: 0, downs: 0 };
  const meter = createFrameMeter(container, Boolean(opts.debug), renderer, () => tier.name);
  let idle = false;
  let idleReady = opts.idleReady;
  let lastInput = performance.now();

  function applyQuality() {
    if (!opts.canvasRatio) { renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, tier.dpr)); }
    lens.enabled = COMIC || PIXEL ? false : tier.lens;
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
    // the Parallel City look: every tier keeps its canvas (and its cards' text) sharp and spends fewer pixels on the scene
    if (opts.canvasRatio) { renderer.setPixelRatio(opts.canvasRatio(width, height, window.devicePixelRatio)); }
    renderer.setSize(width, height, PIXEL);
    composer.setPixelRatio(renderer.getPixelRatio());
    composer.setSize(width, height);
    if (PIXEL) { pixel.setSize(); }
    lens.uniforms.uResolution.value.set(width * renderer.getPixelRatio(), height * renderer.getPixelRatio());
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    // Setting the size clears the canvas. Draw again at once, or the browser shows that cleared
    // (black) canvas for a frame: the flash seen when the quality tier or the window size changed.
    if (rendered && (!opts.real || running)) { renderOnce(); }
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
  function retargetIntro(target, distance) {
    if (!flight || flight.ease !== easeOut) { return; }
    const k = distance / Math.max(1e-6, flight.toCam.distanceTo(flight.to));
    const dir = flight.toCam.clone().sub(flight.to);
    flight.fromCam.sub(flight.from).multiplyScalar(k).add(target);
    flight.toCam.copy(target).addScaledVector(dir, k);
    flight.from.copy(target);
    flight.to.copy(target);
  }

  // The automatic tier judges the GPU from 2 s windows of frame intervals. It waits out the
  // start (shader compiles and first layouts are not the GPU's pace), drops a tier only after
  // two slow windows in a row, and ignores windows paced at a steady 1/20 or 1/15 s: that is
  // a browser throttling a page it does not show, not this GPU. It steps back up after a stretch
  // of headroom: 10 s after the first step down, twice as long after each later one, at most
  // 80 s, so it never flips between two tiers, and a passing slow stretch, early or late, never
  // leaves the view on a low tier for good.
  function sampleFrame(dt) {
    if (opts.tiers) {
      if (!auto || document.hidden || tierHeld) { opts.tiers.reset(); return; }
      const next = opts.tiers.sample(dt, tier.name);
      if (next) { tier = QUALITY[next]; applyQuality(); }
      return;
    }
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
    // Loading the town, time away and the flight back do not count as idle viewing.
    if (opts.real && (!last || flight || idleReady)) {
      lastInput = now;
      if (idleReady && idleReady()) { idleReady = null; }
    }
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
    renderFns.forEach((fn) => fn());
    const jsEnd = performance.now();
    if (DIORAMA) { isleFacing(camera); isleRender(renderer, scene, camera); } else // the Cloud Isles Memory web: no post pass
    if (PIXEL) { pixelFrame(camera); pixel.render(camera); } else { composer.render(dt); }
    sampleFrame(raw || dt);
    meter.frame(raw, jsEnd - cpuStart, performance.now() - jsEnd);
    if (!rendered) { rendered = true; firstFrameFns.forEach((fn) => fn()); }
  }

  function renderOnce() {
    if (opts.real) {
      if (container.hidden || document.hidden || renderer.getContext().isContextLost()) { return; }
      renderer.info.reset();
    }
    if (PIXEL) { pixel.bind(); }
    if (COMIC) { comicFrame(renderer, width, height, elapsed, reduced); comicPassFrame(comic, renderer, width, height, reduced); }
    controls.update();
    frameFns.forEach((fn) => fn(0, elapsed));
    renderFns.forEach((fn) => fn());
    if (DIORAMA) { isleFacing(camera); isleRender(renderer, scene, camera, true); } else // the Cloud Isles Memory web: no post pass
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
    scene, camera, controls, renderer, composer, bloom, lens, canvas, uniforms,
    isles: DIORAMA, // the Cloud Isles Memory web (createPlanet draws its subjects as islands)
    get flying() { return Boolean(flight); }, // the Memory web's free orbit waits while an intro or fly-to owns the camera
    onFrame(fn) { frameFns.add(fn); return () => frameFns.delete(fn); },
    onRender(fn) { renderFns.add(fn); return () => renderFns.delete(fn); },
    onFirstFrame(fn) { if (rendered) { fn(); } else { firstFrameFns.add(fn); } },
    onPointer(handlers) { pointerFns.add(handlers); return () => pointerFns.delete(handlers); },
    onQuality(fn) { qualityFns.add(fn); fn(tier); return () => qualityFns.delete(fn); },
    stats: () => meter.stats(),
    resetStats: () => meter.reset(),
    get quality() { return tier; },
    detail, // the tier what is made once at load is made for
    holdTier(value) { tierHeld = Boolean(value); },
    setQuality,
    start, stop, resize, size, pxPerUnit, project, flyTo, intro, retargetIntro, render: renderOnce,
    setIdleDrift(value) { idle = Boolean(value); },
    // end a fly-to or an intro at once, where it was going
    settle() {
      if (!flight) { return; }
      controls.target.copy(flight.to);
      camera.position.copy(flight.toCam);
      flight = null;
    },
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
      scene.traverse((o) => {
        if (o.geometry && o.geometry !== SPHERE && o.geometry !== QUAD) { o.geometry.dispose(); }
        if (o.material) { (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose()); }
      });
      renderer.dispose();
      canvas.remove();
    },
  };
}

/* Starfield: three parallax shells with a gentle twinkle ------------------------
   createStarfield(stage, {seed}) → stars; stars.object; it follows the camera by itself. */
export function createStarfield(stage, { seed = 11, layers } = {}) {
  const group = new THREE.Group();
  group.name = "starfield";
  const spec = layers || [
    { count: 3200, radius: 1500, size: 1.3, parallax: 0.0, alpha: 0.75 },
    { count: 1100, radius: 800, size: 1.8, parallax: 0.05, alpha: 0.9 },
    { count: 260, radius: 420, size: 2.6, parallax: 0.14, alpha: 1.0 },
  ];
  let s = seed;
  const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  const warm = new THREE.Color(PALETTE.amberSoft);
  const cool = new THREE.Color(PALETTE.inkLight);
  const white = new THREE.Color(PALETTE.paper);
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
      uniforms: { uSize: { value: layer.size }, uAlpha: { value: layer.alpha }, uTime: timeU, uDpr: { value: 1 } },
      vertexShader: `
        attribute vec3 aColor; attribute vec2 aMag;
        uniform float uSize; uniform float uTime; uniform float uDpr;
        varying vec3 vColor; varying float vMag;
        void main() {
          float tw = 0.72 + 0.28 * sin(uTime * (0.6 + aMag.x * 1.7) + aMag.y);
          vColor = aColor; vMag = aMag.x * tw;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = uSize * uDpr * (0.7 + 1.8 * aMag.x);
        }`,
      fragmentShader: `
        uniform float uAlpha; varying vec3 vColor; varying float vMag;
        void main() {
          vec2 d = gl_PointCoord - 0.5;
          float r2 = dot(d, d);
          float a = (exp(-r2 * 22.0) + exp(-r2 * 120.0) * 0.8) * uAlpha * vMag;
          gl_FragColor = vec4(vColor * a * 2.6, a);
        }`,
      transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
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
        float g = max(dot(d, uGalaxy), 0.0);
        float core = pow(g, 900.0);
        float disc = pow(g, 160.0);
        col += uPaper * core * 0.55 + mix(uTeal, uAmber, 0.25) * disc * 0.08;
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

export function createPlanet(stage, { color = PALETTE.type.other, radius = 1, star = false, seed = "", type = "other", figure } = {}) { // figure(free): the figure a look that has people draws (figures.js)
  if (ISLES && stage.isles) { return createIslePlanet(stage, { type, hue: color, radius, id: seed, star, figure }); } // the Cloud Isles skin: a figure on its floating island (isles.js)
  if (PIXEL) { return createPixelPlanet(stage, { color, radius, id: seed, star, cone: true, figure }); } // a character on its floating island (pixel.js)
  // the user: a home planet (home.js) in the Cosmos look, the same in both views; the comic look keeps its
  // sun; the star branches below stay unused
  if (star) { return COMIC ? createComicSun(stage, { radius, seed: hash01(seed || "planet") * 40, amber: PALETTE.amber }) : createHome(stage, { radius }); }
  if (COMIC) { return createComicPlanet(stage, { color, radius, seed: hash01(seed || "planet") * 40, amber: PALETTE.amber }); }
  const group = new THREE.Group();
  const base = new THREE.Color(color);
  const uniforms = {
    uColor: { value: base.clone() },
    uAmber: { value: new THREE.Color(PALETTE.amber) },
    uEmphasis: { value: 0 },
    uDim: { value: 0 },
    uStar: { value: star ? 1 : 0 },
    uSeed: { value: hash01(seed || "planet") * 40 },
    uRadius: { value: radius },
    uTime: stage.uniforms.uTime,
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
      uniform vec3 uColor; uniform vec3 uAmber; uniform float uEmphasis; uniform float uDim;
      uniform float uStar; uniform float uSeed; uniform float uTime;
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
        vec3 col = surf * (0.05 + 0.95 * pow(diff, 1.5));
        col += uColor * pow(facing, 5.0) * 0.10;                 // faint emissive core
        // the fresnel atmosphere edge, softened (a bright pale edge
        // reads as a shell): a broad, faint limb light in the planet's own colour
        float rim = pow(1.0 - facing, 2.2);
        col += mix(uColor, vec3(1.0), 0.12) * rim * (0.16 + 0.4 * diff);
        float gran = qmFbm(vObj * 7.0 + vec3(0.0, 0.0, uTime * 0.06));
        // the softer star (never glaring): capped luminance, an even cream core,
        // limb-darkened to a warm orange, faint granulation
        vec3 starCol = mix(vec3(1.0, 0.64, 0.36) * 0.46, vec3(1.0, 0.9, 0.74) * 0.7, pow(facing, 0.45));
        starCol *= 0.95 + 0.1 * gran;
        col = mix(col, starCol, uStar);
        col += uAmber * pow(1.0 - facing, 2.4) * uEmphasis * 2.2;
        col *= 1.0 - 0.75 * uDim * (1.0 - 0.7 * uStar); // a dimmed star stays a star
        gl_FragColor = vec4(col, 1.0);
      }`,
  }));
  group.add(body);

  // Atmosphere: a camera-facing glow just outside the limb, brighter on the lit side.
  const atmosphere = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      uniform float uRadius; uniform float uStar;
      varying vec2 vP; varying vec3 vLight;
      void main() {
        float s = uRadius * mix(1.75, 2.2, uStar);
        vec4 mv = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
        mv.xy += position.xy * s;
        vP = position.xy * mix(1.75, 2.2, uStar);
        vLight = normalize((viewMatrix * vec4(normalize(${SUN_GLSL}), 0.0)).xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform vec3 uAmber; uniform float uEmphasis; uniform float uDim; uniform float uStar; uniform float uTime;
      varying vec2 vP; varying vec3 vLight;
      ${NOISE_GLSL}
      void main() {
        float r = length(vP);
        if (r < 0.98) { discard; }
        float h = r - 1.0;
        // a soft halo (softened from A: faint at the limb and gone well inside the quad, never a ring;
        // the star's corona replaces it below)
        float glow = 0.45 * exp(-h * 3.2) * (1.0 - smoothstep(0.15, 0.72, h));
        float lit = 0.45 + 0.55 * clamp(dot(normalize(vP), normalize(vLight.xy)) * 0.5 + 0.5, 0.0, 1.0);
        vec3 c = mix(uColor, vec3(1.0), 0.15) * mix(lit, 1.0, uStar) * mix(0.9, 0.6, uStar) + uAmber * uEmphasis * 1.5;
        // the softer star's corona: modest and warm, a few slow soft streamers, no glare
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
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: star ? 0.06 : 0.12,
  }));
  group.add(halo);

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
    setEmphasis(value, color = null) { uniforms.uEmphasis.value = value; uniforms.uAmber.value.set(color || PALETTE.amber); },
    setDim(value) {
      uniforms.uDim.value = value;
      halo.material.opacity = (star ? 0.06 : 0.12) * (1 - 0.8 * value);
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
  uniform vec3 uHaze;       // depth haze (stageHaze): start, end (view depth), strength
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
    energy *= 1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, -mv.z);
    return across * side * w * 0.5;
  }
`;

/* Depth haze shared by every ribbon and sprite field of a stage: far light fades into the
   dark. stageHaze(stage).value = Vector3(start, end, strength) in view depth (world units);
   strength 0 (the default) turns it off. A view sets it every frame from its focus, so the
   focused entity and a selected memory are never hazed. */
export function stageHaze(stage) {
  if (!stage.uniforms.uHaze) { stage.uniforms.uHaze = { value: new THREE.Vector3(1e6, 2e6, 0) }; }
  return stage.uniforms.uHaze;
}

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
    uHaze: stageHaze(stage),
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

/* Bodies over lines: the Memory web's lines never cross a body -----------------------------
   Every body's screen disc and its rim cover the lines round it (the bonds and their knots, the
   arcs, the wakes, the dust), whatever their depth: a line passes behind any body it has nothing to
   do with. A body's own lines are where they would be in space: the near half of its rings passes in
   front of it (ringsRound), and its bonds leave its surface, narrow there (bondsJoin). Bodies draw as before.
   createBodyMask(stage, eachBody) → mask; eachBody(visit) calls visit(position, radius, body) for every
   body drawn (world units). Just before each render (stage.onRender, the camera of that frame)
   the mask measures every body's disc on screen and prints the discs into a screen-sized mask in
   one instanced draw; a line reads it once per pixel, whatever the number of bodies. A line
   material adds mask.uniforms and wraps its fragment shader with underBodies(frag, mask);
   mask.watch(object) gives it the viewport it is drawn into (the bloom draws at its own size).
   mask.measure(camera, width, height, dpr) → [[x, y, edge, ramp], …] device px: the discs. */
// outside the silhouette, CSS px: Comic covers its ink rim (2.8 px) and ends in a hard print edge;
// Cosmos lets its faint additive dust fade out from the silhouette, more widely round a large body
const MASK_EDGE = COMIC ? { pad: 3, ramp: 1, grow: 0 } : { pad: 0.5, ramp: 2, grow: 0.12 };
const ROOT_SPREAD = 0.8; // how far from a ball's centre its bonds start, in radii (side to side)
const FOOT = COMIC ? 0.06 : 0.4; // how wide a bond is where it touches its ball (of its width on screen), and how far up it widens, in radii
const FOOT_UP = 2.4;
const COMIC_INK = "vec3(0.042, 0.005, 0.112)"; // the bonds' ink (comic.js INK.inkViolet, linear)
const BODY_MASK_GLSL = `
  uniform sampler2D uBodyMask; uniform vec4 uBodyVp; // the mask; this render's viewport (device px)
  float bodyMask() { return 1.0 - texture2D(uBodyMask, (gl_FragCoord.xy - uBodyVp.xy) / uBodyVp.zw).r; }
`;

export function createBodyMask(stage, eachBody) {
  const target = new THREE.WebGLRenderTarget(1, 1, {
    depthBuffer: false, generateMipmaps: false, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter,
  });
  const uniforms = { uBodyMask: { value: target.texture }, uBodyVp: { value: new THREE.Vector4(0, 0, 1, 1) }, uBodyDpr: { value: 1 } };
  const v = new THREE.Vector3();
  const depthOf = []; // of each disc measured: its distance, its silhouette, its body
  function measure(camera, width, height, dpr) {
    depthOf.length = 0;
    const ortho = Boolean(camera.isOrthographicCamera);
    const p11 = camera.projectionMatrix.elements[5];
    const discs = [];
    eachBody((pos, radius, body) => {
      v.copy(pos).applyMatrix4(camera.matrixWorldInverse);
      const w = -v.z;
      if (!(radius > 0) || (!ortho && w <= radius)) { return; }
      v.applyMatrix4(camera.projectionMatrix); // to NDC (divided by w)
      const r = radius * p11 * 0.5 * height / (ortho ? 1 : Math.sqrt(w * w - radius * radius)); // the silhouette
      const x = (v.x * 0.5 + 0.5) * width;
      const y = (v.y * 0.5 + 0.5) * height;
      const edge = r + MASK_EDGE.pad * dpr;
      const ramp = MASK_EDGE.ramp * dpr + MASK_EDGE.grow * r;
      const far = edge + ramp;
      if (x + far < 0 || x - far > width || y + far < 0 || y - far > height) { return; }
      discs.push([x, y, edge, ramp]);
      depthOf.push({ w, r, body });
    });
    return discs;
  }
  // How far each body stands clear of the nearer ones on screen, 1 (clear) to 0 (mostly hidden by one):
  // a ring stops at a clear body, so it can be seen, and passes by depth over what is left of a hidden one
  // (ringMask). A body more than half hidden says so (body.covered), so its name does not float on whatever hides it.
  function clearOf(discs) {
    return discs.map(([x, y], i) => {
      const me = depthOf[i];
      let hidden = 0; // the share of it that the nearer body before it most hides
      for (let j = 0; j < discs.length; j++) {
        if (depthOf[j].w >= me.w) { continue; }
        const r = depthOf[j].r;
        const d = Math.hypot(discs[j][0] - x, discs[j][1] - y);
        const along = Math.min(me.r, d + r) - Math.max(-me.r, d - r); // of its width, on the line between the two
        hidden = Math.max(hidden, along / (2 * me.r) * Math.min(1, r / me.r));
      }
      if (me.body) { me.body.covered = hidden > (me.body.covered ? 0.42 : 0.52); }
      return 1 - THREE.MathUtils.smoothstep(hidden, 0.4, 0.65);
    });
  }

  // the print: one quad per disc, its coverage kept at the maximum where discs overlap
  const scene = new THREE.Scene();
  const flat = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const material = new THREE.ShaderMaterial({
    uniforms: { uRes: { value: new THREE.Vector2(1, 1) } },
    vertexShader: `
      attribute vec4 iDisc; attribute float iClear; uniform vec2 uRes; varying vec4 vDisc; varying float vClear;
      void main() {
        vDisc = iDisc; vClear = iClear;
        gl_Position = vec4((iDisc.xy + position.xy * (iDisc.z + iDisc.w + 1.0)) / uRes * 2.0 - 1.0, 0.0, 1.0);
      }`,
    fragmentShader: `
      varying vec4 vDisc; varying float vClear;
      void main() {
        float cover = 1.0 - smoothstep(vDisc.z, vDisc.z + vDisc.w, distance(gl_FragCoord.xy, vDisc.xy));
        gl_FragColor = vec4(cover, cover, cover, cover * vClear * 0.25);
      }`,
    depthTest: false, depthWrite: false, transparent: true,
    blending: THREE.CustomBlending, blendEquation: THREE.MaxEquation, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
    blendEquationAlpha: THREE.AddEquation, blendSrcAlpha: THREE.OneFactor, blendDstAlpha: THREE.OneFactor, // the sum, a quarter each: what covers a ring besides its own body (ringMask)
  });
  let quads = null;
  function quadsFor(n) {
    if (quads && quads.geometry.attributes.iDisc.count >= n) { return quads; }
    if (quads) { scene.remove(quads); quads.geometry.dispose(); }
    const geo = new THREE.InstancedBufferGeometry();
    geo.setIndex([0, 1, 2, 0, 2, 3]);
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
    const capacity = Math.max(64, 2 ** Math.ceil(Math.log2(n)));
    geo.setAttribute("iDisc", new THREE.InstancedBufferAttribute(new Float32Array(capacity * 4), 4).setUsage(THREE.DynamicDrawUsage));
    geo.setAttribute("iClear", new THREE.InstancedBufferAttribute(new Float32Array(capacity), 1).setUsage(THREE.DynamicDrawUsage));
    quads = new THREE.Mesh(geo, material);
    quads.frustumCulled = false;
    scene.add(quads);
    return quads;
  }
  const size = new THREE.Vector2();
  const clear = new THREE.Color();
  function draw() {
    const { renderer, camera } = stage;
    renderer.getDrawingBufferSize(size);
    if (target.width !== size.x || target.height !== size.y) { target.setSize(size.x, size.y); }
    camera.updateMatrixWorld();
    const discs = measure(camera, size.x, size.y, renderer.getPixelRatio());
    const mesh = quadsFor(discs.length);
    const at = mesh.geometry.attributes.iDisc;
    discs.forEach((d, i) => at.setXYZW(i, d[0], d[1], d[2], d[3]));
    at.needsUpdate = true;
    const clear1 = mesh.geometry.attributes.iClear;
    clearOf(discs).forEach((c, i) => clear1.setX(i, c));
    clear1.needsUpdate = true;
    mesh.geometry.instanceCount = discs.length;
    material.uniforms.uRes.value.copy(size);
    const prev = renderer.getRenderTarget();
    renderer.getClearColor(clear);
    const alpha = renderer.getClearAlpha();
    renderer.setRenderTarget(target);
    renderer.setClearColor(0x000000, 0);
    renderer.clear(true, false, false);
    if (discs.length) { renderer.render(scene, flat); }
    renderer.setClearColor(clear, alpha);
    renderer.setRenderTarget(prev);
  }
  const off = stage.onRender ? stage.onRender(draw) : () => {};
  const vp = new THREE.Vector4();
  return {
    uniforms,
    measure,
    clearOf,
    watch(object) { object.onBeforeRender = (renderer) => { renderer.getCurrentViewport(vp); uniforms.uBodyVp.value.copy(vp); uniforms.uBodyDpr.value = vp.w / Math.max(1, stage.canvas ? stage.canvas.clientHeight : vp.w); }; },
    dispose() { off(); target.dispose(); material.dispose(); if (quads) { quads.geometry.dispose(); } },
  };
}

/* A body's own rings go round it: the near half of a ring passes in front of its body, the far half
   behind it. Every other body standing clear still covers both; one that is itself mostly hidden by a
   nearer body takes its true place in depth (clearOf), or a ring would break on a body behind it. The
   vertex shader hands over the body's disc (the same measure as the mask's) and whether this point of
   the ring is nearer than the body. */
const RING_BODY_VERT = `
  attribute float iBody; varying vec4 vDisc; varying float vNear;
  uniform vec4 uBodyVp; uniform float uBodyDpr;
  void ringBody(vec3 center, float viewZ) {
    vec4 c = modelViewMatrix * vec4(center, 1.0);
    vec4 p = projectionMatrix * c;
    float ortho = step(0.5, projectionMatrix[3][3]);
    float far = mix(sqrt(max(c.z * c.z - iBody * iBody, 1e-4)), 1.0, ortho);
    float r = iBody * projectionMatrix[1][1] * 0.5 * uBodyVp.w / far;
    vDisc = vec4((p.xy / p.w * 0.5 + 0.5) * uBodyVp.zw, r + ${MASK_EDGE.pad.toFixed(2)} * uBodyDpr, ${MASK_EDGE.ramp.toFixed(2)} * uBodyDpr + ${MASK_EDGE.grow.toFixed(2)} * r);
    vNear = viewZ - c.z;
  }
`;
const RING_BODY_FRAG = `
  varying vec4 vDisc; varying float vNear;
  float ringMask() {
    vec2 at = gl_FragCoord.xy - uBodyVp.xy;
    vec4 m = texture2D(uBodyMask, at / uBodyVp.zw);
    float own = 1.0 - smoothstep(vDisc.z, vDisc.z + vDisc.w, distance(at, vDisc.xy));
    float others = clamp((m.a * 4.0 - own - 0.03) / 0.94, 0.0, 1.0) * (1.0 - own); // over its own body the depth test decides
    return 1.0 - max(others, own * step(vNear, 0.0));
  }
`;
function ringsRound(frag) {
  return `${BODY_MASK_GLSL}${RING_BODY_FRAG}${frag.replace("void main()", "void qmLine()")}
  void main() { qmLine(); gl_FragColor.a *= ringMask(); }
`;
}
/* A bond joins its bodies where it would in space: it comes out of the ball at the point that faces the
   other end, each memory at a spot of its own there (the curve starts inside the ball, a little off its
   centre). A bond that comes toward the viewer leaves from the face one sees, one that goes away is
   hidden by the ball until it clears its edge. Bodies it does not join still cover it. A radius given
   below zero: this bond keeps off that ball's face and starts at its edge (so a ball with thousands of
   bonds is not buried under them; web.js FACE_BONDS). */
const BOND_BODY_VERT = `
  attribute vec2 iBody; varying vec4 vBodyA; varying vec4 vBodyB; varying vec3 vDiscA; varying vec3 vDiscB; varying vec3 vMv; varying vec2 vEdge;
  uniform vec4 uBodyVp;
  vec3 bodyDisc(vec4 b) { // a ball (view centre, radius) on screen: its centre and silhouette, px
    vec4 p = projectionMatrix * vec4(b.xyz, 1.0);
    float far = mix(sqrt(max(b.z * b.z - b.w * b.w, 1e-4)), 1.0, step(0.5, projectionMatrix[3][3]));
    return vec3((p.xy / p.w * 0.5 + 0.5) * uBodyVp.zw, b.w * projectionMatrix[1][1] * 0.5 * uBodyVp.w / far);
  }
  float foot(vec3 p, vec3 c, float r) { // narrow where it touches the ball, its full width a little way out
    return r > 1e-4 ? mix(${FOOT.toFixed(2)}, 1.0, smoothstep(0.0, ${FOOT_UP.toFixed(2)} * r, distance(p, c) - r)) : 1.0;
  }
  vec3 footed(vec3 offset, vec3 p, float viewZ, vec3 a, vec3 b) { // never thinner than a hairline
    float px = 2.0 * length(offset) * uPxScale / max(-viewZ, 1e-3);
    return offset * max(min(foot(p, a, abs(iBody.x)), foot(p, b, abs(iBody.y))), min(1.0, 1.6 / max(px, 1e-3)));
  }
  vec3 bondRoot(float seed, float k) { // where in the ball this memory's bond starts, in radii
    return (fract(sin(vec3(12.9898, 78.233, 37.719) * (seed * 91.7 + k)) * 43758.5453) - 0.5) * ${ROOT_SPREAD.toFixed(2)};
  }
`;
const BOND_BODY_FRAG = `
  varying vec4 vBodyA; varying vec4 vBodyB; varying vec3 vDiscA; varying vec3 vDiscB; varying vec3 vMv; varying vec2 vEdge;
  uniform float uBodyDpr;
  float discCover(vec2 at, vec4 b, vec3 d) {
    float edge = d.z + ${MASK_EDGE.pad.toFixed(2)} * uBodyDpr;
    return step(1e-4, b.w) * (1.0 - smoothstep(edge, edge + ${MASK_EDGE.ramp.toFixed(2)} * uBodyDpr + ${MASK_EDGE.grow.toFixed(2)} * d.z, distance(at, d.xy)));
  }
  float behind(vec4 b) { return 1.0 - smoothstep(-0.15, 0.15, (vMv.z - b.z) / max(b.w, 1e-4)); }
  float above(vec4 b) { return b.w > 1e-4 ? (length(vMv - b.xyz) - b.w) / b.w : 1e3; } // over the surface, in radii
  float bondMask() {
    vec2 at = gl_FragCoord.xy - uBodyVp.xy;
    float a = discCover(at, vBodyA, vDiscA);
    float b = discCover(at, vBodyB, vDiscB);
    float others = clamp((texture2D(uBodyMask, at / uBodyVp.zw).a * 4.0 - a - b - 0.03) / 0.94, 0.0, 1.0) * (1.0 - max(a, b));
    return 1.0 - max(others, max(a * max(behind(vBodyA), vEdge.x), b * max(behind(vBodyB), vEdge.y)));
  }
  void bondSkin(inout vec4 c) { // at the surface
    float d = min(above(vBodyA), above(vBodyB));
    ${COMIC ? `float fw = max(fwidth(d), 1e-4);
    c.rgb = mix(${COMIC_INK}, c.rgb, smoothstep(1.5, 2.5, d / (fw * max(uBodyDpr, 1.0)))); // the stroke's ink edge closes round its foot
    c.a *= smoothstep(0.0, 1.0, d / fw);` : `c.rgb *= 1.0 + 2.2 * exp(-max(d, 0.0) * 8.0); // the light gathers where it touches
    c *= smoothstep(0.0, 0.07, d);`}
  }
`;
function bondsJoin(frag) {
  return `${BODY_MASK_GLSL}${BOND_BODY_FRAG}${frag.replace("void main()", "void qmLine()")}
  void main() { qmLine(); gl_FragColor.a *= bondMask(); bondSkin(gl_FragColor); }
`;
}
// a line's fragment shader under the bodies: its alpha is cut inside every disc (additive and
// normal blending alike take the colour through the alpha); without a mask it is unchanged
export function underBodies(frag, mask) {
  if (!mask) { return frag; }
  return `${BODY_MASK_GLSL}${frag.replace("void main()", "void qmLine()")}
  void main() { qmLine(); gl_FragColor.a *= bodyMask();${PIXEL ? " if (gl_FragColor.a < 0.5) { discard; }" : ""} }
`;
}

/* Ring arcs: memories about one entity ------------------------------------------
   createArcField(stage, capacity, {mask}) → field (mask: createBodyMask, the arcs pass behind bodies, and round their own)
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
export function createArcField(stage, capacity = 512, { mask = null } = {}) {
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
  const round = Boolean(mask) && !PIXEL; // the near half of a ring passes in front of its own body (ringsRound)
  const iBody = round ? attr("iBody", 1) : null; // the body's radius
  const iOwnW = PIXEL ? attr("iOwnW", 1) : null; // the pixel skin: 1 for the user's own words (gold coins), told by the caller, never by the hue
  geo.instanceCount = 0;

  const uniforms = ribbonUniforms(stage, { maxPx: 18, nearFade: 1.4 });
  if (PIXEL) { uniforms.uPixMin = { value: 3 }; } // coins: at least three art pixels across
  if (mask) { Object.assign(uniforms, mask.uniforms); }
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec2 aUV;
      attribute vec3 iCenter; attribute vec3 iAxisX; attribute vec3 iAxisY; attribute vec3 iColor;
      attribute vec4 iOrbit; attribute vec4 iLook; attribute float iBirth;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;${PIXEL ? " attribute float iOwnW; varying float vOwnW;" : ""}
      ${RIBBON_GLSL}
      ${round ? RING_BODY_VERT : ""}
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
        vLen = iOrbit.x * iOrbit.z;${PIXEL ? " vOwnW = iOwnW;" : ""}${round ? " ringBody(iCenter, mv.z);" : ""}
      }`,
    fragmentShader: (round ? ringsRound : underBodies)(PIXEL ? PIXEL_ARC_FRAG : COMIC ? ARC_FRAG : `
      uniform float uTime; uniform vec3 uAmber;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;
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
        float flow = pow(fract(vUV.x * 1.6 - uTime * 0.11 + vSeed), 7.0);
        float pulse = step(0.5, vHi) * (1.0 - step(1.5, vHi)) * pow(fract(vUV.x - uTime * 0.55), 16.0) * 3.0;
        float flare;
        float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
        float a = vAlpha * ends * (drawn * ((core + glow) * aurora + core * (flow * 0.8 + pulse)) + core * flare);
        vec3 c = mix(vColor, uAmber, step(0.5, vHi) * 0.45 + step(1.5, vHi) * 0.4);
        c += vec3(core * core * 0.18);
        gl_FragColor = vec4(c * a, a);
      }`, mask),
    transparent: true, depthWrite: false, blending: COMIC || PIXEL ? THREE.NormalBlending : THREE.AdditiveBlending, // the pixel skin: coins write no depth, so no ink ring round each one on the grass
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 2;
  if (mask) { mask.watch(mesh); }
  const offFrame = trackPxScale(stage, uniforms);

  const params = new Array(capacity);
  let count = 0;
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
    set(i, { center, orbit, look, color, highlight = 0, id = null, birth = -1e6, own = false, body = 0 }) { // body: the radius of the body it goes round
      if (iBody) { iBody.setX(i, body); }
      if (iOwnW) { iOwnW.setX(i, own ? 1 : 0); }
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
    },
    setCenter(i, center, body = 0) {
      params[i].center.copy(center);
      if (iBody) { iBody.setX(i, body); }
      iCenter.setXYZ(i, center.x, center.y, center.z);
    },
    setHighlight(i, highlight) { if (i >= 0 && i < count) { iLook.setZ(i, highlight); iLook.needsUpdate = true; } },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { [iCenter, iAxisX, iAxisY, iOrbit, iLook, iColor, iBirth].forEach((a) => { a.needsUpdate = true; }); [iOwnW, iBody].forEach((a) => { if (a) { a.needsUpdate = true; } }); },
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
   createFilamentField(stage, capacity, {mask}) → field (mask: createBodyMask; the bonds and knots pass behind bodies)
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
export function createFilamentField(stage, capacity = 512, { mask = null } = {}) {
  const SEG = 48;
  const round = Boolean(mask) && !PIXEL; // a bond joins its bodies at their surface (bondsJoin)
  const maxSegments = capacity * (PIXEL ? 5 : 3); // the pixel skin: a junction's memory also draws its deck board (and one its rock)
  // One instance set per geometry: the curves (48 segments) and, in the pixel skin, the planks and
  // deck boards (a plank is a short slice of its bridge and a board a screen cell: 4 segments do)
  function instanceSet(seg) {
    const geo = new THREE.InstancedBufferGeometry();
    geo.setIndex(stripIndex(seg));
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((seg + 1) * 2 * 3), 3));
    geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(seg), 2));
    const attr = (name, size) => {
      const a = new THREE.InstancedBufferAttribute(new Float32Array(maxSegments * size), size);
      a.setUsage(THREE.DynamicDrawUsage);
      geo.setAttribute(name, a);
      return a;
    };
    const s = {
      geo, n: 0,
      iP0: attr("iP0", 3), iP1: attr("iP1", 3), iP2: attr("iP2", 3), iColA: attr("iColA", 3), iColB: attr("iColB", 3),
      iLook: attr("iLook", 4), // width, brightness, haze, highlight
      iEnds: attr("iEnds", 2), // fade at the start (planet), fade at the end (1 planet, 0 junction)
      iSeed: attr("iSeed", 2), // seed, reach (1 full; below 1 a stub that fades out by that fraction)
      iBirth: attr("iBirth", 1), // materialize shimmer, as for arcs
      // the pixel skin's plank bridges: this memory's plank (index, count, width in art px, dimmed),
      // the part of the curve the planks cover (outside both bodies), its calendar buckets
      // (pixel.js PIXEL_BRIDGE_GLSL) and when it became past while time played; zero for every
      // other filament
      iBody: round ? attr("iBody", 2) : null, // the radius of the body at each end, 0 at a junction, below zero: at its edge only
      iPlank: PIXEL ? attr("iPlank", 4) : null,
      iTrim: PIXEL ? attr("iTrim", 4) : null, // trim start, trim end, when it became past, 1 for the user's own words (packed: at most 16 attributes)
      iCal: PIXEL ? attr("iCal", 4) : null, // per level: bucket + 4096 x buckets (packed: the vertex stage has 14 attributes, the most the slowest GPUs take here)
    };
    s.iBirth.array.fill(-1e6);
    s.all = Object.values(s).filter((a) => a && a.isInstancedBufferAttribute);
    geo.instanceCount = 0;
    return s;
  }
  const curves = instanceSet(SEG);
  const planks = PIXEL ? instanceSet(4) : null;
  const geo = curves.geo;

  const uniforms = ribbonUniforms(stage, { maxPx: 26, nearFade: 3.0 });
  if (PIXEL) { uniforms.uPixMin = { value: 2 }; uniforms.uMaxCss.value = 6; uniforms.uPxBuf = PIXEL_U.uPxBuf; } // a junction branch: at least one row of bricks, at most a narrow path (three art px: the walkways to the decks stay light, the bridges carry the weight)
  if (mask) { Object.assign(uniforms, mask.uniforms); }
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec2 aUV;
      attribute vec3 iP0; attribute vec3 iP1; attribute vec3 iP2;
      attribute vec3 iColA; attribute vec3 iColB; attribute vec4 iLook; attribute vec2 iEnds;
      attribute vec2 iSeed; attribute float iBirth;
      varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
      varying float vHi; varying float vSeed; varying float vLen; varying vec2 vEnds; varying float vBirth;
      varying float vReach;${PIXEL ? " varying float vOwnW;" : ""}
      ${RIBBON_GLSL}${PIXEL ? PIXEL_BRIDGE_GLSL : ""}${round ? BOND_BODY_VERT : ""}
      void main() {
        vBirth = iBirth;
        float t = aUV.x;${PIXEL ? " vBridge = 0.0; vDown = 0.0; vPostA = 0.0; vPostB = 0.0; vStack = 1.0; vHide = 0.0; vWeather = 1.0; if (iPlank.y > 0.5) { if (iTrim.x < -0.5) { vBridge = iTrim.y > 0.5 ? 3.0 : 2.0; } else { t = bridgeT(aUV.x); vBridge = 1.0; } }" : ""} float s = 1.0 - t;
        vec3 from = iP0${round ? " + bondRoot(iSeed.x, 1.0) * abs(iBody.x)" : ""};
        vec3 to = iP2${round ? " + bondRoot(iSeed.x, 2.0) * abs(iBody.y)" : ""};
        vec3 p = s * s * from + 2.0 * s * t * iP1 + t * t * to;
        vec3 tangent = 2.0 * s * (iP1 - from) + 2.0 * t * (to - iP1);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        vec3 tv = normalize((modelViewMatrix * vec4(tangent, 0.0)).xyz);
        float energy;
        // Tapered like a tidal bridge: widest at its planets, waisted between them; a branch
        // narrows into its junction.
        float taper = iEnds.y > 0.5 ? 0.5 + 0.5 * pow(abs(2.0 * t - 1.0), 1.4) : 1.0 - 0.45 * t;
        float width = iLook.x * (5.0 + iLook.z * 2.0) * taper;${PIXEL ? " width *= 0.4; // the pixel skin: a narrow brick path (picking keeps the data width)" : ""}
        ${PIXEL ? "if (vBridge > 0.5) { mv.xyz += bridgeOffset(mv, tv, aUV.y, iPlank.z, energy) + normalize(mv.xyz) * bridgeSink(); vDimmed = iPlank.w; } else { mv.xyz += ribbonOffset(mv, tv, aUV.y, width, energy); vDimmed = 0.0; }" : round ? "mv.xyz += footed(ribbonOffset(mv, tv, aUV.y, width, energy), p, mv.z, iP0, iP2);" : "mv.xyz += ribbonOffset(mv, tv, aUV.y, width, energy);"}
        gl_Position = projectionMatrix * mv;
        vUV = aUV; vHaze = iLook.z; vHi = iLook.w; vSeed = iSeed.x; vReach = iSeed.y; vEnds = iEnds;
        vColor = mix(iColA, iColB, smoothstep(0.0, 1.0, t));
        vAlpha = iLook.y * energy;
        vLen = length(iP2 - iP0);${round ? `
        vMv = mv.xyz; vEdge = step(iBody, vec2(-1e-4));
        vBodyA = vec4((modelViewMatrix * vec4(iP0, 1.0)).xyz, abs(iBody.x)); vDiscA = bodyDisc(vBodyA);
        vBodyB = vec4((modelViewMatrix * vec4(iP2, 1.0)).xyz, abs(iBody.y)); vDiscB = bodyDisc(vBodyB);` : ""}${PIXEL ? " vOwnW = iTrim.w; if (vBridge > 1.5) { gl_Position = deckPosition(aUV, step(2.5, vBridge)); } else if (vBridge > 0.5) { gl_Position = bridgeLift(gl_Position); }" : ""}
      }`,
    defines: { END_FADE: round ? "0.0" : "1.0" }, // a bond that meets a surface does not fade out before it
    fragmentShader: (round ? bondsJoin : underBodies)(PIXEL ? PIXEL_FILAMENT_FRAG : COMIC ? FILAMENT_FRAG : `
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
        float startFade = mix(1.0, smoothstep(0.0, 0.12, vUV.x), vEnds.x * END_FADE);
        float endFade = mix(1.0, smoothstep(1.0, 0.88, vUV.x), vEnds.y * END_FADE);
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
      }`, mask),
    transparent: true, depthWrite: PIXEL, blending: COMIC || PIXEL ? THREE.NormalBlending : THREE.AdditiveBlending,
    side: PIXEL ? THREE.DoubleSide : THREE.FrontSide, // the pixel skin: a deck board is laid out in screen pixels, either winding
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 1;
  if (mask) { mask.watch(mesh); }
  const group = new THREE.Group();
  group.add(mesh);
  const plankMesh = planks ? new THREE.Mesh(planks.geo, material) : null; // the pixel skin: planks and deck boards, same material
  if (plankMesh) { plankMesh.frustumCulled = false; plankMesh.renderOrder = 1; group.add(plankMesh); }
  const knots = createSpriteField(stage, capacity, { renderOrder: 1, mask });
  group.add(knots.object);
  const offFrame = trackPxScale(stage, uniforms);

  const bonds = new Array(capacity);
  const ghosts = []; // the pixel skin: planks being lifted away ({p0, p1, p2, plank, trim, cal, haze, width, own, at}), 64 at most
  let ghostAt = 0;
  const offGhosts = PIXEL ? stage.onFrame(() => { if (ghosts.length && stage.uniforms.uTime.value - ghostAt > 0.6) { rebuild(); } }) : null; // gone: draw without them once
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

  // the pixel skin's rope bridge: every memory of the set on one curve with a gentle sag; between
  // islands at different heights the sag gives way to the drop, so the deck ramps down evenly and
  // never dips below its lower end
  function archFor(a, b, lift = 0) { // lift: raises (or lowers) the middle so the bridge clears an island between its ends (web.js clearIsles)
    const sag = Math.max(0.03, 0.1 - (0.5 * Math.abs(a.y - b.y)) / Math.max(a.distanceTo(b), 1e-6)) * a.distanceTo(b);
    return a.clone().add(b).multiplyScalar(0.5).add(tmpArch.set(0, lift - sag, 0));
  }
  const tmpArch = new THREE.Vector3();
  const NO_CAL = new Float32Array(12);

  function rebuild() {
    segCount = 0;
    curves.n = 0;
    if (planks) { planks.n = 0; }
    let knotCount = 0;
    let deckBoard = false; // the pixel skin: the segment being pushed is this memory's board of its junction's deck
    let deckRock = 0; // ... or (1) the rock under the deck, drawn once per deck
    for (let i = 0; i < count; i++) {
      const b = bonds[i];
      if (!b) { continue; }
      b.segments = [];
      const push = (p0, p1, p2, colA, colB, endsA, endsB, bodyA = 0, bodyB = 0) => {
        const pl = PIXEL ? (deckBoard ? b.deck : b.plank) : null;
        const S = pl && (deckBoard || !b.junctionAt) ? planks : curves; // the pixel skin: a plank or a deck board
        const j = S.n++;
        segCount += 1;
        S.iP0.setXYZ(j, p0.x, p0.y, p0.z);
        S.iP1.setXYZ(j, p1.x, p1.y, p1.z);
        S.iP2.setXYZ(j, p2.x, p2.y, p2.z);
        S.iColA.setXYZ(j, colA.r, colA.g, colA.b);
        S.iColB.setXYZ(j, colB.r, colB.g, colB.b);
        S.iLook.setXYZW(j, b.look.width, b.look.brightness, b.look.haze, b.highlight);
        S.iEnds.setXY(j, endsA, endsB);
        if (S.iBody) { S.iBody.setXY(j, bodyA, bodyB); }
        if (!pl) { S.iSeed.setXY(j, hash01(String(b.id), 41 + (b.segments.length % 7)), b.look.reach ?? 1); } // a plank or board reads no seed (its bucket sizes ride there)
        S.iBirth.setX(j, b.birth);
        if (S.iPlank) { // a plank bridge, a deck board (iTrim.x -1) or neither
          S.iPlank.setXYZW(j, pl ? pl[0] : 0, pl ? pl[1] : 0, pl ? pl[2] : 0, pl ? pl[3] : 0);
          S.iTrim.setXYZW(j, deckBoard ? -1 : pl ? b.trim[0] : 0, deckBoard ? deckRock : pl ? b.trim[1] : 1, b.past, b.own ? 1 : 0);
          const cal = pl && !deckBoard && b.cal ? b.cal : NO_CAL;
          S.iCal.setXYZW(j, cal[0] + 4096 * cal[4], cal[1] + 4096 * cal[5], cal[2] + 4096 * cal[6], cal[3] + 4096 * cal[7]);
          if (pl && !deckBoard) { S.iEnds.setXY(j, cal[8], cal[9]); S.iSeed.setXY(j, cal[10], cal[11]); } // a plank's bucket sizes ride on iEnds and iSeed, which a plank does not read
        }
        b.segments.push([p0, p1, p2]);
      };
      if (b.ends.length === 2 && !b.junctionAt) {
        const [a, c] = b.ends;
        push(a, b.plank ? archFor(a, c, b.arch) : bendFor(a, c, b.id, 0, b.look.bow || 1), c,
          b.colors[0].clone().lerp(paper, 0.3), b.colors[1].clone().lerp(paper, 0.3), 1, 1, b.radii ? b.radii[0] : 0, b.radii ? b.radii[1] : 0);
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
          push(p, b.deck ? archFor(p, j) : bendFor(p, j, b.id, k + 1, (b.look.bow || 1) * 0.7), j,
            b.colors[k].clone().lerp(paper, 0.3), paper.clone(), 1, 0, b.radii ? b.radii[k] : 0, 0);
        });
        b.junction = j;
        if (b.deck) { // the pixel skin: this memory's board of the junction's deck, no soft knot
          deckBoard = true;
          if (b.deck[0] === 0) { deckRock = 1; push(j, j, j, paper, paper, 0, 0); deckRock = 0; }
          push(j, j, j, paper, paper, 0, 0);
          deckBoard = false;
          continue;
        }
        knots.set(knotCount, {
          position: j, size: 0.55 + b.look.width * 7, alpha: (0.14 + 0.3 * b.look.brightness) * (b.look.reach ?? 1),
          color: b.highlight === 2 ? new THREE.Color(PALETTE.amber) : paper,
        });
        knotCount += 1;
      }
    }
    if (planks) { // the pixel skin: planks being lifted away (time moved back past their memory)
      const now = stage.uniforms.uTime.value;
      let w = 0;
      for (const g of ghosts) {
        if (now - g.at > 0.6 || planks.n >= maxSegments) { continue; }
        ghosts[w++] = g;
        const j = planks.n++;
        segCount += 1;
        const cal = g.cal || NO_CAL;
        planks.iP0.setXYZ(j, g.p0.x, g.p0.y, g.p0.z);
        planks.iP1.setXYZ(j, g.p1.x, g.p1.y, g.p1.z);
        planks.iP2.setXYZ(j, g.p2.x, g.p2.y, g.p2.z);
        planks.iColA.setXYZ(j, paper.r, paper.g, paper.b);
        planks.iColB.setXYZ(j, paper.r, paper.g, paper.b);
        planks.iLook.setXYZW(j, g.width, g.at, g.haze, 0); // a leaving plank carries when it left in place of its brightness
        planks.iEnds.setXY(j, cal[8], cal[9]);
        planks.iSeed.setXY(j, cal[10], cal[11]);
        planks.iBirth.setX(j, -1e6);
        planks.iPlank.setXYZW(j, g.plank[0], g.plank[1], g.plank[2], 2); // 2: leaving
        planks.iTrim.setXYZW(j, g.trim[0], g.trim[1], -1e6, g.own ? 1 : 0);
        planks.iCal.setXYZW(j, cal[0] + 4096 * cal[4], cal[1] + 4096 * cal[5], cal[2] + 4096 * cal[6], cal[3] + 4096 * cal[7]);
      }
      ghosts.length = w;
    }
    for (const S of planks ? [curves, planks] : [curves]) {
      S.geo.instanceCount = S.n;
      for (const a of S.all) {
        if (PIXEL) { a.clearUpdateRanges(); a.addUpdateRange(0, Math.max(1, S.n) * a.itemSize); } // the pixel skin: upload only the instances drawn (the buffers hold capacity x 5)
        a.needsUpdate = true;
      }
    }
    knots.setCount(knotCount);
    knots.commit();
  }

  const tmp = new THREE.Vector3();
  const screen = {};
  // The pixel skin: the part of a bridge's curve that a memory's plank covers, as PIXEL_BRIDGE_GLSL
  // lays it out (the oldest plank at the screen-left end; on a bridge too short for one plank per
  // memory, calendar buckets drawn by their newest memory, pixel.js plankSlot); null when this
  // memory draws no plank of its own (another memory of its bucket draws it).
  const plankEnd = {};
  const plankOut = [0, 1];
  const slotOut = {};
  function plankRange(b, seg) {
    stage.project(seg[0], screen);
    const ax = screen.x;
    const ay = screen.y;
    stage.project(seg[2], plankEnd);
    const dx = (plankEnd.x - ax) / pixelArt(0);
    const dy = (ay - plankEnd.y) / pixelArt(0);
    const flip = Math.abs(dx) > Math.abs(dy) * 0.3 ? dx < 0 : dy > 0;
    const span = b.trim[1] - b.trim[0];
    const room = Math.max(1, Math.floor((Math.hypot(dx, dy) * span) / 3));
    const s = plankSlot(b.plank[0], b.plank[1], b.cal, room, slotOut);
    s.room = room;
    if (s.hide) { return null; }
    let u0 = s.k / s.n;
    let u1 = (s.k + 1) / s.n;
    if (flip) { const f = 1 - u1; u1 = 1 - u0; u0 = f; }
    plankOut[0] = b.trim[0] + u0 * span;
    plankOut[1] = b.trim[0] + u1 * span;
    return plankOut;
  }
  // The pixel skin: is (x, y) on this memory's board of its junction's deck (deckPosition)?
  const deckOut = {};
  function onDeckBoard(b, x, y) {
    if (!b.junction) { return false; }
    stage.project(b.junction, screen);
    if (!screen.visible) { return false; }
    const art = pixelArt(0);
    const H = PIXEL_U.uPxBuf.value.y;
    const s = deckSlot(b.deck[0], b.deck[1], deckOut);
    const ox = Math.floor(screen.x / art - s.cols * 2 + 0.5);
    const oy = Math.floor(H - screen.y / art - s.rows * 1.5 + 0.5);
    const x0 = ox + s.col * 4;
    const y0 = oy + (s.rows - 1 - s.row) * 3;
    const mx = x / art;
    const my = H - y / art;
    return mx >= x0 - 0.5 && mx <= x0 + 4.5 && my >= y0 - 0.5 && my <= y0 + 3.5;
  }
  function bezier(seg, t, out) {
    const s = 1 - t;
    return out.set(0, 0, 0).addScaledVector(seg[0], s * s).addScaledVector(seg[1], 2 * s * t).addScaledVector(seg[2], t * t);
  }

  const field = {
    object: group,
    pickedPoint: new THREE.Vector3(),
    pickedSlot: { level: 0, size: 1, k: 0, n: 1, room: 1 }, // the pixel skin: the plank or bucket of the last pick
    // plank, trim, deck: the pixel skin's bridges and decks; cal: the memory's calendar buckets
    // (12 numbers, pixel.js plankSlot); past: when it became past while time played
    setBond(i, { ends, colors, look, highlight = 0, id = null, junction = null, birth = -1e6, own = false, plank = null, trim = null, deck = null, cal = null, past = -1e6, arch = 0, radii = null }) { // radii: the bodies' at the ends
      bonds[i] = { ends: ends.map((p) => p.clone()), colors, look, highlight, id, junctionAt: junction ? junction.clone() : null, birth, own, plank, trim, deck, cal, past, arch, radii };
    },
    setHighlight(i, highlight) { if (bonds[i]) { bonds[i].highlight = highlight; } },
    setCount(n) { count = Math.min(n, capacity); },
    get count() { return count; },
    commit: rebuild,
    idOf(i) { return bonds[i] ? bonds[i].id : null; },
    junctionOf(i) { return bonds[i] ? bonds[i].junction : null; },
    // the pixel skin: each plank bridge on screen as four segments (x0, y0, x1, y1 in CSS px) into
    // out (a Float32Array), once per bridge (its newest memory's bond); returns how many
    screenLines(out) {
      let n = 0;
      const max = Math.floor(out.length / 4);
      for (let i = 0; i < count && n < max; i++) {
        const b = bonds[i];
        if (!b || !b.plank || !b.segments || !b.segments.length || b.plank[0] !== b.plank[1] - 1) { continue; }
        let px = 0;
        let py = 0;
        let ok = false;
        for (let k = 0; k <= 4 && n < max; k++) {
          stage.project(bezier(b.segments[0], k / 4, tmp), screen);
          if (ok && screen.visible) { out[n * 4] = px; out[n * 4 + 1] = py; out[n * 4 + 2] = screen.x; out[n * 4 + 3] = screen.y; n += 1; }
          ok = screen.visible; px = screen.x; py = screen.y;
        }
      }
      return n;
    },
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
        if (PIXEL && b.deck) { // the pixel skin: a deck's memory is its board (the walkways carry none)
          if (onDeckBoard(b, x, y) && bestD > 0) {
            bestD = 0; best = i; field.pickedPoint.copy(b.junction);
            Object.assign(field.pickedSlot, { level: 0, size: 1, k: b.deck[0], n: b.deck[1], room: 1 });
          }
          continue;
        }
        for (const seg of b.segments) {
          const plank = PIXEL && b.plank ? plankRange(b, seg) : null; // the pixel skin: only this memory's plank of the bridge
          if (PIXEL && b.plank && !plank) { continue; }
          const tol = plank ? 2 + b.plank[2] * pixelArt(0) * 0.5 : tolPx + Math.min(10, b.look.width * stage.pxPerUnit(seg[1]) * 0.6);
          const r = b.look.reach ?? 1;
          const reach = plank ? 1 : r >= 0.999 ? 0.94 : Math.max(0.12, r * 0.7);
          const t0 = plank ? 0 : 0.06; // a plank bridge runs rim to rim: every plank can be picked
          const steps = plank ? 24 : 14;
          let prev = null;
          for (let k = 1; k <= steps; k++) { // skip t = 0: inside the planet; a stub only as far as it is drawn
            const t = t0 + (k / steps) * (reach - t0);
            stage.project(bezier(seg, t, tmp), screen);
            if (prev && screen.visible) {
              const hit = distToSegment(x, y, prev.x, prev.y, screen.x, screen.y);
              const th = t - (1 - hit.k) * ((reach - t0) / steps);
              if (hit.d < tol && (hit.d < bestD || (plank && hit.d === bestD)) && (!plank || (th >= plank[0] && th <= plank[1]))) {
                bestD = hit.d; best = i;
                bezier(seg, th, field.pickedPoint);
                if (plank) { Object.assign(field.pickedSlot, { level: slotOut.level, size: slotOut.size, k: slotOut.k, n: slotOut.n, room: slotOut.room }); } else { Object.assign(field.pickedSlot, { level: 0, size: 1, k: 0, n: 1, room: 1 }); }
              }
            }
            prev = screen.visible ? { x: screen.x, y: screen.y } : null;
          }
        }
      }
      return best;
    },
    // the pixel skin: bond i's plank is lifted away (its memory stops existing as time moves back);
    // call before the bond is replaced, then commit
    leave(i) {
      const b = bonds[i];
      if (!planks || !b || !b.plank || !b.segments || !b.segments.length || ghosts.length >= 64) { return; }
      const s = b.segments[0];
      ghostAt = stage.uniforms.uTime.value;
      ghosts.push({ p0: s[0].clone(), p1: s[1].clone(), p2: s[2].clone(), plank: b.plank.slice(), trim: b.trim.slice(), cal: b.cal ? Float32Array.from(b.cal) : null, haze: b.look.haze, width: b.look.width, own: b.own, at: ghostAt });
    },
    dispose() { offFrame(); if (offGhosts) { offGhosts(); } geo.dispose(); if (planks) { planks.geo.dispose(); } material.dispose(); knots.dispose(); },
  };
  return field;
}

/* Sprite field: soft camera-facing glows (junction knots, the nebula level of detail) ---
   createSpriteField(stage, capacity, {texture, renderOrder, mask}) → field (mask: createBodyMask)
   field.set(i, {position, size, color, alpha, rotation}) · setAlpha(i, a) · setCount(n) · commit() · dispose() */
export function createSpriteField(stage, capacity = 128, { texture = glowTexture(), renderOrder = 0, mask = null } = {}) {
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
    uniforms: { uMap: { value: texture }, uHaze: stageHaze(stage), ...(COMIC ? COMIC_U : {}), ...(mask ? mask.uniforms : {}) },
    vertexShader: `
      attribute vec3 iPos; attribute vec3 iColor; attribute vec3 iMisc;
      uniform vec3 uHaze;
      varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() {
        float c = cos(iMisc.z); float s = sin(iMisc.z);
        vec2 corner = vec2(c * position.x - s * position.y, s * position.x + c * position.y);
        vec4 mv = modelViewMatrix * vec4(iPos, 1.0);
        mv.xy += corner * iMisc.x;
        gl_Position = projectionMatrix * mv;
        vUv = position.xy * 0.5 + 0.5; vColor = iColor;
        vAlpha = iMisc.y * (1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, -mv.z));
      }`,
    fragmentShader: underBodies(COMIC ? SPRITE_FRAG : `
      uniform sampler2D uMap;
      varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() {
        float a = texture2D(uMap, vUv).a * vAlpha;
        gl_FragColor = vec4(vColor * a, a);
      }`, mask),
    transparent: true, depthWrite: false, blending: COMIC ? THREE.NormalBlending : THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = renderOrder;
  if (PIXEL) { mesh.visible = false; } // the pixel skin: far memories become twinkling pixels on their own (the coins), not a glow
  if (mask) { mask.watch(mesh); }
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
   their boxes are re-measured twice a second (every frame in the city, where panels move). The placed boxes are shared
   with the HUDs of the same container (labelBoxes), which put their own label in the
   emptiest place. */
const LABEL_BOXES = new WeakMap(); // container → {boxes, n}
export function labelBoxes(container) { return LABEL_BOXES.get(container) || null; }

/* The pixel skin's "…" bubbles between two characters while time plays (pixel.js); null in the other skins. */
export function createChatter(stage, container) { return PIXEL ? createPixelChatter(stage, container, () => labelBoxes(container)) : null; }
/* The pixel skin's tile grid for the Memory web's time fabric (pixel.js); null in the other skins. */
export const PIXEL_FABRIC = PIXEL ? PIXEL_FABRIC_FRAG : null;
/* The pixel skin's clouds between the floating islands and the land far below (null otherwise). */
export function createCloudLayer(stage, opts) { return PIXEL ? createPixelClouds(stage, opts) : null; }
/* The pixel skin: how far a floating island's grass cap reaches, in body radii. */
export const ISLAND_CAP = PIXEL ? CONE_CAP : 1;
export const calendarKeysOf = PIXEL ? calendarKeys : null; // the pixel skin: a memory's day, week, month and year (its bridge's buckets)
export const layIslesOf = PIXEL ? layIsles : null; // the pixel skin: the Memory web arranged for its low view (pixel.js layIsles)
export const relaxOnScreenOf = PIXEL ? relaxOnScreen : null; // the pixel skin: the same, for the live camera (pixel.js relaxOnScreen)
export const plankSlotOf = PIXEL ? plankSlot : null; // the pixel skin: a memory's plank or bucket on its bridge (pixel.js)

/* The pixel skin's count plates (the Memory web): a small wooden plate (earth, paper letters; gold
   is kept for the user's own words) at a bridge's middle with its number of memories, shown for
   the bridges the caller names (the hovered one, those of a picked or selected end, the few
   heaviest); never over a name (the label layer's placed boxes), an island's cap or the figure
   on it (`islands()`: [{ pos, r }], r the cap's world radius) and never off screen. The text is a
   number (textContent). null in the other skins.
   plates.set(list) list: [{ at(out) → Vector3, n }] (at most 6) · plates.dispose() */
export function createCountPlates(stage, container, islands = () => []) {
  if (!PIXEL) { return null; }
  const layer = document.createElement("div");
  layer.className = "px-plates";
  layer.setAttribute("aria-hidden", "true");
  Object.assign(layer.style, { position: "absolute", left: "0", top: "0", right: "0", bottom: "0", pointerEvents: "none", overflow: "hidden" });
  container.appendChild(layer);
  const plates = [0, 1, 2, 3, 4, 5].map(() => {
    const el = document.createElement("div");
    el.className = "px-plate";
    Object.assign(el.style, {
      position: "absolute", left: "0", top: "0", display: "none", whiteSpace: "nowrap",
      font: "700 11px/1 var(--px-letter, monospace)", color: "var(--px-paper, #fff7e2)", background: "var(--px-earth, #86512c)",
      border: "2px solid var(--px-ink, #1f1a30)", padding: "2px 3px 1px", boxShadow: "2px 2px 0 var(--px-ink, #1f1a30)",
    });
    layer.appendChild(el);
    return { el, item: null, text: "", shown: false, w: 0 };
  });
  const at = new THREE.Vector3();
  const scr = {};
  const isleBoxes = []; // this frame's islands on screen: the cap and the figure standing on it
  function boxIsles() {
    let n = 0;
    for (const b of islands()) {
      stage.project(b.pos, scr);
      if (!scr.visible) { continue; }
      const r = b.r * stage.pxPerUnit(b.pos);
      const box = isleBoxes[n] || (isleBoxes[n] = { x: 0, y: 0, w: 0, h: 0 });
      const half = Math.max(r, 14);
      const up = Math.max(40, r * 0.6 + 34); // the figure stands on the cap
      box.x = scr.x - half; box.y = scr.y - up; box.w = half * 2; box.h = up + Math.max(8, r * 0.45);
      n += 1;
    }
    isleBoxes.length = n;
  }
  function free(x, y, w, h) {
    for (const r of isleBoxes) {
      if (x < r.x + r.w && r.x < x + w && y < r.y + r.h && r.y < y + h) { return false; }
    }
    const s = labelBoxes(container);
    if (!s) { return true; }
    for (let i = 0; i < s.n; i++) {
      const r = s.boxes[i];
      if (x < r.x + r.w && r.x < x + w && y < r.y + r.h && r.y < y + h) { return false; }
    }
    return true;
  }
  const SPOTS = [[-0.5, -22], [0.5, -9], [-1.5, -9], [-0.5, 6]]; // above the deck, right, left, below (x in plate widths)
  const off = stage.onFrame(() => {
    const W = container.clientWidth;
    const H = container.clientHeight;
    if (plates.some((p) => p.item)) { boxIsles(); }
    for (const p of plates) {
      if (!p.item) { if (p.shown) { p.el.style.display = "none"; p.shown = false; } continue; }
      if (p.shown && !p.w) { p.w = p.el.offsetWidth; } // a new number on a shown plate: its own width
      stage.project(p.item.at(at), scr);
      const w = p.w || 24;
      let x = 0;
      let y = 0;
      let ok = false;
      for (let s = 0; s < SPOTS.length && scr.visible && !ok; s++) {
        x = Math.round(scr.x + SPOTS[s][0] * w + (SPOTS[s][0] > 0 ? 6 : SPOTS[s][0] < -1 ? -6 : 0));
        y = Math.round(scr.y + SPOTS[s][1]);
        ok = x > 2 && y > 2 && x + w < W - 2 && y + 16 < H - 2 && free(x, y, w, 16);
      }
      if (ok !== p.shown) { p.el.style.display = ok ? "block" : "none"; p.shown = ok; if (ok && !p.w) { p.w = p.el.offsetWidth; } }
      if (ok) { p.el.style.transform = `translate(${x}px, ${y}px)`; }
    }
  });
  return {
    set(list) {
      plates.forEach((p, i) => {
        const item = list[i] || null;
        p.item = item;
        const text = item ? String(item.n) : "";
        if (text !== p.text) { p.text = text; p.el.textContent = text; p.w = 0; }
      });
    },
    dispose() { off(); layer.remove(); },
  };
}

/* The pixel skin's bucket list (the Memory web): clicking a plank that holds several memories (a
   calendar bucket of a heavy bridge) opens a small panel by the pointer listing them, newest
   first; choosing one selects it; Escape, the close button or a press outside closes it. Text
   only through textContent. null in the other skins.
   list.open({ x, y, title, items: [{ id, text, meta }] }) · close() · isOpen · dispose() */
export function createBucketList(container, { onPick, closeLabel }) {
  if (!PIXEL) { return null; }
  const panel = document.createElement("div");
  panel.className = "px-bucket";
  panel.setAttribute("role", "dialog");
  Object.assign(panel.style, {
    position: "absolute", left: "0", top: "0", display: "none", zIndex: "6", width: "300px", maxHeight: "260px",
    overflowY: "auto", boxSizing: "border-box", padding: "6px 8px 8px", background: "var(--px-paper, #fff7e2)",
    color: "var(--px-ink, #1f1a30)", border: "2px solid var(--px-ink, #1f1a30)", boxShadow: "3px 3px 0 var(--px-ink, #1f1a30)",
    font: "12px/1.35 var(--font, sans-serif)",
  });
  const head = document.createElement("div");
  Object.assign(head.style, { display: "flex", alignItems: "center", gap: "8px", marginBottom: "4px", fontWeight: "700", font: "700 11px/1.2 var(--px-letter, monospace)" });
  const title = document.createElement("span");
  title.style.flex = "1";
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "×";
  Object.assign(close.style, { border: "2px solid var(--px-ink, #1f1a30)", background: "var(--px-gold, #ffd35a)", color: "inherit", font: "700 12px/1 monospace", padding: "1px 5px", cursor: "pointer" });
  head.append(title, close);
  const list = document.createElement("ul");
  Object.assign(list.style, { listStyle: "none", margin: "0", padding: "0" });
  panel.append(head, list);
  container.appendChild(panel);
  let open = false;
  function hide() {
    if (!open) { return; }
    open = false;
    panel.style.display = "none";
    list.replaceChildren();
  }
  const onKey = (ev) => { if (open && ev.key === "Escape") { ev.stopPropagation(); hide(); } };
  const onDown = (ev) => { if (open && !panel.contains(ev.target)) { hide(); } };
  panel.addEventListener("keydown", onKey);
  document.addEventListener("pointerdown", onDown, true);
  close.addEventListener("click", hide);
  return {
    open({ x, y, title: text, items }) {
      title.textContent = text;
      close.setAttribute("aria-label", closeLabel());
      panel.setAttribute("aria-label", text);
      const rows = items.map((it) => {
        const li = document.createElement("li");
        const b = document.createElement("button");
        b.type = "button";
        Object.assign(b.style, { display: "block", width: "100%", textAlign: "left", background: "none", border: "0", borderTop: "1px dashed var(--px-stone, #7c8398)", padding: "4px 2px", font: "inherit", color: "inherit", cursor: "pointer" });
        const meta = document.createElement("span");
        Object.assign(meta.style, { display: "block", font: "10px/1.3 var(--px-letter, monospace)", color: "var(--px-slate, #5b6275)" });
        meta.textContent = it.meta;
        const line = document.createElement("span");
        line.textContent = it.text;
        b.append(meta, line);
        b.addEventListener("click", () => { hide(); onPick(it.id); });
        li.appendChild(b);
        return li;
      });
      list.replaceChildren(...rows);
      panel.style.display = "block";
      open = true;
      const W = container.clientWidth;
      const H = container.clientHeight;
      const w = panel.offsetWidth;
      const h = panel.offsetHeight;
      const px = Math.max(4, Math.min(W - w - 4, Math.round(x + 12)));
      const py = Math.max(4, Math.min(H - h - 4, Math.round(y - h / 2)));
      panel.style.transform = `translate(${px}px, ${py}px)`;
      const first = list.querySelector("button");
      if (first) { first.focus({ preventScroll: true }); }
    },
    close: hide,
    get isOpen() { return open; },
    dispose() { document.removeEventListener("pointerdown", onDown, true); panel.remove(); },
  };
}

const DOT_KINDS = new Set(["planet", "focus", "upartner"]);
const MAJOR_NAMES = 12; // the comic skin: this many names (by priority, i.e. mass) in full caption boxes; the rest inked text
/* Does the segment (ax, ay)-(bx, by) touch the box (x, y, w, h)? (Liang-Barsky clipping) */
function segmentHitsBox(ax, ay, bx, by, x, y, w, h) {
  let t0 = 0;
  let t1 = 1;
  const dx = bx - ax;
  const dy = by - ay;
  const p = [-dx, dx, -dy, dy];
  const q = [ax - x, x + w - ax, ay - y, y + h - ay];
  for (let i = 0; i < 4; i++) {
    if (Math.abs(p[i]) < 1e-9) { if (q[i] < 0) { return false; } continue; }
    const r = q[i] / p[i];
    if (p[i] < 0) { if (r > t1) { return false; } if (r > t0) { t0 = r; } } else { if (r < t0) { return false; } if (r < t1) { t1 = r; } }
  }
  return true;
}

// Parallel City. Try above the head, a little to either side above it, then
// beside it. The name, including a pick badge, must still read as this head's.
// A higher row can clear a neighbour's crown on a diagonal. Keep the
// horizontal reach short even for a long name or a wide count line.
const HEAD_SLOTS = [
  [0, 0], [10, 0], [-10, 0], [18, 0], [-18, 0],
  [16, 7], [-16, 7], [20, 7], [-20, 7], [12, 7], [-12, 7],
  [1, null], [-1, null],
];
export function placeHeadName(item, heads, free, placed, now) {
  const head = item.head;
  const held = item.slot;
  item.slot = null;
  if (!head.visible || now < head.retryAt) { return null; }
  const pad = held ? 0 : 1;
  const gap = head.r + 4;
  for (let i = 0; i < (held ? 1 : HEAD_SLOTS.length); i++) {
    const at = held ? held.at : i;
    const [dx, lift] = HEAD_SLOTS[at];
    const above = lift !== null;
    for (let line = held ? held.line : 0; line <= (item.sub ? 1 : 0); line++) {
      const w = line ? item.wMain : item.w;
      const h = line ? item.hMain : item.h;
      if ((!above || lift) && !line && item.sub) { continue; }
      const x = Math.round(head.x + dx * (above ? 1 : gap + w / 2) - w / 2);
      const y = Math.round(head.y - (above ? gap + h + lift : item.hMain / 2));
      if (free(x - pad, y - pad, w + 2 * pad, h + 2 * pad, placed, false)
          && ownsName(head, heads, x, y, w, h, item.hMain, pad)) {
        const slot = held || { at, line };
        slot.x = x; slot.y = y; slot.w = w; slot.h = h;
        item.slot = slot;
        return slot;
      }
      if (held) { break; }
    }
  }
  // Hold one offset through a turn or walk. After a collision, wait for a
  // clear gap instead of hopping across the head or blinking at a boundary.
  if (held) { head.retryAt = now + 180; }
  return null;
}

function ownsName(head, heads, x, y, w, h, mainH, pad) {
  const cx = x + w / 2;
  const cy = y + mainH / 2;
  const own = Math.hypot(cx - head.x, cy - head.y);
  for (const other of heads) {
    if (other === head) { continue; }
    // Allow for fractional font metrics and the rounding of the CSS transform.
    if (Math.hypot(cx - other.x, cy - other.y) < own + 0.5 * pad) { return false; }
    const dx = Math.max(x - other.x, other.x - x - w, 0);
    const dy = Math.max(y - other.y, other.y - y - h, 0);
    if (dx * dx + dy * dy < (other.r + 0.5 * pad) ** 2) { return false; }
  }
  return true;
}

export function createLabelLayer(container, { heads = null } = {}) {
  const layer = document.createElement("div");
  layer.className = "label-layer";
  layer.setAttribute("aria-hidden", "true");
  container.appendChild(layer);
  const items = new Map();
  const screen = {};
  let order = [];
  let dirty = false;
  const boxes = [];
  const nameAnchors = [];
  const shared = labelBoxes(container) || { boxes, n: 0, huds: [] };
  shared.boxes = boxes; shared.n = 0;
  LABEL_BOXES.set(container, shared);
  const avoid = [];
  let avoidN = 0;
  let avoidAge = 1e9;
  // keepOff(id, position, radius): the user's star keeps other labels off its disc (free orbit: turned
  // round or tilted, a planet behind the star would otherwise write its name across the sun)
  const keep = { id: null, on: false, position: new THREE.Vector3(), radius: 0, x: 0, y: 0, r: 0 };
  function measureAvoid() {
    avoidN = 0;
    const base = layer.getBoundingClientRect();
    const root = layer.closest("main") || document;
    const panels = heads ? document.querySelectorAll("#card-panel, .u-assist") : [];
    [...root.querySelectorAll("[data-label-avoid]"), ...phonePanels(root), ...panels].forEach((node) => {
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

  // mark ({color, text}, picks): a picked planet's numbered badge before its name (only while picked)
  // around ({position, radius}, world): the body the name belongs to; when the place below it is taken,
  // the name tries the other places round the body (AROUND) before it gives up (the web in 2D:
  // every name readable)
  function set(id, { text, sub = "", position, priority = 0, kind = "planet", dot = DOT_KINDS.has(kind), mark = null, strong = false, around = null, keepBright = false, head = null, behind = false, type = null }) {
    let item = items.get(id);
    if (!item) {
      const el = document.createElement("div");
      const main = document.createElement("span");
      main.className = "label-main";
      const badge = document.createElement("span");
      badge.className = "label-mark";
      badge.hidden = true;
      const textNode = document.createTextNode("");
      main.append(badge, textNode);
      const small = document.createElement("span");
      small.className = "label-sub";
      const marker = document.createElement("span");
      marker.className = "label-dot";
      el.append(main, small, marker);
      layer.appendChild(el);
      item = { id, el, main, small, badge, textNode, markKey: "", w: 0, h: 0, wMain: 0, hMain: 0, x: NaN, y: NaN, shown: null, mode: "", position: new THREE.Vector3() };
      items.set(id, item);
      dirty = true;
    }
    if (item.kind !== kind) { item.el.className = "label label-" + kind; item.kind = kind; item.strong = undefined; item.w = 0; item.shown = null; item.mode = ""; } // className reset drops the state classes: re-apply
    if (PIXEL && (kind === "planet" || kind === "focus") && !item.el.classList.contains("px-name")) { item.el.classList.add("px-name"); } // the pixel skin: a name plate
    if (ISLES && (kind === "planet" || kind === "focus") && !item.el.classList.contains("isl-name")) { item.el.classList.add("isl-name"); } // the Cloud Isles skin: a name plate
    if (ISLES) { // the Cloud Isles skin: a name plate starts with its type's icon on a disc in the type's colour (isles-icons.js)
      const isleKind = item.el.classList.contains("isl-name") ? ISLE_ICONS.isleIconKind(type) : null;
      if (item.isleKind !== isleKind) {
        item.isleKind = isleKind;
        item.isleIcon = ISLE_ICONS.placeIsleIcon(item.main, item.isleIcon, isleKind, isleKind && ISLES_TYPE[isleKind]);
        item.w = 0;
      }
    }
    if (item.strong !== strong) { item.strong = strong; item.el.classList.toggle("is-strong", strong); item.w = 0; } // the selected body's name, bolder
    if (item.text !== text) { item.textNode.nodeValue = text; item.text = text; item.w = 0; }
    const markKey = mark ? mark.color + mark.text : "";
    if (item.markKey !== markKey) {
      item.markKey = markKey;
      item.badge.hidden = !mark;
      item.badge.textContent = mark ? mark.text : "";
      item.badge.style.backgroundColor = mark ? mark.color : "";
      item.w = 0;
    }
    if (item.sub !== sub) { item.small.textContent = sub; item.sub = sub; item.w = 0; }
    item.dot = dot;
    item.keepBright = keepBright;
    item.behind = behind; // hidden by what stands before it: no name, and no place kept for it
    item.position.copy(position);
    item.around = around;
    item.head = head;
    if (head && priority >= 3 && (item.priority === undefined || priority > item.priority || !item.w)) {
      item.slot = null; head.retryAt = 0;
    }
    if (item.priority !== priority) { item.priority = priority; dirty = true; }
  }

  let gapX = 6; // the clear space between two names (closer for a name placed round its body: AROUND)
  const sprites = []; // the pixel skin: the characters' boxes this frame (spriteN of them), picked or not
  let spriteN = 0;
  let curItem = null; // the label being placed
  let linesOf = null; // the pixel skin: the bridges on screen (setLines), read only while something is picked
  const lineBuf = PIXEL ? new Float32Array(4096) : null;
  let lineN = 0;
  let gapY = 3;
  // the Cloud Isles web: a name lying on another island (its middle part on the grass, or its middle on
  // the rock below), or far closer to it than to its own, reads as that island's: it looks for another
  // place, or waits for the pointer
  let others = 0; // islands looked at (0: elsewhere, and a picked name with no other place)
  function onOther(x, y, w) {
    let own = Infinity;
    for (let b = 0; b < others; b += 1) { const o = sprites[b]; if (o.item === curItem) { own = Math.max(0, Math.hypot(x - o.cx, y - o.cy) - o.rx); } }
    for (let b = 0; b < others; b += 1) {
      const o = sprites[b];
      if (o.item === curItem) { continue; }
      const dx = Math.abs(x - o.cx); const dy = y - o.cy;
      if ((Math.max(0, dx - 0.3 * w) / o.rx) ** 2 + (dy / o.ry) ** 2 < 1 || (dy > 0 && dy < o.rx && dx < o.rx * (1 - dy / o.rx))) { return true; }
      const d = Math.hypot(dx, dy); // ... and from its middle to the island's rim
      if (d * (1 - 1 / Math.hypot(dx / o.rx, dy / o.ry)) < 0.5 * own) { return true; }
    }
    return false;
  }
  function free(x, y, w, h, placed, kept = true) {
    if (others && curItem.around && onOther(x + w / 2, y + h / 2, w)) { return false; }
    for (let b = 0; b < spriteN; b += 1) { // the pixel skin: a name never covers another picked character (two close picks)
      const o = sprites[b];
      if (o.item !== curItem && x < o.x + o.w && x + w > o.x && y < o.y + o.h && y + h > o.y) { return false; }
    }
    if (lineN && curItem && curItem.markKey && curItem.sub && h > curItem.hMain + 0.5) { // the pixel skin: a picked plate's sub-line never runs into a bridge
      const sy = y + curItem.hMain;
      for (let b = 0; b < lineN; b += 1) {
        if (segmentHitsBox(lineBuf[b * 4], lineBuf[b * 4 + 1], lineBuf[b * 4 + 2], lineBuf[b * 4 + 3], x, sy, w, y + h - sy)) { return false; }
      }
    }
    if (x < 4 || x + w > layerW - 4 || y < 2 || y + h > layerH - 2) { return false; }
    if (kept && keep.r > 0) { // the star's disc (and a small margin): the box's nearest point keeps outside it
      const dx = keep.x - Math.max(x, Math.min(keep.x, x + w));
      const dy = keep.y - Math.max(y, Math.min(keep.y, y + h));
      if (dx * dx + dy * dy < (keep.r + 3) * (keep.r + 3)) { return false; }
    }
    for (let b = 0; b < avoidN; b += 1) {
      const o = avoid[b];
      if (x < o.x + o.w + 4 && x + w + 4 > o.x && y < o.y + o.h + 2 && y + h + 2 > o.y) { return false; }
    }
    for (let b = 0; b < shared.huds.length; b += 1) { // a HUD label on screen: labels under it step aside
      if (curItem.head && curItem.keepBright) { break; } // the HUD places itself around a pick, a hover or You
      const o = shared.huds[b];
      if (o.on && x < o.x + o.w + 4 && x + w + 4 > o.x && y < o.y + o.h + 2 && y + h + 2 > o.y) { return false; }
    }
    for (let b = 0; b < placed; b += 1) {
      const o = boxes[b];
      if (x < o.x + o.w + gapX && x + w + gapX > o.x && y < o.y + o.h + gapY && y + h + gapY > o.y) { return false; }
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
  const aroundAt = {};
  // the places a name tries round its body when the place below it is taken, nearest first: [toward x,
  // toward y (unit, × the body's radius + gap), the box's own offset (× its width, height), gap px]
  // the pixel skin's farther places (px beyond the body's radius), nearest first, and their sides:
  // [x, y direction, box offset x, y] as in AROUND (above, beside, below and the corners)
  const CALLOUT = [18, 34, 52];
  const CALLOUT_DIRS = [
    [0, -1, -0.5, -1], [1, 0, 0, -0.5], [-1, 0, -1, -0.5], [0.7, -0.7, 0, -1], [-0.7, -0.7, -1, -1],
    [0, 1, -0.5, 0], [0.7, 0.7, 0, 0], [-0.7, 0.7, -1, 0],
  ];
  // A name placed farther out gets a short dashed leader from the plate's nearest edge to its
  // island's rim (never over the character); any other name hides its leader.
  function leader(item, r, x, y, w, h) {
    if (!r) { if (item.leader && !item.leader.hidden) { item.leader.hidden = true; } return; }
    if (!item.leader) { item.leader = document.createElement("i"); item.leader.className = "label-leader"; layer.appendChild(item.leader); }
    const px = Math.max(x, Math.min(item.lx, x + w));
    const py = Math.max(y, Math.min(item.ly, y + h));
    const dx = item.lx - px;
    const dy = item.ly - py;
    const d = Math.hypot(dx, dy);
    const len = Math.max(0, d - r * 0.9); // stop at the island's rim
    item.leader.hidden = len < 4;
    if (len < 4) { return; }
    item.leader.style.width = `${Math.round(len)}px`;
    item.leader.style.transform = `translate(${Math.round(px)}px, ${Math.round(py)}px) rotate(${Math.atan2(dy, dx)}rad)`;
  }
  // (the Cloud Isles web: below and beside first, where a name reads as its own island's, then above; a
  // little farther out before it goes over another island's figure)
  const AROUND = ISLES ? [
    [0.7, 0.7, 0, 0, 0], [-0.7, 0.7, -1, 0, 0], [1, 0, 0, -0.5, 2], [-1, 0, -1, -0.5, 2], [0, 1, -0.5, 0, 10],
    [0, -1, -0.5, -1, 0], [0.7, -0.7, 0, -1, 0], [-0.7, -0.7, -1, -1, 0], [0, -1, -0.5, -1, 10], [0.7, 0.7, 0, 0, 12],
    [-0.7, 0.7, -1, 0, 12], [1, 0, 0, -0.5, 14], [-1, 0, -1, -0.5, 14], [0, 1, -0.5, 0, 20], [0, -1, -0.5, -1, 20],
  ] : [
    [0, -1, -0.5, -1, 0], [1, 0, 0, -0.5, 2], [-1, 0, -1, -0.5, 2], [0.7, -0.7, 0, -1, 0], [-0.7, 0.7, -1, 0, 0],
    [0.7, 0.7, 0, 0, 0], [-0.7, -0.7, -1, -1, 0], [0, -1, -0.5, -1, 10], [0, 1, -0.5, 0, 10],
  ];
  // the Cloud Isles web: how tall an island's figure stands on screen over its feet (around.figure: its
  // height in the world; none elsewhere), lower as the view looks down on it
  const headDir = new THREE.Vector3();
  function isleHead(stage, around) {
    if (!ISLES || !around.figure) { return 0; }
    headDir.subVectors(stage.camera.position, around.position).normalize();
    return around.figure * stage.pxPerUnit(around.position) * Math.max(0.25, Math.sqrt(Math.max(0, 1 - headDir.y * headDir.y)));
  }
  // Labels whose text changed are measured together: each shown whole, every size read, then each
  // put back. Reading one label's size right after another's class changed would lay the page out
  // once per label (time scrubbing changes many counts in one frame).
  const toMeasure = [];
  function measureChanged() {
    toMeasure.length = 0;
    for (const item of order) { if (!item.w || item.unsized) { toMeasure.push(item); } } // (the Cloud Isles plates: measured again once shown)
    if (!toMeasure.length) { return; }
    for (const item of toMeasure) { item.was = item.mode; if (item.was !== "full") { mark(item, "full"); } }
    for (const item of toMeasure) {
      item.w = item.el.offsetWidth || 80; item.h = item.el.offsetHeight || 18;
      item.unsized = ISLES && !item.el.offsetWidth; // a hidden view's plate has no size yet: the default holds until it shows
      item.wMain = Math.max(item.main.offsetWidth || 40, 8) ; item.hMain = item.main.offsetHeight || 16;
      if (item.head) { // a fraction of a pixel can decide whose head is closest
        const b = item.el.getBoundingClientRect();
        const m = item.main.getBoundingClientRect();
        if (m.width) { item.w = b.width; item.h = b.height; item.wMain = m.width; item.hMain = m.height; }
      }
    }
    for (const item of toMeasure) { if (item.was !== "full") { mark(item, item.was || "hidden"); } }
  }
  function update(stage) {
    if (dirty) { order = Array.from(items.values()).sort((a, b) => b.priority - a.priority); dirty = false; }
    measureChanged();
    const { width, height } = stage.size();
    layerW = width; layerH = height;
    avoidAge += 1;
    if (heads || avoidAge > 30) { measureAvoid(); avoidAge = 0; }
    keep.r = 0;
    if (keep.on) {
      stage.project(keep.position, screen);
      if (screen.visible) { keep.x = screen.x; keep.y = screen.y; keep.r = keep.radius * stage.pxPerUnit(keep.position); }
    }
    spriteN = 0;
    lineN = 0;
    let picked = false;
    if (PIXEL || ISLES) { // the pixel skin and the Cloud Isles web: where each character stands (from its feet up to its head): no name covers another one
      for (const item of order) {
        if (!item.around) { continue; }
        stage.project(item.around.position, screen);
        if (!screen.visible) { continue; }
        const head = PIXEL ? pixelHead(item.around.position, item.around.radius * stage.pxPerUnit(item.around.position), width) : isleHead(stage, item.around);
        if (!head) { continue; }
        const s = sprites[spriteN] || (sprites[spriteN] = { item: null, x: 0, y: 0, w: 0, h: 0 });
        const w = Math.max(24, Math.round(head * 0.8));
        s.item = item; s.x = screen.x - w / 2; s.y = screen.y - head; s.w = w; s.h = head;
        if (ISLES) { s.cx = screen.x; s.cy = screen.y; s.rx = item.around.radius * stage.pxPerUnit(item.around.position); s.ry = s.rx * Math.max(0.2, Math.abs(headDir.y)); }
        if (item.markKey) { picked = true; }
        spriteN += 1;
      }
      if (picked && linesOf) { lineN = linesOf(lineBuf); } // the bridges, only while a picked plate is placed
    }
    let placed = 0;
    let brightNames = 0;
    let majorN = 0; // the comic: the names shown, by priority; the first MAJOR_NAMES are full caption boxes
    for (let k = 0; k < order.length; k += 1) {
      const item = order[k];
      curItem = item;
      stage.project(item.position, screen);
      const onScreen = screen.visible && !item.behind && screen.x > -40 && screen.x < width + 40 && screen.y > -20 && screen.y < height + 20;
      let mode = "hidden";
      let callout = 0; // the pixel skin: a name placed farther out (its body's radius on screen, px)
      let x = 0;
      let y = 0;
      let w = 0;
      let h = 0;
      let crowded = false;
      if (item.head) {
        const slot = onScreen && placeHeadName(item, heads, free, placed, performance.now());
        if (slot) {
          mode = slot.line ? "main" : "full";
          x = slot.x; y = slot.y; w = slot.w; h = slot.h;
        }
      } else if (onScreen) {
        if (!item.w || item.unsized) {
          // Measure with the sub line shown, then the name alone.
          const was = item.mode;
          if (was !== "full") { mark(item, "full"); }
          item.w = item.el.offsetWidth || 80; item.h = item.el.offsetHeight || 18;
          item.unsized = ISLES && !item.el.offsetWidth; // a hidden view's plate has no size yet: the default holds until it shows
          item.wMain = Math.max(item.main.offsetWidth || 40, 8) ; item.hMain = item.main.offsetHeight || 16;
          if (was !== "full") { mark(item, was || "hidden"); }
        }
        y = Math.round(screen.y);
        // A label is shown whole or not at all: never cut by the edge of the view.
        x = Math.round(screen.x - item.w / 2);
        const kept = item.id !== keep.id;
        const figures = spriteN; // (the Cloud Isles web, no place left clear of every figure: tried again over one, close beside its own island; not in a crowd, whose names come with a hover)
        for (let turn = 0; turn < (ISLES && figures && figures <= 30 ? 2 : 1) && mode === "hidden"; turn += 1) {
          spriteN = turn ? 0 : figures;
          others = !ISLES || (turn && (item.strong || item.markKey)) ? 0 : figures;
          if (free(x, y, item.w, item.h, placed, kept)) { mode = "full"; w = item.w; h = item.h; }
          else if (item.sub) {
            const xm = Math.round(screen.x - item.wMain / 2);
            if (free(xm, y, item.wMain, item.hMain, placed, kept)) { mode = "main"; x = xm; w = item.wMain; h = item.hMain; }
          }
          if (mode === "hidden" && item.around) { // the other places round the body (AROUND): whole, then the name alone
            stage.project(item.around.position, aroundAt);
            if (aroundAt.visible) {
              const r = item.around.radius * stage.pxPerUnit(item.around.position) + 3;
              // the pixel skin: the body's character stands above it (head px tall); a name never takes a place over it
              const head = PIXEL ? pixelHead(item.around.position, r - 3, width) : isleHead(stage, item.around);
              for (let s = 0; s < 2 && mode === "hidden"; s += 1) {
                const bw = s ? item.wMain : item.w;
                const bh = s ? item.hMain : item.h;
                if (s && !item.sub) { break; }
                gapX = 3; gapY = ISLES && width > 430 ? 8 : 1; // (two plates close together read as one island's)
                for (const [kx, ky, ox, oy, gap] of AROUND) {
                  if (turn && gap > 2) { continue; }
                  const cx = Math.round(aroundAt.x + kx * (r + gap) + ox * bw);
                  const cy = Math.round(aroundAt.y + ky * (r + gap) + oy * bh);
                  if (head && cx < aroundAt.x + 20 && aroundAt.x - 20 < cx + bw && cy < aroundAt.y && aroundAt.y - head < cy + bh) { continue; }
                  if (free(cx, cy, bw, bh, placed, kept)) { mode = s ? "main" : "full"; x = cx; y = cy; w = bw; h = bh; break; }
                }
              }
              gapX = 6; gapY = 3;
              // the pixel skin: no place beside the body is free (a crowd, a narrow phone): the name alone a
              // little farther out (CALLOUT rings), joined to its island by a short dashed leader
              if (PIXEL && mode === "hidden") {
                for (const ring of CALLOUT) {
                  for (const [kx, ky, ox, oy] of CALLOUT_DIRS) {
                    const cx = Math.round(aroundAt.x + kx * (r + ring) + ox * item.wMain);
                    const cy = Math.round(aroundAt.y + ky * (r + ring) + oy * item.hMain);
                    if (head && cx < aroundAt.x + 20 && aroundAt.x - 20 < cx + item.wMain && cy < aroundAt.y && aroundAt.y - head < cy + item.hMain) { continue; } // not over its own character
                    if (free(cx, cy, item.wMain, item.hMain, placed, kept)) { mode = "main"; x = cx; y = cy; w = item.wMain; h = item.hMain; callout = r; item.lx = aroundAt.x; item.ly = aroundAt.y; break; }
                  }
                  if (mode !== "hidden") { break; }
                }
              }
            }
          }
        }
        spriteN = figures;
        others = 0;
        if (mode === "hidden" && item.dot && x > -10 && x < width + 10 && !(kept && keep.r > 0 && Math.hypot(screen.x - keep.x, screen.y - keep.y) < keep.r + 3)) { mode = "dot"; } // no dot on the sun
      }
      if (mode === "full" || mode === "main") {
        if (item.head) {
          // Use the screen anchors even where labels move sideways to fit their boxes.
          for (let i = 0; !item.keepBright && item.head.r <= 4 && i < brightNames; i++) {
            const at = nameAnchors[i];
            if (Math.hypot(at.x - screen.x, at.y - screen.y) < 1.2 * Math.max(at.h, h)) {
              crowded = true;
              break;
            }
          }
          if (!crowded) {
            const at = nameAnchors[brightNames] || (nameAnchors[brightNames] = {});
            at.x = screen.x; at.y = screen.y; at.h = h;
            brightNames += 1;
          }
        }
        if (!boxes[placed]) { boxes[placed] = { x: 0, y: 0, w: 0, h: 0 }; }
        const box = boxes[placed];
        box.x = x; box.y = y; box.w = w; box.h = h;
        placed += 1;
      }
      if (mode === "dot") { x = Math.round(screen.x - 2); y = Math.round(screen.y); }
      if (mode !== "hidden" && (x !== item.x || y !== item.y)) { item.el.style.transform = `translate(${x}px, ${y}px)`; item.x = x; item.y = y; }
      mark(item, mode);
      if (item.head && item.el.classList.contains("is-crowded") !== crowded) {
        item.el.classList.toggle("is-crowded", crowded);
      }
      if (PIXEL) { leader(item, callout, x, y, w, h); }
      if (COMIC && (item.kind === "planet" || item.kind === "focus")) { // a class only: the box keeps its size, so placing is unchanged
        const shownName = mode === "full" || mode === "main";
        const major = shownName && (item.strong || majorN < MAJOR_NAMES);
        if (shownName && !item.strong) { majorN += 1; }
        if (item.el.classList.contains("is-major") !== major) { item.el.classList.toggle("is-major", major); }
      }
    }
    shared.n = placed;
    if (heads) { shared.heads = heads; shared.avoid = avoid; shared.avoidN = avoidN; }
  }

  return {
    element: layer,
    set,
    // inspection (#debug=1): names shown over another character (the pixel skin), as the last update placed them
    figureHits() {
      let n = 0;
      for (const item of items.values()) {
        if (item.mode !== "full" && item.mode !== "main") { continue; }
        const w = item.mode === "full" ? item.w : item.wMain;
        const h = item.mode === "full" ? item.h : item.hMain;
        for (let b = 0; b < spriteN; b += 1) {
          const o = sprites[b];
          if (o.item !== item && item.x < o.x + o.w && item.x + w > o.x && item.y < o.y + o.h && item.y + h > o.y) { n += 1; }
        }
      }
      return n;
    },
    remove(id) {
      const item = items.get(id);
      if (!item) { return; }
      if (item.head && item.slot) { item.head.retryAt = performance.now() + 180; }
      item.el.remove();
      if (item.leader) { item.leader.remove(); }
      items.delete(id);
      dirty = true;
    },
    has(id) { return items.has(id); },
    setLines(fn) { linesOf = fn; }, // the pixel skin: fn(out) fills screen segments (x0, y0, x1, y1) of the bridges and returns how many
    keepOff(id, position = null, radius = 0) { keep.id = id; keep.on = Boolean(position); if (position) { keep.position.copy(position); keep.radius = radius; } },
    clear() { items.forEach((item) => { item.el.remove(); if (item.leader) { item.leader.remove(); } }); items.clear(); dirty = true; },
    update,
    dispose() { layer.remove(); items.clear(); LABEL_BOXES.delete(container); },
  };
}

/* HUD: sci-fi hover and selection feedback ----------------------------------------------
   createHud(container, {variant}) → hud      variant "hover" (paper-white) or "selection" (amber)
   hud.show({position, headY, radius, meta, title, sub, avoid})
       position  world point: a planet's centre, field.pointOn(i, field.pickedU) for an arc,
                 or field.pickedPoint for a filament (copied; follow a moving body by calling
                 show() again or hud.track(vector) once with a vector you keep updating)
       headY     Pixel only: from the projected centre to the sprite's top screen coordinate (CSS px)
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
    if (PIXEL) { corner.classList.add("px-hud"); }
    if (ISLES) { corner.classList.add("isl-hud"); }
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
  // the Cloud Isles skin: how many more memories a plank's bucket holds, and a line naming the
  // earlier memory a hovered one replaced (each a row of its own, hidden when empty)
  const more = ISLES ? document.createElement("span") : null;
  const note = ISLES ? document.createElement("span") : null;
  if (ISLES) {
    more.className = "hud-sub isl-more";
    note.className = "hud-sub isl-note";
    more.hidden = true; note.hidden = true;
    title.after(more);
    label.append(note);
  }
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
      const changed = !target.on || target.title !== (t.title || "") || target.meta !== (t.meta || "")
        || (ISLES && (more.textContent !== (t.more || "") || note.textContent !== (t.note || "")));
      if (changed) { inset.age = 1e9; } // re-measure the panels at once (the card may just have opened)
      target.on = true;
      target.position.copy(t.position);
      target.tracked = null;
      target.headY = t.headY;
      target.radius = t.radius || 0;
      target.avoid = t.avoid || null; // [{position, radius}]: bodies the label must not cover (the planet of a hovered arc)
      if (changed) {
        target.title = t.title || "";
        target.meta = t.meta || "";
        meta.textContent = target.meta;
        title.textContent = target.title;
        sub.textContent = t.sub || "";
        if (ISLES) {
          more.textContent = t.more || ""; more.hidden = !t.more;
          note.textContent = t.note || ""; note.hidden = !t.note;
        }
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
        const top = target.headY ? Math.round(target.headY(screen) - ry - 12) : 0;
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
export function pickPlanet(stage, planets, x, y, marginPx = 6) {
  let best = -1;
  let bestD = Infinity;
  const screen = PICK_SCREEN;
  const pos = PICK_POS;
  planets.forEach((p, i) => {
    if (!p || !p.object.visible) { return; }
    p.object.getWorldPosition(pos);
    stage.project(pos, screen);
    if (!screen.visible) { return; }
    if (p.pickAt) { const d = p.pickAt(screen, x, y, marginPx); if (d < bestD) { bestD = d; best = i; } return; } // the Cloud Isles skin's islands: their own shape on screen
    const r = Math.max(8, p.radius * stage.pxPerUnit(pos)) + marginPx;
    const d = Math.hypot(screen.x - x, screen.y - y);
    if (d < r && d < bestD) { bestD = d; best = i; }
  });
  return best;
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
   - createTimeCurrent  the time axis: a wide current of fine stardust and haze, cool
                        blue-violet, flowing slowly forward (no line anywhere).
   - createWake         an entity's trace: the diffuse, turbulent wake it leaves in the current.
   - createRipples      faint concentric spacetime ripples across the current at months/years.
   - createTimeGate     "now": a soft, wide cool-violet ripple and a faint slice of the current.
   Mystery: createDeepSky (drifting volumetric nebula, dust lanes, distant galaxies),
   createBokehStars (defocused far stars), createSpacetimeFabric (a curved grid that dips into
   gravity wells under massive entities), createStarFlare (god rays through the dust and an
   anamorphic streak from the user's star), createDepthHaze (far things fade into mist).
   installSpacetimePipeline renders three layers (LAYER): time and the far sky at half
   resolution and blurred (depth of field), then sharp space, then planets and memories,
   never blurred. The high tier alone keeps the blur and the god rays; medium drops them and
   the sky's warp; low also drops the sky.
   createGlintField (four-point glints: the user's words, a memory's scan-in tip) and
   createDissolveDust (a past memory dissolving into drifting dust) are memory light.
   ========================================================================================== */

export const LAYER = Object.freeze({ fg: 0, time: 1, space: 2 });

export const SPACETIME = Object.freeze({
  cool: "#8f98cc",      // the current: pale blue-violet, low saturation
  coolDeep: "#2e3563",  // its edges
  pale: "#c3c8e4",      // its core and finest dust
  mist: "#060b12",      // depth haze
  flare: "#b8c4f2",     // the anamorphic streak
});

/* Put an object (and everything under it) on one render layer. */
export function onLayer(object, layer) {
  object.traverse((o) => o.layers.set(layer));
  return object;
}

const FS_VERT = `
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;

/* The layered render: time (soft, optionally half resolution + blur), space (sharp), then the
   foreground (planets and memories). Replaces the stage's RenderPass. */
class LayeredRenderPass extends Pass {
  constructor(scene, camera) {
    super();
    this.scene = scene;
    this.camera = camera;
    this.needsSwap = false;
    this.spread = 1.35;   // blur radius in half-resolution texels (0: no blur)
    this.clearColor = new THREE.Color(PALETTE.space);
    this.saved = new THREE.Color();
    this.half = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType });
    this.half2 = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType });
    this.blurMat = new THREE.ShaderMaterial({
      uniforms: { tMap: { value: null }, uStep: { value: new THREE.Vector2() } },
      vertexShader: FS_VERT,
      fragmentShader: `
        uniform sampler2D tMap; uniform vec2 uStep; varying vec2 vUv;
        void main() {
          vec4 c = texture2D(tMap, vUv) * 0.2270270270;
          c += (texture2D(tMap, vUv + uStep * 1.3846153846) + texture2D(tMap, vUv - uStep * 1.3846153846)) * 0.3162162162;
          c += (texture2D(tMap, vUv + uStep * 3.2307692308) + texture2D(tMap, vUv - uStep * 3.2307692308)) * 0.0702702703;
          gl_FragColor = c;
        }`,
      depthTest: false, depthWrite: false,
    });
    this.copyMat = new THREE.ShaderMaterial({
      uniforms: { tMap: { value: null } },
      vertexShader: FS_VERT,
      fragmentShader: "uniform sampler2D tMap; varying vec2 vUv; void main() { gl_FragColor = texture2D(tMap, vUv); }",
      depthTest: false, depthWrite: false,
    });
    this.quad = new FullScreenQuad(this.blurMat);
  }

  setSize(width, height) {
    const w = Math.max(1, Math.round(width / 2));
    const h = Math.max(1, Math.round(height / 2));
    this.half.setSize(w, h);
    this.half2.setSize(w, h);
  }

  // setClearColor converts for the render target bound at that moment (sRGB for the screen,
  // linear for a target), so the clear colour is set after the target is bound.
  clearTo(renderer, rt) {
    renderer.setRenderTarget(rt);
    renderer.setClearColor(this.clearColor, 1);
    renderer.clear();
  }

  render(renderer, writeBuffer, readBuffer) {
    const cam = this.camera;
    const mask = cam.layers.mask;
    renderer.getClearColor(this.saved);
    const alpha = renderer.getClearAlpha();
    const auto = renderer.autoClear;
    renderer.autoClear = false;
    const target = this.renderToScreen ? null : readBuffer;
    // Time and the far sky: always at half resolution (soft by nature, and the costliest
    // fragments), blurred by the depth of field on the tiers that keep it.
    cam.layers.set(LAYER.time);
    this.clearTo(renderer, this.half);
    renderer.render(this.scene, cam);
    let src = this.half;
    if (this.spread > 0) {
      this.quad.material = this.blurMat;
      this.blurMat.uniforms.tMap.value = this.half.texture;
      this.blurMat.uniforms.uStep.value.set(this.spread / this.half.width, 0);
      renderer.setRenderTarget(this.half2);
      this.quad.render(renderer);
      this.blurMat.uniforms.tMap.value = this.half2.texture;
      this.blurMat.uniforms.uStep.value.set(0, this.spread / this.half.height);
      renderer.setRenderTarget(this.half);
      this.quad.render(renderer);
      src = this.half;
    }
    this.clearTo(renderer, target);
    this.quad.material = this.copyMat;
    this.copyMat.uniforms.tMap.value = src.texture;
    this.quad.render(renderer);
    renderer.clearDepth();
    cam.layers.set(LAYER.space);
    renderer.render(this.scene, cam);
    renderer.clearDepth();
    cam.layers.set(LAYER.fg);
    renderer.render(this.scene, cam);
    cam.layers.mask = mask;
    renderer.setClearColor(this.saved, alpha);
    renderer.autoClear = auto;
  }

  dispose() {
    this.half.dispose(); this.half2.dispose(); this.blurMat.dispose(); this.copyMat.dispose(); this.quad.dispose();
  }
}

/* installSpacetimePipeline(stage) → pipe
   The time layer is drawn at half resolution on every tier; the depth of field blurs it on the
   high tier (spread 1.35), lightly on medium (0.55), not on low.
   pipe.blur (true on the high tier) · pipe.timeDpr() (pixel ratio of the time layer: point
   sizes on it use it) · pipe.dispose() */
export function installSpacetimePipeline(stage) {
  const pass = new LayeredRenderPass(stage.scene, stage.camera);
  const old = stage.composer.passes[0];
  stage.composer.removePass(old);
  if (old.dispose) { old.dispose(); }
  stage.composer.insertPass(pass, 0);
  stage.scene.background = null; // a colour background would force a clear between layers
  let high = true;
  const offQ = stage.onQuality((q) => { high = q.name === "high"; pass.spread = high ? 1.35 : q.name === "medium" ? 0.55 : 0; });
  return {
    pass,
    get blur() { return high; },
    timeDpr() { return stage.renderer.getPixelRatio() * 0.5; },
    dispose() { offQ(); pass.dispose(); },
  };
}

/* createDepthHaze({color, amount}) → haze
   haze.patch(material) or haze.patchObject(object3d): far things fade into mist (additive
   light dims, solid bodies blend toward the mist colour). A selected memory (highlight 2) and
   an emphasised planet are never hazed. Works on the ShaderMaterials of this file whose vertex
   shader ends with gl_Position = projectionMatrix * mv; others are left alone.
   haze.update(focusDistance): the mist starts beyond the focus, so the focal entity is clear. */
export function createDepthHaze({ color = SPACETIME.mist, amount = 0.82 } = {}) {
  const uniforms = {
    uHazeNear: { value: 40 }, uHazeFar: { value: 130 },
    uHazeColor: { value: new THREE.Color(color) }, uHazeAmount: { value: amount },
  };
  const tail = /gl_FragColor = vec4\(([^;]*)\);(\s*\}\s*)$/;
  function patch(material) {
    if (!material || !material.isShaderMaterial || material.userData.qmHaze) { return false; }
    const vs = material.vertexShader;
    const fs = material.fragmentShader;
    if (!vs.includes("gl_Position = projectionMatrix * mv;") || !tail.test(fs)) { return false; }
    const solid = !material.transparent;
    const keep = [];
    if (fs.includes("varying float vHi;")) { keep.push("step(1.5, vHi)"); }
    if (fs.includes("uniform float uEmphasis;")) { keep.push("clamp(uEmphasis, 0.0, 1.0)"); }
    const keepExpr = keep.length === 2 ? `max(${keep[0]}, ${keep[1]})` : keep.length ? keep[0] : "0.0";
    material.userData.qmHaze = true;
    material.onBeforeCompile = (shader) => {
      Object.assign(shader.uniforms, uniforms);
      shader.vertexShader = "varying float vQmDepth;\n" + shader.vertexShader.replace(
        "gl_Position = projectionMatrix * mv;", "gl_Position = projectionMatrix * mv; vQmDepth = -mv.z;");
      shader.fragmentShader = "varying float vQmDepth;\nuniform float uHazeNear; uniform float uHazeFar; uniform vec3 uHazeColor; uniform float uHazeAmount;\n" +
        shader.fragmentShader.replace(tail, (m, inner, end) => `{ vec4 qmC = vec4(${inner});
          float qmF = smoothstep(uHazeNear, uHazeFar, vQmDepth) * uHazeAmount * (1.0 - ${keepExpr});
          ${solid ? "qmC.rgb = mix(qmC.rgb, uHazeColor, qmF);" : "qmC *= 1.0 - qmF;"}
          gl_FragColor = qmC; }${end}`);
    };
    material.customProgramCacheKey = () => `qmHaze|${solid}|${keepExpr}`;
    material.needsUpdate = true;
    return true;
  }
  return {
    uniforms,
    patch,
    patchObject(object) { object.traverse((o) => { if (o.material) { patch(o.material); } }); },
    update(focusDistance) {
      uniforms.uHazeNear.value = focusDistance * 1.25;
      uniforms.uHazeFar.value = focusDistance * 3.6;
    },
  };
}

/* createTimeCurrent(stage, {from, to, sigma, flatten, count}) → current
   The time axis as a current: the axis runs along x from `from` to `to` (through from.y,
   from.z). A haze tube (time layer) whose density is the integral of a gaussian profile
   along each view ray, with wisps flowing forward; and fine stardust (space layer) drifting
   with it, whose grains turn into soft bokeh discs away from the focus distance.
   current.setNow(x) (ahead of now the current is fainter) · setFocus(distance) ·
   setTimeDpr(px ratio of the time layer) · setOpacity(a) · object · dispose() */
export function createTimeCurrent(stage, { from, to, sigma = 5.5, flatten = 0.74, count = 16000, seed = 5 } = {}) {
  const len = to.x - from.x;
  const group = new THREE.Group();
  const shared = {
    uTime: stage.uniforms.uTime, uO: { value: from.clone() }, uLen: { value: len }, uSigma: { value: sigma },
    uFlat: { value: flatten }, uNowX: { value: to.x }, uOpacity: { value: 1 },
    uCool: { value: new THREE.Color(SPACETIME.cool) }, uDeep: { value: new THREE.Color(SPACETIME.coolDeep) },
    uPale: { value: new THREE.Color(SPACETIME.pale) },
  };
  const hazeMat = new THREE.ShaderMaterial({
    uniforms: { ...shared, uGain: { value: 0.095 } },
    vertexShader: `
      varying vec3 vWorld;
      void main() { vec4 w = modelMatrix * vec4(position, 1.0); vWorld = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }`,
    fragmentShader: `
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
        vec2 dir = c2 / max(sqrt(d2), 1e-3);
        float n = qmFbm(vec3((xq - uO.x) * 0.06 - uTime * 0.018, dir * 1.25 + sqrt(d2) * 0.12));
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
  tube.scale.set(len, Rg * flatten, Rg);
  tube.position.set(from.x + len / 2, from.y, from.z);
  tube.frustumCulled = false;
  tube.renderOrder = -5;
  onLayer(tube, LAYER.time);
  group.add(tube);

  let sd = seed * 7919;
  const rnd = () => { sd = (sd * 16807) % 2147483647; return sd / 2147483647; };
  const aSeed = new Float32Array(count * 4);
  for (let i = 0; i < count; i++) { aSeed.set([rnd(), rnd(), rnd(), rnd()], i * 4); }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geo.setAttribute("aSeed", new THREE.BufferAttribute(aSeed, 4));
  const dustMat = new THREE.ShaderMaterial({
    uniforms: { ...shared, uDpr: { value: 1 }, uFocus: { value: 40 } },
    vertexShader: `
      attribute vec4 aSeed;
      uniform float uTime; uniform vec3 uO; uniform float uLen; uniform float uSigma; uniform float uFlat;
      uniform float uNowX; uniform float uOpacity; uniform float uDpr; uniform float uFocus;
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
        float size = min(base + coc * 8.0 * uDpr, 30.0 * uDpr);
        gl_PointSize = size;
        vBokeh = smoothstep(3.0 * uDpr, 9.0 * uDpr, size);
        vColor = mix(uPale, uCool, smoothstep(0.0, 1.3, rad / uSigma));
        vColor = mix(vColor, uDeep * 2.2, step(0.9, fract(aSeed.z * 17.0)) * 0.5);
        float ends = smoothstep(0.0, 0.06, s) * smoothstep(1.0, 0.94, s);
        float future = mix(1.0, 0.45, smoothstep(uNowX, uNowX + 8.0, x));
        float conserve = max((base * base) / (size * size), 0.05);
        vAlpha = ends * future * (0.28 + 0.6 * exp(-rad * rad / (uSigma * uSigma))) * (0.55 + 0.45 * aSeed.w) * conserve * uOpacity;
      }`,
    fragmentShader: `
      varying vec3 vColor; varying float vAlpha; varying float vBokeh;
      void main() {
        vec2 d = gl_PointCoord - 0.5;
        float r = length(d);
        float soft = exp(-r * r * 18.0);
        float disc = smoothstep(0.5, 0.4, r) * (0.62 + 0.38 * smoothstep(0.26, 0.47, r));
        float a = mix(soft, disc, vBokeh) * vAlpha;
        gl_FragColor = vec4(vColor * a * 1.5, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const dust = new THREE.Points(geo, dustMat);
  dust.frustumCulled = false;
  onLayer(dust, LAYER.space);
  group.add(dust);
  const offF = stage.onFrame(() => { dustMat.uniforms.uDpr.value = stage.renderer.getPixelRatio(); });
  const offQ = stage.onQuality((q) => geo.setDrawRange(0, Math.round(count * q.particles)));
  return {
    object: group,
    setNow(x) { shared.uNowX.value = x; },
    setFocus(distance) { dustMat.uniforms.uFocus.value = distance; },
    setOpacity(a) { shared.uOpacity.value = a; },
    setGain(g) { hazeMat.uniforms.uGain.value = g; },
    dispose() { offF(); offQ(); tube.geometry.dispose(); hazeMat.dispose(); geo.dispose(); dustMat.dispose(); },
  };
}

/* createWake(stage, {count, glowCount, color, samples}) → wake
   An entity's path through time drawn as the wake it leaves in the current: drifting,
   turbulent particles laid along the path behind the head, denser and brighter near it,
   spreading and cooling as they age, fading far back (a faint floor keeps the whole path
   readable). Two layers share the motion: fine grains (space layer, sharp) and a soft glow
   (time layer). Everything is computed on the GPU from a path texture: moving the head costs
   one uniform. wake.setPath(points) (oldest first) · setHead(u) · setFade(u) (e-fold length in
   path units) · setColor(c) · setTimeDpr(r) · pointAt(u, out) · object · dispose() */
export function createWake(stage, { count = 4200, glowCount = 1100, color = SPACETIME.cool, samples = 512 } = {}) {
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
    uniform float uOpacity; uniform float uDpr; uniform float uGlow; uniform vec3 uColor; uniform vec3 uCool;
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
      float glow = (9.0 + 22.0 * aSeed.y) * (0.5 + 0.5 * min(age * 2.0, 1.0)) * 34.0 / depth;
      gl_PointSize = clamp(mix(fine, glow, uGlow) * uDpr, 1.0, 72.0 * uDpr);
      float fade = max(exp(-age), 0.13 * exp(-age * 0.12));
      float alive = step(0.0, u) * step(back, uHead) * sin(3.14159265 * drift);
      vAlpha = alive * fade * (0.35 + 0.65 * head) * uOpacity * mix(1.0, 0.16, uGlow);
      // Time's colour only: cool, low-saturation violet (never the warm white of memory light).
      vColor = mix(mix(uColor, uCool, 0.85), uCool, clamp(age * 0.45, 0.0, 1.0));
      vColor = mix(vColor, vec3(0.78, 0.8, 0.95), head * 0.3);
    }`;
  const fragment = `
    uniform float uGlow; varying vec3 vColor; varying float vAlpha;
    void main() {
      vec2 d = gl_PointCoord - 0.5;
      float a = exp(-dot(d, d) * mix(16.0, 7.0, uGlow)) * vAlpha;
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
      uniforms: { ...uniforms, uDpr: { value: 1 }, uGlow: { value: glow } },
      vertexShader: vertex, fragmentShader: fragment,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const p = new THREE.Points(geo, mat);
    p.frustumCulled = false;
    onLayer(p, glow ? LAYER.time : LAYER.space);
    return { p, geo, mat, n };
  }
  const fine = points(count, 0, 60);
  const glow = points(glowCount, 1, 70);
  const group = new THREE.Group();
  group.add(glow.p, fine.p);
  let timeDpr = null;
  const offF = stage.onFrame(() => {
    const dpr = stage.renderer.getPixelRatio();
    fine.mat.uniforms.uDpr.value = dpr;
    glow.mat.uniforms.uDpr.value = timeDpr === null ? dpr : timeDpr;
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
    setTimeDpr(r) { timeDpr = r; },
    pointAt(u, out = new THREE.Vector3()) { return curve ? out.copy(curve.getPointAt(Math.max(0, Math.min(1, u)))) : out; },
    dispose() { offF(); offQ(); tex.dispose(); fine.geo.dispose(); fine.mat.dispose(); glow.geo.dispose(); glow.mat.dispose(); },
  };
}

/* createRipples(stage, capacity) → ripples (time layer)
   Faint concentric spacetime ripples across the time axis (x): soft cool rings in the y-z
   plane, slowly breathing outward. ripples.set(i, {x, y, z, radius, flatten, strength, phase})
   · setCount(n) · commit() · object · dispose() */
export function createRipples(stage, capacity = 96) {
  const SEG = 128;
  const geo = new THREE.InstancedBufferGeometry();
  geo.setIndex(stripIndex(SEG));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SEG + 1) * 2 * 3), 3));
  geo.setAttribute("aUV", new THREE.BufferAttribute(stripUV(SEG), 2));
  const iRing = new THREE.InstancedBufferAttribute(new Float32Array(capacity * 4), 4);
  const iLook = new THREE.InstancedBufferAttribute(new Float32Array(capacity * 4), 4);
  geo.setAttribute("iRing", iRing);
  geo.setAttribute("iLook", iLook);
  geo.instanceCount = 0;
  const mat = new THREE.ShaderMaterial({
    uniforms: { uTime: stage.uniforms.uTime, uColor: { value: new THREE.Color(SPACETIME.cool) } },
    vertexShader: `
      attribute vec2 aUV; attribute vec4 iRing; attribute vec4 iLook;
      uniform float uTime;
      varying vec2 vUV; varying float vStrength; varying float vTh; varying float vPhase;
      void main() {
        float th = aUV.x * 6.2831853;
        float wave = fract(uTime * 0.035 + iLook.w);
        float rad = iRing.w * (1.0 + 0.07 * wave);
        float w = iRing.w * 0.12;
        float rr = rad + aUV.y * w;
        vec3 p = vec3(iRing.x, iRing.y + sin(th) * rr * iLook.y, iRing.z + cos(th) * rr);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        vUV = aUV; vTh = th; vPhase = iLook.w;
        vStrength = iLook.x * (1.0 - 0.45 * wave);
      }`,
    fragmentShader: `
      uniform float uTime; uniform vec3 uColor;
      varying vec2 vUV; varying float vStrength; varying float vTh; varying float vPhase;
      void main() {
        float v = vUV.y;
        float band = exp(-v * v * 2.6);
        float shimmer = 0.7 + 0.3 * sin(vTh * 5.0 + uTime * 0.25 + vPhase * 20.0);
        float a = band * vStrength * shimmer;
        gl_FragColor = vec4(uColor * a, a);
      }`,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.frustumCulled = false;
  mesh.renderOrder = -4;
  onLayer(mesh, LAYER.time);
  let count = 0;
  return {
    object: mesh,
    set(i, { x, y = 0, z = 0, radius, flatten = 0.74, strength = 0.1, phase = 0 }) {
      iRing.setXYZW(i, x, y, z, radius);
      iLook.setXYZW(i, strength, flatten, 0, phase);
    },
    setCount(n) { count = Math.min(n, capacity); geo.instanceCount = count; },
    get count() { return count; },
    commit() { iRing.needsUpdate = true; iLook.needsUpdate = true; },
    dispose() { geo.dispose(); mat.dispose(); },
  };
}

/* createTimeGate(stage, {radius, flatten}) → gate (space layer)
   "Now": a soft, wide, low-alpha cool-violet ripple across the time axis (x) and a faint slice
   of the current with a slow sweep (time, never a crisp line and never amber). gate.object (move it with object.position) · setOpacity · dispose */
export function createTimeGate(stage, { radius = 8, flatten = 0.74 } = {}) {
  // "Now" is time, so it speaks the time language: a wide, soft, low-alpha cool-violet ripple
  // (never a crisp line, never amber: amber is the user's words) with a slow sweep through a
  // faint slice of the current. The amber date label at the planet is the only warm mark.
  const SEG = 256;
  const uniforms = {
    uTime: stage.uniforms.uTime, uColor: { value: new THREE.Color(SPACETIME.pale).lerp(new THREE.Color(SPACETIME.cool), 0.5) },
    uRadius: { value: radius }, uOpacity: { value: 1 },
  };
  const geo = new THREE.BufferGeometry();
  const pos = new Float32Array((SEG + 1) * 2 * 3);
  const uv = new Float32Array((SEG + 1) * 2 * 2);
  for (let i = 0; i <= SEG; i++) {
    const th = (i / SEG) * Math.PI * 2;
    for (let k = 0; k < 2; k++) {
      const r = radius * (k ? 1.12 : 0.82);
      const j = i * 2 + k;
      pos.set([0, Math.sin(th) * r * flatten, Math.cos(th) * r], j * 3);
      uv.set([i / SEG, k ? 1 : -1], j * 2);
    }
  }
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geo.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  geo.setIndex(stripIndex(SEG));
  const ringMat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `
      uniform vec3 uColor; uniform float uOpacity; uniform float uTime;
      varying vec2 vUv;
      ${NOISE_GLSL}
      void main() {
        float v = vUv.y;
        float th = vUv.x * 6.2831853;
        float band = exp(-v * v * 3.2);
        float breath = 0.75 + 0.25 * sin(uTime * 0.5);
        float haze = 0.55 + 0.45 * qmNoise(vec3(cos(th) * 2.0, sin(th) * 2.0, v * 1.5 + uTime * 0.08));
        float sweep = pow(fract(vUv.x - uTime * 0.03), 10.0) * 0.6;
        float a = band * (0.11 * haze * breath + 0.12 * sweep) * uOpacity;
        gl_FragColor = vec4(uColor * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const ring = new THREE.Mesh(geo, ringMat);
  ring.frustumCulled = false;
  ring.renderOrder = -2;
  const discGeo = new THREE.CircleGeometry(1, 96).rotateY(Math.PI / 2);
  const discMat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: "varying vec3 vP; void main() { vP = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `
      uniform vec3 uColor; uniform float uTime; uniform float uOpacity;
      varying vec3 vP;
      void main() {
        float r = length(vP.yz);
        float ang = atan(vP.y, vP.z);
        float sweep = pow(fract((ang / 6.2831853) - uTime * 0.03), 12.0);
        float a = (smoothstep(0.3, 1.0, r) * 0.022 + sweep * smoothstep(0.2, 0.95, r) * 0.03) * uOpacity;
        gl_FragColor = vec4(uColor * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const disc = new THREE.Mesh(discGeo, discMat);
  disc.scale.set(1, radius * 0.9 * flatten, radius * 0.9);
  disc.frustumCulled = false;
  disc.renderOrder = -3;
  const group = new THREE.Group();
  group.add(disc, ring);
  onLayer(group, LAYER.space);
  return {
    object: group,
    setOpacity(a) { uniforms.uOpacity.value = a; },
    dispose() { geo.dispose(); ringMat.dispose(); discGeo.dispose(); discMat.dispose(); },
  };
}

/* createSpacetimeFabric(stage, {x0, x1, z0, z1, y, cell}) → fabric (space layer)
   A faint curved grid under the scene that dips into gravity wells beneath massive entities.
   fabric.setWell(i, x, z, depth, radius) (positional: no allocation per frame) · setWellCount(n) · setFocus(vec3, radius) ·
   setOpacity(a) · object · dispose(). Lines fade away from the focus and with distance. */
export function createSpacetimeFabric(stage, { x0 = -100, x1 = 100, z0 = -45, z1 = 45, y = -15, cell = 2.6, segX = 220, segZ = 96 } = {}) {
  const MAX = 32;
  const wells = Array.from({ length: MAX }, () => new THREE.Vector4(0, 0, 0, 1));
  const uniforms = {
    uWells: { value: wells }, uWellCount: { value: 0 }, uColor: { value: new THREE.Color(SPACETIME.cool) },
    uFocus: { value: new THREE.Vector3() }, uRadius: { value: 70 }, uAlpha: { value: 0.1 }, uCell: { value: cell },
  };
  const geo = new THREE.PlaneGeometry(x1 - x0, z1 - z0, segX, segZ).rotateX(-Math.PI / 2).translate((x0 + x1) / 2, y, (z0 + z1) / 2);
  const mat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      uniform vec4 uWells[${MAX}]; uniform int uWellCount;
      varying vec3 vWorld; varying float vWell; varying float vDepth;
      void main() {
        vec4 w = modelMatrix * vec4(position, 1.0);
        float dip = 0.0;
        for (int i = 0; i < ${MAX}; i++) {
          if (i >= uWellCount) { break; }
          vec4 wl = uWells[i];
          vec2 d = w.xz - wl.xy;
          float k = dot(d, d) / (wl.w * wl.w);
          dip += wl.z / pow(1.0 + k, 1.5);
        }
        w.y -= dip;
        vWorld = w.xyz; vWell = dip;
        vec4 mv = viewMatrix * w;
        vDepth = -mv.z;
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor; uniform vec3 uFocus; uniform float uRadius; uniform float uAlpha; uniform float uCell;
      varying vec3 vWorld; varying float vWell; varying float vDepth;
      void main() {
        vec2 g = vWorld.xz / uCell;
        vec2 fw = fwidth(g);
        vec2 l = abs(fract(g - 0.5) - 0.5) / (max(fw, vec2(1e-4)) * 1.8); // soft: a fabric, not a lattice
        float line = 1.0 - min(min(l.x, l.y), 1.0);
        float dense = 1.0 - smoothstep(0.22, 0.55, max(fw.x, fw.y));
        vec2 dd = vWorld.xz - uFocus.xz;
        float focus = exp(-dot(dd, dd) / (uRadius * uRadius));
        float well = clamp(vWell * 0.3, 0.0, 1.0);
        float a = line * dense * focus * uAlpha * (1.0 + 0.9 * well);
        a += well * well * 0.025 * focus;
        gl_FragColor = vec4(uColor * a, a);
      }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.frustumCulled = false;
  mesh.renderOrder = -3;
  onLayer(mesh, LAYER.space);
  const offQ = stage.onQuality((q) => { uniforms.uAlpha.value = q.name === "low" ? 0.07 : 0.1; });
  return {
    object: mesh,
    setWell(i, x, z, depth, radius) { if (i < MAX) { wells[i].set(x, z, depth, radius); } },
    setWellCount(n) { uniforms.uWellCount.value = Math.min(n, MAX); },
    setFocus(v, radius) { uniforms.uFocus.value.copy(v); if (radius) { uniforms.uRadius.value = radius; } },
    setOpacity(a) { uniforms.uAlpha.value = a; },
    dispose() { offQ(); geo.dispose(); mat.dispose(); },
  };
}

/* createStarFlare(stage, {color}) → flare
   God rays through the dust (time layer, so they soften with the depth of field) and a thin
   anamorphic streak (space layer), both screen-space, from a world point (the user's star).
   flare.setSource(worldPos, worldRadius, strength) every frame (strength 0 hides it) ·
   object · dispose(). The rays are drawn on the high tier only. */
export function createStarFlare(stage, { color = PALETTE.paper } = {}) {
  const uniforms = {
    uTime: stage.uniforms.uTime, uSun: { value: new THREE.Vector2() }, uAspect: { value: 1 },
    uSize: { value: 0.05 }, uStrength: { value: 0 }, uColor: { value: new THREE.Color(color).lerp(new THREE.Color(SPACETIME.pale), 0.35) },
    uStreak: { value: new THREE.Color(SPACETIME.flare) },
  };
  const tri = new THREE.BufferGeometry();
  tri.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3));
  const raysMat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: "varying vec2 vNdc; void main() { vNdc = position.xy; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: `
      uniform vec2 uSun; uniform float uAspect; uniform float uSize; uniform float uStrength; uniform float uTime; uniform vec3 uColor;
      varying vec2 vNdc;
      ${NOISE_GLSL}
      void main() {
        vec2 d = vNdc - uSun;
        d.x *= uAspect;
        float r = length(d) + 1e-4;
        vec2 dir = d / r;
        float rays = smoothstep(0.4, 0.8, qmFbm(vec3(dir * 3.0, uTime * 0.015)));
        float fine = qmNoise(vec3(dir * 15.0, uTime * 0.025));
        float dust = smoothstep(0.25, 0.75, qmNoise(vec3(d * 3.2 + uTime * 0.008, 1.7)));
        float fall = exp(-r / (0.16 + uSize * 2.2));
        float a = rays * (0.55 + 0.45 * fine) * fall * (0.35 + 0.65 * dust) * uStrength;
        a += exp(-r * r / (uSize * uSize * 10.0 + 0.003)) * 0.18 * uStrength;
        gl_FragColor = vec4(uColor * a, a);
      }`,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const rays = new THREE.Mesh(tri, raysMat);
  rays.frustumCulled = false;
  rays.renderOrder = -10;
  onLayer(rays, LAYER.time);
  const quad = new THREE.BufferGeometry();
  quad.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
  quad.setIndex([0, 1, 2, 0, 2, 3]);
  const streakMat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      uniform vec2 uSun; uniform float uSize; uniform float uAspect;
      varying vec2 vP;
      void main() {
        vP = position.xy;
        float w = clamp(uSize * 5.0, 0.12, 0.45);
        float h = clamp(uSize * 0.3, 0.003, 0.016) * uAspect;
        gl_Position = vec4(uSun + position.xy * vec2(w, h), 0.0, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 uStreak; uniform float uStrength;
      varying vec2 vP;
      void main() {
        float x = min(abs(vP.x), 1.0);
        float y = abs(vP.y);
        float a = exp(-y * 5.0) * pow(1.0 - x, 3.0) * 0.18 + exp(-y * 26.0) * pow(1.0 - x, 6.0) * 0.4;
        a *= uStrength;
        gl_FragColor = vec4(uStreak * a, a);
      }`,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const streak = new THREE.Mesh(quad, streakMat);
  streak.frustumCulled = false;
  streak.renderOrder = 10;
  onLayer(streak, LAYER.space);
  const group = new THREE.Group();
  group.add(rays, streak);
  let raysOn = true;
  const offQ = stage.onQuality((q) => { raysOn = q.name === "high"; });
  const screen = {};
  return {
    object: group,
    setSource(pos, worldRadius, strength) {
      stage.project(pos, screen);
      const { width, height } = stage.size();
      const pxR = worldRadius * stage.pxPerUnit(pos);
      const off = screen.depth <= 0 || screen.x < -width * 0.5 || screen.x > width * 1.5 || screen.y < -height * 0.5 || screen.y > height * 1.5;
      const s = off ? 0 : strength;
      uniforms.uStrength.value = s;
      uniforms.uSun.value.set((screen.x / width) * 2 - 1, 1 - (screen.y / height) * 2);
      uniforms.uAspect.value = width / height;
      uniforms.uSize.value = (pxR / height) * 2;
      rays.visible = raysOn && s > 0.001;
      streak.visible = s > 0.001;
    },
    dispose() { offQ(); tri.dispose(); raysMat.dispose(); quad.dispose(); streakMat.dispose(); },
  };
}

/* Deep sky: the universe behind everything ------------------------------------------------
   createDeepSky(stage, {seed, resolution}) → sky
   - A sky sphere sampling an equirectangular map baked once on the GPU from domain-warped fbm:
     teal-black depth, faint teal and violet nebulae, a galactic band crossed by dark dust
     lanes, a few warm cores. Two samples drift slowly against each other, so the nebula churns.
   - Parallax clouds: a few huge, faint nebula billboards hundreds of units out, so the sky has
     depth when the camera orbits (volumetric look).
   - Distant galaxies: small procedural spirals and ellipticals at infinity.
   sky.object · setVolumetric(bool) (parallax clouds and drift: the quality tiers drop them
   first) · setGain(g) · dispose(). All on the solid layer (0), behind the scene. */
const SCREEN_VS = `varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
const FBM6_GLSL = `
  float qmFbm6(vec3 p) {
    float a = 0.5; float s = 0.0;
    for (int i = 0; i < 6; i++) { s += a * qmNoise(p); p = p * 2.02 + vec3(1.7, 9.2, 3.1); a *= 0.5; }
    return s;
  }
`;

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

function galaxyAtlas() {
  return canvasTexture("galaxies", 512, (g, n) => {
    let seed = 19;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
    const half = n / 2;
    g.globalCompositeOperation = "lighter";
    const blob = (x, y, r, a) => {
      const grad = g.createRadialGradient(x, y, 0, x, y, r);
      grad.addColorStop(0, `rgba(255,255,255,${a})`);
      grad.addColorStop(1, "rgba(255,255,255,0)");
      g.fillStyle = grad;
      g.fillRect(x - r, y - r, 2 * r, 2 * r);
    };
    // cells: 0 two-armed spiral, 1 loose barred spiral, 2 elliptical, 3 flocculent spiral
    [[2, 1.25, 0], [2, 0.8, 0.22], [0, 0, 0], [4, 1.0, 0]].forEach(([arms, wind, bar], cell) => {
      const cx = (cell % 2) * half + half / 2;
      const cy = Math.floor(cell / 2) * half + half / 2;
      const R = half * 0.44;
      blob(cx, cy, R * (arms ? 0.95 : 1.0), arms ? 0.16 : 0.5);
      blob(cx, cy, R * 0.24, 0.9);
      blob(cx, cy, R * 0.08, 1);
      if (bar) { for (let i = 0; i < 40; i++) { const k = (i / 39 - 0.5) * 2; blob(cx + k * R * bar * 1.6, cy, R * 0.07, 0.25); } }
      for (let k = 0; k < arms; k++) {
        for (let i = 0; i < 700; i++) {
          const tt = Math.pow(rnd(), 0.75);
          const th = tt * wind * 2 * Math.PI + (k * 2 * Math.PI) / arms + (rnd() - 0.5) * (arms > 2 ? 0.9 : 0.35);
          const r = R * (0.12 + bar + 0.85 * tt);
          const j = (rnd() - 0.5) * R * 0.1 * (0.4 + tt);
          blob(cx + Math.cos(th) * r + j, cy + Math.sin(th) * r + j, R * (0.02 + 0.035 * rnd()), 0.1 * Math.pow(1 - tt, 0.4));
        }
      }
    });
  });
}

export function createDeepSky(stage, { seed = 8.1, resolution = 2048 } = {}) {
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
    ${NOISE_GLSL}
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
    uSeed: { value: seed }, uBand: { value: band },
    uDeep: { value: new THREE.Color("#28306a") }, uViolet: { value: new THREE.Color("#4e3f86") },
    uTeal: { value: new THREE.Color(PALETTE.ink) }, uWarm: { value: new THREE.Color("#a8794c") },
    uPaper: { value: new THREE.Color(PALETTE.paper) },
  });
  const skyMat = new THREE.ShaderMaterial({
    uniforms: { tSky: { value: sky.texture }, uTime: stage.uniforms.uTime, uDrift: { value: 1 }, uGain: { value: 1 } },
    vertexShader: `
      varying vec3 vDir;
      void main() { vDir = position; vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }`,
    fragmentShader: `
      uniform sampler2D tSky; uniform float uTime; uniform float uDrift; uniform float uGain;
      varying vec3 vDir;
      vec2 toUV(vec3 d) { d = normalize(d); return vec2(atan(d.x, d.z) * 0.15915494 + 0.5, asin(clamp(d.y, -1.0, 1.0)) * 0.31830989 + 0.5); }
      vec3 rotY(vec3 d, float a) { float c = cos(a); float s = sin(a); return vec3(c * d.x + s * d.z, d.y, -s * d.x + c * d.z); }
      void main() {
        vec3 d = normalize(vDir);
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
    ${NOISE_GLSL}
    ${FBM6_GLSL}
    void main() {
      vec2 p = vUv * 2.0 - 1.0;
      float r = length(p);
      vec3 q = vec3(p * 1.9, uSeed);
      vec3 w = vec3(qmFbm6(q + 1.0), qmFbm6(q + 4.0), 0.0);
      float n = qmFbm6(q * 1.3 + w * 1.4);
      float shape = smoothstep(1.0, 0.15, r + 0.3 * (n - 0.5));
      float density = smoothstep(0.38, 0.85, n) * shape;
      float wisps = pow(qmFbm6(q * 3.1 + w * 2.0 + 7.0), 3.0) * shape;
      gl_FragColor = vec4(density, wisps, shape, 1.0);
    }`, { uSeed: { value: seed * 3.1 } });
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
    cMisc.set([dist * (0.55 + 0.4 * hash01("cloud" + i, 5)), 2 * Math.PI * hash01("cloud" + i, 6), 0.55 + 0.45 * hash01("cloud" + i, 7), 0.55 + 0.45 * hash01("cloud" + i, 8)], i * 4);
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
        mv.xy += vec2(position.x, position.y * iMisc.w) * iMisc.x;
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

  // Distant galaxies at infinity.
  const GAL = 10;
  const gGeo = new THREE.InstancedBufferGeometry();
  gGeo.setIndex([0, 1, 2, 0, 2, 3]);
  gGeo.setAttribute("position", new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
  const gDir = new Float32Array(GAL * 3);
  const gShape = new Float32Array(GAL * 4);
  const gCell = new Float32Array(GAL * 2);
  const gCol = new Float32Array(GAL * 3);
  const gTints = [PALETTE.paper, "#cfe3ea", "#f3dcb4", PALETTE.paper, "#d8d4f5"].map((h) => new THREE.Color(h));
  for (let i = 0; i < GAL; i++) {
    const u = hash01("gal" + i, 1) * 2 - 1;
    const a = 2 * Math.PI * hash01("gal" + i, 2);
    const r = Math.sqrt(1 - u * u);
    gDir.set([Math.cos(a) * r, u * 0.8, Math.sin(a) * r], i * 3);
    const cell = Math.floor(hash01("gal" + i, 3) * 4);
    gCell.set([(cell % 2) * 0.5, Math.floor(cell / 2) * 0.5], i * 2);
    gShape.set([9 + 16 * hash01("gal" + i, 4), cell === 2 ? 0.6 + 0.3 * hash01("gal" + i, 5) : 0.22 + 0.7 * hash01("gal" + i, 5), 2 * Math.PI * hash01("gal" + i, 6), 0.35 + 0.45 * hash01("gal" + i, 7)], i * 4);
    const c = gTints[i % gTints.length];
    gCol.set([c.r, c.g, c.b], i * 3);
  }
  gGeo.setAttribute("iDir", new THREE.InstancedBufferAttribute(gDir, 3));
  gGeo.setAttribute("iShape", new THREE.InstancedBufferAttribute(gShape, 4));
  gGeo.setAttribute("iCell", new THREE.InstancedBufferAttribute(gCell, 2));
  gGeo.setAttribute("iColor", new THREE.InstancedBufferAttribute(gCol, 3));
  gGeo.instanceCount = GAL;
  const galMat = new THREE.ShaderMaterial({
    uniforms: { uMap: { value: galaxyAtlas() } },
    vertexShader: `
      attribute vec3 iDir; attribute vec4 iShape; attribute vec2 iCell; attribute vec3 iColor;
      varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() {
        vec4 mv = modelViewMatrix * vec4(normalize(iDir) * 900.0, 1.0);
        float c = cos(iShape.z); float s = sin(iShape.z);
        vec2 q = vec2(position.x, position.y * iShape.y);
        mv.xy += vec2(c * q.x - s * q.y, s * q.x + c * q.y) * iShape.x;
        gl_Position = projectionMatrix * mv;
        vUv = iCell + (position.xy * 0.5 + 0.5) * 0.5;
        vColor = iColor; vAlpha = iShape.w;
      }`,
    fragmentShader: `
      uniform sampler2D uMap; varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
      void main() { float a = texture2D(uMap, vUv).a * vAlpha; gl_FragColor = vec4(vColor * a * 0.9, a); }`,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const galaxies = new THREE.Mesh(gGeo, galMat);
  galaxies.frustumCulled = false;
  galaxies.renderOrder = -15;
  group.add(galaxies);

  // The dome and galaxies sit at the camera (in the group's frame: a view may turn the whole sky).
  const camLocal = new THREE.Vector3();
  const invTurn = new THREE.Quaternion();
  const offF = stage.onFrame(() => {
    camLocal.copy(stage.camera.position).applyQuaternion(invTurn);
    dome.position.copy(camLocal);
    galaxies.position.copy(camLocal);
  });
  let volumetric = true;
  const offQ = stage.onQuality((q) => { group.visible = true; clouds.visible = volumetric && q.backdrop; galaxies.visible = q.backdrop; });
  return {
    object: group,
    setVolumetric(on) {
      volumetric = Boolean(on);
      clouds.visible = volumetric && stage.quality.backdrop;
      skyMat.uniforms.uDrift.value = volumetric ? 1 : 0;
    },
    setGain(g) { skyMat.uniforms.uGain.value = g; },
    setCloudGain(g) { cloudMat.uniforms.uGain.value = g; },
    // Turn the whole sky (the Web looks down on its disc: it turns the nebula pools into view).
    setOrientation(q) { group.quaternion.copy(q); invTurn.copy(q).invert(); },
    dispose() {
      offF(); offQ(); sky.dispose(); cloudRT.dispose();
      dome.geometry.dispose(); skyMat.dispose(); cGeo.dispose(); cloudMat.dispose(); gGeo.dispose(); galMat.dispose();
    },
  };
}

/* Bokeh stars: the brighter far stars, which open into soft hexagonal discs when the camera
   focuses on something near (depth of field) ------------------------------------------------
   createBokehStars(stage, {count, seed}) → stars; stars.object · setDefocus(0..1) · dispose()
   Energy is roughly conserved: a defocused star is larger and dimmer. Follows the camera. */
export function createBokehStars(stage, { count = 240, seed = 41 } = {}) {
  let s = seed;
  const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  const pos = new Float32Array(count * 3);
  const col = new Float32Array(count * 3);
  const mag = new Float32Array(count * 2);
  const axis = new THREE.Vector3(1, 0, 0.3).normalize();
  // No amber: amber is reserved for the user's words, the selection and now.
  const tint = [new THREE.Color(PALETTE.paper), new THREE.Color("#cfe6ee"), new THREE.Color(SPACETIME.pale), new THREE.Color("#c9d2ff")];
  const v = new THREE.Vector3();
  for (let i = 0; i < count; i++) {
    const y = rnd() < 0.5 ? (rnd() - 0.5) * 0.7 : rnd() * 2 - 1;
    const a = rnd() * Math.PI * 2;
    const r = Math.sqrt(1 - y * y);
    v.set(Math.cos(a) * r, y, Math.sin(a) * r).applyAxisAngle(axis, 0.42).multiplyScalar(950);
    pos.set([v.x, v.y, v.z], i * 3);
    const c = tint[rnd() < 0.55 ? 0 : rnd() < 0.5 ? 1 : rnd() < 0.5 ? 3 : 2];
    col.set([c.r, c.g, c.b], i * 3);
    mag.set([Math.pow(rnd(), 2.2), rnd() * 100], i * 2);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geo.setAttribute("aColor", new THREE.BufferAttribute(col, 3));
  geo.setAttribute("aMag", new THREE.BufferAttribute(mag, 2));
  const uniforms = { uDefocus: { value: 0 }, uDpr: { value: 1 }, uTime: stage.uniforms.uTime };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      attribute vec3 aColor; attribute vec2 aMag;
      uniform float uDefocus; uniform float uDpr; uniform float uTime;
      varying vec3 vColor; varying float vEnergy; varying float vDefocus;
      void main() {
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        float m = aMag.x;
        float tw = mix(0.75 + 0.25 * sin(uTime * (0.5 + m) + aMag.y), 1.0, uDefocus);
        float sharp = (1.6 + 2.8 * m) * uDpr;
        float blur = (6.0 + 12.0 * m) * uDpr;
        float size = mix(sharp, blur, uDefocus);
        gl_PointSize = size;
        vEnergy = (0.25 + 0.75 * m) * tw * mix(1.0, clamp(pow(sharp / size, 1.1) * 2.6, 0.2, 1.0), uDefocus);
        vColor = aColor; vDefocus = uDefocus;
      }`,
    fragmentShader: `
      varying vec3 vColor; varying float vEnergy; varying float vDefocus;
      void main() {
        vec2 p = gl_PointCoord * 2.0 - 1.0;
        float r = length(p);
        float hex = max(abs(p.x) * 0.8660254 + abs(p.y) * 0.5, abs(p.y));
        float sh = mix(r, hex, 0.45);
        float point = exp(-r * r * 10.0) + exp(-r * r * 45.0);
        float rim = smoothstep(0.6, 0.96, sh);
        vec3 disc = vec3(smoothstep(1.0, 0.88, sh), smoothstep(0.97, 0.85, sh), smoothstep(0.94, 0.82, sh)) * (0.1 + 0.5 * rim);
        vec3 prof = mix(vec3(point), disc, vDefocus);
        // Defocused, a star is a faint hollow disc (lens bokeh), never a solid dot that could read as a body.
        gl_FragColor = vec4(vColor * prof * vEnergy * mix(1.5, 0.42, vDefocus), 1.0);
      }`,
    transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, material);
  points.frustumCulled = false;
  points.renderOrder = -9;
  const offF = stage.onFrame(() => {
    points.position.copy(stage.camera.position);
    uniforms.uDpr.value = stage.renderer.getPixelRatio();
  });
  return {
    object: points,
    setDefocus(value) { uniforms.uDefocus.value = value; },
    dispose() { offF(); geo.dispose(); material.dispose(); },
  };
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
    fragmentShader: `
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

/* Cinema: depth of field, god rays and mist -------------------------------------------------
   createCinema(stage, {maxCoc}) → cinema. It replaces the stage's RenderPass with a layered
   render: (1) the SOLID layer (0: planets' bodies, sky, stars) into a target with depth;
   (2) half-resolution god rays: a radial blur of the brightest pixels toward the light (the
   user's star), so planets in front of it cast shafts; (3) a composite into the composer's
   buffer: depth of field on the bodies (a gather blur by circle of confusion around a focus
   depth; sky and stars are not blurred here, bokeh stars do that), mist that fades far bodies,
   the rays; the depth is copied along; (4) the LIGHT layer (1: arcs, filaments, atmospheres,
   dust, fabric) drawn on top, sharp, depth-tested against the bodies. So memories (light) are
   never blurred by depth of field, and labels are DOM above it all.
   Put light objects on the light layer with onLightLayer(object); the camera sees both layers,
   so with the cinema off (setEnabled(false): the medium and low tiers) the stage's own
   RenderPass draws everything as before.
   cinema.setEnabled(bool) · setFocus(viewDepth, sharpHalfDepth, amount 0..1) ·
   setRays(worldPos | null, strength) · setMist(start, end, strength) · dispose() */
export const LIGHT_LAYER = 1;
export function onLightLayer(object) {
  object.traverse((o) => o.layers.set(LIGHT_LAYER));
  return object;
}

export function createCinema(stage, { maxCoc = 7 } = {}) {
  const { scene, camera, composer } = stage;
  camera.layers.enable(LIGHT_LAYER);
  const solid = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType });
  solid.depthTexture = new THREE.DepthTexture(1, 1);
  const glow = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, depthBuffer: false });
  const rayMat = new THREE.ShaderMaterial({
    uniforms: { tColor: { value: solid.texture }, uLight: { value: new THREE.Vector2(0.5, 0.5) }, uAspect: { value: 1 }, uThreshold: { value: 1.0 } },
    vertexShader: SCREEN_VS,
    fragmentShader: `
      uniform sampler2D tColor; uniform vec2 uLight; uniform float uAspect; uniform float uThreshold;
      varying vec2 vUv;
      float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
      void main() {
        vec2 delta = (vUv - uLight) / 40.0;
        vec2 uv = vUv - delta * hash(gl_FragCoord.xy);
        float decay = 1.0;
        vec3 acc = vec3(0.0);
        for (int i = 0; i < 40; i++) {
          uv -= delta;
          vec3 s = texture2D(tColor, uv).rgb;
          float l = max(max(s.r, max(s.g, s.b)) - uThreshold, 0.0);
          acc += s * l * decay;
          decay *= 0.955;
        }
        vec2 d = (vUv - uLight) * vec2(uAspect, 1.0);
        gl_FragColor = vec4(acc / 40.0 * exp(-length(d) * 1.8), 1.0);
      }`,
    depthTest: false, depthWrite: false,
  });
  const compMat = new THREE.ShaderMaterial({
    uniforms: {
      tColor: { value: solid.texture }, tDepth: { value: solid.depthTexture }, tRays: { value: glow.texture },
      uRes: { value: new THREE.Vector2(1, 1) }, uNear: { value: camera.near }, uFar: { value: camera.far },
      uFocus: { value: 50 }, uSharp: { value: 6 }, uRamp: { value: 30 }, uMaxCoc: { value: maxCoc }, uAmount: { value: 0 },
      uRays: { value: 0 }, uRayTint: { value: new THREE.Color(PALETTE.paper).lerp(new THREE.Color(PALETTE.amberSoft), 0.25) },
      uMist: { value: new THREE.Vector3(1e6, 2e6, 0) }, uMistColor: { value: new THREE.Color("#0d1b26") },
    },
    vertexShader: SCREEN_VS,
    fragmentShader: `
      uniform sampler2D tColor; uniform sampler2D tDepth; uniform sampler2D tRays;
      uniform vec2 uRes; uniform float uNear; uniform float uFar;
      uniform float uFocus; uniform float uSharp; uniform float uRamp; uniform float uMaxCoc; uniform float uAmount;
      uniform float uRays; uniform vec3 uRayTint; uniform vec3 uMist; uniform vec3 uMistColor;
      varying vec2 vUv;
      float viewZ(float d) { float z = d * 2.0 - 1.0; return 2.0 * uNear * uFar / (uFar + uNear - z * (uFar - uNear)); }
      float coc(float d) {
        if (d >= 0.99999) { return 0.0; }
        return uAmount * uMaxCoc * smoothstep(uSharp, uSharp + uRamp, abs(viewZ(d) - uFocus));
      }
      void main() {
        float d0 = texture2D(tDepth, vUv).r;
        vec3 col = texture2D(tColor, vUv).rgb;
        if (uAmount > 0.001) {
          float c0 = coc(d0);
          vec3 sum = col;
          float n = 1.0;
          for (int i = 0; i < 16; i++) {
            float fi = float(i);
            float r = sqrt((fi + 0.5) / 16.0) * uMaxCoc;
            float a = fi * 2.3999632;
            vec2 uv = vUv + vec2(cos(a), sin(a)) * r / uRes;
            float d = texture2D(tDepth, uv).r;
            float c = coc(d);
            if (c >= r || (c0 >= r && d >= d0)) { sum += texture2D(tColor, uv).rgb; n += 1.0; }
          }
          col = sum / n;
        }
        if (d0 < 0.99999) { col = mix(col, uMistColor, uMist.z * smoothstep(uMist.x, uMist.y, viewZ(d0))); }
        col += texture2D(tRays, vUv).rgb * uRays * uRayTint;
        gl_FragColor = vec4(col, 1.0);
        gl_FragDepth = d0;
      }`,
    depthTest: true, depthWrite: true, depthFunc: THREE.AlwaysDepth,
  });
  const rayQuad = new FullScreenQuad(rayMat);
  const compQuad = new FullScreenQuad(compMat);
  let raysOn = 0;

  class CinemaPass extends Pass {
    constructor() { super(); this.needsSwap = false; }
    setSize(width, height) {
      solid.setSize(width, height);
      glow.setSize(Math.max(1, width >> 1), Math.max(1, height >> 1));
      compMat.uniforms.uRes.value.set(width, height);
      compMat.uniforms.uMaxCoc.value = maxCoc * stage.renderer.getPixelRatio();
      rayMat.uniforms.uAspect.value = width / Math.max(1, height);
    }
    render(renderer, writeBuffer, readBuffer) {
      const mask = camera.layers.mask;
      const autoClear = renderer.autoClear;
      renderer.autoClear = true;
      camera.layers.set(0);
      renderer.setRenderTarget(solid);
      renderer.render(scene, camera);
      if (raysOn > 0.002) { renderer.setRenderTarget(glow); rayQuad.render(renderer); }
      compMat.uniforms.uRays.value = raysOn;
      compMat.uniforms.uNear.value = camera.near;
      compMat.uniforms.uFar.value = camera.far;
      renderer.setRenderTarget(this.renderToScreen ? null : readBuffer);
      compQuad.render(renderer);
      camera.layers.set(LIGHT_LAYER);
      renderer.autoClear = false;
      const background = scene.background;
      scene.background = null; // a Color background would clear the buffer again
      renderer.render(scene, camera);
      scene.background = background;
      camera.layers.mask = mask;
      renderer.autoClear = autoClear;
    }
  }
  const pass = new CinemaPass();
  composer.insertPass(pass, 1);
  const base = composer.passes[0];
  const ndc = new THREE.Vector3();
  function setEnabled(on) { pass.enabled = Boolean(on); base.enabled = !pass.enabled; }
  setEnabled(true);
  return {
    pass,
    get enabled() { return pass.enabled; },
    setEnabled,
    setFocus(depth, sharp, amount) {
      const u = compMat.uniforms;
      u.uFocus.value = depth; u.uSharp.value = sharp; u.uRamp.value = Math.max(8, depth * 0.6); u.uAmount.value = amount;
    },
    setRays(worldPos, strength) {
      if (!worldPos) { raysOn = 0; return; }
      ndc.copy(worldPos).project(camera);
      const behind = ndc.z > 1;
      rayMat.uniforms.uLight.value.set(ndc.x * 0.5 + 0.5, ndc.y * 0.5 + 0.5);
      raysOn = behind ? 0 : strength * (1 - THREE.MathUtils.smoothstep(Math.max(Math.abs(ndc.x), Math.abs(ndc.y)), 1.0, 1.6));
    },
    setMist(start, end, strength) { compMat.uniforms.uMist.value.set(start, end, strength); },
    dispose() {
      composer.removePass(pass); base.enabled = true; solid.dispose(); glow.dispose();
      rayQuad.dispose(); compQuad.dispose(); rayMat.dispose(); compMat.dispose();
    },
  };
}
