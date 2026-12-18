"""Validate & Improve adapter of an Agent Studio workflow (`{"kind": "studio-workflow", "store", "project", "defId"}`).

The definition is the body of the workflow's latest frozen revision. A case (`{"inputs": {port: value}}`) runs on a
private copy of the store file (`Scratch`): there the definition is drafted and frozen, each input value frozen as a
Studio input version, and the run launched and driven by an engine of its own; the copy is deleted afterwards, so no
run, draft, revision or input version of a case is ever in the user's store. A workflow assigned to a machine is not
executed (its steps run commands on that machine). Apply freezes the definition as the next revision of the
workflow (note `Validate & Improve: …`) through the caller's own draft.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from . import improve_targets as it
from .errors import ApiError
from .studio import access as access_mod
from .studio import host as hostmod
from .studio import release, runs, service
from .workflows.native.grammar import inputs_of

LIVE_NOTE = ("An Agent whose Model is a live agent CLI of this host really calls that CLI, in an empty scratch "
             "folder with no workflow tool; what the CLI itself may do there follows its own configuration.")
COPY_NOTE = "Each case runs on a private copy of the Studio store; its run is deleted afterwards."
NO_REVISION = ("the workflow has no frozen revision yet: freeze it in the Studio first (an unfrozen draft has no "
               "version to compare a candidate with)")


def normalise(ref: dict[str, Any]) -> dict[str, Any]:
    out = {"kind": "studio-workflow"}
    for k in ("store", "project", "defId"):
        v = ref.get(k)
        if not (isinstance(v, str) and v and len(v) <= 128):
            raise it.bad_ref(f"a studio-workflow ref names its {k}")
        out[k] = v
    return out


# ====================================================================== the store and the principal
def host_actor(ctx: Any, ref: dict[str, Any], token: str | None) -> tuple[hostmod.Host, str]:
    from .studio.routes import _host

    h = _host(ctx, ref["store"])
    return h, h.session.read(service.principal_for_token, token or None)


def require(db, actor: str, project: str, access: str) -> None:
    for cap in it.CAPS[access]:
        service.require_cap(db, actor, project, cap)


def _definition(db, ref: dict[str, Any]):
    """The definition row of the ref (None: deleted / not of this project / not a workflow)."""
    row = db.execute("SELECT * FROM definition WHERE def_id=?", (ref["defId"],)).fetchone()
    if row is None or row["project_id"] != ref["project"] or row["kind"] != "workflow":
        return None
    return row


def _latest(db, def_id: str):
    return db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1", (def_id,)).fetchone()


def _open_draft(db, actor: str, def_id: str):
    return db.execute("SELECT * FROM draft WHERE def_id=? AND owner=? AND discarded=0 ORDER BY updated_seq DESC",
                      (def_id, actor)).fetchone()


def current_of(db, actor: str, ref: dict[str, Any]) -> tuple[dict[str, Any], Any, Any]:
    """(current, the latest revision row, the actor's open draft row)."""
    d = _definition(db, ref)
    rev = _latest(db, ref["defId"]) if d is not None else None
    dr = _open_draft(db, actor, ref["defId"]) if d is not None else None
    body = json.loads(rev["body"]) if rev is not None else None
    pending = dr is not None and (rev is None or json.loads(dr["body"]) != body)
    if rev is None:
        cur = {"version": None, "digest": None, "label": "no revision" if d is not None else "deleted",
               "draftPending": bool(pending)}
    else:
        cur = {"version": rev["rev_id"], "digest": it.digest(body), "label": f"revision {rev['number']}",
               "draftPending": bool(pending)}
    if pending:  # names this state of the draft: an apply allowed to replace it replaces only this one
        cur["draftToken"] = f"{dr['draft_id']}:{dr['generation']}"
    return cur, rev, dr


def _machine(db, def_id: str) -> str | None:
    try:
        row = db.execute("SELECT machine FROM workflow_machine WHERE def_id=?", (def_id,)).fetchone()
    except sqlite3.OperationalError:  # a store before machine assignments
        return None
    return row[0] if row else None


def _execution(db, actor: str, ref: dict[str, Any], exists: bool, rev: Any) -> dict[str, Any]:
    out = {"available": False, "kind": "studio-run", "reason": None, "notes": [COPY_NOTE, LIVE_NOTE]}
    have = service.caps(db, actor, ref["project"])
    machine = _machine(db, ref["defId"]) if exists else None
    if not exists:
        out["reason"] = "the workflow was deleted"
    elif not {"edit", "run"} <= have:
        out["reason"] = "you need the edit and run permissions of this project to run its cases"
    elif rev is None:
        out["reason"] = NO_REVISION
    elif machine:
        out["reason"] = (f"the workflow is assigned to the machine {machine}; its runs have external effects there, "
                         "so its cases are not executed")
    else:
        out["available"] = True
    return out


# ====================================================================== snapshot / validate
def snapshot(ctx: Any, ref: dict[str, Any], token: str | None, access: str) -> dict[str, Any]:
    h, actor = host_actor(ctx, ref, token)

    def get(db):
        require(db, actor, ref["project"], access)
        d = _definition(db, ref)
        if d is not None:
            access_mod.require_visible(db, actor, ref["project"], ref["defId"])
        exists = d is not None and not d["archived"]
        cur, rev, dr = current_of(db, actor, ref)
        if rev is not None:
            definition = json.loads(rev["body"])
        elif dr is not None:
            definition = json.loads(dr["body"])
        else:
            definition = service.empty_body("workflow") if d is not None else None
        return {"title": d["name"] if d is not None else ref["defId"], "exists": exists, "current": cur,
                "execution": _execution(db, actor, ref, exists, rev), "definition": definition}
    return h.session.read(get)


def _diags(diags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [it.diag(x.get("severity", "error"), x.get("path") or x.get("location") or "", x.get("message"))
            for x in diags]


def validate(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any) -> list[dict[str, Any]]:
    h, actor = host_actor(ctx, ref, token)

    def get(db):
        require(db, actor, ref["project"], "read")
        if _definition(db, ref) is None:
            return [it.diag("error", "", "the workflow was deleted")]
        if not isinstance(definition, dict):
            return [it.diag("error", "", "a workflow definition is an object")]
        return _diags(service.validate_component(db, ref["project"], "workflow", definition, actor, ref["defId"]))
    return h.session.read(get)


# ====================================================================== apply
def revision_digest(db, project: str, definition: dict[str, Any]) -> str:
    """The digest a freeze of `definition` gets (`service.freeze` / `publish_revision`: normalised, AGENTS.md pins
    refreshed, with its exact pins); a revision of the workflow with this digest is what that freeze would reuse."""
    content = service.with_inherited(db, project, "workflow", service._normalise(db, "workflow", definition))
    ps, _ = service.pins(db, project, "workflow", content)
    return release.digest_of({"kind": "workflow", "body": content, "pins": ps})


def apply(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any, base: dict[str, Any],
          overwrite_draft: Any, note: str | None) -> dict[str, Any]:
    h, actor = host_actor(ctx, ref, token)

    def write(db):  # one transaction: any refusal below leaves the store (and the caller's draft) as it was
        require(db, actor, ref["project"], "apply")
        d = _definition(db, ref)
        if d is None or d["archived"]:
            raise ApiError(404, "target_missing", "the workflow was deleted")
        access_mod.require_visible(db, actor, ref["project"], ref["defId"])
        cur, rev, dr = current_of(db, actor, ref)
        if rev is None:
            raise ApiError(409, "no_revision", NO_REVISION[0].upper() + NO_REVISION[1:] + ".", {"current": cur})
        it.check_base(cur, base, overwrite_draft)
        if not isinstance(definition, dict):
            raise ApiError(400, "invalid_definition", "a workflow definition is an object")
        errs = service.errors_of(service.validate_component(db, ref["project"], "workflow", definition, actor,
                                                            ref["defId"]))
        if errs:
            raise ApiError(400, "invalid_definition", "the candidate has errors: " + errs[0]["message"],
                           {"diagnostics": _diags(errs)}, location=errs[0].get("path"))
        found = db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND digest=?",
                           (ref["defId"], revision_digest(db, ref["project"], definition))).fetchone()
        if found is not None and found["rev_id"] == rev["rev_id"]:
            return cur  # the candidate is the current revision: nothing to write (a pending draft stays)
        if found is not None:  # a freeze would reuse that revision and the latest would stay the current one
            raise ApiError(409, "historical_revision", f"The candidate is the content of revision {found['number']}, "
                           f"an earlier revision; Studio freezes identical content as that same revision, so it "
                           f"cannot become the current one. Restore revision {found['number']} in the Studio, or "
                           "change the candidate.", {"current": cur, "revision": found["rev_id"],
                                                     "number": found["number"]})
        layout = json.loads(rev["layout"])
        if dr is not None:  # the caller's own working copy becomes the applied definition (check_base allowed it)
            did = dr["draft_id"]
            gen = service.update_draft(db, actor, did, {"generation": dr["generation"], "body": definition})["generation"]
        else:
            made = service.create_draft(db, actor, {"project": ref["project"], "definition": ref["defId"],
                                                    "baseRevision": rev["rev_id"], "body": definition,
                                                    "layout": layout})
            did, gen = made["draft"], made["generation"]
        try:
            res = service.freeze(db, actor, did, {"generation": gen, "note": it.apply_note(note)})
        except ApiError as exc:
            if exc.code == "invalid":
                raise ApiError(400, "invalid_definition", exc.message, exc.details) from None
            raise
        if dr is None:  # no draft was open: none is left behind
            service.discard_draft(db, actor, did)
        new = current_of(db, actor, ref)[0]
        if not res.get("created") or res["revision"] != new["version"]:  # rolls the whole apply back
            raise ApiError(409, "apply_not_current", "The candidate did not become the current revision; nothing "
                           "was changed.", {"current": cur})
        return new
    return h.session.write(write)


# ====================================================================== import a run
def import_run(ctx: Any, ref: dict[str, Any], token: str | None, run_id: str) -> dict[str, Any]:
    h, actor = host_actor(ctx, ref, token)

    def check(db):
        require(db, actor, ref["project"], "edit")
        meta = db.execute("SELECT * FROM run_meta WHERE run_id=?", (run_id,)).fetchone()
        rev = release._rev(db, meta["root_rev"]) if meta is not None else None
        if rev is None or meta["project_id"] != ref["project"] or rev["def_id"] != ref["defId"]:
            raise ApiError(404, "run_not_found", "no run of this workflow has that id", location="fromRun")
        return rev["number"]
    number = h.session.read(check)
    r = runs.get_run(h, actor, run_id)
    versions = r.get("inputs") or {}

    def values(db):
        out = {}
        for port, vid in versions.items():
            row = db.execute("SELECT value FROM input_version WHERE ver_id=?", (vid,)).fetchone()
            if row is not None:
                out[port] = json.loads(row[0])
        return out
    inputs = h.session.read(values)
    outputs = r.get("outputs")
    if isinstance(outputs, dict) and isinstance(outputs.get("outputs"), dict):
        outputs = outputs["outputs"]
    observed = {"status": r.get("status"), "exitReason": r.get("exitReason"), "error": r.get("error"),
                "output": outputs, "revision": r.get("revision"), "label": f"revision {number}"}
    return it.case_draft(f"Run {run_id} (revision {number})", {"inputs": inputs}, run_id, observed)


def check_case_input(case_input: Any) -> None:
    if not isinstance(case_input, dict):
        raise ApiError(400, "invalid_case_input", "a Studio workflow case input is {\"inputs\": {port: value}}",
                       location="input")
    if not isinstance(case_input.get("inputs", {}), dict):
        raise ApiError(400, "invalid_case_input", "inputs maps run input names to values", location="input.inputs")


# ====================================================================== the scratch copy
class _ScratchHost(hostmod.Host):
    """The engine of a private copy of a store: no historical release is rebuilt at start (no old run of the copy
    is read), and secret references resolve on the original store's host."""

    def __init__(self, path: Path, origin: Path):
        self._origin, self._booting = Path(origin), True
        super().__init__(path)
        self._booting = False

    def ensure_release(self, rev_id: str, history: bool = False, known: str | None = None):
        if history and self._booting:
            return None
        return super().ensure_release(rev_id, history, known)

    def secret(self, name: str) -> str | None:
        if not release.SECRET_NAME.fullmatch(name or ""):
            return None
        try:
            return (hostmod.secrets_root(self._origin) / name).read_text(encoding="utf-8").rstrip("\n") or None
        except OSError:
            return None


class Scratch:
    """A private copy of the store file (an SQLite backup: one consistent snapshot) in a temporary folder only this
    user may read, with an engine of its own. Use as a context manager: the folder is removed on exit."""

    def __init__(self, origin: hostmod.Host):
        self.origin = origin
        self.dir = Path(tempfile.mkdtemp(prefix="waw-improve-"))
        self.path = self.dir / "store.sqlite3"
        self.host: _ScratchHost | None = None
        try:
            src = sqlite3.connect(origin.path.as_uri() + "?mode=ro", uri=True, timeout=30)
            try:
                dst = sqlite3.connect(self.path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            self.host = self.make_host(self.path, origin.path)
        except BaseException:
            shutil.rmtree(self.dir, ignore_errors=True)
            raise

    @staticmethod
    def make_host(path: Path, origin: Path) -> "_ScratchHost":
        return _ScratchHost(path, origin)

    def __enter__(self) -> "Scratch":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        try:
            if self.host is not None:
                self.host.close()
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)


async def open_scratch(origin: hostmod.Host) -> Scratch:
    return await it.construct(Scratch, origin)


async def close_scratch(s: Scratch) -> None:
    await asyncio.to_thread(s.close)


def freeze_definition(sh: hostmod.Host, actor: str, project: str, def_id: str, definition: dict[str, Any]) -> str:
    """In a scratch store: the revision of `definition` as the next revision of `def_id` (the same revision when it
    equals one)."""
    def write(db):
        made = service.create_draft(db, actor, {"project": project, "definition": def_id, "body": definition,
                                                "layout": {}})
        return service.freeze(db, actor, made["draft"], {"generation": made["generation"],
                                                         "note": it.NOTE_PREFIX + "case run"})["revision"]
    return sh.session.write(write)


def freeze_inputs(sh: hostmod.Host, actor: str, project: str, rev_id: str, given: dict[str, Any]) -> dict[str, str]:
    """Each given value frozen as an input version of its port's type (unknown port: invalid_inputs)."""
    _, wf_id = runs._release(sh, rev_id)
    d = sh.definition(wf_id)
    ports = inputs_of(d)
    unknown = sorted(set(given) - set(ports))
    if unknown:
        raise ApiError(400, "invalid_inputs", f"{unknown[0]} is not an input of this workflow (its inputs: "
                       f"{', '.join(sorted(ports)) or 'none'})", location=f"inputs.{unknown[0]}")

    def write(db):
        return {port: service.freeze_input(db, actor, {"project": project, "port": port,
                                                       "type": d["data"][ports[port]]["type"],
                                                       "value": value})["inputVersion"]
                for port, value in given.items()}
    return sh.session.write(write)


def run_view(sh: hostmod.Host, actor: str, rid: str) -> tuple[dict[str, Any], int, int | None, list[str]]:
    """(the run, provider calls, tokens or None when not every call reported them, failed nodes)."""
    r = runs.get_run(sh, actor, rid)
    calls, tokens = 0, None
    try:
        u = runs.usage(sh, actor, rid)
        calls = len(u.get("attempts") or [])
        parts = [(u.get("metrics") or {}).get(m) or {} for m in ("input_tokens", "output_tokens")]
        if calls and all(p.get("complete") and isinstance(p.get("total"), (int, float)) for p in parts):
            tokens = int(sum(p["total"] for p in parts))
    except ApiError:
        pass
    errors = []
    if r.get("error"):
        errors.append(f"{r.get('node') or 'run'}: {r['error']}")
    for inv in r.get("invocations") or []:
        if inv.get("status") in ("failed", "blocked"):
            errors.append(f"{inv.get('node') or inv.get('run')}: {inv.get('status')} ({inv.get('exitReason')})")
    return r, calls, tokens, errors


async def drive_bounded(sh: hostmod.Host, rid: str, seconds: float) -> str | None:
    """Drive the scratch run until it rests; None when it did not within `seconds` (it is then cancelled)."""
    try:
        return await asyncio.wait_for(runs.drive(sh, rid), seconds)
    except asyncio.TimeoutError:
        try:
            await asyncio.to_thread(runs.cancel_tree, sh, service.OWNER, rid)
        except Exception:  # pragma: no cover  the copy is deleted anyway
            pass
        return None


# ====================================================================== execute
async def execute(ctx: Any, ref: dict[str, Any], token: str | None, definition: Any,
                  case_input: Any) -> dict[str, Any]:
    t0 = time.monotonic()
    kind = "studio-run"
    check_case_input(case_input)
    h, actor = await asyncio.to_thread(host_actor, ctx, ref, token)

    def check(db):
        require(db, actor, ref["project"], "run")
        d = _definition(db, ref)
        if d is not None:
            access_mod.require_visible(db, actor, ref["project"], ref["defId"])
        exists = d is not None and not d["archived"]
        return _execution(db, actor, ref, exists, _latest(db, ref["defId"]) if exists else None)
    ex = await asyncio.to_thread(h.session.read, check)
    if not ex["available"]:
        return it.case_result(kind, error=ex["reason"], seconds=time.monotonic() - t0)
    if not isinstance(definition, dict):
        return it.case_result(kind, error="the definition is not an object", seconds=time.monotonic() - t0)
    given = dict(case_input.get("inputs") or {})
    s = await open_scratch(h)
    try:
        sh = s.host
        try:
            rev = await asyncio.to_thread(freeze_definition, sh, actor, ref["project"], ref["defId"], definition)
            versions = await asyncio.to_thread(freeze_inputs, sh, actor, ref["project"], rev, given)
            res = await asyncio.to_thread(runs.launch, sh, actor, {
                "project": ref["project"], "revision": rev, "inputs": versions, "mode": "normal",
                "budget": service.DEFAULT_BUDGET})
        except ApiError as exc:
            return it.case_result(kind, error=f"the case could not be started: {exc.message}",
                                  seconds=time.monotonic() - t0, errors=[f"{exc.location or exc.code}: {exc.message}"])
        rid = res["run"]
        rested = await drive_bounded(sh, rid, it.CASE_SECONDS)
        r, calls, tokens, errors = await asyncio.to_thread(run_view, sh, actor, rid)
        outputs = r.get("outputs")
        if isinstance(outputs, dict) and isinstance(outputs.get("outputs"), dict):
            outputs = outputs["outputs"]
        status = r.get("status")
        error = None
        if rested is None:
            error = f"the case run did not finish within {int(it.CASE_SECONDS)} s (it was stopped)"
        elif status == "waiting":
            errors.append("the run waits for a reply or an event; a case run answers no wait")
        return it.case_result(kind, run_id=None, scratchRun=rid, status=status, seconds=time.monotonic() - t0,
                              error=error, synthetic=False, output=outputs, calls=calls, tokens=tokens,
                              exit=r.get("exitReason"), errors=errors)
    finally:
        await close_scratch(s)
