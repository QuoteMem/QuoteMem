/* QuoteMem memory universe: the pixel skin. The same scene, data mapping and layout as the
   cosmos skin, drawn as a calm, bright pixel-art world:

   - subject   a small character drawn from code tables (no image files): the user is the hero
               (amber outfit and scarf), a person differs by a hash of the entity id (hair or hat,
               skin tone, accessory, trousers), a pet is a small critter, every other type has a
               sprite of its own, 12 art px tall or more (a house or tree, a hall with a sign
               board, a workbench or lookout tower, tents, a campfire, a chest or lamp, a
               lantern-lit pavilion, a signpost: PIXEL_ART). In the Memory web it stands on the meadow on
               a small patch of trodden earth or a ring of flowers (sized by the body's radius,
               with a thin ring in the type's hue and a hard shadow); in the Memory universe it
               stands on the same inverted-cone island, upright on the screen, on its lane
               just after its last shared memory
   - memory    a subject's own memories are coins on their orbits (gold for the user's own words,
               pale silver for the rest); in the Memory web the memories of two subjects are the
               planks of ONE wooden bridge between them, in time order from the screen-left end
               (PIXEL_BRIDGE_GLSL); three or more subjects meet by narrow brick walkways
   - picture   the scene renders into a low-resolution target (one art pixel is 2 CSS px on every
               screen); one pass maps every pixel to the fixed palette with ordered 4x4 Bayer
               dithering and draws a 1-art-pixel ink outline where depth steps; the canvas is
               scaled up with hard pixel edges. No bloom, grain, lens or smooth gradient.
   - sky       one clear day in both views (azure to a light cream horizon, a small sun, long
               flat-bottomed wisps of cloud, a blue-green far tree line); the Memory web's land
               is its fabric far below, the Memory universe's sky draws the land below its horizon
   - time      the Memory universe: the subject's timeline a long floating strip of land, each
               partner's lane a rope bridge whose planks are their shared memories
   - motion    the scene's own time steps (skin.js TWOS); reduced motion stops it

   Everything here is used only when PIXEL is on; the cosmos and comic skins never load it.
   This module imports only three.js and skin.js (the kits import it while they load). */

import * as THREE from "./three.js";
import { FullScreenQuad } from "./three.js";
import { PIXEL } from "./skin.js";

/* The palette: 24 colours (sRGB), a bright daytime set. Every subject type and every pick colour
   has an entry of its own; amber stays the user's. A few names share one colour (sky2 is the
   light sky, slate the stone grey); the list the picture maps to holds each colour once. */
export const PX = Object.freeze({
  ink: "#1f1a30",
  sky0: "#3f8fdc",
  sky1: "#9fd3ee",
  sky2: "#9fd3ee",
  slate: "#7c8398",
  stone: "#7c8398",
  stoneLight: "#cfd3dc",
  earth: "#86512c",
  moss: "#2f8a3e",
  grass: "#56b947",
  grassLight: "#9cd45a",
  paper: "#fff7e2",
  gold: "#ffd35a",
  amber: "#e0a73a",
  pick0: "#4cc6ff",
  pick1: "#45e0a2",
  pick2: "#f06ad6",
  pick3: "#c8ee5c",
  rose: "#e8799a",
  mint: "#93dfb2",
  periwinkle: "#8796f2",
  coral: "#f0905e",
  aqua: "#5ccfcf",
  lilac: "#b697ec",
  sand: "#e2a865",
  red: "#d9566b",
});
const PX_LIST = [...new Set(Object.values(PX))];

/* The type colours of this skin (the mapping is the cosmos one; only the colours differ). */
export const PIXEL_TYPE = Object.freeze({
  user: PX.gold, person: PX.rose, pet: PX.mint, place: PX.periwinkle, organization: PX.coral,
  project: PX.aqua, group: PX.lilac, activity: PX.sand, object: PX.stoneLight, event: PX.red,
  other: PX.stone,
});

/* One art pixel in CSS px: 2 on every screen (fine pixels: detail, never big blocks). */
export function pixelArt() { return 2; }

/* Uniforms shared by the pixel materials: the drawing buffer (art pixels). Each view has its own
   stage and size, so a stage writes its own values here before its frame (pass.bind()): a hidden
   view's stage is resized to its empty container, and its 1 x 1 must never reach the shown one. */
export const PIXEL_U = {
  uPxBuf: { value: new THREE.Vector2(1, 1) },
  uMiniBelow: { value: 4 }, // a character is drawn as the mini picture up to this body radius (art px): 1 on a phone, so phones keep the full 12 x 16 picture
};

function srgbToLinear(v) { return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
function hexRgb(hex) { const n = parseInt(hex.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
function linColor(hex) { const [r, g, b] = hexRgb(hex); return new THREE.Color(srgbToLinear(r / 255), srgbToLinear(g / 255), srgbToLinear(b / 255)); }
function glslLin(hex) { const c = linColor(hex); return `vec3(${c.r.toFixed(5)}, ${c.g.toFixed(5)}, ${c.b.toFixed(5)})`; }

/* FNV-1a over the id's UTF-16 units: the same id always draws the same character. */
function idHash(text) {
  let h = 2166136261;
  const s = String(text || "");
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}

/* GLSL helpers ------------------------------------------------------------------------------ */
const PX_GLSL = `
  float pxBayer2(vec2 a) { a = floor(a); return fract(dot(a, vec2(0.5, a.y * 0.75))); }
  float pxBayer(vec2 a) { return pxBayer2(0.5 * a) * 0.25 + pxBayer2(a); }
  float pxHash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  vec3 pxLin(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
`;

/* The picture: palette, dither, outline ---------------------------------------------------- */
const POST_FRAG = `
  uniform sampler2D tColor; uniform sampler2D tDepth; uniform vec2 uRes;
  uniform vec3 uPal[${PX_LIST.length}];
  uniform float uNear; uniform float uFar; uniform float uOrtho; uniform float uSpread;
  varying vec2 vUv;
  ${PX_GLSL}
  float lin(float d) {
    if (uOrtho > 0.5) { return uNear + d * (uFar - uNear); }
    return uNear * uFar / max(uFar - d * (uFar - uNear), 1e-6);
  }
  float zAt(vec2 uv) { float d = texture2D(tDepth, uv).x; return d < 0.999999 ? lin(d) : 1e9; }
  vec3 toSrgb(vec3 c) { c = clamp(c, 0.0, 1.0); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
  void main() {
    vec2 px = 1.0 / uRes;
    float z = zAt(vUv);
    float zn = min(min(zAt(vUv + vec2(px.x, 0.0)), zAt(vUv - vec2(px.x, 0.0))), min(zAt(vUv + vec2(0.0, px.y)), zAt(vUv - vec2(0.0, px.y))));
    // an ink pixel wherever something solid stands in front of this one (its silhouette)
    float edge = step(zn * 1.12 + 0.02, z) * step(zn, 1e8);
    vec3 c = toSrgb(texture2D(tColor, vUv).rgb);
    vec3 q = c + (pxBayer(gl_FragCoord.xy) - 0.47) * uSpread;
    vec3 best = uPal[0]; float bd = 1e9;
    for (int i = 0; i < ${PX_LIST.length}; i++) {
      vec3 d = q - uPal[i];
      float e = dot(d * d, vec3(0.30, 0.55, 0.15));
      if (e < bd) { bd = e; best = uPal[i]; }
    }
    gl_FragColor = vec4(mix(best, uPal[0], edge), 1.0);
  }
`;

/* Light in this skin: every additive glow material of the kits (light streams, wakes, dust,
   traces, ribs, strands, the fabric) is drawn as hard pixels instead: its colour where its
   coverage beats the ordered dither threshold, nothing elsewhere. Done once per material, the
   first time the stage meets it. */
const LIGHT_MAIN = `
  float pxLightBayer2(vec2 a) { a = floor(a); return fract(dot(a, vec2(0.5, a.y * 0.75))); }
  float pxLightBayer(vec2 a) { return pxLightBayer2(0.5 * a) * 0.25 + pxLightBayer2(a); }
  void main() {
    qmPxLight();
    float a = clamp(gl_FragColor.a, 0.0, 1.0);
    vec3 c = gl_FragColor.rgb / max(a, 0.02);
    float peak = max(max(c.r, c.g), c.b);
    if (peak < 0.04 || a * PX_GAIN <= pxLightBayer(gl_FragCoord.xy) + 0.03) { discard; }
    gl_FragColor = vec4(min(c, vec3(1.0)), 1.0);
  }
`;
/* A material flagged pxCover (the Memory web's wakes and dust, which write their light into the
   colour with alpha 1): its brightness is the coverage, so only its brightest parts become sparse
   pixels, in its colour at full strength (pale pollen over the meadow, never dark specks). */
const LIGHT_COVER = `
  float pxLightBayer2(vec2 a) { a = floor(a); return fract(dot(a, vec2(0.5, a.y * 0.75))); }
  float pxLightBayer(vec2 a) { return pxLightBayer2(0.5 * a) * 0.25 + pxLightBayer2(a); }
  void main() {
    qmPxLight();
    vec3 c = gl_FragColor.rgb;
    float peak = max(max(c.r, c.g), c.b);
    if (peak <= pxLightBayer(gl_FragCoord.xy) * 0.6 + 0.3) { discard; }
    gl_FragColor = vec4(c / max(peak, 1e-3), 1.0);
  }
`;
function pixelLight(m, points) {
  m.userData.pxLight = true;
  if (!m.isShaderMaterial || m.blending !== THREE.AdditiveBlending) { return; }
  const src = m.fragmentShader;
  const at = src.lastIndexOf("void main()");
  if (at < 0) { return; }
  const main = m.userData.pxCover ? LIGHT_COVER : LIGHT_MAIN.replace("PX_GAIN", points ? "0.5" : "2.2");
  m.fragmentShader = src.slice(0, at) + "void qmPxLight()" + src.slice(at + "void main()".length) + main;
  m.blending = THREE.NormalBlending;
  m.needsUpdate = true;
}
/* The scene is walked for new light materials only after something was added to a scene graph
   (and once a second as a safety net), never every frame. */
let lightVersion = 1; // bumped by every add to any scene graph; each stage walks its scene when it changed
const addObject = THREE.Object3D.prototype.add;
THREE.Object3D.prototype.add = function add(...objects) { lightVersion += 1; return addObject.apply(this, objects); };
function visitLight(o) {
  const m = o.material;
  if (!m) { return; }
  if (Array.isArray(m)) { m.forEach((x) => { if (!x.userData.pxLight) { pixelLight(x, o.isPoints); } }); } else if (!m.userData.pxLight) { pixelLight(m, o.isPoints); }
}

/* Install the pixel pipeline on a stage being built: no bloom, lens or tone mapping; the scene
   renders into a low-resolution target with a depth texture, one pass draws it to the canvas. */
export function installPixelPass(renderer, scene, overlay = null, { fullFigures = false } = {}) { // overlay: a second scene drawn over the first, depth-tested against it (the Memory universe's strands); fullFigures: the Memory universe (the full 12 x 16 picture on desktops, the mini on phones)
  renderer.toneMapping = THREE.NoToneMapping;
  const bg = linColor(PX.sky0);
  renderer.setClearColor(bg, 1);
  scene.background = bg;
  const target = new THREE.WebGLRenderTarget(1, 1, {
    type: THREE.HalfFloatType, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter,
    generateMipmaps: false, depthBuffer: true,
  });
  target.depthTexture = new THREE.DepthTexture(1, 1);
  target.depthTexture.minFilter = THREE.NearestFilter;
  target.depthTexture.magFilter = THREE.NearestFilter;
  const pal = PX_LIST.map((hex) => { const [r, g, b] = hexRgb(hex); return new THREE.Vector3(r / 255, g / 255, b / 255); });
  const material = new THREE.ShaderMaterial({
    uniforms: {
      tColor: { value: target.texture }, tDepth: { value: target.depthTexture },
      uRes: { value: new THREE.Vector2(1, 1) }, uPal: { value: pal },
      uNear: { value: 0.05 }, uFar: { value: 4000 }, uOrtho: { value: 0 }, uSpread: { value: 0.075 },
    },
    vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: POST_FRAG,
    depthTest: false, depthWrite: false,
  });
  const quad = new FullScreenQuad(material);
  let lightSeen = 0;
  let lightFrames = 0;
  const size = new THREE.Vector2();
  const u = material.uniforms;
  let miniBelow = 4;
  function bind() {
    PIXEL_U.uPxBuf.value.set(target.width, target.height);
    PIXEL_U.uMiniBelow.value = miniBelow;
  }
  return {
    setSize() {
      renderer.getDrawingBufferSize(size);
      const w = Math.max(1, Math.round(size.x));
      const h = Math.max(1, Math.round(size.y));
      if (target.width !== w || target.height !== h) { target.setSize(w, h); }
      u.uRes.value.set(w, h);
      const phone = w / renderer.getPixelRatio() <= 760;
      // phones keep the full picture down to the smallest body; the Memory universe shows the full
      // picture on every lane, but on a phone, whose lanes are a third closer, every partner is the
      // mini picture (its subject stays full, setFront), so the lanes near now never crowd
      miniBelow = fullFigures ? (phone ? 1e6 : 0) : phone ? 1 : 4;
    },
    bind, // this stage's size into the shared uniforms: at the start of its frame, before anything reads them
    render(camera) {
      bind();
      u.uNear.value = camera.near;
      u.uFar.value = camera.far;
      u.uOrtho.value = camera.isOrthographicCamera ? 1 : 0;
      const previous = renderer.getRenderTarget();
      lightFrames += 1;
      if (lightSeen !== lightVersion || lightFrames % 60 === 0) {
        lightSeen = lightVersion;
        scene.traverse(visitLight);
        if (overlay) { overlay.traverse(visitLight); }
      }
      renderer.setRenderTarget(target);
      renderer.clear();
      renderer.render(scene, camera);
      if (overlay) {
        const auto = renderer.autoClear;
        renderer.autoClear = false;
        renderer.render(overlay, camera);
        renderer.autoClear = auto;
      }
      renderer.setRenderTarget(previous);
      quad.render(renderer);
    },
    dispose() { target.dispose(); material.dispose(); quad.dispose(); },
  };
}

/* Sprites ------------------------------------------------------------------------------------
   Every character and thing is a 12 x 16 art-pixel picture drawn from the tables below into one
   atlas canvas at start-up (on demand, cached by its look). A 1-pixel outline is added round
   every drawn pixel (alpha 128 in the atlas, so a selection can colour it). A mini version (6 x 8,
   sampled from the full one) stands in for bodies smaller than about 2 art pixels. */
const SW = 12;
const SH = 16;
const MW = 6;
const MH = 8;
const ATLAS = 1024;
const COLS = Math.floor(ATLAS / SW);
const ROWS = Math.floor((ATLAS * 0.75) / SH);
const MINI_Y = ROWS * SH;
let atlas = null;

function atlasState() {
  if (atlas) { return atlas; }
  const canvas = document.createElement("canvas");
  canvas.width = ATLAS;
  canvas.height = ATLAS;
  const ctx = canvas.getContext("2d", { willReadFrequently: true }); // a CPU canvas: drawn by putImageData, read once per upload; never a GPU round trip per sprite
  const texture = new THREE.CanvasTexture(canvas);
  texture.minFilter = THREE.NearestFilter;
  texture.magFilter = THREE.NearestFilter;
  texture.generateMipmaps = false;
  atlas = { canvas, ctx, texture, slots: new Map(), next: 0 };
  return atlas;
}

function grid() { return new Array(SW * SH).fill(null); }

function painter(g) {
  const put = (x, y, c) => { if (x >= 0 && x < SW && y >= 0 && y < SH && c) { g[y * SW + x] = c; } };
  const rect = (x0, y0, x1, y1, c) => { for (let y = y0; y <= y1; y++) { for (let x = x0; x <= x1; x++) { put(x, y, c); } } };
  const row = (y, xs, c) => xs.forEach((x) => put(x, y, c));
  return { put, rect, row };
}

const HAIRS = [PX.earth, PX.slate, PX.sand, PX.coral, PX.stoneLight, PX.gold, PX.ink];
const SKINS = [PX.sand, PX.gold, PX.earth, PX.coral];
const PANTS = [PX.slate, PX.earth, PX.stone, PX.sky2];
/* Hats are never red, rose or coral: a red brimmed cap over a warm shirt is a silhouette this
   look must not draw (original characters only). */
const HATS = [PX.sky2, PX.paper, PX.aqua, PX.lilac, PX.sand];

/* A person's traits from its hash: hair colour, skin, trousers, hair or hat shape (0-7; 4 is a
   cap with a forward brim, 5 a knitted cap, 7 a wide-brimmed hat), accessory (-1 none) and hat
   colour. shape: another one than the hash's own (figures.js), also, in a dress, 8 (long hair on both
   sides), 9 (a bun) or 10 (the wide hat over long hair), which no hash gives. */
export function personTraits(h, hero, shape = (h >>> 7) % 8) {
  const acc = hero ? -1 : (h >>> 10) % 6;
  return {
    hair: hero ? HAIRS[h % 3] : HAIRS[h % HAIRS.length],
    skin: SKINS[(h >>> 3) % SKINS.length],
    pants: PANTS[(h >>> 5) % PANTS.length],
    shape,
    acc: acc === 4 && (shape === 4 || shape === 5 || shape === 7 || shape === 10) ? -1 : acc, // the red headband goes with hair, never under a hat
    hat: HATS[(h >>> 13) % HATS.length],
  };
}

/* A person (the hero too): a small three-quarter figure facing right. */
function drawHuman(g, h, outfit, hero, figure) {
  const { put, rect, row } = painter(g);
  const { hair, skin, pants, shape, acc, hat } = personTraits(h, hero, figure);
  const shade = outfit === PX.amber ? PX.earth : PX.slate;
  // head and face
  rect(3, 3, 8, 7, skin);
  put(5, 5, PX.ink); put(7, 5, PX.ink);
  put(8, 6, skin);
  // body, arms, hands
  rect(3, 8, 8, 11, outfit);
  rect(7, 8, 8, 11, outfit);
  row(11, [3, 4, 5, 6, 7, 8], outfit);
  put(8, 9, shade); put(8, 10, shade);
  rect(2, 8, 2, 10, outfit); put(2, 9, shade);
  rect(9, 8, 9, 10, outfit);
  put(2, 11, skin); put(9, 11, skin);
  // legs and boots
  rect(3, 12, 4, 13, pants); rect(7, 12, 8, 13, pants);
  rect(3, 14, 4, 14, PX.earth); rect(7, 14, 9, 14, PX.earth);
  put(2, 14, PX.earth);
  if (shape >= 8) { rect(3, 12, 8, 12, outfit); rect(2, 13, 9, 13, outfit); put(9, 13, shade); } // a dress
  // hair or hat
  switch (shape) {
    case 0: rect(3, 2, 8, 3, hair); put(3, 4, hair); break;
    case 1: rect(3, 2, 8, 3, hair); rect(2, 3, 3, 8, hair); put(4, 4, hair); break;
    case 2: rect(3, 2, 8, 3, hair); rect(3, 1, 4, 1, hair); put(3, 4, hair); break;
    case 3: rect(3, 2, 8, 3, hair); row(1, [3, 5, 7], hair); put(3, 4, hair); break;
    case 4: rect(3, 1, 8, 2, hat); rect(5, 3, 10, 3, hat); put(3, 3, hair); put(3, 4, hair); break;
    case 5: rect(3, 1, 8, 3, hat); row(3, [3, 4, 5, 6, 7, 8], PX.paper); put(3, 4, hair); break;
    case 6: rect(2, 2, 9, 3, hair); rect(2, 4, 2, 6, hair); put(3, 4, hair); break;
    case 8: rect(3, 2, 8, 3, hair); rect(2, 3, 2, 8, hair); rect(3, 3, 3, 8, hair); rect(9, 3, 9, 8, hair); break;
    case 9: rect(3, 2, 8, 3, hair); rect(4, 0, 6, 1, hair); rect(3, 4, 3, 5, hair); put(8, 4, hair); break;
    case 10: rect(3, 1, 8, 2, hat); rect(1, 3, 10, 3, hat); rect(2, 4, 3, 8, hair); rect(9, 4, 9, 8, hair); break;
    default: rect(3, 1, 8, 2, hat); rect(1, 3, 10, 3, hat); put(3, 4, hair); break;
  }
  // accessories
  if (acc === 1) { row(5, [4, 6, 8], PX.slate); put(5, 5, PX.ink); put(7, 5, PX.ink); }
  if (acc === 2) { put(9, 9, PX.earth); rect(10, 10, 10, 12, PX.earth); put(4, 8, PX.earth); }
  if (acc === 3) { row(8, [3, 4, 5, 6, 7, 8], PX.red); rect(2, 9, 2, 10, PX.red); }
  if (acc === 4) { row(3, [3, 4, 5, 6, 7, 8], PX.red); }
  if (acc === 5) { rect(10, 9, 10, 11, PX.periwinkle); put(10, 9, PX.paper); }
  if (hero) { // a scarf with a tail and a short cape behind
    row(8, [3, 4, 5, 6, 7, 8], PX.red);
    rect(1, 8, 2, 12, PX.red); put(1, 13, PX.red);
    put(9, 8, PX.gold);
    put(10, 9, PX.earth); rect(10, 10, 10, 11, PX.gold); put(10, 12, PX.earth); // a small lantern
  }
}

/* The other figures are drawn from small pictures, one row of 12 characters per art pixel row (16
   rows): "." is empty, "H" the type's hue, "P" a pet's patch colour, the rest the palette (k ink,
   e earth, s sand, p paper, g gold, r red, c coral, t stone, l light stone, b light sky, G grass,
   L light grass, m moss). Every one stands 12 art px tall or more, so it reads at 1x on a phone. */
const ART_INK = { k: PX.ink, e: PX.earth, s: PX.sand, p: PX.paper, g: PX.gold, r: PX.red, c: PX.coral, t: PX.stone, l: PX.stoneLight, b: PX.sky1, G: PX.grass, L: PX.grassLight, m: PX.moss };
function drawArt(g, rows, hue, patch = PX.paper) {
  rows.forEach((row, y) => {
    for (let x = 0; x < SW && x < row.length; x++) {
      const ch = row[x];
      if (ch === ".") { continue; }
      g[y * SW + x] = ch === "H" ? hue : ch === "P" ? patch : ART_INK[ch] || null;
    }
  });
}
export const PIXEL_ART = Object.freeze({
  cat: [
    "............", "............", "...H....H...", "...HH..HH...", "...HHHHHH...", "...HkHHkH...",
    "...HHppHH...", "....HHHH....", "...HHHHHH.H.", "..HHHPPHH.H.", "..HHHPPHHHH.", "..HHHHHHHH..",
    "..HHHHHHH...", "..pp...pp...", "............", "............",
  ],
  dog: [
    "............", "............", "....HHHH....", "...PHHHHP...", "..PPHHHHPP..", "..PPkHHkPP..",
    "..P.HHHH.P..", "....HkkH....", "....rrrr....", "...HHHHHH...", "..HHHPPHHH..", "..HHHPPHHHH.",
    "..HHHHHHHH..", "..pp....pp..", "............", "............",
  ],
  rabbit: [
    "............", "...HH.HH....", "...HP.HP....", "...HP.HP....", "...HHHHH....", "..HHkHkHH...",
    "..HHHpHHH...", "...HHHHH....", "..HHHHHHH...", ".HHHPPHHHH..", ".HHHPPHHHHp.", ".HHHHHHHHH..",
    "..HHHHHHH...", "..pp...pp...", "............", "............",
  ],
  bird: [
    "............", "............", "....HHH.....", "...HHHHH....", "...HHHkHgg..", "...HHHHH....",
    "..HHPPHHH...", ".HHHPPPHH...", ".HHHPPPHH...", "..HHHHHH....", "....g.g.....", ".eeeeeeeeee.",
    "......e.....", "......e.....", ".....eee....", "............",
  ],
  house: [
    "............", "............", ".....HH.ee..", "....HHHHee..", "...HHHHHHe..", "..HHHHHHHH..",
    ".HHHHHHHHHH.", "..pppppppp..", "..pbbppeep..", "..pbbppeep..", "..pppppeep..", "..pppppegp..",
    "..pppppeep..", "..tttttttt..", "............", "............",
  ],
  tree: [
    "............", "....mmmm....", "...mGGGGm...", "..mGLLGGGm..", ".mGLLGHGGGm.", ".mGGGGGGHGm.",
    ".mGHGGGGGGm.", "..mGGGHGGm..", "...mmGGmm...", ".....ee.....", ".....ee.....", ".....ee.....",
    ".....ee.....", "....eeee....", "............", "............",
  ],
  hall: [
    "............", ".....tt.....", "...tttttt...", ".tttttttttt.", ".HHHHHHHHHH.", ".HbbHHHHbbH.",
    ".HbbHHHHbbH.", ".HHHHHHHHHH.", ".HHeggggeHH.", ".HHeggggeHH.", ".HbbHeeHbbH.", ".HbbHeeHbbH.",
    ".HHHHeeHHHH.", ".tttttttttt.", "............", "............",
  ],
  bench: [
    "............", "............", ".........s..", ".ttt.....s..", "..e......s..", "..e..t.t.s..",
    "..e.HHHH.s..", "..e.HgHH.s..", "..e.HHHH.s..", ".ssssssssss.", ".eeeeeeeeee.", "..e......e..",
    "..e......e..", "..e......e..", ".ee......ee.", "............",
  ],
  tower: [
    "............", ".....HH.....", "....HHHH....", "...HHHHHH...", "..HHHHHHHH..", "...e....e...",
    "..ssssssss..", "..eeeeeeee..", "...e....e...", "...ee..ee...", "...e.ee.e...", "...ee..ee...",
    "...e.ee.e...", "...e....e...", "..ee....ee..", "............",
  ],
  tents: [
    "............", "....e.......", "....e.......", "....H.......", "...HHH......", "..HHHHH.e...",
    ".HHHkHHHs...", "HHHkkkHsss..", "HHHkkksssss.", "HHHkksssksss", "HHHkksskkkss", "HHHkksskkkss",
    ".GGLGGGLGGG.", "............", "............", "............",
  ],
  fire: [
    "............", "............", "......p.....", ".....g......", ".....c......", ".....cc.....",
    "....ccgc....", "....cggc....", "...cggpgc...", "...cgppgc...", "...rgppgr...", "..rrcggcrr..",
    "..eeeeeeee..", ".tHeeeeeeHt.", "..tHtHHtHt..", "............",
  ],
  chest: [
    "............", "..eeeeeeee..", "..eHHHHHHe..", "..eHHHHHHe..", "..eeeeeeee..", "..ggpgggpg..",
    ".egggggggge.", ".eeeeeeeeee.", ".eHHHggHHHe.", ".eHHHgkHHHe.", ".eHHHHHHHHe.", ".eHHHHHHHHe.",
    ".eHHHHHHHHe.", ".eeeeeeeeee.", "............", "............",
  ],
  lamp: [
    "............", ".....HH.....", "....HHHH....", "...HHHHHH...", "...tggggt...", "...tgppgt...",
    "...tgppgt...", "...tggggt...", "....tttt....", ".....tt.....", ".....tt.....", ".....tt.....",
    ".....tt.....", "....tttt....", "...HHHHHH...", "............",
  ],
  pavilion: [
    "............", ".....gg.....", "....HHHH....", ".H.HHHHHH.H.", ".HHHHHHHHHH.", "..eeeeeeee..",
    "..e.e..e.e..", "..e.g..g.e..", "..e.g..g.e..", "..e.r..r.e..", "..e......e..", "..e......e..",
    "..e......e..", ".tttttttttt.", ".llllllllll.", "............",
  ],
  sign: [
    "............", "............", ".HHHHHHHH...", ".HttHttHHH..", ".HHHHHHHH...", ".....ee.....",
    "..HHHHHHHH..", ".HHttHttHH..", "..HHHHHHHH..", ".....ee.....", ".....ee.....", ".....ee.....",
    ".....ee.....", "....eeee....", "............", "............",
  ],
});

/* A pet: cat-like, dog-like, rabbit or bird, chosen by id (sitting up, so it stands as tall as
   the other figures). */
const PET_KINDS = Object.freeze(["cat", "dog", "rabbit", "bird"]);
function drawPet(g, h, coat) {
  const kind = PET_KINDS[h % 4];
  const patch = [PX.paper, PX.earth, PX.stoneLight][(h >>> 2) % 3];
  drawArt(g, PIXEL_ART[kind], coat, patch === coat ? PX.paper : patch);
}
/* The species this look draws for a pet (lookFor: the id's hash mod 12, then drawPet's mod 4). */
export function petSpecies(id) { return PET_KINDS[(idHash(id) % 12) % 4]; }

/* The other subject types, one or two pictures each (in the type's hue). */
export const THING_ART = Object.freeze({
  place: ["house", "tree"], organization: ["hall", "hall"], project: ["bench", "tower"], group: ["tents", "tents"],
  activity: ["fire", "fire"], object: ["chest", "lamp"], event: ["pavilion", "pavilion"], other: ["sign", "sign"],
});
function drawThing(g, type, h, hue) {
  const pair = THING_ART[type] || THING_ART.other;
  drawArt(g, PIXEL_ART[pair[h % 2]], hue);
}

/* Outline: every empty pixel next to a drawn one (four neighbours) becomes an outline pixel. */
function outline(g, w, h) {
  const out = g.slice();
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (g[y * w + x]) { continue; }
      const near = (x > 0 && g[y * w + x - 1]) || (x < w - 1 && g[y * w + x + 1]) || (y > 0 && g[(y - 1) * w + x]) || (y < h - 1 && g[(y + 1) * w + x]);
      if (near) { out[y * w + x] = "#"; }
    }
  }
  return out;
}

function blit(ctx, g, w, h, sx, sy) {
  const img = ctx.createImageData(w, h);
  for (let i = 0; i < w * h; i++) {
    const c = g[i];
    if (!c) { continue; }
    if (c === "#") { img.data.set([11, 10, 24, 128], i * 4); continue; }
    const [r, gg, b] = hexRgb(c);
    img.data.set([r, gg, b, 255], i * 4);
  }
  ctx.putImageData(img, sx, sy);
}

/* The atlas cells (uv rects: u0, v0, u1, v1, v0 the bottom) of one look, drawn on first use. */
function spriteCells(key, draw) {
  const st = atlasState();
  let slot = st.slots.get(key);
  if (!slot) {
    const i = st.next % (COLS * ROWS);
    st.next += 1;
    const g = grid();
    draw(g);
    // the mini picture: every second pixel, then its own outline
    const m = new Array(MW * MH).fill(null);
    for (let y = 0; y < MH; y++) { for (let x = 0; x < MW; x++) { m[y * MW + x] = g[(y * 2 + 1) * SW + x * 2 + 1] || g[(y * 2) * SW + x * 2 + 1] || null; } }
    const fx = (i % COLS) * SW;
    const fy = Math.floor(i / COLS) * SH;
    const mi = i % (Math.floor(ATLAS / (MW + 2)) * Math.floor((ATLAS - MINI_Y) / (MH + 2)));
    const mcols = Math.floor(ATLAS / (MW + 2));
    const mx = (mi % mcols) * (MW + 2) + 1;
    const my = MINI_Y + Math.floor(mi / mcols) * (MH + 2) + 1;
    // pad the mini by one pixel so its outline fits
    const mp = new Array((MW + 2) * (MH + 2)).fill(null);
    for (let y = 0; y < MH; y++) { for (let x = 0; x < MW; x++) { mp[(y + 1) * (MW + 2) + x + 1] = m[y * MW + x]; } }
    blit(st.ctx, outline(g, SW, SH), SW, SH, fx, fy);
    blit(st.ctx, outline(mp, MW + 2, MH + 2), MW + 2, MH + 2, mx - 1, my - 1);
    st.texture.needsUpdate = true;
    const v = (y) => 1 - y / ATLAS;
    slot = {
      full: new THREE.Vector4(fx / ATLAS, v(fy + SH), (fx + SW) / ATLAS, v(fy)),
      mini: new THREE.Vector4((mx - 1) / ATLAS, v(my - 1 + MH + 2), (mx - 1 + MW + 2) / ATLAS, v(my - 1)),
    };
    st.slots.set(key, slot);
  }
  return slot;
}

/* figure(free): which hair or hat a person has, given the hash's own (figures.js). */
function lookFor(type, id, hue, hero, figure = (free) => free) {
  const h = idHash(id);
  if (hero) {
    const hh = (h % 8) * 1031;
    const shape = figure(personTraits(hh, true).shape);
    return { key: "hero:" + hh + ":" + shape, draw: (g) => drawHuman(g, hh, PX.amber, true, shape) };
  }
  if (type === "person") {
    const hh = h & 0xffff;
    const shape = figure(personTraits(hh, false).shape);
    return { key: "person:" + hh + ":" + shape + hue, draw: (g) => drawHuman(g, hh, hue, false, shape) };
  }
  if (type === "pet") { const hh = h % 12; return { key: "pet:" + hh + hue, draw: (g) => drawPet(g, hh, hue) }; }
  const known = ["place", "organization", "project", "group", "activity", "object", "event"].includes(type) ? type : "other";
  const hh = h % 2;
  return { key: known + ":" + hh + hue, draw: (g) => drawThing(g, known, hh, hue) };
}

/* A sheet of every figure (the QA tools' check that each type reads at 1x and 2x): a canvas with
   one row per type, `count` ids each, outlined as in the atlas, each art pixel `scale` px. Never
   used by the page itself. */
export function pixelFigureSheet(scale = 1, count = 6) {
  const types = ["user", "person", "pet", "place", "organization", "project", "group", "activity", "object", "event", "other"];
  const cell = (SW + 2) * scale;
  const canvas = document.createElement("canvas");
  canvas.width = cell * count;
  canvas.height = (SH + 2) * scale * types.length;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = PX.sky1;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  types.forEach((type, row) => {
    for (let k = 0; k < count; k++) {
      const look = lookFor(type, type + "-" + k, type === "user" ? PX.amber : PIXEL_TYPE[type], type === "user");
      const g = grid();
      look.draw(g);
      const o = outline(g, SW, SH);
      for (let i = 0; i < SW * SH; i++) {
        if (!o[i]) { continue; }
        ctx.fillStyle = o[i] === "#" ? PX.ink : o[i];
        ctx.fillRect(k * cell + (1 + (i % SW)) * scale, row * (SH + 2) * scale + (1 + Math.floor(i / SW)) * scale, scale, scale);
      }
    }
  });
  return canvas;
}

/* Islands: the vertex stage shared by the islands below (a colour and a rim weight per vertex). */
const ISLAND_VERT = `
  attribute vec3 aColor; attribute float aRim;
  uniform float uNear;
  varying vec3 vColor; varying float vRim;
  void main() {
    vColor = aColor; vRim = aRim;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
    if (uNear != 0.0) { vec4 n = projectionMatrix * (mv + vec4(0.0, 0.0, uNear, 0.0)); gl_Position.z = n.z / n.w * gl_Position.w; } // (setNear)
  }
`;
/* Floating islands of the Memory web ------------------------------------------------------
   A grass cap with a slightly overhanging, ragged rim over an inverted cone of layered soil and
   rock (strata bands tilted per island, darker toward the tip, which leans a little), a few roots
   and vines hanging from the upper layers and one or two small stones floating under the tip.
   Voxels, unit body radius (the cap reaches CONE_CAP; the characters stand on its top at 0.3);
   eight shapes chosen by id, built once. fine: the user's island, the largest on screen, in
   smaller voxels (9 cells from the centre to the rim instead of 6), so its cap stays detailed. */
export const CONE_CAP = 2.0;
const CONES = [];
function coneGeometry(variant, fine = false) {
  const slot = variant + (fine ? 8 : 0);
  if (CONES[slot]) { return CONES[slot]; }
  const N = fine ? 9 : 6;
  const s = (2 * CONE_CAP) / (2 * N + 1);
  const top = 0.3;
  let seed = 19 + variant * 977;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const L = Math.round(((7 + (variant % 3)) * N) / 6);
  const lean = [(rnd() - 0.5) * 0.4 * N, (rnd() - 0.5) * 0.4 * N];
  const tilt = [(rnd() - 0.5) * 0.35, (rnd() - 0.5) * 0.35];
  const rag = Array.from({ length: 16 }, () => rnd() * 0.7);
  const cells = new Map(); // "x,y,z" -> colour (linear)
  const key = (x, y, z) => x + "," + y + "," + z;
  const grassTop = [linColor(PX.grass), linColor(PX.grassLight), linColor(PX.grass), linColor(PX.moss)];
  const strata = [linColor(PX.earth), linColor(PX.sand), linColor(PX.earth), linColor(PX.stone), linColor(PX.earth), linColor(PX.stone)];
  const ink = linColor(PX.ink);
  for (let y = 0; y <= L; y++) {
    const f = y / (L + 0.6);
    const R = y === 0 ? N + 0.45 : (N - 0.4) * Math.pow(1 - f, 1.15) + 0.35;
    const cx = lean[0] * f * f;
    const cz = lean[1] * f * f;
    for (let x = -N - 1; x <= N + 1; x++) {
      for (let z = -N - 1; z <= N + 1; z++) {
        const a = Math.atan2(z, x);
        const edge = y === 0 ? rag[Math.floor(((a + Math.PI) / (2 * Math.PI)) * 16) % 16] : rnd() * 0.7;
        if (Math.hypot(x - cx, z - cz) + edge > R + 0.35) { continue; }
        let c;
        if (y === 0) {
          const g = rnd();
          c = grassTop[g < 0.86 ? 0 : g < 0.94 ? 1 : 3]; // mostly one green, a few light and dark tufts
        } else {
          const band = Math.floor(y + x * tilt[0] + z * tilt[1] + 0.5);
          c = strata[((band % strata.length) + strata.length) % strata.length].clone();
          c.lerp(ink, Math.min(0.75, f * 0.85)); // darker toward the tip
        }
        cells.set(key(x, y, z), c);
      }
    }
  }
  // roots and vines hanging from the upper layers' underside
  const moss = linColor(PX.moss);
  const earth = linColor(PX.earth);
  for (let k = 0; k < 4 + (variant % 3); k++) {
    const a = rnd() * Math.PI * 2;
    const y0 = 1 + Math.floor(rnd() * 2);
    const R = (N - 0.4) * Math.pow(1 - y0 / (L + 0.6), 1.15) - 0.4;
    const x = Math.round(Math.cos(a) * R);
    const z = Math.round(Math.sin(a) * R);
    if (!cells.has(key(x, y0, z))) { continue; }
    const len = 2 + Math.floor(rnd() * 3);
    const c = rnd() < 0.5 ? moss : earth;
    for (let d = 1; d <= len; d++) { if (!cells.has(key(x, y0 + d, z))) { cells.set(key(x, y0 + d, z), c); } }
  }
  // one or two small stones floating under the tip
  const stone = linColor(PX.stone);
  for (let k = 0; k < 1 + (variant % 2); k++) {
    const x = Math.round(lean[0] + (rnd() - 0.5) * 6);
    const z = Math.round(lean[1] + (rnd() - 0.5) * 6);
    cells.set(key(x, L + 2 + k * 2, z), stone);
  }
  const pos = [];
  const col = [];
  const rimA = [];
  // every face wound counter-clockwise seen from outside (front faces), so the cap's top shows
  const faces = [
    { n: [0, 1, 0], v: [[0, 1, 0], [0, 1, 1], [1, 1, 1], [1, 1, 0]], shade: 1 },
    { n: [0, -1, 0], v: [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]], shade: 0.35 },
    { n: [1, 0, 0], v: [[1, 0, 0], [1, 1, 0], [1, 1, 1], [1, 0, 1]], shade: 0.62 },
    { n: [-1, 0, 0], v: [[0, 0, 0], [0, 0, 1], [0, 1, 1], [0, 1, 0]], shade: 0.9 },
    { n: [0, 0, 1], v: [[0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], shade: 0.8 },
    { n: [0, 0, -1], v: [[0, 0, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]], shade: 0.68 },
  ];
  cells.forEach((c, k) => {
    const [x, y, z] = k.split(",").map(Number);
    faces.forEach((f) => {
      if (cells.has(key(x + f.n[0], y - f.n[1], z + f.n[2]))) { return; } // y grows downwards in the cell grid
      const capTop = y === 0 && f.n[1] === 1;
      const rim = capTop && !(cells.has(key(x + 1, 0, z)) && cells.has(key(x - 1, 0, z)) && cells.has(key(x, 0, z + 1)) && cells.has(key(x, 0, z - 1)));
      const cc = y === 0 && !capTop ? moss.clone().multiplyScalar(0.55 + 0.45 * f.shade) : c.clone().multiplyScalar(capTop ? 1 : 0.5 + 0.5 * f.shade);
      const quad = f.v.map(([vx, vy, vz]) => [(x - 0.5 + vx) * s, top - (y + 1 - vy) * s, (z - 0.5 + vz) * s]);
      const ring = rim ? ((x + z) % 2 === 0 ? 1 : 0.5) : 0; // every other rim cell carries the hue
      [0, 1, 2, 0, 2, 3].forEach((i) => { pos.push(...quad[i]); col.push(cc.r, cc.g, cc.b); rimA.push(ring); });
    });
  });
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute("aColor", new THREE.Float32BufferAttribute(col, 3));
  geo.setAttribute("aRim", new THREE.Float32BufferAttribute(rimA, 1));
  CONES[slot] = geo;
  return geo;
}
/* The cap's rim: a dotted ring in the type's hue (every other rim cell, like flowers round the
   edge); selected or picked, the whole ring in the emphasis colour. */
const CONE_FRAG = `
  uniform vec3 uHue; uniform vec3 uEmph; uniform float uEmphasis; uniform float uDim;
  varying vec3 vColor; varying float vRim;
  ${PX_GLSL}
  void main() {
    float on = uEmphasis > 0.05 ? step(0.25, vRim) : step(0.75, vRim);
    vec3 c = mix(vColor, uEmphasis > 0.05 ? uEmph : uHue, on);
    if (pxBayer(floor(gl_FragCoord.xy)) < uDim * 0.6) { c = ${glslLin(PX.sky1)}; } // dimmed: stippled with the sky, never a grey or lilac wash
    gl_FragColor = vec4(c, 1.0);
  }
`;

/* The character: a camera-facing picture standing on the island's top, its size snapped to
   whole art pixels (1x, 2x, 3x ...), its corner on the pixel grid, so it never blurs. */
const SPRITE_VERT = `
  uniform vec2 uPxBuf; uniform float uR; uniform float uHop; uniform float uScale; uniform float uMiniBelow; uniform float uNear;
  varying vec2 vUv; varying float vMini;
  void main() {
    vec4 c = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    vec4 feet = modelViewMatrix * vec4(0.0, 0.3 * uR, 0.0, 1.0);
    vec4 cc = projectionMatrix * c;
    vec4 cu = projectionMatrix * (c + vec4(0.0, uR, 0.0, 0.0));
    vec4 cf = projectionMatrix * feet;
    vec2 sc = (cc.xy / cc.w * 0.5 + 0.5) * uPxBuf;
    vec2 su = (cu.xy / cu.w * 0.5 + 0.5) * uPxBuf;
    vec2 sf = (cf.xy / cf.w * 0.5 + 0.5) * uPxBuf;
    float rpx = length(su - sc);
    vMini = step(rpx, uMiniBelow);
    float k = clamp(floor(rpx * uScale / 16.0), 1.0, 2.0); // doubled only close up (a body 32 art px across)
    vec2 size = vMini > 0.5 ? vec2(8.0, 10.0) : vec2(12.0, 16.0) * k;
    vec2 base = floor(vec2(sc.x, max(sf.y, sc.y)) + 0.5);
    base.y += floor(uHop + 0.5) - (vMini > 0.5 ? 1.0 : k);
    vec2 p = base + vec2(position.x * size.x, (position.y + 0.5) * size.y);
    p.x -= mod(size.x * 0.5, 1.0);
    vUv = position.xy + 0.5;
    // the depth: in front of the island's centre, so the island never covers its own character
    vec4 near = projectionMatrix * (c + vec4(0.0, 0.0, uR * 1.1 + uNear, 0.0));
    gl_Position = vec4(p / uPxBuf * 2.0 - 1.0, clamp(near.z / near.w, -1.0, 1.0), 1.0);
    if (rpx < 0.35) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); } // a body too small to see (or collapsed): no character
  }
`;
const SPRITE_FRAG = `
  uniform sampler2D uAtlas; uniform vec4 uCell; uniform vec4 uCellMini; uniform float uFlip;
  uniform vec3 uEmph; uniform float uEmphasis; uniform float uDim;
  varying vec2 vUv; varying float vMini;
  ${PX_GLSL}
  void main() {
    vec2 uv = vec2(uFlip > 0.5 ? 1.0 - vUv.x : vUv.x, vUv.y);
    vec4 cell = vMini > 0.5 ? uCellMini : uCell;
    vec4 t = texture2D(uAtlas, vec2(mix(cell.x, cell.z, uv.x), mix(cell.y, cell.w, uv.y)));
    if (t.a < 0.25) { discard; }
    vec3 c = pxLin(t.rgb);
    if (t.a < 0.75) { c = uEmphasis > 0.05 ? uEmph : ${glslLin(PX.ink)}; }
    if (pxBayer(floor(gl_FragCoord.xy)) < uDim * 0.6) { c = ${glslLin(PX.sky1)}; } // dimmed: stippled with the sky
    gl_FragColor = vec4(c, 1.0);
  }
`;
const QUAD = new THREE.PlaneGeometry(1, 1);
const FULL_ALWAYS = { value: 0 }; // a mini-picture threshold no body reaches: always the full picture
const MINI_ALWAYS = { value: 1e6 }; // and one every body is below: always the mini picture
// a phone's Memory universe draws every partner as the mini picture (PIXEL_U.uMiniBelow 1e6): only
// persons and pets take it; a project, a place, an object ... keeps its full picture, so the rows
// still tell the types apart (a body too small to see still has none)
const MINI_KIND = { get value() { const v = PIXEL_U.uMiniBelow.value; return v > 100 ? 1 : v; } };
const AMBER_LIN = linColor(PX.amber);

/* The picked bodies, which face each other when there are two or more (kept as an array so the
   per-frame turn allocates nothing). */
const picks = [];
const tmpA = new THREE.Vector3();
const tmpB = new THREE.Vector3();
const feetScreen = {};

function typeOfColor(color) {
  const hex = "#" + new THREE.Color(color).getHexString();
  for (const [type, value] of Object.entries(PIXEL_TYPE)) {
    if ("#" + linColor(value).getHexString() === hex || value === String(color).toLowerCase()) { return type; }
  }
  return "other";
}

/* The user's home (the Memory web): a small cottage in amber tones beside the hero on its island,
   a picture of its own (a gabled amber roof with a light ridge, a chimney, cream walls, a lit
   window, a door), one sprite width to the hero's left, sharing the hero's size and dimming. */
function drawCottage(g) {
  const { put, rect, row } = painter(g);
  for (let y = 4; y <= 9; y++) { const k = y - 4; rect(5 - k, y, 6 + k, y, PX.amber); put(5 - k, y, PX.gold); }
  rect(8, 2, 8, 5, PX.stone); put(8, 1, PX.stoneLight);
  row(9, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], PX.earth);
  rect(2, 10, 9, 14, PX.paper);
  rect(3, 11, 4, 12, PX.gold); put(3, 11, PX.amber);
  rect(6, 11, 7, 14, PX.earth); put(7, 13, PX.gold);
  row(14, [2, 3, 4, 5, 8, 9], PX.sand);
}
// the cottage's vertex stage: the character's, set uSide sprite widths to its left
const HOME_VERT = SPRITE_VERT
  .replace("uniform float uMiniBelow;", "uniform float uMiniBelow; uniform float uSide;")
  .replace("floor(vec2(sc.x, max(sf.y, sc.y)) + 0.5)", "floor(vec2(sc.x - uSide * size.x, max(sf.y, sc.y)) + 0.5)");
function homeSprite(su) {
  const cells = spriteCells("home:cottage", drawCottage);
  const hu = {
    ...su, uCell: { value: cells.full }, uCellMini: { value: cells.mini }, uSide: { value: 1.05 }, uHop: { value: 0 },
    uFlip: { value: 0 }, uEmphasis: { value: 0 },
  };
  const home = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({ uniforms: hu, vertexShader: HOME_VERT, fragmentShader: SPRITE_FRAG }));
  home.frustumCulled = false;
  home.renderOrder = 1;
  return home;
}

/* A subject (the same interface as both kits' planets): an island and its character. */
/* Both views stand it on the same floating island (an inverted cone of soil under a grass cap, its
   rim in the type's hue). */
export function createPixelPlanet(stage, { color = PIXEL_TYPE.other, radius = 1, id = "", star = false, cone = false, figure } = {}) {
  const type = star ? "user" : typeOfColor(color);
  const hue = star ? PX.amber : (PIXEL_TYPE[type] || PX.stone);
  const cellsNow = () => { const look = lookFor(type, id, hue, star, figure); return spriteCells(look.key, look.draw); };
  const cells = cellsNow();
  const h = idHash(id);
  const group = new THREE.Group();
  const emph = AMBER_LIN.clone();
  const iu = { uEmph: { value: emph }, uEmphasis: { value: 0 }, uDim: { value: 0 }, uNear: { value: 0 } };
  // the Memory web (cone): the user's rim stays calm (many posts meet there): light grass dots, its
  // emphasis still amber; its island in finer voxels, with the cottage beside the hero
  iu.uHue = { value: linColor(star && cone ? PX.grassLight : hue) };
  const island = new THREE.Mesh(coneGeometry(star ? 0 : h % 8, star), new THREE.ShaderMaterial({ uniforms: iu, vertexShader: ISLAND_VERT, fragmentShader: CONE_FRAG }));
  island.rotation.y = ((h >>> 4) % 4) * (Math.PI / 2);
  const su = {
    uAtlas: { value: atlasState().texture }, uCell: { value: cells.full }, uCellMini: { value: cells.mini },
    uPxBuf: PIXEL_U.uPxBuf, uMiniBelow: star || type === "person" || type === "pet" ? PIXEL_U.uMiniBelow : MINI_KIND, uR: { value: radius }, uHop: { value: 0 }, uScale: { value: star ? (cone ? 0.67 : 0.75) : 1 }, // the hero doubles only close up; in the Memory web its island is at most 1.5 times the next (web.js fitIsles), so at 1 / 1.5 it doubles with the others
    uFlip: { value: (h >>> 9) % 3 === 0 ? 1 : 0 }, uEmph: iu.uEmph, uEmphasis: iu.uEmphasis, uDim: iu.uDim, uNear: iu.uNear,
  };
  const sprite = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({ uniforms: su, vertexShader: SPRITE_VERT, fragmentShader: SPRITE_FRAG }));
  sprite.frustumCulled = false;
  sprite.renderOrder = 1;
  group.add(island, sprite);
  const home = star && cone ? homeSprite(su) : null; // the Memory web: the user's cottage beside the hero
  if (home) { group.add(home); }
  const restFlip = su.uFlip.value;
  const restMini = su.uMiniBelow;
  let r = radius;
  let hopAt = -1;
  let emphasis = 0;
  let pick = null;
  let now = 0;
  const offF = stage.onFrame((dt, elapsed) => {
    now = elapsed;
    if (hopAt >= 0) {
      const t = (elapsed - hopAt) / 0.4;
      if (t >= 1 || stage.reducedMotion) { hopAt = -1; su.uHop.value = 0; } else { su.uHop.value = Math.round(Math.sin(Math.PI * Math.floor(t * 4 + 0.5) / 4) * 3); }
    } else if (walk && !stage.reducedMotion) { su.uHop.value = Math.floor(elapsed * 4 + (h % 7) * 0.31) % 2; } // a step every quarter second, out of step with the others
    else if (su.uHop.value !== 0) { su.uHop.value = 0; }
  });
  let isle = 1; // the Memory web: the island shrinks where a neighbour stands too close (setIsle)
  let walk = false; // the Memory universe: walking on along the road while time plays (setWalk)
  let small = false; // the Memory universe: the mini picture in a crowd (setSmall)
  function apply() { island.scale.setScalar(r * isle); su.uR.value = r * isle; }
  apply();
  const heroEntry = star ? { group, scale: su.uScale.value, r: () => r } : null;
  if (heroEntry) { heroes.set(stage, heroEntry); }
  const planet = {
    object: group,
    body: island,
    get radius() { return r; },
    setRadius(value) { r = value; apply(); },
    // The Web arrow follows SPRITE_VERT: looking straight down removes the island's lift.
    headY(screen) {
      const art = pixelArt();
      const radius = su.uR.value;
      const rArt = radius * stage.camera.projectionMatrix.elements[5] * su.uPxBuf.value.y / (2 * screen.depth);
      if (rArt < 0.35) { return screen.y; }
      tmpA.copy(group.position);
      tmpA.y += 0.3 * radius;
      stage.project(tmpA, feetScreen);
      const base = Math.round(Math.min(screen.y, feetScreen.y) / art);
      return (base - su.uHop.value - spriteHeight(rArt, su.uScale.value)) * art;
    },
    refigure() { const next = cellsNow(); su.uCell.value = next.full; su.uCellMini.value = next.mini; }, // another figure was chosen
    setColor() {},
    setRim() {},
    setEmphasis(value, c = null) {
      if (value >= 0.5 && emphasis < 0.5 && !stage.reducedMotion) { hopAt = now; }
      emphasis = value;
      iu.uEmphasis.value = value;
      if (c && c.isColor) { iu.uEmph.value.copy(c); } else if (c) { iu.uEmph.value.copy(new THREE.Color(c)); } else { iu.uEmph.value.copy(AMBER_LIN); }
      pick = c && value > 0.5 && value < 0.95 ? group : null;
      const at = picks.indexOf(planet);
      if (pick && at < 0) { picks.push(planet); }
      if (!pick && at >= 0) { picks.splice(at, 1); }
      if (!pick) { su.uFlip.value = restFlip; }
    },
    setDim(value) { iu.uDim.value = value; },
    setIsle(value) { if (Math.abs(value - isle) > 0.01) { isle = value; apply(); } }, // the Memory web's island size against its neighbours (1: full)
    setWalk(on) { walk = Boolean(on); }, // the Memory universe: a step in place every quarter second while time plays
    wave() { if (!stage.reducedMotion) { hopAt = now; su.uFlip.value = 1 - restFlip; } }, // a hop (and a turn) as it parts from the road
    get isle() { return isle; },
    // the Memory universe's subject: its character over every partner's (transparent: drawn after the
    // scene's other transparent parts, in renderOrder), and always the full picture
    setFront(on) {
      sprite.renderOrder = on ? 5 : 1; sprite.material.depthTest = !on; sprite.material.transparent = on;
      sprite.material.uniforms.uMiniBelow = on ? FULL_ALWAYS : restMini;
    },
    face(other) { // turn toward another picked body (screen x), or back to rest when null
      if (!other) { su.uFlip.value = restFlip; return; }
      stage.camera.updateMatrixWorld();
      group.getWorldPosition(tmpA).project(stage.camera);
      other.getWorldPosition(tmpB).project(stage.camera);
      su.uFlip.value = tmpB.x < tmpA.x ? 1 : 0;
    },
    // the Memory universe: drawn as though nearer by this many world units, its place unchanged (the lower
    // row in the plane stands in front), and, where the rows are very close, as the mini picture
    setNear(value) { iu.uNear.value = value; },
    setSmall(on) { small = Boolean(on); sprite.material.uniforms.uMiniBelow = small ? MINI_ALWAYS : restMini; },
    get small() { return small; },
    get picked() { return pick; },
    stage,
    dispose() {
      offF(); const at = picks.indexOf(planet); if (at >= 0) { picks.splice(at, 1); }
      if (heroEntry && heroes.get(stage) === heroEntry) { heroes.delete(stage); }
      island.material.dispose(); sprite.material.dispose(); if (home) { home.material.dispose(); }
    },
  };
  return planet;
}

/* The hero's island, one per stage (each view keeps its own: the Memory universe's never
   replaces the Memory web's), so the HUD can tell where its head is. */
const heroes = new Map();
/* The hero standing at this world position, of whichever stage (null for any other body). */
export function pixelHeroAt(position) {
  for (const h of heroes.values()) {
    h.group.getWorldPosition(tmpB);
    if (tmpB.distanceTo(position) < h.r() * 0.05) { return h; }
  }
  return null;
}

// Height above the sprite's baseline in art pixels, including the outline (SPRITE_VERT).
function spriteHeight(rArt, scale, small = false) {
  if (small || rArt <= PIXEL_U.uMiniBelow.value) { return MH + 1; }
  const k = Math.min(2, Math.max(1, Math.floor((rArt * scale) / 16)));
  return (SH - 1) * k;
}

/* Clearance above a body's centre in CSS px for labels and picking (small: setSmall). */
export function pixelHead(position, bodyCss, cssWidth, small = false) {
  const art = pixelArt(cssWidth);
  const rArt = bodyCss / art;
  if (rArt < 0.35) { return 0; }
  const hero = pixelHeroAt(position);
  return Math.round((0.3 * rArt + spriteHeight(rArt, hero ? hero.scale : 1, small)) * art);
}

/* Two or more picks: each picked character faces its nearest other pick (called by the stage
   once a frame, cheap: only picked bodies). */
export function pixelFacing(camera) {
  if (picks.length < 2) { return; }
  for (let i = 0; i < picks.length; i++) {
    const p = picks[i];
    if (p.stage.camera !== camera) { continue; }
    let best = null;
    let bd = Infinity;
    p.picked.getWorldPosition(tmpA);
    for (let j = 0; j < picks.length; j++) {
      const q = picks[j];
      if (q === p || q.stage.camera !== camera) { continue; }
      const d = q.picked.getWorldPosition(tmpB).distanceToSquared(tmpA);
      if (d < bd) { bd = d; best = q.picked; }
    }
    p.face(best);
  }
}

/* The sky ------------------------------------------------------------------------------------
   Both views share one clear day. Light cream at the horizon through a light sky to azure overhead
   (ordered dither between the steps, never one flat fill), a small pixel sun, a few long
   flat-bottomed wisps of cloud, a soft blue-green far tree line (pointed and flat-topped trees over
   a low hedge) and, below the horizon, the land far below seen through haze. The horizon is
   measured against the camera's up and sits below the middle of the picture, so it stays a
   straight line low on the screen and the floating islands stand against the sky.
   - the Memory web (meadow): its own fabric is the land under the islands; the dome below the
     horizon is only haze, and its angles are true angles (uStretch 1).
   - the Memory universe: its lenses are long (12 to 40 degrees), so every angle is stretched to
     the web's reference lens (uStretch), and the dome draws the land itself below the horizon: a
     patchwork of fields with hedgerows in perspective, hazed toward the horizon (uFields). */
const DAY_FRAG = `
  uniform float uTime; uniform float uCells; uniform float uLift; uniform vec3 uUp;
  uniform float uStretch; uniform float uFields;
  varying vec3 vDir;
  ${PX_GLSL}
  void main() {
    vec3 d = normalize(vDir);
    float e = dot(d, uUp) * uStretch + uLift;
    float b = pxBayer(gl_FragCoord.xy);
    float az = atan(d.z, d.x) * uStretch;
    float px = uStretch / max(uCells, 1.0); // about one art pixel, in (stretched) radians
    vec3 c;
    if (e >= 0.0) {
      c = b < smoothstep(0.0, 0.07, e) ? ${glslLin(PX.sky1)} : ${glslLin(PX.paper)};
      if (b < smoothstep(0.1, 0.55, e)) { c = ${glslLin(PX.sky0)}; }
      // the sun: a small disc with a light core and four short stepped rays
      vec2 sv = vec2((az + 0.82) * cos(e), e - 0.36) / px;
      float sr = length(sv);
      if (sr < 7.5) { c = ${glslLin(PX.gold)}; if (sr < 4.5) { c = ${glslLin(PX.paper)}; } }
      else if (sr < 14.0 && (abs(sv.x) < 1.0 || abs(sv.y) < 1.0) && sr > 9.5) { c = ${glslLin(PX.gold)}; }
      // clouds: long flat-bottomed wisps in three rows, slowly drifting
      for (int k = 0; k < 3; k++) {
        float base = 0.05 + float(k) * 0.09;
        float cw = 0.5 + float(k) * 0.12;
        float x = (az + uTime * 0.0012 * (1.0 + float(k))) / cw;
        float ci = floor(x);
        float u = fract(x);
        float h = pxHash(vec2(ci, float(k) * 7.0 + 3.0));
        if (h < 0.62) { continue; }
        float len = 0.22 + 0.3 * pxHash(vec2(ci, float(k) + 11.0));
        float m = (u - 0.5 * (1.0 - len)) / len;
        if (m < 0.0 || m > 1.0) { continue; }
        float lump = floor((1.0 - pow(abs(2.0 * m - 1.0), 1.6)) * (3.0 + 3.0 * h) + 0.5);
        float y = (e - base) / px;
        if (y >= 0.0 && y < lump) { c = y < 1.0 ? (b < 0.5 ? ${glslLin(PX.stoneLight)} : ${glslLin(PX.paper)}) : ${glslLin(PX.paper)}; }
      }
      // the far tree line, one tree per cell of azimuth: a stepped point or a flat top on a trunk
      float tc = 300.0 / 6.28318;
      float ti = floor(az * tc);
      float tx = fract(az * tc) - 0.5;
      float H = (5.0 + 7.0 * pxHash(vec2(ti, 3.7))) * px;
      float tree = 0.0;
      float kind = pxHash(vec2(ti, 9.1));
      if (kind < 0.4) { // a stepped point
        tree = H * (1.0 - floor(abs(tx) * 2.0 / 0.6 * 4.0) / 4.0) * step(abs(tx), 0.3);
      } else if (kind < 0.62) { // a flat top on a trunk
        tree = mix(H * 0.8, H * 0.45, step(0.24, abs(tx))) * step(abs(tx), 0.32);
        tree = max(tree, H * 0.5 * step(abs(tx), 0.05));
      }
      float hedge = (2.0 + floor(2.0 * pxHash(vec2(floor(az / (3.0 * px)), 1.0)))) * px;
      if (e < max(hedge, tree)) { c = mod(floor(gl_FragCoord.x) + floor(gl_FragCoord.y), 2.0) < 0.5 ? ${glslLin(PX.moss)} : ${glslLin(PX.sky1)}; }
    } else if (uFields > 0.5) { // the land far below: fields and hedgerows in perspective, hazed toward the horizon
      float down = -e;
      vec2 g = vec2(az, 1.0) / max(down, 1e-3) * 0.11;
      vec2 w = g + vec2(sin(g.y * 1.7) * 0.35, 0.0);
      vec2 fi = floor(w);
      float kind = pxHash(fi + 3.0);
      c = kind < 0.4 ? ${glslLin(PX.grass)} : kind < 0.68 ? ${glslLin(PX.grassLight)} : kind < 0.86 ? ${glslLin(PX.moss)} : ${glslLin(PX.gold)};
      vec2 fe = min(fract(w), 1.0 - fract(w)) / max(fwidth(w), vec2(1e-4));
      if (min(fe.x, fe.y) < 0.7) { c = ${glslLin(PX.moss)}; } // the hedgerows
      if (abs(fract(w.x * 0.37 + 0.2) - 0.5) / max(fwidth(w.x * 0.37), 1e-4) < 0.7 && kind > 0.5) { c = ${glslLin(PX.sand)}; } // a path
      float haze = 1.0 - smoothstep(0.0, 0.2, down);
      if (b < haze * 0.85 + 0.05) { c = b < haze * 0.3 ? ${glslLin(PX.paper)} : ${glslLin(PX.sky1)}; }
    } else { // far below the horizon: the meadow seen through thick haze (aerial perspective)
      float d = smoothstep(0.0, 0.6, -e);
      c = b < 0.12 ? ${glslLin(PX.paper)} : ${glslLin(PX.sky1)};
      if (b > 1.0 - 0.3 * d) { c = ${glslLin(PX.grassLight)}; }
    }
    gl_FragColor = vec4(c, 1.0);
  }
`;

const SKY_REF = Math.tan(THREE.MathUtils.degToRad(23)); // the web's reference lens (half of 46 degrees)

export function createPixelSky(stage, { meadow = false } = {}) { // meadow: the Memory web (its fabric is the land); else the Memory universe
  const group = new THREE.Group();
  group.name = "pixel-sky";
  const mat = new THREE.ShaderMaterial({
    uniforms: {
      uTime: stage.uniforms.uTime, uCells: { value: 300 }, uLift: { value: 0.14 }, uUp: { value: new THREE.Vector3(0, 1, 0) },
      uStretch: { value: 1 }, uFields: { value: meadow ? 0 : 1 },
    },
    vertexShader: "varying vec3 vDir; void main() { vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position.z = gl_Position.w * 0.99999; }",
    fragmentShader: DAY_FRAG,
    side: THREE.BackSide, depthWrite: false, depthTest: false,
  });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(900, 48, 24), mat);
  dome.frustumCulled = false;
  dome.renderOrder = -100;
  group.add(dome);
  const offF = stage.onFrame(() => {
    dome.position.copy(stage.camera.position);
    stage.camera.updateMatrixWorld();
    mat.uniforms.uUp.value.setFromMatrixColumn(stage.camera.matrixWorld, 1);
    const fov = THREE.MathUtils.degToRad(stage.camera.fov || 46);
    if (!meadow) { mat.uniforms.uStretch.value = SKY_REF / Math.max(0.02, Math.tan(fov / 2)); }
    const h = PIXEL_U.uPxBuf.value.y;
    mat.uniforms.uCells.value = h / Math.max(0.05, fov);
  });
  return {
    object: group,
    // the daytime sky stays upright and bright in both views: the cosmos sky's gain, gas, lens and turn do not apply
    setVolumetric() {},
    setGain() {},
    setCloudGain() {},
    setLens() {},
    setOrientation() {},
    dispose() { offF(); dome.geometry.dispose(); mat.dispose(); },
  };
}

/* The starfield is part of the sky dome in this skin: an empty stand-in with the same interface. */
export function createPixelStars() {
  const group = new THREE.Group();
  group.name = "pixel-stars";
  return { object: group, dispose() {} };
}

/* Memories --------------------------------------------------------------------------------- */
/* Materialize (the same signature as the kits' BIRTH_GLSL): a coin pops in over three steps; a
   bridge builds brick by brick from both ends. */
const BIRTH_PIXEL = `
  float birthMask(float u, float age, float seed, float time, out float flare) {
    float grow = floor(clamp(age / 0.9, 0.0, 1.0) * 10.0) / 10.0;
    flare = 0.0;
    return step(min(u, 1.0 - u), grow * 0.5 + 0.001);
  }
`;

/* Coins: a memory about one subject, coins along its orbit. Its own words are gold coins, the rest
   pale silver; a past one is dithered toward stone, a possibly outdated one chipped (a
   corner gone) and dimmed. Hovered they turn paper-bright, selected amber. Thinner than about 2 art px they become
   a few twinkling pixels. They turn in four steps. */
export const PIXEL_ARC_FRAG = `
  uniform float uTime; uniform vec3 uAmber;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;
  #ifdef PX_ONE_COIN
  varying vec2 vMidPx; varying float vOwnPx;
  #else
  varying float vOwnW; // the Memory web: the user's own words, told by the caller (a pick colour only tints)
  #endif
  ${PX_GLSL}
  ${BIRTH_PIXEL}
  void main() {
    float flare;
    if (birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare) < 0.5) { discard; }
    float wpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    #ifdef PX_ONE_COIN
    gl_FragDepthEXT = gl_FragCoord.z;
    float own = step(0.42, (vColor.r - vColor.b) / max(vColor.r, 1e-3));
    #else
    float own = step(0.5, vOwnW);
    #endif
    vec3 face = mix(${glslLin(PX.stoneLight)}, ${glslLin(PX.gold)}, own);
    vec3 rim = mix(${glslLin(PX.stone)}, ${glslLin(PX.amber)}, own);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    face = mix(face, ${glslLin(PX.paper)}, hov); rim = mix(rim, ${glslLin(PX.gold)}, hov);
    face = mix(face, ${glslLin(PX.gold)}, sel); rim = mix(rim, ${glslLin(PX.amber)}, sel);
    vec2 cellPx = floor(gl_FragCoord.xy);
    #ifndef PX_ONE_COIN
    if (vAlpha < 0.3 && hov + sel < 0.5) {
      // from afar: at most one twinkling pixel per coin slot, at the slot's centre on the orbit
      // (never a band of them, so many faint orbits round one island never pile into a cloud);
      // the user's own words stay gold, the rest pale silver
      float nf = clamp(floor(lpx / 6.0), 1.0, 6.0);
      float kf = floor(vUV.x * nf);
      vec2 qf = vec2((vUV.x - (kf + 0.5) / nf) * lpx, vUV.y * wpx * 0.5);
      if (abs(qf.x) > 0.6 || abs(qf.y) > 0.6) { discard; }
      if (pxHash(vec2(kf, vSeed * 97.0)) > vAlpha * 2.0 + 0.12) { discard; }
      if (pxHash(vec2(kf + floor(uTime * 2.0), vSeed * 13.0)) < 0.25) { discard; }
      gl_FragColor = vec4(mix(${glslLin(PX.stoneLight)}, ${glslLin(PX.gold)}, own), 1.0);
      return;
    }
    #endif
    float d = max(3.0, floor(min(wpx, 7.0) + 0.5));
    float quiet = 0.0;
    float n = clamp(floor(lpx / (d * 1.7)), 1.0, 6.0);
    float k = floor(vUV.x * n);
    float uc = (k + 0.5) / n;
    vec2 q = vec2((vUV.x - uc) * lpx, vUV.y * wpx * 0.5);
    #ifndef PX_ONE_COIN
    if (own < 0.5 && hov + sel < 0.5) {
      // a memory not in the user's own words: one small quiet coin at the middle of its arc, so
      // the many orbits round one island stay a sprinkle of coins, never a grey cloud
      d = 2.0; n = 1.0; k = 0.0; uc = 0.5; quiet = 1.0;
      q = vec2((vUV.x - 0.5) * lpx, vUV.y * wpx * 0.5);
      face = ${glslLin(PX.stoneLight)}; rim = ${glslLin(PX.stone)};
      // round the wide floating islands: a single pale pixel, so many orbits stay a light sprinkle
      if (abs(q.x) > 0.6 || abs(q.y) > 0.6) { discard; }
      gl_FragColor = vec4(face, 1.0);
      return;
    }
    if (quiet < 0.5) { // the user's own words: one small gold coin at the middle of its arc, never a row
      d = min(d, 3.0); n = 1.0; k = 0.0; uc = 0.5;
      q = vec2((vUV.x - 0.5) * lpx, vUV.y * wpx * 0.5);
    }
    #endif
    #ifdef PX_ONE_COIN
    // own memories: a 4-pixel gold coin for a strong one in the user's own words (or one hovered
    // or selected), a 2-pixel one otherwise, so a busy trace stays a dotted row
    float strong = step(0.55, mod(vOwnPx, 2.0) - 1.0) * own + hov + sel;
    d = strong > 0.5 ? 4.0 : 2.0; k = 0.0; q = floor(gl_FragCoord.xy) + 0.5 - floor(vMidPx + 0.5);
    // a dense trace: the silver coins step back to flat slate dots (no rim, no shine) so the gold
    // ones (the user's own words) and the month signposts stay readable; hover and selection
    // still light them
    quiet = (1.0 - own) * (1.0 - hov) * (1.0 - sel);
    face = mix(face, ${glslLin(PX.slate)}, quiet); rim = mix(rim, ${glslLin(PX.slate)}, quiet);
    // a quiet dot stands at the far plane in the depth buffer: no ink outline round it, so dense
    // months stay a row of dots instead of dark clumps
    gl_FragDepthEXT = mix(gl_FragCoord.z, 1.0, quiet);
    if (vOwnPx < 0.5) { // a shared memory: a one-pixel tick (its partner's lane carries the memory)
      if (abs(q.x - 0.5) > 0.6 || abs(q.y) > 1.1) { discard; }
      gl_FragColor = vec4(face, 1.0);
      return;
    }
    #endif
    float spin = mod(floor(uTime * 5.0 + vSeed * 4.0 + k), 4.0);
    float sx = spin < 0.5 ? 1.0 : (spin < 1.5 || spin > 2.5) ? 0.55 : 0.22;
    float r = d * 0.5;
    float e = length(vec2(q.x / sx, q.y)) / r;
    if (e > 1.0) { discard; }
    vec3 c = e > 0.62 || sx < 0.3 ? rim : face;
    if (q.x < -r * 0.15 && q.y > r * 0.1 && e < 0.62 && sx > 0.5 && quiet < 0.5) { c = ${glslLin(PX.paper)}; }
    if (r < 2.1) { c = q.x - q.y > r * 0.5 || sx < 0.3 ? rim : face; } // a small coin: a face and a shaded rim, no shine
    float b = pxBayer(cellPx);
    float past = step(0.2, vHaze) * (1.0 - step(0.55, vHaze));
    if (past > 0.5 && b < 0.5) { c = mix(${glslLin(PX.stone)}, ${glslLin(PX.sky2)}, quiet); }
    // possibly outdated: a chipped coin (its top right corner gone), toned toward stone
    if (vHaze >= 0.55) { if (q.x > 0.0 && q.y > 0.0 && q.x + q.y > r * 0.9) { discard; } c = mix(c, ${glslLin(PX.stone)}, 0.55); }
    gl_FragColor = vec4(c, 1.0);
  }
`;

/* Plank bridges (the Memory web): the memories of one anchor set with two ends (pair, or the user
   and one other) are ONE wooden bridge on a gentle arch, one plank per memory. The vertex stage
   gives each memory its slice of the shared curve: the oldest at the end more to the left on the
   screen (the upper end when the bridge stands nearly upright), worked out from the projected ends
   every frame, so it follows the camera without any work on the CPU. A plank needs two pixels and
   a one-pixel gap; when the bridge is too short on screen for one plank per memory, its planks
   are calendar buckets, the finest of day, week, month and year whose buckets fit (plankSlot):
   one plank per bucket that holds memories, in time order, drawn by the bucket's newest memory as
   a stack of one to three boards (3: three or more). Attributes: iPlank (index, count, width in
   art px, dimmed), iTrim (the curve's part outside both bodies, when it became past while time
   played, the user's own words), iCal and, on a plank, iEnds / iSeed (per level, iCal packed as bucket + 4096 x buckets:
   the memory's bucket among the set's buckets that hold memories, how many there are, its
   bucket's size, negative unless it is the bucket's newest). web-kit.js plankRange() mirrors
   bridgeT() for picking. */
export const PIXEL_BRIDGE_GLSL = `
  attribute vec4 iPlank; attribute vec4 iTrim; attribute vec4 iCal;
  uniform vec2 uPxBuf; uniform float uTime;
  varying float vBridge; varying float vDown; varying float vDimmed;
  varying float vPostA; varying float vPostB; varying float vStack; varying float vHide; varying float vWeather;
  // the plank's slot on its bridge: (slot, slots, memories in it, hidden); pixel.js plankSlot()
  vec4 pxPlankSlot(float room) {
    float k = iPlank.x;
    float n = iPlank.y;
    float size = 1.0;
    float hide = 0.0;
    vec4 iCalN = floor(iCal / 4096.0); // iCal packs each level's bucket and its count of buckets
    vec4 calK = iCal - iCalN * 4096.0;
    if (n > room && iCalN.x > 0.5) {
      vec4 lv = iCalN.x <= room ? vec4(1.0, 0.0, 0.0, 0.0) : iCalN.y <= room ? vec4(0.0, 1.0, 0.0, 0.0)
        : iCalN.z <= room ? vec4(0.0, 0.0, 1.0, 0.0) : vec4(0.0, 0.0, 0.0, 1.0);
      k = dot(calK, lv);
      n = dot(iCalN, lv);
      float s = dot(vec4(iEnds, iSeed), lv); // a plank's bucket sizes ride on iEnds and iSeed
      size = abs(s);
      hide = step(s, -0.5);
    }
    float g = ceil(n / room); // still more than fit (years, or a set without dates): neighbours share
    return vec4(floor(k / g), ceil(n / g), max(size, g), hide);
  }
  float bridgeT(float u) {
    vec4 a = projectionMatrix * modelViewMatrix * vec4(iP0, 1.0);
    vec4 b = projectionMatrix * modelViewMatrix * vec4(iP2, 1.0);
    vec2 d = (b.xy / max(b.w, 1e-4) - a.xy / max(a.w, 1e-4)) * 0.5 * uPxBuf;
    bool flip = abs(d.x) > abs(d.y) * 0.3 ? d.x < 0.0 : d.y > 0.0;
    float span = iTrim.y - iTrim.x;
    float room = max(1.0, floor(length(d) * span / 3.0));
    vec4 slot = pxPlankSlot(room);
    float u0 = slot.x / slot.y;
    float u1 = (slot.x + 1.0) / slot.y;
    if (flip) { float f = 1.0 - u1; u1 = 1.0 - u0; u0 = f; }
    vPostA = step(u0, 1e-4); // this plank touches an end of the bridge: its post
    vPostB = step(1.0 - 1e-4, u1);
    vStack = min(slot.z, 3.0);
    vHide = slot.w;
    float w = clamp((uTime - iTrim.z) / 0.6, 0.0, 1.0);
    vWeather = floor(w * 4.0 + 0.001) * 0.25; // becoming past while time plays: weathers in four steps
    return iTrim.x + mix(u0, u1, u) * span;
  }
  // heavier bridges sit a hair deeper, so a light one stays on top where two cross
  float bridgeSink() { return (iPlank.z - 5.0) * 0.02; }
  // after projection: a bucket's other memories draw nothing; the hovered plank lifts one art
  // pixel; a new plank is laid with a short drop in four steps of two art pixels; a leaving one
  // (iPlank.w 2, when it left in iLook.y) rises and is gone
  vec4 bridgeLift(vec4 p) {
    if (vHide > 0.5) { return vec4(2.0, 2.0, 2.0, 1.0); }
    if (iPlank.w > 1.5) { // lifted away (its memory stopped existing as time moved back): up in four steps, then gone
      float gone = uTime - iLook.y;
      if (gone > 0.48) { return vec4(2.0, 2.0, 2.0, 1.0); }
      p.y += (floor(gone / 0.12) + 1.0) * 4.0 / uPxBuf.y * p.w;
      return p;
    }
    float hov = step(0.5, iLook.w) * (1.0 - step(1.5, iLook.w));
    float age = uTime - iBirth;
    float drop = age >= 0.0 && age < 0.48 ? (4.0 - floor(age / 0.12)) * 2.0 : 0.0;
    p.y += (hov + drop) * 2.0 / uPxBuf.y * p.w;
    return p;
  }
  // a deck board (web and hub sets): a cell of a square deck centred on the junction (iP0), in
  // screen pixels, row by row from the top left in time order; past 36 boards consecutive
  // memories share one
  vec4 deckPosition(vec2 uv, float rock) {
    vec4 cj = projectionMatrix * modelViewMatrix * vec4(iP0, 1.0);
    vec2 sj = (cj.xy / max(cj.w, 1e-4) * 0.5 + 0.5) * uPxBuf;
    float g = ceil(iPlank.y / 36.0);
    float n = ceil(iPlank.y / g);
    float k = floor(iPlank.x / g);
    float cols = ceil(sqrt(n));
    float rows = ceil(n / cols);
    float col = mod(k, cols);
    float row = floor(k / cols);
    vec2 cell = vec2(4.0, 3.0);
    vec2 origin = floor(sj - vec2(cols, rows) * cell * 0.5 + 0.5);
    vec2 p = origin + vec2(col + uv.x, rows - 1.0 - row + (uv.y * 0.5 + 0.5)) * cell;
    if (rock > 0.5) { // the small floating rock under the deck: a stepped inverted cone
      float wide = cols * cell.x + 4.0;
      float tall = max(6.0, floor(wide * 0.8));
      p = origin + vec2(-2.0 + uv.x * wide, -tall + (uv.y * 0.5 + 0.5) * tall);
    } else { // the hovered board lifts one art pixel
      p.y += step(0.5, iLook.w) * (1.0 - step(1.5, iLook.w));
    }
    return vec4(p / uPxBuf * 2.0 - 1.0, clamp(cj.z / max(cj.w, 1e-4), -1.0, 1.0), 1.0);
  }
  vec3 bridgeOffset(vec4 mv, vec3 tv, float side, float px, out float energy) {
    vec3 toCam = normalize(-mv.xyz);
    vec3 across = normalize(cross(tv, toCam) + vec3(1e-5, 0.0, 0.0));
    vDown = across.y < 0.0 ? 1.0 : -1.0; // which side of the band is lower on the screen (its shadow side)
    energy = 1.0;
    return across * side * px / (uPxScale / max(-mv.z, 1e-3)) * 0.5;
  }
`;

/* The pixel Memory web's arrangement for its low view (web.js chooseLay). Seen from just above the
   horizon, a layout's heights and depth turn into drops on screen: islands one behind another stand
   stacked, and a bridge between them climbs as a ladder. This tries headings about the vertical, on
   a grid of `turns` per turn (every third one, then the two either side of the best of those); for
   each it nudges islands sideways (screen x only, so no bridge gets steeper) until two islands
   sharing screen rows keep `gap` times their reach apart and every bridge runs at most `steep` up
   per across, rim to rim; the user's island stays put. It keeps the heading that fills the screen
   best (`aspect`, as the 3D best view frames), less a little for the nudging.
     isles: [{x, y, z, r, lift}] the layout point (y already flattened), the cap's reach, the island's
       own height; bridges: [[i, j]] indices into isles; user: an index or -1;
     view: {cosE, sinE, right: [x, z], toward: [x, z], steep, gap, aspect, turns}.
   Returns {th, nudge (per isle, along screen right), cx, cy (the framed middle on screen)}; the
   screen point of a turned isle is x' = x cos th - z sin th, z' = x sin th + z cos th, then
   sx = (x', z') . right + nudge, sy = (y + lift) cosE - (x', z') . toward sinE. */
export function layIsles(isles, bridges, user, view) {
  const n = isles.length;
  const sx = new Float64Array(n);
  const sy = new Float64Array(n);
  const nud = new Float64Array(n);
  const near = new Uint8Array(n * n);
  for (const [i, j] of bridges) { near[i * n + j] = 1; near[j * n + i] = 1; }
  let best = null;
  const tried = new Set();
  const tryTurn = (t) => {
    t = ((t % view.turns) + view.turns) % view.turns;
    if (tried.has(t)) { return; }
    tried.add(t);
    const th = (t / view.turns) * Math.PI * 2;
    const c = Math.cos(th);
    const s = Math.sin(th);
    for (let k = 0; k < n; k++) {
      const p = isles[k];
      const x = p.x * c - p.z * s;
      const z = p.x * s + p.z * c;
      sx[k] = x * view.right[0] + z * view.right[1];
      sy[k] = (p.y + p.lift) * view.cosE - (x * view.toward[0] + z * view.toward[1]) * view.sinE;
      nud[k] = 0;
    }
    relaxIsles(isles, near, user, view, sx, sy, nud);
    let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity; let moved = 0;
    for (let k = 0; k < n; k++) {
      const r = isles[k].r;
      x0 = Math.min(x0, sx[k] + nud[k] - r); x1 = Math.max(x1, sx[k] + nud[k] + r);
      y0 = Math.min(y0, sy[k] - 1.2 * r); y1 = Math.max(y1, sy[k] + 1.1 * r); // the cone below, the figure above
      moved += Math.abs(nud[k]);
    }
    if (!(x1 > x0)) { return; }
    const w = x1 - x0;
    const h = y1 - y0;
    const scale = 1 / Math.max(w / (1.84 * view.aspect), h / 1.68); // screen half-heights per unit
    const score = (scale * scale * w * h) / (4 * view.aspect) - (0.15 * moved) / Math.max(1, n * w);
    if (!best || score > best.score) {
      best = { score, t, th, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 - 0.16 * h, nudge: Float64Array.from(nud) }; // a little high: the panels sit below
    }
  };
  for (let t = 0; t < view.turns; t += 3) { tryTurn(t); }
  if (best) { const t0 = best.t; for (const d of [-2, -1, 1, 2]) { tryTurn(t0 + d); } }
  return best || { th: 0, cx: 0, cy: 0, nudge: nud };
}
/* The same nudging for islands already on screen (the live camera, perspective and all): sx, sy the
   islands' centres in px (y up), r their reach in px; returns each island's sideways nudge in px
   (the user's island stays put). */
export function relaxOnScreen(sx, sy, r, bridges, user, steep, gap) {
  const n = sx.length;
  const near = new Uint8Array(n * n);
  for (const [i, j] of bridges) { near[i * n + j] = 1; near[j * n + i] = 1; }
  const nud = new Float64Array(n);
  relaxIsles(Array.from(r, (v) => ({ r: v })), near, user, { steep, gap }, sx, sy, nud);
  return nud;
}
function relaxIsles(isles, near, user, view, sx, sy, nud) {
  const n = isles.length;
  for (let it = 0; it < 96; it++) {
    let worst = 0;
    for (let i = 0; i < n; i++) {
      const ri = isles[i].r;
      for (let j = i + 1; j < n; j++) {
        const rj = isles[j].r;
        const dx = sx[j] + nud[j] - (sx[i] + nud[i]);
        const dy = Math.abs(sy[j] - sy[i]);
        let need = 0;
        // rows: an island spans its cone below and its figure above
        if (Math.min(sy[i] + 1.1 * ri, sy[j] + 1.1 * rj) > Math.max(sy[i] - 1.2 * ri, sy[j] - 1.2 * rj)) { need = (ri + rj) * view.gap; }
        if (near[i * n + j]) { need = Math.max(need, dy / view.steep + 0.6 * (ri + rj)); }
        const gap = Math.abs(dx);
        if (gap >= need) { continue; }
        const push = need - gap;
        worst = Math.max(worst, push);
        const dir = dx > 1e-9 ? 1 : dx < -1e-9 ? -1 : (i + j) % 2 ? 1 : -1;
        const wi = i === user ? 0 : j === user ? 1 : 0.5;
        nud[i] -= dir * push * wi;
        nud[j] += dir * push * (1 - wi);
      }
    }
    if (worst < 1e-3) { break; }
  }
}

/* The same choices on the CPU (picking, the hover bubble, the bucket list, the count plates):
   plankSlot() mirrors pxPlankSlot(), deckSlot() the cell deckPosition() gives a board.
   cal: a memory's 12 calendar numbers (bucket at day, week, month, year; buckets per level;
   its bucket's size, negative unless newest) or null. out: {k, n, size, hide, level} (level 0:
   one plank per memory or slice, 1 day, 2 week, 3 month, 4 year). */
export function plankSlot(k, count, cal, room, out) {
  let n = count;
  let size = 1;
  out.hide = 0;
  out.level = 0;
  if (n > room && cal && cal[4] > 0.5) {
    const l = cal[4] <= room ? 0 : cal[5] <= room ? 1 : cal[6] <= room ? 2 : 3;
    k = cal[l];
    n = cal[4 + l];
    size = Math.abs(cal[8 + l]);
    out.hide = cal[8 + l] < -0.5 ? 1 : 0;
    out.level = l + 1;
  }
  const g = Math.ceil(n / room);
  out.k = Math.floor(k / g);
  out.n = Math.ceil(n / g);
  out.size = Math.max(size, g);
  return out;
}
export function deckSlot(k, count, out) { // the board's cell: column, row, columns, rows (of 4 x 3 art px)
  const g = Math.ceil(count / 36);
  const n = Math.ceil(count / g);
  const kk = Math.floor(k / g);
  out.cols = Math.ceil(Math.sqrt(n));
  out.rows = Math.ceil(n / out.cols);
  out.col = kk % out.cols;
  out.row = Math.floor(kk / out.cols);
  return out;
}
/* A memory's calendar buckets (local time): its day, its week (Monday first), its month, its
   year, as whole numbers that grow with time. */
export function calendarKeys(ms, out) {
  const d = new Date(ms);
  const day = Math.floor((ms - d.getTimezoneOffset() * 60000) / 86400000);
  out[0] = day;
  out[1] = Math.floor((day + 3) / 7); // day 0 (1970-01-01) was a Thursday
  out[2] = d.getFullYear() * 12 + d.getMonth();
  out[3] = d.getFullYear();
  return out;
}

/* One plank of a bridge (the fragment side): a hard shadow row on the grass on the lower side,
   wooden rails on both sides with a post at every plank joint, and the plank between them: warm
   sand for others' words, amber for the user's own words, weathered grey for a past memory, a
   cracked plank for one that may be outdated. Hovered the rails turn gold and the plank lightens;
   selected the plank turns gold with amber rails; out of focus it fades to pale stone. */
const BRIDGE_FRAG = `
  vec3 boardColor(float top, float along, float mid, float tilt, float hov, float sel, float dim) {
    float own = step(0.5, vOwnW);
    float past = step(0.2, vHaze) * (1.0 - step(0.55, vHaze)) * step(pxBayer(gl_FragCoord.xy) + 0.01, vWeather);
    float hazy = step(0.55, vHaze);
    vec3 c = mix(${glslLin(PX.sand)}, ${glslLin(PX.amber)}, own);
    c = mix(c, mix(${glslLin(PX.paper)}, ${glslLin(PX.gold)}, own), top);
    c = mix(c, mix(${glslLin(PX.stone)}, ${glslLin(PX.stoneLight)}, top), past);
    c = mix(c, ${glslLin(PX.earth)}, hazy * step(abs(along - mid - tilt), 0.4)); // a crack
    c = mix(c, ${glslLin(PX.paper)}, hov * (1.0 - own));
    c = mix(c, ${glslLin(PX.gold)}, sel);
    return mix(c, ${glslLin(PX.stoneLight)}, dim);
  }
  // the floating rock under a junction's deck: a grass top over stone, darker toward its tip
  void deckRock() {
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    float hpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float x = floor(vUV.x * lpx);
    float y = floor((vUV.y * 0.5 + 0.5) * hpx);
    float v = (y + 0.5) / hpx;
    if (abs(x + 0.5 - lpx * 0.5) > lpx * 0.5 * pow(v, 0.8) + 0.5) { discard; }
    float b = pxBayer(gl_FragCoord.xy);
    vec3 c = b < 0.35 ? ${glslLin(PX.earth)} : ${glslLin(PX.stone)};
    if (b > v + 0.15) { c = ${glslLin(PX.ink)}; }
    if (y >= hpx - 1.0) { c = ${glslLin(PX.grass)}; }
    gl_FragColor = vec4(mix(c, ${glslLin(PX.sky1)}, step(0.5, vDimmed) * 0.5), 1.0);
  }
  // a board of a junction's deck: 4 x 3 art px, a dark joint on its right and lower edge
  void deckBoard() {
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    float wpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float along = floor(vUV.x * lpx);
    float across = floor((vUV.y * 0.5 + 0.5) * wpx);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    float dim = step(0.5, vDimmed) * (1.0 - sel);
    vec3 c;
    if (along >= floor(lpx - 0.5) || across < 1.0) {
      c = mix(${glslLin(PX.earth)}, ${glslLin(PX.stone)}, dim);
    } else {
      c = boardColor(step(wpx - 1.5, across), along, 1.0, 0.0, hov, sel, dim);
    }
    gl_FragColor = vec4(c, 1.0);
  }
  void bridgePlank() {
    float wpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    float rows = max(floor(wpx + 0.5), 5.0);
    float side = vUV.y * 0.5 + 0.5;
    // rows from the lower side: 0 the shadow, 1 .. rows - 4 the deck (one row on a light rope
    // bridge, up to four on a strong tie), then two rows of hangers, the rope rail on top
    float fromDown = min(floor((vDown > 0.0 ? 1.0 - side : side) * rows), rows - 1.0);
    float along = floor(vUV.x * lpx);
    float last = floor(lpx - 0.5);
    float gap = step(last, along) * step(2.5, lpx);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    float dim = step(0.5, vDimmed) * (1.0 - sel);
    float post = max(vPostA * step(along, 1.0), vPostB * step(last - 1.0, along));
    float deckTop = rows - 4.0;
    // a bucket of several memories: boards stacked on the deck, each layer one pixel shorter at
    // both ends (raised steps along a heavy bridge)
    float layer = fromDown - deckTop;
    float stacked = step(0.5, layer) * step(layer, vStack - 0.5) * step(layer, along) * step(along, last - layer - gap);
    vec3 c;
    if (post > 0.5 && fromDown >= 1.0) { // a post at each end of the bridge, on the island's rim
      c = mix(${glslLin(PX.earth)}, ${glslLin(PX.ink)}, step(fromDown, rows - 2.0) * step(0.5, mod(along, 2.0)));
      gl_FragColor = vec4(mix(c, ${glslLin(PX.stone)}, dim), 1.0);
      return;
    }
    if (fromDown < 1.0) { // the shadow (at the far plane in the depth buffer: no ink round it)
      if (dim > 0.5 && mod(gl_FragCoord.x + gl_FragCoord.y, 2.0) < 0.5) { discard; }
      gl_FragDepthEXT = 1.0;
      gl_FragColor = vec4(${glslLin(PX.moss)}, 1.0);
      return;
    }
    if (stacked > 0.5) { // a stacked board: its top row light, a dark joint under it
      c = boardColor(step(vStack - 1.5, layer), along, floor(lpx * 0.5), 0.0, hov, sel, dim);
    } else if (fromDown >= rows - 3.0 && fromDown < rows - 1.0) { // the hangers between the rope and the deck
      if (along > 0.5) { discard; }
      c = ${glslLin(PX.earth)};
    } else if (fromDown >= rows - 1.0) { // the rope rail
      c = mix(${glslLin(PX.earth)}, ${glslLin(PX.gold)}, hov);
      c = mix(c, uAmber, sel);
    } else if (gap > 0.5) {
      c = ${glslLin(PX.earth)};
    } else { // the plank (its top row light unless boards are stacked on it)
      c = boardColor(step(deckTop, fromDown) * step(vStack, 1.5), along, floor(lpx * 0.5), floor((fromDown - deckTop * 0.5) * 0.5), hov, sel, dim);
      if (vStack > 1.5 && fromDown >= deckTop - 0.5) { c = mix(c, ${glslLin(PX.earth)}, 0.45); }
    }
    gl_FragColor = vec4(mix(c, ${glslLin(PX.stone)}, dim * step(fromDown, rows - 2.0) * (1.0 - step(rows - 4.0, fromDown)) * (1.0 - stacked)), 1.0);
  }
`;

/* Bricks: a shared memory, a narrow brick bridge along the filament's curve (rows by width, so
   more memories make it wider), an amber core row for the user's own words. Hovered, its bricks
   light one after another; selected it turns amber. */
export const PIXEL_FILAMENT_FRAG = `
  uniform float uTime; uniform vec3 uAmber;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying float vSeed; varying float vLen; varying vec2 vEnds; varying float vBirth;
  varying float vReach; varying float vOwnW; varying float vBridge; varying float vDown; varying float vDimmed;
  varying float vPostA; varying float vPostB; varying float vStack; varying float vHide; varying float vWeather;
  ${PX_GLSL}
  ${BIRTH_PIXEL}
  ${BRIDGE_FRAG}
  void main() {
    gl_FragDepthEXT = gl_FragCoord.z;
    if (vBridge > 2.5) { deckRock(); return; }
    if (vBridge > 1.5) { deckBoard(); return; }
    if (vBridge > 0.5) { bridgePlank(); return; }
    float flare;
    if (birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare) < 0.5) { discard; }
    if (vEnds.x > 0.5 && vUV.x < 0.04) { discard; }
    if (vEnds.y > 0.5 && vUV.x > 0.96) { discard; }
    if (vReach < 0.999 && vUV.x > vReach * 0.75) { discard; }
    float wpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    vec2 cellPx = floor(gl_FragCoord.xy);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    if (vAlpha < 0.25 && hov + sel < 0.5) {
      // from afar: stepping stones, one pixel every three along the middle (at the far plane in the
      // depth buffer, so no ink ring turns them into a dark dotted line)
      if (abs(vUV.y) > 0.5 || mod(floor(vUV.x * lpx), 3.0) > 0.5 || vAlpha < 0.06) { discard; }
      gl_FragDepthEXT = 1.0;
      gl_FragColor = vec4(${glslLin(PX.sand)}, 1.0);
      return;
    }
    // a narrow path: one to three rows of bricks, inside a one-pixel ink edge once it is four
    // pixels wide, so the bridges of a bundle read as separate paths
    float edged = step(3.5, wpx);
    float across = (vUV.y * 0.5 + 0.5) * wpx;
    float ink = edged * (step(across, 1.0) + step(wpx - 1.0, across));
    float rows = clamp(floor((wpx - 2.0 * edged) / 2.0), 1.0, 3.0);
    float yv = clamp((across - edged) / max(wpx - 2.0 * edged, 1.0), 0.0, 0.999) * rows;
    float row = min(floor(yv), rows - 1.0);
    float along = vUV.x * lpx + mod(row, 2.0) * 2.0;
    float bx = mod(along, 4.0);
    float brick = floor(along / 4.0);
    float own = step(0.5, vOwnW); // the user's own words, told by the caller (a pick colour only tints)
    vec3 c = ${glslLin(PX.sand)}; // one brick colour for every bridge, so a bundle reads as one wider bridge
    c = mix(c, ${glslLin(PX.earth)}, step(bx, 0.9));
    float core = step(abs(row - floor((rows - 1.0) * 0.5)), 0.1);
    c = mix(c, uAmber, own * core * step(0.9, bx));
    float lit = step(mod(brick - floor(uTime * 10.0), 9.0), 0.5);
    c = mix(c, ${glslLin(PX.paper)}, hov * lit * step(0.9, bx));
    c = mix(c, ${glslLin(PX.gold)}, hov * (1.0 - lit) * 0.35);
    c = mix(c, uAmber, sel * step(0.9, bx));
    // into a junction (three or more subjects) the bridge breaks into stepping stones
    if (vEnds.y < 0.5 && vUV.x > 0.86) {
      if (mod(along, 4.0) > 2.2 || abs(vUV.y) > 0.75) { discard; }
      c = mix(${glslLin(PX.stoneLight)}, ${glslLin(PX.stone)}, step(vUV.y, 0.0));
    } else if (ink > 0.5) {
      c = mix(${glslLin(PX.ink)}, uAmber, sel);
    }
    float b = pxBayer(cellPx);
    float past = step(0.2, vHaze) * (1.0 - step(0.55, vHaze));
    if (past > 0.5 && b < 0.5) { c = ${glslLin(PX.slate)}; }
    if (vHaze >= 0.55 && mod(cellPx.x + cellPx.y, 2.0) < 0.5) { discard; }
    gl_FragColor = vec4(c, 1.0);
  }
`;


/* Lanes and planks (the Memory universe's strands), in the plank look of the Memory web's bridges:
   - the road walked together (universe.js roadExtras): a partner's side path joining the road and
     its path turning off it where they parted (fadeB 0.7) are stepping stones; the signpost where
     they parted is a post (0.8) and a board with a row of the partner's hue (0.9);
   - a lane (fadeB 0.5) is a floating rope bridge in time from left to right: a rope rail in the
     partner's hue on top (so the lane still reads as its partner's), short hangers every few
     pixels, and a wooden deck below it with a dark joint every few boards;
   - a shared memory's stub (fadeB 1) is one plank laid across that deck: warm sand for others'
     words, amber for a memory in the user's own words (fadeA 0.25, the caller's flag), weathered
     grey for a past one, a cracked plank for one that may be outdated, with a light top board;
   - the thin line from a stub to the trace on hover or selection (fadeA 0.6) is a dotted string;
   - a tie still held with no new memory since runs on from its character to now (fadeB 0.3) as a
     sparse dotted footpath, stone tinted by the partner's hue.
   A faint lane is stippled by the ordered dither (never blended); hovered the boards light in
   turn, selected it turns amber. */
export const PIXEL_STRAND_FRAG = `
  uniform float uTime; uniform vec3 uAmber; uniform float uCalm;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying vec4 vMisc; varying float vLen;
  ${PX_GLSL}
  ${BIRTH_PIXEL}
  void main() {
    float flare;
    if (birthMask(vUV.x, uTime - vMisc.y, vMisc.x, uTime, flare) < 0.5) { discard; }
    vec2 cellPx = floor(gl_FragCoord.xy);
    float b = pxBayer(cellPx);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    if (vAlpha < 0.01 || max(vAlpha * 4.0, 0.5) + hov + sel < b + 0.04) { discard; } // a faint lane is stippled, never gone
    float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
    float wpx = 2.0 / max(fwidth(vUV.y), 1e-4);
    float along = floor(vUV.x * lpx);
    float across = floor((vUV.y * 0.5 + 0.5) * max(wpx, 1.0));
    float rows = max(floor(wpx + 0.5), 1.0);
    float past = step(0.2, vHaze) * (1.0 - step(0.55, vHaze));
    float hazy = step(0.55, vHaze);
    vec3 c;
    if (abs(vMisc.w - 0.3) < 0.01) { // a tie still held, no new memory since: a sparse dotted footpath on to now
      if (mod(along, 7.0) > 1.5) { discard; } // a two-pixel step every seven
      c = mix(${glslLin(PX.stone)}, vColor, 0.3);
      gl_FragColor = vec4(mix(c, ${glslLin(PX.paper)}, hov), 1.0);
      return;
    }
    if (abs(vMisc.w - 0.5) < 0.01) { // a lane: the rope bridge
      across = floor((0.5 - vUV.y * 0.5) * max(wpx, 1.0)); // counted from the lower side on the screen (a lane runs from left to right)
      float lit = step(mod(floor(along / 4.0) - floor(uTime * 10.0), 7.0), 0.5);
      if (rows < 3.0) { // thin (far, or turned away): the rope alone
        c = mix(vColor, ${glslLin(PX.paper)}, hov * lit);
      } else if (across >= rows - 1.0) { // the rope rail on top, in the partner's hue
        c = mix(vColor, ${glslLin(PX.paper)}, hov * lit);
      } else if (across >= 2.0) { // the hangers between the rope and the deck
        if (mod(along, 4.0) > 0.5) { discard; }
        c = ${glslLin(PX.earth)};
      } else { // the deck, two rows: boards with a dark joint every sixth pixel over a shaded lower row
        c = mod(along, 6.0) < 0.5 || across < 0.5 ? ${glslLin(PX.earth)} : ${glslLin(PX.sand)};
        c = mix(c, ${glslLin(PX.gold)}, hov * lit);
      }
      c = mix(c, uAmber, sel);
      if (past > 0.5 && b < 0.5) { c = ${glslLin(PX.stone)}; }
      gl_FragColor = vec4(c, 1.0);
      return;
    }
    if (abs(vMisc.w - 0.7) < 0.01) { // a side path (joining the road) or a path turning off it: stepping stones
      if (mod(along, 4.0) > 2.5) { discard; }
      c = across >= rows - 1.0 && rows >= 3.0 ? ${glslLin(PX.stoneLight)} : ${glslLin(PX.stone)};
      c = mix(c, ${glslLin(PX.paper)}, hov);
      gl_FragColor = vec4(mix(c, uAmber, sel), 1.0);
      return;
    }
    if (abs(vMisc.w - 0.8) < 0.01) { gl_FragColor = vec4(${glslLin(PX.earth)}, 1.0); return; } // a signpost's post
    if (abs(vMisc.w - 0.9) < 0.01) { // its board, a row of the partner's hue across it
      c = abs(across - floor(rows * 0.5)) < 0.5 ? vColor : ${glslLin(PX.sand)};
      gl_FragColor = vec4(c, 1.0);
      return;
    }
    if (vMisc.z > 0.55) { // the line from a stub to the trace: a dotted string
      if (mod(along, 3.0) > 0.5) { discard; }
      gl_FragColor = vec4(mix(${glslLin(PX.earth)}, uAmber, sel), 1.0);
      return;
    }
    // a stub: one plank across the deck, its length along the strand, a light top board
    float own = step(0.2, vMisc.z) * (1.0 - step(0.4, vMisc.z));
    c = mix(${glslLin(PX.sand)}, ${glslLin(PX.amber)}, own);
    float top = step(along, 0.5); // the outer end, past the rope
    c = mix(c, mix(${glslLin(PX.paper)}, ${glslLin(PX.gold)}, own), top);
    c = mix(c, mix(${glslLin(PX.stone)}, ${glslLin(PX.stoneLight)}, top), past);
    c = mix(c, ${glslLin(PX.moss)}, past * step(b, 0.3)); // weathered: a little moss on a past plank
    c = mix(c, ${glslLin(PX.earth)}, hazy * step(abs(along - floor(lpx * 0.5) - across + 0.5), 0.6)); // a crack
    c = mix(c, ${glslLin(PX.paper)}, hov * (1.0 - own));
    c = mix(c, ${glslLin(PX.gold)}, hov * own + sel);
    if (rows >= 3.0 && across < 0.5) { c = mix(${glslLin(PX.earth)}, uAmber, sel); } // its shaded edge
    gl_FragColor = vec4(c, 1.0);
  }
`;

/* Ribbons in this skin: the light-conserving thinning stops short, so a far line stays a line of
   whole pixels (it is stippled by the dither, never faded). */
export function pixelRibbon(glsl) {
  return glsl.replace("if (px < uMinPx) { energy = px / uMinPx;", "if (px < uMinPx) { energy = mix(px / uMinPx, 1.0, 0.6);");
}


/* The Memory universe's time current, in this skin the subject's main road: where the band's axis
   runs (the closest point of each view ray to it, as the cosmos haze finds it), measured in art
   pixels across the axis on the screen (the camera's up), a chain of small floating islands up to
   now, each carrying a stretch of path on its top: planks on one island, stepping stones on the
   next. An island is a grass top over soil and a rocky underside that hangs to a tip in its
   middle (an inverted cone seen from the side), darker toward the tip, a root here and there; the
   path crosses the gaps between islands on a plank. Past now only a dotted guide; at now a light
   beam (gold and cream in steps). Opaque pixels, nothing elsewhere. */
export const PIXEL_HAZE_FRAG = `
  uniform float uTime; uniform vec3 uO; uniform float uLen; uniform float uSigma; uniform float uFlat;
  uniform float uNowX; uniform float uOpacity; uniform float uGain;
  varying vec3 vWorld;
  ${PX_GLSL}
  void main() {
    vec3 C = cameraPosition;
    vec3 r = normalize(vWorld - C);
    vec2 o2 = vec2((C.y - uO.y) / uFlat, C.z - uO.z);
    vec2 r2 = vec2(r.y / uFlat, r.z);
    float rr = max(dot(r2, r2), 1e-4);
    float t = -dot(o2, r2) / rr;
    if (t < 0.0) { discard; }
    vec2 c2 = o2 + r2 * t;
    float d = length(c2);
    float dpx = d / max(fwidth(d), 1e-5);
    // across the road, signed along the camera's up (its screen up): positive is the path's side
    vec2 up2 = vec2(viewMatrix[1][1] / uFlat, viewMatrix[2][1]);
    float sd = dpx * sign(dot(c2, up2) + 1e-6);
    float xq = C.x + r.x * t;
    float xpx = xq / max(fwidth(xq), 1e-5);
    float nowPx = abs(xq - uNowX) / max(fwidth(xq), 1e-5);
    vec2 cellPx = floor(gl_FragCoord.xy);
    float b = pxBayer(cellPx);
    if (nowPx < 1.0 && dpx < 22.0 && uOpacity > 0.05) { // the now beam
      gl_FragColor = vec4(mix(${glslLin(PX.gold)}, ${glslLin(PX.paper)}, step(mod(cellPx.y + floor(uTime * 4.0), 4.0), 0.5)), 1.0);
      return;
    }
    if (xq < uO.x || xq > uO.x + uLen || uOpacity < 0.05) { discard; }
    if (xq > uNowX) { // the future: only a dotted guide
      if (mod(cellPx.x, 3.0) > 0.5 || abs(sd) > 0.6) { discard; }
      gl_FragColor = vec4(${glslLin(PX.slate)}, 1.0);
      return;
    }
    // the islands: one per cell of CELL art px along the road, a gap of a few px before each
    float CELL = 46.0;
    float ci = floor(xpx / CELL);
    float u = xpx - ci * CELL;
    float gap = 4.0 + floor(4.0 * pxHash(vec2(ci, 1.0)));
    float stones = step(0.5, mod(ci, 2.0));
    float along = floor(u);
    if (sd >= 0.5) { // the path on top: planks, or stepping stones on every other island
      if (sd >= 1.5) { discard; }
      vec3 c = mod(along, 4.0) < 0.5 ? ${glslLin(PX.earth)} : ${glslLin(PX.sand)};
      if (stones > 0.5 && u >= gap) {
        if (mod(along, 5.0) > 3.5) { discard; }
        c = mod(along, 5.0) < 0.5 ? ${glslLin(PX.stone)} : ${glslLin(PX.stoneLight)};
      }
      gl_FragColor = vec4(c, 1.0);
      return;
    }
    if (u < gap) { // the gap: only the plank's beam under the path
      if (sd < -0.5) { discard; }
      gl_FragColor = vec4(${glslLin(PX.earth)}, 1.0);
      return;
    }
    float v = (u - gap) / max(CELL - gap, 1.0); // 0 .. 1 across the island
    float hang = 4.0 + floor((5.0 + 5.0 * pxHash(vec2(ci, 7.0))) * pow(max(1.0 - abs(2.0 * v - 1.0), 0.0), 0.7));
    float root = step(0.9, pxHash(vec2(floor(xpx / 2.0), 9.0))) * step(0.15, v) * step(v, 0.85);
    if (sd < -(hang + root * 3.0)) { discard; }
    vec3 c;
    if (sd >= -0.5) { c = mod(along, 7.0) < 0.5 ? ${glslLin(PX.grassLight)} : ${glslLin(PX.grass)}; } // the grass top
    else if (sd >= -1.5) { c = ${glslLin(PX.moss)}; } // the overhang's shade
    else if (sd >= -3.5) { c = abs(sd + 2.5) < 0.6 && b < 0.6 ? ${glslLin(PX.sand)} : ${glslLin(PX.earth)}; } // soil with a sandy stratum
    else if (sd >= -hang) { // the rocky underside, darker toward its tip
      float k = (-sd - 3.5) / max(hang - 3.5, 1.0);
      c = b < 0.55 - 0.4 * k ? ${glslLin(PX.stone)} : ${glslLin(PX.earth)};
      if (b > 1.0 - k * 0.6) { c = ${glslLin(PX.slate)}; }
    } else { c = mod(floor(xpx), 2.0) < 0.5 ? ${glslLin(PX.moss)} : ${glslLin(PX.earth)}; } // a root
    gl_FragColor = vec4(c, 1.0);
  }
`;


/* Chatter: when a shared memory appears while time plays, a tiny "…" speech bubble pops up
   between its two characters for about 1.5 s. At most two at once and three a second; never over
   a name (the label layer's placed boxes); nothing under reduced motion. The text is a fixed
   ellipsis (textContent), never data. */
export function createPixelChatter(stage, container, boxesOf) {
  const layer = document.createElement("div");
  layer.className = "px-bubbles";
  layer.setAttribute("aria-hidden", "true");
  container.appendChild(layer);
  const slots = [0, 1].map(() => {
    const el = document.createElement("div");
    el.className = "px-bubble px-bubble-dots";
    el.textContent = "…";
    const tail = document.createElement("span");
    tail.className = "px-bubble-tail";
    el.appendChild(tail);
    el.style.display = "none";
    layer.appendChild(el);
    return { el, a: null, b: null, until: 0, shown: false };
  });
  const mid = new THREE.Vector3();
  const scr = {};
  let now = 0;
  const said = [];
  function free(x, y, w, h) {
    const s = boxesOf();
    if (!s) { return true; }
    for (let i = 0; i < s.n; i++) {
      const r = s.boxes[i];
      if (x < r.x + r.w && r.x < x + w && y < r.y + r.h && r.y < y + h) { return false; }
    }
    return true;
  }
  const offF = stage.onFrame((dt, elapsed) => {
    now = elapsed;
    for (const s of slots) {
      if (!s.a) { continue; }
      if (now > s.until || stage.reducedMotion) { s.a = null; s.el.style.display = "none"; s.shown = false; continue; }
      mid.copy(s.a).add(s.b).multiplyScalar(0.5);
      stage.project(mid, scr);
      const x = Math.round(scr.x - 8);
      const y = Math.round(scr.y - 30);
      const ok = scr.visible && free(x - 2, y - 2, 30, 26);
      if (ok !== s.shown) { s.el.style.display = ok ? "block" : "none"; s.shown = ok; }
      if (ok) { s.el.style.transform = `translate(${x}px, ${y}px)`; }
    }
  });
  return {
    // a shared memory appeared between the bodies at positions a and b (live vectors)
    say(a, b) {
      if (stage.reducedMotion || !a || !b) { return; }
      while (said.length && now - said[0] > 1) { said.shift(); }
      if (said.length >= 3) { return; }
      const s = slots.find((x) => !x.a);
      if (!s) { return; }
      said.push(now);
      s.a = a; s.b = b; s.until = now + 1.5;
    },
    dispose() { offF(); layer.remove(); },
  };
}


/* The Memory web's time fabric, in this skin a meadow landscape far below the islands, seen through
   the gaps between them: a patchwork of fields (greens and a ripe gold) with darker hedgerows, a
   winding stream and a sandy path, clusters of small trees, all seeded by world position (they
   never swim when the camera moves) and drawn in whole pixels. Aerial perspective: it is hazed
   toward the light sky everywhere, more toward its rim, where it dithers away into the sky dome's
   far haze. The ripple from the user is a faint light ring. Opaque pixels; nothing is blended. */
export const PIXEL_FABRIC_FRAG = `
  uniform float uGrid; uniform float uRadius; uniform float uOpacity; uniform vec3 uColor; uniform vec3 uRing;
  uniform vec3 uHaze; uniform float uMist; // uMist: more haze when it is seen straight from above (2D)
  varying vec2 vPlane; varying float vDepth; varying vec3 vPool; varying float vViewZ; varying float vRing;
  ${PX_GLSL}
  float pxNoise(vec2 p) {
    vec2 i = floor(p); vec2 f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(pxHash(i), pxHash(i + vec2(1.0, 0.0)), f.x), mix(pxHash(i + vec2(0.0, 1.0)), pxHash(i + vec2(1.0, 1.0)), f.x), f.y);
  }
  void main() {
    vec2 cellPx = floor(gl_FragCoord.xy);
    float b = pxBayer(cellPx);
    float rr = length(vPlane) / uRadius;
    if ((1.0 - smoothstep(0.55, 0.98, rr)) * uOpacity < b + 0.02) { discard; }
    float upx = max(length(fwidth(vPlane)), 1e-4); // world units per pixel here
    float u = uRadius * 0.07; // the scale of the landscape: a field is about this wide
    // fields: a jittered patchwork, each a flat colour, with hedgerows between them
    vec2 w = vPlane / u + vec2(pxNoise(vPlane / (u * 3.0)), pxNoise(vPlane / (u * 3.0) + 7.0)) * 0.8;
    vec2 fi = floor(w);
    float kind = pxHash(fi + 3.0);
    vec3 c = kind < 0.4 ? ${glslLin(PX.grass)} : kind < 0.7 ? ${glslLin(PX.grassLight)} : kind < 0.85 ? ${glslLin(PX.moss)} : ${glslLin(PX.gold)};
    vec2 fe = min(fract(w), 1.0 - fract(w)) * u / upx;
    if (min(fe.x, fe.y) < 0.6) { c = ${glslLin(PX.moss)}; }
    // a winding stream and a sandy path
    float sx = vPlane.x + sin(vPlane.y / (u * 2.3)) * u * 1.4 - u * 2.0;
    float py = vPlane.y + sin(vPlane.x / (u * 1.7) + 1.3) * u * 1.1 + u * 3.0;
    if (abs(py) / upx < 0.8) { c = ${glslLin(PX.sand)}; }
    if (abs(sx) / upx < 1.6) { c = b < 0.5 ? ${glslLin(PX.sky0)} : ${glslLin(PX.sky1)}; }
    // clusters of small trees: one candidate per small cell where the woods are, drawn as a pixel
    // crown with a light top and a dark foot
    float tc = u * 0.35;
    vec2 ti = floor(vPlane / tc);
    float woods = pxNoise(vPlane / (u * 1.6) + 31.0);
    if (pxHash(ti + 11.0) < (woods - 0.45) * 2.2 && abs(sx) / upx > 3.0) {
      vec2 at = (ti + 0.25 + 0.5 * vec2(pxHash(ti + 5.0), pxHash(ti + 9.0))) * tc;
      vec2 q = (vPlane - at) / upx;
      if (length(q) < 1.6) { c = ${glslLin(PX.moss)}; if (q.x + q.y > 0.6) { c = ${glslLin(PX.grassLight)}; } }
    }
    c = mix(c, ${glslLin(PX.paper)}, step(1.0, vRing) * step(b, 0.3)); // the ripple
    // aerial perspective: it is far below, so always hazed, more toward the rim
    float haze = 0.22 + uMist + 0.6 * smoothstep(0.2, 0.95, rr);
    if (b < haze) { c = b < haze * 0.25 ? ${glslLin(PX.paper)} : ${glslLin(PX.sky1)}; }
    gl_FragColor = vec4(c, 1.0);
  }
`;

/* Clouds drifting between the islands and the meadow far below: soft white pixel clouds on a layer
   halfway down (world-seeded blobs, a shaded underside on the side away from the sun, dithered
   edges), slowly drifting in steps with the scene's clock. */
const CLOUD_FRAG = `
  uniform float uTime; uniform float uRadius; uniform float uOpacity;
  varying vec2 vPlane;
  ${PX_GLSL}
  float pxNoise(vec2 p) {
    vec2 i = floor(p); vec2 f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(pxHash(i), pxHash(i + vec2(1.0, 0.0)), f.x), mix(pxHash(i + vec2(0.0, 1.0)), pxHash(i + vec2(1.0, 1.0)), f.x), f.y);
  }
  float cloud(vec2 p) { return pxNoise(p) * 0.65 + pxNoise(p * 2.3 + 4.0) * 0.35; }
  void main() {
    float b = pxBayer(gl_FragCoord.xy);
    float rr = length(vPlane) / uRadius;
    vec2 p = (vPlane + vec2(uTime * 0.25, uTime * 0.08)) / (uRadius * 0.11);
    float n = cloud(p) - 0.2 * smoothstep(0.5, 1.0, rr);
    float edge = smoothstep(0.6, 0.68, n);
    if (edge * uOpacity < b + 0.02) { discard; }
    vec3 c = ${glslLin(PX.paper)};
    if (cloud(p + vec2(0.06, -0.06)) < n - 0.015) { c = b < 0.5 ? ${glslLin(PX.stoneLight)} : ${glslLin(PX.paper)}; }
    gl_FragColor = vec4(c, 1.0);
  }
`;
export function createPixelClouds(stage, { radius, y }) {
  const geo = new THREE.PlaneGeometry(radius * 2, radius * 2, 1, 1);
  geo.rotateX(-Math.PI / 2);
  const uniforms = { uTime: stage.uniforms.uTime, uRadius: { value: radius }, uOpacity: { value: 1 } };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: "varying vec2 vPlane; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vPlane = w.xz; gl_Position = projectionMatrix * viewMatrix * w; }",
    fragmentShader: CLOUD_FRAG, depthWrite: false, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.y = y;
  mesh.frustumCulled = false;
  mesh.renderOrder = -1;
  return {
    object: mesh,
    setOpacity(v) { uniforms.uOpacity.value = v; },
    dispose() { geo.dispose(); material.dispose(); },
  };
}


/* The Memory universe's ribs in this skin: each is one coin at the memory's point (the middle of
   its arc), round on screen whatever the arc's curve: the vertex stage passes that point in
   drawing-buffer pixels (vMidPx; PX_ONE_COIN in the coin shader). */
export function pixelRibVert(vert) {
  return vert
    .replace("void main() {", "attribute float iOwn; uniform vec2 uPxBuf; varying vec2 vMidPx; varying float vOwnPx;\n      void main() {")
    .replace("gl_Position = projectionMatrix * mv;", `gl_Position = projectionMatrix * mv;
        float thMid = iOrbit.y + 0.5 * iOrbit.z;
        vec4 mid = projectionMatrix * (modelViewMatrix * vec4(iCenter + (iAxisX * cos(thMid) + iAxisY * sin(thMid)) * iOrbit.x, 1.0));
        vMidPx = (mid.xy / mid.w * 0.5 + 0.5) * uPxBuf; vOwnPx = iOwn;`);
}

/* Called by the stage each frame. */
export function pixelFrame(camera) { pixelFacing(camera); }

let styled = false;

/* The pixel skin's stylesheet and body class, before any label is measured. */
export function ensurePixelStyles() {
  if (!PIXEL || styled) { return; }
  styled = true;
  document.body.classList.add("skin-pixel");
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./pixel.css", import.meta.url).href;
  document.head.appendChild(link);
}
