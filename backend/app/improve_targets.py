"""Validate & Improve: the target adapters. One place that knows, for each kind of target, how to read its current
version (`snapshot`), check a revised definition (`validate`), execute one case on a definition in isolation
(`execute`), write a candidate back explicitly (`apply`) and turn a real past run into a case (`import_run`).

Target refs:

- `{"kind": "studio-workflow", "store", "project", "defId"}`: an Agent Studio workflow (`improve_targets_studio`);
- `{"kind": "task-force", "store", "project", "forceId"}`: a Studio task force (`improve_targets_force`);
- `{"kind": "workflow", "wfId"}`: a standalone versioned workflow of `/workflows` (`improve_targets_workflow`).

Isolation: a case never runs against the user's data. A Studio case runs on a private, temporary copy of the store
file (its runs, drafts, revisions and inputs are thrown away with the copy); a standalone workflow case runs on its
own temporary engine database with the workflow's fixture or generic synthetic world; a task force case asks only
the force's manager for its plan (on a store copy) and never launches a worker. Nothing reaches the original until
`apply`, which checks the base the candidate was made from.

`app` is the FastAPI application (or its `AppContext`); `token` is the caller's optional `X-Studio-Token`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from typing import Any

from .deps import AppContext
from .errors import ApiError

KINDS = ("studio-workflow", "task-force", "workflow")
ACCESS = ("read", "edit", "run", "apply")
# the Studio project capabilities each access needs (`run`: a case run changes nothing, but it is the user's run)
CAPS = {"read": ("read",), "edit": ("edit",), "run": ("edit", "run"), "apply": ("edit",)}
CASE_SECONDS = 600.0  # one case run, at most (then it is stopped and reported as an error)
NOTE_PREFIX = "Validate & Improve: "


# ====================================================================== shared helpers
def ctx_of(app: Any) -> AppContext:
    if isinstance(app, AppContext):
        return app
    state = getattr(app, "state", None)
    ctx = getattr(state, "ctx", None)
    if ctx is None:
        raise RuntimeError("no application context")
    return ctx


def canonical(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(definition: Any) -> str:
    """The digest of a definition body (the same function for every kind: a candidate's digest and the target's
    `current.digest` compare)."""
    return hashlib.sha256(canonical(definition).encode()).hexdigest()


def bad_ref(message: str) -> ApiError:
    return ApiError(400, "bad_target_ref", message, location="ref")


def stale(current: dict[str, Any], message: str | None = None) -> ApiError:
    return ApiError(409, "stale_target", message or f"The target changed: it is now at {current.get('label')}. "
                    "Evaluate again on the current version.", {"current": current})


def draft_pending(current: dict[str, Any], message: str | None = None) -> ApiError:
    return ApiError(409, "draft_pending", message or "There are unsaved changes in your draft of this target. "
                    "Applying would replace them (send overwriteDraft to do so).", {"current": current})


def check_base(current: dict[str, Any], base: Any, overwrite_draft: Any, compare_version: bool = True) -> None:
    """Refuse an apply whose base is not the target's current version (`stale_target`), or that would replace a
    pending draft without leave (`draft_pending`). `overwrite_draft`: False; True (whatever draft is pending now);
    or the `draftToken` of the draft the user agreed to replace (another draft since: refused). Adapters call this in
    the transaction that writes, so no draft saved between the check and the write is lost."""
    if not isinstance(base, dict) or base.get("digest") != current.get("digest") or (
            compare_version and base.get("version") != current.get("version")) or current.get("digest") is None:
        raise stale(current)
    if current.get("draftPending"):
        if not overwrite_draft:
            raise draft_pending(current)
        if isinstance(overwrite_draft, str) and overwrite_draft != current.get("draftToken"):
            raise draft_pending(current, "The draft changed after you allowed replacing it: review it, then allow "
                                         "replacing it again.")


def overwrite_value(overwrite_draft: Any) -> bool | str:
    return overwrite_draft if isinstance(overwrite_draft, str) and overwrite_draft else bool(overwrite_draft)


async def construct(factory: Any, *args: Any) -> Any:
    """`factory(*args)` in a worker thread, for a scratch resource with `close()`. When the caller is cancelled while
    the thread still runs, the resource it then makes is closed (it would leak otherwise)."""
    task = asyncio.ensure_future(asyncio.to_thread(factory, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def done(t: asyncio.Future) -> None:
            if not t.cancelled() and t.exception() is None:
                threading.Thread(target=t.result().close, daemon=True).start()
        task.add_done_callback(done)
        raise


def apply_note(note: Any) -> str:
    text = (note if isinstance(note, str) else "").strip() or "applied an improvement candidate"
    return text if text.startswith(NOTE_PREFIX) else NOTE_PREFIX + text


def require_access(access: str) -> None:
    if access not in ACCESS:
        raise ValueError(f"access is one of {', '.join(ACCESS)}")


def diag(severity: str, location: Any, message: Any) -> dict[str, Any]:
    return {"severity": severity if severity in ("error", "warning") else "error",
            "location": str(location or ""), "message": str(message or "")}


def from_error(exc: ApiError) -> dict[str, Any]:
    return diag("error", exc.location or "", exc.message)


def case_result(kind: str, *, run_id: str | None = None, status: str | None = None, seconds: float = 0.0,
                error: str | None = None, synthetic: bool = False, output: Any = None, calls: int = 0,
                tokens: int | None = None, exit: str | None = None, errors: list[str] | None = None,
                **extra: Any) -> dict[str, Any]:
    """What `execute` returns. `errors`: the failed nodes / problems of the run (the `no-errors` criterion);
    `execution.error`: why the case could not be executed or did not finish (the result is then an error)."""
    errs = list(errors or [])
    if error and error not in errs:
        errs.insert(0, error)
    out = {"execution": {"kind": kind, "runId": run_id, "status": status, "seconds": round(seconds, 3),
                         "error": error, **extra},
           "synthetic": synthetic, "output": output,
           "usage": {"calls": calls, "tokens": tokens, "seconds": round(seconds, 3)},
           "exit": exit, "errors": errs}
    return out


def case_draft(title: str, case_input: dict[str, Any], run_id: str, observed: dict[str, Any],
               notes: str = "") -> dict[str, Any]:
    """A CaseDraft from a real past run. Its one criterion asks for a completed run (edit it to say more)."""
    return {"title": title[:200], "input": case_input,
            "criteria": [{"id": "c1", "kind": "status", "expected": "completed"}],
            "holdout": False, "enabled": True, "notes": notes,
            "source": {"kind": "run", "runId": run_id, "observed": observed}}


def _module(ref: Any):
    if not isinstance(ref, dict) or ref.get("kind") not in KINDS:
        raise bad_ref("a target ref is an object whose kind is studio-workflow, task-force or workflow")
    if ref["kind"] == "workflow":
        from . import improve_targets_workflow as m
    elif ref["kind"] == "studio-workflow":
        from . import improve_targets_studio as m
    else:
        from . import improve_targets_force as m
    return m


def normalise_ref(ref: Any) -> dict[str, Any]:
    """The ref with exactly its kind's keys (each a non-empty string), else 400 bad_target_ref."""
    return _module(ref).normalise(ref)


# ====================================================================== the contract
def snapshot(app: Any, ref: dict[str, Any], token: str | None = None, access: str = "read") -> dict[str, Any]:
    """`{title, exists, current, execution, definition}` of the target now. `access` (read | edit | run | apply) is
    checked first (403 / 404 when the caller may not). A target that was deleted is `exists: false` (its
    `current.version` is None, nothing can run or be applied)."""
    require_access(access)
    m = _module(ref)
    return m.snapshot(ctx_of(app), m.normalise(ref), token, access)


def validate(app: Any, ref: dict[str, Any], token: str | None, definition: Any) -> list[dict[str, Any]]:
    """The diagnostics `{severity, location, message}` of a revised definition of the target (nothing is stored).
    A definition with an `error` diagnostic can neither be executed nor applied."""
    m = _module(ref)
    return m.validate(ctx_of(app), m.normalise(ref), token, definition)


async def execute(app: Any, ref: dict[str, Any], token: str | None, definition: Any,
                  case_input: Any) -> dict[str, Any]:
    """Run one case on `definition` (the current one or a candidate) in isolation and return
    `{execution, synthetic, output, usage: {calls, tokens, seconds}, exit, errors}`. A case that cannot be
    executed returns `execution.error` (verdict error); a refused case input (workflow `live`) and a caller without
    `edit` + `run` raise."""
    m = _module(ref)
    return await m.execute(ctx_of(app), m.normalise(ref), token, definition, case_input)


def check_case_input(ref: dict[str, Any], case_input: Any) -> None:
    """400 when a case input cannot be a case of this kind of target (workflow `live`: `effects_not_isolated`)."""
    m = _module(ref)
    m.check_case_input(case_input)


def apply(app: Any, ref: dict[str, Any], token: str | None, definition: Any, base: dict[str, Any],
          overwrite_draft: bool | str = False, note: str | None = None) -> dict[str, Any]:
    """Write `definition` to the target as its next version and return the new `current`. `base` is the `current`
    the candidate was made from: another current version is `409 stale_target` (`details.current`); a pending user
    draft is `409 draft_pending` unless `overwrite_draft` (True, or the `current.draftToken` the user agreed to
    replace). An invalid definition is `400 invalid_definition`. The checks and the write are one transaction."""
    m = _module(ref)
    return m.apply(ctx_of(app), m.normalise(ref), token, definition, base, overwrite_value(overwrite_draft), note)


def import_run(app: Any, ref: dict[str, Any], token: str | None, run_id: str) -> dict[str, Any]:
    """A CaseDraft from a real past run (studio, workflow) or mission (task force) of this target: its inputs become
    the case input, its recorded outcome `source.observed`."""
    m = _module(ref)
    if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
        raise ApiError(400, "bad_request", "fromRun is a run or mission id", location="fromRun")
    return m.import_run(ctx_of(app), m.normalise(ref), token, run_id)
