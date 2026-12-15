const test=require('node:test'), assert=require('node:assert/strict'), F=require('../dist/engine.js');
function run(g){const s=F.create(g);F.advance(s,false,false,true);return s}
test('Step 1 retains the complete configured leaf and external projections',()=>{
 const g=F.kernel(),a=F.find(g,'validator');
 a.out.push({key:'measure',field:'latency'});a.min=2;a.prompt='test';a.extra={model:'fixed',policy:['allow']};
 const before=F.copy(a),expected=run(g);
 const w=F.wrap(a,'wf');const leaf=F.find(w,w.start);
 assert.deepEqual(leaf,{...before,id:'work',x:336,y:27,next:'out',inputs:[{key:'data',ref:'in.data'}]});
 assert.equal(a.op,undefined);assert.deepEqual(before.out,a.out);assert.equal(a.next,before.next);
 const r=run(g);assert.equal(r.status,'done');assert.deepEqual(r.result,expected.result);
 assert.equal(r.events.filter(e=>e.node==='work').length,7);
 assert.throws(()=>F.wrap(a));
});
test('Two named inputs survive wrapping and a JSON round trip',()=>{
 const g=F.kernel(),a=F.find(g,'engineer');a.inputs.push({key:'initial',ref:'input.result'});
 F.wrap(a,'w');const s=run(JSON.parse(JSON.stringify(g)));assert.equal(s.result.latency,69);
 assert.deepEqual(s.events.find(e=>e.node==='work').inputs.initial,{latency:130});
});
test('Ancestor cycles fail. Reusing the same workflow in siblings succeeds',()=>{
 const g=F.kernel(),a=F.find(g,'analyst'),b=F.find(g,'engineer');F.wrap(a,'a');F.wrap(b,'b');
 const prev=b.child;b.child=F.copy(a.child);assert.equal(F.validate(g),'');b.child=prev;
 F.wrap(F.find(a.child,'work'),'b');F.wrap(F.find(F.find(a.child,'work').child,'work'),'a');
 assert.match(F.validate(g),/cycle.*a \/ b \/ a/);
});
test('Depth includes root, eight succeeds and nine fails',()=>{
 const g=F.kernel();let a=F.find(g,'validator');
 for(let i=0;i<7;i++){F.wrap(a,'t'+i);a=F.find(a.child,'work')}
 assert.equal(run(g).result.latency,69);F.wrap(a,'t7');assert.match(F.validate(g),/limit/);
});
test('Transient failures reuse the operation and the same round',()=>{
 const g=F.kernel(),a=F.find(g,'validator');a.retries=1;a.failures=1;F.wrap(a);
 const s=run(g);assert.equal(s.result.latency,69);
 const pair=s.events.filter(e=>e.node==='work'&&e.round===1);
 assert.deepEqual(pair.map(e=>e.attempt),[1,2]);assert.deepEqual(pair[0].inputs,pair[1].inputs);
 F.find(a.child,'work').failures=2;assert.equal(run(g).status,'error');
});
test('Approval requires an explicit answer and cannot be applied twice',()=>{
 const g=F.blank();g.nodes[0].next='wait';g.nodes.push(F.node('wait','approval','Review',1,0,'source',{approved:'finish',rejected:'finish'}));
 const s=run(g);assert.equal(s.status,'paused');F.advance(s);assert.ok(s.pending);
 F.approve(s,true);assert.throws(()=>F.approve(s,true));F.advance(s);assert.equal(s.status,'done');
 const r=run(g);F.approve(r,false);F.advance(r);assert.equal(r.status,'stopped');assert.equal(r.result,undefined);
});
test('Isolated parallel arms join exactly once with both named outputs',()=>{
 const g=F.blank();F.parallel(g,'source','p');F.find(g,'finish').inputs[0].ref='pJ.result';
 const s=run(g);assert.equal(s.status,'done');assert.deepEqual(s.result,{left:{message:'Hello'},right:{message:'Hello'}});
 assert.equal(s.events.filter(e=>e.node==='pJ').length,1);F.find(g,'pR').inputs[0].ref='pL.result';assert.match(F.validate(g),/independent/);
});
