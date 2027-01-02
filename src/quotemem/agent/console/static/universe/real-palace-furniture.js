import { books } from "./real-palace-fresco.js";
import { suspensionOffset } from "./real-palace-plan.js";
/* Dimensions here include the clearance of a chair's arms and the overhang of a table. */
import { upstairs } from "./real-palace-upstairs.js";

const { PI, sin, cos, sqrt, abs }=Math;
const gold=0xdcb05f, gilt=0xad7c36, white=0xfff8e7, silk=0xaed3cf, rose=0xe6adb4, wood=0x764535;
const leaf=0x487041, pair=[-1,1], half=PI/2;
const blooms=[0xc45668,0xfca29a,0xffe7ce,0xe69fb3,0xf4cf8a,0xb7a3d6,0xfff8e6];

export function* furnish(r,plan,b,winter) {
  const { box,pad,face,flat,here,model,oval,rod,quad,picture,solids,mirrors,low }=b;
  const { id,height:H,u0,u1,w0,w1 }=r;
  const U=(u0+u1)/2,W=(w0+w1)/2;
  const v=r.v0||0;
  const solid=(u,w,hu,hw,top,turn=0)=>solids.push({u,v,w,hu,hw,top,turn});
  function sit(u,w,yaw,h=.46) {
    b.seats.push({u,v:v+h,w,yaw});
  }
  function rug(x,z,w,d,a=0,c=white) {
    here(x,0,z,a);
    flat(0,.018,0,w,d,c,5,[.001,.001,.498,.498]);
  }
  function turned(x,y,z,profile,c=gold,f=1,k=10) {
    for(let i=2;i<profile.length;i+=2) {
      rod([x,y+profile[i-2],z],[x,y+profile[i],z],profile[i-1],profile[i+1],c,f,k,i===2,i===profile.length-2);
    }
  }
  const flame=b.flame;
  function candle(x,y,z,s=1) {
    rod([x,y,z],[x,y+.18*s,z],.018*s,.016*s,white);
    flame(x,y+.18*s,z,.062*s);
  }
  function posy(x,y,z,s=1,phase=0) {
    const top=model("vase",x,y,z,s,phase,white,14);
    for(let i=0;i<(low?15:24);i++) {
      const a=i*2.4+phase, d=s*sqrt(i/(low?15:24))*.284, h=top+s*(.369-d/s*.83+.053*cos(i*7));
      const dx=cos(a),dz=sin(a), u=x+dx*d,w=z+dz*d;
      rod([x,top-.045*s,z],[u,h,w],s*.007,.003,leaf,0,3);
      const l=dx*.105*s,m=dz*.105*s;
      const blade=(t,v)=>{
        const b=.42*sin(t*PI)*v;
        return [x+(d+.08*s)*dx*t+m*b,top+s*(.18*sin(t*2.91)-.145*t*t-.052*abs(b)),z+(d+.08*s)*dz*t-l*b];
      };
      for(const v of pair) for(let j=0;j<4;j++) {
        const t=j/4;
        quad(blade(t,0),blade(t,v),blade(t+.25,v),blade(t+.25,0),v<0?leaf:0x608248);
      }
      const color=blooms[(i+phase)%blooms.length], rad=s*(.047+.015*sin(i*5));
      oval(u,h,w,rad,rad*.85,rad,color,2);

      const petals=low?6:11;
      for(let j=0;j<petals;j++) {
        const k=a+j*2.4, e=rad*cos(k),f=rad*sin(k), outer=j/petals;
        const petal=(t,v)=>{
          const r=(.26+.97*outer)*(.44+.69*sin(t*1.38))-.32*v*v;
          const y=.93*t+.51*(1-outer)-.22*v*v-.34*cos(a-k);
          return [u+e*r+f*v*.7,h+rad*y,w+f*r-e*v*.7];
        };
        for(const l of pair) {
          const strips=low||j<4?1:2;
          for(let m=0;m<strips;m++) {
            const v=l*m/strips,q=l*(m+1)/strips;
            quad(petal(0,v),petal(0,q),petal(.94,q),petal(.94,v),color,2);
            if(low||j>=4) quad(petal(.94,v),petal(.94,q),petal(1.07,q),petal(1.07,v),i%5?color:0xffc4bc,2);
          }
        }
      }
    }
  }
  function mirror(x,y,z,a,w,h) {
    here(x,y,z,a);
    mirrors.push([x,y,z,a,w,h]);
    for(const s of pair) {
      for(const [d,t,f,c] of [[.058,.126,0,white],[.008,.033,1,gilt],[.046,.029,1,gold],[.109,.022,1,gold]]) {
        box(s*(w/2+d),0,f*.052,t,h+2*d,.06,c,f);
        box(0,s*(h/2+d),f*.052,w+2*d,t,.06,c,f);
      }
    }
    face(0,h/2+.224,.071,.98,.408,white,3,[.751,.751,.248,.248]);
  }
  function consoleAt(x,z,a,flowers=true) {
    here(x,0,z,a);
    const y=model("console",0,.012,0,1.1,0,white,14);
    box(0,y,.007,1.72,.038,.64,white,13);
    solid(x,z,.86,.325,y,a);
    if(flowers) posy(0,y+.02,0,1.1,x<0?1:3);
    return y+.02;
  }
  function seat(x,z,a,type="chair",c=silk,s=1) {
    here(x,0,z,a);
    const sofa=type==="sofa", slim=type==="stool";
    model(type,0,.019,0,s,0,c,9,s*(sofa?1.22:1),s*(sofa?1.17:1));
    for(const t of sofa?pair:[0]) sit(x+t*.341*s*cos(a),z-t*.341*s*sin(a),a,.46*s);
    solid(x,z,(sofa?.79:slim?.338:.424)*s,(slim?.334:.39)*s,1.07*s,a);
  }
  function light(x,z,size) {
    const main=id==="salon", stair=id==="stairs", arms=main?12:6;
    const [dx,dz]=suspensionOffset(id);
    const base=main?4.57:stair?5.43:H-1.36*size;
    const scale=main?1:stair?.51:size*.37;
    here(x+dx,base,z+dz,0,scale);
    const wire=(p,q,d=.012,e=d,c=0xffd887)=>rod(p,q,d,e,c,19,main?5:4,false,false);
    const top=((main?6.57:H+(books[id]?.[7]||0))-base)/scale;
    wire([0,.15,0],[0,top,0],.023,.014);
    const ring=(r,h,d,n=arms*2)=>{
      const p=i=>[r*cos(i*2*PI/n),h,r*sin(i*2*PI/n)];
      for(let j=0;j<n;j++) wire(p(j),p(j+1),d);
    };
    const prism=(p,h,d)=>{
      const [x,y,z]=p;
      const at=(j,r,t)=>[x+r*cos(PI*j/3),y-h*t,z+r*sin(PI*j/3)];
      const tip=[x,y-h,z];
      for(let i=0;i<6;i++) {
        const a=at(i,d,.59),c=at(i+1,d,.59);
        quad(p,a,c,p,0xcde5f0,20);
        quad(a,tip,c,a,white,20);
      }
    };
    // Petals rolled up out of the bowl and the little flared glass sockets.
    const pitch=2*PI/arms;
    ring(.31,.33,.021);
    ring(.79,.258,.011);
    if(main) ring(.315,.372,.009);
    wire([0,.02,0],[0,.15,0],.043,.092);
    prism([0,.035,0],.296,.079);
    for(let i=0;i<arms;i++) {
      const a=i*pitch;
      const at=(r,h,t=0)=>[r*cos(a+t),h,r*sin(a+t)];
      const arm=[[.035,.117],[.17,.148],[.31,.33],[.49,.47],[.63,.41],[.703,.27],[.79,.258],[.79,.38]];
      for(let j=1;j<arm.length;j++) wire(at(...arm[j-1]),at(...arm[j]),.016,.019);
      if(main) {
        for(const side of pair) {
          let p=at(.05,.09);
          for(let j=1;j<=7;j++) {
            const t=j/7,q=at(.051+.26*t,.09+.24*t*t,side*.196*sin(PI*t));
            wire(p,q,.011,.007);
            p=q;
          }
        }
        let hook=at(.5,.47);
        for(let j=1;j<=12;j++) {
          const b=j*.48,r=.128*(1-j/15),next=at(.5+r*sin(b),.597-r*cos(b));
          wire(hook,next,.01);
          hook=next;
        }
        wire(at(.31,.33),at(.31,.215),.006);
        prism(at(.31,.215),.132,.029);
        for(let j=0;j<6;j++) {
          const chain=t=>at(.79,.258-.11*sin(PI*t),pitch*t);
          wire(chain(j/6),chain((j+1)/6),.005);
          if(j%2) prism(chain(j/6),j===3?.16:.086,.022);
        }
      }
      if(!(i%2)) {
        wire(at(.31,.33),at(.147,1.19),.009);
        wire(at(.147,1.19),at(0,1.41),.011);
      }
      const [u,,w]=at(.79,0);
      wire(at(.79,.26),at(.79,.148),.007);
      prism(at(.79,.148),.21,.043);
      wire(at(.79,.367),at(.79,.403),.026,.067);
      rod(at(.79,.398),at(.79,.52),.046,.086,white,21,9,false,false);
      wire(at(.79,.512),at(.79,.521),.086,.087);
      candle(u,.402,w,main?1.13:1.65);
    }
    wire([0,1.27,0],[0,1.412,0],.063,.031);
    prism([0,1.28,0],.296,.069);
  }
  const hearth=plan.hearths.find(t=>t.room===id);
  if(hearth) {
    const {u,w,width}=hearth, x=width/2;
    here(u,0,w);
    solid(u,w+.326,x+.25,.31,1.29);
    box(0,.54,.116,width,.99,.06,0x442c29);
    box(0,.053,.375,width+.61,.08,.72,0xbcaaa1,13);
    for(const s of pair) {
      const k=s*(x+.09);
      box(k,.583,.316,.23,1.06,.49,0xf3e3d3,13);
      box(k,.195,.35,.29,.26,.52,white);
      turned(k,.27,.535,[0,.082,.08,.066,.16,.082,.61,.061,.72,.122,.8,.097],0xeedccd,13);
      box(k,1.032,.34,.32,.14,.57,gold,1);
      box(k,.639,.61,.019,.65,.015,gold,1);
      turned(s*x*.73,.076,.49,[0,.076,.065,.058,.18,.02,.22,.062,.29,.02],gilt);
    }
    box(0,1.096,.332,width+.414,.231,.52,white,13);
    face(0,1.091,.598,width,.25,white,3,[0,.752,.375,.246]);
    box(0,1.212,.34,width+.55,.046,.566,gold,1);
    box(0,1.26,.336,width+.59,.06,.61,white,13);
    box(0,.184,.415,width*.87,.11,.26,0x412420);
    for(let j=0;j<11;j++) {
      const t=j*.106-.53;
      const h=.099+.198*cos(16*t)**2+.106*cos(4*t)**2,z=.34+.07*sin(j);
      flame(t,.222,z,h,.056);
      flame(t-.033,.211,z+.067,h*.63,.037);
      rod([t-.087,.18,.46],[t+.19,.24,.427],.043,.058,0x4b3027,0,5);
    }
    const main=id==="salon";
    const h=main?Math.min(2.68,H-3):Math.min(1.72,H-2.35);
    if(id!=="stars") {
      const art={salon:3,music:0,tea:6,bedroom:1,boudoir:2,toilette:5,morning:7};
      picture(0,1.53+h/2,.127,h*.742,h,art[id]);
    }
    for(const s of pair) {
      const a=s*(x+.014);
      turned(a,1.29,.39,[0,.098,.045,.071,.053,.031,.14,.051,.26,.014,.31,.055,.34,.051]);
      candle(a,1.63,.39,1.28);
    }
    if(main) {
      model("clock",0,1.29,.35,1.56);
      if(winter) for(let j=0;j<39;j++) {
        const t=j/38, y=1.19-.137*sin(PI*3*t);
        oval(t*2.44-1.22,y,.66,.105,.075,.097,j%2?0x305346:0x426448);
        for(const s of pair) {
          rod([t*2.44-1.22,y,.671],[t*2.44-1.147,y+.129*s,.758],.046,.001,leaf,0,5);
        }
        if(j%3===0) oval(t*2.44-1.22,y-.045,.752,.039,.042,.039,j%2?gold:0xaa3631,1);
      }
    }
    yield;
  }
  if(id==="vestibule") {
    light(U,W,1.17);
    for(const s of pair) {
      consoleAt(3.58*s,-2.48,PI);
      here(3.58*s,0,-2.12,PI);
      picture(0,2.66,0,1.35,1.88,s<0?4:7);
      yield;
    }
  }
  if(id==="salon") {
    light(U,W,1);
    yield;
    rug(-2.98,5.45,4.76,3.99,-.055);
    seat(-4.86,5.63,half+.12,"sofa",0xc7e0dc,1.22);
    seat(-1.58,4.54,-.95,"chair",0xb1d7d3,1.06);
    seat(-1.612,6.46,-2.14,"chair",0xb1d7d3,1.06);
    yield;
    here(-3.21,0,5.51,half+.08);
    solid(-3.21,5.51,.775,.49,.55,half+.08);
    const y=model("coffee",0,.023,0,1,0,white,14);
    posy(-.434,y,-.04,.75,1);
    for(let i=0;i<6;i++) {
      const x=i*.079-.07,z=.13*sin(4*i);
      box(x,y+i*.002+.003,z,.081,.003,.122,white,0,i);
      oval(x,y+i*.002+.006,z,.014,.002,.017,i%2?0xb82138:0x302531);
    }
    yield;
    mirror(3.52,2.59,-1.57,0,1.63,2.59);
    consoleAt(3.52,-1.23,0);
    yield;
  }
  function leg(x,z,h,s) {
    const k=x<0?-1:1, l=z<0?-1:1;
    const profile=[[0,.03,.016],[.043,.048,.023],[.08,.021,.003],[.21,.02,-.033],
      [.52,.034,-.018],[.73,.053,.024],[.85,.078,.041],[.95,.076,.016],[1,.067,0]];
    const at=([y,,d])=>[x+k*d*s,y*h+.02,z+l*d*s];
    for(let i=1;i<profile.length;i++) {
      const p=profile[i-1],q=profile[i];
      rod(at(p),at(q),p[1]*s,q[1]*s,i<3||i===7?gold:white,i<3||i===7?1:13);
    }
  }
  function score(x,y,z) {
    box(x,y,z,.61,.39,.027,wood,13,0,-.21);
    box(x,y-.19,z+.062,.648,.031,.098,gold,1);
    for(const s of pair) {
      const a=x+.142*s;
      box(a,y,z+.023,.278,.36,.004,white,0,0,-.21);
      for(let j=0;j<5;j++) {
        const v=j*.062-.134;
        for(let i=0;i<5;i++) {
          const t=v+i*.008;
          box(a,y+t,z+.026-.213*t,.231,.0015,.0014,wood);
        }
        if(!low) for(let i=0;i<9;i++) {
          const t=v+.014+.018*sin(j*6+i*1.3);
          box(a+i*.025-.107,y+t,z+.029-.213*t,.008,.006,.002,0x2f2225);
          box(a+i*.025-.104,y+t+.011,z+.028-.213*t,.0015,.024,.002,0x2f2225,0,0,-.21);
        }
      }
    }
  }
  if(id==="salon") {
    // The bent side of the grand follows the shortening strings.
    const a=-1.19,x=3.81,z=5.53;
    here(x,0,z,a); solid(x,z,.79,1.24,1.12,a);
    const lacquer=0x295952;
    const edge=t=>.76-.49*(.5-.5*cos(PI*t))-.111*sin(2*PI*t);
    const key=(u,t,y)=>[u,y,.88-t*2.09];
    const lid=(u,t)=>[u*.79-.16,1.078+(u+.76)*.614,.88-t*2.09];
    for(const k of [-.654,.654]) leg(k,1.095,.75,1.12);
    for(const k of [-.647,.139]) leg(k,-1.105,.75,1.12);
    for(let i=0;i<18;i++) {
      const l=i/18,h=l+1/18,j=edge(l),k=edge(h);
      quad(key(-.76,l,1),key(j,l,1),key(k,h,1),key(-.76,h,1),0xc4985a,13);
      quad(key(-.76,l,.76),key(-.76,h,.76),key(k,h,.76),key(j,l,.76),lacquer,13);
      quad(lid(-.76,l),lid(j,l),lid(k,h),lid(-.76,h),white,7,[1/2,.5+(1-h)*.5,.24*(j+.76)/1.52,.0276]);
      rod(lid(j,l),lid(k,h),.019,.019,gold,1);
      for(const [p,q] of [[j,k],[-.76,-.76]]) {
        quad(key(p,l,.76),key(q,h,.76),key(q,h,1.06),key(p,l,1.06),lacquer,13);
        for(const v of [.773,.98,1.057]) rod(key(p,l,v),key(q,h,v),.009,.009,gold,1,4);
      }
    }
    box(-.246,.91,-1.211,1.048,.305,.035,lacquer,13);
    rod(lid(-.76,0),lid(.76,0),.023,.023,gold,1);
    rod(lid(-.76,1),lid(edge(1),1),.023,.023,gold,1);
    rod([.735,1.05,.31],lid(edge(.22),.22),.013,.013,gilt,1);
    box(0,.833,1.028,1.52,.145,.376,lacquer,13);
    box(0,.782,1.224,1.52,.014,.014,gold,1);
    box(0,.942,.867,1.52,.247,.067,lacquer,13);
    face(0,.983,.903,1.419,.153,lacquer,3,[0,.751,.375,.249]);
    for(const s of pair) {
      const k=s*.717;
      box(k,.941,1.037,.088,.21,.358,wood,13);
      turned(k,1.046,.942,[0,.042,.01,.043,.03,.018,.092,.012,.101,.05,.11,.05,.122,.023]);
      candle(k,1.168,.942,1.12);
      rod([s*.069,.74,1.07],[s*.089,.098,1.07],.022,.018,lacquer,13);
      oval(s*.063,.079,1.17,.027,.01,.115,gold,1);
    }
    for(let i=0;i<49;i++) {
      const t=(i-24)*.027;
      if(!low) rod([t,1.017,.825],[t,1.017,t<.25?-1.145:-1.06+(t-.25)*3.46],.002,.002,gold,1,3);
    }
    score(0,1.247,.67);
    yield;
    seat(x+1.73*sin(a),z+1.73*cos(a),a+PI,"stool",0xe4bcad);
  }
  if(id==="music") {
    here(-9.55,0,5.36,-.58); solid(-9.55,5.36,.625,.264,1.98,-.58);
    oval(0,.111,0,.611,.11,.23,wood,13);
    for(const s of pair) oval(.46*s,.065,0,.097,.057,.212,gold,1);
    rod([.393,.17,0],[-.49,1.642,0],.162,.051,0xaa6034,13,14);
    rod([.302,.17,.102],[-.51,1.65,.042],.017,.011,gold,1);
    for(const s of pair) {
      rod([.29,.174,s*.143],[-.49,1.644,s*.052],.012,.006,gold,1);
      for(let j=0;j<10;j++) {
        const t=j/10;
        oval(.298-.796*t,.328+1.36*t,(.144-.091*t)*s,.021,.036,.009,gilt,1);
      }
    }
    turned(.463,.132,0,[0,.102,.07,.087,.11,.117,.18,.058,.26,.073,.31,.052,1.414,.047,
      1.48,.072,1.53,.081,1.59,.055,1.642,.105,1.69,.09,1.76,.038,1.817,.061,1.888,.001]);
    for(let i=0;i<8;i++) {
      const a=i*PI/4;
      rod([.463+.052*cos(a),.438,.052*sin(a)],[.463+.048*cos(a),1.54,.048*sin(a)],.009,.006,gilt,1,4);
    }
    const neck=t=>[-.526+t,1.668-.153*sin(4.55*t)+.041*cos(6*t),0];
    for(let i=0;i<32;i++) {
      const t=i/32,p=neck(t),q=neck(t+1/32);
      rod(p,q,.057,.057,wood,13,8);
      rod([p[0],p[1]+.056,0],[q[0],q[1]+.056,0],.016,.016,gold,1,4);
      if(i>=3&&i<30) {
        rod([p[0],p[1],.038],[p[0],1.648-t*1.63,.038],.0033,.0033,i%7===2?0xa52241:gold,1,3);
        rod(p,[p[0],p[1],.079],.012,.011,gold,1,4);
      }
    }
    yield;
    here(-8.27,0,4.86,-.624);
    solid(-8.27,4.86,.327,.247,1.43,-.624);
    turned(0,0,0,[.02,.18,.055,.174,.096,.069,.13,.045,.18,.059,.22,.029,.81,.023,.85,.04,
      .91,.027,1.16,.019],wood,13);
    score(0,1.21,0);
    seat(-9.18,6.37,PI+.33,"stool",0xbdcedd,.92);
    here(-6.85,0,6.25,-half);
    solid(-6.85,6.25,.247,.25,1.4);
    posy(0,model("stand",0,.012,0,1.18),0,.95,3);
    yield;
  }
  if(id==="music") {
    light(U,W,.96);
    rug(U,5.18,5.06,3.25,0,0xcadfff);
    seat(-12.74,5.23,half,"sofa",0xc5dafa,1.14);
    yield;
  }
  function writing(x,z,a,vanity=false) {
    here(x,0,z,a);
    solid(x,z,.935,.417,.868,a);
    const enamel=vanity?0xffead9:wood;
    for(const s of pair) for(const t of pair) leg(.792*s,t*.291,.765,.966);
    box(0,.68,0,1.68,.201,.69,enamel,13);
    for(let i=-1;i<=1;i++) {
      box(.55*i,.684,.349,.539,.17,.044,vanity?rose:0x945733,13);
      face(.55*i,.68,.373,.55,.16,enamel,3,[0,.75,.375,.25]);
      oval(.55*i,.693,.399,.026,.021,.024,gold,1);
    }
    box(0,.795,0,1.84,.047,.81,gold,1);
    box(0,.834,0,1.868,.042,.829,vanity?white:0x704135,13);
    if(vanity) {
      posy(-.668,.86,-.195,.74,2);
      const silver=0xd3d3d6;
      for(let i=0;i<6;i++) {
        const u=.581+.176*cos(i*2.4),w=-.062+.187*sin(i*2.4),h=.142+.068*cos(i*5);
        b.contact(u,.858,w,.061);
        turned(u,.858,w,[0,.048,.023,.061,h*.59,.058,h*.8,.038,h,.016],i%3?0xbcdce7:silver,i%3?10:13);
        turned(u,.88,w,[0,.062,.008,.062],gold,1);
        turned(u,.856+h,w,[0,.021,.02,.027,.028,.018,.054,.034,.079,.018],i%2?silver:gold,i%2?13:1,8);
      }
      for(let j=0;j<28;j++) {
        const t=PI*j/14;
        oval(.187*cos(t)-.075,.875,.154+.121*sin(t),.014,.014,.014,j===7?0x537f90:white,13);
      }
      oval(-.076,.87,.326,.033,.012,.048,0x3c7a7e,13);
      box(-.437,.889,.178,.194,.068,.136,0x96576a,2);
      box(-.437,.923,.178,.199,.009,.139,gold,1);
      for(const s of pair) oval(-.438+s*.046,.947,.178,.021,.027,.018,white,10);
    } else {
      flat(0,.86,0,1.11,.616,0x305653,13);
      box(-.06,.864,.043,.274,.004,.398,white,0,.13);
      for(let i=0;i<10;i++) box(-.07,.868,-.085+.014*i,.172+.014*sin(i),.001,.002,wood,0,.13);
      turned(.342,.859,.1,[0,.067,.072,.069,.101,.036,.124,.043],0x283b42,13);
      rod([.342,.95,.1],[.578,1.36,-.012],.004,.009,gold,1);
      for(let i=0;i<22;i++) {
        const y=i*.01,u=.456+y*.56,v=1.152+y,d=.034*sin(i*.14);
        rod([u-d,v+.058,.04-y*.25],[u+d,v-.016,.04-y*.25],.006,.003,white,0,3);
      }
      posy(-.728,.857,-.139,.81,2);
    }
  }
  function book(x,y,z) {
    box(x,y,z,.399,.03,.246,0x813339);
    for(const s of pair) {
      box(x+.094*s,y+.029,z,.187,.041,.239,0xcbb690);
      for(let j=0;j<6;j++) {
        const a=j/6,d=(j+1)/6, v=t=>y+.058+.022*sin(t*2.84);
        quad([x+.189*a*s,v(a),z+.122],[x+.189*d*s,v(d),z+.122],
          [x+.189*d*s,v(d),z-.122],[x+.189*a*s,v(a),z-.122],white);
        if(!low&&j>0&&j<5) for(let i=0;i<14;i++) {
          const w=z-.093+.013*i;
          const p=(t,z)=>[x+.189*t*s,v(t)+.001,z];
          quad(p(a,w),p(d,w),p(d,w+.0016),p(a,w+.0016),wood);
        }
      }
    }
    box(x+.015,y+.068,z+.042,.012,.002,.293,0xb93143);
  }
  if(v || id==="stairs") {
    yield* upstairs(r,plan,b,{solid,sit,light,rug,turned,candle,posy,mirror,consoleAt,seat,leg,book});
    return;
  }
  if(id==="boudoir") {
    mirror(u1-.136,1.715,-.19,-half,.945,1.325);
    writing(u1-.622,-.19,-half,true);
    yield;
    seat(u1-1.63,-.19,half,"stool",rose,.856);
    yield;
    here(-18.25,0,5.24,.28);
    sit(-18.54,5.54,.28,.615);
    solid(-18.25,5.24,1.27,.519,1.19,.28);
    for(const s of pair) for(const t of pair) leg(1.057*s,t*.357,.35,.79);
    box(0,.338,0,2.262,.122,.843,white,13);
    box(0,.398,0,2.294,.027,.866,gold,1);
    pad(0,.488,0,1.166,.152,.457,rose);
    pad(-1.077,.769,0,.164,.454,.465,rose);
    pad(-.791,.766,0,.179,.148,.381,white);
    for(const s of pair) {
      turned(-1.102,.327,.426*s,[0,.05,.496,.031,.624,.051,.709,.037,.748,.064,.817,.01]);
      rod([-1.114,.393,s*.446],[-1.102,1.124,s*.461],.015,.034,gold,1);
    }
    book(.17,.642,.034);
    const shawl=(u,v)=>[u*.52+.481,.666+.022*sin(29*u)-.023*v*v-.404*v**14,.638*v-.157];
    for(let j=0;j<8;j++) for(let i=0;i<24;i++) {
      const p=(a,b)=>shawl((i+a)/24,(j+b)/8);
      quad(p(0,0),p(0,1),p(1,1),p(1,0),i===2||i===21?gold:0xb36a82,2);
      if(j===7) rod(p(0,1),shawl(i/24,1.026),.006,.002,white,2,3);
    }
    here(-20.47,0,5.71);
    solid(-20.47,5.71,.359,.359,.453);
    turned(0,.02,0,[0,.322,.395,.322],0x98c4b8,2,21);
    turned(0,.4,0,[0,.335,.057,.335],white,2,21);
    box(0,.461,0,.657,.012,.062,rose,2);
    for(const s of pair) oval(s*.069,.498,0,.084,.044,.042,rose,2);
    yield;
  }
  if(id==="boudoir") {
    light(U,W,.89);
    rug(U,5.19,5.23,3.23,0,0xffcdca);
  }
  if(id==="tea") {
    light(U,W,1);
    rug(U,5.26,4.95,3.29);
    here(U,0,5.18);
    solid(U,5.18,.814,.814,.809);
    const y=model("table",0,.016,0,1.16,0,white,14,.768);
    turned(0,y-.028,0,[0,.821,.022,.822],gold,1,42);
    turned(0,y-.002,0,[0,.791,.011,.791],white,13,42);
    const v=y+.011;
    for(const s of pair) {
      const h=model("saucer",s*.534,v,.036,1.24,0,white,14);
      model("cup",s*.534,h-.016,.036,1.25,s*.84,white,14);
      turned(.534*s,v+.056,.036,[0,.052,.002,.052],0x8b4721,13,18);
      rod([s*.303,v,.093],[s*.29,v+.009,.286],.006,.004,gold,1);
      oval(s*.29,v+.014,.286,.017,.005,.024,gold,1);
    }
    const t=model("pot",-.309,v,-.304,1.25,1.11,white,14);
    model("lid",-.309,t-.021,-.304,1.25,1.11,white,14);
    b.contact(.012,v,.138,.153);
    turned(.012,v,.138,[0,.092,.024,.069,.089,.032,.123,.204,.13,.209],white,13,24);
    turned(.012,v+.127,.138,[0,.213,.01,.213],gold,1,24);
    turned(.012,v+.136,.138,[0,.204,.006,.204],white,13,24);
    model("cake",.012,v+.143,.138,1.37);
    yield;
    posy(.173,v,-.365,.746,1);
    yield;
    for(const s of pair) {
      seat(U+s*1.322,5.2,-s*half,"stool",0xc3dbba,1.037);
      seat(U+s*.713,6.343,PI+s*.54,"stool",0xf6dfbb,.937);
    }
    for(let i=0;i<4;i++) {
      const a=-1.32+.337*(-1)**i, x=12.39+.187*i, z=-1.06+i*.741;
      here(x,0,z,a);
      model("screen",0,.016,0,1.232);
      for(const d of pair) {
        face(0,1.21+d*.633,.05,.73,.008,gold,1);
        face(d*.363,1.21,.05,.008,1.272,gold,1);
      }
      solid(x,z,.413,.058,2,a);
    }
    if(winter) {
      here(7.551,0,-.459);
      solid(7.551,-.459,.637,.637,2.724);
      turned(0,.016,0,[0,.205,.451,.307,.477,.31],0x803e3a,13);
      for(let i=0;i<7;i++) {
        const y=.41+i*.246,d=.603-.064*i;
        turned(0,y,0,[0,d,.617,.016],i%2?0x345846:0x275542,0,14);
        for(let j=0;j<14;j++) {
          const a=j*PI/7+i;
          oval((d-.045)*cos(a),y+.1+.041*cos(a*4), (d-.045)*sin(a),.035,.044,.035,
            j%3?0xffcc77:i%2?gold:0xae3733,j%3?11:1);
        }
      }
      oval(0,2.573,0,.081,.13,.081,gold,11);
    }
    yield;
  }
  if(id==="bedroom") {
    light(U,W,.89);
    rug(U,5.28,5.95,3.1,0,0xefdcec);
    const lavender=0xc8b3da;
    writing(20.795,5.383,-half);
    seat(19.71,5.39,half+.11,"stool",lavender,.9);
    yield;
    here(15.63,0,5.393,half);
    solid(15.63,5.393,1.337,1.22,3.72,half);
    for(const s of pair) for(const t of pair) {
      const x=s*1.103,z=t*1.152;
      leg(x,z,.35,.87);
      turned(x,.321,z,[0,.063,.71,.046,.81,.059,.95,.023,1.266,.022]);
      for(let j=0;j<12;j++) {
        const p=i=>[x*cos(i*PI/24)*.56+x*.44,1.58+1.655*sin(i*PI/24),z*cos(i*PI/24)*.72+z*.28];
        rod(p(j),p(j+1),.019,.019,gold,1,5);
      }
    }
    box(0,.416,0,2.283,.238,2.325,white,13);
    box(0,.552,0,2.302,.036,2.353,gold,1);
    box(0,.668,0,2.221,.241,2.294,white,2);
    pad(0,1.099,-1.117,1.114,.693,.101,lavender);
    for(const z of [-1.246,1.222]) {
      const h=z>0?.627:1.394;
      box(0,.417+h*.5,z,2.146,h,.089,white,13);
      face(0,.417+h*.5,z+.047,2.056,h*.91,lavender,3,[.001,.752,.373,.246]);
      for(const d of [-1,1]) box(0,.417+h*(.5+.46*d),z+.052,2.091,.016,.025,gold,1);
      for(const s of pair) box(s*1.055,.417+h*.5,z+.048,.018,h,.012,gold,1);
    }
    pad(0,.696,1.142,1.064,.327,.052,lavender);
    for(const s of pair) {
      pad(.519*s,.918,-.738,.495,.174,.301,white,.051*s,.32);
      pad(.421*s,1.036,-.479,.369,.141,.202,lavender,.084*s,.3);
    }
    yield;
    const bands=low?32:88;
    function pleats(count,depth,pt,c,trim) {
      for(let i=0;i<count;i++) for(let j=0;j<depth;j++) {
        const at=(a,b)=>pt((i+a)/count,(j+b)/depth);
        quad(at(0,0),at(1,0),at(1,1),at(0,1),trim(i,j)?gold:c,trim(i,j)?1:2);
      }
    }
    pleats(bands,10,(t,u)=>{
      const x=t*2-1;
      return [x*1.253,.872-.03*cos(u*18+x*4)-.599*x**22+.02*cos(t*57),u*1.292-.309];
    },lavender,(i,j)=>j===0);
    for(const s of pair) {
      pleats(bands,18,(t,u)=>{
        const k=.23+.76*Math.pow(abs(u-.321),1.299);
        const a=half*t;
        return [s*(1.111-.534*u**3-k*cos(a)+.076*sin(54*t+u*6)),.21+2.986*u,
          -1.187+.779*u**4+k*1.81*sin(a)+.078*cos(54*t+u*8)];
      },0xb29dc4,(i,j)=>j===6||i===bands-2);
    }
    pleats(2*bands,14,(t,u)=>{
      const a=2*PI*t,d=.839+.036*sin(28*a)+.085*(1-u);
      return [d*sin(a),2.822+.573*u-.171*abs(sin(a*3))*(1-u),.804*d*cos(a)];
    },lavender,(i,j)=>j===0);
    oval(0,3.351,0,.868,.261,.73,white,2);
    turned(0,3.355,0,[0,.895,.033,.893,.041,.722,.162,.564,.226,.151,.313,.096,.446,.011],gold,1,24);
    for(const s of pair) {
      oval(s*.154,.055,1.452,.083,.047,.191,rose,2,s*.265);
      oval(s*.17,.083,1.543,.074,.06,.111,rose,2,s*.265);
      oval(s*.17,.144,1.519,.063,.02,.019,gold,1);
    }
    yield;
  }
  if(id==="gallery") {
    for(const [i,o] of plan.openings.filter(o=>o.room===id).entries()) {
      const x=i===0?-17.83:o.at;
      if(i===1||i===3) light(x,W,.96);
      mirror(x,2.3,w1-.14,PI,i===0?1.16:1.64,3.19);
      here(x,0,w1-.64);
      solid(x,w1-.64,.26,.26,1.81);
      const h=model("stand",0,.012,0,1.27);
      model("candles",0,h,0,1.05,0,white,14);
      flame(0,h+.84,0);
      for(let j=0;j<6;j++) flame(.181*cos(j*PI/3),h+.754,.181*sin(j*PI/3));
      for(const s of pair) {
        const k=s*(i===0?.79:1.17);
        box(k,2.16,.384,.23,4.21,.172,white);
        for(const d of pair) box(k+d*.079,2.15,.292,.019,3.97,.02,gold,1);
        box(k,4.12,.39,.337,.116,.21,gold,1);
        box(k,.25,.39,.32,.476,.21,white);
      }
      yield;
    }
    here(u0+.43,0,W,half);
    solid(u0+.43,W,.328,.32,1.8);
    turned(0,.015,0,[0,.3,.15,.3,.18,.212,.94,.212,1,.264,1.111,.264],white,13,12);
    model("bust",0,1.14,0,1.59,0,white,8);
  }
  if(id==="cabinet") {
    rug(U,-4.91,5.276,3.243,0,0xeab69e);
    writing(U+.18,-5.747,PI);
    seat(U+.054,-4.732,PI+.157,"chair",0xb8c9a4);
    yield;
    here(15.57,0,-6.053);
    solid(15.57,-6.053,.416,.384,1.627);
    turned(0,.018,0,[0,.327,.065,.317,.11,.146,.217,.081,.29,.13,.539,.056,.621,.144,.77,.072],wood,13,14);
    oval(0,1.156,0,.366,.366,.366,0x638792,13);
    for(let j=0;j<42;j++) {
      const a=j*PI/21,p=t=>[.397*cos(t),1.156+.394*sin(t),.059*sin(t)];
      rod(p(a),p(a+PI/21),.013,.013,gold,1);
      const x=cos(a),z=sin(a);
      for(let i=0;i<6;i++) {
        const y=.719*sin(i*1.11+j*.17),d=.367*sqrt(1-y*y);
        if(sin(a*4+y*5)+cos(y*6-a*2)>.43)
          oval(x*d,1.156+y*.366,z*d,.052,.043,.043,0xcfa870,13);
      }
    }
    rod([0,.704,0],[0,1.576,0],.013,.013,gold,1);
    yield;
    const covers=[0x9b5243,0x465858,0x854537,0x553433,0x395150,0x9a7245];
    for(let j=0;j<2;j++) {
      const x=u0+1.116+j*2.186;
      here(x,0,-2.422,PI);
      solid(x,-2.422,1.08,.36,3.48);
      box(0,1.667,-.24,2.107,3.3,.109,0x442927);
      box(0,.456,0,2.114,.89,.58,wood,13);
      for(const s of pair) {
        box(s*1.004,1.678,0,.11,3.331,.616,wood,13);
        box(s,1.681,.314,.022,3.255,.011,gilt,1);
        face(s*.509,.454,.312,.933,.752,0x976246,3,[0,.751,.375,.248]);
        oval(s*.106,.494,.325,.025,.029,.037,gold,1);
      }
      box(0,3.318,0,2.177,.103,.691,wood,13);
      box(0,3.391,0,2.14,.026,.655,gold,1);
      for(let i=0;i<5;i++) {
        const y=.927+i*.465;
        box(0,y,.017,1.938,.048,.574,0x623d31,13);
        face(0,y,.314,1.918,.009,gilt,1);
        if(j===1) {
          for(let k=-1;k<=1;k++) {
            if(i%2) model("vase",k*.534,y+.024,0,.769,k,white,14);
            else {
              const h=model("saucer",k*.534,y+.024,0,1.341,0,white,14);
              model("cup",k*.534,h-.017,0,1.28,k,white,14);
            }
          }
        } else {
          for(let k=0;k<24;k++) {
            const h=.267+.123*abs(sin(i*6+j*7+Math.floor(k/3)*3.421))+.015*cos(k);
            const a=(k-11.5)*.0773, c=covers[(i+j+k+Math.floor(k/4))%6];
            box(a,y+.026+h/2,.051,.075,h,.298,c,13);
            for(const v of [.073,.087,h-.059,h-.041]) face(a,y+v,.201,.07,.005,gold,1);
            face(a,y+h-.111,.201,.046,.037,gilt);
          }
        }
      }
      if(j===1) {
        for(let i=-2;i<=2;i++) box(i*.473,2.111,.334,.028,2.332,.026,gilt,1);
        b.glass=[x,2.101,-2.773,PI,1.91,2.32];
      }
      yield;
    }
    here(u1-.171,0,W,-half);
    picture(0,2.193,0,1.778,2.514,5);
    light(U,W,.95);
  }
}