"""Synthetic trace generator, not a workflow scheduler. Python 3.10+, SQLite 3.37+."""
import hashlib
import json
import sqlite3
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
QUERIES = [s.strip() for s in (BASE/'queries.sql').read_text(encoding='utf8').split(';') if s.strip()]

def query(db, q, **args):
    if type(q) is not int or not 1 <= q <= len(QUERIES):
        raise ValueError('invalid query number')
    # SQLite compares arbitrary TEXT above all numbers. Reject malformed cuts
    # before the engine can mistake a bad selection for unrestricted history.
    params=dict(run='A',cut=2**63-1) | args
    if set(params)!=set(re.findall(r':([a-z]+)\b',QUERIES[q-1])):
        raise ValueError('wrong lookup coordinates')
    for key,number in params.items():
        if key in ('cut','n'):
            if type(number) is not int or not int(key=='n') <= number < 2**63:
                raise ValueError('invalid '+key)
        elif type(number) is not str or not number.strip():
            raise ValueError('invalid '+key)
    if 'cut' in args:
        top=db.execute('SELECT max(seq) FROM event WHERE run_id=?',(params['run'],)).fetchone()[0]
        if top is not None and params['cut']>top:
            raise ValueError('cut exceeds committed history')
    return [dict(r) for r in db.execute(QUERIES[q-1], params)]

def setup():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript((BASE/'schema.sql').read_text(encoding='utf8'))
    return db

def encode(x):
    return json.dumps(x, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(',',':'))

class Trace:
    def __init__(self, db, outer_limit=7):
        self.db, self.seq, self.ordinal, self.prev = db, 1, 0, None
        self.ins('run','A','kernel-demo@1','fixture',None,None,None)
        self.ins('invocation','A','root','optimizer@1',None,1)
        self.ins('loop_instance','A','L0','root','optimizer@1/tune',None,'main','entry',outer_limit,1)
        self.event('run_started')
    def ins(self, table,*values):
        self.db.execute('INSERT INTO '+table+' VALUES ('+','.join('?' for _ in values)+')',values)
    def tick(self):
        self.seq+=1
        self.ordinal=0
    def event(self, kind, rid=None, op=None, attempt=None, relation='control', **facts):
        eid=f'e{self.seq}.{self.ordinal}'
        self.ins('event','A',eid,self.seq,self.ordinal,kind,op,attempt,rid,encode(facts))
        # This fixture has a single sequential arm. The explicit token, not
        # the neighboring sequence number, supplies the causal predecessor.
        if self.prev:
            self.ins('cause','A',self.prev,eid,relation)
        self.prev=eid
        self.ordinal+=1
        return eid
    def enter(self,rid,loop,inv,n):
        self.ins('round_instance','A',rid,loop,inv,n,self.seq)
        self.event('round_enter',rid,number=n)
    def close(self,rid,route,remaining,reason,requested=None):
        requested=requested or route
        self.ins('round_close','A',rid,self.seq,requested,route,reason,remaining)
        self.event('round_close',rid,requested=requested,effective=route,reason=reason,remaining=remaining)
    def op(self,oid,inv,rid,node,reads=None):
        self.ins('operation','A',oid,inv,rid,node,'main','activation:'+oid,node+'@1',self.seq)
        for port,(vid,kind) in (reads or {}).items():
            self.ins('input_edge','A',oid,port,0,vid,kind,'identity@1',self.seq)
        self.event('bound',rid,oid)
    def publish(self,op,port,vid,val,derived=(),visibility='workflow',unit='µs'):
        payload=encode(val)
        typ='LatencyUs' if unit and port!='saved' else 'DeltaUs' if unit else 'Bool'
        digest=hashlib.sha256(encode([typ,unit,val]).encode()).hexdigest()
        self.ins('value_version','A',vid,op.split(':')[0]+'.'+port,op,port,typ,unit,visibility,payload,digest,self.seq)
        for name in derived:
            self.ins('derivation','A',op,port,name,0,op.split(':')[0]+'@1')
    def bind(self,rid,inv,source,kind):
        op='slot:'+rid
        self.op(op,inv,rid,'@slot',{'from':(source,kind)})
        self.event('committed',rid,op)
        self.publish(op,'base','base:'+rid,self.value(source),['from'])
    def value(self,v):
        return json.loads(self.db.execute("SELECT payload_json FROM value_version WHERE run_id='A' AND version_id=?",(v,)).fetchone()[0])

def fixture(*, stop_at_sample=False, outer_limit=7, goal=70):
    if type(outer_limit) is not int or not 1<=outer_limit<=7 or type(goal) is not int or goal<0:
        raise ValueError('fixture supports one to seven Rounds and a nonnegative integer goal')
    if stop_at_sample and (outer_limit<6 or goal>=80):
        raise ValueError('requested sample is unreachable')
    db=setup()
    with db:
        t=Trace(db,outer_limit)
        t.op('seed','root',None,'@input')
        t.event('committed',op='seed')
        t.publish('seed','baseline','initial',130)
        t.publish('seed','target','goal',goal)
        t.enter('R1','L0','root',1)
        t.bind('R1','root','initial','initial')
        samples=[[120],[110],[100],[90],[80],[79,80,81,79,76],[69]]
        for i,local in enumerate(samples,1):
            rid,inv,loop,call=f'R{i}',f'I{i}',f'L{i}',f'call:{i}'
            t.tick()
            t.op(call,'root',rid,'optimizer@1/Engineer',{'base':('base:'+rid,'read')})
            t.ins('invocation','A',inv,'engineer@1',call,t.seq)
            t.event('child_wait',rid,call,child=inv)
            t.ins('loop_instance','A',loop,inv,'engineer@1/build',rid,'main','enter:'+call,5,t.seq)
            t.enter(rid+'.1',loop,inv,1)
            t.bind(rid+'.1',inv,'base:'+rid,'call')
            for j,observed in enumerate(local,1):
                child=rid+'.'+str(j)
                base=t.value('base:'+child)
                measure,op='measure:'+child,'check:'+child
                t.tick()
                t.op(measure,inv,child,'engineer@1/Measure',{'base':('base:'+child,'read')})
                t.event('committed',child,measure,observationRef='fixture/'+child)
                t.publish(measure,'sample','sample:'+child,observed,visibility='child')
                if stop_at_sample and (i,j)==(6,5):
                    return db
                t.tick()
                t.op(op,inv,child,'engineer@1/Check',{'base':('base:'+child,'read'),'sample':('sample:'+child,'read')})
                special=(i,j)==(6,5)
                if special:
                    t.event('breakpoint_before',child,op,rule='b1@1',intendedAttempt=1)
                    t.tick()
                for a in range(1,3 if special else 2):
                    t.ins('attempt','A',op,a,t.seq)
                    t.event('attempt_started',child,op,a)
                    t.tick()
                    if special and a==1:
                        t.event('retryable_error',child,op,a,reason='synthetic_timeout')
                        t.tick()
                        continue
                    ok=100*(base-observed)>=3*base
                    verified=observed if ok else base
                    saved=base-verified
                    t.event('committed',child,op,a,accepted=ok,minGainPercent=3)
                    t.publish(op,'verified','verified:'+child,verified,['base','sample'] if ok else ['base'])
                    t.publish(op,'saved','saved:'+child,saved,['base','sample'])
                    if special:
                        t.event('assertion',child,op,a,rule='check1@1',actualRef='verified:'+child,operator='<=',expected=70,unit='µs',verdict='fail',severity='required')
                        t.event('breakpoint_after',child,op,a,rule='break-on-fail@1')
                        t.tick()
                t.close(child,'accepted' if ok else 'repeat',5-j,'gain_ok' if ok else 'insufficient_gain')
                if not ok:
                    t.enter(f'{rid}.{j+1}',loop,inv,j+1)
                    t.bind(f'{rid}.{j+1}',inv,'verified:'+child,'carry')
                else:
                    t.event('child_sealed',child,op,result='completed',ports=['verified:'+child,'saved:'+child])
                    break
            t.tick()
            resume='return:'+rid
            t.op(resume,'root',rid,'@return',{'verified':('verified:'+child,'return'),'saved':('saved:'+child,'return')})
            t.event('return_consumed',rid,call,child=inv,adapter=resume,relation='return')
            t.event('committed',rid,call)
            t.event('committed',rid,resume)
            t.publish(resume,'verified','public:'+rid,verified,['verified'])
            t.publish(resume,'saved','delta:'+rid,saved,['saved'])
            t.tick()
            decide='decide:'+rid
            t.op(decide,'root',rid,'optimizer@1/Target',{'value':('public:'+rid,'predicate'),'goal':('goal','predicate')})
            met=verified<=goal
            t.event('committed',rid,decide,operator='<=',result=met,selected='finish' if met else 'repeat')
            t.publish(decide,'met','met:'+rid,met,['value','goal'],unit=None)
            left=outer_limit-i
            if met or left==0:
                reason='target_met' if met else 'budget_exhausted'
                t.close(rid,reason,left,reason,'target_met' if met else 'repeat')
                t.event('run_completed',resultRef='public:'+rid,
                        execution='completed' if met else 'partial',
                        checks='failed' if i>=6 else 'skipped')
                break
            t.close(rid,'repeat',left,'above_target')
            t.enter('R'+str(i+1),'L0','root',i+1)
            t.bind('R'+str(i+1),'root','public:'+rid,'carry')
    return db

def export(db):
    # Hold one snapshot across the tables. Preserve a caller-owned transaction.
    owned=not db.in_transaction
    if owned: db.execute('BEGIN')
    try: return _read_tables(db)
    finally:
        if owned: db.rollback()

def _read_tables(db):
    names=['run','invocation','loop_instance','round_instance','round_close','operation','attempt','event','cause','value_version','input_edge','derivation']
    data={n:[dict(r) for r in db.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in names}
    data['lineage']=[dict(r) for r in db.execute('SELECT * FROM lineage ORDER BY published,version_id,input_port')]
    return data

if __name__=='__main__':
    db=fixture()
    for record in query(db,5,op='check:R6.5'):
        print(record['event_id'],record['kind'],record['facts'])
    print('Ancestry',query(db,1,round='R6.5'))
    print('R7 baseline',query(db,3,v='base:R7')[:6])
    print('Final',query(db,6,op='return:R7')[-1])

