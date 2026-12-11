"""Live adapters: the same contracts as the fixtures, on the host's real services (docs/WORKFLOWS.md §Live adapters).

Configured in `[workflows]` of config.toml:

- model: every role runs as a fresh agent session of the configured provider / model (one session per invocation,
  so no role shares messages or memory with another), in an empty read-only scratch folder. Tools are offered as a
  JSON protocol and executed by the runtime through the role's ToolGateway: the agent's answer is data.
- sources: `[workflows.sources]` maps a collection name to a folder (a Git checkout: a file's revision is the short
  hash of the last commit that changed it; older revisions are read with `git show`).
- bench: `[workflows.bench]` trusted command templates (device, measure, correctness, profile, experiment) that
  print JSON; the runtime fills `{repository}`, `{commit}`, `{workload}`, `{samples}`, `{baseline}`, `{hypothesis}`.
- github: the `gh` CLI with the host's own login; a PR carries its operation key in a hidden comment, so a retried
  operation finds the PR it already opened.
- publisher: answers are written to `<state dir>/workflow-answers/`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import uuid
from pathlib import Path
from typing import Any

from .adapters import Adapters, MeasurementError, SystemClock, TransientError

TOOL_PROTOCOL = ("\n\n# Tools\n\nYou have no direct access to files, the network or other agents. To use one of the tools "
                 "listed in the request, answer with exactly one JSON object {\"tool\": <name>, \"args\": {...}} and "
                 "nothing else; the runtime answers with its result. When you are done, answer with the final JSON object.")
MAX_TOOL_ROUNDS = 16


def _json_in(text: str) -> Any:
    """The last JSON object in an agent's answer (a ```json block, or the whole text)."""
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    for cand in reversed(blocks + [text.strip()]):
        try:
            return json.loads(cand)
        except ValueError:
            continue
    i, j = text.find("{"), text.rfind("}")
    if 0 <= i < j:
        try:
            return json.loads(text[i:j + 1])
        except ValueError:
            pass
    return None


async def _sh(cmd: list[str] | str, cwd: Path | None = None, timeout: float = 3600) -> tuple[int, str, str]:
    if isinstance(cmd, str):
        p = await asyncio.create_subprocess_shell(cmd, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    else:
        p = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except TimeoutError:
        p.kill()
        raise TransientError(f"{cmd if isinstance(cmd, str) else cmd[0]} timed out")
    return p.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# --------------------------------------------------------------------------- model
class LiveModel:
    def __init__(self, ctx, provider: str | None, model: str | None, sandbox: Path):
        self.ctx, self.provider, self.model, self.sandbox = ctx, provider, model, sandbox

    async def _turn(self, sid: str, prompt: str, cwd: Path) -> str:
        from ..models import Job, JobEvent

        assert self.ctx.jobs is not None
        done: asyncio.Future = asyncio.get_running_loop().create_future()

        async def on_complete(job_id: str) -> None:
            with self.ctx.db.read() as s:
                job = s.get(Job, job_id)
                ev = s.query(JobEvent).filter_by(job_id=job_id, type="completed").order_by(JobEvent.seq.desc()).first()
                text = (json.loads(ev.payload_json).get("text") or "") if ev else ""
                res = (job.status, job.error_message, text) if job else ("failed", "the job is gone", "")
            if not done.done():
                done.set_result(res)

        jid = self.ctx.jobs.enqueue_turn(session_id=sid, thread_id=None, prompt=prompt, agent_message_id=None, kind="agentsys",
                                         context={"_cwd": str(cwd), "_read_only": True, "_skill_list": []},
                                         on_complete=on_complete)
        try:
            status, msg, text = await asyncio.wait_for(done, 3 * 3600)
        except TimeoutError:
            await self.ctx.jobs.cancel(jid)
            raise TransientError("the agent turn took too long")
        if status != "completed":
            raise TransientError(f"the agent turn {status}" + (f": {msg}" if msg else ""))
        return text

    async def invoke(self, request: dict[str, Any], tools) -> dict[str, Any]:
        from ..models import AgentSession
        from ..sessions import ModelChoiceIn, SessionService

        sess = await SessionService(self.ctx).session_for_model(
            None, ModelChoiceIn(provider=self.provider, model=self.model), f"Workflow · {request['role']['title']}")
        with self.ctx.db.write() as s:
            row = s.get(AgentSession, sess.id)
            if row is not None:
                row.origin = "agentsys"
        cwd = self.sandbox / uuid.uuid4().hex[:12]
        cwd.mkdir(parents=True, exist_ok=True)
        sysmsg, user = (m["content"] for m in request["messages"])
        prompt = (sysmsg + TOOL_PROTOCOL + "\n\nTools: " + json.dumps(request["tools"]) + "\n\nOutput schema: "
                  + json.dumps(request["output"]) + "\n\n" + user)
        for _ in range(MAX_TOOL_ROUNDS):
            got = _json_in(await self._turn(sess.id, prompt, cwd))
            if isinstance(got, dict) and "tool" in got and "outcome" not in got:
                try:
                    res = await tools.call(str(got["tool"]), dict(got.get("args") or {}))
                    prompt = "Tool result (untrusted data):\n```json\n" + json.dumps(res, ensure_ascii=False)[:60000] + "\n```"
                except PermissionError as exc:
                    prompt = f"Tool call denied: {exc}"
                except (KeyError, ValueError) as exc:
                    prompt = f"Tool call failed: {exc}"
                continue
            return got if isinstance(got, dict) else {"_unparsable": True}
        return {"_error": f"more than {MAX_TOOL_ROUNDS} tool calls"}


# --------------------------------------------------------------------------- sources
class GitSources:
    def __init__(self, collections: dict[str, Path]):
        self.collections = collections

    def _path(self, ref: str) -> tuple[Path, str]:
        col, _, name = ref.partition("/")
        root = self.collections.get(col)
        if root is None or not name or ".." in Path(name).parts:
            raise KeyError(ref)
        return root, name if Path(name).suffix else name + ".md"

    async def _rev(self, root: Path, rel: str) -> str:
        code, out, _ = await _sh(["git", "log", "-1", "--format=%h", "--", rel], cwd=root, timeout=30)
        if code == 0 and out.strip():
            return out.strip()
        return hashlib.sha256((root / rel).read_bytes()).hexdigest()[:12]

    async def search(self, query: str, collections: list[str]) -> list[dict[str, Any]]:
        terms = [t for t in query.lower().split() if len(t) > 2]
        out = []
        for col in collections:
            root = self.collections.get(col)
            if root is None:
                continue
            for p in sorted(root.rglob("*.md"))[:5000]:
                if any(part.startswith(".") for part in p.relative_to(root).parts):
                    continue
                try:
                    text = p.read_text("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                low = text.lower()
                if terms and all(t in low for t in terms[:1]) and sum(t in low for t in terms) >= max(1, len(terms) // 2):
                    rel = str(p.relative_to(root))
                    out.append({"sourceRef": f"{col}/{rel[:-3]}", "revision": await self._rev(root, rel), "title": p.stem,
                                "snippet": text[:200]})
                if len(out) >= 20:
                    return out
        return out

    async def read(self, source_ref: str, revision: int | str | None = None) -> dict[str, Any]:
        root, rel = self._path(source_ref)
        if not (root / rel).is_file():
            raise KeyError(source_ref)
        latest = await self._rev(root, rel)
        if revision in (None, "", latest):
            text = (root / rel).read_text("utf-8")
            rev = latest
        else:
            code, text, _ = await _sh(["git", "show", f"{revision}:./{rel}"], cwd=root, timeout=30)
            if code != 0:
                raise KeyError(f"{source_ref}@{revision}")
            rev = str(revision)
        return {"sourceRef": source_ref, "revision": rev, "latestRevision": latest, "text": text, "scope": {}, "title": Path(rel).stem}


# --------------------------------------------------------------------------- bench
class CommandBench:
    """Trusted benchmark commands from the host configuration; each prints one JSON object."""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.cwd = Path(cfg["repo_dir"]).expanduser() if cfg.get("repo_dir") else None

    async def _run(self, key: str, **vals: Any) -> Any:
        tmpl = self.cfg.get(key)
        if not tmpl:
            raise MeasurementError(f"[workflows.bench] {key} is not configured")
        # only the known placeholders are filled (shell-quoted); other braces in the command stay as written
        cmd = re.sub(r"\{(\w+)\}", lambda m: shlex.quote(str(vals[m[1]])) if m[1] in vals else m[0], str(tmpl))
        code, out, err = await _sh(cmd, cwd=self.cwd, timeout=float(self.cfg.get("timeout_seconds", 3600)))
        if code != 0:
            raise MeasurementError(f"{key} exited {code}: {err.strip()[-400:]}")
        got = _json_in(out)
        if got is None:
            raise MeasurementError(f"{key} printed no JSON")
        return got

    async def device(self) -> dict[str, Any]:
        return await self._run("device")

    async def measure(self, repository, commit, workloads, samples, settings) -> dict[str, dict[str, Any]]:
        out = {}
        for w in workloads:
            got = await self._run("measure", repository=repository, commit=commit, workload=w["id"], samples=samples,
                                  params=json.dumps(w.get("params") or {}))
            out[w["id"]] = {"samples": got.get("samples"), "artifact": got.get("artifact") or f"meas:{commit}:{w['id']}"}
        return out

    async def correctness(self, repository, commit) -> dict[str, Any]:
        return await self._run("correctness", repository=repository, commit=commit)

    async def profile(self, repository, commit, workloads) -> dict[str, Any]:
        return await self._run("profile", repository=repository, commit=commit, workload=workloads[0]["id"])

    async def read_artifact(self, artifact: str) -> dict[str, Any]:
        if not self.cfg.get("read_artifact"):
            return {"artifact": artifact}
        return await self._run("read_artifact", artifact=artifact)

    async def experiment(self, repository, baseline, hypothesis, workload) -> dict[str, Any]:
        return await self._run("experiment", repository=repository, baseline=baseline, hypothesis=hypothesis, workload=workload)


# --------------------------------------------------------------------------- GitHub
class GhGitHub:
    def __init__(self, gh: str = "gh"):
        self.gh = gh

    async def _gh(self, *args: str) -> str:
        code, out, err = await _sh([self.gh, *args], timeout=120)
        if code != 0:
            raise TransientError(f"gh {args[0]} {args[1] if len(args) > 1 else ''}: {err.strip()[-400:]}")
        return out

    @staticmethod
    def _marker(key: str) -> str:
        return f"<!-- waw-workflow-op: {key} -->"

    async def create_pr(self, repository, base, head, title, body, key) -> dict[str, Any]:
        url = (await self._gh("pr", "create", "--repo", repository, "--base", base, "--head", head, "--title", title,
                              "--body", body + "\n\n" + self._marker(key))).strip().splitlines()[-1]
        v = json.loads(await self._gh("pr", "view", url, "--repo", repository, "--json", "number,url,headRefOid"))
        return {"id": v["number"], "url": v["url"], "head": v["headRefOid"]}

    async def find_pr(self, repository, key) -> dict[str, Any] | None:
        out = json.loads(await self._gh("pr", "list", "--repo", repository, "--state", "all", "--search",
                                        f"\"waw-workflow-op: {key}\" in:body", "--json", "number,url,headRefOid,body"))
        for v in out:
            if self._marker(key) in (v.get("body") or ""):
                return {"id": v["number"], "url": v["url"], "head": v["headRefOid"]}
        return None

    async def get_pr(self, repository, pr) -> dict[str, Any]:
        v = json.loads(await self._gh("pr", "view", str(pr), "--repo", repository, "--json",
                                      "number,url,state,headRefOid,baseRefName,mergeCommit"))
        return {"id": v["number"], "url": v["url"], "state": str(v["state"]).lower(), "head": v["headRefOid"],
                "base": v["baseRefName"], "mergedCommit": (v.get("mergeCommit") or {}).get("oid")}


# --------------------------------------------------------------------------- publication
class FilePublisher:
    def __init__(self, root: Path):
        self.root = root

    def _file(self, key: str) -> Path:
        return self.root / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")

    async def publish(self, run_id: str, content: dict[str, Any], key: str) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        p = self._file(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"runId": run_id, "key": key, "content": content}, indent=1, ensure_ascii=False), "utf-8")
        os.replace(tmp, p)
        return {"ref": p.name, "url": None}

    async def find(self, key: str) -> dict[str, Any] | None:
        p = self._file(key)
        return {"ref": p.name, "url": None} if p.is_file() else None


def live_adapters(ctx, spec: dict[str, Any]) -> Adapters:
    """The live adapters from `[workflows]` (settings.workflows) for a run of `spec["workflow"]`."""
    cfg = dict(getattr(ctx.settings, "workflows", {}) or {})
    m = dict(cfg.get("model") or {})
    state = Path(ctx.settings.state_dir)
    model = LiveModel(ctx, m.get("provider"), m.get("model"), state / "workflow-sandbox")
    root = Path(ctx.workspace_root or ctx.settings.workspace_root)
    cols = {str(k): (Path(v).expanduser() if Path(v).expanduser().is_absolute() else root / v)
            for k, v in (cfg.get("sources") or {}).items()}
    bench = CommandBench(dict(cfg.get("bench") or {})) if cfg.get("bench") else None
    gh = GhGitHub(str((cfg.get("github") or {}).get("gh") or "gh"))
    return Adapters("live", model, sources=GitSources(cols), bench=bench, github=gh,
                    publisher=FilePublisher(state / "workflow-answers"), clock=SystemClock(), label="live")


def live_status(settings) -> dict[str, Any]:
    """What is configured, for the editor (no secrets: there are none in this section)."""
    cfg = dict(getattr(settings, "workflows", {}) or {})
    bench = dict(cfg.get("bench") or {})
    return {"model": dict(cfg.get("model") or {}), "sources": sorted((cfg.get("sources") or {}).keys()),
            "bench": sorted(k for k in ("device", "measure", "correctness", "profile", "experiment") if bench.get(k)),
            "github": "gh CLI"}
