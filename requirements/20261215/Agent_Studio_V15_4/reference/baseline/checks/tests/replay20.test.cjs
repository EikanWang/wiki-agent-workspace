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
 e('const originalRender=render;let lastPanel="";show=(title,html)=>{lastPanel=html};go=i=>{drawer=i};render=()=>{}');
 return e;
}
// Capture the event that the page would dispatch before moving to a different run.
function click(markup,handler){
 const code=markup.match(new RegExp('onclick="('+handler+'\\([^"]*\\))"'));
 assert.ok(code,'missing '+handler+' button');return code[1].replaceAll('&quot;','"')
}
test('A rendered fork command is single-use after committing its child',()=>{
 const e=replay();e('state().pin=2');
 const fork=click(e('panel(preview())'),'forkHere');e(fork);e(fork);
 assert.equal(e('runs.length'),2);assert.equal(e('cur().parent'),1);
});
test('A fork control cannot follow the operator to another round, run, session or guided demo',()=>{
 for(const update of ['pick(5)','launch(70,6)','resetSession()','startTour()']){
  const e=replay();const fork=click(e('panel(preview())'),'forkHere');e(update);
  const before=e('JSON.stringify([run,round,runs])');e(fork);
  assert.equal(e('JSON.stringify([run,round,runs])'),before,update)
 }
});
test('Stale fork controls cannot stop playback or spawn a child during read-only inspection',()=>{
 const e=replay();const fork=click(e('panel(preview())'),'forkHere');
 e('timer=17');e(fork);assert.equal(e('timer'),17);assert.equal(e('runs.length'),1)
});
test('A canceled playback tick cannot advance the next replay or consume a draft',()=>{
 const e=replay();e('let callbacks=[];setInterval=fn=>callbacks.push(fn);play();stop();play();callbacks[0]()');
 assert.equal(e('round'),1);
 e('callbacks[1]()');assert.equal(e('round'),2);
 e('resetSession();state().goal=61;callbacks[1]()');
 assert.equal(e('round'),6);assert.equal(e('state().goal'),61)
});
test('Round inspection commands belong to their displayed run and session',()=>{
 for(const update of ['launch(70,6)','resetSession()']){
  const e=replay();const pick=click(e('timeline()'),'pick');e(update);e(pick);
  assert.equal(e('round'),6,update)
 }
});
test('History selection and diff commands must not resolve recycled run IDs after a reset',()=>{
 const e=replay();e('forkHere()');const history=e('historyPage()');
 const cmd=history.match(/onclick="([^"]*openRun\([^"]+\))"/)[1],compare=click(history,'historyCompare');
 e('resetSession();state().pin=2;forkHere();openRun(0,3)');e(cmd);e(compare);
 assert.equal(e('run'),0);assert.equal(e('round'),3);assert.equal(e('drawer'),0)
});
test('Feedback from a previous guided tour cannot overwrite a later guided review',()=>{
 const e=replay();e('startTour();versions()');const save=click(e('lastPanel'),'saveNote');
 e('endTour();startTour();$("note").value="New tour"');e(save);
 assert.equal(e('reviews.size'),0);assert.equal(e('sideDrafts.size'),0)
});
test('The guided walkthrough isolates layout changes, undo history, panel state and planning inputs',()=>{
 const e=replay();
 e('let writes=0;localStorage={setItem(){writes++}};past.push(layout.map(t=>t.slice()));layout[0]=[10,6];dockHeight=300;toolScroll=29;assumptions[0]=72;probe=2;branchVisible=true');
 const snapshot='JSON.stringify([layout,past,dockHeight,toolScroll,assumptions,probe,branchVisible])',before=e(snapshot);
 e('startTour();undoMove();alignAll();assumptions[0]=100;dockHeight=242;toolScroll=0;probe=0;branchVisible=false;endTour()');
 assert.equal(e(snapshot),before);assert.equal(e('writes'),0);
 e('undoMove()');assert.equal(e('layout[0][0]'),8);assert.equal(e('writes'),1)
});
test('Reset inside a guided walkthrough preserves the saved workspace layout and its undo history',()=>{
 const e=replay();e('past.push(layout.map(t=>t.slice()));layout[0]=[10,6];startTour();alignAll();resetSession()');
 assert.equal(e('layout[0][0]'),10);assert.equal(e('past.length'),1)
});
test('Canceling a node drag restores position and preserves the inspected node',()=>{
 const e=replay();e('setTimeout=f=>f();focusNode=5;drag={id:91,j:2,saved:layout.map(t=>t.slice()),moving:true};layout[2]=[42,9];finishMove({pointerId:91},true)');
 assert.equal(e('focusNode'),5);assert.equal(e('layout[2][0]'),70);assert.equal(e('past.length'),0)
});
test('A redraw aborts an uncommitted drag, so a delayed pointer-up cannot move a new canvas',()=>{
 const e=replay();e('setTimeout=f=>f();focusNode=5;drag={id:91,j:2,saved:layout.map(t=>t.slice()),moving:true};layout[2]=[66,9];originalRender();finishMove({pointerId:91})');
 assert.equal(e('layout[2][0]'),70);assert.equal(e('focusNode'),5);assert.equal(e('past.length'),0)
});
test('The last step cannot advance beyond the illustration when a Next action is repeated',()=>{
 const e=replay();e('showLoop(9)');
 const next=e('childPanel(preview())').match(/onclick="([^"]+)">Next/)[1];
 e(next);e(next);assert.equal(e('iteration'),10);assert.match(e('childPanel(preview())'),/Return the best patch/);
 e('showLoop(0);expandRange(0,11)');assert.equal(e('iteration'),10);assert.equal(e('extra.size'),0)
});
test('The same guided control cannot skip a step or restart a walkthrough after exit',()=>{
 const e=replay();e('startTour()');const advance=click(e('tourBar()'),'stepTour');
 e(advance);e(advance);assert.equal(e('tour'),1);assert.equal(e('trial'),false);
 e('endTour()');e(advance);assert.equal(e('tour'),-1);e('startTour()');e(advance);assert.equal(e('tour'),0)
});
test('Filtering an open acceptance case rebuilds its Previous and Next controls',()=>{
 const e=replay();e('els.checks={};drawer=7;readCase(2);filterChecks("EXT-")');
 assert.doesNotMatch(e('lastPanel'),/readCase\(3\)/);assert.match(e('lastPanel'),/readCase\(1\)/);
 e('filterChecks("TST-")');assert.equal(e('focusCase'),null)
});
test('Inspecting an inherited round distinguishes its historical limit from the child budget',()=>{
 const e=replay();e('state().cap=6;forkHere();pick(5);focusNode=5');
 const limit=e('panel(preview())');
 assert.match(limit,/Recorded limit · Run 01<\/span><b>7/);assert.match(limit,/Branch limit · Run 02<\/span><b>6/);
 assert.equal(e('row().cap'),7);assert.equal(e('state().cap'),6)
});
test('Playback identifies the rejected observation separately from the retained baseline',()=>{
 const e=replay();e('state().sample=jsonText({latencyUs:79});forkHere();timer=19');
 const detail=e('panel(preview())');assert.match(detail,/Observed<\/span><b>79 µs/);assert.match(detail,/Retained<\/span><b>80 µs/);
});
test('Opening replay from nested or evidence links clears the old dock without losing drafts',()=>{
 const e=replay();e('drawer=7;state().goal=65;location.hash="#loop";openSection()');
 assert.equal(e('drawer'),0);assert.equal(e('innerOpen'),true);
 e('drawer=8;location.hash="#replay";openSection()');assert.equal(e('drawer'),0);assert.equal(e('innerOpen'),false);
 e('resumeDraft()');assert.equal(e('state().goal'),65)
});
test('The execution-log link opens the committed value and preserves any edits for explicit resume',()=>{
 const e=replay();e('state().pin=2;location.hash="#log";openSection()');
 assert.equal(e('drawer'),8);assert.equal(e('preview().x.v'),76);assert.equal(e('heldDrafts.size'),1);
 e('resumeDraft()');assert.equal(e('preview().x.v'),68)
});
test('A requested round beyond termination visibly resolves to the last recorded result',()=>{
 const e=replay();e('state().pin=2;forkHere();pick(2)');
 assert.doesNotMatch(e('timeline()'),/was not reached/);
 e('pick(7)');assert.match(e('timeline()'),/R7 was not reached\. Showing R6/);
 e('pick(6)');assert.doesNotMatch(e('timeline()'),/was not reached/);
 e('openRun(1,7)');assert.match(e('timeline()'),/R7 was not reached\. Showing R6/);
 e('launch()');assert.doesNotMatch(e('timeline()'),/was not reached/)
});
test('Opening the log on the canvas displays the recorded graph and defers a draft',()=>{
 const e=replay();e('state().pin=2');
 const cmd=e('studio()').split('</button>').find(button=>button.endsWith('>Log')).match(/onclick="([^"]+)">/)[1];
 e(cmd);assert.equal(e('drawer'),8);assert.equal(e('preview().x.v'),76);assert.equal(e('heldDrafts.size'),1)
});
test('Payback cannot display double the actual labor savings for a three-minute case',()=>{
 const e=replay();e('assumptions=[1,3,1,0];calcRoi()');
 assert.equal(e('$("payback").textContent'),'20.0 months');
 assert.equal(e('$("savings").innerHTML.match(/>0\.05</g)?.length'),2);
 e('assumptions=[1,3,1,0.15];calcRoi()');assert.match(e('$("savings").innerHTML'),/>-0\.1</)
});
