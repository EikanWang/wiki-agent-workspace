/* Shared, scenario-independent graph validator and scoped local execution model. */
(() => {
'use strict';
const own=(o,k)=>o!=null && Object.hasOwn(o,k);
const dict=o=>o!==null && typeof o==='object' && !Array.isArray(o);
const keys=o=>dict(o)?Object.keys(o):[];
const get=(o,k)=>own(o,k)?o[k]:undefined;
const valid=k=>typeof k==='string' && /^[a-zA-Z_][a-zA-Z0-9_]*$/.test(k) && !['__proto__','prototype','constructor'].includes(k);
const nodes=g=>Array.isArray(g?.nodes)?g.nodes:[];
const pick=(g,kind)=>nodes(g).find(n=>n?.kind===kind);
const same=(a,b)=>a.length===b.length && a.every(x=>b.includes(x));
const agentOf=(p,n)=>get(p?.agents,n?.agent);
const childId=(p,n)=>n?.kind==='loop'?n.graph:n?.kind==='parallel'?n.arms?.left:agentOf(p,n)?.graph;
const childOf=(p,n)=>get(p?.graphs,childId(p,n));
function params(p,n){
 if(!['agent','parallel','loop'].includes(n?.kind))return [];
 if(n.kind==='agent'&&agentOf(p,n)?.skill){
  const a=get(p?.skills,agentOf(p,n).skill)?.params;
  return Array.isArray(a)?[...a]:[];
 }
 return keys(pick(childOf(p,n),'input')?.values);
}
function outputs(p,g,n){
 switch(n?.kind){
 case 'input':case 'data':return keys(n.values);
 case 'approval':return ['approved'];
 case 'branch':return ['decision'];
 case 'result':return keys(n.inputs);
 case 'parallel':return ['left','right'];
 case 'agent':
  if(agentOf(p,n)?.skill)return keys(get(p?.skills,agentOf(p,n).skill)?.outputs);
  return keys(pick(childOf(p,n),'result')?.inputs);
 case 'loop':return keys(pick(childOf(p,n),'result')?.inputs);
 default:return [];
 }
}
const outcomes=n=>n.kind==='data'||n.kind==='result'?[]:n.kind==='branch'||n.kind==='approval'?['yes','no']:['next'];
// On a DAG, the immediate dominator of a join is the deepest common ancestor
// of its enabled predecessors. A compact tree avoids a growing set per node.
function controlIndex(prev,entry){
 const next=new Map(),remaining=new Map(),ready=[];
 const parent=new Map(),level=new Map(),children=new Map();
 for(const [id,ps] of prev){
  next.set(id,[]);remaining.set(id,ps.size);
  if(!ps.size)ready.push(id);
 }
 for(const [id,ps] of prev)for(const p of ps)next.get(p).push(id);
 function common(a,b){
  while(a!==b){
   if(level.get(a)<level.get(b))b=parent.get(b);
   else a=parent.get(a);
  }
  return a;
 }
 for(let i=0;i<ready.length;i++){
  const id=ready[i],ps=[...prev.get(id)].filter(p=>level.has(p));
  if(id===entry||ps.length){
   const up=id===entry?null:ps.reduce(common);
   parent.set(id,up);level.set(id,up===null?0:level.get(up)+1);children.set(id,[]);
   if(up!==null)children.get(up).push(id);
  }
  remaining.delete(id);
  for(const to of next.get(id)){
   const count=remaining.get(to)-1;
   remaining.set(to,count);
   if(!count)ready.push(to);
  }
 }
 // Preorder ranges answer every producer-availability check in constant time.
 const begin=new Map(),end=new Map(),stack=level.has(entry)?[entry]:[];
 while(stack.length){
  const id=stack.at(-1);
  if(begin.has(id)){end.set(id,begin.size);stack.pop();continue}
  begin.set(id,begin.size);
  for(const child of children.get(id))stack.push(child);
 }
 return {remaining,reachable:id=>begin.has(id),
  dominates:(a,b)=>begin.get(a)<begin.get(b)&&begin.get(b)<end.get(a)};
}
function jsonShape(p){
 const stack=new Set();
 function visit(x){
  if(x===null||typeof x==='boolean'||typeof x==='string'||Number.isFinite(x))return;
  if(typeof x!=='object'||stack.has(x))throw Error('Expected JSON values without cycles or non-finite numbers.');
  const array=Array.isArray(x);
  if(array?Object.keys(x).length!==x.length:Object.prototype.toString.call(x)!=='[object Object]')throw Error('Expected a JSON record or list.');
  stack.add(x);
  for(const v of Object.values(x))visit(v);
  stack.delete(x);
 }
 visit(p);
}
function validate(p){
 const out=[];
 const issue=(message,g,n)=>out.push({graph:g?.id||p?.root||'',node:n?.id||'',message});
 const expr=(src,names,label,g,n)=>{
  try{globalThis.Expr.check(src,names)}
  catch(e){issue(label+' — '+e.message,g,n)}
 };
 if(!dict(p)||p.format!=='graph-lab/1'){
  issue('Expected a graph-lab/1 project.');return out;
 }
 jsonShape(p);
 for(const field of ['graphs','agents','skills']){
  const records=p[field];
  if(!dict(records)){issue('Missing '+field+' dictionary.');continue}
  for(const [id,record] of Object.entries(records)){
   if(!valid(id)||!dict(record)||id!==record.id)issue('Invalid '+field+' ID or mismatched dictionary key '+id+'.');
   else if(own(record,'name')&&typeof record.name!=='string')issue('Invalid display name for '+id+'.');
  }
 }
 if(out.length)return out;
 if(!valid(p.root)||!own(p.graphs,p.root))issue('Choose an existing root workflow.');
 for(const s of Object.values(p.skills)){
  if(own(s,'mode')&&!['expression','handoff'].includes(s.mode))issue('Choose expression or handoff for Skill '+s.id+'.');
  if(s.mode==='handoff'&&(typeof s.instructions!=='string'||!s.instructions.trim()))issue('Handoff Skill '+s.id+' needs instructions.');
  if(!Array.isArray(s.params)||!s.params.every(valid)||new Set(s.params).size!==s.params.length){
   issue('Skill '+s.id+' requires a list of unique parameter names.');continue;
  }
  if(!keys(s.outputs).length)issue('Skill '+s.id+' needs an output.');
  for(const k of keys(s.outputs)){
   if(!valid(k))issue('Invalid output name '+k+' for Skill '+s.id+'.');
   else if(s.mode!=='handoff')expr(s.outputs[k],s.params,'Skill '+s.id+' · '+k);
  }
 }
 for(const a of Object.values(p.agents)){
  if(own(a,'role')&&typeof a.role!=='string')issue('Agent '+a.id+' needs a text role.');
  const leaf=own(a,'skill');
  if(leaf===own(a,'graph'))issue('Agent '+a.id+' must reference exactly one Skill or workflow.');
  else if(leaf? !valid(a.skill)||!own(p.skills,a.skill): !valid(a.graph)||!own(p.graphs,a.graph))issue('Missing '+(leaf?'Skill':'workflow')+' for Agent '+a.id+'.');
 }
 const refs=new Map();
 for(const g of Object.values(p.graphs)){
  const ids=new Map(),calls=[];
  refs.set(g.id,calls);
  const bad=(n,m)=>issue(m,g,n);
  for(const n of nodes(g)){
   if(!dict(n)||!valid(n.id)||ids.has(n.id)){bad(n,'Duplicate or invalid node ID in '+g.id+'.');continue}
   ids.set(n.id,n);
  }
  const all=[...ids.values()],steps=all.filter(n=>n.kind!=='data');
  const entries=all.filter(n=>n.kind==='input'),ends=all.filter(n=>n.kind==='result');
  if(entries.length!==1)bad(entries[0],'Workflow '+g.id+' needs exactly one Input.');
  if(!ends.length)bad(entries[0],'Workflow '+g.id+' needs a Result.');
  const prev=new Map(steps.map(n=>[n.id,new Set()]));
  for(const n of all){
   const problem=m=>bad(n,m);
   if(!['input','data','agent','branch','loop','parallel','approval','result'].includes(n.kind)){
    problem('Unknown node kind.');continue;
   }
   if(own(n,'name')&&typeof n.name!=='string')problem('Expected a display name.');
   if(own(n,'bp')&&typeof n.bp!=='boolean')problem('Breakpoint must be on or off.');
   for(const k of ['bpRound','checkRound'])if(own(n,k)&&(!Number.isSafeInteger(n[k])||n[k]<0))problem('Round filters must be nonnegative integers.');
   const inputs=keys(n.inputs);
   if(own(n,'inputs')&&!dict(n.inputs)||!inputs.every(valid))problem('Each named input must be a valid identifier.');
   if(n.kind==='input'||n.kind==='data'){
    if(inputs.length)problem('Data and Input nodes cannot read other nodes.');
    if(!dict(n.values)||!keys(n.values).every(valid))problem('Expected named JSON values.');
   }
   if(n.kind==='agent'&&(!valid(n.agent)||!own(p.agents,n.agent)))problem('Select an existing Agent.');
   if(n.kind==='loop'){
    if(!Number.isSafeInteger(n.limit)||n.limit<1)problem('Choose a positive integer Round limit.');
    if(!dict(n.carry))problem('Specify an explicit carry map, or {} to keep all inputs.');
    for(const k of keys(n.carry)){
     if(!inputs.includes(k)||!outputs(p,g,n).includes(n.carry[k]))problem('Invalid carry '+k+' from '+String(n.carry[k])+'.');
    }
    expr(n.test,outputs(p,g,n),'Stop condition',g,n);
   }
   if(n.kind==='parallel'){
    if(!same(keys(n.arms),['left','right']))problem('Parallel requires two arms named left and right.');
    else if(!same(params(p,n),keys(pick(get(p.graphs,n.arms.right),'input')?.values)))problem('Both parallel arms need the same input ports.');
   }
   if(['agent','loop','parallel'].includes(n.kind)){
    const required=params(p,n);
    if(!same(required,inputs))problem('Map exactly these input ports: '+(required.join(', ')||'(none)')+'.');
    const subs=n.kind==='parallel'?[n.arms?.left,n.arms?.right]:n.kind==='loop'||agentOf(p,n)?.graph?[childId(p,n)]:[];
    for(const id of subs){
     if(!valid(id)||!own(p.graphs,id))problem('Select an existing child workflow.');
     else calls.push({n,id});
    }
   }
   if(own(n,'retries')&&(!Number.isSafeInteger(n.retries)||n.retries<0||n.retries>0&&(n.kind!=='agent'||!agentOf(p,n)?.skill)))problem('Retries require a Single Agent and a nonnegative integer.');
   if(n.kind==='branch')expr(n.test,inputs,'Decision',g,n);
   if(n.kind==='result'&&!same(inputs,keys(ends[0].inputs)))problem('Every Result in this graph must expose the same output names.');
   if(own(n,'check')&&n.check!=='')expr(n.check,outputs(p,g,n),'Assertion',g,n);
   if(own(n,'routes')&&!dict(n.routes)||!same(outcomes(n),keys(n.routes)))problem('Expected control routes: '+(outcomes(n).join(', ')||'(none)')+'.');
   for(const k of outcomes(n)){
    const dst=get(n.routes,k);
    if(!prev.has(dst)||ids.get(dst).kind==='input')problem('Connect '+k+' to a valid execution node.');
    else prev.get(dst).add(n.id);
   }
  }
  // A source must dominate its reader, not merely be reachable by one selected arm.
  const {remaining,reachable,dominates}=controlIndex(prev,entries[0]?.id);
  if(remaining.size)bad(ids.get(remaining.keys().next().value),'Control cycle. Use a Loop with explicit carry.');
  for(const n of steps){
   if(!reachable(n.id)&&!remaining.has(n.id))bad(n,'Unreachable node. Connect a control route from the entry path.');
   for(const key of keys(n.inputs)){
    const ref=n.inputs[key],pair=typeof ref==='string'?ref.split('.'):[];
    const [id,k]=pair,producer=ids.get(id);
    if(pair.length!==2||!producer||!outputs(p,g,producer).includes(k))bad(n,'Choose a valid data source for '+key+'.');
    else if(producer.kind!=='data'&&!dominates(id,n.id))bad(n,'Source '+ref+' is unavailable on at least one path to '+key+'.');
   }
  }
 }
 // The definition graph can be shared by siblings. Only a return to an ancestor is a cycle.
 const open=new Set(),finished=new Set();
 function walk(id){
  if(finished.has(id))return;
  open.add(id);
  for(const {id:next,n} of refs.get(id)){
   if(open.has(next))issue('Workflow call cycle through '+next+'. Use a bounded Loop.',p.graphs[id],n);
   else walk(next);
  }
  open.delete(id);finished.add(id);
 }
 for(const id of refs.keys())walk(id);
 return out;
}
function issues(project){
 try{return validate(project)}
 catch(e){return [{graph:'',node:'',message:e.message||'Invalid project data.'}]}
}

// Live stacks are intentionally separate from the JSON project and the read-only trace.
const live=new WeakMap();
const freeze=x=>{
 if(x&&typeof x==='object'&&!Object.isFrozen(x)){
  Object.freeze(x);for(const value of Object.values(x))freeze(value);
 }
 return x;
};
const map=(o,fn)=>Object.fromEntries(Object.entries(o).map(([k,v])=>[k,fn(v,k)]));
const portRef=(event,port)=>({seq:event.seq,port});
const refs=e=>map(e.outputs,(_,k)=>portRef(e,k));
const boundValue=(run,b)=>live.get(run).log[b.seq-1].outputs[b.port];
const top=run=>live.get(run).at(-1);
function frame(graph,path,rounds,args){
 const constants=graph.nodes.filter(n=>n.kind==='data');
 return {g:graph,path,rounds,args,constants,node:constants.shift()||pick(graph,'input'),values:new Map(),
  attempt:1,entered:false,call:null,after:null};
}
function locate(run){
 const f=top(run),n=f.node;
 let bindings={},inputs={};
 if(n.kind==='input'||n.kind==='data'){
  if(n.kind==='input'&&f.args!=null)bindings=f.args;
  else inputs=n.values;
 }else bindings=map(n.inputs||{},value=>{
  const [id,k]=value.split('.');
  return portRef(f.values.get(id),k);
 });
 if(n.kind!=='data'&&(n.kind!=='input'||f.args!=null))inputs=map(bindings,b=>boundValue(run,b));
 return freeze({graph:f.g.id,node:n.id,path:f.path,depth:live.get(run).length-1,rounds:f.rounds,
  attempt:f.attempt,inputs,bindings,sources:map(bindings,b=>b.seq),resuming:!!f.call});
}
function start(project){
 const problems=issues(project);
 if(problems.length)throw Error(problems[0].message);
 const pinned=freeze(structuredClone(project));
 const run={status:'ready',reason:'Ready',quality:'pending',current:null,result:null};
 const stack=[frame(pinned.graphs[pinned.root],pinned.root,[],null)];
 stack.log=[];stack.request=null;
 let snapshot;
 Object.defineProperties(run,{
  project:{value:pinned,enumerable:true},
  request:{enumerable:true,get(){return stack.request}},
  events:{enumerable:true,get(){
   if(snapshot?.length!==stack.log.length)snapshot=Object.freeze(stack.log.slice());
   return snapshot;
  }}
 });
 live.set(run,stack);
 run.current=locate(run);
 return run;
}
function log(run,phase,extra={}){
 const history=live.get(run).log;
 const e=freeze({...run.current,seq:history.length+1,phase,outputs:{},route:'',origins:{},check:null,message:'',...extra});
 history.push(e);
 return e;
}
function pause(run,reason){run.status='paused';run.reason=reason}
function fail(run,message,extra={}){
 live.get(run).request=null;
 log(run,'error',{message,...extra});
 run.status='failed';run.quality='failed';run.reason=message;
}
function boolean(test,record,kind){
 const r=globalThis.Expr.run(test,record);
 if(typeof r!=='boolean')throw Error(kind+' must produce a Boolean.');
 return r;
}
function matchRound(filter,current){
 return !filter||filter===current.rounds.at(-1);
}
// Commit the result exactly once. A failed assertion holds the committed state until resume.
function commit(run,outputs,route='',origins={},phase='done',details={}){
 const f=top(run),n=f.node;
 let check=null,message=details.message||'';
 if(n.check&&matchRound(n.checkRound,run.current)){
  try{
   check=boolean(n.check,outputs,'Assertion');
   if(!check)message='Assertion failed · '+n.check;
  }catch(e){check=false;message='Assertion error · '+e.message}
 }
 const e=log(run,phase,{...details,outputs,origins,route,check,message});
 f.values.set(n.id,e);f.after=e;
 if(check===false){
  run.quality='failed';
  pause(run,message);
  return;
 }
 advance(run);
}
function advance(run){
 const f=top(run),n=f.node,e=f.after;
 f.after=null;
 if(n.kind==='result'){
  live.get(run).pop();
  if(!top(run)){
   run.status='completed';run.reason=run.quality==='failed'?'Completed with failed assertions':'Completed';
   if(run.quality!=='failed')run.quality='passed';
   run.result=e.outputs;run.current=null;
   return;
  }
  top(run).call.receipt=e;
 }else{
  f.node=n.kind==='data'?(f.constants.shift()||pick(f.g,'input')):f.g.nodes.find(a=>a.id===n.routes[e.route]);
  f.entered=false;f.attempt=1;f.call=null;
 }
 run.current=locate(run);
}
function open(run){
 const f=top(run),n=f.node,c=f.call;
 const loop=n.kind==='loop',parallel=n.kind==='parallel';
 const id=parallel?n.arms[c.arm]:childId(run.project,n);
 const path=f.path+'/'+n.id+(loop?'['+c.round+']':parallel?'['+c.arm+']':'')+':'+id;
 const rounds=loop?[...f.rounds,c.round]:f.rounds;
 log(run,'enter',{pathTo:path,childGraph:id,arm:c.arm||'',round:c.round||0,bindings:c.args,sources:map(c.args,b=>b.seq),
  inputs:map(c.args,b=>boundValue(run,b)),message:loop?'Round '+c.round+' of '+n.limit:parallel?'Enter '+c.arm+' arm':'Enter workflow'});
 live.get(run).push(frame(run.project.graphs[id],path,rounds,c.args));
 run.current=locate(run);
}
function receive(run){
 const f=top(run),n=f.node,c=f.call,e=c.receipt;
 if(n.kind==='parallel'){
  if(c.arm==='left'){
   c.left=e;c.arm='right';c.receipt=null;open(run);
  }else{
   const armEvents={left:c.left,right:e};
   commit(run,map(armEvents,r=>r.outputs),'next',{},'return',{
    arms:map(armEvents,r=>r.seq),armBindings:map(armEvents,r=>refs(r)),message:'Both arms joined'
   });
  }
  return;
 }
 if(n.kind==='loop'){
  const detail={round:c.round,childSeq:e.seq,childBindings:refs(e)};
  let stop;
  try{stop=boolean(n.test,e.outputs,'Loop stop condition')}
  catch(err){fail(run,err.message,detail);return}
  if(!stop){
   if(c.round>=n.limit){fail(run,'Loop limit reached at Round '+c.round+' without meeting the stop condition.',detail);return}
   const next={...c.args};
   for(const [k,o] of Object.entries(n.carry))next[k]=portRef(e,o);
   log(run,'repeat',{...detail,route:'repeat',nextBindings:next,message:'Repeat after Round '+c.round});
   c.args=next;c.round++;c.receipt=null;
   open(run);return;
  }
 }
 commit(run,e.outputs,'next',refs(e),'return',{childSeq:e.seq,round:c.round||0,message:n.kind==='loop'?'Stopped after Round '+c.round:'Workflow returned'});
}
// Handoffs are local envelopes. Only the host can elect to send one elsewhere.
let serial=0;
function requestId(){
 const nonce=globalThis.crypto?.randomUUID?.()||Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
 return 'req-'+(++serial).toString(36)+'-'+nonce;
}
function requestHandoff(run,a,s){
 const request=freeze({id:requestId(),agent:a.id,skill:s.id,role:a.role||'',instructions:s.instructions,
  inputs:run.current.inputs,outputs:keys(s.outputs)});
 live.get(run).request=request;
 run.status='waiting';run.reason='Awaiting handoff · '+(a.name||a.id);
 log(run,'waiting',{agent:a.id,skill:s.id,requestId:request.id,message:run.reason});
}
// Reject invalid host responses before changing the pending request, status or trace.
function verifyReply(request,value){
 const seen=new Set();
 function json(x){
  if(x===null||typeof x==='boolean'||Number.isFinite(x))return;
  if(typeof x==='string'&&!/[\uD800-\uDFFF]/u.test(x))return;
  if(typeof x!=='object'||seen.has(x))throw Error('Expected a finite JSON value without cycles.');
  const array=Array.isArray(x),proto=Object.getPrototypeOf(x);
  if(!array&&proto!==null&&Object.getPrototypeOf(proto)!==null)throw Error('Expected a JSON record.');
  const names=Reflect.ownKeys(x);
  if(array&&names.length!==x.length+1)throw Error('Expected a dense JSON array.');
  seen.add(x);
  for(const k of names){
   if(array&&k==='length')continue;
   const d=Object.getOwnPropertyDescriptor(x,k);
   if(typeof k!=='string'||/[\uD800-\uDFFF]/u.test(k)||!d.enumerable||!own(d,'value')||
      array&&(!Number.isInteger(+k)||+k<0||+k>=x.length||String(+k)!==k))throw Error('Expected JSON data properties.');
   json(d.value);
  }
  seen.delete(x);
 }
 if(!dict(value))throw Error('A handoff requires an object containing id and outputs or error.');
 json(value);
 if(!own(value,'id')||value.id!==request.id)throw Error('The response ID does not match the pending handoff.');
 if(same(keys(value),['id','error'])){
  if(typeof value.error!=='string'||!value.error.trim())throw Error('Supply a nonempty error message.');
  return {id:value.id,error:value.error};
 }
 if(!same(keys(value),['id','outputs'])||!dict(value.outputs)||!same(keys(value.outputs),request.outputs))
  throw Error('Return exactly these output ports: '+request.outputs.join(', ')+'.');
 const copied=structuredClone(value.outputs);
 return {id:value.id,outputs:Object.fromEntries(request.outputs.map(k=>[k,copied[k]]))};
}
function tick(run,approved){
 const f=top(run),n=f.node,current=run.current;
 if(f.call){receive(run);return}
 if(!f.entered){
  f.entered=true;
  if(n.bp&&matchRound(n.bpRound,current)){
   const message='Breakpoint before '+(n.name||n.id);
   log(run,'before',{message});pause(run,message);return;
  }
 }
 const args=current.inputs;
 switch(n.kind){
 case 'data':case 'input':commit(run,args,n.kind==='data'?'':'next',current.bindings);return;
 case 'result':commit(run,args,'',current.bindings);return;
 case 'approval':
  if(typeof approved!=='boolean'){
   run.reason='Awaiting approval · '+(n.name||n.id);
   log(run,'waiting',{message:run.reason});run.status='waiting';
  }else commit(run,{approved},approved?'yes':'no');
  return;
 case 'branch':{
  const decision=boolean(n.test,args,'Branch condition');
  commit(run,{decision},decision?'yes':'no',{},'done',{message:n.test+' → '+decision});return;
 }
 case 'agent':{
  const a=agentOf(run.project,n);
  if(a.skill){
   const s=run.project.skills[a.skill];
   if(s.mode==='handoff'){
    if(!run.request){requestHandoff(run,a,s);return}
    const details={requestId:approved.id,agent:a.id,skill:s.id};
    live.get(run).request=null;
    if(own(approved,'error')){
     if(f.attempt>(n.retries||0)){fail(run,approved.error,details);return}
     log(run,'retry',{...details,message:approved.error});
     f.attempt++;run.current=locate(run);
     requestHandoff(run,a,s);return;
    }
    commit(run,approved.outputs,'next',{},'done',details);return;
   }
   let results;
   try{
    results=map(s.outputs,(expression,k)=>{
     try{return globalThis.Expr.run(expression,args)}
     catch(e){throw Error(k+' · '+e.message)}
    });
   }catch(e){
    if(f.attempt<=(n.retries||0)){
     log(run,'retry',{message:e.message});f.attempt++;run.current=locate(run);return;
    }
    throw e;
   }
   commit(run,results,'next',{},'done',{agent:a.id,skill:s.id});return;
  }
  break;
 }
 }
 f.call={args:current.bindings,round:n.kind==='loop'?1:0,arm:n.kind==='parallel'?'left':'',receipt:null};
 open(run);
}
// Run to the next trap or until the requested frame boundary is reached.
function move(run,mode='run',approved){
 if(!live.has(run))throw Error('This is a recorded run. Start a new live run to execute.');
 if(!['run','into','over','out'].includes(mode))throw Error('Unknown step command.');
 if(run.request){
  if(approved===undefined)return run;
  approved=verifyReply(run.request,approved);
 }else{
  if(approved!=null&&typeof approved!=='boolean')throw Error('There is no pending handoff for this response.');
  if(run.status==='completed'||run.status==='failed')return run;
  if(run.status==='waiting'?(typeof approved!=='boolean'):(approved!=null))return run;
 }
 const depth=run.current.depth;
 run.status='running';run.reason='';
 if(top(run).after)advance(run);
 while(run.status==='running'){
  if(live.get(run).log.length>=20000){fail(run,'The local trace limit of 20,000 events was reached.');break}
  try{tick(run,approved)}
  catch(e){fail(run,e.message||'Operation failed.')}
  approved=undefined;
  if(run.status!=='running')break;
  const next=run.current;
  const over=mode==='over'&&(next.depth<depth||next.depth===depth&&!next.resuming&&next.attempt===1);
  const out=mode==='out'&&next.depth<depth;
  if(mode==='into'||over||out){
   // A step landing on a breakpoint is one stop. Resume must not trigger it again.
   const f=top(run);
   if(!f.entered&&f.node.bp&&matchRound(f.node.bpRound,next))tick(run);
   else pause(run,'Stepped '+mode+' · '+next.node);
  }
 }
 return run;
}
const api=Object.freeze({issues,params,outputs,start,move});
globalThis.Flow=api;
if(typeof module!=='undefined'&&module.exports)module.exports=api;
})();
