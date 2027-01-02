/* Beyond the detailed feet, instance the light street figures from real-seat.
   The very same walking recording, sampled around one stride, drives all copies. */
import * as THREE from "./three.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { ADULTS } from "./figure-cast.js";
import { DYED, fabric } from "./real-people.js";
import { posed } from "./real-seat.js";

const SAMPLES = 12;

const SPARE = 4; // more of each figure who may join the walkers in one view

// Both the full rig and the distant copies use this assignment, even as people move.
export function dressWalker(o, pick, slot, heightScale = 1) {
  return Object.assign(o, { pick, dye: fabric(pick, slot), facing: o.yaw, heightScale,
    look: pick + slot * ADULTS.length, footfall: 0, weight: 0 });
}
export function dressWalkers(walkers, outfits) {
  for (const [i, o] of walkers.entries()) {
    const { pick, slot = 0 } = outfits[i % outfits.length];
    dressWalker(o, pick, (slot + Math.floor(i / outfits.length)) % 4, 0.95 + (i * 7 % 10) * 0.01);
  }
}

// One still pose and the evenly spaced phases of the walking recording.
export function streetPoses({ source, idle, walk, gait }) {
  const person = SkeletonUtils.clone(source);
  person.scale.setScalar(0.01);
  const mesh = person.getObjectByName("far");
  const mixer = new THREE.AnimationMixer(person);
  const { index, attributes: { uv, _cloth, position } } = mesh.geometry;
  const geometry = new THREE.BufferGeometry().setIndex(index);
  geometry.setAttribute("uv", uv).setAttribute("cloth", _cloth);
  geometry.morphAttributes.position = [];
  geometry.morphAttributes.normal = [];
  // The lighter skeleton omits facial controls and footstep markers.
  const action = clip => mixer.clipAction(new THREE.AnimationClip(clip.name, clip.duration,
    clip.tracks.filter(track => person.getObjectByName(track.name.split(".")[0]))));
  const rest = action(idle).play(), move = action(walk);
  for (let i = -1; i < SAMPLES; i++) {
    if (!i) { rest.stop(); move.play(); }
    if (i >= 0) { move.time = gait.time(0, i / SAMPLES); }
    mixer.update(0);
    person.updateMatrixWorld(true);
    mesh.skeleton.update();
    const vertices = new Float32Array(position.count * 3);
    const normals = new Float32Array(vertices.length);
    posed(mesh, vertices, normals);
    let low = Infinity;
    for (let j = 1; j < vertices.length; j += 3) { low = Math.min(low, vertices[j]); }
    for (let j = 1; j < vertices.length; j += 3) { vertices[j] -= low; }
    for (const [name, data] of [["position", vertices], ["normal", normals]]) {
      const attr = new THREE.BufferAttribute(data, 3);
      if (i < 0) { geometry.setAttribute(name, attr); }
      else { geometry.morphAttributes[name].push(attr); }
    }
  }
  mixer.stopAllAction();
  return geometry;
}

function cloth(map) {
  const m = new THREE.MeshLambertMaterial({ map, alphaHash: true });
  m.onBeforeCompile = sh => {
    const pass = "varying vec4 clothes; varying vec3 trousers; varying float garment;";
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", `#include <common>
        ${pass}
        attribute vec4 topColour; attribute vec3 legsColour; attribute float cloth;
        attribute vec4 walkFrames;`)
      // Each walker uses just two adjacent stride samples and a share of idle.
      .replace("#include <morphtarget_pars_vertex>", `#include <morphtarget_pars_vertex>
        vec3 qmStride(vec3 idle, int offset) {
          vec3 a = getMorph(gl_VertexID, int(walkFrames.x), offset).xyz;
          vec3 b = getMorph(gl_VertexID, int(walkFrames.y), offset).xyz;
          return mix(idle, mix(a, b, walkFrames.z), walkFrames.w);
        }`)
      .replace("#include <morphnormal_vertex>", "objectNormal = qmStride(objectNormal, 1);")
      .replace("#include <morphtarget_vertex>", "transformed = qmStride(transformed, 0);")
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        clothes = topColour; trousers = legsColour; garment = cloth;`);
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", `#include <common>
        ${pass}
        ${DYED}`)
      .replace("#include <map_fragment>", `#include <map_fragment>
        diffuseColor.rgb = qmDyed(diffuseColor.rgb, garment, clothes.rgb, trousers);
        diffuseColor.a = clothes.a;`);
  };
  return m;
}

export function procession({ camera, site, map, shadow, figures, walkers, crowd, near }) {
  const group = new THREE.Group(), view = new THREE.Matrix4(), matrix = new THREE.Matrix4();
  const frustum = new THREE.Frustum(), sphere = new THREE.Sphere(new THREE.Vector3(), 1.4);
  group.name = "passers";
  const paint = cloth(map), eye = new THREE.Vector3();
  function copies(geometry, material, n) {
    const mesh = new THREE.InstancedMesh(geometry, material, Math.max(1, n));
    mesh.frustumCulled = false;
    mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    group.add(mesh);
    return mesh;
  }
  const shade = copies(new THREE.PlaneGeometry(0.83, 0.8).rotateX(-Math.PI / 2),
    shadow, walkers.length + SPARE * figures.length);
  const batches = figures.map(figure => {
    const { gait, pick } = figure;
    const geometry = figure.poses ?? streetPoses(figure);
    const room = Math.ceil(walkers.length / figures.length) + SPARE;
    const mesh = copies(geometry, paint, room);
    mesh.receiveShadow = true;
    const attribute = n => new THREE.InstancedBufferAttribute(new Float32Array(mesh.count * n), n);
    const top = attribute(4), legs = attribute(3);
    geometry.setAttribute("topColour", top).setAttribute("legsColour", legs);
    const frames = attribute(4);
    geometry.setAttribute("walkFrames", frames);
    mesh.morphTargetInfluences = new Float32Array(SAMPLES);
    return { mesh, room, top, legs, frames, pick, length: gait.strides[0].length };
  });
  const byPick = new Map(batches.map(batch => [batch.pick, batch]));
  const all = [];
  // Somebody who comes later has a copy too, once there is one of their figure.
  function join(o) {
    o.batch = byPick.get(o.pick);
    if (!o.batch) { return; }
    o.stride = o.batch.length * o.heightScale;
    all.push(o);
  }
  walkers.forEach(join);
  function draw(dt, ground, opacity, reduced) {
    group.visible = opacity > 0;
    if (!opacity) { return; }
    view.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    frustum.setFromProjectionMatrix(view.multiply(site.matrixWorld));
    eye.setFromMatrixPosition(camera.matrixWorld).applyMatrix4(matrix.copy(site.matrixWorld).invert());
    for (const mesh of group.children) { mesh.count = 0; }
    for (const o of all) {
      const { mesh, room, top, legs, frames } = o.batch;
      const alpha = opacity * (1 - (o.rig?.shown ?? 0));
      if (alpha <= 0 || o.seat || o.away || mesh.count === room) { continue; }
      // Reuse the actual surface tested by the step, even during a held picture.
      const at = o.footing;
      const y = at && at.x === o.x && at.z === o.z ? at.y : ground(o.x, o.z);
      sphere.center.set(o.x, y + 0.9, o.z);
      if (!frustum.intersectsSphere(sphere)) {
        o.sample = null;
        o.facing = o.yaw;
        o.weight = o.moving && !reduced ? 1 : 0;
        continue;
      }
      const i = mesh.count++, scale = o.heightScale;
      const angle = o.yaw - o.facing;
      o.facing = o.rig?.body.rotation.y ?? (o.facing + (reduced ? angle :
        Math.atan2(Math.sin(angle), Math.cos(angle)) * (1 - Math.exp(-dt * 10))));
      matrix.makeRotationY(o.facing).scale(sphere.center.setScalar(scale));
      mesh.setMatrixAt(i, matrix.setPosition(o.x, y, o.z));
      const [a, b] = o.dye;
      top.setXYZW(i, a.r, a.g, a.b, alpha);
      legs.setXYZ(i, b.r, b.g, b.b);
      const sample = o.sample ??= { far: false, phase: 0 };
      const step = crowd.step(sample, dt);
      if (step || !sample.far || reduced || o.rig) {
        sample.phase = (o.rig?.legs.phase ?? (o.distance - o.footfall) / o.stride % 1) * SAMPLES;
        o.weight += ((o.moving && !reduced ? 1 : 0) - o.weight) * Math.min(1, (step || dt) * 12);
      }
      sample.far = !o.rig && eye.distanceToSquared(sphere.center.set(o.x, y, o.z)) > near * near;
      const j = Math.floor(sample.phase);
      frames.setXYZW(i, j, (j + 1) % SAMPLES, sample.phase - j, o.weight);
      if (alpha > 0.5) {
        shade.setMatrixAt(shade.count++, matrix.identity().setPosition(o.x, y + 0.012, o.z));
      }
    }
    for (const mesh of group.children) {
      mesh.visible = mesh.count > 0;
      if (!mesh.visible) { continue; }
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh === shade) { continue; }
      const { topColour, legsColour, walkFrames } = mesh.geometry.attributes;
      topColour.needsUpdate = legsColour.needsUpdate = walkFrames.needsUpdate = true;
    }
  }
  return { group, draw, join, dispose() {
    group.removeFromParent();
    for (const mesh of group.children) { mesh.geometry.dispose(); mesh.dispose(); }
    paint.dispose();
  } };
}
