import { suspensionOffset } from "./real-palace-plan.js";
/* The rail belongs to the room. A passing body can part a pair without changing its setting. */
import { pins, vaulted } from "./real-palace-vaults.js";
import { starlight } from "./real-palace-fresco.js";
import { curtains } from "./real-palace-curtains.js";
import { playEffects } from "./sound.js";
import * as T from "./three.js";

const ease = x => x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x);
const uniform = value => ({ value });
const directions = { north: [0,-1], south: [0,1], west: [-1,0], east: [1,0] };

function chamber(r, plan) {
  const windows = plan.openings.filter(o => o.room === r.id).map(o => {
    const [x,z] = directions[o.side];
    const u = x ? x < 0 ? r.u0 : r.u1 : o.at, w = z ? z < 0 ? r.w0 : r.w1 : o.at;
    const base = (o.v0||0)-(r.v0||0);
    return { ...o, reveal: new T.Vector4(o.sill+base,+!!o.arch,+!!o.door,0),
      axis: new T.Vector4(u,w,x,z), rail: new T.Vector4(o.width / 2,o.head+base,0,0),
      pos: 0, goal: 0, start: 0, age: 5, clear: 1 };
  });
  const drapes = windows.filter(o => o.curtain);
  const four = key => Array.from({ length: 4 }, (_,i) => windows[i]?.[key] || new T.Vector4());
  const uniforms = { portal: uniform(four("axis")), reveal: uniform(four("reveal")),
    rail: uniform(four("rail")), mood: uniform(new T.Vector4()) };
  return { ...r, windows, drapes, uniforms, held: null, stay: 0, closed: 0, night: 0, stars: 0, goal: 0 };
}

function travel(o, i, dt, viewer, goal, reduced) {
  const a = o.axis;
  if (o.goal !== goal) {
    o.start = o.pos;
    o.goal = goal;
    o.age = reduced ? 0 : -.35 * i;
  }
  o.age += dt;
  const t = Math.min(1, Math.max(0, o.age / (reduced ? .32 : 5)));
  o.pos = o.start + (goal - o.start) * (reduced ? +(t >= .5) : ease(t));
  if (o.door) {
    const d = viewer && Math.abs(viewer.v-(o.v0||0))<4 ? Math.hypot(viewer.u - a.x, viewer.w - a.y) : 9;
    o.clear = Math.min(1, o.clear + dt / 1.6, ease((d - 1.35) / 1.55));
    o.reveal.w = 1-o.clear;
  }
  o.rail.z = o.pos * o.clear;
  const tail = Math.max(0,o.age-4.65);
  const swing = tail<2 ? .099*Math.sin(7*tail)*Math.exp(-2.4*tail) : 0;
  o.rail.w = reduced ? -1-Math.max(0,1-Math.abs(2*t-1)) : o.clear*(goal-o.start)*(t*(1-t)+swing);
}

export function createMood(plan, { compact, winter, keep = x => x } = {}) {
  const group = new T.Group(), all = plan.rooms.map(r => chamber(r, plan));
  const index = new Map(all.map(r => [r.id,r]));
  const room = id => index.get(id);
  const frameInv = new T.Matrix4(), solar = new T.Vector3(), beam = new T.Color();
  for (const r of all) {
    const { u0,u1,w0,w1,height,uniforms:f } = r;
    const hearth = plan.hearths.find(h => h.room === r.id);
    r.links = plan.passages.filter(d => d.from === r.id || d.to === r.id);
    r.next = r.links.map(d => room(d.from === r.id ? d.to : d.from));
    f.entry = uniform(Array.from({length:4},(_,i) => {
      const d = r.links[i];
      return d ? new T.Vector4(d.u,1.5+(d.v0||0)-(r.v0||0),d.w,0) : new T.Vector4(0,0,0,0);
    }));
    f.frameInv = uniform(r.v0 ? new T.Matrix4() : frameInv);
    f.solar = uniform(solar);
    f.beam = uniform(beam);
    f.smallView = uniform(0);
    f.tapers = uniform(new T.Vector4(0,0,0,0));
    f.walls = uniform(new T.Vector4((u0+u1)/2,(w0+w1)/2,(u1-u0)/2,(w1-w0)/2));
    // Centres of the lustres and their rings of crystal drops, in room metres.
    const [x,z]=suspensionOffset(r.id);
    const u = f.walls.value.x+x;
    f.dropZ=uniform(z);
    r.lamps = r.id==="gallery" && r.windows.length>=4 ? [r.windows[1].at,r.windows[3].at] :
      r.id==="landing" ? [u-2.958,u+2.958] : [u];
    const size = r.id==="salon" ? 2.94 : height<5 ? 1.22 : 1.34;
    f.lustres = uniform(new T.Vector4(r.lamps[0],r.lamps[1] ?? 90,size>2?4.64:r.id==="stairs"?5.43:height-size,size>2 ? .79 : .26));
    f.roomSize = uniform(new T.Vector4(height,+["wardrobe","toilette"].includes(r.id),hearth?.u ?? 99,hearth?.w));
    r.surfaces = [];
    r.dressing = new T.Group();
    r.dressing.position.y=r.v0||0;
    group.add(r.dressing);
    r.ceilingPins=r.drapes.length?(vaulted(r.id)?pins(r):starlight(r)):[];
    curtains(r.dressing, r, compact, keep);
  }
  const glass = glasswork(group,compact,keep);
  const listen = acoustics(winter);
  let first = true, clock = 0;

  function step(dt, { viewer, lamp = 0, reduced, sun, visitor }) {
    glass.update(dt,viewer?.room,visitor);
    if (!reduced) clock += dt;
    group.updateWorldMatrix(true,false);
    frameInv.copy(group.matrixWorld).invert();
    if (sun) {
      solar.copy(sun.direction || sun.dir);
      if (sun.color?.isColor) beam.copy(sun.color);
      else if (sun.color) beam.fromArray(sun.color);
      else beam.set(0xffe7c9);
      beam.multiplyScalar(winter ? 1 : 1.36);
    }
    let here, speed, firstStar;
    for (const r of all) {
      if (r.v0) {
        const inv = r.uniforms.frameInv.value.copy(frameInv);
        inv.elements[13] -= r.v0;
      }
      const inside = viewer?.room === r.id, evening = lamp > .5;
      const shared = (r.id==="salon" && viewer?.room==="gallery-up") || (r.id==="gallery-up" && viewer?.room==="salon");
      r.stay = (inside || shared) && evening ? r.stay + dt : 0;
      const idle = evening ? 0 : .5;
      r.goal = r.held ?? (inside || shared ? +(r.stay >= 2) : idle);
      let sum = 0;
      for (let i = 0; i < r.drapes.length; i++) {
        const o = r.drapes[i];
        if (first) o.pos = o.start = o.goal = idle;
        travel(o, i, dt, viewer, r.goal, reduced);
        sum += o.rail.z;
      }
      const before = r.closed, stars = r.stars;
      r.closed = sum / (r.drapes.length || 1);
      r.night = Math.max(lamp, ease((r.closed - .34) / .64));
      const want = ease((r.closed - .52) / .46);
      r.stars += (want - r.stars) * (1 - Math.exp(-dt * (reduced ? 15 : 1.25)));
      r.uniforms.mood.value.set(clock, lamp, r.night, r.stars);
      r.dressing.visible = !r.hall || r.hall.visible || inside;
      const near = inside || (!viewer?.room && viewer && Math.max(r.u0-viewer.u,viewer.u-r.u1,
        r.w0-viewer.w,viewer.w-r.w1)<4);
      r.near=near;
      for (const o of r.dressing.children) o.detail?.(near);
      if (r.capture) {
        const state = Math.round(r.night*2)*6+Math.round(r.closed*2)*2+Number(r.stars>.88);
        if (state!==r.state) { r.face = 0; r.state = state; }
      }
      r.glow?.();
      if (inside) {
        here = r; speed = Math.abs(before-r.closed)/Math.max(dt,.001);
        firstStar = stars < .12 && r.stars >= .12;
      }
    }
    for (const r of all) for (let i=0;i<r.next.length;i++) {
      r.uniforms.entry.value[i].w = 1-.71*(r.next[i]?.night||0);
    }
    if (!first) listen(dt,here,viewer,speed,firstStar,visitor);
    first = false;
  }

  function toggle(id) {
    const r = room(id);
    if (!r?.drapes.length) return;
    r.goal = r.held = +(r.goal <= .5);
    const other = room(id==="salon"?"gallery-up":id==="gallery-up"?"salon":null);
    if (other) other.goal=other.held=r.goal;
  }
  function reset() {
    for (const r of all) { r.held = null; r.stay = r.goal = 0; }
  }
  const fresco=id=>room(id==="gallery-up"?"salon":id)?.uniforms.mood;
  return { group, room, fresco, ready: Promise.resolve(), prepare: glass.prepare, step, toggle, reset,
    label: id => room(id)?.goal > .5 ? "curtainsOpen" : "curtainsClose", patch: (m,id) => glass.patch(m,room(id)) };
}

const light = `
varying vec3 palaceP;
uniform mat4 frameInv;
uniform float dropZ;
uniform vec4 portal[4], reveal[4], rail[4], mood, walls, entry[4], roomSize, lustres, tapers;
uniform vec3 solar, beam;
uniform float painted;
float pool(vec3 p){return 1./(1.+dot(p,p));}
vec3 illuminate(vec3 n,vec3 base,vec3 old) {
  vec3 p=palaceP;
  vec2 c=walls.xy, edge=walls.zw-abs(p.xz-c);
  float wall=min(edge.x,edge.y), up=roomSize.x-p.y;
  float sky=0., sunlit=0., through=0., shade=0.;
  for(int i=0;i<4;i++){
    vec4 a=portal[i], r=rail[i], trim=reveal[i];
    through+=entry[i].w*pool((p-entry[i].xyz)*.66);
    if(r.x==0.) continue;
    vec2 d=a.xy-p.xz;
    float depth=dot(d,a.zw), side=dot(d,vec2(a.w,-a.z));
    vec3 delta=vec3(d.x,.51*(r.y+trim.x)-p.y,d.y);
    float open=1.-r.z;
    float jamb=abs(side)-r.x;
    shade=max(shade,(1.-smoothstep(.12,.67,depth))*(1.-smoothstep(.27,.82,abs(jamb-.22)))
      *(1.-smoothstep(.14,.67,p.y-r.y)));
    sky+=open*pool(delta*vec3(.54,.36,.54))*(.78+.51*dot(n,normalize(delta)));
    float angle=dot(solar.xz,a.zw);
    if(angle>.035 && solar.y>0. && depth>0.){
      float run=depth/angle;
      vec2 hit=vec2(run*dot(solar.xz,vec2(a.w,-a.z))-side,p.y+solar.y*run);
      float border=min(r.x*open-abs(hit.x),min(hit.y-trim.x,r.y-hit.y));
      float spring=r.y-trim.y*r.x;
      if(trim.y>.5) border=min(border,r.x-length(vec2(hit.x,max(0.,hit.y-spring))));
      vec2 interval=vec2(.5*r.x,(spring-trim.x)/7.);
      vec2 bar=abs(fract((hit-vec2(0.,trim.x))/interval+.5)-.5)*interval;
      if(trim.z>.5 || hit.y>spring) bar=vec2(1.);
      float pen=.024+.014*run;
      sunlit+=smoothstep(-pen,pen,border)*smoothstep(.001,pen+.036,min(bar.x,bar.y))
        *smoothstep(.0,.11,open);
    }

  }
  float occlusion=.65+.35*smoothstep(.0,.46,min(min(edge.x,edge.y)+max(abs(n.x),abs(n.z)),
    min(min(p.y,up)+abs(n.y),max(edge.x,edge.y))));
  vec3 bounce=mix(vec3(.44,.35,.29),vec3(.405,.474,.59),.58+.41*n.y);
  vec3 day=(bounce+sky*vec3(.59,.64,.72))*(1.-mood.z)+
    beam*sunlit*max(0.,dot(n,solar))*(1.-mood.y);
  vec3 source=vec3(lustres.x,lustres.z+.32,c.y+dropZ)-p;
  if(p.x>.5*(lustres.x+lustres.y)) source.x=lustres.y-p.x;
  float candle=pool(source*.6)*(.82+.62*dot(n,normalize(source)));
  vec3 fire=vec3(roomSize.z,.54,roomSize.w)-p;
  float glow=pool(fire)*(.95+.3*sin(mood.x*5.2));
  float sconce=pool(vec3(wall, p.y-2.37, sin((p.x+p.z)*1.24)*2.));
  vec3 warm=vec3(1.,.553,.264)*(.04+.67*mood.z)*(candle+.28*sconce+glow);
  vec3 dusk=vec3(.085,.074,.092)*(.97+.17*n.y)*mood.z;
  vec3 lit=(base*(day+warm+dusk+.27*through)+min(old,vec3(1.6))*(.105-.093*mood.z))*occlusion*(1.-shade*.52);
  if(mood.w>.001) {
    lit*=mix(vec3(1.),vec3(.465,.46,.6),mood.w);
    // A trace of sky keeps the dark upholstery legible beside the light chains.
    lit+=vec3(.014,.017,.023)*sqrt(max(base,vec3(.013)))*mood.w;
    vec2 spot=(p.xz+p.y*vec2(.46,.83))*3.6;
    vec2 tile=floor(spot);
    vec2 grain=fract(sin(vec2(dot(tile,vec2(2.1,5.9)),dot(tile,vec2(3.4,1.7))))*437.35);
    vec2 off=fract(spot)-.16-.68*grain;
    float speck=smoothstep(.71,.95,grain.x)*exp(-51.*dot(off,off));
    lit+=vec3(.066,.042,.024)*speck*mood.w*(.68+.32*sin(6.*grain.y+mood.x));
  }
  lit+=base*roomSize.y*vec3(.32,.26,.23)*(.58+.42*occlusion);
  if(tapers.x!=tapers.z && mood.z>.01) {
    vec3 a=vec3(tapers.x,1.37,tapers.y)-p,b=vec3(tapers.z,1.37,tapers.w)-p;
    float light=pool(a*3.3)+pool(b*3.3);
    lit+=base*vec3(1.,.69,.4)*mood.z*light*(.87+.035*sin(mood.x*4.8));
  }
  if(painted>.5) {
    // Warm reflected light follows the curved intrados. Only gilt wakes on the dark wash.
    vec2 d=p.xz-c;
    float phase=.42+.09*floor(atan(d.y,d.x)*1.27)+.031*length(d);
    float gold=smoothstep(.045,.39,min(base.r-base.b,1.68*(base.g-base.b)));
    float rise=smoothstep(phase-.13,phase+.13,mood.w);
    float fall=1./(1.+.046*dot(d,d));
    lit+=base*vec3(.82,.47,.21)*mood.z*(.18+.46*fall);
    lit=mix(lit,vec3(.006,.011,.043)+base*vec3(.39,.35,.48),mood.w);
    float leaf=smoothstep(.025,.21,base.g-base.b)*smoothstep(.074,.31,base.r-base.g);
    lit+=gold*leaf*vec3(1.,.68,.245)*rise*(.27+.104*sin(mood.x+phase*57.));
    if(painted>1.5 && mood.w>.001) {
      // Pick out the little gilt marks in the chart without lighting the blue ground.
      float star=gold*smoothstep(.26,.62,base.g)*smoothstep(.12,.43,p.y-roomSize.x-.47);
      float pulse=sin(mood.x*1.23+dot(d,vec2(11.,7.)));
      lit+=vec3(1.,.73,.31)*rise*star*(.69+.25*pulse);
    }
  }
  return lit;
}`;

// The manuals lie in the shade of the lid. Projecting the full set of
// windows on each key also makes its first program link very expensive.
const manualLight = `
varying vec3 palaceP;
uniform vec4 mood,tapers;
vec3 illuminate(vec3 n,vec3 base,vec3 old) {
  vec3 a=vec3(tapers.x,1.37,tapers.y)-palaceP,b=vec3(tapers.z,1.37,tapers.w)-palaceP;
  float candles=1./(1.+10.89*dot(a,a))+1./(1.+10.89*dot(b,b));
  vec3 sky=vec3(.68,.69,.73)*(.75+.25*n.y);
  vec3 lamp=vec3(.21,.154,.127)+vec3(1.,.69,.4)*candles*(.87+.035*sin(mood.x*4.8));
  return base*mix(sky,lamp,mood.z);
}`;

function finish(m,r) {
  const orig=m.onBeforeCompile, key=m.customProgramCacheKey();
  const basic=m.isMeshBasicMaterial;
  m.onBeforeCompile = (sh,renderer) => {
    orig.call(m,sh,renderer);
    Object.assign(sh.uniforms,r.uniforms);
    sh.uniforms.painted = uniform(m.userData.sky ? (r.id==="stars"?2:1) : 0);
    sh.vertexShader = "uniform mat4 frameInv; varying vec3 palaceP;\n"+sh.vertexShader.replace(
      "#include <project_vertex>",`#include <project_vertex>
      palaceP=(frameInv*vec4(mvPosition.xyz*mat3(viewMatrix)+cameraPosition,1.)).xyz;`);
    sh.fragmentShader = (m.userData.manual ? manualLight : light) + "\n" + sh.fragmentShader.replace("#include <opaque_fragment>",`
      vec3 faceN=${basic ? "normalize(cross(dFdx(palaceP),dFdy(palaceP)))" :
        "normalize(mat3(frameInv)*(normal*mat3(viewMatrix)))"};
      outgoingLight=illuminate(faceN,diffuseColor.rgb,outgoingLight);
      #include <opaque_fragment>`);
  };
  m.customProgramCacheKey = () => key+(m.userData.manual?"|manual":"|chamber");
  return m;
}

// Short overlapping strokes die away even if the walk stops between frames.
function acoustics(winter) {
  let x,z, stride=0, heel, hard, clock=0, tick, outside, bird=3, sing, alternate=false;
  let rustle, gain, fire, chime, wait = 0, rest = 0;
  function play(ctx,bus) {
    const now = ctx.currentTime, rand = Math.random;
    function sound(node,start,length,peak) {
      const amp = ctx.createGain(), g = amp.gain;
      g.value = 0;
      g.setValueAtTime(0,start);
      g.linearRampToValueAtTime(peak,start+Math.min(.007,length*.08));
      g.exponentialRampToValueAtTime(.00001,start+length);
      node.connect(amp).connect(bus);
      node.start(start); node.stop(start+length);
    }
    function tone(hz,t,d,v) {
      const bell = ctx.createOscillator();
      bell.frequency.value = hz;
      sound(bell,now+t,d,v);
    }
    if (chime) {
      const notes = [698,784,880,1047,1175,1397,1568], base = Math.floor(rand()*3);
      for (let j=0;j<3;j++) {
        const f = notes[base+j+(rand()>.5?1:0)], t = .49*j+rand()*.21;
        tone(f,t,2.4,.022);
        tone(f*2.73,t,.41,.004);
      }
    }
    if (!rustle) {
      rustle = ctx.createBuffer(1,ctx.sampleRate*2,ctx.sampleRate);
      const a = rustle.getChannelData(0);
      for (let i=1;i<a.length;i++) a[i]=.82*a[i-1]+.18*(rand()-.5);
    }
    if (heel) {
      const shoe=ctx.createBufferSource();
      shoe.buffer=rustle;
      shoe.playbackRate.value=hard?.61:.33;
      sound(shoe,now,.093,hard?.46:.32);
      const f=(hard?229:146)*(1+rand()*.11);
      tone(f,0,.145,.026);
      tone(f*1.72,.051,.094,.012);
    }
    if (tick) {
      alternate=!alternate;
      tone(alternate?1480:1210,0,.063,.008*tick);
      tone(3660,.007,.035,.003*tick);
    }
    if (outside>.01) {
      const wash=ctx.createBufferSource(), swell=ctx.createGain();
      wash.buffer=rustle;
      wash.playbackRate.value=.9;
      const g=swell.gain;
      g.setValueAtTime(0,now);
      g.linearRampToValueAtTime(.044*outside,now+.19);
      g.linearRampToValueAtTime(0,now+.39);
      wash.connect(swell).connect(bus);
      wash.start(now,rand()); wash.stop(now+.4);
      if (sing) for(let i=0;i<3;i++) {
        const call=ctx.createOscillator(), at=now+.147*i, f=1700+rand()*700;
        call.frequency.setValueAtTime(f,at);
        call.frequency.linearRampToValueAtTime(1.43*f,at+.038);
        call.frequency.linearRampToValueAtTime(f*.98,at+.11);
        sound(call,at,.16,.009*outside);
      }
    }
    if (gain>.01) {
      const src = ctx.createBufferSource(), amp = ctx.createGain(), g = amp.gain;
      src.buffer = rustle;
      src.playbackRate.value = .82+rand()*.29;
      g.setValueAtTime(0,now);
      g.linearRampToValueAtTime(.18*gain,now+.16);
      g.linearRampToValueAtTime(0,now+.39);
      src.connect(amp).connect(bus);
      src.start(now,rand()); src.stop(now+.4);
      if (rand()<.51) tone(2070+790*rand(),rand()*.14,.116,.004*gain);
    }
    if (fire>.01 && rand()<.4) {
      const pop = ctx.createBufferSource();
      pop.buffer = rustle;
      pop.playbackRate.value = .5+rand()*1.8;
      sound(pop,now,.035+rand()*.12,fire*(.13+.32*rand()));
    }
  }
  return (dt,r,viewer,speed,firstStar,visitor) => {
    wait -= dt; rest -= dt; clock -= dt; bird -= dt;
    chime = firstStar && rest<=0;
    if (!r) { x=undefined; return; }
    const upper = r.v0 || r.id==="stairs";
    const d=Math.hypot(viewer.u-x,viewer.w-z);
    x=viewer.u; z=viewer.w;
    hard=r.id==="stairs" || r.id==="gallery-up";
    stride = upper && visitor && d<1 ? stride+d : 0;
    heel=stride>(hard?.52:.78);
    if (heel) stride=0;
    if (wait>0 && !chime && !heel) return;
    const h=r.uniforms.roomSize.value;
    tick=0;
    outside=0;
    if (upper && visitor) {
      if (r.id==="landing" && clock<=0) {
        tick=ease(1-Math.hypot(x+4.225,z+2.543)/5.4);
        clock=.54;
      }
      if (r.id==="gallery-up") outside=.19*(1-r.closed)*ease((z-6)/2);
      sing=outside>0 && bird<=0 && !winter && r.night<.44;
      if (sing) bird=6+Math.random()*13;
    }
    wait = .17;
    if (chime) rest = 12;
    fire = Math.max(0,1-Math.hypot(viewer.u-h.z,viewer.w-h.w)/3.4);
    gain = Math.min(1,speed*3.6);
    if (heel || tick || outside>.01 || chime || fire>.01 || gain>.01) playEffects(play);
  };
}

// Render just the surfaces of the reflected room, without a second draw of the town.
function glasswork(group, compact, keep) {
  const list = [], owner = new WeakMap(), seen = new WeakSet();
  const frustum = new T.Frustum(), matrix = new T.Matrix4(), eye = new T.Vector3();
  const plane = new T.PerspectiveCamera(), halfTurn = new T.Quaternion().setFromAxisAngle(new T.Vector3(0,1,0),Math.PI);
  let visitor, flat, changed = false, best, drawn, slow = 0, picked = false, current, ready = false;
  function install(o,r) {
    const f = r.uniforms, b = f.walls.value, live = !!r.v0;
    if (!r.capture) {
      const scene = r.capture = new T.Scene();
      scene.matrixWorldAutoUpdate = false;
      scene.background = new T.Color();
      scene.children.push(...r.surfaces,...r.dressing.children);
      if (live) {
        r.fill = new T.HemisphereLight(0xfff8f4,0xffdfca,2.65);
        r.fill.updateMatrixWorld();
        scene.add(r.fill);
      }
      // Keep the probe near the glass. At the room centre a chandelier fills most of the upper face.
      const axis = o.rotation.y;
      f.probeEye = uniform(new T.Vector3(b.x-.78*b.z*Math.sin(axis),1.7,b.y-.78*b.w*Math.cos(axis)));
      r.cube = keep(new T.WebGLCubeRenderTarget(compact ? 128 : 192));
      const camera = r.probe = new T.CubeCamera(.001,1000,r.cube);
      camera.coordinateSystem = T.WebGLCoordinateSystem;
      camera.updateCoordinateSystem();
      r.face = r.state = r.mirrors = 0;
      if (!compact && !flat) flat = keep(new T.WebGLRenderTarget(256,352));
    }
    const g = o.geometry;
    g.computeBoundingBox();
    const size = g.boundingBox.getSize(new T.Vector3()).multiplyScalar(.5);
    const h = compact ? 256 : 512;
    const sheet = live ? keep(new T.WebGLRenderTarget(Math.round(h*size.x/size.y),h)) : flat;
    const u = { ...f, liveGlass:uniform(0), roomView:uniform(r.cube.texture), sheet:uniform(sheet?.texture || null) };
    o.material = keep(new T.ShaderMaterial({uniforms:u,
      vertexShader:`
      varying vec3 place,ray;
      varying vec2 st;
      uniform mat4 frameInv;
      void main(){
        vec4 world=modelMatrix*vec4(position,1.);
        place=(frameInv*world).xyz;
        ray=mat3(frameInv)*reflect(world.xyz-cameraPosition,normalize(modelMatrix[2].xyz));
        st=uv;
        gl_Position=projectionMatrix*viewMatrix*world;
      }`,
      fragmentShader:`
      varying vec3 place,ray;
      varying vec2 st;
      uniform mat4 frameInv;
      uniform vec3 probeEye;
      uniform vec4 walls,roomSize,mood;
      uniform samplerCube roomView;
      uniform sampler2D sheet;
      uniform float liveGlass;
      void main(){
        vec3 c=vec3(walls.x,roomSize.x*.5,walls.y);
        vec3 box=vec3(walls.z,c.y,walls.w);
        vec3 edge=(c+sign(ray)*box-place)/(ray+vec3(.00001));
        vec3 q=place+ray*min(edge.x,min(edge.y,edge.z))-probeEye;
        vec3 col=liveGlass>.5?texture2D(sheet,vec2(1.-st.x,st.y)).rgb:
          textureCube(roomView,q*mat3(frameInv)).rgb;
        vec2 d=min(st,1.-st);
        float bevel=1.-smoothstep(.002,.017,min(d.x,d.y));
        col=col*vec3(.86,.79,.69)+vec3(.045,.053,.056)*(1.-.66*mood.z)+bevel*.12;
        gl_FragColor=vec4(col,1.);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`
    }));
    r.mirrors++;
    list.push(o);
    owner.set(o,r);
    o.onBeforeRender = (renderer,scene,camera) => {
      if (!ready || !camera.isPerspectiveCamera || camera.parent?.isCubeCamera) return;
      if (!live && !picked) {
        picked = true;
        let near = Infinity;
        frustum.setFromProjectionMatrix(matrix.multiplyMatrices(camera.projectionMatrix,camera.matrixWorldInverse));
        for (const m of list) {
          if (owner.get(m).v0 || !m.parent.visible || !frustum.intersectsObject(m)) continue;
          eye.setFromMatrixPosition(camera.matrixWorld).applyMatrix4(matrix.copy(m.matrixWorld).invert());
          if (eye.z<.01) continue;
          const d = eye.lengthSq() + (owner.get(m).id===current ? 0 : 1e4);
          if (d<near) { best = m; near = d; }
        }
      }
      u.liveGlass.value = 0;
      if (!live) {
        if (drawn || (best!==o && (!best || owner.get(best).face<6 || r.face>=6))) return;
        drawn = true;
      }
      const old = renderer.getRenderTarget(), sceneRoom = r.capture;
      const scale = eye.setFromMatrixScale(o.matrixWorld).x;
      sceneRoom.background.setRGB(.92,.95,1).multiplyScalar(1-.94*r.night);
      // With the near plane at the silvering the wall behind it clips away exactly.
      if (live || (best===o && flat && slow<.32 && (r.mirrors===1 || r.face===6))) {
        eye.setFromMatrixPosition(camera.matrixWorld).applyMatrix4(matrix.copy(o.matrixWorld).invert());
        if (eye.z<=.01) return;
        const x=eye.x*scale, y=eye.y*scale, z=eye.z*scale, a=size.x*scale, h=size.y*scale;
        plane.position.copy(eye).setZ(-eye.z).applyMatrix4(o.matrixWorld);
        o.getWorldQuaternion(plane.quaternion).multiply(halfTurn);
        plane.projectionMatrix.makePerspective(x-a,x+a,h-y,-h-y,z+.001*scale,z+32*scale);
        plane.projectionMatrixInverse.copy(plane.projectionMatrix).invert();
        renderer.setRenderTarget(sheet);
        if (live) r.fill.intensity=3.65-r.night*1.16;
        // The drapery is only a few pixels wide in the side leaves of a triptych.
        if (live && compact) for (const o of r.dressing.children) o.detail?.(false);
        // The rig stays on its walking parent. Its eye mask applies only to the main camera.
        if (live && visitor) sceneRoom.children.push(visitor);
        renderer.render(sceneRoom,plane);
        if (live && visitor) sceneRoom.children.pop();
        if (live && compact) for (const o of r.dressing.children) o.detail?.(r.near);
        u.liveGlass.value = 1;
      } else if (r.face<6) {
        const cam = r.probe;
        cam.position.copy(f.probeEye.value).applyMatrix4(r.dressing.matrixWorld);
        cam.updateMatrixWorld();
        renderer.setRenderTarget(r.cube,r.face);
        f.smallView.value = 1;
        renderer.render(sceneRoom,cam.children[r.face++]);
        f.smallView.value = 0;
      }
      renderer.setRenderTarget(old);
    };
  }
  function attach(o) {
    const r = owner.get(o.material);
    if (!r || seen.has(o)) return;
    seen.add(o);
    if (o.userData.mirror) install(o,r);
    else {
      if (o.userData.sky) o.material.userData.sky = true;
      r.surfaces.push(o);
      r.capture?.children.push(o);
      if (o.parent.name===r.id) r.hall = o.parent;
    }
  }
  const gather = () => { if (changed && group.parent) { group.parent.traverse(attach); changed = false; } };
  return {
    // A reflected room has no lamps of the town, so the same surfaces need shaders of their own.
    // The glass stays plain until they are made.
    async prepare(compile, target) {
      gather();
      await compile(list,target);
      for (const r of new Set(list.map(o => owner.get(o)))) await compile(r.capture.children,r.cube,0,r.capture);
      ready = true;
    },
    patch(m,r) {
      owner.set(m,r);
      changed = true;
      return finish(m,r);
    },
    update(dt,id,body) {
      visitor = body;
      current = id;
      gather();
      picked = drawn = false; best = null;
      slow += .04*(+(dt>.019)-slow);
    }
  };
}
