/* The real skin's frame after the scene (imported by real-env.js only).

   One pass in the stage's composer draws the whole frame:
   1. the scene, once, into one multisampled target within the tier's pixels (real-budget.js), resolved
      once; nothing after it is multisampled;
   2. the ambient occlusion at half that size, from the scene's own depth (normals from the depth, no
      second draw of the scene), smoothed by its neighbours at the same depth;
   3. the lamps' bloom, from a quarter of that size down, and only while a lamp is in view;
   4. one full-screen shader to the canvas: the scene scaled up where it is smaller, occlusion, bloom, the
      tone curve, the colour grade (the lookup table), the vignette, and the lens (aberration, vignette,
      grain), in that order;
   5. the overlays (the memory cards), drawn over it at the canvas's own resolution, so their text is
      as sharp as the page's, each through the same grade (GRADE_GLSL).

   createRealPost({stage, M, lut, arrivals, lampsInView, beforeScene, afterScene, placed}) → post: pass (the
   composer's only one; the overlays wait for `placed`, the place under them), uniforms (the grade, shared with the overlays), overlay(scene) → off,
   setAO(on), setSamples(n), ao, sceneRT, release() (the targets, while the view is hidden; the next frame
   makes them again), stats(), dispose(). */

import * as THREE from "./three.js";
import { sceneScale } from "./real-budget.js";

const VERT = "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 1.0, 1.0); }";

// the grade of a display colour at a place on the canvas (0 to 1): the lookup table, a soft vignette and
// the lens's own; `uPx` is the canvas in pixels
export const GRADE_GLSL = `
  uniform highp sampler3D uLut; uniform float uLutN; uniform float uShade; uniform vec4 uLens; uniform vec2 uPx; uniform float uTime;
  vec3 qmGrade(vec3 c, vec2 at) {
    c = texture(uLut, vec3(0.5 / uLutN) + clamp(c, 0.0, 1.0) * (1.0 - 1.0 / uLutN)).rgb;
    vec2 d = at - 0.5;
    float r2 = dot(d, d);
    c *= 1.0 - 0.2 * uShade * smoothstep(0.25, 0.85, r2 * 2.2);
    c *= mix(1.0 - uLens.x, 1.0, smoothstep(0.85, 0.2, sqrt(r2) * 1.15));
    vec2 px = floor(at * uPx);
    float g = fract(sin(dot(px + fract(uTime * 7.31) * 113.0, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
    return c + g * uLens.y * (0.6 + 0.4 * (1.0 - dot(c, vec3(0.333))));
  }`;

// Keep the photographed sky's original grade. The square's ACES curve
// takes the same metered linear light after the multisample resolve.
const SQUARE_TONE = `
  #include <tonemapping_pars_fragment>
  vec3 qmTone(vec3 color) {
    color *= uExposure;
    return ACESFilmicToneMapping(color);
  }`;
const NEUTRAL_TONE = `
  // the near-identity tone curve of the photographed sky (three.js's neutral curve)
  vec3 qmTone(vec3 color) {
    const float S = 0.76; const float D = 0.15;
    color *= uExposure;
    float x = min(color.r, min(color.g, color.b));
    color -= x < 0.08 ? x - 6.25 * x * x : 0.04;
    float peak = max(color.r, max(color.g, color.b));
    if (peak < S) { return color; }
    float d = 1.0 - S;
    float np = 1.0 - d * d / (peak + d - S);
    color *= np / peak;
    return mix(color, vec3(np), 1.0 - 1.0 / (D * (peak - np) + 1.0));
  }`;

export const finalFragment = (local) => `
  uniform sampler2D tScene; uniform sampler2D tAO; uniform sampler2D tBloom; uniform highp sampler2D tDepth;
  uniform float uAO; uniform float uBloom; uniform vec2 uAOPx; uniform vec2 uNearFar; uniform float uExposure;
  uniform vec2 uScenePx; uniform bool uEnlarge;
  varying vec2 vUv;
  ${GRADE_GLSL}${local ? SQUARE_TONE : NEUTRAL_TONE}
  float viewZ(float depth) { return uNearFar.x * uNearFar.y / (uNearFar.y - depth * (uNearFar.y - uNearFar.x)); }
  // the occlusion's four nearest half-size texels, each weighed by how near its depth is to this pixel's
  float occlusion(vec2 uv) {
    float z = viewZ(texture2D(tDepth, uv).r);
    vec2 p = uv * uAOPx - 0.5; vec2 f = fract(p); vec2 b = (floor(p) + 0.5) / uAOPx; vec2 s = 1.0 / uAOPx;
    vec2 t0 = texture2D(tAO, b).rg; vec2 t1 = texture2D(tAO, b + vec2(s.x, 0.0)).rg;
    vec2 t2 = texture2D(tAO, b + vec2(0.0, s.y)).rg; vec2 t3 = texture2D(tAO, b + s).rg;
    vec4 w = vec4((1.0 - f.x) * (1.0 - f.y), f.x * (1.0 - f.y), (1.0 - f.x) * f.y, f.x * f.y) + 0.01;
    w /= 1e-3 + abs(vec4(t0.y, t1.y, t2.y, t3.y) - z) / z * 50.0;
    return dot(w, vec4(t0.x, t1.x, t2.x, t3.x)) / dot(w, vec4(1.0));
  }
  // the scene scaled up to the canvas: a Catmull-Rom filter in five fetches (edges crisp and even, where a
  // plain bilinear one steps), weighed by brightness so a glint leaves no dark ring round it
  vec3 tame(vec2 uv) { vec3 t = texture2D(tScene, uv).rgb; return t / (1.0 + max(t.r, max(t.g, t.b))); }
  vec3 enlarged(vec2 uv) {
    vec2 p = uv * uScenePx; vec2 c = floor(p - 0.5) + 0.5; vec2 f = p - c; vec2 f2 = f * f; vec2 f3 = f2 * f;
    vec2 w0 = f2 - 0.5 * (f3 + f); vec2 w1 = 1.5 * f3 - 2.5 * f2 + 1.0; vec2 w3 = 0.5 * (f3 - f2); vec2 w2 = 1.0 - w0 - w1 - w3;
    vec2 w = w1 + w2; vec2 m = (c + w2 / w) / uScenePx; vec2 a = (c - 1.0) / uScenePx; vec2 b = (c + 2.0) / uScenePx;
    vec4 k = vec4(w.x * w0.y, w0.x * w.y, w3.x * w.y, w.x * w3.y); float mid = w.x * w.y;
    vec3 s = tame(m) * mid + tame(vec2(m.x, a.y)) * k.x + tame(vec2(a.x, m.y)) * k.y + tame(vec2(b.x, m.y)) * k.z + tame(vec2(m.x, b.y)) * k.w;
    s = clamp(s / (mid + k.x + k.y + k.z + k.w), 0.0, 0.98);
    return s / (1.0 - max(s.r, max(s.g, s.b)));
  }
  void main() {
    vec2 d = vUv - 0.5;
    vec2 off = d * dot(d, d) * uLens.z * 4.0;
    vec3 c = texture2D(tScene, vUv).rgb;
    vec2 rb = vec2(texture2D(tScene, vUv + off).r, texture2D(tScene, vUv - off).b);
    if (uEnlarge) { vec3 e = enlarged(vUv); rb += e.rb - c.rb; c = e; } // the lens's fringe as it was
    c.rb = max(rb, 0.0);
    if (uAO > 0.0) { c *= mix(1.0, occlusion(vUv), uAO); }
    if (uBloom > 0.0) { c += texture2D(tBloom, vUv).rgb * uBloom; }
    c = sRGBTransferOETF(vec4(qmTone(c), 1.0)).rgb;
    gl_FragColor = vec4(qmGrade(c, vUv), 1.0);
  }`;

/* Ambient occlusion: the horizons along two directions through each pixel, turned from pixel to pixel in
   a four by four pattern that the smoothing pass averages out; nothing past uFade metres. */
const AO_FRAG = `
  uniform highp sampler2D tDepth; uniform vec2 uPx; uniform mat4 uProj; uniform mat4 uProjInv; uniform vec2 uNearFar;
  uniform float uRadius; uniform float uThick; uniform vec2 uFade;
  varying vec2 vUv;
  float viewZ(float depth) { return uNearFar.x * uNearFar.y / (uNearFar.y - depth * (uNearFar.y - uNearFar.x)); }
  vec3 posAt(vec2 uv, float z) { vec4 r = uProjInv * vec4(uv * 2.0 - 1.0, 1.0, 1.0); return r.xyz / -r.z * z; }
  vec3 at(vec2 uv) { return posAt(uv, viewZ(textureLod(tDepth, uv, 0.0).r)); }
  void main() {
    float z = viewZ(textureLod(tDepth, vUv, 0.0).r);
    if (z > uFade.y) { gl_FragColor = vec4(1.0, z, 0.0, 1.0); return; }
    vec3 p = posAt(vUv, z);
    vec2 s = 1.0 / uPx;
    vec3 l = at(vUv - vec2(s.x, 0.0)); vec3 r = at(vUv + vec2(s.x, 0.0)); vec3 b = at(vUv - vec2(0.0, s.y)); vec3 t = at(vUv + vec2(0.0, s.y));
    vec3 dx = abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p;
    vec3 dy = abs(b.z - p.z) < abs(t.z - p.z) ? p - b : t - p;
    vec3 n = normalize(cross(dx, dy));
    vec3 v = normalize(-p);
    ivec2 c = ivec2(gl_FragCoord.xy) & 3;
    float turn = float((c.x * 4 + c.y * 10 + (c.x & c.y) * 6) & 15) / 16.0;        // the pixel's direction
    float jump = float((c.y * 4 + c.x * 6 + (c.x ^ c.y) * 5) & 15) / 16.0;          // and its steps
    float px = uRadius * uProj[1][1] * 0.5 * uPx.y / z;                            // the radius on screen
    float ao = 0.0;
    for (int i = 0; i < DIRS; i++) {
      float a = (float(i) + turn) * 3.14159265 / float(DIRS);
      vec2 w = vec2(cos(a), sin(a));
      vec3 dir = vec3(w, 0.0);
      vec3 ob = normalize(cross(dir, v)); vec3 tan2 = cross(ob, v);
      vec3 ns = n - ob * dot(n, ob); ns = normalize(ns);
      vec3 tn = cross(ns, ob);
      vec2 h = vec2(dot(v, tn), -dot(v, tn));
      for (int j = 0; j < STEPS; j++) {
        float k = (float(j) + 0.35 + 0.65 * jump) / float(STEPS); k = k * k;
        vec2 o = w * max(px * k, float(j) + 1.0) * s;
        vec3 e = at(vUv + o) - p; float el = length(e);
        if (abs(e.z) < uThick) { h.x = max(h.x, mix(h.x, dot(v, e / el), 1.0 - smoothstep(uRadius * 0.6, uRadius * 1.2, el))); }
        e = at(vUv - o) - p; el = length(e);
        if (abs(e.z) < uThick) { h.y = max(h.y, mix(h.y, dot(v, e / el), 1.0 - smoothstep(uRadius * 0.6, uRadius * 1.2, el))); }
      }
      vec2 sh = sqrt(max(vec2(0.0), 1.0 - h * h));
      float nx = dot(ns, tan2); float ny = dot(ns, v);
      ao += nx * 0.5 * (acos(h.y) - acos(h.x) + sh.x * h.x - sh.y * h.y) + ny * 0.5 * (2.0 - h.x * h.x - h.y * h.y);
    }
    ao = clamp(ao / float(DIRS), 0.0, 1.0);
    gl_FragColor = vec4(mix(ao, 1.0, smoothstep(uFade.x, uFade.y, z)), z, 0.0, 1.0);
  }`;
// the four by four pattern averaged out, across pixels of about the same depth only
const AO_SMOOTH = `
  uniform sampler2D tAO; uniform vec2 uPx; uniform vec2 uFade; varying vec2 vUv;
  void main() {
    vec2 c = texture2D(tAO, vUv).rg;
    if (c.y > uFade.y) { gl_FragColor = vec4(c, 0.0, 1.0); return; }
    float s = 0.0; float w = 0.0;
    for (int y = -2; y < 2; y++) { for (int x = -2; x < 2; x++) {
      vec2 t = texture2D(tAO, vUv + (vec2(float(x), float(y)) + 0.5) / uPx).rg; // between texels: four at once
      float k = max(0.0, 1.0 - abs(t.y - c.y) / c.y * 25.0) + 1e-4;
      s += t.x * k; w += k;
    } }
    gl_FragColor = vec4(s / w, c.y, 0.0, 1.0);
  }`;

/* Bloom: what is brighter than the threshold (a lamp at most: one stray glint never makes a ball of light), at a quarter size, blurred there and at an eighth and a
   sixteenth, and put together at the quarter size. */
const BRIGHT_FRAG = `
  uniform sampler2D tScene; uniform vec2 uPx; uniform float uThreshold; varying vec2 vUv;
  vec3 pick(vec2 o) { vec3 c = min(texture2D(tScene, vUv + o / uPx).rgb, vec3(8.0)); return c * smoothstep(uThreshold, uThreshold + 0.01, dot(c, vec3(0.2126, 0.7152, 0.0722))); }
  void main() { gl_FragColor = vec4((pick(vec2(-1.0)) + pick(vec2(1.0, -1.0)) + pick(vec2(-1.0, 1.0)) + pick(vec2(1.0))) * 0.25, 1.0); }`;
const BLUR_FRAG = `
  uniform sampler2D tMap; uniform vec2 uStep; varying vec2 vUv;
  void main() {
    vec3 c = texture2D(tMap, vUv).rgb * WEIGHT0;
    BLURS
    gl_FragColor = vec4(c, 1.0);
  }`;
const JOIN_FRAG = `
  uniform sampler2D t0; uniform sampler2D t1; uniform sampler2D t2; uniform sampler2D t3; varying vec2 vUv;
  void main() { gl_FragColor = vec4(texture2D(t0, vUv).rgb * 0.68 + texture2D(t1, vUv).rgb * 0.64 + texture2D(t2, vUv).rgb * 0.6 + texture2D(t3, vUv).rgb * 0.56, 1.0); }`;
// a gaussian of `sigma` texels, two texels a fetch
function blurShader(sigma) {
  const R = Math.ceil(sigma * 2.4); const w = [];
  for (let i = 0; i <= R; i++) { w.push(Math.exp((-0.5 * i * i) / (sigma * sigma))); }
  const sum = w.reduce((a, x, i) => a + (i ? 2 : 1) * x, 0);
  let body = "";
  for (let i = 1; i <= R; i += 2) {
    const a = w[i] / sum; const b = (w[i + 1] || 0) / sum; const o = (i * a + (i + 1) * b) / (a + b);
    body += `c += (texture2D(tMap, vUv + uStep * ${o.toFixed(4)}).rgb + texture2D(tMap, vUv - uStep * ${o.toFixed(4)}).rgb) * ${(a + b).toFixed(6)};\n`;
  }
  return BLUR_FRAG.replace("WEIGHT0", (w[0] / sum).toFixed(6)).replace("BLURS", body);
}

export function createRealPost({ stage, M, lut, local = false, lampsInView = () => true, arrivals, beforeScene = () => {}, afterScene = () => {}, placed = Promise.resolve() }) {
  const { scene, camera, renderer, composer, bloom, lens } = stage;
  const own = [];
  const material = (name, fragmentShader, uniforms, defines = {}) => {
    const m = new THREE.ShaderMaterial({ name, vertexShader: VERT, fragmentShader, uniforms, defines, depthTest: false, depthWrite: false, toneMapped: false });
    m.blending = THREE.NoBlending;
    own.push(m);
    return m;
  };
  const target = (type, format, filter = THREE.LinearFilter) => new THREE.WebGLRenderTarget(2, 2, { type, format, depthBuffer: false, minFilter: filter, magFilter: filter });

  // the scene: packed high dynamic range colour (no alpha: nothing under it), and its depth to read
  const sceneRT = new THREE.WebGLRenderTarget(2, 2, local
    ? { type: THREE.HalfFloatType, samples: 4 }
    : { type: THREE.UnsignedInt101111Type, format: THREE.RGBFormat, samples: 4 });
  sceneRT.depthTexture = new THREE.DepthTexture(2, 2, THREE.UnsignedIntType);
  const aoRT = [target(THREE.HalfFloatType, THREE.RGFormat, THREE.NearestFilter), target(THREE.HalfFloatType, THREE.RGFormat, THREE.NearestFilter)];
  aoRT[0].texture.minFilter = aoRT[0].texture.magFilter = THREE.LinearFilter;
  const packed = () => target(THREE.UnsignedInt101111Type, THREE.RGBFormat);
  const bright = packed(); const joined = packed();
  const blurs = [1, 2, 4].map((k) => ({ k, a: packed(), b: packed() }));
  const targets = [sceneRT, ...aoRT, bright, joined, ...blurs.flatMap((b) => [b.a, b.b])];

  const nearFar = { value: new THREE.Vector2() }; const fade = { value: new THREE.Vector2(30 * M, 48 * M) };
  const aoPx = { value: new THREE.Vector2(1, 1) }; const scenePx = { value: new THREE.Vector2(1, 1) };
  const depth = { value: sceneRT.depthTexture };
  // the grade, shared with the overlays; the lens pass of the stage keeps its settings and its clock
  const L = lens.uniforms;
  const grade = {
    uLut: { value: lut.texture }, uLutN: { value: lut.size }, uShade: { value: 1 }, uPx: { value: new THREE.Vector2(1, 1) }, uTime: L.uTime,
    uLens: { value: new THREE.Vector4(L.uVignette.value, L.uGrain.value, L.uAberration.value, 0) },
  };
  const aoMat = material("RealAO", AO_FRAG, {
    tDepth: depth, uPx: aoPx, uProj: { value: camera.projectionMatrix }, uProjInv: { value: camera.projectionMatrixInverse }, uNearFar: nearFar,
    uRadius: { value: (local ? 0.92 : 0.55) * M }, uThick: { value: 1.2 * M }, uFade: fade,
  }, { DIRS: 2, STEPS: 4 });
  const smoothMat = material("RealAOSmooth", AO_SMOOTH, { tAO: { value: aoRT[0].texture }, uPx: aoPx, uFade: fade });
  const brightMat = material("RealBright", BRIGHT_FRAG, { tScene: { value: sceneRT.texture }, uPx: scenePx, uThreshold: { value: 2.4 } });
  const blurMats = [3.3, 4.7, 6.0].map((s, i) => material("RealBlur" + i, blurShader(s), { tMap: { value: null }, uStep: { value: new THREE.Vector2() } }));
  const joinMat = material("RealBloom", JOIN_FRAG, { t0: { value: bright.texture }, t1: { value: blurs[0].b.texture }, t2: { value: blurs[1].b.texture }, t3: { value: blurs[2].b.texture } });
  const finalMat = material("RealFinal", finalFragment(local), {
    tScene: { value: sceneRT.texture }, tAO: { value: aoRT[1].texture }, tBloom: { value: joined.texture }, tDepth: depth,
    uAO: { value: 0 }, uBloom: { value: 0 }, uAOPx: aoPx, uNearFar: nearFar, uExposure: { value: 1 }, uScenePx: scenePx, uEnlarge: { value: false }, ...grade,
  });
  if (local) {
    fade.value.set(42 * M, 65 * M);
    finalMat.uniforms.toneMappingExposure = { value: 0.88 }; // leave headroom for sunlit plaster after metering
  }
  const quad = new THREE.FullScreenQuad(finalMat);
  const overlays = [];
  let ready = false; let overlaysReady = false; let overlaysAsked = false;
  // A cleared frame while shaders compile is not a picture of the square.
  let placedDrawn = null;
  const firstPicture = placed.then(() => new Promise((resolve) => { placedDrawn = resolve; }));
  let aoOn = false; let bloomed = false; let overlaysOn = true; let scale = 1;

  const draw = (mat, to) => { quad.material = mat; renderer.setRenderTarget(to); quad.render(renderer); };
  const pass = new THREE.Pass();
  pass.needsSwap = false;
  let moving = false, tier;
  const previous = new THREE.Matrix4();
  pass.setSize = (w, h) => {
    const ratio = renderer.getPixelRatio();
    tier = stage.quality.name;
    scale = stage.compact && tier === "low" ? 0.8 : sceneScale(w / ratio, h / ratio, ratio, tier, moving);
    const sw = Math.max(2, Math.round(w * scale)); const sh = Math.max(2, Math.round(h * scale));
    const fit = (rt, k) => rt.setSize(Math.max(2, Math.ceil(sw / k)), Math.max(2, Math.ceil(sh / k)));
    fit(sceneRT, 1); aoRT.forEach((rt) => fit(rt, 2)); fit(bright, 4); fit(joined, 4);
    blurs.forEach((b) => { fit(b.a, 4 * b.k); fit(b.b, 4 * b.k); });
    finalMat.uniforms.uEnlarge.value = scale < 0.95;
    grade.uPx.value.set(w, h); scenePx.value.set(sw, sh); aoPx.value.set(aoRT[0].width, aoRT[0].height);
  };
  // nothing is drawn before its shaders are ready: the plain colour of the air first, then the scene
  const alone = (m) => new THREE.Mesh(quad._mesh.geometry, m);
  Promise.all([lut.made, arrivals.compile([alone(finalMat)], null, 3), arrivals.compile(own.filter((m) => m !== finalMat).map(alone), aoRT[0], 3)]).then(() => { ready = true; });
  pass.render = () => {
    if (!ready) { renderer.setRenderTarget(null); renderer.clear(); return; }
    // A click on a label need not resize every render target. Hold through a brief pause.
    const motion = stage.moving && (moving || !previous.equals(camera.matrixWorld));
    previous.copy(camera.matrixWorld);
    if (moving !== motion || tier !== stage.quality.name) {
      moving = motion;
      pass.setSize(grade.uPx.value.x, grade.uPx.value.y);
    }
    if (overlays.length && !overlaysAsked) { overlaysAsked = true; Promise.all([placed, arrivals.compile(overlays, null, 3, overlays[0])]).then(() => { overlaysReady = true; }); }
    const auto = renderer.autoClear;
    const shadows = renderer.shadowMap.autoUpdate;
    renderer.autoClear = true;
    renderer.setRenderTarget(sceneRT);
    beforeScene();
    renderer.render(scene, camera);
    afterScene();
    renderer.autoClear = false;
    renderer.shadowMap.autoUpdate = false;
    nearFar.value.set(camera.near, camera.far);
    if (aoOn) { draw(aoMat, aoRT[0]); draw(smoothMat, aoRT[1]); }
    bloomed = bloom.enabled && bloom.strength > 0 && lampsInView();
    if (bloomed) {
      brightMat.uniforms.uThreshold.value = bloom.threshold;
      draw(brightMat, bright);
      let from = bright;
      blurs.forEach((b, i) => {
        const u = blurMats[i].uniforms;
        u.tMap.value = from.texture; u.uStep.value.set(1 / b.a.width, 0); draw(blurMats[i], b.a);
        u.tMap.value = b.a.texture; u.uStep.value.set(0, 1 / b.a.height); draw(blurMats[i], b.b);
        from = b.b;
      });
      draw(joinMat, joined);
    }
    const f = finalMat.uniforms;
    f.uAO.value = aoOn ? (local ? 1 : 0.85) : 0; f.uBloom.value = bloomed ? 3 * bloom.strength : 0; f.uExposure.value = renderer.toneMappingExposure;
    draw(finalMat, null);
    if (placedDrawn) { placedDrawn(); placedDrawn = null; }
    if (overlaysReady && overlaysOn) { for (const s of overlays) { renderer.render(s, camera); } }
    renderer.shadowMap.autoUpdate = shadows;
    renderer.autoClear = auto;
  };

  // this look draws nothing with the stage's own passes: they leave the composer (never drawn, so they
  // hold no GPU memory), and its two targets stay unused too
  for (const p of [...composer.passes]) { composer.removePass(p); }
  composer.addPass(pass);

  function release() { targets.forEach((rt) => rt.dispose()); }
  return {
    pass, uniforms: grade, sceneRT, aoRT, finalMat, aoMat, firstPicture,
    overlay(s) { overlays.push(s); return () => { const i = overlays.indexOf(s); if (i >= 0) { overlays.splice(i, 1); } }; },
    setAO(on) { aoOn = Boolean(on); if (!on) { aoRT.forEach((rt) => rt.dispose()); } },
    setOverlays(on) { overlaysOn = Boolean(on); },
    setSamples(n) { if (sceneRT.samples !== n) { sceneRT.samples = n; sceneRT.dispose(); } },
    get ao() { return aoOn; },
    stats() { return { scene: [sceneRT.width, sceneRT.height], samples: sceneRT.samples, scale: Math.round(scale * 1000) / 1000, bloom: bloomed }; },
    release,
    dispose() { composer.removePass(pass); release(); own.forEach((m) => m.dispose()); quad.dispose(); },
  };
}
