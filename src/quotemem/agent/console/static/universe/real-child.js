/* Rocketbox motions on the smaller rig. Adapt once per skin, before the
   mixer sees a clip. Stand, turn and gesture on the same pair of feet. */
import * as THREE from "./three.js";

const LOWER = /^Bip01(?:_Pelvis|_Spine|_[LR]_(?:Thigh|Calf|Foot|Toe0))?$/;
const cache = new WeakMap();

export function childMotion(base, rest) {
  if (cache.has(base)) { return cache.get(base); }
  const bones = new Map();
  base.traverse(o => bones.set(o.name, o));
  const still = new Map(rest.tracks.map(t => [t.name, t]));
  const length = part => {
    const name = "Bip01_L_" + part;
    return [bones.get(name).position.length(), still.get(name + ".position").values[0]];
  };
  const [thigh, upper] = length("Calf"), [shin, lower] = length("Foot");
  const ratio = (thigh + shin) / (upper + lower);
  const hip = bones.get("Bip01").position.y;
  const level = still.get("Bip01.position").values[1];
  const clips = new Map();
  const v = new THREE.Vector3(), q = new THREE.Quaternion();
  const curl = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), -0.1);

  function adapt(clip, kind) {
    const walk = kind === "walk";
    const stand = !walk && kind !== "sit";
    const ease = walk ? 0.095 : clip === rest ? 0.04 : 0.085;
    const tracks = [];
    for (const track of clip.tracks) {
      const [name, key] = track.name.split(".");
      const bone = bones.get(name);
      if (!bone || key === "scale" || name === "Bip01_Footsteps") { continue; }
      // Fixed offsets, including the face, belong to the child. The spine
      // and hips pivot around the pelvis so their directions still change.
      if (key === "position" && !/^Bip01(?:_Spine|_[LR]_Thigh)?$/.test(name)) { continue; }
      const planted = stand && LOWER.test(name);
      const t = (planted ? still.get(track.name) || track : track).clone();
      if (walk) { t.scale(ratio); }
      if (planted && clip !== rest) { t.scale(clip.duration / rest.duration); }
      const a = t.values;
      if (key === "position") {
        for (let i = 0; i < a.length; i += 3) {
          v.fromArray(a, i);
          if (name === "Bip01") {
            v.y -= level;
            v.multiplyScalar(ratio);
            v.y += hip;
          } else { v.setLength(bone.position.length()); }
          v.toArray(a, i);
        }
      } else if (name.endsWith("_UpperArm") && kind !== "sit") {
        // Ease the swing out a little towards the child's relaxed bind pose.
        for (let i = 0; i < a.length; i += 4) {
          q.fromArray(a, i).slerp(bone.quaternion, ease).toArray(a, i);
        }
      } else if (name.endsWith("_Forearm") && (walk || clip === rest)) {
        for (let i = 0; i < a.length; i += 4) {
          q.fromArray(a, i).multiply(curl).toArray(a, i);
        }
      }
      tracks.push(t);
    }
    return new THREE.AnimationClip(clip.name, clip.duration * (walk ? ratio : 1), tracks);
  }

  const motion = {
    ratio, rest,
    clip(source, kind) {
      if (!clips.has(source)) { clips.set(source, adapt(source, kind)); }
      return clips.get(source);
    },
    // Shorter steps at the same speed. Keep the original contact phases.
    stride(source) {
      const { times, way } = source;
      return { ...source, times: times.map(t => t * ratio), way: way.map(x => x * ratio) };
    },
  };
  cache.set(base, motion);
  return motion;
}
