import { suspensionOffset } from "./real-palace-plan.js";
/* Painted surfaces share a spring line just behind the mitre of the cornice.
   Tiles face the approach to the room. Their coordinates also locate the raised ribs. */
import { plate, fresco } from "./real-palace-fresco.js";
import * as T from "./three.js";

const { hypot, abs, max, min, sqrt, sin, cos, PI } = Math;
const tiles = {
  stars: [0,0,1024,1024,1], wardrobe: [1024,0,1024,1024,-1],
  morning: [0,1024,1024,1024,2], toilette: [1024,1024,1024,1024,2],
  stairs: [0,720,704,916,1], studio: [704,720,704,1328,-1],
  bath: [1408,720,640,1328,-1], landing: [0,0,2048,720,0]
};
export const vaulted = id => !!tiles[id];
const arch = d => sqrt(max(0,1-d*d));
function lift(id,x,z) {
  const a=abs(x), b=abs(z), edge=max(a,b);
  if(id==="landing") {
    const bay=abs(x*3-2*Math.round(x*1.5));
    return 1.32*arch(min(bay,b));
  }
  if(id==="studio") return 1.34*arch(b)*(1-.54*a**6);
  if(id==="morning") return 2.16*arch(hypot(x,z)*Math.SQRT1_2);
  if(id==="bath") return 1.38*arch(edge);
  if(id==="wardrobe") {
    const octagon=max(edge,(a+b)*Math.SQRT1_2);
    return .79*arch(edge)+1.21*max(0,1-octagon*octagon);
  }
  const round=id==="stars", r=round?hypot(x,z*1.255):hypot(x,z);
  // The four spandrels carry the circular spring up from the rectangular sill.
  const haunch=.59*arch(hypot(x,z)*Math.SQRT1_2);
  const cap=arch(min(1,r/(round?.953:.974)));
  return haunch+(round?1.67:id==="stairs"?1.52:1.39)*cap+(round && r<.135?.185:0);
}
export function suspension(r,b) {
  if(!vaulted(r.id)) return;
  const a=(r.u1-r.u0)/2, w=(r.w0+r.w1)/2;
  const [x,z]=suspensionOffset(r.id);
  for(const d of r.id==="landing"?[-2.958,2.958]:[0]) {
    const h=lift(r.id,(d+x)/(a-.62),z/(w-r.w0-.62));
    b.here(r.u0+a+d+x,r.height,w+z);
    b.rod([0,-.033,0],[0,h+.02,0],.016,.013,0x9a6531,1,7);
    b.oval(0,h-.045,0,.085,.065,.085,0xf3c070,1);
    for(let y=.08;y<h-.17;y+=.229) b.oval(0,y,0,.033,.062,.033,0xe9af56,1);
  }
}

const sheets=new WeakMap();
export async function vault(ctx,r) {
  const { compact, keep, mood }=ctx;
  const high=!!r.v0 && r.w1>0;
  if(!sheets.has(mood)) sheets.set(mood,[]);
  const pages=sheets.get(mood);
  const url=new URL(high?"./real-palace-heavens.webp":"./real-palace-virtues.webp",import.meta.url);
  const page=pages[+high]??=plate(ctx,url);
  const map=await page;
  return ctx.work(()=>paint(ctx,r,map,compact,keep));
}
function paint(ctx,r,map,compact,keep) {
  const {id,height}=r, [left,top,width,depth,turn]=tiles[id];
  const a=(r.u1-r.u0)/2-.62, b=(r.w1-r.w0)/2-.62;
  const xyz=[], uv=[], tint=[], indices=[];
  const n=compact?18:30, m=id==="landing"?n*2:n;
  const circular=id==="stars", oval=circular || id==="stairs" || id==="toilette";
  const squash=circular?1.255:1, radius=circular?.953:.974;
  function point(x,z,dy=0,metal=0,wall) {
    const h=lift(id,x,z);
    xyz.push(r.u0+.62+a*(x+1),height+h+dy,r.w0+.62+b*(z+1));
    // Carry the arabesques down the skirt by arc length.
    if(oval) {
      const k=hypot(x,z*squash)/radius;
      if(k>0 && k<1) {
        const f=.68+.32*Math.asin(k)*2/(PI*k);
        x*=f; z*=f;
      }
    }
    const s=turn===2?-x:turn===0?x:turn*z;
    const t=turn===2?-z:turn===0?z:-turn*x;
    if(wall) uv.push(...wall);
    else uv.push((left+width*.5+s*(width*.5-4))/2048,(top+depth*.5-t*(depth*.5-4))*1856/2048**2);
    tint.push(metal);
  }
  function grid(w,h,f) {
    const start=xyz.length/3;
    for(let j=0;j<=h;j++) for(let i=0;i<=w;i++) {
      f(i/w,j/h);
      if(i && j) {
        const k=start+j*(w+1)+i;
        indices.push(k-w-2,k-w-1,k,k,k-1,k-w-2);
      }
    }
  }
  const sectors=compact?56:88;
  if(oval) {
    // Make the eye and spring exact rings. Each ray continues over its pendentive to the wall.
    // Split each quarter at the corner, including for a round cupola in a long room.
    const corner=Math.atan(squash);
    function ray(s) {
      const f=s*8,j=Math.floor(f),t=f-j;
      return Math.floor(j/2)*PI/2+[corner*t,corner+(PI/2-corner)*t,(PI/2-corner)*t,PI/2-corner+corner*t][j%4];
    }
    const arc=(t,k)=>point(k*cos(t),k*sin(t)/squash);
    grid(sectors,n/2,(s,t)=>arc(ray(s),radius*sin(t*PI*.5)));
    grid(sectors,6,(s,t)=>{
      const angle=ray(s);
      const bound=1/max(abs(cos(angle)),abs(sin(angle)/squash));
      arc(angle,radius+(bound-radius)*t);
    });
  } else grid(m,n,(x,z)=>point(x*2-1,z*2-1));
  // Continue the paint down the lunettes to the cornice.
  for(const sign of [-1,1]) for(const along of [false,true]) {
    if(id==="bath" || id==="wardrobe" || (id==="studio" && along)) continue;
    grid(along?m:n,compact?2:4,(s,t)=>{
      const x=along?s*2-1:sign,z=along?sign:s*2-1;
      const h=lift(id,x,z);
      const u=.5+(s-.5)*.98, v=1-t;
      const start=id==="studio" || id==="stairs" ? .443 : 0;
      const end=id==="landing" ? .432 : 1;
      point(x,z,-t*(h+.034),-.22*t,[start+(end-start)*u,1-(5+v*min(181,h*136))/2048]);
    });
  }
  function rib(fn,count,w=.043) {
    grid(count,4,(t,j)=>{
      const [x,z]=fn(t), [p,q]=fn(t+.0001);
      const dx=(p-x)*a,dz=(q-z)*b, d=w*(j*2-1)/hypot(dx,dz);
      point(x+d*dz/a,z-d*dx/b,-.03-.059*sin(j*PI),[.37,.82,1.24,.73,.31][j*4]);
    });
  }
  const hoop=(u,v)=>grid(sectors,4,(t,j)=>{
    const x=u*cos(2*PI*t),z=v*sin(2*PI*t);
    const k=1+(j-.5)*.061/min(a*u,b*v);
    const dx=k*x,dz=k*z;
    point(dx,dz,lift(id,x,z)-lift(id,dx,dz)-.042-.046*sin(j*PI),[.32,.68,1.2,.64,.26][j*4]);
  });
  if(id==="landing") {
    // The arrises stop at the frames, clear of the three scenes.
    for(const x of [-2,0,2]) for(const i of [-1,1]) for(const j of [-1,1]) {
      rib(t=>[(x+i*(1-.158*t))/3,j*(1-.158*t)],n/3,.027);
    }
    for(const x of [-1/3,1/3]) rib(t=>[x,2*t-1],n,.061);
  } else if(id==="wardrobe") {
    rib(t=>[.096,t*1.82-.91],n);
    rib(t=>[.096+.812*t,.16],n/2,.034);
  } else if(id==="morning") {
    for(const z of [-.613,-.141]) rib(t=>[1.84*t-.92,z],n);
    rib(t=>[0,-.613-.301*t],n/3,.032);
  } else if(id==="stars") {
    hoop(.127,.101); hoop(.959,.764);
  } else if(id==="stairs") {
    hoop(.98,.98);
    // The well shares its ceiling page. Carry the clouds down between the piers and over the niche.
    for(const end of [true,false]) {
      const span=end?3.60:2.49, rise=end?5.73:2.46;
      const panel=(s,t,depth=0,leaf=0)=>{
        const u=end?r.u1-.154-depth:10.611+(.5-s)*span;
        const w=end?r.w0+b+.62+(s-.5)*span:r.w1-.139-depth;
        xyz.push(u,(end?3.47:6.77)+rise*t,w);
        uv.push((end?3+s*352:361+s*340)/2048,(1639+(1-t)*406)*1856/2048**2);
        tint.push(leaf);
      };
      grid(1,1,panel);
      // Mitre a narrow gilt fillet around the two painted fields.
      grid(4,4,(s,t)=>{
        const k=.034*t-.007, x=k/span, y=k/rise;
        const a=[-x,1+x,1+x,-x,-x], b=[-y,-y,1+y,1+y,-y];
        panel(a[4*s],b[4*s],.003+.022*sin(t*PI),[.3,.85,1.25,.68,.27][t*4]);
      });
    }
  } else if(id==="toilette") hoop(.98,.98);
  else if(id==="bath") for(const s of [-1,1]) rib(t=>[t*1.91-.955,s*.913],n,.025);
  else if(id==="studio") for(const s of [-1,1]) rib(t=>[t*1.94-.97,s*.953],n,.019);
  const g=keep(new T.BufferGeometry());
  g.setIndex(indices);
  g.setAttribute("position",new T.Float32BufferAttribute(xyz,3));
  g.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
  g.setAttribute("leaf",new T.Float32BufferAttribute(tint,1));
  g.computeVertexNormals();
  const mat=fresco(ctx,id,map);
  const coat=mat.onBeforeCompile, key=mat.customProgramCacheKey();
  mat.onBeforeCompile=(sh,renderer)=>{
    coat.call(mat,sh,renderer);
    sh.vertexShader="attribute float leaf; varying float flute;\n"+sh.vertexShader.replace(
      "#include <begin_vertex>","#include <begin_vertex>\n flute=leaf;");
    sh.fragmentShader="varying float flute;\n"+sh.fragmentShader.replace("#include <map_fragment>",`#include <map_fragment>
      if(flute>0.) diffuseColor.rgb=vec3(.97,.562,.148)*flute;
      else diffuseColor.rgb*=1.+flute;`);
  };
  mat.customProgramCacheKey=()=>key+"|vault";
  const mesh=new T.Mesh(g,mat);
  mesh.userData.sky=true;
  return mesh;
}

// The punched points run in a spiral inside the celestial chart and a narrow band around it.
export function pins(r) {
  const list=[],a=(r.u1-r.u0)/2-.62,b=(r.w1-r.w0)/2-.62;
  function add(x,z) {
    if(r.id==="stars" || r.id==="toilette") {
      const q=r.id==="stars"?hypot(x,1.255*z)/.953:hypot(x,z)/.974;
      if(q>0 && q<1) {
        let lo=q,hi=1;
        for(let j=0;j<12;j++) {
          const f=(lo+hi)/2;
          if(.68*f+.32*Math.asin(f)*2/PI<q) lo=f;
          else hi=f;
        }
        x*=lo/q; z*=lo/q;
      }
    }
    list.push([r.u0+.62+a*(x+1),r.height+lift(r.id,x,z)-.057,r.w0+.62+b*(z+1)]);
  }
  if(r.id==="stars") {
    const polar=(k,t)=>add(k*sin(t)/500,k*cos(t)/600);
    for(let i=0;i<454;i++) polar(420*sqrt((i+.5)/454),i*2.39996);
    for(let i=0;i<84;i++) add(.92*sin(i*PI/42),.728*cos(i*PI/42));
  } else {
    for(let i=0;i<170;i++) {
      const t=i*2.39996,k=.93*sqrt((i+.5)/170);
      add(k*cos(t),k*sin(t));
    }
  }
  return list;
}
