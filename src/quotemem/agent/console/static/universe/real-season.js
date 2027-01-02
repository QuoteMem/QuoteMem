/* A temporary installation in the site's metres. No pack changes. */
import * as THREE from "./three.js";
import { dressFir } from "./real-fir.js";
import { SNOW } from "./real-budget.js";
import { CELL } from "./real-map.js";
import { gridAdd, gridAt } from "./real-twin.js";
import { DESIGNS, PARTS } from "./real-cars.js";
import { BIKE } from "./real-bikes.js";
import { createTracks } from "./real-tracks.js";

const { sin, cos, PI, hypot, floor, max, min } = Math;
const TAU = 2 * PI;
const HEIGHT = 17.75;
const PITCH = 8.1 * PI / 180;
const RADIUS = 4.65;
const PACE = 1.35; // m/s, a walker's
const eveningAt = lit => 1 - THREE.MathUtils.smoothstep(lit.elevation, -2, 10);

// The people occupy the middle. Keep the star below the top and the base above
// their names. Search either shoulder of the opening view, nearest first.
export function reserveFir({ plan, camera, group, grown, paving, stonework, plazaR,
  aspect, fov, pitch = 11 * PI / 180, distance = 12, aim = 1.32 }) {
  const { cell, nx, nz, kinds, x0, z0 } = plan;
  const half = Math.tan(fov * PI / 360);
  const eye = aim + distance * sin(pitch);
  const rise = Math.tan(Math.atan(half * 0.86) - pitch);
  const gap = distance * cos(pitch);
  const start = max(plazaR + RADIUS + 1, (HEIGHT - eye) / rise - gap);
  const c = cos(group.rotation.y), s = sin(group.rotation.y);
  const pad = Math.ceil((RADIUS + 0.6) / cell);
  const index = (v, a) => floor((v - a) / cell);
  function available(x, z) {
    const dx = x - group.position.x, dz = z - group.position.z;
    const u = dx * c - dz * s, v = dx * s + dz * c;
    const i = index(u, x0), j = index(v, z0);
    if (i < pad || j < pad || i + pad >= nx || j + pad >= nz) { return; }
    for (let b = -pad; b <= pad; b++) {
      for (let a = -pad; a <= pad; a++) {
        if (kinds[(b + j) * nx + a + i] !== CELL.PAVED) { return; }
      }
    }
    if (grown.some(t => hypot(t.e - u, t.n + v) < t.radius + RADIUS + 1)) { return; }
    const y = paving.top(x, z);
    if (!Number.isFinite(y) || stonework.hits(x, z, y, RADIUS + 0.6, null, null, 0.03, HEIGHT)
        || stonework.inside(x, z, y, true)) { return; }
    for (let k = 0; k < 8; k++) {
      const a = k * PI / 4;
      if (!(Math.abs(paving.top(x + RADIUS * cos(a), z + RADIUS * sin(a)) - y) < 0.18)) {
        return;
      }
    }
    return { x, y, z, u, v, r: RADIUS };
  }
  for (let d = start; d <= start + HEIGHT * 2; d += 1) {
    for (const fraction of [0.32, 0.39, 0.25, 0.46, 0.53, 0.6, -0.32, -0.25, -0.45]) {
      const spot = available((d + gap) * min(aspect, 2) * half * fraction, -d);
      if (!spot) { continue; }
      const { x, y, z, u, v, r } = spot;
      // The close camera sweeps the branches too, even above head height.
      function section(bottom, top, radius, open) {
        const hull = new THREE.CylinderGeometry(radius, r, top-bottom, 32, 1, open);
        const solid = new THREE.Mesh(hull, null);
        solid.position.set(x, y + (bottom+top)/2, z);
        stonework.mesh(solid, { base: y });
        hull.dispose();
      }
      section(-0.25, 3.75, r, false);
      section(3.75, HEIGHT, 0.65, true);
      const h = y + HEIGHT - group.position.y;
      gridAdd(camera, "top", u-r, h, v-r, u+r, h, v-r, u-r, h, v+r);
      for (let j = -pad; j <= pad; j++) {
        for (let i = -pad; i <= pad; i++) {
          if (hypot(i, j) * cell <= r) {
            kinds[(index(v, z0) + j) * nx + index(u, x0) + i] = CELL.BUILT;
          }
        }
      }
      return spot;
    }
  }
}

function frost(sh, uniform) {
  const physical = "#include <lights_physical_fragment>";
  const output = "#include <tonemapping_fragment>";
  const pbr = sh.fragmentShader.includes(physical);
  const mark = pbr ? physical : output;
  if (!sh.fragmentShader.includes(mark)) { return; }
  Object.assign(sh.uniforms, uniform);
  let normal = pbr ? "dot(normal, viewMatrix[1].xyz)"
    : "normalize(cross(dFdx(vAirDir),dFdy(vAirDir))).y";
  if (sh.fragmentShader.includes("varying float vHigh;")) {
    normal = "vHigh * 1.04 + 0.15";
  } else if (sh.fragmentShader.includes("varying vec3 vN;")) {
    normal = "n.y * 0.88 + 0.25";
  }
  sh.fragmentShader = `
    #define QM_CHRISTMAS
    #define QM_CHROME ${PARTS.indexOf("chrome")}
    uniform sampler2D uDrift, uStreet;
    uniform vec4 uBounds;
    uniform float uMetre, uEvening, uSnowLight;
    uniform vec2 uFir;
  ` + sh.fragmentShader.replace(mark, `
    {
      vec3 p = (vAirDir + cameraPosition) / uMetre;
      float slope = ${normal};
      #ifdef QM_DETAIL
        // Use the paving grain. The ground has only one free sampler.
        float drift = 0.5;
        float dust = clamp(0.5+qmGrit.x*1.7,0.0,1.0);
      #else
        vec2 st = p.xz + p.y * vec2(0.32,0.63);
        float drift = texture2D(uDrift, st * 0.004).r;
        float dust = texture2D(uDrift, st * 0.071).r;
      #endif
      float layer = smoothstep(0.35,0.88,slope + 0.24*(drift-0.5) + 0.18*(dust-0.5));
      #ifdef QM_DETAIL
        vec2 street = texture2D(uStreet,(vQmFrame-uBounds.xy)*uBounds.zw).rg;
        float tread = (0.3+0.7*qmLoose)*(1.0-smoothstep(0.02,0.31,dust));
        layer = smoothstep(0.1,0.63,slope)*(1.0-0.12*tread)*(1.0-0.91*street.r);
      #endif
      #ifdef QM_WAY_WEAR
        layer *= 1.0 - 0.88 * vWayWear;
      #endif
      #ifdef QM_PAINTS
        // Whoever drives has wiped the windows. The snow stays on the panels and the bumpers.
        bool outside = qp < 2 || (qp == QM_CHROME && abs(vFrom.x) > 1.4);
        layer *= gl_FrontFacing && (vWho < 0.0 || outside) ? 0.94 : 0.0;
      #endif
      vec3 snow = mix(vec3(0.65,0.77,0.87),vec3(0.61,0.73,0.92),uEvening);
      snow *= 0.86 + 0.18*dust + 0.12*drift;
      ${pbr ? `
      diffuseColor.rgb = mix(diffuseColor.rgb, snow, layer);
      totalEmissiveRadiance += snow*layer*(0.09+0.19*uEvening);
      metalnessFactor *= 1.0 - layer;
      roughnessFactor = mix(roughnessFactor, 0.94, layer);
      #ifdef QM_DETAIL
        vec2 delta = p.xz-uFir;
        float radius = dot(delta,delta);
        diffuseColor.rgb *= 0.42 + 0.58*smoothstep(13.0,32.0,radius);
        float glow = 1.24*exp(-radius*0.012)*smoothstep(9.0,21.0,radius);
        totalEmissiveRadiance += vec3(1.0,0.48,0.14)*uEvening*(glow+0.89*street.g);
      #endif` : `
      gl_FragColor.rgb = mix(gl_FragColor.rgb, snow*uSnowLight*0.85, layer*0.93);`}
    }
    ${mark}`);
}

function overcast(dome) {
  dome.material.onBeforeCompile = sh => {
    sh.fragmentShader = sh.fragmentShader.replace("#include <tonemapping_fragment>", `
      float cover = 0.52 + cloud * 0.18 + 0.08 * billow(d.xz*4.0);
      vec3 cloudLight = mix(vec3(0.86,0.9,0.97),vec3(0.46,0.53,0.62),
        smoothstep(0.0,0.52,e));
      vec3 grey = cloudLight * mix(uEveGain*0.9,uGain*0.51,uWeight);
      vec3 dusk = mix(vec3(0.77,0.43,0.35),vec3(0.12,0.21,0.45),
        smoothstep(-0.04,0.27,e+0.06*heap));
      grey = mix(grey,dusk*uEveGain,(1.0-uWeight)*(1.0-uNight)*0.86);
      grey *= 1.0 + (cover-0.64)*1.6*uWeight;
      gl_FragColor.rgb = mix(gl_FragColor.rgb, grey, mix(cover,0.97,uWeight));
      #include <tonemapping_fragment>`);
  };
}

// The falling field is fixed in site space. Wrap each axis outside the
// visible sphere so that walking or turning never drags the flakes along.
function flurry(keep, uniform, rand) {
  const geo = keep(new THREE.BufferGeometry());
  const data = new Float32Array(SNOW.high * 3);
  for (let k = 0; k < data.length; k++) { data[k] = rand(); }
  geo.setAttribute("position", new THREE.BufferAttribute(data, 3));
  const mat = keep(new THREE.ShaderMaterial({
    uniforms: uniform, transparent: true, depthWrite: false,
    vertexShader: `
      uniform float uSeconds, uPixels, uMetre;
      uniform vec3 uEye;
      uniform vec3 uCars[24];
      uniform int uCount;
      varying float opacity;
      void main() {
        float seed = position.x*78.5;
        float mass = fract(seed*1.23);
        float span = mass < 0.035 ? 11.0 : (mass < 0.43 ? 27.0 : 68.0);
        float t = uSeconds;
        vec3 q = position*span;
        q += vec3(0.48*t + 1.16*sin(t*0.37) + 0.3*sin(seed + t),
          -t*(0.74 + 0.52*mass), 0.24*t + 0.36*sin(t*0.65+seed));
        vec3 ray = mod(q - uEye + span*0.5, span) - span*0.5;
        vec3 p = ray + uEye;
        float dist = length(ray);
        opacity = smoothstep(0.72,2.4,dist)*(1.0-smoothstep(0.32,0.5,dist/span));
        for (int i=0;i<uCount;i++) {
          vec3 delta = p-uCars[i];
          if (abs(delta.y-0.9)<1.05 && dot(delta.xz,delta.xz)<3.3) opacity=0.0;
        }
        vec4 eye = modelViewMatrix * vec4(p,1.0);
        gl_Position = projectionMatrix * eye;
        float focus = 1.0-smoothstep(1.2,5.5,dist);
        float size = (0.027+0.026*mass+0.014*focus)*uPixels/max(1.3,-eye.z/uMetre);
        float spread = fract(position.z*161.8);
        gl_PointSize = clamp(size*(0.88+0.68*spread),2.6,28.0);
        opacity *= (0.72+0.27*fract(position.y*197.5)-0.43*focus)*min(1.0,size*0.7);
        vec2 screen = gl_Position.xy/max(0.01,gl_Position.w);
        float centre = 1.0-smoothstep(0.21,0.53,length(screen*vec2(0.97,1.64)));
        opacity *= 1.0-centre*smoothstep(3.0,9.0,size)*0.65;
      }`,
    fragmentShader: `
      uniform float uSnowLight;
      varying float opacity;
      void main() {
        vec2 q = gl_PointCoord - 0.5;
        float a = max(0.0, 1.0-4.0*dot(q,q));
        gl_FragColor = vec4(vec3(0.86,0.92,1.0)*(0.75+uSnowLight),opacity*a*a);
      }`,
  }));
  const snow = new THREE.Points(geo, mat);
  snow.renderOrder = 5;
  snow.frustumCulled = false;
  return snow;
}

// A single instanced sprite per bulb includes its soft halo. Retain a
// pixel-sized core at distance and fade the whole line before it aliases.
function garlands(keep, uniform, bulbs, root) {
  const geo = keep(new THREE.InstancedBufferGeometry());
  const quad = new THREE.PlaneGeometry();
  geo.index = quad.index;
  geo.setAttribute("position", quad.attributes.position);
  geo.setAttribute("bulb", new THREE.InstancedBufferAttribute(new Float32Array(bulbs.flat()), 4));
  geo.instanceCount = bulbs.length;
  const mat = keep(new THREE.ShaderMaterial({
    uniforms: uniform, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true,
    vertexShader: `
      attribute vec4 bulb;
      uniform float uMetre,uPixels;
      varying vec2 uvLamp;
      varying float gain;
      void main() {
        vec4 p = modelViewMatrix * vec4(bulb.xyz,1.0);
        float d = max(0.1,-p.z/uMetre);
        float w = max(bulb.w, 8.0*d/uPixels);
        gain = (1.0-smoothstep(96.0,155.0,d))*min(1.0,bulb.w/w);
        p.xy += position.xy*w*uMetre;
        gl_Position = projectionMatrix*p;
        uvLamp = position.xy;
      }`,
    fragmentShader: `
      varying vec2 uvLamp;
      varying float gain;
      uniform float uEvening;
      void main() {
        float q = dot(uvLamp,uvLamp);
        float core = 1.0-smoothstep(0.0005,0.011,q);
        float glow = max(0.0,1.0-4.0*q)/(1.0+76.0*q);
        vec3 c = vec3(1.0,0.49,0.15)*glow*0.84 + vec3(1.0,0.77,0.42)*core*5.5;
        gl_FragColor = vec4(c*gain*(0.11+uEvening),1.0);
      }`,
  }));
  const lamps = new THREE.Mesh(geo, mat);
  lamps.frustumCulled = false;
  lamps.renderOrder = 3;
  const stars = keep(new THREE.BufferGeometry());
  stars.setAttribute("position", new THREE.Float32BufferAttribute(
    bulbs.flatMap(([x,y,z]) => [x,y,z]),3));
  const points = new THREE.Points(stars, keep(new THREE.ShaderMaterial({
    uniforms: uniform, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    vertexShader: `
      uniform float uMetre,uPixels;
      varying float gain;
      void main() {
        vec4 p = modelViewMatrix * vec4(position,1.0);
        float d = max(0.1,-p.z/uMetre);
        gain = 1.0-smoothstep(56.0,112.0,d);
        gl_PointSize = clamp(0.1*uPixels/d,2.4,8.0);
        gl_Position = projectionMatrix*p;
      }`,
    fragmentShader: `
      uniform float uEvening;
      varying float gain;
      void main() {
        vec2 q = gl_PointCoord - 0.5;
        gl_FragColor = vec4(vec3(1.0,0.64,0.28)*(0.25+2.4*uEvening),
          gain*(1.0-smoothstep(0.0,0.25,dot(q,q))));
      }`,
  })));
  points.visible = false;
  root.add(lamps, points);
  return { lamps, points };
}

function streetLights(bulbs, grown, group, spans) {
  const trees = [];
  for (const t of grown) {
    const p = new THREE.Vector3(t.e, t.y, -t.n).applyMatrix4(group.matrix);
    const distance = hypot(p.x, p.z);
    if (distance < 132) { trees.push({ p, distance, ...t }); }
  }
  trees.sort((a,b) => a.distance-b.distance);
  const hung = new Set();
  trees.length = min(trees.length, 150);
  for (const tree of trees) {
    const { p, radius, height } = tree;
    const h = min(4.1, height * 0.52);
    spans.push({ p, start: bulbs.length, count: 52 });
    for (let i = 0; i < 52; i++) {
      const t = i / 52, a = t * TAU * 2.6;
      const r = 0.22 + radius * t * 0.87;
      bulbs.push([p.x + cos(a)*r, p.y + 1 + t*h, p.z + sin(a)*r, 0.33]);
    }
    let other, gap = 11;
    for (const neighbour of trees) {
      const d = p.distanceTo(neighbour.p);
      if (d > 3.3 && d < gap && !hung.has(neighbour)) {
        gap = d;
        other = neighbour.p;
      }
    }
    hung.add(tree);
    if (!other) { continue; }
    spans.push({ p, other, start: bulbs.length, count: Math.ceil(gap * 4) });
    for (let i = 0; i < gap * 4; i++) {
      const t = i / (gap * 4);
      const q = p.clone().lerp(other, t);
      bulbs.push([q.x, q.y + 4.3 - t*(1-t)*2.8, q.z, 0.39]);
    }
  }
}

// The district has already found the car lanes. Paint both tyre paths into a
// map in pack metres, then span each pair of kerbs between the facing walls.
function winterStreets({ plan, camera, group, paving }, lamps, keep, uniform) {
  const { cell, x0, z0, nx, nz } = plan;
  const [left, top, right, bottom] = plan.limits || [x0, z0, x0 + nx*cell, z0 + nz*cell];
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 2048;
  const ctx = canvas.getContext("2d");
  ctx.scale(canvas.width/(right-left), canvas.height/(bottom-top));
  ctx.translate(-left, -top);
  ctx.fillStyle = "black";
  ctx.fillRect(left,top,right-left,bottom-top);
  ctx.globalCompositeOperation = "lighter";
  const map = keep(new THREE.CanvasTexture(canvas));
  map.flipY = false;
  uniform.uStreet.value = map;
  uniform.uBounds.value.set(left, top, 1/(right-left), 1/(bottom-top));
  function pool(x, z, r, strength) {
    const light = ctx.createRadialGradient(x,z,0,x,z,r);
    light.addColorStop(0, "rgba(0,255,0," + strength + ")");
    light.addColorStop(1, "rgba(0,255,0,0)");
    ctx.fillStyle = light;
    ctx.fillRect(x-r,z-r,r*2,r*2);
  }
  for (const [x, n] of lamps) { pool(x, -n, 10, 0.88); }
  const toPack = uniform.uPack.value.copy(group.matrix).invert();
  const pack = (x,z) => new THREE.Vector3(x,0,z).applyMatrix4(toPack);
  return ({ routes, kerbs }) => {
    for (const path of routes) {
      for (const side of [-0.77, 0.77]) {
        ctx.beginPath();
        for (let t = 0; t <= path.length + 0.4; t += 0.4) {
          const { x, z, yaw } = path.at(t);
          const q = pack(x + side*sin(yaw), z + side*cos(yaw));
          ctx.lineTo(q.x, q.z);
        }
        ctx.closePath();
        ctx.lineJoin = "round";
        for (const [width, red] of [[1.64, 19], [1.06, 28], [0.68, 44], [0.39, 58]]) {
          ctx.strokeStyle = "rgb(" + red + ",0,0)";
          ctx.lineWidth = width;
          ctx.stroke();
        }
      }
    }
    const bulbs = [];
    for (let i = 0; i < kerbs.length; i += 2) {
      const { length } = kerbs[i];
      for (let u = length/2 % 13.5 + 6; u < length; u += 27) {
        const a = kerbs[i].at(u), b = kerbs[i+1].at(u);
        if (hypot(a.x,a.z) > 265 || bulbs.length > 6500) { continue; }
        const y = paving.top(a.x,a.z);
        if (!Number.isFinite(y)) { continue; }
        function anchor(p, q) {
          const step = 0.5/hypot(p.x-q.x,p.z-q.z);
          for (let k = 0; k < 44; k++) {
            const x = p.x + k*step*(p.x-q.x), z = p.z + k*step*(p.z-q.z);
            const v = pack(x,z);
            if (gridAt(camera,"top",v.x,v.z) > v.y + y + 8) {
              pool(v.x,v.z,11,0.74);
              return new THREE.Vector3(x,y+7.6,z);
            }
          }
        }
        const p = anchor(a,b), q = anchor(b,a);
        if (!p || !q) { continue; }
        const steps = Math.ceil(p.distanceTo(q)*3);
        for (let j = 0; j <= steps; j++) {
          const t = j/steps, v = p.clone().lerp(q,t);
          bulbs.push([v.x, v.y-6*t*(1-t), v.z, j%5 ? 0.5 : 0.83]);
        }
      }
    }
    map.needsUpdate = true;
    return bulbs;
  };
}


export function createSeason({ site, stage, M, keep, plazaR, bakeHidden }) {
  let seed = 2412;
  const rand = () => ((seed = Math.imul(seed, 1664525) + 1013904223 >>> 0) / 4294967296);
  const grain = new Uint8Array(128 * 128);
  for (let i = 0; i < grain.length; i++) { grain[i] = rand()*256; }
  const noise = keep(new THREE.DataTexture(grain, 128, 128, THREE.RedFormat));
  noise.magFilter = THREE.LinearFilter;
  noise.minFilter = THREE.LinearMipmapLinearFilter;
  noise.generateMipmaps = true;
  noise.wrapS = noise.wrapT = THREE.RepeatWrapping;
  noise.needsUpdate = true;
  let streets, heights, lamps = [];
  let hallEnclosure = 0;
  const strings = [], spans = [], down = new Set();
  const fixed = [], view = { pitch: PITCH, fov: stage.camera.fov };
  const uniform = {
    uStreet: { value: null }, uBounds: { value: new THREE.Vector4() },
    uDrift: { value: noise }, uSeconds: { value: 0 }, uSnowLight: { value: 1 },
    uEvening: { value: 0 }, uMetre: { value: M }, uPixels: { value: 1000 },
    uEye: { value: new THREE.Vector3() }, uFir: { value: new THREE.Vector2(1e4, 1e4) },
    uCount: { value: 0 }, uPack: { value: new THREE.Matrix4() },
    uCars: { value: Array.from({ length: 24 }, () => new THREE.Vector3()) },
  };
  const root = new THREE.Group();
  root.name = "Christmas";
  site.add(root);
  bakeHidden.push(root);
  const snow = flurry(keep, uniform, rand);
  root.add(snow);
  let bare = null; // (a point of the pack) → no snow lies there
  const mark = new THREE.Vector3();
  const tracks = createTracks(keep, uniform, (x, y, z) =>
    Boolean(bare) && bare(mark.set(x, y, z).applyMatrix4(uniform.uPack.value)));
  root.add(...tracks.meshes);
  const turned = new THREE.Quaternion(), spots = [new THREE.Vector3(), new THREE.Vector3()];
  // a figure of the memories stands in the turned frame of the view, not in the site's
  function drive(car) { // the user's own car: the traffic keeps to the lanes it has cleared
    const { at, lock } = car, { arches, tyre } = DESIGNS[car.design];
    const c = cos(at.yaw), s = sin(at.yaw), wheels = car.wheels ??= [{}, {}, {}, {}];
    wheels.forEach((wheel, i) => {
      const front = i > 1, side = i % 2 ? tyre.z : -tyre.z, along = arches[front ? 1 : 0].x;
      if (at.motion) { tracks.lift(wheel); return; }
      const x = at.x + along*c + side*s, z = at.z - along*s + side*c;
      const y = car.ground ? car.ground(x, z) : at.y || 0;
      tracks.roll(wheel, x, y, z, at.yaw + (front ? lock : 0), tyre.half*2);
    });
  }
  const inSite = (p, k) => spots[k].set(p.x, 0, p.z).applyQuaternion(turned.copy(site.quaternion).invert());
  return {
    root,
    setEnclosure(k) { hallEnclosure = k; },
    set bare(test) { bare = test; },
    // a shoe that came down (real-feet.js)
    tread({ ball, heel, level, side }, turnedFrame = false) {
      if (turnedFrame) { ball = inSite(ball, 0); heel = inSite(heel, 1); }
      tracks.step(ball, heel, level, side ? -1 : 1);
    },
    // a walker's last steps before the picture opened, from how far it came with each
    past({ x, z, yaw, stride }, ground) {
      const c = cos(yaw), s = sin(yaw);
      for (let k = 22; k > 0; k--) {
        const back = k * stride / 2, side = k % 2 ? 1 : -1;
        const at = d => ({ x: x - s*(back - d) + c*side*0.075, z: z - c*(back - d) - s*side*0.075 });
        const heel = at(-0.06), ball = at(0.13);
        tracks.step(ball, heel, ground(heel.x, heel.z), side, back / PACE);
      }
    },
    // an animal's paws, left and right by turns
    paws(trail, { x, y, z, yaw }) {
      const p = inSite({ x, z }, 0), way = hypot(p.x - trail.x, p.z - trail.z);
      if (way < 0.13) { return; }
      if (way < 1) {
        trail.side = -trail.side || 1;
        const turn = Math.atan2(p.x - trail.x, p.z - trail.z);
        tracks.paw(p.x + cos(turn)*trail.side*0.05, y, p.z - sin(turn)*trail.side*0.05, turn, 0.034);
      }
      trail.x = p.x; trail.z = p.z;
    },
    cycle(bike) {
      const { x, y, z, yaw, pitch = 0, steer = 0 } = bike, half = BIKE.base / 2;
      const wheels = bike.wheels ??= [{}, {}];
      const spot = (way, turn) => [x + way*half*cos(yaw), y + way*half*sin(pitch), z - way*half*sin(yaw), turn, 0.05];
      tracks.roll(wheels[0], ...spot(-1, yaw));
      tracks.roll(wheels[1], ...spot(1, yaw + steer));
    },
    fixed, overcast,
    surface(sh) { frost(sh, uniform); },
    direction(toward) { return toward.clone().setY(Math.tan(PITCH)).normalize(); },
    aim: 2.04,
    opening(distance, aim, fov) {
      Object.assign(view, { distance: distance/M, aim: aim/M, fov });
    },
    fixtures(doc) {
      lamps = Object.keys(doc.glows || {}).flatMap(kind => doc.places[kind] || []);
    },
    district(layout) {
      const bulbs = streets(layout);
      if (bulbs.length) { strings.push(garlands(keep, uniform, bulbs, root)); }
    },
    plant(args) {
      streets = winterStreets(args, lamps, keep, uniform);
      const spot = reserveFir({ ...args, plazaR, aspect: stage.camera.aspect, ...view });
      const bulbs = [];
      if (spot) {
        const { x, y, z, r } = spot;
        const tree = new THREE.Group();
        tree.name = "Fir";
        tree.position.set(x, y, z);
        root.add(tree);
        dressFir(tree, keep, rand, bulbs);
        for (const bulb of bulbs) { bulb[0] += x; bulb[1] += y; bulb[2] += z; }
        const p = tree.position.clone().applyQuaternion(site.quaternion);
        uniform.uFir.value.set(p.x, p.z);
        fixed.push({ x: p.x, z: p.z, r: r + 0.32 });
      }
      streetLights(bulbs, args.grown, args.group, spans);
      heights = Float32Array.from(bulbs, bulb => bulb[1]);
      strings.push(garlands(keep, uniform, bulbs, root));
    },
    // A broken tree also takes down the strings attached at either end.
    tree(o, standing) {
      const anchor = spans.find(({ p }) => hypot(p.x-o.x, p.z-o.z) < 0.15)?.p;
      if (!anchor) { return; }
      if (standing) { down.delete(anchor); } else { down.add(anchor); }
      const { lamps, points } = strings[0];
      const lamp = lamps.geometry.attributes.bulb, point = points.geometry.attributes.position;
      for (const { p, other, start, count } of spans) {
        if (p !== anchor && other !== anchor) { continue; }
        const off = down.has(p) || down.has(other);
        for (let i = start; i < start + count; i++) {
          const y = off ? -1000 : heights[i];
          lamp.setY(i, y);
          point.setY(i, y);
        }
        lamp.addUpdateRange(start*4, count*4);
        point.addUpdateRange(start*3, count*3);
      }
      lamp.needsUpdate = point.needsUpdate = true;
    },
    // Match the light reflected by the snow to the square's own exposure.
    // The clouds diffuse part of the beam. The lower hemisphere receives
    // both that daylight and the spill from the windows once they light up.
    illumination(lit, fill) {
      const direct = 0.38;
      const sky = lit.sky + (1-direct)*max(0, lit.card-lit.sky);
      const street = 0.56*lit.lamp;
      const reflection = 0.85*lit.card + street + PI*(0.09+0.19*eveningAt(lit));
      fill.intensity = 1;
      fill.color.setRGB(0.74*sky + street, 0.86*sky + 0.9*street, sky + 0.77*street);
      fill.groundColor.setRGB(1.04, 1.0, 0.97).multiplyScalar(reflection);
      return direct*lit.intensity;
    },
    light(lit, fog) {
      uniform.uEvening.value = eveningAt(lit);
      uniform.uSnowLight.value = min(1.3, 0.48 + lit.sky/PI);
      fog.color.lerp(new THREE.Color(0.35, 0.49, 0.71), 0.44);
    },
    frame(t, reduced, cars) {
      for (const car of cars) { if (car.driven?.sit) { drive(car); } }
      const { camera, quality } = stage;
      const tier = quality.name;
      for (const { lamps, points } of strings) {
        lamps.visible = tier === "high";
        points.visible = !lamps.visible;
      }
      uniform.uPixels.value = stage.renderer.domElement.height
        * camera.projectionMatrix.elements[5]/2;
      snow.visible = !reduced && hallEnclosure < 0.45;
      if (reduced || !snow.visible) { return; }
      snow.geometry.setDrawRange(0, SNOW[tier]);
      uniform.uSeconds.value = t;
      site.worldToLocal(uniform.uEye.value.copy(camera.position));
      let n = 0;
      for (let i = cars.length - 1; i >= 0; i--) {
        const { at, far } = cars[i];
        if (far > 36) { break; }
        uniform.uCars.value[n++].set(at.x, at.y || 0, at.z);
        if (n === uniform.uCars.value.length) { break; }
      }
      uniform.uCount.value = n;
    },
  };
}

// Keep the site's wall-clock hour across daylight-saving changes.
export function christmasTime(zone, now = new Date()) {
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: zone, hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
  const seconds = d => clock.format(d).split(":").reduce((n, v) => n*60 + Number(v), 0);
  const noon = Date.UTC(2026, 11, 24, 12);
  return noon + (seconds(now) - seconds(noon))*1000;
}
