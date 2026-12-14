/* QuoteMem memory universe: a light meter for a real place (imported by real-twin.js only).

   One exposure for an hour of the day leaves a shaded front black and a sunlit stone white when the
   camera stands before either. As a camera's own meter does, this one looks at the picture drawn last:
   how bright the brighter fifth of what is not sky is, the middle of the frame counting most, against
   what the hour's own exposure is made for. Within a band round that nothing changes; past it the
   exposure follows part of the way, over about half a second.

   It all stays on the graphics card: a small map of the picture's brightness, one pixel that finds the
   level in it and moves toward its stops, and the frame's last pass, which reads that pixel. (Reading
   it back would hold the page up until the card has finished everything it was given.)

   METER: the band (stops), the share of what is past it, and the least and most it opens
   createMeter({ renderer, post }) → meter: look({ anchor, share, k }) once a frame (anchor: log2 of the
     brightness that needs no change; share: 0..1 of the stops, none at night; k: how far it moves in
     this frame), read() → Promise of { level, opened } (a check, never part of a frame), dispose() */
import * as THREE from "./three.js";

export const METER = Object.freeze({ band: 0.6, share: 0.8, least: -0.9, most: 1.6 });
const W = 32; const H = 18; const LOW = -14; const SPAN = 18; // log2 brightness in a byte: LOW .. LOW + SPAN
const VERT = "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }";
const f = (x) => x.toFixed(4);

// where the last pass takes its exposure (real-post.js)
const TAKES = ["uniform float uExposure;", "color *= uExposure;"];

export function createMeter({ renderer, post }) {
  const last = post.finalMat;
  if (!TAKES.every((s) => last.fragmentShader.includes(s))) { throw new Error("twin: the last pass takes no exposure"); }
  const target = (w, h, type) => {
    const rt = new THREE.WebGLRenderTarget(w, h, { type, depthBuffer: false, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter, generateMipmaps: false });
    const was = renderer.getRenderTarget(); renderer.setRenderTarget(rt); renderer.clear(true, false, false); renderer.setRenderTarget(was);
    return rt;
  };
  const map = target(W, H, THREE.UnsignedByteType);
  let now = target(1, 1, THREE.HalfFloatType); let next = target(1, 1, THREE.HalfFloatType); // x: stops open, y: the level
  const material = (fragmentShader, uniforms) => new THREE.ShaderMaterial({ vertexShader: VERT, fragmentShader, uniforms, depthTest: false, depthWrite: false, blending: THREE.NoBlending, toneMapped: false });
  const bright = material(`uniform sampler2D tScene; uniform highp sampler2D tDepth; varying vec2 vUv;
    void main() {
      float l = 0.0; float n = 0.0;
      for (int j = 0; j < 4; j++) { for (int i = 0; i < 4; i++) {
        vec2 p = vUv + (vec2(float(i), float(j)) - 1.5) / vec2(${f(W * 4)}, ${f(H * 4)});
        float solid = step(textureLod(tDepth, p, 0.0).r, 0.99999);
        float b = dot(textureLod(tScene, p, 0.0).rgb, vec3(0.2126, 0.7152, 0.0722));
        if (!(b >= 0.0 && b < 1e6)) { continue; } // (one pixel that is no number must not black out the picture)
        l += solid * clamp((log2(max(b, 1e-5)) - (${f(LOW)})) / ${f(SPAN)}, 0.0, 1.0); n += solid;
      } }
      gl_FragColor = vec4(n > 0.0 ? l / n : 0.0, n / 16.0, 0.0, 1.0);
    }`, { tScene: { value: post.sceneRT.texture }, tDepth: { value: post.sceneRT.depthTexture } });
  const level = material(`uniform sampler2D tMap; uniform sampler2D tWas; uniform float uAnchor; uniform float uShare; uniform float uK;
    // how much of the weight lies at or under brightness v (x), and all of it (y)
    vec2 under(float v) {
      vec2 s = vec2(0.0);
      for (int y = 0; y < ${H}; y++) { for (int x = 0; x < ${W}; x++) {
        vec2 c = texelFetch(tMap, ivec2(x, y), 0).rg; vec2 d = (vec2(float(x), float(y)) + 0.5) / vec2(${f(W)}, ${f(H)}) * 2.0 - 1.0;
        float k = c.y * exp(-dot(d, d) * 1.2); s += vec2(step(c.x, v), 1.0) * k;
      } }
      return s;
    }
    void main() {
      float was = texelFetch(tWas, ivec2(0), 0).r; if (!(abs(was) < 16.0)) { was = 0.0; } float lo = 0.0; float hi = 1.0; float all = under(1.0).y;
      for (int i = 0; i < 8; i++) { float mid = (lo + hi) * 0.5; if (under(mid).x >= all * 0.8) { hi = mid; } else { lo = mid; } }
      float at = ${f(LOW)} + hi * ${f(SPAN)}; float d = uAnchor - at;
      float stops = all > 2.0 ? clamp(sign(d) * max(0.0, abs(d) - ${f(METER.band)}) * ${f(METER.share)}, ${f(METER.least)}, ${f(METER.most)}) * uShare : 0.0;
      gl_FragColor = vec4(mix(was, stops, uK), at, 0.0, 1.0);
    }`, { tMap: { value: map.texture }, tWas: { value: now.texture }, uAnchor: { value: 0 }, uShare: { value: 1 }, uK: { value: 1 } });
  const whole = last.fragmentShader; const open = { value: now.texture };
  last.uniforms.tOpen = open;
  last.fragmentShader = whole.replace(TAKES[0], `${TAKES[0]} uniform sampler2D tOpen;`).replace(TAKES[1], "color *= uExposure * exp2(texelFetch(tOpen, ivec2(0), 0).r);");
  last.needsUpdate = true;
  const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), bright); quad.frustumCulled = false;
  const scene = new THREE.Scene(); scene.add(quad); const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const draw = (m, rt) => { quad.material = m; renderer.setRenderTarget(rt); renderer.render(scene, camera); };
  const seen = [0, 0]; // the size of the picture last asked
  return {
    look({ anchor, share = 1, k = 1 }) {
      if (post.sceneRT.width < 8) { return; } // nothing drawn yet
      // a picture of another size is asked only once it has been drawn: its depth, bound before that, would be laid out at the old size
      const { width, height } = post.sceneRT; if (width !== seen[0] || height !== seen[1]) { seen[0] = width; seen[1] = height; return; }
      const was = renderer.getRenderTarget(); const shadows = renderer.shadowMap.autoUpdate; renderer.shadowMap.autoUpdate = false;
      const u = level.uniforms; u.uAnchor.value = anchor; u.uShare.value = share; u.uK.value = k; u.tWas.value = now.texture;
      draw(bright, map); draw(level, next);
      [now, next] = [next, now]; open.value = now.texture;
      renderer.setRenderTarget(was); renderer.shadowMap.autoUpdate = shadows;
    },
    async read() {
      const out = new Uint16Array(4); await renderer.readRenderTargetPixelsAsync(now, 0, 0, 1, 1, out);
      return { opened: THREE.DataUtils.fromHalfFloat(out[0]), level: THREE.DataUtils.fromHalfFloat(out[1]) };
    },
    dispose() { last.fragmentShader = whole; delete last.uniforms.tOpen; last.needsUpdate = true; [map, now, next].forEach((rt) => rt.dispose()); bright.dispose(); level.dispose(); quad.geometry.dispose(); },
  };
}
