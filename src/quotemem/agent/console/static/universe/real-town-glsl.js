/* The real skin's town shaders (imported by real-town.js only).

   The town draws with a handful of materials that share these shader parts: every surface reads
   its colour and relief from two texture arrays (real-town-tex.js) by a per-vertex layer, carries
   its own ambient occlusion, and takes the sun through two shadow maps rendered once from the
   town itself (a fine one near the plaza, a coarse one round it). Windows show a room behind the
   glass: the view ray is followed into a box (walls, floor, ceiling, a doorway, furniture) lit
   warm when someone is home. Farther facades are flat walls whose windows, reveals, frames,
   shutters and sills are found by the same ray inside the shader (no geometry). */

// the sun's visibility from the town's two shadow maps, for the town and the cars in its streets
export const SUN_MAPS = /* glsl */ `
uniform highp sampler2D qmShN; uniform mat4 qmShNM; uniform vec4 qmShNP;
uniform highp sampler2D qmShW; uniform mat4 qmShWM; uniform vec4 qmShWP;
uniform vec3 qmSunL;
float qmSun = 1.0;
float qmTap(highp sampler2D m, vec2 uv, float z) { return step(z, texture(m, uv).r); }
// one shadow map: -1 outside it, else the lit fraction of nine taps
float qmShadowMap(highp sampler2D m, mat4 M, vec4 P, vec3 p) {
  vec3 q = (M * vec4(p, 1.0)).xyz * 0.5 + 0.5;
  if (q.x < 0.002 || q.x > 0.998 || q.y < 0.002 || q.y > 0.998 || q.z > 1.0) { return -1.0; }
  float z = q.z - P.w; vec2 t = P.xy * 1.2; float s = qmTap(m, q.xy, z);
  s += qmTap(m, q.xy + vec2(t.x, 0.0), z) + qmTap(m, q.xy - vec2(t.x, 0.0), z);
  s += qmTap(m, q.xy + vec2(0.0, t.y), z) + qmTap(m, q.xy - vec2(0.0, t.y), z);
  s += qmTap(m, q.xy + t * vec2(0.7, 0.7), z) + qmTap(m, q.xy - t * vec2(0.7, 0.7), z);
  s += qmTap(m, q.xy + t * vec2(0.7, -0.7), z) + qmTap(m, q.xy + t * vec2(-0.7, 0.7), z);
  return s / 9.0;
}
// the sun's visibility at a town point (-1: outside both maps)
float qmSunVis(vec3 p, vec3 n) {
  float ndl = dot(n, qmSunL);
  if (ndl <= 0.0) { return 1.0; }
  vec3 q = p + n * (0.04 + 0.3 * (1.0 - ndl)) + qmSunL * 0.05;
  float s = qmShNP.z > 0.5 ? qmShadowMap(qmShN, qmShNM, qmShNP, q) : -1.0;
  if (s < 0.0 && qmShWP.z > 0.5) { s = qmShadowMap(qmShW, qmShWM, qmShWP, q); }
  return s;
}
`;

// declarations shared by every town material (fragment shader)
export const COMMON = SUN_MAPS + /* glsl */ `
uniform highp sampler2DArray qmAlb;
uniform highp sampler2DArray qmSrf;
uniform float qmTile[16];
uniform vec3 qmCamL;
varying vec4 vMat; varying float vAO; varying vec2 vUvM; varying vec3 vTP; varying vec3 vTN;
float qmNS = 1.0;
vec4 qmS = vec4(0.5, 0.5, 0.9, 1.0);
vec2 qmUv = vec2(0.0);
float qmHash(vec2 p) { p = fract(p * vec2(0.1031, 0.1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }
vec3 qmUnpack(float c) { return vec3(floor(c / 1024.0), mod(floor(c / 32.0), 32.0), mod(c, 32.0)) / 31.0; }
// a room behind a window: pw the point on the pane (metres from its lower left), size the pane,
// e the view ray in the window's frame (x right, y up, z into the room), sill the pane's height
// over the room's floor; lit: someone is home; shop: a deeper, brighter room with shelves
vec3 qmRoom(vec2 pw, vec2 size, vec3 e, float seed, float lit, float shop, float sill) {
  float W = max(size.x * 2.0, 2.8) + shop * 3.0;
  float H = 2.85 + shop * 0.5;
  float D = 3.4 + fract(seed * 7.13) * 2.6 + shop * 2.5;
  float cx = (fract(seed * 5.71) - 0.5) * (W - size.x) * 0.6;
  vec3 o = vec3(pw.x - size.x * 0.5 + cx, sill + pw.y, 0.02);
  vec3 d = normalize(vec3(e.x, e.y, max(e.z, 0.05)));
  float tx = d.x > 0.0 ? (W * 0.5 - o.x) / d.x : (-W * 0.5 - o.x) / min(d.x, -1e-4);
  float ty = d.y > 0.0 ? (H - o.y) / d.y : (-o.y) / min(d.y, -1e-4);
  float tz = (D - o.z) / d.z;
  float t = min(tx, min(ty, tz));
  vec3 h = o + d * t;
  float k = fract(seed * 3.7);
  vec3 wallC = k < 0.3 ? vec3(0.62, 0.55, 0.43) : k < 0.55 ? vec3(0.5, 0.53, 0.47) : k < 0.75 ? vec3(0.66, 0.6, 0.52) : vec3(0.55, 0.42, 0.36);
  vec3 c;
  if (t == ty) {
    c = d.y > 0.0 ? vec3(0.78, 0.75, 0.7) : mix(vec3(0.26, 0.16, 0.09), vec3(0.42, 0.36, 0.28), step(0.5, fract(seed * 5.1)));
    if (d.y < 0.0 && shop < 0.5) { // a rug
      vec2 r = abs(h.xz - vec2(0.0, D * 0.5)) - vec2(W * 0.28, D * 0.25);
      c = max(r.x, r.y) < 0.0 ? mix(vec3(0.45, 0.16, 0.12), vec3(0.2, 0.25, 0.4), step(0.5, fract(seed * 13.1))) : c;
    }
  } else if (t == tz) {
    c = wallC;
    float dx = h.x - (fract(seed * 9.7) - 0.5) * W * 0.5;
    if (abs(dx) < 0.45 && h.y < 2.1) { c = vec3(0.09, 0.075, 0.065); }
    float px = h.x + (fract(seed * 4.3) - 0.5) * W * 0.4;
    if (abs(px) < 0.35 && abs(h.y - 1.6) < 0.25 && abs(dx) > 0.6) { c = abs(px) < 0.3 && abs(h.y - 1.6) < 0.2 ? vec3(0.3, 0.28, 0.22) + 0.25 * fract(seed * vec3(3.1, 5.3, 7.9)) : vec3(0.15, 0.1, 0.06); }
    if (shop > 0.5 && h.y > 0.3 && h.y < 2.3) { c *= 0.55 + 0.45 * step(0.12, fract(h.y * 2.2)); c += 0.12 * fract(seed * vec3(7.0, 11.0, 13.0)) * step(0.5, fract(h.x * 3.0)); }
  } else {
    c = wallC * 0.92;
    if (h.y < 0.85 && h.z > D * 0.35 && h.z < D * 0.8 && shop < 0.5) { c = mix(vec3(0.3, 0.22, 0.16), vec3(0.22, 0.28, 0.3), step(0.5, fract(seed * 17.3))); }
    if (h.y > 0.4 && h.y < 2.0 && h.z > D * 0.15 && h.z < D * 0.3 && fract(seed * 2.9) > 0.5) { c = vec3(0.24, 0.17, 0.1) * (0.7 + 0.3 * step(0.2, fract(h.y * 3.0))); }
  }
  vec3 lamp = vec3(cx * 0.3, H - 0.35, D * 0.45);
  vec3 dl = h - lamp;
  float fall = 1.0 / (1.0 + 0.22 * dot(dl, dl));
  float day = 0.05 * (1.0 - 0.7 * clamp(h.z / D, 0.0, 1.0));
  vec3 L = vec3(0.075, 0.072, 0.07) * (1.0 - 0.75 * clamp(h.z / D, 0.0, 1.0)) + vec3(day);
  if (lit > 0.5) { L += vec3(1.0, 0.66, 0.36) * (0.18 + 1.25 * fall) * (0.55 + 0.6 * fract(seed * 2.3)) * (1.0 + shop * 0.8); }
  vec3 col = c * L;
  // curtains at the sides of the pane, sheer; blinds part-way down in some windows
  float cw = 0.16 + 0.18 * fract(seed * 6.1);
  float side = min(pw.x, size.x - pw.x) / size.x;
  float fold = 0.8 + 0.2 * sin(pw.x * 55.0);
  vec3 cloth = mix(vec3(0.85, 0.8, 0.7), vec3(0.75, 0.55, 0.45), step(0.7, fract(seed * 8.3)));
  vec3 glow = lit > 0.5 ? vec3(1.0, 0.68, 0.38) * 0.42 : vec3(0.05);
  if (shop < 0.5 && side < cw) { col = mix(col, cloth * glow * fold, 0.82); }
  float blind = fract(seed * 12.7) > 0.7 ? size.y * (0.55 + 0.35 * fract(seed * 4.9)) : size.y + 1.0;
  if (shop < 0.5 && pw.y > blind) { col = mix(col, cloth * (glow + 0.03) * (0.85 + 0.15 * step(0.5, fract(pw.y * 25.0))), 0.92); }
  return col;
}
`;

// vertex: the town attributes, the town-space position and normal
export const VERT_DECL = /* glsl */ `
attribute vec4 aMat;
#ifndef QM_UNIT
attribute float aAO; attribute vec2 aUvM;
#endif
varying vec4 vMat; varying float vAO; varying vec2 vUvM; varying vec3 vTP; varying vec3 vTN;
#ifdef QM_FACADE
attribute vec4 aF0; attribute vec4 aF1; attribute vec4 aF2; attribute vec4 aF3;
varying vec4 vF0; varying vec4 vF1; varying vec4 vF2; varying vec4 vF3;
#endif
#if defined(QM_FACADE) || defined(QM_GLASS)
attribute vec3 aTan; varying vec3 vTan;
#endif
#ifdef QM_GLASS
attribute vec4 aWin; attribute vec4 aWin2; varying vec4 vWin; varying vec4 vWin2;
#endif
#ifdef QM_UNIT
attribute vec3 aUnit;
#endif
`;

export const VERT_MAIN = /* glsl */ `
  vMat = aMat;
  #ifndef QM_UNIT
    vAO = aAO; vUvM = aUvM;
  #else
    vAO = 1.0; vUvM = vec2(0.0);
  #endif
  vec4 qmP = vec4(transformed, 1.0); vec3 qmN = objectNormal;
  #ifdef USE_INSTANCING
    qmP = instanceMatrix * qmP; qmN = mat3(instanceMatrix) * qmN;
  #endif
  vTP = qmP.xyz; vTN = normalize(qmN);
  #ifdef QM_FACADE
    vF0 = aF0; vF1 = aF1; vF2 = aF2; vF3 = aF3;
  #endif
  #if defined(QM_FACADE) || defined(QM_GLASS)
    vTan = aTan;
    #ifdef USE_INSTANCING
      vTan = normalize(mat3(instanceMatrix) * aTan);
    #endif
  #endif
  #ifdef QM_GLASS
    vWin = aWin; vWin2 = aWin2;
  #endif
  #ifdef QM_UNIT
  {
    float qsx = length(instanceMatrix[0].xyz); float qsy = length(instanceMatrix[1].xyz); float qsz = length(instanceMatrix[2].xyz);
    vUvM = vec2(aUnit.x * (aUnit.z < 0.5 ? qsx : aUnit.z < 1.5 ? qsz : qsx), aUnit.y * (aUnit.z < 1.5 ? qsy : qsz));
  }
  #endif
`;

// the layer's colour and surface, the macro variation and weathering (after <color_fragment>)
export const SURFACE = /* glsl */ `
  {
    int qmL = int(vMat.x + 0.5);
    qmUv = vUvM / qmTile[qmL];
    vec3 qmAl = texture(qmAlb, vec3(qmUv, float(qmL))).rgb;
    qmS = texture(qmSrf, vec3(qmUv, float(qmL)));
    diffuseColor.rgb *= qmAl;
    bool wall = abs(vTN.y) < 0.5;
    vec2 mUv = (wall ? vUvM + vec2(vTP.x + vTP.z, 0.0) * 0.37 : vTP.xz) / 64.0;
    vec4 qmM = texture(qmSrf, vec3(mUv, 15.0));
    float grime = vMat.z;
    diffuseColor.rgb *= mix(0.86, 1.1, qmM.r) * mix(0.9, 1.06, qmM.g) * mix(vec3(0.97, 1.0, 1.04), vec3(1.04, 1.0, 0.95), qmM.g);
    if (wall) {
      float g1 = 1.0 - smoothstep(0.15, 1.0 + 1.2 * qmM.g, vTP.y);
      float st = smoothstep(0.52, 0.85, qmM.b) * (0.2 + 0.8 * (1.0 - vAO));
      float dirt = clamp(grime * (0.55 * g1 + 0.6 * st), 0.0, 0.8);
      float lum = dot(diffuseColor.rgb, vec3(0.3, 0.55, 0.15));
      diffuseColor.rgb = mix(diffuseColor.rgb, vec3(lum) * vec3(0.62, 0.58, 0.52), dirt);
      float sunward = max(0.0, dot(normalize(vTN.xz + 1e-5), normalize(qmSunL.xz + 1e-5)));
      diffuseColor.rgb = mix(diffuseColor.rgb, vec3(lum) * vec3(1.05, 1.02, 0.97), 0.1 * sunward * grime);
    } else if (vTN.y > 0.3 && grime > 0.0) {
      diffuseColor.rgb *= 1.0 - 0.3 * grime * smoothstep(0.45, 0.8, qmM.g) * qmM.a;
    }
    float flag = vMat.w;
    if (abs(flag - 1.0) < 0.5) { // awning stripes along u
      float sw = 0.3; float s = step(0.5, fract(vUvM.x / (2.0 * sw)));
      diffuseColor.rgb = mix(diffuseColor.rgb, qmAl * vec3(0.86, 0.82, 0.74), s);
    }
  }
`;

export const ROUGH = /* glsl */ `
  roughnessFactor = clamp(qmS.b * (vMat.w > 5.5 ? 0.6 : 1.0), 0.04, 1.0);

`;

// relief from the surface layer, on a frame taken from the screen-space derivatives
export const NORMAL = /* glsl */ `
  if (qmNS > 0.0) {
    vec2 qn = (qmS.rg * 2.0 - 1.0) * qmNS;
    vec3 dp1 = dFdx(-vViewPosition); vec3 dp2 = dFdy(-vViewPosition);
    vec2 du1 = dFdx(qmUv); vec2 du2 = dFdy(qmUv);
    vec3 dp2p = cross(dp2, normal); vec3 dp1p = cross(normal, dp1);
    vec3 T = dp2p * du1.x + dp1p * du2.x; vec3 B = dp2p * du1.y + dp1p * du2.y;
    float im = inversesqrt(max(dot(T, T), dot(B, B)) + 1e-20);
    normal = normalize(normal + (T * qn.x + B * qn.y) * im);
  }
`;

export const SUN = /* glsl */ `
  {
    float qv = qmSunVis(vTP, normalize(vTN));
    #ifdef QM_FACADE
      if (qv < 0.0) { qv = (vF3.w > 0.5 || vTN.y > 0.5) ? 1.0 : smoothstep(vF1.w - 6.0, vF1.w - 1.5, vTP.y); }
      qmSun *= qmOpen;
    #endif
    qmSun *= qv < 0.0 ? 1.0 : qv;
  }
`;

export const AO = /* glsl */ `
  {
    float qmAo = vAO * mix(1.0, qmS.a, 0.7);
    // the street canyon: less sky reaches the lower storeys and the street itself
    // (and the houses across the street hide part of every facade's sky)
    if (abs(vTN.y) < 0.5) { qmAo *= 0.86 * mix(0.6, 1.0, smoothstep(0.0, 15.0, vTP.y)); }
    else if (vTN.y > 0.5 && vTP.y < 0.6) { qmAo *= 0.8; }
    reflectedLight.indirectDiffuse *= qmAo;
    // glass mirrors the open sky above the street: its reflection keeps the sky (only the surface AO)
    float qmSpecAo = qmAo;
    #ifdef QM_GLASS
      qmSpecAo = vAO;
    #endif
    #ifdef QM_FACADE
      if (qmKind == 1.0) { qmSpecAo = 1.0; }
    #endif
    reflectedLight.indirectSpecular *= qmSpecAo;
  }
`;

// the flat facades: windows, reveals, frames, shutters, sills and shop fronts found by the view ray
//   vF0: bay width, offset of the first bay, storey height, ground storey height
//   vF1: window width, window height, sill height over the floor, eave height
//   vF2: seed, share of lit windows, shutter colour (packed + 1, 0: none), bays
//   vF3: shop ground floor, reveal depth, frame colour (packed), sunlit front (1: no street wall opposite)
export const FACADE = /* glsl */ `
  float qmKind = 0.0; // 0 wall, 1 glass, 2 reveal, 3 frame, 4 shutter, 5 stone trim, 6 fascia
  vec3 qmRoomC = vec3(0.0); float qmOpen = 1.0; float qmAoF = 1.0;
  if (abs(vTN.y) < 0.5) {
    float u = vUvM.x; float v = vUvM.y;
    float bay = vF0.x; float sH = vF0.z; float gH = vF0.w;
    float st = v < gH ? 0.0 : 1.0 + floor((v - gH) / sH);
    float fv = v < gH ? v : v - gH - (st - 1.0) * sH;
    float sh = v < gH ? gH : sH;
    float bi = floor((u - vF0.y) / bay);
    float cu = (u - vF0.y) - (bi + 0.5) * bay;
    bool inBays = bi >= 0.0 && bi < vF2.w;
    float hw = vF1.x * 0.5; float y0 = vF1.z; float y1 = vF1.z + vF1.y;
    bool shop = st < 0.5 && vF3.x > 0.5;
    if (shop) { hw = min(bay * 0.42, 1.7); y0 = 0.45; y1 = min(gH - 0.75, 3.1); }
    float top = v - fv + y1;
    bool fits = inBays && top < vF1.w - 0.35;
    float cellSeed = qmHash(vec2(bi + vF2.x * 17.0, st + vF2.x * 3.0));
    // the sill and the storey's string course
    if (fits && !shop && st > 0.5 && abs(cu) < hw + 0.07 && fv < y0 && fv > y0 - 0.08) { qmKind = 5.0; }
    if (fits && !shop && st > 0.5 && abs(cu) < hw + 0.07 && fv < y0 - 0.08 && fv > y0 - 0.3) { qmAoF = mix(0.72, 1.0, smoothstep(y0 - 0.3, y0 - 0.08, y0 - fv + y0 - 0.38)); }
    if (st > 0.5 && fv < 0.12 && st < 1.5) { qmKind = 5.0; }
    if (shop && fv > gH - 0.68 && fv < gH - 0.12 && inBays) { qmKind = 6.0; }
    // shutters beside the opening
    if (fits && !shop && vF2.z > 0.5 && abs(cu) > hw + 0.02 && abs(cu) < hw * 2.0 + 0.02 && fv > y0 && fv < y1) { qmKind = 4.0; }
    if (fits && abs(cu) < hw && fv > y0 && fv < y1) {
      // the opening: follow the view ray into the reveal
      vec3 V = normalize(vTP - qmCamL);
      vec3 T = normalize(vTan); vec3 N = normalize(vTN);
      float eu = dot(V, T); float ev = V.y; float en = max(-dot(V, N), 0.03);
      float rd = vF3.y;
      float yc = (y0 + y1) * 0.5; float hh = (y1 - y0) * 0.5;
      float px = cu; float py = fv - yc;
      float du = eu > 0.0 ? (hw - px) * en / eu : (-hw - px) * en / min(eu, -1e-4);
      float dv = ev > 0.0 ? (hh - py) * en / ev : (-hh - py) * en / min(ev, -1e-4);
      float dh = min(du, dv);
      vec3 S = qmSunL; float su = dot(S, T); float sv = S.y; float sn = dot(S, N);
      if (dh < rd) {
        qmKind = 2.0;
        float hx = px + eu / en * dh; float hy = py + ev / en * dh;
        qmAoF = mix(0.55, 0.92, 1.0 - dh / rd);
        if (sn > 0.0) { float s = dh / sn; float ox = hx + su * s; float oy = hy + sv * s; qmOpen = step(abs(ox), hw) * step(abs(oy), hh); }
        if (du < dv) { qmAoF *= 0.92; } else if (ev > 0.0) { qmAoF *= 0.75; }
      } else {
        float gx = px + eu / en * rd; float gy = py + ev / en * rd;
        vec2 pw = vec2(gx + hw, gy + hh);
        vec2 size = vec2(2.0 * hw, 2.0 * hh);
        if (sn > 0.0) { float s = rd / sn; float ox = gx + su * s; float oy = gy + sv * s; qmOpen = step(abs(ox), hw) * step(abs(oy), hh); }
        float closed = !shop && vF2.z > 0.5 && cellSeed < 0.14 ? 1.0 : 0.0;
        float fr = 0.065;
        bool frame = pw.x < fr || pw.x > size.x - fr || pw.y < fr || pw.y > size.y - fr
          || (!shop && abs(pw.x - size.x * 0.5) < 0.03) || (!shop && abs(pw.y - size.y * 0.72) < 0.025);
        if (closed > 0.5) { qmKind = 4.0; }
        else if (frame) { qmKind = 3.0; }
        else {
          qmKind = 1.0;
          float lit = step(cellSeed, vF2.y * (shop ? 2.2 : 1.0));
          vec3 e = normalize(vec3(eu, ev, en));
          qmRoomC = qmRoom(pw, size, e, cellSeed, lit, shop ? 1.0 : 0.0, shop ? 0.4 : y0);
        }
        qmAoF = 0.8;
      }
    }
    if (qmKind == 1.0) {
      diffuseColor.rgb = vec3(0.012);
      qmNS = 0.0;
    } else if (qmKind == 3.0 || qmKind == 6.0) {
      diffuseColor.rgb = qmUnpack(vF3.z) * (qmKind == 6.0 ? 0.55 : 1.0);
      qmS = vec4(0.5, 0.5, 0.5, 1.0); qmNS = 0.0;
    } else if (qmKind == 4.0) {
      vec3 sc = qmUnpack(vF2.z - 1.0);
      float sl = fract(v / 0.05);
      diffuseColor.rgb = sc * (0.62 + 0.38 * sl);
      qmS = vec4(0.5, 0.5, 0.6, 1.0); qmNS = 0.0;
    } else if (qmKind == 5.0) {
      diffuseColor.rgb = vec3(0.78, 0.73, 0.64);
      qmS.b = 0.8;
    } else if (qmKind == 2.0) {
      diffuseColor.rgb *= 0.95;
    }
  } else if (vTN.y > 0.5) {
    diffuseColor.rgb = vec3(0.21, 0.205, 0.2) * (0.8 + 0.4 * qmHash(floor(vTP.xz * 0.5)));
  }
`;

export const FACADE_ROUGH = /* glsl */ `
  if (qmKind == 1.0) { roughnessFactor = 0.05; }
  else if (qmKind == 3.0 || qmKind == 4.0 || qmKind == 6.0) { roughnessFactor = 0.55; }
`;

export const FACADE_EMIT = /* glsl */ `
  if (qmKind == 1.0) {
    float nv = clamp(dot(normalize(vViewPosition), normal), 0.0, 1.0);
    float F = 0.04 + 0.96 * pow(1.0 - nv, 5.0);
    totalEmissiveRadiance += qmRoomC * (1.0 - F);
  }
`;

// the glass of the near windows: glazing bars from the pane's own layout, the room behind
//   vWin: pane width, height, its sill over the room's floor, seed; vWin2: lit, shop, columns, rows
export const GLASS = /* glsl */ `
  vec3 qmRoomC = vec3(0.0); bool qmBar = false;
  {
    vec2 pw = vUvM; vec2 size = vWin.xy;
    float cols = vWin2.z; float rows = vWin2.w;
    float gx = abs(fract(pw.x / (size.x / cols) + 0.5) - 0.5) * (size.x / cols);
    float gy = abs(fract(pw.y / (size.y / rows) + 0.5) - 0.5) * (size.y / rows);
    qmBar = (cols > 1.5 && gx < 0.014 && pw.x > 0.02 && pw.x < size.x - 0.02) || (rows > 1.5 && gy < 0.014 && pw.y > 0.02 && pw.y < size.y - 0.02);
    if (qmBar) {
      qmS = vec4(0.5, 0.5, 0.5, 1.0);
    } else {
      vec3 V = normalize(vTP - qmCamL);
      vec3 T = normalize(vTan); vec3 N = normalize(vTN);
      vec3 e = normalize(vec3(dot(V, T), V.y, max(-dot(V, N), 0.03)));
      qmRoomC = qmRoom(pw, size, e, vWin.w, vWin2.x, vWin2.y, vWin.z);
      diffuseColor.rgb = vec3(0.01);
      qmS = vec4(0.5, 0.5, 0.05, 1.0);
    }
    qmNS = 0.0;
  }
`;

export const GLASS_ROUGH = /* glsl */ `
  roughnessFactor = qmBar ? 0.5 : 0.04;
`;

export const GLASS_NORMAL = /* glsl */ `
  if (!qmBar) { // old panes are never quite flat: each tilts a little its own way
    vec3 w = vec3(qmHash(vWin.ww * 31.0 + floor(vUvM * 3.0)), qmHash(vWin.ww * 57.0 + 1.3), qmHash(vWin.ww * 13.0 + 7.1)) - 0.5;
    normal = normalize(normal + w * 0.035);
  }
`;

export const GLASS_EMIT = /* glsl */ `
  if (!qmBar) {
    float nv = clamp(dot(normalize(vViewPosition), normal), 0.0, 1.0);
    float F = 0.04 + 0.96 * pow(1.0 - nv, 5.0);
    totalEmissiveRadiance += qmRoomC * (1.0 - F);
  }
`;
