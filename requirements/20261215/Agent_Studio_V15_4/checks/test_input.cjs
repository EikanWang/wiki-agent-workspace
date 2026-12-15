'use strict';
// Run the actual embedded editor state and graph functions, replacing browser rendering with small test doubles.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const scripts=[...fs.readFileSync('index.html','utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const elements={};
class Control {
  value='';disabled=false;textContent='';
  focus(){}
  add(o){if(!this.value)this.value=o.value}
  replaceChildren(){this.value=''}
  click(){if(!this.disabled)this.onclick()}
}
const root={
 set innerHTML(html){for(const m of html.matchAll(/data-ti="(\w+)"/g))elements[m[1]]=new Control();elements.mode.value='run'},
 querySelector(s){return elements[s.split('"')[1]]}
};
const ctx=vm.createContext({root,structuredClone,window:{},Option:class{constructor(label,value){this.value=value}},
 localStorage:{getItem(){return null},setItem(){}},document:{body:{classList:{add(){},remove(){}}}}});
function js(code){return vm.runInContext(code,ctx,{timeout:3000})}
scripts.slice(0,5).forEach(js);
const ui=scripts[5].split("document.addEventListener('click'")[0];
assert(ui.includes('window.practiceInput='));
js(ui+`
paint=()=>{issues=Flow.issues(P)};
window.probe={get draft(){return P},get run(){return run},get log(){return log},design,
 undo:()=>back(undo,redo),change:()=>commit(p=>{p.title+=' changed'}),
 insert:()=>commit(p=>{const a=Model.insert(p,p.graphs[p.root],'entry','agent');p.skills[p.agents[a.agent].skill].outputs.value='value * 3 + 2';a.bp=true;a.check='value === 53'}),
 next:()=>launch(),switchProject:()=>install(Model.empty(P.title)),inspect:()=>runtimeInspect()};
})();`);
const panel=fs.readFileSync('checks/input_panel.js','utf8');assert(scripts[6].includes(panel));
js(panel+';mountInputTrial(root,window.practiceInput)');
const p=ctx.window.probe, o=elements, read=()=>p.draft.graphs.main.nodes.find(n=>n.kind==='input').values.value;
const msg=s=>{o.text.value=s;o.text.oninput();o.send.click()};
const mode=m=>{o.mode.value=m;o.mode.onchange()};
const reset=()=>o.sync.click();
assert.equal(read(),1);assert.equal(p.log.length,0);
msg('Run this graph');assert(o.confirm.disabled);assert.match(o.status.textContent,/integer/);
msg('17');assert(!o.confirm.disabled);assert.equal(p.log.length,0);
o.confirm.click();o.confirm.click();assert.equal(p.log.length,1);assert.equal(p.run.result.value,17);assert.equal(read(),1);
assert.equal(p.run.inputTrial.messages.join('|'),'Run this graph|17');assert.match(p.inspect(),/Run Time input/);
const first=p.run;assert(o.send.disabled);p.design();reset();mode('design');
msg('Run with 5');assert(o.confirm.disabled);assert.equal(read(),1);
msg('Set the default to 17');assert.equal(read(),1);o.discard.click();o.confirm.click();assert.equal(read(),1);
msg('Set the default to 17');o.confirm.click();assert.equal(read(),17);assert.equal(p.log.length,1);
p.undo();assert.equal(read(),1);assert.equal(first.result.value,17);reset();
msg('Set default to 8');p.change();o.confirm.click();assert.equal(read(),1);assert.match(o.status.textContent,/draft changed/);
reset();msg('Set default to 3');mode('run');o.confirm.click();assert.equal(p.log.length,1);
msg('Run this graph');msg('17 or 18');assert(o.confirm.disabled);msg('17');assert(o.confirm.disabled);
msg('Run with 1000001');assert(o.confirm.disabled);
msg('Run with 17');o.text.value='19';o.text.oninput();assert(o.confirm.disabled);
p.insert();reset();msg('Run with 17');o.confirm.click();assert.equal(p.run.status,'paused');
p.next();assert.equal(p.run.result.value,53);assert.equal(p.run.quality,'passed');assert.equal(read(),1);
p.design();reset();msg('Use 3');p.switchProject();o.confirm.click();assert.equal(p.log.length,0);assert.match(o.status.textContent,/project or draft changed/);
console.log('PASS · embedded input exercise, real graph and trace, bounded reply, no implicit launch, isolation, discard, apply, undo, stale edit, project switch, breakpoint and assertion');
