import * as THREE from "./three.js";
import "./real-way.js";
import "./real-hall.js";

const stipple = "fract(dot(floor(gl_FragCoord.xy), vec2(0.75488, 0.56984)))";

// A low crown can surround the camera even when the trunk is beside the
// player. Thin only the leaves between them, with a fixed screen pattern.
export const LEAF_CLEARANCE = /* glsl */ `
  uniform vec2 uWalkEye;
  void clearView(vec3 eye) {
    if (uWalkEye.x <= 0.0 || -eye.z >= uWalkEye.x) { return; }
    vec3 p = eye * uWalkEye.y;
    float ahead = (uWalkEye.x + eye.z) * uWalkEye.y;
    float side = length(p.xy * vec2(1.0, 0.55));
    float fade = min(3.0 * ahead, 3.0 * (0.94 - side));
    if (fade > ${stipple}) { discard; }
  }`;

const CORNERS = [[-1, -1], [-1, 1], [0, -1], [0, 1], [1, -1], [1, 1]];

/* The edge of a walk in map metres. The district faces the site's axes.
   A survey can be offset and turned inside it. */
export function boundary({ bounds, grid, limits, ways = null, halls = null, palace = null, x = 0, z = 0, turn = 0 }) {
  const rect = bounds || limits || [grid.x0, grid.z0,
    grid.x0 + grid.nx * grid.cell, grid.z0 + grid.nz * grid.cell];
  const [left, top, right, bottom] = rect;
  const c = Math.cos(turn), s = Math.sin(turn);
  function site(u, v) {
    return { x: x + c * u + s * v, z: z + c * v - s * u };
  }
  function boxDistance(u, v, radius, depth) {
    return Math.min(u - left - radius, right - u - radius, v - top - depth, bottom - v - depth);
  }
  function distance(a, b, radius = 0, depth = radius) {
    const u = (a - x) * c - (b - z) * s, v = (b - z) * c + (a - x) * s;
    let d = boxDistance(u, v, radius, depth);
    if (ways) { d = Math.max(d, ways.distance(u, v, radius, depth)); }
    if (halls) { d = Math.max(d, halls.distance(u, v, radius, depth)); }
    if (palace) { d = Math.max(d, palace.distance(u, v, radius, depth)); }
    return d;
  }
  // A road or a path that leads on. Walls and houses stand beside it, and the map does not end there.
  function leadsOn(a, b) {
    return Boolean(ways) && ways.distance((a - x) * c - (b - z) * s, (b - z) * c + (a - x) * s, 0) > 0;
  }
  function fits(body, a, b, yaw) {
    if (!ways && !halls && !palace) {
      const l = Math.abs(Math.cos(yaw - turn)), w = Math.abs(Math.sin(yaw - turn));
      return distance(a, b, l * body.w + w * body.d, w * body.w + l * body.d) > 0;
    }
    const u = (a - x) * c - (b - z) * s, v = (b - z) * c + (a - x) * s;
    const alpha = yaw - turn, ca = Math.cos(alpha), sa = Math.sin(alpha);
    for (let i = 0; i < CORNERS.length; i++) {
      const lx = CORNERS[i][0] * body.w, lz = CORNERS[i][1] * body.d;
      const pu = u + lx * ca + lz * sa, pv = v + lz * ca - lx * sa;
      if (halls?.blocksVehicle(pu, pv, 0.15) || palace?.blocks(pu, pv, 0.15)) { return false; }
      const wd = ways ? ways.distance(pu, pv, 0, 0) : -Infinity;
      if (Math.max(boxDistance(pu, pv, 0, 0), wd, palace?.distance(pu, pv) ?? -Infinity) <= 0) { return false; }
    }
    return true;
  }
  function inside(a, b, r) {
    const u = (a - x) * c - (b - z) * s, v = (b - z) * c + (a - x) * s;
    const bu = Math.min(right - r, Math.max(left + r, u));
    const bv = Math.min(bottom - r, Math.max(top + r, v));
    if (!ways && !halls && !palace) { return site(bu, bv); }
    const bd = boxDistance(u, v, r, r);
    const wn = ways ? ways.nearestInside(u, v, r) : { u: bu, v: bv, margin: -Infinity };
    const hn = halls ? halls.nearestInside(u, v, r) : { u: bu, v: bv, margin: -Infinity };
    if (palace) {
      const p = palace.nearestInside(u, v, r);
      if (p.margin >= 0) { return site(u, v); }
      if (p.margin > Math.max(bd, wn.margin, hn.margin)) { return site(p.u, p.v); }
    }
    if (bd >= 0 || wn.margin >= 0 || hn.margin >= 0) { return site(u, v); }
    const db = (u - bu) ** 2 + (v - bv) ** 2;
    const dw = ways ? (u - wn.u) ** 2 + (v - wn.v) ** 2 : Infinity;
    const dh = halls ? (u - hn.u) ** 2 + (v - hn.v) ** 2 : Infinity;
    if (dh < dw && dh < db) { return site(hn.u, hn.v); }
    return dw < db ? site(wn.u, wn.v) : site(bu, bv);
  }
  return {
    bounds: rect, cut: Boolean(limits), ways, halls,
    edgeIntervals: ways ? ways.edgeIntervals : null,
    distance, site, fits, inside, leadsOn,
  };
}

// A printed skyline on the panels closing unfinished streets.
function skyline() {
  const paper = document.createElement("canvas");
  paper.width = 1536;
  paper.height = 384;
  const pen = paper.getContext("2d");
  const rect = (colour, x, y, w, h) => {
    pen.fillStyle = colour;
    pen.fillRect(x, y, w, h);
  };
  const ink = "#153543", gold = "#ecaf56";
  const gradient = pen.createLinearGradient(0, 0, 0, 294);
  gradient.addColorStop(0, "#397083");
  gradient.addColorStop(1, "#9cb7aa");
  rect(gradient, 0, 0, 1536, 384);
  pen.fillStyle = "#ffdb95";
  pen.beginPath();
  pen.arc(395, 136, 72, 0, Math.PI * 2);
  pen.fill();
  for (let layer = 0; layer < 2; layer++) {
    const tone = layer ? "#214d58" : "#52828a";
    const width = layer ? 96 : 64;
    for (let x = 0; x < 1536; x += width) {
      const y = 115 + layer * 61 + Math.round(38 * Math.cos((x + layer) * 0.012));
      const height = 15 + 12 * (x / width % 3);
      rect(tone, x, y, width, 300 - y);
      pen.fillStyle = tone;
      pen.beginPath();
      pen.moveTo(x, y + 1);
      pen.lineTo(x + width * 0.45, y - height);
      pen.lineTo(x + width, y + 1);
      pen.fill();
      rect(tone, x + width * 0.68, y - height, 9, height);
      if (layer) {
        for (let i = 0; i < 4; i++) {
          for (let j = y + 14; j < 270; j += 28) {
            const light = (x / width + i * 3 + Math.floor(j / 28)) % 7 === 0;
            rect(light ? gold : "#396b71", x + 10 + 22 * i, j, 10, 16);
          }
        }
      }
    }
  }
  rect(ink, 0, 0, 1536, 12);
  rect(gold, 0, 14, 1536, 3);
  rect(ink, 0, 292, 1536, 92);
  rect(gold, 0, 292, 1536, 4);
  for (let x = 0; x < 1536; x += 192) {
    rect("#0e2530", x, 0, 6, 324);
    rect("#6e918b", x + 6, 0, 2, 324);
    for (const y of [22, 281]) { rect("#a4b1a6", x + 1, y, 3, 3); }
  }
  rect("#585754", 0, 324, 1536, 60);
  rect("#d8c9ad", 0, 324, 1536, 5);
  rect(gold, 0, 338, 1536, 2);
  for (let x = 0; x < 1536; x += 192) { rect("#353d3e", x, 341, 4, 43); }
  for (let y = 346; y < 384; y += 8) { rect("#494943", 0, y, 1536, 1); }
  const texture = new THREE.CanvasTexture(paper);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.RepeatWrapping;
  return texture;
}

// The side of a panel can fill half the screen as the eye passes it.
// Fade along its normal before crossing the plane. Keep the paving solid.
function passPanel(shader) {
  const varying = "varying float vPanel;\n";
  shader.vertexShader = varying + shader.vertexShader
    .replace("#include <project_vertex>", `#include <project_vertex>
      float gap = -dot(mvPosition.xyz, normalize(transformedNormal));
      vPanel = abs(normal.y) > 0.5 ? 1.0 :
        smoothstep(0.0, 1.6, gap / length(modelViewMatrix[0].xyz));`);
  shader.fragmentShader = varying + shader.fragmentShader
    .replace("#include <alphahash_fragment>", `#include <alphahash_fragment>
      if (vPanel <= ${stipple}) { discard; }`);
}

// Front faces look into the walk. An eye above or behind the limit can
// still see the walker. Where roads continue, paint the limit on the road.
// `mouths`, in the outline's own metres: dark openings the traffic comes from (real-roads.js).
export function markEdge(outline, ground, streetLevel, mouths = []) {
  const [x, z, u, v] = outline.bounds;
  const corners = [[x, z], [u, z], [u, v], [x, v]];
  const positions = [], uv = [], indices = [], shade = [];
  for (let i = streetLevel ? 0 : 1; i < 4; i++) {
    const [a, b] = corners[i], [c, d] = corners[(i + 1) % 4];
    const length = Math.hypot(c - a, d - b);
    const count = Math.ceil(length / (streetLevel ? 2 : 1.5));
    const nx = (b - d) / length, nz = (c - a) / length;
    function point(t, inset) {
      return outline.site(a + (c - a) * t + inset * nx, b + (d - b) * t + inset * nz);
    }
    const quad = k => indices.push(k, k + 2, k + 1, k + 1, k + 2, k + 3);
    if (streetLevel) {
      const heightAt = t => {
        const n = Math.max(0, Math.min(1, t));
        const e = Math.max(x + 0.3, Math.min(u - 0.3, a + (c - a) * n));
        const f = Math.max(z + 0.3, Math.min(v - 0.3, b + (d - b) * n));
        return streetLevel(e, f);
      };
      const cuts = outline.edgeIntervals?.(a, b, c, d) ?? []; // where a way leaves, nothing closes the street
      const open = t => cuts.some(([from, to]) => t > from && t < to);
      const stops = Array.from({ length: count + 1 }, (_, j) => [j / count, 1]).filter(([t]) => !open(t));
      for (const m of mouths) {
        if (m.nx * nx + m.nz * nz > -0.5) { continue; }
        const middle = ((m.x - a) * (c - a) + (m.z - b) * (d - b)) / length / length;
        const from = middle - m.half / length, to = middle + m.half / length;
        if (cuts.some(([t0, t1]) => t0 < to && t1 > from)) { continue; }
        for (const s of stops) { if (Math.abs(s[0] - middle) < to - middle) { s[1] = 0; } }
        stops.push([from, 1], [from, 0], [to, 0], [to, 1]);
      }
      for (const [from, to] of cuts) { stops.push([from, 1], [to, 1, true]); }
      stops.sort(([j], [k]) => j - k);
      let start = positions.length / 3;
      for (const [t, light, anew] of stops) {
        const p = point(t, 0), dt = 1 / count;
        const h = t > dt / 2 && t < 1 - dt / 2
          ? (heightAt(t - dt) + 2 * heightAt(t) + heightAt(t + dt)) / 4 : heightAt(t);
        const s = t * Math.round(length / 10);
        const k = positions.length / 3, dark = light || 0.035;
        if (anew) { start = k; }
        positions.push(p.x, h - 1.2, p.z, p.x, h + 2.52, p.z);
        shade.push(dark, dark, dark, dark, dark, dark);
        uv.push(s, -0.45, s, 1);
        if (!outline.cut) {
          if (k > start) { quad(k - 2); }
          continue;
        }
        // A survey can end between paving triangles. Cap the seam from both
        // sides, with mitred corners for the view back towards the street. Beside a way on it ends flush.
        const apron = Math.min(1, length / 6 * cuts.reduce((m, [from, to]) =>
          Math.min(m, Math.abs(t - from), Math.abs(t - to)), Infinity));
        const skew = (1 - 2 * t) * apron;
        const foot = inset => outline.site(
          a + (c - a) * t + inset * (nx + nz * skew), b + (d - b) * t + inset * (nz - nx * skew));
        const inner = foot(1.4 * apron), outer = foot(-6 * apron);
        positions.push(inner.x, h - 0.21, inner.z, p.x, h - 0.17, p.z,
          p.x, h + 0.1 * apron, p.z, outer.x, h + 0.32 * apron, outer.z);
        shade.push(...Array(12).fill(1));
        uv.push(s, 0.08, s, 0.08, s, 0.13, s, 0);
        if (k > start) {
          for (const n of [k, k + 2, k + 4]) {
            indices.push(n - 6, n, n - 5, n - 5, n, n + 1);
          }
        }
      }
    } else {
      for (let j = 0; j < count; j++) {
        const k = positions.length / 3;
        for (const offset of [0.06, 0.75]) {
          const p = point((j + offset) / count, 0.32);
          const q = point((j + offset + 0.12) / count, 0.04);
          const y = ground(p.x, p.z) + 0.025;
          positions.push(p.x, y, p.z, q.x, y, q.z);
        }
        quad(k);
      }
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  if (streetLevel) {
    geometry.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
    geometry.setAttribute("color", new THREE.Float32BufferAttribute(shade, 3));
  }
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  const material = new THREE.MeshStandardMaterial({
    color: streetLevel ? 0xffffff : 0xffbd36, map: streetLevel ? skyline() : null,
    vertexColors: Boolean(streetLevel),
    roughness: 0.84, alphaHash: true, opacity: 0,
  });
  if (streetLevel) { material.onBeforeCompile = passPanel; }
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = "street-limit";
  mesh.receiveShadow = true;
  mesh.visible = false;
  return mesh;
}
