/* A street in site metres. Index the drawn triangles once, before the camera sorts instances.
   The floor and standing surfaces use the same index but have different jobs. */
import * as THREE from "./three.js";

const { abs, min, max, floor, cos, sin, hypot } = Math;
const TILE = 2, STRIDE = 65536, PAGE = 8192;
export const STEP = 0.19;
export const HEAD = 1.82;
export const STREET_VIEW = 12;
const key = (x, z) => floor(x / TILE) + STRIDE * floor(z / TILE);

// A post passing the shoulder enters the outer cone gradually. A face
// on the axis still stops the lens, even right beside the walker.
export function sightLimit(length, along, gap) {
  if (along <= 0) { return length; }
  const near = Math.max(0, along - 0.18 + 3.5 * gap);
  const weight = gap > 0 ? min(1, along / min(1.8, 5 * gap)) : 1;
  return length + (near - length) * weight;
}

export function steep(p, q, r) {
  const x = q.x - p.x, y = q.y - p.y, z = q.z - p.z;
  const u = r.x - p.x, v = r.y - p.y, w = r.z - p.z;
  return (y * w - z * v) ** 2 + (x * v - y * u) ** 2 > (z * u - x * w) ** 2;
}

// Clip in 3D before looking down. An edge-on wall can project to a single line.
const a = new Float64Array(18), b = new Float64Array(18);
function clip(src, n, dst, y, side) {
  let k = 0;
  for (let i = 0, j = n - 3; i < n; j = i, i += 3) {
    const p = src[j + 1] - y, q = src[i + 1] - y;
    if ((p * side > 0) !== (q * side > 0)) {
      const t = p / (p - q);
      dst[k++] = src[j] + t * (src[i] - src[j]);
      dst[k++] = y;
      dst[k++] = src[j + 2] + t * (src[i + 2] - src[j + 2]);
    }
    if (q * side > 0) {
      dst[k++] = src[i]; dst[k++] = src[i + 1]; dst[k++] = src[i + 2];
    }
  }
  return k;
}

function nearEdge(x, z, u, v, dx, dz, rr) {
  x -= u; z -= v;
  const t = max(0, min(1, (x * dx + z * dz) / (dx * dx + dz * dz || 1)));
  return (x - t * dx) ** 2 + (z - t * dz) ** 2 < rr;
}

// A moving circle sweeps a capsule. Check edge crossings, both pairs of ends and containment.
function capsule(n, x, z, u, v, rr) {
  const dx = u - x, dz = v - z;
  let left = false, right = false;
  for (let i = 0, j = n - 3; i < n; j = i, i += 3) {
    const px = a[j], pz = a[j + 2], ex = a[i] - px, ez = a[i + 2] - pz;
    const side = ex * (z - pz) - ez * (x - px);
    if (side > 0) { left = true; }
    if (side < 0) { right = true; }
    if (nearEdge(x, z, px, pz, ex, ez, rr)) { return true; }
    if (dx || dz) {
      if (nearEdge(u, v, px, pz, ex, ez, rr) || nearEdge(px, pz, x, z, dx, dz, rr)) {
        return true;
      }
      const cross = dx * (pz - z) - dz * (px - x);
      const turn = dx * ez - dz * ex;
      if (cross * (cross + turn) < 0 && side * (side - turn) < 0) { return true; }
    }
  }
  return left !== right;
}

// The convex hull of both bumper poses, plus the maximum arc between their corners.
function chassis(car, x, z, yaw) {
  const points = [];
  function corners(x, z, yaw) {
    const c = cos(yaw), s = sin(yaw);
    for (const l of [-car.w, car.w]) {
      for (const w of [-car.d, car.d]) {
        points.push({ x: x + l * c + w * s, z: z - l * s + w * c });
      }
    }
  }
  corners(car.x, car.z, car.yaw);
  corners(x, z, yaw);
  points.sort((p, q) => p.x - q.x || p.z - q.z);
  const hull = [];
  function half() {
    const start = hull.length;
    for (const p of points) {
      while (hull.length >= start + 2) {
        const q = hull.at(-1), r = hull.at(-2);
        if ((q.x - r.x) * (p.z - q.z) > (q.z - r.z) * (p.x - q.x)) { break; }
        hull.pop();
      }
      hull.push(p);
    }
    hull.pop();
  }
  half(); points.reverse(); half();
  const pad = hypot(car.w, car.d) * (1 - abs(cos((yaw - car.yaw) / 2)));
  // On a separating axis the projections do not touch.
  function apart(n, dx, dz) {
    let lo = Infinity, hi = -Infinity, low = Infinity, high = -Infinity;
    for (const p of hull) {
      const s = p.x * dx + p.z * dz;
      lo = min(lo, s); hi = max(hi, s);
    }
    for (let i = 0; i < n; i += 3) {
      const s = a[i] * dx + a[i + 2] * dz;
      low = min(low, s); high = max(high, s);
    }
    return max(low - hi, lo - high) > (pad ? pad * hypot(dx, dz) : 0);
  }
  return n => {
    let prev = hull.at(-1);
    for (const p of hull) {
      if (apart(n, p.z - prev.z, prev.x - p.x)) { return false; }
      prev = p;
    }
    for (let i = 0, j = n - 3; i < n; j = i, i += 3) {
      if (apart(n, a[i + 2] - a[j + 2], a[j] - a[i])) { return false; }
    }
    return true;
  };
}

export function surfaces() {
  const cells = new Map(), pages = [];
  let count = 0;
  function add(p, q, r, touched) {
    const i0 = floor(min(p.x, q.x, r.x) / TILE), i1 = floor(max(p.x, q.x, r.x) / TILE);
    const j0 = floor(min(p.z, q.z, r.z) / TILE), j1 = floor(max(p.z, q.z, r.z) / TILE);
    if (count % PAGE === 0) { pages.push(new Float32Array(PAGE * 9)); }
    const f = pages[pages.length - 1], i = count % PAGE * 9;
    f[i] = p.x; f[i + 1] = p.y; f[i + 2] = p.z;
    f[i + 3] = q.x; f[i + 4] = q.y; f[i + 5] = q.z;
    f[i + 6] = r.x; f[i + 7] = r.y; f[i + 8] = r.z;
    for (let z = j0; z <= j1; z++) {
      for (let x = i0; x <= i1; x++) {
        const k = x + z * STRIDE;
        let list = cells.get(k);
        if (!list) { list = []; cells.set(k, list); }
        touched?.add(list);
        list.push(count);
      }
    }
    count++;
  }
  const p = new THREE.Vector3(), q = new THREE.Vector3(), r = new THREE.Vector3();
  function mesh(root, { parent = new THREE.Matrix4(), copies, base = 0, queue, area, removable } = {}) {
    if (root.matrixAutoUpdate) { root.updateMatrix(); }
    const m = new THREE.Matrix4().multiplyMatrices(parent, root.matrix);
    for (const child of root.children) { mesh(child, { parent: m, base, queue, area }); }
    if (!root.isMesh) { return; }
    const g = root.geometry, pos = g.attributes.position, idx = g.index;
    const sphere = root.isInstancedMesh ? root.boundingSphere : g.boundingSphere;
    if (area && sphere && !area.intersectsSphere(sphere.clone().applyMatrix4(m))) { return; }
    const start = g.drawRange.start;
    const end = min(idx ? idx.count : pos.count, start + g.drawRange.count);
    const mat = new THREE.Matrix4();
    const read = (v, i) => v.fromBufferAttribute(pos, idx ? idx.getX(i) : i).applyMatrix4(mat);
    const n = copies ? copies.length : root.isInstancedMesh ? root.count : 1;
    const size = 3 * floor((end - start) / 3);
    const touched = removable ? new Set() : null;
    // One building mesh or one instanced draw can fill several frames on its own.
    function index(from, to) {
      while (from < to) {
        const k = floor(from / size);
        if (copies) { mat.multiplyMatrices(m, copies[k]); }
        else if (root.isInstancedMesh) { root.getMatrixAt(k, mat); mat.premultiply(m); }
        else { mat.copy(m); }
        const next = min(to, (k + 1) * size);
        for (let i = start + from % size; from < next; from += 3, i += 3) {
          read(p, i); read(q, i + 1); read(r, i + 2);
          if (max(p.y, q.y, r.y) <= base + STEP ||
              min(p.y, q.y, r.y) > base + HEAD + STREET_VIEW) { continue; }
          if (area && (min(p.x, q.x, r.x) > area.max.x || max(p.x, q.x, r.x) < area.min.x ||
              min(p.z, q.z, r.z) > area.max.z || max(p.z, q.z, r.z) < area.min.z)) { continue; }
          add(p, q, r, touched);
        }
      }
    }
    if (!queue) {
      const first = count;
      index(0, size * n);
      if (!touched) { return; }
      // Keep the triangles. Only their bucket entries leave with the drawing.
      const end = count, entries = new Map();
      let shown = true;
      return visible => {
        if (shown === visible) { return; }
        shown = visible;
        for (const list of touched) {
          if (visible) { list.push(...entries.get(list)); continue; }
          const at = list.findIndex(i => i >= first && i < end);
          let last = at;
          while (list[last] >= first && list[last] < end) { last++; }
          entries.set(list, list.splice(at, last - at));
        }
      };
    }
    const batch = 2048 * 3;
    for (let i = 0; i < size * n; i += batch) {
      queue.push(() => index(i, min(i + batch, size * n)));
    }
  }
  // Barycentric height at the shoe, with the gradient of this face only.
  function top(x, z, limit = Infinity, grade, tread = false) {
    const list = cells.get(key(x, z));
    let best = -Infinity;
    if (!list) { return best; }
    for (const id of list) {
      const f = pages[floor(id / PAGE)], i = id % PAGE * 9;
      const ax = f[i], az = f[i + 2], bx = f[i + 3] - ax, bz = f[i + 5] - az;
      const cx = f[i + 6] - ax, cz = f[i + 8] - az, d = bx * cz - bz * cx;
      if (!d || (tread && d >= 0)) { continue; }
      const u = ((x - ax) * cz - (z - az) * cx) / d;
      if (u < -1e-5 || u > 1.00001) { continue; }
      const v = ((z - az) * bx - (x - ax) * bz) / d;
      if (v < -1e-5 || u + v > 1.00001) { continue; }
      const ay = f[i + 1], by = f[i + 4] - ay, cy = f[i + 7] - ay;
      const y = ay + u * by + v * cy;
      if (y > limit || y <= best) { continue; }
      const sx = (by * cz - cy * bz) / d, sz = (cy * bx - by * cx) / d;
      const steep = sx * sx + sz * sz > 1;
      if (tread && steep) { continue; }
      if (grade) { grade.x = steep ? 0 : sx; grade.z = steep ? 0 : sz; }
      best = y;
    }
    return best;
  }

  // A body between outward-facing walls starts inside the solid. A canopy alone
  // never closes the street beneath it. Trace the section only when placing a body.
  function inside(x, z, y, placing = false) {
    if (!count || (!placing && !(top(x, z, Infinity, null, true) > y + STEP))) {
      return false;
    }
    function enclosed(cross) {
      const along = cross ? z : x, across = cross ? x : z;
      const axis = cross ? 2 : 0, other = 2 - axis;
      for (const sign of [-1, 1]) {
        let nearest = Infinity, outside = true;
        for (let step = 0; step < 24; step++) {
          const k = floor(along / TILE) + step * sign, j = floor(across / TILE);
          const list = cells.get(cross ? k * STRIDE + j : j * STRIDE + k);
          if (nearest < step * TILE) { break; }
          if (!list) { continue; }
          for (const id of list) {
            const f = pages[floor(id / PAGE)], i = id % PAGE * 9;
            const ax = f[i + other], ay = f[i + 1];
            const bx = f[i + other + 3] - ax, by = f[i + 4] - ay;
            const cx = f[i + other + 6] - ax, cy = f[i + 7] - ay;
            const d = bx * cy - by * cx;
            if (!d) { continue; }
            const u = ((across - ax) * cy - (y + 0.36 - ay) * cx) / d;
            const v = ((y + 0.36 - ay) * bx - (across - ax) * by) / d;
            if (u < 0 || v < 0 || u + v > 1) { continue; }
            const h = i + axis;
            const dist = sign * ((1 - u - v) * f[h] + u * f[h + 3] + v * f[h + 6] - along);
            if (dist < 0 || dist >= nearest) { continue; }
            nearest = dist;
            outside = (cross ? d : -d) * sign < 0;
          }
        }
        if (outside) { return false; }
      }
      return true;
    }
    return enclosed(false) && enclosed(true);
  }

  function hits(x, z, y, radius, from, vehicle, step = STEP, height = HEAD) {
    if (!count) { return false; }
    const u = from ? from.x : x, v = from ? from.z : z;
    const x0 = min(x, u) - radius, x1 = max(x, u) + radius;
    const z0 = min(z, v) - radius, z1 = max(z, v) + radius;
    const low = y + step, high = y + height;
    let hull;
    for (let row = floor(z0 / TILE); row <= floor(z1 / TILE); row++) {
      for (let col = floor(x0 / TILE); col <= floor(x1 / TILE); col++) {
        const list = cells.get(row * STRIDE + col);
        if (!list) { continue; }
        for (const id of list) {
          const f = pages[floor(id / PAGE)], i = id % PAGE * 9;
          if (max(f[i + 1], f[i + 4], f[i + 7]) <= low ||
              min(f[i + 1], f[i + 4], f[i + 7]) >= high ||
              min(f[i], f[i + 3], f[i + 6]) > x1 || max(f[i], f[i + 3], f[i + 6]) < x0 ||
              min(f[i + 2], f[i + 5], f[i + 8]) > z1 ||
              max(f[i + 2], f[i + 5], f[i + 8]) < z0) { continue; }
          for (let k = 0; k < 9; k++) { a[k] = f[i + k]; }
          const n = clip(b, clip(a, 9, b, low, 1), a, high, -1);
          if (!n) { continue; }
          if (vehicle == null) {
            if (capsule(n, x, z, u, v, radius * radius)) { return true; }
          } else {
            hull ??= chassis(from, x, z, vehicle);
            if (hull(n)) { return true; }
          }
        }
      }
    }
    return false;
  }
  function car(body, x, z, yaw, y) {
    return count && hits(x, z, y, hypot(body.w, body.d), body, yaw);
  }
  // Start drawing the camera in before a corner reaches its axis. Measure from
  // the face, not the cell or sample centre, so a flat wall gives a steady limit.
  const face = new THREE.Triangle(p, q, r);
  const centre = new THREE.Vector3(), point = new THREE.Vector3();
  function sight(x, y, z, dx, dy, dz) {
    const length = hypot(dx, dy, dz);
    if (!count || !length) { return 1; }
    const reach = min(1.6, length * 0.3 + 0.2);
    let free = length;
    dx /= length; dy /= length; dz /= length;
    for (let t = 0.2; t < free + 0.2; t += 0.4) {
      const u = x + t * dx, v = y + t * dy, w = z + t * dz;
      centre.set(u, v, w);
      const radius = min(reach, (free - t) * 0.3 + 0.25);
      const x0 = u - radius, x1 = u + radius, z0 = w - radius, z1 = w + radius;
      for (let row = floor(z0 / TILE); row <= floor(z1 / TILE); row++) {
        for (let col = floor(x0 / TILE); col <= floor(x1 / TILE); col++) {
          const list = cells.get(row * STRIDE + col);
          if (!list) { continue; }
          for (const id of list) {
            const f = pages[floor(id / PAGE)], i = id % PAGE * 9;
            if (max(f[i + 1], f[i + 4], f[i + 7]) < v - radius ||
                min(f[i + 1], f[i + 4], f[i + 7]) > v + radius ||
                min(f[i], f[i + 3], f[i + 6]) > x1 || max(f[i], f[i + 3], f[i + 6]) < x0 ||
                min(f[i + 2], f[i + 5], f[i + 8]) > z1 ||
                max(f[i + 2], f[i + 5], f[i + 8]) < z0) { continue; }
            p.fromArray(f, i); q.fromArray(f, i + 3); r.fromArray(f, i + 6);
            face.closestPointToPoint(centre, point);
            point.x -= x; point.y -= y; point.z -= z;
            const along = point.x * dx + point.y * dy + point.z * dz;
            if (along <= 0) { continue; }
            const across = Math.sqrt(max(0, point.lengthSq() - along * along));
            free = min(free, sightLimit(length, along, max(0, across - 0.12)));
          }
        }
      }
    }
    return max(0, free / length);
  }
  return { add, mesh, top, hits, inside, car, sight, get count() { return count; } };
}
