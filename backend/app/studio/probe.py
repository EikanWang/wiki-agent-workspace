import json
import re
import sqlite3
from .store import default_db, connection, atomic, check_store, require, Invalid, _insert_probe, _next_probe, _complete_probe

class Conflict(Invalid):
    pass

def validate_request(key,value):
    require(isinstance(key,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}",key),"bad key")
    require(type(value) is int and 0 <= value <= 1000000,"bad value")

def enqueue(key,value,path=None,*,expected_store=None):
    path=path or default_db()
    validate_request(key,value)
    with connection(path) as db, atomic(db):
        _,_,digest=check_store(db,expected_store)
        found=db.execute("SELECT id,value FROM probe_run WHERE project_id='local' AND actor='local-owner' AND request_key=?",(key,)).fetchone()
        if found:
            if found["value"]!=value:
                raise Conflict("key already used with another value")
            return {"id":found["id"]}
        return {"id":_insert_probe(db,key,value,digest)}

def tick(path=None, fault=None,*,expected_store=None):
    path=path or default_db()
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

def get_run(rid,path=None,*,expected_store=None):
    path=path or default_db()
    with connection(path) as db:
        db.execute("BEGIN")
        check_store(db,expected_store)
        row=db.execute("SELECT id,value,ref,digest,state,result FROM probe_run WHERE id=?",(rid,)).fetchone()
        if row is None:
            raise KeyError("unknown run")
        result=dict(row)
        result["events"]=[dict(x) for x in db.execute("SELECT seq,kind FROM probe_event WHERE run_id=? ORDER BY seq",(rid,))]
        return result

def loop(stop,expected_store=None,path=None):
    path=path or default_db()
    while not stop.is_set():
        try:
            worked=tick(path,expected_store=expected_store)
        except sqlite3.OperationalError as e:
            if "locked" in str(e):
                stop.wait(.2)
                continue
            raise
        if not worked:
            stop.wait(.12)
