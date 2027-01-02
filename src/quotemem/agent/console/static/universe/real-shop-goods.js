/* The shop's goods: 24 pieces, their stands, the shop's own materials and light (imported by
   real-shop.js only; the shapes are real-shop-pieces.js, made in the look's workers).

   Every piece is one mesh, and all goods, stands and walls share one program: a picture of
   cloths (an array: slope, tone, gloss) and, for each vertex, colour, surface and baked light.
   It takes no sun, sky, snow, fog or probe grid: the shop looks the same at any hour.

   createGoods({ tier, grower, bare }) → { make(id), materials, surface(name, own), ready, dispose(), hold() (keeps the
     cloths and materials until its close()), stand(name) → Object3D, userData.anchors and .solid as in STANDS }; bare: the cloths alone
   createShopLight(renderer) → { envMap, bake(root, lamps), dispose() }, bake also by itself */

import * as THREE from "./three.js";
import { slices } from "./real-grow.js";
import { shape, cloths, SURFACES, TILES } from "./real-shop-pieces.js";

// id → its form (what the shapes' file calls it) and the stand it belongs on
export const PIECES = Object.freeze(Object.fromEntries(`scarf-wool-red scarf table|scarf-silk-blue square frame
|coat-camel coat mannequin|coat-rain-navy raincoat rail|jacket-down puffer rail|blazer-ink blazer mannequin
|knit-cream knit shelf|knit-lounge lounge shelf|dress-evening gown mannequin|dress-linen linen rail
|shirt-white shirt rail|shoes-running runner shelf|shoes-oxford oxford shelf|boots-walking boot shelf
|slippers-felt slipper shelf|bag-tote tote plinth|bag-evening clutch case|backpack-canvas backpack plinth
|strap-camera strap case|watch-steel watch case|gloves-leather gloves case|umbrella-long umbrella stand
|raincoat-child raincoat-small mannequin-small|harness-leather harness plinth`.split("|").map((l) => {
  const [id, form, stand] = l.trim().split(" "); return [id, Object.freeze({ form, stand })];
})));

const at = (x, y, z = 0, yaw = 0) => ({ x, y, z, yaw });
const stand = (size, anchors, solid, lamps) => Object.freeze({ size, anchors, lamps, solid: solid || [{ x: 0, z: 0, w: size[0], d: size[2], h: size[1] }] });
const FORM = [{ x: 0, z: 0, w: 0.5, d: 0.4, h: 1.7 }];
export const STANDS = Object.freeze({
  mannequin: stand([0.34, 0.83, 0.34], [at(0, 0)], FORM),
  "mannequin-small": stand([0.22, 0.53, 0.22], [at(0, 0)], [{ x: 0, z: 0, w: 0.35, d: 0.3, h: 1.05 }]),
  rail: stand([2.02, 1.65, 0.42], [-0.69, -0.23, 0.23, 0.69].map((x) => at(x, 1.64, 0, 0.75))),
  valet: stand([0.84, 1.65, 0.42], [at(0, 1.64)]),
  table: stand([1.6, 0.782, 0.82], [at(0, 0.782), at(-0.5, 0.782, 0, 0.2), at(0.5, 0.782, 0, -0.2)]),
  shelf: stand([1.81, 2.06, 0.42], [1.488, 0.968, 0.448].flatMap((y) => [at(-0.44, y, 0.02), at(0.44, y, 0.02)]), null,
    [1.94, 1.42, 0.9].flatMap((y) => [-0.62, -0.26, 0.26, 0.62].map((x) => ({ x, y, z: 0.12, to: [x, y - 1, -0.1], power: 1.1, angle: 1.35, reach: 0.75 })))),
  plinth: stand([0.53, 0.775, 0.53], [at(0, 0.775)]),
  case: stand([1.71, 1.25, 0.59], [-0.6, -0.2, 0.2, 0.6].map((x) => at(x, 0.914))),
  frame: stand([1.08, 1.65, 0.52], [at(0, 0)]),
  stand: stand([0.26, 0.52, 0.26], [at(0, 0)]),
});

const VERT = `
  attribute vec4 color; attribute vec4 surf; attribute vec4 lit; attribute vec4 aim;
  uniform vec2 uTile;
  varying vec3 vN; varying vec3 vP; varying vec2 vUv; varying vec4 vC; varying vec4 vS; varying vec4 vL; varying vec4 vA;
  #include <skinning_pars_vertex>
  void main() {
    vec4 p = vec4(position, 1.0); vec3 n = normal; vL = lit;
    #ifdef USE_SKINNING // a piece somebody has on (real-shop-body.js)
      #include <skinbase_vertex>
      mat4 bent = bindMatrixInverse * (skinWeight.x * boneMatX + skinWeight.y * boneMatY + skinWeight.z * boneMatZ + skinWeight.w * boneMatW) * bindMatrix;
      p = bent * p; n = mat3(bent) * n;
    #endif
    #ifdef USE_INSTANCING
      p = instanceMatrix * p; n = mat3(instanceMatrix) * n;
    #endif
    #ifdef USE_INSTANCING_COLOR
      vL = vec4(instanceColor, lit.a);
    #endif
    p = modelMatrix * p; vP = p.xyz; vN = mat3(modelMatrix) * n; vUv = uv * uTile; vC = color; vS = surf; vA = aim;
    gl_Position = projectionMatrix * (viewMatrix * p); // far off the plan the order matters
  }`;
// a cloth's colour and its slope, turned along the skin (P: a point of it, in the normal's own axes); also in the street (real-shop-street.js)
export const WEAVE = `
  precision highp sampler2DArray; uniform sampler2DArray uCloth;
  vec3 dyed(vec3 base, int l, float g) {
    if (l != 8) { return base * g * g * 4.0; }
    return base * mix(mix(vec3(0.008, 0.03, 0.09), vec3(0.03, 0.17, 0.3), smoothstep(0.1, 0.35, g)), mix(vec3(0.16, 0.42, 0.5), vec3(0.85, 0.78, 0.62), smoothstep(0.6, 0.9, g)), smoothstep(0.35, 0.6, g));
  }
  vec3 woven(vec3 N, vec3 P, vec2 uv, int l, vec2 t, float sheen) {
    vec3 a = dFdx(P); vec3 b = dFdy(P); vec2 s = dFdx(uv); vec2 e = dFdy(uv);
    vec3 A = cross(b, N); vec3 B = cross(N, a); vec3 T = A * s.x + B * e.x; vec3 U = A * s.y + B * e.y;
    float k = inversesqrt(max(max(dot(T, T), dot(U, U)), 1e-20));
    vec2 slope = t * 2.0 - 1.004;
    if (sheen > 0.1 && l != 8) { slope += (texture(uCloth, vec3(uv * 0.17, 9.0)).xy * 2.0 - 1.004) * 0.9; }
    return normalize(N + (T * slope.x + U * slope.y) * k);
  }`;
const FRAG = WEAVE + `
  uniform samplerCube uEnv; uniform float uMip; uniform vec3 uTint; uniform float uAlpha;
  varying vec3 vN; varying vec3 vP; varying vec2 vUv; varying vec4 vC; varying vec4 vS; varying vec4 vL; varying vec4 vA;
  vec3 env(vec3 d, float r) { return textureLod(uEnv, d, uMip * r * (2.0 - r)).rgb; }
  void main() {
    int l = int(vS.x + 0.5); float rough = vS.y / 255.0; float metal = vS.z / 255.0; float sheen = vS.w / 255.0;
    vec4 t = texture(uCloth, vec3(vUv, float(l)));
    vec3 N = normalize(vN); vec3 V = normalize(cameraPosition - vP);
    if (!gl_FrontFacing) { N = -N; }
    N = woven(N, vP, vUv, l, t.xy, sheen);
    vec3 base = dyed(pow(vC.rgb, vec3(2.2)) * uTint, l, t.z);
    #ifdef GLOW
      gl_FragColor = vec4(base * 6.0, 1.0);
    #else
    rough = clamp(rough * t.w * 2.0, 0.03, 1.0);
    float nv = max(dot(N, V), 0.02); float open = vC.a; float even = vL.a * 2.0;
    vec3 key = vL.rgb * vL.rgb * 4.0; vec3 L = normalize(vA.xyz + vec3(0.0, 1e-4, 0.0)); float soft = 0.35 * sheen;
    float nl = max(0.0, (dot(N, L) + soft) / (1.0 + soft));
    vec3 F0 = mix(vec3(0.04), base, metal);
    // the split sum's second half, fitted
    vec4 r = rough * vec4(-1.0, -0.0275, -0.572, 0.022) + vec4(1.0, 0.0425, 1.04, -0.04); float g = min(r.x * r.x, exp2(-9.28 * nv)) * r.x + r.y; vec2 ab = vec2(-1.04, 1.04) * g + r.zw;
    float shut = clamp(pow(nv + open, exp2(-16.0 * rough - 1.0)) - 1.0 + open, 0.0, 1.0);
    vec3 R = reflect(-V, N); vec3 H = normalize(L + V); float nh = max(dot(N, H), 0.0); float m = rough * rough; m *= m; float d = nh * nh * (m - 1.0) + 1.0;
    float spot = min(m / (d * d) * nl * 0.25 / (max(nl, 0.05) * nv * (1.0 - rough * 0.5) + rough * 0.5), 12.0);
    vec3 shine = (F0 * ab.x + ab.y) * env(R, rough) * shut * even + (F0 + (1.0 - F0) * pow(1.0 - max(dot(H, V), 0.0), 5.0)) * spot * key * open;
    vec3 soaked = base * (1.0 - metal) * (env(N, 1.0) * even * open + key * nl * mix(open, 1.0, 0.4));
    vec3 fuzz = sheen * pow(1.0 - nv, 3.0) * mix(base, vec3(dot(base, vec3(0.333))), 0.3) * 3.0 * (even * env(N, 1.0) + key * 0.5) * open;
    gl_FragColor = vec4(soaked + fuzz + shine, uAlpha < 1.0 ? clamp(uAlpha + dot(shine, vec3(0.5)), 0.0, 1.0) : 1.0);
    #endif
    #include <colorspace_fragment>
  }`;

// what a shop's page holds once: the picture of cloths, the environment, the materials
let kit = null;
function openKit() {
  if (kit) { kit.users++; return kit; }
  const cloth = new THREE.DataArrayTexture(new Uint8Array(13 * 4).fill(128), 1, 1, 13), made = new Map();
  Object.assign(cloth, { wrapS: THREE.RepeatWrapping, wrapT: THREE.RepeatWrapping, minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter, generateMipmaps: true, anisotropy: 8, needsUpdate: true });
  const shared = { uCloth: { value: cloth }, uEnv: { value: null }, uMip: { value: 6 } };
  const material = (o, tint = 0xffffff, alpha = 1, tile = [1, 1]) => {
    const m = new THREE.ShaderMaterial({ name: "Shop", vertexShader: VERT, fragmentShader: FRAG, uniforms: { ...shared, uTint: { value: new THREE.Color(tint) }, uAlpha: { value: alpha }, uTile: { value: new THREE.Vector2(...tile) } }, transparent: alpha < 1, depthWrite: alpha === 1, toneMapped: false, ...o });
    m.defaultAttributeValues = { ...m.defaultAttributeValues, color: [1, 1, 1, 1], surf: [9, 128, 0, 0], lit: [0.35, 0.33, 0.3, 0.35], aim: [0, 1, 0.3, 0] };
    m.userData.shop = true;
    return m;
  };
  kit = { users: 1, cloth, shared, main: material({ side: THREE.DoubleSide }),
    surface(name, { color = 0xffffff, rough, metal } = {}) {
      const key = [name, color, rough, metal].join();
      if (!made.has(key)) {
        const [l, r, m, s] = SURFACES[name === "glass" ? "lacquer" : name], glass = name === "glass";
        const own = material(name === "glow" ? { defines: { GLOW: 1 } } : glass ? { side: THREE.DoubleSide } : {}, color, glass ? 0.05 : 1, TILES[l]);
        own.defaultAttributeValues.surf = [l, Math.round((rough ?? (glass ? 0.03 : r)) * 255), (metal ?? m) * 255, Math.round(s * 255)];
        made.set(key, own);
      }
      return made.get(key);
    },
    close() { if (--kit.users) { return; } cloth.dispose(); kit.main.dispose(); made.forEach((m) => m.dispose()); kit = null; } };
  return kit;
}
const COLOURS = { wood: 0x5a3a28, marble: 0xc6beb1, brass: 0xc9a25c, plaster: 0xece4d6, lacquer: 0xf1ece2, linen: 0xd9cdb8, velvet: 0x4a1622, leather: 0x9a5a30, wool: 0x8a8078, glow: 0xffe9cf, glass: 0xf4fbf8, mirror: 0xe8eaec };

function geometryOf(d) {
  const g = new THREE.BufferGeometry(), set = (n, a, s, norm) => g.setAttribute(n, new THREE.BufferAttribute(a, s, norm));
  set("position", d.position, 3); set("normal", d.normal, 4, true); set("uv", d.uv, 2); set("color", d.color, 4, true); set("surf", d.surf, 4);
  g.setIndex(new THREE.BufferAttribute(d.index, 1));
  g.boundingBox = new THREE.Box3(new THREE.Vector3(...d.box.map((b) => b[0])), new THREE.Vector3(...d.box.map((b) => b[1])));
  g.boundingSphere = g.boundingBox.getBoundingSphere(new THREE.Sphere());
  return g;
}
// a copy with arrays of its own for the light, sharing the rest
const copyOf = (g) => { const c = new THREE.BufferGeometry(); for (const n in g.attributes) { c.setAttribute(n, g.attributes[n]); } c.setIndex(g.index); c.boundingBox = g.boundingBox; c.boundingSphere = g.boundingSphere; return c; };

export function createGoods({ tier = "high", grower = null, bare = false } = {}) {
  const own = openKit(), shapes = new Map(), copies = new Set(), low = tier === "low"; let over = false;
  const get = (name) => { if (!shapes.has(name)) { shapes.set(name, geometryOf(shape(name, low ? "low" : "high"))); } return shapes.get(name); };
  const wear = (c) => { if (!over) { own.cloth.image = { data: c.data, width: c.size, height: c.size, depth: c.layers }; own.cloth.dispose(); own.cloth.needsUpdate = true; } };
  const mesh = (name) => { const g = copyOf(get(name)), m = new THREE.Mesh(g, own.main); copies.add(g); m.userData.dispose = () => { g.dispose(); copies.delete(g); }; return m; };
  const run = (job, ...args) => (grower ? grower.run(job, ...args) : Promise.resolve().then(() => ({ goods: shape, cloths })[job](...args)));
  const names = bare ? [] : [...new Set([...Object.values(PIECES).map((p) => p.form), ...Object.keys(STANDS)])];
  const ready = Promise.all([run("cloths", low ? 256 : 512).then(wear), ...names.map((n) => (grower ? run("goods", n, low ? "low" : "high").then((d) => { if (!over && !shapes.has(n)) { shapes.set(n, geometryOf(d)); } }) : null))]);
  return { ready, surface: own.surface, hold: openKit,
    materials: Object.freeze(Object.fromEntries(Object.keys({ ...SURFACES, glass: 1 }).map((n) => [n, own.surface(n, { color: COLOURS[n] })]))),
    mesh, main: own.main, // (main: what every piece and stand is drawn with)
    make(id) {
      const piece = PIECES[id]; if (!piece || over) { return null; }
      const m = mesh(piece.form), b = m.geometry.boundingBox; m.name = id; m.userData.size = [b.max.x - b.min.x, b.max.y - b.min.y, b.max.z - b.min.z]; m.userData.stand = piece.stand;
      return m;
    },
    stand(name) {
      if (over || !STANDS[name]) { return null; }
      const m = mesh(name), { size, anchors, solid, lamps } = STANDS[name], { dispose } = m.userData; m.name = name;
      if (name === "case") {
        const g = new THREE.BoxGeometry(1.695, 0.335, 0.575), pane = new THREE.Mesh(g, own.surface("glass", { color: COLOURS.glass })); copies.add(g);
        pane.position.y = 1.07; pane.renderOrder = 2; m.add(pane); m.userData.dispose = () => { dispose(); g.dispose(); copies.delete(g); };
      }
      return Object.assign(m, { userData: { ...m.userData, size, anchors, solid, lamps } });
    },
    dispose() { if (over) { return; } over = true; [...copies, ...shapes.values()].forEach((g) => g.dispose()); shapes.clear(); copies.clear(); own.close(); },
  };
}

/* The light ---- */

const WARM = new THREE.Color(0xffe6cc);
// the lamps' light and the shade that things cast on one another, written into the meshes under root
export async function bake(root, lamps = []) {
  root.updateWorldMatrix(true, true);
  const all = [], P = new THREE.Vector3(), N = new THREE.Vector3(), Q = new THREE.Vector3(), back = root.matrixWorld.clone().invert(), turn = new THREE.Matrix3().getNormalMatrix(root.matrixWorld);
  root.traverse((o) => { if (o.isMesh && o.material.userData?.shop && !o.material.transparent) { all.push(o); } });
  const local = new Map(all.map((o) => [o, back.clone().multiply(o.matrixWorld)])), C = 0.06, room = new THREE.Box3();
  for (const o of all) { if (o.isInstancedMesh) { o.computeBoundingBox(); } else if (!o.geometry.boundingBox) { o.geometry.computeBoundingBox(); } room.union((o.isInstancedMesh ? o : o.geometry).boundingBox.clone().applyMatrix4(local.get(o))); }
  const { x: X0, y: Y0, z: Z0 } = room.min, [W, H, D] = room.getSize(new THREE.Vector3()).toArray().map((s) => Math.floor(s / C) + 1), full = new Uint8Array(W * H * D), high = new Uint8Array(W * H * D);
  const cell = (x, y, z) => { const i = Math.floor((x - X0) / C), j = Math.floor((y - Y0) / C), k = Math.floor((z - Z0) / C); return i < 0 || j < 0 || k < 0 || i >= W || j >= H || k >= D ? -1 : (k * H + j) * W + i; };
  await slices(all.length, 6, (i) => {
    const o = all[i], tag = (i % 254) + 1, p = o.geometry.attributes.position, ix = o.geometry.index, m = new THREE.Matrix4(), w = new Float32Array(p.count * 3);
    for (let c = 0; c < (o.isInstancedMesh ? o.count : 1); c++) {
      if (o.isInstancedMesh) { o.getMatrixAt(c, m); m.premultiply(local.get(o)); } else { m.copy(local.get(o)); }
      for (let v = 0; v < p.count; v++) { P.fromBufferAttribute(p, v).applyMatrix4(m).toArray(w, v * 3); }
      for (let t = 0; t < (ix || p).count; t += 3) {
        const [a, b, d] = [0, 1, 2].map((k) => (ix ? ix.getX(t + k) : t + k) * 3), x = w[a], y = w[a + 1], z = w[a + 2], bx = w[b] - x, by = w[b + 1] - y, bz = w[b + 2] - z, dx = w[d] - x, dy = w[d + 1] - y, dz = w[d + 2] - z;
        const n = Math.ceil(Math.max(Math.abs(bx) + Math.abs(by) + Math.abs(bz), Math.abs(dx) + Math.abs(dy) + Math.abs(dz)) / C - 0.6);
        for (let e = 0; e <= n; e++) { for (let f = 0; f <= n - e; f++) { const s = e / (n || 1), r = f / (n || 1), py = y + by * s + dy * r, g = cell(x + bx * s + dx * r, py, z + bz * s + dz * r); if (g >= 0) { full[g] = tag; const yf = (py - Y0) / C, h = Math.floor((yf - Math.floor(yf)) * 253) + 2; if (h > high[g]) { high[g] = h; } } } }
      }
    }
  });
  const own = [];
  root.traverse((o) => { for (const l of o.userData.lamps || []) { const m = back.clone().multiply(o.matrixWorld), [a, b] = [[l.x, l.y, l.z], l.to].map((p) => P.set(...p).applyMatrix4(m).toArray()); own.push({ ...l, x: a[0], y: a[1], z: a[2], to: b }); } });
  const beams = [...lamps, ...own].map((l) => { const d = l.to ? new THREE.Vector3(l.to[0] - l.x, l.to[1] - l.y, l.to[2] - l.z).normalize() : new THREE.Vector3(0, -1, 0), c = l.color ? new THREE.Color(l.color) : WARM, a = l.angle ?? 0.6; return { x: l.x, y: l.y, z: l.z, d, c, reach: l.reach, power: l.power ?? 1, inner: Math.cos(a * 0.45), outer: Math.cos(a) }; });
  const rgb = [0, 0, 0], hit = (x, y, z, id, ly = -1e9) => { const c = cell(x, y, z), v = c < 0 ? 0 : full[c]; return v > 0 && v !== id && Y0 + (Math.floor((y - Y0) / C) + high[c] / 254) * C > ly; };
  const blocked = (x, y, z, dx, dy, dz, to, id, py) => { for (let s = 0.06; s < to; s += 0.06) { if (hit(x + dx * s, y + dy * s, z + dz * s, s < 0.16 ? id : 0, s < 0.14 ? py + 0.004 : -1e9)) { return true; } } return false; };
  const light = (p, n, id) => {
    rgb.fill(0); Q.set(0, 0, 0); let even = 0, all = 0; const oy = p.y + Math.max(-0.003, n.y * 0.04);
    for (const l of beams) {
      const x = l.x - p.x, y = l.y - p.y, z = l.z - p.z, d = Math.hypot(x, y, z); if (d > (l.reach || 9)) { continue; }
      const cone = -(x * l.d.x + y * l.d.y + z * l.d.z) / d; if (cone < l.outer) { continue; }
      const t = Math.min(1, (cone - l.outer) / (l.inner - l.outer)); let e = l.power * t * t * (3 - 2 * t) * (l.reach ? (1 - d / l.reach) * 2 : (2.4 / Math.max(1, d)) ** 2);
      let free = 1; const w = 0.05;
      for (const [a, b] of [[0, 0], [w, w * 0.6], [-w, w * 0.8]]) { if (blocked(p.x + n.x * 0.04, oy, p.z + n.z * 0.04, x / d + a, y / d, z / d + b, Math.min(d - 0.18, 2.2), id, p.y)) { free -= 0.32; } }
      e *= free; rgb[0] += l.c.r * e; rgb[1] += l.c.g * e; rgb[2] += l.c.b * e; Q.x += x / d * e; Q.y += y / d * e; Q.z += z / d * e;
    }
    for (const [a, b, c] of [[0, 1, 0], [0.8, 0.5, 0], [-0.8, 0.5, 0], [0, 0.5, 0.8], [0, 0.5, -0.8]]) { if (a * n.x + b * n.y + c * n.z < -0.2) { continue; } all++; even += blocked(p.x + n.x * 0.04, oy, p.z + n.z * 0.04, a, b, c, 0.7, id, p.y) ? 0.42 : 1; }
    let foot = 1;
    if (n.y > 0.6) {
      const fy = p.y + 0.004; let near = hit(p.x, p.y + 0.02, p.z, id, fy) || hit(p.x, p.y + 0.07, p.z, id, fy) ? 4 : 0;
      for (let i = 0; i < 8; i++) { const a = Math.cos(i * 0.7854), c = Math.sin(i * 0.7854); if (hit(p.x + a * 0.12, p.y + 0.025, p.z + c * 0.12, id, fy) || hit(p.x + a * 0.21, p.y + 0.025, p.z + c * 0.21, id, fy)) { near++; } }
      foot = Math.max(0.22, 1 - near * 0.085); rgb[0] *= foot; rgb[1] *= foot; rgb[2] *= foot;
    }
    return (all ? even / all : 1) * (0.35 + 0.65 * foot);
  };
  const byte = (e) => Math.min(255, Math.round(Math.sqrt(e / 4) * 255));
  for (let idx = 0; idx < all.length; idx++) {
    const o = all[idx], tag = (idx % 254) + 1, { position: p, normal: q } = o.geometry.attributes, m = local.get(o), turnN = new THREE.Matrix3().getNormalMatrix(m);
    if (o.isInstancedMesh) { const one = new THREE.Matrix4(), c = new THREE.Color(); for (let i = 0; i < o.count; i++) { o.getMatrixAt(i, one); light(P.setFromMatrixPosition(one.premultiply(m)), N.set(0, 1, 0), tag); o.setColorAt(i, c.setRGB(...rgb.map((x) => Math.sqrt(x / 4)))); } continue; }
    const lit = new Uint8Array(p.count * 4), aim = new Int8Array(p.count * 4), step = 400, seen = new Map(), cs = Math.min(0.022, Math.max(0.004, (o.geometry.boundingSphere?.radius || 1) * 0.1)), fine = (x) => Math.round(x / cs);
    await slices(Math.ceil(p.count / step), 6, (s) => {
      for (let i = s * step; i < Math.min(p.count, (s + 1) * step); i++) {
        P.fromBufferAttribute(p, i).applyMatrix4(m); N.fromBufferAttribute(q, i).applyMatrix3(turnN).normalize();
        // points close together that face alike share one answer
        const k = (((fine(P.x - X0) * 4096 + fine(P.y - Y0)) * 4096 + fine(P.z - Z0)) * 3 + Math.round(N.x)) * 9 + Math.round(N.y) * 3 + Math.round(N.z), was = seen.get(k);
        if (was !== undefined) { lit.copyWithin(i * 4, was * 4, was * 4 + 4); aim.copyWithin(i * 4, was * 4, was * 4 + 4); continue; }
        seen.set(k, i); const even = light(P, N, tag); Q.applyMatrix3(turn).normalize();
        lit.set([byte(rgb[0]), byte(rgb[1]), byte(rgb[2]), Math.round(even * 0.36 * 255)], i * 4); aim.set([Q.x * 127, Q.y * 127, Q.z * 127, 0], i * 4);
      }
    });
    o.geometry.setAttribute("lit", new THREE.BufferAttribute(lit, 4, true)); o.geometry.setAttribute("aim", new THREE.BufferAttribute(aim, 4, true));
  }
}

export function createShopLight(renderer) {
  // a small studio: warm panels above, tall soft boxes beside, a dark floor
  const studio = new THREE.Scene(), box = new THREE.BoxGeometry(), used = [];
  const panel = (x, y, z, w, h, d, r, g, b, side) => { const m = new THREE.MeshBasicMaterial({ side: side || THREE.FrontSide }); m.color.setRGB(r, g, b); m.toneMapped = false; used.push(m); const o = new THREE.Mesh(box, m); o.position.set(x, y, z); o.scale.set(w, h, d); studio.add(o); };
  panel(0, 1.5, 0, 14, 6, 14, 0.48, 0.435, 0.38, THREE.BackSide);
  panel(0, -1.4, 0, 13.8, 0.1, 13.8, 0.3, 0.26, 0.22);
  for (const x of [-4, 0, 4]) { for (const z of [-3.5, 0.5, 4.5]) { panel(x, 4.4, z, 1.5, 0.05, 1.5, 9, 7.8, 6.3); } }
  for (const [x, z, w, d] of [[-6.8, 2, 0.1, 1.6], [6.8, -1, 0.1, 1.6], [2.5, -6.8, 1.8, 0.1]]) { panel(x, 1.2, z, w, 3.2, d, 7, 6.8, 6.6); }
  for (const [x, z] of [[-6.7, -3], [6.7, 4], [-3, 6.7], [-2, -6.7]]) { panel(x, 0.4, z, 1.6, 3.4, 1.6, 0.09, 0.06, 0.045); }
  const maker = new THREE.PMREMGenerator(renderer), target = maker.fromScene(studio, 0.03, 0.1, 40, { size: 128 }); maker.dispose(); used.forEach((m) => m.dispose()); box.dispose();
  const own = openKit(); own.shared.uEnv.value = target.texture; own.shared.uMip.value = target.texture.mipmaps.length - 1;
  return { envMap: target.texture, bake, dispose() { target.dispose(); own.close(); } };
}
