/* Dress forms in the windows, folded skirts on the rails. A loan empties its
   place until the shop returns it, including when another piece takes its slot. */
import * as T from "./three.js";
import { mergeGeometries } from "./three-buffer-geometry-utils.js";
import { headdress, tuck } from "./real-palace-jewels.js";
import { t } from "./i18n.js";
import { collection, gown, sewing, displayed, hanging, sampler, embroider } from "./real-palace-silk.js";

const { PI, sin, cos, abs, min, max, hypot } = Math, tau=2*PI;
const bone=0xffeed8, bronze=0xa86f3c, gold=0xe4b666, berry=0x9f142c;
const metal=[9,57,143,0], satin=[3,83,13,112], crystal=[9,34,92,0];
const pair=[-1,1];
const locate=(g,x,y,z,angle=0)=>g.rotateY(angle).translate(x,y,z);

// Pool the shade close to a foot, with a longer lobe under a train.
function shadow(k,x,y,z,w,d,train=0,weight=1) {
  k.panel(16,3,(a,t)=>{
    const r=.001+.999*(1-(1-t)**1.72), f=cos(a);
    return [x+w*r*sin(a),y,z+r*(f*d-train*max(0,-f)**3),1-weight*(1-t*t)];
  },0,satin,true,-1,[1,1,6]);
}

function turned(k,x,z,profile,c,mat=metal,n=16) {
  for(let j=2;j<profile.length;j+=2) {
    const i=j-2;
    k.panel(n,1,(a,t)=>{
      const r=profile[i+1+2*t];
      return [x+r*sin(a),profile[i+2*t],z+r*cos(a)];
    },c,mat);
  }
}
function thread(k,f,r,c,n=12) {
  const v=new T.Vector3(), X=v.clone(), Y=v.clone(), along=v.clone();
  const frames=Array.from({length:n+1},(_,i)=>{
    const u=i/n, p=new T.Vector3(...f(u));
    along.set(...f(min(1,u+.001))).sub(v.set(...f(max(0,u-.001)))).normalize();
    X.crossVectors(along,abs(along.z)>.96 ? v.set(0,1,0) : v.set(0,0,1)).normalize();
    Y.crossVectors(along,X).normalize();
    return [p,X.clone(),Y.clone()];
  });
  k.panel(5,n,(a,t)=>{
    const [p,b,h]=frames[Math.round(t*n)];
    return v.copy(p).addScaledVector(b,r*cos(a)).addScaledVector(h,r*sin(a)).toArray();
  },c,metal);
}
// The eyes and the mouth are painted on the same profiles as the carving.
function portrait(k,low,i) {
  const ivory=[9,144,0,0], hair=[0x733c22,0xc48945,0x482524,0x914422][i%4];
  // Height, half width, depth, centre and projection of the nose in mm.
  const face=[[1699,15,21,0],[1652,82,104,-1],[1611,82,106,1,2],[1593,80,104,1,7],
    [1579,78,101,4,13],[1568,73,95,8,20],[1561,69,90,12,4],[1550,62,81,19],
    [1537,49,68,28],[1521,30,48,42],[1514,1,1,64]];
  function cheek(x,[,w,d,z,h=0],f) {
    return z+f*d+max(f,0)*h/(1+(x*.09)**2);
  }
  k.panel(low?20:32,face.length-1,(a,t)=>{
    const row=face[Math.round(t*(face.length-1))], u=a-.49*sin(a), x=row[1]*sin(u);
    return [x*.001,row[0]*.001,.001*cheek(x,row,cos(u)),1-.21*t**6];
  },(a,t)=>{
    const f=cos(a-.49*sin(a));
    if(t===.4 && f>.66 && f<.94) return 0xffc6a7;
    if(t===.6 && f>.96) return 0xeab99b;
    return bone;
  },ivory);
  function paint(edge,c) {
    k.panel(10,1,(a,t)=>{
      const [x,y]=edge(a/tau,t);
      const j=face.findIndex(row=>row[0]<=y), p=face[j-1], q=face[j];
      const at=row=>cheek(x,row,Math.sqrt(1-(x/row[1])**2));
      const z=at(p)+(at(q)-at(p))*(p[0]-y)/(p[0]-q[0]);
      return [x*.001,y*.001,(z+1)*.001];
    },c,ivory,false);
  }
  for(const s of pair) {
    paint((u,t)=>[s*(14+46*u),1607+7*sin(PI*u)-6*u-t*4*(1-u)],0x6b3724);
    paint((u,t)=>[s*(16+41*u),1592+4*u-(5+4*t)*sin(PI*u)],0x391a19);
  }
  paint((u,t)=>[36*u-18,1545+(3-9*t-2*cos(4*PI*u))*sin(PI*u)],0xb34139);
  // Sweep a fluted cap from the centre parting back to the nape.
  const n=low?24:40;
  k.panel(n,low?6:9,(a,t)=>{
    const f=max(0,cos(a)), line=-.67+.78*f+.18*abs(sin(2*a))*f;
    const u=a+.71*sin(a)*(1-t), v=1.56*(1-t)+line*t, crest=cos(n*.5*a);
    const r=cos(v)*(.093+.002*crest);
    return [r*sin(u),1.625+.104*sin(v)-.17*r*max(0,-cos(u)),1.218*r*cos(u),.88+.12*crest];
  },hair,satin);
}
function dressForm(k,low,i) {
  turned(k,0,0,[.004,.24,.029,.24,.041,.198,.058,.119,.105,.059,.158,.027,
    .91,.024,.98,.066,1.38,.045],0x783e29);
  for (const [y,r] of [[.027,.237],[.059,.12],[.143,.044]]) {
    turned(k,0,0,[y,r,y+.009,r+.002],gold);
  }
  // Keep the linen below low necklines.
  k.panel(16,7,(a,t)=>{
    const r=.079+.024*cos(t*PI)**2;
    return [sin(a)*r,1.393-t*.514,.62*r*cos(a)];
  },0xc58e5b);
  k.gem([0,1.378,0],.105,bone,.07,.072,16,6);
  turned(k,0,0,[1.394,.065,1.467,.05,1.504,.046,1.554,.05],bone,satin);
  portrait(k,low,i);
  shadow(k,0,.003,0,.367,.367);
}

function shoe(low) {
  const k=sewing(), n=low?16:32;
  // The sole extends in a point past the toes and curls up off the ground.
  function vamp(a,t,p=0) {
    const f=cos(a), nose=max(0,f)**6, round=sin(t*PI);
    const x=sin(a)*(.052+.009*round-.018*nose*(1-t)+p);
    const y=.012+.044*nose*(1-t)+t*(.089-.015*f)+.019*round*(1-f);
    const z=(.055+.126*f+.111*nose)*(1-t)+.06*f*t;
    return [x,y,z];
  }
  k.panel(n,low?4:8,vamp,0xd98827,satin,true,49,[6,2,5]);
  k.panel(n,1,(a,t)=>vamp(a,.88+t*.12,.002),berry,satin,true,50,[13,1]);
  k.panel(n,1,(a,t)=>{
    const [x,y,z]=vamp(a,0);
    return [x,y-.012*t,z];
  },bronze,metal);
  k.panel(n,1,(a,t)=>{
    const [x,y,z]=vamp(a,0);
    return [x*t,(y-.012)*t,z*t];
  },0x602c20);
  k.panel(n,1,(a,t)=>[sin(a)*(.051-.009*t),.098-.062*t-.015*cos(a),(.06-.015*t)*cos(a)],berry,satin);
  k.gem([0,.032,0],.044,berry,.009,.044,low?8:16,3,satin);
  const at=vamp(0,.64);
  for(let i=0;i<6;i++) {
    const a=i*PI/3;
    k.gem([.013*sin(a),at[1]+.001,at[2]+.014*cos(a)],.006,bone,.006,.006,4,2);
  }
  k.gem(at,.011,gold,.01,.013,8,3,metal);
  k.gem([0,at[1]+.007,at[2]],.007,berry,.007,.009,6,3,crystal);
  return k.finish();
}

function headpiece(i,ground,facing,stone) {
  const d={i,ground,facing,stone,braid:gold,cut:Math.floor(i/4)};
  return {place:"head",wearer:"any",tuck,make(body,{ low }) {
    return [{geometry:headdress(d,body,low,!body),bone:"Head"}];
  }};
}
export const accessories = {
  crown:headpiece(8,0x8c082b,0x731335,0x147373),
  hennin:headpiece(16,0x251757,0x351739,0x9ee9f1),
  chaplet:headpiece(21,0xcb3667,0x417557,0xd72355),
  shoes:{place:"feet",wearer:"any",
    covers(x,y,z,limb,body) {
      return /Foot|Toe/.test(limb) || /Calf/.test(limb) && y<body.joint("L_Foot")[1]-.018;
    },
    make(body,{ low }) {
      return ["L","R"].map(s=>{
        const [x,y,z]=body.joint(s+"_Foot"), toe=body.joint(s+"_Toe0");
        const size=min(1.16,max(.74,(toe[2]-z)/.131)), angle=Math.atan2(toe[0]-x,toe[2]-z);
        const cut=body.girth(y*1.13,[s+"_Calf",s+"_Foot"]);
        const width=max(size,min(1.36,(cut?.[1]||0)/.049));
        const geometry=locate(shoe(low).scale(width,y/.09,size),x,0,z,angle);
        return {geometry,limbs:[s+"_Foot",s+"_Toe0"]};
      });
    }},
};

// The padded rests are fixed to the display. A piece may be taken away.
function consoleTable() {
  const k=sewing();
  shadow(k,0,.003,0,1.1,.547,0,.65);
  for(const s of pair) for(const q of pair) {
    const x=s*.62,z=q*.21;
    shadow(k,x,.004,z,.096,.096);
    turned(k,x,z,[.01,.022,.044,.033,.11,.023,.6,.042,.64,.057,.72,.047],bronze,metal,10);
    k.gem([x,.07,z],.026,gold,.034,.026,7,4);
  }
  for(const [y,r,h,c] of [[.683,.9,.063,gold],[.739,.94,.04,berry],[.778,.938,.012,gold],[.79,.94,.039,bone]]) {
    k.panel(40,1,(a,t)=>[r*sin(a),y+t*h,r*.42*cos(a)],c,satin,true,c===berry?44:-1,[24,1]);
  }
  k.panel(40,1,(a,t)=>[.94*t*sin(a),.829,.395*t*cos(a)],bone);
  for(let i=0;i<3;i++) {
    const x=(i-1.5)*.45;
    shadow(k,x,.83,0,.177,.155);
    turned(k,x,0,[.83,.11,.845,.112,.845,.074,.877,.074],gold);
    k.gem([x,.874,0],.105,0x671335,.048,.121,20,6,satin);
  }
  shadow(k,.675,.83,0,.203,.227);
  k.gem([.675,.839,0],.17,0x671335,.019,.196,24,5,satin);
  return k.finish();
}

// A cassone. The painted lid leans back on two hinges.
function chest() {
  const k=sewing(), blue=0x162849, oak=0x7e3425;
  shadow(k,0,.004,0,.742,.498);
  const panel=(x,y,z,w,h,c,tile=-1,n=1)=>{
    k.panel(1,1,(a,t)=>[x+(a/PI-1)*w/2,y+(.5-t)*h,z],c,satin,false,tile,[n,1]);
  };
  function board(x,y,z,w,h,d,c) {
    for(const s of pair) {
      panel(x,y,z+s*d/2,w,h,c);
      k.panel(1,1,(a,t)=>[x+s*w/2,y+(.5-t)*h,z+d/2*(a/PI-1)],c,satin,false);
      k.panel(1,1,(a,t)=>[x+w/2*(a/PI-1),y+s*h/2,z+d*(.5-t)],c,satin,false);
    }
  }
  board(0,.24,0,.963,.336,.498,oak);
  for(const s of pair) {
    for(const t of pair) turned(k,s*.416,t*.186,[0,.036,.036,.054,.091,.034],gold,metal,10);
    board(s*.451,.24,0,.039,.344,.516,gold);
    for(const y of [.151,.33]) k.gem([s*.452,y,.257],.018,berry,.018,.017,6,3,crystal);
  }
  for(const y of [.08,.414]) board(0,y,0,1,.036,.537,gold);
  for(let j=-1;j<=1;j++) {
    const x=.277*j;
    panel(x,.245,.251,.275,.272,gold);
    panel(x,.245,.253,.248,.246,j?blue:berry);
    panel(x,.245,.255,.218,.218,bone,j?57:56);
  }
  const hinge=(u,t,z)=>[u,.414+t*.496,-.252-.09*t+z];
  k.panel(1,1,(a,t)=>hinge((a/PI-1)*.489,t,0),blue,satin,false,44,[3,1]);
  k.panel(1,1,(a,t)=>hinge((a/PI-1)*.489,t,-.033),oak,satin,false,40,[3,1]);
  for(const s of pair) {
    k.panel(1,1,(a,t)=>hinge(s*.489,t,-.033*a/tau),gold,metal,false);
    k.panel(1,1,(a,t)=>hinge(s*(.454+.035*a/tau),t,.004),gold,metal,false);
    k.panel(1,1,(a,t)=>hinge(.489*(a/PI-1),.5+s*.5,-.033*t),gold,metal,false);
  }
  k.gem([-.079,.432,-.03],.389,berry,.076,.229,24,8,satin);
  for(const s of pair) {
    const fold=(a,t)=>{
      const u=a/PI-1, wave=.016*sin(13*u+4*t);
      return [.249*s+u*(.131+.042*t)+.028*sin(t*6),.532-max(0,t-.5)*.839+wave+.025*s,
        -.17+min(.51,t)*.908+.019*t+wave,.87+7*wave];
    };
    const c=s===1?0x096068:0x961831, tile=s===1?19:20;
    k.panel(18,12,fold,c,satin,false,tile,[1,3]);
    k.panel(18,1,(a,t)=>fold(a,1+.076*t),c,satin,false,tile+24,[3,1]);
  }
  return k.finish();
}

function hanger(turn) {
  const k=sewing();
  shadow(k,0,-1.927,0,.16,.41,0,.6);
  // The yoke turns freely under a hook resting across the rod.
  thread(k,t=>{
    const a=PI*1.5*t, r=.036*cos(a);
    return [-sin(turn)*r,.036*sin(a)-.01,cos(turn)*r];
  },.006,bronze,9);
  thread(k,t=>[0,-.046-.109*t,0],.007,gold,1);
  thread(k,t=>[0,-.147-.09*abs(2*t-1),.48*t-.24],.015,bronze,4);
  return k.finish();
}

function tapers(low,triple) {
  const k=sewing(), n=low?8:12, arms=triple?[0,...pair]:[0];
  shadow(k,0,.003,0,.164,.164);
  turned(k,0,0,[0,.112,.04,.104,.057,.065,.129,.021,.181,.041,.208,.019,.91,.015,.972,.039,
    .996,.039,1.052,.016,1.104,.017],bronze,metal,n);
  const height=s=>s ? 1.015:1.104;
  for(const s of arms) {
    const x=.128*s, y=height(s);
    if(s) thread(k,t=>[x*sin(1.57*t),.889+.126*t-.06*sin(PI*t),0],.011,gold,6);
    turned(k,x,0,[y-.016,.019,y+.027,.063,y+.037,.063,y+.04,.023],bronze,metal,n);
    const h=y+.245;
    turned(k,x,0,[y+.039,.025,h,.02,h+.004,.002],bone,satin,8);
    k.panel(6,4,(a,t)=>{
      const r=.016*sin(PI*t**.68);
      return [x+r*sin(a)+.009*t*t,h+t*.067,r*cos(a)];
    },bone,satin,true,-1,[1,1,12]);
  }
  // Let the wax write its depth before the transparent light around it.
  for(const s of arms) {
    const x=.128*s,h=height(s)+.245;
    for(const side of pair) k.panel(10,4,(a,t)=>{
      const w=.147*t*cos(a);
      return [x+w,h+.027+.178*t*sin(a),w*side,.33*(1-t)**4];
    },gold,satin,true,-1,[1,1,12]);
  }
  return k.finish();
}

function finish(m,pattern,mood) {
  mood?.patch(m,"wardrobe");
  return embroider(m,pattern);
}

// A spiral of little four-point stars closes in, then lifts away.
function light(keep) {
  const pos=[],index=[];
  for(let j=0;j<78;j++) {
    const r=j%3 ? .023 : .046, f=j*2.4, x=.615*sin(f), z=.615*cos(f), y=j/43;
    const n=pos.length/3;
    pos.push(x,y,z);
    for(let i=0;i<8;i++){
      const a=i*PI/4, w=r*sin(a)*(i%2 ? .26 : 1);
      pos.push(x+w*cos(f),y+r*cos(a)*(i%2 ? .33 : 1.6),z-w*sin(f));
      index.push(n,n+1+i,n+1+(i+1)%8);
    }
  }
  const g=new T.BufferGeometry();
  g.setAttribute("position",new T.Float32BufferAttribute(pos,3)); g.setIndex(index);
  const m=new T.MeshBasicMaterial({color:0xffdf9d,side:T.DoubleSide,transparent:true,blending:T.AdditiveBlending,
    toneMapped:false,depthWrite:false});
  const spark=new T.Mesh(keep(g),keep(m));
  spark.visible=false;
  return spark;
}

export function createGowns(plan,{mood,compact,keep=x=>x,work=f=>f(),bring=()=>{},figures,tried}={}) {
  const group=new T.Group(), solids=[], screens=[], places=[], {dais,rails}=plan;
  group.name="gowns"; group.visible=false;
  const floor=dais.v, spark=light(keep);
  group.add(spark);
  const forms=[
    [-17.26,5.71,PI],[-20.28,2.91,1.46],[-18.42,5.98,2.94],[-16.08,5.86,-2.99],
    [-14.72,6.04,-2.64],[-14.86,1.28,-1.87],[-19.42,5.51,2.9],[-15.11,4.59,-1.88],
  ];
  const table=[-17.36,3.57], coffer=[-16.03,3.78];
  const lamps=[[-17.82,6.74],[-16.72,6.78],[-15.31,6.7],[-19.09,6.71],
    [-20.06,6.43],[-14.19,5.37],[-20.67,3.85],[-14.27,.45]];
  function obstacle(u,w,hu,hw,top,wide=hu,deep=hw) {
    solids.push({u,v:floor,w,hu,hw,top});
    screens.push({u,v:floor,w,hu:wide,hw:deep,hv:top/2});
  }
  for(const [u,w] of forms) obstacle(u,w,.34,.32,1.66,.245,.24);
  obstacle(...table,.88,.338,.936);
  obstacle(...coffer,.484,.295,.914);
  // A slender standard stops a walker without cutting away the camera.
  for(const [u,w] of lamps) solids.push({u,v:floor,w,hu:.11,hw:.11,top:1.42});
  let loaded=false, pending=false, age=1, failed=null, reduced=false, material;
  const fittings=Object.keys(accessories);
  function mesh(parts) {
    const g=mergeGeometries(parts);
    const o=new T.Mesh(keep(g),material);
    group.add(o);
    return o;
  }
  function offer(id,u,w,r,show) {
    places.push({id,u,w,r,show,here:true});
  }
  function stock() {
    for(const p of places) {
      const here=!figures?.on(p.id);
      if(here!==p.here) { p.here=here; p.show(here); }
    }
  }
  async function build() {
    const pattern=await work(()=>sampler(keep,compact));
    const list=Object.fromEntries(collection.map(d=>[d.id,gown(d,pattern,{group,plan})]));
    const trim=list[collection[0].id].trim;
    for(const id of fittings) list[id]={...accessories[id],trim};
    const fitted=figures?.prepare(list,[trim]);
    const furniture=[];
    material=keep(new T.MeshStandardMaterial({vertexColors:true,side:T.DoubleSide,fog:false}));
    for(const [i,[u,w,a]] of forms.entries()) {
      await work(()=>{
        const d=collection[i], form=sewing(), pool=sewing();
        dressForm(form,compact,i);
        furniture.push(locate(form.finish(),u,floor,w,a));
        shadow(pool,0,.001,0,d.width+.19,d.depth+.18,d.train);
        const item=mesh([pool.finish(),...displayed(d,compact)].map(g=>locate(g,u,floor+.004,w,a)));
        item.name=d.id;
        offer(d.id,u+.16*sin(a),w+.16*cos(a),1.12,shown=>{ item.visible=shown; });
      });
    }
    await work(()=>{
      mood?.room?.("wardrobe")?.uniforms.tapers.value.set(...lamps[0],...lamps[1]);
      const tall=tapers(compact,true), single=tapers(compact,false);
      for(const [i,[u,w]] of lamps.entries()) furniture.push(locate((i<2?tall:single).clone(),u,floor,w));
    });
    // A single indexed draw per cabinet. On loan just that interval becomes
    // degenerate, leaving the hook in its place among the other dresses.
    let next=forms.length;
    for(const [i,{u,v,w,length,turn}] of rails.entries()) {
      const n=i ? collection.length-next : 10, parts=[], spans=[];
      for(let j=0;j<n;j++) {
        await work(()=>{
          const d=collection[next++], x=length*((j+.5)/n-.5);
          const a=u+x*cos(turn), b=w-x*sin(turn);
          // Fan the two banks toward the aisle. Mirror the folds to keep
          // the long sleeve on the inside and the train in view.
          const side=x>0 ? 1:-1, angle=side*((i ? .41:.26)-.12*(2*x/length)**2), yaw=turn+angle;
          furniture.push(locate(hanger(angle),a,v,b,yaw));
          const g=locate(hanging(d,compact).scale(-side,1.14,1),a,v-1.907,b,yaw);
          if(side>0) g.index.array.reverse();
          parts.push(g);
          spans.push({id:d.id,a,b,count:g.index.count});
        });
      }
      const rail=mesh(parts), index=rail.geometry.index, full=index.array.slice();
      rail.name="rail";
      let cursor=0;
      for(const {id,a,b,count} of spans) {
        const offset=cursor;
        offer(id,a+.64*sin(turn),b+.64*cos(turn),1.05,shown=>{
          if(shown) index.array.set(full.subarray(offset,offset+count),offset);
          else index.array.fill(0,offset,offset+count);
          index.needsUpdate=true;
        });
        cursor+=count;
      }
    }
    await work(()=>{
      furniture.push(locate(consoleTable(),table[0],floor,table[1]),locate(chest(),coffer[0],floor,coffer[1],PI-.094));
      mesh(furniture).name="forms";
    });
    for(const [i,id] of fittings.entries()) {
      await work(()=>{
        const u=table[0]+(i-1.5)*.45,w=table[1];
        const parts=id==="shoes" ? pair.map(s=>locate(shoe(compact),.074*s,.021,.101,PI-.119*s))
          : [accessories[id].make(null,{low:compact})[0].geometry.translate(0,-1.575,0).rotateY(PI)];
        const obj=mesh(parts.map(g=>locate(g,u,floor+.832,w)));
        obj.name=id;
        offer(id,u,w,1.06,shown=>{obj.visible=shown;});
      });
    }
    finish(material,pattern,mood);
    material.userData.pictures=Object.values(pattern||{});
    const [,samples]=await Promise.all([bring(group),fitted]);
    stock();
    loaded=true;
    return samples;
  }
  function step(dt,{viewer,reduced:still}) {
    reduced=still;
    group.visible=loaded && (mood?.room?.("wardrobe")?.hall?.visible ??
      (viewer.v>floor-.25 && viewer.u< -10 && viewer.w> -5));
    if (!group.visible) return;
    stock();
    age+=dt;
    spark.visible=!still && age<.72;
    if(spark.visible) {
      const t=age/.72, f=sin(t*PI);
      spark.material.opacity=f;
      spark.scale.set(.64+.5*f,1,.64+.5*f);
      spark.rotation.y=t*4;
      spark.position.y=floor-.24+t*.71;
    }
  }
  function action(u,v,w,person=figures?.person) {
    if (!figures || !loaded || abs(v-floor)>.29) return null;
    let id, dist=Infinity;
    const cycle=hypot(u-dais.u,w-dais.w)<=dais.radius;
    if(cycle) {
      const i=collection.findIndex(d=>figures.on(d.id));
      id=collection[(i+1)%collection.length].id;
    } else {
      for(const p of places) {
        const delta=hypot(p.u-u,p.w-w);
        if(delta<p.r && delta<dist) { dist=delta; id=p.id; }
      }
    }
    if (id!==failed) failed=null;
    if (!id) return null;
    const back=figures.on(id), fits=back || (id!==failed && figures.fits(id,person));
    const kind=back ? "gownBack" : fits ? "gownTry" : "gownFit";
    return {kind,beside:cycle ? .96 : .48,label:()=>t("real.gown."+id),use(){
      if(pending || !fits) return;
      failed=null;
      age=reduced ? 1 : 0;
      spark.position.set(u,floor,w);
      if(back) { figures.off(id); stock(); return; }
      pending=true;
      figures.put(person,id).then(ok=>{ if(!ok) failed=id; else tried?.(); },()=>{ failed=id; })
        .finally(()=>{ pending=false; stock(); });
    }};
  }
  return {group,ready:build(),solids,screens,step,action};
}
