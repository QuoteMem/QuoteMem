/* A silk caul holds up the hair. Its fillet fits the brow, so the same
   headdress can sit on a portrait bust, a mannequin or a child. */
import { sewing } from "./real-palace-loom.js";

const { PI, sin, cos, min, max, hypot }=Math, tau=PI*2;
const pearl=0xfffaea, velvet=[10,198,0,178], metal=[9,49,181,24], crystal=[9,30,62,34];
const heads=new WeakMap();
function measure(body) {
  if(!body) return [1,1.646,0];
  if(!heads.has(body)) {
    const [,y,z]=body.joint("Head"), [,ey,ez]=body.joint("MMiddleEyebrow") || [0,y+.106,z+.114];
    const s=min(1.14,max(.73,(ey-y)/.106));
    heads.set(body,[s,ey+.028*s,ez-.101*s]);
  }
  return heads.get(body);
}

// Some figures have a single material for hair and skin. Fold only the hair
// above the brow inside the cap, easing out into loose hair at the nape.
export function tuck(x,y,z,body) {
  const [s,h,c]=measure(body), t=(y-h)/s;
  const back=(c-z)/s, cap=min(1,max(0,(t+.061)*37)), tail=min(1,max(0,(back-.089)*30));
  if(!cap && !tail) return null;
  const r=hypot(x/(.088*s),back/.106,max(0,t+.012)/.091);
  const f=r<1?1:1-(1-1/r)*max(cap,tail);
  const lift=max(0,-t-.106)*tail;
  if(!lift && f===1) return null;
  return [x*f,h+s*((t+.012)*f-.012+lift*f),c+(z-c)*f];
}

const circlet=(a,t,p=0)=>[sin(a)*(.101+p),t-.014*(1-cos(a)),cos(a)*(.121+p)];
function veil(k,d,low,h,z,span,length) {
  const n=low ? 12 : 24;
  // A pinned edge fans out in narrow flutes, then hangs free below the ears.
  const fall=(a,t)=>{
    const u=a/PI-1, arch=sin(t*1.65), edge=u*u;
    const fold=sin(5*a-.93*t)*(.002+.021*t), pinned=max(0,1-6*t);
    const gather=pinned*(h<0?.058*edge:h<.2?.029*(1-edge):0);
    return [u*(span+(.177-span)*arch)+fold*u,h+.023*sin(t*PI)-t*(length-.084*edge)+fold*(1-t)*.64,
      z-(.277+z)*arch+.062*edge*t+fold*(1-.53*t**5)+gather-.085*t*t, .88+fold*5];
  };
  k.panel(n,1,(a,t)=>fall(a,.978+.022*t),d.braid,metal,false,50,[8,1]);
  k.panel(n,low?6:11,fall,pearl,undefined,false,51,[2,1,3]);
}
function hennin(k,d,low) {
  const n=low?16:28, h=[.465,.398,.427,.383][d.i-16], lean=.15-(d.i-16)*.018;
  const cone=(a,t,p=0)=>{
    const r=1-t*.943+.09*sin(t*PI)+p;
    return [.111*r*sin(a),h*t-.024*r*(1-cos(a)),.132*r*cos(a)-lean*t];
  };
  k.panel(n,low?4:7,(a,t)=>cone(a,1-t),d.ground,velvet,true,d.i,[4,3]);
  k.panel(n,2,(a,t)=>cone(a,(.176+.041*cos(4*a))*t,.025),0x23152c,velvet,true,24+d.i,[9,1]);
  for(const y of [.91,.984]) k.panel(n,1,(a,t)=>cone(a,y+.016*t,.013),d.braid,metal);
  k.gem([0,h,-lean],.014,d.stone,.022,.014,6,3,crystal);
  return [h,-lean,.008,h+.74];
}
function wreath(k,d,low) {
  const oak=d.i===14, n=low?8:10;
  const rose=d.i===21?0xed5776:d.i===3?0xf99332:d.i===22?0xf4bb6b:0xc8254c;
  const bud=d.i===3?0x6d2f49:d.i===22?0x9870b5:d.i===5?pearl:0x931333;
  for(let i=0;i<n;i++) {
    const a=tau*(i+.5)/n, y=.018+.006*sin(i*8), r=i%2?.023:.029;
    for(const s of [-1,1]) {
      k.panel(2,2,(u,v)=>{
        const b=sin(v*PI);
        return circlet(a+s*(.51*v+.06*b),y+.038*v+.016*b*(u/PI-1),.006+.006*b-.004*cos(u*.5));
      },s<0?0x346342:0x91aa56,velvet,false);
    }
    for(let j=0;j<(low?1:2);j++) {
      k.panel(j?10:20,j||low?1:2,(u,t)=>{
        const v=.11+t*(j?.55:.87)*(1+.18*cos(5*u));
        return circlet(a+r*v*sin(u+j*.63)*9,y+r*v*cos(u+j*.63),.017+.009*t+.003*j+.003*cos(5*u));
      },oak?d.braid:j?bud:i%3?rose:pearl);
    }
    k.gem(circlet(a,y,.026),.007,oak?d.stone:d.braid,.008,.007,4,2,metal);
  }
}
function crown(k,d,low) {
  const {braid,stone,i}=d, rays=i===10 || i===13, lily=i===8;
  const n=rays?12:i===11?7:8, h=i===0?.026:rays?.107:i===7?.053:i===1?.064:.083;
  for(let j=0;j<n;j++) {
    const a=j*tau/n, height=h*(j%2?.74:1);
    const petal=(u,v)=>{
      const f=u/PI-1, b=1-Math.abs(f), t=v*height;
      const lobes=lily?.36*sin(PI*v)**2:i===4?.22*sin(PI*v):.16*sin(2*PI*v);
      const w=.98*(1-.8*v+lobes), flare=(i===0?.005:.016)*v+.003*sin(v*PI);
      return circlet(a+PI/n*(f*w+(i===13?.5*sin(v*2.6):0)),.01+t*(.84+.16*b),flare+b*.009);
    };
    k.panel(low?2:4,low?4:6,petal,braid,metal,false,i===0?50:24+i,[1,1,d.mode]);
    if(lily) {
      for(const s of [-1,1]) {
        k.panel(2,low?3:6,(u,t)=>{
          const curl=sin(PI*t), w=(u/PI-1)*curl*.06;
          return circlet(a+s*(.031+t*.31+w),height*(.18+.25*t+.2*curl),.014+.009*t);
        },braid,metal,false);
      }
    }
    k.gem(petal(PI,1),.006,j%2?pearl:stone,.009,.006,4,2);
    if(!low) k.gem(petal(PI,.43),.01,j%2?stone:pearl,.017,.01,4,2,crystal);
  }
}
function horns(k,d,low) {
  for(const s of [-1,1]) {
    const wing=(a,t)=>{
      const r=.081-.041*t;
      const y=.158*t-(1-t)*.012*(1-cos(a));
      return [s*(.054+.092*t+r*sin(a)),y,.108*cos(a)*(1-.5*t)-t*.065];
    };
    k.panel(low?10:18,low?4:6,wing,d.ground,velvet,true,d.i,[5,2]);
    k.panel(low?10:18,1,(a,t)=>{
      const [x,y,z]=wing(a,0), r=.99-.38*t;
      return [x*r,y-.008*t,z*r];
    },d.braid,metal);
    k.panel(low?10:18,1,(a,t)=>wing(a,.93+.07*t),d.braid,metal);
    k.gem([s*.146,.158,-.065],.043,d.braid,.017,.058,low?6:9,3,metal);
  }
  return [.159,-.068,.156,.59];
}

function net(k,d,low) {
  const {braid,stone}=d, n=low ? 8 : 12;
  const caul=(a,t,p=0)=>{
    const arc=t*1.567, r=cos(arc);
    return [sin(a)*(.098+p)*r,(.094+p)*sin(arc)-r*.014*(1-cos(a)),cos(a)*(.117+p)*r];
  };
  k.panel(2*n,low?4:6,(a,t)=>caul(a,t),d.ground,velvet,true,d.i,[6,1,2]);
  // The cords run continuously over the crown and meet under each pearl.
  const twist=PI*2/n, pitch=d.i===6?3:d.i===2?1:2;
  for(let j=0;j<n;j++) {
    for(const s of [-1,1]) {
      k.panel(1,low?5:9,(a,t)=>caul((j+s*t*pitch)*twist+.041*(a/PI-1),t,.004),braid,metal,false);
    }
    for(let i=1;i<4;i++) {
      if(low && i===3) continue;
      k.gem(caul((j+i*pitch*.25)*twist,i/4,.005),.005,i===2?stone:pearl,.005,.005,4,2);
    }
  }
  k.gem(caul(0,1,.005),.009,pearl,.009,.009,low?4:6,3);
}

export function headdress(d,body,compact,table=false) {
  const k=sewing(), {braid,stone}=d, n=compact ? 20 : 32;
  const i=d.i;
  let gauze;
  if(i>=16 && i<=19) gauze=hennin(k,d,compact);
  else if([2,6,20,23].includes(i)) net(k,d,compact);
  else if([3,5,14,21,22].includes(i)) wreath(k,d,compact);
  else if([12,15].includes(i)) gauze=horns(k,d,compact);
  else {
    crown(k,d,compact);
    if(i<=1 || i===4 || i===7) gauze=[-.011,-.121,.092,i===0?.61:i===4?.53:.476];
  }
  const band=(a,t,p=0)=>circlet(a,t,p+(d.cut===4?.018:0));
  k.panel(n,1,(a,t)=>band(a,.023*t-.006),d.facing,velvet,true,50,[14,1,d.mode]);
  for(const y of [-.007,.015]) {
    k.panel(n,1,(a,t)=>band(a,y+.005*t,.003),braid,metal);
  }
  const m=compact?5:8;
  k.gem(band(0,.005,.003),.017,braid,.023,.007,m,3,metal);
  k.gem(band(0,.005,.009),.012,stone,.018,.006,m,3,crystal);
  k.gem(band(0,-.023,.003),.006,pearl,.009,.006,m,3);
  if(gauze && !table) veil(k,d,compact,...gauze);
  const [s,h,c]=measure(body);
  return k.finish().scale(s,s,s).translate(0,h,c);
}
