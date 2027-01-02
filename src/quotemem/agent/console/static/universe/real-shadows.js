/* How often the real skin's sun shadows are drawn (imported by real-env.js).

   The sun light fits two shadow maps to the view, one for what is near and one for the rest, and
   three.js draws both every frame. Here each is drawn when it needs it (real-budget.js cascadePlan):
   both are fitted to a slightly wider view than the camera's, so a map a few frames old still covers
   what is in view, and it stays right where it is because a shadow map belongs to the world, not to
   the camera.

   createSunShadows(sun, camera, reach) → shadows: frame(state) once a frame decides; arm() just before the scene
   is drawn lets three.js draw what was decided, disarm() just after; whole(true) while some of the
   light probes are baked, then whole(false): they have a map of their own (one over `reach` round the plaza), so the
   view's two stay as they are; whole(true, true) draws it afresh, bakeDone() lets it go; reset() after the maps were let go;
   `on` false draws neither (the far overhead view shows no sun shadow). */

import * as THREE from "./three.js";
import { COVER, cascadePlan } from "./real-budget.js";

export function createSunShadows(sun, camera, reach) {
  const shadow = sun.shadow;
  const own = { update: shadow.updateMatrices.bind(shadow), camera: shadow.getCamera.bind(shadow), frustum: shadow.getFrustum.bind(shadow), viewport: shadow.getViewport.bind(shadow) };
  const wide = new THREE.PerspectiveCamera();
  const kept = new THREE.Matrix4();
  // when, and from where, each cascade was last drawn
  const maps = [0, 1].map(() => ({ since: Infinity, at: new THREE.Vector3(), turn: new THREE.Quaternion() }));
  const at = new THREE.Vector3(); const turn = new THREE.Quaternion(); const scale = new THREE.Vector3(); const lit = new THREE.Vector3();
  const lens = new THREE.Matrix4();
  let only = -1;      // the one cascade being drawn now, or -1 for both
  let plan = { near: true, far: true };
  let baking = false;
  let bakeMap = null; let held = null; // the probes' own map; the view's maps and where they lie, meanwhile
  let drawn = [0, 0]; let frames = 0;
  shadow.autoUpdate = false;

  // three.js asks for the cascades while it draws the maps and again for the lights' uniforms: only the
  // first sees one of them alone
  const single = () => only >= 0 && shadow.needsUpdate;
  shadow.getViewportCount = () => (single() ? 1 : 2);
  shadow.getCamera = (i = 0) => own.camera(single() ? only : i);
  shadow.getFrustum = (i = 0) => own.frustum(single() ? only : i);
  shadow.getViewport = (i) => own.viewport(single() ? only : i);
  shadow.updateMatrices = (light, view) => {
    if (baking) { overPlaza(); return; }
    wide.copy(view, false);
    wide.zoom = view.zoom / COVER.widen;
    wide.updateProjectionMatrix();
    wide.matrixWorld.copy(view.matrixWorld);
    const other = only < 0 ? -1 : 1 - only;
    if (other >= 0) { kept.copy(shadow.getMatrix(other)); }
    own.update(light, wide);
    if (other >= 0) { shadow.getMatrix(other).copy(kept); }
  };

  // the bake's light: the first cascade over the whole plaza, at any depth, the second never asked
  function overPlaza() {
    const cam = own.camera(0);
    Object.assign(cam, { left: -reach, right: reach, top: reach, bottom: -reach, near: 0.1, far: reach * 4 });
    cam.position.copy(sun.position).normalize().multiplyScalar(reach * 2); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0);
    cam.updateProjectionMatrix(); cam.updateMatrixWorld();
    shadow._updateMatrix(cam, shadow.getMatrix(0), own.frustum(0), own.viewport(0));
    shadow._cascadeData[0].set(-1e10, 1e10, 1e10, 0); shadow._cascadeData[1].set(1e10, 1e10, 1e10, 0);
  }

  const api = {
    on: true,
    frame({ walking, compact, still, loading, changed }) {
      frames += 1;
      camera.matrixWorld.decompose(at, turn, scale);
      const [n, f] = maps;
      n.since += 1; f.since += 1;
      const projection = camera.projectionMatrix;
      const refit = !shadow.map || lit.distanceToSquared(sun.position) > 1e-10 ||
        !lens.equals(projection);
      if (refit) { lit.copy(sun.position); lens.copy(projection); }
      const shift = (m, i) => m.at.distanceTo(at) / Math.max(1e-6, shadow._cascadeData[i].y);
      plan = cascadePlan({
        sinceNear: n.since, sinceFar: f.since, walking, compact, still, loading, changed: changed || refit,
        nearTurn: n.turn.angleTo(turn), farTurn: f.turn.angleTo(turn),
        nearShift: shift(n, 0), farShift: shift(f, 1),
      });
    },
    arm() {
      if (!api.on || !(plan.near || plan.far)) { shadow.needsUpdate = false; return; }
      only = plan.near && plan.far ? -1 : plan.near ? 0 : 1;
      shadow.needsUpdate = true;
      if (shadow.map) { // clear only the half that is drawn
        shadow.map.scissorTest = only >= 0;
        if (only >= 0) { shadow.map.scissor.set(only * shadow.mapSize.x, 0, shadow.mapSize.x, shadow.mapSize.y); }
      }
      [plan.near, plan.far].forEach((yes, i) => { if (yes) { maps[i].since = 0; maps[i].at.copy(at); maps[i].turn.copy(turn); drawn[i] += 1; } });
      plan = { near: false, far: false }; // a second drawing of the same frame (a resize) uses the maps as they are
    },
    disarm() { shadow.needsUpdate = false; only = -1; },
    whole(on, fresh = false) {
      baking = on;
      if (on) {
        held = { map: shadow.map, at: [0, 1].map((i) => [shadow.getMatrix(i).clone(), shadow._cascadeData[i].clone()]) };
        shadow.map = bakeMap;
        overPlaza();
        shadow.needsUpdate = fresh || !bakeMap; only = 0;
      } else {
        bakeMap = shadow.map; shadow.map = held.map;
        held.at.forEach(([m, c], i) => { shadow.getMatrix(i).copy(m); shadow._cascadeData[i].copy(c); });
        held = null; shadow.needsUpdate = false; only = -1;
      }
      // the grid add-on swaps a sun light for a directional one while it bakes, which would compile every
      // material a second time; it knows a light by `visible === true`, the renderer by not false
      sun.visible = on ? 1 : true;
    },
    bakeDone() { if (bakeMap) { bakeMap.dispose(); bakeMap = null; } },
    reset() { maps.forEach((m) => { m.since = Infinity; }); api.bakeDone(); }, // (the probes' map has the size the view's had)
    stats() { return { frames, near: drawn[0], far: drawn[1] }; },
  };
  return api;
}
