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
  'activate:flag=>active=flag,get state(){return {s,db,site,selected,notice,saved,pane,zoom,connect,history,undo,redo}},',
  'lines:wires,html:()=>header()+board()+inspector()+bottom(),rowFor};'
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
test('A local Agent retains provider metadata and arbitrary source configuration on first capture and conversion',()=>{
 const d=editor(),leaf=d.selectedNode();
 Object.assign(leaf,{model:'Model Z',source:{provider:'local',revision:15},role:'Reviewer',prompt:'Check each claim',retries:2,ext:{opaque:true}});
 const expected=F.copy(leaf),i=d.available().findIndex(a=>a.id===leaf.id);d.run('use:'+i);
 const captured=d.selectedNode();
 for(const key of ['source','model','role','prompt','retries','ext'])assert.deepEqual(captured[key],expected[key]);
 assert.deepEqual(d.state.db.library.at(-1).source,expected.source);
 d.run('wrap');assert.equal(d.state.selected,'work');assert.match(d.html(),/Model Z/);
 assert.deepEqual(d.selectedNode().source,expected.source);
});
test('Adoption rejects input unit drift even if the port name and cardinality agree',()=>{
 const d=editor();d.selectedNode().inputs[0].unit='ms';d.run('pin');
 d.selectedNode().inputs[0].unit='µs';d.run('pin');const before=F.copy(d.root());
 d.run('adopt:1');assert.deepEqual(d.root(),before);assert.match(d.state.notice,/ports/);
});
test('Port metadata order alone is not an incompatibility and caller wiring is preserved',()=>{
 const d=editor();d.run('pin');const original=d.selectedNode().inputs[0].ref;
 d.selectedNode().out=[{field:'',key:'result'}];d.change('n.min',8);d.run('pin','adopt:1');
 assert.equal(d.selectedNode().min,3);assert.equal(d.selectedNode().inputs[0].ref,original);
});
test('Insert a two-input saved Agent at a raw Return by matching the original named outputs',()=>{
 const d=editor();d.run('new','add:agent','port');d.change('in.0.key','left');d.change('in.1.key','right');
 d.change('in.1.ref','source.result');d.change('n.op','merge');d.run('pin');
 d.run('new','add:agent','feednext','newout');const owner=d.state.selected;
 d.change('n.op','merge');d.change('out.0.key','right');d.change('out.0.field','data.message');
 d.change('out.1.key','left');d.change('out.1.field','data.message');d.run('wrap','node:out','use:0');
 assert.deepEqual(d.selectedNode().inputs.map(x=>x.ref),['work.left','work.right']);
 assert.equal(F.find(d.graph(),'out').inputs[0].ref,'work.@');
 assert.deepEqual(F.find(d.root(),owner).out.map(o=>o.key),['right','left']);
 assert.equal(F.validate(d.root()),'');
 d.run('debug');assert.equal(d.state.s.result,'Hello');
});
test('Repeated sites retain distinguishable source labels for both named and raw bindings',()=>{
 const d=editor();d.run('new','add:agent','pin');const first=d.state.selected;
 d.run('use:0');const second=d.state.selected;d.run('node:finish');
 const opts=Object.fromEntries([...d.html().matchAll(/<option value="([^"]+)"[^>]*>([^<]*)<\/option>/g)].map(m=>[m[1],m[2]]));
 for(const port of ['result','@'])assert.notEqual(opts[first+'.'+port],opts[second+'.'+port]);
});
test('Two ports between the same nodes draw distinct data links with both endpoint names',()=>{
 const d=editor();d.run('new','add:agent','port');d.change('in.1.ref','source.result');d.change('layer','Data');
 const lines=[...d.lines().matchAll(/<path d="([^"]+)" [^>]*><title>([^<]*)<\/title>/g)].filter(m=>m[2].includes('Agent'));
 assert.equal(lines.length,2);assert.notEqual(lines[0][1],lines[1][1]);
 assert.match(lines[0][2],/result.*data/);assert.match(lines[1][2],/result.*input2/);
});
test('Cancellation restores the drag origin and preserves redo, storage and undo history',()=>{
 const d=editor();d.change('n.min',7);d.run('undo');
 const before=d.store.data,original=F.copy(d.root());d.drag('validator','pointercancel');
 assert.deepEqual(d.root(),original);assert.equal(d.store.data,before);assert.equal(d.state.undo.length,0);
 d.run('redo');assert.equal(d.selectedNode().min,7);
});
test('Escape abandons a drag before the later pointer-up without a phantom undo',()=>{
 const d=editor();d.drag('validator','escape');assert.deepEqual(d.root(),F.kernel());assert.equal(d.state.undo.length,0);
});
test('Layout undo and redo preserve the exact paused operation and active run',()=>{
 const d=editor();d.run('debug');const live=d.state.s,at=live.location,base=F.find(d.root(),'validator').x;
 d.drag('validator');assert.notEqual(F.find(d.root(),'validator').x,base);
 d.run('undo');assert.equal(F.find(d.root(),'validator').x,base);assert.equal(d.state.s,live);
 d.run('redo');assert.notEqual(F.find(d.root(),'validator').x,base);
 assert.equal(d.state.s,live);assert.equal(live.status,'paused');assert.equal(live.location,at);
});
test('Escape cancels a connection with the same source focus as Cancel',()=>{
 const d=editor();d.run('connect','tile:branch');assert.equal(d.state.pane,'wire');d.escape();
 assert.equal(d.state.selected,'validator');assert.equal(d.state.connect,'');
});
test('Failed first capture cannot leave a false published pin or erase the redo stack',()=>{
 const d=editor();d.run('new');d.change('g.name','Temporary');d.run('undo','palette','library');
 const before=F.copy(d.root()),stored=d.store.data;d.store.full=true;d.run('use:0');
 assert.equal(d.state.db.library.length,0);assert.deepEqual(d.root(),before);
 assert.equal(d.store.data,stored);assert.equal(d.state.pane,'library');assert.match(d.state.notice,/Save failed/);
 d.store.full=false;d.run('redo');assert.equal(d.root().name,'Temporary');
});
test('The converted caller shows its own effective projections and distinguishes absent, null, false and zero',()=>{
 const d=editor();d.run('new');d.change('n.value','{"p":null,"q":false,"x":0}');
 d.run('add:agent');const id=d.state.selected;
 for(const [j,[key,field]] of [['none','p'],['flag','q'],['count','x'],['absent','y']].entries()){
  if(j)d.run('newout');d.change('out.'+j+'.key',key);d.change('out.'+j+'.field',field);
 }
 d.run('wrap','debug');const call=d.state.s.events.find(e=>e.node===id);assert.ok(call);
 d.run('event:'+call.index);const html=d.html();
 for(const [key,val] of [['none','null'],['flag','false'],['count','0'],['absent','Missing']])assert.ok(html.includes(key+' → '+val),key);
});
test('A failed invocation attempt is explicitly labeled and never displayed as a published port',()=>{
 const d=editor();d.run('new','add:agent');d.change('n.failures',1);d.run('debug');
 assert.equal(d.state.s.location.phase,'attempt');
 assert.match(d.html(),/Attempt error/);assert.doesNotMatch(d.html(),/<strong>Output<\/strong>|<strong>Published ports<\/strong>/);
});
test('A child partial return is inspectable without implying that the caller published it',()=>{
 const d=editor();d.run('new','add:agent','wrap','add:loop');d.change('n.limit',1);d.run('debug');
 assert.equal(d.state.s.location.route,'partial');
 assert.match(d.html(),/Partial child return/);assert.doesNotMatch(d.html(),/<strong>Published ports<\/strong>/);
});
