/* Geometry and materials shared by clothes on a form, a rail and a figure. */
import * as T from "./three.js";

const { PI, sin, cos, round } = Math, tau = PI*2;
const silk = [3,94,12,112], pearl = [9,42,62,64];

// Grid corners are shared all the way round a fold. The two faces of a flounce
// pick up opposite light but share the same stitch.
export function sewing() {
  const points = [], dye = [], weave = [], uv = [], index = [];
  const joins = [];
  function panel(m,n,at,colour,surface = silk,closed = true,tile=-1,repeat=[]) {
    const [across=1, down=1, finish=0] = repeat;
    const start = points.length/3, columns = m+1;
    for (let j=0; j<=n; j++) {
      if (closed) joins.push(start+j*columns,start+j*columns+m);
      for (let i=0; i<columns; i++) {
        const u = i/m, v = j/n, [x,y,z,shadow=1,U=u*across,V=v*down,pitch=0] = at(u*tau,v);
        const c = typeof colour === "function" ? colour(u*tau,v) : colour;
        points.push(x,y,z);
        dye.push(c>>16&255,c>>8&255,c&255,round(255*shadow));
        weave.push(pitch?round(255*pitch):0,surface[1],surface[2],surface[3]);
        uv.push(U,(tile+1+65*finish)*32+V);
        if (j && i<m) {
          const a = start+(j-1)*columns+i, b = a+1;
          index.push(a,a+columns,b,b,a+columns,b+columns);
        }
      }
    }
  }
  function gem([x,y,z],r,colour,h=r,d=r,m=6,n=4,surface=pearl) {
    panel(m,n,(a,t) => {
      const b = .01+(PI-.02)*t;
      return [x+r*sin(a)*sin(b),y+h*cos(b),z+d*cos(a)*sin(b)];
    },colour,surface);
  }
  function finish() {
    const g = new T.BufferGeometry();
    g.setAttribute("position",new T.Float32BufferAttribute(points,3));
    g.setAttribute("color",new T.Uint8BufferAttribute(dye,4,true));
    g.setAttribute("surf",new T.Uint8BufferAttribute(weave,4));
    g.setAttribute("uv",new T.Float32BufferAttribute(uv,2));
    g.setIndex(index);
    g.computeVertexNormals();
    const {normal} = g.attributes, v = new T.Vector3(), w = v.clone();
    for (let j=0; j<joins.length; j+=2) {
      const a=joins[j], b=joins[j+1];
      v.fromBufferAttribute(normal,a).add(w.fromBufferAttribute(normal,b)).normalize();
      for (const i of [a,b]) normal.setXYZ(i,v.x,v.y,v.z);
    }
    return g;
  }
  return { panel, gem, finish };
}

function prepare(keep,bitmap,limit) {
  const map=keep(new T.Texture(bitmap));
  map.userData.compactSize=limit;
  map.flipY=false; map.anisotropy=4; map.needsUpdate=true;
  map.addEventListener("dispose",()=>bitmap.close());
  return map;
}

// Decode away from the render loop. The small version is also the one uploaded
// to the GPU. Retain an unpatterned silk if the picture cannot be fetched.
export async function sampler(keep,compact) {
  if (!globalThis.document?.createElement) return null;
  async function read(url,w,h) {
    const blob=await (await fetch(url)).blob();
    const resizeWidth=compact?w/2:w,resizeHeight=compact?h/2:h;
    const bitmap=await createImageBitmap(blob,{resizeWidth,resizeHeight,resizeQuality:"high",premultiplyAlpha:"premultiply"});
    return prepare(keep,bitmap,w/2);
  }
  try {
    const [cloth,device,edge,train]=await Promise.all([
      read(new URL("./real-wardrobe-brocade.webp",import.meta.url),2048,2048),
      read(new URL("./real-wardrobe-illuminations.webp",import.meta.url),1536,1024),
      read(new URL("./real-wardrobe-orphreys.webp",import.meta.url),2048,2048),
      read(new URL("./real-wardrobe-needle.webp",import.meta.url),2040,2040)
    ]);
    return {cloth,device,edge,train};
  } catch { return null; }
}

// One attribute pair survives the shop's packing. Unpack the tile and finish
// before interpolating. Gradients come from the unwrapped cloth at the seams.
const cloth = `
varying vec4 brocade;
varying vec3 stuff;
varying float pitch;
`;
const colour = `
  vec2 st=brocade.xy,run=st;
  float plate=floor(brocade.z+.5), kind=floor(brocade.w+.5);
  bool inset=kind==16.;
  bool train=(kind>=8. && kind<12.) || inset;
  bool cape=kind==10. || kind==11.;
  bool silver=kind==1. || kind==9. || kind==11.;
  vec3 metal=silver ? vec3(.76,.88,1.) : vec3(1.,.58,.159);
  if(train) {
    if(plate==0. || plate==10. || plate==22. || plate==23.) metal=vec3(.63,.264,.037);
    if(plate==4. || plate==12.) metal=vec3(.17,.35,.62);
    if(plate==14. || plate==18.) metal=vec3(.51,.73,.88);
    if(cape) run.x=.5+(run.x-.5)*.39;
    if(inset) run.x=(run.x-.5)*.18;
    st=vec2(.5+asin(sin(run.x*12.56637))*(.48+.65*run.y),run.y*4.57)*.242/max(.2,pitch);
  }
  vec2 origin=vec2(mod(plate,8.),floor(plate*.125))*.125;
  float texel=248./2048.;
  vec3 silk=textureGrad(stitches,origin+4./2048.+texel*fract(st),texel*dFdx(st),texel*dFdy(st)).rgb;
  if (plate<0.) silk=vec3(0.);
  float pile=dot(silk,vec3(.5,.23,.27));
  vec3 yarn=pow(diffuseColor.rgb,vec3(2.2));
  float occlusion=mix(.09,1.,diffuseColor.a*diffuseColor.a);
  float bullion=silk.r;
  float figure=0., pearl=0., damask=0.;
  if(plate>=0. && plate<24.) {
    // The two heights of pile only separate strongly at a glancing angle.
    damask=pile;
    yarn*=.948+.33*damask;
    if(inset) {
      vec2 stGold=vec2(run.x*(9.+8.*run.y),4.6*run.y);
      vec3 weave=textureGrad(stitches,vec2(.125,.75)+4./2048.+texel*fract(stGold),texel*dFdx(stGold),texel*dFdy(stGold)).rgb;
      yarn=mix(yarn,vec3(.97,.569,.162),.16+.49*weave.r);
      damask=weave.r;
    }
    bullion=0.;
    if(train) {
      vec2 at=vec2(mod(plate,4.),floor(plate*.25));
      // Three lengths of the orphrey meet at the back. Use the uncut
      // derivatives at the join and keep the centre of the train clear.
      float back=abs(run.x-.5);
      float framed=1.-smoothstep(.081,.218,back);
      float foot=mix(.544,.746,framed);
      if(inset) foot=.66;
      vec2 lengths=vec2(run.x*3.+.5,(run.y-foot)/((cape?.949:.961)-foot));
      vec2 size=vec2(512.,336.)/2048.;
      vec2 ed=vec2(fract(lengths.x),clamp(lengths.y,0.,1.));
      vec4 lace=textureGrad(borders,(at+ed)*size,dFdx(lengths)*size,dFdy(lengths)*size);
      lace*=smoothstep(0.,.036,lengths.y)*(1.-smoothstep(.981,1.,lengths.y));
      // A circular medallion needs more of the gore on narrow, trailing backs.
      float across=1.918+1.66*run.y;
      float tall=cape?2.53:2.17;
      if(plate==1. || plate==10. || plate==12. || plate==19. || plate==22.) {
        across*=.93;
        tall+=.19;
        across*=1.+.48*(.57-run.y);
      }
      if(plate==18. || plate==17. || plate==23.) tall+=.12;
      if(plate==5. || plate==15. || plate==0.) across*=.94;
      vec2 uv=.5+vec2((run.x-.5)*across,(run.y-.57)*tall);
      if(plate==15. || plate==12.) uv.y+=.036;
      if(plate==1.) uv.y-=.017;
      if(plate==16. || plate==21.) uv=.5+(uv-.5)*1.19;
      vec2 pos=vec2(mod(plate,5.),floor(plate*.2));
      vec4 device=textureGrad(needle,(pos+clamp(uv,.004,.996))*.2,dFdx(uv)*.2,dFdy(uv)*.2);
      float zone=max(abs(uv.x-.5),abs(uv.y-.5));
      float show=1.-smoothstep(.48,.50,zone);
      if(!cape && pitch>0. && plate>=8. && plate<=11.) show=0.;
      vec4 sewing=lace*(1.-device.a*show)+device*show;
      figure=sewing.a;
      vec3 w=clamp(sewing.rgb/max(.006,figure),0.,1.);
      float yellow=smoothstep(.05,.37,w.g-w.b)*smoothstep(.34,.93,w.r);
      float white=smoothstep(.55,.98,min(w.b,w.g));
      pearl=white*figure;
      bullion=max(yellow,white*(silver?.85:.27))*figure;
      if(inset) bullion+=.43*damask*(1.-figure);
      metal=mix(vec3(.55,.76,1.),vec3(1.,.56,.14),inset?1.:yellow);
      yarn=mix(yarn,pow(w,vec3(2.12)),figure);
      pile=damask*.38+figure*(.47+dot(w,vec3(.31,.54,.15)));
      occlusion=mix(occlusion,1.,figure*.58);
    }
  } else if(kind==4. || kind==7.) {
    float tails=smoothstep(.18,.85,silk.g)*smoothstep(.02,.16,st.y);
    yarn=mix(vec3(.93,.84,.69),vec3(.013,.005,.008),tails);
    if(kind==7.) yarn*=.55;
    bullion=0.;
  } else if(kind==14.) {
    occlusion=.86;
    bullion=0.;
  } else if(kind==13.) {
    float reed=.5+.5*cos(st.x*6.283+sin(st.y*4.));
    yarn=mix(yarn,vec3(.99,.73,.56),.46+.27*reed);
    float net=sin(st.x*9.42)*sin(st.y*14.2);
    bullion=.14*pile+.086*reed+.39*smoothstep(.75,1.,net);
    pile+=.41*reed;
  } else if(kind==2.) {
    bullion=0.; damask=pile;
    yarn*=.87+.51*pile;
  } else {
    vec3 accent=mix(yarn*.18+vec3(.028,.004,.006),yarn*1.85,step(.45,silk.b));
    if(plate==29. || plate==46.) accent=vec3(.057,.38,.132);
    if(plate==41. || plate==43.) accent=vec3(.035,.63,.65);
    if(plate==50.) accent=vec3(.42,.013,.035);
    if(kind==5.) {
      bullion=smoothstep(.34,1.,silk.r)*.82;
      yarn=mix(yarn,metal,.13);
    }
    yarn=mix(yarn,accent,silk.g);
    yarn=mix(yarn,metal*(.74+.33*silk.b),bullion);
    yarn=mix(yarn,vec3(1.,.93,.78),silk.b*(1.-silk.r)*.89);
    if(plate>=52. && max(silk.r,max(silk.g,silk.b))<.18) discard;
  }
  // A small embroidered clasp uses the metal and enamel masks of the orphrey.
  if(kind==15.) {
    vec2 pin=vec2(mod(plate,6.),floor(plate/6.));
    vec3 crest=texture2D(emblems,(pin+st)/vec2(6.,4.)).rgb;
    if(max(crest.r,max(crest.g,crest.b))<.16) discard;
    bullion=plate==12.?crest.r*.25:crest.r;
    yarn=mix(mix(yarn,metal,bullion),vec3(.96,.91,.76),crest.b);
    pile=crest.r+.55*crest.b;
  }
  float opacity=kind==3. ? min(1.,.12+pile*1.08) : 1.;
  if(kind==6.) opacity=.34*(1.-diffuseColor.a);
  if(kind==12.) opacity=diffuseColor.a;
  diffuseColor=vec4(yarn*occlusion,opacity);
`;
const glints = `
  vec3 eyeDir=normalize(vViewPosition);
  float facing=abs(dot(normal,eyeDir));
  float rim=pow(1.-facing,2.);
  float nap=smoothstep(.53,.84,stuff.z);
  vec3 key=normalize(eyeDir+vec3(-.74,.55,.59));
  float high=max(0.,dot(normal,key));
  float low=max(0.,dot(normal,normalize(eyeDir+vec3(.93,-.13,.35))));
  float flash=pow(high,31.)+.54*pow(low,58.);
  float fold=dot(normalize(normal.xz+vec2(.001)),normalize(key.xz));
  float streak=pow(max(0.,fold),23.)*(.28+.72*high);
  float clear=1.-smoothstep(.008,.049,length(fwidth(st)));
  float warp=sin(st.x*413.+sin(st.y*144.)*1.2);
  float foil=max(bullion,stuff.y);
  vec3 tint=mix(diffuseColor.rgb,metal,bullion);
  float power=clamp(length(outgoingLight)*.79+.31,.43,1.1);
  float turn=.19+.56*high+.247*low;
  // The steepest change of height lies across the laid gold, so its
  // perpendicular gives the local direction of the glint on the thread.
  vec2 across=relief*inversesqrt(dot(relief,relief)+.00045);
  float lay=dot(across,key.xy-normal.xy);
  float satin=exp(-36.*lay*lay)*smoothstep(.002,.083,length(relief));
  float gloss=mix(.061+.17*streak,.012+.239*rim,nap);
  outgoingLight*=mix(.68,turn,nap)*(1.+.036*clear*warp);
  outgoingLight+=diffuseColor.rgb*(.15+.82*nap*rim+gallery*.16);
  outgoingLight+=power*sqrt(tint)*(gloss*(1.+2.45*damask)+.35*rim*nap+.08*flash);
  outgoingLight+=power*foil*(tint*(.11+.22*high)+vec3(1.,.84,.61)*(flash+high*satin*.79));
  outgoingLight+=power*(.082*figure+.077*pearl)*sqrt(tint);
  // Specular points are fixed to the thread. Only the half vector travels.
  vec2 cell=floor(st*77.);
  float seed=fract(52.982*fract(dot(cell,vec2(.06711056,.00583715))));
  float spark=cos(seed*91.+dot(eyeDir,vec3(15.,21.,-13.)));
  float fire=pow(max(0.,spark),73.)*smoothstep(.87,1.,seed)*clear;
  outgoingLight+=power*foil*fire*vec3(2.6,2.2,1.7);
  outgoingLight+=power*(1.-stuff.x)*pow(high,126.)*(.55+3.*(1.-smoothstep(.1,.18,stuff.x)));
  float facet=pow(max(0.,dot(normal,normalize(eyeDir+vec3(.41,.78,.21)))),98.);
  outgoingLight+=power*(1.-smoothstep(.1,.19,stuff.x))*vec3(2.9,2.45,2.)*facet;
  if(kind==14.) {
    float throat=smoothstep(.02,.54,st.y);
    float shade=.61+.28*throat+.19*sin(st.x*6.283+.13);
    outgoingLight=mix(outgoingLight,yarn,.69)*shade;
  }
  if(kind==6.) outgoingLight=vec3(.008,.003,.009);
  outgoingLight=outgoingLight/(1.+.24*outgoingLight);
  if(kind==12.) outgoingLight=vec3(3.,1.62,.43);
`;

export function embroider(m,pattern) {
  const street=m.name==="ShopStreet";
  const before=street ? null : m.onBeforeCompile, key=m.customProgramCacheKey();
  m.vertexColors=true;
  // With depth writes on, the opaque stitches and the veil at the end of
  // the index buffer can share a single pass.
  m.transparent=true;
  m.forceSinglePass=true;
  m.onBeforeCompile=(sh,renderer)=>{
    before?.call(m,sh,renderer);
    sh.uniforms.stitches={value:pattern?.cloth ?? null};
    sh.uniforms.borders={value:pattern?.edge ?? null};
    sh.uniforms.emblems={value:pattern?.device ?? null};
    sh.uniforms.needle={value:pattern?.train ?? null};
    sh.uniforms.gallery={value:street?0:1};
    sh.vertexShader=cloth+"attribute vec4 surf;\n"+sh.vertexShader.replace("#include <begin_vertex>",`
      #include <begin_vertex>
      float code=floor(uv.y/32.);
      brocade=vec4(uv.x,uv.y-code*32.,mod(code,65.)-1.,floor(code/65.));
      stuff=surf.yzw/255.;
      pitch=surf.x/255.;`);
    sh.fragmentShader=cloth+`uniform sampler2D stitches, borders, emblems, needle;
      uniform float gallery;\n`+sh.fragmentShader
      .replace("#include <alphatest_fragment>",colour)
      .replace("#include <roughnessmap_fragment>","float roughnessFactor=mix(stuff.x,.36,bullion);")
      .replace("#include <metalnessmap_fragment>","float metalnessFactor=max(stuff.y*.58,bullion*.34);")
      .replace("#include <normal_fragment_maps>",`
        vec2 relief=vec2(dFdx(pile),dFdy(pile));
        normal=normalize(normal+vec3(relief*(.23+stuff.z*.13+.33*bullion),0.));`)
      .replace("#include <opaque_fragment>",glints+"\n#include <opaque_fragment>");
  };
  m.customProgramCacheKey=()=>key+"|brocade";
  return m;
}
