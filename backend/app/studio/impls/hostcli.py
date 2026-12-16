"""The live provider of Agent Studio (`provider.host-cli@1`): an Agent's call answered by one of this host's agent
CLIs, the same way a live native run calls one (`workflows/native/hostmodel.HostAgentModel`: a fresh read-only
session of the Model's `provider` and `model` in an empty scratch folder; the reply is the last JSON object).

The model sees the runtime's request: the Agent's role and instructions, its Skill, the typed input data and the
outcomes and output types it must answer with (`runtime.build_request`). The runtime checks the reply like any other
and asks again with what was wrong.

Nothing here turns live calls on. A call is refused (`live_off`) unless the host allows live models
(`[workflows] live_models`), and (`provider_unavailable`) unless the Model's provider is one this host enables; the
same is checked when a run is launched (`problems`). It is not a test double: the deterministic test faults never act
on it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from . import provider

REF = "provider.host-cli@1"
IMPL = "provider.hostCli"
# the AppContext and event loop of the running app (`attach` at app start): Studio providers answer in a worker thread
_BRIDGE: dict[str, Any] = {}


def attach(ctx: Any, loop: asyncio.AbstractEventLoop) -> None:
    _BRIDGE.update(ctx=ctx, loop=loop)


def detach(ctx: Any) -> None:
    if _BRIDGE.get("ctx") is ctx:
        _BRIDGE.clear()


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

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any],
               request: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
        from ...workflows.adapters import TransientError
        from ...workflows.engine import Fail
        from ...workflows.native.hostmodel import ADAPTER, HostAgentModel

        probs = problems(settings)
        if probs:
            raise Fail(probs[0]["code"], probs[0]["message"])
        if request is None or not request.get("messages"):
            raise Fail("provider_unavailable", "the live provider needs the runtime's request")
        ctx, loop = _BRIDGE["ctx"], _BRIDGE["loop"]
        st = {"provider": settings["provider"], "model": str(settings.get("model") or ""),
              "timeoutSeconds": int(settings.get("timeoutSeconds") or 300),
              "maxOutputChars": int(settings.get("maxOutputChars") or 20000)}
        model = HostAgentModel(ctx, Path(ctx.settings.state_dir) / "workflow-sandbox")
        # the Studio Toolbox is not offered to a CLI: the request carries no tool
        req = dict(request, tools=[])
        fut = asyncio.run_coroutine_threadsafe(model.invoke(req, None, profile={"adapter": ADAPTER, "settings": st}), loop)
        try:
            got = fut.result(st["timeoutSeconds"] + 30)
        except TimeoutError as exc:
            fut.cancel()
            raise TransientError(f"the model call took longer than {st['timeoutSeconds']} s") from exc
        if not isinstance(got, dict):
            return "", {}
        if "_refused" in got or "_unparsable" in got:
            # an answer the runtime cannot check: it asks again, saying the reply is one JSON object
            return "", {}
        return str(got.get("outcome") or ""), got.get("data") if isinstance(got.get("data"), dict) else {}
