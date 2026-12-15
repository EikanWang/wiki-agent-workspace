const test=require('node:test'), assert=require('node:assert/strict'), F=require('../dist/engine.js');
function run(g){const s=F.create(g);F.advance(s,false,false,true);return s}
function approval(){
 const g=F.blank();
 F.find(g,'source').next='wait';
 g.nodes.push(F.node('wait','approval','Review',1,0,'source',{approved:'finish',rejected:'finish'}));
 return g;
}
function childLoop(a){
 const child=F.wrap(a,'nested');
 F.find(child,'work').next='loop';
 child.nodes.push(F.node('loop','loop','Two local tries',1,1,'work',{repeat:'work',exit:'out',feedback:'in',limit:2}));
 return child;
}
test('Detached Data supplies constants; missing optional fields differ from null',()=>{
 const g=F.blank(),finish=F.find(g,'finish');
 g.nodes.push(F.node('meta','data','Metadata',0,1,'',{value:'{"a":null}',out:[{key:'yes',field:'a'},{key:'no',field:'b'}]}));
 finish.inputs.push({key:'present',ref:'meta.yes'},{key:'absent',ref:'meta.no',optional:true});
 const s=run(g);
 assert.deepEqual(s.result,{data:{message:'Hello'},present:null});
 finish.inputs.at(-1).optional='false';assert.match(F.validate(g),/Boolean/);
 finish.inputs.at(-1).optional=false;
 const failed=run(g);assert.equal(failed.status,'error');
 assert.equal(failed.events.at(-1).node,'source');assert.equal(failed.result,undefined);
});
test('All paths must produce required inputs, including repeat re-entry',()=>{
 const g=approval();
 F.parallel(g,'wait','p','approved');
 // A default rejection now stops. Explicitly route it around the parallel group
 // to exercise the original missing-input case on a reachable alternative.
 assert.equal(F.find(g,'wait').rejected,'pF');
 F.assignRoute(F.find(g,'wait'),'rejected','finish');
 F.find(g,'finish').inputs.push({key:'choice',ref:'pJ.result'});
 assert.throws(()=>F.create(g),/unavailable/);
 F.find(g,'finish').inputs.at(-1).optional=true;
 const s=run(g);F.approve(s,false);F.advance(s);
 assert.deepEqual(s.result,{data:{message:'Hello'}});
 const k=F.kernel();F.find(k,'loop').repeat='engineer';
 assert.throws(()=>F.create(k),/analyst.result.*unavailable/);
 F.find(k,'loop').repeat='end';assert.match(F.validate(k),/re-enter/);
});
test('A delayed answer cannot resolve a later approval at the same node or another run',()=>{
 const g=approval();F.find(g,'wait').approved='loop';
 g.nodes.push(F.node('loop','loop','Retry',0,1,'wait',{repeat:'wait',exit:'finish',feedback:'source',limit:2}));
 const s=run(g),key=s.pending.request,other=run(g);
 assert.throws(()=>F.approve(other,true,key),/Stale/);
 F.approve(s,true,key);F.advance(s);assert.equal(s.pending.iteration,2);
 assert.throws(()=>F.approve(s,false,key),/Stale/);
 assert.equal(s.status,'paused');assert.notEqual(s.pending.request,key);
 F.approve(s,false,s.pending.request);F.advance(s);
 assert.deepEqual(s.events.filter(e=>e.node==='wait').map(e=>e.route),['approved','rejected']);
 assert.equal(s.outcome,'completed');
});
test('A partial child fences the caller and keeps local iteration and return identities',()=>{
 const g=F.kernel(),a=F.find(g,'analyst'),child=childLoop(a);
 const work=F.find(child,'work');work.op='pass';
 child.checks=[F.check('local','work','latency','=','130',2)];
 const s=run(g),events=s.events.filter(e=>e.node==='work');
 assert.equal(s.status,'done');assert.equal(s.outcome,'partial');assert.equal(s.result,undefined);
 assert.deepEqual(events.map(e=>e.path),[[1,1],[1,2]]);
 assert.deepEqual(events.map(e=>e.checks[0].status),['skipped','pass']);
 assert.equal(s.events.at(-1).childInvocation,events[0].invocation);
 assert.equal(s.events.at(-1).route,'partial');assert.equal(s.events.at(-1).to,'');
 assert.ok(!s.events.some(e=>e.node==='engineer'));
});
test('Exhaustion of a parallel arm preserves the sibling and never commits Join',()=>{
 const g=F.blank();F.parallel(g,'source','p');
 const right=F.find(g,'pR');right.failures=2;right.retries=1;F.wrap(right,'worker');
 const s=run(g);assert.equal(s.status,'error');assert.equal(s.result,undefined);
 assert.equal(s.events.filter(e=>e.node==='pL').length,1);
 const attempts=s.events.filter(e=>e.node==='work');
 assert.deepEqual(attempts.map(e=>e.route),['retry','failed']);
 assert.equal(attempts[0].operation,attempts[1].operation);
 assert.ok(!s.events.some(e=>['pR','pJ','finish'].includes(e.node)));
 assert.equal(Object.hasOwn(s.stack.at(-1).values,'work.result'),false);
});
test('A child partial inside a parallel pair cannot satisfy Join',()=>{
 const g=F.blank();F.parallel(g,'source','p');
 childLoop(F.find(g,'pR'));
 const s=run(g);assert.equal(s.outcome,'partial');
 assert.equal(s.events.at(-1).node,'pR');assert.equal(s.events.at(-1).route,'partial');
 assert.ok(!s.events.some(e=>['pJ','finish'].includes(e.node)));
});
test('Incomplete multi-input feedback aborts the whole Round transition',()=>{
 const g=F.kernel(),a=F.find(g,'analyst');
 a.inputs.push({key:'extra',ref:'input.result'});
 const child=childLoop(a);F.find(child,'work').op='pass';
 const failed=run(g);assert.equal(failed.status,'error');assert.match(failed.message,/every named/);
 const frame=failed.stack.at(-1);
 assert.equal(frame.round,1);assert.equal(frame.id,'loop');
 assert.equal(Object.hasOwn(frame.values,'loop.result'),false);
 assert.equal(failed.events.at(-1).node,'work');
 F.find(child,'work').op='merge';const valid=run(g);
 assert.equal(valid.outcome,'partial');
 assert.deepEqual(valid.events.filter(e=>e.node==='work')[1].inputs,{data:{latency:130},extra:{latency:130}});
});
test('Parallel insertion validates before mutation and supports a selected Branch route',()=>{
 const g=F.kernel(),before=F.copy(g);
 assert.throws(()=>F.parallel(g,'branch','p','next'));assert.deepEqual(g,before);
 F.parallel(g,'branch','p','yes');
 const edited=F.copy(g);assert.throws(()=>F.parallel(g,'branch','p','no'));assert.deepEqual(g,edited);
 const s=run(g);assert.equal(s.result.latency,69);assert.equal(s.events.filter(e=>e.node==='pJ').length,1);
});
test('Invalid numeric values, Boolean fallbacks and incompatible comparisons fail closed',()=>{
 const g=F.blank();g.nodes[0].value='{"n":1e999}';
 assert.throws(()=>F.create(g),/finite/);
 g.nodes[0].value='true';g.nodes[0].next='choose';
 g.nodes.push(F.node('choose','branch','Choose',1,1,'source',{field:'missing',yes:'finish',no:'finish'}));
 const s=run(g);assert.equal(s.status,'error');assert.match(s.message,/Boolean/);
 assert.equal(F.verdict(F.check('a','source','n','≠','1'),{output:{n:'1'}}).status,'unknown');
 assert.equal(F.verdict(F.check('a','source','n','contains','1'),{output:{n:12}}).status,'unknown');
 assert.equal(F.verdict(F.check('a','source','','=','{"a":1,"b":2}'),{output:{b:2,a:1}}).status,'pass');
});
test('Multiple simultaneous breaks pause once and consume no work budget',()=>{
 const g=F.blank();g.breaks=[F.bp('second','source'),F.bp('first','source')];
 const s=F.create(g);F.advance(s);assert.equal(s.seq,0);
 assert.deepEqual(s.location.breakpoints.map(b=>b.id),['first','second']);
 F.advance(s);assert.equal(s.status,'done');assert.equal(s.seq,run(g).seq);
});
test('Final allowed success outranks a repeat request and the limit is explicit',()=>{
 const g=F.kernel();F.find(g,'loop').limit=6;
 const limited=run(g);
 assert.equal(limited.outcome,'partial');assert.equal(limited.result.latency,76);
 assert.equal(limited.events.at(-2).effective,'budget_exhausted');
 F.find(g,'decision').target='76';const ok=run(g);
 assert.equal(ok.outcome,'completed');assert.equal(ok.result.latency,76);
 assert.equal(ok.events.find(e=>e.round===6&&e.node==='validator').checks[0].status,'fail');
});
