/* The hall behind the shop's door (imported by real-shop.js when a walker comes near).

   createRoom(ctx) → Promise of the room, or null when it is no longer wanted: { annex (what the
   square asks about the floor, the walls and the things in here), entry, doorway, light,
   square(visit), dress(picks, heading) (→ where each one a pick is for stands to look at it, by
   id), open(in), frame(dt, walker), dispose() }.
   It stands by itself a kilometre off the plan, level with the street. Metres: x to the right of
   who comes in, y up, the front wall at z = 0, the hall towards -z.

   One quiet house: few pieces, each in an alcove or on a stand of its own, the table for presents
   on the way in, the counter at the back, two armchairs beside it; above it a gallery whose shops
   are shut. Floor, furniture, dressed figures and lamps are in real-shop-decor.js; all of it is
   drawn with the goods' own materials and light (real-shop-goods.js). */

import * as THREE from "./three.js";
import { surfaces } from "./real-solid.js";
import { createGrower } from "./real-grow.js";
import { mason, lettering, vista } from "./real-shop.js";
import { PIECES, STANDS, createGoods, createShopLight } from "./real-shop-goods.js";
import { createStaff } from "./real-shop-staff.js";
import { buildDecor, buildLamps, makeStand, fitPiece, num } from "./real-shop-decor.js";

const UPPER = [-3.1, 0, 3.1], SIDES = [-2.8, -7.38, -10.55], BOTH = [-1, 1];
// m; UP: the gallery's floor, IN and BACK: the panelled walls below it, GAL and GZ: its rail
const HALF = 11, DEEP = 15, TALL = 7, UP = 3.74, IN = 9.72, BACK = -14.48, GAL = 7.55, GZ = -11.05;
const AWAY = 1000; // m from the plan's middle
const { PI, sin, cos, max, min, abs, hypot, round } = Math;
const QUARTER = PI / 2;
const HUES = { o: 0x623f2a, i: 0xeadec9, p: 0xdfd0b7, t: 0xf7efe0, s: 0xd4c3a8, h: 0xa38e72,
  b: 0xc9a25c, g: 0x1a3228, w: 0x521b25, c: 0xf6e4c4 };
const COLUMNS = BOTH.flatMap((s) => [[s * 2.85, GZ], ...[-1.9, -5.2, -9.2].map((z) => [s * GAL, z])]);
// what stays on a stand when somebody has its piece on
const LEFT = { mannequin: "form", "mannequin-small": "form-small", rail: "hanger" };
const MIRROR = { x: -8.95, z: -12.55, yaw: 1.12, w: 0.92, h: 2.3 }; // the pane of the one by the seats

// stand, x, z, yaw, piece, anchor ...
const LAYOUT = `rail -8.65 -2.8 1.5708 coat-rain-navy 1 jacket-down 2|shelf -9.36 -7.82 1.5708 knit-cream 2
shelf -9.36 -10.99 1.5708 knit-lounge 2|shelf -7.15 -.32 3.1416 bag-tote 2|shelf 9.36 -2.36 -1.5708 shoes-oxford 2
shelf 9.36 -6.94 -1.5708 boots-walking 2|shelf 9.36 -10.11 -1.5708 slippers-felt 2|shelf 7.24 -14.12 0 shoes-running 2
valet -5.55 -3.85 .55 dress-linen 0|valet -4.85 -1.95 .45 shirt-white 0|frame 6.65 -12.45 -.62 scarf-silk-blue 0
stand 2.1 -1.05 -.35 umbrella-long 0|mannequin 3.85 -2.25 -.52 coat-camel 0|mannequin 4.15 -10.85 -.42 blazer-ink 0
mannequin -5.75 -8.85 .58 dress-evening 0|mannequin-small 5.7 -2.2 -.62 raincoat-child 0|plinth 5.5 -4.45 -.62 backpack-canvas 0
plinth 5.55 -8.55 -.55 harness-leather 0|table 0 -5.3 0 scarf-wool-red 0
case 3.5 -7.85 -.42 bag-evening 0 strap-camera 1 watch-steel 2 gloves-leather 3`
  .split(/[\n|]/).map((l) => l.trim().split(" ").map((v, i) => (i && (i < 4 || i % 2) ? +v : v)));
// the two stands beside the table, never empty, and what a hero place shows when no pick needs it
const BESIDE = [[-3.1, -4.7, 0.5], [3.1, -4.7, -0.5]];
const USUAL = ["bag-tote", "knit-cream", "dress-evening", "scarf-silk-blue"];
// the round table as a walker meets it: width and depth of boxes that fill it
const ROUND = [[1.84, 0.76], [0.76, 1.84], [1.3, 1.3]].map(([w, d]) => ({ x: 0, z: 0, w, d, h: 0.8 }));
const onTop = (id) => ["table", "shelf", "case", "plinth"].includes(PIECES[id].stand);
const standFor = (id) => (PIECES[id].stand === "rail" ? "valet" : onTop(id) ? "plinth"
  : PIECES[id].stand);

// Boxes: surface (a star: the same on the other side too), middle x, underside y, middle z, width,
// height, depth, colour, m between corners, sides nobody sees.
const BOXES = `p* 9.28 3.44 -7.5 3.45 .3 15 i .5|p 0 3.44 -13.02 15.1 .3 3.95 i .5
o* 8.52 3.39 -5.52 1.78 .05 9.8 o .55 u|o 0 3.39 -12.6 13.6 .05 2.4 o .55 u
p* 7.55 3.42 -5.52 .06 .34 11.05 t .5|p 0 3.42 -11.05 15.16 .34 .06 t .5
r* 7.54 3.7 -5.52 .07 .02 11.07 b|r 0 3.7 -11.04 15.18 .02 .07 b
g* 7.62 3.42 -5.52 .025 .02 10.6 c|g 0 3.42 -11.12 14.8 .02 .025 c
p 0 6.94 -.9 22 .3 1.8 i .55|p 0 6.94 -12.55 22 .3 4.9 i .55
p* 7.8 6.94 -6 6.4 .3 8.4 i .55|p 0 7.24 -6 9.2 .06 8.6 c .65 d
g* 4.45 7.06 -6 .03 .03 8.2 c|g 0 7.06 -1.9 8.9 .03 .03 c|g 0 7.06 -10.1 8.9 .03 .03 c
r 0 0 -11.6 2.76 .07 .66 b 0 ud|m 0 .07 -11.6 2.84 .86 .74 g .35 ud|r 0 .93 -11.6 2.88 .035 .78 b
r -8.15 2.92 -14.52 2.65 .035 .035 b`;

// Limestone boiserie walls, recessed velvet alcoves, lower side soffits, columns and curtain.
function shell(place) {
  const parts = {}, S = { step: .5 };
  const [M, W, O, R, K, G, VL] = ["marble", "plaster", "wood", "brass", "lacquer", "glow", "velvet"].map((k) => (parts[k] = mason()));
  const P = { m: M, p: W, o: O, r: R, k: K, g: G, v: VL };
  for (const l of BOXES.split(/[\n|]/)) {
    const [k, ...v] = l.split(" "), [x, ...n] = v.slice(0, 6).map(Number);
    for (const s of k[1] ? BOTH : [1]) { P[k[0]].box(s * x, ...n, HUES[v[6]], { step: +v[7] || 0, not: v[8] || "" }); }
  }
  const put = (o, d, g, u, y, w, h, out, hx, mo, off = 0) => {
    const n = [-d[1], d[0]], t = off + out / 2, bk = d[0] ? (d[0] > 0 ? "b" : "f") : d[1] < 0 ? "l" : "r";
    (P[g] || g).box(o[0] + d[0] * u + n[0] * t, y, o[1] + d[1] * u + n[1] * t, abs(d[0]) * w + abs(n[0]) * out, h,
      abs(d[1]) * w + abs(n[1]) * out, HUES[hx] || hx, { ...mo, not: (mo?.not || "") + bk });
  };
  const stage = (o, d, c, w, h = 2.66, dp = .26) => {
    const n = [-d[1], d[0]], u0 = c - w / 2, p = (...a) => put(o, d, ...a);
    VL.face([o[0] + d[0] * u0 + n[0] * .03, .26, o[1] + d[1] * u0 + n[1] * .03], [d[0] * w, 0, d[1] * w],
      [0, h, 0], 0x1a362c, { step: .18, shade: (u, v) => (.88 + .12 * sin(u * PI * 16)) * (.64 + .46 * v ** .85) });
    BOTH.forEach((s) => { p(W, c + s * (w / 2 - 8e-3), .26, .016, h, dp, HUES.s, S, .03); p(R, c + s * w / 2, .26, .012, h, .012, HUES.b, 0, dp + .055); p(W, c + s * (w / 2 + .05), .22, .1, h + .12, .06, HUES.t, S, dp); });
    p(W, c, .26 + h, w + .2, .1, .07, HUES.t, S, dp); p(W, c, .252 + h, w, .016, dp, HUES.s, S, .03); p(G, c, .242 + h, w - .08, .02, .09, 0xffe2b4, 0, .12);
  };
  for (const [o, d, l, uo] of [[[-IN, 0], [0, -1], -BACK, [-HALF, 0]], [[-IN, BACK], [1, 0], 2 * IN, [-HALF, -DEEP]], [[IN, BACK], [0, 1], -BACK, [HALF, -DEEP]]]) {
    const bk = l > 16, ul = bk ? 2 * HALF : DEEP, p = (...a) => put(o, d, ...a), up = (...a) => put(uo, d, ...a);
    const bays = (bk ? [[9.72, 3.06], [16.52, 2.24]] : SIDES.map((z) => [d[1] < 0 ? -z : z + l, 2.22])).sort((a, e) => a[0] - e[0]);
    W.face([o[0], 0, o[1]], [d[0] * l, 0, d[1] * l], [0, 3.5, 0], HUES.s, S); W.face([uo[0], 3.44, uo[1]], [d[0] * ul, 0, d[1] * ul], [0, 3.56, 0], HUES.i, S);
    "p 0 .26 .29 s 0 d|p 2.92 .58 .26 i 0|p 3.24 .2 .09 s .26|r 3.23 .018 .1 b .26|g 3.37 .016 .14 c .26".split("|")
      .forEach((s) => { const [g, y, h, w, hx, f, nt] = s.split(" "); p(g, l / 2, +y, l, +h, +w, hx, nt ? { not: nt } : S, +f); });
    "r 3.72 .02 .03 b|p 6.62 .14 .09 s|p 6.76 .24 .22 t".split("|").forEach((s) => { const [g, y, h, w, hx] = s.split(" "); up(g, ul / 2, +y, ul, +h, +w, hx, S); });
    let at = 0;
    for (const [c, w] of [...bays, [l, 0]]) {
      const pw = c - w / 2 - at, pc = at + pw / 2;
      if (pw > .05) {
        p(W, pc, .26, pw, 2.66, .26, HUES.i, S); p(W, pc, .82, pw, .045, .045, HUES.t, S, .26);
        for (const [y0, fh] of pw > .85 ? [[.34, .4], [.96, 1.82]] : []) {
          const fw = min(1.55, pw - .42);
          p(W, pc, y0 - .02, fw + .048, fh + .04, .042, HUES.t, S, .26);
          p(W, pc, y0 + .02, fw - .04, fh - .04, .01, HUES.h, 0, .302); p(W, pc, y0 + .034, fw - .068, fh - .068, .014, HUES.p, S, .312);
        }
      }
      if (w) { stage(o, d, c, w); }
      at = c + w / 2;
    }
    for (const c of bk ? [3.2, 7.1, 11, 14.9, 18.8] : [-3.1, -7, -10.9].map((z) => (d[1] < 0 ? -z : z + DEEP))) {
      up(O, c, UP, 2.5, 2.35, .05, 0x2c1f18); up(R, c, UP + 1.04, .3, .03, .12, HUES.b); up(O, c, UP + 2.35, 2.7, .14, .12, HUES.o);
      for (let k = 0; k < 13; k++) { up(K, c, UP + .14 + k * .165, 2.2, .13, .075, 0x243f35); }
    }
  }
  const dh = place.door.height + .1, D = 1.05, NF = { not: "f" }; let x = -IN;
  for (const [l, r, sl] of [[-D, D], ...place.windows.map((w) => [w.u - w.width / 2, w.u + w.width / 2, .42]), [IN, IN]]) {
    W.face([l, 0, 0], [x - l, 0, 0], [0, dh, 0], HUES.i, S);
    if (sl) { W.face([r, 0, 0], [l - r, 0, 0], [0, sl, 0], HUES.s, S); }
    if (l < r) { [l - .05, r + .05].forEach((u) => W.box(u, 0, -.04, .1, dh, .12, HUES.t, { ...S, ...NF })); }
    x = r;
  }
  W.face([HALF, dh, 0], [-22, 0, 0], [0, TALL - dh, 0], HUES.i, S); W.box(0, dh, -.06, 2 * IN, .16, .16, HUES.t, { ...S, ...NF });
  place.windows.forEach(({ u, width: w }) => {
    stage([0, 0], [-1, 0], u, w - .26, dh - .52, .16);
    O.box(u, 0, -.55, w + .2, .14, 1.1, HUES.o, { step: .35, not: "df" }); R.box(u, dh - .12, -.08, w - .04, .022, .022, HUES.b);
  });
  UPPER.forEach((u) => {
    [-1.43, 0, 1.43].forEach((a) => R.box(u + a, 3.64, -.03, .045, 2.62, .045, HUES.b, NF));
    [3.615, 5.4, 6.235].forEach((y) => R.box(u, y, -.03, 2.9, .045, .045, HUES.b, NF));
  });
  for (const [ax, az, bx, bz] of [[-GAL, 0, -GAL, GZ], [-GAL, GZ, GAL, GZ], [GAL, GZ, GAL, 0]]) {
    const l = hypot(bx - ax, bz - az), n = round(l / .18), fl = az === bz;
    [.06, .82, .96].forEach((y, j) => (j > 1 ? R : K).box((ax + bx) / 2, UP + y, (az + bz) / 2, fl ? l : j > 1 ? .07 : .03, j > 1 ? .045 : .03, fl ? j > 1 ? .07 : .03 : l, j > 1 ? HUES.b : HUES.g));
    for (let i = 0; i <= n; i++) {
      const px = ax + (bx - ax) * i / n, pz = az + (bz - az) * i / n;
      K.box(px, UP, pz, .018, .96, .018, HUES.g, { not: "ud" }); if (i % 4 === 2) { R.ball(px, UP + .44, pz, .04, HUES.b, 6); }
    }
  }
  [[0, ".22 0|.22 .045|.17 .09"], [3.08, ".125 0|.15 .01|.15 .035|.125 .045"], [.09, ".165 0|.145 .12|.14 1.6|.125 3.02"], [3.11, ".125 0|.145 .06|.23 .28|.26 .33"], [4.72, ".1 0|.09 1.15|.08 2.22"]]
    .forEach(([y, q], i) => COLUMNS.forEach(([x, z]) => (i > 1 ? M : R).turn(x, y, z, num(q), i > 1 ? 0xd8cebc : HUES.b, i > 3 ? 12 : 16)));
  R.turn(1.08, .965, -11.6, num(".09 0|.09 .018|.014 .034|.014 .42"), HUES.b, 12); G.turn(1.08, 1.31, -11.6, num(".14 0|.082 .17|.001 .17"), 0xffdfa6, 14);
  const fd = (k) => .09 * sin(k * PI / 4);
  for (let i = 0; i < 65; i++) { VL.face([-9.42 + i * .04, .015, fd(i) - 14.5], [.04, 0, fd(i + 1) - fd(i)], [0, 2.9, 0], HUES.w, { step: .65, shade: () => .72 + 2.4 * fd(i + .5) }); }
  return parts;
}


// What a material takes for granted of a vertex is written out: the graphics card keeps one such
// value for all it draws, so two materials would share the last one set.
function whole({ geometry, material }) {
  for (const [name, value] of Object.entries(material.defaultAttributeValues || {})) {
    if (geometry.attributes[name] || name === "uv1") { continue; }
    const n = geometry.attributes.position.count * value.length;
    geometry.setAttribute(name, new THREE.Float32BufferAttribute(
      Float32Array.from({ length: n }, (_, i) => value[i % value.length]), value.length));
  }
}

// the light that was worked out for a thing, for another in its place
function litLike({ attributes: to }, { attributes: from }) {
  const { position: p } = to, { position: q, lit, aim } = from;
  if (!lit) { return; }
  const light = new Uint8Array(p.count * 4), way = new Int8Array(p.count * 4);
  for (let i = 0; i < p.count; i++) {
    let near = 0, least = Infinity;
    for (let j = 0; j < q.count; j += 5) {
      const far = (p.getX(i) - q.getX(j)) ** 2 + (p.getY(i) - q.getY(j)) ** 2 + (p.getZ(i) - q.getZ(j)) ** 2;
      if (far < least) { least = far; near = j; }
    }
    light.set(lit.array.subarray(near * 4, near * 4 + 4), i * 4);
    way.set(aim.array.subarray(near * 4, near * 4 + 4), i * 4);
  }
  to.lit = new THREE.BufferAttribute(light, 4, true); to.aim = new THREE.BufferAttribute(way, 4, true);
}

export async function createRoom({ place, look, world, city, front, clone, over, label, pieceCard,
  assistantCard, leave, service = {} }) {
  const { env, site, M } = world, { renderer, scene } = look;
  const low = look.compact || look.quality?.name === "low"; // compact: a phone's graphics memory
  const group = new THREE.Group(), door = front.root.localToWorld(new THREE.Vector3(0, 0, 1.1));
  site.worldToLocal(door);
  const base = city.ground(door.x, door.z); // the pavement's level
  group.position.set(AWAY, base, 0);
  group.visible = false;
  const grower = createGrower(1);
  const goods = createGoods({ tier: low ? "low" : look.quality?.name, reduced: look.reducedMotion, grower });
  let light = null;
  try {
    light = createShopLight(renderer);
    await goods.ready;
  } catch (e) { light?.dispose(); goods.dispose(); throw e; }
  finally { grower.stop(); }
  if (over()) { light.dispose(); goods.dispose(); return null; }

  const items = [], solids = mason(), heroes = new THREE.Group(), meshes = [];
  let wornIds = new Set();
  // what somebody has on is not on its stand; the tailor's form or the hanger stays
  function worn(ids = wornIds) {
    wornIds = new Set(ids);
    const pieces = [];
    for (const root of [group, front.display]) {
      root.traverse((o) => { if (PIECES[o.name]) { pieces.push(o); } });
    }
    for (const o of pieces) {
      const out = wornIds.has(o.name), form = LEFT[PIECES[o.name].stand], { figure } = o.userData;
      o.visible = !out;
      if (figure) { figure.visible = !out; }
      if (out && form && !o.userData.stays) {
        o.userData.stays = [goods.mesh(form), ...(figure ? [goods.stand("mannequin")] : [])];
        o.userData.stays.forEach((m, i) => {
          litLike(m.geometry, (i ? figure : o).geometry);
          whole(m); m.position.copy(o.position); m.rotation.copy(o.rotation); o.parent.add(m);
        });
      }
      o.userData.stays?.forEach((m) => { m.visible = out; });
    }
  }
  const add = (geometry, material) => {
    const mesh = geometry.isMesh ? geometry : new THREE.Mesh(geometry, material);
    whole(mesh); meshes.push(mesh); group.add(mesh);
  };
  const block = (x, z, yaw, w, d, h, y = 0) => { // a box one cannot walk through, turned
    const c = cos(yaw), s = sin(yaw), at = (l, k) => [x + l * c + k * s, y, z - l * s + k * c];
    const p = [at(-w / 2, d / 2), at(w / 2, d / 2), at(w / 2, -d / 2), at(-w / 2, -d / 2)];
    const to = (a, b) => b.map((k, i) => k - a[i]);
    p.forEach((q, i) => solids.face(q, to(q, p[(i + 1) % 4]), [0, h, 0], 0));
    solids.face([p[0][0], y + h, p[0][2]], to(p[0], p[1]), to(p[0], p[3]), 0);
  };
  // a stand with its pieces; what stands there can be asked about
  function set(into, name, x, z, yaw, list, y = 0, title = label) {
    const dressed = into === group && ["coat-camel", "blazer-ink"].includes(list[0]);
    const made = makeStand(name, goods, dressed ? list[0] : "") || goods.stand(name);
    const stand = dressed ? new THREE.Group().add(made) : made;
    const { anchors, size } = STANDS[name], c = cos(yaw), s = sin(yaw);
    stand.position.set(x, y, z); stand.rotation.y = yaw;
    into.add(stand);
    // on a stand for several, each piece is asked about where it lies
    const own = [], w = list.length > 2 ? 0.18 : anchors[1] ? 0.25 : max(0.25, size[0] / 2);
    for (let i = 0; i < list.length; i += 2) {
      const id = list[i], piece = goods.make(id), a = anchors[list[i + 1]];
      if (dressed) { fitPiece(piece); piece.userData.figure = made; } // (it has a head and hands of its own)
      piece.position.set(a.x, a.y, a.z); piece.rotation.y = a.yaw;
      stand.add(piece);
      own.push({ kind: "piece", id, size: piece.userData.size, x: AWAY + x + a.x * c, z: z - a.x * s, yaw, marker: true, w,
        d: name === "table" ? ROUND[1].d / 2 : max(0.22, size[2] / 2),
        label: () => title(id), use: () => pieceCard(id) });
    }
    return own;
  }
  for (const [name, x, z, yaw, ...list] of LAYOUT) {
    const own = set(group, name, x, z, yaw, list);
    items.push(...own);
    if (name === "shelf") { continue; } // (in an alcove, within the wall)
    const c = cos(yaw), s = sin(yaw);
    const [w, , d] = name.startsWith("mannequin") && own[0].size || []; // (a gown is wider than its stand)
    const boxes = name === "table" ? ROUND : STANDS[name].solid;
    for (const o of w ? [{ ...boxes[0], w: max(boxes[0].w, w * 0.9), d: max(boxes[0].d, d * 0.9) }] : boxes) {
      // (what stands on a plinth keeps the camera off too)
      block(x + o.x * c + o.z * s, z - o.x * s + o.z * c, yaw, o.w, o.d,
        o.h + (name === "plinth" ? 0.6 : 0));
    }
  }
  const parts = shell(place), night = env.twin?.light()?.night || 0;
  const lamps = buildLamps(place, LAYOUT, night);
  let decor = [];
  try {
    decor = await buildDecor({ goods, place, parts, layout: LAYOUT, stands: STANDS, low, night,
      block });
  } catch (e) {
    group.traverse((o) => { o.geometry?.dispose(); });
    light.dispose(); goods.dispose();
    throw e;
  }
  // how much of the light from all round reaches a wall, the floor, the furniture: more higher up
  const EVEN = { plaster: 0.27, marble: 0.34, wood: 0.35, velvet: 0.42 };
  const ROUGH = { lacquer: 0.58, marble: 0.2 };
  for (const name in parts) {
    const geometry = parts[name].geometry(), { position, color } = geometry.attributes;
    if (EVEN[name]) {
      const rgba = new Float32Array(position.count * 4);
      for (let i = 0; i < position.count; i++) {
        const y = position.getY(i), more = name === "plaster" ? min(0.15, y * 0.045) : 0;
        rgba.set([color.getX(i), color.getY(i), color.getZ(i), y > 7.1 ? 0.85 : EVEN[name] + more], i * 4);
      }
      geometry.setAttribute("color", new THREE.BufferAttribute(rgba, 4));
    }
    add(geometry, name === "plaster" ? goods.surface("mirror", { rough: 0.5, metal: 0 }) // (smooth stone)
      : goods.surface(name, { rough: ROUGH[name] }));
  }
  decor.forEach((mesh) => add(mesh));
  const sign = lettering(place.name, 3.3, 0xdcb46b);
  sign.position.set(0, 3.1, BACK + 0.28);
  // the street behind the glass, as it was when the door opened, and the leaves of the door
  const outside = vista([-90, 0, 0], [90, 60, 70], 0x59636b), D = 1.05, H = place.door.height + 0.1;
  const view = mason(), leaves = mason(true);
  view.face([D, 0, 0.03], [-2 * D, 0, 0], [0, H, 0], 0);
  for (const { u, width: w } of place.windows) {
    view.face([u + w / 2, 0.42, 0.03], [-w, 0, 0], [0, H - 0.42, 0], 0);
  }
  for (const u of UPPER) { view.face([u + 1.4, 3.7, -0.02], [-2.8, 0, 0], [0, 2.5, 0], 0); }
  for (const s of BOTH) {
    for (const x of [0.035, D - 0.04]) { leaves.box(s * x, 0, -0.03, 0.07, 2.62, 0.05, 0x6b4d2a); }
    leaves.box(s * D / 2, 0, -0.03, D, 0.3, 0.045, 0x5d4224);
    leaves.box(s * 0.13, 0.86, -0.09, 0.028, 0.75, 0.028, 0xc08c46);
  }
  leaves.box(0, 2.62, -0.03, 2 * D, 0.07, 0.06, 0x6b4d2a);
  add(sign);
  add(view.geometry(), outside);
  add(leaves.geometry(), new THREE.MeshBasicMaterial({ vertexColors: true }));
  group.add(heroes);

  // The mirror by the seats shows who is close to it. It is drawn only then: a pane before the
  // one the room has.
  const { x: MX, z: MZ, yaw: MY, w: MW, h: MH } = MIRROR, mc = cos(MY), ms = sin(MY);
  const t = { value: null }, m = new THREE.Matrix4(), mm = new THREE.ShaderMaterial({
    uniforms: { t, m: { value: m } }, toneMapped: false,
    vertexShader: "uniform mat4 m;varying vec4 q;void main(){q=m*vec4(position,1.);" +
      "gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
    fragmentShader: "uniform sampler2D t;varying vec4 q;void main(){gl_FragColor=vec4(" +
      "texture2D(t,q.xy/max(q.w,1e-4)*.5+.5).rgb*.94,1.);\n#include <colorspace_fragment>\n}",
  });
  const pane = new THREE.Mesh(new THREE.PlaneGeometry(MW, MH), mm);
  pane.position.set(MX + ms * 0.021, 0.042 + MH / 2, MZ + mc * 0.021); pane.rotation.y = MY;
  add(pane);

  // what else stops a walker and the camera
  block(0, -11.6, 0, 2.88, 0.78, 1);
  block(0, -13.02, 0, 19.44, 3.95, 0.3, 3.44);
  block(0, -14.74, 0, 2 * HALF, 0.52, 3.5);
  for (const s of BOTH) {
    block(s * 10.36, -DEEP / 2, 0, 1.28, DEEP, 3.5);
    block(s * 9.28, -DEEP / 2, 0, 3.45, DEEP, 0.3, 3.44);
  }
  for (const [x, z] of COLUMNS) { block(x, z, 0, 0.34, 0.34, 3.44); }
  for (const w of place.windows) {
    block(w.u, -0.55, 0, w.width + 0.2, 1.1, 0.6);
    block(w.u, -0.62, 0, 0.9, 0.8, 1.75); // what stands in it, for the camera
  }
  for (const [x, z, yaw] of BESIDE) { block(x, z, yaw, 0.6, 0.45, 1.3); }
  for (const [x, z, a, b] of [[-HALF, 0, 0, -DEEP], [-HALF, -DEEP, 2 * HALF, 0],
    [HALF, -DEEP, 0, DEEP], [HALF, 0, -2 * HALF, 0]]) {
    solids.face([x, 0, z], [a, 0, b], [0, TALL, 0], 0);
  }

  const thing = (kind, x, z, w, d, use) =>
    ({ kind, x: AWAY + x, z, yaw: 0, w, d, marker: true, use });
  const exit = thing("shopOut", 0, -0.1, 1, 0.2, () => { leave(); });
  // the assistant: at the counter one asks across it, out on the floor what lies there comes first
  const COUNTER = { x: 0.62, z: -12.3, yaw: 0 };
  const helper = thing("assistant", COUNTER.x, COUNTER.z, 0.4, 1, () => {
    staff?.meet();
    return assistantCard();
  });
  items.push(exit, helper);
  const staff = await createStaff({ group, away: AWAY, home: COUNTER, city, world, look, clone, over,
    start: { x: 1.5, z: -7.9, yaw: -0.5 }, ...service });

  const stonework = surfaces(), solid = new THREE.Mesh(solids.geometry());
  stonework.mesh(solid, { parent: new THREE.Matrix4().setPosition(AWAY, base, 0), base });
  solid.geometry.dispose();

  let inside = false, dressed = null, unshot = false, baked = false;
  let turn = Promise.resolve(), gone = false, mRt = null, mW = null, mOld = false, mirrored = false;
  const eye = new THREE.PerspectiveCamera(88, 1.6, 0.05 * M, 400 * M), shots = [];
  const rtOf = (w, h, s) => new THREE.WebGLRenderTarget(w, h,
    { type: THREE.UnsignedInt101111Type, format: THREE.RGBFormat, samples: low ? 0 : s });
  const snap = (c, rt, w = renderer.getRenderTarget(), s = renderer.shadowMap, a = s.autoUpdate) => {
    env.debug.culler?.lend(c); s.autoUpdate = false; renderer.setRenderTarget(rt);
    try { renderer.render(scene, c); } finally {
      renderer.setRenderTarget(w); s.autoUpdate = a; env.debug.culler?.lend();
    }
  };
  const mK = new THREE.PerspectiveCamera(), mFr = new THREE.Frustum(), mSp = new THREE.Sphere(), mT = new THREE.Matrix4();
  const [mC, mN, mE, mL] = [0, 1, 2, 3].map(() => door.clone()), mQ = new THREE.Plane();
  const rf = (v, p) => v.addScaledVector(mN, -2 * (v.dot(mN) - (p ? mC.dot(mN) : 0)));
  const before = ({ x, z }) => { // close to the mirror, on its side
    const a = x - AWAY - MX, b = z - MZ, d = a * ms + b * mc;
    return d > 0.15 && d < 3.4 && abs(a * mc - b * ms) < 1.9;
  };
  const offM = look.onRender?.(() => {
    const c = inside && mW && look.camera, was = pane.visible;
    pane.visible = false;
    if (!c || pane.getWorldPosition(mC).distanceTo(c.getWorldPosition(mE)) > 7 * M ||
      !(before(mW) || (world.visit?.people || []).some(({ sub: { body: { walk } } }) =>
        before(city.local(walk.x, walk.z))))) { return; }
    c.getWorldDirection(mL).add(mE);
    if (mE.dot(mN.set(0, 0, 1).transformDirection(pane.matrixWorld)) - mC.dot(mN) <= 0.05 ||
      !mFr.setFromProjectionMatrix(mT.multiplyMatrices(c.projectionMatrix,
        c.matrixWorldInverse)).intersectsSphere(mSp.set(mC, hypot(MW, MH) / 2 * M))) { return; }
    // at low quality it is smaller, and drawn every other frame
    if (was && !mOld && look.quality?.name === "low") { mOld = pane.visible = true; return; }
    mOld = false;
    mK.position.copy(rf(mE, 1)); rf(mK.up.set(0, 1, 0).transformDirection(c.matrixWorld));
    mK.lookAt(rf(mL, 1)); mK.updateMatrixWorld(); mK.projectionMatrix.copy(c.projectionMatrix);
    // only what the pane shows is drawn: the part of the view where its corners are
    const e = mK.projectionMatrix.elements, lo = [1, 1], hi = [-1, -1];
    for (const x of [-0.5, 0.5]) { for (const y of [-0.5, 0.5]) {
      pane.localToWorld(mE.set(x * MW, y * MH, 0)).applyMatrix4(mK.matrixWorldInverse);
      const ahead = mE.z < -0.05 * M, at = mE.applyMatrix4(c.projectionMatrix).toArray();
      for (const i of [0, 1]) {
        lo[i] = ahead ? min(lo[i], max(-1, at[i] - 0.003)) : -1;
        hi[i] = ahead ? max(hi[i], min(1, at[i] + 0.003)) : 1;
      }
    } }
    for (const i of [0, 1]) {
      const k = 2 / max(0.02, hi[i] - lo[i]);
      e[5 * i] *= k; e[8 + i] = k * (e[8 + i] + (hi[i] + lo[i]) / 2);
    }
    const { normal: q, constant: w } = mQ.setFromNormalAndCoplanarPoint(mN, mC)
      .applyMatrix4(mK.matrixWorldInverse);
    const k = 2 / (q.x * (Math.sign(q.x) + e[8]) / e[0] + q.y * (Math.sign(q.y) + e[9]) / e[5] -
      q.z + w * (1 + e[10]) / e[14]);
    e[2] = q.x * k; e[6] = q.y * k; e[10] = q.z * k + 1; e[14] = w * k;
    t.value = (mRt ??= rtOf(low ? 320 : 512, low ? 480 : 768, 2)).texture;
    m.multiplyMatrices(mK.projectionMatrix, mK.matrixWorldInverse).multiply(pane.matrixWorld);
    snap(mK, mRt); pane.visible = true;
  });
  try {
    if (over()) { dispose(); return null; }
    site.add(group);
    await light.bake(group, lamps);
    if (over()) { dispose(); return null; }
    await env.arrivals.bring(group);
    if (over()) { dispose(); return null; }
  } catch (e) { dispose(); throw e; }
  group.visible = false;

  /* A picture from the doorway, one way (into the hall) or the other */
  function shoot(from, into, { uniforms: u }) {
    // Four bytes a texel; the street behind the glass, seen from inside, needs fewer of them.
    const size = low ? 384 : into ? 1024 : 640;
    const shot = shots[into] ??= rtOf(size, size / 1.6, 4);
    from.localToWorld(eye.position.set(0, 1.6, into ? -0.25 : 0.7));
    eye.lookAt(from.localToWorld(new THREE.Vector3(0, into ? 2.6 : 2.1, into ? -9 : 9)));
    eye.updateMatrixWorld();
    snap(eye, shot);
    u.uShot.value = shot.texture; u.uGain.value = 1;
    u.uView.value.copy(eye.projectionMatrix).multiply(eye.matrixWorldInverse)
      .multiply(from.matrixWorld);
  }
  function portrait() { // the hall as one sees it from the street
    unshot = false;
    group.visible = true; pane.visible = false;
    if (staff) { staff.body.visible = false; }
    shoot(group, 1, front.sight);
    if (staff) { staff.body.visible = true; }
    group.visible = inside;
  }

  /* The hero places: the table on the way in, a stand on each side of it, the display windows.
     Each has a small card that says whom its piece is for. */
  const SPOTS = [...BESIDE, ...place.windows.map((w) => [w.u, -0.62, PI])];
  function strip() { for (const o of [...heroes.children, ...front.display.children]) {
    o.removeFromParent();
    o.traverse(({ userData, material: a, geometry }) => {
      if (userData.dispose) { userData.dispose(); }
      else if (a?.isMeshBasicMaterial) { a.map?.dispose(); a.dispose(); geometry.dispose(); }
    });
  } }
  const POST = [[0.085, 0], [0.085, 0.008], [0.03, 0.016], [0.007, 0.024], [0.007, 0.9]];
  let looks = new Map();
  function dress(picks, heading) {
    const shown = new Map(); // a piece that suits several people stands there once, for all of them
    for (const p of picks) { shown.set(p.piece, [...(shown.get(p.piece) || []), p.for]); }
    const pieces = [...shown].map(([piece, people]) => ({ piece, people }));
    const tops = pieces.filter((p) => onTop(p.piece)).slice(0, 2);
    const rest = pieces.filter((p) => !tops.includes(p));
    const key = JSON.stringify(picks.map((p) => [p.piece, p.for, heading(p.for)]));
    if (key === dressed) { return looks; }
    dressed = key; looks = new Map(); unshot = true; baked = false;
    strip(); // at once: what was put aside or forgotten is not shown a moment longer
    const next = new THREE.Group(), outer = new THREE.Group(), found = [], posts = mason();
    const seat = (p, x, z, yaw) => { // where each stands, a step off the piece and to its side
      const sides = [1, -1].map((k) => yaw + (x < 0 ? -0.85 : 0.85) * k)
        .map((a) => ({ x: x + sin(a), z: z + cos(a), yaw: a + PI }))
        .filter((o) => {
          const q = city.world(AWAY + o.x, o.z);
          return city.open(q.x, q.z, 0.3);
        });
      for (const id of (p?.people || []).filter((o) => !looks.has(o)).slice(0, sides.length)) {
        const at = sides.shift();
        looks.set(id, { ...at, x: AWAY + at.x });
      }
    };
    const title = (p) => (id) => [label(id), ...(p?.people || []).map(heading)].join(" · ");
    tops.forEach((p, i) => {
      const a = STANDS.table.anchors[i + 1], piece = goods.make(p.piece);
      piece.position.set(a.x, a.y, a.z - 5.3); piece.rotation.y = a.yaw;
      next.add(piece, tag(p.people.map(heading), a.x, a.y + 0.056, -5));
      seat(p, a.x * 1.2, -5.3, a.x < 0 ? -QUARTER : QUARTER);
      found.push({ ...thing("piece", a.x, -5.3, 0.25, ROUND[1].d / 2, () => pieceCard(p.piece)), id: p.piece,
        label: () => title(p)(p.piece) });
    });
    SPOTS.forEach(([x, z, yaw], i) => {
      const p = rest[i], id = p ? p.piece : USUAL[i];
      if (!id) { return; }
      found.push(...set(next, standFor(id), x, z, yaw, [id, 0], i > 1 ? 0.14 : 0, title(p)));
      seat(p, x, z, yaw);
      if (p && i < 2) { // the card on a post of its own, towards the way in
        const px = x + (x < 0 ? 0.62 : -0.62), pz = z + 0.42;
        posts.turn(px, 0, pz - 0.02, POST, HUES.b);
        next.add(tag(p.people.map(heading), px, 0.95, pz));
      }
      if (i > 1) { set(outer, standFor(id), x, z, 0, [id, 0], 0.46); } // the same, for the street
    });
    if (rest.length) {
      const mesh = new THREE.Mesh(posts.geometry(), goods.surface("brass"));
      mesh.userData.dispose = () => mesh.geometry.dispose();
      whole(mesh); next.add(mesh);
    }
    heroes.add(next); front.display.add(outer);
    if (wornIds.size) { worn(); }
    annex.items = [...items, ...found];
    turn = turn.then(async () => {
      const stale = () => gone || key !== dressed;
      if (stale()) { return; }
      group.updateMatrixWorld(true);
      await light.bake(next, lamps);
      outer.updateMatrixWorld(true);
      await light.bake(outer, place.windows.map((w) => ({ x: w.u, y: 3, z: -0.1, power: 1.5,
        angle: 0.8, to: [w.u, 1.2, -0.7] })));
      if (stale()) { return; }
      if (wornIds.size) { worn(); }
      baked = true;
      if (!inside) { portrait(); }
    }).catch((error) => console.warn("The shop's display", error));
    return looks;
  }
  function tag(lines, x, y, z) { // a small card
    const canvas = document.createElement("canvas"), c = canvas.getContext("2d");
    canvas.width = 256; canvas.height = 128;
    c.fillStyle = "#fbf6ea"; c.fillRect(0, 0, 256, 128);
    c.strokeStyle = "#b98a45"; c.lineWidth = 3; c.strokeRect(9, 9, 238, 110);
    Object.assign(c, { fillStyle: "#2a2019", textAlign: "center", textBaseline: "middle",
      font: `italic 500 ${lines.length > 1 ? 30 : 36}px Georgia, 'Songti SC', serif` });
    lines.slice(0, 3).forEach((text, i, all) => {
      c.fillText(text, 128, 66 + (i - (all.length - 1) / 2) * 32, 210);
    });
    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace; map.anisotropy = 4;
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.22, 0.11),
      new THREE.MeshBasicMaterial({ map, color: 0xd8cdbd }));
    mesh.position.set(x, y, z); mesh.rotation.x = -0.25;
    return mesh;
  }

  const annex = { y: base, top: base + TALL, stonework, items, exit, staff: staff?.at,
    contains: (x, z, r = 0) => Math.abs(x - AWAY) < HALF - r && z < -r && z > r - DEEP };
  function dispose() {
    if (gone) { return; }
    gone = true;
    group.removeFromParent();
    strip();
    staff?.dispose();
    group.traverse((o) => { if (o.isMesh && !o.isSkinnedMesh) { o.geometry.dispose(); } });
    meshes.forEach(({ geometry, material: a }) => {
      geometry.dispose();
      if (!a.userData.shop) { a.alphaMap?.dispose(); a.dispose(); }
    });
    shots.forEach((o) => o?.dispose());
    offM?.(); mRt?.dispose(); mm.dispose();
    front.sight.uniforms.uGain.value = 0; front.sight.uniforms.uShot.value = null;
    light.dispose(); goods.dispose();
  }
  const stand = (x, z) => ({ x: AWAY + x, z, yaw: PI });
  // where one stands to look at what is on show, apart from each other and off the way in
  function places() {
    const found = [];
    for (const o of items) {
      if (o.kind !== "piece") { continue; }
      const at = [0, 0.7, -0.7].map((k) => {
        const a = o.yaw + k, r = o.d + 0.85;
        return { x: o.x + sin(a) * r, z: o.z + cos(a) * r, yaw: a + PI };
      }).find((p) => {
        const q = city.world(p.x, p.z);
        return p.z < -4 && city.open(q.x, q.z, 0.34) &&
          found.every((f) => Math.hypot(f.x - p.x, f.z - p.z) > 1.2);
      });
      if (at) { found.push(at); }
    }
    return found;
  }
  return {
    // (to the left: past the user, the table and the counter are in the picture)
    annex, goods, worn, dress, dispose, places, staff,
    piece(walk) { // the one the guest stands at, whoever stands there as well
      helper.busy = true;
      const { action } = city.nearby(walk, []);
      helper.busy = false;
      return action?.kind === "piece" ? action : null;
    },
    entry: stand(-1.05, -3),
    doorway: stand(0, -0.75),
    light: { room: group, toward: new THREE.Vector3(0.35, 0.85, 0.4).normalize(), color: 0xffe3c2,
      sun: 1.1, envMap: light.envMap, gain: 0.8, open: 1.35 },
    get mirrored() { return inside && mirrored; },
    // the street is still there: its picture for the panes, without the walkers
    square({ me, people, waiting = [] }) {
      const seen = [me, ...people.map((o) => o.sub), ...waiting].map((s) => s.object);
      if (env.debug?.passing?.group) { seen.push(env.debug.passing.group); }
      scene.traverse((o) => { if (o.isPoints) { seen.push(o); } }); // no snowflake stands still
      const was = seen.map((o) => o.visible);
      seen.forEach((o) => { o.visible = false; });
      try { shoot(front.root, 0, outside); } finally {
        seen.forEach((o, i) => { o.visible = was[i]; });
      }
    },
    open(value) {
      inside = group.visible = value;
      if (value) { staff?.enter(); } else { staff?.leave(); }
      if (!value && unshot) {
        if (baked) { portrait(); } else { front.sight.uniforms.uGain.value = 0; }
      }
    },
    frame(dt, walker) {
      mW = walker;
      const yaw = (world.visit?.walk.yaw ?? 0) - city.angle; // the user looks into the mirror
      mirrored = before(walker) && sin(yaw) * ms + cos(yaw) * mc < -0.5;
      outside.uniforms.uBack.value.copy(group.matrixWorld).invert();
      if (!staff || !inside) { return; }
      staff.step(dt);
      // (who is asked whether they would like to try it on finds the piece at hand, not the assistant)
      const away = staff.clerk.out, eye = look.camera?.position;
      Object.assign(helper, staff.at, { d: away ? 0.4 : 1, by: !away ? 0 : staff.clerk.says ? 2 : 0.6 });
      // (nobody looks out from inside somebody's head)
      staff.body.visible = !eye || staff.body.getWorldPosition(mC).setY(eye.y).distanceTo(eye) > 0.4 * M;
    },
  };
}
