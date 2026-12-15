"""T14 local two-arm fixture. A single fork F in a linear root, with explicit causes."""
from example import encode
from recovery import guard, queue, work, move, one, headstate, fence_all, kill, digest

ARMS = ('correctness', 'benchmark')
SCHEMA = """
CREATE TABLE arm_arrival(
 run_id TEXT, fork_id TEXT, arm TEXT CHECK(arm IN ('correctness','benchmark')),
 result_version TEXT NOT NULL, event_id TEXT NOT NULL, CHECK(fork_id='F'),
 PRIMARY KEY(run_id,fork_id,arm),
 FOREIGN KEY(run_id,result_version) REFERENCES value_version,
 FOREIGN KEY(run_id,event_id) REFERENCES event
) STRICT;
CREATE TRIGGER arrival_source BEFORE INSERT ON arm_arrival WHEN NOT EXISTS(
 SELECT 1 FROM value_version v JOIN event e ON e.run_id=v.run_id AND e.op_id=v.producer_op
 JOIN operation o ON o.run_id=v.run_id AND o.op_id=v.producer_op
 WHERE v.run_id=NEW.run_id AND v.version_id=NEW.result_version AND v.producer_op=NEW.arm
 AND o.branch_ref=NEW.fork_id||'/'||NEW.arm AND v.output_port='ok' AND v.type_ref='Bool'
 AND v.unit IS NULL AND v.payload_json IN ('true','false')
 AND e.event_id=NEW.event_id AND e.kind='committed' AND e.seq=v.published)
 BEGIN SELECT RAISE(ABORT,'arm result identity mismatch'); END;
CREATE TRIGGER keep_arrival BEFORE UPDATE ON arm_arrival BEGIN SELECT RAISE(ABORT,'immutable arrival'); END;
CREATE TRIGGER retain_arrival BEFORE DELETE ON arm_arrival BEGIN SELECT RAISE(ABORT,'immutable arrival'); END;
"""

def arm_list(t, op, port):
    t.ins('value_version','A',op+'.arms',op+'.'+port,op,port,'ArmList',None,'workflow',
          encode(ARMS),digest(['ArmList',None,ARMS]),t.seq)

def perform(db,t,c,crash):
    guard(one(db,"SELECT plan_ref FROM run WHERE run_id='A'")[0]=='join@1','wrong plan')
    guard(c.get('fork')=='F','wrong fork')
    action=c['action']
    if action=='fork_open':
        guard(c.get('hold') is None or c['hold'] in ARMS,'unknown held arm')
        work(db,'external','ready')
        move(db,'external','done')
        t.event('committed',op='external',fork='F')
        arm_list(t,'external','openedArms')
        fork_event=t.prev
        for arm in ARMS:
            held=arm==c.get('hold')
            t.prev=fork_event
            t.ins('operation','A',arm,'root',None,'join@1/'+arm,'F/'+arm,'F/'+arm,arm+'@1',t.seq)
            t.event('bound',op=arm,relation='fork',held=held)
            queue(db,arm,'arm',None,arm,'held' if held else 'ready')
        return list(ARMS)
    arm=c.get('arm')
    guard(arm in ARMS,'wrong arm')
    t.prev=one(db,"SELECT event_id FROM event WHERE op_id=? ORDER BY seq DESC,ord DESC LIMIT 1",(arm,))[0]
    if action=='fork_unhold':
        work(db,arm,'held')
        move(db,arm,'ready')
        headstate(db,'running')
        t.event('arm_released',op=arm)
        return arm
    if action=='fork_fail':
        work(db,arm,'ready')
        t.event('failed',op=arm)
        return fence_all(db,t,'failed','arm_failed')
    guard(action=='fork_arrive' and type(c.get('result')) is bool,'invalid arrival')
    old=db.execute("SELECT payload_json FROM arm_arrival a JOIN value_version v ON v.run_id=a.run_id AND v.version_id=a.result_version WHERE a.run_id='A' AND a.fork_id='F' AND a.arm=?",(arm,)).fetchone()
    if old:
        guard(old[0]==encode(c['result']),'conflicting arrival')
        t.event('duplicate_arrival',op=arm)
        return 'duplicate'
    work(db,arm,'ready')
    move(db,arm,'done')
    eid=t.event('committed',op=arm)
    t.publish(arm,'ok',arm+'.ok',c['result'],unit=None)
    t.ins('arm_arrival','A','F',arm,arm+'.ok',eid)
    arrived={r['arm']:r for r in db.execute("SELECT * FROM arm_arrival WHERE run_id='A' AND fork_id='F'")}
    if len(arrived)<len(ARMS):
        if not db.execute("SELECT 1 FROM work_item WHERE state='ready'").fetchone():
            headstate(db,'waiting','held_arm')
        return 'waiting'
    kill('last_arrival',crash)
    t.prev=None
    t.op('join','root',None,'join@1/Join',{a:(arrived[a]['result_version'],'join') for a in ARMS})
    for a in ARMS:
        t.ins('cause','A',arrived[a]['event_id'],t.prev,'join')
    t.event('committed',op='join',ordered=list(ARMS))
    arm_list(t,'join','completedArms')
    # Completion is derived from the presence of each named result, even false.
    for a in ARMS:
        t.ins('derivation','A','join','completedArms',a,0,'present@1')
    queue(db,'successor','after_join',None)
    return 'joined'

