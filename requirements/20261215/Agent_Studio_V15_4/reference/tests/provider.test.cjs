/* No external service required. All provider replies are supplied by the test itself. */
'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
require('../app/expr.js');
const F=require('../app/flow.js');
const Model=require('../app/model.js');
function setup(){
 const p=Model.empty(),g=p.graphs.main;
 const n=Model.insert(p,g,'entry','agent');
 const a=p.agents[n.agent],s=p.skills[a.skill];
 Model.site(g,'entry').values={value:{item:'roadmap',versions:[1,2]},privateNote:'hidden'};
 Object.assign(a,{role:'Summarize',privateConfig:'hidden'});
 Object.assign(s,{mode:'handoff',instructions:'Report scope in the requested format.',outputs:{value:'never evaluated',ok:''}});
 Model.site(g,'output').inputs.ok=n.id+'.ok';
 return {p,g,n,a,s};
}
const execute=p=>F.move(F.start(p));
const answer=(r,value)=>({id:r.request.id,outputs:{value,ok:true}});
test('A handoff exposes only the bound role, instructions and named envelope',()=>{
 const {p,a,s}=setup(),r=execute(p);
 assert.equal(r.status,'waiting');assert.equal(r.events.at(-1).phase,'waiting');
 assert.equal(r.events.at(-1).requestId,r.request.id);
 assert.deepEqual(r.request,{id:r.request.id,agent:a.id,skill:s.id,role:a.role,instructions:s.instructions,
  inputs:{value:{item:'roadmap',versions:[1,2]}},outputs:['value','ok']});
 assert(!JSON.stringify(r.request).includes('hidden'));
 assert.throws(()=>{r.request.inputs.value.versions.push(3)});
 assert.throws(()=>{r.request=null});
 s.instructions='later version';assert.notEqual(s.instructions,r.request.instructions);
 const reply=answer(r,{text:'done',sources:[1,'v2',false,null]});
 F.move(r,'run',reply);
 assert.equal(r.status,'completed');assert.equal(r.request,null);assert.deepEqual(r.result,reply.outputs);
 assert.equal(r.events.at(-2).requestId,reply.id);
 reply.outputs.value.sources.push(42);assert.equal(r.result.value.sources.length,4);
 assert.throws(()=>F.move(r,'run',reply));assert.equal(r.status,'completed');
});
test('Invalid handoff mode, missing instructions, invalid identifiers and missing outputs fail preflight',()=>{
 for(const mut of [
  s=>s.mode='unknown',s=>delete s.instructions,s=>s.instructions='   ',s=>s.instructions={secret:true},
  s=>s.outputs={},s=>s.outputs={'bad port':'result'},s=>s.params=['bad port'],s=>s.mode='expression'
 ]){
  const {p,s}=setup();mut(s);assert.throws(()=>F.start(p));
 }
 const {p,a}=setup();a.role={extra:'hidden'};assert.throws(()=>F.start(p));
});
test('Malformed responses preserve the live request and do not spend a retry',()=>{
 const {p,n}=setup();n.retries=1;
 const r=execute(p),req=r.request,id=req.id,history=r.events;
 const circular={};circular.ref=circular;
 const trap={};let inspected=false;
 Object.defineProperty(trap,'secret',{enumerable:true,get(){inspected=true}});
 const sparse=[];sparse.length=2;
 for(const bad of [null,true,false,{},42,{id,outputs:{}},{id,outputs:{value:2}},
  {id,outputs:{value:1,ok:true,extra:[]}}, {id,error:''},{id,error:'   '},{id,error:2},
  {id,error:'failed',outputs:{value:1,ok:true}},{id,error:'fail',note:'other'},
  {id:'wrong',outputs:{value:1,ok:false}},{id:[id],outputs:{value:1,ok:true}},
  ...[sparse,circular,trap,NaN,Infinity,-Infinity,new Date(),new Map(),1n,Symbol(),function(){},undefined,'\uDFFF'].map(v=>answer(r,v))]){
  assert.throws(()=>F.move(r,'run',bad));
  assert.equal(r.request,req);assert.equal(r.status,'waiting');assert.equal(r.events,history);
 }
 F.move(r);assert.equal(r.request,req);assert(!inspected);
 F.move(r,'run',answer(r,null));assert.deepEqual(r.result,{value:null,ok:true});
});
test('Unique request IDs across runs and attempt retries at the same operation',()=>{
 const {p,n}=setup();n.retries=1;n.bp=true;
 const r=execute(p),other=execute(p);
 assert.equal(r.status,'paused');assert.equal(r.request,null);
 F.move(r);F.move(other);const req=r.request;
 assert.notEqual(req.id,other.request.id);
 assert.throws(()=>F.move(other,'run',answer(r,'wrong run')));
 const old=answer(r,'old value');
 F.move(r,'into',{id:req.id,error:'service busy'});
 assert.equal(r.status,'waiting');assert.notEqual(r.request.id,req.id);
 assert.deepEqual(r.request.inputs,req.inputs);assert.equal(r.current.attempt,2);
 assert.throws(()=>F.move(r,'run',old));
 F.move(r,'run',answer(r,'updated'));assert.equal(r.result.value,'updated');
 assert.deepEqual(r.events.filter(e=>e.node===n.id).map(e=>e.phase),['before','waiting','retry','waiting','done']);
 assert.deepEqual(r.events.filter(e=>e.phase==='waiting').map(e=>e.attempt),[1,2]);
 assert.deepEqual(r.events.filter(e=>e.phase==='waiting').map(e=>e.bindings),[r.events[1].bindings,r.events[1].bindings]);
});
test('Explicit failure exhausts the retry policy without publishing any data',()=>{
 const {p,n}=setup();n.retries=2;
 const r=execute(p),ids=new Set();
 for(let i=1;i<=3;i++){
  ids.add(r.request.id);F.move(r,'run',{id:r.request.id,error:'Failed '+i});
 }
 assert.equal(ids.size,3);assert.equal(r.status,'failed');assert.equal(r.quality,'failed');
 assert.equal(r.reason,'Failed 3');assert.equal(r.result,null);assert.equal(r.request,null);
 assert(!r.events.some(e=>e.node===n.id&&Object.keys(e.outputs).length));
});
test('Replies cannot approve a later human gate or satisfy another queued handoff',()=>{
 const {p,g,n}=setup();
 Model.site(g,'output').inputs={value:n.id+'.value'};
 const approve=Model.insert(p,g,n.id,'approval');
 const second=Model.insert(p,g,approve.id,'agent',n.agent,'yes');
 second.inputs.value=n.id+'.value';
 const r=execute(p),first=answer(r,'pending');
 F.move(r,'run',first);assert.equal(r.status,'waiting');assert.equal(r.request,null);
 assert.equal(r.current.node,approve.id);assert.throws(()=>F.move(r,'run',first));
 F.move(r,'run',true);assert.equal(r.status,'waiting');assert.equal(r.current.node,second.id);
 assert.notEqual(r.request.id,first.id);assert.deepEqual(r.request.inputs,{value:'pending'});
 assert.throws(()=>F.move(r,'run',first));assert.throws(()=>F.move(r,'run',true));
 F.move(r,'run',answer(r,'ignored upstream'));assert.equal(r.status,'completed');
});
test('Nested handoff respects carry, breakpoint filters, assertion and failed quality after resume',()=>{
 const p=Model.empty(),g=p.graphs.main,loop=Model.insert(p,g,'entry','loop');
 loop.test='value > 2';loop.limit=2;
 const body=p.graphs[loop.graph],step=Model.insert(p,body,'entry','agent');
 Object.assign(step,{bp:true,bpRound:2,check:'value > 3',checkRound:2});
 Object.assign(p.skills[p.agents[step.agent].skill],{mode:'handoff',instructions:'Increment the counter.'});
 const r=execute(p),firstId=r.request.id;
 F.move(r,'run',{id:firstId,outputs:{value:2}});
 assert.deepEqual(r.current.rounds,[2]);assert.equal(r.status,'paused');assert.equal(r.request,null);
 F.move(r);assert.equal(r.request.inputs.value,2);assert.notEqual(firstId,r.request.id);
 F.move(r,'run',{id:r.request.id,outputs:{value:3}});
 assert.equal(r.status,'paused');assert.equal(r.request,null);assert.equal(r.quality,'failed');
 F.move(r);assert.equal(r.status,'completed');assert.equal(r.quality,'failed');assert.deepEqual(r.result,{value:3});
});

