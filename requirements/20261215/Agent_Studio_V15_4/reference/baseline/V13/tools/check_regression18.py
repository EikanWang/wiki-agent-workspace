"""Offline cross-store, migration and fixture regressions for the distributed starter."""
import csv
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

class StoreChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'new.sqlite3'
        self.current=store.initialize(self.path)['store']
        self.previous=store.initialize(self.folder/'old.sqlite3')['store']
        self.assertNotEqual(self.previous,self.current)

    def run_count(self):
        with store.connection(self.path) as db:
            return db.execute('SELECT count(*) FROM probe_run').fetchone()[0]

    def send(self,port,stores,path='/api/probes'):
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
        try:
            body=b'{"key":"first","value":7}' if path=='/api/probes' else None
            conn.putrequest('POST' if body else 'GET',path)
            if body:
                conn.putheader('Content-Type','application/json')
                conn.putheader('Content-Length',str(len(body)))
            for val in stores:
                conn.putheader('X-Studio-Store',val)
            conn.endheaders(body)
            res=conn.getresponse()
            return res.status,json.loads(res.read())
        finally:
            conn.close()

    def test_restart_same_origin_stale_store(self):
        with server(self.path) as port:
            self.assertEqual(self.send(port,[self.previous]),(409,{'error':'store_changed'}))
            self.assertEqual(self.run_count(),0)
            code,result=self.send(port,[self.current])
            self.assertEqual(code,202)
            path='/api/probes/'+result['id']
            self.assertEqual(self.send(port,[self.previous],path)[0],409)
            self.assertEqual(self.send(port,[self.current],path)[0],200)
            self.assertEqual(self.send(port,[]),(202,result))

    def test_duplicate_store_header(self):
        with server(self.path) as port:
            self.assertEqual(self.send(port,[self.current,self.current])[0],409)
            self.assertEqual(self.run_count(),0)

    def test_store_change_during_service(self):
        run=worker.enqueue('first',7,self.path)['id']
        for fn,args in [(worker.enqueue,('second',9)),(worker.tick,()),(worker.get_run,(run,)),(store.status,())]:
            with self.assertRaises(store.Invalid):
                fn(*args,path=self.path,expected_store=self.previous)
        self.assertEqual(self.run_count(),1)
        self.assertEqual(worker.get_run(run,self.path)['state'],'queued')

    def test_concurrent_idempotency_and_conflict(self):
        def submit(value):
            try:
                return worker.enqueue('same',value,self.path)['id']
            except worker.Conflict:
                return None
        with ThreadPoolExecutor(max_workers=4) as executor:
            ids=list(executor.map(submit,[7,9]*4))
        winning=set(ids)-{None}
        self.assertEqual(len(winning),1)
        self.assertEqual(ids.count(None),4)
        self.assertEqual(self.run_count(),1)
        worker.tick(self.path)
        self.assertEqual(len(worker.get_run(winning.pop(),self.path)['events']),2)

    def test_nul_suffix_in_persisted_key(self):
        worker.enqueue('first',7,self.path)
        with store.connection(self.path) as db:
            db.execute('UPDATE probe_run SET request_key=?',('ok\x00invalid',))
        with self.assertRaises(store.Invalid):
            store.status(self.path)

    def test_schema_after_extension(self):
        folder=self.folder/'migrations'
        shutil.copytree(store.MIGRATIONS,folder)
        (folder/'003_extra.sql').write_text('CREATE TABLE extra(id INTEGER PRIMARY KEY) STRICT;\nINSERT INTO extra VALUES(1);\n',encoding='utf8')
        self.assertEqual(store.migrate(self.path,folder)['applied'],1)
        self.assertEqual(store.migrate(self.path,folder)['applied'],0)
        with store.connection(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM extra').fetchone()[0],1)
            db.execute('DROP TABLE extra')
        with self.assertRaises(store.Invalid):
            store.migrate(self.path,folder)

    @unittest.skipUnless(shutil.which('node'),'optional Node.js form check')
    def test_stale_tab_disables_resubmission(self):
        code="""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const el={},requests=[];
const document={querySelector:s=>el[s]??={replaceChildren(){}}};
const sandbox={document,crypto:{randomUUID:()=>'token'},fetch:async(path,p)=>{
  if(path==='/health') return {ok:true,json:async()=>({store:'original',schema:2})};
  requests.push(p.headers['X-Studio-Store']);
  return {ok:false,json:async()=>({error:'store_changed'})};
}};
(async()=>{
  await vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),sandbox);
  el['#value'].valueAsNumber=7;
  await el.form.onsubmit({preventDefault(){}});
  await el.form.onsubmit({preventDefault(){}});
  assert.deepEqual(requests,['original']);
  assert.equal(el.button.disabled,true);
  assert.match(el['#log'].textContent,/Reload/);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(['node','-e',code],cwd=store.ROOT,check=True,timeout=10)

class VerifierChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        for name in ('acceptance','fixtures','contracts','tools'):
            shutil.copytree(ROOT/name,self.folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('Workcards.csv','Parallel_Delivery.md'):
            shutil.copy(ROOT/name,self.folder/name)

    def check(self,name,*args,ok=False):
        proc=subprocess.run([sys.executable,'-B','tools/'+name+'.py',*args],cwd=self.folder,
                            text=True,capture_output=True,timeout=10)
        self.assertEqual(proc.returncode==0,ok,proc.stderr or proc.stdout[:150])
        if not ok:
            self.assertIn('ValueError',proc.stderr)

    def tamper(self,name,key,ident,field):
        path=self.folder/'acceptance'/name
        with path.open(encoding='utf-8-sig',newline='') as handle:
            rows=list(csv.DictReader(handle))
        next(r for r in rows if r[key]==ident)[field]='M1. Invented scenario.'
        with path.open('w',encoding='utf-8-sig',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_false_conversion_scenario(self):
        self.check('check_conversion',ok=True)
        self.tamper('Cases.csv','case_id','WFA-01','scenario')
        self.tamper('Conversion_Evidence.csv','ID','WFA-01','Scenario')
        self.check('check_conversion')

    def test_false_pilot_scenario(self):
        self.check('check_pilot',ok=True)
        self.tamper('Cases.csv','case_id','EXT-01','scenario')
        self.tamper('M1_Evidence.csv','ID','EXT-01','Scenario')
        self.check('check_pilot')

    def test_duplicate_case_shadow(self):
        self.check('check_conversion',ok=True)
        path=self.folder/'acceptance/Cases.csv'
        with path.open(encoding='utf-8-sig',newline='') as f:
            row=next(csv.DictReader(f))
        with path.open('a',encoding='utf8',newline='') as f:
            csv.writer(f).writerow(row.values())
        self.check('check_conversion')

    def test_card_two_negative_examples(self):
        self.check('card_probe','W01',ok=True)
        path=self.folder/'fixtures/cards/W01.json'
        data=json.loads(path.read_text(encoding='utf8'))
        data['examples'][0]['response']={'error':'no success'}
        path.write_text(json.dumps(data),encoding='utf8')
        self.check('card_probe','W01')
        self.check('check_pilot')

    def test_duplicate_card_fields(self):
        self.check('card_probe','W01',ok=True)
        path=self.folder/'fixtures/cards/W01.json'
        data=path.read_text(encoding='utf8')
        path.write_text(data.replace('{','{"version":2,',1),encoding='utf8')
        self.check('card_probe','W01')

    def test_swapped_usage_labels(self):
        self.check('check_usage',ok=True)
        path=self.folder/'fixtures/usage.json'
        data=json.loads(path.read_text(encoding='utf8'))
        data[1]['case'],data[3]['case']=data[3]['case'],data[1]['case']
        path.write_text(json.dumps(data),encoding='utf8')
        self.check('check_usage')

if __name__=='__main__':
    sys.dont_write_bytecode=True
    with tempfile.TemporaryDirectory() as folder:
        repo=Path(folder)/'local'
        subprocess.run([sys.executable,'-B',str(ROOT/'bootstrap.py'),str(repo)],check=True,timeout=10,stdout=subprocess.DEVNULL)
        os.environ['STUDIO_DB']=str(repo/'var'/'m0.sqlite3')
        sys.path[:0]=[str(repo),str(repo/'tests')]
        from studio import store,worker
        from test_foundation import server
        unittest.main(verbosity=2)
