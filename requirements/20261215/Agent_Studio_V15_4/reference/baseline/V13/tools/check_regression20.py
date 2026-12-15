"""Run offline checks on disposable work trees, stores and package copies."""
import csv
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

def command(folder,*args,**kwargs):
    return subprocess.run([sys.executable,'-B',*args],cwd=folder,timeout=15,
                          capture_output=True,text=True,**kwargs)

class MigrationChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.db=self.folder/'external store'/'probe 20.sqlite3'
        self.steps=self.folder/'steps'
        shutil.copytree(store.MIGRATIONS,self.steps)

    def reject(self,sql,fresh=False):
        (self.steps/'003_group.sql').write_text('CREATE TABLE extra(n INTEGER) STRICT;\n',encoding='utf8')
        step=self.steps/'004_incompatible.sql'
        step.write_text(sql+'\n',encoding='utf8')
        with self.assertRaises((sqlite3.DatabaseError,store.Invalid)):
            store.migrate(self.db,self.steps)
        with store.connection(self.db) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='extra'").fetchone())
            if fresh:
                self.assertEqual(store.catalog(db),())
            else:
                self.assertEqual(store.current(db,store.plan()),2)
        # The same group must accept corrected SQL, leaving no synthetic work.
        step.write_text('ALTER TABLE probe_job ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;\n',encoding='utf8')
        self.assertEqual(store.migrate(self.db,self.steps),dict(version=4,applied=4 if fresh else 2))
        with store.connection(self.db) as db:
            self.assertEqual(store.current(db,store.plan(self.steps)),4)

    def test_fresh_partial_seed_cannot_commit(self):
        self.reject("INSERT INTO project(project_id,name) VALUES('other','Future');",fresh=True)
        with store.connection(self.db) as db:
            self.assertFalse(store.has_seed_data(db))

    def test_unseeded_installation_can_still_be_seeded(self):
        store.migrate(self.db)
        self.reject('ALTER TABLE installation ADD COLUMN region TEXT NOT NULL;')
        with store.connection(self.db) as db:
            self.assertFalse(store.has_seed_data(db))

    def test_seeded_queue_requires_writable_job(self):
        store.initialize(self.db)
        self.reject('ALTER TABLE probe_job ADD COLUMN priority INTEGER NOT NULL;')
        with store.connection(self.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM probe_run').fetchone()[0],0)

    def test_queued_job_can_receive_a_second_event(self):
        store.initialize(self.db)
        rid=worker.enqueue('old',7,self.db)['id']
        self.reject('CREATE UNIQUE INDEX one_event ON probe_event(run_id);')
        with store.connection(self.db) as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT run_id,state FROM probe_job')],[(rid,'ready')])

    def test_worker_can_select_from_rebuilt_queue(self):
        store.initialize(self.db)
        rid=worker.enqueue('pending',1,self.db)['id']
        self.reject("""CREATE TABLE compact(run_id TEXT PRIMARY KEY REFERENCES probe_run, state TEXT NOT NULL CHECK(state IN ('ready','done'))) STRICT, WITHOUT ROWID;
INSERT INTO compact SELECT * FROM probe_job;
DROP TABLE probe_job;
ALTER TABLE compact RENAME TO probe_job;
CREATE INDEX probe_ready ON probe_job(state);""")
        with store.connection(self.db) as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT run_id,state FROM probe_job')],[(rid,'ready')])

    def test_populated_upgrade_preserves_queue_capacity(self):
        store.initialize(self.db)
        rid=worker.enqueue('old',7,self.db)['id']
        worker.tick(self.db)
        self.reject('CREATE UNIQUE INDEX one_job_per_state ON probe_job(state);')
        with store.connection(self.db) as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT id,result FROM probe_run')],[(rid,8)])

    def test_documented_backup_cold_reopen_and_no_overwrite(self):
        repo=self.folder/'docs app'
        command(self.folder,ROOT/'bootstrap.py',repo,check=True)
        store.initialize(self.db)
        rid=worker.enqueue('first',7,self.db)['id']
        worker.tick(self.db)
        before=worker.get_run(rid,self.db)
        text=(ROOT/'Greenfield.md').read_text(encoding='utf8')
        code=text.split("### Back up, restore and diagnose",1)[1].split("python3 - <<'PY'\n",1)[1].split("\nPY\n",1)[0]
        def backup():
            return command(repo,'-',input=code,env=dict(os.environ,STUDIO_DB=str(self.db)))
        done=backup()
        self.assertEqual(done.returncode,0,done.stderr)
        dest=repo/'var/backup-001.sqlite3'
        copy=self.folder/'cold copy.sqlite3'
        shutil.copyfile(dest,copy)
        self.assertEqual(store.status(copy),store.status(self.db))
        self.assertEqual(worker.get_run(rid,copy),before)
        worker.enqueue('later',8,self.db)
        original=dest.read_bytes()
        again=backup()
        self.assertNotEqual(again.returncode,0)
        self.assertIn('FileExistsError',again.stderr)
        self.assertEqual(dest.read_bytes(),original)

@unittest.skipUnless(shutil.which('node'),'Node.js required for form checks')
class FormChecks(unittest.TestCase):
    def form(self,mode):
        code="""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const stale=process.argv[1]==='stale',id='a'.repeat(32),newer='b'.repeat(32),el={};
let saved=stale?id:null,posts=0;
const localStorage={getItem:()=>saved,setItem:()=>{throw Error('storage unavailable')},removeItem:()=>saved=null};
const document={querySelector:s=>el[s]??={replaceChildren(){}},createElement:()=>({})};
const reply=(data,status=200)=>({ok:status===200,status,json:async()=>data});
const sandbox={document,localStorage,crypto:{randomUUID:()=>'key'},fetch:async(path,p)=>{
  if(path==='/health')return reply({store:'original',schema:2});
  if(p?.method==='POST'){posts++;return reply({id})}
  assert.equal(path,'/api/probes/'+id);
  if(stale){saved=newer;return reply({error:'missing'},404)}
  throw Error('read interrupted');
}};
(async()=>{
  await vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),sandbox);
  if(stale){
    assert.equal(saved,newer);
    assert.equal(posts,0);
    assert.equal(el.button.textContent,'Run probe');
  }else{
    el['#value'].valueAsNumber=7;
    await el.form.onsubmit({preventDefault(){}});
    assert.equal(posts,1);
    assert.equal(el.button.textContent,'Retry status');
    assert.ok(el['#log'].textContent.includes(id));
    assert.ok(el['#log'].textContent.includes('read interrupted'));
  }
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        proc=subprocess.run(['node','-e',code,mode],cwd=store.ROOT,capture_output=True,text=True,timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)

    def test_poll_failure_displays_acknowledged_id_without_storage(self):
        self.form('offline')

    def test_missing_run_does_not_forget_another_tabs_newer_id(self):
        self.form('stale')

class PackageChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        for name in ('acceptance','contracts','fixtures','tools'):
            shutil.copytree(ROOT/name,self.folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('Parallel_Delivery.md','Workcards.csv'):
            shutil.copy(ROOT/name,self.folder/name)
        proc=command(self.folder,'tools/check_pilot.py')
        self.assertEqual(proc.returncode,0,proc.stderr)

    def reject(self):
        proc=command(self.folder,'tools/check_pilot.py')
        self.assertNotEqual(proc.returncode,0)
        self.assertIn('ValueError',proc.stderr)

    def test_missing_workcard_acceptance(self):
        roster=self.folder/'Workcards.csv'
        with roster.open(encoding='utf-8-sig',newline='') as handle:
            rows=list(csv.DictReader(handle))
        rows[0]['Independent acceptance']='  '
        with roster.open('w',encoding='utf-8-sig',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        self.reject()

    def test_duplicate_gate_source(self):
        path=self.folder/'Parallel_Delivery.md'
        line=next(x for x in path.read_text(encoding='utf8').splitlines() if x.startswith('| G6 /'))
        with path.open('a',encoding='utf8') as out:
            out.write('\n'+line+'\n')
        self.reject()

    def test_duplicate_case_source(self):
        path=self.folder/'acceptance/Architecture.md'
        line=next(x for x in path.read_text(encoding='utf8').splitlines() if x.startswith('| EXT-01 |'))
        with path.open('a',encoding='utf8') as out:
            out.write('\n'+line+'\n')
        self.reject()

class FixtureChecks(unittest.TestCase):
    def setUp(self):
        self.old=conversion.obj('graphs/candidate.json')
        self.parent,self.child,self.binding=[conversion.obj('conversion/'+name+'.json')
                                             for name in ('parent','child','binding')]
        self.validate()

    def validate(self):
        conversion.validate(self.old,self.parent,self.child,self.binding)

    def test_skip_original_entry_in_both_callers(self):
        self.old['entry']=self.parent['entry']='implement'
        with self.assertRaises(ValueError):
            self.validate()

    def test_swap_same_type_inputs_in_both_callers(self):
        for graph in (self.old,self.parent):
            ports=graph['nodes']['analyze']['in']
            ports['attempt'],ports['outerRound']=ports['outerRound'],ports['attempt']
        with self.assertRaises(ValueError):
            self.validate()

    def test_bad_type_propagated_into_child(self):
        self.old['data']['plan']['type']=self.parent['data']['plan']['type']='PatchRef'
        for name in ('internalPlan','sealedPlan'):
            self.child['data'][name]['type']='PatchRef'
        with self.assertRaises(ValueError):
            self.validate()

    def test_adapter_must_return_json_array(self):
        adapter=lambda req:card_probe.reply('W17',req)
        card_probe.verify('W17',adapter)
        def invalid(req):
            result=adapter(req)
            if 'absent' in result:
                result['absent']=tuple(result['absent'])
            return result
        with self.assertRaises(ValueError):
            card_probe.verify('W17',invalid)

    def test_unpaired_surrogate_cannot_reach_adapter(self):
        self.assertEqual(strict_json(r'"\ud83d\ude00"'),'\U0001f600')
        with self.assertRaises(ValueError):
            strict_json(r'"\ud83d"')

if __name__=='__main__':
    sys.dont_write_bytecode=True
    with tempfile.TemporaryDirectory() as folder:
        repo=Path(folder)/'app'
        command(folder,ROOT/'bootstrap.py',repo,check=True)
        os.environ['STUDIO_DB']=str(repo/'var/studio.sqlite3')
        sys.path.insert(0,str(repo))
        from studio import store,worker
        import card_probe,check_conversion as conversion
        from fixture_checks import strict_json
        unittest.main(verbosity=2)
