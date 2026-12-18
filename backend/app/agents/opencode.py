"""OpenCode adapters.

* CLI mode, chosen by `opencode --version` (on a machine: its last probe; unknown = v2, what Set up installs):
  v2: `opencode run --format json [--session ID] [--model P/M[#VARIANT]] <prompt>` (cwd = WS);
  v1: `opencode run --format json --dir WS [--session ID] [--model P/M] [--variant V] <prompt>`;
  and `opencode session list --format json`. Each JSON line carries `type`, `sessionID` and a
  `part` (text/tool/step events). Observed with opencode 1.18.x and 2.3.x.
* Server mode: a known loopback `opencode serve` instance (config `server_url`). Uses the
  documented HTTP API (`/api/session`, `/api/session/{id}/prompt`, `/api/event` SSE,
  `/api/session/{id}/permission/{rid}/reply`, `/api/session/{id}/interrupt`).
  Starting a separate server does not attach to a TUI's server; configure one instance
  and point both the terminal (`opencode --attach`/`--port`) and this app at it.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from ..config import ProviderConfig
from .base import (
    AgentAdapter,
    AgentEvent,
    Capabilities,
    NativeSession,
    ProviderError,
    SubprocessTurn,
    TurnContext,
    TurnHandle,
    classify_error,
    resolve_executable,
    run_capture,
)

LONG_PROMPT = 100_000  # bytes; longer prompts are sent on stdin
# every reasoning level OpenCode models name; each model has some of them (GPT: none … xhigh, Claude: low … max)
OPENCODE_VARIANTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def _ms_to_iso(ms: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(ms) / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError):
        return None


def opencode_major(version: str | None) -> int | None:
    """2 for "opencode v2.3.2" / "2.3.2"; None when there is no version."""
    m = re.search(r"(\d+)\.\d+", version or "")
    return int(m.group(1)) if m else None


def is_v2(version: str | None) -> bool:
    """OpenCode v2's `run` (no --dir, no --variant). An unknown version counts as v2: Set up installs the latest."""
    major = opencode_major(version)
    return major is None or major >= 2


def _model_of(src: Any) -> tuple[str | None, str | None]:
    """(provider/model, variant) of a config's `model`: "p/m" (v1), "p/m#variant" or {providerID, model, variant} (v2)."""
    v = src.get("model") if isinstance(src, dict) else None
    variant = src.get("variant") if isinstance(src, dict) and isinstance(src.get("variant"), str) else None
    if isinstance(v, str) and v.strip():
        base, _, var = v.strip().partition("#")
        return base, var or variant
    if isinstance(v, dict) and isinstance(v.get("providerID"), str) and isinstance(v.get("model"), str):
        return f"{v['providerID']}/{v['model']}", v.get("variant") if isinstance(v.get("variant"), str) else variant
    return None, None


def _default_from_config(cfg: Any, profile: str | None) -> dict[str, str | None]:
    """The model OpenCode uses without `--model`: the agent's own model (when the app runs with `--agent`),
    else the top-level `model`. `cfg` is v1's merged config, or v2's list of config documents (later ones win)."""
    out: dict[str, str | None] = {"model": None, "variant": None}
    if isinstance(cfg, list):
        layers = [x["info"] for x in cfg if isinstance(x, dict) and isinstance(x.get("info"), dict)]
    elif isinstance(cfg, dict):
        layers = [cfg]
    else:
        return out
    agent = top = (None, None)
    for layer in layers:
        for key in ("agent", "agents"):  # v2: `agents` (`agent` is deprecated)
            a = (layer.get(key) or {}).get(profile) if profile and isinstance(layer.get(key), dict) else None
            if _model_of(a)[0]:
                agent = _model_of(a)
        if _model_of(layer)[0]:
            top = _model_of(layer)
    model, variant = agent if agent[0] else top
    out["model"] = model.strip() if model else None
    out["variant"] = variant.strip() if variant and variant.strip() else None
    return out


VARIANT_UNAVAILABLE = re.compile(r"variant unavailable for \S+?: (\S+)", re.I)


def _model_variants(m: dict[str, Any]) -> dict[str, list[str]]:
    """{"variants": [...]} with the reasoning levels a model offers (v1: a dict keyed by name, v2: a list of {id}), else {}."""
    v = m.get("variants")
    names = list(v) if isinstance(v, dict) else [x["id"] for x in v if isinstance(x, dict) and isinstance(x.get("id"), str)] if isinstance(v, list) else []
    return {"variants": [str(n) for n in names]} if names else {}


def _reported_model(ref: Any) -> dict[str, Any] | None:
    if isinstance(ref, dict) and ref.get("providerID") and ref.get("id"):
        return {"model": f"{ref['providerID']}/{ref['id']}", "variant": ref.get("variant"), "reported": True}
    return None


class OpenCodeCliTurn(SubprocessTurn):
    def __init__(self, args: list[str], *a: Any, fallback: list[str] | None = None, v2: bool = False, **kw: Any):
        super().__init__(args, *a, **kw)
        self._remote, self._provider = kw.get("remote"), kw.get("provider")
        self.fallback = fallback  # the same command line without the reasoning level
        self.message_cli = args[0] if v2 else None

    async def events(self) -> AsyncIterator[AgentEvent]:
        """A reasoning level the model lacks ("Variant unavailable for P/M: max") fails before the turn starts:
        it runs again once with the model's default level."""
        streamed = False
        native_id: str | None = None
        async for ev in self._attempt():
            m = VARIANT_UNAVAILABLE.search(str(ev.payload.get("message") or "")) if ev.type == "failed" else None
            if m and self.fallback is not None and not streamed and not self.cancelled:
                yield AgentEvent("notice", {"message": f"this model has no '{m.group(1)}' reasoning level: "
                                                       "answering with its default level instead"})
                args = self.fallback
                if native_id and "--session" not in args:  # the failed attempt already made the session
                    args = [*args[:4], "--session", native_id, *args[4:]]
                self.args = self._remote.wrap(args, self._provider) if self._remote is not None else args
                self.fallback, self.stderr_tail = None, []
                async for ev2 in self._attempt():
                    if not (ev2.type == "started" and native_id and ev2.payload.get("native_session_id") == native_id):
                        yield ev2
                return
            streamed = streamed or ev.type in ("delta", "tool_activity", "permission_request")
            if ev.type == "started":
                native_id = ev.payload.get("native_session_id") or native_id
            yield ev

    async def _attempt(self) -> AsyncIterator[AgentEvent]:
        await self.start()
        native_id: str | None = None
        failed: AgentEvent | None = None
        message_id = None
        texts: dict[str, str] = {}
        order: list[str] = []
        async for line in self.lines():
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            sid = ev.get("sessionID") or (ev.get("part") or {}).get("sessionID")
            if sid and native_id is None:
                native_id = sid
                yield AgentEvent("started", {"native_session_id": sid})
            etype = ev.get("type")
            part = ev.get("part") or {}
            if etype == "text" or part.get("type") == "text":
                message_id = part.get("messageID") or message_id
                pid = part.get("id") or f"p{len(order)}"
                if pid not in texts:
                    order.append(pid)
                texts[pid] = part.get("text", "")
                yield AgentEvent("delta", {"part_id": pid, "text": texts[pid], "replace": True})
            elif etype == "tool" or part.get("type") == "tool":
                state = part.get("state") or {}
                yield AgentEvent("tool_activity", {
                    "tool": part.get("tool"), "status": state.get("status"),
                    "title": state.get("title"), "call_id": part.get("callID"),
                })
            elif etype == "permission" or part.get("type") == "permission":
                yield AgentEvent("permission_request", {
                    "request_id": ev.get("id") or part.get("id"),
                    "relay_supported": False,
                    "description": part.get("title") or ev.get("title") or "OpenCode requested a permission",
                    "options": [],
                    "raw": ev,
                })
            elif etype == "step_finish" or part.get("type") == "step-finish":
                if part.get("reason") in (None, "stop", "end_turn", "end-turn", "length", "tool-calls"):
                    pass
            elif etype == "error":
                msg = ev.get("error") or ev.get("message") or line
                if isinstance(msg, dict):
                    msg = msg.get("data", {}).get("message") or msg.get("message") or json.dumps(msg)
                failed = AgentEvent("failed", {"code": classify_error(str(msg)), "message": str(msg)[:4000]})
        rc = await self.wait()
        if self.cancelled:
            yield AgentEvent("cancelled", {})
            return
        if failed is not None:
            yield failed
            return
        full = "".join(texts[p] for p in order)
        if rc != 0 and not full:
            err = self.stderr_text() or f"opencode exited with status {rc}"
            yield AgentEvent("failed", {"code": classify_error(err), "message": err[:4000], "exit_code": rc})
            return
        if native_id is None and not full:
            err = self.stderr_text() or "opencode produced no output"
            yield AgentEvent("failed", {"code": classify_error(err), "message": err[:4000], "exit_code": rc})
            return
        # Ask for this exact assistant message, never the session's current selection.
        if meta := await self._message_model(native_id, message_id):
            yield AgentEvent("turn_model", meta)
        yield AgentEvent("completed", {"text": full, "exit_code": rc})

    async def _message_model(self, session_id: str | None, message_id: str | None) -> dict[str, Any] | None:
        if not self.message_cli or not all(isinstance(x, str) and re.fullmatch(r"[\w-]+", x) for x in (session_id, message_id)):
            return None
        argv = [self.message_cli, "api", "GET", f"/api/session/{session_id}/message/{message_id}"]
        if self._remote:
            argv = replace(self._remote, env_file="").wrap(argv, self._provider)
        try:
            code, out, _ = await run_capture(argv, cwd=self.cwd, env=self.env, timeout=5)
            msg = json.loads(out) if code == 0 else None
        except (OSError, ProviderError, ValueError):
            return None
        if isinstance(msg, dict):
            msg = msg.get("data", msg)
        if isinstance(msg, dict) and msg.get("type") == "assistant" and msg.get("id") == message_id:
            return _reported_model(msg.get("model"))
        return None


class OpenCodeCliAdapter(AgentAdapter):
    name = "opencode"

    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg
        self.exe = resolve_executable(cfg.bin, "opencode")
        self._caps: Capabilities | None = None

    async def capabilities(self) -> Capabilities:
        if self._caps is not None:
            return self._caps
        caps = Capabilities(provider="opencode", available=False, mode="cli", executable=self.exe,
                            can_stream_deltas=False, can_cancel=True, can_resume=True, can_list_sessions=True, can_select_model=True)
        if not self.exe:
            caps.error = "opencode executable not found on PATH; install OpenCode or set agents.opencode.bin"
            self._caps = caps
            return caps
        try:
            rc, out, err = await run_capture([self.exe, "--version"], timeout=20)
            caps.version = (out or err).strip().splitlines()[0] if (out or err).strip() else None
            caps.available = rc == 0
            if rc != 0:
                caps.error = f"`opencode --version` failed: {(err or out).strip()[:300]}"
        except (ProviderError, OSError) as exc:
            caps.error = str(exc)
        caps.notes.append("CLI JSON mode reports whole text parts, not token deltas.")
        caps.notes.append("Permission prompts cannot be relayed in CLI mode; OpenCode applies its configured permission rules.")
        self._caps = caps
        return caps

    async def list_sessions(self, workspace: Path) -> list[NativeSession]:
        if not self.exe:
            raise ProviderError("PROVIDER_UNAVAILABLE", "opencode executable not found")
        rc, out, err = await run_capture([self.exe, "session", "list", "--format", "json", "-n", "200"], cwd=workspace, timeout=60)
        if rc != 0:
            raise ProviderError(classify_error(err), f"opencode session list failed: {err.strip()[:500] or rc}")
        start = out.find("[")
        if start < 0:
            return []
        try:
            data = json.loads(out[start:])
        except json.JSONDecodeError as exc:
            raise ProviderError("PROVIDER_FAILED", f"could not parse opencode session list: {exc}")
        out_sessions: list[NativeSession] = []
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            out_sessions.append(NativeSession(
                native_id=str(item["id"]), title=item.get("title"), directory=item.get("directory"),
                updated_at=_ms_to_iso(item.get("updated")),
            ))
        return out_sessions

    async def create_session(self, workspace: Path, title: str | None = None) -> str | None:
        # The CLI allocates the session id when the first turn starts.
        return None

    async def resume_turn(self, ctx: TurnContext) -> TurnHandle:
        if not self.exe and ctx.remote is None:  # on a machine its own opencode runs (RemoteExec.bins)
            raise ProviderError("PROVIDER_UNAVAILABLE", "opencode executable not found")
        if ctx.remote is not None:
            version = ctx.remote.versions.get("opencode")
        else:
            version = (await self.capabilities()).version
        v2 = is_v2(version)
        args = [self.exe or "opencode", "run", "--format", "json"]
        isolate = ctx.isolate if ctx.remote is None else None
        # (the background service has its own environment: a private server gets the turn's, e.g. its skill denials)
        if (isolate or (ctx.skill_deny and ctx.remote is None)) and v2:
            args.append("--standalone")
        if not v2:
            args += ["--dir", str(ctx.cwd or ctx.workspace)]  # v2 has no --dir: the process cwd is the session folder
        if ctx.native_session_id:
            args += ["--session", ctx.native_session_id]
        elif ctx.title:
            args += ["--title", ctx.title[:120]]
        if self.cfg.profile:
            args += ["--agent", self.cfg.profile]
        pick: list[str] = []  # model and reasoning level
        plain: list[str] = []  # the same without the reasoning level
        if v2:  # no --variant: the model is "provider/model#variant", so a variant alone needs the default model
            model = ctx.model
            if ctx.variant and not model:
                if ctx.remote is None:
                    model = (await self.default_model(ctx.cwd or ctx.workspace)).get("model")
                else:  # the machine's own config decides (the copy Set up made, or its own)
                    model = (await self.remote_default_model(ctx.remote)).get("model")
            if model:
                base = model.split("#", 1)[0]
                pick = ["--model", f"{base}#{ctx.variant}" if ctx.variant else model]
                plain = ["--model", base] if ctx.model else []
        else:
            if ctx.model:
                pick = plain = ["--model", ctx.model]
            if ctx.variant:
                pick = [*pick, "--variant", ctx.variant]
        tail = list(self.cfg.extra_args)
        tail += [f"--file={p}" for p in ctx.attachments]
        # one argument is at most 128 KiB (Linux MAX_ARG_STRLEN: "Argument list too long"): a long prompt goes on
        # stdin, which `opencode run` reads as the message when none is given. On an SSH host every prompt does: the
        # command line there is one quoted argument of ssh (RemoteExec.wrap), several times longer than the prompt
        # when it holds many quotes, and the remote shell has limits of its own
        stdin = ctx.prompt.encode("utf-8") if ctx.remote is not None or len(ctx.prompt.encode("utf-8")) > LONG_PROMPT else None
        if stdin is None:
            tail += ["--", ctx.prompt]
        env = None
        if (ctx.skill_roots or ctx.skill_deny) and ctx.remote is None:
            from ..skills import opencode_env, skill_id

            env = opencode_env(ctx.skill_roots, deny=[skill_id(p) for p in ctx.skill_deny], v2=v2)
        if isolate:
            from .. import instructions

            env = instructions.opencode_env(env if env is not None else dict(os.environ), isolate,
                                            instructions.isolated_config_dir(isolate))
        fallback = [*args, *plain, *tail] if pick != plain else None
        return OpenCodeCliTurn([*args, *pick, *tail], cwd=ctx.cwd or ctx.workspace, stdin_data=stdin, env=env,
                               remote=ctx.remote, provider="opencode", fallback=fallback, v2=v2)

    async def list_models(self) -> list[dict[str, Any]]:
        if not self.exe:
            return []
        try:
            rc, out, _err = await run_capture([self.exe, "models"], timeout=60)
        except ProviderError:
            return []
        if rc != 0:
            return []
        return [{"id": ln.strip(), "label": ln.strip()} for ln in out.splitlines() if ln.strip() and "/" in ln and " " not in ln.strip()]

    def variants(self) -> list[str]:
        return list(OPENCODE_VARIANTS)

    async def default_model(self, workspace: Path | None = None) -> dict[str, str | None]:
        """`opencode debug config` prints the merged (global + project) config; only its model keys are read."""
        none: dict[str, str | None] = {"model": None, "variant": None}
        if not self.exe:
            return none
        try:
            rc, out, _err = await run_capture([self.exe, "debug", "config"], cwd=workspace, timeout=30)
        except (ProviderError, OSError):
            return none
        return self._parse_debug_config(rc, out)

    async def remote_default_model(self, remote: Any) -> dict[str, str | None]:
        """The same, from `opencode debug config` on the machine (its PATH, OPENCODE_CONFIG and worktree), over the
        shared connection. The forwarded-variables file is left for the turn itself (sourcing it deletes it)."""
        import dataclasses

        argv = dataclasses.replace(remote, env_file="").wrap([self.exe or "opencode", "debug", "config"], "opencode")
        try:
            rc, out, _err = await run_capture(argv, cwd=Path.home(), timeout=30)
        except (ProviderError, OSError):
            return {"model": None, "variant": None}
        return self._parse_debug_config(rc, out)

    def _parse_debug_config(self, rc: int, out: str) -> dict[str, str | None]:
        none: dict[str, str | None] = {"model": None, "variant": None}
        starts = [i for i in (out.find("{"), out.find("[")) if i >= 0]  # v1: one object; v2: a list of documents
        if rc != 0 or not starts:
            return none
        try:
            return _default_from_config(json.loads(out[min(starts):]), self.cfg.profile)
        except json.JSONDecodeError:
            return none


# ---------------------------------------------------------------------- server mode


class OpenCodeServerTurn(TurnHandle):
    def __init__(self, adapter: "OpenCodeServerAdapter", ctx: TurnContext):
        self.adapter = adapter
        self.ctx = ctx
        self.native_id = ctx.native_session_id
        self._cancelled = False
        self._done = asyncio.Event()

    async def events(self) -> AsyncIterator[AgentEvent]:
        a = self.adapter
        client = a.client()
        try:
            if self.native_id is None:
                self.native_id = await a.create_session(self.ctx.workspace, self.ctx.title)
            assert self.native_id
            active = await a._active_sessions()
            if active is not None and self.native_id in active:
                yield AgentEvent("failed", {"code": "SESSION_BUSY", "message": "OpenCode reports this session is already running a turn"})
                return
            yield AgentEvent("started", {"native_session_id": self.native_id})
            if self.ctx.model:
                prov, _, mid = self.ctx.model.partition("/")
                body: dict[str, Any] = {"providerID": prov, "modelID": mid}
                if self.ctx.variant:
                    body["variant"] = self.ctx.variant
                r = await client.post(a.api(f"/session/{self.native_id}/model"), json=body, timeout=20)
                if r.status_code >= 400:
                    yield AgentEvent("notice", {"message": f"could not switch model to {self.ctx.model}: HTTP {r.status_code} {r.text[:200]}"})
            texts: dict[str, str] = {}
            order: list[str] = []
            async with client.stream("GET", a.api("/event"), timeout=httpx.Timeout(None, connect=10)) as resp:
                if resp.status_code != 200:
                    yield AgentEvent("failed", {"code": "PROVIDER_UNAVAILABLE", "message": f"event stream returned HTTP {resp.status_code}"})
                    return
                # Submit the prompt once the stream is open so no event is missed.
                r = await client.post(a.api(f"/session/{self.native_id}/prompt"),
                                      json={"prompt": {"text": self.ctx.prompt}}, timeout=60)
                if r.status_code == 404:
                    yield AgentEvent("failed", {"code": "SESSION_NOT_FOUND", "message": f"OpenCode server has no session {self.native_id}"})
                    return
                if r.status_code == 409:
                    yield AgentEvent("failed", {"code": "SESSION_BUSY", "message": r.text[:500]})
                    return
                if r.status_code >= 400:
                    yield AgentEvent("failed", {"code": classify_error(r.text), "message": f"HTTP {r.status_code}: {r.text[:500]}"})
                    return
                # 200/204 only means the prompt was accepted; wait for events.
                async for line in resp.aiter_lines():
                    if self._cancelled:
                        yield AgentEvent("cancelled", {})
                        return
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    etype = ev.get("type", "")
                    props = ev.get("properties") or ev.get("data") or {}
                    sid = props.get("sessionID") or (props.get("info") or {}).get("sessionID") or (props.get("part") or {}).get("sessionID")
                    if sid != self.native_id:
                        continue
                    if etype in ("session.step.started", "session.next.step.started"):
                        if meta := _reported_model(props.get("model")):
                            yield AgentEvent("turn_model", meta)
                    elif etype == "session.next.text.delta":
                        pid = props.get("textID") or "t"
                        if pid not in texts:
                            order.append(pid)
                            texts[pid] = ""
                        texts[pid] += props.get("delta", "")
                        yield AgentEvent("delta", {"part_id": pid, "text": props.get("delta", ""), "replace": False})
                    elif etype == "message.part.delta" and props.get("field") == "text":
                        pid = props.get("partID") or "t"
                        if pid not in texts:
                            order.append(pid)
                            texts[pid] = ""
                        texts[pid] += props.get("delta", "")
                        yield AgentEvent("delta", {"part_id": pid, "text": props.get("delta", ""), "replace": False})
                    elif etype == "message.part.updated":
                        part = props.get("part") or {}
                        if part.get("type") == "text":
                            pid = part.get("id") or "t"
                            if pid not in texts:
                                order.append(pid)
                            texts[pid] = part.get("text", "")
                            yield AgentEvent("delta", {"part_id": pid, "text": texts[pid], "replace": True})
                        elif part.get("type") == "tool":
                            st = part.get("state") or {}
                            yield AgentEvent("tool_activity", {"tool": part.get("tool"), "status": st.get("status"), "title": st.get("title")})
                    elif etype == "session.next.tool.called":
                        yield AgentEvent("tool_activity", {"tool": props.get("tool"), "status": "running", "call_id": props.get("callID")})
                    elif etype in ("session.next.tool.success", "session.next.tool.failed"):
                        yield AgentEvent("tool_activity", {"tool": props.get("tool"), "status": etype.rsplit(".", 1)[-1], "call_id": props.get("callID")})
                    elif etype in ("permission.v2.asked", "permission.asked"):
                        yield AgentEvent("permission_request", {
                            "request_id": props.get("id"),
                            "relay_supported": True,
                            "description": f"{props.get('action') or props.get('permission') or 'permission'}: "
                                           + ", ".join(props.get("resources") or props.get("patterns") or []),
                            "options": ["once", "always", "reject"],
                            "raw": props,
                        })
                    elif etype in ("permission.v2.replied", "permission.replied"):
                        yield AgentEvent("notice", {"message": f"permission {props.get('id')} replied: {props.get('reply') or props.get('response')}"})
                    elif etype in ("session.next.step.failed", "session.error"):
                        err = props.get("error") or {}
                        msg = err.get("message") or (err.get("data") or {}).get("message") or json.dumps(err)[:500]
                        code = "PROVIDER_AUTH_REQUIRED" if err.get("name") == "ProviderAuthError" else classify_error(str(msg))
                        yield AgentEvent("failed", {"code": code, "message": str(msg)[:4000]})
                        return
                    elif etype == "session.idle" or (etype == "session.status" and (props.get("status") or {}).get("type") == "idle"):
                        full = "".join(texts[p] for p in order)
                        if not full:
                            # Look up the final assistant message text.
                            full = await a._last_assistant_text(self.native_id)
                        yield AgentEvent("completed", {"text": full})
                        return
        except httpx.HTTPError as exc:
            yield AgentEvent("failed", {"code": "PROVIDER_UNAVAILABLE", "message": f"OpenCode server unreachable: {exc}"})
        except ProviderError as exc:
            yield AgentEvent("failed", {"code": exc.code, "message": exc.message})
        finally:
            self._done.set()

    async def cancel(self) -> None:
        self._cancelled = True
        if self.native_id:
            try:
                await self.adapter.client().post(self.adapter.api(f"/session/{self.native_id}/interrupt"), timeout=10)
            except httpx.HTTPError:
                pass

    async def respond_permission(self, request_id: str, decision: str) -> None:
        if decision not in ("once", "always", "reject"):
            raise ProviderError("INVALID_DECISION", "decision must be one of once, always, reject")
        r = await self.adapter.client().post(
            self.adapter.api(f"/session/{self.native_id}/permission/{request_id}/reply"), json={"reply": decision}, timeout=20
        )
        if r.status_code == 404:
            raise ProviderError("PERMISSION_STALE", "OpenCode no longer has that permission request")
        if r.status_code >= 400:
            raise ProviderError("PROVIDER_FAILED", f"permission reply rejected: HTTP {r.status_code} {r.text[:300]}")


class OpenCodeServerAdapter(AgentAdapter):
    name = "opencode"

    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg
        self.base = (cfg.server_url or "").rstrip("/")
        self._client: httpx.AsyncClient | None = None
        self._prefix = "/api"
        self._caps: Capabilities | None = None

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            # an `opencode serve` on this machine is reached directly, never through http_proxy (no_proxy often
            # lacks localhost); a remote one follows the proxy settings as usual
            host = (httpx.URL(self.base).host or "").lower() if self.base else ""
            local = host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")
            self._client = httpx.AsyncClient(base_url=self.base, timeout=30, trust_env=not local)
        return self._client

    def api(self, path: str) -> str:
        return f"{self._prefix}{path}"

    async def capabilities(self) -> Capabilities:
        if self._caps is not None:
            return self._caps
        caps = Capabilities(provider="opencode", available=False, mode="server", executable=self.base,
                            can_list_sessions=True, can_resume=True, can_stream_deltas=True, can_cancel=True,
                            can_relay_permissions=True, uses_local_service=True, eager_session_ids=True, can_select_model=True)
        if not self.base:
            caps.error = "agents.opencode.server_url is not configured"
            self._caps = caps
            return caps
        try:
            r = await self.client().get("/api/health", timeout=5)
            if r.status_code == 404:
                r = await self.client().get("/health", timeout=5)
                if r.status_code == 200:
                    self._prefix = ""
            if r.status_code == 200:
                caps.available = True
                try:
                    caps.version = (r.json().get("data") or r.json()).get("version")
                except Exception:
                    caps.version = None
            else:
                caps.error = f"OpenCode server at {self.base} returned HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            caps.error = f"OpenCode server at {self.base} is unreachable: {exc.__class__.__name__}"
        caps.notes.append("Shared live-session concurrency with a TUI attached to the same server is not verified; the app checks /session/active before each turn.")
        self._caps = caps
        return caps

    def _unwrap(self, r: httpx.Response) -> Any:
        data = r.json()
        if isinstance(data, dict) and "data" in data and len(data) <= 2:
            return data["data"]
        return data

    async def list_sessions(self, workspace: Path) -> list[NativeSession]:
        try:
            r = await self.client().get(self.api("/session"), params={"directory": str(workspace)})
        except httpx.HTTPError as exc:
            raise ProviderError("PROVIDER_UNAVAILABLE", f"OpenCode server unreachable: {exc.__class__.__name__}")
        if r.status_code >= 400:
            raise ProviderError("PROVIDER_FAILED", f"session list failed: HTTP {r.status_code}")
        data = self._unwrap(r)
        out: list[NativeSession] = []
        for item in data or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            directory = item.get("directory") or (item.get("location") or {}).get("directory")
            out.append(NativeSession(native_id=item["id"], title=item.get("title"), directory=directory,
                                     updated_at=_ms_to_iso((item.get("time") or {}).get("updated"))))
        return out

    async def _active_sessions(self) -> set[str] | None:
        try:
            r = await self.client().get(self.api("/session/active"), timeout=10)
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            return None
        data = self._unwrap(r)
        if isinstance(data, dict):
            return set(data.keys())
        if isinstance(data, list):
            return {x.get("id") for x in data if isinstance(x, dict)}
        return None

    async def _last_assistant_text(self, native_id: str) -> str:
        try:
            r = await self.client().get(self.api(f"/session/{native_id}/message"), timeout=20)
        except httpx.HTTPError:
            return ""
        if r.status_code != 200:
            return ""
        data = self._unwrap(r)
        if not isinstance(data, list):
            return ""
        for msg in data:
            info = msg.get("info") or msg
            if info.get("type") == "assistant" or (info.get("role") == "assistant"):
                parts = msg.get("parts") or msg.get("content") or []
                text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text")
                if text:
                    return text
        return ""

    async def create_session(self, workspace: Path, title: str | None = None) -> str | None:
        body: dict[str, Any] = {}
        if title:
            body["title"] = title[:120]
        try:
            r = await self.client().post(self.api("/session"), params={"directory": str(workspace)}, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError("PROVIDER_UNAVAILABLE", f"OpenCode server unreachable: {exc.__class__.__name__}")
        if r.status_code >= 400:
            raise ProviderError(classify_error(r.text), f"session create failed: HTTP {r.status_code} {r.text[:300]}")
        data = self._unwrap(r)
        sid = data.get("id") if isinstance(data, dict) else None
        if not sid:
            raise ProviderError("PROVIDER_FAILED", "OpenCode server did not return a session id")
        return sid

    async def session_exists(self, workspace: Path, native_id: str) -> bool | None:
        try:
            r = await self.client().get(self.api(f"/session/{native_id}"), timeout=10)
        except httpx.HTTPError:
            return None
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        return None

    async def resume_turn(self, ctx: TurnContext) -> TurnHandle:
        return OpenCodeServerTurn(self, ctx)

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            r = await self.client().get(self.api("/provider"), timeout=20)
        except httpx.HTTPError:
            return []
        if r.status_code != 200:
            return []
        data = self._unwrap(r)
        providers = data.get("all") if isinstance(data, dict) and "all" in data else data
        if isinstance(providers, dict):
            providers = list(providers.values())
        out: list[dict[str, Any]] = []
        for p in providers or []:
            if not isinstance(p, dict):
                continue
            pid = p.get("id")
            models = p.get("models") or {}
            items = models.values() if isinstance(models, dict) else models
            out.extend(dict({"id": f"{pid}/{m['id']}", "label": f"{pid}/{m.get('name') or m['id']}"}, **_model_variants(m))
                       for m in items if isinstance(m, dict) and m.get("id") and pid)
        if not out:  # v2: /provider has no models; /model lists them with their reasoning levels
            try:
                r = await self.client().get(self.api("/model"), timeout=20)
            except httpx.HTTPError:
                return out
            items = self._unwrap(r) if r.status_code == 200 else []
            out = [dict({"id": f"{m['providerID']}/{m['id']}", "label": f"{m['providerID']}/{m.get('name') or m['id']}"}, **_model_variants(m))
                   for m in items if isinstance(items, list) and isinstance(m, dict) and m.get("id") and m.get("providerID")]
        return out

    def variants(self) -> list[str]:
        return list(OPENCODE_VARIANTS)

    async def default_model(self, workspace: Path | None = None) -> dict[str, str | None]:
        none: dict[str, str | None] = {"model": None, "variant": None}
        try:
            r = await self.client().get(self.api("/config"), params={"directory": str(workspace)} if workspace else None, timeout=20)
        except httpx.HTTPError:
            return none
        if r.status_code != 200:
            return none
        try:
            return _default_from_config(self._unwrap(r), self.cfg.profile)
        except ValueError:
            return none
