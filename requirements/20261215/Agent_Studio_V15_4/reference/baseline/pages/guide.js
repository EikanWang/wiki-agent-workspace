(()=>{
'use strict';
const {labs,points,cases}=GUIDE;
const list=[Object.values(labs),points,cases],all=list.flat(),get=id=>all.find(v=>v.id===id);
const $=id=>document.getElementById(id),esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const url=id=>'#'+id,link=(v,label)=>'<a href="'+url(v.id)+'">'+esc(label)+'</a>';
const state={},predictions=new Map();
let item,lab,tab,sel,focus,number,freeText;

// The event identifies the focus. Visibility is determined by its complete commit.
const shortcuts={D28:'e50.1',D30:'e50.1',D31:'e50.1',D32:'e53.5',D33:'e46.1',D34:'e50.1',D43:'e53.2','R23-02':'e50.1','R25-01':'e50.1','R27-01':'e50.1'};
const getTrace=()=>GUIDE.recording;
for(const p of points){
 const base=labs[p.key]?.id;
 if(shortcuts[base]&&!shortcuts[p.id])shortcuts[p.id]=shortcuts[base];
}
const jumpMap={D28:['e50.1','e53.3','e59.3'],D30:['e32.1','e46.1','e50.1'],D31:['e50.1','e51.1','e52.1','e53.3'],D32:['e53.5','e50.0','e53.1'],D33:['e32.2','e46.1','e52.1','e50.2'],D43:['e52.3','e53.5','e53.5']};
function startAt(id,i){return jumpMap[id]?.[i]||jumpMap[labs[get(id)?.key]?.id]?.[i]||shortcuts[id]}
function asOf(eid){
 const t=getTrace(),e=t.event.find(q=>q.event_id===eid);
 if(!e)return null;
 const cut=e.seq,op=t.operation.find(o=>o.op_id===e.op_id&&o.bound<=cut);
 const rr=t.round_instance.find(r=>r.round_id===(e.round_id||op?.round_id)&&r.entered<=cut);
 const loop=rr&&t.loop_instance.find(l=>l.loop_id===rr.loop_id&&l.entered<=cut);
 const path=[];
 let r=rr;
 while(r){
  const l=t.loop_instance.find(z=>z.loop_id===r.loop_id);
  path.unshift([r.inv_id,l.loop_id,'R'+r.local_no].join(' / '));
  r=t.round_instance.find(v=>v.round_id===l.parent_round);
 }
 const r0=rr&&t.round_instance.find(q=>q.round_id===(loop.parent_round||rr.round_id));
 const visible=t.value_version.filter(v=>v.published<=cut);
 const args=t.input_edge.filter(x=>x.consumer_op===e.op_id&&x.bound<=cut).map(x=>({key:x.input_port,kind:x.kind,v:visible.find(v=>v.version_id===x.source_version)}));
 const outputs=visible.filter(v=>v.producer_op===e.op_id);
 const closes=t.round_close.filter(x=>x.closed<=cut);
 const facts=JSON.parse(e.facts);
 const assertion=t.event.find(a=>a.seq<=cut&&a.kind==='assertion');
 const finish=t.event.find(a=>a.seq<=cut&&a.kind==='run_completed');
 const incoming=t.cause.filter(c=>c.after_id===e.event_id);
 const complete=t.event.filter(a=>a.seq===cut);
 const roots=new Set(t.operation.filter(o=>o.inv_id===t.loop_instance.find(l=>!l.parent_round).inv_id&&o.bound<=cut).map(o=>o.op_id));
 const parent=visible.filter(v=>roots.has(v.producer_op)&&['seed.baseline','slot.base','return.verified'].includes(v.data_def)).sort((a,b)=>a.published-b.published).at(-1);
 return {t,e,op,cut,rr,r0,loop,path,visible,args,outputs,closes,facts,assertion,finish,incoming,complete,parent};
}

// Identity comes from the stored operation and port, never from the version label.
function roundValues(h,r){
 const defs=r.loop_id===h.t.loop_instance.find(l=>l.parent_round===null).loop_id?
  [['slot.base','Input'],['return.verified','Return'],['return.saved','Time saved'],['decide.met','Target met']]:
  [['slot.base','Input'],['measure.sample','Measurement'],['check.verified','Retained'],['check.saved','Time saved']];
 const ops=new Set(h.t.operation.filter(o=>o.round_id===r.round_id&&o.bound<=h.cut).map(o=>o.op_id));
 return defs.map(([code,label])=>[label,h.visible.find(v=>ops.has(v.producer_op)&&v.data_def===code)]);
}
function valueGraph(h,id){
 const selected=h.visible.find(v=>v.version_id===id);
 if(!selected)return null;
 const byID=new Map(h.visible.map(a=>[a.version_id,a]));
 const relates=h.t.lineage.filter(a=>a.published<=h.cut&&byID.has(a.version_id)&&byID.has(a.source_version));
 const producer=h.t.event.find(e=>e.seq===selected.published&&e.op_id===selected.producer_op&&e.kind==='committed');
 const source=relates.filter(a=>a.version_id===id).map(a=>({edge:a,value:byID.get(a.source_version)}));
 const uses=h.t.input_edge.filter(q=>q.bound<=h.cut&&q.source_version===id).map(edge=>{
  const consumer=h.t.event.find(e=>e.seq===edge.bound&&e.op_id===edge.consumer_op&&e.kind==='bound');
  const derived=relates.filter(a=>a.source_version===id&&a.producer_op===edge.consumer_op&&a.input_port===edge.input_port&&a.member===edge.member).map(a=>byID.get(a.version_id));
  return {edge,consumer,derived};
 });
 return {selected,producer,source,uses}
}
function tracePanel(h,key,jump,row,val){
 if(!key)return '';
 const close=jump(h.e.event_id,'Back to event');
 const g=valueGraph(h,key);
 if(!g)return '<article class="value-trace"><h3>Value unavailable at this commit</h3><p>Choose a published value in this view. The selected event is unchanged.</p>'+close+'</article>';
 const {selected:v,source,uses,producer}=g;
 const see=q=>jump(h.e.event_id+'/v/'+encodeURIComponent(q.version_id),q.version_id+' · '+val(q),'byvalue');
 const fact=JSON.parse(producer.facts);
 const facts=Object.entries(fact).map(([k,value])=>row(k,esc(String(value)))).join('');
 const upstream=source.map(({edge:a,value:q})=>'<div class="edge-row">'+see(q)+'<small>via '+esc(a.input_port)+' · '+esc(a.kind)+' · '+esc(a.transform_ref)+'</small></div>').join('');
 const downstream=uses.map(({edge:a,consumer:c,derived:d})=>'<div class="edge-row"><b>'+jump(c.event_id,a.consumer_op+' · '+a.input_port)+'</b><small>'+esc(a.kind)+' · bound at c'+a.bound+'</small>'+
   (d.length?d.map(see).join(' '):'<small>No derived output recorded here.</small>')+'</div>').join('');
 const scope=producer.round_id||'Run inputs';
 const meta=[v.type_ref,v.visibility,scope,producer.attempt_no?'Attempt '+producer.attempt_no:''].filter(Boolean).join(' · ');
 return '<article class="value-trace" aria-label="Value lineage"><div class="trace-top"><span>VALUE LINEAGE · PINNED TO '+esc(h.e.event_id)+' / c'+h.cut+'</span>'+close+'</div>'+
 '<h3>'+esc(v.version_id)+' · '+esc(val(v))+'</h3><p>'+esc(meta)+'</p>'+
 '<div class="trace-lanes"><section><h4>Direct sources</h4>'+(upstream||'<p>No recorded value inputs for this output.</p>')+'</section>'+
 '<section><h4>Producer</h4><b>'+esc(v.producer_op)+'</b><small>Output · '+esc(v.output_port)+'</small>'+jump(producer.event_id,'Open '+producer.event_id,'byevent')+facts+'</section>'+
 '<section><h4>Reads through c'+h.cut+'</h4>'+(downstream||'<p>No reads recorded yet.</p>')+'</section></div>'+
 '<p class="hint19">Select a value to follow its dependencies at this commit. Selecting an event moves the cursor. Browser Back restores the previous view.</p>'+
 '<details><summary>Version details</summary>'+row('Data definition',esc(v.data_def))+row('Published','c'+v.published)+row('Stored digest','<code>'+esc(v.digest)+'</code>')+
 source.map(({edge:a})=>row(a.input_port,'Member '+a.member+' · '+esc(a.mapping_ref)+' · '+esc(a.transform_ref))).join('')+'</details></article>';
}
function roundsAt(h){
 if(!h.rr)return [];
 return h.t.round_instance.filter(r=>r.loop_id===h.rr.loop_id&&r.entered<=h.cut).sort((x,y)=>x.local_no-y.local_no).map(r=>{
  const close=h.closes.find(c=>c.round_id===r.round_id);
  const event=h.t.event.find(a=>a.round_id===r.round_id&&a.seq<=h.cut&&a.kind===(close?'round_close':'round_enter'));
  const tries=h.t.event.filter(e=>e.seq<=h.cut&&e.round_id===r.round_id&&e.kind==='attempt_started');
  return {r,close,event,tries,values:roundValues(h,r)}
 })
}
function compareRounds(h,jump,val){
 const rows=roundsAt(h);
 if(rows.length<2)return '';
 const child=!!h.loop.parent_round;
 const labels=['Round',...rows[0].values.map(a=>a[0]),...(child?['Attempts']:[]),'Decision'];
 return '<details class="compare-rounds" open><summary>Compare '+esc(h.rr.loop_id)+' · '+rows.length+' Rounds through c'+h.cut+'</summary><div class="tablewrap" tabindex="0" role="region" aria-label="Round comparison"><table><thead><tr>'+labels.map(s=>'<th scope="col">'+s+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map(({r,close,event,tries,values})=>'<tr'+(h.rr===r?' class="selected-round"':'')+'><th scope="row">'+jump(event.event_id,r.round_id)+'</th>'+
 values.map(([l,q])=>'<td>'+(q?jump(h.e.event_id+'/v/'+encodeURIComponent(q.version_id),val(q),'table-val'):'Pending')+'</td>').join('')+
 (child?'<td>'+tries.length+'</td>':'')+'<td>'+(close?esc(close.effective)+'<small>'+esc(close.reason)+'</small>':'Open')+'</td></tr>').join('')+
 '</tbody></table></div><p class="hint19">The table follows this Loop instance only. A Round opens its result or entry. A value keeps the current commit pinned.</p></details>';
}


function roundPanel(h,jump,goVersion,row){
 const {rr,e,t,cut,visible,closes,finish}=h;
 if(!rr){
  const v=finish&&visible.find(q=>q.version_id===JSON.parse(finish.facts).resultRef);
  return v?'<article class="round-summary"><h3>Run result</h3>'+row('Returned value',goVersion(v))+row('Release','Blocked by the failed required check in R6.5')+'</article>':'';
 }
 const id=rr.round_id;
 const close=closes.find(q=>q.round_id===id);
 const versions=roundValues(h,rr);
 const ed=t.event.filter(q=>q.round_id===id&&q.seq<=cut);
 const calls=ed.filter(q=>q.kind==='committed'||q.kind==='retryable_error'||q.kind==='attempt_started'||q.kind==='breakpoint_before'||q.kind==='breakpoint_after'||q.kind==='assertion'||q.kind==='child_wait'||q.kind==='child_sealed'||q.kind==='return_consumed');
 const step=q=>jump(q.event_id,q.event_id+' · '+(q.op_id||'')+' '+q.kind.replaceAll('_',' ')+(q.attempt_no?' #'+q.attempt_no:''),e===q?'chosen':'');
 const closeEv=ed.find(q=>q.kind==='round_close');
 let control=close?row('Requested → applied',esc(close.requested+' → '+close.effective))+row('Reason',esc(close.reason))+row('Rounds remaining',esc(close.remaining)):'<p>The Round is open at this commit. Its exit decision is pending.</p>';
 return '<article class="round-summary"><div class="round-title"><h3>'+esc(id)+' · '+(close?'Closed':'Open')+' at c'+cut+'</h3><div class="snaplinks">'+jump(ed.find(q=>q.kind==='round_enter').event_id,'Entry')+jump(t.event.find(q=>q.round_id===id&&q.kind==='round_close').event_id,'Go to result')+'</div></div>'+
 '<div class="snapgrid"><div><h4>Data in this Round</h4>'+versions.map(([label,v])=>{
 return row(label,v?goVersion(v):'Pending')
 }).join('')+'</div><div><h4>Loop decision</h4>'+control+
 (closeEv?row('Closed at',jump(closeEv.event_id,closeEv.event_id)):'')+'</div></div>'+
 '<h4>Work in this Round · through c'+cut+'</h4><div class="snaplinks">'+(calls.map(step).join('')||'No committed work yet.')+'</div></article>'
}

function eventPage(entry,eid,version){
 const h=asOf(eid);
 const href=id=>'#'+entry.id+'/'+id;
 const jump=(id,label,style='')=>'<a class="snaplink '+style+'" href="'+href(id)+'">'+esc(label)+'</a>';
 const back='<a href="#'+entry.id+'">← '+esc(entry.id)+' · Back to example</a>';
 if(!h)return '<section class="panel snapshot">'+back+'<h1>Unknown event</h1><p>Choose an event from this recording. The cursor has not moved to a different commit.</p></section>';
 const {t,e,op,cut,rr,r0,loop,path,args,outputs,facts,assertion,finish,complete,incoming,parent}=h;
 const lookup=id=>t.event.find(x=>x.event_id===id);
 const kind=s=>s.replaceAll('_',' ');
 const val=v=>String(JSON.parse(v.payload_json))+(v.unit?' '+v.unit:'');
 const goVersion=v=>{
  const before=t.event.find(a=>a.seq===v.published&&a.op_id===v.producer_op&&a.kind==='committed');
  return (before&&before.event_id!==eid?jump(before.event_id,v.version_id):'<code>'+esc(v.version_id)+'</code>')+' <strong>'+esc(val(v))+'</strong> <span>· c'+v.published+'</span> '+jump(eid+'/v/'+encodeURIComponent(v.version_id),'Trace','tracev');
 };
 const row=(name,content)=>'<div class="snaprow"><span>'+esc(name)+'</span><div>'+content+'</div></div>';
 const fact=([k,v])=>row(k,esc(Array.isArray(v)?v.join(', '):String(v)));
 const pos=t.event.indexOf(e);
 const selOptions=t.event.map(x=>'<option '+(x.event_id===eid?'selected ':'')+'value="'+esc(x.event_id)+'">'+esc(x.event_id+' · '+(x.round_id||'Run')+' · '+kind(x.kind))+'</option>').join('');
 const tabR=(r)=>{
  const enter=t.event.find(a=>a.round_id===r.round_id&&a.kind==='round_enter');
  const end=t.event.find(a=>a.round_id===r.round_id&&a.kind==='round_close');
  return '<span class="round-nav">'+jump(enter.event_id,r.round_id,(r.round_id===rr?.round_id&&eid!==end.event_id||r.loop_id==='L0'&&r0===r&&r0!==rr)?'chosen':'')+jump(end.event_id,r.round_id+' result',eid===end.event_id?'chosen':'exitjump')+'</span>';
 };
 const local=t.round_instance.filter(r=>r0&&t.loop_instance.some(l=>l.loop_id===r.loop_id&&l.parent_round===r0.round_id));
 const mapped=facts.adapter?t.operation.find(a=>a.op_id===facts.adapter&&a.bound<=cut):null;
 const adapter=mapped?'<h4>Return adapter</h4>'+row('Adapter',esc(mapped.op_id))+t.input_edge.filter(a=>a.consumer_op===mapped.op_id&&a.bound<=cut).map(a=>row(a.input_port+' · return',goVersion(h.visible.find(q=>q.version_id===a.source_version)))).join('')+
 '<h4>Published to the caller</h4>'+h.visible.filter(q=>q.producer_op===mapped.op_id).map(v=>row(v.output_port,goVersion(v))).join(''):'';
 const io=(args.map(a=>row(a.key+' · '+a.kind,goVersion(a.v))).join('')||'<p>No bound input for this event.</p>')+
  '<h4>Published by this operation</h4>'+(outputs.map(v=>row(v.output_port,goVersion(v))).join('')||'<p>No output at this commit.</p>');
 const prior=pos?jump(t.event[pos-1].event_id,'← Previous'):'<span>First event</span>';
 const next=pos<t.event.length-1?jump(t.event[pos+1].event_id,'Next →'):'<span>Last event</span>';
 const choices=[['e46.1','Before Check'],['e48.0','Timeout'],['e49.0','Retry'],['e50.1','Assertion'],['e51.1','Seal'],['e52.1','Consume'],['e53.3','Carry'],['e59.3','Finish']];
 return '<div class="crumb">'+back+'<span class="pg">RUN A · 7 OUTER ROUNDS</span></div><h1>Nested Loop inspector</h1>'+
 '<p class="lead">Select a Round for its entry or select its result for the closing decision. The whole commit becomes visible together. Trace a value to see its exact sources and reads. The navigation includes later locations. Results stop at the selected commit.</p>'+
 '<section class="snapshot panel"><div class="snapgrid"><div><div class="label">Outer Round</div><div class="snaplinks">'+t.round_instance.filter(r=>r.loop_id==='L0').map(tabR).join('')+'</div></div>'+
 '<div><div class="label">Local Round'+(r0?' · '+r0.round_id:'')+'</div><div class="snaplinks">'+(local.length?local.map(tabR).join(''):'Choose an outer Round')+'</div></div></div>'+
 '<div class="snaplinks snapmarks">'+choices.map(([id,l])=>jump(id,l,id===eid?'chosen':'')).join('')+'</div>'+
 '<div class="snapcontrol">'+prior+'<select id="eventPick" aria-label="Recorded event">'+selOptions+'</select>'+next+'</div>'+
 '<div class="snaphead"><div><strong>'+esc(eid)+' · '+esc(kind(e.kind))+'</strong><div>'+esc(path.join(' → ')||'Run boundary')+'</div></div><div>Commit <b>'+cut+'</b> / '+t.event.at(-1).seq+'</div></div>'+
 '<div class="snaplinks snapcommit">'+complete.map(x=>jump(x.event_id,x.event_id+' '+kind(x.kind),x===e?'chosen':'')).join('')+'</div>'+
 '<div class="snapstatus">'+row('Latest parent value',parent?goVersion(parent):'None')+
 row('Run check · R6.5',assertion?jump(assertion.event_id,(JSON.parse(assertion.facts).verdict==='fail'?'Failed':'Passed')+' · '+assertion.event_id,'warnlink'):'No verdict yet')+
 row('Execution',finish?'Completed':complete.some(q=>q.kind.startsWith('breakpoint_'))?'Paused':'In progress')+'</div>'+
 tracePanel(h,version,jump,row,val)+
 roundPanel(h,jump,goVersion,row)+compareRounds(h,jump,val)+
 '<div class="snapgrid"><article><h3>Computation</h3>'+
 row('Operation',esc(op?.op_id||'Lifecycle event'))+row('Definition',esc(op?.node_def||loop?.loop_def||t.run[0].plan_ref))+
 row('Attempt',esc(e.attempt_no??(facts.intendedAttempt?'Next · '+facts.intendedAttempt:'—')))+row('Branch',esc(op?.branch_ref||loop?.branch_ref||'—'))+
 '<h3>Control &amp; event facts</h3>'+(Object.entries(facts).map(fact).join('')||'<p>No extra facts recorded.</p>')+
 incoming.map(c=>row(c.relation,jump(c.before_id,c.before_id+' · '+kind(lookup(c.before_id).kind)))).join('')+'</article>'+
 '<article><h3>Data dependencies</h3>'+adapter+'<h4>Operation inputs</h4>'+io+'<h4>All values published at c'+cut+'</h4>'+
 (h.visible.filter(v=>v.published===cut).map(v=>row(v.producer_op,goVersion(v))).join('')||'<p>No new data in this commit.</p>')+'</article></div>'+
 '<p class="snapfoot">The example uses the authorized debugger view of a synthetic trace. A version ID opens the producer. Trace keeps the current commit pinned. A retry keeps the same operation. A new Round has its own identity.</p></section>';
}
document.addEventListener('change',ev=>{
 if(ev.target.id==='eventPick'&&asOf(ev.target.value))location.hash=item.id+'/'+ev.target.value;
});


function showRail(){
 const q=$('search').value.trim().toLowerCase();
 const pg=/^(?:p(?:age)?\.?\s*)0*(\d+)$/.exec(q);
 const page=pg?Number(pg[1]):0;
 $('tabs').innerHTML=['Demos','Requirements','Checks'].map((t,i)=>'<button data-tab="'+i+'" aria-pressed="'+String(i===tab&&!q)+'" class="'+(i===tab&&!q?'on':'')+'">'+t+'</button>').join('');
 let str=!q&&tab===2?'<div class="caselegend">266 cases · 6 additional pilot gates</div>':'',last='',total=0;
 for(const v of (q?get(q.toUpperCase())?[get(q.toUpperCase())]:all:list[tab])){
  if(pg?(v.page!==page&&v.field?.page!==page&&v.workedPage!==page&&!v.alsoPages?.includes(page)&&!(page===74&&v.expected&&v.page>74)):q&&q!==v.id.toLowerCase()&&![v.id,v.section,v.title,v.label,v.desc,v.chapter,v.question,v.scope,v.source,v.contract?.procedure,v.contract?.proof,v.watch,v.suite,v.expected,v.exercise?.ask,v.workedPage?'worked example '+v.workedPage:'',v.exercise?.choices?.flat(2).join(' '),v.extra?.join(' '),v.field?.body,v.ask,v.tip,v.field?.title,shortcuts[v.id]?'nested loop recorded run event trace':'',v.page?'p. '+v.page:'',v.field?'p. '+v.field.page:''].join(' ').toLowerCase().includes(q))continue;
  let group=v.choices?v.section:v.suite||v.chapter;
  if(group!==last)str+='<div class="section">'+esc(group)+'</div>';last=group;
  let name=v.label?v.label:v.title===v.chapter?v.desc.split(/[.?!]/)[0].slice(0,56):v.title;
  str+='<a href="'+url(v.id)+'" '+(v===item?'class="here" aria-current="page"':'')+'><small>'+esc(v.id)+'</small><span>'+esc(name)+'</span></a>';total++;
 }
 $('links').innerHTML=str||'<p class="muted" style="margin:17px">No matches. Search for a topic, an ID such as D13 or a content page from p. 4 to p. 92.</p>';
 const active=$('links').querySelector('.here');if(!q&&active)$('links').scrollTop=Math.max(0,active.offsetTop-190);
}

function workflowView(k,i,n){
 if(!['branch','views','route','convert','parallel','add','canvas'].includes(k))return '';
 const blue='#284bc0',gray='#72819a',teal='#00775e',muted='#b0bccc',red='#a5471d';
 const sy=(d,color=blue,dash=false)=>'<path fill="none" stroke="'+color+'" stroke-width="2.1" marker-end="url(#end'+color.slice(1)+')" '+(dash?'stroke-dasharray="5 4"':'')+' d="'+d+'"/>';
 const label=(x,y,s,color=gray,size=14)=>'<text x="'+x+'" y="'+y+'" text-anchor="middle" font-size="'+size+'" font-weight="600" fill="'+color+'">'+esc(s)+'</text>';
 const box=(x,y,width,text,color=blue,type='rect')=>'<rect x="'+x+'" y="'+y+'" width="'+width+'" height="36" rx="'+(type==='data'?18:7)+'" fill="'+(color===blue?'#eef3ff':color===teal?'#e6f8f2':'#fff')+'" stroke="'+color+'" stroke-width="1.35"/>'+label(x+width/2,y+23,text,color,15);
 const colors=[blue,gray,teal,muted,red];
 let body='',caption='',h=164;
 if(k==='views'){
  const d=i===0?teal:muted,c=i===2?blue:muted,w=i===1?blue:gray;
  h=211;
  caption=['Data bindings carry 76 µs into the goal check and back to the next measurement.','Measure, Validate and Decision each ran once. The first check passed and the target check failed.','Branch follows Repeat after a false decision. The runtime checks the Round limit before re-entry.'][i];
  body=box(14,83,120,'Measure',w)+box(188,83,128,'Validate',w)+box(375,83,122,'Decision',w)+box(548,83,123,'Branch',w)
   +sy('M134 101 H184',c)+sy('M316 101 H371',c)+sy('M497 101 H544',c)
   +box(95,15,110,'76 µs',d,'data')+box(252,15,104,'76 µs',d,'data')+box(384,15,112,'Goal 70',d,'data')+box(530,15,100,'False',d,'data')
   +sy('M45 83 V33 H91',d,true)+sy('M205 33 H223 V79',d,true)
   +sy('M282 83 V55',d,true)+sy('M320 51 V64 H402 V79',d,true)+sy('M440 51 V79',d,true)
   +sy('M478 83 V66 H510 V33 H526',d,true)+sy('M584 51 V79',d,true)
   +sy('M631 119 V192 H55 V123',c)+label(348,183,'Repeat',c,13)
   +sy('M251 119 V149 H96 V123',d,true)+label(178,141,'Carry 76 µs',d,12);
 }else if(k==='branch'){
  const v=k==='branch'?n:76,halt=v==null,done=!halt&&v<=70;
  const control=k==='views'&&i===0?gray:blue,val=k==='views'&&i===2?gray:teal;
  const exit=done?teal:muted,repeat=halt||done?muted:blue;
  h=198;
  caption='Solid lines carry control. Dashed lines carry data. '+(halt?'The missing input blocks both routes.':done?'Exit is active.':'Repeat is active while budget remains.');
  body=box(20,80,112,'Measure',control)+box(237,80,119,'Decision',control)+box(438,80,103,'Branch',control)+box(601,80,70,'End',exit)
  +sy('M132 98 H233',control)+sy('M356 98 H434',control)+sy('M541 98 H597',exit)+label(570,85,'Exit',exit)
  +box(66,14,95,halt?'Missing':v+' µs',halt?red:val,'data')+box(219,14,129,'Goal 70 µs',val,'data')+box(405,14,108,halt?'Unknown':done?'True':'False',halt?red:val,'data')
  +sy('M45 80 V32 H62',val,true)+sy('M161 32 H188 V64 H260 V76',val,true)+sy('M301 50 V76',val,true)
  +sy('M340 80 V64 H380 V32 H401',val,true)+sy('M485 50 V76',val,true)
  +sy('M486 116 V161 H76 V120',repeat)+label(283,150,halt?'Blocked':done?'Repeat inactive':'Repeat',halt?red:repeat);
 }else if(k==='route'){
  const x=i?262:77;h=141;
  body=box(16,22,122,'A  +1')+box(201,22,122,'B  +2')+box(386,22,119,'C   ≥ '+n+'?')+box(565,22,110,'Exit',teal)
  +sy('M138 40 H197')+sy('M323 40 H382')+sy('M505 40 H561',teal)+sy('M446 58 V109 H'+x+' V62',n>3?blue:gray)+label((x+446)/2,97,'Repeat at '+(i?'B':'A'),blue);
  caption='Each pass compares the new total. '+(n>3?'Only the repeat edge changes between revisions.':'This input exits before a second pass.');
 }else if(k==='parallel'){
  const failed=i===2,closed=!failed&&!i&&n===2;
  const left=failed?red:i?gray:blue,right=failed?gray:i||n===2?blue:gray;
  h=134;
  body=box(20,49,104,'Fork')+box(244,12,147,failed?'Left failed':i?'Left pending':'Left ready',left)+box(244,83,147,failed?'Fenced':!i&&n===1?'Right pending':i&&n===2?'Duplicate':'Right ready',right)+box(521,49,144,failed?'Failed':closed?'Join once':'Wait',failed?red:closed?teal:gray)
  +sy('M124 67 H175 V30 H240',left)+sy('M124 67 H175 V101 H240',right)+sy('M391 30 H469 V56 H517',left)+sy('M391 101 H469 V78 H517',right);
  caption='One contribution per declared arm. The second receipt from the same arm cannot close the group.';
 }else{
  let converted=k==='convert'&&i===1,added=k==='add',c=k==='canvas',active=c?i:1;
  h=112;
  const names=c?['Analyst','Validator','Decision']:added?['1  Validator',['2  Reviewer v2','2  Draft','2  Audit flow'][i],'Return']:converted?['Call inputs','1  Validator','Return']:['Profiler','Validator','Decision'];
  body=label(114,24,c?'Run inspector':converted||added?'Workflow Editor':'Parent canvas',gray)+names.map((v,j)=>box(27+224*j,46,184,v,j===active?blue:gray)).join('')+sy('M211 64 H247')+sy('M435 64 H471',added&&i===1?muted:blue);
  caption=c?'The selected operation is highlighted in blue. The full Studio also shows its properties.':added&&i===1?'A draft without a complete binding cannot execute.':converted||added?'Only the public inputs and return cross the boundary.':i===2?'Undo restores the selected Validator and its original wiring.':'Only the selected Validator site will change.';
  if(added){
   h=160;
   body+=sy('M118 83 V130 H565 V86',teal,true)+label(344,121,'Public result from Step 1',teal,13);
   caption='Solid arrows show control. The dashed binding keeps the Validator result as the public output.'+(i===1?' Configure the draft before running.':' Remap it explicitly to expose a different result.');
  }
 }
 return '<div class="mapbox"><div class="mapscroll"><svg role="img" aria-label="'+esc(caption)+'" viewBox="0 0 690 '+h+'"><defs>'+colors.map(color=>'<marker id="end'+color.slice(1)+'" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4.9" markerHeight="4.9" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="'+color+'"/></marker>').join('')+'</defs>'+body+'</svg></div><p>'+esc(caption)+'</p></div>';
}
function enrich(s){
 return esc(s).replace(/\b(?:R\d\d-\d\d|[A-Z]{2,6}-\d\d|[DE]\d\d|G[1-6])\b/g,v=>!(v.startsWith('E')&&(item.id.startsWith('WIKI-')||lab.key==='wiki'))&&get(v)&&v!==item.id?link(get(v),v):v)
}
function hideRail(){document.body.classList.remove('shown');$('menu').setAttribute('aria-expanded','false')}
function studioClose(){
 $('workshop').hidden=true;$('shell').hidden=false;$('top').hidden=false;document.body.classList.remove('in-studio');
 document.querySelector('.studio').focus({preventScroll:true});window.scrollTo(0,state.scroll||0);
}


function chart(nums,target=70,cut=-1){
 const xs=i=>34+86*i,ys=v=>Math.round(113-(v-60)*1.22);
 const goal=ys(target),start=cut<0?16:xs(cut),old='#62758f',fresh='#214dcc',good='#09775d';
 let desc='Latency in microseconds from baseline. '+nums.join(', ')+'. Target '+target+' µs.';
 if(cut>=0)desc+=cut===nums.length-1?' Read-only recording. Zero fresh calls.':' Rounds through '+cut+' are inherited. Later Rounds ran on the branch.';
 const lim=(x,x2,t,clr)=>'<line x1="'+x+'" x2="'+x2+'" y1="'+ys(t)+'" y2="'+ys(t)+'" stroke="'+clr+'" stroke-dasharray="5 5"/>';
 const split=target!==70&&cut>=0;
 let html='<svg viewBox="0 0 672 153" role="img" aria-label="'+esc(desc)+'" class="graph">';
 if(cut>=0)html+='<rect x="1" y="1" width="'+start+'" height="150" rx="8" fill="#f2f5fa"/>';
 if(split)html+=lim(16,start,70,old);
 html+=lim(split?start:16,656,target,good);
 html+='<text x="18" y="'+((split?ys(70):goal)-7)+'" font-size="13" fill="'+(split?old:good)+'">Goal '+(split?'70':target)+' µs</text>';
 if(split)html+='<text x="651" y="'+(goal+18)+'" text-anchor="end" font-size="13" fill="'+good+'">New goal '+target+' µs</text>';
 nums.forEach((v,i)=>{
  if(i>0)html+='<line x1="'+xs(i-1)+'" y1="'+ys(nums[i-1])+'" x2="'+xs(i)+'" y2="'+ys(v)+'" stroke="'+(i<=cut?old:fresh)+'" stroke-width="3"/>';
 });
 nums.forEach((v,i)=>{
  html+='<circle cx="'+xs(i)+'" cy="'+ys(v)+'" r="5" stroke="white" stroke-width="2" fill="'+(i<=cut?old:v<=target?good:fresh)+'"/><g font-size="14" fill="#2c4165" text-anchor="middle"><text x="'+xs(i)+'" y="'+(ys(v)-11)+'">'+v+'</text><text x="'+xs(i)+'" y="141">'+(i?'R'+i:'Start')+'</text></g>';
 });
 return html+'</svg>'
}
function chips(rows){return '<div class="diagram">'+rows.map(x=>'<span class="'+(x[0]==='+'?'live':'')+'">'+esc(x.replace(/^\+/,''))+'</span>').join('')+'</div>'}
function bars(rows,suffix){
 const max=Math.max(...rows.map(x=>x[1]),1);
 return '<div class="measure">'+rows.map(([name,n])=>'<label>'+esc(name)+'<span class="track"><b style="width:'+n*100/max+'%"></b></span><strong>'+esc(n+suffix)+'</strong></label>').join('')+'</div>'
}
const sliders={
 gain:['Candidate latency',60,90,[79,76,68],' µs'],branch:['Latency',55,95,[69,76,null],' µs'],depth:['Active levels',1,12,[1,8,9],''],roi:['Investigations per month',1,36,[3,12,24],''],cost:['Seconds of overlap',0,10,[10,0,null],' s'],probe:['Probe input',0,100,[7,7,7],''],route:['Exit at or above',2,14,[6,6],''],budget:['Slots available',0,8,[1,0,null],''],assert:['Threshold',60,85,[70,70,null,null],' µs'],usage:['Reporting attempts',0,10,[6,null,null,null],''],parallel:['Arrival index',1,2,[2,2,null],''],pilot:['Verified cases',0,42,[41,null,42],''],retry:['Additional attempts allowed',0,4,[1,null,null],''],kernel:['Estimated sync saving',1,30,[5,7,null],' µs'],ports:['Measured latency',60,90,[76,null,76],' µs'],pair:['Candidate latency',55,95,[68,null,null],' µs']
};
const originalInstruction='Rank bottlenecks by estimated savings.';
const editedInstruction='Rank the largest verified bottleneck first.';
const originalDraft='Kernel K supports Windows in R2.';
function inputs(){
 const cfg=sliders[lab.key];
 const priorProbe=(lab.key!=='probe'||sel>0)&&cfg?.[3][sel]!=null&&['probe','route','assert','parallel','ports'].includes(lab.key)&&$('aux').querySelector('#knob');
 const stay=id=>$('aux').querySelector('#'+id)?.checked===false?'':'checked';
 const priorReceipt=lab.key==='wiki'&&$('aux').querySelector('#receipt');
 number=priorProbe?Number(priorProbe.value):cfg?.[3][sel]??null;freeText='';
 let html='';
 if(number!=null)html='<label for="knob">'+cfg[0]+'</label><input type="range" min="'+cfg[1]+'" max="'+cfg[2]+'" value="'+number+'" id="knob" '+(lab.key==='probe'?(sel?'data-probe disabled':'data-probe'):'')+'><output id="nval" for="knob"></output>';
 if(lab.key==='data'&&sel===0)html='<label>Latency (µs) <input type="number" min="0" step="any" id="recordUs" value="76"></label><label><input type="checkbox" id="addCounter"> Add optional field</label><label id="extraField" hidden>Occupancy (%) <input id="recordOcc" type="number" step="any" min="0" max="100" value="68"></label>';
 if(lab.key==='data'&&sel===1)html='<label><input type="checkbox" id="sourceOrder"> Reverse collection</label><label>Value at key B <input type="number" id="recordB" value="315" min="0" step="any"></label>';
 if(lab.key==='skill'||(lab.key==='data'&&sel===2)){
   freeText=lab.key==='skill'?(sel===1?editedInstruction:originalInstruction):originalDraft;
   html='<label for="draft">'+(lab.key==='skill'?'Edit one instruction in SKILL.md':'Edit the Markdown draft')+' · local only</label><textarea rows="2" id="draft">'+esc(freeText)+'</textarea>';
 }
 if(lab.key==='profile'){
   html='<span>Try a draft projection</span>'+['Latency','Bandwidth','Occupancy','L2 hit rate','Private trace'].map((t,i)=>'<label><input type="checkbox" data-bit="'+i+'" '+(i<2||sel===2&&i===3?'checked':'')+(i===4||i===3&&!sel?' disabled':'')+'> '+t+'</label>').join('');
 }
 if(lab.key==='profile'&&sel>0)html+='<label><input type="checkbox" id="reorder"> Reverse source rows</label>';
 if(lab.key==='profile'&&sel===2)html+='<label><input type="checkbox" id="omitL2"> Use the original input without L2</label>';
 if(lab.key==='profile'&&sel>0)html+='<label><input type="checkbox" id="badUnit"> Give L2 the wrong unit when present</label>';
 if(lab.key==='probe')html+='<small>Queue input starts a new example at 7. Set a value there before you choose Start worker.</small>';
 if(lab.key==='wiki')html='<label><input id="receipt" type="checkbox" '+(priorReceipt&&!priorReceipt.checked?'':'checked')+'> Independent source review complete</label>';
 if(lab.key==='wiki'){
   html+='<label '+(sel!==2?'hidden':'')+'><input id="ciReview" type="checkbox" '+stay('ciReview')+'> Submitted approval has a current R2 read</label><label '+(!sel?'hidden':'')+'><input id="finalReview" type="checkbox" '+stay('finalReview')+'> Final review passed on supported claims</label>';
 }
 if(lab.key==='wiki'&&sel===1)html+='<label class="searchcount">Unchanged searches after iteration 2 <select id="unchanged"><option value="0">0 · iteration 2</option><option value="1">1 · iteration 3</option><option value="2" selected>2 · iteration 4</option></select></label><label><input type="checkbox" id="denied"> Required lookup denied by policy</label>';
 if(lab.key==='cycle'&&sel===0)html='<label><input id="alias" type="checkbox"> Add a reference back to the root</label>';
 if(lab.key==='convert'&&sel===1)html='<button data-to="D14" class="primary">Add Node</button><button data-to="D16">Inspect returns</button>';
 $('aux').innerHTML=html;$('aux').style.display=html?'flex':'none';
}
const round=v=>Math.round(v*100)/100;
function routeWalk(i,n){
 let count=0,walk=[];
 do{const skip=i===1&&walk.length>0;count+=skip?2:3;walk.push((skip?'B C':'A B C')+' = '+count)}while(count<n);
 return {count,walk};
}
function result(){
 let [choice,path,note]=lab.choices[sel];path=path.slice();
 const k=lab.key,n=number,i=sel;
 let fig='';
 const cfg=sliders[k],adjusted=n!=null&&cfg&&n!==cfg[3][i];
 if(n!=null&&$('nval'))$('nval').textContent=n+cfg[4];
 if(adjusted)choice='Custom · '+cfg[0].toLowerCase()+' '+n+cfg[4];
 if(k==='gain'||(k==='ports'&&n!=null)){
  const gain=round((80-n)/80*100),ok=100*(80-n)>=3*80;
  const reason=ok?'The candidate clears the 3% gate. ':n>80?'The candidate is slower. Keep the verified 80 µs baseline. ':n===80?'The candidate is unchanged. Keep the verified baseline. ':'The gain is below 3%. Keep the verified 80 µs baseline. ';
  path=['80 to '+n+' µs','Gain '+gain+'%',ok?'Accept':'Reject'];note=reason+(n<=70?'It also meets the 70 µs target.':'It misses the 70 µs target.');
  if(k==='ports'){
   note=i===2?'The producer ran once. Inspector and evidence writer receive the same score version.':'The numeric score and Boolean verdict have separate output ports. Each can be wired to a different consumer.';
   path=i===2?['Score v6','Two readers','Same version']:['80 and '+n+' µs',gain+'% gain','accepted = '+ok];
   fig=chips(['+score.v6 · '+gain+'%','+accepted · '+ok,...(i===2?['Inspector ← v6','Writer ← v6']:[])]);
  }else fig=bars([['Baseline',80],['Candidate',n]],' µs');
 }
 if(k==='route'){
  const {count,walk}=routeWalk(i,n);
  path=['Start at 0',walk.length===1?'No repeat':'Repeat at '+(i?'B':'A'),'Exit at '+count];
  note='The limit is '+n+'. The saved edge runs '+walk.length+' pass'+(walk.length===1?'':'es')+'. '+(walk.length===1?'The first pass reaches the limit in either revision.':i?'Subsequent passes skip A, adding two each time.':'Each pass adds three.');
  fig=chips(walk.map(x=>'+'+x));
 }
 if(k==='roi'){
  const hours=n/3,net=hours-1;
  path=[round(hours)+' h saved',round(net)+' h net',net>0?(16/net).toFixed(1)+' months':'Defer'];
  note=net>0?'Divide 16 hours of setup by the net hours saved each month, using unrounded values. Verify the estimate against observed investigations.':'Maintenance equals or exceeds the time saved. These assumptions do not yield a finite break-even point.';
  fig=bars([['Saved',round(hours)],['Upkeep',1]],' h');
 }
 if(k==='probe'){
  const req=n===7?'first':'sample-'+n;
  path=i===0?['Input '+n,'Queued','1 event']:i===1?['Read '+n,'Add 1',(n+1)+' · 2 events']:['Reopen store','Read same ID',(n+1)+' · 2 events'];
  choice=[ 'Queue '+n,'Start worker','Restart'][i];
  note=['Read the ID returned by enqueue. No result exists yet. Choose Start worker to complete the probe.','The worker writes the incremented result, the completion event and the job state together. Choose Restart to inspect the same ID.','The job remains complete after restart. The same input and request key produce no third event.'][i]+' A different input uses a separate key.';
  fig=chips(['+Key · '+req,'python3 manage.py '+['enqueue --key '+req+' --value '+n,'serve --port 8765','read RUN_ID'][i]]);
 }
 if(k==='depth'){
  path=['Root = 1','Depth '+n,n>8?'Blocked':'Allowed'];note=n>8?'The ninth level exceeds the example limit. No work is queued.':'Remaining depth on this path is '+(8-n)+'. Siblings do not consume each other’s depth.';
  fig=chips(Array.from({length:n},(_,j)=>(j<8?'+':'')+'L'+(j+1)));
 }
 if(k==='cost'&&n!=null){
  path=[n+' s overlap',(20-n)+' s elapsed','20 device-s'];note='Two ten-second jobs use 20 device-seconds in total. Subtract overlap only from elapsed time.';
  fig=chips(['+Elapsed · '+(20-n)+' s','+Device work · 20 device-s','Overlap · '+n+' s']);
 }
 if(k==='kernel'&&n!=null){

  const base=i?76:100,valid=100*n>=3*base;
  const pick=i?(valid?'Fix sync':'No candidate'):n<=24?'Fix spills':'Fix sync';
  path=[i?'Spill removed':'Spills 24 µs','Sync '+n+' µs',pick];
  if(!valid)note=i?'The spill plan was removed after promotion. Synchronization misses the 3% predicted gain gate, so no eligible candidate remains in this search.':'The synchronization estimate misses the 3% predicted gain gate. The spill plan is eligible.';
  else if(!i&&n===24)note='Both eligible plans offer 24 µs. Stable ID order places spill before sync.';
  else if(adjusted)note='Rank eligible plans against the '+base+' µs baseline. A changed estimate cannot establish a measured result. Verify the patch and reprofile after promotion.';
  fig=bars(i?[['Sync',n]]:[['Spills',24],['Sync',n]],' µs')+chips(['+Baseline · '+base+' µs','Minimum predicted gain · 3%',valid?'Sync eligible':'Sync below minimum']);
 }
 if(k==='pair'&&n!=null){
  note='Both variants start at 80 µs. Compare the candidate against the 76 µs control only after they both pass correctness. This percentage compares R6 only. Later Rounds can change the final difference.';
  path=['Start at 80','76 vs '+n+' µs',n===76?'Equal latency':round(Math.abs(76-n)/76*100)+'% '+(n<76?'lower':'higher')];
  fig=bars([['Control',76],['Candidate',n]],' µs');
 }
 if(k==='branch'&&n!=null){
  path=[n+(n<=70?' ≤ ':' > ')+'70 µs',n<=70?'True':'False',n<=70?'Exit':'Repeat'];note=n<=70?'The measured value meets the goal. End this Loop.':'The runtime follows the repeat edge if there is another Round available.';
 }
 if(k==='assert'&&n!=null){
  const x=i?76:69;path=['Applicable',x+(x<=n?' ≤ ':' > ')+n+' µs',x<=n?'Pass':'Fail'];note=x<=n?'The observed value satisfies the typed limit.':'The observed value exceeds the limit by '+(x-n)+' µs. Retain the value and mark the assertion failed.';
 }
 if(k==='budget'&&n!=null){
  path=[n+' available',n?'Reserve 1':'Deny work',n?(n-1)+' slot'+(n===2?'':'s')+' left':'Keep baseline'];
  note=n?'The root ledger counts this activation once. A retry reuses the original reservation. '+(n===1?'A new activation would now be blocked.':'Other activations share the remaining allowance.'):'The root budget is exhausted. Block this activation and preserve the last verified result. A child cannot create extra budget.';
 }
 if(k==='usage'&&i===0){
  const subtotal=[0,1200,2500,4000,5500,7100,8000,9500,10500,11600,13000][n].toLocaleString('en-US');
  path=[n+' of 10',n?subtotal+' known':'No reports',n===10?'Total '+subtotal:'Total unknown'];note='Coverage is '+(10*n)+'%. '+(n===10?'All attempts reported usage.':'Never extrapolate a total from missing reports.');fig=chips(Array.from({length:10},(_,j)=>(j<n?'+':'')+'#'+(j+1)));
 }
 if(k==='retry'&&i===0){
  if(n===0){path=['Try 1 failed','No attempts left','Stop'];note='The transient error is retryable, but the configured limit permits no extra attempts.'}
  else note='The first retry succeeds. The two attempts share the same operation, input and Round. Unused retry allowance is '+(n-1)+'.';
  fig=chips(['+Op 42 · first attempt failed',n?'+Attempt 2 recovered':'Retry disabled','Maximum attempts · '+(n+1)]);
 }
 if(k==='pilot'&&n!=null){
  path=[n+' of 42','6 of 6 gates',n===42?'Pilot eligible':'Blocked'];
  note=n===42?'All 42 cases have passing evidence in this synthetic example. The six joint gates use one build and two clean stores.':(42-n)+' required case'+(n===41?' lacks':'s lack')+' passing evidence. Keep the gate closed.';
 }
 if(k==='parallel'&&n!=null){
  if(n===1){path=[i?'Right ready':'Left ready','1 of 2','Waiting'];note='An open group needs both distinct arm IDs. Advance the arrival index to deliver the next observation.'}
  fig=chips([n===2&&!i?'+2 distinct arms':'+1 distinct arm',n===2&&i?'Duplicate ignored':'No duplicate','Joins · '+(n===2&&!i?1:0)]);
 }
 if(k==='cycle'&&i===0&&$('alias').checked){choice='Back reference';path=['Root calls A','A calls root','Rejected'];note='The root is on the active path. Resolve aliases before checking this condition.'}
 if(k==='wiki'){
  const verified=$('receipt').checked;
  const logOK=verified&&i===2&&$('aux').querySelector('#ciReview')?.checked!==false;
  const released=verified&&i>0&&$('aux').querySelector('#finalReview')?.checked!==false;
  const denied=i===1&&!!$('aux').querySelector('#denied')?.checked;
  const nsearch=Number($('aux').querySelector('#unchanged')?.value??2);
  const more=i===1&&nsearch<2;
  if(denied){choice='Required access denied';path=['Required lookup','Access denied','Failed'];note='Stop before the protected read. Record access_denied. A refused lookup supplies no evidence about whether the R2 log exists. Release no answer.'}
  else if(!verified){choice=choice+' · unreviewed';path=['Source available','Review missing','Blocked'];note='Record independent access and review before relying on either claim. The Writer receives no approved excerpt in this example.'}
  else if(i===2&&!logOK){choice+=' · incomplete review';path=['R2 log present','Reject approval','invalid_output'];note='The Source Reviewer submitted approval without a current read. Reject the batch before writing. Recheck E14@1 with the independent reviewer.'}
  else if(more&&released){choice='Iteration '+(2+nsearch);path=['C7 reviewed','Q2 unresolved','Research again'];note='The authorized search has not resolved Q2. The count of unchanged searches is '+nsearch+' of 2. Send Q2 back to the Researcher. Withhold publication.'}
  else if(i>0&&!released){choice+=' · draft';path=['Sources checked','Final review due','Hold'];note='The Writer can draft from reviewed excerpts. No current final approval covers this draft. Keep the publication gate closed.'}
  const eligible=!!(!denied&&!more&&released&&(i===1||logOK));
  fig=denied?chips(['Required read refused','No findings inferred','No release']):chips([i&&verified?'+C7 · E12@2':'C7 · pending',logOK?'+C9 · E14@1':'C9 · pending',eligible?(i===2?'+Release C7 and C9':'+Release C7 only'):'No release']);
 }

 if(k==='profile'){
  const keys=['latencyUs','bandwidth','occupancy','l2_hit'];
  const values=['Latency 76 µs','Bandwidth 315 GB/s','Occupancy 68%','L2 hit rate 87%'];
  const ids=[...document.querySelectorAll('[data-bit]:checked')].map(t=>+t.dataset.bit).filter(t=>t>=0&&t<4);
  const absent=i===0||(i===2&&$('omitL2').checked);
  const sourceIds=absent?['bandwidth','occupancy']:['bandwidth','occupancy','l2_hit'];
  if(i>0&&$('reorder').checked)sourceIds.reverse();
  const draft=ids.join(',')!==(i===2?'0,1,3':'0,1');
  const projected=ids.filter(idx=>idx>0);
  const counters=projected.filter(idx=>sourceIds.includes(keys[idx]));
  if(draft)choice='Edited projection · draft';
  if(absent&&i===2)choice+=' · original source';
  if(!ids.includes(0)||projected.length!==counters.length){
   const missing=ids.includes(0)?'l2_hit':'latencyUs';
   path=['2 input ports','Missing '+missing,'Blocked'];
   note='The projected payload lacks a required field. Restore '+missing+' before dispatch. No model call was made.';
   fig=chips(['No Analyst payload','Calls · 0']);
  }else{
   path=[(draft?'Draft':i===2?'Map B':'Map A')+' · '+counters.length+' counter'+(counters.length===1?'':'s'),'Goal 70 µs','2 input ports'];
   note=(draft?'The draft changes the selected counters. The saved mappings remain unchanged. ':i===1?'The source has a new L2 row. Map A still passes the same counters. ':i===2?'Only the adopted projection adds L2 to the Analyst input. ':'Map A selects bandwidth by ID. ')+'Latency exceeds the goal by 6 µs. The Analyst receives no private trace metadata or bytes.';
   fig=chips(ids.map(j=>'+'+values[j]))+chips(['gapUs · 6','usedIds · '+(counters.map(j=>keys[j]).join(', ')||'none')]);
  }
  const pool=GUIDE.profileSamples;
  const source=absent?pool.initial:$('reorder').checked?pool.reordered:pool.expanded;
  const rows=sourceIds.map(id=>source.profile.counters.find(row=>row.id===id));
  const invalid=!absent&&$('badUnit')?.checked;
  if(invalid){
   path=['Source validation','Wrong L2 unit','Blocked'];
   note='The L2 hit rate requires % and a value from 0 to 100. Reject 87 GB/s before projection, even when Map A omits L2. No model call was made.';
   fig=chips(['No Analyst payload','Calls · 0']);
  }else if(path[2]!=='Blocked'){
   const selected=counters.map(idx=>rows.find(row=>row.id===keys[idx]));
   const envelope={agentInput:{profile:{latencyUs:source.profile.latencyUs,counters:selected},goalUs:source.goalUs},terminalOutput:{analysis:{gapUs:source.profile.latencyUs-source.goalUs,usedIds:selected.map(row=>row.id)}}};
   const same=JSON.stringify(envelope)===JSON.stringify(pool[i===2?'B':'A']);
   fig+='<details class="payload"><summary>Inspect Analyst input and terminal output</summary><p>'+(draft?'Unsaved projection':same?'Input and terminal output match expected-'+(i===2?'B':'A')+'.json':'Different from the saved fixture')+' · Local example only</p><pre>'+esc(JSON.stringify(envelope,null,2))+'</pre></details>';
  }

  fig=chips(['Source order · '+sourceIds.join(', ')])+fig;
 }
 if(k==='data'&&i<2){
  const fld=(id,def)=>{const val=$('aux').querySelector('#'+id)?.value??String(def);return String(val).trim()===''?NaN:Number(val)};
  const checked=id=>!!$('aux').querySelector('#'+id)?.checked;
  const a=fld('recordUs',76),b=fld('recordB',315),o=fld('recordOcc',68),added=checked('addCounter'),rev=checked('sourceOrder');
  if(!i){
   if($('extraField'))$('extraField').hidden=!added;
   if(!Number.isFinite(a)||a<0||(added&&(!Number.isFinite(o)||o<0||o>100))){
    path=['Record draft','Invalid field','Blocked'];note='Enter a non-negative latency and a percentage in the range 0–100 if the field is enabled. A blank has no numeric value.';
   }else{
    if(a!==76||added){path=[a+' µs',added?'2 fields':'1 field','Draft valid'];note='The new values belong to a local draft. Only the projected latency reaches the original consumer. A new optional field adds no port.'}
    fig=chips(['+latencyUs · '+a,...(added?['+occupancy · '+o+'%']:[]),'Input ports · 1','Reviewed source · 76 µs']);
   }
  }else if(!Number.isFinite(b)||b<0){
   path=['Collection draft','Invalid B','Blocked'];note='Supply a non-negative bandwidth. Do not infer a missing value from the position of row B.';
  }else{
   let rows=['Row A · 240 GB/s','+Row B · '+b+' GB/s'];if(rev)rows.reverse();
   if(rev||b!==315){path=[rev?'B then A':'A then B','Lookup key B',b+' GB/s'];note='The binding still resolves B. Only editing the value under B changes the consumer’s observation.'}
   fig=chips([...rows,'Lookup B · '+b+' GB/s']);
  }
 }
 if(k==='skill'||k==='data'&&i===2){
  const skill=k==='skill',edit=freeText!==(skill?originalInstruction:originalDraft);
  const bytes=new TextEncoder().encode(freeText).length;
  path=[skill?'Instruction line':'Markdown draft',bytes+' UTF-8 bytes',edit?(skill?'1 changed file':'Draft differs'):'Unchanged'];
  if(!freeText.trim()){choice='Empty draft';path[2]='Review required';note='The draft contains no text to review. The published revision stays pinned.'}
  else if(skill){
   note=edit?'Only the instruction line differs from the original in this example. The old pin remains active until a reviewed revision is adopted.':'The original instruction has been restored. The package has no pending change.';
   fig=chips(['SKILL.md · '+(edit?'changed':'original'),'+2 attachments unchanged','File flags preserved','Final newline preserved']);
  }else{
   note=edit?'The draft has changed. Existing citations still resolve to the immutable v1 source. Publishing requires a separate review.':'Edit the sentence above to create a draft change. The reviewed document remains at v1.';
   fig=chips(['+C7 · document v1',edit?'Draft · review pending':'Draft · equal to v1']);
  }
  if(freeText!==(skill?(i===1?editedInstruction:originalInstruction):originalDraft)&&freeText.trim())choice='Custom draft';
 }
 if(k==='goal'){
  fig=chart(i<2?[130,120,110,100,90,80,76]:[130,120,110,100,90,80,76,69]);
  fig+=chips(['R6 check · failed',i===0?'Parent still sees 80 µs':'+R7 input · 76 µs',['Paused before seal','R7 ready','Execution complete'][i]]);
 }
 if(k==='fork'){
  const cut=[7,5,5,6][i];
  fig=chart(i===2?[130,120,110,100,90,80,68]:[130,120,110,100,90,80,76,69],i===3?68:70,cut);
  fig+=chips([i?'Inherited · R1–'+cut:'Recorded · R1–7',['0 new calls','+Fresh · R6 and R7','+Fresh · R6 only','+Fresh · R7 only'][i],['Read-only replay','Completed','Completed','Partial · budget_exhausted'][i]]);
 }
 if(k==='diff'){
  fig=i===0?chips(['+First difference · Skill pin','Then · plan','Then · measurement']):i===1?chips(['Reference · 69 µs','+New run · 69 µs','Distinct calls']):chips(['Reference · 69 ≤ 70 · completed','+Branch · 69 > 68 · partial']);
 }
 if(k==='nested'){
  fig=bars(i===3?[['Entry',100],['Local 1',99],['Local 2',98]]:[['Entry',i===2?76:100],['Observed',[99,76,69][i]]],' µs');
  fig+=chips(['Local gain gate · 3%',['Child repeats locally','+Return · 76 µs and 24 µs saved','+Return · 69 µs and 7 µs saved','Return · 100 µs and 0 µs saved'][i],['Parent waits','Parent repeats','Parent completes','Partial · round_exhausted'][i]]);
 }
 if(k==='identity'){
  fig=chips(['Run A','L0 · R6','call:6 → I6','L6 · local R5','check:R6.5','Attempt 2','Commit 50 · e50.1'].slice(0,[3,5,7][i]).map(s=>'+'+s));
 }
 if(k==='cut'){
  fig=chips(['50 · Check','51 · Seal','52 · Consume','53 · Carry'].slice(0,i+1).map(s=>'+'+s));
  fig+=chips([i<2?'Parent · 80 µs':'Parent · 76 µs',i<3?'R7 absent':'+R7 input · base:R7']);
 }
 if(k==='lineage')fig=chips([['base:R7 · 53','public:R6 · 52','Child seal · 51','verified:R6.5 · 50'],['check:R6.5 · try 2','sample:R6.5 · 45','fixture/R6.5'],['R7 entry · 53','Effective repeat','76 > 70 µs']][i]);
 if(k==='convert')fig=chips(['+Role · Validator','+Threshold · 3%','+Skill · Validate gain','+Read measurements',i===1?'Editor · Step 1 selected':'Parent canvas']);
 if(k==='add')fig=chips(['Public output · Validator',i===2?'+Workflow / Audit v1':i===1?'+Draft / New leaf':'+Leaf / Reviewer v2','Call ID · site-2',i===1?'Input binding required':'Input · result.v1']);
 if(k==='pins')fig=chips(['+Current A · '+(i===0?'v1':'v2'),'Current B · v1','Run 42 · v1']);
 if(k==='rollback')fig=chips(['+Caller A · '+(i===0?'s2':i===1?'unchanged':'s1'),'Caller B · s1','Original run · s1']);
 if(k==='isolate')fig=chips(['+Writer · drafting Skill',i===0?'+Approved excerpts':i===1?'Private notes excluded':'Tool request denied','No reviewer session','No tool delegation']);
 if(k==='db'||k==='boot'||k==='backup')fig=chips(['Reference · CPython 3.12','SQLite 3.37+ · WAL',k==='backup'&&i>0?'Separate working copy':'Default · var/studio.sqlite3']);
 if(k==='canvas'){
  fig=chips(['Analyst','Validator','Decision'].map((s,j)=>(j===i?'+':'')+s));
  fig+='<p>Selected operations from R6. The Engineer and Profiler run between the Analyst and Validator.</p>';
  fig+=chips([['Input · 80 µs','Analyst · v1','Plan · Reduce spills'],['Input · 80 µs','Input · 76 µs','Gain gate · 3%'],['Verified · 76 µs','Goal · 70 µs','Repeat allowed']][i]);
 }
 if(k==='limit2'){
  path=['69 µs at R2',i?'Goal 68 µs':'Goal 70 µs',i?'Partial':'Completed'];
  note=i?'The parent requests a repeat. Its two-Round limit prevents R3. The recorded exit reason is budget_exhausted.':'The parent meets the target in its final permitted Round. The recorded exit reason is target_met.';
  fig=bars([['Entry',100],['Round 1',76],['Round 2',69]],' µs');
 }
 return {path,note,fig,choice};
}
const frame=['Input','Operation','Outcome'];
function paint(){
 const r=result();
 r.fig=workflowView(lab.key,sel,number)+r.fig;
 const draw=(v,j)=>'<button class="step '+(/blocked|denied|partial|reject|failed|fail$|hold$|halt$|waiting|unknown|defer|paused|budget spent|conflict|fenced|unverified|no candidate|inconclusive|stop migration|block release|repair input|no write$|accepted = false|review required|expired|invalid output|conflict|unresolved|not eligible|waiting/i.test(v)?'warn':'')+'" aria-pressed="'+(j===focus)+'" data-step="'+j+'"><small>0'+(j+1)+' / '+frame[j]+'</small><b>'+esc(v)+'</b></button>';
 $('trace').innerHTML='<div class="steps">'+r.path.map(draw).join('<div class="join"></div>')+'</div>'+r.fig;
 $('note').textContent=r.note;
 $('delta').innerHTML=focus==null?'':'<b>'+frame[focus]+' · current setting</b>'+chips(['+'+r.choice+' · '+r.path[focus]])+'<div style="margin-top:12px">Original presets</div>'+chips(lab.choices.map(([l,p])=>l+' · '+p[focus]));
 $('current').textContent=r.choice;
}
function choose(n){
 sel=n;focus=null;
 if(shortcuts[item.id]&&$('recorded'))$('recorded').href='#'+item.id+'/'+startAt(item.id,n);
 $('picks').innerHTML=lab.choices.map(([name],i)=>'<button data-choice="'+i+'" class="'+(i===sel?'active':'')+'" aria-pressed="'+(i===sel)+'">'+esc(name)+'</button>').join('');
 inputs();paint()
}
function render(){
 const [fragment,eid,mode,ref,...extra]=location.hash.slice(1).split('/');
 let version;
 if(mode!==undefined){
  try{version=mode==='v'&&ref&&!extra.length?decodeURIComponent(ref):'!invalid'}catch{version='!invalid'}
 }
 item=get(fragment.toUpperCase())||get(document.body.dataset.page)||get('D01');
 if(fragment&&!get(fragment.toUpperCase())||eid!==undefined&&(!fragment||!eid||!shortcuts[item.id])){
  document.title='Unknown guide link | Agent Systems';
  $('main').innerHTML='<h1>Unknown guide link</h1><p>This address does not identify a guide entry or recording. Search by ID or open the guide below.</p><p><a href="#D01">Start at D01</a></p>';
  lab=labs[item.key];tab=list.findIndex(row=>row.includes(item));
  state.reading=null;state.lastItem=null;state.preset=null;state.knob=null;
  hideRail();$('search').value='';showRail();window.scrollTo(0,0);return
 }
 lab=item.exercise||labs[item.key];
 tab=list.findIndex(x=>x.includes(item));
 const row=list[tab],pos=row.indexOf(item),base=item.choices,exam=item.expected;
 const name=item.label||item.title;
 const caption=base?item.chapter:item.chapter.replaceAll(' | ',' · ');
 const origin=labs[item.key];
 document.title=item.id+' · '+name+' | Agent Systems';
 let out='<div class="crumb"><b>'+item.id+'</b><span>/</span>'+esc(caption)+'<span class="pg">'+(item.page?'PDF p. '+item.page+(item.field?' · '+item.field.page:'')+(item.workedPage?' · Example p. '+item.workedPage:''):'Self-check')+'</span></div><h1>'+esc(name)+'</h1><p class="lead">'+enrich(item.desc)+'</p>';
 if(shortcuts[item.id]){
  if(eid){
   if(!state.reading&&item.id===state.lastItem){state.preset=sel;state.knob=number}
   state.reading=item.id;
   document.title=item.id+' · Nested Loop inspector | Agent Systems';
   $('main').innerHTML=eventPage(item,eid,version);
   hideRail();$('search').value='';showRail();window.scrollTo(0,0);
   const here=GUIDE.recording.event.find(a=>a.event_id===eid);
   if(version&&here)$('main').querySelector('.value-trace')?.scrollIntoView?.({block:'start'});
   else if(here&&['round_close','run_completed'].includes(here.kind))$('main').querySelector('.snapcontrol')?.scrollIntoView?.({block:'start'});
   return;
  }
  out+='<div class="snapopen"><span><strong>Inspect a nested Loop</strong> · 7 outer Rounds, 11 local Rounds, 199 events</span><a id="recorded" href="#'+item.id+'/'+startAt(item.id,item.start)+'">'+(lab.key==='assert'?'Recorded check · 76 vs 70 µs →':'Open recorded run →')+'</a></div>';
 }
 if(item.answers){
  let reverse=parseInt(item.id.replace(/\D/g,''),10)*17%13>5;
  out+='<div class="panel quiz"><div class="label">Your decision</div><h2>'+esc(item.question)+'</h2><div class="pick">'+(reverse?[1,0]:[0,1]).map(i=>'<button data-answer="'+i+'">'+esc(item.answers[i])+'</button>').join('')+'</div><p id="verdict" aria-live="polite"></p></div>';
 }
 if(exam)out+='<div class="caseinfo">'+esc(item.scope)+' · '+esc(item.source)+'</div><div class="panel answer"><label for="predict"><b>What should happen?</b></label><textarea id="predict" rows="2" placeholder="Predict the result before revealing the answer."></textarea><details class="details"><summary>Show expected result</summary><p>'+enrich(exam)+'</p><p>Self-check only. A product pass requires evidence from a real run.</p></details></div>';
 if(exam&&item.contract){
  const c=item.contract;
  out+='<details class="contract"><summary>Implementation contract · '+esc(item.id)+'</summary><p><code>V13/'+esc(c.source)+'</code> · line '+c.line+' · '+esc(c.module)+'</p><b>Original procedure</b><p>'+esc(c.procedure)+'</p><b>Required behavior</b><p>'+esc(c.proof)+'</p>'+(c.source==='acceptance/Architecture.md'?'<p>The earlier M1 pilot is due at build stage M5. M2 identifies extended integration at M6. Follow Build_Order.json for delivery order.</p>':'')+'<small>Unverified in the product. Use the complete source for setup and exceptions. Record the revision, actual output, verdict and evidence in the implementation repository.</small></details>';
 }

 if(!base)out+='<div class="kicker" style="margin:12px 0">'+(lab.key==='limit2'?'Parent limit example':(item.exercise?'Exercise · Related demo · ':'Related illustration · ')+link(origin,origin.id+' / '+origin.title))+'</div>';
 out+='<div class="panel"><div class="chooser"><div class="bar"><h2>'+esc(lab.ask)+'</h2><button id="reset">↺ Reset</button></div><div class="pick" id="picks"></div><div id="aux" class="supplement"></div></div><div class="scene" id="trace" aria-live="polite"></div><div id="delta"></div><div class="explain"><article><div class="label">What happened</div><h3 id="current"></h3><p id="note" aria-live="polite"></p></article><article><div class="label">'+(base?'Try next':'What to watch')+'</div><h3>'+esc(base?'Compare the steps':item.exercise?(item.expected?'Case-specific rule':lab.title):origin.title)+'</h3><p>'+enrich(base?(lab.tip||'Select a step to compare it across the original presets. Change one setting and inspect the current outcome.'):(lab.key==='limit2'?'Both runs share the same verified values. Only the goal changes.':item.watch||origin.desc))+'</p></article></div>';
 out+='<div id="records"><details class="details"><summary>Compare the original presets</summary>'+lab.choices.map(([l,p,n])=>'<div class="compare"><strong>'+esc(l)+'</strong><p>'+esc(p.join(' → '))+'</p><p>'+esc(n)+'</p></div>').join('')+'</details>';
 if(lab.extra)out+='<details class="details" open><summary>'+esc(lab.extra[0])+'</summary><pre>'+esc(lab.extra[1])+'</pre></details>';
 out+='</div></div>';
 if(base&&item.field)out+='<section class="field"><div class="label">Field guide · p. '+item.field.page+'</div><h3>'+esc(item.field.title)+'</h3><p>'+enrich(item.field.body)+'</p></section>';
 if(item.id==='D51'||item.id==='D52')out+='<div class="related">'+cases.filter(x=>/^G[1-6]$/.test(x.id)).map(x=>link(x,x.id+' · '+x.title)).join('')+'</div>';
 if(!exam){
  let sub=all.filter(x=>x!==item&&x.key===item.key&&!x.choices&&lab.key!=='limit2');
  if(sub.length)out+='<details class="details extra"><summary>Related requirements and checks ('+sub.length+')</summary><div class="related">'+sub.map(x=>link(x,x.id+' · '+(x.label||x.title))).join('')+'</div></details>';
 }
 out+='<nav class="nav">'+(pos?link(row[pos-1],'← '+row[pos-1].id):'<span></span>')+'<span class="muted">'+(pos+1)+' of '+row.length+'</span>'+(pos<row.length-1?link(row[pos+1],row[pos+1].id+' →'):link(get('D01'),'Back to start'))+'</nav><div class="foot"><span>Illustrative data only. No model, database or external service is called. Predictions stay in this tab until reset or reload. Presets reset when you change examples.</span><b>V13.7</b></div>';
 const restore=state.reading===item.id&&state.lastItem===item.id&&Number.isInteger(state.preset);
 $('main').innerHTML=out;choose(restore?state.preset:item.start||0);
 if(exam)$('predict').value=predictions.get(item.id)||'';
 if(restore&&state.knob!=null&&$('aux').querySelector('#knob')){number=state.knob;$('knob').value=String(number);paint()}
 state.knob=null;
 state.reading=null;state.lastItem=item.id;state.preset=null;
 hideRail();$('search').value='';showRail();window.scrollTo(0,0)
}
$('brand').href='#D01';
document.addEventListener('click',e=>{
 const t=e.target.closest('button,a');if(!t)return;const x=t.dataset;
 if(x.answer!=null){
  for(const el of document.querySelectorAll('[data-answer]'))el.className='';
  t.className=+x.answer?'wrong':'right';
  $('verdict').textContent=+x.answer?'This choice conflicts with the requirement. Review the rule above and try again.':'Correct. '+item.answers[0].replace(/[.]$/,'')+'. Explore the example below to see the relevant behavior.';
 }
 if(t.id==='menu'){const shown=document.body.classList.toggle('shown');t.setAttribute('aria-expanded',String(shown));if(shown)$('search').focus()}
 if(t.classList.contains('studio')){
   e.preventDefault();state.scroll=window.scrollY;hideRail();
   $('shell').hidden=true;$('top').hidden=true;$('workshop').hidden=false;
   document.body.classList.add('in-studio');
   if(!$('work').hasAttribute('src'))$('work').src=t.href;
   $('closework').focus();return;
 }
 if(t.id==='closework'){studioClose();return}
 if(t.id==='reset'){
   predictions.delete(item.id);
   $('aux').innerHTML='';choose(item.start||0);
   if($('verdict')){$('verdict').textContent='';document.querySelectorAll('[data-answer]').forEach(el=>el.className='')}
   if($('predict')){$('predict').value='';document.querySelector('.answer details').open=false}
   document.querySelectorAll('#records details').forEach(el=>el.open=el.querySelector('pre')!=null)
 }
 if(x.choice!=null){choose(+x.choice);$('picks').children[sel].focus({preventScroll:true})}
 if(x.step!=null){focus=focus===+x.step?null:+x.step;paint();$('trace').querySelectorAll('.step')[+x.step].focus({preventScroll:true})}
 if(x.tab!=null){tab=+x.tab;$('search').value='';showRail();$('links').scrollTop=0;$('tabs').querySelector('[data-tab=\"'+tab+'\"]')?.focus()}
 if(x.to)location.hash=x.to;
 if(t.tagName==='A'&&!location.hash.includes('/')&&t.getAttribute('href')==='#'+item.id){e.preventDefault();hideRail();$('search').value='';tab=list.findIndex(x=>x.includes(item));showRail();window.scrollTo(0,0)}
});
document.addEventListener('input',e=>{
 let t=e.target;
 if(t.id==='search'){showRail();$('links').scrollTop=0;return}
 if(t.id==='predict'){predictions.set(item.id,t.value);return}
 if(!t.closest('#aux'))return;
 if(t.id==='knob')number=+t.value;
 if(t.id==='draft')freeText=t.value;
 paint()
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.body.classList.contains?.('shown')){hideRail();$('menu').focus()}
 if(e.key==='Enter'&&e.target.id==='search'){
   e.preventDefault();const first=$('links').querySelector('a');if(first){first.click();$('main').focus({preventScroll:true})}
 }});
window.addEventListener('hashchange',()=>{if(!$('workshop').hidden)studioClose();render();$('main').focus({preventScroll:true})});
render()
})();


