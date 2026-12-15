"""Boundary tests for the synthetic trace and single-run transaction fixture."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from example import fixture,query,export
from recovery import Conflict,apply,connect,head,history,inbox,recovery_plan,seed
from test_recovery import request


class TraceBoundaries(unittest.TestCase):
    def sample(self,**options):
        db=fixture(**options)
        self.addCleanup(db.close)
        return db

    def test_early_success_and_tie(self):
        for goal,n in [(120,1),(80,5),(76,6),(69,7)]:
            with self.subTest(goal=goal):
                db=self.sample(goal=goal)
                outcome=query(db,2,loop='L0',n=n)[0]
                self.assertEqual(outcome['effective'],'target_met')
                self.assertEqual(query(db,2,loop='L0',n=n+1),[])
                facts=json.loads(export(db)['event'][-1]['facts'])
                self.assertEqual(facts['resultRef'],'public:R'+str(n))
                self.assertEqual(facts['checks'],'failed' if n>=6 else 'skipped')

    def test_budget_denial_has_no_extra_round(self):
        for cap in (1,6,7):
            with self.subTest(cap=cap):
                db=self.sample(goal=68,outer_limit=cap)
                r=query(db,2,loop='L0',n=cap)[0]
                self.assertEqual([r[k] for k in ('requested','effective')],['repeat','budget_exhausted'])
                self.assertEqual(query(db,2,loop='L0',n=cap+1),[])
                self.assertEqual(json.loads(export(db)['event'][-1]['facts'])['execution'],'partial')

    def test_invalid_cuts_cannot_fall_through_to_latest(self):
        db=self.sample()
        for c in ('invalid','49',None,False,-1,50.0,2**63):
            with self.subTest(cut=c), self.assertRaises(ValueError):
                query(db,7,event='e50.1',cut=c)
        self.assertRaises(ValueError,query,db,0,event='e50.1')
        self.assertRaises(ValueError,query,db,7,event='e50.1',asOfCommit=49)
        self.assertRaises(ValueError,query,db,7,event='e50.1',ownerRun='other')
        self.assertEqual(query(db,7,event='e50.1',cut=49),[])

    def test_round_only_event_resolves_invocation_and_branch(self):
        db=self.sample()
        e,=query(db,7,event='e53.3',cut=53)
        self.assertEqual((e['round_id'],e['inv_id'],e['branch_ref']),('R7','root','main'))
        for row in db.execute("SELECT event_id,round_id FROM event WHERE op_id IS NULL AND round_id IS NOT NULL"):
            e,=query(db,7,event=row['event_id'])
            scope=query(db,1,round=row['round_id'])[-1]
            self.assertEqual((e['inv_id'],e['branch_ref']),(scope['inv_id'],scope['branch_ref']))

    def test_inputs_belong_to_operation_and_outputs_to_winning_attempt(self):
        db=self.sample()
        rows=query(db,6,op='check:R6.5',cut=50)
        self.assertEqual([(r['direction'],r['attempt_no']) for r in rows],
                         [('in',None),('in',None),('out',2),('out',2)])
        self.assertEqual(query(db,6,op='check:R6.5',cut=49),rows[:2])

    def test_reverse_cause_and_impossible_attempts_rejected(self):
        db=self.sample()
        for sql in [
         "INSERT INTO cause VALUES ('A','e50.1','e50.0','reverse')",
         "INSERT INTO event VALUES ('A','bad',50,10,'note','check:R6.5',2,'R6','{}')",
         "INSERT INTO event VALUES ('A','bad',46,10,'note','check:R6.5',2,'R6.5','{}')",
         "INSERT INTO attempt VALUES ('A','check:R6.5',3,50)",
         "INSERT INTO operation VALUES ('A','stray','I6','R6.5','probe','main','x','x',52)",
        ]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                db.execute(sql)

    def test_immutable_history_and_snapshot_ownership(self):
        db=self.sample()
        db.execute('BEGIN')
        before=export(db)
        self.assertTrue(db.in_transaction)
        for sql in [
         "UPDATE operation SET bound=3 WHERE op_id='check:R6.5'",
         "UPDATE loop_instance SET max_rounds=12 WHERE loop_id='L0'",
         "UPDATE round_close SET effective='repeat' WHERE round_id='R7'",
         "DELETE FROM derivation WHERE producer_op='check:R6.5'",
         "DELETE FROM cause WHERE after_id='e50.1'",
         "INSERT OR REPLACE INTO round_close SELECT * FROM round_close WHERE round_id='R7'",
        ]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                db.execute(sql)
        self.assertEqual(export(db),before)
        db.rollback()
        export(db)
        self.assertFalse(db.in_transaction)


class TransactionBoundaries(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)/'case.db'

    def sample(self,count=0,case='nested'):
        seed(self.path,case=case)
        db=connect(self.path)
        self.addCleanup(db.close)
        for cmd in history()[:count]:
            apply(db,cmd)
        return db

    def test_malformed_worker_tuple_never_spends_lease(self):
        db=self.sample(2)
        before=head(db)
        for bad in [dict(epoch=True),dict(attempt=1.0),dict(generation=True),
                    dict(expected=47.0),dict(actor='other'),dict(now=-1),dict(run_id='B')]:
            with self.subTest(overrides=bad), self.assertRaises(Conflict):
                apply(db,history()[2]|bad)
            self.assertEqual(head(db),before)
        self.assertEqual(apply(db,history()[2])['result'],62)

    def test_new_command_cannot_move_clock_back_but_receipt_replays(self):
        db=self.sample(4)
        before=head(db)
        self.assertRaises(Conflict,apply,db,history()[4]|dict(now=40))
        self.assertRaises(Conflict,recovery_plan,db,41)
        self.assertEqual(apply(db,history()[1])['seq'],47)
        self.assertEqual(before,head(db))

    def test_receipt_gate_and_seal_cannot_be_rewritten(self):
        db=self.sample(6)
        for sql in [
         "DELETE FROM command_receipt WHERE committed_seq=46",
         "DELETE FROM result_seal",
         "UPDATE pause_gate SET resolution=NULL,resolved_seq=NULL",
        ]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                db.execute(sql)
        self.assertEqual(apply(db,history()[5])['seq'],51)

    def test_new_writes_reject_inconsistent_head_before_dispatch(self):
        db=self.sample()
        db.execute("UPDATE rt_head SET seq=seq+1")
        before=head(db)
        self.assertRaises(Conflict,apply,db,request(db,'bind'))
        self.assertRaises(Conflict,recovery_plan,db,0)
        self.assertEqual(head(db),before)

    def test_future_delivery_cannot_win_early(self):
        db=self.sample(case='wait')
        apply(db,request(db,'wait_open',10))
        inbox(db,'arrival',98)
        self.assertRaises(Conflict,apply,db,request(db,'wait_resolve',90))
        self.assertRaises(Conflict,inbox,db,'older',90)
        self.assertEqual(apply(db,request(db,'wait_resolve',98))['result'],'matched')

    def test_scope_and_delivery_time_cannot_be_changed(self):
        db=self.sample(case='wait')
        apply(db,request(db,'wait_open'))
        inbox(db,'other',20,head_ref='h1')
        for sql in ["UPDATE wait_slot SET head_ref='h1'","UPDATE inbox SET committed_at=1","DELETE FROM inbox"]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                db.execute(sql)
        self.assertEqual(apply(db,request(db,'wait_resolve',100))['result'],'timeout')

    def test_intent_and_opaque_provider_reference_validation(self):
        db=self.sample(case='effect')
        apply(db,request(db,'prepare'))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE effect_intent SET request_digest='other'")
        apply(db,request(db,'arm_send'))
        receipt=dict(db.execute("SELECT * FROM effect_intent").fetchone())
        for bad in [True,1,{},'  ']:
            with self.subTest(bad=bad), self.assertRaises(Conflict):
                apply(db,request(db,'reconcile',receipt=receipt|dict(external_ref=bad)))
        self.assertEqual(recovery_plan(db,1),['reconcile_only'])


if __name__=='__main__':
    unittest.main(verbosity=2)
