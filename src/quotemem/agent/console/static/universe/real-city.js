/* Collision, directions and actions share site-local metres. Only the
   terrain boundary and the player use the graph's rotated axes. */
import { FREE, streetLife, directions, trail } from "./real-life.js";
import { VEHICLE, WOOD, contact, motion, flight, TAKEOFF, createBodies } from "./real-bodies.js";
import { brokenTrunk } from "./real-trunk.js";
import { CAR, carTop, lookOf } from "./real-cars.js";
import * as THREE from "./three.js";

function rotate(x, z, yaw) {
  const c = Math.cos(yaw), s = Math.sin(yaw);
  return { x: x * c + z * s, z: z * c - x * s };
}
function distance(x, z, item) {
  const p = rotate(x - item.x, z - item.z, -item.yaw);
  return Math.hypot(Math.max(0, Math.abs(p.x) - item.w), Math.max(0, Math.abs(p.z) - item.d));
}
function inside(x, z, corners, margin = 0) {
  for (let i = 0; i < 4; i++) {
    const [a, b] = corners[i], [c, d] = corners[(i + 1) % 4];
    if ((c - a) * (z - b) - (d - b) * (x - a) > margin * Math.hypot(c - a, d - b)) { return false; }
  }
  return true;
}

export function waterfront(options) {
  return district(options);
}

export function mappedCity(site, terrain, fleet, unitBench, shade) {
  return district({ site, angle: site.rotation.y, terrain, fleet, unitBench, shade });
}

// The finer sweep covers even the bumper corners against rotated grid cells.
const chassis = [-1.76, -0.88, 0, 0.88, 1.76];
const townChassis = [-1.4, 0, 1.4];
const townRadius = 1.02;

// Sample only the connected neighbourhood, with a fixed budget even on a
// kilometre-wide map. Check the gaps between samples just as routing does.
function neighbourhood(from, clear, step = 1, most = 3200) {
  // Whoever stands in a corner has less room than the samples ask for: begin beside it.
  let home = from;
  for (let k = 0; k < 64 && !clear(home.x, home.z, 0.4); k++) {
    const r = 0.1 + 0.1 * (k >> 4), a = k * Math.PI / 8;
    home = { x: from.x + Math.sin(a) * r, z: from.z + Math.cos(a) * r };
  }
  const cells = [home], seen = new Set([0]);
  const steps = [[1, 0], [0, -1], [-1, 0], [0, 1]];
  for (let i = 0; i < cells.length && cells.length < most; i++) {
    const p = cells[i];
    for (const [dx, dz] of steps) {
      const x = p.x + dx * step, z = p.z + dz * step;
      const key = Math.round((x - home.x) / step) + 65536 * Math.round((z - home.z) / step);
      if (seen.has(key) || !clear((p.x + x) / 2, (p.z + z) / 2, 0.4)) { continue; }
      seen.add(key);
      if (clear(x, z, 0.4)) { cells.push({ x, z }); }
    }
  }
  return cells;
}

function layout(home, ground, surface, add, people) {
  // People need room at each spot but can move out of the way on the walk there.
  const cells = neighbourhood(home, ground);
  const clear = (x, z, r) => ground(x, z, r) &&
    !people.some(p => Math.hypot(x - p.x, z - p.z) < r + 0.35);
  const cars = [], seats = [], spots = [];
  const gap = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  const facing = p => Math.atan2(home.x - p.x, home.z - p.z);
  // Try the preferred distance first, then closer on compact squares.
  function place(list, count, spacing, preferred, minimum, attempt) {
    for (const radius of [preferred, minimum]) {
      if (list.length) { return; }
      for (const p of cells) {
        if (gap(home, p) < radius || list.some(o => gap(p, o) < spacing)) { continue; }
        const item = attempt(p);
        if (item) { list.push(item); }
        if (list.length === count) { return; }
      }
    }
  }
  place(cars, 3, 26, 11, 3.8, p => {
    if (!clear(p.x, p.z, 1.1)) { return; }
    for (let i = 0; i < 8; i++) {
      const yaw = facing(p) + i * Math.PI / 4;
      const free = (a, b, r) => {
        const q = rotate(a, b, yaw);
        return clear(p.x + q.x, p.z + q.z, r);
      };
      // Keep room to pull forward and to walk up to a door on either side.
      if (!chassis.every(a => free(a, 0, 1.08)) || !free(2.8, 0, 1.08) || !free(4, 0, 1.08) ||
          !free(0, 1.65, 0.55) || !free(0, -1.65, 0.55)) { continue; }
      const y = surface(p.x, p.z);
      if (!Number.isFinite(y)) { return; }
      return add("car", p.x, p.z, yaw, CAR.long, CAR.wide, { y });
    }
  });
  place(seats, 6, 15, 6, 1.8, p => {
    if (!clear(p.x, p.z, 1.2)) { return; }
    for (const car of cars) {
      const q = rotate(p.x - car.x, p.z - car.z, -car.yaw);
      if (q.x > -3 && q.x < 6 && Math.abs(q.z) < 3) { return; }
    }
    const y = surface(p.x, p.z);
    if (Number.isFinite(y)) {
      return add("seat", p.x, p.z, facing(p), 0.95, 0.29, { y, height: y + 0.47 });
    }
  });
  place(spots, 14, 8, 4, 1.4, p => {
    if (clear(p.x, p.z, 0.65)) { return { ...p, yaw: facing(p) + Math.PI / 2 }; }
  });
  return { cars, seats, spots };
}

function district({ site, shade, angle, props = [], trees = [], planters = [], hedges = [],
  fountain, plazaR, parkX, parkZ, quayZ, terrain, fleet, unitBench }) {
  const local = (x, z) => rotate(x, z, -angle);
  const world = (x, z) => rotate(x, z, angle);
  const items = [], crowns = [], districts = new Map();
  const home = { kind: "home", x: 0, z: 0 };
  const range = 176;
  let loaded = false, life = null, blocks = [], chart = null;
  const course = { to: null, path: null };
  const marks = site ? trail(site) : null;
  // One bucket per 12 m square. Give each bucket a margin for the prompt and
  // vehicle clearance, so crossing a cell boundary never loses a collision.
  function cells(x, z, r, visit) {
    for (let i = Math.floor((x - r) / 12); i <= Math.floor((x + r) / 12); i++) {
      for (let j = Math.floor((z - r) / 12); j <= Math.floor((z + r) / 12); j++) {
        const k = i + 65536 * j;
        if (!districts.has(k)) { districts.set(k, { objects: new Set(), blocks: [] }); }
        visit(districts.get(k));
      }
    }
  }
  const near = (x, z) => districts.get(Math.floor(x / 12) + 65536 * Math.floor(z / 12));
  function index(item, add) {
    cells(item.x, item.z, Math.max(item.w, item.d) + 4, (cell) => {
      if (add) { cell.objects.add(item); } else { cell.objects.delete(item); }
    });
  }
  function add(kind, x, z, yaw, w, d, extra) {
    const item = { kind, x, z, yaw, w, d, ...extra };
    index(item, true);
    if (kind) { items.push(item); }
    return item;
  }
  for (const [name, list] of props) {
    for (const { x, z, yaw } of list) {
      if (name === "painted_wooden_bench") { add("seat", x, z, yaw, 0.6, 0.26); }
      else if (name === "modular_street_seating") {
        add("seat", x + 1.16, z, yaw, 1.1, 0.32);
        add("seat", x - 1.06, z, yaw, 1, 0.32);
      } else if (name === "outdoor_table_chair_set_01") {
        table(x, z, yaw, 0.55, 0.44);
      } else if (name === "CoffeeCart_01") { add("coffee", x, z, yaw, 0.85, 0.55); }
      else if (!name.includes("manhole")) { add(null, x, z, yaw, 0.26, 0.26); }
    }
  }
  function table(x, z, yaw, gap, height) {
    add(null, x, z, yaw, 0.34, 0.34);
    for (const side of [-1, 1]) {
      const p = rotate(0, side * gap, yaw);
      add("seat", x + p.x, z + p.z, side > 0 ? yaw + Math.PI : yaw, 0.22, 0.22, { height });
    }
  }
  for (const p of planters) { add(null, p.x, p.z, p.yaw, 0.77, 0.38); }
  const roots = new WeakMap();
  function trunk(p) {
    if (!roots.has(p)) {
      const o = add(null, p.x, p.z, 0, 0.22, 0.22);
      roots.set(p, o);
      crowns.push(o);
    }
    return roots.get(p);
  }
  // Both growers give the district the instance they actually draw.
  function grow(p, instance, height) {
    if (!terrain && !inRange(p.x, p.z, -1)) { return; }
    return Object.assign(trunk(p), { instance, height, material: WOOD });
  }
  trees.forEach(trunk);
  for (const h of hedges) { add(null, h.x0, (h.z0 + h.z1) / 2, 0, 0.38, (h.z1 - h.z0) / 2); }
  function inRange(x, z, r) {
    return Math.abs(x) < parkX + range - r && z < parkZ + range - r && z > quayZ - 1.6 + r;
  }
  // Every car is one of the fleet's (real-cars.js), which reads where the item stands.
  function show(car, seed, look) {
    const style = lookOf(seed);
    car.design = style.design;
    if (car.kind === "car" || look?.driven) { car.material = VEHICLE; }
    car.body = fleet?.add(car, { ...style, ground: terrain && ground, ...look });
    return car;
  }
  // Twin grids arrive asynchronously. Build once at the first walk (also
  // after restoring a saved walk), then keep cars where the player parks.
  const furniture = [], square = [];
  let laid = 0, wanted = 0; // the square's own cars and benches: how much of them shows, and is to
  const goals = terrain ? [] : null, matrix = new THREE.Matrix4();
  function prepare(walk, people = [], memories = []) {
    things = memories;
    if (bodies.changed) {
      bodies.restore();
      // Someone can end a walk on the patch vacated by a car or a tree.
      if (walk.put && !walkable(walk.x, walk.z)) {
        const p = local(walk.x, walk.z);
        for (let k = 0; k < 192; k++) {
          const r = 0.4 * (1 + (k >> 4)), a = k * Math.PI / 8;
          const x = p.x + Math.sin(a) * r, z = p.z + Math.cos(a) * r;
          const q = world(x, z);
          if (walkable(q.x, q.z) && !people.some(o => Math.hypot(x - o.x, z - o.z) < 0.8)
              && !things.some(o => distance(x, z, o) < 0.45)) {
            walk.put(q.x, q.z);
            break;
          }
        }
      }
    }
    wanted = 1;
    if (!terrain || loaded || !terrain.gridReady) { return; }
    Object.assign(home, local(walk.x, walk.z));
    const { cars, seats, spots } = layout(home, clear, surface, add, people);
    cars.forEach((car, i) => square.push(show(car, i, { shown: 0 })));
    if (cars.length) { goals.push("car"); }
    if (seats.length) {
      goals.push("seat");
      const material = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.78, alphaHash: true, opacity: 0 });
      const mesh = new THREE.InstancedMesh(unitBench(), material, seats.length);
      mesh.name = "square-seat";
      mesh.receiveShadow = true;
      const shadow = shade && new THREE.InstancedMesh(
        new THREE.PlaneGeometry(2.7, 1.15).rotateX(-Math.PI / 2), shade, seats.length);
      seats.forEach((o, i) => {
        matrix.makeRotationY(o.yaw - Math.PI).setPosition(o.x, o.y, o.z);
        mesh.setMatrixAt(i, matrix);
        shadow?.setMatrixAt(i, matrix.setPosition(o.x, o.y + 0.012, o.z));
      });
      for (const part of shadow ? [mesh, shadow] : [mesh]) {
        part.computeBoundingSphere();
        part.visible = false;
        site.add(part);
        furniture.push(part);
      }
    }
    const tips = [...goals, "home"];
    goals.push("person", "home");
    life = streetLife({ streets: [], spots, tips, clear });
    loaded = true;
  }
  function town(kit, meshes) {
    blocks = kit.streets;
    for (const block of kit.streets) {
      const [x, z] = block.corners[0];
      if (inRange(x, z, -50)) { cells(x, z, 40, (cell) => cell.blocks.push(block)); }
    }
    for (const t of kit.treeSpots) {
      if (inRange(t.x, t.z, -1)) { trunk(t); }
    }
    kit.cars.forEach(([x, z, yaw, seed]) => {
      const car = { x, z, yaw, w: CAR.long, d: CAR.wide };
      if (inRange(x, z, -3)) {
        // A car across the boundary still blocks the pavement.
        const fits = townChassis.every(a =>
          inRange(x + a * Math.cos(yaw), z - a * Math.sin(yaw), townRadius));
        show(add(fits ? "car" : null, x, z, yaw, car.w, car.d), seed);
      } else { show(car, seed); }
    });
    for (const mesh of meshes) {
      if (!/^town-(benches|cafes|lamps|bollards)$/.test(mesh.name)) { continue; }
      for (let i = 0; i < mesh.count; i++) {
        mesh.getMatrixAt(i, matrix);
        const e = matrix.elements, x = e[12], z = e[14], yaw = Math.atan2(e[8], e[0]);
        if (!inRange(x, z, -3)) { continue; }
        if (mesh.name === "town-benches") {
          add("seat", x, z, yaw + Math.PI, 0.95, 0.29, { height: 0.58 });
        } else if (mesh.name === "town-cafes") {
          table(x, z, yaw, 0.48, 0.59);
          const p = rotate(0, 1.45, yaw);
          add("coffee", x + p.x, z + p.z, yaw, 1, 0.1, { marker: true });
        } else { add(null, x, z, 0, 0.13, 0.13); }
      }
    }
    loaded = true;
    if (site) {
      life = streetLife({ streets: kit.streets, parkX, parkZ, quayZ, clear, inRange });
      life.cars.forEach((car, i) => show(car, i, { driven: true }));
    }
  }
  function clear(x, z, r = 0.32, passing = false, ignore = null) {
    if (terrain) {
      const p = world(x, z);
      if (!terrain.clear(p.x, p.z, Math.max(0.35, r))) { return false; }
    } else {
      if ((!passing && !inRange(x, z, r)) || Math.hypot(x - fountain.x, z - fountain.z) < fountain.r + r) { return false; }
      if (!loaded && (Math.abs(x) > parkX || z > parkZ)) { return false; }
    }
    const cell = near(x, z);
    if (!cell) { return true; }
    for (const block of cell.blocks) {
      if (block.walls && inside(x, z, block.walls, r)) { return false; }
    }
    for (const o of cell.objects) {
      if (!o.marker && distance(x, z, o) < r && !ignore?.(o)) { return false; }
    }
    return true;
  }
  // Shorten the orbit when a facade would hide the walker. Test only
  // buildings, not the chair or car the camera is following.
  function sight(x, z, dx, dz) {
    if (terrain) { return 1; } // The twin camera has its own 3D guard.
    const start = local(x, z), delta = local(dx, dz);
    const steps = Math.ceil(Math.min(100, Math.hypot(dx, dz)) * 2);
    for (let i = 1; i <= steps; i++) {
      const a = start.x + delta.x * i / steps, b = start.z + delta.z * i / steps;
      const cell = near(a, b);
      if (!cell) { continue; }
      for (const block of cell.blocks) {
        if (block.walls && inside(a, b, block.walls, 0.2)) { return (i - 1) / steps; }
      }
      for (const item of cell.objects) {
        if ((item.kind === "library" || item.kind === "clock") && distance(a, b, item) < 0.1) { return (i - 1) / steps; }
      }
    }
    return 1;
  }
  // Whether a tree's leaves would hang before an eye up there.
  function leafy(x, z) {
    const p = local(x, z);
    return crowns.some(o => !o.fall && Math.hypot(p.x - o.x, p.z - o.z) < 4.5);
  }
  function floor(x, z, slope) {
    const p = local(x, z);
    const y = ground(p.x, p.z, slope);
    if (slope) { Object.assign(slope, world(slope.x, slope.z)); }
    return y;
  }
  function walkable(x, z, staticOnly = false, riding = null) {
    const p = local(x, z);
    if (!clear(p.x, p.z, 0.32, false, riding && (o => o === riding))) { return false; }
    if (!life || staticOnly) { return true; }
    return !life.cars.some(o => o !== riding && Math.abs(o.x - p.x) < 3 && Math.abs(o.z - p.z) < 3
      && distance(p.x, p.z, o) < 0.32) &&
      !life.visible.some(o => o.shown && tooClose(o, p.x, p.z));
  }
  function tooClose(o, x, z) {
    return Math.hypot(x - o.x, z - o.z) < (o.motion ? o.r + 0.32 : 0.58);
  }
  // Remember the point in the car's own frame, including on a bend.
  function standOn(walk, car, p) {
    walk.support = car;
    if (!car) { walk.lift = 0; return; }
    walk.shoe = rotate(p.x - car.x, p.z - car.z, -car.yaw);
    walk.heading = car.yaw;
    walk.deckX = car.x; walk.deckZ = car.z;
    walk.lift = carTop(car, p.x, p.z, 0.001) - ground(p.x, p.z);
  }
  function carry(walk) {
    const car = walk.support;
    if (!car || (walk.deckX === car.x && walk.deckZ === car.z && walk.heading === car.yaw)) {
      return;
    }
    walk.deckX = car.x; walk.deckZ = car.z;
    const d = rotate(walk.shoe.x, walk.shoe.z, car.yaw);
    const x = car.x + d.x, z = car.z + d.z;
    Object.assign(walk, world(x, z));
    walk.yaw += car.yaw - walk.heading;
    walk.heading = car.yaw;
    walk.lift = carTop(car, x, z, 0.001) - ground(x, z);
  }
  function beside(walk, people) {
    if (!walk.support && !walk.air) { return walk; }
    const car = walk.support || walk.over;
    const safe = car && landing(car, people);
    return { ...(safe || walk.takeoff), yaw: walk.yaw };
  }
  function followHeight(walk, dt, reduced) {
    const lift = walk.lift || 0, last = walk.follow || 0;
    walk.follow = reduced ? 0 : Math.abs(lift - last) < 0.001 ? lift
      : last + (lift - last) * (1 - Math.exp(-8 * dt));
  }
  function stepWalk(walk, dt, gait, push, people, jump, reduced) {
    if (!jump && !walk.air && !walk.moving && !walk.spin &&
        walk.look === null && !push.across && !push.forward) {
      if (walk.follow || walk.lift) { followHeight(walk, dt, reduced); }
      return;
    }
    const free = (x, z) => {
      if (!people.length) { return true; }
      const p = local(x, z), at = local(walk.x, walk.z);
      return !people.some(o => {
        const room = o.kind ? o.sub?.body.walk.v > 0.3 ? 0.95 : 0.62 : 0.45;
        return Math.hypot(o.x - p.x, o.z - p.z) <
          Math.min(room, Math.hypot(o.x - at.x, o.z - at.z));
      });
    };
    if (!jump && !walk.air && !walk.support) {
      walk.step(dt, gait, push, (x, z) => walkable(x, z) && free(x, z));
      if (walk.follow) { followHeight(walk, dt, reduced); }
      return;
    }
    const p = local(walk.x, walk.z);
    const level = () => ground(p.x, p.z);
    const launch = (vy) => {
      if (!walk.support) { walk.takeoff = { x: walk.x, z: walk.z }; }
      const v = local(Math.sin(walk.yaw) * walk.v, Math.cos(walk.yaw) * walk.v);
      walk.air = motion(level() + (walk.lift || 0), v.x, v.z, vy);
      walk.over = walk.support;
      walk.support = null;
      walk.look = null;
    };
    const cars = life?.cars;
    function dismount() {
      standOn(walk, null);
      if (walkable(walk.x, walk.z)) { return; }
      // A shoe just clear of a wing can still be inside the body's ground clearance.
      const at = local(walk.x, walk.z);
      const car = deck(at.x, at.z, Infinity, 0.85);
      if (!car) { return; }
      const d = rotate(at.x - car.x, at.z - car.z, -car.yaw);
      if (Math.abs(d.x) - car.w > Math.abs(d.z) - car.d) {
        d.x = Math.sign(d.x) * (car.w + 0.33);
      } else { d.z = Math.sign(d.z) * (car.d + 0.33); }
      const edge = rotate(d.x, d.z, car.yaw), q = world(car.x + edge.x, car.z + edge.z);
      const safe = walkable(q.x, q.z) && free(q.x, q.z) ? q : landing(car, people);
      Object.assign(walk, safe || walk.takeoff);
    }
    function deck(x, z, y, margin = 0) {
      let top = -Infinity, on = null;
      function test(o) {
        if (!o.material?.carries || Math.abs(x - o.x) > 4 || Math.abs(z - o.z) > 4) { return; }
        const t = carTop(o, x, z, margin);
        if (t > top && t <= y + 0.02) { top = t; on = o; }
      }
      const cell = near(x, z);
      if (cell) { for (const o of cell.objects) { test(o); } }
      cars?.forEach(test);
      return on;
    }
    function sweep(u, h) {
      const x = p.x + u.vx * h, z = p.z + u.vz * h;
      const high = o => contact(null, o, 0, 0, o.material?.carries &&
        (u.y >= carTop(o, x, z, 0.65) - 0.02 ||
         distance(x, z, o) > distance(p.x, p.z, o))) === "carry";
      const q = world(x, z);
      if (clear(x, z, 0.32, false, high) && free(q.x, q.z) &&
          !cars?.some(o => distance(x, z, o) < 0.32 && !high(o)) &&
          !life?.visible.some(o => o.shown && tooClose(o, x, z))) {
        p.x = x; p.z = z;
        Object.assign(walk, q);
      }
      walk.over = deck(p.x, p.z, u.y);
      return walk.over ? carTop(walk.over, p.x, p.z) : level();
    }
    if (jump && !walk.air) {
      if (!reduced) { launch(TAKEOFF); }
      else if (!walk.support) {
        const car = deck(p.x, p.z, Infinity, 1.3);
        if (car) {
          const d = rotate(p.x - car.x, p.z - car.z, -car.yaw);
          const point = rotate(Math.max(-1.4, Math.min(1.4, d.x)),
            Math.max(-0.4, Math.min(0.4, d.z)), car.yaw);
          const x = car.x + point.x, z = car.z + point.z;
          const q = world(x, z);
          const n = Math.ceil(Math.hypot(x - p.x, z - p.z) / 0.2);
          let open = true;
          for (let i = 1; i <= n; i++) {
            const a = world(p.x + (x - p.x) * i / n, p.z + (z - p.z) * i / n);
            if (!walkable(a.x, a.z, false, car) || !free(a.x, a.z)) {
              open = false;
              break;
            }
          }
          if (open) {
            walk.takeoff = { x: walk.x, z: walk.z };
            Object.assign(walk, q);
            standOn(walk, car, { x, z });
          }
        }
      }
    }
    if (walk.air) {
      const u = walk.air;
      if (reduced) { walk.air = null; }
      else { flight(walk, dt, push, angle, sweep); }
      if (walk.air) { walk.lift = u.y - level(); }
      else if (walk.over) { standOn(walk, walk.over, p); }
      else { dismount(); }
    } else {
      const support = walk.support;
      walk.step(dt, gait, push, (x, z) => walkable(x, z, false, support) && free(x, z));
      if (support) {
        const end = local(walk.x, walk.z);
        if (Number.isFinite(carTop(support, end.x, end.z))) { standOn(walk, support, end); }
        else if (reduced) { dismount(); }
        else { launch(0); }
      }
    }
    followHeight(walk, dt, reduced);
  }
  // Everybody else's ground, in the graph's axes: room for a circle there, and what
  // can be reached on foot from here, nearest first.
  function open(x, z, r) {
    const p = local(x, z);
    return clear(p.x, p.z, r);
  }
  function reach(walk) {
    return neighbourhood(local(walk.x, walk.z), clear, 1, 1400).map(p => world(p.x, p.z));
  }
  // How far somebody may walk before it must wait for a car, and whether a spot lies on a road
  // (streetLife's crossing and onRoad), in the graph's axes like walkable.
  let driven = null;
  function crossing(who, way, options) {
    if (!driven && !life?.cars.length) { return FREE; }
    const near = p => local(p.x, p.z);
    const answer = life.crossing(who, typeof way === "function" ? m => near(way(m)) : way.map(near), { ...options, driven });
    if (!answer.around) { return answer; }
    return { ...answer, around: answer.around.map(o => ({ ...world(o.x, o.z), r: o.r })),
      aside: answer.aside && world(answer.aside.x, answer.aside.z) };
  }
  function onRoad(x, z, r) {
    const p = local(x, z);
    return Boolean(life?.onRoad(p.x, p.z, r));
  }
  // Reuse the route until a turn, a deviation or a change of destination.
  let route = null;
  // Whether the player is still on the way it was shown, which then begins where it is by now.
  // Where no way was found, the next look is a good deal farther on: such a look is the longest.
  function onRoute(p) {
    const { path } = route, from = o => Math.hypot(o.x - p.x, o.z - p.z);
    if (!path.length) { return from(route) < 8; }
    let i = 0;
    for (let k = 1; k < Math.min(8, path.length - 1); k++) { if (from(path[k]) < from(path[i])) { i = k; } }
    if (i) {
      route.path = path.slice(i);
      marks.show(route.path, ground);
    }
    return from(path[i]) < 1.6;
  }
  function navigation(walk, goal, people, driving, pause) {
    const player = local(walk.x, walk.z);
    const info = nearby(walk, people, goal);
    const target = info.destination;
    course.to = target;
    course.path = null;
    if (!target || driving || pause || !marks) {
      if (route) { marks.show([]); route = null; }
      return info;
    }
    const arrived = p => (target === home ? Math.hypot(p.x - home.x, p.z - home.z) < 1.6 :
      distance(p.x, p.z, target) < 1.55) && accessible(p.x, p.z, target);
    if (arrived(player) || info.action === target) {
      marks.show([]);
      route = null;
      return { ...info, arrived: true };
    }
    if (!route || route.target !== target || Math.hypot(route.tx - target.x, route.tz - target.z) > 2 ||
        route.loaded !== loaded || !onRoute(player)) {
      const path = directions(player, target, clear, arrived);
      route = { ...player, target, tx: target.x, tz: target.z, loaded, path };
      marks.show(path, ground);
    }
    const path = route.path;
    course.path = path;
    if (path.length < 2) { return terrain ? { ...info, metres: Infinity } : info; }
    const aim = path[Math.min(path.length - 1, 3)];
    return { ...info, bearing: Math.atan2(aim.x - player.x, aim.z - player.z) + angle };
  }
  const probe = new THREE.Vector3(), heights = new Map();
  function surface(x, z, slope) {
    return terrain.under(site.localToWorld(probe.set(x, 0, z)), slope);
  }
  function ground(x, z, slope) {
    if (terrain) {
      // One triangle search per cell. Its tilt keeps a slope continuous within the cell.
      const key = Math.round(x * 2) + 65536 * Math.round(z * 2);
      let cell = heights.get(key);
      if (!cell) {
        if (heights.size >= 4096) { heights.clear(); }
        const grade = { x: 0, z: 0 };
        const y = surface(x, z, grade);
        cell = { x, y: y ?? 0, z, tilt: local(grade.x, grade.z) };
        if (y != null) { heights.set(key, cell); }
      }
      if (slope) { Object.assign(slope, cell.tilt); }
      return cell.y + (x - cell.x) * cell.tilt.x + (z - cell.z) * cell.tilt.z;
    }
    return near(x, z)?.blocks.some(b => inside(x, z, b.corners)) ? 0.11 : 0;
  }
  function updateLife(walk, people, held, dt, onFoot = true) {
    driven = held?.kind === "car" ? held : null;
    driver = driven;
    crowd = people;
    const at = local(walk.x, walk.z);
    foot = onFoot && !driver && !walk.support ? at : null;
    if (!driver) { bodies.step(dt); }
    if (!life) { return []; }
    const v = walk.v || 0, go = v ? local(Math.sin(walk.yaw) * v, Math.cos(walk.yaw) * v) : { x: 0, z: 0 };
    const player = { ...at, vx: go.x, vz: go.z, riding: walk.support };
    life.step(dt, player, held?.kind === "car", people, held, onFoot, rejoin);
    carry(walk);
    return life.visible;
  }
  function furnish(dt) {
    if (laid === wanted) { return; }
    laid = Math.min(1, Math.max(0, laid + (wanted ? dt : -dt) / 0.5));
    for (const car of square) { if (car.body) { car.body.shown = laid; } }
    for (const mesh of furniture) {
      if (mesh.material === shade) { mesh.visible = laid > 0.6; continue; }
      mesh.visible = laid > 0;
      mesh.material.opacity = laid;
    }
  }
  function hideLife() {
    wanted = 0;
    route = driven = driver = foot = null;
    marks?.show([]);
    if (life) { life.visible.length = 0; }
  }
  function dispose() {
    bodies.restore();
    marks?.dispose();
    for (const mesh of furniture) {
      mesh.removeFromParent();
      mesh.dispose();
      if (mesh.material !== shade) { mesh.material.dispose(); }
      mesh.geometry.dispose();
    }
  }
  // A short distance can still put the other person across a wall.
  function accessible(x, z, target) {
    if (!terrain) { return true; }
    const steps = Math.ceil(Math.hypot(target.x - x, target.z - z) / 0.35);
    for (let i = 1; i < steps; i++) {
      const p = world(x + (target.x - x) * i / steps, z + (target.z - z) * i / steps);
      if (!terrain.clear(p.x, p.z, 0.15)) { return false; }
    }
    return true;
  }
  function nearby(walk, people, goal) {
    const { x, z } = local(walk.x, walk.z);
    let best = 2, action = null, destination = null, metres = Infinity;
    const friend = goal?.startsWith("person:") ? goal.slice(7) : null; // one person, by id
    function consider(o) {
      if (!o.kind || o.motion) { return; }
      const d = distance(x, z, o);
      if (d < best && accessible(x, z, o)) { best = d; action = o; }
    }
    function guide(o) {
      if (friend ? o.sub?.ent.id !== friend : o.kind !== goal) { return; }
      const d = Math.hypot(o.x - x, o.z - z);
      if (d < metres) { metres = d; destination = o; }
    }
    const cell = near(x, z);
    if (cell) { for (const o of cell.objects) { consider(o); } }
    for (const o of people) { consider(o); guide(o); }
    if (life) {
      for (const o of life.visible) {
        if (!o.shown) { continue; }
        if (!action || best > 1.1) { consider(o); }
        if (goal === "person" && !people.length) {
          const d = Math.hypot(o.x - x, o.z - z);
          if (d < metres) { metres = d; destination = o; }
        }
      }
    }
    if (goal === "home") { guide(home); }
    else { for (const o of items) { guide(o); } }
    const bearing = destination ? Math.atan2(destination.x - x, destination.z - z) + angle : 0;
    return { action, destination, metres, bearing, edge: !terrain && !inRange(x, z, 2.6) };
  }
  // The same chassis sweeps under power, coasting after an impact or returning to a lane.
  const solid = {};
  let crowd = [], driver = null, foot = null, things = [], departure = null;
  function obstacle(car, x, z, yaw) {
    const c = Math.cos(yaw), s = Math.sin(yaw), c0 = Math.cos(car.yaw), s0 = Math.sin(car.yaw);
    for (const along of terrain ? chassis : townChassis) {
      const a = x + along * c, b = z - along * s;
      const ax = car.x + along * c0, bz = car.z - along * s0;
      let hit = null;
      if (!clear(a, b, terrain ? 1.05 : townRadius, false, o => {
        if (o === car) { return true; }
        if (!o.material) { return false; }
        if (distance(a, b, o) >= distance(ax, bz, o)) { return true; }
        hit = o;
        return false;
      })) { return hit || solid; }
      // A late arrival or a tight parking spot still allows pulling away.
      function meets(o, r) {
        if (o === car || Math.abs(o.x - a) > 4 || Math.abs(o.z - b) > 4) { return false; }
        const d = distance(a, b, o);
        return d < r && d < distance(ax, bz, o);
      }
      for (const o of crowd) { if (meets(o, 1.35)) { return solid; } }
      for (const o of things) { if (meets(o, 1.35)) { return solid; } }
      if (driver && meets(driver, 1.08)) { return solid; }
      if (foot && Math.hypot(a - foot.x, b - foot.z) <
          Math.min(1.48, Math.hypot(ax - foot.x, bz - foot.z))) { return solid; }
      if (life) {
        for (const o of life.visible) {
          if (o.shown && meets(o, o.motion?.grounded ? o.r + 0.84 : 1.18)) { return o; }
        }
        for (const o of life.cars) { if (meets(o, 1.08)) { return o; } }
      }
    }
    return null;
  }
  function relocate(o, x, z, yaw) {
    if (o.kind === "car") { index(o, false); }
    o.x = x; o.z = z; o.yaw = yaw;
    o.y = ground(x, z);
    if (o.kind === "car") { index(o, true); }
  }
  function shove(a, b, nx, nz, reduced) {
    const response = bodies.hit(a, b, nx, nz, reduced);
    if (response === "stop") { return false; }
    if (response === "break" && b.motion) { pose(b); }
    if (b.material.recovery && b.motion) {
      b.r = 0.82;
      b.y = b.motion.y = ground(b.x, b.z);
    }
    if (b.material.carries) {
      life?.displaced.add(b);
      if (b.body) { b.body.driven = true; }
      b.speed = 0;
    }
    return true;
  }
  function clearFor(o, x, z, r) {
    const hits = p => p !== o && distance(x, z, p) < r;
    return clear(x, z, r) && !(driver && hits(driver)) && !crowd.some(hits) && !things.some(hits)
      && !(foot && Math.hypot(foot.x - x, foot.z - z) < r + 0.32)
      && !life?.cars.some(hits) && !life?.visible.some(p => p !== o && p.shown &&
        Math.hypot(x - p.x, z - p.z) < r + p.r);
  }
  function move(o, h) {
    const u = o.motion, x = o.x + u.vx * h, z = o.z + u.vz * h;
    if (o.material.recovery) {
      if (!clearFor(o, x, z, o.r) && (clearFor(o, o.x, o.z, o.r) ||
        !clearFor(o, x, z, 0.34))) { return false; }
      o.x = x; o.z = z;
      return true;
    }
    let yaw = o.yaw + u.spin * h;
    let other = obstacle(o, x, z, yaw);
    if (other && u.spin) {
      yaw = o.yaw; u.spin = 0;
      other = obstacle(o, x, z, yaw);
    }
    if (other) {
      const speed = Math.hypot(u.vx, u.vz);
      return speed > 0 && shove(o, other, u.vx / speed, u.vz / speed, false);
    }
    relocate(o, x, z, yaw);
    return true;
  }
  function setAside(o) {
    const u = o.motion, speed = Math.hypot(u.vx, u.vz) || 1;
    for (let n = o.material.recovery ? 3 : 6; n <= 12; n++) {
      for (const side of [1, -1]) {
        const x = o.x - side * n * 0.5 * u.vz / speed;
        const z = o.z + side * n * 0.5 * u.vx / speed;
        const free = o.material.recovery ? clearFor(o, x, z, 0.42) : !obstacle(o, x, z, o.yaw);
        if (free && !life?.onRoad(x, z, o.r || 1)) {
          relocate(o, x, z, o.yaw);
          return;
        }
      }
    }
  }
  function pose(o) {
    const u = o.motion;
    if (!o.fall) {
      index(o, false);
      o.fall = brokenTrunk(o, site, shade);
      const heading = Math.atan2(u.vz, u.vx);
      let best = -1;
      // Take the clearest arc away from the impact, with room for the crown.
      for (const delta of [0.45, -0.45, 0.85, -0.85, 1.3, -1.3, 0]) {
        const nx = Math.cos(heading + delta), nz = Math.sin(heading + delta);
        let d = 0.5;
        for (; d < o.height; d += 0.5) {
          const r = d < o.height * 0.5 ? 0.24 : Math.min(2, o.height * 0.18);
          const x = o.x + nx * d, z = o.z + nz * d;
          if (!clearFor(o, x, z, r)) { break; }
        }
        if (d > best) { best = d; u.nx = nx; u.nz = nz; }
        if (d >= o.height) { break; }
      }
      // Reserve the space under the falling crown before anyone walks into it.
      const reach = o.height * 0.73;
      if (best > reach) {
        o.crown = add(null, o.x + u.nx * reach, o.z + u.nz * reach,
          Math.atan2(-u.nz, u.nx), o.height * 0.19, Math.min(1.8, o.height * 0.16));
      }
    }
    o.fall.bend(u.nx, u.nz, u.tilt);
  }
  function finish(o) {
    if (o.material.pivot) {
      pose(o);
      terrain?.refreshTrees?.();
      return;
    }
    if (!o.motion.age) { setAside(o); }
    if (o.material.recovery) {
      o.path = null;
      o.roaming = true;
      o.wait = 0;
      o.turn = 2;
      o.yaw = o.motion.heading;
      o.r = 0.34;
      return;
    }
    if (o.path) {
      const at = {};
      o.path.beside(o.x, o.z, at);
      o.returning = o.path.at(at.s);
      o.s = at.s;
    }
  }
  function reset(o, original) {
    if (o.material.pivot) {
      if (o.fall) {
        if (o.crown) { index(o.crown, false); o.crown = null; }
        o.fall.restore();
        o.fall = null;
        index(o, true);
        terrain?.refreshTrees?.();
      }
      return;
    }
    if (o.kind === "car") { index(o, false); }
    life?.displaced.delete(o);
    Object.assign(o, original, { returning: null });
    if (o.material.recovery) { o.roaming = false; o.r = 0.34; }
    if (o.kind === "car") {
      index(o, true);
      if (o.body) { o.body.driven = false; }
    }
  }
  const bodies = createBodies({ move, ground, finish, reset, pose });
  // A road can clear early only when both ends of the move are entirely out of sight.
  function restoreDistant(walk, visible) {
    const here = local(walk.x, walk.z);
    bodies.restore((o, original) => {
      if (o === driver || o === walk.support) { return false; }
      const r = o.height || (o.material.carries ? 3 : 1.5);
      const hidden = p => Math.hypot(p.x - here.x, p.z - here.z) > 55 + r &&
        !visible(world(p.x, p.z), r);
      if (!hidden(o) || !hidden(original)) { return false; }
      return o.material.carries ? !obstacle(o, original.x, original.z, original.yaw)
        : clearFor(o, original.x, original.z, 0.4);
    });
  }
  function rejoin(o, dt) {
    const p = o.returning, dx = p.x - o.x, dz = p.z - o.z;
    const gap = Math.hypot(dx, dz);
    const heading = gap > 1.8 ? Math.atan2(-dz, dx) : p.yaw;
    const diff = Math.atan2(Math.sin(heading - o.yaw), Math.cos(heading - o.yaw));
    const turn = Math.max(-2 * dt, Math.min(2 * dt, diff));
    const yaw = o.yaw + turn;
    const t = gap ? Math.min(1, 2.4 * dt / gap) : 1;
    const x = o.x + t * dx, z = o.z + t * dz;
    if (obstacle(o, x, z, yaw)) {
      if (!gap || obstacle(o, x, z, o.yaw)) { return; }
      relocate(o, x, z, o.yaw);
      return;
    }
    relocate(o, x, z, yaw);
    if (t === 1 && turn === diff) {
      o.returning = null;
      life.displaced.delete(o);
    }
  }
  function drive(car, walk, dt, steer, throttle, fast, people, reduced = false) {
    crowd = people;
    driver = car;
    foot = null;
    let left = Math.min(dt, 0.25);
    while (left > 1e-9) {
      const step = Math.min(left, 1 / 60);
      left -= step;
      bodies.step(step);
      const target = throttle * (throttle < 0 ? 4 : fast ? 15 : 9);
      const change = step * (throttle && car.speed * throttle >= 0 ? 5 : 12);
      car.speed += Math.max(-change, Math.min(change, target - car.speed));
      const yaw = car.yaw - steer * Math.max(-1, Math.min(1, car.speed / 3)) * step * 1.35;
      const nx = Math.cos(yaw), nz = -Math.sin(yaw);
      const x = car.x + nx * car.speed * step, z = car.z + nz * car.speed * step;
      const other = obstacle(car, x, z, yaw);
      if (other) {
        const sign = Math.sign(car.speed);
        const u = motion(car.y, nx * car.speed, nz * car.speed);
        const source = { x: car.x, z: car.z, driven: true, material: car.material, motion: u };
        if (shove(source, other, sign * nx, sign * nz, reduced)) {
          // A parked car or trunk may have to return where the driver later stops.
          if (departure?.car === car) { bodies.remember(car, departure); }
          car.speed = u.vx * nx + u.vz * nz;
          continue;
        }
        car.speed = 0;
        bodies.step(left);
        break;
      }
      Object.assign(car, { x, z, yaw });
    }
    Object.assign(walk, world(car.x, car.z), { yaw: car.yaw + angle + Math.PI / 2 });
    car.y = ground(car.x, car.z);
  }
  // Keep the translated layout where possible. A clear destination alone
  // can be on the far side of a wall, so also check the path to it.
  function footholds(walk) {
    const start = local(walk.x, walk.z), taken = new Map();
    let cells;
    return (body, x, z, radius) => {
      const last = taken.get(body);
      if (last && last.x === x && last.z === z) { return last.point; }
      taken.delete(body);
      const target = local(x, z);
      function fits(p) {
        if (Math.hypot(p.x - start.x, p.z - start.z) < radius + 0.45) { return false; }
        for (const other of taken.values()) {
          if (Math.hypot(p.x - other.at.x, p.z - other.at.z) < radius + other.radius) { return false; }
        }
        return clear(p.x, p.z, radius) && !life?.onRoad(p.x, p.z, radius + 0.4);
      }
      const dx = target.x - start.x, dz = target.z - start.z;
      const steps = Math.ceil(Math.hypot(dx, dz) / 0.35);
      let at = fits(target) ? target : null;
      for (let i = 1; at && i < steps; i++) {
        if (!clear(start.x + dx * i / steps, start.z + dz * i / steps)) { at = null; }
      }
      if (!at) {
        cells ??= neighbourhood(start, clear, 0.5);
        let best = Infinity;
        for (const p of cells) {
          const cost = (p.x - target.x) ** 2 + (p.z - target.z) ** 2;
          if (cost < best && fits(p)) { at = p; best = cost; }
        }
      }
      at ??= start;
      const point = world(at.x, at.z);
      taken.set(body, { x, z, at, point, radius });
      return point;
    };
  }
  function landing(car, people = []) {
    for (const side of [1.6, -1.6, 2.3, -2.3, 3, -3, 0]) {
      for (const along of side ? [0, 1, -1, 2, -2] : [2.9, -2.9]) {
        const p = rotate(along, side, car.yaw);
        const x = car.x + p.x, z = car.z + p.z;
        const spot = world(x, z);
        if (walkable(spot.x, spot.z) && accessible(x, z, car) &&
            !people.some(o => distance(x, z, o) < 0.5) &&
            !things.some(o => distance(x, z, o) < 0.5)) { return spot; }
      }
    }
    return null;
  }
  // The area map's ground (real-map.js), in site-local metres. It is made anew
  // when the town, the grid of a real place or a hall arrives.
  function plan() {
    if (!chart || chart.loaded !== loaded || chart.count !== items.length) {
      const more = loaded ? range : 0;
      chart = terrain ? terrain.ground && { loaded, count: items.length, items, home, ...terrain.ground }
        : { loaded, count: items.length, items, home, plazaR, parkX, parkZ, quayZ, fountain, trees, hedges, blocks,
          bounds: [-parkX - more, quayZ - 1.6, parkX + more, parkZ + more] };
    }
    return chart;
  }
  return { local, world, angle, items, plan, course, sight, leafy, town, add, nearby, walkable, crossing, onRoad, open, reach, floor, drive, landing, footholds,
    grow, bodies, stepWalk, carry, beside, updateLife, hideLife, furnish, dispose, ground,
    navigation, prepare, restoreDistant, goals,
    get ready() { return loaded; },
    get life() { return life; },
    // `who` drives from now on, instead of anybody who did (real-cars.js `driven`)
    board(car, who = true) {
      const { x, z, y, yaw } = car;
      car.material ??= VEHICLE;
      departure = { car, x, z, y, yaw, speed: 0 };
      life?.displaced.delete(car);
      car.speed = 0;
      index(car, false);
      if (car.body) { car.body.driven = who; }
    },
    park(car) {
      driver = driven = departure = null;
      car.speed = 0;
      index(car, true);
      if (car.body) { car.body.driven = false; }
    },
  };
}
