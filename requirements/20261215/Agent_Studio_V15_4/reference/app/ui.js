(() => {
'use strict';
const $=id=>document.getElementById(id), E=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])), {clone,site,outs,params}=Model, keys=Object.keys, vals=Object.values, entries=Object.entries, own=(o,k)=>Object.hasOwn(o,k), safe=(o,k)=>o&&own(o,k)?o[k]:undefined;
const valid=k=>/^[A-Za-z_][A-Za-z_0-9]*$/.test(k)&&!['constructor','prototype','__proto__'].includes(k);
const J=x=>JSON.stringify(x), fmt=x=>JSON.stringify(x,null,2), snip=(x,k=28)=>{let s=String(x??'');return s.length>k?s.slice(0,k-1)+'…':s}, show=x=>x===undefined?'—':typeof x==='string'?x:J(x), pre=x=>'<pre>'+E(fmt(x))+'</pre>';
const icons={logo:'M3 3H10V10H3Z M14 14H21V21H14Z M10 6H18V14M6 10V18H14',input:'M3 5H13V19H3 M8 12H22M18 8L22 12L18 16',agent:'M5 7H19Q21 7 21 9V18H3V9Q3 7 5 7M8 11V14M16 11V14M12 7V3M10 3H14',workflow:'M3 4H10V10H3ZM14 4H21V10H14ZM9 15H16V21H9ZM6 10V13H18V10M12 13V15',loop:'M20 8A9 9 0 0 0 4 7L3 10M3 4V10H9M4 16A9 9 0 0 0 20 17L21 14M21 20V14H15',branch:'M12 2L22 12 12 22 2 12Z M12 8V13M12 16V16.1',parallel:'M4 5H16L13 2 M20 19H8L11 22 M16 5L13 8 M8 19L11 16M4 5V14M20 19V10',approval:'M4 3H20V21H4ZM8 12L11 15 17 8',data:'M3 6A9 3 0 1 0 21 6A9 3 0 1 0 3 6V18A9 3 0 1 0 21 18V6M3 12C3 16 21 16 21 12',skill:'M13 2L4 14H11L10 22L20 9H13Z',result:'M5 21V3M5 4H19L16 9L19 14H5',run:'M6 4L20 12 6 20Z',step:'M4 5L15 12 4 19ZM19 5V19',undo:'M3 10H15A6 6 0 0 1 15 22M3 10L9 4M3 10L9 16',redo:'M21 10H9A6 6 0 0 0 9 22M21 10L15 4M21 10L15 16',fit:'M3 9V3H9M15 3H21V9M21 15V21H15M9 21H3V15',add:'M12 4V20M4 12H20',return:'M7 4L2 9L7 14M2 9H16A6 6 0 0 1 16 21H12',save:'M12 2V15M6 9L12 15 18 9M3 15V21H21V15',link:'M9 15L15 9M9 8L12 5Q19 -2 22 6Q23 9 17 14M15 16L12 19Q5 26 2 18Q1 15 7 10',inspect:'M3 3H21V21H3ZM14 3V21'};
const I=(k)=>'<svg class="i" aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[k]+'"/></svg>',ico=k=>'<span class="ico '+k+'">'+I(k)+'</span>';
const labels={agent:'Single Agent',workflow:'Workflow Agent',input:'Input',data:'Data',result:'Result',loop:'Loop',branch:'Branch',approval:'Approval',parallel:'Parallel',skill:'Skill'};
const B=(a,s,cl='',v='',t='',disabled=false)=>'<button type="button" data-act="'+a+'" data-id="'+E(v)+'" class="'+cl+'"'+(t?' title="'+E(t)+'" aria-label="'+E(t)+'"':'')+(disabled?' disabled':'')+'>'+s+'</button>';
const opts=(list,v)=>list.map(a=>{let [k,t]=Array.isArray(a)?a:[a,a];return '<option value="'+E(k)+'"'+(String(v)===String(k)?' selected':'')+'>'+E(t)+'</option>'}).join('');
const select=(name,list,v,label)=>'<select aria-label="'+E(label)+'" data-set="'+E(name)+'">'+opts(list,v)+'</select>';
const input=(name,v,label,typ='text',more='')=>'<input type="'+typ+'" aria-label="'+E(label)+'" data-set="'+E(name)+'" value="'+E(v)+'" '+more+'>';
const field=(s,h)=>'<label class="field"><span>'+E(s)+'</span>'+h+'</label>', row=s=>'<div class="row">'+s+'</div>',note=(s,bad=false)=>'<div class="'+(bad?'warn':'note')+'">'+s+'</div>',cap=(s,e='')=>'<div class="cap">'+E(s)+e+'</div>',panel=(s,h,extra='')=>'<section class="panel">'+(s?cap(s,extra):'')+h+'</section>',m=s=>'<p class="m">'+s+'</p>',pill=(s,c='')=>'<span class="pill '+c+'">'+E(s)+'</span>';
const storage='agentstudio.workbench.v1',timestamp=()=>new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});
let db={projects:[],idx:0},memory=false;
try{let loaded=JSON.parse(localStorage.getItem(storage));if(loaded?.projects?.[loaded.idx]?.format==='graph-lab/1')db=loaded}catch{memory=true}
if(!db.projects.length)db.projects=[Model.empty('My first system')];
const sessions=new Map();
let P=db.projects[db.idx],run=null,log=[],nextRun=1,pos=0,filter='',compare=null,fold=false,layer='Both',gid=P.root,selected='',path=[],group=[],link=null,scale=1,autofit=true,issues=[],leftMode='',side='',port='',undo=[],redo=[],drag=null,problemList=false,version=1,lastSaved='',timer;
const paper=()=>run?.project||P,graph=()=>paper().graphs[gid],pick=()=>site(graph(),selected),kind=(n,p=paper())=>n.kind==='agent'&&safe(p.agents,n.agent)?.graph?'workflow':n.kind;
const startId=g=>g.nodes.find(n=>n.kind==='input')?.id||g.nodes[0]?.id, loc=()=>run&&(pos?run.events[pos-1]:(run.status==='paused'&&run.events.at(-1)?.check===false?run.events.at(-1):run.current||run.events.at(-1))),upto=()=>pos||run?.events.length||0;
const inputKeys=(p,n)=>[...new Set([...params(p,n),...keys(n.inputs)])];
function toast(t){$('toast').textContent=t;$('toast').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('toast').hidden=true,3900)}
function save(){
 db.projects[db.idx]=P;
 try{localStorage.setItem(storage,J(db));lastSaved=timestamp();memory=false}catch{memory=true}
}
function install(p){
 db.projects.push(p);loadProject(db.projects.length-1)
}
function loadProject(i){
 sessions.set(db.idx,{log,nextRun,undo,redo,version});
 db.idx=i;P=db.projects[i];run=null;({log,nextRun,undo,redo,version}=sessions.get(i)||{log:[],nextRun:1,undo:[],redo:[],version:1});compare=null;pos=0;filter='';insertRoute='';
 changeGraph(P.root,[],startId(P.graphs[P.root]));save();paint()
}
function changeGraph(id,trail=[],nid){
 insertRoute='';
 gid=id;path=trail;selected=nid||startId(graph());side='';port='';group=[];link=null;autofit=true;problemList=false;leftMode=''
}
function snapshot(){return {project:P,gid,selected,path:clone(path)}}
function back(buf,target){
 if(run||!buf.length)return;
 target.push(snapshot());const s=buf.pop();P=s.project;changeGraph(s.gid,s.path,s.selected);version++;save();paint()
}
function commit(change,{focus,partial=false,fit=false}={}){
 if(run)throw Error('Return to Design to edit. The selected run stays pinned.');
 let p=clone(P),g=p.graphs[gid],n=site(g,selected),out=change(p,g,n);
 if(out?.format==='graph-lab/1')p=out;
 if(J(p)===J(P)){if(!partial)paint();return}
 undo.push(snapshot());if(undo.length>60)undo.shift();redo=[];P=p;version++;link=null;problemList=false;
 if(focus)focus();
 if(!pick())selected=startId(graph());
 save();if(fit)autofit=true;paint(partial)
}
function setSelected(id,show=true){insertRoute='';selected=id;side='';group=[];port='';problemList=false;if(show)document.body.classList.add('showIn');paint()}
function modal(title,body,action,ok='Apply'){
 const d=$('dialog');
 d.innerHTML=row('<h2 class="grow">'+E(title)+'</h2>'+B('close','×','ghost','','Close'))+body+'<div class="space"></div><p class="red" id="dialogError"></p><div class="row"><span class="grow"></span>'+B('close',action?'Cancel':'Done','')+(action?B('accept',ok,'primary'):'')+'</div>';
 d.accept=action;d.showModal();d.querySelector('input,textarea')?.focus()
}
function promptName(t,v,go,key=false){
 modal(t,'<p><input style="width:100%" id="answer" aria-label="'+E(t)+'" value="'+E(v)+'"></p>'+m(key?'Use letters, digits and underscores. Begin with a letter or underscore.':'A display name can include spaces.'),()=>{
 const x=$('answer').value.trim();if(!x||key&&!valid(x))throw Error('Enter a valid name.');go(x)
 })
}
function download(obj,name){
 const a=document.createElement('a'),url=URL.createObjectURL(new Blob([fmt(obj)],{type:'application/json'}));
 a.href=url;a.download=name.replace(/[\\/:*?"<>|]/g,'_')+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),20000)
}
function loadJSON(raw){
 if(raw.length>3000000)throw Error('Use a project below 3 MB.');
 const o=JSON.parse(raw,(k,v)=>{if(['__proto__','constructor','prototype'].includes(k))throw Error('Reserved identifier.');return v});
 const p=o.project?.format==='graph-lab/1'?o.project:o;
 if(!p||p.format!=='graph-lab/1'||typeof p.title!=='string'||!p.title.trim())throw Error('Use a graph-lab/1 project exported by Agent Studio.');
 const errors=Flow.issues(p);
 if(errors.length)throw Error('Import stopped. '+errors[0].message);
 for(const g of vals(p.graphs)){
  g.nodes.forEach((n,i)=>{n.inputs??={};n.routes??={};n.name||=n.id;if(!Number.isFinite(n.x)||n.x>30000||n.x<0)n.x=40+i*282;if(!Number.isFinite(n.y)||n.y>30000||n.y<0)n.y=60});
  g.name||=g.id
 }
 for(const a of [...vals(p.agents),...vals(p.skills)])a.name||=a.id;
 install(p);toast('Imported as a separate project.')
}
function showHelp(){
 modal('One canvas, one running graph', '<p><b>1 · Start with a graph.</b> Select New, choose Input, then edit its JSON value. Select Single Agent. Its input and output connect on insertion. A new Skill starts by forwarding the named inputs.</p><p><b>2 · Define behavior.</b> Replace the Skill output expression with <code>value * 2 + 1</code>. Click outside the field to apply. Click an output chip and a named input to rewire data. Click a route arrow and then its destination card to rewire control.</p><p><b>3 · Compose.</b> Convert the Agent to a Workflow Agent or Shift-click adjacent actions and extract them. Reuse an Agent in the left library. Choose Make independent before changing a shared definition for one caller.</p><p><b>4 · Debug.</b> Click a node’s dot before running. Step Into, Over or Out. Click an event and then a source version. Return to Live to resume. Design returns to the draft. Prior runs retain the exact graph they executed in this tab.</p>'+note('Local prototype. Choose a pure Skill expression or Agent handoff. The browser pauses for a manual response. A host adapter can supply the same output programmatically. Parallel arms run in deterministic order. Drafts stay in this browser when storage is available. Export your project to keep a portable copy. There are no external tools or network calls.'))
}
selected=startId(graph());


function topBar(){
 $('header').innerHTML='<span style="color:#a9e7cf;transform:scale(1.35);display:flex">'+I('logo')+'</span><h1>Agent Studio</h1><span class="version">14</span>'+select('project',db.projects.map((p,i)=>[i,p.title+(db.projects.filter(x=>x.title===p.title).length>1?' · '+(i+1):'')]),db.idx,'Project')+B('new','＋ New','','','New project')+B('examples','Examples','', '', 'Open an editable example')+B('project','•••','','','Project settings')+'<span class="grow"></span><small>'+(memory?'In memory · export to keep':lastSaved?'Saved locally':'Local workspace')+'</small>'+B('import','Import','md')+B('export',I('save')+' Export')+B('help','?','','','Quick start');
 const done=run&&['completed','failed','stopped'].includes(run.status),pending=run?.status==='waiting',h=!!pos;
 const live=!!run&&!done;
 $('tools').innerHTML=B('design','Design',run?'ghost':'on')+B('debug','Debug',run?'on':'ghost')+'<i class="div"></i>'+
 (!run?B('palette',I('add')+' Add Node','sub')+B('undo',I('undo'),'ghost','','Undo',!undo.length)+B('redo',I('redo'),'ghost','','Redo',!redo.length)+B('arrange','Arrange','ghost')+B('validate',issues.length?issues.length+' issue'+(issues.length>1?'s':''):'✓ Valid',issues.length?'danger':'green ghost','','Validate entire project'):'<span class="pill '+(run.status==='failed'?'bad':!done?'wait':'')+'">'+E(run.status)+'</span>'+B('live',h?'Return to live':'Latest',h?'sub':'ghost','','Show latest event')+(live?B('stop','Stop','danger'):'')+B('trace',I('save')+' Trace','ghost','','Export run snapshot'))+
 '<span class="grow"></span>'+(run&&pending?(run.request?B('respond','Supply output','run','','Reply to Agent request',h):B('approve','Approve','run','','Approve request',h)+B('reject','Reject','danger','','Reject request',h)):'')+
 B('into',I('step')+' Into','',null,'Step into',h||pending||done)+B('over','Over','',null,'Step over',h||pending||done)+B('out','Out','',null,'Step out',h||!run||pending||done||!run.current?.depth)+B('run',I('run')+(live?' Continue':done?' Run again':' Run'),'run','','',h&&live||pending)+B('inspect',I('inspect'),'mobile','','Inspector')
}
function library(){
 let p=paper(),tile=(a,k,v,name,sub='',add=false,cls='')=>B(a,ico(k)+'<span class="grow">'+E(name)+(sub?'<small>'+E(sub)+'</small>':'')+'</span>'+(add?'<span class="plus">＋</span>':''),'tile '+cls,v,(add?'Insert ':'')+name);
 const left=$('library'),scroll=left.scrollTop;
 if(run){
  const locs=new Map();
  for(const e of run.events.slice(0,upto()))locs.set(e.path,e);
  left.innerHTML=cap('Run history')+log.map((r,i)=>tile('history','workflow',i,'Run '+r.num+' · r'+r.rev,r.status+' · '+r.stamp,false,run===r?'active':'')).reverse().join('')+cap('Calls & rounds')+Array.from(locs.values()).map(e=>tile('event',e.depth?'loop':'input',e.seq,p.graphs[e.graph].name,(e.rounds.length?'R'+e.rounds.join('.')+' · ':'')+e.path,false,e.path===loc()?.path?'active':'')).join('')+note('Select an event to see the exact graph and data at that point. Earlier runs stay in this tab.');left.scrollTop=scroll;return
 }
 const sites=vals(p.graphs).flatMap(g=>g.nodes);
 left.innerHTML=cap('Add node',B('hideLib','×','ghost tiny libraryClose','','Close library'))+
 ['agent','workflow','data','branch','loop','approval','parallel','result'].map(k=>tile('insert',k,k,labels[k],'',true)).join('')+
 '<div class="rule"></div>'+cap('Reusable agents')+(vals(p.agents).map(a=>tile('reuse',a.graph?'workflow':'agent',a.id,a.name+(vals(p.agents).filter(v=>v.name===a.name).length>1?' · '+a.id:''),(a.graph?'Workflow':'Single')+' · '+sites.filter(n=>n.agent===a.id).length+' sites',true)).join('')||m('Create a Single or Workflow Agent above.'))+
 cap('Skills',B('newSkill','＋','tiny ghost','','Create Skill'))+vals(p.skills).map(s=>tile('addSkill','skill',s.id,s.name,'Use in a new Agent',true)).join('')+
 cap('Graphs',B('newGraph','＋','tiny ghost','','Create reusable graph'))+vals(p.graphs).map(g=>tile('graph','workflow',g.id,g.name,g.id===p.root?'Entry graph':g.nodes.length+' nodes',false,g.id===gid?'active':'')).join('')+m('Add after the selected node. Shift-click a chain to extract an Agent.');left.scrollTop=scroll
}
function nav(){
 const g=graph();
 $('nav').innerHTML=(run?'<span class="crumbs" title="'+E(loc()?.path)+'">'+E(loc()?.path)+' · '+E(g.name)+'</span>':'<div class="crumbs">'+path.map((v,i)=>B('back',E(paper().graphs[v.graph].name),'tiny ghost',i)+' / ').join('')+B('graphEdit',E(g.name)+' ▾','ghost tiny','','Graph settings')+'</div>')+select('layer',['Both','Control','Data'],layer,'Visible connections')+B('minus','−','tiny ghost','','Zoom out')+B('fit',I('fit')+' <span id="scale">'+Math.round(scale*100)+'%</span>','tiny ghost','','Fit graph')+B('plus','＋','tiny ghost','','Zoom in')
}
function draw(refit=false){
 const g=graph(),p=paper(),current=loc(),evt=new Map();
 let welcome=$('welcome');
 if(!welcome){welcome=document.createElement('div');welcome.id='welcome';$('view').before(welcome)}
 const blank=!run&&g.nodes.length===2&&g.nodes.some(n=>n.kind==='input')&&g.nodes.some(n=>n.kind==='result');
 welcome.hidden=!blank;
 if(blank)welcome.innerHTML='<div><strong>Build a workflow</strong><p>Set the input value, then insert an Agent. Click a blue output and a named input to change a data connection.</p></div>'+B('after','＋ Add first node','primary',startId(g));
 if(run)for(const e of run.events.slice(0,upto()))if(e.path===current?.path)evt.set(e.node,e);
 const block=g.nodes.map(n=>{
  const k=kind(n),id=n.id,output=n.kind==='result'?[]:outs(p,g,n),inputs=inputKeys(p,n);
  const e=evt.get(id),selectedHere=selected===id||group.includes(id),failure=issues.some(t=>t.node===id&&t.graph===gid)||e?.check===false||e?.phase==='error';
  const rowPort=(k,out,active,txt,title)=>B(out?'source':'destination','<span>'+E(txt)+'</span>',(out?'out':'in')+(active?' active':'')+(out?link?.from===id&&link.key===k||selected===id&&port===k?' lit':'':!safe(n.inputs,k)?' missing':''),id+'.'+k,title);
  let description=n.kind==='loop'?'Until '+n.test:n.kind==='agent'?(p.skills[p.agents[n.agent]?.skill]?.name||p.agents[n.agent]?.name):n.kind==='branch'?n.test:n.kind==='parallel'?'Join both arms':n.kind==='result'?(e?.outputs?show(e.outputs):inputs.length+' returned'):n.kind==='approval'?'Human decision':output.length+' values';
  let badge=e?'<span class="badge '+(failure?'error':'')+'">#'+e.seq+' '+E(e.check===false?'check failed':e.phase)+'</span>':'';
  return '<div role="group" aria-label="'+E(n.name)+'" data-node="'+id+'" class="node '+k+(selectedHere?' sel':'')+(failure?' failed':'')+(current?.node===id?' live':'')+'" style="left:'+n.x+'px;top:'+n.y+'px">'+badge+
  '<div class="head" tabindex="0">'+ico(k)+'<div class="grow"><small>'+labels[k]+'</small><b title="'+E(n.name)+'">'+E(n.name)+'</b></div>'+(run?(n.bp?'<span class="red">●</span>':''):B('bp','●','bp'+(n.bp?' set':''),id,(n.bp?'Remove':'Set')+' breakpoint on '+n.name))+'</div>'+
  (!['data','input'].includes(n.kind)?B('target','›','receive'+(link?.type==='control'?' active':''),id,'Control in · '+n.name).replace('<button','<button style="top:19px"'):'')+
  keys(n.routes).map((r,i)=>B('route',r==='next'?'→':r,'ctl'+(link?.from===id&&link.key===r?' wired':''),id+'.'+r,'Control '+r+' · '+n.name).replace('<button','<button style="top:'+(keys(n.routes).length===1?19:6+i*23)+'px"')).join('')+
  '<div class="ports"><div>'+inputs.map(t=>rowPort(t,false,link?.type==='data',t,'Bind '+n.name+' · '+t+' ← '+(safe(n.inputs,t)||'unbound'))).join('')+'</div><div>'+output.map(t=>{
   const v=e?.outputs&&own(e.outputs,t)?e.outputs[t]:((n.kind==='data'||n.kind==='input')&&!run?safe(n.values,t):undefined);
   return rowPort(t,true,false,t+(v!==undefined?' · '+snip(show(v),14):''),'Output '+n.name+' · '+t+(v!==undefined?' = '+show(v):''))}).join('')+'</div></div>'+
  (['workflow','loop','parallel'].includes(k)&&!run?B('child',k==='parallel'?'Open left arm ↗':k==='loop'?'Open loop body ↗':'Open workflow ↗','open',id):'')+
  '<div class="foot"><small title="'+E(description)+'">'+E(description)+'</small>'+(n.check?'<span class="green" title="'+E(n.check)+'">◇</span>':'')+(!run&&n.kind!=='result'?B('after','＋','icon',id,'Add after '+n.name):'')+'</div></div>'
 }).join('');
 const map=$('map');map.innerHTML='<svg id="wires" width="100%" height="100%"></svg>'+block;
 let w=0,h=0;
 for(const el of map.querySelectorAll('.node')){w=Math.max(w,el.offsetLeft+el.offsetWidth+42);h=Math.max(h,el.offsetTop+el.offsetHeight+50)}
 const v=$('view');if(autofit||refit)scale=Math.min(1.12,Math.max(.64,Math.min((v.clientWidth-8)/w,(v.clientHeight-6)/h)));
 map.style.width=w+'px';map.style.height=h+'px';map.style.transform='scale('+scale+')';
 const mw=w*scale,mh=h*scale;
 map.style.left=Math.max(0,(v.clientWidth-mw)/2)+'px';map.style.top=Math.max(0,(v.clientHeight-mh)/2)+'px';
 $('plane').style.width=Math.ceil(mw)+'px';$('plane').style.height=Math.ceil(mh)+'px';$('scale').textContent=Math.round(scale*100)+'%';
 if(refit){v.scrollLeft=0;v.scrollTop=0}
 lines();
 const sel=map.querySelector('.node.sel');
 if(sel&&autofit&&!refit){const a=sel.getBoundingClientRect(),b=v.getBoundingClientRect();if(a.left<b.left+5||a.right>b.right-5)v.scrollLeft+=a.left-b.left-(b.width-a.width)/2;if(a.top<b.top||a.bottom>b.bottom)v.scrollTop+=a.top-b.top-(b.height-a.height)/2}

}
function lines(){
 const map=$('map'),rect=map.getBoundingClientRect();
 let s='<defs>'+['#647a99','#4580d6','#cf6008'].map((c,i)=>'<marker id="arr'+i+'" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="'+c+'"/></marker>').join('')+'</defs>';
 const coords=(act,key,out)=>{const el=map.querySelector('[data-act="'+act+'"][data-id="'+CSS.escape(key)+'"]');if(!el)return;const r=el.getBoundingClientRect();return [((out?r.right:r.left)-rect.left)/scale,((r.top+r.bottom)/2-rect.top)/scale]};
 function wire(a,b,type,hi){
  if(!a||!b)return;let [x,y]=a,[u,v]=b,d=Math.max(32,(u-x)*.44);
  let cmd='M'+x+' '+y+' C'+(x+d)+' '+y+','+(u-d)+' '+v+','+(u-2)+' '+v;
  if(u-x<26){let h=Math.max(y,v)+129+type*13;cmd='M'+x+' '+y+' C'+(x+44)+' '+y+','+(x+46)+' '+h+','+(x+14)+' '+h+' H'+(u-14)+' C'+(u-46)+' '+h+','+(u-44)+' '+v+','+(u-2)+' '+v}
  const idx=hi?2:type;s+='<path fill="none" d="'+cmd+'" stroke="'+['#647a99','#4580d6','#cf6008'][idx]+'" stroke-width="'+(hi?2.7:2)+'" marker-end="url(#arr'+idx+')" '+(type?'stroke-dasharray="5 4"':'')+'/>'
 }
 const c=loc();
 for(const n of graph().nodes){
  if(layer!=='Data')for(const [r,v] of entries(n.routes))if(v)wire(coords('route',n.id+'.'+r,true),coords('target',v,false),0,c?.node===n.id&&c?.route===r);
  if(layer!=='Control')for(const [k,v] of entries(n.inputs))if(v)wire(coords('source',v,true),coords('destination',n.id+'.'+k,false),1,link?.type==='data'&&link.from+'.'+link.key===v||c?.node===n.id&&!!c?.bindings?.[k])
 }
 $('wires').innerHTML=s
}


const used=(g,n,k)=>g.nodes.flatMap(a=>entries(a.inputs).filter(([t,r])=>r===n.id+'.'+k).map(([t])=>[a.id,a.name+' · '+t]));
function sources(g,n){return [['','Choose output…'],...g.nodes.flatMap(v=>v===n||v.kind==='result'?[]:outs(P,g,v).map(k=>[v.id+'.'+k,v.name+' · '+k+'  ['+v.id+']']))]}
function inspectNode(){
 const g=graph(),n=pick(),p=paper(),k=kind(n),flex=['result','branch','approval'].includes(n.kind),data=n.values,agent=safe(p.agents,n.agent),s=safe(p.skills,agent?.skill);
 let out=panel('',row(ico(k)+'<div class="grow"><div class="m">'+labels[k]+' · '+E(n.id)+'</div><h2>'+E(n.name)+'</h2></div>'+B('hideIn','×','ghost mobile'))+field('Node name',input('name',n.name,'Node name'))+
 (group.length>1?B('extract','Extract '+group.length+' as Agent','wide sub'):''));
 if(link){
  const src=site(g,link.from);
  out+=panel('Connect '+link.type,note(E(src.name)+' · '+E(link.key)+' → '+(link.type==='data'?'choose an input on a card or below.':'choose a destination card.'))+
  select('connectTarget',[['','Destination…'],...g.nodes.filter(v=>v!==src).flatMap(v=>link.type==='control'?['data','input'].includes(v.kind)?[]:[[v.id,v.name]]:inputKeys(P,v).map(t=>[v.id+'.'+t,v.name+' · '+t]))],'','Connect to')+B('cancelLink','Cancel link','tiny wide'))
 }
 if(['input','data'].includes(n.kind)){
  out+=panel(n.kind==='input'?'Input values':'Data values',m(n.kind==='input'&&gid!==P.root?'The caller supplies these values. Field names define the public inputs.':'Enter JSON, including arrays, objects or quoted text.')+keys(data).map(t=>'<div class="row"><b class="grow mono">'+E(t)+'</b>'+B('renameField','Rename','tiny ghost',t)+B('delField','×','tiny ghost danger',t,'Remove '+t)+'</div><textarea spellcheck="false" rows="'+Math.min(7,fmt(data[t]).split('\n').length)+'" class="mono" aria-label="Value '+t+'" data-set="value:'+t+'">'+E(fmt(data[t]))+'</textarea>').join('')+B('plusField','＋ Add field','wide sub'))
 }
 if(n.kind==='agent'){
  const all=vals(P.graphs).flatMap(a=>a.nodes),count=all.filter(x=>x.agent===n.agent).length;
  out+=panel('Agent definition',select('agent',vals(P.agents).map(a=>[a.id,a.name+' · '+a.id]),n.agent,'Agent definition')+m(count+' call site'+(count!==1?'s':'')+' · edits apply to this shared definition.')+
  (agent?field('Library name',input('agentName',agent.name,'Agent name'))+(s?field('Role description',input('role',agent.role||'','Role description')):'')+B('fork','Make independent','wide')+(s?B('convert','Convert to Workflow Agent','wide sub'):B('child','Open workflow ↗','wide sub',n.id)):'')) 
 }
 if(n.kind==='loop'){
  out+=panel('Loop body',select('body',vals(P.graphs).map(a=>[a.id,a.name+' · '+a.id]),n.graph,'Body graph')+B('child','Open loop body ↗','wide sub',n.id)+B('fork','Make independent','wide'))
 }
 if(n.kind==='parallel'){
  out+=panel('Parallel arms',m('Both arms receive the same named inputs. This local runner schedules left then right and joins their returns.')+['left','right'].map(r=>field(r,select('arm:'+r,vals(P.graphs).map(a=>[a.id,a.name]),n.arms[r],r+' graph'))+B('child','Open '+r+' arm ↗','wide',n.id+'.'+r)).join(''))
 }
 if(n.kind!=='input'&&n.kind!=='data'){
  const ps=inputKeys(p,n),src=sources(g,n);
  out+=panel(n.kind==='result'?'Return bindings':'Input bindings',ps.map(t=>{
    const required=params(p,n).includes(t);let ref=safe(n.inputs,t)||'';
    return '<div class="row"><b class="mono grow">'+E(t)+'</b>'+(flex?B('renameIn','Rename','tiny ghost',t):'')+(!required?B('delIn','×','tiny ghost danger',t,'Remove input '+t):'')+'</div>'+select('bind:'+t,src.some(x=>x[0]===ref)?src:[['','Missing · '+ref],...src.slice(1)],ref,'Source for '+t)
   }).join('')+(flex?B('plusIn','＋ Add port','wide sub'):'')+(!ps.length?m('No inputs assigned.'):''))
 }
 if(s){
  out+=panel('Skill',select('skill',vals(P.skills).map(v=>[v.id,v.name+' · '+v.id]),s.id,'Skill')+m('Shared by '+vals(P.agents).filter(v=>v.skill===s.id).length+' Agent definitions.')+
  field('Execution',select('mode',[['expression','Local expression'],['handoff','Agent handoff']],s.mode||'expression','Skill execution'))+
  (s.mode==='handoff'?field('Instructions','<textarea rows="4" data-set="instructions" aria-label="Skill instructions">'+E(s.instructions)+'</textarea>')+m('The browser pauses for a named JSON response. The optional host runner uses the adapter you supply.'):'')+
  field('Skill name',input('skillName',s.name,'Skill name'))+field('Inputs · comma separated',input('params',s.params.join(', '),'Skill parameters'))+
  keys(s.outputs).map(t=>row('<b class="grow mono">'+E(t)+'</b>'+B('renameOut','Rename','tiny ghost',t)+B('delOut','×','tiny danger ghost',t,'Remove output '+t))+(s.mode==='handoff'?'':'<textarea class="mono" spellcheck="false" rows="2" aria-label="Expression '+t+'" data-set="expr:'+t+'">'+E(s.outputs[t])+'</textarea>')).join('')+
  B('plusOut','＋ Add output','wide sub')+B('expressions','Expression help','tiny link')+field('Additional attempts',input('retries',n.retries||0,'Additional attempts','number','min="0" max="20"')))
 }
 if(n.kind==='branch')out+=panel('Branch',field('Boolean on named inputs',input('test',n.test,'Branch condition'))+B('expressions','Expression help','tiny link'));
 if(n.kind==='loop'){
  const os=outs(p,g,n);
  out+=panel('Stop & carry',field('Exit when true · use body outputs',input('test',n.test,'Exit condition'))+
  field('Maximum rounds',input('limit',n.limit,'Maximum rounds','number','min="1"'))+
  m('Bind each next input to a body output or keep the initial value.')+keys(n.inputs).map(t=>field('Next '+t,select('carry:'+t,[['','Keep initial input'],...os],safe(n.carry,t)||'','Feedback for '+t))).join('')+B('expressions','Expression help','tiny link'))
 }
 if(n.kind!=='result'&&n.kind!=='data'){
  out+=panel('Control flow',keys(n.routes).map(r=>field(r,select('control:'+r,[['','Not connected'],...g.nodes.filter(v=>v!==n&&!['input','data'].includes(v.kind)).map(v=>[v.id,v.name+' · '+v.id])],n.routes[r],'Route '+r))+(r==='next'?'':B('routeAdd','Insert on '+r+' →','tiny sub',r))).join(''))
 }
 if(n.kind!=='result'){
  out+=panel('Output data',outs(p,g,n).map(t=>{let dest=used(g,n,t);return '<div class="row"><b class="grow mono">'+E(t)+'</b>'+B('source',I('link')+' Wire','tiny',n.id+'.'+t)+'</div>'+(dest.length?dest.map(([uid,title])=>B('select','→ '+E(title),'tiny link',uid)).join('<br>'):m('No data consumers.'))}).join(''))
 }
 out+=panel('Debug rules','<label class="tick"><input type="checkbox" data-set="bp" '+(n.bp?'checked':'')+'> Break before execution</label>'+
 (n.bp?field('Local round · 0 for every round',input('bpRound',n.bpRound||0,'Breakpoint round','number','min="0"')):'')+
 field('Assert after execution',input('check',n.check||'','Assertion','text','placeholder="Boolean expression"'))+m('Output keys · '+E(outs(p,g,n).join(', ')||'none'))+
 (n.check?field('Local round · 0 for every round',input('checkRound',n.checkRound||0,'Assertion round','number','min="0"')):'')+
 B('expressions','Expression help','tiny link'));
 if(n.kind!=='input')out+=panel('',B('remove','Remove node','danger wide'));
 return out
}
function inspectGraph(){
 const g=graph();
 return panel('Graph',field('Graph name',input('graphName',g.name,'Graph name'))+m('Graph ID · '+E(g.id))+
 B('asAgent','Use as Workflow Agent','wide sub')+B('root','Set as entry graph','wide','','',gid===P.root)+B('delGraph','Remove unused graph','wide danger','','',gid===P.root))+
 panel('Call sites',vals(P.graphs).flatMap(f=>f.nodes.filter(n=>n.graph===gid||n.arms&&vals(n.arms).includes(gid)||P.agents[n.agent]?.graph===gid).map(n=>B('jump',E(f.name)+' / '+E(n.name),'link',f.id+'.'+n.id))).join('<br>')||m('No callers.'))+
 panel('Project',B('project','Manage project','wide')+B('allJson','Inspect project JSON','wide')+B('clean','Review unused components','wide'))
}
function references(e){
 return entries(e.bindings||{}).map(([k,v])=>row('<span class="mono grow">'+E(k)+'</span>'+B('event','← #'+v.seq+' · '+E(v.port),'link',v.seq))).join('')
}
function runtimeInspect(){
 const e=loc(),n=pick(),r=run;if(!e)return panel('Run',E(r.reason));
 const isLive=!pos&&r.current&&['paused','waiting','ready'].includes(r.status);
 const header=panel('Run '+r.num+' · revision '+r.rev,row(pill(r.status,r.status==='failed'?'bad':isLive?'wait':'')+pill('Checks · '+r.quality,r.quality==='failed'?'bad':'grey'))+
 (pos?note('Inspecting event #'+pos+'. Current execution stays at the live position.'):note(E(r.reason||'Ready to step.'),r.status==='failed'))+
 (r.status==='waiting'&&!pos?(r.request?pre(r.request)+B('respond','Supply Agent output','wide primary'):row(B('approve','Approve','primary')+B('reject','Reject','danger'))):'')+
 (r.status==='completed'&&!pos?'<b>Run result</b>'+pre(r.result):'')+(pos?B('live','Return to live','wide sub'):''));
 let body=panel('Execution',row(ico(kind(n))+'<h2>'+E(n.name)+'</h2>')+m(E(e.path))+
 row(pill(e.phase||'next','grey')+pill('Attempt '+(e.attempt||1),'grey')+(e.rounds?.length?pill('R'+e.rounds.join(' · R'),'grey'):''))+
 (e.message?m(E(e.message)):'')+(e.route?m('Control → '+E(e.route)):'')+(e.check!=null?note('Assertion '+(e.check?'passed':'failed')+' · '+E(n.check),!e.check):'')+
 (n.test?m('Predicate · <code>'+E(n.test)+'</code>'):'')+
 (n.agent?m('Definition · '+E(r.project.agents[n.agent].name)):''));
 if(n.agent&&r.project.agents[n.agent].skill){
 const s=r.project.skills[r.project.agents[n.agent].skill];body+=s.mode==='handoff'?panel('Agent handoff',pre({role:r.project.agents[n.agent].role,instructions:s.instructions,required:keys(s.outputs),request:e.requestId})):panel('Computation',pre(s.outputs));
 }
 body+=panel('Inputs',references(e)+pre(e.inputs||{}));
 if(e.outputs)body+=panel('Outputs',pre(e.outputs)+entries(e.origins||{}).map(([t,v])=>B('event',E(t)+' ← #'+v.seq+' · '+E(v.port),'tiny link',v.seq)).join('<br>')+
 entries(e.armBindings||{}).map(([arm,ports])=>entries(ports).map(([t,v])=>B('event',E(arm+'.'+t)+' ← #'+v.seq+' · '+E(v.port),'tiny link',v.seq)).join('<br>')).join('<br>'));
 if(e.nextBindings)body+=panel('Next round bindings', entries(e.nextBindings).map(([k,b])=>row('<span class="mono grow">'+E(k)+'</span>'+B('event','← #'+b.seq+' · '+E(b.port),'link',b.seq))).join(''));
 if(e.seq){
  let reads=r.events.slice(0,upto()).filter(t=>vals(t.bindings).some(b=>b.seq===e.seq)||vals(t.origins||{}).some(b=>b.seq===e.seq)||vals(t.armBindings||{}).some(b=>vals(b).some(x=>x.seq===e.seq)));
  const previous=r.events.slice(0,e.seq-1).reverse().find(t=>t.graph===e.graph&&t.node===e.node&&t.phase===e.phase&&t.path.replace(/\[\d+\]/g,'[]')===e.path.replace(/\[\d+\]/g,'[]')&&J(t.rounds)!==J(e.rounds));
  body+=panel('Compare events',B('compare',compare===e.seq?'Unpin #'+e.seq:'Pin #'+e.seq+' for comparison','wide',e.seq)+(previous?B('compare','Compare to R'+previous.rounds.join('.')+' · #'+previous.seq,'wide sub',previous.seq):'')+
  (compare&&compare!==e.seq?'<b>Event #'+compare+' · '+E(r.events[compare-1].node)+'</b>'+pre(r.events[compare-1].outputs)+'<b>Event #'+e.seq+'</b>'+pre(e.outputs):''));
  body+=panel('Consumers by this event',reads.map(t=>B('event','#'+t.seq+' · '+E(t.path)+' / '+E(t.node),'link',t.seq)).join('<br>')||m('No later read is visible at this point.'));
 }
 return header+body
}
function sideBar(){
 const el=$('inspector'),key=[gid,selected,problemList,side,!!run,run?.num,pos].join('|'),scroll=key===el.dataset.key?el.scrollTop:0;
 el.dataset.key=key;
 el.innerHTML=run?runtimeInspect():problemList?panel('Project validation',issues.map((i,j)=>note(B('issue',E(i.message),'link',j)+m(E([i.graph,i.node].filter(Boolean).join(' / '))),true)).join('')||note('All definitions and bindings validate. Use Run or Step Into to test the entry graph.')):side==='graph'?inspectGraph():inspectNode();
 el.scrollTop=scroll
}


let savedDesign,insertRoute='';
function bottom(){
 const s=$('strip'),dock=$('dock');
 if(!run){
  dock.innerHTML='';s.innerHTML=link?'<b class="msg">Select a '+(link.type==='control'?'destination node':'named input port')+' for '+E(link.from+'.'+link.key)+'</b>'+B('cancelLink','Cancel','tiny'):group.length>1?'<span class="msg">'+group.length+' nodes selected</span>'+B('extract','Extract as Agent','tiny sub'):'<span class="legend"><i class="line"></i> Control &nbsp;<i class="line dash"></i> Data </span><span class="grow"></span><span class="m">'+graph().nodes.length+' nodes · r'+version+'</span>'+(log.length?B('history','Runs ('+log.length+')','tiny sub',0):'')+B('help','How to wire','tiny ghost');return
 }
 const r=run,events=r.events,c=loc();
 s.innerHTML='<b>Run '+r.num+'</b>'+pill(r.quality==='pending'?'Pending':'Checks '+r.quality,r.quality==='failed'?'bad':'grey')+'<span class="msg">'+E(pos?'Event #'+pos+' · '+c.path:snip(r.reason,90))+'</span>'+B('fold',fold?'Show trace ↑':'Hide trace ↓','tiny ghost');
 if(fold){dock.innerHTML='';return}
 const rounds=new Map();for(const e of events)if(e.rounds.length)rounds.set(e.path,'R'+e.rounds.join('.')+' · '+r.project.graphs[e.graph].name+' · '+e.path);
 const list=events.filter(e=>!filter||filter==='!'&&(e.phase==='error'||e.check===false)||filter===e.path);
 const focusSeq=pos||events.length;
 let focusAt=list.findIndex(e=>e.seq===focusSeq),start=Math.max(0,Math.min(list.length-350,(focusAt<0?list.length:focusAt)-165));
 dock.innerHTML='<div class="bar"><b>Trace</b>'+select('history',log.map((q,i)=>[i,'Run '+q.num+' · r'+q.rev]),log.indexOf(r),'Select run')+
 select('round',[['','All rounds'],['!','Failures'],...rounds],filter,'Round filter')+'<span class="grow"></span>'+B('prev','‹','',null,'Previous event',!list.some(e=>e.seq<focusSeq))+B('next','›','',null,'Next event',!list.some(e=>e.seq>focusSeq))+'</div>'+
 '<div class="events" id="eventList"><div class="event hd"><span>#</span><span>Node</span><span>Phase</span><span>Round / call</span><span>Output / control</span></div>'+
 list.slice(start,start+350).map(e=>{
  let value=keys(e.outputs).length?J(e.outputs):e.message;
  return B('event','<span>'+e.seq+'</span><span>'+E(site(r.project.graphs[e.graph],e.node)?.name)+'</span><span>'+E(e.phase)+(e.check===false?' · ✕':e.check===true?' · ✓':'')+'</span><span>'+E(e.rounds.length?'R'+e.rounds.join('.')+' / '+r.project.graphs[e.graph].name:'Root / '+r.project.graphs[e.graph].name)+'</span><span>'+E((e.route?e.route+' · ':'')+snip(value,120))+'</span>','event'+(e.seq===focusSeq?' chosen':'')+(e.check===false||e.phase==='error'?' bad':''),e.seq,'Event '+e.seq+' · '+e.path+' · '+e.node+' · '+snip(value,160))
 }).join('')+(list.length?'':m('No events in this selection.'))+'</div>';
 const target=dock.querySelector('.chosen');if(target)$('eventList').scrollTop=target.offsetTop-$('eventList').offsetTop-$('eventList').clientHeight/2
}
function paint(partial=false){
 issues=run?[]:Flow.issues(P);
 if(!partial){topBar();library();nav();sideBar();bottom()}else{saveIndicators();const btn=$('tools').querySelector('[data-act="validate"]');if(btn){btn.textContent=issues.length?issues.length+' issues':'✓ Valid';btn.className=issues.length?'danger':'green ghost'}library()}
 draw()
}
function saveIndicators(){const s=$('header').querySelector('small');if(s)s.textContent=memory?'In memory · export':'Saved locally'}
function goRun(r,i=0){
 if(!run)savedDesign={gid,selected,path:clone(path)};
 const switched=run!==r;run=r;pos=i;let c=loc();if(!c)throw Error('This run has no visible step.');
 if(switched||c.graph!==gid)autofit=true;
 if(switched){compare=null;filter=''}
 gid=c.graph;selected=c.node;path=[];link=null;group=[];problemList=false;fold=false;side='';paint()
}
function launch(step='run',decision=undefined){
 if(!run||['completed','failed','stopped'].includes(run.status)){
  if(run)design();
  if(issues.length){problemList=true;sideBar();document.body.classList.add('showIn');toast('Fix validation issues before running.');return}
  const r=Flow.start(P);Object.assign(r,{num:nextRun++,rev:version,stamp:timestamp()});log.unshift(r);goRun(r)
 }
 pos=0;filter='';
 Flow.move(run,step,decision);goRun(run);
 if(run.status==='waiting'||run.status==='failed'||run.quality==='failed')document.body.classList.add('showIn')
}
function design(){
 if(!run)return;
 run=null;pos=0;filter='';compare=null;
 const prior=savedDesign?.gid&&P.graphs[savedDesign.gid]?savedDesign:{gid:P.root,path:[]};
 changeGraph(prior.gid,prior.path,prior.selected);paint()
}
function gotoEvent(i){
 const e=run.events[i-1];if(!e)return;
 if(filter&&filter!==e.path&&filter!=='!')filter='';
 if(filter==='!'&&e.phase!=='error'&&e.check!==false)filter='';
 goRun(run,i)
}
function goChild(n,arm='left'){
 const g=graph(),sub=n.kind==='parallel'?n.arms[arm]:n.graph||safe(P.agents,n.agent)?.graph;
 if(!sub||!P.graphs[sub])return;
 if(path.some(x=>x.graph===sub)||sub===gid)throw Error('Circular call. Select a different definition.');
 changeGraph(sub,[...path,{graph:g.id,node:n.id}]);document.body.classList.remove('showIn');paint()
}
function newNode(t,ref){
 let id;
 commit((p,g)=>{let n=Model.insert(p,g,selected,t,ref,insertRoute||undefined);id=n.id},{fit:true,focus:()=>{selected=id;group=[];side='';port='';insertRoute=''}});
 document.body.classList.remove('showLib');document.body.classList.add('showIn');
 if(t==='result')toast('Connect a control route to this result.');else if(t==='parallel')toast('Choose the joined outputs in the downstream input bindings.')
}
function addMenu(after,r=''){
 if(after){selected=after;group=[];side=''}insertRoute=r;
 document.body.classList.remove('showIn');
 if(innerWidth<=1210){document.body.classList.add('showLib');paint();return}
 modal('Add after '+pick().name+(r?' · '+r:''),m('A new node is inserted on the selected control route.')+'<div class="row wrap">'+['agent','workflow','data','branch','loop','parallel','approval','result'].map(k=>B('choice',I(k)+' '+labels[k],'',k)).join('')+'</div>'+cap('Existing agents')+'<div class="row wrap">'+vals(P.agents).map(a=>B('choice',E(a.name)+(a.graph?' · Workflow':' · Single')+' / '+E(a.id),'sub','reuse.'+a.id)).join('')+'</div>'+cap('Existing Skills')+'<div class="row wrap">'+vals(P.skills).map(a=>B('choice',E(a.name)+' / '+E(a.id),'','skill.'+a.id)).join('')+'</div>')
}
function connect(v){
 if(!link)return;
 const [id,k]=v.split('.'),from=link.from,key=link.key,type=link.type;
 if(id===from)throw Error('Use Loop carry for feedback.');
 commit((p,g)=>{
  const n=site(g,id);if(type==='control'){if(['input','data'].includes(n.kind))throw Error('Choose a processing node.');site(g,from).routes[key]=id}
  else{if(!k)throw Error('Choose an input port.');n.inputs[k]=from+'.'+key}
 },{focus:()=>{selected=id;side='';port=''}});link=null;paint()
}
function updateBindings(p,n){
 const old=n.inputs;n.inputs=Object.fromEntries(params(p,n).map(k=>[k,safe(old,k)||'']));
 if(n.kind==='loop')n.carry=Object.fromEntries(entries(n.carry||{}).filter(([k])=>own(n.inputs,k)));
}
function sync(p,fn){
 for(const g of vals(p.graphs))for(const n of g.nodes)if(fn(n))updateBindings(p,n)
}
function renameReferences(p,fn,old,key){
 for(const g of vals(p.graphs))for(const n of g.nodes)if(fn(n))for(const x of g.nodes)for(const [k,v] of entries(x.inputs))if(v===n.id+'.'+old)x.inputs[k]=n.id+'.'+key;
}
function rename(obj,k,v){
 if(k===v)return obj;
 if(own(obj,v))throw Error('This key already exists.');
 return Object.fromEntries(entries(obj).map(([name,value])=>[name===k?v:name,value]))
}
function apply(el){
 const [a,k]=el.dataset.set.split(':'),value=el.type==='checkbox'?el.checked:el.value;
 if(a==='project'){if(+value!==db.idx)loadProject(+value);return}
 if(a==='layer'){layer=value;draw();return}
 if(a==='history'){goRun(log[+value]);return}
 if(a==='round'){filter=value;const e=run.events.filter(e=>!filter||filter==='!'&&(e.check===false||e.phase==='error')||e.path===filter).at(-1);if(e)goRun(run,e.seq);else bottom();return}
 if(a==='connectTarget'){if(value)connect(value);return}
 const partial=['name','role','check','checkRound','bpRound','retries','limit','expr','value','test','skillName','agentName','instructions'].includes(a);
 commit((p,g,n)=>{
  let ag=p.agents[n.agent],s=p.skills[ag?.skill];
  if(['graphName','name','agentName','skillName'].includes(a)&&!value.trim())throw Error('A name is required.');
  switch(a){
   case 'value':n.values[k]=JSON.parse(value,(key,v)=>{if(['__proto__','prototype','constructor'].includes(key)||typeof v==='number'&&!Number.isFinite(v))throw Error('Invalid JSON field or number.');return v});break;
   case 'name':case 'bp':case 'test':case 'check':n[a]=value;break;
   case 'retries':case 'limit':case 'checkRound':case 'bpRound':if(!/^\d+$/.test(value))throw Error('Enter a nonnegative integer.');n[a]=Number(value);break;
   case 'control':n.routes[k]=value;break;
   case 'bind':n.inputs[k]=value;break;
   case 'body':n.graph=value;updateBindings(p,n);break;
   case 'arm':n.arms[k]=value;updateBindings(p,n);break;
   case 'carry':n.carry??={};if(value)n.carry[k]=value;else delete n.carry[k];break;
   case 'graphName':g.name=value;break;
   case 'agent':n.agent=value;if(p.agents[value].graph)n.retries=0;updateBindings(p,n);break;
   case 'agentName':ag.name=value;break;
   case 'role':ag.role=value;break;
   case 'skill':ag.skill=value;sync(p,x=>x.agent===ag.id);break;
   case 'skillName':s.name=value;break;
   case 'mode':s.mode=value;if(value==='handoff')s.instructions||='Return the requested outputs from the supplied inputs.';break;
   case 'instructions':s.instructions=value;break;
   case 'expr':s.outputs[k]=value;break;
   case 'params':{
    const ps=value.trim()?value.split(',').map(q=>q.trim()):[];
    if(ps.some(q=>!valid(q))||new Set(ps).size!==ps.length)throw Error('Use unique input names.');
    s.params=ps;sync(p,x=>p.agents[x.agent]?.skill===s.id);break
   }
  }
 },{partial});
 if(partial){
  bottom();
  for(const which of ['undo','redo']){const b=$('tools').querySelector('[data-act="'+which+'"]');if(b)b.disabled=!(which==='undo'?undo:redo).length}
  if(a==='name')$('inspector').querySelector('h2').textContent=value;
  if(a==='check'&&!!value!==!!$('inspector').querySelector('[data-set="checkRound"]'))sideBar()
 }
}
function handlePort(a,t){
 const plus=a.startsWith('plus'),renameKey=a.startsWith('rename'),type=a.replace(/^(plus|rename|del)/,'');
 const step=v=>commit((p,g,n)=>{
  const obj=type==='Field'?n.values:type==='In'?n.inputs:p.skills[p.agents[n.agent].skill].outputs;
  if(plus){if(own(obj,v))throw Error('Duplicate field.');obj[v]=type==='Field'?0:type==='In'?'':'1'}
  else if(renameKey){
   if(type==='Field')return Edit.rename(p,gid,n.id,t,v);
   if(type==='In')n.inputs=rename(obj,t,v);
   else{const s=p.skills[p.agents[n.agent].skill];s.outputs=rename(obj,t,v);renameReferences(p,x=>p.agents[x.agent]?.skill===s.id,t,v)}
  }else{
   if(type==='Out'&&keys(obj).length===1)throw Error('A Skill needs at least one output.');
   delete obj[t]
  }
  if(type==='Field'&&n.kind==='input')sync(p,x=>x.graph===gid||x.arms?.left===gid||p.agents[x.agent]?.graph===gid);
 },{fit:true});
 if(plus||renameKey)promptName((plus?'Add ':'Rename ')+({Field:'field',In:'input',Out:'output'}[type]),t||'',step,true);else step()
}


function action(a,v){
 const [id,key]=v.split('.'),n=pick(),g=graph();
 const d=$('dialog');
 if(['close','accept','choice'].includes(a)){
  if(a==='accept')d.accept?.();d.close();if(a==='choice')newNode(id==='reuse'?'agent':id,key);return
 }
 if(/^(plus|rename|del)(In|Field|Out)$/.test(a))return handlePort(a,v);
 switch(a){
 case 'help':showHelp();break;
 case 'expressions':modal('Pure expressions','<p>Use the named inputs of this node. Loop stop conditions and assertions read output names.</p><pre>value * 2 + 1\nmax(0, remaining - size)\nscore >= 80 && approved\nconcat("Hello ", record.name)\n{total: sum(items), count: len(items)}</pre><p>Expressions accept JSON, field lookup, arithmetic, comparisons, boolean operations and conditional values. Functions include len, sum, lower, upper, abs, min, max, round, contains and concat.</p>'+note('There is no implicit access to other nodes, tools, prompts or external state.'));break;
 case 'examples':modal('Open an editable project',m('Each example creates a separate copy. Edit, rewire and debug it with the same tools as a blank project.')+[['batch','Batch processing','Open the loop body to inspect two calls to one Agent.'],['eligibility','Volunteer coverage','Calculate assignments with a shared Agent.'],['rewired','Volunteer coverage · alternative','One changed data connection changes the outcome.'],['moderation','Text moderation','Classify text and wait for human approval.'],['nested','Carton packing','Follow two levels of loops inside a Workflow Agent.']].map(([k,name,text])=>'<div style="padding:8px 0">'+B('openExample',E(name)+' →','sub',k)+m(text)+'</div>').join(''));break;
 case 'openExample':d.close();install(v==='batch'?Model.sample():clone(globalThis.WorkbenchExamples[v]));break;
 case 'project':modal('Project settings',field('Project name','<input id="ptitle" value="'+E(P.title)+'" style="width:100%">')+m('Entry graph · '+E(P.graphs[P.root].name)+' &nbsp; / &nbsp; '+keys(P.graphs).length+' graphs · '+keys(P.agents).length+' Agents · '+keys(P.skills).length+' Skills.')+note('Drafts are stored in this browser. Run history stays in this tab. Download a trace before reloading or closing it.')+'<div class="row wrap">'+B('sample','New sample copy')+B('copy','Duplicate project')+B('export','Download JSON')+'</div>',()=>{let name=$('ptitle').value.trim();if(!name)throw Error('Enter a project name.');if(run)design();commit(p=>{p.title=name})},'Rename');break;
 case 'new':promptName('Create empty project','Untitled '+db.projects.length,x=>install(Model.empty(x)));break;
 case 'sample':case 'copy':d.close();{const p=a==='sample'?Model.sample():clone(P);if(a==='copy')p.title+=' copy';install(p)}break;
 case 'export':download(paper(),paper().title);break;
 case 'trace':download({project:run.project,number:run.num,revision:run.rev,events:run.events,status:run.status,quality:run.quality,result:run.result},P.title+'-run-'+run.num);break;
 case 'import':$('importFile').click();break;
 case 'allJson':modal('Project JSON',m('Advanced editing. Apply validates the definition and creates a separate copy.')+'<textarea class="mono" spellcheck="false" aria-label="Project JSON" id="rawJson">'+E(fmt(P))+'</textarea>',()=>loadJSON($('rawJson').value),'Import copy');break;
 case 'undo':back(undo,redo);break;case 'redo':back(redo,undo);break;
 case 'arrange':commit((p,g)=>{Model.arrange(p,g)},{fit:true});break;
 case 'inspector':case 'inspect':document.body.classList.toggle('showIn');break;
 case 'hideIn':document.body.classList.remove('showIn');break;
 case 'hideLib':document.body.classList.remove('showLib');insertRoute='';break;
 case 'validate':problemList=!problemList;side='';sideBar();document.body.classList.add('showIn');break;
 case 'issue':{const i=issues[+v];let badSkill=Object.keys(P.skills).find(k=>i.message.startsWith('Skill '+k+' '));const caller=badSkill&&vals(P.graphs).find(g=>g.nodes.some(n=>P.agents[n.agent]?.skill===badSkill));if(caller)changeGraph(caller.id,[],caller.nodes.find(n=>P.agents[n.agent]?.skill===badSkill).id);else if(i.graph&&P.graphs[i.graph])changeGraph(i.graph,[],site(P.graphs[i.graph],i.node)?.id);else problemList=false;paint();toast(i.message)}break;
 case 'minus':case 'plus':autofit=false;scale=Math.min(1.8,Math.max(.3,scale+(a==='plus'?.1:-.1)));draw();break;
 case 'fit':autofit=true;draw(true);break;
 case 'graphEdit':side='graph';problemList=false;sideBar();document.body.classList.add('showIn');break;
 case 'graph':case 'jump':if(!run){changeGraph(id,[],key);document.body.classList.remove('showLib');paint()}break;
 case 'root':commit(p=>{p.root=gid});break;
 case 'delGraph':commit(p=>{if(p.root===gid||vals(p.agents).some(a=>a.graph===gid)||vals(p.graphs).some(z=>z.nodes.some(q=>q.graph===gid||vals(q.arms||{}).includes(gid))))throw Error('Remove all references before deleting this graph.');delete p.graphs[gid]},{focus:()=>changeGraph(P.root)});break;
 case 'clean':{
  const refs=vals(P.graphs).flatMap(g=>g.nodes).map(n=>n.agent),a=vals(P.agents).filter(q=>!refs.includes(q.id)),b=vals(P.skills).filter(q=>!vals(P.agents).some(n=>n.skill===q.id));
  modal('Unused components',m('Remove an unused definition from the draft. Undo restores it. Referenced components are protected.')+
  a.map(q=>B('forget','Remove Agent · '+E(q.name)+' / '+E(q.id),'danger wide clip','agents.'+q.id)).join('')+b.map(q=>B('forget','Remove Skill · '+E(q.name)+' / '+E(q.id),'danger wide clip','skills.'+q.id)).join('')+(!a.length&&!b.length?m('No unused Agents or Skills.'):''));break
 }
 case 'forget':d.close();commit(p=>{delete p[id][key]});break;
 case 'newGraph':promptName('New reusable graph','Workflow '+(keys(P.graphs).length+1),name=>{let child;commit(p=>{child=Model.createGraph(p,name,{value:1});Model.register(p,name,{graph:child})},{focus:()=>changeGraph(child)})});break;
 case 'newSkill':promptName('Create and bind a Skill','My Skill',name=>{let key;commit(p=>{key=Model.newSkill(p,name,['value'])});newNode('skill',key)});break;
 case 'asAgent':promptName('Publish in local Agent library',g.name,name=>{commit(p=>{Model.register(p,name,{graph:gid})});toast('Added to Reusable Agents. Use it in a different graph.')});break;
 case 'palette':case 'after':addMenu(v);break;
 case 'routeAdd':addMenu(n.id,v);break;
 case 'insert':case 'reuse':case 'addSkill':if(!run)newNode(a==='insert'?v:a==='reuse'?'agent':'skill',a==='insert'?undefined:v);break;
 case 'remove':commit((p,g,n)=>{Model.remove(g,n);Model.arrange(p,g)},{fit:true});break;
 case 'child':goChild(site(g,id),key);break;
 case 'back':{const x=path[+v];changeGraph(x.graph,path.slice(0,+v),x.node);paint()}break;
 case 'convert':commit(p=>Edit.convert(p,gid,n.id),{focus:()=>{const ref=P.agents[pick().agent].graph;changeGraph(ref,[...path,{graph:gid,node:n.id}],P.graphs[ref].nodes[1].id)}});toast('Original Agent retained as the first action. Use Add Node to extend it.');break;
 case 'extract':promptName('Name the reusable workflow','New workflow',name=>{const ids=[...group];let first=g.nodes.find(n=>ids.includes(n.id)&&!g.nodes.some(x=>ids.includes(x.id)&&x.routes.next===n.id));commit(p=>Edit.extract(p,gid,ids,name),{fit:true,focus:()=>{group=[];selected=first?.id}})});break;
 case 'fork':commit(p=>Edit.fork(p,gid,n.id));toast('This call now has its own definition. Nested references stay shared.');break;
 case 'bp':if(!run){selected=v;side='';commit((p,g,n)=>{n.bp=!n.bp})}break;
 case 'select':setSelected(v);break;
 case 'source':case 'route':{
  if(run){goNode(id);break}
  selected=id;group=[];port=key;side='';problemList=false;
  link=link?.from===id&&link.key===key&&link.type===(a==='source'?'data':'control')?null:{type:a==='source'?'data':'control',from:id,key};paint();break
 }
 case 'cancelLink':link=null;port='';paint();break;
 case 'destination':case 'target':if(run)goNode(id);else if(link&&(a==='target')===(link.type==='control'))connect(v);else setSelected(id);break;
 case 'design':design();break;
 case 'debug':if(!run){if(log.length&&log[0].rev===version&&!['completed','stopped','failed'].includes(log[0].status))goRun(log[0]);else if(issues.length){problemList=true;sideBar();document.body.classList.add('showIn')}else{let r=Flow.start(P);Object.assign(r,{num:nextRun++,rev:version,stamp:timestamp()});log.unshift(r);goRun(r)}}break;
 case 'run':case 'into':case 'over':case 'out':launch(a);break;
 case 'respond':{
  const req=run.request;
  if(!req||pos)throw Error('Return to a live Agent request.');
  modal('Supply Agent output',m('The runner provides exactly this request to the adapter. You can also supply the result manually here.')+pre(req)+m('Enter the response object. Match all output names exactly.')+'<textarea class="mono" id="reply" aria-label="Agent response" style="height:130px">'+E(fmt(Object.fromEntries(req.outputs.map(k=>[k,null]))))+'</textarea>',()=>launch('run',{id:req.id,outputs:JSON.parse($('reply').value)}),'Submit & continue');break
 }
 case 'approve':case 'reject':launch('run',a==='approve');break;
 case 'stop':run.status='stopped';run.reason='Stopped by user';if(!run.events.length)log=log.filter(t=>t!==run);run.current=null;design();break;
 case 'live':filter='';goRun(run);break;
 case 'fold':fold=!fold;bottom();draw();break;
 case 'event':gotoEvent(+v);break;
 case 'compare':compare=compare===+v?null:+v;sideBar();break;
 case 'history':goRun(log[+v]);document.body.classList.remove('showLib');break;
 case 'prev':case 'next':{
  const steps=run.events.filter(e=>!filter||filter==='!'&&(e.phase==='error'||e.check===false)||filter===e.path);
  const target=a==='prev'?steps.reverse().find(e=>e.seq<upto()):steps.find(e=>e.seq>upto());if(target)gotoEvent(target.seq);break
 }
 }
}
function goNode(id){
 const e=run.events.slice(0,upto()).reverse().find(e=>e.path===loc()?.path&&e.node===id);
 if(e)gotoEvent(e.seq);else toast('This node has no event at the selected position.')
}
function guard(fn){try{return fn()}catch(e){if($('dialog').open&&$('dialogError'))$('dialogError').textContent=e.message;else toast(e.message)}}
document.addEventListener('click',ev=>guard(()=>{
 const btn=ev.target.closest('[data-act]');if(btn){if(!btn.disabled)action(btn.dataset.act,btn.dataset.id);return}
 const n=ev.target.closest('[data-node]');if(!n)return;
 if(moved){moved=false;return}
 const id=n.dataset.node;
 if(run){goNode(id);return}
 if(link?.type==='control'){connect(id);return}
 if(ev.shiftKey){
  group=group.length?group.slice():[selected];if(group.includes(id))group=group.filter(t=>t!==id);else group.push(id);selected=group.at(-1)||id;side='';paint();return
 }
 link=null;setSelected(id)
}));
document.addEventListener('focusout',ev=>{
 const t=ev.target;
 if(t.tagName!=='TEXTAREA'||!t.dataset.set||t.value===t.defaultValue)return;
 try{apply(t);t.defaultValue=t.value}catch(e){toast(e.message+' Change discarded.');paint()}
});
document.addEventListener('change',ev=>{
 const t=ev.target;
 if(!t.dataset.set||t.tagName==='TEXTAREA')return;
 try{apply(t)}catch(e){toast(e.message+' Change discarded.');paint()}
});
$('importFile').onchange=async ev=>{const file=ev.target.files[0];ev.target.value='';if(!file)return;try{if(file.size>3000000)throw Error('Use a JSON project below 3 MB.');loadJSON(await file.text())}catch(e){modal('Import failed',note(E(e.message),true))}};
document.addEventListener('keydown',e=>{
 if($('dialog').open){if(e.key==='Enter'&&e.target.tagName==='INPUT')guard(()=>action('accept',''));return}
 if(e.key==='Escape'){link=null;group=[];port='';insertRoute='';document.body.classList.remove('showLib','showIn');paint();return}
 if(e.target.matches('input,textarea,select')){if(e.key==='Enter'&&(e.target.tagName==='INPUT'||e.ctrlKey||e.metaKey)){e.preventDefault();e.target.blur()}return}
 if(e.key==='Enter'&&e.target.classList.contains('head')){let id=e.target.closest('.node').dataset.node;if(run)goNode(id);else setSelected(id);return}
 const cmd=e.ctrlKey||e.metaKey;
 if(cmd&&e.key.toLowerCase()==='z'){e.preventDefault();action(e.shiftKey?'redo':'undo','')}
 if(cmd&&e.key.toLowerCase()==='s'){e.preventDefault();action('export','')}
 if(['F5','F10','F11'].includes(e.key)) {e.preventDefault();if(!pos&&run?.status!=='waiting'&&(e.key==='F5'||!run||!['stopped','completed','failed'].includes(run.status)))guard(()=>action(e.key==='F5'?'run':e.key==='F10'?'over':e.shiftKey?'out':'into',''))}
});
let moved=false;
$('map').addEventListener('pointerdown',ev=>{
 moved=false;if(run||ev.button!==0||ev.target.closest('button')||!ev.target.closest('.head'))return;
 const el=ev.target.closest('.node'),n=site(graph(),el.dataset.node);
 drag={el,x:ev.clientX,y:ev.clientY,left:n.x,top:n.y,id:n.id}
});
document.addEventListener('pointermove',ev=>{
 if(!drag)return;
 const dx=(ev.clientX-drag.x)/scale,dy=(ev.clientY-drag.y)/scale;if(!moved&&Math.abs(dx)+Math.abs(dy)<5)return;
 moved=true;drag.el.style.left=Math.max(24,Math.round(drag.left+dx))+'px';drag.el.style.top=Math.max(35,Math.round(drag.top+dy))+'px';lines()
});
document.addEventListener('pointerup',ev=>{if(!drag)return;const d=drag;drag=null;if(moved){
 selected=d.id;side='';commit((p,g,n)=>{n.x=d.el.offsetLeft;n.y=d.el.offsetTop});setTimeout(()=>moved=false,0)
}});
document.addEventListener('pointercancel',()=>{drag=null;moved=false;draw()});
window.addEventListener('resize',()=>draw());
save();paint()
})();

