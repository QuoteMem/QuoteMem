/* Veined stone floor, brass inlay, flat silk square, stands, private corner, sheers and light. */
import * as THREE from "./three.js";
import { slices } from "./real-grow.js";
import { mason } from "./real-shop.js";
import { SURFACES, TILES } from "./real-shop-pieces.js";

const { BufferGeometry, BufferAttribute, Mesh, Object3D, MeshBasicMaterial, DoubleSide, CustomBlending, DstColorFactor, ZeroFactor } = THREE;
const { PI, sin, cos, abs, min, max, hypot, round, exp } = Math, TAU = 2 * PI, B = [-1, 1];
const BR = 0xc9a25c, GR = 0x1a3228, SK = 0xcbbfae;
const STACK = [0xe4d9c4, 0xa88257, 0x581f2a, 0x1c2536, 0x243f35, 0x8c8577];
const mix = (a, e, t) => a + (e - a) * t, clp = (x, a = 0, e = 1) => min(e, max(a, x));
export const num = (s) => s.split(/[\n|]/).map((l) => l.trim().split(" ").map(Number));

function craft(q = 1) {
  const p = [], n = [], t = [], c = [], s = [], ix = [], sg = (m) => max(4, round(m * q));
  let sf, tl, tn, op, X = 0, Y = 0, Z = 0, C = 1, S = 0;
  const b = {
    sg,
    at(x = 0, y = 0, z = 0, a = 0) { X = x; Y = y; Z = z; C = cos(a); S = sin(a); return b; },
    p(nm, hx, r0, ao = .86) {
      const [l, r, m, sh] = SURFACES[nm];
      sf = [l, round((r0 ?? r) * 255), m * 255, round(sh * 255)]; tl = TILES[l]; tn = [hx >> 16, hx >> 8 & 255, hx & 255]; op = round(clp(ao) * 255); return b;
    },
    s(nu, nv, fn, wr = 0, col, su = 1, sv = 1, u0 = 0, v0 = 0) {
      const w = nu + 1, P = [], k = p.length / 3, g0 = (i, j) => P[clp(j, 0, nv) * w + (wr ? (i + nu) % nu : clp(i, 0, nu))];
      const sub = (a, e) => a.map((v, m) => v - e[m]);
      for (let j = 0; j <= nv; j++) { for (let i = 0; i <= nu; i++) { P.push(fn(i / nu, j / nv, j)); } }
      P.forEach(([x, y, z], m) => {
        const i = m % w, j = m / w | 0, u = i / nu, v = j / nv, q0 = [X + x * C + z * S, Y + y, Z - x * S + z * C];
        const [ux, uy, uz] = sub(g0(i + 1, j), g0(i - 1, j)), [vx, vy, vz] = sub(g0(i, j + 1), g0(i, j - 1)), cl = col ? col(u, v, ...q0) : tn;
        const mx = uy * vz - uz * vy, my = uz * vx - ux * vz, mz = ux * vy - uy * vx, l = hypot(mx, my, mz) || 1;
        p.push(...q0); n.push((mx * C + mz * S) / l, my / l, (-mx * S + mz * C) / l);
        t.push(u0 + u * su * tl[0], v0 + v * sv * tl[1]); s.push(...sf); c.push(cl[0], cl[1], cl[2], cl[3] ?? op);
        if (i < nu && j < nv) { ix.push(k + m, k + m + 1, k + m + w + 1, k + m, k + m + w + 1, k + m + w); }
      });
      return b;
    },
    tr(pts, m = 18, su = 1.2, sv = .8, sx = 1, sz = 1, sy = 1) {
      const P = num(pts); return b.s(sg(m), P.length - 1, (u, v, j) => [P[j][0] * sx * sin(u * TAU), P[j][1] * sy, P[j][0] * sz * cos(u * TAU)], 1, 0, su, sv);
    },
    rd: (a, e, r0, r1 = r0, m = 6) => b.s(sg(m), 3, (u, v, j) => {
      const o = j < 2 ? a : e, r = j % 3 ? (j < 2 ? r0 : r1) : 1e-4; return [o[0] + r * sin(u * TAU), o[1], o[2] + r * cos(u * TAU)];
    }, 1, 0, .4, 1),
    fold: (w, h, d) => b.s(sg(20), 5, (u, v, j) => { // something soft, folded or packed: round corners and edges
      const k = [.9, .985, 1, .97, .86, 1e-3][j], q = (t) => Math.sign(t) * abs(t) ** .32;
      return [w / 2 * k * q(sin(u * TAU)), h * [0, .14, .5, .86, 1, 1][j], d / 2 * k * q(cos(u * TAU))];
    }, 1, 0, w * 2, h * 3),
    bx: (w, h, d, y = 0) => b.s(4, 2, (u, v, j) => {
      const r = j < 2 ? .7071 : 1e-3, a = (u * 4 + .5) * PI / 2; return [w * r * sin(a), y + (j ? h : 0), d * r * cos(a)];
    }, 1, 0, w + d, h),
    g() {
      const g = new BufferGeometry();
      [["position", p, 3], ["normal", n, 3], ["uv", t, 2], ["color", c, 4, 2], ["surf", s, 4, 1]].forEach(([k, a, z, u]) =>
        g.setAttribute(k, new BufferAttribute(u ? new Uint8Array(a) : new Float32Array(a), z, u > 1)));
      g.setIndex(ix); g.computeBoundingBox(); return g;
    },
  };
  return b;
}

export function fitPiece({ geometry: g }, fn = (P, S, v) => P.getY(v) > 1.495 && (S.getX(v) === 6 || S.getZ(v) > 200)) {
  const P = g.attributes.position, S = g.attributes.surf, I = g.index.array, o = [];
  for (let i = 0; i < I.length; i += 3) { if (![0, 1, 2].some((k) => fn(P, S, I[i + k]))) { o.push(I[i], I[i + 1], I[i + 2]); } }
  g.setIndex(o);
}

// Veined marble pedestals, slim vitrine, alcove lamps and two standing dressed figures.
export function makeStand(name, goods, fig = "") {
  if (name === "rail" || name === "table" || name === "shelf") {
    const o = new Object3D();
    if (name === "shelf") { o.userData.lamps = [...[2.68, 1.38, .9].map((y) => ({ x: -.44, y, z: .2, to: [-.44, y - .9, 0], power: y > 2 ? 2.4 : 1.5, angle: y > 2 ? .4 : 1.15, reach: y > 2 ? 2.4 : .8, color: 0xffe0b0 }))]; }
    return o;
  }
  if (name === "case") {
    const m = goods.stand("case"); fitPiece(m, (P, S, v) => P.getY(v) < .865);
    m.userData.lamps = [-.42, .42].map((x) => ({ x, y: 1.21, z: .18, to: [x, .91, 0], power: 1.4, angle: 1.1, reach: .65, color: 0xffe2b4 })); return m;
  }
  const b = craft(1), wrap = () => { const g = b.g(), m = new Mesh(g, goods.main); m.userData.dispose = () => g.dispose(); return m; };
  if (fig) {
    const bl = fig === "blazer-ink", tr = bl ? 0x1c212b : 0x2c241e, sk = () => b.p("linen", SK, .78, .84), wl = () => b.p("wool", tr, .9, .82);
    b.p("brass", BR, .2).tr(".21 0|.205 .014|.001 .014")
      .at(0, 1.45, -.012).p(bl ? "cotton" : "knit", bl ? 0xf2eee6 : 0xe4dac8, .85).tr(".064 0|.058 .052", 12);
    sk().at(0, 1.47, -.012, bl ? -.14 : .14).tr(".045 0|.039 .11|.064 .18|.066 .235|.043 .28|.001 .29", 14, 1.2, .8, .88, 1.06);
    wl().at(0, .77).tr(".136 0|.134 .14|.001 .14", 12, 1.2, .8, 1, .7).at();
    for (const s of B) {
      const z = s > 0 ? .022 : -.018;
      if (bl) { b.p("cotton", 0xf2eee6, .85).rd([s * .218, .874, .041], [s * .218, .852, .043], .028); }
      sk().rd([s * .218, .89, .038], [s * .212, .745, .066], .024, .013); wl().rd([s * .072, .84, 0], [s * .085, .04, z], .074, .046);
      b.at(s * .088, 0, z + .036).p("leather", bl ? 0x261a13 : 0x5c3924, .36, .8).tr(".056 0|.058 .024|.04 .042|.001 .044", 10, 1, 1, .66, 1.75).at();
    }
    return wrap();
  }
  return name === "plinth" ? (b.at(0, 0, 0, PI / 8).p("brass", BR, .2).tr(".235 0|.22 .032|.21 .032|.195 .06", 8).tr(".205 .718|.205 .732", 8)
    .p("marble", 0xb8afa0, .16, .72).tr(".198 .06|.185 .718", 8, .6, .6).tr(".218 .732|.23 .775|.001 .775", 8, .45, .45), wrap()) : null;
}

function buildFloor(b, { marble: M, brass: R, wood: W }, low, night) {
  const day = clp(1 - night), sb = low ? 4 : 6, rb = (x, z, w, d) => R.box(x, 8e-4, z, w, 1.2e-3, d, BR, { not: "d" });
  M.face([-9.65, -3e-3, .2], [19.3, 0, 0], [0, 0, -14.8], 0x182f26, { step: .9 });
  B.forEach((s) => { rb(0, -7.24 + s * 6.52, 17.62, .018); rb(s * 8.8, -7.24, .018, 13.04); rb(0, -5.3 + s * 3.1, 7.62, .012); rb(s * 3.8, -5.3, .012, 6.2); });
  for (let j = 0; j < 4; j++) {
    for (let i = 0; i < 5; i++) {
      const h = abs(sin(i * 13 + j * 7) * 999) % 1, tn = 165 + 9 * h;
      b.at().p("marble", 0xaa9e8d, .21, .7).s(sb, sb, (u, v) => [-8.798 + i * 3.52 + u * 3.516, 0, -.722 - j * 3.26 - v * 3.256], 0,
        (u, v, x, y, z) => [tn, tn * .93, tn * .83, 255 * (.66 + .08 * day * clp((z + 9) / 9))], 4.2, 3.9, .15 + i * .41 + h * .2, .12 + j * .47 + h * .15);
    }
  }
  [1, 2, 3, 4].forEach((i) => { rb(-8.8 + i * 3.52, -7.24, 5e-3, 13.04); if (i < 4) { rb(0, -.72 - i * 3.26, 17.6, 5e-3); } });
  rb(-8.15, -13.9, 2.7, .016);
  for (let k = 0; k < 33; k++) {
    const c = k % 11, r = k / 11 | 0, d = c + r & 1;
    W.face([-9.42 + c * .24, 2e-3, -14.56 + r * .2 - (d ? 0 : .07)], [.24, 0, d ? .22 : -.22], [d ? .06 : -.06, 0, -.06], [0x6b472f, 0x5d3d28, 0x765036][(c * 3 + r) % 3]);
  }
}

function buildStages(b, { brass: R, glow: G, marble: M, wood: W }, place, layout, low) {
  R.turn(0, 0, -5.3, num(".46 0|.45 .03|.22 .03|.13 .16|.11 .46|.18 .7|.42 .738|.926 .738|.926 .776"), BR, 32);
  b.at(0, 0, -5.3).p("marble", 0x234235, .15, .72).tr(".916 .74|.916 .78|.001 .78", 32, .8, .8).at(0, .78, -5.3, .05).p("silk", 0xe2d7c3, .42, .88).bx(.42, 2e-3, .36);
  B.forEach((s) => b.at(s * .5, .774, -5.3, -s * .2).p("leather", 0x452818, .42, .84).bx(.43, 7e-3, .33).p("leather", 0x684028, .46, .86).bx(.39, 3e-3, .29, 5e-3));
  for (const [r, yc, pt, rl] of [[1.62, 4.42, .17, -.12], [1.05, 4.08, -.2, .18]]) {
    const at = (u, d = 0, dy = 0) => { const x = (r + d) * cos(u * TAU), z = (r + d) * sin(u * TAU), y = x * sin(rl) + dy; return [x * cos(rl), yc + y * cos(pt) - z * sin(pt), -5.3 + y * sin(pt) + z * cos(pt)]; };
    b.at().p("brass", 0xd4ad63, .18, .94).s(low ? 24 : 38, 6, (u, v) => at(u, .016 * cos(v * TAU), -.022 * sin(v * TAU)), 1, 0, 6, .2);
    for (let i = 0, m = low ? 16 : 24; i < m; i++) { const a = at(i / m, -.016), e = at((i + 1) / m, -.016), d = e.map((v, k) => v - a[k]); G.face(a, d, [0, .016, 0], 0xffe0ae); G.face(e, d.map((v) => -v), [0, .016, 0], 0xffe0ae); }
    [.08, .41, .74].forEach((u) => { const h = at(u); R.box(h[0], h[1], h[2], 4e-3, 7.24 - h[1], 4e-3, BR); });
  }
  if (place.windows[0]) {
    const x = -place.windows[0].u; R.box(x, 2.38, -.12, 1.18, .014, .014, BR);
    B.forEach((s) => { R.box(x + s * .52, 2.38, -.06, .016, .016, .12, BR); R.box(x + s * .48, 2.355, -.12, .018, .036, .022, BR); });
    b.at(x, 1.84, -.12, PI).p("print", 0xffd59c, .38, .92).s(12, 12, (u, v) => [(u - .5) * 1.04, (v - .5) * 1.04, 8e-3 * sin(u * PI) * (1 - .5 * v)]);
  }
  layout.forEach(([nm, rx, rz, ry], at) => {
    const c = cos(ry), s = sin(ry), put = (g, lx, y, lz, w, h, d, hx = BR) => g.box(rx + lx * c + lz * s, y, rz - lx * s + lz * c, abs(c) * w + abs(s) * d, h, abs(s) * w + abs(c) * d, hx);
    if (nm === "shelf") {
      num("0 -.44 .934 .01 1.24 .034 .36 5650726|1 -.44 .938 .191 1.246 .026 .008|2 -.44 .928 .14 1.12 .006 .01 16769716|1 -.88 .854 -.04 .016 .08 .24|1 0 .854 -.04 .016 .08 .24")
        .forEach(([k, ...a]) => put([W, R, G][k], ...a));
      // two more boards, above and below, with a few things nobody can choose
      const on = (lx, y, a = 0) => b.at(rx + lx * c, y, rz - lx * s, ry + a);
      for (const y of [.47, 1.42]) {
        num(`0 -.44 ${y} .01 1.24 .034 .36 5650726|1 -.44 ${y + .004} .191 1.246 .026 .008|2 -.44 ${y - .006} .14 1.12 .006 .01 16769716`)
          .forEach(([k, ...a]) => put([W, R, G][k], ...a));
        const up = y > 1, lx = up === at % 2 > 0 ? -.78 : -.12;
        for (let k = 0; k < (up ? 3 : 4); k++) {
          on(lx, y + .036 + k * .052, .03 * (k % 3 - 1)).p("knit", STACK[(at + k + (up ? 2 : 0)) % STACK.length], .95, .86).fold(.33, .05, .25);
        }
        const x = lx < -.4 ? -.2 : -.7;
        if (up) {
          on(x, y + .034).p("linen", 0xe9dfcd, .8, .9).tr(".12 0|.12 .13|.126 .13|.126 .165|.001 .165", 18).p("silk", 0x1f3a31, .4, .9).tr(".122 .055|.123 .06|.123 .08|.122 .085", 18);
        } else { on(x, y + .034, .08).p("leather", STACK[(at + 1) % STACK.length], .4, .86).fold(.36, .13, .24).p("brass", BR, .2).bx(.05, .03, .252, .07); }
      }
    } else if (nm === "case") {
      B.forEach((k) => B.forEach((z) => R.turn(rx + k * .8 * c + z * .24 * s, 0, rz - k * .8 * s + z * .24 * c, [[.013, 0], [.013, .875]], BR, 8)));
      G.face([rx - .8 * c + .27 * s, 1.224, rz + .8 * s + .27 * c], [1.6 * c, 0, -1.6 * s], [0, -6e-3, 0], 0xffe2b4);
    } else if (nm === "rail") {
      B.forEach((k) => { put(M, k * .58, 0, 0, .11, .036, .34, GR); R.turn(rx + k * .58 * c, .036, rz - k * .58 * s, [[.011, 0], [.011, 1.6]], BR, 10); });
      put(R, 0, 1.622, 0, 1.18, .02, .02);
      [-.46, 0, .46].forEach((lx, i) => b.at(rx + lx * c, 1.64, rz - lx * s, ry + .75).p("wood", 0x8a6440).bx(.28, .022, .016, -.19)
        .p("brass", BR, .2).rd([0, -.168, 0], [0, 0, 0], 2.4e-3).p("wool", [0x182235, 0x203137, 0x22382e][i], .9, .86)
        .tr(".001 -1.02|.205 -1.02|.19 -.58|.2 -.34|.18 -.205|.055 -.168|.001 -.168", 14, 1.2, .8, 1, .28, .93 + .06 * (i & 1)));
    }
  });
}

function buildCorner(b, { brass: R, marble: M, lacquer: K, velvet: V }, low, block) {
  b.at(-5.35, 0, -11.15, .04);
  [[2.84, 0x675e50], [2.76, 0x22362d], [2.44, 0x947a4e], [2.4, 0x867b6b]].forEach(([w, h], i) => b.p("wool", h, .94, .46).bx(w, 1e-3, w - .58, 3.5e-3 + i * 1e-3));
  const tx = -5.35, tz = -11.62, s2 = low ? 14 : 18, q0 = (u) => abs(sin(u * PI * 10));
  for (const [x, z, a] of [[-6.05, -10.88, .72], [-4.58, -11.38, -.58]]) {
    block(x, z, a, .8, .8, .8); R.turn(x, 7e-3, z, [[.34, 0], [.34, .055]], BR, 18); V.turn(x, .062, z, num(".35 0|.36 .26|.31 .34|.001 .35"), 0x581f2a, 18);
    b.at(x, 0, z, a).p("velvet", 0x581f2a, .92, .82).s(b.sg(24), b.sg(8), (u, v) => {
      const w = PI - (u - .5) * 4.2, i = v < .45, t = i ? (.45 - v) / .45 : (v - .45) / .55, q = .013 * q0(u) * abs(sin(t * PI * 3)) * sin(t * PI);
      const r = (i ? .285 - .02 * t - q : .38 - .015 * t + q) - .035 * exp(-81 * (v - .45) ** 2);
      return [sin(w) * r, mix(.78 - .21 * (2 * u - 1) ** 2, i ? .36 : .06, t ** 1.12), cos(w) * r];
    }, 0, (u, v) => { const s = .72 + .28 * q0(u) * (.5 + .5 * abs(sin(v * PI * 6))); return [88 * s, 31 * s, 42 * s]; }, 1.6, .8);
  }
  block(tx, tz, 0, .5, .5, .75);
  R.turn(tx, 7e-3, tz, num(".17 0|.17 .02|.022 .032|.016 .48|.245 .486|.245 .514"), BR, s2);
  M.turn(tx, .514, tz, num(".228 0|.228 .008|.001 .008"), GR, s2); K.turn(tx, .522, tz, num(".04 0|.06 .055|.046 .11|.032 .155|.026 .15"), 0xd8cfc0, 12);
  for (let i = 0; i < 6; i++) {
    const r = i ? .045 + i % 3 * .014 : 0, x = tx + cos(i * 2.4) * r, z = tz + sin(i * 2.4) * r, y = .83 - i * .014;
    b.at().p("lacquer", 0x284232, .65).rd([tx, .65, tz], [x, y, z], 4e-3, 3e-3, 4).at(x, y, z).p("silk", [0xf2e9da, 0xdba5aa, 0xf0e5df, 0xc7a36b][i & 3], .6).tr(".002 0|.02 .008|.034 .02|.002 .014", 7);
  }
  block(-8.95, -12.55, 1.12, 1.02, .28, 2.38);
  b.at(-8.95, 0, -12.55, 1.12).p("brass", BR, .18, .92).bx(1.02, .024, .22).bx(.96, 2.34, .026, .024)
    .p("mirror", 0xeee8dc, .09, .98).s(1, 1, (u, v) => [(u - .5) * .92, .042 + v * 2.3, .016]).at(0, .965, -11.6).p("leather", 0x5c3822, .42, .84).bx(2.54, .022, .58);
  for (const [x, y, z, w, h, d, a] of num("-.94 .987 -11.53 .34 .105 .27 .08|-.91 1.092 -11.52 .25 .082 .19 -.14|-.55 .987 -11.58 .23 .078 .22 .22")) {
    b.at(x, y, z, a).p("linen", 0xf0e8da, .8, .92).bx(w, h, d).p("silk", 0x581c26, .34, .92).bx(.024, h + 4e-3, d + .01).bx(w + .01, h + 4e-3, .024).bx(.09, .016, .036, h);
  }
}

function buildOverlays(place, layout, stands, night, low) {
  const sh = mason(true), sd = mason(true), day = clp(1 - night), H = place.door.height + .1, hx = day > .4 ? 0xf3ead8 : 0xb59f80, opt = { step: .45, shade: (u, v) => .94 + .06 * v };
  const pad = (x, z, rx, rz, a = 0, dk = .32) => {
    const c = cos(a), s = sin(a), u = [2 * rx * c, 0, -2 * rx * s], v = [-2 * rz * s, 0, -2 * rz * c];
    sd.face([x - (u[0] + v[0]) / 2, 8e-3, z - (u[2] + v[2]) / 2], u, v, 0xffffff, { step: max(rx, rz) / (low ? 2 : 3), shade: (p, q) => mix(dk, 1, clp(hypot(2 * p - 1, 2 * q - 1)) ** 1.35) });
  };
  [...place.windows.map((w) => (pad(w.u, -.55, w.width * .56, .68), [w.u, .43, -.09, w.width - .08, H - .56])), ...[-3.1, 0, 3.1].map((u) => [u, 3.68, -.06, 2.78, 2.54])]
    .forEach(([x, y, z, w, h]) => sh.face([x - w / 2, y, z], [w, 0, 0], [0, h, 0], hx, opt));
  for (const [nm, x, z, a] of layout) {
    if (nm !== "shelf") { const [w, , d] = { table: [1.84, 0, 1.84], rail: [1.24, 0, .38] }[nm] || stands[nm].size; pad(x, z, w * .66 + .12, d * .66 + .12, a, nm === "rail" || nm === "case" ? .48 : .3); }
  }
  num("0 -11.6 1.66 .62 0 .28|-6.05 -10.88 .52 .52|-4.58 -11.38 .52 .52|-5.35 -11.62 .32 .32|-8.95 -12.55 .62 .26 1.12|-3.1 -4.7 .42 .42 0 .42|3.1 -4.7 .42 .42 0 .42").forEach((l) => pad(...l));
  const mk = (g, o) => Object.assign(new Mesh(g.geometry(), new MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false, ...o })), { renderOrder: 1 });
  return [mk(sh, { opacity: .44 + .14 * day, side: DoubleSide }), mk(sd, { blending: CustomBlending, blendSrc: DstColorFactor, blendDst: ZeroFactor, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 })];
}

export function buildLamps(place, layout = [], night = 0) {
  const day = clp(1 - night), eve = 1 + .16 * night, out = [];
  const sp = (x, y, z, tx, ty, tz, p, a = .25, r = 2.85, color = 0xffdca6, k = eve) => p * k > .01 && out.push({ x, y, z, to: [tx, ty, tz], power: p * k, angle: a, reach: r, color });
  for (const [nm, x, z] of layout) {
    if (nm !== "shelf" && abs(x) < 8) { const tb = nm === "table"; sp(x * .94, tb ? 3.85 : 3.22, z + .12, x, tb ? .8 : 1.02, z, tb ? 2.6 : nm === "case" ? 2.2 : 2.4, tb ? .34 : .25, tb ? 3.8 : 2.95); }
  }
  num(`-2.95 3.25 -4.58 -3.1 .95 -4.7 2.4|2.95 3.25 -4.58 3.1 .95 -4.7 2.4
-.85 3.2 -11.25 -.82 1.02 -11.56 2.05 .3|1.08 1.28 -11.57 .88 .98 -11.6 1.35 .65 1.7
-5.25 3.25 -11.2 -5.35 .65 -11.62 1.5 .36 3|-8.1 3.25 -12.2 -8.95 1.25 -12.55 1.3 .42
0 2.95 -13.9 0 1.45 -14.48 1.1 .7 2.6|6.8 2.95 -13.9 6.8 1.1 -14.48 1.45 .66 2.5
0 4.65 -5.8 0 7.28 -6 .62 1.05 4.8|-8.15 3.22 -2.8 -8.65 1.15 -2.8 2.2 .32`).forEach((l) => sp(...l));
  place.windows.forEach(({ u }, i) => {
    if (!i) { sp(-u, 2.85, -.45, -u, 1.8, -.1, 2, .5, 2.4); sp(0, 2.2, -.2, 0, .9, -2.2, .26, .72, 3.2, 0xffe9cc, day); }
    sp(u, 2.75, -.22, u, 1.2, -.6, 1.9, .48, 2.7); sp(u, 1.95, -.25, u * .94, .95, -2.1, .38, .72, 3.4, 0xffecd2, day);
  });
  B.forEach((s) => {
    const cw = (x, z, tx, tz) => sp(s * x, 3.34, z, s * tx, 1.65, tz, .82, .58, 2.4);
    [-2.8, -7.38, -10.55].forEach((z) => sp(s * 9.05, 2.95, z, s * 9.75, 1.35, z, 1.35, .7, 2.5));
    [-1, -5.1, -9, -12.6].forEach((z) => cw(9.12, z, 9.48, z)); [2.5, 5.2].forEach((x) => cw(x, -13.88, x, -14.22));
  });
  return out;
}

export async function buildDecor({ goods, place, parts, layout, stands, low, night, block }) {
  const b = craft(low ? .55 : 1); let ov = [];
  await slices(4, 6, (i) => [() => buildFloor(b, parts, low, night), () => buildStages(b, parts, place, layout, low),
    () => buildCorner(b, parts, low, block), () => { ov = buildOverlays(place, layout, stands, night, low); }][i]());
  return [new Mesh(b.g(), goods.main), ...ov];
}
