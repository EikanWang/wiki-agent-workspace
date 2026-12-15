const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path'),fs=require('node:fs'),vm=require('node:vm');
const src=['data.js','studio.js'].map(f=>fs.readFileSync(path.join(__dirname,process.env.REPLAY_FIXTURE||'../dist',f),'utf8')).join('\n');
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
// Capture the event that the page would dispatch before moving to a different run.
function click(markup,handler){
 const code=markup.match(new RegExp('onclick="('+handler+'\\([^"]*\\))"'));
 assert.ok(code,'missing '+handler+' button');return code[1].replaceAll('&quot;','"')
}
test('A rejected 79 µs candidate records the true gain, skips the goal and returns partial at the previous baseline',()=>{
 const e=replay();e('state().sample=jsonText({latencyUs:79});forkHere()');
 assert.match(e('drawGraph(preview())'),/1\.25% vs 3%/);
 for(const panel of ['logTable()','historyPage()','diff(runs[0],cur())','summary(preview())']){
  assert.match(e(panel),/round_exhausted/);
 }
 assert.match(e('logTable()'),/Retained 80 µs/);
 assert.match(e('timeline()'),/Partial/);
 assert.equal(e('cur().rows.length'),6);
});
test('A rejected gain just below the threshold never rounds up to display acceptance',()=>{
 const e=replay();e('state().profile=jsonText({baselineUs:901});state().sample=jsonText({latencyUs:874});forkHere()');
 assert.equal(e('row().ok'),false);
 assert.match(e('logTable()'),/2\.997%/);
});
test('A grandchild log reports its own stage count and identifies the true producer of each carry',()=>{
 const e=replay();e('forkHere();pick(7);forkHere()');
 assert.match(e('logTable()'),/24 inherited · 4 executed here/);
 assert.match(e('logTable()'),/Carry from Run 01 · R5/);
 assert.match(e('logTable()'),/Carry from Run 02 · R6/);
 e('pick(5)');
 assert.match(e('logTable()'),/20 inherited · 0 executed here/);
 assert.doesNotMatch(e('logTable()'),/Run 02 · R6|run-2\/r6/);
});
test('A manual input supersedes the incoming carry only for the edited round',()=>{
 const e=replay();e('state().profile=jsonText({baselineUs:100});forkHere();pick(7)');
 const log=e('logTable()');
 assert.match(log,/Baseline override/);
 assert.doesNotMatch(log,/Carry from Run 01 · R5/);
 assert.match(log,/Carry from Run 02 · R6/);
});
test('The run switcher retains the current Round if both runs reached it',()=>{
 const e=replay();e('forkHere();pick(7)');
 const change=e('runPicker()').match(/onchange="([^"]+)"/)[1];
 e(change.replace('this.value','0'));
 assert.equal(e('run'),0);assert.equal(e('round'),7);
});
test('An out-of-date log action cannot jump into a different run or point beyond its last Round',()=>{
 const e=replay();e('pick(7)');
 const command=e('logTable()').match(/onclick="inspectRow\([^"]*"/g).at(-1).slice(9,-1);
 e('pick(6);state().pin=2;forkHere()');e(command);
 assert.equal(e('round'),6);assert.equal(e('row().v'),68);
 e('inspectRow(0)');assert.equal(e('round'),6);
});
test('An inherited value identifies the producing run and revision after the caller changes',()=>{
 const e=replay();
 e('state().pin=2;forkHere();$("note").value="Reviewed";saveNote();adopt(2);openRun(0);forkHere()');
 assert.equal(e('cur().revision'),2);
 assert.match(e('logTable()'),/Inherited · Run 01 · r1/);
 assert.match(e('logTable()'),/Executed · Run 04 · r2/);
});
test('A stale Save feedback click cannot validate a new candidate or its default comment',()=>{
 const e=replay();e('versions()');
 const save=click(e('lastPanel'),'saveNote');
 e('state().pin=2;forkHere();versions();$("note").value="Test tile reuse"');e(save);
 assert.equal(e('reviews.has(dk())'),false);
 e(click(e('lastPanel'),'saveNote'));assert.equal(e('reviews.has(dk())'),true);
});
test('A rollback still works after updating feedback text for its current verification run',()=>{
 const e=replay();
 e('state().pin=2;forkHere();$("note").value="Adopt";saveNote();adopt(2);$("note").value="Check";saveNote()');
 const restore=click(e('lastPanel'),'adopt');e('editNote("New draft")');e(restore);
 assert.equal(e('activePin'),1);assert.equal(e('revision'),3);
});
test('The trial inspector only opens the selected pair even when a session reuses run numbers',()=>{
 const e=replay();
 e('runTrial()');
 const previous=e('trials()').match(/onclick="([^"]+)">Inspect candidate/)[1];
 e('resetSession();runTrial()');e(previous);
 assert.equal(e('run'),0);
 e(e('trials()').match(/onclick="([^"]+)">Inspect candidate/)[1]);
 assert.equal(e('cur()===arms[1]'),true);
});
test('Reference charts do not describe a simulated pair as a recorded execution',()=>{
 const e=replay();
 assert.doesNotMatch(e('insights()'),/New execution/);
 e('runTrial()');assert.match(e('insights()'),/New execution/);
});
test('Trial comparison distinguishes the sixth-Round change from the terminal difference',()=>{
 const e=replay();e('runTrial()');
 assert.match(e('trials()'),/10\.53%/);
 assert.match(e('trials()'),/1\.45%/);
 assert.match(e('trials()'),/69 vs 68 µs/);
});
test('Pilot search uses the visible case text and omits hidden milestone markers',()=>{
 const e=replay();
 assert.equal(e('checkRows("M1.")'),'No matching cases');
 assert.match(e('checkRows("  EXT-01  ")'),/EXT-01/);
});
test('Filtered case navigation does not spill into the next unrelated family',()=>{
 const e=replay();e('caseSearch="EXT-";readCase(2)');
 assert.doesNotMatch(e('lastPanel'),/readCase\(3\)/);
 assert.match(e('lastPanel'),/readCase\(1\)/);
 e('caseSearch="";readCase(2)');assert.match(e('lastPanel'),/readCase\(3\)/);
});
test('Exact decimal break-even cannot produce a huge fictitious payback period',()=>{
 const e=replay();
 e('assumptions=["0.1","24",16,"0.04"];calcRoi()');
 assert.equal(e('$("payback").textContent'),'No payback');
});
test('Small nonzero savings do not display as zero next to a finite payback',()=>{
 const e=replay();e('assumptions=[1,1,1,0];calcRoi()');
 assert.equal(e('$("payback").textContent'),'60.0 months');
 assert.doesNotMatch(e('$("savings").innerHTML'),/>0\.0</);
});
test('Replaying R6 with a different baseline never proposes a canned 80 µs feedback note',()=>{
 const e=replay();e('state().profile=jsonText({baselineUs:100});forkHere();versions()');
 assert.doesNotMatch(e('lastPanel'),/80 µs baseline/);
 assert.match(e('lastPanel'),/100 µs/);
});
test('The log exposes the policy that actually produced the decision',()=>{
 const e=replay();e('state().mode="Conservative";state().repeat=false;state().samples=5;state().min=2;forkHere()');
 assert.equal(e('row().route'),'Stopped');
 assert.match(e('logTable()'),/Conservative patch/);
 assert.match(e('logTable()'),/Repeat disabled/);
 assert.match(e('logTable()'),/5 observations/);
});
test('A full run accepts the same target as a fork and rejects an out-of-range typed value',()=>{
 const e=replay();e('els.target={value:"999"};els.cap={value:"7"};els.warn={};saveConfig()');
 assert.equal(e('row().goal'),999);
 e('els.target.value="1000";saveConfig()');
 assert.equal(e('runs.length'),2);
 assert.match(e('els.warn.textContent'),/999/);
});
test('Bypassing the form never turns invalid simulation settings into a completed run',()=>{
 const e=replay();
 for(const code of ['launch(-5)','simulate(3)','simulate(1,70,1,null,7,{sample:-1})','simulate(1,70,1,null,7,{plan:"invalid"})','simulate(1,70,1,null,7,{mode:"other"})']){
  assert.throws(()=>e(code));
 }
 assert.equal(e('runs.length'),1);
});
test('When a child reaches an extra round the parent link identifies its actual destination',()=>{
 const e=replay();
 e('state().pin=2;forkHere();state().goal=67;forkHere();pick(7)');
 assert.match(e('studio()'),/Not reached/);
 assert.match(e('studio()'),/openRun\(1,6\)">View parent R6/);
});
