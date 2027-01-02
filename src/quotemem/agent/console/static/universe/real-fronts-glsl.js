/* Shaders, low-frequency weathering atlas, and procedural grain for roadside building fronts. */
import * as THREE from "./three.js";

export const PART = Object.freeze({
  PLASTER: 0,
  STONE: 1,
  MASONRY: 2,
  WINDOW: 3,
  ARCH: 4,
  SHUTTER: 5,
  IRON: 6,
  AWNING: 7,
});

export function packRgb15(r, g, b) {
  const ri = Math.max(0, Math.min(31, Math.round(r * 31)));
  const gi = Math.max(0, Math.min(31, Math.round(g * 31)));
  const bi = Math.max(0, Math.min(31, Math.round(b * 31)));
  return ri * 1024 + gi * 32 + bi;
}

const B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const B64_LUT = new Int16Array(128).fill(-1);
for (let i = 0; i < B64_CHARS.length; i++) {
  B64_LUT[B64_CHARS.charCodeAt(i)] = i;
}

function decodeBase64Bytes(str) {
  if (!str || typeof str !== "string") { return new Uint8Array(0); }
  const n = str.length;
  const out = new Uint8Array(Math.floor((n * 3) / 4));
  let p = 0, acc = 0, bits = 0;
  for (let i = 0; i < n; i++) {
    const c = str.charCodeAt(i);
    if (c === 61) { break; }
    const v = c < 128 ? B64_LUT[c] : -1;
    if (v < 0) { continue; }
    acc = (acc << 6) | v;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      out[p++] = (acc >> bits) & 255;
    }
  }
  return p === out.length ? out : out.subarray(0, p);
}

export function frontWeatherTexture(weatherB64) {
  const size = 128;
  const out = new Uint8Array(size * size * 4);
  for (let i = 0; i < out.length; i += 4) {
    out[i] = 150;
    out[i + 1] = 150;
    out[i + 2] = 150;
    out[i + 3] = 255;
  }
  const raw = decodeBase64Bytes(weatherB64);
  const count = Math.min(1024, Math.floor(raw.length / 64));
  for (let fi = 0; fi < count; fi++) {
    const bx = (fi & 31) * 4;
    const by = (fi >> 5) * 4;
    let src = fi * 64;
    for (let yb = 0; yb < 4; yb++) {
      for (let ub = 0; ub < 4; ub++) {
        const dst = ((by + yb) * size + (bx + ub)) * 4;
        out[dst] = raw[src];
        out[dst + 1] = raw[src + 1];
        out[dst + 2] = raw[src + 2];
        out[dst + 3] = raw[src + 3];
        src += 4;
      }
    }
  }
  const tex = new THREE.DataTexture(out, size, size, THREE.RGBAFormat);
  tex.wrapS = tex.wrapT = THREE.ClampToEdgeWrapping;
  tex.generateMipmaps = false;
  tex.minFilter = THREE.LinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.colorSpace = THREE.NoColorSpace;
  tex.needsUpdate = true;
  return tex;
}

let sharedGrain = null;
export function frontGrainTexture(size = 256) {
  if (sharedGrain) { return sharedGrain; }
  const lattice = (n, seed) => {
    const a = new Float32Array(n * n);
    let s = seed >>> 0;
    for (let i = 0; i < a.length; i++) {
      s = (Math.imul(s ^ (s >>> 15), 2246822519) + 0x9e3779b9) >>> 0;
      a[i] = s / 4294967296;
    }
    return a;
  };
  const octaves = [[8, 0.5], [21, 0.34], [64, 0.22], [128, 0.14]].map(([n, w], i) => ({
    n, w, a: lattice(n, 977 + i * 131),
  }));
  const h = new Float32Array(size * size);
  const soft = (t) => t * t * (3 - 2 * t);
  for (const { n, w, a } of octaves) {
    for (let y = 0; y < size; y++) {
      const fy = (y / size) * n, y0 = Math.floor(fy), ty = soft(fy - y0);
      const r0 = (y0 % n) * n, r1 = ((y0 + 1) % n) * n;
      for (let x = 0; x < size; x++) {
        const fx = (x / size) * n, x0 = Math.floor(fx), tx = soft(fx - x0);
        const c0 = x0 % n, c1 = (x0 + 1) % n;
        h[y * size + x] += w * (
          (a[r0 + c0] * (1 - tx) + a[r0 + c1] * tx) * (1 - ty) +
          (a[r1 + c0] * (1 - tx) + a[r1 + c1] * tx) * ty
        );
      }
    }
  }
  const out = new Uint8Array(size * size * 4);
  const at = (x, y) => h[((y + size) % size) * size + ((x + size) % size)];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4;
      const b = (v) => Math.max(0, Math.min(255, Math.round(127.5 + v * 127.5)));
      out[i] = b((at(x + 1, y) - at(x - 1, y)) * 4);
      out[i + 1] = b((at(x, y + 1) - at(x, y - 1)) * 4);
      out[i + 2] = b((at(x, y) / 1.2 - 0.5) * 2.4);
      out[i + 3] = 255;
    }
  }
  const tex = new THREE.DataTexture(out, size, size, THREE.RGBAFormat);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.generateMipmaps = true;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  sharedGrain = tex;
  return tex;
}

export const FRONT_VERT_PARS = `
attribute vec2 aFrontUv;
attribute vec4 aFrontPart;
attribute vec4 aFrontStyle;
attribute vec4 aFrontHouse;
attribute vec2 aFrontRelief;
uniform mat4 uQmFrame;
uniform vec2 uFrontFade;
varying vec2 vFrontUv;
varying vec4 vFrontPart;
varying vec4 vFrontStyle;
varying vec4 vFrontHouse;
varying vec3 vFrontTan;
varying vec3 vFrontP;
varying vec3 vFrontN;
varying float vFrontSink;
`;

export const FRONT_VERT_BEGIN = `
  vec3 qmEyeVf = (uQmFrame * vec4(cameraPosition, 1.0)).xyz;
  vec3 qmBasePf = (uQmFrame * modelMatrix * vec4(transformed - vec3(aFrontRelief.x, 0.0, aFrontRelief.y), 1.0)).xyz;
  float qmSinkK = smoothstep(uFrontFade.x - 2.0, uFrontFade.y - 1.0, length(qmBasePf - qmEyeVf));
  transformed.xz -= aFrontRelief * (0.88 * qmSinkK);
  vFrontSink = qmSinkK;
`;

export const FRONT_VERT_MAIN = `
  vFrontUv = aFrontUv;
  vFrontPart = aFrontPart;
  vFrontStyle = aFrontStyle;
  vFrontHouse = aFrontHouse;
  vec3 qmTanL = vec3(cos(aFrontHouse.x), 0.0, sin(aFrontHouse.x));
  vFrontP = (uQmFrame * modelMatrix * vec4(transformed, 1.0)).xyz;
  vFrontTan = normalize((uQmFrame * modelMatrix * vec4(qmTanL, 0.0)).xyz + vec3(1e-6, 0.0, 0.0));
  vFrontN = normalize((uQmFrame * vec4(inverseTransformDirection(normalize(normalMatrix * normal), viewMatrix), 0.0)).xyz);
`;

export const FRONT_FRAG_PARS = `
uniform mat4 uQmFrame;
uniform sampler2D uFrontGrain;
uniform sampler2D uFrontWeather;
uniform vec2 uFrontFade;
uniform vec3 uQmSunF;
uniform float uQmLamp;
varying vec2 vFrontUv;
varying vec4 vFrontPart;
varying vec4 vFrontStyle;
varying vec4 vFrontHouse;
varying vec3 vFrontTan;
varying vec3 vFrontP;
varying vec3 vFrontN;
varying float vFrontSink;

float qmFrRough = 0.88, qmFrGlass = 0.0, qmFrSunMask = 1.0, qmFrAo = 1.0, qmFrUseCustomN = 0.0, qmFrDistFade = 0.0;
vec3 qmFrPackN = vec3(0.0, 1.0, 0.0);
vec2 qmFrBump = vec2(0.0);
vec3 qmFrEmit = vec3(0.0);

float qmFrLine(float d, float w, float f) {
  return max(0.0, min(d + f * 0.5, w * 0.5) - max(d - f * 0.5, -w * 0.5)) / max(f, 1e-5);
}
float qmFrRow(float x, float p, float w, float f) {
  float d = (fract(x / p + 0.5) - 0.5) * p;
  return mix(min(qmFrLine(d, w, f), 1.0), w / p, smoothstep(0.45 * p, 1.1 * p, f));
}
float qmFrHash(float n) { return fract(sin(n * 78.233 + 1.7) * 43758.5453); }
float qmFrHash2(vec2 p) {
  p = fract(p * vec2(0.1031, 0.1030));
  p += dot(p, p.yx + 33.33);
  return fract((p.x + p.y) * p.x);
}
vec3 qmFrUnpack(float c) {
  float v = floor(c + 0.5);
  vec3 s = vec3(floor(v / 1024.0), mod(floor(v / 32.0), 32.0), mod(v, 32.0)) / 31.0;
  return pow(s, vec3(2.2));
}
vec3 qmFrToView(vec3 d) {
  return normalize((viewMatrix * vec4(d * mat3(uQmFrame), 0.0)).xyz);
}

vec3 qmFrRoom(vec2 at, vec3 d, float w, float h, float seed, float shop, float f, out vec3 litCol) {
  float deep = shop > 0.5 ? (2.8 + 2.2 * qmFrHash(seed * 3.3)) : (3.0 + 2.0 * qmFrHash(seed * 5.7));
  float back = d.z > 1e-3 ? deep / d.z : 1e3;
  float sidePad = shop > 0.5 ? 0.55 : 0.9;
  float side = abs(d.x) > 1e-3 ? ((d.x > 0.0 ? w + sidePad : -sidePad) - at.x) / d.x : 1e3;
  float topPad = shop > 0.5 ? 0.30 : 0.55, botPad = shop > 0.5 ? 0.0 : -0.75;
  float level = abs(d.y) > 1e-3 ? ((d.y > 0.0 ? h + topPad : botPad) - at.y) / d.y : 1e3;
  float t = min(back, min(side, level));
  vec3 q = vec3(at, 0.0) + d * t;
  float ff = f * (1.0 + t * 0.4);

  vec3 warmWall = mix(
    vec3(0.62, 0.55, 0.45),
    mix(vec3(0.42, 0.47, 0.44), vec3(0.58, 0.43, 0.35), qmFrHash(seed * 9.1)),
    qmFrHash(seed * 6.7) * 0.75
  );
  vec3 c = warmWall;
  if (level <= min(back, side)) {
    c = d.y > 0.0 ? vec3(0.82, 0.79, 0.73) : vec3(0.25, 0.18, 0.12);
  } else if (shop > 0.5) {
    float u = back <= side ? q.x : q.z;
    float row = floor(q.y / 0.46);
    float n = floor(u / 0.24 + row * 0.37);
    float g = qmFrHash(n * 0.173 + row * 0.711 + floor(seed * 64.0 + 0.5) * 0.137);
    float goods = step(0.32, g) * step(fract(q.y / 0.46), 0.38 + 0.45 * fract(g * 7.0)) * step(q.y, 2.2);
    vec3 gc = mix(vec3(0.68, 0.62, 0.52), 0.5 + 0.5 * cos(6.2831 * (fract(g * 13.0) + vec3(0.0, 0.33, 0.67))), 0.18)
      * (0.35 + 0.75 * fract(g * 29.0));
    float fine = 1.0 - smoothstep(0.05, 0.20, ff);
    c = mix(c, warmWall * 0.72, 0.45 * (1.0 - fine) * step(q.y, 2.2));
    c = mix(c, gc, goods * 0.85 * fine);
    c *= 1.0 - 0.55 * qmFrLine(mod(q.y, 0.46) - 0.44, 0.038, ff) * step(q.y, 2.25);
  } else if (back <= side) {
    float doorX = (qmFrHash(seed * 11.3) - 0.5) * (w + 0.6);
    if (abs(q.x - w * 0.5 - doorX) < 0.38 && q.y < 1.35) { c = vec3(0.11, 0.09, 0.075); }
    else if (abs(q.x - w * 0.5 + doorX * 0.6) < 0.28 && abs(q.y - 0.95) < 0.22) { c = vec3(0.32, 0.27, 0.21); }
  } else {
    c *= 0.88;
  }
  litCol = c * (0.36 + 0.64 * exp(-0.24 * t));
  return litCol * (shop > 0.5 ? 0.34 : 0.10);
}

float qmFrArchDist(vec2 p, float w, float h, float archH) {
  float dSide = min(p.x, w - p.x), dBot = p.y;
  if (archH <= 0.005 || p.y <= h - archH) {
    return min(min(dSide, dBot), h - p.y);
  }
  vec2 rad = vec2(max(w * 0.5, 1e-4), max(archH, 1e-4));
  vec2 e = vec2(p.x - w * 0.5, p.y - (h - archH)) / rad;
  return min(dBot, (1.0 - length(e)) / max(length(e / rad), 1e-4));
}
`;

export const FRONT_FRAG_COLOR = `
{
  int part = int(floor(vFrontPart.x + 0.5));
  float pw = vFrontPart.y, ph = vFrontPart.z;
  qmFrAo = clamp(vFrontPart.w, 0.0, 1.0);
  float seed = floor(vFrontStyle.x * 1024.0 + 0.5) / 1024.0;
  float sub = floor(vFrontStyle.y * 8.0 + 0.5);
  float revDepth = vFrontStyle.z;
  vec3 secCol = qmFrUnpack(vFrontStyle.w);

  float qmFi = floor(vFrontHouse.y + 0.5);
  vec2 qmWb = vec2(mod(qmFi, 32.0), floor(qmFi / 32.0));
  vec2 qmWuv = (qmWb * 4.0 + 0.5 + clamp(vFrontHouse.zw, 0.0, 1.0) * 3.0) / 128.0;
  vec4 qmWeather = texture2D(uFrontWeather, qmWuv);
  vec3 qmWMult = qmWeather.rgb * 1.70;
  float qmPackAo = qmWeather.a;

  vec3 nf = normalize(vFrontN), tf = normalize(vFrontTan);
  qmFrPackN = nf;
  qmFrRough = 0.88; qmFrGlass = 0.0; qmFrSunMask = 1.0; qmFrUseCustomN = 0.0;
  qmFrBump = vec2(0.0); qmFrEmit = vec3(0.0);

  vec2 qmQ = abs(nf.y) < 0.75 ? vFrontUv : vFrontP.xz;
  float fpx = max(fwidth(qmQ.x), fwidth(qmQ.y));
  float qmNear = (1.0 - smoothstep(0.007, 0.036, fpx)) * (1.0 - qmFrDistFade);
  vec4 g1 = texture2D(uFrontGrain, qmQ / 1.33) - 0.5;
  vec4 g2 = texture2D(uFrontGrain, qmQ / 0.37 + 0.31) - 0.5;
  vec4 gMacro = texture2D(uFrontGrain, qmQ / 6.7 + seed) - 0.5;

  if (part == 0) {
    diffuseColor.rgb *= qmWMult * (1.0 + gMacro.b * 0.06 * (1.0 - qmFrDistFade) + qmNear * (g1.b * 0.14 + g2.b * 0.11));
    qmFrAo *= qmPackAo;
    qmFrBump = (g1.rg * 0.5 + g2.rg * 0.85) * 0.16 * qmNear;
    qmFrRough = clamp(0.89 + qmNear * g1.b * 0.08, 0.2, 1.0);
    if (sub > 0.5) {
      float fy = max(fwidth(vFrontUv.y), 1e-4);
      float cy = (fract(vFrontUv.y / 0.36) - 0.5) * 0.36;
      float groove = qmFrLine(cy, 0.026, fy) * (1.0 - smoothstep(0.06, 0.18, fy)) * (1.0 - qmFrDistFade);
      diffuseColor.rgb *= 1.0 - 0.22 * groove;
      qmFrBump.y += (cy > 0.0 ? -1.0 : 1.0) * groove * 0.20;
    }
  } else if (part == 1) {
    float fx = max(fwidth(vFrontUv.x), 1e-4), fy = max(fwidth(vFrontUv.y), 1e-4);
    float row = floor(vFrontUv.y / 0.42), bx = vFrontUv.x + mod(row, 2.0) * 0.48, joint = 0.0;
    if (abs(nf.y) < 0.75 && ph > 0.35) {
      joint = max(qmFrRow(vFrontUv.y, 0.42, 0.010, fy), qmFrRow(bx, 0.96, 0.010, fx)) * (1.0 - qmFrDistFade);
      float bid = qmFrHash2(vec2(floor(bx / 0.96), row + seed * 19.0)) - 0.5;
      diffuseColor.rgb *= 1.0 + bid * 0.05 * (1.0 - smoothstep(0.08, 0.25, max(fx, fy)));
    }
    diffuseColor.rgb *= mix(vec3(1.0), qmWMult, 0.45) * (1.0 - 0.20 * joint) * (1.0 + qmNear * (g1.b * 0.10 + g2.b * 0.10));
    qmFrAo *= mix(1.0, qmPackAo, 0.85);
    qmFrBump = (g1.rg * 0.35 + g2.rg * 0.75) * 0.14 * qmNear;
    qmFrRough = 0.82;
  } else if (part == 2) {
    float fx = max(fwidth(vFrontUv.x), 1e-4), fy = max(fwidth(vFrontUv.y), 1e-4);
    float ch = 0.27, row = floor(vFrontUv.y / ch), fyIn = fract(vFrontUv.y / ch);
    float bw = 0.48 + 0.24 * qmFrHash(row * 3.7 + seed * 11.0);
    float bx = vFrontUv.x + qmFrHash(row * 7.3 + 1.1) * bw;
    float col = floor(bx / bw), fxIn = fract(bx / bw);
    float id = qmFrHash2(vec2(col, row + floor(seed * 64.0)));
    float warm = qmFrHash2(vec2(col + 17.0, row + 5.0));
    float mortar = max(qmFrLine((fyIn - 0.5) * ch, 0.020, fy), qmFrLine((fxIn - 0.5) * bw, 0.020, fx))
      * (1.0 - smoothstep(0.06, 0.20, max(fx, fy)));
    vec3 stoneC = diffuseColor.rgb * (0.90 + 0.22 * id) * vec3(1.0 + 0.05 * (warm - 0.5), 1.0, 1.0 - 0.05 * (warm - 0.5));
    diffuseColor.rgb = mix(stoneC, diffuseColor.rgb * 0.74, clamp(mortar, 0.0, 1.0)) * qmWMult;
    diffuseColor.rgb *= 1.0 + qmNear * (g1.b * 0.18 + g2.b * 0.15);
    qmFrAo *= qmPackAo;
    qmFrBump = (g1.rg * 0.6 + g2.rg) * 0.24 * qmNear;
    qmFrRough = 0.88;
  } else if (part == 5) {
    float x = vFrontUv.x, y = vFrontUv.y;
    float fx = max(fwidth(x), 1e-4), fy = max(fwidth(y), 1e-4);
    float border = max(
      max(qmFrLine(x - 0.035, 0.07, fx), qmFrLine(pw - 0.035 - x, 0.07, fx)),
      max(qmFrLine(y - 0.045, 0.09, fy), qmFrLine(ph - 0.045 - y, 0.09, fy))
    );
    border = max(border, qmFrLine(y - ph * 0.48, 0.055, fy));
    float slatF = fract(y / 0.046), fine = (1.0 - smoothstep(0.015, 0.045, fy)) * (1.0 - qmFrDistFade);
    float strap = (qmFrLine(y - 0.16, 0.026, fy) + qmFrLine(y - (ph - 0.16), 0.026, fy)) * step(x, pw * 0.45);
    vec3 wood = diffuseColor.rgb * mix(mix(0.84, 0.62 + 0.44 * slatF, fine), 1.02, clamp(border, 0.0, 1.0));
    diffuseColor.rgb = mix(wood, vec3(0.04, 0.042, 0.045), clamp(strap, 0.0, 1.0) * fine) * mix(vec3(1.0), qmWMult, 0.35);
    qmFrAo *= mix(1.0, qmPackAo, 0.85);
    qmFrBump.y = (slatF - 0.5) * 0.28 * fine * (1.0 - clamp(border, 0.0, 1.0));
    qmFrRough = 0.58;
  } else if (part == 6) {
    float x = vFrontUv.x, y = vFrontUv.y;
    float fx = max(fwidth(x), 1e-4), fy = max(fwidth(y), 1e-4), fr = max(fx, fy);
    float inBand = step(0.055, y) * step(y, ph - 0.055);
    float frameRail = qmFrLine(y - (ph - 0.028), 0.046, fy) + qmFrLine(y - 0.055, 0.026, fy)
      + qmFrLine(x - 0.014, 0.028, fx) + qmFrLine(pw - 0.014 - x, 0.028, fx);
    float p = sub < 2.0 ? 0.115 : 0.132;
    float c = frameRail + qmFrRow(x, p, 0.017, fx) * inBand;
    if (sub < 1.0) {
      c += qmFrLine(y - (ph - 0.19), 0.016, fy);
      vec2 q = vec2((fract(x / p) - 0.5) * p, y - (ph - 0.11));
      c += mix(qmFrLine(length(q) - 0.046, 0.013, fr), 0.26, smoothstep(0.035, 0.10, fr))
        * step(ph - 0.19, y) * step(y, ph - 0.04);
    } else if (sub < 2.0) {
      vec2 q = vec2((fract(x / 0.46) - 0.5) * 0.46, y - ph * 0.5);
      float motif = qmFrLine(length(q) - 0.16, 0.016, fr) + qmFrLine(abs(q.x) + abs(q.y) - 0.11, 0.014, fr);
      c += mix(motif, 0.16, smoothstep(0.04, 0.16, fr)) * inBand;
    } else {
      c += qmFrLine(y - ph * 0.52, 0.020, fy) + qmFrLine(y - (ph - 0.15), 0.016, fy);
    }
    float toneFade = max(smoothstep(9.0, 18.0, qmCamDist), smoothstep(0.025, 0.075, fr));
    float barTone = mix(0.28, 0.68, clamp(frameRail, 0.0, 1.0));
    float cov = mix(clamp(c, 0.0, 1.0), barTone, toneFade);
    diffuseColor.a *= cov;
    if (diffuseColor.a < 0.012) { discard; }
    diffuseColor.rgb = vec3(0.028, 0.030, 0.033);
    qmFrRough = 0.46; qmFrAo = mix(1.0, qmPackAo, 0.85) * 0.95;
  } else if (part == 7) {
    if (sub > 0.5) {
      diffuseColor.rgb = mix(diffuseColor.rgb, secCol, qmFrRow(vFrontUv.x, 0.28, 0.14, max(fwidth(vFrontUv.x), 1e-4)));
    }
    diffuseColor.rgb *= 1.0 + qmNear * g2.b * 0.09;
    qmFrAo *= mix(1.0, qmPackAo, 0.75);
    qmFrRough = 0.92;
  } else if (part == 3 || part == 4) {
    qmFrAo *= mix(1.0, qmPackAo, 0.88);
    float x = vFrontUv.x, y = vFrontUv.y;
    float fx = max(fwidth(x), 1e-4), fy = max(fwidth(y), 1e-4), fr = max(fx, fy);
    float archH = part == 4 ? min(ph * 0.46, pw * (sub > 2.5 ? 0.62 : 0.40)) : 0.0;
    float dOut = qmFrArchDist(vec2(x, y), pw, ph, archH);

    if (dOut < 0.0) {
      float ringW = abs(x - pw * 0.5) < 0.16 && y > ph - 0.05 ? 0.22 : 0.19;
      if (-dOut > ringW) { discard; }
      float joints = 0.0;
      if (y > ph - archH) {
        vec2 dv = vec2(x - pw * 0.5, (y - (ph - archH)) * (pw * 0.5 / max(archH, 0.1)));
        float ang = atan(dv.y, dv.x);
        joints = qmFrRow(ang, 0.26, 0.015, max(fwidth(ang), 1e-4));
      } else {
        joints = qmFrRow(y, 0.42, 0.012, fy);
      }
      float edgeShade = 1.0 - 0.14 * smoothstep(ringW - 0.03, ringW, -dOut) - 0.10 * smoothstep(0.025, 0.0, -dOut);
      diffuseColor.rgb *= mix(vec3(1.0), qmWMult, 0.45) * edgeShade * (1.0 - 0.20 * joints) * (1.0 + qmNear * (g1.b * 0.12 + g2.b * 0.10));
      qmFrBump.y += (smoothstep(ringW - 0.03, ringW, -dOut) - smoothstep(0.025, 0.0, -dOut)) * 0.18 * qmNear;
      qmFrRough = 0.82;
    } else {
      vec3 eyeF = (uQmFrame * vec4(cameraPosition, 1.0)).xyz;
      vec3 V = normalize(vFrontP - eyeF);
      float eu = dot(V, tf), ev = V.y, ez = max(-dot(V, nf), 0.04);
      float rd = max(revDepth * (1.0 - 0.88 * vFrontSink), 0.016);
      vec2 gPt = vec2(x + (eu / ez) * rd, y + (ev / ez) * rd);
      float gIn = qmFrArchDist(gPt, pw, ph, archH);
      float su = dot(uQmSunF, tf), sv = uQmSunF.y, sn = dot(uQmSunF, nf);

      if (gIn < 0.0) {
        float tLo = 0.0, tHi = rd;
        for (int k = 0; k < 5; k++) {
          float tm = 0.5 * (tLo + tHi);
          if (qmFrArchDist(vec2(x + (eu / ez) * tm, y + (ev / ez) * tm), pw, ph, archH) > 0.0) { tLo = tm; }
          else { tHi = tm; }
        }
        float dh = 0.5 * (tLo + tHi);
        vec2 hPt = vec2(x + (eu / ez) * dh, y + (ev / ez) * dh);
        float dL = hPt.x, dR = pw - hPt.x, dB = hPt.y;
        vec3 revN = (dB < min(dL, dR) && dB < 0.04 && ev < 0.0) ? vec3(0.0, 1.0, 0.0)
          : (hPt.y > ph - archH - 0.04 && ev > abs(eu) * 0.65) ? vec3(0.0, -1.0, 0.0)
          : (eu > 0.0 ? -tf : tf);
        qmFrPackN = revN; qmFrUseCustomN = 1.0 - vFrontSink;
        qmFrAo *= mix(0.92, 0.54, dh / max(rd, 1e-3));
        qmFrSunMask = sn > 0.02 ? smoothstep(-0.015, 0.015, qmFrArchDist(hPt + vec2(su, sv) * (dh / sn), pw, ph, archH)) : 0.0;
        diffuseColor.rgb *= mix(vec3(1.0), qmWMult, 0.45) * (0.94 + qmNear * g2.b * 0.12);
        qmFrRough = 0.84;
      } else {
        float soft = 0.014 + 0.008 * (rd / max(sn, 0.02));
        qmFrSunMask = sn > 0.02 ? smoothstep(-soft, soft, qmFrArchDist(gPt + vec2(su, sv) * (rd / sn), pw, ph, archH)) : 0.0;
        qmFrAo *= mix(0.48, 0.96, smoothstep(0.0, 0.65, gIn)) * mix(0.58, 1.0, smoothstep(0.0, 0.75, ph - gPt.y));

        if (part == 4 && abs(sub - 2.0) < 0.5) {
          float fanY = ph - max(archH + 0.06, 0.52);
          if (gPt.y > fanY && ph > 2.25) {
            float bar = qmFrLine(gPt.y - (fanY + 0.03), 0.06, fy)
              + qmFrLine(gPt.x - pw * 0.5, 0.035, fx) + qmFrLine(gIn - 0.03, 0.06, fr);
            vec2 fc = gPt - vec2(pw * 0.5, fanY);
            float fang = atan(fc.y, fc.x);
            bar = clamp(bar + qmFrRow(fang, 0.52, 0.028, max(fwidth(fang), 1e-4)) * step(0.14, length(fc)), 0.0, 1.0);
            float hallOn = step(0.45, qmFrHash(seed * 29.1)) * uQmLamp;
            diffuseColor.rgb = mix(vec3(0.03, 0.032, 0.035), secCol * 0.45, bar);
            qmFrGlass = (1.0 - bar) * (1.0 - 0.6 * qmFrDistFade);
            qmFrRough = mix(0.55, 0.07, qmFrGlass);
            qmFrEmit = vec3(1.0, 0.68, 0.36) * 0.42 * hallOn * qmFrGlass;
          } else {
            float pxIn = abs(gPt.x - pw * 0.5) / max(pw * 0.5, 0.2);
            float pyIn = gPt.y / max(min(fanY, ph), 0.5);
            float inX = smoothstep(0.16, 0.21, pxIn) * (1.0 - smoothstep(0.79, 0.84, pxIn));
            float inY1 = smoothstep(0.09, 0.13, pyIn) * (1.0 - smoothstep(0.42, 0.46, pyIn));
            float inY2 = smoothstep(0.54, 0.58, pyIn) * (1.0 - smoothstep(0.88, 0.92, pyIn));
            float panel = inX * max(inY1, inY2);
            float moulding = abs(panel - 0.5) < 0.38 ? 1.0 : 0.0;
            vec3 woodC = secCol * (0.86 + 0.16 * panel - 0.22 * moulding * (1.0 - smoothstep(0.03, 0.10, fr)));
            woodC = mix(woodC, secCol * 1.08, clamp(qmFrLine(gPt.x - pw * 0.5, 0.055, fx), 0.0, 1.0));
            woodC *= 1.0 - 0.45 * clamp(qmFrLine(gPt.x - pw * 0.5, 0.022, fx), 0.0, 1.0);
            diffuseColor.rgb = woodC * (1.0 + qmNear * g2.b * 0.10);
            qmFrBump = vec2(dFdx(panel), dFdy(panel)) * 1.5 * (1.0 - qmFrDistFade);
            qmFrRough = 0.56;
          }
        } else if (part == 4 && sub > 2.5) {
          float tracery = qmFrLine(gIn - 0.035, 0.07, fr) + qmFrLine(gPt.x - pw * 0.5, 0.055, fx);
          if (pw > 1.35) {
            tracery += qmFrLine(gPt.x - pw * 0.25, 0.036, fx) + qmFrLine(gPt.x - pw * 0.75, 0.036, fx);
          }
          float lead = 0.5 * (qmFrRow(gPt.x + gPt.y * 0.7, 0.16, 0.010, fr) + qmFrRow(gPt.x - gPt.y * 0.7, 0.16, 0.010, fr));
          tracery = clamp(tracery, 0.0, 1.0);
          vec3 stain = mix(vec3(0.055, 0.068, 0.088), vec3(0.09, 0.075, 0.055), qmFrHash(floor(gPt.y / 0.32) + seed * 13.0));
          diffuseColor.rgb = mix(stain * (1.0 - 0.45 * clamp(lead, 0.0, 1.0)), diffuseColor.rgb * 0.85, tracery);
          qmFrGlass = (1.0 - tracery) * 0.65 * (1.0 - 0.6 * qmFrDistFade);
          qmFrRough = mix(0.75, 0.10, qmFrGlass);
          qmFrEmit = vec3(1.0, 0.64, 0.28) * 0.32 * uQmLamp * (1.0 - tracery);
        } else {
          float isShop = part == 4 ? 1.0 : 0.0;
          if (isShop < 0.5 && sub >= 4.0 && qmFrHash(seed * 37.7) < 0.10) {
            float slatF = fract(gPt.y / 0.046), fine = (1.0 - smoothstep(0.015, 0.045, fy)) * (1.0 - qmFrDistFade);
            diffuseColor.rgb = secCol * mix(0.84, 0.62 + 0.42 * slatF, fine) * (1.0 - 0.35 * clamp(qmFrLine(gPt.x - pw * 0.5, 0.022, fx), 0.0, 1.0));
            qmFrRough = 0.60;
          } else {
            float f = qmFrLine(gIn - 0.028, 0.06, fr) + qmFrLine(gPt.y - 0.045, 0.09, fy);
            float leaves = isShop > 0.5 ? max(1.0, floor(pw / 1.05 + 0.5)) : (pw > 0.72 ? 2.0 : 1.0);
            if (leaves > 1.5) {
              f += qmFrRow(gPt.x, pw / leaves, isShop > 0.5 ? 0.055 : 0.076, fx) * step(0.10, gPt.x) * step(0.10, pw - gPt.x);
            }
            float riserMask = 0.0, riserPanel = 0.0;
            if (isShop > 0.5) {
              float riserH = 0.46;
              riserMask = clamp((riserH - gPt.y) / fy + 0.5, 0.0, 1.0);
              float cellW = pw / leaves, lx = mod(gPt.x, cellW) / max(cellW, 0.2), ly = gPt.y / riserH;
              riserPanel = smoothstep(0.12, 0.18, lx) * (1.0 - smoothstep(0.82, 0.88, lx))
                * smoothstep(0.16, 0.24, ly) * (1.0 - smoothstep(0.76, 0.84, ly));
              f += riserMask + qmFrLine(gPt.y - riserH, 0.055, fy);
              float imposteY = archH > 0.05 ? ph - archH : ph - 0.62;
              if (imposteY > riserH + 0.6) { f += qmFrLine(gPt.y - imposteY, 0.058, fy); }
            } else {
              float styleMod = mod(sub, 4.0);
              if (ph > 1.52) { f += qmFrLine(ph - 0.50 - gPt.y, 0.048, fy); }
              if (styleMod < 2.5) {
                float panesY = max(2.0, floor(ph / 0.54 + 0.5));
                f += qmFrRow(gPt.y, ph / panesY, 0.026, fy) * step(0.10, gPt.y) * step(0.10, ph - gPt.y);
              }
            }
            f = clamp(f, 0.0, 1.0);

            vec3 litRoom;
            vec3 room = qmFrRoom(gPt, vec3(eu, ev, ez), pw, ph, seed, isShop, fr, litRoom);
            float down = (isShop < 0.5 && qmFrHash(seed * 5.3) > 0.78) ? (0.18 + 0.42 * qmFrHash(seed * 8.9)) : 0.0;
            float blind = clamp((gPt.y - ph * (1.0 - down)) / fy + 0.5, 0.0, 1.0) * step(0.01, down);
            float hang = (0.14 + 0.14 * qmFrHash(seed * 7.7)) * pw;
            float folds = 0.82 + 0.18 * sin(gPt.x * 58.0 + 3.0 * sin(gPt.y * 1.7 + seed * 9.0));
            float sheer = step(0.32, qmFrHash(seed * 11.9)) * (1.0 - isShop)
              * max(smoothstep(hang + 0.02, hang - 0.02, gPt.x), smoothstep(hang + 0.02, hang - 0.02, pw - gPt.x));

            vec3 behind = mix(
              room,
              mix(vec3(0.42, 0.40, 0.36), vec3(0.24, 0.21, 0.18), step(0.68, qmFrHash(seed * 27.1))) * folds,
              sheer * 0.72
            );
            behind = mix(behind, vec3(0.38, 0.35, 0.32) * (0.86 + 0.14 * qmFrRow(gPt.y, 0.05, 0.025, fy)), blind * 0.84);
            float val = (isShop < 0.5 && (mod(sub, 4.0) == 1.0 || mod(sub, 4.0) == 3.0))
              ? clamp((gPt.y - (ph - 0.22 - 0.022 * abs(sin(gPt.x * 19.6)))) / fy + 0.5, 0.0, 1.0) : 0.0;

            vec3 woodTrim = secCol * mix(1.0, 0.84 + 0.24 * riserPanel, riserMask);
            diffuseColor.rgb = mix(mix(behind, woodTrim, f), secCol * 0.92, val);
            qmFrGlass = (1.0 - f) * (1.0 - val) * (1.0 - 0.55 * qmFrDistFade);
            qmFrRough = mix(0.50, 0.06, qmFrGlass);

            float leafSide = gPt.x > pw * 0.5 ? 1.0 : -1.0;
            qmFrBump.x = ((qmFrHash(seed * 13.7 + leafSide) - 0.5) * 0.038 + 0.005 * sin(gPt.y * 5.1 + seed * 40.0)) * qmFrGlass * (1.0 - qmFrDistFade);
            qmFrBump.y = ((qmFrHash(seed * 17.3 - leafSide) - 0.5) * 0.018 + 0.004 * sin(gPt.x * 8.7 + seed * 70.0)) * qmFrGlass * (1.0 - qmFrDistFade);

            #ifdef QM_CHRISTMAS
              const float away = 0.34;
            #else
              const float away = 0.65;
            #endif
            float on = isShop > 0.5
              ? step(0.24, qmFrHash(seed * 23.7 + 0.3)) * 0.92
              : step(away, qmFrHash(seed * 19.3 + 0.7)) * (0.45 + 0.55 * qmFrHash(seed * 31.1));
            float early = isShop > 0.5
              ? step(0.32, qmFrHash(seed * 23.7 + 0.3)) * 0.65
              : step(0.91, qmFrHash(seed * 19.3 + 0.7));
            float dayShopGlow = isShop * 0.20 * step(0.35, qmFrHash(seed * 23.7 + 0.3));
            float lampDrive = on * uQmLamp + dayShopGlow + early * 0.45 * smoothstep(0.27, 0.12, uQmSunF.y) * smoothstep(-0.02, 0.06, uQmSunF.y);
            float paneLamp = lampDrive * qmFrGlass * (1.0 - 0.42 * sheer) * (1.0 - 0.58 * blind) * mix(0.62, 1.0, smoothstep(0.0, ph, gPt.y));
            vec3 bulbTint = mix(vec3(1.0, 0.56, 0.24), vec3(1.0, 0.78, 0.52), qmFrHash(seed * 41.3));
            qmFrEmit = bulbTint * litRoom * 1.35 * paneLamp;
          }
        }
      }
    }
  }
}
`;

export const FRONT_FRAG_NORMAL = `
{
  if (qmFrUseCustomN > 0.5) {
    normal = qmFrToView(qmFrPackN);
  } else if (dot(qmFrBump, qmFrBump) > 1e-8) {
    normal = normalize(normal + qmFrToView(normalize(vFrontTan)) * qmFrBump.x + qmFrToView(vec3(0.0, 1.0, 0.0)) * qmFrBump.y);
  }
}
`;
