// Exercise the shipped designer's real command handlers and HTML builders.
// DOM bindings are stubbed. This is not a pointer, layout, or browser test.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const F=require('../dist/engine.js');
const source=fs.readFileSync(require.resolve('../dist/designer.js'),'utf8');
function editor(initial=null){
 const target={addEventListener(){}};
 const store={data:initial,getItem(){return this.data},setItem(_,data){if(this.full)throw Error('quota');this.data=data}};
 const code=source.replace('return {enter,replay,get open(){return active}};',[
  'return {handle,update,importGraph,root,graph,selectedNode,available,store:localStorage,',
  "run:(...keys)=>keys.forEach(handle),change:(key,value)=>update({dataset:{bind:key},value}),",
  'get state(){return {s,db,site,selected,notice,saved,sessionOnly,pane,chosen,archive,pinned:pinned(),history,undo,redo}},',
  'html:()=>header()+board()+inspector()+bottom(), rowFor};'
 ].join(''));
 return Function('AgentFlow','app','window','document','location','localStorage','$','esc','icon',code+'\nreturn Designer;')(
  F,target,target,target,{hash:'#replay'},store,()=>null,String,()=>'' );
}

test('Executed and skipped checks retain their field name and a separate Round path',()=>{
 const d=editor();d.run('debug','debug','debug','results');
 assert.match(d.html(),/Validator · R6 · latency ≤ 70 µs/);
 assert.match(d.html(),/Try another Skill/);
 d.run('new');d.root().checks=[F.check('a','finish','message','=','Hello',2)];
 d.run('debug','results');assert.equal(d.state.s.missing.length,1);
 const html=d.html();assert.match(html,/Skipped/);assert.match(html,/R2 · message = Hello/);
 assert.match(html,/Incomplete/);
});
test('A bad saved project never overwrites the original store or hides its storage state',()=>{
 for(const damaged of ['{','{}',JSON.stringify({graphs:[{nodes:[null],checks:[],breaks:[]}],current:0})]){
  const d=editor(damaged);d.change('n.min',5);d.run('new');assert.equal(d.store.data,damaged);
  assert.match(d.html(),/Session only/);assert.equal(d.state.saved,false);
 }
});
test('A second tab cannot clobber a more recent workflow or publish a phantom conversion',()=>{
 const d=editor();d.change('n.min',5);
 const b=editor(d.store.data);b.change('n.min',7);const newer=d.store.data=b.store.data;
 const prior=F.copy(d.root());d.run('wrap');
 assert.equal(d.store.data,newer);assert.deepEqual(d.root(),prior);
 assert.match(d.state.notice,/another tab/);assert.equal(d.state.saved,false);
 d.change('n.min',8);assert.equal(d.store.data,newer);assert.equal(d.selectedNode().min,8);
});
test('A failed test save neither publishes a case nor reports a durable write',()=>{
 const d=editor();d.run('new','debug','reviewTest');
 d.store.full=true;d.run('saveTest');assert.equal(d.state.db.cases.length,0);
 assert.match(d.state.notice,/Save failed/);assert.equal(d.state.pane,'test');
 d.store.full=false;d.run('saveTest');assert.equal(d.state.db.cases.length,1);
});
test('Named outputs on Data are reachable from the panel, update consumers and respect the boundary',()=>{
 const d=editor();d.run('new');assert.match(d.html(),/data-act="outputs:source"/);
 d.run('outputs:source','newout');d.change('out.1.key','text');d.change('out.1.field','message');
 d.run('node:finish');d.change('in.0.ref','source.text');d.run('debug');assert.equal(d.state.s.result,'Hello');
 d.run('kernel','wrap','node:in');assert.doesNotMatch(d.html(),/data-act="outputs:in"/);
});
test('Saving an imported pin detects a different local definition, but ignores caller layout and bindings',()=>{
 const d=editor();d.run('pin');const versioned=F.copy(d.root());
 const moved=F.copy(versioned);F.find(moved,'validator').x=100;
 d.importGraph(moved);assert.equal(d.state.db.graphs.length,3);
 const bad=F.copy(versioned);F.find(bad,'validator').min=99;
 assert.throws(()=>d.importGraph(bad),/pin conflict/i);assert.equal(d.state.db.graphs.length,3);
});
test('Import restores reusable pins in a fresh workspace and rejects conflicting sibling copies atomically',()=>{
 const d=editor();d.run('wrap','savechild','back','use:0');const saved=F.copy(d.root());
 const t=editor(),bad=F.copy(saved);
 F.find(F.find(bad,'validator').child,'work').min=7;
 assert.throws(()=>t.importGraph(bad),/pin conflict/i);
 assert.equal(t.state.db.library.length,0);assert.equal(t.state.db.graphs.length,2);
 t.importGraph(saved);assert.equal(t.state.db.library.length,1);
 assert.equal(t.state.db.library[0].next,'');
 assert.equal(t.state.db.library[0].inputs[0].ref,'');
});
test('Opening a historical run from a nested draft restores that draft selection on return',()=>{
 const d=editor();d.run('new','debug','kernel','wrap');
 const {selected,site}=d.state;
 d.run('run:1');assert.equal(d.state.archive,true);assert.equal(d.root().name,'New workflow');
 d.run('draft');assert.equal(d.state.site,site);assert.equal(d.state.selected,selected);
 assert.equal(d.selectedNode().op,'validate');assert.equal(d.state.archive,false);
});
test('Undoing conversion restores the original leaf after archive review',()=>{
 const d=editor();d.run('new','debug','reviewTest','saveTest','kernel','wrap','test:0');
 assert.equal(d.state.archive,true);d.run('draft');assert.equal(d.state.site,'/validator');
 d.run('undo');assert.equal(d.state.site,'');assert.equal(d.selectedNode().op,'validate');
});


test('Deleting a producer never silently substitutes an unrelated input for a projected output',()=>{
 const d=editor();d.run('new','add:agent','feednext');
 const producer=d.state.selected;
 d.change('out.0.field','message');
 const before=F.copy(d.root());d.run('delete');
 assert.deepEqual(d.root(),before);assert.match(d.state.notice,/Rebind/);
 d.run('node:finish');d.change('in.0.ref','source.result');
 d.run('node:'+producer,'delete');assert.deepEqual(d.root(),F.blank());
});
test('Parallel removal preserves attached consumers until the user chooses a replacement source',()=>{
 const d=editor();d.run('new','add:parallel');const fork=d.selectedNode();
 d.run('node:finish');d.change('in.0.ref',fork.join+'.result');
 d.run('node:'+fork.id);const before=F.copy(d.root());
 d.run('delete');assert.deepEqual(d.root(),before);assert.match(d.state.notice,/Rebind/);
});
test('Add field refuses to normalize duplicate JSON names and keeps the draft recoverable',()=>{
 const d=editor();d.run('new');
 d.change('n.value','{"x":1,"\\u0078":2}');d.run('field');
 assert.equal(d.selectedNode().value,'{"x":1,"\\u0078":2}');assert.match(d.state.notice,/unique/);
 const t=editor(d.store.data);assert.equal(t.root().nodes[0].value,d.selectedNode().value);
});
test('Saving two different revisions and adopting one keeps the visible call-specific input reference',()=>{
 const d=editor();d.run('pin');const original=d.selectedNode().inputs[0].ref;
 d.change('n.min',9);d.run('pin');assert.equal(d.selectedNode().pin.revision,2);
 d.run('adopt:1');assert.equal(d.selectedNode().min,3);assert.equal(d.selectedNode().inputs[0].ref,original);
});


test('Approval identifies the pending child even after selection moves to its caller',()=>{
 const d=editor();d.run('new','add:agent','wrap','add:approval','debug');
 const {request,site}=d.state.s.pending;
 d.run('root');const h=d.html();
 assert.match(h,/Review pending inputs/);assert.ok(h.includes('Request '+request));
 assert.ok(h.includes(site+' · Invocation 2 · R1 / R1'));
 d.run('accept:'+request);assert.equal(d.state.s.status,'done');
 assert.doesNotMatch(d.html(),/Review pending inputs/);
});

