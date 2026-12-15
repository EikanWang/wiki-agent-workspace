"""Agent Systems V13.0 | write the M0 foundation to a new or empty working tree."""
from pathlib import Path
import argparse
import sys

FILES = {
'.gitignore': r'''var/
.venv/
__pycache__/
*.pyc
*.sqlite*
.env
''',
'AGENTS.md': r'''# New product repository

You own the local application and all missing modules. Read the V13.0 handoff alongside this repository. The generated M0 probe is diagnostic only. Implement the actual editor and scheduler from M1, then the other milestones. Keep a single UI shell, single policy authority and single scheduling path for authored workflows. Never present a diagnostic result as product acceptance.

Check with `python -m unittest discover -s tests -v` before and after changes. Add migrations in order, one statement per nonempty line. Use a fresh temporary database in each test. Keep versioned fixtures in source control and keep runtime data and secrets out. Preserve historical pins and independent observation evidence.
''',
'README.md': r'''# Agent Systems | M0

From this directory, run `python manage.py doctor`, `python manage.py init`, `python -m unittest discover -s tests -v` and `python manage.py serve` using Python 3.12 and SQLite 3.37+ with JSON support. Open http://127.0.0.1:8765/ and run the increment probe. Stop with Ctrl+C. Restart with the same serve command. The UI remembers the latest local ID when browser storage is available. Retry request reuses the original submission key until acknowledged. Retry status only polls the acknowledged run. Run `python manage.py read ID` to see it directly.

Use the default local database under var/ or set STUDIO_DB to a private, dedicated file path. Each test uses temporary storage. No packages to install, bundler, credentials or remote calls. If the database changes on the same address, reload the page and check its store identity. Use only on a trusted personal machine with synthetic data. The local HTTP host is for development. The probe proves M0 plumbing only. Follow the V13.0 implementation contract for M1–M6.
''',
'db/migrations/001_catalog.sql': r'''CREATE TABLE installation(singleton INTEGER PRIMARY KEY CHECK(singleton=1), store_id TEXT UNIQUE NOT NULL) STRICT;
CREATE TABLE project(project_id TEXT PRIMARY KEY, name TEXT NOT NULL) STRICT;
CREATE TABLE component_pin(project_id TEXT NOT NULL REFERENCES project, ref TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL, PRIMARY KEY(project_id,ref)) STRICT;
''',
'db/migrations/002_probe.sql': r'''CREATE TABLE probe_run(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, actor TEXT NOT NULL, request_key TEXT NOT NULL, value INTEGER NOT NULL CHECK(value BETWEEN 0 AND 1000000), ref TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','completed')), result INTEGER, FOREIGN KEY(project_id,ref) REFERENCES component_pin, UNIQUE(project_id,actor,request_key), CHECK((state='queued' AND result IS NULL) OR (state='completed' AND result IS NOT NULL))) STRICT;
CREATE TABLE probe_job(run_id TEXT PRIMARY KEY REFERENCES probe_run, state TEXT NOT NULL CHECK(state IN ('ready','done'))) STRICT;
CREATE TABLE probe_event(run_id TEXT NOT NULL REFERENCES probe_run, seq INTEGER NOT NULL CHECK(seq>0), kind TEXT NOT NULL, PRIMARY KEY(run_id,seq)) STRICT;
CREATE INDEX probe_ready ON probe_job(state);
''',
'fixtures/seed.json': r'''{"project":"local","name":"Local workspace","ref":"probe.increment@1","kind":"pure","handler":"increment","delta":1,"effects":[]}
''',
'manage.py': r'''"""From this repository root run python manage.py --help."""
import argparse
import json
import sqlite3
import sys
from studio import store, server, worker

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="command",required=True)
    commands={"doctor":store.doctor,"migrate":store.migrate,"seed":store.seed,
              "init":store.initialize,"status":store.status}
    for name in commands:
        sub.add_parser(name)
    sub.add_parser("serve").add_argument("--port",type=int,default=8765)
    item=sub.add_parser("enqueue")
    item.add_argument("--key",required=True)
    item.add_argument("--value",type=int,required=True)
    sub.add_parser("read").add_argument("id")
    args=p.parse_args()
    if args.command=="serve":
        return server.serve(args.port)
    if args.command in ("enqueue","read"):
        store.status()
        data=worker.enqueue(args.key,args.value) if args.command=="enqueue" else worker.get_run(args.id)
    else:
        data=commands[args.command]()
    print(json.dumps(data))

if __name__=="__main__":
    try:
        main()
    except (ValueError,sqlite3.Error,OSError,KeyError) as exc:
        sys.exit("startup or command failed: "+str(exc))
''',
'studio/__init__.py': r'''"""Local Agent Systems foundation."""
''',
'studio/server.py': r'''import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from .store import ROOT, status, require, unique_fields
from .worker import Conflict, enqueue, get_run, loop, validate_request

STATIC={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}

class Handler(BaseHTTPRequestHandler):
    def send(self,code,obj,mime="application/json"):
        data=obj if isinstance(obj,bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self,write):
        origin=self.server.origin
        if self.headers.get_all("Host")!=[origin[7:]] or self.headers.get_all("Origin",[origin])!=[origin]:
            return self.send(403,{"error":"origin"})
        parsing=write
        try:
            if write or self.path.startswith("/api/probes/"):
                if self.headers.get_all("X-Studio-Store",[self.server.store_id])!=[self.server.store_id]:
                    return self.send(409,{"error":"store_changed"})
            if write:
                if self.path!="/api/probes":
                    return self.send(404,{"error":"unknown path"})
                lengths=self.headers.get_all("Content-Length",[])
                require(len(lengths)==1 and re.fullmatch("[0-9]+",lengths[0]) and
                        "Transfer-Encoding" not in self.headers,"invalid body length")
                n=int(lengths[0])
                require(0<n<=1024 and len(self.headers.get_all("Content-Type",[]))==1
                        and self.headers.get_content_type()=="application/json","expected small JSON")
                body=self.rfile.read(n)
                require(len(body)==n,"incomplete body")
                obj=json.loads(body.decode("utf-8"),object_pairs_hook=unique_fields)
                require(isinstance(obj,dict) and set(obj)=={"key","value"},"wrong fields")
                validate_request(obj["key"],obj["value"])
                parsing=False
                if not self.server.worker.is_alive():
                    return self.send(503,{"error":"worker stopped"})
                return self.send(202,enqueue(obj["key"],obj["value"],expected_store=self.server.store_id))
            if self.path in STATIC:
                filename,mime=STATIC[self.path]
                return self.send(200,(ROOT/"web"/filename).read_bytes(),mime)
            if self.path=="/health":
                if not self.server.worker.is_alive():
                    return self.send(503,{"error":"worker stopped"})
                return self.send(200,status(expected_store=self.server.store_id))
            if re.fullmatch("/api/probes/[0-9a-f]{32}",self.path):
                return self.send(200,get_run(self.path.rsplit("/",1)[1],expected_store=self.server.store_id))
            return self.send(404,{"error":"unknown path"})
        except Conflict:
            self.send(409,{"error":"request_conflict"})
        except KeyError:
            self.send(404,{"error":"unknown run"})
        except (sqlite3.Error,OSError):
            self.send(503,{"error":"store unavailable"})
        except ValueError:
            self.send(400 if parsing else 503,{"error":"invalid input or store"})

    def do_GET(self):
        self.handle_api(False)
    def do_POST(self):
        self.handle_api(True)

def serve(port):
    require(0<=port<=65535,"bad port")
    info=status()
    stop=Event()
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as http:
        http.origin="http://127.0.0.1:"+str(http.server_port)
        http.store_id=info["store"]
        http.worker=Thread(target=loop,args=(stop,http.store_id),daemon=True)
        http.worker.start()
        print(json.dumps({"url":http.origin,**info}),flush=True)
        try:
            http.serve_forever(poll_interval=.2)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            http.worker.join(timeout=6)
''',
'studio/store.py': r'''import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from functools import lru_cache

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "db" / "migrations"
DB = Path(os.environ.get("STUDIO_DB") or ROOT / "var" / "studio.sqlite3").resolve()
SEED = ROOT / "fixtures" / "seed.json"
LEDGER = "CREATE TABLE IF NOT EXISTS schema_migration(version INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, digest TEXT NOT NULL) STRICT"
# Protect the initial application schema before the first ledger entry exists.
BASE = (
    ("001_catalog.sql","37afc2e703c89a4ef44115ab54665c246a9bddda7b2ad756b955a834b9108d46"),
    ("002_probe.sql","1554d4a19128d24ac2d1c27febc8ac7f52a259ac912ba91fdae4f3bd804628e4"),
)

class Invalid(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise Invalid(message)

def doctor():
    require(sys.version_info >= (3,12), "Python 3.12+ required")
    require(sqlite3.sqlite_version_info >= (3,37), "SQLite 3.37+ required")
    db = sqlite3.connect(":memory:")
    try:
        require(db.execute("SELECT json_valid('{}')").fetchone()[0], "JSON unavailable")
        db.execute("CREATE TABLE test(v INTEGER) STRICT")
    finally:
        db.close()
    return {"python":sys.version.split()[0],"sqlite":sqlite3.sqlite_version,"json":True,
            "db":str(DB),"profile":"local","externalEffects":False}

@contextmanager
def connection(path, create=False):
    if create:
        path.parent.mkdir(parents=True,exist_ok=True)
    require(create or path.is_file(),"not initialized, run python manage.py init")
    db = sqlite3.connect(path.as_uri()+("?mode=rwc" if create else "?mode=rw"),
                         uri=True,timeout=5,isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA synchronous=FULL")
        yield db
    finally:
        db.close()

@contextmanager
def atomic(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise

def sha(data):
    return hashlib.sha256(data.encode("utf-8")).hexdigest()

def plan(folder=MIGRATIONS):
    files = sorted(folder.glob("*.sql"))
    require(len(files)>=len(BASE),"missing base migration")
    result = []
    for index,f in enumerate(files,1):
        require(re.fullmatch(f"{index:03d}_[a-z0-9_]+[.]sql",f.name),"migration order")
        sql = f.read_text(encoding="utf-8")
        require(any(line.strip() and not line.lstrip().startswith("--") for line in sql.splitlines()),
                "empty migration")
        digest=sha(sql)
        if index<=len(BASE):
            require((f.name,digest)==BASE[index-1],"base migration drift")
        result.append((index,f.name,digest,sql))
    return result

def catalog(db):
    return tuple(tuple(row) for row in db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name,type"))

@lru_cache(maxsize=3)
def expected_catalog(scripts):
    # Compare the schema of the entire applied prefix. Reproduce its DDL
    # without replaying data writes against either store.

    db=sqlite3.connect(":memory:")
    try:
        db.execute(LEDGER)
        for sql in scripts:
            for statement in sql.splitlines():
                words=statement.split()
                if words and words[0].upper() in {"CREATE","ALTER","DROP"}:
                    db.execute(statement)
        return catalog(db)
    finally:
        db.close()

def current(db, steps):
    require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migration'").fetchone(),
            "missing migration ledger")
    applied = [tuple(row) for row in db.execute("SELECT version,name,digest FROM schema_migration ORDER BY version")]
    expected = [step[:3] for step in steps]
    require(applied==expected[:len(applied)],"unknown version or migration drift")
    require(catalog(db)==expected_catalog(tuple(step[3] for step in steps[:len(applied)])),
            "installed schema differs from applied migrations")
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if applied:
        require({"installation","project","component_pin"} <= tables,"missing catalog table")
    if len(applied)>=2:
        require({"probe_run","probe_job","probe_event"} <= tables,"missing probe table")
    return len(applied)

def history_digest(db):
    # Compare only the durable M0 fields. New optional columns can be added
    # without changing the meaning of an existing request or its receipt.
    digest=hashlib.sha256()
    for query in (
        "SELECT id,project_id,actor,request_key,value,ref,digest,state,result FROM probe_run ORDER BY id",
        "SELECT run_id,state FROM probe_job ORDER BY run_id",
        "SELECT run_id,seq,kind FROM probe_event ORDER BY run_id,seq",
    ):
        digest.update(query.encode())
        for row in db.execute(query):
            digest.update(json.dumps(tuple(row),separators=(",",":")).encode())
    return digest.digest()

def migrate(path=DB, folder=MIGRATIONS):
    doctor()
    steps=plan(folder)
    with connection(path,True) as db:
        # A committed migration always has a ledger row. An empty lookalike
        # ledger in a different database must never cause it to be adopted.
        db.execute("BEGIN")
        objects={r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        if objects:
            require("schema_migration" in objects and current(db,steps)>0,"unrecognized database")
        else:
            # An object-free database can still be owned by a different application.
            require(all(db.execute("PRAGMA "+field).fetchone()[0]==0
                        for field in ("application_id","user_version")),"unrecognized database metadata")
        db.commit()
        require(db.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal","WAL required")
        with atomic(db):
            db.execute(LEDGER)
            count=current(db,steps)
            prior=None
            if len(BASE)<=count<len(steps) and has_seed_data(db):
                installed=check_store(db,steps=steps[:count])[0]
                prior=(installed["store"],history_digest(db))
            for version,name,digest,sql in steps[count:]:
                # One complete statement per nonempty line. Never use executescript inside this transaction.
                for line in sql.splitlines():
                    if line.strip() and not line.lstrip().startswith("--"):
                        require(line.split()[0].upper() in {"CREATE","ALTER","INSERT","UPDATE","DROP","DELETE"},"invalid migration statement")
                        db.execute(line)
                db.execute("INSERT INTO schema_migration(version,name,digest) VALUES(?,?,?)",(version,name,digest))
            require(current(db,steps)==len(steps),"migration required")
            require(not db.execute("SELECT 1 FROM sqlite_temp_master WHERE name NOT GLOB 'sqlite_*' LIMIT 1").fetchone(),
                    "migration left a temporary object")
            require(not db.execute("PRAGMA foreign_key_check").fetchall(),"foreign key violation")
            if prior is not None:
                check_store(db,expected_store=prior[0],steps=steps)
                require(history_digest(db)==prior[1],"migration changed existing probe history")
            if count<len(steps) and len(steps)>len(BASE):
                _exercise_writes(db,steps,prior is not None)
    return {"version":len(steps),"applied":len(steps)-count}

def unique_fields(pairs):
    obj=dict(pairs)
    require(len(pairs)==len(obj),"duplicate JSON field")
    return obj

def config():
    obj=json.loads(SEED.read_text(encoding="utf-8"),object_pairs_hook=unique_fields)
    require(obj==dict(project="local",name="Local workspace",ref="probe.increment@1",
                      kind="pure",handler="increment",delta=1,effects=[]) and
            type(obj["delta"]) is int,"invalid probe fixture")
    body=json.dumps(obj,sort_keys=True,separators=(",",":"))
    return body,sha(body)

def pin(db):
    data=config()
    row=db.execute("SELECT payload,digest FROM component_pin WHERE project_id='local' AND ref='probe.increment@1' AND kind='pure'").fetchone()
    require(row is not None and tuple(row)==data,"missing or conflicting seed pin")
    return data

def check_store(db,expected_store=None,*,steps=None):
    if steps is None:
        steps=plan()
    require(current(db,steps)==len(steps),"migration required")
    require(db.execute("PRAGMA journal_mode").fetchone()[0]=="wal","WAL required")
    data,digest=pin(db)
    ident=db.execute("SELECT store_id FROM installation WHERE singleton=1").fetchone()
    require(ident and re.fullmatch("[0-9a-f]{32}",ident[0]),"invalid installation")
    require(expected_store is None or ident[0]==expected_store,"store changed, restart the service")
    require(db.execute("SELECT 1 FROM project WHERE project_id='local' AND name='Local workspace'").fetchone(),
            "invalid local project")
    # Foreign keys alone cannot enforce the reverse one-to-one job and
    # ordered event requirements or the increment postcondition.
    broken=db.execute("""
        SELECT r.id FROM probe_run r
        LEFT JOIN probe_job j ON j.run_id=r.id
        LEFT JOIN probe_event q ON q.run_id=r.id AND q.seq=1
        LEFT JOIN probe_event c ON c.run_id=r.id AND c.seq=2
        WHERE r.project_id!='local' OR r.actor!='local-owner'
          OR r.ref!='probe.increment@1' OR r.digest!=?
          OR instr(r.id,char(0))!=0 OR instr(r.request_key,char(0))!=0
          OR length(r.id)!=32 OR r.id GLOB '*[^0-9a-f]*'
          OR length(r.request_key) NOT BETWEEN 1 AND 64 OR r.request_key GLOB '*[^A-Za-z0-9_-]*'
          OR q.kind IS NOT 'queued'
          OR (r.state='queued' AND (j.state IS NOT 'ready' OR c.kind IS NOT NULL))
          OR (r.state='completed' AND (j.state IS NOT 'done' OR c.kind IS NOT 'completed'
                                      OR r.result IS NOT r.value+1))
          OR EXISTS(SELECT 1 FROM probe_event e WHERE e.run_id=r.id AND e.seq>2)
        LIMIT 1""",(digest,)).fetchone()
    require(broken is None,"inconsistent probe history")
    require(db.execute("PRAGMA quick_check").fetchone()[0]=="ok","integrity failure")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(),"foreign key violation")
    meta={"ready":True,"schema":len(steps),"store":ident[0],"pin":"probe.increment@1"}
    return meta,data,digest

def has_seed_data(db):
    tables=("installation","project","component_pin","probe_run","probe_event","probe_job")
    return any(db.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone() for table in tables)

def _write_one(db,sql,args=()):
    require(db.execute(sql,args).rowcount==1,"probe write skipped")

def _seed_rows(db):
    body,digest=config()
    _write_one(db,"INSERT INTO installation(singleton,store_id) VALUES(1,?)",(uuid.uuid4().hex,))
    _write_one(db,"INSERT INTO project(project_id,name) VALUES('local','Local workspace')")
    _write_one(db,"INSERT INTO component_pin(project_id,ref,kind,payload,digest) VALUES('local','probe.increment@1','pure',?,?)",(body,digest))

def _insert_probe(db,key,value,digest):
    rid=uuid.uuid4().hex
    _write_one(db,"INSERT INTO probe_run(id,project_id,actor,request_key,value,ref,digest,state,result) "
                  "VALUES(?,'local','local-owner',?,?,'probe.increment@1',?,'queued',NULL)",(rid,key,value,digest))
    _write_one(db,"INSERT INTO probe_job(run_id,state) VALUES(?,'ready')",(rid,))
    _write_one(db,"INSERT INTO probe_event(run_id,seq,kind) VALUES(?,1,'queued')",(rid,))
    return rid

def _next_probe(db):
    return db.execute("SELECT r.* FROM probe_job j JOIN probe_run r ON r.id=j.run_id "
                      "WHERE j.state='ready' ORDER BY j.rowid LIMIT 1").fetchone()

def _complete_probe(db,rid,result,fault=None):
    _write_one(db,"UPDATE probe_run SET result=?,state='completed' WHERE id=?",(result,rid))
    if fault:
        fault()
    _write_one(db,"INSERT INTO probe_event(run_id,seq,kind) VALUES(?,2,'completed')",(rid,))
    _write_one(db,"UPDATE probe_job SET state='done' WHERE run_id=?",(rid,))

def _exercise_writes(db,steps,seeded):
    # An upgrade can have valid DDL but reject the first write or the second
    # event. Reuse the real DML, then discard every synthetic row before commit.
    db.execute("SAVEPOINT m0_contract")
    if not seeded:
        require(not has_seed_data(db),"migration populated unseeded M0 tables")
        _seed_rows(db)
    _,_,digest=check_store(db,steps=steps)
    jobs=[(_insert_probe(db,uuid.uuid4().hex,n,digest),n+1) for n in (0,1000000)]
    check_store(db,steps=steps)
    require(_next_probe(db) is not None,"ready job unavailable")
    for rid,result in jobs:
        _complete_probe(db,rid,result)
    check_store(db,steps=steps)
    for rid,result in jobs:
        row=db.execute("SELECT result FROM probe_run WHERE id=?",(rid,)).fetchone()
        require(row and row[0]==result,"expected probe receipt missing")
    db.execute("ROLLBACK TO m0_contract")
    db.execute("RELEASE m0_contract")

def seed(path=DB):
    with connection(path) as db, atomic(db):
        steps=plan()
        require(current(db,steps)==len(steps),"migration required")
        # Creation is all-or-nothing. Do not regenerate an installation ID or
        # backfill a missing pin over partial state during an init retry.
        if not has_seed_data(db):
            _seed_rows(db)
        return check_store(db)[0]

def status(path=DB,*,expected_store=None):
    with connection(path) as db:
        db.execute("BEGIN")
        return check_store(db,expected_store)[0]

def initialize(path=DB):
    migrate(path)
    return seed(path)
''',
'studio/worker.py': r'''import json
import re
import sqlite3
from .store import DB, connection, atomic, check_store, require, Invalid, _insert_probe, _next_probe, _complete_probe

class Conflict(Invalid):
    pass

def validate_request(key,value):
    require(isinstance(key,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}",key),"bad key")
    require(type(value) is int and 0 <= value <= 1000000,"bad value")

def enqueue(key,value,path=DB,*,expected_store=None):
    validate_request(key,value)
    with connection(path) as db, atomic(db):
        _,_,digest=check_store(db,expected_store)
        found=db.execute("SELECT id,value FROM probe_run WHERE project_id='local' AND actor='local-owner' AND request_key=?",(key,)).fetchone()
        if found:
            if found["value"]!=value:
                raise Conflict("key already used with another value")
            return {"id":found["id"]}
        return {"id":_insert_probe(db,key,value,digest)}

def tick(path=DB, fault=None,*,expected_store=None):
    # Only pure, local arithmetic runs under the lock. Future slow adapters must claim, release and finalize.
    with connection(path) as db:
        if not db.execute("SELECT 1 FROM probe_job WHERE state='ready' LIMIT 1").fetchone():
            return False
        with atomic(db):
            _,data,digest=check_store(db,expected_store)
            row=_next_probe(db)
            if not row:
                return False
            require(row["state"]=="queued" and row["digest"]==digest and row["ref"]=="probe.increment@1","invalid job")
            result=row["value"]+json.loads(data)["delta"]
            _complete_probe(db,row["id"],result,fault)
            return True

def get_run(rid,path=DB,*,expected_store=None):
    with connection(path) as db:
        db.execute("BEGIN")
        check_store(db,expected_store)
        row=db.execute("SELECT id,value,ref,digest,state,result FROM probe_run WHERE id=?",(rid,)).fetchone()
        if row is None:
            raise KeyError("unknown run")
        result=dict(row)
        result["events"]=[dict(x) for x in db.execute("SELECT seq,kind FROM probe_event WHERE run_id=? ORDER BY seq",(rid,))]
        return result

def loop(stop,expected_store=None):
    while not stop.is_set():
        try:
            worked=tick(expected_store=expected_store)
        except sqlite3.OperationalError as e:
            if "locked" in str(e):
                stop.wait(.2)
                continue
            raise
        if not worked:
            stop.wait(.12)
''',
'tests/test_foundation.py': r'''import concurrent.futures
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

from studio import store, worker

@contextmanager
def server(path):
    env=dict(os.environ, STUDIO_DB=str(path))
    process=subprocess.Popen([sys.executable,"-u","manage.py","serve","--port","0"],
            cwd=store.ROOT,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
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
''',
'web/app.js': r'''const el = selector => document.querySelector(selector);
const button = el('button');
async function api(path, options) {
  if (storeId && path.startsWith('/api/probes')) {
    options = {...options, headers:{...options?.headers, 'X-Studio-Store':storeId}};
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok && data.error === 'store_changed') {
    historyKey = pending = null;
    el('#health').textContent = 'The active database changed.';
    throw Error('The active database changed. Reload before submitting another request.');
  }
  if (!response.ok && response.status === 404 && pending?.id) {
    try {
      if (localStorage.getItem(historyKey) === pending.id) localStorage.removeItem(historyKey);
    } catch {}
    pending = null;
    throw Error('Saved run unavailable. Verify the store before starting a new request.');
  }
  if (!response.ok) throw Error(data.error);
  return data;
}
let historyKey, pending, storeId;
const field = el('#value');
function clearOutput(message) {
  el('#result').textContent = '–';
  el('ol').replaceChildren();
  el('#log').textContent = message;
}
function busy(value) {
  button.disabled = field.disabled = value || !historyKey;
  button.textContent = pending?.id ? 'Retry status' : pending ? 'Retry request' : 'Run probe';
}
function error(e) {
  clearOutput((pending?.id ? pending.id+' / ' : '')+e.message);
  if (!historyKey && !storeId) el('#health').textContent = 'Startup failed. Check the service and reload.';
}
field.oninput = () => {
  pending = null;
  clearOutput('Run the probe to see this input’s result.');
  busy(!historyKey);
};
async function read(id) {
  for (let i = 0; i < 80; i++) {
    const run = await api('/api/probes/' + id);
    field.value = run.value;
    el('#log').textContent = run.id + '  /  ' + run.state;
    el('ol').replaceChildren(...run.events.map(e => {
      const row = document.createElement('li');
      row.textContent = e.kind;
      return row;
    }));
    el('#result').textContent = run.result ?? '–';
    if (run.state === 'completed') return;
    await new Promise(done => setTimeout(done, 120));
  }
  throw Error('Still queued. Check run ' + id + ' again.');
}
async function init() {
  busy(true);
  const h = await api('/health');
  storeId = h.store;
  historyKey = 'm0-' + storeId;
  el('#health').textContent = 'Ready  /  Database revision ' + h.schema + '  /  ' + h.store.slice(0,8);
  let previous;
  try { previous = localStorage.getItem(historyKey); } catch {}
  try {
    if (/^[0-9a-f]{32}$/.test(previous)) {
      pending = {id:previous};
      await read(previous);
      pending = null;
    }
  } finally { busy(false); }
}
el('form').onsubmit = async e => {
  e.preventDefault();
  if (button.disabled) return;
  busy(true);
  clearOutput(pending?.id ? 'Checking run…' : 'Submitting…');
  try {
    pending ??= {key:crypto.randomUUID(), value:field.valueAsNumber};
    if (!pending.id) {
      const {id} = await api('/api/probes', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pending)});
      pending = {id};
      try { localStorage.setItem(historyKey,id); } catch {}
    }
    await read(pending.id);
    pending = null;
  } catch (e) { error(e); } finally { busy(false); }
};
init().catch(error);
''',
'web/index.html': r'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent Systems | Local startup</title><link rel="stylesheet" href="/style.css">
<header><b>Agent Systems</b><span>M0 &nbsp; / &nbsp; Local workspace</span></header>
<main><p id="health">Connecting to the local store…</p><h1>Check the execution path</h1>
<p>One local operation verifies the queue and event history. No model, credentials or network service required.</p>
<form><label>Input<input id="value" type="number" min="0" max="1000000" value="7" required></label>
<span>→</span><strong>Increment<br><small>probe.increment@1</small></strong><span>→</span>
<label>Result<output id="result">–</output></label><button disabled>Run probe</button></form>
<section><h2>Execution history</h2><p id="log" role="status">Run the probe to inspect its two events.</p><ol></ol></section>
<p class="sub">Foundation check only. The workflow editor and agent integrations are later development stages.</p></main>
<script src="/app.js"></script></html>
''',
'web/style.css': r'''*{box-sizing:border-box}body{margin:0;background:#f3f7fa;color:#102a43;font:16px/1.55 system-ui,sans-serif}
header{display:flex;justify-content:space-between;gap:1em;flex-wrap:wrap;background:#102a43;color:white;padding:18px 6vw}header span{color:#ace2d9}
main{width:min(90%,880px);margin:8vh auto}h1{font-size:clamp(28px,5vw,46px);letter-spacing:-.04em;line-height:1.04}h2{font-size:19px}
form,section{padding:24px;background:white;border:1px solid #d3dee7;border-radius:12px;margin-top:24px}
form{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:16px}label{font-size:14px}
input,output{display:block;width:105px;font-size:20px;padding:6px 9px;border:1px solid #cad9e2;border-radius:7px}
output{color:#006955;background:#ebf8f4}button{background:#006955;color:white;border:0;border-radius:8px;padding:14px 22px;font-size:16px;cursor:pointer}button:disabled{opacity:.55}
#health,small{color:#006955;font-weight:600}p{color:#465e74;overflow-wrap:anywhere}li{font-family:monospace}#log,.sub{font-size:14px}
@media(max-width:600px){form{align-items:stretch;flex-direction:column}form span{display:none}input,output{width:100%}}
''',
}

def bootstrap(destination):
    if sys.version_info < (3,12):
        raise SystemExit("Use Python 3.12 or newer.")
    if destination.is_symlink():
        raise SystemExit("Choose a non-symlink destination.")
    path=destination.resolve()
    path.mkdir(parents=True,exist_ok=True)
    if any(f.name!=".git" for f in path.iterdir()):
        raise SystemExit("Nonempty target. No files written. Select a fresh working tree.")
    for name,data in FILES.items():
        out=path/name
        out.parent.mkdir(parents=True,exist_ok=True)
        with out.open("xb") as f:
            f.write(data.encode("utf8"))
    print(f"Created {len(FILES)} M0 files in {path}")
    print("From that directory run python manage.py doctor and python manage.py init.")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    bootstrap(parser.parse_args().destination)
