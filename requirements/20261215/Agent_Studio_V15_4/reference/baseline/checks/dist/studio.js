const $=s=>document.getElementById(s),app=$('app'),modal=$('modal');
const paths={studio:'M3 4h7v6H3z M14 14h7v6h-7z M10 7h5q3 0 3 3v4 M6 10v5q0 2 3 2h5',play:'M6 4l13 8-13 8Z',layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',fork:'M6 3v13M4 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 13c0-6 12 0 12-8m-2-1a2 2 0 1 0 4 0 2 2 0 1 0-4 0',chart:'M4 3v17h17 M9 15v-4m5 4V6m5 9V9',box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10',check:'M5 12l4 4 10-10',gate:'M12 2l10 10-10 10L2 12zM9 12l2 2 4-4',cpu:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',code:'M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6',repeat:'M4 10a8 8 0 1 1 1 7M4 4v6h6',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l4 2',list:'M8 6h13M8 12h13M8 18h13M3 6h.2M3 12h.2M3 18h.2',flag:'M5 22V3q3-2 7 0t8 0v10q-4 2-8 0t-7 0',close:'M6 6l12 12M18 6L6 18',pause:'M8 4v16M16 4v16',edit:'M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4',spark:'M11 3q1 8 9 9-8 1-9 9-1-8-9-9 8-1 9-9M20 2v5m-2-3h5',branch:'M6 7v10M6 7a2 2 0 1 0 0-4 2 2 0 1 0 0 4M6 21a2 2 0 1 0 0-4 2 2 0 1 0 0 4M6 16q12 0 12-7M18 9a2 2 0 1 0 0-4 2 2 0 1 0 0 4',sliders:'M3 7h6m4 0h8M3 17h11m4 0h3M9 5h4v4H9zM14 15h4v4h-4z'};
const icon=(k,n=17)=>k?'<svg width="'+n+'" height="'+n+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[k]+'"/></svg>':'';
const button=(title,fn,cls='',ic='')=>'<button class="'+cls+'" onclick="'+fn+'">'+icon(ic)+title+'</button>',tag=(s,c='')=>'<span class="tag '+c+'">'+s+'</span>',pair=(k,v)=>'<div class=pair><span>'+k+'</span><b>'+v+'</b></div>',esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),sym=(ic,c='#6445db',bg='#f0ecff')=>'<span class=symbol style="--fg:'+c+';--bg:'+bg+'">'+icon(ic,21)+'</span>';
const stages=['Pilot','Integration','Analysis','Research'],titles=['Build & debug','Compare & review','Measure & explain','Assisted improvement'],descs=['Edit data, computation and decisions together on one canvas.','Add nested agents, paired runs, simulated review and regression checks.','Trace the impact of a change and compare measured work across branches.','Let an advisor propose a fix. Keep validation and adoption under human control.'];
const routes=[['Studio','studio',0],['Runs','clock',0],['Trials','fork',1],['Insights','chart',2],['Advisor','spark',3],['Modules','box',0],['Roadmap','layers',0],['Pilot gates','list',0]];
const names=['Analyst','Engineer','Profiler','Validator','Decision','Result'],icons=['search','code','cpu','check','gate','flag'],cols=['#7450de','#3264ce','#068b91','#0d9472','#b9710a','#5e45d6'],bgs=['#eee9ff','#e5eeff','#dcf6f5','#def6ef','#fff1d7','#eee9ff'];
let limit=7,goal=70,repeatTo=0,trial=false,mock="Pending",adoptionLog=[];
let m=0,page=0,view=0,round=6,focusNode=0,run=0,tour=-1,timer=null,runs=[],activePin=1,revision=1,filter=0,group=0,depth=false;
let innerOpen=false,iteration=5,extra=new Set(),inspectIteration=false;
function loopData(x){
 let best=100;
 return Array.from({length:10},(_,j)=>{
  let n=j+1,before=best,score=[93,84,88,78,72,75,70,63,66,58][j]+(x.mode==='Conservative'?3:0)+(x.fast?-5:0);
  best=Math.min(before,score);
  return {n,before,score,best,kept:best<before}
 })
}
function showLoop(n=iteration,keep=false){
 if(!Number.isInteger(n)||n<1||n>10)return;
 stop();innerOpen=inspectIteration=true;focusNode=1;iteration=n;if(!keep)extra.clear();render()
}
function hideLoop(){innerOpen=inspectIteration=false;focusNode=1;render()}
function expandRange(lo,hi){if(!Number.isInteger(lo)||!Number.isInteger(hi)||lo<1||hi>10||lo>hi)return;for(let i=lo;i<=hi;i++)extra.add(i);render()}
function loopContents(p){
 let x=p.x,body='',all=loopData(x);
 for(let n=1;n<=10;n++){
  if(n===iteration||extra.has(n)){
    body+=button('<span>Step '+n+'</span><small>'+all[n-1].best+' pts</small>','showLoop('+n+',true)','singleStep '+(iteration===n?'chosen':''));continue
  }
  let start=n;while(n<10&&n+1!==iteration&&!extra.has(n+1))n++;
  if(start===n)body+=button('<span>Step '+n+'</span><small>'+all[n-1].best+' pts</small>','showLoop('+n+')','singleStep');
  else body+=button('<span>'+icon('repeat',16)+' '+start+'–'+n+'</span><small>Expand '+(n-start+1)+'</small>','expandRange('+start+','+n+')','moreSteps')
 }
 return '<section class="nestedBox"><div class="flex spread"><b>'+icon('repeat')+' Engineer · R'+round+'</b><div class="flex minirow"><select aria-label="Inspect iteration" onchange="showLoop(+this.value)">'+range(10,i=>'<option '+(iteration===i+1?'selected':'')+' value="'+(i+1)+'">Step '+(i+1)+' / 10</option>')+'</select>'+button('Collapse','hideLoop()','text')+'</div></div><div class="childLine '+(extra.size?'fullTrack':'')+'">'+body+'</div><div class="flex spread"><small>10 steps · Separate illustration</small>'+button(extra.size?'Focus '+iteration:'Expand all',extra.size?'showLoop(iteration)':'expandRange(1,10)','text')+'</div></section>'
}
function childPanel(p){
 let x=p.x,t=loopData(x)[iteration-1];
 return '<div class="flex spread"><span class="kind Compute">'+icon('repeat')+' Engineer</span>'+tag(p.dirty?'Draft example':'Illustration','purple')+'</div><div><small>'+(p.dirty?'Draft from '+runid(cur()):runid(cur())+(x.id!==cur().id?' · source '+runid(runs[x.id-1]):''))+' / Round '+round+' / Step '+iteration+' of 10</small><h2>Patch candidate '+iteration+'</h2></div><div class="metric">'+pair('Plan',x.plan)+pair('Incoming best',t.before+' pts')+pair('Candidate',t.score+' pts')+pair('Carried forward',t.best+' pts')+'</div><div class="hint"><b>'+(t.kept?'Keep candidate':'Keep previous best')+'</b><br>'+(iteration===10?'Return the best patch.':'Continue to step '+(iteration+1)+'.')+'</div><small>Lower scores are better. This ten-step patch example is independent of latency and the nested debugger fixture.</small><div class="flex spread">'+(iteration>1?button('Previous','showLoop('+(iteration-1)+')','smallbtn'):'<span></span>')+(iteration<10?button('Next','showLoop('+(iteration+1)+')','smallbtn'):'')+'</div>'+button('Edit Engineer settings','inspectIteration=false;render()','soft','sliders')
}
function expandedWires(p){
 const w=mobileCanvas()?135:110, left=190, mid=500,right=810,repeat=p.x.route==='Repeat';
 let d=[
 ['d','M'+(left+w)+' 100H'+(mid-w-4)],
 ['d','M'+(mid+w)+' 100H'+(right-w-4)],
 ['d','M810 180V212'],
 ['c','M810 560V598'],
 ['c','M'+(right-w)+' 680H'+(mid+w+4)],
 ['d','M'+(mid-w)+' 680H'+(left+w+4)],
 ['d','M190 760V809'],
 ['k','M'+(left+w)+' 891H'+(mid-w-4)],
 [repeat?'skip':'k','M'+(mid+w)+' 891H'+(right-w-4)],
 [repeat?'k':'skip','M500 970V989H19V100H'+(left-w-4)]
 ];
 if(!p.x.ok){d[7][0]=d[8][0]='skip'}
 return (!p.x.ok?bypass(190,971,810,971):'')+d.map(([t,path])=>'<path d="'+path+'" class="link '+t+'" marker-end="url(#tip'+t+')"/>').join('')
}

const initialLayout=[[8,5],[39,5],[70,5],[70,38],[39,38],[8,38],[8,71],[39,71],[70,71]];
let layout=initialLayout.map(t=>t.slice()),past=[],drag=null,suppress=false;
try{let l=JSON.parse(localStorage.getItem('studio-layout-v3'));if(l?.length===9&&l.every(t=>t.length===2&&t.every(n=>Number.isFinite(n)&&n>=0&&n<=80)))layout=l}catch{}
function stash(){if(tourOrigin)return;try{localStorage.setItem('studio-layout-v3',JSON.stringify(layout))}catch{}}
function alignAll(){cancelGesture();past.push(layout);layout=initialLayout.map(t=>t.slice());stash();render()}
function undoMove(){if(drag){cancelGesture();render();return}if(past.length){layout=past.pop();stash();render()}}
let drawer=0,dockHeight=260,toolScroll=0,caseSearch='',focusCase=null,sizing=null,tourOrigin=null;
let sideDrafts=new Map(),reviews=new Map();
const mockReviews=new Map(),guidedRuns=new Set();
const toolsList=['Canvas','Run history','Paired experiments','Performance insights','Diagnosis advisor','Module explorer','Product roadmap','Pilot-42 review','Execution log','Branch comparison'];
function studioMenu(){
 let t=$('toolMenu');t.hidden=!t.hidden;$('menuToggle').setAttribute('aria-expanded',String(!t.hidden))
}
function dismissMenu(){if($('toolMenu')){$('toolMenu').hidden=true;$('menuToggle').setAttribute('aria-expanded','false')}}
document.addEventListener('click',e=>{if(!e.target.closest('.toolAnchor'))dismissMenu()});
function compact(){
 let menu='<div class="toolAnchor"><button class="ghost" id=menuToggle aria-expanded=false onclick="studioMenu()">'+icon('list',21)+'Agent Studio</button><div id=toolMenu hidden><small>Workspace tools</small>'+routes.slice(1).map(([name,ic],j)=>button(toolsList[j+1],'go('+(j+1)+')','ghost',ic)).join('')+button('Execution log','showLog()','ghost','list')+'<div class=line></div>'+button('Designer & breakpoints','Designer.enter()','ghost','studio')+button('Guided demo','startTour()','ghost','play')+button('Offline copy','offline()','ghost','box')+button('Reset session','confirmReset()','ghost','repeat')+'</div></div>';
 return '<div class="desk '+(drawer?'withTool':'')+(tour>=0?' onTour':'')+'"><header><div class=brand>'+menu+'</div><span class=project>Kernel optimization</span>'+tag('Simulated')+button('Design & debug','Designer.enter()','soft','studio')+'<span class=grow></span>'+button('Present','present(0)','ghost','layers')+button('Run','config()','primary','play')+'</header>'+(tour>=0?tourBar():'')+'<main>'+studio()+'<section id=toolDock aria-label="Workspace tools" '+(drawer?'':'hidden')+'></section></main></div>'
}
function dockBody(i){
 return [null,historyPage,trials,insights,advisor,modules,roadmap,gates,logTable,()=>{let a=runs[diffIndex];return a?.parent?diff(runs[a.parent-1],a):'<p>Select a branch in Run history.</p>'}][i]()
}
let diffIndex=0,reviewSerial=0,sessionSerial=0,tourSerial=0;
function targetAssertion(x){
 if(!x.ok)return 'Target skipped · rejected candidate';
 return x.v<=x.goal?'Target passed · '+x.v+' ≤ '+x.goal+' µs':'Target failed · '+x.v+' &gt; '+x.goal+' µs';
}
function gainLabel(x){
 // The gate uses the integer operands, never this rounded label.
 const pct=100*(x.base-x.sample)/x.base;
 return String(+pct.toFixed(!x.ok&&+pct.toFixed(2)>=x.min?3:2))+'%';
}
function baselineSource(r,x){
 const from=r.rows[x.i-2];
 if(x.base!==(from?.v??130))return 'Baseline override';
 return from?'Carry from '+runid(runs[from.id-1])+' · R'+from.i:'Initial profile';
}
function showLog(){
 stop();readRecorded();render();go(8)
}
function logTable(){
 const r=cur(),rows=r.rows.slice(0,round);
 let inherited=0,own=0;
 const lines=rows.map(x=>{
  const source=runs[x.id-1],fresh=x.id===r.id;
  if(fresh)own+=x.stages.length;else inherited+=x.stages.length;
  return '<tr class="'+(x.i===round?'highlight':'')+'"><td>R'+x.i+'</td>'+
   '<td>'+(fresh?'Executed':'Inherited')+' · '+runid(source)+' · r'+source.revision+'</td>'+
   '<td>'+x.base+' µs<br><small>'+baselineSource(r,x)+'</small></td>'+
   '<td>v'+x.pin+'</td><td>'+esc(x.plan)+(x.manual?'<br><small>Plan override</small>':'')+'<br><small>'+x.mode+' patch</small></td>'+
   '<td>'+x.sample+' µs<br><small>'+(x.override?'Sample override':x.samples===1?'1 observation':x.samples+' observations')+'</small></td>'+
   '<td>'+(x.ok?'Accepted':'Rejected')+' · '+gainLabel(x)+'<br><small>Minimum '+x.min+'%<br>'+targetAssertion(x)+'<br>'+(x.ok?'Verified ':'Retained ')+x.v+' µs</small></td>'+
   '<td>'+(x.requested==='Skip goal'?'Skip goal → ':'')+routeText(x)+'<br><small>Goal '+x.goal+' µs · Limit '+x.cap+'<br>Repeat '+(x.repeat?'enabled':'disabled')+'</small></td>'+
   '<td><details><summary>'+x.stages.length+' simulated</summary>'+x.stages.join('<br>')+'</details></td>'+
   '<td>'+button('Inspect','inspectRow('+x.i+','+r.id+','+sessionSerial+')','soft smallbtn')+'</td></tr>'
 }).join('');
 return '<small>'+runid(r)+' · caller r'+r.revision+' · committed records through R'+round+
  '. Simulated stages · '+inherited+' inherited · '+own+' executed here. Select another round on the timeline to move the cursor.</small>'+
  table(['Round','Origin','Input','Skill','Plan','Sample','Gate','Control','Stages',''],lines);
}
function inspectRow(n,owner=cur().id,session=sessionSerial){
 if(owner!==cur().id||session!==sessionSerial||!Number.isInteger(n)||n<1||n>round)return;
 stop();round=n;readRecorded();focusNode=4;inspectIteration=false;render()
}
function dockContext(){
 if(drawer===9){
  const branch=runs[diffIndex];
  return branch?.parent?runid(runs[branch.parent-1])+' vs '+runid(branch):'Select a branch';
 }
 if(drawer===2||drawer===3)return trial?arms.map(runid).join(' vs '):'Reference pair · R6';
 return runid(cur())+' · R'+round;
}
function refreshDock(resetScroll=false){
 let d=$('toolDock');if(!d)return;
 let desk=d.closest('.desk');desk.classList.toggle('withTool',!!drawer);d.hidden=!drawer;
 if(!drawer){d.innerHTML='';return}
 const loc=resetScroll?0:$('dockContent')?.scrollTop??toolScroll;
 d.innerHTML='<div class="resizeStrip" tabindex=0 role="separator" aria-label="Resize lower panel" onpointerdown="grabDock(event)" onkeydown="sizeByKey(event)"></div><div class="toolTitle"><h3>'+toolsList[drawer]+'</h3><small>'+dockContext()+'</small><div class=grow></div>'+button('Close','closeDock()','ghost smallbtn','close')+'</div><div id=dockContent>'+dockBody(drawer)+'</div>';
 adjustHeight();$('dockContent').scrollTop=loc;
 if(drawer===8){
 const host=$('dockContent'),cell=host.querySelector('tr.highlight');
 if(cell){const offset=cell.getBoundingClientRect().top-host.getBoundingClientRect().top;
 if(resetScroll||offset<0||offset+cell.offsetHeight>host.clientHeight)host.scrollTop+=offset-(host.clientHeight-cell.offsetHeight)/2}
 }
 if(drawer===7&&!group&&caseSearch){let el=d.querySelector('input');if(el){el.value=caseSearch;filterChecks(caseSearch)}}
 if(matchMedia('(max-width: 900px)').matches&&resetScroll)d.scrollIntoView({block:'nearest'})
}
function closeDock(){drawer=0;refreshDock();if($('editor').classList.contains('sideTool'))restoreSide()}
function adjustHeight(){
 let d=$('toolDock');if(!d||!drawer)return;
 let ceiling=Math.max(158,innerHeight-(tour>=0?535:455)-(cur().parent?35:0));
 d.style.height=Math.min(ceiling,Math.max(158,dockHeight))+'px'
}
function grabDock(e){if(sizing||drag||e.button!==0)return;e.preventDefault();sizing={id:e.pointerId,y:e.clientY,h:$('toolDock').offsetHeight,prior:dockHeight};e.currentTarget.setPointerCapture(e.pointerId)}
document.addEventListener('pointermove',e=>{if(!sizing||e.pointerId!==sizing.id)return;dockHeight=Math.max(158,Math.min(innerHeight,sizing.h+sizing.y-e.clientY));adjustHeight()})
for(const ev of ['pointerup','pointercancel'])document.addEventListener(ev,e=>{
 if(!sizing||e.pointerId!==sizing.id)return;
 if(ev==='pointercancel'){dockHeight=sizing.prior;adjustHeight()}
 sizing=null
})
function sizeByKey(e){if(!['ArrowUp','ArrowDown'].includes(e.key))return;e.preventDefault();dockHeight=$('toolDock').offsetHeight+(e.key==='ArrowUp'?32:-32);adjustHeight()}
window.addEventListener('resize',adjustHeight)
function show(title,body,scroll=true){
 focusCase=null;
 if($('forge')){const label=document.querySelector('#forge .fmsg');if(label)label.textContent=title;return}
 dismissMenu();if(timer){stop();render()}
 const el=$('editor');el.classList.add('sideTool');
 el.innerHTML='<div class="flex spread"><h2>'+title+'</h2>'+button('Done','restoreSide()','text','close')+'</div><div class="stack sideBody">'+body+'</div>';
 el.scrollTop=0;
 if(scroll&&matchMedia('(max-width:900px)').matches)el.scrollIntoView({block:'nearest'})
}
function restoreSide(){focusCase=null;let el=$('editor');if(!el)return;el.classList.remove('sideTool');el.innerHTML=panel(preview());el.scrollTop=0}
function go(i){
 dismissMenu();const playing=!!timer;stop();drawer=i;toolScroll=0;if(playing)render();
 if(i===0){render();return}
 m=Math.max(m,routes[i]?.[2]||0);restoreSide();refreshDock(true)
}
function stage(i){m=i;go([0,2,3,4][i])}
function render(keepScroll=true){
 focusCase=null;cancelGesture();
 const old=$('dockContent');if(keepScroll&&old)toolScroll=old.scrollTop;
 app.innerHTML=compact();refreshDock();
 if(innerOpen)requestAnimationFrame(()=>{let t=document.querySelector('.fullTrack'),sel=t?.querySelector('.chosen');if(sel)t.scrollLeft=sel.offsetLeft-t.clientWidth/2+sel.clientWidth/2})
}
function historyCompare(i,session=sessionSerial){if(session!==sessionSerial||!Number.isInteger(i)||!runs[i]?.parent)return;diffIndex=i;go(9)}
function compare(){historyCompare(run)}
function askReset(){
 dismissMenu();modal.innerHTML='<div class="pad stack"><h2>Reset this session?</h2><p>Kernel replay drafts and simulated branches will be discarded. Saved Designer workflows and tests are kept. This cannot be undone.</p><div class="flex spread">'+button('Cancel','modal.close()')+button('Reset session','resetSession()','primary')+'</div></div>';modal.showModal()
}
function resetSession(){
 cancelGesture();if(tourOrigin)({layout,past}=tourOrigin);
 modal.close();sessionSerial++;trial=false;arms=[];mock='Pending';adoptionLog=[];goal=70;limit=7;drawer=0;toolScroll=diffIndex=repeatTo=probe=0;branchVisible=false;assumptions=[12,20,16,1];caseSearch='';tourOrigin=null;reset()
}
document.addEventListener('keydown',e=>{
 if(e.key!=='Escape'||modal.open||$('deck')||$('forge'))return;
 if(drag||sizing){cancelGesture();render();return}
 if(!$('toolMenu')?.hidden){dismissMenu();return}
 if($('editor')?.classList.contains('sideTool')){restoreSide();return}
 if(drawer)closeDock();else if(tour>=0)endTour()
})

function runPicker(){return '<label class="picker"><select aria-label="Choose recorded run" onchange="openRun(+this.value,'+round+','+sessionSerial+')">'+runs.map((r,i)=>'<option value="'+i+'" '+(run===i?'selected':'')+'>'+runid(r)+'</option>').join('')+'</select></label>'}

function bypass(x,y,x2,y2){
 return '<path class="link k" marker-end="url(#tipk)" d="M'+x+' '+y+' V991 H'+x2+' V'+(y2+3)+'"><title>Bypass goal · measurement rejected</title></path>'
}
function wireMarkup(p){
 let rep=p.x.route==='Repeat',types=['d','d','d','c','d','d','k','k','k'],w=mobileCanvas()?270:220,h=240;
 const rects=layout.map(([x,y])=>({x:x*10+110,y:y*10+120}));
 return (!p.x.ok?bypass(rects[6].x,rects[6].y+h/2,rects[8].x,rects[8].y+h/2):'')+types.map((t,k)=>{
  let a=rects[k===8?7:k],b=rects[k===8?0:k+1],dx=b.x-a.x,dy=b.y-a.y;
  let muted=k===8&&!rep||k===7&&rep||k>=6&&!p.x.ok,s=muted?'skip':t,path;
  if(k===8){
   let fromX=a.x,fromY=a.y+h/2,top=b.y,edge=b.x-w/2;
   path='M'+fromX+' '+fromY+' V983 H19 V'+top+' H'+(edge-3);
  }else if(Math.abs(dx)>Math.abs(dy)){
   let dir=Math.sign(dx),x1=a.x+dir*w/2,x2=b.x-dir*(w/2+4),middle=(x1+x2)/2;
   path='M'+x1+' '+a.y+' H'+middle+' V'+b.y+' H'+x2
  }else{
   let dir=Math.sign(dy),y1=a.y+dir*h/2,y2=b.y-dir*(h/2+5),middle=(y1+y2)/2;
   path='M'+a.x+' '+y1+' V'+middle+' H'+b.x+' V'+y2
  }
  return '<path d="'+path+'" class="link '+s+'" marker-end="url(#tip'+s+')"/>'
 }).join('')
}
function mobileCanvas(){return matchMedia('(max-width:700px)').matches}
function movedClick(i){if(suppress)return;if(i===1&&!innerOpen){showLoop();return}choose(i)}
function cancelGesture(){
 // Replacing a captured element can leave an unfinished gesture without a pointerup.
 if(drag){layout=drag.saved;drag=null}
 if(sizing){dockHeight=sizing.prior;sizing=null}
}
function startMove(e,j){
 if(e.button!==0||timer||drag||sizing||innerOpen)return;
 let el=e.currentTarget,box=$('liveGraph').getBoundingClientRect();
 drag={j,el,box,id:e.pointerId,x:e.clientX,y:e.clientY,saved:layout.map(t=>t.slice()),moving:false};
 el.setPointerCapture(e.pointerId);
}
function shiftMove(e){
 if(!drag||drag.id!==e.pointerId)return;
 let {j,el,box,x,y,saved}=drag;
 if(!drag.moving&&Math.hypot(e.clientX-x,e.clientY-y)<5)return;
 drag.moving=true;el.classList.add('dragging');
 let a=Math.round(saved[j][0]+100*(e.clientX-x)/box.width),b=Math.round(saved[j][1]+100*(e.clientY-y)/box.height);
 a=Math.max(mobileCanvas()?6:5,Math.min(mobileCanvas()?75:77,a));b=Math.max(1,Math.min(72,b));
 for(let [u,v] of initialLayout){if(Math.abs(a-u)<2)a=u;if(Math.abs(b-v)<2)b=v}
 layout[j]=[a,b];el.style.left=a+'%';el.style.top=b+'%';
 $('wires').innerHTML=wireMarkup(preview())
}
function finishMove(e,cancel=false){
 if(!drag||drag.id!==e.pointerId)return;
 let {j,saved,moving}=drag;drag=null;if(!moving)return;
 suppress=true;setTimeout(()=>suppress=false,50);
 let [x,y]=layout[j],near=layout.map(([a,b],i)=>i!==j&&Math.abs(a-x)<(mobileCanvas()?28:23)&&Math.abs(b-y)<25?i:-1).filter(i=>i!==-1);
 if(cancel||near.length>1)layout=saved;
 else if(near.length===1){let k=near[0];if(Math.abs(saved[k][0]-x)<13&&Math.abs(saved[k][1]-y)<14){layout[k]=saved[j];layout[j]=saved[k]}else layout=saved}
 if(JSON.stringify(saved)!==JSON.stringify(layout)){past.push(saved);stash();focusNode=[6,0,7,1,2,8,3,4,5][j]}
 render()
}
document.addEventListener('pointermove',shiftMove);
document.addEventListener('pointerup',e=>finishMove(e));
document.addEventListener('pointercancel',e=>finishMove(e,true));
document.addEventListener('keydown',e=>{if(!modal.open&&!$('deck')&&!$('forge')&&(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='z'&&!/INPUT|TEXTAREA/.test(e.target.tagName)){e.preventDefault();undoMove()}});

const flatNodes=[
 ['Analyst','Compute','search'],['Engineer','Compute','code'],['Profiler','Compute','cpu'],['Validate','Control','gate'],['Decide','Control','branch'],['End loop','Control','flag'],
 ['profile.json','Data','box'],['plan.json','Data','box'],['sample.json','Data','box']
];
let drafts=new Map(),heldDrafts=new Map();
// Opening evidence must show the recorded state. Keep edits available separately.
let skippedRound=null;
function readRecorded(requested=round){
 skippedRound=requested>round?{run:cur(),requested}:null;
 const k=dk(),d=drafts.get(k);
 if(d&&changed(d)){heldDrafts.set(k,d);drafts.delete(k)}
}
function resumeDraft(){
 if(heldDrafts.has(dk())){drafts.set(dk(),heldDrafts.get(dk()));heldDrafts.delete(dk());render()}
}
const dk=()=>run+'-'+round;
const jsonText=o=>JSON.stringify(o,null,2);
function state(){
 if(!drafts.has(dk())){
  let x=row(),d={pin:x.pin,goal:x.goal,min:x.min,repeat:x.repeat,mode:x.mode,samples:x.samples,cap:cur().cap,profile:jsonText({baselineUs:x.base}),plan:x.manual?jsonText({strategy:x.plan}):null,sample:x.override?jsonText({latencyUs:x.sample}):null};
  d.original=JSON.stringify(d);drafts.set(dk(),d)
 }
 return drafts.get(dk())
}
function changed(d){let {original,...rest}=d;return JSON.stringify(rest)!==original}
const kernelPlanLatency=Object.freeze({'Layout':120,'Vectorize':110,'Fuse ops':100,'Cache data':90,'Align loads':80,'Reduce spills':76,'Sync':69,'Tile reuse':68});
function replayInteger(n,lo,hi,label){
 if(!Number.isInteger(n)||n<lo||n>hi)throw Error(label+' must be a whole number from '+lo+' to '+hi+'.');
 return n
}
function validateSettings(pin,goal,{min,mode,samples,repeat,base,plan,sample}){
 if(![1,2].includes(pin)||![1,3,5].includes(samples)||!['Default','Conservative'].includes(mode)||typeof repeat!=='boolean')throw Error('Invalid Skill, sample count, strategy or repeat policy.');
 replayInteger(goal,1,999,'Target');replayInteger(min,0,100,'Minimum gain');
 if(base!=null)replayInteger(base,1,999,'baselineUs');
 if(sample!=null)replayInteger(sample,1,999,'latencyUs');
 if(plan!=null&&(typeof plan!=='string'||!Object.hasOwn(kernelPlanLatency,plan)))throw Error('plan.json · Try "Tile reuse" or "Reduce spills".')
}
function validateDraft(d){
 const read=(k,f)=>{let o;try{o=JSON.parse(d[k])}catch{throw Error(k+'.json · Invalid JSON. Check quotes and commas.')};if(!o||Array.isArray(o)||typeof o!=='object'||Object.keys(o).length!==1||!Object.hasOwn(o,f))throw Error(k+'.json · Expected only '+f+'.');
 // The three replay editors accept a flat one-field record. Count separators
 // outside strings because JSON.parse otherwise discards duplicate properties.
 if(d[k].replace(/"(?:\\.|[^"\\])*"/g,'').split(':').length!==2)throw Error(k+'.json · Use one field. Remove duplicate or nested keys.');
 return o[f]};
 const base=replayInteger(read('profile','baselineUs'),1,999,'baselineUs');
 const plan=d.plan===null?null:read('plan','strategy');
 if(d.plan!==null&&plan===null)throw Error('plan.json · Try "Tile reuse" or "Reduce spills".');
 const sample=d.sample===null?null:replayInteger(read('sample','latencyUs'),1,999,'latencyUs');
 const settings={base,plan,sample,min:d.min,goal:d.goal,cap:replayInteger(d.cap,round,cur().cap,'Round limit'),mode:d.mode,samples:d.samples,repeat:d.repeat};
 validateSettings(d.pin,d.goal,settings);
 return settings
}
function simulate(pin,goal=70,start=1,parent=null,cap=parent?.cap??7,c={}){
 if(!Number.isInteger(start)||!Number.isInteger(cap)||start<1||start>cap||cap>(parent?.cap??7)||start>(parent?.rows.length??1))throw Error('Fork must start at a recorded round within the available budget.');
 const {min=3,mode='Default',samples=3,repeat=true}=c;
 validateSettings(pin,goal,{...c,min,mode,samples,repeat});
 const id=runs.length+1,rows=parent?parent.rows.slice(0,start-1):[];
 for(let i=start;i<=cap;i++){
 let first=i===start,base=first&&c.base!=null?c.base:rows.at(-1)?.v??130,manual=first&&c.plan!=null,override=first&&c.sample!=null;
 let plan=manual?c.plan:pin===2&&base===80?'Tile reuse':['Layout','Vectorize','Fuse ops','Cache data','Align loads','Reduce spills','Sync'][i-1];
 let fast=plan==='Tile reuse';
 let sample=override?c.sample:kernelPlanLatency[plan]+(mode==='Conservative'?2:0),ok=100*(base-sample)>=min*base,v=ok?sample:base;
 let route=!ok?'Rejected':v<=goal?'Target met':!repeat?'Stopped':i===cap?'Limit reached':'Repeat';
 const requested=!ok?'Skip goal':v<=goal?'Exit':repeat?'Repeat':'Stop';
 const stages=['Analyze','Patch','Profile','Validate'].map(op=>'run-'+id+'/r'+i+'/'+op);
 rows.push(Object.freeze({i,base,v,id,pin,goal,route,cap,requested,stages:Object.freeze(stages),fast,ok,plan,sample,min,mode,samples,repeat,manual,override}));
 if(route!=='Repeat')break;
 }
 return Object.freeze({id,pin,goal,start,rows:Object.freeze(rows),parent:parent?.id,cap,revision})
}
function routeText(x){return x.route==='Rejected'?'Partial · round_exhausted':x.route==='Limit reached'?'Partial · requested Repeat → budget_exhausted':x.route}
function preview(){
 let d=state();if(timer||!changed(d))return {x:row(),r:cur(),dirty:false};
 try{let c=validateDraft(d);let r=simulate(d.pin,c.goal,round,cur(),c.cap,c);return {x:r.rows[round-1],r,dirty:changed(d)}}
 catch(err){return {x:row(),r:cur(),dirty:true,error:err.message}}
}
function editField(key,v){
 let d=state();d[key]=v;reviews.delete(dk());
 let p=preview();$('liveGraph').innerHTML=drawGraph(p);$('summary').innerHTML=summary(p);$('applyFork').disabled=!!p.error;$('statusTag').innerHTML=statusTag(p);
}
function resetDraft(){drafts.delete(dk());heldDrafts.delete(dk());render()}
function autoData(k){state()[k]=null;render()}
function recordRun(r){
 runs.push(r);
 if(tour>=0)guidedRuns.add(r.id);
 return r
}
function forkHere(...binding){
 if(timer||binding.length&&binding.join(',')!==feedbackBinding())return;
 let p=preview();if(p.error||heldDrafts.has(dk()))return;
 if(!p.dirty){let d=state(),c=validateDraft(d);p.r=simulate(d.pin,c.goal,round,cur(),c.cap,c)}
 drafts.delete(dk());recordRun(p.r);run=runs.length-1;if(drawer===9)diffIndex=run;render()
}
function choose(i){focusCase=null;$('editor').classList.remove('sideTool');$('editor').scrollTop=0;inspectIteration=false;let was=timer;stop();focusNode=i;if(was)render();else{const p=preview();$('liveGraph').innerHTML=drawGraph(p);$('editor').innerHTML=panel(p)}if(matchMedia('(max-width: 1000px)').matches)$('editor').scrollIntoView({block:'nearest',behavior:'smooth'})}
function statusTag(p){return tag(p.error?'Invalid draft':p.dirty?'Draft':row().id===cur().id?'Recorded':'Inherited',p.error?'amber':p.dirty?'purple':'green')}
function summary(p){
 let x=p.x;
 if(p.error)return '<div role=alert class="hint invalid">'+esc(p.error)+' Recorded graph shown.</div>';
 return '<div class="hint '+(x.ok?'':'invalid')+'"><div class="flex spread"><b>'+(p.dirty?'Preview':'Round '+round)+'</b><b>'+x.v+' µs · '+routeText(x)+'</b></div><div>'+(focusNode===2?x.override?'Override · '+x.sample+' µs. No sample set was generated.':'Synthetic samples · '+Array.from({length:x.samples},(_,i)=>Math.max(1,x.sample+i-Math.floor(x.samples/2))).join(', ')+' µs':x.ok?'Verified '+x.v+' µs '+(x.v<=x.goal?'≤':'&gt;')+' target '+x.goal+' µs.':'Below '+x.min+'% gain. Baseline retained.')+'</div></div>'
}
function drawGraph(p){
 let x=p.x,rep=x.route==='Repeat';
 let desc=[x.manual?'Plan override · v'+x.pin:'Skill v'+x.pin+' · '+(x.pin===1?'Spill focus':'Tile focus'),x.mode+' patch',x.override?'Sample override':x.samples+(x.samples===1?' sample':' samples')+' · median',gainLabel(x)+' vs '+x.min+'%',x.ok?x.v+(x.v<=x.goal?' ≤ ':' > ')+x.goal+' µs':'Skipped',rep?'Continue to R'+(round+1):x.ok?x.route:'Partial · rejected',x.base+' µs baseline',x.plan,x.sample+' µs · '+(x.override?'Override':'Simulated')];
 const ids=[6,0,7,1,2,8,3,4,5],places=innerOpen?[[8,2],[39,2],[70,2],[70,60],[39,60],[8,60],[8,81],[39,81],[70,81]]:layout;
 return '<svg class=connect viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true"><defs>'+['d','c','k','skip'].map((t,i)=>'<marker id="tip'+t+'" markerUnits="userSpaceOnUse" markerWidth="18" markerHeight="29" refX="14" refY="14" orient="auto"><path d="M0 0L16 14 0 28Z" fill="'+['#099789','#7355db','#c57716','#bcc0cf'][i]+'"/></marker>').join('')+'</defs>'+'<g id=wires>'+(innerOpen?expandedWires(p):wireMarkup(p))+'</g></svg>'+(innerOpen?loopContents(p):'')+ids.map((i,j)=>{
 let [n,type,ic]=flatNodes[i],pos=places[j],selected=focusNode===i&&!(innerOpen&&i===1&&inspectIteration);if(i===1){ic=innerOpen?'code':'repeat';n=innerOpen?'Patch':'Engineer ×10';desc[i]=innerOpen?x.mode+' · output':'Expand loop';}
 return '<button aria-pressed="'+selected+'" style="left:'+pos[0]+'%;top:'+pos[1]+'%" class="piece '+type+(selected?' selected':'')+((i===5&&rep||i===4&&!x.ok)?' dormant':'')+'" onpointerdown="startMove(event,'+j+')" onclick="movedClick('+i+')"><span class="kind">'+icon(ic,16)+type+(i>=6?' · JSON':'')+'</span><strong>'+n+'</strong><span class="value">'+esc(desc[i])+'</span></button>'
 }).join('')+'<span class="again '+(rep?'hot':'')+'">'+(rep?'Repeat · R'+(round+1):'Loop')+'</span>'
}
function panel(p){
 if(innerOpen&&inspectIteration&&!timer&&!heldDrafts.has(dk())&&!p.error)return childPanel(p);
 if(timer)return '<h2>Replaying round '+round+'</h2>'+pair('Recorded input',row().base+' µs')+pair('Skill','v'+row().pin)+pair('Observed',row().sample+' µs')+pair(row().ok?'Verified':'Retained',row().v+' µs')+pair('Decision',routeText(row()))+'<small>Read-only playback. No new operations.</small>'+button('Pause to edit','play()','soft','pause');
 let x=p.x,i=focusNode,d=state(),[name,type,ic]=flatNodes[i],content='';
 if(heldDrafts.has(dk()))return '<h2>'+name+'</h2>'+pair('Source',runid(runs[x.id-1])+' · R'+round)+pair('Plan',x.plan)+pair('Observed',x.sample+' µs')+pair('Decision',routeText(x))+summary(p)+'<p>Showing the recorded result. Unsaved edits for this round are set aside.</p>'+button('Resume edits','resumeDraft()','primary')+button('Discard edits','resetDraft()','soft');
 const field=(label,k,lo,hi)=>'<label>'+label+'<input type="number" value="'+(d[k]??'')+'" min="'+lo+'" max="'+hi+'" oninput="editField(\''+k+'\',this.value===\'\'?null:+this.value)"></label>';
 const list=(label,k,choices)=>'<label>'+label+'<select onchange="editField(\''+k+'\',JSON.parse(this.value))">'+choices.map(([v,l])=>'<option value="'+esc(JSON.stringify(v))+'" '+(d[k]===v?'selected':'')+'>'+l+'</option>').join('')+'</select></label>';
 if(i>=6){
 let key=['profile','plan','sample'][i-6],value=d[key]??jsonText(i===7?{strategy:x.plan}:{latencyUs:x.sample});
 content='<div><div class="flex spread sp5"><label for=raw>JSON output</label>'+ (i===6?button('Use recorded','state().profile=jsonText({baselineUs:row().base});render()','text'):button('Use upstream','autoData(&quot;'+key+'&quot;)','text'))+'</div><textarea class=raw id=raw spellcheck=false oninput="editField(\''+key+'\',this.value)">'+esc(value)+'</textarea></div><small>'+['Change baselineUs for this round only. The recorded input stays intact.','Try “Tile reuse” or “Reduce spills”. Editing this value overrides the Analyst output for this round.','Override latencyUs to test the validation rule with a synthetic sample.'][i-6]+'</small>'
 }else if(i===0)content=list('Skill at site A','pin',[[1,'v1 · Reduce spills'],[2,'v2 · Tile reuse']])+pair('Site B','v1 · unchanged')+'<small>v2 selects tile reuse at 80 µs. An edited plan takes precedence.</small>';
 else if(i===1)content=list('Patch strategy','mode',[['Default','Default'],['Conservative','Conservative']])+'<small>Conservative adds 2 µs to the simulated median unless you override the sample. No remote writes.</small>'+button('Inspect step '+iteration,'showLoop()','soft','repeat');
 else if(i===2)content=list('Simulated samples','samples',[[1,'1 sample'],[3,'3 samples'],[5,'5 samples']])+'<small>Synthetic samples center on the median, with a floor of 1 µs. A sample override has priority.</small>';
 else if(i===3)content=field('Minimum accepted gain (%)','min',0,100)+'<small>Reject candidates below this threshold and keep the previous baseline.</small>';
 else if(i===4)content=field('Target latency (µs)','goal',1,999)+list('When the target is missed','repeat',[[true,'Repeat the loop'],[false,'Stop this run']]);
 else content=(row().cap!==cur().cap?pair('Recorded limit · '+runid(runs[row().id-1]),row().cap)+pair('Branch limit · '+runid(cur()),cur().cap):'')+
  field('Maximum rounds','cap',round,cur().cap)+'<small>The parent limit cannot be extended. A denied repeat ends the branch with a partial result.</small>';
 return '<div class="flex spread"><span class="kind '+type+'">'+icon(ic)+' '+type+'</span><span id=statusTag>'+statusTag(p)+'</span></div><div class="flex spread"><h2>'+name+'</h2>'+button('Reset round edits','resetDraft()','text')+'</div>'+content+'<div id=summary aria-live=polite>'+summary(p)+'</div><div class=footAct><button id=applyFork class="primary wide" '+(p.error?'disabled':'')+' onclick="forkHere('+feedbackBinding()+')">'+icon('fork')+'Fork & run from R'+round+'</button><small>'+(round-1)+' inherited · New execution from R'+round+'</small></div>'
}
function studio(){
 const r=cur(),p=preview(),parent=runs[r.parent-1],parentRound=parent?Math.min(round,parent.rows.length):0;
 return '<div class="flatwork"><div class="box flatbox"><div class="bar"><div class="flex wrap types"><span class="kind Data">'+icon('box')+' Data</span><span class="kind Compute">'+icon('cpu')+' Compute</span><span class="kind Control">'+icon('branch')+' Control</span></div><div class=flex>'+(innerOpen?button('Collapse loop','hideLoop()','soft','repeat'):(past.length?button('Undo','undoMove()','ghost','repeat'):'')+button('Auto layout','alignAll()','ghost','studio'))+'</div></div><div class="unified '+(innerOpen?'opened':'')+'" id=liveGraph>'+drawGraph(p)+'</div><div class="legend"><span>'+(innerOpen?'Outer round '+round+' · Inner step '+iteration+'/10':'Click to edit · Drag to move or swap')+'</span><span class=grow></span>'+button('Log','showLog()','text','list')+button('Feedback & versions','versions()','text')+'</div></div><aside class="box dock" id=editor>'+panel(p)+'</aside></div>'+
 (parent?'<div class="branchline flex wrap"><b>'+runid(parent)+' · R'+round+' · '+(parent.rows[round-1]?parent.rows[round-1].v+' µs':'Not reached')+'</b> vs <b>'+runid(r)+' · R'+round+' · '+row().v+' µs</b><span class=grow></span>'+button(parentRound===round?'View parent':'View parent R'+parentRound,'openRun('+(parent.id-1)+','+parentRound+')','text')+button('Compare rounds','compare()','text')+'</div>':'')+timeline()
}

function timeline(){
 let r=cur(),x=row(),inherited=Math.min(round,r.start-1);
 const skipped=skippedRound?.run===r?'<small role=status>R'+skippedRound.requested+' was not reached. Showing R'+round+'.</small>':'';
 return '<div class="box timeline"><div class="flex spread"><div class="flex wrap"><h3>Recorded rounds</h3>'+runPicker()+skipped+tag(x.route==='Limit reached'?'Partial · limit':x.ok?x.route:'Partial · rejected',x.route==='Target met'?'green':'amber')+'</div><div class="flex wrap"><small>'+inherited+' inherited · '+(round-inherited)+' executed through R'+round+'</small>'+button(timer?'Pause':'Replay','play()','smallbtn',timer?'pause':'play')+'</div></div><div class=rounds>'+range(r.cap,i=>{let t=r.rows[i];if(i>=round&&timer)return '<button disabled>Round '+(i+1)+'</button>';if(i>=round&&x.route==='Repeat')return button('<small>Round '+(i+1)+'</small><span>Inspect</span>','pick('+(i+1)+','+r.id+','+sessionSerial+')');return t?button('<small>Round '+(i+1)+'</small><strong>'+t.v+' µs</strong><span class=meter><i style="width:'+Math.min(100,t.v/130*100)+'%"></i></span>','pick('+(i+1)+','+r.id+','+sessionSerial+')',(round===i+1?'sel ':'')+(t.id===r.id?(r.parent?'new':''):'inherited')):'<button disabled><small>Round '+(i+1)+'</small>Not reached</button>'})+'</div></div>'}
function reset(){skippedRound=null;revision=1;innerOpen=inspectIteration=false;iteration=5;extra.clear();stop();runs=[];runs.push(simulate(1));run=0;round=6;drafts.clear();heldDrafts.clear();focusNode=6;page=view=m=0;activePin=revision=1;reviews.clear();sideDrafts.clear();mockReviews.clear();guidedRuns.clear();depth=false;tour=-1;filter=group=0;render()}
const cur=()=>runs[run],row=()=>cur().rows[round-1],last=r=>r.rows.at(-1),runid=r=>'Run '+String(r.id).padStart(2,'0'),range=(n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join('');

let playbackGeneration=0;
function stop(){playbackGeneration++;clearInterval(timer);timer=null}

function pick(i,owner=cur().id,session=sessionSerial){
 if(owner!==cur().id||session!==sessionSerial||!Number.isInteger(i)||i<1||i>cur().cap)return;
 stop();round=Math.min(i,cur().rows.length);readRecorded(i);render()
}
function selectNode(i){inspectIteration=false;focusNode=i;render()}
function openRun(i,at=6,session=sessionSerial){
 if(session!==sessionSerial||!Number.isInteger(i)||!runs[i]||!Number.isInteger(at))return;
 stop();innerOpen=inspectIteration=false;focusNode=6;run=i;
 round=Math.min(Math.max(1,at),cur().rows.length);readRecorded(at);go(0)
}
function play(){
 innerOpen=inspectIteration=false;
 if(timer){stop();readRecorded();render();return}
 round=1;focusNode=0;if(drawer!==8)drawer=0;readRecorded();
 const generation=++playbackGeneration,owner=cur();
 timer=setInterval(()=>{
  if(generation!==playbackGeneration||cur()!==owner)return;
  if(round<owner.rows.length)round++;else stop();
  readRecorded();render()
 },900);render()
}

function config(){show('New full run','<label>Latency target (µs)<input type=number id=target min=1 max=999 value="'+goal+'"></label><label>Maximum rounds<input type=number id=cap min=1 max=7 value="'+limit+'"></label>'+pair('Site A','Analyst v'+activePin)+pair('Site B','Analyst v1')+pair('Effect policy','Local patch')+'<p>Settings apply to the next full run. Recorded runs keep their original values.</p><p id=warn></p>'+button('Save & run','saveConfig()','primary'))}
function valid(id,max){let n=+$(id).value;return Number.isInteger(n)&&n>0&&n<=max}
function saveConfig(){if(!valid('cap',7)||!valid('target',999))return $('warn').textContent='Use whole numbers. Choose 1–7 rounds and a target of 1–999 µs.';limit=+$('cap').value;goal=+$('target').value;launch()}
function launch(target=goal,maxRounds=limit){innerOpen=inspectIteration=false;recordRun(simulate(activePin,target,1,null,maxRounds));run=runs.length-1;round=cur().rows.length;focusNode=5;go(0)}
function routing(){show('Visual programming · Routing lab','<p>Change one repeat edge in this isolated example. Both revisions share the same three handlers.</p><div class="notice flex spread"><b>A · Add 1</b><b>B · Add 2</b><b>C · Check ≥ 6</b></div><div class="flex wrap">'+button('Repeat to A','repeatTo=0;routing()',repeatTo?'':'sel','repeat')+button('Repeat to B','repeatTo=1;routing()',repeatTo?'sel':'','repeat')+'</div><div id=path></div><small>This routing exercise leaves the performance workflow unchanged.</small>');let count=0,n=0,s='';do{let a=!n||!repeatTo;count+=(a?1:0)+2;s+=pair('Round '+(++n)+' · '+(a?'A B C':'B C'),count)}while(count<6);$('path').innerHTML=s+'<br>'+tag('Final count '+count,'purple')}

function stageCount(r){return r.rows.reduce((n,x)=>n+(x.id===r.id?x.stages.length:0),0)}
function compareRow(x,y){
 if(!x||!y)return 'Reached by one run only';
 const fields={base:'Input',pin:'Skill',goal:'Goal',cap:'Limit',min:'Minimum gain (%)',mode:'Strategy',samples:'Samples',repeat:'Repeat enabled',manual:'Plan override',plan:'Plan',override:'Sample override',sample:'Observation',ok:'Accepted',v:'Verified',requested:'Requested',route:'Route'};
 return Object.keys(fields).filter(k=>x[k]!==y[k]).map(k=>fields[k]+' '+esc(x[k])+' → '+esc(y[k])).join('<br>');
}
function diff(a,b){
 const changes=Array.from({length:Math.max(a.rows.length,b.rows.length)},(_,i)=>compareRow(a.rows[i],b.rows[i]));
 const first=changes.findIndex(Boolean);
 const cell=x=>x?x.v+' µs · '+routeText(x)+'<br><small>Run '+x.id+' · R'+x.i+' · goal '+x.goal+' µs</small>':'Not reached';
 return '<div class=notice>'+runid(b)+' · '+(b.start-1)+' inherited rounds · '+(b.rows.length-b.start+1)+' freshly executed · 0 remote writes</div>'+
 pair('First difference',first<0?'Same values and decisions. Separate executions.':'R'+(first+1))+
 table(['Round',runid(a),runid(b),'Changed values'],changes.map((change,i)=>'<tr class="'+(i===first?'highlight':'')+'"><td>R'+(i+1)+'</td><td>'+cell(a.rows[i])+'</td><td>'+cell(b.rows[i])+'</td><td>'+(change||(a.rows[i]===b.rows[i]?'Shared record':'Same values · fresh record'))+'</td></tr>').join(''))+
 pair('Final latency',last(a).v+' vs '+last(b).v+' µs')+pair('Simulated stages owned by each run',stageCount(a)+' vs '+stageCount(b))+'<small>Counts exclude inherited records. Each executed round records Analyze, Patch, Profile and Validate. Provider calls and token use are unknown.</small>';
}
function caseMatches(r){
 const x=r.rows[5];
 return round===6&&r.start===6&&r.pin===2&&r.cap===7&&r.goal===70&&r.rows.length===6&&
 r.rows.slice(0,5).every((row,i)=>row===runs[0].rows[i])&&x.id===r.id&&x.pin===2&&x.mode==='Default'&&x.samples===3&&x.min===3&&x.repeat&&
 !x.manual&&!x.override&&x.base===80&&x.plan==='Tile reuse'&&x.sample===68&&x.v===68&&x.ok&&x.route==='Target met';
}
function approvalBlock(){
 if(tour>=0)return 'Exit the guided demo before changing a binding.';
 if(activePin!==1)return 'Site A has already changed.';
 if(cur().revision!==revision)return 'Caller changed. Fork again from Run 01 at round 6.';
 if(heldDrafts.has(dk())||changed(state()))return 'Resolve unsaved edits before reviewing this record.';
 if(guidedRuns.has(cur().id))return 'This branch is a guided example. Start a separate experiment from Run 01.';
 if(cur().parent!==runs[0].id||!caseMatches(cur()))return 'Fork Run 01 at round 6. Change only the Analyst Skill to v2. Keep the original budget, policy and measurements.';
 if(mockReviews.has(cur().id)&&mockReviews.get(cur().id)!=='Approved')return 'This trial requires an approved mock review. For a rejected or superseded trial, start another pair.';
 if(reviews.get(dk())?.revision!==revision)return 'Save feedback for this exact run and round to enable approval.';
 return '';
}
function feedbackBinding(){
 return [cur().id,round,revision,sessionSerial,tour>=0?tourSerial:0].join(',')
}
function actionBinding(n=2){
 // A rollback acts on the caller revision, independent of edits to a feedback note.
 return n===1?[revision,sessionSerial].join(','):feedbackBinding()+','+(reviews.get(dk())?.serial||0)
}
function versions(){
 const block=approvalBlock(),note=sideDrafts.get(dk())??(round!==6?'':row().base===80?'Test tile reuse at the 80 µs baseline.':'Review the plan at the '+row().base+' µs baseline.');
 show('Feedback & versions',pair('Caller revision','r'+revision)+pair('Site A','Analyst v'+activePin)+pair('Site B','Analyst v1 · pinned')+
 '<label>Feedback on '+runid(cur())+' · round '+round+'<textarea id=note oninput="editNote(this.value,'+feedbackBinding()+')">'+esc(note)+'</textarea></label>'+
 button('Save feedback & case','saveNote('+feedbackBinding()+')','soft')+pair('Case · fast plan at round 6',caseMatches(cur())?'Matched fixture':'No match')+
 (activePin===2&&tour<0?button('Restore v1 in a new revision','adopt(1,'+actionBinding(1)+')','primary','repeat'):block?'<p>'+block+'</p>':'<button id=approveBranch class=primary onclick="adopt(2,'+actionBinding()+')">Approve & adopt v2 at site A</button>')+
 '<small>Local rehearsal only. Fixture results do not certify release readiness.</small>'+adoptionLog.map(x=>'<small>'+x+'</small>').join(''))
}
function editNote(value,...binding){
 if(binding.length&&binding.join(',')!==feedbackBinding())return;
 sideDrafts.set(dk(),value);reviews.delete(dk());
 if($('approveBranch'))$('approveBranch').disabled=true;
}
function saveNote(...binding){
 if(binding.length&&binding.join(',')!==feedbackBinding()||!$('note'))return;
 const note=$('note').value.trim();editNote(note);
 if(changed(state())||heldDrafts.has(dk())){
  versions();$('note').insertAdjacentHTML('afterend','<small>Note kept as a draft. Resolve the round edits, then save against the recorded result.</small>');return;
 }
 if(note)reviews.set(dk(),{note,revision,serial:++reviewSerial});
 versions();$('note').insertAdjacentHTML('afterend','<small>'+(note?'Case saved for this demo session.':'Enter a nonempty note.')+'</small>')
}
function adopt(n,...binding){
 if(tour>=0||binding.length&&binding.join(',')!==actionBinding(n))return versions();
 if(n===2?approvalBlock():n!==1||activePin!==2)return versions();
 const source=runid(cur())+' · R'+round;
 activePin=n;revision++;adoptionLog.push('r'+revision+' · Site A set to v'+n+' · Site B stayed on v1'+(n===2?' · '+source:''));launch(70,7);
 show(n===2?'Adopted at site A':'Previous binding restored',pair('Fresh verification · target 70 µs',runid(cur()))+pair('Final latency',last(cur()).v+' µs')+pair('Original run',last(runs[0]).v+' µs')+pair('Caller revision','r'+revision)+button('Review versions','versions()','primary'))
}
function table(head,body){return '<div class=table><table><thead><tr>'+head.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+body+'</tbody></table></div>'}
function historyPage(){return '<div class=stack><div class="box pad flex spread"><div><h2>Immutable run history</h2><p>Open a run or create a new branch from its saved state.</p></div>'+button('Run workflow','launch()','primary','play')+'</div><div class=box>'+table(['Run','Parent','Skill','Inherited','Executed','Final','Status',''],runs.map((r,i)=>'<tr><td>'+runid(r)+(guidedRuns.has(r.id)?'<br><small>Guided example</small>':'')+(mockReviews.has(r.id)?'<br><small>Review · '+mockReviews.get(r.id)+'</small>':'')+'</td><td>'+(r.parent?runid(runs[r.parent-1]):r.id===1?'Original':'Full run')+'</td><td>v'+r.pin+'</td><td>'+(r.start-1)+'</td><td>'+(r.rows.length-r.start+1)+'</td><td>'+last(r).v+' µs</td><td>'+routeText(last(r))+'</td><td>'+button('Open','if(sessionSerial==='+sessionSerial+')openRun('+i+','+r.rows.length+')','soft smallbtn')+(r.parent?button('Diff','historyCompare('+i+','+sessionSerial+')','ghost smallbtn'):'')+'</td></tr>').reverse().join(''))+'</div></div>'}
let arms=[],trialKey=0,issuedTrialKey=0;
function runTrial(){
 if(trial&&mock==='Pending')mockReviews.set(arms[1].id,'Superseded');
 arms=[1,2].map(n=>recordRun(simulate(n,70,6,runs[0])));
 // Run numbers restart after Reset. Event keys must not be reused.
 trialKey=issuedTrialKey=Math.max(issuedTrialKey+1,arms[1].id);
 trial=true;mock='Pending';mockReviews.set(arms[1].id,mock);render()
}
function decideTrial(decision,key=trialKey){
 if(!trial||key!==trialKey||mock!=='Pending'||!['Approved','Rejected'].includes(decision))return;
 mock=decision;mockReviews.set(arms[1].id,mock);render();
}
function inspectCandidate(key){
 if(!trial||key!==trialKey)return;
 openRun(arms[1].id-1,6)
}
function trialDeltas(){
 const [a,b]=arms;
 const delta=(from,to)=>((from.v-to.v)*100/from.v).toFixed(2)+'%';
 return pair('R6 latency reduction',delta(a.rows[5],b.rows[5]))+
  pair('Final latency reduction',delta(last(a),last(b)))+
  '<small>At R6 the control repeats. Its final value comes from R7. Both reductions use the control at the named comparison point.</small>'
}
function trials(){return '<div class="grid sp"><div class="box pad stack"><span class=label>Paired trial · Round 6</span><h2>Can a different Skill finish one round earlier?</h2><p>Start both branches at 80 µs with a 70 µs goal. Change only the Analyst binding. Both arms execute fresh work.</p>'+button(trial?'Repeat paired trial':'Run both variants','runTrial()','primary','play')+'</div><div class="box pad stack"><div class="flex spread"><h2>Mock PR review</h2>'+tag(mock,mock==='Approved'?'green':'amber')+'</div><p>Simulate a reviewer decision on the candidate. The original workflow stays pinned and no real PR is created.</p>'+(trial?mock==='Pending'?'<div class=flex>'+button('Approve','decideTrial(&quot;Approved&quot;,'+trialKey+')','soft','check')+button('Reject','decideTrial(&quot;Rejected&quot;,'+trialKey+')')+'</div>':'<small>Decision recorded for '+runid(arms[1])+'. Repeat the trial for a new review.</small>':'<small>Run the paired trial to enable review.</small>')+'</div></div>'+(trial?'<div class="box pad stack"><h2>Control v1 vs candidate v2</h2>'+diff(...arms)+trialDeltas()+pair('Regression · fast plan at 80 µs','Control fails · Candidate passes')+'<p>One synthetic pair illustrates behavior. It cannot establish a performance advantage on hardware.</p>'+button('Inspect candidate','inspectCandidate('+trialKey+')','soft')+'</div>':'')}
function insights(){
 let a=trial?arms[0]:simulate(1,70,6,runs[0]),b=trial?arms[1]:simulate(2,70,6,runs[0]),xx=i=>60+i*99,yy=v=>26+(130-v)*2.6;
 return '<div class=work><div class="box pad stack"><div class="flex spread"><h2>Verified latency · µs</h2>'+tag(trial?'Latest trial':'Reference pair','purple')+'</div><svg class=chart viewBox="0 0 720 260">'+[130,110,90,70].map(v=>'<text x="10" y="'+(yy(v)+5)+'" fill="#67718a">'+v+'</text><path d="M55 '+yy(v)+'H675" stroke="'+(v===70?'#11a480':'#dee1eb')+'" stroke-dasharray="5 4"/>').join('')+'<rect x="510" y="10" width="178" height="207" rx="9" fill="#724de5" opacity=".065"/><text x="535" y="36" fill="#6642cf">' + (trial?'New execution':'Example suffix') + '</text>'+[a,b].map((r,n)=>{let color=n?'#008d78':'#714eda';return '<polyline points="'+r.rows.map((x,i)=>xx(i)+','+yy(x.v)).join(' ')+'" fill="none" stroke="'+color+'" stroke-width="3" '+(n?'stroke-dasharray="7 5"':'')+'/>'+r.rows.map((x,i)=>'<circle cx="'+xx(i)+'" cy="'+yy(x.v)+'" r="5" fill="'+color+'"/>').join('')}).join('')+range(7,i=>'<text x="'+(xx(i)-8)+'" y="244" fill="#616c86">R'+(i+1)+'</text>')+'<text x="540" y="148" fill="#6446d5">76</text><text x="540" y="209" fill="#008c76">68</text></svg><div class=flex>'+tag('v1 · 69 µs in 7','purple')+tag('v2 · 68 µs in 6','green')+'</div></div><div class="box pad stack"><h2>Incremental work</h2><p>Only count newly executed operations after the checkpoint.</p>'+pair('Control · simulated stages',stageCount(a))+pair('Candidate · simulated stages',stageCount(b))+pair('Model requests','Unknown')+pair('Token usage','Unknown')+pair('GPU time','Unavailable')+'<p>No cost ranking is available without comparable usage data.</p></div></div><div class="box pad stack" style="margin-top:16px"><h2>Trace the divergence</h2><div class=grid>'+(trial?['Binding · v1 to v2','Plan · tile reuse','Sample · 76 to 68 µs','Route · repeat to exit'].map((s,i)=>button(s,'trace('+i+','+trialKey+')','soft',icons[[0,1,2,4][i]])).join(''):button('Run paired trial','runTrial()','primary'))+'</div><small>'+(trial?'Open a step to see the corresponding candidate node.':'Illustrative pair only. Run both variants to create inspectable records.')+'</small></div>'
}
function trace(i,key=trialKey){if(!trial||key!==trialKey||!Number.isInteger(i)||i<0||i>3)return;innerOpen=inspectIteration=false;run=arms[1].id-1;round=6;readRecorded();focusNode=[0,7,8,4][i];go(0)}
function advisor(){return '<div class="work"><div class="box pad stack"><div class=flex>'+sym('spark')+'<h2>Inspect the extra iteration</h2>'+tag('Research concept','amber')+'</div><p>Run 01 took an additional round after the spill-reduction plan reached 76 µs. The goal was 70 µs.</p><div class="notice stack"><h3>Hypothesis</h3>Try tile reuse at the 80 µs checkpoint. Hold the goal, environment and first five rounds fixed.</div><h3>Evidence</h3>'+button('Run 01 · Round 6 · Analyst','openRun(0);selectNode(0)','soft','search')+button('Run 01 · Round 6 · Decision','openRun(0);selectNode(4)','soft','gate')+'<h3>What could invalidate the result?</h3><p>The measurements are synthetic. Validate correctness, device conditions and repeated trials before using this strategy for real workloads.</p></div><div class="box pad stack"><h2>Human review</h2>'+pair('Access','Read only')+pair('Automatic adoption','Disabled')+pair('Remote writes','0')+'<p>This example suggestion is scripted. Only a person can start an experiment or change a binding.</p>'+button('Test suggestion','runTrial();go(2)','primary','play')+button('Open feedback','openRun(0);versions()','soft')+'</div></div>'}
const groups=[['Component library','box',[3,19,20],'Pin a dependency and change a single caller.'],['Model & tool adapters','cpu',[10,14,15],'Connect a provider and track observable usage.'],['Skill editor','code',[13],'Create a candidate without changing active bindings.'],['Data editor','layers',[1,2,3],'Map typed inputs and verify projections.'],['Agent editor','spark',[3,14,18],'Define the role, interface and permissions.'],['Workflow canvas','studio',[1,2],'Author a graph and validate a route.'],['Runtime','play',[4,5,6,9],'Commit state, recover work and isolate effects.'],['Run inspector','search',[7,17],'Read historical evidence and compare outcomes.'],['Visual debugger','fork',[6,8,9],'Replay the prefix and execute a fresh suffix.'],['Evaluation','check',[10,11,12,16,17,21],'Turn feedback into reviewed regression cases.'],['Architecture & release','flag',[18,19,20,22],'Approve one change and verify pilot evidence.']];
function modules(){return links()+'<div class="box pad sp flex spread"><div><h2>11 modules · 22 independent work units</h2><p>Open a module to see its interfaces and local acceptance checks. Shared cards appear in multiple modules.</p></div>'+button('Integration gates','group=1;go(7)','soft','layers')+'</div><div class=grid>'+groups.map(([n,ic,ids,d],i)=>button(sym(ic,cols[i%6],bgs[i%6])+'<div><small>Module '+String(i+1).padStart(2,'0')+'</small>'+n+'<p>'+d+'</p><p>'+ids.map(j=>cards[j-1][0]).join(' · ')+'</p></div>','moduleDetail('+i+')','box item')).join('')+'</div>'}
function moduleDetail(i){let [n,ic,ids,d]=groups[i];show(n,'<p>'+d+'</p>'+ids.map(j=>{let [id,area,role,outcome,op,test]=cards[j-1];return '<div class="box pad stack"><div class="flex wrap">'+tag(id,'purple')+'<b>'+role+'</b></div><code>'+op+'</code><p>'+outcome+'</p><small>Local check · '+test+'</small></div>'}).join('')+button('Select related node','inspectIteration=false;selectNode('+[0,2,0,0,0,4,1,2,4,3,5][i]+')','primary'))}
const features=[['Visual authoring & typed ports',0],['Record, replay & round fork',0],['Feedback, adoption & rollback',0],['Local assertions and saved cases',0],['Nested execution & mock PR',1],['Paired trials & CI regressions',1],['First divergence',1],['Cost and usage analysis',2],['Dependency propagation',2],['Evidence-based advisor',3],['Live stepping and breakpoints',1],['Fine-grained suffix reuse',3]];
function matrix(){return table(['Capability',...stages],features.map(([n,k])=>'<tr><td>'+n+'</td>'+range(4,i=>'<td class="'+(i===m?'highlight':'')+'">'+(i<k?'—':i===k?tag(i===3?'Explore':'New',i===3?'amber':'purple'):'Included')+'</td>')+'</tr>').join(''))}
function roadDiff(){show('What changes at each milestone?',matrix()+'<p>Each stage retains earlier capabilities. These views group features by scope. The build plan uses M0 through M6. Pilot-42 is due at M5. Select a stage to explore the same workflow.</p><div class="flex wrap">'+stages.map((s,i)=>button(s,'stage('+i+')',m===i?'primary':'')).join('')+'</div>')}
function roadmap(){return '<div class="grid sp">'+stages.map((s,i)=>'<div class="box pad stack">'+tag(s,i===m?'purple':'')+'<h2>'+titles[i]+'</h2><p>'+descs[i]+'</p>'+button('Explore '+s,'stage('+i+')',i===m?'primary':'soft')+'</div>').join('')+'</div><div class=box>'+matrix()+'</div>'}
function gates(){return '<div class="box pad stack"><div class="flex spread"><div class=seg>'+button('42 required cases','group=0;render()',!group?'sel':'')+button('6 integration gates','group=1;render()',group?'sel':'')+'</div>'+tag('Unverified','amber')+'</div><p>These are acceptance requirements. Choose a case ID to inspect its expected outcome. These tests have not been run against a production build.</p>'+(group?'': '<input placeholder="Filter by ID or scenario" aria-label="Filter cases" oninput="filterChecks(this.value)">')+'<div id=checks>'+checkRows('')+'</div></div>'}
function checkLabel(id,t){
 return id.startsWith('G')?t.slice(1,-1).split('|').slice(0,3).map(x=>x.trim().replace(/^G\d \/ /,'')).join(' · '):t.replace(/^M1\. /,'');
}
function matchingChecks(v,gatesOnly){
 const text=v.trim().toLowerCase();
 return checks.filter(([id,t])=>id.startsWith('G')===gatesOnly&&(id+' '+checkLabel(id,t)).toLowerCase().includes(text))
}
function checkRows(v){return matchingChecks(v,!!group).map(([id,t])=>'<div class="flex" style="align-items:start;padding:12px 0;border-bottom:1px solid #eee">'+(group?button(id,'readGate('+checks.findIndex(c=>c[0]===id)+')','soft smallbtn'):button(id,'readCase('+checks.findIndex(c=>c[0]===id)+')','soft smallbtn'))+'<p>'+esc(checkLabel(id,t))+'</p></div>').join('')||'No matching cases'}
function filterChecks(v){
 caseSearch=v;$('checks').innerHTML=checkRows(v);
 if(focusCase===null)return;
 if(group||!matchingChecks(v,false).includes(checks[focusCase]))restoreSide();
 else readCase(focusCase,false)
}
const steps=[['Pilot · Start with a decision','The baseline reaches 76 µs in round 6. The target is 70 µs, so the workflow repeats.'],['Pilot · Test a different Skill','Five inherited rounds. Tile reuse reaches 68 µs at round 6 and avoids round 7. No external writes.'],['Integration · Run a controlled experiment','Two freshly executed branches share one checkpoint. Compare their routes and simulate a review.'],['Analysis · Account for the difference','Trace the changed plan and the work it removed. Unreported tokens remain unknown.'],['Vision · Keep people in control','An advisor proposes a test using past evidence. A human authorizes any change.'],['Delivery · Parallel ownership','Each team can start from a contract. Connect the real endpoints at six defined gates.'],['Roadmap · Expand in stages','Prove the first loop, then scale evaluation and investigate selective reuse.']];
function tourBar(){
 const move=d=>'stepTour('+d+','+tour+','+tourSerial+')';
 return '<div class="tour flex"><div class=grow><small>GUIDED DEMO　'+(tour+1)+' / '+steps.length+'</small><strong>'+steps[tour][0]+'</strong><p>'+steps[tour][1]+'</p></div>'+(tour>0?button('Back',move(-1),'ghost'):'')+button(tour===6?'Finish':'Next',move(1))+(tour<6?button('Exit','endTour('+tourSerial+')','ghost'):'')+'</div>'}
function startTour(){
 dismissMenu();if(tourOrigin)return;tourSerial++;
 cancelGesture();
 // Preserve user decisions and unsaved inputs. Guided runs remain visible in history.
 tourOrigin={run,round,focusNode,innerOpen,inspectIteration,iteration,drawer,m,diffIndex,group,caseSearch,
  extra:new Set(extra),trial,arms,trialKey,mock,drafts,heldDrafts,sideDrafts,reviews,goal,limit,repeatTo,
  layout,past,dockHeight,toolScroll,view,slide,probe,branchVisible,assumptions,skippedRound};
 layout=layout.map(t=>t.slice());past=[];assumptions=assumptions.slice();
 trial=false;arms=[];mock='Pending';trialKey=0;
 drafts=new Map();heldDrafts=new Map();sideDrafts=new Map();reviews=new Map();
 innerOpen=inspectIteration=false;tour=-1;stepTour(1)
}
function endTour(serial=tourSerial){
 if(!tourOrigin||serial!==tourSerial)return;
 stop();cancelGesture();tour=-1;
 if(tourOrigin){
  if(trial&&mock==='Pending')mockReviews.set(arms[1].id,'Demo ended');
  ({run,round,focusNode,innerOpen,inspectIteration,iteration,drawer,m,diffIndex,group,caseSearch,
    extra,trial,arms,trialKey,mock,drafts,heldDrafts,sideDrafts,reviews,goal,limit,repeatTo,
    layout,past,dockHeight,toolScroll,view,slide,probe,branchVisible,assumptions,skippedRound}=tourOrigin);
  tourOrigin=null;
 }
 render(false)
}
function stepTour(d,step=tour,serial=tourSerial){
 if(!tourOrigin||serial!==tourSerial||step!==tour||![1,-1].includes(d)||tour+d<0)return;
 innerOpen=inspectIteration=false;stop();tour+=d;if(tour===steps.length)return endTour();m=[0,0,1,2,3,3,3][tour];view=0;round=6;run=0;readRecorded();focusNode=4;
 if(tour===1){
  if(!tourOrigin.candidate){recordRun(simulate(2,70,6,runs[0]));tourOrigin.candidate=runs.length-1}
  run=tourOrigin.candidate;readRecorded();
 }
 if(tour===2&&!trial)runTrial();drawer=[0,0,2,3,4,5,6][tour];render()}
function confirmReset(){askReset()}
reset()

function links(){
 const steps=[['Author',5,'Graph'],['Resolve',0,'Pinned plan'],['Execute',6,'Trace'],['Inspect',7,'Checkpoint'],['Fork',8,'New run'],['Evaluate',9,'Evidence'],['Adopt',10,'New revision']];
 return '<div class="box pad sp"><div class="flex spread sp"><h3>How modules connect</h3>'+tag('Runtime handoffs · independent builds','purple')+'</div><div class="handoffs">'+steps.map(([t,i,b])=>button('<b>'+t+'</b><small>'+b+'</small>','moduleDetail('+i+')','soft')).join('')+'</div></div>'
}

async function offline(){
 try{
 let html;
 if(location.protocol==='file:'){show('Offline copy','<p>This file is already a standalone copy. Open it in a browser to start a fresh session.</p>');return}
 const result=await Promise.all(['index.html','style.css','data.js','studio.js','designer.css','engine.js','designer.js'].map(async path=>{const response=await fetch(path);if(!response.ok)throw Error();return response.text()}));
 html=result[0].replace('<link rel=stylesheet href="style.css">',()=>'<style>'+result[1]+'</style>').replace('<script src="data.js"></script><script src="studio.js"></script>',()=>'<script>'+result[2]+result[3].replaceAll('</script>','<\\/script>')+'</script>');
 html=html.replace('<link rel=stylesheet href="designer.css">',()=>'<style>'+result[4]+'</style>').replace('<script src="engine.js"></script><script src="designer.js"></script>',()=>'<script>'+result[5]+'\n'+result[6]+'</script>');
 let a=document.createElement('a');a.href=URL.createObjectURL(new Blob([html],{type:'text/html'}));a.download='Agent_Studio_Demo.html';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
 }catch{show('Download unavailable','<p>Open the hosted demo in a browser and try again.</p>')}
}

let slide=0,probe=0,branchVisible=false,assumptions=[12,20,16,1],storedProbe=false;
const chapters=[
 ['Product vision','A visual workspace for improving agents','An engineer can trace a decision, change one Skill and test it against the same starting state. The reviewer decides what to adopt.'],
 ['Pilot  /  Visual debugging','Change the sixth round. Keep the first five.','The original workflow reached its 70 µs target in seven rounds. Try a different Analyst strategy from the same 80 µs checkpoint.'],
 ['Pilot  /  Engineering proof','Can one team change a binding safely?','EXT-01 tests how a new L2 cache metric reaches one Analyst without changing what another caller sees.'],
 ['Integration  /  Controlled experiments','Compare two strategies on equal terms','Both variants start at round 6. Each executes its own suffix. The same target, workspace and remaining budget apply to both.'],
 ['Analysis  /  Investment decision','When does the work pay back?','Adjust the planning assumptions. This model counts active engineering time only. It excludes hardware costs and unreported tokens.'],
 ['Vision  /  Research proposal','An advisor can propose a fix. People approve it.','A read-only reviewer connects a failed expectation to the exact event and suggests the smallest experiment that could disprove its hypothesis.'],
 ['Delivery  /  Parallel development','Build independently. Verify together.','Each team starts with versioned examples and a local substitute. Real components meet at the boundaries where their behavior must agree.'],
 ['Decision  /  Pilot scope','Start with one reversible improvement','The proposed pilot uses a real editor, durable execution and version management with simulated external services. Expand only after the first path is dependable.']
];
function readGate(i){
 if(i<42||i>=checks.length||!Number.isInteger(i))return;
 const [id,record]=checks[i];
 const [label,cards,required,proof]=record.slice(1,-1).split('|').map(x=>esc(x.trim()));
 show(label+' · '+(i-41)+' of 6',tag('Unverified · joint gate only','amber')+'<h3>Work cards</h3><p>'+cards+'</p><h3>Required behavior</h3><p>'+required+'</p><h3>Expected evidence</h3><div class=notice>'+proof+'</div>'+
 (id==='G6'?'<p>Record both clean store IDs, the shared build ID and evidence from G1–G5. Internal stubs cannot establish a pass.</p>':'')+
 '<div class="flex spread">'+(i>42?button('Previous','readGate('+(i-1)+')'):'<span></span>')+(i<47?button('Next gate','readGate('+(i+1)+')','primary'):button('Finish','restoreSide()','primary'))+'</div>');
}
function readCase(i,scroll=true){
 if(!Number.isInteger(i)||i<0||i>=42)return;
 const [id,scenario]=checks[i],results=matchingChecks(caseSearch,false),pos=results.indexOf(checks[i]);
 if(pos<0)return;
 const move=j=>'readCase('+checks.indexOf(results[j])+')';
 show(id+' · '+(pos+1)+' of '+results.length,tag('Unverified · requirement only','amber')+'<h3>Test action</h3><p>'+esc(scenario.replace(/^M1\. /,''))+'</p><h3>Expected evidence</h3><div class=notice>'+esc(expected[id])+'</div>'+(i===0?button('Explore the L2 example','present(2)','soft','layers'):'')+'<div class="flex spread">'+(pos>0?button('Previous',move(pos-1)):'<span></span>')+(pos+1<results.length?button('Next case',move(pos+1),'primary'):button('Finish','restoreSide()','primary'))+'</div>',scroll);
 focusCase=i
}
const dp=(s)=>'<section class=pane>'+s+'</section>',dl=(a,b)=>'<div class=dkline><span>'+a+'</span><b>'+b+'</b></div>',dn=(a,b,c)=>dp('<small>'+a+'</small><div class="giant accent">'+b+'</div><p>'+c+'</p>');
function present(i=0){
 dismissMenu();if(timer){stop();render()}let deck=$('deck');
 if(!deck){deck=document.createElement('section');deck.id='deck';deck.setAttribute('aria-label','Manager presentation');document.body.appendChild(deck);document.body.style.overflow='hidden';app.inert=true;
 if(deck.requestFullscreen)deck.requestFullscreen().catch(()=>{});}
 slide=i;paintDeck()
}
function leaveDeck(dest){
 let d=$('deck');if(!d)return;
 if(document.fullscreenElement===d)document.exitFullscreen().catch(()=>{});
 d.remove();document.body.style.overflow='';app.inert=false;
 if(dest===7){group=0;caseSearch='';go(7);readCase(0)}else if(dest===5)go(5);else if(dest===0){openRun(0);selectNode(4)}else if(dest!==undefined){stage(dest)}
}
function flip(i){if(i<0)return;if(i===chapters.length)return leaveDeck();slide=i;paintDeck()}
function paintDeck(){
 let [topic,title,desc]=chapters[slide];
 $('deck').innerHTML='<div class=rail><div class="brand flex">'+icon('layers',25)+' Agent Studio</div><small>MANAGER DEMO　 /　 SIMULATED DATA</small>'+button('Design & debug','Designer.enter()','','studio')+button('Exit','leaveDeck()','','close')+'</div><div class=shell3><div class=topic>'+topic+'</div><h1>'+title+'</h1><p>'+desc+'</p>'+screenBody()+'</div><footer class=rail><small>'+(slide+1)+' / 8</small><div class=strip>'+chapters.map((x,i)=>'<button aria-label="'+x[0]+'" title="'+x[0]+'" class="'+(slide===i?'sel':'')+'" onclick="flip('+i+')"></button>').join('')+'</div><div class=flex>'+(slide?button('Back','flip(slide-1)'):'')+button(slide===7?'Finish':'Next','flip(slide+1)','primary')+'</div></footer>';
 $('deck').scrollTop=0;if(slide===4)calcRoi()
}
function screenBody(){
 const track=(a,b)=>'<div class=track>'+range(7,i=>'<div class="'+(i<5?'':a[i]?(b?'winner':'fresh'):'skip')+'"><small>R'+(i+1)+'</small>'+(a[i]||'—')+'</div>')+'</div>';
 if(slide===0)return '<div class=heroFlow>'+[['studio','Build','Wire typed agents'],['search','Inspect','Find the decision'],['fork','Fork','Change one Skill'],['check','Validate','Check evidence'],['branch','Adopt','Keep a rollback path']].map(([ic,t,b])=>dp(icon(ic,32)+'<h3>'+t+'</h3><small>'+b+'</small>')).join('')+'</div><div class=proof>'+button('Design an Agent system','Designer.enter()','primary','studio')+'　Set a breakpoint, step through a node and inspect its assertions.</div>';
 if(slide===1)return dp('<small>Original · latency in µs</small>'+track([120,110,100,90,80,76,69],false)+(branchVisible?'<small>Candidate · first five rounds inherited</small>'+track([120,110,100,90,80,68],true):'')+'<div class="flex spread wrap">'+button(branchVisible?'Reset example':'Fork at round 6','branchVisible=!branchVisible;paintDeck()','primary','fork')+(branchVisible?'<b class=accent>68 µs · target met one round earlier</b>':'<small>Change the plan from spill reduction to tile reuse.</small>')+button('Open replay','leaveDeck(0)')+button('Debug with breakpoints','Designer.enter()','soft')+'</div>');
 if(slide===2)return '<div class=dgrid>'+['A · Unchanged binding','B · Selected binding'].map((name,j)=>dp('<h3>'+name+'</h3>'+dl('Latency','76 µs')+dl('Bandwidth','315 GB/s')+dl('L2 hit rate',j===1&&probe>=2?'<span class=accent>87%</span>':'Not exposed')+dl('Target','70 µs'))).join('')+'</div><div class="flex wrap">'+button(['Add L2 to source','Map L2 to B only','Simulate restart','Reset example'][probe],'probe=(probe+1)%4;paintDeck()','primary')+'<small>'+['The source has no L2 counter yet.','Source now reports 87%. Neither binding has changed.','Only B receives the additional counter.','Simulated reload preserves both projections.'][probe]+'</small></div><div class=proof>Release proof requires actual input traces before and after a real restart, plus a change list. This illustration does not pass the test.</div>';
 if(slide===3)return '<div class="dgrid three">'+dn('Control · v1','69 µs','Two fresh rounds. Eight simulated stages.')+dn('Candidate · v2','68 µs','One fresh round. Four simulated stages.')+dn('External writes','0','Mock review isolates the experiment from production.')+'</div><div class="flex spread wrap"><small>A single simulated pair cannot establish a hardware speedup.</small>'+button('Open paired trial','leaveDeck(1)','primary')+'</div>';
 if(slide===4)return '<div class=dgrid>'+dp('<div class="stack">'+['Investigations per month','Active minutes saved per case','Initial engineering hours','Monthly maintenance hours'].map((n,i)=>'<label>'+n+'<input type=number min=0 step=any value="'+assumptions[i]+'" oninput="assumptions['+i+']=this.value;calcRoi()"></label>').join('')+'</div>')+dp('<small>Estimated labor payback</small><div class="giant accent" id=payback></div><div id=savings></div><br><small>Payback = initial hours ÷ net hours saved per month. The calculation uses unrounded savings. All inputs are illustrative.</small><br>'+button('Reset assumptions','assumptions=[12,20,16,1];paintDeck()'))+'</div>';
 if(slide===5)return '<div class=dgrid>'+dp('<h3>Evidence from round 6</h3>'+dl('Baseline','80 µs')+dl('Observed','76 µs')+dl('Target','70 µs')+dl('Next action','Repeat'))+dp('<h3 class=accent>Proposed experiment</h3><p>Try tile reuse at the same checkpoint. Repeat on comparable hardware before making a performance claim.</p><br>'+button('Open advisor','leaveDeck(3)','primary','spark'))+'</div><div class=proof>The advisor can cite evidence. It cannot publish a change, approve itself or bypass regression checks.</div>';
 if(slide===6)return '<div class="dgrid three">'+dn('Ownership','11','Modules cover authoring, runtime, inspection and change control.')+dn('Parallel work','22','Work units each have an interface, a local double and a test.')+dn('Integration','5 + 1','Five focused integration checks feed one end-to-end review.')+'</div><div class=flex>'+button('Inspect ownership','leaveDeck(5)','primary','box')+'</div>';
 return dp(dl('Pilot · Prove the loop','42 cases + 6 joint gates')+dl('Integration · Scale evaluation','Paired trials and CI')+dl('Analysis · Examine return','Time saved and cost coverage')+dl('Vision · Research','Assisted diagnosis'))+'<div class="flex spread wrap"><small>M5 requires two separate clean stores on one build, fault scenarios and a verified rollback.</small>'+button('Review 42 cases','leaveDeck(7)','primary','list')+'</div>'
}
function calcRoi(){
 const [n,t,build,ops]=assumptions.map(Number),gross=n*t/60,difference=gross-ops;
 // Cancel arithmetic noise at decimal break-even without zeroing small real savings.
 const net=Math.abs(difference)<=Number.EPSILON*2*Math.max(gross,ops)?0:difference;
 // A tenth of an hour can double the displayed savings for a three-minute case.
 const hours=h=>{
  const rounded=Number(h.toPrecision(6));
  return Number.isInteger(rounded)?rounded.toFixed(1):String(rounded)
 };
 const valid=assumptions.every(v=>String(v).trim()!==''&&Number.isFinite(+v)&&+v>=0)&&Number.isFinite(gross)&&Number.isFinite(net);
 $('payback').textContent=valid?(build===0?'No initial outlay':net<=0?'No payback':!Number.isFinite(build/net)?'Outside range':build/net<0.05?'<0.1 month':(build/net).toFixed(1)+' months'):'Check inputs';
 $('savings').innerHTML=valid?dl('Gross hours saved / month',hours(gross))+dl('Net hours saved / month',hours(net)):'Enter nonnegative numbers.'
}
document.addEventListener('keydown',e=>{if(!$('deck'))return;if(e.key==='Escape')return leaveDeck();if(e.target.tagName==='INPUT')return;if(e.key==='ArrowRight')flip(slide+1);if(e.key==='ArrowLeft')flip(slide-1)})
function openSection(){
 if($('forge')&&['#log','#loop','#review','#present','#replay'].includes(location.hash))Designer.replay();
 if(location.hash==='#replay'){stop();drawer=0;innerOpen=inspectIteration=false;readRecorded();render()}
 if(location.hash==='#loop'){page=drawer=0;round=6;run=0;readRecorded();showLoop(5)}
 if(location.hash==='#present')present(0);
 if(location.hash==='#log')showLog()
 if(location.hash==='#review'){group=0;caseSearch='';go(7);readCase(0)}
}
window.addEventListener('hashchange',()=>{modal.close();leaveDeck();openSection()});
openSection()
