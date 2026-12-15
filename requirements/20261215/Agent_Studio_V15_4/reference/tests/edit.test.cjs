'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
require('../app/expr.js');
const Flow = require('../app/flow.js');
const Edit = require('../app/edit.js');

function fixture() {
  const call = (id, next, a, b) => ({
    id, name: 'Transform', kind:'agent', agent:'add', inputs:{a,b}, routes:{next},
    retries:2, extensions:{precision:4, note:'opaque local metadata'}
  });
  return {
    format:'graph-lab/1', title:'Operations', root:'main',
    graphs:{main:{id:'main', name:'Demo', nodes:[
      {id:'start', kind:'input', values:{seed:2,step:3}, routes:{next:'input'}},
      {id:'adjust', kind:'data', values:{step:5}},
      {...call('input','result','start.seed','start.step'), x:321,y:345},
      call('result','last','input.value','adjust.step'),
      call('last','end','result.value','input.value'),
      {id:'end', kind:'result',inputs:{answer:'last.value',middle:'result.value',first:'input.value'}}
    ]}},
    agents:{add:{id:'add',name:'Add',role:'Calculate',skill:'pair',settings:{prompt:'Combine a and b',marker:3}}},
    skills:{pair:{id:'pair',name:'Sum',params:['a','b'],outputs:{value:'a+b',internal:'a-b'}}}
  };
}
const node=(p,id,g=p.root)=>p.graphs[g].nodes.find(n=>n.id===id);
const child=(p,id)=>p.graphs[p.agents[node(p,id).agent].graph];
function valid(p) {
  assert.deepEqual(Flow.issues(p),[]);
  assert.deepEqual(p, JSON.parse(JSON.stringify(p)));
  return p;
}

test('Convert rewires one call, preserves leaf configuration, keeps the public ports and control edge',()=>{
  const p=fixture(); const site=node(p,'input');
  site.bp=true;site.check='value > 0';
  const before=structuredClone(p);
  const q=valid(Edit.convert(p,'main','input'));
  assert.deepEqual(p,before);
  assert.deepEqual(node(q,'result'),node(p,'result'));
  assert.deepEqual(q.agents.add,p.agents.add);
  assert.deepEqual(q.skills,p.skills);
  const wrapper=node(q,'input'),g=child(q,'input');
  const [boundary,work,returned]=g.nodes;
  assert.equal(wrapper.bp,true); assert.equal(wrapper.check,site.check);
  assert(!Object.hasOwn(wrapper,'retries'));
  assert.equal(wrapper.x,321);assert.equal(wrapper.y,345);
  assert.deepEqual(wrapper.inputs,site.inputs);
  assert.deepEqual(wrapper.routes,{next:'result'});
  assert.deepEqual(Object.keys(boundary.values),['a','b']);
  assert.equal(boundary.routes.next,'input');
  assert.equal(work.agent,'add');assert.equal(work.retries,2);
  assert(!work.bp);assert(!work.check);
  assert.deepEqual(work.extensions,site.extensions);
  assert.deepEqual(work.inputs,{a:boundary.id+'.a',b:boundary.id+'.b'});
  assert.equal(work.routes.next,returned.id);
  assert.deepEqual(returned.inputs,{value:'input.value',internal:'input.internal'});
  assert.deepEqual(Flow.outputs(q,q.graphs.main,wrapper),['value','internal']);
  work.extensions.precision=44;assert.deepEqual(p,before);
  assert.throws(()=>Edit.convert(q,'main','input'),/Workflow Agent/);
});

test('A call with aliased inputs keeps independent public names and can be wrapped repeatedly',()=>{
  const p=fixture();node(p,'result').inputs.b='input.value';
  const c=valid(Edit.convert(p,'main','result')),g=child(c,'result');
  assert.deepEqual(node(c,'result').inputs,{a:'input.value',b:'input.value'});
  assert.equal(new Set(Object.values(g.nodes[1].inputs)).size,2);
  assert.equal(new Set(g.nodes.map(n=>n.id)).size,3);
  const q=valid(Edit.convert(c,g.id,'result'));
  assert.equal(Object.keys(q.graphs).length,3);
  assert.notEqual(q.agents[child(q,'result').nodes[1].agent].graph,g.id);
  assert.equal(Object.keys(c.graphs).length,2);
});

test('A disconnected draft stays repairable and refuses to run until the caller binds every port',()=>{
  const p=fixture();delete node(p,'input').inputs.b;
  const q=Edit.convert(p,'main','input');
  assert.equal(node(q,'input').inputs.b,'');
  assert(Flow.issues(q).some(i=>i.node==='input'&&i.graph==='main'));
  node(q,'input').inputs.b='start.step';valid(q);
  const invalid=fixture();node(invalid,'input').inputs.unrecognized='start.step';
  assert.throws(()=>Edit.convert(invalid,'main','input'),/signature/);
});

test('Extract uses control ordering, resolves same-name crossings and hides all unconsumed outputs',()=>{
  const p=valid(fixture()),before=structuredClone(p);
  node(p,'input').bp=true;node(p,'result').check='value === 10';
  const q=valid(Edit.extract(p,'main',['result','input'],'Two operations'));
  const wrapper=node(q,'input'),g=child(q,'input');
  assert.equal(wrapper.id,'input');assert.equal(wrapper.name,'Two operations');
  assert.deepEqual(wrapper.inputs,{a:'start.seed',b:'start.step',b2:'adjust.step'});
  assert.deepEqual(wrapper.routes,{next:'last'});
  assert.equal(g.nodes.length,4);
  assert.deepEqual(g.nodes.map(n=>n.kind),['input','agent','agent','result']);
  assert.deepEqual(g.nodes[2].inputs,{a:'input.value',b:g.nodes[0].id+'.b2'});
  assert.equal(g.nodes[1].bp,true);assert.equal(g.nodes[2].check,'value === 10');
  assert.deepEqual(g.nodes[3].inputs,{value:'result.value',value2:'input.value'});
  assert.deepEqual(node(q,'last').inputs,{a:'input.value',b:'input.value2'});
  assert.deepEqual(node(q,'end').inputs,{answer:'last.value',middle:'input.value',first:'input.value2'});
  assert.deepEqual(p.graphs.main.nodes.length,before.graphs.main.nodes.length);
  assert(!node(q,'result'));
});

test('Extraction rejects empty, partial, disconnected and cyclic regions atomically',()=>{
  const p=fixture(),before=structuredClone(p);
  for(const ids of [[],['input','input'],['start'],['adjust'],['end'],['input','last'],['unknown']]){
    assert.throws(()=>Edit.extract(p,'main',ids,'Bad selection'));
    assert.deepEqual(p,before);
  }
  const cycle=fixture();node(cycle,'result').routes.next='input';
  assert.throws(()=>Edit.extract(cycle,'main',['input','result']));
  const unwired=fixture();node(unwired,'result').inputs.b='adjust.unknown';
  assert.throws(()=>Edit.extract(unwired,'main',['input','result']),/Unknown data output/);
});

test('Fork isolates a leaf plus its Skill or a child definition and preserves deeper shared calls',()=>{
  const p=fixture(),q=valid(Edit.fork(p,'main','input'));
  const fork=q.agents[node(q,'input').agent],skill=q.skills[fork.skill];
  fork.settings.marker=4;skill.outputs.value='a*b';
  assert.equal(q.agents.add.settings.marker,3);
  assert.deepEqual(q.agents.add,p.agents.add);
  assert.deepEqual(q.skills.pair,p.skills.pair);
  assert.equal(node(q,'last').agent,'add');
  const w=valid(Edit.convert(p,'main','input'));
  node(w,'result').agent=node(w,'input').agent;delete node(w,'result').retries;
  const next=valid(Edit.fork(w,'main','result'));
  assert.notEqual(child(next,'result').id,child(next,'input').id);
  assert.equal(child(next,'result').nodes[1].agent,'add');
  child(next,'result').nodes[1].extensions.precision=0;
  assert.equal(child(next,'input').nodes[1].extensions.precision,4);
  assert.equal(Object.keys(next.skills).length,1);
});

function loopFixture(){
  const p=Edit.convert(fixture(),'main','input'),gid=child(p,'input').id;
  Object.assign(node(p,'result'),{kind:'loop',graph:gid,carry:{a:'value'},limit:2,test:'value >= 15'});
  delete node(p,'result').agent;delete node(p,'result').retries;
  return valid(p);
}

test('Rename propagates across child callers, feedback keys and data links while expressions stay fixed',()=>{
  const p=loopFixture(),gid=child(p,'input').id,inId=child(p,'input').nodes[0].id;
  const q=valid(Edit.rename(p,gid,inId,'a','seedValue'));
  assert.deepEqual(node(q,'result').carry,{seedValue:'value'});
  assert.equal(node(q,'result').inputs.seedValue,'input.value');
  assert.equal(node(q,'input').inputs.seedValue,'start.seed');
  assert.equal(child(q,'input').nodes[1].inputs.a,inId+'.seedValue');
  assert.deepEqual(p.skills,q.skills);
  const r=valid(Edit.rename(q,'main','adjust','step','amount'));
  assert.equal(node(r,'result').inputs.b,'adjust.amount');
  assert.equal(node(r,'input').inputs.b,'start.step');
  const s=valid(Edit.fork(r,'main','result'));
  assert.notEqual(node(s,'result').graph,gid);
  assert.equal(child(s,'input').id,gid);
});

test('Rename prevents an assertion or unrelated caller mapping from silently changing meaning',()=>{
  const p=fixture();node(p,'start').check='seed > 0';
  const stable=structuredClone(p);
  for(const name of ['step','__proto__','bad.key','constructor','newSeed']){
    assert.throws(()=>Edit.rename(p,'main','start','seed',name));
    assert.deepEqual(stable,p);
  }
  assert.throws(()=>Edit.fork(p,'main','end'));
  assert.throws(()=>Edit.convert(p,'main','start'));
});

test('Parallel calls sharing an input permit a coordinated rename and reject asymmetric contracts',()=>{
  const p=Edit.convert(fixture(),'main','input'),g=child(p,'input');
  const c=node(p,'input');
  Object.assign(c,{kind:'parallel',arms:{left:g.id,right:g.id}});delete c.agent;
  node(p,'result').inputs.a='start.seed';node(p,'last').inputs.b='start.step';
  node(p,'end').inputs.first='input.left';
  const q=valid(Edit.rename(p,g.id,g.nodes[0].id,'a','alias'));
  assert.deepEqual(node(q,'input').inputs,{alias:'start.seed',b:'start.step'});
  const r=valid(Edit.extract(q,'main',['input'],'Parallel wrapper'));
  assert.deepEqual(child(r,'input').nodes.at(-1).inputs,{left:'input.left'});
  p.graphs.second={...structuredClone(g),id:'second'}; c.arms.right='second';
  assert.throws(()=>Edit.rename(valid(p),g.id,g.nodes[0].id,'a','alias'),/Parallel/);
});

function execute(p){
  const run=Flow.start(valid(p));Flow.move(run);
  assert.equal(run.status,'completed',run.reason);
  return run;
}

test('Every linear extraction and conversion preserves observed results over a changed-input matrix',()=>{
  const ids=['input','result','last'];
  let count=0;
  for(const seed of [-2,0,4,87])for(const delta of [1,2,4]){
    const p=fixture();node(p,'start').values.seed=seed;node(p,'adjust').values.step=delta;
    const original=execute(p),expected=structuredClone(original.result);
    for(let a=0;a<ids.length;a++){
      const converted=Edit.convert(p,'main',ids[a]);
      assert.deepEqual(execute(converted).result,expected);count++;
      for(let b=a;b<ids.length;b++){
        const extracted=Edit.extract(p,'main',ids.slice(a,b+1).reverse(),'Group '+a+'-'+b);
        assert.deepEqual(execute(extracted).result,expected);count++;
      }
    }
    assert.deepEqual(original.result,expected);
  }
  assert.equal(count,108);
});

test('Wrapping a step inside a carried Loop, extracting that Loop and renaming a port preserve repeated outcomes',()=>{
  const p=loopFixture(),gid=child(p,'input').id;
  const original=execute(p);
  const inner=valid(Edit.convert(p,gid,'input'));
  const wrapped=valid(Edit.extract(inner,'main',['result','last'],'Repeat and merge'));
  const renamed=valid(Edit.rename(wrapped,gid,child(wrapped,'input').nodes[0].id,'a','seed'));
  assert.deepEqual(execute(renamed).result,original.result);
  assert.deepEqual(original.result,{answer:20,middle:15,first:5});
  assert.equal(execute(renamed).events.filter(e=>e.phase==='repeat').length,1);
});

test('A converted call has one caller breakpoint and one failed check, with retries confined to the leaf',()=>{
  const p=fixture();node(p,'input').bp=true;node(p,'input').check='value > 10';
  const q=valid(Edit.convert(p,'main','input'));
  const run=Flow.start(q);Flow.move(run);
  assert.equal(run.status,'paused');assert.equal(run.current.graph,'main');
  assert.equal(run.current.node,'input');
  Flow.move(run);assert.equal(run.status,'paused');assert.equal(run.quality,'failed');
  Flow.move(run);assert.equal(run.status,'completed');assert.equal(run.quality,'failed');
  assert.equal(run.events.filter(e=>e.phase==='before').length,1);
  const broken=Edit.fork(q,child(q,'input').id,'input');
  const skill=broken.agents[child(broken,'input').nodes[1].agent].skill;
  broken.skills[skill].outputs.value='a / 0';
  node(broken,'input').bp=false;
  const stopped=Flow.start(broken);Flow.move(stopped);
  assert.equal(stopped.status,'failed');
  const retries=stopped.events.filter(e=>e.phase==='retry');
  assert.equal(retries.length,2);
  assert(retries.every(e=>e.graph===child(broken,'input').id));
  assert.equal(q.skills.pair.outputs.value,'a+b');
});
