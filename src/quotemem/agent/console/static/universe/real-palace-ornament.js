/* Cut foliage follows the same profile at both distances. The nearer layer
   uses a folded leaf shader so even the yew fits on one sheet of geometry. */
import { workshop, paint } from "./real-palace-house.js";
import * as THREE from "./three.js";

const { sin,cos,PI,sqrt,abs }=Math;
const turn=2*PI;
function foliage(ctx,leaves) {
  const mat=paint(ctx,`
    bool green=C.g>C.r;
    if(blade.z>.5) {
      vec2 q=blade.xy;
      float rib=abs(q.x);
      if(rib>(1.-q.y*q.y)*(1.-.19*q.y)) discard;
      float veins=sin(26.*(q.y-.58*rib));
      alb*=.94+.28*q.x+.097*veins+.59*exp(-rib*28.)+.18*q.y;
      alb+=vec3(.047,.058,.01)*smoothstep(.94,1.,rib+q.y*q.y);
      light+=vec3(.12,.14,.04);
      glow=vec3(.22,.26,.14)*pow(abs(dot(V,reflect(-sun,n))),14.)*sunlit;
    } else if(green) {
      alb*=.65+noise(uv*39.)*.65+noise(uv*13.)*.21;
    } else {
      light+=vec3(.28,.16,.075);
      glow=vec3(.39,.24,.09)*pow(abs(dot(V,reflect(-sun,n))),11.)*sunlit;
    }
    float snow=frost*(P.y<4.?1.:0.)*smoothstep(.55,.89,n.y+.30*(noise(uv*13.)-.5)+grain*.08);
    alb=mix(alb,vec3(.83,.87,.91),snow);
    glow+=dusk*alb*.14;`, {move:`
    int j=gl_VertexID%4;
    blade=vec3(j==0||j==3?-1.:1.,j<2?-1.:1.,gl_VertexID<${4*leaves}?1.:0.);`});
  mat.vertexShader="varying vec3 blade;\n"+mat.vertexShader;
  mat.fragmentShader="varying vec3 blade;\n"+mat.fragmentShader;
  return mat;
}

export function crowns(ctx,list,shape) {
  const k=workshop(ctx), orange=shape===0, cone=shape===2;
  const leaves=orange?706:1100, radius=orange?.875:.516, height=orange?2.34:.76;
  const tint=orange?[0x284c2c,0x477c34,0x386b2f,0x679136,0x487c29]:
    [0x295034,0x457138,0x366035,0x587f33,0x65963f];
  function position(i,n,offset) {
    const a=i*2.39996,t=(i+.5)/n, y=t*2-1, h=sqrt(1-y*y);
    const level=cone?1-sqrt(1-t):0;
    const z=cone?.48+1.85*level:height+y*(radius+offset);
    const r=cone?.59*(1-level)+offset:h*(radius+offset);
    return [a,r,z,cone?.27:y,cone?.96:h];
  }
  function core(near) {
    const n=near?14:10;
    if(cone) k.lathe(0x345835,0,.32,0,[[0,.522],[.155,.59],[.424,.547],[1.72,.142],[2,.04],[2.04,0]],n);
    else k.oval(tint[0],0,height,0,radius,radius,radius,n,near?8:6);
    if(!orange) return;
    for(let j=0;j<(near?14:10);j++) {
      const [a,r,z]=position((j*5)%14,14,.105+.047*sin(7*j));
      const d=.065+.012*sin(3*j);
      const colour=j%3?0xf58712:0xffac19;
      if(!near) {
        k.oval(colour,r*cos(a),z,r*sin(a),d,d,d,4,2);
        continue;
      }
      const p=(l,h)=>[r*cos(a)+d*cos(l*PI/4)*sin(h*PI/4),z+d*cos(PI*h/4),r*sin(a)+d*sin(l*PI/4)*sin(h*PI/4)];
      for(let l=0;l<8;l++) {
        k.face(0xffbc39,p(l,0),p(l,1),p(l+1,1));
        for(let h=1;h<3;h++) k.face(colour,p(l,h),p(l,h+1),p(l+1,h+1),p(l+1,h));
        k.face(0xdb6217,p(l,3),p(l,4),p(l+1,3));
      }
    }
  }
  for(let j=0;j<leaves;j++) {
    const [a,r,y,d,h]=position(j,leaves,orange?.069+.078*sin(j*3.7):.032+.029*sin(j*5));
    const b=j*1.913+.57*cos(j*7),c=cos(a),s=sin(a);
    const l=(orange?.121:cone?.087:.061)*(1+.27*sin(j*7.01));
    const pt=(x,z)=>{
      const t=l*(x*cos(b)-z*sin(b)),v=l*(x*sin(b)+z*cos(b));
      const f=r-d*v+.37*z*l;
      return [c*f-s*t,y+h*v+.21*d*z*l,s*f+c*t];
    };
    const width=orange?.37:cone?.23:.48;
    k.face(tint[j%5],pt(-width,-1),pt(width,-1),pt(width,1),pt(-width,1));
  }
  if(orange) for(let i=0;i<17;i++) {
    const [a,r,y]=position(i,17,.149);
    const p=(x,z,t=.014)=>[(r+t)*cos(a)-x*sin(a),y+z,(r+t)*sin(a)+x*cos(a)];
    for(let j=0;j<5;j++) {
      const b=j*turn/5+.81*i;
      k.face(0xfff8db,p(0,0),p(.034*cos(b-.55),.034*sin(b-.55)),p(.048*cos(b),.048*sin(b)),
        p(.034*cos(b+.55),.034*sin(b+.55)));
    }
    k.face(0xefad2c,p(-.011,-.007,.017),p(.011,-.007,.017),p(0,.012,.017));
  }
  core(true);
  const high=k.finish(foliage(ctx,leaves),list);
  core(false);
  const low=k.finish(foliage(ctx,0),list);
  high.userData.sundial=false;
  const matrix=low.instanceMatrix.clone();
  low.userData.original=matrix;
  const cells=list.map(([x,y,z,,s=1],i)=>({i,sphere:new THREE.Sphere(
    new THREE.Vector3(x,y+s*(cone?1.3:height),z),s*(orange?1.26:cone?1.18:.72))}));
  high.frustumCulled=low.frustumCulled=false;
  ctx.batches.push(({viewer,frustum})=>{
    let dirty=false;
    for(const cell of cells) {
      const {x,y,z}=cell.sphere.center;
      const d=(viewer.u-x)**2+(viewer.w-z)**2+(viewer.v-y)**2;
      const next=frustum&&!frustum.intersectsSphere(cell.sphere)?null:d<225?high:low;
      if(next!==cell.to) { cell.to=next; dirty=true; }
    }
    if(!dirty) return;
    high.count=low.count=0;
    for(const {i,to} of cells) if(to) {
      to.instanceMatrix.array.set(matrix.array.subarray(16*i,16*i+16),16*to.count++);
    }
    for(const o of [high,low]) {
      o.visible=o.count>0;
      o.instanceMatrix.needsUpdate=true;
    }
  });
}

// The lower edge of the gallery keeps the painted border of the drum.
// Raise the flutes and shells in front of it, in four reflected quarters.
export function soffit(ctx) {
  const k=workshop(ctx), {face,rod,arc}=k, w=ctx.plan.dome.w;
  const pearl=0xffefd7,honey=0xeac078,ochre=0xb67f43,rose=0x99322e,blue=0x284c83,jade=0x326c60;
  const at=(a,r,y=5.564)=>[sin(a)*r,y,cos(a)*r];
  const pairs=[-1,1];
  function ribbon(p,q,c,n=24) {
    for(let i=0;i<n;i++) face(c,p(i/n),p((i+1)/n),q((i+1)/n),q(i/n));
  }
  for(const [r,d,c,h,y] of [[3.88,.057,honey,5.62,5.542],[3.937,.074,pearl,5.542,5.581],
    [4.296,.037,honey,5.576,5.53],[4.333,.098,pearl,5.53,5.58],[4.43,.038,ochre,5.58,5.553],
    [4.468,.18,blue,5.553,5.553],[4.647,.025,honey,5.554,5.548]]) {
    ribbon(t=>at(t*PI/2,r,h),t=>at(t*PI/2,r+d,y),c);
  }
  for(let j=0;j<24;j++) {
    const a=(j+.5)*PI/48;
    for(const s of pairs) {
      const b=a+s*.026;
      face(j%3?jade:rose,at(a,4.479,5.544),at(b,4.56,5.544),at(a,4.64,5.544));
      face(honey,at(a,4.49,5.54),at(a+s*.012,4.56,5.53),at(a,4.63,5.54));
    }
  }
  // The outer mouldings trace a scalloped arch between the corners.
  for(const [offset,c,d] of [[0,ochre,.023],[.066,pearl,.049],[.137,honey,.016]]) {
    arc(c,32,t=>at(t*PI/2,4.714+offset+.37*sin(t*PI)*sin(t*3*PI)**2,5.539),d,5);
  }
  function rosette(x,z,r) {
    const pt=(a,d,h)=>[x+d*r*cos(a),5.538-r*h,z+d*r*sin(a)];
    for(let j=0;j<12;j++) {
      const a=j*PI/6,p=pt(a,.16,.22),m=pt(a,.73,.33),end=pt(a,1,.06);
      for(const s of pairs) {
        const q=pt(a+s*.248,.67,.085);
        face(s>0?pearl:honey,p,q,m);
        face(s>0?honey:ochre,m,q,end);
      }
    }
    k.oval(honey,x,5.51-r*.24,z,r*.245,r*.24,r*.245,9,4);
  }
  for(const a of [.21,.412,1.07,1.28,1.49]) {
    const r=a>1?5.02:4.97;
    rosette(r*sin(a),r*cos(a),.115);
  }
  // Fan shell with a gilded crest, palmettes and paired C-scrolls.
  const tilt=.852;
  const loc=(x,z,h=0)=>[sin(tilt)*z+cos(tilt)*x,5.552-h,cos(tilt)*z-sin(tilt)*x];
  for(let j=-5;j<=5;j++) {
    const a=j*.192,l=1.025-.42*a*a;
    const pt=(t,m)=>loc(t*l*sin(a+.099*m),5.145+t*l*cos(a+.099*m),.044+.124*sin(t*PI)+.067*t*(1-abs(m)));
    for(const s of pairs) {
      ribbon(t=>pt(t,0),t=>pt(t,s),s>0?pearl:0xf3d8a5,6);
      rod(honey,pt(1,0),pt(.97,s),.028);
    }
    if(j%2===0) arc(honey,7,t=>pt(t,0),.013);
  }
  for(const s of pairs) {
    for(const [x,z,r,f] of [[1.014,5.409,.366,1],[1.55,4.92,.24,-1]]) {
      const curl=t=>{
        const a=turn*t*1.15;
        return loc(s*(x+r*(1-.85*t)*cos(a)),z+r*f*(1-.85*t)*sin(a),.058);
      };
      arc(honey,22,curl,.043,5);
      arc(pearl,22,t=>{const [x,y,z]=curl(t);return [x,y-.033,z];},.022,4);
      const [u,,v]=curl(1);
      rosette(u,v,r*.259);
    }
    const sprig=t=>loc(s*(.05+1.84*t),5.17+.37*sin(t*PI*1.76),.086);
    arc(ochre,21,sprig,.019);
    for(let i=1;i<=8;i++) {
      const t=i/9,[x,y,z]=sprig(t),a=tilt+s*(.43+.29*i);
      const tip=(d,f,h)=>[x+d*sin(a)+f*cos(a),y-h,z+d*cos(a)-f*sin(a)];
      for(const m of pairs) face(m>0?pearl:honey,tip(0,0,0),tip(.084,.042*m,.025),tip(.19,0,.01),tip(.085,0,.052));
    }
  }
  rosette(sin(tilt)*5.28,cos(tilt)*5.28,.214);
  const surface=paint(ctx,`
    float metal=float(C.r-C.b>.32);
    float shine=pow(max(0.,dot(reflect(-V,n),normalize(vec3(.44,-1.,.3)))),8.);
    light=mix(vec3(.87,.83,.79),vec3(.29,.19,.125),dusk)*(.81-.23*n.y+.14*n.z);
    glow=metal*vec3(1.,.67,.29)*(.067+.56*shine);
    alb*=.99+.075*grain;`);
  const quarters=pairs.flatMap(a=>pairs.map(b=>[0,0,w,0,a,1,b]));
  const mesh=k.finish(surface,quarters);
  mesh.userData.sundial=false;
  ctx.batches.push(({viewer:p})=>{mesh.visible=p.v<6.1 && abs(p.u)<40 && abs(p.w)<41;});
}
