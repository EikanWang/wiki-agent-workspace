'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),crypto=require('node:crypto'),fs=require('node:fs'),path=require('node:path');
const corpus=require('../fixtures/wiki-corpus.json'), data=require('../fixtures/performance-observations.json');
const contract=fs.readFileSync(path.join(__dirname,'../reference/baseline/V13/contracts/Wiki.md'),'utf8');
test('Local source snapshots cover original and corrected releases exactly',()=>{
 const rows=[...corpus.initial,...corpus.correction];
 assert.equal(corpus.synthetic,true);
 assert.equal(new Set(rows.map(x=>x.path+'@'+x.revision)).size,4);
 for(const doc of rows){
   assert.ok(contract.includes(doc.text));
   assert.deepEqual(doc.rangeUtf8,[0,Buffer.byteLength(doc.text)]);
   assert.equal(doc.sha256,crypto.createHash('sha256').update(doc.text).digest('hex'));
 }
 assert.deepEqual(corpus.initial.map(d=>d.scope),['R2','R1']);
 assert.equal(corpus.initial[0].path,corpus.correction[0].path);
 assert.ok(corpus.correction[0].revision>corpus.initial[0].revision);
 assert.notEqual(corpus.initial[0].sha256,corpus.correction[0].sha256);
});
const median=a=>{assert.equal(a.length,3);assert.ok(a.every(x=>Number.isFinite(x)&&x>0));return [...a].sort((a,b)=>a-b)[1]};
const pass=(b,c,g,h)=>100*(b-c)>=3*b && 100*(h-g)<=2*g;
test('Independent arithmetic checks for native supply rows and phase separation',()=>{
 assert.equal(data.synthetic,true);
 const rows=data.measurements;
 assert.equal(new Set(rows.map(x=>x.id)).size,5);
 let last=rows[0];
 for(const tuple of data.providerObservations){
   assert.equal(last.commit,tuple.base);
   assert.ok(tuple.mergeSequence>tuple.checkSequence);
   const candidate=rows.find(x=>x.commit===tuple.head&&x.phase==='candidate');
   const merge=rows.find(x=>x.commit===tuple.mergeCommit&&x.phase==='merge');
   assert.notEqual(candidate.id,merge.id);
   for(const x of [candidate,merge])assert.ok(x.correct&&pass(median(last.T),median(x.T),median(last.G),median(x.G)));
   assert.equal(median(merge.T),last.commit==='b0'?76:69);
   last=merge;
 }
 assert.equal(median(rows[0].T)-median(last.T),31);
 assert.equal(pass(100,99,200,200),false);
 assert.equal(pass(100,97,200,204),true);
 assert.equal(pass(100,97,200,205),false);
 assert.deepEqual(data.profiles.map(p=>[p.commit,[...p.observations].sort((a,b)=>b.recoverableUs-a.recoverableUs)[0].key]),[['b0','spill'],['m1','sync']]);
});
