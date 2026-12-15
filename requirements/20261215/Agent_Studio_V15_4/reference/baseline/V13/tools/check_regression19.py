"""Offline M0 upgrade, receipt recovery and review-package regression checks."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

def bootstrap(repo):
    subprocess.run([sys.executable,'-B',str(ROOT/'bootstrap.py'),str(repo)],
                   check=True,stdout=subprocess.DEVNULL,timeout=10)

class LocalChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'store.sqlite3'

    def migrate(self,*scripts):
        dest=self.folder/'steps'
        shutil.copytree(store.MIGRATIONS,dest)
        for n,sql in enumerate(scripts,3):
            (dest/f'{n:03}_upgrade.sql').write_text(sql+'\n',encoding='utf8')
        return store.migrate(self.path,dest)

    def test_extra_queue_columns_on_live_history(self):
        repo=self.folder/'new app'
        bootstrap(repo)
        self.assertEqual(len([p for p in repo.rglob('*') if p.is_file()]),15)
        def run(*args):
            p=subprocess.run([sys.executable,'-B',*args],cwd=repo,env=dict(os.environ,STUDIO_DB=str(self.path)),
                             capture_output=True,text=True,timeout=10)
            self.assertEqual(p.returncode,0,p.stderr)
            return json.loads(p.stdout)
        first=run('manage.py','init')
        old=run('manage.py','enqueue','--key','a','--value','7')
        migration=repo/'db/migrations/003_labels.sql'
        migration.write_text(''.join('ALTER TABLE '+table+' ADD COLUMN label TEXT;\n'
                                    for table in ['probe_run','probe_job','probe_event']),encoding='utf8')
        updated=run('manage.py','init')
        self.assertEqual(updated,dict(first,schema=3))
        self.assertEqual(run('manage.py','enqueue','--key','a','--value','7'),old)
        new=run('manage.py','enqueue','--key','b','--value','8')
        self.assertEqual(run('-c','from studio import worker; print(int(worker.tick())+int(worker.tick()))'),2)
        for rid,result in [(old,8),(new,9)]:
            saved=run('manage.py','read',rid['id'])
            self.assertEqual(saved['result'],result)
            self.assertEqual([ev['seq'] for ev in saved['events']],[1,2])

    def test_extra_catalog_columns_on_new_install(self):
        repo=self.folder/'first install'
        bootstrap(repo)
        (repo/'db/migrations/003_labels.sql').write_text(''.join(
            'ALTER TABLE '+table+' ADD COLUMN label TEXT;\n'
            for table in ('installation','project','component_pin')),encoding='utf8')
        p=subprocess.run([sys.executable,'-B','manage.py','init'],cwd=repo,env=dict(os.environ,STUDIO_DB=str(self.path)),
                         capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['schema'],3)

    def test_group_rolls_back_valid_but_changed_receipt(self):
        original=store.initialize(self.path)
        rid=worker.enqueue('first',7,self.path)['id']
        worker.tick(self.path)
        prior=worker.get_run(rid,self.path)
        with self.assertRaises(store.Invalid):
            self.migrate('CREATE TABLE extra(seq INTEGER) STRICT;',
                         'UPDATE probe_run SET value=8,result=9;')
        self.assertEqual(store.status(self.path),original)
        self.assertEqual(worker.get_run(rid,self.path),prior)

    def test_group_rolls_back_lost_event(self):
        original=store.initialize(self.path)
        rid=worker.enqueue('first',7,self.path)['id']
        with self.assertRaises(store.Invalid):
            self.migrate('DELETE FROM probe_event;')
        self.assertEqual(store.status(self.path),original)
        self.assertTrue(worker.tick(self.path))
        self.assertEqual(worker.get_run(rid,self.path)['result'],8)

    def test_upgrade_cannot_reassign_store(self):
        old=store.initialize(self.path)
        with self.assertRaises(store.Invalid):
            self.migrate("UPDATE installation SET store_id='00000000000000000000000000000000';")
        self.assertEqual(store.status(self.path),old)

    def test_temporary_schema_cannot_advance_ledger(self):
        old=store.initialize(self.path)
        with self.assertRaises(store.Invalid):
            self.migrate('CREATE TEMP TABLE session_only(seq INTEGER) STRICT;')
        self.assertEqual(store.status(self.path),old)

    def test_foreign_metadata_before_wal(self):
        for marker in ('application_id','user_version'):
            path=self.folder/(marker+'.sqlite3')
            with store.connection(path,True) as db:
                db.execute('PRAGMA '+marker+'=41')
            initial=path.read_bytes()
            with self.assertRaises(store.Invalid):
                store.initialize(path)
            self.assertEqual(path.read_bytes(),initial)

    def test_committed_http_replay_after_restart(self):
        meta=store.initialize(self.path)
        body={'key':'saved-key','value':7}
        with server(self.path) as port:
            code,ack=request(port,'/api/probes',body)
            self.assertEqual(code,202)
        with server(self.path) as port:
            self.assertEqual(request(port,'/health'),(200,meta))
            self.assertEqual(request(port,'/api/probes',body),(code,ack))
            self.assertEqual(request(port,'/api/probes',dict(body,value=8))[0],409)
            run=await_result(port,ack['id'])
            self.assertEqual(run['result'],8)
            self.assertEqual(len(run['events']),2)
        with store.connection(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM probe_run').fetchone()[0],1)

    @unittest.skipUnless(shutil.which('node'),'optional Node.js status recovery check')
    def test_acknowledged_id_retries_read_only(self):
        self.form_test('submit')

    @unittest.skipUnless(shutil.which('node'),'optional Node.js status recovery check')
    def test_reloaded_tab_retries_read_only(self):
        self.form_test('reload')

    def form_test(self,mode):
        code="""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const reload=process.argv[1]==='reload',id='c'.repeat(32),el={};
let posts=0,reads=0;
const localStorage={getItem:()=>reload?id:null,setItem:()=>{}};
const document={querySelector:s=>el[s]??={replaceChildren(){}},createElement:()=>({})};
const reply=data=>({ok:true,json:async()=>data});
const sandbox={document,localStorage,crypto:{randomUUID:()=>'first'},fetch:async(path,p)=>{
  if(path==='/health')return reply({store:'original',schema:2});
  if(p?.method==='POST'){posts++;return reply({id})}
  assert.equal(path,'/api/probes/'+id);
  if(++reads===1)throw Error('poll interrupted');
  return reply({id,value:7,result:8,events:[{kind:'queued'},{kind:'completed'}],state:'completed'});
}};
(async()=>{
  await vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),sandbox);
  const submit=()=>el.form.onsubmit({preventDefault(){}});
  el['#value'].valueAsNumber=7;
  if(!reload)await submit();
  const retryLabel=el.button.textContent;
  await submit();
  assert.equal(posts,reload?0:1);
  assert.equal(retryLabel,'Retry status');
  assert.equal(reads,2);
  assert.equal(el['#result'].textContent,8);
  assert.equal(el.button.textContent,'Run probe');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        proc=subprocess.run(['node','-e',code,mode],cwd=store.ROOT,capture_output=True,text=True,timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)

class EvidenceChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        for name in ('acceptance','contracts','fixtures','tools'):
            shutil.copytree(ROOT/name,self.folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('Parallel_Delivery.md','Workcards.csv'):
            shutil.copy(ROOT/name,self.folder/name)

    def check(self,name,ok=False):
        proc=subprocess.run([sys.executable,'-B','tools/'+name+'.py'],cwd=self.folder,
                             capture_output=True,text=True,timeout=10)
        self.assertEqual(proc.returncode==0,ok,proc.stderr or proc.stdout[:100])
        if not ok:
            self.assertIn('ValueError',proc.stderr)

    def edit(self,name,key,ident,**changes):
        path=self.folder/'acceptance'/name
        with path.open(encoding='utf-8-sig',newline='') as handle:
            rows=list(csv.DictReader(handle))
        next(r for r in rows if r[key]==ident).update(changes)
        with path.open('w',encoding='utf-8-sig',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_same_wrong_module_in_both_tables(self):
        self.check('check_conversion',ok=True)
        self.edit('Cases.csv','case_id','WFA-01',module='04-Data')
        self.edit('Conversion_Evidence.csv','ID','WFA-01',Module='04-Data')
        self.check('check_conversion')

    def test_swapped_pilot_member_in_both_tables(self):
        self.check('check_pilot',ok=True)
        path=self.folder/'acceptance/M1.txt'
        path.write_text(path.read_text(encoding='utf8').replace('LIB-04','LIB-03'),encoding='utf8')
        with (path.parent/'Cases.csv').open(encoding='utf-8-sig',newline='') as handle:
            replacement=next(r for r in csv.DictReader(handle) if r['case_id']=='LIB-03')
        self.edit('M1_Evidence.csv','ID','LIB-04',ID='LIB-03',Scenario=replacement['scenario'])
        self.check('check_pilot')

    def test_numeric_type_in_legacy_projection(self):
        self.check('check_conversion',ok=True)
        path=self.folder/'fixtures/graphs/wiki-evidence-review.json'
        export=json.loads(path.read_text(encoding='utf8'))
        loop=export['nodes']['review_loop']
        loop['maxIterations']=float(loop['maxIterations'])
        path.write_text(json.dumps(export),encoding='utf8')
        self.check('check_conversion')

    def test_only_agent_can_be_wrapped(self):
        self.check('check_conversion',ok=True)
        for name,node in [('graphs/candidate','analyze'),('conversion/child','work')]:
            path=self.folder/('fixtures/'+name+'.json')
            graph=json.loads(path.read_text(encoding='utf8'))
            graph['nodes'][node]['kind']='task'
            path.write_text(json.dumps(graph),encoding='utf8')
        self.check('check_conversion')

if __name__=='__main__':
    sys.dont_write_bytecode=True
    with tempfile.TemporaryDirectory() as folder:
        repo=Path(folder)/'app'
        bootstrap(repo)
        os.environ['STUDIO_DB']=str(repo/'var'/'studio.sqlite3')
        sys.path[:0]=[str(repo),str(repo/'tests')]
        from studio import store,worker
        from test_foundation import server,request,await_result
        unittest.main(verbosity=2)
