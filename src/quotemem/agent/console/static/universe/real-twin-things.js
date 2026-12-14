/* QuoteMem memory universe: what stands about a real place's square (imported by real-twin.js only, where the pack has any).

   buildThings({ THREE, doc, load, lit, work, seed }) → { group, casts, update(dt, reduced), setHour({ elevation, night, lamp }),
   dispose() }: doc: the pack's own list (below); load(file) → a checked scene of the pack; lit(material, geometry) → a promise
   of that material lit as the monument is; work(fn, rank): a task of its own for anything long. group: in the place's metres
   (x east, y up, z south); casts: what throws a shade.

   The list names the shapes' file and how often each stands where:
   { "file": "mesh/things.glb", "uvs": 32,          the shapes; their texture coordinates are 0 to 1 over this many tiles
     "static": ["balustrade"],                      shapes already in their place
     "kinds": { "lamp": { "parts": ["lamp"], "far": ["lamp-far"] } },
     "far": [55, 0, 80],                            past this many metres from (east, north) the simpler shapes stand
     "places": { "lamp": [[east, north, up, turn, scale, tint]] },   turn in degrees (from east towards north)
     "shades": "shades",                            the soft shade on the ground round each (one shape, its alpha the shade)
     "pools": "pools", "glows": { "lamp": ["lamp-glow", "lamp-glow-far"] },   after dark: the light on the ground, the lamps' glass
     "birds": { "parts": [body, head, feet], "at": [[east, north, up, turn, tone]] } }
   Every corner has a tint (COLOR_0, 1.6 at 255) over the scanned surface and, as its alpha, the share of the light that
   reaches it. What stands is joined into one mesh a material, so the square's furniture is a few draw calls.

   Pure parts for tests: turned, strut. */

const TINT = 1.6;
const RAD = Math.PI / 180;
/* turned(x, y, z, place, out, at): a point of a shape set at its place [east, north, up, turn, scale], written to out[at..] */
export function turned(x, y, z, [e, n, up, turn = 0, scale = 1], out, at) {
  const c = Math.cos(turn * RAD); const s = Math.sin(turn * RAD);
  out[at] = e + (x * c + z * s) * scale; out[at + 1] = up + y * scale; out[at + 2] = -n + (z * c - x * s) * scale;
  return out;
}

/* strut(t, k) → { x, turn, nod, step } for bird k at time t (s): it stands and looks about, pecks a few times, turns and walks a
   step or two, and later back, each to its own clock. x: metres ahead of its place, turn: radians, nod: 0 to 1 (its beak at the
   ground), step: the head's walk, -1 to 1 */
export function strut(t, k) {
  const h = (i) => { const v = Math.sin((k + 1) * 12.9898 + i * 78.233) * 43758.5453; return v - Math.floor(v); };
  const span = 7 + 6 * h(0); const at = t / span + h(1); const round = Math.floor(at); const f = at - round;
  const ease = (a, b) => { const u = Math.max(0, Math.min(1, (f - a) / (b - a))); return u * u * (3 - 2 * u); };
  const out = round % 2 === 0; const far = 0.25 + 0.35 * h(2);
  const go = ease(0.62, 0.88); const about = ease(0.5, 0.6);
  const look = f < 0.5 ? 0.45 * Math.sin(f * 4 * Math.PI) : 0;
  const pecks = f < 0.5 ? Math.max(0, Math.sin(f * 2 * Math.PI * (3 + Math.floor(3 * h(3))))) ** 3 : 0;
  return { x: far * (out ? go : 1 - go), turn: Math.PI * (out ? 1 - about : about) + look, nod: pecks, step: f > 0.62 && f < 0.88 ? Math.sin(f * span * 16) : 0 };
}

export async function buildThings({ THREE, doc, load, lit, work }) {
  const group = new THREE.Group(); group.name = "things";
  const casts = []; const own = []; // what to let go of at the end
  const keep = (x) => { own.push(x); return x; };
  const scene = await load(doc.file); const uvs = doc.uvs || 32;
  const shape = new Map();
  scene.updateMatrixWorld(true);
  scene.traverse((o) => { if (o.isMesh) { shape.set(o.name, o); } });

  // a shape's corners as plain numbers, its own scale taken in
  const plain = new Map();
  function read(name) {
    if (plain.has(name)) { return plain.get(name); }
    const o = shape.get(name); if (!o) { throw new Error(`no shape ${name}`); }
    const g = o.geometry; const a = g.attributes; const n = a.position.count; const v = new THREE.Vector3();
    const r = { n, material: o.material, pos: new Float32Array(n * 3), nrm: new Float32Array(n * 3), uv: new Float32Array(n * 2), col: new Float32Array(n * 3), ao: new Uint8Array(n), idx: Uint32Array.from(g.index.array) };
    for (let i = 0; i < n; i++) {
      v.fromBufferAttribute(a.position, i).applyMatrix4(o.matrixWorld).toArray(r.pos, i * 3);
      v.fromBufferAttribute(a.normal, i).toArray(r.nrm, i * 3);
      r.uv[i * 2] = a.uv.getX(i) * uvs; r.uv[i * 2 + 1] = a.uv.getY(i) * uvs;
      r.col[i * 3] = a.color.getX(i) * TINT; r.col[i * 3 + 1] = a.color.getY(i) * TINT; r.col[i * 3 + 2] = a.color.getZ(i) * TINT;
      r.ao[i] = Math.round(a.color.getW(i) * 255);
    }
    g.dispose(); plain.set(name, r);
    return r;
  }

  // every shape with its places, sorted by material, then joined
  const heaps = new Map(); // material name → [{ shape, places }]
  const put = (name, places) => { const s = read(name); const k = s.material.name; if (!heaps.has(k)) { heaps.set(k, []); } heaps.get(k).push({ s, places }); };
  const HERE = [0, 0, 0, 0, 1, 1];
  const [fe, fn, reach] = doc.far || [0, 0, Infinity];
  await work(() => {
    for (const name of doc.static || []) { put(name, [HERE]); }
    for (const [kind, places] of Object.entries(doc.places || {})) {
      const k = doc.kinds[kind]; const isFar = (p) => k.far && Math.hypot(p[0] - fe, p[1] - fn) > reach;
      const near = places.filter((p) => !isFar(p)); const far = places.filter(isFar);
      if (near.length) { for (const part of k.parts) { put(part, near); } }
      if (far.length) { for (const part of k.far) { put(part, far); } }
    }
  }, 0);
  function join(list) {
    let n = 0; let m = 0;
    for (const { s, places } of list) { n += s.n * places.length; m += s.idx.length * places.length; }
    const pos = new Float32Array(n * 3); const nrm = new Float32Array(n * 3); const uv = new Float32Array(n * 2); const col = new Float32Array(n * 3); const ao = new Uint8Array(n); const idx = n > 65535 ? new Uint32Array(m) : new Uint16Array(m);
    let i = 0; let j = 0;
    for (const { s, places } of list) {
      for (const p of places) {
        const spin = [0, 0, 0, p[3], 1]; const tone = p[5] === undefined ? 1 : p[5];
        for (let q = 0; q < s.n; q++) {
          turned(s.pos[q * 3], s.pos[q * 3 + 1], s.pos[q * 3 + 2], p, pos, (i + q) * 3);
          turned(s.nrm[q * 3], s.nrm[q * 3 + 1], s.nrm[q * 3 + 2], spin, nrm, (i + q) * 3);
          for (let c = 0; c < 3; c++) { col[(i + q) * 3 + c] = s.col[q * 3 + c] * tone; }
        }
        uv.set(s.uv, i * 2); ao.set(s.ao, i);
        for (let q = 0; q < s.idx.length; q++) { idx[j + q] = s.idx[q] + i; }
        i += s.n; j += s.idx.length;
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3)); g.setAttribute("normal", new THREE.BufferAttribute(nrm, 3)); g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
    g.setAttribute("color", new THREE.BufferAttribute(col, 3)); g.setAttribute("_ao", new THREE.BufferAttribute(ao, 1, true)); g.setIndex(new THREE.BufferAttribute(idx, 1));
    g.computeBoundingSphere();
    return keep(g);
  }
  async function dress(src, geometry) { // the scanned surface in the place's light, with its relief and the corners' tint
    const relief = src.normalMap; const strength = src.normalScale ? src.normalScale.clone() : null;
    const m = keep(await lit(src, geometry));
    if (relief) { m.normalMap = keep(relief); relief.anisotropy = 4; if (strength) { m.normalScale.copy(strength); } }
    m.vertexColors = true; m.needsUpdate = true;
    return m;
  }
  // poles and rails are too thin for the realtime map's coarse cells, where their shadow falls apart into dots: seen from high up,
  // or where a cell is wider than a pole, they are left out of it
  const eye = new THREE.Vector3(); const POLE = 0.12;
  function thin(mesh) {
    mesh.onBeforeShadow = (renderer, object, camera, light) => {
      const { y } = group.worldToLocal(eye.setFromMatrixPosition(camera.matrixWorld));
      const cell = light && light.isOrthographicCamera ? (light.right - light.left) / light.zoom / 2048 / group.getWorldScale(eye).x : 0;
      mesh.geometry.setDrawRange(0, y > 30 || cell > POLE ? 0 : Infinity);
    };
    mesh.onAfterShadow = () => { mesh.geometry.setDrawRange(0, Infinity); };
  }
  for (const [name, list] of heaps) {
    const geometry = await work(() => join(list), 0);
    const mesh = new THREE.Mesh(geometry, await dress(list[0].s.material, geometry));
    mesh.name = name; mesh.castShadow = true; mesh.receiveShadow = false; mesh.matrixAutoUpdate = false;
    group.add(mesh); casts.push(mesh);
    if (name === "thing-metal") { thin(mesh); }
  }

  // laid over the ground: the soft shade round each thing, and after dark the lamps' light and their glass
  const OVER = { polygonOffset: true, polygonOffsetFactor: 0, polygonOffsetUnits: -60 }; // (no slope in it: it would climb what stands there)
  const flat = (geometry, more) => {
    const m = keep(new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false, fog: false, ...more }));
    const o = new THREE.Mesh(geometry, m); o.matrixAutoUpdate = false; group.add(o);
    return o;
  };
  const over = (name) => { // a shape whose shade is its alpha
    const s = read(name); const g = new THREE.BufferGeometry(); const col = new Float32Array(s.n * 4).fill(1);
    for (let i = 0; i < s.n; i++) { col[i * 4 + 3] = s.ao[i] / 255; }
    g.setAttribute("position", new THREE.BufferAttribute(s.pos, 3)); g.setAttribute("color", new THREE.BufferAttribute(col, 4)); g.setIndex(new THREE.BufferAttribute(s.idx, 1));
    return keep(g);
  };
  if (doc.shades) { const o = flat(await work(() => over(doc.shades), 0), { color: 0x0b0806, ...OVER }); o.name = "shades"; o.renderOrder = 1; }
  const lights = []; // [mesh, share of the lamps' radiance]
  const WARM = new THREE.Color(1, 0.71, 0.42);
  if (doc.pools) { const o = flat(await work(() => over(doc.pools), 0), { blending: THREE.AdditiveBlending, ...OVER }); o.name = "pools"; o.renderOrder = 2; lights.push([o, 0.26]); }
  if (doc.glows) {
    const list = Object.entries(doc.glows).flatMap(([kind, names]) => {
      const places = (doc.places[kind] || []).map((p) => [...p.slice(0, 5), 1]); const isFar = (p) => Math.hypot(p[0] - fe, p[1] - fn) > reach;
      return [[names[0], places.filter((p) => !isFar(p))], [names[1], places.filter(isFar)]].filter(([, at]) => at.length).map(([name, at]) => ({ s: read(name), places: at }));
    });
    const o = flat(await work(() => join(list), 0), { transparent: false, depthWrite: true }); o.name = "glass"; lights.push([o, 1.5]);
  }
  for (const [o] of lights) { o.visible = false; }

  // the birds: one small mesh, its corners moved here
  let flock = null; let clock = 0; let since = 1;
  if (doc.birds) {
    const parts = doc.birds.parts.map(read); const at = doc.birds.at;
    const geometry = join(parts.map((s) => ({ s, places: at.map((p) => [...p.slice(0, 4), 1, p[4]]) })));
    for (const k of ["position", "normal"]) { geometry.attributes[k].setUsage(THREE.DynamicDrawUsage); }
    geometry.boundingSphere.radius += 1;
    const mesh = new THREE.Mesh(geometry, await dress(parts[0].material.clone(), geometry)); mesh.name = "birds"; mesh.castShadow = true; mesh.matrixAutoUpdate = false;
    group.add(mesh); flock = { parts, at, geometry };
  }
  // a bird's neck bends where it leaves the body, the body tips on its legs
  const HIP = [0, 0.07]; const NECK = [0.066, 0.12]; const a = [0, 0, 0];
  function tip(x, y, [px, py], turn, out) { const c = Math.cos(turn); const s = Math.sin(turn); out[0] = px + (x - px) * c + (y - py) * s; out[1] = py + (y - py) * c - (x - px) * s; return out; }
  function strutting() {
    const pos = flock.geometry.attributes.position.array; const nrm = flock.geometry.attributes.normal.array; let i = 0;
    flock.parts.forEach((s, part) => {
      flock.at.forEach((p, k) => {
        const b = strut(clock, k); const turn = p[3] + b.turn / RAD; const ahead = p[3] * RAD;
        const place = [p[0] + Math.cos(ahead) * b.x, p[1] + Math.sin(ahead) * b.x, p[2], turn, 1]; const spin = [0, 0, 0, turn, 1];
        for (let q = 0; q < s.n; q++, i += 3) {
          a[2] = s.pos[q * 3 + 2]; a[0] = s.pos[q * 3]; a[1] = s.pos[q * 3 + 1];
          if (part === 1) { tip(a[0] + 0.014 * b.step, a[1], NECK, 1.25 * b.nod, a); }
          if (part < 2) { tip(a[0], a[1], HIP, 0.55 * b.nod, a); }
          turned(a[0], a[1], a[2], place, pos, i);
          a[2] = s.nrm[q * 3 + 2]; tip(s.nrm[q * 3], s.nrm[q * 3 + 1], [0, 0], part === 1 ? 1.8 * b.nod : part === 0 ? 0.55 * b.nod : 0, a);
          turned(a[0], a[1], a[2], spin, nrm, i);
        }
      });
    });
    flock.geometry.attributes.position.needsUpdate = true; flock.geometry.attributes.normal.needsUpdate = true;
  }
  function update(dt, reduced) {
    if (reduced || !flock) { return; }
    clock += Math.min(dt, 0.1); since += dt;
    if (since > 0.03) { since = 0; strutting(); }
  }
  function setHour({ night, lamp }) {
    for (const [o, share] of lights) { o.visible = night > 0.02; o.material.color.copy(WARM).multiplyScalar(lamp * share); }
  }

  return { group, casts, update, setHour, dispose() { for (const x of own) { x.dispose(); } } };
}
