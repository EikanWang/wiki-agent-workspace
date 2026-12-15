// Regression checks for guide defaults, navigation and form state.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const read=f=>fs.readFileSync('../pages/'+f,'utf8');
const code=read('guide.js'),state={},handlers={};
const el=id=>state[id]??={id,innerHTML:'',value:'',style:{},children:[],querySelector(){return null},setAttribute(){}};
const doc={getElementById:el,body:{dataset:{page:'D01'},classList:{remove(){}}},addEventListener(k,fn){handlers[k]=fn},querySelectorAll:s=>s==='[data-bit]:checked'?[...el('aux').innerHTML.matchAll(/data-bit="(\d)" checked/g)].map(m=>({dataset:{bit:m[1]}})):[]};
let a=el('aux'),content='';
Object.defineProperty(a,'innerHTML',{get:()=>content,set:h=>{
 content=h;el('unchanged').value='2';for(const n of ['alias','receipt','denied','ciReview','finalReview','recordUs','recordB','recordOcc','addCounter','sourceOrder','omitL2','badUnit','reorder','knob']){
  const tag=h.match(new RegExp('<input[^>]*id="'+n+'"[^>]*>'))?.[0]||'';
  el(n).checked=tag.includes('checked');el(n).value=tag.match(/value="(\d+)"/)?.[1]||'';
 }
}});
a.querySelector=s=>s==='#unchanged'&&content.includes('id="unchanged"')?el('unchanged'):content.includes('id="'+s.slice(1)+'"')?el(s.slice(1)):null;
Object.defineProperty(el('main'),'innerHTML',{get:()=>el('main').payload||'',set:h=>{a.innerHTML='';el('main').payload=h}});
const env={document:doc,TextEncoder,assert,console,window:{scrollTo(){},addEventListener(){}},location:{hash:''},handlers};
vm.runInNewContext(read('data.js')+code.slice(0,code.lastIndexOf('render()\n})();'))+`
function open(id){location.hash='#'+id;render()}
function ids(q){$('search').value=q;showRail();return [...$('links').innerHTML.matchAll(/<small>([^<]+)<\\/small>/g)].map(x=>x[1])}
let paths=0;
for(const d of Object.values(labs)){
 open(d.id);
 assert.equal(sel,d.start,d.id);
 assert.deepEqual(result().path,d.choices[d.start][1],d.id);
 for(const [i,choice] of d.choices.entries()){
  $('aux').innerHTML='';choose(i);
  assert.deepEqual(result().path,choice[1],d.id+' '+i);
  assert.equal(result().note,choice[2],d.id+' '+i);
  paths++;
 }
}
for(let n=4;n<=92;n++){
 const actual=ids('p. '+String(n).padStart(2,'0'));
 const expected=all.filter(o=>o.page===n||o.field?.page===n||o.workedPage===n||o.alsoPages?.includes(n)||n===74&&o.page>74).map(o=>o.id);
 assert.deepEqual(actual,expected,'page '+n);
 assert(actual.length>0);
}
assert.equal(ids('p. 7').length,2);
assert.equal(ids('p. 74').length,266);
assert.equal(ids('page 093').length,0);
for(const v of all)assert.deepEqual(ids(v.id.toLowerCase()),[v.id]);
open('D23');$('receipt').checked=false;choose(2);assert.equal(result().path[2],'Blocked');
choose(0);choose(1);assert.equal(result().path[2],'Blocked');
$('receipt').checked=true;choose(2);assert.equal(result().path[2],'Both supported');
function keep(id,n,j){open(id);$('knob').value=String(n);choose(j);assert.equal(number,n,id)}
keep('D10',9,0);choose(1);assert.equal(result().path[2],'Exit at 9');
keep('D34',79,0);keep('D20',1,0);assert.equal(result().path[2],'Waiting');
open('D13');assert($('aux').innerHTML.includes('Add Node'));
open('D14');assert($('trace').innerHTML.includes('Public result from Step 1'));
open('D07');$('omitL2').checked=true;assert.equal(result().path[2],'Blocked');
open('E25');assert(result().note.includes('1adc2b4d'));choose(0);assert(result().note.includes('861cd540'));
for(const id of ['CMP-04','CAN-03']){open(id);assert.equal(result().path[2],'Completed at R1');choose(1);assert.equal(result().path[2],'Partial at R2')}
open('PERF-04');assert.equal(result().path[2],'Keep 71 µs');
open('TRC-05');assert.equal(result().path[2],'Partial at R2');
open('TRC-04');choose(1);assert.equal(result().path[2],'Completed');

open('D08');
$('sourceOrder').checked=true;assert.equal(result().path[2],'315 GB/s');
$('recordB').value='350';assert.equal(result().path[2],'350 GB/s');
$('recordB').value='';assert.equal(result().path[2],'Blocked');
choose(0);$('addCounter').checked=true;assert.equal(result().path[1],'2 fields');
$('recordOcc').value='101';assert.equal(result().path[2],'Blocked');
$('addCounter').checked=false;assert.equal(result().path[2],'Valid');
$('recordUs').value='';assert.equal(result().path[2],'Blocked');
open('D31');assert.equal($('recorded').href,'#D31/e52.1');
choose(1);assert.equal($('recorded').href,'#D31/e51.1');
open('D31/e51.1');open('D31/e53.3');open('D31');assert.equal(sel,1);
let events=0,deepLinks=0,exercises=0;
for(const e of GUIDE.recording.event){
 const h=asOf(e.event_id),page=eventPage(get('D31'),e.event_id);
 assert.equal(h.e,e);
 assert.equal(h.cut,e.seq);
 assert.equal(h.visible.length,h.t.value_version.filter(v=>v.published<=e.seq).length);
 assert(h.visible.every(v=>v.published<=e.seq));
 assert(h.args.every(x=>x.v&&x.v.published<=e.seq));
 if(e.round_id){assert.equal(h.rr.round_id,e.round_id);assert.equal(h.path.length,e.round_id.includes('.')?2:1)}
 assert.equal(!!h.assertion,e.seq>=50);
 assert.equal(!!h.finish,e.seq===59);
 const facts=page.slice(page.indexOf('class="snapstatus"'));
 assert(!/undefined|NaN|\\[object Object\\]/.test(page),e.event_id);
 for(const x of h.t.value_version.filter(v=>v.published>e.seq)){
  assert(!facts.includes('>'+x.version_id+'</'),e.event_id+' sees future '+x.version_id);
 }
 for(const match of page.matchAll(/href="#D31\\/(e[0-9]+\\.[0-9]+)"/g)){assert(asOf(match[1]));deepLinks++}
 events++;
}
assert.equal(events,199);assert(deepLinks>2000);
assert.equal(asOf('e-1.0'),null);
assert(eventPage(get('D31'),'e999.1').includes('Unknown event'));
assert.equal(asOf('e46.1').outputs.length,0);
assert.deepEqual(asOf('e47.0').args.map(a=>a.v.version_id),asOf('e49.0').args.map(a=>a.v.version_id));
assert.equal(asOf('e48.0').outputs.length,0);
assert.equal(asOf('e50.1').e.attempt_no,2);
assert.equal(asOf('e50.1').facts.verdict,'fail');
assert.equal(asOf('e50.1').path.join(' / '),'root / L0 / R6 / I6 / L6 / R5');
for(const [eid,v] of [['e50.1','base:R6'],['e51.1','base:R6'],['e52.1','public:R6'],['e53.3','base:R7'],['e59.3','public:R7']])assert.equal(asOf(eid).parent.version_id,v);
for(const a of cases){
 assert(a.exercise&&a.exercise.choices.length>=2,a.id);
 open(a.id);assert.equal(lab.key,'exercise');
 for(let i=0;i<lab.choices.length;i++){choose(i);assert.equal(result().note,lab.choices[i][2]);exercises++}
}
open('D23');choose(2);$('ciReview').checked=false;paint();assert.equal(result().path[2],'invalid_output');
choose(1);choose(2);assert.equal(result().path[2],'invalid_output');
$('ciReview').checked=true;$('finalReview').checked=false;paint();assert.equal(result().path[2],'Hold');
choose(1);assert.equal(result().path[2],'Hold');
$('finalReview').checked=true;paint();assert.equal(result().path[2],'Partial');
choose(2);assert.equal(result().path[2],'Both supported');
assert.equal(get('WFA-10').exercise.choices[1][1][1],'Attempt 2');

for(const r of GUIDE.recording.round_instance){
 const record=GUIDE.recording.event.filter(t=>t.round_id===r.round_id);
 const entry=record.find(q=>q.kind==='round_enter').event_id;
 const end=record.find(q=>q.kind==='round_close').event_id;
 const first=eventPage(get('D31'),entry),last=eventPage(get('D31'),end);
 assert(first.includes('href="#D31/'+end+'">'+r.round_id+' result'));
 assert(first.includes(r.round_id+' · Open at c'));
 assert(last.includes(r.round_id+' · Closed at c'));
 assert(last.includes('href="#D31/'+entry+'">Entry'));
 const current=last.split('class="round-summary"')[1].split('</article>')[0];
 assert(current.includes('Reason'));assert(current.includes('Rounds remaining'));
 assert(current.includes(r.loop_id==='L0'?'public:'+r.round_id:'verified:'+r.round_id));
}
const inspect=id=>eventPage(get('D31'),id).split('class="round-summary"')[1].split('</article>')[0];
assert(inspect('e44.0').includes('insufficient_gain'));
assert(inspect('e44.0').includes('<strong>0 µs</strong>'));
assert(!inspect('e44.2').includes('verified:R6.4'));
assert(!inspect('e44.2').includes('sample:R6.5'));
assert(!inspect('e48.0').includes('attempt started #2'));
assert(inspect('e49.0').includes('attempt started #2'));
assert(inspect('e53.2').includes('<strong>false</strong>'));
assert(!inspect('e53.3').includes('public:R7'));
assert(inspect('e59.3').includes('public:R7'));
open('D33');choose(1);assert.equal($('recorded').href,'#D33/e46.1');
open('D34');choose(1);$('knob').value='79';handlers.input({target:{id:'knob',value:'79',closest(){return true}}});
open('D34/e50.1');open('D34');assert.equal(number,79);assert.equal(result().path[2],'Pass');
open('WFA-01');handlers.input({target:{id:'predict',value:'<b>Review</b>'}});
open('D13');open('WFA-02');assert.equal($('predict').value,'');
open('WFA-01');assert.equal($('predict').value,'<b>Review</b>');
console.log('Verified all 18 Round entries and results, commit visibility, threshold restoration and prediction isolation.');



let pins=0,relations=0,bindings=0;
for(const v of GUIDE.recording.value_version){
 const first=GUIDE.recording.event.find(e=>e.seq===v.published);
 const h=asOf(first.event_id),prior=GUIDE.recording.event.find(q=>q.seq===v.published-1);
 const g=valueGraph(h,v.version_id);
 assert(g&&g.producer&&g.producer.seq===h.cut);
 assert.equal(g.producer.op_id,v.producer_op);
 assert.equal(g.selected,v);
 const pane=eventPage(get('D31'),first.event_id,v.version_id);
 assert(pane.includes('VALUE LINEAGE · PINNED TO '+first.event_id));
 if(prior)assert.equal(valueGraph(asOf(prior.event_id),v.version_id),null);
 const end=valueGraph(asOf('e59.3'),v.version_id);
 for(const a of end.source){
  assert.equal(a.edge.source_version,a.value.version_id);assert(a.value.published<=v.published);
  assert.equal(a.edge.output_port,v.output_port);relations++
 }
 for(const a of end.uses){assert(a.consumer&&a.consumer.seq===a.edge.bound);bindings++}
 pins++
}
assert.equal(pins,74);assert.equal(relations,86);assert.equal(bindings,86);
const incomingOf=(id,v)=>valueGraph(asOf(id),v).source.map(x=>x.value.version_id);
assert.deepEqual(incomingOf('e53.5','base:R7'),['public:R6']);
assert.deepEqual(incomingOf('e53.5','public:R6'),['verified:R6.5']);
assert.deepEqual(incomingOf('e53.5','delta:R6'),['saved:R6.5']);
assert.deepEqual(incomingOf('e53.5','verified:R6.5').sort(),['base:R6.5','sample:R6.5']);
assert.deepEqual(valueGraph(asOf('e52.1'),'public:R6').uses,[]);
assert.deepEqual(valueGraph(asOf('e53.3'),'public:R6').uses.flatMap(q=>q.derived.map(a=>a.version_id)).sort(),['base:R7','met:R6']);
assert.equal(valueGraph(asOf('e46.1'),'sample:R6.5').uses[0].derived.length,0);
assert.equal(valueGraph(asOf('e50.1'),'sample:R6.5').uses[0].derived.length,2);
assert(eventPage(get('D31'),'e52.1').includes('Published to the caller'));
assert(eventPage(get('D31'),'e50.1','public:R6').includes('Value unavailable at this commit'));
assert(!eventPage(get('D31'),'e50.1','public:R6').includes('>public:R6<'));
const cmp=roundsAt(asOf('e51.1'));assert.equal(cmp.length,5);
assert.deepEqual(cmp.map(r=>r.tries.length),[1,1,1,1,2]);
assert.deepEqual(cmp.map(r=>r.values[1][1].payload_json),['79','80','81','79','76']);
assert.deepEqual(cmp.map(r=>r.values[3][1].payload_json),['0','0','0','0','4']);
for(const e of GUIDE.recording.event){
 const h=asOf(e.event_id);
 for(const row of roundsAt(h)){
  assert.equal(row.r.loop_id,h.rr.loop_id);assert(row.r.entered<=h.cut);
  if(row.close)assert(row.close.closed<=h.cut);
  assert(row.tries.every(t=>t.seq<=h.cut));
  assert(row.values.every(([label,v])=>!v||v.published<=h.cut));
 }
}
open('D32/e53.5/v/public%3AR6');assert.equal(state.reading,'D32');
open('D32/e53.5/v/%');open('D32');
open('R18-04');assert.equal(sel,1);assert.equal(result().path[2],'Partial');
for(let n=0;n<2;n++){$('unchanged').value=String(n);assert.equal(result().path[2],'Research again');assert(!result().fig.includes('Release C7 only'))}
$('unchanged').value='2';$('denied').checked=true;assert.equal(result().path[2],'Failed');
assert(!result().fig.includes('Release C7'));$('denied').checked=false;assert.equal(result().path[2],'Partial');
assert.equal(get('R19-01').key,'nested');assert(!shortcuts['R19-01']);
for(const entry of cases){
 open(entry.id);
 assert($('main').innerHTML.includes('Implementation contract · '+entry.id),entry.id);
 assert($('main').innerHTML.includes('line '+entry.contract.line),entry.id);
 assert($('main').innerHTML.includes(esc(entry.contract.procedure)),entry.id);
 assert($('main').innerHTML.includes(esc(entry.contract.proof)),entry.id);
}
open('D54');choose(0);assert(!$('aux').innerHTML.includes('data-probe disabled'));$('knob').value='16';choose(1);assert($('aux').innerHTML.includes('data-probe disabled'));choose(2);assert.equal(result().path[2],'17 · 2 events');
open('D24');choose(2);assert.equal(result().path[2],'invalid_output');
open('D08');choose(0);assert($('aux').innerHTML.includes('id="recordOcc" type="number" step="any"'));
for(const bad of ['INVALID','D07/e1','D31/','/e12','D32//v/sample','D01/e1.0','D31-unavailable']){
 open(bad);assert($('main').innerHTML.includes('Unknown guide link'),bad)
}
assert(ids('p.91').includes('D32'));
assert(get('E19').contract.proof.includes('Workflow-owned behavior'));
assert(get('E25').contract.proof.includes('Core package editor'));
assert(get('E27').contract.proof.includes('Trial delivery'));
open('D01');choose(0);assert(result().fig.includes('Input · 80 µs'));assert(!result().fig.includes('Input · profile'));
open('D07');
for(let choice of [0,1,2]){
 choose(choice);
 for(let reverse of [false,true]){
  $('reorder').checked=reverse;
  const f=result().fig;
  assert(f.includes(esc(JSON.stringify(GUIDE.profileSamples[choice===2?'B':'A'],null,2))));
  assert(!f.includes('fixture/trace')&&!f.includes('mediaType'));
 }
 if(choice>0){$('badUnit').checked=true;assert.equal(result().path[2],'Blocked');assert(!result().fig.includes('terminalOutput'))}
}
open('D07');$('omitL2').checked=true;assert(!result().fig.includes('terminalOutput'));
console.log('Checked 272 source contracts, invalid addresses, page lookups and exact profile projections.');

console.log('Checked '+pins+' versions, '+relations+' direct derivations, '+bindings+' reads, scoped Round comparisons and Wiki exit conditions.');


console.log('Checked '+events+' event views, '+deepLinks+' trace links, '+exercises+' case-specific choices and independent release gates.');


console.log('Guide passed for '+paths+' original presets, 60 printed defaults, 89 content pages, '+all.length+' exact IDs and state transitions.');
})();`,env);

