/* A low two-seater. Sections stop at the foot of the windows. The curved
   screens have their own cut in the deck, well inside the wheel arches. */
export const hyper = {
  wide: [[-2.12, 0.84], [-1.94, 0.896], [-1.37, 0.929], [-1.02, 0.914], [-0.74, 0.869],
    [-0.45, 0.828], [0.02, 0.808], [0.56, 0.831], [0.92, 0.884], [1.24, 0.901],
    [1.61, 0.89], [1.95, 0.858], [2.12, 0.809]],
  wing: [[-2.12, 0.696], [-1.88, 0.765], [-1.42, 0.882], [-1.1, 0.876], [-0.8, 0.814],
    [-0.46, 0.734], [0.12, 0.666], [0.52, 0.695], [0.95, 0.788], [1.28, 0.817],
    [1.73, 0.668], [2.12, 0.592]],
  centre: [[-2.12, 0.706], [-1.7, 0.758], [-0.94, 0.811], [0.74, 0.721],
    [1.26, 0.672], [1.84, 0.626], [2.12, 0.594]],
  nose: { x: 2.12 }, tail: { x: -2.12 }, bumper: { reach: [2.17, 2.16] },
  arches: [{ x: -1.37, r: 0.366, top: 0.716 }, { x: 1.23, r: 0.355, top: 0.694 }],
  tyre: { r: 0.338, z: 0.73, half: 0.136 }, // mean track and tread for the snow
  house: {
    base: { x: 0.09, a: 1.05, b: 0.74, n: 3 },
    cant: { x: -0.12, a: 0.54, b: 0.565, n: 3, y: 1.12 },
    crown: { x: -0.1, y: 1.159 },
  },
  lights: { head: [2.036, 0.512, 0.574], tail: [-2.116, 0.615, 0.65] },
  doors: [{ rear: -0.46, front: 0.6, foot: 0.205, hinge: [0.6, 0.55, 0.817],
    handle: [-0.33, 0.625, 0.848], pull: [0.315, 0.57, 0.676] }],
  trims: [{ from: -0.2, to: 0.75, y: [[-0.2, 0.198], [0.75, 0.145]] }],
  lids: [[[1.16, 0.405], [1.5, 0.365], [1.86, 0.276], [1.985, 0.216]]],
  cabin: { floor: 0.145, z: -0.31, dash: { x: 0.46, y: 0.749 } },
  drive: { top: 150 / 3.6, grip: 28, pull: 10.7, brake: 14 },
};

const { sin, cos, PI, min, max, abs } = Math;
const X = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], fixed = [0, 0, 0, 0];
const mix = (a, b, t) => a + (b - a) * t;

export function buildHyper(s, glass, d, fine, door, lining, tools) {
  const { curve, steps, unit, add, sub, cross, between, lineDoor, frontSeats } = tools;
  const { rich, far } = fine, pane = glass || s;
  const { front, rear, foot, hinge, handle, seat } = door, moving = [...hinge, 4];
  const width = curve(d.wide), wing = curve(d.wing), centre = curve(d.centre);
  const many = (a, b, c) => rich ? a : far ? c : b;
  const cut = (a, b, ...counts) => steps(many(...counts), a, b);
  const grid = (points, part, out, shape = s, shade = 1) => {
    const n = points.length, m = points[0].length;
    return shape.sheet(n, m, part, (i, j) => {
      const along = sub(points[min(i + 1, n - 1)][j], points[max(0, i - 1)][j]);
      const up = sub(points[i][min(j + 1, m - 1)], points[i][max(0, j - 1)]);
      let normal = unit(cross(along, up));
      const sign = normal.reduce((v, a, k) => v + a * out[k], 0);
      if (abs(sign) < 1e-7) { normal = unit(out); }
      else if (sign < 0) { normal = normal.map(a => -a); }
      if (points[i][j][2] === 0 && abs(normal[2]) < 0.45) {
        normal = unit([normal[0], normal[1], 0]);
      }
      return [points[i][j], normal, shade];
    });
  };
  // A raised bead following a panel, with its polished edge facing out.
  function bead(path, out, w, part, h = w) {
    s.sweep(path.map((p, i) => {
      const way = sub(path[min(path.length - 1, i + 1)], path[max(0, i - 1)]);
      return { p, out, across: unit(cross(out, way)) };
    }), rich ? [[-w, 0], [0, h], [w, 0]] : [[-w, h / 2], [w, h / 2]], part);
  }
  const floor = 0.123;
  const endTurn = x => max(0, (abs(x) - (x > 0 ? 1.585 : 1.736)) / (x > 0 ? 0.535 : 0.384));
  // The three-quarter corners sweep back to the wheel openings. The bumper
  // tucks under the lamps and the diffuser turns up sooner than the splitter.
  const bow = (x, z, y) => {
    const u = endTurn(x), t = u * u * (2 - u);
    return x + t * (x > 0 ? -0.426 * z * z - 0.205 * z ** 6 - 0.115 * (y - 0.32)
      : 0.167 * z * z + 0.32 * z ** 8 + 0.39 * max(0, 0.52 - y));
  };
  const base = x => floor + (x > 0 ? 0.066 * (1 - endTurn(x)) * max(0, (x - 1.23) / 0.355)
    : 0.133 * endTurn(x));
  const belt = x => wing(x) - (0.056 + 0.028 * max(0, 1 - (x / 0.84) ** 2));
  function side(x, y) {
    const arch = d.arches[x < 0 ? 0 : 1], t = max(0, min(1, (y - floor) / (belt(x) - floor)));
    const inset = max(0, 1 - ((x + 0.05) / 0.98) ** 2) ** 2;
    const gap = Math.hypot(x - arch.x, max(0, y - arch.top + arch.r)) - arch.r;
    const flare = Math.exp(-((max(0, gap) / 0.162) ** 2));
    const duct = max(0, 1 - ((x + 0.664) / 0.27) ** 2) * sin(PI * t);
    const z = width(x) - 0.145 * duct - (1 - flare) * (1 - 0.86 * endTurn(x)) * (0.075 * (1 - t) ** 2 + 0.023 * (1 - inset)
      + 0.062 * inset * sin(PI * t) ** 2) - 0.006 * t ** 7 - 0.027 * endTurn(x) * (1 - t) ** 2;
    return [bow(x, z, y), y, z];
  }
  const section = (x, low) => {
    const h = wing(x), b = belt(x), w = width(x);
    const at = (y, z) => [bow(x, z, y), y, z];
    const row = (rich ? [0, 0.22, 0.5, 0.82, 1] : far ? [0, 1] : [0, 0.55, 1])
      .map(t => side(x, mix(low, b, t)));
    const z = row.at(-1)[2];
    if (rich) { row.push(at(mix(b, h, 0.76), z - 0.038)); }
    row.push(at(h, w - 0.119));
    return row;
  };
  const jambs = [], shoulders = [];
  function flank(xs, part, low, movingDoor = false) {
    const rows = xs.map((x, i) => section(x, low(i)));
    if (movingDoor) {
      s.axle = moving;
      if (lining && s.side === 1) {
        jambs.push([], ...rows[0].map((_, i) => rows.map(row => ({ p: row[i] }))));
      }
    }
    // Sample the same longitudinal tangent either side of every section
    // boundary, even where the arch cuts through a row at a steep angle.
    const m = rows[0].length;
    const tangents = xs.map((x, i) => {
      const a = section(x - 0.002, low(i)), b = section(x + 0.002, low(i));
      return b.map((p, j) => sub(p, a[j]));
    });
    const ids = s.sheet(rows.length, m, part, (i, j) => {
      const p = rows[i][j], along = tangents[i][j];
      const up = sub(rows[i][min(j + 1, m - 1)], rows[i][max(0, j - 1)]);
      const normal = j === m - 1 ? [-along[1], along[0], 0] : cross(along, up);
      // Less open sky in the hollow under the shoulder and at the sill.
      const n = unit(normal), waist = max(0, 1 - (xs[i] / 0.97) ** 2);
      const shade = 1 - min(0.44, max(0, -n[1]) * 0.76 + 0.22 * waist * max(0, 1 - abs(p[1] - 0.44) / 0.21));
      return [p, n, shade];
    });
    if (!movingDoor) {
      xs.forEach((x, i) => shoulders.push({ x, id: ids[i][m - 1] }));
    }
    if (!far && movingDoor) {
      for (const row of [rows[0], rows.at(-1)]) {
        bead(row.map(p => add(p, Z, 0.003)), Z, 0.004, "trim");
      }
      const grip = [-0.062, 0.062].map(dx => add(handle, X, dx));
      s.tube([add(grip[0], Z, -0.065), ...grip, add(grip[1], Z, -0.065)], 0.009, "chrome", 5);
      s.tube([[0.55, 0.692, 0.76], [0.48, 0.772, 0.877]], 0.016, "dark", 5);
      s.pad([0.466, 0.788, 0.872], [0.105, 0.034, 0.066], "body", fine.post);
      s.pad([0.37, 0.788, 0.872], [0.014, 0.028, 0.054], "steel", [8, 4]);
    }
    s.axle = fixed;
    return rows;
  }
  function wheels(arch, back) {
    const x = arch.x, r = d.tyre.r + (back ? 0.012 : 0), w = back ? 0.16 : 0.112;
    const z = back ? 0.756 : 0.698, hub = [x, r, z], n = many(30, 15, 8);
    const lathe = (part, profile, count = n, shade) => s.lathe(hub, Z, profile, count, part, shade);
    s.axle = [...hub, back ? 1 : 2];
    const lip = r - 0.071;
    lathe("rubber", far ? [[r, -w], [r, w], [lip, w]] :
      [[r - 0.02, -w], [r, -w + 0.03], [r, w - 0.028], [r - 0.013, w], [lip, w]], n, 0.78);
    if (far) { lathe("steel", [[lip, w], [0, w]]); }
    else {
      lathe("steel", [[lip - 0.006, w - 0.027], [lip, w + 0.002], [lip - 0.014, w + 0.003]]);
      lathe("dark", [[lip, w - 0.036], [0, w - 0.036]], n, 0.5);
      lathe("steel", [[lip - 0.05, w - 0.034], [0.078, w - 0.034]], n, 0.53);
      lathe("wheel", [[0.073, w - 0.03], [0.051, w - 0.004], [0, w]], rich ? 16 : 12);
      if (rich) {
        lathe("chrome", [[0.042, w], [0.037, w + 0.006], [0.034, w + 0.004]], 14);
        for (const a of steps(4, 0, PI * 1.6)) {
          s.lathe(add(hub, [0.055 * cos(a), 0.055 * sin(a), w]),
            Z, [[0.008, -0.02], [0.007, 0], [0, 0.003]], 5, "steel");
        }
      }
      for (let k = 0; k < 10; k++) {
        const point = (r, a, h) => add(hub, [r * cos(k * PI / 5 + a), r * sin(k * PI / 5 + a), w + h]);
        for (const sign of [-1, 1]) {
          const spoke = [[0.058, 0.149, -0.009], ...(rich ? [[0.144, 0.065, 0.004]] : []),
            [lip - 0.007, 0.162, 0.001]];
          grid(spoke.map(([r, a, h]) => [-1, 1].map(j => point(r, sign * a + j * 0.008 / r, h))),
            "chrome", Z);
        }
      }
      s.axle = fixed;
      s.pad(add(hub, [back ? 0.161 : -0.161, 0, w - 0.02]), [0.044, 0.107, 0.011],
        "caliper", fine.post);
    }
    s.axle = fixed;
  }
  // Each arch cuts the lower edge of the same row of sections.
  function wings() {
    for (const arch of d.arches) {
      const { x, r, top } = arch, back = x < 0, paint = back ? "roof" : "body";
      const angles = cut(PI, 0, 16, 11, 5);
      const xs = angles.map(a => x + r * cos(a));
      const lows = angles.map(a => top - r + r * sin(a));
      const rows = flank(xs, paint, i => lows[i]);
      const lip = rows.map(row => row[0]);
      for (const i of [0, xs.length - 1]) {
        const p = side(xs[i], base(xs[i]));
        if (i) { lip.push(p); } else { lip.unshift(p); }
      }
      const well = p => [p[0], p[1] - 0.018, 0.55];
      if (!far) { grid(lip.map(p => [p, well(p)]), "well", [0, -1, 0.05]); }
      grid(lip.map(p => [well(p), [p[0], floor, 0.55]]), "well", Z);
      if (!far) { bead(lip, Z, 0.011, paint, 0.006); }
      wheels(arch, back);
      const a = back ? -2.12 : x + r, b = back ? x - r : 2.12;
      flank(cut(a, b, 6, 4, 1), paint, i => base(mix(a, b, i / many(6, 4, 1))));
    }
    // The deck starts at the rear glass. Give its corner a matching station.
    flank([-1.004, ...cut(-0.96, rear, 6, 3, 1)], "roof", () => floor);
    flank(cut(front, 0.875, 2, 1, 1), "body", () => floor);
    const xs = cut(rear, front, 12, 6, 2);
    flank(xs, "body", () => foot, true);
    grid(xs.map(x => [side(x, floor), side(x, foot)]), "body", Z, s, 0.62);
    const skirt = cut(-1.004, 0.875, 15, 8, 2);
    grid(skirt.map(x => [[x, 0.092, 0.69], [x, 0.118, width(x) - 0.041], side(x, 0.155)]), "dark", Z);
  }
  const edge = x => section(x, floor).at(-1);
  // Glass follows the roof rails. The centre of the windscreen reaches much
  // farther down the bonnet than its corners.
  const frontRail = t => [mix(0.28, front, t), mix(1.047, 0.711, t) + 0.052 * sin(t * PI),
    mix(0.536, 0.74, t) + 0.03 * sin(t * PI)];
  const rearRail = t => [mix(-0.475, -0.96, t), mix(1.047, 0.798, t) + 0.051 * sin(t * PI), mix(0.54, 0.61, t)];
  const roof = (t, u) => [mix(-0.475, 0.28, t) + (0.15 * t - 0.075) * (1 - u * u),
    1.159 - 0.046 * (2 * t - 1) ** 2 - 0.066 * u ** 2.4, (0.54 - 0.004 * t) * u];
  function screen(back, t, u) {
    const p = (back ? rearRail : frontRail)(t), k = 1 - u * u;
    const x = p[0] + (back ? -0.075 * (1 - t) : 0.075 + 0.445 * t) * k;
    return [x, p[1] + (1 - t) * 0.066 * (1 - u ** 2.4) +
      (centre(x) - p[1]) * t * k + 0.024 * sin(t * PI) * k, p[2] * u];
  }
  const us = cut(0, 1, 8, 6, 2), ts = cut(0, 1, 6, 4, 2);
  function cabin() {
    grid(ts.map(t => us.map(u => roof(t, u))), "roof", Y);
    if (far) { s.axle = tools.driverHead(seat); }
    for (const back of [true, false]) {
      const rows = ts.map(t => us.map(u => screen(back, t, u)));
      grid(rows, "glass", [back ? -1 : 1, 1, 0], pane);
      if (!far) {
        bead(rows.at(-1), Y, 0.012, "dark");
        bead(rows[0], Y, 0.008, "dark", 0.002);
        bead(ts.map(back ? rearRail : frontRail), Z, back ? 0.031 : 0.021, "dark");
      }
    }
    // The trailing corner runs down to a point in the intake.
    const window = [
      [-0.84, 0.81, 0.728, 0.811, 0.728], [-0.665, 0.759, 0.737, 0.958, 0.631],
      [rear, 0.721, 0.74, 1.043, 0.551], [-0.33, 0.702, 0.746, 1.07, 0.539],
      [-0.08, 0.678, 0.744, 1.086, 0.539], [0.15, 0.682, 0.747, 1.07, 0.54],
      [0.28, 0.69, 0.744, 1.041, 0.552],
      ...ts.slice(1).map(t => {
        const [x, y, z] = frontRail(t);
        return [x, 0.69 + 0.021 * t, 0.74, y - 0.014 * (1 - t), z];
      }),
    ];
    const point = ([x, y, z, h, w], t) => [x, mix(y, h, t), mix(z, w, t) + (h - y) * 0.04 * sin(PI * t)];
    for (const aft of [true, false]) {
      const part = aft ? "roof" : "body";
      const slice = aft ? window.slice(0, 3) : window.slice(2);
      const rows = far ? slice.filter((a, i) => !i || i === slice.length - 1 || a[0] === 0.28) : slice;
      if (!aft && glass) { s.axle = pane.axle = moving; }
      grid(rows.map(a => cut(0, 1, 4, 2, 1).map(t => point(a, t))), "glass", Z, pane);
      grid(rows.map(a => [edge(a[0]), point(a, 0)]), part, Y);
      const top = rows.map(a => point(a, 1));
      if (!far) {
        bead(top, Z, 0.018, "roof", 0.012);
        bead(rows.map(a => point(a, 0)), Z, 0.012, "dark");
        bead([point(window[2], 0), point(window[2], 1)], Z, 0.012, "dark");
      }
      if (!far) { s.axle = pane.axle = fixed; }
    }
    s.axle = fixed;
    grid(ts.slice().reverse().map(rearRail).map(p => {
      const x = p[0], t = (x + 0.96) / 0.485;
      return [p, [x, mix(0.805, 1.047, t) + 0.06 * sin(PI * t), mix(0.734, 0.546, t)]];
    }), "roof", [-1, 1, 0.2]);
    grid([[edge(-0.96), rearRail(1)], [edge(-0.84), point(window[0], 0)]], "roof", Y);
  }
  function deck(back) {
    const paint = back ? "roof" : "body", tip = back ? -2.12 : 2.12;
    const start = back ? -0.96 : front;
    const rows = cut(0, 1, 12, 7, 2).map(t => {
      const x = mix(start, tip, t), e = edge(x);
      return us.map(u => {
        const a = screen(back, 1, u);
        const k = mix(a[0], tip, t), z = mix(a[2], u * e[2], t);
        const y = centre(k) + (wing(x) - centre(k)) * u ** 4;
        const path = mix(a[0], bow(tip, z, y), t);
        return [path + (e[0] - mix(start, bow(tip, e[2], y), t)) * u ** 3,
          mix(a[1], y, min(1, t * 4)), z];
      });
    });
    // The arch has more stations than the bonnet. Join the outer strip
    // in station order so the two surfaces share their actual edge.
    const ids = grid(rows.map(r => r.slice(0, -1)), paint, Y);
    const outer = shoulders.map(({ x, id }) => ({ id, t: (x - start) / (tip - start) }))
      .filter(o => o.t >= 0 && o.t <= 1).sort((a, b) => a.t - b.t);
    let a = s.vert(rows[0].at(-1), Y, paint), b = ids[0].at(-1);
    for (let i = 0, j = 1; i < outer.length || j < rows.length;) {
      if (j === rows.length || i < outer.length && outer[i].t <= j / (rows.length - 1)) {
        const id = outer[i++].id;
        s.face(a, b, id);
        a = id;
      } else {
        const id = ids[j++].at(-1);
        s.face(a, b, id);
        b = id;
      }
    }
    if (far) { return; }
    const ridge = rows.map(row => row[0]);
    if (!back) { bead(ts.map(t => roof(t, 0)), Y, 0.03, "roof", 0.011); }
    bead(ridge, Y, 0.03, paint, 0.01);
    if (!back) {
      const p = d.lids[0];
      bead(p.flatMap(([x, z], i) => i ? steps(4, 0.25, 1).map(t => {
        const [a, b] = between(p[i - 1], [x, z], t);
        return [a, centre(a) + (wing(a) - centre(a)) * (b / 0.78) ** 3 + 0.007, b];
      }) : [[x, centre(x) + 0.019, z]]), Y, 0.004, "trim");
    } else {
      const cover = (x, z, h = 0) => [x, centre(x) + 0.012 + 0.096 * z * z + h, z];
      grid(cut(-1.88, -1, 8, 4).map(x => [cover(x, 0.057), cover(x, 0.436)]), "well", Y);
      for (const x of cut(-1.83, -1.065, 8, 6)) {
        grid([0.065, 0.38].map(z => [cover(x, z, 0.026), cover(x + 0.051, z, 0.007)]), "steel", Y, s, 0.5);
      }
      bead(cut(-1.93, -1, 9, 5).map(x => cover(x, 0.437)), Y, 0.019, "roof");
    }
  }
  // Scoop behind the door. The lip stands proud of the wing before it
  // turns under the air duct and continues forward on the sill.
  function intake() {
    const rail = [[0.595, 0.72, 0.748], [0.43, 0.936, 0.674], [0.245, 1.06, 0.563],
      [-0.072, 1.106, 0.542], [-0.39, 1.083, 0.568], [-0.628, 1.005, 0.665],
      [-0.794, 0.881, 0.807], [-0.895, 0.713, 0.903], [-0.896, 0.53, 0.914],
      [-0.81, 0.365, 0.904], [-0.64, 0.262, 0.867], [-0.457, 0.222, 0.837],
      [-0.2, 0.198, 0.81], [0.36, 0.168, 0.823], [0.8, 0.142, 0.88]];
    const sample = path => {
      const f = [0, 1, 2].map(k => curve(path.map((p, i) => [i, p[k]])));
      return cut(0, path.length - 1, 40, 18, 6).map(t => f.map(g => g(t)));
    };
    const inner = [...rail.slice(0, 4), [-0.39, 1.062, 0.539], [-0.62, 0.96, 0.61],
      [-0.756, 0.816, 0.723], [rear, 0.718, 0.753], [rear, 0.56, 0.8],
      [rear, 0.412, 0.775], [rear, 0.285, 0.775], [rear, 0.216, 0.774],
      [-0.2, 0.198, 0.758], [0.36, 0.168, 0.76], [0.8, 0.142, 0.855]];
    const rim = sample(rail), cutout = sample(inner);
    const shell = rim.map((p, i) => {
      const q = cutout[i], mid = between(q, p, 0.57);
      mid[2] -= 0.21 * abs(q[0] - p[0]);
      return far ? [q, p] : [q, mid, p];
    });
    grid(shell, "well", Z);
    grid(rim.map(p => [p, add(p, Z, -0.084)]), "roof", [0, 1, 0.1]);
    if (!far) {
      const sail = rim.slice(Math.floor(rim.length * 0.31), Math.ceil(rim.length * 0.57));
      grid(sail.map(p => [p, rearRail(min(1, max(0, (-0.475 - p[0]) / 0.485)))]), "roof", [0, 1, 0.45]);
      const frames = rim.map((p, i) => {
        const dir = unit(sub(rim[min(rim.length - 1, i + 1)], rim[max(0, i - 1)]));
        const across = unit(cross(Z, dir));
        return { p, across, out: cross(dir, across) };
      });
      const section = [[-0.029, -0.004], [-0.026, 0.01], [0, 0.014], [0.026, 0.01], [0.029, -0.004]];
      s.sweep(frames, rich ? section : section.filter((_, i) => i !== 2), "chrome",
        { closed: true, size: t => 1 - 0.59 * max(0, (t - 0.76) / 0.24) });
      for (const y of [0.394, 0.482, 0.57]) {
        grid([[-0.828, 0.868], [-0.702, 0.821], [-0.477, 0.808]].map(([x, z]) =>
          [[x, y, z], [x, y + 0.018, z + 0.014], [x, y + 0.028, z - 0.013]]), "steel", [0, 1, 1], s, 0.45);
      }
    }
  }
  function end(back) {
    const x = back ? -2.12 : 2.12, out = [back ? -1 : 1, 0, 0], part = back ? "roof" : "body";
    const at = (y, z, h = 0) => [bow(x, z, y) + h * out[0], y, z];
    const cols = cut(0, 1, 12, 7, 3);
    const outside = section(x, base(x));
    const corner = t => back ? 0.92 + 0.08 * t : t;
    grid((back ? [0, 0.5, 1] : cols).map(t => {
      t = corner(t);
      return outside.map(([, y, z], i) => {
        const k = i / (outside.length - 1);
        const high = mix(centre(x), wing(x) - 0.006, t ** 3);
        const h = mix(base(x), high, 1 - (1 - k) ** 1.6);
        return at(mix(h, y, t ** 5), z * t);
      });
    }), part, out);
    const band = (rows, paint, h) => grid(rows.map(([z, lo, hi]) =>
      [at(lo, z, h), at(hi, z, h)]), paint, out);
    const strip = (a, b, lo, hi, paint, h) =>
      band(cut(a, b, 9, 5, 2).map(z => [z, lo, hi]), paint, h);
    if (!far) {
      const a = back ? -1.736 : 1.585;
      grid(cut(x, a, 6, 3).map(u => {
        const p = side(u, base(u));
        return [add(p, Z, 0.014), add(add(p, Z, 0.02), Y, -0.026), add(add(p, Z, -0.06), Y, -0.016)];
      }), "dark", Z);
    }
    if (back) {
      const rim = cut(0, 1, 10, 5, 2);
      const hollow = (y, z) => at(y, z, -0.036);
      grid(rim.map(t => [hollow(0.27, 0.76 * t), hollow(0.614, 0.79 * t)]), "mesh", out);
      strip(0, 0.818, 0.607, 0.636, "tail", 0.046);
      grid(rim.map(t => [at(0.636, 0.821 * t, 0.045), at(0.669, 0.817 * t, 0.035),
        at(0.705, 0.715 * t, -0.012), at(0.69, 0.718 * t, -0.061)]), "roof", [-1, 1, 0]);
      if (!far) {
        grid(rim.map(t => [hollow(0.613, 0.79 * t), at(0.607, 0.814 * t, 0.047)]), "dark", [0, -1, 0]);
        grid([0.27, 0.389, 0.545, 0.615].map(y => [hollow(y, 0.72), at(y, 0.775, 0.025),
          at(y, 0.818, 0)]), "roof", [-1, 0, -0.4]);
      }
      grid(rim.map(t => [at(0.31, t * 0.78, -0.046), at(0.287, t * 0.788, 0.022),
        at(0.239, t * 0.736, 0.028), at(0.144, t * 0.73, 0.016)]), "dark", out);
      if (far) { return; }
      grid([0.27, 0.45, 0.665, 0.764].map(z => [at(0.291, z, 0.02), at(0.142, z, 0.018),
        [-1.736, floor - 0.02, z + 0.11]]), "dark", out);
      grid([[at(0.285, 0.79, 0.013), at(0.142, 0.74, 0.018)],
        [side(x, base(x)), at(0.141, 0.733, 0.018)],
        [side(-1.736, floor), [-1.736, floor - 0.02, 0.87]]], "dark", Z);
      for (const z of [0.33, 0.5, 0.66]) {
        grid([0, 0.014].map(a => [at(0.127, z + a, -0.065), at(0.142, z + a, 0.034),
          at(0.297, z + a, 0.023)]), "steel", out);
      }
      grid([[at(0.144, 0.744, 0.024), at(0.305, 0.78, 0.02)],
        [[-1.757, 0.101, 0.893], [-1.776, 0.275, 0.854]]], "dark", Z);
      const pipe = [[0, 0.187], [0.168, 0.187], [0.223, 0.282], [0.2, 0.308], [0, 0.308]];
      grid(pipe.map(([z, y]) => [at(0.24, 0, 0.053), at(y, z, 0.053)]), "well", out);
      grid(pipe.map(([z, y]) => [at(y, z, 0.062), at(y, z, -0.055)]), "dark", Z);
      bead(pipe.map(([z, y]) => at(y, z, 0.061)), out, 0.012, "chrome", 0.009);
      strip(0, 0.196, 0.239, 0.252, "steel", 0.064);
      return;
    }
    strip(0, 0.782, 0.097, 0.13, "dark", 0.026);
    grid(cols.map(t => [at(0.13, t * 0.782, 0.026), at(0.13, t * 0.782, -0.108)]), "dark", Y);
    const horse = [[0.159, 0.142], [0.204, 0.36], ...cut(0, PI / 2, 12, 7, 3)
      .map(a => [0.204 * cos(a), 0.394 + 0.192 * sin(a)])];
    grid([[0, 0.142], ...horse].map(([z, y]) => [at(0.333, 0, 0.017), at(y, z, 0.017)]), "mesh", X);
    bead(horse.map(([z, y]) => at(y, z, 0.034)), X, 0.015, "chrome", 0.012);
    if (far) { return; }
    grid(horse.map(([z, y]) => [at(y, z, 0.034), at(y, z, -0.012)]), "dark", X);
    const mouth = [[0.218, 0.154, 0.174], [0.291, 0.156, 0.365], [0.485, 0.172, 0.396],
      [0.691, 0.185, 0.44], [0.767, 0.249, 0.546], [0.797, 0.493, 0.562]];
    band(mouth, "mesh", 0.014);
    const slot = [[0.314, 0.495, 0.517], [0.374, 0.452, 0.542], [0.53, 0.455, 0.554],
      [0.682, 0.467, 0.564], [0.795, 0.482, 0.566]];
    band(slot, "well", 0.018);
    bead(mouth.map(([z, y]) => at(y, z, 0.021)), X, 0.013, "body", 0.004);
    for (const h of [0.228, 0.312]) {
      bead(cut(0.274, 0.746, 7, 4).map(z => at(h + 0.06 * (z - 0.46), z, 0.024)), X, 0.01, "dark");
    }
    for (let i = 0; i < 4; i++) {
      const z = 0.412 + 0.095 * i, h = 0.5 + 0.007 * i;
      band([z - 0.032, z + 0.032].map(a => [a, h - 0.029, h + 0.029]), "lens", 0.028);
      if (rich) {
        bead([at(h + 0.034, z - 0.037, 0.03), at(h + 0.034, z + 0.037, 0.03)], X, 0.004, "chrome");
      }
    }
    strip(0.75, 0.769, 0.491, 0.537, "amber", 0.026);
    grid([0, 0.216].map(z => [[2.172, 0.146, z], [2.172, 0.205, z]]), "trim", X);
    grid([0, 0.195].map(z => [[2.176, 0.15, z], [2.176, 0.201, z]]), "plate", X);
  }
  s.both(() => {
    pane.side = s.side;
    shoulders.length = 0;
    wings();
    cabin();
    deck(false);
    deck(true);
    intake();
    end(false);
    end(true);
  });
  if (far) { return; }
  if (lining) { lineDoor(lining, d, door, jambs, 0, jambs[1].length - 1); }
  const { dash } = d.cabin;
  grid([[-0.96, 0.796], [-0.96, 0.141], [0.948, 0.141], [0.948, 0.66], [dash.x, 0.7]]
    .map(([x, y]) => [-0.736, 0.736].map(z => [x, y, z])), "dark", [0.2, 1, 0], s, 0.4);
  s.pad([0.544, 0.649, 0], [0.154, 0.077, 0.664], "trim", fine.pad);
  s.pad([0, 0.34, 0], [0.55, 0.185, 0.074], "seat", fine.pad);
  if (rich) {
    const dial = [0.392, 0.716, seat.z], axis = unit([-1, 0.3, 0]);
    s.lathe(dial, axis, [[0.098, -0.067], [0.094, 0], [0, 0]], 24, "dark");
    s.lathe(dial, axis, [[0.092, 0], [0.088, 0.003]], 24, "steel");
    const tick = (a, r) => add(dial, [0.3 * cos(a) * r - 0.006, cos(a) * r, sin(a) * r]);
    for (const a of steps(12, -2.24, 2.24)) {
      s.tube([tick(a, 0.067), tick(a, 0.079)], 0.0025, "chrome", 3);
    }
    s.tube([tick(0, 0), tick(-1.36, 0.065)], 0.003, "tail", 4);
  }
  s.both(() => {
    if (rich) {
      s.axle = moving;
      grid([[rear, 0.706], [0, 0.668], [front, 0.686]]
        .map(([x, y]) => [[x, foot, 0.692], [x, y, 0.717]]), "dark", [0, 0, -1]);
      s.axle = fixed;
    }
    s.pad([-0.456, 0.743, -seat.z], [0.064, 0.112, 0.105], "seat", fine.post, { lean: 0.37 });
    bead([[-0.54, 1.095, 0.03], [-0.7, 0.961, 0.048], [-0.76, 0.812, 0.056],
      [-0.693, 0.64, 0.063], [-0.51, 0.542, 0.073], [0.25, 0.52, 0.073],
      [0.419, 0.702, 0.066]], Z, 0.015, "chrome");
  });
  frontSeats(s, seat, fine, lining, true);
}
