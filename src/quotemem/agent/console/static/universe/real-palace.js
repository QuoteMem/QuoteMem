/* Pack metres at the boundary, local metres in the house and garden. */
import * as THREE from "./three.js";

const { min, max, abs, cos, sin, hypot } = Math;
const limit = THREE.MathUtils.clamp;
const Y = -0.45;

export function palace(d, { compact, winter, keep, arrivals, renderer }) {
  const { x, y, z, turn, half: h, north: n, south: s, gate, width, mouth, lip } = d;
  const c = cos(turn), t = sin(turn), r = width / 2;
  const root = new THREE.Group(), far = new THREE.Group(), near = new THREE.Group();
  root.name = "palace";
  root.position.set(x, y, z);
  root.rotation.y = turn;
  root.updateMatrix();
  root.add(far, near);
  near.visible = false;
  const east = (a, b) => (a - x) * c - (b - z) * t;
  const south = (a, b) => (a - x) * t + (b - z) * c;
  const pack = (u, w, v = Y) => new THREE.Vector3(x + u * c + w * t, y + v, z + w * c - u * t);
  const margin = (u, w) => max(min(h - abs(u), w - n, s - w), min(u, mouth + 1.8 - u, r - abs(w - gate)));
  const distance = (a, b, pad = 0, depth = pad) => margin(east(a, b), south(a, b)) - max(pad, depth);
  const blocks = (a, b, pad) => distance(a, b) >= -pad && south(a, b) + pad > -9.6;
  function nearestInside(a, b, pad) {
    const u = east(a, b), w = south(a, b);
    const p = pack(limit(u, pad - h, h - pad), limit(w, n + pad, s - pad));
    const q = pack(limit(u, 0, mouth - pad), limit(w, gate - r + pad, gate + r - pad));
    const best = hypot(p.x - a, p.z - b) < hypot(q.x - a, q.z - b) ? p : q;
    return { u: best.x, v: best.z, margin: distance(a, b, pad) };
  }
  const access = (a, b, e, f) => {
    const u = east((a + e) / 2, (b + f) / 2);
    return u >= h && u < mouth && min(south(a, b), south(e, f)) < gate + r && max(south(a, b), south(e, f)) > gate - r;
  };
  // Mask the ground photograph inside the retaining walls.
  function patch(mat, key, frame) {
    if (!key?.startsWith("twin-ring") && key !== "twin-photo") { return mat; }
    const old = mat.onBeforeCompile, cache = mat.customProgramCacheKey.bind(mat);
    const inv = root.matrix.clone().invert();
    mat.onBeforeCompile = (sh, renderer) => {
      old.call(mat, sh, renderer);
      sh.uniforms.estateFrame = frame;
      sh.uniforms.estateLocal = { value: inv };
      sh.fragmentShader = "uniform mat4 estateFrame, estateLocal;\n" +
        sh.fragmentShader.replace(/void\s+main\s*\(\s*\)\s*\{/, `void main() {
          vec3 pE = (estateLocal * estateFrame * vec4(vAirDir + cameraPosition,1.)).xyz;
          if ((abs(pE.x) < ${(h - 0.03).toFixed(3)} && pE.z > ${(n + 0.03).toFixed(3)} &&
            pE.z < ${(s - 0.03).toFixed(3)}) ||
            (pE.x > 0. && pE.x < ${mouth.toFixed(3)} && abs(pE.z - (${gate.toFixed(3)})) < ${r.toFixed(3)})) discard;`);
    };
    mat.customProgramCacheKey = () => cache() + "|terrace";
    return mat;
  }
  const radius = hypot(mouth, s);
  function crosses(a, b, e) {
    if (max(a.x, b.x, e.x) < x - radius || min(a.x, b.x, e.x) > x + radius ||
        max(a.z, b.z, e.z) < z - radius || min(a.z, b.z, e.z) > z + radius) { return false; }
    const u = east(a.x, a.z), v = east(b.x, b.z), k = east(e.x, e.z);
    const w = south(a.x, a.z), j = south(b.x, b.z), l = south(e.x, e.z);
    return (min(u, v, k) < h && max(u, v, k) > -h && min(w, j, l) < s && max(w, j, l) > n) ||
      (min(u, v, k) < mouth && max(u, v, k) > h && min(w, j, l) < gate + r && max(w, j, l) > gate - r);
  }
  let matrix, stone, paving, register, detail, loading, target, gone = false;
  function pave(...corners) {
    const [p,q,e,f]=corners.map(([a,v,b])=>pack(a,b,v).applyMatrix4(matrix));
    paving.add(p,q,e); paving.add(e,f,p);
  }
  function tread(u, v, w, a, b, end = v) {
    pave([u-a,v,w-b],[u-a,v,w+b],[u+a,end,w+b],[u+a,end,w-b]);
  }
  // An underside stops an upward jump. Winding it downwards keeps it out of
  // the set of ledges a descending shoe can land on.
  function soffit(u,w,a,b,v) {
    const at=(i,j)=>pack(u+i*a/2,w+j*b/2,v).applyMatrix4(matrix);
    const p=at(-1,-1),q=at(1,-1),r=at(1,1),t=at(-1,1);
    stone.add(p,q,r); stone.add(r,t,p);
  }
  function solid(u, w, hu, hw, top, angle = 0, bottom = Y - 0.1) {
    const dx = cos(angle), dz = sin(angle);
    const corner = (a, b, v) => pack(u + dx * a + dz * b, w + dx * b - dz * a, v).applyMatrix4(matrix);
    const ring = [[-hu, -hw], [-hu, hw], [hu, hw], [hu, -hw]];
    const low = ring.map(p => corner(...p, bottom)), high = ring.map(p => corner(...p, top));
    for (let i = 0; i < 4; i++) {
      const j = (i + 1) % 4;
      stone.add(low[i], low[j], high[i]); stone.add(high[i], low[j], high[j]);
    }
    stone.add(high[0], high[1], high[2]); stone.add(high[0], high[2], high[3]);
  }
  function seat({ u, v, w, yaw }) {
    const p = pack(u, w, v).applyMatrix4(matrix);
    register?.("seat", p.x, p.z, yaw + turn + Math.atan2(matrix.elements[8], matrix.elements[0]),
      0.43, 0.26, { height: p.y, y: p.y - 0.46, tier: true });
  }
  // The same square of paving can serve two rooms. Only the flight under the
  // shoes changes the reference level. A jump must never pick up the floor above.
  let centre, visitor, figures, level = 0, view = null;
  function ceiling(a,b,shoe = level) {
    if (!centre || abs(a-centre.x)>26 || abs(b-centre.z)>26) { return Infinity; }
    return centre.y + shoe + .55;
  }
  function tier(a,b,shoe) {
    const cap=ceiling(a,b,shoe);
    if (!detail || cap===Infinity) return null;
    const p=localPoint({x:a,z:b});
    if(abs(p.x)>22.5 || p.z< -8.5 || p.z>9.6) return null;
    const high=paving.top(a,b,cap);
    return { y:high, shoe:limit(high-centre.y,0,6), narrow:p.x>5.5 && p.x<14.4 && p.z< -1.35 };
  }
  function follow(a,b) {
    const cap = ceiling(a,b);
    if (!detail || cap === Infinity) { level = 0; return; }
    const high = paving.top(a,b,cap);
    level = limit(high-centre.y,0,6);
  }
  function survey(floors, walls, transform, camera, plan) {
    matrix = transform;
    centre = pack(0,0,0).applyMatrix4(matrix);
    stone = walls; paving = floors;
    tread(0, Y, (s + n) / 2, h, (s - n) / 2);
    const a = pack(h, gate - r).applyMatrix4(matrix), b = pack(h, gate + r).applyMatrix4(matrix);
    const e = pack(mouth, gate - r, lip[0] - y).applyMatrix4(matrix);
    const f = pack(mouth, gate + r, lip[1] - y).applyMatrix4(matrix);
    floors.add(a, b, e); floors.add(e, b, f);
    for (const g of [camera, plan]) {
      if (!g) { continue; }
      for (let j = max(0, Math.floor((z - radius - g.z0) / g.cell)); j < g.nz; j++) {
        const b = g.z0 + (j + 0.5) * g.cell;
        if (b > z + radius) { break; }
        for (let i = max(0, Math.floor((x - radius - g.x0) / g.cell)); i < g.nx; i++) {
          const a = g.x0 + (i + 0.5) * g.cell;
          if (a > x + radius) { break; }
          if (distance(a, b) < 0) { continue; }
          const k = i + j * g.nx;
          g.floor[k] = y + Y;
          const u = abs(east(a,b)), w = south(a,b);
          const bow = u<6.6 && w>-1.8, dist = hypot(u,w-3.55);
          const crown = dist<1.1?20:11.6+5.25*Math.sqrt(max(0,1-(dist/5.32)**2));
          g.top[k] = y + (u<22 && w>=-8 && w<(bow?9.4:8) ? bow?crown:13.6 : Y);
        }
      }
    }
  }
  function attach(group) {
    group.add(root);
    // A single mesh at map and cable-car distances.
    const vertices = [], colors = [], paint = new THREE.Color();
    const tile = winter ? 0xb5bfce : 0x44495c, cream = 0xead8bc;
    function face(color, a, b, e, f) {
      paint.set(color);
      for (const p of (f ? [a,b,e,a,e,f] : [a,b,e])) {
        vertices.push(...p);
        colors.push(paint.r, paint.g, paint.b);
      }
    }
    const rect = (u,v,w,a,b) => [[u-a,v,w-b],[u-a,v,w+b],[u+a,v,w+b],[u+a,v,w-b]];
    function mass(color, low, high) {
      for (let i = 0; i < 4; i++) {
        const j = (i + 1) % 4;
        face(color, low[i], low[j], high[j], high[i]);
      }
    }
    const ground = rect(0,Y,(s+n)/2,h,(s-n)/2);
    mass(0xb5a58d,rect(0,Y-7,(s+n)/2,h,(s-n)/2),ground);
    face(winter ? 0xd8dce5 : 0xc9bca4,...ground);
    face(0xc9bca4,[h,Y,gate-r],[h,Y,gate+r],[mouth,lip[1]-y,gate+r],[mouth,lip[0]-y,gate-r]);
    for (const i of [-1,1]) {
      for (const j of [-1,1]) {
        face(winter ? 0xb3bdb6 : 0x688151,...rect(i*10.6,-.39,40+j*14.1,8,11.7));
      }
      const top = rect(i*23,2.8,39,1.2,28);
      mass(0x405939,rect(i*23,Y,39,1.2,28),top);
      face(winter ? 0xbfc8c5 : 0x517040,...top);
      for (let j = -5; j <= 5; j++) {
        const u = j*3.8, w = i > 0 && abs(j) < 2 ? 9.44 : i*8.04;
        face(0x7f8891,[u-.68,0,w],[u+.68,0,w],[u+.68,4,w],[u-.68,4,w]);
      }
    }
    const rim = a => [5*cos(a),.25,40+5*sin(a)];
    for (let i = 0; i < 16; i++) { face(0x80a5b2,[0,.25,40],rim((i+1)*Math.PI/8),rim(i*Math.PI/8)); }
    const upper = rect(0,10.5,3.8,6.6,5.6);
    mass(cream,rect(0,Y,3.8,6.6,5.6),upper);
    face(winter?0xe9ecf6:cream,...upper);
    const crown=[[10.5,5.36],[11.7,5.36],[14.6,4.51],[16.41,2.36],[16.86,1.08],[18.52,.93],[19.75,0]];
    for(let j=1;j<crown.length;j++) {
      const ring=(n,i)=>[crown[n][1]*sin(i*Math.PI/8),crown[n][0],3.55+crown[n][1]*cos(i*Math.PI/8)];
      for(let i=0;i<16;i++) {
        const color=j===1||j===5?cream:j===6?0xb49851:winter&&j>2?tile:0x62768d;
        const a=j>1 && j<5 && i%2===0?i+.067:i;
        face(color,ring(j-1,a),ring(j-1,i+1),ring(j,i+1),ring(j,a));
        if(a>i) face(0xc4ae75,ring(j-1,i),ring(j-1,a),ring(j,a),ring(j,i));
      }
    }
    for(const [u,w,a,b] of [[-14,0,8,8],[14,0,8,8],[0,-4.84,15,3.16]]) {
      const eave=rect(u,10.4,w,a,b), hip=rect(u,12.53,w,a-1.25,b-1.25), top=rect(u,13.4,w,a-3,b-3);
      mass(cream,rect(u,Y,w,a,b),eave);
      mass(0x42485a,eave,hip); mass(tile,hip,top); face(tile,...top);
    }
    for(let i=-5;i<=5;i++) {
      for(const m of [-1,1]) {
        const u=i*3.8,w=m<0?-8.04:abs(i)>1?8.04:9.44;
        face(0x7f8891,[u-.68,6,w],[u+.68,6,w],[u+.68,9,w],[u-.68,9,w]);
      }
    }
    const geo = keep(new THREE.BufferGeometry());
    geo.setAttribute("position",new THREE.Float32BufferAttribute(vertices,3));
    geo.setAttribute("color",new THREE.Float32BufferAttribute(colors,3));
    geo.computeVertexNormals();
    far.add(new THREE.Mesh(geo,keep(new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide }))));
    root.updateMatrixWorld(true);
  }
  async function build() {
    const [house, garden, { PALACE_PLAN: plan, roomAt }, m, b, art] = await Promise.all([
      import("./real-palace-house.js"), import("./real-palace-garden.js"), import("./real-palace-plan.js"),
      import("./real-palace-mood.js"), import("./real-palace-rooms.js"), import("./real-palace-fresco.js"),
    ]);
    if (gone) { return; }
    arrivals=arrivals.paced?.() || arrivals;
    const options = { compact, winter, keep, work: arrivals.work, bring: arrivals.bring };
    const ctx = { ...options, d, batches: [], plan, pave, soffit, solid, tread, seat, near };
    ctx.light = house.daylight({ ...ctx, renderer });
    const [shell, grounds] = await Promise.all([
      arrivals.work(() => house.exterior(ctx)), garden.garden(ctx),
    ]);
    if (gone) { return; }
    // Start shader compilation while the room mesh and pictures are travelling.
    const shaders = target && arrivals.compile([near], target);
    const mood = ctx.mood = m.createMood(plan, options);
    const rooms = b.createRooms(plan, { mood, ...options, staged: true });
    const inside = new THREE.Group();
    near.add(inside);
    inside.add(mood.group, rooms.group);
    const lower=rooms.group.getObjectByName("salon"), upper=rooms.group.getObjectByName("gallery-up");
    mood.room("gallery-up").hall=upper;
    const heaven = art.dome({...options,mood},plan.dome).then(async dome=>{
      if(gone) return;
      inside.add(dome);
      await arrivals.bring(dome);
      shell.dome=dome;
    });
    await shaders;
    if (gone) { mood.dispose?.(); rooms.dispose?.(); return; }
    detail = { batches: ctx.batches, light: ctx.light, shell, grounds, mood, rooms, inside, lower, upperHall:upper, plan, roomAt };
    await Promise.all([heaven,rooms.ready, mood.ready, arrivals.bring(mood.group)]);
    if (gone) { return; }
    install(rooms);
    await mood.prepare(arrivals.compile, target ?? null);
  }
  // Keep the gallery and suites off the critical path to the front door.
  // The two deliveries share one set of pictures, furniture meshes and lights.
  async function upstairs() {
    const {rooms,mood}=detail;
    const {solids,seats,screens}=rooms;
    const first=solids.length, chair=seats.length, screen=screens.length;
    await rooms.upstairs();
    if (gone) return;
    install({solids:solids.slice(first),seats:seats.slice(chair),screens:screens.slice(screen)});
    await mood.prepare(arrivals.compile,target ?? null);
  }
  function install(rooms) {
    for (const o of rooms.solids || []) {
      const v = o.v || 0;
      solid(o.u,o.w,o.hu,o.hw,v+o.top,o.turn,v);
    }
    for (const o of rooms.seats || []) { seat(o); }
    for (const { u, v=0, w, hu, hv, hw } of rooms.screens || []) {
      detail.shell.screen(u,w,2*hu,2*hw,v,v+2*hv);
    }
  }
  const dir = new THREE.Vector3();
  let active = null, roofed = false, pause = 0;
  const well = new THREE.Box3(new THREE.Vector3(-4,5.5,-.45),new THREE.Vector3(4,6.12,7.55));
  const frustum = new THREE.Frustum(), clip = new THREE.Matrix4();
  function live(dt, reduced, eye, walker, light, camera) {
    if (!eye || !matrix) { return; }
    const u = east(eye.x, eye.z), w = south(eye.x, eye.z);
    let v = eye.y - y;
    const range = hypot(u, v, w);
    if (!loading && range < 130 && (pause -= dt) <= 0) {
      // Files that did not arrive are asked for again while nothing stands there yet.
      // Assembly changes the visible scene even when the walker stops. Keep
      // the active cadence until the new surfaces are ready.
      const view = !reduced && camera?.userData;
      if (view) view.assembling = true;
      loading = build().catch(error => {
        console.warn("The palace", error);
        if (!near.children.length) { loading = null; pause = 15; }
      }).finally(()=>{ if (view) delete view.assembling; });
    }
    if (!detail) { return; }
    near.visible = range < 145;
    far.visible = !near.visible;
    const { plan, roomAt, mood, rooms, shell, grounds, inside } = detail;
    const a = walker ? east(walker.x, walker.z) : u, b = walker ? south(walker.x, walker.z) : w;
    const p = walker ? roomAt(plan, a, b, level) : null;
    // A steep look at the ceiling takes the eye down to the floorboards, a little under them
    // on sloping ground. It stays in the walker's storey, or every room would be hidden.
    if (p) { v = max(v, p.v0); }
    if (active && !p) { mood?.reset(); }
    active = p?.id;
    roofed = !!walker && level < 10 && abs(a) < 22 && b > -8 && b < (abs(a) < 6.6 ? 9.4 : 8);
    if (!near.visible) { return; }
    const room = v < 10 && v > -1 ? roomAt(plan, u, w, v)?.id ?? null : null;
    const viewer = { u, v, w, room };
    const az = light.azimuth * Math.PI / 180 + turn, el = light.elevation * Math.PI / 180;
    dir.set(sin(az) * cos(el), sin(el), -cos(az) * cos(el));
    const sun = { direction: dir, color: light.color, intensity: light.intensity, elevation: light.elevation };
    if (camera) {
      clip.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse).multiply(root.matrixWorld);
      frustum.setFromProjectionMatrix(clip);
    }
    const state = { viewer, sun, lamp: light.night, reduced, frustum: camera && frustum };
    inside.visible = !!active || hypot(max(0, abs(u) - 22), max(0, abs(w) - 9.4), v) < 45;
    detail.light.update(dt, state);
    for (const batch of detail.batches) batch(state);
    grounds.step(dt, state);
    if (inside.visible) rooms.step(dt,state);
    shell.step(dt,state,inside.visible,rooms.group.children,detail.upper);
    const {lower,upperHall:upper}=detail;
    const over = upper.visible, under = lower.visible;
    if(camera && compact && room && !under && !over) shell.gallery.visible=false;
    if((under || over) && (!camera || frustum.intersectsBox(well))) lower.visible=upper.visible=true;
    if(shell.dome) shell.dome.visible=upper.visible || (v>9.9 && !room);
    if (inside.visible) {
      mood?.step(dt, { ...state, visitor, viewer: walker ? { u: a, v: level, w: b, room: active ?? null } : viewer });
      const close = level>.5 || (room && v>6) || active==="stairs" || (walker && hypot(a-8,b+4.7)<9);
      if (!detail.upper && (close || (!compact && range<36))) {
        detail.upper = loading = loading.then(() => !gone && upstairs()).catch(error => {
          console.warn("The upper floor",error);
        });
      }
      if (!detail.fitting && figures && (close || (!compact && range<22))) {
        detail.fitting = import("./real-palace-gowns.js").then(async ({createGowns}) => {
          if (gone) return;
          const gowns = createGowns(plan, {compact, winter, keep, mood, figures, work:arrivals.work, bring:arrivals.bring,
            // the whole gown, from its headdress to the train
            tried(){ view = {kind:"user", far:3.6, raise:.16}; }});
          inside.add(gowns.group);
          const [samples] = await Promise.all([gowns.ready,detail.upper]);
          if (gone) return;
          const glass = mood.room("wardrobe");
          if (glass.capture && samples) {
            await arrivals.compile([...samples,gowns.group,visitor].filter(Boolean),glass.cube,0,glass.capture);
          }
          if (gone) return;
          // The driver finishes linking on first draw. Send the zero-area swatches
          // through the same pass while the upstairs rooms are still arriving.
          const warm = i => {
            const o = samples?.[i];
            if (!o || gone) return;
            o.frustumCulled = false;
            o.onAfterRender = () => queueMicrotask(() => { o.removeFromParent(); warm(i+1); });
            inside.add(o);
          };
          warm(0);
          install(gowns);
          detail.gowns = gowns;
        }).catch(() => { detail.fitting = null; });
      }
      detail.gowns?.step(dt,state);
      detail.fit = active === "wardrobe" && detail.gowns?.action(a,level,b,figures?.person);
      if (!detail.instrument && walker && hypot(a,b,level)<24 && level<4) {
        detail.instrument = import("./real-palace-keys.js").then(({createKeys}) => arrivals.work(() => {
          if (gone) return;
          return createKeys(plan,{work:arrivals.work, mood, keep});
        })).then(async keys => {
          if (!keys || gone) return;
          // Let the driver finish linking on the approach, before the first
          // turn towards the instrument. Normal culling resumes on first draw.
          keys.group.traverse(o => {
            if (!o.isMesh || !o.frustumCulled) return;
            const after = o.onAfterRender;
            o.frustumCulled = false;
            o.onAfterRender = function(...args) {
              this.frustumCulled = true;
              this.onAfterRender = after;
              after.apply(this,args);
            };
          });
          inside.add(keys.group);
          await arrivals.bring(keys.group);
          if (!gone) detail.keys=keys;
        }).catch(() => { detail.instrument = null; });
      }
      detail.keys?.step(dt,state);
      detail.play = walker && detail.keys?.action(a,level,b);
    }
  }
  function action() {
    if (active === "wardrobe" && detail?.fit) return detail.fit;
    if (active && detail?.play) return detail.play;
    const { mood, plan } = detail || {};
    if (mood?.label && active && plan.openings.some(o => o.room === active && o.curtain)) {
      return { kind: mood.label(active), use: () => mood.toggle(active) };
    }
    return null;
  }

  // Guide along the road in stretches. A straight-line search across the valley would
  // exhaust its budget long before finding the switchbacks.
  const localFrame = new THREE.Matrix4();
  const localPoint = p => new THREE.Vector3(p.x, 0, p.z).applyMatrix4(localFrame);
  const cityPoint = (u,w) => pack(u,w).applyMatrix4(matrix);
  // Separate searches at the two doglegs. Otherwise the short route to the door
  // on a plan would run straight off the top gallery, over the stair rail.
  function descent(p) {
    if (level<.08) return null;
    if (level>5.94 && p.z>0 && abs(p.x)<6.15) return cityPoint(0,-4.72);
    if (level>5.94 && (p.x<6.15 || p.z>-5.65)) return cityPoint(7,-6.61);
    if (level>3.05 && p.x<12.25) return cityPoint(13.36,-6.6);
    if (level>3.05 || p.z< -3.74) return cityPoint(13.36,-2.8);
    return cityPoint(7,-2.79);
  }
  function toCourt(p) {
    if (level>.08) return descent(p);
    // Keep the destination on the gravel, on the walker's own side of the water.
    const side = p.x < 0 ? -1 : 1;
    if (p.z > 49) { return cityPoint(6.3*side,40); }
    if (p.z > 23) { return cityPoint(0,12.4); }
    return null;
  }
  function outward(player, goal) {
    if (!register) { return null; }
    const p = localPoint(player);
    if (margin(p.x,p.z) < 0) { return null; }
    if (level>.08 && !goal.tier) return descent(p);
    const q = localPoint(goal);
    if (margin(q.x,q.z) >= 0) { return null; }
    if (p.z > 23) { return toCourt(p); }
    if (p.z > -3) { return cityPoint(0,-11.5); }
    if (p.x < h-5) { return cityPoint(h+3,gate); }
    if (p.x < mouth-4) { return cityPoint(mouth+1,gate); }
    return null;
  }
  function registerCity(add, goals, ways) {
    localFrame.multiplyMatrices(matrix,root.matrix).invert();
    register = add;
    const door = pack(0, -9.6).applyMatrix4(matrix);
    const road = ways?.list.find(o => o.id === d.way);
    const closest = (list, p) => {
      let best = Infinity, at = 0;
      for (let i = 0; i < list.length; i++) {
        const dist = (list[i].x - p.x) ** 2 + (list[i].z - p.z) ** 2;
        if (dist < best) { best = dist; at = i; }
      }
      return at;
    };
    const line = road?.nodes.map(o => new THREE.Vector3(o.x, o.y, o.z).applyMatrix4(matrix));
    const join = line && closest(line, pack(mouth, gate).applyMatrix4(matrix));
    function via(player) {
      const p = localPoint(player);
      if (margin(p.x,p.z) >= 0) { return toCourt(p); }
      if (!line) { return null; }
      const at = closest(line, player), step = Math.sign(join - at);
      if (abs(join - at) < 9) { return null; }
      const lead = hypot(line[at].x - player.x, line[at].z - player.z) > 18 ? 0 : 9;
      return line[at + step * lead];
    }
    add("palace", door.x, door.z, 0, 0.15, 0.15, { guideOnly: true, via });
    goals.push("palace");
  }

  function chart(shapes) {
    function layer(tone, ...rings) {
      shapes.push({ tone, solid: false, rings: rings.map(ring => ring.flatMap(([u, w]) => {
        const p = pack(u, w);
        return [p.x, p.z];
      })) });
    }
    const rect = (a, b, e, f) => [[a,b], [e,b], [e,f], [a,f]];
    const disk = (w, radius) => Array.from({ length: 32 }, (_, i) =>
      [radius * cos(i * Math.PI / 16), w + radius * sin(i * Math.PI / 16)]);
    layer("plaza", rect(-h, n, h, s), rect(h, gate - r, mouth, gate + r));
    layer("lawn", disk(-17, 3.4), ...[-1, 1].flatMap(i =>
      [rect(i * 2, 14, i * 19, 38), rect(i * 2, 42, i * 19, 66)]));
    layer("plaza", disk(40, 9));
    layer("water", disk(40, 5));
    layer("hall", [[-22,-8],[22,-8],[22,8],[6.6,8],[6.6,9.4],[-6.6,9.4],[-6.6,8],[-22,8]]);
    layer("plaza",disk(3.55,5.25));
    layer("hall",disk(3.55,3.9));
    layer("hall",rect(6.4,-7.2,14,-5.8),rect(6.4,-3.6,14,-2.2));
  }

  const aim = new THREE.Vector3(), ray = new THREE.Vector3(), inv = new THREE.Matrix4();
  const viewRay = new THREE.Ray(aim, ray), hit = new THREE.Vector3(), stack = [];
  // The view may just graze a newel or the top of a step. Draw the arm
  // in gradually as it approaches a corner, in elevation as well as plan.
  function glance(box,range) {
    const a=box.min,b=box.max;
    const t=Math.min(range,6);
    const x=aim.x+ray.x*t, y=aim.y+ray.y*t, z=aim.z+ray.z*t;
    if (min(aim.x,x)>b.x+1 || max(aim.x,x)<a.x-1 || min(aim.z,z)>b.z+1 || max(aim.z,z)<a.z-1 ||
        min(aim.y,y)>b.y+1 || max(aim.y,y)<a.y-1) return range;
    for(let i=.28;i<min(range,6);i+=.23) {
      const u=aim.x+i*ray.x, v=aim.y+i*ray.y, w=aim.z+i*ray.z;
      const gap=max(a.x-u,u-b.x,a.y-v,v-b.y,a.z-w,w-b.z,0);
      range=min(range,i+4.3*gap);
    }
    return range;
  }
  // Test both ways through a doorway. Pinning the eye to the room rectangle at
  // the threshold would push it straight overhead and lose the walking direction.
  function sight(target, offset) {
    if (!detail || !near.visible) { return 1; }
    inv.copy(root.matrixWorld).invert();
    aim.copy(target).applyMatrix4(inv);
    ray.copy(target).add(offset).applyMatrix4(inv).sub(aim);
    const length = ray.length();
    if (!length || abs(aim.x) > 22.3 + length || abs(aim.z) > 9.7 + length) { return 1; }
    ray.divideScalar(length);
    let range = length;
    // The eye may cross the well in either direction. Clip to the annulus
    // and to the ellipsoid above it, preserving the line through the lantern.
    const {w,v,radius,rise,well,eye} = detail.plan.dome;
    const at = t => hypot(aim.x+t*ray.x,aim.z-w+t*ray.z);
    if(ray.y) {
      for(const y of [5.5,6.13,10.35,11.6,18.46]) {
        const t=(y-aim.y)/ray.y;
        if(t<0 || t>=range || abs(aim.x+t*ray.x)>6.3 || abs(aim.z+t*ray.z-w)>5.55) continue;
        if(y>18 || at(t)>(y<7?well-.12:radius-.1)) range=t;
      }
    }
    if(aim.y+max(0,ray.y*range)>10.32) {
      // Stop a grazing arm at the drum or the inner reveal of the lantern.
      const aa=ray.x**2+ray.z**2, bb=aim.x*ray.x+(aim.z-w)*ray.z;
      const cc=aim.x**2+(aim.z-w)**2;
      for(const [r,lo,hi] of [[radius-.12,10.34,v],[eye-.12,16.08,18.53]]) {
        const det=bb*bb-aa*(cc-r*r);
        if(det<0 || aa===0) continue;
        const t=(Math.sqrt(det)-bb)/aa, y=aim.y+ray.y*t;
        if(t>=0 && y>=lo && y<=hi) range=min(range,t);
      }
    }
    if(aim.y+max(0,ray.y*range)>v) {
      const axis=new THREE.Vector3(radius-.12,rise-.12,radius-.12);
      const origin=aim.clone().sub(new THREE.Vector3(0,v,w)).divide(axis);
      const delta=ray.clone().divide(axis);
      const a=delta.lengthSq(), b=origin.dot(delta), c=origin.lengthSq()-1;
      const d=b*b-a*c;
      if(d>=0) for(const t of [(-b-Math.sqrt(d))/a,(-b+Math.sqrt(d))/a]) {
        if(t>0 && t<range && aim.y+ray.y*t>v && at(t)>eye-.12) range=t;
      }
    }
    stack.push(detail.shell.index);
    while (stack.length) {
      const cell=stack.pop();
      if (!cell.near.containsPoint(aim) && (!viewRay.intersectBox(cell.near,hit) ||
          aim.distanceToSquared(hit)>range*range)) { continue; }
      if (!cell.boxes) { stack.push(cell.left,cell.right); continue; }
      for (const box of cell.boxes) {
        if (viewRay.intersectBox(box, hit)) { range = min(range, aim.distanceTo(hit)); }
        if (range>.28 && length<9) range=glance(box,range);
      }
    }
    return range / length;
  }

  // A saved walk may resume before the shell exists. Wait for the house in the court.
  function landing(p) {
    if ((detail && level < .1) || !matrix) { return null; }
    const q = new THREE.Vector3(p.x, 0, p.z).applyMatrix4(inv.copy(matrix).invert());
    if (abs(east(q.x,q.z)) > 22 || abs(south(q.x,q.z)) > 9.5) { return null; }
    level=0;
    return pack(0,-11.5).applyMatrix4(matrix);
  }
  // Snow is swept off the gravel and never falls indoors. It stays on the lawns and the drive.
  function swept(a, b) {
    const u = abs(east(a, b)), w = south(a, b), way = abs(w - 40);
    const lawn = u > 2 && u < 19 && way > 2 && way < 26 && hypot(u, way) > 9;
    return u < h && w > n && w < s && !lawn;
  }
  function enclosure(a, b, e) {
    const u = east(a, e), w = south(a, e);
    const roof = 11.6+4.7*Math.sqrt(max(0,1-(hypot(u,w-3.55)/5)**2));
    return limit(min(22 - abs(u), w + 8, (abs(u) < 6.6 ? 9.4 : 8) - w, y + (abs(u) < 6.1 && w > -1.8 ? roof : 10.4) - b), 0, 1);
  }
  return {
    approach(a,b) { return distance(a,b) >= 0 || (abs(south(a,b)-gate) < r+2 && abs(east(a,b)-mouth)<4.5); },
    d, pack, root, patch, distance, blocks, nearestInside, access, survey, crosses, attach, live, enclosure, swept,
    ceiling, follow, tier, get level() { return level; },
    register: registerCity, chart, action, sight, landing, outward,
    // After the walk the traffic still follows the camera target, sometimes in this very room.
    get roofed() { return roofed; },
    get beside() { return active && detail?.fit?.beside; },
    reflect(body, wardrobe) { visitor = body; figures = wardrobe; },
    takeView() { const next = view; view = null; return next; },
    leave() { visitor = view = null; level = 0; active = null; roofed = false; detail?.keys?.leave(); detail?.mood?.reset(); },
    set target(value) { target = value; },
    get ready() { return loading; },
    dispose() { gone = true; detail?.mood?.dispose?.(); detail?.rooms?.dispose?.(); },
  };
}
