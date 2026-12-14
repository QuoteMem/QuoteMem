/* QuoteMem memory universe: "you" in the Cosmos look, a home planet.

   The user's body at the centre of the Memory web and of the Memory universe is a planet, the same
   invented world the real skin's easter egg rises from (globe.js: oceans, land, ice, wisps of cloud,
   a thin blue air, the city's lights on its night side only). It is the centre by its size (the most
   memories: the largest radius), by its place (the layout keeps a clear radius round it) and by its
   light, a planet's: a bright day side, a warm rim of air along the lit limb, lively city lights on the
   night side, with no corona and nothing past white (globe.js keeps a soft shoulder). Every body in the
   look takes its light from one distant sun out of view (SUN_DIR, the same direction for the subject
   planets' shading), so the home planet has a day side and a night side.

   It is drawn per pixel, a ray through the world in its own frame (GLOBE_GLSL, the egg's own shading),
   so the egg's last frame and this body are one object; the display colours that shading gives are
   taken back through the look's tone curve (ACES filmic, sRGB) so they come out of the look's own
   post-processing as they are. A body mesh draws the world, a larger back-faced shell its air and
   halo round the limb (both from GLOBE_GLSL, so the egg's world has them too).

   createHome(stage, {radius}) → the planet interface (object, body, radius, setRadius, setColor,
   setRim, setEmphasis, setDim, dispose) and setClock(t) (its clouds' clock, kept in step with the egg's world).
   SUN_DIR, SUN_GLSL (the same direction as a GLSL vec3), HOME_FRAME (the world's fixed turn). */

import * as THREE from "./three.js";
import { GLOBE_GLSL, CITY, EAST } from "./globe.js";

/* one distant sun out of view, above and to the left of the Memory web's default view, so a third of
   every body seen from there is in shadow */
export const SUN_DIR = new THREE.Vector3(-0.888, 0.459, 0.04).normalize();
export const SUN_GLSL = `vec3(${SUN_DIR.x.toFixed(4)}, ${SUN_DIR.y.toFixed(4)}, ${SUN_DIR.z.toFixed(4)})`;
/* the world's fixed turn in the scene: its city faces the Memory web's default view, a little past
   the line between day and night (so its lights show), its north up */
export const HOME_FRAME = (() => {
  const view = new THREE.Vector3(-0.352, 0.5, 0.791).normalize(); // the default 3D view's direction
  const away = SUN_DIR.clone().addScaledVector(view, -SUN_DIR.dot(view)).normalize().negate();
  const toward = view.clone().multiplyScalar(Math.cos(0.75)).addScaledVector(away, Math.sin(0.75)).normalize();
  const q = new THREE.Quaternion().setFromUnitVectors(CITY, toward);
  const north = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
  const up = new THREE.Vector3(0, 1, 0);
  const n0 = north.addScaledVector(toward, -north.dot(toward)).normalize();
  const u0 = up.addScaledVector(toward, -up.dot(toward)).normalize();
  const angle = Math.atan2(new THREE.Vector3().crossVectors(n0, u0).dot(toward), n0.dot(u0));
  return new THREE.Quaternion().setFromAxisAngle(toward, angle).multiply(q);
})();

const SHELL = 1.5; // the air's soft halo reaches this far (radii)
const BODY_GEO = new THREE.SphereGeometry(1, 96, 64);
const SHELL_GEO = new THREE.SphereGeometry(SHELL, 64, 40);

/* the look's tone curve (three.js ACES filmic and its matrices), backwards */
const ACES_IN = new THREE.Matrix3().set(0.59719, 0.35458, 0.04823, 0.07600, 0.90834, 0.01566, 0.02840, 0.13383, 0.83777);
const ACES_OUT = new THREE.Matrix3().set(1.60475, -0.53108, -0.07367, -0.10208, 1.10813, -0.00605, -0.00327, -0.07276, 1.07602);
const ACES_IN_INV = ACES_IN.clone().invert();
const ACES_OUT_INV = ACES_OUT.clone().invert();

const VERT = `
  varying vec3 vWorld;
  void main() {
    vec4 w = modelMatrix * vec4(position, 1.0);
    vWorld = w.xyz;
    gl_Position = projectionMatrix * viewMatrix * w;
  }`;
const FRAG = `
  uniform mat3 uToLocal; uniform vec3 uCenter; uniform float uRadius; uniform vec3 uSun; uniform float uClock;
  uniform vec3 uCity; uniform vec3 uEast; uniform vec3 uAmber; uniform float uEmphasis; uniform float uDim;
  uniform float uShell; uniform mat3 uOutInv; uniform mat3 uInInv; uniform float uExpo;
  varying vec3 vWorld;
  ${GLOBE_GLSL}
  vec3 toLinear(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
  // a display colour → the light that the look's tone curve turns into it
  vec3 untone(vec3 d) {
    vec3 v = clamp(uOutInv * toLinear(clamp(d, 0.0, 0.95)), 0.0, 0.9); // the top kept off the curve's knee: no bloom that reads as a star
    vec3 A = 1.0 - 0.983729 * v; vec3 B = 0.0245786 - 0.4329510 * v; vec3 C = -0.000090537 - 0.238081 * v;
    vec3 u = (-B + sqrt(max(B * B - 4.0 * A * C, 0.0))) / (2.0 * A);
    return max(uInInv * u, 0.0) / uExpo;
  }
  void main() {
    vec3 ro = uToLocal * ((cameraPosition - uCenter) / uRadius);
    vec3 rd = uToLocal * normalize(vWorld - cameraPosition);
    vec3 L = uToLocal * uSun;
    vec3 add;
    if (uShell < 0.5) { // a pixel of the ball whose ray just misses the world (rounding, at the limb) looks at its very edge instead: never a dark speck
      vec3 toMid = -normalize(ro); float s = 0.9985 / length(ro);
      if (length(ro - dot(ro, rd) * rd) > 0.9985 && s < 1.0) { rd = toMid * sqrt(1.0 - s * s) + normalize(rd - dot(rd, toMid) * toMid) * s; }
    }
    vec4 g = globeShade(ro, rd, L, uClock, uCity, uEast, add); // round the world, add holds its air and halo
    float keep = 1.0 - 0.6 * uDim;
    if (uShell > 0.5) {
      if (g.a > 0.0) { discard; }
      float b = dot(ro, rd); float dc = sqrt(max(0.0, dot(ro, ro) - b * b));
      float near = b < 0.0 && dc > 1.0 ? exp(-(dc - 1.0) * 6.0) * smoothstep(1.3, 2.6, length(ro)) : 0.0;
      vec3 c = add * keep + uAmber * near * uEmphasis * 0.5;
      gl_FragColor = vec4(untone(c), 1.0);
      return;
    }
    vec3 c = g.a > 0.0 ? g.rgb : add;
    float mu = clamp(dot(normalize(uToLocal * (vWorld - uCenter)), -rd), 0.0, 1.0);
    c = c * keep + uAmber * pow(1.0 - mu, 2.4) * uEmphasis * 0.6; // hover and selection: an amber rim
    gl_FragColor = vec4(untone(c), 1.0);
  }`;

export function createHome(stage, { radius = 1 } = {}) {
  const group = new THREE.Group();
  const toLocal = new THREE.Matrix3().setFromMatrix4(new THREE.Matrix4().makeRotationFromQuaternion(HOME_FRAME)).transpose();
  const expo = (stage.renderer && Number.isFinite(stage.renderer.toneMappingExposure) ? stage.renderer.toneMappingExposure : 1) / 0.6;
  const shared = {
    uMaxOctaves: { value: 9 },
    uToLocal: { value: toLocal }, uCenter: { value: new THREE.Vector3() }, uRadius: { value: radius },
    uSun: { value: SUN_DIR.clone() }, uClock: { value: 0 }, uCity: { value: CITY.clone() }, uEast: { value: EAST.clone() },
    uAmber: { value: new THREE.Color(0xe0a73a) }, uEmphasis: { value: 0 }, uDim: { value: 0 },
    uOutInv: { value: ACES_OUT_INV }, uInInv: { value: ACES_IN_INV }, uExpo: { value: expo },
  };
  const body = new THREE.Mesh(BODY_GEO, new THREE.ShaderMaterial({
    uniforms: { ...shared, uShell: { value: 0 } }, vertexShader: VERT, fragmentShader: FRAG,
  }));
  const shell = new THREE.Mesh(SHELL_GEO, new THREE.ShaderMaterial({
    uniforms: { ...shared, uShell: { value: 1 } }, vertexShader: VERT, fragmentShader: FRAG,
    side: THREE.BackSide, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  shell.renderOrder = 2;
  group.add(body, shell);
  const center = new THREE.Vector3();
  // its centre for the shading, the frame it is drawn in (before each draw: the group may move)
  body.onBeforeRender = () => { body.getWorldPosition(center); shared.uCenter.value.copy(center); };
  shell.onBeforeRender = body.onBeforeRender;
  const offF = stage.onFrame((dt) => { if (!stage.reducedMotion) { shared.uClock.value += dt; } });
  let r = radius;
  function apply() { body.scale.setScalar(r); shell.scale.setScalar(r); shared.uRadius.value = r; }
  apply();
  return {
    object: group, body, home: true,
    get radius() { return r; },
    setRadius(value) { r = value; apply(); },
    setColor() {}, setRim() {},
    setEmphasis(value, color = null) { shared.uEmphasis.value = value; shared.uAmber.value.set(color || 0xe0a73a); },
    setDim(value) { shared.uDim.value = value; },
    setClock(value) { shared.uClock.value = value; },
    dispose() { offF(); body.material.dispose(); shell.material.dispose(); },
  };
}
