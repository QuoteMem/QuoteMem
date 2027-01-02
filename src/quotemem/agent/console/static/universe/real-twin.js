/* Parallel City on a real place.

   Fetched by real.js only for a chosen place or an explicit address: `?twin=lyon-bellecour`
   (with the real look on). The place's files come from the installed pack under
   `../__twin/<site>/` (the developer server's --twin option serves a local folder there).
   `&twinAt=<ISO time>` holds the sun at one instant;
   `&twinStats=1` shows the frame rate, draw calls and triangles in a corner.

   With the twin on (real.js and real-env.js):
   - the procedural town, the water and the far shore are not built; the plaza's own paving, quay,
     furniture, fountain and planted trees are left out: the place is the pack's;
   - the Memory web stands on the site's anchor (Place Bellecour's open gravel, east of the
     statue), the default view looks along the site's bearing (toward Fourviere), and the layout
     radius is capped (`maxPlaza`, by tightening the metres per layout unit), so a large web stays
     on the gravel;
   - the sun stands where it really stands for the site at the current date and time (the NOAA
     solar position formulae), moves with the clock, and the probe grid is baked again in the
     browser once the pack is in and when the sun has moved;
   - one exposure model lights everything (below): the realtime sun, the sky (the panorama, the
     backdrop the probe grid captures), the baked lightmaps and the photographed chunks share one
     scale, so the ground, the people, the trees, the photographs and the memory layer sit at one
     light level;
   - the camera never ends inside the photographed geometry: an occupancy grid made from the loaded
     chunks pulls it toward its target when something stands in between and lifts it off the ground;
   - the inventory's trees are grown in code (real-twin-trees.js) at their real places, sizes and
     ground heights, where the build cut the photographed trees out (the hero ring);
   - a credits panel names the data and its licence (the pack's attribution text).

   One exposure model. Light is in the scene's units, scene-referred:
   - the sun's normal irradiance I(h) and colour follow its height h (sunColour);
   - the sky's horizontal irradiance is the sky ratio (the pack's measured sky over sun normal
     irradiance, per keyframe or one value; `sky_haze` times it once the sun is up) times I, and fades
     with the dusk below 3 degrees;
   - a grey card (albedo 0.18) lying in the open receives E = I sin h + sky. One scale X sets the
     card's radiance, times the renderer's exposure, at `key` times 2^ev(h) (a bias that keeps the
     evening an evening and the night dark; the meter stops at -2 degrees); X multiplies the sun,
     the sky and every lightmap, so the memory layer (drawn in display units) and the tone curve stay
     as they are;
   - the panorama's light and the backdrop are set to that sky (their own irradiance is measured
     once, the panorama's sun disc taken out), so the probe grid, which captures the backdrop, lights
     people with the same sky the lightmaps hold; by day (from 13 to 24 degrees of sun) a computed
     clear sky replaces the photographed sunset, its colour, haze and light following the sun's height
     (daySky, skyPanorama, createDaySky);
   - the lightmaps hold irradiance over the sun's normal irradiance for their keyframe's sun; each
     is scaled by its sky and sun-bounce light now over its keyframe's (lightmapBlend), and up to
     three are blended by the sun's direction (keyframeWeights);
   - a photographed chunk (unlit) is delit by its capture's light and lit by ours, per normal: the
     photograph's value times the albedo scale (the build's calibration: a sunlit horizontal surface
     at capture reads albedo / scale) times our irradiance over the capture's on that normal (the
     sun, the sky on what faces up and the plaza's bounce on what faces sideways and down; our sun
     scaled by `sun_share`, since the photographs receive no shadows of ours), lifted at most `max_lift`
     times (a facade in shade at capture comes out about four times its photograph, as the build
     measured on the plaza's facades);
   - sun shadow masks (and tree shadow masks) darken the sun on the lightmapped ground where the
     realtime cascades do not reach (the darker of the two wins), faded out as the real sun moves away
     from the masks' keyframes (fully held within 10 degrees, gone past 30): at every other hour, and for
     what has no mask, the still shadow maps hold the sun: everything that stands drawn once from it,
     again when it has moved (real-twin-shade.js);
   - the exposure follows what the camera sees, part of the way and past a wide band (real-twin-meter.js,
     meterAnchor): a front in shade can be read and a sunlit stone keeps its drawing, the hour's own
     view stays as it is; and the evening sky past 80 degrees from the sunset is the twin's own gradient.

   What a pack holds and how the kinds of its chunks are drawn: agent/places/archive.py. */

import * as THREE from "./three.js";
import { GLTFLoader } from "./three-gltf-loader.js";
import { siteFrame } from "./place-frame.js";
import { bicycleParking } from "./real-bikes.js";
import { hashString } from "./real-veg-grow.js";
import { CROWNS, crownFor } from "./real-twin-crown.js";
import { createTwinTrees } from "./real-twin-trees.js";
import { t as say, getLang, onLang } from "./i18n.js";
import { HEAD, STEP, STREET_VIEW, steep, surfaces } from "./real-solid.js";
import { CELL } from "./real-map.js";
import { PARTS, partOf, grainTexture } from "./real-twin-parts.js";
import { createStillShade, QM_STILL_GLSL } from "./real-twin-shade.js";
import { surveyed, roofsOver, turnOut, windowsOf, dressLow } from "./real-twin-walls.js";
import { createGrower, finish, fitBitmap } from "./real-grow.js";
import { createMeter } from "./real-twin-meter.js";
import { createWays } from "./real-way.js";
import { createWayFronts } from "./real-way-fronts.js";
import { createHalls } from "./real-hall.js";
import { PLACE_WAYS, PLACE_FRONTS, PLACE_HALLS } from "./real-places.js";
import { LYON_STREETS } from "./real-roads-lyon.js";

const RAD = Math.PI / 180;

/* Sites: where the web stands, what the default view looks at, how far the web may spread */
export const SITES = Object.freeze({
  "lyon-bellecour": Object.freeze({
    name: "lyon-bellecour",
    place: "Lyon",
    lat: 45.7578, lon: 4.8327,  // the anchor: Place Bellecour's gravel, about 55 m east of the statue
    bearing: 300,               // the default view's bearing (deg from true north): toward Fourviere
    zone: "Europe/Paris",
    maxPlaza: 85,               // m: the layout radius cap (the open gravel is about 300 by 200 m)
    limits: Object.freeze([-200, -115, 170, 145]),
    ways: PLACE_WAYS["lyon-bellecour"],
    fronts: PLACE_FRONTS["lyon-bellecour"],
    halls: PLACE_HALLS["lyon-bellecour"],
    streets: LYON_STREETS,      // where the traffic drives
    // m over the square, for the area map: the rivers lie lower than `water`; lower than `sunk` the
    // ring's ground is let down out of sight, where the photographed blocks bring their own
    levels: Object.freeze({ water: -4.4, sunk: -12 }),
    source: { en: "Métropole de Lyon and IGN, 2018 to 2026", zh: "大里昂都会区和 IGN，2018 至 2026 年" },
  }),
});

/* twinOf(search) → { site, at, stats } or null: the twin a page address asks for (`?twin=<site>`,
   `&twinAt=<ISO time>` to hold the sun at one instant, `&twinStats=1` for the frame counter); an
   unknown site is no twin. */
export function twinOf(search) {
  let params;
  try { params = new URLSearchParams(typeof search === "string" ? search : ""); } catch (e) { return null; }
  const name = params.get("twin");
  if (!name || !Object.prototype.hasOwnProperty.call(SITES, name)) { return null; }
  const raw = params.get("twinAt");
  const ms = raw ? Date.parse(raw) : NaN;
  return { site: SITES[name], at: Number.isFinite(ms) ? ms : null, stats: params.get("twinStats") === "1" };
}

// Hold noon and evening near the equinox so even a high-latitude square
// has both. Solar noon follows longitude and the equation of time.
// The zone supplies the civil clock in credits, never the sun direction.
export function localSun(site, light) {
  if (light === "now") { return null; }
  const year = new Date().getUTCFullYear();
  const at = (month, hours) => {
    const mean = Date.UTC(year, month, 20, 12) - site.lon * 240000;
    const noon = mean - solarPosition(mean, site.lat, site.lon).eqTime * 60000;
    return Math.round(noon + hours * 3600000);
  };
  if (light !== "morning") {
    const ms = at(2, { noon: 0, sunset: 5.5, dusk: 6.25 }[light]);
    // Near the poles the sun can still be visible a quarter hour after six.
    return light === "dusk" && solarPosition(ms, site.lat, site.lon).elevation >= 0 ? at(2, 7.5) : ms;
  }
  // If equinox light falls along the street, try a summer or winter
  // morning. Choose a real instant, never rotate the sun off its path.
  let best = at(2, site.maxPlaza < 15 ? -3 : -3.5);
  const side = (sun) => Math.abs(Math.sin((sun.azimuth - site.bearing) * RAD));
  let score = side(solarPosition(best, site.lat, site.lon));
  const north = site.lat >= 0;
  const ceiling = Math.min(38, 88 - Math.abs(site.lat)); // below equinox noon even at high latitudes
  for (const ms of [at(north ? 5 : 11, -5), at(north ? 11 : 5, -2.25)]) {
    const sun = solarPosition(ms, site.lat, site.lon);
    if (sun.elevation >= 20 && sun.elevation <= ceiling && side(sun) > score + 0.10) {
      best = ms; score = side(sun);
    }
  }
  return best;
}

/* capScale(M, reach, maxPlaza) → { M, plazaR }: the layout's metres per unit tightened so the plaza
   radius (max(16, reach / M + 6) metres, as real.js) stays within maxPlaza. */
export function capScale(M, reach, maxPlaza) {
  const m = Math.max(M, reach / Math.max(1, maxPlaza - 6));
  return { M: m, plazaR: Math.min(maxPlaza, Math.max(16, reach / m + 6)) };
}

/* The sun ---- */
const mod = (a, n) => ((a % n) + n) % n;
/* solarPosition(ms, lat, lon) → { azimuth, elevation, trueElevation, declination, eqTime }: the
   NOAA solar position formulae (the Global Monitoring Laboratory's solar calculator; after Meeus),
   for a UTC instant in milliseconds and a place in degrees. Azimuth in degrees clockwise from true
   north, elevation in degrees above the horizon with the atmospheric refraction added (trueElevation
   without it), the equation of time in minutes. Good to about a hundredth of a degree in this
   century, far finer than a shadow needs. */
export function solarPosition(ms, lat, lon) {
  const jd = ms / 86400000 + 2440587.5;
  const T = (jd - 2451545) / 36525; // Julian centuries since J2000.0
  const L0 = mod(280.46646 + T * (36000.76983 + T * 0.0003032), 360);
  const M = 357.52911 + T * (35999.05029 - 0.0001537 * T);
  const e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T);
  const Mr = M * RAD;
  const C = Math.sin(Mr) * (1.914602 - T * (0.004817 + 0.000014 * T)) + Math.sin(2 * Mr) * (0.019993 - 0.000101 * T) + Math.sin(3 * Mr) * 0.000289;
  const omega = (125.04 - 1934.136 * T) * RAD;
  const lambda = (L0 + C - 0.00569 - 0.00478 * Math.sin(omega)) * RAD; // apparent longitude
  const eps0 = 23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60;
  const eps = (eps0 + 0.00256 * Math.cos(omega)) * RAD; // corrected obliquity
  const decl = Math.asin(Math.sin(eps) * Math.sin(lambda));
  const y = Math.tan(eps / 2) ** 2;
  const L0r = L0 * RAD;
  const eqTime = 4 / RAD * (y * Math.sin(2 * L0r) - 2 * e * Math.sin(Mr) + 4 * e * y * Math.sin(Mr) * Math.cos(2 * L0r)
    - 0.5 * y * y * Math.sin(4 * L0r) - 1.25 * e * e * Math.sin(2 * Mr));
  const tst = mod(mod(ms, 86400000) / 60000 + eqTime + 4 * lon, 1440); // true solar time, minutes
  const ha = (tst / 4 < 0 ? tst / 4 + 180 : tst / 4 - 180) * RAD;  // hour angle
  const phi = lat * RAD;
  const cosZ = Math.max(-1, Math.min(1, Math.sin(phi) * Math.sin(decl) + Math.cos(phi) * Math.cos(decl) * Math.cos(ha)));
  const zen = Math.acos(cosZ);
  let azimuth;
  const den = Math.cos(phi) * Math.sin(zen);
  if (Math.abs(den) > 1e-9) {
    const a = Math.acos(Math.max(-1, Math.min(1, (Math.sin(phi) * Math.cos(zen) - Math.sin(decl)) / den))) / RAD;
    azimuth = ha > 0 ? mod(a + 180, 360) : mod(540 - a, 360);
  } else {
    azimuth = lat > 0 ? 180 : 0;
  }
  const el = 90 - zen / RAD;
  let refr = 0;
  if (el <= 85) {
    const te = Math.tan(el * RAD);
    if (el > 5) { refr = 58.1 / te - 0.07 / te ** 3 + 0.000086 / te ** 5; } else if (el > -0.575) { refr = 1735 + el * (-518.2 + el * (103.4 + el * (-12.79 + el * 0.711))); } else { refr = -20.772 / te; }
    refr /= 3600;
  }
  return { azimuth, elevation: el + refr, trueElevation: el, declination: decl / RAD, eqTime };
}

const smooth = (a, b, x) => { const k = Math.max(0, Math.min(1, (x - a) / (b - a))); return k * k * (3 - 2 * k); };
/* sunColour(elevation) → { color: [r, g, b], intensity, sky }: the sun's colour and normal
   irradiance (before the exposure) for a sun this high (deg): warm near the horizon, whiter and a
   little stronger high up, gone below it; sky: the sky light's share left in the dusk (1 by day; a town's own
   light keeps a night from going black). */
export function sunColour(elevation) {
  const high = smooth(4, 40, elevation);
  const color = [1.0, 0.69 + 0.27 * high, 0.44 + 0.46 * high];
  const intensity = 2.7 * (1 + 0.25 * high) * smooth(-1, 3, elevation);
  const sky = 0.30 + 0.70 * smooth(-9, 2, elevation);
  return { color, intensity, sky };
}

/* The exposure ---- */
const finite = Number.isFinite;
const num = (x, lo = -Infinity, hi = Infinity) => (finite(x) && x > lo && x < hi ? x : null);
/* readExposure(doc, keys) → the exposure settings: the pack's `exposure` (places/archive.py; version 2
   writes the capture sun under `photomesh.capture_sun`, the capture's horizontal irradiance as
   `photomesh.E_horizontal_at_capture` and the photograph's albedo scale as `ground.albedo_scale_k`),
   the keyframes' own sky ratios, and these defaults: the sky ratio measured in the first bake (0.079
   at 12 degrees), a grey card of 0.18 shown at 0.18, the evening bias below, the first build's
   photograph calibration (0.782), the capture sun fitted to the photograph's own shadows (155 degrees,
   56.5 up: a summer late morning), its sky ratio 0.079 and the plaza's bounce albedo 0.29. */
/* the open sky gives more than the bake's very clean one: about 14% of the sun's normal irradiance on flat ground on a
   clear day, with a low sun as with a high one (the ASHRAE clear-sky model; the bake's has 8%) */
export const SKY_HAZE = Object.freeze([[0, 1.9], [12, 1.8], [35, 1.9], [90, 2.0]]);
export const EV_BIAS = Object.freeze([[-6, -1.9], [0, -0.95], [4, -0.6], [12, -0.32], [35, 0.36], [90, 0.5]]);
export function readExposure(doc, keys = []) {
  const obj = (x) => (x && typeof x === "object" && !Array.isArray(x) ? x : {});
  const e = obj(doc && doc.exposure);
  const p = obj(e.photo); const pm = obj(e.photomesh); const cap = obj(pm.capture_sun); const ground = obj(e.ground);
  const capEl = num(p.capture_sun_elevation_deg, 0, 90.0001) ?? num(cap.elevation_deg, 0, 90.0001) ?? 56.5;
  const capEh = num(pm.E_horizontal_at_capture, 0, 10);
  const ratios = keys.filter((k) => k && finite(k.elevation) && num(k.skyRatio, 0) !== null)
    .map((k) => [k.elevation, k.skyRatio]).sort((a, b) => a[0] - b[0]);
  const table = (rows, own) => (Array.isArray(rows) && rows.length && rows.every((r) => Array.isArray(r) && r.length === 2 && r.every(finite))
    ? rows.map((r) => [r[0], r[1]]).sort((a, b) => a[0] - b[0]) : own.map((r) => r.slice()));
  return {
    skyRatio: num(e.sky_horizontal_over_sun_normal, 0, 10) ?? (ratios.length ? ratios[0][1] : 0.079),
    skyRatios: ratios,
    skyHaze: table(e.sky_haze, SKY_HAZE),
    greyCard: num(e.grey_card, 0, 1) ?? 0.18,
    key: num(e.key, 0, 10) ?? 0.18,
    evBias: table(e.ev_bias, EV_BIAS),
    meterFloor: num(e.meter_floor_deg, -90, 90) ?? -2,
    lmBounce: num(e.lightmap_sun_bounce, -1e-9, 10) ?? 0.15,
    photo: {
      albedoScale: num(p.albedo_scale, 0, 10) ?? num(ground.albedo_scale_k, 0, 10) ?? 0.782,
      captureAzimuth: num(p.capture_sun_azimuth_deg, -360, 720) ?? num(cap.azimuth_deg, -360, 720) ?? 155,
      captureElevation: capEl,
      captureSky: num(p.capture_sky_ratio, 0, 10) ?? (capEh !== null ? Math.max(0, capEh - Math.sin(capEl * RAD)) : 0.079),
      groundAlbedo: num(p.bounce_albedo, 0, 1) ?? 0.29,
      sunShare: num(p.sun_share, -1e-9, 1.0001) ?? 0.6,
      maxLift: num(p.max_lift, 0, 100) ?? 6,
    },
  };
}
// a piecewise-linear table [[x, y], ...] at x, held flat beyond its ends
function lerpTable(rows, x) {
  if (!rows.length) { return null; }
  if (x <= rows[0][0]) { return rows[0][1]; }
  for (let i = 1; i < rows.length; i++) {
    if (x <= rows[i][0]) { const [x0, y0] = rows[i - 1]; const [x1, y1] = rows[i]; return x1 === x0 ? y1 : y0 + ((y1 - y0) * (x - x0)) / (x1 - x0); }
  }
  return rows[rows.length - 1][1];
}
/* skyRatioAt(elevation, ex) → the bake's sky: its horizontal irradiance over the sun's normal
   irradiance for a sun this high: between the keyframes' measured ratios, else the one ratio. */
export function skyRatioAt(elevation, ex) {
  const r = lerpTable(ex.skyRatios || [], elevation);
  return r === null ? ex.skyRatio : r;
}
// the sky that lights the scene: the bake's, with the day's own haze (SKY_HAZE)
const openSky = (elevation, ex) => skyRatioAt(elevation, ex) * (lerpTable(ex.skyHaze || [], elevation) ?? 1);
/* the light on the ground, before the exposure: the sun's normal irradiance, the sky's horizontal
   irradiance, the grey card's irradiance (flat, in the open) */
function lightOf(elevation, ex) {
  const s = sunColour(elevation);
  const dusk = 3; // below this the sky ratio no longer holds: the sky fades with the dusk
  const sky = elevation >= dusk ? openSky(elevation, ex) * s.intensity
    : openSky(dusk, ex) * sunColour(dusk).intensity * (s.sky / sunColour(dusk).sky);
  return { s, sun: s.intensity, sky, card: s.intensity * Math.max(0, Math.sin(elevation * RAD)) + sky };
}
/* exposureAt(elevation, ex, toneExposure) → { X, ev, intensity, color, sky, card, skyRatio }: the
   light for a sun this high in the scene's units (module comment): the sun's normal irradiance and
   colour, the sky's horizontal irradiance and the open grey card's irradiance, all times the one
   scale X. toneExposure: the renderer's exposure (the card's display level counts it). */
export function exposureAt(elevation, ex, toneExposure = 1) {
  const now = lightOf(elevation, ex);
  const meter = lightOf(Math.max(elevation, ex.meterFloor), ex);
  const ev = lerpTable(ex.evBias, elevation) ?? 0;
  const X = (Math.PI * ex.key * 2 ** ev) / (ex.greyCard * Math.max(1e-6, meter.card) * toneExposure);
  return {
    X, ev, intensity: now.sun * X, color: now.s.color.slice(), sky: now.sky * X, card: now.card * X,
    skyRatio: openSky(Math.max(elevation, 3), ex),
  };
}

/* Keyframes ---- */
const unit = (az, el) => { const a = az * RAD; const h = el * RAD; return [Math.sin(a) * Math.cos(h), Math.sin(h), Math.cos(a) * Math.cos(h)]; };
const angle = (u, v) => Math.acos(Math.max(-1, Math.min(1, u[0] * v[0] + u[1] * v[1] + u[2] * v[2]))) / RAD;
/* keyframeWeights(keys, azimuth, elevation, n = 3) → { weights: [{ i, w }], nearest }: the blend of
   the keyframes ([{ azimuth, elevation }], degrees) nearest the sun's direction: at most n, by
   inverse square angle, summing to 1; a keyframe at the sun's own direction takes it all. A
   keyframe without a direction counts only when it is alone. nearest: the angle to the nearest
   (degrees; 0 for a lone keyframe without a direction). */
export function keyframeWeights(keys, azimuth, elevation, n = 3) {
  const list = Array.isArray(keys) ? keys : [];
  if (list.length === 1 && !(finite(list[0].azimuth) && finite(list[0].elevation))) { return { weights: [{ i: 0, w: 1 }], nearest: 0 }; }
  const sun = unit(azimuth, elevation);
  const near = list.map((k, i) => (k && finite(k.azimuth) && finite(k.elevation) ? { i, a: angle(sun, unit(k.azimuth, k.elevation)) } : null))
    .filter(Boolean).sort((p, q) => p.a - q.a || p.i - q.i).slice(0, Math.max(1, n));
  if (!near.length) { return { weights: [], nearest: Infinity }; }
  if (near[0].a < 1e-4) { return { weights: [{ i: near[0].i, w: 1 }], nearest: near[0].a }; }
  const inv = near.map((p) => 1 / (p.a * p.a));
  const sum = inv.reduce((a, b) => a + b, 0);
  return { weights: near.map((p, j) => ({ i: p.i, w: inv[j] / sum })), nearest: near[0].a };
}
/* lightmapBlend(keys, azimuth, elevation, light, ex) → { slots: [{ i, w, gain }], fade }: what the
   lit chunks' shader takes from the keyframes for this sun (light: exposureAt's): each slot's
   weight, its lightmap's gain and how strongly its shadow masks hold (fully within 10 degrees of
   the nearest keyframe's sun, not at all past 30). A lightmap holds the sky's light (its sky
   ratio) and the sun's bounce (about `lmBounce` of the sun on flat ground, sin h_k); its gain is
   the same mix now over the keyframe's, so at dusk and at night the sky part stays and the bounce
   goes. */
export function lightmapBlend(keys, azimuth, elevation, light, ex) {
  const { weights, nearest } = keyframeWeights(keys, azimuth, elevation);
  const b = ex.lmBounce;
  const now = light.sky + b * light.intensity * Math.max(0, Math.sin(elevation * RAD));
  const slots = weights.map(({ i, w }) => {
    const k = keys[i];
    if (!finite(k.elevation)) { return { i, w, gain: light.intensity }; }
    const r = num(k.skyRatio, 0) ?? skyRatioAt(k.elevation, ex);
    return { i, w, gain: now / Math.max(1e-6, r + b * Math.max(0, Math.sin(k.elevation * RAD))) };
  });
  return { slots, fade: 1 - smooth(10, 30, nearest) };
}

/* the same for a chunk's own light maps ({ key, lightmap, shadow, tree }), without those that did not load (`gone`: their
   files): the nearest of the others take their share. No light map left: no slots, and the sun and the sky light the chunk
   plainly; a mask that did not load: fade 0, and the still maps shade it */
export const maskKey = (m) => [m.shadow, m.tree].filter(Boolean).map((r) => r.file).join("+");
export function lightLeft(maps, keyframes, gone, azimuth, elevation, light, ex) {
  const at = maps.map((_, i) => i).filter((i) => !gone.has(maps[i].lightmap.file));
  if (!at.length) { return { slots: [], fade: 0 }; }
  const b = lightmapBlend(at.map((i) => keyframes[maps[i].key]), azimuth, elevation, light, ex);
  const slots = b.slots.map((s) => ({ ...s, i: at[s.i] }));
  return { slots, fade: slots.some(({ i }) => gone.has(maskKey(maps[i]))) ? 0 : b.fade };
}

/* Frames ---- */
// siteFrame(site, pack): the pack's frame placed in the plaza's own frame (place-frame.js, shared with
// the place models and the place menu, which need it without the scene)
export { siteFrame };

/* The pack ---- */
/* readPack(doc, siteName) → the pack (checked, with its defaults) or throws: what the console reads
   of the build's pack.json, version 1 or 2 (places/archive.py). */
const KINDS = new Set(["ground", "ortho", "hero", "facade", "statue", "ring", "backdrop", "skyline", "far", "rise", "column"]);
const SAFE_FILE = /^(?!\/)(?!.*\.\.)[A-Za-z0-9._/-]+$/;
export function readPack(doc, siteName) {
  if (!doc || typeof doc.version !== "string" || !/^[12](?:$|[-.])/.test(doc.version)) { throw new Error("not a version 1 or 2 twin pack"); }
  if (siteName && doc.name !== siteName) { throw new Error(`the pack is for ${doc.name}, not ${siteName}`); }
  const f = doc.frame || {};
  if (!finite(f.lon0) || !finite(f.lat0)) { throw new Error("the pack has no origin"); }
  const file = (x) => { if (typeof x !== "string" || !SAFE_FILE.test(x)) { throw new Error(`bad file name ${x}`); } return x; };
  // a file named with a note after it (version 1 writes "tex/x.webp (also ...)"): its first word
  const lead = (x) => (typeof x === "string" ? x.trim().split(/\s+/)[0] : x);
  const sums = new Map();
  for (const e of Array.isArray(doc.files) ? doc.files : []) { if (e && typeof e.path === "string" && typeof e.sha256 === "string") { sums.set(e.path, e.sha256); } }
  const ref = (x) => (x ? { file: file(lead(x)), sha256: sums.get(lead(x)) || null } : null);
  const range = (x) => (finite(x) && x > 0 ? x : 1);
  const keyframes = (Array.isArray(doc.keyframes) ? doc.keyframes : []).map((k, i) => {
    if (!k || typeof k !== "object") { throw new Error(`keyframe ${i} is not an object`); }
    const maps = {};
    for (const [name, m] of Object.entries(k.maps && typeof k.maps === "object" ? k.maps : {})) {
      if (!m || typeof m !== "object") { continue; }
      maps[file(name)] = { lightmap: ref(m.lightmap), shadow: ref(m.shadow_mask), tree: ref(m.tree_shadow_mask), range: range(m.rgbm_range ?? k.rgbm_range) };
    }
    // covers: chunk files (version 1 writes one with a note after it); prose (version 2: "every ground
    // chunk, ...") names none and keeps the default
    const named = (Array.isArray(k.covers) ? k.covers : typeof k.covers === "string" ? [k.covers] : []).map(lead).filter((c) => /\.(?:glb|gltf)$/i.test(c)).map(file);
    const covers = named.length ? named : null;
    return {
      id: typeof k.id === "string" ? k.id : `k${i}`,
      azimuth: num(k.sun_azimuth_deg), elevation: num(k.sun_elevation_deg, -90.0001, 90.0001),
      lightmap: ref(k.lightmap), shadow: ref(k.shadow_mask), tree: ref(k.tree_shadow_mask), range: range(k.rgbm_range),
      skyRatio: num(k.sky_horizontal_over_sun_normal, 0, 10), covers, maps,
    };
  });
  const chunks = (Array.isArray(doc.chunks) ? doc.chunks : []).map((c) => {
    if (!KINDS.has(c.kind)) { throw new Error(`chunk ${c.file}: unknown kind ${c.kind}`); }
    return { file: file(c.file), role: c.kind, bytes: finite(c.bytes) ? c.bytes : 0, sha256: sums.get(c.file) || null };
  });
  const a = f.web_anchor;
  const hero = doc.rings && doc.rings.hero;
  const trees = doc.trees && typeof doc.trees === "object" ? doc.trees.file : doc.trees;
  const d = doc.detail && typeof doc.detail === "object" ? doc.detail : null;
  const box4 = (b) => (Array.isArray(b) && b.length === 4 && b.every(finite) ? b.slice() : null);
  const heroBox = box4(hero);
  const wbox = box4(d && d.weight_box) || heroBox;
  const dTex = d && d.gravel_texture ? ref(d.gravel_texture) : null; const dWeight = d && d.gravel_weight ? ref(d.gravel_weight) : null;
  const tiles = d && Array.isArray(d.gravel_layers_m) && d.gravel_layers_m.length === 3 && d.gravel_layers_m.every((m) => finite(m) && m > 0) ? d.gravel_layers_m.map(Number) : null;
  const detail = dTex && dWeight && wbox ? { texture: dTex, weight: dWeight, tile: num(d.gravel_texture_tile_m, 0) ?? 2, tiles, box: wbox } : null;
  return {
    site: doc.name, version: Number(doc.version[0]), origin: { lon: f.lon0, lat: f.lat0 }, north_deg: finite(f.north_deg) ? f.north_deg : 0,
    anchor: a && finite(a.e) && finite(a.n) ? { e: a.e, n: a.n } : null,
    chunks, keyframes, exposure: readExposure(doc, keyframes), detail, trees: trees ? file(trees) : null,
    things: doc.things && typeof doc.things.doc === "string" ? file(doc.things.doc) : null, sums, // (its furniture: real-twin-things.js)
    treesWithin: box4(doc.trees && doc.trees.box) || heroBox,
    attribution: doc.attribution ? file(doc.attribution) : null,
  };
}

/* mapsFor(pack, chunk) → [{ key, lightmap, shadow, tree, range }]: the keyframes' maps for a chunk:
   its own (a keyframe's `maps`), else the keyframe's top-level maps when it covers the chunk (by
   default the ground and ortho chunks); keyframes with none for it are left out. */
export function mapsFor(pack, chunk) {
  const out = [];
  pack.keyframes.forEach((k, key) => {
    const own = k.maps[chunk.file];
    if (own && own.lightmap) { out.push({ key, lightmap: own.lightmap, shadow: own.shadow, tree: own.tree, range: own.range }); return; }
    const covered = k.covers ? k.covers.includes(chunk.file) : chunk.role === "ground" || chunk.role === "ortho";
    if (covered && k.lightmap) { out.push({ key, lightmap: k.lightmap, shadow: k.shadow, tree: k.tree, range: k.range }); }
  });
  return out;
}

/* readAttribution(markdown) → { short, fr, en }: the build's ATTRIBUTION.md, its first section's two
   paragraphs (the producers and the licence in French, then in English), each on one line without
   the Markdown emphasis; short: the English paragraph's first sentence. */
export function readAttribution(md) {
  const text = String(md || "").replace(/\r/g, "");
  const parts = text.split(/^## .*$/m);
  const first = parts.length > 1 ? parts[1] : text;
  const paras = first.split(/\n[ \t]*\n/)
    .map((p) => p.split("\n").map((l) => l.trim()).filter(Boolean).join(" ").replace(/\*\*/g, "").trim())
    .filter((p) => p && !p.startsWith("#"));
  const fr = paras[0] || ""; const en = paras[1] || "";
  return { short: en.split(/(?<=\.)\s/)[0] || "", fr, en };
}

/* treesIn(list, box) → the trees to grow: those with a place, inside box ([e0, e1, n0, n1], the ring
   whose photographed trees the build cut out; null: all) */
export function treesIn(list, box) {
  return (Array.isArray(list) ? list : []).filter((t) => t && finite(t.e) && finite(t.n)
    && (!box || (t.e >= box[0] && t.e <= box[1] && t.n >= box[2] && t.n <= box[3])));
}


/* The camera's room ---- */
/* makeGrid(x0, x1, z0, z1, cell) → an occupancy grid over the frame's x (east) and z (south),
   metres: per cell the highest point of anything standing there (`top`) and of the walkable ground
   (`floor`); -Infinity where nothing is. */
export function makeGrid(x0, x1, z0, z1, cell) {
  const nx = Math.max(1, Math.ceil((x1 - x0) / cell)); const nz = Math.max(1, Math.ceil((z1 - z0) / cell));
  return { x0, z0, cell, nx, nz, top: new Float32Array(nx * nz).fill(-Infinity), floor: new Float32Array(nx * nz).fill(-Infinity) };
}
/* gridAdd(grid, layer, ax, ay, az, bx, by, bz, cx, cy, cz): a triangle raises the cells its box
   covers in `layer` ("top" or "floor") to its highest point (a conservative cover) */
export function gridAdd(g, layer, ax, ay, az, bx, by, bz, cx, cy, cz) {
  const arr = g[layer];
  const i0 = Math.max(0, Math.floor((Math.min(ax, bx, cx) - g.x0) / g.cell)); const i1 = Math.min(g.nx - 1, Math.floor((Math.max(ax, bx, cx) - g.x0) / g.cell));
  const j0 = Math.max(0, Math.floor((Math.min(az, bz, cz) - g.z0) / g.cell)); const j1 = Math.min(g.nz - 1, Math.floor((Math.max(az, bz, cz) - g.z0) / g.cell));
  const y = Math.max(ay, by, cy);
  for (let j = j0; j <= j1; j++) { for (let i = i0; i <= i1; i++) { const k = j * g.nx + i; if (y > arr[k]) { arr[k] = y; } } }
}
/* gridAt(grid, layer, x, z) → the layer's height at a point (-Infinity outside or where empty) */
export function gridAt(g, layer, x, z) {
  const i = Math.floor((x - g.x0) / g.cell); const j = Math.floor((z - g.z0) / g.cell);
  if (i < 0 || j < 0 || i >= g.nx || j >= g.nz) { return -Infinity; }
  return g[layer][j * g.nx + i];
}
// A rotated façade can have a bounding box as wide as the whole street.
// Keep cells intersecting the triangle in plan, including thin vertical walls.
export function markSolid(g, a, b, c) {
  const lo = (v, origin) => Math.max(0, Math.floor((v - origin) / g.cell));
  const i0 = lo(Math.min(a.x, b.x, c.x), g.x0), j0 = lo(Math.min(a.z, b.z, c.z), g.z0);
  const i1 = Math.min(g.nx - 1, lo(Math.max(a.x, b.x, c.x), g.x0));
  const j1 = Math.min(g.nz - 1, lo(Math.max(a.z, b.z, c.z), g.z0));
  const y = Math.max(a.y, b.y, c.y);
  const outside = (p, q, r, x, z) => {
    const dx = q.x - p.x, dz = q.z - p.z;
    const side = dx * (r.z - p.z) - dz * (r.x - p.x);
    const d = dx * (z - p.z) - dz * (x - p.x);
    const pad = (Math.abs(dx) + Math.abs(dz)) * g.cell / 2;
    return d < Math.min(0, side) - pad || d > Math.max(0, side) + pad;
  };
  for (let j = j0; j <= j1; j++) {
    const z = g.z0 + (j + 0.5) * g.cell;
    for (let i = i0; i <= i1; i++) {
      const k = j * g.nx + i;
      if (g.top[k] >= y) { continue; }
      const x = g.x0 + (i + 0.5) * g.cell;
      if (!outside(a, b, c, x, z) && !outside(b, c, a, x, z) && !outside(c, a, b, x, z)) { g.top[k] = y; }
    }
  }
}

/* gridDrape(grid, layer, a, b, c): a triangle lies over the cells whose middle it covers, at its own
   height there (a plan of roofs and streets, where a wall seen from above is nothing) */
export function gridDrape(g, layer, a, b, c) {
  const d = (b.x - a.x) * (c.z - a.z) - (b.z - a.z) * (c.x - a.x);
  if (Math.abs(d) < 1e-9) { return; }
  const arr = g[layer], first = (v, origin) => Math.max(0, Math.ceil((v - origin) / g.cell - 0.5));
  const last = (v, origin, n) => Math.min(n - 1, Math.floor((v - origin) / g.cell - 0.5));
  const i0 = first(Math.min(a.x, b.x, c.x), g.x0), i1 = last(Math.max(a.x, b.x, c.x), g.x0, g.nx);
  const j0 = first(Math.min(a.z, b.z, c.z), g.z0), j1 = last(Math.max(a.z, b.z, c.z), g.z0, g.nz);
  for (let j = j0; j <= j1; j++) {
    const dz = g.z0 + (j + 0.5) * g.cell - a.z;
    for (let i = i0; i <= i1; i++) {
      const dx = g.x0 + (i + 0.5) * g.cell - a.x;
      const u = (dx * (c.z - a.z) - dz * (c.x - a.x)) / d, v = (dz * (b.x - a.x) - dx * (b.z - a.z)) / d;
      if (u < -1e-6 || v < -1e-6 || u + v > 1 + 1e-6) { continue; }
      const y = a.y + u * (b.y - a.y) + v * (c.y - a.y), k = j * g.nx + i;
      if (y > arr[k]) { arr[k] = y; }
    }
  }
}
/* cityCells(grid, levels, [x0, z0, x1, z1]) → the kind of each cell of a draped city (CELL): a house or
   a tall thing, a river, a street; on the square, inside the box, also what stands low */
export function cityCells(g, { water, sunk }, [x0, z0, x1, z1]) {
  const cells = new Uint8Array(g.nx * g.nz);
  for (let k = 0; k < cells.length; k++) {
    const own = g.floor[k] > sunk, level = own ? g.floor[k] : 0;
    const y = own ? Math.max(g.top[k], level) : g.top[k];
    const x = g.x0 + (k % g.nx + 0.5) * g.cell, z = g.z0 + (Math.floor(k / g.nx) + 0.5) * g.cell;
    cells[k] = y === -Infinity ? (g.floor[k] === -Infinity ? CELL.NOTHING : CELL.ASPHALT) // no ground, a gap between two models
      : y < water ? CELL.WET : y - level > 2.5 ? CELL.BUILT
        : y - level > 0.04 && x > x0 && x < x1 && z > z0 && z < z1 ? CELL.LOW : CELL.ASPHALT;
  }
  return cells;
}

// The paving has continuous UV0 across each square ring. The grass and
// asphalt borders are the painted kerbs, water is never a standing place.
function markEdges(g, mesh) {
  const image = mesh.material.map?.image;
  if (!image) { return; }
  const geometry = mesh.geometry;
  geometry.computeBoundingBox();
  // The outside ring extends beyond the data with clamped edge texels.
  const half = Math.min(geometry.boundingBox.max.x, g.nx * g.cell / 2);
  const n = Math.round(2 * half / g.cell);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = n;
  const ctx = canvas.getContext("2d");
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, 0, 0, n, n);
  const pixels = ctx.getImageData(0, 0, n, n).data;
  markPaving(g, pixels, n);
}

// Compare the two sides of a shoe-sized step. On asphalt the brightness
// varies across the aggregate, so require contrast across a kerb too.
export function markPaving(g, pixels, n) {
  const offset = Math.round((g.nx - n) / 2);
  const surface = new Uint8Array(n * n);
  const value = new Uint16Array(n * n);
  for (let i = 0; i < surface.length; i++) {
    const r = pixels[4 * i], green = pixels[4 * i + 1], b = pixels[4 * i + 2];
    value[i] = r + green + b;
    surface[i] = b > r + 30 ? 3 : green > r + 6 && green > b + 12 ? 2 : value[i] < 340 ? 1 : 0;
  }
  const border = (a, b) => surface[a] !== surface[b] &&
    (surface[a] > 1 || surface[b] > 1 || Math.abs(value[a] - value[b]) > 55);
  for (let j = 1; j < n - 1; j++) {
    for (let i = 1; i < n - 1; i++) {
      const k = j * n + i;
      const edge = surface[k] === 3 || border(k - 1, k + 1) || border(k - n, k + n);
      g.edge[(j + offset) * g.nx + i + offset] = Number(edge);
      if (g.surface) { g.surface[(j + offset) * g.nx + i + offset] = surface[k]; }
    }
  }
}

export function clearGround(g, x, z, radius) {
  const i0 = Math.floor((x - radius - g.x0) / g.cell), i1 = Math.floor((x + radius - g.x0) / g.cell);
  const j0 = Math.floor((z - radius - g.z0) / g.cell), j1 = Math.floor((z + radius - g.z0) / g.cell);
  if (i0 < 0 || j0 < 0 || i1 >= g.nx || j1 >= g.nz) { return false; }
  for (let j = j0; j <= j1; j++) {
    for (let i = i0; i <= i1; i++) {
      const k = j * g.nx + i;
      if (!finite(g.floor[k]) || g.top?.[k] > g.floor[k] + 0.04 || g.edge?.[k]) { return false; }
    }
  }
  return true;
}

/* clampOrbit(grid, target, cam, { margin, near, floorMargin, outward }) → { cam, pulled, lifted }: a camera
   kept out of what stands in the grid (frame metres, [x, y, z]): walking out from the target toward
   the camera, the first point less than `margin` above anything (past `near` metres) brings the
   camera in to a step before it (never nearer than `near`); then the camera stays `floorMargin`
   above the ground under it. A target that itself stands in something (a statue looked at, a tree
   in the target's cell) does not count that thing: the walk starts counting once it is in the open. */
export function clampOrbit(g, target, cam, { margin = 2, near = 4, floorMargin = 1.2, outward = false } = {}) {
  const d = [cam[0] - target[0], cam[1] - target[1], cam[2] - target[2]];
  const D = Math.hypot(d[0], d[1], d[2]);
  const out = cam.slice();
  let pulled = false; let lifted = false;
  if (D > 1e-6) {
    const u = [d[0] / D, d[1] / D, d[2] / D];
    const step = g.cell / 2;
    const blocked = (s) => target[1] + u[1] * s < gridAt(g, "top", target[0] + u[0] * s, target[2] + u[2] * s) + margin;
    let open = !blocked(0);
    for (let s = 0; !open && s < Math.min(near, D); s = Math.min(D, s + step)) { open = !blocked(s); }
    let hit = -1;
    for (let s = Math.min(near, D); ; s = Math.min(D, s + step)) {
      if (blocked(s)) { if (open) { hit = s; break; } } else { open = true; }
      if (s >= D) { break; }
    }
    if (hit >= 0) {
      // Pulling in on every outward notch would trap the viewer at the first
      // roof, short of the zoom limit and the hand-off to Cosmos. Tip up a
      // little at the same radius, checking this new line of sight as well.
      const horizontal = Math.hypot(d[0], d[2]);
      const angle = Math.atan2(d[1], horizontal);
      if (outward && horizontal > 1e-6 && angle < 89 * RAD) {
        const up = Math.min(89 * RAD, angle + 3 * RAD);
        const scale = D * Math.cos(up) / horizontal;
        const raised = [target[0] + d[0] * scale, target[1] + D * Math.sin(up), target[2] + d[2] * scale];
        const safe = clampOrbit(g, target, raised, { margin, near, floorMargin });
        return { ...safe, lifted: true };
      }
      const keep = Math.max(Math.min(near, D), hit - step);
      if (keep < D - 1e-9) { for (let k = 0; k < 3; k++) { out[k] = target[k] + u[k] * keep; } pulled = true; }
    }
  }
  const f = gridAt(g, "floor", out[0], out[2]);
  if (out[1] < f + floorMargin) { out[1] = f + floorMargin; lifted = true; }
  return { cam: out, pulled, lifted };
}

/* The sky's own light ---- */
const LUMA = [0.2126, 0.7152, 0.0722];
/* equirectIrradiance(rgb, w, h, ch) → the irradiance on a horizontal surface facing up from an
   equirectangular panorama of linear radiance (rows from the zenith down; ch channels per pixel,
   rgb first), its luminance: the sum over the upper half of L cos(zenith) dω. A uniform sky of
   radiance 1 gives π. */
export function equirectIrradiance(rgb, w, h, ch = 3) {
  let e = 0;
  const dPhi = (2 * Math.PI) / w; const dTheta = Math.PI / h;
  for (let y = 0; y < h / 2; y++) {
    const el = Math.PI / 2 - (y + 0.5) * dTheta; // the row's elevation
    if (el <= 0) { continue; }
    const wgt = Math.sin(el) * Math.cos(el) * dPhi * dTheta;
    let row = 0;
    for (let x = 0; x < w; x++) { const i = (y * w + x) * ch; row += LUMA[0] * rgb[i] + LUMA[1] * rgb[i + 1] + LUMA[2] * rgb[i + 2]; }
    e += row * wgt;
  }
  return e;
}
/* removeSun(rgb, w, h, ch, u, v, radius) → pixels changed: the sun's disc and its glare taken out of
   a panorama (the realtime sun stands for it): within `radius` degrees of the direction at (u, v)
   (0..1 across and down), every pixel brighter than twice the ring round it (radius to 1.6 radius)
   becomes the ring's mean colour. */
export function removeSun(rgb, w, h, ch, u, v, radius = 8) {
  const dir = (x, y) => { const az = (x / w) * 2 * Math.PI; const el = Math.PI / 2 - (y / h) * Math.PI; return [Math.cos(el) * Math.cos(az), Math.sin(el), Math.cos(el) * Math.sin(az)]; };
  const sun = dir(u * w, v * h);
  const ring = [0, 0, 0]; let n = 0; const inside = [];
  const yMax = Math.min(h - 1, Math.ceil(v * h + (1.6 * radius * h) / 180) + 1);
  const yMin = Math.max(0, Math.floor(v * h - (1.6 * radius * h) / 180) - 1);
  for (let y = yMin; y <= yMax; y++) {
    for (let x = 0; x < w; x++) {
      const a = angle(sun, dir(x + 0.5, y + 0.5));
      if (a > 1.6 * radius) { continue; }
      const i = (y * w + x) * ch;
      if (a <= radius) { inside.push(i); } else { ring[0] += rgb[i]; ring[1] += rgb[i + 1]; ring[2] += rgb[i + 2]; n += 1; }
    }
  }
  if (!n) { return 0; }
  ring[0] /= n; ring[1] /= n; ring[2] /= n;
  const lim = 2 * (LUMA[0] * ring[0] + LUMA[1] * ring[1] + LUMA[2] * ring[2]);
  let changed = 0;
  for (const i of inside) {
    if (LUMA[0] * rgb[i] + LUMA[1] * rgb[i + 1] + LUMA[2] * rgb[i + 2] > lim) { rgb[i] = ring[0]; rgb[i + 1] = ring[1]; rgb[i + 2] = ring[2]; changed += 1; }
  }
  return changed;
}

/* The day's sky ---- */
/* The look's own sky is one photographed sunset: right for a low sun, wrong at noon. By day the
   twin draws a computed clear sky instead (Preetham, Shirley and Smits, "A practical analytic model
   for daylight", 1999), faded in over the photograph while the sun climbs from `from` to `to` degrees. */
export const DAY_SKY = Object.freeze({ turbidity: 2.8, from: 13, to: 24, shown: 2.5 }); // shown: the backdrop's gain over the light it gives (the eye opens up a sky; a plain exposure of sunlit ground leaves it dull)
export function dayWeight(elevation) { return smooth(DAY_SKY.from, DAY_SKY.to, elevation); }
/* daySky(elevation, turbidity) → (cosZenith, cosSun) => [r, g, b]: the clear sky's linear sRGB
   radiance (relative units) in a direction, from the cosines of its angles to the zenith and the sun */
export function daySky(elevation, turbidity = DAY_SKY.turbidity) {
  const T = turbidity; const s = Math.PI / 2 - Math.max(0, elevation) * RAD;
  // the five distribution coefficients of Y, x and y
  const P = [
    [0.1787 * T - 1.4630, -0.3554 * T + 0.4275, -0.0227 * T + 5.3251, 0.1206 * T - 2.5771, -0.0670 * T + 0.3703],
    [-0.0193 * T - 0.2592, -0.0665 * T + 0.0008, -0.0004 * T + 0.2125, -0.0641 * T - 0.8989, -0.0033 * T + 0.0452],
    [-0.0167 * T - 0.2608, -0.0950 * T + 0.0092, -0.0079 * T + 0.2102, -0.0441 * T - 1.6537, -0.0109 * T + 0.0529],
  ];
  const F = (p, cz, g, cg) => (1 + p[0] * Math.exp(p[1] / Math.max(cz, 0.01))) * (1 + p[2] * Math.exp(p[3] * g) + p[4] * cg * cg);
  const chi = (4 / 9 - T / 120) * (Math.PI - 2 * s);
  const poly = (m) => [T * T, T, 1].reduce((sum, t, i) => sum + t * (((m[i][0] * s + m[i][1]) * s + m[i][2]) * s + m[i][3]), 0);
  const zenith = [
    (4.0453 * T - 4.9710) * Math.tan(chi) - 0.2155 * T + 2.4192,
    poly([[0.00166, -0.00375, 0.00209, 0], [-0.02903, 0.06377, -0.03202, 0.00394], [0.11693, -0.21196, 0.06052, 0.25886]]),
    poly([[0.00275, -0.00610, 0.00317, 0], [-0.04214, 0.08970, -0.04153, 0.00516], [0.15346, -0.26756, 0.06670, 0.26688]]),
  ];
  const own = P.map((p) => F(p, 1, s, Math.cos(s)));
  return (cz, cg) => {
    const c = Math.max(-1, Math.min(1, cg)); const g = Math.acos(c);
    // the model turns grey, then pink in the last degrees over the horizon: its colour there is held from 11 degrees up
    const [y0, x, y] = P.map((p, i) => (zenith[i] * F(p, i ? Math.max(cz, 0.19) : cz, g, c)) / own[i]);
    const Y = y0 * (1 + 0.4 * Math.exp(-Math.asin(Math.max(0, Math.min(1, cz))) / 0.17)); // and its haze is too thin there: brighter toward the horizon (the CIE clear sky)
    const X = (x / y) * Y; const Z = ((1 - x - y) / y) * Y;
    return [3.2406 * X - 1.5372 * Y - 0.4986 * Z, -0.9689 * X + 1.8758 * Y + 0.0415 * Z, 0.0557 * X - 0.2040 * Y + 1.0570 * Z].map((v) => Math.max(0, v));
  };
}
/* skyPanorama(elevation, w, h, { u, ground }) → { data, horizon }: that sky as an equirectangular
   panorama (Float32, rgba, rows from the zenith down) with the sun at `u` across (0..1), scaled to a
   horizontal irradiance of 1. Below the horizon its haze runs into `ground` ([r, g, b], radiance in the
   same scale: what the lit ground sends up). horizon: the mean colour of the sky's lowest 4 degrees. */
export function skyPanorama(elevation, w, h, { u = 0.5, ground = [0.2, 0.18, 0.16] } = {}) {
  const sky = daySky(elevation); const data = new Float32Array(w * h * 4);
  const se = Math.sin(Math.max(0, elevation) * RAD); const ce = Math.cos(Math.max(0, elevation) * RAD);
  const cosA = new Float64Array(w); for (let x = 0; x < w; x++) { cosA[x] = Math.cos(((x + 0.5) / w - u) * 2 * Math.PI); }
  for (let y = 0; y < h; y++) {
    const el = Math.PI / 2 - ((y + 0.5) * Math.PI) / h; const up = Math.max(el, 0); const sz = Math.sin(up); const cz = Math.cos(up);
    for (let x = 0; x < w; x++) { const c = sky(sz, sz * se + cz * ce * cosA[x]); const i = (y * w + x) * 4; data[i] = c[0]; data[i + 1] = c[1]; data[i + 2] = c[2]; data[i + 3] = 1; }
  }
  const k = 1 / equirectIrradiance(data, w, h, 4);
  const horizon = [0, 0, 0]; let n = 0;
  for (let y = 0; y < h; y++) {
    const el = 90 - ((y + 0.5) * 180) / h; const down = smooth(0, 10, -el);
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      for (let j = 0; j < 3; j++) { data[i + j] = data[i + j] * k * (1 - down) + ground[j] * down; if (el >= 0 && el <= 4) { horizon[j] += data[i + j]; } }
      if (el >= 0 && el <= 4) { n += 1; }
    }
  }
  return { data, horizon: horizon.map((v) => v / Math.max(1, n)) };
}
/* createDaySky() → day: the twin's own sky at any hour, drawn over the look's photographed backdrop. day.dome: a sphere to draw
   round the camera (unit radius; scale it): the computed day, seen through the photograph's own turn (uRot), and below
   DAY_SKY.from an evening with the low sun in it, then the night; day.shown(on): at its display gain, or at the light it gives
   (while the probe grid is baked from it); day.update(light, u) → the day's weight now (0: an evening or a night), the panorama
   made again when the sun has climbed or sunk by a third of a degree; day.texture: it as light and reflections; day.horizon (its
   haze's colour, at a horizontal irradiance of 1); day.air (an evening's or a night's haze); day.toward(sun); day.dispose(). */
/* eveningShare(elevation) → 0..1: how much of the sky is an evening's (or an early morning's) and not yet the night's */
export function eveningShare(elevation) { return smooth(-7, -1, elevation); }
/* meterAnchor(card) → log2 of the brightness the meter finds where the hour's own exposure is right (card: the grey card's
   irradiance now): in the plaza's own view the brighter fifth lies one stop over the card, morning, noon and evening alike */
export function meterAnchor(card) { return Math.log2(Math.max(1e-6, (0.18 * card) / Math.PI)) + 1; }
export function createDaySky({ rotation, local = false }) {
  const W = 512; const H = 256;
  // clouds: smooth noise on a small lattice, read several times over
  const N = 64; const lattice = new Uint8Array(N * N); let seed = 20230713; for (let i = 0; i < lattice.length; i++) { seed = (Math.imul(seed ^ (seed >>> 15), 2246822519) + 0x9e3779b9) >>> 0; lattice[i] = seed >>> 24; }
  const noise = new THREE.DataTexture(lattice, N, N, THREE.RedFormat); noise.wrapS = noise.wrapT = THREE.RepeatWrapping; noise.minFilter = noise.magFilter = THREE.LinearFilter; noise.needsUpdate = true;
  const uniforms = { uDay: { value: null }, uNoise: { value: noise }, uRot: rotation, uGain: { value: 1 }, uWeight: { value: 0 }, uEve: { value: 0 }, uEveGain: { value: 0 }, uLow: { value: 0 }, uNight: { value: 0 }, uSunH: { value: new THREE.Vector2(0, -1) }, uSun3: { value: new THREE.Vector3(0, 0, -1) } };
  const material = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: "varying vec3 vDir; void main() { vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `#include <common>
      uniform sampler2D uDay; uniform sampler2D uNoise; uniform mat3 uRot; uniform float uGain; uniform float uWeight; uniform float uEve; uniform float uEveGain; uniform float uLow; uniform float uNight; uniform vec2 uSunH; uniform vec3 uSun3; varying vec3 vDir;
      float lump(vec2 p) { vec2 i = floor(p); vec2 f = p - i; return texture2D(uNoise, (i + f * f * (3.0 - 2.0 * f) + 0.5) / 64.0).r; }
      float billow(vec2 p) { return 0.50 * lump(p) + 0.26 * lump(p * 2.13 + 7.1) + 0.14 * lump(p * 4.37 + 3.7) + 0.07 * lump(p * 9.1 + 1.3) + 0.03 * lump(p * 19.0); }
      void main() {
        vec3 d = normalize(vDir);
        vec3 day = uWeight > 0.0 ? textureLod(uDay, equirectUv(normalize(uRot * d)), 0.0).rgb * uGain : vec3(0.0);
        day = max(mix(vec3(dot(day, vec3(0.2126, 0.7152, 0.0722))), day, 1.10), 0.0) * vec3(1.09, 0.99, 0.97); // (a camera's blue)
        // an evening: light blue overhead all round; pale and warm at the horizon away from the sun, gold and then cream toward it;
        // under a sun about to set, the rosy band over the earth's own shadow across from it
        float e = max(d.y, 0.0); float toward = dot(normalize(d.xz + vec2(1e-5)), uSunH); float c = dot(d, uSun3);
        vec3 eve = mix(vec3(0.92, 0.79, 0.66), vec3(0.70, 0.74, 0.79), smoothstep(0.01, 0.16, e)); eve = mix(eve, vec3(0.42, 0.58, 0.84), smoothstep(0.10, 0.42, e));
        vec3 rose = mix(vec3(0.40, 0.44, 0.56), vec3(0.78, 0.60, 0.58), smoothstep(0.02, 0.12, e)); rose = mix(rose, vec3(0.36, 0.46, 0.68), smoothstep(0.10, 0.36, e)); eve = mix(eve, rose, uLow);
        vec3 gold = mix(vec3(2.05, 1.16, 0.46), vec3(1.72, 1.18, 0.66), smoothstep(0.02, 0.15, e)); gold = mix(gold, vec3(0.74, 0.92, 1.12), smoothstep(0.08, 0.27, e));
        gold = mix(gold, vec3(1.15, 0.52, 0.22), uLow * (1.0 - smoothstep(0.02, 0.22, e)) * 0.7);
        eve = mix(eve, gold, smoothstep(0.10, 0.97, toward)); eve = mix(eve, vec3(0.24, 0.41, 0.74), smoothstep(0.36, 0.95, e));
        // thin streaks low over the horizon, gilt toward the sun and rose across from it
        float streak = billow(vec2(atan(d.z, d.x) * 4.6 + 2.0, e * 46.0)); streak = smoothstep(0.50, 0.78, streak) * smoothstep(0.03, 0.09, e) * (1.0 - smoothstep(0.20, 0.36, e));
        eve = mix(eve, mix(vec3(0.93, 0.80, 0.76), vec3(2.30, 1.42, 0.74), smoothstep(0.35, 1.0, toward)), streak * 0.55);
        // fair-weather clouds: flat-bottomed heaps on a plane above, brighter toward the sun; before a low sun their edges glow
        vec2 q = d.xz / (e + 0.17) * 1.35 + 3.0; float heap = billow(q); float cloud = smoothstep(0.50, 0.74, heap) * smoothstep(0.03, 0.17, e) * 0.86;
        float lit = clamp(0.62 + 3.2 * (heap - billow(q + uSunH * 0.16)), 0.0, 1.0); float back = smoothstep(0.3, 1.0, toward);
        ${local ? `// Clear blue above the warm air at street level. Keep the sun's glare.
        float clear = smoothstep(0.02, 0.34, e) * (1.0 - smoothstep(0.72, 1.0, c));
        day *= mix(vec3(0.78, 0.86, 1.0), vec3(0.38, 0.66, 1.0), clear);
        eve *= mix(vec3(1.0), vec3(0.50, 0.72, 1.0), clear * uEve);
        ` : ""}if (uWeight > 0.0) { // a summer day's sky is never one blue: a thin veil drawn out by the wind, fields of small broken puffs, then the heaps
          float veil = smoothstep(0.38, 0.82, billow(vec2(q.x * 1.3 + q.y * 0.6, q.y * 0.42 - q.x * 0.16) + 21.0)) * smoothstep(0.02, 0.22, e);
          float field = 0.6 * lump(q * 0.62 + 5.3) + 0.4 * lump(q * 1.4 + 1.7); float puffs = billow(q * 3.4 + 9.0);
          float broken = smoothstep(0.44, 0.68, field) * smoothstep(0.43, 0.62, puffs + 0.22 * (field - 0.5)) * smoothstep(0.07, 0.28, e);
          vec3 white = vec3(0.97, 0.96, 0.94) * 0.66 * uGain; vec3 under = vec3(0.60, 0.65, 0.74) * 0.66 * uGain;
          day = mix(day, white * 0.94, veil * 0.42); day = mix(day, mix(under, white, smoothstep(0.75, 0.45, puffs) * 0.5 + 0.5), broken * 0.78);
          day = mix(day, mix(vec3(0.50, 0.56, 0.66), vec3(0.96, 0.95, 0.92), lit) * 0.66 * uGain, smoothstep(0.50, 0.69, heap) * smoothstep(0.03, 0.17, e) * 0.86);
        }
        vec3 puff = mix(mix(vec3(0.52, 0.53, 0.62), vec3(1.0, 0.84, 0.70), lit), mix(vec3(1.42, 1.02, 0.66), vec3(0.74, 0.60, 0.56), smoothstep(0.25, 0.85, cloud)), back);
        eve = mix(eve, puff, cloud * 0.62);
        // the sun in the evening's haze: its glare, and a glow without an edge where it stands
        eve += (vec3(1.0, 0.66, 0.32) * (0.30 * pow(max(c, 0.0), 22.0) + 1.5 * pow(max(c, 0.0), 240.0)) + vec3(1.0, 0.82, 0.56) * 5.0 * pow(smoothstep(0.9982, 0.99996, c), 2.0)) * (1.0 - 0.75 * cloud);
        vec3 night = mix(vec3(0.17, 0.15, 0.17), vec3(0.030, 0.048, 0.110), smoothstep(0.0, 0.55, e)) + vec3(0.45, 0.24, 0.12) * (1.0 - uNight) * smoothstep(0.1, 1.0, toward) * (1.0 - smoothstep(0.0, 0.30, e)); // over a lit town
        eve = mix(night, eve, uEve);
        gl_FragColor = vec4(mix(eve * uEveGain, day, uWeight), 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
    side: THREE.BackSide, transparent: true, depthWrite: false, fog: false, // (over the look's photographed backdrop, which lights the probes)
  });
  const dome = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 24), material);
  dome.frustumCulled = false; dome.renderOrder = -2; dome.visible = false;
  let made = null; let texture = null;
  let sky = 0;
  const day = {
    dome, horizon: [0, 0, 0], weight: 0, get texture() { return texture; },
    air: new THREE.Color(), // an evening's and a night's haze, as the fog takes it
    toward(sun) { uniforms.uSunH.value.set(sun.x, sun.z).normalize(); uniforms.uSun3.value.copy(sun).normalize(); }, // the sun in the world
    shown(on) {
      uniforms.uGain.value = sky * (on ? (local ? 1.5 : DAY_SKY.shown) : 1);
      uniforms.uEveGain.value = sky * (on ? (local ? 0.78 : 1.15) : 0.62);
    },
    update(light, u = 0.5) {
      day.weight = dayWeight(light.elevation);
      uniforms.uWeight.value = day.weight; sky = light.sky; day.shown(true);
      const el = light.elevation; const share = eveningShare(el); const low = 1 - smooth(-1, 6, el); // (day.weight takes over as the sun climbs)
      uniforms.uEve.value = share; uniforms.uLow.value = low; uniforms.uNight.value = 1 - smooth(-12, -5, el);
      const mix3 = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k);
      day.air.setRGB(...mix3([0.15, 0.14, 0.16], mix3([1.00, 0.82, 0.62], [0.74, 0.58, 0.54], low), share)).multiplyScalar(sky * 0.80);
      dome.visible = true;
      if (day.weight > 0 && (made === null || Math.abs(made.elevation - light.elevation) > 0.33 || made.u !== u)) {
        // the plaza's gravel under sun and sky, over the sky's own irradiance
        const up = light.card / Math.max(1e-6, light.sky) / Math.PI;
        const p = skyPanorama(light.elevation, W, H, { u, ground: [0.33 * up, 0.28 * up, 0.23 * up] });
        const half = new Uint16Array(p.data.length); for (let i = 0; i < half.length; i++) { half[i] = THREE.DataUtils.toHalfFloat(Math.min(p.data[i], 65000)); }
        const next = new THREE.DataTexture(half, W, H, THREE.RGBAFormat, THREE.HalfFloatType, THREE.EquirectangularReflectionMapping, THREE.RepeatWrapping, THREE.ClampToEdgeWrapping, THREE.LinearFilter, THREE.LinearFilter);
        next.flipY = true; next.colorSpace = THREE.LinearSRGBColorSpace; next.needsUpdate = true; // (made once each: the renderer keeps a texture's prefiltered light until it is disposed)
        if (texture) { texture.dispose(); }
        texture = next; uniforms.uDay.value = next; day.horizon = p.horizon; made = { elevation: light.elevation, u };
      }
      return day.weight;
    },
    dispose() { if (texture) { texture.dispose(); texture = null; } noise.dispose(); material.dispose(); dome.geometry.dispose(); },
  };
  return day;
}

/* largeFirst(geometry, scale, least) → how many of its indices make triangles over `least` (m², with the mesh's own scale
   [x, y, z]): these come first in the index afterwards. A person's shadow needs no window trim, so the shadow pass
   stops after them. */
export function largeFirst(geometry, scale = [1, 1, 1], least = 0.5) {
  const idx = geometry.index.array; const p = geometry.attributes.position; const n = idx.length; const small = []; let big = 0;
  const q = new Float64Array(9); const lim = 4 * least * least;
  for (let i = 0; i < n; i += 3) {
    for (let k = 0; k < 3; k++) { const v = idx[i + k]; q[k * 3] = p.getX(v) * scale[0]; q[k * 3 + 1] = p.getY(v) * scale[1]; q[k * 3 + 2] = p.getZ(v) * scale[2]; }
    const ax = q[3] - q[0]; const ay = q[4] - q[1]; const az = q[5] - q[2]; const bx = q[6] - q[0]; const by = q[7] - q[1]; const bz = q[8] - q[2];
    const cx = ay * bz - az * by; const cy = az * bx - ax * bz; const cz = ax * by - ay * bx;
    if (cx * cx + cy * cy + cz * cz > lim) { const a = idx[i]; const b = idx[i + 1]; const c = idx[i + 2]; idx[big] = a; idx[big + 1] = b; idx[big + 2] = c; big += 3; } else { small.push(idx[i], idx[i + 1], idx[i + 2]); }
  }
  for (let i = 0; i < small.length; i++) { idx[big + i] = small[i]; }
  geometry.index.needsUpdate = true;
  return big;
}

const floorNormal = new THREE.Vector3(), floorMatrix = new THREE.Matrix3();
// Index a static ground mesh once. Feet and wheels still use its exact triangles.
const floorCells = new WeakMap();
function* floorIndex(geometry) {
  let grid = floorCells.get(geometry);
  if (!grid) {
    const p = geometry.attributes.position, idx = geometry.index.array;
    // Ground meshes have their own units. Bound the grid in both directions.
    if (!geometry.boundingBox) { geometry.computeBoundingBox(); }
    const { min, max } = geometry.boundingBox;
    const size = Math.max(max.x - min.x, max.z - min.z, 0.001) / 64;
    const col = u => Math.floor((u - min.x) / size);
    const row = v => Math.floor((v - min.z) / size);
    const pad = size * 0.0002, cells = new Map();
    for (let i = 0; i < idx.length; i += 3) {
      if (i % (3 * 2048) === 0) {
        yield;
        // A foot may have needed the full index in the meantime.
        if (floorCells.has(geometry)) { return floorCells.get(geometry); }
      }
      const a = idx[i], b = idx[i + 1], c = idx[i + 2];
      const ax = p.getX(a), bx = p.getX(b), cx = p.getX(c);
      const az = p.getZ(a), bz = p.getZ(b), cz = p.getZ(c);
      // Pad both sides by the tolerance of the barycentric test below.
      const left = col(Math.min(ax, bx, cx) - pad), top = row(Math.min(az, bz, cz) - pad);
      const right = col(Math.max(ax, bx, cx) + pad), bottom = row(Math.max(az, bz, cz) + pad);
      for (let j = top; j <= bottom; j++) {
        for (let l = left; l <= right; l++) {
          const k = l + 128 * j;
          if (!cells.has(k)) { cells.set(k, []); }
          cells.get(k).push(i);
        }
      }
    }
    grid = { col, row, cells };
    floorCells.set(geometry, grid);
  }
  return grid;
}
// The highest triangle supplies its local height and its slope along both world axes.
export function heightOn(geometry, x, z, slope, world) {
  const p = geometry.attributes.position; const idx = geometry.index.array; let best = null;
  const grid = floorCells.get(geometry) || finish(floorIndex(geometry));
  const triangles = grid.cells.get(grid.col(x) + 128 * grid.row(z));
  if (!triangles) { return null; }
  for (const i of triangles) {
    const ax = p.getX(idx[i]); const bx = p.getX(idx[i + 1]); const cx = p.getX(idx[i + 2]);
    if ((ax < x && bx < x && cx < x) || (ax > x && bx > x && cx > x)) { continue; }
    const az = p.getZ(idx[i]); const bz = p.getZ(idx[i + 1]); const cz = p.getZ(idx[i + 2]); const d = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz);
    if (d === 0) { continue; }
    const u = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / d; const v = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / d;
    if (u < -1e-6 || v < -1e-6 || u + v > 1 + 1e-6) { continue; }
    const ay = p.getY(idx[i]), by = p.getY(idx[i + 1]), cy = p.getY(idx[i + 2]);
    const y = u * ay + v * by + (1 - u - v) * cy;
    if (best !== null && y <= best) { continue; }
    best = y;
    if (slope) {
      floorNormal.set(((bz - cz) * (cy - ay) + (cz - az) * (cy - by)) / d, 1,
        ((cx - bx) * (cy - ay) + (ax - cx) * (cy - by)) / d);
    }
  }
  if (slope && best !== null) {
    floorNormal.applyNormalMatrix(floorMatrix.getNormalMatrix(world));
    // A wall gives no usable direction for a sole.
    const scale = Math.abs(floorNormal.y) > Math.SQRT1_2 ? -1 / floorNormal.y : 0;
    slope.x = floorNormal.x * scale;
    slope.z = floorNormal.z * scale;
  }
  return best;
}

/* The place ---- */
// glTF images inside a binary are decoded straight from their bytes: the loader's own way goes
// through a blob: address the content security policy does not allow
// (small: a picture's bytes → its texture in blocks, or null where the card reads none)
function bytesImages(loader, small = null, limit = 0) {
  loader.register((parser) => {
    const own = parser.loadImageSource.bind(parser);
    parser.loadImageSource = (index, imageLoader) => {
      const def = parser.json.images[index];
      if (def.bufferView === undefined || typeof createImageBitmap !== "function") { return own(index, imageLoader); }
      if (parser.sourceCache[index] !== undefined) { return parser.sourceCache[index].then((tex) => tex.clone()); }
      const made = parser.getDependency("bufferView", def.bufferView)
        .then(async (view) => {
          const tex = small ? await small(view, def.mimeType) : null;
          if (tex) { tex.needsUpdate = true; tex.userData.mimeType = def.mimeType; return tex; }
          const bitmap = await createImageBitmap(new Blob([view], { type: def.mimeType }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
          const plain = new THREE.Texture(limit ? await fitBitmap(bitmap, limit) : bitmap); plain.needsUpdate = true; plain.userData.mimeType = def.mimeType; return plain;
        });
      parser.sourceCache[index] = made;
      return made;
    };
    return { name: "qm_twin_bytes_images" };
  });
  return loader;
}

async function sha256(buffer) {
  if (!globalThis.crypto || !crypto.subtle) { return null; }
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", buffer));
  return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function fetchFile(url, want, local) {
  const r = await fetch(url, local
    ? { cache: "no-store", credentials: "same-origin", redirect: "error" }
    : { cache: "no-cache", credentials: "same-origin" });
  if (!r.ok) { throw new Error("Place file unavailable"); }
  const buffer = await r.arrayBuffer();
  if (want) {
    const got = await sha256(buffer);
    if (got !== null && got !== String(want).toLowerCase()) { throw new Error("Place checksum mismatch"); }
  }
  return buffer;
}

// the sun's own loop in the lit materials: the darker of the realtime shadow and the baked masks
// (qmSunMask) holds the sun (the cascades reach only so far; the masks hold the trees and buildings
// beyond them). null when this three.js has no sun loop to patch.
function sunMaskChunk() {
  const chunk = THREE.ShaderChunk.lights_fragment_begin;
  const info = "getSunLightInfo( sunLight, directLight );";
  const at = chunk.indexOf(info);
  const re = at >= 0 ? chunk.indexOf("RE_Direct( directLight", at) : -1;
  if (re < 0) { return null; }
  return "vec3 qmSunC = vec3( 0.0 );\n" + chunk.slice(0, at) + info + "\n\t\tqmSunC = directLight.color;\n" + chunk.slice(at + info.length, re)
    + "directLight.color = qmSunC * min( dot( directLight.color, vec3( 1.0 ) ) / max( dot( qmSunC, vec3( 1.0 ) ), 1e-6 ), qmSunMask );\n\t\t" + chunk.slice(re);
}

// the photograph half a mip level finer than the screen asks for
const MAP_SHARPER = "#ifdef USE_MAP\n\tdiffuseColor *= texture2D( map, vMapUv, -0.6 );\n#endif";

/* createTwinPlace(ctx) → place: loads the pack into `site` and keeps the sun and the light on the clock.
   ctx: { twin (twinOf's), site, renderer, keep, bakeHidden, arrivals (real-grow.js), air(material, key), stone() →
   the place's stone material, toneExposure (the renderer's exposure) }.
   place: { group, yaw, sunSite(out) (the sun's direction in the site frame, now), light() → the
   light now (exposureAt's, with azimuth and elevation), near (the ground, the buildings round it and
   the statue drawn) and ready (every chunk drawn), both also when they could not be, failed (why not, or null), trees (Promise of the trees to plant), grow(ctx) (what plants them: real-twin-trees.js), shadowCasters,
   step() → 0, 1 or 2 (once a frame: see there), baked() (the probe grid has the sun now),
   aloft(height, air) (the view from high above: see there), planted(list) (the trees' shapes, for the still shadows),
   look(post, k) (the light meter, once a frame), hides(point, key) (behind the monument), guard(stage) (keeps the camera out
   of the place; → off), credits(container), removeSun and equirectIrradiance (as exported),
   stats(), dispose() }. */
export function createTwinPlace({ twin, compact = false, season, site, renderer = null, keep, bakeHidden = [],
  arrivals, air = (m) => m, stone = null, toneExposure = 1 }) {
  const S = twin.site;
  const group = new THREE.Group();
  group.name = "twin";
  site.add(group);
  const local = Boolean(twin.pack);
  const fetchChecked = (url, want) => fetchFile(url, want, local);
  function warn(...args) { if (!local) { console.warn(...args); } }
  function incomplete(error) {
    failed = local ? "Incomplete place" : error.message;
    warn("twin:", failed);
    if (local) { twin.onFailure(); }
  }
  const base = new URL(`${QMPrefs.places}${S.name}/`, window.location.href); // the pack lives beside the page, outside the versioned modules
  const loaded = { chunks: 0, failed: 0, bytes: 0, triangles: 0, trees: 0, columns: 0, statues: 0, facades: 0, lightmapped: 0, masked: 0, detailed: 0, blocks: 0, keyframes: 0 };
  const shadowCasters = [];
  const stonework = surfaces(), paving = surfaces();
  // GPU upload and the street survey can finish in either order. Floors and occluders
  // still answer height and ray queries throughout a visit.
  let surveyedBuffers = compact ? new Set() : null;
  function uploaded() {
    if (surveyedBuffers) { surveyedBuffers.add(this); }
    else { this.array = null; }
  }
  function staticGeometry(g) {
    if (!compact) { return; }
    if (!g.boundingSphere) { g.computeBoundingSphere(); }
    if (!g.boundingBox) { g.computeBoundingBox(); }
    for (const attribute of Object.values(g.attributes)) {
      (attribute.isInterleavedBufferAttribute ? attribute.data : attribute).onUpload(uploaded);
    }
    g.index?.onUpload(uploaded);
  }
  const solids = []; // { root, layer }: what the camera's occupancy grid is made from (and the area map's plan)
  const lanes = new Set(); // the meshes of the ground farther out
  let pack = null;
  let attribution = null;
  let frame = siteFrame(S, null); // the site's own anchor until the pack names its origin
  let framed = false;
  group.rotation.y = frame.yaw;
  const FRAME = { value: new THREE.Matrix4() }; // world to the frame's metres (set once the group has settled)
  const floors = []; let floored = false; // the ground's meshes; all in, and at their height
  const foot = new THREE.Vector3(); const toMesh = new THREE.Matrix4();
  function floorAtPack(u, v) {
    if (!floors.length) { return null; }
    for (const o of floors) {
      if (!o.geometry.boundingBox) { o.geometry.computeBoundingBox(); }
      const b = o.geometry.boundingBox;
      foot.set(u, 0, v).applyMatrix4(group.matrixWorld).applyMatrix4(toMesh.copy(o.matrixWorld).invert());
      if (foot.x < b.min.x || foot.x > b.max.x || foot.z < b.min.z || foot.z > b.max.z) { continue; }
      const y = heightOn(o.geometry, foot.x, foot.z, null, o.matrixWorld);
      if (y === null) { continue; }
      foot.y = y;
      return group.worldToLocal(o.localToWorld(foot)).y;
    }
    return null;
  }
  const lift = twin.cable?.line;
  let cable = null;
  const paths = lift?.terrace
    ? [...(S.ways || []).map(w => w.id === lift.access ? { ...w, turning: lift.turning } : w), lift.terrace]
    : S.ways;
  const palace = twin.palace?.({ compact, winter: Boolean(season), keep, arrivals, renderer });
  const way = !local && paths?.length
    ? createWays(paths, { limits: S.limits || [-200, -115, 170, 145], boxFloor: floorAtPack, access: palace?.access }) : null;
  const hall = !local && S.halls?.length
    ? createHalls(S.halls, { wayHeight: way ? (u, v) => way.height(u, v, null, -6) : null }) : null;
  if (season && (hall || palace)) {
    season.bare = p => hall?.enclosure(p.x, p.y, p.z) > 0.3 || Boolean(palace?.swept(p.x, p.z));
  }
  let packAir = air;
  if (way) { const prev = packAir; packAir = (mat, key) => way.patchMaterial(prev(mat, key), key, FRAME); }
  if (hall) { const prev = packAir; packAir = (mat, key) => hall.patchMaterial(prev(mat, key), key, FRAME); }
  if (palace) { const prev = packAir; packAir = (mat, key) => palace.patch(prev(mat, key), key, FRAME); }
  let wayGroup = null;
  let wayFronts = null;

  const now = () => twin.at ?? twin.edition?.christmasTime(S.zone) ?? Date.now();
  let sunAt = now();
  let sun = solarPosition(sunAt, S.lat, S.lon);
  let ex = readExposure(null, []); // the pack's own once it is in
  let lit = exposureAt(sun.elevation, ex, toneExposure);
  let bakedSun = null;

  // the photographed chunks' light (shared uniforms: a change of light recompiles nothing)
  const PHOTO = {
    uQmSunW: { value: new THREE.Vector3(0, 1, 0) }, uQmCapW: { value: new THREE.Vector3(0, 1, 0) },
    uQmSunC: { value: new THREE.Color(1, 1, 1) }, uQmSky: { value: new THREE.Color(1, 1, 1) },
    uQmCapR: { value: 0.079 }, uQmCapB: { value: 0.26 }, uQmBounce: { value: new THREE.Color(0, 0, 0) }, uQmScale: { value: 1 }, uQmCapFloor: { value: 0.15 },
    uQmMist: { value: new THREE.Color(1, 1, 1) }, uQmMistK: { value: 0 }, uQmMistAt: { value: new THREE.Vector3(0, 480, 980) }, uQmRingMistAt: { value: new THREE.Vector3(0, 620, 1900) }, uQmLow: { value: 0 }, uQmSideW: { value: new THREE.Vector3(0, 1, 0) }, // aloft (below): the photographed tiles sooner and more than the rebuilt houses
  };
  function unlit(src, role, file = "") {
    const ring = role === "ring";
    const grove = ring && /groves/i.test(file); // the tops of the woods, one open shell: from the hill's road one looks up into it
    const ground = ring && /-ground\./i.test(file);
    const mat = new THREE.MeshBasicMaterial({ map: src.map || null, color: src.map ? 0xffffff : src.color, side: grove ? THREE.DoubleSide : src.side, fog: true, transparent: src.transparent, alphaTest: src.alphaTest });
    if (mat.map) { mat.map.colorSpace = THREE.SRGBColorSpace; mat.map.anisotropy = 4; keep(mat.map); }
    const mistAt = ring ? "uQmRingMistAt" : "uQmMistAt";
    mat.onBeforeCompile = (sh) => {
      Object.assign(sh.uniforms, PHOTO, STILL);
      sh.uniforms.uQmFrame = FRAME;
      sh.vertexShader = sh.vertexShader.replace("#include <common>", "#include <common>\nvarying vec3 vQmN; varying vec2 vQmAt; uniform mat4 uQmFrame;" + (ring ? "" : " varying float vQmH;") + (ring ? "\nattribute float _ao; varying vec4 vQmRing; varying vec3 vQmRingN;" : ""))
        .replace("#include <fog_vertex>", "#include <fog_vertex>\n\tvQmN = normalize( normalMatrix * normal ); vQmAt = ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).xz;" + (ring ? "" : " vQmH = ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).y;") + (ring ? "\n\tvQmRing = vec4( ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).xyz, _ao ); vQmRingN = ( uQmFrame * vec4( inverseTransformDirection( normalize( normalMatrix * normal ), viewMatrix ), 0.0 ) ).xyz;" : ""));
      sh.fragmentShader = sh.fragmentShader.replace("#include <common>", `#include <common>
uniform vec3 uQmSunW; uniform vec3 uQmCapW; uniform vec3 uQmSunC; uniform vec3 uQmSky; uniform vec3 uQmBounce; uniform float uQmCapR; uniform float uQmCapB; uniform float uQmScale; uniform float uQmCapFloor;
uniform vec3 uQmMist; uniform float uQmMistK; uniform vec3 ${mistAt}; varying vec3 vQmN; varying vec2 vQmAt;${ring ? "\nvarying vec4 vQmRing; varying vec3 vQmRingN;" + QM_STILL_GLSL : "\nuniform float uQmLow; uniform vec3 uQmSideW; uniform mat4 uQmFrame; varying float vQmH;" + QM_STILL_GLSL}`)
        .replace("vec4 diffuseColor = vec4( diffuse, opacity );", ring ? `
  // its own colour in our light: the sun past everything that stands, the sky each place sees, the streets' bounce
  vec3 qmRn = normalize( vQmRingN ); float qmNl = max( dot( normalize( vQmN ), normalize( ( viewMatrix * vec4( uQmSunW, 0.0 ) ).xyz ) ), 0.0 );
  float qmSee = clamp( vQmRing.w, 0.0, 1.0 ); float qmUp = 0.5 + 0.5 * qmRn.y;
  vec3 qmNow = uQmSunC * qmNl * ( qmNl > 0.0 ? qmStillSun( vQmRing.xyz, qmRn ) : 0.0 ) + uQmSky * qmUp * mix( 0.25, 1.0, qmSee ) + uQmBounce * ( 1.0 - 0.6 * qmUp ) * mix( 0.5, 1.0, qmSee );
  vec4 diffuseColor = vec4( diffuse * qmNow * RECIPROCAL_PI, opacity );` : `
  // delit by the capture's light on this normal, lit by ours (module comment)
  vec3 qmN = normalize( vQmN ); qmN = gl_FrontFacing ? qmN : -qmN;
  float qmUp = 0.5 + 0.5 * dot( qmN, normalize( ( viewMatrix * vec4( 0.0, 1.0, 0.0, 0.0 ) ).xyz ) );
  float qmCap = max( dot( qmN, normalize( ( viewMatrix * vec4( uQmCapW, 0.0 ) ).xyz ) ), 0.0 ) + uQmCapR * qmUp + uQmCapB * ( 1.0 - qmUp );
  float qmDirect = max( dot( qmN, normalize( ( viewMatrix * vec4( uQmSunW, 0.0 ) ).xyz ) ), 0.0 );
  // a low sun stands behind the hill: its light is let round to the flanks that the square sees, so towers and roofs keep a sunny side
  qmDirect = mix( qmDirect, max( qmDirect, 0.9 * pow( max( dot( qmN, normalize( ( viewMatrix * vec4( uQmSideW, 0.0 ) ).xyz ) ), 0.0 ), 1.5 ) ), uQmLow );
  // the streets and roofs of it that reach in to the square stand in the houses' shade as the rebuilt ground beside them does
  float qmOff = length( vQmAt - vec2( uQmMistAt.x, 0.0 ) ); if ( qmUp > 0.9 && qmOff < 340.0 ) { qmDirect *= mix( qmStillSun( vec3( vQmAt.x, vQmH, vQmAt.y ), vec3( 0.0, 1.0, 0.0 ) ), 1.0, smoothstep( 260.0, 340.0, qmOff ) ); }
  vec3 qmNow = uQmSunC * qmDirect + uQmSky * qmUp * mix( 1.0, 0.8, uQmLow ) + uQmBounce * ( 1.0 - qmUp ) * ( 1.0 - 0.7 * uQmLow );
  vec4 diffuseColor = vec4( diffuse * uQmScale * qmNow / max( qmCap, uQmCapFloor ), opacity );`);
      // the far town and its hill under a low sun: the haze lies in the valley and thins up the slope, dusky on the near layers,
      // lighter and more golden with every one behind them, and what stands on the ridge keeps its edge; by day the air is the look's own (airF, aerialColour: real-env.js)
      if (!ring) {
        sh.fragmentShader = sh.fragmentShader.replace("#include <fog_fragment>", `#ifdef USE_FOG
  {
    float airF = smoothstep( fogNear, fogFar, vFogDepth ); vec3 airC = aerialColour( fogColor, vAirDir );
    float qmM = vFogDepth * length( uQmFrame[ 0 ].xyz ); // metres
    float qmOver = max( ( uQmFrame * vec4( cameraPosition, 1.0 ) ).y - 40.0, 1.0 ) / 90.0; // from above, a view crosses only the layer's depth
    qmM *= ( 1.0 - exp( - qmOver ) ) / qmOver;
    float lowF = 1.0 - exp( - qmM / 1500.0 * mix( mix( 1.6, 1.0, smoothstep( 0.0, 90.0, vQmH ) ), 0.5, smoothstep( 105.0, 165.0, vQmH ) ) ); lowF = mix( lowF, 1.0, smoothstep( 0.9, 1.0, airF ) );
    vec3 lowC = airC * mix( vec3( 0.58, 0.56, 0.64 ), vec3( 1.0 ), smoothstep( 350.0, 1500.0, qmM ) );
    gl_FragColor.rgb = mix( gl_FragColor.rgb, mix( airC, lowC, uQmLow ), mix( airF, lowF, uQmLow ) );
  }
#endif
//mist`);
      }
      // seen from high above, the coarser rings run into the haze with their distance from the plaza
      sh.fragmentShader = sh.fragmentShader.replace(ring ? "#include <fog_fragment>" : "//mist", `${ring ? "#include <fog_fragment>" : ""}\n\tgl_FragColor.rgb = mix( gl_FragColor.rgb, uQmMist, uQmMistK * ${ring ? "1.0" : "1.4"} * smoothstep( ${mistAt}.y, ${mistAt}.z, length( vQmAt - vec2( ${mistAt}.x, 0.0 ) ) ) );`);
    };
    const kind = grove ? "twin-ring-grove" : ground ? "twin-ring-ground" : ring ? "twin-ring" : "twin-photo";
    mat.customProgramCacheKey = () => kind;
    src.dispose();
    return keep(packAir(mat, kind));
  }

  /* the lit chunks: the realtime sun and its shadows, the keyframes' lightmaps (RGBM, up to three
     blended) for everything else, their masks on the sun beyond the cascades, the ortho ground's
     gravel detail. With no keyframe to blend they take the sky's and the probe grid's diffuse
     light, as any lit surface of the look does. */
  const LM_TINT = { value: new THREE.Color(1, 1, 1) };
  const LAMP = { value: 0 }; // how bright a lit room looks through its window (none by day)
  // what a front in the shade gets besides the baked light, which is made for one clean sky: the light, most under a low sun, that a
  // whole bright sky and a sunlit square before it throw on it, and somewhat less by day (1 at night and for every other surface)
  const FILL = { value: new THREE.Color(1, 1, 1) }; const PLAIN = { value: new THREE.Color(1, 1, 1) };
  // and what stone that stands free gets less once the sun is down: the probes round it hold the lit town, the ground's baked light
  // does not, so it would stand out white
  const STONE = { value: 1 };
  const litSets = []; // { maps (mapsFor), lm, mask: [textures by map, null until wanted], u (uniforms), mat }
  const textures = new Map(); // a file's texture promise, once
  const maskChunk = sunMaskChunk();
  let grain = null; // the near surfaces' grain (a promise of its texture), made once
  const SUN_F = { value: new THREE.Vector3(0, 1, 0) }; // the sun in the frame's axes
  const still = renderer ? createStillShade({ renderer, work: arrivals.work, sizes: compact ? [1280, 768] : undefined }) : null; // everything that stands, seen once from the sun (real-twin-shade.js)
  const STILL = still ? still.uniforms : {};
  // pictures made small in workers of their own (real-twin-blocks.js): the photographs in blocks, the masks in one channel
  const packer = renderer ? createGrower(Math.max(1, Math.min(4, ((globalThis.navigator && navigator.hardwareConcurrency) || 4) - 3)), () => new Worker(new URL("./real-twin-worker.js", import.meta.url), { type: "module" }), () => import("./real-twin-blocks.js")) : null;
  const blocksOk = packer && renderer.extensions.has("WEBGL_compressed_texture_s3tc") && renderer.extensions.has("WEBGL_compressed_texture_s3tc_srgb");
  async function inBlocks(view, type, limit = compact ? 512 : undefined) {
    if (!blocksOk) { return null; }
    try {
      const p = await packer.run("blocks", view.slice ? view.slice(0) : view, type, limit);
      loaded.blocks += 1;
      const tex = new THREE.CompressedTexture(p.levels, p.width, p.height, THREE.RGB_S3TC_DXT1_Format, THREE.UnsignedByteType);
      tex.generateMipmaps = false; tex.minFilter = THREE.LinearMipmapLinearFilter; tex.magFilter = THREE.LinearFilter;
      return tex;
    } catch (e) { warn("twin: picture in blocks", e.message); return null; } // the plain picture instead
  }
  async function rgbmTexture(ref) {
    const buffer = await fetchChecked(new URL(ref.file, base).href, ref.sha256);
    const bitmap = await createImageBitmap(new Blob([buffer], { type: "image/webp" }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
    const tex = new THREE.Texture(compact ? await fitBitmap(bitmap, 768) : bitmap);
    if (compact) { tex.onUpdate = () => tex.image.close(); }
    tex.flipY = false; tex.channel = 1; tex.colorSpace = THREE.NoColorSpace; tex.needsUpdate = true;
    return keep(tex);
  }
  // a keyframe's sun shadow mask and tree shadow mask as one texture (their product), red channel
  async function maskTexture(refs) {
    if (refs.length === 1 && packer) {
      const p = await packer.run("red", await fetchChecked(new URL(refs[0].file, base).href, refs[0].sha256), "image/webp", compact ? 768 : undefined).catch(() => null);
      if (p) {
        const tex = new THREE.DataTexture(p.data, p.width, p.height, THREE.RedFormat, THREE.UnsignedByteType);
        tex.minFilter = THREE.LinearFilter; tex.magFilter = THREE.LinearFilter; tex.unpackAlignment = 1;
        if (compact) { tex.onUpdate = () => { tex.image.data = null; }; }
        tex.channel = 1; tex.colorSpace = THREE.NoColorSpace; tex.needsUpdate = true;
        return keep(tex);
      }
    }
    const bitmaps = await Promise.all(refs.map(async (ref) => createImageBitmap(new Blob([await fetchChecked(new URL(ref.file, base).href, ref.sha256)], { type: "image/webp" }), { premultiplyAlpha: "none", colorSpaceConversion: "none" })));
    if (compact) {
      for (const [i, image] of bitmaps.entries()) { bitmaps[i] = await fitBitmap(image, 768); }
    }
    let tex;
    if (bitmaps.length === 1) {
      tex = new THREE.Texture(bitmaps[0]);
    } else {
      const w = bitmaps[0].width; const h = bitmaps[0].height;
      const c = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(w, h) : Object.assign(document.createElement("canvas"), { width: w, height: h });
      const g = c.getContext("2d", { willReadFrequently: true });
      const out = new Uint8Array(w * h).fill(255);
      for (const b of bitmaps) {
        g.clearRect(0, 0, w, h); g.drawImage(b, 0, 0, w, h);
        const px = g.getImageData(0, 0, w, h).data;
        for (let i = 0; i < w * h; i++) { out[i] = Math.round((out[i] * px[i * 4]) / 255); }
      }
      for (const b of bitmaps) { b.close(); }
      tex = new THREE.DataTexture(out, w, h, THREE.RedFormat, THREE.UnsignedByteType);
      tex.minFilter = THREE.LinearFilter; tex.magFilter = THREE.LinearFilter;
    }
    if (compact) { tex.onUpdate = () => { if (tex.isDataTexture) { tex.image.data = null; } else { tex.image.close(); } }; }
    tex.flipY = false; tex.channel = 1; tex.colorSpace = THREE.NoColorSpace; tex.needsUpdate = true;
    return keep(tex);
  }
  const once = (key, make) => { if (!textures.has(key)) { textures.set(key, make()); } return textures.get(key); };
  let pavingImage; // Keep the original colours until the area map has read the kerbs.
  async function plainTexture(ref, srgb) {
    const buffer = await fetchChecked(new URL(ref.file, base).href, ref.sha256);
    const bitmap = await createImageBitmap(new Blob([buffer], { type: "image/webp" }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
    if (compact) { pavingImage = bitmap; }
    const tex = new THREE.Texture(compact ? await fitBitmap(bitmap, 512, false, false) : bitmap);
    tex.flipY = false; tex.wrapS = THREE.RepeatWrapping; tex.wrapT = THREE.RepeatWrapping;
    tex.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace; tex.anisotropy = 8; tex.needsUpdate = true;
    return keep(tex);
  }

  // square tiles one under the other in a picture, as the layers of one texture (each repeats by itself)
  async function layeredTexture(ref) {
    const buffer = await fetchChecked(new URL(ref.file, base).href, ref.sha256);
    const bitmap = await createImageBitmap(new Blob([buffer], { type: "image/webp" }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
    const n = compact ? Math.min(bitmap.width, 384) : bitmap.width; const count = Math.floor(bitmap.height / bitmap.width);
    const c = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(n, n) : Object.assign(document.createElement("canvas"), { width: n, height: n });
    const g = c.getContext("2d", { willReadFrequently: true });
    const out = new Uint8Array(n * n * 4 * count);
    for (let i = 0; i < count; i++) { await arrivals.work(() => { g.drawImage(bitmap, 0, i * bitmap.width, bitmap.width, bitmap.width, 0, 0, n, n); out.set(g.getImageData(0, 0, n, n).data, i * n * n * 4); }, 1); }
    bitmap.close();
    const tex = new THREE.DataArrayTexture(out, n, n, count);
    if (compact) { tex.onUpdate = () => { tex.image.data = null; }; }
    tex.format = THREE.RGBAFormat; tex.type = THREE.UnsignedByteType; tex.colorSpace = THREE.NoColorSpace;
    tex.wrapS = THREE.RepeatWrapping; tex.wrapT = THREE.RepeatWrapping; tex.generateMipmaps = true;
    tex.minFilter = THREE.LinearMipmapLinearFilter; tex.magFilter = THREE.LinearFilter; tex.anisotropy = 4; tex.needsUpdate = true;
    return keep(tex);
  }

  // a light map or mask not in yet: unlit, unmasked
  const BLANK = keep(new THREE.DataTexture(new Uint8Array([0, 0, 0, 255]), 1, 1)); BLANK.channel = 1; BLANK.needsUpdate = true;
  const OPEN = keep(new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1)); OPEN.channel = 1; OPEN.needsUpdate = true;
  const gone = new Set(); // light maps and masks that did not load, by file: each is said once, and the others take their place
  const leftOf = (set) => lightLeft(set.maps, pack.keyframes, gone, sun.azimuth, sun.elevation, lit, ex);
  /* wanted(set, masks) → a promise (or null: nothing missing): the light maps the sun's hour blends, and their masks while
     these hold, fetched into the set; a file once for all the chunks that share it */
  function wanted(set, masks) {
    if (!set.maps.length) { return null; }
    const b = leftOf(set);
    const jobs = [];
    const lost = (key, e) => { if (!gone.has(key)) { gone.add(key); if (local) { incomplete(e); } else { warn("twin: light", key, e.message); } } };
    const fetchInto = (list, i, key, make) => { if (!list[i] && !gone.has(key)) { jobs.push(once(key, make).then((tex) => arrivals.picture(tex, 2).then(() => { list[i] = tex; })).catch((e) => lost(key, e))); } };
    for (const { i, w } of b.slots) {
      if (w < 0.02 && b.slots.length > 1) { continue; } // too little to fetch it for
      const m = set.maps[i]; const refs = [m.shadow, m.tree].filter(Boolean);
      fetchInto(set.lm, i, m.lightmap.file, () => rgbmTexture(m.lightmap));
      if (masks && b.fade > 0) { fetchInto(set.mask, i, maskKey(m), () => maskTexture(refs)); }
    }
    return jobs.length ? Promise.all(jobs) : null;
  }

  async function litMaterial(src, chunk, geometry) {
    const role = chunk.role;
    const part = role === "thing" ? (geometry.attributes._ao ? "stone" : null) : partOf(src.name, role, geometry.attributes); // a pane, a railing, a wall, the statue's stone or bronze (real-twin-parts.js)
    const P = part ? PARTS[part] : null;
    const maps = geometry.attributes.uv1 ? mapsFor(pack, chunk) : [];
    const useLm = maps.length > 0;
    // Local masks project three fixed bearings. Use the actual sun's still
    // map instead so a wall and its shadow meet at every hour.
    const useMask = useLm && !(local && still) && maskChunk !== null && maps.every((m) => m.shadow || m.tree);
    const set = { maps, lm: maps.map(() => null), mask: maps.map(() => null) };
    for (let w = wanted(set, useMask); w; w = wanted(set, useMask)) { await w; } // the sun's hours now (one that fails: the next nearest); the others when it nears them (relight)
    const ownMap = src.map || null;
    // A different hour can light a facade. Don't show a square with missing paving or ground light.
    if ((role === "ortho" && !ownMap) || (TREADS.has(role) && maps.some((m) => gone.has(m.lightmap.file)))) {
      throw new Error("Incomplete ground picture");
    }
    const detailed = role === "ortho" && ownMap && pack.detail && pack.detail.texture && pack.detail.weight && pack.detail.tiles;
    const detail = detailed ? await Promise.all([
      once(pack.detail.texture.file, () => layeredTexture(pack.detail.texture)),
      once(pack.detail.weight.file, () => plainTexture(pack.detail.weight, false)),
    ]) : null;
    if (P && !grain) { grain = arrivals.work(() => keep(grainTexture())); }
    const grainTex = P ? await grain : null;
    const mat = (role === "column" || (role === "statue" && !ownMap && !part)) && !useLm
      ? null : new THREE.MeshStandardMaterial({ map: ownMap, color: ownMap ? 0xffffff : role === "statue" && !part ? 0xcfc4b3 : src.color, roughness: role === "facade" ? 0.9 : part || role === "thing" ? src.roughness : role === "statue" ? 0.8 : 1, metalness: (role === "statue" && part) || role === "thing" ? src.metalness : 0, envMapIntensity: 1,
        side: role === "statue" || part === "iron" ? THREE.DoubleSide : THREE.FrontSide }); // a statue's thin figures are modelled from one side
    if (!mat) { src.dispose(); return litStone(); } // the place's own stone
    if (mat.map) { mat.map.colorSpace = THREE.SRGBColorSpace; mat.map.anisotropy = 8; keep(mat.map); }
    const u = {
      uQmLmTint: LM_TINT, uQmFill: role === "facade" ? FILL : PLAIN, uQmLm1: { value: null }, uQmLm2: { value: null },
      uQmLmK: { value: new THREE.Vector3() }, uQmLmR: { value: new THREE.Vector3(1, 1, 1) },
      uQmM0: { value: null }, uQmM1: { value: null }, uQmM2: { value: null }, uQmMK: { value: new THREE.Vector3() }, uQmMFade: { value: 0 },
      uQmDetail: { value: detail ? detail[0] : null }, uQmDetailW: { value: detail ? detail[1] : null }, uQmFrame: FRAME,
      uQmGrain: { value: grainTex }, uQmSunF: SUN_F, uQmLamp: LAMP, uQmDusk: STONE,
      uQmDetailTile: { value: new THREE.Vector3(...((pack.detail && pack.detail.tiles) || [3, 2, 0.8])) }, uQmDetailBox: { value: new THREE.Vector4(...(pack.detail ? pack.detail.box : [0, 1, 0, 1])) },
    };
    if (useLm) { mat.lightMap = set.lm.find(Boolean) || BLANK; loaded.lightmapped += 1; }
    if (useMask) { loaded.masked += 1; }
    if (detail) { loaded.detailed += 1; }
    if (part === "iron") { mat.alphaToCoverage = true; }
    const glass = role === "facade" && Boolean(ownMap); // the panes in a photographed wall, its darkest parts, mirror the sky
    const flags = `${role === "statue" || role === "thing" ? "S" : ""}${useLm ? "L" : ""}${useMask ? "M" : ""}${detail ? "D" : ""}${glass ? "G" : ""}${part ? "-" + part : ""}`;
    const street = local && still && role === "facade";
    const worn = Boolean(geometry.attributes._ao); // the build's own shade in the corners
    mat.onBeforeCompile = (sh) => {
      Object.assign(sh.uniforms, u, STILL);
      let defs = "";
      if (useLm) { defs += "#define QM_LM\n"; }
      if (useMask) { defs += "#define QM_MASK\n"; }
      if (detail) { defs += "#define QM_DETAIL\n"; }
      const uses = (t) => Boolean(P) && Object.values(P).some((v) => typeof v === "string" && v.includes(t));
      sh.vertexShader = sh.vertexShader.replace("#include <common>", `#include <common>\n${defs}#ifdef QM_DETAIL\nuniform mat4 uQmFrame; varying vec2 vQmFrame;\n#endif\n${still ? "varying vec3 vQmStillP; varying vec3 vQmStillN;" + (detail || (P && P.vertexPars.includes("uQmFrame;")) ? "" : " uniform mat4 uQmFrame;") : ""}\n${worn ? "attribute float _ao; varying float vQmAo;" : ""}\n${P ? P.vertexPars : ""}`)
        .replace("#include <worldpos_vertex>", `#include <worldpos_vertex>\n${still ? "\tvQmStillP = ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).xyz; vQmStillN = normalize( ( uQmFrame * vec4( inverseTransformDirection( normalize( normalMatrix * normal ), viewMatrix ), 0.0 ) ).xyz );\n" : ""}${worn ? "\tvQmAo = _ao;\n" : ""}${P ? "\t" + P.vertexMain : ""}\n` + "#ifdef QM_DETAIL\n\tvQmFrame = ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).xz; // the frame's metres: x east, z south\n#endif");
      sh.fragmentShader = sh.fragmentShader.replace("#include <common>", `#include <common>
${defs}uniform vec3 uQmLmTint; uniform vec3 uQmFill; uniform float uQmDusk;
#ifdef QM_LM
uniform sampler2D uQmLm1; uniform sampler2D uQmLm2; uniform vec3 uQmLmK; uniform vec3 uQmLmR;
#endif
#ifdef QM_MASK
uniform sampler2D uQmM0; uniform sampler2D uQmM1; uniform sampler2D uQmM2; uniform vec3 uQmMK; uniform float uQmMFade;
#endif
#ifdef QM_DETAIL
uniform highp sampler2DArray uQmDetail; uniform sampler2D uQmDetailW; uniform vec3 uQmDetailTile; uniform vec4 uQmDetailBox; uniform mat4 uQmFrame; varying vec2 vQmFrame; vec2 qmGrit; float qmLoose;
vec3 qmTile( vec2 q, vec2 dx, vec2 dy, float tile, float layer ) { return textureGrad( uQmDetail, vec3( q / tile, layer ), dx / tile, dy / tile ).rgb - 0.5; }
#endif
${worn ? "varying float vQmAo;" : ""}
${still ? "varying vec3 vQmStillP; varying vec3 vQmStillN;" + QM_STILL_GLSL : ""}
${P ? `${uses("uQmSunF") ? "uniform vec3 uQmSunF;\n" : ""}${P.pars}\n${P.extra || ""}` : ""}`)
        .replace("#include <map_fragment>", `${P && P.sharper ? MAP_SHARPER : "#include <map_fragment>"}
${P ? P.albedo : ""}${street ? `
  // The distance of the wall plane from the pack origin is constant
  // across its triangles. Let each front weather a little differently.
  float plane = dot(vQmStillP.xz, vQmStillN.xz);
  float height = max(vQmStillP.y, 0.0);
  float age = sin(plane * 1.73) * 0.09 + sin(height * 1.6 + plane) * 0.035;
  float foot = 0.55 + 0.45 * smoothstep(0.0, 1.15, height);
  diffuseColor.rgb *= foot * (0.81 + age + 0.19 * smoothstep(0.0, 12.0, height));` : ""}
#ifdef QM_DETAIL
  {
    // what the ground's picture cannot hold (under a hand's breadth): the grain and the relief of its two surfaces, the sand's laid
    // twice, turned and at another size, so that no tile repeats, with grit over both; from afar each runs into its mean
    vec2 qmWuv = vec2( ( vQmFrame.x - uQmDetailBox.x ) / ( uQmDetailBox.y - uQmDetailBox.x ), ( uQmDetailBox.w + vQmFrame.y ) / ( uQmDetailBox.w - uQmDetailBox.z ) );
    vec3 qmW = all( greaterThanEqual( qmWuv, vec2( 0.0 ) ) ) && all( lessThanEqual( qmWuv, vec2( 1.0 ) ) ) ? texture2D( uQmDetailW, qmWuv ).rgb : vec3( 0.0 );
    const mat2 qmR = mat2( 0.796, 0.605, -0.605, 0.796 );
    vec2 qmP = vQmFrame; vec2 qmDx = dFdx( qmP ); vec2 qmDy = dFdy( qmP ); vec2 qmQ = qmR * qmP; vec2 qmEx = qmR * qmDx; vec2 qmEy = qmR * qmDy;
    float qmPx = sqrt( max( dot( qmDx, qmDx ), dot( qmDy, qmDy ) ) ); // metres a pixel spans: the grit is gone at a centimetre or two, the rest at a hand
    vec3 qmG = qmPx < 0.02 ? qmTile( qmP, qmDx, qmDy, uQmDetailTile.z, 2.0 ) : vec3( 0.0 );
    vec3 qmA = vec3( 0.0 ); vec3 qmB = vec3( 0.0 ); // the sand, the hard ground
    if ( qmW.r > 0.02 && qmPx < 0.2 ) { vec3 a = qmTile( qmP, qmDx, qmDy, uQmDetailTile.x, 0.0 ); vec3 b = qmTile( qmQ, qmEx, qmEy, uQmDetailTile.x * 2.37, 0.0 ); qmA = vec3( ( a.r + b.r * 0.6 ) * 0.65, a.gb * 0.55 + ( b.gb * qmR ) * 0.2 ) + qmG * vec3( 1.15, 0.8, 0.8 ); }
    if ( qmW.g > 0.02 && qmPx < 0.2 ) { vec3 a = qmTile( qmQ, qmEx, qmEy, uQmDetailTile.y, 1.0 ); qmB = vec3( a.r * 1.2, ( a.gb * qmR ) * 0.85 ) + qmG * vec3( 0.5, 0.4, 0.4 ); }
    // where the sand runs out, it lies in the hollows of the hard ground first
    qmLoose = qmW.r > 0.98 ? 1.0 : smoothstep( 0.30, 0.70, qmW.r - qmB.r * 0.9 * step( 0.02, qmW.r ) );
    // the picture comes in blocks of few colours, which tint wide, even ground green and pink: its light and dark stay, its colour is
    // held to the two that the ground has
    float qmL = dot( diffuseColor.rgb, vec3( 0.2126, 0.7152, 0.0722 ) ); // (worn, dusty sand is paler and duller, damp sand redder)
    vec3 qmTone = qmL * mix( vec3( 1.280, 0.933, 0.836 ), mix( vec3( 1.82, 0.80, 0.49 ), vec3( 1.42, 0.90, 0.75 ), smoothstep( 0.21, 0.42, qmL ) ), pow( clamp( ( diffuseColor.r / max( diffuseColor.b, 1e-3 ) - 1.80 ) / 1.2, 0.0, 1.0 ), 0.75 ) );
    diffuseColor.rgb = mix( diffuseColor.rgb, qmTone, 0.8 * qmW.b );
    vec3 qmD = mix( qmB * min( qmW.g * 1.25, 1.0 ), qmA, qmLoose );
    diffuseColor.rgb *= max( 1.0 + qmD.r * 2.0 * mix( vec3( 1.0, 1.0, 1.04 ), vec3( 0.86, 1.04, 1.16 ), qmLoose ), vec3( 0.2 ) );
    qmGrit = qmD.gb * 1.3;
  }
#endif`)
        .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>\n\tfloat qmGlass = ${glass ? "1.0 - smoothstep( 0.03, 0.08, dot( diffuseColor.rgb, vec3( 0.2126, 0.7152, 0.0722 ) ) )" : "0.0"};\n\troughnessFactor = mix( roughnessFactor, 0.3, qmGlass );\n\t${detail ? "roughnessFactor = mix( 0.94, 1.0, qmLoose );" : ""}${P ? P.rough : ""}`)
        .replace("#include <metalnessmap_fragment>", `#include <metalnessmap_fragment>\n\t${P && P.metal ? P.metal : ""}`)
        .replace("#include <emissivemap_fragment>", `#include <emissivemap_fragment>\n\t${P && P.glow ? P.glow : ""}`)
        .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>\n\t${P ? P.normal : ""}${detail ? "normal = normalize( normal - normalize( ( viewMatrix * vec4( vec3( qmGrit.x, 1e-4, qmGrit.y ) * mat3( uQmFrame ), 0.0 ) ).xyz ) * length( qmGrit ) );" : ""}`)
        .replace("#include <lights_physical_fragment>", `#include <lights_physical_fragment>${detail ? "\n\tmaterial.specularF90 *= mix( 0.22, 0.12, qmLoose ); // grit throws a low sun every way: a warm gleam, no glare" : ""}`)
        .replace("#include <lights_fragment_begin>", `float qmSunMask = 1.0;
#ifdef QM_MASK
  qmSunMask = mix( 1.0, dot( uQmMK, vec3( texture2D( uQmM0, vLightMapUv ).r, texture2D( uQmM1, vLightMapUv ).r, texture2D( uQmM2, vLightMapUv ).r ) ), uQmMFade );
#endif
${still ? `#ifdef QM_MASK
  if ( uQmMFade < 0.999 ) { qmSunMask *= mix( qmStillSun( vQmStillP, normalize( vQmStillN ) ), 1.0, uQmMFade ); }
#else
  qmSunMask *= qmStillSun( vQmStillP, normalize( vQmStillN ) );
#endif` : ""}
${P && P.sun ? P.sun : ""}
${maskChunk || "#include <lights_fragment_begin>"}`)
        .replace("#include <lights_fragment_maps>", `
            #if defined( RE_IndirectDiffuse )
              #ifdef QM_LM
              if ( uQmLmK.x + uQmLmK.y + uQmLmK.z > 0.0 ) {
                // the keyframes' baked bounce and sky: nothing else adds diffuse light here
                vec4 qmA = texture2D( lightMap, vLightMapUv ); vec4 qmB = texture2D( uQmLm1, vLightMapUv ); vec4 qmC = texture2D( uQmLm2, vLightMapUv );
                irradiance = ( qmA.rgb * qmA.a * uQmLmR.x * uQmLmK.x + qmB.rgb * qmB.a * uQmLmR.y * uQmLmK.y + qmC.rgb * qmC.a * uQmLmR.z * uQmLmK.z ) * uQmLmTint * uQmFill;
                iblIrradiance = vec3( 0.0 );
              } else {
              #endif
                #if defined( USE_ENVMAP ) && defined( STANDARD ) && defined( ENVMAP_TYPE_PMREM )
                  iblIrradiance += getIBLIrradiance( geometryNormal );
                #endif
              #ifdef QM_LM
              }
              #endif
              #if NUM_LIGHT_PROBE_GRIDS > 0
                if ( probeGrid >= 0 ) iblIrradiance = vec3( 0.0 ); // inside the grid, the grid is the diffuse light (real-env.js)
              #endif
              ${P ? `irradiance *= ${P.ao}; iblIrradiance *= ${P.ao};` : ""}
              ${role === "statue" || role === "thing" ? "irradiance *= uQmDusk; iblIrradiance *= uQmDusk;" : ""}
            #endif
            #if defined( USE_ENVMAP ) && defined( RE_IndirectSpecular )
              radiance += getIBLRadiance( geometryViewDir, geometryNormal, material.roughness ) * ( 1.0 - 0.65 * qmGlass ) * ${P ? P.ao : "1.0"}; // (a pane mostly faces the houses across, not the open sky)
              ${part === "panes" ? `{ // the modelled panes: the open sky only where the reflection climbs to it, else the houses across, lit as this one is
                float qmUp = inverseTransformDirection( reflect( - geometryViewDir, geometryNormal ), viewMatrix ).y;
                radiance = mix( radiance, mix( irradiance * 0.11, radiance * 1.9, smoothstep( 0.02, 0.34, qmUp ) ), qmPaneGlass );
              }` : ""}
            #endif`);
    };
    mat.customProgramCacheKey = () => `twin-lit-${flags}${street ? "-street" : ""}`;
    if (useLm) { litSets.push({ ...set, useMask, u, mat }); }
    mat.userData.pictures = [...(useLm ? set.lm : []), ...(useMask ? set.mask : []), ...(detail || [])]; // sent to the GPU before it is drawn
    src.dispose();
    return keep(packAir(mat, `twin-lit-${flags}`));
  }
  // the column (and a statue without its own texture): the place's own stone, lit
  let stoneMat = null;
  function litStone() {
    if (!stoneMat) { stoneMat = (typeof stone === "function" ? stone() : stone) || keep(air(new THREE.MeshStandardMaterial({ color: 0xcfc4b3, roughness: 0.85 }), "twin-stone")); }
    return stoneMat;
  }

  const LIT = new Set(["ground", "ortho", "facade", "statue", "column"]); const TREADS = new Set(["ground", "ortho"]);
  // Each near model counts twice: its file has arrived, then its pictures and materials are in.
  let steps = 0, total = 0, report = null;
  function advance() {
    steps += 1;
    report?.(steps / total);
  }
  async function loadChunk(chunk) {
    const url = new URL(chunk.file, base);
    const buffer = await fetchChecked(url.href, chunk.sha256);
    loaded.bytes += buffer.byteLength;
    if (LIT.has(chunk.role)) { advance(); }
    // Leave lettering out of BC1. Without hardware blocks budget fewer pixels per atlas.
    const near = LIT.has(chunk.role);
    const encode = compact ? (view, type) => inBlocks(view, type, near ? 1024 : 512) : inBlocks;
    const plain = chunk.role === "statue" || (local && TREADS.has(chunk.role));
    const loader = bytesImages(new GLTFLoader(), plain ? null : encode, compact ? (near ? 384 : 192) : 0);
    const gltf = await loader.parseAsync(buffer, new URL("./", url).href);
    const root = gltf.scene;
    root.name = chunk.file;
    const role = chunk.role;
    const meshes = [];
    root.traverse((o) => { if (o.isMesh) { meshes.push(o); } });
    if (TREADS.has(role) && !meshes.length) { throw new Error("Empty ground model"); }
    for (const o of meshes) {
      // every surface needs normals: the lit ones for the sun, the photographed ones for their relighting
      if (!o.geometry.attributes.normal) { await arrivals.work(() => o.geometry.computeVertexNormals(), LIT.has(role) ? 2 : 0); }
      const srcs = Array.isArray(o.material) ? o.material : [o.material];
      const made = [];
      for (const src of srcs) { made.push(LIT.has(role) ? await litMaterial(src, chunk, o.geometry) : unlit(src, role, chunk.file)); }
      o.material = Array.isArray(o.material) ? made : made[0];
      // the ground takes the shadows of who walks there; what stands upright has its own from the baked and the still maps
      // (a low sun grazes a wall, and the realtime map would shade it with itself)
      o.receiveShadow = TREADS.has(role);
      if (srcs[0].name === "statue-stone") { screens.push(o); }
      if (TREADS.has(role)) { floors.push(o); }
      if (role === "ring" && srcs[0].name !== "ring-house") { lanes.add(o); }
      o.castShadow = (role === "hero" || role === "facade" || role === "statue" || role === "column") && !/^facade-/.test(srcs[0].name); // (not the panes, set back in their walls, nor the railings, too fine)
      o.updateMatrix(); o.matrixAutoUpdate = false; // static: its own transform fixed once
      if (o.castShadow && role === "facade" && o.geometry.index) { // (its large triangles alone in the shadow pass)
        const big = await arrivals.work(() => largeFirst(o.geometry, o.getWorldScale(new THREE.Vector3()).toArray()), 1);
        if (big) { o.onBeforeShadow = () => { o.geometry.setDrawRange(0, big); }; o.onAfterShadow = () => { o.geometry.setDrawRange(0, Infinity); }; }
      }
      if (role === "facade") { twin.shop?.module.openFront(twin.shop, o); }
      if (!TREADS.has(role) && !screens.includes(o)) { staticGeometry(o.geometry); }
      keep(o.geometry);
      const idx = o.geometry.index; loaded.triangles += (idx ? idx.count : o.geometry.attributes.position.count) / 3;
      if (o.castShadow) { shadowCasters.push(o); }
      if (o.castShadow || (role === "ring" && srcs[0].name === "ring-house")) { casts.push({ mesh: o, wide: role !== "statue" && role !== "column" }); }
    }
    root.updateMatrixWorld(true);
    if (role === "ring" || role === "backdrop" || role === "skyline" || role === "far") { bakeHidden.push(root); }
    solids.push({ root, layer: role === "far" ? null : role === "ground" || role === "ortho" ? "floor" : "top" });
    root.visible = false; // until its pictures and shaders are ready (arrivals.bring)
    group.add(root);
    loaded.chunks += 1;
    if (LIT.has(role)) { advance(); }
    if (role === "column") { loaded.columns += 1; }
    if (role === "statue") { loaded.statues += 1; }
    if (role === "facade") { loaded.facades += 1; }
    return root;
  }

  /* under(point) → how high the ground is there, in metres over the plaza's own level (a world point; undefined: not in yet; null:
     no ground there): the photographed square rises and falls by a few hands, and people stand on it */
  function under(point, slope) {
    if (slope) { slope.x = slope.z = 0; }
    if (!floored) { return undefined; }
    if (grid && !local) {
      site.worldToLocal(foot.copy(point));
      const h = paving.top(foot.x, foot.z, palace?.ceiling(foot.x, foot.z), slope);
      if (Number.isFinite(h)) {
        if (slope) {
          foot.set(slope.x, 0, slope.z).applyQuaternion(site.quaternion);
          slope.x = foot.x; slope.z = foot.z;
        }
        return h;
      }
    }
    for (const o of floors) {
      if (!o.geometry.boundingBox) { o.geometry.computeBoundingBox(); }
      const b = o.geometry.boundingBox; foot.copy(point).applyMatrix4(toMesh.copy(o.matrixWorld).invert());
      if (foot.x < b.min.x || foot.x > b.max.x || foot.z < b.min.z || foot.z > b.max.z) { continue; }
      const y = heightOn(o.geometry, foot.x, foot.z, slope, o.matrixWorld);
      if (y === null) { continue; }
      foot.y = y;
      return site.worldToLocal(o.localToWorld(foot)).y;
    }
    return null;
  }
  /* hides(point, key) → whether the monument's stone stands between the camera and a point of the scene (a name or a
     count is drawn over everything: it goes with whoever it belongs to). Asked again, by key, every few frames, and at once
     in turns of two while the camera moves */
  const screens = []; // the monument's stone
  const asked = new Map(); let tick = 0;
  const eye = new THREE.Vector3(); const line = new THREE.Raycaster(); let eyeTick = -1; let moved = 0; // the frame the camera last moved in
  function hides(point, key) {
    if (!screens.length || !viewer) { return false; }
    let a = asked.get(key);
    if (!a) { a = { on: false, turn: asked.size % 5, at: -1 }; asked.set(key, a); }
    if (eyeTick !== tick) { line.ray.origin.copy(eye); viewer.getWorldPosition(eye); if (eye.distanceToSquared(line.ray.origin) > 1e-6) { moved = tick; } eyeTick = tick; }
    if (a.at >= moved ? (tick + a.turn) % 5 !== 0 : a.at >= 0 && tick - a.at < 2) { return a.on; }
    line.ray.origin.copy(eye); line.ray.direction.copy(point).sub(eye); line.far = line.ray.direction.length(); line.ray.direction.normalize();
    a.at = tick; a.on = line.intersectObjects(screens, false).length > 0;
    return a.on;
  }

  // what casts in the still maps, once the near place and its trees (and later the ring) stand
  const casts = []; // { mesh, wide }
  function castStill(plants) { // → a promise: the maps are in use
    if (!still || !pack) { return; }
    group.updateMatrixWorld(true);
    const inv = new THREE.Matrix4().copy(group.matrixWorld).invert();
    const list = casts.map(({ mesh, wide }) => ({ geometry: mesh.geometry, matrix: new THREE.Matrix4().multiplyMatrices(inv, mesh.matrixWorld), wide }));
    for (const p of plants || []) { list.push({ geometry: p.geometry, material: p.material, instances: p.instances, matrix: new THREE.Matrix4().multiplyMatrices(inv, p.matrixWorld), wide: false }); }
    still.set(list);
    const h = pack.treesWithin || [-200, 170, -145, 115]; const [ax, az] = pack.anchor ? [pack.anchor.e, -pack.anchor.n] : [0, 0];
    still.region([Math.max(h[0], ax - 330) , Math.min(h[1], ax + 260), Math.max(-h[3], az - 260), Math.min(-h[2], az + 280), 42], [ax - 700, ax + 640, az - 660, az + 680, 60]);
    return aimStill();
  }
  function aimStill() { return still ? still.aim(SUN_F.value) : null; }

  // the ground under the anchor: the group rests so it is at y = 0 there (people stand on it)
  function settleOnGround(grounds) {
    if (!grounds.length) { return; }
    group.updateMatrixWorld(true);
    const ray = new THREE.Raycaster(new THREE.Vector3(0, 500, 0).applyMatrix4(site.matrixWorld), new THREE.Vector3(0, -1, 0));
    const hit = ray.intersectObjects(grounds, true)[0];
    if (hit) { group.position.y -= site.worldToLocal(hit.point.clone()).y; group.updateMatrixWorld(true); }
  }

  // the inventory's trees (and the crowns the LiDAR found) where the build cut the photographed ones
  // out, on their own ground (the frame's heights, after the group has settled)
  const grown = []; // { e, n, y, height, radius } in the frame, for the camera's grid
  async function loadTrees() {
    if (!pack || !pack.trees) { return []; }
    const url = new URL(pack.trees, base).href;
    let doc;
    if (local) {
      const bytes = await fetchChecked(url, pack.sums.get(pack.trees));
      doc = JSON.parse(new TextDecoder().decode(bytes));
    } else {
      const r = await fetch(url, { cache: "no-cache", credentials: "same-origin" });
      if (!r.ok) { throw new Error(`${r.status} for ${pack.trees}`); }
      doc = await r.json();
    }
    const out = [];
    for (const t of treesIn(Array.isArray(doc) ? doc : doc && doc.trees, pack.treesWithin)) {
      const [x, z] = frame.toSite(t.e, t.n);
      const y = finite(t.ground_y) ? t.ground_y + group.position.y : 0;
      const kind = crownFor(t.genus || t.species, t.height, hashString(`${Math.round(t.e)}:${Math.round(t.n)}`));
      if (!kind) { continue; }
      const sp = CROWNS[kind];
      const tall = finite(t.height) && t.height > 0 ? Math.max(0.6, Math.min(1.5, t.height / sp.height)) : 1;
      const wide = finite(t.crown_d) && t.crown_d > 0 ? Math.max(0.62 * tall, Math.min((kind === "plane" ? 1.12 : 1.45) * tall, t.crown_d / sp.width)) : tall; // (never a pole, never a plate)
      out.push({ x, y, z, kind, wide, tall });
      grown.push({ e: t.e, n: t.n, y: finite(t.ground_y) ? t.ground_y : 0, height: sp.height * tall, radius: Math.max(2, (sp.width * wide) / 2) });
    }
    loaded.trees = out.length;
    return out;
  }

  async function loadAttribution() {
    if (!pack || !pack.attribution) { return; }
    const r = await fetch(new URL(pack.attribution, base).href, { cache: "no-cache", credentials: "same-origin" });
    if (!r.ok) { throw new Error(`${r.status} for ${pack.attribution}`); }
    attribution = readAttribution(await r.text());
  }

  let failed = null;
  const manifest = local ? Promise.resolve(twin.pack) :
    fetch(new URL("pack.json", base).href, { cache: "no-cache", credentials: "same-origin" })
      .then(async (r) => {
        if (!r.ok) { throw new Error("No twin pack"); }
        return readPack(await r.json(), S.name);
      });
  const packReady = manifest.then((data) => {
      pack = data;
      ex = pack.exposure;
      loaded.keyframes = pack.keyframes.length;
      frame = siteFrame(S, pack);
      framed = true; // the frame may turn (north_deg): the sun is aimed again
      group.rotation.y = frame.yaw;
      group.position.set(-frame.anchor[0], 0, -frame.anchor[1]);
      group.updateMatrixWorld(true);
      return pack;
    });
  // the near chunks first (what stands round the plaza, on its ground), each drawn once its pictures and
  // shaders are ready, then the rest of the town
  const loadBatch = (list) => Promise.all(list.map((c) => loadChunk(c).then((root) => ({ c, root })).catch((e) => { loaded.failed += 1; warn("twin: chunk", c.file, e.message); return null; }))).then((all) => all.filter(Boolean));
  // Limit the number of full-size source images being decoded at once.
  function chunksOf(list) {
    if (!compact) { return loadBatch(list); }
    return loadPairs(list);
  }
  async function loadPairs(list) {
    const roots = [];
    for (let i = 0; i < list.length; i += 2) { roots.push(...await loadBatch(list.slice(i, i + 2))); }
    return roots;
  }
  // the square's own things, where the pack has them (a balustrade, lamps, benches: real-twin-things.js), once the place round
  // them stands; lit as the monument is, and casting in the near still map
  let things = null, parking = null;
  async function furnish() {
    if (!pack.things) { return; }
    const checked = (path) => fetchChecked(new URL(path, base).href, pack.sums.get(path));
    const doc = JSON.parse(new TextDecoder().decode(await checked(pack.things)));
    season?.fixtures(doc);
    parking = bicycleParking(doc, frame, group.position.y);
    if (doc.embedded) { return; }
    const { buildThings } = await import("./real-twin-things.js");
    const made = await buildThings({
      THREE, doc, work: arrivals.work, seed: 7,
      load: async (path) => (await bytesImages(new GLTFLoader(), inBlocks, compact ? 256 : 0).parseAsync(await checked(path), new URL("./", new URL(path, base)).href)).scene,
      lit: (material, geometry) => litMaterial(material, { role: "thing" }, geometry),
    });
    things = made; made.setHour(hour());
    for (const mesh of made.casts) {
      staticGeometry(mesh.geometry);
      solids.push({ root: mesh, layer: "fixture" });
      casts.push({ mesh, wide: false });
    }
    made.group.visible = false; group.add(made.group); made.group.updateMatrixWorld(true);
    await arrivals.bring(made.group, 0); await arrivals.work(() => castStill(plants), 0);
  }
  // the walls that face into their own rooms are turned out to the street, and the bare ones of low houses get their windows
  // (real-twin-walls.js); a square built on this computer gives every front its own
  async function putRight(list, dressed) {
    const parts = []; const chunk = new Map(); group.updateMatrixWorld(true);
    for (const x of list) {
      const meshes = []; x.root.traverse((o) => { if (o.isMesh && o.geometry.index && !lanes.has(o)) { meshes.push(o); chunk.set(o, x.c); } });
      parts.push(...await arrivals.work(() => surveyed(meshes, FRAME.value), 2));
    }
    const roofs = await arrivals.work(() => roofsOver(parts), 2); const roof = roofs.over;
    for (const part of parts) { await arrivals.work(() => roofs.lay(part), 2); }
    for (const part of parts) { loaded.turned = (loaded.turned || 0) + await arrivals.work(() => turnOut([part], roof), 2); }
    if (!dressed) { return []; }
    const windows = await arrivals.work(() => windowsOf(parts.filter((x) => x.g.attributes._kind)), 2);
    const made = new THREE.Group(); made.name = "low-houses"; made.visible = false;
    for (const part of parts.filter((x) => !x.g.attributes._kind)) {
      const low = await arrivals.work(() => dressLow(part, windows, roof), 2);
      for (const [name, data] of low ? [["facade-panes", low.panes], ["facade-trim", low.trim]] : []) {
        if (!data.position.length) { continue; }
        const g = keep(new THREE.BufferGeometry()); g.setIndex(data.index);
        for (const [key, size] of [["position", 3], ["normal", 3], ["uv1", 2], ["_at", 4], ["_look", 4], ["_kind", 4]]) { g.setAttribute(key, new THREE.Float32BufferAttribute(data[key.replace("_", "")], size)); }
        staticGeometry(g);
        const o = new THREE.Mesh(g, await litMaterial(new THREE.MeshStandardMaterial({ name, roughness: 0.5 }), chunk.get(part.mesh), g));
        o.updateMatrix(); o.matrixAutoUpdate = false; made.add(o);
      }
    }
    group.add(made); made.updateMatrixWorld(true);
    return [made];
  }
  const near = packReady.then(async () => {
    const files = pack.chunks.filter((c) => LIT.has(c.role));
    total = files.length * 2;
    const roots = await chunksOf(files);
    if (loaded.failed || !roots.some((x) => TREADS.has(x.c.role))) { throw new Error("Incomplete place"); }
    settleOnGround(roots.filter((x) => x.c.role === "ground" || x.c.role === "ortho").map((x) => x.root));
    FRAME.value.copy(group.matrixWorld).invert(); floored = true;
    if (way) {
      keep(way.ensureMask().texture);
      wayGroup = way.buildMeshes({ air, keep });
      if (compact) { wayGroup.traverse(o => { if (o.isMesh) { staticGeometry(o.geometry); } }); }
      way.setHour(hour());
      wayGroup.visible = false;
      group.add(wayGroup);
      wayGroup.updateMatrixWorld(true);
    }
    palace?.attach(group);
    if (palace) { bakeHidden.push(palace.root); }
    if (lift) {
      cable = twin.cable.build(lift, group, { keep, lamps: LAMP, winter: Boolean(season), compact });
      bakeHidden.push(cable.root);
    }
    if (!local && S.fronts) {
      const fronts = palace ? { ...S.fronts, rows: S.fronts.rows.filter(([a, b, c, d]) =>
        palace.distance((a + c) / 2, (b + d) / 2) < 0) } : S.fronts;
      wayFronts = createWayFronts(fronts, {
        limits: S.limits || null,
        air, keep: item => { if (item.isBufferGeometry) { staticGeometry(item); } return keep(item); },
        work: arrivals.work, bring: arrivals.bring,
        light: { ...PHOTO, ...STILL, uQmFrame: FRAME, uQmSunF: SUN_F, uQmLamp: LAMP, stillGlsl: QM_STILL_GLSL },
      });
      if (wayFronts) {
        wayFronts.buildNear();
        wayFronts.setHour(hour());
        bakeHidden.push(wayFronts.group);
        wayFronts.group.visible = false;
        group.add(wayFronts.group);
        wayFronts.group.updateMatrixWorld(true);
      }
    }
    if (hall) {
      hall.attach({ group, arrivals, keep, frameUniform: FRAME });
    }
    const low = await putRight(roots.filter((x) => x.c.role === "facade"), !local);
    relight();
    await arrivals.work(() => castStill(null), 2);
    await Promise.all([...roots.map((x) => x.root), ...low, ...(wayGroup ? [wayGroup] : []), ...(wayFronts ? [wayFronts.group] : [])].map((root) => arrivals.bring(root, 2)));
  }).catch(incomplete);
  const ready = near.then(async () => {
    if (failed) { return; }
    const credits = local ? null : loadAttribution().catch((e) => { warn("twin: attribution", e.message); });
    // the rise's coarse tiles are not drawn yet
    const rest = await chunksOf(pack.chunks.filter((c) => !LIT.has(c.role) && c.role !== "rise"));
    await putRight(rest.filter((x) => x.c.role === "ring"), false);
    await Promise.all(rest.map((x) => arrivals.bring(x.root, 0)));
    await arrivals.work(() => castStill(plants), 0);
    if (local) { await furnish(); }
    else { await furnish().catch((e) => { warn("twin: things", e.message); }); }
    if (packer) { packer.stop(); } // (a light map or mask wanted later starts it again)
    if (wayFronts) {
      await wayFronts.buildRest();
      if (viewer) { wayFronts.frame(viewer); }
    }
    await credits;
    if (loaded.failed) { throw new Error("Incomplete place"); }
  }).catch(incomplete);
  const trees = near.then(() => (failed ? [] : loadTrees())).catch((e) => { if (local) { incomplete(e); } else { warn("twin: trees", e.message); } return []; });

  /* the light now: the exposure, the photographs' relighting, the lightmaps' blend */
  const q = new THREE.Quaternion();
  const worldDir = (v, az, el) => { const d = frame.sunSite(az, el); site.getWorldQuaternion(q); return v.set(d[0], d[1], d[2]).applyQuaternion(q).normalize(); };
  const night = () => 1 - smooth(-5, 1.5, sun.elevation); // how far the lamps are lit
  const hour = () => ({ elevation: sun.elevation, night: night(), lamp: LAMP.value });
  let blendNote = null;
  let relit = null; // light maps on their way, then lit again
  let plants = null; // the grown trees' shapes for the still maps
  // the trees themselves, in the light of the houses (real-twin-trees.js): ctx as the look's own plants take it
  function grow(ctx) { return createTwinTrees({ ...ctx, compact, staticGeometry, air: packAir, light: { uniforms: { ...PHOTO, ...STILL, uQmFrame: FRAME }, sun: sunSite } }); }
  // the trees stand: they cast in the still maps too
  function planted(list) { plants = list; return castStill(plants); }
  let shadePending = false;
  function refreshTrees() {
    if (!plants || shadePending) { return; }
    shadePending = true;
    queueMicrotask(() => {
      shadePending = false;
      if (plants) { castStill(plants); }
    });
  }
  function relight() {
    lit = exposureAt(sun.elevation, ex, toneExposure);
    if (local) {
      // Keep the low sun warm past sunrise. The same light reaches the
      // leaves, the walkers and the white balance of the baked bounce.
      const warm = smooth(8, 22, sun.elevation) * (1 - smooth(38, 60, sun.elevation));
      lit.color[1] *= 1 - 0.065 * warm;
      lit.color[2] *= 1 - 0.18 * warm;
    }
    const p = ex.photo;
    worldDir(PHOTO.uQmSunW.value, sun.azimuth, Math.max(sun.elevation, 0));
    worldDir(PHOTO.uQmCapW.value, p.captureAzimuth, p.captureElevation);
    { const a = sun.azimuth * RAD; const e = Math.max(sun.elevation, 0) * RAD; SUN_F.value.set(Math.sin(a) * Math.cos(e), Math.sin(e), -Math.cos(a) * Math.cos(e)); } // east, up, south
    PHOTO.uQmLow.value = 1 - smooth(14, 25, sun.elevation);
    worldDir(PHOTO.uQmSideW.value, sun.azimuth + (sun.azimuth > 180 ? -78 : 78), 14); // from the south side, where the square sees it
    PHOTO.uQmSunC.value.setRGB(lit.color[0], lit.color[1], lit.color[2]).multiplyScalar(lit.intensity * p.sunShare);
    PHOTO.uQmSky.value.setRGB(lit.sky, lit.sky, lit.sky);
    PHOTO.uQmCapR.value = p.captureSky;
    const capUp = Math.sin(p.captureElevation * RAD) + p.captureSky; // the capture's light on a flat, sunlit surface
    PHOTO.uQmScale.value = (p.albedoScale * capUp) / Math.PI;
    PHOTO.uQmCapFloor.value = capUp / Math.max(1, p.maxLift);
    PHOTO.uQmCapB.value = p.groundAlbedo * capUp; // the plaza's bounce at capture onto what faces down and sideways
    // the baked sun bounce takes half the sun's colour, kept at its brightness (the white balance of
    // a camera in the evening: warm light, not purple shade)
    const c = lit.color; const tint = [0.5 + 0.5 * c[0], 0.5 + 0.5 * c[1], 0.5 + 0.5 * c[2]];
    const l = LUMA[0] * tint[0] + LUMA[1] * tint[1] + LUMA[2] * tint[2];
    LM_TINT.value.setRGB(tint[0] / l, tint[1] / l, tint[2] / l);
    PHOTO.uQmBounce.value.copy(LM_TINT.value).multiplyScalar(p.groundAlbedo * lit.card); // the plaza's bounce now
    const lampsOn = season ? 1 - smooth(-1, 7, sun.elevation) : night();
    LAMP.value = lampsOn * ((0.18 * lit.card) / Math.PI) * (season ? 52 : 24);
    STONE.value = 0.36 + 0.64 * smooth(-4, 7, sun.elevation);
    if (things) { things.setHour(hour()); }
    if (way) { way.setHour(hour()); }
    if (wayFronts) { wayFronts.setHour(hour()); }
    { const low = 1 - smooth(14, 34, sun.elevation); const k = eveningShare(sun.elevation); FILL.value.setRGB(1 + k * (0.50 + 0.45 * low), 1 + k * (0.46 + 0.26 * low), 1 + k * (0.40 + 0.02 * low)); }
    const lamps = 1 + 1.3 * (1 - eveningShare(sun.elevation)); // after dark the streets and fronts have their lamps besides the sky's glow
    let missing = null;
    for (const s of litSets) {
      const more = wanted(s, s.useMask);
      if (more) { (missing = missing || []).push(more); if (s.shown) { continue; } } // the last hour's light holds until the next one's is in
      s.shown = true;
      const keys = s.maps.map((m) => pack.keyframes[m.key]);
      const b = leftOf(s);
      const slot = (j) => b.slots[j] || null;
      const tex = (j, list) => (slot(j) && list[slot(j).i]) || (b.slots.length && list[b.slots[0].i]) || list.find(Boolean) || (list === s.lm ? BLANK : OPEN);
      s.mat.lightMap = tex(0, s.lm); s.u.uQmLm1.value = tex(1, s.lm); s.u.uQmLm2.value = tex(2, s.lm);
      s.u.uQmLmK.value.set(...[0, 1, 2].map((j) => (slot(j) && s.lm[slot(j).i] ? slot(j).w * slot(j).gain * lamps : 0)));
      s.u.uQmLmR.value.set(...[0, 1, 2].map((j) => (slot(j) ? s.maps[slot(j).i].range : 1)));
      if (s.useMask) {
        s.u.uQmM0.value = tex(0, s.mask); s.u.uQmM1.value = tex(1, s.mask); s.u.uQmM2.value = tex(2, s.mask);
        s.u.uQmMK.value.set(...[0, 1, 2].map((j) => (slot(j) ? slot(j).w : 0)));
        s.u.uQmMFade.value = b.fade;
      }
      blendNote = b.slots.map((x) => `${keys[x.i].id}:${x.w.toFixed(2)}`).join(" ") + ` fade ${b.fade.toFixed(2)}`;
    }
    if (missing && !relit) { relit = Promise.all(missing).then(() => { relit = null; relight(); }); }
  }
  // the light meter on the frame's last pass (post), once a frame; it opens nothing at night
  let meter = null;
  let lastWalker = null;
  let fillCredits = null;
  function noteWalker(wx, wz, onFoot = true) {
    lastWalker = { x: wx, z: wz, onFoot };
  }
  function stepHall(walk, dt, onFoot = true) {
    if (!hall || !walk) { return; }
    noteWalker(walk.x, walk.z, onFoot);
    const parentMat = site.parent ? site.parent.matrixWorld : site.matrixWorld;
    point.set(walk.x, 0, walk.z).applyMatrix4(parentMat).applyMatrix4(FRAME.value);
    hall.step(dt, { x: point.x, y: hall?.height(point.x, point.z) ?? 0, z: point.z }, onFoot);
  }
  function enclosure(worldPt) {
    if ((!hall && !palace) || !worldPt || !floored) { return 0; }
    point.copy(worldPt).applyMatrix4(FRAME.value);
    return Math.max(hall?.enclosure(point.x, point.y, point.z) || 0, palace?.enclosure(point.x, point.y, point.z) || 0);
  }
  function look(post, k, indoors) {
    if (palace) { palace.target = post.sceneRT; }
    if (wayFronts && viewer) { wayFronts.frame(viewer); }
    if (!meter) { meter = createMeter({ renderer, post }); }
    let anchor = meterAnchor(lit.card), share = indoors ? 0 : smooth(-6, 0, sun.elevation);
    if (hall && viewer && !indoors) {
      viewer.getWorldPosition(point);
      point.applyMatrix4(FRAME.value);
      ({ anchor, share } = hall.meterTarget(point, anchor, share));
    }
    meter.look({ anchor, share, k });
    tick += 1;
    countFrame?.();
  }
  // once a frame
  function live(dt, reduced, extraHide = null) {
    if (things) { things.update(dt, reduced || compact); }
    if (cable) {
      if (viewer) { viewer.getWorldPosition(point).applyMatrix4(FRAME.value); }
      cable.frame(dt, reduced, point);
    }
    if (hall || palace) {
      let camPack = null;
      if (viewer) {
        viewer.getWorldPosition(point);
        point.applyMatrix4(FRAME.value);
        camPack = { x: point.x, y: point.y, z: point.z };
      }
      let wPack = null;
      if (lastWalker) {
        const parentMat = site.parent ? site.parent.matrixWorld : site.matrixWorld;
        point.set(lastWalker.x, 0, lastWalker.z).applyMatrix4(parentMat).applyMatrix4(FRAME.value);
        wPack = { x: point.x, y: hall?.height(point.x, point.z) ?? 0, z: point.z };
      }
      palace?.live(dt, reduced, camPack, wPack, light(), viewer);
      hall?.live({
        dt, walkerPack: wPack, onFoot: lastWalker ? lastWalker.onFoot : true,
        cameraPack: camPack, light: light(), frameMatrix: FRAME.value,
        exterior: [...group.children, ...(extraHide || [])],
        onCredits: () => fillCredits?.(),
      });
    }
  }
  function light() {
    return { azimuth: sun.azimuth, elevation: sun.elevation, night: night(),
      lamp: LAMP.value, ...lit };
  }
  relight();
  function sunSite(out) { const v = frame.sunSite(sun.azimuth, sun.elevation); return out.set(v[0], v[1], v[2]).normalize(); }
  // Reuse the clock's lighting update for a new preset, without rebuilding the scene.
  function setTime(at) {
    twin.at = at;
    sunAt = now(); sun = solarPosition(sunAt, S.lat, S.lon); clock();
    framed = true;
  }
  // A step of the clock → 0 (nothing new), 1 (the sun or the frame moved: light it again) or 2 (and
  // it has moved more than about 2 degrees since the probe grid was baked: bake it again). The sun
  // follows real time, looked up at most every 10 s; a held instant (twinAt) never moves it.
  let checked = performance.now();
  function step() {
    let moved = framed ? 1 : 0;
    framed = false;
    const t = performance.now();
    if (twin.at === null && t - checked >= 10000) {
      checked = t;
      sunAt = now(); sun = solarPosition(sunAt, S.lat, S.lon); clock();
      moved = 1;
    }
    if (moved) { relight(); aimStill(); }
    if (!moved || !bakedSun) { return moved; }
    const v = frame.sunSite(sun.azimuth, sun.elevation);
    return v[0] * bakedSun[0] + v[1] * bakedSun[1] + v[2] * bakedSun[2] < Math.cos(2 * RAD) ? 2 : 1;
  }
  function baked() { bakedSun = frame.sunSite(sun.azimuth, sun.elevation); }
  /* aloft(height, air) → whether the camera is high above the place (its height in metres; air: the fog's
     colour now): from there the chunks cast no realtime shadows (the cascades reach 160 m; the baked
     masks hold the shadows) and the coarse outer rings fade into the haze */
  let high = false;
  function aloft(height, air) {
    PHOTO.uQmMist.value.copy(air); PHOTO.uQmMistK.value = 0.62 * smooth(140, 480, height); // (beyond the straight houses only)
    const now_ = height > (high ? 230 : 260);
    if (now_ !== high) { high = now_; for (const o of shadowCasters) { o.castShadow = !high; } }
    return high;
  }

  /* the camera's room: an occupancy grid of the loaded place (frame metres, 4 m cells over 900 m
     round the anchor), then every camera move is checked against it (clampOrbit). Those cells are too
     wide for people: `street` is where they walk, on the rebuilt ground, as fine as the one grid of a
     square built here, and `city` the plan of the 900 m, for the area map. */
  let grid = null; const GRID_SLICE = 6000;
  let street = null, city = null;
  let stopGuard = null;
  const guardStats = { pulled: 0, lifted: 0, cells: 0 };
  // the rebuilt ground's reach, in the frame: [x0, z0, x1, z1]
  function floorBox() {
    const all = new THREE.Box3(), one = new THREE.Box3(), m = new THREE.Matrix4(), inv = new THREE.Matrix4().copy(group.matrixWorld).invert();
    for (const o of floors) { o.geometry.computeBoundingBox(); all.union(one.copy(o.geometry.boundingBox).applyMatrix4(m.multiplyMatrices(inv, o.matrixWorld))); }
    return [all.min.x, all.min.z, all.max.x, all.max.z];
  }
  // The ground's detail weight knows the square from the streets round it: sand (red) or its own hard ground (blue).
  function markSquare(g, cells, image, [e0, e1, n0, n1]) {
    const w = Math.round((e1 - e0) / g.cell), h = Math.round((n1 - n0) / g.cell);
    const i0 = Math.round((e0 - g.x0) / g.cell), j0 = Math.round((-n1 - g.z0) / g.cell);
    const ctx = Object.assign(document.createElement("canvas"), { width: w, height: h }).getContext("2d", { willReadFrequently: true });
    ctx.drawImage(image, 0, 0, w, h);
    const px = ctx.getImageData(0, 0, w, h).data;
    for (let j = 0; j < h; j++) {
      for (let i = 0; i < w; i++) {
        const k = (j + j0) * g.nx + i + i0, p = 4 * (j * w + i);
        if (cells[k] === CELL.ASPHALT && Math.max(px[p], px[p + 2]) > 110) { cells[k] = CELL.PAVED; }
      }
    }
  }
  async function buildGrid(estate) {
    const ways = way;
    const [ax, az] = pack && pack.anchor ? [pack.anchor.e, -pack.anchor.n] : [0, 0];
    let wx0 = ways ? Math.min(ax - 450, ways.box[0] - 110) : ax - 450;
    let wx1 = ways ? Math.max(ax + 450, ways.box[2] + 60) : ax + 450;
    let wz0 = ways ? Math.min(az - 450, ways.box[1] - 120) : az - 450;
    let wz1 = ways ? Math.max(az + 450, ways.box[3] + 60) : az + 450;
    if (hall) {
      wx0 = Math.min(wx0, hall.box[0] - 40); wx1 = Math.max(wx1, hall.box[2] + 40);
      wz0 = Math.min(wz0, hall.box[1] - 40); wz1 = Math.max(wz1, hall.box[3] + 40);
    }
    // Style 2 has small street furniture. Resolve a bench, not a four-metre block.
    const g = local ? makeGrid(-S.radius, S.radius, -S.radius, S.radius, 0.25)
      : makeGrid(wx0, wx1, wz0, wz1, 4);
    group.updateMatrixWorld(true);
    const box = local ? null : floorBox();
    // The orbit can reach the far side of an awning beyond the paving.
    const margin = STREET_VIEW;
    const walk = local ? g : makeGrid(box[0], box[2], box[1], box[3], 0.25);
    const plan = local ? null : makeGrid(wx0, wx1, wz0, wz1, ways ? 0.625 : 0.5);
    const both = local ? [g] : [g, walk], wide = local ? [] : [g];
    const base = new THREE.Box3();
    for (const o of floors) { base.expandByObject(o); }
    base.applyMatrix4(new THREE.Matrix4().copy(site.matrixWorld).invert());
    const u = new THREE.Vector3(), v = new THREE.Vector3(), w = new THREE.Vector3();
    const inv = new THREE.Matrix4().copy(group.matrixWorld).invert();
    const m = new THREE.Matrix4();
    const a = new THREE.Vector3(); const b = new THREE.Vector3(); const c = new THREE.Vector3();
    const meshes = [];
    for (const { root, layer } of solids) {
      const grove = /groves\./i.test(root.name);
      const ringTop = /\/(?:fourviere|vieux-lyon|quays)\./i.test(root.name);
      root.traverse((o) => { if (o.isMesh) { meshes.push([o, layer, grove, ringTop]); } });
    }
    for (const [o, layer, grove, ringTop] of meshes) {
      const pos = o.geometry.attributes.position; const idx = o.geometry.index;
      const n = idx ? idx.count : pos.count;
      for (let from = 0; from + 2 < n; from += GRID_SLICE * 3) { // a few thousand triangles at a time, between the frames
        await arrivals.work(() => {
          m.multiplyMatrices(inv, o.matrixWorld);
          for (let i = from; i + 2 < Math.min(n, from + GRID_SLICE * 3); i += 3) {
            const i0 = idx ? idx.getX(i) : i; const i1 = idx ? idx.getX(i + 1) : i + 1; const i2 = idx ? idx.getX(i + 2) : i + 2;
            a.fromBufferAttribute(pos, i0).applyMatrix4(m); b.fromBufferAttribute(pos, i1).applyMatrix4(m); c.fromBufferAttribute(pos, i2).applyMatrix4(m);
            // The map and camera face north. Movement uses site metres, including the anchor.
            if (layer) {
              u.copy(a).applyMatrix4(group.matrix);
              v.copy(b).applyMatrix4(group.matrix);
              w.copy(c).applyMatrix4(group.matrix);
              if (layer === "floor") {
                if (!local && !hall?.crosses(a, b, c) && !estate?.crosses(a, b, c)) { paving.add(u, v, w); }
                // A high riser in the ground mesh has a side as well as a tread.
                if (Math.max(u.y, v.y, w.y) - Math.min(u.y, v.y, w.y) > STEP &&
                    steep(u, v, w) && !ways?.crosses(a, b, c) && !hall?.crosses(a, b, c) && !estate?.crosses(a, b, c)) { stonework.add(u, v, w); }
              } else {
                const inBox = !box || (Math.max(u.y, v.y, w.y) > base.min.y &&
                  Math.min(u.y, v.y, w.y) < base.max.y + HEAD + STREET_VIEW &&
                  Math.max(a.x, b.x, c.x) >= box[0] - margin &&
                  Math.min(a.x, b.x, c.x) <= box[2] + margin &&
                  Math.max(a.z, b.z, c.z) >= box[1] - margin &&
                  Math.min(a.z, b.z, c.z) <= box[3] + margin);
                let besideWay = false;
                if (!inBox && ways && Math.max(a.x, b.x, c.x) >= ways.box[0] - margin &&
                    Math.min(a.x, b.x, c.x) <= ways.box[2] + margin &&
                    Math.max(a.z, b.z, c.z) >= ways.box[1] - margin &&
                    Math.min(a.z, b.z, c.z) <= ways.box[3] + margin) {
                  const mx = (a.x + b.x + c.x) / 3, mz = (a.z + b.z + c.z) / 3;
                  const span = Math.max(Math.hypot(a.x - mx, a.z - mz), Math.hypot(b.x - mx, b.z - mz), Math.hypot(c.x - mx, c.z - mz));
                  const wd = ways.distance(mx, mz, 0);
                  if (wd > -(span + margin)) {
                    const wy = ways.height(mx, mz) ?? Math.min(a.y, b.y, c.y);
                    besideWay = Math.max(a.y, b.y, c.y) > wy - 1 && Math.min(a.y, b.y, c.y) < wy + HEAD + STREET_VIEW;
                  }
                }
                if ((inBox || besideWay) && !ways?.crosses(a, b, c) && !hall?.crosses(a, b, c) && !estate?.crosses(a, b, c)) { stonework.add(u, v, w); }
              }
            }
            if (layer === "fixture") { continue; }
            if (plan && !grove) { gridDrape(plan, (layer === "floor" || lanes.has(o)) && !ringTop ? "floor" : "top", a, b, c); }
            if (!layer) { continue; }
            if (local && layer === "top") { markSolid(g, a, b, c); }
            for (const to of layer === "floor" ? both : wide) { gridAdd(to, layer, a.x, a.y, a.z, b.x, b.y, b.z, c.x, c.y, c.z); }
          }
        }, 0);
      }
    }
    // The eye sees crowns. Feet and wheels meet the individual trunks in the district.
    for (const t of grown) {
      const r = t.radius; const x = t.e; const z = -t.n; const y = t.y + t.height;
      gridAdd(g, "top", x - r, y, z - r, x + r, y, z + r, x - r, y, z + r);
    }
    if (local) {
      // Kerbs are painted into the paving, with no height. Sample the paving
      // rings from outside in so the sharpest one owns each cell.
      g.edge = new Uint8Array(g.floor.length);
      g.surface = new Uint8Array(g.floor.length);
      for (const o of floors) { await arrivals.work(() => markEdges(g, o), 1); }
    }
    if (way) {
      await arrivals.work(() => {
        way.addSurfaces(paving, stonework, group.matrix);
        way.carveGrid(g, plan);
      }, 0);
    }
    if (hall) {
      await arrivals.work(() => {
        hall.addSurfaces(paving, stonework, group.matrix);
        hall.carveGrid(g, plan);
      }, 0);
    }
    if (estate) { await arrivals.work(() => estate.survey(paving, stonework, group.matrix, g, plan)); }
    if (plan) {
      const cells = await arrivals.work(() => cityCells(plan, S.levels, box), 0);
      const square = pack.detail && await textures.get(pack.detail.weight.file);
      if (square) { await arrivals.work(() => markSquare(plan, cells, pavingImage || square.image, pack.detail.box), 0); }
      pavingImage?.close(); pavingImage = null;
      city = { x0: plan.x0, z0: plan.z0, cell: plan.cell, nx: plan.nx, nz: plan.nz, kinds: cells, limits: box };
    }
    // Water and painted edges still bound the street. Roof heights belong to the camera.
    street = { ...walk, top: null };
    if (cable) {
      stonework.mesh(cable.solid, { parent: group.matrix, base: -1 });
      await arrivals.work(() => cable.pave(paving), 0);
    }
    season?.plant({ camera: g, plan: city, group, grown, paving, stonework });
    if (surveyedBuffers) {
      for (const attribute of surveyedBuffers) { attribute.array = null; }
      surveyedBuffers = null;
    }
    guardStats.cells = g.top.reduce((k, v) => k + (v > -Infinity ? 1 : 0), 0);
    return g;
  }
  const point = new THREE.Vector3();
  function streetFog(camera, fog, scale, overhead) {
    if (!pack) { return; }
    group.worldToLocal(point.copy(camera));
    const reach = (p) => S.radius - Math.max(Math.abs(p.x), Math.abs(p.z));
    const start = S.radius - Math.max(Math.abs(pack.anchor.e), Math.abs(pack.anchor.n));
    const ratio = Math.max(0.5, reach(point)) / start;
    // The field can end behind the eye. Leave the street and the rider clear.
    const rise = overhead * Math.abs(point.y);
    fog.near = (Math.max(12, S.haze.near * 0.62 * ratio) + rise) * scale;
    fog.far = (Math.max(30, S.haze.far * ratio) + rise) * scale;
  }
  function clear(x, z, radius, boundsOnly = false, vehicle = false) {
    if (!grid) { return false; }
    // The walkers use the world's axes in metres, before the site's yaw.
    // Use the same world-to-pack transform as the ground lightmap.
    const parentMat = site.parent ? site.parent.matrixWorld : site.matrixWorld;
    point.set(x, 0, z).applyMatrix4(parentMat).applyMatrix4(FRAME.value);
    if (vehicle && (hall?.blocksVehicle(point.x, point.z, radius) || palace?.blocks(point.x, point.z, radius))) { return false; }
    const onSquare = clearGround(street, point.x, point.z, radius);
    const onWay = !onSquare && way ? way.clear(point.x, point.z, radius) : false;
    const onHall = !onSquare && !onWay && hall ? hall.clear(point.x, point.z, radius, vehicle) : false;
    if (!onSquare && !onWay && !onHall && !(palace?.distance(point.x, point.z, radius) >= 0)) { return false; }
    if (boundsOnly) { return true; }
    point.applyMatrix4(group.matrix);
    const y = local ? 0 : paving.top(point.x, point.z, palace?.ceiling(point.x,point.z));
    return Number.isFinite(y) && !stonework.hits(point.x, point.z, y, radius) && !stonework.inside(point.x, point.z, y);
  }
  const walkable = local ? Promise.all([ready, trees]).then(async () => {
    if (!failed) { grid = await buildGrid(palace); }
  }).catch(incomplete) : null;
  let viewer = null; // the camera, once the place has one to guard
  function guard(stage, streetView) {
    const { camera, controls } = stage;
    viewer = camera;
    const off = { done: false };
    const tv = new THREE.Vector3(); const cv = new THREE.Vector3();
    let distance = Infinity;
    const check = () => {
      if (!grid || off.done || streetView()) { return; }
      tv.copy(controls.target); group.worldToLocal(tv);
      cv.copy(camera.position); group.worldToLocal(cv);
      const outward = controls.enabled && cv.distanceTo(tv) > distance + 1e-4;
      const r = clampOrbit(grid, tv.toArray(), cv.toArray(), local ? { outward, margin: 0.25, near: 1 } : { outward });
      distance = cv.fromArray(r.cam).distanceTo(tv);
      if (!r.pulled && !r.lifted) { return; }
      if (r.pulled) { guardStats.pulled += 1; }
      if (r.lifted) { guardStats.lifted += 1; }
      camera.position.copy(group.localToWorld(cv));
      camera.lookAt(controls.target);
    };
    if (local) { walkable.then(check); }
    else { Promise.all([ready, trees]).then(async () => { if (!off.done && !failed) { const g = await buildGrid(palace); if (!off.done) { grid = g; check(); } } }); }
    controls.addEventListener("change", check);
    stopGuard = () => { off.done = true; controls.removeEventListener("change", check); };
    return stopGuard;
  }

  /* the credits panel: the data's producers and licence, the place's time and the sun */
  let panel = null; let credit = null; let timeLine = null; let stopCredit = null;
  function clock() {
    if (!timeLine) { return; }
    let time = "";
    try { time = new Intl.DateTimeFormat(getLang() === "zh" ? "zh-Hans" : "en-GB", { timeZone: S.zone, dateStyle: "medium", timeStyle: "short" }).format(new Date(sunAt)); } catch (e) { time = new Date(sunAt).toISOString(); }
    timeLine.textContent = say("twin.sun", { place: S.place, time, elevation: sun.elevation.toFixed(1), azimuth: sun.azimuth.toFixed(0) });
  }
  let statsBox = null; let countFrame = null;
  function credits(container) {
    if (panel || !container || typeof document === "undefined") { return null; }
    panel = document.createElement("details");
    panel.className = "qm-twin-credits";
    if (local) {
      credit = document.createElement("a");
      credit.className = "place-credit";
      credit.setAttribute("data-label-avoid", "");
      credit.href = "https://www.openstreetmap.org/copyright";
      credit.target = "_blank";
      credit.rel = "noopener noreferrer";
      credit.referrerPolicy = "no-referrer";
      container.append(credit);
    }
    panel.setAttribute("data-label-avoid", "");
    const summary = document.createElement("summary");
    Object.assign(summary.style, { cursor: "pointer", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" });
    summary.textContent = say("twin.credits");
    panel.append(summary);
    timeLine = document.createElement("p");
    timeLine.style.margin = "4px 0";
    const body = document.createElement("div");
    panel.append(timeLine, body);
    const fill = (loading) => {
      body.replaceChildren();
      const a = attribution;
      const zh = getLang() === "zh";
      if (credit) {
        credit.textContent = S.source[getLang()];
        summary.textContent = say("place.sun");
        clock();
        return;
      }
      summary.textContent = say("twin.credits") + (zh ? "：" + S.source.zh : ": " + S.source.en);
      // The summary always carries the site's built-in credit, even if the longer text is unavailable.
      for (const text of [...(a ? [a.fr, a.en] : loading ? [say("twin.loading")] : []), ...(hall ? hall.creditsTexts() : [])]) {
        if (!text) { continue; }
        const p = document.createElement("p");
        p.style.margin = "4px 0"; p.style.whiteSpace = "pre-line";
        p.textContent = text;
        body.append(p);
      }
      clock();
    };
    let loading = true;
    fillCredits = () => fill(loading);
    panel.addEventListener("toggle", () => {
      if (panel.open && hall) { hall.loadCredits(() => fill(loading)); }
    });
    fill(loading);
    stopCredit = onLang(() => fill(loading));
    ready.then(() => { loading = false; fill(false); });
    container.append(panel);
    if (twin.stats && renderer) { statsOverlay(container); }
    return panel;
  }
  /* `&twinStats=1`: the frame rate (over half a second of frames), the draw calls and the triangles of
     the last frame (every pass), so a real GPU's numbers can be read off a laptop */
  function statsOverlay(container) {
    statsBox = document.createElement("div");
    statsBox.className = "qm-twin-stats";
    Object.assign(statsBox.style, { position: "absolute", left: "12px", top: "64px", zIndex: "5", padding: "3px 8px", borderRadius: "6px", background: "rgba(16, 14, 12, 0.62)", color: "rgba(255, 246, 232, 0.92)", font: "12px/1.4 ui-monospace, monospace", pointerEvents: "none" });
    container.append(statsBox);
    let frames = 0; let t0 = performance.now();
    countFrame = () => {
      frames += 1;
      const t = performance.now();
      if (t - t0 < 500) { return; }
      const fps = (frames * 1000 / (t - t0)).toFixed(1);
      frames = 0; t0 = t;
      queueMicrotask(() => {
        if (!statsBox) { return; }
        const info = renderer.info.render;
        statsBox.textContent = say("twin.stats", {
          fps, calls: String(info.calls), triangles: (info.triangles / 1e6).toFixed(2),
        });
      });
    };
  }

  return {
    stonework,
    *indexFloors() {
      for (const o of floors) { yield* floorIndex(o.geometry); }
    },
    pavement(x, z, grade, shoe) {
      if (local) {
        if (grade) { grade.x = grade.z = 0; }
        return 0;
      }
      return paving.top(x, z, palace?.ceiling(x,z,shoe), grade);
    },
    season, air,
    get gridReady() { return Boolean(grid); },
    // Street furniture samples the walk grid in map metres, including its last cell.
    streetLevel(x, z) {
      const height = gridAt(street, "floor", x, z);
      if (Number.isFinite(height)) { return height + group.position.y; }
      const wy = way?.height(x, z) ?? hall?.height(x, z);
      return Number.isFinite(wy) ? wy + group.position.y : 0;
    },
    get parking() { return parking; },
    // what the area map draws: the cells and the grown trees, and where their frame lies in the site
    get ground() { return grid && { grid: city || grid, limits: city?.limits, ways: way, halls: hall, palace, streets: S.streets, grown, x: group.position.x, z: group.position.z, turn: group.rotation.y }; },
    get cable() { return cable; },
    palace, halls: hall, noteWalker, stepHall, enclosure,
    cover: palace ? { sight: (p, ray) => Math.min(palace.sight(p, ray), hall?.sight(p, ray) ?? 1) } : hall,
    refreshTrees,
    compact, group, streetFog, walkable, clear, get yaw() { return frame.yaw; }, sunSite, light, near, ready, trees, shadowCasters, setTime,
    step, baked, aloft, grow, planted, look, live, hides, under, credits, clock, guard, removeSun, equirectIrradiance, createDaySky, DAY_SKY, // the sky's measure and the day's own, for real-env.js
    get pack() { return pack; }, get failed() { return failed; },
    onOpeningProgress(fn) {
      report = fn;
      fn(total ? steps / total : 0);
      return () => { report = null; };
    },
    get lighting() { return framed || Boolean(relit); },
    stats() {
      const r3 = (v) => +v.toFixed(3);
      return { ...loaded, failed, azimuth: +sun.azimuth.toFixed(2), elevation: +sun.elevation.toFixed(2), at: new Date(sunAt).toISOString(),
        exposure: { X: r3(lit.X), ev: r3(lit.ev), sun: r3(lit.intensity), sky: r3(lit.sky), card: r3(lit.card), skyRatio: r3(lit.skyRatio) },
        still: still ? still.stats() : null, fronts: wayFronts ? wayFronts.stats() : null, anchor: +meterAnchor(lit.card).toFixed(2), blend: blendNote, guard: { ...guardStats, ready: Boolean(grid) } };
    },
    dispose() {
      plants = null;
      fillCredits = null;
      cable?.dispose();
      if (things) { things.dispose(); }
      palace?.dispose();
      if (hall) { hall.dispose(); }
      site.remove(group); if (still) { still.dispose(); } if (packer) { packer.stop(); } if (meter) { meter.dispose(); }
      if (stopGuard) { stopGuard(); }
      if (stopCredit) { stopCredit(); }
      credit?.remove();
      if (panel) { panel.remove(); panel = null; }
      if (statsBox) { countFrame = null; statsBox.remove(); statsBox = null; }
    },
  };
}
