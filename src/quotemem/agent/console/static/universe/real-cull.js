/* Instanced copies out of view cost nothing (the real skin's plants, lamps
   and benches).

   three.js draws every copy of an instanced mesh or none. createCuller(camera) keeps the copies in view
   at the front of each mesh it watches and, when the stage's own camera draws, draws only those; any
   other camera (the sun's shadows, the water's mirror, a light probe) still draws them all, because a
   tree behind the viewer may shade the ground in front.

   culler.watch(mesh) → entry; entry.set(matrices) lists the copies (Matrix4 in the mesh's own frame;
   the list is kept, not copied), entry.join(other) draws the same copies of another mesh with the same
   matrices, and entry.drop() stops watching. culler.update(force) sorts them again
   if the camera or a list has changed; call it once a frame before rendering. culler.lend(cam, may) sorts
   them for another camera instead, lend() gives them back. */

import * as THREE from "./three.js";

// After the site settles, fixed meshes keep their world transform through every pass.
// Instance matrices (including boats and moving trees) remain independent.
export function keepTransforms(...roots) {
  for (const root of roots) {
    if (!root) { continue; }
    root.updateWorldMatrix(true, true);
    root.traverse(o => {
      if (o.isMesh && !o.matrixAutoUpdate) { o.matrixWorldAutoUpdate = false; }
    });
  }
}

export function createCuller(camera) {
  const entries = new Set();
  const frustum = new THREE.Frustum(); const last = new THREE.Matrix4().makeScale(0, 0, 0); const now = new THREE.Matrix4();
  const sphere = new THREE.Sphere(); const world = new THREE.Matrix4();
  let eye = camera; let near = null; // the camera the copies are sorted for now, and which may be seen at all
  function watch(mesh) {
    const e = { mesh, list: [], seen: 0, stale: true };
    const meshes = [];
    e.join = (m) => {
      if (m !== mesh) { m.instanceMatrix = mesh.instanceMatrix; }
      m.frustumCulled = false; // its copies are tested one by one here
      m.count = e.list.length;
      m.onBeforeRender = (renderer, scene, cam) => { m.count = cam === eye ? e.seen : e.list.length; };
      m.onAfterRender = () => { m.count = e.list.length; };
      meshes.push(m);
      return e;
    };
    e.join(mesh);
    e.set = (list) => { e.list = list; e.seen = list.length; meshes.forEach((m) => { m.count = list.length; }); e.stale = true; };
    e.drop = () => entries.delete(e);
    entries.add(e);
    return e;
  }
  function sort(e) {
    const { mesh, list } = e;
    if (!mesh.geometry.boundingSphere) { mesh.geometry.computeBoundingSphere(); }
    let front = 0; let back = list.length;
    for (let i = 0; i < list.length; i++) {
      world.multiplyMatrices(mesh.matrixWorld, list[i]);
      sphere.copy(mesh.geometry.boundingSphere).applyMatrix4(world);
      mesh.setMatrixAt((!near || near(list[i])) && frustum.intersectsSphere(sphere) ? front++ : --back, list[i]);
    }
    e.seen = front; e.stale = false;
    mesh.instanceMatrix.needsUpdate = true;
  }
  return {
    watch,
    update(force = false) {
      now.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
      const moved = force || !now.equals(last);
      if (moved) { last.copy(now); frustum.setFromProjectionMatrix(now); }
      for (const e of entries) { if (moved || e.stale) { sort(e); } }
    },
    // another view for a moment (the water's mirror): only the copies it sees and `may` allows; lend() gives
    // the copies back to the stage's camera
    lend(cam = null, may = null) {
      eye = cam || camera; near = cam ? may : null;
      now.multiplyMatrices(eye.projectionMatrix, eye.matrixWorldInverse); frustum.setFromProjectionMatrix(now);
      for (const e of entries) { sort(e); }
    },
    stats() { let seen = 0; let all = 0; for (const e of entries) { seen += e.seen; all += e.list.length; } return { seen, all }; },
  };
}
