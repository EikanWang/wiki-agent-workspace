"""Extra M0 and local recovery regressions. Use disposable stores and loopback only."""
from pathlib import Path
import http.client
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class FoundationChecks(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'test.sqlite3'

    def sql(self,statement):
        with store.connection(self.path) as db:
            return [tuple(r) for r in db.execute(statement)]

    def test_unrelated_ledger_is_not_adopted(self):
        with store.connection(self.path,True) as db:
            db.execute("CREATE TABLE unrelated(x)")
            db.execute("CREATE TABLE schema_migration(version,name,digest)")
        before=self.path.read_bytes()
        with self.assertRaises(store.Invalid):
            store.initialize(self.path)
        self.assertEqual(self.path.read_bytes(),before)

    def test_seed_types_and_duplicates(self):
        before=store.SEED.read_text(encoding='utf-8')
        try:
            for replacement in ['true','1.0','0,"delta":1']:
                with self.subTest(replacement=replacement):
                    changed=before.replace('"delta":1','"delta":'+replacement)
                    self.assertNotEqual(before,changed)
                    store.SEED.write_text(changed,encoding='utf-8')
                    with self.assertRaises(store.Invalid):
                        store.initialize(self.path)
                    self.assertEqual(self.sql('SELECT * FROM installation'),[])
        finally:
            store.SEED.write_text(before,encoding='utf-8')
        self.assertEqual(store.initialize(self.path),store.status(self.path))

    def test_missing_or_conflicting_seed_stays_unchanged(self):
        base=self.path
        for i,query in enumerate(["DELETE FROM installation","DELETE FROM component_pin",
             "UPDATE installation SET store_id='bad'","UPDATE project SET name='Other'"]):
            with self.subTest(query=query):
                self.path=base.with_name(str(i))
                store.initialize(self.path)
                self.sql(query)
                def snapshot():
                    return [self.sql('SELECT * FROM '+name) for name in ('installation','component_pin','project')]
                before=snapshot()
                with self.assertRaises(store.Invalid):
                    store.status(self.path)
                with self.assertRaises(store.Invalid):
                    store.initialize(self.path)
                self.assertEqual(snapshot(),before)

    def test_missing_table_is_not_ready(self):
        store.initialize(self.path)
        self.sql('DROP TABLE probe_event')
        with self.assertRaises(store.Invalid):
            store.status(self.path)
        with self.assertRaises(store.Invalid):
            store.migrate(self.path)

    def test_probe_consistency_and_retry(self):
        base=self.path
        for i,query in enumerate(["DELETE FROM probe_job","DELETE FROM probe_event WHERE seq=1",
             "UPDATE probe_run SET result=123","UPDATE probe_job SET state='ready'",
             "UPDATE probe_event SET kind='other' WHERE seq=2","UPDATE probe_run SET digest='other'",
             "INSERT INTO probe_event SELECT id,3,'completed' FROM probe_run"]):
            with self.subTest(query=query):
                self.path=base.with_name(str(i))
                store.initialize(self.path)
                ack=worker.enqueue('abc-_9',5,self.path)
                self.assertTrue(worker.tick(self.path))
                self.assertEqual(worker.enqueue('abc-_9',5,self.path),ack)
                self.assertEqual(worker.get_run(ack['id'],self.path)['result'],6)
                self.sql(query)
                with self.assertRaises(store.Invalid):
                    store.status(self.path)
                with self.assertRaises(store.Invalid):
                    worker.enqueue('abc-_9',5,self.path)
                with self.assertRaises(store.Invalid):
                    worker.get_run(ack['id'],self.path)

    def test_lost_queue_event_prevents_completion(self):
        store.initialize(self.path)
        worker.enqueue('key',7,self.path)
        self.sql('DELETE FROM probe_event')
        with self.assertRaises(store.Invalid):
            worker.tick(self.path)
        self.assertEqual(self.sql('SELECT state,result FROM probe_run'),[('queued',None)])

    def test_http_bad_fields_vs_store_failure(self):
        store.initialize(self.path)
        with server(self.path) as port:
            def post(data):
                conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
                try:
                    conn.request('POST','/api/probes',data,{'Content-Type':'application/json'})
                    response=conn.getresponse()
                    response.read()
                    return response.status
                finally:
                    conn.close()
            self.assertEqual(post('{"key":"key","value":2,"value":1}'),400)
            self.assertEqual(post('{"key":"key","value":true}'),400)
            self.sql("UPDATE component_pin SET digest='changed'")
            self.assertEqual(post('{"key":"key","value":1}'),503)
            self.assertEqual(self.sql("SELECT count(*) FROM probe_run"),[(0,)])

    def test_recovery_respects_held_arms(self):
        recovery.seed(self.path,'join')
        db=recovery.connect(self.path)
        try:
            def tell(action,**kw):
                return recovery.apply(db,request(db,'fork_'+action,fork='F',**kw))
            with self.assertRaises(recovery.Conflict):
                tell('open',hold='other')
            tell('open',hold='benchmark')
            self.assertCountEqual(recovery.recovery_plan(db,1),['dispatch:correctness','keep_held:benchmark'])
            tell('arrive',arm='correctness',result=True)
            db.close()
            db=recovery.connect(self.path)
            before=recovery.head(db)
            self.assertEqual(recovery.recovery_plan(db,999),['keep_held:benchmark'])
            self.assertEqual(recovery.head(db),before)
            tell('unhold',arm='benchmark')
            self.assertEqual(tell('arrive',arm='benchmark',result=True)['result'],'joined')
        finally:
            db.close()

    def test_local_provider_replay_and_conflict(self):
        self.assertIsNone(recovery.lookup(self.path))
        self.assertFalse(self.path.exists())
        msg=dict(provider='fixture',account='team',intent_key='intent-A-create',
                 request_digest=recovery.digest({'change':'patch-41'}))
        first=recovery.provider_once(self.path,msg)
        self.assertEqual(first,'fixture/pr/41')
        self.assertEqual(recovery.provider_once(self.path,msg),first)
        with self.assertRaises(recovery.Conflict):
            recovery.provider_once(self.path,msg|{'request_digest':'other'})
        self.assertEqual(recovery.lookup(self.path),msg|{'external_ref':first})
        self.assertEqual(self.sql('SELECT count(*) FROM receipts'),[(1,)])

if __name__=='__main__':
    sys.dont_write_bytecode=True
    with tempfile.TemporaryDirectory() as directory:
        repo=Path(directory)/'new project'
        subprocess.run([sys.executable,'-B',str(ROOT/'bootstrap.py'),str(repo)],
                       check=True,timeout=20,stdout=subprocess.DEVNULL)
        os.environ['STUDIO_DB']=str(repo/'var'/'test.sqlite3')
        os.environ['PYTHONDONTWRITEBYTECODE']='1'
        sys.path[:0]=[str(repo),str(repo/'tests'),str(ROOT/'reference')]
        from studio import store, worker
        from test_foundation import server
        import recovery
        from test_recovery import request
        unittest.main(verbosity=2)
