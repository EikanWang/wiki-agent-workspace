import unittest
import sqlite3
import json
from example import BASE,fixture,query,encode,export

demo = json.loads((BASE/'selection.json').read_text(encoding='utf8'))

class Nested(unittest.TestCase):
    def setUp(self):
        self.db=fixture()
        self.q=lambda index,**kw:query(self.db,index,**kw)
    def tearDown(self):
        self.db.close()
    def reject(self,sql):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql)
    def test_reference_counts_and_integrity(self):
        self.assertFalse(list(self.db.execute('PRAGMA foreign_key_check')))
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        d=export(self.db)
        self.assertEqual([len(d[k]) for k in ('invocation','loop_instance','round_instance','event')],[8,8,18,199])
    def test_exact_selection(self):
        sel=demo['selection']
        ev,=self.q(7,run=sel['ownerRun'],event=sel['eventId'],cut=sel['asOfCommit'])
        path=self.q(1,round=ev['round_id'],cut=sel['asOfCommit'])
        expected=demo['expectedResolution']
        self.assertEqual([dict(invocation=r['inv_id'],loopInstance=r['loop_id'],loopDef=r['loop_def'],roundId=r['round_id'],localNo=r['local_no']) for r in path],expected['path'])
        self.assertEqual((ev['op_id'],ev['attempt_no'],ev['kind'],ev['node_def'],ev['branch_ref']),
                        tuple(expected[k] for k in ['operation','attempt','eventKind','nodeDef','branchRef']))
        self.assertEqual(self.q(7,event='e50.1',cut=49),[])
        self.assertEqual(self.q(7,event='e50.1',run='other'),[])
    def test_breakpoint_scope_and_assertion(self):
        b=demo['breakpoint']
        hits=[]
        for e in self.db.execute("select * from operation where node_def=? and branch_ref=?",(b['nodeDef'],b['branchRef'])):
            path=self.q(1,round=e['round_id'])
            if [(r['loop_def'],r['local_no']) for r in path]!=[(r['loopDef'],r['localNo']) for r in b['path']]:continue
            call,=self.db.execute('select o.node_def from invocation i join operation o on i.run_id=o.run_id and i.caller_op=o.op_id where i.run_id=? and i.inv_id=?',(e['run_id'],e['inv_id']))
            self.assertEqual(call[0],b['path'][1]['callSite'])
            pred=b['predicate']
            current={r['port']:r for r in self.q(6,op=e['op_id'],cut=e['bound'])}
            if json.loads(current[pred['port']]['payload_json'])==pred['value'] and current[pred['port']]['unit']==pred['unit']:
                hits.append(e['op_id'])
        self.assertEqual(hits,['check:R6.5'])
        a=demo['assertion']
        result,=[r for r in self.q(6,op=hits[0]) if r['direction']=='out' and r['port']==a['port']]
        self.assertEqual(result['unit'],a['unit'])
        self.assertGreater(json.loads(result['payload_json']),a['value'])
        self.assertEqual(result['version_id'],demo['selection']['focusVersion'])
    def test_retry_one_operation_one_snapshot(self):
        rows=self.q(5,op='check:R6.5')
        self.assertEqual([r['attempt_no'] for r in rows if r['kind']=='attempt_started'],[1,2])
        self.assertEqual([r['attempt_no'] for r in rows if r['kind']=='committed'],[2])
        self.assertEqual(self.q(6,op='check:R6.5',cut=46),self.q(6,op='check:R6.5',cut=49))
        self.assertEqual(len(self.q(6,op='check:R6.5',cut=50)),4)
        self.reject("insert into event values('A','dup',90,0,'committed','check:R6.5',2,'R6.5','{}')")
    def test_two_local_first_rounds(self):
        self.assertNotEqual(self.q(2,loop='L5',n=1)[0]['round_id'],self.q(2,loop='L6',n=1)[0]['round_id'])
        self.assertFalse(self.q(2,loop='L6',n=6))
        self.assertFalse(self.q(2,loop='L0',n=7,cut=52))
        self.assertIsNone(self.q(2,loop='L0',n=6,cut=52)[0]['effective'])
        self.assertEqual(self.q(2,loop='L0',n=6,cut=53)[0]['effective'],'repeat')
    def test_no_future_output_or_premature_return(self):
        self.assertFalse(self.q(3,v='verified:R6.5',cut=49))
        self.assertFalse(self.q(3,v='public:R6',cut=51))
        self.assertTrue(self.q(3,v='public:R6',cut=52))
        self.assertFalse(self.q(3,v='base:R7',cut=52))
        self.assertTrue(self.q(3,v='base:R7',cut=53))
        self.reject("insert into event values('A','dup',99,1,'return_consumed','call:6',null,'R6','{}')")
    def test_upstream_values_and_reads_differ(self):
        chain=self.q(3,v='base:R7')
        first={r['version_id']:json.loads(r['payload_json']) for r in chain}
        for v in ['base:R7','public:R6','verified:R6.5','sample:R6.5']: self.assertEqual(first[v],76)
        self.assertEqual(first['base:R6.5'],80)
        self.assertNotIn('sample:R6.1',first)
        self.assertEqual(self.q(4,v='sample:R6.1')[0]['consumer_op'],'check:R6.1')
        self.assertIn('sample:R6.1',[r['version_id'] for r in self.q(3,v='saved:R6.1')])
    def test_raw_types_and_consumers(self):
        vals={r['version_id']:json.loads(r['payload_json']) for r in self.db.execute('select * from value_version')}
        self.assertIs(vals['met:R6'],False)
        self.assertEqual(vals['saved:R6.1'],0)
        self.assertEqual(set(r['kind'] for r in self.q(4,v='public:R6')),{'carry','predicate'})
        self.assertFalse(self.q(4,v='public:R6',cut=52))
    def test_immutable_input_and_no_future_reads(self):
        self.reject("update input_edge set source_version='initial' where consumer_op='check:R6.5'")
        self.reject("update value_version set payload_json='70' where version_id='verified:R6.5'")
        self.reject("insert into input_edge values('A','check:R6.5','late',0,'base:R7','read','id@1',46)")
        self.reject("insert into value_version values('A','bogus','sample','check:R6.5','bad','LatencyUs','µs','workflow','76','abc',48)")
    def test_repeat_and_duplicate_delivery(self):
        self.reject("insert into round_instance values('A','extra','L6','I6',6,90)")
        self.reject("insert into round_instance values('A','dup','L6','I6',5,44)")
        self.reject("insert into round_instance values('A','bad','L5','I5',2,99)")
        self.reject("insert into invocation values('A','copy','engineer@1','call:6',99)")
    def test_arbitrary_depth_and_sibling_identity(self):
        for n in (1,2):
            op,inv,loop,rid=f'c{n}',f'ix{n}',f'lx{n}',f'rx{n}'
            self.db.execute('insert into operation values(?,?,?,?,?,?,?,?,?)',('A',op,'I6','R6.5','helper',f'fork1/arm{n}',f'tok{n}','helper@1',47))
            self.db.execute('insert into invocation values(?,?,?,?,?)',('A',inv,'helper@1',op,47))
            self.db.execute('insert into loop_instance values(?,?,?,?,?,?,?,?,?)',('A',loop,inv,'helper@1/test','R6.5',f'fork1/arm{n}','entry',2,47))
            self.db.execute('insert into round_instance values(?,?,?,?,?,?)',('A',rid,loop,inv,1,47))
            self.assertEqual([r['local_no'] for r in self.q(1,round=rid)],[6,5,1])
        self.assertNotEqual(self.q(1,round='rx1')[-1]['branch_ref'],self.q(1,round='rx2')[-1]['branch_ref'])
    def test_cause_and_index(self):
        self.assertEqual(self.q(8,event='e50.1',cut=50)[0]['before_id'],'e50.0')
        self.assertFalse(self.q(8,event='e50.1',cut=49))
        sql='EXPLAIN QUERY PLAN SELECT round_id FROM round_instance WHERE run_id=? AND loop_id=? AND local_no=?'
        self.assertIn('SEARCH',self.db.execute(sql,('A','L6',5)).fetchone()[3])

if __name__=='__main__':
    unittest.main(verbosity=2)
