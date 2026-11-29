// Run: node tests/pitch-regression.cjs
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../audio_lab.html'),'utf8');
const start=html.indexOf('function yin('),end=html.indexOf('function createTracker(',start);
if(start<0||end<0)throw new Error('Pitch engine not found');
const ctx=vm.createContext({});vm.runInContext(html.slice(start,end)+'\nthis.pitch=yin;',ctx);
function baseline(buf,sr){let n=buf.length,lo=Math.max(2,Math.floor(sr/1500)),hi=Math.min(Math.floor(sr/55),Math.floor(n/2)-1),len=n-hi;let mean=0;for(let x of buf)mean+=x;mean/=n;let e=0;for(let x of buf)e+=(x-mean)**2;let rms=Math.sqrt(e/n);if(rms<.002||hi<=lo)return null;let d=new Float64Array(hi+1),sum=0;for(let t=1;t<=hi;t++){let v=0;for(let i=0;i<len;i++){let x=buf[i]-buf[i+t];v+=x*x}sum+=v;d[t]=sum?v*t/sum:1}let t=lo;while(t<hi&&d[t]>=.15)t++;if(t===hi)return null;while(t<hi&&d[t+1]<d[t])t++;let a=d[t-1],b=d[t],c=d[t+1],den=a-2*b+c;let delta=t<hi&&Number.isFinite(den)&&Math.abs(den)>1e-12?Math.max(-.5,Math.min(.5,.5*(a-c)/den)):0;let f=sr/(t+delta);return Number.isFinite(f)&&f>=55&&f<=1500?{f,quality:1-d[t],rms}:null}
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
 function evaluate(fn){let passed=0,detected=0,max=0,failures=[];for(const c of cases){const p=fn(c.buf,c.sr);const err=p&&c.f?Math.abs(1200*Math.log2(p.f/c.f)):null;if(err!==null&&Number.isFinite(err)){max=Math.max(max,err);detected++}const ok=c.f===null?p===null:p!==null&&err<=15;if(ok)passed++;else failures.push({sr:c.sr,f:c.f,kind:c.kind,estimate:p?.f??null,error:err});}return {passed,total:cases.length,detected,maxError:max,failures}}
 return {old:evaluate(oldYin),next:evaluate(newYin)};
}
const result=runTests(baseline,ctx.pitch);console.log(JSON.stringify(result,null,2));if(result.next.passed!==result.next.total)process.exitCode=1;
