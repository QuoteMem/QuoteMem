/* Steelwork and rolling stock, in pack metres. In the shop frame +x is
   the door side, -z the direction of travel. */
import * as T from "./three.js";
import { ropeway, hanger, takeLift, cableSound } from "./real-cable.js";

const { PI, sin, cos } = Math;
const pine = 0x07514a, ink = 0x142c33, seal = 0x091c21, brass = 0xd99e51, rim = 0xf6ce82;
const steel = 0x82989a, stone = 0xd7cbb7, wood = 0x774124, snow = 0xfcfdff;
const light = 0xffcc79, glass = 0x729ba5, chalk = 0xffedd2;
const V = (x, y, z) => new T.Vector3(x, y, z);
const frame = (p, angle = p.angle) => new T.Matrix4().makeRotationY(angle + PI).setPosition(p.x, p.y, p.z);

// One indexed buffer per finish. Keep the glass last so the inside of
// a passing cabin is already drawn when the near panes are blended.
function batch() {
  const positions = [], normals = [], colors = [], parts = [], faces = [], panes = [];
  const base = new T.Matrix4(), m = new T.Matrix4(), n = new T.Matrix3();
  const p = V(), q = new T.Quaternion(), up = V(0, 1, 0), color = new T.Color();
  const cube = new T.BoxGeometry(), shapes = new Map();
  function add(g, tint, pos, scale, turn, alpha = 1) {
    m.compose(pos, turn, scale).premultiply(base);
    n.getNormalMatrix(m);
    const offset = positions.length / 3, ids = alpha < 1 ? panes : faces;
    color.set(tint);
    const { position, normal } = g.attributes;
    for (let i = 0; i < position.count; i++) {
      p.fromBufferAttribute(position, i).applyMatrix4(m);
      positions.push(p.x, p.y, p.z);
      p.fromBufferAttribute(normal, i).applyNormalMatrix(n);
      normals.push(p.x, p.y, p.z);
      colors.push(color.r, color.g, color.b, alpha);
      parts.push(api.slide, tint === light ? 1 : 0, api.rider);
    }
    for (const i of g.index.array) { ids.push(i + offset); }
  }
  function box(c, x, y, z, w, h, d, yaw = 0, alpha) {
    add(cube, c, V(x, y, z), V(w, h, d), q.setFromAxisAngle(up, yaw), alpha);
  }
  function rod(c, a, b, r, top = r, sides = 8) {
    const key = sides + "/" + top / r;
    if (!shapes.has(key)) { shapes.set(key, new T.CylinderGeometry(top / r, 1, 1, sides)); }
    const d = V().subVectors(b, a);
    add(shapes.get(key), c, V().lerpVectors(a, b, 0.5), V(r, d.length(), r), q.setFromUnitVectors(up, d.normalize()));
  }
  function post(c, x, z, lo, hi, r, top, sides) { rod(c, V(x, lo, z), V(x, hi, z), r, top, sides); }
  function finish() {
    const g = new T.BufferGeometry();
    for (const [name, array, size] of [["position", positions, 3], ["normal", normals, 3],
        ["color", colors, 4], ["part", parts, 3]]) {
      g.setAttribute(name, new T.Float32BufferAttribute(array, size));
    }
    g.setIndex(faces.concat(panes));
    return g;
  }
  const api = { base, box, rod, post, add, finish, slide: 0, rider: 0 };
  return api;
}

function carBody(close, winter, small) {
  const b = batch(), { box, rod, post } = b;
  const round = (c, y, w, h, d, r) => {
    const s = new T.Shape(), x = w / 2, z = d / 2;
    s.moveTo(x - r, -z);
    s.lineTo(-x + r, -z); s.quadraticCurveTo(-x, -z, -x, -z + r);
    s.lineTo(-x, z - r); s.quadraticCurveTo(-x, z, -x + r, z);
    s.lineTo(x - r, z); s.quadraticCurveTo(x, z, x, z - r);
    s.lineTo(x, -z + r); s.quadraticCurveTo(x, -z, x - r, -z);
    const g = new T.ExtrudeGeometry(s, { depth: h, bevelEnabled: false, curveSegments: close ? 4 : 1 });
    g.setIndex(Array.from({ length: g.attributes.position.count }, (_, i) => i));
    b.add(g, c, V(0, y, 0), V(1, 1, 1), new T.Quaternion().setFromAxisAngle(V(1, 0, 0), -PI / 2));
  };
  round(seal, -0.22, 2.29, 0.18, 2.78, 0.38);
  round(pine, -0.07, 2.42, 0.12, 2.93, 0.36);
  round(pine, 2.31, 2.46, 0.21, 2.98, 0.39);
  round(winter ? snow : ink, 2.52, 2.31, winter ? 0.095 : 0.05, 2.82, 0.4);
  if (close) {
    round(ink, 0.045, 2.32, 0.025, 2.79, 0.3);
    round(brass, 2.35, 2.48, 0.038, 3, 0.39);
    box(chalk, 0, 2.295, 0, 1.92, 0.034, 2.38);
    for (let i = 0; i < 4; i++) {
      box(wood, -1.05 + i * 0.1, 0.51, 0, 0.09, 0.075, 2.15);
      box(wood, -1.09, 0.63 + i * 0.108, 0, 0.055, 0.096, 2.14);
    }
    for (const z of [-0.87, 0, 0.87]) {
      box(ink, -1.12, 0.54, z, 0.06, 0.89, 0.055);
      box(ink, -0.93, 0.45, z, 0.43, 0.054, 0.055);
    }
    rod(brass, V(-0.55, 2.07, -1.16), V(-0.55, 2.07, 1.16), 0.023);
    for (const z of [-1.05, 1.05]) { post(brass, -0.55, z, 0.07, 2.31, 0.023); }
    for (const z of [-0.62, 0, 0.62]) {
      box(ink, -0.55, 1.98, z, 0.025, 0.21, 0.046);
      rod(rim, V(-0.55, 1.87, z - 0.085), V(-0.55, 1.87, z + 0.085), 0.018);
    }
  }
  for (const i of [-1, 1]) {
    box(pine, 0, 0.31, i * 1.43, 1.8, 0.54, 0.065);
    box(glass, 0, 1.44, i * 1.43, 1.82, 1.75, 0.013, 0, close ? 0.085 : 0.5);
    if (close) {
      box(brass, 0, 0.57, i * 1.434, 1.82, 0.045, 0.086);
      box(light, 0, 2.263, i * 0.89, 1.47, 0.03, 0.066);
      for (let j = 0; j < 4; j++) { box(wood, 0, 0.51, i * (1.02 + j * 0.094), 1.65, 0.09, 0.085); }
      box(ink, 0, 0.12, i * 1.464, 1.8, 0.08, 0.025);
      box(brass, 0, 0.17, i * 1.47, 1.8, 0.016, 0.021);
      // Enamel lozenge between the two marker lamps.
      for (const j of [-1, 1]) {
        for (const k of [-1, 1]) {
          rod(brass, V(j * 0.134, 0.36, i * 1.47), V(0, 0.36 + k * 0.116, i * 1.47), 0.014);
        }
      }
      box(ink, 0, 0.26, i * 1.24, 1.52, 0.46, 0.18);
      box(steel, 0, 0.91, i * 1.355, 1.86, 0.033, 0.036);
    }
    for (const j of [-1, 1]) {
      const turn = i * j * PI / 4;
      box(pine, i * 1.04, 0.31, j * 1.29, 0.45, 0.55, 0.074, turn);
      box(glass, i * 1.04, 1.44, j * 1.29, 0.43, 1.77, 0.02, turn, close ? 0.18 : 0.6);
      box(ink, i * 0.895, 1.18, j * 1.425, 0.055, 2.32, 0.07);
      box(ink, i * 1.18, 1.18, j * 1.15, 0.065, 2.32, 0.07);
      if (close) {
        box(brass, i * 1.045, 0.57, j * 1.293, 0.43, 0.041, 0.085, turn);
        box(light, i * 0.74, 0.42, j * 1.47, 0.15, 0.045, 0.013);
      }
    }
  }
  for (const i of [-1, 1]) {
    const w = i < 0 ? 2.32 : 0.53;
    for (const z of i < 0 ? [0] : [-0.89, 0.89]) {
      box(pine, i * 1.18, 0.31, z, 0.064, 0.54, w);
      box(glass, i * 1.18, 1.45, z, 0.013, 1.75, w, 0, close ? 0.09 : 0.53);
      if (close) { box(brass, i * 1.19, 0.57, z, 0.069, 0.046, w); }
    }
    b.slide = i;
    box(glass, 1.225, 1.34, i * 0.315, 0.018, 1.93, 0.63, 0, close ? 0.11 : 0.53);
    box(pine, 1.225, 0.26, i * 0.315, 0.039, 0.43, 0.63);
    box(ink, 1.226, 1.18, i * 0.021, 0.057, 2.28, 0.041);
    if (close) {
      box(ink, 1.226, 1.18, i * 0.617, 0.057, 2.28, 0.035);
      box(brass, 1.23, 0.47, i * 0.315, 0.052, 0.034, 0.62);
      box(rim, 1.25, 1.14, i * 0.315, 0.014, 0.023, 0.62);
    }
    b.slide = 0;
  }
  box(seal, 0, 2.65, 0, 0.46, 0.19, 2.08);
  for (const i of [-1, 1]) {
    rod(steel, V(0, 2.67, i * 0.92), V(0, 3.25, 0), 0.068);
  }
  rod(ink, V(0, 3.05, 0), V(0.28, 5.72, 0), 0.105, 0.072);
  rod(ink, V(0.28, 5.68, 0), V(0, hanger, 0), 0.08);
  box(seal, 0, hanger, 0, 0.22, 0.19, 0.69);
  if (close) {
    rod(brass, V(-0.16, 3.2, 0), V(0.16, 3.2, 0), 0.135);
    for (const z of [-0.24, 0.24]) { box(steel, 0, hanger, z, 0.24, 0.23, 0.08); }
  }
  // An occasional seated silhouette. The rider's own cabin is reserved.
  b.rider = 1;
  const ball = new T.SphereGeometry(1, small ? 6 : 9, small ? 4 : 6);
  const oval = (c, y, w, h, x = -0.89) => b.add(ball, c, V(x, y, 0), V(w, h, w), new T.Quaternion());
  oval(0x823d2d, 0.87, 0.22, 0.4); oval(0xb77650, 1.33, 0.136, 0.17);
  oval(0x301e18, 1.41, 0.15, 0.12, -0.915);
  for (const k of [-0.1, 0.1]) {
    rod(ink, V(-0.92, 0.63, k), V(-0.43, 0.56, k), 0.097);
    rod(ink, V(-0.43, 0.56, k), V(-0.33, 0.13, k), 0.085);
    box(seal, -0.26, 0.13, k, 0.29, 0.12, 0.15);
    rod(0x823d2d, V(-0.88, 1.09, k * 1.95), V(-0.76, 0.76, k * 2), 0.07);
    rod(0x823d2d, V(-0.76, 0.76, k * 2), V(-0.47, 0.72, k), 0.062);
  }
  return b.finish();
}

function finish(lamps, cars = false, clear = false) {
  const m = new T.MeshStandardMaterial({ vertexColors: true, roughness: 0.42,
    metalness: 0.24, transparent: clear || cars, side: T.FrontSide, depthWrite: !clear });
  m.customProgramCacheKey = () => cars ? "cable-cars" : "cable-metal";
  m.onBeforeCompile = sh => {
    sh.uniforms.driveLamp = lamps;
    sh.vertexShader = "attribute vec3 part; varying float lit;\n" +
      (cars ? "attribute vec3 motion;\n" : "") + sh.vertexShader.replace("#include <begin_vertex>", `
      #include <begin_vertex>
      lit = part.y;
      ${cars ? `
      transformed.z += part.x * motion.x;
      // Keep the grip on the rope when the suspended body sways.
      vec3 vertical = vec3(instanceMatrix[0].y, instanceMatrix[1].y, instanceMatrix[2].y);
      transformed += (vertical - vec3(0.,1.,0.)) * ${hanger} * smoothstep(3.2,5.7,position.y);
      if (position.y > 5.88) transformed.y -= motion.y * position.z;
      if (part.z > .5 && motion.z < .5) transformed = vec3(0.);
      ` : ""}
    `);
    sh.fragmentShader = "varying float lit; uniform float driveLamp;\n" + sh.fragmentShader
      .replace("#include <emissivemap_fragment>", `
        #include <emissivemap_fragment>
        totalEmissiveRadiance += driveLamp * vec3(1.,.54,.185) * lit;
        if (diffuseColor.a < .8) {
          float edge = 1. - abs(dot(normal,normalize(vViewPosition)));
          diffuseColor.a += .34 * edge * edge;
        }
      `);
  };
  return m;
}

function pavilion(stop, b, panes, solids, winter, small) {
  const { box, rod, post } = b;
  for (const g of [b, panes, solids]) { g.base.copy(frame(stop)); }
  // The protected well continues beyond the canopy to the point where
  // even the foot of an accelerating cabin is clear of a passer-by.
  solids.box(ink, 0, 1.5, -2.2, 9.24, 4.6, 20.4);
  const arch = x => 7.53 - 0.016 * x * x;
  for (const k of [-1, 1]) {
    const x = 7.14 * k;
    for (const z of [-5.6, -2.1, 2.1, 6.6]) {
      post(pine, x, z, -0.55, 6.72, 0.122, 0.082, 12);
      post(stone, x, z, -0.6, 0.49, 0.224, 0.194);
      post(brass, x, z, 0.49, 0.58, 0.158);
      solids.box(ink, x, 1.8, z, 0.36, 5, 0.36);
      for (const j of [-1, 1]) {
        rod(pine, V(x, 4.6, z), V(x - k * 0.62, 6.62, z + j * 1.25), 0.06);
      }
      rod(pine, V(x, 4.3, z), V(x - k * 2.15, 6.81, z), 0.095, 0.059);
    }
    for (const [z, d] of [[-3.85, 3.5], [4.35, 4.5]]) {
      panes.box(glass, x, 1.58, z, 0.018, 2.94, d, 0, 0.19);
      solids.box(ink, x, 1.38, z, 0.09, 3.6, d);
      for (const h of [0.2, 1.12, 3.07]) { box(h === 1.12 ? brass : ink, x, h, z, 0.083, 0.074, d); }
      box(ink, x, 1.6, z, 0.06, 2.87, 0.053);
    }
    box(pine, x, 6.47, 0.5, 0.23, 0.24, 14.4);
    box(brass, x, 6.37, 0.5, 0.25, 0.035, 14.44);
    for (const z of [-4, 0, 4]) {
      post(ink, x - 0.87 * k, z, 4.94, 6.83, 0.032);
      post(pine, x - 0.87 * k, z, 4.88, 5.06, 0.36, 0.1, 16);
      post(light, x - 0.87 * k, z, 4.84, 4.89, 0.295, 0.31, 16);
    }
    // Marble threshold and a ribbed brass strip along the open boarding bay.
    box(stone, k * 4.8, -0.23, 0, 0.56, 0.59, 5.3);
    for (const edge of [4.63, 4.83]) { box(brass, k * edge, 0.078, 0, 0.068, 0.022, 5.28); }
    for (const [z, d] of [[-7.4, 9.5], [5.38, 5.36]]) {
      box(pine, k * 4.65, 1, z, 0.085, 0.086, d);
      box(brass, k * 4.65, 1.06, z, 0.06, 0.034, d);
      box(pine, k * 4.65, 0.34, z, 0.061, 0.067, d);
      for (let i = 0; i <= 5; i++) { post(ink, k * 4.65, z + d * (i / 5 - 0.5), -0.6, 1, 0.043); }
    }
    for (const x of [2.79, 3.68]) { box(ink, k * x, 5.82, -0.22, 0.15, 0.27, 6.65); }
    for (let z = -3; z <= 3.7; z += small ? 1 : 0.54) {
      rod(steel, V(k * 2.92, 5.81, z), V(k * 3.58, 5.81, z), 0.19);
    }
    for (let z = -5.4; z < 7.5; z += 2.1) {
      box(pine, k * 6.1, 6.64, z, 3.4, 0.115, 0.09);
    }
    if (winter) {
      for (let i = 0; i < 32; i++) {
        const bead = t => V(k * 7.91, 6.47 - 0.36 * Math.abs(sin(PI * t / 8)), t * 0.46 - 6.9);
        rod(pine, bead(i), bead(i + 1), 0.065, 0.065, 5);
        const p = bead(i);
        post(i % 4 ? light : 0xb32c18, p.x, p.z, p.y - 0.14, p.y, 0.068, 0.048, 6);
      }
    }
  }
  for (const h of [0.4, 1]) { box(pine, 0, h, 8.03, 9.36, 0.073, 0.075); }
  for (let i = -3; i <= 3; i++) { post(pine, i * 1.54, 8.03, -0.6, 1, 0.047); }
  // A thin barrel vault with a pair of open slots for the rising ropes.
  for (let i = -10; i < 10; i++) {
    const x = (i + 0.5) * 0.8, short = Math.abs(x) < 4.8;
    const z = short ? 2.37 : 0.45, d = short ? 11.06 : 14.9;
    const tilt = new T.Quaternion().setFromAxisAngle(V(0, 0, 1), -0.032 * x);
    const rib = (y, h, w, c, z0 = z, depth = d) =>
      b.add(new T.BoxGeometry(), c, V(x, arch(x) + y, z0), V(w, h, depth), tilt);
    rib(0, 0.14, 0.84, winter ? snow : 0x51776e);
    rib(0.084, 0.04, 0.033, winter ? snow : pine);
    rib(-0.11, 0.12, 0.842, pine, 7.84, 0.16);
    rib(-0.156, 0.035, 0.842, brass, 7.94, 0.085);
    for (const j of [-3, 1, 5.5]) { rib(-0.2, 0.33, 0.84, pine, j, 0.16); }
  }
  post(ink, 0, 3, -0.6, 5.64, 0.56, 0.37, 16);
  post(brass, 0, 3, 4.8, 5.08, 0.68, 0.68, 16);
  post(pine, 0, 3, 5.06, 6.27, 1.22, 1.22, 24);
  for (let i = 0; i < 24; i++) {
    const a = i * PI / 12;
    box(steel, sin(a) * 1.22, 5.54, 3 + cos(a) * 1.22, 0.12, 0.76, 0.1, a);
  }
  for (const d of [-1, 1]) {
    box(pine, d * 7.13, 3.77, 0, 0.18, 1.03, 4.34);
    for (const h of [3.28, 4.26]) { box(brass, d * 7.13, h, 0, 0.21, 0.042, 4.34); }
  }
}

function towers(rope, b, solids, small) {
  const { rod, post, box } = b, start = rope.stations[0];
  for (const [s, y, floor] of rope.supports) {
    const p = start.at(s), h = floor + hanger - y;
    b.base.copy(frame({ ...p, y }, start.angle)); solids.base.copy(b.base);
    solids.box(stone, 0, 0.9, 0, 2.3, 4, 2.3);
    post(stone, 0, 0, -1.5, 1, 1.34, 1.14, 12);
    post(ink, 0, 0, 1, 1.18, 1.1, 1.1, 16);
    post(steel, 0, 0, 1, h - 1, 0.92, 0.38, 16);
    for (let i = 5; i < h - 2; i += 7) {
      const r = 1 - 0.54 * i / h;
      post(pine, 0, 0, i, i + 0.16, r, r);
    }
    box(ink, 0, h - 0.99, 0, 8.78, 0.44, 0.89);
    box(brass, 0, h - 0.84, 0, 8.79, 0.069, 0.91);
    for (const k of [-1, 1]) {
      rod(steel, V(0, h - 4.8, 0), V(k * 3.95, h - 1, 0), 0.155);
      const x = k * 3.25;
      const arm = z => V(x, h - 0.54 + rope.height(s - z) - floor, z);
      for (const j of [-1, 1]) { rod(pine, arm(0), arm(j * 2.3), 0.2); }
      for (let i = -4; i <= 4; i++) {
        const p = arm(0.52 * i);
        rod(ink, V(x - 0.17, p.y + 0.31, p.z), V(x + 0.17, p.y + 0.31, p.z), 0.226, 0.226, 12);
        if (!small) { rod(steel, V(x - 0.18, p.y + 0.31, p.z), V(x + 0.18, p.y + 0.31, p.z), 0.126); }
      }
    }
  }
  b.base.identity();
  for (const w of [-3.25, 3.25]) {
    const at = s => { const p = start.at(s, w); return V(p.x, rope.height(s) + hanger, p.z); };
    let prev = at(-3);
    for (let i = 0; i < rope.spans.length; i++) {
      const a = rope.spans[i - 1]?.[0] ?? -3, end = rope.spans[i][0];
      const steps = i ? Math.ceil((end - a) / (small ? 17 : 9)) : 1;
      for (let k = 1; k <= steps; k++) {
        const p = at(a + (end - a) * k / steps);
        rod(seal, prev, p, 0.043, 0.043, 5);
        prev = p;
      }
    }
    rod(seal, prev, at(rope.length + 3), 0.043, 0.043, 5);
  }
}

function wheel() {
  const b = batch();
  for (let i = 0; i < 48; i++) {
    const angle = i * PI / 24;
    const at = r => V(r * sin(angle), 0, r * cos(angle));
    const p = at(3.22);
    b.box(pine, p.x, 0, p.z, 0.45, 0.32, 0.19, angle);
    b.box(brass, p.x, -0.17, p.z, 0.44, 0.042, 0.2, angle);
    if (!(i % 4)) { b.rod(ink, at(0), p, 0.106); }
  }
  return b.finish();
}

function sign(name, keep) {
  const canvas = document.createElement("canvas");
  canvas.width = 768; canvas.height = 160;
  const c = canvas.getContext("2d");
  c.fillStyle = "#073532"; c.fillRect(0, 0, 768, 160);
  c.strokeStyle = c.fillStyle = "#ffda8f"; c.lineWidth = 6;
  c.beginPath(); c.moveTo(24, 44); c.lineTo(142, 18); c.moveTo(84, 31); c.lineTo(84, 60);
  c.roundRect(34, 60, 100, 74, 16); c.stroke();
  c.fillRect(36, 109, 94, 15); c.fillRect(80, 61, 6, 52);
  c.textAlign = "center"; c.font = "bold 70px Georgia"; c.fillStyle = "#fff8df";
  c.fillText(name.toUpperCase(), 452, 106, 536);
  const map = new T.CanvasTexture(canvas); map.colorSpace = T.SRGBColorSpace;
  keep(map);
  return new T.MeshBasicMaterial({ map });
}

// Follow the surveyed ground at the edges. A shallow stone apron takes up
// the crossfall of the square, so the sill is flush with the moving floor.
function forecourts(stations, paving, frame, compact) {
  const xyz = [], color = [], faces = [], paint = new T.Color();
  const n = compact ? 36 : 64, stride = n + 1;
  for (const stop of stations) {
    const points = [], raised = [], first = xyz.length / 3;
    for (let i = 0; i <= n; i++) {
      for (let j = 0; j <= n; j++) {
        const x = 20 * j / n - 10, s = 20 * i / n - 10;
        const p = stop.at(s, x), a = Math.abs(x);
        const v = V(p.x, stop.y, p.z).applyMatrix4(frame);
        const y = paving.top(v.x, v.z) - frame.elements[13];
        const ground = Number.isFinite(y) && Math.abs(y - stop.y) < 1.6 ? y : stop.y;
        const edge = Math.min(8.5 - a, 8.5 - Math.abs(s));
        const slab = a >= 4.45 && edge >= 0;
        const k = T.MathUtils.smoothstep(edge, 0, 3.8) * T.MathUtils.smoothstep(a, 2.25, 4.45);
        const level = ground + 0.018 + k * Math.max(0, stop.y + 0.044 - ground);
        xyz.push(p.x, level, p.z);
        raised.push(slab && Number.isFinite(y) && k > 0);
        points.push(V(p.x, level, p.z).applyMatrix4(frame));
        let shade = T.MathUtils.smoothstep(edge, -1.45, 2.5);
        for (const z of [-5.6, -2.1, 2.1, 6.6]) {
          shade += Math.exp(-2.6 * ((a - 7.14) ** 2 + (s + z) ** 2));
        }
        paint.set(slab ? 0xad9981 : 0x211d24).multiplyScalar(1 - Math.min(0.62, 0.34 * shade));
        color.push(paint.r, paint.g, paint.b, slab ? Math.min(0.92, edge * 1.8) : Math.min(0.6, shade * 0.36));
      }
    }
    function tri(a, b, c) {
      faces.push(first + a, first + b, first + c);
      if (raised[a] || raised[b] || raised[c]) { paving.add(points[a], points[b], points[c]); }
    }
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < n; j++) {
        const a = i * stride + j;
        tri(a, a + 1, a + stride);
        tri(a + 1, a + stride + 1, a + stride);
      }
    }
  }
  const g = new T.BufferGeometry();
  g.setAttribute("position", new T.Float32BufferAttribute(xyz, 3));
  g.setAttribute("color", new T.Float32BufferAttribute(color, 4));
  g.setIndex(faces); g.computeVertexNormals();
  return g;
}

export function build(line, group, { keep, winter, compact, lamps }) {
  const rope = ropeway(line), root = new T.Group();
  root.name = "Cable"; group.add(root);
  const metal = finish(lamps), green = finish(lamps, true), glasswork = finish(lamps, false, true);
  const b = batch(), panes = batch(), solids = batch(), wheels = [];
  const drive = wheel();
  function mesh(geometry, material, n = 0) {
    const o = n ? new T.InstancedMesh(geometry, material, n) : new T.Mesh(geometry, material);
    if (n) { o.frustumCulled = false; o.instanceMatrix.setUsage(T.DynamicDrawUsage); }
    keep(geometry); keep(material); root.add(o);
    return o;
  }
  for (const stop of rope.stations) {
    pavilion(stop, b, panes, solids, winter, compact);
    const rotor = mesh(drive, metal);
    const p = stop.at(-3);
    rotor.position.set(p.x, stop.y + hanger, p.z); wheels.push(rotor);
    const board = mesh(new T.PlaneGeometry(4.29, 0.89), sign(stop.name, keep), 2);
    for (const k of [-1, 1]) {
      board.setMatrixAt(+(k > 0), frame(stop).multiply(new T.Matrix4()
        .makeRotationY(k * PI / 2).setPosition(7.24 * k, 3.77, 0)));
    }
  }
  towers(rope, b, solids, compact);
  mesh(b.finish(), metal);
  mesh(panes.finish(), glasswork);
  const fleet = [false, true].map(close => {
    const g = carBody(close, winter, compact);
    g.setAttribute("motion", new T.InstancedBufferAttribute(new Float32Array(3 * rope.count), 3));
    return mesh(g, green, rope.count);
  });
  const solid = new T.Mesh(solids.finish(), metal);
  const pose = new T.Matrix4(), rotation = new T.Euler();
  const play = cableSound();
  let hum = 0, sliding = false;
  function show(time, eye, booked) {
    hum = 0; sliding = false;
    if (eye) {
      for (const s of rope.stations) {
        hum = Math.max(hum, 1 - Math.hypot(eye.x - s.x, eye.y - s.y, eye.z - s.z) / 32);
      }
    }
    for (const w of wheels) { w.rotation.y = 0.208 * time; }
    for (const m of fleet) { m.count = 0; }
    for (let id = 0; id < rope.count; id++) {
      const c = rope.cabin(time, id);
      const near = booked === id || (eye && Math.hypot(eye.x - c.x, eye.y - c.y, eye.z - c.z) < (compact ? 52 : 92));
      if (hum && c.door > 0 && c.door < 1 && Math.hypot(c.x - eye.x, c.z - eye.z) < 9) { sliding = true; }
      const m = fleet[near ? 1 : 0], i = m.count++;
      rotation.set(-c.tilt, c.angle + PI, c.roll, "YXZ");
      m.setMatrixAt(i, pose.makeRotationFromEuler(rotation).setPosition(c.x, c.y, c.z));
      m.geometry.attributes.motion.setXYZ(i, c.door * 0.64, c.slope * (c.end ? -1 : 1),
        id % 4 === 1 && id !== booked ? 1 : 0);
    }
    for (const m of fleet) {
      m.instanceMatrix.needsUpdate = true;
      m.geometry.attributes.motion.needsUpdate = true;
    }
  }
  show(0);
  let time = 0, trip = null;
  const stations = rope.stations;
  function local(p) { return V(p.x, p.y || 0, p.z).applyMatrix4(group.matrix); }
  return { rope, root, show, solid,
    pave(paving) {
      const floor = new T.MeshStandardMaterial({ vertexColors: true, transparent: true, depthWrite: false,
        polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
      mesh(forecourts(stations, paving, group.matrix, compact), floor).renderOrder = -2;
    },
    register(add, goals) {
      for (const stop of stations) {
        const p = local(stop.platform);
        add("cable", p.x, p.z, group.rotation.y + stop.angle, 0.42, 0.38,
          { station: stop.index, stopName: stop.name });
      }
      goals.push("cable");
    },
    get trip() { return trip; },
    listen(ctx, bus) { play(ctx, bus, trip?.state, hum, sliding, rope.supports); },
    board(stop, walk, city, street, reduced) {
      const point = city.local(walk.x, walk.z);
      const start = V(point.x, city.floor(walk.x, walk.z), point.z).applyMatrix4(group.matrix.clone().invert());
      function world(p) {
        const v = local(p);
        const point = city.world(v.x, v.z);
        if (p.ground) { v.y += (city.floor(point.x, point.z) - 0.07 - v.y) * p.ground; }
        return { ...point, y: v.y, yaw: p.angle + group.rotation.y + city.angle };
      }
      walk.put(walk.x, walk.z);
      trip = takeLift(rope, time, stop, walk, start, world, street);
      if (reduced) { trip.finish(); trip = null; }
    },
    leave(interrupted) { trip?.finish(interrupted); trip = null; },
    carry(dt, gait) {
      time += dt;
      if (!trip.step(time, dt, gait)) { trip = null; }
    },
    frame(dt, reduced, eye) {
      if (!trip && !reduced) { time += dt; }
      show(time, eye, trip?.id);
    },
    dispose() {
      for (const o of root.children) { if (o.isInstancedMesh) { o.dispose(); } }
      solid.geometry.dispose(); root.removeFromParent();
    },
  };
}
