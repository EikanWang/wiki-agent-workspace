// Run the shipping handlers directly. Synthetic pointer events exercise drag
// transaction boundaries with a stub DOM and do not test pixel rendering.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const F=require('../dist/engine.js');
const source=fs.readFileSync(require.resolve('../dist/designer.js'),'utf8');
function editor(initial=null){
 const events={},target={addEventListener(k,f){events[k]=f}};
 const store={data:initial,getItem(){return this.data},setItem(_,data){if(this.full)throw Error('quota');this.data=data}};
 const el={style:{},dataset:{scale:1},clientWidth:950,clientHeight:600,querySelector(k){return k==='svg'?{}:null}};
 let pointer=false;
 const code=source.replace('return {enter,replay,get open(){return active}};',[
  'return {handle,update,importGraph,root,graph,selectedNode,available,store:localStorage,',
  "run:(...keys)=>keys.forEach(handle),change:(key,value)=>update({dataset:{bind:key},value}),",
  'activate:flag=>active=flag,get state(){return {s,db,site,selected,notice,saved,pane,zoom,connect,history,undo,redo,pinned:pinned(),archive,chosen}},',
  'summary,display,lines:wires,html:()=>header()+board()+inspector()+bottom(),rowFor};'
 ].join(''));
 const d=Function('AgentFlow','app','window','document','location','localStorage','$','esc','icon',code+'\nreturn Designer;')(
  F,target,target,target,{hash:'#replay'},store,()=>pointer?el:null,String,()=>'' );
 d.drag=(id,action='pointerup',dx=50)=>{
  pointer=true;d.activate(true);
  const n={parentElement:{dataset:{id}},setPointerCapture(){}};
  events.pointerdown({button:0,pointerId:1,clientX:50,clientY:50,target:{closest(){return n}}});
  events.pointermove({pointerId:1,clientX:50+dx,clientY:50});
  if(action==='escape'){d.escape();events.pointerup({pointerId:1})}
  else events[action]({pointerId:1});
  pointer=false;d.activate(false);
 };
 d.escape=()=>{
  const prior=pointer;pointer=true;d.activate(true);
  events.keydown({key:'Escape',target:{matches:()=>false},preventDefault(){},stopImmediatePropagation(){}});
  pointer=prior;d.activate(false);
 };
 return d;
}
test('An earlier event cannot interrupt a paused run or let Restart replace the pinned invocation',()=>{
 for(const action of ['stop','restart','new']){
  const d=editor();d.run('debug','event:0');
  const before=d.state.s;assert.equal(before.status,'paused');assert.ok(d.state.pinned);
  d.run(action);assert.ok(d.state.s===before);assert.equal(before.status,'paused');
  assert.doesNotMatch(d.html(),/data-act="stop"|data-act="restart"/);
  d.run('debug');assert.ok(!d.state.pinned);assert.equal(before.status,'paused');
 }
});
test('Switching the picker from a pinned approval keeps the same pending request',()=>{
 const d=editor();d.run('new','add:approval','debug','event:0');const prior=d.state.s.pending;
 assert.ok(prior);d.change('pick','0');assert.ok(d.state.s?.pending===prior);
 assert.ok(d.state.pinned);d.run('debug','accept:'+prior.request);assert.equal(d.state.s.status,'done');
});
test('Caller breadcrumbs preserve the exact selected call and viewport at every level',()=>{
 const d=editor();d.run('new','add:agent','add:agent');const id=d.state.selected;
 d.run('plus','wrap','add:agent');const sub=d.state.selected;
 d.run('minus','wrap','up:1');assert.equal(d.state.selected,sub);assert.equal(d.state.zoom,1/1.15);
 d.run('root');assert.equal(d.state.selected,id);assert.equal(d.state.zoom,1.15);
});
test('A single projected output is a valid source when inserting a step before a raw Return',()=>{
 const d=editor();d.run('new','add:agent');d.change('out.0.field','message');
 d.run('wrap','node:out','add:agent');assert.equal(d.selectedNode().inputs[0].ref,'work.result');
 assert.equal(F.find(d.graph(),'out').inputs[0].ref,'work.@');assert.ok(!F.validate(d.root()));
 d.run('debug');assert.equal(d.state.s.status,'done');
});
test('Choosing Result on a Return never silently creates a disconnected original boundary',()=>{
 const d=editor();d.run('new','node:finish');const before=JSON.stringify(d.root());
 d.run('add:end');assert.equal(JSON.stringify(d.root()),before);assert.ok(d.state.notice);
});
test('Data labels preserve arbitrary JSON without inventing measurements, verification or domain meanings',()=>{
 for(const v of [{verified:'false'},{supported:false},{sample:'tomorrow'},{plan:{task:'prove'}},{latency:'later'},{candidate:'agent'},{data:{build:45}}]){
  const d=editor();d.run('new');d.change('n.value',JSON.stringify(v));const n=d.selectedNode();d.run('debug');
  const e=d.state.s.events[0];assert.deepEqual(e.output,v);assert.equal(d.summary(n,e),JSON.stringify(v));
  assert.doesNotMatch(d.html(),/later µs|tomorrow µs|agent µs/);
 }
});
test('Small nonzero readings retain their exact JSON number in debugger labels',()=>{
 const d=editor();for(const n of [0.0000001,-0.000001,1.0000001])assert.equal(Number(d.display(n)),n);
});
test('Matched Parallel paths are read-only in both Design and Connect',()=>{
 const d=editor();d.run('new','add:parallel');const f=d.selectedNode();
 assert.doesNotMatch(d.html(),/data-bind="n\.(left|right)"/);
 d.run('node:'+f.left);assert.doesNotMatch(d.html(),/data-bind="n\.next"/);
 d.run('connect','tile:finish');assert.doesNotMatch(d.html(),/data-act="wire:/);
 d.run('wire:next');assert.equal(F.find(d.root(),f.left).next,f.join);
 d.run('node:'+f.id);d.change('n.left','finish');assert.equal(F.find(d.root(),f.id).left,f.left);assert.ok(!F.validate(d.root()));
});
test('Only a Parallel entry can be targeted by ordinary control edges',()=>{
 const d=editor();d.run('new','add:parallel');const f=d.selectedNode();
 d.run('node:'+d.root().start);const select=d.html().split('data-bind="n.next"')[1].split('</select>')[0];
 assert.ok(select.includes(f.id));for(const id of [f.left,f.right,f.join])assert.ok(!select.includes(id));
 d.run('connect','tile:'+f.right);assert.doesNotMatch(d.html(),/data-act="wire:/);
 d.run('wire:next');assert.ok(!F.validate(d.root()));
});
test('Outdated round selections never crash or change the chosen round',()=>{
 const d=editor();d.run('round:4');assert.equal(d.state.chosen,0);
 d.run('debug');const prev=d.state.chosen;d.run('round:237');assert.equal(d.state.chosen,prev);
});
test('Unpublished partial results do not become live assertion previews',()=>{
 const d=editor();d.run('new','add:agent');const id=d.state.selected;
 d.root().checks.push(F.check('proof',id,'message','exists'));
 d.run('wrap','add:loop');d.change('n.limit',1);d.run('debug');
 assert.equal(d.state.s.location.route,'partial');d.run('nodechecks:'+id);
 assert.doesNotMatch(d.html(),/R1 · [^<>]+ · (pass|fail|unknown)/);
});
test('The active draft keeps its own caller viewport after exploring an archived composite',()=>{
 const d=editor();d.run('new','add:agent','wrap','debug','reviewTest','saveTest');
 const id=d.root().nodes.find(n=>n.child).id;
 d.run('node:'+id,'plus','inside','test:0');assert.ok(d.state.archive);
 d.run('tile:'+id,'inside','draft','back');assert.equal(d.state.selected,id);assert.equal(d.state.zoom,1.15);
});
test('Local source choices disambiguate same-name agents and projects before first use',()=>{
 const d=editor();d.run('new','add:agent');const id=d.state.selected;
 d.change('n.name','Repeated');d.run('dup');const id2=d.state.selected;
 d.change('n.name','Repeated');d.run('copy');d.change('g.name','New workflow');d.run('library');
 const buttons=[...d.html().matchAll(/data-act="use:\d+"[^>]*>(.*?)<\/button>/g)].map(m=>m[1]).filter(t=>t.includes('Repeated'));
 assert.equal(buttons.length,4);assert.equal(new Set(buttons).size,4);assert.ok(buttons.some(t=>t.includes(id))&&buttons.some(t=>t.includes(id2)));
});
test('User constants and workflow callers retain independent version contracts',()=>{
 const d=editor();d.run('new','add:agent','wrap','savechild','back');
 const before=F.copy(d.selectedNode()),library=F.copy(d.state.db.library);assert.ok(before.pin);
 d.run('add:data');const data=d.selectedNode();assert.equal(data.k,'data');
 const after=F.find(d.root(),before.id);assert.deepEqual(after.inputs,before.inputs);assert.ok(!after.draft);
 assert.deepEqual(d.state.db.library,library);d.run('undo');assert.deepEqual(d.selectedNode(),before);
});
test('Inspection explains a skipped pause when the optional predicate is unavailable',()=>{
 const d=editor();d.run('new','add:agent');const id=d.state.selected;
 d.selectedNode().inputs.push({key:'memo',ref:'',optional:true});
 d.root().breaks.push(F.bp('hidden',id,'before','inputs.memo','exists'));
 d.run('debug','tile:'+id);assert.equal(d.state.s.status,'done');
 assert.match(d.html(),/Breakpoint hidden · before condition unknown/);
});
test('A failed nested step has its own location with no implication of committed data',()=>{
 const d=editor();d.run('new','add:agent');const id=d.state.selected;d.change('n.op','profile');d.run('wrap','debug');
 assert.equal(d.state.s.status,'error');assert.equal(d.state.site,'/'+id);
 assert.match(d.html(),/Step failed before publication/);assert.doesNotMatch(d.html(),/<strong>Published ports<\/strong>/);
});
