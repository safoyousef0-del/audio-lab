// Run: node tests/pitch-v41.cjs
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const html=fs.readFileSync(path.join(__dirname,'../audio_lab.html'),'utf8');const start=html.indexOf('function yin('),end=html.indexOf('const tracker=createTracker()',start);const ctx=vm.createContext({});vm.runInContext(html.slice(start,end)+'\nthis.pitch=yin;this.makeTracker=createTracker;this.windowSize=windowSize;this.livePitch=livePitch;',ctx);const {pitch,makeTracker,windowSize,livePitch}=ctx;
function baseline(buf,sr){
  const n=buf.length;
  if(!Number.isFinite(sr)||sr<=0||n<16)return null;
  const hi=Math.min(Math.ceil(sr/55*1.12)+2,Math.floor(n/2)-1),len=n-hi;
  if(hi<4)return null;
  let mean=0,e=0;for(let i=0;i<n;i++){if(!Number.isFinite(buf[i]))return null;mean+=buf[i]}mean/=n;
  for(let i=0;i<n;i++){const x=buf[i]-mean;e+=x*x}
  const rms=Math.sqrt(e/n);if(rms<.002)return null;
  const raw=new Float64Array(hi+1),cm=new Float64Array(hi+1);
  let sum=0,best=0,bestRaw=Infinity,lastLag=0,firstEnd=0;
  for(let t=1;t<=hi;t++){
    let v=0;for(let i=0;i<len;i++){const x=buf[i]-buf[i+t];v+=x*x}
    raw[t]=v;lastLag=t;sum+=v;cm[t]=sum>0?v*t/sum:1;
    if(!firstEnd&&t>=2&&cm[t]<.15&&v<bestRaw){best=t;bestRaw=v}
    if(best&&!firstEnd&&cm[t]>.25){firstEnd=t;if(cm[best]<.012||sr/(best+.5)>1507.5)break}
    if(firstEnd&&t>=Math.ceil(best*2.1)+2)break;
  }
  if(!best||best>=lastLag)return null;
  if(firstEnd&&cm[best]>=.012&&sr/(best+.5)<=1507.5){
    const lo2=Math.max(firstEnd,Math.floor(best*1.94)),hi2=Math.min(lastLag-1,Math.ceil(best*2.06));
    let alt=0;for(let t=lo2;t<=hi2;t++)if(!alt||raw[t]<raw[alt])alt=t;
    // A clearly better second period may indicate a dominant second harmonic.
    if(alt&&alt>lo2&&alt<hi2&&cm[alt]<cm[best]*.55&&cm[best]-cm[alt]>.018)best=alt;
  }
  const radius=Math.max(1,Math.min(48,Math.round(best*.035),best-1,lastLag-best));
  let s0=0,s2=0,s4=0,sy=0,sxy=0,sx2y=0;
  for(let x=-radius;x<=radius;x++){const y=raw[best+x],x2=x*x;s0++;s2+=x2;s4+=x2*x2;sy+=y;sxy+=x*y;sx2y+=x2*y}
  const a=(s0*sx2y-s2*sy)/(s0*s4-s2*s2),b=sxy/s2;
  const delta=a>1e-12?Math.max(-radius,Math.min(radius,-b/(2*a))):0;
  const f=sr/(best+delta);
  return Number.isFinite(f)&&f>=54.5&&f<=1507.5?{f,quality:Math.max(0,Math.min(1,1-cm[best])),rms}:null;
}

function advancedTests(old,next){
 let seed=710287;const rnd=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296*2-1};
 const cases=[];
 for(const sr of [44100,48000,96000])for(const f of [57,73,103,147,233,351,523,742,1137,1473])for(const kind of ["noise","ramp","harmonic","dcRamp","strongSecond"]){
 const phase=rnd()*Math.PI;const buf=Float32Array.from({length:4096},(_,i)=>{let u=i/4095,x=2*Math.PI*f*i/sr+phase;return kind==="noise"?.18*Math.sin(x)+.09*rnd():kind==="ramp"?(.015+.28*u*u)*Math.sin(x):kind==="harmonic"?.12*Math.sin(x)+.15*Math.sin(2*x+.3)+.11*Math.sin(3*x-1)+.03*rnd():kind==="dcRamp"?.1+(.04+.2*u)*Math.sin(x):.045*Math.sin(x)+.25*Math.sin(2*x)+.02*rnd()});cases.push({sr,f,kind,buf})}
 let a=0,b=0,reg=[],fail=[];
 const error=(p,f)=>p?Math.abs(1200*Math.log2(p.f/f)):null;
 for(const c of cases){const x=error(old(c.buf,c.sr),c.f),y=error(next(c.buf,c.sr),c.f),ok1=x!==null&&x<=15,ok2=y!==null&&y<=15;a+=ok1;b+=ok2;if(ok1&&!ok2)reg.push({sr:c.sr,f:c.f,kind:c.kind});if(!ok2)fail.push({sr:c.sr,f:c.f,kind:c.kind,error:y})}
 const negative=[];for(const sr of [44100,48000,96000])for(const f of [1600,1800,2300,2800,3500,5000])for(const noise of [0,.025,.08]){const buf=Float32Array.from({length:4096},(_,i)=>.25*Math.sin(2*Math.PI*f*i/sr)+noise*rnd());const p=next(buf,sr);if(p)negative.push({sr,f,noise,estimate:p.f})}
 const adapt=[];for(const sr of [32000,44100,48000,88200,96000,192000])for(const f of [55,65.406,98,220,440,1500])for(const kind of ['pure','fade','second']){
 const n=windowSize(sr);const buf=Float32Array.from({length:n},(_,i)=>{const x=2*Math.PI*f*i/sr+.8;return kind==='fade'?(.035+.22*i/n)*Math.sin(x):kind==='second'&&f<750?.055*Math.sin(x)+.28*Math.sin(2*x):.3*Math.sin(x)});const e=error(livePitch(buf,sr,next),f);adapt.push({sr,f,kind,e,ok:e!==null&&e<=15})}
 return {extra:{old:a,next:b,total:cases.length,reg,fail},negative:{total:54,fail:negative},adaptive:{passed:adapt.filter(x=>x.ok).length,total:adapt.length,fail:adapt.filter(x=>!x.ok)}};
}
function trackerChecks(make){
 const t=make(),p=(f,q=.95)=>({f,quality:q}),checks=[];
 const check=(label,ok)=>checks.push({label,ok:!!ok});
 check("initial",t.push(p(220)).display===null);
 check("confirm",t.push(p(220)).display?.f===220);
 check("range",t.push(p(221)).range===220);
 check("octave spike",t.push(p(440)).display===null);
 check("return",t.push(p(220)).range===null);
 check("semitone",t.push(p(233.08)).display?.f===233.08);
 check("melodic jump",t.push(p(293.66)).display?.f===293.66);
 check("glissando",t.push(p(300)).display?.f===300&&t.push(p(310)).display?.f===310);
 check("real octave held",t.push(p(620)).display===null&&t.push(p(620)).display?.f===620);
 check("low confidence jump",t.push(p(420,.86)).display===null);
 check("silence",t.push(null).display===null&&t.push(p(330)).display===null);
 check("new note",t.push(p(330)).display?.f===330);
 check("fast",t.push(p(440),false).display?.f===440);
 check("invalid",t.push({f:NaN,quality:1}).display===null);
 t.reset();check("reset",t.push(p(110)).display===null);
 return checks;
}
const r=advancedTests(baseline,pitch),checks=trackerChecks(makeTracker);console.log(JSON.stringify({r,checks},null,2));assert.equal(r.extra.next,150);assert.equal(r.negative.fail.length,0);assert.equal(r.adaptive.passed,108);assert.ok(checks.every(x=>x.ok));
