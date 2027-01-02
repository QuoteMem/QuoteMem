/* Sharp building fronts beside a place's roads, aligned and blended smoothly over pack walls.
   Coordinates are pack metres: x east, y up, z south. */
import * as THREE from "./three.js";
import {
  frontGrainTexture,
  frontWeatherTexture,
  FRONT_VERT_PARS,
  FRONT_VERT_BEGIN,
  FRONT_VERT_MAIN,
  FRONT_FRAG_PARS,
  FRONT_FRAG_COLOR,
  FRONT_FRAG_NORMAL,
} from "./real-fronts-glsl.js";
import { FRONT_KINDS, FrontGeo, readFronts } from "./real-fronts-geo.js";
import { buildDetailedFront } from "./real-fronts-mesh.js";
import { finish } from "./real-grow.js";

export { FRONT_KINDS, readFronts };

function makeDepthPrepassMaterial(light, fadeNear, fadeFar) {
  const mat = new THREE.MeshBasicMaterial({
    name: "way-fronts-depth",
    colorWrite: false,
    depthWrite: true,
    depthFunc: THREE.LessDepth,
    transparent: true,
    polygonOffset: true,
    polygonOffsetFactor: 0.15,
    polygonOffsetUnits: 1,
  });
  const idFrame = { value: new THREE.Matrix4() };
  mat.onBeforeCompile = (sh) => {
    sh.uniforms.uQmFrame = light?.uQmFrame || idFrame;
    sh.uniforms.uFrontFade = { value: new THREE.Vector2(fadeNear, fadeFar) };
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", `#include <common>\n${FRONT_VERT_PARS}`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>\n${FRONT_VERT_BEGIN}`)
      .replace(
        "#include <project_vertex>",
        `#include <project_vertex>
  if (abs(aFrontPart.x - 6.0) < 0.5) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); }`,
      )
      .replace(
        "#include <worldpos_vertex>",
        `#include <worldpos_vertex>
  vFrontUv = aFrontUv; vFrontPart = aFrontPart; vFrontStyle = aFrontStyle;
  vFrontP = (uQmFrame * modelMatrix * vec4(transformed, 1.0)).xyz;`,
      );
    sh.fragmentShader = sh.fragmentShader
      .replace(
        "#include <common>",
        `#include <common>
uniform mat4 uQmFrame; uniform vec2 uFrontFade;
varying vec2 vFrontUv; varying vec4 vFrontPart; varying vec4 vFrontStyle; varying vec3 vFrontP;
float qmFrArchD(vec2 p, float w, float h, float archH) {
  float dSide = min(p.x, w - p.x), dBot = p.y;
  if (archH <= 0.005 || p.y <= h - archH) { return min(min(dSide, dBot), h - p.y); }
  vec2 rad = vec2(max(w * 0.5, 1e-4), max(archH, 1e-4));
  vec2 e = vec2(p.x - w * 0.5, p.y - (h - archH)) / rad;
  return min(dBot, (1.0 - length(e)) / max(length(e / rad), 1e-4));
}`,
      )
      .replace(
        "void main() {",
        `void main() {
  vec3 qmEyeF = (uQmFrame * vec4(cameraPosition, 1.0)).xyz;
  if (length(vFrontP - qmEyeF) >= uFrontFade.y) { discard; }
  if (abs(vFrontPart.x - 4.0) < 0.5) {
    float pw = vFrontPart.y, ph = vFrontPart.z;
    float sub = floor(vFrontStyle.y * 8.0 + 0.5);
    float archH = min(ph * 0.46, pw * (sub > 2.5 ? 0.62 : 0.40));
    float dOut = qmFrArchD(vFrontUv, pw, ph, archH);
    float ringW = abs(vFrontUv.x - pw * 0.5) < 0.16 && vFrontUv.y > ph - 0.05 ? 0.22 : 0.19;
    if (-dOut > ringW) { discard; }
  }`,
      );
  };
  mat.customProgramCacheKey = () => "way-fronts-depth";
  return mat;
}

function makeFrontMaterial(light, grainTex, weatherTex, fadeNear, fadeFar, lampFallback, isIron = false) {
  const mat = new THREE.MeshStandardMaterial({
    name: isIron ? "way-fronts-iron" : "way-fronts",
    color: 0xffffff,
    roughness: 0.88,
    metalness: 0.0,
    vertexColors: true,
    fog: true,
    transparent: true,
    depthWrite: false,
    depthFunc: THREE.LessEqualDepth,
    side: isIron ? THREE.DoubleSide : THREE.FrontSide,
  });

  const hasPackLight = Boolean(light && light.uQmSunW && light.uQmFrame);
  const { stillGlsl = "", ...uniforms } = light || {};
  const idFrame = { value: new THREE.Matrix4() };
  const defSunF = { value: new THREE.Vector3(0.4, 0.7, 0.5).normalize() };
  const cullCond = isIron ? "abs(aFrontPart.x - 6.0) > 0.5" : "abs(aFrontPart.x - 6.0) < 0.5";

  mat.onBeforeCompile = (sh) => {
    if (hasPackLight) {
      Object.assign(sh.uniforms, uniforms);
    } else {
      sh.uniforms.uQmFrame = light?.uQmFrame || idFrame;
      sh.uniforms.uQmSunF = light?.uQmSunF || defSunF;
      sh.uniforms.uQmLamp = light?.uQmLamp || lampFallback;
    }
    sh.uniforms.uFrontGrain = { value: grainTex };
    sh.uniforms.uFrontWeather = { value: weatherTex };
    sh.uniforms.uFrontFade = { value: new THREE.Vector2(fadeNear, fadeFar) };

    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", `#include <common>\n${FRONT_VERT_PARS}`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>\n${FRONT_VERT_BEGIN}`)
      .replace(
        "#include <project_vertex>",
        `#include <project_vertex>
  if (${cullCond}) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); }`,
      )
      .replace("#include <worldpos_vertex>", `#include <worldpos_vertex>\n${FRONT_VERT_MAIN}`);

    sh.fragmentShader = sh.fragmentShader
      .replace(
        "#include <common>",
        `#include <common>
${hasPackLight ? "uniform vec3 uQmSunW; uniform vec3 uQmSunC; uniform vec3 uQmSky; uniform vec3 uQmBounce; uniform vec3 uQmMist; uniform float uQmMistK; uniform vec3 uQmRingMistAt;\n" + stillGlsl : ""}
${FRONT_FRAG_PARS}`,
      )
      .replace(
        "void main() {",
        `void main() {
  vec3 qmEyeF = (uQmFrame * vec4(cameraPosition, 1.0)).xyz;
  float qmCamDist = length(vFrontP - qmEyeF);
  if (qmCamDist >= uFrontFade.y) { discard; }
  float qmAlphaFade = 1.0 - smoothstep(uFrontFade.x, uFrontFade.y, qmCamDist);
  if (qmAlphaFade <= 0.003) { discard; }
  qmFrDistFade = smoothstep(uFrontFade.x - 4.0, uFrontFade.y, qmCamDist);`,
      )
      .replace(
        "#include <color_fragment>",
        `#include <color_fragment>
  diffuseColor.a *= qmAlphaFade;
${FRONT_FRAG_COLOR}`,
      )
      .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>\n  roughnessFactor = qmFrRough;`)
      .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>\n${FRONT_FRAG_NORMAL}`)
      .replace("#include <emissivemap_fragment>", `#include <emissivemap_fragment>\n  totalEmissiveRadiance += qmFrEmit;`);

    if (hasPackLight) {
      sh.fragmentShader = sh.fragmentShader
        .replace(
          "#include <opaque_fragment>",
          `{
  vec3 qmFn = normalize(qmFrPackN);
  float qmNl = max(dot(normalize(normal), normalize((viewMatrix * vec4(uQmSunW, 0.0)).xyz)), 0.0);
  float qmUp = 0.5 + 0.5 * qmFn.y;
  float qmSh = ${stillGlsl ? "qmNl > 0.0 ? qmStillSun(vFrontP, normalize(vFrontN)) : 0.0" : "1.0"};
  qmSh *= qmFrSunMask;
  vec3 qmNow = uQmSunC * qmNl * qmSh
    + uQmSky * qmUp * mix(0.25, 1.0, qmFrAo)
    + uQmBounce * (1.0 - 0.6 * qmUp) * mix(0.5, 1.0, qmFrAo);
  vec3 qmDiff = diffuseColor.rgb * qmNow * RECIPROCAL_PI;
  float qmFresnel = 0.22 + 0.78 * pow(1.0 - max(dot(geometryViewDir, normal), 0.0), 3.0);
  float qmReflUp = inverseTransformDirection(reflect(-geometryViewDir, normal), viewMatrix).y;
  vec3 qmGlassSpec = mix(qmNow * RECIPROCAL_PI * 0.14, reflectedLight.indirectSpecular * 1.65, smoothstep(-0.04, 0.36, qmReflUp)) * qmFresnel;
  vec3 qmSpec = mix(reflectedLight.indirectSpecular * 0.18 * qmFrAo, qmGlassSpec, qmFrGlass);
  outgoingLight = qmDiff + qmSpec + totalEmissiveRadiance;
}
#include <opaque_fragment>`,
        )
        .replace(
          "#include <fog_fragment>",
          `#include <fog_fragment>
  gl_FragColor.rgb = mix(gl_FragColor.rgb, uQmMist, uQmMistK * smoothstep(uQmRingMistAt.y, uQmRingMistAt.z, length(vFrontP.xz - vec2(uQmRingMistAt.x, 0.0))));`,
        );
    }
  };
  const keyBase = isIron ? "way-fronts-iron" : "way-fronts";
  mat.customProgramCacheKey = () => (hasPackLight ? `${keyBase}-lit` : `${keyBase}-std`);
  return mat;
}

export function createWayFronts(def, {
  anchor = [0, 0],
  limits = null,
  air = (m) => m,
  keep = (x) => x,
  light = null,
  work = (fn) => Promise.resolve(fn()),
  bring = () => Promise.resolve(),
  maxSectors = 4,
  fadeNear = 16,
  fadeFar = 29,
} = {}) {
  const fronts = readFronts(def);
  if (!fronts.length) { return null; }

  const hasBox = Array.isArray(limits) && limits.length === 4;
  const ax = hasBox ? 0.5 * (limits[0] + limits[2]) : (anchor[0] || 0);
  const az = hasBox ? 0.5 * (limits[1] + limits[3]) : (anchor[1] || 0);
  const distOf = (f) => {
    if (hasBox) {
      const dx = f.mx < limits[0] ? limits[0] - f.mx : f.mx > limits[2] ? f.mx - limits[2] : 0;
      const dz = f.mz < limits[1] ? limits[1] - f.mz : f.mz > limits[3] ? f.mz - limits[3] : 0;
      return Math.hypot(dx, dz);
    }
    return Math.hypot(f.mx - ax, f.mz - az);
  };
  const nearThreshold = hasBox ? fadeFar + 16 : 90;

  const ranked = fronts
    .map((f) => ({ f, d: distOf(f) }))
    .sort((a, b) => a.d - b.d || a.f.index - b.f.index);

  const sectorCount = Math.min(maxSectors, Math.max(1, Math.ceil(ranked.length / 90)));
  const perSector = Math.ceil(ranked.length / sectorCount);
  const sectors = [];
  for (let s = 0; s < sectorCount; s++) {
    const slice = ranked.slice(s * perSector, (s + 1) * perSector);
    if (!slice.length) { continue; }
    sectors.push({
      index: sectors.length,
      minAnchorDist: slice[0].d,
      fronts: slice.map((x) => x.f),
      mesh: null,
      passes: null,
      coming: false, // built, but its shaders are not ready
      triangles: 0,
      bytes: 0,
    });
  }

  const group = new THREE.Group();
  group.name = "way-fronts";
  const grainTex = keep(frontGrainTexture(256));
  const weatherTex = keep(frontWeatherTexture(def?.weather || ""));
  const lampFallback = { value: 0 };

  const depthMat = keep(makeDepthPrepassMaterial(light, fadeNear, fadeFar));
  const rawMainMat = makeFrontMaterial(light, grainTex, weatherTex, fadeNear, fadeFar, lampFallback, false);
  rawMainMat.userData.pictures = [grainTex, weatherTex];
  const mainMat = keep(air(rawMainMat, "way-fronts"));

  const rawIronMat = makeFrontMaterial(light, grainTex, weatherTex, fadeNear, fadeFar, lampFallback, true);
  rawIronMat.userData.pictures = [grainTex, weatherTex];
  const ironMat = keep(air(rawIronMat, "way-fronts-iron"));

  const cullPad = fadeFar + 6;
  const eyeLocal = new THREE.Vector3();

  let totalTriangles = 0, totalBytes = 256 * 256 * 4 + 128 * 128 * 4, builtCount = 0;

  function* sectorSteps(sec) {
    if (sec.mesh) { return sec.mesh; }
    const geo = new FrontGeo();
    for (let i = 0; i < sec.fronts.length; i++) {
      if (i && i % 6 === 0) { yield; }
      buildDetailedFront(geo, sec.fronts[i]);
    }
    yield;
    const built = geo.toBufferGeometry();
    if (!built) { return null; }
    const sharedGeo = keep(built.geometry);

    const mDepth = new THREE.Mesh(sharedGeo, depthMat);
    mDepth.name = `way-fronts-depth-${sec.index}`;
    mDepth.renderOrder = 1;
    mDepth.castShadow = false;
    mDepth.receiveShadow = false;
    mDepth.matrixAutoUpdate = false;

    const mesh = new THREE.Mesh(sharedGeo, mainMat);
    mesh.name = `way-fronts-${sec.index}`;
    mesh.renderOrder = 2;
    mesh.castShadow = false;
    mesh.receiveShadow = false;
    mesh.matrixAutoUpdate = false;

    const mIron = new THREE.Mesh(sharedGeo, ironMat);
    mIron.name = `way-fronts-iron-${sec.index}`;
    mIron.renderOrder = 3;
    mIron.castShadow = false;
    mIron.receiveShadow = false;
    mIron.matrixAutoUpdate = false;

    sec.mesh = mesh;
    sec.passes = [mDepth, mesh, mIron];
    sec.triangles = built.triangles;
    sec.bytes = built.bytes;
    totalTriangles += built.triangles;
    totalBytes += built.bytes;
    builtCount += 1;
    for (const p of sec.passes) { p.visible = !sec.coming; }
    group.add(mDepth, mesh, mIron);
    if (group.parent) {
      mDepth.updateMatrixWorld(true);
      mesh.updateMatrixWorld(true);
      mIron.updateMatrixWorld(true);
    }
    return mesh;
  }

  function buildNear() {
    for (const sec of sectors) {
      if (sec.minAnchorDist <= nearThreshold) { finish(sectorSteps(sec)); }
    }
    return group;
  }

  let restPromise = null;
  function buildRest() {
    if (restPromise) { return restPromise; }
    restPromise = (async () => {
      for (const sec of sectors) {
        if (sec.mesh) { continue; }
        sec.coming = true;
        const steps = sectorSteps(sec);
        let step;
        do {
          step = await work(() => steps.next(), 0);
          if (!step) { return group; } // the place is gone
        } while (!step.done);
        // Drawn only once its shaders are ready: the first look at a road would wait for them.
        if (sec.passes) { await bring(sec.passes); }
        sec.coming = false;
      }
      return group;
    })();
    return restPromise;
  }

  function buildAllSync() {
    for (const sec of sectors) { finish(sectorSteps(sec)); }
    return group;
  }

  function frame(camera) {
    if (!camera) { return; }
    eyeLocal.setFromMatrixPosition(camera.matrixWorld);
    group.worldToLocal(eyeLocal);
    for (let i = 0; i < sectors.length; i++) {
      const sec = sectors[i];
      if (!sec.mesh || sec.coming) { continue; }
      const bs = sec.mesh.geometry.boundingSphere;
      const dx = eyeLocal.x - bs.center.x, dy = eyeLocal.y - bs.center.y, dz = eyeLocal.z - bs.center.z;
      const limit = bs.radius + cullPad;
      const vis = (dx * dx + dy * dy + dz * dz) <= limit * limit;
      for (const p of sec.passes) { p.visible = vis; }
    }
  }

  function setHour({ night = 0, lamp = 0 } = {}) {
    lampFallback.value = night > 0.02 ? lamp : 0;
  }

  function stats() {
    let visibleSectors = 0, visibleTriangles = 0, drawCalls = 0;
    for (const s of sectors) {
      if (s.mesh && s.mesh.visible) {
        visibleSectors += 1;
        visibleTriangles += s.triangles;
        drawCalls += s.passes.length;
      }
    }
    return {
      fronts: fronts.length, sectors: sectors.length, built: builtCount,
      visibleSectors, drawCalls, maxDrawCalls: sectors.length * 3,
      triangles: totalTriangles, visibleTriangles, bytes: totalBytes,
    };
  }

  function dispose() {
    for (const s of sectors) {
      if (s.mesh) {
        s.mesh.geometry.dispose();
        s.mesh = null;
        s.passes = null;
      }
    }
    depthMat.dispose();
    mainMat.dispose();
    ironMat.dispose();
    weatherTex.dispose();
  }

  return { group, fronts, sectors, buildNear, buildRest, buildAllSync, frame, setHour, stats, dispose };
}
