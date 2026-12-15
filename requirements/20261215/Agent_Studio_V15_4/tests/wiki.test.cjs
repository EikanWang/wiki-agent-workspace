'use strict';
// This is a consumer of the stock editor and scheduler. Nothing in the host knows Wiki terms.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
require('../reference/app/expr.js');
const Flow = require('../reference/app/flow.js');
const M = require('../reference/app/model.js');

function fromBlank() {
  const p = M.empty('Wiki · evidence and claim review');
  const g = p.graphs[p.root];
  const input = g => g.nodes.find(n => n.kind === 'input');
  const finish = g => g.nodes.find(n => n.kind === 'result');
  const port = (n, key) => n.id + '.' + key;
  function agent(g, after, name, role, bindings, outputs) {
    const n = M.insert(p, g, after.id, 'agent');
    const a = p.agents[n.agent];
    n.name = a.name = name;
    a.role = role;
    n.inputs = bindings;
    Object.assign(p.skills[a.skill], {name: name + ' rule', params: Object.keys(bindings), outputs});
    return n;
  }
  const ask = {id:'Q2',scope:'R2',text:'Did Windows CI verify kernel K in R2?'};
  const hits = [
    {id:'E12@1',source:'wiki/release-summary@1',question:ask,quote:'Kernel K is enabled on Windows. The Windows CI kernel K suite passed for R2.'},
    {id:'E14@1',source:'wiki/r2-ci@1',question:ask,quote:'The Windows CI kernel K suite passed for R2 on the release build.'}
  ];
  input(g).values = structuredClone({ask,hits,originals:structuredClone(hits),current:[structuredClone(hits[1])],cursor:0,hint:''});
  const outer = M.insert(p,g,input(g).id,'loop');
  Object.assign(outer, {name:'Find support',limit:4,test:'status === "approved" || !more',carry:{cursor:'next'}});
  const body = p.graphs[outer.graph];
  body.name = 'Source pass';
  const i = input(body);
  i.values = {ask:null,hits:[],originals:[],current:[],cursor:0,hint:''};
  const find = agent(body,i,'Researcher','Read one ranked search hit. Preserve its exact revision and quoted text.',
    {hits:port(i,'hits'),cursor:port(i,'cursor')},
    {candidate:'cursor < len(hits) ? hits[cursor] : null',next:'cursor + 1',more:'cursor + 1 < len(hits)'});
  const verify = agent(body,find,'Source Reviewer','Match the full submitted record against the permitted snapshots and requested question.',
    {ask:port(i,'ask'),candidate:port(find,'candidate'),originals:port(i,'originals')},
    {evidence:'candidate !== null && candidate.question === ask && contains(originals, candidate) && len(candidate.quote) > 0 ? candidate : null',onReject:'"SOURCE_INVALID"',empty:'null'});
  const gate = M.insert(p,body,verify.id,'branch');
  Object.assign(gate,{name:'Source usable?',inputs:{evidence:port(verify,'evidence')},test:'evidence !== null'});
  const rejected = M.insert(p,body,gate.id,'result');
  rejected.name = 'No support';
  gate.routes.no = rejected.id;
  const inner = M.insert(p,body,gate.id,'loop',undefined,'yes');
  Object.assign(inner,{name:'Repair wording',limit:2,test:'status !== "rewrite"',carry:{hint:'hint'},
    inputs:{evidence:port(verify,'evidence'),current:port(i,'current'),hint:port(i,'hint')}});
  const repair = p.graphs[inner.graph];
  repair.name = 'Draft pass';
  const b = input(repair);
  b.values = {evidence:null,current:[],hint:''};
  const write = agent(repair,b,'Writer','Draft one cited claim from approved evidence. A nonempty hint injects a test error once.',
    {evidence:port(b,'evidence'),hint:port(b,'hint')},
    {draft:'{question:evidence.question.id, text:hint === "" ? evidence.quote : hint, evidence:evidence.id, source:evidence.source}',hint:'""'});
  const exact = 'draft === {question:evidence.question.id, text:evidence.quote, evidence:evidence.id, source:evidence.source}';
  const review = agent(repair,write,'Final Reviewer','Recheck freshness and match the complete claim to the approved record. Withhold any unsupported text.',
    {evidence:port(b,'evidence'),current:port(b,'current'),draft:port(write,'draft')},
    {status:'!contains(current, evidence) ? "SOURCE_STALE" : '+exact+' ? "approved" : "rewrite"',
     answer:'contains(current, evidence) && '+exact+' ? draft : null'});
  finish(repair).inputs = {status:port(review,'status'),answer:port(review,'answer'),hint:port(write,'hint')};
  const feedback = {next:port(find,'next'),more:port(find,'more')};
  finish(body).name = 'Reviewed';
  finish(body).inputs = {status:port(inner,'status'),answer:port(inner,'answer'),...feedback};
  rejected.inputs = {status:port(verify,'onReject'),answer:port(verify,'empty'),...feedback};
  finish(g).inputs = {question:port(input(g),'ask'),status:port(outer,'status'),answer:port(outer,'answer')};
  outer.check = '(status === "approved") === (answer !== null)';
  for (const graph of Object.values(p.graphs)) M.arrange(p,graph);
  assert.deepEqual(Flow.issues(p),[]);
  return p;
}
if (process.argv[2] === '--export') {
  process.stdout.write(JSON.stringify(fromBlank(),null,2)+'\n');
} else {
  const test = require('node:test');
  const load = () => JSON.parse(fs.readFileSync(path.join(__dirname,'../examples/wiki.json'),'utf8'));
  const values = p => p.graphs[p.root].nodes.find(n => n.kind === 'input').values;
  const site = (p,name) => Object.values(p.graphs).flatMap(g=>g.nodes).find(n=>n.name===name);
  const skill = (p,name) => p.skills[p.agents[site(p,name).agent].skill];
  const run = p => Flow.move(Flow.start(p));
  const calls = (r,name) => r.events.filter(e=>e.phase==='done' && r.project.agents[e.agent]?.name===name);
  test('Wiki | build from an empty project with the shared authoring operations',()=>{
    const p=load();
    assert.deepEqual(p,fromBlank());
    const doc=fs.readFileSync(path.join(__dirname,'../docs/Wiki.md'),'utf8');
    const [ask,hits]=Array.from(doc.matchAll(/```json\n([\s\S]*?)\n```/g),m=>JSON.parse(m[1]));
    assert.deepEqual({ask,hits},{ask:values(p).ask,hits:values(p).hits});
    for(const s of Object.values(p.skills))for(const expr of Object.values(s.outputs))assert.ok(doc.includes(expr),expr);
    for(const g of Object.values(p.graphs))for(const n of g.nodes)for(const expr of [n.test,n.check]){
      if(expr)assert.ok(doc.includes(expr),expr);
    }
  });
  test('Wiki | a changed original reopens research, then only the current evidence reaches the answer',()=>{
    const p=load(), r=run(p);
    assert.equal(r.status,'completed');
    assert.equal(r.quality,'passed');
    assert.deepEqual(calls(r,'Final Reviewer').map(e=>[e.rounds,e.outputs.status,e.outputs.answer?.evidence]),
      [[[1,1],'SOURCE_STALE',undefined],[[2,1],'approved','E14@1']]);
    assert.deepEqual(calls(r,'Source Reviewer').map(e=>e.outputs.evidence.id),['E12@1','E14@1']);
    assert.deepEqual(r.result,{question:values(p).ask,status:'approved',answer:{
      question:'Q2',text:'The Windows CI kernel K suite passed for R2 on the release build.',evidence:'E14@1',source:'wiki/r2-ci@1'}});
    assert.equal(calls(r,'Researcher')[1].inputs.cursor,1);
    assert.equal(r.events[calls(r,'Researcher')[1].sources.cursor-1].bindings.cursor.port,'next');
    assert.deepEqual(Object.keys(calls(r,'Writer')[0].inputs),['evidence','hint']);
  });
  test('Wiki | a tampered quote is rejected before writing, even with an unchanged ID',()=>{
    const p=load(); values(p).hits[0].quote='Invented.';
    const r=run(p);
    assert.equal(calls(r,'Source Reviewer')[0].outputs.evidence,null);
    assert.deepEqual(calls(r,'Writer').map(e=>e.inputs.evidence.id),['E14@1']);
    assert.equal(r.result.status,'approved');
  });
  test('Wiki | fresh support plus overreach retries only Writer and Final Reviewer',()=>{
    const p=load(); values(p).hits.shift();values(p).hint='Every platform passed.';
    const r=run(p);
    for(const name of ['Researcher','Source Reviewer'])assert.equal(calls(r,name).length,1);
    assert.deepEqual(calls(r,'Final Reviewer').map(e=>[e.rounds,e.outputs.status]),[[[1,1],'rewrite'],[[1,2],'approved']]);
    assert.equal(calls(r,'Final Reviewer')[0].outputs.answer,null);
    assert.equal(r.result.answer.text,values(p).hits[0].quote);
  });
  test('Wiki | stale evidence takes precedence over wording repair',()=>{
    const p=load(); values(p).hint='Overreach';
    assert.deepEqual(calls(run(p),'Final Reviewer').map(e=>e.outputs.status),['SOURCE_STALE','rewrite','approved']);
  });
  test('Wiki | empty search, changed scope, missing records or stale citations never yield a claim',()=>{
    for(const patch of [{hits:[]},{originals:[]},{current:[]},{ask:{...values(load()).ask,scope:'R3'}}]){
      const p=load();Object.assign(values(p),patch);
      const r=run(p);
      assert.equal(r.status,'completed');
      assert.deepEqual(r.result,{question:values(p).ask,status:patch.current?'SOURCE_STALE':'SOURCE_INVALID',answer:null});
      if(!patch.current)assert.equal(calls(r,'Writer').length,0);
    }
  });
  test('Wiki | rewiring acceptance to the rejection terminal withholds every quote',()=>{
    const p=load();site(p,'Source usable?').test='false';
    const r=run(p);assert.equal(r.result.status,'SOURCE_INVALID');
    assert.equal(r.result.answer,null);assert.equal(calls(r,'Writer').length,0);
  });
  test('Wiki | a limit cannot release a stale or miscited answer',()=>{
    const p=load();site(p,'Find support').limit=1;
    const q=load();values(q).hits.shift();skill(q,'Writer').outputs.draft=skill(q,'Writer').outputs.draft.replace('evidence.id','"bogus"');
    for(const project of [p,q]){
      const r=run(project);assert.equal(r.status,'failed');assert.match(r.reason,/Loop limit/);assert.equal(r.result,null);
      assert.ok(calls(r,'Final Reviewer').every(e=>e.outputs.answer===null));
    }
  });
  test('Wiki | a different question, revision and quotation run on the unchanged graph',()=>{
    const p=load(), ask={id:'Q99',text:'Does this plan permit red?',scope:'P3'};
    const hit={id:'E9@3',source:'wiki/plan@3',question:ask,quote:'The plan permits red.'};
    Object.assign(values(p),{ask,hits:[hit],originals:[hit],current:[hit]});
    const r=run(p);
    assert.deepEqual(r.result,{question:ask,status:'approved',answer:{question:'Q99',text:hit.quote,evidence:hit.id,source:hit.source}});
  });
}
