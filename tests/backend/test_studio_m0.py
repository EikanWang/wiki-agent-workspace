"""Agent Studio M0 diagnostic path: store ledger, probe worker, CLI and the browser probe (F01, F02)."""
import concurrent.futures
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from backend.app.studio import probe as worker, store

REPO = Path(__file__).resolve().parents[2]

@contextmanager
def server(path):
    env=dict(os.environ, STUDIO_DB=str(path))
    process=subprocess.Popen([sys.executable,"-u","-m","backend.app.studio","serve-probe","--port","0"],
            cwd=REPO,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        line=process.stdout.readline()
        if not line:
            raise AssertionError(process.stderr.read())
        meta=json.loads(line)
        yield int(meta["url"].split(":")[-1])
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()
        process.stderr.close()

def request(port,path,body=None):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        conn.request("GET" if body is None else "POST",path,
                     body=None if body is None else json.dumps(body),
                     headers={} if body is None else {"Content-Type":"application/json"})
        res=conn.getresponse()
        payload=res.read()
        return res.status,json.loads(payload) if res.getheader("Content-Type").startswith("application/json") else payload
    finally:
        conn.close()

def await_result(port,rid):
    for _ in range(80):
        code,data=request(port,"/api/probes/"+rid)
        if code==200 and data["state"]=="completed":
            return data
        time.sleep(.05)
    raise AssertionError("completion timeout")

class Foundation(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"two words"/"test.sqlite3"

    def test_initialization_and_reentry(self):
        a=store.initialize(self.path)
        self.assertEqual(store.initialize(self.path),a)
        self.assertEqual(store.migrate(self.path)["applied"],0)
        with store.connection(self.path) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0],1)
            for table,count in [("project",1),("component_pin",1),("installation",1),("schema_migration",len(store.plan()))]:
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],count)

    def test_no_implicit_setup(self):
        with self.assertRaises(store.Invalid):
            store.status(self.path)
        self.assertFalse(self.path.exists())
        store.migrate(self.path)
        with self.assertRaises(store.Invalid):
            store.status(self.path)
        self.assertTrue(store.seed(self.path)["ready"])

    def test_unmanaged_file_untouched(self):
        self.path.parent.mkdir()
        with store.connection(self.path,True) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        with self.assertRaises(store.Invalid):
            store.migrate(self.path)
        with store.connection(self.path) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone()[0],"unrelated")

    def test_bad_migration_and_drift(self):
        folder=self.path.parent.parent/"sql"
        shutil.copytree(store.MIGRATIONS,folder)
        initial=store.initialize(self.path)
        bad=folder/f"{len(store.plan())+1:03}_bad.sql"
        bad.write_text("CREATE TABLE leaking(x TEXT)\nINSERT INTO missing VALUES(1)\n",encoding="utf-8")
        with self.assertRaises(sqlite3.Error):
            store.migrate(self.path,folder)
        with store.connection(self.path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='leaking'").fetchone())
        bad.unlink()
        (folder/"001_catalog.sql").write_text("SELECT 1\n",encoding="utf-8")
        with self.assertRaises(store.Invalid):
            store.migrate(self.path,folder)
        self.assertEqual(store.status(self.path),initial)

    def test_seed_mismatch(self):
        store.initialize(self.path)
        with store.connection(self.path) as db:
            db.execute("UPDATE component_pin SET digest='tampered'")
        with self.assertRaises(store.Invalid):
            store.seed(self.path)
        with self.assertRaises(store.Invalid):
            store.status(self.path)

    def test_fault_and_retry(self):
        store.initialize(self.path)
        rid=worker.enqueue("request",7,self.path)["id"]
        def fail():
            raise RuntimeError("fault during commit")
        with self.assertRaises(RuntimeError):
            worker.tick(self.path,fail)
        self.assertEqual(worker.get_run(rid,self.path)["state"],"queued")
        self.assertTrue(worker.tick(self.path))
        self.assertFalse(worker.tick(self.path))
        result=worker.get_run(rid,self.path)
        self.assertEqual(result["result"],8)
        self.assertEqual([e["kind"] for e in result["events"]],["queued","completed"])

    def test_concurrent_submission(self):
        store.initialize(self.path)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            ids=list(pool.map(lambda _:worker.enqueue("same",3,self.path)["id"],range(8)))
            self.assertEqual(len(set(ids)),1)
            self.assertEqual(sum(pool.map(lambda _:worker.tick(self.path),range(4))),1)
        with self.assertRaises(worker.Conflict):
            worker.enqueue("same",4,self.path)

    def test_restart_two_processes(self):
        meta=store.initialize(self.path)
        rid=worker.enqueue("offline",5,self.path)["id"]
        with server(self.path) as port:
            for resource in ("/","/style.css","/app.js"):
                self.assertEqual(request(port,resource)[0],200)
            self.assertEqual(request(port,"/health"),(200,meta))
            self.assertEqual(await_result(port,rid)["result"],6)
            req={"key":"web","value":7}
            code,ack=request(port,"/api/probes",req)
            self.assertEqual(code,202)
            done=await_result(port,ack["id"])
            self.assertEqual(done["result"],8)
            self.assertEqual(request(port,"/api/probes",dict(req,value=True))[0],400)
            self.assertEqual(request(port,"/api/probes",dict(req,role="owner"))[0],400)
        self.assertEqual(meta,store.initialize(self.path))
        with server(self.path) as port:
            self.assertEqual(request(port,"/health"),(200,meta))
            self.assertEqual(request(port,"/api/probes",req),(202,ack))
            self.assertEqual(request(port,"/api/probes",dict(req,value=8))[0],409)
            self.assertEqual(await_result(port,ack["id"]),done)
            self.assertEqual(len(done["events"]),2)
