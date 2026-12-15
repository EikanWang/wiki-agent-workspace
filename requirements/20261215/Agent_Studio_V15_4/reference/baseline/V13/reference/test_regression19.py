"""Cross-scope bindings, fixed cuts, fixture rights and recoverable commands."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import recovery
from example import fixture, query
from recovery import Conflict, apply, connect, head, history, inbox, recovery_plan, seed
from test_recovery import request


class Scope(unittest.TestCase):
    def setUp(self):
        self.db=fixture(stop_at_sample=True)
        self.addCleanup(self.db.close)

    def test_future_cut_cannot_slide_forward(self):
        self.assertRaises(ValueError,query,self.db,6,op='check:R6.5',cut=46)
        self.assertEqual(query(self.db,6,op='check:R6.5',cut=45),[])

    def test_parent_cannot_close_while_child_is_open(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO round_close VALUES('A','R6',45,'repeat','repeat','above_target',1)")

    def test_child_cannot_close_before_its_own_observation(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO round_close VALUES('A','R6.5',44,'accepted','accepted','gain_ok',0)")

    def test_call_cannot_import_an_unbound_parent_input(self):
        self.reject_edge('I6','R6.5','goal','call')

    def test_no_cross_scope_read_or_fabricated_return(self):
        for version,kind in [('sample:R6.5','read'),('sample:R6.5','return'),
                             ('verified:R6.4','return'),('verified:R5.1','return')]:
            with self.subTest(v=version,kind=kind):
                self.reject_edge('root','R6',version,kind)

    def test_feedback_must_come_from_previous_round_of_same_loop(self):
        self.reject_edge('I6','R6.5','verified:R6.1','carry')

    def reject_edge(self,inv,rid,source,kind):
        key=source+'-'+kind
        self.db.execute("INSERT INTO operation VALUES('A',?,?,?,'probe','main',?,'binding',45)",(key,inv,rid,key))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO input_edge VALUES('A',?,'in',0,?,?,'identity@1',45)",(key,source,kind))

    def test_closed_round_cannot_acquire_a_late_attempt(self):
        with closing(fixture()) as db:
            db.execute("INSERT INTO operation VALUES('A','late','I6','R6.5','probe','main','late','binding',47)")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO attempt VALUES('A','late',1,52)")

    def test_completed_caller_cannot_run_unscoped_child_work(self):
        with closing(fixture()) as db,self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO operation VALUES('A','orphan','I6',NULL,'probe','main','late','binding',53)")


class Durable(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)/'case.sqlite'

    def start(self,n=0):
        seed(self.path)
        self.db=connect(self.path)
        self.addCleanup(self.db.close)
        for cmd in history()[:n]:
            apply(self.db,cmd)

    def test_open_missing_store_does_not_create_a_broken_seed(self):
        with self.assertRaises((Conflict,sqlite3.OperationalError)):
            with closing(connect(self.path)):
                pass
        self.assertFalse(self.path.exists())

    def test_interrupted_initialization_can_retry_same_path(self):
        with patch.object(recovery,'queue',side_effect=RuntimeError('seed failure')):
            self.assertRaises(RuntimeError,seed,self.path)
        self.assertFalse(self.path.exists())
        self.start()
        self.assertEqual(recovery_plan(self.db,0),['dispatch:bind'])

    def test_historical_cursor_cannot_release_live_gate(self):
        self.start(1)
        before=head(self.db)
        for context in ({'mode':'historical'},{'asOfCommit':45},{'ownerRun':'other'},{'op_id':'wrong'}):
            with self.subTest(context=context),self.assertRaises(Conflict):
                apply(self.db,history()[1]|context)
        self.assertEqual(head(self.db),before)
        self.assertEqual(apply(self.db,history()[1])['seq'],47)

    def test_stopping_prevents_claim_but_preserves_receipt(self):
        self.start(1)
        self.db.execute("UPDATE rt_head SET status='stopping'")
        self.assertRaises(Conflict,apply,self.db,history()[1])
        self.assertEqual(apply(self.db,history()[0])['seq'],46)
        self.assertEqual(recovery_plan(self.db,1),['drain_and_reconcile'])

    def test_retry_refuses_an_unreconciled_gate_scope(self):
        self.start(1)
        self.db.execute("UPDATE work_item SET op_id='call:6' WHERE work_id='check'")
        self.assertRaises(Conflict,recovery_plan,self.db,1)
        self.assertRaises(Conflict,apply,self.db,history()[1])
        self.assertEqual(head(self.db)['seq'],46)
        self.db.execute("UPDATE work_item SET op_id='check:R6.5' WHERE work_id='check'")
        for cmd in history()[1:3]:
            apply(self.db,cmd)
        self.db.execute("UPDATE work_item SET op_id='call:6' WHERE work_id='check'")
        self.assertRaises(Conflict,apply,self.db,history()[3])
        self.assertRaises(Conflict,recovery_plan,self.db,62)

    def test_revocation_blocks_resume_and_saved_response(self):
        self.start(1)
        self.db.execute("UPDATE fixture_access SET can_control=0 WHERE actor='debugger'")
        self.assertRaises(Conflict,apply,self.db,history()[1])
        self.db.execute("UPDATE fixture_access SET can_control=1 WHERE actor='debugger'")
        receipt=apply(self.db,history()[1])
        self.db.execute("UPDATE fixture_access SET can_read=0 WHERE actor='debugger'")
        self.assertRaises(Conflict,apply,self.db,history()[1])
        self.db.execute("UPDATE fixture_access SET can_read=1 WHERE actor='debugger'")
        self.assertEqual(apply(self.db,history()[1]),receipt)

    def test_fixed_cut_and_current_read_rights(self):
        self.start(5)
        inspect=recovery.inspect_at
        self.db.execute("UPDATE fixture_access SET through_seq=49 WHERE actor='debugger'")
        old=inspect(self.db,6,actor='debugger',run='A',cut=49,op='check:R6.5')
        self.assertEqual([r['direction'] for r in old],['in','in'])
        self.assertRaises(Conflict,inspect,self.db,6,actor='debugger',run='A',cut=50,op='check:R6.5')
        self.assertRaises(Conflict,inspect,self.db,6,actor='debugger',run='B',cut=49,op='check:R6.5')
        self.assertRaises(Conflict,apply,self.db,history()[5])
        self.db.execute("UPDATE fixture_access SET can_read=0 WHERE actor='debugger'")
        self.assertRaises(Conflict,inspect,self.db,6,actor='debugger',run='A',cut=49,op='check:R6.5')

    def test_receipt_records_exact_committed_cursor_and_generation(self):
        self.start()
        old=apply(self.db,history()[0])
        end=apply(self.db,request(self.db,'cancel',1))
        self.assertEqual((old['generation'],end['generation']),(1,2))
        self.assertEqual(old['cursor'],{'viewRun':'A','ownerRun':'A','eventId':'e46.1','asOfCommit':46})
        self.assertEqual(apply(self.db,history()[0]),old)

    def test_external_inbox_cannot_advance_an_unrelated_plan_clock(self):
        self.start(1)
        self.assertRaises(Conflict,inbox,self.db,'unrelated',510)
        self.assertEqual(apply(self.db,history()[1])['seq'],47)

    def test_gate_expiry_at_last_supported_tick_is_reachable(self):
        self.start()
        last=2**63-1
        self.assertRaises(Conflict,apply,self.db,history()[0]|dict(now=last-299))
        apply(self.db,history()[0]|dict(now=last-300))
        self.assertEqual(recovery_plan(self.db,last),['expire_pause:check'])
        self.assertEqual(apply(self.db,request(self.db,'pause_timeout',last))['status'],'cancelled')

    def test_last_lease_must_leave_room_for_timeout_and_backoff(self):
        self.start(3)
        last=2**63-1
        self.assertRaises(Conflict,apply,self.db,history()[3]|dict(now=last-61))
        apply(self.db,history()[3]|dict(now=last-62))
        cmd=request(self.db,'timeout',last-2,worker='w2',attempt=2,epoch=2)
        self.assertEqual(apply(self.db,cmd)['result'],last)
        self.assertEqual(apply(self.db,request(self.db,'cancel',last))['status'],'cancelled')


if __name__=='__main__':
    unittest.main()
