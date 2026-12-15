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
test('Guided review uses a separate pair and restores the pending user trial on exit',()=>{
 const e=replay();
 e('runTrial();let user=arms;startTour();stepTour(1);stepTour(1);decideTrial("Approved");endTour()');
 assert.equal(e('arms===user'),true);
 assert.equal(e('mock'),'Pending');
 assert.equal(e('mockReviews.get(user[1].id)'),'Pending');
});
test('An approved guided trial cannot be adopted from history after leaving the demo',()=>{
 const e=replay();
 e('startTour();stepTour(1);stepTour(1);decideTrial("Approved");let guided=arms[1];endTour();openRun(guided.id-1);$("note").value="Test";saveNote();adopt(2)');
 assert.equal(e('activePin'),1);
 assert.equal(e('trial'),false);
 assert.match(e('historyPage()'),/Guided example/);
});
test('A manual fork created during a demo inherits its demonstration status',()=>{
 const e=replay();
 e('startTour();state().pin=2;forkHere();let example=run;endTour();openRun(example);$("note").value="Test";saveNote();adopt(2)');
 assert.equal(e('activePin'),1);
});
test('A tour cannot roll back an existing user adoption',()=>{
 const e=replay();
 e('state().pin=2;forkHere();$("note").value="Test";saveNote();adopt(2);startTour();versions()');
 assert.doesNotMatch(e('lastPanel'),/Restore v1 in a new revision/);
 e('adopt(1);endTour()');
 assert.equal(e('activePin'),2);
 assert.equal(e('revision'),2);
});
test('Guided navigation restores the user’s unsaved Round draft and note exactly',()=>{
 const e=replay();
 e('state().pin=2;editNote("Keep me");startTour();editNote("Demo");endTour()');
 assert.equal(e('preview().dirty'),true);
 assert.equal(e('state().pin'),2);
 assert.equal(e('sideDrafts.get(dk())'),'Keep me');
});
test('Review event from the previous session cannot approve a new pair with reused run numbers',()=>{
 const e=replay();
 const action=e('runTrial();trials().match(/onclick="(decideTrial\\([^"]+\\))"/)[1].replaceAll("&quot;", "\\"")');
 e('resetSession();runTrial()');e(action);
 assert.equal(e('mock'),'Pending');
 e(e('trials().match(/onclick="(decideTrial\\([^"]+\\))"/)[1].replaceAll("&quot;", "\\"")'));
 assert.equal(e('mock'),'Approved');
});
test('An outdated trace link cannot inspect the replacement candidate',()=>{
 const e=replay();
 const action=e('runTrial();insights().match(/onclick="(trace\\([^"]+\\))"/)[1]');
 e('runTrial()');e(action);
 assert.equal(e('run'),0);
 e(e('insights().match(/onclick="(trace\\([^"]+\\))"/)[1]'));
 assert.equal(e('cur()===arms[1]'),true);
});
test('A sample override cannot manufacture intermediate observations',()=>{
 const e=replay();
 e('focusNode=2;state().sample=jsonText({latencyUs:75});state().samples=5');
 assert.doesNotMatch(e('summary(preview())'),/73, 74, 75, 76, 77/);
 assert.match(e('summary(preview())'),/Override.*75 µs/);
 e('forkHere()');
 assert.doesNotMatch(e('drawGraph(preview())'),/5 samples · median/);
 assert.match(e('logTable()'),/Sample override/);
 e('autoData("sample")');
 assert.match(e('summary(preview())'),/74, 75, 76, 77, 78/);
});
test('A plan override is labelled on the live graph and in the committed execution log',()=>{
 const e=replay();e('state().plan=jsonText({strategy:"Tile reuse"})');
 assert.match(e('drawGraph(preview())'),/Plan override/);
 e('forkHere()');assert.match(e('logTable()'),/Plan override/);
});
test('The draft recovery prompt stays available when the inner loop is opened',()=>{
 const e=replay();
 e('state().pin=2;pick(6);showLoop(3)');
 assert.match(e('panel(preview())'),/Resume edits/);
 e('resumeDraft()');assert.match(e('panel(preview())'),/Draft example/);
 e('state().min=null');
 assert.match(e('panel(preview())'),/Minimum gain must be a whole number/);
});
test('History opens at the final status that the user selected and identifies full executions',()=>{
 const e=replay();e('launch();openRun(0)');
 const page=e('historyPage()');
 assert.match(page,/Full run/);
 assert.match(page,/openRun\(1,7\)/);
 assert.match(page,/openRun\(0,7\)/);
});
test('Comparing a branch from history labels that pair in the dock independently of the canvas cursor',()=>{
 const e=replay();
 e('state().pin=2;forkHere();openRun(0,3);historyCompare(1);els.toolDock={closest:()=>({classList:{toggle(){}}})};els.dockContent={};adjustHeight=()=>{};refreshDock()');
 assert.match(e('els.toolDock.innerHTML.split("id=dockContent")[0]'),/Run 01 vs Run 02/);
 assert.equal(e('round'),3);
});
test('Recorded gate shows acceptance and the independent target assertion with its operands',()=>{
 const e=replay();
 assert.match(e('logTable()'),/Target failed · 76 &gt; 70 µs/);
 assert.match(e('pick(7);logTable()'),/Target passed · 69 ≤ 70 µs/);
 e('pick(6);state().sample=jsonText({latencyUs:79});forkHere()');
 assert.match(e('logTable()'),/Target skipped · rejected candidate/);
});
test('A pending trial replaced by another pair has an honest status in history',()=>{
 const e=replay();
 e('runTrial();let old=arms[1];runTrial()');
 assert.match(e('historyPage()'),/Review · Superseded/);
 assert.match(e('historyPage()'),/Review · Pending/);
 assert.equal(e('mockReviews.get(old.id)'),'Superseded');
});
test('A stale restore cannot revoke adoption in an entirely new session',()=>{
 const e=replay();
 const approve='state().pin=2;forkHere();$("note").value="User review";saveNote();adopt(2);versions()';
 e(approve);
 const undo=e('lastPanel.match(/onclick="(adopt\\(1[^"]*\\))"/)[1]');
 e('resetSession()');e(approve);e(undo);
 assert.equal(e('activePin'),2);
 assert.equal(e('revision'),2);
});
test('After a fork the open comparison follows the new child and its immediate parent',()=>{
 const e=replay();
 e('forkHere();compare();state().pin=2;forkHere()');
 assert.equal(e('diffIndex===run'),true);
 assert.match(e('dockBody(9)'),/Run 03/);
});
