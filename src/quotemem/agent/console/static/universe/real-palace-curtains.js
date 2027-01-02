import * as T from "./three.js";

const silk = { salon: 0xffe7bc, music: 0xadcde8, boudoir: 0xedafb0, tea: 0xb7d8bd, bedroom: 0xd0b8df,
  studio: 0xf6dbba, bath: 0xcce4e3, toilette: 0xf9d4cc, wardrobe: 0xdad4ed, morning: 0xffe6a9, stars: 0x536d96 };
const vertex = `
uniform vec4 portal[4], rail[4], reveal[4], mood;
uniform mat4 frameInv;
attribute vec3 leaf;
varying vec4 cloth;
varying vec3 detail;

// The same cut of silk locates the embroidery and the lights sewn into it.
vec3 drape(vec3 p) {
  vec4 a = portal[int(leaf.x)], r = rail[int(leaf.x)];
  float s = leaf.y, x = p.x, t = p.y, k = p.z, h = r.y+.19, b = r.x+.49;
  float speed = r.w <= -1. ? 0. : r.w;
  float close = clamp(r.z-speed*(.33*t*t+.16*(1.-x)),0.,1.);
  float waist = smoothstep(0.,.64,t)*(1.-smoothstep(.64,1.,t));
  float width = mix(.80-.52*waist,b+.028,close);
  float l = b-x*width + (1.-close)*(.065*waist-.075*t*t);
  float f = x*34.56 + 1.12*sin(10.*x+t+s) + 1.36*t*sin(8.*x+s+a.x) + .65*sin(5.*t+x*4.)*(1.-close);
  float fold = sin(f)+.21*sin(2.*f+.8)+.1*cos(f*2.7);
  float hem = smoothstep(.89,1.,t), y = (1.-t)*h + .016-hem*.038*(1.+sin(f));
  float d = .24+fold*(.077+.025*close)+hem*.071*(1.+cos(f*1.45))+.19*speed*t*t+.012*sin(t*8.+x*11.+a.y);
  d+=hem*.027*cos(t*28.+x*23.);
  float light = .57+.29*fold+.34*pow(max(0.,cos(f-.84)),6.);
  if(k==0.) {
    vec2 eye=(frameInv*vec4(cameraPosition,1.)).xz-a.xy;
    float glance=dot(normalize(eye),vec2(a.w,-a.z))*s;
    light+=.23*pow(max(0.,sin(f+.56*glance)),14.)*(.74+.26*cos(x*3.+s+t*8.));
  }
  float gold = max(smoothstep(.962,.97,x),step(.983,t));
  float edge = smoothstep(.98,1.,x);
  if(k==1.) { // muslin
    f = 61.*x+.6*sin(t*3.+x*9.+mood.x*.84);
    l = (r.x+.04)*(1.-x*(leaf.z>0. ? .12 : .97));
    d = .074+.022*sin(f)+.026*t*sin(mood.x+6.*x);
    light = .76+.23*sin(f);
    gold = 0.;
  }
  if(k==2.) { // a swag falls deeper in the middle
    l = b*(1.-x);
    float arch = sqrt(max(.01,1.-(1.-x)*(1.-x)));
    y = h+.025-t*(.15+.55*arch);
    f = 25.*t+.85*sin(6.*t+x)+1.9*x;
    d = .43+.049*cos(f)+.073*arch;
    light = .54+.32*cos(f+.81)+.13*cos(2.*f+1.);
    gold = step(.875,t);
    edge = 0.;
  }
  if(k==3.) { // scalloped gilt rail
    l = (b+.065)*(1.-x);
    y = h-.04+t*.144+.103*pow(x,9.)+.012*cos(13.*x);
    d = .56+.018*sin(15.*t)+.009*cos(52.*x)*sin(3.14*t);
    light = .7+.37*sin(15.*t+1.)+.14*sin(52.*x);
    gold = step(.32,abs(t-.5));
  }
  if(k==6.) { // fluted shell above the meeting of the two swags
    float fan = (.034+t*.151)*(.97+.08*cos(x*24.));
    l=fan*sin(x*1.22);
    y=h+.027+fan*cos(x*1.22);
    d=.61+.024*cos(x*24.)*t+.048*sin(3.14*t);
    light=.64+.32*cos(x*24.+.7)+.14*sin(t*9.);
    gold=step(.81,t)+.44*step(.49,cos(24.*x))*step(t,.8);
    edge=0.;
  }
  if(k==4.) {
    l = b+.042-x*.31+close*.32;
    y = h*.36+.035*t-.043*sin(x*2.9);
    d = .337+.009*sin(x*55.+t*6.);
    light = .65+.38*cos(5.*t);
    gold = 1.;
  }
  if(k==5.) {
    float radius = .012+.042*smoothstep(.55,1.,t)+.033*exp(-350.*(t-.43)*(t-.43));
    l = b-.237+radius*cos(6.283*x)+close*.32;
    y = h*.36-.46*t;
    d = .35+radius*sin(6.283*x);
    light = .63+.34*sin(6.283*x);
    gold = 1.;
  }
  if(k==0.) l+=reveal[int(leaf.x)].w*x*(.44-.37*waist);
  cloth = vec4(x,t,k,light);
  detail = vec3(gold,edge,(k==4. || k==5.) ? 1.-smoothstep(.02,.19,r.z) : 1.-max(0.,-r.w-1.));
  return vec3(a.x,y,a.y)+vec3(a.w,0.,-a.z)*s*l-vec3(a.z,0.,a.w)*d;
}`;

const end = `
#include <tonemapping_fragment>
#include <colorspace_fragment>
}`;
const fragment = `
uniform vec4 mood;
uniform vec3 dye;
varying vec4 cloth;
varying vec3 detail;
void main(){
  float x=cloth.x,t=cloth.y,k=floor(cloth.z+.5),v=cloth.w;
  vec3 c=dye;
  float alpha=1.;
  if(k==1.) {
    c=vec3(1.25,1.22,1.15);
    alpha=.19+.18*v+.23*step(.97,t);
  } else {
    if(detail.z<fract(dot(gl_FragCoord.xy,vec2(.75488,.56984)))) discard;
    float u=x*23., w=t*44.;
    float petal=cos(2.*u+2.*sin(w))*cos(w*2.)+.5*sin(4.*w)*cos(4.*u);
    c*=1.+.115*smoothstep(.06,.28,abs(petal))-.08*cos(2.*w);
    float trim=detail.x;
    if(k==0.) {
      vec2 vine=vec2(x*8.,t*23.);
      vec2 cell=fract(vine+vec2(.5*floor(vine.y),0.))-.5;
      float flower=length(cell)-.22-.073*cos(6.*atan(cell.y,cell.x));
      float thread=(1.-smoothstep(.014,.048,abs(flower)))*(1.-smoothstep(.04,.28,fwidth(vine.x)));
      c+=thread*vec3(.16,.127,.077);
      v*=.89+.10*cos(t*8.-x*3.)+.08*sin(14.*t+x);
    }
    if(k==3.){
      float leaf=sin(47.*x+3.*t);
      trim=max(trim,smoothstep(.64,.87,leaf+sin(21.*t)*.5));
    }
    if(k==2. && t>.925) {
      if(fract(84.*x)<.19) discard;
      v*=.94+.19*cos(x*528.);
    }
    if(k==5.) v*=.86+.19*sin(x*107.);
    c=mix(c,vec3(.91,.57,.18)*(.46+v*v),trim);
    v*=.73+.3*smoothstep(.0,.15,t)*(1.-.55*smoothstep(.92,1.,t));
    c+=vec3(.28,.235,.185)*pow(max(0.,v),6.);
    if(k==0.) c+=detail.y*(1.-mood.y)*.56;
  }
  vec3 col=c*max(.13,v)*mix(vec3(1.14,1.09,1.04),vec3(.177,.143,.173),mood.z);
  col*=1.-.45*mood.w;
  if(k==0.) col*=.65+.35*smoothstep(.08,.21,t);
  col+=vec3(.06,.032,.009)*mood.w*v*v*v;
  gl_FragColor=vec4(col,alpha);`+end;

function grid(g, compact, voile, far) {
  const points = [], indices = [];
  function strip(k,m,n) {
    if (far) {
      if (k>3) return;
      m = Math.ceil(m*.29); n = Math.ceil(n*.33);
    } else if (compact) { m = Math.ceil(m*.68); n = Math.ceil(n*.65); }
    for (let j=0; j<=n; j++) for (let i=0; i<=m; i++) {
      const a = points.length/3;
      points.push(i/m,j/n,k);
      if (i && j) indices.push(a-m-2,a-m-1,a, a,a-1,a-m-2);
    }
  }
  if (voile) strip(1,54,4);
  else {
    strip(0,64,16);
    strip(2,24,22);
    strip(3,40,10);
    strip(4,12,5);
    strip(5,10,12);
    strip(6,26,7);
  }
  g.setAttribute("position", new T.Float32BufferAttribute(points,3));
  g.setIndex(indices);
}

export function curtains(group, r, compact, keep) {
  if (!r.drapes.length) return;
  stars(group,r,keep);
  r.uniforms.dye = { value: new T.Color(silk[r.id] || 0xeacda9) };
  const bounds = new T.Box3();
  for (const {axis:a} of r.drapes) bounds.expandByPoint(new T.Vector3(a.x,r.height/2,a.y));
  bounds.expandByVector(new T.Vector3(1.7,r.height/2,1.7));
  for (const veil of [false,true]) {
    const g = keep(new T.InstancedBufferGeometry()), leaves = [];
    grid(g,compact,veil);
    r.windows.forEach((o,i) => { if (o.curtain) leaves.push(i,1,+!!o.door,i,-1,+!!o.door); });
    if (!leaves.length) continue;
    g.setAttribute("leaf", new T.InstancedBufferAttribute(new Float32Array(leaves),3));
    g.instanceCount = leaves.length/3;
    g.boundingSphere = bounds.getBoundingSphere(new T.Sphere());
    const m = keep(new T.ShaderMaterial({ uniforms: r.uniforms, side: T.DoubleSide,
      transparent: veil, depthWrite: !veil, forceSinglePass: true,
      vertexShader: vertex+`
      void main(){ gl_Position=projectionMatrix*modelViewMatrix*vec4(drape(position),1.); }`,
      fragmentShader: fragment }));
    const mesh = new T.Mesh(g,m), far = keep(new T.InstancedBufferGeometry());
    grid(far,compact,veil,true);
    far.boundingSphere = g.boundingSphere;
    far.setAttribute("leaf",g.attributes.leaf);
    far.instanceCount = g.instanceCount;
    mesh.detail = close => { mesh.geometry = close ? g : far; };
    group.add(mesh);
  }
}

function stars(group,r,keep) {
  const g = keep(new T.BufferGeometry()), pos = [], leaves = [], seeds = [];
  let seed = (r.u0 * 1031 + r.w1 * 191 + (r.v0||0)*4903) | 0;
  const rand = () => ((seed = (Math.imul(seed,1664525)+1013904223)>>>0) / 4294967296);
  function pin(u,v,w,i=0,side=0) {
    pos.push(u,v,w);
    leaves.push(i,side,0);
    // Irrational spacing avoids near-identical frequency and phase on adjacent strings.
    seeds.push(rand(),(pos.length*.61803398875+rand()*.001)%1,rand(),rand());
  }
  r.windows.forEach((o,i) => {
    for (const s of [-1,1]) {
      for (let j=0;j<25;j++) {
        const t = .15+j*.034;
        pin(.8+.105*Math.cos(t*14+s)+.04*rand(),t,0,i,s);
        if (j%2) pin(.12+.5*rand(),t,0,i,s);
      }
      for (let j=0;j<13;j++) pin((j+.45)/13,.85+.09*rand(),2,i,s);
    }
  });
  const u = (r.u0+r.u1)/2, w = (r.w0+r.w1)/2, a = u-r.u0, b = w-r.w0, h = r.height;
  const lamps=r.uniforms.lustres.value, centreZ=w+r.uniforms.dropZ.value;
  for (const centre of r.id==="gallery-up"?[]:r.lamps) {
    const count=lamps.w>.5 ? 12 : 6;
    for (let i=0;i<count;i++) {
      const x=Math.cos(i*2*Math.PI/count)*lamps.w, z=Math.sin(i*2*Math.PI/count)*lamps.w;
      pin(centre+x,lamps.z-.09,centreZ+z);
      pin(centre+x*1.07,lamps.z+.11+rand()*.16,centreZ+z*1.07);
      if (count>6) pin(centre+x*.65,lamps.z+.6*rand(),centreZ+z*.65);
    }
  }
  for (const [x,y,z] of r.ceilingPins) pin(x,y,z);
  for (let j=0;j<90;j++) {
    const t = j*.06981, k = Math.max(Math.abs(Math.sin(t)), Math.abs(Math.cos(t)));
    pin(u+(a-.37)*Math.cos(t)/k,h-.44-.075*Math.sin(12*t),w+(b-.37)*Math.sin(t)/k);
  }
  g.setAttribute("position", new T.Float32BufferAttribute(pos,3));
  g.setAttribute("leaf", new T.Float32BufferAttribute(leaves,3));
  const power = new T.BufferAttribute(new Float32Array(pos.length/3),1).setUsage(T.DynamicDrawUsage);
  g.setAttribute("power",power);
  g.setAttribute("seed",new T.Float32BufferAttribute(seeds,4));
  const points = new T.Points(g,keep(new T.ShaderMaterial({
    uniforms:r.uniforms, transparent:true, depthWrite:false, blending:T.AdditiveBlending,
    vertexShader:vertex+`
    uniform float smallView;
    attribute float power;
    attribute vec4 seed;
    varying vec3 lum;
    void main(){
      vec3 p=position;
      if(leaf.y!=0.) {
        p=drape(p);
        p.xz-=portal[int(leaf.x)].zw*.033;
      }
      vec4 eye=modelViewMatrix*vec4(p,1.);
      gl_Position=projectionMatrix*eye;
      float dist=length(eye.xyz)/length(modelMatrix[0].xyz);
      float size=(33.+seed.z*22.)/max(.5,dist);
      gl_PointSize=mix(clamp(size,8.,29.),4.,smallView);
      lum=(seed.y<.09?vec3(.61,.79,1.):mix(vec3(1.,.63,.28),vec3(1.,.92,.78),seed.w))
        *power*min(1.,size/8.);
    }`,
    fragmentShader:`
    varying vec3 lum;
    void main(){
      vec2 d=gl_PointCoord-.5;
      float r=dot(d,d);
      gl_FragColor=vec4(lum*(exp(-134.*r)+.126*exp(-19.*r)),1.);`+end
  })));
  points.visible = false;
  const crown=Math.max(h,...r.ceilingPins.map(p=>p[1]));
  g.boundingSphere = new T.Sphere(new T.Vector3(u,crown/2,w),Math.hypot(a,b,crown/2));
  group.add(points);
  r.glow = () => {
    points.visible = r.stars>.001;
    if (!points.visible) return;
    const t = r.uniforms.mood.value.x;
    for (let i=0,j=0;i<power.count;i++,j+=4) {
      const k = Math.min(1, Math.max(0, (r.stars-.78*seeds[j])*4.54));
      const phase = t*(.67+seeds[j+1]*1.31)+seeds[j+3]*17;
      power.array[i] = k*k*(3-2*k)*(.21+.59*seeds[j+2]**2)*(.72+.21*Math.sin(phase)+.07*Math.cos(phase*1.73));
    }
    power.needsUpdate = true;
  };
}
