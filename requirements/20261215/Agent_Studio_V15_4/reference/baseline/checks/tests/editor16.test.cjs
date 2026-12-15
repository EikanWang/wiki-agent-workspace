// Exercise the shipped designer's real command handlers and HTML builders.
// DOM bindings are stubbed. This is not a pointer, layout, or browser test.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const F=require('../dist/engine.js');
const source=fs.readFileSync(require.resolve('../dist/designer.js'),'utf8');
function editor(){
 const target={addEventListener(){}};
 const store={data:null,getItem(){return this.data},setItem(_,data){if(this.full)throw Error('quota');this.data=data}};
 const code=source.replace('return {enter,replay,get open(){return active}};',[
  'return {handle,update,root,graph,selectedNode,available,store:localStorage,',
  "run:(...keys)=>keys.forEach(handle),change:(key,value)=>update({dataset:{bind:key},value}),",
  'get state(){return {s,db,site,selected,notice,pane,chosen,archive,pinned:pinned(),history,undo,redo}},',
  'html:()=>header()+board()+inspector()+bottom(), rowFor};'
 ].join(''));
 return Function('AgentFlow','app','window','document','location','localStorage','$','esc','icon',code+'\nreturn Designer;')(
  F,target,target,target,{hash:'#replay'},store,()=>null,String,()=>'' );
}
test('Convert preserves edited settings, selection and IDs across undo / redo. Failed writes leave the draft and redo intact.',()=>{
 const d=editor();
 d.change('n.min',4);const before=F.copy(d.root());
 d.run('wrap');const converted=F.copy(d.root());
 assert.equal(d.state.site,'/validator');assert.equal(d.state.selected,'work');assert.equal(d.selectedNode().min,4);
 assert.match(d.html(),/Add Node/);
 d.run('undo');assert.deepEqual(d.root(),before);assert.equal(d.state.selected,'validator');
 d.store.full=true;d.run('wrap');
 assert.match(d.state.notice,/Save failed/);assert.deepEqual(d.root(),before);assert.equal(d.state.redo.length,1);
 d.change('n.min',8);const unsaved=F.copy(d.root());d.run('wrap');assert.deepEqual(d.root(),unsaved);
 d.store.full=false;d.run('undo');assert.deepEqual(d.root(),before);
 d.run('wrap');const saved=F.copy(d.root());d.run('undo','redo');
 assert.deepEqual(d.root(),saved);assert.equal(d.state.selected,'work');assert.notDeepEqual(saved,converted);
});
test('Save, reuse, edit, adopt and roll back one workflow call. Sibling pins stay unchanged.',()=>{
 const d=editor();d.run('wrap','savechild');const v1=F.copy(d.available()[0]);
 assert.equal(v1.pin.revision,1);assert.equal(d.state.selected,'work');assert.equal(F.find(d.root(),'validator').draft,undefined);
 d.run('use:0');assert.match(d.state.notice,/cycle/);assert.equal(d.graph().nodes.length,3);
 d.run('back','use:0');const sibling=d.state.selected;
 assert.equal(F.validate(d.root()),'');
 d.run('inside');d.change('n.min',6);d.run('savechild','back');
 assert.equal(d.selectedNode().pin.revision,2);assert.deepEqual(d.available()[1],v1);
 d.run('node:validator','adopt:2');assert.equal(F.find(d.selectedNode().child,'work').min,6);
 d.run('node:analyst');d.change('n.name','Keep me');
 d.run('node:validator','adopt:1');
 assert.equal(F.find(d.selectedNode().child,'work').min,3);
 assert.equal(F.find(d.root(),'analyst').name,'Keep me');assert.equal(F.find(d.root(),sibling).pin.revision,2);
});
test('Failed version saves publish no library entry. Undo of successful publication retains independently saved versions.',()=>{
 const d=editor();d.run('wrap');const before=F.copy(d.root());
 d.store.full=true;d.run('savechild');assert.deepEqual(d.root(),before);assert.equal(d.state.db.library.length,0);
 d.store.full=false;d.run('savechild','undo');assert.deepEqual(d.root(),before);assert.equal(d.state.db.library.length,1);
 d.run('redo');assert.equal(d.state.site,'/validator');assert.equal(d.state.selected,'work');
});
test('An earlier trace stops later assertions, outputs and run verdicts appearing. Latest restores the same suspended operation.',()=>{
 const d=editor();d.run('debug');const pause=d.state.s.location;
 assert.equal(pause.phase,'before');d.run('event:0','runs');assert.equal(d.state.pinned,true);
 assert.equal(d.rowFor('validator'),undefined);
 assert.match(d.html(),/Through #1/);const graph=F.copy(d.root());
 d.run('toggle:validator');assert.deepEqual(d.root(),graph);
 d.run('debug');assert.equal(d.state.pinned,false);assert.equal(d.state.s.location,pause);
 d.run('debug','debug');assert.equal(d.state.s.status,'done');
 d.run('debug','stop','run:1','event:0','draft');assert.equal(d.state.archive,false);assert.equal(d.state.pinned,false);
});
test('A before-breakpoint cannot approve a request. Pending, stale and accepted decisions are distinct.',()=>{
 const d=editor();d.run('new','add:approval');const id=d.state.selected;
 d.run('toggle:'+id,'debug');const s=d.state.s;
 assert.equal(s.location.phase,'before');assert.ok(!s.pending);assert.doesNotMatch(d.html(),/data-act="accept:/);
 d.run('debug');assert.ok(s.pending);const request=s.pending.request;
 assert.match(d.html(),/Awaiting approval/);d.run('accept:expired','debug');assert.ok(s.pending);
 d.run('accept:'+request);assert.equal(s.status,'done');assert.equal(s.events.filter(e=>e.node===id).length,1);
 d.run('debug','debug','stop');assert.equal(d.state.s.pending,null);
});
test('An invalid live breakpoint leaves the draft and paused engine unchanged',()=>{
 const d=editor();d.run('debug','setbp');const before=F.copy(d.root().breaks);
 d.change('a.path','output.latency');assert.deepEqual(d.root().breaks,before);
 assert.deepEqual(d.state.s.g.breaks,before);assert.match(d.state.notice,/After/i);
});
test('Adding data provides a constant without a control route. A parallel insert respects the selected branch.',()=>{
 const d=editor();d.run('new','add:agent','add:data');
 assert.equal(F.validate(d.root()),'');d.run('debug');assert.equal(d.state.s.status,'done');
 d.run('kernel','node:branch','palette');d.change('insertRoute','no');d.run('add:parallel');
 assert.equal(F.find(d.root(),'branch').yes,'end');assert.equal(F.find(d.root(),'branch').no,d.state.selected);
 assert.equal(F.validate(d.root()),'');
});
test('A second inner iteration never inherits displayed nodes from the first one. A partial child stops its caller.',()=>{
 const d=editor();d.run('new','add:agent','feednext','wrap','add:loop');
 d.change('n.limit',2);const loop=d.state.selected;
 assert.equal(F.validate(d.root()),'');
 d.run('debug');const s=d.state.s;
 assert.equal(s.outcome,'partial');assert.equal(s.result,undefined);
 const work=s.events.filter(e=>e.node==='work');
 assert.equal(work.length,2);
 d.run('event:'+work[1].index);
 assert.deepEqual(d.rowFor('work').path,[1,2]);assert.equal(d.rowFor(loop),undefined);
 d.run('event:'+work[0].index);
 assert.deepEqual(d.rowFor('work').path,[1,1]);assert.match(d.html(),/R1 \/ R1/);
});
test('Removing a Parallel group restores its caller route. An arm cannot be deleted alone.',()=>{
 const d=editor();d.run('new','add:parallel');const fork=d.selectedNode();
 d.run('node:'+fork.left,'delete');assert.equal(d.root().nodes.length,6);
 d.run('node:'+fork.id,'delete');assert.deepEqual(d.root(),F.blank());
 d.run('undo');assert.equal(F.validate(d.root()),'');
});
test('Renaming an output preserves its references. Connect can target a non-first port.',()=>{
 const d=editor();d.run('new','add:agent','feednext');const agent=d.state.selected;
 d.change('out.0.key','message');assert.equal(F.find(d.root(),'finish').inputs[0].ref,agent+'.message');
 d.run('node:finish','port','node:source','connect','tile:finish','replace:0:1');
 assert.equal(d.selectedNode().inputs[0].ref,agent+'.message');
 assert.equal(d.selectedNode().inputs[1].ref,'source.result');assert.equal(F.validate(d.root()),'');
});

test('Reject remains a terminal decision after inserting sequential and parallel work on the approval path',()=>{
 for (const kind of ['agent','parallel']){
  const d=editor();d.run('new','add:approval');const key=d.state.selected;
  const h=d.html();assert.match(h,/selected>Stop on rejection/);assert.doesNotMatch(h,/· rejected ·/);
  d.run('add:'+kind);let a=F.find(d.graph(),key);assert.equal(a.approved,a.rejected,kind);
  assert.equal(F.validate(d.root()),'',kind);
  d.run('debug');const s=d.state.s;
  d.run('decline:'+s.pending.request);assert.equal(s.status,'stopped');
  assert.equal(s.message,'Approval rejected');assert.equal(s.events.at(-1).node,key);assert.equal(s.events.at(-1).to,'');
 }
});
test('Explicit rejection routing survives approved edits and is visible only for a distinct route',()=>{
 const d=editor();d.run('new','add:approval');const key=d.state.selected;
 const before=d.selectedNode().approved;
 d.change('insertRoute','rejected');d.run('add:agent');const alt=d.state.selected;
 let a=F.find(d.graph(),key);assert.equal(a.approved,before);assert.equal(a.rejected,alt);assert.match(d.html(),/· rejected ·/);
 d.run('node:'+key);d.change('insertRoute','approved');d.run('add:agent');a=F.find(d.graph(),key);
 assert.equal(a.rejected,alt);assert.notEqual(a.approved,before);
 d.run('debug');const s=d.state.s;d.run('decline:'+s.pending.request);assert.equal(s.status,'done');
 assert.ok(s.events.some(e=>e.node===alt));assert.equal(s.events.some(e=>e.node===a.approved),false);
});

test('New and duplicate workflows can be distinguished without relabeling existing graphs',()=>{
 const d=editor();d.run('new');const name=d.root().name;
 d.run('new');assert.notEqual(d.root().name,name);
 assert.match(d.html(),/Go to workflow root/);
 d.change('g.name',name);assert.ok(d.html().includes(name+' · #'));
});
