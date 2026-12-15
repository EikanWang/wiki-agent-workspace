/* The editor, debugger and regression runner share this local fixture executor. */
const AgentFlow = (() => {
'use strict';
const copy = x => structuredClone(x);
const ops = {
  pass:['Forward data','Local · no tools'], merge:['Combine inputs','Local · no tools'],
  plan:['Rank bottlenecks v1','Read profile'], tile:['Rank bottlenecks v2','Read profile'],
  build:['Apply optimization','Mock compiler'], profile:['Measure latency','Mock profiler'],
  validate:['Validate gain','Read measurements'], research:['Find sources','Fixture Wiki · read'],
  verify:['Check sources','Fixture Wiki · read'], write:['Draft with citations','Approved evidence only'],
  review:['Review claims','Fixture Wiki · read']
};
const plans=['Layout','Vectorize','Fuse ops','Cache data','Align loads','Reduce spills','Sync'];
const samples=[120,110,100,90,80,76,69];
const labels={data:'Data',agent:'Agent',decision:'Decision',branch:'Branch',loop:'Loop',end:'Result',approval:'Human approval',fork:'Parallel',join:'Join'};
const routes=n=>n.k==='fork'?['left','right']:n.k==='approval'?['approved','rejected']:n.k==='loop'?['repeat','exit']:n.k==='branch'?['yes','no']:n.k==='end'?[]:['next'];
// JSON fields belong to records. Arrays expose their element indices only.
// In particular a string index would return a UTF-16 code unit, not a field.
const get=(v,path='')=>path===''?v:String(path).split('.').reduce((x,k)=>
 x!==null&&typeof x==='object'&&(!Array.isArray(x)||k!=='length')&&Object.hasOwn(x,k)?x[k]:undefined,v);
const parse=v=>{if(typeof v!=='string')return v;try{return JSON.parse(v)}catch{return v}};
const ref=(id,key='result')=>id+'.'+key;
const kind=x=>Array.isArray(x)?'array':x===null?'null':typeof x;
function equal(a,b){
 if(a===b)return true;
 if(!a||!b||typeof a!=='object'||kind(a)!==kind(b))return false;
 const keys=Object.keys(a);
 return keys.length===Object.keys(b).length&&keys.every(k=>Object.hasOwn(b,k)&&equal(a[k],b[k]));
}
const comparable=(v,op,t)=>op==='exists'||(v!=null&&(
 op==='contains'?typeof v==='string'&&typeof t==='string':
 ['=','≠'].includes(op)?kind(v)===kind(t):Number.isFinite(v)&&Number.isFinite(t)));
// In Unicode mode a valid surrogate pair is one code point outside this range.
const malformedUnicode=s=>typeof s==='string'&&/[\uD800-\uDFFF]/u.test(s);
function dataValue(value){
 if(typeof value!=='string')throw Error('Expected JSON text');
 const parsed=JSON.parse(value,(key,v)=>{
  if(malformedUnicode(key)||malformedUnicode(v))throw Error('Malformed Unicode');
  if(typeof v==='number'&&!Number.isFinite(v))throw Error('Non-finite number');
  return v;
 });
 // The syntax is valid. Scan entire strings (including escaped characters)
 // before accepting the native parser's last-key-wins result.
 const keys=[];
 let last='';
 for(const token of value.matchAll(/"(?:\\.|[^"\\])*"|[{}[\]:]/g)){
  const t=token[0];
  if(t==='{'||t==='['){
   if(keys.length>=128)throw Error('JSON nesting limit exceeded');
   keys.push(new Set());
  }else if(t==='}'||t===']')keys.pop();
  else if(t===':'){
   const set=keys.at(-1),k=JSON.parse(last);
   if(set.has(k))throw Error('Duplicate JSON key');
   set.add(k);
  }else last=t;
 }
 return parsed;
}
// An unquoted label is valid. A parsed JSON operand must obey the same
// duplicate-key, numeric and depth checks as a Data node.
function operandError(v){
 if(malformedUnicode(v))return 'Malformed Unicode';
 if(typeof v==='number'&&!Number.isFinite(v))return 'Non-finite number';
 if(typeof v==='string')try{dataValue(v)}catch(err){if(!(err instanceof SyntaxError))return err.message}
 return '';
}
function compare(v,op,t){
 if(op==='exists')return v!=null&&v!==''&&(!Array.isArray(v)||v.length>0);
 if(!comparable(v,op,t))return false;
 if(op==='=')return equal(v,t);
 if(op==='≠')return !equal(v,t);
 if(op==='contains')return typeof v==='string'&&v.includes(String(t));
 return Number.isFinite(v)&&Number.isFinite(t)&&({'≥':v>=t,'≤':v<=t,'>':v>t,'<':v<t})[op]===true;
}
function node(id,k,name,x,y,src='',p={}){
 return {id,k,name,x:34+x*302,y:27+y*163,inputs:k==='data'?[]:[{key:'data',ref:src?ref(src):''}],
   out:[{key:'result',field:''}],next:'',op:'pass',model:'Local fixture',role:name,
   value:'{}',field:'',cmp:'=',target:'true',yes:'',no:'',exit:'',repeat:'',limit:7,feedback:'',min:3,delta:0,...p};
}
function bp(id,node,phase='before',path='',cmp='=',value=''){return {id,node,phase,path,cmp,value,on:true}}
function check(id,node,path,cmp='exists',value='',r=0,unit='',severity='Required'){
 return {id,node,path,cmp,value,r,unit,severity,on:true,version:1,accepted:false}
}
function kernel(){
 const nodes=[
 node('input','data','Baseline',0,0,'',{value:'{\n  "latency": 130\n}',next:'analyst'}),
 node('analyst','agent','Analyst',1,0,'input',{op:'plan',next:'engineer'}),
 node('engineer','agent','Engineer',2,0,'analyst',{op:'build',next:'profiler'}),
 node('profiler','agent','Profiler',2,1,'engineer',{op:'profile',next:'validator'}),
 node('validator','agent','Validator',1,1,'profiler',{op:'validate',next:'decision'}),
 node('decision','decision','Target met?',0,1,'validator',{field:'latency',cmp:'≤',target:'70',next:'branch'}),
 node('branch','branch','Route result',0,2,'decision',{yes:'end',no:'loop'}),
 node('loop','loop','Optimize again',1,2,'validator',{repeat:'analyst',exit:'end',feedback:'input',limit:7}),
 node('end','end','Final result',2,2,'validator')];
 return {name:'Kernel optimization',nodes,start:'input',breaks:[bp('b1','validator','before','round','=','6')],
 checks:[check('c1','validator','latency','≤','70',6,'µs'),check('c2','validator','evidence'),{...check('c3','validator','gain','≥','3',0,'%'),accepted:true}]};
}
function wiki(){
 const nodes=[
 node('query','data','Wiki question',0,0,'',{value:'{\n  "question": "Which build passed CI?"\n}',next:'find'}),
 node('find','agent','Researcher',1,0,'query',{op:'research',next:'proof'}),
 node('proof','agent','Evidence reviewer',2,0,'find',{op:'verify',next:'gate'}),
 node('gate','branch','Trusted source?',2,1,'proof',{field:'verified',yes:'writer',no:'retry'}),
 node('writer','agent','Writer',1,1,'proof',{op:'write',next:'audit'}),
 node('audit','agent','Claim reviewer',0,1,'writer',{op:'review',next:'approve'}),
 node('approve','branch','Supported?',0,2,'audit',{field:'supported',yes:'answer',no:'retry'}),
 node('retry','loop','Research again',1,2,'proof',{repeat:'find',exit:'answer',feedback:'query',limit:4}),
 node('answer','end','Evidence report',2,2,'audit',{inputs:[{key:'data',ref:'proof.result'},{key:'review',ref:'audit.result',optional:true}]})];
 return {name:'Wiki review · single build fixture',nodes,start:'query',breaks:[bp('b2','writer')],checks:[{...check('c4','proof','evidence'),accepted:true},check('c5','audit','supported','=','true')]};
}
function blank(){
 return {name:'New workflow',nodes:[node('source','data','Input',0,0,'',{value:'{"message": "Hello"}',next:'finish'}),node('finish','end','Result',2,0,'source')],start:'source',breaks:[],checks:[]};
}
function wrap(n,id='wf'+Math.random().toString(36).slice(2)){
 if(n.k!=='agent'||n.child)throw Error('Select a Single Agent');
 if(!keyOK(id))throw Error('Invalid Workflow Agent identity');
 const source=node('in','data','Call inputs',0,0,'',{external:true,out:n.inputs.map(i=>({key:i.key,field:i.key,...(i.optional?{optional:true}:{})}))});
 const work={...copy(n),id:'work',x:336,y:27,next:'out',inputs:n.inputs.map(i=>({...i,ref:'in.'+i.key}))};
 const end=node('out','end','Return',2,0,'work',{inputs:[{key:'data',ref:'work.@'}]});
 const child={id,name:n.name,nodes:[source,work,end],start:'work',breaks:[],checks:[]};
 const boundary={id:n.id,name:n.name,k:n.k,x:n.x,y:n.y,inputs:copy(n.inputs),out:copy(n.out),next:n.next,child};
 for(const key of Object.keys(n))delete n[key];
 Object.assign(n,boundary);
 return child;
}
function approve(s,yes,request=s.pending?.request){
 if(s.status!=='paused'||!s.pending||typeof yes!=='boolean')throw Error('No pending approval');
 const f=s.stack.at(-1);
 if(request!==s.pending.request||f.id!==s.pending.id||f.site!==s.pending.site||f.invocation!==s.pending.invocation||f.round!==s.pending.iteration)throw Error('Stale approval');
 f.answer=yes;f.approval=request;s.pending=null;
}
// The prototype encodes "stop on rejection" as equal destinations.
// Editing just the approval path must retain that decision.
function assignRoute(n,key,to){
 if(n.k==='approval'&&key==='approved'&&n.rejected===n.approved)n.rejected=to;
 n[key]=to;
}
function parallel(g,after,prefix,route='next'){
 const a=find(g,after);
 if(!a||a.external||a.k==='fork'||!routes(a).includes(route)||!find(g,a[route])||g.nodes.some(t=>t.k==='fork'&&[t.left,t.right].includes(after)))throw Error('Select a valid route outside an existing parallel pair');
 const source=route==='repeat'?find(g,a.feedback):a;
 if(!source?.out[0])throw Error('Bind a source before creating a parallel pair');
 const dest=a[route],from=ref(source.id,source.out[0].key),id=k=>prefix+k;
 if(typeof prefix!=='string'||['F','L','R','J'].some(k=>!keyOK(id(k))||find(g,id(k))))throw Error('Invalid or duplicate parallel IDs');
 let y=Math.max(...g.nodes.map(n=>n.y))+155;
 const make=(k,kind,label,x,dy,src,params)=>node(id(k),kind,label,0,0,src,{x,y:y+dy,...params});
 const fork=make('F','fork','Parallel',34,80,'',{left:id('L'),right:id('R'),join:id('J'),inputs:[{key:'data',ref:from}]});
 const left=make('L','agent','Left arm',336,0,fork.id,{next:id('J')});
 const right=make('R','agent','Right arm',336,163,fork.id,{next:id('J')});
 const join=make('J','join','Join both',638,80,'',{next:dest,inputs:[{key:'left',ref:ref(left.id)},{key:'right',ref:ref(right.id)}]});
 assignRoute(a,route,fork.id);g.nodes.push(fork,left,right,join);
 return fork;
}
const find=(g,id)=>g.nodes.find(n=>n.id===id);
const keyOK=k=>typeof k==='string'&&/^[a-zA-Z][a-zA-Z_0-9-]{0,39}$/.test(k)&&!['constructor','prototype'].includes(k);
const comparisons=['=','≠','≥','≤','>','<','contains','exists'];
function validate(g,depth=1,path=[]){
 if(g?.id&&path.includes(g.id))return 'Dependency cycle · '+[...path,g.id].join(' / ');
 if(g?.id)path=[...path,g.id];
 if(!g||typeof g.name!=='string'||depth>8||!Array.isArray(g.nodes)||!Array.isArray(g.breaks)||!Array.isArray(g.checks)||g.nodes.length>100)return 'Invalid workflow or nesting limit';
 if(!g.name.trim()||g.id!=null&&!keyOK(g.id))return 'Invalid workflow identity';
 if(g.nodes.some(n=>!n||typeof n!=='object'||!Array.isArray(n.inputs)||!Array.isArray(n.out)||!n.out.length||n.inputs.some(i=>!i||typeof i.ref!=='string')||n.out.some(o=>!o||typeof o.field!=='string')))return 'Invalid or missing input or output ports';
 const boundaries=g.nodes.filter(n=>n.external);
 if(boundaries.length!==(depth===1?0:1)||boundaries.some(n=>n.k!=='data'||n.id===g.start||n.next||n.out.some(o=>o.key!==o.field)))return 'Invalid Call inputs boundary';
 if(g.nodes.filter(n=>n.k==='loop').length>1)return 'Use one Loop per workflow. Place another Loop inside a Workflow Agent.';
 const ids=new Set(),refs=new Set();
 for(const n of g.nodes){
  if(!keyOK(n.id)||ids.has(n.id)||typeof n.k!=='string'||!Object.hasOwn(labels,n.k)||!Number.isFinite(n.x)||!Number.isFinite(n.y)||!Array.isArray(n.out)||!Array.isArray(n.inputs))return 'Invalid node or duplicate ID';
  ids.add(n.id);
  if(typeof n.name!=='string'||!n.name.trim())return 'Name each node';
  if(n.external!=null&&typeof n.external!=='boolean')return n.name+' · external must be Boolean';
  if(n.k==='data'&&n.inputs.length)return n.name+' · Data inputs come from values or call arguments';
  if(n.k==='branch'&&typeof n.field!=='string')return n.name+' · invalid Branch field';
  if(n.pin&&(!keyOK(n.pin.id)||!Number.isSafeInteger(n.pin.revision)||n.pin.revision<1||n.child&&n.pin.id!==n.child.id))return n.name+' · invalid version pin';
  if(n.k==='decision'&&(!comparisons.includes(n.cmp)||typeof n.field!=='string'||(n.cmp!=='exists'&&n.target==null)))return n.name+' · invalid condition';
  if(n.k==='agent'&&!n.child&&n.op==='validate'&&(!Number.isFinite(n.min)||n.min<0||n.min>100))return n.name+' · use a gain threshold between 0 and 100';
  if(n.k==='agent'&&!n.child&&n.op==='profile'&&!Number.isFinite(n.delta))return n.name+' · use a numeric sample adjustment';
  if(n.k==='data'&&!n.external){if(typeof n.value!=='string')return n.name+' · enter a JSON string';try{dataValue(n.value)}catch(err){return n.name+' · enter valid JSON with finite numbers and distinct keys or a quoted string ('+err.message+')'}}
  if(n.k==='agent'&&!n.child&&(typeof n.op!=='string'||!Object.hasOwn(ops,n.op)))return n.name+' · select a local Skill';
  if(n.k==='decision'&&n.cmp!=='exists'){
   const error=operandError(n.target);if(error)return n.name+' · '+error;
  }
  if(n.k==='decision'&&['≥','≤','<','>'].includes(n.cmp)&&!Number.isFinite(parse(n.target)))return n.name+' · enter a numeric threshold';
  if(n.child){
   if(n.k!=='agent'||!keyOK(n.child.id))return n.name+' · invalid Workflow Agent identity';
   let e=validate(n.child,depth+1,path);if(e)return n.name+' / '+e;
   const ports=n.child.nodes.find(x=>x.external)?.out;
   if(!ports||!equal(ports.map(p=>[p.key,!!p.optional]),n.inputs.map(i=>[i.key,!!i.optional])))return n.name+' · check input bindings and repair child input names or optionality';
  }
  if(n.k==='agent'&&!n.child&&[n.retries??0,n.failures??0].some(t=>!Number.isInteger(t)||t<0||t>5))return n.name+' · choose 0–5 retries or fixture failures';
  if(n.k==='fork'){
    const j=find(g,n.join),l=find(g,n.left),r=find(g,n.right);
    if(j?.k!=='join'||l?.k!=='agent'||r?.k!=='agent'||l===r||l.next!==j.id||r.next!==j.id||
       j.inputs.length!==2||j.inputs.some((a,i)=>a.optional||!a.ref.startsWith((i?r:l).id+'.'))||
       [l,r].some(a=>a.inputs.some(t=>t.ref.startsWith(l.id+'.')||t.ref.startsWith(r.id+'.'))))
      return n.name+' · use two independent Agent arms with a matching Join';
  }
  if(n.k==='join'&&g.nodes.filter(a=>a.k==='fork'&&a.join===n.id).length!==1)return n.name+' · missing parallel pair';
  for(const o of n.out){
   if(Object.hasOwn(o,'optional')&&typeof o.optional!=='boolean')return n.name+' · optional must be Boolean';
   let k=ref(n.id,o.key);
   if(!keyOK(o.key)||refs.has(k))return n.name+' · use distinct output names';
   refs.add(k);
  }
  if(n.k==='loop'&&(!Number.isInteger(n.limit)||n.limit<1||n.limit>50||find(g,n.feedback)?.k!=='data'))return n.name+' · bind a feedback Data node and set 1–50 rounds';
  for(let k of routes(n))if(!(n.k==='data'&&!n[k])&&!find(g,n[k]))return n.name+' · choose a destination for '+k;
 }
 if(!find(g,g.start))return 'Choose an entry node';
 if(find(g,g.start).k==='join'||g.nodes.some(t=>t.k==='fork'&&[t.left,t.right].includes(g.start)))return 'Start before the parallel region';
 for(const n of g.nodes){
  const keys=new Set();
  for(const a of n.inputs){
   if(Object.hasOwn(a,'optional')&&typeof a.optional!=='boolean')return n.name+' · optional must be Boolean';
   if(!keyOK(a.key)||keys.has(a.key)||(!(a.optional&&a.ref==='')&&!refs.has(a.ref)&&!(n.k==='end'&&a.ref.endsWith('.@')&&find(g,a.ref.slice(0,-2))?.k==='agent'))||a.ref.startsWith(n.id+'.'))return n.name+' · check input '+a.key;
   keys.add(a.key);
  }
  if(!n.inputs.length&&n.k!=='data')return n.name+' · bind an input';
 }
 const seen=new Set(),active=new Set(),ordered=[];
 function walk(id){
  if(!find(g,id))return 'Missing route destination';
  if(active.has(id))return 'Use a Loop for feedback at '+find(g,id).name;
  if(seen.has(id))return;
  seen.add(id);active.add(id);const n=find(g,id);
  for(let k of routes(n))if(k!=='repeat'&&!(n.external&&!n[k])){let e=walk(n[k]);if(e)return e}
  active.delete(id);ordered.push(n);
 }
 let err=walk(g.start);if(err)return err;
 for(const id of seen){const n=find(g,id);if(n.k==='loop'){
  err=walk(n.repeat);if(err)return err;
  const body=new Set([n.repeat]);
  for(const at of body){const step=find(g,at);for(const k of routes(step))if(k!=='repeat')body.add(step[k])}
  if(n.id===n.repeat||!body.has(n.id))return n.name+' · Repeat must re-enter the Loop body';
 }}
 for(const a of g.nodes)for(const k of routes(a)){
   const b=find(g,a[k]);if(!b)continue;
   if(b.external)return 'Call inputs is a data boundary, not a control destination';
   if(b.k==='join'&&!g.nodes.some(t=>t.k==='fork'&&t.join===b.id&&[t.left,t.right].includes(a.id)))return 'Enter the Join only through its matched arms';
   if(g.nodes.some(t=>t.k==='fork'&&[t.left,t.right].includes(b.id)&&t.id!==a.id))return 'Enter parallel arms only through their Fork';
 }
 const detached=g.nodes.find(n=>!seen.has(n.id)&&n.k!=='data');
 if(detached)return detached.name+' · connect its control input';
 if(!g.nodes.some(n=>n.k==='end'))return 'Add a Result node';
 // A control edge alone does not supply data. Intersect alternative paths,
 // union the two matched Join arrivals, and start each Round from Data only.
 const constants=new Set(g.nodes.filter(n=>n.k==='data').map(n=>n.id));
 const incoming=new Map(g.nodes.map(n=>[n.id,[]]));
 const possible=new Map(g.nodes.map(n=>[n.id,new Set()]));
 incoming.get(g.start).push(constants);
 for(const n of g.nodes)if(n.k==='loop')incoming.get(n.repeat).push(constants);
 for(const n of ordered.reverse()){
  const paths=incoming.get(n.id);
  const available=n.k==='join'?new Set(paths.flatMap(p=>[...p])):new Set([...paths[0]].filter(id=>paths.every(p=>p.has(id))));
  const any=possible.get(n.id);
  for(const input of n.inputs){
   const source=input.ref.split('.')[0];
   if(available.has(source))continue;
   if(!input.optional)return n.name+' · '+input.ref+' is unavailable on at least one path';
   if(input.ref&&!any.has(source))return n.name+' · '+input.ref+' is unavailable on every path';
  }
  available.add(n.id);
  any.add(n.id);
  for(const k of routes(n))if(k!=='repeat'){
   incoming.get(n[k]).push(available);
   const downstream=possible.get(n[k]);
   for(const source of any)downstream.add(source);
  }
 }
 return validateRules(g);
}
function validateRules(g){
 if(!Array.isArray(g.breaks))return 'Invalid breakpoint list';
 const ids=new Set(g.nodes.map(n=>n.id));
 const ruleIDs=new Set();
 for(const a of [...g.breaks,...g.checks]){
  if(!a||typeof a.on!=='boolean'||ruleIDs.has(a.id))return 'Invalid or duplicate rule';
  ruleIDs.add(a.id);
  if(g.breaks.includes(a)&&(!['before','after'].includes(a.phase)||a.cmp==='unique'))return 'Invalid breakpoint phase or operator';
  if(g.checks.includes(a)&&(!['Required','Warning'].includes(a.severity)||!Number.isInteger(a.version)||a.version<1))return 'Invalid assertion severity or version';
  if(!keyOK(a.id)||!ids.has(a.node)||typeof a.path!=='string')return 'Invalid rule target';
  if(find(g,a.node).external)return 'Call inputs cannot be a rule target';
  if(g.checks.includes(a)&&a.accepted!=null&&typeof a.accepted!=='boolean')return 'Accepted filter must be Boolean';
  if(!a.on)continue;
  if(g.breaks.includes(a)&&a.path&&!/^(?:round|iteration|(?:input|inputs|output)(?:\.[^.]+)*)$/.test(a.path))return 'Invalid breakpoint path';
  if((a.path||a.severity)&&!['exists','unique'].includes(a.cmp)&&a.value===undefined)return 'Choose an expected value';
  if(a.cmp!=='unique'&&!comparisons.includes(a.cmp))return 'Invalid operator';
  if((a.path||a.severity)&&!['exists','unique'].includes(a.cmp)){
   const error=operandError(a.value);if(error)return 'Invalid expected value · '+error;
  }
  if((a.path||a.severity)&&['≥','≤','<','>'].includes(a.cmp)&&!Number.isFinite(parse(a.value)))return 'A numeric comparison needs a numeric threshold';
  if(a.r!=null&&(!Number.isInteger(a.r)||a.r<0||a.r>50))return 'Choose a round from 0 to 50';
  if(a.unit){
   const units={gain:'%',latency:'µs',sample:'µs',candidate:'µs',base:'µs'},key=a.path.split('.').at(-1);
   const expectedUnit=Object.hasOwn(units,key)?units[key]:undefined;
   if(a.unit&&expectedUnit&&a.unit!==expectedUnit)return 'Expected '+expectedUnit+' for '+a.path+' at '+find(g,a.node).name;
  }
  if(a.phase==='before'&&a.path.startsWith('output'))return 'Use After for an output breakpoint';
 }
 return '';
}
// All other definition fields are pinned. Only debugger rules can be
// replaced while paused, including rules in an as-yet unvisited child.
function validateLiveRules(g){
 const error=validateRules(g);
 if(error)throw Error(error);
 for(const node of g.nodes)if(node.child)validateLiveRules(node.child);
}
// Compare the decimal values as supplied. Binary subtraction sends an exact
// 3.00 -> 2.91 result just below the inclusive three percent threshold.
function gainFor(base,candidate,min){
 const decimals=[base,candidate,min].map(n=>{
  const [mantissa,exp='0']=String(n).split('e');
  return [BigInt(mantissa.replace('.','')),Number(exp)-(mantissa.split('.')[1]?.length||0)];
 });
 const common=Math.min(...decimals.map(([,e])=>e));
 const [b,c,t]=decimals.map(([v,e])=>v*10n**BigInt(e-common));
 const numerator=100n*(b-c),scaled=numerator*10n**BigInt(-common),cut=t*b;
 const gain=scaled===cut?min:Number.isFinite(Number(numerator))&&Number.isFinite(Number(b))?
   Number(numerator)/Number(b):100*((base-candidate)/base);
 if(!Number.isFinite(gain))throw Error('Expected numeric gain');
 return {gain,accepted:scaled>=cut};
}
// The example Wiki is local. Only the fixture Researcher can issue an
// observation, only its reviewer can issue evidence, and only that
// evidence authorizes a draft. User-entered data carries no receipts.
const ledgers=new WeakMap();
const questionScopes=new WeakMap();
const questionKey=q=>typeof q==='string'?q.trim().toLowerCase():'';
const fixtureQuestion=q=>questionKey(q)==='which build passed ci?';
// A receipt may cross call boundaries, but never a Round boundary in
// any still-active Loop that owned it at issuance. Do not expire proofs
// held by an unrelated sibling when a nested Loop advances.
function issue(run,value,type){
 const rounds=new Map(run.stack.filter(f=>f.hasLoop).map(f=>[f.invocation,f.round]));
 ledgers.get(run).set(value,{type,rounds});
}
function authorized(run,value,type){
 const proof=ledgers.get(run).get(value);
 return proof?.type===type&&run.stack.every(f=>!proof.rounds.has(f.invocation)||proof.rounds.get(f.invocation)===f.round);
}
function primary(n,inputs){
 const key=n.inputs[0]?.key;
 return Object.hasOwn(inputs,key)?inputs[key]:undefined;
}
// Check bindings before the debugger, retries or a handler can see the payload.
// Each local Wiki handler consumes only receipts from the preceding review stage.
const wikiInputs={verify:['observation','independent source observation'],write:['verified','verified source'],review:['draft','verified draft']};
function checkBindings(run,f,n,inputs){
 const d=primary(n,inputs);
 if(n.k==='approval'&&d===undefined)throw Error(n.name+' · missing primary input for approval');
 if(n.k==='loop'&&d===undefined)throw Error('Loop feedback requires a present input');
 if(d===undefined&&(n.k==='fork'||n.k==='branch'||(n.k==='decision'&&n.cmp!=='exists')))throw Error(n.name+' · missing primary input');
 if(n.k!=='agent'||n.child)return;
 if(d===undefined&&['pass','build','plan','tile','profile','validate'].includes(n.op))throw Error(n.name+' · missing primary input');
 if(n.op==='research'){
  const question=questionKey(d?.question);
  if(!question)throw Error('Missing Wiki question');
  // A repeat at one research site may refine evidence for its original
  // question. A separately invoked child Loop has its own question scope.
  const owner=run.stack.findLast(a=>a.hasLoop)??f;
  const key=[owner.invocation,f.site,n.id].join('/'),scopes=questionScopes.get(run);
  if(scopes.has(key)&&scopes.get(key)!==question)throw Error('Wiki question changed within the same Loop');
  scopes.set(key,question);
 }
 if(!Object.hasOwn(wikiInputs,n.op))return;
 const [type,description]=wikiInputs[n.op];
 if(!authorized(run,d,type))throw Error('Missing '+description);
 for(const value of Object.values(inputs))
  if(!authorized(run,value,type)||questionKey(value.question)!==questionKey(d.question))
   throw Error(n.name+' · additional input requires an authorized '+type+' receipt for this question');
}
function dispatch(n,inputs,f,round,run){
 const d=primary(n,inputs),i=round-1;
 const num=(v,key)=>{if(!Number.isFinite(v))throw Error('Expected numeric '+key);return v};
 switch(n.k){
  case 'fork':return d;
  case 'join':return inputs;
  case 'approval':return d;
  case 'data':return f.values[n.id+'.@'];
  case 'decision':{
    const actual=get(d,n.field);
    if(n.cmp==='exists')return {value:compare(actual,'exists'),...(actual===undefined?{}:{actual})};
    if(actual==null)throw Error('Missing decision field '+n.field);
    if(['≥','≤','<','>'].includes(n.cmp))num(actual,n.field);
    if(!comparable(actual,n.cmp,parse(n.target)))throw Error('Incompatible decision operands at '+n.field);
    return {value:compare(actual,n.cmp,parse(n.target)),actual,expected:parse(n.target)};
  }
  case 'branch':{
    const b=n.field?get(d,n.field):typeof d==='boolean'?d:get(d,'value');
    if(typeof b!=='boolean')throw Error('Branch needs a Boolean field');
    return {route:b?'yes':'no',value:b};
  }
  case 'loop':{const count=f.round;return {route:count<n.limit?'repeat':'exit',round:count,carry:d}}
  case 'end':return n.inputs.length===1&&d!==undefined?d:inputs;
 }
 switch(n.op){
  case 'pass':return d;
  case 'merge':return inputs;
  case 'plan':case 'tile':return {base:num(d?.latency,'latency'),plan:n.op==='tile'&&d.latency===80?'Tile reuse':plans[i]||'Sync'};
  case 'build':return {...d,candidate:d.plan==='Tile reuse'?68:num(samples[plans.indexOf(d.plan)],'plan')};
  case 'profile':return {...d,sample:num(num(d?.candidate,'candidate')+n.delta,'sample'),evidence:'fixture/profile/R'+round};
  case 'validate':{
   const base=num(d?.base,'base'),v=num(d?.sample,'sample');
   if(base<=0||v<=0)throw Error('Latency must be positive');
   const {gain,accepted}=gainFor(base,v,n.min);
   return {...d,gain,accepted,latency:accepted?v:base};
  }
  case 'research':{
   const result=Object.freeze(fixtureQuestion(d.question)?{question:d.question,build:'C7',source:round===1?'draft note':'CI log · R2',evidence:round>1?'fixture/ci/C7':null}:{question:d.question,source:null,evidence:null});
   issue(run,result,'observation');
   return result;
  }
  case 'verify':{
   const ok=fixtureQuestion(d.question)&&d.build==='C7'&&d.source==='CI log · R2'&&d.evidence==='fixture/ci/C7';
   const result=immutable(ok?{...d,verified:true,accepted:true}:{question:d.question,unresolved:[d.question],verified:false,accepted:false});
   if(ok)issue(run,result,'verified');
   return result;
  }
  case 'write':{
   const result=Object.freeze({...d,claim:d.build+' passed CI.',citation:d.evidence});
   issue(run,result,'draft');
   return result;
  }
  case 'review':{
   return Object.freeze({...d,supported:d.citation==='fixture/ci/C7'&&d.claim==='C7 passed CI.'});
  }
 }
 throw Error('Unknown handler');
}
function verdict(a,event,prior=[]){
 if(event.route==='partial'||(event.phase&&event.phase!=='after'))return {...a,status:'skipped'};
 const actual=get(event.output,a.path);
 let status;
 if(a.r&&a.r!==(event.scopeRound??event.round)||a.accepted&&event.output?.accepted!==true)status='skipped';
 else if(actual==null||a.cmp==='exists'&&!compare(actual,'exists'))status='unknown';
 else if(a.cmp==='unique'&&(event.output?.base==null||typeof event.output?.accepted!=='boolean'))status='unknown';
 else if(a.cmp==='unique')status=prior.some(e=>e.site===event.site&&e.invocation===event.invocation&&e.node===event.node&&e.output?.accepted===false&&equal(e.output?.base,event.output?.base)&&equal(get(e.output,a.path),actual))?'fail':'pass';
 else if(a.cmp!=='exists'&&operandError(a.value))status='unknown';
 else if(!comparable(actual,a.cmp,parse(a.value)))status='unknown';
 else status=compare(actual,a.cmp,parse(a.value))?'pass':'fail';
 return {...a,actual,status};
}
// Published inputs and outputs are immutable, even when two arms read
// the same version. Freeze nested JSON only on its first publication.
function immutable(value){
 if(value!==null&&typeof value==='object'&&!Object.isFrozen(value)){
  Object.freeze(value);
  for(const v of Object.values(value))immutable(v);
 }
 return value;
}
function setValue(f,n,v){
 immutable(v);
 const ports={[n.id+'.@']:v};
 for(const o of n.out)ports[ref(n.id,o.key)]=get(v,o.field);
 Object.assign(f.values,ports);
}
function frame(g,site='',args={},invocation=1){
 const f={g,site,round:1,id:g.start,values:{},args,invocation,hasLoop:g.nodes.some(n=>n.k==='loop'),limited:false};
 for(const n of g.nodes)if(n.k==='data')setValue(f,n,n.external?args:JSON.parse(n.value));
 return f;
}
// A running design is a snapshot. Only the live debugger's breakpoint list
// is replaceable. Keep that exception at each nested call site.
function pinGraph(g){
 for(const node of g.nodes){
  if(node.child)pinGraph(node.child);
  for(const [key,value] of Object.entries(node))if(key!=='child')immutable(value);
  Object.freeze(node);
 }
 Object.freeze(g.nodes);
 for(const [key,value] of Object.entries(g))if(key!=='breaks'){
  immutable(value);
  Object.defineProperty(g,key,{writable:false});
 }
 Object.seal(g);
}
let runSequence=0;
function create(graph,id){
 const g=copy(graph),err=validate(g);
 if(err)throw Error(err);
 pinGraph(g);
 const run={id:id??runSequence+1,g,stack:[frame(g)],events:[],status:'ready',message:'Ready',location:null,missing:[],seq:0,invocations:1,limited:false,approvalRun:++runSequence};
 ledgers.set(run,new WeakMap());questionScopes.set(run,new Map());
 return run;
}
function bind(f,n){
 const inputs={};
 for(const i of n.inputs){
  const value=f.values[i.ref];
  if(value===undefined&&!i.optional)throw Error('Missing input '+i.key+' from '+i.ref);
  if(value!==undefined)inputs[i.key]=value;
 }
 return Object.freeze(inputs);
}
function nextRound(f,n,carry){
 if(carry===undefined)throw Error('Loop feedback requires a present input');
 const feedback=find(f.g,n.feedback);
 let value=carry;
 if(feedback.external){
  // The generated Call inputs boundary is a named envelope. A single
  // slot takes the whole payload, including objects with a "data" field.
  if(feedback.out.length===1)value={[feedback.out[0].key]:carry};
  else if(kind(value)!=='object'||feedback.out.some(o=>!o.optional&&!Object.hasOwn(value,o.key)))
   throw Error('Loop feedback must supply every named Call input');
 }
 const next={values:{}};
 for(const source of f.g.nodes)if(source.k==='data')
  setValue(next,source,source===feedback?value:source.external?f.args:JSON.parse(source.value));
 return next.values;
}
// At a before hold the user may enable an additional breakpoint. Keep
// the actual predicates already inspected for this operation, even when a
// rule later changes. A retry must never re-evaluate the original hold.
function breakpoints(f,n,context,phase,order){
 const matches=[];
 const rules=f.g.breaks.filter(b=>b.node===n.id&&b.on&&b.phase===phase&&(!b.r||b.r===context.round)).sort(order);
 for(const b of rules){
  if(f.evaluated.some(e=>equal(e.rule,b)))continue;
  const actual=get(context,b.path),target=parse(b.value);
  const status=!b.path?'match':actual==null||!comparable(actual,b.cmp,target)?'unknown':
   compare(actual,b.cmp,target)?'match':'miss';
  f.evaluated.push({rule:copy(b),status});
  if(status==='match')matches.push(b);
 }
 return matches;
}
function advance(s,step=false,stopOnFail=true,ignore=false){
 if(s.pending||['done','error','stopped'].includes(s.status))return;
 const resumed=s.status==='paused';
 s.status='running';s.message='';
 try{
 if(resumed||s.seq===0)validateLiveRules(s.g);
 while(s.stack.length){
  const f=s.stack.at(-1),n=find(f.g,f.id),site=f.site,round=s.stack[0].round;
  const scopeRound=s.stack.findLast(a=>a.hasLoop)?.round??round;
  const loc={site,node:n.id,round,scopeRound,iteration:f.round,attempt:f.attempt||1,invocation:f.invocation,path:s.stack.map(a=>a.round),operation:[s.id,f.invocation,f.round,n.id].join('/')};
  s.location=immutable({...loc});
  if(s.seq>=3000)throw Error('Execution limit reached');
  // One operation owns exactly one immutable envelope until it commits.
  // A pause, retry, approval or nested call resumes that same operation.
  if(!f.bound){
   const candidate=bind(f,n);checkBindings(s,f,n,candidate);
   f.bound=candidate;f.evaluated=[];
  }
  const inputs=f.bound;
  s.location=immutable({...loc,inputs});const context={round:scopeRound,iteration:f.round,inputs,input:primary(n,inputs)};
  const order=(a,b)=>a.id<b.id?-1:a.id>b.id?1:0;
  const hit=phase=>ignore?[]:breakpoints(f,n,context,phase,order);
  const before=!f.attempt&&!f.returned&&f.answer===undefined?hit('before'):[];
  if(before.length){
    s.status='paused';s.message='Breakpoint · before '+n.name;s.location=immutable({...loc,inputs,phase:'before',breakpoint:copy(before[0]),breakpoints:copy(before)});return;
  }
  if(n.k==='approval'&&f.answer===undefined){
   s.pending=immutable({id:n.id,site,invocation:f.invocation,iteration:f.round,request:'a'+s.approvalRun+'_'+s.seq});s.status='paused';s.message='Awaiting approval · '+n.name;
   s.location=immutable({...loc,inputs,phase:'approval'});return;
  }
  ++s.seq;
  if(n.child&&!f.returned){s.stack.push(frame(n.child,site+'/'+n.id,inputs,++s.invocations));continue}
  if(n.k==='agent'&&!n.child&&loc.attempt<=(n.failures||0)){
    const retry=loc.attempt<=(n.retries||0);
    const failure={...loc,inputs,name:n.name,phase:'attempt',checks:[],index:s.events.length,route:retry?'retry':'failed',to:retry?n.id:'',output:{error:'Simulated transient failure',attempt:loc.attempt}};
    s.events.push(immutable(failure));s.location=failure;
    if(!retry)throw Error(n.name+' · retry limit reached');
    f.attempt=loc.attempt+1;
    if(step){s.status='paused';s.message='Retry scheduled';return}
    continue;
  }
  f.attempt=0;
  const partial=f.returned&&f.childOutcome==='partial';
  const output=f.returned?f.result:dispatch(n,inputs,f,scopeRound,s);
  if(output===undefined)throw Error(n.name+' · missing primary input for output');
  const feedback=n.k==='loop'&&output.route==='repeat'?nextRound(f,n,output.carry):null;
  f.returned=false;delete f.bound;
  if(!partial){context.output=output;setValue(f,n,output)}
  let route=partial?'partial':n.k==='approval'?(f.answer?'approved':'rejected'):n.k==='fork'?'left':n.k==='branch'||n.k==='loop'?output.route:n.k==='end'?'return':'next';
  if(n.k==='approval')loc.approval=f.approval;
  delete f.answer;delete f.approval;
  if(n.child){loc.outcome=f.childOutcome;loc.childInvocation=f.childInvocation;delete f.result;delete f.childOutcome;delete f.childInvocation}
  if(n.k==='end')loc.outcome=f.limited?'partial':'completed';
  if(n.k==='loop'){loc.requested='repeat';loc.effective=route==='exit'?'budget_exhausted':'repeat'}
  let dest=partial||n.k==='end'?'':n[route];
  // Copy the arm's binding table while preserving immutable value identity.
  // Each dispatch writes only to its arm's own table.
  if(n.k==='fork')f.group={join:n.join,right:n.right,base:{...f.values}};
  else if(f.group&&dest===f.group.join){
   const a=f.group;
   if(!a.first){
     a.first=f.values;f.values={...a.base};dest=a.right;route='await right';
   }else{
     f.values={...a.first,...f.values};delete f.group;
   }
  }
  const e={...loc,name:n.name,inputs,output,route,to:dest||'',index:s.events.length,checks:[],phase:'after'};
  e.checks=f.g.checks.filter(a=>a.on&&a.node===n.id).sort(order).map(a=>verdict(a,e,s.events));
  s.events.push(e);
  if(n.k==='loop'&&route==='exit')s.limited=f.limited=true;
  const matches=hit('after'),after=matches[0],failed=e.checks.find(a=>a.severity==='Required'&&['fail','unknown'].includes(a.status));
  if(after){e.breakpoint=copy(after);e.breakpoints=copy(matches)}
  if(f.evaluated.length)e.breakpointChecks=f.evaluated.map(({rule,status})=>({id:rule.id,phase:rule.phase,status}));
  delete f.evaluated;
  if(route==='rejected'&&n.approved===n.rejected){e.to='';s.location=immutable(e);s.status='stopped';s.message='Approval rejected';return}
  if(partial){
    // Studio has no partial destination. Retain the child trace and fence
    // every caller, including an open Join, before any normal continuation.
    s.partialAt=loc.operation;s.stack.length=0;
  }else if(n.k==='end'){
    s.stack.pop();const parent=s.stack.at(-1);
    if(parent){parent.returned=true;parent.result=output;parent.childOutcome=loc.outcome;parent.childInvocation=f.invocation}else s.result=output;
  }else{
    if(route==='repeat'){
     f.round++;f.values=feedback;
     if(f===s.stack[0])ledgers.set(s,new WeakMap());
    }
    f.id=dest;
  }
  s.location=e;
  immutable(e);
  if(after||failed&&stopOnFail&&!ignore||step&&s.stack.length){
    s.status='paused';s.message=after?'Breakpoint · after '+n.name:failed?'Assertion '+failed.status+' · '+n.name:'Stepped · '+n.name;return;
  }
 }
 s.status='done';s.outcome=s.limited?'partial':'completed';s.message=s.partialAt?'Partial · Child Loop limit reached, caller stopped':s.limited?'Partial · Loop limit reached':'Execution complete';
 function skipped(g,site){
   for(const a of g.checks)if(a.on&&!s.events.some(e=>e.site===site&&e.checks.some(c=>c.id===a.id&&c.status!=='skipped')))s.missing.push({...a,site,status:'skipped',name:find(g,a.node).name});
   g.nodes.forEach(n=>{if(n.child)skipped(n.child,site+'/'+n.id)});
 }
 skipped(s.g,'');
 }catch(err){
  s.status='error';s.message=err.message;
  if(s.location&&!s.location.phase)s.location=immutable({...s.location,phase:'failed',error:s.message});
 }
}
return {parseJSON:dataValue,assignRoute,approve,parallel,ops,labels,routes,find,copy,ref,get,validate,kernel,wiki,blank,node,wrap,bp,check,verdict,create,advance,comparisons};
})();
if(typeof module!=='undefined')module.exports=AgentFlow;
