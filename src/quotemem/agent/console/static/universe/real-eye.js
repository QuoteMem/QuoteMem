/* Somebody at the lens would fill the picture. During a walk seen from outside the eyes, a figure
   whose upright axis is nearer than WHOLE is thinned with a fixed screen pattern, and is gone at
   GONE. AT_LENS: one over the scene's metre, or 0 for a figure that is always drawn in full. */
export const AT_LENS = { value: 0 };
const GONE = 0.5, WHOLE = 0.85, TALL = 1.75; // m
export function thinAtLens(material) {
  const own = material.onBeforeCompile, key = material.customProgramCacheKey();
  material.onBeforeCompile = (sh, renderer) => {
    own.call(material, sh, renderer);
    sh.uniforms.uAtLens = AT_LENS;
    sh.vertexShader = sh.vertexShader
      .replace("#include <common>", "#include <common>\nuniform float uAtLens; varying float vAtLens;")
      .replace("#include <project_vertex>", `#include <project_vertex>
        vec3 qmAway = (cameraPosition - modelMatrix[3].xyz) * uAtLens;
        qmAway.y = max(0.0, abs(qmAway.y) - ${TALL.toFixed(2)});
        vAtLens = uAtLens > 0.0 ? smoothstep(${GONE.toFixed(2)}, ${WHOLE.toFixed(2)}, length(qmAway)) : 1.0;`);
    sh.fragmentShader = sh.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying float vAtLens;")
      .replace("#include <clipping_planes_fragment>", `#include <clipping_planes_fragment>
        if (vAtLens < 0.999 && vAtLens <= fract(dot(floor(gl_FragCoord.xy), vec2(0.75488, 0.56984)))) { discard; }`);
  };
  material.customProgramCacheKey = () => key + "|at-lens";
  return material;
}

/* The user's own view of the same rig. The shadow and reflection cameras see
   the entire figure. Draw ranges are shared, so restore them after each draw. */
export function fitEyes(me, camera, M) {
  const { person, head } = me;
  const eye = { active: false };
  const watched = new WeakSet();
  let gone = false;
  // `worn`: put on since, and no part of the body that the user sees on looking down
  function watch(worn) {
    person.traverse(mesh => {
      if (!mesh.isMesh || watched.has(mesh)) { return; }
      watched.add(mesh);
      const before = mesh.onBeforeRender, after = mesh.onAfterRender;
      let count;
      mesh.onBeforeRender = function (renderer, scene, view, geometry, material, group) {
        before.call(this, renderer, scene, view, geometry, material, group);
        if (view === camera && (gone || (eye.active && !worn && !material.name.endsWith("_body")))) {
          count = geometry.drawRange.count;
          geometry.drawRange.count = 0;
        }
      };
      mesh.onAfterRender = function (renderer, scene, view, geometry, material, group) {
        if (count !== undefined) { geometry.drawRange.count = count; count = undefined; }
        after.call(this, renderer, scene, view, geometry, material, group);
      };
    });
  }
  watch(false);
  // Before each picture of a walk, and once with `false` after it.
  eye.veil = on => {
    AT_LENS.value = on && !eye.active ? 1 / M : 0;
    const at = me.object.position, eyes = camera.position;
    const near = Math.hypot(eyes.x - at.x, eyes.z - at.z, Math.max(0, Math.abs(eyes.y - me.inner.position.y) - TALL * M));
    const now = AT_LENS.value > 0 && near < (gone ? 0.65 : 0.6) * M;
    if (now && !gone) { watch(true); }
    gone = now;
  };

  // Measure standing height once. Following the recording would rock the horizon.
  const scale = person.scale.x * 100;
  const point = me.object.position.clone();
  const height = head ? me.inner.worldToLocal(head.getWorldPosition(point)).y + 0.09 * scale
    : 1.68 * scale;
  // The talk clip moves the shoulders and glances aside. Follow the listener with
  // a small turn of the neck, undoing it before the next sample of the clip.
  const gaze = point.clone().set(0, 1, 0); // local forward on the head bone
  const original = person.quaternion.clone(), turn = original.clone(), goal = turn.clone();
  let speaker = null;
  eye.release = () => {
    if (speaker) { speaker.quaternion.copy(original); speaker = null; }
  };
  function listen(bone, at) {
    speaker = bone;
    original.copy(bone.quaternion);
    point.copy(at).y -= 0.09 * M;
    bone.worldToLocal(point).normalize();
    goal.setFromUnitVectors(gaze, point);
    turn.identity().rotateTowards(goal, Math.min(0.55, turn.angleTo(goal) * 0.86));
    bone.quaternion.multiply(turn);
  }
  eye.place = (out, { walk, trip, held }, pitch = 0) => {
    const { posture, yaw } = walk;
    const seated = trip?.aboard || held?.kind === "seat";
    const forward = d => {
      out.x += Math.sin(yaw) * d * M;
      out.z += Math.cos(yaw) * d * M;
      return out;
    };
    if (seated && head) {
      head.getWorldPosition(out);
      if (held.kind === "bike") {
        // Lean over the bar with a downward glance, keeping the collar behind the eyes.
        const lean = Math.max(0, Math.min(1, (pitch - 0.55) / 0.86));
        // Putting a foot down moves the shoulder up beside the cheek.
        const stopped = Math.max(0, 1 - Math.abs(held.speed || 0) / 1.25);
        out.y -= 0.055 * (1 - stopped) * scale * M;
        return forward(0.012 + 0.14 * lean + 0.06 * stopped * (1 - lean));
      }
      out.y += (held.kind === "car" ? 0.13 : 0.09) * scale * M;
      return forward(held.kind === "seat" ? 0.17 : 0.12);
    }
    const { crouch, prone, reach } = posture;
    // Stay inside the circles reserved by the standing and crawling collision tests.
    out.copy(me.object.position);
    const low = scale * (1.13 - 0.79 * prone - 0.14 * Math.sin(prone * Math.PI));
    out.y = me.inner.position.y + M * (height + (low - height) * crouch);
    // Tip the chin down on a steep glance. Keep the collar behind the bottom
    // of the image even when the shoulders lean into a run.
    const bow = Math.max(0, Math.min(1, (pitch - 0.95) / 0.44));
    out.y -= M * 0.09 * bow * (1 - crouch);
    const ahead = reach + 0.23 + 0.045 * (Math.max(bow, crouch) - prone);
    if (prone && me.slope) {
      const grade = me.slope.x * Math.sin(yaw) + me.slope.z * Math.cos(yaw);
      out.y += M * reach * grade;
    }
    forward(ahead);
    if (eye.active && held?.sub?.head) { listen(held.sub.head, out); }
    return out;
  };
  return eye;
}
