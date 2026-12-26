// Island figures: what stands on each subject's floating island, built so its kind reads at a glance.
//
// createFigure(type, id, { hue, style }) builds one subject's look for its type (the user, a person, a pet, a
// place, an organisation, ...) as a few merged meshes on one shared flat-shaded, vertex-coloured
// material:
// - object   the figure itself (a character, an animal, a building, a pavilion, ...): one merged,
//            non-indexed geometry, standing on y = 0 at the origin and facing +z;
// - eyes     a character's or an animal's eyes (a child of the figure), so it can blink;
// - arm      a character's right arm (a child of the figure, pivoting at the shoulder), so it can wave;
// - set      the kind's signature round it (a bench, a kennel and a bowl, a flag in the type's hue,
//            a workbench with a blueprint, tents round a fire ring, ...), in the same frame;
// - ground   flat things laid on the grass cap (a paved forecourt, a wooden work deck, paw prints,
//            a garden path, ...), in units of the island's cap radius, following its gentle dome.
// Sizes are fixed per kind (world units, the cap radius of the smallest island is about 1.4): people
// all one height, pets smaller but readable, buildings a little taller than a person; the island
// does not scale them. Per-id variety (hair, coat, building, props, ...) comes from a small
// deterministic string hash; geometries are cached by their variant key, so subjects with the same
// look share them. style(free): which hair or hat a person has, given the id's own free choice (one of
// the first six; figures.js says who the figure is).


import * as THREE from "./three.js";

export const FIGURE_TYPES = ["user", "person", "pet", "place", "organization", "project", "group", "activity", "object", "event", "other"];

const SHARED_MATERIAL = new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.82, metalness: 0 });
const GEOMETRY_CACHE = new Map();
const COLOR_CACHE = new Map();
const DEFAULT_HUE = "#7c8398";

const PAL = {
  wood: "#a0642f",
  woodLight: "#c98a4b",
  woodDark: "#6e4321",
  stone: "#9aa3b5",
  stoneDark: "#7d8698",
  stoneLight: "#c4cad6",
  leaf: "#4caf50",
  leafLight: "#7ccf5a",
  leafDark: "#2f8a3e",
  cream: "#fff1d6",
  terracotta: "#d9673b",
  amber: "#e0a73a",
  ink: "#2b2630",
  white: "#fbfbf7",
  glass: "#8fd0ee",
  gold: "#f2c14e",
  glow: "#ffd34d",
  flame: "#ff8a2a",
  flameDeep: "#f2622a",
  blush: "#f4a3a0",
  iron: "#3f4a5a",
  shoe: "#3a2f2b",
  steel: "#c9d1dc",
};

const SKIN = ["#f6d7bf", "#eec39a", "#d39b6a", "#a86b43", "#6e4429"];
const SHIRT = ["#4a90d9", "#f2c14e", "#7ccf5a", "#ef8354", "#9b7bd8", "#3fb6b0"];
const TROUSERS = ["#3b5b92", "#5c4a3d", "#34495e", "#6b8e4e", "#c9b58c"];
const HAIR = ["#2b211c", "#5a3a22", "#9a6a3a", "#e3c27a", "#7a7f88", "#b5532f"];
const SUN_HAT = ["#e8c872", "#5b8fd6", "#6fbf73"];
const BEANIE = ["#4a90d9", "#f2c14e", "#9b7bd8", "#3fb6b0", "#7ccf5a"];
const GEAR = ["#e57a3a", "#3fb6b0", "#9b7bd8", "#5b8fd6", "#6fbf73"];
const COAT = [["#e8913a", "#fbe3c2"], ["#8e96a3", "#e9edf2"], ["#f3e3c3", "#fff8ea"], ["#8a5a36", "#e8cfae"], ["#2f2f36", "#f7f7f2"]];
const PLUMAGE = [["#4a90d9", "#e9f3fb"], ["#f2c14e", "#fff3cf"], ["#7ccf5a", "#eaf8df"], ["#ef8354", "#ffe1d3"], ["#8e96a3", "#f3f4f7"]];
const HOUSE_WALL = [PAL.cream, "#f6e2b3", "#e8f0f5", "#f3d9c6"];
const OFFICE_WALL = ["#e8edf4", "#f3e6cf", "#dfe9e1"];
const SCHOOL_WALL = ["#f6d7a7", "#f2c9a0", "#f7e2b8"];
const CANVAS = ["#f2c14e", "#3fb6b0", "#ef8354", "#9b7bd8", "#7ccf5a"];

// ---------------------------------------------------------------- hashing and colour helpers

function fnv1a(text) {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

function rngFrom(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function col(value) {
  if (value instanceof THREE.Color) {
    return value;
  }
  let c = COLOR_CACHE.get(value);
  if (!c) {
    c = new THREE.Color(value);
    COLOR_CACHE.set(value, c);
  }
  return c;
}

function shade(value, k) {
  return col(value).clone().multiplyScalar(k);
}

function tint(value, t) {
  return col(value).clone().lerp(col("#ffffff"), t);
}

function hueColor(hue) {
  const text = typeof hue === "string" && /^#?[0-9a-f]{6}$/i.test(hue.trim()) ? hue.trim() : DEFAULT_HUE;
  return col(text.startsWith("#") ? text.toLowerCase() : `#${text.toLowerCase()}`);
}

// ---------------------------------------------------------------- part placement

const _pos = new THREE.Vector3();
const _scale = new THREE.Vector3();
const _quat = new THREE.Quaternion();
const _euler = new THREE.Euler();

function compose(pos, rot, scale) {
  const r = typeof rot === "number" ? [0, rot, 0] : rot || [0, 0, 0];
  _euler.set(r[0], r[1], r[2]);
  _quat.setFromEuler(_euler);
  _pos.set(pos[0], pos[1], pos[2]);
  if (typeof scale === "number") {
    _scale.set(scale, scale, scale);
  } else if (scale) {
    _scale.set(scale[0], scale[1], scale[2]);
  } else {
    _scale.set(1, 1, 1);
  }
  return new THREE.Matrix4().compose(_pos, _quat, _scale);
}

function put(P, geo, color, pos, rot, scale) {
  P.push({ geo, color: col(color), matrix: compose(pos, rot, scale) });
}

// Builds a sub-assembly in its own frame, then places it.
function frame(P, pos, rot, fn, scale) {
  const sub = [];
  fn(sub);
  const m = compose(pos, rot, scale);
  for (const part of sub) {
    part.matrix.premultiply(m);
    P.push(part);
  }
}

function box(P, color, size, pos, rot, scale) {
  put(P, new THREE.BoxGeometry(size[0], size[1], size[2]), color, pos, rot, scale);
}

function cyl(P, color, dims, pos, rot, scale) {
  put(P, new THREE.CylinderGeometry(dims[0], dims[1], dims[2], dims[3] || 6), color, pos, rot, scale);
}

function cone(P, color, dims, pos, rot, scale) {
  put(P, new THREE.ConeGeometry(dims[0], dims[1], dims[2] || 6), color, pos, rot, scale);
}

// A four-sided pyramid whose sides line up with the x and z axes (half side = r / sqrt 2).
function pyramid(P, color, dims, pos, rot, scale) {
  const geo = new THREE.ConeGeometry(dims[0], dims[1], 4);
  geo.rotateY(Math.PI / 4);
  put(P, geo, color, pos, rot, scale);
}

// A box-aligned four-sided frustum: bottom width wBot, top width wTop, height h, depth wBot * dRatio.
function frustum(P, color, dims, pos, rot) {
  const [wTop, wBot, h, dRatio] = dims;
  const geo = new THREE.CylinderGeometry(wTop / Math.SQRT2, wBot / Math.SQRT2, h, 4);
  geo.rotateY(Math.PI / 4);
  put(P, geo, color, pos, rot, [1, 1, dRatio || 1]);
}

function ico(P, color, r, pos, rot, scale) {
  put(P, new THREE.IcosahedronGeometry(r, 0), color, pos, rot, scale);
}

function dode(P, color, r, pos, rot, scale) {
  put(P, new THREE.DodecahedronGeometry(r, 0), color, pos, rot, scale);
}

// A triangle (a, b, c counter-clockwise in the xy plane) extruded along z by depth, centred on z = 0.
function triPrismGeometry(a, b, c, depth) {
  const f = depth / 2;
  const pts = [a, b, c];
  const front = pts.map((p) => [p[0], p[1], f]);
  const back = pts.map((p) => [p[0], p[1], -f]);
  const tris = [[front[0], front[1], front[2]], [back[0], back[2], back[1]]];
  for (let i = 0; i < 3; i += 1) {
    const j = (i + 1) % 3;
    tris.push([front[i], back[i], back[j]], [front[i], back[j], front[j]]);
  }
  const data = new Float32Array(tris.length * 9);
  let k = 0;
  for (const tri of tris) {
    for (const v of tri) {
      data[k] = v[0];
      data[k + 1] = v[1];
      data[k + 2] = v[2];
      k += 3;
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(data, 3));
  geo.computeVertexNormals();
  return geo;
}

function triPrism(P, color, a, b, c, depth, pos, rot, scale) {
  put(P, triPrismGeometry(a, b, c, depth), color, pos, rot, scale);
}

// A gable prism: base width w on y = 0, ridge at height h, running along z for depth d.
function gable(P, color, dims, pos, rot) {
  const [w, h, d] = dims;
  triPrism(P, color, [-w / 2, 0], [w / 2, 0], [0, h], d, pos, rot);
}

// ---------------------------------------------------------------- merge

function mergeParts(parts) {
  const prepared = [];
  let total = 0;
  for (const part of parts) {
    const g = part.geo.index ? part.geo.toNonIndexed() : part.geo.clone();
    g.applyMatrix4(part.matrix);
    if (!g.attributes.normal) {
      g.computeVertexNormals();
    }
    total += g.attributes.position.count;
    prepared.push({ g, c: part.color });
    part.geo.dispose();
  }
  const positions = new Float32Array(total * 3);
  const normals = new Float32Array(total * 3);
  const colors = new Float32Array(total * 3);
  let offset = 0;
  for (const { g, c } of prepared) {
    const count = g.attributes.position.count;
    positions.set(g.attributes.position.array.subarray(0, count * 3), offset * 3);
    normals.set(g.attributes.normal.array.subarray(0, count * 3), offset * 3);
    for (let i = 0; i < count; i += 1) {
      const k = (offset + i) * 3;
      colors[k] = c.r;
      colors[k + 1] = c.g;
      colors[k + 2] = c.b;
    }
    offset += count;
    g.dispose();
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new THREE.BufferAttribute(normals, 3));
  geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return geometry;
}


// ---------------------------------------------------------------- rounder primitives

// Scales every part built so far about the origin.
function shrink(P, k) {
  const m = new THREE.Matrix4().makeScale(k, k, k);
  for (const part of P) { part.matrix.premultiply(m); }
}

function ball(P, color, r, pos, rot, scale) { // a faceted ball (an icosahedron split once)
  put(P, new THREE.IcosahedronGeometry(r, 1), color, pos, rot, scale);
}

function capsule(P, color, r, len, pos, rot, scale) {
  put(P, new THREE.CapsuleGeometry(r, len, 2, 6), color, pos, rot, scale);
}

function ring(P, color, r, tube, pos, rot, segs) {
  put(P, new THREE.TorusGeometry(r, tube, 4, segs || 10), color, pos, rot);
}

// The top of a ball, from the crown down to polar angle `reach` (radians from the top).
function crown(P, color, r, reach, pos, rot, scale) {
  put(P, new THREE.SphereGeometry(r, 9, 4, 0, Math.PI * 2, 0, reach), color, pos, rot, scale);
}

// ---------------------------------------------------------------- the ground (cap radius units)

// The grass cap's height at a distance rho from the centre (as isles.js shapes the dome).
function dome(rho) {
  if (rho < 0.5) { return 0.05 - 0.016 * rho; }
  if (rho < 0.88) { return 0.042 - ((rho - 0.5) / 0.38) * 0.024; }
  return 0.018 - ((rho - 0.88) / 0.12) * 0.048;
}

// A thin flat piece laid on the dome: w along x, d along z, turned by rot about y.
function slab(G, color, x, z, w, d, rot = 0, lift = 0.004) {
  const t = 0.014;
  box(G, color, [w, t, d], [x, dome(Math.hypot(x, z)) + lift + t / 2, z], rot);
}

// A flat disc piece laid on the dome (a stepping stone, a paw pad, a patch of earth).
function disc(G, color, x, z, r, sx = 1, sz = 1, rot = 0, lift = 0.004, sides = 7) {
  const t = 0.014;
  cyl(G, color, [r, r, t, sides], [x, dome(Math.hypot(x, z)) + lift + t / 2, z], rot, [sx, 1, sz]);
}

// ---------------------------------------------------------------- people

const S = 1.45; // world units per figure unit: a person stands about 1.45 tall

// A rounded character about 1.0 tall: a round head with a simple face, a barrel body, capsule arms.
// o: skin, shirt, trousers, hair, style (0 short, 1 long, 2 bun, 3 ponytail, 4 beanie, 5 sun hat),
// hat, accessory (0 none, 1 backpack, 2 scarf, 3 satchel, 4 glasses), gear, cape, accent.
// The right arm goes to K.arm (pivot at the shoulder), the eyes to K.eyes.
const SHOULDER = [0.17, 0.53, 0];
const ARM_REST = 0.16;
const EYE_Y = 0.785;
function armParts(A, o) {
  capsule(A, o.shirt, 0.048, 0.14, [0, -0.1, 0]);
  ico(A, o.skin, 0.046, [0, -0.235, 0.005]);
}
const longHair = (B, o) => ball(B, o.hair, 0.2, [0, 0.67, -0.085], 0, [1.08, 1.25, 0.66]); // down to the shoulders
// The styles: 0 short hair, 1 long, 2 a bun, 3 a ponytail, 4 a knitted cap, 5 a sun hat; 6 and 7 the two
// hats, 8 none, over long hair and a dress, which no id has by itself (figures.js picks them).
function character(K, o) {
  const B = K.body;
  for (const s of [-1, 1]) {
    cyl(B, o.trousers, [0.06, 0.064, 0.24, 7], [s * 0.07, 0.15, 0]);
    ico(B, PAL.shoe, 0.066, [s * 0.072, 0.035, 0.03], 0, [1, 0.6, 1.35]);
  }
  cyl(B, shade(o.trousers, 0.9), [0.152, 0.145, 0.08, 9], [0, 0.29, 0]);
  cyl(B, o.shirt, [0.13, 0.155, 0.24, 9], [0, 0.42, 0]);
  ball(B, o.shirt, 0.14, [0, 0.53, 0], 0, [1.12, 0.5, 0.95]);
  frame(B, [-SHOULDER[0], SHOULDER[1], 0], [0, 0, -ARM_REST], (Q) => armParts(Q, o));
  armParts(K.arm, o);
  cyl(B, o.skin, [0.05, 0.056, 0.07, 6], [0, 0.6, 0]);
  ball(B, o.skin, 0.2, [0, 0.77, 0], 0, [1, 0.97, 0.97]);
  ico(B, shade(o.skin, 0.92), 0.026, [0, 0.745, 0.194]);
  for (const s of [-1, 1]) {
    ico(B, PAL.blush, 0.034, [s * 0.112, 0.722, 0.158], 0, [1, 0.6, 0.42]);
    ball(K.eyes, PAL.ink, 0.025, [s * 0.07, EYE_Y, 0.176], 0, [0.85, 1.25, 0.6]);
    ico(K.eyes, PAL.white, 0.007, [s * 0.07 + 0.008, EYE_Y + 0.012, 0.19]);
    ico(B, shade(o.skin, 0.88), 0.03, [s * 0.198, 0.76, 0], 0, [0.5, 1, 0.8]); // ears
  }
  box(B, shade(o.skin, 0.5), [0.05, 0.013, 0.01], [0, 0.688, 0.184], [0.25, 0, 0]);
  // Hair or a hat.
  if (o.style <= 3 || o.style === 8) {
    crown(B, o.hair, 0.214, Math.PI * 0.55, [0, 0.775, -0.006], [-0.42, 0, 0]);
    ico(B, o.hair, 0.07, [0.07, 0.93, 0.13], 0, [1.3, 0.6, 0.8]);
    if (o.style === 1) {
      longHair(B, o);
    } else if (o.style === 2) {
      ball(B, o.hair, 0.088, [0, 0.99, -0.07]);
    } else if (o.style === 3) {
      capsule(B, o.hair, 0.052, 0.17, [0, 0.69, -0.23], [0.35, 0, 0]);
      ring(B, o.accent, 0.05, 0.016, [0, 0.8, -0.2], [Math.PI / 2 + 0.35, 0, 0], 8);
    }
  } else if (o.style === 4 || o.style === 6) {
    crown(B, o.hair, 0.212, Math.PI * 0.55, [0, 0.775, -0.006], [-0.42, 0, 0]);
    crown(B, o.hat, 0.224, Math.PI * 0.42, [0, 0.79, -0.01], [-0.25, 0, 0]);
    ring(B, shade(o.hat, 0.82), 0.19, 0.035, [0, 0.86, -0.03], [Math.PI / 2 - 0.25, 0, 0], 12);
    ico(B, PAL.white, 0.055, [0, 1.0, -0.04]);
  } else {
    crown(B, o.hair, 0.212, Math.PI * 0.55, [0, 0.775, -0.006], [-0.42, 0, 0]);
    cyl(B, o.hat, [0.34, 0.34, 0.022, 12], [0, 0.9, -0.01], [-0.08, 0, 0]);
    cyl(B, o.hat, [0.15, 0.19, 0.14, 10], [0, 0.97, -0.02], [-0.08, 0, 0]);
    cyl(B, o.accent, [0.192, 0.192, 0.04, 10], [0, 0.93, -0.017], [-0.08, 0, 0]);
  }
  if (o.style >= 6) {
    longHair(B, o);
    cyl(B, shade(o.shirt, 0.94), [0.15, 0.225, 0.2, 10], [0, 0.265, 0]); // a dress
  }
  // Accessory.
  if (o.accessory === 1) {
    box(B, o.gear, [0.25, 0.27, 0.11], [0, 0.42, -0.19]);
    ball(B, shade(o.gear, 0.85), 0.12, [0, 0.55, -0.19], 0, [1.05, 0.45, 0.5]);
    for (const s of [-1, 1]) {
      box(B, shade(o.gear, 0.75), [0.04, 0.26, 0.014], [s * 0.085, 0.44, 0.15], [-0.12, 0, 0]);
    }
  } else if (o.accessory === 2) {
    ring(B, o.gear, 0.12, 0.042, [0, 0.6, 0], [Math.PI / 2, 0, 0], 10);
    capsule(B, shade(o.gear, 0.88), 0.036, 0.12, [0.07, 0.5, 0.14], [0.2, 0, 0.1]);
  } else if (o.accessory === 3) {
    box(B, shade(o.gear, 0.7), [0.035, 0.5, 0.014], [0, 0.42, 0.155], [0, 0, 0.72]);
    box(B, o.gear, [0.15, 0.13, 0.07], [-0.19, 0.27, 0.06]);
  } else if (o.accessory === 4) {
    for (const s of [-1, 1]) {
      ring(B, PAL.ink, 0.04, 0.009, [s * 0.072, EYE_Y, 0.2], 0, 8);
    }
    box(B, PAL.ink, [0.06, 0.012, 0.01], [0, EYE_Y + 0.01, 0.205]);
  }
  if (o.cape) {
    box(B, o.cape, [0.3, 0.36, 0.03], [0, 0.4, -0.165], [0.14, 0, 0]);
  }
}

// ---------------------------------------------------------------- buildings and props

// A pitched-roof house about wallH + roofH tall, front gable toward +z.
function house(P, o) {
  const { w, wallH, d, roofH } = o;
  const half = w / 2;
  box(P, o.wall, [w, wallH, d], [0, wallH / 2, 0]);
  gable(P, o.wall, [w, roofH, d], [0, wallH, 0]);
  const slope = Math.atan2(roofH, half);
  const run = Math.hypot(half, roofH);
  const over = 0.08;
  const thick = 0.05;
  const nx = roofH / run;
  const ny = half / run;
  const dx = half / run;
  const dy = -roofH / run;
  const cx = half / 2 + nx * thick / 2 + dx * over / 2;
  const cy = wallH + roofH / 2 + ny * thick / 2 + dy * over / 2;
  for (const s of [-1, 1]) {
    box(P, o.roof, [run + over, thick, d + 0.1], [s * cx, cy, 0], [0, 0, -s * slope]);
  }
  const apex = wallH + roofH + thick / Math.cos(slope);
  box(P, o.trim, [0.07, 0.07, d + 0.12], [0, apex - 0.035, 0], [0, 0, Math.PI / 4]);
  const fz = d / 2;
  box(P, PAL.white, [0.2, 0.3, 0.02], [o.doorX, 0.15, fz + 0.004]);
  box(P, o.door, [0.16, 0.27, 0.02], [o.doorX, 0.135, fz + 0.011]);
  box(P, PAL.gold, [0.025, 0.025, 0.02], [o.doorX + 0.045, 0.13, fz + 0.02]);
  if (o.windowX !== null) {
    box(P, PAL.white, [0.17, 0.16, 0.02], [o.windowX, wallH * 0.62, fz + 0.004]);
    box(P, PAL.glass, [0.13, 0.12, 0.02], [o.windowX, wallH * 0.62, fz + 0.011]);
    box(P, o.trim, [0.2, 0.03, 0.05], [o.windowX, wallH * 0.62 - 0.09, fz + 0.02]);
  }
  box(P, PAL.white, [0.02, 0.16, 0.17], [half + 0.004, wallH * 0.62, 0]);
  box(P, PAL.glass, [0.02, 0.12, 0.13], [half + 0.011, wallH * 0.62, 0]);
  box(P, PAL.white, [0.12, 0.12, 0.02], [0, wallH + roofH * 0.36, fz + 0.004], [0, 0, Math.PI / 4]);
  box(P, PAL.glass, [0.085, 0.085, 0.02], [0, wallH + roofH * 0.36, fz + 0.011], [0, 0, Math.PI / 4]);
  if (o.chimney) {
    const chx = half * 0.5;
    const surface = wallH + roofH * (1 - chx / half) + thick / Math.cos(slope);
    box(P, o.chimneyColor || PAL.stoneDark, [0.1, 0.28, 0.1], [chx, surface + 0.05, -d * 0.18]);
    box(P, PAL.stone, [0.12, 0.03, 0.12], [chx, surface + 0.205, -d * 0.18]);
  }
}

function windowPane(P, x, y, z, w, h) {
  box(P, PAL.white, [w, h, 0.02], [x, y, z + 0.004]);
  box(P, PAL.glass, [w - 0.04, h - 0.04, 0.02], [x, y, z + 0.011]);
}

// A flag on a pole: the cloth in `color`, the pole `h` tall.
function flag(P, color, h, pos, rot = 0) {
  frame(P, pos, rot, (Q) => {
    cyl(Q, PAL.iron, [0.016, 0.02, h, 5], [0, h / 2, 0]);
    ball(Q, PAL.gold, 0.03, [0, h + 0.02, 0]);
    triPrism(Q, color, [0, 0], [0.34, -0.06], [0, -0.2], 0.014, [0.012, h - 0.03, 0]);
    triPrism(Q, shade(color, 0.85), [0, 0], [0.2, -0.08], [0, -0.2], 0.016, [0.012, h - 0.03, 0]);
  });
}

function bench(P, pos, rot) {
  frame(P, pos, rot, (Q) => {
    for (const s of [-1, 1]) {
      box(Q, PAL.iron, [0.04, 0.2, 0.18], [s * 0.24, 0.1, 0]);
      box(Q, PAL.iron, [0.04, 0.2, 0.03], [s * 0.24, 0.3, -0.08], [-0.15, 0, 0]);
    }
    for (let i = 0; i < 3; i += 1) {
      box(Q, i % 2 ? PAL.woodLight : PAL.wood, [0.6, 0.03, 0.06], [0, 0.21, -0.06 + i * 0.065]);
    }
    for (let i = 0; i < 2; i += 1) {
      box(Q, PAL.wood, [0.6, 0.06, 0.03], [0, 0.3 + i * 0.08, -0.095], [-0.15, 0, 0]);
    }
  });
}

function bicycle(P, color, pos, rot) {
  frame(P, pos, rot, (Q) => {
    for (const s of [-1, 1]) {
      ring(Q, PAL.ink, 0.15, 0.018, [s * 0.24, 0.16, 0], [0, Math.PI / 2, 0], 12);
      cyl(Q, PAL.steel, [0.012, 0.012, 0.03, 5], [s * 0.24, 0.16, 0], [Math.PI / 2, 0, 0]);
    }
    cyl(Q, color, [0.017, 0.017, 0.34, 5], [0.0, 0.26, 0], [0, 0, Math.PI / 2 + 0.25]);
    cyl(Q, color, [0.017, 0.017, 0.3, 5], [-0.12, 0.2, 0], [0, 0, -0.7]);
    cyl(Q, color, [0.017, 0.017, 0.24, 5], [0.17, 0.27, 0], [0, 0, 0.35]);
    cyl(Q, color, [0.017, 0.017, 0.24, 5], [-0.04, 0.27, 0], [0, 0, -0.3]);
    box(Q, PAL.ink, [0.11, 0.03, 0.06], [-0.07, 0.4, 0]);
    cyl(Q, PAL.ink, [0.013, 0.013, 0.2, 5], [0.21, 0.4, 0], [Math.PI / 2, 0, 0]);
    box(Q, PAL.wood, [0.12, 0.07, 0.12], [0.27, 0.36, 0]); // a basket on the front
  });
}

function streetLamp(P, pos) {
  frame(P, pos, 0, (Q) => {
    cyl(Q, PAL.iron, [0.06, 0.08, 0.07, 6], [0, 0.035, 0]);
    cyl(Q, PAL.iron, [0.022, 0.028, 1.0, 6], [0, 0.52, 0]);
    box(Q, PAL.iron, [0.15, 0.025, 0.15], [0, 1.03, 0]);
    box(Q, PAL.glow, [0.11, 0.14, 0.11], [0, 1.11, 0]);
    pyramid(Q, PAL.iron, [0.13, 0.1], [0, 1.23, 0]);
  });
}

function bowl(P, color, pos) {
  cyl(P, color, [0.085, 0.065, 0.06, 8], [pos[0], 0.03, pos[2]]);
  cyl(P, PAL.woodLight, [0.07, 0.07, 0.012, 8], [pos[0], 0.058, pos[2]]);
}

// Paw prints across the cap toward `to` (cap units), a pad and four toes each.
function pawPrints(G, from, to, n, color) {
  const dx = to[0] - from[0];
  const dz = to[1] - from[1];
  const a = Math.atan2(dx, dz);
  const len = Math.hypot(dx, dz);
  for (let i = 0; i < n; i += 1) {
    const f = i / Math.max(1, n - 1);
    const side = i % 2 ? 1 : -1;
    const x = from[0] + dx * f + Math.cos(a) * side * 0.05;
    const z = from[1] + dz * f - Math.sin(a) * side * 0.05;
    const k = 0.75 + 0.25 * (len / 1.2);
    disc(G, color, x, z, 0.03 * k, 1, 1.15, a, 0.004, 6);
    for (let t = 0; t < 4; t += 1) {
      const ta = a + (t - 1.5) * 0.5;
      disc(G, color, x + Math.sin(ta) * 0.05 * k, z + Math.cos(ta) * 0.05 * k, 0.013 * k, 1, 1, 0, 0.004, 5);
    }
  }
}

// ---------------------------------------------------------------- the kinds

function buildUser(K, ch, hue, rng) {
  frame(K.set, [-0.42, 0, -0.55], 0.25, (Q) => { // the home
    house(Q, {
      w: 0.74, wallH: 0.58, d: 0.6, roofH: 0.38, wall: PAL.cream, roof: PAL.terracotta, trim: PAL.amber,
      door: PAL.amber, doorX: -0.14, windowX: 0.18, chimney: true,
    });
    ball(Q, PAL.leafLight, 0.1, [0.3, 0.07, 0.36], 0, [1.2, 0.75, 1]);
    ball(Q, PAL.leaf, 0.09, [-0.33, 0.06, 0.36], 0, [1.2, 0.75, 1]);
  }, 1.25);
  character(K, {
    skin: SKIN[ch[0]], shirt: PAL.amber, trousers: "#5c4a3d", hair: HAIR[ch[1]], style: ch[2], hat: SUN_HAT[0],
    accessory: 2, gear: PAL.terracotta, cape: "#c8553a", accent: PAL.terracotta,
  });
  flag(K.set, PAL.amber, 1.55, [0.62, 0, -0.42], -0.3);
  bench(K.set, [0.78, 0, 0.02], -1.1);
  for (let i = 0; i < 3; i += 1) {
    ball(K.set, i % 2 ? PAL.stone : PAL.stoneDark, 0.045, [0.62 + (i - 1) * 0.05, 0.03, -0.42 + (i % 2) * 0.04], rng() * 3, [1, 0.6, 1]);
  }
  // a stepping-stone path from the door to the front
  for (let i = 0; i < 4; i += 1) {
    disc(K.ground, i % 2 ? "#d9d2c3" : "#cfc7b6", -0.12 + i * 0.07, -0.08 + i * 0.13, 0.055, 1.2, 0.9, i);
  }
  return { at: [0.18, 0.28], living: true };
}

function buildPerson(K, ch, hue, rng) {
  const shirt = ch[1] === 0 ? hue : SHIRT[ch[1] - 1];
  character(K, {
    skin: SKIN[ch[0]], shirt, trousers: TROUSERS[ch[2]], hair: HAIR[ch[3]], style: ch[4],
    hat: ch[4] === 5 || ch[4] === 7 ? SUN_HAT[ch[5] % 3] : BEANIE[ch[5]], accessory: ch[6], gear: ch[1] === 0 ? GEAR[ch[7]] : hue,
    cape: null, accent: hue,
  });
  const thing = ch[8] % 3; // a personal thing next to them
  if (thing === 0) {
    bench(K.set, [0.46, 0, -0.32], -0.5);
    disc(K.ground, "#d9d2c3", 0.24, -0.22, 0.2, 1.4, 0.8, -0.5);
  } else if (thing === 1) {
    bicycle(K.set, hue, [0.48, 0, -0.26], -0.9 + rng() * 0.3);
  } else {
    streetLamp(K.set, [-0.5, 0, -0.3]);
    bench(K.set, [0.4, 0, -0.38], -0.3);
  }
  return { at: [-0.12, 0.14], living: true };
}

// Pets are scaled up a little from life so they read from the default view.
const PET_K = 1.2;
function petSize(K, meta) {
  shrink(K.body, PET_K);
  shrink(K.eyes, PET_K);
  return { ...meta, eyeY: meta.eyeY * PET_K };
}

function buildPet(K, ch, hue, rng) {
  const kind = ch[0];
  const B = K.body;
  const E = K.eyes;
  let eyeY = 0.45;
  if (kind === "neutral") {
    // A small round companion on a cushion.
    ball(B, hue, 0.24, [0, 0.33, 0], 0, [1, 1.04, 0.96]);
    ball(B, PAL.cream, 0.17, [0, 0.33, 0.095], 0, [1.15, 0.94, 1]);
    for (const s of [-1, 1]) {
      ball(E, PAL.ink, 0.024, [s * 0.068, 0.35, 0.248], 0, [0.86, 1.2, 0.65]);
    }
    ball(B, PAL.terracotta, 0.29, [0, 0.06, 0], 0, [1, 0.24, 1]);
    bowl(K.set, hue, [0.43, 0, -0.15]);
    pawPrints(K.ground, [-0.42, -0.34], [-0.1, 0], 3, PAL.wood);
    return petSize(K, { at: [0, 0.1], living: true, eyeY: 0.35 });
  }
  if (kind === "bird") {
    const [body, belly] = PLUMAGE[ch[1]];
    for (const s of [-1, 1]) {
      cyl(B, PAL.flame, [0.014, 0.014, 0.13, 5], [s * 0.06, 0.07, 0]);
      box(B, PAL.flame, [0.05, 0.015, 0.09], [s * 0.06, 0.0075, 0.025]);
      ball(B, shade(body, 0.8), 0.1, [s * 0.16, 0.27, -0.02], [0, 0, s * 0.3], [0.35, 0.8, 1.2]);
    }
    ball(B, body, 0.17, [0, 0.27, 0], 0, [1, 1.05, 1.08]);
    ball(B, belly, 0.12, [0, 0.24, 0.08], 0, [1, 1, 0.8]);
    ball(B, body, 0.12, [0, 0.47, 0.06]);
    cone(B, PAL.flame, [0.038, 0.09, 5], [0, 0.45, 0.2], [Math.PI / 2, 0, 0]);
    box(B, shade(body, 0.75), [0.15, 0.03, 0.16], [0, 0.28, -0.2], [0.45, 0, 0]);
    eyeY = 0.49;
    for (const s of [-1, 1]) { ball(E, PAL.ink, 0.024, [s * 0.06, eyeY, 0.155], 0, [0.8, 1.2, 0.7]); }
    frame(K.set, [-0.46, 0, -0.34], 0.3, (Q) => { // a birdhouse on a post
      cyl(Q, PAL.wood, [0.03, 0.035, 0.75, 6], [0, 0.375, 0]);
      box(Q, CANVAS[ch[2] % 5], [0.24, 0.24, 0.22], [0, 0.86, 0]);
      gable(Q, shade(hue, 0.9), [0.32, 0.14, 0.28], [0, 0.98, 0]);
      cyl(Q, PAL.ink, [0.045, 0.045, 0.02, 8], [0, 0.88, 0.111], [Math.PI / 2, 0, 0]);
    });
    bowl(K.set, hue, [0.36, 0, -0.18]);
    for (let i = 0; i < 6; i += 1) { // seeds scattered on the grass
      disc(K.ground, "#e8d49a", 0.18 + (i % 3) * 0.07, 0.3 + Math.floor(i / 3) * 0.08, 0.018, 1, 1.4, i, 0.004, 5);
    }
    return petSize(K, { at: [0.06, 0.12], living: true, eyeY });
  }
  const [coat, light] = COAT[ch[1]];
  const dark = shade(coat, 0.78);
  if (kind === "cat") {
    for (const s of [-1, 1]) {
      for (const t of [-1, 1]) { cyl(B, coat, [0.04, 0.045, 0.12, 6], [s * 0.075, 0.06, t * 0.1]); }
      cone(B, coat, [0.062, 0.12, 4], [s * 0.088, 0.57, 0.11], [0, Math.PI / 4, s * -0.25]);
      cone(B, PAL.blush, [0.034, 0.07, 4], [s * 0.086, 0.55, 0.125], [0, Math.PI / 4, s * -0.25]);
    }
    ball(B, coat, 0.17, [0, 0.2, -0.03], 0, [0.85, 0.82, 1.2]);
    ball(B, light, 0.11, [0, 0.21, 0.09], 0, [0.9, 0.9, 0.7]);
    ball(B, coat, 0.155, [0, 0.43, 0.11], 0, [1.05, 0.95, 0.95]);
    ball(B, light, 0.065, [0, 0.39, 0.23], 0, [1.2, 0.8, 0.7]);
    ball(B, PAL.blush, 0.018, [0, 0.41, 0.265]);
    capsule(B, coat, 0.035, 0.22, [0, 0.3, -0.25], [-0.5, 0, 0]);
    capsule(B, dark, 0.036, 0.1, [0, 0.45, -0.32], [0.2, 0, 0]);
    eyeY = 0.45;
    for (const s of [-1, 1]) { ball(E, PAL.ink, 0.024, [s * 0.058, eyeY, 0.245], 0, [0.85, 1.25, 0.6]); }
    frame(K.set, [-0.42, 0, -0.32], 0.4, (Q) => { // a round basket with a cushion
      cyl(Q, PAL.woodLight, [0.24, 0.2, 0.13, 10], [0, 0.065, 0]);
      ring(Q, PAL.wood, 0.235, 0.025, [0, 0.13, 0], [Math.PI / 2, 0, 0], 12);
      ball(Q, hue, 0.2, [0, 0.13, 0], 0, [1, 0.25, 1]);
    });
    ball(K.set, hue, 0.06, [0.36, 0.06, 0.18], rng(), 1); // a ball of yarn
  } else if (kind === "dog") {
    for (const s of [-1, 1]) {
      for (const t of [-1, 1]) { cyl(B, coat, [0.045, 0.05, 0.15, 6], [s * 0.085, 0.075, t * 0.12]); }
      ball(B, dark, 0.075, [s * 0.14, 0.43, 0.14], [0, 0, s * 0.35], [0.45, 1.25, 0.85]);
    }
    ball(B, coat, 0.2, [0, 0.25, -0.02], 0, [0.85, 0.78, 1.25]);
    ball(B, coat, 0.155, [0, 0.44, 0.17]);
    ball(B, light, 0.085, [0, 0.4, 0.3], 0, [1, 0.8, 1.1]);
    ball(B, PAL.ink, 0.03, [0, 0.425, 0.39]);
    ring(B, hue, 0.12, 0.025, [0, 0.33, 0.12], [Math.PI / 2 - 0.4, 0, 0], 10);
    capsule(B, coat, 0.035, 0.16, [0, 0.36, -0.26], [-0.7, 0, 0]);
    eyeY = 0.47;
    for (const s of [-1, 1]) { ball(E, PAL.ink, 0.025, [s * 0.062, eyeY, 0.3], 0, [0.85, 1.25, 0.6]); }
    frame(K.set, [-0.42, 0, -0.36], 0.45, (Q) => { // a kennel
      box(Q, PAL.woodLight, [0.5, 0.36, 0.48], [0, 0.18, 0]);
      gable(Q, PAL.woodLight, [0.5, 0.2, 0.48], [0, 0.36, 0]);
      for (const s of [-1, 1]) {
        box(Q, hue, [0.33, 0.04, 0.56], [s * 0.13, 0.465, 0], [0, 0, -s * 0.66]);
      }
      box(Q, PAL.ink, [0.18, 0.22, 0.02], [0, 0.11, 0.242]);
      cyl(Q, PAL.ink, [0.09, 0.09, 0.02, 8], [0, 0.22, 0.242], [Math.PI / 2, 0, 0]);
    });
  } else { // a rabbit
    for (const s of [-1, 1]) {
      ball(B, coat, 0.06, [s * 0.08, 0.035, 0.06], 0, [0.8, 0.55, 1.6]);
      frame(B, [s * 0.05, 0.58, 0.06], [0, 0, -s * 0.14], (R) => {
        capsule(R, coat, 0.038, 0.18, [0, 0, 0]);
        capsule(R, PAL.blush, 0.02, 0.15, [0, 0, 0.022], 0, [1, 1, 0.5]);
      });
    }
    ball(B, coat, 0.18, [0, 0.17, -0.03], 0, [0.92, 0.88, 1.0]);
    ball(B, coat, 0.135, [0, 0.38, 0.08]);
    ball(B, PAL.white, 0.06, [0, 0.14, -0.2]);
    ball(B, PAL.blush, 0.018, [0, 0.37, 0.21]);
    eyeY = 0.4;
    for (const s of [-1, 1]) { ball(E, PAL.ink, 0.022, [s * 0.06, eyeY, 0.19], 0, [0.85, 1.25, 0.6]); }
    frame(K.set, [-0.4, 0, -0.3], 0.4, (Q) => { // a basket with a cushion
      cyl(Q, PAL.woodLight, [0.24, 0.2, 0.13, 10], [0, 0.065, 0]);
      ring(Q, PAL.wood, 0.235, 0.025, [0, 0.13, 0], [Math.PI / 2, 0, 0], 12);
      ball(Q, hue, 0.2, [0, 0.13, 0], 0, [1, 0.25, 1]);
    });
    frame(K.set, [0.36, 0.04, 0.16], [0, 0.6, Math.PI / 2], (Q) => { // a carrot
      cone(Q, PAL.flame, [0.04, 0.18, 6], [0, 0, 0], [Math.PI, 0, 0]);
      cone(Q, PAL.leaf, [0.03, 0.08, 4], [0, 0.12, 0]);
    });
  }
  bowl(K.set, hue, [0.34, 0, -0.16]);
  pawPrints(K.ground, [0.55, 0.62], [0.12, 0.08], 4, "#3f7a2c");
  return petSize(K, { at: [0.04, 0.12], living: true, eyeY });
}

function buildOrganization(K, ch, hue, rng) {
  const B = K.body;
  const school = ch[0] === 1;
  const wall = school ? SCHOOL_WALL[ch[1]] : OFFICE_WALL[ch[1]];
  const W = 1.12;
  const D = 0.7;
  const top = school ? 0.74 : 0.9;
  const h = top - 0.06;
  const fz = D / 2;
  box(B, PAL.stone, [W + 0.06, 0.06, D + 0.06], [0, 0.03, 0]);
  box(B, wall, [W, h, D], [0, 0.06 + h / 2, 0]);
  const mid = 0.06 + h * 0.5;
  box(B, tint(hue, 0.2), [W + 0.02, 0.035, D + 0.02], [0, mid, 0]);
  box(B, PAL.stoneDark, [W + 0.06, 0.06, D + 0.06], [0, top + 0.03, 0]);
  const upperY = mid + h * 0.25;
  const lowerY = 0.06 + h * 0.25;
  const xs = [-0.42, -0.21, 0, 0.21, 0.42];
  for (const x of xs) { windowPane(B, x, upperY, fz, 0.15, 0.17); }
  for (const x of [-0.42, -0.24, 0.24, 0.42]) { windowPane(B, x, lowerY + 0.02, fz, 0.15, 0.17); }
  for (const z of [-0.17, 0.17]) {
    for (const y of [upperY, lowerY + 0.02]) {
      box(B, PAL.white, [0.02, 0.16, 0.15], [W / 2 + 0.004, y, z]);
      box(B, PAL.glass, [0.02, 0.12, 0.11], [W / 2 + 0.011, y, z]);
    }
  }
  box(B, PAL.white, [0.24, 0.33, 0.02], [0, 0.06 + 0.165, fz + 0.004]);
  box(B, school ? shade(hue, 0.7) : "#4f6f8f", [0.2, 0.3, 0.02], [0, 0.06 + 0.15, fz + 0.011]);
  box(B, hue, [0.36, 0.035, 0.14], [0, 0.4, fz + 0.07], [0.25, 0, 0]); // an awning
  box(B, hue, [0.5, 0.11, 0.035], [0, mid + 0.075, fz + 0.025]); // the sign board (no text)
  box(B, tint(hue, 0.6), [0.38, 0.03, 0.04], [0, mid + 0.075, fz + 0.042]);
  if (school) { // a small bell tower
    frame(B, [0, top, 0], 0, (T) => {
      box(T, wall, [0.24, 0.16, 0.24], [0, 0.06 + 0.08, -0.06]);
      for (const s of [-1, 1]) {
        for (const t of [-1, 1]) { box(T, PAL.white, [0.03, 0.14, 0.03], [s * 0.1, 0.29, -0.06 + t * 0.1]); }
      }
      frustum(T, PAL.gold, [0.05, 0.09, 0.08, 1], [0, 0.31, -0.06]);
      box(T, PAL.white, [0.26, 0.02, 0.26], [0, 0.23, -0.06]);
      pyramid(T, hue, [0.22, 0.2], [0, 0.36 + 0.1, -0.06]);
      cyl(T, PAL.white, [0.05, 0.05, 0.012, 8], [0, 0.15, 0.065], [Math.PI / 2, 0, 0]);
    }, 0.75);
  } else {
    box(B, PAL.stone, [0.24, 0.14, 0.18], [0.28, top + 0.13, -0.12]);
    box(B, PAL.stoneLight, [0.14, 0.06, 0.12], [-0.3, top + 0.09, -0.14]);
    cyl(B, PAL.steel, [0.01, 0.01, 0.22, 4], [-0.42, top + 0.17, 0.1]);
  }
  flag(K.set, hue, 1.5, [0.66, 0, 0.3], Math.PI + 0.25); // its cloth flies over the roof
  for (const s of [-1, 1]) { ball(K.set, PAL.leaf, 0.09, [s * 0.36, 0.07, 0.52], 0, [1.3, 0.8, 1]); }
  // a paved forecourt over most of the cap
  const tiles = ["#d8d4cb", "#cfcabe", "#e2ded5", "#c9c3b6"];
  const pick = rngFrom(fnv1a(`court-${ch.join(",")}`));
  for (let x = -0.7; x <= 0.71; x += 0.14) {
    for (let z = -0.7; z <= 0.71; z += 0.14) {
      if (Math.hypot(x, z) > 0.74) { continue; }
      slab(K.ground, tiles[Math.floor(pick() * tiles.length)], x, z, 0.128, 0.128);
    }
  }
  return { at: [0, -0.14], living: false };
}

function buildProject(K, ch, hue, rng) {
  const B = K.body;
  // the scaffold tower: the project's figure
  for (const s of [-1, 1]) {
    for (const t of [-1, 1]) { box(B, PAL.wood, [0.05, 1.0, 0.05], [s * 0.2, 0.5, t * 0.2]); }
    box(B, PAL.wood, [0.4, 0.04, 0.03], [0, 0.38, s * 0.2]);
    box(B, PAL.wood, [0.03, 0.04, 0.4], [s * 0.2, 0.38, 0]);
    box(B, PAL.woodDark, [0.025, 0.54, 0.025], [s * 0.235, 0.58, 0], [s * Math.PI / 4, 0, 0]);
    box(B, PAL.woodDark, [0.025, 0.54, 0.025], [s * 0.235, 0.2, 0], [-s * Math.PI / 4, 0, 0]);
    box(B, PAL.woodLight, [0.03, 0.03, 0.42], [s * 0.2, 0.98, 0]);
  }
  box(B, PAL.woodLight, [0.52, 0.05, 0.52], [0, 0.76, 0]);
  box(B, PAL.woodLight, [0.42, 0.03, 0.03], [0, 0.98, -0.2]);
  pyramid(B, hue, [0.42, 0.22], [0, 1.02 + 0.11, 0]);
  for (let i = 0; i < 5; i += 1) { box(B, PAL.woodLight, [0.03, 0.03, 0.2], [0.26, 0.08 + i * 0.14, 0], [0, 0, 0]); }
  cyl(B, PAL.woodLight, [0.015, 0.015, 0.7, 4], [0.26, 0.36, -0.08]);
  cyl(B, PAL.woodLight, [0.015, 0.015, 0.7, 4], [0.26, 0.36, 0.08]);
  shrink(B, 0.86);
  // a workbench with tools and a blueprint pinned on a board facing the front
  frame(K.set, [0.42, 0, 0.18], -0.5, (Q) => {
    box(Q, PAL.woodLight, [0.6, 0.05, 0.3], [0, 0.4, 0]);
    for (const s of [-1, 1]) {
      for (const t of [-1, 1]) { box(Q, PAL.wood, [0.05, 0.38, 0.05], [s * 0.26, 0.19, t * 0.11]); }
    }
    box(Q, PAL.wood, [0.52, 0.03, 0.24], [0, 0.12, 0]);
    box(Q, "#3d6fb8", [0.3, 0.008, 0.2], [-0.08, 0.428, 0], 0.15);
    frame(Q, [0.17, 0.43, 0.03], rng() * 1.2 - 0.6, (R) => {
      box(R, PAL.woodDark, [0.03, 0.025, 0.2], [0, 0.0125, 0]);
      box(R, PAL.iron, [0.1, 0.045, 0.045], [0, 0.0225, 0.09]);
    });
    box(Q, shade(hue, 0.8), [0.14, 0.12, 0.12], [-0.18, 0.18, 0]);
  });
  frame(K.set, [-0.04, 0, 0.42], -0.15, (Q) => { // the blueprint board
    for (const s of [-1, 1]) { box(Q, PAL.wood, [0.035, 0.6, 0.035], [s * 0.2, 0.3, -0.05], [-0.18, 0, 0]); }
    box(Q, PAL.woodLight, [0.5, 0.36, 0.03], [0, 0.46, 0], [-0.18, 0, 0]);
    frame(Q, [0, 0.46, 0.02], [-0.18, 0, 0], (R) => {
      box(R, "#2f63b5", [0.44, 0.3, 0.012], [0, 0, 0]);
      box(R, "#e8f1ff", [0.3, 0.012, 0.004], [0, 0.06, 0.008]);
      box(R, "#e8f1ff", [0.012, 0.2, 0.004], [-0.08, -0.02, 0.008]);
      box(R, "#e8f1ff", [0.16, 0.12, 0.002], [0.07, -0.05, 0.007]);
      box(R, "#2f63b5", [0.13, 0.09, 0.004], [0.07, -0.05, 0.008]);
      box(R, "#e8f1ff", [0.2, 0.012, 0.004], [0.02, -0.12, 0.008]);
    });
  });
  if (ch[0] === 1) { // a stack of planks and a saw-horse
    for (let i = 0; i < 3; i += 1) { box(K.set, PAL.woodLight, [0.5, 0.04, 0.09], [-0.56, 0.02 + i * 0.045, 0.2 + i * 0.01], 1.2); }
  } else { // crates
    box(K.set, PAL.wood, [0.2, 0.18, 0.2], [-0.58, 0.09, 0.16], 0.3);
    box(K.set, PAL.woodLight, [0.16, 0.14, 0.16], [-0.56, 0.25, 0.14], 0.7);
  }
  // a wooden work deck
  const planks = [PAL.woodLight, "#c28243", "#d09356"];
  for (let i = 0; i < 12; i += 1) {
    const z = -0.62 + i * 0.105;
    const half = Math.sqrt(Math.max(0, 0.66 * 0.66 - z * z));
    if (half < 0.12) { continue; }
    slab(K.ground, planks[i % 3], 0, z, half * 2, 0.095);
  }
  return { at: [-0.24, -0.26], living: false };
}

function buildPlace(K, ch, hue, rng) {
  const B = K.body;
  const kind = ch[0];
  if (kind === 0) { // a cottage
    house(B, {
      w: 0.74, wallH: 0.6, d: 0.62, roofH: 0.4, wall: HOUSE_WALL[ch[1]], roof: hue, trim: shade(hue, 0.75),
      door: shade(hue, 0.7), doorX: -0.12, windowX: 0.17, chimney: ch[2] === 1,
    });
  } else if (kind === 1) { // a great round tree
    cyl(B, PAL.wood, [0.08, 0.12, 0.5, 6], [0, 0.25, 0]);
    ball(B, PAL.leaf, 0.38, [0, 0.72, 0], [rng(), rng(), 0], [1, 0.9, 1]);
    ball(B, PAL.leafLight, 0.27, [0.12, 0.98, 0.05], [rng(), rng(), 0]);
    ball(B, PAL.leafDark, 0.24, [-0.2, 0.84, -0.1], [rng(), rng(), 0]);
    for (let i = 0; i < 5; i += 1) {
      const a = i * 1.3 + 0.4;
      ball(B, hue, 0.04, [Math.sin(a) * 0.33, 0.66 + (i % 3) * 0.1, Math.cos(a) * 0.33]);
    }
  } else { // a small stone tower with a roof in the type's hue
    cyl(B, PAL.stoneLight, [0.22, 0.26, 0.8, 8], [0, 0.4, 0], Math.PI / 8);
    for (let i = 0; i < 4; i += 1) { cyl(B, PAL.stone, [0.262 - i * 0.012, 0.262 - i * 0.012, 0.035, 8], [0, 0.12 + i * 0.2, 0], Math.PI / 8); }
    cyl(B, PAL.stoneDark, [0.29, 0.29, 0.06, 8], [0, 0.83, 0], Math.PI / 8);
    cone(B, hue, [0.31, 0.34, 8], [0, 1.03, 0], Math.PI / 8);
    box(B, PAL.woodDark, [0.15, 0.25, 0.03], [0, 0.13, 0.24]);
    box(B, PAL.glass, [0.09, 0.12, 0.03], [0, 0.6, 0.22]);
    ball(B, PAL.gold, 0.03, [0, 1.22, 0]);
  }
  // a garden: low hedges round the back, flower beds, a gravel path to the front
  for (let i = 0; i < 7; i += 1) {
    const a = Math.PI * (0.62 + i * 0.13);
    ball(K.set, i % 2 ? PAL.leafDark : PAL.leaf, 0.13, [Math.cos(a) * 0.66, 0.08, -Math.abs(Math.sin(a)) * 0.5 - 0.1], rng() * 3, [1.35, 0.75, 1]);
  }
  const blooms = ["#ff9fc4", "#ffd84d", "#ffffff", hue];
  for (const s of [-1, 1]) {
    disc(K.ground, "#7a5233", s * 0.36, 0.34, 0.16, 1.3, 0.75, 0, 0.006, 8);
    for (let i = 0; i < 4; i += 1) {
      ball(K.set, blooms[(i + (s > 0 ? 1 : 0)) % 4], 0.032, [s * 0.42 + (i - 1.5) * 0.08, 0.06, 0.4 + (i % 2) * 0.06]);
    }
  }
  for (let i = 0; i < 4; i += 1) {
    disc(K.ground, i % 2 ? "#e4dccb" : "#d8cfbb", 0, 0.2 + i * 0.14, 0.065, 1.2, 0.9, i);
  }
  return { at: [0, -0.18], living: false };
}

function tent(P, color, w, h, d) {
  gable(P, color, [w, h, d], [0, 0, 0]);
  triPrism(P, shade(color, 0.45), [-w * 0.2, 0], [w * 0.2, 0], [0, h * 0.62], 0.012, [0, 0, d / 2 + 0.004]);
  for (const s of [-1, 1]) {
    cyl(P, PAL.woodDark, [0.012, 0.012, 0.09, 5], [0, h + 0.025, s * (d / 2 - 0.01)]);
  }
}

// A ring of stones with logs and a fire; returns where its smoke rises.
function fireRing(P, rng, at, size = 1) {
  frame(P, at, rng() * Math.PI, (Q) => {
    for (let i = 0; i < 9; i += 1) {
      const a = (i / 9) * Math.PI * 2;
      dode(Q, i % 2 ? PAL.stone : PAL.stoneDark, 0.06, [Math.sin(a) * 0.22, 0.04, Math.cos(a) * 0.22], rng() * 3, [1.1, 0.7, 1]);
    }
    cyl(Q, PAL.wood, [0.035, 0.035, 0.34, 6], [0, 0.04, 0], [0, 0.5, Math.PI / 2]);
    cyl(Q, PAL.woodDark, [0.034, 0.034, 0.32, 6], [0, 0.1, 0], [0, -0.6, Math.PI / 2]);
    cone(Q, PAL.flame, [0.12, 0.3, 6], [0, 0.24, 0]);
    cone(Q, PAL.glow, [0.075, 0.22, 5], [0, 0.2, 0.06]);
    cone(Q, PAL.glow, [0.04, 0.13, 5], [0, 0.42, 0]);
    for (const s of [-1, 1]) { cone(Q, PAL.flameDeep, [0.05, 0.16, 5], [s * 0.08, 0.17, 0.02], [0, 0, -s * 0.3]); }
  }, size);
  return [at[0], at[1] + 0.48 * size, at[2]];
}

function buildGroup(K, ch, hue, rng) {
  const c2 = CANVAS[ch[1]];
  const c3 = CANVAS[(ch[1] + 1 + ch[2] % 4) % 5];
  const B = K.body;
  // the biggest tent is the figure; two more and the fire ring are its set
  frame(B, [0, 0, 0], 0, (Q) => tent(Q, hue, 0.5, 0.48, 0.62));
  frame(K.set, [0.58, 0, 0.18], -1.0 + rng() * 0.1, (Q) => tent(Q, c2, 0.4, 0.38, 0.5));
  frame(K.set, [-0.58, 0, 0.16], 1.0 + rng() * 0.1, (Q) => tent(Q, c3, 0.38, 0.36, 0.48));
  const smoke = fireRing(K.set, rng, [0, 0, 0.52], 0.85);
  for (const s of [-1, 1]) {
    cyl(K.set, PAL.wood, [0.06, 0.06, 0.3, 6], [s * 0.34, 0.06, 0.66], [0, s * 0.6, Math.PI / 2]);
  }
  disc(K.ground, "#a88457", 0, 0.32, 0.36, 1.25, 0.9, 0, 0.003, 9);
  return { at: [0, -0.3], living: false, smoke };
}

function buildActivity(K, ch, hue, rng) {
  const B = K.body;
  const kind = ch[0] % 3;
  if (kind === 0) { // a campfire with log seats
    const smoke = fireRing(B, rng, [0, 0, 0], 1.25);
    for (let i = 0; i < 3; i += 1) {
      const a = -0.9 + i * 0.9 + Math.PI;
      cyl(K.set, PAL.wood, [0.07, 0.07, 0.4, 6], [Math.sin(a) * 0.6, 0.07, Math.cos(a) * 0.6 + 0.1], [0, a + Math.PI / 2, Math.PI / 2]);
    }
    disc(K.ground, "#a88457", 0, 0.08, 0.34, 1, 1, 0, 0.003, 9);
    return { at: [0, 0.08], living: false, smoke };
  }
  if (kind === 1) { // a picnic: a parasol, a basket and a checked blanket
    cyl(B, PAL.steel, [0.018, 0.018, 1.2, 5], [0, 0.6, 0], [0, 0, 0.12]);
    frame(B, [0.07, 1.12, 0], [0, 0, 0.12], (Q) => {
      cone(Q, hue, [0.55, 0.26, 8], [0, 0, 0]);
      cone(Q, PAL.white, [0.32, 0.15, 8], [0, 0.065, 0], 0.2);
      ball(Q, PAL.gold, 0.035, [0, 0.15, 0]);
    });
    frame(K.set, [0.34, 0, 0.32], 0.4, (Q) => {
      box(Q, PAL.woodLight, [0.26, 0.16, 0.18], [0, 0.08, 0]);
      ring(Q, PAL.wood, 0.1, 0.014, [0, 0.17, 0], 0, 8);
    });
    for (let i = -2; i <= 2; i += 1) {
      for (let j = -2; j <= 1; j += 1) {
        slab(K.ground, (i + j) % 2 === 0 ? hue : "#fbfbf7", i * 0.11, 0.18 + j * 0.11, 0.11, 0.11);
      }
    }
    return { at: [-0.2, -0.22], living: false };
  }
  // painting: an easel with a picture, a stool and paint pots
  for (const s of [-1, 1]) { box(B, PAL.wood, [0.035, 0.95, 0.035], [s * 0.16, 0.46, 0], [0.1, 0, s * -0.12]); }
  box(B, PAL.wood, [0.035, 0.85, 0.035], [0, 0.42, -0.16], [-0.35, 0, 0]);
  box(B, PAL.woodDark, [0.44, 0.03, 0.06], [0, 0.42, 0.04]);
  box(B, PAL.white, [0.46, 0.38, 0.025], [0, 0.64, 0.035], [-0.1, 0, 0]);
  frame(B, [0, 0.64, 0.05], [-0.1, 0, 0], (Q) => {
    box(Q, "#9fd0ff", [0.4, 0.16, 0.01], [0, 0.08, 0]);
    box(Q, "#7ccf5a", [0.4, 0.14, 0.01], [0, -0.08, 0]);
    ball(Q, hue, 0.05, [0.1, 0.07, 0.005], 0, [1, 1, 0.2]);
  });
  frame(K.set, [0.42, 0, 0.18], 0.3, (Q) => {
    cyl(Q, PAL.woodLight, [0.12, 0.12, 0.035, 8], [0, 0.32, 0]);
    for (let i = 0; i < 3; i += 1) {
      const a = i * 2.1;
      box(Q, PAL.wood, [0.03, 0.32, 0.03], [Math.sin(a) * 0.08, 0.15, Math.cos(a) * 0.08]);
    }
  });
  for (let i = 0; i < 3; i += 1) {
    cyl(K.set, CANVAS[(ch[1] + i) % 5], [0.045, 0.045, 0.08, 6], [-0.36 + i * 0.1, 0.04, 0.34 - (i % 2) * 0.06]);
  }
  return { at: [-0.05, -0.12], living: false };
}

function buildObject(K, ch, hue, rng) {
  const B = K.body;
  // a stone plinth
  cyl(B, PAL.stone, [0.36, 0.4, 0.08, 8], [0, 0.04, 0], Math.PI / 8);
  cyl(B, PAL.stoneLight, [0.28, 0.3, 0.3, 8], [0, 0.23, 0], Math.PI / 8);
  cyl(B, PAL.stone, [0.33, 0.33, 0.06, 8], [0, 0.41, 0], Math.PI / 8);
  const kind = ch[0] % 3;
  if (kind === 0) { // a chest
    frame(B, [0, 0.44, 0], (rng() - 0.5) * 0.4, (Q) => {
      box(Q, PAL.wood, [0.5, 0.28, 0.34], [0, 0.14, 0]);
      const lid = (r, len, color, x) => {
        put(Q, new THREE.CylinderGeometry(r, r, len, 5, 1, false, 0, Math.PI), color, [x, 0.28, 0], [0, 0, Math.PI / 2], [0.75, 1, 1]);
      };
      lid(0.175, 0.51, PAL.woodLight, 0);
      for (const s of [-1, 1]) {
        lid(0.185, 0.045, PAL.gold, s * 0.15);
        box(Q, PAL.gold, [0.05, 0.28, 0.36], [s * 0.15, 0.14, 0]);
      }
      box(Q, PAL.gold, [0.08, 0.09, 0.02], [0, 0.27, 0.18]);
      put(Q, new THREE.OctahedronGeometry(0.03, 0), hue, [0, 0.3, 0.195]);
    });
  } else if (kind === 1) { // a big vase
    frame(B, [0, 0.44, 0], 0, (Q) => {
      cyl(Q, hue, [0.1, 0.13, 0.08, 9], [0, 0.04, 0]);
      cyl(Q, hue, [0.2, 0.13, 0.22, 9], [0, 0.19, 0]);
      cyl(Q, tint(hue, 0.35), [0.1, 0.2, 0.14, 9], [0, 0.37, 0]);
      cyl(Q, hue, [0.12, 0.1, 0.1, 9], [0, 0.49, 0]);
      ring(Q, PAL.gold, 0.2, 0.014, [0, 0.3, 0], [Math.PI / 2, 0, 0], 12);
    });
  } else { // a globe on a stand
    frame(B, [0, 0.44, 0], 0.4, (Q) => {
      cyl(Q, PAL.gold, [0.06, 0.1, 0.06, 8], [0, 0.03, 0]);
      cyl(Q, PAL.gold, [0.018, 0.018, 0.14, 5], [0, 0.12, 0]);
      ball(Q, "#58a6d6", 0.22, [0, 0.4, 0]);
      for (let i = 0; i < 4; i += 1) { ball(Q, PAL.leafLight, 0.08, [Math.sin(i * 1.7) * 0.15, 0.4 + Math.cos(i * 2.3) * 0.12, Math.cos(i * 1.7) * 0.15], 0, [1, 0.6, 1]); }
      ring(Q, PAL.gold, 0.25, 0.016, [0, 0.4, 0], [0, Math.PI / 2, 0.4], 14);
    });
  }
  for (let i = 0; i < 6; i += 1) {
    const a = (i / 6) * Math.PI * 2 + 0.3;
    slab(K.ground, i % 2 ? "#d8d4cb" : "#cfcabe", Math.sin(a) * 0.36, Math.cos(a) * 0.36, 0.2, 0.12, a);
  }
  return { at: [0, 0], living: false };
}

function buildEvent(K, ch, hue, rng) {
  const B = K.body;
  cyl(B, PAL.stoneLight, [0.52, 0.55, 0.07, 8], [0, 0.035, 0], Math.PI / 8);
  for (const s of [-1, 1]) {
    for (const t of [-1, 1]) { cyl(B, PAL.woodLight, [0.032, 0.032, 0.74, 6], [s * 0.34, 0.44, t * 0.34]); }
    box(B, PAL.wood, [0.74, 0.05, 0.05], [0, 0.82, s * 0.34]);
    box(B, PAL.wood, [0.05, 0.05, 0.74], [s * 0.34, 0.82, 0]);
  }
  box(B, shade(hue, 0.78), [0.9, 0.03, 0.9], [0, 0.862, 0]);
  pyramid(B, hue, [0.64, 0.32], [0, 0.877 + 0.16, 0]);
  ball(B, PAL.gold, 0.045, [0, 1.22, 0]);
  for (const s of [-1, 1]) { // lanterns under the eaves
    for (const t of [-1, 1]) {
      const x = s * 0.34;
      const z = t * 0.34;
      box(B, PAL.ink, [0.008, 0.08, 0.008], [x, 0.76, z]);
      ball(B, t > 0 ? PAL.glow : "#ff9a5a", 0.055, [x, 0.68, z], 0, [1, 1.25, 1]);
    }
  }
  // bunting from the front posts out to two poles
  const colors = [hue, PAL.cream, PAL.gold, tint(hue, 0.45)];
  for (const s of [-1, 1]) {
    const px = s * 0.82;
    const pz = 0.46;
    cyl(K.set, PAL.woodLight, [0.022, 0.026, 0.86, 5], [px, 0.43, pz]);
    ball(K.set, PAL.gold, 0.03, [px, 0.88, pz]);
    const ax = s * 0.34;
    const az = 0.34;
    const n = 5;
    for (let i = 0; i <= n; i += 1) {
      const f = i / n;
      const x = ax + (px - ax) * f;
      const z = az + (pz - az) * f;
      const y = 0.8 + (0.85 - 0.8) * f - Math.sin(Math.PI * f) * 0.12;
      if (i < n) {
        triPrism(K.set, colors[(i + (s > 0 ? 2 : 0)) % colors.length], [-0.05, 0], [0.05, 0], [0, -0.1], 0.01, [x + (px - ax) / n / 2, y - 0.01, z], Math.atan2(px - ax, pz - az) - Math.PI / 2);
      }
    }
  }
  shrink(K.body, 0.88);
  shrink(K.set, 0.88);
  return { at: [0, -0.06], living: false };
}

function buildOther(K, ch, hue, rng) {
  const B = K.body;
  for (let i = 0; i < 4; i += 1) {
    const a = i * 1.7 + rng();
    dode(B, i % 2 ? PAL.stone : PAL.stoneDark, 0.06, [Math.sin(a) * 0.09, 0.035, Math.cos(a) * 0.09], rng() * 3, [1, 0.6, 1]);
  }
  box(B, PAL.wood, [0.08, 1.05, 0.08], [0, 0.525, 0]);
  pyramid(B, PAL.woodDark, [0.075, 0.07], [0, 1.085, 0]);
  frame(B, [0, 0.88, 0], (rng() - 0.5) * 0.5, (Q) => {
    box(Q, hue, [0.44, 0.13, 0.035], [0.15, 0, 0.06]);
    triPrism(Q, hue, [0, -0.065], [0.08, 0], [0, 0.065], 0.035, [0.37, 0, 0.06]);
    box(Q, shade(hue, 0.75), [0.3, 0.016, 0.006], [0.14, 0, 0.08]);
  });
  frame(B, [0, 0.64, 0], (rng() - 0.5) * 0.5, (Q) => {
    box(Q, PAL.woodLight, [0.44, 0.13, 0.035], [-0.15, 0, 0.06]);
    triPrism(Q, PAL.woodLight, [0, -0.065], [0, 0.065], [-0.08, 0], 0.035, [-0.37, 0, 0.06]);
    box(Q, PAL.wood, [0.3, 0.016, 0.006], [-0.14, 0, 0.08]);
  });
  for (let i = 0; i < 4; i += 1) {
    disc(K.ground, i % 2 ? "#e4dccb" : "#d8cfbb", -0.3 + i * 0.16, 0.42 - i * 0.12, 0.06, 1.2, 0.9, i);
  }
  return { at: [0, 0], living: false };
}

// ---------------------------------------------------------------- variants and public API

const BUILDERS = {
  user: buildUser,
  person: buildPerson,
  pet: buildPet,
  place: buildPlace,
  organization: buildOrganization,
  project: buildProject,
  group: buildGroup,
  activity: buildActivity,
  object: buildObject,
  event: buildEvent,
  other: buildOther,
};

// The discrete choices per type: each entry is the number of options; the last is a small jitter seed.
const VARIANTS = {
  user: [5, 6, 4, 4],
  person: [5, 7, 5, 6, 6, 5, 5, 5, 3, 4],
  pet: [4, 5, 5, 4],
  place: [3, 4, 2, 4],
  organization: [2, 3, 4],
  project: [2, 4],
  group: [2, 5, 4, 4],
  activity: [3, 5, 4],
  object: [3, 4],
  event: [4],
  other: [4],
};

function normalType(type) {
  return Object.prototype.hasOwnProperty.call(BUILDERS, type) ? type : "other";
}

const scaled = (parts) => { // figure units to world units
  const out = [];
  frame(out, [0, 0, 0], 0, (Q) => { for (const p of parts) { Q.push(p); } }, S);
  return out;
};

function figureLook(type, id, hue, style = null) {
  const kind = normalType(type);
  const hueC = hueColor(hue);
  const pick = rngFrom(fnv1a(String(id ?? "")));
  const choices = VARIANTS[kind].map((n) => Math.floor(pick() * n));
  if (kind === "pet") {
    const pet = style?.(choices[1]);
    choices[0] = pet?.species || "neutral";
    choices[1] = pet?.index ?? choices[1];
  }
  if (kind === "user" && style) { choices[2] = style(choices[2]); }
  if (kind === "person" && style) { choices[4] = style(choices[4]); }
  const key = `${kind}|${choices.join(",")}|${hueC.getHexString()}`;
  let look = GEOMETRY_CACHE.get(key);
  if (!look) {
    const K = { body: [], eyes: [], arm: [], set: [], ground: [] };
    const meta = BUILDERS[kind](K, choices, hueC, rngFrom(fnv1a(key)));
    const person = K.arm.length > 0;
    const eyeY = (meta.eyeY ?? EYE_Y) * S;
    const eyes = K.eyes.length ? mergeParts(scaled(K.eyes)).translate(0, -eyeY, 0) : null;
    if (eyes) { eyes.computeBoundingBox(); eyes.computeBoundingSphere(); }
    look = {
      body: mergeParts(scaled(K.body)),
      eyes,
      eyeY,
      arm: person ? mergeParts(scaled(K.arm)) : null,
      shoulder: SHOULDER.map((v) => v * S),
      set: K.set.length ? mergeParts(scaled(K.set)) : null,
      ground: K.ground.length ? mergeParts(K.ground) : null,
      at: meta.at.map((v) => v * S),
      living: meta.living,
      smoke: meta.smoke ? meta.smoke.map((v) => v * S) : null,
      flag: kind === "organization" || kind === "user",
    };
    GEOMETRY_CACHE.set(key, look);
  }
  return look;
}

/* One subject's look (see the top of this file). The figure stands at `at` (x, z) of the set's frame;
   `height` is the figure's height in world units. */
export function createFigure(type, id, { hue = DEFAULT_HUE, style = null } = {}) {
  const look = figureLook(type, id, hue, style);
  const mesh = new THREE.Mesh(look.body, SHARED_MATERIAL);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  let eyes = null;
  let arm = null;
  if (look.eyes) {
    eyes = new THREE.Mesh(look.eyes, SHARED_MATERIAL);
    eyes.position.y = look.eyeY;
    mesh.add(eyes);
  }
  if (look.arm) {
    arm = new THREE.Mesh(look.arm, SHARED_MATERIAL);
    arm.position.set(look.shoulder[0], look.shoulder[1], look.shoulder[2]);
    arm.rotation.z = ARM_REST;
    arm.castShadow = false; // (lost in the body's own shadow: not worth a draw call in the shadow pass)
    mesh.add(arm);
  }
  let set = null;
  if (look.set) {
    set = new THREE.Mesh(look.set, SHARED_MATERIAL);
    set.castShadow = true;
    set.receiveShadow = true;
  }
  let ground = null;
  if (look.ground) {
    ground = new THREE.Mesh(look.ground, SHARED_MATERIAL);
    ground.receiveShadow = true;
  }
  return {
    object: mesh, height: look.body.boundingBox.max.y, eyes, arm, armRest: ARM_REST, set, ground,
    at: look.at, living: look.living, smoke: look.smoke, flag: look.flag,
  };
}

/* The fixed size of each kind's figure (world units), for tests and the road. */
export function figureHeight(type) {
  return figureLook(type, `size-${type}`, DEFAULT_HUE).body.boundingBox.max.y;
}
