"""Regression tests for historical cuts, durable decisions and fork evidence."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from example import fixture, query
from recovery import apply, connect, Conflict, head, history, inbox, recovery_plan, seed
from test_recovery import request


class History(unittest.TestCase):
    def setUp(self):
        self.db=fixture()
        self.addCleanup(self.db.close)

    def rejected(self,sql):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql)

    def test_past_read_set_is_closed(self):
        self.rejected("INSERT INTO input_edge VALUES ('A','check:R6.5','late',0,'initial','read','identity@1',46)")

    def test_ancestor_cannot_be_added_to_rejected_sample(self):
        self.rejected("INSERT INTO derivation VALUES('A','check:R6.1','verified','sample',0,'check@1')")

    def test_past_output_set_is_closed(self):
        self.rejected("INSERT INTO value_version VALUES('A','late','x','check:R6.5','late','Bool',NULL,'workflow','true','x',50)")

    def test_event_append_order_and_terminality(self):
        for seq,ordinal in ((46,2),(59,4),(60,0)):
            with self.subTest(seq=seq):
                self.rejected(f"INSERT INTO event VALUES('A','late',{seq},{ordinal},'note',NULL,NULL,NULL,'{{}}')")

    def test_cannot_invent_past_control_edge(self):
        self.rejected("INSERT INTO cause VALUES('A','e1.0','e50.1','fork')")

    def test_call_cannot_precede_binding(self):
        self.rejected("INSERT INTO invocation VALUES('A','ghost','worker','check:R6.5',1)")

    def test_cross_invocation_parent_is_the_call_site(self):
        self.rejected("INSERT INTO loop_instance VALUES('A','ghost','root','probe','R6.5','main','ghost',1,47)")


class Durable(unittest.TestCase):
    def start(self,n=0,case='nested'):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'test.db'
        seed(self.path,case)
        self.db=connect(self.path)
        self.addCleanup(self.db.close)
        for cmd in history()[:n]:
            apply(self.db,cmd)

    def test_spent_resume_cannot_dispatch_another_try(self):
        self.start(3)
        h=head(self.db)
        for override in ({'actor':'debugger','token':'gate-before'},{'actor':'debugger'},{'token':'gate-before'}):
            with self.subTest(override=override), self.assertRaises(Conflict):
                apply(self.db,history()[3]|override)
        self.assertEqual(head(self.db),h)
        self.assertEqual(apply(self.db,history()[1])['seq'],47)
        self.assertEqual(apply(self.db,history()[3])['result']['attempt'],2)

    def test_ill_typed_resume_token_is_a_domain_conflict(self):
        self.start(1)
        self.assertRaises(Conflict,apply,self.db,history()[1]|dict(token=[]))
        self.assertEqual(recovery_plan(self.db,2),['keep_pause:check'])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE pause_gate SET resolution='resumed',resolved_seq=46")

    def test_seal_cannot_be_consumed_outside_transition(self):
        self.start(6)
        for seq in (51,52):
            with self.subTest(seq=seq),self.assertRaises(sqlite3.IntegrityError):
                self.db.execute('UPDATE result_seal SET consumed_seq=?',(seq,))
        self.assertEqual(apply(self.db,history()[6])['seq'],52)

    def test_cannot_backfill_second_response(self):
        self.start(2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO event VALUES('A','injected',47,1,'note',NULL,NULL,NULL,'{}')")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("""INSERT INTO command_receipt SELECT run_id,actor,'forged',request_digest,
                            committed_seq,response_json FROM command_receipt WHERE committed_seq=46""")

    def test_delivery_advances_clock_for_new_commands_and_advice(self):
        self.start(case='wait')
        cmd=request(self.db,'wait_open',0)
        original=apply(self.db,cmd)
        inbox(self.db,'unrelated',105,head_ref='other')
        self.assertRaises(Conflict,recovery_plan,self.db,100)
        self.assertRaises(Conflict,apply,self.db,request(self.db,'wait_resolve',100))
        self.assertEqual(apply(self.db,cmd),original)
        self.assertEqual(apply(self.db,request(self.db,'wait_resolve',105))['result'],'timeout')

    def test_open_wait_cannot_be_retargeted_by_resolution(self):
        self.start(case='wait')
        apply(self.db,request(self.db,'wait_open'))
        key=inbox(self.db,'foreign',1,head_ref='other')
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE wait_slot SET state='matched',delivery_order=?,resolved_seq=3",(key,))

    def fork(self):
        self.start(case='join')
        apply(self.db,request(self.db,'fork_open',fork='F'))
        apply(self.db,request(self.db,'fork_arrive',fork='F',arm='benchmark',result=False))

    def test_completed_arm_cannot_be_rewritten(self):
        self.fork()
        for sql in ("UPDATE arm_arrival SET result_version='external.arms'","DELETE FROM arm_arrival",
                    "INSERT INTO arm_arrival SELECT run_id,fork_id,'correctness',result_version,event_id FROM arm_arrival"):
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql)

    def test_join_lineage_survives_restart_and_respects_cut(self):
        self.fork()
        with closing(connect(self.path)) as db:
            self.assertEqual(recovery_plan(db,1),['dispatch:correctness'])
            r=apply(db,request(db,'fork_arrive',1,fork='F',arm='correctness',result=True))
            self.assertFalse(query(db,3,v='join.arms',cut=r['seq']-1))
            self.assertEqual({x['version_id']:x['payload_json'] for x in query(db,3,v='join.arms',cut=r['seq'])},
                             {'benchmark.ok':'false','correctness.ok':'true','join.arms':'["correctness","benchmark"]'})


if __name__=='__main__':
    unittest.main()
