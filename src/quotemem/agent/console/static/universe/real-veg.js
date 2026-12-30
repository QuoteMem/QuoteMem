/* The real skin's trees, shrubs, hedges and grass (imported by real.js
   or real-env.js). Everything is grown and drawn in code at load: no model or texture files.

   createVegetation({ renderer, camera, parent, scene, sun, quality, keep, culler, grower, arrivals, seed })
     parent: the group the plants stand in (its local units are metres, y up, ground at y = 0).
     sun: the scene's directional sun light (its direction drives the baked crown light).
   → veg with
     plant({ trees, shrubs, hedges, planters, lawn }) → Promise, resolved once every plant is in
       trees:    [{ x, y?, z, kind?, role?, scale?, yaw? }] y: the ground under it (default 0); kind:
                 plane | lime | maple | birch; role: plaza | street | park picks a kind when none is given
       shrubs:   [{ x, z, scale?, yaw? }]
       hedges:   [{ x0, z0, x1, z1 }] a clipped hedge along each segment
       planters: [{ x, z, yaw?, w?, d? }] a stone trough with a shrub in it
       lawn:     { inside(x, z), x0, z0, x1, z1 } grass tufts near the camera where inside is true
     frame(dt, t, reduced)  wind and the level of detail; call once a frame before rendering
     stats() → { trees, templates, draws, triangles, genMs, lod: [near, mid, far] }
     dispose()

   Trees come from a few grown templates per kind, each drawn as instanced meshes at three levels
   of detail: full (every leaf, bark tubes down to twigs, casting shadows), reduced (a third of the
   leaves, enlarged; limbs only) and far (an impostor: the tree rendered from 24 directions into an
   atlas under the scene's own sun and sky, then drawn as a camera-facing card).

   The leaves' light: the sky's occlusion and the low sun's transmittance through the crown are
   baked per leaf (real-veg-grow.js), so a crown shades itself at any distance; leaves pass light
   when lit from behind (yellow-green, weaker through the veins), their undersides are paler, and
   their alpha keeps its coverage over the mip chain (real-veg-tex.js), cut with alpha to coverage
   when the frame is multisampled. Wind moves the trunk, each limb on its own phase and each leaf. */

import * as THREE from "./three.js";
import { SPECIES, SUN_BINS, hashString } from "./real-veg-grow.js";
import { createCuller } from "./real-cull.js";
import { LEAF_CLEARANCE } from "./real-edge.js";

const TAU = Math.PI * 2;
const UP = new THREE.Vector3(0, 1, 0);
// level of detail: full within NEAR metres (at most MAX_NEAR trees), reduced within MID
const LOD_DIST = { high: [60, 200], medium: [45, 160], low: [30, 120] };
const MAX_NEAR = { high: 24, medium: 16, low: 10 };
const SMALL_DIST = { high: 90, medium: 65, low: 45 }; // shrubs and hedges are drawn within this
// grown variants per kind: the plaza's plane trees vary most
const VARIANTS = {
  high: { plane: 3, lime: 2, maple: 2, birch: 2 },
  medium: { plane: 2, lime: 2, maple: 1, birch: 1 },
  low: { plane: 1, lime: 1, maple: 1, birch: 1 },
};
const IMP_VIEWS = 8; const IMP_ROWS = [0.12, 0.5, 0.95]; // azimuths, elevations (rad)
const KIND_BY_ROLE = { plaza: ["plane", "plane", "lime"], street: ["plane", "lime", "plane", "maple"], park: ["maple", "lime", "birch", "plane", "birch"] };

/* Shaders ---- */
const WIND_PARS = /* glsl */ `
  attribute vec4 aWind; attribute vec4 aSunA; attribute vec4 aSunB;
  uniform float uTime; uniform vec3 uWind; uniform vec3 uSunLocal;
  varying float vSkyAO; varying float vSunT;
  float qmBin(int i) { return i < 4 ? aSunA[i] : aSunB[i - 4]; }`;
// wind: the trunk bends with gusts that roll across the ground, each limb sways on its own phase,
// each leaf's tip flutters along its normal; the baked sun light is read at the sun's bearing
// seen from this instance (its own turn undone)
const WIND_MAIN = /* glsl */ `
  #ifdef USE_INSTANCING
    mat3 qmRot = mat3(instanceMatrix);
    vec2 qmAt = instanceMatrix[3].xz;
  #else
    mat3 qmRot = mat3(1.0);
    vec2 qmAt = vec2(0.0);
  #endif
  float qmSeed = fract(sin(dot(qmAt, vec2(12.9898, 78.233))) * 43758.5453);
  vec3 qmWd = normalize(transpose(qmRot) * vec3(uWind.x, 0.0, uWind.y));
  float qmGust = 0.6 + 0.4 * sin(uTime * 0.42 - dot(qmAt, vec2(uWind.x, uWind.y)) * 0.045) * (0.7 + 0.3 * sin(uTime * 0.17 + qmSeed * 6.0));
  float qmA = uWind.z * qmGust;
  float qmY = max(position.y, 0.0) / 10.0;
  float qmTrunk = qmA * 0.06 * qmY * qmY * (0.8 + 0.5 * sin(uTime * 0.83 + qmSeed * 6.283));
  float qmPh = aWind.x * 6.283 + qmSeed * 6.283;
  float qmLimb = qmA * aWind.y * 0.09 * (0.7 * sin(uTime * 1.6 + qmPh) + 0.3 * sin(uTime * 2.7 + qmPh * 1.7));
  float qmTip = step(0.5, aWind.w);
  float qmLeaf = qmA * qmTip * 0.03 * sin(uTime * (7.0 + 4.0 * fract(aWind.w * 7.0)) + fract(aWind.w) * 6.283 + qmPh);
  transformed += qmWd * (qmTrunk + qmLimb) + vec3(0.0, qmLimb * 0.3, 0.0) + objectNormal * qmLeaf;
  vSkyAO = aWind.z;
  vec3 qmL = transpose(qmRot) * uSunLocal;
  float qmAz = atan(qmL.z, qmL.x) / 6.2831853 * ${SUN_BINS.toFixed(1)};
  qmAz = mod(qmAz + ${SUN_BINS.toFixed(1)}, ${SUN_BINS.toFixed(1)});
  int qmI = int(floor(qmAz)); float qmF = qmAz - float(qmI);
  vSunT = mix(qmBin(qmI), qmBin(int(mod(float(qmI + 1), ${SUN_BINS.toFixed(1)}))), qmF);`;

function plantMaterial(opts) {
  const { leaf, map, normalMap, uniforms, baked } = opts;
  const m = new THREE.MeshStandardMaterial({
    map, normalMap, roughness: leaf ? 0.5 : 0.93, metalness: 0,
    side: leaf ? THREE.DoubleSide : THREE.FrontSide, alphaTest: leaf ? 0.5 : 0,
    vertexColors: Boolean(leaf), color: leaf ? new THREE.Color(1.5, 1.5, 1.5) : new THREE.Color(1, 1, 1),
    normalScale: leaf ? new THREE.Vector2(0.6, 0.6) : new THREE.Vector2(1.1, 1.1), envMapIntensity: leaf ? 0.9 : 0.7,
  });
  m.alphaToCoverage = Boolean(leaf && opts.a2c);
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, uniforms, { uBaked: { value: baked ? 1 : 0 }, uTrans: { value: leaf ? 1.0 : 0 } });
    sh.vertexShader = (leaf ? "invariant gl_Position;\n" : "") + sh.vertexShader
      .replace("#include <common>", "#include <common>\n" + WIND_PARS)
      .replace("#include <begin_vertex>", "#include <begin_vertex>\n" + WIND_MAIN);
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", `#include <common>
        varying float vSkyAO; varying float vSunT; uniform float uBaked; uniform float uTrans; uniform float uDebug;
        vec3 qmTransColor; float qmSunT;`)
      .replace("#include <map_fragment>", `#include <map_fragment>
        ${leaf ? `if (!gl_FrontFacing) { diffuseColor.rgb = mix(diffuseColor.rgb, vec3(dot(diffuseColor.rgb, vec3(0.3, 0.59, 0.11))), 0.25) * vec3(1.18, 1.22, 1.05); }` : ""}`)
      .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>
        ${leaf ? "roughnessFactor = gl_FrontFacing ? roughnessFactor : 0.8;" : ""}`)
      .replace("#include <lights_fragment_begin>", `
        ${leaf ? "qmTransColor = pow(diffuseColor.rgb, vec3(0.85)) * vec3(1.6, 1.7, 0.5) * uTrans * texture2D(normalMap, vNormalMapUv).a;" : "qmTransColor = vec3(0.0);"}
        qmSunT = mix(1.0, vSunT, uBaked);
        #include <lights_fragment_begin>`)
      .replace(/RE_Direct\( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight \);/g,
        `directLight.color *= qmSunT;
        RE_Direct( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight );
        { float qmBack = saturate(-dot(geometryNormal, directLight.direction) * 0.75 + 0.25);
          float qmFwd = pow(saturate(dot(-geometryViewDir, directLight.direction)), 3.0);
          reflectedLight.directDiffuse += directLight.color * qmTransColor * qmBack * (0.5 + 2.4 * qmFwd); }`)
      .replace("#include <aomap_fragment>", `#include <aomap_fragment>
        { float qmAO = mix(0.2, 1.0, vSkyAO);
          #if defined( USE_ENVMAP ) && defined( STANDARD )
          reflectedLight.indirectDiffuse += qmTransColor * getIBLIrradiance( -geometryNormal ) * RECIPROCAL_PI * 0.7 * mix(0.06, 1.0, vSunT);
          #endif
          reflectedLight.indirectDiffuse *= qmAO; reflectedLight.indirectSpecular *= qmAO * qmAO; }`)
      .replace("#include <dithering_fragment>", `#include <dithering_fragment>
        if (uDebug > 0.5) { gl_FragColor = vec4(vec3(uDebug < 1.5 ? vSunT : vSkyAO), 1.0); }`);
  };
  m.customProgramCacheKey = () => "real-veg-" + (leaf ? "leaf" : "bark") + (baked ? "-b" : "") + (m.alphaToCoverage ? "-a" : "");
  return m;
}
// the leaves' depth alone, drawn before them with the same cut edges: each leaf is then shaded only where
// it is the one in front (a crown is many leaves deep)
function leafFront(map, uniforms, a2c) {
  const m = plantDepth(map, uniforms, true);
  m.depthPacking = THREE.BasicDepthPacking; m.colorWrite = false; m.alphaToCoverage = a2c;
  const own = m.onBeforeCompile;
  m.onBeforeCompile = (sh) => {
    own(sh);
    sh.vertexShader = "invariant gl_Position;\nvarying vec3 vEye;\n" + sh.vertexShader
      .replace("#include <project_vertex>", "#include <project_vertex>\n vEye = mvPosition.xyz;");
    sh.fragmentShader = "varying vec3 vEye;\n" + LEAF_CLEARANCE + "\n" + sh.fragmentShader
      .replace("#include <alphatest_fragment>", "#include <alphatest_fragment>\n clearView(vEye);");
    sh.fragmentShader = sh.fragmentShader.replace("gl_FragColor = vec4( vec3( 1.0 - fragCoordZ ), opacity );", "gl_FragColor = vec4( vec3( 1.0 - fragCoordZ ), diffuseColor.a );");
  };
  m.customProgramCacheKey = () => "real-veg-front" + (a2c ? "-a" : "");
  return m;
}
function plantDepth(map, uniforms, leaf) {
  const m = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, map: leaf ? map : null, alphaTest: leaf ? 0.5 : 0, side: leaf ? THREE.DoubleSide : THREE.FrontSide });
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, uniforms);
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", "#include <common>\n" + WIND_PARS)
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvec3 objectNormal = normal;\n" + WIND_MAIN);
  };
  m.customProgramCacheKey = () => "real-veg-depth-" + (leaf ? "leaf" : "bark");
  return m;
}
// park grass: a stack of shells over the lawn, each a slice through a field of tapering strands
// (one per 1.6 cm cell, its own height and lean); a strand's slice is drawn where the shell cuts it.
// Where a cell is smaller than a pixel, a shell keeps the strands' expected coverage as a stable
// screen-space dither instead. The base is dark and the tips light; tips lit from behind glow;
// the wind sways the upper shells; a mask keeps the grass on the lawn.
const SHELLS = 14;
function grassMaterial(uniforms, extra) {
  const m = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.88, metalness: 0, envMapIntensity: 0.75 });
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, uniforms, extra);
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", `#include <common>
        uniform float uTime; uniform vec3 uWind; uniform float uShellH; uniform vec3 uCenter; varying float vQmT; varying vec2 vQmXZ;`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        vQmT = float(gl_InstanceID) / ${(SHELLS - 1).toFixed(1)};
        vQmXZ = transformed.xz;
        float qmG = 0.55 + 0.45 * sin(uTime * 1.1 - dot(transformed.xz, uWind.xy) * 0.35) * sin(uTime * 0.37 + transformed.x * 0.05);
        transformed.y += vQmT * uShellH;
        transformed.xz += uWind.xy * uWind.z * qmG * vQmT * vQmT * 0.03;`);
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", `#include <common>
        uniform sampler2D uMask; uniform vec4 uBox; uniform vec3 uCenter; varying float vQmT; varying vec2 vQmXZ; float qmTV;
        float qmH1(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
        float qmV(vec2 p) { vec2 i = floor(p); vec2 f = fract(p); f = f * f * (3.0 - 2.0 * f);
          return mix(mix(qmH1(i), qmH1(i + vec2(1, 0)), f.x), mix(qmH1(i + vec2(0, 1)), qmH1(i + vec2(1, 1)), f.x), f.y); }`)
      .replace("#include <map_fragment>", `#include <map_fragment>
        float qmMask = texture2D(uMask, (vQmXZ - uBox.xy) * uBox.zw).r;
        float qmFade = 1.0 - smoothstep(uCenter.z * 0.55, uCenter.z, distance(vQmXZ, uCenter.xy));
        vec2 qmG2 = vQmXZ / 0.016; vec2 qmId = floor(qmG2);
        vec2 qmF = fract(qmG2) - 0.5 - (vec2(qmH1(qmId), qmH1(qmId + 3.1)) - 0.5) * 0.5;
        float qmHs = 0.35 + 0.65 * qmH1(qmId + 7.7) * (0.75 + 0.5 * qmV(vQmXZ * 0.9));
        float qmR = 0.46 * (1.0 - vQmT / qmHs);
        float qmPx = length(fwidth(qmG2));
        float qmIn = step(vQmT, qmHs) * (1.0 - smoothstep(qmR - 0.5 * qmPx, qmR + 0.5 * qmPx, length(qmF)));
        // near: the strands themselves; where a strand cell is smaller than a pixel the upper shells
        // give way and the base shell shows the lawn's average (the tips seen from the side)
        float qmFar = smoothstep(0.45, 1.4, qmPx);
        float qmIgn = fract(52.9829189 * fract(dot(gl_FragCoord.xy + vQmT * 17.0, vec2(0.06711056, 0.00583715))));
        float qmA = (vQmT < 0.01 ? 1.0 : qmIn * (1.0 - qmFar)) * qmFade; // beyond the strands: the lawn below
        if (qmA * qmMask <= qmIgn * 0.98 + 0.01) { discard; }
        qmTV = vQmT < 0.01 ? mix(0.0, 0.6, qmFar) : vQmT;
        float qmPatch = qmV(vQmXZ * 0.12) * 0.6 + qmV(vQmXZ * 0.7) * 0.4;
        vec3 qmCol = mix(vec3(0.2, 0.27, 0.07), vec3(0.26, 0.32, 0.09), qmPatch);
        qmCol = mix(qmCol, vec3(0.34, 0.32, 0.13), smoothstep(0.62, 0.85, qmV(vQmXZ * 0.6 + 4.0)) * 0.6);
        qmCol *= 0.9 + 0.2 * qmH1(qmId + 1.3);
        diffuseColor.rgb = qmCol * mix(0.32, 1.15, qmTV);`)
      .replace(/RE_Direct\( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight \);/g,
        `RE_Direct( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight );
        { float qmFwd = pow(saturate(dot(-geometryViewDir, directLight.direction)), 3.0);
          reflectedLight.directDiffuse += directLight.color * diffuseColor.rgb * vec3(1.3, 1.35, 0.5) * qmFwd * qmTV * 0.9; }`)
      .replace("#include <aomap_fragment>", `#include <aomap_fragment>
        reflectedLight.indirectDiffuse *= mix(0.35, 1.0, qmTV);`);
  };
  m.customProgramCacheKey = () => "real-veg-grass";
  return m;
}
// the far cards: the right view of the right tree from the impostor atlas, two views blended
function impostorMaterial(atlas, uniforms, tplInfo) {
  return new THREE.ShaderMaterial({
    uniforms: THREE.UniformsUtils.merge([THREE.UniformsLib.fog, {
      uAtlas: { value: null }, uGrid: { value: new THREE.Vector2(1, 1) }, uTpl: { value: tplInfo },
    }]),
    vertexShader: /* glsl */ `
      #include <common>
      #include <fog_pars_vertex>
      attribute vec4 aImp; // the template; the rest unused
      uniform vec4 uTpl[16]; // centre height, half size, -, -
      uniform vec2 uGrid;
      varying vec2 vUv0; varying vec2 vUv1; varying float vMix;
      void main() {
        vec4 tp = uTpl[int(aImp.x)];
        float s = length(instanceMatrix[0].xyz);
        vec4 c = modelMatrix * instanceMatrix * vec4(0.0, tp.x, 0.0, 1.0);
        vec3 toCam = cameraPosition - c.xyz;
        vec3 v = normalize(transpose(mat3(modelMatrix)) * toCam);
        float az = atan(v.z, v.x); // impostors stand unturned: the view is the bearing itself
        float el = asin(clamp(v.y, -1.0, 1.0));
        float a = mod(az / 6.2831853 * ${IMP_VIEWS.toFixed(1)} + ${IMP_VIEWS.toFixed(1)} * 4.0, ${IMP_VIEWS.toFixed(1)});
        float a0 = floor(a); vMix = a - a0; float a1 = mod(a0 + 1.0, ${IMP_VIEWS.toFixed(1)});
        float row = el < ${((IMP_ROWS[0] + IMP_ROWS[1]) / 2).toFixed(3)} ? 0.0 : (el < ${((IMP_ROWS[1] + IMP_ROWS[2]) / 2).toFixed(3)} ? 1.0 : 2.0);
        float rr = floor(aImp.x / 2.0) * ${IMP_ROWS.length.toFixed(1)} + row; float cb = mod(aImp.x, 2.0) * ${IMP_VIEWS.toFixed(1)};
        vec2 q = vec2(uv.x, uv.y);
        vUv0 = (vec2(cb + a0, rr) + q) / uGrid; vUv1 = (vec2(cb + a1, rr) + q) / uGrid;
        vec3 wf = normalize(toCam);
        vec3 right = normalize(cross(vec3(0.0, 1.0, 0.0), wf));
        vec3 up = cross(wf, right);
        float hs = tp.y * s * length(modelMatrix[0].xyz);
        vec3 p = c.xyz + (right * (uv.x - 0.5) + up * (uv.y - 0.5)) * 2.0 * hs;
        vec4 mvPosition = viewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mvPosition;
        #include <fog_vertex>
      }`,
    fragmentShader: /* glsl */ `
      #include <common>
      #include <fog_pars_fragment>
      uniform sampler2D uAtlas;
      varying vec2 vUv0; varying vec2 vUv1; varying float vMix;
      void main() {
        vec4 c0 = texture2D(uAtlas, vUv0); vec4 c1 = texture2D(uAtlas, vUv1);
        vec4 c = mix(c0, c1, vMix);
        if (c.a < 0.34) discard;
        gl_FragColor = vec4(c.rgb, 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
        #include <fog_fragment>
      }`,
    fog: true,
  });
}

/* Geometry ---- */
function geometryOf(part, leaf) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(part.position, 3));
  g.setAttribute("normal", new THREE.BufferAttribute(part.normal, 3));
  g.setAttribute("uv", new THREE.BufferAttribute(part.uv, 2));
  g.setAttribute("aWind", new THREE.BufferAttribute(part.wind, 4));
  const ib = new THREE.InterleavedBuffer(part.light, SUN_BINS);
  g.setAttribute("aSunA", new THREE.InterleavedBufferAttribute(ib, 4, 0, true));
  g.setAttribute("aSunB", new THREE.InterleavedBufferAttribute(ib, 4, 4, true));
  if (leaf && part.color) { g.setAttribute("color", new THREE.BufferAttribute(part.color, 3, true)); }
  g.setIndex(new THREE.BufferAttribute(part.index, 1));
  g.computeBoundingSphere();
  return g;
}
const tris = (g) => (g.index ? g.index.count : g.attributes.position.count) / 3;

/* The vegetation ---- */
export function createVegetation({ renderer, camera, parent, scene, sun, quality = "high",
  keep = x => x, culler = createCuller(camera), grower, arrivals, seed = 7, onTree, onSolid,
  walkEye }) {
  const Q = LOD_DIST[quality] ? quality : "high";
  const group = new THREE.Group();
  group.name = "vegetation";
  group.visible = false; // until the place is in and everything here is ready (arrivals.bring, below)
  parent.add(group);
  const uniforms = {
    uWalkEye: { value: walkEye },
    uDebug: { value: 0 }, uTime: { value: 0 }, uWind: { value: new THREE.Vector3(0.8, 0.6, 1) }, uSunLocal: { value: new THREE.Vector3(0, 0.3, -1).normalize() },
  };
  const disposables = [];
  const own = (x) => { disposables.push(x); keep(x); return x; };
  let genMs = 0;
  const timed = (f) => { const t0 = performance.now(); const v = f(); genMs += performance.now() - t0; return v; };
  // everything grown is asked for at once, so the workers have it ready by the time the plants are placed
  const grown = new Map();
  const grow = (kind, variant) => { const key = kind + ":" + variant; if (!grown.has(key)) { grown.set(key, grower.run("plant", kind, hashString(key, seed))); } return grown.get(key); };
  const BARKS = ["plane", "lime", "maple", "birch"];
  const leavesMade = grower.run("leaves", seed);
  const barksMade = BARKS.map((kind) => grower.run("bark", kind, seed + kind.length));
  for (const kind in VARIANTS[Q]) { for (let v = 0; v < VARIANTS[Q][kind]; v++) { grow(kind, v); } }

  // textures, made once
  let atlasTex = null; let atlasNormal = null; const barkMats = {}; const barkMatsBaked = {}; let leafMat = null; let leafMatBaked = null;
  let leafDepth = null; let barkDepth = null; let leafPre = null;
  async function textures() {
    const a = await leavesMade;
    atlasTex = own(new THREE.DataTexture(a.levels[0].data, a.size, a.size, THREE.RGBAFormat));
    atlasTex.mipmaps = a.levels; atlasTex.generateMipmaps = false;
    atlasTex.minFilter = THREE.LinearMipmapLinearFilter; atlasTex.magFilter = THREE.LinearFilter;
    atlasTex.colorSpace = THREE.SRGBColorSpace; atlasTex.anisotropy = 4; atlasTex.flipY = false; atlasTex.needsUpdate = true;
    atlasNormal = own(new THREE.DataTexture(a.normal, a.size, a.size, THREE.RGBAFormat));
    atlasNormal.generateMipmaps = true; atlasNormal.minFilter = THREE.LinearMipmapLinearFilter; atlasNormal.magFilter = THREE.LinearFilter;
    atlasNormal.flipY = false; atlasNormal.needsUpdate = true;
    const leafOf = () => own(plantMaterial({ leaf: true, map: atlasTex, normalMap: atlasNormal, uniforms, baked: true, a2c: true }));
    leafMat = leafOf(); leafMat.depthFunc = THREE.EqualDepth; leafMat.depthWrite = false; // where leafPre put it
    leafMatBaked = leafOf(); // the impostors' bake draws a leaf on its own
    leafPre = own(leafFront(atlasTex, uniforms, true));
    leafDepth = own(plantDepth(atlasTex, uniforms, true));
    barkDepth = own(plantDepth(null, uniforms, false));
    for (const [i, kind] of BARKS.entries()) {
      const b = await barksMade[i];
      const mk = (data, srgb) => {
        const t = own(new THREE.DataTexture(data, b.size, b.size, THREE.RGBAFormat));
        t.wrapS = t.wrapT = THREE.RepeatWrapping; t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter;
        t.magFilter = THREE.LinearFilter; t.anisotropy = 4; t.flipY = false; if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
        t.needsUpdate = true; return t;
      };
      const map = mk(b.color, true); const nm = mk(b.normal, false);
      barkMats[kind] = own(plantMaterial({ leaf: false, map, normalMap: nm, uniforms, baked: false }));
      barkMatsBaked[kind] = own(plantMaterial({ leaf: false, map, normalMap: nm, uniforms, baked: true }));
    }
  }

  // templates: grown once per kind and variant
  const templates = []; const byKey = new Map();
  async function template(kind, variant) {
    const key = kind + ":" + variant;
    if (byKey.has(key)) { return byKey.get(key); }
    const made = await grow(kind, variant);
    if (byKey.has(key)) { return byKey.get(key); }
    const lods = timed(() => made.lods.map((b) => ({ bark: own(geometryOf(b.bark, false)), leaves: own(geometryOf(b.leaves, true)), stats: b.stats })));
    const tp = { key, kind, index: templates.length, lods, height: made.height, radius: lods[0].bark.boundingSphere.radius, instances: [], meshes: [] };
    // the impostor's frame: the whole tree inside a square round its middle
    const box = new THREE.Box3().setFromBufferAttribute(lods[0].leaves.attributes.position).union(new THREE.Box3().setFromBufferAttribute(lods[0].bark.attributes.position));
    tp.box = box;
    tp.center = (box.min.y + box.max.y) / 2;
    tp.half = Math.max(box.max.y - box.min.y, box.max.x - box.min.x, box.max.z - box.min.z) / 2 * 1.04;
    templates.push(tp); byKey.set(key, tp);
    return tp;
  }

  const trees = []; // every planted tree: { x, z, yaw, s, tp, lod }
  const small = []; // shrubs and hedge blocks: always the full level, hidden far away
  let grass = null; let lawn = null;
  let impostors = null; let impRT = null; let impSun = null; const tplInfo = Array.from({ length: 16 }, () => new THREE.Vector4());
  let ready = false;

  function chooseKind(t, i) {
    if (t.kind && SPECIES[t.kind]) { return t.kind; }
    const list = KIND_BY_ROLE[t.role] || KIND_BY_ROLE.park;
    return list[hashString("k" + Math.round(t.x * 10) + ":" + Math.round(t.z * 10), i) % list.length];
  }

  // the same leaves drawn first for their depth alone
  function inFront(entry) {
    const pre = new THREE.InstancedMesh(entry.mesh.geometry, leafPre, 1);
    pre.renderOrder = -1; pre.matrixAutoUpdate = false; group.add(pre);
    return entry.join(pre);
  }

  async function plant({ trees: want = [], shrubs = [], hedges = [], planters = [], lawn: lawnIn = null, before = async () => {}, shown = async () => {} } = {}) {
    const t0 = performance.now();
    await textures();

    for (let i = 0; i < want.length; i++) {
      const t = want[i];
      const kind = chooseKind(t, i);
      const h = hashString("tree" + Math.round(t.x * 10) + ":" + Math.round(t.z * 10));
      const tp = await template(kind, h % VARIANTS[Q][kind]);
      const s = (t.scale || 1) * (0.88 + ((h >>> 8) % 1000) / 1000 * 0.24);
      const yaw = t.yaw !== undefined ? t.yaw : (((h >>> 4) % 1000) / 1000) * TAU;
      const tr = { x: t.x, y: t.y || 0, z: t.z, yaw, s, tp, lod: -1, d: 0 };
      trees.push(tr); tp.instances.push(tr);
      if (onTree) {
        placeOf(tr);
        onTree(t.source ?? t, tr, tp.height * s);
      }
    }
    // per template: instanced meshes at the two geometric levels
    for (const tp of templates) {
      const n = tp.instances.length;
      if (!n) { continue; }
      tp.meshes = tp.lods.map((lod, l) => {
        const bark = new THREE.InstancedMesh(lod.bark, barkMats[tp.kind], n);
        const leaves = new THREE.InstancedMesh(lod.leaves, leafMat, n);
        for (const m of [bark, leaves]) { m.count = 0; m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); m.matrixAutoUpdate = false; group.add(m); }
        bark.castShadow = l === 0; leaves.castShadow = l === 0; bark.receiveShadow = true; leaves.receiveShadow = false;
        bark.customDepthMaterial = barkDepth; leaves.customDepthMaterial = leafDepth;
        return { bark: culler.watch(bark), leaves: inFront(culler.watch(leaves)) };
      });
    }
    // shrubs, planters and hedges: grown templates too, always near
    const shrubTps = [];
    for (let v = 0; v < 3; v++) { shrubTps.push(await template("shrub", v)); }
    const hedgeTp = hedges.length ? await template("hedge", 0) : null;
    const smallPlace = [];
    shrubs.forEach((s, i) => smallPlace.push({ tp: shrubTps[i % 3], x: s.x, y: 0, z: s.z, yaw: s.yaw !== undefined ? s.yaw : i * 2.1, s: (s.scale || 1) * (0.85 + 0.3 * ((i * 0.618) % 1)) }));
    const stone = own(new THREE.MeshStandardMaterial({ color: 0x7c766d, roughness: 0.9, metalness: 0 }));
    stone.onBeforeCompile = (sh) => {
      sh.vertexShader = sh.vertexShader.replace("#include <common>", "#include <common>\nvarying vec3 vQmP;").replace("#include <worldpos_vertex>", "#include <worldpos_vertex>\nvQmP = (modelMatrix * instanceMatrix * vec4(transformed, 1.0)).xyz;");
      sh.fragmentShader = sh.fragmentShader.replace("#include <common>", `#include <common>
        varying vec3 vQmP; float qmH(vec3 p) { return fract(sin(dot(floor(p), vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
        float qmN(vec3 p) { vec3 i = floor(p); vec3 f = fract(p); f = f * f * (3.0 - 2.0 * f);
          return mix(mix(mix(qmH(i), qmH(i + vec3(1,0,0)), f.x), mix(qmH(i + vec3(0,1,0)), qmH(i + vec3(1,1,0)), f.x), f.y),
                     mix(mix(qmH(i + vec3(0,0,1)), qmH(i + vec3(1,0,1)), f.x), mix(qmH(i + vec3(0,1,1)), qmH(i + vec3(1,1,1)), f.x), f.y), f.z); }`)
        .replace("#include <color_fragment>", `#include <color_fragment>
          float qmS = qmN(vQmP * 9.0) * 0.5 + qmN(vQmP * 31.0) * 0.3 + qmN(vQmP * 2.3) * 0.2;
          diffuseColor.rgb *= 0.8 + 0.32 * qmS;
          // weathering: rain streaks down the sides, damp and moss at the foot
          diffuseColor.rgb *= 1.0 - 0.16 * smoothstep(0.55, 0.9, qmN(vec3(vQmP.x * 14.0, vQmP.y * 1.5, vQmP.z * 14.0)));
          diffuseColor.rgb = mix(diffuseColor.rgb, diffuseColor.rgb * vec3(0.72, 0.8, 0.62), 1.0 - smoothstep(0.0, 0.14, vQmP.y));`);
    };
    stone.customProgramCacheKey = () => "real-veg-stone";
    const troughs = [];
    planters.forEach((p, i) => {
      const w = p.w || 1.6; const d = p.d || 0.7; const yaw = p.yaw || 0;
      troughs.push({ x: p.x, z: p.z, w, d, yaw });
      const c = Math.cos(yaw); const s = Math.sin(yaw);
      for (let k = -1; k <= 1; k += 2) {
        const ox = (k * w) / 4;
        smallPlace.push({ tp: shrubTps[(i + k + 3) % 3], x: p.x + c * ox, y: 0.45, z: p.z - s * ox, yaw: yaw + k, s: 0.55 + 0.1 * ((i * 0.37) % 1) });
      }
    });
    if (hedgeTp) {
      for (const h of hedges) {
        const len = Math.hypot(h.x1 - h.x0, h.z1 - h.z0); const n = Math.max(1, Math.round(len / 2.1));
        const yaw = -Math.atan2(h.z1 - h.z0, h.x1 - h.x0);
        for (let i = 0; i < n; i++) {
          const t = (i + 0.5) / n;
          smallPlace.push({ tp: hedgeTp, x: h.x0 + (h.x1 - h.x0) * t, y: 0, z: h.z0 + (h.z1 - h.z0) * t, yaw: yaw + (i % 2 ? Math.PI : 0), s: 1, sx: len / n / 2.1 });
        }
      }
    }
    const groups = new Map();
    for (const p of smallPlace) { if (!groups.has(p.tp)) { groups.set(p.tp, []); } groups.get(p.tp).push(p); }
    const m4 = new THREE.Matrix4(); const q = new THREE.Quaternion(); const v = new THREE.Vector3(); const sc = new THREE.Vector3();
    for (const [tp, list] of groups) {
      const lod = tp.lods[0];
      const bark = new THREE.InstancedMesh(lod.bark, barkMatsBaked.maple, list.length);
      const leaves = new THREE.InstancedMesh(lod.leaves, leafMat, list.length);
      list.forEach((p) => { p.m = new THREE.Matrix4().compose(new THREE.Vector3(p.x, p.y, p.z), new THREE.Quaternion().setFromAxisAngle(UP, p.yaw), new THREE.Vector3(p.s * (p.sx || 1), p.s, p.s)); });
      for (const m of [bark, leaves]) { m.count = 0; m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); m.matrixAutoUpdate = false; m.castShadow = !(tp === hedgeTp && m === leaves); m.receiveShadow = m === bark; group.add(m); }
      bark.customDepthMaterial = barkDepth; leaves.customDepthMaterial = leafDepth;
      small.push({ bark: culler.watch(bark), leaves: inFront(culler.watch(leaves)), list });
    }
    // a hedge's dense inside: dark leaves and twigs you never see through
    const cores = smallPlace.filter((p) => p.tp === hedgeTp);
    if (cores.length) {
      const core = new THREE.InstancedMesh(own(new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0)), own(new THREE.MeshStandardMaterial({ color: 0x2a3a1a, roughness: 1, metalness: 0, envMapIntensity: 0.5 })), cores.length);
      cores.forEach((p, i) => { m4.compose(v.set(p.x, 0, p.z), q.setFromAxisAngle(UP, p.yaw), sc.set(2.1 * (p.sx || 1) * 0.9, hedgeTp.height * 0.78, SPECIES.hedge.width * 0.55)); core.setMatrixAt(i, m4); });
      onSolid?.(core);
      core.castShadow = true; core.receiveShadow = true; core.computeBoundingSphere(); group.add(core);
    }
    if (troughs.length) {
      const g = own(new THREE.BoxGeometry(1, 1, 1)); g.translate(0, 0.5, 0);
      const box = new THREE.InstancedMesh(g, stone, troughs.length);
      troughs.forEach((p, i) => { m4.compose(v.set(p.x, 0.05, p.z), q.setFromAxisAngle(UP, p.yaw), sc.set(p.w, 0.42, p.d)); box.setMatrixAt(i, m4); });
      // a lip round the top and a plinth at the foot, a little proud of the body
      const trims = new THREE.InstancedMesh(g, stone, troughs.length * 2);
      troughs.forEach((p, i) => {
        m4.compose(v.set(p.x, 0.43, p.z), q.setFromAxisAngle(UP, p.yaw), sc.set(p.w + 0.06, 0.06, p.d + 0.06)); trims.setMatrixAt(i * 2, m4);
        m4.compose(v.set(p.x, 0, p.z), q.setFromAxisAngle(UP, p.yaw), sc.set(p.w + 0.04, 0.06, p.d + 0.04)); trims.setMatrixAt(i * 2 + 1, m4);
      });
      onSolid?.(box); onSolid?.(trims);
      trims.castShadow = true; trims.receiveShadow = true; trims.computeBoundingSphere(); group.add(trims);
      box.castShadow = true; box.receiveShadow = true; box.computeBoundingSphere(); group.add(box);
      const soil = new THREE.InstancedMesh(own(new THREE.BoxGeometry(1, 0.02, 1)), own(new THREE.MeshStandardMaterial({ color: 0x2e2419, roughness: 1 })), troughs.length);
      troughs.forEach((p, i) => { m4.compose(v.set(p.x, 0.47, p.z), q.setFromAxisAngle(UP, p.yaw), sc.set(p.w - 0.12, 1, p.d - 0.12)); soil.setMatrixAt(i, m4); });
      soil.computeBoundingSphere(); group.add(soil);
    }
    // grass: the shells over the lawn, on a patch that follows the camera; the lawn's mask is drawn
    // once from lawn.inside at half a metre a texel
    if (lawnIn && lawnIn.inside && Q !== "low") {
      lawn = lawnIn;
      const box = lawnIn.box || [-80, -80, 80, 80];
      const mw = Math.min(1024, Math.ceil((box[2] - box[0]) / 0.5)); const mh = Math.min(1024, Math.ceil((box[3] - box[1]) / 0.5));
      const mask = new Uint8Array(mw * mh);
      for (let j = 0; j < mh; j++) {
        for (let i = 0; i < mw; i++) {
          const x = box[0] + ((i + 0.5) / mw) * (box[2] - box[0]); const z = box[1] + ((j + 0.5) / mh) * (box[3] - box[1]);
          mask[j * mw + i] = lawnIn.inside(x, z) ? 255 : 0;
        }
      }
      const maskTex = own(new THREE.DataTexture(mask, mw, mh, THREE.RedFormat));
      maskTex.magFilter = THREE.LinearFilter; maskTex.minFilter = THREE.LinearFilter; maskTex.needsUpdate = true;
      const R = Q === "high" ? 40 : 28; // the strands within R metres of the camera
      const extra = {
        uMask: { value: maskTex }, uBox: { value: new THREE.Vector4(box[0], box[1], 1 / (box[2] - box[0]), 1 / (box[3] - box[1])) },
        uCenter: { value: new THREE.Vector3(0, 0, R) }, uShellH: { value: 0.075 },
      };
      // the shells cover the lawn's own cells (2 m squares with any lawn in them), nothing else
      const CELL = 2; const pos = [];
      for (let z = box[1]; z < box[3]; z += CELL) {
        for (let x = box[0]; x < box[2]; x += CELL) {
          let any = false;
          for (const [dx, dz] of [[0.1, 0.1], [1.9, 0.1], [0.1, 1.9], [1.9, 1.9], [1, 1]]) { if (lawnIn.inside(x + dx, z + dz)) { any = true; break; } }
          if (any) { pos.push(x, 0, z, x, 0, z + CELL, x + CELL, 0, z, x + CELL, 0, z, x, 0, z + CELL, x + CELL, 0, z + CELL); }
        }
      }
      const geo = own(new THREE.BufferGeometry());
      geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(pos), 3));
      geo.setAttribute("normal", new THREE.BufferAttribute(new Float32Array(pos.length).map((_, i) => (i % 3 === 1 ? 1 : 0)), 3));
      geo.computeBoundingSphere();
      const mesh = new THREE.InstancedMesh(geo, own(grassMaterial(uniforms, extra)), SHELLS);
      for (let i = 0; i < SHELLS; i++) { mesh.setMatrixAt(i, new THREE.Matrix4()); }
      mesh.frustumCulled = false; mesh.receiveShadow = true; mesh.position.y = 0.004;
      group.add(mesh);
      grass = { mesh, extra, R };
    }
    // impostors for the trees
    impostors = new THREE.InstancedMesh(own(new THREE.PlaneGeometry(1, 1).translate(0.5, 0.5, 0)), own(impostorMaterial(null, uniforms, tplInfo)), Math.max(1, trees.length));
    impostors.geometry.setAttribute("aImp", new THREE.InstancedBufferAttribute(new Float32Array(Math.max(1, trees.length) * 4), 4));
    impostors.count = 0; impostors.frustumCulled = false; impostors.visible = false;
    group.add(impostors);
    templates.forEach((tp, i) => { if (i < 16) { tplInfo[i].set(tp.center, tp.half, 0, 0); } });
    impostors.material.uniforms.uTpl.value = tplInfo;
    genMs = Math.round(genMs);
    await before();
    // the far cards are pictures of the trees under this sky and sun: taken first, a tree a task
    await bakeImpostors(arrivals.work);
    camLocal.copy(camera.position); parent.worldToLocal(camLocal); relod(); regrass(); lastCam.copy(camLocal);
    ready = true;
    const meshes = []; group.traverse((o) => { if (o.isMesh) { meshes.push(o); } });
    await arrivals.bring(group);
    await shown(meshes);
    return { ms: performance.now() - t0, genMs };
  }

  /* impostor atlas: every template from IMP_VIEWS bearings and IMP_ROWS heights, lit as the scene; a
     template in each task of `work` */
  let baking = null;
  async function bakeImpostors(work) {
    const treeTps = templates.filter((tp) => tp.instances.length && SPECIES[tp.kind].leader !== undefined && !SPECIES[tp.kind].stems).slice(0, 16);
    const n = treeTps.length;
    if (!n || !sun) { return; }
    const cell = Q === "high" ? 128 : 96;
    const cols = IMP_VIEWS * 2; const rows = Math.ceil(n / 2) * IMP_ROWS.length;
    if (!impRT) {
      impRT = own(new THREE.WebGLRenderTarget(cols * cell, rows * cell, { type: THREE.HalfFloatType, depthBuffer: true, samples: Q === "high" ? 4 : 0, generateMipmaps: true, minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter }));
    }
    const bake = new THREE.Scene();
    bake.environment = scene ? scene.environment : null;
    if (scene) { bake.environmentIntensity = scene.environmentIntensity; bake.environmentRotation.copy(scene.environmentRotation); }
    // the sun and any sky light, turned into the plants' own frame
    const inv = new THREE.Quaternion(); parent.getWorldQuaternion(inv).invert();
    const sd = sunDirection().applyQuaternion(inv).normalize();
    const lamp = new THREE.DirectionalLight(sun.color, sun.intensity); lamp.position.copy(sd); bake.add(lamp); bake.add(lamp.target);
    if (scene) { scene.traverse((o) => { if (o.isHemisphereLight) { const h = new THREE.HemisphereLight(o.color, o.groundColor, o.intensity); bake.add(h); } }); }
    const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200);
    // draw with the renderer set up for the atlas, and put back as it was
    const onAtlas = (draw) => {
      const prev = { rt: renderer.getRenderTarget(), auto: renderer.autoClear, color: renderer.getClearColor(new THREE.Color()), alpha: renderer.getClearAlpha(), shadow: renderer.shadowMap.enabled };
      renderer.autoClear = false; renderer.shadowMap.enabled = false;
      renderer.setClearColor(new THREE.Color(0.05, 0.06, 0.03), 0);
      impRT.texture.generateMipmaps = false;
      try { return draw(); } finally {
        impRT.scissorTest = false; impRT.viewport.set(0, 0, impRT.width, impRT.height); impRT.scissor.set(0, 0, impRT.width, impRT.height);
        renderer.setRenderTarget(prev.rt); renderer.autoClear = prev.auto; renderer.setClearColor(prev.color, prev.alpha); renderer.shadowMap.enabled = prev.shadow;
      }
    };
    const pairs = treeTps.map((tp) => [new THREE.Mesh(tp.lods[0].bark, barkMatsBaked[tp.kind] || barkMatsBaked.maple), new THREE.Mesh(tp.lods[0].leaves, leafMatBaked)]);
    const compiled = [];
    await Promise.all(pairs.map((pair) => work(() => onAtlas(() => { renderer.setRenderTarget(impRT); pair.forEach((m) => compiled.push(renderer.compileAsync(m, cam, bake))); }))));
    await Promise.all(compiled);
    await work(() => onAtlas(() => { renderer.setRenderTarget(impRT); renderer.clear(true, true, true); }));
    await Promise.all(treeTps.map((tp, i) => work(() => onAtlas(() => {
      bake.add(...pairs[i]);
      IMP_ROWS.forEach((el, ri) => {
        for (let a = 0; a < IMP_VIEWS; a++) {
          const az = (a / IMP_VIEWS) * TAU;
          const h = tp.half;
          cam.left = -h; cam.right = h; cam.top = h; cam.bottom = -h; cam.near = 0.1; cam.far = h * 8; cam.updateProjectionMatrix();
          cam.position.set(Math.cos(el) * Math.cos(az) * h * 4, tp.center + Math.sin(el) * h * 4, Math.cos(el) * Math.sin(az) * h * 4);
          cam.up.set(0, 1, 0); cam.lookAt(0, tp.center, 0);
          const y = (Math.floor(tp.index / 2) * IMP_ROWS.length + ri) * cell; const x = ((tp.index % 2) * IMP_VIEWS + a) * cell;
          impRT.viewport.set(x, y, cell, cell); impRT.scissor.set(x, y, cell, cell); impRT.scissorTest = true;
          renderer.setRenderTarget(impRT);
          renderer.render(bake, cam);
        }
      });
      bake.remove(...pairs[i]);
    }))));
    // the mip chain once, after every view is in (not after each of them)
    await work(() => onAtlas(() => { impRT.texture.generateMipmaps = true; renderer.setRenderTarget(impRT); renderer.render(new THREE.Scene(), cam); }));
    impostors.material.uniforms.uAtlas.value = impRT.texture;
    impostors.material.uniforms.uGrid.value.set(cols, rows);
    impSun = sd.clone();
  }
  function sunDirection() {
    const d = new THREE.Vector3();
    if (sun) { // a directional light shines from its position toward its target, a sun light toward the origin
      sun.updateMatrixWorld(); d.setFromMatrixPosition(sun.matrixWorld);
      if (sun.target) { sun.target.updateMatrixWorld(); d.sub(new THREE.Vector3().setFromMatrixPosition(sun.target.matrixWorld)); }
    }
    return d.lengthSq() ? d.normalize() : d.set(0, 0.3, -1).normalize();
  }

  /* level of detail ---- */
  const lastCam = new THREE.Vector3(1e9, 0, 0); const camLocal = new THREE.Vector3();
  const lodCount = [0, 0, 0];
  const m4 = new THREE.Matrix4(); const q4 = new THREE.Quaternion(); const p4 = new THREE.Vector3(); const s4 = new THREE.Vector3();
  function placeOf(t) {
    if (!t.m) { t.m = new THREE.Matrix4().compose(p4.set(t.x, t.y, t.z), q4.setFromAxisAngle(UP, t.yaw), s4.setScalar(t.s)); }
    return t.m;
  }
  // every tree at its reduced level, for a shadow drawn once from the sun: [{ geometry, material, instances, matrixWorld }]
  function stand() {
    group.updateMatrixWorld(true);
    return templates.filter((tp) => tp.instances.length).flatMap((tp) => {
      const instances = tp.instances.map(placeOf);
      return [{ geometry: tp.lods[1].bark, material: barkDepth }, { geometry: tp.lods[1].leaves, material: leafDepth }].map((x) => ({ ...x, instances, matrixWorld: group.matrixWorld }));
    });
  }
  function relod() {
    const dNear = LOD_DIST[Q][0]; const dMid = LOD_DIST[Q][1];
    for (const t of trees) { t.d = Math.hypot(t.x - camLocal.x, t.y + t.tp.center * t.s - camLocal.y, t.z - camLocal.z); }
    // the nearest trees get the full level, up to the budget
    const near = trees.filter((t) => t.d < dNear).sort((a, b) => a.d - b.d);
    const full = new Set(near.slice(0, MAX_NEAR[Q]));
    lodCount[0] = lodCount[1] = lodCount[2] = 0;
    for (const tp of templates) { tp.lists = [[], []]; }
    const imp = impostors && impostors.material.uniforms.uAtlas.value;
    const aImp = impostors ? impostors.geometry.attributes.aImp : null;
    let ni = 0;
    for (const t of trees) {
      const l = full.has(t) ? 0 : t.felled || t.d < dMid || !imp ? 1 : 2;
      t.lod = l; lodCount[l]++;
      if (l < 2) {
        t.tp.lists[l].push(placeOf(t));
      } else {
        m4.compose(p4.set(t.x, t.y, t.z), q4.identity(), s4.setScalar(t.s));
        // the impostor views were lit for the template unturned: drawn unturned, their light is right
        impostors.setMatrixAt(ni, m4); aImp.setXYZW(ni, t.tp.index, 0, 0, 0); ni++;
      }
    }
    for (const tp of templates) {
      tp.meshes.forEach((ms, l) => { ms.bark.set(tp.lists[l]); ms.leaves.set(tp.lists[l]); });
    }
    if (impostors) { impostors.count = ni; impostors.visible = ni > 0; impostors.instanceMatrix.needsUpdate = true; aImp.needsUpdate = true; }
    // shrubs and hedges: the instances within SMALL_DIST metres
    for (const s of small) {
      const near = s.list.filter((p) => Math.hypot(p.x - camLocal.x, p.z - camLocal.z) < SMALL_DIST[Q]).map((p) => p.m);
      s.bark.set(near); s.leaves.set(near);
    }
  }
  // the grass strands are drawn within R metres of the camera
  function regrass() {
    if (grass) { grass.extra.uCenter.value.set(camLocal.x, camLocal.z, grass.R); }
  }

  let since = 0;
  function frame(dt, t, reduced) {
    uniforms.uTime.value = reduced ? 0 : t;
    if (!ready) { return; }
    // the sun in the plants' frame (for the baked crown light); impostors re-baked if it moved
    const inv = new THREE.Quaternion(); parent.getWorldQuaternion(inv).invert();
    const sd = sunDirection().applyQuaternion(inv).normalize();
    uniforms.uSunLocal.value.copy(sd);
    if (!baking && impSun && impSun.angleTo(sd) > 0.02) { baking = bakeImpostors(arrivals.work).finally(() => { baking = null; lastCam.set(1e9, 0, 0); }); }
    camLocal.copy(camera.position); parent.worldToLocal(camLocal);
    since += dt;
    if (camLocal.distanceTo(lastCam) > 0.75 || since > 1.5) {
      since = 0;
      const moved = camLocal.distanceTo(lastCam);
      if (moved > 0.75) { relod(); regrass(); }
      lastCam.copy(camLocal);
    }
  }

  function stats() {
    let tri = 0; let draws = 0;
    group.traverse((o) => {
      if (!o.isMesh || !o.visible) { return; }
      const n = o.isInstancedMesh ? o.count : 1;
      if (!n) { return; }
      draws++; tri += tris(o.geometry) * n;
    });
    return {
      trees: trees.length, templates: templates.length, draws, triangles: Math.round(tri), genMs,
      lod: lodCount.slice(), grass: grass ? SHELLS : 0,
      perTemplate: templates.map((tp) => ({ key: tp.key, n: tp.instances.length, ...tp.lods[0].stats, midTris: tris(tp.lods[1].bark) + tris(tp.lods[1].leaves) })),
    };
  }
  function dispose() {
    parent.remove(group);
    disposables.forEach((d) => d.dispose && d.dispose());
  }
  return { group, plant, frame, stand, stats, dispose, uniforms, get ready() { return ready; } };
}
