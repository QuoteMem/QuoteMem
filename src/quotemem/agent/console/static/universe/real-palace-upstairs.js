/* These plates share a texture. The star atlas, printed cotton and bobbin lace are
   drawn at their final resolution so a small device never uploads the larger plate. */
import { suspension } from "./real-palace-vaults.js";
import * as T from "./three.js";

const { sin,cos,PI,abs,hypot }=Math;
const half=PI/2, both=[-1,1], gold=0xd8ad5d, pearl=0xfff5e5, silver=0xc3cbd0, coral=0xc96a73;
const midnight=0x203658, brass=0xba8646, walnut=0x784831, blue=0x7896a0;
const chart=[.002,.002,.745,.996];

export async function needlework(low,work) {
  const scale=low?.5:1,N=1024*scale;
  const rgb=new Uint8Array(N*N*4);
  let seed=17;
  const rand=()=>((seed=seed*16807%2147483647)/2147483647);
  function dab(x,y,w,c) {
    const u=x*scale,v=y*scale,d=w*scale+.55;
    for(let j=Math.max(0,Math.floor(v-d));j<=v+d && j<N;j++) {
      for(let i=Math.max(0,Math.floor(u-d));i<=u+d && i<N;i++) {
        const a=Math.min(1,d-Math.sqrt((i-u)**2+(j-v)**2));
        if(a<=0) continue;
        const k=(j*N+i)*4;
        for(let m=0;m<3;m++) rgb[k+m]+=(((c>>(16-8*m))&255)-rgb[k+m])*a;
        rgb[k+3]=255;
      }
    }
  }
  function stroke(p,q,w,c) {
    const dx=q[0]-p[0],dy=q[1]-p[1],n=Math.ceil(hypot(dx,dy)*scale);
    for(let i=0;i<n;i++) dab(p[0]+dx*i/n,p[1]+dy*i/n,w,c);
  }
  function curve(fn,n,w,c) {
    for(let i=0;i<n;i++) stroke(fn(i/n),fn((i+1)/n),w,c);
  }
  await work(()=>{
    // The sky wash varies slowly. Stamp it in four-pixel blocks before drawing fine lines.
    const end=3*N/4;
    for(let j=0;j<N;j+=4) {
      const y=j/N-.5,k=j*N*4;
      for(let i=0;i<end;i+=4) {
        const x=i/N-.375,h=8*cos(x*6+y*3)+5*sin(47*x+6*sin(18*y))+1.5;
        for(let p=k+i*4;p<k+i*4+16;p+=4) {
          rgb[p]=25+h;rgb[p+1]=42+h;rgb[p+2]=77+h*1.34;rgb[p+3]=255;
        }
      }
      if(j<N/2) rgb.fill(255,k+end*4,k+N*4);
      rgb.copyWithin(k+N*4,k,k+N*4);
      rgb.copyWithin(k+N*8,k,k+N*8);
    }
  });
  const glow=0xffdf9c;
  const radial=(a,t)=>[384+344*t*cos(a),512+460*t*sin(a)];
  await work(()=>{
    for(let i=0;i<2500;i++) dab(11+rand()*744,11+rand()*1002,.44+rand()**6*1.3,0xc3d6e0);
    for(const t of [.315,.57,.79,.924,.935,.99,1]) curve(a=>radial(2*PI*a,t),144,t>.9?1:.51,0xb69260);
    for(let i=0;i<180;i++) {
      const a=i*PI/90;
      stroke(radial(a,i%15?i%5?.975:.96:.935),radial(a,.99),.76,gold);
      if(i%15===0) stroke(radial(a,.09),radial(a,.924),.48,0x867452);
    }
    function star(x,y,r) {
      for(let i=0;i<8;i++) {
        const t=PI*i/4,k=i%2?.48:1;
        stroke([x,y],[x+r*k*cos(t),y+r*k*sin(t)],.82,glow);
      }
      dab(x,y,r*.28,pearl);
    }
    // The W of Cassiopeia, the Dipper, Orion's belt, Cygnus and Lyra.
    const figures=[
      [[172,349],[225,303],[258,358],[335,285],[351,342]],
      [[360,446],[427,391],[487,397],[528,438],[605,439],[581,529],[517,501],[528,438]],
      [[239,601],[295,687],[319,676],[347,663],[379,556],[426,588],[446,544]],
      [[295,687],[308,800],[438,766],[347,663]],
      [[180,533],[245,496],[322,431]],[[193,425],[245,496],[295,548]],
      [[492,606],[540,621],[524,679],[480,656],[492,606],[442,570]],
      [[351,164],[394,215],[471,207],[503,281],[554,310]],
    ];
    for(const path of figures) for(let i=0;i<path.length;i++) {
      if(i) stroke(path[i-1],path[i],1.18,gold);
      star(...path[i],7+rand()*7);
    }
    star(384,512,36);
  });
  await work(()=>{
    for(let j=0;j<4;j++) {
      const x=j%2?954:834,y=63+j*128;
      curve(t=>[896+62*cos(PI*(j+1+t)),y-128+128*t],50,1.4,0x9cab86);
      for(let i=0;i<11;i++) {
        const a=i*2.4,c=i%2?0x7f997f:0xc1c698;
        const p=(t,s)=>[x+53*t*cos(a)+s*sin(a)*sin(t*PI)*6,y+48*t*sin(a)-s*cos(a)*sin(t*PI)*6];
        for(let k=-3;k<=3;k++) curve(t=>p(t,k/3),12,1.5,c);
      }
      for(const [u,v,d] of [[x-26,y-26,.46],[x+26,y+17,.57],[x,y,1]]) {
        for(let k=22;k>=0;k--) {
          const a=2.4*k,r=d*(1+.78*k);
          dab(u+r*cos(a),v+r*sin(a),5*d+r*.34,[0xe49996,0xf3ac98,0xca6c6a][k%3]);
        }
        dab(u,v,2.9,glow);
      }
    }
    for(let i=0;i<22;i++) for(const s of both) {
      const y=534+i*22;
      stroke([773,y],[1018,y+s*122],1.07,pearl);
    }
    for(let j=0;j<8;j++) {
      const y=544+j*63;
      curve(t=>[995-94*sin(t*PI),y-32+64*t],45,3,pearl);
      for(let i=0;i<6;i++) {
        const a=i*PI/3;
        curve(t=>[853+31*sin(PI*t)*cos(a+t-.5),y+31*sin(PI*t)*sin(a+t-.5)],24,2.1,pearl);
      }
      dab(853,y,5,pearl);
    }
  });
  const tex=new T.DataTexture(rgb,N,N);
  tex.colorSpace=T.SRGBColorSpace;
  tex.magFilter=T.LinearFilter; tex.minFilter=T.LinearMipmapLinearFilter;
  tex.generateMipmaps=tex.needsUpdate=true;
  return tex;
}

// The outer panes hinge at the inner edge. Each pane keeps its own reflection plane.
function cheval(b,x,z,a,width,bottom,h,silvered=false) {
  const {here,box,oval,rod,mirrors}=b;
  const wing=width*.498,angle=.49,trim=silvered?silver:gold,y=bottom+h/2;
  for(const side of [0,-1,1]) {
    const w=side?wing:width,t=a-side*angle;
    const d=side*(width/2+.048+wing*cos(angle)/2),e=abs(side)*wing*sin(angle)/2;
    const u=x+d*cos(a)+e*sin(a),v=z-d*sin(a)+e*cos(a);
    const top=side?h*.844:h;
    here(u,y,v,t);
    mirrors.push([u,y,v,t,w,top]);
    box(0,0,-.033,w+.052,top+.056,.038,pearl,13);
    for(const s of both) {
      for(const [k,m,c] of [[.014,.026,trim],[.031,.008,brass]]) {
        box(s*(w/2+k),0,.008,m,top+.056,m*1.66,c,1);
        box(0,s*(top/2+k),.008,w+.048,m,m*1.61,c,1);
      }
      const p=i=>[w*s*(.54-i*.54),top/2+.028+.086*(1-cos(i*PI)),.022];
      for(let i=0;i<9;i++) rod(p(i/9),p((i+1)/9),.012,.011,trim,1,4);
      for(let i=0;i<3;i++) {
        const point=p(i*.18+.42);
        oval(point[0],point[1],.026,.026,.041,.018,trim,1);
      }
    }
    oval(0,top/2+.208,.024,.046,.061,.031,trim,1);
  }
}

// A folded length of cloth with its selvedge following the hem.
function flounce(b,centre,width,z,y,h,count,c,lace=false) {
  const n=count*(b.low?4:8);
  const point=(i,v)=>{
    const t=i/n,a=t*count*2*PI,fold=.028*cos(a)+.006*sin(2*a);
    return [centre+(t-.5)*(width+v*.07),y-v*h+.013*v*sin(a*.5),z+.055*v*v+fold*(.54+v)];
  };
  for(let i=0;i<n;i++) for(let j=0;j<3;j++) {
    const p=j/3,q=(j+1)/3;
    b.quad(point(i,q),point(i+1,q),point(i+1,p),point(i,p),c,lace?17:2,[i/n*count*.58,p,count*.58/n,1/3]);
  }
}

function ribbon(b,x,y,z,s) {
  for(const d of both) {
    const pt=(i,w)=>{
      const t=i/16,a=PI*t;
      return [x+s*d*.17*sin(a),y+s*(.05*sin(a*2)+.046*w*sin(a)),z+s*(.04*sin(a)+.016*w)];
    };
    for(let i=0;i<16;i++) b.quad(pt(i,-1),pt(i+1,-1),pt(i+1,1),pt(i,1),coral,2);
    const tail=i=>[x+d*s*(.11*i+.02*sin(i*6)),y-s*i*.27,z+.01*sin(i*9)];
    for(let i=0;i<10;i++) {
      const p=tail(i/10),q=tail((i+1)/10),edge=([u,v,w])=>[u+.041*s,v+.017*s,w];
      b.quad(p,q,edge(q),edge(p),coral,2);
    }
  }
  b.oval(x,y,z,s*.036,s*.032,s*.042,coral,2);
}

export function* upstairs(r,plan,b,f) {
  const {id,u0,u1,w0,w1,height:H}=r;
  const {box,flat,face,quad,oval,pad,model,rod,here,low}=b;
  const {solid,sit,light,rug,turned,posy,mirror,consoleAt,seat,leg}=f;
  const U=(u0+u1)/2,W=(w0+w1)/2;
  suspension(r,b);
  function screen(x,z,a,count) {
    for(let i=0;i<count;i++) {
      const d=(i-(count-1)/2)*.715,t=a+(i%2?.364:-.364);
      const u=x+cos(a)*d,w=z-sin(a)*d;
      here(u,0,w,t);
      solid(u,w,.396,.053,1.97,t);
      model("screen",0,.015,0,1.203);
    }
  }
  if(id==="wardrobe") {
    for(const {u,w,turn,length:L,v} of plan.rails) {
      here(u,0,w,turn);
      solid(u,w,L/2+.123,.52,2.91,turn);
      box(0,1.36,-.473,L,2.69,.075,0x856572,2);
      box(0,.064,0,L,.091,1,pearl,13);
      rod([-L/2,v-r.v0,0],[L/2,v-r.v0,0],.021,.021,brass,1,10);
      for(const s of both) {
        const x=s*(L/2+.055);
        box(x,1.365,0,.109,2.73,.99,pearl,13);
        turned(x,.085,.494,[0,.093,.16,.093,.19,.064,2.32,.049,2.37,.088,2.5,.094],pearl,13,10);
        for(const y of [.17,.29,2.405,2.48]) turned(x,y,.494,[0,.088,.022,.088],gold,1);
      }
      for(const [y,d,h,c] of [[2.37,.46,.04,pearl],[2.514,.47,.249,0xdcc9cf],[2.66,.49,.033,gold],
        [2.71,.52,.07,pearl],[2.764,.53,.022,gold],[2.8,.55,.061,pearl]]) {
        box(0,y,0,L+.26,h,d*2,c,c===gold?1:0);
      }
      for(let i=-1;i<=1;i++) face(i*L/3,2.515,.474,L/3,.228,pearl,3,[0,.751,.375,.248]);
      ribbon(b,0,2.619,.556,1.214);
      yield;
    }
    const {u,w,radius:d}=plan.dais;
    cheval(b,u0+.15,w,half,1.079,.188,2.249);
    solid(u0+.274,w,.265,1.112,2.66);
    here(u,0,w);
    turned(0,.012,0,[0,d,.043,d],gold,1,64);
    turned(0,.052,0,[0,d-.018,.014,d-.018],pearl,13,64);
    turned(0,.066,0,[0,d-.068,.007,d-.068],0xbd7887,2,64);
    turned(0,.073,0,[0,d-.084,.004,d-.084],0xeac2c3,2,64);
    for(let j=0;j<24;j++) {
      const a=PI*j/12;
      box(.736*sin(a),.079,.736*cos(a),.021,.002,.079,gold,1,a+.34);
    }
    light(U,W,.827);
    return;
  }
  if(id==="toilette") {
    rug(U,5.36,5.18,3.252,0,0xf7cbce);
    light(U,W,.828);
    screen(-12.879,5.14,half,3);
    yield;
    const x=-10.01,z=6.26;
    cheval(b,x,z+.417,PI,1.014,.933,1.274,true);
    here(x,0,z,PI);
    solid(x,z,1.242,.545,2.493);
    for(const s of both) for(const d of both) leg(s*1.034,d*.331,.822,.92);
    box(0,.816,0,2.405,.091,.914,pearl,13);
    box(0,.866,0,2.417,.012,.922,silver,1);
    flounce(b,0,2.32,.422,.798,.72,24,0xe4a0ab);
    for(const s of both) {
      for(let i=0;i<32;i++) {
        const hem=(j,t)=>{
          const v=j/32;
          return [1.158*s*v,.31+.05*sin(17*v)+t*.51,.512+.041*cos(v*29)+.025*t*t];
        };
        quad(hem(i,0),hem(i+1,0),hem(i+1,1),hem(i,1),0xf2b6b4,2);
      }
    }
    flounce(b,0,2.372,.461,.862,.283,21,0xf5cfce,true);
    flounce(b,0,2.396,.557,.641,.179,18,0xf2b9bb,true);
    box(0,.873,.457,2.431,.035,.061,0xf6d9cf,17);
    ribbon(b,0,.753,.612,1.445);
    posy(-.948,.877,-.142,.817,3);
    yield;
    for(let i=0;i<7;i++) {
      const u=.66+.322*cos(i*2.4),w=.014+.221*sin(i*2.4),h=.172+.087*cos(4*i);
      b.contact(u,.875,w,.061);
      turned(u,.873,w,[0,.048,.017,.06,h*.58,.061,h*.78,.037,h,.024],i%3?0xcde2eb:silver,i%3?10:13,10);
      turned(u,.89,w,[0,.061,.013,.06],gold,1);
      turned(u,.873+h,w,[0,.027,.022,.023,.046,.044,.069,.027,.077,.002],silver,1);
      turned(u,.881+h,w,[0,.031,.006,.032],gold,1);
      oval(u,.943,w+.055,.017,.023,.009,i%2?0x95a8c7:coral,13);
    }
    // Powder, swansdown puff, brush and a half-unfolded note.
    turned(-.751,.875,.183,[0,.109,.069,.105,.076,.114],silver,1,22);
    turned(-.751,.95,.183,[0,.104,.003,.102],0xe0a988,0,22);
    pad(-.787,.993,.191,.093,.046,.093,pearl);
    ribbon(b,-.786,1.051,.188,.31);
    rod([-.59,.887,.327],[-.239,.887,.287],.024,.017,silver,1,8);
    oval(-.558,.91,.329,.079,.028,.054,walnut);
    oval(-.558,.937,.329,.071,.014,.047,silver,1);
    box(-.37,.879,.042,.319,.003,.249,pearl,0,.27);
    for(let i=0;i<7;i++) box(-.383+.006*i,.882,.016+.013*i,.186-.047*sin(i),.001,.002,walnut,0,.27);
    box(.123,.914,-.032,.274,.076,.193,0x507478,2);
    box(.123,.947,-.032,.278,.008,.199,brass,1);
    box(.123,1.034,-.167,.278,.188,.042,0x406265,2,0,-.37);
    box(.123,1.034,-.145,.243,.146,.022,0x285456,2,0,-.37);
    for(const a of both) {
      oval(.122+.061*a,1.046,-.126,.019,.022,.012,silver,10);
      oval(.122+.061*a,1.007,-.113,.014,.028,.012,pearl,13);
    }
    for(let j=0;j<42;j++) {
      const a=j*.142;
      oval(.106+.146*cos(a),.89+.076*Math.max(0,1-j/7),.179+.157*sin(a-1.1),.013,.013,.013,pearl,13);
    }
    yield;
    seat(x,z-1.237,0,"stool",0xf4bdc7,.997);
    here(-7.111,0,.925,-half);
    solid(-7.111,.925,1.246,.513,1.17,-half);
    for(const s of both) for(const d of both) leg(1.054*s,.369*d,.347,.91);
    for(const s of both) {
      pad(s*1.059,.665,0,.167,.334,.447,0xf5c4c3);
      pad(s*.88,.701,0,.136,.129,.398,pearl);
      turned(s*1.049,.474,.451,[0,.032,.341,.027,.426,.047,.48,.007],pearl,13);
      oval(s*1.047,.926,.451,.039,.043,.04,gold,1);
    }
    box(0,.327,0,2.296,.136,.821,pearl);
    box(0,.393,0,2.32,.026,.845,gold,1);
    pad(0,.485,0,1.132,.152,.456,0xf1b6bc);
    pad(.22,.701,-.287,.47,.21,.126,pearl,.1,-.26);
    sit(-7.315,.944,-half,.606);
    return;
  }
  if(id==="stars") {

    const ring=(p,d=.012,c=gold)=>{
      const n=low?28:48;
      for(let i=0;i<n;i++) {
        const q=(j,r)=>p(2*PI*j/n,r);
        quad(q(i,-d),q(i,d),q(i+1,d),q(i+1,-d),c,1);
      }
    };
    rug(17.53,5.17,4.99,3.096,0,0xb5c5dc);
    // A mahogany floor stand with a tilting brass tube and a finder beside it.
    here(19.08,0,5.867,-.219);
    solid(19.08,5.867,.615,.888,1.671,-.219);
    for(let j=0;j<3;j++) {
      const a=j*2*PI/3,x=.52*cos(a),z=.52*sin(a);
      const p=t=>[x*(1-t*.856),.039+t*1.182,z*(1-t*.856)];
      rod(p(0),p(1),.032,.062,walnut,13,8);
      for(const t of [0,.36,.91]) rod(p(t),p(t+.084),.046+.027*t,.045+.027*t,gold,1,8);
      rod(p(.35),[0,.511,0],.012,.019,brass,1);
    }
    turned(0,1.146,0,[0,.099,.07,.169,.089,.169,.128,.082,.229,.056],gold,1,12);
    rod([-.201,1.388,0],[.201,1.388,0],.049,.049,brass,1,12);
    function tube(t,u,d,e,c,f=1,x=0) {
      const p=k=>[x,1.392+k*.387,k*.922];
      rod(p(t),p(u),d,e,c,f,20);
    }
    tube(-.85,-.57,.037,.041,gold);
    tube(-.883,-.838,.046,.046,walnut,13);
    tube(-.883,-.885,.028,.028,0x284459,10);
    tube(-.64,.881,.069,.107,brass);
    tube(-.552,-.057,.072,.087,0x8d5039,13);
    tube(.081,.669,.088,.106,gold);
    tube(.711,.946,.117,.122,brass);
    tube(.947,.952,.108,.108,midnight,10);
    tube(-.466,.19,.027,.039,gold,1,.137);
    for(const t of [-.638,-.583,-.121,-.058,.055,.59,.668,.914]) {
      const d=.104+.029*t;
      tube(t,t+.027,d,d,gold);
    }
    yield;
    // Atlas projected on a rotating ball inside fixed meridian rings.
    function base(x,z) {
      here(x,0,z);
      solid(x,z,.468,.468,1.794);
      turned(0,.011,0,[0,.353,.054,.357,.084,.271,.122,.258,.19,.094,.479,.06,.591,.137,
        .712,.086,.764,.224],walnut,13,16);
      for(const [h,d] of [[.074,.356],[.193,.117],[.583,.143],[.763,.24]]) turned(0,h,0,[0,d,.027,d],gold,1,14);
    }
    base(20.426,.73);
    oval(0,1.244,0,.407,.407,.407,blue,18);
    ring((t,d)=>[(.455+d)*cos(t),1.244+(.455+d)*sin(t),0],.021);
    ring((t,d)=>[.447*cos(t),1.244+.13*sin(t)+d,.424*sin(t)],.014);
    rod([-.17,.739,0],[.173,1.76,0],.018,.018,brass,1);
    base(14.962,.075);
    for(let i=0;i<6;i++) {
      const a=i*.52;
      ring((t,d)=>[.451*cos(t),1.278+(.451+d)*sin(t)*sin(a),(.451+d)*sin(t)*cos(a)],i===4?.029:.008);
    }
    ring((t,d)=>[(.452+d)*cos(t)*.433,1.278+(.452+d)*sin(t),(.452+d)*cos(t)*.902],.017);
    oval(0,1.278,0,.113,.113,.113,gold,1);
    rod([0,.766,0],[0,1.873,0],.013,.013,gold,1);
    for(let j=0;j<7;j++) oval(.446*cos(j),1.278+.383*sin(j),-.186*sin(j),.032,.032,.032,j%2?blue:gold,1);
    yield;
    for(const [x,z,a] of [[16.3,-1.551,0],[21.24,5.292,-half],[14.07,5.225,half]]) {
      here(x,0,z,a);
      box(0,2.29,0,1.19,1.451,.074,brass,1);
      face(0,2.29,.039,1.14,1.406,pearl);
      face(0,2.29,.042,1.051,1.32,midnight,16,chart);
    }
    here(16.172,0,6.359,PI);
    solid(16.172,6.359,1.218,.443,.871);
    sit(16.172,6.132,PI,.519);
    for(const s of both) {
      for(const d of both) leg(s*.972,d*.274,.35,.94);
      pad(s*.988,.696,0,.146,.142,.382,blue);
      oval(s*.988,.696,.377,.041,.041,.018,gold,1);
    }
    box(0,.338,0,2.257,.109,.786,pearl);
    box(0,.387,0,2.292,.03,.81,gold,1);
    pad(0,.457,0,1.145,.143,.404,0x416086);
    // A small orrery suspended from the pole of the chart.
    here(U,H,W);
    rod([0,0,0],[0,-.658,0],.012,.014,brass,1);
    oval(0,-.71,0,.103,.103,.103,gold,1);
    for(let i=0;i<3;i++) {
      const a=i*1.967,d=.251+i*.149;
      const pt=(t,w)=>[d*cos(t),-.71+.173*sin(t+a)+w,d*sin(t)];
      ring(pt,.009);
      const p=pt(1.98*a,0);
      oval(...p,.064,.064,.064,i===2?blue:pearl,10);
    }
    return;
  }
  if(id==="stairs") {
    here(u1-.19,0,W,-half);
    for(const s of both) {
      box(s*1.937,6.044,0,.227,5.88,.116,pearl);
      for(let i=-1;i<=1;i++) box(s*1.937+.073*i,6.033,.064,.018,5.423,.012,gold,1);
      for(const y of [3.36,8.811]) box(s*1.937,y,0,.369,.24,.211,pearl,13);
    }
    here(10.611,4.336,w1-.147,PI);
    const arch=(j,d)=>[(.79+d)*cos(j*PI/26),1.488+(.79+d)*sin(j*PI/26),.052+d*.21];
    for(let j=0;j<26;j++) {
      quad([0,1.488,.043],arch(j,0),arch(j+1,0),[0,1.488,.043],blue);
      quad(arch(j,0),arch(j,.104),arch(j+1,.104),arch(j+1,0),pearl);
      rod(arch(j,.042),arch(j+1,.042),.014,.014,gold,1,4);
    }
    for(const s of both) {
      box(s*.837,.759,.069,.103,1.478,.118,pearl);
      box(s*.837,.759,.135,.024,1.478,.024,gold,1);
    }
    face(0,.75,.052,1.586,1.5,blue);
    box(0,0,.257,1.938,.167,.653,pearl,13);
    box(0,.093,.25,1.982,.031,.704,gold,1);
    turned(0,.108,.398,[0,.299,.083,.286,.116,.235,.397,.223,.427,.269],pearl,13,12);
    model("bust",0,.536,.398,2.186,0,pearl);
    yield;
    light(U,W,1);
    return;
  }
  if(id==="landing") {
    rug(-.645,-4.731,7.924,2.332,0,0xe5eeee);
    mirror(-3.7,1.53,-2.136,PI,1.433,2.418);
    const y=consoleAt(-3.7,-2.543,PI);
    turned(.525,y,0,[0,.161,.024,.158,.039,.145],brass,1,16);
    const crown=model("clock",.525,y+.04,0,.92);
    b.glass=[-4.225,y+.034,-2.543,PI,.145,crown-y,true];
    for(const s of both) {
      light(s*2.958,W,.792);
      here(s*1.925,0,w0+.404);
      solid(s*1.925,w0+.404,.273,.27,1.574);
      turned(0,.018,0,[0,.254,.106,.254,.153,.189,.857,.181,.944,.244,1,.239],pearl,13,12);
      model("vase",0,1.021,0,1.396,0,pearl,14);
    }
    return;
  }
  if(id==="studio") {
    light(U,W,.772);
    screen(-11.436,-2.741,.089,3);
    yield;
    here(-11.441,0,-6.178,.36);
    solid(-11.441,-6.178,.581,.517,2.032,.36);
    for(const s of both) {
      rod([s*.522,.013,.338],[s*.151,1.825,-.096],.042,.029,walnut,13,5);
      rod([s*.164,.714,.201],[0,.714,-.28],.022,.023,brass,1);
    }
    rod([0,.01,-.515],[0,1.763,-.088],.04,.036,walnut,13);
    box(0,1.384,.108,.09,1.689,.064,walnut,13,0,-.175);
    box(0,.809,.252,1.156,.068,.28,walnut,13);
    box(0,1.428,.16,.876,1.194,.062,pearl,0,0,-.175);
    quad([-.403,.904,.294],[.403,.904,.294],[.403,1.966,.102],[-.403,1.966,.102],pearl,7,[.505,.504,.24,.48]);
    box(0,2.051,.06,.218,.06,.135,brass,1);
    for(let i=0;i<4;i++) rod([-.37+i*.177,.852,.339],[-.254+i*.177,.853,.335],.012,.012,
      [coral,blue,pearl,gold][i],2);
    seat(-10.877,-4.828,PI+.361,"stool",0xd6c78e,.872);
    yield;
    here(-9.359,0,-6.156);
    solid(-9.359,-6.156,.674,.356,.89);
    for(const s of both) for(const d of both) leg(s*.533,d*.248,.769,.888);
    box(0,.753,0,1.235,.173,.628,walnut,13);
    box(0,.849,0,1.348,.048,.693,pearl,13);
    posy(.391,.874,-.057,.942,4);
    turned(-.43,.874,-.128,[0,.069,.191,.079],blue,13);
    for(let i=0;i<8;i++) {
      const p=t=>[-.435+.118*t*cos(i*2.4),1+.395*t+.033*sin(i),-.127+.132*t*sin(i*2.4)];
      rod(p(0),p(.89),.008,.006,walnut,13,4);
      rod(p(.89),p(1),.011,.006,i%2?gold:coral,2,4);
    }
    box(-.118,.889,.117,.531,.028,.267,walnut,13);
    for(let i=0;i<14;i++) {
      box(.035*i-.343,.914,.108,.026,.024,.179,[coral,pearl,blue,brass,0x716057,0xa4ac91,0xb397c5][i%7]);
    }
    return;
  }
  if(id==="bath") {
    light(U,W,.75);
    const x=-18.89,z=-5.724;
    solid(x,z,1.457,.748,1.069);
    here(x,0,z);
    const copper=0xb36749;
    // Rolled rim above a double wall, raised at the bather's head.
    const profile=[[.867,.401,.19],[.991,.485,.197],[1.229,.615,.655],[1.264,.623,.682],
      [1.285,.632,.721],[1.258,.624,.752],[1.208,.584,.749],[1.188,.565,.715],[.929,.461,.281]];
    const n=low?32:60;
    for(let i=0;i<n;i++) {
      const p=(j,k)=>{
        const [l,d,y]=profile[k],a=j*2*PI/n;
        return [l*cos(a),y+.281*Math.max(0,-cos(a))**3*(y-.17),d*sin(a)];
      };
      for(let k=0;k<8;k++) quad(p(i,k),p(i+1,k),p(i+1,k+1),p(i,k+1),
        k<3?copper:k<6?gold:pearl,k>=6?13:1);
      quad(p(i,8),p(i+1,8),[0,.281,0],[0,.281,0],0xc5e0dd,13);
      if(i%4===0) rod(p(i,1),p(i,2),.011,.004,gold,1,4);
    }
    for(const s of both) for(const d of both) {
      turned(s*.738,.015,d*.308,[0,.089,.07,.087,.106,.037,.229,.084],gold,1);
    }
    yield;
    here(x-.947,0,z);
    for(const s of both) {
      const pt=(a,t)=>{
        const h=3.132-2.972*t,d=.604+.198*cos(5*t)+.184*(1-t)**4;
        return [-.264+(a-.5)*d+.027*cos(a*41),h,s*(.54+.123*(1-t)+.077*sin(36*a))];
      };
      for(let i=0;i<34;i++) for(let j=0;j<11;j++) {
        const p=(a,v)=>pt((i+a)/34,(j+v)/11);
        quad(p(0,0),p(1,0),p(1,1),p(0,1),j===10||i===0?gold:pearl,2);
      }
      ribbon(b,-.321,1.363,.677*s,.723);
    }
    for(let i=0;i<72;i++) {
      const p=(j,t)=>{
        const a=j*PI/36,d=.743+.036*cos(24*a)+.078*t;
        return [-.31+d*cos(a),3.155-t*(.257+.147*abs(sin(4*a))),d*sin(a)];
      };
      quad(p(i,0),p(i+1,0),p(i+1,1),p(i,1),pearl,17,[i/5,0,.2,1]);
      quad(p(i,1),p(i+1,1),p(i+1,1.07),p(i,1.07),gold,1);
    }
    turned(-.31,3.121,0,[0,.731,.079,.719,.089,.654,.491,.124,.628,.029,.777,.071],pearl,2,32);
    turned(-.31,3.172,0,[0,.739,.041,.739],gold,1,32);
    here(x,0,z);
    for(let i=0;i<n;i++) {
      const p=t=>[1.088*cos(t*2*PI/n),.53,.509*sin(t*2*PI/n)];
      quad(p(i),p(i+1),[0,.53,0],[0,.53,0],0x8bc5ca,13);
    }
    for(let i=0;i<18;i++) {
      const u=.726*cos(i*2.32),w=.287*sin(i*3.545);
      box(u,.534,w,.029,.002,.046,i%3?0xe79395:pearl,2,i);
    }
    for(let i=0;i<24;i++) {
      const p=(j,t)=>{
        const a=.179+.374*t;
        return [.279+j*.019,.746+.015*sin(j*1.43)-.424*t**4,.471+a*.415];
      };
      for(let j=0;j<6;j++) quad(p(i,j/6),p(i+1,j/6),p(i+1,(j+1)/6),p(i,(j+1)/6),j===4?blue:pearl,2);
    }
    here(-15.105,0,-2.723);
    solid(-15.105,-2.723,.515,.501,2.733);
    turned(0,.011,0,[0,.473,.213,.483,.25,.425,1.916,.407,2.056,.498,2.182,.498,
      2.238,.411,2.473,.293,2.58,.109,2.7,.053],pearl,13,16);
    for(let j=0;j<7;j++) {
      turned(0,.248+.28*j,0,[0,.431,.024,.43],gold,1,16);
      for(let i=0;i<14;i++) {
        const a=i*PI/7;
        box(.419*sin(a),.391+.28*j,.419*cos(a),.113,.132,.017,0xcfdddc,13,a);
        box(.433*sin(a),.391+.28*j,.433*cos(a),.047,.065,.012,gold,1,a);
      }
    }
    here(-15.48,0,-6.451,PI);
    solid(-15.48,-6.451,.857,.383,1.056);
    for(const s of both) for(const d of both) leg(.704*s,.238*d,.741,.879);
    box(0,.746,0,1.69,.143,.749,pearl,13);
    box(0,.799,0,1.723,.019,.752,gold,1);
    turned(.174,.815,0,[0,.186,.026,.187,.156,.314,.169,.316,.166,.296,.087,.181],pearl,13,22);
    model("vase",-.547,.824,0,.922,0,pearl,14);
    return;
  }
  if(id==="morning") {
    light(U,W,.817);
    rug(10.571,5.426,4.763,2.69,.061,0xf8e0ce);
    seat(12.894,5.386,-half,"sofa",0xc5d5bf,1.129);
    for(const s of both) seat(10.308+1.211*s,5.565,-s*half,"stool",0xf1cf96,.931);
    yield;
    here(10.308,0,5.565);
    solid(10.308,5.565,.741,.741,.865);
    const y=model("table",0,.017,0,1.032,0,pearl,14,.765);
    turned(0,y-.028,0,[0,.748,.031,.748],gold,1,36);
    turned(0,y,0,[0,.725,.009,.725],pearl,13,36);
    for(const s of both) {
      const h=model("saucer",s*.491,y+.011,.033,1.168,0,pearl,14);
      model("cup",s*.491,h-.017,.033,1.177,s*.793,pearl,14);
      turned(s*.491,h+.044,.033,[0,.049,.003,.049],0x7c4431,13,16);
      rod([s*.303,y+.014,.098],[s*.309,y+.024,.286],.006,.004,gold,1);
      oval(s*.309,y+.021,.286,.018,.006,.027,gold,1);
    }
    const pot=model("pot",.277,y+.011,-.362,1.077,.385,pearl,14);
    model("lid",.277,pot-.015,-.362,1.077,.385,pearl,14);
    model("saucer",.038,y+.013,.127,2.18,0,pearl,14);
    for(let i=0;i<3;i++) {
      const t=i*2*PI/3;
      oval(.038+.114*cos(t),y+.064,.127+.114*sin(t),.074,.041,.071,i===1?coral:0xeaac63,2);
      oval(.038+.114*cos(t),y+.107,.127+.114*sin(t),.033,.014,.031,0xb7453f,13);
    }
    yield;
    posy(-.198,y+.016,-.372,.627,2);
    // The gilded door stands open. A single swing hangs from the dome.
    here(7.974,0,6.113);
    solid(7.974,6.113,.354,.356,1.881);
    turned(0,.019,0,[0,.283,.084,.282,.231,.097,.692,.049,.779,.291,.837,.34,.886,.34],pearl,13,14);
    for(const h of [.862,.96,1.447]) turned(0,h,0,[0,.314,.021,.314],gold,1,26);
    for(let i=0;i<22;i++) {
      const a=(i+.5)*PI/11;
      const pt=t=>[.306*cos(t)*sin(a),1.448+.341*sin(t),-.306*cos(t)*cos(a)];
      if(i>2 && i<19) rod([.306*sin(a),.896,-.306*cos(a)],pt(0),.007,.006,brass,1,4);
      for(let j=0;j<5;j++) rod(pt(j*PI/10),pt((j+1)*PI/10),.006,.005,gold,1,4);
    }
    for(const s of both) rod([s*.117,1.139,0],[s*.117,1.737,0],.005,.005,brass,1);
    rod([-.137,1.139,0],[.137,1.139,0],.013,.013,walnut,13);
    for(let i=0;i<6;i++) rod([-.218-.039*i,.942,-.207-.073*i],[-.218-.039*i,1.443,-.207-.073*i],.006,.006,gold,1);
    for(const y of [.942,1.443]) rod([-.218,y,-.207],[-.413,y,-.572],.013,.013,brass,1);
    oval(0,1.821,0,.049,.056,.049,gold,1);
  }
}
