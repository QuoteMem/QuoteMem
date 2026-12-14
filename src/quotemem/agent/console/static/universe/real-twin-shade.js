/* QuoteMem memory universe: the sun's shadows of everything that stands still in a real place
   (imported by real-twin.js only).

   The realtime cascades follow the camera and end about 160 m out; the baked masks hold three hours of
   a summer day. For every other hour, and everywhere else, the houses, the monument and the trees are
   drawn once from the sun into two depth maps, one close over the plaza and one over the whole ring
   round it, and again only when the sun has moved.

   createStillShade({ renderer, sizes, work }) → shade:
     uniforms         to share with every material that asks (QM_STILL_GLSL: qmStillSun(p, n); QM_STILL_SOFT_GLSL: qmStillSoft(p, r), for a crown)
     set(list)        what casts: [{ geometry, material?, matrix (to the frame's metres), instances?: [Matrix4] , wide: also in the far map }]
     region(near, wide)  the maps' ground in the frame: [x0, x1, z0, z1, top] each (z south)
     aim(dir)         the sun in the frame; draws the maps if it has moved by STEP since the last time → a promise (done:
                      the maps are in use), or null. Drawn a few meshes at a time, each in a task of its own
                      (work(fn, rank)), into spare maps that take the place of the old ones once whole
     stats(), dispose() */
import * as THREE from "./three.js";

const STEP = Math.cos((0.3 * Math.PI) / 180); // the sun moves this far in a little over a minute
const PIECE = 260e3; // triangles in one task

export const QM_STILL_GLSL = `
uniform highp sampler2DShadow uQmStill0; uniform highp sampler2DShadow uQmStill1; uniform mat4 uQmStillM0; uniform mat4 uQmStillM1; uniform vec3 uQmStillOn; uniform vec4 uQmStillT;
float qmStillTap( highp sampler2DShadow m, vec3 c, float r, float metre, float deep ) {
  // what shades from far off has a wide soft edge (the sun is half a degree across), what stands close a sharp one:
  // a few asks how far up the ray the first thing stands (metre: one in the map, deep: one along the ray)
  float a = 6.2831853 * fract( 52.9829189 * fract( dot( gl_FragCoord.xy, vec2( 0.06711056, 0.00583715 ) ) ) ); vec2 u = vec2( cos( a ), sin( a ) ); vec2 v = vec2( - u.y, u.x );
  float far = 0.0; float w = max( r, 0.3 * metre );
  vec3 z = c.z - vec3( 14.0, 56.0, 126.0 ) * deep; u *= w; v *= w;
  far = 9.0 - dot( vec3( 0.5, 1.5, 2.5 ), vec3( texture( m, vec3( c.xy + u, z.x ) ) + texture( m, vec3( c.xy - u, z.x ) ), texture( m, vec3( c.xy + v, z.y ) ) + texture( m, vec3( c.xy - v, z.y ) ), texture( m, vec3( c.xy + u, z.z ) ) + texture( m, vec3( c.xy - u, z.z ) ) ) );
  u /= w; v /= w;
  r = max( r, 0.0047 * 14.0 * far * metre );
  // seven asks in a turned star, its turn another one from pixel to pixel
  float s = texture( m, c );
  s += texture( m, vec3( c.xy + u * r, c.z ) ) + texture( m, vec3( c.xy + ( - 0.5 * u + 0.866 * v ) * r, c.z ) ) + texture( m, vec3( c.xy + ( - 0.5 * u - 0.866 * v ) * r, c.z ) );
  r *= 0.52;
  s += texture( m, vec3( c.xy - u * r, c.z ) ) + texture( m, vec3( c.xy - ( - 0.5 * u + 0.866 * v ) * r, c.z ) ) + texture( m, vec3( c.xy - ( - 0.5 * u - 0.866 * v ) * r, c.z ) );
  return s / 7.0;
}
// whether the sun reaches a point of the frame (its surface's normal n keeps it off itself)
float qmStillSun( vec3 p, vec3 n ) {
  if ( uQmStillOn.x < 0.5 ) { return 1.0; }
  vec4 a = uQmStillM0 * vec4( p + n * 0.12, 1.0 ); vec2 e = min( a.xy, 1.0 - a.xy ); float k = smoothstep( 0.0, 0.03, min( e.x, e.y ) );
  float s = k > 0.0 ? qmStillTap( uQmStill0, vec3( a.xy, a.z - uQmStillT.x ), uQmStillT.y, uQmStillOn.y, uQmStillT.x * 10.0 ) : 1.0;
  if ( k >= 1.0 ) { return s; }
  vec4 b = uQmStillM1 * vec4( p + n * 0.5, 1.0 ); vec2 f = min( b.xy, 1.0 - b.xy );
  float w = min( f.x, f.y ) > 0.0 ? qmStillTap( uQmStill1, vec3( b.xy, b.z - uQmStillT.z ), uQmStillT.w, uQmStillOn.z, uQmStillT.z / 0.45 ) : 1.0;
  return mix( w, s, k );
}`;
// the same for something soft and large (a tree's crown): p is where the sun's ray leaves it, r how far round it to ask
// (metres). Its uniforms are those above: a shader takes one of the two.
export const QM_STILL_SOFT_GLSL = `
uniform highp sampler2DShadow uQmStill0; uniform highp sampler2DShadow uQmStill1; uniform mat4 uQmStillM0; uniform mat4 uQmStillM1; uniform vec3 uQmStillOn; uniform vec4 uQmStillT;
float qmStillSoft( vec3 p, float r ) {
  if ( uQmStillOn.x < 0.5 ) { return 1.0; }
  vec4 a = uQmStillM0 * vec4( p, 1.0 ); vec2 e = min( a.xy, 1.0 - a.xy ); vec2 o = vec2( 1.0, 0.4 ) * r;
  if ( min( e.x, e.y ) > 0.01 ) {
    a.z -= uQmStillT.x; o *= uQmStillOn.y;
    return 0.5 * ( texture( uQmStill0, vec3( a.xy + o, a.z ) ) + texture( uQmStill0, vec3( a.xy - o, a.z ) ) );
  }
  a = uQmStillM1 * vec4( p, 1.0 ); e = min( a.xy, 1.0 - a.xy );
  return min( e.x, e.y ) > 0.0 ? texture( uQmStill1, vec3( a.xy, a.z - uQmStillT.z ) ) : 1.0;
}`;

export function createStillShade({ renderer, sizes = [4096, 3072], work = (fn) => Promise.resolve(fn()) }) {
  const uniforms = {
    uQmStill0: { value: null }, uQmStill1: { value: null }, uQmStillM0: { value: new THREE.Matrix4() }, uQmStillM1: { value: new THREE.Matrix4() },
    uQmStillOn: { value: new THREE.Vector3(0, 0, 0) }, uQmStillT: { value: new THREE.Vector4(0, 0, 0, 0) },
  };
  const solid = new THREE.MeshDepthMaterial({ side: THREE.DoubleSide });
  const scene = new THREE.Scene(); scene.matrixAutoUpdate = false;
  const targets = [null, null]; const spares = [null, null]; const regions = [null, null]; const aimed = new THREE.Vector3(); let count = 0; let ms = 0; let triangles = 0; let dirty = false; let turn = 0; // turn: the drawing under way
  function drop(t) { if (t) { t.depthTexture.dispose(); t.dispose(); } }
  // a depth map to draw into, lit everywhere until it is drawn
  function target(w, h, was = null) {
    if (was && was.width === w && was.height === h) { return was; }
    drop(was);
    const t = new THREE.WebGLRenderTarget(w, h, { depthBuffer: true, format: THREE.RedFormat, generateMipmaps: false });
    t.depthTexture = new THREE.DepthTexture(w, h, THREE.UnsignedIntType); t.depthTexture.compareFunction = THREE.LessEqualCompare;
    t.depthTexture.minFilter = THREE.LinearFilter; t.depthTexture.magFilter = THREE.LinearFilter;
    const now = renderer.getRenderTarget(); renderer.setRenderTarget(t); renderer.clear(true, true, false); renderer.setRenderTarget(now); // a texture the shaders may bind at once
    return t;
  }
  function set(list) {
    turn += 1; // (a drawing under way has the wrong things in it)
    while (scene.children.length) { const o = scene.children[0]; if (o.isInstancedMesh) { o.dispose(); } scene.remove(o); }
    triangles = 0;
    for (const c of list) {
      const n = c.instances ? c.instances.length : 1;
      if (!n) { continue; }
      const o = c.instances ? new THREE.InstancedMesh(c.geometry, c.material || solid, n) : new THREE.Mesh(c.geometry, c.material || solid);
      if (c.instances) { c.instances.forEach((m, i) => o.setMatrixAt(i, m)); }
      o.matrixAutoUpdate = false; o.matrix.copy(c.matrix); o.frustumCulled = false; o.userData.wide = c.wide !== false;
      scene.add(o); triangles += (n * (c.geometry.index ? c.geometry.index.count : c.geometry.attributes.position.count)) / 3;
    }
    scene.updateMatrixWorld(true);
    dirty = true;
  }
  function region(near, wide) { regions[0] = near; regions[1] = wide; dirty = true; }
  const bias = new THREE.Matrix4().set(0.5, 0, 0, 0.5, 0, 0.5, 0, 0.5, 0, 0, 0.5, 0.5, 0, 0, 0, 1); const v = new THREE.Vector3(); const centre = new THREE.Vector3();
  function camera(r, dir) {
    const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
    centre.set((r[0] + r[1]) / 2, r[4] / 2, (r[2] + r[3]) / 2);
    cam.position.copy(centre).addScaledVector(dir, 4000); cam.up.set(0, 1, 0); if (dir.y > 0.999) { cam.up.set(0, 0, -1); } cam.lookAt(centre); cam.updateMatrixWorld(true);
    const lo = [Infinity, Infinity, Infinity]; const hi = [-Infinity, -Infinity, -Infinity];
    for (const x of [r[0], r[1]]) { for (const z of [r[2], r[3]]) { for (const y of [-6, r[4]]) { v.set(x, y, z).applyMatrix4(cam.matrixWorldInverse); [v.x, v.y, v.z].forEach((a, i) => { lo[i] = Math.min(lo[i], a); hi[i] = Math.max(hi[i], a); }); } } }
    Object.assign(cam, { left: lo[0], right: hi[0], bottom: lo[1], top: hi[1], near: -hi[2] - 500, far: -lo[2] + 20 });
    cam.updateProjectionMatrix();
    return { cam, wide: hi[0] - lo[0], tall: hi[1] - lo[1], deep: cam.far - cam.near };
  }
  // meshes in the order they came, so many triangles to a task
  function pieces(list) {
    const out = []; let sum = Infinity;
    for (const o of list) { const n = (o.count || 1) * (o.geometry.index ? o.geometry.index.count : o.geometry.attributes.position.count) / 3; if (sum + n > PIECE) { out.push([]); sum = 0; } out[out.length - 1].push(o); sum += n; }
    return out;
  }
  // these alone, over what the target holds, with the renderer as it was afterwards
  function into(rt, cam, list, clear) {
    const t0 = performance.now(); const was = { rt: renderer.getRenderTarget(), auto: renderer.autoClear, shadow: renderer.shadowMap.autoUpdate, xr: renderer.xr.enabled };
    renderer.shadowMap.autoUpdate = false; renderer.xr.enabled = false; renderer.autoClear = clear;
    scene.children.forEach((o) => { o.visible = list.includes(o); });
    renderer.setRenderTarget(rt); renderer.render(scene, cam);
    renderer.setRenderTarget(was.rt); renderer.autoClear = was.auto; renderer.shadowMap.autoUpdate = was.shadow; renderer.xr.enabled = was.xr;
    ms = Math.max(ms, performance.now() - t0);
  }
  async function draw(dir) {
    turn += 1; const mine = turn; const made = []; ms = 0;
    for (const i of [0, 1]) {
      if (!regions[i]) { continue; }
      const c = camera(regions[i], dir); const long = Math.min(sizes[i], renderer.capabilities.maxTextureSize);
      // texels as square as the sun's height allows: a low sun sees the ground as a narrow strip
      const k = Math.max(c.wide, c.tall); const w = Math.max(512, Math.round((long * c.wide) / k)); const h = Math.max(512, Math.min(long, Math.round((long * c.tall * 1.5) / k)));
      let first = true;
      for (const list of pieces(scene.children.filter((o) => i === 0 || o.userData.wide))) {
        await work(() => { if (mine === turn) { if (first) { spares[i] = target(w, h, spares[i]); } into(spares[i], c.cam, list, first); first = false; } }, 1);
        if (mine !== turn) { return; }
      }
      if (!first) { made.push({ i, c }); }
    }
    if (!made.length) { return; }
    for (const { i, c } of made) {
      [targets[i], spares[i]] = [spares[i], targets[i]]; uniforms[`uQmStill${i}`].value = targets[i].depthTexture;
      drop(spares[i]); spares[i] = null; // (made again in a minute, when the sun has moved)
      uniforms[`uQmStillM${i}`].value.multiplyMatrices(c.cam.projectionMatrix, c.cam.matrixWorldInverse).premultiply(bias);
      const T = uniforms.uQmStillT.value; const soft = (i === 0 ? 0.11 : 0.55) / c.wide; uniforms.uQmStillOn.value.setComponent(1 + i, 1 / c.wide);
      if (i === 0) { T.x = 0.10 / c.deep; T.y = soft; } else { T.z = 0.45 / c.deep; T.w = soft; }
    }
    uniforms.uQmStillOn.value.x = 1; count += 1;
  }
  function aim(dir) {
    if (!scene.children.length || !regions[0] || dir.y < 0.005) { return null; }
    if (!dirty && aimed.dot(dir) > STEP) { return null; }
    aimed.copy(dir).normalize(); dirty = false;
    return draw(aimed.clone());
  }
  for (const i of [0, 1]) { targets[i] = target(1, 1); uniforms[`uQmStill${i}`].value = targets[i].depthTexture; }
  return {
    uniforms, set, region, aim,
    stats() { return { drawn: count, longest: Math.round(ms), triangles: Math.round(triangles), sizes: targets.map((t) => [t.width, t.height]) }; },
    dispose() { set([]); solid.dispose(); [...targets, ...spares].forEach(drop); },
  };
}
