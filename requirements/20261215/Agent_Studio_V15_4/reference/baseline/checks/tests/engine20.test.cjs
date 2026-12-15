'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),F=require('../dist/engine.js');
function linear(k='agent',extra={}){
 const g=F.blank(),node=F.node('do',k,'Action',1,0,'source',{next:'finish',...extra});
 F.find(g,'source').next=node.id;
 F.find(g,'finish').inputs[0].ref='do.result';
 g.nodes.push(node);return g;
}
function execute(g){
 const s=F.create(g);F.advance(s,false,false,true);return s;
}
function partialCall(){
 const g=linear(),child=F.wrap(F.find(g,'do'),'unit');
 F.find(child,'work').next='limit';
 child.nodes.push(F.node('limit','loop','Bounded',1,1,'work',{repeat:'work',exit:'out',feedback:'in',limit:1}));
 return g;
}
test('The caller cannot pass output assertions against an unpublished partial child return',()=>{
 const g=partialCall();
 g.checks.push(F.check('claim','do','message','=','Hello'));
 const s=execute(g),caller=s.events.at(-1);
 assert.equal(s.outcome,'partial');assert.equal(caller.route,'partial');
 assert.equal(caller.output.message,'Hello');assert.equal(s.result,undefined);
 assert.equal(caller.checks[0].status,'skipped');
 assert.deepEqual(s.missing.map(item=>item.id),['claim']);
});
test('An unpublished partial child result does not hit a caller output breakpoint',()=>{
 const g=partialCall();g.breaks.push(F.bp('published','do','after','output.message','=','Hello'));
 const s=F.create(g);F.advance(s);
 assert.equal(s.status,'done');assert.equal(s.outcome,'partial');
 assert.equal(s.events.at(-1).breakpoint,undefined);
});
test('The before hold, approval and publication all use the same frozen input binding',()=>{
 const g=linear('approval',{approved:'finish',rejected:'finish'});
 g.breaks.push(F.bp('pending','do'));
 const s=F.create(g);F.advance(s);const held=s.location;
 F.advance(s);assert.equal(s.location.phase,'approval');
 assert.equal(s.location.inputs,held.inputs);assert.ok(Object.isFrozen(held.inputs));
 const request=s.pending.request;F.approve(s,true,request);F.advance(s);
 const approved=s.events.find(e=>e.node==='do');
 assert.equal(approved.inputs,held.inputs);assert.equal(approved.approval,request);
 assert.equal(approved.output,held.inputs.data);
});
test('Retries reuse the original bound inputs and evaluate the assertion only on success',()=>{
 const g=linear('agent',{failures:2,retries:2});
 g.checks.push(F.check('done','do','message','=','Hello'));
 const s=execute(g),calls=s.events.filter(e=>e.node==='do');
 assert.deepEqual(calls.map(e=>e.attempt),[1,2,3]);
 assert.deepEqual(calls.map(e=>e.checks.length),[0,0,1]);
 assert.ok(calls.every(e=>e.inputs===calls[0].inputs&&e.operation===calls[0].operation));
 assert.equal(calls[2].checks[0].status,'pass');
});
test('Child binding errors retain a failed location and never commit a caller output or Join',()=>{
 const g=F.blank();F.parallel(g,'source','p');
 const c=F.wrap(F.find(g,'pR'),'unit');F.find(c,'work').op='profile';
 const s=execute(g);
 assert.equal(s.status,'error');assert.equal(s.location.site,'/pR');
 assert.equal(s.location.phase,'failed');assert.match(s.location.error,/candidate/);
 assert.ok(Object.isFrozen(s.location));
 assert(!s.events.some(e=>e.node==='pR'||e.node==='pJ'||e.node==='finish'));
 assert.equal(s.result,undefined);
});
test('Nested before and after breakpoints honor the same scoped Round as assertions',()=>{
 const g=F.kernel(),child=F.wrap(F.find(g,'validator'),'unit');
 g.breaks=[];g.checks=[];
 child.breaks=['before','after'].map(phase=>({...F.bp(phase,'work',phase),r:3}));
 const s=F.create(g);
 for(const phase of ['before','after']){
  F.advance(s);assert.equal(s.location.phase,phase);
  assert.equal(s.location.scopeRound,3);assert.equal(s.location.iteration,1);
 }
 F.advance(s);assert.equal(s.status,'done');
});
test('Live nested breakpoint edits cannot bypass validation of output phases',()=>{
 const g=F.kernel(),child=F.wrap(F.find(g,'validator'),'unit');
 const s=F.create(g);F.advance(s);
 F.find(s.g,'validator').child.breaks=[F.bp('wrong','work','before','output.latency','≤','70')];
 F.advance(s);
 assert.equal(s.status,'error');assert.match(s.message,/Use After/);
 assert(!s.events.some(e=>e.site==='/validator'&&e.round===6));
});
test('A known measurement unit must agree with a breakpoint threshold when provided',()=>{
 const g=F.kernel();g.breaks=[{...F.bp('x','validator','after','output.latency','≤','70'),unit:'ms'}];
 assert.throws(()=>F.create(g),/Expected µs/);
 g.breaks[0].unit='µs';assert.equal(F.validate(g),'');
});
test('A unary exists decision ignores a stale target and publishes only present JSON fields',()=>{
 const g=linear('decision',{cmp:'exists',field:'unknown',target:'1e999'}),s=execute(g);
 assert.deepEqual(s.result,{value:false});assert.deepEqual(JSON.parse(JSON.stringify(s.result)),s.result);
 delete F.find(g,'do').target;
 F.find(g,'do').field='message';assert.deepEqual(execute(g).result,{value:true,actual:'Hello'});
});
test('An optional binding cannot point at a future producer that can never run first',()=>{
 const g=linear('agent',{op:'merge'}),a=F.find(g,'do');
 a.inputs.push({key:'missing',ref:'finish.result',optional:true});
 assert.match(F.validate(g),/unavailable/);
 a.inputs[1].ref='';assert.equal(F.validate(g),'');
 assert.deepEqual(execute(g).result,{data:{message:'Hello'}});
});
test('The optional output from a reachable branch remains valid and isolated across Wiki Rounds',()=>{
 for(const [question,outcome] of [['Which build passed CI?','completed'],['Which build passed preflight?','partial']]){
  const g=F.wiki();F.find(g,'query').value=JSON.stringify({question});
  for(const id of ['find','proof','writer','audit'])F.wrap(F.find(g,id),id+'Child');
  const s=execute(g);assert.equal(s.outcome,outcome,s.message);
  assert.equal(s.result.data.question,question);
  if(outcome==='partial'){
   assert(!Object.hasOwn(s.result,'review'));assert(!s.events.some(e=>e.node==='writer'));
  }else{
   assert.equal(s.result.review.supported,true);assert.equal(s.result.review.citation,'fixture/ci/C7');
  }
 }
});
test('A converted call preserves named projections and the parent binding across child return',()=>{
 const g=linear('agent',{op:'merge'}),a=F.find(g,'do'),src=F.find(g,'source');
 src.value='{"a":false,"b":0}';src.out=['a','b'].map(key=>({key,field:key}));
 a.inputs=src.out.map(o=>({key:o.key,ref:'source.'+o.key}));
 a.out=src.out.map(o=>({...o}));F.find(g,'finish').inputs=a.inputs.map(i=>({...i,ref:'do.'+i.key}));
 F.wrap(a,'unit');g.breaks.push(F.bp('pause','do'));
 const s=F.create(g);F.advance(s);const held=s.location;
 F.advance(s);assert.deepEqual(s.result,{a:false,b:0});
 assert.equal(s.events.find(e=>e.node==='do').inputs,held.inputs);
});
test('Unavailable optional breakpoint predicates record unknown once across retries',()=>{
 const g=linear('agent',{failures:1,retries:1});
 F.find(g,'do').inputs.push({key:'memo',ref:'',optional:true});
 g.breaks=[F.bp('hidden','do','before','inputs.memo','exists'),F.bp('wrong','do','after','output.message','=','Bye')];
 const s=F.create(g);F.advance(s);
 assert.equal(s.status,'done');
 const e=s.events.find(e=>e.node==='do'&&e.phase==='after');
 assert.deepEqual(e.breakpointChecks,[{id:'hidden',phase:'before',status:'unknown'},{id:'wrong',phase:'after',status:'miss'}]);
 assert.ok(Object.isFrozen(e.breakpointChecks[0]));
});
test('Resuming bypasses only consumed before matches and honors a newly added matching rule',()=>{
 const g=linear();g.breaks.push(F.bp('old','do'));
 const s=F.create(g);F.advance(s);const original=s.location;
 s.g.breaks.push(F.bp('new','do','before','input.message','=','Hello'));
 F.advance(s);
 assert.equal(s.status,'paused');assert.equal(s.location.breakpoint.id,'new');
 assert.equal(s.location.inputs,original.inputs);
 F.advance(s);assert.equal(s.status,'done');
 const events=s.events.filter(e=>e.node==='do');assert.equal(events.length,1);
 assert.deepEqual(events[0].breakpointChecks.map(b=>b.status),['match','match']);
});
test('An absent business input cannot trigger a breakpoint or a simulated side attempt',()=>{
 for(const op of ['pass','build','profile','validate']){
  const g=linear('agent',{op,failures:1,retries:1,inputs:[{key:'primary',ref:'',optional:true}]});
  g.breaks.push(F.bp('held','do'));
  const s=F.create(g);F.advance(s);
  assert.equal(s.status,'error',op);assert.match(s.message,/missing primary/);
  assert(!s.events.some(e=>e.node==='do'));
  assert.equal(s.location.inputs,undefined);
 }
});
test('Choosing terminal rejection retains inspection metadata without dispatching a successor',()=>{
 const g=linear('approval',{approved:'finish',rejected:'finish'});
 g.breaks.push(F.bp('stop','do','after','output.message','=','Hello'));
 const s=F.create(g);F.advance(s);F.approve(s,false,s.pending.request);F.advance(s);
 assert.equal(s.status,'stopped');assert.equal(s.location.route,'rejected');
 assert.equal(s.location.to,'');assert.equal(s.location.breakpoint?.id,'stop');
 assert(!s.events.some(e=>e.node==='finish'));assert.equal(s.result,undefined);
});
test('At the execution limit there is no new approval request for work that cannot dispatch',()=>{
 const g=F.blank();F.find(g,'source').next='seed';
 g.nodes.push(F.node('seed','agent','Seed',0,0,'source',{next:'a0'}));
 // Two initial steps and 49 sixty-step rounds leave exactly 58 slots.
 for(let i=0;i<58;i++)g.nodes.push(F.node('a'+i,'agent','A'+i,0,0,'source',{next:i===57?'approve':'a'+(i+1)}));
 g.nodes.push(F.node('approve','approval','Review',0,1,'source',{approved:'loop',rejected:'loop'}));
 g.nodes.push(F.node('loop','loop','Repeat',0,2,'source',{limit:50,feedback:'source',repeat:'a0',exit:'finish'}));
 const s=F.create(g);F.advance(s);
 for(let i=1;i<=49;i++){
  assert.equal(s.pending.iteration,i);F.approve(s,true,s.pending.request);F.advance(s);
 }
 assert.equal(s.seq,3000);assert.equal(s.status,'error');assert.match(s.message,/Execution limit/);
 assert(!s.pending);assert.equal(s.location.iteration,50);assert.equal(s.location.node,'approve');
 assert.equal(s.events.filter(e=>e.node==='approve').length,49);
});
test('An assertion preview never treats a failed attempt diagnostic as committed data',()=>{
 const g=linear('agent',{failures:1,retries:0});
 const s=execute(g),failed=s.events.at(-1);
 assert.equal(failed.phase,'attempt');assert.equal(s.status,'error');
 const diagnostic=F.verdict(F.check('a','do','attempt','=','1'),failed);
 assert.equal(diagnostic.status,'skipped');assert.equal(diagnostic.actual,undefined);
});
test('384 fixture combinations have identical stepped and continuous traces',()=>{
 function complete(g,step){
  const s=F.create(g,10);let count=0;
  do{
   F.advance(s,step,true);assert.ok(++count<400,'expected a finite trace');
  }while(s.status==='paused');
  assert.equal(s.status,'done',s.message);return s;
 }
 let count=0;
 for(const fixture of ['wiki','kernel']){
  const agents=F[fixture]().nodes.filter(n=>n.k==='agent').map(n=>n.id);
  for(let mask=0;mask<2**agents.length;mask++)for(let retry=0;retry<3;retry++)for(const limit of [1,2,6,7]){
   const g=F[fixture]();g.nodes.find(n=>n.k==='loop').limit=limit;
   agents.forEach((id,i)=>{
    const n=F.find(g,id);n.failures=retry;n.retries=retry;
    if(mask&(1<<i)){
     const child=F.wrap(n,'child'+id);
     child.breaks.push(F.bp('before','work'),F.bp('after','work','after'));
    }
   });
   const direct=complete(g,false),stepped=complete(g,true);
   assert.deepEqual(direct.events,stepped.events);
   assert.deepEqual(direct.result,stepped.result);
   assert.equal(direct.outcome,limit>=(fixture==='wiki'?2:7)?'completed':'partial');
   ++count;
  }
 }
 assert.equal(count,384);
});
test('128 typed values, parallel calls and approval routes retain exact joined data',()=>{
 let count=0;
 for(const v of [null,false,0,'',[],{x:'hello'},true,'test'])for(const nested of [0,1,2,3])
 for(const decision of [false,true])for(const result of [false,true]){
  const g=F.blank(),src=F.find(g,'source'),end=F.find(g,'finish');
  src.value=JSON.stringify({v,decision});src.out.push({key:'v',field:'v'});
  F.parallel(g,'source','p');F.find(g,'pJ').next='route';
  for(const [i,id] of ['pL','pR'].entries()){
   const n=F.find(g,id);n.inputs[0].ref='source.v';n.failures=i;n.retries=i;
   if(nested&(i+1))F.wrap(n,'component');
  }
  g.nodes.push(F.node('route','branch','Route',1,0,'source',{field:'decision',yes:'review',no:'finish'}));
  g.nodes.push(F.node('review','approval','Review',1,0,'pJ',{approved:'finish',rejected:'finish'}));
  end.inputs=[{key:'value',ref:'pJ.result'},{key:'review',ref:'review.result',optional:true}];
  const s=F.create(g);F.advance(s);
  if(decision){
   const req=s.pending.request;F.approve(s,result,req);F.advance(s);
   assert.throws(()=>F.approve(s,false,req));
  }
  if(decision&&!result){assert.equal(s.status,'stopped');assert.equal(s.result,undefined)}
  else{
   assert.equal(s.status,'done',s.message);assert.deepEqual(s.result.value,{left:v,right:v});
   if(decision)assert.equal(s.result.review,s.result.value);
   else assert.equal(Object.hasOwn(s.result,'review'),false);
  }
  count++;
 }
 assert.equal(count,128);
});
