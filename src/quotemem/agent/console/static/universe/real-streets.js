/* Survey in pack metres, then give the district site-local metres. The coarse
   grid finds candidates. Only the actual walking grid can admit a car.
   A place whose streets are known gets the network of its roads (real-roads.js),
   any other one lanes that go round on its longest straight stretches. */
import { finish } from "./real-grow.js";
import { curve, networkSteps, pairHillGates, roadwaySteps, wayBays, wayLaneSteps } from "./real-roads.js";

const CELL = 2;
const BEND = 4.6;
const STEP = 1.5;
const BESIDE = 8; // m from a way out of the district (real-way.js) nobody else drives

// Leave both ends of every kerb for turning and crossing.
export function kerbSlots(length, random, park) {
  for (let s = 7.5; s < length - 7.5; s += 5.4 + random() * 0.8) {
    if (random() >= 0.38) { park(s); }
  }
}

export function survey(plan, home, clear, lane) {
  return finish(surveySteps(plan, home, clear, lane));
}

export function* surveySteps(plan, home, clear, lane) {
  const { grid: g, turn } = plan;
  const [x0, z0, x1, z1] = plan.limits ||
    [g.x0, g.z0, g.x0 + g.cell * g.nx, g.z0 + g.cell * g.nz];
  const w = Math.ceil((x1 - x0) / CELL), h = Math.ceil((z1 - z0) / CELL);
  const c = Math.cos(turn), s = Math.sin(turn);
  const point = (x, z) => ({ x: x * c + z * s + plan.x, z: z * c - x * s + plan.z });
  const key = (x, z) => Math.floor((z - z0) / CELL) * w + Math.floor((x - x0) / CELL);
  const centre = k => [x0 + (k % w + 0.5) * CELL, z0 + (Math.floor(k / w) + 0.5) * CELL];
  const open = new Uint8Array(w * h), road = new Uint8Array(w * h);
  const depth = new Uint8Array(w * h);
  // The colours of a photograph do not tell a street from a walk under trees.
  const streets = plan.streets && (yield* roadwaySteps(plan.streets, x0, z0, CELL, w, h));
  yield;
  let start = -1, best = Infinity;
  for (let k = w + 1; k < open.length - w; k++) {
    if (k % 128 === 0) { yield; }
    if (k % w === 0 || k % w === w - 1) { continue; }
    const [x, z] = centre(k);
    const index = Math.floor((z - g.z0) / g.cell) * g.nx + Math.floor((x - g.x0) / g.cell);
    const kind = (g.kinds || g.surface)?.[index] || 0;
    if (kind > 1) { continue; }
    const p = point(x, z);
    if (!clear(p.x, p.z, 0.55)) { continue; }
    const d = (p.x - home.x) ** 2 + (p.z - home.z) ** 2;
    if (d < best) { best = d; start = k; }
    open[k] = 1;
    road[k] = streets ? streets[k] : kind;
  }
  const queue = [];
  if (start >= 0) { queue.push(start); open[start] = 2; }
  for (let i = 0; i < queue.length; i++) {
    if (i % 128 === 0) { yield; }
    const k = queue[i];
    const [x, z] = centre(k);
    for (const n of [k - w, k - 1, k + w, k + 1]) {
      if (open[n] !== 1) { continue; }
      const [u, v] = centre(n);
      const p = point((x + u) / 2, (z + v) / 2);
      if (clear(p.x, p.z, 0.55)) { open[n] = 2; queue.push(n); }
    }
  }

  function distanceToEdge(inside) {
    for (let k = w; k < open.length - w; k++) {
      depth[k] = inside(k) ? Math.min(30, depth[k - 1] + 1, depth[k - w] + 1) : 0;
    }
    for (let k = open.length - w - 1; k >= w; k--) {
      depth[k] = Math.min(depth[k], depth[k + 1] + 1, depth[k + w] + 1);
    }
  }
  yield;
  distanceToEdge(k => open[k] === 2);
  const marked = queue.reduce((n, k) => n + (depth[k] >= 3 && road[k] ? 1 : 0), 0) > 20;
  if (!marked) {
    // Only walls joined to the perimeter count. A statue or a group of people
    // in the middle of the square must not create a street around itself.
    const outside = new Uint8Array(open.length), edge = [0];
    outside[0] = 1;
    for (let i = 0; i < edge.length; i++) {
      const k = edge[i];
      for (const n of [k - w, k - 1, k + w, k + 1]) {
        if (outside[n] === 0 && open[n] !== 2) { outside[n] = 1; edge.push(n); }
      }
    }
    distanceToEdge(k => !outside[k]);
  }
  const eligible = (x, z) => {
    if (x < x0 || z < z0 || x >= x1 || z >= z1) { return false; }
    const k = key(x, z);
    return open[k] === 2 && depth[k] >= 3 && (marked ? road[k] && road[k - 2] && road[k + 2]
      && road[k - 2 * w] && road[k + 2 * w] : depth[k] <= 6);
  };
  const candidates = [];
  const extent = Math.hypot(x1 - x0, z1 - z0) / 2;
  for (let i = 0; i < 24; i++) {
    const dx = Math.cos(Math.PI * i / 24), dz = Math.sin(Math.PI * i / 24);
    for (let v = -extent, row = 0; v <= extent; v += 2.5, row++) {
      if (row % 32 === 0) { yield; }
      const x = (x1 + x0) / 2 - dz * v, z = (z1 + z0) / 2 + dx * v;
      let length = 0;
      for (let u = -extent; u <= extent + STEP; u += STEP) {
        if (eligible(x + dx * u, z + dz * u)) { length += STEP; continue; }
        if (length >= 25) {
          candidates.push({ x: x + dx * (u - length), z: z + dz * (u - length),
            dx, dz, length: length - STEP });
        }
        length = 0;
      }
    }
  }
  // The street map includes the pavements along the facades in the asphalt.
  // Reserve those and the open square for walking. Also keep the gap between
  // two lanes free on a shared surface without a painted kerb.
  const paving = new Uint8Array(w * h);
  for (const k of queue) { paving[k] = !marked || !road[k] || depth[k] === 1 ? 1 : 0; }
  const inBox = (x, z) => {
    const u = (x - plan.x) * c - (z - plan.z) * s;
    const v = (x - plan.x) * s + (z - plan.z) * c;
    return u >= x0 && u < x1 && v >= z0 && v < z1;
  };
  const pavement = (x, z) => {
    const u = (x - plan.x) * c - (z - plan.z) * s;
    const v = (x - plan.x) * s + (z - plan.z) * c;
    return u >= x0 && u < x1 && v >= z0 && v < z1 && paving[key(u, v)] === 1;
  };
  const routes = [], kerbs = [], crossings = [], used = new Uint8Array(w * h);
  let bays = null, mouths = [];
  const net = streets && (yield* networkSteps({ box: [x0, z0, x1, z1], streets: plan.streets,
    clear(x, z, r) { const p = point(x, z); return clear(p.x, p.z, r); },
    seen: (x, z) => Boolean(plan.ways) && plan.ways.distance(x, z) > -BESIDE }));
  if (net && net.lanes.length) { yield* join(net); }
  // The lanes of the network, the crossings over all of them, and the places to park beside them.
  function* join(net) {
    for (const { points, rank, away, open } of net.lanes) {
      yield;
      routes.push(curve({ rank, away, open, points: points.map(([x, z]) => { const p = point(x, z); return [p.x, p.z]; }) }));
      for (const [x, z] of points) {
        for (const [u, v] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
          if (x + u > x0 && x + u < x1 && z + v > z0 && z + v < z1) { paving[key(x + u, z + v)] = 0; }
        }
      }
    }
    if (plan.ways) {
      const hills = yield* wayLaneSteps(plan.ways, [x0, z0, x1, z1], net.lanes, (x, z, r) => {
        const p = point(x, z);
        return clear(p.x, p.z, r);
      });
      for (let i = 0; i < hills.length; i++) {
        yield;
        const h = hills[i];
        routes.push(curve({ ...h, points: h.points.map(([x, z]) => { const p = point(x, z); return [p.x, p.z]; }) }));
      }
      for (let i = routes.length - hills.length; i + 1 < routes.length; i += 2) {
        yield;
        pairHillGates(routes[i], routes[i + 1]);
      }
    }
    for (const path of routes) {
      if (path.rank || path.hill) { continue; }
      for (let m = 9; m < path.length - 9; m += 6) {
        if ((m - 9) % 48 === 0) { yield; }
        const p = path.at(m), rx = Math.sin(p.yaw), rz = Math.cos(p.yaw);
        if (path.away(m) || Math.cos(path.at(m - 7).yaw - path.at(m + 7).yaw) < 0.96) { continue; }
        const ends = [[1, 9], [-1, 30]].map(([side, most]) => {
          for (let v = 1.8; v < most; v += 0.4) {
            const x = p.x + side * v * rx, z = p.z + side * v * rz;
            if (!clear(x, z, 0.4)) { return null; }
            if (pavement(x, z)) { return [x, z]; }
          }
          return null;
        });
        if (!ends[0] || !ends[1]) { continue; }
        const middle = ([a, b]) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], [mx, mz] = middle(ends);
        if (crossings.some(c => { const [x, z] = middle(c); return Math.hypot(x - mx, z - mz) < 42; })) { continue; }
        crossings.push(ends);
      }
    }
    const over = (p, [[ax, az], [bx, bz]]) => {
      const dx = bx - ax, dz = bz - az, k = Math.max(0, Math.min(1, ((p.x - ax) * dx + (p.z - az) * dz) / (dx * dx + dz * dz)));
      return Math.hypot(ax + k * dx - p.x, az + k * dz - p.z) < 4;
    };
    bays = net.bays.map(({ x, z, yaw }) => ({ ...point(x, z), yaw: yaw + turn })).filter(p => !crossings.some(c => over(p, c)));
    if (plan.ways) {
      const hillRoutes = routes.filter(r => r.hill);
      bays.push(...wayBays(plan.ways, [x0, z0, x1, z1], hillRoutes, clear, point, turn));
    }
    mouths = net.mouths.map(({ x, z, nx, nz, half }) => ({ x, z, nx, nz, half }));
  }
  function* fit({ x, z, dx, dz, length }) {
    const at = (u, v) => point(x + dx * u - dz * v, z + dz * u + dx * v);
    const index = u => key(x + dx * u, z + dz * u);
    let from = 0, to = length;
    while (from < to && used[index(from)]) { from += STEP; }
    while (to > from && used[index(to)]) { to -= STEP; }
    if (to - from < 21) { return; }
    for (let u = from; u <= to; u += STEP) { if (used[index(u)]) { return; } }
    // A row of trees can leave room for a turn just short of the end.
    function bend(u, sign) {
      for (let i = 0; i <= 24; i++) {
        const t = Math.PI * i / 24, c = Math.cos(t), s = Math.sin(t);
        for (const d of [-1.7, 0, 1.7]) {
          const p = at(u + sign * (BEND * s + d * c), BEND * c - d * s);
          if (!clear(p.x, p.z, 1.25)) { return false; }
        }
      }
      return true;
    }
    while (to - from >= 21 && !bend(from, -1)) { yield; from += STEP; }
    while (to - from >= 21 && !bend(to, 1)) { yield; to -= STEP; }
    if (to - from < 21) { return; }
    const a = at(from, 0), b = at(to, 0);
    const path = lane([[a.x, a.z], [b.x, b.z]], BEND);
    for (let m = 0; m < path.length; m += 0.8) {
      const p = path.at(m);
      if (!clear(p.x, p.z, 1.3)) { return; }
    }
    if (!bays) { routes.push(path); }
    for (let u = from; u <= to; u += STEP) {
      const k = index(u);
      for (let j = -7; j <= 7; j++) {
        for (let i = -7; i <= 7; i++) {
          const d = i * i + j * j, n = k + i + j * w;
          if (d <= 49) { used[n] = 1; }
          if (d <= 6 && !bays) { paving[n] = 0; }
        }
      }
    }
    // A crossing must reach a pavement on both sides, past the parked cars.
    for (const u of bays ? [] : [from + 4, to - 4]) {
      const ends = [];
      for (const side of [-1, 1]) {
        for (let v = BEND + 2.85; v <= 15; v += 0.4) {
          const p = at(u, side * v);
          if (!clear(p.x, p.z, 0.4)) { break; }
          if (pavement(p.x, p.z)) { ends.push([p.x, p.z]); break; }
        }
      }
      if (ends.length === 2) { crossings.push(ends); }
    }
    for (const side of [-1, 1]) {
      const yaw = Math.atan2(a.z - b.z, b.x - a.x) + (side < 0 ? Math.PI : 0);
      kerbs.push({ length: to - from, yaw, at: u => at(from + u, side * (BEND + 2.85)) });
    }
  }
  yield;
  candidates.sort((a, b) => b.length - a.length);
  for (const candidate of candidates) { yield; yield* fit(candidate); }
  yield;
  const ground = queue.filter(k => paving[k]).map(k => point(...centre(k)));
  return { routes, kerbs, crossings, ground, area: CELL ** 2, pavement, inBox, bays, mouths };
}
