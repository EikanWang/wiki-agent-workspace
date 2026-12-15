"""Run with python test_recovery.py. All external work is simulated locally."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from recovery import (apply, connect, head, history, inbox, seed, Conflict,
                      lookup, recovery_plan)
from example import fixture, query

def killed(path,cmd,point):
    """Use a separate process so no Python cleanup can roll the transaction back."""
    code="""from recovery import *
import sys
db=connect(sys.argv[1])
if sys.argv[3]=='provider_write':
    provider_once(sys.argv[1]+'.provider',dict(one(db,'SELECT * FROM effect_intent')))
    os._exit(73)
apply(db,json.loads(sys.argv[2]),crash=sys.argv[3])
"""
    result=subprocess.run([sys.executable,'-c',code,str(path),json.dumps(cmd),point],
                          cwd=Path(__file__).resolve().parent,timeout=15,capture_output=True,text=True)
    if result.returncode!=73:
        raise AssertionError((result.returncode,result.stderr))

def request(db,action,now=0,**more):
    h=head(db)
    return dict(id=action+'-'+str(h['seq']),actor='host',action=action,expected=h['seq'],
                generation=h['generation'],now=now,**more)

def cut(db):
    return {k:db.execute("SELECT count(*) FROM "+k).fetchone()[0] for k in
            ['event','operation','attempt','value_version','round_close','round_instance','command_receipt','work_item']}

class Recovery(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.db=None
    def start(self,n=0,case='nested',**options):
        self.path=Path(self.dir.name)/'case.sqlite'
        seed(self.path,case,**options)
        self.db=connect(self.path)
        for cmd in history()[:n]:
            apply(self.db,cmd)
    def restart(self):
        self.db.close()
        self.db=connect(self.path)
    def crash(self,n,point):
        self.db.close()
        killed(self.path,history()[n-1],point)
        self.db=connect(self.path)
    def tell(self,*args,**kw):
        return apply(self.db,request(self.db,*args,**kw))
    def scalar(self,sql):
        return self.db.execute(sql).fetchone()[0]
    def tearDown(self):
        if self.db:
            self.assertFalse(list(self.db.execute('PRAGMA foreign_key_check')))
            self.assertEqual(self.scalar('PRAGMA integrity_check'),'ok')
            self.db.close()
        self.dir.cleanup()

    def test_01_same_trace_as_v1_through_r7_entry(self):
        self.start(8)
        original=fixture()
        for name,field in [('event','seq'),('round_instance','entered'),('round_close','closed'),
                           ('value_version','published'),('operation','bound'),('input_edge','bound')]:
            sql='SELECT * FROM '+name+' WHERE '+field+'<=53 ORDER BY rowid'
            self.assertEqual(list(self.db.execute(sql)),list(original.execute(sql)),name)
        original.close()
        self.assertEqual(head(self.db)['check_verdict'],'failed')

    def test_02_crash_mid_output_no_partial_publication(self):
        self.start(4)
        snapshot=cut(self.db)
        self.crash(5,'between_outputs')
        self.assertEqual(snapshot,cut(self.db))
        self.assertEqual(head(self.db)['seq'],49)
        self.assertFalse(query(self.db,3,v='verified:R6.5'))
        apply(self.db,history()[4])
        self.assertEqual(self.scalar("SELECT count(*) FROM value_version WHERE producer_op='check:R6.5'"),2)

    def test_03_lost_ack_replays_receipt_without_rerun(self):
        self.start(4)
        self.crash(5,'after_commit')
        before=cut(self.db)
        self.assertEqual(apply(self.db,history()[4])['seq'],50)
        self.assertEqual(before,cut(self.db))
        self.assertEqual(self.scalar("SELECT count(*) FROM pause_gate WHERE resolution IS NULL"),1)
        self.assertRaises(Conflict,apply,self.db,history()[4]|{'action':'invalid'})

    def test_04_crash_mid_consumption_returns_once(self):
        self.start(6)
        self.crash(7,'after_mark_consumed')
        self.assertIsNone(self.scalar('SELECT consumed_seq FROM result_seal'))
        self.assertFalse(query(self.db,3,v='public:R6'))
        self.assertEqual(apply(self.db,history()[6])['result'],'public:R6')
        self.assertRaises(Conflict,self.tell,'consume',67)
        self.assertEqual(self.scalar("SELECT count(*) FROM event WHERE op_id='call:6' AND kind='return_consumed'"),1)

    def test_05_child_seal_ack_lost_parent_waits(self):
        self.start(5)
        self.crash(6,'after_commit')
        self.assertEqual(self.scalar("SELECT state FROM work_item WHERE work_id='call'"),'waiting')
        self.assertEqual(self.scalar("SELECT state FROM work_item WHERE work_id='consume'"),'ready')
        self.assertEqual(apply(self.db,history()[5])['seq'],51)
        self.assertEqual(head(self.db)['last_verified'],'public:R5')
        apply(self.db,history()[6])
        self.assertEqual(head(self.db)['last_verified'],'public:R6')

    def test_06_no_gap_between_close_and_new_round(self):
        self.start(7)
        self.crash(8,'between_rounds')
        self.assertIsNone(query(self.db,2,loop='L0',n=6)[0]['closed'])
        self.assertFalse(query(self.db,2,loop='L0',n=7))
        self.assertEqual(self.scalar("SELECT state FROM work_item WHERE work_id='decide'"),'ready')
        apply(self.db,history()[7])
        self.assertEqual(query(self.db,2,loop='L0',n=7)[0]['entered'],53)
        self.assertEqual(query(self.db,3,v='base:R7')[0]['payload_json'],'76')

    def test_07_lost_ack_after_repeat_does_not_create_r8(self):
        self.start(7)
        self.crash(8,'after_commit')
        self.assertEqual(apply(self.db,history()[7])['result'],'R7')
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE state='ready'"),1)
        self.assertEqual(self.scalar("SELECT max(local_no) FROM round_instance WHERE loop_id='L0'"),7)
        self.assertRaises(Conflict,self.tell,'decide',80)

    def test_08_racing_workers_single_winner(self):
        self.start(7)
        barrier=threading.Barrier(2)
        def worker(i):
            db=connect(self.path)
            try:
                barrier.wait(5)
                return apply(db,history()[7]|dict(id='route'+str(i)))['result']
            except Conflict:
                return 'stale'
            finally:
                db.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(worker,[1,2])),['R7','stale'])
        self.assertEqual(head(self.db)['seq'],53)

    def test_09_old_lease_fenced_even_with_fresh_seq(self):
        self.start(4)
        self.assertRaises(Conflict,self.tell,'result',64,worker='w1',epoch=1,attempt=1)
        self.assertRaises(Conflict,self.tell,'result',122,worker='w2',epoch=2,attempt=2)
        self.assertEqual(head(self.db)['seq'],49)
        self.assertEqual(self.tell('result',65,worker='w2',epoch=2,attempt=2)['seq'],50)

    def test_10_retry_bounds_and_input_identity(self):
        self.start(3)
        self.assertRaises(Conflict,self.tell,'claim',61,worker='early')
        self.restart()
        apply(self.db,history()[3])
        self.assertEqual(self.tell('timeout',122,worker='w2',epoch=2,attempt=2)['result'],124)
        self.assertRaises(Conflict,self.tell,'claim',123,worker='early')
        self.tell('claim',124,worker='w3')
        self.tell('timeout',184,worker='w3',epoch=3,attempt=3)
        self.assertEqual(head(self.db)['reason'],'retry_exhausted')
        self.assertEqual(self.scalar("SELECT count(*) FROM attempt WHERE op_id='check:R6.5'"),3)
        self.assertEqual(self.scalar("SELECT count(*) FROM input_edge WHERE consumer_op='check:R6.5'"),2)
        self.assertFalse(query(self.db,2,loop='L0',n=7))

    def test_11_pause_restart_one_use_and_expiry(self):
        self.start(1)
        self.restart()
        self.assertRaises(Conflict,apply,self.db,history()[1]|{'actor':'other'})
        self.assertRaises(Conflict,apply,self.db,history()[1]|{'token':'wrong'})
        self.assertRaises(Conflict,apply,self.db,history()[1]|{'now':300})
        self.assertEqual(self.tell('pause_timeout',300)['status'],'cancelled')
        self.assertEqual(self.scalar('SELECT count(*) FROM pause_gate WHERE resolution IS NULL'),0)
        self.assertRaises(Conflict,apply,self.db,history()[1])

    def test_12_after_pause_does_not_uncommit(self):
        self.start(5)
        self.restart()
        self.assertEqual(head(self.db)['reason'],'debug_pause')
        self.assertRaises(Conflict,self.tell,'consume',64)
        self.assertEqual(query(self.db,3,v='verified:R6.5')[0]['payload_json'],'76')
        self.assertFalse(query(self.db,3,v='public:R6'))
        apply(self.db,history()[5])
        self.assertEqual(self.scalar("SELECT count(*) FROM pause_gate WHERE resolution='resumed'"),2)

    def test_13_cancellation_fences_all_open_scopes(self):
        self.start(4)
        self.tell('cancel',63)
        self.restart()
        self.assertEqual(head(self.db)['generation'],2)
        self.assertEqual(self.scalar("SELECT count(*) FROM round_close WHERE effective='cancelled'"),2)
        self.assertEqual(self.scalar("SELECT count(*) FROM work_item WHERE state NOT IN ('done','fenced')"),0)
        self.assertRaises(Conflict,self.tell,'result',64,worker='w2',epoch=2,attempt=2)
        self.assertEqual(head(self.db)['last_verified'],'public:R5')

    def test_14_invalid_output_fails_without_retry(self):
        self.start(2)
        self.tell('invalid',2,worker='w1',epoch=1,attempt=1)
        self.assertEqual(head(self.db)['reason'],'invalid_output')
        self.assertEqual(self.scalar("SELECT count(*) FROM attempt WHERE op_id='check:R6.5'"),1)
        self.assertFalse(query(self.db,3,v='verified:R6.5'))

    def test_15_limit_seals_partial_then_restart_end(self):
        self.start(7,limit=6)
        self.crash(8,'after_commit')
        r=query(self.db,2,loop='L0',n=6)[0]
        self.assertEqual((r['requested'],r['effective']),('repeat','budget_exhausted'))
        self.assertFalse(query(self.db,2,loop='L0',n=7))
        res=apply(self.db,history()[8])
        self.assertEqual((res['status'],res['result']),('partial',76))
        self.assertEqual(res,apply(self.db,history()[8]))

    def test_16_target_on_final_allowed_round_wins(self):
        self.start(9,limit=6,goal=76)
        self.assertEqual(head(self.db)['status'],'completed')
        self.assertEqual(head(self.db)['reason'],'target_met')
        self.assertEqual(head(self.db)['check_verdict'],'failed')

    def test_17_provider_write_lost_ack_reconcile_no_second_send(self):
        self.start(case='effect')
        self.tell('prepare')
        self.tell('arm_send')
        self.db.close()
        killed(self.path,{},'provider_write')
        self.db=connect(self.path)
        self.assertRaises(Conflict,self.tell,'arm_send')
        receipt=lookup(str(self.path)+'.provider')
        self.assertRaises(Conflict,self.tell,'reconcile',receipt=receipt|{'account':'other'})
        self.assertEqual(self.tell('reconcile',receipt=receipt)['result'],'fixture/pr/41')
        self.assertEqual(self.scalar('SELECT state FROM effect_intent'),'confirmed')
        self.assertEqual(self.scalar("SELECT count(*) FROM event WHERE kind='dispatch_armed'"),1)

    def test_18_unproven_effect_blocks(self):
        self.start(case='effect')
        self.tell('prepare')
        self.tell('arm_send')
        self.restart()
        self.assertEqual(self.tell('reconcile')['status'],'blocked')
        self.assertEqual(head(self.db)['reason'],'effect_unknown')
        self.assertRaises(Conflict,self.tell,'arm_send')

    def test_19_early_duplicate_and_wrong_scope(self):
        self.start(case='wait')
        inbox(self.db,'a',1,head_ref='h1')
        inbox(self.db,'b',2,account='other')
        inbox(self.db,'c',3,resource='pr42')
        match=inbox(self.db,'d',4)
        self.assertEqual(inbox(self.db,'d',7),match)
        self.assertRaises(Conflict,inbox,self.db,'d',8,head_ref='different')
        self.tell('wait_open',10)
        self.restart()
        self.assertEqual(self.tell('wait_resolve',140)['result'],'matched')
        self.assertEqual(self.scalar('SELECT delivery_order FROM wait_slot'),match)

    def test_20_deadline_tie_inbox_first(self):
        self.start(case='wait')
        self.tell('wait_open')
        inbox(self.db,'merge',100)
        self.assertEqual(self.tell('wait_resolve',200)['result'],'matched')

    def test_21_deadline_tie_timeout_first(self):
        self.start(case='wait')
        self.tell('wait_open')
        self.assertRaises(Conflict,self.tell,'wait_resolve',99)
        self.assertEqual(self.tell('wait_resolve',100)['result'],'timeout')
        inbox(self.db,'merge',100)
        self.assertRaises(Conflict,self.tell,'wait_resolve',100)
        self.assertEqual(head(self.db)['reason'],'merge_timeout')

    def test_22_late_delivery_and_immutable_deadline(self):
        self.start(case='wait')
        self.tell('wait_open')
        self.restart()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('UPDATE wait_slot SET deadline=150')
        inbox(self.db,'late',101)
        self.assertEqual(self.tell('wait_resolve',102)['result'],'timeout')

    def test_23_crash_before_gate_release_preserves_token(self):
        self.start(1)
        self.crash(2,'before_commit')
        self.assertIsNone(self.scalar('SELECT resolved_seq FROM pause_gate'))
        self.assertEqual(self.scalar("SELECT count(*) FROM attempt WHERE op_id='check:R6.5'"),0)
        receipt=apply(self.db,history()[1])
        self.assertEqual(apply(self.db,history()[1]),receipt)
        self.assertEqual(self.scalar("SELECT count(*) FROM attempt WHERE op_id='check:R6.5'"),1)

    def test_24_cancel_after_unresolved_send_stays_blocked(self):
        self.start(case='effect')
        self.tell('prepare')
        self.tell('arm_send')
        self.assertEqual(self.tell('cancel')['status'],'blocked')
        self.assertEqual(head(self.db)['reason'],'effect_unknown')

    def test_25_recovery_plan_does_not_mutate(self):
        self.start()
        expected=['dispatch:bind','keep_pause:check','honor_lease:check','respect_backoff:check',
                  'honor_lease:check','keep_pause:seal','dispatch:consume','dispatch:decide','dispatch:next:7']
        for i,label in enumerate(expected):
            if i:apply(self.db,history()[i-1])
            self.restart()
            before=cut(self.db)
            now=history()[i-1]['now'] if i else 0
            self.assertEqual(recovery_plan(self.db,now),[label])
            self.assertEqual(before,cut(self.db))

    def test_26_due_times_survive_restart(self):
        self.start(2)
        self.restart()
        self.assertEqual(recovery_plan(self.db,61),['timeout_pure:check'])
        apply(self.db,history()[2])
        self.restart()
        self.assertEqual(recovery_plan(self.db,62),['claim_retry:check'])

    def test_27_uncertain_effect_never_scheduled_as_ready(self):
        self.start(case='effect')
        self.tell('prepare')
        self.assertEqual(recovery_plan(self.db,2),['dispatch:send'])
        self.tell('arm_send')
        self.restart()
        self.assertEqual(recovery_plan(self.db,3),['reconcile_only'])
        self.tell('reconcile')
        self.assertEqual(recovery_plan(self.db,4),['read_only:blocked'])

    def test_28_parallel_resume_consumes_gate_once(self):
        self.start(1)
        barrier=threading.Barrier(2)
        def contender(i):
            db=connect(self.path)
            try:
                barrier.wait(5)
                apply(db,history()[1]|dict(id='resume'+str(i)))
                return 1
            except Conflict:
                return 0
            finally:
                db.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(contender,[1,2])),1)
        self.assertEqual(self.scalar("SELECT count(*) FROM attempt WHERE op_id='check:R6.5'"),1)
        self.assertEqual(self.scalar("SELECT count(*) FROM pause_gate WHERE resolution='resumed'"),1)

if __name__=='__main__':
    unittest.main(verbosity=2)

