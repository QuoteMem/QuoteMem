/* Footprints and tyre tracks in the snow of the winter edition (real-season.js), in the site's metres.

   A mark is drawn as twice the picture under it times the mark: 0.5 leaves the snow as it is, less is
   the pressed hollow and more its raised edge, so it is right in every light. The falling snow fills a
   mark again, and the oldest makes room for the newest.

   createTracks(keep, uniform, bare) → tracks; bare(x, y, z): no snow lies there, so nothing is marked
     step(ball, heel, y, side, ago)     a shoe that came down: where its ball and heel are ({x, z}), the ground,
                                        left (1) or right (-1), and how many seconds ago
     paw(x, y, z, yaw, size)            one paw
     roll(wheel, x, y, z, yaw, width)   a tyre on the ground; `wheel` is any object that stays the same for it
     lift(wheel)                        it left the ground: the next roll starts a new track
   uniform: uSeconds, and uStreet, uBounds and uPack for the lanes the traffic has already cleared */
import * as THREE from "./three.js";

const { abs, atan2, hypot, max, min, sin, cos, PI } = Math;
export const ROOM = { prints: 3000, ruts: 1600 };
export const FILLS = 150; // s until the snow has filled a mark
const PIECE = 0.45;       // m of a rut between two bends of it
const LONG = 4;           // m on a straight line before age or ground parts it
const APART = 3;          // m at once: it was set down there
const BACK = PI / 3;      // rad at once: it turned round
const SHOE = { long: 1.5, middle: 0.66, broad: 0.42 }; // of the way from the heel to the ball, and of its length
const wrap = a => atan2(sin(a), cos(a));
const clamp = (v, a, b) => min(b, max(a, v));

const PLACED = /* glsl */ `
  uniform float uSeconds; uniform mat4 uPack; varying float vLeft; varying vec2 vPack;
  void lay(vec3 at, float born) { // its own place on the screen, a little nearer than the ground
    vec4 eye = modelViewMatrix * vec4(at, 1.0);
    float metre = length(modelMatrix[0].xyz), far = length(eye.xyz) / metre;
    float age = (uSeconds - born) / ${FILLS.toFixed(1)};
    vLeft = (1.0 - smoothstep(0.3, 1.0, age)) * (1.0 - smoothstep(26.0, 48.0, far));
    vPack = (uPack * vec4(at, 1.0)).xz;
    float above = dot(-eye.xyz, viewMatrix[1].xyz) / metre;
    eye.xyz *= 1.0 - min(0.3, 0.018 / max(above, 0.01));
    gl_Position = vLeft > 0.004 ? projectionMatrix * eye : vec4(2.0, 2.0, 2.0, 1.0);
  }`;
const CLEARED = /* glsl */ `
  uniform sampler2D uStreet; uniform vec4 uBounds; varying float vLeft; varying vec2 vPack;
  void leave(float mark) {
    float bare = texture2D(uStreet, (vPack - uBounds.xy) * uBounds.zw).r;
    float shown = vLeft * (1.0 - smoothstep(0.12, 0.5, bare));
    // the hollow is a little bluer than the snow round it
    vec3 tint = mark < 0.0 ? vec3(1.12, 1.0, 0.8) : vec3(1.0);
    gl_FragColor = vec4(0.5 + 0.5 * mark * tint * shown, 1.0);
  }`;

function marks(name, keep, uniform, room, plane, vertexShader, fragmentShader, own) {
  const geometry = keep(new THREE.InstancedBufferGeometry());
  geometry.setIndex(plane.index).setAttribute("position", plane.attributes.position);
  for (const [key, size] of Object.entries(own)) {
    const data = new THREE.InstancedBufferAttribute(new Float32Array(room * size), size);
    geometry.setAttribute(key, data.setUsage(THREE.DynamicDrawUsage));
  }
  geometry.instanceCount = 0;
  const material = keep(new THREE.ShaderMaterial({ uniforms: uniform,
    vertexShader: PLACED + vertexShader, fragmentShader: CLEARED + fragmentShader,
    transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.CustomBlending,
    blendSrc: THREE.DstColorFactor, blendDst: THREE.SrcColorFactor,
    blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor }));
  const mesh = new THREE.Mesh(geometry, material);
  mesh.name = name;
  mesh.frustumCulled = false;
  mesh.renderOrder = 0.5; // under the soft shade of a foot or a car
  let next = 0;
  function write(id, values) {
    const i = id % room;
    for (const key in values) {
      const data = geometry.attributes[key];
      data.array.set(values[key], i * data.itemSize);
      data.addUpdateRange(i * data.itemSize, data.itemSize);
      data.needsUpdate = true;
    }
  }
  return { mesh, write, live: id => id >= 0 && next - id <= room, add(values) {
    const id = next++;
    write(id, values);
    geometry.instanceCount = min(next, room);
    return id;
  } };
}

export function createTracks(keep, uniform, bare = () => false) {
  const prints = marks("footprints", keep, uniform, ROOM.prints, new THREE.PlaneGeometry(2, 2), /* glsl */ `
    attribute vec4 aAt; attribute vec4 aShape; varying vec2 vAt; varying vec2 vSun; flat varying float vSide;
    void main() { // aAt: x, y, z, yaw; aShape: half its width, half its length, when, which foot (0: a paw)
      float c = cos(aAt.w), s = sin(aAt.w);
      vec2 q = position.xy * aShape.xy * 1.35;
      vAt = position.xy * 1.35; vSide = aShape.w;
      vSun = vec2(c * 0.8 - s * 0.6, s * 0.8 + c * 0.6);
      lay(aAt.xyz + vec3(q.x * c + q.y * s, 0.0, q.y * c - q.x * s), aShape.z);
    }`, /* glsl */ `
    varying vec2 vAt; varying vec2 vSun; flat varying float vSide;
    float egg(vec2 p, vec2 at, vec2 size) { return length((p - at) / size) - 1.0; }
    float sole(vec2 p) { // below 0 inside the outline
      if (vSide == 0.0) {
        float toes = min(egg(p, vec2(-0.55, 0.45), vec2(0.27, 0.34)), egg(p, vec2(0.55, 0.45), vec2(0.27, 0.34)));
        toes = min(toes, min(egg(p, vec2(-0.2, 0.8), vec2(0.24, 0.3)), egg(p, vec2(0.2, 0.8), vec2(0.24, 0.3))));
        return min(toes, egg(p, vec2(0.0, -0.25), vec2(0.6, 0.5)));
      }
      p.x += 0.13 * vSide * smoothstep(-0.7, 0.9, p.y);
      float ball = egg(p, vec2(0.0, 0.36), vec2(0.9, 0.63)), heel = egg(p, vec2(0.0, -0.62), vec2(0.72, 0.42));
      float k = clamp(0.5 + 0.5 * (heel - ball), 0.0, 1.0);
      return mix(heel, ball, k) - 0.9 * k * (1.0 - k);
    }
    void main() {
      float d = sole(vAt), soft = max(0.1, fwidth(d));
      float hollow = 1.0 - smoothstep(-soft, soft * 0.5, d);
      float rim = smoothstep(0.0, 0.12, d) * (1.0 - smoothstep(0.14, 0.42, d));
      float lit = clamp((sole(vAt - vSun * 0.16) - sole(vAt + vSun * 0.16)) * 1.6, -1.0, 1.0);
      float tread = vSide == 0.0 ? 0.0 : sin(vAt.y * 21.0) * (1.0 - smoothstep(0.3, 1.2, fwidth(vAt.y * 21.0)));
      leave(-hollow * (0.4 + 0.05 * tread - 0.09 * lit) + rim * (0.09 + 0.14 * lit));
    }`, { aAt: 4, aShape: 4 });
  const ruts = marks("tyre-tracks", keep, uniform, ROOM.ruts, new THREE.PlaneGeometry(2, 1, 1, 2), /* glsl */ `
    attribute vec4 aFrom; attribute vec4 aTo; attribute vec4 aRun; varying vec3 vAt;
    void main() { // aFrom, aTo: x, y, z, yaw; aRun: when, half its width, metres rolled at either end
      float t = position.y + 0.5, yaw = mix(aFrom.w, aTo.w, t);
      vec3 at = mix(aFrom.xyz, aTo.xyz, t) + vec3(sin(yaw), 0.0, cos(yaw)) * position.x * aRun.y * 1.7;
      vAt = vec3(position.x * 1.7, mix(aRun.z, aRun.w, t), aRun.y);
      lay(at, aRun.x);
    }`, /* glsl */ `
    varying vec3 vAt;
    void main() {
      float x = abs(vAt.x), soft = max(0.1, fwidth(vAt.x));
      float hollow = 1.0 - smoothstep(1.0 - soft, 1.0 + soft * 0.5, x);
      float rim = smoothstep(1.0, 1.14, x) * (1.0 - smoothstep(1.2, 1.66, x));
      float run = (vAt.y + x * vAt.z * 0.7) * 78.0; // the blocks of the tread, in arrows
      float tread = smoothstep(-0.35, 0.35, sin(run)) * (1.0 - smoothstep(0.7, 2.2, fwidth(run)));
      float wall = smoothstep(0.62, 0.98, x);
      leave(-hollow * (0.33 + 0.09 * tread * (1.0 - wall) + 0.09 * wall) + rim * 0.15);
    }`, { aFrom: 4, aTo: 4, aRun: 4 });

  const now = () => uniform.uSeconds.value;
  const put = { aFrom: [0, 0, 0, 0], aTo: [0, 0, 0, 0], aRun: [0, 0, 0, 0] };
  const end = { aTo: [0, 0, 0, 0] };
  // Lay the live piece square to the travelled way, and mend the shared end of the piece before.
  function lay(wheel, x, y, z, len, chord, way, width) {
    const lim = min(0.38, 0.35 * len / (width * 0.85 || 1e-4));
    let b0, b1;
    if (ruts.live(wheel.prev)) {
      const turn = wrap(chord - wheel.prevChord), span = min(wheel.prevLen, PIECE);
      b0 = clamp(-turn * len / (span + len), -0.38 - turn, 0.38 - turn);
      b0 = clamp(b0, -lim, lim);
      b1 = clamp(-b0, -lim, lim);
      const fromYaw = wrap(chord + b0);
      end.aTo[0] = wheel.ax; end.aTo[1] = wheel.ay; end.aTo[2] = wheel.az;
      end.aTo[3] = wheel.prevYaw + wrap(fromYaw - wheel.prevYaw);
      ruts.write(wheel.prev, end);
      put.aFrom[3] = wheel.fromYaw = fromYaw;
    } else {
      b0 = clamp(wrap(wheel.aim - chord), -lim, lim);
      b1 = -b0;
      put.aFrom[3] = wheel.fromYaw = wrap(chord + b0);
    }
    put.aFrom[0] = wheel.ax; put.aFrom[1] = wheel.ay; put.aFrom[2] = wheel.az;
    put.aTo[0] = x; put.aTo[1] = y; put.aTo[2] = z; put.aTo[3] = wheel.fromYaw + (b1 - b0);
    put.aRun[0] = wheel.born; put.aRun[1] = width / 2;
    put.aRun[2] = wheel.run; put.aRun[3] = wheel.run + len;
    if (!ruts.live(wheel.piece)) { wheel.piece = ruts.add(put); } else { ruts.write(wheel.piece, put); }
    wheel.bx = x; wheel.by = y; wheel.bz = z;
    wheel.len = len; wheel.chord = chord; wheel.way = way;
  }
  return {
    meshes: [prints.mesh, ruts.mesh],
    step(ball, heel, y, side, ago = 0) {
      const dx = ball.x - heel.x, dz = ball.z - heel.z, long = hypot(dx, dz) * SHOE.long;
      if (!(long > 0.08 && Number.isFinite(y)) || bare(ball.x, y, ball.z)) { return; }
      prints.add({ aAt: [heel.x + dx * SHOE.middle, y, heel.z + dz * SHOE.middle, atan2(dx, dz)],
        aShape: [long * SHOE.broad / 2, long / 2, now() - ago, side] });
    },
    paw(x, y, z, yaw, size) { if (!bare(x, y, z)) { prints.add({ aAt: [x, y, z, yaw], aShape: [size, size, now(), 0] }); } },
    // The last piece of a rut reaches to the wheel. A bend, a reversal or its full length starts the next.
    roll(wheel, x, y, z, yaw, width) {
      if (!Number.isFinite(y) || bare(x, y, z)) { wheel.x = NaN; return; }
      const step = hypot(x - wheel.x, z - wheel.z);
      if (!(step <= APART)) {
        wheel.ax = wheel.x = x; wheel.ay = wheel.y = y; wheel.az = wheel.z = z;
        wheel.run = 0; wheel.piece = wheel.prev = -1; wheel.wait = 0.02;
        return;
      }
      wheel.x = x; wheel.y = y; wheel.z = z;
      if (wheel.piece < 0) {
        const len = hypot(x - wheel.ax, z - wheel.az);
        if (len < 0.005) { return; }
        const chord = atan2(wheel.az - z, x - wheel.ax);
        if (wheel.prev >= 0 && abs(wrap(chord - wheel.way)) > BACK) {
          wheel.prev = -1; wheel.wait = 0.02;
        }
        if (len < wheel.wait) { return; }
        wheel.born = now(); wheel.aim = chord;
        lay(wheel, x, y, z, len, chord, chord, width);
        return;
      }
      const d = hypot(x - wheel.bx, z - wheel.bz);
      if (d < 0.002) { return; }
      const way = atan2(wheel.bz - z, x - wheel.bx);
      if (abs(wrap(way - wheel.way)) > BACK || abs(wrap(way - wheel.chord)) > BACK) {
        wheel.run += wheel.len;
        wheel.ax = wheel.bx; wheel.ay = wheel.by; wheel.az = wheel.bz;
        wheel.piece = wheel.prev = -1; wheel.wait = 0.02;
        if (d >= 0.02) {
          wheel.born = now(); wheel.aim = way;
          lay(wheel, x, y, z, d, way, way, width);
        }
        return;
      }
      const dx = x - wheel.ax, dz = z - wheel.az, len = hypot(dx, dz), chord = atan2(-dz, dx);
      const offY = abs(wheel.by - (wheel.ay + (y - wheel.ay) * (wheel.len / len)));
      const turn = abs(wrap(way - wheel.aim)), bow = len * abs(wrap(chord - wheel.aim));
      if (wheel.len >= max(0.08, width) && (len > LONG || offY > 0.01 ||
          turn > (wheel.len > PIECE ? 0.04 : 0.16) || bow > 0.028)) {
        wheel.run += wheel.len;
        wheel.prev = wheel.piece; wheel.prevYaw = wheel.fromYaw;
        wheel.prevChord = wheel.chord; wheel.prevLen = wheel.len;
        wheel.ax = wheel.bx; wheel.ay = wheel.by; wheel.az = wheel.bz;
        wheel.piece = -1; wheel.wait = max(0.04, width * 0.35);
        if (abs(wrap(way - wheel.chord)) <= 0.36 || d >= wheel.wait) {
          wheel.born = now(); wheel.aim = way;
          lay(wheel, x, y, z, d, way, way, width);
        } else {
          wheel.way = way;
        }
        return;
      }
      lay(wheel, x, y, z, len, chord, way, width);
    },
    lift(wheel) { wheel.x = NaN; },
  };
}
