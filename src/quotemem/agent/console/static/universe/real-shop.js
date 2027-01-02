/* A shop behind a front of a real place (real-places.js names its door and windows; imported by
   real.js with the place). Everything here works from that record.

   openFront(place, mesh): the awnings and panes round the door leave the place's own mesh.
   createShop({ place, city, world, api, look }) → { frame(dt, walk), settle() (its walls and
   door join the street, once its ground is in), inside, leave(), takeView()
   (the way the view turns once after a move), undress(who) (another figure takes their place),
   pavement() (where a walk saved inside goes on), onMap(out), says (what the assistant is saying:
   { who, text, why, side }), staff (where they stand), dispose() }: the front in the street, the way in
   and out, what the pieces and the assistant (real-shop-staff.js) say, who has what on.

   The hall (real-shop-room.js) and the memories' answer are fetched when a walker comes near the
   door and go again later. An answer holds ids only: a memory is looked up when its card is
   drawn, and a pick goes when one of its memories is gone.

   What somebody has put on stays on: out of the door, after the walk and when the page is loaded
   again, until it is put back or one of the memories behind it is gone. */

import * as THREE from "./three.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { t, getLang, onLang, memoryDate } from "./i18n.js";
import { createGuests, roster } from "./real-shop-guests.js";

const NEAR = 45, FAR = 70, KEEP_S = 60; // m from the door; how long an empty hall waits
const DIM = 0.28; // how much of its light somebody keeps who is not meant (real.js shade)
const SOON = 30; // days: a birthday this near comes first in the list
const BOARD = 0.66; // m: the name's board over the doorway
const { min, max, sin, cos, exp, hypot, PI } = Math;
const BOTH = [-1, 1];

/* Building ---- */
// Collects faces into one geometry: a colour for each corner, uv in metres.
export function mason(linear = false) {
  const pos = [], nor = [], uv = [], col = [], idx = [], tint = new THREE.Color();
  const p = new THREE.Vector3(), e = new THREE.Vector3(), f = new THREE.Vector3();
  function corner(at, n, u, v, hex, shade = 1) {
    tint.set(hex);
    if (!linear) { tint.convertLinearToSRGB(); }
    pos.push(...at); nor.push(...n); uv.push(u, v);
    col.push(tint.r * shade, tint.g * shade, tint.b * shade);
  }
  // from corner o along a and b, seen from where a × b points; step: m between corners, for light
  function face(o, a, b, hex, { step = 0, shade } = {}) {
    e.fromArray(a); f.fromArray(b);
    const la = e.length(), lb = f.length(), n = p.crossVectors(e, f).normalize().toArray();
    const [i, j] = [la, lb].map((l) => (step ? max(1, Math.round(l / step)) : 1));
    const from = pos.length / 3;
    for (let k = 0; k < (i + 1) * (j + 1); k++) {
      const x = k % (i + 1), y = (k - x) / (i + 1), u = x / i, v = y / j, q = from + k;
      corner(o.map((c, m) => c + a[m] * u + b[m] * v), n, u * la, v * lb, hex, shade?.(u, v));
      if (x < i && y < j) { idx.push(q, q + 1, q + i + 2, q, q + i + 2, q + i + 1); }
    }
  }
  // x, z: its middle, y: its underside; not: the sides nobody sees, of "lrudfb"
  function box(x, y, z, w, h, d, hex, { not = "", ...o } = {}) {
    const l = x - w / 2, r = l + w, b = z - d / 2, a = b + d, up = [0, h, 0], i = [w, 0, 0];
    for (const [side, ...at] of [["f", [l, y, a], i, up], ["b", [r, y, b], [-w, 0, 0], up],
      ["l", [l, y, b], [0, 0, d], up], ["r", [r, y, a], [0, 0, -d], up],
      ["u", [l, y + h, a], i, [0, 0, -d]], ["d", [l, y, b], i, [0, 0, d]]]) {
      if (!not.includes(side)) { face(...at, hex, o); }
    }
  }
  // points [radius, height] from below, turned about the upright through x, z
  function turn(x, y, z, points, hex, n = 14) {
    const from = pos.length / 3;
    points.forEach(([r, h], i) => {
      const q = points[max(0, i - 1)], s = points[min(points.length - 1, i + 1)];
      const dr = s[0] - q[0], dh = s[1] - q[1], l = hypot(dr, dh) || 1;
      for (let k = 0; k <= n; k++) {
        const w = k / n * 2 * PI, c = from + i * (n + 1) + k, d = c - n - 1;
        corner([x + r * sin(w), y + h, z + r * cos(w)], [sin(w) * dh / l, -dr / l, cos(w) * dh / l],
          w * r, h, hex);
        if (i && k < n) { idx.push(d, d + 1, c + 1, d, c + 1, c); }
      }
    });
  }
  const ball = (x, y, z, r, hex, n = 10) => turn(x, y - r, z, Array.from({ length: n / 2 + 1 },
    (_, i) => [r * sin(i * PI * 2 / n) + 1e-4, r - r * cos(i * PI * 2 / n)]), hex, n);
  function geometry() {
    const g = new THREE.BufferGeometry();
    for (const [name, list, size] of [["position", pos, 3], ["normal", nor, 3], ["uv", uv, 2],
      ["color", col, 3]]) { g.setAttribute(name, new THREE.Float32BufferAttribute(list, size)); }
    g.setIndex(idx);
    g.computeBoundingSphere();
    return g;
  }
  return { face, box, turn, ball, geometry };
}

// The shop's name in wide capitals, as a picture of their shape.
export function lettering(name, width, color) {
  const canvas = document.createElement("canvas"), g = canvas.getContext("2d");
  canvas.width = 1024; canvas.height = 96;
  Object.assign(g, { font: "500 74px Didot, 'Bodoni MT', 'Playfair Display', Georgia, serif",
    textAlign: "center", textBaseline: "middle", fillStyle: "white" });
  g.fillText([...name.toUpperCase()].join("\u200a\u2009"), 512, 52, 1010);
  const alphaMap = new THREE.CanvasTexture(canvas);
  alphaMap.anisotropy = 8;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, width * 96 / 1024),
    new THREE.MeshBasicMaterial({ color, alphaMap, transparent: true, depthWrite: false }));
  mesh.renderOrder = 1;
  return mesh;
}

/* What is seen through a door: a picture taken once in the doorway, laid on the box behind it, so
   that it shifts as a real room does. lo, hi: that box, in the front's own metres. */
export function vista(lo, hi, dusk) {
  const value = (v) => ({ value: v });
  return new THREE.ShaderMaterial({
    uniforms: { uShot: value(null), uView: value(new THREE.Matrix4()),
      uBack: value(new THREE.Matrix4()), uGain: value(0), uLo: value(new THREE.Vector3(...lo)),
      uHi: value(new THREE.Vector3(...hi)), uDusk: value(new THREE.Color(dusk)) },
    vertexShader: `uniform mat4 uBack; varying vec3 vP; varying vec3 vE;
      void main() { vP = position; vE = (uBack * vec4(cameraPosition, 1.0)).xyz;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `uniform sampler2D uShot; uniform mat4 uView; uniform float uGain;
      uniform vec3 uLo; uniform vec3 uHi; uniform vec3 uDusk;
      varying vec3 vP; varying vec3 vE;
      void main() {
        vec3 d = normalize(vP - vE) + 1e-5, k = (mix(uLo, uHi, step(0.0, d)) - vP) / d;
        vec3 h = vP + d * min(min(k.x, k.y), k.z);
        vec4 q = uView * vec4(h, 1.0);
        vec2 s = clamp(q.xy / max(q.w, 1e-3) * 0.5 + 0.5, -2.0, 3.0);
        // past its sides the picture goes on as in a mirror
        s = vec2(abs(s.x - 2.0 * floor(s.x * 0.5 + 0.5)), clamp(s.y, 0.004, 0.996));
        // (along the glass one sees its sheen, not a picture drawn out to streaks)
        float gain = uGain * smoothstep(0.12, 0.5, abs(d.z));
        gl_FragColor = vec4(mix(uDusk * (0.35 + 0.8 * smoothstep(0.0, 7.0, h.y)),
          texture2D(uShot, s).rgb, gain), 1.0);
        #include <colorspace_fragment>
      }`,
    toneMapped: false,
  });
}

/* The front ---- */
export function openFront({ door, windows }, mesh) {
  const a = door.yaw * PI / 180, nx = sin(a), nz = -cos(a), v = new THREE.Vector3();
  const end = max(...windows.map((w) => w.u + w.width / 2)) + 0.2, start = -door.width / 2 - 0.2;
  const { attributes: { position }, index } = mesh.geometry;
  if (!index) { return 0; }
  mesh.updateWorldMatrix(true, false);
  const depth = new Map(); // of each corner before the front, m; NaN: elsewhere
  const read = (i) => {
    if (!depth.has(i)) {
      v.fromBufferAttribute(position, i).applyMatrix4(mesh.matrixWorld);
      const x = v.x - door.e, z = v.z + door.n, y = v.y - door.y;
      const u = x * nz - z * nx, d = x * nx + z * nz;
      // (a cornice runs on over the next front in one piece)
      depth.set(i, u > start && u < end + (y > door.height - 0.2 ? 5 : 0) && y > -0.15 &&
        y < door.height + 0.6 && d > -0.45 && d < 1.8 ? d : NaN);
    }
    return depth.get(i);
  };
  let cut = 0;
  for (let i = 0; i + 2 < index.count; i += 3) {
    const d = max(...[0, 1, 2].map((k) => read(index.getX(i + k))));
    if (d > 0.1 || d < -0.25) {
      index.setX(i + 1, index.getX(i)); index.setX(i + 2, index.getX(i));
      cut += 1;
    }
  }
  if (cut) { index.needsUpdate = true; }
  return cut;
}

const LACQUER = 0x12251f, STONE = 0xd9cfbb, BRASS = 0xb98a45, BRONZE = 0x6b4d2a, IRON = 0x4a3a24;
function buildFront({ door, windows, name }, air) {
  const root = new THREE.Group(), display = new THREE.Group();
  const [stone, metal, glow, leaves, panes, pool, hard] =
    Array.from({ length: 7 }, () => mason(true));
  const H = door.height, W = door.width / 2, wall = -0.36, D = 1.05, T = 2.62; // D, T: a leaf
  const last = windows.at(-1), end = last.u + last.width / 2 + 0.45;
  const mid = (W + end) / 2 + 0.2, span = end - W, flat = { not: "bd" }, open = { not: "b" };
  // the board over the windows, with its mouldings, and the piers between the bays
  stone.box(mid, H, 0.02, span + 0.2, BOARD, 0.28, LACQUER, open);
  stone.box(mid, H + BOARD, 0.05, span + 0.3, 0.09, 0.44, STONE, open);
  for (const y of [0.05, BOARD - 0.07]) {
    metal.box(mid, H + y, 0.165, span + 0.1, 0.018, 0.012, BRASS);
  }
  const edges = [W + 0.24, ...windows.flatMap((w) => [w.u - w.width / 2, w.u + w.width / 2]), end];
  for (let i = 0; i < edges.length; i += 2) {
    const w = edges[i + 1] - edges[i], x = edges[i] + w / 2;
    stone.box(x, 0, -0.1, w, H, 0.5, LACQUER, flat);
    stone.box(x, 0, 0.17, w + 0.03, 0.34, 0.06, 0x2a2c2a, flat);
    for (const s of w > 0.3 ? BOTH : []) {
      metal.box(x + s * (w / 2 - 0.09), 0.5, 0.152, 0.014, H - 0.75, 0.01, BRASS);
    }
  }
  const fall = (u, v, a, b, at) => exp(-(((u - 0.5) * a) ** 2) - ((v - at) * b) ** 2);
  for (const { u, width: w } of windows) {
    const sill = 0.42, l = u - w / 2, back = wall - 1, h = H - sill, deep = back - 0.08;
    stone.box(u, 0, -0.06, w, sill, 0.42, LACQUER, { not: "bdlr" });
    metal.box(u, sill, 0, w, 0.04, 0.34, BRASS, flat);
    metal.box(u, H - 0.07, -0.08, w, 0.07, 0.07, BRASS);
    for (const s of BOTH) { metal.box(u + s * (w / 2 - 0.03), sill, -0.08, 0.06, h, 0.07, BRASS); }
    // the lit box behind the pane: a drape in folds, brighter under its lamp
    glow.face([l, sill, back], [w, 0, 0], [0, h, 0], 0xb0805a, { step: 0.06, shade: (x, y) =>
      (0.3 + 0.7 * fall(x, y, 2.3, 1.7, 0.7)) * (0.86 + 0.14 * sin(x * w * 34)) });
    const side = (x, z, d, k) => glow.face([x, sill, z], [0, 0, d], [0, h, 0], 0x7d5a3c,
      { step: 0.4, shade: (a, b) => 0.4 + 0.5 * b * (k ? 1 - a : a) });
    side(l, 0.08, deep, 0); side(l + w, back, -deep, 1);
    glow.face([l, sill, 0.08], [w, 0, 0], [0, 0, deep], 0xc7ae8d, { step: 0.3,
      shade: (x, y) => 0.4 + 0.75 * fall(x, y, 2.6, 2.4, 0.5) });
    glow.face([l, H, back], [w, 0, 0], [0, 0, 0.1 - back], 0xe6cda6);
    panes.face([l, sill, -0.09], [w, 0, 0], [0, h, 0], 0xffffff);
  }
  // the door: a stone portal with a lantern and a clipped tree on each side, two bronze leaves
  for (const s of BOTH) {
    const x = s * (D + 0.42), z = 0.82, y = 0.5;
    stone.box(x, 0, -0.05, 0.84, H + 0.12, 0.62, STONE, flat);
    stone.box(x, 0, 0.28, 0.9, 0.42, 0.1, 0xb9ae99, flat);
    for (const d of [-0.22, 0, 0.22]) {
      stone.box(x + d, 0.56, 0.262, 0.09, H - 1, 0.014, 0xc6bba6, flat);
    }
    stone.box(x, H - 0.3, 0.28, 0.92, 0.1, 0.12, STONE, open);
    metal.box(x, 2.32, 0.36, 0.05, 0.05, 0.2, IRON);
    metal.turn(x, 1.86, y, [[0.02, 0], [0.085, 0.03], [0.09, 0.05]], IRON, 6);
    metal.turn(x, 2.2, y, [[0.12, 0], [0.1, 0.05], [0.03, 0.14], [0.01, 0.22]], IRON, 6);
    glow.turn(x, 1.9, y, [[0.075, 0], [0.1, 0.3]], 0xffe0ae, 6);
    for (const d of [0.035, D - 0.045]) { metal.box(s * d, 0, wall + 0.12, 0.07, T, 0.06, BRONZE); }
    metal.box(s * D / 2, 0, wall + 0.12, D, 0.3, 0.05, 0x5d4224);
    metal.box(s * D / 2, 1, wall + 0.12, D, 0.03, 0.05, BRONZE);
    metal.box(s * 0.13, 0.86, wall + 0.2, 0.028, 0.75, 0.028, BRASS);
    stone.box(s * (D + 0.01), 0, -0.05, 0.02, H + 0.1, 0.62, 0xb5aa95, flat); // the reveal
    stone.turn(x, 0, z, [[0.19, 0], [0.24, 0.42], [0.26, 0.42], [0.26, 0.47], [0.02, 0.45]],
      LACQUER, 16);
    metal.turn(x, 0.33, z, [[0.236, 0], [0.24, 0.03]], BRASS, 16);
    leaves.ball(x, 0.86, z, 0.34, 0x24391f, 26);
    leaves.ball(x, 1.36, z, 0.23, 0x2a4124, 22);
    hard.box(x, 0, z, 0.5, 1.5, 0.5, 0);
  }
  metal.box(0, T, wall + 0.12, 2 * D, 0.07, 0.08, BRONZE);
  for (let i = -3; i <= 3; i++) {
    metal.box(i * 0.3, T, wall + 0.12, 0.02, H + 0.12 - T, 0.03, BRONZE);
  }
  stone.box(0, H + 0.1, -0.05, 2 * D + 1.68, 0.5, 0.66, STONE, open);
  stone.box(0, H + 0.6, 0.02, 2 * D + 1.92, 0.1, 0.86, STONE, open);
  const b = H + 0.7, arch = (i) => { // the round gable: 4 m wide, 0.55 m high
    const a = (i / 7 - 1) * 0.537;
    return [sin(a) * 3.91, b + cos(a) * 3.91 - 3.36];
  };
  for (let i = 0; i < 14; i++) {
    const [x, y] = arch(i), [u, v] = arch(i + 1), way = [u - x, v - y, 0];
    stone.face([x, b, 0.24], [u - x, 0, 0], [0, (y + v) / 2 - b + 0.02, 0], 0xcfc4ae);
    stone.face([x, y, 0.42], way, [0, 0, -0.75], STONE);
    stone.face([x, y - 0.12, 0.42], way, [0, 0.12, 0], STONE);
  }
  stone.face([-D, 0.004, 0.26], [2 * D, 0, 0], [0, 0, wall - 0.2], 0xa79c88);
  panes.face([-D, 0, wall + 0.105], [2 * D, 0, 0], [0, H + 0.1, 0], 0xffffff);
  hard.box(end - (end + D + 0.84) / 2, 0, -0.2, end + D + 0.84, H + BOARD, 0.4, 0);
  const rough = leaves.geometry(), { position: p, color: c } = rough.attributes;
  for (let i = 0; i < p.count; i++) { // the clipped leaves are not smooth
    const [x, y, z] = [p.getX(i), p.getY(i), p.getZ(i)];
    const k = sin(x * 71 + y * 47) * sin(z * 67 + y * 31), l = 1 + 0.45 * k;
    p.setXYZ(i, x + k * 0.018, y + k * 0.02, z + k * 0.018);
    c.setXYZ(i, c.getX(i) * l, c.getY(i) * l, c.getZ(i) * l);
  }
  const own = [], add = (g, material, kind, castShadow = false) => {
    const mesh = new THREE.Mesh(g.geometry?.() ?? g,
      kind ? air(material, "shop-" + kind) : material);
    Object.assign(mesh, { castShadow, receiveShadow: Boolean(kind) });
    own.push(mesh); root.add(mesh);
    return mesh;
  };
  const lit = (o) => new THREE.MeshStandardMaterial({ vertexColors: true, ...o });
  add(stone, lit({ roughness: 0.42 }), "front", true);
  add(metal, lit({ roughness: 0.34, metalness: 0.75, side: THREE.DoubleSide }), "metal");
  add(rough, lit({ roughness: 0.95 }), "leaves", true);
  add(glow, new THREE.MeshBasicMaterial({ vertexColors: true }));
  const sight = vista([-11, 0, -15], [11, 7, 0], 0x8a5a30);
  add(new THREE.PlaneGeometry(2 * D, H + 0.1).translate(0, (H + 0.1) / 2, wall + 0.1), sight);
  add(panes, lit({ color: 0x9fb0b4, roughness: 0.06, transparent: true, opacity: 0.1,
    depthWrite: false }), "glass");
  const sign = lettering(name, min(5.6, span - 0.8), 0xe9bd74);
  sign.position.set(mid, H + BOARD / 2, 0.172);
  own.push(sign); root.add(sign, display);
  // what the lamps throw on the pavement at night
  for (const { u, width } of [{ u: 0, width: 2.6 }, ...windows]) {
    pool.face([u - width * 0.8, 0.03, 0.24], [width * 1.6, 0, 0], [0, 0, 2.1], 0xffd6a0,
      { step: 0.3, shade: (x, y) => 0.85 * (1 - y) ** 2 * max(0, sin(PI * x)) ** 1.5 });
  }
  const spill = add(pool, new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true,
    side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false,
    polygonOffset: true, polygonOffsetFactor: -3, polygonOffsetUnits: -60 }));
  spill.renderOrder = 1;
  return { root, display, sight, spill, solid: new THREE.Mesh(hard.geometry()), dispose() {
    root.removeFromParent();
    own.forEach(({ geometry, material }) => {
      geometry.dispose(); material.alphaMap?.dispose(); material.dispose();
    });
  } };
}

/* What was put aside, and what was kept on ---- */
function keeper(user) {
  const key = "quotemem.universe.shop.v1." + JSON.stringify([user]);
  let kept = {};
  try { kept = JSON.parse(QMPrefs.getItem(key)) || {}; } catch { /* a fresh start */ }
  const not = new Set([kept.not || []].flat().filter((x) => typeof x === "string"));
  let on = kept.on !== false, worn = [kept.worn || []].flat().filter((e) =>
    typeof e?.piece === "string" && typeof e.who === "string" && Array.isArray(e.ids));
  const save = () => QMPrefs.setItem(key, JSON.stringify({ on, not: [...not].slice(-200),
    ...(worn.length && { worn }) }));
  const name = (pick) => JSON.stringify([pick.piece, pick.for]);
  return {
    get on() { return on; }, set on(value) { on = value; save(); },
    get size() { return not.size; },
    refused: (pick) => not.has(name(pick)),
    refuse(pick) { not.add(name(pick)); save(); },
    clear() { not.clear(); save(); },
    get worn() { return worn; }, // [{ piece, who, ids of the memories behind it }]
    set worn(list) {
      if (JSON.stringify(list) !== JSON.stringify(worn)) { worn = list; save(); }
    },
  };
}

// what is made for `w` (an adult, a child, a dog, any person) fits `who`
const fits = (wearer, who, w) => {
  const as = wearer(who) || (who === "user" ? "adult" : null);
  return Boolean(w && as) && (w === as || (w === "any" && as !== "dog"));
};
const memIds = (p) => [p.memories, p.occasion?.memory || []].flat();
/* The picks that may be said now: a known piece that fits whom it is for, every memory still
   there, nothing put aside. */
export function shownPicks(answer, { live, wearer, refused = () => false }) {
  if (!Array.isArray(answer?.picks) || answer.ready === "off") { return []; }
  const made = new Map((answer.pieces || []).map((p) => [p.id, p.wearer]));
  return answer.picks.filter((p) => p && fits(wearer, p.for, made.get(p.piece)) &&
    p.memories?.length && memIds(p).every(live) && !refused(p));
}

// The best of each first, by turns, so that nobody takes the whole table.
export const byTurns = (lists) => Array.from({ length: max(0, ...lists.map((l) => l.length)) },
  (_, i) => lists.flatMap((l) => l.slice(i, i + 1))).flat();

export function createShop({ place, city, api, look, world }) {
  const { door } = place, { M, env, site } = world, { twin } = env;
  const kept = keeper(api?.user), front = buildFront(place, twin.season ? twin.air : (m) => m);
  const { root, spill, sight } = front, turn = door.yaw * PI / 180;
  root.position.set(door.e, door.y, -door.n);
  root.rotation.y = Math.atan2(sin(turn), -cos(turn));
  root.visible = false;
  twin.group.add(root);
  Promise.resolve().then(() => !gone && env.arrivals.bring(root)) // once the world itself is made
    .catch((error) => console.warn("The shop's front", error));

  let gone = false, way = null; // the door as the walk knows it, once the ground is in
  let shelves = [], hall = null, loading = false, shut = false, idle = 0;
  let inside = false, wanted = false, view = null;
  let asked = 0, clock = 0, laid = null, dressedIds = [], cardIds = [], openCard = null;
  const answers = new Map(), asking = new Map(), checking = new Set(), looked = new Set();
  // whom the shop shows its pieces for: "" for whoever the memories speak for, "all" for the
  // friends in here, or one id; `chosen`: the user said so
  let whom = "", chosen = false;
  // the walk that was asked "Going in alone?", and the question while it is open
  let walked = null, asks = null;
  // what is on: piece → { who, person, place, ids of the memories behind it }; without `person`
  // it waits for their figure
  const worn = new Map(kept.worn.map(({ piece, who, ids }) => [piece, { who, ids, person: null }]));
  let unfit = new WeakMap(); // figure → the pieces that could not be put on it
  // trying: { who, person, place } while a piece is made to measure; shown: who is looked at in one
  let wear = null, wearWait = null, wearOff = false, wearTurn = 0, trying = null, shown = null;
  let liveNote = null, poseAt = null, scrap = null, dressing = false;
  // this visit's talk: the idea the guest was met with, who has just put what on, and where the
  // guest stood when something was said last
  let tour = {};
  const personOf = (w) => world.person(w);
  const v = new THREE.Vector3();
  const spot = (x, z, yaw = 0) => { // the front's own metres to the site's
    const p = site.worldToLocal(root.localToWorld(v.set(x, 0, z)));
    return { x: p.x, y: p.y, z: p.z, yaw };
  };
  // once, as soon as the ground is in: its walls and its door are then part of the street
  function settle() {
    if (way || gone || !twin.gridReady) { return; }
    root.updateWorldMatrix(true, false);
    const at = spot(0, 0.1), yaw = Math.atan2(spot(0, 9).x - at.x, spot(0, 9).z - at.z);
    way = { at, yaw, out: spot(0, 1.9, yaw) };
    city.stonework.mesh(front.solid, { base: at.y,
      parent: site.matrixWorld.clone().invert().multiply(root.matrixWorld) });
    front.solid.geometry.dispose();
    city.add("shop", at.x, at.z, yaw, door.width / 2 - 0.4, 0.2, {
      label: () => place.name + (shut ? " · " + t("real.shop.shut")
        : wanted ? " · " + t("real.shop.opening") : ""),
      // the first time in a walk that the user goes in alone, there is a question
      use() {
        if (shut) { return null; }
        build();
        if (shut) { return null; }
        const visit = world.visit, first = walked !== visit && !world.street.companions().length;
        if (!first || !everybody().length) { come(); return null; }
        asks = { ticks: new Set() };
        return doorCard();
      },
      after() { // E once more, or a button of the card
        walked = world.visit;
        if (shut) { asks = null; return; }
        for (const id of asks?.ticks ?? []) { world.street.accompany(world.body(id)); }
        come();
      },
    });
    city.offer("shop");
  }

  const come = () => { asks = null; wanted = !shut; if (hall) { enter(); } };

  /* Who is here */
  const toWalk = (p) => ({ ...city.world(p.x, p.z), yaw: p.yaw + city.angle });
  // n places before the windows and beside the door, clear of the doorway, the road and each other
  function pavement(n, first = []) {
    const found = [], end = place.windows.at(-1).u + 1.6;
    const add = (p) => {
      if (city.open(p.x, p.z, 0.34) && !city.onRoad(p.x, p.z, 0.5) &&
          found.every((o) => hypot(o.x - p.x, o.z - p.z) > 0.95)) { found.push(p); }
    };
    first.forEach(add);
    for (const [z, from, step] of [[1.3, 1.75, 1.15], [2.35, 2.2, 1.3], [3.3, 2.7, 1.4]]) {
      for (let x = from; x < end && found.length < n; x += step) {
        for (const s of x < 5 ? BOTH : [1]) {
          add(toWalk(spot(s * x + 0.2 * sin(x * 7 + z), z + 0.14 * sin(x * 5),
            way.yaw + PI + 0.7 * sin(x * 3 + z) * (z > 2 ? 1 : 0.6))));
        }
      }
    }
    if (!found.length && n > 0) { found.push(toWalk(way.out)); }
    return found.slice(0, n);
  }
  const guests = createGuests({ street: world.street, seen: world.seen, waiting: pavement,
    doorway: () => toWalk(hall.doorway), changed: () => {
      if (worn.size) { checkWorn(0, world.visit?.walk); }
      if (!chosen) { auto(); }
      renew();
    }, moved: () => openCard?.() });
  const here = () => guests.members.map((b) => b.id);
  function auto() {
    const ids = here();
    whom = ids.length > 1 ? "all" : ids[0] ?? ""; chosen = false;
  }
  // Everybody the memories shown now know: who has a birthday soon, then who is known best
  function everybody() {
    const days = new Map((answers.get("")?.people || []).map((p) => [p.id, p.days]));
    const soon = ({ id }) => (days.get(id) <= SOON ? days.get(id) : SOON + 1);
    return world.folk().map((p) => ({ ...p, days: days.get(p.id) }))
      .sort((a, b) => soon(a) - soon(b) || b.known - a.known || a.name.localeCompare(b.name));
  }
  const birthday = ({ days }) => (days === undefined ? "" : days > 1
    ? t("real.shop.birthday", { n: days }) : t("real.shop.birthday" + days));

  /* The memories' answer */
  const live = (id) => Boolean(api?.memory(id));
  // With a chat model set up, nothing is recommended before it has looked, or could not
  const held = (key) => Boolean(answers.get("")?.model) && !looked.has(key);
  const answered = (id) => Boolean(answers.get(id) && answers.get(id).ready !== "off" && !held(id));
  const said = (key) => (kept.on && api && !held(key) ? shownPicks(answers.get(key), {
    live, wearer: world.wearer, refused: kept.refused }) : []);
  const group = () => (whom === "all" ? here() : whom ? [whom] : []);
  const picks = () => (whom ? byTurns(group().map(said)) : said(""));
  // what speaks for one piece, also for those the table is not laid for
  const reasons = (id) => {
    const known = new Set();
    return [...picks(), ...said("")].filter((p) => p.piece === id && !known.has(p.for) &&
      known.add(p.for));
  };
  function checkInside() {
    if (!inside || !kept.on || !answers.get("")?.model) { return; }
    const targets = ["", ...new Set([...group(), ...here()])]
      .filter((id) => !checking.has(id) && answers.get(id)?.ready !== "checked");
    if (!targets.length) { return; }
    targets.forEach((id) => checking.add(id));
    ask(targets, true);
  }
  async function ask(ids = kept.on ? ["", ...new Set([...group(), ...here()])] : [""],
      check = false) {
    if (!api) { return; }
    if (!kept.on) {
      if (answers.get("")?.pieces || asking.has("")) { return; }
      ids = [""]; check = false;
    }
    const mine = asked;
    let done;
    if (!check) {
      const wait = new Promise((r) => { done = r; });
      ids.forEach((id) => asking.set(id, wait));
    }
    try {
      const read = await Promise.all(ids.map((id) =>
        api.read({ picks: kept.on, ...(id && { for: id }), ...(check && { check: true }) })
          .catch(() => null)));
      let mark;
      try { mark = kept.on ? await api.readMark() : api.mark; } catch { /* no claim */ }
      if (mine !== asked || gone) { return; }
      // a forget since the page's graph was read, or one that cannot be told: say nothing
      const sure = kept.on && mark !== undefined && mark === api.mark;
      if (!sure) {
        for (const [id, e] of [...worn]) { if (e.ids.length) { putBack(id, true); } }
      }
      if (check) { ids.forEach((id) => looked.add(id)); }
      ids.forEach((id, i) => {
        if (!sure) {
          answers.set(id, read[i] && { ...read[i], picks: [], ready: "off" });
        } else if (read[i]) {
          if (check || answers.get(id)?.ready !== "checked") { answers.set(id, read[i]); }
        } else if (!check && !answers.has(id)) {
          answers.set(id, null);
        }
      });
      dress();
      openCard?.();
      if (!check) { checkInside(); }
    } finally {
      if (!check) {
        ids.forEach((id) => { if (mine === asked) { asking.delete(id); } });
        done?.();
      }
    }
  }
  const dress = () => {
    if (!hall) { return; }
    const list = picks();
    dressedIds = [...new Set(list.flatMap(memIds))];
    const looks = hall.dress(list, forWhom);
    if (looks !== laid) {
      guests.seat(new Map([...looks].map(([id, p]) => [id, toWalk(p)])), shelves);
    }
    laid = looks;
  };
  const offLang = onLang(dress);

  /* Trying on. The clothes that fit a body (real-shop-wear.js) come with the first try. A piece
     goes back when its memories go; nothing else takes it off but the user. */
  const pieceOf = (id) => answers.get("")?.pieces?.find((o) => o.id === id);
  let extra = null;
  const samples = [];
  const openWear = () => wear || (!wearOff && (wearWait ??= import("./real-shop-wear.js")
    .then(async (m) => {
      const goods = hall?.goods ?? await cloths(), w = m.createWear({ goods, extra: extra ?? {} });
      await w.ready?.();
      if (goods !== hall?.goods) { goods.dispose(); }
      return gone || !(extra || hall || worn.size) ? (w.dispose?.(), wearWait = null) : (wear = w);
    }).catch(() => { wearOff = true; return (wearWait = null); })));
  async function cloths() { // for who has something on, far from the shop
    const [{ createGoods }, { createGrower }] = await Promise.all(
      [import("./real-shop-goods.js"), import("./real-grow.js")]);
    const low = look.compact || look.quality?.name === "low", grower = createGrower(1);
    const goods = createGoods({ tier: low ? "low" : look.quality?.name, grower, bare: true });
    try { await goods.ready; } catch (e) { goods.dispose(); throw e; } finally { grower.stop(); }
    return goods;
  }
  function dropWear() { wear?.dispose?.(); wear = wearWait = null; unfit = new WeakMap(); }
  const syncWorn = () => {
    hall?.worn([...worn.keys()]);
    // the user's own scarf would come through what is over or round it
    world.scarf?.(![...worn.values()].some((e) => e.who === "user" && e.person &&
      /neck|garment/.test(e.place)));
    kept.worn = [...worn].filter(([, e]) => !e.local).map(([piece, { who, ids }]) => ({ piece, who, ids }));
  };
  // A loan from elsewhere shares slots with the shop but has no associated memories or saved preference.
  const figures = {
    get person() { return personOf("user"); },
    async prepare(forms, finishes = []) {
      extra = Object.assign(extra ?? {}, forms);
      const w = await openWear();
      if (!w) { return false; }
      w.extend(forms);
      // Keep a compiled scrap of each finish between loans, as on leaving the shop.
      const { swatch } = await import("./real-shop-street.js"), { uniforms } = await w.ready();
      if (gone) { return false; }
      const batch = [null, ...finishes].map(trim => {
        const o = swatch(uniforms ?? {});
        trim?.(o.material);
        return o;
      });
      samples.push(...batch);
      const cloth = uniforms?.uCloth?.value;
      await Promise.all([cloth && env.arrivals.picture(cloth), env.arrivals.compile(batch, env.post.sceneRT)]);
      return batch;
    },
    on: id => worn.get(id)?.who === "user",
    fits: (id, p) => Boolean(wear?.fits(id, p)),
    off(id) { if (worn.get(id)?.local) { putBack(id, true); } },
    async put(p, id) {
      if (!wear || !extra?.[id] || gone || !p || p !== figures.person) { return false; }
      const place = wear.place(id), wanted = () => !gone && p === figures.person;
      wear.outdoors(p, outside("user"));
      if (!await wear.put(p, id, wanted) || !wanted()) { return false; }
      for (const [key, e] of worn) {
        if (e.who === "user" && wear.place(key) === place) { worn.delete(key); }
      }
      worn.set(id, { who: "user", person: p, place, ids: [], local: true });
      syncWorn();
      return true;
    },
  };
  function stopTrying() { // what is still being made
    wearTurn += 1;
    if (trying?.person) { wear?.off?.(trying.person, trying.place); }
    trying = null;
  }
  function putBack(who, one) { // what `who` has on, or everybody; one: `who` is a piece
    if (!one && trying && (!who || trying.who === who)) { stopTrying(); }
    let n = 0;
    for (const [id, e] of [...worn]) {
      if (one ? id !== who : who && e.who !== who) { continue; }
      worn.delete(id); n++;
      if (e.person) { wear?.off?.(e.person, e.place); }
      if (e.who !== "user" && ![...worn.values()].some((o) => o.who === e.who)) {
        guests.pose(world.body(e.who));
      }
    }
    if (!worn.size) { poseAt = null; }
    if (shown && ![...worn.values()].some((e) => e.who === shown)) {
      shown = null;
      if (inside) { view = { kind: "back" }; }
    }
    if (n) { syncWorn(); if (!one) { openCard?.(); } }
    else if (!one && !who) { world.scarf?.(true); }
  }
  function undress(who) { // another figure takes their place, and gets on what this one had on
    if (trying?.who === who) { stopTrying(); }
    for (const e of worn.values()) {
      if (e.who === who && e.person) { wear?.off?.(e.person, e.place); e.person = null; }
    }
  }
  async function putOnAgain() {
    if (dressing) { return; }
    dressing = true;
    try {
      const w = await openWear();
      for (const [id, e] of w ? [...worn] : []) {
        const p = !e.person && personOf(e.who);
        if (!p || worn.get(id) !== e) { continue; }
        const still = () => !gone && worn.get(id) === e && personOf(e.who) === p;
        e.place = w.place(id);
        if (e.place && outside(e.who)) { w.outdoors?.(p, true); }
        const ok = e.place && w.fits(id, p)
          ? await Promise.resolve(w.put(p, id, still)).catch(() => false) : false;
        if (!still()) { continue; }
        if (ok) { e.person = p; } else if (ok === false) { worn.delete(id); }
      }
      if (!gone) { syncWorn(); }
    } finally { dressing = false; }
  }
  // whether the street's light falls on them
  function outside(who) {
    const at = who === "user" ? world.visit?.walk : world.body(who)?.walk;
    if (!inside || !at) { return true; }
    const p = city.local(at.x, at.z);
    return !city.indoors(p.x, p.z);
  }
  const indoors = () => ["user", ...guests.inside.map((b) => b.id)];
  const triable = (id) => (!wearOff && (!wear || wear.place(id)) && pieceOf(id)?.wearer) || "";
  const suits = (who, id, person = personOf(who)) => Boolean(person) &&
    !unfit.get(person)?.has(id) && (!wear || wear.fits(id, person));
  function candidates(id) { // who can try it: whom it is for first, then the others in here
    const w = triable(id);
    const pool = w ? indoors().filter((o) => fits(world.wearer, o, w) && suits(o, id)) : [];
    return [...new Set([...reasons(id).map((p) => p.for).filter((o) => pool.includes(o)), ...pool])];
  }
  function whyNobody(id) {
    const w = triable(id);
    if (!w) { return ""; }
    if (indoors().some((o) => fits(world.wearer, o, w))) { return t("real.shop.no_fit"); }
    return w === "child" ? t("real.shop.no_child") : w === "dog" ? t("real.shop.no_dog") : "";
  }
  const called = (id) => { // in a sentence, without what the English name adds after a comma
    const { name } = words(id), r = name.replace(/^the |,.*$/gi, "");
    return getLang() === "zh" || !r ? name : "the " + r[0].toLowerCase() + r.slice(1);
  };
  const about = (key, who, id) => { // one of two sentences: about the guest, or about somebody else
    const text = t("real.shop." + key + (who === "user" ? "_you" : ""),
      { name: world.name(who), piece: called(id) });
    return text[0].toUpperCase() + text.slice(1);
  };
  const wornLine = (who, id) => about("worn", who, id);
  const turnUser = (y, w = world.visit?.walk) => {
    if (w) { w.look = look.reducedMotion ? ((w.yaw = y), null) : y; }
  };
  // straight on, then further and further to both sides
  const angles = (y) => Array.from({ length: 24 }, (_, k) => y + (k % 2 ? -1 : 1) * ((k + 1) >> 1) * 0.26);
  async function tryOn(who, id, card, again, close) {
    if (trying || !inside) { return; }
    const turn = ++wearTurn, mine = trying = { who, person: null, place: null };
    const over = () => gone || !inside || turn !== wearTurn; // all was put back meanwhile
    const still = (p) => !over() && card.children.length > 0 && indoors().includes(who) &&
      personOf(who) === p;
    const w = await openWear(), p = !over() && w && suits(who, id) ? personOf(who) : null;
    const slot = p && w.place(id);
    let ok = null; // null: something came between; false: it cannot be put on this figure
    if (slot) {
      Object.assign(mine, { person: p, place: slot });
      ok = await Promise.resolve(w.put(p, id, () => still(p))).catch(() => false);
    }
    if (trying === mine) { trying = null; }
    if (over()) { return; }
    if (!ok) {
      if (ok === false) { unfit.set(p, (unfit.get(p) ?? new Set()).add(id)); }
      if (card.children.length) { again(); }
      return;
    }
    const old = [...worn].find(([other, e]) => e.who === who && w.place(other) === slot);
    if (old) { worn.delete(old[0]); }
    shown = who;
    const own = reasons(id), use = own.filter((r) => r.for === who);
    worn.set(id, { who, person: p, place: slot, ids: (use.length ? use : own).flatMap(memIds) });
    syncWorn();
    tour.on = { who, id };
    const { walk } = world.visit;
    if (who === "user") {
      // turned to where the picture has room and nothing hides the shoes
      // (a phone held upright shows them from farther off, see TALL in real-roam.js)
      const tall = look.camera?.aspect < 0.9 ? 1.35 : 1, away = 3.15 * tall;
      const g = city.floor(walk.x, walk.z), rays = [[0.83, 0.18], [0.25, 0.76]];
      const see = (b, [y, dy]) => city.sight?.(walk.x, walk.z, sin(b) * away, cos(b) * away,
        { y: g + y, dy, ground: g, anticipate: true }) ?? 1; // (as the camera sees it)
      let to = walk.yaw, hi = -1, room = 0;
      for (const a of angles(walk.yaw)) {
        const [far, low] = rays.map((ray) => min(see(a, ray), see(a - 0.16, ray), see(a + 0.16, ray)));
        if (far + low > hi) { hi = far + low; to = a; room = far * away; if (hi > 1.96) { break; } }
      }
      if (to !== walk.yaw) { turnUser(to); } else { walk.look = null; }
      // no room for all of them: from the head down, or from the shoes up
      // (upright: below the buttons at the top, with the shoes under what the assistant says)
      const raise = max(tall > 1 ? 0.36 : 0, slot === "feet" ? 0 : 0.42 * max(0, min(1, (2.9 * tall - room) / 1.3)));
      view = { kind: "user", yaw: to, raise };
    } else {
      // the friend comes before the user, turns round once and stands
      const b = world.body(who);
      let to = walk.yaw, at = { x: walk.x + sin(to), z: walk.z + cos(to), yaw: to + PI };
      for (const a of angles(walk.yaw)) {
        const x = walk.x + sin(a) * 1.65, z = walk.z + cos(a) * 1.65, q = city.local(x, z);
        if (city.indoors(q.x, q.z) && city.open(x, z, 0.36) &&
            guests.inside.every((o) => o === b || hypot(o.walk.x - x, o.walk.z - z) > 0.75)) {
          to = a; at = { x, z, yaw: a + PI }; break;
        }
      }
      poseAt = { x: walk.x, z: walk.z }; turnUser(to); guests.pose(b, at, look.reducedMotion);
      view = { kind: "friend", yaw: to + PI + 0.34 };
    }
    announce(wornLine(who, id)); close();
  }
  function announce(text) {
    (liveNote ??= node("span", document.body, "", "sr-only")).setAttribute("role", "status");
    liveNote.textContent = text;
  }
  function checkWorn(dt, walk) {
    const cat = answers.get("")?.pieces;
    let n = 0, bare = false;
    for (const [id, e] of [...worn]) {
      if ((!e.local && cat && !pieceOf(id)) || !e.ids.every(live) ||
          (e.who !== "user" && !world.body(e.who))) {
        putBack(id, true); n++; continue;
      }
      if (e.person && personOf(e.who) !== e.person) { undress(e.who); }
      if (e.person) { wear?.outdoors?.(e.person, outside(e.who), world.dimmed?.(e.who) ? DIM : 1,
        e.who === "user" && Boolean(world.visit?.me?.aboard)); }
      else { bare ||= Boolean(personOf(e.who)); }
    }
    if (n) { openCard?.(); }
    if (bare && !trying && !wearOff) { putOnAgain(); }
    if (poseAt && walk && hypot(walk.x - poseAt.x, walk.z - poseAt.z) > 0.35) { poseAt = null; guests.pose(); }
    if (worn.size) { wear?.step?.(dt); }
  }
  function renew() { // after somebody came, went or was chosen
    dress();
    if (!kept.on) { return Promise.resolve(); }
    const targets = ["", ...new Set([...group(), ...here()])];
    const fresh = targets.filter((id) => !answers.has(id) && !asking.has(id));
    const strict = fresh.length ? ask(fresh)
      : Promise.all(targets.map((id) => asking.get(id)).filter(Boolean));
    checkInside();
    return strict;
  }
  function choose(id) { whom = id; chosen = true; return renew(); }
  const words = (id) => {
    const p = pieceOf(id), [name, line] = [p?.name, p?.line].map((o) => o?.[getLang()]);
    return { name: String(name || t("real.shop.piece")), line: String(line || "") };
  };
  const forWhom = (id) => t(id === "user" ? "real.shop.you" : "real.shop.for",
    { name: world.name(id) });

  /* Cards: plain text only, drawn from the graph each time */
  const node = (tag, parent, text, className = "") => {
    const el = Object.assign(document.createElement(tag), { className, textContent: text || "" });
    parent.append(el);
    return el;
  };
  const button = (parent, key, run, className, id = key, label = "") => {
    const el = node("button", parent, t("real.shop." + key), className);
    el.type = "button";
    el.dataset.id = id;
    if (label) { el.setAttribute("aria-label", t("real.shop." + key) + " · " + label); }
    el.addEventListener("click", run);
    return el;
  };
  /* fill(card, { again, go, close }): `again` draws it once more and keeps the keyboard in it,
     `go(fill, id, title)` turns to another page of the same card, `close(ending)` shuts it. */
  const cardOf = (title, first) => ({ draw(card, close) {
    let fill = first, name = title;
    const draw = () => {
      cardIds = [];
      card.replaceChildren();
      card.tabIndex = -1;
      card.setAttribute("aria-label", name());
      node("strong", card, name());
      fill(card, { again, go, close });
      card.scrollTop = 0;
    };
    const refresh = (keep = card.contains(document.activeElement),
      id = document.activeElement?.dataset?.id, fresh = false) => {
      if (!card.children.length) { openCard = null; cardIds = []; return; }
      const top = fresh ? 0 : card.scrollTop;
      const at = fresh ? 0 : card.querySelector(".leaf-list")?.scrollTop ?? 0;
      draw();
      card.scrollTop = top;
      const list = card.querySelector(".leaf-list");
      if (list) { list.scrollTop = at; }
      if (!keep) { return; }
      const same = id && [...card.querySelectorAll("button")].find((b) => b.dataset.id === id);
      (same || card.querySelector("button") || card).focus?.({ preventScroll: true });
    };
    const again = (id) => refresh(true, id);
    const go = (next, id = "", of = name) => { fill = next; name = of; refresh(true, id, true); };
    draw();
    openCard = () => refresh();
    (card.querySelector("button") || card).focus?.({ preventScroll: true });
    return openCard;
  } });
  const pieceCard = (id) => cardOf(() => words(id).name, piecePage(id));
  const piecePage = (id) => function main(card, { again, go, close }) {
    const { line, name } = words(id);
    if (line) { node("p", card, line); }
    for (const [i, pick] of reasons(id).slice(0, 3).entries()) {
      const why = node("section", card), memory = api.memory(pick.memories[0]);
      cardIds.push(memory.id);
      why.setAttribute("aria-label", forWhom(pick.for));
      node("em", why, forWhom(pick.for));
      node("p", why, memory.statement).id = "shop-why-" + i;
      const said = memory.quotes?.find((q) => q.text)?.text;
      const text = said?.length > 140 ? said.slice(0, 139) + "…" : said;
      node("small", why, [text && t("real.shop.quote", { text }), memoryDate(memory)]
        .filter(Boolean).join(" · "));
      const day = pick.occasion?.memory && api.memory(pick.occasion.memory);
      if (day) {
        cardIds.push(day.id);
        node("small", why, t("real.shop.soon", { text: day.statement }));
      }
      const row = node("div", why);
      button(row, "open", () => {
        if (live(memory.id)) { api.open(memory.id); } else { dress(); again(); }
      }, "", "open:" + pick.for).setAttribute("aria-describedby", "shop-why-" + i); // read out with it
      button(row, "not", () => { kept.refuse(pick); dress(); again(); },
        "is-quiet", "not:" + pick.for);
    }
    const held = worn.get(id);
    if (held) {
      node("p", card, wornLine(held.who, id));
      button(card, "put", () => { putBack(id, true); again("try"); }, "is-quiet", "try", name);
      return;
    }
    const list = candidates(id);
    // whom it fits is known for certain once the clothes are here
    if (list.length && !wear) {
      openWear()?.then?.(() => { if (candidates(id).join() !== list.join()) { openCard?.(); } });
    }
    if (!list.length) {
      const why = whyNobody(id);
      if (why) { node("small", card, why); }
      return;
    }
    const whoPage = (c, { again: a, go: g, close: cl }) => {
      const now = candidates(id);
      if (!now.length) { g(main); return; }
      node("p", c, t("real.shop.who_tries"));
      roster(c, now.map((w) => ({ id: w, name: w === "user" ? t("real.shop.myself") : world.name(w),
        note: reasons(id).some((p) => p.for === w) ? forWhom(w) : "", on: false,
        run: () => tryOn(w, id, c, a, cl) })), { open: true });
      button(c, "back", () => g(main, "try"), "is-quiet");
    };
    button(card, "try", () => (list.length === 1 && list[0] === "user"
      ? tryOn("user", id, card, again, close) : go(whoPage)), "", "try", name);
  };
  /* What the assistant comes up to say: a welcome with the first idea, something about the piece
     the guest stands at, a word about what somebody has put on and what goes with it. A piece is
     only recommended with the memory that speaks for it, as on its card. */
  const join = (...list) => list.filter(Boolean).join(getLang() === "zh" ? "" : " ");
  const spoken = (text, pick, still = () => true) => {
    const m = pick && api.memory(pick.memories[0]);
    const said = { text, ok: () => still() && (!pick ||
      (kept.on && memIds(pick).every(live) && !kept.refused(pick))),
    why: m ? [forWhom(pick.for), m.statement, memoryDate(m)].filter(Boolean).join(" · ") : "" };
    const { x, z } = world.visit.walk;
    Object.assign(tour, { x, z });
    if (!world.visit.held) { announce([text, said.why].join(" ")); }
    return said;
  };
  const shelfOf = (id) => {
    const o = hall.annex.items.find((i) => i.kind === "piece" && i.id === id);
    return o && { ...city.world(o.x, o.z), id };
  };
  const nextIdea = () => picks().find((p) => !worn.has(p.piece) && shelfOf(p.piece));
  function pitch(key, pick, hello = "") {
    tour.idea = tour.piece = pick.piece;
    return spoken(join(hello, about(key, pick.for, pick.piece)), pick,
      () => !worn.has(pick.piece));
  }
  function offer(id) {
    const { name, line } = words(id), here = candidates(id), why = reasons(id);
    const pick = why.find((p) => here.includes(p.for)) ?? why[0], who = pick?.for ?? here[0];
    tour.piece = id;
    // somebody who is not here is not asked to try it on
    return spoken(who && !here.includes(who) ? join(about("idea", who, id), line)
      : join(name + (getLang() === "zh" ? "。" : "."), line, who && about("offer", who, id)), pick, () => !worn.has(id));
  }
  function praise(who, id) { // and one thing more for the same person, for another part of the body
    const slot = wear?.place(id);
    const more = [...said(who), ...said("")].find((p) => p.for === who && !worn.has(p.piece) &&
      wear?.place(p.piece) && wear.place(p.piece) !== slot && shelfOf(p.piece));
    tour.piece = more?.piece ?? id;
    const text = about("suits", who, id);
    return spoken(more ? join(text, about("goes", who, more.piece)) : text, more,
      () => worn.get(id)?.who === who && !(more && worn.has(more.piece)));
  }
  function wish(guest, told) {
    const { held, walk } = world.visit ?? {};
    if (!walk || (held && held.kind !== "piece")) { return null; }
    const { on } = tour, put = on && worn.get(on.id)?.who === on.who && `on:${on.who}:${on.id}`;
    if (put && !held && !told.has(put)) {
      return { key: put, beside: true, say: () => praise(on.who, on.id) };
    }
    const idea = nextIdea(), met = told.has("hello");
    if (!met && !held) {
      return { key: "hello", at: idea && shelfOf(idea.piece), say() {
        const hello = t("real.shop.hello", { name: place.name });
        return idea ? pitch("idea", idea, hello) : spoken(join(hello, t("real.shop.look")));
      } };
    }
    const o = held ?? hall.piece(walk);
    if (o) { // (one that was already near when something else was said: once it is asked for)
      const key = "piece:" + o.id, moved = tour.x === undefined ||
        hypot(walk.x - tour.x, walk.z - tour.z) > 0.7;
      return (held || moved) && !told.has(key) && !worn.has(o.id)
        ? { key, at: shelfOf(o.id), say: () => (told.add("hello"), offer(o.id)) } : null;
    }
    if (idea && !tour.idea) {
      return { key: "idea", soft: true, at: shelfOf(idea.piece), say: () => pitch("idea", idea) };
    }
    // and then they go ahead to it
    const at = tour.idea && !worn.has(tour.idea) && shelfOf(tour.idea), key = "show:" + tour.idea;
    return at && !told.has(key) && !told.has("piece:" + tour.idea) && hypot(at.x - walk.x, at.z - walk.z) > 2.5
      ? { key, soft: true, stand: true, at } : null;
  }
  const little = (id) => (id === "user" ? t("real.shop.littleYou")
    : t("real.shop.little", { name: world.name(id) }));
  const summary = (parent, ids, of) => {
    const ul = node("ul", parent);
    for (const id of ids) {
      const list = of(id).slice(0, 2).map((p) => words(p.piece).name).join(", ");
      node("li", ul, list ? forWhom(id) + " · " + list : little(id));
    }
  };
  const assistantCard = () => cardOf(() => t("real.shop.assistant"), home);
  function home(card, { again, go, close }) {
    const list = picks(), ids = whom ? group() : [...new Set(list.map((p) => p.for))].slice(0, 5);
    node("p", card, t("real.shop." + (list.length ? "welcome" : "browse")));
    if (kept.on && api && ids.length) {
      const shown = ids.filter((id) => list.some((p) => p.for === id) || answered(id));
      if (shown.length) { summary(card, shown, (id) => list.filter((p) => p.for === id)); }
    }
    const piece = tour.piece; // what the assistant spoke of last
    if (piece && pieceOf(piece)) {
      button(card, "about", () => go(piecePage(piece), "", () => words(piece).name))
        .textContent = t("real.shop.about", { piece: called(piece) });
    }
    if (hall?.staff?.clerk.out && !hall.staff.clerk.left) {
      button(card, "just", () => { hall?.staff?.clerk.dismiss(); close(); }, "is-quiet");
    }
    if (worn.size) { button(card, "put_all", () => { putBack(); again(); }); }
    if (!api) { return; }
    if (kept.on) { button(card, "whom", () => go(whomPage)); }
    if (everybody().length) { button(card, "friends", () => go(friendsPage), "is-quiet"); }
    const use = button(card, "use", () => {
      const prev = answers.get("");
      kept.on = !kept.on;
      asked += 1; answers.clear(); asking.clear(); checking.clear(); looked.clear();
      if (prev?.pieces && !kept.on) {
        answers.set("", { pieces: prev.pieces, picks: [], ready: "off",
          ...(prev.model ? { model: prev.model } : {}) });
      }
      dress(); again();
      if (kept.on) {
        if (inside) { renew(); } else { ask(); }
      } else if (!prev?.pieces) {
        ask([""]);
      }
    }, "roam-switch");
    use.setAttribute("role", "switch");
    use.setAttribute("aria-checked", String(kept.on));
    const model = answers.get("")?.model;
    if (model) { node("small", card, t("real.shop.checked", { model })); }
    if (kept.size && kept.on) {
      button(card, "again", () => { kept.clear(); dress(); again(); }, "is-quiet");
    }
  }
  const back = (card, go) => button(card, "back", () => go(home), "is-quiet");
  const long = { open: false };
  // Who is it for? One person, whoever is in here, or oneself.
  function whomPage(card, { go }) {
    node("p", card, t("real.shop.whom"));
    const row = (id, name, note) => ({ id, name, note, on: chosen && whom === id,
      run: () => {
        const ready = choose(id), page = personPage(id);
        go(page);
        const now = card.lastElementChild;
        ready.then(() => { if (card.contains(now)) { go(page); } });
      } });
    roster(card, [...(here().length > 1 ? [row("all", t("real.shop.all"))] : []),
      row("user", t("real.shop.me")),
      ...everybody().map((p) => row(p.id, p.name, p.days <= SOON ? birthday(p) : ""))], long);
    back(card, go);
  }
  const personPage = (id) => (card, { go }) => {
    if (id === "all") { summary(card, here(), said); back(card, go); return; }
    const p = everybody().find((o) => o.id === id), list = said(id);
    node("em", card, forWhom(id));
    if (p?.days !== undefined) { node("small", card, birthday(p)); }
    if (!answers.has(id) || held(id)) { node("p", card, t("real.shop.opening")); }
    else if (!list.length && answered(id)) { node("p", card, little(id)); }
    else if (!list.length) { node("p", card, t("real.shop.browse")); }
    const ul = list.length && node("ul", card);
    for (const pick of list) {
      const memory = api.memory(pick.memories[0]);
      cardIds.push(memory.id);
      const li = node("li", ul, words(pick.piece).name);
      node("small", li, memory.statement);
    }
    const body = world.body(id);
    if (p && !here().includes(id)) {
      button(card, "over", () => { guests.ask(body); go(personPage(id)); })
        .textContent = t("real.shop.over", { name: p.name });
    } else if (p) {
      button(card, "enough", () => { guests.send(body, true); go(home); }, "is-quiet");
    }
    button(card, "other", () => go(whomPage), "is-quiet");
  };
  // Who comes along: in here, waiting outside, or still about on the square.
  function friendsPage(card, { again, go }) {
    const { street } = world, along = street.companions();
    node("p", card, t("real.shop." + (along.length > 4 ? "four" : "with")));
    const mine = along.map((b) => b.id), list = everybody();
    const rank = ({ id }) => ["inside", "coming", "going", "waiting", ""]
      .indexOf(guests.state(world.body(id)));
    roster(card, list.sort((a, b) => rank(a) - rank(b)).map((p) => {
      const body = world.body(p.id), state = guests.state(body);
      const on = state === "inside" || state === "coming";
      return { ...p, note: state && t("real.shop." + state), tick: true, on,
        run: () => {
          chosen = false;
          if (on) { guests.send(body); } else { guests.ask(body); }
          again(p.id);
        } };
    }), long);
    if (mine.length) {
      button(card, "enough", () => {
        mine.forEach((id) => guests.send(world.body(id), true));
        again();
      }, "is-quiet");
    }
    back(card, go);
  }
  // At the door: alone, or with whom
  const doorCard = () => cardOf(() => t("real.shop.alone"), (card, { go, close }) => {
    button(card, "in", () => close());
    button(card, "friend", () => go(whoComes), "is-quiet");
  });
  function whoComes(card, { again, close }) {
    const { ticks } = asks ?? { ticks: new Set() };
    node("p", card, t("real.shop.with"));
    roster(card, everybody().map((p) => ({ ...p, note: p.days <= SOON ? birthday(p) : "",
      tick: true, on: ticks.has(p.id),
      run() { if (!ticks.delete(p.id)) { ticks.add(p.id); } again(p.id); } })), long);
    const enter = button(card, "in", () => close(), "", "enter");
    if (ticks.size) { enter.textContent = t("real.shop.together", { n: ticks.size }); }
  }

  /* The hall: built near the door, a little in each task */
  async function build() {
    if (hall || loading || shut || gone) { return; }
    loading = true;
    ask(kept.on ? ["", ...world.street.companions().slice(0, 4).map((b) => b.id)] : [""]);
    try {
      const { createRoom } = await import("./real-shop-room.js");
      const room = await createRoom({ place, look, world, city, front, clone: SkeletonUtils.clone,
        over: () => gone, label: (id) => words(id).name, pieceCard, assistantCard, leave, service: { wish } });
      if (gone || !room) { room?.dispose(); return; }
      hall = room; loading = false;
      city.attach(Object.assign(hall.annex, { out: way.out }));
      shelves = hall.places().map(toWalk);
      dress(); syncWorn();
      wearShader();
      const visit = world.visit, p = visit && city.local(visit.walk.x, visit.walk.z);
      if (wanted && p && !visit.held && !visit.paused &&
          hypot(p.x - way.at.x, p.z - way.at.z) < 4) { enter(); }
    } catch (error) {
      shut = true; loading = false;
      console.warn("The shop stays shut", error);
    }
    wanted = false;
  }
  // how the cloths look in the street, ready before somebody goes out in them
  function wearShader() {
    import("./real-shop-street.js").then(({ swatch }) => {
      if (gone || !hall || scrap) { return null; }
      scrap = swatch(hall.goods.main.uniforms ?? {});
      return env.arrivals.compile([scrap], env.post.sceneRT);
    }).catch((error) => console.warn("The shop's cloths", error));
  }
  function free() {
    if (!hall || inside) { return; }
    scrap?.geometry.dispose(); scrap?.material.dispose(); scrap = null;
    city.attach(null);
    hall.dispose();
    hall = null; idle = 0; asked += 1; dressedIds = [];
    for (const o of [answers, asking, checking, looked]) { o.clear(); }
  }

  /* The way in and out */
  function move(to) {
    const { me, walk } = world.visit, p = toWalk(to);
    view = p.yaw;
    walk.put(p.x, p.z, view);
    walk.look = null;
    Object.assign(me.body.home, { x: p.x, z: p.z });
  }
  function enter() {
    wanted = false;
    if (inside) { return; }
    walked = world.visit;
    world.street.bodies?.forEach((b) => { if (b.guest === "coming") { world.street.halt?.(b); } });
    hall.square(world.visit); // the picture of the street, before it goes
    inside = true; tour = {};
    move(hall.entry);
    hall.open(true);
    env.indoors(hall.light);
    guests.enter();
    auto(); renew();
  }
  function leave() {
    if (!inside) { return false; }
    stopTrying(); shown = poseAt = null;
    inside = false; idle = 0; checking.clear();
    whom = ""; chosen = false; dress();
    env.indoors(null);
    hall.open(false);
    if (world.visit) {
      move(way.out);
      guests.leave(pavement(4, [[1.5, 2.5], [-1.5, 2.4], [2.2, 1.5], [-2.2, 1.6]]
        .map(([x, z]) => toWalk(spot(x, z, way.yaw)))));
    }
    return true;
  }

  function frame(dt, walk) {
    if (gone) { return; }
    settle();
    if ((clock -= dt) <= 0) { // the lamps at the door, against the hour
      clock = 1;
      const night = twin.light().night || 0;
      spill.material.opacity = 0.1 + 0.55 * night;
      spill.visible = night > 0.02;
    }
    if (root.visible) { sight.uniforms.uBack.value.copy(root.matrixWorld).invert(); }
    if ((dressedIds.length && !dressedIds.every(live)) ||
        (cardIds.length && !cardIds.every(live))) {
      dress(); openCard?.();
    }
    if (worn.size) { checkWorn(dt, walk); } else if (wear && !hall && !extra) { dropWear(); }
    if (!way) { return; }
    const p = walk && city.local(walk.x, walk.z);
    if (inside) {
      guests.step(dt, walk);
      hall.frame(dt, p);
      return;
    }
    const d = p ? hypot(p.x - way.at.x, p.z - way.at.z) : Infinity;
    if (d < NEAR) { build(); }
    if (d > 4) { wanted = false; }
    const near = walk ? d < FAR // without a walk the shop may still be in the picture
      : look.camera?.position.distanceTo(root.getWorldPosition(v)) < FAR * world.M;
    idle = hall && !near ? idle + dt : 0;
    if (idle > KEEP_S) { free(); }
  }

  return {
    frame, settle, leave, undress, figures,
    get inside() { return inside; },
    get says() { // (a card that is open says it already)
      const says = inside && !world.visit?.held && hall?.staff?.clerk.says;
      return says ? { who: t("real.shop.assistant"), text: says.text, why: says.why, side: hall.staff.side } : null;
    },
    get staff() { const s = inside && hall?.staff?.at; return s ? city.world(s.x, s.z) : null; },
    // m the view goes past the shoulder: further before the mirror, or one hides one's own reflection
    get beside() { return hall?.mirrored ? 1 : null; },
    takeView() { const yaw = view; view = null; return yaw; },
    pavement: () => toWalk(way.out),
    // "That's all for now" said in here: whoever it is goes out by the door
    part(body) { if (inside) { guests.send(body, true); } return inside; },
    onMap(out) { // the map knows the street: everybody inside is at the door
      for (const o of [out, ...out.people.slice(0, out.count)]) { Object.assign(o, city.outside(o)); }
    },
    dispose() {
      if (gone) { return; }
      if (inside) { leave(); }
      gone = true; asked += 1; openCard = null; cardIds = [];
      offLang(); liveNote?.remove(); liveNote = null;
      stopTrying(); worn.clear(); dropWear(); // (they are kept, and put on again in the next scene)
      for (const o of samples) { o.geometry.dispose(); o.material.dispose(); o.skeleton.dispose(); }
      free(); front.dispose();
    },
  };
}
