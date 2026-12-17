"""Workflows that run on a machine: one of WAW's Machines (Machines view, `machines.registry`), reached over SSH.

A workflow is assigned to a machine (`workflow_machine`: the machine, a shell script sourced before every command
there, the folder its commands start in and the limit of one command). A launch freezes the assignment into its run
(`run_meta.machine`; a launch's own `machine` overrides it, `null` runs it on this server), so changing it changes
later runs only. On a run with a machine:

- a capability that acts on the machine (`Remote.sh`) runs its command there over SSH, never here: an unknown or
  unreachable machine stops the run `blocked / machine_unavailable`, nothing falls back to this server;
- an Agent of the host agent-CLI provider runs its turn with the machine's own CLI, in that folder
  (`hostcli.HostCliProvider`, `remote_context`).

Every command (and agent turn) is recorded in `machine_call` with its exit status and the tail of its output, and is
shown with the run (`calls`). The module knows no domain: what runs is the capability's."""

from __future__ import annotations

import asyncio
import json
import shlex
import time
from contextvars import ContextVar
from typing import Any

from . import service
from .service import bad, rejected

MIN_TIMEOUT, MAX_TIMEOUT, DEFAULT_TIMEOUT = 60, 86400, 1800
TAIL = 65536
# a run step may run several commands: its attempt limit is this many command limits
STEP_COMMANDS = 4
# the provider call in progress (`host.LocalModel._invoke` sets it around `answer`): {host, run, op, node}
CURRENT: ContextVar[dict[str, Any] | None] = ContextVar("studio_machine_call", default=None)


def _dev(ctx: Any) -> Any:
    return ctx.settings.development


def check_name(ctx: Any, name: Any, location: str = "machine") -> str:
    """`name` when it is a machine of this server's Machines (not a bastion), else a 400 refusal."""
    if not (isinstance(name, str) and name.strip()):
        raise bad("name a machine of the Machines view", "invalid_machine", location=location)
    h = _dev(ctx).host(name)
    if h is None or getattr(h, "kind", "machine") == "bastion":
        raise rejected(f"{name} is not a machine of this server (add it in the Machines view)", "machine_unknown",
                       location=location)
    return name


def _fields(body: dict[str, Any], location: str = "") -> dict[str, Any]:
    at = (lambda k: f"{location}.{k}" if location else k)
    env, wd = body.get("envScript") or "", body.get("workDir") or ""
    for k, v in (("envScript", env), ("workDir", wd)):
        if not isinstance(v, str) or len(v) > 1024 or "\n" in v or "\0" in v:
            raise bad(f"{k} is one path on the machine", location=at(k))
        if v and not (v.startswith("/") or v.startswith("~/")):
            raise bad(f"{k} is an absolute path on the machine (or ~/…)", location=at(k))
    t = body.get("timeoutSeconds", DEFAULT_TIMEOUT)
    if not (type(t) is int and MIN_TIMEOUT <= t <= MAX_TIMEOUT):
        raise bad(f"timeoutSeconds is {MIN_TIMEOUT}..{MAX_TIMEOUT}", location=at("timeoutSeconds"))
    return {"envScript": env, "workDir": wd, "timeoutSeconds": t}


def _view(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"machine": row["machine"], "envScript": row["env_script"], "workDir": row["work_dir"],
            "timeoutSeconds": row["timeout_seconds"], "setBy": row["set_by"], "setSeq": row["set_seq"]}


def _workflow(db: Any, actor: str, def_id: str, cap: str) -> Any:
    d = service.definition(db, def_id)
    service.require_cap(db, actor, d["project_id"], cap)
    if d["kind"] != "workflow":
        raise bad("only a workflow is assigned to a machine", "not_a_workflow")
    return d


def get_assignment(db: Any, actor: str, def_id: str) -> dict[str, Any]:
    _workflow(db, actor, def_id, "read")
    row = db.execute("SELECT * FROM workflow_machine WHERE def_id=?", (def_id,)).fetchone()
    return {"definition": def_id, "assignment": _view(row)}


def set_assignment(db: Any, actor: str, def_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Assign the workflow to `body.machine` (checked by the route) with its envScript, workDir and timeoutSeconds."""
    _workflow(db, actor, def_id, "edit")
    f = _fields(body)
    db.execute("INSERT INTO workflow_machine(def_id,machine,env_script,work_dir,timeout_seconds,set_by,set_seq) "
               "VALUES(?,?,?,?,?,?,?) ON CONFLICT(def_id) DO UPDATE SET machine=excluded.machine, "
               "env_script=excluded.env_script, work_dir=excluded.work_dir, timeout_seconds=excluded.timeout_seconds, "
               "set_by=excluded.set_by, set_seq=excluded.set_seq",
               (def_id, body["machine"], f["envScript"], f["workDir"], f["timeoutSeconds"], actor, service.tick(db)))
    return get_assignment(db, actor, def_id)


def clear_assignment(db: Any, actor: str, def_id: str) -> dict[str, Any]:
    _workflow(db, actor, def_id, "edit")
    db.execute("DELETE FROM workflow_machine WHERE def_id=?", (def_id,))
    return {"definition": def_id, "assignment": None}


def for_launch(db: Any, ctx: Any, rev_id: Any, body: dict[str, Any], *,
               resource: str | None = None) -> dict[str, Any] | None:
    """The machine a launch of revision `rev_id` runs on: the launch's `machine` (a name, or an object with name,
    envScript, workDir and timeoutSeconds; null: this server) when it gives one, else the workflow's assignment.
    A Task Force resource selects the host but retains workflow settings specific to that same host.
    The machine must be one of this server's now."""
    if "machine" in body:
        m = body["machine"]
        if m is None:
            return None
        if isinstance(m, str):
            m = {"name": m}
        if not isinstance(m, dict):
            raise bad("machine is a machine name, an object or null", location="machine")
        snap = {"name": check_name(ctx, m.get("name"), "machine.name"), **_fields(m, "machine")}
        return snap
    row = db.execute("SELECT wm.* FROM workflow_machine wm JOIN revision r ON r.def_id=wm.def_id WHERE r.rev_id=?",
                     (rev_id,)).fetchone() if isinstance(rev_id, str) else None
    if resource is not None and (row is None or row["machine"] != resource):
        return {"name": check_name(ctx, resource, "machine.name"), **_fields({})}
    if row is None:
        return None
    return {"name": check_name(ctx, row["machine"], "machine"), "envScript": row["env_script"],
            "workDir": row["work_dir"], "timeoutSeconds": row["timeout_seconds"]}


def of_run(host: Any, run_id: str) -> dict[str, Any] | None:
    """The machine frozen into run `run_id` (a root run or fork), None: this server."""
    row = host.session.read(lambda db: db.execute("SELECT machine FROM run_meta WHERE run_id=?", (run_id,)).fetchone())
    return json.loads(row["machine"]) if row is not None and row["machine"] else None


def calls(host: Any, run_id: str) -> list[dict[str, Any]]:
    rows = host.session.read(lambda db: db.execute("SELECT * FROM machine_call WHERE run_id=? ORDER BY seq",
                                                   (run_id,)).fetchall())
    return [{"call": r["call_id"], "node": r["node"], "label": r["label"], "machine": r["machine"],
             "command": r["command"], "cwd": r["cwd"], "rc": r["rc"], "stdout": r["stdout"], "stderr": r["stderr"],
             "error": r["error"], "startedAt": r["started_at"], "endedAt": r["ended_at"]} for r in rows]


def _app() -> Any:
    from .impls import hostcli

    ctx = hostcli._BRIDGE.get("ctx")
    if ctx is None:
        from ..workflows.engine import Fail
        raise Fail("machine_unavailable", "this host runs no app (Machines are reached only from the running server)",
                   "blocked")
    return ctx


def _start(host: Any, run: str, op: str, node: str, label: str, machine: str, command: str, cwd: str) -> str:
    cid = "mc_" + service.new_id()[:16]
    host.session.write(lambda db: db.execute(
        "INSERT INTO machine_call(call_id,run_id,op_id,node,label,machine,command,cwd,started_at,seq) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)", (cid, run, op, node, label, machine, command, cwd, time.time(), service.tick(db))))
    return cid


def _end(host: Any, cid: str, rc: int | None, out: str, err: str, error: str | None) -> None:
    host.session.write(lambda db: db.execute(
        "UPDATE machine_call SET rc=?, stdout=?, stderr=?, error=?, ended_at=? WHERE call_id=?",
        (rc, out[-TAIL:], err[-TAIL:], error, time.time(), cid)))


def _fail(code: str, message: str) -> Exception:
    from ..workflows.engine import Fail
    return Fail(code, message, "blocked")


ENV_FAILED, CD_FAILED = 97, 98  # the exits of a command whose env script or starting folder failed


def env_guard(env: str) -> str:
    """Shell that sources the env script `env` or ends the shell (exit ENV_FAILED) when it is missing or fails."""
    if not env:
        return ""
    e = shlex.quote(env)
    return (f"{{ [ -r {e} ] && . {e}; }} || {{ echo WAW_ENV_FAILED: {e} is missing or failed >&2; "
            f"exit {ENV_FAILED}; }}\n")


def cd_guard(folder: str) -> str:
    """Shell that enters `folder` or ends the shell (exit CD_FAILED)."""
    f = shlex.quote(folder)
    return f"cd {f} || {{ echo WAW_CD_FAILED: {f} >&2; exit {CD_FAILED}; }}\n"


class Remote:
    """The machine of one running capability: `sh` runs a shell script there (after the env script) and records it.
    `require` refuses a run with no machine: a capability that acts on the machine never runs here instead."""

    def __init__(self, host: Any, run: str, op: str, node: str, snap: dict[str, Any]):
        self.host, self.run, self.op, self.node, self.snap = host, run, op, node, snap
        self.name = snap["name"]
        self.timeout = int(snap.get("timeoutSeconds") or DEFAULT_TIMEOUT)
        self._wd: str | None = None

    @classmethod
    def require(cls, ctx: Any) -> "Remote":
        host = ctx.adapters.world.host
        root = ctx.run.root or ctx.run.id
        snap = of_run(host, root)
        if snap is None:
            raise _fail("machine_required", f"{ctx.node} runs on a machine: assign the workflow to one (Runs → "
                        "Machine) or launch it with a machine; nothing runs on this server instead")
        return cls(host, root, ctx.op_id, ctx.node, snap)

    def target(self) -> Any:
        from ..development.targets import TargetError, target_for
        try:
            return target_for(_dev(_app()), self.name)
        except TargetError as exc:
            raise _fail("machine_unavailable", f"{self.name}: {exc.message}") from None

    async def workdir(self) -> str:
        """The folder the run's commands start in on the machine (created), unique to the run:
        `<assignment workDir>/<run>`, else `<machine work_dir>/studio/<run>`."""
        if self._wd is not None:
            return self._wd
        t = self.target()
        from ..development.targets import TargetError
        try:
            base = (self.snap.get("workDir") or "").rstrip("/") or f"{t.host.work_dir.rstrip('/')}/studio"
            wd = f"{base}/{self.run}"
            wd = await t.expand(wd)
            await t.mkdir(wd)
            self._wd = wd
            return wd
        except TargetError as exc:
            raise _fail("machine_unavailable", f"{self.name}: {exc.message}") from None

    def script(self, body: str) -> str:
        """`body` after the env script; an env script that is missing or fails ends the script (exit ENV_FAILED)
        before any of `body` runs, whatever `body` chains with `;`."""
        return env_guard(self.snap.get("envScript") or "") + body

    async def sh(self, label: str, body: str, cwd: str | None = None, timeout: float | None = None,
                 stdin: str | None = None) -> tuple[int, str, str]:
        """Run `body` with `sh -c` on the machine (in `cwd`, default the run's folder): (rc, stdout, stderr). A
        machine that cannot be reached blocks the run; a non-zero exit is the caller's to judge."""
        from ..development.targets import TargetError
        t = self.target()
        cwd = cwd or await self.workdir()
        script = self.script(body)
        cid = await asyncio.to_thread(_start, self.host, self.run, self.op, self.node, label, self.name, script, cwd)
        try:
            rc, out, err = await t.run(["sh", "-c", script], cwd=cwd, timeout=float(timeout or self.timeout),
                                       stdin=stdin.encode("utf-8") if stdin is not None else None)
        except TargetError as exc:
            await asyncio.to_thread(_end, self.host, cid, None, "", "", f"{exc.code}: {exc.message}")
            raise _fail("machine_unavailable", f"{self.name}: {exc.message}") from None
        except BaseException as exc:
            await asyncio.to_thread(_end, self.host, cid, None, "", "", f"interrupted: {exc!r}"[:500])
            raise
        bad = {ENV_FAILED: ("machine_env_failed", f"the env script {self.snap.get('envScript')} is missing or failed"),
               CD_FAILED: ("machine_cd_failed", "a folder the command starts in is missing")}.get(rc)
        await asyncio.to_thread(_end, self.host, cid, rc, out, err,
                                "timed out" if rc == 124 else bad[1] if bad else None)
        if bad:
            raise _fail(bad[0], f"{label} on {self.name}: {bad[1]} (exit {rc}): {(out + err).strip()[-800:]}")
        return rc, out, err

    async def write(self, label: str, path: str, text: str) -> None:
        """Write `text` to `path` on the machine (recorded like a command)."""
        rc, _, err = await self.sh(label, f"mkdir -p \"$(dirname {shlex.quote(path)})\" && cat > {shlex.quote(path)}",
                                   stdin=text, timeout=120)
        if rc != 0:
            raise _fail("machine_unavailable", f"{self.name}: cannot write {path}: {err.strip()[-300:]}")


async def remote_context(ctx: Any, host: Any, run: str, snap: dict[str, Any]) -> dict[str, Any]:
    """The `_remote` turn context of an agent turn on the run's machine (`agents.jobs`): its SSH command, the CLIs
    there, the run's folder as cwd and the env script sourced first."""
    from ..development.targets import TargetError, target_for
    r = Remote(host, run, "", "", snap)
    try:
        t = target_for(_dev(ctx), snap["name"])
    except TargetError as exc:
        raise _fail("machine_unavailable", f"{snap['name']}: {exc.message}") from None
    cwd = await r.workdir()
    rx = t.remote_exec(cwd)
    pre = rx.pre + env_guard(snap.get("envScript") or "")
    return {"ssh_prefix": rx.ssh_prefix, "bins": rx.bins, "cwd": cwd, "pre": pre, "machine": snap["name"]}


def record_turn(host: Any, run: str, op: str, node: str, snap: dict[str, Any], cwd: str, provider: str,
                started: float, rc: int | None, text: str, error: str | None) -> None:
    """An agent turn on the machine, in the run's machine trace (its answer's tail as output)."""
    cid = "mc_" + service.new_id()[:16]
    host.session.write(lambda db: db.execute(
        "INSERT INTO machine_call(call_id,run_id,op_id,node,label,machine,command,cwd,rc,stdout,stderr,error,"
        "started_at,ended_at,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, run, op, node, f"agent turn ({provider})", snap["name"], f"{provider} turn", cwd, rc, text[-TAIL:], "",
         error, started, time.time(), service.tick(db))))
