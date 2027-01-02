/* The joinery and contents share a batch in each room. A separate surface is
   needed wherever the glass or the sky gets a view of its own. */
import * as T from "./three.js";
import { GLTFLoader } from "./three-gltf-loader.js";
import { needlework } from "./real-palace-upstairs.js";
import { vault, vaulted } from "./real-palace-vaults.js";
import { books, ground, plate, psalter, storeys } from "./real-palace-fresco.js";
import { furnish } from "./real-palace-furniture.js";

const { sin, cos, PI, abs, max, min, hypot } = Math;
const white = 0xffffff, ivory = 0xfff3d9, gold = 0xe3b463, ochre = 0xa17942;
const paint = { vestibule: 0xf2e5cd, salon: 0xfff4e2, music: 0xbad8e9, boudoir: 0xf1c3c2,
  tea: 0xc2dfc6, bedroom: 0xdcccdf, gallery: 0xe4edeb, cabinet: 0xc4cebc,
  stairs: 0xece1ca, landing: 0xd9e6e3, studio: 0xd4dacc, bath: 0xbadad8,
  toilette: 0xf5d0cd, wardrobe: 0xdad1e5, morning: 0xffebbc, stars: 0x243963 };
const pair = [-1, 1];

// The channels of the relief plate carry two slopes and a gilding mask with
// the undercut shade below its midpoint. All plates have their origin at the top.
const finish = `
varying vec3 marquetry;
varying vec3 pointInSuite;
uniform sampler2D silk, relief, inlay, canvasArt, bounce, shade, needle;
uniform vec4 footprint, objects[12];
uniform vec2 flicker;
`;
function enamel(mat, pictures, state, r, contacts) {
  mat.userData.pictures = Object.values(pictures);
  const before = mat.onBeforeCompile, key = mat.customProgramCacheKey();
  mat.onBeforeCompile = (sh,renderer) => {
    before.call(mat,sh,renderer);
    for (const key in pictures) sh.uniforms[key] = { value: pictures[key] };
    sh.uniforms.objects = { value: Array.from({length:12},(_,i)=>contacts[i]||new T.Vector4()) };
    sh.uniforms.flicker = state;
    sh.uniforms.footprint = { value: new T.Vector4(r.u0, r.w0, r.u1-r.u0, r.w1-r.w0) };
    sh.vertexShader = "attribute float finish; varying vec3 marquetry, pointInSuite;\n" + sh.vertexShader
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        marquetry = vec3(uv, finish);
        pointInSuite = position;
        #ifdef USE_INSTANCING
          pointInSuite = (instanceMatrix*vec4(position,1.)).xyz;
        #endif`);
    sh.fragmentShader = finish + sh.fragmentShader.replace("#include <normal_fragment_maps>",
      `#include <normal_fragment_maps>
      vec2 coord = marquetry.xy;
      int f = int(marquetry.z+.5);
      float gilt = float(f==1), gloss = float(f==13), nap = float(f==2);
      if (f==3) {
        vec3 p = texture2D(relief, coord).rgb;
        vec2 slope = (p.rg-.502)*1.7;
        vec3 axis = abs(normalize(inverseTransformDirection(normal,viewMatrix)).y)>.8 ?
          vec3(0.,0.,-1.) : vec3(0.,1.,0.);
        vec3 h = normalize(cross((viewMatrix*vec4(axis,0.)).xyz, normal));
        normal = normalize(normal + slope.x*h - slope.y*cross(normal,h));
        gilt = smoothstep(.38,.95,p.b);
        diffuseColor.rgb = mix(diffuseColor.rgb,vec3(.80,.49,.13),gilt)
          * (1.-.78*clamp(1.-p.b*4.,0.,1.)-.23*slope.y-.14*slope.x);
      } else if (f>=4 && f<=6) {
        vec3 weave = texture2D(inlay,coord).rgb;
        if(f==5) {
          float cold=smoothstep(.03,.068,weave.b-weave.r);
          vec3 wool = mix(weave,vec3(.32,.19,.15),cold*.37);
          weave = mix(weave,wool,step(.01,vColor.r-vColor.b));
        }
        diffuseColor.rgb *= weave;
        if(f!=6) {
          diffuseColor.rgb *= texture2D(shade,(pointInSuite.xz-footprint.xy)/footprint.zw).r;
          gloss = f==4 ? .52 : .0;
        }
      } else if (f==7) {
        diffuseColor.rgb *= texture2D(canvasArt,coord).rgb;
      } else if (f==8 || f==9 || f==14) {
        vec3 s = texture2D(silk,coord).rgb;
        if(f==9) {
          gilt = smoothstep(.09,.35,s.r-s.b);
          nap = 1.-gilt;
          diffuseColor.rgb = mix(diffuseColor.rgb,vec3(1.),gilt);
        }
        diffuseColor.rgb *= s;
        if(f==14) gloss = .81;
      } else if(f==15) {
        vec3 flowers=texture2D(needle,vec2(.752,.002)+vec2(.246,.496)*fract(coord)).rgb;
        diffuseColor.rgb *= mix(vec3(1.),flowers,.50);
        nap = 1.;
      } else if(f==18) {
        vec2 globe=vec2(fract(coord.x+flicker.x*.019),.5+.497*cos(3.14159*coord.y));
        diffuseColor.rgb=texture2D(needle,globe*vec2(.744,.996)+vec2(.003,.002)).rgb;
        gloss=.71; gilt=smoothstep(.23,.65,diffuseColor.r);
      } else if(f==16) {
        diffuseColor.rgb=texture2D(needle,coord).rgb;
        gilt=smoothstep(.18,.78,diffuseColor.r);
      } else if(f==17) {
        vec4 lace=texture2D(needle,vec2(.754,.506)+vec2(.238,.481)*vec2(coord.y,fract(coord.x)));
        diffuseColor.rgb=mix(diffuseColor.rgb,vec3(.995,.94,.855),lace.a);
        nap=1.;
      }
      vec3 localN = inverseTransformDirection(normal,viewMatrix);
      float reliefLight = .69+.47*dot(localN,vec3(.31,.8,.49));
      if(f==3) reliefLight = abs(localN.y)>.94 ? .32 : .79+.19*localN.y;
      if(f==7||f==6||f==4||f==5) reliefLight=1.;
      if((f==13||f==14) && localN.y>.7 && pointInSuite.y<1.4) {
        for(int j=0;j<12;j++){
          vec4 o = objects[j];
          if(o.w==0.) break;
          vec3 d = (o.xyz-pointInSuite)*vec3(1.,3.,1.)/o.w;
          reliefLight *= 1.-.64/(1.+dot(d,d)*1.47);
        }
      }
      if(f==2||f==9) {
        vec2 q=vec2(pointInSuite.x+pointInSuite.z,pointInSuite.y+.41*pointInSuite.z)*31.;
        float damask=sin(2.*q.x+sin(q.y)*2.)*cos(q.y*2.-sin(q.x)*2.);
        reliefLight *= .94+.072*damask*nap;
      }
      diffuseColor.rgb *= f==11 ? 1. : reliefLight;
      `).replace("#include <opaque_fragment>", `
      vec3 V = normalize(vViewPosition);
      float rim = pow(1.-abs(dot(normal,V)),3.);
      vec3 ray = inverseTransformDirection(reflect(-V,normal),viewMatrix);
      vec2 at = vec2(.5+.159155*atan(ray.z,ray.x),.5-.49*ray.y);
      vec3 sheen = textureLod(bounce,at,1.9-gloss-gilt).rgb;
      float lit = 1.-.78*flicker.y;
      outgoingLight += lit * (gilt * (sheen*1.92-.23) * diffuseColor.rgb +
        gloss*(.02+.23*rim)*sheen + nap*(.02+.31*rim)*diffuseColor.rgb);
      if(f==16) outgoingLight+=gilt*vec3(.47,.31,.11)*(.44+flicker.y);
      if(f==19) {
        float reflection=.5+.5*sin(9.*ray.x+6.*ray.y);
        outgoingLight=vec3(1.,.53,.13)*(.103+.67*reflection)+sheen*vec3(.65,.37,.085)+pow(reflection,11.)*.55;
        outgoingLight*=1.-.57*flicker.y;
      }
      if(f==20||f==21) {
        float flash=pow(max(0.,cos(23.*ray.x-11.*ray.y+pointInSuite.y*11.)),18.);
        if(f==21 && rim<.15 && flash<.8) discard;
        outgoingLight=mix(vec3(.054,.14,.205),vec3(.56,.39,.23),flicker.y)*(.61+rim)
          +sheen*(.64+.31*rim)+flash*1.7;
      }
      if (f==10) {
        float glint=pow(max(0.,sin(21.*ray.x+13.*ray.y)),15.);
        outgoingLight = lit*(.44*diffuseColor.rgb+sheen*(1.4+rim*2.))+sheen.r*flicker.y*vec3(.8,.58,.33)+glint*.28;
      }

      if (f==11) outgoingLight = diffuseColor.rgb*(1.+flicker.y*3.)*
        (1.+.085*sin(flicker.x*5.+pointInSuite.y*7.+pointInSuite.x*13.));
      #include <opaque_fragment>`);
  };
  mat.customProgramCacheKey = () => key + "|enamel";
}

function reflection(compact) {
  const w = compact ? 64 : 128, h = w/2, rgb = new Uint8Array(w*h*4);
  for (let y=0; y<h; y++) for (let x=0; x<w; x++) {
    const v = y/h, u = x/w, a = u*6%1;
    const light = (a>.23 && a<.67 && abs(a-.45)>.03 && v>.19 && v<.63 && abs(v-.34)>.025);
    const c = light ? 244 : v<.16 ? 91 : v>.65 ? 34 : 14+23*sin(113*u)**2;
    rgb.set([c, c*.96, c*(light ? 1 : .79), 255], (x+y*w)*4);
  }
  const t = new T.DataTexture(rgb, w, h);
  t.wrapS = T.RepeatWrapping;
  t.minFilter = T.LinearMipmapLinearFilter; t.magFilter = T.LinearFilter;
  t.generateMipmaps = t.needsUpdate = true;
  return t;
}

// Project soft contact shadows in floor coordinates, including the rug.
function shadows(r, objects, low) {
  const n = low ? 96 : 192, buf = new Uint8Array(n*n).fill(255);
  const dx = (r.u1-r.u0)/n, dz = (r.w1-r.w0)/n;
  for (const { u,w,hu,hw,turn } of objects) {
    const c = cos(turn), s = sin(turn), rad = .65+hu+hw, x = u-r.u0, z = w-r.w0;
    for (let j=max(0,Math.floor((z-rad)/dz)); j<min(n,(z+rad)/dz); j++)
      for (let i=max(0,Math.floor((x-rad)/dx)); i<min(n,(x+rad)/dx); i++) {
        const a = (i+.5)*dx-x, b = (j+.5)*dz-z;
        const d = max(abs(c*a-s*b)-hu,abs(s*a+c*b)-hw);
        buf[j*n+i] *= .31+.69*T.MathUtils.smoothstep(d,-.17,.39);
      }
  }
  const t = new T.DataTexture(buf,n,n,T.RedFormat);
  t.magFilter = t.minFilter = T.LinearFilter; t.needsUpdate = true;
  return t;
}

const ink = new Map();
function color(c) {
  if (!ink.has(c)) ink.set(c,new T.Color(c));
  return ink.get(c);
}
const vector = (x,y,z) => new T.Vector3(x,y,z);
const unit = [0,0,1,1];
function workshop(r, meshes, low, mirrors, solids, seats) {
  const pos=[], nor=[], tint=[], kind=[], st=[], index=[];
  const origin = new T.Matrix4(), normal = new T.Matrix3();
  const point = vector(), axis = vector();
  const bead = new T.SphereGeometry(1,low?4:6,low?3:4);
  const ball = new T.SphereGeometry(1,low?5:8,low?3:5);
  const globe = new T.SphereGeometry(1,low?12:24,low?7:15);
  const pad = globe.clone();
  const smallPad=new T.SphereGeometry(1,low?10:15,low?5:9);
  const swell=t=>Math.sign(t)*abs(t)**.52;
  for(const g of [smallPad,pad]) {
    const v=g.attributes.position;
    for(let i=0;i<v.count;i++) v.setXYZ(i,swell(v.getX(i)),swell(v.getY(i)),swell(v.getZ(i)));
    g.computeVertexNormals();
  }
  const cube = new T.BoxGeometry();
  const contacts=[];
  function contact(x,y,z,d) {
    point.set(x,y,z).applyMatrix4(origin);
    contacts.push(new T.Vector4(point.x,point.y,point.z,d));
  }
  const wicks=[];
  function flame(x,y,z,h=.08,d=h*.185) {
    if((r.v0 && !["landing","toilette","morning","stars"].includes(r.id)) || r.id==="cabinet") {
      oval(x,y+h*.45,z,d,h*.51,d,white,11);
      return;
    }
    wicks.push(origin.clone().multiply(new T.Matrix4().makeScale(d,h,d).setPosition(x,y,z)));
  }
  const batch = { low, solids, seats, mirrors, contacts, contact, flame, wicks };
  function here(x,y,z,a=0,scale=1) {
    origin.makeRotationY(a).setPosition(x,y,z);
    normal.setFromMatrix4(origin);
    if(scale!==1) origin.scale(vector(scale,scale,scale));
  }
  function vertex(p,n,c,f,u,v) {
    point.copy(p).applyMatrix4(origin); axis.copy(n).applyMatrix3(normal);
    pos.push(point.x,point.y,point.z); nor.push(axis.x,axis.y,axis.z);
    tint.push(c.r,c.g,c.b); kind.push(f); st.push(u,v);
  }
  function quad(a,b,d,e,c,f=0,[u,v,w,h]=unit) {
    const l = kind.length, m = color(c), p=vector(...a), q=vector(...b), t=vector(...d), o=vector(...e);
    const n = vector().subVectors(q,p).cross(vector().subVectors(t,p)).normalize();
    vertex(p,n,m,f,u,v+h); vertex(q,n,m,f,u+w,v+h); vertex(t,n,m,f,u+w,v); vertex(o,n,m,f,u,v);
    index.push(l,l+1,l+2);
    if(!p.equals(o)&&!t.equals(o)) index.push(l,l+2,l+3);
  }
  function face(x,y,z,w,h,c,f,uv) {
    const l=x-w/2, a=x+w/2, b=y-h/2, t=y+h/2;
    quad([l,b,z],[a,b,z],[a,t,z],[l,t,z],c,f,uv);
  }
  function flat(x,y,z,w,h,c,f,uv) {
    const l=x-w/2, a=x+w/2, b=z+h/2, t=z-h/2;
    quad([l,y,b],[a,y,b],[a,y,t],[l,y,t],c,f,uv);
  }
  const trans = new T.Matrix4(), axes = new T.Matrix3(), p=vector(), n=vector();
  function put(g,x,y,z,w,h,d,c,f,a=0,b=0) {
    const l=kind.length, m=color(c), {position:P,normal:N,uv}=g.attributes;
    trans.makeRotationFromEuler(new T.Euler(b,a,0,"YXZ")).scale(vector(w,h,d)).setPosition(x,y,z);
    axes.getNormalMatrix(trans);
    for (let i=0; i<P.count; i++) {
      p.fromBufferAttribute(P,i).applyMatrix4(trans);
      n.fromBufferAttribute(N,i).applyMatrix3(axes).normalize();
      vertex(p,n,m,f,uv.getX(i),uv.getY(i));
    }
    for (const i of g.index.array) index.push(i+l);
  }
  const box=(x,y,z,w,h,d,c,f=0,a,b)=>put(cube,x,y,z,w,h,d,c,f,a,b);
  const oval=(x,y,z,w,h,d,c,f=0,a,b)=>put(max(w,h,d)>.23?globe:max(w,h,d)<.067?bead:ball,x,y,z,w,h,d,c,f,a,b);
  batch.pad=(x,y,z,w,h,d,c,a,b)=>put(max(w,h,d)<.51?smallPad:pad,x,y,z,w,h,d,c,2,a,b);
  function model(key,x,y,z,s=1,a=0,c=white,f=8,h=s,d=s) {
    const { geometry:g, center, size } = meshes[key];
    if(["vase","pot","saucer","clock","cake","candles"].includes(key)) contact(x,y,z,size.x*s*.54);
    const dx=center.x*s, dz=center.z*d;
    put(g,x-dx*cos(a)-dz*sin(a),y-center.y*h,z-dz*cos(a)+dx*sin(a),s,h,d,c,f,a);
    return y+size.y*h;
  }
  // A spindle or a tapered rod, with smooth sides and shared rings.
  function rod(A,B,r0,r1,c,f=0,count=6,base=true,tip=true) {
    const l=kind.length, m=color(c), a=vector(...A), b=vector(...B);
    const z=vector().subVectors(b,a).normalize();
    const u=vector().crossVectors(z,abs(z.y)>.9 ? vector(1,0,0) : vector(0,1,0)).normalize();
    const v=vector().crossVectors(z,u);
    const k=max(3,low?Math.floor(count*.6):count);
    for(let i=0;i<k;i++) {
      const t=i*2*PI/k, j=l+2*i, next=l+2*((i+1)%k);
      n.copy(u).multiplyScalar(cos(t)).addScaledVector(v,sin(t));
      vertex(p.copy(a).addScaledVector(n,r0),n,m,f,0,0);
      vertex(p.copy(b).addScaledVector(n,r1),n,m,f,0,0);
      index.push(j,next,next+1,j,next+1,j+1);
      if(i>0 && i<k-1 && count<12) {
        if(base) index.push(l,next,j);
        if(tip) index.push(l+1,j+1,next+1);
      }
    }
    if(count>=12) {
      for(const s of pair) {
        if(!(s<0?base:tip)) continue;
        const start=kind.length;
        for(let i=0;i<k;i++) {
          const t=i*2*PI*s/k, radius=s<0?r0:r1;
          n.copy(z).multiplyScalar(s);
          p.copy(s<0?a:b).addScaledVector(u,cos(t)*radius).addScaledVector(v,sin(t)*radius);
          vertex(p,n,m,f,0,0);
          if(i>=2) index.push(start,start+i-1,start+i);
        }
      }
    }
  }
  function finish() {
    const g=new T.BufferGeometry();
    const attr=(k,a,s)=>g.setAttribute(k,new T.Float32BufferAttribute(a,s));
    attr("position",pos,3); attr("normal",nor,3); attr("color",tint,3); attr("finish",kind,1); attr("uv",st,2);
    g.setIndex(index); g.computeBoundingSphere();
    return g;
  }
  return Object.assign(batch,{ here,quad,face,flat,box,oval,model,rod,finish });
}

function* joinery(r,plan,b,level=0) {
  const { face,box,quad,flat,here,low,oval }=b;
  const {u0,u1,w0,w1,id}=r;
  const stairs=id==="stairs";
  const H=stairs?(level?r.height-level:6):r.height, cornice=!stairs||level;
  const floor=(r.v0||0)+level;
  const U=(u1+u0)/2, W=(w1+w0)/2, X=u1-u0, Z=w1-w0, salon=id==="salon";
  const tile=["vestibule","stairs","bath"].includes(id)?2:salon||id==="gallery"||id==="landing"?0:1;
  const nx=Math.round(X/3.2), nz=Math.round(Z/3.2), dx=X/nx, dz=Z/nz;
  here(0,0,0);
  if(!level) for(let i=0;i<nx;i++) for(let j=0;j<nz;j++) {
    flat(u0+dx*(i+.5),.008,w0+dz*(j+.5),dx,dz,(i+j)%2?white:0xfaf8f5,4,[tile/3+.001,.501,.331,.498]);
  }
  const high=H-(cornice?salon?.72:floor?.44:.57:0);
  const top=high-.17;
  const field=paint[id];
  let serial=0, over=plan.rooms.indexOf(r);
  function panel(x,w) {
    if(w<.22) return;
    const parts=max(1,Math.round(w/(salon?1.84:1.54))), width=w/parts;
    for(let i=0;i<parts;i++) {
      const at=x-w/2+(i+.5)*width;
      if(id==="morning"||id==="toilette"||id==="studio") {
        face(at,(top+1)/2,.025,width-.07,top-1,field,15,[0,0,width/.58,1.92]);
        for(const s of pair) {
          face(at+s*(width/2-.075),(top+1)/2,.034,.013,top-1,gold,1);
          face(at,(top+1)/2+s*((top-1)/2-.05),.034,width-.133,.013,gold,1);
        }
      } else face(at,(top+1)/2,.026,width-.07,top-1,field,3,[.375*(serial++%2),.001,.375,.748]);
      face(at,.51,.025,width-.045,.77,ivory,3,[.001,.751,.373,.248]);
      for(const s of pair) {
        box(at+s*(width/2-.018),top/2+.06,.028,.026,top-.09,.039,ivory);
        if(!low) face(at+s*(width/2-.033),top/2+.06,.041,.009,top-.09,gold,1);
      }
    }
    for(const [y,h,d,c] of [[.1,.18,.058,ivory],[.195,.019,.07,ochre],[.902,.046,.065,ivory],
      [.946,.022,.068,gold],[.978,.042,.085,ivory],[top+.074,.092,.052,ivory]])
      box(x,y,d/2,w,h,d,c,c===gold?1:0);
  }
  for(const [side,ox,oz,a,span] of [["north",U,w0,0,X],["east",u1,W,-PI/2,Z],["south",U,w1,PI,X],["west",u0,W,PI/2,Z]]) {
    here(ox,level,oz,a);
    const along=side==="north"||side==="south"?"u":"w", sign=side==="south"||side==="west"?-1:1;
    const portals=plan.passages.filter(p=>(p.v0||0)===floor&&(p.from===id||p.to===id)&&p.along===along &&
      abs((along==="u"?p.w-oz:ox-p.u)+.15*sign)<.01);
    const holes=plan.openings.filter(o=>(o.v0||0)===floor&&o.room===id&&o.side===side)
      .concat(portals.map(p=>({...p,at:p[along],inside:true,sill:0})))
      .map(o=>({...o,x:sign*(o.at-(along==="u"?ox:oz))})).sort((p,q)=>p.x-q.x);
    let edge=-span/2;
    function pier(end) {
      const w=end-edge, x=edge+w/2;
      if(w<=.001) return;
      face(x,high/2,.012,w,high,ivory);
      panel(x,w);
    }
    for(const o of holes) {
      const { x,width,head,sill,inside }=o, half=width/2;
      pier(x-half);
      edge=x+half;
      face(x,(high+head)/2,.013,width,high-head,ivory);
      if(sill) face(x,sill/2,.013,width,sill,field);
      const y=(head+sill)/2, d=inside?.152:.24;
      for(const s of pair) {
        const bx=x+s*half;
        box(bx-s*.009,y,-d/2,.02,head-sill,d,ivory);
        box(bx+s*.061,y,.048,.15,head-sill,.099,ivory);
        box(bx+s*.092,y,.1,.022,head-sill,.024,gold,1);
        if(inside && o.to===id && !stairs) {
          const u=bx+s*half/2, h=head-.07;
          box(u,head/2,.174,half-.02,h,.077,field);
          face(u,head*.63,.215,half-.06,h*.68,ivory,3,[.751,0,.248,.5]);
          face(u,head*.164,.215,half-.06,h*.27,ivory,3,[0,.751,.375,.248]);
          box(u,head*.293,.217,half-.05,.026,.027,gold,1);
          oval(u+s*(half/2-.09),1.1,.261,.043,.05,.052,gold,1);
        }
      }
      box(x,head+.059,.047,width+.33,.152,.113,ivory);
      box(x,head+.104,.106,width+.32,.019,.023,gold,1);
      box(x,head-.008,-d/2,width,.02,d,ivory);
      if(inside) {
        flat(x,.009,-.075,width,.152,0xb59266,13);
        const h=min(1.06,high-head-.43);
        if(h>.43 && !stairs) b.picture(x,head+.22+h/2,.079,width-.05,h,4+(over++%4),true);
      }
      if(o.arch) {
        for(let i=0;i<20;i++) {
          const pt=(j,t)=>[x+cos(PI*j/20)*(half+t),head-half+sin(PI*j/20)*(half+t),.058];
          quad(pt(i,0),pt(i,.039),pt(i+1,.039),pt(i+1,0),gold,1);
        }
      }
    }
    pier(span/2);
    if(!cornice) continue;
    // Mitred, flaring cornice. Each change of slope catches a different band of light.
    let y=high, d=0;
    for(const [t,z,c] of [[0,.11,ivory],[.06,.13,gold],[.11,.17,ivory],[.19,.18,ivory],[.24,.16,ochre],
      [.32,.17,ivory],[.56,.216,field],[.74,.29,field],[.86,.41,field],[.91,.53,ivory],[.95,.52,gold],[1,.63,ivory]]) {
      if(r.id==="gallery" && t>.32) break;
      const h=high+t*(H-high), v=z*(salon?1.36:1), l=span/2;
      quad([-l+d,y,d],[l-d,y,d],[l-v,h,v],[-l+v,h,v],c,c===gold?1:0);
      d=v; y=h;
    }
    if(r.id==="gallery") {
      box(0,y-.011,d,span-2*d,.03,.034,gold,1);
      yield;
      continue;
    }
    for (const [v,w,c] of [[d+.015,.03,gold],[d+.1,.06,ivory],[d+.17,.014,gold]]) {
      box(0,H-.026,v,span-2*v+w,.054,w,c,c===gold?1:0);
    }
    yield;
  }
  if(!cornice) {
    yield* joinery(r,plan,b,6);
    return;
  }
  here(0,level,0);
}

// Angular intervals, clipped in turn by the doors of the enfilade.
function visibility(plan, groups) {
  const gates=new Map(plan.rooms.map(r=>[r.id,[]]));
  const outside=[];
  function gate(id,x,z,along,h,bottom,top,sign) {
    const size=new T.Vector3(along?h:.16,(top-bottom)/2,along?.16:h);
    const centre=vector(x,(top+bottom)/2,z);
    const box=new T.Box3(centre.clone().sub(size),centre.clone().add(size));
    return {id,x,z,along,h,bottom,top,sign,box};
  }
  for (const p of plan.passages) for (const id of [p.from,p.to]) {
    const v=p.v0||0;
    gates.get(id).push(gate(id===p.from?p.to:p.from,p.u,p.w,p.along==="u",p.width/2,v,v+p.head));
  }
  for(const o of plan.openings) {
    const r=plan.rooms.find(q=>q.id===o.room);
    const along=o.side==="north"||o.side==="south";
    const x=along?o.at:o.side==="west"?r.u0:r.u1, z=along?o.side==="north"?r.w0:r.w1:o.at;
    const v=o.v0||0;
    outside.push(gate(r.id,x,z,along,o.width/2,v+o.sill,v+o.head,o.side==="north"||o.side==="west"?-1:1));
  }
  return (viewer,frustum)=>{
    if(!viewer) return;
    const {u,w,v=1.62,room:last}=viewer;
    const show=new Set();
    function see(g,lo,hi,path,down=-Infinity,up=Infinity) {
      if(path.includes(g.id)||frustum&&!frustum.intersectsBox(g.box)) return;
      const x=g.x-u,z=g.z-w;
      if(g.sign && (g.along?z:x)*g.sign>.18) return;
      const lateral=abs(g.along?x:z),depth=abs(g.along?z:x);
      const far=hypot(depth,lateral+g.h),near=max(.001,hypot(depth,max(0,lateral-g.h)));
      down=max(down,(g.bottom-v)/(g.bottom>v?far:near));
      up=min(up,(g.top-v)/(g.top<v?far:near));
      if(up<down) return;
      const a=Math.atan2(z,x);
      const delta=t=>Math.atan2(sin(t-a),cos(t-a));
      const edge=s=>delta(Math.atan2(z+(g.along?0:s*g.h),x+(g.along?s*g.h:0)));
      const p=edge(1), q=edge(-1), mid=a+Math.round(((lo+hi)/2-a)/(2*PI))*2*PI;
      const l=max(lo,mid+min(p,q)), h=min(hi,mid+max(p,q));
      if(h<l) return;
      show.add(g.id);
      for(const door of gates.get(g.id)) see(door,l,h,[...path,g.id],down,up);
    }
    if(last) show.add(last);
    for(const g of gates.get(last)||outside) see(g,-7,7,last?[last]:[]);
    // Let the room itself fill depth before the distant streets and the garden.
    for(const [id,group] of groups) {
      group.visible=show.has(id);
      group.renderOrder=id===last?-2:-1;
    }
  };
}

async function suite(compact,work) {
  const url=new URL(compact?"real-palace-small.glb":"real-palace-suite.glb",import.meta.url);
  const data=await (await fetch(url)).arrayBuffer();
  const file=await work(()=>new GLTFLoader().parseAsync(data,""));
  const meshes={};
  function unpack(o) {
    const g=o.geometry;
    const p=g.attributes.position;
    g.setAttribute("position",new T.BufferAttribute(new Float32Array(p.count*3),3));
    for(let i=0;i<p.count;i++) g.attributes.position.setXYZ(i,p.getX(i),p.getY(i),p.getZ(i));
    o.updateMatrix(); g.attributes.position.applyMatrix4(o.matrix);
    g.computeBoundingBox();
    const bounds=g.boundingBox, size=bounds.getSize(vector()), center=bounds.getCenter(vector());
    center.y=bounds.min.y;
    meshes[o.name]={ geometry:g, center, size };
  }
  for(const o of file?.scene.children||[]) await work(()=>unpack(o));
  if(meshes.drops && meshes.lustre) meshes.drops.center=meshes.lustre.center;
  return meshes;
}

export function createRooms(plan,{mood,compact=false,winter=false,keep=x=>x,work=f=>f(),bring=()=>{},staged=false}) {
  const group=new T.Group(), solids=[], seats=[], screens=[], groups=new Map(), flames=new Map();
  const ctx={keep,compact,work,mood};
  let maps;
  const pictures={bounce:keep(reflection(compact))};
  const cull=visibility(plan,groups);
  for(const r of plan.rooms) {
    const hall=new T.Group();
    hall.name=r.id;
    hall.position.y=r.v0||0;
    groups.set(r.id,hall); group.add(hall);
  }
  async function image(key,name) {
    const url=new URL(name,import.meta.url);
    const picture=await createImageBitmap(await (await fetch(url)).blob());
    const src=compact?await createImageBitmap(picture,{resizeWidth:min(1024,picture.width/2),
      resizeHeight:min(1024,picture.height/2)}):picture;
    if(src!==picture) picture.close();
    const tex=keep(new T.Texture(src));
    if(key!=="relief") tex.colorSpace=T.SRGBColorSpace;
    tex.flipY=false; tex.anisotropy=compact?1:4; tex.needsUpdate=true;
    tex.addEventListener("dispose",()=>src.close());
    pictures[key]=tex;
  }
  let switchFloor, furnishUpper, upperReady=!staged;
  // The gallery shares the salon's painting even before the suites arrive.
  const upper=group.children.filter(o=>o.position.y>0 && o.name!=="gallery-up");
  async function build() {
    group.visible=false;
    const lower=Promise.all([plate(ctx,new URL("real-palace-hours.webp",import.meta.url)),
      psalter(ctx)]);
    const [meshes,print]=await Promise.all([suite(compact,work),needlework(compact,work),
      image("silk","real-palace-silk.webp"),image("canvasArt","real-palace-art.webp"),
      image("relief","real-palace-relief.webp"),image("inlay","real-palace-inlay.webp")]);
    maps=await lower;
    if(!meshes.chair) return;
    pictures.needle=keep(print);
    const glow=keep(new T.LatheGeometry([[.44,0],[1,.19],[.79,.51],[.34,.87],[0,1]].map(p=>new T.Vector2(...p)),
      compact?4:7));
    // The last ring is a point. Only one triangle of each pair has area.
    const p=glow.attributes.position, rgb=[];
    const fan=glow.index.array, faces=[];
    for(let j=0;j<fan.length;j+=3) {
      if(fan[j]%5+fan[j+1]%5+fan[j+2]%5<11) faces.push(fan[j],fan[j+1],fan[j+2]);
    }
    glow.setIndex(faces);
    for(let i=0;i<p.count;i++) {
      const t=p.getY(i);
      p.setX(i,p.getX(i)+.36*t*sin(6*t));
      rgb.push(1-.38*t,.78-.67*t,.22*(1-t));
    }
    glow.setAttribute("color",new T.Float32BufferAttribute(rgb,3));
    glow.setAttribute("finish",new T.Float32BufferAttribute(new Float32Array(p.count).fill(11),1));
    if(staged) furnishUpper=()=>fill(true,meshes,glow);
    await fill(false,meshes,glow);
  }
  async function fill(high,meshes,glow) {
    for(const r of plan.rooms) {
      if(r.id==="gallery-up" || (staged && Boolean(r.v0)!==high)) continue;
      const { id }=r, room=groups.get(id), mirrors=[], state={value:new T.Vector2()};
      const start=solids.length;
      flames.set(id,state.value);
      const batch=await work(()=>workshop(r,meshes,compact,mirrors,solids,seats));
      if(!batch) return;
      batch.picture=(x,y,z,w,h,n,crop)=>{
        const k=crop?.219:.493, v=crop?.251:.003;
        batch.face(x,y,z+.031,w,h,white,7,[n%4*.25+.002,Math.floor(n/4)*.5+v,.246,k]);
        batch.model("frame",x,y-h*.58,z,w/.54,0,white,8,h*1.16/.464,2);
      };
      for(const part of [joinery(r,plan,batch),furnish(r,plan,batch,winter)]) {
        while(true) {
          const next=await work(()=>part.next());
          if(!next) return;
          if(next.done) break;
        }
      }
      // Limit camera motion at tall furniture, even where a short wall would let it pass.
      for(const o of solids.slice(start)) {
        if(o.top<1.68) continue;
        if(id==="bedroom" && o.top>3) {
          screens.push({u:o.u-o.hw+.1,w:o.w,v:o.v,hu:.11,hw:o.hu,hv:.82});
          continue;
        }
        const c=abs(cos(o.turn)),s=abs(sin(o.turn));
        screens.push({u:o.u,w:o.w,v:o.v,hu:o.hu*c+o.hw*s,hw:o.hw*c+o.hu*s,hv:o.top/2});
      }
      const shade=await work(()=>keep(shadows(r,solids.slice(start),compact)));
      if(!shade) return;
      const add=g=>{
        const mat=keep(new T.MeshPhongMaterial({vertexColors:true,side:T.DoubleSide,fog:false,specular:0x080808}));
        mood.patch(mat,id);
        enamel(mat,{...pictures,shade},state,r,batch.contacts);
        const mesh=new T.Mesh(keep(g),mat);
        room.add(mesh);
        if(batch.wicks.length) {
          const candles=keep(new T.InstancedMesh(glow,mat,batch.wicks.length));
          batch.wicks.forEach((m,i)=>candles.setMatrixAt(i,m));
          room.add(candles);
        }
      };
      await work(()=>add(batch.finish()));
      if(books[id]) await work(()=>room.add(ground(ctx,r,maps)));
      if(vaulted(id)) {
        const ceiling=await vault(ctx,r);
        if(!ceiling) return;
        room.add(ceiling);
      }
      if(batch.glass) {
        const [x,y,z,a,w,h,bell]=batch.glass;
        const mat=keep(new T.MeshStandardMaterial({color:0xb4d7e8,transparent:true,opacity:.135,depthWrite:false,
          roughness:.15,fog:false}));
        mood.patch(mat,id);
        const surface=bell?new T.LatheGeometry([[w,0],[w,h*.74],[w*.94,h*.89],[w*.73,h],[w*.41,h*1.07],[0,h*1.09]]
          .map(p=>new T.Vector2(...p)),compact?10:20):new T.PlaneGeometry(w,h);
        const pane=new T.Mesh(keep(surface),mat);
        pane.rotation.y=a; pane.position.set(x,y,z);
        room.add(pane);
      }
      for(const [x,y,z,a,w,h] of mirrors) {
        const mat=keep(new T.MeshStandardMaterial({color:0x9fb2bb,roughness:.1,fog:false}));
        mat.userData.mirror=true;
        mood.patch(mat,id);
        const glass=new T.Mesh(keep(new T.PlaneGeometry(w,h)),mat);
        glass.userData.mirror=true;
        glass.rotation.y=a; glass.position.set(x,y,z);
        room.add(glass);
      }
    }
    await bring(high?upper:group);
    if(compact && (high||!staged)) switchFloor=storeys(group.children,maps[1]);
    if(high) upperReady=true;
    else group.visible=true;
  }
  function step(dt,{viewer,lamp,reduced,frustum}) {
    cull(viewer,frustum);
    if(viewer) switchFloor?.(viewer.v??1.62);
    if(!upperReady) for(const room of upper) room.visible=false;
    for(const [id,v] of flames) {
      if(!reduced) v.x+=dt;
      v.y=mood.room(id)?.night??lamp;
    }
  }
  return {group,solids,seats,screens,step,ready:build(),upstairs:()=>furnishUpper?.(),
    dispose:()=>switchFloor?.()};
}