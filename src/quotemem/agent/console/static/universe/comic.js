/* QuoteMem memory universe: the comic skin. The same scene, data mapping and layout as
   the cosmos skin, drawn as an animated comic book. Original pop-art technique only:

   - ink       bold dark outlines (an inverted hull round each body), dark ink edges on every stroke
   - cel       two or three flat bands with a hard terminator, a crisp rim highlight, a flat glint
   - halftone  dots on a 45° screen for shadows, mid-tones and anything fading out
   - print     cyan / magenta misregistration: offset ghosts of the outlines and a small RGB split
               in the final pass (stronger towards the edges), paper grain
   - colour    posterized flat fields of magenta and cyan on deep ink violet, pushed identity hues
   - motion    the scene's own time steps "on twos" (12 fps, skin.js TWOS) and the print screen
               shifts a hair per step ("boil"); reduced motion stops both
   - sparkle   sparse 4-point stars, a few large ones; speed lines in place of glow

   Everything here is used only when COMIC is on; the cosmos skin never touches this module's
   output. Uniforms shared by every comic material (COMIC_U) are updated by the stage each frame
   (comicFrame). */

import * as THREE from "./three.js";
import { FullScreenQuad } from "./three.js";
import { COMIC, TWOS_FPS, stageTime } from "./skin.js";

/* Palette (sRGB; THREE.Color converts to linear) ------------------------------------------- */
export const INK = Object.freeze({
  ink: "#0a0616",       // the ink: outlines and stroke edges
  navy: "#0b0a26",      // space, the darkest field
  violet: "#23104e",    // space, the lifted field
  magentaDeep: "#6a1258",
  magenta: "#c81f7c",
  pink: "#ff5aa6",
  cyanDeep: "#0a3b56",
  cyan: "#18a9c9",
  cyanHot: "#6ff2ff",
  sun: "#ffc928",       // the user's star: pop amber-yellow (amber stays the user's colour)
  sunShade: "#ff8a1c",
  sunHot: "#fff4b0",
  paper: "#fff4b8",     // caption boxes
  paperYellow: "#fff3c4", // shared-memory light, printed on paper
  paperHi: "#ffe14d",   // the "You" caption's paper (comic.css --c-paper-hi): the subject's own memories
  inkViolet: "#3a0f5e", // the ink edge of the shared-memory filaments
});

/* The comic's own type → colour table (the Memory web colours planets by type). The mapping is
   the cosmos one; only the inks differ: people (most entities) in hot pink, so the web is not one
   cyan, the other types spread across cyan, lime, orange and violet. */
export const COMIC_TYPE = Object.freeze({
  user: "#f7ecd0", person: "#ff3d97", pet: "#9be22a", place: "#19c7e6",
  organization: "#ff8a1c", project: "#2fe0c0", group: "#9a5cff", activity: "#ffc928",
  object: "#7f9dff", event: "#ff5a3c", other: "#c7a6ff",
});

/* Uniforms shared by every comic material: device pixel ratio, drawing-buffer size, the step;
   the time band's "now" and length (the Universe: its ribs fade to halftone away from now). */
export const COMIC_U = {
  uCDpr: { value: 1 },
  uCRes: { value: new THREE.Vector2(1, 1) },
  uCStep: { value: 0 },
  uCNowX: { value: 0 },
  uCBand: { value: 1 },
};
const withComic = (u) => Object.assign(u, COMIC_U);

/* Called by the stage every frame (before the views' frame functions). */
export function comicFrame(renderer, width, height, elapsed, reduced) {
  const dpr = renderer.getPixelRatio();
  COMIC_U.uCDpr.value = dpr;
  COMIC_U.uCRes.value.set(width * dpr, height * dpr);
  if (!reduced) { COMIC_U.uCStep.value = Math.floor(elapsed * TWOS_FPS); }
}

/* GLSL helpers ---------------------------------------------------------------------------- */
export const COMIC_GLSL = `
  uniform float uCDpr; uniform vec2 uCRes; uniform float uCStep;
  const vec3 C_INK = vec3(0.0030, 0.0018, 0.0080);
  float cHash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float cHash3(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
  float cNoise(vec3 x) {
    vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(cHash3(i), cHash3(i + vec3(1, 0, 0)), f.x), mix(cHash3(i + vec3(0, 1, 0)), cHash3(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(cHash3(i + vec3(0, 0, 1)), cHash3(i + vec3(1, 0, 1)), f.x), mix(cHash3(i + vec3(0, 1, 1)), cHash3(i + vec3(1, 1, 1)), f.x), f.y), f.z);
  }
  float cFbm(vec3 p) { float a = 0.5; float s = 0.0; for (int i = 0; i < 4; i++) { s += a * cNoise(p); p = p * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5; } return s; }
  // halftone dots: a 45-degree screen of cells 'cell' CSS px wide; tone 0..1 is the inked area
  float cDots(vec2 frag, float tone, float cell) {
    float c = cell * max(uCDpr, 1.0);
    vec2 r = vec2(frag.x + frag.y, frag.y - frag.x) * 0.70710678 / c;
    float d = length(fract(r) - 0.5);
    float rad = sqrt(clamp(tone, 0.0, 1.0)) * 0.72;
    float aa = 0.8 / c;
    return (1.0 - smoothstep(rad - aa, rad + aa, d)) * step(0.015, tone);
  }
  // pop: the same hue, pushed toward full print saturation
  vec3 cPop(vec3 c) {
    float m = max(max(c.r, c.g), max(c.b, 1e-4));
    vec3 h = c / m;
    float lo = min(min(h.r, h.g), h.b);
    h = clamp((h - lo * 0.82) / max(1.0 - lo * 0.82, 1e-3), 0.0, 1.0);
    return h * mix(0.55, 0.95, smoothstep(0.02, 0.4, m));
  }
  // a flat inked stroke across v (-1 … 1): its colour inside an ink edge (at most maxPx CSS px);
  // xyz colour, w coverage
  vec4 cStrokeInk(float v, vec3 col, float inkFrac, vec3 inkCol, float maxPx) {
    float fw = max(fwidth(v), 1e-4);
    float a = abs(v);
    float wpx = 2.0 / fw;
    float inkPx = clamp(wpx * inkFrac, 0.0, maxPx * uCDpr) * smoothstep(3.0, 6.0, wpx / max(uCDpr, 1.0));
    float inkV = 1.0 - 2.0 * inkPx / wpx;
    float inside = 1.0 - smoothstep(1.0 - fw, 1.0 + fw * 0.5, a);
    float body = 1.0 - smoothstep(inkV - fw, inkV, a);
    return vec4(mix(inkCol, col, body), inside);
  }
  vec4 cStroke(float v, vec3 col, float inkFrac) { return cStrokeInk(v, col, inkFrac, C_INK, 1.8); }
`;

/* Ribbons: every stroke a little bolder, so its ink edge shows. */
export function comicRibbon(glsl) {
  return glsl.replace("float px = widthWorld * pxPerUnit;", "widthWorld *= 1.45; float px = widthWorld * pxPerUnit;");
}

/* Materialize (the same signature as BIRTH_GLSL; the comic draws the stroke on, no shimmer). */
const BIRTH_COMIC = `
  float birthMask(float u, float age, float seed, float time, out float flare) {
    float grow = clamp(age / 0.9, 0.0, 1.0);
    flare = 0.0;
    return 1.0 - step(grow * 1.12, u);
  }
`;

/* Arcs (both kits): a memory about one entity, a tapered inked brush stroke on its orbit. */
export const ARC_FRAG = `
  uniform float uTime; uniform vec3 uAmber;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying float vSeed; varying float vLen; varying float vBirth;
  ${COMIC_GLSL}
  ${BIRTH_COMIC}
  void main() {
    float flare;
    float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
    float taper = pow(clamp(sin(3.14159265 * vUV.x), 0.0, 1.0), 0.42);
    float v = vUV.y / max(taper, 0.02);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    vec3 c = cPop(vColor);
    c = mix(c, uAmber, hov * 0.45 + step(1.5, vHi) * 0.85);
    vec4 s = cStroke(v, c, 0.24);
    // the hover pulse: a short motion dash running along the stroke
    float k = fract(vUV.x * 1.4 - uTime * 0.55);
    float dash = hov * step(0.84, k) * (1.0 - smoothstep(0.35, 0.5, abs(v)));
    s.rgb = mix(s.rgb, vec3(1.0, 0.97, 0.86), dash);
    // possibly outdated: printed as a dot screen (colour is never the only cue)
    float hazy = mix(1.0, 0.35 + 0.65 * cDots(gl_FragCoord.xy, 0.55, 2.6), step(0.6, vHaze));
    float a = s.w * clamp(vAlpha * 1.8, 0.0, 1.0) * drawn * hazy;
    gl_FragColor = vec4(s.rgb, a);
  }
`;

/* Ribs (the Universe: each of the subject's memories, an arc round the trace where it was
   made). Every rib stays (one per memory, in its place). A shared memory's rib is printed as a
   short, thin, even inked tick (the middle of its arc, no brush taper: a tapered crescent read as
   confetti), about 60% opaque, faded to a halftone screen over the 30% of the band nearest now.
   The subject's own memory (iOwn = 1 + strength, set from look.own) is a bold notch instead:
   opaque, a paper-yellow core in a thin ink keyline, never screened by age, OWN_W CSS px wide and
   OWN_L px long on screen (both grow with strength). A long arc keeps its middle; an arc shorter
   than OWN_L (seen edge-on: the 2D view, a phone) turns into a straight tick across the time axis
   at the arc's middle, where the memory's point is (hover and the card use that point).
   - Past (haze 0.3): faded and thinner, the ink keyline round a dot-screened core of about 45%.
     Possibly outdated keeps the dot screen every comic stroke gets.
   - Hovered or selected: half as long again and a third wider, the core turning amber (darker
     when selected), the past screen filled in.
   - While another partner is focused (iOwn carries 2 more), printed at half strength.
   - Where such ticks crowd (a phone's 2D trace) only the stronger own memories get the notch. The
     weaker ones shrink and fade into the faint tick over a short band of strength (vOwn, the
     notch's weight), so playback and zoom never flip a memory's look from one frame to the next. */
const OWN_NOTCH = `
  attribute float iOwn; varying float vOwn; varying float vOwnDim; varying float vEnergy; uniform float uCDpr;
  vec3 ribAt(float th) { return (modelViewMatrix * vec4(iCenter + (iAxisX * cos(th) + iAxisY * sin(th)) * iOrbit.x, 1.0)).xyz; }
  float ownNotch(inout vec4 mv, inout vec3 tv, inout float width) {
    float focusDim = step(2.5, iOwn);                   // iOwn 3 … 4: another partner is focused
    float s = clamp(iOwn - 1.0 - 2.0 * focusDim, 0.0, 1.0);
    float lift = step(0.5, iLook.z);                    // hovered or selected
    float past = step(0.2, iLook.y) * (1.0 - step(0.6, iLook.y));
    vOwnDim = focusDim * (1.0 - lift);
    float thm = iOrbit.y + 0.5 * iOrbit.z;
    vec3 p0 = ribAt(iOrbit.y);
    vec3 pm = ribAt(thm);
    vec3 p1 = ribAt(iOrbit.y + iOrbit.z);
    float ppu = uPxScale / max(-pm.z, 1e-3);            // drawing-buffer px per world unit at its middle
    vec2 chord = p1.xy - p0.xy;
    float have = length(chord) * ppu;
    float lo0 = (8.0 + 3.0 * s) * uCDpr;                // OWN_L: 8 … 11 CSS px at least,
    float keep = smoothstep(0.7, 1.0, have / lo0);      // 1: the arc itself is long enough
    // a crowded edge-on trace (a phone: under 5 px a world unit along time) marks only the stronger
    // ones; a lifted one always
    vec3 ax3 = (modelViewMatrix * vec4(1.0, 0.0, 0.0, 0.0)).xyz;
    float alongPx = ppu * length(ax3.xy) / max(length(ax3), 1e-6) / max(uCDpr, 1.0);
    float cut = 0.40 * (1.0 - smoothstep(2.0, 5.0, alongPx)) * (1.0 - keep) * (1.0 - lift);
    float band = 0.08 * clamp(cut / 0.15, 0.0, 1.0);
    float w = cut < 1e-4 ? 1.0 : smoothstep(cut - band, cut + band, s);
    if (w < 0.02) { return 0.0; }
    float size = (1.0 - 0.1 * past) * mix(0.4, 1.0, w);
    float hi = (13.0 + 4.0 * s) * uCDpr * size;         // 13 … 17 at most (a long arc keeps its middle)
    float edgeOn = smoothstep(0.2, 0.45, length(ax3.xy) / max(length(ax3), 1e-6));
    // lifted: half as long again. Edge-on, an arc seen side-on folds back at its circle's rim, so
    // there a lifted notch is the straight tick (the same direction), 1.5x the length it had
    float liftL = 1.0 + 0.5 * lift;
    float side = lift * edgeOn;
    float lo = mix(lo0 * size, mix(lo0 * size, min(have, hi), keep), side) * liftL;
    float keepL = keep * (1.0 - side);
    float th = thm + (aUV.x - 0.5) * iOrbit.z * min(1.0, hi / max(have, 1e-3)) * liftL;
    vec3 arc = ribAt(th);
    vec3 arcT = normalize((modelViewMatrix * vec4(-iAxisX * sin(th) + iAxisY * cos(th), 0.0)).xyz);
    // a straight tick across the time axis on screen; looking down the axis, out from it towards the arc
    vec2 across = vec2(-ax3.y, ax3.x);
    vec2 out2 = pm.xy - (modelViewMatrix * vec4(iCenter, 1.0)).xy;
    if (dot(across, out2) < 0.0) { across = -across; }
    vec2 dir = mix(out2, across * max(length(out2), 1e-4) / max(length(across), 1e-6), edgeOn);
    dir = length(dir) > 1e-6 ? normalize(dir) : vec2(0.0, 1.0);
    if (dot(dir, chord) < 0.0) { dir = -dir; } // run the same way as the arc, so the two blend
    vec3 line = pm + vec3(dir * (aUV.x - 0.5) * lo / ppu, 0.0);
    mv.xyz = mix(line, arc, keepL);
    tv = normalize(mix(vec3(dir, 0.0), arcT, keepL) + vec3(1e-5, 0.0, 0.0));
    // OWN_W: 3.5 … 4.5 CSS px whatever its depth (comicRibbon widens every ribbon 1.45x after this)
    width = (3.5 + 1.0 * s) * (1.0 + 0.35 * lift) * (1.0 - 0.15 * past) * mix(0.45, 1.0, w) * uCDpr / ppu / 1.45;
    return w;
  }
`;
/* Each anchor in the arc vertex shader must be there: a silent miss would drop the notch. */
function swap(src, anchor, by) {
  if (!src.includes(anchor)) { throw new Error(`comic ribVert: missing ${anchor}`); }
  return src.replace(anchor, by);
}
export function ribVert(vert) {
  let v = swap(vert, "varying float vBirth;", "varying float vBirth; varying float vWX;");
  v = swap(v, "void main() {", `${OWN_NOTCH}\n      void main() {`);
  v = swap(v, "vBirth = iBirth;", "vBirth = iBirth; vWX = (modelMatrix * vec4(iCenter, 1.0)).x; vOwn = 0.0; vOwnDim = 0.0;");
  v = swap(v, "mv.xyz += ribbonOffset(", "if (iOwn > 0.5) { vOwn = ownNotch(mv, tv, width); }\n        mv.xyz += ribbonOffset(");
  return swap(v, "vAlpha = iLook.x * energy;", "vAlpha = iLook.x * energy; vEnergy = energy;");
}
export const RIB_FRAG = `
  uniform float uTime; uniform vec3 uAmber; uniform float uCNowX; uniform float uCBand;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying float vSeed; varying float vLen; varying float vBirth; varying float vWX;
  varying float vOwn; varying float vOwnDim; varying float vEnergy;
  ${COMIC_GLSL}
  ${BIRTH_COMIC}
  void main() {
    float flare;
    float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    float sel = step(1.5, vHi);
    float lift = max(hov, sel);
    float hazy = mix(1.0, 0.35 + 0.65 * cDots(gl_FragCoord.xy, 0.55, 2.6), step(0.6, vHaze));
    if (vOwn > 0.01) {
      // the subject's own memory: a paper-yellow core inside a thin ink keyline (sides and ends)
      float fv = max(fwidth(vUV.y), 1e-4);
      float fu = max(fwidth(vUV.x), 1e-4);
      float av = abs(vUV.y);
      float key = min(0.75 * max(uCDpr, 1.0), 0.6 / fv);  // the keyline, device px (under a third of the width)
      float keyV = 1.0 - key * fv;
      float endPx = min(vUV.x, 1.0 - vUV.x) / fu;
      float core = (1.0 - smoothstep(keyV - fv, keyV, av)) * smoothstep(key - 0.5, key + 0.5, endPx);
      float inside = 1.0 - smoothstep(1.0 - fv, 1.0 + 0.5 * fv, av);
      vec3 c = mix(${vec3(INK.paperHi)}, cPop(vColor), 0.15); // the "You" caption's paper, a hint of its hue
      c = mix(c, uAmber * mix(1.0, 0.8, sel), hov * 0.45 + sel * 0.85);
      // past: the keyline holds, the core is a dot screen of about 45% (filled in when lifted)
      float past = step(0.2, vHaze) * (1.0 - step(0.6, vHaze)) * (1.0 - lift);
      float print = mix(1.0, cDots(gl_FragCoord.xy, 0.45, 2.4), past);
      vec3 col = mix(C_INK, c, core);
      float a = inside * mix(1.0, print, core);
      // thinning on a crowded trace: a weak notch fades into the faint tick it gives way to
      float w = clamp(vOwn, 0.0, 1.0);
      col = mix(cPop(vColor), col, w);
      a = mix(inside * clamp(vAlpha * 1.8, 0.0, 1.0) * 0.6, a, w);
      gl_FragColor = vec4(col, a * clamp(vEnergy, 0.0, 1.0) * mix(1.0, 0.5, vOwnDim) * drawn * hazy);
      return;
    }
    // the middle of the arc only (the whole arc when hovered or selected)
    float hw = mix(0.17, 0.5, lift);
    float fu = max(fwidth(vUV.x), 1e-4);
    float mid = 1.0 - smoothstep(hw - fu, hw, abs(vUV.x - 0.5));
    float v = vUV.y / mix(0.55, 0.8, lift);
    vec3 c = cPop(vColor);
    c = mix(c, uAmber, hov * 0.45 + sel * 0.85);
    vec4 s = cStroke(v, c, 0.3);
    // away from now: a dot screen (its coverage thins over the 30% of the band nearest now)
    float age = clamp((uCNowX - vWX) / max(uCBand * 0.3, 1e-3), 0.0, 1.0);
    float screen = mix(1.0, cDots(gl_FragCoord.xy, mix(1.0, 0.45, age), 2.4), smoothstep(0.05, 0.6, age));
    float a = s.w * mid * clamp(vAlpha * 1.8, 0.0, 1.0) * mix(0.6, 1.0, lift) * mix(screen, 1.0, lift) * drawn * hazy;
    gl_FragColor = vec4(s.rgb, a);
  }
`;

/* Strands (the Universe's memory lanes and stubs): flat inked strokes, a gradient between ends;
   a tie still held with no new memory since (fadeB 0.3): short ink dashes on to now. */
export const STRAND_FRAG = `
  uniform float uTime; uniform vec3 uAmber; uniform float uCalm;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying vec4 vMisc; varying float vLen;
  ${COMIC_GLSL}
  ${BIRTH_COMIC}
  void main() {
    if (abs(vMisc.w - 0.3) < 0.01) { // a tie still held, no new memory since: short ink dashes to now (still)
      float lpx = 1.0 / max(fwidth(vUV.x), 1e-5);
      if (fract(vUV.x * lpx / 11.0) > 0.5) { discard; } // a dash of about 5 px every 11 px
      vec4 d = cStroke(vUV.y, cPop(vColor), 0.3);
      gl_FragColor = vec4(d.rgb, d.w * clamp(vAlpha * 1.9, 0.0, 1.0));
      return;
    }
    float flare;
    float drawn = birthMask(vUV.x, uTime - vMisc.y, vMisc.x, uTime, flare);
    float startFade = mix(1.0, step(0.04, vUV.x), vMisc.z);
    float endFade = mix(1.0, step(vUV.x, 0.96), vMisc.w);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    vec3 c = cPop(vColor);
    c = mix(c, uAmber, step(1.5, vHi) * 0.85);
    vec4 s = cStroke(vUV.y, c, 0.22);
    float k = fract(vUV.x * 1.2 - uTime * 0.5);
    float dash = hov * step(0.82, k) * (1.0 - smoothstep(0.3, 0.5, abs(vUV.y)));
    s.rgb = mix(s.rgb, vec3(1.0, 0.97, 0.86), dash);
    float hazy = mix(1.0, 0.35 + 0.65 * cDots(gl_FragCoord.xy, 0.55, 2.6), step(0.6, vHaze));
    float a = s.w * clamp(vAlpha * 1.9, 0.0, 1.0) * startFade * endFade * drawn * hazy;
    gl_FragColor = vec4(s.rgb, a);
  }
`;

/* Filaments (the Memory web's shared memories): bold strokes, waisted between planets. */
export const FILAMENT_FRAG = `
  uniform float uTime; uniform vec3 uAmber;
  varying vec2 vUV; varying vec3 vColor; varying float vAlpha; varying float vHaze;
  varying float vHi; varying float vSeed; varying float vLen; varying vec2 vEnds; varying float vBirth;
  varying float vReach;
  ${COMIC_GLSL}
  ${BIRTH_COMIC}
  void main() {
    float flare;
    float drawn = birthMask(vUV.x, uTime - vBirth, vSeed, uTime, flare);
    float startFade = mix(1.0, smoothstep(0.02, 0.07, vUV.x), vEnds.x * END_FADE);
    float endFade = mix(1.0, smoothstep(0.98, 0.93, vUV.x), vEnds.y * END_FADE);
    float stub = vReach > 0.999 ? 1.0 : 1.0 - smoothstep(vReach * 0.55, vReach, vUV.x);
    float hov = step(0.5, vHi) * (1.0 - step(1.5, vHi));
    // shared-memory light is cream (data): kept, printed a touch toward paper yellow; a hued
    // light is pushed to pop saturation
    float mx = max(max(vColor.r, vColor.g), max(vColor.b, 1e-4));
    float sat = (mx - min(min(vColor.r, vColor.g), vColor.b)) / mx;
    float cream = 1.0 - smoothstep(0.18, 0.42, sat);
    vec3 c = mix(cPop(vColor) * 0.9, mix(vColor, ${vec3(INK.paperYellow)}, 0.55), cream);
    c = mix(c, uAmber, hov * 0.45 + step(1.5, vHi) * 0.85);
    // a flat printed band with a deep violet ink edge (the pop palette, not black)
    vec4 s = cStrokeInk(vUV.y, c, 0.26, ${vec3(INK.inkViolet)}, 1.5);
    float k = fract(vUV.x * 1.6 - uTime * 0.5);
    float dash = hov * step(0.84, k) * (1.0 - smoothstep(0.35, 0.5, abs(vUV.y)));
    s.rgb = mix(s.rgb, vec3(1.0, 0.97, 0.86), dash);
    float hazy = mix(1.0, 0.35 + 0.65 * cDots(gl_FragCoord.xy, 0.55, 2.6), step(0.6, vHaze));
    float a = s.w * clamp(vAlpha * 2.4, 0.0, 1.0) * startFade * endFade * stub * drawn * hazy;
    gl_FragColor = vec4(s.rgb, a);
  }
`;

/* Sprites (the Memory web's nebula level of detail round a small planet; normal blending in the
   comic): a printed shadow in one deep violet ink, coarse dots at no more than half coverage,
   held to the sprite's core (it read as a smudge of the planet's colour). */
export const SPRITE_FRAG = `
  uniform sampler2D uMap;
  varying vec2 vUv; varying vec3 vColor; varying float vAlpha;
  ${COMIC_GLSL}
  void main() {
    float tone = smoothstep(0.08, 0.5, texture2D(uMap, vUv).a * vAlpha * 3.0) * 0.5;
    float d = cDots(gl_FragCoord.xy, tone, 4.6);
    gl_FragColor = vec4(${vec3("#2a0b4a")}, d * 0.85);
  }
`;

/* Glints (the Universe's words and tips): a flat 4-point sparkle. */
export const GLINT_FRAG = `
  varying vec3 vColor; varying float vA;
  void main() {
    vec2 d = abs((gl_PointCoord - 0.5) * 2.0);
    float star = sqrt(d.x) + sqrt(d.y);
    float body = 1.0 - smoothstep(0.86, 0.96, star);
    float core = 1.0 - smoothstep(0.5, 0.6, star);
    vec3 c = mix(vColor, vec3(1.0, 0.98, 0.9), core * 0.7);
    float a = body * clamp(vA * 1.4, 0.0, 1.0);
    gl_FragColor = vec4(c * a * 1.3, a);
  }
`;

/* Stars: sparse — most are small flat dots, about one in thirty a 4-point sparkle, a few large. */
export const STAR_VERT = `
  attribute vec3 aColor; attribute vec2 aMag;
  uniform float uSize; uniform float uTime; uniform float uDpr; uniform float uTwinkle;
  varying vec3 vColor; varying float vMag; varying float vKind;
  void main() {
    float pick = fract(aMag.y * 7.31);
    float keep = step(0.45, fract(aMag.y * 3.17));                     // sparse: about half the dots
    float spark = step(0.966, pick);
    float big = step(0.992, pick);
    vColor = aColor; vMag = aMag.x * max(keep, spark); vKind = spark + big;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    gl_Position.z = gl_Position.w * 0.99999; // at the back of everything, so no star shows on a body
    float dotPx = min(uSize * (0.9 + 1.2 * aMag.x), 3.0);
    float sparkPx = mix(9.0 + 9.0 * fract(aMag.y * 1.93), 22.0 + 12.0 * fract(aMag.y * 5.7), big);
    gl_PointSize = mix(dotPx, sparkPx, spark) * uDpr;
  }
`;
export const STAR_FRAG = `
  uniform float uAlpha; varying vec3 vColor; varying float vMag; varying float vKind;
  void main() {
    vec2 q = (gl_PointCoord - 0.5) * 2.0;
    vec2 d = abs(q);
    float a;
    vec3 c;
    if (vKind < 0.5) {
      a = (1.0 - smoothstep(0.55, 0.9, length(q))) * clamp(uAlpha * vMag * 2.2, 0.0, 1.0);
      c = mix(vColor, vec3(1.0), 0.3);
    } else {
      float star = sqrt(d.x) + sqrt(d.y);                               // a concave 4-point star
      float body = 1.0 - smoothstep(0.9, 0.98, star);
      float core = 1.0 - smoothstep(0.42, 0.5, star);
      float ink = (1.0 - smoothstep(0.98, 1.06, star)) - body;        // a dark ink rim round the big ones
      c = mix(vColor, vec3(1.0, 0.99, 0.94), core);
      c = mix(c, vec3(0.004, 0.002, 0.012), clamp(ink, 0.0, 1.0) * step(1.5, vKind));
      a = max(body, ink * step(1.5, vKind)) * clamp(0.65 + vMag, 0.0, 1.0);
    }
    gl_FragColor = vec4(c, a);
  }
`;
export function starColors() {
  return [new THREE.Color("#ffe9a8"), new THREE.Color(INK.cyanHot), new THREE.Color("#ffd0ea")];
}

/* The time current (the Universe's band along the time axis): halftone and speed lines. */
export function currentHazeFrag(noise) {
  return `
    uniform float uTime; uniform vec3 uO; uniform float uLen; uniform float uSigma; uniform float uFlat;
    uniform float uNowX; uniform float uOpacity; uniform float uGain;
    uniform vec3 uCool; uniform vec3 uDeep; uniform vec3 uPale;
    varying vec3 vWorld;
    ${noise}
    ${COMIC_GLSL}
    void main() {
      vec3 C = cameraPosition;
      vec3 r = normalize(vWorld - C);
      vec2 o2 = vec2((C.y - uO.y) / uFlat, C.z - uO.z);
      vec2 r2 = vec2(r.y / uFlat, r.z);
      float rr = max(dot(r2, r2), 1e-4);
      float t = -dot(o2, r2) / rr;
      vec2 c2 = o2 + r2 * t;
      float d2 = dot(c2, c2);
      float s2 = uSigma * uSigma;
      float sp = sqrt(rr);
      float dens = exp(-d2 / s2) * uSigma * 1.7725 / max(sp, 0.65);
      dens *= smoothstep(-uSigma / sp, uSigma / sp, t);
      float xq = C.x + r.x * t;
      float ends = smoothstep(uO.x, uO.x + 14.0, xq) * smoothstep(uO.x + uLen, uO.x + uLen - 14.0, xq);
      float future = mix(1.0, 0.42, smoothstep(uNowX, uNowX + 8.0, xq));
      float a = dens * ends * future * uGain * uOpacity;
      a = 1.0 - exp(-a * 1.6);
      // the band: a halftone screen whose dots swell toward the axis
      float dots = cDots(gl_FragCoord.xy, a * 0.9, 3.4);
      // speed lines along time: thin lanes across the band, dashes streaming forward (toward now)
      float laneW = 0.42;
      float lv = c2.x / laneW;
      float lane = floor(lv);
      float h = cHash(vec2(lane, 4.7));
      float fw = max(fwidth(lv), 1e-4);
      float line = 1.0 - smoothstep(0.0, 1.2 * fw, abs(fract(lv) - 0.5) - 0.5 * fw);
      float dash = step(0.5 + 0.35 * h, fract(xq * (0.018 + 0.02 * h) - uTime * (0.05 + 0.05 * h) + h * 9.0));
      float lines = line * dash * step(0.35, h) * smoothstep(0.02, 0.18, a) * exp(-d2 / (s2 * 0.5));
      vec3 dotCol = mix(${vec3(INK.violet)} * 2.2, ${vec3(INK.cyan)}, 0.5);
      vec3 col = dotCol * dots * 0.4 + ${vec3(INK.cyanHot)} * lines * 0.5 * ends * future * uOpacity;
      gl_FragColor = vec4(col, 1.0);
    }`;
}

/* Grains in the current: short forward streaks. */
export function currentDustVert(vert) {
  return vert.replace("gl_PointSize = size;", "gl_PointSize = size * 4.2;");
}
export const CURRENT_DUST_FRAG = `
  varying vec3 vColor; varying float vAlpha; varying float vBokeh;
  void main() {
    vec2 d = gl_PointCoord - 0.5;
    float a = (1.0 - smoothstep(0.035, 0.07, abs(d.y))) * (1.0 - smoothstep(0.36, 0.5, abs(d.x))) * clamp(vAlpha * 5.0, 0.0, 1.0);
    gl_FragColor = vec4(mix(vColor, ${vec3(INK.cyanHot)}, 0.4) * a, a);
  }
`;

/* The wake (the user's trail in the Universe): fine grains become streaks, the plume a dot screen. */
export function wakeVert(vert) {
  return vert.replace("gl_PointSize = clamp(drawn * uDpr, 1.0, 94.0 * uDpr);",
    "gl_PointSize = clamp(drawn * uDpr * mix(3.2, 1.0, uGlow), 1.0, 94.0 * uDpr);");
}
export const WAKE_FRAG = `
  uniform float uGlow; varying vec3 vColor; varying float vAlpha;
  ${COMIC_GLSL}
  void main() {
    vec2 d = gl_PointCoord - 0.5;
    if (uGlow < 0.5) {
      float a = (1.0 - smoothstep(0.04, 0.08, abs(d.y))) * (1.0 - smoothstep(0.3, 0.5, abs(d.x))) * clamp(vAlpha * 3.0, 0.0, 1.0);
      gl_FragColor = vec4(mix(vColor, ${vec3(INK.cyanHot)}, 0.5) * a, a);
    } else {
      float r2 = dot(d, d);
      float tone = exp(-r2 * 11.83) * (1.0 - smoothstep(0.19, 0.25, r2)) * vAlpha * 6.0;
      float dots = cDots(gl_FragCoord.xy, clamp(tone, 0.0, 0.85), 3.4);
      gl_FragColor = vec4(mix(vColor, ${vec3(INK.violet)} * 3.0, 0.4) * dots * 0.32, dots * 0.32);
    }
  }
`;

/* Month marks round the time axis: flat strokes. */
export const AXIS_FRAG = `
  varying float vA; varying float vV; varying vec3 vColor;
  void main() {
    float a = (1.0 - smoothstep(0.3, 0.55, abs(vV))) * clamp(vA * 1.4, 0.0, 1.0);
    gl_FragColor = vec4(vColor * a, a);
  }
`;

/* The Memory web's fabric: crisp ink-blue lines, its wells printed in dots. */
export const FABRIC_FRAG = `
  uniform float uGrid; uniform float uRadius; uniform float uOpacity; uniform vec3 uColor; uniform vec3 uRing;
  uniform vec3 uHaze;
  varying vec2 vPlane; varying float vDepth; varying vec3 vPool; varying float vViewZ; varying float vRing;
  ${COMIC_GLSL}
  float gridLines(vec2 g) {
    vec2 fw = max(fwidth(g), vec2(1e-4));
    vec2 l = abs(fract(g - 0.5) - 0.5) / fw;
    return (1.0 - smoothstep(0.6, 1.1, min(l.x, l.y))) * (1.0 - smoothstep(0.16, 0.5, max(fw.x, fw.y)));
  }
  void main() {
    vec2 g = vPlane / uGrid;
    float lines = gridLines(g) * 0.35 + gridLines(g * 0.25) * 0.7;
    float edge = 1.0 - smoothstep(uRadius * 0.3, uRadius * 0.9, length(vPlane));
    float well = smoothstep(0.3, 7.0, vDepth);
    float haze = 1.0 - uHaze.z * smoothstep(uHaze.x, uHaze.y, vViewZ);
    // (normal blending in the comic) the lines: printed cyan, brighter in a ripple ring
    float ring = clamp(vRing, 0.0, 1.0);
    float lineA = lines * (0.22 + 0.5 * well + 0.3 * ring);
    vec3 col = mix(${vec3(INK.cyan)}, ${vec3(INK.cyanHot)}, ring * 0.6);
    // the wells: one deep violet ink, coarse dots at no more than half coverage, held tight
    // round the well (a printed shadow, not a smudge of the planet's colour)
    float pool = smoothstep(0.45, 1.0, clamp(length(vPool) * 1.6, 0.0, 1.0));
    float ink = cDots(gl_FragCoord.xy, pool * 0.5, 4.6);
    col = mix(col, ${vec3("#2a0b4a")}, ink);
    float a = max(lineA, ink * 0.85) * edge * haze * uOpacity;
    gl_FragColor = vec4(col, clamp(a, 0.0, 1.0));
  }
`;

/* The Memory web's wakes (normal blending in the comic): flat hard grains; the puffs printed in
   one deep ink, coarse dots at no more than half coverage (the same page screen for every puff,
   so overlapping puffs never build a smudge), tight round the path. */
export const WEB_WAKE_FRAG = `
  varying vec3 vColor; varying float vAlpha; varying float vPuff;
  ${COMIC_GLSL}
  void main() {
    vec2 d = gl_PointCoord - 0.5;
    float r2 = dot(d, d);
    if (vPuff < 0.5) {
      float grain = 1.0 - smoothstep(0.12, 0.2, r2);
      gl_FragColor = vec4(mix(vColor, ${vec3(INK.cyanHot)}, 0.3), grain * clamp(vAlpha * 1.6, 0.0, 1.0));
    } else {
      float tone = clamp(exp(-r2 * 16.0) * (1.0 - smoothstep(0.1, 0.2, r2)) * vAlpha * 14.0, 0.0, 0.5);
      float dots = cDots(gl_FragCoord.xy, tone, 4.6);
      gl_FragColor = vec4(${vec3("#2a0b4a")}, dots * 0.9);
    }
  }
`;
export const WEB_DUST_FRAG = `
  varying vec3 vColor; varying float vAlpha;
  void main() {
    vec2 d = gl_PointCoord - 0.5;
    float a = 1.0 - smoothstep(0.16, 0.24, dot(d, d) * 1.0 + 0.0);
    gl_FragColor = vec4(vColor * a * vAlpha * 1.4, 1.0);
  }
`;

function vec3(hex) {
  const c = new THREE.Color(hex);
  return `vec3(${c.r.toFixed(4)}, ${c.g.toFixed(4)}, ${c.b.toFixed(4)})`;
}

/* Colour: an identity hue pushed to pop saturation (sRGB HSL). */
const HSL = {};
export function popColor(color, out = new THREE.Color()) {
  out.copy(color).getHSL(HSL, THREE.SRGBColorSpace);
  return out.setHSL(HSL.h, Math.min(1, 0.66 + HSL.s * 0.6), THREE.MathUtils.clamp(HSL.l * 0.8 + 0.06, 0.46, 0.58), THREE.SRGBColorSpace);
}

/* Post: one combined full-screen pass ------------------------------------------------------
   posterize (5 levels of value, the step between two levels drawn as a halftone screen), a
   cyan/magenta misregistration (an RGB split, small at the centre, stronger at the edges, it
   shifts a hair each step: the print's "boil"), and light paper grain. Replaces bloom and the lens. */
export const ComicShader = {
  uniforms: {
    tDiffuse: { value: null },
    uRes: { value: new THREE.Vector2(1, 1) },
    uDpr: { value: 1 },
    uStep: { value: 0 },
    uJitter: { value: 1 },
    uGrain: { value: 0.05 },
    uPoster: { value: 0.85 },
    uSplit: { value: 1 },
  },
  vertexShader: `
    varying vec2 vUv;
    void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: `
    uniform sampler2D tDiffuse; uniform vec2 uRes; uniform float uDpr; uniform float uStep;
    uniform float uJitter; uniform float uGrain; uniform float uPoster; uniform float uSplit;
    varying vec2 vUv;
    float h21(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
    float dots(vec2 frag, float tone, float cell) {
      float c = cell * max(uDpr, 1.0);
      vec2 r = vec2(frag.x + frag.y, frag.y - frag.x) * 0.70710678 / c;
      float d = length(fract(r) - 0.5);
      float rad = sqrt(clamp(tone, 0.0, 1.0)) * 0.72;
      float aa = 0.8 / c;
      return 1.0 - smoothstep(rad - aa, rad + aa, d);
    }
    float lum(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
    void main() {
      vec2 px = 1.0 / uRes;
      vec2 d = vUv - 0.5;
      // the misregistration: at most ~1.2 CSS px over the central 60% of the frame, up to ~2.4 px
      // toward the edges, and fading out within 80 px of the canvas edge (no doubled stubs there)
      float outer = smoothstep(0.3, 0.5, max(abs(d.x), abs(d.y)));
      vec2 fromEdge = min(gl_FragCoord.xy, uRes - gl_FragCoord.xy) / max(uDpr, 1.0);
      float rim = smoothstep(0.0, 80.0, min(fromEdge.x, fromEdge.y));
      float s = floor(uStep);
      vec2 jit = uJitter * (vec2(h21(vec2(s, 1.7)), h21(vec2(s, 8.3))) - 0.5) * 0.9 * uDpr * px;
      vec2 mis = normalize(vec2(0.9, -0.65)) * uDpr * (1.2 + 1.2 * outer) * rim * uSplit * px;
      // only the cyan and magenta plates slip: the image prints in register, and where a plate's
      // offset copy of something brighter lands on something darker it leaves a cyan (one side)
      // or magenta (the other) ghost. Never green or yellow, never inside a flat stroke.
      vec3 c = texture2D(tDiffuse, vUv + jit * 0.5).rgb;
      float l0 = lum(c);
      float lc = lum(texture2D(tDiffuse, vUv - mis + jit).rgb);
      float lm = lum(texture2D(tDiffuse, vUv + mis).rgb);
      float gc = clamp((lc - l0) * 1.4, 0.0, 1.0) * 0.55;
      float gm = clamp((lm - l0) * 1.4, 0.0, 1.0) * 0.55;
      c = mix(c, vec3(0.0, 0.66, 0.86), gc);
      c = mix(c, vec3(0.86, 0.04, 0.42), gm);
      // posterize the value; the step between two levels is a halftone screen
      float l = max(max(c.r, c.g), c.b);
      float x = l * 5.0;
      float lo = floor(x);
      float f = x - lo;
      float ht = dots(gl_FragCoord.xy, smoothstep(0.28, 0.72, f), 3.0);
      float lq = (lo + ht) / 5.0;
      float w = uPoster * smoothstep(0.06, 0.16, l) * (1.0 - smoothstep(0.92, 1.0, l));
      c = mix(c, c * (lq / max(l, 1e-4)), w);
      // paper grain (fixed to the page)
      float g = h21(floor(gl_FragCoord.xy / max(uDpr, 1.0)));
      c *= 1.0 + (g - 0.5) * uGrain;
      gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
    }`,
};

/* Install the comic pipeline on a stage being built: no bloom, no lens, no tone mapping (flat
   colours stay flat), the comic pass last. Returns the pass. */
export function installComicPass(renderer, scene, composer, ShaderPass, { grain = true } = {}) {
  renderer.toneMapping = THREE.NoToneMapping;
  const bg = new THREE.Color(INK.navy);
  renderer.setClearColor(bg, 1);
  scene.background = bg;
  const pass = new ShaderPass(ComicShader);
  if (!grain) { pass.uniforms.uGrain.value = 0; }
  composer.addPass(pass);
  return pass;
}
export function comicPassFrame(pass, renderer, width, height, reduced) {
  const dpr = renderer.getPixelRatio();
  pass.uniforms.uRes.value.set(width * dpr, height * dpr);
  pass.uniforms.uDpr.value = dpr;
  pass.uniforms.uStep.value = COMIC_U.uCStep.value;
  pass.uniforms.uJitter.value = reduced ? 0 : 1;
}

/* Bodies ------------------------------------------------------------------------------------ */
const SPHERE = new THREE.SphereGeometry(1, 64, 40);
/* The outline hulls' own coarse sphere: a hull is pushed out in screen space, so its tessellation
   barely shows at planet sizes, and a planet draws four of them (the sun, one large body, keeps
   the full sphere). */
const HULL_SPHERE = new THREE.SphereGeometry(1, 24, 16);
const QUAD = new THREE.PlaneGeometry(2, 2);

/* (uBRes / uBDpr are the same values as uCRes / uCDpr under names of their own: a uniform used in
   both stages must match in precision, so the vertex stage keeps to its own names.) vRpx: the
   body's radius on screen in CSS px, so the cel shading can size its dots and glint to it. */
const BODY_VERT = `
  uniform float uRadius; uniform vec2 uBRes; uniform float uBDpr;
  varying vec3 vN; varying vec3 vView; varying vec3 vObj; varying vec3 vWorldN; varying vec3 vLv;
  varying float vRpx;
  void main() {
    vObj = position;
    vec4 cc = projectionMatrix * modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    vRpx = uRadius * projectionMatrix[1][1] * 0.5 * uBRes.y / max(cc.w, 1e-3) / max(uBDpr, 1.0);
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    vN = normalize(normalMatrix * normal);
    vWorldN = normalize(mat3(modelMatrix) * normal);
    vView = normalize(-mv.xyz);
    vLv = normalize((viewMatrix * vec4(normalize(vec3(-0.55, 0.5, 0.65)), 0.0)).xyz);
    gl_Position = projectionMatrix * mv;
  }
`;

/* An outline: the back faces pushed out along the screen-space normal by uInkPx (CSS px, thinner
   on a tiny body), optionally shifted (the misregistered ghosts). */
const HULL_VERT = `
  uniform float uRadius; uniform float uInkPx; uniform vec2 uShift; uniform float uGrow;
  uniform float uCDpr; uniform vec2 uCRes;
  void main() {
    vec4 cc = projectionMatrix * modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    float rpx = uRadius * projectionMatrix[1][1] * 0.5 * uCRes.y / max(cc.w, 1e-3) / max(uCDpr, 1.0);
    float th = (mix(2.0, uInkPx, smoothstep(4.0, 14.0, rpx)) + uGrow) * uCDpr;
    vec4 clip = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    vec3 nv = normalize(normalMatrix * normal);
    vec2 dir = (projectionMatrix * vec4(nv, 0.0)).xy;
    dir = dir / max(length(dir), 1e-5);
    clip.xy += (dir * th + uShift * uCDpr) * 2.0 / uCRes * clip.w;
    gl_Position = clip;
  }
`;
const HULL_FRAG = `
  uniform vec3 uHull; uniform float uHullA;
  void main() { gl_FragColor = vec4(uHull, uHullA); }
`;

function hull(uniforms, color, { shift = [0, 0], alpha = 1, order = 0, ghost = false, geometry = HULL_SPHERE } = {}) {
  const u = {
    ...uniforms,
    uShift: { value: new THREE.Vector2(shift[0], shift[1]) },
    uHull: { value: new THREE.Color(color) },
    uHullA: { value: alpha },
  };
  const mesh = new THREE.Mesh(geometry, new THREE.ShaderMaterial({
    uniforms: u, vertexShader: HULL_VERT, fragmentShader: HULL_FRAG, side: THREE.BackSide,
    depthWrite: !ghost, // a ghost: drawn first (renderOrder -1), so the ink outline and the bodies print over it
  }));
  mesh.renderOrder = order;
  mesh.frustumCulled = false;
  return mesh;
}

/* The misregistered ghosts print only in the high quality tier; below it a body keeps its ink
   outline (and a planet its drop shadow). Returns the stage listener's release. */
function ghostsByTier(stage, ...ghosts) {
  return stage.onQuality((q) => { ghosts.forEach((m) => { m.visible = q.name === "high"; }); });
}

const PLANET_FRAG = `
  uniform vec3 uColor; uniform vec3 uEmph; uniform float uEmphasis; uniform float uDim; uniform float uSeed;
  varying vec3 vN; varying vec3 vView; varying vec3 vObj; varying vec3 vWorldN; varying vec3 vLv;
  varying float vRpx;
  ${COMIC_GLSL}
  void main() {
    vec3 n = normalize(vN);
    float facing = clamp(dot(n, normalize(vView)), 0.0, 1.0);
    // cel shading in two flat bands under a key light from the upper left of the frame (so every
    // body shows its terminator, whatever the camera does). The lit side is a disc of the body's
    // own size shifted toward the light by 0.64 radii: what it leaves uncovered, a crescent of
    // about 40% of the disc, is the shadow, at about 45% of the lit value.
    vec2 q = n.xy;
    vec2 sl = normalize(vec2(-0.62, 0.58));
    float dl = length(q - sl * 0.64);
    float fl = max(fwidth(dl), 1e-4);
    float lit = 1.0 - smoothstep(1.0 - fl, 1.0, dl);
    vec3 base = uColor;
    vec3 shade = base * 0.45;
    // halftone dots in the shadow, sized to the body: 3–4 dots across the crescent's widest part
    float band = 0.64 * vRpx;
    float cell = clamp(band / 3.6, 1.5, 3.4);
    float dots = cDots(gl_FragCoord.xy, 0.34, cell);
    vec3 shadow = mix(shade, base * 0.2 + vec3(0.012, 0.004, 0.03), dots);
    vec3 col = mix(shadow, base, lit);
    // a hard white glint: a flat ellipse on the lit side, no falloff (a printed shape, not a
    // specular hotspot); never smaller than about 1.5 px across on a small body
    vec2 gq = q - sl * 0.5;
    float minor = max(0.11, 0.8 / max(vRpx, 1.0));
    float major = min(minor * 2.0, 0.32);
    vec2 e = vec2(dot(gq, sl) / minor, dot(gq, vec2(-sl.y, sl.x)) / major);
    float ge = dot(e, e);
    float fg = max(fwidth(ge), 1e-4);
    float glint = 1.0 - smoothstep(1.0 - fg, 1.0, ge);
    col = mix(col, vec3(1.0), glint);
    col = mix(col, mix(col, uEmph, 0.35), uEmphasis * (1.0 - step(0.36, facing)) * 0.8);
    float g = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(col, vec3(g) * 0.45 + vec3(0.01, 0.005, 0.03), uDim * 0.72);
    gl_FragColor = vec4(col, 1.0);
  }
`;

/* A planet (the same interface as both kits' planets). */
export function createComicPlanet(stage, { color = "#9fb0bb", radius = 1, seed = 0, amber = "#e0a73a", useRim = false } = {}) {
  const group = new THREE.Group();
  const shared = withComic({ uRadius: { value: radius }, uInkPx: { value: 3.0 }, uGrow: { value: 0 } });
  const uniforms = withComic({
    uColor: { value: popColor(new THREE.Color(color)) },
    uEmph: { value: new THREE.Color(amber) },
    uEmphasis: { value: 0 },
    uDim: { value: 0 },
    uSeed: { value: seed },
    uRadius: shared.uRadius, uBRes: COMIC_U.uCRes, uBDpr: COMIC_U.uCDpr,
  });
  const body = new THREE.Mesh(SPHERE, new THREE.ShaderMaterial({ uniforms, vertexShader: BODY_VERT, fragmentShader: PLANET_FRAG }));
  group.add(body);
  const ink = hull(shared, INK.ink, { order: 0 });
  const cyan = hull(shared, INK.cyan, { shift: [1.3, -0.9], alpha: 0.9, order: -1, ghost: true });
  const mag = hull(shared, INK.magenta, { shift: [-1.3, 0.9], alpha: 0.9, order: -1, ghost: true });
  // a hard offset drop shadow in ink (down and right), so a body never melts into a sky pool of its own hue
  const drop = hull(shared, INK.ink, { shift: [2.6, -2.6], alpha: 1, order: -2, ghost: true });
  group.add(drop, cyan, mag, ink);
  const offQ = ghostsByTier(stage, cyan, mag);
  const amberColor = new THREE.Color(amber);
  const inkColor = new THREE.Color(INK.ink);
  const cyanColor = new THREE.Color(INK.cyan);
  const magColor = new THREE.Color(INK.magenta);
  const navy = new THREE.Color(INK.navy);
  let r = radius;
  let emph = 0;
  let dim = 0;
  function apply() {
    [body, ink, cyan, mag, drop].forEach((m) => m.scale.setScalar(r));
    shared.uRadius.value = r;
  }
  function hullLook() {
    const e = Math.min(1, emph);
    ink.material.uniforms.uHull.value.copy(e > 0.01 ? uniforms.uEmph.value : inkColor);
    shared.uGrow.value = e * 1.8;
    cyan.material.uniforms.uHull.value.copy(cyanColor).lerp(navy, 0.8 * dim);
    mag.material.uniforms.uHull.value.copy(magColor).lerp(navy, 0.8 * dim);
  }
  apply();
  hullLook();
  return {
    object: group,
    body,
    get radius() { return r; },
    setRadius(value) { r = value; apply(); },
    setColor(value) { if (!useRim) { popColor(new THREE.Color(value), uniforms.uColor.value); } },
    // the Universe's identity hue (its rim in the cosmos skin) is the comic planet's own colour
    setRim(c) { if (useRim) { popColor(c, uniforms.uColor.value); } },
    setEmphasis(value, c = null) {
      emph = value;
      uniforms.uEmphasis.value = value;
      if (c && c.isColor) { uniforms.uEmph.value.copy(c); } else if (c) { uniforms.uEmph.value.set(c); } else { uniforms.uEmph.value.copy(amberColor); }
      hullLook();
    },
    setDim(value) { dim = value; uniforms.uDim.value = value; hullLook(); },
    dispose() { offQ(); [body, ink, cyan, mag, drop].forEach((m) => m.material.dispose()); },
  };
}

/* The user's star: a flat pop amber-yellow disc, cel-shaded, inked, with comic burst rays. */
const SUN_FRAG = `
  uniform float uLift; uniform vec3 uRimCol; uniform float uDim; uniform float uT;
  varying vec3 vN; varying vec3 vView; varying vec3 vObj; varying vec3 vWorldN; varying vec3 vLv;
  ${COMIC_GLSL}
  void main() {
    vec3 n = normalize(vN);
    float facing = clamp(dot(n, normalize(vView)), 0.0, 1.0);
    vec2 sl = normalize(vec2(-0.62, 0.58));
    float side = dot(n.xy, sl);
    vec3 sun = ${vec3(INK.sun)};
    vec3 shade = ${vec3(INK.sunShade)};
    vec3 hot = ${vec3(INK.sunHot)};
    // flat fill; a shadow crescent away from the light in orange dots; a hot flat highlight
    float crescent = step(side, -0.32) * step(facing, 0.82);
    float tone = smoothstep(-0.32, -0.85, side);
    float dots = cDots(gl_FragCoord.xy, 0.3 + 0.6 * tone, 2.8);
    vec3 col = mix(sun, shade, crescent * max(dots, step(0.8, tone)));
    float hi = step(0.62, dot(normalize(n.xy - sl * 0.55 + 1e-4), sl)) * step(0.6, facing) * step(0.25, side);
    col = mix(col, hot, hi);
    // surface spots: a few flat flecks that drift on twos
    float fleck = step(0.74, cFbm(vObj * 3.2 + vec3(0.0, uT * 0.06, 0.0)));
    col = mix(col, mix(col, shade, 0.55), fleck * (1.0 - hi));
    col += uRimCol * (1.0 - step(0.3, facing)) * 0.55 * uLift;
    col *= 1.0 - 0.3 * uDim;
    gl_FragColor = vec4(col, 1.0);
  }
`;
const BURST_VERT = `
  uniform float uRadius;
  varying vec2 vP;
  void main() {
    vec4 mv = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    float D = length(mv.xyz);
    float rs = uRadius * D / sqrt(max(D * D - uRadius * uRadius, 1e-4));
    mv.xy += position.xy * rs * 2.3;
    vP = position.xy * 2.3;
    gl_Position = projectionMatrix * mv;
  }
`;
const BURST_FRAG = `
  uniform float uT; uniform float uLift; uniform float uDim; uniform vec3 uRimCol;
  varying vec2 vP;
  ${COMIC_GLSL}
  // a burst ray: a straight, sharp triangle from just under the disc (r 0.9) to its tip (lenLong or
  // lenShort, by turns); returns the distance inside its edges (vP units, negative outside)
  float tri(vec2 p, float n, float rot, float offs, float lenLong, float lenShort, float w0, out float isLong) {
    float k;
    float step_ = 6.2831853 / n;
    float ang = atan(p.y, p.x) + rot;
    k = floor(ang / step_ - offs + 0.5);
    float th = (k + offs) * step_ - rot;
    vec2 dir = vec2(cos(th), sin(th));
    float along = dot(p, dir);
    float across = abs(dot(p, vec2(-dir.y, dir.x)));
    isLong = 1.0 - step(0.5, abs(mod(k, 2.0)));
    float L = mix(lenShort, lenLong, isLong);
    float w = w0 * (L - along) / (L - 0.9);
    return min(w - across, L - along) * step(0.6, along);
  }
  void main() {
    float rot = uT * 0.05;
    float fw = max(fwidth(vP.x), 1e-4);
    // the outer burst: 12 rays, long and short by turns, the long ones inked
    float isLong1;
    float d1 = tri(vP, 12.0, rot, 0.0, 2.08, 1.55, 0.26, isLong1);
    // the inner burst: 12 short yellow rays between them
    float isLong2;
    float d2 = tri(vP, 12.0, rot, 0.5, 1.42, 1.42, 0.2, isLong2);
    float ink = 1.8 * uCDpr * fw;
    float in1 = smoothstep(-fw, 0.0, d1);
    float in2 = smoothstep(-fw, 0.0, d2);
    float body1 = mix(1.0, smoothstep(ink - fw, ink, d1), isLong1);
    vec3 outer = ${vec3("#ff7a2e")};
    vec3 inner = ${vec3("#ffd84a")};
    vec3 col = mix(${vec3(INK.ink)}, outer, body1);
    float a = in1;
    col = mix(col, inner, in2);
    a = max(a, in2);
    a *= step(0.985, length(vP)) * (1.0 - 0.7 * uDim) * (0.9 + 0.1 * uLift);
    col = mix(col, uRimCol, uLift * 0.25 * in2);
    gl_FragColor = vec4(col, a);
  }
`;

export function createComicSun(stage, { radius = 1, seed = 0, amber = "#e0a73a" } = {}) {
  const group = new THREE.Group();
  const clock = { value: 0 };
  const amberColor = new THREE.Color(amber);
  const uniforms = withComic({
    uT: clock, uLift: { value: 0 }, uRimCol: { value: amberColor.clone() }, uDim: { value: 0 }, uRadius: { value: radius },
    uBRes: COMIC_U.uCRes, uBDpr: COMIC_U.uCDpr,
  });
  const body = new THREE.Mesh(SPHERE, new THREE.ShaderMaterial({ uniforms, vertexShader: BODY_VERT, fragmentShader: SUN_FRAG }));
  group.add(body);
  const burst = new THREE.Mesh(QUAD, new THREE.ShaderMaterial({
    uniforms, vertexShader: BURST_VERT, fragmentShader: BURST_FRAG, transparent: true, depthWrite: false,
  }));
  burst.frustumCulled = false;
  burst.renderOrder = 1;
  group.add(burst);
  const shared = withComic({ uRadius: uniforms.uRadius, uInkPx: { value: 2.8 }, uGrow: { value: 0 } });
  const ink = hull(shared, INK.ink, { order: 0, geometry: SPHERE });
  const cyan = hull(shared, INK.cyan, { shift: [1.4, -1.0], alpha: 0.9, order: -1, ghost: true, geometry: SPHERE });
  const mag = hull(shared, INK.magenta, { shift: [-1.4, 1.0], alpha: 0.9, order: -1, ghost: true, geometry: SPHERE });
  group.add(cyan, mag, ink);
  const offQ = ghostsByTier(stage, cyan, mag);
  let raw = 0;
  const offF = stage.onFrame((dt) => { if (!stage.reducedMotion) { raw += dt; clock.value = stageTime(raw, false); } });
  let r = radius;
  function apply() {
    [body, ink, cyan, mag].forEach((m) => m.scale.setScalar(r));
    uniforms.uRadius.value = r;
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
    setEmphasis(value, color = null) {
      uniforms.uLift.value = Math.min(1, Math.max(0, value));
      if (color && color.isColor) { uniforms.uRimCol.value.copy(color); } else if (color) { uniforms.uRimCol.value.set(color); } else { uniforms.uRimCol.value.copy(amberColor); }
      shared.uGrow.value = uniforms.uLift.value * 1.4;
    },
    setDim(value) { uniforms.uDim.value = value; },
    dispose() { offF(); offQ(); [body, burst, ink, cyan, mag].forEach((m) => m.material.dispose()); },
  };
  return sun;
}

/* Space ------------------------------------------------------------------------------------
   A sky dome (the same interface as createDeepSky): deep ink navy and violet, flat posterized
   fields of magenta and cyan (big swooshes and pools) whose edges are halftone dots, and faint
   diagonal speed lines. The fields are baked once into a small map; the dots and lines are
   screen-space (the print screen stays on the page). */
export function createComicSky(stage, { seed = 8.1, resolution = 1024 } = {}) {
  const { renderer } = stage;
  const group = new THREE.Group();
  group.name = "comic-sky";
  const map = new THREE.WebGLRenderTarget(resolution, resolution / 2, {
    type: THREE.HalfFloatType, depthBuffer: false, generateMipmaps: false,
    minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, wrapS: THREE.RepeatWrapping,
  });
  const bake = new THREE.ShaderMaterial({
    uniforms: withComic({ uSeed: { value: seed } }),
    vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: `
      uniform float uSeed; varying vec2 vUv;
      ${COMIC_GLSL}
      void main() {
        float lon = (vUv.x - 0.5) * 6.2831853;
        float lat = (vUv.y - 0.5) * 3.1415927;
        vec3 d = vec3(cos(lat) * sin(lon), sin(lat), cos(lat) * cos(lon));
        vec3 p = d * 1.6 + vec3(uSeed, uSeed * 0.7, -uSeed);
        vec3 q = vec3(cFbm(p + vec3(0.0, 1.3, 2.1)), cFbm(p + vec3(5.2, 1.3, 7.7)), cFbm(p + vec3(1.7, 9.2, 3.4))) - 0.5;
        // two swooshes: great-circle bands warped by noise (magenta, and cyan beside it)
        vec3 ax1 = normalize(vec3(0.35, 1.0, 0.25));
        vec3 ax2 = normalize(vec3(-0.2, 1.0, 0.45));
        float b1 = dot(d, ax1) + q.x * 0.55 - 0.05;
        float b2 = dot(d, ax2) + q.y * 0.6 + 0.22;
        float sw1 = exp(-b1 * b1 / 0.026);
        float sw2 = exp(-b2 * b2 / 0.006);
        // pools
        float pool1 = smoothstep(0.6, 0.8, cFbm(d * 2.2 + q * 1.6 + 11.0));
        float pool2 = smoothstep(0.68, 0.86, cFbm(d * 2.6 - q * 1.4 + 23.0));
        float mag = max(sw1 * (0.6 + 0.6 * cFbm(d * 3.0 + 4.0)), pool1 * 0.8);
        float cya = max(sw2 * (0.45 + 0.6 * cFbm(d * 3.4 + 9.0)), pool2 * 0.6) * (1.0 - smoothstep(0.3, 0.6, mag));
        float lift = smoothstep(0.25, 0.85, cFbm(d * 1.2 + q + 5.0));
        gl_FragColor = vec4(clamp(mag, 0.0, 1.0), clamp(cya, 0.0, 1.0), lift, 1.0);
      }`,
    depthTest: false, depthWrite: false,
  });
  const quad = new FullScreenQuad(bake);
  const prev = renderer.getRenderTarget();
  renderer.setRenderTarget(map);
  quad.render(renderer);
  renderer.setRenderTarget(prev);
  quad.dispose();
  bake.dispose();

  const mat = new THREE.ShaderMaterial({
    uniforms: withComic({
      tSky: { value: map.texture }, uFwd: { value: new THREE.Vector3(0, 0, -1) }, uZoom: { value: 1 }, uGain: { value: 1 },
    }),
    vertexShader: `
      varying vec3 vDir;
      void main() { vDir = position; vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }`,
    fragmentShader: `
      uniform sampler2D tSky; uniform vec3 uFwd; uniform float uZoom; uniform float uGain;
      varying vec3 vDir;
      ${COMIC_GLSL}
      vec2 toUV(vec3 d) { d = normalize(d); return vec2(atan(d.x, d.z) * 0.15915494 + 0.5, asin(clamp(d.y, -1.0, 1.0)) * 0.31830989 + 0.5); }
      void main() {
        vec3 d = normalize(vDir);
        float f = max(dot(d, uFwd), 1e-3);
        d = normalize(uFwd + (d / f - uFwd) * uZoom);
        vec4 s = texture2D(tSky, toUV(d));
        vec2 frag = gl_FragCoord.xy;
        vec3 col = mix(${vec3(INK.navy)}, ${vec3(INK.violet)}, step(0.5, s.b) * 0.7 + cDots(frag, smoothstep(0.2, 0.5, s.b) * 0.5, 4.2) * (1.0 - step(0.5, s.b)) * 0.7);
        // magenta: dots at the edge, a flat deep field, a brighter flat core
        float m = s.r;
        float mField = max(step(0.5, m), cDots(frag, smoothstep(0.16, 0.5, m) * 0.9, 4.2));
        col = mix(col, ${vec3(INK.magentaDeep)}, mField);
        col = mix(col, ${vec3(INK.magenta)}, step(0.78, m) * 0.55 + cDots(frag, smoothstep(0.6, 0.78, m), 4.2) * (1.0 - step(0.78, m)) * 0.55);
        float c = s.g;
        float cField = max(step(0.5, c), cDots(frag, smoothstep(0.16, 0.5, c) * 0.9, 4.2));
        col = mix(col, ${vec3(INK.cyanDeep)}, cField);
        col = mix(col, ${vec3(INK.cyan)}, step(0.8, c) * 0.45);
        // faint diagonal speed lines (screen space, on the page)
        vec2 fp = frag / max(uCDpr, 1.0);
        float u = fp.x * 0.94 + fp.y * 0.342;
        float v = -fp.x * 0.342 + fp.y * 0.94;
        float lane = floor(v / 7.0);
        float h = cHash(vec2(lane, 3.1));
        float segL = 220.0 + 420.0 * cHash(vec2(lane, 7.7));
        float k = fract(u / segL + h * 13.0);
        float len = 0.18 + 0.3 * cHash(vec2(lane, 9.2));
        float thin = 1.0 - smoothstep(0.35, 0.95, abs(fract(v / 7.0) - 0.5) * 7.0);
        float line = step(0.9, h) * step(k, len) * thin * (k / len);
        col = mix(col, ${vec3("#8fe9ff")}, line * 0.22);
        gl_FragColor = vec4(col * mix(1.0, uGain, 0.25), 1.0);
      }`,
    side: THREE.BackSide, depthWrite: false, depthTest: false,
  });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(1000, 64, 32), mat);
  dome.frustumCulled = false;
  dome.renderOrder = -20;
  group.add(dome);

  const camLocal = new THREE.Vector3();
  const invTurn = new THREE.Quaternion();
  let lens = 0;
  const offF = stage.onFrame(() => {
    camLocal.copy(stage.camera.position).applyQuaternion(invTurn);
    dome.position.copy(camLocal);
    if (lens > 0) {
      mat.uniforms.uZoom.value = Math.tan(THREE.MathUtils.degToRad(lens) / 2) / Math.tan(THREE.MathUtils.degToRad(stage.camera.fov) / 2);
      stage.camera.getWorldDirection(mat.uniforms.uFwd.value).applyQuaternion(invTurn);
    }
  });
  return {
    object: group,
    setVolumetric() {},
    setGain(g) { mat.uniforms.uGain.value = g; },
    setCloudGain() {},
    setLens(fov) { lens = fov > 0 ? fov : 0; if (!lens) { mat.uniforms.uZoom.value = 1; } },
    setOrientation(q) { group.quaternion.copy(q); invTurn.copy(q).invert(); },
    dispose() { offF(); map.dispose(); dome.geometry.dispose(); mat.dispose(); },
  };
}

/* Load the comic stylesheet (labels as caption boxes, the hover label a speech balloon, bold
   telemetry) and mark the page. */
let styled = false;
export function ensureComicStyles() {
  if (!COMIC || styled) { return; }
  styled = true;
  document.body.classList.add("skin-comic");
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./comic.css", import.meta.url).href;
  document.head.appendChild(link);
}
