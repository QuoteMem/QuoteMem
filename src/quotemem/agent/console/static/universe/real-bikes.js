/* Bicycles are district items like parked cars. In their frame +Z is forward, +X is left
   and the origin is on the ground midway between the tyres. Angles are in radians. */
import * as THREE from "./three.js";

export const BIKE = Object.freeze({
  base: 1.1, radius: 0.34, w: 0.92, d: 0.33, rest: 0.105, saddle: [0, 0.89, -0.20],
});
const AXLE = BIKE.base / 2;
const PIVOT = 0.515, GRIP = [0.265, 1.10, 0.355];
const CRANK = [0, 0.30, -0.035], ARM = 0.162, PEDAL = 0.147;
const { PI, cos, sin, hypot } = Math;

// The rider and the bicycle use the same contact points, even on a grade or at full lock.
export function bikeContact({ steer = 0, crank = 0 }, side) {
  const x = side * GRIP[0], z = GRIP[2] - PIVOT, r = side * ARM;
  return {
    grip: [x * cos(steer) + z * sin(steer), GRIP[1], PIVOT + z * cos(steer) - x * sin(steer)],
    pedal: [side * PEDAL, CRANK[1] + r * cos(crank), CRANK[2] + r * sin(crank)],
  };
}
export function bikeLift({ lean = 0, crank = 0 }) {
  // A falling bicycle comes to rest against a pedal.
  const pedal = CRANK[1] + Math.sign(lean) * ARM * cos(crank);
  return Math.max(0, (PEDAL + 0.046) * Math.abs(sin(lean)) - pedal * cos(lean));
}

const tilt = new THREE.Euler();
export function bikeFrame(bike, out) {
  const { x, y, z, yaw, pitch = 0, lean = 0 } = bike;
  tilt.set(-pitch, yaw + PI / 2, -lean, "YXZ");
  return out.makeRotationFromEuler(tilt).setPosition(x, y + bikeLift(bike), z);
}

export function makeBike(add, ground, x, z, yaw, y = ground(x, z)) {
  const dx = AXLE * cos(yaw), dz = -AXLE * sin(yaw);
  const lead = ground(x + dx, z + dz), trail = ground(x - dx, z - dz);
  if (![lead, trail, y].every(Number.isFinite) || Math.abs(lead - y) > 0.12 ||
      Math.abs(trail - y) > 0.12) {
    return null;
  }
  return add("bike", x, z, yaw, BIKE.w, BIKE.d, {
    y: (lead + trail) / 2, pitch: Math.atan2(lead - trail, BIKE.base), speed: 0,
    roll: 0, steer: 0, crank: PI / 2, lean: BIKE.rest, stand: 1, saddle: BIKE.saddle[1],
  });
}

// Keep surveyed positions and racks, taking the bicycles out of the static metal mesh.
export function bicycleParking(doc, frame, height) {
  const bikes = [], stands = [], fixtures = [];
  for (const [kind, places] of Object.entries(doc.places || {})) {
    const cycle = /^(?:bicycle|bike)(?:[_-]|$)/i.test(kind);
    const rack = kind === "stand" || (cycle && /[_-](?:stand|rack|parking)/i.test(kind));
    for (const [e, n, h, turn = 0] of places) {
      if (![e, n, h, turn].every(Number.isFinite)) { continue; }
      const [x, z] = frame.toSite(e, n);
      const list = rack ? stands : cycle ? bikes : fixtures;
      list.push({ x, y: h + height, z, yaw: turn * PI / 180 + frame.yaw });
    }
    if (cycle && !rack) { delete doc.places[kind]; }
  }
  // A tree growing below a terrace can crown at pavement level.
  function canopy(t) {
    const [x, z] = frame.toSite(t.e, t.n), top = height + t.y + t.height;
    return { x, z, top, low: top - t.height * 0.65, r: t.radius + BIKE.w };
  }
  return { bikes, stands, fixtures, canopy };
}

// A rack, a bench or a line of parked cars supplies the bearing of each parking spot.
export function parkBikes({
  items, add, ground, clear, strikes, home, terrain, people = [], things = [],
}) {
  const placed = [];
  const { bikes = [], stands = [], fixtures = [] } = terrain?.parking || {};
  const gap = (a, b) => hypot(a.x - b.x, a.z - b.z);
  const crowns = terrain?.parking?.canopy ? terrain.ground?.grown?.map(terrain.parking.canopy) : [];
  const keep = [...people, ...things, home];
  const unoccupied = [...fixtures, ...stands];
  function tryAt({ x, z, yaw }, along, side, pavement = false) {
    const c = cos(yaw), s = sin(yaw);
    x += c * along + s * side;
    z += c * side - s * along;
    const free = (u, v, r) => clear(u, v, r) &&
      !unoccupied.some(o => hypot(u - o.x, v - o.z) < r + 0.13) &&
      !keep.some(o => hypot(u - o.x, v - o.z) < r + (Math.max(o.w, o.d) || 0.44));
    if (!free(x, z, 0.4)) { return; }
    const y = ground(x, z);
    if (!Number.isFinite(y) || (pavement && y <= 0)) { return; }
    if (crowns?.some(t => t.low < y + 1.75 && t.top > y && hypot(x - t.x, z - t.z) < t.r)) {
      return;
    }
    function fits(a, b, r) {
      const u = x + c * a + s * b, v = z + c * b - s * a;
      if (!free(u, v, r)) { return false; }
      const h = ground(u, v);
      return Number.isFinite(h) && Math.abs(h - y) < 0.12;
    }
    if (!free(x - AXLE * c, z + AXLE * s, 0.36) ||
        !free(x + AXLE * c, z - AXLE * s, 0.36) || !fits(1.25, 0, 0.38) ||
        !(fits(-0.12, -0.70, 0.38) || fits(-0.12, 0.70, 0.38))) { return; }
    // The circles leave out the corners of the bars and the rear rack.
    if (strikes?.({ x, z, yaw, w: BIKE.w, d: BIKE.d }, x, z, yaw)) { return; }
    const bike = makeBike(add, ground, x, z, yaw, y);
    if (bike) { placed.push(bike); }
    return bike;
  }
  // Use the nearest safe flank if a rack borders a drop or traps the handlebars.
  for (const at of bikes) {
    for (const a of [0, 1.6, -1.6, 2.6, -2.6, 3.6, -3.6]) {
      if ([0, 0.52, -0.52, 1, -1].some(d => tryAt(at, a, d))) { break; }
    }
  }
  for (const rack of stands.slice().sort((a, b) => gap(a, home) - gap(b, home))) {
    if (placed.length >= 24) { break; }
    if (!placed.some(o => gap(o, rack) < 2)) {
      tryAt(rack, 0, 0.58) || tryAt(rack, 0, -0.58);
    }
  }
  const anchors = items.filter(o => o.kind === "seat" || o.kind === "car");
  anchors.sort((a, b) => gap(a, home) - gap(b, home));
  const target = placed.length + (terrain ? 3 : 16);
  for (const p of anchors) {
    if (placed.length >= target) { break; }
    if (placed.some(o => gap(o, p) < (terrain ? 9 : 18))) { continue; }
    for (const side of [1, -1]) {
      const bike = p.kind === "seat"
        ? tryAt(side < 0 ? { ...p, yaw: p.yaw + PI } : p, p.w + 1.38, -0.24 * side)
        : tryAt(p, -2.1, 2.18 * side, !terrain);
      if (bike) { break; }
    }
  }
  // A compact square may have no room for a car or a bench.
  if (!placed.length) {
    for (const r of [6, 3, 1.8]) {
      for (let i = 0; i < 16; i++) {
        if (tryAt({ ...home, yaw: i * PI / 8 }, 0, r)) { return placed; }
      }
    }
  }
  return placed;
}

// One mesh per level of detail. A joint number travels with each vertex.
const BACK = 1, FRONT = 2, FORK = 3, CHAINSET = 4, PLATFORM = 5, POST = 6, STAND = 7;
const PAINT = -1, STEEL = 0xc9ccca, RUBBER = 0x24232a, BLACK = 0x302d2c;
const LEATHER = 0x4f2717, AMBER = 0xff931b, CREAM = 0xe8d5b1, RED = 0xf32f22;
const KICK = [0.067, 0.245, -0.16];
function bicycle(fine) {
  const pos = [], normal = [], color = [], joint = [], index = [];
  const ink = new THREE.Color();
  let part = 0;
  function put(g, paint) {
    const offset = pos.length / 3;
    ink.setHex(paint === PAINT ? 0xffffff : paint);
    const metal = paint === STEEL ? 0.8 : paint === PAINT ? 0.28 : 0;
    const { position, normal: n } = g.attributes;
    for (let i = 0; i < position.count; i++) {
      pos.push(position.getX(i), position.getY(i), position.getZ(i));
      normal.push(n.getX(i), n.getY(i), n.getZ(i));
      color.push(ink.r, ink.g, ink.b);
      joint.push(part, metal, Number(paint === PAINT));
    }
    for (const i of g.index.array) { index.push(i + offset); }
  }
  const block = (paint, at, w, h, d) =>
    put(new THREE.BoxGeometry(w, h, d).translate(...at), paint);
  const oval = (paint, at, w, h, d) =>
    put(new THREE.SphereGeometry(1, fine ? 12 : 6, fine ? 7 : 4)
      .scale(w, h, d).translate(...at), paint);
  const axis = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), q = new THREE.Quaternion();
  function rod(paint, r, a, b, cap = false) {
    v.set(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    const g = new THREE.CylinderGeometry(r, r, v.length(), !fine || r < 0.005 ? 4 : 8, 1, !cap);
    g.applyQuaternion(q.setFromUnitVectors(axis, v.normalize()));
    put(g.translate((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2), paint);
  }
  function tube(paint, r, ...points) {
    for (let i = 1; i < points.length; i++) { rod(paint, r, points[i - 1], points[i]); }
  }
  function ring(paint, [x, y, z], r, thick, width = 1, arc = PI * 2, from = 0) {
    const n = Math.round((fine ? (r < 0.16 ? 20 : 44) : 16) * arc / (PI * 2));
    const g = new THREE.TorusGeometry(r, thick, fine ? 6 : 4, n, arc);
    put(g.scale(1, 1, width).rotateZ(from).rotateY(PI / 2).translate(x, y, z), paint);
  }
  const sides = [-1, 1];
  for (const end of sides) {
    part = end < 0 ? BACK : FRONT;
    const z = end * AXLE, centre = [0, BIKE.radius, z];
    ring(RUBBER, centre, BIKE.radius - 0.022, 0.022, 1.08);
    if (fine) {
      ring(STEEL, centre, 0.293, 0.009, 1.52);
      for (const side of sides) {
        ring(CREAM, [0.021 * side, BIKE.radius, z], 0.312, 0.004);
      }
      rod(STEEL, 0.034, [-0.061, 0.34, z], [0.061, 0.34, z], true);
      block(AMBER, [0, 0.577, z], 0.012, 0.021, 0.075);
      rod(BLACK, 0.005, [0, 0.046, z], [0, 0.078, z]);
    }
    const spokes = fine ? 24 : 8;
    for (let j = 0; j < spokes; j++) {
      const a = j * PI * 2 / spokes, side = j % 2 ? 1 : -1;
      const rim = fine ? 0.291 : 0.30;
      rod(STEEL, fine ? 0.0017 : 0.004, [side * 0.025, 0.34, z],
        [0, 0.34 + rim * cos(a), z + rim * sin(a)]);
    }
    part = end < 0 ? 0 : FORK;
    ring(PAINT, centre, 0.356, 0.007, 4.7, 3.04, end < 0 ? -0.08 : -0.37);
    if (fine) {
      for (const side of sides) {
        const x = 0.045 * side;
        rod(STEEL, 0.004, [x, 0.34, z], [x * 0.6, 0.37, z - 0.353]);
      }
    }
  }

  // The steering assembly turns as one piece, lamp and mudguard included.
  part = FORK;
  rod(STEEL, 0.016, [0, 0.88, PIVOT], [0, 1.06, PIVOT], true);
  rod(STEEL, 0.017, [0, 1.042, PIVOT], [0, 1.067, 0.465]);
  for (const s of sides) {
    tube(PAINT, 0.016, [s * 0.051, 0.34, AXLE], [s * 0.051, 0.68, PIVOT],
      [s * 0.022, 0.728, PIVOT], [0, 0.728, PIVOT]);
    const [x, y, z] = GRIP;
    tube(STEEL, 0.0125, [0, 1.067, 0.465], [s * 0.12, 1.067, 0.465],
      [s * 0.20, y, z], [s * x, y, z]);
    rod(LEATHER, 0.016, [s * (x - 0.06), y, z], [s * (x + 0.06), y, z], true);
    if (fine) {
      rod(STEEL, 0.017, [s * 0.205, y, z], [s * 0.216, y, z], true);
      tube(BLACK, 0.006, [s * 0.199, y, z], [s * 0.215, y - 0.015, z + 0.06],
        [s * 0.30, y - 0.018, z + 0.051]);
      tube(RUBBER, 0.003, [s * 0.215, y - 0.015, z + 0.06], [s * 0.165, 1.02, 0.55],
        [s * 0.05, 0.89, 0.59], [-s * 0.066, 0.815, 0.57], [-s * 0.02, 0.724, PIVOT]);
    }
  }
  if (fine) {
    oval(STEEL, [-0.15, 1.103, 0.425], 0.031, 0.023, 0.031);
    rod(STEEL, 0.009, [0, 0.72, PIVOT], [0, 0.79, 0.606]);
    oval(BLACK, [0, 0.804, 0.59], 0.051, 0.051, 0.049);
    rod(STEEL, 0.049, [0, 0.804, 0.625], [0, 0.804, 0.645], true);
    oval(CREAM, [0, 0.804, 0.646], 0.043, 0.043, 0.012);
  }

  part = 0;
  const head = [0, 0.79, PIVOT], post = [0, 0.687, -0.20];
  rod(PAINT, 0.028, CRANK, post, true);
  rod(PAINT, 0.036, [0, 0.718, PIVOT], [0, 0.929, PIVOT], true);
  const loop = [CRANK, [0, 0.337, 0.109], [0, 0.397, 0.156],
    [0, 0.546, 0.215], [0, 0.678, 0.312], head];
  const path = new THREE.CatmullRomCurve3(loop.map(v => new THREE.Vector3(...v)));
  put(new THREE.TubeGeometry(path, fine ? 22 : 8, 0.03, fine ? 8 : 4), PAINT);
  if (fine) {
    rod(CREAM, 0.032, path.getPointAt(0.82).toArray(), path.getPointAt(0.91).toArray());
    rod(STEEL, 0.038, [0, 0.908, PIVOT], [0, 0.919, PIVOT], true);
    rod(BLACK, 0.03, [0, 0.653, -0.186], post, true);
    block(RED, [0, 0.443, -0.887], 0.051, 0.057, 0.031);
    block(BLACK, [0, 0.748, -0.586], 0.14, 0.013, 0.434);
  }
  for (const s of sides) {
    const axle = [s * 0.056, 0.34, -AXLE];
    tube(PAINT, 0.013, CRANK, [s * 0.056, 0.31, -0.175], axle,
      [s * 0.048, 0.637, -0.218], [0, 0.652, -0.188]);
    if (fine) {
      const x = s * 0.067;
      tube(STEEL, 0.006, post, [x, 0.756, -0.365], [x, 0.756, -0.80], axle,
        [x, 0.756, -0.477]);
      rod(BLACK, 0.006, [-0.078, 0.30 + s * 0.10, CRANK[2]],
        [-0.078, 0.34 + s * 0.042, -AXLE]);
    }
  }

  part = POST;
  rod(STEEL, 0.017, [0, 0.672, -0.20], [0, 0.875, -0.20]);
  oval(LEATHER, [0, 0.854, -0.225], 0.104, 0.036, 0.108);
  oval(LEATHER, [0, 0.853, -0.165], 0.048, 0.029, 0.102);

  part = 0;
  if (fine) { rod(BLACK, 0.042, [-0.083, 0.34, -AXLE], [-0.061, 0.34, -AXLE], true); }
  part = CHAINSET;
  const [, cy, cz] = CRANK;
  rod(STEEL, 0.037, [-0.10, cy, cz], [0.10, cy, cz], true);
  if (fine) {
    ring(STEEL, [-0.078, cy, cz], 0.092, 0.009);
    for (let i = 0; i < 5; i++) {
      const a = i * PI / 2.5;
      rod(STEEL, 0.008, [-0.078, cy, cz], [-0.078, cy + cos(a) * 0.09, cz + sin(a) * 0.09]);
    }
  }
  for (const s of sides) {
    part = CHAINSET;
    const x = s * 0.099, y = cy + s * ARM;
    rod(STEEL, 0.014, [x, cy, cz], [x, y, cz], true);
    part = PLATFORM;
    block(BLACK, [s * PEDAL, y, cz], 0.105, 0.022, 0.082);
    if (fine) { block(AMBER, [s * PEDAL, y, cz], 0.075, 0.011, 0.084); }
  }
  const [sx, sy, sz] = KICK;
  part = 0;
  rod(BLACK, 0.011, [0.053, 0.308, -0.168], KICK, true);
  part = STAND;
  rod(BLACK, 0.009, KICK, [sx, sy, sz - 0.284]);
  block(RUBBER, [sx, sy, sz - 0.284], 0.032, 0.026, 0.032);
  const g = new THREE.BufferGeometry();
  for (const [name, data] of Object.entries({ position: pos, normal, color, joint })) {
    g.setAttribute(name, new THREE.Float32BufferAttribute(data, 3));
  }
  g.setIndex(index);
  return g;
}

// Joint coordinates in the bicycle's frame, for both the picture and the sun shadow.
const joints = /* glsl */ `
  attribute vec3 joint;
  attribute vec4 cycle;
  attribute float stand;
  varying float vSteel;
  vec2 turn(vec2 p, float a) {
    float c = cos(a), s = sin(a);
    return mat2(c,s,-s,c) * p;
  }
  vec3 bikePose(vec3 p, float point) {
    int n = int(joint.x);
    if (n == ${FRONT} || n == ${BACK}) {
      vec2 hub = vec2(${BIKE.radius}, n == ${FRONT} ? ${AXLE} : -${AXLE}) * point;
      p.yz = turn(p.yz - hub, cycle.x) + hub;
    }
    if (n == ${FRONT} || n == ${FORK}) {
      p.z -= ${PIVOT} * point;
      p.zx = turn(p.zx, cycle.y);
      p.z += ${PIVOT} * point;
    } else if (n == ${CHAINSET} || n == ${PLATFORM}) {
      vec2 centre = vec2(${CRANK[1]}, ${CRANK[2]}) * point;
      vec2 pedal = vec2(0.);
      if (n == ${PLATFORM}) pedal = p.yz - centre - vec2(sign(p.x) * ${ARM} * point, 0.);
      p.yz = turn(p.yz - centre - pedal, cycle.z) + centre + pedal;
    } else if (n == ${POST} && position.y > 0.7) {
      p.y += cycle.w * point;
    } else if (n == ${STAND}) {
      vec3 hinge = vec3(${KICK}) * point;
      p -= hinge;
      p.yz = turn(p.yz, -1.3 * stand);
      p.xy = turn(p.xy, 0.69 * stand);
      p += hinge;
    }
    return p;
  }
`;

function finish(m) {
  m.onBeforeCompile = sh => {
    sh.vertexShader = joints + sh.vertexShader
      .replace("#include <begin_vertex>", "vec3 transformed = bikePose(position, 1.);")
      .replace("#include <beginnormal_vertex>", "vec3 objectNormal = bikePose(normal, 0.);")
      .replace("#include <color_vertex>", `
        vColor = vec4(mix(color, instanceColor, joint.z), 1.);
        vSteel = joint.y;
      `);
    if (m.isMeshStandardMaterial) {
      sh.fragmentShader = "varying float vSteel;\n" + sh.fragmentShader
        .replace("#include <metalnessmap_fragment>", "float metalnessFactor = vSteel;")
        .replace("#include <roughnessmap_fragment>",
          "float roughnessFactor = max(0.28, 0.66 - 0.93 * vSteel);");
    }
  };
  return m;
}

const PAINTS = [0xa52d17, 0x08594c, 0x174978, 0xbd710d, 0x692030];
export function createBikes(parent, camera, city, shade) {
  const group = new THREE.Group(), matrix = new THREE.Matrix4();
  const steel = finish(new THREE.MeshStandardMaterial({ vertexColors: true }));
  const depth = finish(new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking }));
  const eye = new THREE.Vector3(), sphere = new THREE.Sphere(undefined, 1.24);
  const frustum = new THREE.Frustum(), paint = new THREE.Color();
  group.name = "bicycles";
  parent.add(group);

  const capacity = 48;
  function copies(name, g, material, n) {
    const mesh = new THREE.InstancedMesh(g, material, n);
    Object.assign(mesh, { name, count: 0, frustumCulled: false, matrixAutoUpdate: false });
    mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    group.add(mesh);
    return mesh;
  }
  function level(fine) {
    const g = bicycle(fine);
    for (const [attr, size] of [["cycle", 4], ["stand", 1]]) {
      const a = new THREE.InstancedBufferAttribute(new Float32Array(size * capacity), size);
      g.setAttribute(attr, a.setUsage(THREE.DynamicDrawUsage));
    }
    const m = copies(fine ? "bike-near" : "bike-far", g, steel, capacity);
    m.setColorAt(0, paint);
    m.receiveShadow = true;
    m.customDepthMaterial = depth;
    m.castShadow = fine;
    return m;
  }
  const near = level(true), far = level(false);
  const patch = copies("tyre-shade", new THREE.PlaneGeometry(0.25, 0.56).rotateX(-PI / 2),
    shade, capacity * 2);
  patch.renderOrder = 1;
  const patchAt = new THREE.Matrix4(), offset = new THREE.Matrix4();
  function draw(m, o, i) {
    if (m.count === capacity) { return; }
    const k = m.count++, a = m.geometry.attributes;
    m.setMatrixAt(k, bikeFrame(o, matrix));
    m.setColorAt(k, paint.setHex(PAINTS[i % PAINTS.length]));
    a.cycle.setXYZW(k, o.roll, o.steer, o.crank, o.saddle - BIKE.saddle[1]);
    a.stand.setX(k, o.stand);
    if (m !== near || Math.abs(o.lean) > 0.6) { return; }
    patchAt.makeRotationFromEuler(tilt.set(-o.pitch, o.yaw + PI / 2, 0, "YXZ"))
      .setPosition(o.x, o.y + 0.012, o.z);
    for (const z of [-AXLE, AXLE]) {
      patch.setMatrixAt(patch.count++, matrix.multiplyMatrices(patchAt,
        offset.makeTranslation(0, 0, z)));
    }
  }
  const visible = [];
  const priority = a => a.o.riding ? -1 : a.d;
  let bikes = [], count = -1;
  function update(tier) {
    if (city.hideBikes) { count = -1; bikes.length = 0; }
    else if (count !== city.items.length) {
      count = city.items.length;
      bikes = city.items.filter(o => o.kind === "bike").map((o, i) => ({ o, i, d: 0 }));
    }
    const low = tier === "low";
    frustum.setFromProjectionMatrix(matrix.multiplyMatrices(camera.projectionMatrix,
      camera.matrixWorldInverse).multiply(parent.matrixWorld));
    eye.setFromMatrixPosition(camera.matrixWorld).applyMatrix4(matrix.copy(parent.matrixWorld)
      .invert());
    near.count = far.count = patch.count = 0;
    visible.length = 0;
    for (const entry of bikes) {
      const { o } = entry;
      sphere.center.set(o.x, o.y + 0.53, o.z);
      entry.d = sphere.center.distanceToSquared(eye);
      if (entry.d > (low ? 1600 : 4900) || !frustum.intersectsSphere(sphere)) { continue; }
      visible.push(entry);
    }
    // A large surveyed rack can exceed a batch. Keep the rider and the nearest copies.
    if (visible.length > capacity) { visible.sort((a, b) => priority(a) - priority(b)); }
    for (const { o, i, d } of visible) {
      draw(d < (low ? 49 : 169) ? near : far, o, i);
    }
    near.castShadow = !low;
    for (const m of group.children) {
      m.visible = m.count > 0;
      if (!m.visible) { continue; }
      m.instanceMatrix.needsUpdate = true;
      if (m !== patch) {
        m.instanceColor.needsUpdate = m.geometry.attributes.cycle.needsUpdate = true;
        m.geometry.attributes.stand.needsUpdate = true;
      }
    }
  }
  return {
    group, update,
    dispose() {
      group.removeFromParent();
      for (const m of group.children) { m.geometry.dispose(); m.dispose(); }
      steel.dispose();
      depth.dispose();
    },
  };
}
