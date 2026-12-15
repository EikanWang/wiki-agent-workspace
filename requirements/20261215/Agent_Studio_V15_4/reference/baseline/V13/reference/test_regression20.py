"""Adversarial inputs for nested lifetimes, worker state and durable commands."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from example import fixture
from recovery import (Conflict, apply, connect, head, history, inbox, inspect_at,
                      lookup, provider_once, recovery_plan, seed, writer)
from test_recovery import request, cut


class Trace(unittest.TestCase):
    def start(self,complete=False):
        self.db=fixture(stop_at_sample=not complete)
        self.addCleanup(self.db.close)

    def reject(self,sql):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql)

    def test_loop_cannot_enter_at_already_recorded_parent_close(self):
        self.start(True)
        self.reject("INSERT INTO loop_instance VALUES('A','other','root','x','R6','main','extra',2,53)")

    def test_caller_cannot_spawn_after_commit_in_same_tick(self):
        self.start()
        self.reject("INSERT INTO invocation VALUES('A','late','x','measure:R6.5',45)")

    def test_consumed_invocation_cannot_open_another_loop(self):
        self.start(True)
        self.reject("INSERT INTO loop_instance VALUES('A','other','I6','x','R6','main','extra',2,52)")

    def test_unscoped_helper_must_respect_outer_return(self):
        self.start(True)
        self.db.execute("INSERT INTO operation VALUES('A','nested','I6',NULL,'helper','main','nested','bind',47)")
        self.db.execute("INSERT INTO invocation VALUES('A','helper','x','nested',47)")
        self.reject("INSERT INTO operation VALUES('A','ghost','helper',NULL,'x','main','ghost','bind',52)")

    def test_unscoped_attempt_must_respect_outer_return(self):
        self.start(True)
        self.db.execute("INSERT INTO operation VALUES('A','nested','I6',NULL,'helper','main','nested','bind',47)")
        self.reject("INSERT INTO attempt VALUES('A','nested',1,52)")

    def test_completed_caller_requires_consumption(self):
        self.start()
        t=writer(self.db,46,None)
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('committed','R6','call:6')

    def test_live_child_cannot_be_consumed(self):
        self.start()
        t=writer(self.db,46,None)
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('return_consumed','R6','call:6',child='I6')

    def attempt(self):
        self.start()
        t=writer(self.db,46,None)
        t.op('probe','I6','R6.5','test')
        t.ins('attempt','A','probe',1,t.seq)
        return t

    def test_two_start_events_cannot_describe_one_attempt(self):
        t=self.attempt()
        t.event('attempt_started','R6.5','probe',1)
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('attempt_started','R6.5','probe',1)

    def test_attempt_cannot_report_a_later_start(self):
        t=self.attempt()
        t.tick()
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('attempt_started','R6.5','probe',1)

    def test_attempt_outcome_needs_start_event(self):
        t=self.attempt()
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('committed','R6.5','probe',1)

    def test_no_anonymous_success_after_timeout(self):
        t=self.attempt()
        t.event('attempt_started','R6.5','probe',1)
        t.tick()
        t.event('retryable_error','R6.5','probe',1)
        with self.assertRaises(sqlite3.IntegrityError):
            t.event('committed','R6.5','probe')


class Durable(unittest.TestCase):
    def start(self,n=0,case='nested'):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)/'db'
        seed(self.path,case)
        self.db=connect(self.path)
        self.addCleanup(self.db.close)
        for cmd in history()[:n]:
            apply(self.db,cmd)

    def reject(self,sql):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql)

    def fail_closed(self,cmd):
        before=head(self.db),cut(self.db)
        self.assertRaises(Conflict,recovery_plan,self.db,cmd['now'])
        self.assertRaises(Conflict,apply,self.db,cmd)
        self.assertEqual((head(self.db),cut(self.db)),before)
        self.assertFalse(self.db.in_transaction)

    def test_wrong_bind_target(self):
        self.start()
        self.db.execute("UPDATE work_item SET round_id='R6' WHERE work_id='bind'")
        self.fail_closed(history()[0])

    def test_consume_cannot_target_previous_call(self):
        self.start(6)
        self.db.execute("UPDATE work_item SET op_id='call:5' WHERE work_id='consume'")
        self.fail_closed(history()[6])

    def test_pending_child_requires_suspended_caller(self):
        self.start(1)
        self.db.execute("UPDATE work_item SET state='done' WHERE work_id='call'")
        self.fail_closed(history()[1])

    def test_wait_cannot_turn_into_an_effect(self):
        self.start(case='wait')
        self.db.execute("UPDATE work_item SET kind='effect' WHERE work_id='external'")
        self.fail_closed(request(self.db,'prepare'))

    def test_fork_arm_cannot_swap_operation(self):
        self.start(case='join')
        apply(self.db,request(self.db,'fork_open',fork='F'))
        self.db.execute("UPDATE work_item SET op_id='benchmark' WHERE work_id='correctness'")
        self.fail_closed(request(self.db,'fork_arrive',fork='F',arm='correctness',result=True))

    def test_registered_wait_cannot_be_dispatched_again(self):
        self.start(case='wait')
        apply(self.db,request(self.db,'wait_open'))
        self.db.execute("UPDATE work_item SET state='ready' WHERE work_id='external'")
        self.fail_closed(request(self.db,'wait_open'))

    def test_prepared_send_requires_live_parent(self):
        self.start(case='effect')
        apply(self.db,request(self.db,'prepare'))
        self.db.execute("UPDATE work_item SET state='done' WHERE work_id='external'")
        self.fail_closed(request(self.db,'arm_send'))

    def test_held_fork_requires_release_event(self):
        self.start(case='join')
        apply(self.db,request(self.db,'fork_open',fork='F',hold='benchmark'))
        self.db.execute("UPDATE work_item SET state='ready' WHERE work_id='benchmark'")
        self.fail_closed(request(self.db,'fork_arrive',fork='F',arm='benchmark',result=True))

    def test_worker_cannot_change_without_new_lease(self):
        self.start(2)
        self.reject("UPDATE work_item SET owner='other' WHERE work_id='check'")
        self.assertEqual(apply(self.db,history()[2])['result'],62)

    def test_retry_deadline_cannot_be_shortened(self):
        self.start(3)
        self.db.execute("UPDATE work_item SET due=61 WHERE work_id='check'")
        self.fail_closed(history()[3]|{'now':61})

    def test_lease_cannot_be_extended(self):
        self.start(2)
        self.db.execute("UPDATE work_item SET lease_until=62 WHERE work_id='check'")
        self.fail_closed(request(self.db,'result',61,worker='w1',epoch=1,attempt=1))

    def test_matching_worker_must_still_name_real_epoch(self):
        self.start(2)
        self.db.execute("UPDATE work_item SET epoch=7 WHERE work_id='check'")
        self.fail_closed(history()[2]|{'epoch':7})

    def test_pause_cannot_be_registered_without_hold(self):
        self.start()
        self.reject("INSERT INTO pause_gate VALUES('A','bad','call','call:6','bad','before',1,45,1,NULL,NULL)")
        self.assertRaises(Conflict,apply,self.db,request(self.db,'pause_timeout',1))

    def test_wait_registration_requires_command(self):
        self.start(case='wait')
        self.reject("INSERT INTO wait_slot VALUES('A','external','fixture','team','pr41','h2','merge',100,'open',NULL,NULL)")

    def test_effect_registration_requires_command(self):
        self.start(case='effect')
        self.reject("INSERT INTO effect_intent VALUES('A','external','create','fixture','team','k','digest',1,'prepared',NULL)")

    def test_effect_dispatch_requires_command(self):
        self.start(case='effect')
        apply(self.db,request(self.db,'prepare'))
        self.reject("UPDATE effect_intent SET state='in_flight'")
        self.assertEqual(recovery_plan(self.db,0),['dispatch:send'])

    def test_receipt_cannot_include_client_control_overrides(self):
        self.start(case='effect')
        for action in ('prepare','arm_send'):
            apply(self.db,request(self.db,action))
        path=self.path.with_suffix('.provider')
        provider_once(path,dict(self.db.execute("SELECT * FROM effect_intent").fetchone()))
        record=lookup(path)
        cmd=request(self.db,'reconcile',receipt=record)
        before=head(self.db),cut(self.db)
        self.assertRaises(Conflict,apply,self.db,cmd|{'receipt':record|{'run_id':'B'}})
        self.assertEqual((head(self.db),cut(self.db)),before)
        self.assertEqual(apply(self.db,cmd)['status'],'completed')

    def test_inconsistent_head_is_not_inspectable(self):
        self.start()
        self.db.execute("UPDATE rt_head SET seq=seq+1")
        self.assertRaises(Conflict,inspect_at,self.db,6,run='A',actor='debugger',cut=45,op='check:R6.5')
        self.assertFalse(self.db.in_transaction)

    def test_delete_cannot_erase_pending_work(self):
        self.start()
        self.reject("DELETE FROM work_item WHERE work_id='bind'")

    def test_malformed_delivery_rejected_before_write(self):
        self.start(case='wait')
        self.assertRaises(Conflict,inbox,self.db,'\ud800',3)
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(inbox(self.db,'valid',1),1)

    def test_no_clock_regression_between_commands(self):
        self.start(2)
        self.reject("UPDATE rt_head SET last_tick=0")

    def test_no_impossible_lease_advice_at_clock_limit(self):
        self.start(3)
        last=2**63-1
        self.assertEqual(recovery_plan(self.db,last),['clock_exhausted:check'])
        self.assertEqual(apply(self.db,request(self.db,'cancel',last))['status'],'cancelled')


if __name__=='__main__':
    unittest.main()
