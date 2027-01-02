/* The form and the wearer share the same patterns. Lengths are in metres on
   a full-size form. Recover the scale from the distance from neck to ankle. */
import * as T from "./three.js";
import { skirt, jewel, fullness } from "./real-palace-trains.js";
export { hanging } from "./real-palace-trains.js";
import { breath } from "./real-grow.js";
import { thinAtLens } from "./real-eye.js";
import { sewing, embroider } from "./real-palace-loom.js";
import { headdress, tuck } from "./real-palace-jewels.js";
export { sewing, embroider, sampler } from "./real-palace-loom.js";

const { PI, sin, cos, abs, min, max, hypot, round, exp } = Math;
const tau=2*PI, pair=[-1,1];
const mix=(a,b,t)=>a+(b-a)*t;
const clamp=t=>max(0,min(1,t));
const ease=t=>(t=clamp(t),t*t*(3-2*t));
const silk=[3,82,12,126], satin=[3,74,15,84], velvet=[10,231,0,219], fur=[4,246,0,169];
const gilt=[9,62,198,18], crystal=[9,24,116,8];
const ivory=0xfff3d9, gold=0xffca68, silver=0xe5f1ff;

function cut(i,id,ground,facing,braid,stone,width,depth,train,flare,waist,folds,repeat,border,details) {
  return {i,id,ground,facing,braid,stone,width,depth,train,flare,waist,folds,repeat,border,
    hem:.018,cut:Math.floor(i/4),mode:braid===silver ? 1 : 0,cloth:velvet,...details};
}
export const collection=[
  cut(20,"venice",0x820727,0x591325,gold,0xbc1043,.463,.433,.338,1.46,.087,17,.269,.114),
  cut(0,"ivory",0xffedc5,0x7e441f,gold,0x386b90,.4,.38,.205,1.43,-.045,23,.236,.143,
    {cloth:silk,drop:1.103,lining:0xf3b97e}),
  cut(8,"lilies",0x153a92,0x151c52,gold,0x941443,.464,.407,.32,1.34,-.063,14,.193,.111,
    {lining:0xd3a04a}),
  cut(13,"phoenix",0xc42810,0x63121b,gold,0xff833a,.524,.483,.514,1.21,.106,17,.35,.145,
    {drop:.95,lining:0xffb13a}),
  cut(16,"burgundy",0x7d1031,0x340f24,gold,0xca1c4a,.483,.457,.649,1.4,.089,14,.272,.092,
    {damask:true,ermine:true}),
  cut(4,"swan",0xfdf8eb,0x517e9c,silver,0x629ecb,.442,.39,.282,1.55,-.09,15,.261,.086,
    {cloth:silk,drop:.832,lining:ivory}),
  cut(1,"milky",0x151c51,0x343884,gold,0xeeb442,.452,.402,.346,1.28,-.032,20,.197,.109,
    {drop:.943,lining:silver}),
  cut(19,"peacock",0x065556,0x132952,gold,0x23ba99,.533,.426,.716,1.51,.081,13,.276,.164),
  cut(2,"minstrel",0x468c80,0x184c52,gold,0xb7502d,.39,.353,.186,1.19,-.058,22,.217,.082,
    {cloth:silk,drop:.716,lining:0xffebbf}),
  cut(3,"amber",0x8d431b,0x6d291d,gold,0x862b56,.427,.392,.275,1.49,-.071,19,.244,.125,
    {drop:.804,lining:0xa34a20}),
  cut(5,"unicorn",0x92132b,0x411732,gold,0x66bdad,.409,.414,.313,1.66,-.078,14,.325,.131,
    {drop:.649,lining:0xf3c097}),
  cut(6,"lake",0x5589ad,0x103565,silver,0x539db7,.459,.385,.27,1.46,-.1,17,.21,.118,
    {cloth:silk,drop:.739,lining:silver}),
  cut(7,"violet",0x350c52,0x22103e,silver,0xaf83e1,.427,.37,.399,1.59,-.068,13,.215,.138,
    {drop:.94,lining:0x694587}),
  cut(9,"lion",0x991026,0x781022,gold,0x18377e,.47,.439,.376,1.43,-.084,15,.281,.105,
    {lining:0xb82e1a}),
  cut(10,"sun",0xd89232,0xc56714,gold,0xd76506,.488,.419,.413,1.26,-.054,16,.237,.092,
    {cloth:satin,lining:0xffc555}),
  cut(11,"raven",0x100a1b,0x1c1225,gold,0xb10525,.425,.399,.391,1.65,-.052,13,.303,.151,
    {lining:0x98142c}),
  cut(12,"winter",0xc1d1ed,0x436a9b,silver,0xb1e4f7,.51,.488,.404,1.36,.117,16,.251,.11,
    {cloth:satin,drop:1.028,lining:ivory}),
  cut(14,"forest",0x44642b,0x1e4139,silver,0x89c57a,.49,.466,.493,1.31,.088,15,.284,.144,
    {drop:.907,lining:0x9dba59}),
  cut(15,"hours",0x15386e,0x151d5a,gold,0xcf3f35,.557,.46,.48,1.29,.121,18,.243,.156,
    {drop:1.016,lining:0xf4b961}),
  cut(17,"window",0x1a2974,0x130c38,gold,0x1577c3,.501,.475,.742,1.52,.084,15,.274,.198),
  cut(18,"melusine",0x107361,0x183345,silver,0x30b8a9,.487,.432,.863,1.36,.078,16,.191,.129,
    {cloth:silk,ermine:true}),
  cut(21,"rose",0xa23254,0x751632,gold,0xc82b4e,.438,.443,.295,1.38,.103,14,.239,.119,
    {damask:true}),
  cut(22,"primavera",0xffefdb,0x3c734a,gold,0xb10c3f,.458,.413,.241,1.44,.074,16,.253,.09,
    {cloth:silk}),
  cut(23,"dawn",0xf6ae8a,0xaa374a,gold,0xed7780,.497,.429,.383,1.57,.108,15,.28,.132,
    {cloth:satin}),
];

function bodice(d,P,small) {
  const k=sewing(), {panel}=k, {S,waist,rx,rz,mid,neck,shoulder}=P;
  const m=small?28:48, {i,cloth,mode}=d;
  const tall=neck-waist, end=1+.039/tall, low=d.cut<3;
  function top(a,t,pad=0) {
    const f=cos(a), side=sin(a), y=mix(neck,waist,t);
    const open=ease((neck-y)/.097), shoulderLine=ease((t-.187)*1.45);
    const waistLine=low?.697:1;
    const tuck=low?.03*sin(PI*ease((t-.36)*1.56)):.008*ease((t-.53)*2.4);
    const chest=sin(PI*ease((t-.157)*1.51));
    const w=mix(P.throat,mix(shoulder,rx,shoulderLine)-tuck,open);
    const r=mix(P.throat*.93,mix(.084,rz,shoulderLine)+(.021+.024*max(0,f))*chest-.31*tuck,open);
    if(d.cut===0) pad+=.0019*sin(t*94+1.53*f)*ease(t*3)*ease((1-t)*5);
    if(d.cut===3) pad+=.009*cos(a*(small?9:14)+.56*t)*open*ease((.94-t)*4);
    const centre=mix(P.nape,mid,ease(t));
    const seam=sin(PI*clamp(t/waistLine))*cos(2*a+.49*side*chest);
    return [S*side*(w+pad),S*y,S*(centre+f*(r+pad)),.91+.071*f*f+.016*seam];
  }
  const neckAt=a=>{
    const f=cos(a);
    if(d.cut===0) return (.042+.086*max(0,f)**2)/tall;
    if(d.cut===1) return (.062+.078*abs(f)**.65)/tall;
    if(d.cut===2) return (.051+.068*max(0,f))/tall;
    if(d.cut===3) return .039/tall;
    if(d.cut===4) return (.033+.092*max(0,-f))/tall+.86*max(0,f)**5;
    return (.046+(.067+.041*f)*ease((abs(f)-.62)*5))/tall;
  };
  const line=(a,t,pad=0)=>top(a,neckAt(a)+t/tall,pad);
  const linen=[0xe8d6b7,0x212045,0xf6dbac,0x751c25,0xdaeaff,0xede0c8,0xc0def0,0x31143f,
    0x172955,0x911427,0xffdf99,0x211426,ivory,0x5d1015,0x3d4522,0x13114b,
    0x281528,0x181339,0x122538,0x9d5a19,0xe6d0ae,0xffe7d3,ivory,0xe2a971][i];
  // A scalloped partlet closes the last few centimetres above the orphrey.
  const neckEdge=a=>neckAt(a)*(d.cut===5?.51:.567)+.004*cos(a*10)/tall;
  if(d.cut===4 || d.cut===3) {
    panel(m,small?5:9,(a,t)=>top(a,.006+t*(end-.012)),i===19?0x523524:linen,fur,true,d.cut===4?49:51,[6,2,i===19?5:2]);
  } else {
    panel(m,5,(a,t)=>top(a,mix(.005,neckEdge(a)+.016,t),-.01*(1-t)**2),P.skin??ivory,fur,true,-1,[1,1,14]);
    const chain=(a,t)=>top(a,(-.002+.006*t+.01*max(0,cos(a))**5)/tall,-.006+.007*cos(a)**2);
    panel(m,1,chain,d.facing,satin,true,i+24,[9,1,mode]);
    k.gem(chain(0,1),.005*S,ivory,.009*S,.005*S,5,3);
    panel(m,4,(a,t)=>top(a,mix(neckEdge(a),neckAt(a)+.055,t),.001),linen,silk,true,51,[28,1,13]);
    const edge=(a,t)=>top(a,neckEdge(a)+t*.011,.004);
    panel(m,1,edge,d.braid,gilt);
    const n=small?10:19;
    for(let j=0;j<n;j++) {
      const a=(2*j/(n-1)-1)*1.13, r=S*(j%2?.0036:.0054);
      k.gem(edge(a,.53),r,j%4===0?d.stone:ivory,r,r,4,2);
    }
  }
  const belt=(a,v,pad=.016)=>{
    const dip=low?.039*max(0,cos(a))**3:0;
    return top(a,1+(dip-.018+(v-.5)*(low?.045:.058))/tall,pad);
  };
  if(d.cut===5) {
    panel(m,small?6:11,(a,t)=>top(a,mix(neckAt(a),end,t),.006),d.ground,cloth,true,i,[4,1.58,d.damask?2:mode]);
    panel(m,2,(a,t)=>line(a,t*.035,.016),d.facing,satin,true,50,[24,1,mode]);
    for(const v of [0,.032]) panel(m,1,(a,t)=>line(a,v+t*.005,.019),d.braid,gilt);
    for(let j=-6;j<=6;j++) {
      const a=j*.102;
      const r=S*(j%2 ? .0047 : .0066);
      k.gem(line(a,.017,.023),r,ivory,r,r,small?5:8,small?3:5);
    }
    panel(m,3,(a,t)=>belt(a,t),d.facing,velvet,true,i+24,[14,1,mode]);
    for(const v of [0,.9]) panel(m,1,(a,t)=>belt(a,v+t*.1,.02),d.braid,gilt);
    for(const a of [0,PI]) jewel(k,d,belt(a,.5,.026),S*(i===23 ? .035 : .029),small,a,i===23 ? .82:1.22);
    const c=line(0,.048,.027);
    jewel(k,d,c,S*(i===22 ? .013 : .018),small);
    if(i===21) panel(12,5,(a,t)=>top(PI+.43*(a/PI-1),.43+.29*t,.017),d.facing,silk,false,62);
    for(const s of pair) k.gem(line(s*.16,.041,.025),.005*S,ivory,.009*S,.005*S,5,3);
    k.gem([c[0],c[1]-.036*S,c[2]],S*.009,ivory,S*.017,S*.009,6,4);
  } else if(d.cut===2) {
    panel(m,small?9:14,(a,t)=>top(a,mix(neckAt(a),1,t),.005),[0xbf8236,0xe4923d,0xdb8723,0x934721][i-8],satin,true,49,[6,3,5]);
    // One continuous breast of ermine. Leave the gold kirtle visible at the sides.
    const cut=(a,t,pad=0)=>{
      const v=a/PI-1, b=v*(.455+.913*(1-t)**3+.36*t**6);
      return top(b,mix(neckAt(b),1.089-.087*v*v,t),.021+pad);
    };
    panel(m/2,small?12:20,cut,ivory,fur,false,48,[2,3,i===11?7:4]);
    for(const s of pair) {
      const strip=(a,t,pad=0)=>cut(PI+s*(PI-.5*a/tau),t,pad);
      panel(3,20,(a,t)=>strip(a,t,.005),ivory,fur,false,51,[1,4,2]);
      panel(1,20,(a,t)=>strip(a*.18,t,.008),d.braid,gilt,false);
      jewel(k,d,top(s*.958,.193,.034),.021*S,small,s*.9);
      panel(2,12,(a,t)=>top(s*.958*t,.314-.121*t*t+a*.002,.035),d.braid,gilt,false);
    }
    panel(m/2,2,(a,t)=>cut(a,.965+.035*t,.007),d.facing,satin,false,24+i,[6,1,mode]);
    panel(m/2,1,(a,t)=>cut(a,1,.007-.024*t),d.braid,gilt,false);
    panel(2,20,(a,t)=>top((a/PI-1)*.024,.303+.711*t,.029),d.braid,gilt,false);
    for(let j=0;j<4;j++) {
      const y=.324+j*.187;
      jewel(k,d,top(0,y,.037),S*(.025-.003*j),small,0,i===10?1:1.25);
      for(const s of pair) k.gem(top(s*(.223-.023*j),y,.032),.006*S,ivory,.008*S,.006*S,5,2);
    }
  } else {
    const n=d.cut===0 ? (small?25:46) : (small?9:16);
    panel(m,n,(a,t)=>top(a,mix(neckAt(a),d.cut===3?1.028:end,t),.006),d.ground,cloth,true,i,[4,2,d.damask?2:mode]);
    if(d.cut===3) {
      const turned=i===12 || i===14;
      const collar=(a,t,pad=0)=>{
        const pleat=.01*cos(a*12);
        const r=.085+(turned ? .128 : .083)*t+pleat+pad;
        if(turned) return [S*r*sin(a),S*(neck-.047+.074*sin(PI*t)-.063*t*cos(a)),S*(P.nape+r*cos(a))];
        return [S*r*sin(a),S*(neck-.072+t*(.161-.107*cos(a))+.014*cos(a*12)*t),S*(P.nape+r*cos(a))];
      };
      panel(m,5,(a,t)=>collar(a,t),i===12?ivory:d.ground,i===12?fur:cloth,true,i===12?48:i,[6,1,i===12?4:mode]);
      panel(m,3,(a,t)=>collar(a,.65+t*.35,.005),d.facing,satin,true,i+24,[11,1,mode]);
      panel(m,4,(a,t)=>{
        const p=collar(a,t,-.008);
        p[1]-=S*(turned ? .013 : .004);
        return p;
      },d.lining,i===12?fur:silk,true,i===12?48:i,[6,1,i===12?4:2]);
      panel(m,2,(a,t)=>{
        const p=collar(a,1,.006-.014*t+.004*sin(PI*t));
        p[1]-=S*(turned ? .013 : .004)*t;
        return p;
      },i===12?ivory:d.braid,i===12?fur:gilt);
      jewel(k,d,top(0,turned?.484:.37,.034),.029*S,small);
    } else if(d.cut===4) {
      for(const s of pair) {
        const stole=(a,t,pad=0)=>{
          const v=a/tau, b=s*(1-v)*(.38+.56*(1-v)+.75*t);
          return top(b,.103+.87*v,.022+(d.ermine ? .016 : .011)*sin(PI*t)+pad);
        };
        panel(6,17,(a,t)=>stole(a,t),d.ermine?ivory:d.facing,d.ermine?fur:velvet,false,d.ermine?48:i,[3,1,d.ermine?4:2]);
        for(const v of [0,.949]) panel(14,1,(a,t)=>stole(a,v+.051*t,.005),d.braid,gilt,false);
      }
      panel(m,3,(a,t)=>belt(a,t*1.38-.16,.021),d.facing,velvet,true,i+24,[11,1,mode]);
      for(const v of [-.16,1.14]) panel(m,1,(a,t)=>belt(a,v+.078*t,.024),d.braid,gilt);
      jewel(k,d,belt(0,.5,.032),.037*S,small,0,.92);
      for(const s of pair) for(let j=-1;j<=1;j++) {
        k.gem(belt(.254*s,.5+j*.29,.028),.008*S,ivory,.008*S,.008*S,6,3);
      }
    } else {
      panel(m,2,(a,t)=>line(a,t*.042,.018),d.facing,satin,true,i+24,[13,1,mode]);
      for(const v of [0,.038]) panel(m,1,(a,t)=>line(a,v+.005*t,.021),d.braid,gilt);
      if(d.cut===1) {
        panel(4,12,(a,t)=>line(.068*(a/PI-1),.042+t*(tall-.181),.014),d.facing,velvet,false);
        for(let j=0;j<16;j++) k.gem(line(0,.049+j*(tall-.19)/15,.018),.0065*S,gold,.008*S,.008*S,6,3,gilt);
        panel(m,2,(a,t)=>belt(a,t),d.facing,satin,true,50,[14,1,mode]);
        for(let j=0;j<14;j++) {
          const a=j*tau/14;
          jewel(k,d,belt(a,.52,.024),.02*S,small,a,1.1);
        }
      } else {
        for(const s of pair) for(let j=0;j<10;j++) {
          panel(1,3,(a,t)=>top(s*PI*.5+.19*(2*t-1),.26+.056*j+.049*t*s+.01*a/tau,.009),d.braid,gilt,false);
        }
        jewel(k,d,line(PI,.04,.026),.017*S,small,PI);
        jewel(k,d,line(0,.045,.028),.022*S,small);
        if(i===0 || i===2) k.gem(line(0,.085,.029),.009*S,ivory,.014*S,.01*S);
        if(i===1) {
          panel(12,6,(a,t)=>line(.36*(a/PI-1),.073*t+.009,.022),d.facing,silk,false,54);
          panel(10,4,(a,t)=>belt(.41*(a/PI-1),1.26+t*.93,.022),d.facing,silk,false,55,[1,1,1]);
        }
        if(i===3) for(let j=0;j<3;j++) for(let q=0;q<3-j;q++) {
          k.gem(line(.135*(q-1+.5*j),.079+.015*j,.031),.009*S,d.stone,.01*S,.009*S,6,3,crystal);
        }
      }
    }
    if(d.cut===3) {
      panel(m,2,(a,t)=>belt(a,t,.018),d.facing,velvet,true,i+24,[10,1,mode]);
      jewel(k,d,belt(0,.5,.031),.03*S,small);
    }
    if(d.cut===0) {
      for(const j of [0,1]) {
        const band=(a,t,p=0)=>{
          const base=j?.022:.057, dip=(j?.029:.061)*max(0,cos(a))**3;
          return top(a,1+(dip-base+t*(i===2?.033:.025))/tall,.015+j*.005+p);
        };
        panel(m,2,(a,t)=>band(a,t),d.facing,satin,true,i===2?26:50,[i===2?9:18,1,mode]);
        panel(m,1,(a,t)=>band(a,.12*t,.003),d.braid,gilt);
      }
      jewel(k,d,belt(0,.16,.028),.024*S,small);
    }
  }
  if(d.cut===4 || d.cut===5) {
    const count=small?11:19;
    const chain=(a,t)=>{
      const f=a/PI-1;
      return top(f*1.09,.126+.238*(1-f*f)+t*.018,.021);
    };
    panel(24,1,chain,d.braid,gilt,false);
    for(let j=0;j<count;j++) {
      const a=tau*(j+.5)/count, r=S*(j%2 ? .005 : .007);
      k.gem(chain(a,.5),r,j%4===1?d.stone:ivory,r,r,small?4:6,small?2:3);
    }
    if(d.cut===4) {
      jewel(k,d,top(0,.418,.024),.021*S,small);
      panel(m,2,(a,t)=>top(a,.031+.059*t,.006),d.facing,velvet,true,50,[11,1,mode]);
    }
  }
  if(i===0 || i===2 || i===12 || i===16 || i===18) {
    const fall=d.cut===0?.11:d.cut===3?.13:.087;
    const start=d.cut===0?.096/tall+neckAt(0):d.cut===3?.48:.438;
    panel(6,5,(a,t)=>top((a/PI-1)*.35,start+t*fall/tall,.029),i===12?0x154281:d.stone,silk,false,i,[1,1,15]);
    for(const s of pair) {
      const c=(a,t)=>top(s*(.19+.76*t),start+.021-.148*t+.01*a/tau,.033);
      panel(1,10,c,d.braid,gilt,false);
      for(let j=0;j<6;j++) {
        const r=(j%3?.0045:.006)*S;
        k.gem(c(PI,(j+.5)/6),r,j%3?ivory:d.stone,r*1.31,r,4,2);
      }
    }
  }
  if(d.cut!==2) {
    // Shape the back with a pair of fitted seams and pearl fastenings.
    for(const s of pair) panel(1,small?6:11,(a,t)=>{
      const angle=PI+s*(.51+.29*(1-t)**2+.036*a/tau);
      return top(angle,mix(neckAt(angle),.929,t),.009);
    },d.facing,silk,false);
    const n=low?11:6;
    for(let j=0;j<n;j++) {
      const v=mix(d.cut===4?.44:.245,.858,(j+.5)/n);
      k.gem(top(PI,v,.015),S*.0068,j%3?ivory:d.braid,S*.007,S*.0064,small?4:5,2);
    }
  }
  return k.finish();
}

function sleeve(d,P,s,small) {
  const k=sewing(), {panel}=k, {S}=P, m=small?12:22;
  const arm=(a,t,pad=0)=>{
    const {c,B,F}=P.armAt(t);
    const r=mix(.054,.032,t)+pad+.004*sin(PI*t);
    return c.map((v,i)=>(v+S*r*(cos(a)*B[i]+sin(a)*F[i]))*(i===0?s:1));
  };
  const cap=(a,t,pad=0)=>{
    const p=arm(a,t,pad);
    const open=ease((t+.054)/.214);
    const q=p.map((x,i)=>mix(P.sh[i]*(i===0?s:1)+S*[s*-.078,.017,0][i],x,.42+.58*Math.sqrt(open)));
    // The cap follows the shoulder slope until the outer arm takes its weight.
    q[1]=min(q[1],S*(P.neck-.03)-.46*max(0,s*q[0]-.083*S)+pad*S);
    return q;
  };
  if(d.cut!==5) {
    const robe=d.cut===2;
    const base=robe?0xc1812d:d.ground;
    panel(m,small?10:17,(a,t)=>cap(a,mix(-.035,1.038,t),.003),base,d.cloth,true,
      robe?49:d.i,[2,3,robe?5:d.damask?2:d.mode]);
    for(const edge of d.cut===4?[.893]:[.217,.92]) {
      const width=d.cut===4 ? .18:edge<.5 ? .049 : .08;
      const turn=d.cut===4 && edge>.5 && d.ermine;
      panel(m,3,(a,t)=>cap(a,edge+width*t,.008+(edge<.5 ? .0025 : .009)*sin(t*PI)),turn?ivory:d.facing,turn?fur:satin,true,
        turn?48:d.i+24,[7,1,turn?4:d.mode]);
      panel(m,1,(a,t)=>cap(a,edge+.009*t,.01),d.braid,gilt);
      if(d.cut===4) panel(m,1,(a,t)=>cap(a,edge+width-.014*t,.015),d.braid,gilt);
    }
    if(d.cut===1) for(let j=0;j<10;j++) {
      k.gem(arm(.15,.51+.043*j,.008),.007*S,d.braid,.007*S,.007*S,5,3,gilt);
    }
    return k.finish();
  }
  for(const [lo,hi] of [[-.033,.1],[.43,.595]]) {
    panel(m,small?4:7,(a,t)=>cap(a,mix(lo,hi,t),.004+sin(PI*t)*(.011+.005*cos(7*a+t))),ivory,silk);
    for(let j=0;j<8;j++) {
      const u=j*PI/4;
      panel(1,4,(a,t)=>cap(u+.228*(a/tau-.5)+.17*t,mix(lo,hi,t),.01+.014*sin(t*PI)),d.facing,satin,false);
      const at=cap(u+.15,hi,.016);
      k.gem(at,S*.008,d.braid,S*.009,S*.008,5,3,gilt);
      if(j%2===0) for(const dir of pair) {
        panel(2,5,(a,t)=>cap(u+.15+dir*t*.49+.225*(a/tau-.5),hi+t*.113,.016+.005*sin(t*PI)),
          d.i===23?0xb13952:d.facing,satin,false,50,[1,2,d.mode]);
      }
    }
  }
  for(const [lo,hi] of [[.079,.463],[.566,1.03]]) {
    panel(m,small?4:7,(a,t)=>arm(a,mix(lo,hi,t),.006+.003*cos(5*a)),d.ground,d.cloth,true,d.i,[2,1.31,d.mode]);
    for(const v of [lo,hi-.057]) {
      panel(m,2,(a,t)=>arm(a,v+t*.059,.014),d.facing,satin,true,50,[10,1,d.mode]);
      panel(m,1,(a,t)=>arm(a,v+t*.011,.017),d.braid,gilt);
    }
  }
  return k.finish();
}

// Open sleeves hang from the elbow. Store them at rest on a vertical arm,
// with the two sides mirrored, so that the lining keeps the same weight.
function stream(d,s,small,S,stand=false) {
  const k=sewing(), {panel}=k, leaf=d.cut===3, narrow=d.cut===1, n=small?9:15;
  const m=narrow?(small?6:12):small?16:32;
  const tube=(a,t,pad=0)=>{
    const edge=abs(a/PI-1), v=a/PI-1, full=(leaf ? .183 : .119);
    const b=(a-PI)*(1-.29*ease(t*3.5)+.086*t*t)+PI;
    const fold=cos(5*a+t)*(d.i===13 ? .021 : .013);
    const radius=.046+full*t**.78+fold+pad;
    const x=narrow ? (.012+.07*v)*ease(t*7)+sin(9*t)*.012+.009*cos(a*2+t) : radius*sin(b);
    const z=narrow ? .011*cos(.5*a)-t*.194-.03*sin(PI*t)+.024*sin(6*t)+pad : radius*cos(b)*.96-t*t*.195;
    const cut=narrow?(d.i===4 ? .098 : .059)*edge**1.93 : .083*edge**3.8;
    const length=d.drop-cut-(narrow?0:.045*max(0,-sin(b)));
    const dag=[.009,.021,.016,.014][d.i-12];
    const point=narrow?(d.i===4 ? .011*cos(3*a):.008*sin(a)):.009*sin(a*2);
    const depth=length*t+(leaf?dag*cos(a*8)*t**5:point*t);
    let side=.227+x+t**1.63*(narrow ? .119:full+.111);
    if(stand) {
      const waist=1.058+d.waist, u=clamp((waist-1.167+depth+.024)/waist);
      const dx=mix(.129,d.width,fullness(d,u))+.033+.061*u+.083*ease((u-.67)*4)-side;
      side+=.5*(dx+hypot(dx,.045));
    }
    return [s*side,1.167-depth,.016+z,(pad<0 ? .73 : .82)+.17*cos(5*a+t)];
  };
  panel(m,n,(a,t)=>tube(a,t),d.ground,d.cloth,false,d.i,[narrow?1:4,4,d.mode]);
  panel(m,n,(a,t)=>tube(a,t,-.008),narrow?d.ground:d.lining,silk,false,d.i,[narrow?1:4,4,narrow?d.mode:2]);
  panel(m,2,(a,t)=>tube(a,.91+.09*t,.004),d.facing,silk,false,d.i+24,[narrow?2:11,1,d.mode]);
  panel(m,2,(a,t)=>tube(a,.91+.09*t,-.012),d.facing,silk,false,d.i+24,[narrow?2:11,1,d.mode]);
  panel(m,1,(a,t)=>tube(a,1,.006-.015*t),d.braid,gilt,false);
  for(const side of [0,1]) {
    const edge=(a,t,pad=0)=>tube(side*tau+(1-side*2)*a*(narrow ? .047 : .052),t,pad);
    panel(2,n,(a,t)=>{
      const p=edge(a,t,.006);
      p.push(t*10,a/tau);
      return p;
    },d.facing,satin,false,d.i+24,[1,1,d.mode]);
    panel(1,n,(a,t)=>edge(0,t,.009-.019*a/tau),d.braid,gilt,false);
  }
  if(leaf) {
    for(let i=0;i<8;i++) {
      panel(small?2:4,4,(a,t)=>{
        const lobe=d.i===14 ? .91+.16*cos(4*PI*t):1;
        const b=(i+.5+.43*lobe*(a/PI-1)*sin(.17+(PI-.19)*t)**(d.i===12 ? .35:1))*tau/8;
        const p=tube(b,.949,.01+.019*sin(t*PI));
        const reach=d.i===13 ? .124-.028*cos(i*2.4):d.i===12 ? .069 : .083;
        p[1]-=reach*(.82+.18*sin(b))*t;
        return p;
      },i%2?d.lining:d.braid,satin,false,d.i+24,[1,1,d.mode]);
    }
  }
  return k.finish().scale(S,S,S);
}
function stocking(P,s) {
  const k=sewing(), {S,knee,ank}=P;
  k.panel(10,6,(a,t)=>{
    const r=S*(.031+.021*ease((1-t)*1.5)+.006*sin(t*tau));
    return [s*mix(knee[0],ank[0],t)+r*sin(a),mix(knee[1]+.032*S,ank[1]-.027*S,t),
      mix(knee[2],ank[2],t)+r*cos(a)-.008*S*sin(PI*t)];
  },0xf9e9d3);
  return k.finish();
}

const trunk = ["Neck","Spine","Spine1","Spine2","Pelvis","L_Clavicle","R_Clavicle"];
// A figure's skin ends at its original shirt. Match the neck below that
// edge to a small sample at the front of its own throat.
const necks=new WeakMap();
function complexion(body,person) {
  if(necks.has(body)) return necks.get(body);
  const mesh=person?.getObjectByProperty("isSkinnedMesh",true), g=mesh?.geometry;
  const uv=g?.attributes.uv;
  if(!uv || !globalThis.document?.createElement) return 0xe5b58d;
  const [,y,z]=body.joint("Neck"), {points,head}=body;
  let best=-1, score=Infinity;
  for(let j=0;j<body.count;j++) if(head[j]===1) {
    const d=abs(points[j*3])+abs(points[j*3+1]-y-.017)+abs(points[j*3+2]-z-.051);
    if(d<score) { score=d; best=j; }
  }
  const corner=g.index?.array.indexOf(best) ?? best;
  const group=g.groups.find(b=>b.start<=corner && corner<b.start+b.count);
  const tex=[mesh.material].flat()[group?.materialIndex??0]?.map;
  const img=tex?.image;
  let colour=0xe5b58d;
  if(img?.width && best>=0) {
    const target=document.createElement("canvas");
    target.width=target.height=1;
    const c=target.getContext("2d");
    const v=uv.getY(best);
    c.drawImage(img,uv.getX(best)*img.width-2,(tex.flipY?1-v:v)*img.height-2,4,4,0,0,1,1);
    const [r,g,b]=c.getImageData(0,0,1,1).data;
    if(r>b && r>=g && g>28) colour=r*65536+g*256+b;
  }
  necks.set(body,colour);
  return colour;
}

function measurements(d,p) {
  const { S } = p, waist = p.sp0[1]/S+.016+d.waist;
  const shoulder=p.sh[0]/S+.005;
  const rx=min(.135,shoulder*.609)+max(0,-d.waist)*.34, rz=rx*.815+.004;
  return { ...p, waist, shoulder, rx, rz, mid:p.sp0[2]/S+.026, neck:p.neckBaseY/S+.006,
    throat:p.neckHalfX/S+.006, nape:p.neckZMid/S };
}

export function gown(d,pattern,room) {
  const skirts=new WeakMap();
  return {
    place:"garment", tuck, wearer:"any", under:[.009,.014,.007],
    trim:m=>thinAtLens(embroider(m,pattern)),
    covers(x,y,z,limb,body) {
      return !/Hand|Finger|Foot|Toe/.test(limb) && y>body.joint("L_Foot")[1]+.015;
    },
    async make(body,{ profileOf,low,person }) {
      const P = measurements(d,profileOf(body));
      if(d.cut!==3 && d.cut!==4) P.skin=complexion(body,person);
      const lower=skirt(d,P,low);
      skirts.set(body,lower.attributes.position.count);
      await breath();
      const upper=bodice(d,P,low);
      await breath();
      return [
        {geometry:lower,bone:"Pelvis"},
        ...d.drop?pair.map(s=>({geometry:stream(d,s,low,P.S),bone:"Pelvis"})):[],
        { geometry:upper, limbs:trunk },
        ...[-1,1].map(s => ({geometry:stocking(P,s),bone:s>0 ? "L_Calf" : "R_Calf"})),
        ...[-1,1].map(s => {
          const arm = s>0 ? "L_" : "R_";
          return { geometry:sleeve(d,P,s,low), limbs:[arm+"UpperArm",arm+"Forearm",arm+"Hand",arm+"Clavicle"] };
        }),
        {geometry:headdress(d,body,low),bone:"Head"},
      ];
    },
    motion: (mesh,body) => swing(mesh,body,d,skirts.get(body),room),
  };
}

// The waist rides the hips. Farther down each hoop hangs towards gravity and
// follows the knees with a delay. Fold it over the lap when the feet come up.
function swing(mesh,body,d,lowerCount,room) {
  const { geometry:g, skeleton:{ bones,boneInverses } } = mesh;
  const { position:base, skinIndex:at, skinWeight:by } = g.attributes;
  const hip = bones.findIndex(b=>b.name.endsWith("_Pelvis")), pelvis = bones[hip];
  const knees = ["L","R"].map(s=>bones.find(b=>b.name.endsWith(s+"_Calf")));
  const ankles = ["L","R"].map(s=>bones.find(b=>b.name.endsWith(s+"_Foot")));
  const feet = ["L","R"].map(s=>bones.find(b=>b.name.endsWith(s+"_Toe0")));
  const arms = ["L","R"].map((s,i)=>({
    elbow:bones.find(b=>b.name.endsWith(s+"_Forearm")),
    arm:bones.find(b=>b.name.endsWith(s+"_UpperArm")), finger:bones.find(b=>b.name.endsWith(s+"_Finger2")),
    sign:i ? -1 : 1, base:new T.Quaternion(), applied:new T.Quaternion(), angle:0, held:false,
  }));
  const centre = new T.Vector3().fromArray(body.joint("Pelvis"));
  const S = (body.joint("Neck")[1]-body.joint("L_Foot")[1])/1.38;
  const waist = body.joint("Spine")[1]+S*(.016+d.waist);
  // The shop keeps the cut for future wearers. Only this copy moves.
  const position = base.clone().setUsage(T.DynamicDrawUsage);
  g.setAttribute("position",position);
  let count = 0;
  while (count<at.count && at.getX(count)===hip && by.getX(count)===1) count++;
  const rest = base.array, out = position.array, v = new T.Vector3();
  const matrix = new T.Matrix4(), turn = new T.Matrix4(), X = new T.Vector3(), Z = new T.Vector3();
  const up = new T.Vector3(0,1,0), k = [new T.Vector3(),new T.Vector3()], point=v.clone();
  const shoulder=v.clone(), axis=v.clone(), forward=v.clone(), local=matrix.clone(), Y=v.clone();
  const calves=[{},{}];
  const level=matrix.clone(), origin=v.clone(), across=v.clone(), aheadOf=v.clone(), atFoot=[v.clone(),v.clone()];
  let flight, dais;
  function onFloor() {
    flight=null;
    dais=null;
    if(!room?.group.parent) return;
    level.copy(room.group.matrixWorld).invert();
    origin.setFromMatrixPosition(pelvis.matrixWorld).applyMatrix4(level);
    across.copy(X).transformDirection(level);
    aheadOf.copy(Z).transformDirection(level);
    const p=room.plan.dais;
    if(abs(origin.y-p.v-S)<.5 && hypot(origin.x-p.u,origin.z-p.w)<p.radius+1.55) dais=p;
    flight=room.plan.flights?.find(f=>abs(origin.x-f.u)<f.half+1.3 && abs(origin.z-f.w)<f.width+.2);
    if(flight && abs(origin.y-S-floorHeight(origin.x))>.6) flight=null;
  }
  function floorHeight(u) {
    const {u:mid,half,left,right,rise}=flight;
    // The last rise belongs to the landing. Allow for the projecting nosings.
    const along=half+(u-mid)*Math.sign(right-left)+.032;
    const count=round(abs(right-left)/rise);
    // A facet bridging two treads must clear the riser between its vertices.
    const f=along*(count-1)/(2*half);
    const slope=max(0,min(count,1+f));
    return min(left,right)+rise*slope+.024;
  }
  function support(side,z,drop,weight) {
    const u=origin.x+S*(side*across.x+z*aheadOf.x);
    if(flight) {
      const y=(floorHeight(u)-origin.y)/S;
      return max(y,mix(drop,y+.011,weight));
    }
    const w=origin.z+S*(side*across.z+z*aheadOf.z);
    const step=dais.height*ease((dais.radius+.15-hypot(u-dais.u,w-dais.w))/.16);
    return max(drop,(dais.v+step+.009-origin.y)/S);
  }
  // Find the smallest outward turn that leaves the palm just clear of the hoop.
  // A raised hand and a hand already extended towards the handlebars stay free.
  function clearSkirt(j,h,sit) {
    const {arm,finger,sign}=j;
    point.setFromMatrixPosition(finger.matrixWorld).applyMatrix4(matrix).multiplyScalar(body.metres).sub(centre);
    shoulder.setFromMatrixPosition(arm.matrixWorld).applyMatrix4(matrix).multiplyScalar(body.metres).sub(centre);
    const u=shoulder.dot(X)*sign/S, depth=abs(point.dot(Z))/S;
    point.sub(shoulder);
    const dx=point.dot(X)*sign/S, dy=point.dot(Y)/S;
    const top=((waist-centre.y)-shoulder.dot(Y))/S;
    let a=0, b=.8;
    for (let pass=0;pass<6;pass++) {
      const q=(a+b)/2, x=u+dx*cos(q)-dy*sin(q);
      const t=clamp((top-dx*sin(q)-dy*cos(q)+.067)/(waist/S-d.hem));
      const f=fullness(d,t), side=mix(.152,d.width,f)+(d.cut===3 ? .136 : d.drop ? .107 : .065), front=mix(.12,d.depth,f)+.06;
      if(t>0 && (x/side)**2+(depth/front)**2<1) a=q;
      else b=q;
    }
    j.angle+=(a*(1-sit)-j.angle)*(1-exp(-h*18));
    j.base.copy(arm.quaternion);
    axis.copy(forward).transformDirection(local.copy(arm.parent.matrixWorld).invert());
    j.applied.setFromAxisAngle(axis,sign*j.angle*Math.sign(local.determinant())).multiply(j.base);
    arm.quaternion.copy(j.applied);
    j.held=true;
  }
  let yaw, swing=0, speed=0, lag=0, twist=0, previous, slope=0;
  let seat="";
  function seated({mode}) {
    seat=mode;
    if(mode) step(0,mode==="drive");
  }
  pelvis.addEventListener("seatpose",seated);
  mesh.addEventListener("removed",()=>pelvis.removeEventListener("seatpose",seated));
  function step(dt,driving) {
    pelvis.updateWorldMatrix(true,true);
    matrix.multiplyMatrices(pelvis.matrixWorld,boneInverses[hip]);
    X.setFromMatrixColumn(matrix,0).normalize();
    X.y = 0; X.normalize(); Z.crossVectors(X,up);
    forward.copy(Z);
    if (matrix.determinant()<0) Z.negate();
    onFloor();
    const angle = Math.atan2(Z.x,Z.z), delta = angle-(yaw ?? angle);
    yaw = angle;
    const scale = v.setFromMatrixColumn(matrix,0).length()/body.metres;
    const height = v.setFromMatrixPosition(pelvis.matrixWorld).y/scale;
    const rise = (height-(previous ?? height))/max(dt,.01);
    previous = height;
    slope += (max(-1,min(1,rise))-slope)*min(.35,dt*6);
    turn.extractRotation(matrix).invert();
    X.applyMatrix4(turn); Z.applyMatrix4(turn);
    Y.copy(up).applyMatrix4(turn);
    matrix.invert();
    for (let i=0;i<2;i++) {
      k[i].setFromMatrixPosition(knees[i].matrixWorld).applyMatrix4(matrix).multiplyScalar(body.metres);
      k[i].sub(centre).divideScalar(S);
      atFoot[i].setFromMatrixPosition(ankles[i].matrixWorld).applyMatrix4(matrix)
        .multiplyScalar(body.metres).sub(centre).divideScalar(S);
    }
    for(let j=0;j<2;j++) {
      const c=calves[j], a=k[j], b=atFoot[j];
      c.x=a.dot(X); c.y=a.dot(Y); c.z=a.dot(Z);
      c.dx=b.dot(X)-c.x; c.dy=b.dot(Y)-c.y; c.dz=b.dot(Z)-c.z;
    }
    const l = k[0].dot(Z), r = k[1].dot(Z), ahead = (l+r)*.5;
    const toe = foot=>point.setFromMatrixPosition(foot.matrixWorld)
      .applyMatrix4(matrix).multiplyScalar(body.metres).sub(centre).dot(Z)/S;
    const heels=atFoot[0].dot(Z), other=atFoot[1].dot(Z), rear=min(heels,other), foot=(heels+other)*.5;
    const strideRoom=max(0,max(toe(feet[0]),toe(feet[1]))+.21-d.depth);
    const heelRoom=max(0,-rear+.177);
    const highHeel=atFoot[heels<other?0:1].dot(Y);
    const kneeAt=clamp((waist/S-centre.y/S-highHeel-.085)/(waist/S));
    const openAt=1/max(.24,kneeAt-.187);
    const bottom=min(atFoot[0].dot(Y),atFoot[1].dot(Y))-.047;
    const width=max(abs(k[0].dot(X)),abs(k[1].dot(X)))+.145;
    const lift=max(k[0].dot(Y),k[1].dot(Y));
    // The rider reaches both pedals even at the two dead centres.
    const ride=seat==="bike"?1:0;
    const sit=driving||seat?1:ease((ahead-.17)*5.35);
    const calf=max(l,r)+.137, heel=max(heelRoom,-min(l,r)+.143);
    const fast=ease((max(-rear,l,r)-.096)*10);
    const spreadKnee=max(0,width-.255+.03*fast)+.251*max(0,-rear-.145);
    const lifted=j=>min(atFoot[j].dot(Y)+.202,k[j].dot(Y)-.013);
    const left=lifted(0), right=lifted(1);
    const h = min(.04,dt);
    if(!seat) for(const j of arms) clearSkirt(j,h,sit);
    speed += (58*(l-r-swing)-10*speed)*h;
    swing += speed*h;
    lag += (clamp(-sin(delta)*5+.5)-.5-lag)*h*10;
    twist += (lag-twist)*h*8;
    const bend = (swing*.29+twist)*(1-sit);
    if(d.drop) {
      for(const {elbow,arm,sign} of arms) {
        arm.updateWorldMatrix(false,true);
        point.setFromMatrixPosition(elbow.matrixWorld).applyMatrix4(matrix).multiplyScalar(body.metres).sub(centre);
        const ax=point.dot(X)/S, ay=point.dot(Y)/S, az=point.dot(Z)/S;
        const length=(count-lowerCount)/2;
        const start=lowerCount+(sign>0?length:0);
        for(let j=start*3;j<(start+length)*3;j+=3) {
          const depth=1.167-rest[j+1]/S, tail=ease(depth/d.drop);
          let y=ay-depth*(1-sit*.65);
          const sx=rest[j]/S-sign*.227, sz=rest[j+2]/S-.016;
          const roomAt=fullness(d,clamp((waist/S-ay-centre.y/S+depth)/(waist/S)));
          const clear=mix(.16,d.width,roomAt)+.077;
          const gap=clear-abs(ax+sx);
          const span=.5*(gap+hypot(gap,d.cut===1?.071:.123))*ease(depth*3.3);
          const lateral=sign*(.045+ride*.108);
          const x=ax+sx*(1-sit*.74)+tail*(twist*.147+lateral)+span*sign*(1-sit);
          const z=az+sz*(1-sit*.66)+tail*(sign*swing*.15+sit*.18);
          if(flight||dais) y=support(x,z,y,tail*.47);
          else if(!sit) y=max(y,bottom-.031);
          out[j]=centre.x+S*(X.x*x+Y.x*y+Z.x*z);
          out[j+1]=centre.y+S*(X.y*x+Y.y*y+Z.y*z);
          out[j+2]=centre.z+S*(X.z*x+Y.z*y+Z.z*z);
        }
      }
    }
    for (let i=0;i<lowerCount*3;i+=3) {
      const t=clamp((waist-rest[i+1])/(waist-d.hem*S)), lower = ease(t*2.3);
      const x = rest[i]/S, z = (rest[i+2]-centre.z)/S, y = (rest[i+1]-centre.y)/S;
      const b=bend*t, w=sit*ease(t*4), fold=ease((t-.355)*1.47);
      const fan=ease((t-.21+.097*fast)*(2.16+1.28*fast));
      const quad=clamp(z*6.5)*max(0,calf-.174-.098*t)*ease((t-.091)*3.01);
      const stride=clamp(z*6.2)*strideRoom*ease((t-.26)*2);
      const volume=fullness(d,t);
      const limit=mix(.119,d.depth,volume)+d.train*.38*t**3;
      const reachBack=heel*ease((t-.187)*openAt);
      const sweep=clamp(-z*5.3)*max(0,reachBack-limit+.044*volume);
      const sway=lower*(.21*ahead+.2*(l-r)*x);
      // Gather the train across the thighs. Change the centre of each
      // lower fold from the knees towards the ankles as the legs reach.
      const round=1/(.152+(d.width-.152)*volume+.01);
      // Open the side gores before the leading knee reaches the hip.
      // The front and the back panels then wrap around the same wide arc.
      const hipRoom=fast*(1-sit)*ease(t*10)*ease((.47-t)*4)*.071;
      const extra=clamp(abs(x)*7)*Math.sign(x)*(spreadKnee*fan+hipRoom);
      let side=mix(x+z*b+extra,x*round*(width+.039*fold+ride*.024),w);
      const front=z/(.132+(d.depth-.132)*volume+.008);
      const depth=front/(1+max(0,-front-.88)*.99);
      const knee=lift+.055+.075*depth;
      // Stopped astride the frame, one foot rests high on its pedal.
      const across=ride?ease(.5+side*1.32):0;
      const drape=ride?mix(right,left,across):bottom+(driving ? .084:0);
      const lap=mix(knee,drape+.023*depth,fold)+ride*.029*sin(PI*fold);
      const seatedZ=ride?mix(mix(other,heels,across),mix(r,l,across),.54):foot+(driving ? .12:0);
      const reach=mix(ahead,seatedZ,fold)+.028;
      const ridingBack=ride*max(0,-depth)*.014;
      const pool=max(0,slope*z*1.1-.05)*ease((t-.45)*1.85);
      const length=mix(.117,driving ? .241 : .205,fan)+ride*(.069-.054*fold);
      let back=mix(z-x*b+sway+max(stride,quad)-sweep,reach*ease(t*2.86)+depth*length+ridingBack,w);
      let drop=mix(y+t*t*(.014+abs(b)*.067)+(flight?0:pool),lap,w);
      // When running the calf can lie nearly horizontal. Keep both the
      // knee and the foot inside each fold, including between sampled hoops.
      if(ride ? t>.12 : fast && sit<.5 && t>.037) for(const c of calves) {
        if(ride) {
          const dx=side-c.x, dz=back-c.z;
          if(abs(dx)>.36 || abs(dz)>.57) continue;
          const along=clamp((dx*c.dx+dz*c.dz)/(.0001+c.dx*c.dx+c.dz*c.dz));
          const gap=(dx-along*c.dx)**2+(dz-along*c.dz)**2;
          const high=c.y+along*c.dy+.117;
          // Spread the contact over several gores. A rounded knee keeps
          // a sharp ridge from chasing the crank around each revolution.
          if(gap<.139) {
            const lift=high-drop;
            drop+=.5*(lift+hypot(lift,.062))*ease((.139-gap)*8.4);
          }
          if(side*c.x>0 && abs(dz)<.27 && abs(side)<abs(c.x)+.092) {
            side+=Math.sign(side)*(abs(c.x)+.092-abs(side))*ease((.27-abs(dz))*5)*ease((.24-abs(dx))*6)*ease(abs(side)*15);
          }
        } else {
          const high=max(c.y,c.y+c.dy), low=min(c.y,c.y+c.dy);
          if(drop>high+.19 || drop<low-.343) continue;
          const f=c.dy<-.03?clamp((drop-c.y-.174)/c.dy):1;
          const dx=side-c.x-f*c.dx, dz=c.z+f*c.dz;
          const w=fast*ease((.334-abs(dx))*5.75)*ease((high+.19-drop)*8)*ease((drop-low+.343)*3.4);
          const front=ease((z+.045)*11);
          back+=max(0,max(c.z,dz)+.132-back)*w*front;
          back-=max(0,back-min(c.z,dz)+.105)*w*(1-front);
        }
      }
      if((flight||dais) && sit<.44 && t>.31) drop=support(side,back,drop,ease((t-.7)*3.5));
      else if(!sit) drop=max(drop,min(bottom-.028,-.857));
      const weight = ease(t*(4+5.25*fast*(1-sit)));
      out[i] = mix(rest[i],centre.x+S*(X.x*side+Y.x*drop+Z.x*back),weight);
      out[i+1] = mix(rest[i+1],centre.y+S*(X.y*side+Y.y*drop+Z.y*back),weight);
      out[i+2] = mix(rest[i+2],centre.z+S*(X.z*side+Y.z*drop+Z.z*back),weight);
    }
    position.needsUpdate = true;
  }
  // The headpiece occupies the last faces of the same draw. Leave it on
  // its hook when the wearer chooses a hat from the table.
  const head=bones.findIndex(b=>b.name.endsWith("_Head"));
  let stop=g.index.count;
  while(stop && at.getX(g.index.getX(stop-1))===head) stop--;
  step.hat=other=>g.setDrawRange(0,other?stop:g.index.count);
  step.reset=()=>{
    for(const j of arms) {
      if(j.held && j.arm.quaternion.equals(j.applied)) j.arm.quaternion.copy(j.base);
      j.held=false;
    }
  };
  return step;
}


// Pin the same pieces on a padded form.
export function displayed(d,compact) {
  const P={S:1,waist:1.058+d.waist,rx:.109+max(0,-d.waist)*.34,rz:.095,mid:0,neck:1.5,shoulder:.18,
    sh:[.174,1.424,0],throat:.06,nape:0,
    armAt(t) { return {c:[.19+.096*t,1.417-.554*t,.061*t*t],B:[.984,.171,0],F:[0,0,1]}; }};
  return [skirt(d,P,compact),bodice(d,P,compact),...pair.map(s=>sleeve(d,P,s,compact)),
    ...d.drop?pair.map(s=>stream(d,s,compact,1,true)):[],headdress(d,null,compact)];
}
