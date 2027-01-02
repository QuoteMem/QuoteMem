/* The same cut on a moving figure, a form or folded over a hanger. */
import { sewing } from "./real-palace-loom.js";
const { PI, sin, cos, min, max, round } = Math;
const tau=2*PI, pair=[-1,1];
const mix=(a,b,t)=>a+(b-a)*t;
const clamp=t=>max(0,min(1,t));
const ease=t=>(t=clamp(t),t*t*(3-2*t));
const silk=[3,82,12,126], satin=[3,74,15,84], velvet=[10,231,0,219], fur=[4,246,0,169];
const gilt=[9,62,198,18], crystal=[9,24,116,8];
const ivory=0xfff3d9;
const tint=(a,b,t)=>[16,8,0].reduce((n,k)=>n | round(mix(a>>k&255,b>>k&255,t))<<k,0);


export const fullness=(d,t)=>t**d.flare*(.76+.24*ease(t*2.5));
function skirtMat(d,a,t) {
  if(d.i===13) return tint(d.ground,0xff9b1b,t*t);
  if(d.i===9 && sin(a)<0) return 0xe7a627;
  if(d.i===23) return tint(d.ground,0xbc324d,ease(1.12*t));
  return d.ground;
}

// The drawing follows the gore through every pose. Let short flutes break
// out of the longer folds as the bottom of the skirt pools on the floor.
export function skirt(d,P,small) {
  const k=sewing(), {panel}=k, {S,waist,rx,rz,mid}=P;
  const {cloth,i,mode}=d, folds=small?min(14,d.folds):d.folds, m=small?48:96, n=small?10:17;
  const width=d.border*(i===0?.71:i===17?.42:.34), hem=1-width/waist;
  const sweep=d.train*(P.sp0 ? 1.27 : 1);
  function fall(a,t,out=0) {
    const side=sin(a), front=cos(a), back=max(0,-front);
    const pool=ease((t-.78)*4.75), flare=fullness(d,t);
    const bend=sin(3*a+.54*i-.81*t)+.43*cos(5*a-.28*i+1.3*t);
    const phase=folds*a+1.27*bend+.55*sin(6*a+1.73*t)+.59*t*t;
    const split=cos(phase*2+.7*sin(5*a)+2.4*t)*ease((t-.42)*2.6);
    const gather=.78+.19*sin(5*a-.72*t)+.13*cos(9*a+2*t);
    const wave=gather*(.78*cos(phase)+.21*split)+.16*cos(6*a+i-1.2*t);
    const laid=ease((back-.42)*1.7)*ease((t-.18)*5)*ease((.94-t)*6);
    const depth=(1-.57*laid)*(.006+.037*t**.81+.007*pool)*wave*(d.cut===3?1.26:1);
    const fold=depth+.016*bend*t*t+.006*pool*sin(9*a-8*t);
    const trail=sweep*back**2.65;
    const hip=.017*sin(PI*ease(t*(d.cut<3?4.5:2.8)));
    const x=side*(mix(rx+.004,d.width,flare)+hip+fold+out+.031*pool+.33*trail*pool);
    const z=mid+front*(mix(rz+.004,d.depth,flare)+fold+out+.46*hip+.033*pool)-trail*t**4.1;
    const y=mix(waist,d.hem+.009*wave,t)-trail*(.294*sin(t*t*PI)+.057*pool);
    return [S*x,S*max(.006+out*.36,y+.38*out*pool),S*z,min(1,.846+.16*wave*(1-.49*laid))];
  }
  function field(a,t,offset=0) {
    const p=fall(a,t,offset);
    p.push(a/tau,t,d.repeat);
    return p;
  }
  const opening=t=>.078+.387*t**1.08;
  const over=(a,t)=>mix(opening(t),tau-opening(t),a/tau);
  const panelTop=t=>.009+.013*t;
  const silkMode=8+mode;
  if(d.cut===5) {
    panel(small?14:24,n,(a,t)=>{
      const angle=(a/PI-1)*(opening(t)+.09);
      const p=fall(angle,t);
      p.push(.5+angle/tau/.18,t,d.repeat);
      return p;
    },i===21?0x653012:0x8d501d,satin,false,i,[1,1,16]);
    panel(m,n,(a,t)=>field(over(a,t*hem),t*hem,panelTop(t*hem)),
      (a,t)=>skirtMat(d,a,t*hem),cloth,false,i,[1,1,silkMode]);
    for(const s of pair) {
      const edge=(a,t,pad=0)=>fall(s*(opening(t)+(a/tau)*(.027/(rx+.33*t))),t,panelTop(t)+pad);
      panel(3,n,(a,t)=>{
        const p=edge(a,t,.007);
        p.push(t*11,a/tau);
        return p;
      },d.facing,silk,false,i+24,[1,1,mode]);
      panel(2,n,(a,t)=>edge(.49*a-.48*PI,t,.001-.021*a/tau),d.braid,gilt,false);
      panel(1,n,(a,t)=>edge(tau+.085*a,t,.008),d.braid,gilt,false);
    }
    const insert=(a,t)=>{
      const v=.962+.038*t;
      return fall((a/PI-1)*(opening(v)+.057),v,.011);
    };
    panel(small?14:24,2,insert,d.facing,satin,false,i+24,[5,1]);
  } else panel(m,n,(a,t)=>field(a,t*hem), (a,t)=>skirtMat(d,a,t*hem),cloth,true,i,[1,1,silkMode]);
  const rim=(a,t,pad)=>{
    const v=mix(hem,1,t);
    return d.cut===5?fall(over(a,v),v,panelTop(v)+pad):fall(a,v,pad);
  };
  panel(m,2,(a,t)=>rim(a,t,.006*t),d.facing,silk,d.cut!==5,i+24,[round(2.69/d.border),1,mode]);
  panel(m,1,(a,t)=>rim(a,.907+.09*t,.008),d.braid,gilt,d.cut!==5);
  panel(m,1,(a,t)=>rim(a,1,.008-.017*t),d.facing,satin,d.cut!==5);
  if(d.cut===2) {
    const mantle=(a,t,pad=0)=>{
      const b=PI+(a/PI-1)*(1.308-.21*t);
      const p=fall(b,max(0,(t-.327)*1.45),.066+pad+cos(a*6+t)*.008);
      const shoulder=ease(1-t*3.1);
      const v=a/PI-1;
      p[0]=mix(p[0],S*(P.shoulder+.004+pad)*sin(b),shoulder);
      p[1]=S*mix(P.neck-.086+.022*v*v-.33*pad,p[1]/S,clamp(t*3.07));
      p[2]-=S*(.055+.045*sin(PI*t));
      p[2]=mix(p[2],S*(P.nape+(.161+pad)*cos(b)-.014),shoulder);
      return p;
    };
    const field=i===8?d.ground:i===10?0xbc660d:d.facing;
    panel(small?24:48,small?10:20,(a,t)=>mantle(a,.961*t),field,velvet,false,i,[1,1,10+mode]);
    panel(small?24:48,2,(a,t)=>mantle(a,.043*t,.005),d.facing,silk,false,i+24,[8,1,mode]);
    panel(small?24:48,2,(a,t)=>mantle(a,.96+.04*t,.009),ivory,fur,false,48,[7,1,4]);
    panel(small?24:48,1,(a,t)=>mantle(a,.014*t,.006-.051*t),d.facing,velvet,false,i,[3,1,mode]);
    for(const edge of [0,1]) panel(2,16,(a,t)=>mantle(tau*edge+(1-2*edge)*a*.041,t,.011),d.braid,gilt,false);
  }
  if([10,12,16,18].includes(i)) {
    const drop=i===16?.249:i===10?.183:.309;
    const chain=(a,t,pad=0)=>fall((a/PI-1)*.021+.029*sin(7*t)*t,t*drop,.028+pad);
    panel(2,12,chain,d.braid,gilt,false);
    for(let j=1;j<8;j++) {
      const r=(j%2?.005:.009)*S;
      k.gem(chain(PI,j/8,.004),r,j%2?ivory:d.stone,r*1.4,r,5,3);
    }
    jewel(k,d,chain(PI,1,.006),.021*S,small,0,1.58);
  }
  if(d.cut===0) {
    for(const s of pair) {
      const end=s<0 ? .63 : .755;
      const ribbon=(a,t,pad=0)=>fall(s*(.026+.06*t+.044*sin(7*t)+.25*a/tau*(1-.64*t)),t*end+.018,.024+pad);
      panel(3,16,ribbon,d.facing,satin,false,50,[1,10,mode]);
      panel(1,14,(a,t)=>ribbon(a*.125,t,.005),d.braid,gilt,false);
      jewel(k,d,ribbon(PI,1,.009),.019*S,small,0,1.68);
    }
  }
  return k.finish();
}

export function jewel(k,d,p,r,small,a=0,h=1.22) {
  const [x,y,z]=p, m=small?5:9;
  k.gem(p,r,d.braid,r*h,.48*r,m,3,gilt);
  k.gem([x+sin(a)*r*.37,y,z+cos(a)*r*.37],r*.7,d.stone,r*h*.74,r*.41,m,3,crystal);
  if(!small) for(const s of pair) k.gem([x,y+s*r*h,z],r*.22,ivory,.26*r,.24*r,5,2);
}

// On a hook the sleeve sits outside the folded skirt. The long lining is
// turned out over the forearm. Keep the shoulder breadth of the wooden yoke.
export function hanging(d,small) {
  const k=sewing(), {panel}=k, waist=1.03+d.waist, n=small?16:28;
  const {i,cut,cloth,mode,ground,facing}=d, nap=d.damask?2:mode;
  const drape=(a,t,r=0)=>{
    const wave=cos((small?5:8)*a+t*.68+.63*sin(3*a)), f=fullness(d,t);
    const b=.073+f*.03+.016*wave+r;
    const depth=.118+f*d.depth*.403+.025*wave+r;
    return [sin(a)*b,mix(waist,.042+.014*wave,t),cos(a)*depth,.78+.21*wave];
  };
  // Place the complete train across the broad side of the hanger.
  panel(n,small?6:10,(a,t)=>drape(a-.5*PI,t),(a,t)=>skirtMat(d,a,t),cloth,true,i,[1,1,8+mode]);
  panel(n,2,(a,t)=>drape(a,.948+.052*t,.008),facing,satin,true,i+24,[12,1,mode]);
  const top=(a,t,r=0)=>{
    const w=.08+.017*sin(PI*t)+.009*cos(PI*2*t)+.012*cos(6*a+t*3)+r;
    const y=1.539-.077*cos(a)**2+(cut===3 ? .049:0);
    return [sin(a)*w,mix(y,waist-.034,t),cos(a)*(.185-.08*t+.032*sin(PI*t)**2+r)];
  };
  panel(n,small?4:7,top,ground,cloth,true,i,[3,2,nap]);
  panel(n,1,(a,t)=>top(a,.85+.11*t,.011),facing,satin,true,50,[15,1,mode]);
  panel(n,1,(a,t)=>top(a,.11*t,.008),cut===4?ivory:facing,satin,true,i+24,[9,1,mode]);
  for(const side of pair) {
    const arm=(a,t,pad=0)=>{
      const r=.062-.021*t+.01*cos(4*a)+pad;
      return [side*.044*sin(t*PI)+r*sin(a),1.482-t*.553,side*(.19+.037*t+r*cos(a))];
    };
    const m=small?8:14;
    panel(m,small?5:8,arm,cut===2?0x99562d:ground,cloth,true,cut===2?49:i,[2,2,cut===2?5:nap]);
    for(const f of [.06,.91]) {
      panel(m,1,(a,t)=>arm(a,f+.108*t,.009),cut===4?ivory:facing,satin,true,cut===4?48:i+24,[6,1,cut===4?4:mode]);
    }
    if(d.drop) {
      const stream=(a,t,pad=0)=>{
        const edge=a/PI-1, w=cut===1 ? .049 : .073+.018*t;
        const fall=.91*d.drop*(1-.14*edge*edge+.033*cos(a*(cut===3?3:1)));
        return [side*(.031+.002*t)+w*edge,1.245-t*fall,
          side*(.224+.038*sin(2.16*t)+.018*cos(2*a+.6*t)+pad+.04*edge*edge)];
      };
      const m=small?5:10;
      panel(m,small?4:8,stream,cut===1?ground:d.lining,silk,false,i,[1,3,2]);
      panel(m,1,(a,t)=>stream(a,.87+.13*t,.005),facing,satin,false,i+24,[3,1,mode]);
      for(const e of [0,1]) panel(1,6,(a,t)=>stream(tau*e+(1-2*e)*a*.067,t,.004),d.braid,gilt,false);
    }
    if(cut===4 || cut===2) {
      const opening=t=>cut===2 ? .93-.73*sin(t*PI):.91*(1-t);
      const white=cut===2||d.ermine;
      panel(2,6,(a,t)=>top(PI/2+side*(opening(t)+a*.056),t*.87,.012),
        white?ivory:facing,white?fur:velvet,false,white?48:i,[1,2,white?4:2]);
    }
    if(cut===5) {
      panel(2,6,(a,t)=>drape(-PI/2+side*(.11+.295*t+a*.018),t,.011),0xc89138,satin,false,49,[1,5,5]);
      panel(m,2,(a,t)=>arm(a,.45+.12*t,.013+.006*sin(PI*t)),ivory,silk);
    }
    k.gem(arm(side*PI/2,.2,.01),.013,d.braid,.02,.012,5,2,gilt);
  }
  return k.finish();
}
