/* The user's own view of the same rig. The shadow and reflection cameras see
   the entire figure. Draw ranges are shared, so restore them after each draw. */
export function fitEyes(me, camera, M) {
  const { person, head } = me;
  const eye = { active: false };
  person.traverse(mesh => {
    if (!mesh.isMesh) { return; }
    const before = mesh.onBeforeRender, after = mesh.onAfterRender;
    let count;
    mesh.onBeforeRender = function (renderer, scene, view, geometry, material, group) {
      before.call(this, renderer, scene, view, geometry, material, group);
      if (eye.active && view === camera && !material.name.endsWith("_body")) {
        count = geometry.drawRange.count;
        geometry.drawRange.count = 0;
      }
    };
    mesh.onAfterRender = function (renderer, scene, view, geometry, material, group) {
      if (count !== undefined) { geometry.drawRange.count = count; count = undefined; }
      after.call(this, renderer, scene, view, geometry, material, group);
    };
  });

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
