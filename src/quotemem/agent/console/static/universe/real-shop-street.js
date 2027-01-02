/* What somebody has on from the shop, drawn in the street (imported by real-shop-wear.js and real-shop.js).

   In its hall a piece is lit by the room's own lamps (real-shop-goods.js). Out of doors it takes the sun and its
   shadow, the sky, the lamps and the fog as the people do who wear it (real-people.js), with the same cloths.

   streetCloth(uniforms) → a material; uniforms: those of the shop's own (uCloth, uTile, uTint)
   swatch(uniforms) → a scrap of it on a skeleton, to have its shader ready before somebody goes out */

import * as THREE from "./three.js";
import { WEAVE } from "./real-shop-goods.js";

export function streetCloth({ uCloth, uTile, uTint }) {
  const m = new THREE.MeshStandardMaterial({ name: "ShopStreet", side: THREE.DoubleSide });
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, { uCloth, uTile, uTint });
    sh.vertexShader = sh.vertexShader.replace("#include <common>", `#include <common>
      attribute vec4 color; attribute vec4 surf; uniform vec2 uTile; varying vec2 vTile; varying vec4 vDye; varying vec4 vSurf;`)
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvTile = uv * uTile; vDye = color; vSurf = surf;");
    sh.fragmentShader = sh.fragmentShader.replace("#include <common>", `#include <common>
      uniform vec3 uTint; varying vec2 vTile; varying vec4 vDye; varying vec4 vSurf;${WEAVE}`)
      .replace("#include <map_fragment>", `int layer = int(vSurf.x + 0.5); float sheen = vSurf.w / 255.0;
        vec4 weave = texture(uCloth, vec3(vTile, float(layer)));
        diffuseColor.rgb *= dyed(pow(vDye.rgb, vec3(2.2)) * uTint, layer, weave.z);`)
      .replace("#include <normal_fragment_maps>", "normal = woven(normal, -vViewPosition, vTile, layer, weave.xy, sheen);")
      .replace("#include <roughnessmap_fragment>", "float roughnessFactor = clamp(vSurf.y / 255.0 * weave.w * 2.0, 0.03, 1.0);")
      .replace("#include <metalnessmap_fragment>", "float metalnessFactor = vSurf.z / 255.0;")
      // the panorama's sky, as on the people; the nap of a cloth catches light at its edge
      .replace("#include <lights_fragment_end>", `iblIrradiance *= vec3(0.5, 0.55, 0.66);
        #include <lights_fragment_end>
        float facing = saturate(dot(normal, geometryViewDir)); float nap = 1.0 + 3.0 * sheen * pow(1.0 - facing, 3.0);
        reflectedLight.directDiffuse *= nap * mix(vDye.a, 1.0, 0.4); reflectedLight.indirectDiffuse *= nap;`)
      .replace("#include <aomap_fragment>", `reflectedLight.indirectDiffuse *= vDye.a;
        reflectedLight.indirectSpecular *= saturate(pow(facing + vDye.a, exp2(-16.0 * roughnessFactor - 1.0)) - 1.0 + vDye.a);`);
  };
  m.customProgramCacheKey = () => "shop-street";
  return m;
}

export function swatch(uniforms) {
  const g = new THREE.BufferGeometry(), bone = new THREE.Bone();
  // Match the packed attributes of the worn piece. Some drivers specialise
  // the vertex shader again on seeing a different layout.
  for (const [name, size, Type = Float32Array, normalized = false] of [
    ["position", 3], ["normal", 4, Int8Array, true], ["uv", 2], ["color", 4, Uint8Array, true],
    ["surf", 4, Uint8Array], ["skinIndex", 4, Uint8Array], ["skinWeight", 4],
  ]) {
    g.setAttribute(name, new THREE.BufferAttribute(new Type(3 * size), size, normalized));
  }
  g.setIndex(new THREE.BufferAttribute(new Uint32Array([0, 1, 2]), 1));
  const mesh = new THREE.SkinnedMesh(g, streetCloth(uniforms));
  mesh.add(bone); mesh.bind(new THREE.Skeleton([bone]));
  mesh.receiveShadow = true;
  return mesh;
}
