/* QuoteMem memory universe: the real skin's light, looked up for less (imported by real-env.js only).

   Every lit surface of the real skin asks for the same three things: the sun's shadow, the light the
   place bounces (the probe grid, the light-probe grid add-on) and the sky's reflection. These are
   three.js's own lookups written to cost less, for the same result:

   - the sun's shadow: no lookup on a face turned from the sun, and four taps on one turned pattern (one
     sine and cosine a pixel) in place of five turned one by one;
   - inside the probe grid the panorama's own diffuse light steps aside (the grid IS the diffuse light:
     sky, sun bounce off the stone, shade under the trees), so it is not looked up there at all;
   - the grid's nine colour coefficients (seven volume lookups) are packed into three once it is
     baked: the nine in brightness, and the colour as ratios of it (one for up, one for down).

   patchLights() changes the shader chunks, once: only this look's page loads the real skin's shaders,
   and the other looks' materials are unlit. createPacker(grid) → { pack(renderer, baked) → the packed volume as a render
   target, set as the grid's texture (dispose it with the grid); mesh: to compile its shader ahead; dispose() }. gridOff(grid) lets the grid light nothing
   while its shaders stay as they are (a grid taken out of the scene would compile every material again). */

import * as THREE from "./three.js";

const swap = (chunk, from, to) => {
  const src = THREE.ShaderChunk[chunk];
  if (!src.includes(from)) { throw new Error(`real skin: three.js's ${chunk} has changed`); }
  THREE.ShaderChunk[chunk] = src.replace(from, to);
};
// three.js's own line, for a material that needs the sun's shadow on faces turned from it too (skin)
export const SUN_ALL = "( directLight.visible && receiveShadow ) ? getSunShadow(";
export const SUN_FACING = "( receiveShadow && dot( geometryNormal, directLight.direction ) > 0.0 ) ? getSunShadow(";

let done = false;
export function patchLights() {
  if (done) { return; }
  done = true;
  swap("lights_fragment_begin", SUN_ALL, SUN_FACING);
  swap("lights_fragment_maps", "iblIrradiance += getIBLIrradiance( geometryNormal );", `
        #if NUM_LIGHT_PROBE_GRIDS > 0
        if ( probeGrid < 0 )
        #endif
        iblIrradiance += getIBLIrradiance( geometryNormal );`);
  swap("shadowmap_pars_fragment", "float cascadeShadow = getShadow(", "float cascadeShadow = qmSunTaps(");
  swap("shadowmap_pars_fragment", "float getSunShadow(", `float qmSunTaps( sampler2DShadow shadowMap, vec2 size, float intensity, float bias, float radius, vec4 c ) {
      c.z += bias;
      if ( c.z > 1.0 || c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0 ) { return 1.0; }
      float phi = interleavedGradientNoise( gl_FragCoord.xy ) * PI2;
      vec2 a = vec2( cos( phi ), sin( phi ) ) * radius / size; vec2 b = vec2( - a.y, a.x );
      float s = texture( shadowMap, vec3( c.xy + a * 0.354, c.z ) ) + texture( shadowMap, vec3( c.xy - a * 0.452 + b * 0.414, c.z ) )
        + texture( shadowMap, vec3( c.xy + a * 0.069 - b * 0.788, c.z ) ) + texture( shadowMap, vec3( c.xy + a * 0.569 + b * 0.742, c.z ) );
      return mix( 1.0, s * 0.25, intensity );
    }
    float getSunShadow(`);
  swap("lightprobes_pars_fragment", "	vec4 s0 = texture( probesSH", `	if ( textureSize( probesSH, 0 ).z == int( 3.0 * paddedSlices ) ) {
      float qmD = 3.0 * paddedSlices;
      vec4 q0 = texture( probesSH, vec3( uvw.xy, uvZBase / qmD ) );
      vec4 q1 = texture( probesSH, vec3( uvw.xy, ( uvZBase + paddedSlices ) / qmD ) );
      vec4 q2 = texture( probesSH, vec3( uvw.xy, ( uvZBase + 2.0 * paddedSlices ) / qmD ) );
      vec3 n = worldNormal;
      float Y = q0.x * 0.886227 + 1.023328 * dot( q0.yzw, n.yzx ) + 0.858086 * dot( q1.xyw, n.xyx * n.yzz )
        + q1.z * ( 0.743125 * n.z * n.z - 0.247708 ) + q2.x * 0.429043 * ( n.x * n.x - n.y * n.y );
      float co = Y * ( q2.y + q2.z * n.y ); float cg = Y * q2.w;
      float m = Y - 0.5 * cg;
      return max( vec3( m + 0.5 * co, Y + 0.5 * cg, m - 0.5 * co ), vec3( 0.0 ) );
    }
	vec4 s0 = texture( probesSH`);
}

const OFF = new THREE.Vector3(1e9, 1e9, 1e9);
export function gridOff(grid) { grid.boundingBox.min.copy(OFF); grid.boundingBox.max.copy(OFF).addScalar(1); }

export function createPacker(grid) {
  const { x: nx, y: ny, z: nz } = grid.resolution;
  const deep = nz + 2; // each part keeps a copied slice at both ends, as the grid's own has
  const mat = new THREE.ShaderMaterial({
    uniforms: { tGrid: { value: null }, uSlice: { value: 0 } }, defines: { DEEP: deep }, depthTest: false, depthWrite: false, toneMapped: false,
    vertexShader: "void main() { gl_Position = vec4(position.xy, 1.0, 1.0); }",
    fragmentShader: `
      precision highp sampler3D; uniform sampler3D tGrid; uniform int uSlice;
      vec4 part(int t) { return texelFetch(tGrid, ivec3(ivec2(gl_FragCoord.xy), t * DEEP + uSlice % DEEP), 0); }
      float lum(vec3 c) { return dot(c, vec3(0.25, 0.5, 0.25)); }
      void main() {
        vec4 s0 = part(0); vec4 s1 = part(1); vec4 s2 = part(2); vec4 s3 = part(3); vec4 s4 = part(4); vec4 s5 = part(5); vec4 s6 = part(6);
        vec3 c0 = s0.xyz; vec3 c1 = vec3(s0.w, s1.xy); vec3 c2 = vec3(s1.zw, s2.x); vec3 c3 = s2.yzw; vec3 c4 = s3.xyz;
        vec3 c5 = vec3(s3.w, s4.xy); vec3 c6 = vec3(s4.zw, s5.x); vec3 c7 = s5.yzw; vec3 c8 = s6.xyz;
        int k = uSlice / DEEP;
        if (k == 0) { gl_FragColor = vec4(lum(c0), lum(c1), lum(c2), lum(c3)); return; }
        if (k == 1) { gl_FragColor = vec4(lum(c4), lum(c5), lum(c6), lum(c7)); return; }
        // the colour of the light from above, from below and all round, as ratios of its brightness
        vec3 flat3 = c0 * 0.886227 - c6 * 0.247708 - c8 * 0.429043;
        vec3 up = max(flat3 + c1 * 1.023328, vec3(1e-4)); vec3 down = max(flat3 - c1 * 1.023328, vec3(1e-4)); vec3 all = max(c0, vec3(1e-4));
        float ru = (up.r - up.b) / lum(up); float rd = (down.r - down.b) / lum(down);
        vec2 g = vec2(up.g - 0.5 * (up.r + up.b), all.g - 0.5 * (all.r + all.b)) / vec2(lum(up), lum(all));
        gl_FragColor = vec4(lum(c8), 0.5 * (ru + rd), 0.5 * (ru - rd), mix(g.x, g.y, 0.4));
      }`,
  });
  const quad = new THREE.FullScreenQuad(mat);
  return {
    mesh: new THREE.Mesh(new THREE.PlaneGeometry(2, 2), mat), // (to compile its shader before it is needed)
    pack(renderer, baked) {
      const rt = new THREE.WebGL3DRenderTarget(nx, ny, 3 * deep, { type: THREE.HalfFloatType, format: THREE.RGBAFormat, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, generateMipmaps: false, depthBuffer: false });
      mat.uniforms.tGrid.value = baked;
      const was = renderer.getRenderTarget(); const auto = renderer.autoClear;
      renderer.autoClear = false;
      for (let i = 0; i < 3 * deep; i++) { mat.uniforms.uSlice.value = i; renderer.setRenderTarget(rt, i); quad.render(renderer); }
      renderer.setRenderTarget(was); renderer.autoClear = auto;
      mat.uniforms.tGrid.value = null;
      return rt;
    },
    dispose() { this.mesh.geometry.dispose(); mat.dispose(); quad.dispose(); },
  };
}
