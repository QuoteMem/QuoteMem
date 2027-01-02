/* A displaced car needs a reachable stretch of lane, including room to
   drive on from it. Search in position and heading, a little each frame. */
const { abs, cos, sin, hypot, PI } = Math;
const turn = a => Math.atan2(sin(a), cos(a));
const gap = (p, q) => hypot(p.x - q.x, p.z - q.z);
const travel = (p, q) => Math.max(gap(p, q), 1.6 * abs(turn(p.yaw - q.yaw)));

export function toward(a, b, metres) {
  const t = Math.min(1, metres / (travel(a, b) || 1e-9));
  return { x: a.x + t * (b.x - a.x), z: a.z + t * (b.z - a.z),
    yaw: a.yaw + t * turn(b.yaw - a.yaw), done: t === 1 };
}

// A separating axis has to keep both ends of the step on the same
// side, with room for the arc the corners trace between them.
export function clearance(a, b, from = a, other = b) {
  const arc = (o, p) => hypot(o.w, o.d) * (1 - abs(cos((o.yaw - p.yaw) / 2)));
  const pad = arc(a, from) + arc(b, other);
  let best = -Infinity;
  for (const yaw of [a.yaw, b.yaw, a.yaw + PI / 2, b.yaw + PI / 2]) {
    const c = cos(yaw), s = sin(yaw);
    const extent = o => o.w * abs(cos(o.yaw - yaw)) + o.d * abs(sin(o.yaw - yaw));
    const projection = (p, q) => (p.x - q.x) * c - (p.z - q.z) * s;
    const x = projection(a, b), y = projection(from, other);
    const w = extent(a) + extent(b), v = extent(from) + extent(other);
    best = Math.max(best, Math.min(x - w, y - v), Math.min(-x - w, -y - v));
  }
  return best - pad;
}

export function* merge(car, lanes, free, attempt) {
  const way = yield* approach(car, car.path, free, attempt);
  if (way) { return way; }
  // A median may have put the car on a different carriageway.
  for (const path of lanes) {
    if (path === car.path || gap(path, car) > path.wide + 14) { continue; }
    yield;
    const other = yield* approach(car, path, free, attempt);
    if (other) { return other; }
  }
}

function* approach(car, path, free, attempt) {
  const at = {};
  path.beside(car.x, car.z, at, path === car.path ? Infinity : 14);
  if (!Number.isFinite(at.s)) { return; }
  const origin = { x: car.x, z: car.z, yaw: car.yaw };
  const goals = [];
  function connects(a, b) {
    const length = travel(a, b);
    let prev = a;
    for (let m = 0.45; ; m += 0.45) {
      const p = m >= length ? b : toward(a, b, m);
      if (!free(prev, p)) { return false; }
      if (p === b) { return true; }
      prev = p;
    }
  }
  for (const delta of [4, 2, 0, 6, -2, 8, -4, 10, -6, 12, -8, 14, -10, -12, -14]) {
    const s = at.s + delta;
    if ((path.open && (s < 0 || s + 4 > path.length)) || path.away?.(s)) { continue; }
    const p = path.at(s);
    if (gap(origin, p) > 24) { continue; }
    yield;
    if (!free(p, p) || !connects(p, path.at(s + 3.2))) { continue; }
    p.s = s;
    p.path = path;
    if (connects(origin, p)) { return [p]; }
    goals.push(p);
  }
  if (!goals.length) { return; }

  const centre = path.at(at.s);

  // Grow two trees of clear manoeuvres (RRT-Connect). Searching from
  // the lane as well finds the far end of a narrow gap between cars.
  let seed = 907 + attempt;
  const random = () => (seed = Math.imul(seed, 1664525) + 1013904223 >>> 0) / 4294967296;
  function extend(tree, target) {
    let nearest, left = Infinity;
    for (const node of tree) {
      const d = travel(node.p, target);
      if (d < left) { left = d; nearest = node; }
    }
    let prev = nearest;
    for (let m = 0.45; ; m += 0.45) {
      const p = m >= left ? target : toward(nearest.p, target, m);
      if (!free(prev.p, p)) {
        if (prev !== nearest) { return prev; }
        const step = toward(nearest.p, target, 0.12);
        if (left < 0.12 || !free(nearest.p, step)) { return null; }
        tree.push({ p: step, prev });
        return tree.at(-1);
      }
      prev = { p, prev };
      tree.push(prev);
      if (p === target) { return prev; }
    }
  }
  const start = [{ p: origin }], end = goals.map(p => ({ p }));
  for (let i = 0; i < 1200; i++) {
    yield;
    const out = i % 2 === 0;
    const angle = random() * PI * 2, r = random() * (14 + gap(origin, centre) / 2);
    const sample = { x: (centre.x + origin.x) / 2 + r * cos(angle),
      z: (centre.z + origin.z) / 2 + r * sin(angle), yaw: random() * PI * 2 };
    // Alternate broad exploration with short moves out of a tight spot.
    if (i % 4 === 0) {
      const p = start[Math.floor(random() * start.length)].p;
      sample.x = p.x + cos(angle);
      sample.z = p.z + sin(angle);
      sample.yaw = p.yaw + random() - 0.5;
      if (i % 8 === 0) { sample.yaw = p.yaw; }
    }
    const a = extend(out ? start : end, sample);
    if (!a) { continue; }
    const b = extend(out ? end : start, a.p);
    if (b?.p !== a.p) { continue; }
    const way = [];
    for (let n = out ? a : b; n; n = n.prev) { way.unshift(n.p); }
    for (let n = (out ? b : a).prev; n; n = n.prev) { way.push(n.p); }
    // Smooth out the temporary turns used to explore the free space.
    const result = [];
    for (let j = 0; j < way.length - 1; ) {
      let k = way.length - 1;
      while (k > j + 1 && !connects(way[j], way[k])) { k--; yield; }
      result.push(way[k]);
      j = k;
      yield;
    }
    return result;
  }
}
