/* What a photograph from the air cannot hold, for a real place's near
   buildings and its monument (imported by real-twin.js only).

   The build cuts the windows out of the photographed walls and hands over flat parts: the panes set
   back in their reveals, and the ironwork before them. Both are drawn here from their place on the
   part in metres (_at: x, y, width, height), so a frame or a bar is as sharp at two metres as the
   screen allows and melts into its mean from afar. Walls, stone and bronze get a fine grain near by.

   PARTS: by name, the pieces real-twin.js puts into its lit material:
     panes   casements, transoms, a valance or a blind by the house's own style; the glass mirrors the
             sky, or the houses across where its reflection runs low; the reveal's shade on the pane;
             after dark some rooms and most shops are lit (glow), a few of them already at a low sun; a
             shop window shows the room behind it, as deep as it is seen
     iron    guard rails and balcony railings (alpha to coverage)
     wall    a photographed wall: its photograph a little crisper, the stone's grain within a few
             metres; on a slope the roof's rows: round tiles, slates or the seams of zinc, by its colour
     stone   the monument's pedestal: the same grain
     trim    the dressed stone of a low house, its colour with its corners (real-twin-walls.js)
     bronze  the horse and the river figures: patina in the hollows, the grain of a cast
   partOf(materialName, role, attributes) → the part's name, or null
   grainTexture(size) → the grain (red, green: slope; blue: shade), tiling */
import * as THREE from "./three.js";

const PARTED = { "facade-panes": "panes", "facade-iron": "iron", "facade-trim": "trim", "statue-stone": "stone", "statue-bronze": "bronze" };
export function partOf(name, role, attributes) {
  if (PARTED[name]) { return PARTED[name]; }
  return role === "facade" && attributes && attributes._ao ? "wall" : null;
}

/* Tiling noise: a few octaves of smooth lattice noise as a height, its slope and its shade */
export function grainTexture(size = 256) {
  const lattice = (n, seed) => { const a = new Float32Array(n * n); let s = seed >>> 0; for (let i = 0; i < a.length; i++) { s = (Math.imul(s ^ (s >>> 15), 2246822519) + 0x9e3779b9) >>> 0; a[i] = s / 4294967296; } return a; };
  const octaves = [[8, 0.5], [21, 0.34], [64, 0.22], [128, 0.14]].map(([n, w], i) => ({ n, w, a: lattice(n, 977 + i * 131) }));
  const h = new Float32Array(size * size); const soft = (t) => t * t * (3 - 2 * t);
  for (const { n, w, a } of octaves) {
    for (let y = 0; y < size; y++) {
      const fy = (y / size) * n; const y0 = Math.floor(fy); const ty = soft(fy - y0); const r0 = (y0 % n) * n; const r1 = ((y0 + 1) % n) * n;
      for (let x = 0; x < size; x++) {
        const fx = (x / size) * n; const x0 = Math.floor(fx); const tx = soft(fx - x0); const c0 = x0 % n; const c1 = (x0 + 1) % n;
        h[y * size + x] += w * ((a[r0 + c0] * (1 - tx) + a[r0 + c1] * tx) * (1 - ty) + (a[r1 + c0] * (1 - tx) + a[r1 + c1] * tx) * ty);
      }
    }
  }
  const out = new Uint8Array(size * size * 4); const at = (x, y) => h[((y + size) % size) * size + ((x + size) % size)];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4; const b = (v) => Math.max(0, Math.min(255, Math.round(127.5 + v * 127.5)));
      out[i] = b((at(x + 1, y) - at(x - 1, y)) * 4); out[i + 1] = b((at(x, y + 1) - at(x, y - 1)) * 4); out[i + 2] = b((at(x, y) / 1.2 - 0.5) * 2.4); out[i + 3] = 255;
    }
  }
  const t = new THREE.DataTexture(out, size, size, THREE.RGBAFormat);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter; t.anisotropy = 4; t.needsUpdate = true;
  return t;
}

const LINES = `
// how much of a pixel (f metres wide) a line of width w covers, its middle d metres away
float qmLine( float d, float w, float f ) { return max( 0.0, min( d + f * 0.5, w * 0.5 ) - max( d - f * 0.5, - w * 0.5 ) ) / f; }
// the same for a row of them, period p: their mean once they are too fine to tell apart
float qmRow( float x, float p, float w, float f ) { float d = ( fract( x / p + 0.5 ) - 0.5 ) * p; return mix( min( qmLine( d, w, f ), 1.0 ), w / p, smoothstep( 0.45 * p, 1.1 * p, f ) ); }
float qmHash( float n ) { return fract( sin( n * 78.233 + 1.7 ) * 43758.5453 ); }
`;
const FRAME_VARYINGS = { vertexPars: "varying vec3 vQmP; varying vec3 vQmNf; uniform mat4 uQmFrame;", vertexMain: "vQmP = ( uQmFrame * modelMatrix * vec4( transformed, 1.0 ) ).xyz; vQmNf = normalize( ( uQmFrame * vec4( inverseTransformDirection( normalize( normalMatrix * normal ), viewMatrix ), 0.0 ) ).xyz );" };
const FRAME_PARS = "varying vec3 vQmP; varying vec3 vQmNf; uniform sampler2D uQmGrain; uniform mat4 uQmFrame;";
// a direction in the frame, as the light's shader knows it
const TO_VIEW = "vec3 qmToView( vec3 d ) { return normalize( ( viewMatrix * vec4( d * mat3( uQmFrame ), 0.0 ) ).xyz ); }";
// the room behind a shop window, w wide and h high: what the eye's ray meets in it (floor, ceiling, walls, goods on shelves)
const SHOP = `
vec3 qmShop( vec2 at, vec3 d, float w, float h, float seed, float f ) {
  float deep = 2.6 + 2.4 * qmHash( seed * 3.3 ); float back = d.z > 1e-3 ? deep / d.z : 1e3;
  float side = abs( d.x ) > 1e-3 ? ( ( d.x > 0.0 ? w + 0.5 : - 0.5 ) - at.x ) / d.x : 1e3; float level = abs( d.y ) > 1e-3 ? ( ( d.y > 0.0 ? h + 0.25 : 0.0 ) - at.y ) / d.y : 1e3;
  float t = min( back, min( side, level ) ); vec3 q = vec3( at, 0.0 ) + d * t; float ff = f * ( 1.0 + t * 0.4 );
  vec3 tint = mix( vec3( 0.62, 0.56, 0.46 ), mix( vec3( 0.36, 0.44, 0.42 ), vec3( 0.60, 0.40, 0.30 ), qmHash( seed * 9.1 ) ), qmHash( seed * 6.7 ) * 0.8 ); vec3 c = tint;
  if ( level <= min( back, side ) ) { c = d.y > 0.0 ? vec3( 0.85, 0.82, 0.75 ) : vec3( 0.26, 0.20, 0.15 ); }
  else {
    float u = back <= side ? q.x : q.z; float row = floor( q.y / 0.46 ); float n = floor( u / 0.23 + row * 0.37 ); float g = qmHash( n * 0.173 + row * 0.711 + floor( seed * 64.0 + 0.5 ) * 0.137 );
    float goods = step( 0.35, g ) * step( fract( q.y / 0.46 ), 0.35 + 0.5 * fract( g * 7.0 ) ) * step( q.y, 2.1 ); vec3 gc = mix( vec3( 0.7, 0.66, 0.58 ), 0.5 + 0.5 * cos( 6.2831 * ( fract( g * 13.0 ) + vec3( 0.0, 0.33, 0.67 ) ) ), 0.16 ) * ( 0.30 + 0.80 * fract( g * 29.0 ) );
    float fine = 1.0 - smoothstep( 0.05, 0.20, ff ); c = mix( c, tint * 0.70, 0.5 * ( 1.0 - fine ) * step( q.y, 2.1 ) ); c = mix( c, gc, goods * 0.85 * fine ); c *= 1.0 - 0.6 * qmLine( mod( q.y, 0.46 ) - 0.44, 0.04, ff ) * step( q.y, 2.2 );
  }
  return c * ( 0.30 + 0.70 * exp( - 0.28 * t ) );
}
`;
const GRAIN = `
  // the surface in its own metres: along and up a wall, over a floor
  vec3 qmNf = normalize( vQmNf ); vec3 qmRt = normalize( vec3( qmNf.z, 0.0, - qmNf.x ) + vec3( 1e-5, 0.0, 0.0 ) );
  vec2 qmQ = abs( qmNf.y ) < 0.75 ? vec2( dot( vQmP, qmRt ), vQmP.y ) : vQmP.xz;
  float qmNear = 1.0 - smoothstep( 0.006, 0.030, max( fwidth( qmQ.x ), fwidth( qmQ.y ) ) ); // gone where a pixel holds 3 cm
  vec4 qmG1 = texture2D( uQmGrain, qmQ / 1.31 ) - 0.5; vec4 qmG2 = texture2D( uQmGrain, qmQ / 0.37 + 0.37 ) - 0.5;`;
const ROOF = `
  // a roof: rows up its slope, by its colour round tiles (reddish), slates, or zinc in long sheets; each melts into its mean from afar
  vec3 qmLay = vec3( 0.0 );
  if ( qmNf.y > 0.16 && qmNf.y < 0.988 ) {
    vec3 up = cross( qmNf, qmRt ); up *= sign( up.y ); float u = dot( vQmP, qmRt ); float v = dot( vQmP, up ); float fu = max( fwidth( u ), 1e-4 ); float fv = max( fwidth( v ), 1e-4 );
    float red = diffuseColor.r / max( diffuseColor.b, 1e-3 ); float tile = smoothstep( 1.30, 1.55, red ); float zinc = ( 1.0 - tile ) * smoothstep( 0.17, 0.24, dot( diffuseColor.rgb, vec3( 0.333 ) ) ); float slate = ( 1.0 - tile ) * ( 1.0 - zinc );
    float pu = 0.23; float pv = mix( 0.22, 0.38, tile ); float a = 1.0 - smoothstep( 0.22, 0.60, fu / pu ); float b = 1.0 - smoothstep( 0.22, 0.60, fv / pv ); float w = u / pu * 6.2831;
    float lap = fract( v / pv ); float one = fract( sin( floor( u / pu + 0.25 ) * 12.9898 + floor( v / pv ) * 78.233 ) * 43758.5453 ) - 0.5;
    diffuseColor.rgb *= 1.0 + tile * ( a * ( 0.20 * cos( w ) + 0.30 * one * b ) ) - ( tile * 0.34 + slate * 0.26 ) * b * ( smoothstep( 0.16, 0.0, lap ) - 0.08 ) + slate * a * b * 0.16 * one;
    qmLay = qmRt * ( - 0.42 * tile * a * sin( w ) ); float seam = ( fract( u / 0.62 ) - 0.5 ) * 0.62; float z = zinc * ( 1.0 - smoothstep( 0.10, 0.30, fu ) ); diffuseColor.rgb *= 1.0 - z * 0.35 * smoothstep( 0.05 + fu, 0.0, abs( seam - 0.03 ) ); qmLay += qmRt * z * 0.5 * sign( seam ) * smoothstep( 0.05 + fu, 0.0, abs( seam ) );
  }`;
const AT = { vertexPars: "attribute vec4 _at; attribute vec4 _look; attribute vec4 _kind; varying vec4 vQmAt; varying vec4 vQmLook; varying vec4 vQmKind;", vertexMain: "vQmAt = _at; vQmLook = _look; vQmKind = _kind;" };
const AT_PARS = "varying vec4 vQmAt; varying vec4 vQmLook; varying vec4 vQmKind;";

export const PARTS = {
  panes: {
    vertexPars: FRAME_VARYINGS.vertexPars + AT.vertexPars, vertexMain: FRAME_VARYINGS.vertexMain + AT.vertexMain,
    pars: FRAME_PARS + AT_PARS + LINES + TO_VIEW + "\nfloat qmPaneAo; float qmPaneGlass; float qmPaneLamp; vec3 qmPaneRoom; uniform float uQmLamp;" + SHOP,
    albedo: `
  {
    float x = vQmAt.x; float y = vQmAt.y; float w = vQmAt.z; float h = vQmAt.w;
    float fx = max( fwidth( x ), 1e-4 ); float fy = max( fwidth( y ), 1e-4 );
    // (rounded: a value the same at every corner may still reach a pixel a hair off, and the hash makes noise of a hair)
    float seed = floor( vQmKind.x * 1024.0 + 0.5 ) / 1024.0; float style = floor( vQmKind.y * 8.0 + 0.5 );
    vec3 paint = pow( vQmLook.rgb, vec3( 2.2 ) ); float light = vQmLook.a; float shop = step( 7.5, style );
    paint = mix( paint, vec3( dot( paint, vec3( 0.2126, 0.7152, 0.0722 ) ) ), 0.35 );
    // the casement: stiles, rails, the meeting stile of two leaves, glazing bars by the house's habit
    float f = qmLine( x - 0.03, 0.06, fx ) + qmLine( w - 0.03 - x, 0.06, fx ) + qmLine( y - 0.05, 0.10, fy ) + qmLine( h - 0.035 - y, 0.07, fy );
    float leaves = shop > 0.5 ? max( 1.0, floor( w / 1.1 + 0.5 ) ) : w > 0.75 ? 2.0 : 1.0;
    f += qmRow( x, w / leaves, shop > 0.5 ? 0.06 : 0.09, fx ) * step( 1.5, leaves ) * step( 0.1, x ) * step( 0.1, w - x );
    if ( shop > 0.5 ) { f += qmLine( h - 0.72 - y, 0.06, fy ) + clamp( ( 0.42 - y ) / fy + 0.5, 0.0, 1.0 ); }
    else if ( mod( style, 2.0 ) > 0.5 ) { float n = max( 2.0, floor( h / 0.58 + 0.5 ) ); f += qmRow( y, h / n, 0.032, fy ) * step( 0.1, y ) * step( 0.1, h - y ); }
    else if ( h > 1.55 ) { f += qmLine( h - 0.52 - y, 0.055, fy ); }
    f = min( f, 1.0 );
    // the room: dark; its curtains at the sides, or a blind let down as far as the photograph is light
    float down = light > 0.42 ? mix( 0.30, 0.95, qmHash( seed * 3.1 ) ) : qmHash( seed * 5.3 ) > 0.84 ? 0.22 + 0.4 * qmHash( seed * 8.9 ) : 0.0; down *= 1.0 - shop;
    float blind = clamp( ( y - h * ( 1.0 - down ) ) / fy + 0.5, 0.0, 1.0 ) * step( 0.01, down );
    float hang = ( 0.16 + 0.16 * qmHash( seed * 7.7 ) ) * w; float folds = 0.82 + 0.18 * sin( x * 62.0 + 3.0 * sin( y * 1.7 + seed * 9.0 ) );
    float sheer = step( 0.30, qmHash( seed * 11.9 ) ) * ( 1.0 - shop ) * max( smoothstep( hang + 0.02, hang - 0.02, x ), smoothstep( hang + 0.02, hang - 0.02, w - x ) );
    vec3 room = mix( vec3( 0.020, 0.019, 0.018 ), vec3( 0.050, 0.044, 0.036 ), shop * smoothstep( 0.4, 2.2, y ) ); vec3 lit = vec3( 0.75, 0.66, 0.52 );
    if ( shop > 0.5 ) { vec3 nf = normalize( vQmNf ); vec3 rd = normalize( vQmP - ( uQmFrame * vec4( cameraPosition, 1.0 ) ).xyz ); lit = qmShop( vec2( x, y ), vec3( dot( rd, vec3( nf.z, 0.0, - nf.x ) ), rd.y, max( - dot( rd, nf ), 0.02 ) ), w, h, seed, max( fx, fy ) ); room = lit * 0.16; }
    vec3 c = mix( room, mix( vec3( 0.46, 0.44, 0.40 ), vec3( 0.26, 0.23, 0.19 ), step( 0.72, qmHash( seed * 27.1 ) ) ) * folds, sheer * 0.85 );
    c = mix( c, vec3( 0.42, 0.40, 0.36 ) * ( 0.86 + 0.14 * qmRow( y, 0.05, 0.025, fy ) ), blind * 0.9 );
    // a painted valance before the blind's roll, as many of these houses have
    float val = ( style == 2.0 || style == 3.0 || style == 6.0 ) ? clamp( ( y - ( h - 0.27 - 0.028 * abs( sin( x * 19.6 ) ) ) ) / fy + 0.5, 0.0, 1.0 ) : 0.0;
    diffuseColor.rgb = mix( mix( c, paint, f ), paint * 0.94 * ( 0.9 + 0.1 * qmRow( x, 0.16, 0.12, fx ) ), val );
    // far down the row a front's windows calm into one tone, or they flicker against the pale stone
    float afar = smoothstep( 0.085, 0.20, max( fx, fy ) ); diffuseColor.rgb = mix( diffuseColor.rgb, vec3( 0.155, 0.150, 0.140 ), 0.68 * afar );
    qmPaneGlass = ( 1.0 - f ) * ( 1.0 - val ) * ( 1.0 - 0.7 * afar );
    // after dark somebody is at home behind one window in three, and most shops leave a light on
    #ifdef QM_CHRISTMAS
      const float away = 0.34;
    #else
      const float away = 0.66;
    #endif
    float on = shop > 0.5 ? step( 0.35, qmHash( seed * 23.7 + 0.3 ) ) * 0.8
      : step( away, qmHash( seed * 19.3 + 0.7 ) ) * ( 0.45 + 0.55 * qmHash( seed * 31.1 ) );
    float early = shop > 0.5 ? step( 0.45, qmHash( seed * 23.7 + 0.3 ) ) * 0.55 : step( 0.915, qmHash( seed * 19.3 + 0.7 ) ); // and at a low sun the first few
    qmPaneRoom = lit; on = on * uQmLamp + early * 0.46 * smoothstep( 0.27, 0.12, uQmSunF.y ) * smoothstep( -0.02, 0.06, uQmSunF.y );
    qmPaneLamp = on * qmPaneGlass * ( 1.0 - 0.45 * sheer ) * ( 1.0 - 0.6 * blind ) * mix( 0.6, 1.0, smoothstep( 0.0, h, y ) );
    qmPaneAo = mix( 0.40, 1.0, smoothstep( 0.0, 0.8, h - y ) ) * mix( 0.62, 1.0, smoothstep( 0.0, 0.28, min( x, w - x ) ) );
  }`,
    rough: "roughnessFactor = mix( 0.48, 0.06, qmPaneGlass );",
    glow: "totalEmissiveRadiance += mix( vec3( 1.0, 0.56, 0.24 ), vec3( 1.0, 0.78, 0.52 ), qmHash( floor( vQmKind.x * 1024.0 + 0.5 ) / 1024.0 * 41.3 ) ) * qmPaneRoom * 1.35 * qmPaneLamp;",
    normal: `
  { // no two panes hang quite alike, and old glass is never flat
    vec3 nf = normalize( vQmNf ); vec3 rt = normalize( vec3( nf.z, 0.0, - nf.x ) ); float leaf = vQmAt.x > vQmAt.z * 0.5 ? 1.0 : - 1.0; float pane = floor( vQmKind.x * 1024.0 + 0.5 ) / 1024.0;
    float a = ( qmHash( pane * 13.7 + leaf ) - 0.5 ) * 0.045 + 0.006 * sin( vQmAt.y * 5.1 + pane * 40.0 ); float b = ( qmHash( pane * 17.3 - leaf ) - 0.5 ) * 0.022 + 0.005 * sin( vQmAt.x * 8.7 + pane * 70.0 );
    normal = normalize( normal + qmToView( rt ) * a * qmPaneGlass + qmToView( vec3( 0.0, 1.0, 0.0 ) ) * b * qmPaneGlass );
  }`,
    // the reveal's edges between the pane and the sun
    sun: `
  { vec3 nf = normalize( vQmNf ); vec3 l = uQmSunF; float sn = dot( l, nf );
    if ( sn > 0.02 ) { float t = vQmKind.z / sn; float px = vQmAt.x + dot( l, normalize( vec3( nf.z, 0.0, - nf.x ) ) ) * t; float py = vQmAt.y + l.y * t;
      float s = 0.012 + 0.006 * t; qmSunMask *= smoothstep( - s, s, px ) * smoothstep( - s, s, vQmAt.z - px ) * smoothstep( - s, s, vQmAt.w - py ); } }`,
    ao: "qmPaneAo",
  },
  iron: {
    vertexPars: AT.vertexPars, vertexMain: AT.vertexMain,
    pars: AT_PARS + LINES,
    albedo: `
  {
    float x = vQmAt.x; float y = vQmAt.y; float w = vQmAt.z; float fx = max( fwidth( x ), 1e-4 ); float fy = max( fwidth( y ), 1e-4 ); float fr = max( fx, fy );
    float style = floor( vQmKind.y * 8.0 + 0.5 ); float in_ = step( 0.05, y ) * step( y, 0.95 );
    float c = qmLine( y - 0.965, 0.045, fy ) + qmLine( y - 0.06, 0.025, fy ) + qmLine( x - 0.012, 0.024, fx ) + qmLine( w - 0.012 - x, 0.024, fx );
    float p = style < 5.0 ? 0.115 : 0.135; c += qmRow( x, p, style < 5.0 ? 0.016 : 0.022, fx ) * in_;
    if ( style < 3.0 ) { c += qmLine( y - 0.80, 0.016, fy ); vec2 q = vec2( ( fract( x / p ) - 0.5 ) * p, y - 0.872 ); c += mix( qmLine( length( q ) - 0.050, 0.013, fr ), 0.30, smoothstep( 0.04, 0.11, fr ) ) * step( 0.80, y ) * step( y, 0.94 ); }
    else if ( style < 6.0 ) { float b = 0.46; vec2 q = vec2( ( fract( x / b ) - 0.5 ) * b, y - 0.50 ); c += mix( qmLine( length( q ) - 0.17, 0.016, fr ) + qmLine( length( q - vec2( 0.0, 0.24 ) ) - 0.065, 0.013, fr ) + qmLine( length( q + vec2( 0.0, 0.24 ) ) - 0.065, 0.013, fr ) + qmLine( abs( q.x ) + abs( q.y ) - 0.115, 0.014, fr ), 0.16, smoothstep( 0.05, 0.2, fr ) ) * in_; }
    else { c += qmLine( y - 0.50, 0.020, fy ); }
    c = clamp( c, 0.0, 1.0 ) * ( 1.0 - 0.55 * smoothstep( 0.085, 0.20, fr ) ); if ( c < 0.02 ) { discard; }
    diffuseColor = vec4( vec3( 0.022, 0.024, 0.026 ), c );
  }`,
    rough: "roughnessFactor = 0.42;", normal: "", sun: "", ao: "1.0",
  },
  wall: {
    vertexPars: FRAME_VARYINGS.vertexPars, vertexMain: FRAME_VARYINGS.vertexMain, pars: FRAME_PARS + TO_VIEW,
    sharper: true,
    albedo: GRAIN + ROOF + "\n  diffuseColor.rgb *= 1.0 + qmNear * ( qmG1.b * 0.20 + qmG2.b * 0.17 );",
    rough: "roughnessFactor = clamp( roughnessFactor + qmNear * qmG1.b * 0.12, 0.05, 1.0 );",
    normal: "normal = normalize( normal + ( qmToView( qmRt ) * ( qmG1.r * 0.5 + qmG2.r ) + qmToView( vec3( 0.0, 1.0, 0.0 ) ) * ( qmG1.g * 0.5 + qmG2.g ) ) * 0.22 * qmNear * ( 1.0 - qmGlass ) + ( viewMatrix * vec4( qmLay * mat3( uQmFrame ), 0.0 ) ).xyz );",
    sun: "", ao: "vQmAo",
  },
  stone: {
    vertexPars: FRAME_VARYINGS.vertexPars, vertexMain: FRAME_VARYINGS.vertexMain, pars: FRAME_PARS + TO_VIEW,
    albedo: GRAIN + "\n  diffuseColor.rgb *= 1.0 + qmNear * ( qmG1.b * 0.07 + qmG2.b * 0.09 );",
    rough: "", normal: "if ( abs( qmNf.y ) < 0.75 ) { normal = normalize( normal + ( qmToView( qmRt ) * qmG2.r + qmToView( vec3( 0.0, 1.0, 0.0 ) ) * qmG2.g ) * 0.14 * qmNear ); }",
    sun: "", ao: "vQmAo",
  },
  trim: {
    vertexPars: FRAME_VARYINGS.vertexPars + AT.vertexPars, vertexMain: FRAME_VARYINGS.vertexMain + AT.vertexMain, pars: FRAME_PARS + AT_PARS,
    albedo: GRAIN + "\n  diffuseColor.rgb = pow( vQmLook.rgb, vec3( 2.2 ) ) * ( 1.0 + qmNear * ( qmG1.b * 0.16 + qmG2.b * 0.14 ) );",
    rough: "", normal: "", sun: "", ao: "1.0",
  },
  bronze: {
    vertexPars: FRAME_VARYINGS.vertexPars, vertexMain: FRAME_VARYINGS.vertexMain, pars: FRAME_PARS,
    albedo: `
  {
    vec3 nf = normalize( vQmNf ); float a = texture2D( uQmGrain, vQmP.xy * 0.45 ).b + texture2D( uQmGrain, vQmP.zy * 0.45 + 0.3 ).b - 1.0; float b = texture2D( uQmGrain, vQmP.xz * 1.9 + vQmP.y ).b - 0.5;
    // green where rain lies and in the hollows, browner where it is worn
    float green = clamp( ( 1.0 - vQmAo ) * 0.55 + smoothstep( 0.25, 0.95, nf.y ) * 0.45 + a * 0.8, 0.0, 1.0 ) * 0.75; float lum = dot( diffuseColor.rgb, vec3( 0.2126, 0.7152, 0.0722 ) );
    diffuseColor.rgb = mix( diffuseColor.rgb, lum * vec3( 0.80, 1.16, 1.00 ) * 1.12, green ) * ( 1.0 + b * 0.22 );
    qmPatina = green;
  }`,
    extra: "float qmPatina;", rough: "roughnessFactor = clamp( roughnessFactor + 0.22 * qmPatina, 0.0, 1.0 );", metal: "metalnessFactor *= 1.0 - 0.6 * qmPatina;", normal: "", sun: "", ao: "vQmAo",
  },
};
