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
  'lines:wires,checkLog:dockContents,html:()=>header()+board()+inspector()+bottom(), rowFor};'
 ].join(''));
 return Function('AgentFlow','app','window','document','location','localStorage','$','esc','icon',code+'\nreturn Designer;')(
  F,target,target,target,{hash:'#replay'},store,()=>null,String,()=>'' );
}

test('Removing a Loop takes its exit and cannot introduce a direct cycle',()=>{
 const d=editor();d.run('node:loop','delete');
 assert.equal(F.find(d.root(),'branch').no,'end');
 assert.ok(!F.validate(d.root()));
 d.run('undo');assert.deepEqual(d.root(),F.kernel());
});
test('Distinct branch destinations require explicit reconnection before removal',()=>{
 const d=editor();d.run('node:branch','delete');
 assert.deepEqual(d.root(),F.kernel());assert.match(d.state.notice,/destinations/i);
});
test('An inserted Loop before Return can repeat the converted original step',()=>{
 const d=editor();d.run('new','add:agent','wrap','node:out','add:loop');
 assert.equal(d.selectedNode().repeat,'work');assert.ok(!F.validate(d.root()),F.validate(d.root()));
 d.run('debug');assert.equal(d.state.s.outcome,'partial');
});
test('Switching drafts preserves nested selection and independent undo stacks',()=>{
 const d=editor();d.run('wrap');d.change('n.name','Local child');d.run('new');d.change('g.name','Another draft');
 d.change('pick','0');assert.equal(d.state.site,'/validator');assert.equal(d.selectedNode().name,'Local child');
 d.run('undo');assert.equal(d.selectedNode().name,'Validator');d.run('undo');assert.deepEqual(d.root(),F.kernel());
 d.change('pick','2');assert.equal(d.root().name,'Another draft');d.run('undo');assert.deepEqual(d.root(),F.blank());
});
test('A cursor inside a child lets the user reopen the unfinished caller without moving forward',()=>{
 const d=editor();d.run('wrap','debug');
 const event=d.state.s.events.find(e=>e.site==='/validator');assert.ok(event);
 d.run('event:'+event.index,'root','tile:validator');
 assert.match(d.html(),/data-act="inside"/);
 d.run('inside');assert.equal(d.state.site,'/validator');assert.ok(d.state.pinned);
 assert.equal(d.rowFor('work').index,event.index);
});
test('The output inspector separately identifies lossless Return bindings',()=>{
 const d=editor();d.run('wrap','outputs:work');assert.match(d.html(),/Original result · Return/);
});
test('Renaming an input migrates exact breakpoint paths without matching similarly named ports',()=>{
 const d=editor();d.run('new','add:agent');const n=d.selectedNode();
 d.root().breaks.push(F.bp('first',n.id,'before','inputs.data.message','=','Hello'),F.bp('other',n.id,'before','inputs.database.message','=','Hello'));
 d.change('in.0.key','payload');assert.deepEqual(d.root().breaks.map(b=>b.path),['inputs.payload.message','inputs.database.message']);
 d.root().breaks.pop();d.run('debug');assert.equal(d.state.s.location.breakpoint.id,'first');
});
test('Skipped and unknown checks remain visible on the exact event, independent of the run outcome',()=>{
 for(const [path,round,label] of [['missing',0,'Unknown'],['message',2,'Skipped']]){
  const d=editor();d.run('new');d.root().checks.push(F.check('check','finish',path,'exists','',round));d.run('debug','event:1','results');
  const html=d.html();assert.match(html,new RegExp('fverdict '+label.toLowerCase()));
  assert.ok(d.checkLog().includes(label));assert.doesNotMatch(html,/class="fport ffail"/);
 }
});
test('A warning that never applies does not yield a Passed result',()=>{
 const d=editor();d.run('new');d.root().checks.push(F.check('a','finish','message','exists','',2,'','Warning'));
 d.run('debug');assert.match(d.html(),/Warnings/);assert.doesNotMatch(d.html(),/>Passed</);
});
test('Shared branch routes and implicit reject-stop approvals have truthful labels',()=>{
 const d=editor();d.run('new','add:condition');
 assert.match(d.lines(),/True \/ False/);d.run('new','add:approval');
 assert.match(d.lines(),/Approve/);assert.match(d.html(),/Reject.*stop/i);
});
test('A completed parallel pair illuminates both dispatches and both Join paths',()=>{
 const d=editor();d.run('new','add:parallel','debug');assert.equal(d.state.s.status,'done');
 d.change('layer','Control');assert.equal((d.lines().match(/stroke-width="3"/g)||[]).length,6);
});
test('The Join editor lists only the matching producer and cannot create an invalid optional third arm',()=>{
 const d=editor();d.run('new','add:parallel');const f=d.selectedNode();
 d.run('node:'+f.join);const html=d.html();
 assert.doesNotMatch(html,/data-act="port"|data-act="removein:|data-bind="in\.[01]\.optional"/);
 const left=html.split('data-bind="in.0.ref"')[1].split('</select>')[0];
 assert.ok(left.includes(f.left+'.result'));assert.ok(!left.includes(f.right+'.result'));
 d.run('node:'+f.left,'connect','tile:'+f.join);
 assert.match(d.html(),/data-act="replace:0:0"/);
 assert.doesNotMatch(d.html(),/data-act="replace:0:1"|data-act="wiredata:|data-act="wire:/);
});
test('A reject-stop approval link is labeled Stop instead of implying an alternate destination',()=>{
 const d=editor();d.run('new','add:approval','connect','tile:finish');
 assert.match(d.html(),/Stop on rejection/);assert.doesNotMatch(d.html(),/Reject · Result/);
});
test('A retry attempt produces no assertion preview before a committed output',()=>{
 const d=editor();d.run('new','add:agent');const id=d.state.selected;d.change('n.failures',1);d.change('n.retries',1);
 d.root().checks.push(F.check('c',id,'message','exists'));d.run('step','step');
 assert.equal(d.state.s.location.phase,'attempt');d.run('nodechecks:'+id);
 assert.doesNotMatch(d.html(),/Missing · unknown/);
});
