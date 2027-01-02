import * as THREE from "./three.js";

const { abs, sin, cos, PI } = Math;
const sides = [-1, 1];
const ivory = 0xf1e5ce, stone = 0xdac6a9, render = 0xead8bc;

// The house and the clipped garden stand still. One depth plate serves the whole estate
// until the sun moves, even on devices where street shadows are turned off.
export function daylight({ compact, keep, renderer, winter, near }) {
  const size = compact ? 1024 : 2048;
  const target = keep(new THREE.WebGLRenderTarget(size, size, {
    depthTexture: new THREE.DepthTexture(size, size), generateMipmaps: false,
  }));
  const camera = new THREE.OrthographicCamera(-51, 51, 53, -53, 1, 190);
  const shadow = new THREE.Scene(), pole = new THREE.Vector3(0, 0, 22);
  const depth = keep(new THREE.MeshBasicMaterial({ colorWrite: false, side: THREE.DoubleSide }));
  const uniforms = {
    shade: { value: target.depthTexture }, projection: { value: new THREE.Matrix4() },
    sun: { value: new THREE.Vector3() }, tint: { value: new THREE.Color() }, dusk: { value: 0 },
    frost: { value: +winter }, seconds: { value: 0 }, eye: { value: new THREE.Vector3() },
  };
  const last = new THREE.Vector3();
  function update(dt, { viewer, sun, lamp, reduced }) {
    uniforms.sun.value.copy(sun.direction);
    uniforms.tint.value.fromArray(sun.color);
    uniforms.eye.value.set(viewer.u, viewer.v, viewer.w);
    uniforms.dusk.value = lamp;
    if (!reduced) { uniforms.seconds.value += dt; }
    if (!renderer || last.dot(sun.direction) > 0.9999) { return; }
    last.copy(sun.direction);
    if (!shadow.children.length) {
      for (const o of near.children) {
        if (!o.isMesh || !o.userData.sundial) { continue; }
        const copy = o.isInstancedMesh ? new THREE.InstancedMesh(o.geometry, depth, 0) : new THREE.Mesh(o.geometry, depth);
        if (o.isInstancedMesh) {
          copy.instanceMatrix = o.userData.original || o.instanceMatrix;
          copy.count = o.count;
          copy.boundingSphere = o.boundingSphere;
          copy.frustumCulled = false;
        }
        shadow.add(copy);
      }
    }
    camera.position.copy(pole).addScaledVector(last, 94);
    camera.lookAt(pole);
    camera.updateMatrixWorld();
    uniforms.projection.value.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const previous = renderer.getRenderTarget();
    renderer.setRenderTarget(target);
    try { renderer.clear(); renderer.render(shadow, camera); }
    finally { renderer.setRenderTarget(previous); }
  }
  return { uniforms, update };
}

const glsl = `
uniform vec3 sun,tint,eye;
uniform float dusk,frost,seconds;
varying vec3 P,N,C;
float hash(vec2 p){
  vec3 f=fract(p.xyx*vec3(.1031,.1030,.0973));
  f+=dot(f,f.yzx+33.33);
  return fract((f.x+f.y)*f.z);
}
float noise(vec2 p){
  vec2 i=floor(p), f=fract(p);
  f=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+1.),f.x),f.y);
}
float sq(float a){return a*a;}
`;

export function paint(ctx, fragment = "", options = {}) {
  const { move = "", uniforms = {}, ...rest } = options;
  return new THREE.ShaderMaterial({
    side: THREE.DoubleSide, vertexColors: true, ...rest,
    uniforms: { ...ctx.light.uniforms, ...uniforms },
    vertexShader: glsl + `
void main(){
  vec3 p=position;
  N=normal;
  C=color;
  #ifdef USE_INSTANCING
    p=(instanceMatrix*vec4(p,1.)).xyz;
    mat3 m=mat3(instanceMatrix);
    N=m*(N/vec3(dot(m[0],m[0]),dot(m[1],m[1]),dot(m[2],m[2])));
  #endif
  #ifdef USE_INSTANCING_COLOR
    C*=instanceColor;
  #endif
  ${move}
  P=p;
  gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.);
}`,
    fragmentShader: glsl + `
uniform sampler2D shade;
uniform mat4 projection;
float shadow(vec3 n){
  vec3 q=(projection*vec4(P+n*.057+sun*.025,1.)).xyz*.5+.5;
  vec2 d=1./vec2(textureSize(shade,0));
  vec2 base=q.xy/d-.5, k=fract(base);
  vec2 b=(floor(base)+.5)*d;
  vec4 z=vec4(texture2D(shade,b).x,texture2D(shade,b+vec2(d.x,0)).x,
    texture2D(shade,b+vec2(0,d.y)).x,texture2D(shade,b+d).x);
  vec4 v=smoothstep(vec4(q.z-.001),vec4(q.z),z);
  return mix(mix(v.x,v.y,k.x),mix(v.z,v.w,k.x),k.y);
}
void main(){
  vec3 n=normalize(N)*(gl_FrontFacing?1.:-1.);
  vec3 V=normalize(eye-P);
  float day=1.-dusk;
  float sunlit=shadow(n)*smoothstep(-.06,.25,sun.y);
  float direct=max(0.,dot(n,sun));
  vec3 sky=mix(vec3(.26,.20,.16),vec3(.43,.53,.67),.66+.34*n.y);
  vec3 light=mix(vec3(.066,.09,.17)*(.85+.28*n.y),sky,day)+tint*sunlit*direct*.82;
  vec3 alb=C;
  float ao=1., alpha=1.;
  vec3 glow=vec3(0.);
  vec3 warm=vec3(1.,.55,.22);
  vec2 uv=P.xz+P.y*vec2(1.13,-.918);
  float grain=hash(floor(uv*230.))-.5;
  ${fragment}
  vec3 result=max(vec3(0.),alb*light*ao+glow);
  gl_FragColor=vec4(result,alpha);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`,
  });
}

const masonry = `
  float wall=abs(n.y)<.1?1.:0.;
  float h=P.y;
  float lintel=10.4;
  float under=clamp(lintel-h,0.,2.);
  float ground=smoothstep(-.52,.53,h);
  float wash=noise(uv*1.23)*.07+noise(uv*17.)*.045+grain*.097;
  float bond=floor(h*2.35);
  vec2 joint=fract(vec2((P.x+P.z)*.96+bond*.5,h*2.35));
  float seam=min(joint.x,joint.y);
  float detail=1.-smoothstep(.01,.16,fwidth(h));
  float ashlar=wall*step(.36,alb.r)*detail;
  alb*=.937+wash+ashlar*((hash(vec2(floor(P.x+P.z+bond*.5),bond))-.5)*.054-.15*(1.-smoothstep(.0,.018,seam)));
  ao=(.62+.38*ground)*(1.-.27*wall*exp(-3.*under));
  if(alb.b>alb.r*1.15 && h>6.){
    vec2 slide=vec2(.5*(P.x+P.z),h)*6.;
    float d=fract(slide.y);
    alb*=.84+.16*hash(floor(slide+vec2(floor(slide.y)*.5,0)))+.23*smoothstep(.1,.28,d);
  }
  float lit=max(0.,1.-abs(fract((P.x+1.88)/3.76)-.5)*2.);
  glow=alb*warm*dusk*wall*(.24+1.26*lit*lit)*exp(-.18*max(0.,h));
`;

export function workshop(ctx) {
  const { keep, near, compact } = ctx;
  const p = [], rgb = [], idx = [], color = new THREE.Color();
  function face(tint, ...pts) {
    color.set(tint);
    const n = p.length / 3;
    for (const pt of pts) { p.push(...pt); rgb.push(color.r, color.g, color.b); }
    for (let i = 2; i < pts.length; i++) { idx.push(n, n + i - 1, n + i); }
  }
  function box(tint, u, v, w, a, b, d, yaw = 0) {
    const c = cos(yaw), t = sin(yaw);
    const at = (i, j, k) => [u + (i * a * c + k * d * t) / 2, v + j * b / 2, w + (k * d * c - i * a * t) / 2];
    for (const m of sides) {
      face(tint, at(-m,-1,m), at(m,-1,m), at(m,1,m), at(-m,1,m));
      face(tint, at(m,-1,m), at(m,-1,-m), at(m,1,-m), at(m,1,m));
      face(tint, at(-m,m,1), at(m,m,1), at(m,m,-1), at(-m,m,-1));
    }
  }
  function lathe(tint, u, v, w, profile, count = 12, flute = 0) {
    if (compact) count = Math.max(4,Math.round(count*.61));
    let prev;
    for (let i = 0; i <= count; i++) {
      const angle = 2 * PI * i / count;
      const ripple = 1 - flute * (i % 2);
      const row = profile.map(([y, r]) => [u + sin(angle) * r * ripple, v + y, w + cos(angle) * r * ripple]);
      if (prev) {
        for (let j = 1; j < row.length; j++) {
          if (compact && profile[j-1][1]<.0001) face(tint,prev[j-1],row[j],prev[j]);
          else if (compact && profile[j][1]<.0001) face(tint,prev[j-1],row[j-1],row[j]);
          else face(tint, prev[j-1], row[j-1], row[j], prev[j]);
        }
      }
      prev = row;
    }
  }
  function oval(tint, u, v, w, a, b, d, count = 10, rings = 6) {
    if (compact) rings=Math.max(2,Math.round(rings*.61));
    const profile = [];
    for (let i = 0; i <= rings; i++) {
      const angle = PI * (i / rings - 0.5);
      profile.push([sin(angle) * b, cos(angle) * a]);
    }
    const start = p.length;
    lathe(tint, u, v, w, profile, count);
    if (a !== d) { for (let i = start + 2; i < p.length; i += 3) { p[i] = w + (p[i] - w) * d / a; } }
  }
  // A tapered stem, or a piece of moulding between two points.
  function rod(tint, a, b, r, end = r, count = 5) {
    if (compact) count=Math.max(3,Math.round(count*.61));
    const axis = new THREE.Vector3().subVectors(new THREE.Vector3(...b), new THREE.Vector3(...a)).normalize();
    const dx = new THREE.Vector3(0, 1, 0);
    if (abs(axis.y) > 0.95) { dx.set(1, 0, 0); }
    dx.cross(axis).normalize();
    const dz = new THREE.Vector3().crossVectors(axis, dx);
    let j, k;
    for (let i = 0; i <= count; i++) {
      const angle = 2 * PI * i / count;
      const at = (q, f) => [q[0] + (dx.x * cos(angle) + dz.x * sin(angle)) * f,
        q[1] + (dx.y * cos(angle) + dz.y * sin(angle)) * f, q[2] + (dx.z * cos(angle) + dz.z * sin(angle)) * f];
      const l = at(a, r), m = at(b, end);
      if (i) { face(tint, j, l, m, k); }
      j = l; k = m;
    }
  }
  function arc(tint, steps, fn, r, count = 5) {
    if (compact) steps=Math.max(4,Math.round(steps*.62));
    let a = fn(0);
    for (let i = 1; i <= steps; i++) {
      const b = fn(i / steps);
      rod(tint, a, b, r, r, count); a = b;
    }
  }
  function finish(material = paint(ctx, masonry), copies) {
    if (!p.length) { return; }
    const g = keep(new THREE.BufferGeometry());
    g.setAttribute("position", new THREE.Float32BufferAttribute(p, 3));
    g.setAttribute("color", new THREE.Float32BufferAttribute(rgb, 3));
    g.setIndex(idx.slice());
    p.length = rgb.length = idx.length = 0;
    g.computeVertexNormals();
    const mesh = copies ? keep(new THREE.InstancedMesh(g, keep(material), copies.length)) : new THREE.Mesh(g, keep(material));
    if (copies) {
      const m = new THREE.Matrix4(), ink = new THREE.Color();
      copies.forEach(([x,y,z,yaw = 0,a = 1,b = a,d = a,tone], i) => {
        m.makeRotationY(yaw).scale(new THREE.Vector3(a,b,d)).setPosition(x,y,z);
        mesh.setMatrixAt(i, m);
        if (tone !== undefined) { mesh.setColorAt(i, ink.set(tone)); }
      });
    }
    mesh.userData.sundial = !material.transparent;
    if (compact) {
      if (copies && copies.length<2000 && !mesh.instanceColor) {
        g.computeBoundingSphere();
        const saved=mesh.instanceMatrix.clone(), m=new THREE.Matrix4();
        const items=copies.map((_,i)=>{
          mesh.getMatrixAt(i,m);
          return g.boundingSphere.clone().applyMatrix4(m);
        });
        mesh.userData.original=saved;
        ctx.batches.push(({frustum})=>{
          if (!frustum || !mesh.frustumCulled) return;
          let dirty=false;
          for(const sphere of items) {
            const on=frustum.intersectsSphere(sphere);
            if (sphere.on!==on) { dirty=true; sphere.on=on; }
          }
          if(!dirty) return;
          let used=0;
          for(let i=0;i<items.length;i++) if(items[i].on) {
            mesh.instanceMatrix.array.set(saved.array.subarray(i*16,i*16+16),16*used++);
          }
          mesh.count=used;
          mesh.instanceMatrix.needsUpdate=true;
        });
        mesh.computeBoundingSphere();
      } else if (!copies) {
        g.computeBoundingBox();
        const bounds=g.boundingBox;
        ctx.batches.push(({frustum})=>{ mesh.visible=!frustum || frustum.intersectsBox(bounds); });
      }
    }
    near.add(mesh);
    return mesh;
  }
  return { box, face, finish, oval, lathe, arc, rod };
}

export function urn(k, winter) {
  k.box(stone, 0,.08,0, .54,.16,.54);
  k.lathe(ivory,0,0,0,[[.15,.24],[.22,.24],[.24,.16],[.38,.1],[.43,.16],[.5,.15],
    [.61,.29],[.74,.34],[.78,.35],[.82,.34],[.89,.24],[.99,.27],[1,.36],[1.06,.36],[1.08,.2]],20,.08);
  for (const m of sides) {
    k.arc(stone, 11, t => [m * (.22+.21*sin(t*PI)),.81+.17*cos(t*PI),0], .035);
  }
  k.oval(winter ? 0xf5f8ff : stone,0,1.08,0,.3,.08,.3);
  k.lathe(stone,0,0,0,[[1.14,.08],[1.22,.108],[1.35,0]]);
}

const slate = 0x394458, lead = 0x758395, sash = 0xddd9cc, bronze = 0x393333, gilt = 0xc99f55;
const chalk = 0xffefd5, shadow = 0xb7a287;
const course = [[-.52,.18,.07,stone],[-.365,.055,.12,ivory],[-.22,.22,.19,render],
  [-.075,.075,.285,stone],[.005,.066,.33,chalk],[.07,.06,.345,lead]];

// Local x along a bay, z out of the house.
function bay(k, side, at, z, bottom=0) {
  const yaw = { north: PI, south: 0, west: -PI / 2, east: PI / 2 }[side];
  const c = cos(yaw), s = sin(yaw), end = abs(s) > .5;
  const point = (x,y,d) => [(end ? z : at)+x*c+d*s, y+bottom, (end ? at : z)-x*s+d*c];
  const box = (tone,x,y,d,a,b,e) => k.box(tone,...point(x,y,d),a,b,e,yaw);
  const oval = (tone,x,y,d,a,b,e) => k.oval(tone,...point(x,y,d),end?e:a,b,end?a:e,12);
  const arc = (tone,n,fn,r,count) => k.arc(tone,n,t=>point(...fn(t)),r,count);
  return { point, box, oval, arc };
}

function windows(k, glass, veil, plan) {
  for (const o of plan.openings) {
    const z = o.side === "north" ? -8 : o.side === "east" ? 22 : o.side === "west" ? -22 : o.arch ? 9.4 : 8;
    const { point, box, oval, arc } = bay(k,o.side,o.at,z,o.v0);
    const r = o.width / 2, sill = o.sill, head = o.head, spring = head - (o.arch ? r : 0);
    const h = spring - sill, mid = sill + h / 2;
    const inside = (x,y) => point(x,y,-.31);
    const pane = (points) => {
      if (!o.door) { glass.face(0xb5d1da,...points.map(p=>inside(...p))); }
      (o.room ? veil : k).face(0xf5d7b0,...points.map(([x,y])=>point(x,y,-.41)));
    };
    for (const m of sides) {
      const x = m * (r+.105);
      box(stone,x,mid,0,.21,h+.04,.17);
      box(ivory,x+m*.09,mid,.083,.052,h+.08,.072);
      box(chalk,x-m*.086,mid,.087,.047,h+.02,.059);
      box(shadow,x-m*.044,mid,.09,.02,h,.014);
      box(sash,m*(r-.033),mid,-.29,.07,h,.09);
      if (o.arch) {
        box(ivory,x,spring,.082,.34,.12,.25);
        box(shadow,x,spring-.102,.055,.255,.058,.15);
      }
    }
    if (sill) {
      box(stone,0,sill-.117,.06,2*r+.36,.234,.17);
      box(ivory,0,sill-.04,.12,2*r+.58,.09,.27);
      box(render,0,.21,.04,2*r+.04,.25,.06);
    }
    if (!o.door) {
      pane([[-r,sill],[r,sill],[r,spring],[-r,spring]]);
      box(sash,0,mid,-.266,.062,h,.077);
      for (let i=0;i<8;i++) {
        box(i===7?ivory:sash,0,sill+h*i/7,-.28,r*2,i===7||!i?.09:.027,.05);
      }
      for (const m of sides) { box(sash,m*r*.5,mid,-.28,.022,h,.035); }
      if (!sill) {
        box(sash,0,.16,-.28,2*r,.29,.092);
        for (const y of [.12,.19,.72,.78]) { box(bronze,0,y,.136,2*r+.1,.027,.035); }
        for (let i=-4;i<=4;i++) {
          const x=i*r/4.2;
          box(bronze,x,.455,.136,.019,.67,.022);
          if (!(i%2)) { oval(gilt,x,.74,.14,.033,.046,.032); }
          if (i<4) {
            arc(bronze,12,t=>[x+r/8+.08*sin(t*PI*2),.447+.203*cos(t*PI*2),.135],.011,4);
          }
        }
      }
    } else {
      veil.face(0x584232,point(-r,sill,-.41),point(r,sill,-.41),point(r,spring,-.41),point(-r,spring,-.41));
      box(bronze,0,spring-.055,-.29,2*r,.11,.13);
      // Fold the entrance leaves back over the stone piers.
      if (!o.arch) {
        for (const m of sides) {
          const x = m*(r+.58);
          box(0x4a5960,x,1.79,.175,.98,3.58,.095);
          for (const [y,b] of [[.55,.77],[2.23,2.29]]) {
            box(0x30424b,x,y,.23,.79,b,.025);
            for (const l of sides) {
              box(gilt,x+l*.37,y,.255,.018,b-.04,.024);
              box(gilt,x,y+l*(b/2-.028),.255,.74,.018,.024);
            }
            oval(gilt,x,y,.267,.09,.156,.046);
          }
        }
      }
    }
    if (o.arch) {
      const at = t => [r*cos(t*PI),spring+r*sin(t*PI)];
      for (let i=0;i<20;i++) {
        const [x,a]=at(i/20),[l,b]=at((i+1)/20);
        k.face(render,point(x,a,0),point(l,b,0),point(l,head,0),point(x,head,0));
        k.face(stone,point(x,a,0),point(x,a,-.6),point(l,b,-.6),point(l,b,0));
        k.face(render,point(l,b,-.6),point(x,a,-.6),point(x,head,-.6),point(l,head,-.6));
        pane([[0,spring],[x,a],[l,b]]);
      }
      for (const [radius,f,d,tone] of [[r+.1,.117,0,stone],[r+.2,.04,.086,ivory],[r+.015,.032,.09,chalk],
        [r-.022,.041,-.293,sash],[r*.35,.024,-.28,sash]]) {
        arc(tone,24,t=>[radius*cos(t*PI),spring+radius*sin(t*PI),d],f,7);
      }
      for (let i=1;i<6;i++) {
        const [x,y]=at(i/6);
        k.rod(sash,point(.32*x,spring+.32*(y-spring),-.28),point(x,y,-.28),.018);
      }
    } else {
      box(stone,0,head+.1,.012,2*r+.43,.2,.18);
      box(ivory,0,head+.2,.079,2*r+.53,.06,.157);
      box(chalk,0,head+.027,.062,2*r+.18,.046,.086);
    }
    for (let i=-2;i<=2;i++) {
      k.rod(i?ivory:chalk,point(i*.037,head-.017,.14),point(i*.077,head+.361,.16),.04,.073,6);
    }
    box(stone,0,head+.383,.137,.44,.061,.158);
    oval(ivory,0,head+.012,.14,.068,.11,.078);
  }
}

function garland(k,b,x,y,z,width,drop) {
  const point = t => b.point(x+width*(t-.5),y-drop*4*t*(1-t),z);
  k.arc(stone,16,point,.044);
  for (let i=0;i<=22;i++) {
    const t=i/22, a=point(t), s=i%2?1:-1;
    k.rod(i%3?ivory:chalk,a,b.point(x+width*(t-.5)+Math.sign(t-.5)*.154,y-drop*4*t*(1-t)+s*.101,z+.058),.063,.009);
  }
  for (const m of sides) { b.oval(chalk,x+m*width/2,y,z,.104,.122,.08); }
}

function crest(k, side, y, z, radius, rise) {
  const b=bay(k,side,0,z), {point,box,oval,arc}=b;
  const top=t=>y+.12+rise*(1-t*t);
  for (let i=-24;i<24;i++) {
    const a=i/24,e=(i+1)/24;
    for (const d of [0,-.71]) {
      k.face(render,point(a*radius,y,d),point(e*radius,y,d),point(e*radius,top(e),d),point(a*radius,top(a),d));
    }
    k.face(lead,point(a*radius,top(a),0),point(e*radius,top(e),0),point(e*radius,top(e),-.71),point(a*radius,top(a),-.71));
  }
  for (const [h,f,d,tone] of [[0,.11,.018,stone],[.09,.078,.102,chalk],[.158,.036,.102,lead],[-.15,.033,.05,ivory]]) {
    arc(tone,48,t=>[radius*(2*t-1),top(2*t-1)+h,d],f,7);
  }
  box(ivory,0,y+.11,.04,2*radius,.14,.235);
  oval(stone,0,y+.56,.07,.72,.464,.09);
  for (let i=-7;i<=7;i++) {
    const a=i*.155;
    k.rod(i%2?ivory:chalk,point(.27*sin(a),y+.22,.22),
      point(.77*sin(a),y+.37+.72*cos(a),.31-.16*abs(a)),.031,.078,7);
  }
  for (const m of sides) {
    garland(k,b,m*radius*.44,y+.619,.082,radius*.56,.287);
    arc(ivory,22,t=>[m*(.78+(.32-.24*t)*cos(7*t)),y+.487+(.21-.15*t)*sin(7*t),.152],.051);
    for (let i=0;i<5;i++) {
      const a=i*.16;
      k.rod(chalk,point(1.04*m,y+.29,.152),point(m*(1.35+.68*cos(a)),y+.336+.57*sin(a),.129),.059,.014);
    }
  }
  oval(chalk,0,y+.26,.24,.24,.147,.1);
}

function cornices(ctx,k) {
  const vases = [], rails = [];
  function span(side,at,z,w,y,rail=true) {
    const b=bay(k,side,at,z);
    for (const [dy,h,d,tone] of course) { b.box(tone,0,y+dy,d*.46,w+d*1.65,h,d); }
    for (let i=0;i<Math.floor(w/.31);i++) {
      b.box(ivory,-w/2+.16+i*.31,y-.349,.165,.126,.147,.124);
    }
    if (!rail) { return; }
    const m=side==="south" && at===0?3:Math.round(w/3.8);
    b.box(shadow,0,y+.185,.113,w,.17,.41);
    b.box(ivory,0,y+.81,.113,w+.15,.105,.43);
    b.box(ctx.winter?0xe9ecff:stone,0,y+.894,.113,w+.18,.07,.46);
    for (let i=0;i<=m;i++) {
      const x=w*(i/m-.5);
      b.box(stone,x,y+.516,.123,.425,.718,.43);
      b.box(ivory,x,y+.864,.123,.48,.14,.5);
      if (i<m) {
        for (let j=1;j<9;j++) { rails.push(b.point(x+w*j/(9*m),y+.24,.113)); }
      }
      if (at===0 ? i===0||i===m : i%2===0) { vases.push([...b.point(x,y+.928,.123),0,.78]); }
    }
  }
  for (const m of sides) {
    span("south",14.3*m,8,15.4,10.4);
    span("north",14.3*m,-8,15.4,10.4);
    span(m<0?"west":"east",0,22*m,16,10.4);
    // Exposed returns of the bow.
    const { w1, bow }=ctx.plan.outer;
    span(m<0?"west":"east",(w1+bow.w1)/2,bow.u1*m,bow.w1-w1,10.4,false);
    for (const [axis,z,height] of [["south",9.4,10.4],["north",-8,10.4]]) {
      const b = bay(k,axis,0,z);
      for (const x of [1.92,5.56,6.19,13.83,21.3]) {
        const a=x*m, central=x<7, y=central?height:10.4;
        const wall=central?b:bay(k,axis,0,z>0?8:-8);
        const width=x===21.3?.79:.45;
        wall.box(stone,a,y/2-.25,.054,width,y-.44,.182);
        for (const [v,h,d] of [[.085,.36,.19],[.3,.096,.25],[.41,.09,.17],[y-.99,.077,.179],
          [y-.813,.28,.18],[y-.649,.079,.245]]) {
          wall.box(ivory,a,v,d*.47,width+d*.84,h,d);
        }
        if (central) {
          for(let j=-2;j<=2;j++) {
            wall.box(render,a+j*.072,(y-.6)/2,.152,.036,y-1.57,.025);
          }
          for (const l of sides) { wall.oval(chalk,a+l*.192,y-.807,.195,.099,.097,.06); }
        }
      }
    }
  }
  span("south",0,9.4,13.2,5.86,false);
  span("south",0,9.4,13.2,10.4);
  span("north",0,-8,13.2,10.4,false);
  span("north",0,-8.4,13.2,5.81,false);
  for (const m of sides) {
    for(const x of [1.95,5.58]) {
      k.lathe(ivory,m*x,-.42,-8.5,[[0,.355],[.51,.355],[.54,.318],[.61,.328],[.72,.245],
        [1.85,.25],[5.43,.197],[5.46,.254],[5.53,.224],[5.76,.32],[5.82,.355]],20,.045);
      ctx.solid(m*x,-8.5,.27,.27,5.4);
      k.box(ivory,m*x,5.47,-8.5,.76,.168,.76);
    }
    for (const [z,face] of [[-8,"north"],[8,"south"]]) {
      for (const [y,h,d] of [[-.234,.449,.107],[-.036,.116,.159]]) {
        bay(k,face,14.3*m,z).box(stone,0,y,0,15.44,h,d*2);
      }
      for (const x of [8.15,11.75,15.85,19.45]) {
        const b=bay(k,face,m*x,z);
        if (z>0) { garland(k,b,0,4.936,.081,1.84,.367); }
        else { b.box(stone,0,4.82,.018,1.96,.39,.063); b.box(render,0,4.82,.049,1.81,.29,.044); }
      }
    }
  }
  k.box(render,0,5.748,-8.286,13.2,.62,.94);
  crest(k,"north",10.4,-8.14,6.45,1.24);
  for(const m of sides) {
    const b=bay(k,"south",m*14.25,8);
    for(const face of [b,bay(k,"north",m*14.25,-8)]) {
      face.box(stone,0,5.68,.1,15.55,.26,.23);
      face.box(ivory,0,5.86,.14,15.55,.093,.32);
    }
  }
  k.finish();
  urn(k,ctx.winter); k.finish(undefined,vases);
  k.lathe(ivory,0,0,0,[[0,.11],[.07,.11],[.11,.07],[.19,.1],[.38,.046],[.47,.085],[.53,.101]],8);
  k.finish(undefined,rails);
}

function cupola(ctx,k) {
  const {w,v}=ctx.plan.dome, {lathe,rod,face}=k;
  const at=(a,r,h)=>[r*sin(a),h,w+r*cos(a)];
  const snow=ctx.winter?0xe2e8f6:slate;
  // Flashing returns to the inner slopes and caps the short flue shoulder.
  for(const m of sides) {
    k.box(lead,6.49*m,10.42,3.38,.67,.074,10.21);
    k.box(lead,6.05*m,10.44,8.84,1.16,.071,.84);
  }
  k.box(lead,0,10.43,-1.64,12.57,.083,.78);
  const ribs=12;
  for(const [y,r,h,c] of [[10.44,5.38,.15,stone],[11.51,5.42,.14,stone],[11.65,5.46,.086,lead],
    [16.68,1.32,.19,lead],[16.86,1.17,.13,ivory],[18.4,1.14,.16,ivory],[18.56,1.21,.08,gilt]]) {
    lathe(c,0,y,w,[[0,r-.32],[0,r],[h,r],[h,r-.32]],96);
  }
  const dome=(a,t,d=0)=>at(a,(5.31+d)*cos(t*1.39),v+(5.23+d)*sin(t*1.39));
  for(let i=0;i<ribs;i++) {
    const a=2*PI*i/ribs;
    for(let j=0;j<6;j++) {
      const b=a+PI*j/36,c=b+PI/36;
      for(let m=0;m<18;m++) {
        face(m>=9?snow:slate,dome(b,m/18),dome(c,m/18),dome(c,(m+1)/18),dome(b,(m+1)/18));
      }
    }
    k.arc(lead,28,t=>dome(a,t,.023),.082);
    k.arc(gilt,28,t=>dome(a,t,.085),.034);
    rod(ivory,at(a,.94,16.83),at(a,.94,18.47),.086,.072,8);
    rod(gilt,at(a,.94,18.21),at(a,.94,18.42),.117);
    if(i%2) continue;
    const b=a+PI/12, y=12.78;
    const frame=(t,r,d)=>at(b+.078*r*cos(t),5.24+d-.135*r*sin(t),y+.55*r*sin(t));
    for(let j=0;j<24;j++) {
      const t=PI*j/12,p=t+PI/12;
      face(0x9ab6cc,frame(t,1,0),frame(p,1,0),frame(p,0,0));
      face(lead,frame(t,1,0),frame(p,1,0),frame(p,1,-.35),frame(t,1,-.35));
      rod(ivory,frame(t,1,0),frame(p,1,0),.072);
      rod(gilt,frame(t,.85,.014),frame(p,.85,.014),.026);
    }
    rod(sash,frame(0,1,.02),frame(PI,1,.02),.024);
    rod(sash,frame(PI/2,1,.02),frame(-PI/2,1,.02),.024);
  }
  lathe(snow,0,18.58,w,[[0,1.16],[.18,1.02],[.34,.92],[.56,.73],[.82,.32],[.97,.13],[.99,0]],36);
  lathe(gilt,0,19.5,w,[[0,.23],[.1,.178],[.13,.08],[1,.036]],16);
  k.oval(gilt,0,19.8,w,.262,.254,.262,16,8);
  for(let i=0;i<8;i++) {
    const a=i*PI/4,r=i%2?.31:.484;
    rod(gilt,[0,20.55,w],[r*sin(a),20.55+r*cos(a),w],.104,.002,5);
  }
}

function roof(ctx,k) {
  cupola(ctx,k);
  function hip(u,v,w,a,b,h) {
    const ring=(y,d,e)=>[[u-d,y,w-e],[u-d,y,w+e],[u+d,y,w+e],[u+d,y,w-e]];
    const base=ring(v,a,b), foot=ring(v+h*.69,a-1.08,b-1.08), top=ring(v+h,a-3.24,b-3.28);
    const snow=ctx.winter?0xe3eaff:slate;
    for (let i=0;i<4;i++) {
      const j=(i+1)%4;
      k.face(slate,base[i],base[j],foot[j],foot[i]);
      k.face(snow,foot[i],foot[j],top[j],top[i]);
      k.rod(lead,base[i],foot[i],.081);
      k.rod(lead,foot[i],foot[j],.115);
      k.rod(snow,top[i],top[j],.075);
    }
    k.face(snow,...top);
  }
  for(const m of sides) hip(14*m,10.37,0,7.78,7.83,3.39);
  // End the cross roof above the partition so the buried hip clears both vaults.
  hip(0,10.37,-4.97,14.25,3.38,2.78);
  for (const f of ctx.plan.hearths) {
    if(f.v0) continue;
    const y=f.room==="salon"?13.87:14.51;
    for (const [v,h,a,b,tone] of [[-1.75,3.5,1.11,.78,stone],[-.51,.079,1.23,.88,ivory],
      [-.16,.17,1.27,.93,render],[0,.18,1.39,1,ctx.winter?0xdde1ea:lead]]) {
      k.box(tone,f.u,y+v,f.w,a,h,b);
    }
    for (const m of sides) { k.lathe(0x966553,f.u+m*.28,y,f.w,[[0,.17],[.43,.154],[.46,.19],[.54,.191]],10); }
  }
  const tile=k.finish();
  // All the indoor vaults are opaque. The lantern has its own lining.
  if(ctx.compact) ctx.batches.push(({viewer:{room}})=>{ if(room) tile.visible=false; });
  const lights=[];
  for (const m of sides) {
    for (const x of [8.46,13.87,19.24]) {
      for (const z of sides) { lights.push([m*x,12.03,z*7.38,z===1?0:PI]); }
    }
    for(const z of [-4.9,0,4.9]) { lights.push([m*21.29,12.03,z,m*PI/2]); }
    lights.push([m*3.82,11.87,-7.38,PI]);
  }
  for (let i=0;i<24;i++) {
    const pt=(j,d)=>[.433*cos(j*PI/12),.54*sin(j*PI/12),d];
    k.face(0x25313d,[0,0,.178],pt(i,.178),pt(i+1,.178));
    k.face(lead,pt(i,.16),pt(i,-.86),pt(i+1,-.86),pt(i+1,.16));
  }
  k.arc(ivory,24,t=>[.43*cos(t*PI*2),.54*sin(t*PI*2),.154],.082);
  k.arc(lead,24,t=>[.34*cos(t*PI*2),.454*sin(t*PI*2),.194],.032);
  k.arc(ctx.winter?0xecf1fa:lead,16,t=>[.58*cos(t*PI),.621*sin(t*PI)+.056,.182],.068);
  k.box(sash,0,0,.2,.042,.96,.045);
  k.box(sash,0,0,.2,.77,.04,.045);
  for (const m of sides) {
    k.arc(lead,13,t=>[m*(.66+.21*cos(PI*(.9+1.82*t))),-.29-.28*sin(PI*(.9+1.82*t)),.09],.081);
  }
  k.oval(stone,0,.615,.192,.116,.152,.107);
  const dormers=k.finish(undefined,lights);
  if(ctx.compact) ctx.batches.push(({viewer:{room}})=>{ dormers.visible=!room; });
}

const paneLight = `
  float reflectance=pow(1.-abs(dot(n,V)),3.);
  float skyY=smoothstep(-.18,.62,-V.y+.027*noise(uv*6.));
  glow=mix(vec3(.11,.16,.18),vec3(.65,.816,1.),skyY)*(.31+day*.81);
  light=vec3(0.);
  alpha=(.195+.41*reflectance)*day+.047;
  if (dot(n,normalize(vec3(P.x*.05,0.,P.z)))<0.) alpha*=.24;
`;

// The radii are shared by the marble, its underside, the rail and the camera.
function colonnade(ctx,k,screen,start) {
  const {w,well}=ctx.plan.dome, {face,lathe,rod}=k;
  const at=(a,r,y)=>[sin(a)*r,y,w+cos(a)*r];
  const edge=(a,y,x,z)=>at(a,Math.min(x/abs(sin(a)),z/abs(cos(a))),y);
  const count=96, pitch=2*PI/count;
  const azure=0x657991;
  for(let i=start;i<start+24;i++) {
    const a=i*pitch,b=a+pitch,m=a+pitch/2;
    const border=(color,r,t,y,h=y)=>face(color,at(a,r,y),at(b,r,y),at(b,t,h),at(a,t,h));
    // Extend the bedding under the wall plates to avoid cracks at the corners.
    const slab=(y,r)=>[at(a,r,y),edge(a,y,6.24,5.63),edge(b,y,6.24,5.63),at(b,r,y)];
    ctx.pave(...slab(6,well));
    face(0xf1e8d2,...slab(6,well));
    face(ivory,...slab(5.6,well));
    border(stone,well,well,5.6,6);
    for(const [r,t,c,h] of [[4.14,4.24,azure,6.005],[4.28,4.31,gilt,6.005],[4.05,4.28,azure,5.59],
      [4.32,4.38,gilt,5.59],[3.83,3.95,gilt,5.66],[3.84,3.9,ivory,5.73]]) border(c,r,t,h);
    border(azure,3.89,3.89,5.74,5.92);
    border(gilt,3.87,3.87,5.91,5.96);
    border(gilt,3.87,3.87,5.71,5.75);
    const [u,,z]=at(m,3.98,6);
    ctx.solid(u,z,.146,.088,7.09,m,6);
    screen(u,z,.24,.24,5.64,7.05);
    rod(bronze,at(a,3.98,6),at(a,3.98,7.02),.021);
    for(const [y,r,c] of [[6.09,.032,bronze],[6.9,.025,bronze],[7.01,.052,gilt]]) {
      rod(c,at(a-.001,3.98,y),at(b+.001,3.98,y),r,r,8);
    }
    if(i%6===0) {
      lathe(azure,...at(a,3.98,6),[[0,.101],[.16,.1],[.23,.056],[.86,.045],[.95,.092],[1,.094]],8);
      k.oval(gilt,...at(a,3.98,7.068),.069,.085,.069,8,4);
    }
    k.arc(i%2?bronze:gilt,12,t=>at(m+.027*cos(2*PI*t),3.98,6.49+.324*sin(2*PI*t)),.012,4);
    const e=t=>edge(t,9.95,6.02,5.28);
    face(render,e(a),e(b),at(b,5,10.5),at(a,5,10.5));
    face(lead,edge(a,10.41,6.62,5.88),edge(b,10.41,6.62,5.88),at(b,5.34,10.58),at(a,5.34,10.58));
    if(!(i%24)) rod(gilt,e(a),at(a,5,10.5),.035);
    for(const [y,h,r,c] of [[10.45,10.57,4.93,ivory],[10.565,10.61,4.91,gilt],[11.46,11.58,4.93,ivory],
      [11.55,11.62,4.9,gilt]]) border(c,r,r,y,h);
    // Small clerestory panes, with a recessed light and an inner fan.
    const window=i%8===7||i%8===0;
    if(i%8===0) {
      const pane=(f,h)=>at(a+f*.062,4.934,h);
      rod(sash,pane(0,10.53),pane(0,11.48),.018);
      rod(sash,pane(-1,11.14),pane(1,11.14),.018);
      k.arc(gilt,16,t=>pane(.99*cos(t*PI),11.14+.31*sin(t*PI)),.025);
      for(const j of sides) rod(sash,pane(0,11.14),pane(j*.74,11.36),.012);
    }
    border(window?0x67c9ff:ivory,5,5,10.5,11.6);
    if(!window) border(stone,5.31,5.31,10.5,11.6);
    if(i%8===7||i%8===1) {
      rod(gilt,at(a,4.975,10.57),at(a,4.975,11.56),.038);
    }
    if(i%8===4) {
      lathe(stone,...at(a,4.962,10.54),[[0,.13],[.12,.13],[.21,.087],[.82,.079],[.94,.147],[1,.147]],10);
    }
  }
  if(start) return;
  // Two stays diverge from the crystal stem, leaving the central halo clear.
  const foot=6.57;
  for(const m of sides) {
    const stay=t=>[m*.72*t,foot+(16.38-foot)*t,w];
    rod(0x996b3e,stay(0),stay(1),.011,.009);
    for(let i=1;i<15;i++) lathe(gilt,...stay(i/15),[[0,.013],[.04,.029],[.069,.01]],6);
  }
  lathe(gilt,0,16.17,w,[[0,.795],[.06,.735],[.18,.777],[.19,1.035]],72);
  lathe(0x67c9ff,0,18.42,w,[[0,1.04],[.19,0]],36);
  for(let i=0;i<12;i++) {
    const a=i*PI/6, b=a+PI/6;
    face(0x67c9ff,at(a,.816,16.33),at(b,.816,16.33),at(b,.89,18.44),at(a,.89,18.44));
    rod(gilt,at(a,.73,16.31),at(a,.87,18.47),.029);
    rod(gilt,at(a,.87,18.39),[0,18.45,w],.023);
  }
}

function gallery(ctx,k,glass,screen) {
  const {box,lathe}=k, {solid,seat,plan}=ctx;
  const blue=0x838992;
  for(const m of sides) {
    for(const [x,d] of [[5.51,.104],[5.39,.031]]) {
      box(blue,x*m,6.006,3.64,d,.01,2*x-1);
      box(blue,0,6.006,3.64+(x-.5)*m,2*x,.011,d);
    }
    for(const w of [.31,7.22]) {
      solid(m*5.08,w,.432,.432,7.32,0,6);
      screen(m*5.08,w,.73,.73,6,8.27);
    }
    const u=m*5.49, yaw=-m*PI/2;
    solid(u,2.38,.328,1.03,6.48,0,6);
    seat({u,w:2.38,v:6.46,yaw});
    box(ivory,u,6.403,2.38,.64,.115,2.07);
    box(stone,u,6.33,2.38,.567,.072,1.98);
    for(const s of sides) {
      lathe(stone,u,6.008,2.38+s*.71,[[0,.243],[.065,.243],[.09,.17],[.16,.126],[.25,.136],[.306,.226]],12);
    }
    for(const w of [3.54,5.52]) {
      k.arc(0x3c3933,12,t=>[m*(5.88-.33*t),7.83+.17*t+.072*sin(PI*t),w],.029);
      box(gilt,m*5.545,8.009,w,.136,.036,.136);
    }
    for(const w of [1.2,3.54,5.52,7.91]) {
      box(stone,m*5.94,8.19,w,.14,4.38,.343);
      for(const h of [.2,3.62,3.81]) box(ivory,m*5.9,6+h,w,.17,.112,.424);
    }
  }
  for(const door of plan.passages) {
    if(door.to!=="gallery-up") continue;
    const {u,w,width}=door, front=door.along==="u";
    const b=bay(k,front?"south":u<0?"east":"west",front?u:w,front?w:u,6);
    for(const m of sides) {
      const r=width/2, x=m*(r+.096), c=m*(r+r/2+.126);
      b.box(ivory,x,1.35,.182,.156,2.7,.179);
      b.box(gilt,x,1.35,.276,.019,2.7,.017);
      for(const s of sides) b.box(sash,c+s*(r/2-.041),1.35,.33,.081,2.7,.074);
      for(let i=0;i<=7;i++) b.box(sash,c,.05+i*.37,.33,r,i%7?.032:.1,.072);
      b.box(sash,c,1.35,.33,.023,2.7,.05);
      b.oval(gilt,c+m*(r/2-.075),1.12,.393,.048,.062,.052);
      const pane=(x,y)=>b.point(c+x*r/2,y,.317);
      glass.face(0x899fa9,pane(-1,0),pane(1,0),pane(1,2.7),pane(-1,2.7));
      const [a,,z]=b.point(c,0,.33);
      screen(a,z,front?r:.107,front?.107:r,6,8.7);
      solid(a,z,front?r/2:.055,front?.055:r/2,8.7,0,6);
    }
    for(const [height,h,d] of [[2.79,.18,.31],[2.92,.074,.38],[2.985,.06,.42]]) {
      b.box(ivory,0,height,.16,width+.47,h,d);
    }
    garland(k,b,0,3.46,.204,width+.25,.331);
  }
  for(const s of sides) {
    const wing=bay(k,s<0?"east":"west",0,s*6,6);
    for(const w of [-.32,2.37,6.71]) {
      const width=w<0?2.21:1.76;
      wing.box(0xe6dfd5,w,1.99,.018,width,3.49,.032);
      for(const m of sides) {
        wing.box(gilt,w+m*(width/2-.085),1.99,.045,.024,3.27,.024);
        wing.box(gilt,w,1.99+m*1.62,.044,width-.15,.025,.034);
        wing.arc(gilt,14,t=>[w+m*(.052+.312*sin(PI*t)),2.86+.62*t,.059],.019);
      }
      garland(k,wing,w,3.16,.048,width-.09,.35);
    }
    for(const x of [1.85,5.46]) {
      box(ivory,s*x,7.94,8.733,.38,3.88,.178);
      for(const a of [-.12,0,.12]) box(stone,s*x+a,7.92,8.63,.042,3.22,.04);
      box(gilt,s*x,9.57,8.61,.438,.041,.104);
    }
  }
  const back=bay(k,"south",0,-1.7,6);
  for(const x of [-5.48,-1.84,1.84,5.48]) {
    back.box(stone,x,1.925,.05,.347,3.85,.103);
    for(const y of [.217,.332,3.55,3.72]) back.box(ivory,x,y,.084,.418,.104,.177);
  }
  for(const [h,d] of [[3.79,.16],[3.935,.233],[4.212,.37]]) {
    // The upper north return meets the shallowest part of the painted slope.
    box(stone,0,6+h,-1.7,12.02,.143,h>4?.082:d*2);
    if(h<4) box(ivory,0,6+h,8.83,12.02,.136,d*2);
    for(const m of sides) box(stone,6*m,6+h,3.55,d*2,.143,10.5);
  }
  back.box(stone,-3.7,1.5,.063,1.971,2.83,.158);
  back.box(render,-3.7,1.5,.151,1.79,2.65,.059);
  garland(k,back,-3.7,2.58,.225,1.68,.682);
  for(const m of sides) back.arc(ivory,19,t=>[-3.7+m*(.2+.361*sin(t*PI)),.651+t*1.38,.21],.031);
  back.oval(ivory,-3.7,1.71,.234,.331,.426,.131);
  const closed={value:0};
  const surface=paint(ctx,`
    float r=length(P.xz-vec2(0.,3.55));
    float theta=atan(P.z-3.55,P.x);
    float dark=max(dusk,.88*closed);
    vec2 q=vec2(P.x+P.z,P.x-P.z)/.82;
    vec2 d=abs(fract(q+.5)-.5);
    if(abs(P.y-6.)<.002) {
      alb*=.958+.063*hash(floor(q))-.31*(1.-smoothstep(.001,.014,min(d.x,d.y)));
      alb*=1.-.58*(1.-smoothstep(.07,.09,max(d.x,d.y)));
    }
    float sunH=max(.16,sun.y);
    vec2 beamHit=P.xz-vec2(0.,3.55)+sun.xz*(11.-P.y)/sunH;
    float a=atan(beamHit.y,beamHit.x)*12.;
    float shaft=smoothstep(.45,.99,cos(a))*exp(-2.*abs(length(beamHit)-5.));
    light=mix(vec3(.82,.78,.72),vec3(.23,.156,.136),dark);
    light+=tint*shaft*day*(1.-closed)*1.7;
    light*=.83+.17*n.y+.08*cos(P.y*3.);
    if(P.y<6.1) light*=.91+.09*smoothstep(.03,.41,abs(r-3.98));
    float lamp=exp(-.66*abs(P.y-7.99)-.86*abs(abs(P.x)-5.6)-1.3*abs(abs(P.z-4.53)-1.));
    glow+=lamp*warm*(.18+dark);
    if(abs(P.y-5.6)<.03) {
      float petals=sin(32.*theta);
      float leaf=abs(r-4.49-.084*petals);
      if(leaf<.014 || abs(r-4.682)<.016) alb=vec3(.81,.5,.17);
      light*=.82+.18*smoothstep(.0,.38,r-4.01);
    }
    if(C.b>C.r*3.) glow=mix(vec3(.73,.94,1.25),vec3(.18,.22,.39),dark);
    else if(C.r>C.b*2.7) {
      glow=vec3(1.,.65,.23)*(.056+.51*pow(abs(dot(reflect(V,n),normalize(vec3(.2,-1.,.6)))),13.));
      alb*=.74+.15*sin(theta*18.);
    }
    if(P.y>10.6) glow+=alb*warm*.24*dark;
    if(P.y>16.2 && C.b>C.r*3.) glow=mix(vec3(.93,.88,.7),vec3(.095,.13,.32),dark);
  `,{uniforms:{closed}});
  surface.fragmentShader="uniform float closed;\n"+surface.fragmentShader;
  ctx.gallery=k.finish(surface);
  ctx.batches.push(()=>{ closed.value=ctx.mood?.room("salon").closed||0; });
}

function staircase(ctx,k,screen) {
  const {solid,tread}=ctx;
  const carpet=0x90434f, iron=0x38383a;
  function landing(u,w,y,a,b) {
    k.box(ivory,u,y-.126,w,a,.252,b);
    tread(u,y,w,a/2,b/2);
    screen(u,w,a,b,y-.25,y);
    ctx.soffit(u,w,a,b,y-.25);
    k.box(carpet,u,y+.005,w,a-.28,.01,b-.36);
    for(const s of sides) k.box(gilt,u+s*(a/2-.21),y+.012,w,.024,.008,b-.36);
  }
  landing(13.35,-4.7,3,1.5,5.4);
  landing(7.07,-4.7,6,1.54,5.4);
  function rail(a,b) {
    const at=(t,h)=>a.map((v,i)=>v+(b[i]-v)*t+(i===1?h:0));
    const count=Math.ceil(Math.hypot(b[0]-a[0],b[2]-a[2])/.32);
    for(const h of [.1,.81,.88]) k.rod(h===.88?gilt:iron,at(0,h),at(1,h),h===.88?.032:.019);
    for(let j=0;j<=count;j++) {
      const end=!j||j===count;
      k.rod(iron,at(j/count,-.08),at(j/count,.88),end?.038:.014);
      k.oval(gilt,...at(j/count,end?.93:.71),.038,end?.081:.045,.038,6);
      if(end) continue;
      for(const m of sides) {
        k.arc(iron,ctx.compact?6:11,t=>{
          const r=.5-.35*t;
          return at((j-.5+m*r*cos(7*t))/count,.45+m*r*.63*sin(7*t));
        },.011,4);
      }
    }
  }
  for(const side of sides) {
    const up=side>0, w=up?-2.8:-6.6, edge=w-side*.77;
    const start=up?7.84:12.6, base=up?0:3;
    // A single plane through the nosings keeps the shoulders level between steps.
    tread(10.22,up?0:6,w,2.38,.8,3);
    for(let i=0;i<17;i++) {
      const u=start+side*(i+.5)*.28, y=base+(i+1)/6;
      // The nosings sit on a continuous stone soffit, visible from the passage below.
      const a=u-side*.14,b=u+side*.14,l=w-.8,r=w+.8,h=y-.39;
      k.face(stone,[a,h,l],[b,h+1/6,l],[b,h+1/6,r],[a,h,r]);
      k.face(stone,[a,h,l],[a,y,l],[a,y,r],[a,h,r]);
      for(const z of [l,r]) k.face(stone,[a,h,z],[b,h+1/6,z],[b,y,z],[a,y,z]);
      if(i===16) k.face(stone,[b,h+1/6,l],[b,h+1/6,r],[b,y,r],[b,y,l]);
      k.box(ivory,u-side*.013,y-.027,w,.315,.052,1.606);
      k.box(carpet,u,y+.005,w,.298,.011,1.08);
      k.box(carpet,u-side*.151,y-.082,w,.018,.178,1.08);
      for(const m of sides) {
        k.box(gilt,u,y+.012,w+m*.488,.299,.006,.021);
        k.box(gilt,u-side*.162,y-.082,w+m*.488,.008,.174,.021);
      }
      k.rod(gilt,[u+side*.111,y+.022,w-.57],[u+side*.111,y+.022,w+.57],.014);
      screen(u,w,.28,1.6,y-.39,y);
      if(!up) ctx.soffit(u,w,.28,1.6,y-.39);
      screen(u,edge,.28,.06,y,y+.91);
      solid(u,edge,.14,.03,y+1.62,0,up?0:y-.25);
    }
    for(const z of [edge, w+side*.78]) {
      for(const [h,r] of [[-.18,.049],[-.113,.017]]) {
        k.rod(ivory,[start,base+h,z],[start+side*4.76,base+2.84+h,z],r,r,8);
      }
    }
    rail([start,base+.1,edge],[start+side*4.76,base+2.94,edge]);
  }
  for(const [u,y,w0,w1] of [[12.63,3,-5.82,-3.58],[7.81,6,-5.82,-2]]) {
    rail([u,y,w0],[u,y,w1]);
    screen(u,(w0+w1)/2,.08,w1-w0,y,y+.94);
    solid(u,(w0+w1)/2,.04,(w1-w0)/2,y+1.7,0,y-.2);
  }
}

export async function exterior(ctx) {
  const { plan, solid, tread } = ctx;
  const tools = workshop(ctx), { box, finish } = tools;
  const { outer, openings, passages } = plan;
  const screens=[];
  let index;
  function screen(u,w,dx,dz,y0,y1) {
    const a=dx/2+.14,b=dz/2+.14;
    screens.push(new THREE.Box3(new THREE.Vector3(u-a,y0-.14,w-b),new THREE.Vector3(u+a,y1+.14,w+b)));
    index=null;
  }
  // Partition by centres so the long walls don't dictate the split on every level.
  // A second furnishing delivery invalidates the index just once.
  function branch(boxes) {
    const near=new THREE.Box3(), centres=new THREE.Box3(), point=new THREE.Vector3();
    for(const box of boxes) {
      near.union(box);
      centres.expandByPoint(box.getCenter(point));
    }
    near.expandByScalar(.85);
    if(boxes.length<=6) return {near,boxes};
    const {x,y,z}=centres.getSize(point), axis=x>y&&x>z?"x":y>z?"y":"z";
    boxes.sort((a,b)=>a.min[axis]+a.max[axis]-b.min[axis]-b.max[axis]);
    const mid=boxes.length>>1;
    return {near,left:branch(boxes.slice(0,mid)),right:branch(boxes.slice(mid))};
  }
  const slab = (u, w, a, b) => {
    box(stone, u, -0.24, w, a, 0.47, b);
    tread(u, 0, w, a / 2, b / 2);
  };
  slab(0, 0, 44, 16);
  slab(0, 8.7, 13.2, 1.4);
  let floor=0;
  const all=[...openings,...plan.blind];
  function wall(cross, axis, a, b, height, thick, holes) {
    function pier(lo, hi, y0 = 0, y1 = height, glass = false) {
      if (lo >= hi || y0 >= y1) { return; }
      const at = (lo + hi) / 2, u = cross ? axis : at, w = cross ? at : axis;
      const dx = cross ? thick : hi - lo, dz = cross ? hi - lo : thick;
      if (!glass) { box(render, u, floor+(y0+y1)/2, w, dx, y1-y0, dz); }
      screen(u,w,dx,dz,floor+y0,floor+y1);
      solid(u,w,dx/2,dz/2,floor+y1,0,floor+y0);
    }
    for(const o of holes.sort((p,q)=>p.at-q.at)) {
      const lo=o.at-o.width/2, hi=o.at+o.width/2;
      pier(a,lo);
      pier(lo,hi,0,o.sill);
      pier(lo,hi,o.head);
      if(!o.door) pier(lo,hi,o.sill,o.head,true);
      a=hi;
    }
    pier(a,b);
  }
  const out=(side,axis,a,b)=>wall(side==="west"||side==="east",axis,a,b,floor?4.4:6,plan.wall,
    all.filter(o=>o.v0===floor && o.side===side && o.at>a && o.at<b));
  const divide=(along,axis,a,b)=>wall(along==="w",axis,a,b,floor?4.4:6,.3,
    passages.filter(o=>o.v0===floor && o[along==="w"?"u":"w"]===axis && o[along]>a && o[along]<b)
      .map(o=>({...o,at:o[along],door:true,sill:0})));
  for (floor of [0,6]) {
    out("north",-7.7,outer.u0,outer.u1);
    out("south",9.1,-6.6,6.6);
    divide("u",-1.85,-21.4,21.4);
    divide("w",14.25,-7.4,-2);
    if(floor) divide("w",-13.75,-7.4,-2);
    for(const m of sides) {
      out(m<0?"west":"east",m*21.7,-7.4,7.4);
      out("south",7.7,m<0?-22:6.3,m<0?-6.3:22);
      divide("w",m*6.15,-7.4,8.8);
      divide("w",m*13.75,-1.7,7.4);
      if(floor) continue;
      box(render,6.45*m,5.2,8.4,.3,10.4,1.6);
      screen(6.45*m,8.4,.3,1.6,0,10.4);
      for(let i=0;i<3;i++) {
        const w=m*((m>0?9.4:8)+.3+.48*i), a=2+.15*i;
        box(ivory,0,-.15*i-.087,w,2*a,.174,.6);
        tread(0,-.15*i,w,a,.3);
      }
    }
  }
  function deck(a,b,c,d,v) {
    const u=(a+b)/2,w=(c+d)/2;
    box(ivory,u,v-.16,w,b-a,.31,d-c);
    screen(u,w,b-a,d-c,v-.32,v);
    tread(u,v,w,(b-a)/2,(d-c)/2);
  }
  deck(-22,6.3,-8,-2,6);
  deck(14.1,22,-8,-2,6);
  deck(-22,-6,-2,8,6);
  deck(6,22,-2,8,6);
  for(const m of sides) screen(m*1.58,-8.175,1,.1,0,3.6);
  staircase(ctx,tools,screen);
  finish();
  const glass = workshop(ctx), curtains = new Map(), backs = new Map();
  const gauze = paint(ctx, `
    float fold=.62+.19*cos(P.y*.2+19.*(P.x+P.z));
    light=vec3(.22,.234,.288)*fold;
    glow=warm*dusk*fold;`);
  for(let i=0;i<96;i+=24) await ctx.work(()=>colonnade(ctx,tools,screen,i));
  await ctx.work(()=>gallery(ctx,tools,glass,screen));
  for (let i=0;i<all.length;i+=5) {
    await ctx.work(()=>{
      for(const o of all.slice(i,i+5)) {
        const id=ctx.compact?o.room:"all";
        if(!curtains.has(id)) curtains.set(id,workshop(ctx));
        windows(tools,glass,curtains.get(id),{openings:[o]});
      }
      if(ctx.compact) {
        const mesh=finish();
        // The upper suites cannot see the lower sashes below their own floor.
        // The stair well is open through both storeys.
        if(mesh && !all[i+4]?.v0 && !all[i].v0) {
          ctx.batches.push(({viewer:{room,v}})=>{
            if(room && room!=="stairs" && room!=="gallery-up" && v>6) mesh.visible=false;
          });
        }
      }
    });
  }
  await ctx.work(()=>finish());
  glass.finish(paint(ctx, paneLight, { transparent: true, depthWrite: false }));
  for(const [id,k] of curtains) {
    const back=k.finish(gauze);
    if(back) backs.set(id,back);
  }
  await ctx.work(()=>cornices(ctx, tools));
  await ctx.work(()=>roof(ctx, tools));
  for(const r of plan.rooms) {
    if(r.id==="gallery-up" || r.id==="salon") continue;
    const y=r.v0+r.height;
    screen((r.u0+r.u1)/2,(r.w0+r.w1)/2,r.u1-r.u0,r.w1-r.w0,y,y+.52);
  }
  for(const door of passages) {
    if(door.to==="gallery-up" || door.to==="stairs") continue;
    const r=plan.rooms.find(o=>o.id===door.to), along=door.along==="u";
    const u=door.u+.325*Math.sign(r.u1+r.u0-2*door.u)*Number(!along);
    const w=door.w+.325*Math.sign(r.w1+r.w0-2*door.w)*Number(along);
    for(const m of sides) {
      const d=.75*m*door.width;
      screen(u+(along?d:0),w+(along?0:d),along?door.width/2:.09,along?.09:door.width/2,door.v0,door.v0+door.head);
    }
  }
  function step(dt,{viewer:{u,v,w,room}},inside,groups,upper) {
    for(const [id,mesh] of backs) {
      mesh.visible=!inside;
      if(!inside || !ctx.compact || room || !id || id==="salon" || id==="vestibule") continue;
      const r=plan.rooms.find(o=>o.id===id);
      const dist=Math.hypot(Math.max(0,r.u0-u,u-r.u1),Math.max(0,r.w0-w,w-r.w1),r.v0-v);
      // Near a window keep the full depth of both rooms beyond it.
      mesh.visible=(r.v0 && !upper) || dist>(r.v0?16:22);
      if(mesh.visible) {
        const group=groups.find(o=>o.name===id);
        if(group) group.visible=false;
      }
    }
  }
  return { gallery:ctx.gallery, get index() { return index ||= branch(screens); }, screen, step };
}
