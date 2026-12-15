"""T14 fault, arm isolation and concurrency checks for the two-arm demonstration."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from recovery import apply, connect, head, seed, Conflict
from test_recovery import request, killed

class Join(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'join.sqlite'
        seed(self.path,'join')
        self.db = connect(self.path)
        self.addCleanup(lambda: self.db.close())
    def do(self, action, **fields):
        return apply(self.db,request(self.db,'fork_'+action,fork='F',**fields))
    def scalar(self,sql):
        return self.db.execute(sql).fetchone()[0]
    def arrive(self,arm):
        return self.do('arrive',arm=arm,result=True)
    def reopen(self):
        self.db.close()
        self.db=connect(self.path)
    def joined(self):
        self.assertEqual(self.scalar("SELECT count(*) FROM arm_arrival"),2)
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE work_id='successor' AND state='ready'"),1)
        self.assertEqual(self.scalar("SELECT count(*) FROM cause WHERE relation='join'"),2)
        self.assertEqual(json.loads(self.scalar("SELECT payload_json FROM value_version WHERE version_id='join.arms'")),['correctness','benchmark'])
        self.assertEqual(self.scalar("SELECT count(*) FROM input_edge WHERE consumer_op='join'"),2)
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_arm_hold_and_order(self):
        self.do('open',hold='correctness')
        self.arrive('benchmark')
        self.reopen()
        self.assertEqual(head(self.db)['status'],'waiting')
        with self.assertRaises(Conflict):
            self.arrive('correctness')
        self.assertEqual(self.scalar("SELECT count(*) FROM operation WHERE op_id='join'"),0)
        self.do('unhold',arm='correctness')
        self.arrive('correctness')
        self.joined()
    def test_duplicate_and_wrong_scope(self):
        self.do('open')
        self.arrive('benchmark')
        self.assertEqual(self.arrive('benchmark')['result'],'duplicate')
        original=head(self.db)
        with self.assertRaises(Conflict):
            self.do('arrive',arm='benchmark',result=False)
        with self.assertRaises(Conflict):
            apply(self.db,request(self.db,'fork_arrive',fork='other',arm='correctness',result=True))
        self.assertEqual(head(self.db),original)
        self.arrive('correctness')
        self.arrive('benchmark')
        self.joined()
    def test_final_arrival_process_exit_and_receipt(self):
        self.do('open')
        self.arrive('correctness')
        cmd=request(self.db,'fork_arrive',fork='F',arm='benchmark',result=True)
        killed(self.path,cmd,'last_arrival')
        self.reopen()
        self.assertEqual(self.scalar('SELECT count(*) FROM arm_arrival'),1)
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE work_id='successor'"),0)
        killed(self.path,cmd,'after_commit')
        self.reopen()
        self.assertEqual(apply(self.db,cmd)['result'],'joined')
        self.joined()
    def test_concurrent_final_arrival(self):
        self.do('open')
        self.arrive('correctness')
        cmd=request(self.db,'fork_arrive',fork='F',arm='benchmark',result=True)
        ready=threading.Barrier(2)
        def finish(index):
            db=connect(self.path)
            try:
                ready.wait(timeout=5)
                return apply(db,dict(cmd,id='finish-'+str(index)))['result']
            except Conflict as error:
                return str(error)
            finally:
                db.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(finish,[0,1]),['joined','stale head'])
        self.joined()
    def test_failed_arm_fences_late_work(self):
        self.do('open')
        late=request(self.db,'fork_arrive',fork='F',arm='benchmark',result=True)
        late['id']='late'
        self.do('fail',arm='correctness')
        self.reopen()
        with self.assertRaises(Conflict):
            apply(self.db,late)
        self.assertEqual(head(self.db)['status'],'failed')
        self.assertEqual(head(self.db)['generation'],2)
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE work_id='successor'"),0)
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE state='fenced'"),2)

