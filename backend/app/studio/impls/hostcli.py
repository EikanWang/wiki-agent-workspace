"""The live provider of Agent Studio (`provider.host-cli@1`): an Agent's call answered by one of this host's agent
CLIs, the same way a live native run calls one (`workflows/native/hostmodel.HostAgentModel`: a new session of the
Model's `provider` and `model`, started in an empty scratch folder; the reply is the last JSON object). The `model`
setting may end in `#level`, the reasoning level of the session (`split_model`).

What the workflow controls is only what it offers: no workflow tool, Source or Toolbox reaches the CLI. What the CLI
itself may do in that session (its own built-in tools, files outside the folder, the network) is the provider's
own behaviour under its own configuration on this host, not something Studio enforces: the host asks Codex for its
read-only sandbox and Antigravity for plan mode, and starts OpenCode with no restriction of its own, so OpenCode
applies its own configured permissions (`behaviour`).

An Agent that edits files (`workspace: "write"` in its body) is the one exception: in a Task Force attempt its turns
start in the attempt's workspace without the read-only request, and Codex may write there and, for a Git worktree, in
the repository's Git folder (`force_runner.writable_roots`) so it can commit. Anywhere else it reads like any Agent.

The model sees the runtime's request: the Agent's role and instructions, its Skill, the typed input data and the
outcomes and output types it must answer with (`runtime.build_request`). The runtime checks the reply like any other
and asks again with what was wrong.

Nothing here turns live calls on. A call is refused (`live_off`) unless the host allows live models
(`[workflows] live_models`), and (`provider_unavailable`) unless the Model's provider is one this host enables; the
same is checked when a run is launched (`problems`). It is not a test double: the deterministic test faults never act
on it.

A run on a machine (`studio.machine`) answers there instead: the CLI the machine has (as of its last probe) runs
over SSH in the run's folder on the machine, after the run's env script, and is not asked for a read-only sandbox
(the folder is the run's work area). The turn is recorded in the run's machine trace.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

from . import RefusedReply, provider

REF = "provider.host-cli@1"
IMPL = "provider.hostCli"
LEVEL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,39}")
LEVEL_DOC = "letters, digits, - and _ (at most 40 characters), not starting with -"
# the AppContext and event loop of the running app (`attach` at app start): Studio providers answer in a worker thread
_BRIDGE: dict[str, Any] = {}


def split_model(value: Any) -> tuple[str, str | None]:
    """(model identifier, reasoning level) of a live Model's `model` setting: "p/m#high" is p/m at level high, "#high"
    the provider's default model at that level, "p/m" and "" set no level. The level reaches the CLI as a session's
    own does (OpenCode's variant, Codex's reasoning effort, Antigravity's effort)."""
    base, sep, level = str(value or "").partition("#")
    return base, level if sep else None


def join_model(model: str, level: str | None) -> str:
    """The `model` setting of `model` at the reasoning `level` (none: `model` itself)."""
    return f"{model}#{level}" if level else model


def attach(ctx: Any, loop: asyncio.AbstractEventLoop) -> None:
    _BRIDGE.update(ctx=ctx, loop=loop)


def detach(ctx: Any) -> None:
    if _BRIDGE.get("ctx") is ctx:
        _BRIDGE.clear()


BEHAVIOUR = {
    "codex": "Codex runs in its read-only sandbox (the host asks for it), or may write in its Task Force workspace when "
             "the Agent edits files; its own tools follow Codex's rules.",
    "antigravity": "Antigravity runs in plan mode (the host asks for it), unless the Agent edits files in its Task Force "
                   "workspace; its own tools follow Antigravity's rules.",
    "opencode": "OpenCode runs with its own configured permissions: the host adds no restriction, so its built-in "
                "tools (reading files, commands, the web) are whatever your OpenCode configuration allows.",
}


def behaviour(provider_name: str) -> str:
    """What the CLI itself may do in a live call's session (beyond the workflow, which offers it no tool)."""
    return BEHAVIOUR.get(provider_name, "This CLI applies its own configured permissions; the host adds none.")


def choices() -> list[str]:
    """The agent CLIs a live Model may name (the `agent-cli` model adapter's contract)."""
    from ...workflows.native.registry import MODEL_ADAPTERS

    return list(MODEL_ADAPTERS["agent-cli"]["settings"]["provider"]["of"])


def enabled(ctx: Any = None) -> list[str]:
    """The agent CLIs this host enables, in contract order."""
    ctx = ctx if ctx is not None else _BRIDGE.get("ctx")
    have = set((getattr(getattr(ctx, "providers", None), "adapters", None) or {}).keys())
    return [p for p in choices() if p in have]


def live_on(ctx: Any = None) -> bool:
    from ...workflows.native.hostmodel import live_enabled

    ctx = ctx if ctx is not None else _BRIDGE.get("ctx")
    return ctx is not None and live_enabled(ctx)


def problems(settings: dict[str, Any], where: str = "model") -> list[dict[str, Any]]:
    """Why a call of a live Model with these settings would be refused on this host now (empty: it would not)."""
    ctx = _BRIDGE.get("ctx")
    at = (lambda k: f"{where}.{k}" if where else k)
    if ctx is None:
        return [{"path": at("provider"), "code": "provider_unavailable", "message": "this host runs no agent CLI for Studio"}]
    if not live_on(ctx):
        return [{"path": at("provider"), "code": "live_off",
                 "message": "live model calls are off on this host ([workflows] live_models = false): the host's "
                            "settings decide, nothing in a project turns them on"}]
    p = str(settings.get("provider") or "")
    if p not in enabled(ctx):
        return [{"path": at("settings.provider"), "code": "provider_unavailable",
                 "message": f"{p or 'no provider'} is not an agent CLI this host enables "
                            f"({', '.join(enabled(ctx)) or 'none'})"}]
    return []


@provider(IMPL)
class HostCliProvider:
    """One live call per attempt; see the module docstring."""

    double = False
    uses_request = True
    reports = ()
    models = ("host-cli",)

    @staticmethod
    def call_seconds(settings: dict[str, Any]) -> int:
        """How long one call with these settings may take: the Model's time limit and the margin `answer` waits
        beyond it. A run on a machine whose limit is longer gets that from its own attempt limit (`runs.start_reserved`)."""
        from ...workflows.native.hostmodel import CALL_MARGIN, CALL_TIMEOUT

        return int(settings.get("timeoutSeconds") or CALL_TIMEOUT) + CALL_MARGIN

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any],
               request: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
        from ...workflows.adapters import TransientError
        from ...workflows.engine import Fail
        from ...workflows.native.hostmodel import ADAPTER, CALL_MARGIN, CALL_TIMEOUT, HostAgentModel

        probs = problems(settings)
        if probs:
            raise Fail(probs[0]["code"], probs[0]["message"])
        if request is None or not request.get("messages"):
            raise Fail("provider_unavailable", "the live provider needs the runtime's request")
        ctx, loop = _BRIDGE["ctx"], _BRIDGE["loop"]
        base, level = split_model(settings.get("model"))
        st = {"provider": settings["provider"], "model": base,
              "timeoutSeconds": int(settings.get("timeoutSeconds") or CALL_TIMEOUT),
              "maxOutputChars": int(settings.get("maxOutputChars") or 20000)}
        if level:
            st["variant"] = level
        from .. import machine

        # a run on a machine: the CLI answers there, with the machine's own CLI, in the run's folder on it
        cur = machine.CURRENT.get()
        snap = machine.of_run(cur["host"], cur["run"]) if cur else None
        remote = None
        if snap is not None:
            remote = asyncio.run_coroutine_threadsafe(machine.remote_context(ctx, cur["host"], cur["run"], snap),
                                                      loop).result(300)
            st["timeoutSeconds"] = max(st["timeoutSeconds"], int(snap.get("timeoutSeconds") or 0))
        # a task force attempt (`force_runner`): its turns, also those of nested workflows, start in its workspace
        cwd, writable = None, None
        if cur and remote is None:
            from .. import force_runner
            found = force_runner.cwd_of(cur["host"], cur["run"])
            cwd = Path(found) if found else None
            # an Agent that edits files (`workspace: write`) may change that workspace only; elsewhere it reads
            if cwd is not None and request.get("workspace") == "write":
                writable = force_runner.writable_roots(cwd)
        # the pictures of the run's own frozen inputs that this call's data names, in item order (`message_items`)
        pictures = []
        if cur:
            from .. import message_items
            try:
                pictures = cur["host"].session.read(message_items.resolve, cur["run"], request.get("data"))
            except message_items.PictureLost as exc:
                raise Fail("image_unavailable", str(exc)) from None
        model = HostAgentModel(ctx, Path(ctx.settings.state_dir) / "workflow-sandbox")
        # the Studio Toolbox is not offered to a CLI: the request carries no tool
        req = dict(request, tools=[])
        fut = asyncio.run_coroutine_threadsafe(model.invoke(req, None, profile={"adapter": ADAPTER, "settings": st},
                                                            remote=remote, cwd=cwd, pictures=pictures,
                                                            writable=writable), loop)
        t0, got, err = time.time(), None, None
        try:
            got = fut.result(st["timeoutSeconds"] + CALL_MARGIN)
        except TimeoutError as exc:
            fut.cancel()
            err = f"the model call took longer than {st['timeoutSeconds']} s"
            raise TransientError(err) from exc
        except Exception as exc:
            err = str(exc)[:500] or type(exc).__name__
            raise
        finally:
            if remote is not None:
                text = json.dumps(got, ensure_ascii=False) if got is not None else ""
                machine.record_turn(cur["host"], cur["run"], cur["op"], cur["node"], snap, remote["cwd"],
                                    st["provider"], t0, 0 if err is None else None, text, err)
        return envelope(got)


def envelope(got: Any) -> tuple[str, dict[str, Any]]:
    """The (outcome, data) of a CLI's answer, only when it is one reply envelope: a non-empty text `outcome` and an
    object `data`, nothing else. Anything else is refused with why (`RefusedReply`): the runtime asks again, and an
    outcome that writes no output is never taken from a reply without a valid `data`."""
    if not isinstance(got, dict):
        raise RefusedReply("the answer is not one JSON object with outcome and data")
    if "_refused" in got:
        raise RefusedReply(str(got["_refused"]))
    if "_unparsable" in got:
        raise RefusedReply("the answer has no JSON object: answer with exactly one JSON object with outcome and data")
    extra = sorted(set(got) - {"outcome", "data"})
    if extra:
        raise RefusedReply(f"the reply has only outcome and data, not {', '.join(extra)}")
    if not isinstance(got.get("outcome"), str) or not got["outcome"].strip():
        raise RefusedReply("outcome must be the name of one outcome (a text)")
    if "data" not in got:
        raise RefusedReply("data is missing: give data as an object (empty, {}, when the outcome writes no output)")
    if not isinstance(got["data"], dict):
        raise RefusedReply(f"data must be an object, not {type(got['data']).__name__}")
    return got["outcome"], got["data"]
