/* Exercise the same engine with small user-built graphs and no fixture handlers. */
'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
require('../app/expr.js');
const F=require('../app/flow.js');
const at=(p,g,n)=>p.graphs[g].nodes.find(a=>a.id===n);
const step=(id,kind,extra,inputs={},dest)=>({id,name:id,x:0,y:0,kind,inputs,routes:typeof dest==='string'?{next:dest}:dest||{},...extra});
const graph=(id,...nodes)=>({id,name:id,nodes});
const entry=(values,next)=>step('start','input',{values},{},next);
const end=(inputs,id='end')=>step(id,'result',{},inputs);
function sample(){
 return {
  format:'graph-lab/1',root:'main',title:'Work',
  graphs:{
   main:graph('main',entry({x:1,k:3},'call'),step('call','agent',{agent:'shared'},{x:'start.x',k:'start.k'},'end'),end({total:'call.n'})),
   inc:graph('inc',entry({x:0,k:999},'add'),step('add','agent',{agent:'adder'},{amount:'start.x',by:'start.k'},'end'),end({n:'add.value'}))
  },
  agents:{shared:{id:'shared',name:'Change',graph:'inc'},adder:{id:'adder',name:'Add',skill:'fn',role:'Math'}},
  skills:{fn:{id:'fn',name:'Add two',params:['amount','by'],outputs:{value:'amount + by'}}}
 };
}
function loop(){
 const p=sample(),n=at(p,'main','call');
 delete n.agent;
 Object.assign(n,{kind:'loop',graph:'inc',limit:3,carry:{x:'n'},test:'n >= 10'});
 return p;
}
const run=p=>F.move(F.start(p));
const gone=r=>[r.status,r.current?.node,r.current?.depth];
test('Pin a new run with no mutable aliases to the authoring graph',()=>{
 const p=sample(),r=F.start(p);p.skills.fn.outputs.value='amount * by';p.graphs.main.name='Changed';
 assert.deepEqual(gone(r),['ready','start',0]);
 F.move(r);assert.deepEqual(r.result,{total:4});assert.deepEqual(run(p).result,{total:3});
 assert.equal(r.quality,'passed');
 assert.throws(()=>{r.project.agents.adder.skill='other'});
 assert.throws(()=>{r.events[0].outputs.x=0});
 assert.throws(()=>{r.result.total=0});
 assert.throws(()=>F.move(structuredClone(r)));
 const n=r.events.length;F.move(r);assert.equal(r.events.length,n);
});
test('Step over completes a single composite, into enters a child and out returns before publishing',()=>{
 const a=F.start(sample()),b=F.start(sample());
 F.move(a,'into');F.move(a,'over');
 assert.deepEqual(gone(a),['paused','end',0]);
 assert.equal(a.events.at(-1).phase,'return');
 F.move(b,'into');F.move(b,'into');
 assert.deepEqual(gone(b),['paused','start',1]);
 assert.equal(b.events.at(-1).phase,'enter');
 F.move(b,'out');
 assert.deepEqual(gone(b),['paused','call',0]);assert.equal(b.current.resuming,true);
 assert.ok(!b.events.some(e=>e.phase==='return'));
 F.move(b,'over');assert.deepEqual(b.events,a.events);
 F.move(b);assert.deepEqual(b.result,{total:4});
});
test('Break inside step over, resume once, and require an explicit approval',()=>{
 const p=sample(),g=p.graphs.inc;
 at(p,'inc','add').routes.next='confirm';
 g.nodes.push(step('confirm','approval',{bp:true},{amount:'add.value'},{yes:'end',no:'alternative'}),end({n:'start.x'},'alternative'));
 const r=F.start(p);F.move(r,'into');F.move(r,'over');
 assert.deepEqual(gone(r),['paused','confirm',1]);
 F.move(r);assert.equal(r.status,'waiting');
 const n=r.events.length;F.move(r);assert.equal(r.events.length,n);
 F.move(r,'run',false);assert.deepEqual(r.result,{total:1});
 assert.equal(r.events.filter(e=>e.phase==='before').length,1);
 assert.equal(r.events.find(e=>e.node==='confirm'&&e.phase==='done').route,'no');
 assert.ok(!r.events.some(e=>e.graph==='inc'&&e.node==='end'));
});
test('An assertion on a terminal Result may fail after committing the original result',()=>{
 const p=sample();at(p,'main','end').check='total === 3';
 const r=run(p);assert.equal(r.status,'paused');assert.equal(r.quality,'failed');
 assert.equal(r.events.at(-1).check,false);assert.equal(r.events.at(-1).outputs.total,4);
 const n=r.events.length;F.move(r);assert.equal(r.events.length,n);
 assert.deepEqual(r.result,{total:4});assert.equal(r.status,'completed');assert.equal(r.quality,'failed');
});
test('The paused Round filter does not move or replace prior attempts',()=>{
 const p=loop(),n=at(p,'inc','add');
 Object.assign(n,{bp:true,bpRound:2,check:'value > 99',checkRound:3});
 const r=run(p);assert.equal(r.status,'paused');assert.deepEqual(r.current.rounds,[2]);
 assert.equal(r.events.at(-1).phase,'before');assert.equal(r.current.inputs.amount,4);
 F.move(r);assert.equal(r.status,'paused');assert.deepEqual(r.current.rounds,[3]);
 assert.equal(r.events.at(-1).outputs.value,10);
 F.move(r);assert.deepEqual(r.result,{total:10});assert.equal(r.quality,'failed');
 assert.deepEqual(r.events.filter(e=>e.node==='add'&&e.phase==='done').map(e=>e.check),[null,null,false]);
});
test('Every emitted data binding references a prior exact output including Loop feedback',()=>{
 const r=run(loop()),bySeq=seq=>r.events[seq-1];
 assert.deepEqual(r.result,{total:10});
 for(const e of r.events){
  for(const [k,b] of Object.entries(e.bindings)){
   assert(b.seq<e.seq);assert.equal(e.sources[k],b.seq);assert.deepEqual(bySeq(b.seq).outputs[b.port],e.inputs[k]);
  }
  for(const [k,b] of Object.entries(e.origins)){
   assert(b.seq<e.seq);assert.deepEqual(bySeq(b.seq).outputs[b.port],e.outputs[k]);
  }
 }
 const starts=r.events.filter(e=>e.depth===1&&e.node==='start');
 assert.deepEqual(starts.map(e=>e.inputs.x),[1,4,7]);
 assert.deepEqual(starts.map(e=>e.sources.k),[1,1,1]);
 assert.equal(new Set(starts.map(e=>e.path)).size,3);
 assert.equal(r.events.filter(e=>e.phase==='repeat').length,2);
});
test('The limit counts actual Rounds and checks the stop condition before declaring exhaustion',()=>{
 for(let n=1;n<=5;n++){
  const p=loop();at(p,'main','call').limit=n;const r=run(p);
  assert.equal(r.status,n<3?'failed':'completed');
  assert.equal(r.events.filter(e=>e.phase==='enter').length,Math.min(n,3));
  if(n<3){
   assert.equal(r.result,null);assert(!r.events.some(e=>e.phase==='return'));
   assert.match(r.reason,/limit/i);
  }
 }
});
test('Data constants, control and execution use distinct paths, including branch rejoin',()=>{
 const p=sample(),g=p.graphs.main;
 at(p,'main','start').routes.next='decide';
 g.nodes.push(step('setting','data',{values:{flag:true}}),step('decide','branch',{test:'ok'},{ok:'setting.flag'},{yes:'call',no:'call'}));
 for(const flag of [true,false]){
  at(p,'main','setting').values.flag=flag;
  const r=run(p),e=r.events.find(e=>e.node==='decide');
  assert.deepEqual(r.result,{total:4});assert.equal(e.route,flag?'yes':'no');assert.equal(r.events[e.sources.ok-1].node,'setting');
 }
 at(p,'main','decide').routes.no='end';assert(F.issues(p).some(e=>e.node==='end'&&/unavailable/.test(e.message)));
});
test('Only the permitted envelope enters an Agent and no partial outputs leak on failure',()=>{
 const p=sample();at(p,'main','start').values.privateText='private';
 p.skills.fn.outputs.second='1 / (by - 3)';at(p,'inc','add').retries=2;
 const r=run(p);assert.equal(r.status,'failed');
 const tries=r.events.filter(e=>e.node==='add');
 assert.deepEqual(tries.map(e=>e.phase),['retry','retry','error']);
 assert.deepEqual(tries.map(e=>e.attempt),[1,2,3]);
 for(const e of tries){
  assert.deepEqual(e.inputs,{amount:1,by:3});assert.deepEqual(e.outputs,{});
  assert.deepEqual(e.bindings,tries[0].bindings);assert(!JSON.stringify(e).includes('private'));
 }
});
test('Non-Boolean checks, branch and loop predicates cannot release the wrong path',()=>{
 let p=sample();at(p,'main','call').check='n';
 let r=run(p);assert.equal(r.quality,'failed');assert.equal(r.status,'paused');assert.match(r.reason,/Boolean/);
 p=loop();at(p,'main','call').test='n';r=run(p);assert.equal(r.status,'failed');assert.equal(r.result,null);
 p=sample();const n=at(p,'main','call');Object.assign(n,{kind:'branch',test:'x',routes:{yes:'end',no:'end'}});delete n.agent;
 at(p,'main','end').inputs.total='call.decision';
 r=run(p);assert.equal(r.status,'failed');assert.equal(r.result,null);
});
test('Reject malformed wiring, cycles and malformed imported definitions before dispatch',()=>{
 const edits=[
  p=>p.format='7',p=>delete p.agents,p=>delete p.skills.fn,p=>p.root='other',p=>p.skills.fn.params=['bad port'],
  p=>p.graphs.inc.nodes.push('oops'),p=>at(p,'main','call').inputs.x='call.n',
  p=>at(p,'main','call').agent='toString',p=>at(p,'inc','add').agent='shared',
  p=>at(p,'main','call').inputs.extra='start.k',p=>at(p,'main','start').routes.next='end',
  p=>at(p,'main','end').routes.next='call',p=>p.graphs.inc.nodes.push(end({n:'start.x'},'unreachable')),
  p=>at(p,'main','start').values.k=NaN,p=>at(p,'main','call').retries=1,
  p=>p.agents.shared.skill='fn',p=>at(p,'main','call').bpRound=-1,p=>p.skills.fn.outputs.value='amount + forbidden'
 ];
 for(const edit of edits){
  const p=sample();edit(p);assert(F.issues(p).length,edit.toString());assert.throws(()=>F.start(p));
 }
 for(const p of [false,[],null,{format:'graph-lab/1',graphs:null}])assert(F.issues(p).length>0);
});
test('Parallel arms use isolated frames, return named records, and block the join on failure',()=>{
 const p=sample(),n=at(p,'main','call');
 delete n.agent;Object.assign(n,{kind:'parallel',arms:{left:'inc',right:'inc'}});
 const e=at(p,'main','end');e.inputs={l:'call.left',r:'call.right'};
 let r=run(p);assert.deepEqual(r.result,{l:{n:4},r:{n:4}});
 const join=r.events.find(e=>e.phase==='return');
 assert.notEqual(join.arms.left,join.arms.right);
 assert.equal(join.armBindings.left.n.port,'n');
 assert.equal(r.events[join.arms.left-1].path,'main/call[left]:inc');
 assert.equal(r.events[join.arms.right-1].path,'main/call[right]:inc');
 p.graphs.right=structuredClone(p.graphs.inc);p.graphs.right.id='right';n.arms.right='right';
 p.skills.zero={id:'zero',name:'Zero',params:['amount','by'],outputs:{value:'amount / 0'}};
 p.agents.stop={id:'stop',name:'Stop',skill:'zero'};
 at(p,'right','add').agent='stop';r=run(p);
 assert.equal(r.status,'failed');assert(!r.events.some(e=>e.phase==='return'));assert.equal(r.result,null);
});

test('Landing on a breakpoint by stepping does not pause twice at the same location',()=>{
 const p=sample();at(p,'main','call').bp=true;
 for(const mode of ['into','over']){
  const r=F.start(p);F.move(r,mode);
  assert.equal(r.status,'paused');assert.equal(r.events.at(-1).phase,'before');
  const past=r.events;assert.throws(()=>r.events.pop());assert.throws(()=>{r.project=sample()});
  F.move(r);assert.equal(r.status,'completed');assert.equal(past.length,2);
  assert.equal(r.events.filter(e=>e.phase==='before').length,1);
 }
});
test('A singleton array cannot substitute for an Agent ID, even if coercion could find the Agent',()=>{
 const p=sample();at(p,'main','call').agent=['shared'];assert.throws(()=>F.start(p));
});
test('Step over a failing leaf completes retries without manufacturing an extra Round',()=>{
 const p=sample();p.skills.fn.outputs.value='amount / 0';at(p,'inc','add').retries=2;
 const r=F.start(p);
 F.move(r,'into');F.move(r,'into');F.move(r,'into');
 assert.equal(r.current.node,'add');F.move(r,'over');assert.equal(r.status,'failed');
 assert.deepEqual(r.events.slice(-3).map(e=>e.phase),['retry','retry','error']);
});
test('Static availability agrees with enumerated execution paths, independent of node order',()=>{
 let seed=28120;
 const randint=max=>{seed=(seed*1664525+1013904223)>>>0;return seed%max};
 for(let trial=0;trial<100;trial++){
  const p=sample(),g=p.graphs.main,arm=i=>'a'+i;
  const k=3+randint(7);
  const chain=Array.from({length:k},(_,i)=>step(arm(i),'approval',{}, {},
    {yes:i===k-1?'end':arm(i+1),no:arm(i+1+randint(k-i))}));
  for(const n of chain)if(n.routes.no===arm(k))n.routes.no='end';
  // A reference path oracle retains actual control predecessors, without a dominator tree.
  const views={},expected=[];
  function visit(node,prior){
   if(node==='end')return;
   (views[node]??=[]).push(prior);
   for(const to of new Set(Object.values(chain[Number(node.slice(1))].routes)))visit(to,[...prior,node]);
  }
  visit(arm(0),[]);
  for(let i=1;i<k;i++){
   const ref=arm(randint(i));
   chain[i].inputs.v=ref+'.approved';
   if(!views[arm(i)].every(path=>path.includes(ref)))expected.push(arm(i));
  }
  g.nodes=[end({done:'a0.approved'}),...chain.reverse(),entry({},arm(0))];
  const problems=F.issues(p);
  assert(problems.every(e=>/unavailable/.test(e.message)));
  assert.deepEqual(problems.map(e=>e.node).sort(),expected.sort());
 }
});
