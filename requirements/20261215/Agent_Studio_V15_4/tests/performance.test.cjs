'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
require('../reference/app/expr.js');
const F=require('../reference/app/flow.js');
const M=require('../reference/app/model.js');
const E=require('../reference/app/edit.js');
const project=require('../examples/performance.json');
function fresh(){
 const p=structuredClone(project);
 const root=M.site(p.graphs.main,'entry').values;
 const data=M.site(p.graphs.trial,'catalog').values;
 return {p,...root,...data,loop:M.site(p.graphs.main,'optimize'),rank:M.site(p.graphs.trial,'rank')};
}
const play=p=>F.move(F.start(p));
const at=(r,id)=>r.events.filter(e=>e.node===id && e.phase==='done');
const values=(r,id,name)=>at(r,id).map(e=>e.outputs[name]);

test('Performance | A new profile after promotion changes the bottleneck and follows the previous receipt',()=>{
 const {p}=fresh();
 assert.deepEqual(F.issues(p),[]);
 const r=play(p);
 assert.equal(r.status,'completed');
 assert.equal(r.quality,'passed');
 assert.deepEqual(r.result,{reason:'target_met',state:{base:'B2',us:69,guard:200,tried:[],trials:2}});
 assert.deepEqual(values(r,'rank','plan'),['memory','compute']);
 assert.deepEqual(values(r,'advance','state').map(s=>s.us),[76,69]);
 assert.deepEqual(values(r,'gate','verdict'),['accepted','accepted']);
 assert.deepEqual(at(r,'profile').map(e=>[e.inputs.state.base,e.outputs.memory,e.outputs.compute]),[['B0',25,12],['B1',3,11]]);
 const entries=at(r,'entry'),receipts=at(r,'result');
 assert.equal(entries.length,3);
 assert.deepEqual(entries[2].bindings.state,{seq:receipts[0].seq,port:'state'});
 assert.equal(entries[2].bindings.policy.seq,entries[0].seq);
});

test('Performance | Change only a score or the ranking edge. The computed route changes',()=>{
 for(const tied of [false,true]){
  const {p,scores}=fresh();
  scores.B0.compute=tied?25:31;
  const r=play(p);
  assert.deepEqual(values(r,'rank','plan'),['compute','memory']);
  assert.equal(r.result.state.us,68);
 }
 const {p,rank}=fresh();
 rank.inputs.memory='profile.compute';
 const changed=play(p);
 assert.deepEqual(values(changed,'rank','plan'),['compute','compute','no_candidate']);
 assert.equal(changed.result.state.us,88);
});

test('Performance | Reject incorrect, excessive guard loss or low gain. Retain B0 and try the alternative',()=>{
 for(const [change,expected] of [[{correct:false},'incorrect'],[{guard:205},'guard_regression'],[{us:98},'insufficient_gain']]){
  const {p,observations}=fresh();
  Object.assign(observations.B0.memory,change);
  const r=play(p);
  assert.deepEqual(values(r,'gate','verdict'),[expected,'accepted','accepted']);
  assert.deepEqual(values(r,'rank','plan'),['memory','compute','memory']);
  assert.deepEqual(at(r,'profile')[1].inputs.state,{base:'B0',guard:200,us:100,trials:1,tried:['memory']});
  assert.equal(at(r,'profile')[1].outputs.memory,0);
  assert.equal(r.result.state.us,68);
  assert.equal(r.result.state.trials,3);
 }
});

test('Performance | Exact minimum gain and maximum regression pass, target and trials are separate',()=>{
 const {p,observations,policy}=fresh();
 Object.assign(observations.B0.memory,{us:97,guard:204});
 policy.budget=1;
 const r=play(p);
 assert.equal(r.result.reason,'experiment_budget_exhausted');
 assert.deepEqual(r.result.state,{base:'B1',us:97,guard:204,tried:[],trials:1});
 policy.goal=97;
 assert.equal(play(p).result.reason,'target_met');
});

test('Performance | Invalid identity or nonpositive metric stops with no promotion',()=>{
 for(const tweak of [{base:'stale'},{head:'B0'},{plan:'compute'},{us:0},{guard:-1},{correct:1}]){
  const {p,observations}=fresh();
  Object.assign(observations.B0.memory,tweak);
  const r=play(p);
  assert.equal(r.result.reason,'invalid_measurement');
  assert.equal(r.result.state.base,'B0');
  assert.equal(r.result.state.us,100);
 }
 const {p,observations}=fresh();
 delete observations.B0.memory;
 const r=play(p);
 assert.equal(r.status,'failed');
 assert.equal(r.result,null);
 assert.equal(at(r,'advance').length,0);
});

test('Performance | No trial at entry, no candidate after rejection and no silent success on exhaustion',()=>{
 for(const [opts,reason] of [[{goal:100},'target_met'],[{budget:0},'experiment_budget_exhausted'],[{minGain:26},'no_candidate'],[{goal:0},'invalid_inputs']]){
  const {p,policy}=fresh();
  Object.assign(policy,opts);
  const r=play(p);
  assert.equal(r.result.reason,reason);
  assert.equal(r.result.state.trials,0);
  assert.equal(at(r,'measure').length,0);
  assert.equal(at(r,'eligible')[0].route,'no');
 }
 const x=fresh();
 x.observations.B0.memory.correct=false;
 x.observations.B0.compute.correct=false;
 const rejected=play(x.p);
 assert.equal(rejected.result.reason,'no_candidate');
 assert.equal(rejected.result.state.trials,2);
 assert.equal(rejected.result.state.base,'B0');
 assert.equal(at(rejected,'profile').length,3);
 const y=fresh();
 y.policy.goal=66;
 const short=play(y.p);
 assert.equal(short.result.reason,'coverage_missing');
 assert.equal(short.result.state.us,69);
 y.loop.limit=1;
 const capped=play(y.p);
 assert.equal(capped.status,'failed');
 assert.match(capped.reason,/Loop limit/);
 assert.equal(capped.result,null);
 assert.equal(at(capped,'result')[0].outputs.state.us,76);
});

test('Performance | Stop only on Round 2, inspect inputs, fail a check and finish with the same result',()=>{
 const {p,rank}=fresh();
 Object.assign(rank,{bp:true,bpRound:2,check:'plan === "memory"',checkRound:2});
 const r=play(p);
 assert.equal(r.status,'paused');
 assert.equal(r.current.node,'rank');
 assert.deepEqual(r.current.rounds,[2]);
 assert.equal(r.current.inputs.state.us,76);
 F.move(r);
 assert.equal(r.status,'paused');
 assert.equal(r.events.at(-1).check,false);
 assert.equal(r.events.at(-1).outputs.plan,'compute');
 F.move(r);
 assert.equal(r.result.state.us,69);
 assert.equal(r.quality,'failed');
 assert.equal(at(r,'rank').length,2);
});

test('Performance | A replacement measurement leaf sees only selected parameters and affects the real gate',()=>{
 const {p}=fresh();
 const s=p.skills.measureSkill;
 s.mode='handoff';s.instructions='Return a sample for this base and plan.';s.params=['state','plan'];
 delete M.site(p.graphs.trial,'measure').inputs.observations;
 const r=play(p);
 assert.equal(r.status,'waiting');
 assert.deepEqual(Object.keys(r.request.inputs),['state','plan']);
 const {state,plan}=r.request.inputs;
 assert.equal(state.base,'B0');assert.equal(plan,'memory');
 const sample={base:state.base,head:'Handoff1',plan,us:67,guard:200,correct:true};
 F.move(r,'run',{id:r.request.id,outputs:{sample}});
 assert.equal(r.status,'completed');
 assert.equal(r.result.state.us,67);
 assert.equal(r.result.state.trials,1);
 assert.equal(r.result.reason,'target_met');
});

test('Performance | Rebuild via the blank editor model with fresh IDs and the documented insertion order',()=>{
 // This verifies model operations, not browser interaction.
 let p=M.empty('Independent project');
 p=E.rename(p,p.root,'entry','value','state');
 const root=p.graphs[p.root],source=project.graphs.trial;
 M.site(root,'entry').values=structuredClone(M.site(project.graphs.main,'entry').values);
 const loop=M.insert(p,root,'entry','loop'),g=p.graphs[loop.graph];
 const map={entry:'entry',result:'output'};
 const data=M.insert(p,g,map.entry,'data');
 map.catalog=data.id;
 data.values=structuredClone(M.site(source,'catalog').values);
 const bind=n=>Object.fromEntries(Object.entries(n.inputs).map(([key,ref])=>{
  const [producer,field]=ref.split('.');
  return [key,map[producer]+'.'+field];
 }));
 function add(name,previous){
  const template=M.site(source,name);
  const n=M.insert(p,g,map[previous],template.kind);
  map[name]=n.id;
  if(template.kind==='agent'){
   const s=p.skills[p.agents[n.agent].skill],spec=project.skills[project.agents[template.agent].skill];
   s.params=structuredClone(spec.params);
   s.outputs=structuredClone(spec.outputs);
  }else n.test=template.test;
  n.inputs=bind(template);
 }
 add('profile','entry');add('rank','profile');add('eligible','rank');
 add('measure','eligible');add('gate','measure');add('advance','gate');
 M.site(g,'output').inputs=bind(M.site(source,'result'));
 const idle=M.insert(p,g,map.eligible,'result');
 M.site(g,map.eligible).routes.no=idle.id;
 idle.inputs=bind(M.site(source,'idle'));
 loop.carry={state:'state'};loop.limit=6;loop.test='reason !== "repeat"';
 M.site(root,'output').inputs={state:loop.id+'.state',reason:loop.id+'.reason'};
 assert.deepEqual(F.issues(p),[]);
 assert.deepEqual(play(p).result,play(project).result);
});
