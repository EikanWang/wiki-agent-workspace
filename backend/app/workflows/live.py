"""Live adapters: the same contracts as the fixtures, on the host's real services (docs/WORKFLOWS.md §Live adapters).

Configured in `[workflows]` of config.toml:

- model: every role runs as a fresh agent session of the configured provider / model (one session per invocation,
  so no role shares messages or memory with another), in an empty read-only scratch folder. Tools are offered as a
  JSON protocol and executed by the runtime through the role's ToolGateway: the agent's answer is data.
- sources: `[workflows.sources]` maps a collection name to a folder (a Git checkout: a file's revision is the short
  hash of the last commit that changed it; older revisions are read with `git show`).
- bench: `[workflows.bench]` trusted command templates (device, measure, correctness, profile, experiment) that
  print JSON; the runtime fills `{repository}`, `{commit}`, `{workload}`, `{samples}`, `{baseline}`, `{hypothesis}`.
  reference@4 adds `job`, `profile_job` and `build_candidate`, which get the whole request as `{request}` (JSON).
- github: the `gh` CLI with the host's own login; a PR carries its operation key in a hidden comment, so a retried
  operation finds the PR it already opened. reference@4 also posts the required check as a commit status and keeps
  a write-ahead journal of its writes under `<state dir>/workflow-effects/`.
- publisher: answers are written to `<state dir>/workflow-answers/`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shlex
import uuid
from pathlib import Path
from typing import Any

from .adapters import Adapters, AmbiguousEffect, MeasurementError, SystemClock, TransientError

TOOL_PROTOCOL = ("\n\n# Tools\n\nYou have no direct access to files, the network or other agents. To use one of the tools "
                 "listed in the request, answer with exactly one JSON object {\"tool\": <name>, \"args\": {...}} and "
                 "nothing else; the runtime answers with its result. When you are done, answer with the final JSON object.")
# above the pinned gateway limit (policy maxToolCalls, 20): the gateway's tool_limit is what stops a looping agent
MAX_TOOL_ROUNDS = 32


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
        parts = Path(name).parts
        # a page inside the collection only: never an absolute path, `..`, a hidden file (.git) or a link out of it
        if root is None or not name or Path(name).is_absolute() or any(p == ".." or p.startswith(".") for p in parts):
            raise KeyError(ref)
        rel = name if Path(name).suffix else name + ".md"
        try:
            (root / rel).resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            raise KeyError(ref) from None
        return root, rel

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
                    p.resolve().relative_to(root.resolve())  # (never a link out of the collection)
                    text = p.read_text("utf-8")
                except (OSError, UnicodeDecodeError, ValueError):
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
            if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._/~^-]{0,127}", str(revision)):  # a revision, never an option
                raise KeyError(f"{source_ref}@{revision}")
            code, text, _ = await _sh(["git", "show", f"{revision}:./{rel}"], cwd=root, timeout=30)
            if code != 0:
                raise KeyError(f"{source_ref}@{revision}")
            rev = str(revision)
        return {"sourceRef": source_ref, "revision": rev, "latestRevision": latest, "text": text, "scope": front_scope(text),
                "title": Path(rel).stem}


def front_scope(text: str) -> list[str]:
    """The scope IDs a page declares in its front matter (`scope: [R1, R2]`, `scope: R1, R2`, or a `- R1` list): the
    source metadata the Source gate checks a reviewer's verified scope against. No front matter: no scope."""
    if not text.startswith("---"):
        return []
    end = text.find("\n---", 3)
    if end < 0:
        return []
    lines = text[3:end].splitlines()
    for i, line in enumerate(lines):
        key, sep, val = line.partition(":")
        if not sep or key.strip() != "scope":
            continue
        val = val.strip()
        if val:
            return [x.strip().strip("'\"") for x in val.strip("[]").split(",") if x.strip().strip("'\"")]
        out = []
        for item in lines[i + 1:]:
            if not item.strip().startswith("- "):
                break
            out.append(item.strip()[2:].strip().strip("'\""))
        return [x for x in out if x]
    return []


# --------------------------------------------------------------------------- bench
class LocalStore:
    """JSON records under the state directory, one file per key (written atomically)."""

    def __init__(self, root: Path):
        self.root = root

    def _file(self, key: str) -> Path:
        return self.root / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def put(self, key: str, value: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        p = self._file(key)
        tmp = p.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps({"key": key, **value}, ensure_ascii=False), "utf-8")
        os.replace(tmp, p)

    def get(self, key: str) -> dict[str, Any] | None:
        p = self._file(key)
        if not p.is_file():
            return None
        v = json.loads(p.read_text("utf-8"))
        return v if v.get("key") == key else None


class CommandBench:
    """Trusted benchmark commands from the host configuration; each prints one JSON object.

    reference@4 jobs (`job`, `profile_job`, `build_candidate`) get the whole request as `{request}` (shell-quoted
    JSON). Without a `job` command, a job is assembled from `measure` (per workload) and `correctness`; without a
    `profile_job` command, from `profile`. Job and profile records are kept under the state directory, so the roles'
    `perf.read_artifact` reads them back; submitted patches are kept there too."""

    def __init__(self, cfg: dict[str, Any], state: Path | None = None):
        self.cfg = cfg
        self.cwd = Path(cfg["repo_dir"]).expanduser() if cfg.get("repo_dir") else None
        self.store = LocalStore((state or Path(".")) / "workflow-bench")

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
        own = self.store.get(f"artifact:{artifact}")
        if own is not None:
            return own["data"]
        if not self.cfg.get("read_artifact"):
            return {"artifact": artifact}
        return await self._run("read_artifact", artifact=artifact)

    # ------------------------------------------------------------------ reference@4
    async def run_job(self, req: dict[str, Any]) -> dict[str, Any]:
        done = self.store.get(f"job:{req['key']}")
        if done is not None:  # the same logical job, retried: its record, not a second measurement
            return done["data"]
        if self.cfg.get("job"):
            got = await self._run("job", request=json.dumps(req, sort_keys=True))
        else:
            wl = await self.measure(req["repositoryId"], req["commit"], req["workloads"], int(req["samples"]),
                                    dict(req.get("settings") or {}))
            got = {"workloads": {k: {"samples": v["samples"]} for k, v in wl.items()}}
            if req.get("correctness"):
                c = await self.correctness(req["repositoryId"], req["commit"])
                suites = c.get("suites") or c.get("results") or []
                got["correctness"] = {"passed": c.get("passed") is True,
                                      "suites": [str(x.get("name", x)) if isinstance(x, dict) else str(x) for x in suites]}
        if not isinstance(got, dict) or not isinstance(got.get("workloads"), dict):
            raise MeasurementError("the job printed no workloads")
        mid = str(got.get("measurementId") or f"meas-{uuid.uuid4().hex[:16]}")
        rec = {"measurementId": mid, "phase": req["phase"], "commit": req["commit"], "configId": req["configId"],
               "device": req["device"], "settings": dict(req.get("settings") or {}),
               "workloads": {k: {"samples": (v or {}).get("samples")} for k, v in got["workloads"].items()},
               "correctness": got.get("correctness") if req.get("correctness") else None,
               "artifact": str(got.get("artifact") or f"measurement:{mid}")}
        self.store.put(f"artifact:{rec['artifact']}", {"data": rec})
        self.store.put(f"job:{req['key']}", {"data": rec})
        return rec

    async def profile_job(self, req: dict[str, Any]) -> dict[str, Any]:
        done = self.store.get(f"profile:{req['key']}")
        if done is not None:
            return done["data"]
        if self.cfg.get("profile_job"):
            got = await self._run("profile_job", request=json.dumps(req, sort_keys=True))
        else:
            got = await self.profile(req["repositoryId"], req["commit"], req["workloads"])
        if not isinstance(got, dict) or not isinstance(got.get("hotspots"), list):
            raise MeasurementError("the profile printed no hotspots")
        pid = str(got.get("profileId") or f"prof-{uuid.uuid4().hex[:16]}")
        rec = {"profileId": pid, "commit": req["commit"], "artifact": str(got.get("artifact") or f"profile:{pid}"),
               "source": str(got.get("source") or f"source:{req['commit']}"), "hotspots": got["hotspots"]}
        self.store.put(f"artifact:{rec['artifact']}", {"data": {**rec, "raw": got}})
        if "files" in got:  # the scoped source snapshot the analyst may read
            self.store.put(f"artifact:{rec['source']}", {"data": {"commit": req["commit"], "files": got["files"]}})
        self.store.put(f"profile:{req['key']}", {"data": rec})
        return rec

    async def build_candidate(self, req: dict[str, Any]) -> dict[str, Any]:
        done = self.store.get(f"build:{req['key']}")
        if done is not None:
            return done["data"]
        patch = await self.patch_info(req["patch"])
        if patch is None or patch.get("base") != req["base"]:
            raise MeasurementError(f"the patch {req['patch']} does not apply to {req['base']}")
        got = await self._run("build_candidate", request=json.dumps({**req, "diff": patch.get("diff", "")}, sort_keys=True))
        if not isinstance(got, dict) or not got.get("head") or not got.get("branch"):
            raise MeasurementError("build_candidate printed no {head, branch}")
        rec = {"head": str(got["head"]), "branch": str(got["branch"])}
        self.store.put(f"build:{req['key']}", {"data": rec})
        self.store.put(f"branch:{rec['head']}", {"data": rec})  # GhGitHub.open_pr opens the PR from this branch
        return rec

    async def submit_patch(self, req: dict[str, Any]) -> dict[str, Any]:
        digest = hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()[:16]
        ref = f"patch-{digest}"
        self.store.put(f"patch:{ref}", {"data": {**req, "patchRef": ref}})
        return {"patchRef": ref, "base": req["base"]}

    async def patch_info(self, ref: str) -> dict[str, Any] | None:
        got = self.store.get(f"patch:{ref}")
        return got["data"] if got else None

    async def experiment(self, repository, baseline, hypothesis, workload) -> dict[str, Any]:
        return await self._run("experiment", repository=repository, baseline=baseline, hypothesis=hypothesis, workload=workload)


# --------------------------------------------------------------------------- GitHub
class GhGitHub:
    """GitHub through the `gh` CLI and the host's own login.

    reference@4 writes are addressed by the provider account (it must be the login `gh` is authenticated as) and the
    immutable numeric repository id. Each write is first recorded in a write-ahead journal under the state directory
    and carries its intent key in a hidden marker (PR bodies, link comments, commit-status descriptions), so `find_*`
    reconciles a write whose response was lost by asking GitHub for that marker. The required check is a commit status
    (context `waw/perf-gate`): a user token cannot create check runs. Provider order (`seq`) is the GitHub timestamp in
    milliseconds, so a check posted in the same millisecond as the merge does not count as ordered before it."""

    CONTEXT = "waw/perf-gate"

    def __init__(self, gh: str = "gh", state: Path | None = None):
        self.gh = gh
        self.journal = LocalStore((state or Path(".")) / "workflow-effects")
        self.builds = LocalStore((state or Path(".")) / "workflow-bench")
        self._login: str | None = None
        self._repos: dict[str, str] = {}

    async def _api(self, *args: str) -> Any:
        return json.loads(await self._gh("api", *args) or "null")

    async def _repo(self, account: str, repository_id: str) -> str:
        if self._login is None:
            self._login = str((await self._api("user"))["login"])
        if account != self._login:
            raise PermissionError(f"gh is logged in as {self._login}, not the run's provider account {account}")
        if repository_id not in self._repos:
            if not repository_id.isdigit():
                raise KeyError(f"repository id {repository_id!r} (the numeric GitHub id)")
            self._repos[repository_id] = str((await self._api(f"repositories/{repository_id}"))["full_name"])
        return self._repos[repository_id]

    @staticmethod
    def _ms(ts: str | None) -> int | None:
        if not ts:
            return None
        import datetime as _dt
        return int(_dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)

    @staticmethod
    def _tag(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:20]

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

    # ------------------------------------------------------------------ reference@4
    async def branch_head(self, account: str, repository_id: str, branch: str) -> str:
        full = await self._repo(account, repository_id)
        return str((await self._api(f"repos/{full}/branches/{branch}"))["commit"]["sha"])

    async def _head_branch(self, full: str, req: dict[str, Any]) -> str:
        """The branch a PR is opened from: the candidate branch the bench pushed for an optimization head, or, for the
        root cause PR, a branch from the base commit carrying the analysis as one Markdown file."""
        if req["kind"] == "optimization":
            built = self.builds.get(f"branch:{req['head']}")
            if built is None:
                raise MeasurementError(f"no candidate branch is known for {req['head']} (build_candidate pushes it)")
            return str(built["data"]["branch"])
        branch = req["head"]
        try:
            await self._api(f"repos/{full}/git/refs", "-X", "POST", "-f", f"ref=refs/heads/{branch}",
                            "-f", f"sha={req['baseCommit']}")
        except TransientError as exc:
            if "already exists" not in str(exc):
                raise
        path = f"perf/{branch.rsplit('/', 1)[-1]}.md"
        content = base64.b64encode((f"# {req['title']}\n\n{req['body']}\n").encode()).decode()
        try:
            await self._api(f"repos/{full}/contents/{path}", "-X", "PUT", "-f", f"message={req['title']}",
                            "-f", f"content={content}", "-f", f"branch={branch}")
        except TransientError as exc:
            if "sha" not in str(exc):  # the file is already there: a retried write
                raise
        return branch

    async def open_pr(self, req: dict[str, Any]) -> dict[str, Any]:
        full = await self._repo(req["providerAccount"], req["repositoryId"])
        head = await self._head_branch(full, req)
        self.journal.put(f"pr:{req['key']}", {"repo": full, "state": "intended", "head": head})
        v = await self._api(f"repos/{full}/pulls", "-X", "POST", "-f", f"title={req['title']}", "-f", f"base={req['base']}",
                            "-f", f"head={head}", "-f", f"body={req['body']}\n\n{self._marker(req['key'])}")
        self.journal.put(f"pr:{req['key']}", {"repo": full, "state": "done", "head": head, "id": str(v["number"])})
        return {"id": str(v["number"]), "url": v["html_url"]}

    async def find_pr_by_key(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        full = await self._repo(account, repository_id)
        j = self.journal.get(f"pr:{key}")
        if j is None:
            return None  # never attempted
        # the PRs from the journaled head branch (the pulls list, not the search index, which lags behind writes)
        out = await self._api(f"repos/{full}/pulls", "-X", "GET", "-f", "state=all", "-f", "per_page=100",
                              "-f", f"head={full.split('/')[0]}:{j['head']}")
        hits = [i for i in out or [] if self._marker(key) in (i.get("body") or "")]
        if len(hits) > 1:
            raise AmbiguousEffect(f"{len(hits)} PRs carry the intent key {key}")
        if hits:
            return {"id": str(hits[0]["number"]), "url": hits[0]["html_url"]}
        return None

    async def link_prs(self, req: dict[str, Any]) -> dict[str, Any]:
        full = await self._repo(req["providerAccount"], req["repositoryId"])
        self.journal.put(f"link:{req['key']}", {"repo": full, "pr": req["optimizationPr"], "state": "intended"})
        body = (f"Linked workflow PRs: root cause #{req['rootCausePr']}, optimization #{req['optimizationPr']} "
                f"(validation `{req['validationId']}`).\n\n<!-- waw-workflow-link: {req['key']} -->")
        ids = []
        for n in (req["rootCausePr"], req["optimizationPr"]):
            ids.append(str((await self._api(f"repos/{full}/issues/{n}/comments", "-X", "POST", "-f", f"body={body}"))["id"]))
        lid = "+".join(ids)
        self.journal.put(f"link:{req['key']}", {"repo": full, "pr": req["optimizationPr"], "state": "done", "id": lid})
        return {"linkId": lid}

    async def find_link(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        full = await self._repo(account, repository_id)
        j = self.journal.get(f"link:{key}")
        if j is None:
            return None
        cs = await self._api(f"repos/{full}/issues/{j['pr']}/comments", "-X", "GET", "-f", "per_page=100")
        hit = [c for c in cs or [] if f"<!-- waw-workflow-link: {key} -->" in (c.get("body") or "")]
        return {"linkId": j.get("id") or str(hit[0]["id"])} if hit else None

    async def record_check(self, req: dict[str, Any]) -> dict[str, Any]:
        full = await self._repo(req["providerAccount"], req["repositoryId"])
        tup = {k: req[k] for k in ("prId", "head", "base", "baseCommit", "validationId", "configDigest", "workloadSet")}
        self.journal.put(f"check:{req['key']}", {"repo": full, "head": req["head"], "state": "intended", "tuple": tup})
        self.journal.put(f"check-tag:{self._tag(req['key'])}", {"tuple": tup})
        state = "success" if req["conclusion"] == "success" else "failure"
        desc = f"waw {self._tag(req['key'])} {req['validationId']}"[:140]
        v = await self._api(f"repos/{full}/statuses/{req['head']}", "-X", "POST", "-f", f"state={state}",
                            "-f", f"context={self.CONTEXT}", "-f", f"description={desc}")
        out = {"checkId": str(v["id"]), "seq": self._ms(v.get("created_at"))}
        self.journal.put(f"check:{req['key']}", {**self.journal.get(f"check:{req['key']}"), "state": "done", **out})  # type: ignore[dict-item]
        return out

    async def _statuses(self, full: str, sha: str) -> list[dict[str, Any]]:
        got = await self._api(f"repos/{full}/commits/{sha}/statuses", "-X", "GET", "-f", "per_page=100")
        # only the statuses this host's own login posted: anyone with write access can post the same context
        return [x for x in got or [] if x.get("context") == self.CONTEXT
                and (x.get("creator") or {}).get("login") == self._login]

    async def find_check(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None:
        full = await self._repo(account, repository_id)
        j = self.journal.get(f"check:{key}")
        if j is None:
            return None
        hit = [x for x in await self._statuses(full, j["head"]) if (x.get("description") or "").startswith(f"waw {self._tag(key)} ")]
        return {"checkId": str(hit[-1]["id"]), "seq": self._ms(hit[-1].get("created_at"))} if hit else None

    async def pr_state(self, account: str, repository_id: str, pr_id: str) -> dict[str, Any]:
        full = await self._repo(account, repository_id)
        try:
            v = await self._api(f"repos/{full}/pulls/{pr_id}")
        except TransientError as exc:
            if "Not Found" in str(exc) or "404" in str(exc):
                raise KeyError(pr_id) from exc
            raise
        merged = bool(v.get("merged"))
        authorized = None
        if merged and (v.get("merged_by") or {}).get("login"):
            perm = await self._api(f"repos/{full}/collaborators/{v['merged_by']['login']}/permission")
            authorized = (perm or {}).get("permission") in ("admin", "maintain", "write")
        head = v["head"]["sha"]
        checks = []
        for x in await self._statuses(full, head):
            parts = (x.get("description") or "").split(" ")
            if len(parts) < 3 or parts[0] != "waw":
                continue
            # the tuple a status was posted for is the one its own journal entry recorded before posting it
            t = (self.journal.get(f"check-tag:{parts[1]}") or {}).get("tuple") or {}
            if t.get("head") != head or t.get("validationId") != parts[2]:
                continue
            checks.append({"checkId": str(x["id"]), "head": head, "base": t.get("base"), "baseCommit": t.get("baseCommit"),
                           "validationId": parts[2], "conclusion": x.get("state"), "seq": self._ms(x.get("created_at"))})
        return {"id": str(v["number"]), "repositoryId": repository_id, "repository": full,
                "state": "merged" if merged else str(v["state"]), "base": v["base"]["ref"], "baseCommit": v["base"]["sha"],
                "head": head, "mergedHead": head if merged else None, "mergedCommit": v.get("merge_commit_sha") if merged else None,
                "mergeSeq": self._ms(v.get("merged_at")) if merged else None, "mergeAuthorized": authorized,
                "checks": checks, "url": v.get("html_url"), "title": v.get("title")}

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


def source_collections(ctx) -> dict[str, Path]:
    """The source collections the host configures (`[workflows.sources]`): name → its folder."""
    cfg = dict(getattr(ctx.settings, "workflows", {}) or {})
    root = Path(ctx.workspace_root or ctx.settings.workspace_root)
    return {str(k): (Path(v).expanduser() if Path(v).expanduser().is_absolute() else root / v)
            for k, v in (cfg.get("sources") or {}).items()}


def live_adapters(ctx, spec: dict[str, Any]) -> Adapters:
    """The live adapters from `[workflows]` (settings.workflows) for a run of `spec["workflow"]`."""
    cfg = dict(getattr(ctx.settings, "workflows", {}) or {})
    m = dict(cfg.get("model") or {})
    state = Path(ctx.settings.state_dir)
    model = LiveModel(ctx, m.get("provider"), m.get("model"), state / "workflow-sandbox")
    cols = source_collections(ctx)
    bench = CommandBench(dict(cfg.get("bench") or {}), state) if cfg.get("bench") else None
    gh = GhGitHub(str((cfg.get("github") or {}).get("gh") or "gh"), state)
    return Adapters("live", model, sources=GitSources(cols), bench=bench, github=gh,
                    publisher=FilePublisher(state / "workflow-answers"), clock=SystemClock(), label="live")


def live_status(settings) -> dict[str, Any]:
    """What is configured, for the editor (no secrets: there are none in this section)."""
    cfg = dict(getattr(settings, "workflows", {}) or {})
    bench = dict(cfg.get("bench") or {})
    return {"model": dict(cfg.get("model") or {}), "sources": sorted((cfg.get("sources") or {}).keys()),
            "bench": sorted(k for k in ("device", "measure", "correctness", "profile", "experiment", "job", "profile_job",
                                       "build_candidate") if bench.get(k)),
            "github": "gh CLI"}
