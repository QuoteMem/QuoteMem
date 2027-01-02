/* The real skin's place (imported by real.js only).

   The environment of the waterfront plaza: the asset loaders, the golden-hour sky and sun, the
   ground, the quay and the water, trees, street furniture and the procedural subjects (a work
   table, a kiosk, a canopy ...). The people live in real-people.js, the memory layer in real-memory.js,
   what is drawn after the scene in real-post.js, how often the sun's shadows are in real-shadows.js, the
   light's lookups in real-light.js, the loading in real-grow.js, what a frame may cost in
   real-budget.js.

   The sky is a photographed sunset sky with nothing on its horizon (a CC0 sky-only panorama): its
   high dynamic range copy lights the scene and its tone-mapped copy is the backdrop. Everything on
   the horizon is our own: the far shore across the water is buildFarShore(), the town real-town.js,
   the cars in its streets real-cars.js.
   Without the files the scene still draws, with a plain warm sky.

   createAssets(bitmaps) → assets: avatar(name), gltf(file), model(file), hdr(file), texture(file, srgb),
   material(name, opts), ready, base.
   createEnvironment(ctx) → env: sun, sunDir, span, fog, makeThing(type, h), box(...), stone,
   frame(dt, t, reduced, walking), ready, coreReady (the place is in), arrivals (real-grow.js), post (the
   frame after the scene), lineupLight(at), dispose(). */

import * as THREE from "./three.js";
import { GLTFLoader } from "./three-gltf-loader.js";
import { HDRLoader } from "./three-hdr-loader.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { dressAnimal, animalBox, contactMaterial } from "./real-people.js";
import { mergeGeometries } from "./three-buffer-geometry-utils.js";
import { SunLight } from "./three-sun-light.js";
import { LightProbeGridWebGL } from "./three-light-probe-grid-webgl.js";
import { createRealPost } from "./real-post.js";
import { mappedCity, waterfront } from "./real-city.js";
import { createBikes } from "./real-bikes.js";
import { createTown, unitBench } from "./real-town.js";
import { createFleet } from "./real-cars.js";
import { loadDrivers } from "./real-seat.js";
import { createCuller, keepTransforms } from "./real-cull.js";
import { createGrower, createArrivals, slices } from "./real-grow.js";
import { createSunShadows } from "./real-shadows.js";
import { createBakePace } from "./real-budget.js";
import { patchLights, createPacker, gridOff } from "./real-light.js";

patchLights(); // before any of this look's materials compiles

// the shipped files sit flat beside this module (real-*.glb, .webp, .hdr and real-avatars.json:
// the people, their clips, the pets, the props, the scanned surfaces and the sky)
export const SHIPPED = new URL("./", import.meta.url).href;
const UP = new THREE.Vector3(0, 1, 0);
export const SKY = Object.freeze({
  hdr: "real-sky.hdr",                    // light and reflections (a sky-only panorama, 512 x 256)
  plate: "real-sky-plate.webp",           // the backdrop (4096 x 2048)
  plateSmall: "real-sky-plate-small.webp", // the backdrop on the low tier and on light devices (2048 x 1024)
});
const EVEN_LIGHT = 2.16; // ten of the old lamps: the pictures the look was judged by had ten people
const SUN_MIN_ELEVATION = THREE.MathUtils.degToRad(9);
export const EXPOSURE = 0.92;

/* Small helpers ---- */
export function hash(str, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return h >>> 0;
}
export function hash01(str, salt = 0) { return hash(str, salt) / 4294967296; }
export function rng(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
function canvas(w, h) { const c = document.createElement("canvas"); c.width = w; c.height = h; return c; }
function canvasTexture(c, srgb = true) {
  const t = new THREE.CanvasTexture(c);
  if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
  t.anisotropy = 4;
  return t;
}

/* Assets: one loader set for the shipped files beside this module ---- */
export function createAssets(bitmaps = [], compact = false) {
  const gltf = new GLTFLoader();
  const textures = new THREE.TextureLoader();
  const cache = new Map();
  const maps = fetch(SHIPPED + "real-avatars.json").then(r => r.json()).catch(() => ({}));

  // One indexed skin, with a contiguous run for each material. Only worn figures need maps.
  function surface(name) {
    const load = kind => textures.load(SHIPPED + `real-avatar-${name}_${kind}.webp`, compact ? t => {
      const size = kind === "color" ? 256 : 128;
      if (t.image.width <= size) { return; }
      const c = canvas(size, Math.round(size * t.image.height / t.image.width));
      c.getContext("2d").drawImage(t.image, 0, 0, c.width, c.height);
      t.image = c;
    } : undefined);
    const m = new THREE.MeshStandardMaterial({ name, map: load("color") });
    if (!name.endsWith("_opacity")) {
      m.normalMap = load("normal");
      m.specularMap = load("specular");
    }
    return m;
  }
  function once(key, make) { if (!cache.has(key)) { cache.set(key, make().catch(() => null)); } return cache.get(key); }
  return {
    ready: maps,
    avatar(name) {
      return once(name, async () => {
        const file = `real-avatar-${name}.glb`;
        const [base, groups] = await Promise.all([this.gltf(file), maps]);
        const mesh = base.getObjectByProperty("isSkinnedMesh", true);
        const g = mesh.geometry;
        let start = 0;
        mesh.material = groups[name].map(([part, count], i) => {
          g.addGroup(start, count, i);
          start += count;
          return surface(part);
        });
        // The inverse binds restore the centimetres of the quantized points.
        g.boundingSphere.center.multiplyScalar(200);
        g.boundingSphere.radius *= 200;
        return base;
      });
    },
    gltf(file, base = SHIPPED) {
      const url = base + file;
      return once(url, async () => (await gltf.loadAsync(url)).scene);
    },
    // a shipped model with its animations (scene.animations), a bump map named in a material's extras
    model(file) {
      return once("model:" + file, async () => {
        const got = await gltf.loadAsync(SHIPPED + file);
        got.scene.animations = got.animations;
        got.scene.traverse((o) => { (Array.isArray(o.material) ? o.material : o.material ? [o.material] : []).forEach((m) => { if (m.userData && m.userData.bump && !m.bumpMap) { m.bumpMap = textures.load(SHIPPED + m.userData.bump); } }); });
        return got.scene;
      });
    },
    hdr(file) { return once(file, () => new HDRLoader().loadAsync(SHIPPED + file)); },
    texture(path, srgb = true) {
      return once("tex:" + path, async () => {
        // Decode large, unflipped maps from bytes. Copying an image element can stall the frame.
        const bitmap = bitmaps.includes(path) && typeof createImageBitmap === "function"
          ? await new THREE.ImageBitmapLoader().loadAsync(SHIPPED + path).catch(() => null) : null;
        const t = bitmap ? new THREE.Texture(bitmap) : await textures.loadAsync(SHIPPED + path);
        if (bitmap) {
          t.flipY = false;
          t.needsUpdate = true;
          t.addEventListener("dispose", () => bitmap.close());
        }
        if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
        return t;
      });
    },
    // a scanned surface material: diffuse, normal (GL) and AO/roughness/metal, tiled `repeat` times
    material(name, { repeat = 1, color = 0xffffff, rough = 1, normal = 1, envI = 1 } = {}) {
      const at = (kind, srgb) => {
        const t = textures.load(`${SHIPPED}real-tex-${name}-${kind}.webp`, undefined, undefined, () => {});
        t.wrapS = t.wrapT = THREE.RepeatWrapping;
        t.repeat.set(repeat, repeat);
        t.anisotropy = 4;
        if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
        return t;
      };
      const arm = at("arm", false);
      return new THREE.MeshStandardMaterial({
        map: at("diff", true), normalMap: at("nor_gl", false), roughnessMap: arm, aoMap: arm, metalnessMap: arm,
        color, roughness: rough, metalness: 1, normalScale: new THREE.Vector2(normal, normal), envMapIntensity: envI,
      });
    },
  };
}

/* Procedural textures ---- */
// a tileable normal map of many small crossing waves, drawn in a worker (real-grow-jobs.js waterWaves)
function waterNormals(grower, ...args) {
  const t = new THREE.DataTexture(null, 1, 1); t.image = null;
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter; t.generateMipmaps = true;
  t.flipY = true; t.anisotropy = 4;
  grower.run("waves", ...args).then(({ data, size }) => { t.image = { data, width: size, height: size }; t.needsUpdate = true; }, () => {});
  return t;
}

// wear on the paving: soft darker and lighter blotches, a darker band where people walk (multiplies the paving)
function wearTexture(seed) {
  const N = 512;
  const c = canvas(N, N);
  const g = c.getContext("2d");
  g.fillStyle = "rgb(236,236,236)"; g.fillRect(0, 0, N, N);
  const r = rng(seed);
  for (let i = 0; i < 260; i++) {
    const x = r() * N; const y = r() * N; const s = 8 + Math.pow(r(), 2) * 70;
    const dark = r() < 0.7;
    const v = dark ? 175 + r() * 50 : 245 + r() * 10;
    const grad = g.createRadialGradient(x, y, 0, x, y, s);
    grad.addColorStop(0, `rgba(${v},${v - 2},${v - 6},${0.35 + r() * 0.3})`);
    grad.addColorStop(1, `rgba(${v},${v},${v},0)`);
    g.fillStyle = grad; g.fillRect(x - s, y - s, 2 * s, 2 * s);
  }
  const t = canvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  return t;
}


// four granite slabs side by side (u runs along the plaza's edge): speckled grey stone, each slab a
// slightly different tone, thin dark joints
function slabTexture(seed) {
  const W = 512; const H = 128;
  const c = canvas(W, H);
  const g = c.getContext("2d");
  const r = rng(seed);
  for (let k = 0; k < 4; k++) {
    const v = 150 + r() * 30;
    g.fillStyle = `rgb(${v + 6},${v + 2},${v - 6})`; g.fillRect(k * W / 4, 0, W / 4, H);
  }
  for (let i = 0; i < 6000; i++) {
    const v = 90 + r() * 140; g.fillStyle = `rgba(${v},${v - 3},${v - 8},${0.25 + r() * 0.35})`;
    g.fillRect(r() * W, r() * H, 1 + r() * 2, 1 + r() * 2);
  }
  g.fillStyle = "rgba(40,36,32,0.85)";
  for (let k = 0; k < 4; k++) { g.fillRect(k * W / 4, 0, 3, H); }
  g.fillRect(0, 0, W, 3);
  return canvasTexture(c);
}
function stripes(a, b, n = 8) {
  const c = canvas(256, 64);
  const g = c.getContext("2d");
  for (let i = 0; i < n; i++) { g.fillStyle = i % 2 ? a : b; g.fillRect((i * 256) / n, 0, 256 / n + 1, 64); }
  return canvasTexture(c);
}

function checker(a, b) {
  const c = canvas(256, 256);
  const g = c.getContext("2d");
  for (let y = 0; y < 8; y++) { for (let x = 0; x < 8; x++) { g.fillStyle = (x + y) % 2 ? a : b; g.fillRect(x * 32, y * 32, 32, 32); } }
  g.globalAlpha = 0.25; g.strokeStyle = "#fff"; g.lineWidth = 3;
  for (let i = 0; i < 8; i++) { g.beginPath(); g.moveTo(i * 32 + 16, 0); g.lineTo(i * 32 + 16, 256); g.stroke(); g.beginPath(); g.moveTo(0, i * 32 + 16); g.lineTo(256, i * 32 + 16); g.stroke(); }
  return canvasTexture(c);
}

// drawings on a work table: plans in thin pencil lines (no words)
function drawingTexture(seed) {
  const c = canvas(256, 192);
  const g = c.getContext("2d");
  g.fillStyle = "#f2eee4"; g.fillRect(0, 0, 256, 192);
  const r = rng(seed);
  g.strokeStyle = "rgba(40,70,120,0.75)"; g.lineWidth = 1.5;
  for (let i = 0; i < 7; i++) { const x = 20 + r() * 180; const y = 20 + r() * 120; g.strokeRect(x, y, 20 + r() * 60, 14 + r() * 40); }
  g.strokeStyle = "rgba(40,40,40,0.5)"; g.lineWidth = 1;
  for (let i = 0; i < 12; i++) { g.beginPath(); g.moveTo(r() * 256, r() * 192); g.lineTo(r() * 256, r() * 192); g.stroke(); }
  g.beginPath(); g.arc(60 + r() * 140, 60 + r() * 80, 18 + r() * 20, 0, Math.PI * 2); g.stroke();
  return canvasTexture(c);
}

function screenTexture() {
  const c = canvas(128, 80);
  const g = c.getContext("2d");
  const grad = g.createLinearGradient(0, 0, 128, 80);
  grad.addColorStop(0, "#1d2c44"); grad.addColorStop(1, "#2c4a6a");
  g.fillStyle = grad; g.fillRect(0, 0, 128, 80);
  g.fillStyle = "rgba(160,200,255,0.55)";
  for (let i = 0; i < 9; i++) { g.fillRect(10, 10 + i * 7, 30 + ((i * 37) % 70), 3); }
  g.strokeStyle = "rgba(255,190,110,0.8)"; g.strokeRect(80, 14, 36, 50);
  return canvasTexture(c);
}

const BLOCK = 44; // the street grid's cell (real-town.js townFrame): the park's far edge falls on it
/* The colour grade: a three-dimensional lookup table made in code (real-grow-jobs.js
   gradeTable): a gentle filmic contrast, cool shadows and warm highlights ---- */
function gradeLut(grower, own) {
  const N = 32;
  const t = new THREE.Data3DTexture(null, N, N, N);
  t.format = THREE.RGBAFormat; t.type = THREE.UnsignedByteType;
  t.minFilter = t.magFilter = THREE.LinearFilter;
  t.wrapS = t.wrapT = t.wrapR = THREE.ClampToEdgeWrapping;
  t.unpackAlignment = 1;
  const made = grower.run("grade", N, own).then((data) => { t.image = { data, width: N, height: N, depth: N }; t.needsUpdate = true; });
  return { texture: t, size: N, made };
}

/* Aerial perspective: distant surfaces fade into air that is warm and bright toward the low sun and
   cooler away from it (the same colour the inland haze dome has at its horizon). Applied to the
   far-reaching materials (ground, quay, water, town, trees) through their shaders. */
const AERIAL = {
  uSunW: { value: new THREE.Vector3(0, 0.2, -1) },   // world direction toward the sun
  uGlow: { value: new THREE.Color(0.6, 0.32, 0.12) }, // extra light in the air toward the sun
};
const EVENING_GLOW = AERIAL.uGlow.value.clone();
const AERIAL_GLSL = `
  vec3 aerialColour(vec3 fogCol, vec3 dirW) {
    vec3 d = normalize(dirW);
    float toSun = max(dot(normalize(vec3(d.x, 0.0, d.z) + vec3(1e-5)), normalize(vec3(uSunW.x, 0.0, uSunW.z))), 0.0);
    float glow = pow(toSun, 5.0);
    vec3 away = fogCol * vec3(0.84, 0.88, 1.0);
    return mix(away, fogCol * vec3(1.08, 0.98, 0.88) + uGlow * glow, 0.35 + 0.65 * glow);
  }`;
function aerial(sh) {
  Object.assign(sh.uniforms, AERIAL);
  sh.vertexShader = sh.vertexShader
    .replace("#include <fog_pars_vertex>", "#include <fog_pars_vertex>\n#ifdef USE_FOG\nvarying vec3 vAirDir;\n#endif")
    .replace("#include <fog_vertex>", "#include <fog_vertex>\n#ifdef USE_FOG\nvAirDir = (vec4(mvPosition.xyz, 0.0) * viewMatrix).xyz;\n#endif");
  sh.fragmentShader = sh.fragmentShader
    .replace("#include <fog_pars_fragment>", `#include <fog_pars_fragment>\n#ifdef USE_FOG\nvarying vec3 vAirDir; uniform vec3 uSunW; uniform vec3 uGlow;\n${AERIAL_GLSL}\n#endif`)
    .replace("#include <fog_fragment>", `#ifdef USE_FOG\n  float airF = smoothstep(fogNear, fogFar, vFogDepth);\n  gl_FragColor.rgb = mix(gl_FragColor.rgb, aerialColour(fogColor, vAirDir), airF);\n#endif`);
}
/* Far out over the water a building takes the colour of the sky right behind it, a little darker (a
   silhouette in the haze), rather than one fog colour for the whole horizon: the photographed
   backdrop, looked up in the direction the backdrop is drawn in. Off until the backdrop is loaded. */
const SKY_BEHIND = {
  uSky: { value: null }, uSkyRot: { value: new THREE.Matrix3() }, uSkyOn: { value: 0 }, uSkyGain: { value: 1 },
};
function skyBehind(sh) {
  Object.assign(sh.uniforms, SKY_BEHIND);
  sh.fragmentShader = sh.fragmentShader
    .replace("aerialColour(fogColor, vAirDir)", "qmSkyBehind(fogColor, vAirDir)")
    .replace("void main() {", `#ifdef USE_FOG
uniform sampler2D uSky; uniform mat3 uSkyRot; uniform float uSkyOn; uniform float uSkyGain;
vec3 qmSkyBehind(vec3 fogCol, vec3 dirW) {
  vec3 a = aerialColour(fogCol, dirW);
  if (uSkyOn < 0.5) { return a; }
  vec3 d = normalize(dirW);
  d.y = max(d.y, 0.006); // the sky just above the horizon, never the photograph's own ground
  vec3 sky = texture2D(uSky, equirectUv(normalize(uSkyRot * d))).rgb * uSkyGain;
  return mix(a, sky * 0.68, 0.85);
}
#endif
void main() {`);
}
// a material with the aerial fog whose far colour is the sky behind it
function withSkyBehind(mat) {
  const own = mat.onBeforeCompile;
  mat.onBeforeCompile = (sh, r) => { own(sh, r); skyBehind(sh); };
  return mat;
}

// a material's own shader hook and the aerial fog, chained
function withAir(mat, key, season) {
  const own = mat.onBeforeCompile;
  mat.onBeforeCompile = (sh, r) => {
    if (own && own !== THREE.Material.prototype.onBeforeCompile) { own(sh, r); }
    season?.surface(sh);
    aerial(sh);
  };
  const ownKey = mat.customProgramCacheKey.bind(mat);
  mat.customProgramCacheKey = () => ownKey() + "|air|" + key + (season ? "|snow" : "");
  return mat;
}


/* The plaza's own trees: where they stand. The trees, shrubs, hedges and planters themselves are
   grown in code (real-veg.js); the town round the park is real-town.js. */

// plazaTrees({plazaR, quayZ, free}) → [{x, z, role}]: trees round the plaza on the sides only
// (`free(angle)`) and a row inside the park along the quay
export function plazaTrees({ plazaR, quayZ, free }) {
  const trees = [];
  const rt = rng(41);
  for (let i = 0; i < 26; i++) {
    const a = (i / 26) * Math.PI * 2 + rt() * 0.1;
    if (!free(a)) { continue; }
    const d = plazaR + 1.6 + rt() * 2.5;
    trees.push({ x: Math.cos(a) * d, z: Math.sin(a) * d, role: "plaza" });
  }
  for (let i = 0; i < 8; i++) { const x = (i < 4 ? -1 : 1) * (plazaR * 1.05 + (i % 4) * 6); trees.push({ x, z: quayZ + 1.0, role: "park" }); } // inside the park
  return trees;
}

// buildFarShore({site, keep, quayZ, distance, air}) → {buildings}: the other side of the water, our own: a
// low strip of land about `distance` metres out with a long irregular skyline of plain blocks and a few
// towers, all in one instanced draw; the haze turns it into a soft silhouette (no real place's skyline)
export function buildFarShore({ site, keep, quayZ, distance = 1450, air }) {
  const z0 = quayZ - distance;
  const land = new THREE.Mesh(new THREE.BoxGeometry(9000, 6, 260), keep(withSkyBehind(air(new THREE.MeshStandardMaterial({ color: 0x4a4a46, roughness: 1 }), "shore-land"))));
  land.position.set(0, -3.4, z0 - 130);
  site.add(land);
  const r = rng(1931);
  const list = [];
  for (let x = -4400; x < 4400;) {
    const w = 8 + r() * 26;
    const near = Math.abs(x) < 1600 ? 1 : 0.55; // the town thins out along the far shore
    let h = (5 + Math.pow(r(), 2.6) * 22) * near;
    if (r() < 0.025 * near) { h = 34 + r() * 30; } // a few taller blocks
    if (r() < 0.1) { x += w + r() * 80; continue; } // gaps: parks, harbour mouths
    list.push([x + w / 2, z0 - 10 - r() * 220, w, 10 + r() * 24, h]);
    x += w + r() * 4;
  }
  const geo = new THREE.BoxGeometry(1, 1, 1); geo.translate(0, 0.5, 0);
  const mat = keep(withSkyBehind(air(new THREE.MeshStandardMaterial({ color: 0x55524f, roughness: 0.9, metalness: 0, envMapIntensity: 0.5 }), "shore")));
  const blocks = new THREE.InstancedMesh(geo, mat, list.length);
  const m = new THREE.Matrix4(); const q = new THREE.Quaternion(); const p = new THREE.Vector3(); const s = new THREE.Vector3();
  const c = new THREE.Color();
  list.forEach(([x, z, w, d, h], i) => {
    blocks.setMatrixAt(i, m.compose(p.set(x, -0.6, z), q, s.set(w, h, d)));
    blocks.setColorAt(i, c.setHSL(0.07 + r() * 0.05, 0.06 + r() * 0.08, 0.3 + r() * 0.25));
  });
  blocks.computeBoundingSphere();
  site.add(blocks);
  return { buildings: list.length };
}
/* The environment ---- */
export function hideStreet(site) {
  const held = new Map(), lights = (o) => o.getObjectByProperty("isLight", true);
  let room = null;
  function cover() {
    if (!room) { return; }
    for (const o of site.children) {
      if (o === room || held.has(o) || lights(o)) { continue; }
      let want = o.visible;
      Object.defineProperty(o, "visible", { configurable: true, enumerable: true,
        get: () => false, set: (v) => { want = Boolean(v); } });
      held.set(o, () => { delete o.visible; o.visible = want; });
    }
  }
  return {
    cover,
    set(next) {
      room = next;
      for (const [o, restore] of held) {
        if (!room || o === room) { restore(); held.delete(o); }
      }
      cover();
    },
  };
}
export function createEnvironment({ stage, assets, site, M, plazaR, awayDir, rightDir, flat, keep,
  disposed, bakeHidden = [], figures = [], waterfrontProps, vegetation, twin = null }) {
  const { scene, renderer, camera } = stage;
  const culler = createCuller(camera); // copies of plants, lamps and benches out of view are not drawn
  const tierAtLoad = stage.detail || "high";
  stage.holdTier(true); // until everything is in
  // loading (real-grow.js): the town and the plants are made in workers, and nothing is drawn before its
  // pictures and shaders are ready, so the page never waits for either
  const grower = createGrower();
  const arrivals = createArrivals({ renderer, scene, camera, compact: stage.compact, target: () => post.sceneRT, gone: disposed });
  const lut = gradeLut(grower, twin ? { contrast: 0.08, warm: 0.35 } : {}); keep(lut.texture); // (a real place: hardly graded, as a camera shows it)
  const townGrown = twin ? Promise.resolve({ treeSpots: [] }) : grower.run("town", { plazaR, quayZ: -(plazaR + 4), quality: tierAtLoad, seed: 1 });
  const carsGrown = grower.run("cars")
    .catch((e) => { console.warn("real skin: no cars", e && e.message); return null; });
  const driversReady = loadDrivers(assets, figures)
    .then((got) => { if (got) { keep(got.map); } return got; })
    .catch((e) => { console.warn("real skin: no drivers", e && e.message); return null; });
  const parts = [];
  const add = (o) => { scene.add(o); parts.push(o); return o; };
  // a real place (real-twin.js, only with ?twin=<site>): its chunks, ground and trees in place of the
  // procedural plaza, quay, water, town and far shore, and the sun where it really stands now
  const local = Boolean(twin?.pack);
  const season = twin?.edition?.createSeason({ site, stage, M, keep, plazaR, bakeHidden });
  const air = season ? (mat, key) => withAir(mat, key, season) : undefined;
  const place = twin ? twin.create({ twin, compact: stage.compact, site, renderer, keep, bakeHidden, arrivals, season,
    air: local ? undefined : air || withAir, stone: () => stone, toneExposure: EXPOSURE }) : null;
  // the procedural ground: in the site, or held back for the twin (its paving put back if the pack cannot load)
  const land = place ? new THREE.Group() : site;

  /* light: a low warm sun over the water (the people backlit), the sky's own light for the rest */
  renderer.shadowMap.enabled = true;
  // soft through the shadow radius; the removed soft type compiled plain samplers that the
  // compare-mode depth map then failed (dropped draws)
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.toneMapping = THREE.NeutralToneMapping; // near identity in the mid-tones: the photographed backdrop keeps its own look
  renderer.toneMappingExposure = EXPOSURE;
  const sunDir = awayDir.clone().multiplyScalar(0.95).addScaledVector(rightDir, -0.22).normalize();
  sunDir.multiplyScalar(Math.cos(SUN_MIN_ELEVATION)).setY(Math.sin(SUN_MIN_ELEVATION)).normalize();
  // the sun: cascaded soft shadows fitted to the view (two cascades out to 160 m), shining from the
  // panorama's own sun; the rest is the sky, what the stone bounces (the probe grid) and the even light below
  const sun = new SunLight(0xffb070, 2.7);
  const span = plazaR * M * 1.08;
  sun.position.copy(sunDir);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.camera.far = 160 * M;
  sun.shadow.bias = -0.0002;
  sun.shadow.normalBias = 0.02 * M;
  sun.shadow.radius = local ? 1.1 : 2.6;
  const sunShadows = createSunShadows(sun, camera, (plazaR + 30) * M); // each cascade drawn only as often as it needs
  add(sun);
  const fill = local || season ? new THREE.HemisphereLight(0xc3ddff, 0xffddbd, 0) : null;
  if (fill) { add(fill); }
  // Winter's sky and snow already supply the scene's even light.
  if (!season) {
    const even = new THREE.AmbientLight(0xffffff, EVEN_LIGHT);
    add(even); bakeHidden.push(even);
  }
  // the twin's sun: its real place in the sky for the site and the clock, its colour and strength
  // there (the site frame turned into the world: the root only scales); its sky: the panorama's light
  // and the backdrop set to the twin's one exposure model (real-twin.js), each by its own measured
  // horizontal irradiance, so the probe grid (which captures the backdrop) and the lightmaps hold
  // the same sky; the fog and the haze follow the backdrop
  const twinDir = new THREE.Vector3();
  let twinSky = 0; // the sky's horizontal irradiance in the scene's units
  let baseSunIntensity = sun.intensity;
  let hallEnclosure = 0;
  const skyOwn = { hdr: 0, plate: 0 }; // the panorama's and the backdrop's own (at intensity 1), once read
  const day = place ? place.createDaySky({ rotation: SKY_BEHIND.uSkyRot, local }) : null; // the computed sky that takes over by day
  if (season) { season.overcast(day.dome); }
  let sunU = 0.5; let panorama = null; // the photographed panorama's own sun (0..1 across), and the panorama
  // While somebody is in a room of its own (real-shop.js) the room's light falls on the people, and
  // nothing of the street is drawn. hall: { room, toward, color, sun, envMap, gain,
  // open: times the outdoor exposure }; null: outdoors
  let hall = null, cut = false;
  const street = hideStreet(site);
  function indoors(light) {
    hall = light; cut = true;
    twinLight();
    street.set(hall?.room ?? null); // (a light that leaves the scene would compile every material again)
  }
  const dayFog = new THREE.Color(); const lensEdge = stage.lens.uniforms.uVignette.value; // the stage lens's own
  function twinLight() {
    place.sunSite(twinDir).applyQuaternion(site.quaternion);
    const lit = place.light();
    if (hall) {
      sun.color.set(hall.color); sun.intensity = hall.sun; aimSun(hall.toward);
      renderer.toneMappingExposure = EXPOSURE * hall.open;
      if (fill) { fill.intensity = 0; }
      scene.environment = hall.envMap; scene.environmentIntensity = hall.gain;
      return;
    }
    renderer.toneMappingExposure = EXPOSURE;
    sun.color.setRGB(lit.color[0], lit.color[1], lit.color[2]);
    baseSunIntensity = season ? season.illumination(lit, fill) : lit.intensity;
    sun.intensity = baseSunIntensity * (1 - 0.96 * hallEnclosure);
    twinSky = lit.sky;
    if (twinDir.distanceToSquared(sunDir) > 1e-10) { aimSun(twinDir); }
    day.toward(sunDir);
    fleet.night(lit.night);
    twinSkyLight();
  }
  function twinSkyLight() {
    if (!place || hall) { return; }
    const w = day.update(place.light(), sunU);
    if (w > 0.5) { // the day's sky as light and reflections: its panorama holds a horizontal irradiance of 1
      if (scene.environment !== day.texture) { scene.environment = day.texture; }
      scene.environmentIntensity = twinSky;
    } else if (panorama && skyOwn.hdr > 0) {
      scene.environment = panorama; scene.environmentIntensity = twinSky / skyOwn.hdr;
    }
    if (skyOwn.plate > 0 && scene.background && scene.background.isTexture) {
      const gain = twinSky / skyOwn.plate;
      scene.backgroundIntensity = gain;
      SKY_BEHIND.uSkyGain.value = gain;
    }
    // the air: the evening's or the night's haze, the day's own horizon instead as it takes over
    dayFog.setRGB(day.horizon[0], day.horizon[1], day.horizon[2]).multiplyScalar(twinSky * place.DAY_SKY.shown);
    fog.color.copy(day.air).lerp(dayFog, w);
    season?.light(place.light(), fog);
    if (fill) {
      if (!season) { fill.intensity = 0.42 * w; }
      fog.color.lerp(new THREE.Color(0xb3c8df), 0.72 * w);
    }
    haze.material.uniforms.uDay.value = w;
    // the look's dark corners are for a lit stage: a real place at any hour keeps a hint of them, by day none; the lens's colour
    // fringes blur a photographed wall
    post.uniforms.uShade.value = 0.45 - 0.2 * w; post.uniforms.uLens.value.x = lensEdge * (0.36 - 0.30 * w); post.uniforms.uLens.value.z = 0;
    haze.material.uniforms.uTop.value.copy(fog.color);
    AERIAL.uGlow.value.copy(EVENING_GLOW).multiplyScalar(0.7 * twinSky).lerp(dayFog.multiplyScalar(0.3), w);
  }
  let psiSky = null; // the panorama's own sun azimuth, once it is read
  function aimSun(dir) {
    sunDir.copy(dir);
    sun.position.copy(sunDir);
    AERIAL.uSunW.value.copy(sunDir);
    if (psiSky === null) { return; }
    skyYaw = psiSky - Math.atan2(sunDir.z, sunDir.x);
    scene.environmentRotation.set(0, skyYaw, 0);
    scene.backgroundRotation.set(0, skyYaw, 0);
    SKY_BEHIND.uSkyRot.value.setFromMatrix4(new THREE.Matrix4().makeRotationY(-skyYaw));
  }
  AERIAL.uGlow.value.copy(EVENING_GLOW);
  AERIAL.uSunW.value.copy(sunDir);
  const fogColor = new THREE.Color(0xd8b28e);
  const fog = new THREE.Fog(fogColor, 60 * M, 2000 * M);
  renderer.setClearColor(new THREE.Color(0xb59a7c), 1); // the air, until the place is in
  scene.fog = fog;
  scene.background = new THREE.Color(0xd8b590);
  scene.backgroundIntensity = 1;

  // the sky: light and reflections from the high dynamic range panorama, turned so its sun sits
  // where the sun light comes from; the backdrop from its tone-mapped photograph (sRGB, so the
  // renderer leaves it untouched by the tone curve but for the exposure)
  let skyYaw = 0;
  let skyPlate = null;
  let skyFile = null;
  let skyLoad = Promise.resolve();
  // the twin: the backdrop photograph's own horizontal irradiance (linear, at intensity 1) without its
  // sun, at (u, v) across and down, read small
  function plateIrradiance(image, u, v) {
    try {
      const W = 256; const H = 128;
      const c = canvas(W, H); const g = c.getContext("2d", { willReadFrequently: true });
      g.drawImage(image, 0, 0, W, H);
      const px = g.getImageData(0, 0, W, H / 2).data;
      const rgb = new Float32Array(W * H * 3); // the lower half stays dark: it is never counted
      const lin = (x) => { const s = x / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
      for (let i = 0; i < W * (H / 2); i++) { rgb[i * 3] = lin(px[i * 4]); rgb[i * 3 + 1] = lin(px[i * 4 + 1]); rgb[i * 3 + 2] = lin(px[i * 4 + 2]); }
      place.removeSun(rgb, W, H, 3, u, v, 14); // its photographed sun and the glow round it, as the panorama's
      return place.equirectIrradiance(rgb, W, H, 3);
    } catch (e) { return 0; } // a tainted or missing image: the look's own gain stays
  }
  let sunV = 0.5; // the photographed sun's height in the panorama (0..1 down)
  function setSkyTier(tier) {
    const maxTex = renderer.capabilities.maxTextureSize || 4096;
    const file = tier !== "low" && tierAtLoad === "high" && maxTex >= 4096 ? SKY.plate : SKY.plateSmall;
    if (file === skyFile) { return skyLoad; }
    skyFile = file;
    skyLoad = assets.texture(file).then((plate) => plate || assets.texture(SKY.plateSmall)).then(async (plate) => {
      if (plate) { plate.mapping = THREE.EquirectangularReflectionMapping; await arrivals.picture(plate, 2); }
      if (disposed() || skyFile !== file || !plate || plate === skyPlate) { return; }
      const old = skyPlate;
      skyPlate = plate;
      plate.mapping = THREE.EquirectangularReflectionMapping;
      scene.background = plate;
      scene.backgroundIntensity = 1.0 / EXPOSURE;
      SKY_BEHIND.uSky.value = plate; // the far shore's silhouettes take the sky behind them
      SKY_BEHIND.uSkyGain.value = 1.0 / EXPOSURE;
      SKY_BEHIND.uSkyOn.value = 1;
      if (old) { old.dispose(); } // release its GPU texture and the renderer's derived cubemap
      await arrivals.work(() => horizonFog(plate.image, skyYaw), 2);
      if (place && !disposed()) {
        await arrivals.work(() => { skyOwn.plate = plateIrradiance(plate.image, sunU, sunV); twinSkyLight(); }, 2);
      }
    });
    return skyLoad;
  }
  const skyReady = assets.hdr(SKY.hdr).then(async (hdr) => {
    if (!hdr || disposed()) { return; }
    hdr.mapping = THREE.EquirectangularReflectionMapping;
    let img = hdr.image;
    let best = -1; let bu = 0.5; let bv = 0.5;
    if (img && img.data && img.width) {
      const half = img.data instanceof Uint16Array;
      const read = (i) => (half ? THREE.DataUtils.fromHalfFloat(img.data[i]) : img.data[i]);
      const ch = img.data.length / (img.width * img.height);
      for (let y = 0; y < img.height / 2; y += 2) {
        for (let x = 0; x < img.width; x += 2) {
          const i = (y * img.width + x) * ch;
          const l = read(i) + read(i + 1) + read(i + 2);
          if (l > best) { best = l; bu = x / img.width; bv = y / img.height; }
        }
      }
    }
    // the sun's height in the panorama, never below a low afternoon sun (long but readable shadows);
    // the twin keeps the real sun and only turns the panorama's sun to its bearing
    if (!place) {
      const elev = Math.max(SUN_MIN_ELEVATION, (0.5 - bv) * Math.PI);
      const flatDir = sunDir.clone().setY(0).normalize();
      sunDir.copy(flatDir).multiplyScalar(Math.cos(elev)).setY(Math.sin(elev)).normalize();
      sun.position.copy(sunDir);
      AERIAL.uSunW.value.copy(sunDir);
    }
    psiSky = (bu - 0.5) * Math.PI * 2;
    const psiWorld = Math.atan2(sunDir.z, sunDir.x);
    skyYaw = psiSky - psiWorld; // the renderer turns a panorama the other way round (its left-handed cube frame)
    scene.environmentRotation.set(0, skyYaw, 0);
    scene.backgroundRotation.set(0, skyYaw, 0);
    if (stage.compact && img?.data && img.width > 512) {
      // Find the sun at full resolution, then meter the smaller sky without expanding the original to floats.
      const stride = Math.ceil(img.width / 512);
      const width = Math.floor(img.width / stride), height = Math.floor(img.height / stride);
      const data = new img.data.constructor(width * height * 4);
      for (let y = 0; y < height; y++) {
        for (let x = 0; x < width; x++) {
          const i = (y * img.width + x) * stride * 4;
          data.set(img.data.subarray(i, i + 4), (y * width + x) * 4);
        }
      }
      img = hdr.image = { data, width, height };
      hdr.needsUpdate = true;
    }
    // the twin: the panorama's own sun disc out (the realtime sun stands for it), its sky measured
    if (place && img && img.data && img.width && best > 0) {
      const half = img.data instanceof Uint16Array;
      const ch = img.data.length / (img.width * img.height);
      const rgb = half ? Float32Array.from(img.data, (h) => THREE.DataUtils.fromHalfFloat(h)) : img.data;
      if (place.removeSun(rgb, img.width, img.height, ch, bu, bv, 8) > 0) {
        if (half) { for (let i = 0; i < rgb.length; i++) { img.data[i] = THREE.DataUtils.toHalfFloat(rgb[i]); } }
        hdr.needsUpdate = true;
      }
      skyOwn.hdr = place.equirectIrradiance(rgb, img.width, img.height, ch);
    }
    scene.environment = hdr;
    scene.environmentIntensity = 0.85;
    keep(hdr);
    SKY_BEHIND.uSkyRot.value.setFromMatrix4(new THREE.Matrix4().makeRotationY(-skyYaw));
    if (place) { panorama = hdr; sunU = bu; sunV = bv; twinSkyLight(); } // the day's sky does not wait for the backdrop
    await setSkyTier(stage.quality.name);
    if (!skyPlate && !disposed()) { scene.background = hdr; scene.backgroundIntensity = 0.9; if (place) { skyOwn.plate = skyOwn.hdr; twinSkyLight(); } }
  });
  // the inland horizon: the photograph's own land side (the photographer's quay and its buildings) would
  // loom over the town, so inland a haze dome takes its place: the fog's colour at the horizon (where
  // the fogged town ends in it), rising into the photograph's own inland sky colour and fading out above
  // half height into the photograph's sky; over the water the photograph shows untouched
  const HAZE_R = 3880; // world units: just inside the camera's far plane
  const haze = new THREE.Mesh(new THREE.SphereGeometry(HAZE_R, 48, 24), new THREE.ShaderMaterial({
    uniforms: { uFog: { value: fog.color }, uDay: { value: 0 }, uOwn: { value: day ? 1 : 0 }, uTop: { value: new THREE.Color(0xb9a9a2) }, uWater: { value: new THREE.Vector2(awayDir.x, awayDir.z).normalize() }, ...AERIAL },
    vertexShader: "varying vec3 vDir; void main() { vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `
      uniform vec3 uFog; uniform float uDay; uniform float uOwn; uniform vec3 uTop; uniform vec2 uWater; uniform vec3 uSunW; uniform vec3 uGlow; varying vec3 vDir;
      ${AERIAL_GLSL}
      void main() {
        vec3 d = normalize(vDir);
        float e = asin(clamp(d.y, -1.0, 1.0));
        float c = dot(normalize(d.xz + vec2(1e-6)), uWater);
        float land = 1.0 - smoothstep(0.26, 0.64, c);
        float a = land * (1.0 - smoothstep(0.85, 1.1, e)) * (1.0 - uDay); // a computed day's sky has its own haze
        a *= 1.0 - uOwn * smoothstep(0.0, 0.10, e); // nor has a real place's own evening sky any need of it (createDaySky), but at the horizon
        gl_FragColor = vec4(mix(aerialColour(uFog, d), uTop, smoothstep(0.0, 0.8, max(e, 0.0))), a);
      }`,
    side: THREE.BackSide, transparent: true, depthWrite: false, fog: false,
  }));
  haze.frustumCulled = false;
  haze.renderOrder = -1;
  add(haze);
  if (day) { day.dome.scale.setScalar(HAZE_R); haze.add(day.dome); } // goes round with the haze dome
  // the fog takes the horizon's colour behind the water, so the far water meets the photographed horizon
  function horizonFog(image, yaw) {
    try {
      const W = 256; const H = 128;
      const c = canvas(W, H); const g = c.getContext("2d", { willReadFrequently: true });
      g.drawImage(image, 0, 0, W, H);
      const data = g.getImageData(0, H / 2 - 3, W, 2).data;
      // the azimuth straight across the water in the panorama
      const psi = Math.atan2(awayDir.z, awayDir.x) + yaw;
      let r = 0; let gg = 0; let b = 0; let n = 0;
      for (let x = 0; x < W; x++) {
        const u = x / W; const a = (u - 0.5) * Math.PI * 2;
        let d = a - psi; d = Math.atan2(Math.sin(d), Math.cos(d));
        if (Math.abs(d) > 1.0) { continue; } // a wide arc: the sun's own glow is the aerial colour's job
        for (let row = 0; row < 2; row++) { const i = (row * W + x) * 4; r += data[i]; gg += data[i + 1]; b += data[i + 2]; n += 1; }
      }
      if (n) { fog.color.setRGB(r / n / 255, gg / n / 255, b / n / 255, THREE.SRGBColorSpace).multiplyScalar(1 / EXPOSURE); }
      // the inland sky at sixty degrees up: the colour the haze dome rises into
      const top = g.getImageData(0, Math.round(H * (0.5 - 60 / 180)), W, 1).data;
      r = 0; gg = 0; b = 0; n = 0;
      for (let x = 0; x < W; x++) {
        const a = (x / W - 0.5) * Math.PI * 2;
        let d = a - psi - Math.PI; d = Math.atan2(Math.sin(d), Math.cos(d));
        if (Math.abs(d) > 0.6) { continue; }
        const i = x * 4; r += top[i]; gg += top[i + 1]; b += top[i + 2]; n += 1;
      }
      if (n) { haze.material.uniforms.uTop.value.setRGB(r / n / 255, gg / n / 255, b / n / 255, THREE.SRGBColorSpace).multiplyScalar(1 / EXPOSURE); }
    } catch (e) { /* a tainted or missing image: the plain warm fog stays */ }
  }

  /* ground: stone paving with wear on the plaza, grass round it, the quay and the water beyond */
  const paving = keep(assets.material("cobblestone_square", { repeat: (plazaR * 2) / 2.4, rough: 1, normal: 1.1 }));
  const wear = keep(wearTexture(19));
  paving.onBeforeCompile = (sh) => {
    sh.uniforms.uWear = { value: wear };
    sh.uniforms.uWearScale = { value: 1 / (plazaR * 2) };
    sh.vertexShader = sh.vertexShader.replace("#include <common>", "#include <common>\nvarying vec2 vWorldUv; uniform float uWearScale;")
      .replace("#include <worldpos_vertex>", "#include <worldpos_vertex>\nvWorldUv = (modelMatrix * vec4(transformed, 1.0)).xz * uWearScale;");
    sh.fragmentShader = sh.fragmentShader.replace("#include <common>", "#include <common>\nvarying vec2 vWorldUv; uniform sampler2D uWear;")
      .replace("#include <map_fragment>", `#include <map_fragment>
        // break the tile: a second, larger and shifted lay of the same stones in broad patches
        float qmMacro = smoothstep(0.78, 0.97, texture2D(uWear, vWorldUv * 0.41 + 0.13).r);
        float qmSwap = smoothstep(0.45, 0.62, texture2D(uWear, vWorldUv * 0.23 + 0.71).g);
        vec4 qmAlt = texture2D(map, vMapUv * 1.31 + vec2(0.37, 0.21));
        diffuseColor.rgb = mix(diffuseColor.rgb, diffuseColor.rgb / max(sampledDiffuseColor.rgb, vec3(1e-3)) * qmAlt.rgb, qmSwap * 0.85);
        // wear (darker where people walk) and warm and cool stone patches
        float qmWear = texture2D(uWear, vWorldUv * 1.7).r * texture2D(uWear, vWorldUv * 6.1 + 0.37).r;
        diffuseColor.rgb *= qmWear * 1.12;
        diffuseColor.rgb *= mix(vec3(0.9, 0.92, 0.95), vec3(1.07, 1.02, 0.94), qmMacro);`)
      .replace("#include <roughnessmap_fragment>", "#include <roughnessmap_fragment>\nroughnessFactor *= mix(0.72, 1.0, smoothstep(0.55, 0.95, qmWear));");
  };
  paving.customProgramCacheKey = () => "real-paving";
  const plaza = new THREE.Mesh(new THREE.CircleGeometry(plazaR, 120), paving);
  plaza.rotation.x = -Math.PI / 2;
  plaza.receiveShadow = true;
  land.add(plaza);
  const grass = keep(withAir(assets.material("leafy_grass", { repeat: 60, color: 0xb7c49a }), "grass"));
  // a border of large granite slabs inside the edge, then a cut granite kerb with a chamfered top
  {
    const inner = plazaR - 1.25; const n = 4 * Math.round((2 * Math.PI * plazaR) / 4.4); // slabs about 1.1 m long, whole textures round the ring
    const geo = new THREE.RingGeometry(inner, plazaR, n * 2, 1);
    const pos = geo.attributes.position; const uv = geo.attributes.uv;
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i); const y = pos.getY(i);
      const r = Math.hypot(x, y); const t = (i % (n * 2 + 1)) / (n * 2); // along the ring by vertex order: no seam
      uv.setXY(i, t * n / 4, (r - inner) / (plazaR - inner));
    }
    const slab = keep(slabTexture(23)); slab.wrapS = THREE.RepeatWrapping;
    const mat = keep(new THREE.MeshStandardMaterial({ map: slab, roughness: 0.78, metalness: 0, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 }));
    const ring = new THREE.Mesh(geo, mat);
    ring.rotation.x = -Math.PI / 2; ring.position.y = 0.004; ring.receiveShadow = true;
    land.add(ring);
  }
  const kerbMat = keep(assets.material("brushed_concrete", { repeat: 1, color: 0xcfc6b8 }));
  kerbMat.map.repeat.set(160, 1); kerbMat.normalMap.repeat.set(160, 1); kerbMat.roughnessMap.repeat.set(160, 1);
  const kerbProfile = [[plazaR - 0.02, -0.03], [plazaR - 0.02, 0.1], [plazaR + 0.02, 0.135], [plazaR + 0.2, 0.135], [plazaR + 0.24, 0.1], [plazaR + 0.24, -0.05]]
    .map(([x, y]) => new THREE.Vector2(x, y));
  const kerb = new THREE.Mesh(new THREE.LatheGeometry(kerbProfile, 240), kerbMat);
  kerb.receiveShadow = true; kerb.castShadow = true;
  land.add(kerb);
  // the waterfront: the paving runs to a low quay edge, then open water to the photographed far shore
  const quayZ = -(plazaR + 4);
  const WATER_Y = -0.55;
  const zc = quayZ + 7.4; // the quay deck's back edge: the waterfront street starts here
  const parkX = 22 * Math.ceil((plazaR + 22) / 22) - 6; // the park's half width: streets on both sides fall on the grid
  const parkZ = zc + BLOCK * Math.ceil((plazaR + 10 - zc) / BLOCK); // its far edge, a street beyond it
  const CITY_X = 1800; // metres of town to each side and inland, past the haze
  let cityCount = null;
  // a park of grass round the plaza on the land side (never over the water), the town round the park:
  // the region between the quay deck's back edge, the park's rectangle and the plaza's near arc
  {
    const xc = Math.sqrt(Math.max(0, plazaR * plazaR - zc * zc));
    const shape = new THREE.Shape();
    shape.moveTo(-parkX, -zc); shape.lineTo(-xc, -zc);
    const a0 = Math.atan2(zc, -xc); const a1 = Math.atan2(zc, xc);
    const sweep = a1 - a0 - Math.PI * 2; // the long way round: the near side of the plaza
    for (let i = 0; i <= 96; i++) { const a = a0 + (sweep * i) / 96; shape.lineTo(Math.cos(a) * plazaR, -Math.sin(a) * plazaR); }
    shape.lineTo(parkX, -zc); shape.lineTo(parkX, -parkZ); shape.lineTo(-parkX, -parkZ); shape.lineTo(-parkX, -zc);
    const lawnGeo = new THREE.ShapeGeometry(shape, 1);
    const uv = lawnGeo.attributes.uv;
    for (let i = 0; i < uv.count; i++) { uv.setXY(i, uv.getX(i) / 6, uv.getY(i) / 6); }
    grass.map.repeat.set(1, 1); grass.normalMap.repeat.set(1, 1); grass.roughnessMap.repeat.set(1, 1);
    const lawn = new THREE.Mesh(lawnGeo, grass);
    lawn.rotation.x = -Math.PI / 2; lawn.position.y = -0.02; lawn.receiveShadow = true;
    land.add(lawn);
  }
  const quayDeck = new THREE.Mesh(new THREE.PlaneGeometry(2 * CITY_X + 400, 10), keep(withAir(assets.material("cobblestone_square", { repeat: 1, rough: 1 }), "quay")));
  { const n = (2 * CITY_X + 400) / 2.6; [quayDeck.material.map, quayDeck.material.normalMap, quayDeck.material.roughnessMap].forEach((t) => t.repeat.set(n, 4)); }
  quayDeck.rotation.x = -Math.PI / 2; quayDeck.position.set(0, -0.01, quayZ + 2.5); quayDeck.receiveShadow = true;
  land.add(quayDeck);
  const wallMat = keep(withAir(assets.material("brushed_concrete", { repeat: 1, color: 0xcfc3b2 }), "wall"));
  wallMat.map.repeat.set((2 * CITY_X + 400) / 3.5, 1);
  const wall = new THREE.Mesh(new THREE.BoxGeometry(2 * CITY_X + 400, 1.2, 0.7), wallMat);
  wall.position.set(0, -0.6, quayZ - 2.2); wall.receiveShadow = true; // its top meets the quay, its foot in the water
  land.add(wall);
  // a capping stone along the quay edge
  const cap = new THREE.Mesh(new THREE.BoxGeometry(2 * CITY_X + 400, 0.14, 0.9), keep(withAir(assets.material("brushed_concrete", { repeat: 1, color: 0xe6dccb }), "cap")));
  cap.material.map.repeat.set((2 * CITY_X + 400) / 3, 1);
  cap.position.set(0, 0.05, quayZ - 2.1); cap.receiveShadow = true; cap.castShadow = true;
  land.add(cap);
  // railing: slim dark posts (one instanced draw) and two rails
  const metal = keep(new THREE.MeshStandardMaterial({ color: 0x2b2d30, roughness: 0.45, metalness: 0.85 }));
  const rails = new THREE.Group();
  const rail = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 160, 8), metal);
  rail.rotation.z = Math.PI / 2; rail.position.set(0, 1.05, quayZ - 2.0); rail.castShadow = true;
  rails.add(rail);
  const rail2 = rail.clone(); rail2.position.y = 0.55; rails.add(rail2);
  const postGeo = new THREE.CylinderGeometry(0.035, 0.035, 1.1, 8);
  const posts = new THREE.InstancedMesh(postGeo, metal, 67);
  const m4 = new THREE.Matrix4();
  for (let i = 0; i < 67; i++) { m4.makeTranslation(-80 + i * 2.4, 0.6, quayZ - 2.0); posts.setMatrixAt(i, m4); }
  posts.castShadow = true; posts.computeBoundingSphere();
  rails.add(posts);
  land.add(rails);
  // water: two layers of small waves (a broad sheen and a sharp clear coat) that mirror the sky and
  // carry the sun's path of light toward the viewer
  const wn = keep(waterNormals(grower, 7, 56, 1.0));
  const wn2 = keep(waterNormals(grower, 23, 40, 1.4));
  wn.repeat.set(700 * 3, 380 * 2); wn2.repeat.set(1930 * 3, 1010 * 2); // the same wave size over a wider, deeper sheet
  wn.center.set(0.5, 0.5); wn2.center.set(0.5, 0.5); wn.rotation = 0.35; wn2.rotation = -0.9; // crossing at odd angles: no visible grid
  const waterMat = keep(new THREE.MeshPhysicalMaterial({
    color: 0x10272e, roughness: 0.08, metalness: 0, normalMap: wn, normalScale: new THREE.Vector2(0.22, 0.14),
    clearcoat: 1, clearcoatRoughness: 0.02, clearcoatNormalMap: wn2, clearcoatNormalScale: new THREE.Vector2(0.12, 0.12),
    envMapIntensity: 1.0, ior: 1.333, specularIntensity: 0.6,
  }));
  // the sun's own glint is in the reflected sky already: the direct light's mirror highlight is capped so
  // it never blooms into a glare over the plaza
  // the planar reflection (the quay, the lamps, the trees and the people mirrored in the water, rendered
  // each frame from a camera mirrored under the water line) takes over from the panorama's reflection
  // as the view grazes the surface (Fresnel), rippled by the same small waves
  const mirror = {
    target: keep(new THREE.WebGLRenderTarget(2, 2, { type: THREE.HalfFloatType })),
    matrix: new THREE.Matrix4(), on: 0, tick: Infinity, visible: false,
    last: new THREE.Matrix4(), lens: new THREE.Matrix4(),
  };
  mirror.target.texture.colorSpace = THREE.LinearSRGBColorSpace;
  waterMat.onBeforeCompile = (sh) => {
    sh.uniforms.uMirror = { value: mirror.target.texture };
    sh.uniforms.uMirrorMatrix = { value: mirror.matrix };
    sh.uniforms.uMirrorOn = { get value() { return mirror.on; } };
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", "#include <common>\nuniform mat4 uMirrorMatrix; varying vec4 vMirrorUv;")
      .replace("#include <fog_vertex>", "#include <fog_vertex>\nvMirrorUv = uMirrorMatrix * modelMatrix * vec4(transformed, 1.0);");
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", "#include <common>\nuniform sampler2D uMirror; uniform float uMirrorOn; varying vec4 vMirrorUv;")
      .replace("#include <opaque_fragment>", `
        if (uMirrorOn > 0.5) {
          vec4 mUv = vMirrorUv;
          mUv.xy += normal.xy * 0.035 * mUv.w; // ripples bend the mirror image
          vec3 mirrored = texture2DProj(uMirror, mUv).rgb;
          float cosV = saturate(dot(normal, geometryViewDir));
          float fres = 0.02 + 0.98 * pow(1.0 - cosV, 5.0);
          outgoingLight = mix(outgoingLight, mirrored * 0.92 + outgoingLight * 0.08, clamp(fres * 1.15, 0.0, 0.95));
        }
        outgoingLight = min(outgoingLight, vec3(2.0));
        #include <opaque_fragment>`);
  };
  waterMat.customProgramCacheKey = () => "real-water";
  withAir(waterMat, "water");
  const water = new THREE.Mesh(new THREE.PlaneGeometry(12600, 4400), waterMat); // wider than the town, deeper than the haze
  water.rotation.x = -Math.PI / 2; water.position.set(0, WATER_Y, quayZ - 2.5 - 2200);
  land.add(water);
  // the mirror camera: the view reflected in the water plane, its near plane bent onto the water
  // (an oblique projection) so nothing under the surface shows; drawn at a third of the scene's size (the
  // ripples bend it anyway), reusing the shadow maps as they are
  const overlays = []; // glass in the air (the memory layer): never mirrored
  const mirrorCam = new THREE.PerspectiveCamera();
  const mPlane = new THREE.Plane(); const mClip = new THREE.Vector4(); const mQ = new THREE.Vector4();
  const mPos = new THREE.Vector3(); const mNormal = new THREE.Vector3(0, 1, 0); const mCam = new THREE.Vector3();
  const mRot = new THREE.Matrix4(); const mLook = new THREE.Vector3(); const mTarget = new THREE.Vector3();
  const mView = new THREE.Vector3(); const mRay = new THREE.Vector3();
  const mBias = new THREE.Matrix4().set(0.5, 0, 0, 0.5, 0, 0.5, 0, 0.5, 0, 0, 0.5, 0.5, 0, 0, 0, 1);
  const unseen = [plaza, quayDeck]; // the ground, seen from below: nothing
  // whether any of the water is in view: rays through the frame that meet its surface past the quay
  function waterInView() {
    mCam.setFromMatrixPosition(camera.matrixWorld); site.worldToLocal(mCam);
    for (let i = 0; i <= 4; i++) {
      for (let j = 0; j <= 24; j++) { // the water may be a thin band under the horizon
        mRay.set(i / 2 - 1, j / 12 - 1, 0.5).unproject(camera); site.worldToLocal(mRay).sub(mCam);
        if (mRay.y >= 0) { continue; }
        if (mCam.z + (mRay.z * (WATER_Y - mCam.y)) / mRay.y < quayZ - 2.5) { return true; }
      }
    }
    return false;
  }
  function renderMirror() {
    const [sw, sh] = [post.sceneRT.width, post.sceneRT.height];
    const w = Math.max(2, Math.round(sw / 3)); const h = Math.max(2, Math.round(sh / 3));
    if (mirror.target.width !== w || mirror.target.height !== h) { mirror.target.setSize(w, h); }
    mCam.setFromMatrixPosition(camera.matrixWorld);
    mPos.set(mCam.x, WATER_Y * M, mCam.z);
    mView.subVectors(mPos, mCam);
    if (mView.dot(mNormal) > 0) { return; } // under the water line: nothing to mirror
    mView.reflect(mNormal).negate().add(mPos);
    mRot.extractRotation(camera.matrixWorld);
    mLook.set(0, 0, -1).applyMatrix4(mRot).add(mCam);
    mTarget.subVectors(mPos, mLook).reflect(mNormal).negate().add(mPos);
    mirrorCam.position.copy(mView);
    mirrorCam.up.set(0, 1, 0).applyMatrix4(mRot).reflect(mNormal);
    mirrorCam.lookAt(mTarget);
    mirrorCam.near = camera.near; mirrorCam.far = camera.far;
    mirrorCam.updateMatrixWorld();
    mirrorCam.projectionMatrix.copy(camera.projectionMatrix);
    // of the trees and lamps only the row along the quay, whose reflections fall on the water in view
    mirrorCam.matrixWorldInverse.copy(mirrorCam.matrixWorld).invert();
    culler.lend(mirrorCam, (m) => m.elements[14] < quayZ + 9);
    mirror.matrix.copy(mBias).multiply(mirrorCam.projectionMatrix).multiply(mirrorCam.matrixWorldInverse);
    mPlane.setFromNormalAndCoplanarPoint(mNormal, mPos).applyMatrix4(mirrorCam.matrixWorldInverse);
    mClip.set(mPlane.normal.x, mPlane.normal.y, mPlane.normal.z, mPlane.constant);
    const e = mirrorCam.projectionMatrix.elements;
    mQ.set((Math.sign(mClip.x) + e[8]) / e[0], (Math.sign(mClip.y) + e[9]) / e[5], -1, (1 + e[10]) / e[14]);
    mClip.multiplyScalar(2 / mClip.dot(mQ));
    e[2] = mClip.x; e[6] = mClip.y; e[10] = mClip.z + 1; e[14] = mClip.w;
    mHidden.length = 0;
    const hide = (o) => { if (o.visible) { o.visible = false; mHidden.push(o); } };
    hide(water); overlays.forEach(hide); unseen.forEach(hide); flock.forEach(hide);
    bakeHidden.forEach(hide); // people stand behind the quay edge: the mirror cannot see them
    const auto = renderer.shadowMap.autoUpdate; renderer.shadowMap.autoUpdate = false;
    const was = renderer.getRenderTarget();
    renderer.setRenderTarget(mirror.target);
    renderer.clear();
    renderer.render(scene, mirrorCam);
    renderer.setRenderTarget(was);
    renderer.shadowMap.autoUpdate = auto;
    mHidden.forEach((o) => { o.visible = true; });
    culler.lend();
  }
  const mHidden = [];

  /* trees, benches, lamps and planters round the edge (never in front of the view) */
  const fixtures = new THREE.Group();
  site.add(fixtures);
  const free = (a) => Math.sin(a) > -0.3 && Math.sin(a) < 0.6; // the sides only: the water open behind, the view open in front
  // the town round the park, generated in code (real-town.js), and trees where it wants them
  let town = null;
  const townHeld = new THREE.Group(); // the town's place in the scene, empty until it is made
  site.add(townHeld);
  bakeHidden.push(townHeld); // far beyond the probe grid: left out of its bake (a million vertices per capture)
  // the trees, shrubs, hedges and planters: grown in code (real-veg.js); the town wants street, park
  // and courtyard trees at its own spots
  const vegTrees = place ? [] : plazaTrees({ plazaR, quayZ, free }); // the twin: the inventory's trees instead
  const vegShrubs = []; const vegPlanters = []; const vegHedges = [];
  // the other side of the water: a far shore of our own inside the haze, left out of the bake like the town
  const shore = new THREE.Group();
  site.add(shore);
  bakeHidden.push(shore);
  const farShore = place ? { buildings: 0 } : buildFarShore({ site: shore, keep, quayZ, distance: Math.min(1300, (HAZE_R / M) * 0.78), air: withAir });
  // street furniture: every copy of one model drawn as one instanced mesh per part
  const props = new Map();
  const extra = new Set();
  function extraProp(name, ...placement) {
    if (!waterfrontProps || place) { return; }
    extra.add(name);
    placeProp(name, ...placement);
  }
  function placeProp(name, x, z, yaw, scale = 1) { if (place) { return; } if (!props.has(name)) { props.set(name, []); } props.get(name).push({ x, z, yaw, scale }); }
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2 + 0.2;
    const d = plazaR - 0.9;
    if (Math.sin(a) > 0.8) { continue; }
    placeProp("painted_wooden_bench", Math.cos(a) * d, Math.sin(a) * d, -a - Math.PI / 2);
    placeProp("street_lamp_01", Math.cos(a + 0.32) * (d + 0.4), Math.sin(a + 0.32) * (d + 0.4), -a);
    // a bin beside every other bench
    if (i % 2 === 0) {
      extraProp("metal_trash_can", Math.cos(a - 0.12) * (d + 0.2),
        Math.sin(a - 0.12) * (d + 0.2), -a);
    }
  }
  for (let i = 0; i < 6; i++) { const a = (i / 6) * Math.PI * 2 + 0.55; vegPlanters.push({ x: Math.cos(a) * (plazaR - 2.1), z: Math.sin(a) * (plazaR - 2.1), yaw: a + Math.PI / 2 }); }
  for (let i = 0; i < 9; i++) { const x = -26 + i * 6.5; placeProp("street_lamp_01", x, quayZ - 1.3, 0); }
  // drains in the paving, a cafe corner and modern seating on the far side, potted plants by the quay
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 + 1.1;
    const d = plazaR * (0.45 + 0.35 * hash01("drain" + i));
    extraProp("water_manhole_cover", Math.cos(a) * d, Math.sin(a) * d, a);
  }
  for (let i = 0; i < 3; i++) {
    const x = -plazaR * 0.55 + i * 2.6;
    extraProp("outdoor_table_chair_set_01", x, quayZ + 2.6, 0.3 * i);
  }
  for (let i = 0; i < 2; i++) {
    extraProp("modular_street_seating", plazaR * 0.35 + i * 4.2, quayZ + 2.8, Math.PI);
  }
  for (let i = 0; i < 4; i++) {
    const x = -plazaR + i * (plazaR * 0.6);
    extraProp("potted_plant_02", x + 1.2, quayZ - 1.0, i);
  }
  extraProp("CoffeeCart_01", -plazaR * 0.55 - 2.4, quayZ + 3.4, 0.4);
  extraProp("utility_box_02", plazaR * 1.02, quayZ + 4.2, -Math.PI / 2);
  // low shrubs between the trees at the sides
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2 + 0.13;
    if (!free(a)) { continue; }
    const d = plazaR + 0.9 + hash01("shrub" + i) * 1.2;
    vegShrubs.push({ x: Math.cos(a) * d, z: Math.sin(a) * d, yaw: a * 3.1, scale: 0.9 + hash01("s" + i) * 0.4 });
  }
  // hedges along the park's two sides, a gap for a path in each
  for (const sx of [-1, 1]) {
    const x = sx * (parkX - 1.4); const zm = (zc + parkZ) / 2;
    vegHedges.push({ x0: x, z0: zc + 2.5, x1: x, z1: zm - 2.5 }, { x0: x, z0: zm + 2.5, x1: x, z1: parkZ - 2.5 });
  }
  const walkEye = new THREE.Vector2(0, 1 / M);
  const veg = (place ? place.grow : vegetation)({
    walkEye,
    renderer, camera, parent: site, scene, sun, quality: tierAtLoad, keep, culler,
    grower, arrivals, seed: 7, onTree: (...args) => city.grow(...args),
    onSolid: mesh => city.stonework.mesh(mesh),
  });
  const townReady = townGrown.then(async (kit) => {
    if (place || disposed()) { return; }
    town = createTown({ site: townHeld, plazaR, quayZ, sunDir, renderer, quality: tierAtLoad, keep, seed: 1, sliced: true }, kit);
    town.group.visible = false;
    await slices(town.builds.length, 8, (i) => town.builds[i]());
    if (disposed()) { return; }
    cityCount = town.stats();
    const [cars, drivers] = await Promise.all([carsGrown, driversReady]);
    if (disposed()) { return; }
    if (cars) { fleet.build(cars, town.sunlit, drivers); }
    await coreReady;
    await arrivals.bring([town.group, fleet.group]);
    if (!disposed()) { await city.town(kit, town.meshes, slices); }
    if (!disposed()) { await outOfTheHaze([...town.meshes, ...fleet.group.children]); }
  }).catch((e) => { if (city) { city.failed = true; } console.warn("real skin: no town", e && e.message); });
  const vegReady = townGrown.then((kit) => kit.treeSpots, () => []).then(async (spots) => {
    const rr = rng(31); const ROLE = { park: "park", court: "park" };
    for (const t of spots) {
      vegTrees.push({ x: t.x, z: t.z, source: t, role: ROLE[t.kind] || "street",
        scale: (0.72 + 0.3 * rr()) * t.r });
    }
    await plantAll();
  });
  const plantAll = () => (place ? place.trees.then((trees) => (disposed() ? null : veg.plant({ trees, before: () => coreReady, shown: outOfTheHaze }).then(() => arrivals.work(() => (disposed() ? null : place.planted(veg.stand())), 2)))) : veg.plant({
    trees: vegTrees, shrubs: vegShrubs, planters: vegPlanters, hedges: vegHedges,
    lawn: { box: [-parkX, zc, parkX, parkZ], inside: (x, z) => Math.abs(x) < parkX - 0.6 && z > zc + 0.6 && z < parkZ - 0.6 && Math.hypot(x, z) > plazaR + 0.7 },
    before: () => coreReady, shown: outOfTheHaze,
  }));
  const lampsAt = []; // the bulbs, in the plaza's own frame: the only things bright enough to bloom
  const lampGlow = keep(new THREE.MeshBasicMaterial({ color: new THREE.Color(1.0, 0.74, 0.42).multiplyScalar(3.2) }));
  const bulbGeo = new THREE.SphereGeometry(0.09, 12, 8);
  const contactGeo = new THREE.PlaneGeometry(1, 1); contactGeo.rotateX(-Math.PI / 2);
  const contactMat = keep(contactMaterial(0.5));
  // left out of the probe captures: too slight to change the light there, and most of a capture's draws and vertices
  const SLIGHT = /street_lamp|manhole|trash_can|utility_box|connectors|supports|armrests|mugs|_props/; const slight = [];
  const propsReady = Promise.all([...props.entries()].map(async ([name, list]) => {
    const folder = extra.has(name) && waterfrontProps !== "shipped" ? waterfrontProps : SHIPPED;
    const base = await assets.gltf("real-prop-" + name + ".glb", folder);
    if (!base || disposed()) { return; }
    const mine = []; const put = (o) => { o.visible = false; fixtures.add(o); mine.push(o); };
    base.updateMatrixWorld(true);
    const meshes = []; base.traverse((c) => { if (c.isMesh) { meshes.push(c); } });
    const place = new THREE.Matrix4(); const q = new THREE.Quaternion(); const p = new THREE.Vector3(); const s = new THREE.Vector3();
    for (const part of meshes) {
      const im = new THREE.InstancedMesh(part.geometry, part.material, list.length);
      const copies = list.map(it => place.compose(p.set(it.x, 0, it.z),
        q.setFromAxisAngle(UP, it.yaw), s.setScalar(it.scale)).clone().multiply(part.matrixWorld));
      culler.watch(im).set(copies);
      city.stonework.mesh(im, { copies });
      im.castShadow = !/manhole|potted/.test(name); im.receiveShadow = true; im.matrixAutoUpdate = false; // small leafy props cast no shadow: the shadow pass's triangle budget goes to people
      if (/potted/.test(name)) { bakeHidden.push(im); } else if (SLIGHT.test(name + " " + part.material.name)) { slight.push(im); }
      put(im);
    }
    if (!/manhole/.test(name)) { // a soft contact shadow where it meets the ground
      const box = new THREE.Box3().setFromObject(base);
      const c = new THREE.Vector3(); box.getCenter(c); c.y = 0;
      const sx = box.max.x - box.min.x; const sz = box.max.z - box.min.z;
      const blobs = new THREE.InstancedMesh(contactGeo, contactMat, list.length);
      list.forEach((it, i) => {
        const off = c.clone().applyAxisAngle(UP, it.yaw).multiplyScalar(it.scale);
        place.compose(p.set(it.x + off.x, 0.012, it.z + off.z), q.setFromAxisAngle(UP, it.yaw), s.set(sx * 1.2 * it.scale, 1, sz * 1.2 * it.scale));
        blobs.setMatrixAt(i, place);
      });
      blobs.computeBoundingSphere(); blobs.renderOrder = 1;
      bakeHidden.push(blobs);
      put(blobs);
    }
    if (/street_lamp/.test(name)) {
      const box = new THREE.Box3().setFromObject(base);
      const bulbs = new THREE.InstancedMesh(bulbGeo, lampGlow, list.length);
      list.forEach((it, i) => { m4.makeTranslation(it.x, box.max.y - 0.28, it.z); bulbs.setMatrixAt(i, m4); });
      bulbs.computeBoundingSphere();
      put(bulbs);
      lampsAt.push(...list.map((it) => new THREE.Vector3(it.x, box.max.y - 0.28, it.z)));
    }
    await coreReady;
    await arrivals.bring(mine);
  }));
  // a fountain where the plaza is emptiest
  const fountainAt = (() => {
    let best = null; let bestD = -1;
    for (let i = 0; i < 400; i++) {
      const a = hash01("f" + i) * Math.PI * 2; const d = (0.35 + hash01("g" + i) * 0.5) * plazaR;
      const p = new THREE.Vector2(Math.cos(a) * d, Math.sin(a) * d);
      const world = new THREE.Vector3(p.x, 0, p.y).applyAxisAngle(UP, site.rotation.y).multiplyScalar(M);
      let near = Infinity;
      for (const q of flat) { near = Math.min(near, Math.hypot(q.x - world.x, q.y - world.z) / M); }
      if (p.y > plazaR * 0.15) { near *= 0.4; } // keep it off the near side
      if (near > bestD) { bestD = near; best = p; }
    }
    return best || new THREE.Vector2(0, -plazaR * 0.6);
  })();
  const stone = keep(assets.material("brushed_concrete", { repeat: 2, color: 0xcabfae }));
  const fountain = place ? null : makeFountain(stone, wn2);
  if (fountain) {
    fountain.position.set(fountainAt.x, 0, fountainAt.y);
    land.add(fountain);
  }

  // the place itself (the ground, the quay, the water, the sky) comes first, whole: its shaders wait for
  // the panorama, which lights everything
  air?.(stone, "stone");
  const core = [...site.children].filter((o) => o !== townHeld && o !== veg.group && o !== fixtures && !(place && o === place.group));
  [...core, haze].forEach((o) => { o.visible = false; });
  // (the twin: its sky, then its own near chunks; without its pack, the look's own paving)
  const paved = () => { const back = land.children.slice(0, 3); back.forEach((o) => { o.visible = false; site.add(o); }); return arrivals.bring(back, 2); };
  const coreReady = skyReady.then(() => arrivals.bring([...core, haze], 2)).then(() => (place ? place.near.then(() => (place.failed && !disposed() ? paved() : undefined)) : undefined));
  // something large and far appears out of the haze: all of it the colour of the air at first, then clear
  // from near to far, by the fog its meshes are drawn with
  const hazed = new Map(); // mesh → what ends its haze
  let hazeT = 0;
  function outOfTheHaze(meshes) {
    if (stage.reducedMotion) { return Promise.resolve(); }
    const start = performance.now() / 1000;
    meshes.forEach((m) => {
      const before = m.onBeforeRender; const after = m.onAfterRender; const plain = Object.hasOwn(m, "onBeforeRender");
      m.onBeforeRender = (...a) => {
        before.apply(m, a);
        const k = Math.min(1, Math.max(0, (hazeT - start) / HAZE_S)); const s = k * k * (3 - 2 * k);
        fog.near = s * fogAt.near - (1 - s) * 2; fog.far = s * fogAt.far + (1 - s) * 2 * s;
      };
      m.onAfterRender = (...a) => { after.apply(m, a); fog.near = fogAt.near; fog.far = fogAt.far; };
      hazed.set(m, () => { if (plain) { m.onBeforeRender = before; m.onAfterRender = after; } else { delete m.onBeforeRender; delete m.onAfterRender; } });
    });
    return new Promise((resolve) => { hazeEnds.push([start + HAZE_S, meshes, resolve]); });
  }
  const HAZE_S = 1.4; const hazeEnds = []; const fogAt = { near: 1, far: 2 };
  function stepHaze() {
    hazeT = performance.now() / 1000; // the clock, not the frames: a slow page is not kept waiting for it
    for (let i = hazeEnds.length - 1; i >= 0; i--) {
      const [end, meshes, resolve] = hazeEnds[i];
      if (hazeT < end) { continue; }
      meshes.forEach((m) => { hazed.get(m)?.(); hazed.delete(m); });
      hazeEnds.splice(i, 1); resolve();
    }
  }

  /* procedural subjects: a work table, a kiosk, a place, a canopy, a picnic, an object, a signpost */
  const wood = keep(assets.material("brown_planks_05", { repeat: 1 }));
  const plaster = keep(assets.material("grey_plaster", { repeat: 2, color: 0xf0e6d8 }));
  const roof = keep(assets.material("clay_roof_tiles", { repeat: 2 }));
  const darkMetal = metal;
  function box(w, h, d, mat, x = 0, y = 0, z = 0) {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
    m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = true;
    return m;
  }
  // every car in the streets, on the square or under the visitor (real-cars.js); left out of the bake
  // and the water's mirror, like the town they stand in
  const fleet = createFleet({ parent: place ? site : townHeld, camera, air });
  bakeHidden.push(fleet.group);
  const carsReady = !place ? townReady : Promise.all([carsGrown, driversReady, coreReady])
    .then(([kit, drivers]) => {
    if (kit && !disposed()) { fleet.build(kit, null, drivers); return arrivals.bring(fleet.group); }
  });
  const city = place ? mappedCity(site, place, fleet, unitBench, contactMat) : waterfront({
    site, fleet, shade: contactMat, angle: site.rotation.y, props, trees: vegTrees,
    hedges: vegHedges,
    fountain: { x: fountainAt.x, z: fountainAt.y, r: 2.45 }, plazaR, parkX, parkZ, quayZ,
  });
  const bikes = createBikes(place ? site : townHeld, camera, city, contactMat);
  bakeHidden.push(bikes.group);
  // Two reading rooms on opposite lawns. The illuminated book and clock are
  // visible even when the page language changes. No user text goes on a sign.
  if (!place) {
    city.stonework.mesh(fountain);
    city.stonework.mesh(rails);
    const gold = keep(new THREE.MeshStandardMaterial({ color: 0xffcf80, emissive: 0xcd7e38, emissiveIntensity: 0.8 }));
    const glass = keep(new THREE.MeshStandardMaterial({ color: 0x203e44, metalness: 0.3, roughness: 0.19 }));
    for (const side of [-1, 1]) {
      const hall = new THREE.Group();
      const x = side * (plazaR + 10), z = 4, yaw = -side * Math.PI / 2;
      hall.position.set(x, 0, z);
      hall.rotation.y = yaw;
      const trim = keep(new THREE.MeshStandardMaterial({ color: side > 0 ? 0x275f5c : 0xa34b36 }));
      hall.add(box(5.8, 0.18, 4.4, stone, 0, 0.07),
        box(5.4, 3.2, 3.5, plaster, 0, 1.7), box(5.1, 2.35, 0.12, glass, 0, 1.45, 1.77),
        box(6.1, 0.32, 4.6, trim, 0, 3.3), box(5.9, 0.08, 4.5, gold, 0, 3.11),
        box(5.3, 0.16, 3.5, darkMetal, 0, 3.52), box(1.25, 2.43, 0.1, wood, 0, 1.38, 1.85),
        box(0.95, 1.68, 0.08, glass, 0, 1.62, 1.93), box(0.04, 0.45, 0.07, gold, 0.38, 1.2, 2));
      for (const u of [-2.48, -1.62, -0.72, 0.72, 1.62, 2.48]) {
        hall.add(box(0.1, 2.7, 0.14, wood, u, 1.52, 1.86));
      }
      for (const u of [-1.62, 1.62]) {
        hall.add(box(1.73, 0.07, 0.12, gold, u, 2.36, 1.88), box(1.73, 0.14, 0.33, trim, u, 0.58, 1.91));
      }
      const badge = new THREE.Mesh(new THREE.CylinderGeometry(0.69, 0.69, 0.14, 32), trim);
      badge.rotation.x = Math.PI / 2;
      badge.position.set(0, 3.32, 2.34);
      hall.add(badge);
      if (side > 0) {
        for (const s of [-1, 1]) {
          const page = box(0.38, 0.5, 0.04, gold, s * 0.22, 3.31, 2.43);
          page.rotation.z = s * 0.19;
          hall.add(page);
        }
      } else {
        const dial = new THREE.Mesh(new THREE.TorusGeometry(0.46, 0.035, 8, 32), gold);
        dial.position.set(0, 3.32, 2.43);
        hall.add(dial, box(0.055, 0.35, 0.04, gold, 0, 3.47, 2.44), box(0.24, 0.055, 0.04, gold, 0.1, 3.32, 2.44));
      }
      site.add(hall);
      city.stonework.mesh(hall);
      city.add(side > 0 ? "library" : "clock", x, z, yaw, 2.88, 2.14);
    }
  }
  function makeThing(type, h) {
    const g = new THREE.Group();
    if (type === "project") {
      g.add(box(1.7, 0.06, 0.85, wood, 0, 0.76, 0));
      for (const [x, z] of [[-0.78, -0.36], [0.78, -0.36], [-0.78, 0.36], [0.78, 0.36]]) { g.add(box(0.05, 0.74, 0.05, darkMetal, x, 0.37, z)); }
      const alu = new THREE.MeshStandardMaterial({ color: 0xb8bcc2, roughness: 0.35, metalness: 0.9 });
      g.add(box(0.34, 0.018, 0.24, alu, 0.25, 0.8, 0.05));
      const screen = box(0.34, 0.23, 0.012, alu, 0.25, 0.92, -0.07);
      screen.rotation.x = -0.25;
      const face = new THREE.Mesh(new THREE.PlaneGeometry(0.31, 0.2), new THREE.MeshBasicMaterial({ map: keep(screenTexture()), color: new THREE.Color(1.3, 1.3, 1.3) }));
      face.position.set(0, 0, 0.007); screen.add(face);
      g.add(screen);
      for (let i = 0; i < 3; i++) {
        const paper = new THREE.Mesh(new THREE.PlaneGeometry(0.42, 0.3), new THREE.MeshStandardMaterial({ map: keep(drawingTexture(h + i)), roughness: 0.95 }));
        paper.rotation.x = -Math.PI / 2; paper.rotation.z = (i - 1) * 0.25 + 0.1; paper.position.set(-0.45 + i * 0.18, 0.795 + i * 0.002, (i - 1) * 0.08);
        paper.receiveShadow = true; g.add(paper);
      }
      const stool = box(0.36, 0.04, 0.36, wood, -0.2, 0.46, 0.62); g.add(stool);
      g.add(box(0.04, 0.45, 0.04, darkMetal, -0.2, 0.22, 0.62));
    } else if (type === "organization") {
      g.add(box(2.2, 2.3, 1.7, plaster, 0, 1.15, 0));
      g.add(box(1.6, 0.9, 0.06, new THREE.MeshStandardMaterial({ color: 0x1b1f24, roughness: 0.3, metalness: 0.4 }), 0, 1.4, 0.86));
      g.add(box(2.3, 0.08, 0.5, wood, 0, 0.95, 0.98));
      const awning = new THREE.Mesh(new THREE.PlaneGeometry(2.3, 0.7), new THREE.MeshStandardMaterial({ map: keep(stripes("#efe6d6", "#3e6f73")), side: THREE.DoubleSide, roughness: 0.9 }));
      awning.position.set(0, 2.1, 1.15); awning.rotation.x = -0.9; awning.castShadow = true; g.add(awning);
      g.add(box(1.5, 0.36, 0.08, new THREE.MeshStandardMaterial({ color: 0x2f4f53, roughness: 0.6 }), 0, 2.55, 0.8)); // the sign: blank
      const capRoof = box(2.5, 0.12, 2.0, roof, 0, 2.36, 0); g.add(capRoof);
    } else if (type === "place") {
      const kind = h % 2;
      if (kind === 0) { // a bus stop: a roof on posts, a glass back and a bench
        const glass = new THREE.MeshPhysicalMaterial({ color: 0xbfd6e0, roughness: 0.05, metalness: 0, transmission: 0.7, transparent: true, opacity: 0.35 });
        g.add(box(2.4, 0.08, 1.1, darkMetal, 0, 2.3, 0));
        g.add(box(2.4, 1.9, 0.03, glass, 0, 1.25, -0.5));
        for (const x of [-1.15, 1.15]) { g.add(box(0.06, 2.3, 0.06, darkMetal, x, 1.15, -0.5)); }
        g.add(box(1.6, 0.05, 0.38, wood, 0, 0.46, -0.28));
      } else { // a cafe table with two chairs and a parasol
        g.add(box(0.7, 0.04, 0.7, wood, 0, 0.74, 0));
        g.add(box(0.05, 0.72, 0.05, darkMetal, 0, 0.36, 0));
        for (const s of [-1, 1]) { g.add(box(0.42, 0.04, 0.42, wood, s * 0.6, 0.45, 0)); g.add(box(0.42, 0.45, 0.04, wood, s * 0.6 + s * 0.0, 0.7, s * 0.2)); }
        const shade = new THREE.Mesh(new THREE.ConeGeometry(1.2, 0.4, 8, 1, true), new THREE.MeshStandardMaterial({ map: keep(stripes("#cfc6b6", "#9a4a35", 16)), side: THREE.DoubleSide, roughness: 1 }));
        shade.position.y = 2.25; shade.castShadow = true; g.add(shade);
        g.add(box(0.035, 2.2, 0.035, darkMetal, 0, 1.1, 0));
      }
    } else if (type === "event") {
      const cloth = new THREE.MeshStandardMaterial({ color: 0xc9bfae, roughness: 1, side: THREE.DoubleSide });
      for (const [x, z] of [[-1.3, -1.3], [1.3, -1.3], [-1.3, 1.3], [1.3, 1.3]]) { g.add(box(0.06, 2.4, 0.06, darkMetal, x, 1.2, z)); }
      const top = new THREE.Mesh(new THREE.ConeGeometry(1.95, 0.8, 4, 1, true), cloth);
      top.rotation.y = Math.PI / 4; top.position.y = 2.8; top.castShadow = true; g.add(top);
      g.add(box(2.0, 0.3, 1.4, wood, 0, 0.15, -0.4));
      const bulbMat = new THREE.MeshBasicMaterial({ color: new THREE.Color(1.0, 0.78, 0.5).multiplyScalar(1.5) });
      const bulbs = new THREE.InstancedMesh(new THREE.SphereGeometry(0.03, 6, 4), bulbMat, 24);
      for (let i = 0; i < 24; i++) { const a = (i / 24) * Math.PI * 2; m4.makeTranslation(Math.cos(a) * 1.55, 2.35 - 0.08 * Math.abs(Math.sin(a * 2)), Math.sin(a) * 1.55); bulbs.setMatrixAt(i, m4); }
      bulbs.computeBoundingSphere();
      g.add(bulbs);
    } else if (type === "group") {
      const blanket = new THREE.Mesh(new THREE.PlaneGeometry(2.0, 1.5), new THREE.MeshStandardMaterial({ map: keep(checker("#b8453c", "#efe8dc")), roughness: 0.95 }));
      blanket.rotation.x = -Math.PI / 2; blanket.position.y = 0.012; blanket.receiveShadow = true; g.add(blanket);
      for (let i = 0; i < 3; i++) {
        const a = (i / 3) * Math.PI * 2 + 0.4; const c = new THREE.Group();
        c.add(box(0.46, 0.04, 0.44, wood, 0, 0.42, 0)); c.add(box(0.46, 0.5, 0.04, wood, 0, 0.66, -0.22));
        for (const [x, z] of [[-0.2, -0.2], [0.2, -0.2], [-0.2, 0.2], [0.2, 0.2]]) { c.add(box(0.03, 0.42, 0.03, darkMetal, x, 0.21, z)); }
        c.position.set(Math.cos(a) * 1.35, 0, Math.sin(a) * 1.15); c.rotation.y = -a - Math.PI / 2; g.add(c);
      }
      g.add(box(0.34, 0.22, 0.24, new THREE.MeshStandardMaterial({ color: 0x8a5a33, roughness: 0.8 }), 0.3, 0.11, 0.1));
    } else if (type === "object") {
      g.add(box(0.7, 0.9, 0.7, keep(assets.material("brushed_concrete", { repeat: 1, color: 0xe6ddd0 })), 0, 0.45, 0));
      g.add(box(0.46, 0.34, 0.46, wood, 0, 1.07, 0));
    } else { // a signpost with blank boards
      g.add(box(0.09, 2.4, 0.09, wood, 0, 1.2, 0));
      const board = new THREE.MeshStandardMaterial({ color: 0xe9e1d2, roughness: 0.8 });
      const a = box(0.9, 0.2, 0.04, board, 0.36, 2.0, 0); a.rotation.y = 0.2; g.add(a);
      const b = box(0.8, 0.2, 0.04, board, -0.3, 1.66, 0.04); b.rotation.y = -0.5; g.add(b);
    }
    return mergeByMaterial(g);
  }
  // one draw per material for a procedural subject (its boxes, cones and planes share a few materials):
  // instanced bulbs stay as they are; a part whose attributes do not match keeps its own mesh
  function mergeByMaterial(g) {
    g.updateMatrixWorld(true);
    const byMat = new Map(); const rest = [];
    g.traverse((o) => {
      if (!o.isMesh) { return; }
      if (o.isInstancedMesh || !o.geometry.index) { rest.push(o); return; }
      if (!byMat.has(o.material)) { byMat.set(o.material, []); }
      byMat.get(o.material).push(o);
    });
    const out = new THREE.Group();
    for (const [mat, list] of byMat) {
      const geos = list.map((m) => { const geo = m.geometry.clone(); geo.applyMatrix4(m.matrixWorld); geo.clearGroups(); return geo; });
      const merged = list.length > 1 ? mergeGeometries(geos, false) : geos[0];
      if (!merged) { list.forEach((m) => rest.push(m)); continue; }
      const mesh = new THREE.Mesh(merged, mat);
      mesh.castShadow = list.some((m) => m.castShadow); mesh.receiveShadow = true;
      out.add(mesh);
    }
    for (const o of rest) { const c = o.clone(false); o.matrixWorld.decompose(c.position, c.quaternion, c.scale); out.add(c); }
    return out;
  }

  function makeFountain(stoneMat, normals) {
    const f = new THREE.Group();
    const profile = [[0, 0], [2.3, 0], [2.4, 0.5], [2.15, 0.55], [2.1, 0.15], [0, 0.15]].map(([x, y]) => new THREE.Vector2(x, y));
    const basin = new THREE.Mesh(new THREE.LatheGeometry(profile, 64), stoneMat);
    basin.castShadow = true; basin.receiveShadow = true; f.add(basin);
    const pool = new THREE.Mesh(new THREE.CircleGeometry(2.12, 64), new THREE.MeshPhysicalMaterial({ color: 0x142a30, roughness: 0.2, metalness: 0, normalMap: normals, normalScale: new THREE.Vector2(0.3, 0.3), envMapIntensity: 0.45, ior: 1.333 }));
    pool.rotation.x = -Math.PI / 2; pool.position.y = 0.42; f.add(pool);
    const column = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.32, 1.3, 24), stoneMat);
    column.position.y = 0.65; column.castShadow = true; f.add(column);
    const bowl = new THREE.Mesh(new THREE.LatheGeometry([[0, 0], [0.8, 0.12], [0.85, 0.25], [0.78, 0.25], [0, 0.12]].map(([x, y]) => new THREE.Vector2(x, y)), 48), stoneMat);
    bowl.position.y = 1.3; bowl.castShadow = true; f.add(bowl);
    // falling water: soft drops in a ring from the upper bowl
    const N = 520;
    const pos = new Float32Array(N * 3);
    const seed = new Float32Array(N);
    for (let i = 0; i < N; i++) { seed[i] = hash01("w" + i); }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    const drops = new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xdfeef5, size: 0.03, transparent: true, opacity: 0.45, depthWrite: false }));
    geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 1, 0), 1.6);
    f.add(drops);
    const x = seed.map(s => Math.cos(s * 97));
    const z = seed.map(s => Math.sin(s * 97));
    f.userData.spray = { pos, seed, geo, drops, x, z };
    return f;
  }
  function animateFountain(t) {
    const d = fountain.userData.spray;
    for (let i = 0; i < d.seed.length; i++) {
      const s = d.seed[i];
      const ph = (t * 0.55 + s * 7.3) % 1;
      const r = 0.82 + ph * 0.55;
      d.pos[i * 3] = d.x[i] * r;
      d.pos[i * 3 + 1] = 1.5 - ph * ph * 1.08;
      d.pos[i * 3 + 2] = d.z[i] * r;
    }
    d.geo.attributes.position.needsUpdate = true;
  }

  /* the frame after the scene (real-post.js): ambient occlusion, the lamps' bloom, the tone curve and the
     grade in one pass, the scene within the tier's pixels */
  const lampAt = new THREE.Vector3(); const lampView = new THREE.Frustum(); const lampM = new THREE.Matrix4();
  // a lamp in the frame, or just outside it (its glow reaches in)
  function lampsInView() {
    lampView.setFromProjectionMatrix(lampM.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
    return lampsAt.some((l) => { lampAt.copy(l); site.localToWorld(lampAt); return lampView.planes.every((p, i) => p.distanceToPoint(lampAt) > (i < 4 ? -2 * M : 0)); });
  }
  const post = createRealPost({ stage, M, lut, local, arrivals, lampsInView, beforeScene: () => sunShadows.arm(), afterScene: () => sunShadows.disarm(), placed: local ? Promise.all([coreReady, place.walkable]) : coreReady });
  let shown = false; let aloft = false; // aloft: the twin seen from high above (no contact shading to see from there)
  function releaseSunShadow() {
    sun.shadow.dispose();
    sun.shadow.map = null;
    sun.shadow.mapPass = null;
    sunShadows.reset();
  }
  function setVisible(value) {
    if (value === shown) { return; }
    shown = value;
    post.setAO(shown && stage.quality.name !== "low");
    mirror.on = shown && !place && stage.quality.name !== "low" ? 1 : 0; // (the twin has no water of ours to mirror in)
    if (shown) {
      mirror.tick = Infinity;
    } else {
      releaseSunShadow();
      if (town) { town.releaseShadows(); }
      mirror.target.dispose();
      post.release();
    }
  }
  if (place) { twinLight(); }
  stage.bloom.threshold = 2.4; // only real light sources (the lamp bulbs) bloom: the water is capped below it
  const offQ = stage.onQuality((q) => {
    fleet.quality(q.name);
    const full = q.name !== "low"; // medium draws what high does, with fewer pixels
    if (scene.environment) { setSkyTier(q.name); }
    post.setAO(shown && full && !aloft);
    mirror.on = shown && full && !place ? 1 : 0;
    if (mirror.on) { mirror.tick = Infinity; } else { mirror.target.dispose(); }
    post.setSamples(stage.compact ? 0 : local || full ? 4 : 2);
    const shadowSize = stage.compact ? (full ? 768 : 512) : full ? 2048 : 1024;
    if (sun.shadow.mapSize.x !== shadowSize) {
      releaseSunShadow();
      sun.shadow.mapSize.setScalar(shadowSize);
    }
  });

  // a few sparrows on the paving by the benches, pecking (life at the edges, never in anyone's way)
  const birds = []; const flock = [];
  const birdsReady = assets.model("real-pet-Bird_Sparrow_01.glb").then(async (base) => {
    if (!base || disposed()) { return; }
    const clip = base.animations && base.animations[0];
    const bb = animalBox(base);
    const tall = Math.max(1e-3, bb.max.y - bb.min.y);
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2 + 0.38;
      if (Math.sin(a) > 0.55 || i % 3 === 1) { continue; }
      const d = plazaR - 2.0 - hash01("bird" + i) * 1.6;
      const p = SkeletonUtils.clone(base);
      dressAnimal(p);
      p.traverse((o) => { if (o.isMesh) { o.castShadow = false; } });
      p.scale.setScalar(0.15 / tall);
      p.position.set(Math.cos(a) * d, -bb.min.y * p.scale.y, Math.sin(a) * d);
      p.rotation.y = hash01("turn" + i) * Math.PI * 2;
      p.visible = false; fixtures.add(p); flock.push(p);
      if (clip) { const mx = new THREE.AnimationMixer(p); const act = mx.clipAction(clip); act.play(); act.time = hash01("t" + i) * clip.duration; act.timeScale = 0.6 + hash01("s" + i) * 0.5; birds.push(mx); }
    }
    await coreReady;
    await arrivals.bring(flock);
  });


  /* the light the place bounces: an irradiance probe grid over the plaza (ten by ten, at three heights),
     baked from the scene itself once the sky and the props are in: the sun on the stone warms legs and
     faces from below, the benches and lamps shade what stands under them, the sky lights what faces away
     from the sun. A few probes at a time (direct light, then one bounce), so loading never stalls; the
     trees (thousands of leaves a capture), people and the memory layer stay out of the capture (they receive it). */
  // the twin: a finer grid over its wider ground (about every 8 m, at most 16 by 16)
  const twinN = place ? Math.max(8, Math.min(16, Math.round((2 * (plazaR + 3)) / 8) + 1)) : 0;
  const PROBES = place ? [twinN, 3, twinN] : [8, 3, 8];
  const bakePace = createBakePace(); // how many probes a frame bakes (real-budget.js)
  const gridW = 2 * (plazaR + 3) * M;
  const grid = keep(new LightProbeGridWebGL(gridW, 3.3 * M, gridW, ...PROBES));
  grid.position.set(0, 1.55 * M, 0);
  grid.updateMatrixWorld(true);
  // in the scene from the start, lighting nothing until it is baked: materials compile once, with it
  const noProbes = keep(new THREE.Data3DTexture(new Uint8Array(4), 1, 1, 1)); noProbes.needsUpdate = true;
  grid.texture = noProbes; gridOff(grid);
  add(grid);
  let packed = null; const packer = keep(createPacker(grid)); arrivals.compile([packer.mesh], post.sceneRT); // (its shader ready before the bake ends)
  const probeTotal = PROBES[0] * PROBES[1] * PROBES[2];
  let bakeAt = -1; let bakePass = 0; let owed = false; let bakeDone = () => {};
  const probesReady = new Promise((resolve) => { bakeDone = resolve; });
  function bakeStep(count) {
    const t0 = performance.now();
    const hidden = [...bakeHidden, ...slight, ...flock, veg.group].filter((o) => o.visible);
    hidden.forEach((o) => { o.visible = false; });
    const hazeAt = haze.position.clone(); haze.position.set(0, 0, 0); haze.updateMatrixWorld();
    if (day) { day.shown(false); }
    try {
      const n = Math.min(count, probeTotal - bakeAt);
      // the bake light's shadow map once per slice, not once per cube face (thousands of shadow renders)
      const auto = renderer.shadowMap.autoUpdate; renderer.shadowMap.autoUpdate = false; renderer.shadowMap.needsUpdate = true;
      sunShadows.whole(true, bakeAt === 0); // one map over the whole plaza, whatever the probe looks at, drawn once a bounce
      try { grid.bake(renderer, scene, { cubemapSize: 16, near: 0.05 * M, far: HAZE_R + 100, start: bakeAt, count: n, pass: bakePass }); } finally { renderer.shadowMap.autoUpdate = auto; sunShadows.whole(false); }
      bakeAt += n;
      if (bakeAt >= probeTotal) {
        if (bakePass < 1) { bakePass += 1; bakeAt = 0; } else {
          bakeAt = -1;
          const old = packed;
          packed = keep(packer.pack(renderer, grid._renderTarget.texture));
          grid.dispose(); // the unpacked volumes: no longer read
          grid.texture = packed.texture;
          sunShadows.bakeDone();
          if (old) { old.dispose(); if (gridOn) { grid.updateBoundingBox(); } else { gridOff(grid); } } // (the twin's, baked again)
          bakeDone(); if (place) { place.baked(); }
        }
      }
      if (bakeAt >= 0 && packed) { grid.texture = packed.texture; if (gridOn) { grid.updateBoundingBox(); } else { gridOff(grid); } } // the twin's last one lights on meanwhile
      else if (bakeAt >= 0) { grid.texture = noProbes; gridOff(grid); } // baked whole before it lights anything
    } catch (e) { // no 3D render targets: the panorama's light alone, as before
      grid.texture = noProbes; gridOff(grid); bakeAt = -1; sunShadows.bakeDone(); bakeDone(); console.warn("real skin: no irradiance grid", e && e.message);
    } finally {
      hidden.forEach((o) => { o.visible = true; });
      haze.position.copy(hazeAt); haze.updateMatrixWorld();
      if (day) { day.shown(true); }
      const end = performance.now(); bakePace.done(end, end - t0);
    }
  }
  Promise.all(place ? [skyReady, birdsReady, place.ready, vegReady] : [skyReady, propsReady, birdsReady]).then(() => { if (!disposed()) { bakeAt = 0; } });
  /* per frame */
  let gridOn = true;
  const look = new THREE.Vector3();
  const closeNear = camera.near;
  function frame(dt, t, reduced, walking = false, streetView = false) {
    const dist = camera.position.distanceTo(stage.controls.target);
    walkEye.x = streetView ? dist : 0;
    camera.getWorldDirection(look);
    // From far overhead the lawn and its lowest grass shells can round to the same
    // depth, exposing triangles of the darker layer. The ground is far enough
    // below the camera to move its near plane out and keep those surfaces distinct.
    const overhead = THREE.MathUtils.smoothstep(-look.y, 0.85, 0.97);
    const far = THREE.MathUtils.smoothstep(dist / M, 64, 120);
    const near = Math.max(closeNear, overhead * far * dist * 0.01);
    if (near !== camera.near) {
      camera.near = near;
      camera.updateProjectionMatrix();
    }
    // The far overhead view extends beyond the sun's cascades. Fade across that
    // range rather than ending them at a visible boundary.
    const away = Math.min(1, Math.max(0, (dist / M - 150) / 100)) * Math.min(1, Math.max(0, (-look.y - 0.8) / 0.15));
    sun.shadow.intensity = 1 - away;
    sunShadows.on = away < 1 && hallEnclosure < 0.85;
    // looking down on more ground than the plaza's baked light covers (the flat view), the probe grid's box
    // would end in a darker square on the lawn: the grid steps out there (back with a little margin)
    if (packed) {
      const tgt = stage.controls.target; // the ground in view, from the grid's centre out (m)
      const span = (dist * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * Math.max(1, camera.aspect) + Math.hypot(tgt.x, tgt.z)) / M;
      const down = -look.y > 0.9;
      const wide = down && span > (gridOn ? 1 : 0.9) * (plazaR + 3);
      if (gridOn === wide) { gridOn = !wide; if (gridOn) { grid.updateBoundingBox(); } else { gridOff(grid); } }
    }
    const clear = day ? day.weight : 0; // a clear day's air carries farther
    fog.near = dist + (60 + 240 * clear) * M; fog.far = Math.min(dist + (1650 + 2400 * clear) * M, HAZE_R); // the town fades fully into the haze dome
    if (day && day.weight > 0) { // a summer day's air: a trace of haze over the hill, a kilometre off (the evening keeps its own)
      fog.near += (dist + 220 * M - fog.near) * day.weight; fog.far += (dist + 5200 * M - fog.far) * day.weight;
    }
    // The low orbit looks across the outer photogrammetry at grazing
    // angles. Blend its coarse horizon into the same air as the sky.
    const flight = place?.cable?.trip?.state;
    if (flight) {
      const k = THREE.MathUtils.smoothstep(Math.min(place.cable.trip.run - flight.left, flight.left), 7, 17);
      fog.near += (80 * M - fog.near) * k;
      fog.far += (1350 * M - fog.far) * k;
    }
    if (local && !hall) { place.streetFog(camera.position, fog, M, overhead); }
    fogAt.near = fog.near; fogAt.far = fog.far; stepHaze();
    haze.position.copy(camera.position);
    wn.offset.set(t * 0.0035, t * 0.002);
    wn2.offset.set(-t * 0.006, t * 0.0045);
    if (place) { // the real sun on the clock: the light, the panorama and the grade follow; the grid is baked again
      const nextEnc = place.enclosure ? place.enclosure(camera.position) : 0;
      if (Math.abs(nextEnc - hallEnclosure) > 1e-4) {
        hallEnclosure = nextEnc;
        sun.intensity = baseSunIntensity * (1 - 0.96 * hallEnclosure);
        season?.setEnclosure?.(hallEnclosure);
        post.setOverlays?.(hallEnclosure < 0.85);
      }
      const high = place.aloft((camera.position.y - stage.controls.target.y) / M, fog.color);
      const wantAO = shown && !high && hallEnclosure < 0.85 && stage.quality.name !== "low";
      if (high !== aloft || post.ao !== wantAO) { aloft = high; post.setAO(wantAO); }
      // the exposure follows what the camera sees, part of the way and slowly (real-twin-meter.js)
      place.look(post, reduced || cut ? 1 : 1 - Math.exp(-Math.min(dt, 1) * 3), hall);
      cut = false;
      const farLimit2 = (90 * M) * (90 * M);
      const holdsPlace = (o) => { for (let p = place.group; p; p = p.parent) { if (p === o) { return true; } } return false; };
      const farInside = (o) => !o.isLight && !holdsPlace(o) &&
        camera.position.distanceToSquared(o.getWorldPosition(look)) > farLimit2;
      const farSite = hallEnclosure > 0.5
        ? [...site.children.filter(farInside), ...(site.parent ? site.parent.children.filter(farInside) : []), ...bakeHidden.filter((o) => !o.userData.user && farInside(o))]
        : [];
      place.live(dt, reduced, [veg.group, fleet.group, bikes.group, fixtures, haze, ...farSite, ...(season?.root ? [season.root] : [])]);
      const moved = place.step();
      if (moved) { twinLight(); }
      owed ||= moved === 2 && bakeAt < 0;
      if (owed && !hall && packed) { bakeAt = bakePass = 0; owed = false; }
    }
    if (bakeAt >= 0 && !hall) {
      const n = bakePace.due(performance.now());
      if (n && place?.halls) { place.halls.withExterior(() => bakeStep(n)); }
      else if (n) { bakeStep(n); }
    }
    if (town) { town.frame(camera, reduced); } // the window rooms face the camera; the town's own sun shadows when the sun moves; boats still under reduced motion
    veg.frame(dt, t, reduced); // wind and the plants' level of detail
    tick = { walking, reduced, t, dt: tick.dt + dt };
  }
  // just before the scene is drawn, the camera where it will be: what is in view, which shadow maps are
  // drawn again, the water's mirror
  let tick = { walking: false, reduced: false, t: 0, dt: 0 };
  let loading = true, disturbed = 0, falling = false;
  function reflect(dt) {
    mirror.tick += dt;
    if (dt && mirror.tick + 0.0005 < 1 / 20) { return; }
    // The ripples move in the water shader. A subpixel turn can reuse the same reflection.
    const moved = !mirror.lens.equals(camera.projectionMatrix) ||
      mirror.last.elements.some((v, i) =>
        Math.abs(v - camera.matrixWorld.elements[i]) > (i < 12 ? 0.001 : 0.02 * M));
    if (moved || mirror.tick === Infinity) {
      mirror.last.copy(camera.matrixWorld);
      mirror.lens.copy(camera.projectionMatrix);
      mirror.visible = waterInView();
    } else if (mirror.tick < 0.5 || (tick.reduced && !loading)) { return; }
    mirror.tick = 0;
    if (mirror.visible) { renderMirror(); }
  }
  const offRender = stage.onRender(() => {
    street.cover();
    camera.updateMatrixWorld();
    culler.update();
    if (shown) { fleet.update(tick.dt); bikes.update(stage.quality.name); }
    season?.frame(tick.t, tick.reduced, fleet.seen);
    const { count, changed } = city.bodies;
    if (disturbed !== changed || (falling && !count)) { mirror.tick = Infinity; }
    sunShadows.frame({
      walking: tick.walking, compact: stage.compact && stage.quality.name === "low", still: tick.reduced && !stage.moving, loading,
      changed: count > 0 || falling || disturbed !== changed,
    });
    disturbed = changed;
    falling = count > 0;
    if (mirror.on && !hall) { reflect(tick.dt); }
    if (!hall && (fountain || (!loading && birds.length))) {
      lampView.setFromProjectionMatrix(
        lampM.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
      if (fountain && !tick.reduced && lampView.intersectsObject(fountain.userData.spray.drops)) {
        animateFountain(tick.t);
      }
    }
    if (!loading && !hall) {
      for (const mixer of birds) {
        const bird = mixer.getRoot();
        bird.getWorldPosition(lampAt);
        bird.visible = lampView.planes.every(p => p.distanceToPoint(lampAt) > -0.35 * M);
        if (bird.visible && !tick.reduced) { mixer.update(tick.dt); }
      }
    }
    tick.dt = 0;
  });

  // the sun follows a lineup row so its shadows fall on it
  function lineupLight() { /* the cascades follow the camera */ }

  function dispose() {
    offQ(); offRender();
    setVisible(false);
    grower.stop();
    if (town) { town.dispose(); }
    if (place) { place.dispose(); day.dispose(); AERIAL.uGlow.value.copy(EVENING_GLOW); }
    fleet.dispose();
    bikes.dispose();
    veg.dispose();
    post.dispose();
    parts.forEach((o) => scene.remove(o));
    scene.fog = null; scene.environment = null;
    scene.background = null;
    if (skyPlate) { skyPlate.dispose(); }
    SKY_BEHIND.uSkyOn.value = 0; SKY_BEHIND.uSky.value = null; // never a disposed backdrop
  }

  return {
    city, sun, sunDir, span, fog, metal, stone, quayZ, fountainAt, overlays, makeThing, box, frame, lineupLight, setVisible, indoors, dispose, twin: place,
    ready: Promise.all([skyReady, propsReady, birdsReady, probesReady, vegReady, townReady,
      carsReady, ...(place ? [place.ready] : [])]).then(x => {
      grower.stop();
      if (!disposed()) {
        loading = false;
        keepTransforms(town?.group, place?.group, veg.group);
        sunShadows.reset();
        mirror.tick = Infinity;
        stage.holdTier(false);
      }
      return x;
    }), coreReady, arrivals,
    post, skyReady,
    async warmVehicles() {
      await carsReady;
      if (disposed()) { return; }
      const driver = fleet.driverSample();
      await arrivals.compile(driver ? [bikes.group, driver] : [bikes.group], post.sceneRT);
    },
    debug: { grid, sun, sunShadows, culler, fleet, post, mirror, camera, composer: stage.composer },
    stats() { return { props: props.size, ao: post.ao, post: post.stats(), skyWidth: skyPlate?.image.width || 0, shadows: Boolean(sun.shadow.map), city: cityCount, town: Boolean(town && town.group.visible), cars: fleet.stats(), veg: veg.stats(), farShore: farShore.buildings, probes: packed ? probeTotal : 0, baking: bakeAt >= 0 ? bakePass + ":" + bakeAt : "" }; },
  };
}
