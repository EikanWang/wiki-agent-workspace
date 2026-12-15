"""M0, conversion, card and evidence regressions. Disposable stores and synthetic rows only."""
import csv
from copy import deepcopy
import http.client
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

class Regressions(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.path=self.folder/'store.sqlite3'

    def sql(self,stmt):
        with store.connection(self.path) as db:
            return [tuple(r) for r in db.execute(stmt)]

    def test_first_install_drift(self):
        folder=self.folder/'sql'
        shutil.copytree(store.MIGRATIONS,folder)
        file=folder/'002_probe.sql'
        original=file.read_text(encoding='utf8')
        file.write_text(original.replace('CREATE INDEX probe_ready ON probe_job(state);',''),encoding='utf8')
        with self.assertRaises(store.Invalid):
            store.migrate(self.path,folder)
        self.assertFalse(self.path.exists())
        file.write_bytes(original.replace('\n','\r\n').encode())
        self.assertEqual(store.migrate(self.path,folder)['applied'],2)

    def test_partial_catalog_upgrade(self):
        first=store.plan()[0]
        with store.connection(self.path,True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS schema_migration(version INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, digest TEXT NOT NULL) STRICT')
            db.executescript(first[3])
            db.execute("INSERT INTO schema_migration VALUES (?,?,?)",first[:3])
        self.assertEqual(store.migrate(self.path),{'version':2,'applied':1})
        self.assertTrue(store.seed(self.path)['ready'])

    def test_detect_installed_index_drift(self):
        store.initialize(self.path)
        self.sql('DROP INDEX probe_ready')
        self.sql('CREATE INDEX probe_ready ON probe_job(run_id)')
        for fn in [store.status,store.initialize,store.migrate]:
            with self.assertRaises(store.Invalid):
                fn(self.path)
        self.assertEqual(self.sql("PRAGMA index_info('probe_ready')")[0][-1],'run_id')

    def test_empty_and_failing_upgrade_group(self):
        store.initialize(self.path)
        folder=self.folder/'sql'
        shutil.copytree(store.MIGRATIONS,folder)
        (folder/'003_draft.sql').write_text("CREATE TABLE draft(id TEXT) STRICT\n")
        last=folder/'004_action.sql'
        for sql in ('-- reserved\n','INSERT INTO nonexistent VALUES(1)'):
            last.write_text(sql)
            with self.assertRaises((store.Invalid,sqlite3.Error)):
                store.migrate(self.path,folder)
            self.assertEqual(self.sql('SELECT count(*) FROM schema_migration'),[(2,)])
            self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='draft'"),[])
            self.assertTrue(store.status(self.path)['ready'])

    def test_http_contract(self):
        store.initialize(self.path)
        with server(self.path) as port:
            def submit(body,extra=()):
                conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
                try:
                    conn.putrequest('POST','/api/probes')
                    conn.putheader('Content-Type','application/json')
                    conn.putheader('Content-Length',str(len(body)))
                    for key,value in extra: conn.putheader(key,value)
                    conn.endheaders(body)
                    response=conn.getresponse()
                    response.read()
                    return response.status
                finally:
                    conn.close()
            body='{"key":"first","value":7}'
            self.assertEqual(submit(body.encode('utf-16')),400)
            self.assertEqual(submit(body.encode(),[('Content-Length',str(len(body)))]),400)
            self.assertEqual(submit(body.encode(),[('Content-Type','text/plain')]),400)
            self.assertEqual(submit(body.encode(),[('Origin','http://127.0.0.1:'+str(port)),('Origin','null')]),403)
            self.assertEqual(self.sql('SELECT count(*) FROM probe_run'),[(0,)])
            self.assertEqual(submit(body.encode()),202)

    @unittest.skipUnless(shutil.which("node"),"optional Node.js form check")
    def test_ui_retry_key_and_stale_result(self):
        test="""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const el={},requests=[];
let keys=0;
const dom={querySelector:s=>el[s]??={replaceChildren(...children){this.children=children}},createElement:()=>({})};
const sandbox={document:dom,crypto:{randomUUID:()=>String(++keys)},fetch:async(path,p)=>{
  let data={store:'store',schema:2};
  if(p?.method==='POST'){
    requests.push(JSON.parse(p.body));
    if(requests.length===1)throw Error('Uncertain response');
    data={id:'a'.repeat(32)};
  }else if(path!=='/health') data={id:'a'.repeat(32),value:7,result:8,state:'completed',events:[{kind:'queued'},{kind:'completed'}]};
  return {ok:true,json:async()=>data};
}};
(async()=>{
  await vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),sandbox);
  const field=el['#value'],submit=()=>el.form.onsubmit({preventDefault(){}});
  field.valueAsNumber=7;
  await submit();
  assert.equal(el.button.textContent,'Retry request');
  await submit();
  assert.equal(requests[0].key,requests[1].key);
  assert.equal(el['#result'].textContent,8);
  assert.equal(el.ol.children.length,2);
  field.valueAsNumber=9;field.oninput();
  assert.equal(el.ol.children.length,0);
  assert.equal(el['#result'].textContent,'–');
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
        subprocess.run(['node','-e',test],cwd=store.ROOT,timeout=10,check=True)

    def test_card_versions_and_usage_are_strictly_typed(self):
        data=card_probe.load('W01')['examples'][0]
        for version in (True,1.0,'1'):
            with self.assertRaises(ValueError):
                card_probe.reply('W01',data['request'],version)
        self.assertEqual(card_probe.reply('W01',data['request'],1),data['response'])

        self.assertEqual(usage.calculate('request',[0,None]),[0,1,2,None])
        for scope,calls in [('missing',[0]),('request',[False]),('request',[1.0]),('request',[-2])]:
            with self.assertRaises(ValueError):
                usage.calculate(scope,calls)
        with self.assertRaises(ValueError):
            usage.verify([])

    def test_pin_types_and_wrapper_fields(self):
        old=conversion.obj('graphs/candidate.json')
        p,c,b=[conversion.obj('conversion/'+n+'.json') for n in ('parent','child','binding')]
        conversion.validate(old,p,c,b)
        for path,value in [('source.revision',True),('workflowAgent.revision',1.0),
                           ('workflowAgent.workflow.revision',True),('workflowAgent.skill','undeclared'),
                           ('registry.unused',[])]:
            bad=deepcopy(b)
            fields=path.split('.')
            obj=bad
            for f in fields[:-1]:obj=obj[f]
            obj[fields[-1]]=value
            with self.assertRaises(ValueError):
                conversion.validate(old,p,c,bad)
        with self.assertRaises(ValueError):
            conversion.validate(old,p,dict(c,schemaVersion=4.0),b)

    def test_schema_one_type(self):
        a=conversion.obj('conversion/legacy-source.json')
        b=conversion.obj('conversion/legacy-manifest.json')
        target=conversion.obj('graphs/wiki-evidence-review.json')
        raw=(ROOT/'fixtures/conversion/legacy-source.json').read_bytes()
        with self.assertRaises(ValueError):
            conversion.validate_legacy(a,dict(b,schemaVersion=True),target,raw)

    def pilot(self,*args,ok):
        result=subprocess.run([sys.executable,'-B',str(ROOT/'tools/check_pilot.py'),*args],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode==0,ok,result.stdout+result.stderr)

    def test_evidence_template_is_create_only(self):
        # A disposable script tree also protects evidence when run on older versions.
        for name in ['acceptance','fixtures','tools','contracts']:
            shutil.copytree(ROOT/name,self.folder/name)
        for name in ['Parallel_Delivery.md','Workcards.csv']:
            shutil.copy(ROOT/name,self.folder/name)
        target=self.folder/'acceptance/M1_Evidence.csv'
        original=target.read_bytes()
        def generate(*args):
            return subprocess.run([sys.executable,'-B',str(self.folder/'tools/check_pilot.py'),'--template',*args],
                                  capture_output=True,timeout=10)
        target.write_bytes(b'previous results')
        self.assertNotEqual(generate().returncode,0)
        self.assertEqual(target.read_bytes(),b'previous results')
        new=self.folder/'new.csv'
        self.assertEqual(generate(new).returncode,0)
        self.assertEqual(new.read_bytes(),original)
        self.assertNotEqual(generate(new).returncode,0)

    def test_pilot_input_shape_and_store_ids(self):
        file=self.folder/'filled.csv'
        data=conversion.rows(ROOT/'acceptance/M1_Evidence.csv')
        def write():
            with file.open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
        for row in data:
            row.update(Owner='fixture',Build='sample',Status='pass',Evidence='shape only')
        g6=next(r for r in data if r['ID']=='G6')
        g6.update(StoreA='store',StoreB=' STORE ')
        write();self.pilot(file,ok=False)
        g6['StoreB']='second';write();self.pilot(file,ok=True)
        self.pilot(file,'extra.csv',ok=False)
        for row in data:row['DuplicateStatus']='unknown'
        write();self.pilot(file,ok=False)

if __name__=='__main__':
    sys.dont_write_bytecode=True
    with tempfile.TemporaryDirectory() as directory:
        repo=Path(directory)/'local'
        subprocess.run([sys.executable,'-B',str(ROOT/'bootstrap.py'),str(repo)],check=True,timeout=10,stdout=subprocess.DEVNULL)
        os.environ['STUDIO_DB']=str(repo/'var'/'m0.sqlite3')
        sys.path[:0]=[str(repo),str(repo/'tests')]
        from studio import store
        from test_foundation import server
        import check_conversion as conversion,card_probe,check_usage as usage
        unittest.main(verbosity=2)
