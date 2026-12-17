import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import threading
import uuid
from contextlib import contextmanager
from functools import lru_cache

class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


ROOT = Path(__file__).resolve().parent
MIGRATIONS = ROOT / "migrations"
SEED = ROOT / "fixtures" / "seed.json"
STORE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")


def default_state_dir():
    """WAW's state directory (`[server] state_dir` / `WAW_STATE_DIR`)."""
    from ..config import load_settings
    return load_settings().state_dir


def store_path(name="default", state_dir=None):
    """`<state>/agent-studio/<name>.sqlite3`: one SQLite file per Studio store."""
    require(isinstance(name, str) and STORE_NAME.fullmatch(name), "bad store name")
    return (Path(state_dir or default_state_dir()) / "agent-studio" / (name + ".sqlite3")).resolve()


def packages_root(path):
    """Where a store materialises its pinned Skill revisions for the package loader (read-only copies)."""
    return Path(str(path) + ".packages")


def default_db():
    """The store used without an explicit path: STUDIO_DB, else `WAW_STUDIO_STORE` (default `default`) under WAW's
    state directory. Resolved at each use, so importing this module loads no settings."""
    if os.environ.get("STUDIO_DB"):
        return Path(os.environ["STUDIO_DB"]).resolve()
    return store_path(os.environ.get("WAW_STUDIO_STORE") or "default")


# PRAGMA application_id of a Studio store ("STUD"): set on an empty file before anything else is created, so an
# interrupted init is recognized and no other SQLite file (a WAW workspace database included) is ever adopted.
APP_ID = 0x53545544
LEDGER = "CREATE TABLE IF NOT EXISTS schema_migration(version INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, digest TEXT NOT NULL) STRICT"
# Protect the initial application schema before the first ledger entry exists.
BASE = (
    ("001_catalog.sql","37afc2e703c89a4ef44115ab54665c246a9bddda7b2ad756b955a834b9108d46"),
    ("002_probe.sql","1554d4a19128d24ac2d1c27febc8ac7f52a259ac912ba91fdae4f3bd804628e4"),
)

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
            "db":str(default_db()),"profile":"local","externalEffects":False}

@contextmanager
def connection(path, create=False):
    if create:
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    require(create or path.is_file(),"not initialized, run python -m backend.app.studio init")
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

def _all_objects(db):
    return tuple(tuple(row) for row in db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name,type"))


def _structure(db, names):
    """The structure of the named objects, independent of how their SQL text is spelled: Alembic's batch mode
    recreates tables and writes their foreign keys in hash order, so two identical heads may differ only in text."""
    out = []
    for typ, name, tbl, sql in _all_objects(db):
        if name not in names:
            continue
        if typ == "table":
            q = name.replace('"', '""')
            cols = tuple(tuple(r) for r in db.execute(f'PRAGMA table_xinfo("{q}")'))
            fks = tuple(sorted(tuple(r)[2:] for r in db.execute(f'PRAGMA foreign_key_list("{q}")')))
            idx = tuple(sorted((r[1], r[2], r[3], r[4], tuple(tuple(c) for c in db.execute(
                f'PRAGMA index_xinfo("{r[1].replace(chr(34), chr(34) * 2)}")'))) for r in db.execute(f'PRAGMA index_list("{q}")')))
            checks = " ".join(sorted(part.strip() for part in (sql or "").split("CHECK")[1:]))
            out.append((typ, name, tbl, cols, fks, idx, checks))
        elif typ == "index":
            out.append((typ, name, tbl, None if sql is None else " ".join(sql.split())))
        else:
            out.append((typ, name, tbl, sql))
    return tuple(out)


@lru_cache(maxsize=1)
def engine_catalog():
    """The schema WAW's Alembic migrations create at head (the reused workflow engine's tables), measured once on a
    scratch file. A store holds exactly these objects plus the ledger's own."""
    import tempfile
    from ..db import Database
    with tempfile.TemporaryDirectory(prefix="studio-schema-") as tmp:
        path = Path(tmp) / "head.sqlite3"
        d = Database(path)
        try:
            d.migrate()
        finally:
            d.engine.dispose()
        db = sqlite3.connect(path)
        try:
            return _structure(db, {row[1] for row in _all_objects(db)})
        finally:
            db.close()


def _engine_names():
    return {row[1] for row in engine_catalog()}


def catalog(db):
    """The objects the Studio ledger owns (everything but the engine schema)."""
    names = _engine_names()
    return tuple(row for row in _all_objects(db) if row[1] not in names)


def check_engine_schema(db):
    names = _engine_names()
    require(_structure(db, names) == engine_catalog(),
            "the workflow engine schema differs from this build (alembic head)")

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

def _rebuilds(db, steps):
    """Whether a pending migration replaces a table (DROP TABLE)."""
    done=0
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migration'").fetchone():
        done=db.execute("SELECT count(*) FROM schema_migration").fetchone()[0]
    return any(line.split()[:2]==["DROP","TABLE"] for step in steps[done:] for line in step[3].splitlines())

def migrate(path=None, folder=MIGRATIONS):
    path=path or default_db()
    doctor()
    steps=plan(folder)
    with connection(path,True) as db:
        # A committed migration always has a ledger row. An empty lookalike
        # ledger in a different database must never cause it to be adopted.
        db.execute("BEGIN")
        objects={r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        app=db.execute("PRAGMA application_id").fetchone()[0]
        if objects:
            require(app==APP_ID,"unrecognized database")
            if "schema_migration" in objects:
                require(current(db,steps)>0,"unrecognized database")
        else:
            # An object-free database can still be owned by a different application.
            require(app in (0,APP_ID) and db.execute("PRAGMA user_version").fetchone()[0]==0,"unrecognized database metadata")
        db.commit()
        if app!=APP_ID:
            db.execute("PRAGMA application_id=%d" % APP_ID)
    # The reused engine's tables come from WAW's own Alembic migrations, never from a copy of their DDL.
    from ..db import Database
    engine_db=Database(Path(path))
    try:
        engine_db.migrate()
    finally:
        engine_db.engine.dispose()
    with connection(path) as db:
        check_engine_schema(db)
        require(db.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal","WAL required")
        if _rebuilds(db,steps):
            # SQLite's table rebuild (a CHECK cannot be altered): no enforcement while a table is replaced, then
            # PRAGMA foreign_key_check below refuses the commit if any key is broken
            db.execute("PRAGMA foreign_keys=OFF")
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
    meta,data,digest=check_fixed(db,expected_store,steps=steps)
    check_scan(db,digest)
    return meta,data,digest

def check_fixed(db,expected_store=None,*,steps=None):
    """The part of `check_store` whose cost does not grow with the data: the file kind, the migration ledger and
    schema, the journal mode, the seed pin, the installation id and the local project."""
    if steps is None:
        steps=plan()
    require(db.execute("PRAGMA application_id").fetchone()[0]==APP_ID,"not a Studio store")
    require(current(db,steps)==len(steps),"migration required")
    check_engine_schema(db)
    require(db.execute("PRAGMA journal_mode").fetchone()[0]=="wal","WAL required")
    data,digest=pin(db)
    ident=db.execute("SELECT store_id FROM installation WHERE singleton=1").fetchone()
    require(ident and re.fullmatch("[0-9a-f]{32}",ident[0]),"invalid installation")
    require(expected_store is None or ident[0]==expected_store,"store changed, restart the service")
    require(db.execute("SELECT 1 FROM project WHERE project_id='local' AND name='Local workspace'").fetchone(),
            "invalid local project")
    meta={"ready":True,"schema":len(steps),"store":ident[0],"pin":"probe.increment@1"}
    return meta,data,digest

def check_scan(db,digest):
    """The part of `check_store` that reads whole tables: the probe history, quick_check and foreign_key_check."""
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

def seed(path=None):
    path=path or default_db()
    tokens=None
    with connection(path) as db, atomic(db):
        steps=plan()
        require(current(db,steps)==len(steps),"migration required")
        # Creation is all-or-nothing. Do not regenerate an installation ID or
        # backfill a missing pin over partial state during an init retry.
        if not has_seed_data(db):
            _seed_rows(db)
        if len(steps) >= 7:
            from . import service
            tokens=service.seed_principals(db, service.read_tokens(path))
            # a new store gets the core pack; an older one the core descriptors this build added
            if service.missing_descriptors(db, "core"):
                service.install_catalog(db, ("core",))
        meta=check_store(db)[0]
    if tokens:  # only once the principals' digests are committed
        service.write_tokens(path, tokens)
    return meta

def status(path=None,*,expected_store=None):
    path=path or default_db()
    with connection(path) as db:
        db.execute("BEGIN")
        return check_store(db,expected_store)[0]

class _Checked:
    """One store file's last full check: its own read connection (it never writes, so PRAGMA data_version moves on
    every commit made through any other connection or process), the file state it saw, and the result."""

    def __init__(self):
        self.lock = threading.Lock()
        self.db = None
        self.ident = None
        self.state = None
        self.meta = None
        self.store = None  # the installation id it passed with (kept across a failed check)
        self.gone = False  # forgotten while a check was using it: that check closes its connection
        self.full = True  # the next check reads the whole file (first open, another file, a shrunk file)
        self.failed = None  # (file state, problem) of the last failed check


_CHECKED = {}
_CHECKED_LOCK = threading.Lock()  # guards the dict only; a check holds its own store's lock
_CHECKED_MAX = 32  # stores whose check (and read connection) is kept; the oldest beyond are checked again


def _file_state(path):
    st = os.stat(path)
    return (st.st_dev, st.st_ino), (st.st_size, st.st_mtime_ns)


def validated(path):
    """`status(path)` for a long-running server, without reading the whole store on every request. The full
    `check_store` (with `check_scan`: the probe history, quick_check, foreign_key_check) runs when the store is first
    opened here and whenever the file is another one (device or inode) or shrank; `initialize` and `reset` forget the
    store, so they count as a first open. Any other change (a commit since the last check: PRAGMA data_version, or a
    new size or mtime) runs only `check_fixed`, whose cost does not grow with the data, and an unchanged store costs
    one stat and one PRAGMA. A replaced, tampered (ledger, schema, pin, installation, local project) or half-made
    file fails here on the next request. Once a store passed, it must keep its installation id."""
    path = Path(path)
    with _CHECKED_LOCK:
        c = _CHECKED.setdefault(str(path), _Checked())
        old = [k for k in list(_CHECKED)[:-_CHECKED_MAX] if k != str(path)]
    for k in old:
        forget_validated(k)
    with c.lock:
        try:
            return _validate(c, path)
        finally:
            if c.gone and c.db is not None:
                c.db.close()
                c.db = None


def _validate(c, path):
    try:
        ident, state = _file_state(path)
    except FileNotFoundError:
        raise Invalid("not initialized, run python -m backend.app.studio init") from None
    if c.db is None or c.ident != ident:
        if c.db is not None:
            c.db.close()
        c.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5, isolation_level=None,
                               check_same_thread=False)
        c.db.execute("PRAGMA busy_timeout=5000")
        c.ident, c.state, c.full = ident, None, True
    version = c.db.execute("PRAGMA data_version").fetchone()[0]
    if c.meta is not None and c.state == (state, version):
        return dict(c.meta)
    if c.failed is not None and c.failed[0] == (state, version):
        raise Invalid(c.failed[1])  # the same file failed already: not checked again until it changes
    if c.state is not None and state[0] < c.state[0][0]:
        c.full = True  # a store only grows: a shorter file was rewritten behind SQLite's back
    c.meta, c.failed = None, None
    c.db.execute("BEGIN")
    try:
        meta, _, digest = check_fixed(c.db, c.store)
        if c.full:
            check_scan(c.db, digest)
    except Invalid as exc:
        c.failed = ((state, version), str(exc))
        raise
    finally:
        c.db.execute("ROLLBACK")
    c.meta, c.state, c.store, c.full = meta, (state, version), meta["store"], False
    return dict(meta)


def forget_validated(path):
    """Drop a store's cached check (before it is reset or created again)."""
    with _CHECKED_LOCK:
        c = _CHECKED.pop(str(Path(path)), None)
    if c is not None:
        c.gone = True
        with c.lock:
            if c.db is not None:
                c.db.close()
                c.db = None


def initialize(path=None):
    path=path or default_db()
    forget_validated(path)
    migrate(path)
    return seed(path)


def reset(path=None):
    """Delete one Studio store (database, WAL, shared memory, its principal tokens and its materialised Skill
    packages) and initialize it again.

    Only a recognized Studio store or a missing file is removed; any other SQLite file is left untouched.
    """
    path = Path(path or default_db())
    remove(path)
    return dict(initialize(path), reset=True)


def remove(path):
    """Remove one recognized store and its sidecars without recreating it."""
    forget_validated(path)
    if path.exists():
        with connection(path) as db:
            require(db.execute("PRAGMA application_id").fetchone()[0]==APP_ID
                    and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migration'").fetchone()
                    and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='installation'").fetchone(),
                    "not a Studio store, refusing to remove")
    for suffix in ("", "-wal", "-shm", ".principals.json"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    shutil.rmtree(packages_root(path), ignore_errors=True)
