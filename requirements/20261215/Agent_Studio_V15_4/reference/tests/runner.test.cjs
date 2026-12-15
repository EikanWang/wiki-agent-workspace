'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const cli=path.resolve(__dirname,'../runner.cjs');
function project(){
  const nodes=[
    {kind:'input',id:'entry',values:{count:4,privateField:'ignored'},inputs:{},routes:{next:'count'}},
    {kind:'agent',id:'count',agent:'counter',inputs:{n:'entry.count'},routes:{next:'answer'}},
    {kind:'result',id:'answer',inputs:{total:'count.total'},routes:{}}
  ].map((n,i)=>({...n,name:n.id,x:i*275,y:60}));
  return {format:'graph-lab/1',root:'main',title:'Book count',
    graphs:{main:{id:'main',name:'Books',nodes}},
    agents:{counter:{id:'counter',name:'Counter',role:'Book counter',skill:'double'}},
    skills:{double:{id:'double',name:'Double',params:['n'],mode:'handoff',
      instructions:'Double the book count',outputs:{total:''}}}};
}
function sandbox(t){
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'graph host '));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  return (p,code,exit=1)=>{
    const args=[cli,'work.json'];
    fs.writeFileSync(path.join(dir,'work.json'),JSON.stringify(p));
    if(code!==undefined){
      fs.writeFileSync(path.join(dir,'our adapter.cjs'),code);
      args.push('--adapter','our adapter.cjs');
    }
    const child=spawnSync(process.execPath,args,{cwd:dir,encoding:'utf8',timeout:6000});
    assert.ifError(child.error);
    assert.equal(child.status,exit,(child.stdout+child.stderr).slice(-450));
    return JSON.parse(child.stdout);
  };
}
test('Missing adapter leaves a pending named request without executing project instructions',t=>{
  const p=project(),run=sandbox(t);
  p.adapter='./untrusted.cjs';
  const r=run(p);
  assert.equal(r.status,'waiting');
  assert.equal(r.request.skill,'double');
  assert.equal(r.request.agent,'counter');
  assert.equal(r.request.instructions,'Double the book count');
  assert.deepEqual(r.request.inputs,{n:4});
  assert.deepEqual(r.request.outputs,['total']);
  assert(r.request.id);
  assert.deepEqual(r.project,p);
  assert.equal(r.hostError,undefined);
});
test('Explicit trusted adapter receives only the request, returns named results and may log',t=>{
  const p=project(),run=sandbox(t);
  const r=run(p,`module.exports=async req=>{
    console.log('Local request');
    if(req.project||req.events||req.inputs.privateField||req.role!=='Book counter')throw Error();
    const total=req.inputs.n*2;
    req.inputs.n=99;
    return {total};
  }`,0);
  assert.equal(r.status,'completed');
  assert.deepEqual(r.result,{total:8});
  assert.equal(r.quality,'passed');
  const completed=r.events.find(e=>e.node==='count'&&e.outputs.total===8);
  assert.equal(completed.inputs.n,4);
});
test('Breakpoints and approval waits cannot be answered by a Skill adapter',t=>{
  const p=project(),run=sandbox(t),call=p.graphs.main.nodes[1];
  const sentinel='throw Error("must not load")';
  call.bp=true;
  const bp=run(p,sentinel);
  assert.equal(bp.status,'paused');
  assert(!bp.hostError);
  p.graphs.main.nodes[1]={name:'Approval',id:'count',kind:'approval',x:100,y:50,
    inputs:{n:'entry.count'},routes:{yes:'answer',no:'answer'}};
  p.graphs.main.nodes[2].inputs={total:'count.approved'};
  const waiting=run(p,sentinel);
  assert.equal(waiting.status,'waiting');
  assert(!waiting.request&&!waiting.hostError);
});
test('A failing assertion commits the returned value and stops the host',t=>{
  const p=project();
  p.graphs.main.nodes[1].check='total < 5';
  const r=sandbox(t)(p,'module.exports=req=>({total:req.inputs.n*2})');
  assert.equal(r.quality,'failed');
  assert.equal(r.status,'paused');
  assert(r.events.some(e=>e.outputs.total===8&&e.check===false));
});
test('Only explicit adapter failures retry. Successful retries use a new request ID',t=>{
  const p=project(),run=sandbox(t);
  p.graphs.main.nodes[1].retries=1;
  const ok=run(p,`let first;
    module.exports=req=>{
      if(!first){first=req.id;throw Error('private exception')}
      if(req.id===first)throw Error('stale ID');
      return {total:8};
    }`,0);
  assert.deepEqual(ok.result,{total:8});
  assert(!JSON.stringify(ok).includes('private exception'));
  const bad=run(p,'module.exports=()=>{throw Error("failure")}');
  assert.equal(bad.status,'failed');
  assert.equal(bad.result,null);
  const silent=run(p,'module.exports=()=>new Promise(()=>{})');
  assert.equal(silent.status,'waiting');
  assert(silent.request&&silent.hostError);
  const malformed=run(p,'module.exports=()=>({extra:1})');
  assert.equal(malformed.status,'waiting');
  assert(malformed.request&&malformed.hostError);
  assert(!malformed.events.some(e=>e.phase==='retry'));
});
test('Pure Skills run without loading an adapter. Invalid graphs fail before work',t=>{
  const p=project(),run=sandbox(t);
  const s=p.skills.double;
  delete s.mode;
  delete s.instructions;
  s.outputs.total='n * 2';
  const ok=run(p,'throw Error("must not load")',0);
  assert.deepEqual(ok.result,{total:8});
  p.graphs.main.nodes[1].inputs.n='entry.unknown';
  const bad=run(p);
  assert.equal(bad.status,'failed');
  assert.equal(bad.events.length,0);
  assert(bad.hostError);
});
