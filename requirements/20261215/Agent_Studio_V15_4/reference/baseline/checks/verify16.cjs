
const fs=require('fs'),vm=require('vm'),read=n=>fs.readFileSync(n,'utf8'),assert=require('assert');
const code=read('../pages/guide.js');
const mock={},el=id=>mock[id]??={setAttribute(){},querySelector:()=>null,style:{},checked:true,value:''};
const dom={getElementById:id=>id==='nval'&&!(el('aux').innerHTML||'').includes('id="nval"')?null:el(id),
querySelectorAll:()=>[{dataset:{bit:0}},{dataset:{bit:1}}],body:{dataset:{page:'D01'},classList:{remove(){}}},addEventListener(){}};
let sandbox={TextEncoder,console,document:dom,window:{addEventListener(){},scrollTo(){}},location:{hash:''},assert};
vm.runInNewContext(read('../pages/data.js')+code.slice(0,code.lastIndexOf('render()\n})();'))+`
let count=0, states=0;
for(const v of all){
 location.hash='#'+v.id; render();count++;
 assert($('main').innerHTML.includes(v.id));
 if(v.question)assert($('main').innerHTML.includes(esc(v.question)));
 for(let j=0;j<lab.choices.length;j++){
   choose(j);
   for(const n of number==null?[null]:[number,sliders[lab.key][1],sliders[lab.key][2]]){
    number=n;focus=1;paint();const r=result();
    if(/undefined|NaN/.test($('trace').innerHTML+' '+$('note').textContent))throw Error(v.id+' '+j);
    assert(r.path.length===3&&r.path.every(Boolean)&&r.note.length>5,v.id);
    states++;
   }
 }
}
function check(id,i,word){location.hash='#'+id;render();choose(i);assert($('trace').innerHTML.includes(word),id+' '+word)}
check('D10',0,'Exit at 6');check('D10',1,'Exit at 7');check('D13',1,'Step 1 selected');check('D14',2,'Audit flow v1');check('D23',2,'Both supported');check('D27',1,'Gain 5%');check('D28',0,'Assertion failed');check('D28',2,'Completed');check('R19-07',1,'Partial');check('R19-06',0,'Completed');
console.log(count,states,'entries and scenario render checks passed');
})();`,sandbox);
for(const file of ['../pages/Studio.html','../index.html']){
 const scripts=[...read(file).matchAll(/<script>([\s\S]*?)<\/script>/g)];for(const [,src] of scripts)new vm.Script(src);
 console.log(file,scripts.length,'scripts compiled');
}

