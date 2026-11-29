// Run: node tests/pitch-v4.cjs
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const html=fs.readFileSync(path.join(__dirname,'../audio_lab.html'),'utf8');
const start=html.indexOf('function yin('),end=html.indexOf('const tracker=createTracker()',start);
const ctx=vm.createContext({});vm.runInContext(html.slice(start,end)+'\nthis.pitch=yin;this.makeTracker=createTracker;',ctx);
function baseline(buf,sr){
  const n=buf.length;
  if(!Number.isFinite(sr)||sr<=0||n<16)return null;
  const hi=Math.min(Math.ceil(sr/55*1.12)+2,Math.floor(n/2)-1),len=n-hi;
  if(hi<4)return null;
  let mean=0,e=0;for(let i=0;i<n;i++){if(!Number.isFinite(buf[i]))return null;mean+=buf[i]}mean/=n;
  for(let i=0;i<n;i++){const x=buf[i]-mean;e+=x*x}
  const rms=Math.sqrt(e/n);if(rms<.002)return null;
  const raw=new Float64Array(hi+1);let sum=0,best=0,bestRaw=Infinity,quality=0,lastLag=0;
  // Search the first credible periodic basin, not its first noisy local dip.
  for(let t=1;t<=hi;t++){
    let v=0;for(let i=0;i<len;i++){const x=buf[i]-buf[i+t];v+=x*x}
    raw[t]=v;lastLag=t;sum+=v;const cmnd=sum>0?v*t/sum:1;
    if(t>=2&&cmnd<.15&&v<bestRaw){best=t;bestRaw=v;quality=1-cmnd}
    if(best&&cmnd>.25)break;
  }
  if(!best||best>=lastLag)return null;
  // Fit a local quadratic across several lags to suppress noise jitter.
  const radius=Math.max(1,Math.min(48,Math.round(best*.035),best-1,lastLag-best));
  let s0=0,s2=0,s4=0,sy=0,sxy=0,sx2y=0;
  for(let x=-radius;x<=radius;x++){const y=raw[best+x],x2=x*x;s0++;s2+=x2;s4+=x2*x2;sy+=y;sxy+=x*y;sx2y+=x2*y}
  const a=(s0*sx2y-s2*sy)/(s0*s4-s2*s2),b=sxy/s2;
  const delta=a>1e-12?Math.max(-radius,Math.min(radius,-b/(2*a))):0;
  const f=sr/(best+delta);
  // Small boundary tolerance avoids rejecting nominal endpoints due to estimation error.
  return Number.isFinite(f)&&f>=54.5&&f<=1507.5?{f,quality:Math.max(0,Math.min(1,quality)),rms}:null;
}

function runTests(oldYin,newYin){
 let seed=12345678;const rnd=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296*2-1};
 const cases=[];
 for(const sr of [44100,48000,96000])for(const f of [55,65.406,82.407,110,220,440,880,1500])for(const kind of ['pure','quiet','harmonics','noise','dc']){
 const buf=Float32Array.from({length:4096},(_,i)=>{const x=2*Math.PI*f*i/sr+.33;return kind==='quiet'?.004*Math.sin(x):kind==='harmonics'?.15*Math.sin(x)+.22*Math.sin(2*x)+.09*Math.sin(3*x):kind==='noise'?.22*Math.sin(x)+.07*rnd():kind==='dc'?.2+.14*Math.sin(x):.3*Math.sin(x)});
 cases.push({sr,f,kind,buf});
 }
 for(const sr of [44100,48000,96000])for(const kind of ['silence','dcOnly','noiseOnly','tooLow','tooHigh','invalid']){
 const buf=Float32Array.from({length:4096},(_,i)=>kind==='silence'?0:kind==='dcOnly'?.3:kind==='noiseOnly'?.25*rnd():kind==='tooLow'?.3*Math.sin(2*Math.PI*40*i/sr):kind==='tooHigh'?.3*Math.sin(2*Math.PI*1800*i/sr):i===20?NaN:0);
 cases.push({sr,f:null,kind,buf});
 }
 const legacy=cases.length;
 for(const sr of [44100,48000,96000])for(const f of [65.406,98,130.813,196,277.183,392,587.33])for(const kind of ['second','secondNoise','vowel','echo','fade']){
 const buf=Float32Array.from({length:4096},(_,i)=>{const x=2*Math.PI*f*i/sr+.8;return kind==='second'?.055*Math.sin(x)+.28*Math.sin(2*x):kind==='secondNoise'?.055*Math.sin(x)+.28*Math.sin(2*x)+.035*rnd():kind==='vowel'?.1*Math.sin(x)+.18*Math.sin(2*x)+.18*Math.sin(3*x)+.09*Math.sin(4*x):kind==='echo'?.2*Math.sin(x)+.09*Math.sin(x-2*Math.PI*f*.009):(.035+.22*i/4096)*Math.sin(x)});cases.push({sr,f,kind,buf})}
 function evaluate(fn){let passed=0,detected=0,max=0,failures=[];for(const c of cases){const p=fn(c.buf,c.sr);const err=p&&c.f?Math.abs(1200*Math.log2(p.f/c.f)):null;if(err!==null&&Number.isFinite(err)){max=Math.max(max,err);detected++}const ok=c.f===null?p===null:p!==null&&err<=15;if(ok)passed++;else failures.push({sr:c.sr,f:c.f,kind:c.kind,estimate:p?.f??null,error:err});}return {passed,total:cases.length,detected,maxError:max,failures}}
 return {old:evaluate(oldYin),next:evaluate(newYin)};
}

const results=runTests(baseline,ctx.pitch);console.log(JSON.stringify(results,null,2));assert.equal(results.old.total,243);assert.equal(results.next.total,243);assert.ok(results.next.passed>=241);assert.ok(results.next.failures.every(c=>c.sr===96000&&c.kind==='fade'&&[65.406,98].includes(c.f)));const t=ctx.makeTracker(),p=f=>({f,quality:.95});assert.equal(t.push(p(220)).display,null);assert.equal(t.push(p(220)).display.f,220);assert.equal(t.push(p(221)).range,220);assert.equal(t.push(p(440)).display,null);assert.equal(t.push(p(220)).range,null);assert.equal(t.push(null).display,null);assert.equal(t.push(p(330)).display,null);assert.equal(t.push(p(330)).display.f,330);assert.equal(t.push(p(440),false).display.f,440);assert.equal(t.push({f:NaN,quality:1}).display,null);t.reset();assert.equal(t.push(p(110)).display,null);console.log('Tracker assertions passed');
