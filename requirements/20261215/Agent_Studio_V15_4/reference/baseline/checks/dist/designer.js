const Designer=(()=>{
'use strict';
const F=AgentFlow, E=esc, storage='agent-studio-graphs-v1', clone=F.copy;
const uid=()=> 'n'+Math.random().toString(36).slice(2,10);
const glyph={data:'box',agent:'cpu',branch:'branch',decision:'gate',loop:'repeat',end:'flag',approval:'check',fork:'fork',join:'branch'};
const verbs={next:'Next',yes:'True',no:'False',exit:'Limit reached',repeat:'Repeat',left:'Left',right:'Right',approved:'Approve',rejected:'Reject'};
const badge={pass:'Pass',fail:'Fail',unknown:'Unknown',skipped:'Skipped'};
let db={graphs:[F.kernel(),F.wiki()],current:0,cases:[]},saved=true;
// A draft can temporarily have unbound inputs. Reject unusable containers
// without treating a valid, unfinished graph as a failed import.
let sessionOnly=false,stored,storeWarning='';
try{stored=localStorage.getItem(storage)}catch{sessionOnly=true;saved=false}
function usableNode(n,depth){
 return n&&typeof n.id==='string'&&/^[A-Za-z][A-Za-z0-9_-]*$/.test(n.id)&&
   typeof n.name==='string'&&Object.hasOwn(F.labels,n.k)&&Number.isFinite(n.x)&&Number.isFinite(n.y)&&
   Array.isArray(n.inputs)&&n.inputs.every(i=>i&&typeof i.ref==='string')&&Array.isArray(n.out)&&n.out.length&&n.out.every(o=>o&&typeof o.key==='string')&&
   (n.child?usableDraft(n.child,depth+1):n.k!=='agent'||Object.hasOwn(F.ops,n.op));
}
function usableDraft(g,depth=1){
 return depth<=8&&typeof g?.name==='string'&&Array.isArray(g.nodes)&&g.nodes.length&&g.nodes.every(n=>usableNode(n,depth))&&
   [g.breaks,g.checks].every(items=>Array.isArray(items)&&items.every(i=>i&&typeof i.id==='string'&&typeof i.node==='string'));
}
if(stored!=null)try{
 const d=JSON.parse(stored);
 if(Array.isArray(d?.graphs)&&d.graphs.length&&Number.isInteger(d.current)&&d.graphs[d.current]&&
   d.graphs.every(g=>usableDraft(g))&&Array.isArray(d.library??[])&&(d.library??[]).every(a=>a?.pin&&usableNode(a,1))&&
   Array.isArray(d.cases??[])&&(d.cases??[]).every(t=>t&&usableDraft(t.g)))db=d;
 else throw Error();
}catch{sessionOnly=true;saved=false;storeWarning='Unreadable saved workspace preserved. Export new work before closing.'}
db.library??=[];db.cases??=[];
let insertRoute='',restorePan=null,cursor=null;
const pinned=()=>!!s&&cursor?.run===s;
const visible=e=>!pinned()||e.index<=cursor.index;
const camera=()=>({x:$('fscroll')?.scrollLeft||0,y:$('fscroll')?.scrollTop||0});
const position=()=>({site,selected,zoom,pan:camera()});
const snapshot=()=>({g:clone(root()),...position()});
let draftPosition=null;
const viewports=new Map();
let active=false,site='',selected='validator',pane='node',tab='rounds',zoom=1,layer='Both',connect='',history=[],undo=[],redo=[],s=null,chosen=0,record=null,pausedOnFailure=true,notice='',ruleId='',archive=false,dragging=null,dragDock=null,dock=232;

const root=()=>archive?s.g:db.graphs[db.current],graph=(path=site,base=root())=>path.split('/').filter(Boolean).reduce((g,id)=>F.find(g,id).child,base);
const selectedNode=()=>F.find(graph(),selected)||graph().nodes[0];
const isLive=()=>s?.status==='paused'&&!archive;
function currentEvents(){
 if(!s)return [];
 const point=pinned()?s.events[cursor.index]:s.location;
 const events=s.events.filter(e=>visible(e)&&e.site===site&&e.round===chosen);
 // A call site may execute repeatedly in different parent/child iterations.
 // Show only one concrete invocation and iteration on the canvas.
 const anchor=point?.site===site?point:events.findLast(e=>
   !point||point.path.slice(0,Math.min(point.path.length,e.path.length)).every((r,i)=>r===e.path[i]));
 return anchor?events.filter(e=>e.invocation===anchor.invocation&&e.iteration===anchor.iteration):[];
}
const rowFor=id=>currentEvents().findLast(e=>e.node===id);
const here=()=>!pinned()&&s?.location?.site===site&&s?.location?.round===chosen?s.location:null;
const arr=(items,fn)=>items.map(fn).join('');
const json=v=>v===undefined?'Unavailable':JSON.stringify(v,null,2);
const display=v=>v===undefined?'Missing':typeof v==='string'?v:typeof v==='number'?String(v):JSON.stringify(v);
const expect=a=>a.cmp==='exists'?'exists':a.cmp==='unique'?'is unique':a.cmp+' '+a.value+(a.unit?' '+a.unit:'');
const cond=b=>b.path?b.path+' '+expect(b):'Always';
const ruleSummary=a=>(a.r?'R'+a.r+' · ':'')+(a.accepted?'Accepted · ':'')+(a.path||'output')+' '+expect(a);
const B=(action,title,cls='',ic='',tip='',more='')=>`<button type="button" data-act="${E(action)}" class="${cls}" ${tip?'title="'+E(tip)+'" aria-label="'+E(tip)+'"':''} ${more}>${icon(ic)}${title}</button>`;
const opt=(list,v)=>arr(list,k=>{let [key,label]=Array.isArray(k)?k:[k,k];return `<option value="${E(key)}" ${String(key)===String(v)?'selected':''}>${E(label)}</option>`});
const sel=(label,key,values,v)=>`<label>${E(label)}<select data-bind="${key}" aria-label="${E(label)}">${opt(values,v)}</select></label>`;
const input=(label,key,v,type='text',ph='')=>`<label>${E(label)}<input data-bind="${key}" type="${type}" ${type==='number'?'step="any"':''} placeholder="${E(ph)}" value="${E(v??'')}"></label>`;
const cb=(label,key,v)=>`<label class="fc"><input type="checkbox" data-bind="${key}" ${v?'checked':''}>${E(label)}</label>`;
const code=v=>`<pre>${E(json(v))}</pre>`;
const inline=(txt,cls='')=>`<span class="fpill ${cls}">${E(txt)}</span>`;
const title=(txt,action='')=>`<div class="fhead"><strong>${E(txt)}</strong>${action}</div>`;
const hint=txt=>`<p class="fhint">${E(txt)}</p>`;
// A reused Agent keeps its display name across sites. Disambiguate only
// collisions in the current graph so users can still identify each binding.
const siteLabel=(n,g=graph())=>g.nodes.some(a=>a.id!==n.id&&a.name===n.name)?n.name+' · '+n.id:n.name;
const findName=(id,g=graph())=>{const n=F.find(g,id);return n?siteLabel(n,g):'Unbound'};
const refs=n=>[['','Select data'],...(n.k==='end'?graph().nodes.filter(a=>a.k==='agent').map(a=>[a.id+'.@',siteLabel(a)+' · Original result']):[]),...graph().nodes.filter(t=>t!==n).flatMap(t=>t.out.map(o=>[F.ref(t.id,o.key),siteLabel(t)+' · '+o.key]))];
function save(){
 if(sessionOnly)return false;
 try{
  if(localStorage.getItem(storage)!==stored){
   storeWarning='Workspace changed in another tab. Export your draft before reloading.';
   saved=false;return false;
  }
  const value=JSON.stringify(db);
  localStorage.setItem(storage,value);stored=value;saved=true;storeWarning='';
 }catch{saved=false;storeWarning='Save failed. Export your draft before closing.'}
 return saved;
}
function chooseFirst(){selected=(F.find(graph(),'validator')||graph().nodes.find(n=>n.k==='agent')||graph().nodes[0])?.id;pane='node';ruleId='';connect=''}
function edit(fn,layout=false,liveBP=false,atomic=false,scope=site,durable=atomic){
 if(archive||pinned())return false;
 const before={...snapshot(),layout},priorPane=pane,priorSaved=saved,count=db.library.length;
 try{
  if(!layout){
   let current=root();
   for(const id of scope.split('/').filter(Boolean)){
    const owner=F.find(current,id);owner.draft=true;current=owner.child;
   }
  }
  fn();
  // Validate before committing a conversion, version, or live debugger change.
  if(atomic||liveBP&&isLive()){
   const issue=F.validate(root());if(issue)throw Error(issue);
  }
  if(!save()&&durable&&!sessionOnly)throw Error(storeWarning||'Save failed. The draft is unchanged. Export before retrying.');
 }catch(err){
  db.graphs[db.current]=before.g;db.library.length=count;saved=priorSaved&&!storeWarning;
  selected=before.selected;site=before.site;pane=priorPane;notice=err.message;return false;
 }
 redo=[];undo.push(before);if(undo.length>40)undo.shift();
 if(liveBP){if(isLive())graph(site,s.g).breaks=clone(graph().breaks)}
 else if(!layout&&s){
   stopRun('Stopped for editing');
   notice='Draft updated. Debug starts a new run.';s=null;record=null;chosen=0;tab='rounds';
   if(pane==='inspect')pane='node';
 }
 return true;
}
function stopRun(message){
 if(isLive()){s.status='stopped';s.message=message;s.pending=null}
}
// Project slots are append-only. Keep editor history per slot within this session.
// Leaving a snapshot must preserve the parked draft, never the snapshot's site.
const workspaces=new Map();
function switchGraph(i){
 const pos=archive?draftPosition:position();
 workspaces.set(db.current,{pos,undo,redo,views:pos?.views||new Map(viewports),layer});
 const prior=workspaces.get(i);
 cursor=null;draftPosition=null;stopRun('Stopped for workflow change');
 viewports.clear();db.current=i;site='';s=null;chosen=0;record=null;archive=false;tab='rounds';undo=prior?.undo||[];redo=prior?.redo||[];zoom=1;notice='';chooseFirst();
 insertRoute='';restorePan={x:0,y:0};layer=prior?.layer||'Both';
 if(prior?.pos){
  ({site,selected,zoom,pan:restorePan}=prior.pos);
  for(const [key,value] of prior.views)viewports.set(key,value);
 }
 save();paint();
}
function enter(){
 stop();dismissMenu();if($('deck'))leaveDeck();
 if(!active){active=true;if(!F.find(graph(),selected))chooseFirst()}
 paint();
}
function replay(){active=false;render()}
function at(loc,pin=false){
 cursor=pin&&Number.isInteger(loc.index)?{run:s,index:loc.index}:null;
 site=loc.site;selected=loc.node;chosen=loc.round;record=loc;pane='inspect';zoom=1;connect='';
}
function drive(step=false,restart=false){
 if(pinned()){if(s.location)at(s.location);paint();reveal();return}
 notice='';connect='';
 try{
   if(restart||!isLive()){
    if(archive){archive=false;site='';chooseFirst()}
    let err=F.validate(root());if(err){notice=err;pane='project';paint();return}
    stopRun('Restarted');
    s=F.create(root(),(history.at(-1)?.id||0)+1);history.push(s);if(history.length>24)history.shift();
   }
   F.advance(s,step,pausedOnFailure);
   if(s.location)at(s.location);
   tab='rounds';
 }catch(e){notice=e.message}
 paint();reveal();
}
function allChecks(run=s){
 return run?[...run.events.filter(e=>run!==s||visible(e)).flatMap(e=>e.checks.map(c=>({...c,site:e.site,event:e.index,round:e.round,roundPath:e.path,name:e.name}))),...(run===s&&pinned()?[]:run.missing)]:[];
}
const failures=run=>allChecks(run).filter(c=>c.status==='fail'||c.status==='unknown');
function outcome(run){
 const checks=allChecks(run);
 if(checks.some(c=>c.status==='fail'&&c.severity==='Required'))return 'Failed';
 if(run===s&&pinned())return 'Through #'+(cursor.index+1);
 if(run.outcome==='partial')return 'Partial';
 if(checks.some(c=>c.status==='unknown'&&c.severity==='Required')||run.missing.some(c=>c.severity==='Required')||run.status==='error')return 'Incomplete';
 return run.status==='done'?checks.length?(failures(run).length||run.missing.length?'Warnings':'Passed'):'No checks':run.status;
}
function projectLabel(g,i){
 return g.name+(db.graphs.some((t,j)=>i!==j&&t.name===g.name)?' · #'+(i+1):'');
}
function header(){
 const waiting=isLive()&&s.pending&&!pinned(),g=graph(),count=key=>g[key].filter(x=>x.on).length;
 return `<div class="ftop">
 <div class="fbrand"><span>${icon('studio',22)}</span>Agent Studio</div>
 <select aria-label="Workflow" class="fproject" data-bind="pick">${opt([...db.graphs.map((g,i)=>[i,projectLabel(g,i)]),['+','＋ New workflow']],db.current)}</select>
 ${B('new','＋ New','fnew','','New workflow')+B('project','','ficon','sliders','Workflow settings, tests & export')}
 <span class="fmock">Local simulation</span><div class="fgrow"></div>
 ${B('replay','Kernel replay','fghost','clock')+B('present','Present','fghost','layers')}
 <div class="fdiv"></div>
 ${archive?B('draft','Back to draft','primary','edit'):B('debug',pinned()?'Latest':waiting?'Awaiting approval':isLive()?'Continue':'Debug','primary','play',pinned()?'Return to latest (F5)':isLive()?'Continue (F5)':'Debug (F5)',waiting?'disabled':'')+B('step','Step','','fork','Step one node (F10)',waiting||pinned()?'disabled':'')+(isLive()&&!pinned()?B('stop','<i class="fsquare"></i>','','','Stop run'):'')}
 </div>
 <div class="fbar">
 ${B('palette','＋ Add Node',pane==='palette'?'soft':'','','Add Node')+B('connect',connect?'Cancel link':'Connect',connect?'soft':'fghost','branch','Connect two nodes')+B('undo','Undo','fghost','repeat','Undo edit (Ctrl+Z)',!undo.length||archive?'disabled':'')+(redo.length&&!archive?B('redo','Redo','fghost','','Redo edit (Ctrl+Shift+Z)'):'')}
 <div class="fdiv"></div>
 <select aria-label="Visible connections" data-bind="layer">${opt([['Both','All flows'],'Data','Control','Compute'],layer)}</select>
 <div class="fgrow"></div>
 ${B('breaks','<i class="fred"></i>Breakpoints <span>'+count('breaks')+'</span>',pane==='breaks'?'soft':'')+B('checks',icon('check')+' Assertions <span>'+count('checks')+'</span>',pane==='checks'?'soft':'')}
 </div>`;
}
function summary(n,e){
 const v=e?.output;
 if(e){
   if(e.outcome==='partial')return 'Partial · Loop limit';
   if(n.k==='approval')return e.route==='rejected'?(e.to?'Rejected · alternate path':'Rejected · stopped'):'Approved';
   if(n.k==='branch'||n.k==='loop')return (verbs[e.route]||e.route)+' · '+findName(e.to,graph(e.site,s.g));
   if(n.k==='decision')return display(v.actual)+' '+n.cmp+' '+n.target+' · '+v.value;
   // Domain labels are valid only for the handler that established them.
   // A user-provided field with the same spelling is not a measured result.
   const op=n.k==='agent'&&!n.child&&e.phase==='after'?n.op:null;
   if(op==='validate'&&Number.isFinite(v?.latency))return v.latency+' µs'+(Number.isFinite(v.gain)?' · '+display(v.gain)+'%':'');
   if(op==='profile'&&Number.isFinite(v?.sample))return v.sample+' µs';
   if(op==='build'&&Number.isFinite(v?.candidate))return v.candidate+' µs';
   if(['plan','tile'].includes(op)&&typeof v?.plan==='string')return v.plan;
   if(op==='research'&&typeof v?.source==='string')return v.source;
   if(op==='write'&&typeof v?.claim==='string')return v.claim;
   if(op==='review'&&typeof v?.supported==='boolean')return v.supported?'Supported':'Unsupported';
   if(op==='verify'&&typeof v?.verified==='boolean')return v.verified?'Verified':'Unverified';
   return display(v);
 }
 if(n.k==='agent')return n.child?(n.pin&&!n.draft?'Pinned v'+n.pin.revision:'Edit workflow')+' · Steps '+n.child.nodes.filter(t=>!t.external&&t.k!=='end').length:F.ops[n.op][0];
 if(n.k==='approval')return n.approved===n.rejected?'Reject → Stop':'Wait for human input';
 if(n.k==='fork')return 'Two independent arms';
 if(n.k==='join')return 'Collect left and right';
 if(n.k==='decision')return (n.field||'value')+' '+n.cmp+' '+n.target;
 if(n.k==='loop')return 'Up to '+n.limit+' rounds';
 if(n.k==='branch')return 'True / False';
 if(n.k==='data')return n.external?'From parent':String(n.value).replace(/\s+/g,' ');
 return 'Workflow output';
}
const W=226,H=110;
function dims(){return {w:Math.max(890,...graph().nodes.map(n=>n.x+W+34)),h:Math.max(490,...graph().nodes.map(n=>n.y+H+39))}}
function path(a,b,route,offset=0){
 let ax=a.x+W/2,ay=a.y+H/2+offset,bx=b.x+W/2,by=b.y+H/2+offset,dx=bx-ax,dy=by-ay;
 if(route==='repeat'&&Math.abs(dx)<100||Math.abs(dy)>210&&Math.abs(dx)<100){
  const side=ax>460?-1:1,u=ax+side*(W/2+38)+offset;
  if(route==='repeat'){ay-=25;by+=32}
  return `M ${ax+side*W/2} ${ay} H ${u} V ${by} H ${bx+side*(W/2+3)}`
 }
 if(Math.abs(dx)>440&&Math.abs(dy)<60){
  const y=ay+H/2+23+offset;
  return `M ${ax} ${ay+H/2-offset} V ${y} H ${bx} V ${by+H/2-offset+3}`
 }
 if(Math.abs(dx)<80){
  let sign=dy>0?1:-1;
  return `M ${ax+offset} ${ay+sign*H/2-offset} V ${(ay+by)/2} H ${bx+offset} V ${by-sign*(H/2+3)-offset}`
 }
 if(Math.abs(dy)>55){
  let sign=dy>0?1:-1;
  return `M ${ax+offset} ${ay+sign*H/2-offset} V ${ay+sign*(H/2+23)} H ${bx+offset} V ${by-sign*(H/2+3)-offset}`
 }
 let sign=dx>0?1:-1;
 return `M ${ax+sign*W/2} ${ay} H ${(ax+bx)/2} V ${by} H ${bx-sign*(W/2+3)}`
}
function wires(preview=null){
 const g=graph(),{w,h}=dims(),edges=[];
 const edge=(a,b,k,input=null,offset=-4)=>{
  const isData=!!input;
  if(!b||!a||a===b||layer==='Compute'||layer===(isData?'Control':'Data'))return;
  let tint=isData?'#148985':'#7965cc',d=path(preview?.id===a.id?preview:a,preview?.id===b.id?preview:b,isData?'data':k,offset),id=isData?'fd':'ft';
  const run=rowFor(a.id),event=rowFor(b.id);
  // Parallel events serialize the left arrival as "await right". Draw the
  // two logical control paths, without adding a cross-arm dependency.
  const shared=a.k==='branch'&&a.yes===a.no;
  const traced=isData?!!event&&Object.hasOwn(event.inputs||{},k):
    a.k==='fork'&&k==='right'?!!run&&!!event:
    b.k==='join'&&run?.route==='await right'?true:
    run?.to===b.id&&(run.route===k||shared);
  let label=!isData&&k!=='next'?k==='exit'?'Limit':k==='repeat'?'Repeat':shared?'True / False':verbs[k]:'';
  let lx=a.x+W+38,ly=a.y+H/2-15;
  if(k==='repeat'){lx=a.x+W+35;ly=a.y+12}
  if(Math.abs(a.x-b.x)>440){lx=(a.x+b.x+W)/2;ly=a.y+H+24}
  else if(k!=='repeat'&&b.x<a.x)lx=a.x-38;
  else if(k!=='repeat'&&Math.abs(b.x-a.x)<80){lx=a.x+W/2+27;ly=(a.y+b.y+H)/2}
  edges.push(`<path d="${d}" fill="none" stroke="${tint}" stroke-width="${traced?3:1.9}" stroke-linejoin="round" ${isData?'stroke-dasharray="5 4"':''} marker-end="url(#${id})"><title>${E(siteLabel(a)+' · '+(isData?(input.ref.endsWith('.@')?'Original result':input.ref.split('.')[1])+' → '+siteLabel(b)+' · '+k:k+' · '+siteLabel(b)))}</title></path>${label?`<text x="${lx}" y="${ly}" text-anchor="middle" stroke="#f8f9fe" stroke-width="5" paint-order="stroke" fill="#5c4bad" font-size="13" font-weight="600">${label}</text>`:''}`);
 };
 for(const n of g.nodes){
  for(const k of F.routes(n))if(!(k==='rejected'&&n.approved===n.rejected||k==='no'&&n.yes===n.no))edge(n,F.find(g,n[k]),k);
  // Separate coincident data paths and label both ports. Control still
  // occupies its own lane, even for an input literally named "repeat".
  const pairs=new Map();
  for(const a of n.inputs){
   const id=a.ref.split('.')[0];if(!pairs.has(id))pairs.set(id,[]);
   pairs.get(id).push(a);
  }
  for(const [id,inputs] of pairs){
   const producer=F.find(g,id),step=Math.min(9,32/Math.max(1,inputs.length-1));
   inputs.forEach((a,j)=>edge(producer,n,a.key,a,9+j*step));
  }
 }
 return `<svg width="${w}" height="${h}" class="fwires"><defs>${arr([['fd','#148985'],['ft','#7965cc']],([id,c])=>`<marker id="${id}" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="${c}"/></marker>`)}</defs>${edges.join('')}</svg>`
}
function tile(n){
 const g=graph(),e=rowFor(n.id),live=here()?.node===n.id&&s.status==='paused',broken=g.breaks.some(a=>a.on&&a.node===n.id),checks=g.checks.filter(a=>a.on&&a.node===n.id),bad=e?.checks.some(a=>a.status==='fail'),label=summary(n,e);
 const state=bad?'fail':e?.checks.some(a=>a.status==='unknown')?'unknown':e?.checks.length&&e.checks.every(a=>a.status==='skipped')?'skipped':'';
 const verdict=state==='fail'?'Failed':badge[state]||checks.length+' check'+(checks.length>1?'s':'');
 return `<div id="tile-${n.id}" data-id="${n.id}" class="ftile fk-${n.k} ${n.id===selected?'fsel':''} ${live?'fhit':''} ${bad?'fbad':''} ${layer==='Compute'&&n.k!=='agent'?'ffade':''}" style="left:${n.x}px;top:${n.y}px">
  <button data-act="node:${n.id}" class="fnode" aria-label="${E(F.labels[n.k]+' '+n.name)}">
   <span class="fkind">${icon(n.child?'layers':glyph[n.k],16)}${n.child?'Agent · workflow':F.labels[n.k]}${live?' · Paused':e?' · Ran':''}</span>
   <strong>${E(n.name)}</strong><span class="fval" title="${E(label)}">${E(label)}</span>
  </button>
  ${B('toggle:'+n.id,'<i></i>','fbreak '+(broken?'fon':''),'',(broken?'Disable':'Set')+' breakpoint on '+n.name)}
  <div class="fout">${B((n.k==='data'?'node:':'outputs:')+n.id,icon('box',14)+' '+(n.k==='data'?(n.external?'View inputs':'Edit data'):n.out.length+' output'+(n.out.length===1?'':'s')),'fport','',(n.k==='data'?(n.external?'View inputs of ':'Edit data of '):'Edit outputs of ')+n.name)}${checks.length?B('nodechecks:'+n.id,icon('check',14)+' '+verdict,'fport '+(state?'f'+state:'fgood'),'','Assertions on '+n.name):''}</div>
 </div>`;
}
function board(){
 let {w,h}=dims();
 return `<div class="fboard">
 <div class="fcrumb">${site&&!archive?B('back','Back to caller','soft')+inline('Workflow Editor','purple'):''}${B('root',icon('studio',16)+' '+E(root().name),'fghost','','Go to workflow root · '+root().name)+arr(site.split('/').filter(Boolean),(id,i)=>' / '+B('up:'+(i+1),E(findName(id,graph(site.split('/').slice(0,i+1).join('/')))),'fghost'))}<div class="fgrow"></div>${archive?inline('Run snapshot'):inline(saved?'Saved locally':'Session only')}</div>
 <div id="fscroll"><div id="fsize"><div id="fscene" style="width:${w}px;height:${h}px">${wires()+arr(graph().nodes,tile)}</div></div></div>
 <div class="flegend">${connect?'<b>Choose a destination for '+E(findName(connect))+'</b>':'<span><i></i> Control</span><span><i></i> Data</span><span class="fmicro">Drag to move · Click a circle to break</span>'}<div class="fgrow"></div>${B('minus','−','fmini','','Zoom out')+B('fit','Fit','fmini')+B('plus','＋','fmini','','Zoom in')}</div>
 </div>`
}
function resize(){
 if(!$('fscene'))return;
 const {w,h}=dims(),el=$('fscroll'),z=Math.min(1.38,Math.max(zoom===0?0:.74,Math.min((el.clientWidth-3)/w,(el.clientHeight-3)/h)))*(zoom||1);
 $('fscene').style.transform='scale('+z+')';$('fscene').dataset.scale=z;$('fsize').style.width=w*z+'px';$('fsize').style.height=h*z+'px';
}
window.addEventListener('resize',resize);

function armOf(n){return n&&graph().nodes.find(a=>a.k==='fork'&&[a.left,a.right].includes(n.id))}
function fixedControl(n){return n?.k==='fork'||!!armOf(n)}
function targetable(n){return !!n&&!n.external&&n.k!=='join'&&!armOf(n)}
function nodeOptions(n,control=false){return [['','Choose node'],...graph().nodes.filter(t=>t!==n&&!t.external&&(!control||targetable(t))).map(t=>[t.id,siteLabel(t)])]}
function joinSource(n,index){
 if(n.k!=='join')return '';
 const fork=graph().nodes.find(a=>a.k==='fork'&&a.join===n.id);
 return fork?.[index===0?'left':'right']||'';
}
function inputSources(n,index){
 const producer=joinSource(n,index);
 return refs(n).filter(([ref])=>!ref||!producer||ref.split('.')[0]===producer);
}
function connections(n){
 return title('Data inputs',!['data','join'].includes(n.k)&&!n.child?B('port','＋ Input','flink'):'')+
 (n.k==='data'?hint('This value is available when the workflow starts.'):arr(n.inputs,(a,j)=>`<div class="frow">${(n.child?inline(a.key):input('Port','in.'+j+'.key',a.key))+sel('From','in.'+j+'.ref',inputSources(n,j),a.ref)+(j&&!n.child&&n.k!=='join'?B('removein:'+j,'×','fmini','','Remove input'):'')}</div>${n.child?(a.optional?hint('Optional input'):''):n.k==='join'?'':cb('Optional input','in.'+j+'.optional',a.optional)}`))+
 title('Data outputs',n.external?'':B('outputs:'+n.id,'Edit outputs','flink'))+
 arr(n.out,o=>`<div class="fdatum">${icon('box',16)}<b>${E(o.key)}</b>${E(o.field||'Whole output')}</div>`)+
 (fixedControl(n)?title('Control flow')+hint('Matched Parallel route · '+F.routes(n).map(k=>verbs[k]+' → '+findName(n[k])).join(' · ')):
 !n.external&&F.routes(n).length?title('Control flow')+arr(F.routes(n),k=>sel(verbs[k],'n.'+k,k==='rejected'?[[n.approved,'Stop on rejection'],...nodeOptions(n,true).slice(1).filter(([id])=>id!==n.approved)]:nodeOptions(n,true),n[k])):'');
}
function configNode(n){
 let particular='';
 if(n.k==='data')particular=n.external?hint('Values are bound by the calling Agent.'):`<label>Value · JSON<textarea data-bind="n.value" spellcheck="false">${E(n.value)}</textarea></label>${B('field','＋ Add field','soft')}`;
 if(n.k==='agent')particular=(n.child?'':input('Role','n.role',n.role))+(n.child?
  B('inside','Open Workflow Editor','soft','layers')+hint('Each internal Agent uses its own Skill. This draft affects only this site.'):
  sel('Skill / handler','n.op',Object.entries(F.ops).map(([k,v])=>[k,v[0]]),n.op)+
  (n.op==='validate'?input('Minimum gain (%)','n.min',n.min,'number'):n.op==='profile'?input('Sample adjustment (µs)','n.delta',n.delta,'number'):'')+
  `<div class="fmeta"><div>Configured model <b>${E(display(n.model??'Local fixture'))}</b></div><div>Tools <b>${E(F.ops[n.op][1])}</b></div></div>`+
  B('wrap','Convert to Workflow Agent','soft','layers')+
  hint('Only this call site changes. The current Agent becomes Step 1 with its settings and connections.')+
  title('Retry policy')+input('Additional attempts (0–5)','n.retries',n.retries??0,'number')+input('Simulate transient failures','n.failures',n.failures??0,'number'));
 if(n.k==='agent')particular+=title('Reusable Agent')+(n.pin?hint((n.draft?'Local draft from ':'Pinned ')+n.pin.id+' · v'+n.pin.revision):'')+B('pin','Save version to library','fsub','box');
 if(n.pin&&!n.draft){
   const versions=db.library.filter(x=>x.pin.id===n.pin.id&&x.pin.revision!==n.pin.revision);
   particular+=arr(versions,a=>B('adopt:'+a.pin.revision,'Use v'+a.pin.revision+' at this site','fsub','layers'));
 }
 if(['agent','join'].includes(n.k)&&n.out.length===1&&n.next){
   const consumer=F.find(graph(),n.next);
   if(consumer?.inputs.length===1&&consumer.inputs[0].ref!==F.ref(n.id,n.out[0].key)&&consumer.inputs[0].ref!==n.id+'.@')
     particular+=title('Downstream data')+hint(consumer.name+' still reads '+(consumer.inputs[0].ref||'an unbound value')+'.')+B('feednext','Use '+E(n.out[0].key)+' in '+E(consumer.name),'fsub','box');
 }
 if(n.k==='approval')particular=hint('Reject stops by default. Choose a different destination to handle rejection. A shared destination always means stop on rejection.');
 if(n.k==='fork')particular=hint('Both arms see the same input. This demo schedules the two Agents in order and joins their outputs.');
 if(n.k==='branch')particular=input('Boolean field','n.field',n.field,'text','value');
 if(n.k==='decision')particular=input('Input field','n.field',n.field)+`<div class="frow">${sel('Operator','n.cmp',F.comparisons,n.cmp)+input('Expected','n.target',n.target)}</div>`;
 if(n.k==='loop')particular=hint('A single Call input receives the carry value directly. For multiple ports, use Combine inputs to build a record keyed by port name.')+input('Maximum rounds','n.limit',n.limit,'number')+sel('Carry input into','n.feedback',[['','Select data'],...graph().nodes.filter(t=>t.k==='data').map(t=>[t.id,t.name])],n.feedback);
 if(n.external)return title(n.name,inline('Boundary','purple'))+particular+connections(n);
 return (site&&graph().start===n.id?inline('Step 1 · Entry','purple'):'')+title(siteLabel(n),inline(n.child?'Workflow Agent':F.labels[n.k],'purple'))+
 `<div class="fpair">${B('setbp','<i class="fred"></i> Breakpoint','fsub')+B('setcheck','Assertion','fsub','check')}</div>`+
 input('Node name','n.name',n.name)+particular+connections(n)+
 `<div class="fpair">${B('dup','Duplicate','fsub','layers')+B('delete',n.k==='fork'?'Remove group':'Remove','fdanger','close',n.k==='fork'?'Remove Parallel, both arms and Join':'Remove node',graph().nodes.filter(a=>!a.external).length===1?'disabled':'')}</div>`;
}
function outputDetails(n,ev){
 if(ev?.phase==='failed')return hint('Step failed before publication. No outputs were committed.');
 if(ev?.output===undefined)return '';
 if(ev.phase==='attempt')return title('Attempt error')+code(ev.output);
 if(ev.route==='partial')return title('Partial child return')+hint('The caller published no outputs.')+code(ev.output);
 const projections=n.out.length>1||n.out.some(o=>o.field||o.key!=='result');
 return (projections?title('Published ports')+arr(n.out,o=>{
  const value=F.get(ev.output,o.field);
  const summary=value===undefined?'Missing':JSON.stringify(value);
  return hint(o.key+' → '+(summary.length>180?summary.slice(0,179)+'…':summary));
 }):'')+title('Output')+code(ev.output);
}
function outputPanel(n){
 const raw=graph().nodes.filter(t=>t.inputs.some(a=>a.ref===n.id+'.@')).map(t=>siteLabel(t));
 return title(n.name+' · Data',B('node:'+n.id,'Done','flink'))+
 hint('Each output is a separately bindable value. Leave the field blank to pass the entire result.')+
 (raw.length?hint('Original result · '+raw.join(', ')+' · Bound directly, independent of the fields below.'):'')+
 arr(n.out,(o,i)=>`<div class="fgroup">${input('Output ID','out.'+i+'.key',o.key)+input('Field path','out.'+i+'.field',o.field,'text','Whole output')+hint('Consumers · '+(graph().nodes.filter(t=>t.inputs.some(a=>a.ref===F.ref(n.id,o.key))).map(t=>siteLabel(t)).join(', ')||'None'))+(i?B('removeout:'+i,'Remove output','fdanger'):'')}</div>`)+
 B('newout','＋ Add data output','soft')+outputDetails(n,rowFor(n.id));
}
function pinAgent(n,scope=site){
 if(n.k!=='agent')return;
 {const err=F.validate(root());if(err){notice=err;return}}
 const id=n.child?.id||n.pin?.id||uid();
 const revision=1+Math.max(n.pin?.revision||0,...db.library.filter(a=>a.pin.id===id).map(a=>a.pin.revision));
 if(!Number.isSafeInteger(revision)){notice='Version limit reached.';return}
 if(!edit(()=>{
   if(n.child)n.child.id=id;
   n.pin={id,revision};delete n.draft;
   const t=clone(n);t.inputs.forEach(i=>i.ref='');t.next='';
   db.library.push(t);
 },false,false,true,scope))return;
 notice=(saved?'Saved ':'Session only · ')+n.name+' v'+revision+' · Other callers unchanged';
}
function available(){
 const entries=[...db.library].reverse();
 for(let g of db.graphs)for(let a of g.nodes)if(a.k==='agent'&&!a.child&&!a.pin)
   entries.push(a);
 return entries;
}
function palette(n){
 const items=available();
 const row=(name,key,detail,ic)=>B(key,'<b>'+E(name)+'</b><small>'+E(detail)+'</small>','fstencil',ic);
 const options=F.routes(n);
 return title('Add Node',inline((n.k==='end'?'Before ':'After ')+n.name))+
 (options.length>1?sel('Insert on','insertRoute',options.map(k=>[k,verbs[k]]),insertRoute||options[0]):'')+
 row('Create new Agent','add:agent','Configure a Single Agent here','cpu')+
 row('Add existing Agent','library','Use a saved version or a local Agent','box')+
 row('Nest Workflow Agent','workflows',items.filter(a=>a.child).length+' saved · reuse by version','layers')+
 title('Data and control')+arr([
 ['data','Data','Bind a value or record','box'],['condition','Condition','Decision and true / false routes','gate'],
 ['parallel','Parallel','Two independent Agents and a Join','fork'],['loop','Loop','Carry a value with a round limit','repeat'],
 ['approval','Human approval','Pause for approve or reject','check'],['decision','Decision','Evaluate an input field','gate'],
 ['branch','Branch','Route a Boolean value','branch'],['end','Result','Return the final value','flag']
 ],([k,l,desc,ic])=>row(l,'add:'+k,desc,ic))+hint('Select a Single Agent to set retries. Bind each input using From in Design.');
}
function sourceChoice(a,i){
 const index=a.pin?-1:db.graphs.findIndex(g=>g.nodes.includes(a)),owner=db.graphs[index];
 const name=owner?siteLabel(a,owner):a.name;
 const detail=a.pin?'v'+a.pin.revision+' · '+a.pin.id:projectLabel(owner,index)+' · '+F.ops[a.op][0];
 return B('use:'+i,'<b>'+E(name)+'</b><small>'+E(detail)+'</small>','fstencil',a.child?'layers':'cpu');
}
function library(workflows){
 let list=available().map((a,i)=>({a,i})).filter(({a})=>!!a.child===workflows);
 return title(workflows?'Workflow Agents':'Single Agents',B('palette','Back','flink'))+
 hint(workflows?'Edit a pinned call to start a local draft.':'Local Agents are captured as a version on first use. Check each input after insertion.')+
 (list.length?arr(list,({a,i})=>sourceChoice(a,i)):hint('Save a Workflow Agent using Save version in the editor, then add it here.'));
}
function project(){
 let err='';try{err=F.validate(root())}catch{err='Check graph bindings'}
 return title('Workflow settings')+
 input('Workflow name','g.name',graph().name)+sel('Start at','g.start',nodeOptions(null,true),graph().start)+
 (err?`<div class="falert">${E(err)}</div>`:inline('Ready to debug','pass'))+
 `<div class="fpair">${B('new','＋ New workflow','soft')+B('copy','Duplicate','fsub')}</div>`+
 `<div class="fpair">${B('export','Export JSON','fsub')+B('import','Import JSON','fsub')}</div><input hidden type="file" id="fimport" accept=".json,application/json">`+
 title('Starter workflows')+B('kernel','Fresh kernel example','fsub','cpu')+B('wiki','Fresh Wiki example','fsub','box')+
 title('Regression tests')+hint('Export and import use the Studio demo format. Full schema migration requires the product engine.')+hint('Tests use saved fixtures without debugger pauses. A manual approval still requires a person. Run those workflows in Debug.')+
 (db.cases.length?arr(db.cases,(t,i)=>B('test:'+i,E(t.name)+' · Run test','fsub','play')):hint('Inspect a completed run to save a test.'))+
 title('Shortcuts')+hint('F5 debug / continue · F9 toggle breakpoint · F10 step · Ctrl+Z undo')+B('download','Offline copy','fsub','box')
}
function rules(checks,n){
 const g=graph(),key=checks?'checks':'breaks',items=g[key],a=items.find(t=>t.id===ruleId);
 const prefix=checks?'Assertion':'Breakpoint';
 let intro=checks?'Checks run after the node commits its output. A failure preserves the original route.':'Pause before or after a node. An empty condition matches every visit.';
 let html=title(prefix+'s',B('newrule','＋ Add','soft'))+
  (checks?cb('Pause on required fail or unknown','pause',pausedOnFailure):'')+
  (!a?hint(intro):'');
 if(a){
  const ev=currentEvents().findLast(e=>e.phase==='after'&&e.route!=='partial'&&e.node===a.node&&(!a.r||(e.scopeRound??e.round)===a.r));
  html+=`<div class="fgroup">${title(prefix+(checks?' · v'+a.version:''),B('closeRule','Done','flink'))}
  ${sel('Node','a.node',nodeOptions(null).slice(1),a.node)}
  ${checks?
   input('Output field','a.path',a.path,'text','latency, evidence, plan…'):
   sel('Pause','a.phase',[['before','Before execution'],['after','After execution']],a.phase)+
   `<label>Condition field<input data-bind="a.path" list="fpaths" value="${E(a.path)}" placeholder="Always"><datalist id="fpaths">${arr(['round','iteration','input.latency','input.sample','input.base','output.latency','output.gain','output.accepted'],v=>'<option>'+v+'</option>')}</datalist></label>`}
  ${checks||a.phase?`<div class="frow">${sel('Operator','a.cmp',checks?[...F.comparisons,'unique']:F.comparisons,a.cmp)+(!['exists','unique'].includes(a.cmp)?input('Expected','a.value',a.value):'')}</div>`:''}
  ${checks?`<div class="frow">${input('Nearest Loop · 0 = all','a.r',a.r,'number')+sel('Unit','a.unit',[['','None'],'µs','%','ms','count'],a.unit)}</div>${sel('Severity','a.severity',['Required','Warning'],a.severity)+cb('Accepted candidates only','a.accepted',a.accepted)}`:hint('round follows the nearest Loop. iteration is local to this call. Use input.field, inputs.port.field, or output.field after execution.')}
  ${ev&&checks?hint(ev.path.map(r=>'R'+r).join('/')+' · '+display(F.get(ev.output,a.path))+' · '+F.verdict(a,ev,s.events.slice(0,ev.index)).status):''}
  <div class="fhead">${cb('Enabled','a.on',a.on)+B('delrule:'+a.id,'Remove','fdanger')}</div></div>`
 }
 return html+(!items.length?hint('No rules yet. Select a node and add a '+prefix.toLowerCase()+'.'):'')+arr(items,r=>
  `<div class="frule ${r.id===ruleId?'fediting':''}">${B('rule:'+r.id,'<b>'+E(findName(r.node))+'</b><small>'+E(checks?ruleSummary(r):r.phase+' · '+cond(r))+'</small>','frulebtn')}${B('on:'+r.id,r.on?'On':'Off',r.on?'soft':'fsub','','Toggle '+prefix.toLowerCase()+' on '+findName(r.node))}</div>`)+
 (checks&&s?B('results','View verdicts','soft','list'):'');
}
function verdictHTML(c){
 return `<div class="fverdict ${c.status}">${title(ruleSummary(c),inline(badge[c.status],c.status))}<small>${E(c.severity+' · v'+c.version+' · Actual '+display(c.actual)+(c.actual!=null&&c.unit?' '+c.unit:''))}</small></div>`
}
function inspect(n){
 const ev=here()?.node===n.id?here():rowFor(n.id);
 if(!ev)return title(n.name)+(n.child?B('inside','Open child workflow','soft','layers'):'')+hint(pinned()?'No execution is visible at this event.':'No execution of this node in the selected round.')+(archive||pinned()?'':B('node:'+n.id,'Edit node','soft'));
 const before=ev.phase==='before',checks=ev.checks||[];
 return title(n.name,inline('R'+chosen+' · '+(ev.phase||'error'),'purple'))+
 hint('Invocation '+ev.invocation+' · '+ev.path.map(n=>'R'+n).join(' / ')+' · Attempt '+ev.attempt)+
 hint('Operation '+ev.operation)+
 (ev.effective?hint('Requested '+ev.requested+' · Effective '+ev.effective):'')+
 (ev.outcome?hint('Outcome · '+ev.outcome+(ev.childInvocation?' · Child invocation '+ev.childInvocation:'')):'')+
 (ev.approval?hint('Approval request · '+ev.approval):'')+
 (before?`<div class="falert">Before execution · No output yet</div>`:'')+
 (s.status==='error'&&s.location===ev?hint(s.message):'')+
 arr(checks,verdictHTML)+
 arr((ev.breakpointChecks||[]).filter(b=>b.status==='unknown'),b=>hint('Breakpoint '+b.id+' · '+b.phase+' condition unknown. No pause for this condition.'))+
 arr(ev.breakpoints||(ev.breakpoint?[ev.breakpoint]:[]),b=>hint('Breakpoint '+b.id+' · '+cond(b)))+
 (ev.route?hint(ev.to?'Control · '+(verbs[ev.route]||ev.route)+' · '+findName(ev.to):ev.route==='return'?'Return value':'Control · '+(verbs[ev.route]||ev.route)):'')+
 (n.k==='agent'?hint(n.child?'Workflow Agent':n.role+' · '+F.ops[n.op][0]):'')+
 (n.child?B('inside','Open child workflow','soft','layers'):'')+
 outputDetails(n,ev)+
 title('Inputs')+code(ev.inputs)+
 (!pinned()&&!site&&!archive&&s.status==='done'&&F.find(root(),'analyst')?.op==='plan'&&failures(s).some(c=>c.path==='latency'&&c.round===6)?'<div class="fgroup">'+title('Try another Skill')+hint('Select Rank bottlenecks v2 on Analyst, then debug again. Keep the round 6 assertion unchanged.')+B('node:analyst','Edit Analyst','soft','edit')+'</div>':'')+
 (!pinned()&&s.status==='done'&&!archive?B('reviewTest','Save as test','soft','check'):'')+
 (!archive&&!pinned()?B('node:'+n.id,'Edit node','fsub','edit'):'');
}
function approvalPanel(){
 if(!isLive()||pinned()||!s.pending)return '';
 const {id,site:call,request,invocation}=s.pending;
 const rounds=s.location.path.map(r=>'R'+r).join(' / ');
 return title('Human approval')+hint('Local simulation · '+findName(id,graph(call,s.g)))+
  hint('Run '+s.id+' · Request '+request)+hint((call||'Root')+' · Invocation '+invocation+' · '+rounds)+
  '<details><summary>Review pending inputs</summary>'+code(s.location.inputs)+'</details>'+
  '<div class="wfbar">'+B('accept:'+request,'Approve','primary','check')+B('decline:'+request,'Reject','fdanger')+'</div>';
}
function inspector(){
 let n=selectedNode(),content;
 if((archive||pinned())&&pane!=='inspect')pane='inspect';
 if(pane==='project')content=project();
 else if(pane==='test')content=title('Review local test')+hint('Save this workflow, input fixtures and assertions in this browser. Check all fields and remove sensitive data before saving.')+B('saveTest','Confirm & save test','primary')+code(s.g);
 else if(pane==='palette')content=palette(n);
 else if(pane==='library'||pane==='workflows')content=library(pane==='workflows');
 else if(pane==='outputs')content=outputPanel(n);
 else if(pane==='breaks'||pane==='checks')content=rules(pane==='checks',n);
 else if(pane==='inspect'&&s)content=inspect(n);
 else if(pane==='wire'){
  const a=F.find(graph(),connect);
  content=title('Connect nodes')+hint(siteLabel(a)+' to '+siteLabel(n))+title('Control')+
    arr(a.external||fixedControl(a)||!targetable(n)?[]:F.routes(a),k=>B('wire:'+k,k==='rejected'&&n.id===a.approved?'Stop on rejection':verbs[k]+' · '+E(n.name),'soft'))+
    (n.k!=='data'?title('Data')+arr(a.out,(o,i)=>arr(n.inputs,(input,j)=>n.k==='join'&&joinSource(n,j)!==a.id?'':B('replace:'+i+':'+j,E(o.key)+' → '+E(input.key),'fsub','box'))+(n.child||n.k==='join'?'':B('wiredata:'+i,E(o.key)+' · Add input','fsub','box'))):'')+B('connect','Cancel','fghost');
 }else content=configNode(n);
 return `<div class="fside"><div class="ftabs">${B('node:'+n.id,'Design',pane==='node'?'funder':'','edit','Design selected node',archive?'disabled':'')+B('inspect','Inspect',pane==='inspect'?'funder':'','search','Inspect execution',!s?'disabled':'')}<div class="fgrow"></div>${B('project','','ficon','sliders','Workflow settings',archive?'disabled':'')}</div>
 <div class="fbody" id="fbody">${site&&!archive&&!pinned()&&!isLive()?'<div class="wfbar">'+B('palette','＋ Add Node','primary')+B('savechild','Save version','soft','box')+'</div>':''}${approvalPanel()}${isLive()&&!['inspect','breaks'].includes(pane)?hint('Editing this draft stops the paused run. Breakpoints can change live.'):''}${content}</div></div>`
}

function dockContents(){
 if(tab==='runs')return history.length?arr([...history].reverse(),r=>B('run:'+r.id,'<b>Run '+r.id+'</b><span>'+E(r.g.name)+'</span><span>'+(r===s&&pinned()?cursor.index+1:r.events.length)+' events</span>'+inline(outcome(r),outcome(r)==='Failed'?'fail':''),'flog')):hint('No runs yet.');
 if(tab==='checks'){
  const checks=allChecks();
  const list=checks.filter(c=>c.event!=null||!checks.some(t=>t.event!=null&&t.site===c.site&&t.id===c.id));
  return list.length?arr(list,c=>B(c.event!=null?'event:'+c.event:'noop',inline(badge[c.status],c.status)+'<b>'+E(c.roundPath?c.roundPath.map(r=>'R'+r).join('/'):'—')+'</b><span>'+E((c.site?c.site+' · ':'')+c.name+' · '+ruleSummary(c))+'</span><span>'+E('Actual '+display(c.actual))+'</span><small>'+E(c.severity)+'</small>','flog')):hint('No applicable assertions have run yet.');
 }
 if(tab==='trace'){
  const list=s?.events.filter(e=>e.round===chosen)||[];
  return list.length?arr(list,e=>!visible(e)?B('event:'+e.index,'<b>#'+(e.index+1)+'</b><span>Later event · move cursor</span>','flog'):B('event:'+e.index,'<b>#'+(e.index+1)+'</b><span>'+E((e.site||'Root')+' · '+e.path.map(n=>'R'+n).join('/')+' · '+e.name)+'</span><span>'+E(e.route+(e.attempt>1||e.route==='retry'?' · attempt '+e.attempt:''))+'</span><small>'+E(String(summary(F.find(graph(e.site,s.g),e.node),e)).slice(0,80))+'</small>','flog')):hint('Step a node to inspect the first event.');
 }
 const b=graph().breaks.find(b=>b.on),a=graph().checks.find(a=>a.on);
 if(!s)return `<div class="fguide">${icon('play',20)}<strong>Start with Debug</strong>${b?'<span>'+E('Pause '+b.phase+' '+findName(b.node)+' · '+cond(b))+'</span>':''}${a?'<span>'+E('Check '+ruleSummary(a))+'</span>':''}${!a&&!b?'<span>Set a breakpoint or attach an assertion to any node.</span>':''}</div>`;
 const max=s.location?.round||1;
 return `<div class="frounds">${arr(Array.from({length:max},(_,j)=>j+1),r=>{
   const events=s.events.filter(t=>visible(t)&&t.round===r&&t.site===''),last=events.at(-1),v=events.findLast(t=>{
     const n=F.find(s.g,t.node);return !n?.child&&n?.k==='agent'&&n.op==='validate'&&t.phase==='after'&&Number.isFinite(t.output?.latency);
   })?.output?.latency,
    bad=failures(s).some(c=>c.round===r),paused=!pinned()&&r===max&&s.status==='paused';
   return B('round:'+r,'<b>R'+r+'</b><span>'+E(pinned()&&r>chosen?'Later round':paused?'Paused':v!=null?v+' µs':last?.name||'Pending')+'</span>'+(bad?'<i class="fred"></i>':''),'frnd '+(chosen===r?'fchosen':''));
 })}</div>`;
}
function bottom(){
 let f=failures(s),live=isLive();
 let msg=notice||storeWarning||(pinned()?'Pinned #'+(cursor.index+1)+' · Return to latest':s?(archive?'Snapshot · ':'')+'Run '+s.id+' · '+s.message+(s.location?' · R'+s.location.round:''):'Ready');
 return `<div class="fbottom ${tab==='rounds'?'':'fopen'}" style="--fh:${dock}px">
 <div class="fresize" id="fresize" title="Drag to resize"></div>
 <div class="fstatus">
 ${B('rounds','Rounds',tab==='rounds'?'funder':'','repeat')+B('trace','Trace',tab==='trace'?'funder':'','list')+B('results','Checks'+(f.length?' ('+f.length+')':''),tab==='checks'?'funder':'','check')+B('runs','Runs',tab==='runs'?'funder':'','clock')}
 <div class="fgrow"></div>
 ${s&&f.length?B('event:'+f[0].event,'First '+f[0].status,'fdanger') :''}
 ${!pinned()&&s?.status==='done'?inline(outcome(s),outcome(s)==='Passed'?'pass':'fail'):''}
 ${B('current',E(msg),'fmsg '+(live?'fpause':''),'',msg)}
 ${s&&!archive&&!pinned()?B('restart','','ficon','repeat','Restart debug run'):''}</div>
 <div class="fdock" id="fdock">${dockContents()}</div></div>`;
}
function paint(keep=false){
 if(!active)return;
 const pos=restorePan||camera(),pan=[pos.x,pos.y],y=keep?$('fbody')?.scrollTop:0;restorePan=null;
 app.innerHTML=`<div id="forge">${header()}<div class="fworkspace">${board()+inspector()}</div>${bottom()}</div>`;
 resize();$('fscroll').scrollLeft=pan[0];$('fscroll').scrollTop=pan[1];$('fbody').scrollTop=y||0;
 if(!keep&&$('fbody'))$('fbody').scrollTop=0;
 if(s&&tab==='rounds'){
  const container=$('fdock'),current=container.querySelector('.fchosen');
  if(current)container.scrollLeft=Math.max(0,current.offsetLeft+current.offsetWidth-container.clientWidth+18);
 }
}
function select(id){
 selected=id;ruleId='';let ev=here()?.node===id?here():rowFor(id);
 if(connect&&connect!==id){pane='wire';return}
 if(s&&ev){pane='inspect';record=ev}else if(archive||pinned()){pane='inspect';record=null}else pane='node';
}
function freshName(list,prefix){let i=list.length+1;while(list.some(a=>a.key===prefix+i))i++;return prefix+i}
function addNode(k,dup=false,existing=null){
 const n=selectedNode(),g=graph(),id=uid(),next=F.routes(n).includes(insertRoute)?insertRoute:F.routes(n)[0];
 insertRoute='';
 if(k!=='data'&&n.k==='data'&&!n.next){notice='Select a step on the control path. Bind this constant via From in Design.';paint();return}
 if(k==='end'&&n.k==='end'){notice='Select an upstream route to add a separate Result.';paint();return}
 if(dup&&n.k==='join'){notice='Insert a matched Parallel group instead of copying a Join.';paint();return}
 if(n.external||n.k==='fork'||g.nodes.some(a=>a.k==='fork'&&[a.left,a.right].includes(n.id))){notice='Select a sequential node or Join. Edit parallel arms in place.';paint();return}
 if(k==='loop'&&g.nodes.some(t=>t.k==='loop')){notice='Use a nested Workflow Agent for another Loop.';paint();return}
 if(k==='parallel'){
   if(!next||!n[next]){notice='Choose a step with an existing control route';paint();return}
   edit(()=>{selected=F.parallel(g,n.id,id,next).id;pane='node';notice='Fork and Join inserted. Bind the combined data at the next consumer if needed.'});paint();reveal();return
 }
 if(existing?.child){
   const ids=site.split('/').filter(Boolean).map((_,i)=>graph(site.split('/').slice(0,i+2).join('/')).id).filter(Boolean);
   if(root().id)ids.unshift(root().id);
   let err=F.validate(existing.child,site.split('/').length+1,ids);
   if(err){notice=err;paint();return}
 }
 const pair=k==='condition';if(pair)k='decision';
 let x=34,y=27;
 while(g.nodes.some(t=>Math.abs(t.x-x)<W+6&&Math.abs(t.y-y)<H+6)){x+=302;if(x>700){x=34;y+=163}}
 const source=next==='repeat'?F.find(g,n.feedback)||n:n;
 let z=dup?{...clone(n),name:n.name+' copy',id,x,y}:F.node(id,k,F.labels[k]+' '+(g.nodes.filter(t=>t.k===k).length+1),0,0,n.id,{x,y});
 if(dup&&z.pin)z.name=n.name;
 if(existing){
   z={...clone(existing),x,y,id};
   if(!z.pin){z.pin={id:uid(),revision:1};delete z.draft}
   z.inputs.forEach(a=>{
      const match=source.out.find(o=>o.key===a.key)||(source.out.length===1&&z.inputs.length===1?source.out[0]:null);
      a.ref=match?F.ref(source.id,match.key):'';
   });
 }else if(!dup&&z.inputs.length&&source.out[0])z.inputs[0].ref=F.ref(source.id,source.out[0].key);
 // Initial capture publishes a version with the site in one save. Its
 // downstream bindings may still be an unfinished draft.
 const capture=!!existing&&!existing.pin;
 edit(()=>{
   if(capture)db.library.push(portable(z));
   if(k==='data'){
    z.next='';
    if(n.k==='agent'&&!n.child&&n.pin)n.draft=true;
    if(!['data','join'].includes(n.k)&&!n.child)n.inputs.push({key:freshName(n.inputs,'input'),ref:F.ref(id,z.out[0].key)});
    notice='Available at start. Choose this value in a consumer’s From field.';
   }else{
    let dest=next?n[next]:'';
    if(n.k==='end'&&n.inputs.length){
     // A raw Return preserves the whole result. New steps can consume the
     // producer's named ports without rewriting this boundary binding.
     for(const input of z.inputs){
      const port=n.inputs.length===1?n.inputs[0]:n.inputs.find(i=>i.key===input.key);
      const producer=port?.ref.endsWith('.@')?F.find(g,port.ref.slice(0,-2)):null;
      if(producer){
       const output=producer.out.find(o=>o.key===input.key)||
         (z.inputs.length===1?(producer.out.length===1?producer.out[0]:producer.out.find(o=>!o.field)):null);
       input.ref=output?F.ref(producer.id,output.key):'';
      }else input.ref=port&&(z.inputs.length===1||port.key===input.key)?port.ref:'';
     }
     dest=n.id;
     for(const a of g.nodes)for(const r of F.routes(a))if(a[r]===n.id)a[r]=id;
     if(g.start===n.id)g.start=id;
    }else if(next)F.assignRoute(n,next,id);
    if(pair){
      z.field='accepted';z.next=id+'b';z.y=Math.max(...g.nodes.map(t=>t.y))+145;z.x=34;
      g.nodes.push(F.node(z.next,'branch','Branch',0,0,id,{x:z.x+302,y:z.y,yes:dest,no:dest}));
    }else if(k==='approval'){z.approved=dest;z.rejected=dest}
    else if(k==='branch'){z.yes=dest;z.no=dest}
    else if(k==='loop'){z.exit=dest;z.feedback=g.nodes.find(t=>t.k==='data')?.id||'';z.repeat=n.k==='end'?g.start:n.id}
    else if(k!=='end')z.next=dest;
    if(k==='agent'||k==='parallel')notice='Added control step. Review its inputs and explicitly bind downstream data in Design.';
   }
   g.nodes.push(z);selected=id;pane='node';
 },false,false,false,site,capture);paint();reveal();
}
function reveal(){
 const t=$('tile-'+selected);if(!t)return;
 const b=t.getBoundingClientRect(),c=$('fscroll').getBoundingClientRect();
 if(b.left<c.left||b.right>c.right||b.top<c.top||b.bottom>c.bottom)t.scrollIntoView({block:'nearest',inline:'nearest'});
}
function addRule(checks,n,force=false){
 pane=checks?'checks':'breaks';
 const set=graph()[pane],prev=set.find(t=>t.node===n.id);
 if(prev&&!force){ruleId=prev.id;return}
 if(n.external){notice='Call inputs are a data boundary. Select an executable step for this rule.';return}
 const r=checks?F.check(uid(),n.id,''):F.bp(uid(),n.id);
 if(edit(()=>set.push(r),false,!checks))ruleId=r.id;
}
function download(content,name){
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([content],{type:'application/json'}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
// The library stores a definition, never its caller's local wiring.
function portable(n){
 const a=clone(n);a.inputs.forEach(i=>i.ref='');a.next='';return a;
}
function pinSignature(n){
 const a=portable(n);delete a.id;
 function clean(t){
  delete t.x;delete t.y;
  if(t.child)t.child.nodes.forEach(clean);
 }
 clean(a);
 return canonical(a);
}
function canonical(a){
 return JSON.stringify(a,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
    Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
}
function portContract(n){
 // Preserve port order and every declared descriptor, including units.
 // The caller's input references and object property order are immaterial.
 return canonical([n.inputs.map(({ref,...p})=>({...p,optional:!!p.optional})),
   n.out.map(o=>({...o,optional:!!o.optional})),!!n.child]);
}
function importGraph(g){
 const err=F.validate(g);if(err)throw Error(err);
 const incoming=[],known=new Map(db.library.map(n=>[n.pin.id+'@'+n.pin.revision,n]));
 function visit(graph){
  for(const n of graph.nodes){
   if(n.child)visit(n.child);
   if(n.k!=='agent'||!n.pin||n.draft)continue;
   const key=n.pin.id+'@'+n.pin.revision,prior=known.get(key);
   if(prior){
    if(pinSignature(prior)!==pinSignature(n))throw Error('Pin conflict at '+key+'. Import the original version or save a new revision.');
   }else{known.set(key,n);incoming.push(portable(n))}
  }
 }
 visit(g);
 db.library.push(...incoming);db.graphs.push(g);switchGraph(db.graphs.length-1);
}
function archiveRun(run){
 if(!archive)draftPosition={...position(),views:new Map(viewports)};
 viewports.clear();
 s=run;archive=true;cursor=null;
 if(s.location)at(s.location);else{site='';chooseFirst();chosen=1}
}
function handle(action){
 if(dragging)finish(true);
 const [act,k,port]=action.split(':'),n=selectedNode(),g=graph(),idx=+k;
 notice='';
 if(act==='palette'&&!['library','workflows'].includes(pane))insertRoute='';
 if(pinned()&&['stop','restart','new','copy','kernel','wiki','adopt','savechild','pin','accept','decline','use','toggle','palette','connect','outputs','project','breaks','checks','nodechecks','undo','redo','wrap','dup','delete','add','wire','replace','wiredata','field','newout','feednext','node','setbp','setcheck'].includes(act)){
   notice='Historical view · click here to return to the latest event';paint();return;
 }
 
 if(archive&&['stop','restart','debug','step','adopt','savechild','pin','accept','decline','back','use'].includes(act))return;
 if(archive&&['toggle','palette','connect','outputs','project','breaks','checks','nodechecks','undo','redo','wrap','dup','delete','add'].includes(act)){notice='Run snapshot · return to draft to edit';paint();return}
 if(['palette','project','inspect','breaks','checks'].includes(act)){pane=act;ruleId='';connect='';if(act==='inspect')record=here()?.node===selected?here():rowFor(selected)}
 else switch(act){
 case 'debug':return drive();
 case 'step':return drive(true);
 case 'restart':return drive(false,true);
 case 'stop':stopRun('Stopped');break;
 case 'replay':return replay();
 case 'present':replay();present(0);return;
 case 'download':offline();return;
 case 'noop':return;
 case 'node':selected=k;pane='node';connect='';break;
 case 'tile':select(k);break;
 case 'undo':case 'redo':{
  const u=(act==='undo'?undo:redo).pop();if(!u)return;
  (act==='undo'?redo:undo).push({...snapshot(),layout:u.layout});restorePan=u.pan;
  if(!u.layout){stopRun('Stopped for '+act);s=null;chosen=0;record=null;tab='rounds'}
  db.graphs[db.current]=u.g;site=u.site;selected=u.selected;zoom=u.zoom??1;pane='node';connect='';save();break;
 }
 case 'minus':case 'plus':case 'fit':zoom=act==='fit'?0:Math.max(.55,Math.min(2.2,(zoom||1)*(act==='plus'?1.15:1/1.15)));resize();return;
 case 'inside':viewports.set(site,{zoom,pan:camera()});restorePan={x:0,y:0};site+='/'+n.id;chooseFirst();if(s){pane='inspect';record=rowFor(selected)}zoom=1;break;
 case 'root':case 'up':{
  const path=site.split('/'),depth=act==='root'?0:idx;
  if(!Number.isInteger(depth)||depth<0||depth+1>=path.length)break;
  selected=path[depth+1];site=path.slice(0,depth+1).join('/');
  const v=viewports.get(site);zoom=v?.zoom??1;restorePan=v?.pan||{x:0,y:0};
  connect='';pane=s?'inspect':'node';record=s?rowFor(selected):null;break;
 }
 case 'feednext':edit(()=>{F.find(g,n.next).inputs[0].ref=F.ref(n.id,n.out[0].key)});break;
 case 'connect':if(connect){selected=connect;connect='';pane='node'}else{connect=n.id;notice='Select the destination node'}break;
 case 'wire':{
  const a=F.find(g,connect);
  if(!a||a.external||a===n||fixedControl(a)||!targetable(n)||!F.routes(a).includes(k)){notice='Choose an editable control path outside the matched Parallel group.';break}
  edit(()=>{F.assignRoute(a,k,n.id)});connect='';pane='node';break;
 }
 case 'replace':edit(()=>{
   const a=F.find(g,connect);n.inputs[Number(port||0)].ref=F.ref(a.id,a.out[idx].key);
  });connect='';pane='node';break;
 case 'wiredata':edit(()=>{
   const a=F.find(g,connect),v=F.ref(a.id,a.out[idx].key);
   const open=n.inputs.find(i=>!i.ref);if(open)open.ref=v;else if(!n.child){if(n.pin)n.draft=true;n.inputs.push({key:freshName(n.inputs,'input'),ref:v})}
  });connect='';pane='node';break;
 case 'new':case 'copy':case 'kernel':case 'wiki':{
   const z=act==='copy'?clone(root()):act==='new'?F.blank():F[act]();
   if(act==='copy')z.name+=' copy';
   const base=z.name;
   for(let i=2;db.graphs.some(t=>t.name===z.name);i++)z.name=base+' '+i;
   db.graphs.push(z);return switchGraph(db.graphs.length-1);
 }
 case 'import':$('fimport').click();return;
 case 'export':download(json(root()),'agent-workflow.json');return;
 case 'dup':return addNode(n.k,true);
 case 'add':return addNode(k);
 case 'delete':{
  const region=g.nodes.find(t=>t.k==='fork'&&[t.id,t.left,t.right,t.join].includes(n.id));
  if(region&&n!==region){notice='Remove the Parallel node to delete both arms and their Join together.';break}
  const removing=new Set(region?[region.id,region.left,region.right,region.join]:[n.id]);
  if(n.external||!g.nodes.some(a=>!a.external&&!removing.has(a.id))){
   notice='Keep the input boundary and at least one executable step.';break
  }
  const user=g.nodes.find(a=>!removing.has(a.id)&&(a.inputs.some(i=>removing.has(i.ref.split('.')[0]))||
   a.k==='loop'&&removing.has(a.feedback)));
  if(user){notice='Rebind data used by '+user.name+' before removing this producer.';break}
  if(region){
   const ids=removing,join=F.find(g,region.join);
   edit(()=>{
     g.nodes=g.nodes.filter(a=>!ids.has(a.id));
     for(const a of g.nodes){
      for(const r of F.routes(a))if(ids.has(a[r]))a[r]=join?.next||'';
     }
     if(ids.has(g.start))g.start=join?.next||g.nodes[0]?.id;
     for(const group of ['checks','breaks'])g[group]=g[group].filter(a=>!ids.has(a.node));
     chooseFirst();
   });break
  }
  if(['branch','approval'].includes(n.k)&&new Set(F.routes(n).map(k=>n[k])).size>1){
   notice='Reconnect the distinct destinations before removing this node.';break
  }
  edit(()=>{
  const dest=(n.k==='loop'?n.exit:n[F.routes(n)[0]])||'';
  for(const a of g.nodes){
   for(const r of F.routes(a))if(a[r]===n.id)a[r]=dest;
  }
  g.nodes=g.nodes.filter(a=>a!==n);g.checks=g.checks.filter(a=>a.node!==n.id);g.breaks=g.breaks.filter(a=>a.node!==n.id);
  if(g.start===n.id)g.start=dest||g.nodes.find(a=>!a.external)?.id||'';chooseFirst()
 });break;}
 case 'adopt':{
   const target=db.library.find(x=>x.pin.id===n.pin.id&&x.pin.revision===idx);
   if(n.draft){notice='Save the local draft before changing versions';break}
   if(!target||portContract(target)!==portContract(n)){notice='Resolve different ports before changing versions';break}
   const candidate=clone(root());
   const replacement={...clone(target),id:n.id,x:n.x,y:n.y,next:n.next,inputs:target.inputs.map((i,j)=>({...clone(i),ref:n.inputs[j].ref}))};
   const place=graph(site,candidate);place.nodes[place.nodes.findIndex(x=>x.id===n.id)]=replacement;
   const err=F.validate(candidate);if(err){notice=err;break}
   edit(()=>{g.nodes[g.nodes.indexOf(n)]=replacement},false,false,true);break
 }
 case 'pin':pinAgent(n);break;
 case 'savechild':{
  const path=site.split('/'),id=path.pop(),parent=path.join('/');
  const owner=F.find(graph(parent),id);
  pinAgent(owner,parent);
  break;
 }
 case 'library':case 'workflows':pane=act;break;
 case 'use':return addNode('agent',false,available()[idx]);
 case 'back':{const path=site.split('/');selected=path.pop();site=path.join('/');pane='node';connect='';const v=viewports.get(site);restorePan=v?.pan;zoom=v?.zoom??1;break}
 case 'wrap':{
   if(n.child||n.k!=='agent'||archive)break;
   if(isLive()){notice='Stop or finish this run before conversion';break}
   const issue=F.validate(root());if(issue){notice=issue;break}
   if(site.split('/').length>=8){notice='Depth limit 8 reached';break}
   const view={zoom,pan:camera()};
   if(!edit(()=>F.wrap(n,uid()),false,false,true))break;
   viewports.set(site,view);
   restorePan={x:0,y:0};
   site+='/'+n.id;selected='work';pane='node';connect='';zoom=1;
   notice='Workflow draft · Original Agent selected';
   break;
 }
 case 'accept':case 'decline':if(isLive()&&s.pending){
  if(action.slice(act.length+1)!==String(s.pending.request)){notice='Stale approval. Review the current request.';break}
  F.approve(s,act==='accept',s.pending.request);return drive()
 }break;
 case 'field':try{let v=F.parseJSON(n.value);if(!v||typeof v!=='object'||Array.isArray(v))throw Error();let key='newField';while(key in v)key+='1';v[key]='';edit(()=>n.value=json(v))}catch{notice='Enter a valid JSON object with unique fields'}break;
 case 'port':edit(()=>{if(n.pin)n.draft=true;n.inputs.push({key:freshName(n.inputs,'input'),ref:''})});break;
 case 'removein':edit(()=>{if(n.pin)n.draft=true;n.inputs.splice(idx,1)});break;
 case 'outputs':selected=k;pane='outputs';break;
 case 'newout':edit(()=>{if(n.pin)n.draft=true;n.out.push({key:freshName(n.out,'output'),field:''})});break;
 case 'removeout':{
   const ref=F.ref(n.id,n.out[idx].key);
   if(g.nodes.some(t=>t.inputs.some(i=>i.ref===ref))){notice='Rebind consumers before removing this output.';break}
   edit(()=>{if(n.pin)n.draft=true;n.out.splice(idx,1)});break;
 }
 case 'toggle':{
   if(F.find(g,k)?.external){notice='Set a breakpoint on an executable step.';break}
   const list=g.breaks.filter(a=>a.node===k),on=list.some(t=>t.on);
   if(!edit(()=>{if(list.length)list.forEach(t=>t.on=!on);else g.breaks.push(F.bp(uid(),k))},false,true))break;
   notice=(on?'Disabled':'Enabled')+' · '+findName(k);break;
 }
 case 'setbp':case 'setcheck':case 'nodechecks':if(k)selected=k;addRule(act!=='setbp',selectedNode());break;
 case 'newrule':addRule(pane==='checks',n,true);break;
 case 'rule':ruleId=k;selected=g[pane].find(t=>t.id===k).node;break;
 case 'closeRule':ruleId='';break;
 case 'on':case 'delrule':edit(()=>{
  const a=g[pane].find(t=>t.id===k);if(act==='on'){a.on=!a.on;if(pane==='checks')a.version++}else{g[pane]=g[pane].filter(t=>t!==a);ruleId=''}
 },false,pane==='breaks');break;
 case 'rounds':case 'trace':case 'runs':case 'results':{const t=act==='results'?'checks':act;tab=t===tab?'rounds':t;break}
 case 'round':{
  if(!s||!Number.isInteger(idx)||idx<1)break;
  const loc=idx===s.location?.round?s.location:s.events.findLast(e=>e.round===idx&&e.node===selected&&e.site===site)||s.events.findLast(e=>e.round===idx);
  if(loc)at(loc,loc!==s.location);break;
 }
 case 'event':if(s?.events[idx])at(s.events[idx],true);break;
 case 'current':if(s?.location)at(s.location);break;
 case 'run':{
  const r=history.find(x=>x.id===idx);
  if(isLive()&&r!==s){notice='Stop or finish the paused run to view another snapshot';break}
  if(!r)break;
  if(r!==s||archive)archiveRun(r);else if(r.location)at(r.location);
  tab='rounds';break;
 }
 case 'draft':{
  if(!archive)break;
  const pos=draftPosition;draftPosition=null;s=null;archive=false;cursor=null;record=null;chosen=0;site='';chooseFirst();tab='rounds';
  if(pos){
   site=pos.site;selected=pos.selected;zoom=pos.zoom;restorePan=pos.pan;
   viewports.clear();for(const [key,value] of pos.views)viewports.set(key,value);
  }
  break;
 }
 case 'reviewTest':if(s?.status==='done'&&!archive&&!pinned())pane='test';break;
 case 'saveTest':{
  if(!s||archive||pinned()||s.status!=='done'||pane!=='test')break;
  db.cases.push({name:s.g.name+' #'+(db.cases.length+1),g:clone(s.g)});
  if(!save()&&!sessionOnly){db.cases.pop();notice=storeWarning;break}
  pane='project';notice=saved?'Test saved locally':'Test available in this session only';break;
 }
 case 'test':{
  if(isLive()){notice='Stop or finish the current run first';break}
  try{
    const test=F.create(db.cases[idx].g,(history.at(-1)?.id||0)+1);F.advance(test,false,false,true);
    if(test.pending){notice='Test blocked by manual approval. Open the workflow and use Debug.';break}
    archiveRun(test);history.push(s);if(history.length>24)history.shift();tab='checks'
  }catch(err){notice='Test · '+err.message}break;
 }
 }
 paint();if(['event','current','rule','round','inside','root','up','back','wrap','undo','redo'].includes(act))reveal();
}


function update(el){
 const key=el.dataset.bind,v=el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value;
 if(key==='insertRoute'){insertRoute=v;return}
 if(key==='pick'){
  if(pinned()||v!=='+'&&(!Number.isInteger(+v)||!db.graphs[+v]||+v===db.current)){
   el.value=String(db.current);if(pinned()){notice='Historical view · click here to return to the latest event';paint()}return
  }
  if(v==='+')return handle('new');return switchGraph(+v)}
 if(key==='layer'){layer=v;paint();return}
 if(key==='pause'){pausedOnFailure=v;return}
 if(archive||pinned())return;
 const [type,a,b]=key.split('.'),g=graph(),n=selectedNode(),r=g[pane]?.find?.(t=>t.id===ruleId);
 let target={a:r,n,g,in:n.inputs[+a],out:n.out[+a]}[type],field=b||a;
 if(!target||Object.is(target[field],v))return;
 const route=type==='n'&&F.routes(n).includes(field);
 if(route&&(n.external||fixedControl(n)||v===n.id)||(route||key==='g.start')&&v&&!targetable(F.find(g,v))){
  notice='Choose an editable control path outside the matched Parallel group.';el.value=target[field];return
 }
 if(['in','out'].includes(type)&&field==='key'&&(!/^[A-Za-z][A-Za-z0-9_-]{0,39}$/.test(v)||['constructor','prototype'].includes(v)||(type==='in'?n.inputs:n.out).some(t=>t!==target&&t.key===v))){
   notice='Use a unique port ID beginning with a letter, up to 40 characters.';el.value=target.key;return
 }
 edit(()=>{
  if(type==='in'&&b==='key'){
   const old='inputs.'+target.key;
   for(const bp of g.breaks)if(bp.node===n.id&&(bp.path===old||bp.path.startsWith(old+'.')))
    bp.path='inputs.'+v+bp.path.slice(old.length);
  }
  if(type==='out'&&b==='key')for(const t of g.nodes)for(const i of t.inputs)if(i.ref===F.ref(n.id,target.key))i.ref=F.ref(n.id,v);
  if(type==='n'&&n.k==='approval'&&F.routes(n).includes(field))F.assignRoute(n,field,v);
  else target[field]=v;
  if(n.pin&&['n','in','out'].includes(type)&&!(type==='in'&&b==='ref')&&!(type==='n'&&F.routes(n).includes(field)))n.draft=true;
  if(type==='a'&&pane==='checks')target.version++;
  if(type==='a'&&a==='node')selected=v;
 },false,pane==='breaks');
}
let pending=false;
app.addEventListener('change',async e=>{
 if(!active)return;
 const el=e.target;
 if(el.id==='fimport'){
   try{
     const file=el.files[0];if(!file)return;if(file.size>500000)throw Error('File exceeds 500 KB');
     const g=F.parseJSON(await file.text());
     if(!active||!el.isConnected)return;
     importGraph(g);notice=storeWarning||'Imported as a separate local draft. Inspect its bindings before running.';paint()
   }catch(err){if(!active||!el.isConnected)return;notice='Import · '+err.message;paint()}
   return;
 }
 if(!el.dataset.bind)return;
 if(el.type==='number'&&(!el.checkValidity()||el.value==='')){notice='Enter a valid number';paint(true);return}
 update(el);
 if(!el.isConnected)return;
 if(el.matches('select,[type=checkbox]'))paint(true);
 else{
   pending=true;setTimeout(()=>{if(pending&&active&&el.isConnected&&!document.activeElement?.dataset?.bind){pending=false;paint(true)}},180);
 }
});
let moved=false;
app.addEventListener('click',e=>{
 if(!active||!e.target.closest('#forge'))return;
 const btn=e.target.closest('[data-act]');
 if(!btn)return;
 pending=false;
 if(moved&&btn.closest('.ftile')){moved=false;return}
 const action=btn.dataset.act;
 handle(btn.classList.contains('fnode')?action.replace('node:','tile:'):action)
});
app.addEventListener('pointerdown',e=>{
 if(!active||e.button!==0||dragging||dragDock)return;
 moved=false;
 if(e.target.id==='fresize'){
  dragDock={pointer:e.pointerId,before:dock,y:e.clientY,height:e.target.parentElement.getBoundingClientRect().height};
  e.target.setPointerCapture(e.pointerId);return
 }
 const b=e.target.closest('.fnode');if(!b||archive||pinned()||connect)return;
 const n=F.find(graph(),b.parentElement.dataset.id);
 dragging={pointer:e.pointerId,n,x:e.clientX,y:e.clientY,x0:n.x,y0:n.y,scale:+$('fscene').dataset.scale};
 b.setPointerCapture(e.pointerId);
});
document.addEventListener('pointermove',e=>{
 if(!active)return;
 if(dragDock){
  if(e.pointerId!==dragDock.pointer)return;
  dock=Math.max(106,Math.min(innerHeight*.55,dragDock.height+dragDock.y-e.clientY));
  document.querySelector('#forge .fbottom').style.height=dock+'px';resize();return;
 }
 if(!dragging||e.pointerId!==dragging.pointer)return;
 const {x,y,n,scale,x0,y0}=dragging;
 if(!moved&&Math.hypot(x-e.clientX,y-e.clientY)<5)return;
 moved=true;
 // Keep the graph and undo history untouched until this pointer commits.
 const point=dragging.point={id:n.id,x:Math.max(8,Math.round(x0+(e.clientX-x)/scale)),y:Math.max(8,Math.round(y0+(e.clientY-y)/scale))};
 const el=$('tile-'+n.id);el.style.left=point.x+'px';el.style.top=point.y+'px';
 $('fscene').querySelector('svg').outerHTML=wires(point);
});
function finish(cancel=false,pointer){
 const gesture=dragging||dragDock;
 if(!gesture||pointer!=null&&pointer!==gesture.pointer)return;
 if(dragDock){
  if(cancel)dock=dragDock.before;
  dragDock=null;paint(true);return;
 }
 const {n,point}=dragging;dragging=null;
 if(!point)return;
 if(!cancel&&active&&F.find(graph(),n.id)===n&&(point.x!==n.x||point.y!==n.y)){
  edit(()=>{n.x=point.x;n.y=point.y},true);
 }
 paint(true);setTimeout(()=>moved=false,0);
}
document.addEventListener('pointerup',e=>finish(false,e.pointerId));
document.addEventListener('pointercancel',e=>finish(true,e.pointerId));
window.addEventListener('blur',()=>finish(true));
document.addEventListener('keydown',e=>{
 if(!active||archive)return;
 if(e.key==='Escape'&&(dragging||dragDock)){e.preventDefault();e.stopImmediatePropagation();finish(true);return}
 if(e.target.matches('input,textarea,select')&&!['F5','F9','F10'].includes(e.key))return;
 const k=e.key.toLowerCase(),a=k==='f5'?'debug':k==='f9'?'toggle:'+selected:k==='f10'?'step':k==='z'&&(e.ctrlKey||e.metaKey)?(e.shiftKey?'redo':'undo'):k==='escape'?(connect?'connect':'node:'+selected):'';
 if(a){e.preventDefault();e.stopImmediatePropagation();e.target.blur?.();handle(a)}
},true);
window.addEventListener('hashchange',()=>{
 if(['#debug','#design',''].includes(location.hash))enter()
});
return {enter,replay,get open(){return active}};
})();
if(!['#present','#review','#log','#loop','#replay'].includes(location.hash))Designer.enter();
