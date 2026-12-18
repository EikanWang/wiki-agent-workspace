"""Agent adapter contract (DESIGN §8).

An adapter exposes capabilities(), list_sessions(), create_session(), resume_turn() and
cancel(). A turn yields typed streaming events: started, delta, tool_activity,
permission_request, completed, failed, cancelled.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

log = logging.getLogger(__name__)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

class ProviderError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class Capabilities:
    provider: str
    available: bool
    version: str | None = None
    executable: str | None = None
    mode: str = "cli"
    can_list_sessions: bool = False
    can_resume: bool = False
    can_stream_deltas: bool = False
    can_cancel: bool = False
    can_relay_permissions: bool = False
    can_select_model: bool = False
    uses_local_service: bool = False
    eager_session_ids: bool = False      # native id known at create_session()
    preview_isolation: str = "copy"       # copy | unavailable
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "available": self.available,
            "version": self.version,
            "executable": self.executable,
            "mode": self.mode,
            "can_list_sessions": self.can_list_sessions,
            "can_resume": self.can_resume,
            "can_stream_deltas": self.can_stream_deltas,
            "can_cancel": self.can_cancel,
            "can_relay_permissions": self.can_relay_permissions,
            "can_select_model": self.can_select_model,
            "uses_local_service": self.uses_local_service,
            "eager_session_ids": self.eager_session_ids,
            "preview_isolation": self.preview_isolation,
            "error": self.error,
            "notes": list(self.notes),
        }


@dataclass
class NativeSession:
    native_id: str
    title: str | None
    directory: str | None
    updated_at: str | None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"native_id": self.native_id, "title": self.title, "directory": self.directory,
                "updated_at": self.updated_at, **self.extra}


@dataclass
class AgentEvent:
    type: str  # started|delta|tool_activity|turn_model|permission_request|completed|failed|cancelled|notice
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnContext:
    """Everything the adapter needs for one app-driven turn."""

    prompt: str
    workspace: Path
    native_session_id: str | None
    title: str | None = None
    cwd: Path | None = None  # overrides workspace cwd (preview copies)
    sandbox: str | None = None
    model: str | None = None     # provider model id; None = provider default
    variant: str | None = None   # reasoning effort / variant; None = default
    attachments: list[Path] = field(default_factory=list)  # images attached to the prompt (e.g. the image discussed)
    # run the provider's CLI on an SSH host (PR Development on a remote host): development.targets.RemoteExec
    remote: Any = None
    # skill folders of the connected folders / projects (OpenCode loads them via its config for the turn)
    skill_roots: list[Path] = field(default_factory=list)
    # SKILL.md files not chosen for the chat that the CLI may find by itself: OpenCode denies them, Codex disables them
    skill_deny: list[str] = field(default_factory=list)
    # turn off what the CLI loads by itself (app.instructions): "instructions" its AGENTS.md files, "full" its skills too
    isolate: str | None = None
    # folders put first on the agent's PATH (a machine chat's helpers); local turns
    path: list[Path] = field(default_factory=list)
    # the turn needs the network and these folders writable (a machine chat's ssh; the run folder of an agent system
    # that works in another folder): Codex's workspace-write sandbox gets them for the turn
    network: bool = False
    writable: list[Path] = field(default_factory=list)
    # the turn may search the web (a person's summary in AI Radar): Codex's live web search and the network
    web_search: bool = False


class TurnHandle(ABC):
    """A running turn. events() yields AgentEvent until a terminal event is produced."""

    @abstractmethod
    def events(self) -> AsyncIterator[AgentEvent]: ...

    @abstractmethod
    async def cancel(self) -> None: ...

    async def respond_permission(self, request_id: str, decision: str) -> None:
        raise ProviderError("PERMISSION_RELAY_UNSUPPORTED", "this provider mode cannot relay permission decisions")


class AgentAdapter(ABC):
    name: str

    @abstractmethod
    async def capabilities(self) -> Capabilities: ...

    @abstractmethod
    async def list_sessions(self, workspace: Path) -> list[NativeSession]: ...

    @abstractmethod
    async def create_session(self, workspace: Path, title: str | None = None) -> str | None:
        """Return the native session id, or None when the provider allocates it on first turn."""

    @abstractmethod
    async def resume_turn(self, ctx: TurnContext) -> TurnHandle: ...

    async def list_models(self) -> list[dict[str, Any]]:
        """Models selectable for app-driven turns: [{id, label, default?}]. Empty when the provider cannot list."""
        return []

    def variants(self) -> list[str]:
        """Reasoning-effort / variant names the provider accepts (empty when unsupported)."""
        return []

    async def default_model(self, workspace: Path | None = None) -> dict[str, str | None]:
        """The model (and variant) the provider uses when the app passes none — read from the provider's own
        configuration. `{"model": id | None, "variant": name | None}`; None values when it cannot be determined."""
        return {"model": None, "variant": None}

    async def session_exists(self, workspace: Path, native_id: str) -> bool | None:
        """True/False when determinable, None when the provider cannot tell."""
        try:
            sessions = await self.list_sessions(workspace)
        except ProviderError:
            return None
        return any(s.native_id == native_id for s in sessions)


# ---------------------------------------------------------------------- subprocess helper


def resolve_executable(configured: str | None, default_name: str) -> str | None:
    cand = configured or default_name
    if os.path.sep in cand:
        return cand if os.access(cand, os.X_OK) else None
    return shutil.which(cand)


# ---------------------------------------------------------------------- agent environment script

# Several API keys, two ways ([agents] in the configuration):
# * key files (`key_files` + `key_switch_command`): each key is a file; switching runs the command with the next file
#   on stdin (e.g. bedrock-token-refresh: it checks the key, writes the token file the agent's background service
#   reads and reloads the service). `env_script` stays one script. A refused key counts as failed.
# * env scripts (`env_script` as a list): each key is a script sourced for the agent processes; switching sources the
#   next one (CLIs that take the key from their own environment).
# `_env_script` is the script in use (the agents monitor sources it for the TUI too).
_env_scripts: list[str] = []
_env_script: str | None = None
_env_cache: tuple[tuple[str, float, int] | None, float, dict[str, str]] = (None, 0.0, {})
# the script may read its values from other files (e.g. `export TOKEN="$(cat ~/.config/token)"`), whose changes its
# own mtime does not show: it is sourced again once its variables are this old
ENV_SCRIPT_TTL = 5.0
_key_files: list[str] = []      # the pool: the configured files, then those the user added in the app
_config_key_files: list[str] = []
_added_key_files: list[str] = []
KEY_FILE_MAX_BYTES = 16384
_switch_command: list[str] = []
_key_target: str | None = None   # the file the command writes: which key is in use is read from it
_key_models: list[str] = []      # model id prefixes the keys are for (empty: every turn)
_active_file: str | None = None  # the key file last switched to (when there is no target to read)
_switch_lock: asyncio.Lock | None = None
KEY_SWITCH_TIMEOUT = 180.0
EXTERNAL_KEY = "<external>"      # the target holds a key that is none of the key files
# a key that could not run an agent is skipped for this long ([agents] key_retry_minutes)
KEY_RETRY_AFTER = 1800.0
_key_failed: dict[str, tuple[float, str]] = {}  # key -> (time.monotonic() it failed, why)
_file_result: dict[str, str] = {}  # last observed result, independent of the retry timer
_auto_switch = True
_manual_key: str | None = None  # the key the user chose in the app (use_key), preferred while it works
# provider errors that say the key itself cannot run agents (auth, quota, billing, throttling); with
# PROVIDER_AUTH_REQUIRED. Bedrock's wording among them ("not authorized to perform", "explicit deny", quota).
_KEY_FAILURE = re.compile(
    r"\b(401|402|403|429)\b|unauthori[sz]ed|not authorized to perform|explicit deny|access ?denied|forbidden"
    r"|quota|payment required|insufficient_quota|credit balance|billing|too many requests|rate.?limit|throttl"
    r"|expired ?token|token (has )?expired|security token|invalid.?api.?key|incorrect api key|invalid_x?_?api_key",
    re.I)
_SECRETISH = re.compile(r"[A-Za-z0-9+/=_.-]{32,}")


def auto_switch() -> bool:
    return _auto_switch


def set_auto_switch(on: bool) -> None:
    global _auto_switch
    _auto_switch = on


def configure_env_script(path: str | list[str] | None, retry_minutes: float | None = None) -> None:
    """[agents] env_script: a shell script sourced for every agent process (e.g. one that exports API tokens), or a
    list of them: the first usable one is sourced, the next one when its key cannot run agents (`switch_key`)."""
    global _env_scripts, _env_script, _env_cache, _key_failed, _manual_key, KEY_RETRY_AFTER
    paths = [path] if isinstance(path, str) else list(path or [])
    _env_scripts = [str(Path(p).expanduser()) for p in paths if p]
    _env_script = _env_scripts[0] if _env_scripts else None
    _key_failed = {}
    _manual_key = None
    if retry_minutes is not None:
        KEY_RETRY_AFTER = max(0.0, float(retry_minutes)) * 60
    _env_cache = (None, 0.0, {})


def configure_key_files(files: list[str] | None, command: str | None, target: str | None = None,
                        models: list[str] | None = None) -> None:
    """[agents] key_files / key_switch_command / key_target / key_models (see the comment above)."""
    global _key_files, _config_key_files, _added_key_files, _switch_command, _key_target, _key_models, _active_file
    global _key_failed, _manual_key, _switch_lock
    _file_result.clear()
    set_auto_switch(True)
    _config_key_files = list(dict.fromkeys(str(Path(p).expanduser()) for p in (files or []) if p))
    _added_key_files = []
    _key_files = list(_config_key_files)
    _switch_command = [str(Path(a).expanduser()) if a.startswith("~") else a for a in shlex.split(command or "")]
    _key_target = str(Path(target).expanduser()) if target else None
    _key_models = [m for m in (models or []) if m]
    _key_failed = {}
    _manual_key = None
    _switch_lock = None
    _active_file = _key_files[0] if _key_files else None


def set_added_key_files(files: list[str], removed: list[str] | None = None) -> None:
    """Apply saved pool edits, keeping configured files in configuration order."""
    global _key_files, _added_key_files, _active_file, _manual_key
    _added_key_files = [f for f in dict.fromkeys(str(Path(p).expanduser()) for p in files if isinstance(p, str) and p)
                        if f not in _config_key_files]
    _key_files = [f for f in _config_key_files if f not in (removed or [])] + _added_key_files
    for k in _file_result.keys() - set(_key_files):
        del _file_result[k]
    for k in [k for k in _key_failed if k not in _key_files and k != EXTERNAL_KEY]:
        del _key_failed[k]
    if _manual_key not in _key_files:
        _manual_key = None
    if _active_file not in _key_files:
        # Adding a spare (even the first one) does not run the switch command.
        _active_file = EXTERNAL_KEY if _key_files else None


def key_pool_edits(files: list[str]) -> dict[str, list[str]]:
    return {"added": [f for f in files if f not in _config_key_files],
            "removed": [f for f in _config_key_files if f not in files]}


def key_switch_in_progress() -> bool:
    return _switch_lock is not None and _switch_lock.locked()


def key_status_files() -> list[str]:
    """The pool of key files, in order (their index + 1 is the key's number)."""
    return list(_key_files)


def check_key_file(path: str) -> tuple[str | None, str | None]:
    """A file the user wants in the pool: (its absolute path, None) or (None, why it cannot be a key file)."""
    p = Path(path.strip()).expanduser()
    if not p.is_absolute():
        return None, "give the key file's full path (e.g. ~/.config/bedrock-keys/key2.token)"
    if not p.is_file():
        return None, f"{p} is not a file"
    try:
        size = p.stat().st_size
    except OSError as exc:
        return None, f"cannot read {p.name}: {exc.strerror}"
    if size == 0:
        return None, f"{p.name} is empty"
    if size > KEY_FILE_MAX_BYTES:
        return None, f"{p.name} is too large to be an API key"
    return str(p), None


def key_file_candidates() -> list[str]:
    """Files next to the pool's key files (their folders) that are not in the pool yet — offered when adding one."""
    dirs = list(dict.fromkeys(str(Path(f).parent) for f in _config_key_files + _added_key_files))
    out: list[str] = []
    for d in dirs:
        try:
            entries = sorted(Path(d).iterdir())
        except OSError:
            continue
        for e in entries:
            s = str(e)
            if (not e.name.startswith(".") and s not in _key_files and s != _key_target and s not in out
                    and check_key_file(s)[0]):
                out.append(s)
    return out[:50]


def key_mode() -> str | None:
    """"files", "scripts", or None (one key: nothing to switch)."""
    if _key_files or _switch_command:
        return "files"
    return "scripts" if len(_env_scripts) > 1 else None


def _keys() -> list[str]:
    return _key_files if key_mode() == "files" else _env_scripts


def _expire_failures() -> None:
    """A failed key is tried again KEY_RETRY_AFTER after its failure: forget the failures that old."""
    now = time.monotonic()
    for k in [k for k, (at, _) in _key_failed.items() if now - at >= KEY_RETRY_AFTER]:
        del _key_failed[k]


def _preferred() -> str | None:
    """The key to use next: the user's choice, else the first one whose key has not failed within KEY_RETRY_AFTER;
    when every one has, the one that failed longest ago (they are tried in turn)."""
    keys = _keys()
    _expire_failures()
    if not _auto_switch:
        return _env_script
    ok = [k for k in keys if k not in _key_failed]
    if _manual_key in ok:
        ok.insert(0, _manual_key)
    return ok[0] if ok else (min(keys, key=lambda k: _key_failed[k][0]) if keys else None)


def _file_in_target() -> str | None:
    """The key file whose content the target holds now; EXTERNAL_KEY for another key (e.g. one refreshed by hand)."""
    try:
        cur = Path(_key_target).read_bytes().strip() if _key_target else b""
    except OSError:
        cur = b""
    if not cur:
        return None
    for f in _key_files:
        try:
            if Path(f).read_bytes().strip() == cur:
                return f
        except OSError:
            continue
    return EXTERNAL_KEY


def _pick_env_script() -> str | None:
    global _env_script
    _env_script = (_env_scripts[0] if _env_scripts else None) if key_mode() != "scripts" else _preferred()
    return _env_script


def active_key() -> str | None:
    """The key agents run with now: a key file (or EXTERNAL_KEY), an env script, or None when there is no pool."""
    mode = key_mode()
    if mode == "files":
        return (_file_in_target() if _key_target else None) or _active_file
    if mode == "scripts":
        return _pick_env_script()
    return None


def active_env_script() -> str | None:
    return _pick_env_script()


def key_label(key: str | None) -> str:
    """How a key is named to the user: its place in the list and its file name (never its value)."""
    if not key:
        return "no key"
    if key == EXTERNAL_KEY:
        if not _key_target:
            return "current key (no pool file selected)"
        return f"the key in {Path(_key_target or '').name} (not one of the key files)"
    keys = _keys()
    n = keys.index(key) + 1 if key in keys else 0
    return f"API key {n} ({Path(key).name})" if len(keys) > 1 else f"the API key ({Path(key).name})"


def key_applies(model: str | None) -> bool:
    """The keys are for this turn's model ([agents] key_models prefixes; unknown model: yes)."""
    return not _key_models or not model or any(model.startswith(p) for p in _key_models)


def is_key_failure(code: str | None, message: str | None) -> bool:
    """The provider rejected the key itself (it cannot run any agent), not the request."""
    return code == "PROVIDER_AUTH_REQUIRED" or bool(_KEY_FAILURE.search(message or ""))


def _clean(reason: str, secret: bytes = b"") -> str:
    """An error to show and keep: no colours, never a key (its value, or anything that looks like one)."""
    t = _ANSI_RE.sub("", reason)
    if secret.strip():
        t = t.replace(secret.strip().decode("utf-8", "replace"), "<key>")
    return _SECRETISH.sub("<redacted>", t).strip()[:300]


async def _run_switch(key_file: str) -> tuple[bool, str]:
    """Run key_switch_command with the key file on stdin. Its output is not kept (it may show part of the key); the
    last lines of its error output say why it refused."""
    if not _switch_command:
        return False, "no [agents] key_switch_command is configured"
    try:
        data = Path(key_file).read_bytes()
    except OSError as exc:
        return False, f"cannot read {Path(key_file).name}: {exc.strerror}"
    if not data.strip():
        return False, f"{Path(key_file).name} is empty"
    try:
        proc = await asyncio.create_subprocess_exec(*_switch_command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                                    stderr=subprocess.PIPE, env=agent_env(None), start_new_session=True)
    except OSError as exc:
        return False, f"cannot run {_switch_command[0]}: {exc.strerror}"
    try:
        _, err = await asyncio.wait_for(proc.communicate(data), timeout=KEY_SWITCH_TIMEOUT)
    except TimeoutError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.wait()
        return False, f"{Path(_switch_command[0]).name} timed out after {KEY_SWITCH_TIMEOUT:g}s"
    tail = "\n".join(err.decode("utf-8", "replace").strip().splitlines()[-3:])
    if proc.returncode != 0:
        return False, _clean(tail, data) or f"{Path(_switch_command[0]).name} exited with status {proc.returncode}"
    return True, ""


async def _activate(key_file: str) -> tuple[bool, str]:
    global _active_file
    ok, why = await _run_switch(key_file)
    if ok:
        _active_file = key_file
        _file_result[key_file] = "accepted"
        _key_failed.pop(key_file, None)
        log.warning("agent API key switched to %s", key_label(key_file))
    else:
        _file_result[key_file] = "failed"
        _key_failed[key_file] = (time.monotonic(), f"refused by {Path(_switch_command[0]).name if _switch_command else 'the switch'}: {why}")
        log.warning("switching the agent API key to %s failed: %s", key_label(key_file), why)
    return ok, why


def _lock() -> asyncio.Lock:
    global _switch_lock
    if _switch_lock is None:
        _switch_lock = asyncio.Lock()
    return _switch_lock


async def switch_key(used: str | None, reason: str) -> tuple[str, str] | None:
    """The key `used` (the one a failed agent turn ran with) cannot run agents: skip it for KEY_RETRY_AFTER and use
    the next one. Returns (old label, new label) when another key is in use now, else None (one key, or every other
    one failed recently or was refused). Decided by the server from the provider's error — not by the agent."""
    mode = key_mode()
    if used is None or mode is None:
        return None
    if mode == "scripts":
        if used not in _env_scripts:
            return None
        _key_failed[used] = (time.monotonic(), _clean(reason))
        if not _auto_switch:
            return None
        new = _pick_env_script()
        if new is None or new == used or new in _key_failed:
            log.warning("agent key %s failed and no other key is usable now", key_label(used))
            return None
        log.warning("agent key %s failed; switched to %s", key_label(used), key_label(new))
        return key_label(used), key_label(new)
    async with _lock():  # turns failing together switch once
        _expire_failures()
        cur = active_key()
        if used in _key_files:
            _file_result[used] = "failed"
            _key_failed[used] = (time.monotonic(), _clean(reason))
        if not _auto_switch:
            return None
        if cur != used and cur is not None and cur not in _key_failed:
            return key_label(used), key_label(cur)  # another turn switched already
        while _auto_switch:
            cand = [f for f in _key_files if f not in _key_failed and f != used]
            if _manual_key in cand:
                cand.insert(0, _manual_key)
            if not cand:
                log.warning("agent key %s failed and no other key is usable now", key_label(used))
                return None
            if (await _activate(cand[0]))[0]:
                # The command may have completed after the user disabled failover. Keep its
                # activation result, but don't authorize another attempt at the failed turn.
                if not _auto_switch:
                    return None
                return key_label(used), key_label(cand[0])


async def reset_keys() -> str | None:
    """Forget every failure and the user's choice: back to the first key. Returns why switching to it failed."""
    global _manual_key, _env_script
    _key_failed.clear()
    _file_result.clear()
    _manual_key = None
    if key_mode() == "scripts":
        _env_script = _env_scripts[0]
    if key_mode() == "files" and _key_files and active_key() != _key_files[0]:
        async with _lock():
            ok, why = await _activate(_key_files[0])
            return None if ok else why
    _pick_env_script()
    return None


async def use_key(index: int) -> str | None:
    """The user chose key `index` (1-based) in the app: it is used (and its failure forgotten) until it fails again or
    the keys are reset. Returns why it could not be used."""
    global _manual_key, _env_script
    keys = _keys()
    if not 1 <= index <= len(keys):
        return f"there is no API key {index}"
    key = keys[index - 1]
    _key_failed.pop(key, None)
    if key_mode() == "files":
        async with _lock():
            ok, why = await _activate(key)
        if not ok:
            return why
    _manual_key = key
    if key_mode() == "scripts":
        _env_script = key
    _pick_env_script()
    return None


async def find_working_key() -> tuple[str | None, list[str]]:
    """Key files: the key in use does not work now (or the user asks) — run the switch command with the key in use,
    then with each other key of the pool in turn (those not failed recently first), until it accepts one. That one is
    in use; every refused one counts as failed. Returns (the label of the key in use now, or None when every key was
    refused; why each refused key failed)."""
    if key_mode() != "files":
        return None, ["no key files are configured"]
    errors: list[str] = []
    async with _lock():
        _expire_failures()
        cur = active_key()
        start = _key_files.index(cur) if cur in _key_files else 0
        order = _key_files[start:] + _key_files[:start]
        order = [k for k in order if k not in _key_failed] + [k for k in order if k in _key_failed]
        if cur in _key_files and cur in order:  # the key in use is checked first, failed or not
            order.remove(cur)
            order.insert(0, cur)
        for k in order:
            ok, why = await _activate(k)
            if ok:
                return key_label(k), errors
            errors.append(f"{key_label(k)}: {why}")
    return None, errors or ["the pool has no key files: add one"]


def key_status() -> dict[str, Any]:
    """The keys (file names only, never values), the one in use, and those skipped since they failed."""
    _expire_failures()
    mode = key_mode()
    keys = _keys() if mode else []
    active = active_key()
    now = time.monotonic()

    def private(k: str) -> bool:
        try:
            return not os.stat(k).st_mode & 0o077
        except OSError:
            return True

    return {
        "mode": mode,
        "auto_switch": _auto_switch,
        "active": key_label(active) if active else None,
        "retry_minutes": KEY_RETRY_AFTER / 60,
        "switch_command": Path(_switch_command[0]).name if _switch_command and mode == "files" else None,
        "target": _key_target if mode == "files" else None,
        "models": list(_key_models),
        "keys": [{"index": i + 1, "label": key_label(k), "script": k, "exists": os.path.isfile(k), "active": k == active,
                  "chosen": k == _manual_key, "failed": k in _key_failed, "added": k in _added_key_files,
                  "private": private(k) if mode == "files" else True,
                  "status": _file_result.get(k, "unknown") if mode == "files" else None,
                  "retry_in_seconds": max(0, int(KEY_RETRY_AFTER - (now - _key_failed[k][0]))) if k in _key_failed else None,
                  "error": _key_failed[k][1] if k in _key_failed else None}
                 for i, k in enumerate(keys)],
        "candidates": key_file_candidates() if mode == "files" else [],
    }


def _script_vars() -> dict[str, str]:
    """Variables the script in use sets or changes, re-read when the script file changes and at most ENV_SCRIPT_TTL
    seconds after the last read (tokens can be rotated without restarting the server, also in files the script
    reads)."""
    global _env_cache
    script = _pick_env_script()
    if not script:
        return {}
    try:
        st = os.stat(script)
    except OSError:
        return {}
    stamp = (script, st.st_mtime, st.st_size)
    if _env_cache[0] == stamp and time.monotonic() - _env_cache[1] < ENV_SCRIPT_TTL:
        return _env_cache[2]
    try:
        p = subprocess.run(["bash", "-c", 'set -a; . "$1" >/dev/null 2>&1; env -0', "_", script],
                           capture_output=True, timeout=30, check=False, env=dict(os.environ))
    except (OSError, subprocess.TimeoutExpired):
        return _env_cache[2]
    out: dict[str, str] = {}
    for item in p.stdout.split(b"\0"):
        k, sep, v = item.decode("utf-8", "replace").partition("=")
        if sep and k and k not in ("_", "SHLVL", "PWD", "OLDPWD") and os.environ.get(k) != v:
            out[k] = v
    _env_cache = (stamp, time.monotonic(), out)
    return out


def agent_env(base: dict[str, str] | None = None, cwd: str | Path | None = None) -> dict[str, str] | None:
    """The environment for an agent process: `base` (default: the server's) plus the env script's variables.
    None when there is nothing to add (inherit). With `cwd`, PWD says it too: OpenCode v2 takes its working
    folder from PWD (the server's own folder when inherited), not from the process's real one."""
    extra = _script_vars()
    if cwd is not None:
        extra = {**extra, "PWD": str(cwd)}
    if not extra:
        return base
    return {**(base if base is not None else os.environ), **extra}


async def run_capture(args: list[str], cwd: Path | None = None, timeout: float = 30, stdin: bytes | None = None,
                      env: dict[str, str] | None = None) -> tuple[int, str, str]:
    """Run a process with an argv array; never a shell string."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=agent_env(env, cwd),
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:  # it ended just now
            pass
        await proc.wait()
        raise ProviderError("PROVIDER_UNAVAILABLE", f"{args[0]} timed out after {timeout}s") from None
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


class SubprocessTurn(TurnHandle):
    """Common machinery for JSONL-emitting CLI turns."""

    def __init__(self, args: list[str], cwd: Path, stdin_data: bytes | None = None, env: dict[str, str] | None = None,
                 remote: Any = None, provider: str | None = None):
        if remote is not None:  # the same command line, run on the SSH host in remote.cwd (stdin/stdout go through ssh)
            args = remote.wrap(args, provider)
            cwd = Path.home()
        self.args = args
        self.cwd = cwd
        self.stdin_data = stdin_data
        self.env = env
        self.proc: asyncio.subprocess.Process | None = None
        self._cancelled = False
        self.stderr_tail: list[str] = []
        self._stderr_task: asyncio.Task | None = None

    def prepend_path(self, dirs: list[Path]) -> None:
        """Put `dirs` first on the process's PATH."""
        env = dict(self.env if self.env is not None else os.environ)
        env["PATH"] = os.pathsep.join([*(str(d) for d in dirs), env.get("PATH", "")])
        self.env = env

    async def start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.args,
            cwd=str(self.cwd),
            stdin=subprocess.PIPE if self.stdin_data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=agent_env(self.env, self.cwd),
            start_new_session=True,
        )
        if self._cancelled:  # cancel() ran while the process was being created (it found none): stop it now
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self._stderr_task = asyncio.get_running_loop().create_task(self._drain_stderr())
            await self._terminate()
            return
        if self.stdin_data is not None:
            assert self.proc.stdin is not None
            try:
                self.proc.stdin.write(self.stdin_data)
                await self.proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.proc.stdin.close()
        self._stderr_task = asyncio.get_running_loop().create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                self.stderr_tail.append(text[:2000])
                if len(self.stderr_tail) > 50:
                    self.stderr_tail.pop(0)

    async def lines(self) -> AsyncIterator[str]:
        assert self.proc and self.proc.stdout
        while True:
            try:
                raw = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                # extremely long line; skip
                continue
            if not raw:
                break
            yield raw.decode("utf-8", "replace").rstrip("\n")

    async def wait(self) -> int:
        """Wait for exit, finish draining stderr and release the transport (no GC-time cleanup)."""
        assert self.proc
        rc = await self.proc.wait()
        if self._stderr_task is not None:
            try:
                await asyncio.wait_for(self._stderr_task, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                self._stderr_task.cancel()
        self._close_transport()
        return rc

    def _close_transport(self) -> None:
        transport = getattr(self.proc, "_transport", None)
        if transport is not None:
            try:
                transport.close()
            except Exception:  # pragma: no cover - best effort
                pass

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    async def cancel(self) -> None:
        self._cancelled = True
        await self._terminate()

    async def _terminate(self) -> None:
        if not self.proc or self.proc.returncode is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(self.proc.wait(), timeout=5)
        except TimeoutError:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                return
            await self.proc.wait()

    def stderr_text(self) -> str:
        return "\n".join(self.stderr_tail[-12:])


def classify_error(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("401", "unauthorized", "not logged in", "login", "api key", "invalid_api_key",
                            "authentication", "credentials", "please run `codex login`", "please sign in")):
        return "PROVIDER_AUTH_REQUIRED"
    if any(k in t for k in ("busy", "locked", "already running", "in use")):
        return "SESSION_BUSY"
    if any(k in t for k in ("session not found", "no such session", "could not find session", "unknown session",
                            "thread not found", "no rollout", "not found: ses")):
        return "SESSION_NOT_FOUND"
    return "PROVIDER_FAILED"
