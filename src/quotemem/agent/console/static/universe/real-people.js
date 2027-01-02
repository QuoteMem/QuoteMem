/* The real skin's people and animals.

   Each indexed skin has a cloth tag per vertex. Each material becomes a
   physically based material: its colour and normal maps, a roughness read from its own specular
   map (shiny eyes and lips, matte cloth), skin found by its colour and lit with a soft wrap of
   warm light (light scattering under the skin), hair and lashes cut by their alpha with smooth
   multisampled edges, and clothing re-dyed per person (skin and hair keep their colour).

   createWardrobe(people, options) · dressPerson(root, outfit) · dressAnimal(root) · animalBox(root) → Box3 · createCrowd(camera, M) → crowd:
   crowd.update(subjects, dt) decides per frame who casts shadows and who animates at full rate. */

import * as THREE from "./three.js";
import { ADULTS } from "./figure-cast.js";
import { SUN_ALL, SUN_FACING } from "./real-light.js";
import { thinAtLens } from "./real-eye.js";

const SKIN_WRAP = new THREE.Color(1.0, 0.42, 0.3);   // the colour light takes under skin
const NEAR_SHADOWS = 9;                               // people nearest the camera cast shadows
const FAR_ANIM = 26;                                  // metres: farther people animate at a lower rate
const FAR_STEP = 1 / 12;                              // seconds between their animation steps

// the sun's light as it reaches this fragment (after its shadow), kept for the skin terms below: the
// renderer's own light loop, with two lines added after the sun's shadow lookup
function sunCapturingLights() {
  const src = THREE.ShaderChunk.lights_fragment_begin.replace(SUN_FACING, SUN_ALL); // skin glows with the sun behind it
  const at = src.indexOf("getSunLightInfo(");
  const cut = at < 0 ? -1 : src.indexOf("RE_Direct(", at);
  const take = "qmSunCol = directLight.color; qmSunDir = directLight.direction;\n\t\t";
  const body = cut < 0 ? src : src.slice(0, cut) + take + src.slice(cut);
  return "vec3 qmSunCol = vec3(0.0); vec3 qmSunDir = vec3(0.0, 1.0, 0.0);\n" + body;
}

// SUN_SIDE: 1 in a real place (real.js), where the rim is the sun's and lies on its side of a person alone; 0: the look's own,
// on every silhouette
export const SUN_SIDE = { value: 0 };

// The colour of a cloth with this tag in these fabrics; a top of zero leaves it as it was.
export const DYED = /* glsl */ `
  vec3 qmDyed(vec3 original, float cloth, vec3 top, vec3 legs) {
    if (cloth < 0.5 || top.r <= 0.0) { return original; }
    vec3 dye = (abs(cloth - 2.0) < 0.5 || cloth > 6.5) ? legs : top;
    // Preserve the brass buttons, red shirt and the hoodie's black and white bands.
    vec3 sc = sqrt(max(original, 0.0));
    float amount = 0.94;
    // Denim below the belt, red panels between the white stripes.
    if (cloth > 6.5) { amount *= smoothstep(0.01, 0.05, sc.b - sc.r); }
    else if (cloth > 5.5) { amount *= smoothstep(0.06, 0.19, sc.r - sc.g); }
    else if (cloth > 4.5) { amount *= 1.0 - smoothstep(0.0, 0.08, sc.r - sc.b); }
    else if (cloth > 3.5) { amount *= 1.0 - smoothstep(0.04, 0.10, sc.r - sc.g); }
    else if (cloth > 2.5) { amount = smoothstep(0.06, 0.22, sc.b - sc.r); }
    float weave = dot(original, vec3(0.213, 0.715, 0.072));
    return mix(original, min(weave * dye, vec3(1.0)), amount);
  }
`;

// Shared by head and body. Keep skin lighting, the sun rim and specular detail independent of dye.
function personShader(std, spec, outfit) {
  std.onBeforeCompile = (sh) => {
    sh.uniforms.uSpec = { value: spec };
    sh.uniforms.uTop = outfit.top;
    sh.uniforms.uLegs = outfit.legs;
    sh.uniforms.uWrap = { value: SKIN_WRAP };
    sh.uniforms.uSunSide = SUN_SIDE;
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>",
        "#include <common>\nattribute float _cloth; varying float vCloth;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvCloth = _cloth;");
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", `#include <common>
        uniform sampler2D uSpec; uniform vec3 uTop, uLegs, uWrap; uniform float uSunSide;
        varying float vCloth;${DYED}`)
      .replace("#include <map_fragment>", `#include <map_fragment>
        vec3 sc = sqrt(max(diffuseColor.rgb, 0.0));
        float mxc = max(sc.r, max(sc.g, sc.b)); float mnc = min(sc.r, min(sc.g, sc.b));
        float sat = (mxc - mnc) / max(mxc, 1e-3);
        float hue6 = (sc.g - sc.b) / max(mxc - mnc, 1e-3);
        float skinMask = step(sc.g, sc.r) * step(sc.b, sc.g)
          * smoothstep(0.1, 0.18, sat) * (1.0 - smoothstep(0.62, 0.78, sat))
          * smoothstep(0.1, 0.25, hue6) * (1.0 - smoothstep(0.75, 0.95, hue6)) * smoothstep(0.22, 0.38, mxc);
        #ifdef CROPPED_HAIR
          // Follow the receding hairline and temples on this head's atlas. The fine
          // strands are already in the map. Keep their contrast out of the skin light.
          float side = abs(vMapUv.x - 0.5);
          float line = 0.118 + 0.04 * smoothstep(0.07, 0.15, side)
            + 0.135 * smoothstep(0.14, 0.21, side) + 0.11 * smoothstep(0.30, 0.37, side);
          float hair = smoothstep(-0.02, 0.025, line + vMapUv.y - 1.0);
          float grey = dot(diffuseColor.rgb, vec3(0.21, 0.72, 0.07));
          diffuseColor.rgb = mix(diffuseColor.rgb, grey * vec3(1.1, 1.0, 0.91), hair);
          skinMask *= 1.0 - hair;
        #endif
        diffuseColor.rgb = qmDyed(diffuseColor.rgb, vCloth, uTop, uLegs);`)
      .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>
        float specK = texture2D(uSpec, vMapUv).g;
        roughnessFactor = clamp(mix(0.95, 0.14, pow(specK, 0.75)), 0.08, 1.0);
        roughnessFactor = mix(roughnessFactor, 0.55, skinMask * 0.6);
        roughnessFactor = mix(roughnessFactor, 0.035, smoothstep(0.78, 0.92, specK)); // wet: eyes and lips`)
      .replace("#include <lights_fragment_begin>", sunCapturingLights())
      .replace("#include <lights_fragment_end>", `
        iblIrradiance *= vec3(0.5, 0.55, 0.66); // outside the grid the panorama's diffuse is a lit townscape behind the viewer: keep mostly its sky
        #include <lights_fragment_end>
        {
          float ndl = dot(normal, qmSunDir);
          float wrapL = max(0.0, (ndl + 0.45) / 1.45) - max(0.0, ndl);
          reflectedLight.directDiffuse += skinMask * uWrap * wrapL * qmSunCol * diffuseColor.rgb * 0.55 * mix(1.0, 0.5, uSunSide);
          float back = saturate(dot(-geometryViewDir, qmSunDir));
          float edge = 1.0 - saturate(dot(normal, geometryViewDir));
          float rim = pow(edge, 3.0) * pow(back, 1.5) * mix(1.0, 0.75 * smoothstep(-0.05, 0.5, ndl), uSunSide);
          reflectedLight.directDiffuse += qmSunCol * rim * (diffuseColor.rgb * 0.9 + 0.05);
          float through = skinMask * pow(back, 4.0) * (0.3 + 0.7 * edge * edge) * mix(1.0, 0.22, uSunSide); // (a real low sun shows red in an ear, not in a whole arm)
          reflectedLight.directDiffuse += qmSunCol * vec3(1.0, 0.36, 0.22) * through * diffuseColor.rgb * 0.7;
        }
        reflectedLight.indirectDiffuse *= mix(vec3(1.0), vec3(1.06, 0.97, 0.94), skinMask);`);
  };
  std.customProgramCacheKey = () => "real-person";
  thinAtLens(std);
}

// hair and lashes: alpha-cut cards with a soft anisotropic sheen along the strands and a warm rim
function hairMaterial(m) {
  const hair = new THREE.MeshPhysicalMaterial({
    name: m.name, map: m.map || null, normalMap: m.normalMap || null,
    roughness: 0.5, metalness: 0, envMapIntensity: 0.8,
    alphaTest: 0.35, alphaToCoverage: true, side: THREE.DoubleSide,
    sheen: 0.6, sheenRoughness: 0.35, sheenColor: new THREE.Color(0.55, 0.42, 0.3),
    anisotropy: 0.7, anisotropyRotation: Math.PI / 2, specularIntensity: 0.6,
  });
  // These cards add curls and loose strands over already lit hair. A second
  // highlight traces their edges, especially on the back of the bun.
  if (/^(f011|f014|f017|f018|m009)_opacity$/.test(m.name)) {
    hair.sheen = 0;
    hair.anisotropy = 0;
    hair.specularIntensity = 0;
    hair.roughness = 1;
    if (m.name === "f011_opacity") { hair.side = THREE.FrontSide; }
  }
  if (hair.map) { hair.map.colorSpace = THREE.SRGBColorSpace; hair.map.anisotropy = 8; }
  return thinAtLens(hair);
}

// a person's materials: maps kept, roughness from the specular map, skin and dye in the shader
const ORIGINAL = { top: { value: new THREE.Color(0) }, legs: { value: new THREE.Color(0) } };
export function dressPerson(root, outfit = ORIGINAL) {
  root.traverse((o) => {
    if (!o.isMesh) { return; }
    o.castShadow = true;
    o.receiveShadow = true;
    // culled by the bind pose's bounds, generously widened (an idle stays close to it)
    if (o.geometry) {
      if (!o.geometry.boundingSphere) { o.geometry.computeBoundingSphere(); }
      o.boundingSphere = o.geometry.boundingSphere.clone();
      o.boundingSphere.radius *= 1.6;
    }
    o.frustumCulled = Boolean(o.boundingSphere && o.boundingSphere.radius > 0);
    const list = Array.isArray(o.material) ? o.material : [o.material];
    const out = list.map((m) => {
      const name = (m.name || "") + " " + ((m.map && m.map.name) || "");
      const cut = Boolean(m.alphaMap) || /opacity|lash|hair/i.test(name);
      if (cut) { return hairMaterial(m); }
      const std = new THREE.MeshStandardMaterial({
        name: m.name, map: m.map || null, normalMap: m.normalMap || null,
        roughness: 0.8, metalness: 0, envMapIntensity: 0.9,
      });
      if (std.map) { std.map.colorSpace = THREE.SRGBColorSpace; std.map.anisotropy = 8; }
      if (std.normalMap) { std.normalScale.set(1, 1); }
      if (m.specularMap && m.map) { // the shader reads the specular map with the colour map's coordinates
        std.userData.pictures = [m.specularMap];
        if (m.name === "m004_head") { std.defines.CROPPED_HAIR = 1; }
        personShader(std, m.specularMap, outfit);
      }
      return std;
    });
    o.material = Array.isArray(o.material) ? out : out[0];
  });
}

// A fine knit tile. Mipmaps let the stitches merge into the amber at a distance.
function knit() {
  const pixels = new Uint8Array(64 * 64 * 4);
  for (let y = 0; y < 64; y++) {
    for (let x = 0; x < 64; x++) {
      const rib = Math.cos(x * Math.PI / 4);
      const stitch = Math.cos(y * Math.PI / 2 + 2 * rib);
      const fibre = (x * 73 ^ y * 139 ^ x * y) % 43;
      const v = 161 + 30 * rib + 19 * stitch + fibre;
      pixels.set([v, v, v, 255], (y * 64 + x) * 4);
    }
  }
  const tile = new THREE.DataTexture(pixels, 64, 64);
  tile.wrapS = tile.wrapT = THREE.RepeatWrapping;
  tile.generateMipmaps = true;
  tile.minFilter = THREE.LinearMipmapLinearFilter;
  tile.magFilter = THREE.LinearFilter;
  tile.needsUpdate = true;
  return tile;
}

// Height and forward offsets in centimetres, then width, height and depth scales.
// The denim jacket uses the original dimensions. Tuck the narrower wrap inside the hood.
const SCARF_FIT = {
  f001: [0.55, 1.4, 0.88, 0.9, 0.96],
  f011: [0.25, 0.7, 0.82, 0.87, 1],
  f017: [0.4, 0.9, 0.94, 0.74, 1.1],
  m004: [0.55, 0.2, 1.05, 1, 1.01],
  f009: [0.42, 0.74, 0.91, 0.83, 0.99],
  f014: [0.64, 1.25, 0.88, 0.86, 0.96],
  f015: [1, 1, 0.95, 0.91, 1.01],
  f018: [0.5, 0.81, 0.94, 0.85, 0.99],
  m006: [1.1, 1.45, 0.83, 0.96, 0.89],
  m018: [0.58, 0.35, 1, 0.96, 1.05],
  m024: [1.5, 0.82, 0.93, 0.95, 1.02],
  m009: [0.6, 0.5, 1.1, 0.96, 1.06],
  m022: [2, 1.75, 0.72, 1, 0.83],
};

// Fit the scarf in the rig's centimetres, relative to the base of the neck in the bind pose.
export function addScarf(person) {
  const neck = person.getObjectByName("Bip01_Neck");
  if (!neck) { return; }
  const model = person.getObjectByProperty("isSkinnedMesh", true)?.name.split("_")[0];
  const [lift, forward, width, height, depth] = SCARF_FIT[model] || [0, 0, 1, 1, 1];
  const points = [], shades = [], uv = [], index = [];
  const n = 48;
  function vertex(x, y, z, shade, u, v, first) {
    const i = points.length / 3, j = i % n === n - 1 ? i + 1 - n : i + 1;
    if (!first) { index.push(i - n, i, j - n, j - n, i, j); }
    points.push(x * width, y * height + lift, z * depth + forward);
    shades.push(shade, shade, shade);
    uv.push(u, v);
  }
  // Each row follows the wrap all the way round. Radius, height and light left
  // in the creases, from the inner lip to the lower edge.
  const folds = [
    [6.5, 3, 0.42], [7.4, 4.8, 0.75], [9.3, 4.9, 1], [10, 4.1, 0.89],
    [10.5, 3, 0.74], [10, 2.1, 0.34], [11, 2.2, 0.78], [11.6, 1.1, 1],
    [11.4, 0, 0.75], [11.1, -0.8, 0.4], [12.1, -0.7, 0.79], [12.6, -1.7, 1],
    [12.2, -3, 0.85], [10.9, -4.1, 0.63], [8, -4, 0.43],
  ];
  for (const [r, h, shade] of folds) {
    for (let i = 0; i < n; i++) {
      const a = i * Math.PI * 2 / n, s = Math.sin(a), c = Math.cos(a);
      const dip = 0.5 + 0.5 * c;
      const y = 2.4 + h - 8.1 * dip ** 3 + 1.6 * Math.sin(2 * a + h * 0.37) + 0.45 * s;
      const z = 1.9 + c * (r + dip * (3.1 - 0.31 * h)) + (1.1 + c) * s * s;
      const x = s * (r + 0.55 * Math.sin(3 * a - h * 0.22) + 0.4);
      vertex(x, y, z, shade, h / 3 + 0.1 * Math.sin(4 * a), 22 * Math.abs(i / n - 0.5), points.length < 3 * n);
    }
  }
  // One end emerges from the folds and drapes diagonally over the jacket.
  for (let k = 0; k <= 16; k++) {
    const t = k / 16;
    for (let i = 0; i < n; i++) {
      const a = i * Math.PI * 2 / n, s = Math.sin(a), c = Math.cos(a);
      const x = -3 + 3.7 * t + (4.2 + 1.55 * t) * s + 0.8 * Math.sin(t * 4);
      const fold = Math.sin(7 * s + 2 * t);
      const y = -5.5 - 17 * t + 1.6 * s + t * (0.35 * fold + 0.8 * s * s);
      const z = 13.4 + 4.1 * Math.sqrt(t) - 0.025 * x * x + 0.76 * fold + (k === 16 ? 0 : 0.6 * c);
      const shade = Math.min(1, 0.23 + t * 1.35) * (0.8 + 0.18 * fold);
      vertex(x, y, z, k === 15 ? shade * 0.64 : shade, 1.8 * s, t * 3, k === 0);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
  g.setAttribute("color", new THREE.Float32BufferAttribute(shades, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(index);
  g.computeVertexNormals();
  const cloth = new THREE.MeshStandardMaterial({
    color: 0xcf8942, map: knit(), roughness: 0.94, vertexColors: true,
  });
  const scarf = new THREE.Mesh(g, thinAtLens(cloth));
  scarf.receiveShadow = scarf.castShadow = true;
  scarf.position.copy(neck.position);
  // Follow the jacket when the shoulders turn, independently of a nod or glance.
  neck.parent.getWorldQuaternion(scarf.quaternion).invert();
  neck.parent.add(scarf);
  return scarf;
}

/* contact shadows: a soft dark patch where something meets the ground (the sun's shadow map is too
   coarse for the last few centimetres) */
let contactTex = null;
export function contactMaterial(opacity) {
  if (!contactTex) {
    const c = document.createElement("canvas"); c.width = c.height = 128;
    const g = c.getContext("2d");
    const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    grad.addColorStop(0, "rgba(0,0,0,1)"); grad.addColorStop(0.45, "rgba(0,0,0,0.6)"); grad.addColorStop(1, "rgba(0,0,0,0)");
    g.fillStyle = grad; g.fillRect(0, 0, 128, 128);
    contactTex = new THREE.CanvasTexture(c);
  }
  return new THREE.MeshBasicMaterial({
    map: contactTex, color: 0x000000, transparent: true, opacity, depthWrite: false,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
  });
}
// under a person: one soft patch below the hips and one under each foot that fades as the foot lifts;
// `inner` is the subject's frame (metres, its ground at y = 0)
export function personContact(inner, person, mats) {
  const bones = {};
  person.traverse((o) => {
    if (!o.isBone) { return; }
    const n = o.name.replace(/\s+/g, "");
    if (/Pelvis$/.test(n)) { bones.hip = o; } else if (/LFoot$/.test(n)) { bones.lf = o; } else if (/RFoot$/.test(n)) { bones.rf = o; }
  });
  const geo = new THREE.PlaneGeometry(1, 1); geo.rotateX(-Math.PI / 2);
  const make = (mat, sx, sz) => { const m = new THREE.Mesh(geo, mat); m.scale.set(sx, 1, sz); m.renderOrder = 1; inner.add(m); return m; };
  const hip = make(mats.body, 0.85, 0.85);
  const feet = [[bones.lf, make(mats.foot.clone(), 0.2, 0.34)], [bones.rf, make(mats.foot.clone(), 0.2, 0.34)]];
  const v = new THREE.Vector3();
  return {
    meshes: [hip, ...feet.map(([, m]) => m)],
    update(prone = 0) {
      hip.scale.z = hip.scale.x + prone * 1.2;
      if (bones.hip) { bones.hip.getWorldPosition(v); inner.worldToLocal(v); hip.position.set(v.x, 0.011, v.z); }
      for (const [b, m] of feet) {
        if (!b) { m.visible = false; continue; }
        b.getWorldPosition(v); inner.worldToLocal(v);
        m.position.set(v.x, 0.012, v.z + 0.04);
        m.material.opacity = 0.55 * (1 - THREE.MathUtils.smoothstep(v.y, 0.1, 0.3));
      }
    },
  };
}

/* posture and build: each person stands a little differently (a lean of the spine, a tilt of the
   head), added on top of whatever clip plays, after every animation step */
export function postureRig(person, h) {
  const r = (k) => ((h >>> k) % 1000) / 1000 - 0.5;
  const offsets = [];
  const q = new THREE.Quaternion(); const e = new THREE.Euler();
  person.traverse((o) => {
    if (!o.isBone) { return; }
    const n = o.name.replace(/\s+/g, "");
    if (/Spine1$/.test(n)) { offsets.push([o, q.setFromEuler(e.set(0, r(3) * 0.12, r(7) * 0.16)).clone()]); }
    if (/Neck$/.test(n)) { offsets.push([o, q.setFromEuler(e.set(r(11) * 0.1, 0, r(13) * 0.14)).clone()]); }
    if (/Head$/.test(n)) { offsets.push([o, q.setFromEuler(e.set(r(17) * 0.16, r(19) * 0.2, r(23) * 0.12)).clone()]); }
  });
  // the mixer writes a bone only when its clip value changes: a bone it left alone still holds last
  // frame's offset pose, so the offset goes on the pose the clip gave, never on top of itself
  const state = offsets.map(([b, off]) => ({ b, off, base: b.quaternion.clone(), out: new THREE.Quaternion(), set: false }));
  return {
    apply(rest = 1) {
      for (const s of state) {
        if (!s.set || !s.b.quaternion.equals(s.out)) { s.base.copy(s.b.quaternion); }
        s.out.copy(s.base);
        if (rest > 0) { s.out.multiply(q.identity().slerp(s.off, rest)); }
        s.b.quaternion.copy(s.out);
        s.set = true;
      }
    },
  };
}

// how big a posed animal is: its box as its bones hold it (before they are worked out once, a skinned
// mesh gives its raw vertices' box, lying on its side)
export function animalBox(root) {
  root.updateMatrixWorld(true);
  root.traverse((o) => { if (o.isSkinnedMesh) { o.skeleton.update(); o.computeBoundingBox(); } });
  return new THREE.Box3().setFromObject(root);
}

// an animal's materials: colour and bump kept, physically based
export function dressAnimal(root) {
  root.traverse((o) => {
    if (!o.isMesh) { return; }
    o.castShadow = true;
    o.receiveShadow = true;
    o.frustumCulled = false;
    const list = Array.isArray(o.material) ? o.material : [o.material];
    const out = list.map((m) => {
      const std = new THREE.MeshStandardMaterial({
        name: m.name, map: m.map || null, normalMap: m.normalMap || null, bumpMap: m.bumpMap || null, bumpScale: 0.6,
        roughness: 0.88, metalness: 0, envMapIntensity: 0.85,
      });
      if (std.map) { std.map.colorSpace = THREE.SRGBColorSpace; std.map.anisotropy = 8; }
      return std;
    });
    o.material = Array.isArray(o.material) ? out : out[0];
  });
}

// Linear brightness of the original cloth, then pairs of fabric colours (top, trousers).
// In AVATARS order. Slot zero always keeps the original texture, including the user's denim.
const FABRICS = [
  [0.25, 0.073, [0x347778, 0x363941], [0xe0c18c, 0x364958], [0x687fa6, 0x66534b]], // shirt
  [0.017, 1, [0x324f46], [0x612f38], [0x3e4a60]], // knit dress
  [0.205, 0.021, [0x804b3a, 0x30363f], [0x526b58, 0x342e2b], [0x5a485f, 0x383e42]], // cardigan
  [0.064, 0.011, [0x333e4e, 0x302b28], [0x77563e, 0x1d2229], [0x374a3b, 0x282324]], // tweed
  [0.055, 0.14, [0x694139, 0x39424a], [0x404d3c, 0x484f59], [0x967e5d, 0x333539]], // denim
  [0.035, 0.036, [0x12615b, 0x292e39], [0x5b4070, 0x394555], [0x84352e, 0x3f3834]], // hoodie
  [0.48, 0.045, [0x987645, 0x3c4650], [0x576071, 0x433427], [0x944d38, 0x352f29]], // vest
  [0.029, 0.011, [0x33505c, 0x252830], [0x6b4535, 0x362e29], [0x4f3b52, 0x242733]], // blazer
  [0.019, 0.054, [0x67452c, 0x313d51], [0x234354, 0x55483c], [0x52323d, 0x272b31]], // leather
  [0.117, 0.006, [0x416263, 0x202535], [0x875147, 0x363036], [0x486188, 0x201f20]], // coat
  [0.71, 0.117, [0xa7c5d8, 0x3f4c64], [0xd2bfac, 0x36434a], [0xc3cfb1, 0x544c40]], // tie
  [0.011, 0.009, [0x283445, 0x283445], [0x493438, 0x493438], [0x36423b, 0x36423b]], // suit
  [0.058, 0.021, [0x205a76, 0x243244], [0x406644, 0x352e30], [0xa06828, 0x303239]], // track
  [0.092, 0.009, [0x795670, 0x2d242a], [0x5e7866, 0x35312d], [0x8c644b, 0x232c38]], // skirt
  [0.126, 0.43, [0x27788a, 0x7e96ae], [0xb64b38, 0x616779], [0x7351a9, 0x88a1b0]], // tee
  [0.131, 0.04, [0x206a84, 0x383a58], [0xb33937, 0x484038], [0x459365, 0x455070]], // jersey
  [0.071, 0.035, [0x284565, 0x333042], [0x774756, 0x363d55], [0x406d70, 0x304648]], // tunic
  [0.117, 0.26, [0x3a835e, 0x4d5661], [0xbd6039, 0x637690], [0x81528a, 0x5c819c]], // jumper
];
const COLOURS = FABRICS[0].length - 1;

// What figure `pick` wears in slot `slot`, as DYED takes it: [top, trousers].
export function fabric(pick, slot) {
  const [top, legs, ...pairs] = FABRICS[pick], dyes = slot ? pairs[slot - 1] : [];
  return [top, legs].map((k, i) => new THREE.Color(dyes[i] || 0).multiplyScalar(1 / k));
}

// Keep the uniforms themselves when freeing a colour for somebody already on screen.
function colour(outfit, slot) {
  outfit.slot = slot;
  [outfit.top.value, outfit.legs.value] = fabric(outfit.pick, slot);
}

// The nearest walkers get first choice of faces and colours absent among the memories.
export function streetOutfits(neighbours, turn, count = ADULTS.length) {
  const scores = ADULTS.map((_, pick) => ({
    pick, rank: (pick + turn) % ADULTS.length, slots: Array(COLOURS).fill(0),
  }));
  for (const { pick, slot, distance } of neighbours) {
    if (!scores[pick]) { continue; }
    scores[pick].rank += ADULTS.length * (1 + 20 / (1 + distance));
    scores[pick].slots[slot]++;
  }
  scores.sort((a, b) => a.rank - b.rank);
  return scores.slice(0, count).map(({ pick, slots }) => {
    let slot = (turn + pick) % COLOURS;
    const fewest = Math.min(...slots);
    while (slots[slot] !== fewest) { slot = (slot + 1) % COLOURS; }
    return { pick, slot };
  });
}

// The user's figure first, then first mention and id. Reserve saved choices before free picks.
export function createWardrobe(people, { avatars, userAvatar, preference, figure, hash }) {
  const outfits = new Map();
  const used = avatars.map(() => 0);
  const saved = avatars.map(() => 0);
  const slots = avatars.map(() => Array.from({ length: COLOURS }, () => new Set()));
  const waiting = { true: 0, false: 0 };

  function reserve({ pick, female, child } = {}, count) {
    if (pick != null) { saved[pick] += count; }
    else if (!child && female !== undefined) { waiting[female] += count; }
  }

  // A free pick can take either side unless only one has room after the known people.
  function spare() {
    const left = { true: 0, false: 0 };
    avatars.forEach(({ female, child }, i) => {
      if (!child && !used[i] && !saved[i]) { left[female] += 1; }
    });
    const women = left.true > waiting.true, men = left.false > waiting.false;
    return women === men ? undefined : women;
  }

  // Only the user always wears the original fabric. Make room by moving one
  // other wearer to an available colour, keeping their figure and uniforms.
  function recolour(rack, full, slot) {
    const other = [...full].findLast((o) => o !== outfits.get("user"));
    full.delete(other);
    rack[slot].add(other);
    colour(other, slot);
  }

  const adultCount = avatars.filter(a => !a.child).length;
  function wear(id, outfit, pick) {
    const rack = slots[pick];
    const least = Math.min(...rack.map((s) => s.size));
    let slot = id === "user" || avatars[pick].child ? 0 : hash(id, adultCount) % COLOURS;
    while (rack[slot].size > least) { slot = (slot + 1) % COLOURS; }
    if (id === "user" && slot !== 0) {
      recolour(rack, rack[0], slot);
      slot = 0;
    }
    rack[slot].add(outfit);
    used[pick] += 1;
    // A pending swap can still be showing the previous model with its own uniforms.
    outfit.top = {};
    outfit.legs = {};
    outfit.pick = pick;
    colour(outfit, slot);
  }

  function place(id, pref) {
    if (outfits.has(id)) { return outfits.get(id); }
    const outfit = {};
    outfits.set(id, outfit);
    if (id === "user") {
      outfit.auto = userAvatar;
    } else {
      pref ??= preference?.(id);
      const she = pref?.female ?? spare();
      let best = Infinity;
      avatars.forEach((a, i) => {
        if (a.child || (she !== undefined && she !== a.female)) { return; }
        // Fewest wearers first, then avoid a later saved pick. The hash breaks ties.
        const score = 2 * used[i] + Number(saved[i] > 0) + hash(id, i) / 4294967296;
        if (score < best) { best = score; outfit.auto = i; }
      });
    }
    wear(id, outfit, figure(id, outfit.auto, pref));
    return outfit;
  }

  place("user");
  const line = people.filter((p) => p.type === "person" && Number.isFinite(p.first))
    .sort((a, b) => a.first - b.first || (a.id < b.id ? -1 : 1))
    .map(({ id }) => ({ id, pref: preference?.(id) }));
  for (const { pref } of line) { reserve(pref, 1); }
  for (const { id, pref } of line) {
    reserve(pref, -1);
    place(id, pref);
  }

  // A card changes just its person. If a colour opens up in an overcrowded group, give it
  // to the last person sharing the busiest colour, without changing anyone else's figure.
  function change(id) {
    const outfit = place(id);
    const next = figure(id, outfit.auto);
    if (next === outfit.pick) { return; }
    const rack = slots[outfit.pick];
    const free = rack[outfit.slot];
    free.delete(outfit);
    used[outfit.pick] -= 1;
    const full = rack.reduce((a, b) => a.size >= b.size ? a : b);
    if (full.size > free.size + 1) { recolour(rack, full, outfit.slot); }
    wear(id, outfit, next);
  }
  return { place, change };
}

/* the crowd's budget: shadows from the nearest people only, a slower animation step far away */
export function createCrowd(camera, M, shadowReach = Infinity) {
  const at = new THREE.Vector3();
  let calls = 0;
  return {
    update(subjects, dt) {
      calls += 1;
      if (calls % 6 === 1) { // re-rank a few times a second
        const ranked = subjects.filter((s) => s.person && s.ent.present).map((s) => {
          s.inner.getWorldPosition(at);
          return { s, d: at.distanceTo(camera.position) / M };
        }).sort((a, b) => a.d - b.d);
        ranked.forEach(({ s, d }, i) => {
          const cast = i < NEAR_SHADOWS && d < shadowReach && !s.aboard; // (nor does the car it sits in)
          if (s.casting !== cast) { s.casting = cast; s.person.traverse((o) => { if (o.isMesh) { o.castShadow = cast; } }); }
          s.far = d > FAR_ANIM;
        });
      }
    },
    // how far to step one subject's animation this frame (0: not this frame)
    step(sub, dt) {
      if (!sub.far) { return dt; }
      sub.acc = (sub.acc || 0) + dt;
      if (sub.acc < FAR_STEP) { return 0; }
      const s = sub.acc; sub.acc = 0; return s;
    },
  };
}

/* blinking: the eyelid bones (each eye's upper lid toward its lower one), every few seconds at a
   person's own rhythm; nothing when a character has no lid bones */
export function blinkRig(person, seed) {
  const lids = [];
  person.traverse((o) => {
    if (!o.isBone) { return; }
    const m = /([LR])EyeBlinkTop$/.exec(o.name.replace(/\s+/g, ""));
    if (m) { lids.push({ top: o, side: m[1] }); }
  });
  person.traverse((o) => {
    if (!o.isBone) { return; }
    const m = /([LR])EyeBlinkBottom$/.exec(o.name.replace(/\s+/g, ""));
    if (m) { const lid = lids.find((l) => l.side === m[1]); if (lid && lid.top.parent === o.parent) { lid.bottom = o; } }
  });
  const pairs = lids.filter((l) => l.bottom).map((l) => ({ ...l, rest: l.top.position.clone(), shut: l.bottom.position.clone() }));
  if (!pairs.length) { return null; }
  let next = 1.5 + (seed % 300) / 100;
  let start = -1;
  return {
    // t: seconds; closed for a tenth of a second, opening over the next tenth
    update(t) {
      if (start < 0 && t > next) { start = t; }
      let k = 0;
      if (start >= 0) {
        const a = t - start;
        k = a < 0.07 ? a / 0.07 : a < 0.12 ? 1 : a < 0.24 ? 1 - (a - 0.12) / 0.12 : 0;
        if (a >= 0.24) { start = -1; next = t + 2.2 + ((seed = (seed * 1103515245 + 12345) >>> 0) % 400) / 100; }
      }
      for (const p of pairs) { p.top.position.copy(p.rest).lerp(p.shut, k * 0.82); }
    },
  };
}
