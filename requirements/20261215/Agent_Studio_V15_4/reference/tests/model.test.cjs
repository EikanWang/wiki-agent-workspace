'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
require('../app/expr.js');
const Flow=require('../app/flow.js'),M=require('../app/model.js');
const run=p=>Flow.move(Flow.start(JSON.parse(JSON.stringify(p))));
const root=p=>p.graphs[p.root];
const output=g=>M.site(g,'output');
test('Build a counter loop from a blank project, change its body and follow feedback',()=>{
 const p=M.empty(),g=root(p),l=M.insert(p,g,'entry','loop');
 const h=p.graphs[l.graph],a=M.insert(p,h,'entry','agent');
 p.skills[p.agents[a.agent].skill].outputs.value='value + 3';
 l.test='value >= 10';l.limit=3;
 const r=run(p);
 assert.deepEqual(r.result,{value:10});
 assert.deepEqual(r.events.filter(e=>e.graph===h.id&&e.node===a.id).map(e=>e.inputs.value),[1,4,7]);
 assert.equal(output(g).inputs.value,l.id+'.value');
});
test('Insert a Data node and rewire one result independently of the entry input',()=>{
 const p=M.empty(),g=root(p),d=M.insert(p,g,'entry','data');
 d.values={note:'hello',items:[1,'x']};
 const a=M.insert(p,g,d.id,'agent');
 p.skills[p.agents[a.agent].skill].outputs={caption:'upper(note)',length:'len(items)'};
 output(g).inputs={title:a.id+'.caption',count:a.id+'.length',previous:'entry.value'};
 assert.deepEqual(run(p).result,{title:'HELLO',count:2,previous:1});
 M.remove(g,d);assert.equal(a.inputs.note,'');assert.throws(()=>run(p));
});
test('Pick existing Skills and Agents and reuse workflow definitions',()=>{
 const p=M.empty(),g=root(p);
 const s=M.newSkill(p,'Increment',['value']);p.skills[s].outputs.value='value + 1';
 const n=M.insert(p,g,'entry','skill',s),m=M.insert(p,g,n.id,'agent',n.agent);
 const w=M.insert(p,g,m.id,'workflow'),child=p.graphs[p.agents[w.agent].graph];
 M.insert(p,child,'entry','agent',n.agent);
 M.insert(p,g,w.id,'agent',w.agent);
 assert.deepEqual(run(p).result,{value:5});
 p.skills[s].outputs.value='value + 2';
 assert.deepEqual(run(p).result,{value:9});
});
test('Add a separate Result, then explicitly connect the alternate control path',()=>{
 const p=M.empty(),g=root(p),b=M.insert(p,g,'entry','branch');
 b.test='value > 0';
 const r=M.insert(p,g,b.id,'result');assert(Flow.issues(p).some(i=>i.node===r.id));
 assert(!g.nodes.some(n=>n!==r&&n.x===r.x&&Math.abs(n.y-r.y)<130));
 b.routes.no=r.id;r.inputs.value=b.id+'.decision';
 assert.deepEqual(run(p).result,{value:1});M.site(g,'entry').values.value=-1;
 assert.deepEqual(run(p).result,{value:false});
});
test('An inserted arm does not capture shared output wires on the opposite branch',()=>{
 const p=M.empty(),g=root(p),b=M.insert(p,g,'entry','branch');
 output(g).inputs.value=b.id+'.decision';
 const a=M.insert(p,g,b.id,'agent',null,'no');
 assert.equal(b.routes.no,a.id);assert.equal(b.routes.yes,'output');
 assert.equal(output(g).inputs.value,b.id+'.decision');
 assert.deepEqual(run(p).result,{value:true});
 b.test='false';assert.deepEqual(run(p).result,{value:false});
});
test('Parallel arms share an input signature but have independent definitions and state',()=>{
 const p=M.empty(),g=root(p);M.site(g,'entry').values={config:{n:2},flag:null};
 const k=M.insert(p,g,'entry','parallel');
 const left=p.graphs[k.arms.left],right=p.graphs[k.arms.right];
 M.site(left,'entry').values.config.n=123;
 assert.equal(M.site(right,'entry').values.config.n,2);assert.equal(M.site(right,'entry').values.flag,null);
 assert.equal(M.site(g,'entry').values.config.n,2);
 for(const [graph,inc] of [[left,1],[right,4]]){
  const a=M.insert(p,graph,'entry','agent');
  p.skills[p.agents[a.agent].skill].outputs.config='config.n + '+inc;
 }
 output(g).inputs={l:k.id+'.left',r:k.id+'.right'};
 assert.deepEqual(run(p).result,{l:{config:3,flag:null},r:{config:6,flag:null}});
});
test('Review an approval and send the chosen response down an output wire',()=>{
 const p=M.empty(),g=root(p),a=M.insert(p,g,'entry','approval');
 output(g).inputs.decision=a.id+'.approved';
 for(const yes of [false,true]){
  const r=run(p);assert.equal(r.status,'waiting');Flow.move(r,'run',yes);
  assert.deepEqual(r.result,{value:1,decision:yes});
 }
});
test('Explicit matches win over positional mapping and missing bindings stay empty',()=>{
 const p=M.empty(),g=root(p);M.site(g,'entry').values={a:1,b:2};
 const k=M.newSkill(p,'Test',['b','toString','valueOf']),a=M.insert(p,g,'entry','skill',k);
 assert.deepEqual(a.inputs,{b:'entry.b',toString:'entry.a',valueOf:''});
 assert(!Flow.issues(p).some(i=>i.message.includes('JSON values')));
 assert.throws(()=>run(p));output(g).inputs={v:a.id+'.valueOf'};
 delete a.inputs.valueOf;M.remove(g,a);assert.equal(output(g).inputs.v,'');
 assert.throws(()=>M.insert(p,g,'entry','skill','toString'));
 assert.throws(()=>M.insert(p,g,'entry','agent','hasOwnProperty'));
});
test('Removing a one-to-one Agent reconnects unaffected control and data',()=>{
 const p=M.empty(),g=root(p),a=M.insert(p,g,'entry','agent');
 assert.deepEqual(run(p).result,{value:1});M.remove(g,a);
 assert.equal(M.site(g,'entry').routes.next,'output');assert.equal(output(g).inputs.value,'entry.value');
 assert.deepEqual(run(p).result,{value:1});
 assert.throws(()=>M.remove(g,output(g)));assert.throws(()=>M.remove(g,M.site(g,'entry')));
});
test('Default sample and empty projects run through exactly the same runtime',()=>{
 const r=run(M.sample());assert.equal(r.status,'completed');assert.equal(r.result.text,'Items left · 0');
 assert.deepEqual(run(M.empty()).result,{value:1});
});

test('Four stepping modes preserve the complete event stream across 320 generated graphs',()=>{
 let executions=0;
 for(let size=1;size<=4;size++)for(let rounds=1;rounds<=5;rounds++)for(let flags=0;flags<16;flags++){
  const p=M.empty(),g=root(p),loop=M.insert(p,g,'entry','loop'),h=p.graphs[loop.graph];
  let site='entry';
  for(let k=0;k<size;k++){
   const a=M.insert(p,h,site,'agent');
   p.skills[p.agents[a.agent].skill].outputs.value='value + 1';site=a.id;
   if(k===0&&(flags&1)){a.bp=true;a.bpRound=rounds}
   if(k===size-1&&(flags&2)){a.check='value < 0';a.checkRound=rounds}
  }
  if(flags&4)M.insert(p,h,site,'approval');
  if(flags&8)M.insert(p,g,'entry','parallel');
  loop.limit=rounds;loop.test='value >= '+(size*rounds+1);
  let expected;
  for(const mode of ['run','into','out','over']){
   const r=Flow.start(p);
   for(let i=0;i<155&&!['completed','failed'].includes(r.status);i++)Flow.move(r,mode,r.status==='waiting'?true:undefined);
   assert.equal(r.status,'completed');
   assert.deepEqual(r.result,{value:1+rounds*size});
   assert.equal(r.quality,(flags&2)?'failed':'passed');
   if(!expected)expected=r.events;else assert.deepEqual(r.events,expected);
   executions++;
  }
 }
 assert.equal(executions,1280);
});
