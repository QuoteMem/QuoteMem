/* Interior halls that open from a place's outer model through a doorway.
   Coordinates are pack metres: x east, y up, z south. */
import * as THREE from "./three.js";
import { GLTFLoader } from "./three-gltf-loader.js";
import { mergeGeometries } from "./three-buffer-geometry-utils.js";
import { PACE } from "./real-walk.js";
import { STEP, steep } from "./real-solid.js";

const SHIPPED = new URL("./", import.meta.url).href;
const RAD = Math.PI / 180;
const clamp = (x, lo, hi) => (x < lo ? lo : x > hi ? hi : x);
const smooth = (a, b, x) => {
  const t = clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

function segDist2D(px, pz, ax, az, bx, bz, out) {
  const dx = bx - ax, dz = bz - az;
  const len2 = dx * dx + dz * dz;
  const t = len2 > 1e-9 ? clamp(((px - ax) * dx + (pz - az) * dz) / len2, 0, 1) : 0;
  const qx = ax + t * dx, qz = az + t * dz;
  if (out) { out.u = qx; out.w = qz; }
  return Math.hypot(px - qx, pz - qz);
}

const BODY = 0.35, SWING = Math.PI * 0.43, OPEN_RATE = 3.8;

function leafGap({ min, max }, x, z) {
  const dx = Math.max(min.x - x, x - max.x), dz = Math.max(min.z - z, z - max.z);
  return dx <= 0 && dz <= 0 ? Math.max(dx, dz) : Math.hypot(Math.max(0, dx), Math.max(0, dz));
}

function leafDistance({ bounds, inverse }, u, w) {
  const e = inverse.elements;
  return leafGap(bounds, e[0] * u + e[8] * w + e[12], e[2] * u + e[10] * w + e[14]);
}

// In the leaf's frame the body follows an arc about the hinge. Between
// the two endpoints it is closest when lined up with a corner of the box.
function sweeps(leaf, body, turn) {
  const { bounds, inverse } = leaf.userData;
  const e = inverse.elements;
  const x = e[0] * body.u + e[8] * body.w + e[12];
  const z = e[2] * body.u + e[10] * body.w + e[14];
  const c = Math.cos(turn), s = Math.sin(turn);
  const a = c * x - s * z, b = s * x + c * z;
  const gap = Math.min(BODY, leafGap(bounds, x, z));
  if (leafGap(bounds, a, b) < gap) { return true; }
  for (const u of [bounds.min.x, bounds.max.x]) {
    for (const w of [bounds.min.z, bounds.max.z]) {
      if ((x * w - z * u) * turn >= 0 && (u * b - w * a) * turn >= 0 &&
          Math.hypot(x, z) < Math.hypot(u, w) + gap) { return true; }
    }
  }
  return false;
}

function buildHall(def, wayHeight) {
  if (!def || !Array.isArray(def.origin) || !Array.isArray(def.axis)) { return null; }
  const [ox, oy, oz] = def.origin;
  const al = Math.hypot(def.axis[0], def.axis[1]) || 1;
  const ax = def.axis[0] / al, az = def.axis[1] / al;
  const rx = -az, rz = ax;

  const toLocal = (px, py, pz, out = { u: 0, v: 0, w: 0 }) => {
    const dx = px - ox, dz = pz - oz;
    out.u = dx * ax + dz * az;
    out.v = py - oy;
    out.w = dx * rx + dz * rz;
    return out;
  };
  const toLocalXZ = (px, pz, out = { u: 0, w: 0 }) => {
    const dx = px - ox, dz = pz - oz;
    out.u = dx * ax + dz * az;
    out.w = dx * rx + dz * rz;
    return out;
  };
  const toPack = (u, v, w) => [ox + u * ax + w * rx, oy + v, oz + u * az + w * rz];

  const door = def.door || {};
  const floor = def.floor || {};
  const walls = def.walls || {};
  const zone = def.zone || { x: ox, y: oy, z: oz, r: 200 };
  const files = def.files || {};

  const rects = floor.rects || [];
  const arcs = floor.arcs || [];
  const apron = floor.apron || [-2.4, 1.52, 9.8];
  const floorY = floor.y || 0;
  // Raised floors: { y, rect: [u0, u1, w0, w1] } or { y, disc: [u, w, r] }, metres above the hall's
  // own zero. Where several meet, the highest carries the feet.
  const levels = (floor.levels || []).map(({ y, rect, disc }) => {
    const [u0, u1, w0, w1] = rect || [disc[0] - disc[2], disc[0] + disc[2], disc[1] - disc[2], disc[1] + disc[2]];
    const ring = disc ? Array.from({ length: 36 }, (_, i) => {
      const a = (i / 36) * Math.PI * 2;
      return [disc[0] + Math.cos(a) * disc[2], disc[1] + Math.sin(a) * disc[2]];
    }) : [[u0, w0], [u1, w0], [u1, w1], [u0, w1]];
    return { y, ring, has: (u, w) => u >= u0 && u <= u1 && w >= w0 && w <= w1 &&
      (!disc || Math.hypot(u - disc[0], w - disc[1]) <= disc[2]) };
  });
  const pillars = walls.pillars || [];
  const boxes = walls.boxes || [];
  const segs = walls.segments || [];
  const ceilings = walls.ceilings || [];
  // Rotate each wall into its own frame so the thickness also follows
  // angled sections, including short segments around a curved wall.
  const wallFrames = segs.map(([u, w, a, b, bottom = 0, top = 12, r = 0.08]) => {
    const inverse = new THREE.Matrix4().makeRotationY(Math.atan2(w - b, a - u));
    inverse.setPosition(u, 0, w).invert();
    const bounds = new THREE.Box3(new THREE.Vector3(-r, bottom, -r),
      new THREE.Vector3(Math.hypot(a - u, b - w) + r, top, r));
    return { inverse, bounds };
  });
  const seats = def.seats || [];
  const vMax = walls.height || 27.5;
  let uBodyMax = 10, wBodyMax = Math.abs(apron[2]);
  for (const r of rects) {
    uBodyMax = Math.max(uBodyMax, r[1]);
    wBodyMax = Math.max(wBodyMax, Math.abs(r[2]), Math.abs(r[3]));
  }

  let uMin = apron[0] - 2, uMax = 10, wMax = Math.abs(apron[2]) + 2;
  for (const r of rects) {
    uMin = Math.min(uMin, r[0] - 2);
    uMax = Math.max(uMax, r[1] + 2);
    wMax = Math.max(wMax, Math.abs(r[2]) + 2, Math.abs(r[3]) + 2);
  }
  for (const a of arcs) {
    uMax = Math.max(uMax, a.u + a.rOut + 2);
    wMax = Math.max(wMax, Math.abs(a.w) + a.rOut + 2);
  }
  const corners = [
    toPack(uMin, 0, -wMax), toPack(uMin, 0, wMax),
    toPack(uMax, 0, -wMax), toPack(uMax, 0, wMax),
  ];
  const box = [
    Math.min(...corners.map(p => p[0])), Math.min(...corners.map(p => p[2])),
    Math.max(...corners.map(p => p[0])), Math.max(...corners.map(p => p[2])),
  ];

  function raisedLocal(u, w) {
    let y = floorY;
    for (const level of levels) { if (level.y > y && level.has(u, w)) { y = level.y; } }
    return y;
  }

  function floorHeightLocal(u, w) {
    if (u >= -0.25) { return oy + (levels.length ? raisedLocal(u, w) : floorY); }
    if (u < apron[0] - 1.5) { return oy + floorY; }
    const [px, , pz] = toPack(u, 0, w);
    const wy = wayHeight ? wayHeight(px, pz) : null;
    if (!Number.isFinite(wy)) { return oy + floorY; }
    const k = smooth(apron[0], -0.25, u);
    return wy + (oy + floorY - wy) * k;
  }

  let doorOpen = 0;
  let doorTarget = 0;
  let sideDoorOpen = 0;
  let sideDoorTarget = 0;
  const leafMeshes = [];

  function rawClearanceLocal(u, w, pad, mapOnly) {
    let best = -Infinity;
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i];
      const m = Math.min(u - r[0], r[1] - u, w - r[2], r[3] - w) - pad;
      if (m > best) { best = m; }
    }
    for (let i = 0; i < arcs.length; i++) {
      const a = arcs[i];
      const du = u - a.u, dw = w - a.w;
      const rad = Math.hypot(du, dw);
      if (du >= (a.uStart ?? -1.5)) {
        const m = Math.min(a.rIn > 0 ? rad - a.rIn : Infinity, a.rOut - rad, du - (a.uStart ?? -1.5)) - pad;
        if (m > best) { best = m; }
      }
    }
    if (best <= -4) { return best; }
    // A neighbourhood search asks for thousands of margins at once.
    // Skip exact distances when one axis already rules out a nearer hit.
    for (let i = 0; i < pillars.length; i++) {
      const p = pillars[i];
      if (Math.abs(u - p[0]) - p[2] > best + pad) { continue; }
      const du = Math.max(0, Math.abs(u - p[0]) - p[2]);
      const dw = Math.max(0, Math.abs(w - p[1]) - p[3]);
      const d = Math.hypot(du, dw) - pad;
      if (d < best) { best = d; }
    }
    for (let i = 0; i < boxes.length; i++) {
      const b = boxes[i];
      if (b[5] !== undefined && b[5] <= 1.0) { continue; }
      if (b[0] - u > best + pad || u - b[1] > best + pad) { continue; }
      const du = Math.max(0, b[0] - u, u - b[1]);
      const dw = Math.max(0, b[2] - w, w - b[3]);
      const insideBox = u > b[0] && u < b[1] && w > b[2] && w < b[3];
      const d = (insideBox ? -Math.min(u - b[0], b[1] - u, w - b[2], b[3] - w) : Math.hypot(du, dw)) - pad;
      if (d < best) { best = d; }
    }
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      if (s[5] !== undefined && s[5] <= STEP) { continue; }
      const r = s[6] || 0.08, reach = best + pad + r;
      if (u + reach < Math.min(s[0], s[2]) || u - reach > Math.max(s[0], s[2]) ||
          w + reach < Math.min(s[1], s[3]) || w - reach > Math.max(s[1], s[3])) { continue; }
      const d = segDist2D(u, w, s[0], s[1], s[2], s[3], null) - r - pad;
      if (d < best) { best = d; }
    }
    // The static surfaces cannot follow a swinging leaf. Test the walker
    // in the leaf's own frame, including the free end of an open door.
    if (!mapOnly && leafMeshes.length) {
      for (const leaf of leafMeshes) {
        const d = leafDistance(leaf.userData, u, w) - pad;
        if (d < best) { best = d; }
      }
    } else if (!mapOnly && doorOpen < 0.62) {
      const du = Math.abs(u - (door.u ?? 1.52));
      if (Math.abs(w) < (door.width ?? 5.36) * 0.5 + 0.3) {
        const d = du - 0.16 - pad;
        if (d < best) { best = d; }
      }
    }
    return best;
  }

  return {
    id: def.id || "hall",
    def, ox, oy, oz, ax, az, rx, rz,
    door, floor, walls, zone, files,
    rects, arcs, levels, apron, floorY, pillars, boxes, segs, wallFrames, ceilings, seats,
    vMax, uBodyMax, wBodyMax,
    box, uMin, uMax, wMax,
    toLocal, toLocalXZ, toPack, floorHeightLocal, rawClearanceLocal,
    get doorOpen() { return doorOpen; },
    set doorOpen(v) { doorOpen = v; },
    get doorTarget() { return doorTarget; },
    set doorTarget(v) { doorTarget = v; },
    get sideDoorOpen() { return sideDoorOpen; },
    set sideDoorOpen(v) { sideDoorOpen = v; },
    get sideDoorTarget() { return sideDoorTarget; },
    set sideDoorTarget(v) { sideDoorTarget = v; },
    leafMeshes, probe: {}, walker: null,
    loaded: false,
    loading: false,
    failed: false,
    creditsText: null,
    creditsPromise: null,
    rootGroup: null,
    portalGroup: null,
    interiorGroup: null,
    drawMeshes: [],
    triangles: 0,
  };
}

export function createHalls(defs, { wayHeight = null } = {}) {
  if (!Array.isArray(defs) || !defs.length) { return null; }
  const list = defs.map(d => buildHall(d, wayHeight)).filter(Boolean);
  if (!list.length) { return null; }

  let bx0 = Infinity, bz0 = Infinity, bx1 = -Infinity, bz1 = -Infinity;
  for (const h of list) {
    bx0 = Math.min(bx0, h.box[0]); bz0 = Math.min(bz0, h.box[1]);
    bx1 = Math.max(bx1, h.box[2]); bz1 = Math.max(bz1, h.box[3]);
  }

  const locTmp = { u: 0, v: 0, w: 0 };
  const clampOut = { u: 0, v: 0, margin: -Infinity };

  // Shared interior shader uniforms updated once per frame with zero recompilation.
  const uHallDay = { value: 1.0 };
  const uHallSunSide = { value: 0.0 };
  const uHallLamp = { value: 1.0 };
  const uHallDoor = { value: 0.0 };
  const uHallOrigin = { value: new THREE.Vector3(list[0].ox, list[0].oy, list[0].oz) };
  const uHallAxis = { value: new THREE.Vector2(list[0].ax, list[0].az) };
  const uHallFrame = { value: new THREE.Matrix4() };
  const uHallCamLoc = { value: new THREE.Vector3(12, 1.7, 0) };
  const uHallEnv = { value: null };
  const uHallHasEnv = { value: 0.0 };

  // The doors open by themselves for whoever walks up, so a way may lead through a shut one.
  let planning = false;
  function planned(search) {
    planning = true;
    try { return search(); } finally { planning = false; }
  }
  function distance(px, pz, rx = 0, rz = rx, mapOnly = false) {
    mapOnly ||= planning;
    const pad = Math.max(rx, rz);
    if (px < bx0 - pad - 4 || px > bx1 + pad + 4 || pz < bz0 - pad - 4 || pz > bz1 + pad + 4) {
      return -Infinity;
    }
    let best = -Infinity;
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocalXZ(px, pz, locTmp);
      const { u, w } = locTmp;
      const m = h.rawClearanceLocal(u, w, pad, mapOnly);
      // The boundary and the terrain both check a step. Allow a short
      // step out of an overlap, never deeper into it or into another leaf.
      const from = h.walker;
      if (from && !mapOnly && pad > 0 && m <= 0 && Math.hypot(u - from.u, w - from.w) <= BODY) {
        const start = h.rawClearanceLocal(from.u, from.w, pad, false);
        const fixed = h.rawClearanceLocal(from.u, from.w, pad, true);
        // Leave recovery from inside solid masonry to the city's relocation.
        if ((fixed + pad > 0.32 || start < fixed) && start <= 0 && m >= start - 1e-9 &&
            h.rawClearanceLocal(u, w, pad, true) >= Math.min(0, fixed) - 1e-9 &&
            h.leafMeshes.every(({ userData: leaf }) =>
              leafDistance(leaf, u, w) >= Math.min(pad, leafDistance(leaf, from.u, from.w)) - 1e-9)) {
          return 1e-9;
        }
      }
      if (m > best) { best = m; }
    }
    return best;
  }

  function blocksVehicle(px, pz, pad = 0) {
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocalXZ(px, pz, locTmp);
      if (locTmp.u >= -0.85 - pad && locTmp.u <= h.uMax && Math.abs(locTmp.w) <= h.wMax + pad) {
        return true;
      }
    }
    return false;
  }

  function clear(px, pz, radius = 0, vehicle = false) {
    if (vehicle) { return false; }
    return distance(px, pz, radius, radius, false) >= 0;
  }

  function nearestInside(px, pz, r = 0) {
    let best = -Infinity, bu = px, bv = pz;
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocalXZ(px, pz, locTmp);
      const m = h.rawClearanceLocal(locTmp.u, locTmp.w, r, false);
      if (m > best) {
        best = m;
        if (m >= 0) {
          bu = px; bv = pz;
        } else {
          const cu = clamp(locTmp.u, h.apron[0] + r + 0.2, h.uBodyMax - 1.2 - r);
          const cw = clamp(locTmp.w, -2.1 + r, 2.1 - r);
          const p = h.toPack(cu, 0, cw);
          bu = p[0]; bv = p[2];
        }
      }
    }
    clampOut.u = bu;
    clampOut.v = bv;
    clampOut.margin = best;
    return clampOut;
  }

  function height(px, pz, slope = null) {
    if (slope) { slope.x = 0; slope.z = 0; }
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocalXZ(px, pz, locTmp);
      if (h.rawClearanceLocal(locTmp.u, locTmp.w, -0.35, true) >= 0) {
        const y = h.floorHeightLocal(locTmp.u, locTmp.w);
        if (slope && locTmp.u < -0.1) {
          const yx = h.floorHeightLocal(locTmp.u + 0.2 * h.ax, locTmp.w + 0.2 * h.rx);
          const yz = h.floorHeightLocal(locTmp.u + 0.2 * h.az, locTmp.w + 0.2 * h.rz);
          slope.x = (yx - y) / 0.2;
          slope.z = (yz - y) / 0.2;
        }
        return y;
      }
    }
    return null;
  }

  function enclosure(px, py, pz) {
    let best = 0;
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocal(px, py, pz, locTmp);
      if (locTmp.v < -2.0 || locTmp.v > h.vMax || Math.abs(locTmp.w) > h.wBodyMax + 1.0 || locTmp.u > h.uMax) {
        continue;
      }
      if (locTmp.u > h.uBodyMax) {
        const a = h.arcs[0];
        if (a && Math.hypot(locTmp.u - a.u, locTmp.w - a.w) > a.rOut + 1.1) { continue; }
      }
      const k = smooth(-0.2, (h.door.u ?? 1.52) + 2.1, locTmp.u);
      if (k > best) { best = k; }
    }
    return best;
  }

  function cameraState(px, py, pz) {
    for (let i = 0; i < list.length; i++) {
      const h = list[i];
      h.toLocal(px, py, pz, locTmp);
      const doorU = h.door.u ?? 1.52;
      const inLat = Math.abs(locTmp.w) <= h.wBodyMax + 0.7 && locTmp.v >= -1.5 && locTmp.v <= h.vMax;
      if (!inLat || locTmp.u < doorU || locTmp.u > h.uMax) { continue; }
      if (locTmp.u > h.uBodyMax && h.arcs[0] &&
          Math.hypot(locTmp.u - h.arcs[0].u, locTmp.w - h.arcs[0].w) > h.arcs[0].rOut + 0.8) {
        continue;
      }
      return { inside: true, closed: h.doorOpen < 0.015 && h.sideDoorOpen < 0.015 && locTmp.u > doorU + 0.5, hall: h };
    }
    return { inside: false, closed: false, hall: null };
  }

  // The outer shell can have partitions across the room. Only cut those
  // from inside or along sight lines through the actual entrance.
  function patchMaterial(mat, key, frameUniform) {
    if (!mat || !frameUniform || (typeof key === "string" && (key.includes("D") || key.includes("tree") || key.includes("leaf")))) {
      return mat;
    }
    const h = list[0];
    const cut = h.door.cut || [1.28, 5.68, -0.45, 4.72, 2.68];
    const gCut = h.floor.groundCut || [-0.55, h.uMax, h.wBodyMax + 0.45, -1.8, 3.5];
    const isGround = typeof key === "string" && key.includes("ground");
    const own = mat.onBeforeCompile;
    mat.onBeforeCompile = (sh, r) => {
      if (own && own !== THREE.Material.prototype.onBeforeCompile) { own(sh, r); }
      if (!sh.fragmentShader.includes("vAirDir")) { return; }
      sh.uniforms.uQmHallFrame = frameUniform;
      sh.uniforms.uQmHallOrigin = uHallOrigin;
      sh.uniforms.uQmHallAxis = uHallAxis;
      sh.uniforms.uQmHallEye = uHallCamLoc;
      const archR2 = (cut[4] * cut[4]).toFixed(4);
      sh.fragmentShader = `
uniform mat4 uQmHallFrame;
uniform vec3 uQmHallOrigin;
uniform vec2 uQmHallAxis;
uniform vec3 uQmHallEye;
void qmClipHall(vec3 airDir) {
  vec3 wp = (uQmHallFrame * vec4(airDir + cameraPosition, 1.0)).xyz - uQmHallOrigin;
  if (abs(wp.x) + abs(wp.z) > ${(h.uMax + h.wMax + 12).toFixed(1)} || wp.y < -3.0 || wp.y > ${(h.vMax + 1.5).toFixed(1)}) { return; }
  float hu = wp.x * uQmHallAxis.x + wp.z * uQmHallAxis.y;
  float hw = -wp.x * uQmHallAxis.y + wp.z * uQmHallAxis.x;
  ${isGround
    ? `if (hu >= ${gCut[0].toFixed(2)} && hu <= ${gCut[1].toFixed(2)} && abs(hw) <= ${gCut[2].toFixed(2)} && wp.y >= ${gCut[3].toFixed(2)} && wp.y <= ${gCut[4].toFixed(2)}) { discard; }`
    : `if (hu >= ${cut[0].toFixed(2)} && hu <= ${cut[1].toFixed(2)} && abs(hw) <= ${cut[4].toFixed(2)} && wp.y >= ${cut[2].toFixed(2)}) {
    float hTop = ${cut[3].toFixed(2)} + sqrt(max(0.0, ${archR2} - hw * hw));
    if (wp.y <= hTop) { discard; }
  }
  if (hu > ${cut[1].toFixed(2)} && hu <= ${h.uMax.toFixed(2)} && abs(hw) < ${h.wBodyMax.toFixed(2)}) {
    vec3 eye = uQmHallEye;
    if (eye.x >= ${cut[1].toFixed(2)}) {
      if (eye.x < ${h.uMax.toFixed(2)} && abs(eye.z) < ${h.wBodyMax.toFixed(2)} && eye.y >= 0.0 && eye.y < ${h.vMax.toFixed(2)}) { discard; }
    } else {
      float t = (${cut[1].toFixed(2)} - eye.x) / (hu - eye.x);
      vec2 door = mix(eye.yz, vec2(wp.y, hw), t);
      if (abs(door.y) < ${cut[4].toFixed(2)} && door.x >= ${cut[2].toFixed(2)} && door.x <= ${cut[3].toFixed(2)}) { discard; }
    }
  }`}
}
` + sh.fragmentShader.replace(/void\s+main\s*\(\s*\)\s*\{/, "void main() {\n  qmClipHall(vAirDir);");
    };
    const ownKey = mat.customProgramCacheKey ? mat.customProgramCacheKey.bind(mat) : () => "";
    mat.customProgramCacheKey = () => ownKey() + (isGround ? "|hallgnd" : "|hallcut");
    return mat;
  }

  // Exclude outer pack triangles that span across the cut portal or lie inside the hall interior.
  function crosses(a, b, c) {
    for (let k = 0; k < list.length; k++) {
      const h = list[k];
      const cut = h.door.cut || [1.28, 5.68, -0.45, 4.72, 2.68];
      let minU = Infinity, maxU = -Infinity, minW = Infinity, maxW = -Infinity, minV = Infinity, maxV = -Infinity;
      for (const p of [a, b, c]) {
        h.toLocal(p.x, p.y, p.z, locTmp);
        minU = Math.min(minU, locTmp.u); maxU = Math.max(maxU, locTmp.u);
        minW = Math.min(minW, locTmp.w); maxW = Math.max(maxW, locTmp.w);
        minV = Math.min(minV, locTmp.v); maxV = Math.max(maxV, locTmp.v);
      }
      if (maxU < -0.5 || minU > h.uMax || maxW < -(h.wBodyMax + 1.2) || minW > h.wBodyMax + 1.2 || maxV < -1.0 || minV > h.vMax) {
        continue;
      }
      // Pack facade wall crossing the cut portal opening.
      if (maxU >= cut[0] && minU <= cut[1] && minW < cut[4] && maxW > -cut[4] && maxV > 0.05 && minV < cut[3] + cut[4]) {
        return true;
      }
      // Any interior or ground pack face inside the hall envelope behind the porch wall.
      if (minU > cut[0] + 0.05 && maxU < h.uMax && minW > -(h.wBodyMax + 0.75) && maxW < h.wBodyMax + 0.75) {
        return true;
      }
      // Coarse hill terrain triangles poking up into the porch threshold.
      if (maxV - minV < 2.5 && maxU > -0.6 && minU < 12.0 && minW < 6.0 && maxW > -6.0 && maxV < 1.5) {
        return true;
      }
    }
    return false;
  }

  function addSurfaces(paving, stonework, groupMatrix) {
    const va = new THREE.Vector3(), vb = new THREE.Vector3(), vc = new THREE.Vector3(), vd = new THREE.Vector3();
    // The room's own floor: raised floors lie over it, each at one height.
    const putFloorQuad = (h, u0, w0, u1, w1, u2, w2, u3, w3) => {
      const level = (u, w) => (u >= -0.25 ? h.floorY : h.floorHeightLocal(u, w) - h.oy);
      const p0 = h.toPack(u0, level(u0, w0), w0);
      const p1 = h.toPack(u1, level(u1, w1), w1);
      const p2 = h.toPack(u2, level(u2, w2), w2);
      const p3 = h.toPack(u3, level(u3, w3), w3);
      // Upward normal in right-handed (u east, v up, w south): (u0,w0)->(u3,w3 south)->(u2,w2 east-south)->(u1,w1 east)
      va.set(p0[0], p0[1], p0[2]).applyMatrix4(groupMatrix);
      vb.set(p3[0], p3[1], p3[2]).applyMatrix4(groupMatrix);
      vc.set(p2[0], p2[1], p2[2]).applyMatrix4(groupMatrix);
      vd.set(p1[0], p1[1], p1[2]).applyMatrix4(groupMatrix);
      paving.add(va, vb, vc);
      paving.add(va, vc, vd);
    };
    // Oriented vertical wall quad whose normal points LEFT of (u0,w0)->(u1,w1) in (u,w) = (dw, 0, -du).
    const putWall = (h, u0, w0, u1, w1, y0, y1) => {
      const a0 = h.toPack(u0, y0, w0), b0 = h.toPack(u1, y0, w1);
      const b1 = h.toPack(u1, y1, w1), a1 = h.toPack(u0, y1, w0);
      va.set(a0[0], a0[1], a0[2]).applyMatrix4(groupMatrix);
      vb.set(b0[0], b0[1], b0[2]).applyMatrix4(groupMatrix);
      vc.set(b1[0], b1[1], b1[2]).applyMatrix4(groupMatrix);
      vd.set(a1[0], a1[1], a1[2]).applyMatrix4(groupMatrix);
      stonework.add(va, vb, vc);
      stonework.add(va, vc, vd);
    };
    // Downward-facing ceiling/lintel soffit quad (ny = -1 so tread ignores it while headroom & sight hit it).
    const putCeiling = (h, u0, u1, w0, w1, y) => {
      const p0 = h.toPack(u0, y, w0), p1 = h.toPack(u1, y, w0);
      const p2 = h.toPack(u1, y, w1), p3 = h.toPack(u0, y, w1);
      va.set(p0[0], p0[1], p0[2]).applyMatrix4(groupMatrix);
      vb.set(p1[0], p1[1], p1[2]).applyMatrix4(groupMatrix);
      vc.set(p2[0], p2[1], p2[2]).applyMatrix4(groupMatrix);
      vd.set(p3[0], p3[1], p3[2]).applyMatrix4(groupMatrix);
      stonework.add(va, vb, vc);
      stonework.add(va, vc, vd);
    };

    for (const h of list) {
      // Smooth subdivided apron ramp outside porch + flat interior floor.
      const nu = 10, nw = 8;
      for (let i = 0; i < nu; i++) {
        const u0 = h.apron[0] + (1.55 - h.apron[0]) * (i / nu);
        const u1 = h.apron[0] + (1.55 - h.apron[0]) * ((i + 1) / nu);
        for (let j = 0; j < nw; j++) {
          const w0 = -h.apron[2] + (2 * h.apron[2]) * (j / nw);
          const w1 = -h.apron[2] + (2 * h.apron[2]) * ((j + 1) / nw);
          putFloorQuad(h, u0, w0, u1, w0, u1, w1, u0, w1);
        }
      }
      for (const r of h.rects) {
        if (r[1] <= 1.55) { continue; }
        putFloorQuad(h, Math.max(1.5, r[0]), r[2], r[1], r[2], r[1], r[3], Math.max(1.5, r[0]), r[3]);
      }
      for (const a of h.arcs) {
        const steps = 28;
        for (let s = 0; s < steps; s++) {
          const a0 = -Math.PI * 0.6 + (Math.PI * 1.2) * (s / steps);
          const a1 = -Math.PI * 0.6 + (Math.PI * 1.2) * ((s + 1) / steps);
          const c0 = Math.cos(a0), s0 = Math.sin(a0), c1 = Math.cos(a1), s1 = Math.sin(a1);
          const r0 = Math.max(0, a.rIn - 0.35), r1 = a.rOut + 0.35;
          putFloorQuad(h,
            a.u + c0 * r0, a.w + s0 * r0,
            a.u + c0 * r1, a.w + s0 * r1,
            a.u + c1 * r1, a.w + s1 * r1,
            a.u + c1 * r0, a.w + s1 * r0);
        }
      }
      for (const { y, ring } of h.levels) {
        const at = ([u, w], out) => out.set(...h.toPack(u, y, w)).applyMatrix4(groupMatrix);
        for (let i = 2; i < ring.length; i++) {
          paving.add(at(ring[0], va), at(ring[i], vb), at(ring[i - 1], vc));
        }
        // Feet climb one step. A higher edge is a wall from below.
        ring.forEach(([u, w], i) => {
          const [a, b] = ring[(i + 1) % ring.length], long = Math.hypot(a - u, b - w);
          const n = Math.max(1, Math.ceil(long / 0.5));
          for (let k = 0; k < n; k++) {
            const u0 = u + (a - u) * k / n, w0 = w + (b - w) * k / n;
            const u1 = u + (a - u) * (k + 1) / n, w1 = w + (b - w) * (k + 1) / n;
            const below = h.floorHeightLocal((u0 + u1) / 2 + (b - w) / long * 0.03,
              (w0 + w1) / 2 - (a - u) / long * 0.03) - h.oy;
            if (y - below > STEP) { putWall(h, u1, w1, u0, w0, below, y); }
          }
        });
      }
      for (const s of h.segs) {
        putWall(h, s[0], s[1], s[2], s[3], s[4] ?? -0.2, s[5] ?? 12.0);
      }
      // Outward-facing octagons for columns & pedestals: in (u,w), clockwise around pillar center makes left-normal point outward!
      for (const [pu, pw, ru, rw, y0 = 0, y1 = 12.0] of h.pillars) {
        const sides = 8;
        for (let s = 0; s < sides; s++) {
          const a0 = -(s / sides) * Math.PI * 2;
          const a1 = -((s + 1) / sides) * Math.PI * 2;
          putWall(h, pu + Math.cos(a0) * ru, pw + Math.sin(a0) * rw,
            pu + Math.cos(a1) * ru, pw + Math.sin(a1) * rw, y0, y1);
        }
      }
      // Outward-facing solid boxes (pews, altar platform, confessionals).
      for (const [u0, u1, w0, w1, y0 = 0, y1 = 0.92] of h.boxes) {
        putWall(h, u1, w0, u0, w0, y0, y1); // north face (-w outward)
        putWall(h, u0, w0, u0, w1, y0, y1); // west face (-u outward)
        putWall(h, u0, w1, u1, w1, y0, y1); // south face (+w outward)
        putWall(h, u1, w1, u1, w0, y0, y1); // east face (+u outward)
        if (y1 <= 1.2) {
          // Upward tread on low furniture/steps so camera & jump respect pew tops cleanly.
          const p0 = h.toPack(u0, y1, w0), p1 = h.toPack(u1, y1, w0);
          const p2 = h.toPack(u1, y1, w1), p3 = h.toPack(u0, y1, w1);
          va.set(p0[0], p0[1], p0[2]).applyMatrix4(groupMatrix);
          vb.set(p3[0], p3[1], p3[2]).applyMatrix4(groupMatrix);
          vc.set(p2[0], p2[1], p2[2]).applyMatrix4(groupMatrix);
          vd.set(p1[0], p1[1], p1[2]).applyMatrix4(groupMatrix);
          if (steep(va, vb, vc)) { stonework.add(va, vb, vc); }
        }
      }
      for (const [u0, u1, w0, w1, y] of h.ceilings) {
        putCeiling(h, u0, u1, w0, w1, y);
      }
    }
  }

  function carveGrid(cameraGrid, planGrid) {
    for (const grid of [cameraGrid, planGrid]) {
      if (!grid) { continue; }
      const isCam = grid === cameraGrid;
      const pad = isCam ? 10 : 4;
      const i0 = Math.max(0, Math.floor((bx0 - pad - grid.x0) / grid.cell));
      const i1 = Math.min(grid.nx - 1, Math.ceil((bx1 + pad - grid.x0) / grid.cell));
      const j0 = Math.max(0, Math.floor((bz0 - pad - grid.z0) / grid.cell));
      const j1 = Math.min(grid.nz - 1, Math.ceil((bz1 + pad - grid.z0) / grid.cell));
      for (let j = j0; j <= j1; j++) {
        const z = grid.z0 + (j + 0.5) * grid.cell;
        for (let i = i0; i <= i1; i++) {
          const x = grid.x0 + (i + 0.5) * grid.cell;
          const k = j * grid.nx + i;
          for (let hi = 0; hi < list.length; hi++) {
            const h = list[hi];
            h.toLocalXZ(x, z, locTmp);
            const d = h.rawClearanceLocal(locTmp.u, locTmp.w, 0, true);
            if (d >= (isCam ? -1.2 : -0.15)) {
              const y = h.floorHeightLocal(locTmp.u, locTmp.w);
              grid.floor[k] = y;
              grid.top[k] = y;
            } else if (isCam && d >= -9.5 && locTmp.u > 1.2 && locTmp.u <= h.uMax + 8 && Math.abs(locTmp.w) <= h.wBodyMax + 9.5) {
              grid.top[k] = Math.max(grid.top[k], h.oy + h.vMax);
            }
          }
        }
      }
    }
  }

  const registeredCities = new WeakSet();
  function registerSeats(city, groupMatrix) {
    if (!city || registeredCities.has(city)) { return 0; }
    registeredCities.add(city);
    const pt = new THREE.Vector3(), fw = new THREE.Vector3();
    let count = 0;
    for (const h of list) {
      for (const [u, w, yawLoc, halfW, halfD, seatH = 0.46] of h.seats) {
        const y = h.floorHeightLocal(u, w) - h.oy;
        const p0 = h.toPack(u, y, w);
        const p1 = h.toPack(u + Math.cos(yawLoc), y, w + Math.sin(yawLoc));
        pt.set(p0[0], p0[1], p0[2]).applyMatrix4(groupMatrix);
        fw.set(p1[0], p1[1], p1[2]).applyMatrix4(groupMatrix);
        const yawSite = Math.atan2(fw.x - pt.x, fw.z - pt.z);
        city.add("seat", pt.x, pt.z, yawSite, halfW, halfD, { y: pt.y, height: pt.y + seatH });
        count++;
      }
    }
    if (count && Array.isArray(city.goals) && !city.goals.includes("seat")) {
      city.goals.unshift("seat");
    }
    return count;
  }

  // Dress loaded interior materials with raytraced baked window/lamp shadows, photographic gold reflections, and zero roof sun leak.
  function dressInteriorMaterial(src, hall, keep) {
    const name = (src.name || "").toLowerCase();
    const isGlass = name.includes("glass") || name.includes("window");
    const isGlow = name.includes("flame") || name.includes("glow") || name.includes("bulb");
    const isGold = name.includes("gold") || name.includes("mosaic") || name.includes("dome") || name.includes("vault") || name.includes("rib");
    const isMarble = name.includes("marble") || name.includes("col") || name.includes("floor") || name.includes("altar");
    const isWood = name.includes("wood") || name.includes("pew") || name.includes("organ") || name.includes("door");
    const isMetal = name.includes("brass") || name.includes("bronze") || name.includes("lamp");

    if (src.map) {
      src.map.colorSpace = THREE.SRGBColorSpace;
      src.map.generateMipmaps = true;
      src.map.minFilter = THREE.LinearMipmapLinearFilter;
      src.map.magFilter = THREE.LinearFilter;
      src.map.anisotropy = 8;
      src.map.needsUpdate = true;
      keep(src.map);
    }
    if (src.normalMap) {
      src.normalMap.anisotropy = 8;
      keep(src.normalMap);
    }

    if (isGlass || isGlow) {
      const mat = new THREE.MeshBasicMaterial({
        name: src.name,
        map: src.map || null,
        color: src.color ? src.color.clone() : new THREE.Color(0xffffff),
        vertexColors: false,
        side: THREE.DoubleSide,
        fog: false,
      });
      mat.onBeforeCompile = (sh) => {
        sh.uniforms.uHallDay = uHallDay;
        sh.uniforms.uHallSunSide = uHallSunSide;
        sh.uniforms.uHallLamp = uHallLamp;
        sh.uniforms.uHallOrigin = uHallOrigin;
        sh.uniforms.uHallAxis = uHallAxis;
        sh.uniforms.uHallFrame = uHallFrame;
        sh.uniforms.uHallCamLoc = uHallCamLoc;
        sh.vertexShader = sh.vertexShader
          .replace("#include <common>", "#include <common>\nuniform mat4 uHallFrame; uniform vec3 uHallOrigin; uniform vec2 uHallAxis; varying vec3 vHallLoc;")
          .replace("#include <begin_vertex>", "#include <begin_vertex>\n  vec3 hWp = (uHallFrame * modelMatrix * vec4(transformed, 1.0)).xyz - uHallOrigin;\n  vHallLoc = vec3(hWp.x * uHallAxis.x + hWp.z * uHallAxis.y, hWp.y, -hWp.x * uHallAxis.y + hWp.z * uHallAxis.x);");
        sh.fragmentShader = sh.fragmentShader
          .replace("#include <common>", "#include <common>\nuniform float uHallDay; uniform float uHallSunSide; uniform float uHallLamp; uniform vec3 uHallCamLoc; varying vec3 vHallLoc;")
          .replace("#include <map_fragment>", `#include <map_fragment>
  ${isGlass
    ? `float sideBoost = 1.0 + 0.30 * clamp(sign(vHallLoc.z) * uHallSunSide, -0.4, 1.0);
       float apseBoost = 1.0 + 0.55 * smoothstep(58.0, 68.0, vHallLoc.x);
       // The panes keep their colours from the far end of the nave too: brighter there than from
       // beside them, but never so bright that they wash out to white.
       float farGlass = smoothstep(3.0, 14.0, length(uHallCamLoc - vHallLoc));
       float winGain = 0.14 + uHallDay * sideBoost * apseBoost * mix(1.05, 2.0, farGlass) + 0.16 * uHallLamp;
       float paneGrey = dot(diffuseColor.rgb, vec3(0.2126, 0.7152, 0.0722));
       diffuseColor.rgb = max(vec3(0.0), mix(vec3(paneGrey), diffuseColor.rgb, mix(1.0, 1.55, farGlass))) * winGain;`
    : `diffuseColor.rgb *= (1.60 + 2.40 * uHallLamp);`}`);
      };
      mat.customProgramCacheKey = () => `hall-emit-${isGlass ? "glass" : "glow"}`;
      return keep(mat);
    }

    const baseRough = isMetal ? "0.28" : isMarble ? "0.34" : isGold ? "0.62" : isWood ? "0.56" : "0.78";
    const mat = new THREE.MeshStandardMaterial({
      name: src.name,
      map: src.map || null,
      normalMap: src.normalMap || null,
      color: src.color ? src.color.clone() : new THREE.Color(0xffffff),
      roughness: Number(baseRough),
      metalness: isMetal ? 0.80 : 0.04,
      vertexColors: true,
      envMapIntensity: 0.0,
      fog: false,
      side: src.side ?? THREE.FrontSide,
    });

    mat.onBeforeCompile = (sh) => {
      sh.uniforms.uHallDay = uHallDay;
      sh.uniforms.uHallSunSide = uHallSunSide;
      sh.uniforms.uHallLamp = uHallLamp;
      sh.uniforms.uHallDoor = uHallDoor;
      sh.uniforms.uHallOrigin = uHallOrigin;
      sh.uniforms.uHallAxis = uHallAxis;
      sh.uniforms.uHallFrame = uHallFrame;
      sh.uniforms.uHallCamLoc = uHallCamLoc;
      sh.uniforms.uHallEnv = uHallEnv;
      sh.uniforms.uHallHasEnv = uHallHasEnv;

      sh.vertexShader = sh.vertexShader
        .replace("#include <common>", "#include <common>\nuniform mat4 uHallFrame; uniform vec3 uHallOrigin; uniform vec2 uHallAxis;\nvarying vec3 vHallLoc;\nvarying vec3 vHallNrm;")
        .replace("#include <begin_vertex>", `#include <begin_vertex>
  vec3 hWp = (uHallFrame * modelMatrix * vec4(transformed, 1.0)).xyz - uHallOrigin;
  vHallLoc = vec3(hWp.x * uHallAxis.x + hWp.z * uHallAxis.y, hWp.y, -hWp.x * uHallAxis.y + hWp.z * uHallAxis.x);
  vec3 hWn = normalize((uHallFrame * modelMatrix * vec4(objectNormal, 0.0)).xyz);
  vHallNrm = normalize(vec3(hWn.x * uHallAxis.x + hWn.z * uHallAxis.y, hWn.y, -hWn.x * uHallAxis.y + hWn.z * uHallAxis.x));`);

      sh.fragmentShader = sh.fragmentShader
        .replace("#include <common>", `#include <common>
uniform float uHallDay;
uniform float uHallSunSide;
uniform float uHallLamp;
uniform float uHallDoor;
uniform vec3 uHallCamLoc;
uniform sampler2D uHallEnv;
uniform float uHallHasEnv;
varying vec3 vHallLoc;
varying vec3 vHallNrm;
vec3 qmSampleHallEnv(vec3 dir, float rough) {
  if (uHallHasEnv < 0.5) {
    float up = clamp(dir.y * 0.5 + 0.5, 0.0, 1.0);
    return mix(vec3(0.06, 0.05, 0.04), vec3(0.32, 0.28, 0.20), up);
  }
  vec3 d = normalize(dir);
  vec2 uv = vec2(atan(d.z, d.x) * 0.15915494 + 0.5, acos(clamp(d.y, -1.0, 1.0)) * 0.31830989);
  return textureLod(uHallEnv, uv, rough * 5.0).rgb;
}`)
        // Keep diffuseColor as the pure photograph albedo; unpack 4-channel raytraced light from vColor (RGBA).
        .replace("#include <color_fragment>", `
  vec4 qmBaked = vec4(0.55, 0.25, 0.35, 0.85);
  #if defined( USE_COLOR_ALPHA )
    qmBaked = vColor;
  #elif defined( USE_COLOR )
    qmBaked.rgb = vColor.rgb;
  #endif`)
        // Derive per-texel gold roughness and metalness directly from the sampled photograph.
        .replace("#include <roughnessmap_fragment>", `#include <roughnessmap_fragment>
  float qmGoldMask = ${isGold
    ? "clamp((diffuseColor.r - diffuseColor.b * 1.14) * 3.0 * smoothstep(0.09, 0.38, diffuseColor.g), 0.0, 1.0)"
    : isMetal ? "0.86" : "0.0"};
  roughnessFactor = mix(${baseRough}, 0.19, qmGoldMask);`)
        .replace("#include <metalnessmap_fragment>", `#include <metalnessmap_fragment>
  metalnessFactor = mix(${isMetal ? "0.80" : "0.03"}, 0.88, qmGoldMask);`)
        // Replace outdoor sun lighting with raytraced baked window & lamp light + baked environment reflections.
        .replace("#include <lights_fragment_begin>", `#include <lights_fragment_begin>
  reflectedLight.directDiffuse = vec3(0.0);
  reflectedLight.directSpecular = vec3(0.0);
  reflectedLight.indirectDiffuse = vec3(0.0);
  reflectedLight.indirectSpecular = vec3(0.0);
  {
    vec3 N = normalize(vHallNrm);
    vec3 Vdir = normalize(uHallCamLoc - vHallLoc);
    // Unpack gamma-2.0 raytraced window daylight (R), slanted stained-glass beams (G), warm lamps (B), and hemisphere AO (A):
    float bWin = qmBaked.r * qmBaked.r;
    float bBeam = qmBaked.g * qmBaked.g;
    float bLamp = qmBaked.b * qmBaked.b;
    float bAo = clamp(qmBaked.a, 0.08, 1.0);

    // Subtle stained-glass chromatic tint on the slanted window beams reaching columns, pews and floor:
    vec3 beamTint = mix(
      mix(vec3(0.62, 0.82, 1.18), vec3(1.14, 0.72, 0.68), 0.5 + 0.5 * sin(vHallLoc.x * 0.42)),
      vec3(1.08, 0.94, 0.66),
      0.5 + 0.5 * cos(vHallLoc.z * 0.55)
    );
    float sunSlant = 1.0 + 0.25 * uHallSunSide * clamp(-sign(vHallLoc.z), -1.0, 1.0);

    // Dim basilica diffuse light: dark upper vaults, crisp light falling from high windows, deep shade under galleries.
    vec3 dayIrr = vec3(0.84, 0.90, 1.02) * (bWin * 0.91 * uHallDay)
      + beamTint * (bBeam * 0.80 * uHallDay * sunSlant)
      + vec3(0.020, 0.023, 0.030) * (uHallDay * bAo);

    // West doorway daylight spill when door leaves swing open:
    float porchSpill = uHallDoor * exp(-max(0.0, vHallLoc.x - 1.4) * 0.24) * exp(-(vHallLoc.z * vHallLoc.z) / 12.0);
    vec3 doorIrr = vec3(1.0, 0.95, 0.86) * (porchSpill * (0.28 + 0.72 * uHallDay) * (0.56 + 0.44 * clamp(-N.x + 0.45 * N.y, 0.0, 1.0)));

    // Raytraced warm lamps on mosaics, columns, choir reliefs, high altar & votive candles:
    vec3 lampIrr = vec3(1.04, 0.73, 0.38) * (bLamp * 1.18 * uHallLamp)
      + vec3(0.016, 0.011, 0.007) * (uHallLamp * bAo);

    vec3 totalIrr = dayIrr + doorIrr + lampIrr;
    reflectedLight.indirectDiffuse = diffuseColor.rgb * (1.0 - metalnessFactor * 0.58) * totalIrr;

    // Gold mosaic tesserae, brass lamps and polished marble reflect the baked surrounding panorama:
    float ndv = max(0.001, dot(N, Vdir));
    float fres = pow(1.0 - ndv, 4.0);
    vec3 f0 = mix(vec3(0.038), diffuseColor.rgb * vec3(1.30, 1.08, 0.62), metalnessFactor);
    vec3 F = f0 + (max(vec3(1.0 - roughnessFactor), f0) - f0) * fres;
    vec3 R = reflect(-Vdir, N);
    vec3 envCol = qmSampleHallEnv(R, roughnessFactor);
    float envScale = (0.38 * uHallDay + 0.46 * uHallLamp) * mix(bAo, 1.0, 0.55 * qmGoldMask);
    reflectedLight.indirectSpecular = F * envCol * envScale * (${isMarble ? "0.75" : "1.45"});
  }
  // The even light and the sky of the streets outside (added after this) reach as far in here as the
  // openings let them.
  float qmOpen = min(1.2, 0.08 + 1.75 * qmBaked.a * qmBaked.a);
  irradiance *= qmOpen;`)
        .replace("#include <lights_fragment_maps>", `#include <lights_fragment_maps>
  iblIrradiance *= qmOpen;
  radiance *= qmOpen;`);
    };
    mat.customProgramCacheKey = () =>
      `hall-rt-${isGold ? "gold" : isMarble ? "marble" : isWood ? "wood" : isMetal ? "metal" : "stone"}-${src.map ? "m" : "c"}`;
    return keep(mat);
  }

  // Continue the sill over the same sloping apron used by the feet.
  // A circular street can end short of the straight edge of the porch.
  function paveApron(h, materials, keep) {
    const tile = h.floor.paving;
    if (!tile) { return null; }
    const mat = [...materials.values()].find(m => m.name === tile.material);
    if (!mat) { return null; }
    const [start, end, half] = h.apron;
    const [left, top, right, bottom] = tile.uv;
    const g = new THREE.PlaneGeometry(1, 1, 10, 8);
    const { position, uv } = g.attributes;
    const light = new Float32Array(position.count * 4);
    for (let i = 0; i < position.count; i++) {
      const a = uv.getX(i), b = uv.getY(i);
      const u = start + (end - start) * a, w = half * (1 - 2 * b);
      position.setXYZ(i, u, h.floorHeightLocal(u, w) - h.oy - 0.008, w);
      uv.setXY(i, left + (right - left) * b, top + (bottom - top) * a);
      light.set([0.5, 0, 0, 0.92], i * 4);
    }
    g.setAttribute("color", new THREE.BufferAttribute(light, 4));
    g.computeVertexNormals();
    keep(g);
    const mesh = new THREE.Mesh(g, mat);
    mesh.name = "hall-apron";
    mesh.userData.outerPortal = true;
    return mesh;
  }

  let hostCtx = null;

  async function loadHall(h) {
    if (h.loaded || h.loading || !hostCtx) { return; }
    h.loading = true;
    const host = hostCtx;
    const { arrivals } = host;
    // The world drains its resources once. Own each delivery here until
    // the whole hall is ready, including when a sibling request fails.
    const pending = new Set(), used = new Set();
    const release = () => {
      for (const obj of pending) {
        obj.dispose();
        if (obj.isTexture) { obj.image?.close?.(); }
      }
      pending.clear();
    };
    host.loads.add(release);
    const keep = obj => { pending.add(obj); used.add(obj); return obj; };
    const collect = asset => {
      if (asset?.isTexture) { pending.add(asset); }
      asset?.scene?.traverse(o => {
        if (o.geometry) { pending.add(o.geometry); }
        if (!o.material) { return; }
        for (const mat of Array.isArray(o.material) ? o.material : [o.material]) {
          pending.add(mat);
          for (const v of Object.values(mat)) { if (v?.isTexture) { pending.add(v); } }
        }
      });
      if (!host.loads.has(release)) { release(); }
      return asset;
    };
    const loader = new GLTFLoader();
    try {
      const models = h.files.models || [];
      const envJob = h.files.env
        ? new THREE.TextureLoader().loadAsync(SHIPPED + h.files.env).catch(() => null)
        : Promise.resolve(null);
      const [scenes, envTex] = await Promise.all([
        Promise.all(models.map(file => loader.loadAsync(SHIPPED + file).then(collect))),
        envJob.then(collect),
      ]);
      if (host !== hostCtx) { return; }
      if (envTex) {
        envTex.colorSpace = THREE.LinearSRGBColorSpace;
        envTex.generateMipmaps = true;
        envTex.minFilter = THREE.LinearMipmapLinearFilter;
        envTex.magFilter = THREE.LinearFilter;
        envTex.wrapS = THREE.RepeatWrapping;
        envTex.wrapT = THREE.ClampToEdgeWrapping;
        keep(envTex);
      }
      const portal = new THREE.Group();
      portal.name = "hall-portal";
      const interior = new THREE.Group();
      interior.name = "hall-interior";
      const matCache = new Map();
      const getMat = (src) => {
        const key = (src.name || "hall") + "|" + (src.map?.uuid || "") + "|" + (src.color?.getHexString?.() || "");
        if (!matCache.has(key)) { matCache.set(key, dressInteriorMaterial(src, h, keep)); }
        return matCache.get(key);
      };

      const yaw = Math.atan2(-h.az, h.ax);
      const placeInHall = (obj) => {
        obj.position.set(h.ox, h.oy, h.oz);
        obj.rotation.set(0, yaw, 0);
        obj.updateMatrix();
        obj.matrixAutoUpdate = false;
      };
      placeInHall(portal);
      placeInHall(interior);

      let tris = 0;
      const meshes = [], leaves = [];
      const staticBuckets = new Map();
      for (const gltf of scenes) {
        gltf.scene.updateMatrixWorld(true);
        const children = [...gltf.scene.children];
        for (const child of children) {
          const isPortal = /^portal|^door_leaf/i.test(child.name || "");
          const isLeaf = /^door_leaf/i.test(child.name || "");
          if (isLeaf || isPortal) {
            child.traverse((o) => {
              if (!o.isMesh) { return; }
              if (!o.geometry.attributes.normal) { o.geometry.computeVertexNormals(); }
              if (!o.geometry.attributes.color) {
                const count = o.geometry.attributes.position.count;
                const ones = new Float32Array(count * 4).fill(0.75);
                o.geometry.setAttribute("color", new THREE.BufferAttribute(ones, 4));
              }
              keep(o.geometry);
              const srcMats = Array.isArray(o.material) ? o.material : [o.material];
              const dressed = srcMats.map(getMat);
              o.material = Array.isArray(o.material) ? dressed : dressed[0];
              o.castShadow = false;
              o.receiveShadow = false;
              const idx = o.geometry.index;
              tris += (idx ? idx.count : o.geometry.attributes.position.count) / 3;
              meshes.push(o);
            });
            if (isLeaf) {
              const sign = child.name.includes("_plus") ? 1 : -1;
              const isSide = child.name.includes("_side");
              const bounds = new THREE.Box3();
              const local = child.matrixWorld.clone().invert();
              child.traverse(o => {
                if (!o.isMesh) { return; }
                o.geometry.computeBoundingBox();
                const relative = new THREE.Matrix4().multiplyMatrices(local, o.matrixWorld);
                bounds.union(o.geometry.boundingBox.clone().applyMatrix4(relative));
              });
              child.userData.bounds = bounds;
              child.userData.inverse = child.matrix.clone().invert();
              child.userData.open = 0;
              child.userData.baseYaw = child.rotation.y;
              child.userData.hingeSign = sign;
              child.userData.isSide = isSide;
              child.userData.centerW = child.position.z + (bounds.min.z + bounds.max.z) / 2;
              child.userData.outerPortal = child.position.x < (h.door.u ?? 1.52) + 1.5;
              leaves.push(child);
              portal.add(child);
            } else {
              child.userData.outerPortal = true;
              portal.add(child);
            }
          } else {
            child.traverse((o) => {
              if (!o.isMesh) { return; }
              const g = o.geometry.clone();
              o.updateWorldMatrix(true, false);
              if (o.matrixWorld.elements.some((v, idx) => Math.abs(v - (idx % 5 === 0 ? 1 : 0)) > 1e-6)) {
                g.applyMatrix4(o.matrixWorld);
              }
              if (!g.attributes.normal) { g.computeVertexNormals(); }
              if (!g.attributes.color) {
                const count = g.attributes.position.count;
                const ones = new Float32Array(count * 4).fill(0.75);
                g.setAttribute("color", new THREE.BufferAttribute(ones, 4));
              }
              const mat = getMat(Array.isArray(o.material) ? o.material[0] : o.material);
              if (!staticBuckets.has(mat)) { staticBuckets.set(mat, []); }
              staticBuckets.get(mat).push(g);
              const idx = g.index;
              tris += (idx ? idx.count : g.attributes.position.count) / 3;
            });
          }
        }
      }
      for (const [mat, geos] of staticBuckets) {
        const merged = geos.length === 1 ? geos[0] : mergeGeometries(geos, false);
        if (geos.length > 1) { geos.forEach(g => g.dispose()); }
        merged.computeBoundingSphere();
        keep(merged);
        const m = new THREE.Mesh(merged, mat);
        m.castShadow = false;
        m.receiveShadow = false;
        interior.add(m);
        meshes.push(m);
      }

      const apron = paveApron(h, matCache, keep);
      if (apron) {
        portal.add(apron);
        meshes.push(apron);
        tris += apron.geometry.index.count / 3;
      }
      portal.visible = false;
      interior.visible = false;
      if (arrivals) {
        await arrivals.bring([portal, interior], 8);
        if (host !== hostCtx) { return; }
      } else {
        portal.visible = true;
        interior.visible = true;
      }
      for (const obj of used) {
        host.keep(obj);
        pending.delete(obj);
      }
      if (envTex) { uHallEnv.value = envTex; uHallHasEnv.value = 1; }
      h.leafMeshes.push(...leaves);
      h.portalGroup = portal;
      h.interiorGroup = interior;
      h.triangles = Math.round(tris);
      h.drawMeshes = meshes;
      // The side sensors only become available with their meshes.
      h.sideDoorTarget = sideTarget(h);
      moveLeaves(h, 0, true);
      h.rootGroup.add(portal, interior);
      h.rootGroup.updateMatrixWorld(true);
      h.loaded = true;
    } catch (err) {
      if (host === hostCtx) { h.failed = true; }
    } finally {
      host.loads.delete(release);
      release();
      h.loading = false;
    }
  }

  function advance(open, want, dt, snap) {
    if (snap) { return want; }
    return want ? Math.min(1, open + dt * OPEN_RATE) : Math.max(0, open - dt * 1.9);
  }

  function moveLeaves(h, dt, snap) {
    if (!h.leafMeshes.length) {
      h.doorOpen = advance(h.doorOpen, h.doorTarget, dt, snap);
      return;
    }
    const body = h.walker;
    h.doorOpen = h.sideDoorOpen = 0;
    for (const leaf of h.leafMeshes) {
      const data = leaf.userData;
      const want = data.isSide ? h.sideDoorTarget : h.doorTarget;
      const open = Math.abs(data.open);
      if (open !== want) {
        // Keep the usual swing unless a runner can reach it before it opens.
        const e = data.inverse.elements;
        const x = body ? e[0] * body.u + e[8] * body.w + e[12] : 0;
        const reach = data.bounds.max.z - data.bounds.min.z + BODY + PACE.run / OPEN_RATE;
        const direction = Math.sign(data.open) || (x > 0 && x <= reach ? -1 : 1);
        const angle = direction * data.hingeSign * SWING;
        // Someone can arrive mid-swing. Back up to closed before choosing
        // the opposite side. Check the return arc too.
        const back = want && open && body && sweeps(leaf, body, (1 - open) * angle);
        const next = advance(open, back ? 0 : want, dt, snap);
        // A newly delivered leaf has no previous pose to sweep from.
        if (next !== open && (!body || !h.loaded || !sweeps(leaf, body, (next - open) * angle))) {
          data.open = direction * next;
          leaf.rotation.y = data.baseYaw + angle * next;
          leaf.updateMatrix();
          data.inverse.copy(leaf.matrix).invert();
        }
      }
      if (data.isSide) { h.sideDoorOpen = Math.max(h.sideDoorOpen, Math.abs(data.open)); }
      else { h.doorOpen = Math.max(h.doorOpen, Math.abs(data.open)); }
    }
  }

  // The street already clips stone faces. Allow for the thickness of
  // the jambs and piers too, even when the camera tilts up close to one.
  const ray = new THREE.Ray(), hit = new THREE.Vector3(), box = new THREE.Box3();
  const local = new THREE.Matrix4(), end = new THREE.Vector3(), line = new THREE.Ray();
  function sight(target, offset) {
    let limit = 1;
    for (const h of list) {
      if (!h.loaded) { continue; }
      local.copy(h.portalGroup.matrixWorld).invert();
      ray.origin.copy(target).applyMatrix4(local);
      end.copy(target).add(offset).applyMatrix4(local);
      const span = ray.origin.distanceTo(end);
      if (!span || ray.origin.x + span < h.uMin || ray.origin.x - span > h.uMax ||
          Math.abs(ray.origin.z) > h.wMax + span) { continue; }
      ray.direction.subVectors(end, ray.origin).normalize();
      const test = () => {
        box.expandByScalar(0.14);
        if (ray.intersectBox(box, hit)) {
          limit = Math.min(limit, ray.origin.distanceTo(hit) / span);
        }
      };
      for (const [u, w, a, b, bottom = 0, top = 12] of h.pillars) {
        box.min.set(u - a, bottom, w - b);
        box.max.set(u + a, top, w + b);
        test();
      }
      for (const [u, a, w, b, height] of h.ceilings) {
        box.min.set(u, height, w);
        box.max.set(a, height, b);
        test();
      }
      line.copy(ray);
      const rotated = ({ bounds, inverse }) => {
        ray.copy(line).applyMatrix4(inverse);
        box.copy(bounds);
        test();
      };
      for (const wall of h.wallFrames) { rotated(wall); }
      for (const leaf of h.leafMeshes) { rotated(leaf.userData); }
    }
    return limit;
  }

  let walkerActive = false;
  let prevCamX = NaN, prevCamZ = NaN;

  function sideTarget(h) {
    const { u, v, w, onFoot } = h.probe;
    const radius = h.sideDoorTarget ? 5.2 : 4.2;
    if (!onFoot || Math.abs(u - (h.door.u ?? 1.52)) > radius || Math.abs(v) >= 4.8) { return 0; }
    return h.leafMeshes.some(({ userData: leaf }) =>
      leaf.isSide && Math.abs(w - leaf.centerW) <= 1.75) ? 1 : 0;
  }

  function updateDoors(dt, probePack, onFoot, snap, groundProbe) {
    let anyOpen = 0;
    for (const h of list) {
      const probe = h.probe;
      if (probePack) { h.toLocal(probePack.x, probePack.y ?? h.oy, probePack.z, probe); }
      probe.onFoot = Boolean(probePack && onFoot);
      h.walker = groundProbe && probePack ? probe : null;
      let wantMain = 0;
      // Only a pedestrian can open the door. Boarding a vehicle in the
      // detection area does not clear a door that is already open.
      if (probePack && (onFoot || h.doorTarget)) {
        const du = probe.u - (h.door.senseU ?? h.door.u ?? 1.52);
        const openR = h.door.openRadius ?? 4.8;
        const closeR = h.door.closeRadius ?? 5.6;
        const threshold = h.doorTarget > 0.5 ? closeR : openR;
        const halfW = (h.door.senseWidth ?? h.door.width ?? 5.36) * 0.5 + 1.1;
        if (Math.abs(du) <= threshold && Math.abs(probe.w) <= halfW) {
          // Outside the apron the walk supplies no hall floor. The street
          // can be far above the pack's zero, even right by the entrance.
          if (groundProbe && probe.u < h.apron[0] && wayHeight) {
            const y = wayHeight(probePack.x, probePack.z);
            if (Number.isFinite(y)) { probe.v = y - h.oy; }
          }
          if (Math.abs(probe.v) < 5.5) { wantMain = 1; }
        }
      }
      h.doorTarget = wantMain;
      h.sideDoorTarget = sideTarget(h);
      moveLeaves(h, dt, snap);
      anyOpen = Math.max(anyOpen, h.doorOpen, h.sideDoorOpen);
    }
    uHallDoor.value = anyOpen;
  }

  function step(dt, walkerPack, onFoot = true) {
    walkerActive = true;
    updateDoors(dt, walkerPack, onFoot, false, true);
  }

  function attach({ group, arrivals, keep, frameUniform }) {
    const root = new THREE.Group();
    root.name = "halls";
    group.add(root);
    if (frameUniform) { uHallFrame.value = frameUniform.value; }
    for (const h of list) {
      const sub = new THREE.Group();
      sub.name = "hall-" + h.id;
      root.add(sub);
      h.rootGroup = sub;
    }
    hostCtx = { loads: new Set(), group, root, arrivals, keep: keep || (x => x), frameUniform };
    return root;
  }

  // The city owns visibility, including fades while the hall is closed.
  // Layers apply per object, so include children added since the last frame.
  const masked = new Map();
  let frame = 0;
  function mask(obj) {
    if (!obj || obj === hostCtx?.root) { return; }
    const entry = masked.get(obj);
    if (entry?.frame === frame) { return; }
    if (entry) { entry.frame = frame; }
    else {
      masked.set(obj, { frame, layers: obj.layers.mask });
      obj.layers.disableAll();
    }
    for (const child of obj.children) { mask(child); }
  }
  function cullExterior(exterior) {
    frame++;
    if (exterior) { for (const obj of exterior) { mask(obj); } }
    for (const [obj, entry] of masked) {
      if (entry.frame === frame) { continue; }
      obj.layers.mask = entry.layers;
      masked.delete(obj);
    }
  }
  function withExterior(draw) {
    for (const [obj, entry] of masked) { obj.layers.mask = entry.layers; }
    try { return draw(); }
    finally { for (const obj of masked.keys()) { obj.layers.disableAll(); } }
  }

  function live({ dt = 0, walkerPack = null, onFoot = true, cameraPack = null, light = null, frameMatrix = null, exterior = null, onCredits = null }) {
    if (frameMatrix) { uHallFrame.value.copy(frameMatrix); }
    if (walkerActive) {
      walkerActive = false;
    } else {
      const doorProbe = walkerPack || cameraPack;
      let snap = false;
      if (!walkerPack && cameraPack) {
        snap = !Number.isFinite(prevCamX) || Math.hypot(cameraPack.x - prevCamX, cameraPack.z - prevCamZ) > 7.5;
        prevCamX = cameraPack.x;
        prevCamZ = cameraPack.z;
      }
      if (doorProbe) { updateDoors(dt, doorProbe, walkerPack ? onFoot : true, snap, Boolean(walkerPack)); }
    }

    if (light) {
      const elev = light.elevation ?? 25;
      const azim = (light.azimuth ?? 180) * RAD;
      // Smooth daylight through windows from dawn (-2 deg) to bright day (30 deg).
      uHallDay.value = smooth(-3, 24, elev) * (0.55 + 0.45 * smooth(4, 42, elev));
      const h0 = list[0];
      const sunEast = Math.sin(azim), sunSouth = -Math.cos(azim);
      uHallSunSide.value = clamp(sunEast * h0.rx + sunSouth * h0.rz, -1, 1);
      // Warm lamps & candles stay softly lit by day and shine richly in the evening.
      const eve = 1 - smooth(-2, 12, elev);
      uHallLamp.value = 0.68 + 1.25 * eve;
    }

    const probe = cameraPack || walkerPack;
    if (cameraPack) {
      list[0].toLocal(cameraPack.x, cameraPack.y ?? list[0].oy + 1.7, cameraPack.z, locTmp);
      uHallCamLoc.value.set(locTmp.u, locTmp.v, locTmp.w);
    }
    if (probe) {
      for (const h of list) {
        const z = h.zone;
        const dist = Math.hypot(probe.x - z.x, (probe.y ?? h.oy) - z.y, probe.z - z.z);
        const wDist = walkerPack ? Math.hypot(walkerPack.x - z.x, (walkerPack.y ?? h.oy) - z.y, walkerPack.z - z.z) : Infinity;
        if (Math.min(dist, wDist) <= z.r) {
          if (!h.loaded && !h.loading && !h.failed) {
            loadHall(h);
          }
          if (!h.creditsPromise && h.files.credits) {
            loadCredits(onCredits);
          }
        }
        if (h.loaded) {
          const camState = cameraPack ? cameraState(cameraPack.x, cameraPack.y, cameraPack.z) : { inside: false, closed: false };
          const nearZone = Math.min(dist, wDist) <= z.r + 15;
          h.portalGroup.visible = nearZone;
          h.interiorGroup.visible = nearZone && (camState.inside || h.doorOpen >= 0.01 || h.sideDoorOpen >= 0.01);
          const hideOuterPorch = camState.closed && uHallCamLoc.value.x > (h.door.u ?? 1.52) + 4.8;
          for (let i = 0; i < h.portalGroup.children.length; i++) {
            const ch = h.portalGroup.children[i];
            if (ch.userData.outerPortal) { ch.visible = !hideOuterPorch; }
          }
        }
      }
    }

    const closed = cameraPack && cameraState(cameraPack.x, cameraPack.y, cameraPack.z).closed;
    if (closed || masked.size) { cullExterior(closed && exterior); }
  }

  function meterTarget(cameraPack, baseAnchor, baseShare) {
    if (!cameraPack) { return { anchor: baseAnchor, share: baseShare }; }
    const enc = enclosure(cameraPack.x, cameraPack.y, cameraPack.z);
    if (enc <= 0.001) { return { anchor: baseAnchor, share: baseShare }; }
    // Dim interior anchor so stepping inside opens calmly without washing out the dim basilica.
    const indoorAnchor = -3.84;
    return {
      anchor: baseAnchor + (indoorAnchor - baseAnchor) * enc,
      share: baseShare + (0.62 - baseShare) * enc,
    };
  }

  function loadCredits(onCredits) {
    const host = hostCtx;
    const jobs = [];
    for (const h of list) {
      if (!h.files.credits) { continue; }
      if (!h.creditsPromise) {
        h.creditsPromise = fetch(SHIPPED + h.files.credits, { cache: "no-cache", credentials: "same-origin" })
          .then(r => (r.ok ? r.text() : ""))
          .then(txt => {
            if (host !== hostCtx) { return ""; }
            h.creditsText = txt.trim();
            if (onCredits && h.creditsText) { onCredits(h.creditsText); }
            return h.creditsText;
          })
          .catch(() => "");
      }
      jobs.push(h.creditsPromise);
    }
    return Promise.all(jobs);
  }

  function creditsTexts() {
    return list.map(h => h.creditsText).filter(Boolean);
  }

  function stats() {
    return list.map(h => {
      let draws = 0, visibleTris = 0;
      if (h.rootGroup) {
        h.rootGroup.traverse((o) => {
          if (o.isMesh && o.visible && o.parent?.visible !== false) {
            draws += 1;
            const idx = o.geometry.index;
            visibleTris += (idx ? idx.count : o.geometry.attributes.position.count) / 3;
          }
        });
      }
      return {
        id: h.id,
        loaded: h.loaded,
        loading: h.loading,
        doorOpen: +h.doorOpen.toFixed(3),
        draws,
        visibleTriangles: Math.round(visibleTris),
        totalTriangles: h.triangles,
      };
    });
  }

  function dispose() {
    cullExterior(null);
    for (const release of hostCtx?.loads || []) { release(); }
    hostCtx?.loads.clear();
    hostCtx = null;
  }

  return {
    list,
    box: [bx0, bz0, bx1, bz1],
    distance,
    nearestInside,
    planned,
    clear,
    blocksVehicle,
    height,
    enclosure,
    cameraState,
    sight,
    patchMaterial,
    crosses,
    addSurfaces,
    carveGrid,
    registerSeats,
    attach,
    step,
    live,
    loadHall: (idx = 0) => loadHall(list[idx]),
    withExterior,
    meterTarget,
    loadCredits,
    creditsTexts,
    stats,
    dispose,
  };
}
