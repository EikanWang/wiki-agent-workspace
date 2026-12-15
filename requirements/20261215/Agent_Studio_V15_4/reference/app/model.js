/* Project construction and authoring operations. No sample IDs are used in execution. */
(() => {
'use strict';
const clone=x=>structuredClone(x);
const read=(o,key,fallback)=>o!=null&&Object.hasOwn(o,key)?o[key]:fallback;
const id=(keys,prefix)=>{const ids=new Set(keys);let i=1;while(ids.has(prefix+i))i++;return prefix+i};
const node=(id,kind,name,x,y,extras={})=>({id,kind,name,x,y,inputs:{},routes:{},...extras});
function baseGraph(gid,name,values){
 return {id:gid,name,nodes:[node('entry','input','Input',54,76,{values:clone(values),routes:{next:'output'}}),node('output','result','Result',340,76,{inputs:Object.fromEntries(Object.keys(values).map(k=>[k,'entry.'+k]))})]}
}
function empty(name='Untitled system'){
 return {format:'graph-lab/1',title:name,root:'main',graphs:{main:baseGraph('main','Main',{value:1})},skills:{},agents:{}}
}
function sample(){
 const p=empty('Batch processing');
 p.skills.take={id:'take',name:'Consume items',params:['remaining','size'],outputs:{remaining:'max(0, remaining - size)',size:'size'}};
 p.agents.worker={id:'worker',name:'Batch worker',role:'Take one batch, stopping at zero.',skill:'take'};
 p.graphs.cycle={id:'cycle',name:'Process pair',nodes:[
 node('entry','input','Input',40,60,{values:{remaining:11,size:2},routes:{next:'first'}}),
 node('first','agent','First batch',324,60,{agent:'worker',inputs:{remaining:'entry.remaining',size:'entry.size'},routes:{next:'second'}}),
 node('second','agent','Second batch',608,60,{agent:'worker',inputs:{remaining:'first.remaining',size:'first.size'},routes:{next:'output'}}),
 node('output','result','Result',892,60,{inputs:{remaining:'second.remaining'}})]};
 p.skills.summary={id:'summary',name:'Format result',params:['remaining'],outputs:{text:'concat("Items left · ", remaining)'}};
 p.agents.reporter={id:'reporter',name:'Reporter',role:'Present the remaining count.',skill:'summary'};
 p.graphs.main.nodes=[
 node('entry','input','Queue',40,60,{values:{remaining:11,size:2},routes:{next:'drain'}}),
 node('drain','loop','Process pairs',324,60,{graph:'cycle',inputs:{remaining:'entry.remaining',size:'entry.size'},carry:{remaining:'remaining'},test:'remaining === 0',limit:8,routes:{next:'format'},check:'remaining === 0'}),
 node('format','agent','Summarize',608,60,{agent:'reporter',inputs:{remaining:'drain.remaining'},routes:{next:'output'}}),
 node('output','result','Result',892,60,{inputs:{text:'format.text'}})];
 return p
}
function site(g,s){return g.nodes.find(q=>q.id===s)}
function portRef(k){return ['true','false','null'].includes(k)?'port("'+k+'")':k}
function createGraph(p,title,values){
 const graph=id(Object.keys(p.graphs),'flow');p.graphs[graph]=baseGraph(graph,title,values);return graph
}
function newSkill(p,title,keys){
 const s=id(Object.keys(p.skills),'skill');p.skills[s]={id:s,name:title,params:[...keys],outputs:keys.length?Object.fromEntries(keys.map(k=>[k,portRef(k)])):{value:'1'}};return s
}
function register(p,name,info){
 const a=id(Object.keys(p.agents),'agent');p.agents[a]={role:'',...clone(info),id:a,name};return a
}
const outs=(p,g,n)=>{try{return Flow.outputs(p,g,n)}catch{return []}};
const params=(p,n)=>{try{return Flow.params(p,n)}catch{return []}};
function arrange(p,g){
 let depths=new Map(g.nodes.map(n=>[n.id,0]));
 const nodeH=n=>100+Math.max(1,outs(p,g,n).length,Object.keys(n.inputs||{}).length,params(p,n).length)*27+28*(n.kind==='agent'||n.graph||n.arms?1:0);
 for(let i=0;i<g.nodes.length;i++){
  let changed=false;
  for(const n of g.nodes)for(const v of Object.values(n.routes||{})){
   if(depths.has(v)&&depths.get(v)<=depths.get(n.id)){depths.set(v,Math.min(g.nodes.length-1,depths.get(n.id)+1));changed=true}
  }
  if(!changed)break
 }
 // Detached results remain visible next to the other terminal nodes while wiring.
 const last=Math.max(1,...depths.values());
 for(const n of g.nodes)if(n.kind==='result'&&!depths.get(n.id))depths.set(n.id,last);
 const cols=new Map();
 for(const n of g.nodes){
  const d=depths.get(n.id);if(!cols.has(d))cols.set(d,[]);
  cols.get(d).push(n)
 }
 let max=0;const heights=new Map();
 for(const [d,col] of cols){let h=col.reduce((s,n)=>s+nodeH(n)+60,0);max=Math.max(h,max);heights.set(d,h)}
 for(const [d,col] of cols){
  let y=52+Math.round((max-heights.get(d))/2);
  for(const n of col){n.x=40+d*282;n.y=y;y+=nodeH(n)+60}
 }
 return g
}
// A new producer on one branch cannot silently replace a binding at a shared successor.
function bypasses(g,entry,inserted,consumer){
 const index=new Map(g.nodes.map(n=>[n.id,n])),todo=[entry.id],seen=new Set([inserted.id]);
 while(todo.length){
  const key=todo.pop();
  if(seen.has(key))continue;
  if(key===consumer.id)return true;
  seen.add(key);todo.push(...Object.values(index.get(key)?.routes||{}));
 }
 return false;
}
function insert(p,g,selected,type,ref,route){
 const N=site(g,selected), start=g.nodes.find(n=>n.kind==='input');
 if(!start)throw Error('Create an Input before adding nodes.');
 if(type==='skill'&&!Object.hasOwn(p.skills,ref))throw Error('Choose an existing Skill.');
 if(type==='agent'&&ref&&!Object.hasOwn(p.agents,ref))throw Error('Choose an existing Agent.');
 if(type==='loop'&&ref&&!Object.hasOwn(p.graphs,ref))throw Error('Choose an existing loop body.');
 let base=N;
 if(!base||base.kind==='result'||base.kind==='data'){
  base=g.nodes.find(n=>Object.values(n.routes||{}).includes(N?.id))||start;
  route=Object.keys(base.routes||{}).find(r=>base.routes[r]===N?.id)
 }
 const routes=['approval','branch'].includes(base.kind)?['yes','no']:['next'];
 if(!routes.includes(route))route=routes[0];
 const former=read(base.routes,route,''),next=site(g,former),nx=()=>id(g.nodes.map(n=>n.id),'node');
 const origin=N?.kind==='data'?N:base;
 let keys=outs(p,g,origin);
 let src=Object.fromEntries(keys.map(k=>[k,origin.id+'.'+k]));
 const defaults=Object.fromEntries(keys.map(k=>[k,read(origin.values,k,0)]));
 let n=node(nx(),type,'',base.x+282,base.y);
 if(type==='data'){n.name='Data';n.values={value:1};n.x=base.x;n.y=base.y+264;g.nodes.push(n);arrange(p,g);return n}
 if(type==='result'){
  n.name='Result';n.inputs={...g.nodes.find(a=>a.kind==='result')?.inputs};g.nodes.push(n);arrange(p,g);return n
 }
 if(type==='agent'||type==='workflow'||type==='skill'){
  n.kind='agent';
  if(type==='workflow')n.agent=register(p,'Workflow '+n.id,{graph:createGraph(p,'Subworkflow',defaults)});
  else if(type==='skill')n.agent=register(p,p.skills[ref].name+' agent',{skill:ref});
  else n.agent=ref||register(p,'Agent '+(Object.keys(p.agents).length+1),{skill:newSkill(p,'Skill '+(Object.keys(p.skills).length+1),keys)});
  n.name=p.agents[n.agent].name;
 }else if(type==='branch'||type==='approval'){
  n.name=type==='branch'?'Decision':'Approval';
  if(type==='branch')n.test=keys.length?portRef(keys[0])+' !== null':'true';
  n.inputs={...src};n.routes={yes:former||'',no:former||''}
 }else if(type==='loop'){
  n.name='Loop';n.graph=ref||createGraph(p,'Loop body',defaults);n.limit=5;n.test='true';
  n.carry={};if(!ref)for(const k of keys)n.carry[k]=k
 }else if(type==='parallel'){
  n.name='Parallel';n.arms={left:createGraph(p,'Left arm',defaults),right:createGraph(p,'Right arm',defaults)}
 }else throw Error('Unknown node type');
 if(!['branch','approval'].includes(type)){
  const required=params(p,n),spare=keys.filter(k=>!required.includes(k));
  n.inputs=Object.fromEntries(required.map(k=>[k,Object.hasOwn(src,k)?src[k]:spare.length?src[spare.shift()]:'']));
  n.routes={next:former||''}
 }
 base.routes??={};base.routes[route]=n.id;g.nodes.push(n);
 const outputs=outs(p,g,n);
 if(next&&!['branch','approval'].includes(type)&&!bypasses(g,start,n,next)){
  for(const [key,v] of Object.entries(next.inputs||{})){
   if(typeof v!=='string')continue;
   let [source,port]=v.split('.');
   if(source===base.id&&outputs.length&&(outputs.includes(port)||keys.length===1&&outputs.length===1))next.inputs[key]=n.id+'.'+(outputs.includes(port)?port:outputs[0])
  }
 }
 arrange(p,g);return n
}
function remove(g,n){
 if(n.kind==='input'||n.kind==='result'&&g.nodes.filter(x=>x.kind==='result').length<2)throw Error('Keep one input and at least one result.');
 for(const other of g.nodes){
  for(const [port,v] of Object.entries(other.inputs||{}))if(typeof v==='string'&&v.split('.')[0]===n.id)other.inputs[port]=read(n.inputs,v.split('.')[1],'');
  for(const [r,v] of Object.entries(other.routes||{}))if(v===n.id)other.routes[r]=n.routes?.next||n.routes?.yes||''
 }
 g.nodes=g.nodes.filter(t=>t.id!==n.id)
}
globalThis.Model={clone,id,site,baseGraph,empty,sample,createGraph,register,newSkill,insert,arrange,remove,params,outs};
if(typeof module!=='undefined'&&module.exports)module.exports=globalThis.Model;
})();
