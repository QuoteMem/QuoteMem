/* QuoteMem memory universe: the Cloud Isles skin's Memory universe as "the road walked together".

   The universe view keeps its data and its layout (universe.js: the rows of lanes, where each figure
   stands, the joining and the parting, the names and the camera are the Pixel look's, through the same
   code); this module draws them in the islands' bright day, and draws little, so the point is clear:
   who has walked with the subject, from when to when, and who shares most with it lately.
   - road      the subject's trace is one light wooden road from the past (left) to now (right), the only
               thing carried by a chain of small floating islands: one a month near, fewer and wider
               apart from far (universe.js isleStep)
   - lanes     each partner is one slim straight rope-and-plank path in its own identity hue, a small
               round marker where it starts (their first shared memory), and its figure where it ends, on one
               small island. A tie still held runs on to now as a thin dashed rope; one that is over ends
               at its signpost, without an island
   - memories  one kind of mark, an equal small plank on the near half of its path, so the far half and the
               near side always show the hue; where they are many for the room (a far zoom, a busy tie) they
               are thinner and merge into a density, never into a solid bar. Warm wood; the user's own words amber; past grey-green; possibly
               outdated cracked. The subject's own lie on the road
   - walkers   every subject is its low-poly figure (isles-figures.js): while time plays it walks, a
               joining one jogs in, a parting one waves; idle it breathes and looks about. Reduced motion
               freezes every one of them
   - world     a pale sky and a calm sea of clouds far below, drawn first, in a scene of their own; then
               the depth is cleared and the road is drawn (isles.js isleRender), so no cloud ever covers a
               path, a figure or a name from any angle

   Everything here is used only when ISLES is on, by the Memory universe; the cosmos, comic and pixel
   skins never load it. Sizes are in "u", the universe's road unit (universe.js isleU): the same number of
   pixels at the best view of the plane and of the tube; a path is never drawn thinner than PATH_MIN px.
   Everything stands upright on the screen however the view is turned round the road (setTurn): the lanes
   turn about the road, the sky, the figures and the paths' tops do not. */

import * as THREE from "./three.js";
import { createFigure, figureHeight, FIGURE_TYPES } from "./isles-figures.js";
import { ISLES } from "./skin.js";

/* The Memory web's renderer set-up, sky dome and lights (isles.js), loaded like every isles module: only
   with the Cloud Isles skin (this module itself is loaded only then). */
const { setupIsleRenderer, isleRender, isleSoftwareGL, createIsleSky, createIsleLights, createContactBlob } = ISLES ? await import("./isles.js") : {};
import { createCloudSea } from "./isles-env.js";

export function setupRoadRenderer(renderer) { setupIsleRenderer(renderer); }
export function renderRoad(renderer, scene, camera, once = false) { isleRender(renderer, scene, camera, once); }
export function roadSoftwareGL(renderer) { return isleSoftwareGL(renderer); }

const col = (hex) => new THREE.Color(hex);
const C = Object.freeze({
  wood: col("#a3622f"), amber: col("#ffbf4a"), past: col("#97a184"), cracked: col("#8a6440"), gold: col("#ffd35a"),
  lit: col("#fff2c4"), dim: col("#dbe8f3"), white: col("#ffffff"), road: col("#ecd3a0"),
  post: col("#7a5131"), start: col("#fff6df"),
});
/* A path's own measures, in u (across it, its thickness) and the least it is drawn on screen, px. */
export const PATH = Object.freeze({ width: 0.9, thick: 0.28, road: 1.9, roadThick: 0.36, min: 6 });
const MARK = Object.freeze({ along: 0.42, across: 0.42, thick: 0.26 });

function hash32(text, salt = 0) {
  let h = (2166136261 ^ salt) >>> 0;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}
function rngOf(seed) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
}

/* A small floating island (unit size: the grass cap radius 1 at y = 0, the cone's tip at y = -1),
   faceted and vertex coloured: a grass cap with a lighter rim over tilted earth strata and rock. */
const GRASS = [col("#6cc24a"), col("#5db43f"), col("#7fd055"), col("#62b845")];
const RIM = col("#93d862");
const SIDE = col("#4c9a35");
const STRATA = [col("#a2703f"), col("#c79158"), col("#84552f"), col("#9a5f34"), col("#8f919c"), col("#737584")];
function isletGeometry(seed) {
  const rnd = rngOf(hash32("islet", seed));
  const N = 9 + Math.floor(rnd() * 3);
  const jit = Array.from({ length: N }, () => 0.86 + rnd() * 0.22);
  const ang = Array.from({ length: N }, (_, i) => (i + rnd() * 0.3) / N * Math.PI * 2);
  const ring = (r, y, twist = 0) => Array.from({ length: N }, (_, i) => new THREE.Vector3(Math.cos(ang[i] + twist) * r * jit[i], y, Math.sin(ang[i] + twist) * r * jit[i]));
  const rings = [ring(1, 0), ring(1.06, -0.08), ring(0.98, -0.2), ring(0.74, -0.45, 0.2), ring(0.42, -0.72, 0.4)];
  const tip = new THREE.Vector3((rnd() - 0.5) * 0.15, -1, (rnd() - 0.5) * 0.15);
  const pos = [];
  const clr = [];
  const tri = (a, b, c, k) => { for (const p of [a, b, c]) { pos.push(p.x, p.y, p.z); clr.push(k.r, k.g, k.b); } };
  const top = new THREE.Vector3(0, 0.04, 0);
  for (let i = 0; i < N; i++) {
    const j = (i + 1) % N;
    tri(top, rings[0][j], rings[0][i], GRASS[Math.floor(rnd() * GRASS.length)]);
    tri(rings[0][i], rings[0][j], rings[1][j], RIM); tri(rings[0][i], rings[1][j], rings[1][i], RIM);
    tri(rings[1][i], rings[1][j], rings[2][j], SIDE); tri(rings[1][i], rings[2][j], rings[2][i], SIDE);
    for (let r = 2; r < rings.length - 1; r++) {
      const k = STRATA[(r * 2 + (i % 2) + Math.floor(rnd() * 2)) % STRATA.length];
      tri(rings[r][i], rings[r][j], rings[r + 1][j], k); tri(rings[r][i], rings[r + 1][j], rings[r + 1][i], k);
    }
    tri(rings[rings.length - 1][i], rings[rings.length - 1][j], tip, STRATA[4 + (i % 2)]);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("color", new THREE.Float32BufferAttribute(clr, 3));
  g.computeVertexNormals();
  return g;
}

/* A plank, whole or cracked: 1 along the path, 1 up from its floor, 1 from its middle to its near edge. */
const WHOLE = new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0.5);
const CRACKED = (() => {
  const a = new THREE.BoxGeometry(1, 1, 0.42).translate(0, 0.5, 0.21).toNonIndexed();
  const b = new THREE.BoxGeometry(0.9, 0.8, 0.4).rotateY(0.18).translate(0.16, 0.42, 0.78).toNonIndexed();
  const pos = new Float32Array([...a.getAttribute("position").array, ...b.getAttribute("position").array]);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.computeVertexNormals();
  return g;
})();
const DECK = new THREE.BoxGeometry(1, 1, 1, 24, 1, 1).translate(0, -0.5, 0); // (cut along its length: its width on screen follows the distance)
const START = new THREE.CylinderGeometry(1, 1, 1, 10).translate(0, 0.5, 0);
const POST = new THREE.BoxGeometry(0.1, 1, 0.1).translate(0, 0.5, 0);
const BOARD = new THREE.BoxGeometry(0.62, 0.3, 0.07).translate(0.1, 0.86, 0.06);

/* The road's materials, flat shaded, coloured per instance. An instance is placed at a point of its path
   (its matrix: a place and a size, no turn of its own) and drawn turned about the path by the stage's turn
   (setTurn), so its top stays up on the screen; and never thinner than PATH.min px across a path. kind:
   "path" (boards between two ropes), "rope" (dashes), "ring" (a path's start), "mark" (a plank), "still" (its
   own size at any distance: islands, signposts). A path, its rope and its ring are not lit: their tops are the
   partner's hue itself, a little deeper and fuller for the pale sky (HUE_TOP, HUE_FULL), their sides a shade of it, so each keeps the
   colour of its chips at every turn and two shades of one hue stay apart; the rest stands in the day's light. */
const HUE_TOP = 0.84;
const HUE_SIDE = 0.55;
const HUE_FULL = 1.3;
const ROAD_HEAD = `
uniform vec2 uTurn; uniform vec3 uSize; uniform vec2 uPitch;
varying vec3 vPath;`;
const ROAD_BEGIN = `
vec3 transformed = position;
#ifdef USE_INSTANCING
{
  vec3 rS = vec3(instanceMatrix[0][0], instanceMatrix[1][1], instanceMatrix[2][2]);
  vec3 rAt = vec3(instanceMatrix[3].x + position.x * rS.x, instanceMatrix[3].yz);
  #ifdef ROAD_STILL
    float rK = 1.0;
  #else
    float rPx = uSize.x / max(0.1, -(modelViewMatrix * vec4(rAt, 1.0)).z);
    float rK = max(1.0, uSize.y / (uSize.z * rPx));
  #endif
  vec2 rC = position.yz * rS.yz * rK;
  vPath = vec3(rAt.x / rK, position.y, position.z);
  transformed.yz = vec2(rC.x * uTurn.x - rC.y * uTurn.y, rC.x * uTurn.y + rC.y * uTurn.x) / rS.yz;
  #ifdef ROAD_MARK
    transformed.x *= rK;
  #endif
}
#endif`;
function roadMaterial(uniforms, kind, vertexColors) {
  const hue = kind === "path" || kind === "rope" || kind === "ring";
  const m = hue ? new THREE.MeshBasicMaterial({ toneMapped: false }) : new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.9, metalness: 0, vertexColors });
  m.defines = { ...m.defines, ...(kind === "still" ? { ROAD_STILL: 1 } : {}), ...(kind === "mark" || kind === "ring" ? { ROAD_MARK: 1 } : {}) };
  m.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = shader.vertexShader.replace("#include <common>", `#include <common>${ROAD_HEAD}`).replace("#include <begin_vertex>", ROAD_BEGIN);
    if (vertexColors) { // an island: its instance colour is the share of its own colours, the rest the sky's light, as a figure's (setDim)
      shader.vertexShader = shader.vertexShader.replace("#include <common>", "#include <common>\nvarying float vSky;").replace("#include <color_vertex>", `#include <color_vertex>
        #ifdef USE_INSTANCING_COLOR
          vSky = 1.0 - instanceColor.r;
        #endif`);
      shader.fragmentShader = shader.fragmentShader.replace("#include <common>", "#include <common>\nvarying float vSky;")
        .replace("#include <emissivemap_fragment>", `#include <emissivemap_fragment>
        totalEmissiveRadiance += vSky * ${SKY_LIGHT} * vec3(${C.dim.r}, ${C.dim.g}, ${C.dim.b});`);
    }
    if (!hue) { return; }
    const tone = `diffuseColor.rgb = max(vec3(0.0), mix(vec3(dot(diffuseColor.rgb, vec3(0.2126, 0.7152, 0.0722))), diffuseColor.rgb, ${HUE_FULL}));
        diffuseColor.rgb *= vPath.y > ${kind === "ring" ? "0.999" : "-0.001"} ? ${HUE_TOP} : ${HUE_SIDE};`;
    shader.fragmentShader = shader.fragmentShader.replace("#include <common>", `#include <common>\nuniform vec2 uPitch; varying vec3 vPath;`)
      .replace("#include <color_fragment>", kind !== "path" ? `#include <color_fragment>
        ${kind === "rope" ? "if (fract(vPath.x / uPitch.y) > 0.5) { discard; }" : ""}
        ${tone}` : `#include <color_fragment>
        ${tone}
        { // boards: a thin seam between them, gone once they are too small to see; a rope along each edge
          float rX = vPath.x / uPitch.x; float rW = fwidth(rX);
          float rSeam = 1.0 - smoothstep(0.05, 0.05 + rW * 1.5, abs(fract(rX) - 0.5));
          diffuseColor.rgb *= 1.0 - 0.26 * rSeam * (1.0 - smoothstep(0.16, 0.34, rW));
          diffuseColor.rgb = mix(diffuseColor.rgb, vec3(1.0), 0.1 * step(abs(vPath.z), 0.36) * step(-0.001, vPath.y));
        }`);
  };
  m.customProgramCacheKey = () => `isle-road-${kind}${vertexColors ? "-isle" : ""}`;
  return m;
}

/* An instanced layer: a mesh with per-instance colour, refilled on each build. */
function layer(group, geometry, material, capacity) {
  const mesh = new THREE.InstancedMesh(geometry, material, capacity);
  mesh.setColorAt(0, C.white);
  mesh.count = 0;
  mesh.frustumCulled = false;
  mesh.receiveShadow = true;
  group.add(mesh);
  return { mesh, n: 0, cap: capacity };
}
const M4 = new THREE.Matrix4();
const P = new THREE.Vector3();
function putAt(L, i, x, y, z, sx, sy, sz, color) {
  L.mesh.setMatrixAt(i, M4.makeScale(sx, sy, sz).setPosition(x, y, z));
  L.mesh.setColorAt(i, color);
}
function put(L, x, y, z, sx, sy, sz, color) {
  if (L.n >= L.cap) { return; }
  putAt(L, L.n, x, y, z, sx, sy, sz, color);
  L.n += 1;
}
function commit(L) {
  L.mesh.count = L.n;
  L.mesh.visible = L.n > 0; // (an empty layer costs no draw call)
  upload(L.mesh, 0, L.n);
}
// only the instances drawn (or the ones redrawn) go to the GPU, not the layer's whole capacity; ranges
// add up until the next frame uploads them (a long list becomes one range over every instance)
function upload(mesh, from, n) {
  if (n <= 0) { return; }
  for (const [a, k] of [[mesh.instanceMatrix, 16], [mesh.instanceColor, 3]]) {
    if (!a) { continue; }
    if (a.updateRanges.length >= 16) { a.clearUpdateRanges(); a.addUpdateRange(0, mesh.count * k); }
    else { a.addUpdateRange(from * k, n * k); }
    a.needsUpdate = true;
  }
}

/* The world. Its surroundings, a pale sky over a calm sea of clouds far below, are a scene of their own with
   a camera of their own (stage.scene.userData.backdrop, drawn before the road: isles.js isleRender): that camera
   looks ahead with the horizon in the same place whatever the view does, and only turns a little as the view
   turns along the road, so two or three quiet tones lie behind the lanes. The road's own light is the sun with
   soft shadows, a sky and ground fill and a rim light. look(yaw): how far the view is turned along the road;
   frame(center, span, quaternion): the sun's shadows on what the camera frames, upright with the figures. */
const SKY = Object.freeze({ top: "#b4d8f1", mid: "#d3e8f6", horizon: "#f2f7f7", low: "#dfebf5" });
const CLOUDS = Object.freeze({ cloudTop: "#fdfefe", cloudSide: "#f3f8fc", cloudUnder: "#d9e6f3", floorInner: "#d2e4f3", floorOuter: "#dfebf5" });
const BACK_FOV = 42;
const BACK_PITCH = -0.09; // the horizon a little below the middle of the picture
export function createRoadWorld(stage) {
  const sun = new THREE.Vector3(-0.55, 0.72, 0.42).normalize();
  const rim = new THREE.Vector3(0.35, 0.45, -0.82).normalize();
  const glow = new THREE.Vector3(-0.5, 0.75, -0.6).normalize(); // (above the picture: only its warmth is in it)
  const camera = new THREE.PerspectiveCamera(BACK_FOV, 1, 0.5, 2000);
  camera.rotation.order = "YXZ";
  const back = new THREE.Scene();
  back.name = "isle-road-backdrop";
  const sky = createIsleSky(stage, { sun: glow, camera, colors: SKY });
  const sea = createCloudSea(stage, { extent: 120, seaY: -66, count: 56, size: 0.34, lit: false, camera, colors: CLOUDS });
  back.add(sky.object, sea.object);
  stage.scene.userData.backdrop = { scene: back, camera };
  const lights = createIsleLights(stage, { sun, rim });
  const offQ = stage.onQuality((tier) => sea.setTier(tier.name));
  let aspect = 0;
  return {
    object: lights.object,
    look(yaw) {
      camera.rotation.set(-BACK_PITCH, yaw, 0);
      const { width, height } = stage.size();
      if (width / height !== aspect) { aspect = width / height; camera.aspect = aspect; camera.updateProjectionMatrix(); }
    },
    frame(center, span, turn) { lights.frame(center, Math.max(12, Math.min(110, span)), turn); },
    dispose() { offQ(); sky.dispose(); sea.dispose(); lights.dispose(); delete stage.scene.userData.backdrop; },
  };
}

/* A walker: a subject's figure standing on its path (the universe's body interface: object at its
   feet, radius, setRadius, setDim, setEmphasis, ...; its height is its own: setHeight). It walks while it moves along its path, faces
   the way it goes, turns back to the viewer when it stops, waves when asked. */
// one height per kind, in the proportions the islands use (a person is 1, the subject a little taller)
const PERSON_H = figureHeight("person");
const KIND_H = new Map();
function kindHeight(kind) {
  if (!KIND_H.has(kind)) { KIND_H.set(kind, (figureHeight(kind) / PERSON_H) * (kind === "user" ? 1.16 : 1)); }
  return KIND_H.get(kind);
}
/* Where a figure of height h (a person's) and the island under it stand on screen, were its feet at pos: the
   boxes the Pixel look measures (common.js pixelBoxes) for a body of radius r, so both looks place their
   figures alike: fig from its feet to its head, isle round its island. {x, y, w, h} in CSS px. False when
   pos is off screen. */
const BOX_SCR = {};
export function walkerBoxes(stage, pos, h, r, fig, isle) {
  fig.w = 0;
  if (isle) { isle.w = 0; }
  stage.project(pos, BOX_SCR);
  if (!BOX_SCR.visible) { return false; }
  const ppu = stage.pxPerUnit(pos);
  fig.w = 0.8 * h * ppu; fig.h = h * ppu; fig.x = BOX_SCR.x - fig.w / 2; fig.y = BOX_SCR.y - fig.h - 0.3 * r * ppu;
  if (isle) { isle.w = 3.6 * r * ppu; isle.h = 3.5 * r * ppu; isle.x = BOX_SCR.x - isle.w / 2; isle.y = BOX_SCR.y - 0.5 * r * ppu; }
  return true;
}
// how far a figure, and the island under it, goes toward the sky at a dim of v (the universe's least, for a body at rest: none)
const SKY_LIGHT = 0.8;
const dimShare = (v) => 0.85 * Math.max(0, Math.min(1, v) - 0.12);
const RING = new THREE.TorusGeometry(1, 0.08, 6, 24).rotateX(Math.PI / 2);
const REST_YAW = 0.35;
export function createWalker(stage, { type = "other", hue = "#7c8398", id = "", star = false, figure: style } = {}) {
  const kind = star ? "user" : (FIGURE_TYPES.includes(type) ? type : "other");
  const h = hash32(String(id), 9);
  const fig = createFigure(kind, String(id), { hue, style });
  const mat = new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.82, metalness: 0 });
  const figure = fig.object;
  figure.material = mat;
  if (fig.eyes) { fig.eyes.material = mat; }
  if (fig.arm) { fig.arm.material = mat; }
  figure.castShadow = true;
  const holder = new THREE.Group();
  holder.add(figure);
  const ringMat = new THREE.MeshBasicMaterial({ color: C.amber, transparent: true, opacity: 0.85, depthWrite: false });
  const ring = new THREE.Mesh(RING, ringMat);
  ring.visible = false;
  const group = new THREE.Group();
  group.name = "isle-walker";
  const contact = createContactBlob(stage, 1); // (its ground under it while no real-time shadow is drawn)
  contact.position.y = 0.02;
  group.add(holder, ring, contact);
  let baseH = 1;
  let baseW = 1;
  function measure(height) {
    baseH = Math.max(0.2, height);
    figure.geometry.computeBoundingBox();
    baseW = figure.geometry.boundingBox.max.x - figure.geometry.boundingBox.min.x;
  }
  measure(fig.height);
  const phase = (h % 1000) / 159;
  let r = 0.5;
  let tall = 1; // a person's height here (setHeight)
  let small = false;
  let lastX = NaN;
  let lastY = 0;
  let lastZ = 0;
  const vel = new THREE.Vector3();
  let stride = 0;
  let yaw = REST_YAW;
  let turnTo = null;
  let greetAt = -1; // a greeting (sound.js "greet"): it turns toward the viewer while it waves
  let greetYaw = 0;
  let waveAt = -1;
  let hopAt = -1;
  let now = 0;
  let emphasis = 0;
  const heightOf = () => tall * kindHeight(kind);
  function apply() {
    const s = Math.min(heightOf() / baseH, (0.8 * tall) / baseW); // (a house or a cart: no wider than the room walkerBoxes gives a figure)
    figure.scale.setScalar(s);
    ring.scale.setScalar(0.46 * tall);
    ring.position.y = 0.03 * tall;
    contact.scale.set(0.62 * heightOf(), 1, 0.5 * heightOf());
  }
  apply();
  const off = stage.onFrame((dt, elapsed) => {
    now = elapsed;
    const reduced = stage.reducedMotion;
    // its velocity along the ground (a walk along its path, a jog in from the road when it joins)
    if (Number.isFinite(lastX) && dt > 0) {
      const k = Math.min(1, dt * 8);
      vel.x += ((group.position.x - lastX) / dt - vel.x) * k;
      vel.z += ((group.position.z - lastZ) / dt - vel.z) * k;
      vel.y += ((group.position.y - lastY) / dt - vel.y) * k;
    }
    lastX = group.position.x; lastY = group.position.y; lastZ = group.position.z;
    const speed = Math.hypot(vel.x, vel.y, vel.z);
    const t = stage.uniforms.uTime.value;
    const hh = heightOf();
    const moving = !reduced && Math.abs(speed) > hh * 0.08;
    let face = REST_YAW + (reduced ? 0 : 0.25 * Math.sin(t * 0.31 + phase));
    if (moving) { face = Math.hypot(vel.x, vel.z) > 0.2 * speed ? Math.atan2(vel.x, vel.z) : Math.PI / 2; }
    if (turnTo !== null) { face = turnTo; }
    if (greetAt >= 0) { if (reduced || elapsed - greetAt >= 2.2) { greetAt = -1; } else { face = greetYaw; } }
    yaw += (face - yaw) * (reduced ? 1 : Math.min(1, dt * 5));
    holder.rotation.y = yaw;
    let lift = 0;
    let lean = 0;
    let armUp = 0;
    if (moving) {
      stride += Math.min(0.2, dt) * Math.min(14, 3.2 + Math.abs(speed) / Math.max(0.05, hh) * 0.9);
      lift = Math.abs(Math.sin(stride)) * hh * 0.07;
      lean = Math.sin(stride) * 0.06;
    } else if (!reduced) {
      lift = 0;
      holder.scale.set(1, 1 + 0.02 * Math.sin(t * 1.6 + phase), 1); // breathing
    }
    if (moving) { holder.scale.set(1, 1, 1); }
    if (hopAt >= 0) {
      const k = (elapsed - hopAt) / 0.5;
      if (k >= 1 || reduced) { hopAt = -1; } else { lift += Math.sin(Math.PI * k) * hh * 0.25; }
    }
    if (waveAt >= 0) { // a wave: a little bounce and a sway from side to side
      const k = (elapsed - waveAt) / 1.1;
      if (k >= 1 || reduced) {
        waveAt = -1;
      } else if (fig.arm) { // the right arm goes up and waves, as on the islands
        armUp = Math.min(1, k * 5, (1 - k) * 5) * (2.55 + 0.35 * Math.sin(k * Math.PI * 6));
      } else {
        lift += Math.sin(Math.PI * k) * hh * 0.08; lean += Math.sin(k * Math.PI * 4) * 0.16 * (1 - k);
      }
    }
    if (fig.arm) { fig.arm.rotation.z = fig.armRest + armUp; }
    holder.position.y = lift;
    holder.rotation.z = lean;
    if (ring.visible && !reduced) { ringMat.opacity = 0.7 + 0.15 * Math.sin(t * 2); }
  });
  const box = { x: 0, y: 0 };
  const tmp = new THREE.Vector3();
  return {
    object: group,
    get radius() { return r; },
    setRadius(v) { if (Math.abs(v - r) > 1e-5) { r = v; apply(); } },
    setHeight(v) { if (Math.abs(v - tall) > 1e-5) { tall = v; apply(); } },
    get height() { return tall; },
    refigure() { // another figure was chosen: skin, colours, eyes and arm stay
      const next = createFigure(kind, String(id), { hue, style });
      figure.geometry = next.object.geometry;
      measure(next.height);
      apply();
    },
    setColor() {}, setRim() {}, setNudge() {}, setIsle() {}, setNear() {}, setWalk() {},
    setSmall(on) { small = Boolean(on); }, // the rows are close: the universe gives it a mini figure's height
    get small() { return small; },
    setDim(v) { // toward the sky: its own colours less, the sky's light more
      const k = dimShare(v);
      mat.color.setScalar(1 - k);
      mat.emissive.copy(C.dim).multiplyScalar(SKY_LIGHT * k);
    },
    setEmphasis(v, c = null) {
      if (v >= 0.95 && emphasis < 0.95 && !stage.reducedMotion) { hopAt = now; }
      emphasis = v;
      ring.visible = v > 0.05;
      ringMat.color.copy(c ? (c.isColor ? c : col(c)) : C.amber);
    },
    wave() { if (!stage.reducedMotion && waveAt < 0) { waveAt = now; } },
    greet(toward) { // clicked and greeting: turn toward the camera (a world position) and wave; nothing with reduced motion
      if (stage.reducedMotion) { return; }
      group.getWorldPosition(tmp);
      const want = Math.atan2(toward.x - tmp.x, toward.z - tmp.z);
      greetYaw = yaw + Math.atan2(Math.sin(want - yaw), Math.cos(want - yaw)); // the short way round
      greetAt = now;
      waveAt = now;
    },
    // turned away (a parted tie looks off from the road), or back to its own way (null)
    turn(angle) { turnTo = angle; },
    // the figure's shape on screen (from its feet up), so a hover finds it where it is drawn
    pickAt(screen, x, y, margin) {
      group.getWorldPosition(tmp);
      const ppu = stage.pxPerUnit(tmp);
      const hp = Math.max(10, heightOf() * ppu);
      const wp = Math.max(8, hp * 0.42) + margin;
      box.x = x - screen.x; box.y = screen.y - y;
      if (Math.abs(box.x) > wp || box.y < -margin - 3 || box.y > hp + margin) { return Infinity; }
      return Math.hypot(box.x, Math.max(0, Math.abs(box.y - hp * 0.5) - hp * 0.3));
    },
    // the middle of the figure (labels and HUDs track it)
    get top() { return heightOf(); },
    dispose() { off(); mat.dispose(); ringMat.dispose(); contact.userData.dispose(); },
  };
}

/* The road, the lanes and the memories on them, filled by the universe where its layout puts them:
   beginPaths … endPaths   the paths, their markers, ropes, islands and signposts (few: at each move)
   beginMarks … endMarks   one plank a memory (thousands: only when the time, the focus or the lanes change);
                           highlight(selected, hovered) redraws only those two
   setTurn(angle)          how far everything is turned about the road to stand upright on the screen
   pick(x, y)              the memory at a point on screen */
export function createRoad(stage, { marks = 12000, paths = 64, islets = 160 } = {}) {
  const group = new THREE.Group();
  group.name = "isle-road";
  const uniforms = { uTurn: { value: new THREE.Vector2(1, 0) }, uSize: { value: new THREE.Vector3(900, PATH.min, PATH.width) }, uPitch: { value: new THREE.Vector2(0.5, 0.8) } };
  const mats = {};
  const mat = (kind, vertexColors = false) => mats[kind + vertexColors] || (mats[kind + vertexColors] = roadMaterial(uniforms, kind, vertexColors));
  const named = (name, geometry, kind, cap, vc = false) => { const L = layer(group, geometry, mat(kind, vc), cap); L.mesh.name = `isle-${name}`; return L; };
  const deck = named("paths", DECK, "path", paths);
  const rope = named("ropes", DECK, "rope", paths);
  const starts = named("starts", START, "ring", paths * 2);
  const isles = [0, 1, 2].map((k) => named("islands", isletGeometry(k), "still", Math.ceil(islets / 3), true));
  const posts = named("posts", POST, "still", paths);
  const boards = named("boards", BOARD, "still", paths);
  const plank = named("marks", WHOLE, "mark", marks);
  const cracked = named("cracked", CRACKED, "mark", marks);
  const few = [deck, rope, starts, ...isles, posts, boards];
  const tc = new THREE.Color();
  const up = uniforms.uTurn.value; // (the way up: y and z)
  let u = 1;
  let shownSel = null;
  let shownHov = null;
  // the memories drawn: each one's plank on a path (its layer, instance, place and look); the first of each id,
  // the rest linked by next, indexed only when a highlight needs it; entries are kept between builds and refilled
  const entries = [];
  let n = 0;
  const byId = new Map();
  let indexed = 0;
  function draw(e, hl) {
    const own = e.own;
    if (hl === 2) { tc.copy(C.gold); } else {
      tc.copy(e.status === "past" ? C.past : e.status === "possibly_outdated" ? C.cracked : own ? C.amber : C.wood);
      if (hl === 1) { tc.lerp(C.lit, 0.65); } else if (e.dim) { tc.lerp(C.dim, 0.72); }
    }
    const big = hl ? 1.7 : 1;
    putAt(e.L, e.i, e.x, e.y, e.z, (hl ? MARK.along * u * big : e.along), MARK.thick * u * (big + (e.i % 3) * 0.06), MARK.across * u * (hl ? 1.25 : 1), tc);
  }
  const off = stage.onFrame(() => { // px of a world unit, one unit away
    const h = stage.size ? stage.size().height : 900;
    uniforms.uSize.value.x = h / (2 * Math.tan(THREE.MathUtils.degToRad(stage.camera.fov) / 2));
  });
  return {
    object: group,
    setTurn(angle) { uniforms.uTurn.value.set(Math.cos(angle), Math.sin(angle)); },
    beginPaths(unit) {
      u = unit;
      uniforms.uSize.value.z = PATH.width * u;
      uniforms.uPitch.value.set(0.62 * u, 0.9 * u);
      for (const L of few) { L.n = 0; }
    },
    // a path from x0 to x1 at (y, z) in its partner's hue; wide: drawn a little wider (pointed at or picked)
    path(x0, x1, y, z, color, wide = 1) {
      if (x1 - x0 > 1e-4) { put(deck, (x0 + x1) / 2, y, z, x1 - x0, PATH.thick * u, PATH.width * u * wide, color); }
    },
    // the subject's road, laid a little lower, so a plank on it is as high as one on a path
    road(x0, x1, color) {
      if (x1 - x0 > 1e-4) { put(deck, (x0 + x1) / 2, 0, 0, x1 - x0, PATH.roadThick * u, PATH.road * u, color); }
    },
    // where a path starts: a small round marker in the hue, light in the middle
    start(x, y, z, color) {
      put(starts, x, y - 0.24 * u * up.x, z - 0.24 * u * up.y, 0.82 * u, 0.3 * u, 0.82 * u, color);
      put(starts, x, y, z, 0.4 * u, 0.1 * u, 0.4 * u, C.start);
    },
    // a tie still held with no new memory since: a thin dashed rope on to now
    rope(x0, x1, y, z, color) {
      if (x1 - x0 > 0.5 * u) { put(rope, (x0 + x1) / 2, y, z, x1 - x0, 0.12 * u, 0.14 * u, color); }
    },
    // a floating island, its grass `under` u below (y, z) (half length rx, half width rz); dim: quiet, as the figure on it (setDim)
    isle(x, y, z, rx, depth, rz, seed, under = 0, dim = 0) { put(isles[Math.abs(Math.round(seed)) % 3], x, y - under * u * up.x, z - under * u * up.y, rx, depth, rz, tc.setScalar(1 - dimShare(dim))); },
    // where a tie that is over ends: a post with a board in its partner's hue
    sign(x, y, z, color) { put(posts, x, y, z, 2.1 * u, 2.1 * u, 2.1 * u, C.post); put(boards, x, y, z, 2.1 * u, 2.1 * u, 2.1 * u, color); },
    endPaths() { for (const L of few) { commit(L); } },

    beginMarks(unit) { u = unit; plank.n = 0; cracked.n = 0; n = 0; indexed = 0; byId.clear(); shownSel = null; shownHov = null; },
    // one memory at x on the path at (y, z); dim: its path is quiet while another is in focus; along: markAlong
    mark(id, x, y, z, status, own, dim, along) {
      const L = status === "possibly_outdated" ? cracked : plank;
      if (L.n >= L.cap) { return; }
      const e = entries[n] || (entries[n] = {});
      n += 1;
      e.id = id; e.L = L; e.i = L.n++; e.x = x; e.y = y; e.z = z; e.status = status; e.own = own; e.dim = dim; e.along = along; e.next = null;
      draw(e, 0);
    },
    // how long each of n memories is drawn along a path this long: one size, less where they crowd
    markAlong(length, count) { return Math.min(MARK.along * u, Math.max(0.1 * u, (0.7 * length) / Math.max(1, count))); },
    endMarks() { commit(plank); commit(cracked); },
    highlight(sel, hov) { // the hovered (1) and the selected (2) memory: only their planks are drawn again
      if (sel === shownSel && hov === shownHov) { return; }
      const ids = new Set([shownSel, shownHov, sel, hov]);
      shownSel = sel; shownHov = hov;
      for (; indexed < n; indexed++) { const e = entries[indexed]; e.next = byId.get(e.id) || null; byId.set(e.id, e); }
      for (const id of ids) {
        for (let e = id === null || id === undefined ? null : byId.get(id); e; e = e.next) {
          draw(e, id === sel ? 2 : id === hov ? 1 : 0);
          upload(e.L.mesh, e.i, 1);
        }
      }
    },
    // the memory at a point on screen: { id, point } or null
    pick(x, y) {
      const scr = {};
      let best = null;
      let bd = Infinity;
      for (let k = 0; k < n; k++) {
        const e = entries[k];
        stage.project(P.set(e.x, e.y, e.z), scr);
        if (!scr.visible) { continue; }
        const d = Math.hypot(scr.x - x, (scr.y - y) * 0.8);
        if (d < bd && d < Math.max(5, MARK.along * u * 0.8 * stage.pxPerUnit(P))) { bd = d; best = e; }
      }
      return best && { id: best.id, point: new THREE.Vector3(best.x, best.y, best.z) };
    },
    planks() { return entries.slice(0, n).map((e) => ({ id: e.id, x: e.x, y: e.y, z: e.z })); }, // (the debug probe)
    get count() { return n; },
    drawn() { const out = {}; for (const L of [...few, plank, cracked]) { out[L.mesh.name] = (out[L.mesh.name] || 0) + L.mesh.count; } return out; },
    dispose() {
      off();
      for (const m of Object.values(mats)) { m.dispose(); }
      for (const L of isles) { L.mesh.geometry.dispose(); }
      for (const L of [...few, plank, cracked]) { L.mesh.dispose(); }
    },
  };
}

/* Colours the universe passes for its parts. */
export const ROAD_COLORS = C;
