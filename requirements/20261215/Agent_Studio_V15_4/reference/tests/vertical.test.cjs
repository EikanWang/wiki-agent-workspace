'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
require('../app/expr.js');
const Flow=require('../app/flow.js'), Edit=require('../app/edit.js'), M=require('../app/model.js');

test('New project, convert, extend, inspect failed assertion and rewire only Return',()=>{
 const p=M.empty('Independent check'), g=p.graphs[p.root];
 M.site(g,'entry').values.value=17;
 const a=M.insert(p,g,'entry','agent');
 p.skills[p.agents[a.agent].skill].outputs.value='value * 3 + 2';
 Object.assign(a,{check:'value === 53',bp:true});
 const q=Edit.convert(p,p.root,a.id), wrapper=M.site(q.graphs[q.root],a.id);
 const child=q.graphs[q.agents[wrapper.agent].graph];
 const first=M.site(child,a.id);
 assert.equal(first.agent,a.agent);
 assert.equal(first.check,undefined);
 assert.equal(wrapper.check,a.check);
 function toReturn(){
   const r=Flow.move(Flow.start(q));
   assert.equal(r.status,'paused');
   assert.equal(r.current.node,a.id);
   assert.equal(r.current.graph,q.root);
   Flow.move(r,'into');
   assert.equal(r.current.graph,child.id);
   return Flow.move(r);
 }
 const old=toReturn();
 assert.equal(old.quality,'passed');
 assert.equal(old.result.value,53);
 const b=M.insert(q,child,a.id,'agent');
 q.skills[q.agents[b.agent].skill].outputs.value='value + 10';
 const wrong=toReturn();
 assert.equal(wrong.status,'paused');
 assert.equal(wrong.events.at(-1).check,false);
 assert.equal(wrong.events.at(-1).outputs.value,63);
 Flow.move(wrong);
 assert.equal(wrong.status,'completed');
 assert.equal(wrong.quality,'failed');
 assert.equal(wrong.result.value,63);
 const ret=child.nodes.find(n=>n.kind==='result');
 assert.equal(ret.inputs.value,b.id+'.value');
 ret.inputs.value=first.id+'.value';
 const fixed=toReturn();
 assert.equal(fixed.result.value,53);
 assert.equal(fixed.quality,'passed');
 assert.equal(fixed.events.find(e=>e.graph===child.id&&e.node===b.id).outputs.value,63);
 assert.equal(M.site(wrong.project.graphs[child.id],ret.id).inputs.value,b.id+'.value');
 assert.equal(wrong.result.value,63);
 assert.equal(M.site(old.project.graphs[child.id],b.id),undefined);
});

test('A local Round selector remains scoped to the original call site after conversion',()=>{
 const p=M.sample(),second=M.site(p.graphs.cycle,'second');
 Object.assign(second,{bp:true,bpRound:2,check:'remaining === 3',checkRound:2});
 const q=Edit.convert(p,'cycle',second.id);
 const r=Flow.move(Flow.start(q));
 assert.deepEqual(r.current.rounds,[2]);
 assert.equal(r.current.graph,'cycle');
 assert.equal(r.current.inputs.remaining,5);
 Flow.move(r);
 assert.equal(r.status,'completed');
 assert.equal(r.quality,'passed');
 const returns=r.events.filter(e=>e.graph==='cycle'&&e.node==='second'&&e.outputs?.remaining!=null);
 assert.deepEqual(returns.map(e=>e.outputs.remaining),[7,3,0]);
 assert.deepEqual(returns.filter(e=>e.check===true).map(e=>e.rounds),[[2]]);
});

