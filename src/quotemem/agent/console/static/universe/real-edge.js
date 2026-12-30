import * as THREE from "./three.js";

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

/* The edge of a walk in map metres. The district faces the site's axes.
   A survey can be offset and turned inside it. */
export function boundary({ bounds, grid, limits, x = 0, z = 0, turn = 0 }) {
  const rect = bounds || limits || [grid.x0, grid.z0,
    grid.x0 + grid.nx * grid.cell, grid.z0 + grid.nz * grid.cell];
  const [left, top, right, bottom] = rect;
  const c = Math.cos(turn), s = Math.sin(turn);
  function site(u, v) {
    return { x: x + c * u + s * v, z: z + c * v - s * u };
  }
  function distance(a, b, radius = 0, depth = radius) {
    const u = (a - x) * c - (b - z) * s, v = (b - z) * c + (a - x) * s;
    return Math.min(u - left - radius, right - u - radius, v - top - depth, bottom - v - depth);
  }
  function fits(body, a, b, yaw) {
    const l = Math.abs(Math.cos(yaw - turn)), w = Math.abs(Math.sin(yaw - turn));
    return distance(a, b, l * body.w + w * body.d, w * body.w + l * body.d) > 0;
  }
  function inside(a, b, r) {
    const u = (a - x) * c - (b - z) * s, v = (b - z) * c + (a - x) * s;
    return site(Math.min(right - r, Math.max(left + r, u)),
      Math.min(bottom - r, Math.max(top + r, v)));
  }
  return { bounds: rect, cut: Boolean(limits), distance, site, fits, inside };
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
export function markEdge(outline, ground, streetLevel) {
  const [x, z, u, v] = outline.bounds;
  const corners = [[x, z], [u, z], [u, v], [x, v]];
  const positions = [], uv = [], indices = [];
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
      const height = j => {
        const t = Math.max(0, Math.min(count, j)) / count;
        const e = Math.max(x + 0.3, Math.min(u - 0.3, a + (c - a) * t));
        const f = Math.max(z + 0.3, Math.min(v - 0.3, b + (d - b) * t));
        return streetLevel(e, f);
      };
      for (let j = 0; j <= count; j++) {
        const t = j / count, p = point(t, 0);
        const h = j && j < count ? (height(j - 1) + 2 * height(j) + height(j + 1)) / 4
          : height(j);
        const s = t * Math.round(length / 10);
        const k = positions.length / 3;
        positions.push(p.x, h - 1.2, p.z, p.x, h + 2.52, p.z);
        uv.push(s, -0.45, s, 1);
        if (!outline.cut) {
          if (j) { quad(k - 2); }
          continue;
        }
        // A survey can end between paving triangles. Cap the seam from both
        // sides, with mitred corners for the view back towards the street.
        const foot = inset => outline.site(
          a + (c - a) * t + inset * (nx + nz * (1 - 2 * t)),
          b + (d - b) * t + inset * (nz - nx * (1 - 2 * t)));
        const inner = foot(1.4), outer = foot(-6);
        positions.push(inner.x, h - 0.21, inner.z, p.x, h - 0.17, p.z,
          p.x, h + 0.1, p.z, outer.x, h + 0.32, outer.z);
        uv.push(s, 0.08, s, 0.08, s, 0.13, s, 0);
        if (j) {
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
  if (streetLevel) { geometry.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); }
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  const material = new THREE.MeshStandardMaterial({
    color: streetLevel ? 0xffffff : 0xffbd36, map: streetLevel ? skyline() : null,
    roughness: 0.84, alphaHash: true, opacity: 0,
  });
  if (streetLevel) { material.onBeforeCompile = passPanel; }
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = "street-limit";
  mesh.receiveShadow = true;
  mesh.visible = false;
  return mesh;
}
