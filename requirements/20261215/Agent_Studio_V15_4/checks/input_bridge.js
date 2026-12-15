// Inside the local workbench closure. Use the current draft, the real undo stack and the real trace.
window.practiceInput=Object.freeze({
 view(){
  const n=P.graphs[P.root].nodes.find(x=>x.kind==='input');
  return {project:P.title,slot:db.idx,revision:version,root:P.root,node:n?.id,
   fields:Object.fromEntries(Object.entries(n?.values||{}).filter(([,x])=>Number.isFinite(x))),
   busy:!!run, invalid:Flow.issues(P).length>0};
 },
 submit(base,mode,field,value,messages){
  const x=this.view();
  if(x.busy||x.invalid||!['run','design'].includes(mode)||!Object.hasOwn(x.fields,field)||
     !Number.isSafeInteger(value)||Math.abs(value)>1000000) throw Error('Select a valid numeric input in Design and refresh the target.');
  if(JSON.stringify(x)!==JSON.stringify(base)) throw Error('The project or draft changed. Refresh the target and review again.');
  const apply=p=>{site(p.graphs[p.root],x.node).values[field]=value;};
  const next=clone(P);apply(next);
  const issues=Flow.issues(next);
  if(issues.length)throw Error(issues[0].message);
  if(mode==='design'){
   if(x.fields[field]===value)throw Error('The draft already has this value.');
   commit(apply);
   return 'Draft v'+version+' saved in this session. No run started. Inspect Input or choose Undo.';
  }
  const r=Flow.start(next);
  Object.assign(r,{num:nextRun++,rev:version,stamp:timestamp(),
    inputTrial:Object.freeze({field,value,messages:Object.freeze([...messages])})});
  log.unshift(r);goRun(r);pos=0;filter='';Flow.move(r,'run');goRun(r);
  return 'Run '+r.num+' · '+r.status+(r.result?' · '+JSON.stringify(r.result):' · Use the shared debugger to continue.')+
    ' · '+r.events.length+' events so far. The draft still holds '+x.fields[field]+'.';
 }
});
