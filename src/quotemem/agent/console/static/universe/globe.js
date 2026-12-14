/* QuoteMem memory universe: the user's home world, the one invented planet both the real skin's
   easter egg and the Cosmos look draw for "you".

   GLOBE_GLSL shades it for a ray given in the planet's own frame (radius 1): oceans, land, ice, wisps
   of cloud, a thin blue air, the city on its coast and the lights of its towns on the night side, lit
   by one distant sun. The egg (real-egg.js) draws it as one full-screen pass on its own small canvas
   (createGlobeOverlay): the haze, the curved horizon, then the whole world large in space; the
   Cosmos look draws the same world as the user's body (home.js), so the egg's last frame and the
   Cosmos web's first show one object. Original art: no real map or place.

   createGlobeOverlay(container, {zIndex, backdrop}) → {canvas, u (the uniforms), resize(w, h, fov),
   render(), dispose()}. uC is the globe's centre in the view camera's space, uRot turns camera axes
   into its own frame, uL points to its sun (camera axes). Output is premultiplied: with uBackdrop 0
   the space around the globe is transparent and its air adds light. */

import * as THREE from "./three.js";

/* the world's fixed features (its own frame) */
export const CITY = new THREE.Vector3(0.34, 0.52, 0.78).normalize();
export const EAST = new THREE.Vector3(0.92, -0.05, -0.38).normalize(); // roughly tangent at the city

/* The world for one ray (ro, rd: its own frame, radius 1), lit from L. Returns the surface colour
   seen through the air with alpha 1 where the ray meets the world, else alpha 0; `add` is the air's
   own light (in front of the surface, or round the limb where the ray misses). Colours are display
   values (the overlay shows them as they are; home.js maps them through the look's tone curve). */
export const GLOBE_GLSL = `
  float h31(vec3 p) { p = fract(p * 0.1031); p += dot(p, p.yzx + 33.33); return fract((p.x + p.y) * p.z); }
  float n3(vec3 p) {
    vec3 i = floor(p); vec3 f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(h31(i), h31(i + vec3(1, 0, 0)), f.x), mix(h31(i + vec3(0, 1, 0)), h31(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(h31(i + vec3(0, 0, 1)), h31(i + vec3(1, 0, 1)), f.x), mix(h31(i + vec3(0, 1, 1)), h31(i + vec3(1, 1, 1)), f.x), f.y), f.z);
  }
  // A uniform cap keeps the compiler from expanding each noise loop at first use.
  uniform int uMaxOctaves;
  float fbm(vec3 p, int oct) {
    float s = 0.0; float a = 0.5;
    for (int i = 0; i < min(oct, uMaxOctaves); i++) { s += a * n3(p); p = p * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5; }
    return s;
  }
  const vec3 AIR = vec3(0.32, 0.56, 1.0);
  const vec3 WARM_AIR = vec3(1.0, 0.8, 0.56);
  const float HS = 0.0075;            // the air's scale height (globe radii)
  const float RA = 1.0 + 7.0 * 0.0075; // the top of the air
  vec2 sphere(vec3 ro, vec3 rd, float r) { float b = dot(ro, rd); float c = dot(ro, ro) - r * r; float d = b * b - c; if (d < 0.0) { return vec2(1e9, -1e9); } d = sqrt(d); return vec2(-b - d, -b + d); }
  // air glow and the light it takes out along the ray from the camera to tHit
  vec3 air(vec3 ro, vec3 rd, float tHit, vec3 L, out float trans) {
    vec2 s = sphere(ro, rd, RA);
    float t0 = max(0.0, s.x); float t1 = min(s.y, tHit);
    trans = 1.0;
    if (t1 <= t0) { return vec3(0.0); }
    float dt = (t1 - t0) / 10.0; float tau = 0.0; vec3 glow = vec3(0.0);
    for (int i = 0; i < 10; i++) {
      vec3 p = ro + rd * (t0 + dt * (float(i) + 0.5));
      float r = length(p);
      float dens = exp(-max(0.0, r - 1.0) / HS);
      float lit = smoothstep(-0.18, 0.25, dot(p / r, L));
      tau += dens * dt / HS * 0.11;
      glow += dens * lit * exp(-tau) * dt / HS * 0.11;
    }
    trans = exp(-tau);
    // blue, with a warm band where the light grazes it (dusk)
    return glow * mix(AIR, WARM_AIR, 0.2) * 1.55 + vec3(1.0, 0.55, 0.3) * glow * 0.2 * (1.0 - smoothstep(0.0, 0.3, glow.x));
  }
  // the air's soft rim round the limb, warm on the day side, seen once the world is small (from
  // farther than about two radii); its light is added round the world, gone well before 1.5 radii
  vec3 halo(vec3 ro, vec3 rd, vec3 L) {
    float b = dot(ro, rd); float dc = sqrt(max(0.0, dot(ro, ro) - b * b));
    if (b >= 0.0 || dc <= 1.0) { return vec3(0.0); }
    vec3 side = normalize(ro - rd * b);
    float lit = smoothstep(-0.3, 0.6, dot(side, L));
    float h = exp(-(dc - 1.0) * 5.0) * (1.0 - smoothstep(1.3, 1.5, dc)) * (0.25 + 0.75 * lit) * smoothstep(1.3, 2.6, length(ro));
    return mix(AIR, WARM_AIR, 0.7 * lit) * 0.55 * h; // a rim, not a corona; gone by 1.5 radii (home.js's shell)
  }
  // a soft shoulder at the top: the brightest clouds, ice, air and lights roll off below 0.8, under
  // where the Cosmos look's bloom starts (about 0.84 on the screen): no blown-out patch, no glare
  // that reads as a star, and the home planet comes out of that look's post-processing as the egg
  // draws it; below 0.68 every colour keeps its light
  vec3 shoulder(vec3 c) { return mix(c, 0.68 + 0.12 * (1.0 - exp(-(c - 0.68) / 0.12)), step(0.68, c)); }
  vec4 globeShade(vec3 ro, vec3 rd, vec3 L, float time, vec3 city, vec3 east, out vec3 add) {
    vec2 hit = sphere(ro, rd, 1.0);
    float tHit = hit.x > 0.0 ? hit.x : 1e9;
    float trans;
    vec3 glow = air(ro, rd, tHit, L, trans);
    add = glow;
    if (tHit > 1e8) { add = shoulder(glow + halo(ro, rd, L)); return vec4(0.0); }
    vec3 n = normalize(ro + rd * tHit);   // its own frame
    vec3 q = n;
    float dCity = length(q - city);
    float far = clamp(tHit * 8.0, 0.0, 1.0); // fine detail only near the camera
    // land and sea: noise, a coast through the city (sea to its east), ice at the poles
    int oct = far < 0.5 ? 9 : 7; // finer coasts and clouds near the camera
    float e = fbm(q * 2.3 + 4.0, oct) - 0.5;
    e += 0.5 * exp(-dCity * dCity / 0.03) * clamp(-dot(q - city, east) * 30.0 + (fbm(q * 40.0, 4) - 0.5) * 2.5, -1.0, 1.0);
    float land = smoothstep(0.0, 0.012, e);
    float lat = abs(q.y);
    vec3 sea = mix(vec3(0.012, 0.05, 0.11), vec3(0.03, 0.14, 0.22), smoothstep(-0.08, 0.0, e));
    float dry = fbm(q * 5.0 + 11.0, 5);
    vec3 ground = mix(vec3(0.11, 0.2, 0.07), vec3(0.38, 0.31, 0.18), smoothstep(0.42, 0.62, dry));
    ground = mix(ground, vec3(0.16, 0.15, 0.13), smoothstep(0.55, 0.75, e * 1.6 + 0.4) * 0.6);
    ground *= 0.85 + 0.3 * fbm(q * 60.0, 3) * (1.0 - far * 0.5);
    // the city: a grey-tan patch of streets on the shore
    float town = exp(-dCity * dCity / 0.00035) * land;
    float grid = 1.0 - smoothstep(0.0, 0.25 + 0.75 * far, min(abs(fract(q.x * 900.0) - 0.5), abs(fract(q.z * 900.0) - 0.5)) * 2.0 - 0.6);
    ground = mix(ground, vec3(0.42, 0.39, 0.35) * (0.8 + 0.25 * grid), clamp(town * 1.6 * (1.0 - far), 0.0, 0.85));
    vec3 surf = mix(sea, ground, land);
    surf = mix(surf, vec3(0.7, 0.74, 0.8), smoothstep(0.8, 0.9, lat + (fbm(q * 9.0, 3) - 0.5) * 0.15));
    float diff = dot(n, L);
    float lightK = smoothstep(-0.06, 0.25, diff) * (0.32 + 0.68 * clamp(diff, 0.0, 1.0));
    vec3 sunCol = mix(vec3(1.0, 0.62, 0.36), vec3(1.0, 0.96, 0.9), smoothstep(0.0, 0.35, diff));
    vec3 c = surf * lightK * sunCol * 2.0;
    // the sea's glint
    vec3 hv = normalize(L - rd);
    c += (1.0 - land) * pow(max(dot(n, hv), 0.0), 120.0) * smoothstep(0.0, 0.2, diff) * vec3(1.0, 0.82, 0.6) * 0.9;
    // clouds, drifting slowly, lit with the ground
    float cl = smoothstep(0.52, 0.78, fbm(q * 3.4 + vec3(time * 0.006, 0.0, 0.0), oct - 1));
    cl *= 1.0 - exp(-dCity * dCity / 0.0006) * 0.8; // a clear sky over the city
    c = mix(c, vec3(0.92, 0.94, 0.98) * (0.07 + lightK * 1.0) * sunCol, cl * 0.8);
    // lights on the night side only: towns along the coasts, the city brightest
    float night = smoothstep(0.08, -0.12, diff);
    float towns = smoothstep(0.52, 0.84, fbm(q * 14.0 + 5.0, 4)) * land * smoothstep(0.05, 0.0, abs(e - 0.03) - 0.08);
    float spark = pow(n3(q * 380.0), 3.0) * (1.0 - far * 0.7);
    float lights = towns * (0.55 + spark) + town * (0.8 + 0.8 * grid) * 1.2 + exp(-dCity * dCity / 0.002) * land * 1.1;
    c += night * lights * (1.0 - cl * 0.6) * vec3(1.0, 0.72, 0.4) * 2.1;
    add = vec3(0.0);
    return vec4(shoulder(c * trans + glow), 1.0);
  }`;

const VERT = `
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
const FRAG = `
  precision highp float;
  varying vec2 vUv;
  uniform vec2 uTan;        // tan(fov/2) across and up
  uniform vec3 uC;          // the globe's centre in the camera's space (radius 1)
  uniform mat3 uRot;        // the camera's space → the globe's own frame
  uniform vec3 uL;          // toward the sun, in the camera's space
  uniform vec3 uCity;       // the city on the globe (its own frame)
  uniform vec3 uEast;       // the city's sea side
  uniform float uScene;     // 0: only haze and the hint; 1: the world in space
  uniform float uGlobe;     // 0: space alone (reduced motion's crossfade)
  uniform float uBackdrop;  // 1: the egg's own space and stars; 0: transparent round the globe
  uniform float uHaze;      // the haze over everything
  uniform float uHint;      // the faint hint at the limit (the top edge)
  uniform float uStars;
  uniform float uTime;
  uniform float uOpacity;   // the whole overlay
  uniform float uPx;        // radians per pixel (for anti-aliasing)
  ${GLOBE_GLSL}
  // stars on the celestial sphere (the globe's frame, so they turn with the view)
  float stars(vec3 d) {
    float s = 0.0;
    for (int l = 0; l < 2; l++) {
      float scale = l == 0 ? 70.0 : 170.0;
      vec3 q = d * scale; vec3 c = floor(q);
      float h = h31(c + float(l) * 17.0);
      if (h > (l == 0 ? 0.9 : 0.955)) {
        vec3 p = c + 0.5 + 0.35 * (vec3(h31(c + 3.1), h31(c + 7.7), h31(c + 1.3)) - 0.5);
        float dist = length(q - p) / scale;
        float size = max(uPx * 0.9, 0.00045);
        s += smoothstep(size * 1.6, 0.0, dist) * (0.35 + 0.65 * fract(h * 37.0)) * (l == 0 ? 1.0 : 0.6);
      }
    }
    return s;
  }
  const vec3 SPACE = vec3(0.016, 0.035, 0.043);

  void main() {
    vec3 rd = normalize(vec3((vUv.x * 2.0 - 1.0) * uTan.x, (vUv.y * 2.0 - 1.0) * uTan.y, -1.0));
    vec3 base = SPACE + vec3(0.85, 0.9, 1.0) * stars(uRot * rd) * uStars; // drawn with alpha a
    float a = uScene * uBackdrop;
    vec3 add = vec3(0.0);                                                   // added light
    if (uScene > 0.0 && uGlobe > 0.0) {
      // the world in its own frame: the camera at -uC, the ray turned by uRot
      vec4 g = globeShade(uRot * -uC, uRot * rd, uRot * normalize(uL), uTime, uCity, uEast, add);
      if (g.a > 0.0) { base = g.rgb; a = uScene; }
    }
    // the hint: the top edge thins to space and a few stars
    if (uHint > 0.0 && uScene < 1.0) {
      float band = smoothstep(0.62, 1.0, vUv.y) * uHint;
      vec3 hint = mix(vec3(0.05, 0.08, 0.11), SPACE, smoothstep(0.75, 1.0, vUv.y)) + vec3(0.9, 0.94, 1.0) * stars(rd) * 1.4;
      base = mix(base, hint, band * (1.0 - uScene));
      a = max(a, band * 0.85);
    }
    // the haze: a pale, bright veil
    vec3 hazeCol = mix(vec3(0.78, 0.84, 0.9), vec3(0.9, 0.86, 0.78), vUv.y * 0.6);
    base = mix(base, hazeCol, uHaze);
    a = max(a, uHaze);
    gl_FragColor = vec4(base * a + add * uScene * (1.0 - uHaze), a) * uOpacity;
  }`;

/* The overlay: a canvas over the view and its one pass. zIndex: over the view's canvas and labels as
   needed; backdrop: 1 the egg's own space, 0 transparent round the globe. */
export function createGlobeOverlay(container, { zIndex = 30, backdrop = 1 } = {}) {
  const canvas = document.createElement("canvas");
  canvas.className = "globe-canvas";
  canvas.setAttribute("aria-hidden", "true");
  Object.assign(canvas.style, { position: "absolute", left: "0", top: "0", width: "100%", height: "100%", zIndex: String(zIndex), pointerEvents: "none", display: "block" });
  container.appendChild(canvas);
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, premultipliedAlpha: true, antialias: false, preserveDrawingBuffer: true, powerPreference: "high-performance" });
  renderer.setClearColor(0x000000, 0);
  const u = {
    uMaxOctaves: { value: 9 },
    uTan: { value: new THREE.Vector2(1, 1) }, uC: { value: new THREE.Vector3(0, -1.01, 0) }, uRot: { value: new THREE.Matrix3() },
    uL: { value: new THREE.Vector3(0, 1, 0) }, uCity: { value: CITY.clone() }, uEast: { value: EAST.clone() },
    uScene: { value: 0 }, uGlobe: { value: 1 }, uBackdrop: { value: backdrop }, uHaze: { value: 0 }, uHint: { value: 0 },
    uStars: { value: 0 }, uTime: { value: 0 }, uOpacity: { value: 1 }, uPx: { value: 0.001 },
  };
  const material = new THREE.ShaderMaterial({ uniforms: u, vertexShader: VERT, fragmentShader: FRAG, depthTest: false, depthWrite: false, transparent: true });
  const geometry = new THREE.PlaneGeometry(2, 2);
  const mesh = new THREE.Mesh(geometry, material);
  mesh.frustumCulled = false;
  const scene = new THREE.Scene();
  scene.add(mesh);
  const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  return {
    canvas, u,
    resize(width, height, fov) {
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25)); // one full-screen pass: kept light
      renderer.setSize(width, height, false);
      const ty = Math.tan(THREE.MathUtils.degToRad(fov) / 2);
      u.uTan.value.set(ty * (width / Math.max(1, height)), ty);
      u.uPx.value = (2 * ty) / (Math.max(1, height) * renderer.getPixelRatio());
    },
    render() { renderer.render(scene, cam); },
    dispose() {
      geometry.dispose(); material.dispose();
      canvas.remove(); // off the page first, so no browser composites a canvas whose context is going
      renderer.dispose();
      renderer.forceContextLoss();
    },
  };
}
