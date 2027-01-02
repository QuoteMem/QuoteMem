/* The street trees of a real place, drawn (imported by real-twin.js only;
   grown by real-twin-crown.js in the worker).

   createTwinTrees({ renderer, camera, parent, quality, keep, culler, grower, arrivals, light, air, seed }) → trees, with
   the plant(), frame(), stand(), stats(), dispose(), group and ready of real-veg.js (which draws the ordinary look's):
     parent: the group they stand in (metres, y up).
     light: { uniforms: the place's own light, the one its houses are lit by (uQmSunW, uQmSunC, uQmSky,
       uQmBounce), its still shadow maps (real-twin-shade.js) and uQmFrame, sun(out): the sun's direction in the parent }.
     plant({ trees: [{ x, y, z, kind, wide, tall, yaw? }], before, shown }): kind is one of real-twin-crown.js's; wide, tall:
       this one's size over the kind's own.

   A few trees of each kind are grown and every planted one is a copy with its own turn, lean, size and green. Three
   levels: near (every card bent, the twigs), middle (fewer, larger cards, the limbs) and far (two pictures of the tree
   from 24 sides, what the sun gives it and what the sky gives it, put together in the light of the moment).

   The light is the place's own and no reflected sky: the sun as the crown lets it through (baked, for the sun's
   direction now) times what stands between the crown and the sun (the still maps, asked where the sun's ray leaves the
   crown, so a tree is not shaded twice by itself), the sky as far as the crown is open to it, the ground's
   bounce from below, and the sun through the leaves. No gloss: one glossy leaf far off is a white dot. */

import * as THREE from "./three.js";
import { CROWNS, LOW_EL, MID_EL, SUN_LOW, SUN_MID } from "./real-twin-crown.js";
import { QM_STILL_SOFT_GLSL } from "./real-twin-shade.js";
import { hashString } from "./real-veg-grow.js";
import { LEAF_CLEARANCE } from "./real-edge.js";

const TAU = Math.PI * 2; const UP = new THREE.Vector3(0, 1, 0);
// the near level within NEAR metres (at most so many trees), the middle one to FAR
const NEAR = { high: [40, 20], medium: [32, 14], low: [24, 8] }; const FAR = { high: 130, medium: 105, low: 80 };
const VARIANTS = { high: { plane: 2, lime: 2, egg: 2, chestnut: 2 } };
const VIEWS = 8; const ROWS = [0.1, 0.5, 0.95]; // the far pictures' bearings, and their heights (radians)
const CELL = { high: 128, medium: 96, low: 96 };
const KINDS = Object.keys(CROWNS); const MOST = 12; // templates at most

const f1 = (x) => x.toFixed(4);
const VERTEX = /* glsl */ `
  #include <common>
  #include <fog_pars_vertex>
  attribute vec4 aWind; attribute vec4 aSun0; attribute vec4 aSun1; attribute vec4 aSun2; attribute vec4 aSun3; attribute vec3 aTint;
  uniform float uTime; uniform vec3 uWind; uniform vec3 uSunS; uniform vec3 uCrownC; uniform vec3 uCrownR; uniform mat4 uQmFrame;
  varying vec2 vUv; varying vec3 vN; varying vec3 vW; varying vec3 vTint; varying vec2 vLit; varying vec3 vOut; // vLit: the sun its crown lets through, the sky it sees; vOut: where the sun's ray leaves the crown
  // how much of a sun from d its own crown lets through here: between the two baked bearings nearest it, and the two heights
  vec4 qmNear( float a, vec4 k, float n ) { vec4 e = abs( a - k ); return max( vec4( 0.0 ), 1.0 - min( e, n - e ) ); }
  float qmThrough( vec3 d ) {
    float el = asin( clamp( d.y, - 1.0, 1.0 ) ); float az = fract( atan( d.z, d.x ) / 6.2831853 ); float a = az * ${f1(SUN_LOW)}; float b = az * ${f1(SUN_MID)};
    float low = dot( aSun0, qmNear( a, vec4( 0.0, 1.0, 2.0, 3.0 ), ${f1(SUN_LOW)} ) ) + dot( aSun1, qmNear( a, vec4( 4.0, 5.0, 6.0, 7.0 ), ${f1(SUN_LOW)} ) );
    float mid = dot( aSun2, qmNear( b, vec4( 0.0, 1.0, 2.0, 3.0 ), ${f1(SUN_MID)} ) ) + dot( aSun3.xy, qmNear( b, vec4( 4.0, 5.0, 4.0, 5.0 ), ${f1(SUN_MID)} ).xy );
    return mix( mix( low, mid, smoothstep( ${f1(LOW_EL)}, ${f1(MID_EL)}, el ) ), aSun3.z, clamp( ( el - ${f1(MID_EL)} ) / ${f1(Math.PI / 2 - MID_EL)}, 0.0, 1.0 ) );
  }
  // a very slight wind: each limb on its own beat, each twig's tip a little more
  vec3 qmBlow( vec3 p, vec3 n, float seed ) {
    float gust = uWind.z * ( 0.65 + 0.35 * sin( uTime * 0.31 + seed * 6.0 ) ); float beat = ( aWind.x + seed ) * 6.2831853;
    return p + vec3( uWind.x, 0.12, uWind.y ) * gust * aWind.y * 0.035 * ( sin( uTime * 1.15 + beat ) + 0.5 * sin( uTime * 1.9 + beat * 1.7 ) ) + n * gust * aWind.z * 0.016 * sin( uTime * ( 2.6 + 1.4 * aWind.w ) + aWind.w * 40.0 );
  }`;
const MAIN = /* glsl */ `
    #ifdef USE_INSTANCING
      mat4 qmI = instanceMatrix;
    #else
      mat4 qmI = mat4( 1.0 );
    #endif
    mat3 qmT = mat3( qmI ); vec3 qmS2 = vec3( dot( qmT[0], qmT[0] ), dot( qmT[1], qmT[1] ), dot( qmT[2], qmT[2] ) );
    vec2 qmRoot = floor( qmI[3].xz * 4.0 ); float qmSeed = fract( sin( dot( qmRoot, vec2( 12.9898, 78.233 ) ) ) * 43758.5453 );`;
const LEAF_VERTEX = VERTEX + /* glsl */ `
  void main() {
    ${MAIN}
    vec3 p = qmBlow( position, normal, qmSeed );
    vec4 w = modelMatrix * qmI * vec4( p, 1.0 );
    vec3 d = normalize( ( uSunS * qmT ) / qmS2 ); // the sun from the tree's own side
    float through = qmThrough( d );
    #ifndef QM_BAKE
      // out of the crown along the ray: there the houses and the other trees begin
      vec3 o = ( position - uCrownC ) / uCrownR; vec3 e = d / uCrownR; float A = dot( e, e ); float B = dot( o, e ); float D = B * B - A * ( dot( o, o ) - 1.0 );
      float t = D > 0.0 ? max( 0.0, ( sqrt( D ) - B ) / A ) : 0.0;
      vOut = ( uQmFrame * modelMatrix * qmI * vec4( position + d * ( t + 0.7 ), 1.0 ) ).xyz; // (asked in the fragment: an Intel card dies of a shadow map in this shader)
    #endif
    vLit = vec2( through, aSun3.w );
    vUv = uv; vW = w.xyz; vN = normalize( mat3( modelMatrix ) * ( ( qmT * ( normal / qmS2 ) ) ) );
    float h2 = fract( qmSeed * 57.31 ); float h3 = fract( qmSeed * 131.7 );
    vTint = aTint * 1.6 * ( 1.0 + vec3( 0.16, 0.1, - 0.06 ) * ( h2 - 0.5 ) ) * ( 0.9 + 0.2 * h3 );
    vec4 mvPosition = viewMatrix * w; gl_Position = projectionMatrix * mvPosition;
    #include <fog_vertex>
  }`;
const FRAGMENT = /* glsl */ `
  #include <common>
  #include <fog_pars_fragment>
  uniform sampler2D uMap; uniform sampler2D uTilt; uniform vec3 uQmSunW; uniform vec3 uQmSunC; uniform vec3 uQmSky; uniform vec3 uQmBounce;
  uniform vec3 uView; uniform float uPass;
  varying vec2 vUv; varying vec3 vN; varying vec3 vW; varying vec3 vTint; varying vec2 vLit; varying vec3 vOut;
  ${QM_STILL_SOFT_GLSL}
  // the texture's axes on the surface, from how it changes over a pixel
  void qmAxes( out vec3 T, out vec3 B ) {
    vec3 q0 = dFdx( vW ); vec3 q1 = dFdy( vW ); vec2 s0 = dFdx( vUv ); vec2 s1 = dFdy( vUv ); float k = sign( s0.x * s1.y - s1.x * s0.y );
    T = q0 * s1.y - q1 * s0.y; B = q1 * s0.x - q0 * s1.x; T *= k / max( length( T ), 1e-9 ); B *= k / max( length( B ), 1e-9 );
  }`;
const LEAF_FRAGMENT = FRAGMENT + /* glsl */ `
  #ifndef QM_BAKE
    ${LEAF_CLEARANCE}
  #endif
  void main() {
    vec4 tx = texture2D( uMap, vUv );
    #ifdef QM_BAKE
      if ( tx.a < 0.5 ) { discard; }
      float a = 1.0;
    #else
      float a = smoothstep( 0.4, 0.4 + max( fwidth( tx.a ), 0.02 ), tx.a );
      if ( a <= 0.0 ) { discard; }
      clearView((viewMatrix * vec4(vW, 1.0)).xyz);
    #endif
    #ifdef QM_BAKE
      float through = max( vLit.x, 0.0 );
    #else
      float through = vLit.x > 0.02 ? vLit.x * qmStillSoft( vOut, 0.5 ) : 0.0; // (deep in the crown no sun comes anyway)
    #endif
    vec3 leaf = tx.rgb * vTint; leaf = mix( vec3( dot( leaf, vec3( 0.3, 0.6, 0.1 ) ) ), leaf, 0.6 ) * 1.05; vec3 tilt = texture2D( uTilt, vUv ).xyz; vec3 T; vec3 B; qmAxes( T, B );
    vec3 n = normalize( normalize( vN ) + ( T * ( tilt.x * 2.0 - 1.0 ) + B * ( tilt.y * 2.0 - 1.0 ) ) * 0.95 );
    #ifdef QM_BAKE
      vec3 V = uView;
    #else
      vec3 V = normalize( cameraPosition - vW );
    #endif
    float nl = dot( n, uQmSunW ); float lit = max( 0.0, ( nl + 0.22 ) / 1.22 );
    // the sun through a leaf: yellow-green, strongest looking toward it
    vec3 thin = pow( leaf, vec3( 0.82 ) ) * vec3( 0.92, 0.84, 0.27 ) * tilt.z; float back = clamp( 0.3 - 0.7 * nl, 0.0, 1.0 ); float toward = max( 0.0, dot( - V, uQmSunW ) ); toward *= toward;
    vec3 sun = leaf * lit + thin * back * ( 0.4 + 1.7 * toward );
    vec3 deep = thin * 0.1 * sqrt( through ); // what the crown's other leaves pass on
    float up = 0.5 + 0.5 * n.y; float see = vLit.y;
    #ifdef QM_BAKE
      gl_FragColor = vec4( sqrt( clamp( uPass < 0.5 ? sun * through + deep : leaf * see * ( 0.55 + 0.45 * up ), 0.0, 1.0 ) ), 1.0 );
    #else
      vec3 sky = uQmSky * see * ( 0.3 + 0.7 * up ) + uQmBounce * ( 1.0 - 0.7 * up ) * ( 0.35 + 0.65 * see );
      gl_FragColor = vec4( ( uQmSunC * ( through * sun + deep ) + sky * leaf + uQmSky * see * see * 0.03 * up ) * RECIPROCAL_PI, a );
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
      #include <fog_fragment>
    #endif
  }`;
const BARK_FRAGMENT = FRAGMENT + /* glsl */ `
  void main() {
    vec3 bark = texture2D( uMap, vUv ).rgb; vec3 tilt = texture2D( uTilt, vUv ).xyz; vec3 T; vec3 B; qmAxes( T, B );
    vec3 n = normalize( normalize( vN ) + ( T * ( tilt.x * 2.0 - 1.0 ) + B * ( tilt.y * 2.0 - 1.0 ) ) * 0.9 );
    float nl = max( 0.0, dot( n, uQmSunW ) ); float up = 0.5 + 0.5 * n.y; float see = vLit.y;
    #ifdef QM_BAKE
      gl_FragColor = vec4( sqrt( clamp( uPass < 0.5 ? bark * nl * max( vLit.x, 0.0 ) : bark * see * ( 0.55 + 0.45 * up ), 0.0, 1.0 ) ), 1.0 );
    #else
      gl_FragColor = vec4( bark * ( uQmSunC * ( nl > 0.0 ? max( vLit.x, 0.0 ) * qmStillSoft( vOut, 0.4 ) : 0.0 ) * nl + uQmSky * see * ( 0.25 + 0.75 * up ) + uQmBounce * ( 1.0 - 0.6 * up ) * ( 0.35 + 0.65 * see ) ) * RECIPROCAL_PI, 1.0 );
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
      #include <fog_fragment>
    #endif
  }`;
// the far cards: the two nearest pictures of the tree, mixed, its light put together now
const FAR_VERTEX = /* glsl */ `
  #include <common>
  #include <fog_pars_vertex>
  attribute float aTree; uniform vec4 uTree[${MOST}]; uniform vec4 uTreeC[${MOST}]; // [the picture's middle height, half its side, the crown's radius, half its height], [the crown's middle]
  uniform vec2 uGrid; uniform vec3 uSunS; uniform mat4 uQmFrame;
  varying vec4 vUv; varying float vMix; varying vec3 vTint; varying float vHigh; varying vec3 vOut;
  void main() {
    int id = int( aTree + 0.5 ); vec4 tp = uTree[id]; mat4 qmI = instanceMatrix; vec3 s = vec3( length( qmI[0].xyz ), length( qmI[1].xyz ), length( qmI[2].xyz ) );
    vec4 c = modelMatrix * qmI * vec4( 0.0, tp.x, 0.0, 1.0 ); vec3 eye = transpose( mat3( modelMatrix ) ) * ( cameraPosition - c.xyz ); vec3 v = normalize( eye );
    float a = fract( atan( v.z, v.x ) / 6.2831853 + 1.0 ) * ${f1(VIEWS)}; float a0 = floor( a ); vMix = a - a0; a0 = mod( a0, ${f1(VIEWS)} ); float a1 = mod( a0 + 1.0, ${f1(VIEWS)} ); vMix = smoothstep( 0.2, 0.8, vMix );
    float el = asin( clamp( v.y, - 1.0, 1.0 ) ); float row = el < ${f1((ROWS[0] + ROWS[1]) / 2)} ? 0.0 : el < ${f1((ROWS[1] + ROWS[2]) / 2)} ? 1.0 : 2.0;
    vec2 at = vec2( mod( aTree, 2.0 ) * ${f1(VIEWS)}, floor( aTree / 2.0 ) * ${f1(ROWS.length)} + row );
    vUv = vec4( at + vec2( a0, 0.0 ) + uv, at + vec2( a1, 0.0 ) + uv ) / uGrid.xyxy;
    vec3 side = normalize( cross( vec3( 0.0, 1.0, 0.0 ), v ) ); vec3 up = cross( v, side );
    vec3 q = ( side * ( uv.x - 0.5 ) * s.x + up * ( uv.y - 0.5 ) * mix( s.x, s.y, up.y ) ) * 2.0 * tp.y; // round the middle, in the parent's metres
    vec4 w = c + modelMatrix * vec4( q, 0.0 );
    // the sun at this corner of the crown, past the houses and the trees before it
    vec3 d = normalize( uSunS / s ); vec3 R = vec3( tp.z, tp.w, tp.z ); vec3 p = q / s; vec3 o = ( p + vec3( 0.0, tp.x, 0.0 ) - uTreeC[id].xyz ) / R; o /= max( 1.0, length( o ) ); p = o * R + uTreeC[id].xyz; vec3 e = d / R;
    float A = dot( e, e ); float B = dot( o, e ); float t = ( sqrt( max( 0.0, B * B - A * ( dot( o, o ) - 1.0 ) ) ) - B ) / A;
    vOut = ( uQmFrame * modelMatrix * qmI * vec4( p + d * ( t + 0.7 ), 1.0 ) ).xyz; vHigh = uv.y;
    float seed = fract( sin( dot( floor( qmI[3].xz * 4.0 ), vec2( 12.9898, 78.233 ) ) ) * 43758.5453 );
    vTint = ( 1.0 + vec3( 0.16, 0.1, - 0.06 ) * ( fract( seed * 57.31 ) - 0.5 ) ) * ( 0.9 + 0.2 * fract( seed * 131.7 ) );
    vec4 mvPosition = viewMatrix * w; gl_Position = projectionMatrix * mvPosition;
    #include <fog_vertex>
  }`;
const FAR_FRAGMENT = /* glsl */ `
  #include <common>
  #include <fog_pars_fragment>
  uniform sampler2D uFarSun; uniform sampler2D uFarSky; uniform vec3 uQmSunC; uniform vec3 uQmSky; uniform vec3 uQmBounce;
  varying vec4 vUv; varying float vMix; varying vec3 vTint; varying float vHigh; varying vec3 vOut;
  ${QM_STILL_SOFT_GLSL}
  void main() {
    vec4 s = mix( texture2D( uFarSun, vUv.xy ), texture2D( uFarSun, vUv.zw ), vMix ); vec4 k = mix( texture2D( uFarSky, vUv.xy ), texture2D( uFarSky, vUv.zw ), vMix );
    float a = smoothstep( 0.36, 0.36 + max( fwidth( s.a ), 0.05 ), s.a );
    if ( a <= 0.0 ) { discard; }
    vec3 sun = s.rgb / max( s.a, 0.05 ); vec3 sky = k.rgb / max( k.a, 0.05 ); // (both roots, weighted by the leaves' share of the texel)
    gl_FragColor = vec4( vTint * ( uQmSunC * qmStillSoft( vOut, 0.9 ) * sun * sun + sky * sky * ( uQmSky * ( 0.55 + 0.45 * vHigh ) + uQmBounce * ( 0.75 - 0.45 * vHigh ) ) ) * RECIPROCAL_PI, a );
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
    #include <fog_fragment>
  }`;

function geometryOf(part) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(part.position, 3)); g.setAttribute("normal", new THREE.BufferAttribute(part.normal, 4, true)); g.setAttribute("uv", new THREE.BufferAttribute(part.uv, 2));
  g.setAttribute("aWind", new THREE.BufferAttribute(part.wind, 4, true));
  const ib = new THREE.InterleavedBuffer(part.light, 16); for (let i = 0; i < 4; i++) { g.setAttribute("aSun" + i, new THREE.InterleavedBufferAttribute(ib, 4, i * 4, true)); }
  if (part.color) { g.setAttribute("aTint", new THREE.BufferAttribute(part.color, 4, true)); }
  g.setIndex(new THREE.BufferAttribute(part.index, 1)); g.computeBoundingSphere();
  return g;
}
const tris = (g) => g.index.count / 3;

export function createTwinTrees({ renderer, camera, parent, compact = false, staticGeometry, quality = "high", keep = (x) => x,
  culler, grower, arrivals, light, air = (m) => m, seed = 7, onTree, walkEye }) {
  const Q = NEAR[quality] ? quality : "high"; const many = (kind) => (VARIANTS[Q] || {})[kind] || 1;
  const group = new THREE.Group(); group.name = "vegetation"; group.visible = false; parent.add(group); // until everything here is ready
  const own = (x) => { mine.push(x); keep(x); return x; }; const mine = [];
  const U = { uTime: { value: 0 }, uWind: { value: new THREE.Vector3(0.8, 0.6, 1) }, uSunS: { value: new THREE.Vector3(0, 1, 0) }, ...light.uniforms };
  const toSun = light.sun; const noFog = () => THREE.UniformsUtils.clone(THREE.UniformsLib.fog);
  const t00 = performance.now(); let genMs = 0;
  const grown = new Map(); const grow = (kind, v) => { const key = kind + ":" + v; if (!grown.has(key)) { grown.set(key, grower.run("crown", kind, hashString(key, seed))); } return grown.get(key); };
  const BARKS = ["plane", "lime", "maple"]; const twigsMade = grower.run("twigs", seed); const barksMade = BARKS.map((b) => grower.run("bark", b, seed + b.length));
  for (const kind of KINDS) { for (let v = 0; v < many(kind); v++) { grow(kind, v); } }

  /* pictures and materials */
  let twigs = null; let tilt = null; const barks = {};
  async function pictures() {
    const a = await twigsMade;
    const of = (levels, srgb) => {
      if (compact) { levels.splice(0, 1); }
      const { data, width, height } = levels[0];
      const t = own(new THREE.DataTexture(data, width, height, THREE.RGBAFormat));
      t.mipmaps = levels; t.generateMipmaps = false;
      t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter;
      t.anisotropy = 4; t.flipY = false;
      if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
      if (compact) { t.onUpdate = () => { levels.length = 0; t.image.data = null; }; }
      t.needsUpdate = true;
      return t;
    };
    twigs = of(a.levels, true); tilt = of(a.normal, false);
    for (const [i, name] of BARKS.entries()) {
      const b = await barksMade[i];
      const mk = (data, srgb) => { const t = own(new THREE.DataTexture(data, b.size, b.size, THREE.RGBAFormat)); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter; t.anisotropy = 4; t.flipY = false; if (srgb) { t.colorSpace = THREE.SRGBColorSpace; } t.needsUpdate = true; return t; };
      barks[name] = { map: mk(b.color, true), tilt: mk(b.normal, false) };
      if (compact) {
        for (const t of Object.values(barks[name])) { t.onUpdate = () => { t.image.data = null; }; }
      }
    }
  }
  // a template's own material (its crown's place); all share one program. bake: for the far pictures
  function material(tp, leaf, bake) {
    const b = barks[CROWNS[tp.kind].bark];
    const m = new THREE.ShaderMaterial({
      name: leaf ? "TwinLeaf" : "TwinBark", vertexShader: LEAF_VERTEX, fragmentShader: leaf ? LEAF_FRAGMENT : BARK_FRAGMENT, fog: !bake, side: leaf ? THREE.DoubleSide : THREE.FrontSide,
      defines: bake ? { QM_BAKE: "" } : {},
      uniforms: { ...noFog(), ...U, uMap: { value: leaf ? twigs : b.map }, uTilt: { value: leaf ? tilt : b.tilt }, uCrownC: { value: new THREE.Vector3(tp.crown.x, tp.crown.y, tp.crown.z) }, uCrownR: { value: new THREE.Vector3(tp.crown.rx, tp.crown.ry, tp.crown.rx) }, uView: bakeView, uPass: bakePass, ...(bake ? { uQmSunW: U.uSunS, uTime: { value: 0 } } : {}) },
    });
    if (leaf && !bake) { m.uniforms.uWalkEye = { value: walkEye }; }
    m.alphaToCoverage = leaf && !bake; m.userData.pictures = [m.uniforms.uMap.value, m.uniforms.uTilt.value];
    return own(bake ? m : air(m, leaf ? "twin-leaf" : "twin-bark"));
  }
  const bakeView = { value: new THREE.Vector3(0, 0, 1) }; const bakePass = { value: 0 };
  // what they look like from the sun, in the still maps: those have wide texels, and a high cut keeps the gaps that let
  // the sun through
  function depthMaterial(leaf) {
    const m = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, map: leaf ? twigs : null, alphaTest: leaf ? 0.8 : 0, side: leaf ? THREE.DoubleSide : THREE.FrontSide });
    return own(m);
  }
  let depthLeaf = null; let depthBark = null;

  /* the trees */
  const templates = []; const byKey = new Map(); const trees = [];
  async function template(kind, v) {
    const key = kind + ":" + v; if (byKey.has(key)) { return byKey.get(key); }
    const g = await grow(kind, v); if (byKey.has(key)) { return byKey.get(key); }
    const lods = g.lods.map((l) => ({ bark: own(geometryOf(l.bark)), leaves: own(geometryOf(l.leaves)), stats: l.stats }));
    const box = new THREE.Box3().setFromBufferAttribute(lods[0].leaves.attributes.position).union(new THREE.Box3().setFromBufferAttribute(lods[0].bark.attributes.position));
    const tp = { key, kind, index: templates.length, lods, crown: g.crown, height: g.height, centre: (box.min.y + box.max.y) / 2, half: (Math.max(box.max.y - box.min.y, 2 * Math.max(-box.min.x, box.max.x, -box.min.z, box.max.z)) / 2) * 1.03, instances: [], meshes: [], lists: [[], []] };
    tp.leaf = material(tp, true, false); tp.bark = material(tp, false, false);
    templates.push(tp); byKey.set(key, tp);
    return tp;
  }
  const uTree = { value: Array.from({ length: MOST }, () => new THREE.Vector4()) }; const uTreeC = { value: Array.from({ length: MOST }, () => new THREE.Vector4()) };
  let far = null; let ready = false;
  async function plant({ trees: want = [], before = async () => {}, shown = async () => {} } = {}) {
    await pictures(); depthLeaf = depthMaterial(true); depthBark = depthMaterial(false);
    const q = new THREE.Quaternion(); const e = new THREE.Euler();
    for (const t of want) {
      const h = hashString("tree" + Math.round(t.x * 10) + ":" + Math.round(t.z * 10)); const part = (k) => ((h >>> k) % 1000) / 1000;
      const tp = await template(t.kind, h % many(t.kind)); const wide = (t.wide || 1) * (0.93 + 0.14 * part(8)); const tall = (t.tall || 1) * (0.95 + 0.1 * part(13));
      e.set((part(3) - 0.5) * 0.07, t.yaw !== undefined ? t.yaw : part(4) * TAU, (part(17) - 0.5) * 0.07, "XYZ");
      const tr = { x: t.x, y: t.y || 0, z: t.z, wide, tall, tp, m: new THREE.Matrix4().compose(new THREE.Vector3(t.x, (t.y || 0) - 0.04, t.z), q.setFromEuler(e), new THREE.Vector3(wide, tall, wide)) };
      tr.far = new THREE.Matrix4().compose(new THREE.Vector3(t.x, t.y || 0, t.z), new THREE.Quaternion(), new THREE.Vector3(wide, tall, wide)); // (the pictures are lit for the tree unturned)
      trees.push(tr); tp.instances.push(tr);
      onTree?.(t, tr, tp.height * tall);
    }
    // Each template now owns its buffers. The completed jobs also hold unused variants.
    if (compact) { grown.clear(); barksMade.length = 0; }
    const instanced = (geometry, mat) => { const m = new THREE.InstancedMesh(geometry, mat, 1); m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); m.matrixAutoUpdate = false; m.count = 0; group.add(m); return m; };
    for (const tp of templates) {
      tp.meshes = tp.lods.map((lod, l) => {
        if (compact) { staticGeometry(lod.bark); staticGeometry(lod.leaves); }
        const bark = instanced(lod.bark, tp.bark); const leaves = instanced(lod.leaves, tp.leaf); const n = tp.instances.length;
        for (const m of [bark, leaves]) { m.instanceMatrix = new THREE.InstancedBufferAttribute(new Float32Array(n * 16), 16); m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); m.renderOrder = l - 2; } // (their shade is the still maps': there it has gaps and a soft edge, and the cascades near the camera stay cheap)
        return { bark: culler.watch(bark), leaves: culler.watch(leaves) };
      });
      const i = tp.index; uTree.value[i].set(tp.centre, tp.half, tp.crown.rx, tp.crown.ry); uTreeC.value[i].set(tp.crown.x, tp.crown.y, tp.crown.z, 0);
    }
    const n = Math.max(1, trees.length);
    const mat = own(new THREE.ShaderMaterial({ name: "TwinFarTree", vertexShader: FAR_VERTEX, fragmentShader: FAR_FRAGMENT, fog: true, uniforms: { ...noFog(), ...U, uTree, uTreeC, uGrid: { value: new THREE.Vector2(1, 1) }, uFarSun: { value: null }, uFarSky: { value: null } } }));
    mat.alphaToCoverage = true; air(mat, "twin-far-tree");
    far = new THREE.InstancedMesh(own(new THREE.PlaneGeometry(1, 1).translate(0.5, 0.5, 0)), mat, n); far.geometry.setAttribute("aTree", new THREE.InstancedBufferAttribute(new Float32Array(n), 1));
    far.count = 0; far.frustumCulled = false; far.visible = false; far.matrixAutoUpdate = false; group.add(far);
    genMs = Math.round(performance.now() - t00);
    await before();
    toSun(U.uSunS.value); await takePictures();
    eye.copy(camera.position); parent.worldToLocal(eye); relod(); last.copy(eye); ready = true;
    const meshes = []; group.traverse((o) => { if (o.isMesh) { meshes.push(o); } });
    await arrivals.bring(group);
    await shown(meshes);
    return { genMs };
  }

  /* the far pictures: each tree from VIEWS bearings and ROWS heights, drawn twice as large and halved, once lit by a white
     sun of strength one and once by such a sky; a tree in each task */
  let baking = null; let pictured = null; const farRT = [null, null];
  async function takePictures() {
    const cell = compact ? 64 : CELL[Q]; const cols = VIEWS * 2; const rows = Math.ceil(templates.length / 2) * ROWS.length; const work = arrivals.work;
    if (!templates.length) { return; }
    for (const i of [0, 1]) { if (!farRT[i]) { farRT[i] = own(new THREE.WebGLRenderTarget(cols * cell, rows * cell, { depthBuffer: false, generateMipmaps: false, minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter })); } }
    const big = new THREE.WebGLRenderTarget(cell * 2, cell * 2, { depthBuffer: true, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
    const copy = new THREE.FullScreenQuad(new THREE.ShaderMaterial({ uniforms: { t: { value: big.texture } }, vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }", fragmentShader: "uniform sampler2D t; varying vec2 vUv; void main() { gl_FragColor = texture2D( t, vUv ); }", depthTest: false, depthWrite: false, blending: THREE.NoBlending }));
    const scene = new THREE.Scene(); const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200); const was = U.uSunS.value.clone();
    const alone = (fn) => { const p = { rt: renderer.getRenderTarget(), auto: renderer.autoClear, color: renderer.getClearColor(new THREE.Color()), alpha: renderer.getClearAlpha(), shadow: renderer.shadowMap.autoUpdate }; renderer.autoClear = true; renderer.shadowMap.autoUpdate = false; renderer.setClearColor(0x000000, 0); try { fn(); } finally { renderer.setRenderTarget(p.rt); renderer.autoClear = p.auto; renderer.setClearColor(p.color, p.alpha); renderer.shadowMap.autoUpdate = p.shadow; } };
    const pairs = templates.map((tp) => [new THREE.Mesh(tp.lods[0].bark, tp.bakeBark || (tp.bakeBark = material(tp, false, true))), new THREE.Mesh(tp.lods[0].leaves, tp.bakeLeaf || (tp.bakeLeaf = material(tp, true, true)))]);
    const compiled = []; await work(() => alone(() => { renderer.setRenderTarget(big); pairs[0].forEach((m) => compiled.push(renderer.compileAsync(m, cam, scene))); })); await Promise.all(compiled);
    await Promise.all(templates.map((tp, k) => work(() => alone(() => {
      scene.add(...pairs[k]); const h = tp.half; Object.assign(cam, { left: -h, right: h, top: h, bottom: -h, near: 0.1, far: h * 8 }); cam.updateProjectionMatrix();
      ROWS.forEach((el, row) => {
        for (let a = 0; a < VIEWS; a++) {
          const az = (a / VIEWS) * TAU; bakeView.value.set(Math.cos(el) * Math.cos(az), Math.sin(el), Math.cos(el) * Math.sin(az));
          cam.position.copy(bakeView.value).multiplyScalar(h * 4); cam.position.y += tp.centre; cam.up.copy(UP); cam.lookAt(0, tp.centre, 0);
          for (const i of [0, 1]) {
            bakePass.value = i; renderer.setRenderTarget(big); renderer.render(scene, cam);
            const rt = farRT[i]; rt.viewport.set(((tp.index % 2) * VIEWS + a) * cell, (Math.floor(tp.index / 2) * ROWS.length + row) * cell, cell, cell); renderer.autoClear = false; renderer.setRenderTarget(rt); copy.render(renderer); renderer.autoClear = true;
          }
        }
      });
      scene.remove(...pairs[k]);
    }))));
    // their mips once, when every view is in
    await work(() => alone(() => { renderer.autoClear = false; for (const rt of farRT) { rt.viewport.set(0, 0, 0, 0); rt.texture.generateMipmaps = true; renderer.setRenderTarget(rt); renderer.render(new THREE.Scene(), cam); rt.texture.generateMipmaps = false; rt.viewport.set(0, 0, rt.width, rt.height); } }));
    copy.material.dispose(); copy.dispose(); big.dispose();
    far.material.uniforms.uFarSun.value = farRT[0].texture; far.material.uniforms.uFarSky.value = farRT[1].texture; far.material.uniforms.uGrid.value.set(cols, rows);
    pictured = was;
  }

  /* level of detail */
  const last = new THREE.Vector3(1e9, 0, 0); const eye = new THREE.Vector3(); const count = [0, 0, 0];
  function relod() {
    const [near, most] = NEAR[Q]; const distant = pictured ? FAR[Q] : Infinity; let n = 0; count.fill(0);
    for (const t of trees) { t.d = Math.hypot(t.x - eye.x, t.y + t.tp.centre * t.tall - eye.y, t.z - eye.z) - t.tp.crown.rx * t.wide; }
    const order = trees.slice().sort((a, b) => a.d - b.d); // the nearest first: what they hide is not shaded
    const full = new Set(order.slice(0, most).filter((t) => t.d < near));
    for (const tp of templates) { tp.lists = [[], []]; }
    for (const t of order) {
      const l = full.has(t) ? 0 : t.felled || t.d < distant * Math.max(1, t.tp.height / 12) ? 1 : 2;
      count[l] += 1;
      if (l < 2) { t.tp.lists[l].push(t.m); } else { far.setMatrixAt(n, t.far); far.geometry.attributes.aTree.setX(n, t.tp.index); n += 1; }
    }
    for (const tp of templates) { tp.meshes.forEach((m, l) => { m.bark.set(tp.lists[l]); m.leaves.set(tp.lists[l]); }); }
    far.count = n; far.visible = n > 0; far.instanceMatrix.needsUpdate = true; far.geometry.attributes.aTree.needsUpdate = true;
  }
  function frame(dt, t, reduced) {
    U.uTime.value = reduced ? 0 : t;
    if (!ready) { return; }
    toSun(U.uSunS.value);
    if (!baking && pictured && pictured.angleTo(U.uSunS.value) > 0.03 && U.uSunS.value.y > -0.02) { baking = takePictures().finally(() => { baking = null; }); }
    eye.copy(camera.position); parent.worldToLocal(eye);
    if (eye.distanceTo(last) > 0.75) { relod(); last.copy(eye); }
  }
  // every tree at its middle level, for a shadow drawn once from the sun: [{ geometry, material, instances, matrixWorld }]
  function stand() {
    group.updateMatrixWorld(true);
    return templates.filter((tp) => tp.instances.length).flatMap((tp) => { const instances = tp.instances.map((t) => t.m); return [{ geometry: tp.lods[1].bark, material: depthBark }, { geometry: tp.lods[1].leaves, material: depthLeaf }].map((x) => ({ ...x, instances, matrixWorld: group.matrixWorld })); });
  }
  function stats() {
    let triangles = 0; let draws = 0;
    group.traverse((o) => { const n = o.isInstancedMesh && o.visible ? o.count : 0; if (n) { draws += 1; triangles += tris(o.geometry) * n; } });
    return { trees: trees.length, templates: templates.length, draws, triangles: Math.round(triangles), genMs, lod: count.slice(), perTemplate: templates.map((tp) => ({ key: tp.key, n: tp.instances.length, near: tp.lods[0].stats, middle: tp.lods[1].stats })) };
  }
  function dispose() { parent.remove(group); mine.forEach((d) => d.dispose && d.dispose()); }
  return { group, plant, frame, stand, stats, dispose, uniforms: U, get ready() { return ready; } };
}
