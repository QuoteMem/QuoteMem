/* A figure's body, measured for what the shop lets people try on (real-shop-wear.js).

   All figures share one skeleton ("Bip01_...") and one stance at rest: upright, y up, facing +z,
   arms 45° out. A piece is made for that stance, in metres, to the measure of the body, and then
   goes with the bones. A limb is a bone's name without "Bip01_".

   shapeOf(mesh) → its shape as it was made, also while something covers a part of it
   bodyOf(person) → { count, points (x, y, z of every corner), limbs (the bone that holds it most),
     head (1 on the head and neck, 2 in the hair), joint(limb) → [x, y, z], cut(y, limbs) → [[x, z], ...] where a level plane meets the skin,
     girth(y, limbs) → [y, half width, half depth, middle x, middle z] of that cut, or null }
   follow(person, geometry, material, { bone | limbs }) → a mesh on the figure: stiff on one bone, or
     soft, bent like the nearest points of the body among these limbs
   cover(person, (x, y, z, limb) → bool, { above, inward, into, neck }) → undo(): hides the body's own
     faces under a piece; above(x, y, z, limb) → metres over the edge where the body ends (faces are
     cut there), inward → metres a corner is drawn in, away from the cloth, into → [x, y, z] where
     it goes instead, or null; neck: the piece hides the collar the figure came in, where the skin
     of its neck ends (or neck(x, y, z) → where a corner goes of the skin that is added there, with
     neck.own(x, y, z) → where a corner goes of the neck's own) */

import * as THREE from "./three.js";

const NEAREST = 4; // points of the body a soft corner is held by
const measured = new WeakMap(); // a figure's shape → its measure, one for all who share it
const covered = new WeakMap();  // a figure's mesh → { bare, tests }

const skinOf = (person) => person.getObjectByProperty("isSkinnedMesh", true);
export const shapeOf = (mesh) => covered.get(mesh)?.bare ?? mesh.geometry;
const isHair = (mesh, m) => /opacity|lash|hair/i.test([mesh.material].flat()[m]?.name);
const nameOf = (bone) => bone.name.replace(/^Bip01_?/, "") || "root";

export function bodyOf(person) {
  const mesh = skinOf(person), shape = mesh && shapeOf(mesh);
  if (!mesh) { return null; }
  if (measured.has(shape)) { return measured.get(shape); }
  const { bones, boneInverses } = mesh.skeleton, { position, skinIndex, skinWeight, _cloth } = shape.attributes;
  // the bones count in centimetres, the corners in a unit of their own
  const metres = new THREE.Vector3().setFromMatrixColumn(boneInverses[0], 0).length() / 100;
  const v = new THREE.Vector3(), m = new THREE.Matrix4(), names = bones.map(nameOf);
  const count = position.count, points = new Float32Array(count * 3), limbs = new Array(count);
  const cloth = new Uint8Array(count), head = new Uint8Array(count);
  for (let i = 0; i < count; i++) {
    v.fromBufferAttribute(position, i).applyMatrix4(mesh.bindMatrix).multiplyScalar(metres).toArray(points, i * 3);
    let most = 0;
    for (let k = 1; k < 4; k++) { if (skinWeight.getComponent(i, k) > skinWeight.getComponent(i, most)) { most = k; } }
    limbs[i] = names[skinIndex.getComponent(i, most)];
    if (_cloth) { cloth[i] = Math.max(0, Math.round(_cloth.getX(i))); }
  }
  const { index } = shape, reach = Int32Array.from({ length: count }, (_, i) => i);
  if (index) {
    for (let i = 0; i < index.count; i += 3) {
      const a = index.getX(i), b = index.getX(i + 1), c = index.getX(i + 2);
      const lo = Math.min(a, b, c), hi = Math.max(a, b, c);
      if (hi > reach[lo]) { reach[lo] = hi; }
    }
    for (let lo = 0; lo < count;) {
      let hi = reach[lo], face = false, low = false;
      for (let i = lo; i <= hi; i++) { if (reach[i] > hi) { hi = reach[i]; } }
      for (let i = lo; i <= hi; i++) {
        if (/^Head$|Eye|Jaw|Mouth/.test(limbs[i])) { face = true; }
        if (/Pelvis|Foot|Hand/.test(limbs[i])) { low = true; }
      }
      if (face && !low) { head.fill(1, lo, lo === 0 ? hi + 1 : count); break; }
      lo = hi + 1;
    }
    for (const { start, count: n, materialIndex } of groupsOf(shape)) {
      if (!isHair(mesh, materialIndex)) { continue; }
      for (let i = start; i < start + n; i++) { if (head[index.getX(i)]) { head[index.getX(i)] = 2; } }
    }
  }
  const joints = new Map(names.map((name, i) =>
    [name, v.setFromMatrixPosition(m.copy(boneInverses[i]).invert()).multiplyScalar(metres).toArray()]));
  // which corners hang together, over the seams too
  const of = Int32Array.from({ length: count }, (_, i) => i), spots = new Map();
  const root = (i) => { while (of[i] !== i) { i = of[i] = of[of[i]]; } return i; };
  for (let i = 0; i < count; i++) {
    const at = [0, 1, 2].map((k) => Math.round(points[i * 3 + k] * 5000)).join();
    if (spots.has(at)) { of[root(i)] = root(spots.get(at)); } else { spots.set(at, i); }
  }
  for (let i = 0; index && i < index.count; i += 3) {
    of[root(index.getX(i))] = root(index.getX(i + 1)); of[root(index.getX(i + 2))] = root(index.getX(i + 1));
  }
  const body = { count, points, limbs, cloth, head, metres, island: root, joint: (name) => joints.get(name),
    cut(y, of) {
      const wanted = new Set(of), withHead = wanted.has("Head"), found = [], P = (i, a) => points[i * 3 + a];
      for (let i = 0; i < index.count; i++) {
        const a = index.getX(i), b = index.getX(i % 3 === 2 ? i - 2 : i + 1), t = (y - P(a, 1)) / (P(b, 1) - P(a, 1));
        if (t >= 0 && t <= 1 && (withHead || !(head[a] || head[b])) && (wanted.has(limbs[a]) || wanted.has(limbs[b]))) {
          found.push([0, 2].map((k) => P(a, k) + (P(b, k) - P(a, k)) * t));
        }
      }
      return found;
    },
    girth(y, of) {
      const all = body.cut(y, of), [w, d] = [0, 1].map((k) => all.map((p) => p[k])).map((l) => [Math.min(...l), Math.max(...l)]);
      return all.length ? [y, (w[1] - w[0]) / 2, (d[1] - d[0]) / 2, (w[1] + w[0]) / 2, (d[1] + d[0]) / 2] : null;
    } };
  measured.set(shape, body);
  return body;
}

export function follow(person, geometry, material, { bone, limbs } = {}) {
  const mesh = skinOf(person), body = bodyOf(person), { skeleton } = mesh, names = skeleton.bones.map(nameOf);
  const { position } = geometry.attributes, n = position.count;
  if (!geometry.attributes.skinWeight) {
    const at = new Uint8Array(n * 4), by = new Float32Array(n * 4);
    if (bone) {
      const b = names.indexOf(bone);
      if (b < 0) { throw new Error("no such bone: " + bone); }
      for (let i = 0; i < n; i++) { at[i * 4] = b; by[i * 4] = 1; }
    } else {
      const wanted = new Set(limbs), near = [], { points } = body, { skinIndex, skinWeight } = shapeOf(mesh).attributes;
      for (let i = 0; i < body.count; i++) {
        if (wanted.has(body.limbs[i]) && (!body.head[i] || wanted.has("Head"))) { near.push(i); }
      }
      if (!near.length) { throw new Error("no such limbs: " + limbs); }
      const best = new Int32Array(NEAREST), gaps = new Float64Array(NEAREST), held = new Map();
      for (let i = 0; i < n; i++) {
        const x = position.getX(i), y = position.getY(i), z = position.getZ(i);
        gaps.fill(Infinity);
        for (const j of near) {
          const a = points[j * 3] - x, b = points[j * 3 + 1] - y, c = points[j * 3 + 2] - z;
          const d = a * a + b * b + c * c;
          if (d >= gaps[NEAREST - 1]) { continue; }
          let k = NEAREST - 1;
          for (; k && gaps[k - 1] > d; k--) { gaps[k] = gaps[k - 1]; best[k] = best[k - 1]; }
          gaps[k] = d; best[k] = j;
        }
        held.clear();
        for (let k = 0; k < NEAREST && gaps[k] < Infinity; k++) {
          const pull = 1 / (gaps[k] + 1e-6);
          for (let q = 0; q < 4; q++) {
            const w = skinWeight.getComponent(best[k], q) * pull, b = skinIndex.getComponent(best[k], q);
            if (w) { held.set(b, (held.get(b) ?? 0) + w); }
          }
        }
        const strong = [...held].sort((a, b) => b[1] - a[1]).slice(0, 4), sum = strong.reduce((s, [, w]) => s + w, 0);
        strong.forEach(([b, w], q) => { at[i * 4 + q] = b; by[i * 4 + q] = w / sum; });
      }
    }
    geometry.setAttribute("skinIndex", new THREE.BufferAttribute(at, 4));
    geometry.setAttribute("skinWeight", new THREE.BufferAttribute(by, 4));
  }
  const piece = new THREE.SkinnedMesh(geometry, material);
  piece.frustumCulled = false; // its own sphere is that of the stance at rest
  piece.position.copy(mesh.position); piece.quaternion.copy(mesh.quaternion); piece.scale.copy(mesh.scale);
  mesh.parent.add(piece);
  piece.updateWorldMatrix(true, false);
  piece.bind(skeleton, new THREE.Matrix4().makeScale(1 / body.metres, 1 / body.metres, 1 / body.metres));
  return piece;
}

/* A figure's neck has skin only as far as its own collar stood. Here it goes on straight down from there,
   its picture mirrored at the edge: → [[corner, corner, material], ...], the edges it goes on from, and the
   corner over each. */
const LOW = 0.035; // metres under the neck's joint: lower than any neckline
const necks = new WeakMap();
function neckOf(mesh) {
  const { bare } = covered.get(mesh);
  if (necks.has(bare)) { return necks.get(bare); }
  const { points: p, head, joint, metres } = measured.get(bare), { index } = bare, [, ny, nz] = joint("Neck");
  const spot = (i) => [0, 1, 2].map((k) => Math.round(p[i * 3 + k] * 5000)).join(), high = (i) => p[i * 3 + 1];
  const near = (i) => head[i] && Math.hypot(p[i * 3], p[i * 3 + 2] - nz) < 0.085 && high(i) < ny + 0.065;
  const uses = new Map(), over = new Map(), sides = [], skin = new Set();
  for (const { start, count, materialIndex: m } of groupsOf(bare)) {
    if (isHair(mesh, m)) { continue; }
    for (let i = start; i < start + count; i += 3) {
      const face = [0, 1, 2].map((k) => index.getX(i + k));
      for (const c of face) { if (head[c] && high(c) < ny + 0.065) { skin.add(c); } }
      if (!face.some(near)) { continue; }
      face.forEach((a, k) => {
        const b = face[(k + 1) % 3], key = [spot(a), spot(b)].sort().join();
        uses.set(key, (uses.get(key) ?? 0) + 1); sides.push([a, b, m, key]);
        for (const [c, d] of [[a, b], [b, a]]) { if (high(d) > high(over.get(c) ?? c)) { over.set(c, d); } }
      });
    }
  }
  const edges = sides.filter(([a, b, , key]) => uses.get(key) === 1 && [a, b].every((c) => near(c) && over.has(c) && high(c) > ny - LOW));
  const v = new THREE.Vector3(), back = mesh.bindMatrix.clone().invert();
  const down = v.set(0, -1 / metres, 0).applyMatrix4(back).sub(new THREE.Vector3().applyMatrix4(back)).clone(); // one metre
  const neck = { edges, over, skin, down, rise: (c) => high(over.get(c)) - high(c), deep: (c) => high(c) - ny + LOW };
  necks.set(bare, neck);
  return neck;
}
const groupsOf = ({ groups, index }) => (groups.length ? groups : [{ start: 0, count: index.count }]);

export function cover(person, test, { inward = () => 0, into = () => null, above = () => -1, neck = false, tuck } = {}) {
  const mesh = skinOf(person), body = bodyOf(person), hidden = new Uint8Array(body.count);
  const moved = new Map(), over = new Float32Array(body.count).fill(-1); // corner → its way, in the shape's own measure
  const { normal } = shapeOf(mesh).attributes, back = mesh.bindMatrix.clone().invert(), zero = new THREE.Vector3().applyMatrix4(back);
  for (let i = 0; i < body.count; i++) {
    if (body.head[i]) {
      if (tuck) {
        const p = body.points.subarray(3 * i, 3 * i + 3), to = tuck(...p, body);
        if (to) { moved.set(i, new THREE.Vector3(...to.map((v, k) => (v - p[k]) / body.metres)).applyMatrix4(back).sub(zero)); }
      }
      continue;
    }
    const at = [body.points[i * 3], body.points[i * 3 + 1], body.points[i * 3 + 2], body.limbs[i], body.cloth[i]];
    hidden[i] = test(...at) ? 1 : 0; over[i] = above(...at);
    const far = inward(...at), to = into(...at);
    if (to) { moved.set(i, new THREE.Vector3(...to.map((v, k) => (v - at[k]) / body.metres)).applyMatrix4(back).sub(zero)); }
    else if (far) { moved.set(i, new THREE.Vector3().fromBufferAttribute(normal, i).multiplyScalar(-far / body.metres)); }
  }
  if (!covered.has(mesh)) { covered.set(mesh, { bare: mesh.geometry, tests: new Set() }); }
  const { tests } = covered.get(mesh), mine = { hidden, moved, over, neck };
  tests.add(mine); redraw(mesh);
  return () => { if (tests.delete(mine)) { redraw(mesh); } };
}

// the figure's shape without the faces that lie under something, sharing all else with the others
function redraw(mesh) {
  const { bare, tests } = covered.get(mesh), old = mesh.geometry;
  if (!tests.size) { mesh.geometry = bare; covered.delete(mesh); }
  else {
    const all = [...tests], most = (key, i) => all.reduce((far, t) => Math.max(far, t[key][i]), key === "over" ? -1 : 0);
    const still = new THREE.Vector3(), way = (i) => all.reduce((far, { moved }) => (moved.get(i)?.lengthSq() > far.lengthSq() ? moved.get(i) : far), still);
    const { index, attributes } = bare, left = []; // "a,b" → [the corner on that edge, a, b, how far, metres down]
    const cuts = new Map(), neck = all.some((t) => t.neck) && neckOf(mesh);
    const lower = (a, row) => {
      const key = "neck" + a + "," + row, deep = neck.deep(a), rise = neck.rise(a), far = row ? deep : Math.min(deep, rise);
      if (!cuts.has(key)) { cuts.set(key, [attributes.position.count + cuts.size, a, neck.over.get(a), Math.min(1, 0.35 * far / rise), far]); }
      return cuts.get(key)[0];
    };
    const between = (a, b) => {
      const key = a < b ? a + "," + b : b + "," + a, x = most("over", a);
      if (!cuts.has(key)) { cuts.set(key, [attributes.position.count + cuts.size, a, b, x / (x - most("over", b))]); }
      return cuts.get(key)[0];
    };
    const shape = new THREE.BufferGeometry();
    // body, head and hair are groups with a material each
    for (const { start, count, materialIndex } of groupsOf(bare)) {
      const from = left.length;
      for (let i = start; i < start + count; i += 3) {
        const face = [0, 1, 2].map((k) => index.getX(i + k)), out = face.map((c) => most("over", c) > 0);
        if (face.every((c) => most("hidden", c))) { continue; }
        // a face that crosses the edge ends there
        const ring = face.flatMap((c, k) => {
          const n = (k + 1) % 3, on = out[k] !== out[n] ? [between(c, face[n])] : [];
          return out[k] ? on : [c, ...on];
        });
        for (let k = 2; k < ring.length; k++) { left.push(ring[0], ring[k - 1], ring[k]); }
      }
      for (const [a, b, m] of neck ? neck.edges : []) {
        if (m !== materialIndex) { continue; }
        const [a1, b1, a2, b2] = [lower(a, 0), lower(b, 0), lower(a, 1), lower(b, 1)];
        left.push(b, a, a1, b, a1, b1, b1, a1, a2, b1, a2, b2);
      }
      if (bare.groups.length) { shape.addGroup(from, left.length - from, materialIndex); }
    }
    Object.entries(attributes).forEach(([name, a]) => shape.setAttribute(name, cuts.size ? grown(a, name, cuts, attributes) : a));
    const { position } = attributes, corners = new Float32Array(shape.attributes.position.count * 3), at = new THREE.Vector3();
    const ends = [...cuts.values()], slim = all.map((t) => t.neck).find((f) => typeof f === "function");
    const { metres } = measured.get(bare), back = mesh.bindMatrix.clone().invert();
    const fit = (f) => { at.applyMatrix4(mesh.bindMatrix).multiplyScalar(metres); at.set(...f(at.x, at.y, at.z)).divideScalar(metres).applyMatrix4(back); };
    for (let i = 0; i < corners.length / 3; i++) {
      const [, a, b, t, down] = ends[i - position.count] ?? [];
      if (down !== undefined) {
        at.fromBufferAttribute(position, a).addScaledVector(neck.down, down);
        if (slim) { fit(slim); }
        at.toArray(corners, i * 3); continue;
      }
      at.fromBufferAttribute(shape.attributes.position, i);
      if (slim?.own && neck.skin.has(i)) { fit(slim.own); }
      (a === undefined ? at.add(way(i)) : at.addScaledVector(way(a), 1 - t).addScaledVector(way(b), t)).toArray(corners, i * 3);
    }
    shape.setAttribute("position", new THREE.BufferAttribute(corners, 3));
    shape.setIndex(left);
    Object.assign(shape, { morphAttributes: bare.morphAttributes, morphTargetsRelative: bare.morphTargetsRelative,
      boundingBox: bare.boundingBox, boundingSphere: bare.boundingSphere });
    mesh.geometry = shape;
  }
  if (old !== bare) { // what it shares stays on the graphics card
    Object.entries(bare.attributes).forEach(([name, a]) => { if (old.attributes[name] === a) { old.deleteAttribute(name); } });
    old.morphAttributes = {};
    old.dispose();
  }
}

// an attribute with the corners where faces were cut, each between two others
function grown(a, name, cuts, { skinIndex, skinWeight }) {
  const size = a.itemSize, more = (a.count + cuts.size) * size, bones = name === "skinIndex", list = bones ? new Uint16Array(more) : new Float32Array(more);
  for (let i = 0; i < a.count; i++) { for (let k = 0; k < size; k++) { list[i * size + k] = a.getComponent(i, k); } }
  for (const [n, from, to, t] of cuts.values()) {
    if (bones || name === "skinWeight") { // the four bones that hold it most
      const held = new Map();
      for (const [c, w] of [[from, 1 - t], [to, t]]) {
        for (let k = 0; k < 4; k++) { const b = skinIndex.getComponent(c, k); held.set(b, (held.get(b) ?? 0) + skinWeight.getComponent(c, k) * w); }
      }
      const four = [...held].sort((x, y) => y[1] - x[1]).slice(0, 4), sum = four.reduce((s, [, w]) => s + w, 0);
      four.forEach(([b, w], k) => { list[n * size + k] = bones ? b : w / sum; });
    } else {
      for (let k = 0; k < size; k++) { list[n * size + k] = a.getComponent(from, k) * (1 - t) + a.getComponent(to, k) * t; }
    }
  }
  return new THREE.BufferAttribute(list, size);
}
