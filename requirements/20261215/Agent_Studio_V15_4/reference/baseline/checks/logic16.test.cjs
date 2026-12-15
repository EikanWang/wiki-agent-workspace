/* Run with node logic15.test.cjs [path/to/guide.js] [path/to/data.js] */
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict'),read=n=>fs.readFileSync(n,'utf8');
const code=read(process.argv[2]||'../pages/guide.js');
const data=read(process.argv[3]||'../pages/data.js');
const core=code.substring(code.indexOf('function chart('),code.indexOf('const frame='));
const dom={aux:{style:{},querySelector:()=>null},receipt:{checked:true},alias:{checked:false},omitL2:{checked:false},reorder:{checked:false},nval:{}};
const run=String.raw`
const {labs}=GUIDE;
const $=id=>dom[id],esc=s=>String(s).replace(/</g,'&lt;');
let item,lab,sel,number,freeText,bits=[0,1],total=0;
const document={querySelectorAll:()=>bits.map(bit=>({dataset:{bit}}))};
function choose(k,i=0,n=null){
 item=lab=labs[k];sel=i;inputs();
 if(n!=null)number=n;
 return result();
}
function expect(actual,expected){assert.equal(actual,expected);total++}
function has(actual,expected){assert.ok(actual.includes(expected),actual+' should contain '+expected);total++}
for(const [k,d] of Object.entries(labs)){
 for(let i=0;i<d.choices.length;i++){
  const cfg=sliders[k];
  const range=cfg&&cfg[3][i]!=null?Array.from({length:cfg[2]-cfg[1]+1},(_,i)=>cfg[1]+i):[null];
  for(const n of range){
   const r=choose(k,i,n);
   assert.equal(r.path.length,3);
   assert.ok(!/NaN|undefined|\[object Object\]/.test(JSON.stringify(r)),k+' '+i+' '+n);
   total++;
   if(k==='route')expect(r.path[2],'Exit at '+(i===0?3*Math.ceil(n/3):3+Math.max(0,Math.ceil((n-3)/2))*2));
   if(k==='gain')expect(r.path[2],n<=77?'Accept':'Reject');
   if(k==='kernel'&&n!=null)expect(r.path[2],i===1?(n>=3?'Fix sync':'No candidate'):(n<=24?'Fix spills':'Fix sync'));
   if(k==='depth')expect(r.path[2],n>8?'Blocked':'Allowed');
   if(k==='cost'&&n!=null)expect(r.path[1],(20-n)+' s elapsed');
   if(k==='branch'&&n!=null)expect(r.path[2],n<=70?'Exit':'Repeat');
   if(k==='pair'&&n===76)expect(r.path[2],'Equal latency');
   if(k==='assert'&&n!=null)expect(r.path[2],(i===0?69:76)<=n?'Pass':'Fail');
   if(k==='probe'&&i>0)has(r.path[2],(n+1)+' · 2 events');
   if(k==='retry'&&n!=null)expect(r.path[2],n===0?'Stop':'Recovered');
   if(k==='roi'&&n<=3)expect(r.path[2],'Defer');
  }
 }
}
for(const [fields,initial,blocked] of [[[0,1,3],false,false],[[0,1,3],true,true],[[1,3],false,true],[[0,1],true,false]]){
 bits=fields;dom.omitL2.checked=initial;
 const r=choose('profile',2);expect(r.path[2]==='Blocked',blocked);
 if(blocked)has(r.fig,'Calls · 0');
 else {has(r.fig,'gapUs · 6');expect(r.fig.includes('l2_hit'),bits.includes(3));}
}
dom.omitL2.checked=false;bits=[0,1,3];dom.reorder.checked=true;
has(choose('profile',2).fig,'Source order · l2_hit, occupancy, bandwidth');
has(choose('profile',2).fig,'usedIds · bandwidth, l2_hit');
dom.receipt.checked=false;expect(choose('wiki',2).path[2],'Blocked');
dom.receipt.checked=true;expect(choose('wiki',2).path[2],'Both supported');
dom.alias.checked=true;expect(choose('cycle',0).path[2],'Rejected');
dom.alias.checked=false;expect(choose('cycle',0).path[2],'Allowed');
has(choose('fork',3).fig,'New goal 68 µs');
has(choose('fork',3).fig,'budget_exhausted');
expect(choose('fork',2).fig.includes('>R7<'),false);
expect(choose('cut',0).fig.includes('53 · Carry'),false);
has(choose('rollback',0).fig,'Caller A · s2');
has(choose('rollback',2).fig,'Caller A · s1');
has(choose('usage',0,6).path[1],'8,000');
has(choose('usage',0,6).note,'60%');
expect(choose('usage',0,0).path[2],'Total unknown');
expect(choose('usage',2).path[2],'Total 0');
expect(choose('parallel',1,2).path[2],'Waiting for left');
expect(choose('parallel',0,2).path[2],'One join');
dom.aux.querySelector=()=>({value:'16'});has(choose('probe',1).path[2],'17 · 2 events');
has(choose('probe',2).path[2],'17 · 2 events');has(choose('probe',0).path[0],'Input 7');
choose('skill');freeText='测';has(result().path[1],'3 UTF-8 bytes');
console.log('Verified '+total+' logic/render assertions for '+Object.keys(labs).length+' examples.');
`;
vm.runInNewContext(data+'\n'+core+'\n'+run,{TextEncoder,console,assert,dom});

