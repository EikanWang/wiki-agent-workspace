'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const F=require('../dist/engine.js');
const question='Which build passed CI?';
function oneAgent(){
 const g=F.blank();
 g.nodes.push(F.node('worker','agent','Worker',1,0,'source',{next:'finish'}));
 F.find(g,'source').next='worker';
 F.find(g,'finish').inputs[0].ref='worker.result';
 return g;
}
function run(g){
 const s=F.create(g);
 F.advance(s,false,false,true);
 return s;
}
test('Wiki publishes no fixture claim for an unrelated question',()=>{
 const g=F.wiki(),other='Which build failed CI?';
 F.find(g,'query').value=JSON.stringify({question:other,build:'C7',verified:true});
 const s=run(g);
 assert.equal(s.outcome,'partial');
 assert.deepEqual(s.result.data.unresolved,[other]);
 assert.equal(s.events.filter(e=>e.node==='proof').length,4);
 assert(!s.events.some(e=>e.node==='writer'||e.node==='find'&&e.output?.build||e.output?.supported));
});
test('A nested Round cannot reuse the previous Round’s verified receipt',()=>{
 const g=oneAgent(),ch=F.wrap(F.find(g,'worker'),'nested');
 F.find(g,'source').value=JSON.stringify({question,verified:false});
 ch.start='probe';
 const fromCall=[{key:'data',ref:'in.data'}];
 Object.assign(F.find(ch,'work'),{op:'research',next:'proof'});
 ch.nodes.push(
  F.node('probe','branch','Proof received?',1,1,'',{inputs:fromCall,field:'verified',yes:'writer',no:'work'}),
  F.node('proof','agent','Verify',2,1,'work',{op:'verify',next:'again'}),
  F.node('again','loop','Retry',3,1,'proof',{repeat:'probe',feedback:'in',exit:'out',limit:3}),
  F.node('writer','agent','Writer',4,1,'',{inputs:fromCall,op:'write',next:'out'})
 );
 F.find(ch,'out').inputs=[{key:'draft',ref:'writer.result',optional:true}];
 const s=run(g);
 assert.equal(s.events.find(e=>e.node==='proof'&&e.iteration===2).output.verified,true);
 assert.equal(s.status,'error');
 assert.match(s.message,/verified source/);
 assert.equal(s.location.node,'writer');
 assert.deepEqual(s.location.path,[1,3]);
 assert.equal(s.result,undefined);
});
test('A Join cannot silently publish only one arm when the other projection is missing',()=>{
 const g=F.blank();
 F.parallel(g,'source','p');
 F.find(g,'pR').out[0].field='missing';
 F.find(g,'pJ').inputs[1].optional=true;
 F.find(g,'finish').inputs[0].ref='pJ.result';
 assert.throws(()=>F.create(g),/required|matching Join/);
});
test('Optionality must agree across a Workflow Agent call boundary',()=>{
 const g=oneAgent(),ch=F.wrap(F.find(g,'worker'),'nested');
 F.find(ch,'in').out[0].optional=true;
 assert.throws(()=>F.create(g),/optional/);
 F.find(ch,'in').out[0].optional='false';
 assert.throws(()=>F.create(g),/optional/);
});
test('Assertions and decisions reject ambiguous expected JSON',()=>{
 for(const value of ['{"message":"wrong","mess\\u0061ge":"Hello"}','1e999']){
  const g=oneAgent(),rule=F.check('r','finish','','=',value);
  g.checks.push(rule);
  assert.throws(()=>F.create(g),/Duplicate JSON key|Non-finite/);
  assert.equal(F.verdict(rule,{output:{message:'Hello'}}).status,'unknown');
  g.checks=[];
  Object.assign(F.find(g,'worker'),{k:'decision',target:value});
  assert.throws(()=>F.create(g),/Duplicate JSON key|Non-finite/);
  Object.assign(F.find(g,'worker'),{target:'ordinary unquoted text'});
  assert.doesNotThrow(()=>F.create(g));
 }
});
test('A named multi-input envelope does not disable assertion unit checks',()=>{
 const g=oneAgent();
 F.find(g,'worker').op='merge';
 g.checks.push(F.check('r','worker','data.latency','≤','500',0,'%'));
 assert.throws(()=>F.create(g),/Expected µs/);
});
test('Before and approval pauses expose immutable identity and location snapshots',()=>{
 const g=oneAgent();
 Object.assign(F.find(g,'worker'),{k:'approval',approved:'finish',rejected:'finish'});
 g.breaks.push(F.bp('stop','worker'));
 const s=F.create(g);
 F.advance(s);
 assert.throws(()=>s.location.path[0]=8,TypeError);
 assert.throws(()=>s.location.breakpoint.node='source',TypeError);
 F.advance(s);
 assert.throws(()=>s.pending.request='other',TypeError);
 assert.throws(()=>s.location.path[0]=8,TypeError);
 F.approve(s,true,s.pending.request);F.advance(s);
 assert.equal(s.outcome,'completed');
});
test('Strict decoding rejects unpaired Unicode surrogates in keys, values and rule text',()=>{
 for(const invalid of ['"\\ud800"','{"\\udc00":2}','["\\ud800x"]']){
  assert.throws(()=>F.parseJSON(invalid),/Unicode/);
 }
 const g=F.blank();g.breaks.push(F.bp('b','finish','before','input.message','=','\ud800'));
 assert.throws(()=>F.create(g),/Unicode/);
 assert.deepEqual(F.parseJSON('{"\\ud83d\\udc4b":"你好"}'),{'👋':'你好'});
});
