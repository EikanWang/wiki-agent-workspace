const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const vm=require('node:vm');
const src=['data.js','studio.js'].map(f=>fs.readFileSync(path.join(__dirname,'../dist',f),'utf8')).join('\n');

// Exercise the actual replay state machine and view builders without a browser.
// DOM layout, pointer interactions and fullscreen behavior need separate tests.
function replay(){
 const els={app:{},note:{value:'',insertAdjacentHTML(){}},modal:{close(){}},savings:{},payback:{}};
 const ctx=vm.createContext({document:{getElementById:id=>els[id]??null,addEventListener(){}},
  window:{addEventListener(){}},location:{hash:''},matchMedia:()=>({matches:false}),clearInterval});
 const evaluate=s=>vm.runInContext(s,ctx);
 evaluate(src);
 evaluate('let lastPanel="";show=(title,html)=>{lastPanel=html};go=i=>{drawer=i};render=()=>{}');
 return evaluate;
}
test('Replay A and B keep the prefix, generate fresh work and expose the first changed operand',()=>{
 const e=replay();
 assert.equal(e('row().base'),80);
 assert.equal(e("cur().rows.map(x=>x.v).join(',')"),'120,110,100,90,80,76,69');
 e('state().sample=jsonText({latencyUs:68});forkHere()');
 assert.equal(e('cur().rows.length'),6);
 assert.equal(e('stageCount(cur())'),4);
 assert.equal(e('cur().rows[4]===runs[0].rows[4]'),true);
 assert.match(e('diff(runs[0],cur())'),/Observation 76 → 68/);
 assert.equal(e('caseMatches(cur())'),false);
 e('openRun(0);forkHere()');
 assert.equal(e('stageCount(cur())'),8);
 assert.equal(e('row().stages[0]!==runs[0].rows[5].stages[0]'),true);
 assert.equal(e('Object.isFrozen(row())&&Object.isFrozen(cur().rows)'),true);
 assert.match(e('diff(runs[0],cur())'),/Same values and decisions/);
});
test('Replay C records a denied repeat and equal outputs under different goals',()=>{
 const e=replay();
 e('round=7;state().goal=68;forkHere()');
 assert.equal(e('row().requested'),'Repeat');
 assert.equal(e('cur().rows.length'),7);
 assert.match(e('diff(runs[0],cur())'),/Goal 70 → 68/);
 assert.match(e('logTable()'),/Partial · requested Repeat → budget_exhausted/);
 assert.equal(e('stageCount(cur())'),4);
 assert.equal(e('row().v'),69);
});
test('Unknown rounds and attempts to extend the parent budget are rejected',()=>{
 const e=replay();
 e('state().cap=6;forkHere();state().cap=7');
 assert.match(e('preview().error'),/Round limit/);
 assert.equal(e('forkHere();runs.length'),2);
 assert.throws(()=>e('simulate(1,70,7,cur(),7)'),/budget/);
 assert.throws(()=>e('simulate(1,70,7,simulate(2,70,6,runs[0]))'),/recorded round/);
 e('state().cap=6;state().sample=jsonText({latencyUs:79});forkHere()');
 assert.equal(e('row().route'),'Rejected');
 assert.equal(e('row().v'),80);
 assert.equal(e('row().requested'),'Skip goal');
 assert.equal(e('cur().parent'),2);
});
test('Opening recorded evidence sets drafts aside without losing them',()=>{
 const e=replay();
 e('state().goal=85;inspectRow(6)');
 assert.equal(e('preview().x.goal'),70);
 assert.match(e('panel(preview())'),/Resume edits/);
 assert.equal(e('forkHere();runs.length'),1);
 assert.equal(e('resumeDraft();preview().x.goal'),85);
 assert.equal(e('row().goal'),70);
});
test('Feedback belongs to the exact run and edits and rollback invalidate approval',()=>{
 const e=replay();
 e("goal=52;limit=2;state().pin=2;forkHere();$('note').value='Only for this run';saveNote()");
 assert.equal(e('approvalBlock()'),'');
 e("editNote('Changed');adopt(2)");
 assert.equal(e('activePin'),1);
 e("openRun(0);versions()");
 assert.doesNotMatch(e('lastPanel'),/Only for this run|Changed/);
 e("openRun(1);$('note').value='Reviewed';saveNote();adopt(2)");
 assert.equal(e('activePin'),2);
 assert.equal(e('goal===52&&limit===2'),true);
 assert.equal(e('cur().start===1&&last(cur()).v===68'),true);
 e("adopt(1);openRun(1);saveNote();adopt(2)");
 assert.equal(e('activePin===1&&revision===3'),true);
 assert.equal(e('last(runs[3]).v'),69);
});
test('Trial decisions bind one arm and trace inspection never creates a run',()=>{
 const e=replay();
 e('insights();trace(0)');
 assert.equal(e('runs.length'),1);
 e("runTrial();trace(1);$('note').value='Reviewed';saveNote();adopt(2)");
 assert.equal(e('focusNode'),7);
 assert.equal(e('activePin'),1);
 e("decideTrial('Rejected');decideTrial('Approved');adopt(2)");
 assert.equal(e('activePin'),1);
 e("runTrial();decideTrial('Approved');trace(2);saveNote();adopt(2)");
 assert.equal(e('activePin'),2);
 assert.equal(e('mockReviews.get(3)'),'Rejected');
 assert.equal(e('mockReviews.get(5)'),'Approved');
});
test('Pilot review, work cards and presentation contain complete local data',()=>{
 const e=replay();
 assert.equal(e('cards.length===22&&checks.length===48&&new Set(checks.map(x=>x[0])).size===48'),true);
 assert.equal(e('checks.slice(0,42).every(([id,t])=>t&&expected[id])'),true);
 assert.match(e('checks.at(-1)[1]'),/Pilot-42/);
 e('for(let i=0;i<42;i++)readCase(i);for(let i=0;i<8;i++){slide=i;screenBody()}');
 assert.equal(e("calcRoi();$('payback').textContent"),'5.3 months');
 assert.equal(e("assumptions=[0,20,16,1];calcRoi();$('payback').textContent"),'No payback');
 assert.equal(e("assumptions=[1,20,0,1];calcRoi();$('payback').textContent"),'No initial outlay');
 assert.equal(e("assumptions=['',20,16,1];calcRoi();$('payback').textContent"),'Check inputs');
});
test('History cursor and playback hide later values and use the current recorded status',()=>{
 const e=replay();
 e('pick(3)');
 assert.doesNotMatch(e('timeline()+logTable()'),/69 µs|76 µs|Target met|run-1\/r4/);
 assert.match(e('timeline()'),/3 executed through R3/);
 e('pick(7)');
 assert.match(e('timeline()+logTable()'),/Target met/);
 e('pick(6);state().pin=999');
 assert.match(e('preview().error'),/Invalid Skill/);
});
