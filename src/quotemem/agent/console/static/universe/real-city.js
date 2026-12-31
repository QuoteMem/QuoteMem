/* Collision, directions and actions share site-local metres. Only the
   terrain boundary and the player use the graph's rotated axes. */
import { FREE, lane, streetLife, directions, trail } from "./real-life.js";
import { kerbSlots, survey } from "./real-streets.js";
import { VEHICLE, WOOD, contact, motion, flight, TAKEOFF, createBodies,
  PUSH_OFF, CYCLE } from "./real-bodies.js";
import { brokenTrunk } from "./real-trunk.js";
import { HEAD, STEP, STREET_VIEW, sightLimit, surfaces } from "./real-solid.js";
import { boundary, markEdge } from "./real-edge.js";
import { CAR, carTop, lookOf, pitchCar } from "./real-cars.js";
import { passage } from "./real-ride.js";
import { pickup } from "./real-pickup.js";
import { BIKE, makeBike, parkBikes, bikeFrame } from "./real-bikes.js";
import { pedal } from "./real-cycle.js";
import { createTrips } from "./real-trips.js";
import * as THREE from "./three.js";

function rotate(x, z, yaw) {
  const c = Math.cos(yaw), s = Math.sin(yaw);
  return { x: x * c + z * s, z: z * c - x * s };
}
function distance(x, z, item) {
  if (item.instance) { return Math.hypot(x - item.x, z - item.z) - item.w; }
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

function layout(home, ground, surface, add, people, plan, strikes) {
  // People need room at each spot but can move out of the way on the walk there.
  const cells = neighbourhood(home, ground);
  const clear = (x, z, r) => ground(x, z, r) &&
    !people.some(p => Math.hypot(x - p.x, z - p.z) < r + 0.35);
  const cars = [], seats = [], places = [];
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
  const streets = plan?.grid ? survey(plan, home, clear, lane)
    : { routes: [], kerbs: [], ground: cells, area: 1 };
  const arc = {};
  const onLane = (x, z, r) => streets.routes.some(path => {
    path.beside(x, z, arc);
    return arc.off < r;
  });
  function park(p, yaw, empty) {
    for (const along of chassis) {
      const x = p.x + Math.cos(yaw) * along, z = p.z - Math.sin(yaw) * along;
      if (!clear(x, z, 1.1) || onLane(x, z, 1.25)) { return; }
    }
    if (strikes({ ...p, yaw, w: CAR.long, d: CAR.wide }, p.x, p.z, yaw)) { return; }
    const y = surface(p.x, p.z);
    if (!Number.isFinite(y)) { return; }
    places.push({ x: p.x, z: p.z, yaw });
    return empty ? null : add("car", p.x, p.z, yaw, CAR.long, CAR.wide, { y });
  }
  let seed = 604;
  const random = () => (seed = Math.imul(seed, 1664525) + 1013904223 >>> 0) / 4294967296;
  // Some places stay free, for those who come to park (real-trips.js).
  for (const { x, z, yaw } of streets.bays ?? []) {
    const car = park({ x, z }, yaw, random() >= 0.66);
    if (car) { cars.push(car); }
  }
  for (const kerb of streets.bays ? [] : streets.kerbs) {
    kerbSlots(kerb.length, random, u => {
      const car = park(kerb.at(u), kerb.yaw);
      if (car) { cars.push(car); }
    });
  }
  for (const kerb of streets.bays ? [] : streets.kerbs) { // and the gaps between them
    for (let u = 7.5; u < kerb.length - 7.5; u += 0.9) {
      const p = kerb.at(u);
      if (places.every(o => gap(o, p) > 5.6)) { park(p, kerb.yaw, true); }
    }
  }
  // A compact place with no usable kerb can still have a car on its open paving.
  if (!cars.length) { place(cars, 1, 0, 11, 3.8, p => {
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
      const car = park(p, yaw);
      if (car) { return car; }
    }
  }); }
  place(seats, 6, 15, 6, 1.8, p => {
    if (!clear(p.x, p.z, 1.2) || onLane(p.x, p.z, 1.6)) { return; }
    for (const car of cars) {
      const q = rotate(p.x - car.x, p.z - car.z, -car.yaw);
      if (q.x > -3 && q.x < 6 && Math.abs(q.z) < 3) { return; }
    }
    const y = surface(p.x, p.z);
    if (Number.isFinite(y)) {
      return add("seat", p.x, p.z, facing(p), 0.95, 0.29, { y, height: y + 0.47 });
    }
  });
  return { cars, seats, streets, places };
}

function district({ site, shade, angle, props = [], trees = [], hedges = [],
  fountain, plazaR, parkX, parkZ, quayZ, terrain, fleet, unitBench }) {
  const local = (x, z) => rotate(x, z, -angle);
  const world = (x, z) => rotate(x, z, angle);
  const stonework = terrain?.stonework ?? surfaces();
  const items = [], crowns = [], districts = new Map();
  const places = []; // where a car may stand at the kerb, whether one does or not
  const home = { kind: "home", x: 0, z: 0 };
  const range = 176;
  function townBounds(extra) {
    return [-parkX - extra, quayZ - 1.6, parkX + extra, parkZ + extra];
  }
  let perimeter = terrain ? null : boundary({ bounds: townBounds(range) });
  function edge() {
    if (!perimeter && terrain.gridReady) {
      const plan = terrain.ground;
      if (plan?.grid || plan?.limits) { perimeter = boundary(plan); }
    }
    return perimeter;
  }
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
    // Vehicles move, so they block by their own frame. A bench blocks by its drawn faces.
    const marker = Boolean(kind) && kind !== "car" && kind !== "bike";
    const item = { kind, x, z, yaw, w, d, marker, ...extra };
    if (kind === "bike") { item.material = CYCLE; }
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
    }
  }
  function table(x, z, yaw, gap, height) {
    for (const side of [-1, 1]) {
      const p = rotate(0, side * gap, yaw);
      add("seat", x + p.x, z + p.z, side > 0 ? yaw + Math.PI : yaw, 0.22, 0.22, { height });
    }
  }
  const roots = new WeakMap();
  // Use the trunk section of the actual bark, without roots, branches or leaves.
  function grow(p, instance, height) {
    if ((!terrain && !inRange(p.x, p.z, -1)) || roots.has(p)) { return roots.get(p); }
    const pos = instance.tp.lods?.[0].bark.attributes.position;
    const v = new THREE.Vector3();
    let radius = 0;
    if (pos) {
      for (let i = 0; i < pos.count; i++) {
        v.fromBufferAttribute(pos, i).applyMatrix4(instance.m);
        const y = v.y - instance.y;
        if (y > 0.05 && y < 1) { radius = Math.max(radius, Math.hypot(v.x - p.x, v.z - p.z)); }
      }
    }
    radius ||= Math.min(0.24, height * 0.024);
    const tree = add(null, p.x, p.z, 0, radius, radius, { instance, height, material: WOOD });
    roots.set(p, tree);
    crowns.push(tree);
    return tree;
  }
  function inRange(x, z, r) {
    const outline = edge();
    return !outline || outline.distance(x, z, r) > 0;
  }
  // Every car is one of the fleet's (real-cars.js), which reads where the item stands.
  function show(car, seed, look) {
    const style = lookOf(seed);
    car.design = style.design;
    if (car.kind === "car" || look?.driven) { car.material = VEHICLE; }
    if (terrain && car.kind === "car") { pitchCar(car, ground); }
    car.body = fleet?.add(car, { ...style, ground: terrain && ground, ...look });
    return car;
  }
  const supportAt = terrain ? surface : ground;
  function bikeAt(x, z, yaw, bike) {
    return makeBike(bike ? (kind, x, z, yaw, w, d, pose) => {
      index(bike, false);
      Object.assign(bike, { x, z, yaw }, pose);
      index(bike, true);
      return bike;
    } : add, supportAt, x, z, yaw);
  }
  function parking(people, things) {
    const beside = (x, z, r) => clear(x, z, r) && !life?.onRoad(x, z, r + 0.1);
    const bikes = parkBikes({ items, add, ground: supportAt, strikes,
      clear: beside, home, terrain, people, things });
    if (bikes.length) { goals?.push("bike"); }
  }
  // Twin grids arrive asynchronously. Build once at the first walk (also
  // after restoring a saved walk), then keep cars where the player parks.
  const furniture = [], square = [];
  let personal = null, bicycle = null, requested = null;
  let laid = 0, wanted = 0; // the square's own cars and benches: how much of them shows, and is to
  const goals = terrain ? [] : null, matrix = new THREE.Matrix4();
  // A moved object or a restored walk may occupy the same spot as a late arrival.
  function escape(p, free) {
    const outside = !inRange(p.x, p.z, 0.35);
    if (outside) {
      p = edge().inside(p.x, p.z, 0.5);
      if (free(p.x, p.z)) { return p; }
    }
    for (let i = 1; i <= 128; i++) {
      for (let k = 0; k < 24; k++) {
        const a = k * Math.PI / 12;
        const x = p.x + i * 0.25 * Math.sin(a), z = p.z + i * 0.25 * Math.cos(a);
        if (free(x, z)) { return { x, z }; }
      }
    }
    // The closest stretch of the limit can be entirely inside a building.
    if (outside) {
      for (let i = 0; i < 32; i++) {
        const x = home.x + (p.x - home.x) * i / 32;
        const z = home.z + (p.z - home.z) * i / 32;
        if (free(x, z)) { return { x, z }; }
      }
    }
    return null;
  }
  function release(walk, people) {
    const p = local(walk.x, walk.z);
    if ((walk.air || walk.support) && inRange(p.x, p.z, 0.32)) { return; }
    const inside = (x, z) => stonework.inside(x, z, ground(x, z), true);
    const pose = walk.posture;
    const fits = (x, z, height, r) => walkable(x, z, true, null, { height }, r);
    const room = pose?.depth ? pose.fits(walk.x, walk.z, walk.yaw, fits)
      : walkable(walk.x, walk.z, true);
    if (room && !inside(p.x, p.z)) { return; }
    const spot = escape(p, (x, z) => {
      const q = world(x, z);
      return walkable(q.x, q.z) && !inside(x, z) &&
        !people.some(o => Math.hypot(x - o.x, z - o.z) < 0.8);
    });
    if (spot) {
      const q = world(spot.x, spot.z);
      if (walk.put) { walk.put(q.x, q.z); } else { Object.assign(walk, q); }
    }
  }
  let walked = 0, drivenAt = 0;
  // `things`: the memory web's tables and signs. They fade as a walk begins and find
  // new places when it ends, so only what is set up now keeps off them.
  function prepare(walk, people = [], things = []) {
    requested = null;
    trips?.clear();
    if (bodies.changed) { bodies.restore(); }
    if (!terrain || terrain.gridReady) {
      release(walk, people);
      walked = stonework.count;
    }
    wanted = 1;
    if (!terrain || loaded || !terrain.gridReady) { return; }
    const start = local(walk.x, walk.z);
    if (!terrain.ground?.ways || boundary({ ...terrain.ground, ways: null }).distance(start.x, start.z, 1) > 0) {
      Object.assign(home, start);
    }
    const vacant = (x, z, r) => clear(x, z, r) && !things.some(o => distance(x, z, o) < r);
    const { cars, seats, streets, places: kerbs } = layout(home, vacant, surface, add, people, terrain.ground, strikes);
    places.push(...kerbs);
    terrain.season?.district(streets);
    cars.forEach((car, i) => square.push(show(car, i, { shown: 0 })));
    if (cars.length) { goals.push("car"); }
    if (seats.length) {
      goals.push("seat");
      const material = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.78, alphaHash: true, opacity: 0 });
      if (terrain.season) { terrain.air(material, "bench"); }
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
      stonework.mesh(mesh, { base: Math.min(...seats.map(o => o.y)) });
      for (const part of shadow ? [mesh, shadow] : [mesh]) {
        part.computeBoundingSphere();
        part.visible = false;
        site.add(part);
        furniture.push(part);
      }
    }
    const tips = [...goals, "home"];
    life = streetLife({ survey: streets, tips, clear, people, home, ground, strikes });
    mouths = streets.mouths;
    parking([...people, ...life.walkers], things);
    goals.push("person", "home");
    setOff();
    life.cars.forEach((car, i) => square.push(show(car, i, { driven: true, shown: 0 })));
    loaded = true;
  }
  function town(kit, meshes, slices) {
    const queue = slices ? [] : null;
    const width = parkX + range + STREET_VIEW;
    const area = new THREE.Box3(new THREE.Vector3(-width, -Infinity, quayZ - STREET_VIEW),
      new THREE.Vector3(width, Infinity, parkZ + range + STREET_VIEW));
    for (const mesh of meshes) { stonework.mesh(mesh, { queue, area }); }
    if (queue) {
      return slices(queue.length, 5, i => queue[i]()).then(() => openTown(kit, meshes));
    }
    openTown(kit, meshes);
  }
  function openTown(kit, meshes) {
    blocks = kit.streets;
    for (const block of kit.streets) {
      const [x, z] = block.corners[0];
      if (inRange(x, z, -50)) { cells(x, z, 40, (cell) => cell.blocks.push(block)); }
    }
    kit.cars.forEach(([x, z, yaw, seed]) => {
      const car = { x, z, yaw, w: CAR.long, d: CAR.wide };
      if (inRange(x, z, -3)) {
        // A car across the boundary still blocks the pavement.
        const fits = edge().fits(car, x, z, yaw) && townChassis.every(a =>
          inRange(x + a * Math.cos(yaw), z - a * Math.sin(yaw), townRadius));
        if (fits) { places.push({ x, z, yaw }); }
        show(add(fits ? "car" : null, x, z, yaw, car.w, car.d), seed);
      } else { show(car, seed); }
    });
    for (const mesh of meshes) {
      // Interaction positions are independent of the physical shape.
      if (mesh.name !== "town-benches" && mesh.name !== "town-cafes") { continue; }
      for (let i = 0; i < mesh.count; i++) {
        mesh.getMatrixAt(i, matrix);
        const e = matrix.elements, x = e[12], z = e[14], yaw = Math.atan2(e[8], e[0]);
        if (!inRange(x, z, -3)) { continue; }
        if (mesh.name === "town-benches") {
          add("seat", x, z, yaw + Math.PI, 0.95, 0.29, { height: 0.58 });
        } else if (mesh.name === "town-cafes") {
          table(x, z, yaw, 0.48, 0.59);
          const p = rotate(0, 1.45, yaw);
          add("coffee", x + p.x, z + p.z, yaw, 1, 0.1);
        }
      }
    }
    loaded = true;
    if (site) {
      // The traffic lanes follow the road at zero, outside the raised pavements.
      life = streetLife({ streets: kit.streets, crossings: kit.crossings,
        parkX, parkZ, quayZ, clear, inRange,
        strikes: (car, x, z, yaw) => stonework.car(car, x, z, yaw, 0) });
      life.cars.forEach((car, i) => show(car, i, { driven: true }));
      parking(life.walkers);
      setOff();
    }
  }
  // Passers-by who drive off, and drivers who park. None at the edge, where the traffic comes from
  // unless its lanes say where they leave.
  let trips = null, host = null;
  function setOff() {
    const edge = life.lanes.some(lane => lane.away) ? 2 : 20;
    trips = createTrips({ life, items, places: places.filter(p => inRange(p.x, p.z, edge)), local, angle,
      clear, room, footing, supportAt, obstacle, relocate, index, bodies, clearFor, escape,
      host: who => host ? host(who) : { sit() {} } });
  }
  function clear(x, z, r = 0.32, passing = false, ignore = null, path = null) {
    if (!passing && !inRange(x, z, r)) { return false; }
    if (terrain) {
      const p = world(x, z);
      if (!terrain.clear(p.x, p.z, Math.max(0.35, r), true)) { return false; }
    } else {
      if (!loaded && (Math.abs(x) > parkX || z > parkZ)) { return false; }
    }
    if (!path?.vehicle) {
      const y = path?.y ?? (passing && !terrain ? 0 : ground(x, z));
      if (stonework.hits(x, z, y, r, path?.from, null, path?.step, path?.height) ||
          (!path && !passing && stonework.inside(x, z, y))) { return false; }
    }
    const cell = near(x, z);
    if (!cell) { return true; }
    // The town's blocks have hollow interiors behind the drawn fronts.
    for (const block of cell.blocks) {
      if (block.walls && inside(x, z, block.walls)) { return false; }
    }
    for (const o of cell.objects) {
      if (o.marker || Math.abs(x - o.x) > r + o.w + o.d ||
          Math.abs(z - o.z) > r + o.w + o.d) { continue; }
      if (distance(x, z, o) < r && !ignore?.(o)) { return false; }
    }
    return true;
  }
  // Sweep the eye up to the first face. The coarse roof grid can put both sides
  // of a shop window in the same cell as the player.
  function sight(x, z, dx, dz, view) {
    if (terrain && !view) { return 1; }
    const start = local(x, z), delta = local(dx, dz);
    const span = Math.hypot(dx, dz);
    const steps = view ? Math.ceil(Math.min(100, Math.hypot(span, view.dy)) * 4)
      : Math.ceil(Math.min(100, span) * 2);
    let limit = view?.anticipate && !view.bend
      ? stonework.sight(start.x, view.y, start.z, delta.x, view.dy, delta.z) : 1;
    if (view?.bend && span > 0) {
      const test = o => {
        const ax = o.x - start.x, az = o.z - start.z;
        const d = (ax * delta.x + az * delta.z) / span;
        if (d < 1.25 || d > span + 0.45 || view.y + view.dy * d / span > view.ground + 2) {
          return;
        }
        if (Math.abs(az * delta.x - ax * delta.z) < span * 0.43) {
          const near = Math.min(1, (d - 0.45) / span);
          limit = Math.min(limit, 1 - view.bend * (1 - near));
        }
      };
      for (const o of view.people) { test(o); }
      for (const o of life?.visible || []) { if (o.shown) { test(o); } }
    }
    const from = { ...start };
    function blocked(t) {
      const a = start.x + delta.x * t, b = start.z + delta.z * t;
      const h = view.y + view.dy * t;
      if (terrain && view.bend && inRange(a, b, 0.1) &&
          !terrain.clear(x + dx * t, z + dz * t, 0.1, true)) { return true; }
      // An eye looking in from beyond the paving is still above street level.
      const level = terrain ? terrain.pavement?.(a, b) : ground(a, b);
      return h < (Number.isFinite(level) ? level : view.ground) + 0.18 ||
        stonework.hits(a, b, h, 0.12, from, null, -0.14, 0.14);
    }
    for (let i = 1; i <= steps; i++) {
      if (i / steps > limit) { break; }
      const a = start.x + delta.x * i / steps, b = start.z + delta.z * i / steps;
      if (view && blocked(i / steps)) {
        let free = (i - 1) / steps, stop = i / steps;
        for (let j = 0; j < 6; j++) {
          const mid = (free + stop) / 2;
          if (blocked(mid)) { stop = mid; } else { free = mid; }
        }
        return free;
      }
      from.x = a; from.z = b;
      const cell = near(a, b);
      if (!cell) { continue; }
      for (const block of cell.blocks) {
        if (block.walls && inside(a, b, block.walls, 0.2)) { return (i - 1) / steps; }
      }
      for (const item of cell.objects) {
        if (view?.anticipate && item.material === WOOD && !item.fall && span > 0) {
          const x = item.x - start.x, z = item.z - start.z;
          const along = (x * delta.x + z * delta.z) / span;
          const side = Math.abs(x * delta.z - z * delta.x) / span;
          const gap = Math.max(0, side - item.w - 0.18);
          limit = Math.min(limit, sightLimit(span, along - item.w, gap) / span);
        }
        if ((item.kind === "library" || item.kind === "clock") && distance(a, b, item) < 0.1) { return (i - 1) / steps; }
      }
    }
    return limit;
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
  function walkable(x, z, staticOnly = false, riding = null, path = null, r = 0.32) {
    const p = local(x, z);
    if (!clear(p.x, p.z, r, false, riding && (o => o === riding), path)) { return false; }
    if (!life || staticOnly) { return true; }
    return !life.cars.some(o => o !== riding && Math.abs(o.x - p.x) < 3 && Math.abs(o.z - p.z) < 3
      && distance(p.x, p.z, o) < r) &&
      !life.visible.some(o => o.shown && tooClose(o, p.x, p.z));
  }
  function tooClose(o, x, z) {
    return Math.hypot(x - o.x, z - o.z) < (o.motion ? o.r + 0.32 : 0.58);
  }
  // A door must be clear across its arc. Keep the chassis in the test for the
  // steps up to it, and ignore only that chassis when checking its own panels.
  function room(vehicle, people, replacing, who) {
    const near = o => Math.abs(o.x - vehicle.x) < 9 && Math.abs(o.z - vehicle.z) < 9;
    const fixed = people.filter(near);
    const cars = life?.cars.filter(o => o !== vehicle && near(o));
    const walkers = life?.walkers.filter(o => o !== who && near(o));
    const own = o => o === vehicle || o === replacing;
    // A falling rider starts over the frame. A pedestrian must go around it.
    return (x, z, r, panel) => (panel || vehicle.riding || distance(x, z, vehicle) >= r) &&
      clear(x, z, r, false, own) &&
      !fixed.some(o => distance(x, z, o) < r + 0.12) &&
      !cars?.some(o => distance(x, z, o) < r + 0.18) &&
      !walkers?.some(o => Math.hypot(x - o.x, z - o.z) < r + o.r);
  }
  // Remember the point in the car's own frame, including on a bend.
  const ledge = {};
  function tread(x, z, y) {
    // A shoe bridges a narrow gap between slats, but cannot balance past an edge.
    const at = (a, b) => stonework.top(a, b, y + 0.02, null, true);
    const centre = at(x, z);
    if (Number.isFinite(centre)) { return centre; }
    const r = 0.045;
    return Math.max(Math.min(at(x - r, z), at(x + r, z)),
      Math.min(at(x, z - r), at(x, z + r)));
  }
  function standOn(walk, car, p, y) {
    walk.support = car;
    if (!car) { walk.lift = 0; return; }
    if (car === ledge) { walk.lift = y - ground(p.x, p.z); return; }
    walk.shoe = rotate(p.x - car.x, p.z - car.z, -car.yaw);
    walk.heading = car.yaw;
    walk.deckX = car.x; walk.deckZ = car.z;
    walk.lift = carTop(car, p.x, p.z, 0.001) - ground(p.x, p.z);
  }
  function carry(walk) {
    const car = walk.support;
    if (!car || car === ledge ||
        (walk.deckX === car.x && walk.deckZ === car.z && walk.heading === car.yaw)) {
      return;
    }
    walk.deckX = car.x; walk.deckZ = car.z;
    const d = rotate(walk.shoe.x, walk.shoe.z, car.yaw);
    const x = car.x + d.x, z = car.z + d.z;
    if (!inRange(x, z, 0.35)) {
      // Through traffic keeps going. Step down before the deck leaves the walk.
      const safe = landing(car, crowd) || walk.takeoff;
      if (safe) { walk.put(safe.x, safe.z); }
      return;
    }
    Object.assign(walk, world(x, z));
    walk.yaw += car.yaw - walk.heading;
    walk.heading = car.yaw;
    walk.lift = carTop(car, x, z, 0.001) - ground(x, z);
  }
  function beside(walk, people) {
    if (!walk.support && !walk.air) {
      const pose = walk.posture;
      if (pose?.active && !walkable(walk.x, walk.z, false, null, { height: pose.standing })) {
        return pose.safe || walk;
      }
      return walk;
    }
    const car = walk.support || walk.over;
    const safe = car && car !== ledge && landing(car, people);
    return { ...(safe || walk.takeoff), yaw: walk.yaw };
  }
  function followHeight(walk, dt, reduced) {
    const lift = walk.lift || 0, last = walk.follow || 0;
    walk.follow = reduced ? 0 : Math.abs(lift - last) < 0.001 ? lift
      : last + (lift - last) * (1 - Math.exp(-8 * dt));
  }
  function stepWalk(walk, dt, gait, push, people, jump, reduced) {
    const p = local(walk.x, walk.z);
    if ((walked !== stonework.count || !inRange(p.x, p.z, 0.32)) &&
        (!terrain || terrain.gridReady)) {
      release(walk, people);
      Object.assign(p, local(walk.x, walk.z));
      walked = stonework.count;
    }
    walk.landing = reduced ? 0 : Math.max(0, (walk.landing || 0) - dt);
    const pose = walk.posture;
    const changing = (pose?.active && (pose.want !== pose.depth || push.run || pose.motion > 0.001))
      || (push.strafe && walk.yaw !== push.view + Math.PI);
    if (!changing && !jump && !walk.air && !walk.moving && !walk.spin &&
        walk.look === null && !push.across && !push.forward) {
      if (walk.follow || walk.lift) { followHeight(walk, dt, reduced); }
      return;
    }
    // Leave conversation space ahead of the eyes, keeping the gaps between
    // neighbours open on either side.
    const front = push.strafe && people.length && rotate(0, -0.5, push.view - angle);
    const free = (x, z) => {
      if (!people.length && !life?.visible.length) { return true; }
      const p = local(x, z), at = local(walk.x, walk.z);
      if (life?.visible.some(o => o.shown && Math.hypot(o.x - p.x, o.z - p.z) <
          Math.min(o.r + 0.34, Math.hypot(o.x - at.x, o.z - at.z)))) { return false; }
      return !people.some(o => {
        const room = !o.kind ? 0.45 : o.sub?.body.walk.v > 0.3 ? 0.95 : 0.62;
        const dx = o.x - p.x, dz = o.z - p.z;
        const gap = Math.hypot(dx, dz);
        if (gap < room && gap < Math.hypot(o.x - at.x, o.z - at.z)) { return true; }
        if (!front || !o.kind || gap >= 1.12) { return false; }
        const x = o.x - front.x, z = o.z - front.z;
        return Math.hypot(x - p.x, z - p.z) < Math.min(0.62, Math.hypot(x - at.x, z - at.z));
      });
    };
    const level = () => ground(p.x, p.z);
    const path = { from: p, y: walk.support ? level() + walk.lift : undefined };
    const room = (x, z, height = pose?.standing, r) => {
      path.height = height;
      return walkable(x, z, false, walk.support, path, r) && free(x, z);
    };
    if (pose?.active && !walk.air) {
      if (jump || push.run) { pose.want = 0; jump = false; }
      if (!walk.support && (!pose.safe || room(walk.x, walk.z))) {
        pose.safe = { x: walk.x, z: walk.z, yaw: walk.yaw };
      }
      pose.settle(dt, reduced, depth => pose.fits(walk.x, walk.z, walk.yaw, room, depth));
    }
    const fits = pose?.depth ? (x, z, yaw = walk.yaw) => pose.fits(x, z, yaw, room) : room;
    if (!jump && !walk.air && !walk.support) {
      walk.step(dt, gait, push, fits);
      if (walk.follow) { followHeight(walk, dt, reduced); }
      return;
    }
    const launch = (vy) => {
      if (!walk.support) { walk.takeoff = { x: walk.x, z: walk.z }; }
      const heading = walk.travel ?? walk.yaw;
      const v = local(Math.sin(heading) * walk.v, Math.cos(heading) * walk.v);
      walk.air = motion(level() + (walk.lift || 0), v.x, v.z, vy);
      walk.air.jumping = vy > 0;
      walk.air.lead = walk.legs.phase < 0.5 ? -1 : 1;
      walk.air.drive = Math.min(1, walk.v / 4);
      walk.landing = 0;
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
      if (!car) { release(walk, people); return; }
      const d = rotate(at.x - car.x, at.z - car.z, -car.yaw);
      if (Math.abs(d.x) - car.w > Math.abs(d.z) - car.d) {
        d.x = Math.sign(d.x) * (car.w + 0.33);
      } else { d.z = Math.sign(d.z) * (car.d + 0.33); }
      const edge = rotate(d.x, d.z, car.yaw), q = world(car.x + edge.x, car.z + edge.z);
      const safe = walkable(q.x, q.z) && free(q.x, q.z) ? q : landing(car, people);
      Object.assign(walk, safe || walk.takeoff);
    }
    const carries = o => contact(null, o, 0, 0, true) === "carry";
    function deck(x, z, y, margin = 0) {
      let top = -Infinity, on = null;
      function test(o) {
        if (!carries(o)) { return; }
        if (Math.abs(x - o.x) > 4 || Math.abs(z - o.z) > 4) { return; }
        const t = carTop(o, x, z, margin);
        if (t > top && t <= y + 0.02) { top = t; on = o; }
      }
      const cell = near(x, z);
      if (cell) { for (const o of cell.objects) { test(o); } }
      cars?.forEach(test);
      return on;
    }
    function sweep(u, h, rise) {
      const x = p.x + u.vx * h, z = p.z + u.vz * h;
      const high = o => carries(o) &&
        (u.y >= carTop(o, x, z, 0.65) - 0.02 ||
         distance(x, z, o) > distance(p.x, p.z, o));
      const q = world(x, z);
      const path = { from: p, y: u.y, step: 0.02, height: pose?.standing };
      if (clear(x, z, 0.32, false, high, path) && free(q.x, q.z) &&
          !cars?.some(o => distance(x, z, o) < 0.32 && !high(o)) &&
          !life?.visible.some(o => o.shown && tooClose(o, x, z))) {
        p.x = x; p.z = z;
        Object.assign(walk, q);
      }
      // Horizontal clearance does not catch a jump straight up under a canopy.
      const head = pose?.standing ?? HEAD;
      if (rise > 0 && stonework.hits(p.x, p.z, u.y, 0.32, null, null,
        head - 0.01, head + rise)) { u.vy = 0; }
      walk.over = deck(p.x, p.z, u.y);
      const floor = level();
      const top = tread(p.x, p.z, u.y);
      const body = walk.over ? carTop(walk.over, p.x, p.z) : -Infinity;
      if (top > Math.max(floor, body)) { walk.over = ledge; return top; }
      return Math.max(body, floor);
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
      const u = walk.air, first = u.age, x = walk.x, z = walk.z;
      if (reduced) { walk.air = null; }
      else { flight(walk, dt, push, angle, sweep); }
      if (u.jumping && !reduced) {
        const legs = walk.legs;
        const ground = Math.min(u.age, PUSH_OFF) - first;
        if (ground > 0) {
          const metres = Math.hypot(walk.x - x, walk.z - z);
          legs.step(ground, gait, metres * ground / (u.age - first), 0);
        }
        // Set up the next contact while the airborne pose controls the limbs.
        if (u.age > 0.22 && first < 0.55) {
          const k = Math.min(1, (u.age - Math.max(first, 0.22)) / (0.55 - Math.max(first, 0.22)));
          const target = u.lead > 0 ? 0.94 : 0.44;
          legs.phase = (1 + legs.phase + k * ((1.5 + target - legs.phase) % 1 - 0.5)) % 1;
          const shares = gait.shares(Math.hypot(u.vx, u.vz));
          legs.shares = shares.map((v, i) => v * k + (legs.shares[i] || 0) * (1 - k));
          legs.weight = legs.shares.reduce((sum, k) => sum + k, 0);
        }
      }
      if (walk.air) { walk.lift = u.y - level(); }
      else if (walk.over) { standOn(walk, walk.over, p, u.y); }
      else { dismount(); }
    } else {
      const support = walk.support;
      const y = path.y;
      walk.step(dt, gait, push, fits);
      if (support) {
        const end = local(walk.x, walk.z);
        const top = support === ledge ? tread(end.x, end.z, y + STEP - 0.02)
          : carTop(support, end.x, end.z);
        if (top >= y - STEP || (support !== ledge && Number.isFinite(top))) {
          standOn(walk, support, end, top);
        }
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
    if (routeEdge && !inRange(player.x, player.z, (driver?.w || 0) + 3.2)) {
      info.edge = true;
    }
    routeEdge = info.edge;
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
  const probe = new THREE.Vector3();
  function surface(x, z, slope) {
    return terrain.under(site.localToWorld(probe.set(x, 0, z)), slope);
  }
  function ground(x, z, slope) {
    if (terrain) {
      if (terrain.pavement && terrain.gridReady) {
        const h = terrain.pavement(x, z, slope);
        if (Number.isFinite(h)) { return h; }
      }
      const y = surface(x, z, slope);
      if (slope) { Object.assign(slope, local(slope.x, slope.z)); }
      return y ?? 0;
    }
    return near(x, z)?.blocks.some(b => inside(x, z, b.corners)) ? 0.11 : 0;
  }
  function updateLife(walk, people, held, dt, onFoot = true, passage) {
    driven = held?.kind === "car" ? held : null;
    driver = held?.kind === "bike" ? held : driven;
    crowd = people;
    const at = local(walk.x, walk.z);
    foot = onFoot && !driver && !walk.support ? at : null;
    if (foot) { foot.reach = walk.posture?.reach || 0; }
    if (!driven || driven.body?.door) { bodies.step(dt); }
    if (!life) { return []; }
    const v = walk.v || 0, go = v ? local(Math.sin(walk.yaw) * v, Math.cos(walk.yaw) * v) : { x: 0, z: 0 };
    const player = { ...at, vx: go.x, vz: go.z, riding: walk.support,
      reach: foot?.reach, passage };
    if (held?.kind === "bike") {
      player.vx = Math.cos(held.yaw) * held.speed;
      player.vz = -Math.sin(held.yaw) * held.speed;
      player.r = held.w;
    }
    if (onFoot) {
      trips.step(dt, { at, people, talking: held, taken: o => o === held || o === personal || o === bicycle ||
        o === passage?.vehicle || o === walk.support || o === requested?.vehicle || o.own ||
        (o === course.to && v > 0.3 && Math.hypot(o.x - at.x, o.z - at.z) < 15), // they are walking up to it
      near: (p, r) => (foot && Math.hypot(p.x - foot.x, p.z - foot.z) < r + 0.34 + foot.reach) ||
        (driver && distance(p.x, p.z, driver) < r + 0.18) });
    }
    life.step(dt, player, held?.kind === "car", people, held, onFoot, rejoin);
    for (const car of life.cars) {
      if (Boolean(car.away) !== Boolean(car.hidden)) { car.hidden = car.away; reveal(car); }
    }
    if (onFoot) { trips.roll(dt); }
    carry(walk);
    return life.visible;
  }
  let markings = null, mouths = [];
  // A car that turns round beyond the panels is out of sight.
  function reveal(car) { if (car.body) { car.body.shown = car.away ? 0 : laid; } }
  function furnish(dt) {
    if (wanted && loaded && !markings && site && edge()) {
      markings = markEdge(edge(), ground, terrain?.streetLevel, mouths);
      site.add(markings);
      furniture.push(markings);
      markings.visible = laid > 0;
      markings.material.opacity = laid;
    }
    if (laid === wanted) { return; }
    laid = Math.min(1, Math.max(0, laid + (wanted ? dt : -dt) / 0.5));
    square.forEach(reveal);
    for (const mesh of furniture) {
      if (mesh.material === shade) { mesh.visible = laid > 0.6; continue; }
      mesh.visible = laid > 0;
      mesh.material.opacity = laid;
    }
  }
  function hideLife() {
    wanted = 0;
    routeEdge = false;
    route = driven = driver = foot = null;
    marks?.show([]);
    trips?.clear();
    if (life) { life.visible.length = 0; }
  }
  function bringVehicle(walk, people, facing, reduced, bike = false) {
    const last = bike ? bicycle : personal;
    if (walk.air || walk.support || walk.posture?.active || last?.motion || driver ||
        terrain && !terrain.gridReady) { return false; }
    const here = local(walk.x, walk.z);
    const free = room(here, people, last);
    const open = (x, z, r) => free(x, z, r, true) && !life?.onRoad(x, z, r);
    const trial = { local, angle, footing, room: o => room(o, people, last) };
    const spot = pickup(here, facing - angle - Math.PI / 2, open, supportAt, o => {
      if (!bike) { o.design = last?.design ?? lookOf(3).design; }
      return !strikes(o, o.x, o.z, o.yaw) && accessible(here.x, here.z, o) &&
        passage(trial, o, people, walk);
    }, bike);
    if (!spot) { return false; }
    if (bike) {
      const brought = bikeAt(spot.x, spot.z, spot.yaw, bicycle);
      if (!brought) { return false; }
      bicycle = brought;
      bodies.forget(bicycle);
      life?.displaced.delete(bicycle);
    } else {
      if (!personal) {
        personal = show(add("car", spot.x, spot.z, spot.yaw, spot.w, spot.d, { y: spot.y }), 3);
        if (terrain) { square.push(personal); }
      } else {
        bodies.forget(personal);
        life?.displaced.delete(personal);
        index(personal, false);
        Object.assign(personal, spot, { speed: 0, impact: null });
        index(personal, true);
      }
      if (personal.body) {
        Object.assign(personal.body, spot, { driven: false, speed: 0, lock: 0, brake: 0,
          arriving: reduced ? 0 : 0.36 });
      }
    }
    requested = { ...here, vehicle: bike ? bicycle : personal };
    return true;
  }
  function dispose() {
    bodies.restore();
    marks?.dispose();
    markings?.material.map?.dispose();
    for (const mesh of furniture) {
      mesh.removeFromParent();
      mesh.dispose?.();
      if (mesh.material !== shade) { mesh.material.dispose(); }
      mesh.geometry.dispose();
    }
  }
  // A short distance can still put the other person across a wall.
  function accessible(x, z, target) {
    const dx = target.x - x, dz = target.z - z;
    const steps = Math.ceil(Math.hypot(dx, dz) / 0.35);
    if (terrain) {
      for (let i = 1; i < steps; i++) {
        const p = world(x + dx * i / steps, z + dz * i / steps);
        if (!terrain.clear(p.x, p.z, 0.15, true)) { return false; }
      }
    }
    // Stop just outside the thing being used, including a seat or the front of a hall.
    const t = target.marker ? Math.max(0, (distance(x, z, target) - 0.2) /
      (Math.hypot(dx, dz) || 1)) : 1;
    return !stonework.hits(x + dx * t, z + dz * t, ground(x, z), 0.08, { x, z });
  }
  let routeEdge = false;
  function nearby(walk, people, goal) {
    const { x, z } = local(walk.x, walk.z);
    let best = 2, action = null, destination = null, metres = Infinity;
    const friend = goal?.startsWith("person:") ? goal.slice(7) : null; // one person, by id
    function consider(o) {
      if (!o.kind || o.motion || o.returning || o.taken || o.busy || (o.body?.driven && !o.path) ||
          !inRange(o.x, o.z, 0)) { return; }
      const d = distance(x, z, o);
      if (d < best && accessible(x, z, o)) { best = d; action = o; }
    }
    function guide(o) {
      if (friend ? o.sub?.ent.id !== friend : o.kind !== goal) { return; }
      if (o.path || !inRange(o.x, o.z, 0)) { return; }
      const d = Math.hypot(o.x - x, o.z - z);
      if (d < metres) { metres = d; destination = o; }
    }
    const cell = near(x, z);
    if (cell) { for (const o of cell.objects) { consider(o); } }
    for (const o of people) { consider(o); guide(o); }
    if (life) {
      for (const o of life.cars) {
        if (!o.speed && Math.abs(x - o.x) < 5 && Math.abs(z - o.z) < 5) { consider(o); }
      }
      for (const o of life.visible) {
        if (!o.shown) { continue; }
        if (!action || best > 1.1) { consider(o); }
        if (goal === "person" && !people.length && inRange(o.x, o.z, 0)) {
          const d = Math.hypot(o.x - x, o.z - z);
          if (d < metres) { metres = d; destination = o; }
        }
      }
    }
    if (requested) {
      const o = requested.vehicle;
      if (Math.hypot(x - requested.x, z - requested.z) > 0.7) { requested = null; }
      else if (!o.motion && distance(x, z, o) < 2 && accessible(x, z, o)) {
        action = o;
      }
    }
    if (goal === "home") { guide(home); }
    else if (goal === "car" && personal) { guide(personal); }
    else if (goal === "bike" && bicycle) { guide(bicycle); }
    else { for (const o of items) { guide(o); } }
    const bearing = destination ? Math.atan2(destination.x - x, destination.z - z) + angle : 0;
    const margin = 2.6 + (driver?.w || 0);
    return { action, destination, metres, bearing, edge: !inRange(x, z, margin) };
  }
  // The same chassis sweeps under power, coasting after an impact or returning to a lane.
  const solid = {};
  const tyres = [-BIKE.base / 2, 0, BIKE.base / 2];
  let crowd = [], driver = null, foot = null, departure = null, guest = null;
  // The car leaves the traffic for good and stands where it is.
  function claim(car) {
    if (!car.trip) { bodies.forget(car); } // that one belongs in the place it was taken from
    life.release(car);
    if (car.body) { car.body.driven = false; }
    if (!items.includes(car)) { items.push(car); }
    index(car, true);
    life.displaced.add(car);
  }
  const vehicle = { vehicle: true };
  function strikes(car, x, z, yaw, y = ground(x, z)) {
    const outline = edge();
    return (outline && !outline.fits(car, x, z, yaw)) || stonework.car(car, x, z, yaw, y);
  }
  // still: only what stands there for good, and a little farther off than when it comes to it.
  function obstacle(car, x, z, yaw, sweep = true, still = false) {
    if (strikes(sweep ? car : { ...car, x, z, yaw }, x, z, yaw)) { return solid; }
    const c = Math.cos(yaw), s = Math.sin(yaw), c0 = Math.cos(car.yaw), s0 = Math.sin(car.yaw);
    const bike = car.kind === "bike", radius = (bike ? 0.36 : terrain ? 1.05 : townRadius) + (still ? 0.05 : 0);
    for (const along of bike ? tyres : terrain ? chassis : townChassis) {
      const a = x + along * c, b = z - along * s;
      const ax = car.x + along * c0, bz = car.z - along * s0;
      let hit = null;
      if (!clear(a, b, radius, false, o => {
        // Whatever it stands too close to, it may still pull away from.
        if (o === car || ((sweep || o.material) && distance(a, b, o) >= distance(ax, bz, o))) {
          return true;
        }
        hit = o.material ? o : null;
        return false;
      }, vehicle)) { return hit || solid; }
      if (still) { continue; }
      // A late arrival or a tight parking spot still allows pulling away.
      function meets(o, r) {
        if (o === car || Math.abs(o.x - a) > 4 || Math.abs(o.z - b) > 4) { return false; }
        const d = distance(a, b, o);
        return d < r && d < distance(ax, bz, o);
      }
      for (const o of crowd) { if (meets(o, bike ? 0.56 : 1.35)) { return solid; } }
      if (driver && meets(driver, 1.08)) { return solid; }
      if (foot && Math.hypot(a - foot.x, b - foot.z) <
          Math.min(1.48 + foot.reach, Math.hypot(ax - foot.x, bz - foot.z))) { return solid; }
      if (life) {
        // A car sliding or returning to its lane may be well outside the player's view.
        for (const o of car === driver ? life.visible : life.walkers) {
          const r = o.motion?.grounded ? o.r : 0.34;
          if ((o.shown || car !== driver) && meets(o, r + (bike ? 0.35 : 0.84))) { return o; }
        }
        for (const o of life.cars) { if (meets(o, bike ? 0.4 : 1.08)) { return o; } }
      }
    }
    return null;
  }
  const stands = o => (o.kind === "bike" || o.kind === "car") && !o.path;
  function relocate(o, x, z, yaw) {
    if (stands(o)) { index(o, false); }
    o.x = x; o.z = z; o.yaw = yaw;
    o.y = ground(x, z);
    if (terrain && o.kind === "car") { pitchCar(o, ground); }
    if (stands(o)) { index(o, true); }
  }
  // Something light, with a wall or a person right behind it.
  function pinned(o, nx, nz, deep = 4) {
    const next = obstacle(o, o.x + 0.04 * nx, o.z + 0.04 * nz, o.yaw);
    return Boolean(next) && !(deep && next.material?.loose && !pinned(next, nx, nz, deep - 1));
  }
  function shove(a, b, nx, nz, reduced) {
    const response = bodies.hit(a, b, nx, nz, reduced);
    if (response === "stop") { return false; }
    if (response === "break" && b.motion) { pose(b); }
    if (b.material.recovery && b.motion) {
      b.r = 0.82;
      b.y = b.motion.y = ground(b.x, b.z);
    }
    if (b.material.carries || b.material.loose) {
      life?.displaced.add(b);
      b.speed = 0;
    }
    trips?.struck(b, nx, nz);
    if (b.material.loose && pinned(b, nx, nz)) { return false; }
    return true;
  }
  function clearFor(o, x, z, r) {
    const hits = p => p !== o && distance(x, z, p) < r;
    return clear(x, z, r) && !(driver && hits(driver)) && !crowd.some(hits)
      && !(foot && Math.hypot(foot.x - x, foot.z - z) < r + 0.32 + foot.reach)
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
    for (let n = o.material.recovery || o.material.loose ? 3 : 6; n <= 12; n++) {
      for (const side of [1, -1]) {
        const x = o.x - side * n * 0.5 * u.vz / speed;
        const z = o.z + side * n * 0.5 * u.vx / speed;
        const free = o.material.recovery ? clearFor(o, x, z, 0.42)
          : !obstacle(o, x, z, o.yaw, false);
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
      terrain?.season?.tree(o, false);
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
    if (o.material.loose) {
      const c = Math.cos(o.yaw) * BIKE.base / 2, s = Math.sin(o.yaw) * BIKE.base / 2;
      const rise = supportAt(o.x + c, o.z - s) - supportAt(o.x - c, o.z + s);
      if (Math.abs(rise) < 0.32) { o.pitch = Math.atan2(rise, BIKE.base); }
      return;
    }
    if (o.material.recovery) {
      if (!inRange(o.x, o.z, 0.34)) {
        const free = escape(o, (x, z) => clearFor(o, x, z, 0.34));
        if (free) { Object.assign(o, free, { y: ground(free.x, free.z) }); }
      }
      o.path = o.way = null;
      o.origin = { x: o.x, z: o.z };
      o.roaming = true;
      o.wait = 0;
      o.turn = 2;
      o.yaw = o.motion.heading;
      o.r = 0.34;
      return;
    }
    if (o.path) {
      const at = {};
      o.path.beside(o.x, o.z, at, Infinity);
      o.s = at.s + 4;
      o.returning = o.path.at(o.s);
    }
  }
  function reset(o, original) {
    if (o.material.pivot) {
      if (o.fall) {
        if (o.crown) { index(o.crown, false); o.crown = null; }
        o.fall.restore();
        terrain?.season?.tree(o, true);
        o.fall = null;
        index(o, true);
        terrain?.refreshTrees?.();
      }
      return;
    }
    if (stands(o)) { index(o, false); }
    life?.displaced.delete(o);
    Object.assign(o, original, { returning: null });
    if (o.material.recovery) { o.roaming = false; o.r = 0.34; }
    if (stands(o)) {
      index(o, true);
      if (o.body) { o.body.driven = false; }
    }
  }
  const bodies = createBodies({ move, ground, finish, reset, pose });
  // A road can clear early only when both ends of the move are entirely out of sight.
  function restoreDistant(walk, visible) {
    const here = local(walk.x, walk.z);
    bodies.restore((o, original) => {
      if (o === driver || o === walk.support || o === personal || o.trip) { return false; }
      const r = o.height || (o.material.carries ? 3 : 1.5);
      const hidden = p => Math.hypot(p.x - here.x, p.z - here.z) > 55 + r &&
        !visible(world(p.x, p.z), r);
      if (!hidden(o) || !hidden(original)) { return false; }
      return stands(o) || o.material.carries ? !obstacle(o, original.x, original.z, original.yaw, false)
        : clearFor(o, original.x, original.z, 0.4);
    });
  }
  function rejoin(o, dt) {
    const p = o.returning, dx = p.x - o.x, dz = p.z - o.z;
    const gap = Math.hypot(dx, dz);
    // Finish steering as the wheels reach the lane. A blocked merge waits as a whole.
    const heading = gap > 2.4 ? Math.atan2(-dz, dx) : p.yaw;
    const diff = Math.atan2(Math.sin(heading - o.yaw), Math.cos(heading - o.yaw));
    const t = Math.min(1, dt / Math.max(0.001, gap / 2.4, Math.abs(diff) / 1.5));
    const yaw = o.yaw + (gap > 2.4 ? Math.max(-dt, Math.min(dt, diff)) : t * diff);
    const x = o.x + t * dx, z = o.z + t * dz;
    if (obstacle(o, x, z, yaw)) { return; }
    relocate(o, x, z, yaw);
    if (t === 1) {
      o.returning = null;
      life.displaced.delete(o);
    }
  }
  function freeCar(car) {
    const { x, z, yaw } = car;
    drivenAt = stonework.count;
    if (!strikes(car, x, z, yaw) && !stonework.inside(x, z, ground(x, z), true)) { return; }
    const spot = escape(car, (a, b) => !obstacle(car, a, b, yaw, false) &&
      !stonework.inside(a, b, ground(a, b), true));
    if (spot) { Object.assign(car, spot, { y: ground(spot.x, spot.z), speed: 0 }); }
  }
  function drive(car, walk, dt, steer, throttle, fast, people, reduced = false) {
    crowd = people;
    driver = car;
    foot = null;
    if (drivenAt !== stonework.count || !inRange(car.x, car.z, 0)) { freeCar(car); }
    if (car.kind === "bike") {
      pedal(car, dt, steer, throttle, fast, reduced, obstacle, supportAt, shove, room, people);
      Object.assign(walk, world(car.x, car.z), { yaw: car.yaw + angle + Math.PI / 2 });
      return;
    }
    if (car.impact) {
      car.impact.age += dt;
      if (car.impact.age > 0.45 || reduced) { car.impact = null; }
    }
    let left = Math.min(dt, 0.25);
    while (left > 1e-9) {
      const step = Math.min(left, 1 / 60);
      left -= step;
      bodies.step(step);
      const target = throttle * (throttle < 0 ? 4 : fast ? 15 : 9);
      const change = step * (throttle && car.speed * throttle >= 0 ? 5 : 12);
      car.speed += Math.max(-change, Math.min(change, target - car.speed));
      let yaw = car.yaw - steer * Math.max(-1, Math.min(1, car.speed / 3)) * step * 1.35;
      let nx = Math.cos(yaw), nz = -Math.sin(yaw);
      let x = car.x + nx * car.speed * step, z = car.z + nz * car.speed * step;
      let other = obstacle(car, x, z, yaw);
      // When the steering swings a corner into a post, let the tyres roll straight out. A wall
      // brushed at a slant leads the car along it, at some cost in speed. The tail stays where it is.
      if (other === solid && obstacle(car, x, z, yaw, true, true) === solid) {
        const lead = Math.min(0.3 * Math.abs(car.speed), 1.6) * step;
        for (const turn of [0, 0.5, -0.5, 1, -1]) {
          const way = car.yaw + turn * lead, ux = Math.cos(way), uz = -Math.sin(way);
          const aside = Math.sign(car.speed) * turn * lead * car.w;
          const a = car.x + ux * car.speed * step + uz * aside, b = car.z + uz * car.speed * step - ux * aside;
          if (obstacle(car, a, b, way)) { continue; }
          yaw = way; x = a; z = b; nx = ux; nz = uz; other = null;
          if (turn) { car.speed *= 1 - 1.2 * step; }
          break;
        }
      }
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
        if (other === solid && strikes(car, x, z, yaw)) {
          // Stop at first contact, including the last fraction of a long frame.
          let lo = 0, hi = 1;
          for (let k = 0; k < 8; k++) {
            const f = (lo + hi) / 2;
            if (strikes(car, car.x + f * (x - car.x), car.z + f * (z - car.z),
                car.yaw + f * (yaw - car.yaw))) { hi = f; } else { lo = f; }
          }
          car.x += lo * (x - car.x); car.z += lo * (z - car.z);
          car.yaw += lo * (yaw - car.yaw);
        }
        if (!reduced && Math.abs(car.speed) > 2) {
          car.impact = { age: 0, speed: car.speed };
        }
        car.speed = 0;
        bodies.step(left);
        break;
      }
      Object.assign(car, { x, z, yaw });
    }
    Object.assign(walk, world(car.x, car.z), { yaw: car.yaw + angle + Math.PI / 2 });
    car.y = ground(car.x, car.z);
    if (terrain) { pitchCar(car, ground); }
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
      // A doorway can leave room for just the player. Put guests on nearby
      // open ground when the connected patch has no free standing room.
      at ??= escape(start, (x, z) => fits({ x, z }));
      at ??= start;
      const point = world(at.x, at.z);
      taken.set(body, { x, z, at, point, radius });
      return point;
    };
  }
  // The cached ground plane extends past the edge of paving. Check the mesh
  // itself beneath the stance before leaving a vehicle or saving a walk.
  function footing(x, z) {
    const y = supportAt(x, z);
    if (!terrain) { return y; }
    const level = h => Number.isFinite(h) && Math.abs(y - h) <= 0.16;
    return level(y) && level(surface(x + 0.16, z)) && level(surface(x - 0.16, z)) &&
      level(surface(x, z + 0.16)) && level(surface(x, z - 0.16)) ? y : null;
  }
  function landing(car, people = []) {
    for (const side of [1.6, -1.6, 2.3, -2.3, 3, -3, 0]) {
      for (const along of side ? [0, 1, -1, 2, -2] : [2.9, -2.9]) {
        const p = rotate(along, side, car.yaw);
        const x = car.x + p.x, z = car.z + p.z;
        const spot = world(x, z);
        if (walkable(spot.x, spot.z) && accessible(x, z, car) && footing(x, z) != null &&
            !people.some(o => distance(x, z, o) < 0.5)) { return spot; }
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
          bounds: townBounds(more) };
    }
    return chart;
  }
  return { local, world, angle, stonework, items, plan, course, sight, leafy, town, add, nearby,
    walkable, crossing, onRoad, open, reach, floor, drive, landing, footholds,
    grow, bodies, stepWalk, carry, beside, updateLife, hideLife, furnish, dispose, ground,
    navigation, prepare, restoreDistant, goals, room, footing, bringVehicle,
    get personal() { return personal; },
    get bicycle() { return bicycle; },
    returnInside(walk) {
      const p = local(walk.x, walk.z);
      if (!inRange(p.x, p.z, 0.32)) { release(walk, []); }
    },
    bikeAt,
    claim,
    // Who sits at the wheel of a car that stands, as one of the passers-by. The car stays until
    // they got out at `spot` or were let go (real-handover.js).
    hail(car, spot, yaw) {
      if (!life || car.body?.driven !== true) { return null; }
      car.hailed = true;
      guest = car.driver ??= Object.assign(life.passer(spot, yaw), { look: car.body.who ?? 0 });
      return Object.assign(guest, spot, { yaw, away: false });
    },
    get guest() { return guest; },
    // out: they leave the car, and the road clear of `avoid` ({x, z, r}); else they drive on.
    alight(car, who, out, avoid = [], still = false) {
      car.hailed = false;
      guest = null;
      if (!out) { car.body.driven = true; who.away = true; return; }
      car.driver = null;
      if (car.path) { claim(car); }
      life.join(who, (x, z, r) => clear(x, z, r) &&
        !avoid.some(o => Math.hypot(x - o.x, z - o.z) < r + o.r) &&
        !life.cars.some(o => distance(x, z, o) < r) &&
        !crowd.some(o => distance(x, z, o) < r + 0.12), still);
    },
    bikeFrame(o) { return bikeFrame(o, matrix).premultiply(site.matrixWorld); },
    get ready() { return loaded; },
    get life() { return life; },
    get trips() { return trips; },
    set host(f) { host = f; }, // their full figures (real.js)
    // `who` drives from now on, instead of anybody who did (real-cars.js `driven`)
    board(car, who = true) {
      requested = null;
      car.own = true; // no passer-by takes it from then on
      index(car, false);
      freeCar(car);
      life?.displaced.delete(car);
      if (car.kind === "bike") { car.riding = true; return; }
      car.material ??= VEHICLE;
      departure = { car, x: car.x, z: car.z, y: car.y, yaw: car.yaw, speed: 0 };
      car.speed = 0;
      if (car.body) { car.body.driven = who; }
    },
    park(car) {
      car.impact = null;
      driver = driven = departure = null;
      car.speed = 0;
      index(car, true);
      if (car.kind === "bike") { car.riding = false; }
      if (life?.onRoad(car.x, car.z, car.w + 0.4)) { life.displaced.add(car); }
      if (car.body) { car.body.driven = false; }
    },
  };
}
