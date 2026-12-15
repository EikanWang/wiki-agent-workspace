/* Independent graph experiments. Export a project with --export NAME. */
'use strict';
const assert = require('node:assert/strict');

const obj = list => Object.fromEntries(list.map(item => [item.id, item]));
const graph = (id, name, nodes) => ({id, name, nodes});
function node(kind, id, name, col, row, inputs, routes, options = {}) {
  return {id, name, kind, x:60 + col * 282, y:60 + row * 270, inputs,
    routes:typeof routes === 'string' ? {next:routes} : routes, ...options};
}
const entry = (values, next) => node('input','source','Inputs',0,0,{},next,{values});
const constants = values => node('data','settings','Policy',0,1,{},{},{values});
const call = (id,name,col,row,agent,inputs,next,options={}) =>
  node('agent',id,name,col,row,inputs,next,{agent,...options});
const end = (id,name,col,row,inputs) => node('result',id,name,col,row,inputs,{});
function project(title, graphs, agents, skills) {
  return {format:'graph-lab/1',title,root:graphs[0].id,
          graphs:obj(graphs),agents:obj(agents),skills:obj(skills)};
}

function eligibility() {
  const output={localCount:'local.people',regionalCount:'regional.people'};
  return project('Volunteer coverage', [
    graph('coverage','Coverage decision',[
      entry({onDuty:4,localReserve:1,regionalReserve:3},'local'),
      constants({minimum:6,yesLabel:'Ready',noLabel:'Recruit'}),
      call('local','Local plan',1,0,'assess',{
        staff:'source.onDuty',reserve:'source.localReserve',required:'settings.minimum'
      },'regional'),
      call('regional','Regional plan',2,0,'assess',{
        staff:'source.onDuty',reserve:'source.regionalReserve',required:'settings.minimum'
      },'enough'),
      node('branch','enough','Can we open?',3,0,{gap:'local.remaining'},
           {yes:'ready',no:'recruit'},{test:'gap === 0'}),
      end('ready','Ready',4,0,{action:'settings.yesLabel',...output}),
      end('recruit','Recruit',4,1,{action:'settings.noLabel',...output})
    ]),
    graph('plan','Evaluate one plan',[
      entry({staff:0,reserve:0,required:0},'count'),
      call('count','Count people',1,0,'coordinator',{
        staff:'source.staff',reserve:'source.reserve',required:'source.required'
      },'summary'),
      end('summary','Plan totals',2,0,{people:'count.people',remaining:'count.remaining'})
    ])
  ],[
    {id:'assess',name:'Plan assessment',graph:'plan'},
    {id:'coordinator',name:'Coordinator',role:'Count the roster',skill:'totals'}
  ],[
    {id:'totals',name:'Roster arithmetic',params:['staff','reserve','required'],
     outputs:{people:'staff + reserve',remaining:'max(0, required - staff - reserve)'}}
  ]);
}
function rewired() {
  const p=eligibility();
  at(p,'coverage','enough').inputs.gap='regional.remaining';
  return p;
}
function moderation(){
  return project('Message routing',[
    graph('inbox','Dispatch a message',[
      entry({message:'Urgent: room change'},'screen'),
      constants({needle:'urgent',deliver:'Deliver',hold:'Hold'}),
      call('screen','Screen text',1,0,'reader',{
        text:'source.message',needle:'settings.needle'
      },'route',{bp:true,check:'len(normalized) > 0'}),
      node('branch','route','Needs review?',2,0,{flag:'screen.review'},
           {yes:'review',no:'automatic'},{test:'flag'}),
      node('approval','review','Human review',3,0,{text:'screen.normalized'},
           {yes:'deliver',no:'hold'}),
      end('automatic','No review needed',3,1,{action:'settings.deliver',text:'screen.normalized'}),
      end('deliver','Release',4,0,{action:'settings.deliver',text:'screen.normalized'}),
      end('hold','Hold',4,1,{action:'settings.hold',text:'screen.normalized'})
    ])
  ],[
    {id:'reader',name:'Message reader',role:'Identify messages for a human',skill:'classify'}
  ],[
    {id:'classify',name:'Classify text',params:['text','needle'],
      outputs:{normalized:'lower(text)',review:'contains(lower(text), needle)'}}
  ]);
}
function nested(){
  return project('Packing batches',[
    graph('packing','Complete an order',[
      entry({packed:0,order:11,carton:4,perStep:2},'orderLoop'),
      node('loop','orderLoop','Pack cartons',1,0,{
        start:'source.packed',goal:'source.order',size:'source.carton',step:'source.perStep'
      },'done',{graph:'carton',carry:{start:'packed'},limit:4,test:'packed >= goal'}),
      end('done','Final count',2,0,{packed:'orderLoop.packed',goal:'orderLoop.goal'})
    ]),
    graph('carton','One carton',[
      entry({start:0,goal:1,size:1,step:1},'target'),
      call('target','Set carton target',1,0,'planner',{
        start:'source.start',size:'source.size'
      },'fill'),
      call('fill','Fill carton',2,0,'packer',{
        value:'source.start',target:'target.limit',amount:'source.step'
      },'receipt'),
      end('receipt','Carton receipt',3,0,{packed:'fill.packed',goal:'source.goal'})
    ]),
    graph('filling','Fill to target',[
      entry({value:0,target:1,amount:1},'lineLoop'),
      node('loop','lineLoop','Pack a pair',1,0,{
        current:'source.value',until:'source.target',increment:'source.amount'
      },'finished',{graph:'line',carry:{current:'nextValue'},limit:3,test:'nextValue >= until'}),
      end('finished','Packed',2,0,{packed:'lineLoop.nextValue'})
    ]),
    graph('line','One packing step',[
      entry({current:0,until:1,increment:1},'advance'),
      call('advance','Add items',1,0,'worker',{
        number:'source.current',amount:'source.increment'
      },'stepEnd',{check:'quantity > 0'}),
      end('stepEnd','Step receipt',2,0,{nextValue:'advance.quantity',until:'source.until'})
    ])
  ],[
    {id:'planner',name:'Carton planner',role:'Find the next target',skill:'plus'},
    {id:'packer',name:'Carton crew',graph:'filling'},
    {id:'worker',name:'Item counter',role:'Add one batch',skill:'add'}
  ],[
    {id:'plus',name:'Carton target',params:['start','size'],outputs:{limit:'start + size'}},
    {id:'add',name:'Increment',params:['number','amount'],outputs:{quantity:'number + amount'}}
  ]);
}

function at(p,g,id){return p.graphs[g].nodes.find(n=>n.id===id)}
const examples={eligibility,rewired,moderation,nested};
if(require.main===module && process.argv[2]==='--export'){
  const name=process.argv[3];
  if(!Object.hasOwn(examples,name)) throw Error('Select '+Object.keys(examples).join(', '));
  process.stdout.write(JSON.stringify(examples[name](),null,2)+'\n');
} else {
require('../app/expr.js');
require('../app/flow.js');
const {Flow}=globalThis;
const {test}=require('node:test');
function begin(p){
  assert.deepEqual(Flow.issues(p),[]);
  const run=Flow.start(p);
  assert.equal(run.status,'ready');
  return run;
}
function runProject(p){
  const run=begin(p);
  Flow.move(run,'run');
  return run;
}
function done(r,output){
  assert.equal(r.status,'completed',r.reason);
  assert.deepEqual(JSON.parse(JSON.stringify(r.result)),output);
}
function hits(run,graph,id,port){
  return run.events.filter(e=>e.graph===graph && e.node===id && Object.hasOwn(e.outputs,port)
    && (e.phase==='done'||e.phase==='return'));
}
function trace(run){
  assert(run.events.length>0);
  run.events.forEach((e,i)=>{
    assert.equal(e.seq,i+1);
    assert(at(run.project,e.graph,e.node),'Every event locates an authored node');
    for(const [key,b] of Object.entries(e.bindings||{})){
      assert(b.seq>0&&b.seq<e.seq,'A binding points to a prior event');
      assert.equal(e.sources[key],b.seq);
      const prev=run.events[b.seq-1];
      assert(Object.hasOwn(prev.outputs,b.port));
      assert.deepEqual(e.inputs[key],prev.outputs[b.port]);
    }
    for(const [key,b] of Object.entries(e.origins||{})){
      assert(b.seq>0&&b.seq<e.seq);
      assert.deepEqual(e.outputs[key],run.events[b.seq-1].outputs[b.port]);
    }
  });
}

test('One changed source wire changes the route on an unchanged binary',()=>{
  const a=eligibility(),b=rewired();
  const expected=structuredClone(a);
  at(expected,'coverage','enough').inputs.gap='regional.remaining';
  assert.deepEqual(expected,b);
  for(const [p,action,producer] of [[a,'Recruit','local'],[b,'Ready','regional']]){
    const run=runProject(JSON.parse(JSON.stringify(p)));
    done(run,{action,localCount:5,regionalCount:7});
    trace(run);
    const decisions=hits(run,'coverage','enough','decision');
    assert.equal(decisions.length,1);
    assert.equal(decisions[0].outputs.decision,action==='Ready');
    const edge=decisions[0].bindings.gap;
    assert.equal(run.events[edge.seq-1].node,producer);
    assert.equal(edge.port,'remaining');
    assert(!run.events.some(e=>e.node===(action==='Ready'?'recruit':'ready')));
    const calls=hits(run,'plan','count','people');
    assert.deepEqual(calls.map(e=>e.outputs.people),[5,7]);
    assert.equal(new Set(calls.map(e=>e.path)).size,2);
  }
});
test('One reusable definition changes both callers in a new run only',()=>{
  const a=eligibility(),old=begin(a);
  a.skills.totals.outputs.remaining='max(0, required - staff - reserve - 1)';
  a.skills.totals.outputs.people='staff + reserve + 1';
  const changed=runProject(a);
  done(changed,{action:'Ready',localCount:6,regionalCount:8});
  Flow.move(old,'run');
  done(old,{action:'Recruit',localCount:5,regionalCount:7});
  assert.equal(old.project.skills.totals.outputs.people,'staff + reserve');
  trace(old);
  trace(changed);
});
test('Breakpoint, approval and a different draft do not overwrite the waiting input',()=>{
  for(const approve of [true,false]){
    const p=moderation(),run=runProject(p);
    assert.equal(run.status,'paused');
    assert.equal(run.current.node,'screen');
    assert(!hits(run,'inbox','screen','normalized').length);
    const past=JSON.stringify(run.events),size=run.events.length;
    at(p,'inbox','source').values.message='Ordinary meeting';
    Flow.move(run,'run');
    assert.equal(run.status,'waiting');
    assert.equal(run.current.node,'review');
    assert.equal(run.current.inputs.text,'urgent: room change');
    const before=JSON.stringify(run.events),n=run.events.length;
    Flow.move(run,'run',approve);
    done(run,{action:approve?'Deliver':'Hold',text:'urgent: room change'});
    assert.equal(JSON.stringify(run.events.slice(0,size)),past);
    assert.equal(JSON.stringify(run.events.slice(0,n)),before);
    assert.equal(hits(run,'inbox','review','approved')[0].outputs.approved,approve);
    trace(run);
    const other=runProject(p);
    Flow.move(other,'run');
    done(other,{action:'Deliver',text:'ordinary meeting'});
    assert(!other.events.some(e=>e.node==='review'));
  }
});
test('A failed assertion preserves the emitted value and final quality failure',()=>{
  const p=moderation();
  const screen=at(p,'inbox','screen');
  screen.bp=false;screen.check='review === false';
  const run=runProject(p);
  assert.equal(run.status,'paused');
  assert.equal(run.quality,'failed');
  assert(run.events.some(e=>e.node==='screen'&&e.check===false));
  assert.equal(hits(run,'inbox','screen','normalized')[0].outputs.normalized,'urgent: room change');
  Flow.move(run,'run');
  assert.equal(run.status,'waiting');
  Flow.move(run,'run',true);
  done(run,{action:'Deliver',text:'urgent: room change'});
  assert.equal(run.quality,'failed');
  assert.equal(hits(run,'inbox','screen','normalized').length,1);
});
test('Two nested Loop dimensions compare by call path and carried output versions',()=>{
  const p=nested(),run=runProject(p);
  done(run,{packed:12,goal:11});
  trace(run);
  const calls=hits(run,'line','advance','quantity');
  assert.deepEqual(calls.map(e=>e.rounds),[[1,1],[1,2],[2,1],[2,2],[3,1],[3,2]]);
  assert.deepEqual(calls.map(e=>e.inputs.number),[0,2,4,6,8,10]);
  assert.deepEqual(calls.map(e=>e.outputs.quantity),[2,4,6,8,10,12]);
  const outer=hits(run,'carton','source','start');
  const receipts=hits(run,'carton','receipt','packed');
  assert.deepEqual(outer.map(e=>e.outputs.start),[0,4,8]);
  for(let i=1;i<outer.length;i++){
    assert.equal(outer[i].bindings.start.seq,receipts[i-1].seq);
    assert.equal(outer[i].bindings.start.port,'packed');
    assert.equal(outer[i].bindings.goal.seq,outer[0].bindings.goal.seq);
  }
  const inner=hits(run,'line','source','current');
  const steps=hits(run,'line','stepEnd','nextValue');
  for(let i=1;i<inner.length;i+=2){
    assert.equal(inner[i].bindings.current.seq,steps[i-1].seq);
    assert.equal(inner[i].bindings.current.port,'nextValue');
    assert.equal(inner[i].bindings.until.seq,inner[i-1].bindings.until.seq);
  }
  const root=hits(run,'packing','orderLoop','packed');
  assert.equal(root.length,1);
  assert.equal(root[0].origins.packed.seq,receipts[2].seq);
});
test('Exhaustion does not publish a successful result or execute the next node',()=>{
  const p=nested();
  at(p,'filling','lineLoop').limit=1;
  const run=runProject(p);
  assert.equal(run.status,'failed');
  assert.equal(hits(run,'line','advance','quantity').length,1);
  assert(!run.events.some(e=>e.graph==='packing'&&e.node==='done'));
});
test('Repeated stepping and free execution produce identical nested outputs',()=>{
  const p=nested(),normal=runProject(p),stepped=begin(p);
  let i=0;
  while(['ready','paused'].includes(stepped.status)){
    assert(++i<250,'Step Into should advance');
    Flow.move(stepped,'into');
  }
  done(stepped,normal.result);
  const steps=r=>hits(r,'line','advance','quantity').map(e=>[e.rounds,e.outputs.quantity]);
  assert.deepEqual(steps(stepped),steps(normal));
  assert.equal(stepped.quality,normal.quality);
  trace(stepped);
});
function rename(p){
  p=structuredClone(p);
  const change=id=>'id_'+id;
  let serial=0;
  p.title='Independent project';
  for(const category of ['skills','agents','graphs']){
    const items=Object.values(p[category]);
    for(const item of items){
      item.id=change(item.id);
      item.name='Component '+ ++serial;
      if(item.skill)item.skill=change(item.skill);
      if(item.graph)item.graph=change(item.graph);
    }
    p[category]=obj(items);
  }
  p.root=change(p.root);
  for(const graph of Object.values(p.graphs)){
    for(const node of graph.nodes){
      node.id=change(node.id);
      node.name='Step '+ ++serial;
      node.x+=33;node.y+=44;
      if(node.agent)node.agent=change(node.agent);
      if(node.graph)node.graph=change(node.graph);
      for(const key of Object.keys(node.routes))node.routes[key]=change(node.routes[key]);
      for(const key of Object.keys(node.inputs))node.inputs[key]=change(node.inputs[key]);
    }
  }
  return p;
}
test('Metamorphic test. Renaming identifiers, labels and coordinates preserves behavior',()=>{
  for(const make of Object.values(examples)){
    const run=runProject(make()),alt=runProject(rename(make()));
    for(const r of [run,alt]){
      if(r.status==='paused')Flow.move(r,'run');
      if(r.status==='waiting')Flow.move(r,'run',false);
      assert.equal(r.status,'completed');
      trace(r);
    }
    const decisions=r=>r.events.map(e=>[e.phase,e.rounds,e.inputs,e.outputs,e.check]);
    assert.deepEqual(alt.result,run.result);
    assert.deepEqual(decisions(alt),decisions(run));
  }
});
test('Reject recursive workflow references, non-dominating producers and unbound names',()=>{
  for(const breakGraph of [
    p=>{p.agents.assess.graph='coverage'},
    p=>{at(p,'coverage','local').agent=['assess']},
    p=>{at(p,'coverage','local').inputs.staff='regional.people'},
    p=>{at(p,'coverage','enough').inputs.gap='local.missing'},
    p=>{p.skills.totals.outputs.people='staff + secret'},
    p=>{at(p,'coverage','enough').routes.yes='local'}
  ]){
    const p=eligibility();
    breakGraph(p);
    const issues=Flow.issues(p);
    assert(issues.length>0);
    assert(issues.every(i=>typeof i.message==='string'&&i.message.length>0));
    assert.throws(()=>Flow.start(p));
  }
});

test('Fork just one call, convert its leaf, add a node, extract both calls and rerun',()=>{
  const Edit=require('../app/edit.js');
  const original=eligibility(),first=runProject(original);
  const isolated=Edit.fork(original,'coverage','local');
  const localGraph=isolated.agents[at(isolated,'coverage','local').agent].graph;
  assert.notEqual(localGraph,'plan');
  const converted=Edit.convert(isolated,localGraph,'count');
  const child=converted.agents[at(converted,localGraph,'count').agent].graph;
  const inner=converted.graphs[child];
  const input=inner.nodes.find(n=>n.kind==='input'),result=inner.nodes.find(n=>n.kind==='result');
  const preserved=at(converted,child,input.routes.next);
  assert.equal(preserved.agent,'coordinator');
  assert.deepEqual(converted.agents.coordinator,original.agents.coordinator);
  done(runProject(converted),first.result);
  converted.skills.extra={id:'extra',name:'Include one substitute',params:['people','remaining'],
    outputs:{people:'people + 1',remaining:'max(0, remaining - 1)'}};
  converted.agents.substitute={id:'substitute',name:'Substitute',role:'Add one spare volunteer',skill:'extra'};
  const adjust=call('adjust','Count substitute',2,0,'substitute',{...result.inputs},result.id);
  preserved.routes.next=adjust.id;
  inner.nodes.push(adjust);
  result.inputs={people:'adjust.people',remaining:'adjust.remaining'};
  const revised=runProject(converted);
  done(revised,{action:'Ready',localCount:6,regionalCount:7});
  trace(revised);
  assert.equal(hits(revised,child,'adjust','people').length,1);
  const extracted=Edit.extract(converted,'coverage',['local','regional'],'Compare plans');
  const packed=runProject(extracted);
  done(packed,revised.result);
  trace(packed);
  assert.equal(hits(packed,child,'adjust','people').length,1);
  done(first,{action:'Recruit',localCount:5,regionalCount:7});
  assert.deepEqual(original,eligibility());
});

test('Failed leaf retries stay in the same nested Round and publish no output',()=>{
  const p=nested();
  at(p,'line','advance').retries=2;
  p.skills.add.outputs.quantity='amount / number';
  const run=runProject(p);
  assert.equal(run.status,'failed');
  const tries=run.events.filter(e=>e.node==='advance'&&['retry','error'].includes(e.phase));
  assert.deepEqual(tries.map(e=>e.attempt),[1,2,3]);
  for(const e of tries){
    assert.deepEqual(e.rounds,[1,1]);
    assert.deepEqual(e.bindings,tries[0].bindings);
    assert.deepEqual(e.inputs,tries[0].inputs);
  }
  assert(!hits(run,'line','advance','quantity').length);
  assert(!run.events.some(e=>e.node==='stepEnd'));
});

test('Structured parallelism returns both named arms, even for one shared definition',()=>{
  const p=eligibility(),g=p.graphs.coverage;
  g.nodes=[entry({staff:4,reserve:1,required:6},'both'),
    node('parallel','both','Two assessments',1,0,{
      staff:'source.staff',reserve:'source.reserve',required:'source.required'
    },'end',{arms:{left:'plan',right:'plan'}}),
    end('end','Collect',2,0,{first:'both.left',second:'both.right'})];
  const run=runProject(p);
  done(run,{first:{people:5,remaining:1},second:{people:5,remaining:1}});
  trace(run);
  const calls=hits(run,'plan','count','people');
  assert.equal(calls.length,2);
  assert.notEqual(calls[0].path,calls[1].path);
});

test('A breakpoint in local Round 2 occurs once per invocation, including during Step Over',()=>{
  const p=nested();
  Object.assign(at(p,'line','advance'),{bp:true,bpRound:2});
  const run=begin(p);
  Flow.move(run,'into');
  assert.equal(run.current.node,'orderLoop');
  Flow.move(run,'over');
  for(let outer=1;outer<=3;outer++){
    assert.equal(run.status,'paused');
    assert.equal(run.current.node,'advance');
    assert.deepEqual(run.current.rounds,[outer,2]);
    assert.equal(run.current.inputs.number,outer*4-2);
    const history=structuredClone(run);
    assert.throws(()=>Flow.move(history,'run'));
    Flow.move(run,'run');
    assert.deepEqual(run.events.slice(0,history.events.length),history.events);
  }
  done(run,{packed:12,goal:11});
  assert.equal(hits(run,'line','advance','quantity').length,6);
});
}
