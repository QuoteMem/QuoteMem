/* Shapes and cloth textures of the 24 goods and 10 stands (worker-safe). */

const { PI, sin, cos, abs, min, max, hypot, floor, round, sign, sqrt, ceil, exp, asin, atan2 } = Math;
const TAU = 2 * PI, O = [0, 0, 0], FX = [1, 0, 0], UP = [0, 1, 0], DN = [0, -1, 0], FZ = [0, 0, 1], SIDES = [1, -1];
const mix = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => min(b, max(a, x));
const ease = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const bell = (x, c, w) => exp(-(((x - c) / w) ** 2));
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const sub = (a, b) => add(a, b, -1);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const long = (a) => hypot(a[0], a[1], a[2]);
const near3 = (a, i, j) => hypot(a[i] - a[j], a[i + 1] - a[j + 1], a[i + 2] - a[j + 2]);
const unit = (a) => { const l = long(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const lerp = (a, b, t) => a.map((x, i) => mix(x, b[i], t));
const pow = (c, k) => sign(c) * abs(c) ** k;
const oval = (u, a, b = a, k = 1) => [a * pow(cos(u * TAU), k), b * pow(sin(u * TAU), k)];
const wave = (x, s = 0) => (sin(x * 1.7 + s) + sin(x * 2.9 + s * 2.3) + sin(x * 5.3 + s * 4.1)) / 3;
const count = (n, f) => Array.from({ length: n }, (_, i) => f(i));

const bend = (a, b, c, d, f) => b.map((v, k) => v + 0.5 * f * (c[k] - a[k]
  + f * (2 * a[k] - 5 * v + 4 * c[k] - d[k] + f * (3 * (v - c[k]) + d[k] - a[k]))));
// Catmull-Rom curve for t in [0, 1]
export function spline(q, loop) {
  const n = q.length - (loop ? 0 : 1), at = (i) => (loop ? q[(i + n) % n] : q[clamp(i, 0, n)]);
  return (t) => { const x = clamp(t) * n, i = min(floor(x), n - 1); return bend(at(i - 1), at(i), at(i + 1), at(i + 2), x - i); };
}

// [layer, roughness, metalness, sheen]
export const SURFACES = Object.freeze({
  wool: [0, 0.92, 0, 0.7], knit: [1, 0.95, 0, 0.8], cable: [2, 0.95, 0, 0.8], silk: [3, 0.42, 0, 0.35],
  linen: [4, 0.88, 0, 0.3], canvas: [4, 0.93, 0, 0.35], leather: [5, 0.45, 0, 0], wood: [6, 0.38, 0, 0],
  marble: [7, 0.16, 0, 0], print: [8, 0.42, 0, 0.3], brass: [9, 0.24, 1, 0], steel: [9, 0.2, 1, 0],
  lacquer: [9, 0.3, 0, 0], plaster: [9, 0.85, 0, 0], shell: [9, 0.52, 0, 0.15], cotton: [9, 0.85, 0, 0.3],
  velvet: [10, 0.95, 0, 1], mirror: [11, 0.02, 1, 0], glow: [11, 1, 0, 0], strap: [12, 0.42, 0, 0],
});
// repeats per metre [u, v] for each layer
export const TILES = [[18, 18], [20, 20], [8, 8], [30, 30], [16, 16], [16, 16], [1.6, 0.8], [0.55, 0.55], [1, 1], [5, 5], [16, 16], [1, 1], [1, 26]];
const COGNAC = 0x643f2b, NAVY = 0x192133, FG = { even: 0.5, grain: 1.6 }, TONE = { brass: 0xc9a25c, steel: 0xc4c8cc, wood: 0x5e4231, linen: 0xd9cdb8, marble: 0xdad3c8, strap: COGNAC };
const across = (sq) => (u, v, U, V) => [0.5 + 0.5 * pow(cos(u * TAU), sq), V];

function modeller(q) {
  const out = { p: [], n: [], t: [], c: [], s: [], i: [], stiff: [] }, s = (n) => max(min(n, 5), round(n * q)), r = (n) => max(min(n, 12), round(n * (0.28 + 0.72 * q)));
  let surf, tone, frame = { hand: 1, dir: (v) => v, pos: (v) => v };
  const k = {
    out, s, r, q, hand: () => frame.hand,
    point(p, n, u, v, shade = 1) {
      out.p.push(...frame.pos(p)); out.n.push(...frame.dir(long(n) > 0.5 ? n : UP)); out.t.push(u * TILES[surf[0]][0], v * TILES[surf[0]][1]); out.s.push(...surf);
      out.c.push(...tone.map((x) => clamp(round(x * shade), 0, 255)), 255); return out.p.length / 3 - 1;
    },
    paint(name, colour = TONE[name], rough) {
      const [l, r0, m, sh] = SURFACES[name]; surf = [l, round((rough ?? r0) * 255), m * 255, round(sh * 255)]; tone = [colour >> 16, (colour >> 8) & 255, colour & 255]; return k;
    },
    // mirror, turn, scale and place what fn builds
    put({ at = O, yaw = 0, pitch = 0, roll = 0, size = 1, flip = 1, axes }, fn) {
      const old = frame, spin = (a, b, t) => [a * cos(t) - b * sin(t), a * sin(t) + b * cos(t)];
      const dir = ([x, y, z]) => {
        x *= flip; if (axes) { return add(add(axes[0].map((c) => c * x), axes[1], y), axes[2], z); }
        [x, y] = spin(x, y, roll); [y, z] = spin(y, z, pitch); [z, x] = spin(z, x, yaw); return [x, y, z];
      };
      frame = { hand: flip * old.hand, dir: (v) => old.dir(dir(v)), pos: (v) => old.pos(add(at, dir(v), size)) }; fn(k); frame = old; return k;
    },
    // nu by nv mesh with optional rolled rim and 1:1 arc UVs
    skin(nu, nv, f, { wrap, thick = 0, back, inner = 1, tint = () => 1, flip = 1, even, grain = 1, uv = (u, v, U, V) => [U, V], caps } = {}) {
      const w = nu + 1, P = [], N = [], at = (i, j) => P[j * w + i], d3 = (a, b) => long(sub(a, b)), down = [0]; let wide = 0;
      for (let j = 0; j <= nv; j++) { for (let i = 0; i <= nu; i++) { P.push(f(i / nu, j / nv, i, j)); } }
      for (let j = 0; j <= nv; j++) {
        for (let i = 0; i <= nu; i++) {
          const b = sub(at(wrap && i === nu ? 1 : min(i + 1, nu), j), at(wrap && !i ? nu - 1 : max(i - 1, 0), j));
          N.push(long(b) < 1e-6 ? O : unit(cross(b, sub(at(i, min(j + 1, nv)), at(i, max(j - 1, 0))))));
        }
      }
      if (wrap) {
        let side = 0;
        for (let j = 0; j <= nv; j++) { let m = O; for (let i = 0; i < nu; i++) { m = add(m, at(i, j), 1 / nu); } for (let i = 0; i < nu; i++) { side += dot(N[j * w + i], sub(at(i, j), m)); } }
        flip *= sign(side) || 1;
      }
      N.forEach((n, m) => {
        if (long(n) > 0.5) { return; } const j = floor(m / w), r0 = clamp(j < nv && long(N[m + w - (m % w)]) > 0.5 ? j + 1 : j - 1, 0, nv); let sum = O;
        for (let i = 0; i < nu; i++) { sum = add(sum, N[r0 * w + i]); } N[m] = unit(sum);
      });
      if (caps) { for (let i = 0; i <= nu; i++) { N[i] = N[w + i] = [0, -flip, 0]; N[(nv - 1) * w + i] = N[nv * w + i] = [0, flip, 0]; } }
      const EU = even !== undefined && new Float64Array(P.length), EV = EU && new Float64Array(P.length), i0 = round((even || 0) * nu);
      for (let j = 0; j <= nv; j++) {
        if (EU) {
          for (let i = 0; ++i <= nu;) { EU[j * w + i] = EU[j * w + i - 1] + d3(at(i, j), at(i - 1, j)); }
          if (j) { for (let i = 0; i <= nu; i++) { EV[j * w + i] = EV[(j - 1) * w + i] + d3(at(i, j), at(i, j - 1)); } }
        } else {
          for (let i = 0; i < nu; i++) { wide += d3(at(i + 1, j), at(i, j)) / (nv + 1); }
          if (j) { let l = 0; for (let i = 0; i <= nu; i++) { l += d3(at(i, j), at(i, j - 1)) / w; } down.push(down[j - 1] + l); }
        }
      }
      const tri = (a, b, c) => { if (near3(out.p, a * 3, b * 3) > 1e-6 && near3(out.p, b * 3, c * 3) > 1e-6 && near3(out.p, a * 3, c * 3) > 1e-6) { out.i.push(a, b, c); } };
      const quad = (a, b, c, d, up) => (up * frame.hand > 0 ? (tri(a, b, d), tri(a, d, c)) : (tri(a, d, b), tri(a, c, d)));
      const spot = (m, p, n) => { const u = (m % w) / nu, j = floor(m / w); return k.point(p, n, ...uv(u, j / nv, (EU ? EU[m] - EU[j * w + i0] : u * wide) * grain, (EV ? EV[m] : down[j]) * grain, p, n), tint(u, j / nv)); };
      const side = (off, up, from, to) => {
        const base = out.p.length / 3;
        for (let m = from * w; m < (to + 1) * w; m++) { spot(m, add(P[m], N[m], off * flip), N[m].map((x) => x * up)); }
        for (let j = 0; j < to - from; j++) { for (let i = 0; i < nu; i++) { const m = base + j * w + i; quad(m, m + 1, m + w, m + w + 1, up); } }
      };
      side(0, flip, 0, nv); if (!thick) { return k; }
      const rim = (list, inward) => {
        let last;
        for (const m of list) {
          const n = N[m].map((x) => x * flip), o = unit(sub(P[m], P[m + inward])), now = [spot(m, P[m], n), spot(m, add(add(P[m], n, -thick / 2), o, thick / 2), o), spot(m, add(P[m], n, -thick), n.map((x) => -x))];
          if (last) { const up = dot(cross(sub(P[m], P[m - (abs(inward) === 1 ? w : 1)]), n), o) > 0 ? -1 : 1; quad(last[0], now[0], last[1], now[1], up); quad(last[1], now[1], last[2], now[2], up); }
          last = now;
        }
      }, cuff = wrap && inner > 0 && inner < 1;
      if (!cuff) { rim(count(w, (i) => i), w); }
      rim(count(w, (i) => nv * w + i), -w);
      if (!wrap) { rim(count(nv + 1, (j) => j * w), 1); rim(count(nv + 1, (j) => j * w + nu), -1); }
      if (inner) { const was = [surf, tone]; if (back) { k.paint(...back); } side(-thick, -flip, cuff ? nv - max(1, round(nv * inner)) : 0, cuff ? nv : round(nv * inner)); [surf, tone] = was; }
      return k;
    },
    // cross-section swept along a path
    tube(path, rad, { n = 8, m = 12, up, sq = 1, loop, dome = 0.3, round: rn, ...o } = {}) {
      const at = typeof path === "function" ? path : spline(path, loop), M = (rn ? r : s)(m), cap = loop ? 0 : q < 1 ? 1 : 2, last = M + 2 * cap; let prev;
      const rows = count(last + 1, (j) => {
        const J = loop ? j : clamp(j - cap, 0, M), t = J / M, e = 0.004, end = loop ? 0 : j - cap - J, T = unit(sub(at(loop ? (t + e) % 1 : clamp(t + e)), at(loop ? (t + 1 - e) % 1 : clamp(t - e))));
        let b = typeof up === "function" ? up(t) : up || prev || (abs(T[1]) > 0.9 ? FZ : UP); b = prev = unit(add(b, T, -dot(b, T)));
        const [a, c = a] = [typeof rad === "function" ? rad(t) : rad].flat(), u = abs(end) / (cap || 1), x = u < 0.1 ? 1 : u < 0.9 ? 0.75 : 0;
        return [add(at(t), T, sign(end) * (1 - x * x) * dome * min(a, c)), cross(b, T), b, a * x, c * x];
      });
      return k.skin(rn ? r(n) : s(n), last, (u, v, i, j) => { const [p, a, b, x, y] = rows[j], [c, d] = oval(u, x, y, sq); return add(add(p, a, c), b, d); }, { wrap: true, ...o });
    },
    ring: (at, a, b, rad, o) => k.tube((t) => add(at, o?.flat ? [a * cos(t * TAU), 0, b * sin(t * TAU)] : [a * cos(t * TAU), b * sin(t * TAU), 0]), rad, { loop: true, round: true, m: 24, n: 6, up: o?.flat ? UP : FZ, ...o }),
    // surface of revolution about y through [radius, y]
    lathe(line, n = 28, b = 0.002) {
      const l = line.flatMap((p, i) => (i && i < line.length - 1 && b ? [line[i - 1], line[i + 1]].map((to) => lerp(p, to, min(0.45, b / (hypot(to[0] - p[0], to[1] - p[1]) || 1)))) : [p]));
      return k.skin(r(n), l.length - 1, (u, v, i, j) => { const [x, z] = oval(u, l[j][0]); return [x, l[j][1], z]; }, { wrap: true });
    },
    // rounded box sitting on [x0, y0, z0]
    slab(w, h, d, [x0, y0, z0] = O, rad = 0.004, b = 0.003, n = 2) {
      const m = q < 1 ? max(1, round(n * 0.6)) : n, list = count(4 * (m + 1), (i) => { const c = floor(i / (m + 1)), a = (c + (i % (m + 1)) / m) * PI / 2; return [(c % 3 ? -1 : 1) * (w / 2 - rad), (c < 2 ? 1 : -1) * (d / 2 - rad), cos(a) * rad, sin(a) * rad]; });
      const line = [[0, 0, 0], [1 - b / rad, 0, 1], [1, b, 1], [1, h - b, 1], [1 - b / rad, h, 1], [0, h, 0]];
      return k.skin(list.length, 5, (u, v, i, j) => { const [x, z, a, c] = list[i % list.length], [g, y, o] = line[j]; return [x0 + (x + a * g) * o, y0 + y, z0 + (z + c * g) * o]; },
        { wrap: true, caps: true, uv: (u, v, U, V, [x, y, z], [a, c]) => (abs(c) > 0.6 ? [z, x] : [abs(a) > 0.6 ? z : x, y]) });
    },
    band(S, path, w, t, o = {}) {
      const at = Array.isArray(path) ? spline(path) : path;
      return k.tube((x) => add(S(...at(x)), normal(S, ...at(x)), t * 0.3 + (1 - q) * 0.0035), [w / 2, t / 2], { sq: 0.45, up: (x) => normal(S, ...at(x)), uv: surf[0] === 12 ? across(0.45) : (u, v, U, V) => [V, U], ...o });
    },
    patch: (S, nu, nv, map, off = 0.003, o) => k.skin(s(nu), s(nv), (a, b) => { const [u, v, up = 0] = map(a, b); return add(S(u, v), normal(S, u, v), off + up); }, { thick: off * 0.9, inner: 0, ...o }),
    stud(p, n, rad, h, dish = 0) {
      const from = out.p.length / 3, a = unit(cross(n, [0.3, 1, 0.2])), line = rad < 0.005 && q < 1 ? [[1, 0], [0.9, 1], [0, 1]] : [[1, 0], [1, 0.7], [0.88, 1], [0.7, 1 - dish], [0, 1 - dish]];
      k.skin(r(rad < 0.005 ? 7 : 16), line.length - 1, (u, v, i, j) => { const [x, y] = oval(u, rad * line[j][0]); return add(add(add(p, a, x), cross(n, a), y), n, h * line[j][1]); }, { wrap: true });
      out.stiff.push([from, out.p.length / 3]); return k; // these corners stay as they lie to each other
    },
  };
  return k;
}

function normal(on, u, v) { // (of the surface itself, where on follows its mesh)
  const S = on.smooth ?? on, e = 0.006, a = clamp(u, e, 1 - e), b = clamp(v, e, 1 - e);
  return unit(cross(sub(S(a + e, b), S(a - e, b)), sub(S(a, b + e), S(a, b - e))).map((x) => x * (S.side || 1)));
}
const along = (S, u, v, x) => { for (let i = 0; i < 5; i++) { const a = min(u, 0.99); u = clamp(u + x / 500 / (long(sub(S(a + 0.01, v), S(a, v))) + 1e-5)); } return u; };
const level = (S, u, y, k = 1) => { let a = 0, b = 1; for (let i = 0; i < 12; i++) { const m = (a + b) / 2; if (S(u, m)[k] > y) { a = m; } else { b = m; } } return a; };

// cloth relaxation on w by h points, held by hold(u, v) and kept outside solid(p, u)
function drape(w, h, f, { wrap, wide, hold, solid, steps = 80, stiff = 0.12 }) {
  const n = w * h, p = new Float64Array(n * 3), held = new Float64Array(n), links = [], last = wrap ? w : w - 1, at = (i, j) => j * w + (i % w), U = (a) => (a % w) / last;
  for (let a = 0; a < n; a++) { const v = floor(a / w) / (h - 1); p.set(f(U(a), v), a * 3); held[a] = hold(U(a), v); }
  const home = p.slice(), old = p.slice(), far = (a, b) => near3(p, a * 3, b * 3);
  for (let a = 0; a < n; a++) {
    const j = floor(a / w), i = a % w, b = at(i + 1, j), x = i < last ? far(a, b) * wide(j / (h - 1)) : 0, y = j < h - 1 ? far(a, a + w) * 1.01 : 0;
    if (x) { links.push([a, b, x, 1]); } if (y) { links.push([a, a + w, y, 1]); }
    if (x && y) { links.push([a, b + w, hypot(x, y), 0.25], [b, a + w, hypot(x, y), 0.25]); }
    if (i < last - (wrap ? 0 : 1)) { links.push([a, at(i + 2, j), 2 * x, stiff]); } if (j < h - 2) { links.push([a, a + 2 * w, 2 * y, stiff]); }
  }
  const L = new Float64Array(links.flat()), q = [0, 0, 0];
  for (let s = 0; s < steps; s++) {
    for (let a = 0; a < n * 3; a++) { const v = p[a] - old[a]; old[a] = p[a]; p[a] += v * 0.96 - (a % 3 === 1 ? 0.0005 : 0); }
    for (let l = 0; l < L.length * 2; l += 4) {
      const m = l % L.length, a = L[m] * 3, b = L[m + 1] * 3, x = p[b] - p[a], y = p[b + 1] - p[a + 1], z = p[b + 2] - p[a + 2], g = (1 - L[m + 2] / (hypot(x, y, z) || 1e-9)) * 0.5 * L[m + 3];
      p[a] += x * g; p[a + 1] += y * g; p[a + 2] += z * g; p[b] -= x * g; p[b + 1] -= y * g; p[b + 2] -= z * g;
    }
    for (let a = 0; a < n; a++) { for (let c = 0; c < 3; c++) { q[c] = mix(p[a * 3 + c], home[a * 3 + c], held[a]); } if (held[a] < 1) { solid(q, U(a)); } p.set(q, a * 3); }
  }
  let hem = 0; for (let i = n - w; i < n; i++) { hem += p[i * 3 + 1] / w; }
  for (let a = 0; a < n; a++) { const r = (n - w + a % w) * 3 + 1; p[a * 3 + 1] += (hem - home[r] + home[(n - w) * 3 + 1] - p[r]) * 0.99 * (floor(a / w) / (h - 1)) ** 2; }
  const node = (i, j) => { const a = at(wrap ? (i + w) % w : clamp(i, 0, w - 1), clamp(j, 0, h - 1)) * 3; return [p[a], p[a + 1], p[a + 2]]; };
  return (u, v) => {
    const x = u * last, y = clamp(v) * (h - 1), i = floor(x), j = floor(y), row = (m) => bend(node(i - 1, m), node(i, m), node(i + 1, m), node(i + 2, m), x - i);
    return bend(row(j - 1), row(j), row(j + 1), row(j + 2), y - j);
  };
}

/* Garments ---- */

// torso cross-sections from neck down: [y, half width, half depth, middle z]
const rounds = (rows, sq = 0.86) => {
  const at = spline(rows), S = (u, v) => { const [y, a, b, z] = at(v), [x, d] = oval(u, a, b, sq); return [x, y, z + d]; }, near = count(80, (i) => at(i / 79));
  S.keep = (low) => (p, room) => {
    if (p[1] < low) { return; } let g = near[0]; for (const r of near) { if (abs(r[0] - p[1]) < abs(g[0] - p[1])) { g = r; } }
    const d = hypot(p[0] / g[1], (p[2] - g[3]) / g[2]) / room, f = ease(low, low + 0.1, p[1]);
    if (d < 1 && d > 0.01) { p[0] = mix(p[0], p[0] / d, f); p[2] = mix(p[2], g[3] + (p[2] - g[3]) / d, f); }
  };
  return S;
};
const COAT = [[1.488, 0.065, 0.066, -0.014], [1.47, 0.079, 0.074, -0.014], [1.452, 0.144, 0.082, -0.011], [1.43, 0.184, 0.086, -0.006],
  [1.375, 0.188, 0.106, 0], [1.28, 0.186, 0.144, 0.007], [1.17, 0.18, 0.143, 0.01], [1.06, 0.174, 0.138, 0.005], [0.88, 0.19, 0.155, 0.002], [0.69, 0.207, 0.166, 0.001], [0.5, 0.224, 0.177, 0]];
const BUST = [[1.5, 0.056, 0.058, -0.014], [1.47, 0.066, 0.064, -0.014], [1.452, 0.13, 0.07, -0.012], [1.43, 0.176, 0.072, -0.008], [1.38, 0.182, 0.09, 0],
  [1.27, 0.166, 0.12, 0.012], [1.17, 0.146, 0.11, 0.01], [1.06, 0.124, 0.094, 0.004], [0.92, 0.17, 0.12, 0], [0.8, 0.165, 0.115, 0], [0.79, 0.02, 0.02, 0]];
const HUNG = COAT.map(([y, a, b], i) => [y - 1.64, a, b * (i < 4 ? 1 : [0.85, 0.67, 0.62, 0.62, 0.65, 0.67, 0.72][i - 4]), 0]);

function bust(k, chest = 0, deep = 0.64) {
  const at = rounds(BUST, 0.94);
  k.paint("linen").skin(k.r(26), max(4, k.s(round((chest ? 20 : 16) * deep))), (u, v) => { const p = at(u, v * deep); p[2] += chest * bell(p[1], 1.275, 0.05) * bell(abs(p[0]), 0.075, 0.05) * ease(0, 0.06, p[2]); return p; }, { wrap: true });
  return k.put({ at: [0, 1.5, -0.014] }, () => k.paint("wood").lathe([[0, -0.002], [0.06, -0.002], [0.06, 0.012], [0.04, 0.024], [0.012, 0.03], [0, 0.03]], 20, 0.004)
    .paint("brass").lathe([[0, 0.028], [0.009, 0.028], [0.007, 0.036], [0.014, 0.047], [0.009, 0.058], [0, 0.06]], 16, 0.004));
}

// one collar: notched with lapels (`w`), turndown round a closed neck, or standing (`still`)
function collar(k, S, { tall = 0.028, fall = 0.042, end = [0.052, 0.036], still, cut = 0.006, w, gorge, v0, v1, db }) {
  const vm = w ? max(v0, v1) + 0.08 : 0.34, G = !still && count(561, (m) => S((m % 33) / 32, floor(m / 33) / 16 * vm)), rad = (p) => unit([p[0], 0, p[2] + (p[1] > 0 ? 0.014 : 0)]);
  const onS = (q, off = 0.004) => {
    let bi = 0, bd = 9; G.forEach((p, m) => { const d = long(sub(p, q)) - (w ? 0 : 0.15 * hypot(p[0], p[2])); if (d < bd) { bd = d; bi = m; } });
    let u = (bi % 33) / 32, v = floor(bi / 33) / 16 * vm;
    for (let c = 0; c < 3; c++) {
      const e = 0.008, a = clamp(u, e, 1 - e), b = clamp(v, e, vm - e), r = sub(q, S(a, b)), su = sub(S(a + e, b), S(a - e, b)), sv = sub(S(a, b + e), S(a, b - e));
      u = clamp(u + dot(r, su) / (dot(su, su) + 1e-6) * 2 * e, 0.003, 0.997); v = clamp(v + dot(r, sv) / (dot(sv, sv) + 1e-6) * 2 * e, 0.003, vm);
    }
    return add(S(u, v), normal(S, u, v), off);
  };
  if (w) {
    const g0 = level(S, 0.004, gorge), g1 = level(S, 0.996, gorge), g = 1 / 6, nl = k.q < 1 ? 6 : 9, nn = k.q < 1 ? 11 : 17;
    const arm = (v, gv) => [[0.003, v], [0.003, mix(v, gv, 0.5)], [0.004, gv], [0.022, gv * 0.34], [0.085, 0.004], [0.26, 0.002]];
    const at = spline([...arm(v0, g0), [0.5, 0.002], ...arm(v1, g1).map(([u, v]) => [1 - u, v]).reverse()]), P = (t) => { const [u, v] = at(clamp(t)); return [clamp(u, 0.003, 0.997), clamp(v, 0.001, 0.7)]; };
    const sd = [...count(nl, (i) => mix(0.003, g - 0.011, i / (nl - 1))), g - 0.0045, g - 0.0007, g + 0.0007, g + 0.0055], ts = [...sd, ...count(nn, (i) => mix(g + 0.011, 1 - g - 0.011, i / (nn - 1))), ...sd.map((t) => 1 - t).reverse()];
    const rows = ts.map((t) => {
      const uv = P(t), p = S(...uv), ns = normal(S, ...uv), Tc = unit(sub(S(...P(t + 0.007)), S(...P(t - 0.007)))), Dc = unit(cross(ns, Tc));
      const m = min(t, 1 - t), nk = ease(g - 0.035, g + 0.08, m), ew = t < 0.5 && db ? ease(0, 0.08, t) : ease(0, 0.055, m), sm = bell(m, g, 0.0018);
      const W = m <= g - 0.0045 ? w * sin(PI * 0.5 * ease(0, g - 0.0045, m)) : m < g + 0.0055 ? w * (0.34 + (m < g ? 0.66 * clamp((g - 0.0007 - m) / 0.0038) : 0.44 * clamp((m - g - 0.0007) / 0.0048))) : mix(w * 0.78, fall, ease(g + 0.0055, 0.34, m));
      const upT = m < g - 0.0007 ? 0.09 * ease(0.04, g, m) : m < g + 0.0007 ? 0.22 : 0.44 * ease(g + 0.11, g + 0.0055, m);
      const nr = rad(p), up = unit(add(UP, nr, -0.22)), H = tall * nk, R = (0.0035 + 0.0042 * ease(0.02, g, m)) * ew * (1 - 0.4 * nk), tp = add(add(p, up, H), ns, R + 0.0022 * nk);
      const d = onS(lerp(add(p, unit(add(Dc, Tc, (t < 0.5 ? 1 : -1) * upT)), max(0.002, W)), add(tp, unit(add(DN, add(Dc, nr, 0.38), 0.62)), W), nk), mix(t < 0.5 && db ? 0.0004 : 0.0012, 0.004, ew) - 0.0018 * sm);
      return spline([add(p, ns, -0.0012 * nk), lerp(add(lerp(p, d, 0.16), ns, R * 0.8), add(p, up, H * 0.58), nk), tp, lerp(add(lerp(p, d, 0.56), ns, R * 0.48 + 0.0024 - 0.0014 * sm), add(lerp(tp, d, 0.44), nr, 0.0048), nk), d]);
    });
    return k.skin(rows.length - 1, k.q < 1 ? 5 : 7, (u, v, i) => rows[i](v), { thick: 0.0022, tint: (u) => { const t = ts[round(u * (rows.length - 1))]; return 1 - 0.13 * bell(min(t, 1 - t), g, 0.0022); } });
  }
  const c0 = still ? 0.003 : cut, nu = k.r(30), rows = count(nu + 1, (i) => {
    const e = i / nu, m = min(e, 1 - e), p = S(mix(c0, 1 - c0, e), 0), nr = rad(p);
    if (still) {
      const up = unit(add(UP, nr, -0.06)), f = 0.18 + 0.82 * ease(0, 0.035, m), P = (y, z) => add(add(p, up, tall * y), nr, z * f);
      return spline([P(-0.06, 0.003), P(0.32, 0.014), P(0.8, 0.012), P(1, 0.0015), P(0.82, -0.007), P(0.08, -0.007)]);
    }
    const T = tall * mix(0.68, 1, ease(0, 0.11, m)), up = unit(add(UP, nr, -0.18)), tp = add(add(p, up, T), nr, 0.002);
    const d = onS(lerp(add(p, [(e < 0.5 ? -1 : 1) * end[0], -end[1], 0.016]), add(tp, unit(add(DN, nr, 0.38)), fall), ease(0.02, 0.28, m)), 0.0042);
    return spline([add(p, nr, -0.001), add(p, up, T * 0.58), tp, add(lerp(tp, d, 0.42), nr, 0.0046 + 0.007 * ease(0.18, 0, e)), d]);
  });
  return k.skin(nu, max(5, k.s(7)), (u, v, i) => rows[i](v), { thick: still ? 0 : 0.0022, flip: still ? -1 : 1 });
}

const hanger = (k) => k.paint("wood", 0x8a6440).tube([[-0.165, -0.214, 0], [-0.09, -0.186, 0], [0, -0.164, 0], [0.09, -0.186, 0], [0.165, -0.214, 0]], (t) => [0.017 - 0.006 * cos(t * TAU), 0.008], { m: 12, up: UP })
  .paint("brass").tube([[0, -0.162, 0], [0, -0.066, 0], [0.014, -0.044, 0], [0.024, -0.02, 0], [0.012, 0.0025, 0], [-0.012, 0, 0], [-0.021, -0.018, 0]], 0.0022, { n: 6, m: 16 });
function garment(k, { hung, hem, flare = 1.1, over = 0.02, deep = 9, surf, colour, lining = colour, thick = 0.003, wide = 1, neck, lapel, sleeve = [1, 1], buttons = [], horn = 0x2f2018, pockets = [], quilt, tail = 0, placket, cinch, seed = 1 }) {
  const [end, fat, cuff, drop = 0] = sleeve, Y = hung ? -1.64 : 0, rows = (hung ? HUNG : COAT).map(([y, a, b, z], i) => [y - (i === 2 ? drop * 0.55 : i === 3 ? drop * 0.95 : i === 4 ? drop * 0.45 : 0), a - (i === 2 ? drop * 0.45 : i === 3 || i === 4 ? drop : 0), b, z]);
  const i0 = rows.findIndex((r) => r[0] <= hem + Y + 0.015), low = rows[i0], top = COAT[0][0] + Y; hem += Y; deep += Y;
  if (hung) { hanger(k); }
  const form = rounds([...rows.slice(0, i0), [hem, low[1] * wide, low[2] * wide, low[3]]]), keep = form.keep((hung ? 0.3 : 0.34) + Y), open = 0.058;
  const xh = asin(clamp(over / (low[1] * wide), 0, 0.9)) / TAU, lap = 2 * xh / (1 + 2 * xh), xt = asin(clamp(over / form(0, 0)[0], 0, 0.9)) / TAU, cut = xt / (1 + 2 * xt) + 0.008;
  const f = (u, v) => {
    const v0 = quilt ? level(form, 0, mix(top, hem, v)) : v, [half, y] = form(0, v0), t = y < deep ? 0 : clamp((y - deep) / (top - deep)), x = asin(clamp(mix(over, -open, t) / half, -0.92, 0.92)) / TAU;
    const a = 0.25 - x + u * (1 + 2 * x), dip = lapel ? 0 : max(0, sin(a * TAU)) ** 3, p = quilt ? form(a, level(form, a, mix(top - 0.036 * dip, hem, v))) : form(a, v + (1 - v) * 0.11 * dip);
    if (quilt) { p[0] *= 1 - 0.09 * cos(a * TAU) ** 6 * bell(p[1] - Y, 1.31, 0.075); }
    return add(p, unit([p[0], 0, p[2]]), quilt ? 0 : (0.011 * ease(0.35, 1, v) * wave(u * 7.5, seed) + 0.0018 * wave(u * 11 + v * 5, seed + 2)) * ease(lap + 0.02, lap + 0.18, min(u, 1 - u)));
  };
  const C = drape(52, 30, f, { wide: (v) => mix(1, flare, ease(0.3, 1, v)), solid: keep && ((p) => keep(p, hung ? 0.88 : 0.98)), steps: quilt ? 0 : 80,
    hold: (u, v) => max(ease(0.42, 0.2, v), mix(0.09, 0.04, v) * ease(0.12, 0, min(u, 1 - u))) });
  const S = (u, v) => {
    const p = C(u, v), g = (v * quilt) % 1, arm = quilt ? cos((0.25 + u) * TAU) ** 6 * bell(p[1] - Y, 1.32, 0.085) : 0, zip = quilt ? ease(0.004, 0.036, min(u, 1 - u)) : 1;
    if (cinch) { const cw = 1 - cinch[1] * bell(p[1] - Y, cinch[0], 0.14), pl = 0.0045 * sin(u * TAU * 13) * bell(p[1] - Y, cinch[0], 0.18); p[0] = p[0] * cw + pl * sin(u * TAU); p[2] = p[2] * mix(1, cw, 0.35) + pl * cos(u * TAU); }
    const vt = lapel && p[1] > deep ? 1 - 0.92 * clamp((p[1] - deep) / (top - deep)) : 1;
    const r = quilt ? 0.02 * zip * (1 - (2 * g - 1) ** 4) ** 0.5 * (0.9 + 0.1 * wave(u * 24 + floor(v * quilt) * 5)) * mix(0.45, 1, ease(0, 0.14, v)) * (1 - 0.72 * arm)
      : vt * (u > 0.5 ? (thick + 0.003) * ease(lap + 0.13, lap * 0.6, 1 - u) : -(thick + (hung ? 0.003 : 0.007) + 0.007 * v * v) * ease(lap + 0.09, lap * 0.35, u));
    p[1] += tail * ease(0.5, 1, v) * sin(u * TAU) ** 4; return add(p, unit([p[0], 0, p[2]]), r);
  };
  const shade = (n) => (u, v) => (n ? mix(0.6, 1, ease(0, 0.2, 0.5 - abs((v * n) % 1 - 0.5))) : 1), cloth = () => k.paint(surf, colour), qv = k.q < 1 ? 3 : 5;
  cloth().skin(max(30, k.s(48)), quilt ? quilt * qv : k.s(26), S, { thick, back: ["silk", lining], inner: 0.2, tint: shade(quilt) });
  for (const s of SIDES) {
    k.put({ flip: s }, () => {
      const sh = end < 0.5, at = spline(sh ? [[0.088, 1.415, -0.004], [0.142, 1.398, -0.003], [0.176, 1.345, -0.001], [0.194, 1.24, 0.002], [0.2, 1.12, 0.008]] : [[0.088, 1.412 - drop * 0.25, -0.004], [0.144 - drop * 0.25, 1.4 - drop * 0.55, -0.003], [0.185 - drop * 0.35, 1.35 - drop * 0.75, -0.001], [0.208 - drop * 0.2, 1.235, 0.003], [0.221, 1.085, 0.015], [0.219, 0.86, 0.05]]), n = quilt && round(end * 11);
      const A = (u, v) => {
        const t = v * (sh ? 1 : end), p = at(t), T = unit(sub(at(min(1, t + 0.01)), at(max(0, t - 0.01)))), a = unit(cross([0, 0, -1], T)), g = (v * n) % 1, slim = mix(1, sh ? 0.88 : 0.72, ease(0.3, 1, t)) * mix(0.95 - drop * 3, fat, ease(0.04 + drop * 4, 0.3 + drop * 4, t));
        const fold = n ? 0.012 * (1 - (2 * g - 1) ** 4) ** 0.5 * ease(0.16, 0.36, v) : 0.0035 * wave(t * 8 + 1.4 * sin(u * TAU + s), seed + s) * (0.4 * ease(0.15, 0.3, t) + bell(t, 0.6, 0.14)), [x, z] = oval(u, 0.056 * slim + fold, (hung ? 0.052 : 0.066) * mix(0.78, 1, ease(0.08, 0.45, t)) * slim + fold);
        return add(add([p[0], p[1] + Y, p[2] * (hung ? 0.5 : 1)], a, x), FZ, z);
      };
      cloth().skin(max(10, k.s(15)), n ? n * qv : max(8, k.s(sh ? 10 : 18)), A, { wrap: true, thick, back: ["silk", lining], inner: 0.12, tint: shade(n) });
      A.side = sign(dot(normal(A, 0.6, 0.9), sub(A(0.6, 0.9), A(0.1, 0.9)))) || 1;
      if (cuff > 0) { cloth().band(A, (t) => [t, cuff], cuff > 0.92 ? (sh ? 0.026 : 0.052) : 0.03, 0.0045, { m: 18, n: 6, loop: true }); }
      if (cuff && !sh) { k.paint("lacquer", horn); for (const v of cuff > 0 ? [cuff] : [0.965, 0.935, 0.905]) { const n0 = normal(A, 0.62, v); k.stud(add(A(0.62, v), n0, 0.003), n0, 0.0065, 0.003); } }
    });
  }
  cloth();
  if (lapel) {
    const [W, gorge] = lapel, y0 = mix(deep, top, clamp((over - 0.022) / (over + open), 0, 0.28));
    collar(k, S, { ...neck, w: W, gorge: gorge + Y, v0: level(S, 0.003, y0), v1: level(S, 0.997, deep - 0.005), db: over > 0.04 });
  } else { collar(k, S, { ...neck, cut }); }
  if (placket) { const a = along(S, 1, 0.4, -placket / 2 - 0.001); k.band(S, (t) => [a, 0.015 + t * 0.968], placket, 0.0026, { m: 24, n: 6, dome: 0.05 }); }
  const lift = 0.0022 + (placket ? 0.001 + (1 - k.q) * 0.0038 : (1 - k.q) * 0.0024);
  for (const [d, y, r] of buttons) { const u = along(S, 1, level(S, 1, y + Y), -d), v = level(S, u, y + Y), n = normal(S, u, v); k.paint("lacquer", horn).stud(add(S(u, v), n, lift), n, r, 0.004, 0.35); }
  cloth();
  for (const [u, y, w, h, tilt = 0] of pockets) {
    const v = level(S, u, y + Y), s = sign(u - 0.5);
    k.patch(S, 8, 4, (a, b) => { const x = along(S, u, v, (a - 0.5) * w); return [x, level(S, x, y + Y - b * h * (1 - 0.08 * (2 * a - 1) ** 4) - (a - 0.5) * s * tilt * w), 0.002 * sin(PI * a)]; }, 0.0045);
  }
  return S;
}

/* Shoes ---- */

function shoe(k, { surf = "leather", colour, rough, grain = 1.7, open = [-0.07, 0.056, 0.031, 0.09, 0.098], shaft = 0, heel = 0.027, toe = 0.04, dip = 0.018, sole, foam, welt = 0.005, lining = 0xc69b6d, soft = "leather", rim = [0.0022], cuff, counter, pull, laces, eyes, cap, oxford, stripe, trim = [surf, colour], lugs, up = 0.02, slim = 0 }) {
  const wide = spline([[0.036, 0.034], [0.034, 0.031], [0.031, 0.027], [0.04, 0.036], [0.049, 0.05], [0.054, 0.058], [0.054, 0.062], [0.052, 0.062]]), nu = max(18, k.s(30)), fine = { even: 0.5, grain };
  const plan = (u, g = 0) => { const s = (1 - cos(u * TAU)) / 2, x = pow(sin(u * TAU), 0.8 + slim); return [x * wide(s)[x > 0 ? 0 : 1] * (1 - slim * ease(0.3, 0.9, s)) + g * x - 0.006 * bell(s, 1, 0.2), (s - 0.5) * 0.292 - g * cos(u * TAU)]; };
  const rise = (z) => heel * ease(0.045, -0.05, z) + 0.011 + 0.012 * ease(0.07, 0.155, z), part = shaft ? 0.66 : 1;
  const S = (u, w) => {
    const c = -cos(u * TAU), s = (1 + c) / 2, t = ease(0.45, 1, s), [x, z] = plan(u), v = min(1, w / part), g = (0.12 + 0.36 * t) * (shaft ? 0.32 : 1), q = 1 - v, more = max(0, w - part) / (1 - part || 1);
    const A = [x, rise(z), z], B = [x * 1.05, A[1] + mix(0.036, toe, t), z + (s < 0.1 ? -0.004 : 0.004 * t)], D = [sin(u * TAU) * open[2], mix(open[3], open[4], s) - dip * sin(PI * s), open[0] + c * open[1] + (shaft ? 0.013 * t : 0)];
    const C = [mix(D[0], x, g), D[1] - (shaft ? mix(0.026, 0.045, t) : mix(0.022, 0.034, t)), mix(D[2], z, g)], p = A.map((a, i) => q ** 3 * a + 3 * q * q * v * B[i] + 3 * q * v * v * C[i] + v ** 3 * D[i]);
    return more ? [p[0] * (1 + 0.11 * more), p[1] + shaft * more, p[2] + (c * 0.008 - 0.012 * s) * more - 0.029 * t * more * (1 - 0.55 * more)] : p;
  };
  S.side = -1;
  const paint = (l) => k.paint(l[0], l[1], rough), shade = (u, v) => (surf === "leather" ? 1 - 0.32 * ease(0.72, 1, (1 - cos(u * TAU)) / 2) * ease(0.6, 0.1, v) : 1) * (1 - 0.2 * ease(0.12, 0, v));
  k.paint(surf, colour, rough).skin(nu, k.s(shaft ? 20 : 14), S, { wrap: true, tint: shade, ...fine });
  k.paint(soft, lining).skin(nu, k.q < 1 ? 2 : 4, (u, v) => {
    if (shaft) { const p = S(u, 1 - min(1, v * 2) * (1 - part)), t = max(0, v * 2 - 1), g = 1 - 0.07 * min(1, v * 2) - 0.9 * t; return [p[0] * g, p[1] - 0.02 * t, open[0] + (p[2] - open[0]) * g]; }
    const p = S(u, 1), [x, z] = plan(u, -0.008); return v < 0.01 ? p : [mix(p[0], x, v * 0.8) * (v > 0.95 ? 0 : 0.95), mix(p[1], rise(z) + 0.008, v ** 0.8), mix(p[2] * 0.98 - 0.001, z, v * 0.75)]; }, { wrap: true, flip: -1 });
  if (cuff) { k.paint("leather", cuff, 0.45).patch(S, 18, 4, (a, b) => [mix(-0.41, 0.41, a), mix(0.81, 0.996, b), 0.0013 * sin(PI * b)], 0.0014, fine); }
  k.paint(rim[1] || surf, rim[2] || colour, rough).tube((t) => add(S(t, 1), [0, -rim[0] * 0.25, 0]), [rim[0], rim[0] * 0.85], { m: 30, n: 5, loop: true, round: true, up: UP });
  if (counter) { paint(trim); k.patch(S, 14, 5, (a, b) => [(0.78 + 0.44 * a) % 1, mix(0.02, 0.56 - 0.2 * (2 * a - 1) ** 2, b)], 0.0015, fine); }
  if (pull) { const p = S(0, 1); k.paint("strap", cuff).tube([[-0.018, -0.0022], [-0.001, -0.003], [0.009, -0.006], [0.0095, -0.001], [0.001, 0.0006], [-0.01, 0.0012]].map(([y, z]) => add(p, [0, y, z])), [0.0055, 0.0013], { m: 12, n: 5, up: (t) => [0, sin(t * PI), -cos(t * PI)], sq: 0.45, uv: across(0.45) }); }
  const layer = (line, y) => k.skin(nu, line.length - 1, (u, v, i, j) => { const [x, z] = plan(u, line[j][0]); return [x, y(z, line[j][1]), z]; }, { wrap: true });
  const flat = (g) => [[-0.03, 0], [g - 0.002, 0], [g, 0.2], [g, 0.8], [g - 0.003, 1]];
  if (foam) {
    const low = (z) => 0.012 * ease(0.09, 0.155, z) + 0.006 * ease(-0.11, -0.15, z);
    k.paint("shell", foam, 0.7); layer([[-0.03, 0], [0.001, 0], [0.006, 0.2], [0.0075, 0.55], [0.004, 0.85], [0, 1]], (z, t) => mix(low(z) + 0.004, rise(z) + 0.005 + 0.006 * ease(0.1, 0.15, abs(z)), t));
    k.paint("shell", sole, 0.8); layer(flat(0.002), (z, t) => low(z) + 0.005 * t);
  } else {
    k.paint("leather", sole, 0.5); layer(flat(welt), (z, t) => rise(z) + mix(-0.0075, 0.002, t));
    if (heel > 0.01) {
      const mh = k.q < 1 ? 10 : 16, hp = count(mh, (i) => (!i || i === mh - 1 ? [plan((i ? 1 : -1) * 0.18, 0.001)[0], -0.055] : plan((i / (mh - 1) - 0.5) * 0.36, 0.001)));
      k.skin(mh, 4, (u, v, i, j) => { const [x, z] = hp[i % mh], [g, t] = [[0.02, 0], [0.97, 0], [1, 0.05], [1, 0.96], [0.02, 1]][j]; return [x * g, t * (rise(z) - 0.0065), mix(-0.095, z, g)]; }, { wrap: true });
    }
    if (lugs) { for (const z of [-0.122, -0.082, 0.024, 0.06, 0.096]) { k.slab(plan(0.25 + 0.2 * z / 0.292)[0] * 1.72, 0.005, 0.013, [0, z < 0 ? 0 : max(0, rise(z) - 0.011), z], 0.002, 0.001, 1); } }
  }
  const front = (x, v) => [0.5 - x / 0.24, v], n = laces?.[1] || 5, from = shaft ? 0.44 : 0.62, fOff = oxford ? 0.0018 : 0.0028;
  if (cap) { paint(trim); k.patch(S, 14, 5, (a, b) => { const u = 0.35 + 0.3 * a; return [u, mix(0.018, clamp(level(S, u, 0.082, 2), 0.02, 0.9), b)]; }, 0.0012, { tint: (a, b) => shade(0.5, b * 0.4) * (b > 0.9 ? 0.82 : 1), ...fine }); }
  if (stripe) { k.paint("shell", stripe); k.patch(S, 14, 5, (a, b) => [(1.13 - 0.26 * (1 - a)) % 1, mix(0.04, 0.75 - 1.2 * (a - 0.5) ** 2, b)], 0.0018); for (const s of SIDES) { for (const d of [0, 0.045]) { k.band(S, [[0.5 - s * 0.075 + d * s, 0.88], [0.5 - s * 0.15 + d * s, 0.5], [0.5 - s * 0.19 + d * s, 0.06]], 0.0075, 0.002, { m: 7, n: 5 }); } } }
  if (!laces) { return; }
  paint(trim);
  k.skin(k.s(6), k.s(6), (a, b) => { const x = (0.5 - a) * (0.044 - 0.012 * b ** 2), vb = mix(from, 1.26 - 0.08 * (2 * a - 1) ** 2, b), p = S(...front(x, min(1, vb))), t = max(0, vb - 1) / 0.26; return [x, p[1] + t * up - 0.001 - 0.005 * (2 * a - 1) ** 4 * ease(0.5, 1, b), p[2] - t * up * 0.4 + 0.0008]; }, { thick: 0.0022, inner: 0, ...fine });
  for (const s of SIDES) { k.patch(S, 5, 9, (a, b) => { const v = mix(from - 0.05, 0.992, b), w0 = oxford ? mix(0.0015, 0.007, ease(0, 0.28, b)) : 0.0065, w1 = oxford ? mix(0.018, 0.028, b) : 0.025; return front(s * mix(w0, w1, s > 0 ? 1 - a : a), v); }, fOff, fine); }
  const hole = (s, t) => { const p = front(s * (oxford ? mix(0.007, 0.011, t) : 0.0125), mix(from + 0.03, shaft ? 0.89 : 0.95, t)); return add(S(...p), normal(S, ...p), fOff + 0.001); }, lace = (l, m) => k.paint("canvas", laces[0]).tube(l, [0.0023, 0.0014], { n: 4, m, up: [0, 1, 0.3] });
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), a = hole(-1, t), b = hole(1, t);
    lace([add(a, [-0.002, -0.004, 0]), a, add(lerp(a, b, 0.5), [0, 0.0035, 0.0035]), b, add(b, [0.002, -0.004, 0])], 5);
    if (eyes) { k.paint("brass"); for (const p of [a, b]) { k.stud(add(p, [0, -0.003, 0]), [0, 0.7, 0.7], 0.0034, 0.0022); } }
  }
  const K = add(lerp(hole(-1, 1), hole(1, 1), 0.5), [0, 0.004, 0.004]);
  for (const s of SIDES) { lace([K, add(K, [s * 0.016, 0.007, 0.006]), add(K, [s * 0.033, -0.003, 0.016]), add(K, [s * 0.022, -0.006, 0.02]), K], 11); lace([K, add(K, [s * 0.013, -0.002, 0.014]), add(K, [s * 0.022, -0.02, 0.03])], 6); }
  k.tube([add(K, [-0.004, 0, 0]), add(K, [0.004, 0, 0])], 0.0042, { m: 2 });
}
const pair = (o) => (k) => { for (const s of SIDES) { k.put({ at: [s * 0.064, 0, s * 0.03], yaw: s > 0 ? 0.16 : -0.1, flip: s }, () => shoe(k, o)); } };

/* Bags and small pieces ---- */

const buckle = (k, w, h) => k.paint("brass").tube([[-w, 0, -h], [w, 0, -h], [w, 0, h], [-w, 0, h]].flatMap((p, i, l) => [0.12, 0.88].map((t) => lerp(p, l[(i + 1) % 4], t))), 0.002, { loop: true, m: 20, n: 6, up: UP }).tube([[0, 0.001, -h], [0, 0.002, h]], 0.0014, { m: 2, n: 5 });
const onto = (k, S, u, v, off, fn) => { const n = normal(S, u, v), d = sub(S(u, min(1, v + 0.02)), S(u, v - 0.01)), z = unit(add(d, n, -dot(d, n))); return k.put({ at: add(S(u, v), n, off), axes: [cross(n, z), n, z] }, fn); };
function pouch(k, rows, { sq = 0.42, soft = 0.02, sag = 0, nu = 44, nv = 16, ...o } = {}) {
  const at = spline(rows), S = (u, v) => { const [y, a, b, z = 0] = at(1 - v), [x, d] = oval(u, a, b, sq); return [x, y - sag * (1 - v) ** 2 * (1 - cos(PI * x / a)), z + d * (1 + soft * wave(x * 22, v * 6))]; };
  k.skin(k.r(nu), k.s(nv), S, { wrap: true, even: 0.25, ...o }); return S;
}
function pile(k, w, d, h, n, y = 0, seed = 0, neck = 0) {
  const rows = [[0, 0]]; for (let i = 0; i < n; i++) { for (const [t, g] of [[0.03, -0.012], [0.25, -0.001], [0.55, 0], [0.82, -0.004], [0.97, -0.014]]) { rows.push([i + t, g]); } }
  rows.push([n, -0.03], [n + 0.03, -0.06], [n + 0.03, -0.06, 0.5], [n + 0.02, 0, 0]); const last = rows.length - 1, R = (u) => oval(u, 1, 1, 0.3);
  k.skin(max(28, k.s(48)), last, (u, v, i, j) => {
    const [t, g, e = j ? 1 : 0] = rows[j], [x, z] = R(u), l = floor(t), out = g + 0.004 * wave(l * 7 + u * 9, seed) + 0.004 * sin(l * 9) * clamp(z * 2);
    const px = x * (w / 2 + out) * e, pz = z * (d / 2 + out) * e, dip = neck && j >= last - 2 ? neck * ease(1, 0.3, hypot(px / 0.072, (pz + 0.055) / 0.044)) : 0;
    return [px, y + h * t + 0.004 * wave((x * 3 + z * 2) * e + l, seed) * min(1, t) - dip, pz];
  }, { wrap: true, uv: (u, v, U, V, p) => [[0, w], [2, d]].map(([a, s]) => p[a] + pow(clamp(2 * p[a] / s, -1, 1), 7) * (y + n * h - p[1])) });
}
function jumper(k, y, colour, surf, label, h) {
  k.paint(surf, colour); pile(k, 0.33, 0.28, h, 2, y, 2, 0.009); const t = y + 2 * h;
  k.paint("knit", colour).ring([0, t + 0.0025, -0.055], 0.078, 0.05, [0.015, 0.005], { flat: true, m: 32, n: 8 });
  k.paint("silk", label).slab(0.042, 0.001, 0.016, [0, t - 0.0035, -0.076], 0.001, 0.0004, 1);
}

const MAKE = {
  coat: (k) => garment(bust(k, 0, 0.54), { surf: "wool", colour: 0xb08a62, lining: 0x6b4a2c, hem: 0.5, flare: 1.16, over: 0.075, deep: 1.13, lapel: [0.09, 1.392], neck: { tall: 0.028, fall: 0.045 }, sleeve: [1, 1.04, 0.86],
    buttons: [1.12, 1, 0.88].flatMap((y) => [[0.022, y, 0.0135], [0.13, y, 0.0135]]), pockets: [[0.175, 0.94, 0.14, 0.052], [0.825, 0.94, 0.14, 0.052]] }),
  blazer(k) {
    const b0 = rounds(BUST, 0.94), at = rounds(BUST.map(([y, a, b, z]) => [y - 0.003, a * (y > 1.455 ? 1 : 0.84) + 0.003, b * (y > 1.455 ? 1 : 0.93) + 0.003, z]), 0.94), S = (u, v) => at((u + 0.25) % 1, 0.035 + v * 0.72), tz = (y, d) => [0, y, at(0.25, level(at, 0.25, y))[2] + d];
    bust(k, 0, 0.25).paint("linen").skin(k.r(26), k.s(5), (u, v) => b0(u, mix(0.78, 1, v)), { wrap: true }).paint("cotton", 0xeceae4).skin(k.r(26), k.s(12), S, { wrap: true }); collar(k, S, { tall: 0.028, fall: 0.033, end: [0.042, 0.036], cut: 0.003 });
    k.paint("silk", 0x421822).tube([tz(1.474, 0.004), tz(1.456, 0.008), tz(1.434, 0.007)], (t) => [mix(0.018, 0.0105, t), mix(0.005, 0.0065, sin(PI * t))], { m: 6, n: 8, sq: 0.55, up: FZ })
      .tube([[1.438, 0.005], [1.4, 0.007], [1.33, 0.008], [1.25, 0.008], [1.18, 0.008], [1.12, 0.007]].map(([y, d]) => tz(y, d)), (t) => [mix(0.0095, 0.033, ease(0, 0.85, t)), 0.0038], { m: 14, n: 8, sq: 0.45, up: FZ });
    garment(k, { surf: "wool", colour: 0x222a39, lining: 0x5a1f2c, hem: 0.864, flare: 1.06, wide: 1.06, over: 0.018, deep: 1.1, lapel: [0.076, 1.4], neck: { tall: 0.024, fall: 0.04 }, sleeve: [0.97, 0.9, -1], horn: 0x14161d,
      buttons: [[0.017, 1.09, 0.0105], [0.017, 0.995, 0.0105]], pockets: [[0.18, 0.958, 0.14, 0.046], [0.82, 0.958, 0.14, 0.046], [0.885, 1.285, 0.098, 0.024, 0.06]] });
  },
  raincoat: (k) => garment(k, { hung: true, surf: "shell", colour: NAVY, lining: 0x8fa0b5, hem: 0.62, flare: 1.16, over: 0.03, neck: { tall: 0.03, fall: 0.046, end: [0.056, 0.04] }, sleeve: [1, 1.08, 0.9], horn: 0xe9e4d8, buttons: [1.38, 1.25, 1.12, 0.99, 0.86].map((y) => [0.026, y, 0.0105]), pockets: [[0.19, 0.98, 0.14, 0.15], [0.81, 0.98, 0.14, 0.15]] }),
  puffer(k) {
    const S = garment(k, { hung: true, surf: "shell", colour: 0x2f3a33, lining: 0xb86f2c, hem: 0.88, over: 0.004, wide: 1.02, quilt: 8, thick: 0.004, neck: { tall: 0.064, still: true }, sleeve: [0.98, 1.04] });
    const z = count(40, (i) => add(lerp(S(0.006, i / 39), S(0.994, i / 39), 0.5), [0, 0, 0.0025])); k.paint("steel", 0x9a9d9f, 0.35).tube([add(z[0], [0, 0.062, 0.0015]), ...z], [0.0048, 0.0026], { m: 40, n: 6, sq: 0.55 }).slab(0.0065, 0.028, 0.0028, add(z[0], [0, 0.03, 0.0065]), 0.0015, 0.001, 1);
  },
  shirt: (k) => garment(k, { hung: true, surf: "cotton", colour: 0xf3f1ea, hem: 0.8, flare: 1.12, wide: 1.03, over: 0.014, thick: 0.002, neck: { tall: 0.028, fall: 0.042, end: [0.052, 0.038] }, sleeve: [0.98, 0.92, 0.95], buttons: [1.41, 1.32, 1.23, 1.14, 1.05, 0.96].map((y) => [0.015, y, 0.0055]), horn: 0xe8e4da, pockets: [[0.885, 1.3, 0.095, 0.105]], tail: 0.07, placket: 0.03 }),
  linen(k) {
    const S = garment(k, { hung: true, surf: "linen", colour: 0xb3a58c, hem: 0.52, flare: 1.36, over: 0.014, wide: 1.11, thick: 0.002, cinch: [1.07, 0.18], neck: { tall: 0.027, fall: 0.04, end: [0.05, 0.036] }, sleeve: [0.36, 0.92, 0.93], buttons: count(8, (i) => [0.016, 1.38 - i * 0.095, 0.0065]), horn: 0x7c5b36, placket: 0.03 });
    const v = level(S, 0.95, -0.57), p = add(S(0.965, v), [0, 0, 0.012]);
    k.paint("linen", 0x988a70).band(S, (t) => [0.01 + 0.98 * t, v], 0.034, 0.0055, { m: 44, round: true, n: 6 });
    for (const s of SIDES) {
      k.tube([O, [s * 0.02, -0.06, 0.01], [s * 0.026, -0.2, 0.014], [s * 0.034, -0.3, 0.006]].map((d) => add(p, d)), [0.011, 0.0016], { m: 10, n: 6, up: FZ })
        .tube([[0, 0, 0.007], [s * 0.035, 0.008, 0.024], [s * 0.072, 0.002, 0.018], [s * 0.074, -0.002, 0.006], [s * 0.035, 0, 0.002], O].map((d) => add(p, d)), (t) => [mix(0.007, 0.019, sin(t * PI)), 0.0016], { m: 14, n: 6, up: (t) => [s * sin(t * PI), 0, cos(t * PI)] });
    }
    k.tube([add(p, [0, -0.01, 0.008]), add(p, [0, 0.01, 0.008])], [0.009, 0.0055], { m: 3, n: 8, up: FZ, dome: 0.5 });
  },
  gown(k) {
    const form = rounds([[1.365, 0.182, 0.102, 0.004], ...BUST.slice(5, 9).map(([y, a, b, z]) => [y, a + 0.008, b + 0.008, z]), [0.7, 0.205, 0.165, 0], [0.35, 0.25, 0.23, -0.02], [0.008, 0.33, 0.33, -0.05]], 0.94), hips = form.keep(0.78), legs = form.keep(0.02);
    const f = (u, v) => {
      const q = form(u, v), fr = ease(-0.02, 0.04, q[2]), x = abs(q[0]), p = form(u, level(form, u, q[1] - (1 - ease(0, 0.22, v)) * mix(0.085 + 0.045 * bell(x, 0, 0.12), 0.064 + 0.058 * bell(x, 0, 0.036) - 0.022 * bell(x, 0.082, 0.048), fr)));
      p[2] += 0.032 * bell(p[1], 1.275, 0.052) * bell(x, 0.075, 0.052) * fr; return add(p, unit([p[0], 0, p[2]]), 0.028 * ease(0.42, 1, v) * (0.6 * sin(u * TAU * 7 + 1) + 0.4 * sin(u * TAU * 11)));
    };
    const S = drape(64, 34, f, { wrap: true, wide: (v) => 1 + 0.5 * ease(0.42, 0.95, v), hold: (u, v) => ease(0.5, 0.4, v), stiff: 0.05, steps: 130, solid: (p) => { hips(p, 1.02); legs(p, 0.52); p[1] = max(p[1], 0.006); } }), bS = rounds(BUST, 0.94), C = 0x1c1a22;
    bust(k, 0.03, 0.62).paint("silk", C, 0.52).skin(max(44, k.s(72)), 32, S, { wrap: true, thick: 0.0024, inner: 0 }).band(S, (t) => [t, 0.006], 0.007, 0.003, { m: 44, n: 5, loop: true }).paint("velvet", C).band(S, (t) => [t, 0.36], 0.03, 0.004, { m: 36, n: 6, loop: true }).paint("silk", C, 0.45);
    for (const s of SIDES) {
      const uv = spline([[0.16, 0.45], [0.17, 0.35], [0.15, 0.24], [0.105, 0.175], [0, 0.145], [-0.105, 0.175], [-0.15, 0.24], [-0.17, 0.35], [-0.16, 0.5]]);
      const at = (t) => { const [a, v] = uv(t), u = ((s > 0 ? a : 0.5 - a) + 1) % 1; return [u, v, normal(bS, u, v)]; };
      const F = add(S(s > 0 ? 0.135 : 0.365, 0.008), [0, -0.003, 0]), B = add(S(s > 0 ? 0.865 : 0.635, 0.008), [0, -0.003, 0]);
      k.tube((t) => { const [u, v, n] = at(t), p = add(bS(u, v), n, 0.0028); return lerp(lerp(p, F, ease(0.14, 0, t)), B, ease(0.86, 1, t)); }, [0.005, 0.0016], { m: 24, n: 5, round: true, up: (t) => at(t)[2] });
    }
  },
  "raincoat-small": (k) => k.put({ size: 0.64 }, () => garment(bust(k, 0, 0.12), { surf: "shell", colour: 0xcf9a30, lining: 0xf0e2b8, hem: 0.72, flare: 1.26, over: 0.032, wide: 1.04, neck: { tall: 0.03, fall: 0.044, end: [0.056, 0.038] }, sleeve: [0.92, 0.95, 0, 0.025], horn: 0xf5f0e4, buttons: [1.37, 1.23, 1.09, 0.95].map((y) => [0.03, y, 0.015]), pockets: [[0.19, 1, 0.145, 0.13], [0.81, 1, 0.145, 0.13]] })),
  knit: (k) => jumper(k, 0, 0xe6dcc6, "cable", 0x8a6a3a, 0.042),
  lounge(k) {
    k.paint("knit", 0x85878b); pile(k, 0.32, 0.27, 0.022, 2, 0, 1); jumper(k, 0.044, 0x9b9da1, "knit", 0x303236, 0.032);
    for (const s of SIDES) {
      const c = [[s * 0.028, 0.109, -0.016], [s * 0.033, 0.112, 0.045], [s * 0.046, 0.11, 0.105], [s * 0.051, 0.098, 0.141], [s * 0.053, 0.078, 0.146], [s * 0.054, 0.056, 0.144]];
      k.paint("canvas", 0xe9e6de).tube(c, 0.0024, { n: 6, m: 12, round: true }).paint("steel").tube([c[4], add(c[5], [0, -0.006, -0.001])], 0.0026, { n: 6, m: 2, round: true });
    }
  },
  scarf(k) {
    k.paint("knit", 0x611f23); pile(k, 0.3, 0.3, 0.021, 3, 0, 4);
    const at = spline([[-0.15, 0.046], [-0.142, 0.064], [-0.1, 0.069], [0.02, 0.071], [0.122, 0.07], [0.156, 0.055], [0.178, 0.029], [0.2, 0.009], [0.224, 0.0035], [0.248, 0.0032]]);
    const tail = (u, v) => { const [z, y] = at(v), x = 2 * u - 1; return [0.03 + x * (0.078 + 0.002 * sin(v * 5)) + v * 0.018, y + 0.0016 * sin(x * 3.5 + v * 5) * (1 - 0.85 * ease(0.65, 1, v)), z]; };
    k.skin(k.s(14), k.r(34), tail, { thick: 0.0062, inner: 0, flip: -1 });
    const nt = k.q < 1 ? 18 : 28;
    for (let i = 0; i < nt; i++) {
      const f = i / (nt - 1), [x, y, z] = tail(0.022 + 0.956 * f, 0.994), s1 = wave(i * 2.3, 1), s2 = wave(i * 3.7, 4), L = 0.055 + 0.007 * s2, dx = (f - 0.5) * 0.012 + 0.007 * s1, lf = (i & 1) * 0.0012;
      k.paint("wool", i % 3 ? 0x611f23 : 0x561a1e).tube([[x, y + 0.0028 + lf / 2, z - 0.003], [x + dx * 0.32 - 0.001 * s2, 0.0034 + lf, z + L * 0.34], [x + dx * 0.78 + 0.0018 * s2, 0.0028 + lf * 0.4, z + L * 0.7], [x + dx, 0.002, z + L]],
        (t) => { const r = (0.0032 + 0.001 * bell(t, 0.06, 0.09)) * (1 - 0.4 * ease(0.65, 1, t)) * (1 + 0.15 * sin(t * 28 + i * 1.7)); return [r * 1.12, r * 0.84]; },
        { n: 5, m: 7, dome: 0.45, tint: (u, v) => 0.82 + 0.18 * sin((u * 2 + v * 5 + i * 0.3) * TAU) });
    }
  },
  square(k) {
    const S = (u, v) => [(0.5 - u) * 0.9, 1.56 - v * 0.9, 0.03 + 0.006 * wave(u * 6 + v * 2, 1) * sin(PI * u)];
    k.paint("print", 0xffffff).skin(k.s(24), k.s(24), S, { thick: 0.0012, inner: 0, uv: (u, v) => [u, v] });
    const edge = (t) => { const q = (t * 4) % 1, c = floor(t * 4) % 4, d = 0.012, a = q < d ? 0.5 * d * (q / d) ** 2 : q > 1 - d ? 1 - 0.5 * d * ((1 - q) / d) ** 2 : q; return S(...[[a, 0], [1, a], [1 - a, 1], [0, 1 - a]][c]); };
    k.paint("silk", 0x16406b).tube(edge, 0.003, { loop: true, round: true, m: 80, n: 6, up: FZ });
  },
  runner: pair({ surf: "knit", colour: 0xe4e2da, grain: 1.2, foam: 0xf0eee6, sole: 0xb07a34, heel: 0.03, toe: 0.05, dip: 0.022, lining: 0xc9c5ba, soft: "velvet", rim: [0.0045, "knit", 0xd6d2c6], laces: [0xf7f5ef], stripe: 0xc98222, trim: ["shell", 0xd8d5cb], up: 0.026 }),
  oxford: pair({ slim: 0.2, colour: COGNAC, rough: 0.28, grain: 2.3, sole: 0x3c2417, cap: true, oxford: true, counter: true, rim: [0.0016, "leather", 0x4e2f1e], laces: [0x361e12], trim: ["leather", 0x5c3927] }),
  boot: pair({ colour: 0x5a402e, rough: 0.4, grain: 1.85, sole: 0x2b1c13, open: [-0.082, 0.05, 0.036, 0.1, 0.108], shaft: 0.07, dip: 0.004, toe: 0.048, heel: 0.034, welt: 0.0065, lugs: true, cuff: 0x473021, counter: true, pull: true, rim: [0.0024, "leather", 0x4a3222], laces: [0x664323, 7], eyes: true, lining: 0x9a7650, trim: ["leather", 0x523927] }),
  slipper: pair({ surf: "wool", colour: 0x85868a, grain: 1.1, sole: 0x9c6f45, heel: 0.006, toe: 0.05, open: [-0.05, 0.078, 0.036, 0.056, 0.07], dip: 0.009, welt: 0.003, soft: "velvet", lining: 0xe8dfcd, rim: [0.006, "velvet", 0xe8dfcd] }),
  tote(k) {
    const D = 0x5a3c2a, hide = () => k.paint("strap", D);
    k.paint("leather", 0x775541); const S = pouch(k, [[0.006, 0.13, 0.05], [0.007, 0.158, 0.066], [0.03, 0.168, 0.074], [0.15, 0.176, 0.07], [0.285, 0.186, 0.058]], { thick: 0.0035, back: ["velvet", 0x6a4a32], sag: 0.004 });
    k.slab(0.3, 0.004, 0.12, [0, 0.004, 0], 0.03); hide().band(S, (t) => [t, 0.04], 0.018, 0.003, { m: 48, n: 6, loop: true }).band(S, (t) => [t, 0.09], 0.05, 0.003, { m: 48, n: 6, loop: true });
    for (const z of [0, 0.5]) {
      const [a, b] = [0.17, 0.33].map((u) => {
        hide().band(S, [[u + z, 0.5], [u + z, 0.3], [u + z, 0.13]], 0.024, 0.004, { m: 8 }); k.paint("brass");
        onto(k, S, u + z, 0.13, 0.002, () => k.ring([0, 0.006, 0], 0.011, 0.011, 0.0022, { flat: true, m: 16 })); onto(k, S, u + z, 0.42, 0.003, () => k.stud(O, UP, 0.004, 0.003));
        return add(S(u + z, 0.13), normal(S, u + z, 0.13), 0.008);
      }), up = (t, y) => add(lerp(a, b, t), [0, y, (z ? -1 : 1) * y * 0.2]);
      k.paint("leather", D).tube([a, up(0, 0.03), up(0.14, 0.104), up(0.5, 0.13), up(0.86, 0.104), up(1, 0.03), b], 0.006, { m: 24 });
    }
    const p = add(S(0.17, 0.13), [0.004, -0.115, 0.016]); k.paint("leather", 0x775541).slab(0.034, 0.055, 0.004, p, 0.003, 0.001).tube([add(p, [0, 0.05, 0.002]), add(p, [-0.004, 0.115, -0.002])], [0.003, 0.0012], { m: 3, n: 6, up: FZ });
  },
  clutch(k) {
    k.paint("leather", 0x571a27, 0.36); const S = pouch(k, [[0, 0.012, 0.002], [0.003, 0.116, 0.017], [0.022, 0.127, 0.024], [0.09, 0.129, 0.021], [0.138, 0.124, 0.015], [0.151, 0.112, 0.008], [0.154, 0.092, 0.002]], { sq: 0.36, nv: 16, soft: 0.008, grain: 1.6 });
    k.patch(S, 24, 10, (a, b) => [mix(0.012, 0.488, a), b * (0.56 - 0.24 * abs(2 * a - 1) ** 1.7)], 0.0026, FG).paint("brass");
    onto(k, S, 0.25, 0.51, 0.0035, () => k.lathe([[0, 0], [0.013, 0], [0.013, 0.003], [0.008, 0.0045], [0.007, 0.008], [0, 0.01]], 20, 0.001));
    for (const s of SIDES) { k.ring([s * 0.123, 0.141, 0], 0.004, 0.004, 0.0012, { m: 12 }); }
    const at = spline([[-0.124, 0.139, 0], [-0.15, 0.07, 0.03], [-0.13, 0.006, 0.075], [-0.04, 0.004, 0.1], [0.05, 0.004, 0.085], [0.125, 0.006, 0.07], [0.15, 0.07, 0.03], [0.124, 0.139, 0]]), n = k.q < 1 ? 36 : 54;
    for (let i = 0; i < n; i++) { const p0 = at(i / n), p1 = at((i + 1) / n), p = lerp(p0, p1, 0.5), d = sub(p1, p0), L = max(0.0058, long(d) * 0.68), T = unit(d), a = unit(cross(T, [0, 1, 0.3])), b = i & 1 ? a : cross(T, a); k.tube((t) => add(add(p, T, L * cos(t * TAU)), b, 0.0033 * sin(t * TAU)), 0.001, { loop: true, m: 7, n: 4, up: cross(T, b) }); }
  },
  backpack(k) {
    const L = () => k.paint("strap", 0x583b2a), belt = { sq: 0.45, uv: across(0.45) }, g = { grain: 0.6 }; k.paint("canvas", 0x4f533b);
    const S = pouch(k, [[0, 0.09, 0.04], [0.004, 0.13, 0.062], [0.04, 0.147, 0.078], [0.2, 0.15, 0.08], [0.33, 0.142, 0.07], [0.382, 0.118, 0.05], [0.398, 0.072, 0.02]], { sq: 0.5, nv: 22, soft: 0.03, ...g });
    k.patch(S, 24, 14, (a, b) => [mix(0.01, 0.49, a), b * (0.43 - 0.07 * abs(2 * a - 1) ** 4)], 0.0045, { even: 0.5, ...g });
    pouch(k, [[0.05, 0.085, 0.012, 0.074], [0.055, 0.1, 0.03, 0.074], [0.1, 0.104, 0.036, 0.074], [0.15, 0.1, 0.03, 0.074], [0.158, 0.08, 0.01, 0.074]], { sq: 0.45, nv: 10, nu: 32, ...g });
    L().band(S, (t) => [t, 0.9], 0.05, 0.003, { m: 40, loop: true }).band(S, (t) => [mix(0.015, 0.485, t), 0.43 - 0.07 * abs(2 * t - 1) ** 4], 0.016, 0.011, { m: 24, n: 6 });
    for (const x of [-0.065, 0.065]) {
      const u = 0.25 - x * 0.5, on = (v, d) => { const p = S(u, v), n = normal(S, u, v); return [x, p[1] + n[1] * d, p[2] + n[2] * d]; };
      L().tube([[x, 0.388, -0.018], on(0.05, 0.007), on(0.15, 0.007), on(0.28, 0.007), on(0.41, 0.0125), [x, 0.2, 0.087], [x, 0.162, 0.095], [x, 0.142, 0.107], [x, 0.095, 0.112]], [0.011, 0.002], { m: 20, up: (t) => [0, 1 - t * 1.4, 1], ...belt });
      k.put({ at: [x, 0.184, 0.089], pitch: PI / 2 - 0.16 }, () => buckle(k, 0.015, 0.012)); L().tube([[x, 0.38, -0.05], [x * 1.1, 0.34, -0.115], [x * 1.5, 0.2, -0.13], [x * 1.7, 0.06, -0.09], [x * 1.7, 0.025, -0.06]], [0.022, 0.004], { m: 16, up: [0, 0.3, -1], ...belt });
    }
    L().tube([[-0.035, 0.386, -0.03], [-0.03, 0.43, -0.035], [0.03, 0.43, -0.035], [0.035, 0.386, -0.03]], 0.0055, { m: 16 });
  },
  strap(k) {
    const turn = (t) => t * TAU * 1.78 + 0.38, at = (t) => { const a = turn(t), r = 0.047 + 0.016 * t + 0.002 * sin(a * 2); return [r * 1.28 * cos(a), 0.015 + 0.0016 * sin(t * 7), r * 1.14 * sin(a)]; };
    const tg = (t) => unit(sub(at(t + 0.01), at(t - 0.01))), nrm = (t) => cross(UP, tg(t)), belt = { sq: 0.45, uv: across(0.45) };
    k.paint("strap", 0x563522).tube(at, (t) => [0.0115 * mix(0.6, 1, ease(0, 0.08, min(t, 1 - t))), 0.0016], { m: 66, up: nrm, ...belt })
      .paint("strap", 0x72462c).tube((s) => add(at(0.55 + 0.34 * s), nrm(0.55 + 0.34 * s), 0.0028), (s) => [0.017 - 0.004 * (2 * s - 1) ** 4, 0.0024], { m: 22, up: (s) => nrm(0.55 + 0.34 * s), ...belt });
    for (const t of [0.58, 0.86]) { k.put({ at: add(at(t), nrm(t), 0.0016), axes: [nrm(t), UP, tg(t)] }, () => k.paint("leather", 0x452818).ring([0, 0, 0], 0.0048, 0.018, [0.003, 0.0013], { m: 12, sq: 0.45 })); }
    k.put({ at: add(at(0.94), nrm(0.94), 0.0024), axes: [DN, nrm(0.94), tg(0.94)] }, () => buckle(k, 0.013, 0.01));
    for (const t of [0, 1]) {
      const a = turn(t), g = t ? 1 : -1, d = [-sin(a) * g, 0, cos(a) * g], up = [d[2], 0, -d[0]], P = (x, y) => add(add(at(t), d, x), [0, y, 0]);
      k.paint("leather", 0x4d2b1a).tube([P(-0.003, 0), P(0.016, -0.002), P(0.031, -0.005)], (s) => [mix(0.0068, 0.0048, s), 0.0018], { m: 5, up, sq: 0.55 })
        .stud(add(P(0.032, -0.005), up, -0.001), up, 0.008, 0.0018).paint("steel").tube((s) => P(0.038 + 0.0072 * cos(s * TAU), 0.0072 * sin(s * TAU) - 0.005), 0.0011, { loop: true, round: true, m: 16, n: 6, up });
    }
  },
  watch(k) {
    const steel = (r = 0.16, c) => k.paint("steel", c, r), bar = (a, r0, r1, w, y, c = 0x26282c) => k.put({ yaw: -a }, () => steel(0.3, c).skin(1, 1, (u, v) => [(0.5 - u) * w, y + 0.0002, -mix(r0, r1, v)], { flip: -1 }));
    k.paint("brass").slab(0.052, 0.0045, 0.038); for (const s of SIDES) { k.slab(0.0032, 0.0105, 0.02, [s * 0.021, 0.004, -0.002], 0.001, 0.0008, 1); }
    k.put({ at: [0, 0.043, 0.001], pitch: 0.64 }, () => {
      k.paint("velvet", 0xb8ad98).skin(k.r(30), k.r(16), (u, v) => {
        const [y, z] = oval(u, 0.0242, 0.0258, 0.84), a = v * PI, x = -0.0315 * cos(a), cap = sin(a) ** 0.2 * (1 - 0.022 * bell(x, 0, 0.011)); return [x, y * cap, z * cap];
      }, { wrap: true, grain: 5.5 });
      const links = k.q < 1 ? 15 : 23, len = k.q < 1 ? 0.01 : 0.0068;
      for (let i = 0; i < links; i++) {
        const a = 0.48 + (i / (links - 1)) * (TAU - 0.96), c = cos(a), d = sin(a), w = mix(0.0096, 0.008, sin(a / 2));
        k.put({ at: [0, 0.0244 * c, 0.026 * d], axes: [FX, [0, c, d], [0, -d, c]] }, () => { steel(0.3).slab(w * 2, 0.0025, len, O, 0.001, 0.0007, 1); steel(0.1, 0xe2e4e6).slab(w * 0.78, 0.003, len, O, 0.0009, 0.0006, 1); });
      }
      steel(0.22).slab(0.0172, 0.0032, 0.016, [0, -0.028, 0], 0.0012, 0.0008, 1);
      k.put({ at: [0, 0.0248, 0] }, () => {
        steel().lathe([[0, 0], [0.0175, 0], [0.02, 0.003], [0.02, 0.0062], [0.0185, 0.0082], [0.0172, 0.0086], [0.0168, 0.0076], [0.0168, 0.0068], [0, 0.0068]], 40, 0.0005).tube([[0.0195, 0.0045, 0], [0.0235, 0.0045, 0]], (t) => (t < 0.4 ? 0.0014 : 0.0027), { n: 12, m: 6, round: true });
        for (const x of SIDES) { for (const z of SIDES) { k.tube([[x * 0.0118, 0.0045, z * 0.0135], [x * 0.0116, 0.0022, z * 0.0182], [x * 0.0112, -0.0026, z * 0.0208]], [0.0018, 0.0014], { m: 5 }); } }
        k.paint("lacquer", 0xe9dfc8, 0.45).lathe([[0, 0.0071], [0.0167, 0.0071], [0.0168, 0.0066], [0.0168, 0.0074], [0.0166, 0.0072]], 36, 0);
        for (let i = 0; i < 60; i++) { if (i % 5 === 0 || k.q === 1) { bar(i * TAU / 60, i % 5 ? 0.0152 : i % 15 ? 0.0128 : 0.0116, i % 5 ? 0.016 : 0.0158, i % 5 ? 0.0002 : i ? 0.00075 : 0.0016, 0.0071); } }
        k.put({ at: [0, 0.0072, 0.007] }, () => { k.paint("lacquer", 0xcfc3a8).lathe([[0, 0], [0.0036, 0], [0.0038, 0.0002], [0.0038, 0]], 20, 0); bar(2.3, -0.0008, 0.0032, 0.0003, 0.0002); });
        bar(TAU * 10.15 / 12, -0.002, 0.0088, 0.0012, 0.0076); bar(TAU * 9 / 60, -0.0025, 0.0138, 0.0009, 0.008); bar(TAU * 0.58, -0.004, 0.0145, 0.00025, 0.0084, 0x7a1f1f); k.stud([0, 0.0074, 0], UP, 0.0009, 0.0016);
      });
    });
  },
  gloves(k) {
    const fine = { uv: (u, v, U, V, [x, y, z]) => [(x + y * 0.35) * 2.1, (z - y * 0.5) * 2.1] }, fn = k.q < 1 ? 8 : 12, fv = k.q < 1 ? 8 : 11;
    const rows = spline([[-0.088, 0.037, 0.007, 0.008, 0], [-0.056, 0.0345, 0.0074, 0.0083, -0.001], [-0.012, 0.0415, 0.0094, 0.0098, -0.003], [0.026, 0.0415, 0.0088, 0.0094, -0.001], [0.046, 0.038, 0.0072, 0.0082, 0], [0.053, 0.035, 0.0006, 0.0076, 0]]);
    const digit = (at, rw, rh) => k.skin(fn, fv, (u, v) => {
      const t = min(1, v / 0.7), c = max(0, (v - 0.7) / 0.3), s = t * 0.88 + 0.12 * sin(c * PI / 2), p = at(s), T = unit(sub(at(min(1, s + 0.02)), at(max(0, s - 0.02)))), ax = unit(cross(UP, T));
      const f = mix(1, 0.78, ease(0.08, 1, t)) * cos(c * PI / 2) * (1 - 0.02 * sin(t * PI * 3)), [x, y] = oval(u, rw(t) * f, rh(t) * f, 0.86);
      return add(add(p, ax, x), cross(T, ax), y * (y > 0 ? 1.04 : 0.78));
    }, { wrap: true, ...fine });
    const one = () => {
      k.paint("leather", 0x3b2418, 0.38).skin(k.r(26), k.s(15), (u, v) => {
        const [z, rx, ry, yc, xc] = rows(v), [x, y] = oval(u, rx, ry, 0.78);
        return [x + xc, yc + y * (y > 0 ? 1.06 : 0.78) + 0.0013 * cos(x / rx * PI * 0.5) * sin(v * PI), z + (v > 0.72 ? 0.0045 * ease(0.72, 1, v) * cos(x / rx * PI * 3.5) ** 2 : 0)];
      }, { wrap: true, ...fine });
      for (const [x0, x1, z1, rw, rh] of [[-0.0265, -0.03, 0.138, 0.009, 0.0068], [-0.0088, -0.01, 0.151, 0.0095, 0.0072], [0.0092, 0.011, 0.141, 0.009, 0.0068], [0.026, 0.0305, 0.118, 0.008, 0.0061]]) {
        const y0 = 0.0081 - 0.0007 * (x0 / 0.026) ** 2;
        digit((s) => [mix(x0, x1, s), mix(y0, rh * 0.76, ease(0.12, 1, s)) + 0.0013 * sin(PI * s ** 0.85), mix(0.036, z1, s)], () => rw, () => rh);
      }
      digit(spline([[-0.023, 0.0082, -0.02], [-0.042, 0.0084, 0.012], [-0.05, 0.0074, 0.048], [-0.0485, 0.0058, 0.078]]), (t) => mix(0.0122, 0.0088, t), (t) => mix(0.0082, 0.0066, t));
      k.paint("leather", 0x311d13, 0.34);
      for (const s of [-1, 0, 1]) { k.tube([[s * 0.011, 0.0182 - abs(s) * 0.0008, -0.032], [s * 0.0135, 0.0198 - abs(s) * 0.001, 0.002], [s * 0.015, 0.018 - abs(s) * 0.0008, 0.032]], [0.0011, 0.0008], { m: 7, n: 5, up: UP }); }
      k.paint("knit", 0xb39a7a).tube([[0, 0.008, -0.082], [0, 0.008, -0.091]], [0.0345, 0.0062], { up: UP, n: 18, m: 2, round: true, dome: 0.05 })
        .paint("leather", 0x2e1b11, 0.34).ring([0, 0.008, -0.088], 0.0375, 0.0076, 0.0016, { m: 24 });
    };
    k.put({ at: [0.028, 0.0005, 0.004], yaw: 0.2 }, one).put({ at: [-0.02, 0.0175, -0.006], yaw: -0.26, flip: -1, pitch: -0.035, roll: 0.04 }, one);
  },
  umbrella: (k) => k.put({ at: [0.02, 0.02, 0], roll: 0.075 }, () => {
    k.paint("steel").tube([O, [0, 0.1, 0]], 0.0042, { m: 3, n: 10, round: true }).paint("wood", 0x8c5a2e).tube([[0, 0.7, 0], [0, 0.77, 0]], 0.0072, { m: 2, round: true }).paint("brass").lathe([[0, 0.075], [0.008, 0.075], [0.0095, 0.1], [0, 0.1]], 16);
    const at = spline([[0.09, 0.01], [0.12, 0.014], [0.35, 0.021], [0.55, 0.026], [0.68, 0.029], [0.705, 0.027]]), on = (t) => [cos(t * TAU), 0, sin(t * TAU)];
    k.paint("silk", NAVY, 0.55).skin(k.s(64), k.s(16), (u, v) => { const [y, r] = at(v), g = (u * 8 + v * 0.7) % 1, R = r * (1 - 0.2 * g ** 3 - 0.18 * bell(y, 0.52, 0.018) + 0.02 * wave(v * 30 + u * 20)); return add([0, y + 0.012 * v * v * (1 - abs(2 * ((u * 8) % 1) - 1)), 0], on(u), R); }, { wrap: true });
    k.tube((t) => add([0, 0.52, 0], on(t), 0.0265), [0.011, 0.0016], { loop: true, round: true, m: 24, n: 6, up: on }).paint("brass").stud([0, 0.52, 0.0275], FZ, 0.006, 0.003).lathe([[0, 0.758], [0.0108, 0.758], [0.0108, 0.785], [0, 0.785]], 16);
    for (let i = 0; i < 8; i++) { const d = on(i / 8 + 0.05); k.tube([add([0, 0.7, 0], d, 0.026), add([0, 0.722, 0], d, 0.018)], 0.0017, { n: 5, m: 2 }); }
    k.paint("wood", 0x8c5a2e).tube([[0, 0.78, 0], [0, 0.85, 0], [0.004, 0.885, 0], [0.03, 0.915, 0], [0.065, 0.9, 0], [0.078, 0.865, 0], [0.074, 0.84, 0]], (t) => 0.0105 - 0.0008 * ease(0.8, 1, t), { m: 32, n: 14, round: true });
  }),
  harness(k) {
    const path = spline([[0, 0.345, -0.27], [0, 0.352, -0.2], [0, 0.352, -0.1], [0, 0.345, 0], [0, 0.345, 0.1], [0, 0.4, 0.19], [0, 0.48, 0.24], [0, 0.52, 0.262]]), R = spline([[0.055, 0.06], [0.08, 0.085], [0.082, 0.092], [0.095, 0.115], [0.098, 0.125], [0.08, 0.098], [0.058, 0.066], [0.056, 0.062]]);
    const T = (t) => unit(sub(path(t + 0.01), path(t - 0.01))), up = (t) => cross(T(t), FX), S = (u, v) => { const [a, c] = oval(u, ...R(v)); return add(add(path(v), FX, a), up(v), c); };
    k.paint("linen").tube(path, R, { m: 30, n: 28, round: true, up, dome: 0.3 });
    k.put({ at: add(path(1), T(1), 0.008), axes: [FX, T(1), cross(FX, T(1))] }, () => {
      const cap = [[0, 0], [1, 0], [1.02, 0.008], [0.85, 0.016], [0.22, 0.02], [0, 0.02]];
      k.paint("wood").skin(k.r(24), 5, (u, v, i, j) => { const [x, z] = oval(u, 0.055 * cap[j][0], 0.061 * cap[j][0]); return [x, cap[j][1], z]; }, { wrap: true, caps: true, uv: (u, v, U, V, [x, , z], [, b]) => (abs(b) > 0.5 ? [x, z] : [U, V]) })
        .paint("brass").lathe([[0, 0.019], [0.008, 0.021], [0.012, 0.032], [0, 0.042]], 16, 0.004);
    });
    k.paint("brass").tube([[0, 0.012, -0.03], [0, 0.26, -0.03]], 0.008, { m: 2, n: 12, round: true }).put({ at: [0, 0, -0.03] }, () => k.lathe([[0, 0], [0.11, 0], [0.11, 0.008], [0.02, 0.014], [0.01, 0.03], [0, 0.03]], 36));
    k.paint("leather", 0x5c341e).patch(S, 12, 10, (a, b) => [0.25 + (a - 0.5) * 0.16 * (1 - 0.35 * (2 * b - 1) ** 2), 0.38 + b * 0.3], 0.0032, FG)
      .patch(S, 10, 10, (a, b) => [0.75 + (a - 0.5) * (0.045 + 0.055 * sin(PI * b)), 0.4 + b * 0.26], 0.0032, FG);
    const B = (list, loop) => k.paint("strap").band(S, list, 0.021, 0.004, { m: loop ? 40 : 14, loop });
    B((t) => [t, 0.655 + 0.05 * cos((t - 0.25) * TAU)], true); B((t) => [t, 0.4], true); B([[0.25, 0.38], [0.25, 0.5], [0.25, 0.6], [0.25, 0.7]]); B([[0.75, 0.38], [0.75, 0.5], [0.75, 0.68]]);
    for (const u of [0.02, 0.48]) { onto(k, S, u, 0.4, 0.006, () => k.put({ yaw: PI / 2 }, () => buckle(k, 0.015, 0.012))); }
    k.paint("brass");
    for (const [u, v] of [[0.25, 0.4], [0.25, 0.7], [0.75, 0.4], [0.75, 0.68]]) { onto(k, S, u, v, 0.005, () => k.stud(O, UP, 0.0045, 0.0028)); }
    onto(k, S, 0.25, 0.52, 0.0045, () => k.ring([0, 0.01, 0], 0.013, 0.011, 0.0024));
  },
};

/* Stands ---- */

const pole = (k, a, b, r = 0.011) => k.paint("brass").tube([a, b], r, { m: 2, n: 10, dome: 0.1 }), four = (f) => SIDES.forEach((x) => SIDES.forEach((z) => f(x, z)));
const HOLD = {
  mannequin: (k, s = 1) => k.put({ size: s }, () => { k.paint("wood").lathe([[0, 0], [0.17, 0], [0.17, 0.018], [0.15, 0.03], [0.03, 0.036], [0.018, 0.06], [0, 0.06]], 36, 0.005); pole(k, [0, 0.05, 0], [0, 0.83, 0], 0.012 / sqrt(s)).lathe([[0, 0.76], [0.02, 0.76], [0.022, 0.79], [0, 0.8]], 16, 0.003); }),
  "mannequin-small": (k) => HOLD.mannequin(k, 0.64),
  form: (k, s = 1) => k.put({ size: s }, () => bust(k, 0, 1)), "form-small": (k) => HOLD.form(k, 0.64), hanger,
  rail(k, w = 1.9) { const x = w / 2; for (const s of [-x, x]) { k.paint("marble").slab(0.12, 0.05, 0.42, [s, 0, 0], 0.02, 0.004); pole(k, [s, 0.05, 0], [s, 1.64, 0]); } pole(k, [-x - 0.011, 1.629, 0], [x + 0.011, 1.629, 0]); },
  valet: (k) => HOLD.rail(k, 0.72),
  table(k) {
    k.paint("wood").slab(1.56, 0.06, 0.78, [0, 0.7, 0], 0.05, 0.006, 5).paint("marble").slab(1.6, 0.022, 0.82, [0, 0.76, 0], 0.06, 0.004, 5);
    four((x, z) => pole(k, [x * 0.66, 0, z * 0.28], [x * 0.66, 0.7, z * 0.28], 0.014)); for (const x of [-0.66, 0.66]) { pole(k, [x, 0.14, -0.28], [x, 0.14, 0.28], 0.008); } pole(k, [-0.66, 0.14, 0], [0.66, 0.14, 0], 0.008);
  },
  plinth: (k) => k.paint("plaster", 0xe4dccd).slab(0.5, 0.72, 0.5, [0, 0.03, 0]).paint("brass").slab(0.46, 0.03, 0.46).paint("marble").slab(0.53, 0.025, 0.53, [0, 0.75, 0]),
  shelf(k) {
    const W = 1.76, H = 2.02; k.paint("wood").slab(W, H, 0.03, [0, 0, -0.2]).slab(W + 0.03, 0.08, 0.4).slab(W + 0.05, 0.035, 0.42, [0, H, 0]); for (const x of [-W / 2, 0, W / 2]) { k.slab(0.03, H, 0.4, [x, 0, 0]); }
    for (const y of [0.42, 0.94, 1.46]) { k.paint("wood", 0x6b4c38).slab(W, 0.028, 0.39, [0, y, 0]).paint("brass").slab(W, 0.024, 0.006, [0, y + 0.002, 0.197], 0.002, 0.001).paint("glow", 0xffe2b8).slab(W - 0.06, 0.012, 0.012, [0, y + 0.5, -0.175]); }
  },
  case(k) {
    const W = 1.7, D = 0.58, y = 0.9, thin = [0.002, 0.001, 1]; k.paint("wood").slab(W, y - 0.09, D, [0, 0.06, 0]).paint("brass").slab(W - 0.08, 0.06, D - 0.08).slab(W + 0.012, 0.03, D + 0.012, [0, y - 0.03, 0]);
    four((x, z) => k.slab(0.01, 0.34, 0.01, [x * W / 2, y, z * D / 2], ...thin)); for (const s of SIDES) { k.slab(0.01, 0.01, D + 0.01, [s * W / 2, y + 0.34, 0], ...thin).slab(W, 0.01, 0.01, [0, y + 0.34, s * D / 2], ...thin); }
    k.paint("velvet", 0x4d5a50).slab(W - 0.03, 0.006, D - 0.03, [0, y - 0.004, 0]).paint("velvet", 0xc4b8a2); for (const x of [-0.6, -0.2, 0.2, 0.6]) { k.slab(0.34, 0.014, 0.36, [x, y, 0], 0.012, 0.005); }
  },
  frame(k) {
    const c = 1.11, r = 0.52; k.paint("wood"); for (const s of SIDES) { k.slab(0.04, 2 * r + 0.04, 0.05, [s * r, c - r - 0.02, 0]).slab(2 * r, 0.04, 0.05, [0, c + s * r - 0.02, 0]); }
    k.paint("linen", 0xefe8da).slab(2 * r, 2 * r, 0.012, [0, c - r, -0.012]); for (const s of SIDES) { pole(k, [s * 0.36, 0, 0.16], [s * 0.36, c - r, 0], 0.01); } pole(k, [0, 0, -0.34], [0, c + 0.2, -0.03], 0.01);
  },
  stand(k) {
    k.paint("marble").lathe([[0, 0], [0.13, 0], [0.13, 0.026], [0, 0.026]], 32, 0.004).paint("brass"); for (const y of [0.3, 0.52]) { k.ring([0, y, 0], 0.1, 0.1, 0.0055, { flat: true, m: 32 }); }
    for (let i = 0; i < 4; i++) { const [x, z] = oval(i / 4 + 0.1, 0.1); pole(k, [x, 0.02, z], [x, 0.52, z], 0.005); }
  },
};
export const FORMS = Object.freeze(Object.keys(MAKE));

/* Self-occlusion baked per vertex through a fine voxel grid of the piece. */
function openness(o, box) {
  const lo = box.map((b) => b[0]), size = box.map((b) => b[1] - b[0]), c = max(0.0018, max(...size) / 48), [X, Y, Z] = size.map((x) => ceil(x / c) + 1), full = new Uint8Array(X * Y * Z);
  const at = (p) => [0, 1, 2].map((a) => floor((p[a] - lo[a]) / c)), P = (i) => [o.p[i * 3], o.p[i * 3 + 1], o.p[i * 3 + 2]];
  for (let t = 0; t < o.i.length; t += 3) {
    const [a, b, d] = [P(o.i[t]), P(o.i[t + 1]), P(o.i[t + 2])], n = ceil(max(long(sub(b, a)), long(sub(d, a))) / c);
    for (let i = 0; i <= n; i++) { for (let j = 0; j <= n - i; j++) { const [x, y, z] = at(add(add(a, sub(b, a), i / (n || 1)), sub(d, a), j / (n || 1))); full[(z * Y + y) * X + x] = 1; } }
  }
  const rays = count(16, (i) => { const y = 1 - (i + 0.5) / 8, r = sqrt(1 - y * y), a = i * 2.39996; return [r * cos(a), y, r * sin(a)]; });
  for (let v = 0; v < o.p.length / 3; v++) {
    const n = [o.n[v * 3], o.n[v * 3 + 1], o.n[v * 3 + 2]], p = add(P(v), n, c * 1.8); let sum = 0, all = 0;
    for (const r of rays) {
      const w = dot(r, n) + 0.15; if (w <= 0) { continue; } all += w; let free = 1;
      for (let s = 0.4; s < 9; s *= 1.5) { const [x, y, z] = at(add(p, r, s * c)); if (x < 0 || y < 0 || z < 0 || x >= X || y >= Y || z >= Z) { break; } if (full[(z * Y + y) * X + x]) { free = min(1, s / 12); break; } }
      sum += w * free;
    }
    o.c[v * 4 + 3] = round(255 * mix(0.32, 1, sum / all));
  }
}

export function shape(name, tier = "high") {
  const k = modeller(tier === "low" ? 0.52 : 1); (MAKE[name] || HOLD[name])(k);
  const o = k.out, box = [0, 1, 2].map((a) => { let l = 1e9, h = -1e9; for (let i = a; i < o.p.length; i += 3) { l = min(l, o.p[i]); h = max(h, o.p[i]); } return [l, h]; });
  openness(o, box);
  return { position: new Float32Array(o.p), normal: new Int8Array(o.n.flatMap((x, i) => (i % 3 === 2 ? [round(x * 127), 0] : round(x * 127)))), uv: new Float32Array(o.t),
    color: new Uint8Array(o.c), surf: new Uint8Array(o.s), index: new Uint32Array(o.i), box };
}

/* Cloth textures ---- */

// 13 procedural n-by-n normal, tone and gloss layers
export function cloths(n = 512) {
  const hash = (x, y, s) => { const a = sin(x * 127.1 + y * 311.7 + s * 74.7) * 43758.5453; return a - floor(a); };
  const noise = (x, y, m, s = 0) => {
    x *= m; y *= m; const i = floor(x), j = floor(y), f = ease(0, 1, x - i), g = ease(0, 1, y - j), h = (a, b) => hash((a % m + m) % m, (b % m + m) % m, s);
    return mix(mix(h(i, j), h(i + 1, j), f), mix(h(i, j + 1), h(i + 1, j + 1), f), g) - 0.5;
  };
  const cloud = (x, y, m, s) => noise(x, y, m, s) + noise(x, y, m * 2, s + 1) / 2 + noise(x, y, m * 4, s + 2) / 4 + noise(x, y, m * 8, s + 3) / 8;
  const cells = (x, y, m) => { let a = 9, b = 9; const i = floor(x * m), j = floor(y * m); for (let q = -1; q < 2; q++) { for (let p = -1; p < 2; p++) { const g = ((i + p) % m + m) % m, h = ((j + q) % m + m) % m, d = hypot(i + p + 0.15 + 0.7 * hash(g, h, 1) - x * m, j + q + 0.15 + 0.7 * hash(g, h, 2) - y * m); if (d < a) { b = a; a = d; } else { b = min(b, d); } } } return b - a; };
  const frac = (x) => x - floor(x), hide = (x, y, m) => ease(0, 0.35, cells(x, y, m)) * 0.8 + 0.5 * cloud(x, y, 6, 4);
  const stocking = (x, y, a, b) => { const c = abs(frac(x * a) - 0.5) * 2; return sqrt(max(0, 1 - (2 * abs(c - 0.5)) ** 2)) * (0.45 + 0.55 * sin(PI * frac(y * b + c * 0.62))); };
  const DRAW = [
    (x, y) => { const f = cloud(x, y, 40, 1); return [0.5 * sin(TAU * (x * 26 + y * 26)) + 1.4 * noise(x, y, 120, 5) + 0.6 * f, 1 + 0.12 * f + 0.16 * noise(x, y, 128, 6) + 0.05 * sin(TAU * (x * 26 + y * 26)), 1, 0.7]; },
    (x, y) => { const h = stocking(x, y, 10, 13); return [h + 0.5 * noise(x, y, 90, 2), 0.62 + 0.42 * h, 1, 2.4]; },
    (x, y) => { const s = (frac(x * 2) - 0.5) / 0.27, h = stocking(x, y, 24, 28), rope = abs(s) < 1 ? sqrt((1 - s * s) * (1 - (2 * frac(y * 4 + 0.6 * s) - 1) ** 2)) : 0, rib = bell(abs(s), 1.45, 0.14); return [3 * rope + 1.2 * rib + 0.4 * h, 0.62 + 0.32 * max(rope, rib * 0.8) + 0.12 * h, 1, 3]; },
    (x, y) => [0.4 * sin(TAU * y * 64) + 0.8 * cloud(x, y, 5, 3), 1 + 0.03 * noise(x * 2, y, 60, 1), 1 + 0.15 * cloud(x, y, 8, 5), 0.22],
    (x, y) => { const m = 64, u = frac(x * m) - 0.5, v = frac(y * m) - 0.5, w = (floor(x * m) + floor(y * m)) & 1, s = w ? noise(x * 2, y, 32, 3) : noise(x, y * 2, 32, 5), c = cloud(x, y, 16, 7), h = w ? cos(PI * u) * (0.58 + 0.42 * cos(PI * v)) : cos(PI * v) * (0.58 + 0.42 * cos(PI * u)); return [h + 0.28 * s + 0.18 * c, 0.87 + 0.16 * h + 0.08 * s + 0.05 * c, 1.08 - 0.12 * h, 0.78]; },
    (x, y) => { const h = hide(x, y, 26); return [h, 0.9 + 0.12 * h + 0.12 * cloud(x, y, 3, 9), 1.15 - 0.3 * h, 0.75]; },
    (x, y) => { const r = frac(x * 7 + 0.5 * cloud(x, y, 2, 1) + 0.12 * cloud(x * 2, y, 4, 2)), ring = r * r * ease(1, 0.85, r), pore = max(0, noise(x * 4, y * 0.25, 128, 5) - 0.1); return [-pore - ring * 0.2, 1.1 - 0.2 * ring - 0.45 * pore + 0.16 * cloud(x * 2, y, 3, 6) + 0.1 * noise(x, y * 0.125, 64, 3), 1 + 0.3 * ring, 0.25]; },
    (x, y) => { const a = x + 0.22 * cloud(x, y, 3, 2), b = y + 0.22 * cloud(x, y, 3, 7), v = (m, s, w) => exp(-abs(noise(a, b, m, s)) * w), vein = 0.7 * v(3, 4, 60) * ease(-0.2, 0.3, noise(x, y, 4, 9)) + 0.3 * v(6, 5, 45) * ease(-0.1, 0.3, noise(x, y, 5, 3)); return [0, 1.03 - 0.62 * vein + 0.07 * cloud(x, y, 4, 8), 1 + 0.3 * vein, 0]; },
    (x, y) => { const X = 2 * x - 1, Y = 2 * y - 1, e = max(abs(X), abs(Y)), r = hypot(X, Y), a = atan2(Y, X), w = 2.2 / n, cut = (v, c, f = 1) => ease(c + w * f, c - w * f, v);
      const sd = hypot(frac(x * 17 + (floor(y * 34) & 1) / 2) - 0.5, (frac(y * 34) - 0.05) * 0.5), p = 0.5 + 0.5 * cos(a * 16), q = 0.5 + 0.5 * cos(a * 8 + PI);
      let t = mix(mix(0.3, 0.56, cut(abs(sd - 0.24), 0.035, 8)), 0.82, cut(abs(sd - 0.42), 0.05, 8)), m = mix(0.75, mix(0.18, 0.94, cut(abs(frac(a * 32 / TAU) - 0.5), 0.2, 5) * cut(abs(r - 0.52), 0.03)), cut(r, 0.57));
      m = mix(mix(m, 0.95, cut(r, 0.375 + 0.1 * q)), mix(0.32, 0.8, cut(abs(r - 0.3), 0.012)), cut(r, 0.36 + 0.1 * q));
      m = mix(mix(m, 0.06, cut(r, 0.23 + 0.05 * p)), mix(0.55, 0.94, ease(0.4, 0.6, p)), cut(r, 0.21 + 0.05 * p));
      t = mix(t, mix(mix(m, 0.06, cut(r, 0.075)), 0.84, cut(r, 0.05)), cut(r, 0.62));
      const d = hypot((frac((abs(X) > abs(Y) ? Y : X) * 7.5) - 0.5) * 0.13, e - 0.835), ring = max(cut(abs(d - 0.045), 0.009), cut(d, 0.016));
      return [0.4 * sin(TAU * (x + y) * 220), mix(0.05, mix(0.95, mix(mix(0.12, 0.94, ring), mix(0.75, t, cut(e, 0.74)), cut(e, 0.76)), cut(e, 0.905)), cut(e, 0.93)), 1, 0.12]; },
    (x, y) => [cloud(x, y, 5, 5), 1 + 0.05 * cloud(x, y, 5, 1), 1 + 0.25 * cloud(x, y, 9, 2), 0.5],
    (x, y) => { const f = noise(x, y, 110, 1) + noise(x, y, 60, 2); return [f, 1 + 0.07 * cloud(x, y, 6, 3) + 0.12 * f, 1, 0.5]; },
    () => [0, 1, 1, 0],
    (x, y) => { const h = hide(x, y, 14) * 0.5, u = frac(x * 2), side = min(abs(u - 0.15), abs(u - 0.85)), s = frac(y * 7), on = side < 0.03 && s > 0.14 && s < 0.86; return [h + (on ? 2.2 * sqrt(1 - (side / 0.03) ** 2) : -1.2 * bell(side, 0, 0.05)), on ? 1.75 : (0.92 + 0.1 * h) * (0.62 + 0.38 * ease(0, 0.07, min(u, 1 - u))), on ? 1.5 : 1, 0.8]; },
  ];
  const out = new Uint8Array(n * n * 4 * DRAW.length), H = new Float32Array(n * n), w = (x) => (x + n) % n;
  DRAW.forEach((draw, l) => {
    const base = n * n * 4 * l; let k = 0;
    for (let y = 0; y < n; y++) { for (let x = 0; x < n; x++) { const [h, t, g, d] = draw((x + 0.5) / n, (y + 0.5) / n), i = y * n + x; H[i] = h; k = d * n / 512; out[base + i * 4 + 2] = clamp(t * (l === 8 ? 255 : 128), 0, 255); out[base + i * 4 + 3] = clamp(g * 128, 0, 255); } }
    for (let y = 0; y < n; y++) { for (let x = 0; x < n; x++) { const i = y * n + x, a = (H[y * n + w(x + 1)] - H[y * n + w(x - 1)]) * k, b = (H[w(y + 1) * n + x] - H[w(y - 1) * n + x]) * k, m = 127 / hypot(a, b, 1); out[base + i * 4] = 128 - a * m; out[base + i * 4 + 1] = 128 - b * m; } }
  });
  return { data: out, size: n, layers: DRAW.length };
}
export { modeller, normal, level, drape, shoe, buckle, onto, pouch, ease, bell, oval, wave };
