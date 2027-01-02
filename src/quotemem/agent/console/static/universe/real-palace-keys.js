/* A grand with a double choir of strings. Pitch numbers count semitones from MIDI middle C = 60. */
import * as T from "./three.js";
import { playEffects, prepareEffects, FILE_RATE } from "./sound.js";

const clamp = T.MathUtils.clamp;
function tail(noise) {
  const rate = noise.sampleRate;
  for (let i=0;i<2;i++) {
    const a = noise.getChannelData(i);
    for (let j=0;j<a.length;j++) a[j]=(Math.random()-.5)*Math.exp(-8*j/rate);
  }
  return noise;
}
export function strings(ctx, bus, prepared) {
  const out = ctx.createGain(), dampers = ctx.createGain(), room = ctx.createConvolver();
  const rate = ctx.sampleRate;
  const noise = prepared?.sampleRate===rate ? prepared : tail(ctx.createBuffer(2,Math.floor(rate*.83),rate));
  room.buffer = noise;
  const wet = ctx.createGain();
  wet.gain.value = .14;
  dampers.gain.value = 0;
  out.connect(bus);
  out.connect(wet).connect(room).connect(bus);
  // With the dampers raised the undamped strings ring at their own pitches.
  out.connect(dampers).connect(room);
  for (const hz of [130.8,196,261.6,329.6,392,523.25,659,784]) {
    const string=ctx.createBiquadFilter();
    string.type="bandpass";
    string.frequency.value=hz;
    string.Q.value=125;
    dampers.connect(string).connect(room);
  }
  const voices = new Set();
  let pedal = false;
  function strike(n,v,time=ctx.currentTime) {
    const f=440*2**((n-69)/12), life=1.48*(220/f)**.36;
    const amp=ctx.createGain(), level=.048*v**1.45, t=time;
    amp.connect(out);
    const parts=[];
    const last=t+Math.min(11,life*6);
    function add(node,strength,decay,rise=.004) {
      const env=ctx.createGain(), g=env.gain;
      g.value=0;
      g.setValueAtTime(0,t);
      g.linearRampToValueAtTime(level*strength,t+rise);
      g.exponentialRampToValueAtTime(level*strength*.00012,t+rise+decay*9);
      node.connect(env).connect(amp);
      node.start(t);
      node.stop(last);
      parts.push(node);
    }
    const b=.00013+.00016*(f/730)**1.5;
    for (const [k,a] of [[1,.66],[1.00091,.34],[2,.48],[3,.27],[4,.15],[5,.1],[7,.052],[9,.025]]) {
      const hz=f*k*Math.sqrt(1+b*(k*k-1));
      if (hz>rate*.42) break;
      const osc=ctx.createOscillator();
      osc.frequency.value=hz;
      add(osc,a*(k<2?1:.18+v*.91),life/(1+.31*(k-1)**1.53),.002+.004/k);
    }
    const knock=ctx.createBufferSource();
    knock.buffer=noise;
    knock.playbackRate.value=.12+.00018*f;
    add(knock,.34*v,.012,.002);
    const voice={ held:true, stop(now) {
      voices.delete(voice);
      const at=Math.max(t+.016,now);
      amp.gain.setValueAtTime(1,at);
      amp.gain.exponentialRampToValueAtTime(.0002,at+.23);
      for (const p of parts) p.stop(at+.26);
    }};
    parts[0].onended=()=>voices.delete(voice);
    if (voices.size>=32) voices.values().next().value.stop(t);
    voices.add(voice);
    return (at=ctx.currentTime)=>{
      voice.held=false;
      if (!pedal && voices.has(voice)) voice.stop(at);
    };
  }
  function hold(down,now=ctx.currentTime) {
    pedal=down;
    dampers.gain.setTargetAtTime(down?.24:0,now,.06);
    if (!down) for (const v of voices) if (!v.held) v.stop(now);
  }
  return { strike, hold, out };
}

// Short readings from the desk. Each event has onset, key, duration and weight.
export function score(i) {
  const a=[];
  let t=0;
  const note=(n,d,v,at=t)=>a.push([at,n,d,v]);
  if (!i) {
    // Petzold, Minuet in G. Anna Magdalena Bach's 1725 book, first strain.
    const bars=[
      [74,67,69,71,72],[74,67,67],[76,72,74,76,78],[79,67,67],
      [72,74,72,71,69],[71,72,71,69,67],[66,67,69,71,67],[71,69],
      [74,67,69,71,72],[74,67,67],[76,72,74,76,78],[79,67,67],
      [72,74,72,71,69],[71,72,71,69,67],[69,71,69,67,66],[67]
    ];
    bars.forEach((bar,j)=>{
      const beat=.48+(j%8===7?.075:0);
      note([43,47,48,47,45,43,50,50,43,47,48,47,45,43,50,43][j],beat*2.6,.44);
      bar.forEach((n,k)=>{
        const d=beat*(bar.length===1?3:bar.length===2&&!k?2:bar.length===5&&k?.5:1);
        note(n,d*.87,.65+.058*Math.sin(j*1.47)+(k?0:.08));
        t+=d;
      });
    });
  } else if (i===1) {
    // Beethoven, Für Elise. Ludwig Nohl, Neue Briefe Beethovens, 1867.
    const run=(line,slow=1)=>{
      for (const n of line) {
        const d=(.171+.013*Math.sin(t*4))*slow;
        if (n) note(n, n<60?.51:d*1.38, n<60?.42:.61+.067*Math.cos(t*2));
        t+=d;
      }
    };
    for (let j=0;j<2;j++) {
      run([76,75,76,75,76,71,74,72]);
      note(69,.57,.7);
      run([45,52,57,60,64,69]);
      note(71,.56,.68);
      run([40,52,56,64,68,71]);
      note(72,.59,.7);
      run([45,52,57,64,76,75,76,75,76,71,74,72]);
      note(69,.53,.69);
      run([45,52,57,60,64,69]);
      note(71,.59,.64);
      run([40,52,56,64,72,71],1.08);
      note(69,1,.6);
      run([45,52,57,0],1.14);
    }
  } else {
    // J. S. Bach, Well-Tempered Clavier I, Prelude in C. Bach-Gesellschaft XIV, 1866.
    for (const chord of [[48,52,55,60,64],[48,50,57,62,65],[47,50,55,62,65],[48,52,55,60,64],
      [48,52,57,64,69],[48,50,54,57,62],[47,50,55,62,67],[47,48,52,55,60],
      [45,48,52,55,60],[38,45,50,54,60],[43,47,50,55,59]]) {
      for (let j=0;j<2;j++) for (const k of [0,1,2,3,4,2,3,4]) {
        note(chord[k],k<2?1.24:.34,.49+k*.039+.071*Math.sin(t*1.22));
        t+=.163+.009*Math.cos(t*3)+(chord[0]===43?.03:0);
      }
    }
  }
  return a;
}

const letters="AWSEDFTGYHUJKOLP;";
const positions=Array.from(letters,k=>k===";"?"Semicolon":"Key"+k);
const dark=n=>[1,3,6,8,10].includes(n%12);
const notes=Array.from({length:84},(_,i)=>24+i);
const angle=-1.19, u=3.81, w=5.53, bench=1.73;
const inverse=new T.Matrix4().makeRotationY(angle).setPosition(u,0,w).invert();
const point=()=>new T.Vector3();

export function createKeys(plan,{ keep=x=>x, mood }={}) {
  const group=new T.Group(), p=point(), shot={eye:point(),aim:point(),fov:36,zoom:1};
  group.position.set(u,0,w);
  group.rotation.y=angle;
  const home=plan.rooms.find(r=>u>r.u0 && u<r.u1 && w>r.w0 && w<r.w1 && !r.v0);
  const candles=mood?.room(home.id)?.uniforms.tapers.value;
  if (candles) {
    group.updateMatrix();
    const a=point().set(-.717,0,.942).applyMatrix4(group.matrix);
    const b=point().set(.717,0,.942).applyMatrix4(group.matrix);
    candles.set(a.x,a.z,b.x,b.z);
  }
  const ivory=keep(new T.MeshBasicMaterial({fog:false}));
  ivory.onBeforeCompile=sh=>{
    sh.vertexShader="varying vec2 ivoryUV;\n"+sh.vertexShader.replace("#include <begin_vertex>",
      "#include <begin_vertex>\n ivoryUV=uv;");
    sh.fragmentShader="varying vec2 ivoryUV;\n"+sh.fragmentShader.replace("#include <color_fragment>",
      `#include <color_fragment>
      vec2 q=min(ivoryUV,1.-ivoryUV);
      float rim=smoothstep(.0,.16,q.x);
      diffuseColor.rgb*=mix(.44,1.,rim)*(.7+.3*smoothstep(.0,.24,q.y));
      diffuseColor.rgb+=vec3(.062,.054,.043)*(1.-rim);`);
  };
  ivory.userData.manual=true;
  mood?.patch(ivory,home.id);
  const keys=keep(new T.InstancedMesh(keep(new T.BoxGeometry()),ivory,84));
  group.add(keys);
  const matrix=new T.Matrix4(), color=new T.Color();
  let index=-24;
  const manual=notes.map(n=>{
    const black=dark(n), x=(black?index-.5:index++)*.027;
    return { n,x,black,h:0,held:0 };
  });
  function draw(k) {
    const { x,n,h,black }=k;
    matrix.makeScale(black?.014:.0258,black?.034:.035,black?.17:.29);
    matrix.setPosition(x,(black?.953:.922)-.014*h,black?.998:1.053);
    keys.setMatrixAt(n-24,matrix);
    color.set(black?0x342827:0xd8c9aa);
    color.r+=h*1.55; color.g+=h*.35; color.b*=1-.73*h;
    keys.setColorAt(n-24,color);
  }
  manual.forEach(draw);
  const hands=[1,-1].map(s=>({ s,x:s*.13,y:1.025,z:.45,at:s*.13 }));
  const down=new Map(), ray=new T.Raycaster();
  let panel, engine, context, close, timer, song, octave=60, piece=0, next=0, start=0, sustaining=false, volume;
  let ringing, cancel;
  function sync(ctx,bus) {
    if (ctx!==context) { context=ctx; engine=strings(ctx,bus,ringing); engine.hold(sustaining); volume=1; }
  }
  function release(id) {
    const o=down.get(id);
    if (!o) return;
    o.k.held--;
    o.off?.();
    down.delete(id);
    panel?.paint();
  }
  function press(id,n,v) {
    const k=manual[n-24];
    if (!k || down.get(id)?.k===k) return;
    release(id);
    let off;
    playEffects((ctx,bus)=>{
      sync(ctx,bus);
      off=engine.strike(n,v);
    },!Array.isArray(id));
    k.held++;
    k.attack=true;
    let split=Array.isArray(id)?60:64;
    for (const {k} of down.values()) if (k.n<=n-7) split=Math.min(n,split);
    const hand=hands[n<split?0:1];
    hand.at=clamp(-k.x,-.55,.55);
    const other=hand===hands[0]?hands[1]:hands[0];
    if (Math.abs(hand.at-other.at)<.101) other.at=hand.at+other.s*.102;
    hand.deep=k.black;
    hand.lift=.047;
    down.set(id,{ k,off });
    panel.paint();
  }
  function stop() {
    song=null;
    for (const id of down.keys()) if (Array.isArray(id)) release(id);
    panel?.caption();
  }
  function clear() {
    clearTimeout(timer);
    sustaining=false;
    engine?.hold(false);
    stop();
    for (const id of down.keys()) release(id);
  }
  function shift(s) {
    octave=clamp(octave+s*12,24,84);
    panel.paint();
  }
  function key(code,held) {
    if (code==="Space") {
      sustaining=held;
      engine?.hold(held);
      panel.paint();
    }
    if (!held) {
      if (code==="KeyF") clearTimeout(timer);
      release(code);
      return;
    }
    if (code==="Escape") return close();
    if (code==="KeyF") timer=setTimeout(close,850);
    if (code==="KeyZ" || code==="KeyX") shift(code==="KeyZ"?-1:1);
    const i=positions.indexOf(code);
    if (i>=0) press(code,octave+i,.64+.13*Math.random());
  }
  function music() {
    if (song) { stop(); return; }
    playEffects(sync,true);
    panel.sound();
    song=score(piece);
    next=0;
    start=performance.now();
    panel.caption();
  }
  function step(dt,state) {
    group.visible=mood?.room(home.id)?.hall?.visible??true;
    if (engine) {
      const room=state?.viewer?.room;
        const across=room===home.id?1:room==="gallery-up"?.78:.25;
      if (volume!==across) {
        volume=across;
        engine.out.gain.setTargetAtTime(across,context.currentTime,.1);
      }
    }
    if (!panel) return;
    if (song) {
      const now=(performance.now()-start)/1000;
      for (const id of down.keys()) if (Array.isArray(id) && id[0]+id[2]<now) release(id);
      while (next<song.length && song[next][0]<=now) {
        const a=song[next++];
        if (a[0]+a[2]>now) press(a,a[1],a[3]);
      }
      if (next===song.length && now>song.at(-1)[0]+1.35) {
        piece=(piece+1)%3;
        stop();
      }
    }
    for (const hand of hands) {
      hand.x+=(hand.at-hand.x)*(1-Math.exp(-19*dt));
      hand.lift=(hand.lift||0)*Math.exp(-14*dt);
      hand.y=(hand.deep?1.074:1.04)-hand.lift;
      hand.z=hand.deep?.568:.47;
    }
    for (const k of manual) {
      // A quick tap can begin and end between two pictures.
      const h=k.held || k.attack ? 1 : 0;
      k.attack=false;
      if (k.h===h) continue;
      k.h=h+(k.h-h)*Math.exp(-36*dt);
      if (Math.abs(k.h-h)<.01) k.h=h;
      draw(k);
      keys.instanceMatrix.needsUpdate=keys.instanceColor.needsUpdate=true;
    }
  }
  function leave() {
    cancel?.();
    ringing=cancel=null;
    clear();
    panel?.root.remove();
    panel=close=null;
    for (const k of manual) if (k.h || k.attack) { k.attack=false; k.h=0; draw(k); }
    keys.instanceMatrix.needsUpdate=keys.instanceColor.needsUpdate=true;
  }
  function seat(M) {
    group.localToWorld(p.set(0,.48,bench)).divideScalar(M);
    const {x,y,z}=p;
    group.localToWorld(p.set(0,.48,0)).divideScalar(M);
    return {x,y,z,yaw:Math.atan2(p.x-x,p.z-z),hands};
  }
  function view(camera) {
    const d=Math.max(2.04,2.75/camera.aspect);
    const z=panel.touch?1.08+.17*d:1.08;
    group.localToWorld(shot.eye.set(.113*d,1+.886*d,z+.448*d));
    group.localToWorld(shot.aim.set(0,.985,z));
    return shot;
  }
  function action(x,y,z) {
    if (panel) return {kind:"keysStop",use:close};
    p.set(x,y,z).applyMatrix4(inverse);
    if (y<-.2 || y>2.6 || p.z<.63 || Math.hypot(p.x,p.z-bench)>1.54) return null;
    return {kind:"keysPlay",use:()=>({take,view,seat,key,clear,leave})};
  }
  function take(container,camera,t,done,touch) {
    close=done;
    playEffects(sync);
    cancel=prepareEffects(()=>{
      ringing=tail(new AudioBuffer({length:Math.floor(FILE_RATE*.83),sampleRate:FILE_RATE,numberOfChannels:2}));
    });
    const pieces=[t("real.city.use.keys0"),t("real.city.use.keys1"),t("real.city.use.keys2")];
    const node=(parent,style,tag="div")=>{
      const el=document.createElement(tag);
      Object.assign(el.style,style);
      parent.append(el);
      return el;
    };
    const root=node(container,{position:"absolute",inset:"0",zIndex:19,userSelect:"none",touchAction:"none"});
    root.oncontextmenu=e=>e.preventDefault();
    root.onwheel=e=>e.preventDefault();
    const bar=node(root,{position:"absolute",display:"flex",gap:"5px",left:"50%",transform:"translateX(-50%)",
      top:"max(9px,env(safe-area-inset-top))",padding:"4px",borderRadius:"24px",background:"#192622d9"});
    function button(name,fn) {
      const b=node(bar,{borderRadius:"21px",background:"#213936",color:"#fff1cf",font:"500 14px system-ui",
        cursor:"pointer",whiteSpace:"nowrap",minWidth:"39px",height:"38px",padding:"0 10px",border:"1px solid #f2d59b70"},"button");
      b.textContent=name;
      b.onclick=fn;
      return b;
    }
    const speaker=document.getElementById("sound-toggle");
    let sound=()=>{};
    if (speaker) {
      const b=button("",()=>{ speaker.click(); sound(); });
      let was;
      sound=()=>{
        const on=speaker.getAttribute("aria-pressed")==="true";
        if (on===was) return;
        was=on;
        b.ariaPressed=String(on);
        b.ariaLabel=t("sound.label");
        b.textContent=on?"◖))":"＋ "+t("sound.label");
      };
      sound();
    }
    const play=button("",music);
    button("›",()=>{ piece=(piece+1)%3; stop(); }).ariaLabel=t("real.city.use.keysNext");
    button(t("real.city.use.keysStop"),done);
    const help=node(root,{position:"absolute",bottom:"7%",left:"50%",transform:"translateX(-50%)",font:"14px system-ui",
      padding:"6px 14px",borderRadius:"20px",color:"#fff2d7",background:"#16231edd",pointerEvents:"none",whiteSpace:"nowrap"});
    help.textContent=t("real.city.use.keysHint");
    help.hidden=touch;
    if (!touch) help.animate([{opacity:1},{opacity:1,offset:.77},{opacity:0}],{duration:7500,fill:"forwards"});
    const rail=node(root,{position:"absolute",bottom:"0",left:"0",right:"0",height:touch?"clamp(106px,29%,206px)":"0",
      borderTop:touch?"3px solid #996044":"0",background:"#392920",display:"flex"});
    const ivory=node(rail,{position:"relative",flex:"1"});
    const caps=[];
    if (touch) {
      let j=0;
      for (let i=0;i<24;i++) {
        const black=dark(i);
        const b=node(ivory,{position:"absolute",top:0,left:(black?j-.31:j++)*100/14+"%",
          width:(black?.62:1)*100/14+"%",height:black?"62%":"100%",zIndex:black?2:1,
          boxSizing:"border-box",border:"1px solid #615547",borderRadius:"0 0 5px 5px",pointerEvents:"none",
          boxShadow:black?"1px 4px 5px #29180777,inset 0 -5px #171515":"inset 0 -6px #97795755",
          textAlign:"center",font:"14px system-ui",alignContent:"end",paddingBottom:"13px",color:black?"white":"#725b43"});
        caps.push(b);
      }
      const flank=node(rail,{display:"grid",width:"46px"});
      for (const s of [1,-1]) {
        const b=node(flank,{background:"#23413d",font:"22px system-ui",color:"#ffe5ad",border:"1px solid #b89358"},"button");
        b.textContent=s>0?"›":"‹";
        b.ariaLabel=s>0?t("real.city.use.keysUp"):t("real.city.use.keysDown");
        b.onclick=()=>shift(s);
      }
    }
    const tag=node(root,{position:"absolute",pointerEvents:"none",background:"#232822dc",color:"#ffe6b1",
      font:"bold 14px system-ui",padding:"4px 9px",borderRadius:"12px"});
    let over=-1;
    const names="C C♯ D D♯ E F F♯ G G♯ A A♯ B".split(" ");
    function paint() {
      sound();
      caps.forEach((b,i)=>{
        b.style.background=manual[octave+i-24].held?"#f6bd66":dark(i)?
          "linear-gradient(105deg,#181414,#51433c,#171414)":"linear-gradient(#c7bfb2,#fffaf0 58%,#ede2cd)";
        b.textContent=names[i%12]+(Math.floor((octave+i)/12)-1);
        b.style.fontSize=dark(i)?"clamp(8px,1.9vw,12px)":"clamp(10px,2.8vw,14px)";
      });
      tag.hidden=touch || !letters[over];
      tag.textContent=letters[over]||"";
    }
    function caption() { play.textContent=(song?"Ⅱ ":"♫ ")+pieces[piece]; }
    function slide(e) {
      const {clientX:x,clientY:y,pointerId:id}=e;
      const r=(touch?ivory:root).getBoundingClientRect();
      const a=(x-r.left)/r.width, b=(y-r.top)/r.height;
      let n,v;
      if (touch) {
        const i=caps.findIndex((el,i)=>dark(i) && b<.62 && Math.abs(a*14-parseFloat(el.style.left)*.14-.31)<.31);
        n=i>=0?octave+i:octave+[0,2,4,5,7,9,11,12,14,16,17,19,21,23][Math.floor(a*14)];
        if (a<0 || a>=1 || b<0 || b>1) n=null;
        v=b;
      } else {
        ray.setFromCamera({x:a*2-1,y:1-b*2},camera);
        const hit=ray.intersectObject(keys)[0];
        if (hit) {
          n=24+hit.instanceId;
          v=(group.worldToLocal(hit.point).z-.91)/(dark(n)?.17:.29);
        }
        tag.style.left=x-r.left+10+"px";
        tag.style.top=y-r.top-34+"px";
      }
      over=n-octave;
      if (root.hasPointerCapture(id)) {
        if (n) press(id,n,.36+.6*clamp(v,0,1));
        else release(id);
      }
      paint();
    }
    root.onpointerdown=e=>{
      if (e.target.closest("button") || e.button) return;
      e.preventDefault();
      root.setPointerCapture(e.pointerId);
      slide(e);
    };
    root.onpointermove=slide;
    root.onpointerleave=()=>{ over=-1; paint(); };
    root.onpointerup=root.onpointercancel=root.onlostpointercapture=e=>{
      over=-1;
      release(e.pointerId);
      paint();
    };
    panel={root,touch,paint,caption,sound};
    paint(); caption();
  }
  return {group,action,step,leave};
}
