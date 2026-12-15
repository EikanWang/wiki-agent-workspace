'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),F=require('../dist/engine.js');
function execute(g){
 const s=F.create(g);F.advance(s,false,false,true);return s;
}
function fixture(op,data,extra={}){
 const g=F.blank();
 g.nodes[0].value=JSON.stringify(data);g.nodes[0].next='work';
 g.nodes.push(F.node('work','agent','Example',1,0,'source',{op,next:'finish',...extra}));
 F.find(g,'finish').inputs[0].ref='work.result';
 return g;
}
test('Wiki fixtures reject supplied truth flags, copied citations and receipts from an earlier run',()=>{
 const trusted=execute(F.wiki()),verified=trusted.events.find(e=>e.output?.verified===true).output;
 const draft=trusted.events.find(e=>e.node==='writer').output;
 assert.equal(trusted.result.review.supported,true);
 for(const [op,payload] of [['verify',verified],['write',verified],['review',draft],['write',{...verified,privateNotes:'private'}]]){
  const s=execute(fixture(op,payload));
  assert.equal(s.status,'error',op);assert.match(s.message,/Missing/);assert.equal(s.result,undefined);
  assert.deepEqual(s.events.map(e=>e.node),['source']);
 }
});
test('Nested Wiki calls and both parallel readers keep the same in-run evidence identity',()=>{
 const g=F.wiki();for(const k of ['find','proof','writer','audit'])F.wrap(F.find(g,k),'wf'+k);
 F.parallel(g,'gate','x','yes');
 for(const arm of ['xL','xR']){
  const n=F.find(g,arm);n.inputs[0].ref='proof.result';n.op='write';
 }
 const s=execute(g);assert.equal(s.status,'done',s.message);
 assert.equal(s.result.review.supported,true);assert.equal(s.result.review.citation,'fixture/ci/C7');
 for(const arm of ['xL','xR'])assert.equal(s.events.find(e=>e.node===arm).output.claim,'C7 passed CI.');
});
test('A denied Wiki repeat exposes the unresolved question without the rejected claim or source',()=>{
 const g=F.wiki();F.find(g,'retry').limit=1;
 const s=execute(g);assert.equal(s.outcome,'partial');
 assert.equal(s.events.some(e=>e.node==='writer'),false);
 assert.deepEqual(s.result.data.unresolved,['Which build passed CI?']);
 assert.doesNotMatch(JSON.stringify(s.result),/draft note|C7|claim|source/);
});
test('Exact decimal gain thresholds remain inclusive at different scales and exclude a nearby value',()=>{
 for(const [base,sample,min,expected] of [[3,2.91,3,true],[3,2.910000000000001,3,false],[1e-7,9.7e-8,3,true],[0.1,0.0995,0.5,true],[80,80,0,true],[80,80.01,0,false]]){
  const s=execute(fixture('validate',{base,sample},{min}));
  assert.equal(s.status,'done',s.message);assert.equal(s.result.accepted,expected);
  if(expected)assert.equal(s.result.gain,min);assert.equal(s.result.latency,expected?sample:base);
 }
});
test('Unbound optional ports stay absent through conversion while explicit null, false, zero and empty lists survive',()=>{
 const g=fixture('merge',{a:null,b:false,c:0,d:[]});
 const keys=['a','b','c','d'];
 g.nodes[0].out=keys.map(key=>({key,field:key}));
 const agent=F.find(g,'work');
 agent.inputs=[{key:'optional',ref:'',optional:true},...keys.map(key=>({key,ref:'source.'+key}))];
 const before=execute(g);assert.deepEqual(before.result,{a:null,b:false,c:0,d:[]});
 F.wrap(agent,'child');assert.deepEqual(execute(g).result,before.result);
 agent.inputs[0].ref='source.missing';assert.throws(()=>F.create(g),/check input/);
 agent.inputs[0]={key:'optional',ref:''};assert.throws(()=>F.create(g),/check input/);
});
test('Optional absence does not publish undefined or an inherited object property',()=>{
 const g=F.blank(),end=F.find(g,'finish');
 end.inputs=[{key:'toString',ref:'',optional:true}];
 assert.deepEqual(execute(g).result,{});
 const p=fixture('pass',{});F.find(p,'work').inputs=end.inputs;
 const s=execute(p);assert.equal(s.status,'error');assert.match(s.message,/missing primary/);
});
test('Missing optional ports are valid in a multi-port feedback envelope',()=>{
 const g=fixture('merge',{x:1}),a=F.find(g,'work');
 a.inputs.push({key:'extra',optional:true,ref:''});
 const child=F.wrap(a,'nested');F.find(child,'work').next='loop';
 child.nodes.push(F.node('loop','loop','Repeat',1,1,'work',{repeat:'work',feedback:'in',exit:'out',limit:2}));
 const s=execute(g);assert.equal(s.outcome,'partial',s.message);
 assert.deepEqual(s.events.filter(e=>e.site==='/work'&&e.node==='work').map(e=>e.inputs),[{data:{x:1}},{data:{x:1}}]);
});
test('Strict JSON decoding rejects duplicate names even with escapes and keeps distinct scopes separate',()=>{
 const malformed=String.raw`{"v":{"id":1,"\u0069d":2}}`;
 assert.throws(()=>F.parseJSON(malformed),/Duplicate JSON key/);
 const g=F.blank();g.nodes[0].value=malformed;
 assert.throws(()=>F.create(g),/Duplicate JSON key/);
 const valid=[{id:'{":"key"}'},{id:2},{nested:[{id:'"a":'},{id:null}]}];
 assert.deepEqual(F.parseJSON(JSON.stringify(valid)),valid);
 assert.throws(()=>F.parseJSON('{"latency":1e500}'),/finite/);
});
test('An invalid breakpoint cannot silently miss and an imported assertion filter cannot coerce a string',()=>{
 const g=F.kernel();g.breaks[0].path='inpt.sample';assert.throws(()=>F.create(g),/breakpoint path/);
 g.breaks[0].path='input.sample';g.checks[0].accepted='false';assert.throws(()=>F.create(g),/Boolean/);
 g.checks[0].accepted=false;const child=F.wrap(F.find(g,'validator'),'wf');
 child.breaks.push(F.bp('x','in'));assert.throws(()=>F.create(g),/rule target/);
});
test('Two default runs have distinct operations and parallel consumers see immutable snapshots',()=>{
 const g=F.blank();F.parallel(g,'source','p');F.find(g,'source').value='{"array":[0]}';
 const s=F.create(g);F.advance(s,true);
 const event=s.location;assert.throws(()=>event.output.array.push(3),TypeError);
 F.advance(s);assert.equal(s.status,'done');
 assert.notEqual(event.operation,execute(g).events[0].operation);
 assert.deepEqual(s.events.find(e=>e.node==='pJ').output,{left:{array:[0]},right:{array:[0]}});
});
test('A failed retry, a held result and their check receipts remain immutable snapshots',()=>{
 const g=fixture('pass',{x:1},{failures:1,retries:1});
 g.checks=[F.check('verify','work','x','=','2')];
 const s=F.create(g);F.advance(s);
 assert.equal(s.status,'paused');
 const failed=s.events.find(e=>e.phase==='attempt'),held=s.location;
 assert.throws(()=>failed.route='done',TypeError);
 assert.throws(()=>held.checks[0].status='pass',TypeError);
 assert.throws(()=>held.path[0]=5,TypeError);
 F.advance(s);assert.equal(s.outcome,'completed');
 assert.equal(held.checks[0].status,'fail');
});
test('A Loop cannot carry a missing optional argument or commit a phantom next Round',()=>{
 const g=F.kernel(),node=F.find(g,'loop');node.inputs[0]={key:'data',ref:'',optional:true};
 const s=execute(g);assert.equal(s.status,'error');assert.match(s.message,/feedback requires/);
 assert.equal(s.stack[0].round,1);assert.equal(s.events.at(-1).node,'branch');
 assert.equal(s.events.some(e=>e.node==='loop'),false);
});
test('A recurrence check without a baseline cannot report successful uniqueness',()=>{
 const c=F.check('retry','work','plan','unique');
 assert.equal(F.verdict(c,{output:{plan:'Layout',accepted:true}}).status,'unknown');
 assert.equal(F.verdict(c,{output:{plan:'Layout',base:130}}).status,'unknown');
});
