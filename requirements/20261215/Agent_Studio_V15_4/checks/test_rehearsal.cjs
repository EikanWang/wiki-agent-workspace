const assert=require('node:assert/strict'), vm=require('node:vm'), fs=require('node:fs');
let map={};
class E {
  selectedIndex=0;children=[];textContent='';disabled=false;hidden=false;
  append(...args){this.children.push(...args)}
  replaceChildren(...args){this.children=args}
  add(...a){this.append(...a)}
  get innerText(){return this.textContent+this.children.map(k=>typeof k==='string'?k:k.innerText).join(' ')}
  change(n){this.selectedIndex=n;this.onchange()}
  set innerHTML(s){map={};for(const a of s.matchAll(/<[^<>]+data-rh="(\w+)"[^<>]*>/g)){let e=new E();e.disabled=a[0].includes('disabled');e.hidden=a[0].includes('hidden');map[a[1]]=e}}
  querySelector(x){return map[x.split('"')[1]]}
}
const app=new E(), code=fs.readFileSync('checks/rehearsal.js','utf8');
vm.runInNewContext(code+';mountRehearsal(root)',{root:app, document:{createElement:()=> new E()},Option:class{constructor(label){this.label=label;}}});
const matches=(k,re)=>assert.match(map[k].innerText,re);
assert.equal(map.kind.children.length,7);
assert.equal(map.view.disabled,true);
assert.equal(map.report.hidden,true);
const history=map.parent.innerText;
map.launch.onclick();
assert.equal(map.report.hidden,false);
matches('result',/Target reached at R7 · 69 µs.*fail/);
matches('metrics',/5 · 0 new calls.*2 · 4 site calls/);
matches('usage',/0 tokens across 2 of 4/);
matches('ledger',/F1.R6.A · v1 · 0 tokens.*F1.R6.B · v1 · unknown tokens.*F1.R7.A/);
map.kind.change(2);map.edit.change(1);map.check.onclick();matches('catalog',/Denied/);assert.equal(map.save.disabled,true);
map.kind.change(1);map.edit.change(1);map.save.onclick();matches('catalog',/Saved v2/);assert.equal(map.pin.children.length,1);
map.kind.change(0);map.edit.change(1);map.save.onclick();assert.equal(map.pin.children.length,2);assert.equal(map.pin.selectedIndex,0);
map.pin.change(1);map.launch.onclick();
matches('result',/Target reached at R6 · 68 µs.*pass/);
matches('ledger',/F2.R6.A · v2.*F2.R6.B · v1.*gain 15%/);
matches('child',/R7 — absent/);
map.cut.change(1);assert.equal(map.pin.selectedIndex,0);map.launch.onclick();
matches('result',/Partial · budget_exhausted at R7 · 69 µs.*fail \(inherited\)/);
matches('metrics',/6 · 0 new calls.*1 · 2 site calls/);
map.cut.change(2);assert.equal(map.launch.disabled,true);map.launch.onclick();assert.equal(map.view.children.length,3);
map.cut.change(3);map.launch.onclick();matches('result',/Target reached at R6 · 68 µs.*pass/);
matches('ledger',/F4.R6.A · v1.*F4.R6.B · v1.*with override/);
map.view.change(0);matches('result',/Target reached at R7 · 69 µs.*fail/);assert.equal(map.parent.innerText,history);
map.reset.onclick();assert.equal(map.report.hidden,true);assert.equal(map.pin.children.length,1);
console.log('PASS fixture harness: 7 catalog kinds, draft isolation, scoped pin, 4 forks, locked terminal, ledger, parent integrity, review and reset');
