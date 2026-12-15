"""Local transition examples for the nested R6/R5 fixture. No real adapters.
Times are trusted virtual seconds supplied by the test harness.
"""
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from example import BASE, Trace, fixture, encode, setup, query

CHECK='check:R6.5'
LOCAL='R6.5'
TERMINAL={'failed','blocked','cancelled','completed','partial'}

class Conflict(Exception):
    """Guard violation. No proposed writes are accepted."""

def guard(ok,reason):
    if not ok:
        raise Conflict(reason)

def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()

def connect(path):
    # Reopening a missing store must never create a blank database.
    uri=Path(path).resolve().as_uri()+'?mode=rw'
    db=sqlite3.connect(uri,uri=True,timeout=10,isolation_level=None)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA recursive_triggers=ON')
    db.execute('PRAGMA synchronous=FULL')
    return db

def writer(db,seq,prev):
    t=Trace.__new__(Trace)
    t.db,t.seq,t.ordinal,t.prev=db,seq,0,prev
    return t

def seed(path,case='nested',*,limit=7,goal=70):
    """Prepare one checked-in boundary. The trace prefix is synthetic."""
    guard(not os.path.exists(path),'select a new path')
    guard(case in ('nested','effect','wait','join'),'unknown case')
    guard(type(limit) is int and type(goal) is int and limit in (6,7) and goal in (68,70,76),'unsupported fixture')
    if case=='nested':
        src=fixture(stop_at_sample=True,outer_limit=limit,goal=goal)
        seq=45
    else:
        src=setup()
        with src:
            t=writer(src,1,None)
            t.ins('run','A',case+'@1','fixture',None,None,None)
            t.ins('invocation','A','root',case+'@1',None,1)
            t.op('external','root',None,case+('@1/Fork' if case=='join' else '@1/Node'))
        seq=1
    # Build privately on the same filesystem. A successful close checkpoints
    # the WAL before publishing the database with a no-overwrite hard link.
    dest=Path(path)
    with closing(src), tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        temp=Path(staging)/'seed.sqlite'
        temp.touch(mode=0o600)
        with closing(connect(temp)) as db:
            src.backup(db)
            initialize(db,case,seq)
        try:
            os.link(temp,dest)
        except FileExistsError:
            raise Conflict('select a new path') from None

def initialize(db,case,seq):
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript((BASE/'runtime.sql').read_text(encoding='utf8'))
    if case=='join':
        from join_fixture import SCHEMA
        db.executescript(SCHEMA)
    db.execute('BEGIN IMMEDIATE')
    db.execute("INSERT INTO rt_head VALUES ('A',?,1,'running',NULL,?,'pending',0)",
               (seq,'public:R5' if case=='nested' else None))
    db.executemany("INSERT INTO fixture_access VALUES ('A',?,1,1,NULL)",[('host',),('debugger',)])
    if case=='nested':
        queue(db,'bind','bind',LOCAL)
        queue(db,'call','child_call','R6','call:6','waiting')
    else:
        queue(db,'external',case,None,'external')
    db.commit()

def queue(db,key,kind,rid,op=None,state='ready'):
    db.execute("""INSERT INTO work_item(run_id,work_id,kind,round_id,op_id,state,generation)
                  SELECT 'A',?,?,?,?,?,generation FROM rt_head WHERE run_id='A'""",
               (key,kind,rid,op,state))

def one(db,sql,par=()):
    row=db.execute(sql,par).fetchone()
    guard(row is not None,'missing record')
    return row

# The four executable fixtures have finite plans. A valid FK alone cannot
# distinguish two live continuations of the same invocation or the two arms.
WORK_SCOPES={
    'kernel-demo@1':{
        'bind':('bind',LOCAL,None,'ready'),
        'call':('child_call','R6','call:6','waiting'),
        'check':('evaluate',LOCAL,CHECK,'held leased retry_wait'),
        'seal':('seal_child',LOCAL,CHECK,'held'),
        'consume':('consume_child','R6','call:6','ready'),
        'decide':('route','R6',None,'ready'),
        'next:7':('start_body','R7',None,'ready'),
        'end':('render_end',None,None,'ready')},
    'effect@1':{
        'external':('effect',None,'external','ready waiting'),
        'send':('provider_send',None,'external','ready'),
        'resolve':('lookup_receipt',None,'external','waiting')},
    'wait@1':{'external':('wait',None,'external','ready waiting')},
    'join@1':{
        'external':('join',None,'external','ready'),
        'benchmark':('arm',None,'benchmark','ready held'),
        'correctness':('arm',None,'correctness','ready held'),
        'successor':('after_join',None,None,'ready')}
}

def active_work(db,h):
    plan=one(db,"SELECT plan_ref FROM run WHERE run_id='A'")[0]
    rows=db.execute("""SELECT * FROM work_item WHERE run_id='A'
                     AND state NOT IN ('done','fenced') ORDER BY work_id""").fetchall()
    guard(rows,'no accountable continuation')
    live={w['work_id']:w['state'] for w in rows}
    if plan=='kernel-demo@1':
        groups=[{'call',k} for k in ('bind','check','seal','consume')]
        guard(set(live) in groups+[{'decide'},{'end'},{'next:7'}],'missing parent or child work')
    elif plan=='wait@1':
        opened=db.execute("SELECT 1 FROM wait_slot WHERE run_id='A' AND state='open'").fetchone()
        guard(live=={'external':'waiting' if opened else 'ready'},'wait registration mismatch')
    elif plan=='effect@1':
        intent=db.execute("SELECT state FROM effect_intent WHERE run_id='A'").fetchone()
        expected={None:{'external':'ready'},
                  'prepared':{'external':'waiting','send':'ready'},
                  'in_flight':{'external':'waiting','resolve':'waiting'}}
        guard(live==expected.get(intent[0] if intent else None),'effect registration mismatch')
    elif plan=='join@1':
        # Bound and release events supply the original decision. A mutable
        # queue flag cannot release an arm or supply a missing arrival.
        arms=db.execute("""SELECT e.op_id,json_extract(e.facts,'$.held') AS held,
                 EXISTS(SELECT 1 FROM event x WHERE x.run_id=e.run_id AND x.op_id=e.op_id
                        AND x.kind='arm_released') AS released
                 FROM event e WHERE e.run_id='A' AND e.op_id IN ('correctness','benchmark')
                 AND e.kind='bound'""").fetchall()
        arrived={r[0] for r in db.execute("SELECT arm FROM arm_arrival WHERE run_id='A'")}
        expected={a['op_id']:'held' if a['held'] and not a['released'] else 'ready'
                  for a in arms if a['op_id'] not in arrived}
        if not arms:
            expected={'external':'ready'}
        elif not expected:
            expected={'successor':'ready'}
        guard(live==expected,'fork state mismatch')
    for row in rows:
        key=row['work_id']
        spec=WORK_SCOPES.get(plan,{}).get(key)
        guard(spec and spec[:3]==(row['kind'],row['round_id'],row['op_id'])
              and row['generation']==h['generation'] and row['state'] in spec[3].split(),
              'wrong continuation scope')
        if key=='check':
            # In this serial fixture only the most recent claim or timeout
            # can leave this job leased or waiting for a retry.
            a=one(db,"SELECT coalesce(max(attempt_no),0) FROM attempt WHERE run_id='A' AND op_id=?",(CHECK,))[0]
            guard(row['epoch']==row['attempt_no']==a<=3,'wrong attempt fence')
            if row['state']=='held':
                guard(a==0,'claim already started')
            elif row['state']=='leased':
                guard(a>0 and row['lease_until']==h['last_tick']+60 and text_key(row['owner']),'lease mismatch')
                one(db,"SELECT 1 FROM event WHERE run_id='A' AND seq=? AND op_id=? AND kind='attempt_started' AND attempt_no=?",(h['seq'],CHECK,a))
            else:
                guard(0<a<3 and row['due']==h['last_tick']+retry_delay(a),'backoff mismatch')
                one(db,"SELECT 1 FROM event WHERE run_id='A' AND seq=? AND op_id=? AND kind='retryable_error' AND attempt_no=?",(h['seq'],CHECK,a))
    return rows

def work(db,key,state):
    row=one(db,"SELECT w.*,h.generation AS current_gen FROM work_item w JOIN rt_head h USING(run_id) WHERE run_id='A' AND work_id=?",(key,))
    guard(row['state'] in state.split() and row['generation']==row['current_gen'],'stale work')
    return row

def move(db,key,state):
    db.execute("UPDATE work_item SET state=?,owner=NULL,lease_until=NULL WHERE run_id='A' AND work_id=?",(state,key))

def head(db):
    return dict(one(db,"SELECT * FROM rt_head WHERE run_id='A'"))

def headstate(db,status,reason=None):
    db.execute("UPDATE rt_head SET status=?,reason=? WHERE run_id='A'",(status,reason))

def kill(point,selected):
    if point==selected:
        os._exit(73)  # child-process fault injector, intentionally skips clean shutdown

def text_key(value):
    if type(value) is not str or not value.strip():
        return False
    try:
        value.encode('utf8')
    except UnicodeEncodeError:
        return False
    return True

def retry_delay(attempt):
    return 2**(attempt-1) if attempt<3 else 0

def tick(value,reserve=0):
    guard(type(value) is int and 0<=value<=2**63-1-reserve,'invalid virtual time')
    return value

# Only these live arguments are meaningful to the fixed fixture workflows.
# Historical cursors and client-supplied targets cannot be ignored as metadata.
COMMON_FIELDS={'id','actor','action','expected','generation','now','run_id'}
ACTION_FIELDS={
    **{name:set() for name in ('bind','consume','decide','end','cancel','pause_timeout',
                              'prepare','arm_send','wait_open','wait_resolve')},
    **{name:{'worker','epoch','attempt'} for name in ('timeout','result','invalid')},
    'claim':{'worker','token'},'seal':{'token'},'reconcile':{'receipt'},
    'fork_open':{'fork','hold'},'fork_arrive':{'fork','arm','result'},
    'fork_unhold':{'fork','arm'},'fork_fail':{'fork','arm'}
}

def validate_envelope(cmd):
    guard(isinstance(cmd,dict) and all(text_key(cmd.get(k)) for k in ('action','actor','id')),
          'invalid command identity')
    guard(cmd['actor'] in ('host','debugger') and cmd.get('run_id','A')=='A','wrong principal or run')
    guard(cmd['actor']=='host' or cmd['action'] in ('claim','seal','cancel'),'unsupported debugger command')
    fields=ACTION_FIELDS.get(cmd['action'])
    guard(fields is not None and cmd.keys()<=COMMON_FIELDS|fields,'unsupported action or arguments')
    tick(cmd.get('now'))
    for k in ('expected','generation'):
        guard(type(cmd.get(k)) is int and 0<cmd[k]<2**63,'invalid revision')
    if cmd['action'] in ('claim','timeout','result','invalid'):
        guard(text_key(cmd.get('worker')),'invalid worker')
        if cmd['action']!='claim':
            for k in ('epoch','attempt'):
                guard(type(cmd.get(k)) is int and cmd[k]>0,'invalid lease tuple')

def validate_head(db,h):
    closed=one(db,"""SELECT coalesce(max(committed_seq),(SELECT seq FROM seed_cut WHERE run_id='A'))
                    FROM command_receipt WHERE run_id='A'""")[0]
    guard(h['seq']==closed==one(db,"SELECT max(seq) FROM event WHERE run_id='A'")[0],
          'inconsistent head and event index')

def validate_clock(db,h,now):
    # New inbox writes and commands share the serialized virtual clock.
    delivered=one(db,"SELECT coalesce(max(committed_at),0) FROM inbox")[0]
    guard(tick(now)>=max(h['last_tick'],delivered),'clock regression')

def authorize(db,actor,run,*,cut=None,control=False):
    """Trusted single-run role lookup. Evaluate inside the operation snapshot."""
    guard(text_key(actor) and text_key(run),'scope unavailable')
    grant=db.execute("SELECT * FROM fixture_access WHERE run_id=? AND actor=?",(run,actor)).fetchone()
    guard(grant and grant['can_read'],'scope unavailable')
    ceiling=grant['through_seq']
    if control:
        guard(grant['can_control'] and ceiling is None,'scope unavailable')
    else:
        guard(type(cut) is int and 0<=cut<2**63 and (ceiling is None or cut<=ceiling),
              'scope unavailable')

def inspect_at(db,q,*,actor,run,cut,**coordinates):
    """Explicit historical read. No implicit owner, widening or live fallback."""
    guard(not db.in_transaction,'inspection requires a fresh snapshot')
    db.execute('BEGIN')
    try:
        authorize(db,actor,run,cut=cut)
        validate_head(db,head(db))
        return query(db,q,run=run,cut=cut,**coordinates)
    finally:
        db.rollback()

def apply(db,cmd,*,crash=None):
    """Receipt lookup precedes compare-and-swap (CAS). Actor is a fixture principal."""
    validate_envelope(cmd)
    actor,key,action=cmd['actor'],cmd['id'],cmd['action']
    try:
        fingerprint=digest(cmd)
    except (TypeError,ValueError,RecursionError) as exc:
        raise Conflict('invalid command payload') from exc
    db.execute('BEGIN IMMEDIATE')
    try:
        authorize(db,actor,cmd.get('run_id','A'),control=True)
        old=db.execute("SELECT * FROM command_receipt WHERE run_id='A' AND actor=? AND request_id=?",(actor,key)).fetchone()
        if old:
            guard(old['request_digest']==fingerprint,'request ID reused with different payload')
            db.commit()
            return json.loads(old['response_json'])
        h=head(db)
        guard(h['status'] in ('running','waiting'),'run closed or stopping')
        guard(h['seq']==cmd['expected'] and h['generation']==cmd['generation'],'stale head')
        validate_head(db,h)
        validate_clock(db,h,cmd['now'])
        active_work(db,h)
        updated=db.execute("UPDATE rt_head SET seq=seq+1,last_tick=? WHERE run_id='A' AND seq=? AND generation=?",
                           (cmd['now'],cmd['expected'],cmd['generation']))
        guard(updated.rowcount==1,'CAS lost')
        prev=one(db,"SELECT event_id FROM event WHERE run_id='A' ORDER BY seq DESC,ord DESC LIMIT 1")[0]
        t=writer(db,h['seq']+1,prev)
        result=transition(db,t,action,cmd,crash)
        guard(t.ordinal>0,'transition must publish an event')
        committed=head(db)
        response={'action':action,'seq':t.seq,'status':committed['status'],'result':result,
                  'generation':committed['generation'],
                  'cursor':{'viewRun':'A','ownerRun':'A','eventId':t.prev,'asOfCommit':t.seq}}
        t.ins('command_receipt','A',actor,key,fingerprint,t.seq,encode(response))
        kill('before_commit',crash)
        db.commit()
        kill('after_commit',crash)
        return response
    except BaseException:
        db.rollback()
        raise

def gate(t,job,phase,rule,now):
    expires=tick(now,300)+300
    t.ins('pause_gate','A','gate-'+phase,job,CHECK,rule,phase,head(t.db)['generation'],t.seq,expires,None,None)
    headstate(t.db,'waiting','debug_pause')

def check_gate(w,p):
    expected={'check':('before','b1@1'),'seal':('after_commit','break-on-fail@1')}
    guard(w['op_id']==p['op_id']==CHECK and w['round_id']==LOCAL
          and p['generation']==w['generation'] and w['work_id']==p['work_id']
          and expected.get(w['work_id'])==(p['phase'],p['rule_revision']),'gate scope mismatch')

def release(t,cmd,job):
    tok=cmd.get('token')
    guard(cmd['actor']=='debugger' and text_key(tok),'invalid resume credentials')
    p=one(t.db,"SELECT * FROM pause_gate WHERE token_ref=? AND run_id='A' AND work_id=?",(tok,job))
    guard(p['resolution'] is None and p['generation']==cmd['generation'],'token spent')
    check_gate(work(t.db,job,'held'),p)
    guard(cmd['now']<p['expires_at'],'pause expired')
    t.db.execute("UPDATE pause_gate SET resolution='resumed',resolved_seq=? WHERE run_id='A' AND token_ref=?",(t.seq,tok))
    headstate(t.db,'running')

def fence_all(db,t,status,reason):
    db.execute("UPDATE rt_head SET generation=generation+1 WHERE run_id='A'")
    db.execute("UPDATE work_item SET state='fenced',owner=NULL,lease_until=NULL,epoch=epoch+1 WHERE run_id='A' AND state NOT IN ('done','fenced')")
    db.execute("UPDATE pause_gate SET resolution=?,resolved_seq=? WHERE run_id='A' AND resolution IS NULL",
               ('expired' if reason=='pause_timeout' else 'cancelled',t.seq))
    db.execute("UPDATE wait_slot SET state='cancelled',resolved_seq=? WHERE run_id='A' AND state='open'",(t.seq,))
    db.execute("UPDATE effect_intent SET state='void' WHERE state='prepared' AND run_id='A'")
    rows=db.execute("""SELECT r.round_id,l.max_rounds-r.local_no FROM round_instance r
                       JOIN loop_instance l USING(run_id,loop_id)
                       LEFT JOIN round_close c USING(run_id,round_id)
                       WHERE r.run_id='A' AND c.round_id IS NULL ORDER BY r.entered DESC""").fetchall()
    for r,remaining in rows:
        t.close(r,status,remaining,reason)
    t.event('run_'+status,reason=reason)
    headstate(db,status,reason)
    return reason

def transition(db,t,action,c,crash):
    if action.startswith('fork_'):
        from join_fixture import perform
        return perform(db,t,c,crash)
    now=c['now']
    if action in ('cancel','pause_timeout'):
        if action=='pause_timeout':
            guard(db.execute("SELECT 1 FROM pause_gate WHERE resolution IS NULL AND expires_at<=?",(now,)).fetchone(),'no expired gate')
        if db.execute("SELECT 1 FROM effect_intent WHERE state='in_flight'").fetchone():
            db.execute("UPDATE effect_intent SET state='unknown' WHERE state='in_flight'")
            return fence_all(db,t,'blocked','effect_unknown')
        w=db.execute("SELECT * FROM work_item WHERE state='leased' AND work_id='check'").fetchone()
        if w:t.event('cancelled',LOCAL,CHECK,w['attempt_no'],reason=action)
        return fence_all(db,t,'cancelled',action)
    if action=='bind':
        work(db,'bind','ready')
        t.op(CHECK,'I6',LOCAL,'engineer@1/Check',{'base':('base:R6.5','read'),'sample':('sample:R6.5','read')})
        t.event('breakpoint_before',LOCAL,CHECK,rule='b1@1',intendedAttempt=1)
        move(db,'bind','done')
        queue(db,'check','evaluate',LOCAL,CHECK,'held')
        gate(t,'check','before','b1@1',now)
        return 'gate-before'
    if action=='claim':
        w=work(db,'check','held retry_wait')
        if w['state']=='held':release(t,c,'check')
        else:
            guard(c['actor']=='host' and 'token' not in c,'retry requires a host claim')
            guard(now>=w['due'],'not due')
        attempt=w['attempt_no']+1
        guard(attempt<=3,'retry limit')
        tick(now,60+retry_delay(attempt))
        epoch=w['epoch']+1
        db.execute("""UPDATE work_item SET state='leased',epoch=?,owner=?,lease_until=?,attempt_no=?
                    WHERE work_id='check' AND run_id='A'""",(epoch,c['worker'],now+60,attempt))
        t.ins('attempt','A',CHECK,attempt,t.seq)
        t.event('attempt_started',LOCAL,CHECK,attempt)
        headstate(db,'running')
        return {'attempt':attempt,'epoch':epoch,'until':now+60}
    if action in ('timeout','result','invalid'):
        w=work(db,'check','leased')
        a=w['attempt_no']
        guard((c['worker'],c['epoch'],c['attempt'])==(w['owner'],w['epoch'],a),'stale worker')
        if action=='timeout':
            guard(now>=w['lease_until'],'still live')
            if a==3:
                t.event('failed',LOCAL,CHECK,a,reason='retry_exhausted')
                return fence_all(db,t,'failed','retry_exhausted')
            t.event('retryable_error',LOCAL,CHECK,a,reason='synthetic_timeout')
            move(db,'check','retry_wait')
            delay=retry_delay(a)
            due=tick(now,delay)+delay
            db.execute("UPDATE work_item SET due=? WHERE run_id='A' AND work_id='check'",(due,))
            headstate(db,'waiting','retry_backoff')
            return due
        guard(now<w['lease_until'],'lease expired')
        if action=='invalid':
            t.event('failed',LOCAL,CHECK,a,reason='invalid_output')
            return fence_all(db,t,'failed','invalid_output')
        bound={v[0]:t.value(v[1]) for v in db.execute("SELECT input_port,source_version FROM input_edge WHERE run_id='A' AND consumer_op=?",(CHECK,))}
        base,sample=bound['base'],bound['sample']
        ok=100*(base-sample)>=3*base
        guard(ok and sample==76 and base==80,'wrong recovery fixture')
        t.event('committed',LOCAL,CHECK,a,accepted=ok,minGainPercent=3)
        t.publish(CHECK,'verified','verified:R6.5',sample,['base','sample'])
        kill('between_outputs',crash)
        t.publish(CHECK,'saved','saved:R6.5',base-sample,['base','sample'])
        t.event('assertion',LOCAL,CHECK,a,rule='check1@1',actualRef='verified:R6.5',operator='<=',expected=70,unit='µs',verdict='fail',severity='required')
        t.event('breakpoint_after',LOCAL,CHECK,a,rule='break-on-fail@1')
        db.execute("UPDATE rt_head SET check_verdict='failed' WHERE run_id='A'")
        move(db,'check','done')
        queue(db,'seal','seal_child',LOCAL,CHECK,'held')
        gate(t,'seal','after_commit','break-on-fail@1',now)
        return 'gate-after_commit'
    if action=='seal':
        work(db,'seal','held')
        release(t,c,'seal')
        t.close(LOCAL,'accepted',0,'gain_ok')
        ports=['verified:R6.5','saved:R6.5']
        t.event('child_sealed',LOCAL,CHECK,result='completed',ports=ports)
        manifest={k:one(db,"SELECT digest FROM value_version WHERE run_id='A' AND version_id=?",(k,))[0] for k in ports}
        t.ins('result_seal','A','I6',t.seq,'completed',encode(manifest),digest(manifest),None)
        move(db,'seal','done')
        queue(db,'consume','consume_child','R6','call:6')
        return digest(manifest)
    if action=='consume':
        work(db,'consume','ready')
        work(db,'call','waiting')
        s=one(db,"SELECT * FROM result_seal WHERE run_id='A' AND inv_id='I6'")
        manifest=json.loads(s['manifest_json'])
        guard(s['consumed_seq'] is None and set(manifest)=={'verified:R6.5','saved:R6.5'} and digest(manifest)==s['digest'],'bad seal')
        for vid,d in manifest.items():
            row=one(db,"SELECT * FROM value_version WHERE run_id='A' AND version_id=?",(vid,))
            guard(row['digest']==d==digest([row['type_ref'],row['unit'],t.value(vid)]),'seal digest')
        db.execute("UPDATE result_seal SET consumed_seq=? WHERE run_id='A' AND inv_id='I6'",(t.seq,))
        kill('after_mark_consumed',crash)
        resume='return:R6'
        t.op(resume,'root','R6','@return',{'verified':('verified:R6.5','return'),'saved':('saved:R6.5','return')})
        t.event('return_consumed','R6','call:6',child='I6',adapter=resume,relation='return')
        t.event('committed','R6','call:6')
        t.event('committed','R6',resume)
        t.publish(resume,'verified','public:R6',t.value('verified:R6.5'),['verified'])
        t.publish(resume,'saved','delta:R6',t.value('saved:R6.5'),['saved'])
        db.execute("UPDATE rt_head SET last_verified='public:R6' WHERE run_id='A'")
        move(db,'call','done')
        move(db,'consume','done')
        queue(db,'decide','route','R6')
        return 'public:R6'
    if action=='decide':
        work(db,'decide','ready')
        decide='decide:R6'
        t.op(decide,'root','R6','optimizer@1/Target',{'value':('public:R6','predicate'),'goal':('goal','predicate')})
        met=t.value('public:R6')<=t.value('goal')
        left=one(db,"SELECT max_rounds-6 FROM loop_instance WHERE run_id='A' AND loop_id='L0'")[0]
        t.event('committed','R6',decide,operator='<=',result=met,selected='finish' if met else 'repeat')
        t.publish(decide,'met','met:R6',met,['value','goal'],unit=None)
        move(db,'decide','done')
        if not met and left:
            t.close('R6','repeat',left,'above_target')
            kill('between_rounds',crash)
            t.enter('R7','L0','root',7)
            t.bind('R7','root','public:R6','carry')
            queue(db,'next:7','start_body','R7')
            return 'R7'
        reason='target_met' if met else 'budget_exhausted'
        requested='target_met' if met else 'repeat'
        t.ins('round_close','A','R6',t.seq,requested,reason,reason,left)
        t.event('round_close','R6',requested=requested,effective=reason,reason=reason,remaining=left)
        m={'reason':reason,'verified':'public:R6','digest':one(db,"SELECT digest FROM value_version WHERE run_id='A' AND version_id='public:R6'")[0]}
        t.ins('result_seal','A','root',t.seq,'completed' if met else 'partial',encode(m),digest(m),None)
        t.event('root_sealed','R6',reason=reason,digest=digest(m))
        queue(db,'end','render_end',None)
        return reason
    if action=='end':
        work(db,'end','ready')
        s=one(db,"SELECT * FROM result_seal WHERE run_id='A' AND inv_id='root'")
        m=json.loads(s['manifest_json'])
        guard(digest(m)==s['digest'] and s['consumed_seq'] is None,'bad final seal')
        v=one(db,"SELECT * FROM value_version WHERE run_id='A' AND version_id=?",(m['verified'],))
        guard(digest([v['type_ref'],v['unit'],t.value(v['version_id'])])==m['digest'],'bad final value')
        db.execute("UPDATE result_seal SET consumed_seq=? WHERE run_id='A' AND inv_id='root'",(t.seq,))
        move(db,'end','done')
        t.event('run_completed',resultRef=m['verified'],execution=s['result_kind'],checks='failed')
        headstate(db,s['result_kind'],m['reason'])
        return t.value(m['verified'])
    return external(db,t,action,c)


def external(db,t,action,c):
    """Two isolated counterexamples. The adapters pass verified fixture records only."""
    w=work(db,'external','waiting ready')
    guard(w['kind']==('wait' if action.startswith('wait_') else 'effect'),'case mismatch')
    if action=='prepare':
        guard(w['state']=='ready','intent already prepared')
        t.ins('effect_intent','A','external','create','fixture','team','intent-A-create',
              digest({'change':'patch-41'}),t.seq,'prepared',None)
        move(db,'external','waiting')
        queue(db,'send','provider_send',None,'external')
        t.event('intent_prepared',op='external',key='intent-A-create')
        return 'intent-A-create'
    if action=='arm_send':
        work(db,'send','ready')
        guard(db.execute("UPDATE effect_intent SET state='in_flight' WHERE state='prepared' AND run_id='A'").rowcount==1,'send already claimed')
        move(db,'send','done')
        queue(db,'resolve','lookup_receipt',None,'external','waiting')
        t.event('dispatch_armed',op='external')
        headstate(db,'waiting','await_receipt')
        return 'intent-A-create'
    if action=='reconcile':
        work(db,'resolve','waiting')
        intent=one(db,"SELECT * FROM effect_intent WHERE run_id='A' AND state='in_flight'")
        receipt=c.get('receipt')
        if receipt is None:
            db.execute("UPDATE effect_intent SET state='unknown' WHERE run_id='A'")
            return fence_all(db,t,'blocked','effect_unknown')
        fields={'provider','account','intent_key','request_digest'}
        guard(type(receipt) is dict and receipt.keys()==fields|{'external_ref'}
              and all(receipt[k]==intent[k] for k in fields)
              and text_key(receipt.get('external_ref')),'mismatched receipt')
        ref=receipt['external_ref']
        db.execute("UPDATE effect_intent SET state='confirmed',external_ref=? WHERE run_id='A'",(ref,))
        move(db,'resolve','done')
        move(db,'external','done')
        t.event('committed',op='external',effectRef=ref)
        headstate(db,'completed','effect_confirmed')
        return ref
    if action=='wait_open':
        guard(w['state']=='ready','wait is already registered')
        t.ins('wait_slot','A','external','fixture','team','pr41','h2','merge',100,'open',None,None)
        move(db,'external','waiting')
        headstate(db,'waiting','provider_event')
        t.event('wait_registered',op='external',deadline=100)
        return 100
    if action=='wait_resolve':
        r=one(db,"SELECT * FROM wait_slot WHERE state='open' AND run_id='A'")
        # This fixture admits verified delivery records only. Matching is checked
        # in the same writer lock that protects timeout and registration.
        m=db.execute("""SELECT i.* FROM inbox i JOIN wait_slot w
             USING(provider,account,resource,head_ref,event_kind)
             WHERE w.run_id='A' AND i.committed_at<=w.deadline AND i.committed_at<=?
             ORDER BY i.committed_at,i.commit_order LIMIT 1""",(c['now'],)).fetchone()
        guard(m or c['now']>=r['deadline'],'too early for timeout')
        decision='matched' if m else 'timeout'
        db.execute("UPDATE wait_slot SET state=?,delivery_order=?,resolved_seq=? WHERE run_id='A'",
                   (decision,m['commit_order'] if m else None,t.seq))
        move(db,'external','done')
        t.event('committed',op='external',outcome=decision)
        headstate(db,'completed' if m else 'blocked','verified_merge' if m else 'merge_timeout')
        return decision
    raise Conflict('unsupported command')

def inbox(db,delivery,at,head_ref='h2',account='team',resource='pr41'):
    # Test-only clock and already-authenticated adapter. Production stamps time
    # after acquiring the same serialization boundary as the timeout worker.
    tick(at)
    guard(all(text_key(k) for k in (delivery,head_ref,account,resource)),'invalid delivery')
    db.execute('BEGIN IMMEDIATE')
    try:
        guard(one(db,"SELECT plan_ref FROM run WHERE run_id='A'")[0]=='wait@1','wrong plan')
        key=('fixture',account,delivery)
        d=digest([*key,resource,'merge',head_ref])
        existing=db.execute("SELECT * FROM inbox WHERE provider=? AND account=? AND delivery_id=?",key).fetchone()
        if existing:
            guard(existing['payload_digest']==d,'delivery conflict')
            order=existing['commit_order']
        else:
            guard(at>=head(db)['last_tick'] and
                  at>=one(db,'SELECT coalesce(max(committed_at),0) FROM inbox')[0],'backdated delivery')
            order=db.execute("INSERT INTO inbox VALUES(NULL,?,?,?,?,?,?,?,?)",
                             (*key,resource,'merge',head_ref,at,d)).lastrowid
        db.commit()
        return order
    except BaseException:
        db.rollback()
        raise

def provider_once(path,intent):
    """Separate local store models a provider that can resolve by stable key."""
    key=tuple(intent[k] for k in ('provider','account','intent_key'))
    with closing(sqlite3.connect(path)) as p, p:
        p.execute("""CREATE TABLE IF NOT EXISTS receipts(provider,account,intent_key,
                  request_digest,external_ref,PRIMARY KEY(provider,account,intent_key))""")
        p.execute("""INSERT INTO receipts VALUES(?,?,?,?,?)
                  ON CONFLICT(provider,account,intent_key) DO NOTHING""",
                  (*key,intent['request_digest'],'fixture/pr/41'))
        saved=one(p,"""SELECT request_digest,external_ref FROM receipts
                  WHERE provider=? AND account=? AND intent_key=?""",key)
        guard(saved[0]==intent['request_digest'],'provider key conflict')
        return saved[1]

def lookup(path,key='intent-A-create'):
    path=Path(path).resolve()
    if not path.exists():
        return None
    p=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    p.row_factory=sqlite3.Row
    try:
        if not p.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'").fetchone():
            return None
        r=p.execute("SELECT * FROM receipts WHERE provider='fixture' AND account='team' AND intent_key=?",(key,)).fetchone()
        return dict(r) if r else None
    finally:
        p.close()

def history():
    """Normal command transcript. Each receipt is durable under its original key."""
    commands=[
        ('bind',0,{}),
        ('claim',1,dict(token='gate-before',worker='w1')),
        ('timeout',61,dict(worker='w1',epoch=1,attempt=1)),
        ('claim',62,dict(worker='w2')),
        ('result',63,dict(worker='w2',epoch=2,attempt=2)),
        ('seal',64,dict(token='gate-after_commit')),
        ('consume',65,{}),
        ('decide',66,{}),
        ('end',67,{})]
    return [dict(action=a,now=now,id='request-'+str(i+1),expected=45+i,generation=1,
                 actor='debugger' if 'token' in kw else 'host',**kw)
            for i,(a,now,kw) in enumerate(commands)]



def recovery_plan(db,now):
    """Read-only advice for one fixture run. No provider, claim or lease mutation."""
    db.execute('BEGIN')
    try:
        h=head(db)
        validate_head(db,h)
        validate_clock(db,h,now)
        advice=[]
        if h['status'] in TERMINAL:
            return ['read_only:'+h['status']]
        if h['status']=='stopping':
            return ['drain_and_reconcile']
        for w in active_work(db,h):
            phase=w['state']
            job=w['work_id']
            reserve=0
            if job=='bind':
                reserve=300
            elif phase=='retry_wait' and now>=w['due']:
                reserve=60+retry_delay(w['attempt_no']+1)
            elif phase=='leased' and now>=w['lease_until']:
                reserve=retry_delay(w['attempt_no'])
            if now+reserve>=2**63:
                advice.append('clock_exhausted:'+job)
            elif phase=='held' and w['kind']=='arm':
                # The two-arm test fixture uses explicit unhold, without a
                # debugger token or expiry. Never infer a release on restart.
                advice.append('keep_held:'+job)
            elif phase=='held':
                p=one(db,"SELECT * FROM pause_gate WHERE run_id='A' AND work_id=? AND resolution IS NULL",(job,))
                check_gate(w,p)
                advice.append(('keep_pause:' if now<p['expires_at'] else 'expire_pause:')+job)
            elif phase=='leased':
                advice.append(('honor_lease:' if now<w['lease_until'] else 'timeout_pure:')+job)
            elif phase=='retry_wait':
                advice.append(('respect_backoff:' if now<w['due'] else 'claim_retry:')+job)
            elif phase=='ready':
                if job=='send':
                    one(db,"SELECT 1 FROM effect_intent WHERE run_id='A' AND op_id=? AND state='prepared'",(w['op_id'],))
                if job=='consume' or job=='end':
                    inv='I6' if job=='consume' else 'root'
                    seal=one(db,"SELECT * FROM result_seal WHERE inv_id=? AND run_id='A' AND consumed_seq IS NULL",(inv,))
                    guard(digest(json.loads(seal['manifest_json']))==seal['digest'],'invalid manifest')
                advice.append('dispatch:'+job)
            elif w['kind']=='lookup_receipt':
                one(db,"SELECT 1 FROM effect_intent WHERE run_id='A' AND op_id=? AND state='in_flight'",(w['op_id'],))
                advice.append('reconcile_only')
            elif w['kind']=='wait':
                one(db,"SELECT 1 FROM wait_slot WHERE run_id='A' AND op_id=? AND state='open'",(w['op_id'],))
                advice.append('drain_inbox_then_check_deadline')
            elif w['kind'] not in ('child_call','effect'):
                raise Conflict('unexpected wait')
        guard(advice,'no accountable continuation')
        return advice
    finally:
        db.rollback()

