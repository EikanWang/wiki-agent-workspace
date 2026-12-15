const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path'),fs=require('node:fs'),vm=require('node:vm');
const src=['data.js','studio.js'].map(f=>fs.readFileSync(path.join(__dirname,'../dist',f),'utf8')).join('\n');
function replay(){
 const els={app:{},note:{value:'',insertAdjacentHTML(){}},modal:{close(){}},savings:{},payback:{}};
 const keys=[];
 const ctx=vm.createContext({els,keys,document:{getElementById:id=>els[id]??null,addEventListener(k,fn){if(k==='keydown')keys.push(fn)}},
 window:{addEventListener(){}},location:{hash:''},matchMedia:()=>({matches:false}),clearInterval});
 const e=s=>vm.runInContext(s,ctx);
 e(src);
 e('let lastPanel="";show=(title,html)=>{lastPanel=html};go=i=>{drawer=i};render=()=>{}');
 return e;
}
test('Changing the selected parent retains the selected Round and never invents a Round',()=>{
 const e=replay();
 e('pick(7);state().goal=68;forkHere()');
 assert.match(e('studio()'),/openRun\(0,7\)/);
 e('openRun(0,7)');assert.equal(e('round'),7);
 e('openRun(0,50)');assert.equal(e('round'),7);
 e('openRun(0,0)');assert.equal(e('round'),1);
});
test('Duplicate field names, including escaped spellings, never create a run',()=>{
 const e=replay();
 for(const [field,payload] of [['profile','{"baselineUs":99,"baselineUs":80}'],['sample','{"latencyUs":74,"latency\\u0055s":68}'],['plan','{"strategy":"Sync","strategy":"Layout"}']]){
  e('resetDraft();state()['+JSON.stringify(field)+']='+JSON.stringify(payload));
  assert.match(e('preview().error||""'),/one field|duplicate/i);
  e('forkHere()');assert.equal(e('runs.length'),1);
 }
 e('resetDraft();state().plan=jsonText({strategy:"Layout"})');
 assert.equal(e('preview().error'),undefined);
});
test('A rejected trial cannot become eligible by forking its own unchanged candidate',()=>{
 const e=replay();
 e('runTrial();decideTrial("Rejected");trace(0);forkHere();$("note").value="Reviewed";saveNote();adopt(2)');
 assert.equal(e('activePin'),1);
 assert.equal(e('revision'),1);
 assert.match(e('approvalBlock()'),/Run 01/);
});
test('An obsolete mock decision cannot approve a later arm',()=>{
 const e=replay();e('runTrial();let oldArm=arms[1].id;runTrial();decideTrial("Approved",oldArm)');
 assert.equal(e('mock'),'Pending');assert.match(e('trials()'),/decideTrial\(&quot;Approved&quot;,5\)/);
 e('decideTrial("Approved",5)');assert.equal(e('mock'),'Approved');
});
test('A draft cannot sign off a different recorded state',()=>{
 const e=replay();e('state().pin=2;forkHere();state().goal=80;$("note").value="Reviewed";saveNote();resetDraft()');
 assert.match(e('approvalBlock()'),/Save feedback/);
 e('saveNote()');assert.equal(e('approvalBlock()'),'');
});
test('A history cursor does not disclose later termination through its timeline',()=>{
 const e=replay();e('state().pin=2;forkHere();pick(2)');
 assert.doesNotMatch(e('timeline()'),/Not reached|68 µs|Target met/);
 e('pick(6)');assert.match(e('timeline()'),/Not reached/);
});
test('A guided tour cannot create the same branch twice on Back or approve by demonstration',()=>{
 const e=replay();e('pick(3);startTour();stepTour(1);let candidate=cur();stepTour(-1);stepTour(1)');
 assert.equal(e('cur()===candidate'),true);
 e('$("note").value="Test";saveNote();adopt(2)');assert.equal(e('activePin'),1);
 e('endTour()');assert.equal(e('round'),3);
});
test('Pilot gate details include required evidence and exclude draft inputs',()=>{
 const e=replay();e('group=1');
 assert.match(e('checkRows("")'),/readGate\(47\)/);
 e('readGate(47)');assert.match(e('lastPanel'),/W22/);assert.match(e('lastPanel'),/separate stores/);
 e('readGate(42)');assert.match(e('lastPanel'),/6 and 7/);
});
test('A rejected measurement bypasses the goal comparison and preserves the effective exit',()=>{
 const e=replay();e('state().sample=jsonText({latencyUs:79});forkHere()');
 assert.match(e('logTable()'),/Skip goal/);
 assert.match(e('drawGraph(preview())'),/Bypass goal/);
 e('innerOpen=true');assert.match(e('drawGraph(preview())'),/Bypass goal/);
});
test('Global replay shortcuts cannot modify a hidden replay behind the editor',()=>{
 const e=replay();
 e('els.forge={};past.push(initialLayout);drawer=8;let key=(k)=>keys.forEach(fn=>fn({key:k,ctrlKey:true,preventDefault(){},target:{tagName:"DIV"}}));key("z")');
 assert.equal(e('past.length'),1);
 e('key("Escape")');assert.equal(e('drawer'),8);
});
test('The approval button binds review, run, Round and revision even if the author resaves a note',()=>{
 const e=replay();
 e('state().pin=2;forkHere();$("note").value="A";saveNote()');
 const bound=e('lastPanel.match(/onclick="(adopt\\(2[^"]*\\))"/)[1]');
 e('$("note").value="B";saveNote()');e(bound);
 assert.equal(e('activePin'),1);assert.equal(e('runs.length'),2);
 const fresh=e('lastPanel.match(/onclick="(adopt\\(2[^"]*\\))"/)[1]');
 e(fresh);assert.equal(e('activePin'),2);
});
test('All unrevealed future rounds share one affordance until the reader selects a later Round',()=>{
 const e=replay();e('state().pin=2;forkHere();pick(2)');
 assert.equal(e('timeline().split(">Inspect<").length-1'),5);
 e('pick(7)');assert.equal(e('round'),6);assert.match(e('timeline()'),/Not reached/);
});
test('The execution log names explicit replay overrides and original thresholds',()=>{
 const e=replay();
 e('state().profile=jsonText({baselineUs:999});state().sample=jsonText({latencyUs:970});forkHere()');
 assert.match(e('logTable()'),/Baseline override/);
 assert.match(e('logTable()'),/Sample override/);
 assert.match(e('logTable()'),/Minimum 3%/);
 assert.match(e('logTable()'),/Goal 70 µs/);
});
