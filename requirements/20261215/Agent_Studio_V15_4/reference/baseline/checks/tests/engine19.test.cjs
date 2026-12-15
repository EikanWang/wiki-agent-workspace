'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const F=require('../dist/engine.js');
function run(g){
 const s=F.create(g);F.advance(s,false,false,true);return s;
}
function reviewGate(){
 const g=F.blank();
 F.find(g,'source').next='permit';
 g.nodes.push(F.node('permit','approval','Confirm',1,0,'source',{approved:'finish',rejected:'finish'}));
 F.find(g,'finish').inputs[0].ref='permit.result';
 return g;
}
test('A retry cannot substitute the supported Wiki question for the original request',()=>{
 for(const nested of [false,true]){
  const g=F.wiki();
  if(nested)F.wrap(F.find(g,'find'),'nested');
  const source=F.find(g,'query');
  g.nodes.push(F.node('other','data','Replacement',0,1,'',{value:source.value}));
  source.value=JSON.stringify({question:'Which build passed production tests?'});
  F.find(g,'retry').inputs[0].ref='other.result';
  const s=run(g);
  assert.equal(s.status,'error');assert.match(s.message,/question changed/i);
  assert(!s.events.some(e=>e.node==='writer'||e.output?.verified||e.output?.claim));
  assert.equal(s.result,undefined);
 }
 const g=F.wiki();
 F.find(g,'query').value='{"question":"  WHICH BUILD PASSED CI?  "}';
 assert.equal(run(g).result.review.supported,true);
 F.find(g,'query').value='{"question":"Which build passed CI and production tests?"}';
 assert.equal(run(g).outcome,'partial');
});
test('Protected Wiki handlers reject unapproved side inputs before any breakpoint or retry event',()=>{
 for(const id of ['proof','writer','audit']){
  const g=F.wiki(),n=F.find(g,id);
  g.nodes.push(F.node('notes','data','Private rationale',0,1,'',{value:'{"private":"marker"}'}));
  n.inputs.push({key:'notes',ref:'notes.result',optional:true});
  n.failures=1;n.retries=1;g.breaks=[F.bp('before',id)];
  const s=F.create(g);F.advance(s);
  assert.equal(s.status,'error',id);assert.match(s.message,/receipt|authorized/);
  assert.equal(s.location.inputs,undefined);
  assert(!s.events.some(e=>e.node===id));
  n.inputs[1].ref='';
  assert.equal(run(g).result.review.supported,true);
 }
});
test('An unverified payload cannot reach a held Writer through the conversion helper',()=>{
 const g=F.blank();F.find(g,'source').next='writer';
 const n=F.node('writer','agent','Writer',1,0,'source',{op:'write',next:'finish'});
 g.nodes.push(n);
 const child=F.wrap(n,'nested');
 child.breaks.push(F.bp('hold','work'));
 const s=F.create(g);F.advance(s);
 assert.equal(s.status,'error');assert.match(s.message,/Missing verified source/);
 assert.equal(s.location.inputs,undefined);assert.equal(s.location.site,'/writer');
 assert.equal(s.events.length,1);
});
test('An approval cannot hold or consume an absent primary value',()=>{
 const g=reviewGate(),n=F.find(g,'permit');
 n.inputs[0]={key:'missing',ref:'',optional:true};
 const s=run(g);assert.equal(s.status,'error');assert.match(s.message,/primary input/);
 assert.equal(s.pending,undefined);assert.throws(()=>F.approve(s,true),/No pending/);
});
test('Exhausting the Loop limit cannot mask absent carried data',()=>{
 const g=F.kernel(),n=F.find(g,'loop');n.limit=1;
 n.inputs[0]={key:'missing',ref:'',optional:true};
 const s=run(g);assert.equal(s.status,'error');
 assert.match(s.message,/feedback/);assert(!s.events.some(e=>e.node==='loop'));
 assert.equal(s.result,undefined);
});
test('Projected fields do not synthesize string characters or JavaScript length properties',()=>{
 const g=F.blank(),src=F.find(g,'source'),end=F.find(g,'finish');
 src.value=JSON.stringify({word:'👋',items:['A'],record:{length:0}});
 src.out=['word.0','word.length','items.length','items.0','record.length'].map((field,i)=>({key:'v'+i,field}));
 end.inputs=src.out.map(o=>({key:o.key,ref:'source.'+o.key,optional:true}));
 const s=run(g);assert.deepEqual(s.result,{v3:'A',v4:0});
 assert.equal(F.get(s.events[0].output,'word.0'),undefined);
});
test('An imported singleton list cannot act as a scalar numeric threshold',()=>{
 const g=F.kernel(),d=F.find(g,'decision');d.target=[70];
 assert.throws(()=>F.create(g),/numeric/);
 d.target='70';g.checks[0].value=[70];
 assert.throws(()=>F.create(g),/numeric/);
 const r=F.check('a','source','n','=',[1]);
 assert.equal(F.verdict(r,{output:{n:1}}).status,'unknown');
 assert.equal(F.verdict(r,{output:{n:[1]}}).status,'pass');
});
test('The active run pins nested handlers, input mappings and assertions while permitting live breakpoint replacement',()=>{
 const g=F.wiki();F.wrap(F.find(g,'writer'),'child');
 const s=F.create(g);F.advance(s);assert.equal(s.status,'paused');
 const n=F.find(s.g,'writer');
 assert.throws(()=>F.find(n.child,'work').op='pass',TypeError);
 assert.throws(()=>n.inputs[0].ref='find.result',TypeError);
 assert.throws(()=>s.g.checks[1].on=false,TypeError);
 assert.throws(()=>s.g.nodes=[],TypeError);
 n.child.breaks=[F.bp('childStop','work')];
 F.advance(s);assert.equal(s.location.breakpoint.id,'childStop');
 F.advance(s);assert.equal(s.result.review.supported,true);
 assert.equal(F.create(F.copy(s.g)).status,'ready');
});
