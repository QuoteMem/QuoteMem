/* Mirror the four parterres across the salon axis and the cross walk. */
import * as THREE from "./three.js";
import { workshop, paint, urn } from "./real-palace-house.js";
import { crowns, soffit } from "./real-palace-ornament.js";
import { playEffects } from "./sound.js";

const { abs, PI, sin, cos, hypot, min, max, floor } = Math, tau = PI*2;
const G = -.45, centre = 40, sides = [-1,1];
const limestone=0xd7c6ae, edge=0xf4ead6, pearl=0xf3ebdc, ink=0x293538, gold=0xd2a453, snow=0xe4eaf3;
const at = (x,z,t,r,h) => [x+r*cos(t),G+h,z+r*sin(t)];
const pathLight = `
  float lane=abs(mod(abs(P.x)-2.6+4.,8.)-4.);
  float along=abs(mod(P.z-14.+6.5,13.)-6.5);
  float pool=exp(-.48*(sq(lane)+sq(along)));
  glow+=warm*dusk*.54*pool*alb;`;

const surface = `
  vec2 p=vec2(abs(P.x),abs(P.z-40.));
  float ring=length(p);
  vec2 q=abs(p-vec2(10.7,14.))-vec2(7.23,10.85);
  float rect=min(max(q.x,q.y),0.)+length(max(q,0.))-.96;
  float garden=max(rect,9.-ring), court=length(vec2(P.x,P.z+17.))-3.33;
  float d=min(court,garden);
  float verge=smoothstep(21.48,21.73,p.x)*smoothstep(9.5,10.1,P.z)*(1.-smoothstep(66.,66.8,P.z));
  float apron=abs(P.x)<6.7?9.4:8.;
  float wall=max(p.x-22.,max(P.z-apron,-P.z-8.));
  float height=P.y+.45;
  float micro=noise(P.xz*58.)-.5;
  float scatter=noise(P.xz*6.);
  float wash=noise(P.xz*.68);
  float flakes=.53*noise(P.xz*1.51)+.26*scatter+.21*wash;
  float edge=abs(d);
  float border=1.-smoothstep(.19,.235,edge);
  float stripe=sin(P.z*1.53+sin(P.x*.45)*.12);
  vec3 moss=mix(vec3(.047,.144,.032),vec3(.177,.342,.064),wash*.4+.36+.2*stripe);
  moss*=.82+.23*scatter+.38*micro+.24*grain;
  vec3 path=vec3(.68,.56,.423)*(.88+.12*wash+.072*scatter+.3*micro+.23*grain);
  path*=1.-.12*exp(-edge*2.);
  vec3 marble=vec3(.62,.564,.49)*(.91+.06*wash+.108*micro+.18*grain);
  if(wall<2.3 || P.x>24.8){
    vec2 block=fract(P.xz*vec2(.93,1.85)+vec2(floor(P.z*1.85)*.5,0.));
    float seam=smoothstep(.0,.019,min(block.x,block.y));
    path=mix(marble*.71,marble,.36+.64*seam);
  }
  vec3 powder=vec3(.825,.871,.94)*(.92+.084*scatter+.075*grain);
  float cover=frost*smoothstep(.26,.45,flakes+max(0.,.28-edge));
  float drift=smoothstep(.56,.74,flakes*.61+.45*exp(-edge*1.51)+.47*smoothstep(20.4,24.8,p.x));
  alb=mix(mix(path,powder,frost*drift),mix(moss,powder,cover),1.-smoothstep(-.04,.04,d));
  alb=mix(alb,marble*.66,border);
  alb=mix(alb,mix(moss*.75,powder,cover),verge);
  ao=.97-.24*exp(-abs(wall)*1.24)-.21*exp(-abs(d+.42)*3.);
  float bed=texture2D(bedMask,(P.xz+vec2(32.,32.))/vec2(64.,128.)).r;
  alb=mix(alb,vec3(.119,.073,.034)*(.89+.34*scatter+.41*micro),bed*.83);
  ao*=.64+.36*smoothstep(5.,6.1,ring);
  if(P.z< -9.) ao*=.83+.17*smoothstep(-23.,-16.,P.z);
  glow=warm*dusk*alb*(.075+.65*exp(-abs(wall))+.28*exp(-abs(ring-5.)));
  ${pathLight}
`;

function terrace(ctx) {
  const { d, winter, solid } = ctx;
  const { half:h, north:n, south:s, gate, width, mouth, lip, y }=d;
  const k=workshop(ctx), { box, face, finish }=k;
  const r=width/2;
  face(edge,[-h,G,n],[-h,G,s],[h,G,s],[h,G,n]);
  const a=[h,G,gate-r], b=[h,G,gate+r];
  const e=[mouth,lip[0]-y,gate-r], f=[mouth,lip[1]-y,gate+r];
  face(edge,a,b,e); face(edge,e,b,f);
  const material=paint(ctx,surface,{uniforms:{bedMask:{value:ctx.beds}}});
  material.fragmentShader="uniform sampler2D bedMask;\n"+material.fragmentShader;
  const street=finish(material);
  street.userData.sundial=false;
  // Only the sides need stone. A second plane below the gravel can win the
  // depth test against it in the flat camera high above the house.
  const skirt=[[-h,G,n],[-h,G,s],[h,G,s],[h,G,n]];
  for(let i=0;i<4;i++) {
    const p=skirt[i],q=skirt[(i+1)%4];
    face(limestone,p,q,[q[0],G-7,q[2]],[p[0],G-7,p[2]]);
  }
  for (const [p,q] of [[a,e],[f,b]]) {
    face(limestone,p,q,[q[0],-4,q[2]],[p[0],-4,p[2]]);
    const v=p[2]+(p===a?-.135:.135);
    const end=mouth-(p===a?2.15:1.16);
    const slope=((p===a?q:p)[1]-G)/(mouth-h);
    const hh=G+slope*(end-h);
    face(limestone,[h,G+.15,v],[end,hh+.15,v],[end,hh-1.4,v],[h,G-1.4,v]);
    for (const [dy,tone,size] of [[.056,limestone,.176],[.228,winter?snow:edge,.155]]) {
      k.rod(tone,[h,G+dy,v],[end,G+dy+slope*(end-h),v],size,size,4);
    }
    box(limestone,end,G-.39+slope*(end-h),v,.42,1.59,.45);
    box(edge,end,G+.405+slope*(end-h),v,.51,.11,.51);
    // Cap the ends of the old embankment at the road.
    const span=p===a?2.62:1.87, middle=v+(p===a?-1:1)*span*.5;
    box(limestone,end-.58,hh-.85,middle,1.16,2.87,span);
    box(edge,end-.58,hh+.456,middle,1.27,.054,span+.04);
    box(winter?snow:edge,end-.58,hh+.62,middle,1.32,.115,span+.057);
    box(limestone,end+.03,hh-.76,v,.48,2.91,.47);
    box(edge,end+.03,hh+.71,v,.594,.12,.574);
    k.lathe(ink,end+.03,hh+.77,v,[[0,.163],[.05,.162],[.087,.102],[.163,.154],[.231,.146],[.3,.044]],9);
    k.oval(gold,end+.03,hh+1.08,v,.062,.07,.062,8,4);
  }
  finish();
  const rail=[], pillars=[], finials=[];
  function fence(u,w,length,yaw,iron,tall,rise=0) {
    const dx=cos(yaw),dz=-sin(yaw);
    const pos=(x,y)=>[u+x*dx,G+y+rise,w+x*dz];
    const low=iron?.56:.28;
    const cap=tall?2.17:1.1;
    box(limestone,...pos(0,low/2-.16),length,low+.32,.391,yaw);
    for (const [v,b,a,tone] of [[low,.087,.489,edge],[.136,.055,.441,edge],
      [cap,.083,iron?.065:.48,iron?ink:edge],[cap+.064,.048,iron?.052:.49,iron?ink:winter?snow:limestone]]) {
      box(tone,...pos(0,v),length,b,a,yaw);
    }
    const m=max(1,Math.round(length/3.54));
    for(let i=0;i<=m;i++) {
      const x=length*(i/m-.5);
      pillars.push([...pos(x,0),yaw,1,cap,1]);
      if (!iron && !rise && i%3===0) { finials.push([...pos(x,cap+.23),0,.89]); }
      if(i===m) { continue; }
      const count=iron?21:9;
      for(let j=1;j<count;j++) {
        const p=pos(x+length*j/(count*m),low);
        if (iron) {
          box(ink,p[0],p[1]+.856,p[2],.031,1.73,.031);
          k.lathe(j%3?ink:gold,p[0],p[1]+1.702,p[2],[[0,.019],[.046,.045],[.16,0]],5);
        } else { rail.push(p); }
      }
    }
    if (iron) {
      for(const y of [.76,1.99]) { box(ink,...pos(0,y),length,.034,.047,yaw); }
    }
    solid(u,w,length/2,.24,G+cap+rise,yaw);
  }
  fence(0,n+.27,2*h-.57,0,true,true);
  // The slope opens out to the south. Raise the centre of the balustrade above
  // the outer hedges, with a shallow flight wide enough for two visitors.
  const rise=1.35, landing=s-2.94;
  box(limestone,0,G+rise/2,s-1.47,8.8,rise,2.94);
  box(edge,0,G+rise-.079,s-1.47,8.86,.16,2.98);
  ctx.tread(0,G+rise,s-1.47,4.4,1.47);
  for(let i=0;i<8;i++) {
    const z=landing-.36*(7.5-i), top=G+.15*(i+1);
    const a=2.08-.035*i;
    box(limestone,0,(G+top)/2,z,2*a,top-G,.37);
    box(edge,0,top-.044,z-.148,2*a+.063,.087,.126);
    ctx.tread(0,top,z,a,.181);
    for(const m of sides) {
      const u=m*(a+.08);
      box(edge,u,(G+top)/2+.128,z,.22,top-G+.276,.37);
      solid(u,z,.119,.181,top+.27);
    }
  }
  fence(0,s-.28,8.31,0,false,false,rise);
  for(const m of sides) {
    const l=h-4.44;
    fence(m*(4.155+l/2),s-.28,l,0,false,false);
    fence(m*4.155,s-1.47,2.38,-PI/2,false,false,rise);
    fence(m*3.04,landing+.28,2.23,0,false,false,rise);
    finials.push([m*1.925,G+rise+1.323,landing+.28,0,.85]);
  }
  for(const m of sides) {
    const start=m>0?gate+r+.36:n+.27, axis=m*(h-.28);
    fence(axis,(start-8)/2,-8-start,-PI/2,true,true);
    fence(axis,(s-8.28)/2,s+7.72,-PI/2,false,false);
  }
  finish();
  box(limestone,0,.53,0,.504,1.06,.504);
  box(edge,0,1.066,0,.574,.112,.574);
  box(winter?snow:edge,0,1.138,0,.599,.051,.599);
  finish(undefined,pillars);
  k.lathe(pearl,0,0,0,ctx.compact?[[0,.123],[.29,.105],[.59,.055],[.77,.121]]:
    [[0,.123],[.11,.119],[.19,.072],[.25,.109],[.32,.118],[.59,.057],[.68,.09],[.77,.121]],8);
  finish(undefined,rail);
  urn(k,winter);finish(undefined,finials);
}

function tablet(ctx, text, u,v,w,a,b,yaw) {
  const canvas=document.createElement("canvas");
  canvas.width=1024; canvas.height=160;
  const c=canvas.getContext("2d");
  c.fillStyle="#162f33"; c.fillRect(0,0,1024,160);
  for (const gap of [5,12]) {
    c.strokeStyle="#dbb276"; c.lineWidth=gap===5?5:2; c.strokeRect(gap,gap,1024-gap*2,160-gap*2);
  }
  c.textAlign="center"; c.textBaseline="middle"; c.fillStyle="#ffe7af";
  c.font="italic 104px Georgia, serif";
  c.fillText(text,512,85,962);
  const tex=ctx.keep(new THREE.CanvasTexture(canvas));
  tex.colorSpace=THREE.SRGBColorSpace;
  const sign=new THREE.Mesh(ctx.keep(new THREE.PlaneGeometry(a,b)),
    ctx.keep(new THREE.MeshBasicMaterial({map:tex,side:THREE.DoubleSide})));
  sign.rotation.y=yaw; sign.position.set(u,v,w);
  ctx.near.add(sign);
}

function entrance(ctx, spots) {
  const { winter, d, solid }=ctx, { half:h, gate:w, width }=d;
  const k=workshop(ctx), { box, lathe, rod, arc, oval, finish }=k;
  const x=h-.52, r=width/2+.45;
  const crest=(t,y)=>[x, G+y+.52*(1-t*t),w+t*r];
  for (const m of sides) {
    const z=w+m*r;
    solid(x,z,.49,.5,G+3.95);
    box(limestone,x,G+1.925,z,.874,3.85,.903);
    for (const [y,a,b,c] of [[.25,1.119,.52,limestone],[.56,1.017,.096,edge],[.66,.96,.09,pearl],
      [3.37,.94,.103,edge],[3.58,1.024,.26,limestone],[3.75,1.188,.127,edge],[3.86,1.236,.09,winter?snow:limestone]]) {
      box(c,x,G+y,z,a,b,a);
    }
    box(edge,x+.446,G+2,z,.048,2.39,.714);
    box(limestone,x+.471,G+2,z,.039,2.298,.619);
    spots.push([x,G+3.915,z,0,1.42]);
    for (let i=0;i<4;i++) {
      if(!i) box(gold,x+.517,G+2.7,z,.06,.04,.43,0);
      rod(gold,[x+.534,G+2.66+.199*sin(i*.785),z-.199*cos(i*.785)],
        [x+.534,G+2.66-.199*sin(i*.785),z+.199*cos(i*.785)],.034);
    }
    const point=(u,y)=>[x-u,G+y,z-m*(.43+.054*u)];
    solid(x-1.07,z-m*.5,1.13,.091,2.91);
    for (const y of [.174,.26,.82,2.66,2.84]) { rod(ink,point(0,y),point(2.24,y),.041); }
    for (let i=0;i<=14;i++) {
      const p=i*.16, v=2.988+.24*cos(p*2.78);
      rod(ink,point(p,.132),point(p,v),i%7?.019:.037);
      rod(gold,point(p,v),point(p,v+.151),.058,.001);
      if (!(i%2)) {
        oval(gold,...point(p,.812),.045,.066,.049,7,4);
        for (const sign of sides) {
          arc(ink,18,t=>point(p+sign*.147*sin(t*PI*2),1.761+.729*cos(t*PI*2)),.016,4);
        }
      }
    }
    for(let i=0;i<5;i++) {
      const a=i*.448;
      arc(ink,16,t=>point(a+.218+.174*sin(t*tau),.526+.236*cos(t*tau)),.019,4);
    }
    for(let i=0;i<3;i++) {
      const a=i*.747;
      arc(gold,17,t=>point(a+.38+.342*sin(t*tau),1.679+.288*cos(t*tau)),.019,4);
    }
  }
  for (const y of [3.595,3.69,4.07]) { arc(ink,32,t=>crest(t*2-1,y),.042,6); }
  for(let i=-15;i<=15;i++) {
    const t=i/16;
    rod(ink,crest(t,3.604),crest(t,4.198),.019);
    rod(gold,crest(t,4.173),crest(t,4.382),.063,.001);
  }
  tablet(ctx,d.title,x+.144,G+4.378,w,3.97,.632,PI/2);
  const sign=[d.mouth-2.83,d.lip[0]-d.y,w-width/2-.196];
  box(ink,sign[0],sign[1]+.926,sign[2],.09,1.85,.09);
  tablet(ctx,d.title,sign[0]+.12,sign[1]+1.59,sign[2],1.92,.32,1.14);
  if (winter) {
    arc(0x204532,36,t=>crest(2*t-1,3.66),.106,8);
    for(let i=-15;i<=15;i++) {
      const [u,v,z]=crest(i/16,3.643);
      oval(i%4?0x1b5537:0x902937,u+.077,v,z,.104,.116,.135,6,4);
    }
  }
  finish();
  if(winter) {
    for(let i=-29;i<=29;i++) {
      const [u,v,z]=crest(i/32,3.607);
      oval(0xffd286,u+.213,v+.046*sin(i),z,.03,.032,.03,5,3);
    }
    finish(paint(ctx,"glow=vec3(3.,1.57,.47);"));
  }
}

function lanterns(ctx, spots) {
  const k=workshop(ctx), {box,lathe,oval,finish}=k;
  lathe(ink,0,0,0,[[0,.165],[.087,.166],[.15,.083],[.204,.137],[.246,.155]],8);
  for(const m of sides) {
    for(const l of sides) { k.rod(ink,[m*.121,.213,l*.124],[m*.179,.71,l*.182],.019); }
  }
  box(ink,0,.733,0,.41,.069,.41);
  lathe(ink,0,0,0,[[.757,.301],[.828,.224],[.914,.088],[.953,.101]],8);
  oval(gold,0,1.001,0,.052,.098,.052);
  for(const y of [.186,.708]) { box(gold,0,y,0,y<.3?.31:.41,.025,y<.3?.31:.41); }
  finish(undefined,spots);
  lathe(0xffe6be,0,0,0,[[.219,.157],[.713,.21]],8);
  finish(paint(ctx,"glow=C*(.24+3.56*dusk);"),spots);
  // A glow local to each flame, hidden by the masonry just like the lantern.
  const quad=ctx.keep(new THREE.PlaneGeometry(1.84,1.84));
  const halo=ctx.keep(new THREE.ShaderMaterial({
    uniforms:ctx.light.uniforms,transparent:true,depthWrite:false,blending:THREE.AdditiveBlending,
    vertexShader:`
      varying vec2 spot;
      void main(){
        spot=uv-.5;
        vec4 p=modelViewMatrix*instanceMatrix*vec4(0.,.459,0.,1.);
        float r=length((modelViewMatrix*instanceMatrix)[0].xyz);
        p.xyz+=vec3(position.xy,.31)*r;
        gl_Position=projectionMatrix*p;
      }`,
    fragmentShader:`
      varying vec2 spot;
      uniform float dusk;
      void main(){
        float d=length(spot);
        float a=exp(-d*d*29.)*.17+exp(-d*9.)*.36;
        gl_FragColor=vec4(1.,.589,.178,a*dusk);
      }`,
  }));
  const glow=ctx.keep(new THREE.InstancedMesh(quad,halo,spots.length)), matrix=new THREE.Matrix4();
  spots.forEach(([x,y,z,,r=1],i)=>glow.setMatrixAt(i,matrix.makeScale(r,r,r).setPosition(x,y,z)));
  glow.renderOrder=3;
  ctx.near.add(glow);
}

const topiary = `
  vec2 cut=abs(n.y)>.66?P.xz:abs(n.x)>.58?P.zy:P.xy;
  float leaf=noise(cut*21.)*.47+grain*.19+.32*noise(uv*11.)+.26*noise(cut*3.1);
  float fleck=smoothstep(.51,.83,leaf);
  alb=alb*vec3(1.64,1.13,.84)*(.45+.88*leaf)+vec3(.084,.126,.027)*fleck;
  light+=vec3(.091,.052,.02);
  float cap=smoothstep(.49,.74,n.y+.68*(leaf-.48));
  alb=mix(alb,vec3(.76,.835,.894)*(.76+.36*leaf),cap*frost);
  ao=.65+.35*smoothstep(-.44,.62,P.y);
  glow+=dusk*alb*.083;
  ${pathLight}`;

function greenery(ctx,spots,flowers,random) {
  const { winter, solid }=ctx;
  const k=workshop(ctx), {box,face,oval,lathe,finish}=k;
  const cones=[], balls=[], citrus=[], trees=[], border=[], lamps=[];
  for (const m of sides) {
    for (const z of [14,27,40,53,66]) {
      for(const x of [2.61,18.48]) {
        const side=m*x;
        if (x<3 && z===40) { continue; }
        if (z===40) {
          lamps.push([side,G,z]); spots.push([side,G+2.17,z]);
        } else if (x<3 && (z===27 || z===53)) {
          balls.push([side,G,z]); spots.push([side,G+1.22,z,0,.766]);
        } else {
          cones.push([side,G,z,0,x>10?1.19:.85]);
        }
        solid(side,z,.424,.424,1.15);
      }
    }
    for(const w of [3.54,5.52]) spots.push([m*5.545,8.026,w,0,.603]);
    for(const z of [.31,7.22]) citrus.push([m*5.08,6,z,0,.83]);
    for(const x of [7.65,14.37,20.12]) {
      for(const z of [-18.35,-10.62]) {
        if(x>18 && m>0 && z< -18) { continue; }
        citrus.push([m*x,G,z,0,1+random()*.125]);
        solid(m*x,z,.51,.51,1.187);
      }
    }
    for(const x of [3.67,10.49,17.54]) {
      const z=-24;
      spots.push([x*m,G+2.34,z,0,1.16]);
    }
    for(const z of [-8,13.6,27,53,66]) {
      const x=m*(z===-8?3.15:13.34);
      lamps.push([x,G,z]);spots.push([x,G+2.17,z]);
      solid(x,z,.146,.146,1.985);
    }
    for(let i=0;i<13;i++) {
      const z=10.35+4.51*i, x=22.63*m;
      if (m>0 && z>47 || abs(z-centre)<3.25) { continue; }
      trees.push([x,G,z,0,1,.93+.1*random(),1]);
      solid(x,z,.265,.265,2.684);
    }
    for(const [a,b] of [[9.5,37.7],[42.3,66.54]]) {
      border.push([m*23.74,G,(a+b)/2,0,1.06,m>0?1.22:2.4,b-a]);
      solid(m*23.74,(a+b)/2,.56,(b-a)/2,m>0?.81:1.98);
    }
    for(const x of [6,14,21]) {
      border.push([m*x,G,-23.475,0,7.97,1.26,.896]);
      solid(m*x,-23.475,3.986,.45,.88);
    }
  }
  lathe(ink,0,0,0,[[0,.172],[.089,.172],[.17,.141],[.6,.098],[.62,.117],[.7,.067],[2,.054],[2.13,.14],[2.18,.122]]);
  lathe(gold,0,1.85,0,[[0,.069],[.034,.069],[.086,.055]]);
  finish(undefined,lamps);
  lathe(0x62432b,0,0,0,[[0,.224],[.68,.151],[2.45,.12]],9);
  for(let j=0;j<9;j++) {
    const t=j*2.4;
    k.rod(0x6e5034,[0,1.1+.081*j,0],[.88*cos(t),2.63,1.39*sin(t)],.094,.035,6);
  }
  finish(undefined,trees);
  // Pleached limes. Round the cuts and let a little new growth break the outline.
  const levels=[[1.96,.57],[2.14,.91],[2.51,1],[4.741,1],[5.11,.92],[5.34,.68],[5.413,0]];
  const point=(i,j)=>{
    const [v,r]=levels[j],a=tau*i/18;
    const bevel=t=>Math.sign(t)*Math.pow(abs(t),.45);
    return [1.18*r*bevel(cos(a)),v,1.967*r*bevel(sin(a))];
  };
  for(let i=0;i<18;i++) {
    for(let j=1;j<levels.length;j++) {
      face(0x456338,point(i,j-1),point(i,j),point(i+1,j),point(i+1,j-1));
    }
    for(let l=0;l<(ctx.compact?2:6);l++) {
      const [x,v,z]=point(i,1+l%4);
      oval(l%3?0x405f35:0x506c3e,x*.98,v+.123*sin(17*i+l),z,.196,.23,.283,6,3);
    }
  }
  finish(paint(ctx,topiary),trees);
  box(0x315734,0,.49,0,1,.98,1);
  box(0x395f39,0,.971,0,.915,.062,.996);
  finish(paint(ctx,topiary),border);
  for(const list of [balls,cones]) {
    lathe(limestone,0,0,0,[[0,.49],[.102,.49],[.164,.389],[.32,.425],[.34,.452]],14);
    finish(undefined,list);
  }
  box(pearl,0,.457,0,.862,.736,.862);
  for (const m of sides) {
    for (const l of sides) {
      box(edge,.42*m,.419,.42*l,.138,.858,.138);
      oval(gold,.42*m,.941,.42*l,.062,.076,.062);
    }
    for (let i=-3;i<=3;i++) {
      box(limestone,m*.434,.462,i*.101,.022,.686,.022);
      box(limestone,i*.101,.462,m*.434,.022,.686,.022);
    }
  }
  for (const y of [.175,.82]) { box(pearl,0,y,0,1,.095,1); }
  lathe(0x6f5032,0,.84,0,[[0,.087],[1.24,.047]]);
  finish(undefined,citrus);
  // Keep the seeds of the parterre independent of the leaf density.
  for(let i=0;i<(ctx.compact?78:104);i++) random();

  function ribbon(points, half, height) {
    for(let i=1;i<points.length;i++) {
      const [x,z]=points[i-1], [u,w]=points[i], a=u-x,b=w-z,l=hypot(a,b);
      if (l<.01) { continue; }
      const turn=Math.atan2(-b,a);
      box(0x326432,(x+u)/2,G+height/2,(z+w)/2,l+.076,height,half*2,turn);
      solid((x+u)/2,(z+w)/2,l/2,half,G+height,turn);
    }
  }
  ribbon(Array.from({length:57},(_,i)=>[3.092*cos(i*tau/56),-17+3.092*sin(i*tau/56)]),.174,.449);
  flowers(t=>[2.579*cos(t*tau),-17+2.579*sin(t*tau)],16.22,2,1);
  for(const i of sides) {
    for(const j of sides) {
      const reflect=([x,z])=>[i*x,centre+j*z];
      // A scroll turns back on each side of the palmette. Leave a band of turf round each.
      function curve(p) {
        const samples=[p[0]];
        for(let a=0;a+3<p.length;a+=3) {
          const [o,b,c,d]=p.slice(a,a+4);
          for(let m=1;m<=12;m++) {
            const v=m/12,u=1-v;
            samples.push(o.map((x,l)=>x*u*u*u+3*b[l]*v*u*u+3*c[l]*u*v*v+d[l]*v*v*v));
          }
        }
        return samples.map(reflect);
      }
      const continuous=(points,kind,rows=2)=>{
        const dist=[0];
        for(let m=1;m<points.length;m++) {
          dist.push(dist[m-1]+hypot(points[m][0]-points[m-1][0],points[m][1]-points[m-1][1]));
        }
        flowers(t=>{
          const len=t*dist.at(-1);
          let b=1;
          while(dist[b]<len && b<dist.length-1) { b++; }
          const f=(len-dist[b-1])/(dist[b]-dist[b-1]);
          return points[b].map((v,l)=>f*v+(1-f)*points[b-1][l]);
        },dist.at(-1),rows,kind);
      };
      const border=[[3,25.45],[18.36,25.45],[18.36,2.49],[9.23,2.49]];
      for(let l=1;l<=12;l++) {
        const v=.264+l*.082;
        border.push([9.55*cos(v),9.55*sin(v)]);
      }
      border.push([3,9.265],[3,25.45]);
      ribbon(border.map(reflect),.178,.379);
      continuous([[3.64,24.48],[3.64,10.28],[5.84,8.92],[8.58,6.19],[10.09,3.18],[17.31,3.18]].map(reflect),0,3);
      continuous([[4.43,24.73],[17.52,24.73],[17.52,4.26]].map(reflect),2,3);
      for(const l of sides) {
        const volute=[[0,23.44],[1.55,20.31],[6.04,20.79],[5.81,16.06],
          [5.56,12.34],[1.83,13],[2.06,15.552],[2.2,17.324],[4.124,17.26],[4.154,15.716],
          [4.16,15.047],[3.22,14.91],[3.13,15.68]];
        ribbon(curve(volute.map(([x,z])=>[10.42+l*x,z])),.195,.398);
        continuous(curve([[10.42+l*.87,21.04],[10.42+l*1.12,19.36],[10.42+l*4.16,18.817],
          [10.42+l*4.71,17.68]]),3);
      }
      ribbon(curve([[10.42,19.16],[8.04,14.38],[9.45,12.27],[10.42,10.69],
        [11.39,12.27],[12.8,14.38],[10.42,19.16]]),.173,.384);
      continuous([reflect([10.42,12.313]),reflect([10.42,16.841])],1,3);
      const fan=curve([[7.15,10.78],[12.035,10.44],[10.74,4.336],[14.634,5.326],
        [17.256,5.921],[16.6,9.897],[14.65,9.457],[12.73,9.03],[13.2,6.963],[14.61,7.599]]);
      ribbon(fan,.199,.41);
      continuous(curve([[8.62,11.35],[12.13,11.141],[12.28,8.798],[12.732,7.147]]),2);
    }
  }
  finish(paint(ctx,topiary));
  return [citrus,balls,cones];
}


// Different depths of petal cup, a rolled rim on roses, a reflexed petal for lilies
// and cyclamen. The short racemes have their own branching axis.
function blossom(k, kind, winter, compact) {
  function cup(x,y,z,r,angle,tip,count,bend,curve) {
    const scale=1.26*PI/count;
    const pos=(i,t,a)=> {
      const f=angle+i*tau/count, b=f+a*scale;
      const d=r*t*(1-.18*a*a);
      return [x+d*cos(b),y+r*(bend*t+curve*t*t+.12*a*a+.06*sin(4*f)+tip*cos(b)*t),z+d*sin(b)];
    };
    for(let i=0;i<count;i++) {
      const bud=pos(i,0,0), a=pos(i,.63,-1), b=pos(i,.53,0), c=pos(i,.63,1);
      const d=pos(i,1,-.63),e=pos(i,1.055,0),f=pos(i,1,.63);
      if(compact && (kind===2 || r<.8)) {
        k.face(0xe6baba,bud,d,e);
        k.face(0xffefe9,bud,e,f);
        continue;
      }
      k.face(0xae696e,bud,a,b);
      k.face(0xc78b87,bud,b,c);
      k.face(0xf7e1ce,a,d,e,b);
      k.face(0xffefe9,b,e,f,c);
    }
  }
  if(kind===0) {
    cup(0,0,0,1,0,.32,8,1.13,-.79);
    cup(0,.1,0,.742,.42,.32,6,1.38,-.625);
    cup(0,.21,0,.45,.995,.32,5,1.62,-.478);
    cup(0,.39,0,.241,.62,.32,4,1.74,-.356);
  } else if (kind===1) {
    cup(0,0,0,.69,0,.18,6,winter?1.11:2.22,winter?.17:-.31);
    cup(0,.15,0,.48,.42,.14,5,2.23,-.22);
  } else if(kind===2) {
    for (let i=0;i<11;i++) {
      const t=i*2.4;
      cup(.36*cos(t),i*.336,.36*sin(t),.57-i*.029,t,-.95,5,.81,-.46);
    }
  } else {
    cup(0,0,0,1,.11,.27,kind===3?5:6,kind===3?.69:1.71,kind===3?-.42:-1.51);
    k.oval(0xffba41,0,.26,0,.228,.157,.222,7,4);
    for(let i=0;i<6;i++) {
      const t=i*PI/3;
      k.rod(0xffdf54,[0,.26,0],[.234*sin(t),.518,.234*cos(t)],.038,.062,3);
    }
  }
}

const flowerLight=`
  float sunbeam=max(.1,abs(dot(n,sun)));
  light+=day*vec3(.29,.212,.177)*(.32+sunbeam);
  light+=vec3(.2,.091,.057)*dusk;
  glow=C*(.093+.096*dusk);
`;
const sway=`
  vec3 base=instanceMatrix[3].xyz;
  float wind=sin(2.2*seconds+base.x*1.3+base.z)*.019+sin(seconds*3.8+.6*base.x)*.007;
  p.x+=wind*max(.0,p.y+.46);
  p.z+=wind*.37;
`;

function nursery(ctx,random) {
  const groups=Array.from({length:5},()=>[]);
  const stems=[];
  // Keep the cultivated soil and the flower borders on exactly the same curves.
  const soil=new Uint8Array(512*1024);
  const beds=ctx.keep(new THREE.DataTexture(soil,512,1024,THREE.RedFormat));
  beds.magFilter=beds.minFilter=THREE.LinearFilter;
  ctx.beds=beds;
  function mulch(u,w,width) {
    const a=(32+u)*8-.5, b=(32+w)*8-.5, r=width*8;
    for(let i=floor(a-r);i<=a+r;i++) {
      for(let j=floor(b-r);j<=b+r;j++) {
        const t=(i-a)**2+(j-b)**2;
        if(t<r*r) { soil[i+j*512]=max(soil[i+j*512],min(255,441*(1-t/(r*r)))); }
      }
    }
  }
  const carmine=[0xbe1332,0xef2443,0xff556b], blush=[0xff878a,0xffabb3,0xe74b79];
  const ivory=[0xffeed9,0xfff8e3], butter=[0xfdbb18,0xffd634,0xff8b0e], violet=[0x7333b8,0x365ac9,0x935ee1];
  const mauve=[0xbe196f,0xf6408a,0xf495ce], blue=[0x3a4bbe,0x7664df,0x9397ff];
  const summer=[[0,carmine],[2,blue],[4,ivory],[0,blush],[1,butter],[2,violet],[0,mauve],[4,ivory]];
  const january=[[0,carmine],[3,violet],[4,ivory],[0,blush],[3,butter],[1,mauve],[0,carmine],[4,ivory]];
  const bands=ctx.winter?january:summer;
  function flower(x,y,z,kind,palette,scale=1) {
    const tint=palette[floor(random()*palette.length)];
    const r=(.079+random()*.046)*(kind===2?.733:1)*scale;
    groups[kind].push([x,y,z,random()*tau,r,r,r,tint]);
  }
  function sow(curve,len,rows,offset) {
    const steps=Math.ceil(len/(ctx.compact?.249:.196));
    for(let i=0;i<steps;i++) {
      const t=i/steps, [u,v]=curve(t), [a,b]=curve((i+1)/steps), d=hypot(a-u,b-v)||1;
      mulch(u,v,.18+rows*.104);
      const x=(b-v)/d, z=(u-a)/d;
      for(let j=0;j<rows;j++) {
        const row=j-(rows-1)/2;
        const l=row*.205+(random()-.5)*.126;
        const p=u+l*x+(random()-.5)*.165,q=v+l*z+(random()-.5)*.147;
        const choice=floor(i*len/steps/2.13+offset+j*.21+random()*.12);
        const [kind,tone]=bands[choice%bands.length];
        const h=.529+.12*random()+.083*sin(.61*i)+.087*j+(kind===2?.197:0);
        stems.push([p,G,q,tau*random(),.849+random()*.181,h,1]);
        flower(p,G+h,q,kind,tone);
        if ((i+j)%4===0 && rows>1) {
          flower(p+.08,G+h-.178,q-.08,3,bands[(choice+2)%8][1],.697);
        }
      }
    }
  }
  const k=workshop(ctx);
  function foliage() {
    k.rod(0x41602b,[0,0,0],[0,1.017,0],.012,.005,3);
    for (let i=0;i<(ctx.compact?5:9);i++) {
      const t=i*2.4,y=.285+i*.071,r=.211-.009*i;
      const leaf=(d,h,s)=>[d*r*cos(t)+s*sin(t),y+h,d*r*sin(t)-s*cos(t)];
      const a=leaf(0,0,0),b=leaf(.54,.144,.048),c=leaf(.564,.167,0),e=leaf(.48,.127,-.053);
      const top=leaf(1,.183+.05*cos(t),0);
      k.face(i%2?0x36662d:0x55843c,a,b,top,c);
      k.face(i%2?0x3d733d:0x769e3d,a,c,top,e);
    }
    const leaves=()=>paint(ctx,`
      ao=.49+.51*smoothstep(-.29,.36,P.y);
      glow=C*(.17+.114*dusk);
    `,{move:sway});
    const high=k.finish(leaves(),stems);
    for (const m of sides) {
      k.face(0x446f35,[0,0,0],[.152,.47,.079*m],[0,1,0],[-.142,.622,-.087*m]);
    }
    batch(stems,high,k.finish(leaves(),stems));
  }

  // Keep folds near the eye. The far buds use the same colour and position, in eight faces.
  const batches=[];
  function flowers(list,i) {
    blossom(k,i,ctx.winter,ctx.compact);
    const paintPetal=()=>paint(ctx,flowerLight,{move:sway});
    const high=k.finish(paintPetal(),list);
    const h=i===2?3.42:1;
    if(ctx.compact) {
      for(let j=0;j<4;j++) {
        const pt=a=>[cos(a*PI/2),.85*h,sin(a*PI/2)];
        k.face(0xffefe2,pt(j),pt(j+1),[0,0,0]);
      }
    } else k.lathe(0xffefe2,0,0,0,[[0,.19],[.62*h,.98],[h,.01]],5);
    const low=k.finish(paintPetal(),list);
    batch(list,high,low);
  }
  // Sorted cells let a turn of the head change the draw list without visiting every stem.
  function batch(list,high,low) {
    high.userData.sundial=low.userData.sundial=false;
    high.frustumCulled=low.frustumCulled=false;
    const cells=[];
    list.forEach(([x,,z],i)=>{
      const u=floor(x/4)*4+2,w=floor(z/4)*4+2;
      let cell=cells.at(-1);
      if (!cell || cell.u!==u || cell.w!==w) {
        const sphere=new THREE.Sphere(new THREE.Vector3(u,1.7,w),3.63);
        cells.push(cell={u,w,start:i,sphere});
      }
      cell.end=i+1;
    });
    batches.push({high,low,mat:high.instanceMatrix.array.slice(),color:high.instanceColor?.array.slice(),cells});
  }
  async function plant() {
    beds.needsUpdate=true;
    const key=([x,,z])=>floor(z/4)*32+floor(x/4);
    for(const list of [stems,...groups]) { list.sort((a,b)=>key(a)-key(b)); }
    await ctx.work(foliage);
    for(let i=0;i<groups.length;i++) {
      if(groups[i].length) { await ctx.work(()=>flowers(groups[i],i)); }
    }
  }
  function step({u,v,w},frustum) {
    const close=ctx.compact?4.15:11;
    for(const {high,low,mat,color,cells} of batches) {
      let dirty=false;
      for(const cell of cells) {
        const d=(cell.u-u)**2+(cell.w-w)**2;
        const behind = ctx.compact && w< -7.9 && v<6 && cell.w>9 && abs(cell.u)>6;
        const next=behind || frustum && !frustum.intersectsSphere(cell.sphere)?null:d<close*close?high:low;
        if (cell.to!==next) { dirty=true; cell.to=next; }
      }
      if(!dirty) { continue; }
      high.count=low.count=0;
      for(const {start,end,to} of cells) {
        if(!to) { continue; }
        to.instanceMatrix.array.set(mat.subarray(start*16,end*16),to.count*16);
        if(color) { to.instanceColor.array.set(color.subarray(start*3,end*3),to.count*3); }
        to.count+=end-start;
      }
      for(const o of [high,low]) {
        o.visible=o.count>0;
        o.instanceMatrix.needsUpdate=true;
        if(color) { o.instanceColor.needsUpdate=true; }
      }
    }
  }
  return { plant, sow, step, flower };
}

function promenade(ctx,nursery,random) {
  const { solid, seat, winter }=ctx;
  const k=workshop(ctx), { box, arc, lathe, finish }=k;
  const bench=[], urns=[], arches=[], vines=[];
  for (const m of sides) {
    for (const w of [20.3,32.5,47.5,60.5]) {
      const x=m*21.117, yaw=-m*PI/2;
      solid(x,w,.35,1.04,.62);
      bench.push([x,G,w,yaw]);
      seat({u:x,v:G+.46,w,yaw});
    }
    for (const z of [11.3,68.5]) {
      for(const a of [6.427,18.42]) {
        const x=a*m;
        urns.push([x,G,z,0,1.154]);
        solid(x,z,.411,.411,1.03);
      }
    }
    for(const i of sides) {
      const z=centre+i*7.09,u=7.09*m;
      urns.push([u,G,z,0,1.01]);
      solid(u,z,.38,.38,.846);
    }
    for(const a of [13.86,16.09,18.32]) {
      const x=m*a;
      arches.push([x,G,centre]);
      for(const side of sides) {
        const z=centre+side*1.66;
        solid(x,z,.141,.185,1.91);
      }
    }
  }
  for(let i=0;i<7;i++) {
    box(pearl,0,.43,i*.091-.257,2.06,.061,.079);
    if (i<5) { box(pearl,0,.603+i*.106,-.29-i*.018,2.08,.08,.052); }
  }
  for(const m of sides) {
    box(pearl,m*.884,.221,0,.06,.415,.57);
    box(pearl,m*.884,.753,-.34,.081,.677,.071);
    box(pearl,m*.991,.693,0,.094,.047,.653);
    arc(pearl,13,t=>[m*.989,.468+.195*sin(t*PI),.113+.17*cos(t*PI)],.026);
    for(const i of sides) { lathe(limestone,m*.93,.035,i*.268,[[0,.047],[.379,.034],[.42,.056]],6); }
  }
  finish(undefined,bench);
  urn(k,winter); finish(undefined,urns);

  const rib=(a,r,x=0)=>[x,2.217+r*sin(a*PI),r*cos(a*PI)];
  for (const m of sides) {
    for(const z of sides) { box(ink,m*.136,1.116,z*1.66,.047,2.29,.047); }
    arc(ink,29,t=>rib(t,1.66,m*.136),.031);
  }
  for(let j=0;j<=14;j++) {
    const [,v,w]=rib(j/14,1.66);
    box(ink,0,v,w,.342,.032,.034);
  }
  for(const m of sides) {
    for(let j=0;j<8;j++) { box(ink,0,.32+j*.259,m*1.66,.32,.032,.034); }
  }
  finish(undefined,arches);
  for (const m of sides) {
    for(let j=0;j<=4;j++) {
      const [,v,w]=rib(j/4,1.657);
      box(ink,m*16.09,G+v,centre+w,4.49,.043,.046);
      for(let i=0;i<45;i++) {
        const u=m*(13.9+i*.1),y=G+v+.09*cos(i*.6);
        vines.push([u,y,centre+w,i*2.4,1.11]);
        if(i%3===0) { nursery.flower(u,y+.097,centre+w+.11,0,[0xb72a46,0xff91ab]); }
      }
    }
  }
  for (const [x,,z] of arches) {
    for(let i=0;i<177;i++) {
      const t=random(), m=i%2===0?1:-1;
      const [a,b,c]=i<82?[x,t*2.31,1.66*m]:rib(t,1.66,x);
      const u=a+.48*random()-.24,v=b+G,w=z+c+random()*.317-.15;
      vines.push([u,v,w,i*2.4,.91+.16*cos(i)]);
      if (i%3) { nursery.flower(u+.09*m,v+.107,w,0,[0xc7194e,0xff6892,0xffabb3,0xffe6e9]); }
    }
  }
  finish();
  // Folded leaflets along each climbing cane gather in loose sprays.
  for(let i=0;i<(ctx.compact?5:10);i++) {
    const t=i*2.4,y=(i-5)*.026;
    const pt=(d,h,b=0)=>[cos(t)*d-sin(t)*b,y+h,sin(t)*d+cos(t)*b];
    const o=pt(0,0), tip=pt(.182,.09+.054*sin(3*t)), fold=pt(.095,.093);
    const left=pt(.09,.036,-.064),right=pt(.103,.038,.054);
    if(ctx.compact) { k.face(0x476d3c,o,left,tip,right); continue; }
    k.face(i%2?0x366332:0x558139,o,left,tip,fold);
    k.face(i%2?0x286339:0x447b31,o,fold,tip,right);
  }
  if(!ctx.compact) k.rod(0x45612d,[0,-.144,0],[0,.192,0],.016,.007,4);
  finish(paint(ctx,"glow=alb*(.116+.05*dusk);"),vines);
}

function meadow(ctx,random) {
  const k=workshop(ctx),patches=[];
  for (let i=0;i<(ctx.compact?440:740);i++) {
    for(const m of sides) {
      patches.push([m*(21.75+random()*2.52),G,10+56*random(),random()*tau,.58+random()*.87]);
    }
  }
  for(let i=0;i<14;i++) {
    const color=[0x678039,0x98a356,0x798247,0x80974d][i%4];
    const x=random()*.31-.155,z=random()*.38-.19,v=.124+.2*random();
    k.face(color,[x,-.025,z],[x+.032,-.02,z],[x+.084*sin(i*1.7),v,z+.087*cos(i*1.7)]);
  }
  const tufts=k.finish(paint(ctx,`
    ao=.64+.36*smoothstep(-.42,-.25,P.y);
    alb=mix(alb,vec3(.715,.737,.643),frost*.51);
  `,{move:sway}),patches);
  tufts.userData.sundial=false;
}

const waterLight=`
  vec2 q=P.xz-vec2(0.,40.);
  float r=length(q);
  float ang=atan(q.x,q.y);
  float t=seconds;
  float wave=0.;
  vec2 chop=vec2(noise(q*11.+t*.93),noise(q*13.-t*.856))-.5;
  for (int i=-1;i<=1;i++) {
    float a=(floor(.5+ang*1.90986)+float(i))*.523599;
    vec2 d=q-vec2(sin(a),cos(a))*2.381;
    float len=length(d);
    chop+=.432*sin(24.*len-7.*t)*d/((.25+len)*(1.+len));
    wave+=.4*exp(-12.*len);
  }
  vec2 d=normalize(q+vec2(.00001));
  float b=sin(r*29.-8.*t+.39*noise(P.xz*2.));
  vec3 R=reflect(-V,normalize(vec3((chop.x+b*d.x*.35)*.34,1.,(chop.y+b*d.y*.35)*.34)));
  vec3 skyTint=mix(vec3(.169,.282,.212),vec3(.414,.643,.83),smoothstep(-.14,.29,R.y+.238*noise(R.xz*19.)));
  float shell=smoothstep(4.274,4.711,r);
  float glitter=pow(max(.0,dot(normalize(R),sun)),73.);
  float aqua=.74+.27*b+.33*noise(q*22.-.5*t);
  float ring=exp(-abs(r-1.51)*7.);
  glow=(skyTint*(.185+.72*pow(1.-abs(V.y),3.))+.127*aqua*vec3(.35,1.,.9)+.96*glitter*tint)*(.31+day*.74);
  glow+=dusk*vec3(.068,.333,.374)*(.53+.53*ring+.96*shell)*aqua;
  glow*=1.-.5*shell;
  glow+=vec3(.69,.827,.899)*(wave+ring*.41)*(.61+chop.x);
  alb=vec3(.026,.171,.187);
`;

// Keep the water in the effects mix, using short overlapping bursts so an interrupted
// walk also leaves the fountain behind.
function splash(random) {
  let buffer, next=0, level=0;
  function play(ctx,out) {
    const t=ctx.currentTime;
    if(t<next) { return; }
    next=t+.27;
    if(!buffer) {
      buffer=ctx.createBuffer(2,Math.floor(ctx.sampleRate*1.6),ctx.sampleRate);
      for(let i=0;i<2;i++) {
        let a=0,b=0,c=0;
        const f=buffer.getChannelData(i);
        for(let j=0;j<f.length;j++) {
          const x=2*random()-1;
          a+=.28*(x-a); b+=.059*(x-b); c+=.007*(x-c);
          f[j]=.43*a+.4*b+.1*x-.92*c;
        }
      }
    }
    const sound=ctx.createBufferSource(), gain=ctx.createGain();
    sound.buffer=buffer;
    gain.gain.setValueAtTime(0,t);
    gain.gain.linearRampToValueAtTime(level,t+.185);
    gain.gain.linearRampToValueAtTime(level*.72,t+.334);
    gain.gain.linearRampToValueAtTime(0,t+.57);
    sound.connect(gain).connect(out);
    sound.start(t,random(),.58);
  }
  return ({u,v,w})=>{
    const d=hypot(u,v,w-centre);
    level=.243/(1+.045*max(0,d-4)**2);
    if(d<27) { playEffects(play); }
  };
}

function fountain(ctx,random) {
  const k=workshop(ctx), { lathe, rod, face, oval, finish }=k;
  const bowl=0xdbcbb6, trim=0x866f48;
  const sound=splash(random);
  const turn=(tone,profile,n=48,flute=0)=>lathe(tone,0,G,centre,profile,n,flute);
  turn(limestone,[[-.056,5.384],[.062,5.38],[.098,5.25],[.116,5.127],[.14,5.031],[.231,5.073],
    [.277,5.047],[.323,4.957],[.517,4.929],[.566,5.014],[.59,5.009]],100);
  turn(edge,[[.59,5.014],[.63,5.112],[.686,5.096],[.709,5.012],[.714,4.674],
    [.686,4.56],[.601,4.555],[.562,4.639],[.069,4.639]],100);
  turn(bowl,[[0,1.05],[.698,1.137],[.794,.953],[.855,1.019],[.934,.975],[.966,.729],
    [1.021,.653],[1.24,.427],[1.4,.532],[1.42,.52]],48);
  turn(bowl,[[1.251,.525],[1.36,.772],[1.511,1.204],[1.773,1.524],[1.861,1.55]],80,.059);
  turn(edge,[[1.806,1.448],[1.862,1.576],[1.907,1.582],[1.955,1.538],[1.953,1.436]],80);
  turn(limestone,[[1.872,.464],[1.994,.506],[2.031,.43],[2.117,.309],[2.36,.277],[2.42,.381],
    [2.449,.328],[2.508,.574],[2.719,.845],[2.834,.91]],48,.061);
  turn(edge,[[2.79,.874],[2.836,.937],[2.91,.932],[2.941,.782]],64);
  turn(trim,[[2.91,.289],[3.066,.215],[3.142,.13],[3.207,.158],[3.27,.087]],32);
  for(let i=0;i<24;i++) {
    const t=tau*i/24;
    const pos=(r,h)=>at(0,centre,t,r,h);
    if(!(i%2)) {
      const [x,,z]=pos(4.162,0);
      lathe(trim,x,G,z,[[.43,.105],[.543,.103],[.558,.089],[.569,.063],[.658,.039]],8);
      rod(trim,pos(4.162,.654),pos(4.121,.749),.042,.031,8);
    }
    oval(limestone,...pos(.852,.784),.133,.26,.139,7,5);
    if(i%2) { continue; }
    for(let j=-2;j<=2;j++) {
      rod(edge,pos(4.952,.291),at(0,centre,t+j*.013,4.953,.51),.019,.063,6);
    }
  }
  finish(paint(ctx,`
    float r=length(P.xz-vec2(0.,40.));
    float wet=1.-smoothstep(4.56,4.76,r);
    ao=.84+.109*noise(uv*4.)+.085*grain;
    glow=alb*mix(warm,vec3(.34,.74,.98),wet)*dusk*(.241+wet*.49);
    glow+=dusk*alb*warm*exp(-abs(P.y-.51)*.83)*.37;
  `));
  for(let i=0;i<40;i++) {
    const t=tau*i/40;
    ctx.solid(4.748*cos(t),centre+4.748*sin(t),.399,.41,.276,-t);
  }
  function water(h,r) {
    for(let i=0;i<104;i++) {
      face(edge,[0,G+h,centre],at(0,centre,tau*(i+1)/104,r,h),at(0,centre,tau*i/104,r,h));
    }
  }
  water(.526,4.687);water(1.954,1.513);water(2.943,.914);
  const basin=finish(paint(ctx,waterLight));
  basin.userData.sundial=false;

  // Each particle runs on the same parabola as its stream. A small spread of speeds
  // turns the upper half into spray. Use local metres so the town's scale drops out.
  const streams=[],speed=[],size=[];
  function jet(x,y,z,angle,v,h,a,count,duration,r=0) {
    const ox=x+r*cos(angle),oz=z+r*sin(angle),dy=y+G;
    const f=(t,axis=0)=>[ox+v*t*cos(angle)+axis*sin(angle),dy+t*(h-4.905*t),oz+v*t*sin(angle)-axis*cos(angle)];
    if (count>=29) {
      const d=count>100?.026:v>1?.017:.042;
      for(let i=0;i<13;i++) {
        const p=duration*i/13,q=duration*(i+1)/13;
        face(0xc3e7ff,f(p,d),f(q,d),f(q,-d),f(p,-d));
        const vertical=(t,l)=>{const pt=f(t);pt[1]+=l;return pt;};
        face(0x98c1d7,vertical(p,d*.84),vertical(p,-d*.84),vertical(q,-d*.84),vertical(q,d*.84));
      }
    }
    for(let i=0;i<count;i++) {
      const kick=(random()-.5)*a;
      streams.push(ox,dy,oz);
      speed.push(v*cos(angle)+kick,h+(random()-.5)*a*1.6,v*sin(angle)+(random()-.5)*a,random());
      size.push(duration,.006+random()*.013);
    }
  }
  for(let i=0;i<12;i++) {
    const t=tau*i/12;
    jet(0,.731,centre,t+PI,2.021,4.065,.193,72,.872,-4.121);
    for(let j=0;j<6;j++) { jet(0,.542,centre,tau*j/6,.713,1,.61,6,.21); }
    for(let j=0;j<4;j++) {
      const angle=t+tau*j/48;
      jet(0,1.924,centre,angle,.441,.11,.21,34,.56,1.551);
      jet(0,2.936,centre,angle,.371,.143,.241,29,.48,.941);
    }
    jet(0,3.261,centre,t,.34,4.74,.639,111,.991);
    const b=at(0,centre,t,2.381,0);
    for(let j=0;j<8;j++) { jet(b[0],.535,b[2],tau*j/8,.67,1.536,.839,7,.323); }
  }
  const flow=finish(paint(ctx,`
    float bead=sin(59.*P.y+19.*P.x+34.*P.z-16.*seconds);
    glow=vec3(.33,.507,.587)*(.55+.52*dusk);
    alpha=.284+.119*bead+.136*sin(12.*P.y+9.*seconds);
  `,{transparent:true,depthWrite:false}));
  const geo=ctx.keep(new THREE.BufferGeometry());
  geo.setAttribute("position",new THREE.Float32BufferAttribute(streams,3));
  geo.setAttribute("velocity",new THREE.Float32BufferAttribute(speed,4));
  geo.setAttribute("drop",new THREE.Float32BufferAttribute(size,2));
  const drops=new THREE.Points(geo,ctx.keep(new THREE.ShaderMaterial({
    transparent:true,depthWrite:false,uniforms:ctx.light.uniforms,
    vertexShader:`
    attribute vec4 velocity;
    attribute vec2 drop;
    uniform float seconds;
    varying float shade;
    void main(){
      float t=fract(velocity.w+seconds/drop.x)*drop.x;
      vec3 p=position+velocity.xyz*t;
      p.y-=4.905*t*t;
      vec4 q=modelViewMatrix*vec4(p,1.);
      gl_Position=projectionMatrix*q;
      float d=-q.z/length(modelViewMatrix[0].xyz);
      float px=drop.y*380.*projectionMatrix[1][1]/d;
      shade=min(1.,px*px)*(.08+.51*fract(velocity.w*27.91));
      gl_PointSize=clamp(px,.85,3.4);
    }`,
    fragmentShader:`
    varying float shade;
    uniform float dusk;
    void main(){
      float r=length(gl_PointCoord-.5);
      gl_FragColor=vec4(mix(vec3(1.49,1.71,1.92),vec3(.39,1.29,1.43),dusk),shade*(1.-smoothstep(.2,.48,r)));
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
    }`,
  })));
  drops.renderOrder=2;
  drops.geometry.boundingSphere=new THREE.Sphere(new THREE.Vector3(0,2,centre),5.6);
  ctx.near.add(drops);
  return viewer=>{
    sound(viewer);
    drops.visible=flow.visible=hypot(viewer.u,viewer.w-centre)<72;
  };
}
export async function garden(ctx) {
  const spots=[];
  let seed=712;
  const random=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
  const beds=nursery(ctx,random);
  await ctx.work(()=>terrace(ctx));
  await ctx.work(()=>soffit(ctx));
  await ctx.work(()=>entrance(ctx,spots));
  const groups=await ctx.work(()=>greenery(ctx,spots,beds.sow,random));
  for(const [id,list] of groups.entries()) await ctx.work(()=>crowns(ctx,list,id));
  await ctx.work(()=>promenade(ctx,beds,random));
  await ctx.work(()=>meadow(ctx,random));
  await ctx.work(()=>lanterns(ctx,spots));
  const jets=await ctx.work(()=>fountain(ctx,random));
  await beds.plant();
  return { step(dt,state) { beds.step(state.viewer,state.frustum); jets(state.viewer); } };
}
