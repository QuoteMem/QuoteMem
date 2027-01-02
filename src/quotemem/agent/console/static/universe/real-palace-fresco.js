import * as T from "./three.js";

const {sin,cos,PI,acos,abs,max,min}=Math;
const turn=PI*2;
const originals=new WeakMap();
const finest=1024; // on a phone
const smallImage=blob=>createImageBitmap(blob,{resizeWidth:finest,resizeHeight:finest,resizeQuality:"high"});

export async function plate({compact,keep=x=>x},url) {
  const blob=await (await fetch(url)).blob();
  const image=compact?await smallImage(blob):await createImageBitmap(blob);
  const map=keep(new T.Texture(image));
  if(compact) { originals.set(map,blob); map.userData.compactSize=finest; }
  map.colorSpace=T.SRGBColorSpace;
  map.flipY=false;
  map.anisotropy=compact?2:4;
  map.needsUpdate=true;
  map.addEventListener("dispose",()=>map.image?.close());
  return map;
}

// The well and the stair are seen from both floors. For the private suites and the
// lower wings keep just the compressed page while away. Decode on the flight.
export function storeys(rooms,shared) {
  const pages=new Map();
  for(const room of rooms) for(const mesh of room.children) {
    if(!mesh.userData.sky) continue;
    const map=mesh.material.map;
    if(!originals.has(map)||map===shared) continue;
    const high=room.position.y>0;
    if(!pages.has(map)) pages.set(map,{map,high,uses:[]});
    const page=pages.get(map);
    if(page.high!==high) page.shared=true;
    page.uses.push(mesh);
  }
  const list=[...pages.values()].filter(page=>!page.shared);
  function show(page,want) {
    const {map,uses}=page;
    if(page.want===want) return;
    page.want=want;
    if(!want && map.image) {
      for(const mesh of uses) mesh.visible=false;
      map.dispose();
      map.image=null;
    } else if(want && !map.image && !page.loading) {
      page.loading=true;
      smallImage(originals.get(map)).then(image=>{
        page.loading=false;
        if(!page.want) return image.close();
        map.image=image;
        map.needsUpdate=true;
        for(const mesh of uses) mesh.visible=true;
      },()=>{page.loading=false;});
    }
  }
  return v=>{
    for(const page of list) show(page,v!=null && (page.high?v>2.55:v<6));
  };
}


// Along a cupola, s starts at the south meridian, t runs from the eye to the springing.
// For a rectangular vault they are plan fractions, west to east and north to south.
export function point(kind,d,s,t) {
  const {u=0,v=0,w=0,rise,radius,eye=0,bays=1,width,depth}=d;
  if(kind==="dome") {
    const a=turn*s,h=acos(eye/radius)*(1-t),r=radius*cos(h);
    return [u+r*sin(a),v+rise*sin(h),w+r*cos(a)];
  }
  const x=2*s-1,z=2*t-1;
  const long=width>=depth;
  const bay=2*(((long?s:t)*bays)%1)-1,cross=long?z:x;
  const l=bay**2,h=cross**2;
  // The intersection of two barrels leaves a sharp diagonal arris.
  const shape=kind==="groin"||kind==="ribbed"?min(l,h):kind==="cloister"?max(l,h):
    kind==="cove"?1-(1-l*l)*(1-h*h):l+h-l*h;
  const edge=max(x*x,z*z);
  const lift=rise*(1-shape)*(kind==="groin"?1-edge**10:1);
  return [u+x*width/2,v+lift-(d.skirt||0)*edge**8,w+z*depth/2];
}

export function patch(kind,d,painting,rect=[0,0,1,1],nx=16,ny=16,offset=0) {
  const uv=[],pos=[],faces=[],[s,t,x,y]=rect;
  const map=typeof painting==="function"?painting:(a,b)=>{
    const [l,h,w,k]=painting||[0,0,2048,2048];
    return [(l+2+a*(w-4))/2048,(h+2+b*(k-4))/2048];
  };
  // Lay additional rows across the leaves and the hollow on either side of a rib.
  const rows=Array.from({length:nx+1},(_,i)=>[i/nx,0]);
  // Put samples at the files of punched stars and tighten the turns at the springing.
  if(d.skirt) {
    for(const a of [.024*466/1656,.025]) rows.push([a,0],[1-a,0]);
    ny+=4;
  }
  for(const a of d.ribs||[]) {
    const width=.025*d.depth/d.width;
    for(let i=1;i<rows.length-1;i++) if(abs(rows[i][0]-a)<width) rows.splice(i--,1);
    for(const k of [-1,-.66,0,.66,1]) rows.push([a+k*width,.073*(1-k*k)]);
  }
  rows.sort((a,b)=>a[0]-b[0]);
  nx=rows.length-1;
  for(let j=0;j<=ny;j++) for(let i=0;i<=nx;i++) {
    const [a,lip]=rows[i],k=pos.length/3;
    const b=d.skirt?(j===1?.024:j===ny-1?.976:.5-.5*cos(PI*j/ny)):j/ny;
    const p=point(kind,d,s+(x-s)*a,t+(y-t)*b);
    p[1]-=offset+lip;
    pos.push(...p);
    uv.push(...map(a,b));
    if(i*j) {
      const q=k-nx-2;
      if((((i-.5)%ny)<ny/2)===(j-.5>ny/2)) faces.push(q,q+1,k-1,k-1,q+1,k);
      else faces.push(q,q+1,k,k,k-1,q);
    }
  }
  const g=new T.BufferGeometry();
  g.setAttribute("position",new T.Float32BufferAttribute(pos,3));
  g.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
  g.setIndex(faces);
  g.computeVertexNormals();
  return g;
}
export function shell(kind,d,painting) {
  const n=d.compact?8:16,b=d.bays||1;
  if(kind==="dome") return patch(kind,d,painting,undefined,n*6,n*2);
  return patch(kind,d,painting,undefined,d.width>=d.depth?n*b:n,d.width>=d.depth?n:n*b);
}

// Raised gesso under the leaf. A moving, broken reflection leaves the blue lime wash matt.
const bole=`
  vec3 wash=diffuseColor.rgb;
  float metal=smoothstep(.055,.35,min(wash.r-wash.b,(wash.g-wash.b)*1.65))*smoothstep(.21,.63,wash.r);
  metal*=smoothstep(.075,.27,wash.g-wash.b);
  vec2 pos=vMapUv*2048.;
  vec2 cell=floor(pos*.54);
  float grain=fract(sin(dot(cell,vec2(12.43,37.91)))*4179.41)-.5;
  float pit=1.-smoothstep(.07,.26,length(fract(pos*.29)-.5));
  vec3 eyeDir=normalize((frameInv*vec4(cameraPosition,1.)).xyz-palaceP);
  float relief=dFdx(metal)-dFdy(metal);
  float sweep=dot(eyeDir,vec3(1.9,.3,2.6))+dot(palaceP,vec3(.36,.13,.59));
  float gleam=pow(max(0.,cos(4.*sweep+.6*relief+.34*grain)),12.);
  float dusk=mood.z;
  vec3 bounce=mix(vec3(.48,.494,.56),vec3(.37,.205,.119),dusk);
  outgoingLight=outgoingLight*.64+wash*bounce*(1.-.78*mood.w);
  outgoingLight*=1.+.082*grain-.11*abs(relief);
  outgoingLight+=metal*vec3(.52,.42,.27)*pow(gleam,3.)*(1.-.64*mood.w);
  outgoingLight+=metal*vec3(1.,.69,.24)*(.16+.73*gleam+.35*relief+.13*grain-.21*pit)*(1.-.58*mood.w);
`;
// A small phosphorescence under the moving point lights survives at the distance of the floor.
const circlets=`
  float arcY=mod(pos.y,1024.);
  float dy=min(min(abs(arcY-108.),abs(arcY-271.)),min(abs(arcY-741.),abs(arcY-993.)));
  float count=arcY<187. || (arcY>486. && arcY<841.)?48.:40.;
  float arcX=vMapUv.x*count;
  float dx=(fract(arcX)-.5)*33.;
  float beat=sin(2.*mood.x+floor(arcX)*17.+floor(arcY*.02)*3.1);
  outgoingLight+=vec3(1.,.73,.36)*mood.w*(1.24+.71*beat)*exp(-.035*(dx*dx+dy*dy));
`;

export function fresco({keep=x=>x,mood},id,map,crown=false) {
  const m=keep(new T.MeshBasicMaterial({map,fog:false,side:T.DoubleSide}));
  m.userData.sky=true;
  m.userData.pictures=[map];
  mood.patch(m,id);
  const original=m.onBeforeCompile, key=m.customProgramCacheKey();
  m.onBeforeCompile=(sh,renderer)=>{
    original.call(m,sh,renderer);
    if(sh.uniforms.frameInv) sh.fragmentShader=sh.fragmentShader.replace("#include <opaque_fragment>",
      bole+(crown?circlets:"")+"\n#include <opaque_fragment>");
  };
  m.customProgramCacheKey=()=>key+(crown?"|circlets":"|gesso");
  return m;
}
// Page, rectangle, clockwise quarter-turn in plan, vault and rise.
export const books={
  music:[0,0,0,1016,770,1,"cove",.55],
  tea:[0,1024,0,1016,770,-1,"cloister",.51],
  bedroom:[0,0,778,1016,796,-1,"cove",.82],
  boudoir:[0,1024,778,1016,796,1,"cove",.94],
  gallery:[0,0,1582,1656,466,0,"groin",.51],
  vestibule:[1,0,0,2048,750,0,"cloister",.57],
  cabinet:[1,0,758,890,1260,-1,"cove",.53]
};
// Keep all of the punched points in the gilt borders, clear of faces.
export function studs(id) {
  const [,,,w,h]=books[id],d=.024*min(w,h);
  const n=Math.round(95*(w-2*d)/(w+h-4*d)),out=[];
  for(let i=0;i<95;i++) {
    const x=i<n?(i+.5)/n*(w-2*d)+d:w-d;
    const y=i<n?d:(i-n+.5)/(95-n)*(h-2*d)+d;
    out.push([x/w,y/h],[1-x/w,1-y/h]);
  }
  return out;
}
export function divisions(id) {
  return id==="gallery"?[1/3,2/3]:id==="vestibule"?[.29,.71]:[];
}
function panel(r) {
  const [page,l,h,x,z,q,kind,rise]=books[r.id];
  const skirt=r.id==="gallery"?.372:0, trim=skirt?.32:1.59;
  const sizes={skirt,u:(r.u0+r.u1)/2,w:(r.w0+r.w1)/2,v:r.height-.025,rise,width:r.u1-r.u0-trim,
    depth:r.w1-r.w0-trim,ribs:divisions(r.id),bays:r.id==="gallery"?3:1};
  function spin(s,t,k) {
    const i=(k+4)%4;
    return [[s,1-t,1-s,t][i],[t,s,1-t,1-s][i]];
  }
  function paint(a,b) {
    const [s,t]=spin(a,b,-q);
    return [(l+2+(1-s)*(x-4))/2048,(h+2+t*(z-4))/2048];
  }
  return {page,kind,sizes,paint,place:(s,t)=>point(kind,sizes,...spin(1-s,t,q))};
}

export function starlight(r) {
  if(r.id==="salon") return sparks(cupola);
  if(!books[r.id]) return [];
  const list=[],p=panel(r);
  for(const [s,t] of studs(r.id)) {
    const [u,v,w]=p.place(s,t);
    list.push([u,v-.042,w]);
  }
  return list;
}

export function ground(ctx,r,maps) {
  const {kind,sizes,paint,page}=panel(r);
  sizes.compact=ctx.compact;
  const mesh=new T.Mesh(ctx.keep(shell(kind,sizes,paint)),fresco(ctx,r.id,maps[page]));
  mesh.userData.sky=true;
  return mesh;
}

// Half a turn occupies a full sheet width. One strip down each long edge
// keeps the two halves separate when the mip pyramid is sampled obliquely.
const cupola={u:0,w:3.55,v:11.6,radius:5,rise:4.7,eye:.8};
const girdles=[[108,96],[271,80],[741,96],[993,80]];
function sparks(d) {
  const out=[];
  for(const [h,n] of girdles) for(let i=0;i<n;i++) {
    const s=.5-(i+.5)/n,t=h/1024;
    const [u,v,w]=point("dome",d,s,t);
    const angle=acos(d.eye/d.radius)*(1-t);
    out.push([u-.048*sin(turn*s)*cos(angle),v-.048*sin(angle),w-.048*cos(turn*s)*cos(angle)]);
  }
  return out;
}
function heaven(d,compact) {
  const n=compact?24:60, faces=[],pos=[],uv=[];
  const stops=[0,24,48,78,94,99,108,117,123,144,171,200,226,246,254,271,288,297,
    322,348,377,406,435,464,493,522,551,580,609,638,666,695,716,723,741,759,766,792,
    818,844,870,896,922,948,961,968,993,1017,1024];
  for(let page=0;page<2;page++) for(const y of stops) {
    const t=y/1024, h=acos(d.eye/d.radius)*(1-t);
    const roll=girdles.some(([a])=>a===y)?.027:0;
    const r=(d.radius-roll)*cos(h), v=d.v+(d.rise-roll)*sin(h);
    for(let j=0;j<=n;j++) {
      const a=PI*(1-page-j/n),i=pos.length/3;
      pos.push(d.u+r*sin(a),v,d.w+r*cos(a));
      uv.push(j/n,(1024*page+max(2,min(1022,y)))/2048);
      if(j && y) faces.push(i-n-2,i,i-n-1,i,i-n-2,i-1);
    }
  }
  const g=new T.BufferGeometry();
  g.setAttribute("position",new T.Float32BufferAttribute(pos,3));
  g.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
  g.setIndex(faces);
  g.computeVertexNormals();
  return g;
}
// A corner field occupies eight gores. The hem follows the rectangular cornice.
export function galleryPaint({u,w,radius,v}=cupola) {
  const edgeAt=a=>min(6.02/abs(sin(a)),5.28/abs(cos(a)));
  const pos=[],uv=[],index=[];
  function vertex(a,r,y,s,t) {
    pos.push(u+r*sin(a),y,w+r*cos(a));
    uv.push(s/2048,t/2048);
  }
  function join() {
    const i=pos.length/3-4;
    index.push(i,i+1,i+2,i+1,i+3,i+2);
  }
  function panel(x,z,dx,dz,bottom,top,left,y,width,height) {
    for(const side of [-.5,.5]) for(const h of [0,1]) {
      pos.push(x+dx*side,bottom+h*(top-bottom),z+dz*side);
      uv.push((left+(side+.5)*width)/2048,(y+height*(1-h))/2048);
    }
    join();
  }
  for(const sign of [-1,1]) {
    for(const [i,z] of [-.32,2.37,6.71].entries()) {
      const width=i?1.54:1.99;
      const id=sign<0?i:i+3;
      panel(5.956*sign,z,0,sign*width,6.82,8.805,1753,763+id*178,280,164);
    }
    panel(sign*5.968,4.5,0,sign*1.65,9.084,9.622,907+(sign<0?0:277),1666,269,49);
    for(const z of [-.32,2.37,6.71]) {
      const width=z<0?1.99:1.54;
      panel(5.956*sign,z,0,sign*width,6.46,6.82,908,1726,824,100);
    }
  }
  for(let j=0;j<3;j++) panel((j-1)*3.69,-1.68,3.19,0,9.044,9.702,907+277*j,1601,269,56);

  for(let i=0;i<96;i++) {
    const q=Math.floor(i/24),step=i%8;
    const begin=q%2?7:9,local=i%24;
    const centre=local>=begin && local<begin+8;
    // Project on a plane tangent to the drum. Mapping the four corners of
    // each gore separately folds the drapery where the two walls meet.
    // Reserve the finest part of each plate for faces and books. Split the
    // slope at one latitude so that the foreshortened hem uses fewer texels.
    const rows=centre?2:1;
    for(let k=0;k<rows;k++) {
      for(let j=0;j<=1;j++) {
        const a=turn*(i+j)/96,edge=edgeAt(a),angle=(local+j-begin-4)*turn/96;
        const right=local>=begin+8;
        const x=1-(local+j-(right?begin+8:0))/(right?16-begin:begin);
        const across=q%2===Number(right)?x:1-x;
        const top=(radius*cos(angle)-4.81)/3.46,base=(edge*cos(angle)-4.58)/3.46;
        for(const h of [k,k+1]) {
          const f=h===rows?1:h===0?0:(.43-top)/(base-top);
          const r=radius+(edge-radius)*f;
          const d=-r*sin(angle)/3.49,row=top+(base-top)*f;
          const col=.5+Math.sign(d)*min(1.34*abs(d),.1+.8*abs(d));
          const s=centre?909+420*(q%2)+404*col:908+824*across;
          const t=centre?763+420*(q>>1)+404*min(1.4*row,.301+.7*row):1726+100*f;
          vertex(a,r,v-1.147-.55*f,s,t);
        }
      }
      join();
    }
    // The archivolt drops into the same shoulders as the radial fillets.
    if(centre) {
      const sections=[[-.072,-.044,.01,.029,1680],[-.044,0,.029,.065,1674],[0,.03,.065,.011,1669]];
      for(let k=0;k<3;k++) for(const [lo,hi,rise,fall,tint] of sections) {
        for(let j=0;j<=1;j++) {
          const f=(k+j)/3,a=turn*(i+f)/96,run=edgeAt(a)-radius;
          const d=.078+.323*((local+f-begin-4)/4)**4;
          function mould(r,down) {
            vertex(a,radius+r,v-1.147-.55*r/run-down,1555,tint);
          }
          mould(d+lo,rise);
          mould(d+hi,fall);
        }
        join();
      }
    }
    // Two rolled gilt fillets at the junction of the painting and its wings.
    if(local===begin || local===begin+8) {
      const a=turn*i/96;
      for(const sign of [-1,1]) {
        for(const d of [0,.011*sign]) for(const hem of [0,1]) {
          vertex(a+d,hem?edgeAt(a+d):radius,v-1.147-.55*hem-(d?.008:.073),d?912:911,818);
        }
        join();
      }
    }

    // The underside follows the same 96 chords as the well. Repeat the drum's gold
    // files around the reveal. The shells outside this border are carved.
    for(let j=0;j<=1;j++) {
      const a=turn*(i+j)/96,l=1364+662*(i%3+j)/3;
      vertex(a,3.879,5.748,l,1909);
      vertex(a,3.879,5.915,l,1959);
    }
    join();
    for(let j=0;j<=1;j++) {
      const a=turn*(i+j)/96,l=1364+662*(i%6+j)/6;
      vertex(a,3.9,5.58,l,1845);
      vertex(a,4.32,5.58,l,2023);
    }
    join();
    if(!step||step===7) continue;
    for(let j=0;j<=1;j++) {
      const a=turn*(i+j)/96,l=909+434*(step+j-1)/6;
      vertex(a,radius-.014,v-.117,l,1842);
      vertex(a,radius-.014,v-1.16,l,2028);
    }
    join();
  }
  const g=new T.BufferGeometry();
  g.setAttribute("position",new T.Float32BufferAttribute(pos,3));
  g.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
  g.setIndex(index);
  g.computeVertexNormals();
  return g;
}
const booksByRoom=new WeakMap();
export function psalter(ctx) {
  if(!booksByRoom.has(ctx.mood)) {
    booksByRoom.set(ctx.mood,plate(ctx,new URL("real-palace-garden-book.webp",import.meta.url)));
  }
  return booksByRoom.get(ctx.mood);
}

export async function dome(ctx,d=cupola) {
  const [map,book]=await Promise.all([plate(ctx,new URL("real-palace-paradise.webp",import.meta.url)),psalter(ctx)]);
  return ctx.work(()=>{
    const mesh=new T.Mesh(ctx.keep(heaven(d,ctx.compact)),fresco(ctx,"salon",map,true));
    const drum=new T.Mesh(ctx.keep(galleryPaint(d)),fresco(ctx,"salon",book));
    drum.userData.sky=true;
    mesh.add(drum);
    mesh.userData.sky=true;
    return mesh;
  });
}
