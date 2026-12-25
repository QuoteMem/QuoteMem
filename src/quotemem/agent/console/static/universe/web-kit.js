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
   - nebula    only a level of detail: from afar, dense arcs and filaments blur into a glow
               (ribbons conserve their light below 1.6 px; nebulaMix + createSpriteField).
   - space     deep teal-black space: parallax starfield with twinkle (common.js createStarfield).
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
  installPixelPass, ensurePixelStyles, pixelFrame, pixelArt, pixelHead, createPixelPlanet,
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

// a phone, a small screen or a device with little memory (navigator.deviceMemory, where the browser tells it)
function lightDevice() {
  const coarse = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  const small = Math.min(window.innerWidth || 0, window.innerHeight || 0) < 600;
  const memory = Number(navigator.deviceMemory) || 8;
  return coarse || small || memory <= 4;
}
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
    if (!rendered && (!opts.firstFrameReady || opts.firstFrameReady())) {
      rendered = true;
      firstFrameFns.forEach((fn) => fn());
    }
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

/* Ribbons: shared by arcs and filaments ---------------------------------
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
       look       {width, brightness, haze} from arcLook(); color: THREE.Color
       highlight  0 none · 1 hover (a light pulse runs along it) · 2 selected (amber)
   field.setHighlight(i, h) · setCount(n) · commit() (after a batch of changes)
   field.pick(x, y, tolPx = 7) → index or -1; field.pickedU is where along it (0..1)
   field.pointOn(i, u, out) · field.object · field.dispose()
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
      p.center.copy(center); p.orbit = orbit; p.look = look;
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
   field.midpointOf(i, out) · dispose()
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
   list.open({ x, y, title, items: [{ id, text, meta }] }) · close() · dispose() */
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

/* The light layer: memories, wakes, dust, the fabric and atmospheres; planets' bodies, the sky and
   the stars stay on layer 0. onLightLayer(object) puts an object and everything under it there; the
   Memory web's camera sees both. */
export const LIGHT_LAYER = 1;
export function onLightLayer(object) {
  object.traverse((o) => o.layers.set(LIGHT_LAYER));
  return object;
}
