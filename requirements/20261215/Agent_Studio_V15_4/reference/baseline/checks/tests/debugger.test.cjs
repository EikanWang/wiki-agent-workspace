const test=require('node:test');
const assert=require('node:assert/strict');
const F=require('../dist/engine.js');
function complete(g){
 const s=F.create(g);
 F.advance(s,false,false,true);
 assert.equal(s.status,'done',s.message);
 return s;
}
test('Kernel stops before committing the 6th validator, then fails and continues',()=>{
 const s=F.create(F.kernel());
 F.advance(s);
 assert.equal(s.location.phase,'before');
 assert.equal(s.location.inputs.data.sample,76);
 assert.equal(s.events.at(-1).node,'profiler');
 assert.equal(s.location.round,6);
 assert.equal(s.events.length,39);
 F.advance(s,true);
 assert.equal(s.events.length,40);
 assert.equal(s.location.output.latency,76);
 assert.deepEqual(s.location.checks.map(a=>a.status),['fail','pass','pass']);
 const first=JSON.stringify(s.events);
 F.advance(s);
 assert.equal(s.status,'done');
 assert.equal(s.result.latency,69);
 assert.equal(s.location.round,7);
 assert.equal(JSON.stringify(s.events.slice(0,40)),first);
});
test('Skill changes are isolated by run and a second pass meets the target',()=>{
 const g=F.kernel(),s=F.create(g);
 F.find(g,'analyst').op='tile';
 F.advance(s,false,false,true);
 assert.equal(s.result.latency,69);
 const b=complete(g);
 assert.equal(b.location.round,6);
 assert.equal(b.result.latency,68);
 assert.equal(b.events.find(e=>e.round===6&&e.node==='validator').checks[0].status,'pass');
});
test('Wiki review blocks draft sources, repeats and sends verified evidence to writer',()=>{
 const s=F.create(F.wiki());
 F.advance(s);
 assert.equal(s.location.node,'writer');
 assert.equal(s.location.round,2);
 assert.equal(s.location.inputs.data.verified,true);
 assert.equal(s.events.some(t=>t.node==='writer'),false);
 F.advance(s);
 assert.equal(s.result.review.supported,true);
 assert.equal(s.result.review.citation,'fixture/ci/C7');
});
test('Nested agent pauses, steps and returns once per invocation',()=>{
 const g=F.kernel(),n=F.find(g,'validator');
 F.wrap(n);g.breaks=[];
 n.child.breaks.push(F.bp('p','work','after','output.latency','=','76'));
 const s=F.create(g);
 F.advance(s);
 assert.equal(s.location.site,'/validator');
 assert.equal(s.location.node,'work');
 assert.equal(s.location.round,6);
 F.advance(s,true);
 assert.equal(s.location.node,'out');
 F.advance(s);
 assert.equal(s.location.node,'validator');
 assert.equal(s.location.checks[0].status,'fail');
 F.advance(s);
 assert.equal(s.events.filter(e=>e.site==='/validator'&&e.node==='work').length,7);
});
test('Missing fields, skips and warning-only failures stay distinct',()=>{
 const g=F.blank();
 g.checks=[F.check('x','finish','missing'),F.check('y','finish','message','=','different',0,'','Warning'),F.check('z','finish','message','exists','',2)];
 const s=F.create(g);
 F.advance(s);
 assert.deepEqual(s.location.checks.map(a=>a.status),['unknown','fail','skipped']);
 assert.equal(s.status,'paused');
 F.advance(s);
 assert.equal(s.status,'done');
 assert.equal(s.location.node,'finish');
 assert.equal(s.missing[0].id,'z');
 g.checks=[g.checks[1]];
 const b=F.create(g);F.advance(b);assert.equal(b.status,'done');
});
test('Stepping through a before-breakpoint never re-hits that visit',()=>{
 const g=F.blank();g.breaks=[F.bp('p','source')];const s=F.create(g);
 F.advance(s,true);assert.equal(s.events.length,0);
 F.advance(s,true);assert.equal(s.events.length,1);
 F.advance(s,true);assert.equal(s.status,'done');assert.equal(s.events.length,2);
});
test('Graph validation rejects broken ports, control cycles, missing feedback and unit errors',()=>{
 for(const change of [
  g=>g.nodes[1].inputs[0].ref='source.missing',
  g=>g.nodes[1].next='input',
  g=>F.find(g,'loop').feedback='gone',
  g=>g.checks[0].unit='ms',
  g=>g.breaks[0].path='output.latency'
 ]){let g=F.kernel();change(g);assert.throws(()=>F.create(g))}
});
test('Editable output projections can feed multiple named inputs',()=>{
 const g=F.blank();g.nodes[0].out.push({key:'text',field:'message'});g.nodes[1].inputs.push({key:'second',ref:'source.text'});
 assert.deepEqual(complete(g).result,{data:{message:'Hello'},second:'Hello'});
});
test('Loop limit, control routing and evidence failure do not silently change a check',()=>{
 const g=F.kernel();F.find(g,'loop').limit=2;
 const s=complete(g);assert.equal(s.result.latency,110);assert.equal(s.missing[0].id,'c1');
 F.find(g,'decision').target='120';
 assert.equal(complete(g).location.round,1);
});
test('Rejected plan recurrence must match the baseline',()=>{
 const a=F.check('x','check','plan','unique'),e={site:'',node:'check',round:1,output:{accepted:false,base:80,plan:'Sync'}};
 assert.equal(F.verdict(a,e,[e]).status,'fail');
 assert.equal(F.verdict(a,{...e,output:{...e.output,base:75}},[e]).status,'pass');
});
