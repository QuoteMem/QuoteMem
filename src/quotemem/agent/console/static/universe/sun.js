/* QuoteMem memory universe: the user's star, a living sun with a flowing surface and
   flares, bright when selected but never glaring. Both kits' createPlanet hand the star to
   createSun, so the Universe and the Memory web draw the same sun.

   - surface   slowly flowing convective plasma: a domain-warped flow carries broad brighter and
               darker regions and bright ridged veins (they read at the star's default size), and
               granules whose centres churn (Worley noise on a warped grid, each granule its own
               brightness; they show in the bright regions, gentler in close-ups, and fade out below
               about 2 px a cell, so the disc never shimmers); limb darkening (cream-gold
               centre, deep amber edge) and faculae near the limb. Cream-gold from the brand's
               amber and paper, with capped luminance: only the brightest grains reach the bloom
               threshold.
   - limb      a thin chromosphere, the modest corona with a few slow streamers, and,
               rarely, a prominence arching from the limb: it erupts with a small flare at its
               feet, rises over seconds, its knots drain along the loop, then it fades. Two event
               slots, each active in about 60% of its cycles (37 s and 53 s of sun time), so the
               sun is mostly quiet.
   - selection the star lifts only slightly (its darker plasma ×1.16, never past the bloom
               threshold, and a thin rim in the selection or pick colour; the corona +12%); the
               HUD bracket, a bolder label and its lit connections show the selection.
   - motion    the sun keeps its own clock: high runs it at full speed, medium at 60% with less
               fine detail, low stops it (no prominences); reduced motion stops it.

   Cost: one sphere (about 30 value-noise and 27 Worley lookups a pixel) and one camera-facing
   quad round it; no per-frame allocation. #debug=1: window.__qmu_sun ({at(t), find(t0, t1),
   events(t)}) sets the sun clock and finds prominences, for screenshots and the sun clip. */

import * as THREE from "./three.js";

const SPHERE = new THREE.SphereGeometry(1, 96, 64);
const QUAD = new THREE.PlaneGeometry(2, 2);

/* Events: prominences and the flares at their feet ------------------------------------------- */
// Each slot runs cycles of `period` s (sun time); a cycle is active when its hash < CHANCE, and its
// event starts somewhere in the cycle and lives LIFE s. The GLSL below mirrors eventsAt().
const SLOTS = [{ period: 37, key: 0 }, { period: 53, key: 97 }];
const CHANCE = 0.6;
const LIFE = 19;
const EXTENT = 2.2; // the limb quad's half size, in silhouette radii

const f32 = Math.fround;
function hash(p) { // GLSL sunHash11, in float32
  let x = f32(p * 0.1031); x = f32(x - Math.floor(x));
  x = f32(x * f32(x + 33.33));
  x = f32(x * f32(x + x));
  return x - Math.floor(x);
}
const smooth = (a, b, x) => { const k = Math.max(0, Math.min(1, (x - a) / (b - a))); return k * k * (3 - 2 * k); };
function eventsAt(t) {
  return SLOTS.map((s, i) => {
    const c = Math.floor(t / s.period);
    const k = c + s.key;
    const tl = t - c * s.period - hash(k + 4.5) * (s.period - LIFE);
    const on = hash(k + 0.5) < CHANCE && tl >= 0 && tl <= LIFE;
    const env = on ? smooth(0, 4, tl) * (1 - smooth(LIFE * 0.5, LIFE, tl)) : 0;
    return { slot: i, angle: hash(k + 1.5) * Math.PI * 2, env, age: on ? tl : -1 };
  });
}

const SUN_GLSL = `
  uniform float uT;
  uniform float uProm;
  float sunHash11(float p) { p = fract(p * 0.1031); p *= p + 33.33; p *= p + p; return fract(p); }
  float sunHash13(vec3 p) { p = fract(p * 0.1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
  vec3 sunHash33(vec3 p) { p = fract(p * vec3(0.1031, 0.1030, 0.0973)); p += dot(p, p.yxz + 33.33); return fract((p.xxy + p.yxx) * p.zyx); }
  float sunNoise(vec3 x) {
    vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(sunHash13(i), sunHash13(i + vec3(1, 0, 0)), f.x),
                   mix(sunHash13(i + vec3(0, 1, 0)), sunHash13(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(sunHash13(i + vec3(0, 0, 1)), sunHash13(i + vec3(1, 0, 1)), f.x),
                   mix(sunHash13(i + vec3(0, 1, 1)), sunHash13(i + vec3(1, 1, 1)), f.x), f.y), f.z);
  }
  float sunFbm(vec3 p, float octaves) {
    float a = 0.5; float s = 0.0; float n = 0.0;
    for (int i = 0; i < 4; i++) {
      if (float(i) >= octaves) { break; }
      s += a * sunNoise(p); n += a; p = p * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5;
    }
    return s / n;
  }
  // event i: (angle, half width, height, envelope); flare: the burst at its feet as it erupts
  vec4 sunEvent(float period, float key, out float flare, out float rise, out float seed) {
    float c = floor(uT / period);
    float k = c + key;
    float tl = uT - c * period - sunHash11(k + 4.5) * (period - ${LIFE.toFixed(1)});
    float on = step(sunHash11(k + 0.5), ${CHANCE.toFixed(2)}) * step(0.0, tl) * step(tl, ${LIFE.toFixed(1)}) * uProm;
    float env = on * smoothstep(0.0, 4.0, tl) * (1.0 - smoothstep(${(LIFE * 0.5).toFixed(1)}, ${LIFE.toFixed(1)}, tl));
    flare = on * exp(-pow((tl - 2.2) / 1.7, 2.0));
    rise = smoothstep(0.0, 9.0, tl);
    seed = k;
    return vec4(sunHash11(k + 1.5) * 6.2831853, 0.08 + 0.08 * sunHash11(k + 2.5), 0.09 + 0.11 * sunHash11(k + 3.5), env);
  }
  float sunWrap(float a) { return mod(a + 3.14159265, 6.2831853) - 3.14159265; }
`;

const BODY_FRAG = `
  uniform float uDetail; uniform float uLift; uniform vec3 uRimCol; uniform float uDim; uniform float uSeed;
  varying vec3 vObj; varying vec3 vNv; varying vec3 vToCam;
  ${SUN_GLSL}
  // x: distance to the nearest cell centre, y: to the second, z: the nearest cell's own brightness
  vec3 sunWorley(vec3 p, float t) {
    vec3 i = floor(p); vec3 f = fract(p);
    float d1 = 9.0; float d2 = 9.0; float id = 0.0;
    for (int z = -1; z <= 1; z++) {
      for (int y = -1; y <= 1; y++) {
        for (int x = -1; x <= 1; x++) {
          vec3 g = vec3(float(x), float(y), float(z));
          vec3 h = sunHash33(i + g);
          vec3 o = 0.5 + 0.36 * sin(t * (0.16 + 0.12 * h.zxy) + 6.2831853 * h); // the cells churn slowly
          vec3 r = g + o - f;
          float d = dot(r, r);
          if (d < d1) { d2 = d1; d1 = d; id = h.x; } else if (d < d2) { d2 = d; }
        }
      }
    }
    return vec3(sqrt(d1), sqrt(d2), id);
  }
  // cream-gold heat ramp, capped (deep amber lanes → gold → cream at the hottest grains)
  vec3 sunRamp(float h) {
    vec3 c0 = vec3(0.14, 0.035, 0.010);
    vec3 c1 = vec3(0.46, 0.15, 0.040);
    vec3 c2 = vec3(0.80, 0.42, 0.13);
    vec3 c3 = vec3(0.96, 0.67, 0.34);
    vec3 c4 = vec3(1.00, 0.84, 0.60);
    vec3 c = mix(c0, c1, smoothstep(0.05, 0.3, h));
    c = mix(c, c2, smoothstep(0.28, 0.52, h));
    c = mix(c, c3, smoothstep(0.5, 0.74, h));
    return mix(c, c4, smoothstep(0.72, 0.98, h));
  }
  void main() {
    vec3 n = normalize(vNv);
    float mu = clamp(dot(n, normalize(vToCam)), 0.0, 1.0);
    vec3 p = normalize(vObj);
    float rot = uT * 0.0035;                                        // a slow turn about its axis
    p.xz = mat2(cos(rot), sin(rot), -sin(rot), cos(rot)) * p.xz;
    vec3 sp = p * 1.0 + vec3(uSeed, uSeed * 0.61, uSeed * 0.37);
    // the flow: a domain warp that drifts, carrying everything below with it
    vec3 q = sp * 1.7 + vec3(0.0, uT * 0.016, uT * 0.022);
    vec3 w = vec3(sunFbm(q, 3.0), sunFbm(q + vec3(5.2, 1.3, 2.8), 3.0), sunFbm(q + vec3(1.7, 9.2, 4.1), 3.0)) - 0.5;
    vec3 pw = sp + w * 0.62;
    // broad regions, brighter and darker (they read at the default size)
    float big = sunFbm(pw * 2.4 + vec3(uT * 0.024, 0.0, -uT * 0.018), 4.0);
    big = smoothstep(0.25, 0.75, big);
    // the flow itself: bright ridged veins of plasma carried by the warp
    float rn = sunFbm(pw * 4.2 + w * 1.4 + vec3(0.0, -uT * 0.032, uT * 0.014), 3.0);
    float vein = pow(1.0 - abs(2.0 * rn - 1.0), 3.0);
    float veinW = 1.0 - smoothstep(0.6, 1.6, length(fwidth(pw * 4.2)));
    // granulation: rounded bright granules, each its own brightness, with soft darker lanes, on a
    // warped grid (faded out where a cell is under ~2 px, so the disc never shimmers)
    vec3 gp = pw * 34.0;
    gp += (vec3(sunNoise(gp * 0.35), sunNoise(gp * 0.35 + 7.1), sunNoise(gp * 0.35 + 3.3)) - 0.5) * 1.1;
    float cellsPerPx = length(fwidth(gp));
    vec3 F = sunWorley(gp, uT);
    float lane = smoothstep(0.0, 0.42, F.y - F.x);
    float gran = lane * (0.5 + 0.5 * F.z) * (0.75 + 0.25 * (1.0 - smoothstep(0.1, 0.9, F.x)));
    float gw = (1.0 - smoothstep(0.3, 0.75, cellsPerPx)) * uDetail;
    gw *= 0.55 + 0.45 * smoothstep(0.04, 0.22, cellsPerPx); // big on screen (a close-up): gentler, so the disc never reads as crackle
    gran = mix(0.5, gran, gw);
    float fine = uDetail > 0.9 ? sunFbm(pw * 34.0 + vec3(0.0, 0.0, uT * 0.06), 2.0) - 0.5 : 0.0;
    float heat = 0.50 + 0.34 * (big - 0.5) + 0.22 * vein * veinW + 0.17 * (gran - 0.5) * (0.35 + 0.65 * big) + 0.05 * fine * gw; // granules show in the bright regions, the darker ones stay smooth
    // limb darkening: the edge cooler and redder
    float ld = 0.30 + 0.70 * pow(mu, 0.6);
    heat *= ld;
    // faculae: the bright network shows near the limb
    heat += 0.16 * smoothstep(0.55, 0.85, big) * smoothstep(0.75, 0.25, mu) * smoothstep(0.0, 0.2, mu);
    // under a prominence: a brighter active region, and the flare at its feet as it erupts
    vec2 vn = n.xy / max(length(n.xy), 1e-4);
    float ang = atan(vn.y, vn.x);
    float limb = smoothstep(0.7, 0.05, mu);
    float fl0; float rs0; float sd0;
    vec4 e0 = sunEvent(${SLOTS[0].period.toFixed(1)}, ${SLOTS[0].key.toFixed(1)}, fl0, rs0, sd0);
    float fl1; float rs1; float sd1;
    vec4 e1 = sunEvent(${SLOTS[1].period.toFixed(1)}, ${SLOTS[1].key.toFixed(1)}, fl1, rs1, sd1);
    float da0 = abs(sunWrap(ang - e0.x)); float da1 = abs(sunWrap(ang - e1.x));
    heat += limb * 0.10 * (e0.w * exp(-pow(da0 / (e0.y * 1.7), 2.0)) + e1.w * exp(-pow(da1 / (e1.y * 1.7), 2.0)));
    float burst = fl0 * exp(-pow((da0 - e0.y) / 0.045, 2.0)) + fl1 * exp(-pow((da1 - e1.y) / 0.045, 2.0));
    heat += limb * 0.32 * burst;
    vec3 col = sunRamp(heat);
    // selection: a small lift of the darker plasma only and a thin rim in the selection (or pick) colour.
    // Lifting the bright regions pushed them over the bloom threshold (0.72, the web) and the star
    // bloomed into a pale glare; below luminance 0.62 nothing crosses it.
    float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col *= 1.0 + 0.16 * uLift * (1.0 - smoothstep(0.42, 0.62, lum));
    col += uRimCol * pow(1.0 - mu, 6.0) * 0.45 * uLift;
    col *= 1.0 - 0.22 * uDim; // a dimmed star stays a star
    gl_FragColor = vec4(col, 1.0);
  }
`;

const LIMB_VERT = `
  uniform float uRadius;
  varying vec2 vP;
  void main() {
    vec4 mv = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    float D = length(mv.xyz);
    // the silhouette's radius on the plane through the centre (larger than the radius up close)
    float rs = uRadius * D / sqrt(max(D * D - uRadius * uRadius, 1e-4));
    mv.xy += position.xy * rs * ${EXTENT.toFixed(1)};
    vP = position.xy * ${EXTENT.toFixed(1)};
    gl_Position = projectionMatrix * mv;
  }
`;

const LIMB_FRAG = `
  uniform float uLift; uniform float uDim;
  varying vec2 vP;
  ${SUN_GLSL}
  // one prominence: a lumpy arch of fuzzy plasma threads from the limb, broken into knots that
  // drain along it, in a soft warm glow
  vec3 prominence(float r, float ang, vec4 e, float flare, float rise, float seed) {
    if (e.w <= 0.001) { return vec3(0.0); }
    float h = r - 1.0;
    float x0 = sunWrap(ang - e.x);
    if (abs(x0) > e.y * 1.8 + 0.12 || h > e.z * 1.5 + 0.08) { return vec3(0.0); }
    float tilt = (sunHash11(seed + 5.5) - 0.5) * 1.1;
    float hp = max(h, 0.0);
    float fuzz = (sunNoise(vec3(x0 * 70.0, hp * 70.0 - uT * 0.5, seed)) - 0.5) * 0.010;
    vec3 acc = vec3(0.0);
    for (int j = 0; j < 4; j++) {
      float fj = float(j);
      float H = e.z * (0.5 + 0.5 * rise) * (1.0 - 0.09 * fj);
      float W = e.y * (0.86 + 0.1 * fj);
      float x = x0 - hp * tilt + 0.012 * (fj - 1.5);
      vec2 u = vec2(x / W, hp / H);
      float q = length(u);
      float s = atan(u.y, u.x);                                   // 0 … π along the arch
      q -= 0.16 * (sunNoise(vec3(s * 1.6, fj * 1.7, seed + 2.0)) - 0.5); // lumpy, never a clean ring
      vec2 g = vec2(x / (W * W), hp / (H * H)) / max(length(u), 1e-4);
      float d = abs(q - 1.0) / max(length(g), 1e-4) + fuzz;
      float knots = sunNoise(vec3(s * 6.0 - uT * 0.3, fj * 3.1, seed));
      float th = 0.006 + 0.006 * knots;
      float core = exp(-pow(d / th, 2.0)) * smoothstep(0.25, 0.7, knots);
      float glow = exp(-pow(d / (th * 4.0), 2.0)) * 0.22;
      acc += mix(vec3(1.0, 0.40, 0.14), vec3(1.0, 0.70, 0.40), core) * (core + glow) * (1.0 - 0.18 * fj);
    }
    float feet = exp(-(pow(abs(x0 - hp * tilt) - e.y, 2.0) + h * h) / 0.0012);
    acc += vec3(1.0, 0.80, 0.52) * feet * flare;
    return acc * e.w * smoothstep(-0.01, 0.012, h) * 0.42;
  }
  void main() {
    float r = length(vP);
    if (r < 0.985) { discard; }
    float h = r - 1.0;
    float ang = atan(vP.y, vP.x);
    // the corona: modest and warm, a few slow soft streamers
    float streak = sunNoise(vec3(cos(ang) * 2.2, sin(ang) * 2.2, uT * 0.03)) * 0.7 + 0.3 * sunNoise(vec3(cos(ang) * 6.0, sin(ang) * 6.0, 3.0 + uT * 0.01));
    float corona = exp(-h * mix(3.2, 1.9, streak)) * (1.0 - smoothstep(0.7, 1.2, h)) * (0.55 + 0.6 * streak) * 0.42;
    vec3 col = mix(vec3(1.0, 0.62, 0.3), vec3(1.0, 0.86, 0.62), exp(-h * 3.0)) * 0.8 * corona * corona;
    // the chromosphere: a thin warm rim, slightly ragged
    float chrom = exp(-max(h, 0.0) / 0.016) * (0.75 + 0.5 * sunNoise(vec3(ang * 22.0, uT * 0.15, 1.0)));
    col += vec3(1.0, 0.46, 0.17) * chrom * 0.16;
    float fl; float rs; float sd;
    vec4 e = sunEvent(${SLOTS[0].period.toFixed(1)}, ${SLOTS[0].key.toFixed(1)}, fl, rs, sd);
    col += prominence(r, ang, e, fl, rs, sd);
    e = sunEvent(${SLOTS[1].period.toFixed(1)}, ${SLOTS[1].key.toFixed(1)}, fl, rs, sd);
    col += prominence(r, ang, e, fl, rs, sd);
    col *= (1.0 - 0.8 * uDim) * (1.0 + 0.12 * uLift);
    gl_FragColor = vec4(col, 1.0);
  }
`;

const live = new Set();

/* The star: the same interface as a planet (object, body, radius, setRadius, setColor, setRim,
   setEmphasis, setDim, dispose). Its colours are the sun's own: setColor and setRim keep them. */
export function createSun(stage, { radius = 1, seed = 0, glow = null, amber = "#e0a73a" } = {}) {
  const group = new THREE.Group();
  const clock = { value: 0 };
  const prom = { value: 1 };
  const amberColor = new THREE.Color(amber);
  const uniforms = {
    uT: clock, uProm: prom,
    uDetail: { value: 1 },
    uLift: { value: 0 },
    uRimCol: { value: amberColor.clone() },
    uDim: { value: 0 },
    uSeed: { value: seed },
    uRadius: { value: radius },
  };
  const body = new THREE.Mesh(SPHERE, new THREE.ShaderMaterial({
    uniforms,
    vertexShader: `
      varying vec3 vObj; varying vec3 vNv; varying vec3 vToCam;
      void main() {
        vObj = position;
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vNv = normalize(normalMatrix * normal);
        vToCam = normalize(-mv.xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: BODY_FRAG,
  }));
  group.add(body);
  const limb = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({
    uniforms, vertexShader: LIMB_VERT, fragmentShader: LIMB_FRAG,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  limb.frustumCulled = false;
  group.add(limb);
  const halo = glow ? new THREE.Sprite(new THREE.SpriteMaterial({
    map: glow, color: new THREE.Color(1.0, 0.86, 0.66),
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.06,
  })) : null;
  if (halo) { group.add(halo); }

  let rate = 1;
  const offQ = stage.onQuality((q) => {
    rate = q.name === "high" ? 1 : q.name === "medium" ? 0.6 : 0;
    uniforms.uDetail.value = q.name === "high" ? 1 : q.name === "medium" ? 0.7 : 0.45;
    prom.value = q.name === "low" ? 0 : 1;
  });
  const offF = stage.onFrame((dt) => { if (!stage.reducedMotion) { clock.value += dt * rate; } });

  let r = radius;
  function apply() {
    body.scale.setScalar(r);
    uniforms.uRadius.value = r;
    if (halo) { halo.scale.setScalar(r * 3.2); }
  }
  apply();
  const sun = {
    object: group,
    body,
    clock,
    get radius() { return r; },
    setRadius(value) { r = value; apply(); },
    setColor() {},
    setRim() {},
    // selection or a pick: a small capped lift and a thin rim in its colour, never a glare
    setEmphasis(value, color = null) {
      uniforms.uLift.value = Math.min(1, Math.max(0, value));
      if (color && color.isColor) { uniforms.uRimCol.value.copy(color); } else if (color) { uniforms.uRimCol.value.set(color); } else { uniforms.uRimCol.value.copy(amberColor); }
    },
    setDim(value) {
      uniforms.uDim.value = value;
      if (halo) { halo.material.opacity = 0.06 * (1 - 0.8 * value); }
    },
    dispose() {
      offQ(); offF(); live.delete(sun);
      body.material.dispose(); limb.material.dispose(); if (halo) { halo.material.dispose(); }
    },
  };
  live.add(sun);
  return sun;
}

/* #debug=1 only: the sun clock for screenshots and the sun clip. */
export function exposeSunDebug() {
  window.__qmu_sun = {
    at(t) { live.forEach((s) => { s.clock.value = t; }); return t; },
    get t() { let v = 0; live.forEach((s) => { v = s.clock.value; }); return v; },
    events: (t) => eventsAt(t),
    // the first sun time in [t0, t1] where a prominence's envelope reaches minEnv
    find(t0 = 0, t1 = 600, minEnv = 0.95) {
      for (let t = t0; t <= t1; t += 0.25) {
        if (eventsAt(t).some((e) => e.env >= minEnv)) { return t; }
      }
      return null;
    },
  };
}
