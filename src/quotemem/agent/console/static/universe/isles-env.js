// Island environment: the calm daytime world around the floating islands.
//
// createCloudSea(stage, { extent, seaY }) is a sea of puffy faceted clouds far below: one instanced mesh
// that wraps around the camera in the vertex shader, over an opaque soft gradient floor.
// createIsleEnvironment(stage, { extent, seaY }) builds two groups:
// - backdrop, the surroundings, for a scene of their own that is drawn first (isles.js isleRender), so none
//   of it ever covers an island or a bridge: the cloud sea with a few drifting mid-height puffs, faded
//   far-away island silhouettes (one merged mesh), the mist under the waterfalls, a few gliding birds and
//   slow floating light motes;
// - object, what belongs to the islands: waterfalls pouring off chosen ones (a shader ribbon each, with
//   foam), instanced grass tufts, flowers and small trees on their tops, swaying in the wind.
// Every animation reads stage.uniforms.uTime, so reduced motion freezes it. The group is assumed to
// sit at the scene origin with no transform. ISLE_ENV holds the tunable knobs (read at creation).

import * as THREE from "./three.js";

export const ISLE_ENV = {
  cloudCount: 170,
  cloudTile: 3.2,
  cloudDrift: [0.16, 0.05],
  cloudBob: 0.22,
  puffCount: 14,
  farIslands: 7,
  grassCap: 3000,
  grassDensity: 16,
  flowerRatio: 0.2,
  treeMinRadius: 0.8,
  windSway: 0.035,
  treeSway: 0.03,
  birdCount: 8,
  moteCount: 100,
  moteSize: 0.07,
  fallSpeed: 0.6,
  fallOpacity: 0.85,
  maxFalls: 6,
  colors: {
    cloudTop: "#ffffff",
    cloudSide: "#eaf1fb",
    cloudUnder: "#a9b9e6",
    floorInner: "#a9d2f5",
    floorOuter: "#b9d8f3",
    farTop: "#d6e5f2",
    farRock: "#c4d4e6",
    farTree: "#cddbe9",
    fallWhite: "#ffffff",
    fallBlue: "#86c8f0",
    mist: "#ffffff",
    grassBase: "#2f7d32",
    grassTip: "#9ad66a",
    trunk: "#8a5a33",
    leaf: "#4caf50",
    leafLight: "#7ccf5a",
    mote: "#ffe6a0",
    birdBody: "#f8f5ee",
    birdWing: "#ebe7de",
    birdTip: "#8a93a6",
  },
  flowerColors: ["#ffffff", "#ffd84d", "#ff9fc4", "#9fd0ff"],
  grassTints: ["#ffffff", "#e3f6d2", "#fff2c4", "#d2ecd8"],
  treeTints: ["#ffffff", "#d9f0c8", "#c8e6b0"],
};

const TIERS = {
  high: { flora: 1, clouds: 1, motes: 1, birds: true, mist: true },
  medium: { flora: 0.5, clouds: 0.75, motes: 0.5, birds: true, mist: false },
  low: { flora: 0, clouds: 0.5, motes: 0, birds: false, mist: false },
};

// ---------------------------------------------------------------- small helpers

function fnv1a(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

function rngFrom(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function glf(n) {
  return Number(n).toFixed(5);
}

function smooth(e0, e1, x) {
  const t = Math.min(1, Math.max(0, (x - e0) / (e1 - e0)));
  return t * t * (3 - 2 * t);
}

const _m = new THREE.Matrix4();
const _q = new THREE.Quaternion();
const _e = new THREE.Euler();
const _p = new THREE.Vector3();
const _s = new THREE.Vector3();
const _dir = new THREE.Vector3();
const _c = new THREE.Color();

function setInstance(mesh, i, x, y, z, rx, ry, rz, sx, sy, sz) {
  _e.set(rx, ry, rz);
  _q.setFromEuler(_e);
  _m.compose(_p.set(x, y, z), _q, _s.set(sx, sy, sz));
  mesh.setMatrixAt(i, _m);
}

// Merges parts { geo, matrix, color(nx, ny, nz, x, y, z) -> THREE.Color } into one non-indexed geometry
// with a per-vertex colour; extra(attrName) may add one more per-vertex float attribute.
function mergeParts(parts, extraName) {
  const prepared = [];
  let total = 0;
  for (const part of parts) {
    const g = part.geo.index ? part.geo.toNonIndexed() : part.geo.clone();
    g.applyMatrix4(part.matrix || new THREE.Matrix4());
    g.computeVertexNormals();
    total += g.attributes.position.count;
    prepared.push({ g, part });
    part.geo.dispose();
  }
  const pos = new Float32Array(total * 3);
  const nor = new Float32Array(total * 3);
  const colr = new Float32Array(total * 3);
  const extra = extraName ? new Float32Array(total) : null;
  let o = 0;
  for (const { g, part } of prepared) {
    const pa = g.attributes.position.array;
    const na = g.attributes.normal.array;
    const n = g.attributes.position.count;
    pos.set(pa.subarray(0, n * 3), o * 3);
    nor.set(na.subarray(0, n * 3), o * 3);
    for (let i = 0; i < n; i += 1) {
      const k = i * 3;
      const c = part.color(na[k], na[k + 1], na[k + 2], pa[k], pa[k + 1], pa[k + 2]);
      colr[(o + i) * 3] = c.r;
      colr[(o + i) * 3 + 1] = c.g;
      colr[(o + i) * 3 + 2] = c.b;
      if (extra) {
        extra[o + i] = part.extra ? part.extra(pa[k], pa[k + 1], pa[k + 2]) : 0;
      }
    }
    o += n;
    g.dispose();
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geo.setAttribute("normal", new THREE.BufferAttribute(nor, 3));
  geo.setAttribute("color", new THREE.BufferAttribute(colr, 3));
  if (extra) {
    geo.setAttribute(extraName, new THREE.BufferAttribute(extra, 1));
  }
  geo.computeBoundingSphere();
  return geo;
}

function placed(geo, x, y, z, rx, ry, rz, sx, sy, sz) {
  _e.set(rx || 0, ry || 0, rz || 0);
  _q.setFromEuler(_e);
  const matrix = new THREE.Matrix4().compose(new THREE.Vector3(x, y, z), _q, new THREE.Vector3(sx ?? 1, sy ?? sx ?? 1, sz ?? sx ?? 1));
  return { geo, matrix };
}

function flat(hex) {
  const c = new THREE.Color(hex);
  return () => c;
}

function standard(extra) {
  return new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.85, metalness: 0, ...extra });
}

// Adds a world-space vertex offset right after the standard projection (before vViewPosition is set).
function injectAfterProject(material, key, uniforms, header, body) {
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = `${header}\n${shader.vertexShader}`.replace(
      "#include <project_vertex>",
      `#include <project_vertex>\n#ifdef USE_INSTANCING\n{\n${body}\n}\n#endif`,
    );
  };
  material.customProgramCacheKey = () => key;
}

function swayMaterial(uTime, amp, freq, heightRef, extra) {
  const material = standard(extra);
  injectAfterProject(
    material,
    `isle-sway-${amp}-${freq}-${heightRef}`,
    { uTime },
    "uniform float uTime;",
    `float swH = clamp(position.y / ${glf(heightRef)}, 0.0, 1.6);
  float swP = uTime * ${glf(freq)} + instanceMatrix[3].x * 0.55 + instanceMatrix[3].z * 0.41;
  vec3 swD = vec3(sin(swP), 0.0, 0.5 * sin(swP * 0.83 + 1.7)) * (${glf(amp)} * swH * swH);
  mvPosition.xyz += (modelViewMatrix * vec4(swD, 0.0)).xyz;
  gl_Position = projectionMatrix * mvPosition;`,
  );
  return material;
}

const FRAG_TAIL = "#include <tonemapping_fragment>\n#include <colorspace_fragment>";

// ---------------------------------------------------------------- geometries

function cloudGeometry(colors) {
  const C = { ...ISLE_ENV.colors, ...colors };
  const top = new THREE.Color(C.cloudTop);
  const side = new THREE.Color(C.cloudSide);
  const under = new THREE.Color(C.cloudUnder);
  const out = new THREE.Color();
  const color = (nx, ny) => {
    out.copy(under).lerp(side, smooth(-0.6, 0.1, ny));
    return out.lerp(top, smooth(0.25, 0.85, ny));
  };
  const blobs = [[1, 1, 0, 0, 0], [0.72, 1, 0.82, 0.08, 0.18], [0.66, 0, -0.78, 0.04, -0.1], [0.52, 0, 0.12, 0.22, 0.62],
    [0.56, 0, 0.22, 0.12, -0.66], [0.42, 0, -1.3, -0.05, 0.25]];
  const parts = blobs.map(([r, d, x, y, z]) => ({
    ...placed(new THREE.IcosahedronGeometry(r, d), x, y * 0.55, z, 0, x, 0, 1, 0.55, 1),
    color,
  }));
  return mergeParts(parts);
}

function tuftGeometry() {
  const C = ISLE_ENV.colors;
  const base = new THREE.Color(C.grassBase);
  const tip = new THREE.Color(C.grassTip);
  const out = new THREE.Color();
  const color = (nx, ny, nz, x, y) => out.copy(base).lerp(tip, smooth(0, 0.17, y));
  const parts = [];
  for (let i = 0; i < 3; i += 1) {
    const a = i * 2.1 + 0.3;
    const h = 0.15 + i * 0.022;
    const geo = new THREE.ConeGeometry(0.024, h, 3);
    geo.translate(0, h / 2, 0);
    const tilt = placed(geo, Math.sin(a) * 0.025, 0, Math.cos(a) * 0.025, Math.cos(a) * 0.3, a, -Math.sin(a) * 0.3, 1, 1, 0.55);
    parts.push({ ...tilt, color });
  }
  return mergeParts(parts);
}

function flowerGeometry() {
  const white = new THREE.Color("#ffffff");
  const center = new THREE.Color("#ffe9a8");
  const parts = [{ ...placed(new THREE.IcosahedronGeometry(0.032, 0), 0, 0.045, 0, 0, 0, 0, 1, 0.7, 1), color: () => white }];
  parts.push({ ...placed(new THREE.OctahedronGeometry(0.014, 0), 0, 0.068, 0), color: () => center });
  return mergeParts(parts);
}

function treeGeometry() {
  const C = ISLE_ENV.colors;
  const parts = [
    { ...placed(new THREE.CylinderGeometry(0.04, 0.06, 0.32, 5), 0, 0.16, 0), color: flat(C.trunk) },
    { ...placed(new THREE.ConeGeometry(0.24, 0.36, 6), 0, 0.42, 0, 0, 0.3, 0), color: flat(C.leaf) },
    { ...placed(new THREE.ConeGeometry(0.17, 0.3, 6), 0, 0.63, 0, 0, 0.8, 0), color: flat(C.leafLight) },
  ];
  return mergeParts(parts);
}

function birdGeometry() {
  const C = ISLE_ENV.colors;
  const body = flat(C.birdBody);
  const wing = new THREE.Color(C.birdWing);
  const tip = new THREE.Color(C.birdTip);
  const out = new THREE.Color();
  const wingColor = (nx, ny, nz, x) => out.copy(wing).lerp(tip, smooth(0.25, 0.5, Math.abs(x)));
  const tri = (a, b, c) => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array([...a, ...b, ...c]), 3));
    return g;
  };
  const parts = [
    { ...placed(new THREE.OctahedronGeometry(1, 0), 0, 0, 0, 0, 0, 0, 0.08, 0.07, 0.26), color: body },
    { ...placed(new THREE.OctahedronGeometry(0.06, 0), 0, 0.03, 0.2), color: body },
    { geo: tri([0.05, 0, 0.1], [0.05, 0, -0.1], [0.52, 0.02, -0.06]), color: wingColor, extra: (x) => Math.max(0, Math.abs(x) - 0.05) },
    { geo: tri([-0.05, 0, -0.1], [-0.05, 0, 0.1], [-0.52, 0.02, -0.06]), color: wingColor, extra: (x) => Math.max(0, Math.abs(x) - 0.05) },
    { geo: tri([0, 0, -0.2], [-0.08, 0, -0.34], [0.08, 0, -0.34]), color: body },
  ];
  return mergeParts(parts, "aWing");
}

// A ring-section tube parameterised by aSW = (s along 0..1, around -1..1); the shader shapes it.
function fallGeometry() {
  const along = 48;
  const around = 8;
  const n = (along + 1) * (around + 1);
  const sw = new Float32Array(n * 2);
  const pos = new Float32Array(n * 3);
  for (let i = 0; i <= along; i += 1) {
    for (let j = 0; j <= around; j += 1) {
      const k = i * (around + 1) + j;
      sw[k * 2] = i / along;
      sw[k * 2 + 1] = (j / around) * 2 - 1;
    }
  }
  const index = [];
  for (let i = 0; i < along; i += 1) {
    for (let j = 0; j < around; j += 1) {
      const a = i * (around + 1) + j;
      const b = a + around + 1;
      index.push(a, b, a + 1, a + 1, b, b + 1);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geo.setAttribute("aSW", new THREE.BufferAttribute(sw, 2));
  geo.setIndex(index);
  return geo;
}

// ---------------------------------------------------------------- shaders

const FALL_VERTEX = `
attribute vec2 aSW;
uniform float uR;
uniform float uDrop;
varying float vDist;
varying float vS;
varying float vA;
void main() {
  float s = aSW.x;
  float ang = aSW.y * 3.14159265;
  float arc = 0.32 * uR;
  float d = s * (arc + uDrop);
  float x;
  float y;
  if (d < arc) {
    float t = d / arc;
    x = 0.2 * uR * sin(t * 1.5707963);
    y = -arc * t * t;
  } else {
    float u = d - arc;
    x = 0.2 * uR + u * 0.05;
    y = -arc - u;
  }
  float halfW = uR * (0.17 + 0.24 * s);
  vec3 p = vec3(x + cos(ang) * halfW * 0.35, y, sin(ang) * halfW);
  vDist = d / max(uR, 0.25);
  vS = s;
  vA = aSW.y;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
}`;

const FALL_FRAGMENT = `
uniform vec3 uWhite;
uniform vec3 uBlue;
uniform float uTime;
uniform float uSpeed;
uniform float uOpacity;
varying float vDist;
varying float vS;
varying float vA;
float hash1(float n) {
  return fract(sin(n) * 43758.5453);
}
void main() {
  float lane = floor((vA * 0.5 + 0.5) * 11.0);
  float h = hash1(lane * 12.9898 + 3.1);
  float flow = fract(vDist * (0.8 + h * 0.9) - uTime * uSpeed * (0.8 + h * 0.5) + h);
  float streak = smoothstep(0.0, 0.16, flow) * (1.0 - smoothstep(0.3, 0.85, flow));
  vec3 col = mix(uBlue, uWhite, 0.3 + 0.7 * streak);
  float fade = (1.0 - smoothstep(0.72, 1.0, vS)) * smoothstep(0.0, 0.015, vS);
  gl_FragColor = vec4(col, uOpacity * (0.68 + 0.32 * streak) * fade);
  ${FRAG_TAIL}
}`;

const FLOOR_VERTEX = `
varying vec2 vXZ;
void main() {
  vXZ = position.xz;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;

const FLOOR_FRAGMENT = `
uniform vec3 uInner;
uniform vec3 uOuter;
uniform float uRadius;
varying vec2 vXZ;
void main() {
  float d = length(vXZ) / uRadius;
  gl_FragColor = vec4(mix(uInner, uOuter, smoothstep(0.0, 1.0, d)), 1.0);
  ${FRAG_TAIL}
}`;

const MOTE_VERTEX = `
attribute float aPhase;
uniform float uTime;
uniform float uSize;
uniform float uScale;
varying float vAlpha;
void main() {
  vec3 p = position;
  p.x += sin(uTime * 0.11 + aPhase * 6.2831) * 0.7;
  p.y += sin(uTime * 0.07 + aPhase * 12.0) * 0.45;
  p.z += cos(uTime * 0.09 + aPhase * 9.0) * 0.7;
  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = min(uSize * uScale / max(-mv.z, 0.1), 40.0);
  vAlpha = 0.6 + 0.25 * sin(uTime * 0.4 + aPhase * 20.0);
}`;

const MOTE_FRAGMENT = `
uniform vec3 uColor;
varying float vAlpha;
void main() {
  float d = length(gl_PointCoord - vec2(0.5));
  float a = 1.0 - smoothstep(0.0, 0.5, d);
  gl_FragColor = vec4(uColor, a * a * vAlpha);
  ${FRAG_TAIL}
}`;

// ---------------------------------------------------------------- environment

export function createCloudSea(stage, { extent = 20, seaY = -8, count = ISLE_ENV.cloudCount, size = 0.62, lit = true, camera = stage.camera, colors = {} } = {}) {
  const uTime = stage.uniforms.uTime;
  const root = new THREE.Group();
  root.name = "isle-sea";
  const owned = [];
  const own = (thing) => {
    owned.push(thing);
    return thing;
  };
  const tile = ISLE_ENV.cloudTile * extent;
  const cloudSize = (tile / Math.sqrt(count)) * size; // (size: of the room each cloud has)
  const cloudGeo = own(cloudGeometry(colors));
  const cloudUniforms = {
    uTime,
    uCenter: { value: new THREE.Vector2() },
    uSize: { value: tile },
    uHalf: { value: tile / 2 },
    uDrift: { value: new THREE.Vector2(ISLE_ENV.cloudDrift[0], ISLE_ENV.cloudDrift[1]) },
    uBob: { value: ISLE_ENV.cloudBob * (cloudSize / 3) },
  };
  // (not lit: only its own soft colours, for a sea that stays behind)
  const cloudMat = own(lit ? standard({ emissive: new THREE.Color("#7a8398") }) : new THREE.MeshBasicMaterial({ vertexColors: true, toneMapped: false }));
  injectAfterProject(
    cloudMat,
    lit ? "isle-cloud-sea" : "isle-cloud-sea-soft",
    cloudUniforms,
    "uniform float uTime;\nuniform vec2 uCenter;\nuniform float uSize;\nuniform float uHalf;\nuniform vec2 uDrift;\nuniform float uBob;",
    `vec2 cO = instanceMatrix[3].xz;
  vec2 cW = mod(cO + uDrift * uTime - uCenter + uHalf, vec2(uSize)) - uHalf;
  float cEdge = 1.0 - smoothstep(uHalf * 0.8, uHalf, max(abs(cW.x), abs(cW.y)));
  vec3 cLocal = (instanceMatrix * vec4(transformed, 1.0)).xyz - instanceMatrix[3].xyz;
  float cY = instanceMatrix[3].y + sin(uTime * 0.13 + cO.x * 0.21 + cO.y * 0.17) * uBob;
  vec3 cWorld = vec3(uCenter.x + cW.x, cY, uCenter.y + cW.y) + cLocal * cEdge;
  mvPosition = modelViewMatrix * vec4(cWorld, 1.0);
  gl_Position = projectionMatrix * mvPosition;`,
  );
  const clouds = new THREE.InstancedMesh(cloudGeo, cloudMat, count);
  clouds.frustumCulled = false;
  clouds.name = "isle-cloud-sea";
  {
    const rng = rngFrom(fnv1a(`clouds-${extent}`));
    for (let i = 0; i < count; i += 1) {
      const s = cloudSize * (0.6 + rng() * 0.75);
      const x = (rng() - 0.5) * tile;
      const z = (rng() - 0.5) * tile;
      const y = seaY + (rng() - 0.4) * cloudSize * 0.25;
      setInstance(clouds, i, x, y, z, 0, rng() * Math.PI * 2, 0, s, s * (0.75 + rng() * 0.5), s * 0.9);
    }
  }
  root.add(clouds);

  const floorRadius = tile * 0.75;
  const floorMat = own(new THREE.ShaderMaterial({
    vertexShader: FLOOR_VERTEX,
    fragmentShader: FLOOR_FRAGMENT,
    uniforms: {
      uInner: { value: new THREE.Color(colors.floorInner || ISLE_ENV.colors.floorInner) },
      uOuter: { value: new THREE.Color(colors.floorOuter || ISLE_ENV.colors.floorOuter) },
      uRadius: { value: floorRadius },
    },
  }));
  const floorGeo = own(new THREE.CircleGeometry(floorRadius, 40));
  floorGeo.rotateX(-Math.PI / 2);
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.name = "isle-cloud-floor";
  floor.position.y = seaY - cloudSize * 0.22;
  floor.renderOrder = -1;
  root.add(floor);

  // the sea follows the camera: centred where it looks at the clouds
  function frame() {
    if (!camera) {
      return;
    }
    camera.getWorldDirection(_dir);
    const cp = camera.position;
    let t = extent * 2;
    if (_dir.y < -0.05) {
      t = Math.min(t, (seaY - cp.y) / _dir.y);
    }
    const cx = cp.x + _dir.x * Math.max(0, t);
    const cz = cp.z + _dir.z * Math.max(0, t);
    cloudUniforms.uCenter.value.set(cx, cz);
    floor.position.x = cx;
    floor.position.z = cz;
  }
  const off = stage.onFrame ? stage.onFrame(frame) : null;
  frame();
  return {
    object: root,
    cloudSize,
    puff: cloudGeo, // the clouds' geometry, for the puffs above them
    setTier(name) {
      clouds.count = Math.max(1, Math.round(count * (TIERS[name] || TIERS.high).clouds));
    },
    dispose() {
      if (typeof off === "function") {
        off();
      }
      clouds.dispose();
      for (const thing of owned) {
        thing.dispose();
      }
      root.clear();
    },
  };
}

export function createIsleEnvironment(stage, { extent = 20, seaY = -8 } = {}) {
  const C = ISLE_ENV.colors;
  const uTime = stage.uniforms.uTime;
  const root = new THREE.Group();
  root.name = "isle-environment";
  const back = new THREE.Group();
  back.name = "isle-backdrop";
  const owned = [];
  const own = (thing) => {
    owned.push(thing);
    return thing;
  };
  let tier = "high";
  let flora = null;
  let falls = null;
  let islands = [];
  let prevIds = [];
  let prevR = new Float32Array(0);
  let prevFalls = [];
  let prevPos = new Float32Array(0);
  let prevRc = new Float32Array(0); // the radii the flora was last moved to

  const sea = createCloudSea(stage, { extent, seaY });
  const { cloudSize } = sea;
  back.add(sea.object);

  // Mid-height puffs (placed on each structural rebuild, away from the islands).
  const puffMat = own(standard({ emissive: new THREE.Color("#7a8398") }));
  injectAfterProject(
    puffMat,
    "isle-cloud-puff",
    { uTime },
    "uniform float uTime;",
    `float pS = length(instanceMatrix[0].xyz);
  vec3 pD = vec3(sin(uTime * 0.025 + instanceMatrix[3].z * 0.3) * pS * 1.6, sin(uTime * 0.05 + instanceMatrix[3].x * 0.2) * pS * 0.12, 0.0);
  mvPosition.xyz += (modelViewMatrix * vec4(pD, 0.0)).xyz;
  gl_Position = projectionMatrix * mvPosition;`,
  );
  const puffs = new THREE.InstancedMesh(sea.puff, puffMat, ISLE_ENV.puffCount);
  puffs.frustumCulled = false;
  puffs.name = "isle-cloud-puffs";
  puffs.count = 0;
  back.add(puffs);

  // Far island silhouettes.
  {
    const rng = rngFrom(fnv1a(`far-${extent}`));
    const parts = [];
    for (let i = 0; i < ISLE_ENV.farIslands; i += 1) {
      const a = (i / ISLE_ENV.farIslands) * Math.PI * 2 + rng() * 0.6;
      const d = extent * (2 + rng());
      const r = extent * (0.06 + rng() * 0.07);
      const x = Math.cos(a) * d;
      const z = Math.sin(a) * d;
      const y = seaY * 0.35 + rng() * extent * 0.15;
      parts.push({ ...placed(new THREE.CylinderGeometry(r, r * 0.94, r * 0.22, 7), x, y, z, 0, rng(), 0), color: flat(C.farTop) });
      const rock = new THREE.ConeGeometry(r * 0.94, r * 1.4, 7);
      rock.rotateX(Math.PI);
      parts.push({ ...placed(rock, x, y - r * 0.11 - r * 0.7, z, 0, rng(), 0), color: flat(C.farRock) });
      const trees = Math.floor(rng() * 3);
      for (let t = 0; t < trees; t += 1) {
        const ta = rng() * Math.PI * 2;
        const tr = r * (0.3 + rng() * 0.4);
        const tree = placed(new THREE.ConeGeometry(r * 0.18, r * 0.5, 5), x + Math.cos(ta) * tr, y + r * 0.36, z + Math.sin(ta) * tr);
        parts.push({ ...tree, color: flat(C.farTree) });
      }
    }
    const farGeo = own(mergeParts(parts));
    const farMat = own(new THREE.MeshBasicMaterial({ vertexColors: true }));
    const far = new THREE.Mesh(farGeo, farMat);
    far.name = "isle-far-islands";
    back.add(far);
  }

  // Flora materials and geometries (meshes are rebuilt per structural change).
  const tuftGeo = own(tuftGeometry());
  const flowerGeo = own(flowerGeometry());
  const treeGeo = own(treeGeometry());
  const tuftMat = own(swayMaterial(uTime, ISLE_ENV.windSway, 1.3, 0.17));
  const flowerMat = own(swayMaterial(uTime, ISLE_ENV.windSway * 0.8, 1.3, 0.07));
  const treeMat = own(swayMaterial(uTime, ISLE_ENV.treeSway, 0.7, 0.7));

  // Waterfalls.
  const fallGeo = own(fallGeometry());
  const fallBase = own(new THREE.ShaderMaterial({
    vertexShader: FALL_VERTEX,
    fragmentShader: FALL_FRAGMENT,
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    uniforms: {
      uTime,
      uR: { value: 1 },
      uDrop: { value: 5 },
      uWhite: { value: new THREE.Color(C.fallWhite) },
      uBlue: { value: new THREE.Color(C.fallBlue) },
      uSpeed: { value: ISLE_ENV.fallSpeed },
      uOpacity: { value: ISLE_ENV.fallOpacity },
    },
  }));
  const blobGeo = own(new THREE.IcosahedronGeometry(1, 0));
  {
    const white = new THREE.Color(C.mist);
    const colors = new Float32Array(blobGeo.attributes.position.count * 3);
    for (let i = 0; i < colors.length; i += 3) {
      colors[i] = white.r;
      colors[i + 1] = white.g;
      colors[i + 2] = white.b;
    }
    blobGeo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  }
  const mistMat = own(standard({ emissive: new THREE.Color("#3a3f4a") }));
  injectAfterProject(
    mistMat,
    "isle-mist",
    { uTime },
    "uniform float uTime;",
    `float mS = length(instanceMatrix[0].xyz);
  float mP = uTime * 0.5 + instanceMatrix[3].x * 0.7 + instanceMatrix[3].z * 0.3;
  mvPosition.xyz += (modelViewMatrix * vec4(0.0, sin(mP) * mS * 0.18, 0.0, 0.0)).xyz;
  gl_Position = projectionMatrix * mvPosition;`,
  );
  const maxFalls = ISLE_ENV.maxFalls;
  const lips = new THREE.InstancedMesh(blobGeo, mistMat, maxFalls * 3);
  lips.name = "isle-fall-foam";
  lips.frustumCulled = false;
  lips.count = 0;
  const mists = new THREE.InstancedMesh(blobGeo, mistMat, maxFalls * 5);
  mists.name = "isle-fall-mist";
  mists.frustumCulled = false;
  mists.count = 0;
  root.add(lips);
  back.add(mists);
  const fallMeshes = [];
  for (let i = 0; i < maxFalls; i += 1) {
    const mat = fallBase.clone();
    mat.uniforms.uTime = uTime;
    own(mat);
    const mesh = new THREE.Mesh(fallGeo, mat);
    mesh.name = "isle-waterfall";
    mesh.frustumCulled = false;
    mesh.visible = false;
    mesh.renderOrder = 2;
    fallMeshes.push(mesh);
    root.add(mesh);
  }

  // Birds.
  const birdGeo = own(birdGeometry());
  const birdMat = own(standard({ side: THREE.DoubleSide }));
  birdMat.onBeforeCompile = (shader) => {
    shader.uniforms.uTime = uTime;
    shader.vertexShader = `uniform float uTime;\nattribute float aWing;\nattribute float aPhase;\n${shader.vertexShader}`.replace(
      "#include <begin_vertex>",
      `#include <begin_vertex>
  float bGlide = 0.3 + 0.7 * smoothstep(-0.2, 0.6, sin(uTime * 0.35 + aPhase * 3.0));
  transformed.y += sin(uTime * 2.4 + aPhase * 6.0) * aWing * 0.9 * bGlide;`,
    );
  };
  birdMat.customProgramCacheKey = () => "isle-bird";
  const birds = new THREE.InstancedMesh(birdGeo, birdMat, ISLE_ENV.birdCount);
  birds.name = "isle-birds";
  birds.frustumCulled = false;
  const birdPhase = new Float32Array(ISLE_ENV.birdCount);
  const birdPath = new Float32Array(ISLE_ENV.birdCount * 6);
  {
    const rng = rngFrom(fnv1a(`birds-${extent}`));
    for (let i = 0; i < ISLE_ENV.birdCount; i += 1) {
      birdPhase[i] = rng();
      const k = i * 6;
      birdPath[k] = (rng() - 0.5) * extent;
      birdPath[k + 1] = (rng() - 0.5) * extent;
      birdPath[k + 2] = extent * (0.15 + rng() * 0.3);
      birdPath[k + 3] = 1.5 + rng() * 3;
      birdPath[k + 4] = (0.035 + rng() * 0.03) * (rng() < 0.5 ? -1 : 1) * (20 / Math.max(10, extent)) ** 0.5;
      birdPath[k + 5] = rng() * Math.PI * 2;
    }
  }
  birdGeo.setAttribute("aPhase", new THREE.InstancedBufferAttribute(birdPhase, 1));
  const birdScale = 0.5 + extent * 0.006;
  let birdBaseY = 1;
  back.add(birds);

  // Motes.
  const moteGeo = own(new THREE.BufferGeometry());
  const motePos = new Float32Array(ISLE_ENV.moteCount * 3);
  const motePhase = new Float32Array(ISLE_ENV.moteCount);
  moteGeo.setAttribute("position", new THREE.BufferAttribute(motePos, 3));
  moteGeo.setAttribute("aPhase", new THREE.BufferAttribute(motePhase, 1));
  const moteUniforms = {
    uTime,
    uSize: { value: ISLE_ENV.moteSize * Math.sqrt(extent / 20) },
    uScale: { value: 600 },
    uColor: { value: new THREE.Color(C.mote) },
  };
  const moteMat = own(new THREE.ShaderMaterial({
    vertexShader: MOTE_VERTEX,
    fragmentShader: MOTE_FRAGMENT,
    uniforms: moteUniforms,
    transparent: true,
    depthWrite: false,
  }));
  const motes = new THREE.Points(moteGeo, moteMat);
  motes.name = "isle-motes";
  motes.frustumCulled = false;
  motes.renderOrder = 3;
  back.add(motes);

  // ---------------------------------------------------------------- structure

  // Flora: three instanced meshes made once (grown only when a build needs more) and filled from
  // per-island blocks cached by id: each block holds the island's tufts, flowers and trees at a
  // unit radius (rotation and size in the matrix, the place on the grass as a fraction of the
  // radius), so a build copies blocks and a move or a change of size only shifts translations.
  const floraCache = new Map(); // island id -> { r, tuft, flower, tree } (each { n, mat, col, off })
  function disposeFlora() {
    if (!flora) {
      return;
    }
    for (const mesh of [flora.tufts, flora.flowers, flora.trees]) {
      root.remove(mesh);
      mesh.dispose();
    }
    flora = null;
  }

  function scatterMesh(geo, mat, count, name, old) {
    if (old && old.instanceMatrix.count >= count) {
      return old;
    }
    if (old) {
      root.remove(old);
      old.dispose();
    }
    const mesh = new THREE.InstancedMesh(geo, mat, Math.max(16, count));
    mesh.name = name;
    mesh.frustumCulled = false;
    mesh.receiveShadow = true;
    mesh.setColorAt(0, _c.set(1, 1, 1));
    mesh.count = 0;
    root.add(mesh);
    return mesh;
  }

  // one island's block of n items at unit radius (the same random sequence per id as before:
  // the first k items of a longer block are the k items of a shorter one)
  function block(n) { return { n, mat: new Float32Array(n * 16), col: new Float32Array(n * 3), off: new Float32Array(n * 3) }; }
  function islandFlora(isl, nTuft, nFlower, nTree) {
    const old = floraCache.get(isl.id);
    if (old && old.tuft.n >= nTuft && old.flower.n >= nFlower && old.tree.n >= nTree) {
      return old;
    }
    const r = isl.r;
    const rng = rngFrom(fnv1a(`scatter-${isl.id}`));
    const sizeK = Math.min(1.3, Math.max(0.7, 0.6 + r * 0.25));
    const out = { tuft: block(nTuft), flower: block(nFlower), tree: block(nTree) };
    const fill = (b, j, rad, ang, scale, colors) => {
      b.off[j * 3] = (Math.cos(ang) * rad) / Math.max(1e-3, r);
      b.off[j * 3 + 1] = 0;
      b.off[j * 3 + 2] = (Math.sin(ang) * rad) / Math.max(1e-3, r);
      _e.set(0, rng() * Math.PI * 2, 0);
      _q.setFromEuler(_e);
      _m.compose(_p.set(0, 0, 0), _q, _s.set(scale, scale, scale));
      _m.toArray(b.mat, j * 16);
      colors[Math.floor(rng() * colors.length)].toArray(b.col, j * 3);
    };
    for (let t = 0; t < nTuft; t += 1) {
      const rad = r * Math.sqrt(0.25 + rng() * 0.52);
      fill(out.tuft, t, rad, rng() * Math.PI * 2, sizeK * (0.75 + rng() * 0.5), grassTints);
    }
    for (let t = 0; t < nFlower; t += 1) {
      const rad = r * Math.sqrt(0.25 + rng() * 0.5);
      fill(out.flower, t, rad, rng() * Math.PI * 2, sizeK * (0.8 + rng() * 0.4), flowerColors);
    }
    const a0 = rng() * Math.PI * 2;
    for (let t = 0; t < nTree; t += 1) {
      const rad = r * (0.62 + rng() * 0.18);
      const ang = a0 + (t * Math.PI * 2) / 3 + (rng() - 0.5) * 0.6;
      fill(out.tree, t, rad, ang, sizeK * (0.85 + rng() * 0.45), treeTints);
    }
    floraCache.set(isl.id, out);
    return out;
  }
  const grassTints = ISLE_ENV.grassTints.map((h) => new THREE.Color(h));
  const flowerColors = ISLE_ENV.flowerColors.map((h) => new THREE.Color(h));
  const treeTints = ISLE_ENV.treeTints.map((h) => new THREE.Color(h));
  const span = { counts: new Int32Array(0), flowers: new Int32Array(0), trees: new Int32Array(0) };

  function buildFlora(list) {
    const factor = TIERS[tier].flora;
    if (span.counts.length < list.length) {
      span.counts = new Int32Array(list.length * 2);
      span.flowers = new Int32Array(list.length * 2);
      span.trees = new Int32Array(list.length * 2);
    }
    const { counts, flowers: flowerCounts, trees: treeCounts } = span;
    let raw = 0;
    for (let i = 0; i < list.length; i += 1) {
      const r = list[i].r;
      raw += Math.PI * r * r * 0.52 * ISLE_ENV.grassDensity;
    }
    const k = raw > 0 ? Math.min(factor, (ISLE_ENV.grassCap * factor) / raw) : 0;
    let nTuft = 0;
    let nFlower = 0;
    let nTree = 0;
    for (let i = 0; i < list.length; i += 1) {
      const r = list[i].r;
      const rng = rngFrom(fnv1a(`flora-${list[i].id}`));
      counts[i] = Math.round(Math.PI * r * r * 0.52 * ISLE_ENV.grassDensity * k);
      flowerCounts[i] = Math.round(counts[i] * ISLE_ENV.flowerRatio);
      // a building or a work deck fills the front of its cap: no trees there
      treeCounts[i] = r > ISLE_ENV.treeMinRadius && !list[i].bare ? Math.floor(rng() * 4) : 0;
      nTuft += counts[i];
      nFlower += flowerCounts[i];
      nTree += treeCounts[i];
    }
    const prev = flora;
    flora = {
      tufts: scatterMesh(tuftGeo, tuftMat, Math.max(nTuft, ISLE_ENV.grassCap + 256), "isle-grass", prev && prev.tufts),
      flowers: scatterMesh(flowerGeo, flowerMat, Math.max(nFlower, Math.ceil(ISLE_ENV.grassCap * ISLE_ENV.flowerRatio) + 256), "isle-flowers", prev && prev.flowers),
      trees: scatterMesh(treeGeo, treeMat, Math.max(nTree, 3 * list.length + 96), "isle-trees", prev && prev.trees),
      parts: [],
    };
    flora.trees.castShadow = true;
    const sets = [[flora.tufts, "tuft", counts], [flora.flowers, "flower", flowerCounts], [flora.trees, "tree", treeCounts]];
    for (const [mesh, name, per] of sets) {
      const a = mesh.instanceMatrix.array;
      const c = mesh.instanceColor.array;
      let j = 0;
      const part = { mesh, idx: [], blocks: [], from: [], n: [] };
      for (let i = 0; i < list.length; i += 1) {
        const n = per[i];
        if (!n) {
          continue;
        }
        const b = islandFlora(list[i], counts[i], flowerCounts[i], treeCounts[i])[name];
        a.set(b.mat.subarray(0, n * 16), j * 16);
        c.set(b.col.subarray(0, n * 3), j * 3);
        part.idx.push(i);
        part.blocks.push(b);
        part.from.push(j);
        part.n.push(n);
        j += n;
      }
      mesh.count = j;
      flora.parts.push(part);
    }
    moveFlora(list);
    for (const mesh of [flora.tufts, flora.flowers, flora.trees]) {
      mesh.instanceColor.clearUpdateRanges();
      if (mesh.count) {
        mesh.instanceColor.addUpdateRange(0, mesh.count * 3);
        mesh.instanceColor.needsUpdate = true;
      }
    }
  }

  // every item's place: its island's place plus its offset scaled by the island's radius now
  function moveFlora(list) {
    if (!flora) {
      return;
    }
    for (const part of flora.parts) {
      const a = part.mesh.instanceMatrix.array;
      for (let p = 0; p < part.idx.length; p += 1) {
        const isl = list[part.idx[p]];
        const off = part.blocks[p].off;
        const r = isl.r;
        let at = part.from[p] * 16;
        for (let q = 0; q < part.n[p]; q += 1, at += 16) {
          a[at + 12] = isl.x + off[q * 3] * r;
          a[at + 13] = isl.y + off[q * 3 + 1];
          a[at + 14] = isl.z + off[q * 3 + 2] * r;
        }
      }
      const m = part.mesh.instanceMatrix;
      m.clearUpdateRanges();
      if (part.mesh.count) {
        m.addUpdateRange(0, part.mesh.count * 16);
        m.needsUpdate = true;
      }
    }
  }

  function placeFalls(list) {
    let n = 0;
    for (let i = 0; i < list.length && n < maxFalls; i += 1) {
      const isl = list[i];
      if (!isl.falls) {
        continue;
      }
      const mesh = fallMeshes[n];
      let dx = isl.x;
      let dz = isl.z;
      const len = Math.hypot(dx, dz);
      if (len < 1e-3) {
        dx = 1;
        dz = 0;
      } else {
        dx /= len;
        dz /= len;
      }
      const r = isl.r;
      const arc = 0.32 * r;
      const drop = Math.max(0.5, isl.y - seaY - arc + 0.15);
      const rx = isl.x + dx * r * 0.93;
      const rz = isl.z + dz * r * 0.93;
      const top = isl.y + 0.01;
      mesh.visible = true;
      mesh.position.set(rx, top, rz);
      mesh.rotation.set(0, Math.atan2(-dz, dx), 0);
      mesh.material.uniforms.uR.value = r;
      mesh.material.uniforms.uDrop.value = drop;
      const fx = 0.2 * r + (drop) * 0.05;
      for (let k = 0; k < 3; k += 1) {
        const side = (k - 1) * r * 0.12;
        const s = r * (0.06 + (k % 2) * 0.025);
        setInstance(lips, n * 3 + k, rx + dx * r * 0.06 - dz * side, top + s * 0.3, rz + dz * r * 0.06 + dx * side, 0, k, 0, s, s * 0.6, s);
      }
      for (let k = 0; k < 5; k += 1) {
        const ang = (k / 5) * Math.PI * 2 + n;
        const spread = r * 0.35;
        const ox = fx + Math.cos(ang) * spread * 0.6;
        const oz = Math.sin(ang) * spread;
        const s = r * (0.28 + (k % 3) * 0.08);
        setInstance(mists, n * 5 + k, rx + dx * ox - dz * oz, seaY + s * 0.2, rz + dz * ox + dx * oz, 0, k * 1.3, 0, s, s * 0.7, s);
      }
      n += 1;
    }
    for (let i = n; i < maxFalls; i += 1) {
      fallMeshes[i].visible = false;
    }
    lips.count = n * 3;
    mists.count = TIERS[tier].mist ? n * 5 : 0;
    mists.visible = mists.count > 0;
    lips.visible = lips.count > 0;
    lips.instanceMatrix.needsUpdate = true;
    mists.instanceMatrix.needsUpdate = true;
    falls = n;
  }

  function placeLife(list) {
    let sumY = 0;
    for (const isl of list) {
      sumY += isl.y;
    }
    birdBaseY = list.length ? sumY / list.length : 0;
    const rng = rngFrom(fnv1a(`life-${list.length}`));
    const n = ISLE_ENV.moteCount;
    for (let i = 0; i < n; i += 1) {
      const isl = list.length ? list[i % list.length] : { x: 0, y: 0, z: 0, r: 1 };
      const a = rng() * Math.PI * 2;
      const d = (isl.r + 0.4) * Math.sqrt(rng()) * 1.2;
      motePos[i * 3] = isl.x + Math.cos(a) * d;
      motePos[i * 3 + 1] = isl.y + 0.3 + rng() * (1.2 + isl.r * 0.6);
      motePos[i * 3 + 2] = isl.z + Math.sin(a) * d;
      motePhase[i] = rng();
    }
    moteGeo.attributes.position.needsUpdate = true;
    moteGeo.attributes.aPhase.needsUpdate = true;
    moteGeo.computeBoundingSphere();
    let p = 0;
    for (let tries = 0; tries < ISLE_ENV.puffCount * 6 && p < ISLE_ENV.puffCount; tries += 1) {
      const a = rng() * Math.PI * 2;
      const d = Math.sqrt(rng()) * extent * 0.95;
      const x = Math.cos(a) * d;
      const z = Math.sin(a) * d;
      const s = cloudSize * (0.25 + rng() * 0.2);
      let clear = true;
      for (const isl of list) {
        if (Math.hypot(isl.x - x, isl.z - z) < isl.r + s * 1.6) {
          clear = false;
          break;
        }
      }
      if (!clear) {
        continue;
      }
      setInstance(puffs, p, x, seaY * (0.3 + rng() * 0.45), z, 0, rng() * 6, 0, s, s * 0.8, s);
      p += 1;
    }
    puffs.count = p;
    puffs.visible = p > 0;
    puffs.instanceMatrix.needsUpdate = true;
  }

  function sameStructure(list) {
    if (list.length !== prevIds.length) {
      return false;
    }
    for (let i = 0; i < list.length; i += 1) {
      const isl = list[i];
      if (isl.id !== prevIds[i] || Boolean(isl.falls) !== prevFalls[i] || Math.abs(isl.r - prevR[i]) > prevR[i] * 0.35) {
        return false;
      }
    }
    return true;
  }

  function remember(list) {
    prevIds = list.map((isl) => isl.id);
    prevFalls = list.map((isl) => Boolean(isl.falls));
    prevR = Float32Array.from(list, (isl) => isl.r);
    prevPos = new Float32Array(list.length * 3);
    prevRc = new Float32Array(list.length);
    storePositions(list);
  }

  function storePositions(list) {
    for (let i = 0; i < list.length; i += 1) {
      prevRc[i] = list[i].r;
      prevPos[i * 3] = list[i].x;
      prevPos[i * 3 + 1] = list[i].y;
      prevPos[i * 3 + 2] = list[i].z;
    }
  }

  function moved(list) {
    for (let i = 0; i < list.length; i += 1) {
      if (prevPos[i * 3] !== list[i].x || prevPos[i * 3 + 1] !== list[i].y || prevPos[i * 3 + 2] !== list[i].z || prevRc[i] !== list[i].r) {
        return true;
      }
    }
    return false;
  }

  function rebuild(list) {
    buildFlora(list);
    placeFalls(list);
    placeLife(list);
    remember(list);
  }

  function applyTier() {
    const t = TIERS[tier];
    sea.setTier(tier);
    birds.visible = t.birds;
    motes.visible = t.motes > 0;
    moteGeo.setDrawRange(0, Math.round(ISLE_ENV.moteCount * t.motes));
    mists.count = t.mist ? (falls || 0) * 5 : 0;
    mists.visible = mists.count > 0;
  }

  // ---------------------------------------------------------------- per frame

  const camera = stage.camera;
  function frame() {
    if (camera) {
      const h = typeof window !== "undefined" ? window.innerHeight * (window.devicePixelRatio || 1) : 800;
      moteUniforms.uScale.value = camera.projectionMatrix.elements[5] * h * 0.5;
    }
    if (birds.visible) {
      const time = uTime.value;
      for (let i = 0; i < ISLE_ENV.birdCount; i += 1) {
        const k = i * 6;
        const speed = birdPath[k + 4];
        const a = birdPath[k + 5] + time * speed;
        const R = birdPath[k + 2];
        const x = birdPath[k] + Math.cos(a) * R;
        const z = birdPath[k + 1] + Math.sin(a) * R;
        const y = birdBaseY + birdPath[k + 3] + Math.sin(time * 0.21 + i) * 0.4;
        const sign = speed < 0 ? -1 : 1;
        const tx = -Math.sin(a) * sign;
        const tz = Math.cos(a) * sign;
        setInstance(birds, i, x, y, z, 0, Math.atan2(tx, tz), -0.22 * sign, birdScale, birdScale, birdScale);
      }
      birds.instanceMatrix.needsUpdate = true;
    }
  }
  const off = stage.onFrame ? stage.onFrame(frame) : null;
  applyTier();
  frame();

  // ---------------------------------------------------------------- API

  return {
    object: root,
    backdrop: back,
    setIslands(list) {
      const next = Array.isArray(list) ? list : [];
      if (sameStructure(next)) {
        if (moved(next)) {
          moveFlora(next);
          placeFalls(next);
          storePositions(next);
        }
        islands = next;
        return;
      }
      islands = next;
      rebuild(next);
    },
    setTier(name) {
      const nextTier = TIERS[name] ? name : "high";
      if (nextTier === tier) {
        return;
      }
      tier = nextTier;
      applyTier();
      if (islands.length) {
        buildFlora(islands);
        placeFalls(islands);
      }
    },
    dispose() {
      if (typeof off === "function") {
        off();
      }
      disposeFlora();
      sea.dispose();
      for (const mesh of [puffs, lips, mists, birds]) {
        mesh.dispose();
      }
      for (const thing of owned) {
        thing.dispose();
      }
      if (root.parent) {
        root.parent.remove(root);
      }
      back.removeFromParent();
      root.clear();
      back.clear();
    },
  };
}
