"""Agent systems: teams of agents the user designs in the UI (Agent Studio → Teams) and runs on a task.

A system has agents (a role and instructions, an agent CLI and model, the skills it gets, the machine it works on,
what it may do: web search, read only, wait for the user's approval before each turn) and links between them, the
patterns of the common orchestration frameworks:

* **delegate** (A → B): A sends B a task and gets B's answer back, then goes on — the supervisor / "agents as
  tools" pattern (OpenAI Agents SDK, LangGraph supervisor, CrewAI's hierarchical process). A may delegate to several
  agents at once: they work in parallel and A gets all their answers (fan-out / fan-in). An agent that must delegate
  (`must_delegate`) and answers without delegating is sent back once (NUDGE) to delegate, or to say why it did not.
  The agent given a side question of a chat (the entry of its run, or the entry of the module that entry is)
  delegates before it answers in the same way: the side question's prompt, written for one agent and carrying the
  whole conversation, would otherwise have it answer alone.
* **handoff** (A → B): A passes the work on and stops; B's final answer is A's (OpenAI Agents SDK handoffs, AutoGen
  Swarm). Chained handoffs make a pipeline (CrewAI's sequential process).
* **review** (A → B): B reviews each final answer of A and approves it or sends it back with feedback, up to
  `max_rounds` times (the critic / evaluator-optimizer loop).

A node of a system is an agent or a **module**: a reference (`system_id`) to another saved agent system that, seen
from outside, works like one agent. Work given to a module (a delegation, a handoff, an answer to review) goes to the
module system's entry agent, whose final answer is the module's answer; the links drawn from the module box to outer
nodes are given to that entry agent. Modules nest up to `MAX_DEPTH` levels and may not contain each other (checked
when a system is saved). A run snapshots the whole module tree when it starts; each module node is one instance with
its own scope (path `build/test`), so a system used twice as a module has two sets of sessions.

A run starts at the system's entry with the user's task. Each agent (of each module instance) keeps one agent session
for the whole run (it remembers its earlier turns) and asks for delegations or handoffs with a ```waw-route JSON block
at the end of an answer; the orchestrator here checks them against the links, runs the turns (JobManager, kind
"agentsys", sessions of origin "agentsys" hidden from session pickers) and stops at the entry's final answer, at
`max_turns` turns (one budget for every level, a module node may also cap the turns inside it), when the user stops
it, or on a failed turn. All agents of a run, at every level, share a folder (`<state>/agent-systems/runs/<run>`,
their working folder). An agent on an SSH machine runs here and acts on the machine through the machine chat helpers
(`on-<machine>`, `put-…`, `get-…`), like a machine chat in server mode. Approval gates are per step, so agents
working in parallel can wait for the user's approval at the same time.

An agent gets only the skills ticked for it: those of its skill folders (`skill_folders`, ticked when added), of its
reference folders (`references`: read-only background named in its brief, their skills offered unticked), or the app's
own skills made in the designer (`<state>/agent-systems/skills/<name>/SKILL.md`, offered to every agent). It gets only
the AGENTS.md files chosen for it (`agents_md`; None: those its CLI would load by itself), and its CLI's own lookup of
AGENTS.md files and skills is turned off (app.instructions). The designer edits a SKILL.md only over the version it read.
Skill folders, SKILL.md files and AGENTS.md files may be on a machine (`<machine>:/path`, picked in the designer's
browser): a run copies those it gives into its folder when it starts (app.remote_files), and notes in `notices` what
it could not copy.

Storage: kv `agent_systems` ({id: system}), `agent_system_runs` (index, newest first) and `agent_system_run:<id>`.
A run in progress lives in this process; after a restart it is shown as interrupted.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .db import new_id
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request, not_found
from .kv import kv_get, kv_put

log = logging.getLogger(__name__)
router = APIRouter()

KEY = "agent_systems"
RUNS_KEY = "agent_system_runs"
ORIGIN = "agentsys"
KINDS = ("delegate", "handoff", "review")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ROUTE_RE = re.compile(r"```waw-route[ \t]*\n(.*?)```", re.S)
TURN_TIMEOUT = 3 * 3600
MAX_RUNS = 200
MAX_DEPTH = 6  # levels of modules below a system
MAX_REFERENCES = 20  # reference folders of one agent
ANSWER_KIND = "agentsys-answer"  # the job of a discussion's answer given by a run
DISCUSSION_TAIL = ("Instructions: this run answers the user's question in one of their discussions. If your answer is the "
                   "final one for the user (you got the user's task, or the work was handed off to you and you finish it), "
                   "write it as the user's request in the task says (its form, links and language). Otherwise do your part "
                   "of the work as your role and instructions say, then answer in Markdown (what you did, what you found, the "
                   "paths of the files you produced).")
# (an agent that may delegate, given a discussion's question: the question was written for one agent answering alone)
TEAM_TAIL = (" The user's request above was written for one agent answering alone (\"search and read …, answer …\"): in this "
             "team, do what your role and instructions say, and give the parts of the work that the agents you may delegate "
             "to are for to them, rather than doing all of it yourself.")
# (the agent given a side question of a chat: it delegates before it answers, like an agent that must delegate)
SIDE_TEAM_TAIL = (" The user's side question above was written for one agent answering alone: in this team, do what your role "
                  "and instructions say, and give the parts of the work that the agents you may delegate to are for to them, "
                  "rather than answering by yourself from the conversation above; then write the final answer as the request "
                  "asks (an answer to the side question, not to the main conversation).")
NUDGE = ("You gave your final answer without delegating, but you delegate before you answer. Give the parts of the task "
         "to the agents you may delegate to now, with everything they need (end your answer with the waw-route block); you "
         "will get their answers back, then check and combine them. Only if no part of this task is for any of them, give "
         "your final answer again, starting with one line that says why you did not delegate.")

_TASKS: dict[str, asyncio.Task] = {}  # run id → its orchestrator
_LIVE: dict[str, dict[str, Any]] = {}  # run id → the run being executed (saved after each change)
_GATES: dict[str, dict[int, asyncio.Future]] = {}  # run id → step number → the user's answer to its approval request
_LISTENERS: dict[str, list] = {}  # run id → called after each change of the run (a discussion's answer shows its progress)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------------------------- the design

class AgentIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    role: str = Field("", max_length=300)
    instructions: str = Field("", max_length=20_000)
    provider: str | None = Field(None, max_length=40)  # None: the app's default agent
    model: str | None = Field(None, max_length=300)
    variant: str | None = Field(None, max_length=40)
    machine: str = Field("local", max_length=100)
    skills: list[str] = Field(default_factory=list, max_length=100)  # paths of SKILL.md files
    # folders it reads as background (on its machine); their skills are only offered to it, never given by themselves
    references: list[str] = Field(default_factory=list, max_length=MAX_REFERENCES)
    # folders on this server whose skills are its own (listed in its skills, ticked when the folder is added)
    skill_folders: list[str] = Field(default_factory=list, max_length=MAX_REFERENCES)
    # the AGENTS.md files it is given (absolute paths on this server); None: those the CLI would load by itself
    agents_md: list[str] | None = Field(None, max_length=30)
    web_search: bool = False
    read_only: bool = False
    approval: bool = False  # wait for the user's approval before each of its turns
    must_delegate: bool = False  # delegates before its final answer (asked once more when it answers alone)
    type: Literal["agent", "module"] = "agent"
    system_id: str | None = Field(None, max_length=64)  # a module: the agent system it runs
    max_turns: int | None = Field(None, ge=1, le=500)  # a module: at most this many turns inside it per run
    x: float = 0
    y: float = 0


class EdgeIn(BaseModel):
    id: str = Field("", max_length=40)
    source: str = Field(min_length=1, max_length=40)
    target: str = Field(min_length=1, max_length=40)
    kind: Literal["delegate", "handoff", "review"] = "delegate"
    note: str = Field("", max_length=500)  # when to use it (told to the agents)


class LimitsIn(BaseModel):
    max_turns: int = Field(30, ge=1, le=500)
    max_rounds: int = Field(3, ge=1, le=20)  # review rounds of one answer


class SystemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=5000)
    agents: list[AgentIn] = Field(default_factory=list, max_length=50)
    edges: list[EdgeIn] = Field(default_factory=list, max_length=300)
    entry: str | None = Field(None, max_length=40)
    limits: LimitsIn = Field(default_factory=LimitsIn)


def validate(body: SystemIn, ctx: Any = None, sid: str | None = None) -> dict[str, Any]:
    """The design as stored; 400 with what is wrong. With `ctx`, the modules are checked against the saved systems
    (they exist, do not contain each other, nest at most MAX_DEPTH levels)."""
    ids: set[str] = set()
    for a in body.agents:
        if not ID_RE.match(a.id):
            raise bad_request(f"agent id {a.id!r}: use lower-case letters, digits, - and _", "INVALID_AGENT")
        if a.id in ids:
            raise bad_request(f"two agents have the id {a.id!r}", "INVALID_AGENT")
        ids.add(a.id)
    seen: set[tuple[str, str, str]] = set()
    edges = []
    for e in body.edges:
        if e.source not in ids or e.target not in ids:
            raise bad_request(f"a link joins an unknown agent ({e.source} → {e.target})", "INVALID_LINK")
        if e.source == e.target:
            raise bad_request(f"{e.source} is linked to itself", "INVALID_LINK")
        k = (e.source, e.target, e.kind)
        if k in seen:
            continue
        seen.add(k)
        edges.append({**e.model_dump(), "id": e.id or f"{e.source}-{e.kind}-{e.target}"})
    entry = body.entry if body.entry in ids else (body.agents[0].id if body.agents else None)
    if body.entry and body.entry not in ids:
        raise bad_request(f"the entry agent {body.entry!r} is not in the system", "INVALID_ENTRY")
    all_ = systems(ctx) if ctx is not None else {}
    agents = []
    for a in body.agents:
        d = a.model_dump()
        if a.type == "module":
            if not a.system_id:
                raise bad_request(f"the module {a.id!r} does not say which agent system it runs", "INVALID_MODULE")
            if a.system_id == sid:
                raise bad_request(f"the module {a.id!r} runs this system itself: a system cannot contain itself", "INVALID_MODULE")
            if ctx is not None and a.system_id not in all_:
                raise bad_request(f"the module {a.id!r} runs an agent system that does not exist", "INVALID_MODULE")
            d |= {"skills": [], "references": [], "skill_folders": [], "agents_md": None, "provider": None, "model": None, "variant": None, "machine": "local",
                  "web_search": False, "read_only": False, "approval": False, "must_delegate": False, "instructions": ""}
        else:
            d |= {"system_id": None, "max_turns": None}
            d["skills"] = list(dict.fromkeys(s for s in d["skills"] if s.endswith("SKILL.md")))
            d["references"] = _references(a)
            d["skill_folders"] = _references(a, "skill_folders")
            if a.agents_md is not None:
                from .instructions import check_files

                try:
                    d["agents_md"] = check_files(a.agents_md, remote=True)
                except ApiError as exc:
                    raise bad_request(f"{a.name}: {exc.message}", "INVALID_AGENTS_MD")
        agents.append(d)
    out = {"name": body.name.strip(), "description": body.description.strip(), "agents": agents, "edges": edges,
           "entry": entry, "limits": body.limits.model_dump()}
    if ctx is not None and sid is not None:
        _check_tree({**all_, sid: out})
    return out


def _references(a: AgentIn, field: str = "references") -> list[str]:
    """The agent's reference folders (or skill folders), checked: absolute paths, and existing folders for an agent on
    this server (an agent on a machine names reference folders on that machine, which this server cannot check). A
    skill folder is on this server, or on a machine (`<machine>:/path`: its skills are read over ssh)."""
    from . import remote_files

    out: list[str] = []
    what, code = ("skill folder", "INVALID_SKILL_FOLDER") if field == "skill_folders" else ("reference folder", "INVALID_REFERENCE")
    here = field == "skill_folders" or (a.machine or "local") == "local"
    for raw in getattr(a, field):
        r = raw.strip()
        if field == "skill_folders" and remote_files.is_remote(r):
            r = remote_files.check(r, f"{a.name}: a {what}", code)
            if r not in out:
                out.append(r)
            continue
        if len(r) > 1 and r.endswith("/"):
            r = r.rstrip("/") or "/"
        if not r:
            continue
        if len(r) > 4096 or "\n" in r or "\0" in r:
            raise bad_request(f"{a.name}: a {what}'s path is not valid", code)
        if not r.startswith("/"):
            raise bad_request(f"{a.name}: the {what} {r!r} is not an absolute path", code)
        if here and not Path(r).is_dir():
            raise bad_request(f"{a.name}: the {what} {r} does not exist on this server", code)
        if r not in out:
            out.append(r)
    return out


def reference_skills(folder: str | Path) -> list[dict[str, Any]]:
    """The skills of one reference folder: those of its skill folders (`.claude/skills` …, any depth) and those of the
    folder itself (its own SKILL.md, or a SKILL.md in each sub-folder, as in a skills folder)."""
    from . import skills as sk

    base = Path(folder)
    if not base.is_dir():
        return []
    found = sk.discover_in_roots([base / d for d in sk.SKILL_DIRS if (base / d).is_dir()])
    names = {s["name"] for s in found}
    paths = {s["path"] for s in found}
    own = [base / "SKILL.md"] if (base / "SKILL.md").is_file() else []
    try:
        own += sorted(c / "SKILL.md" for c in base.iterdir() if c.is_dir() and c.name not in sk.SKIP and (c / "SKILL.md").is_file())
    except OSError:
        pass
    for f in own:
        if str(f) in paths or len(found) >= sk.MAX_SKILLS:
            continue
        try:
            meta = sk._frontmatter(f.read_text("utf-8", "replace")[:4000])
        except OSError:
            continue
        name = meta.get("name") or f.parent.name
        if name in names:
            continue
        names.add(name)
        found.append({"name": name, "description": meta.get("description", "")[:400], "path": str(f), "folder": str(base)})
    return [{"name": s["name"], "description": s["description"], "path": s["path"], "folder": str(base), "own": False,
             "reference": str(base)} for s in found]


def _modules(s: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in s.get("agents") or [] if a.get("type") == "module" and a.get("system_id")]


def _levels(all_: dict[str, dict[str, Any]], sid: str, stack: tuple[str, ...] = ()) -> int:
    """Levels of modules below the system `sid` (0: none); ValueError with the loop when modules contain each other."""
    if sid in stack:
        loop = [*stack[stack.index(sid):], sid]
        raise ValueError(" → ".join(all_.get(x, {}).get("name", x) for x in loop))
    s = all_.get(sid)
    if s is None or len(stack) > MAX_DEPTH + 1:
        return 0
    return max((1 + _levels(all_, m["system_id"], (*stack, sid)) for m in _modules(s)), default=0)


def _check_tree(all_: dict[str, dict[str, Any]]) -> None:
    for sid, s in all_.items():
        if not _modules(s):
            continue
        try:
            n = _levels(all_, sid)
        except ValueError as exc:
            raise bad_request(f"modules would contain each other: {exc}", "INVALID_MODULE")
        if n > MAX_DEPTH:
            raise bad_request(f"\"{s['name']}\" would nest modules {n} levels deep; at most {MAX_DEPTH} are allowed", "INVALID_MODULE")


def used_by(ctx: Any, sid: str) -> list[dict[str, Any]]:
    """The systems that have a module running `sid`."""
    return [{"id": k, "name": v["name"]} for k, v in systems(ctx).items() if any(m["system_id"] == sid for m in _modules(v))]


def snapshot(ctx: Any, sid: str, all_: dict[str, dict[str, Any]] | None = None, stack: tuple[str, ...] = ()) -> dict[str, Any]:
    """A copy of the system with, in each module node, the copy of the system it runs ("system"), recursively."""
    all_ = systems(ctx) if all_ is None else all_
    s = all_.get(sid)
    if s is None:
        raise bad_request("a module runs an agent system that no longer exists", "INVALID_MODULE")
    if sid in stack:
        raise bad_request("modules contain each other: " + " → ".join(all_[x]["name"] for x in [*stack, sid]), "INVALID_MODULE")
    if len(stack) > MAX_DEPTH:
        raise bad_request(f"modules are nested more than {MAX_DEPTH} levels deep", "INVALID_MODULE")
    if not s["agents"] or not s.get("entry"):
        raise bad_request(f"the agent system \"{s['name']}\" has no agents", "EMPTY_SYSTEM")
    out = json.loads(json.dumps(s))
    for n in out["agents"]:
        if n.get("type") == "module":
            n["system"] = snapshot(ctx, n["system_id"], all_, (*stack, sid))
    return out


def walk(tree: dict[str, Any], path: str = ""):
    """(path of the level, agent) for every agent of a snapshot, at every level."""
    for n in tree["agents"]:
        if n.get("type") == "module":
            yield from walk(n["system"], f"{path}/{n['id']}" if path else n["id"])
        else:
            yield path, n


def _agent(i: str, name: str, role: str, instructions: str, x: float, y: float, **kw: Any) -> dict[str, Any]:
    return AgentIn(id=i, name=name, role=role, instructions=instructions, x=x, y=y, **kw).model_dump()


def _edge(s: str, t: str, kind: str, note: str = "") -> dict[str, Any]:
    return {"id": f"{s}-{kind}-{t}", "source": s, "target": t, "kind": kind, "note": note}


TEMPLATES: dict[str, dict[str, Any]] = {
    "blank": {"title": "Blank", "about": "One agent to start from.", "system": {
        "name": "New agent system", "description": "", "entry": "lead", "limits": LimitsIn().model_dump(),
        "agents": [_agent("lead", "Lead", "Does the task", "", 80, 80)], "edges": []}},
    "supervisor": {"title": "Supervisor and workers", "about": "A lead plans the work, delegates parts to a researcher "
                   "and a coder (in parallel when it can), and puts their answers together; a reviewer checks the code.",
                   "system": {
        "name": "Supervisor and workers", "description": "A lead splits the task and delegates; specialists do the parts.",
        "entry": "lead", "limits": LimitsIn().model_dump(),
        "agents": [
            _agent("lead", "Lead", "Plans, delegates and writes the final answer",
                   "Split the task into parts, delegate each part to the right agent with everything it needs, then "
                   "check and combine their answers into the final answer.", 260, 40, must_delegate=True),
            _agent("researcher", "Researcher", "Finds facts and sources", "Search the files (and the web when you "
                   "can) and report facts with their sources. Change nothing.", 60, 220, read_only=True, web_search=True),
            _agent("coder", "Coder", "Writes and tests code", "Write the code asked for in the shared folder, run it "
                   "and its tests, and report what you did with the paths of the files.", 460, 220),
            _agent("reviewer", "Reviewer", "Reviews the code", "Review the coder's answer and files: correctness, "
                   "tests, clarity. Approve it or ask for precise changes.", 460, 400, read_only=True)],
        "edges": [_edge("lead", "researcher", "delegate", "facts, documentation, prior work"),
                  _edge("lead", "coder", "delegate", "code to write or run"),
                  _edge("coder", "reviewer", "review")]}},
    "pipeline": {"title": "Pipeline", "about": "Each agent does one stage and hands the work on: spec → implement → "
                 "test.", "system": {
        "name": "Pipeline", "description": "Stages in a fixed order, each handing off to the next.",
        "entry": "spec", "limits": LimitsIn().model_dump(),
        "agents": [
            _agent("spec", "Spec writer", "Turns the task into a precise spec", "Write the spec to spec.md in the "
                   "shared folder, then hand off to the implementer.", 40, 120),
            _agent("impl", "Implementer", "Implements the spec", "Implement spec.md in the shared folder, then hand "
                   "off to the tester.", 300, 120),
            _agent("tester", "Tester", "Tests and reports", "Test the implementation against spec.md and give the "
                   "final report: what works, what fails, how you tested.", 560, 120)],
        "edges": [_edge("spec", "impl", "handoff"), _edge("impl", "tester", "handoff")]}},
    "critic": {"title": "Writer and critic", "about": "A writer drafts; a critic sends it back with feedback until it "
               "is good (or the rounds run out).", "system": {
        "name": "Writer and critic", "description": "Draft, critique, revise.", "entry": "writer",
        "limits": LimitsIn().model_dump(),
        "agents": [
            _agent("writer", "Writer", "Writes the document", "Write what the task asks; revise it when the critic "
                   "asks, and say what you changed.", 80, 120),
            _agent("critic", "Critic", "Reviews drafts", "Check the draft for accuracy, gaps and clarity. Approve "
                   "it only when it is ready.", 380, 120, read_only=True)],
        "edges": [_edge("writer", "critic", "review")]}},
}


def systems(ctx: Any) -> dict[str, dict[str, Any]]:
    v = kv_get(ctx, KEY, {})
    return v if isinstance(v, dict) else {}


def system(ctx: Any, sid: str) -> dict[str, Any]:
    s = systems(ctx).get(sid)
    if s is None:
        raise not_found("no such agent system", "AGENT_SYSTEM_NOT_FOUND")
    return s


def _save_system(ctx: Any, sid: str, value: dict[str, Any] | None) -> None:
    all_ = systems(ctx)
    if value is None:
        all_.pop(sid, None)
    else:
        all_[sid] = value
    kv_put(ctx, KEY, all_)


# ---------------------------------------------------------------------------------------------- runs: storage

def _index(ctx: Any) -> list[dict[str, Any]]:
    v = kv_get(ctx, RUNS_KEY, [])
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _summary(run: dict[str, Any]) -> dict[str, Any]:
    return {k: run.get(k) for k in ("id", "system_id", "name", "task", "title", "status", "created", "finished", "turns", "error")}


def _save_run(ctx: Any, run: dict[str, Any]) -> None:
    kv_put(ctx, f"agent_system_run:{run['id']}", run)
    rows = [x for x in _index(ctx) if x.get("id") != run["id"]]
    kv_put(ctx, RUNS_KEY, [_summary(run), *rows][:MAX_RUNS])


def load_run(ctx: Any, rid: str) -> dict[str, Any]:
    run = _LIVE.get(rid) or kv_get(ctx, f"agent_system_run:{rid}", None)
    if not isinstance(run, dict):
        raise not_found("no such run", "RUN_NOT_FOUND")
    if run["status"] in ("running", "waiting") and rid not in _TASKS:  # the server restarted during the run
        run = {**run, "status": "interrupted", "error": "the server restarted during the run", "finished": run.get("finished") or _now(),
               "waiting": None, "waitings": []}
        _save_run(ctx, run)
    return run


def _live_text(ctx: Any, job_id: str) -> str:
    """What a running turn has written so far."""
    from .models import JobEvent

    with ctx.db.read() as s:
        rows = s.query(JobEvent).filter_by(job_id=job_id, type="delta").order_by(JobEvent.seq).limit(5000).all()
        out = ""
        for r in rows:
            p = json.loads(r.payload_json or "{}")
            out = p.get("text", "") if p.get("replace") else out + p.get("text", "")
    return out[-20000:]


# ---------------------------------------------------------------------------------------------- runs: the orchestrator

def parse_route(text: str) -> tuple[str, dict[str, Any] | None, str | None]:
    """(the answer without its route block, the route, an error about the block)."""
    blocks = list(ROUTE_RE.finditer(text or ""))
    if not blocks:
        return (text or "").strip(), None, None
    last = blocks[-1]
    clean = ((text or "")[:last.start()] + (text or "")[last.end():]).strip()
    try:
        route = json.loads(last.group(1))
    except ValueError as exc:
        return clean, None, f"the waw-route block is not valid JSON ({exc})"
    if not isinstance(route, dict):
        return clean, None, "the waw-route block must be a JSON object"
    return clean, route, None


class Stop(Exception):
    """The run ends early (turn limit, user's stop, failed turn): its status and message."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Scope:
    """One level of a run: the top system, or the system a module node runs, inside its parent level."""

    def __init__(self, sys: dict[str, Any], parent: Scope | None = None, node: dict[str, Any] | None = None):
        self.sys = sys
        self.parent = parent
        self.node = node  # the module node of the parent level
        self.path = (f"{parent.path}/{node['id']}" if parent.path else node["id"]) if parent is not None and node is not None else ""
        self.depth = parent.depth + 1 if parent is not None else 0
        self.nodes = {a["id"]: a for a in sys["agents"]}
        self.children: dict[str, Scope] = {}
        self.turns = 0  # turns taken inside this level (and the levels below) in the run

    @property
    def entry(self) -> str:
        return self.sys["entry"]

    def key(self, aid: str) -> str:
        """The agent's address in the run (`build/test/tester`; a top-level agent's id)."""
        return f"{self.path}/{aid}" if self.path else aid

    def is_module(self, aid: str) -> bool:
        return self.nodes[aid].get("type") == "module"

    def child(self, mid: str) -> Scope:
        if mid not in self.children:
            self.children[mid] = Scope(self.nodes[mid]["system"], self, self.nodes[mid])
        return self.children[mid]

    def chain(self) -> list[Scope]:
        out, s = [], self
        while s is not None:
            out.append(s)
            s = s.parent
        return out


Ref = tuple[Scope, str]  # an agent or module node of a level


class Orchestrator:
    def __init__(self, ctx: Any, run: dict[str, Any]):
        self.ctx = ctx
        self.run = run
        self.sys = run["system"]
        self.top = Scope(self.sys)
        self.folder = Path(run["folder"])
        self.sessions: dict[str, str] = dict(run.get("sessions") or {})  # (a continued discussion: the earlier run's)
        self.jobs: set[str] = set()
        self.copies: dict[str, str] = {}  # `<machine>:/path` → its copy in the run's folder (_copy_remote)
        self.skills = self._skills()

    # -- the design as each agent sees it
    def _links(self, sc: Scope, aid: str, kind: str, out: bool = True) -> list[tuple[dict[str, Any], Scope, str]]:
        """(link, its level, the node at its other end) of the links of `aid`; the entry agent of a module also has the
        links of the module node (and so on up, when the module is the entry of its level)."""
        res = [(e, sc, e["target" if out else "source"]) for e in sc.sys["edges"]
               if e["kind"] == kind and e["source" if out else "target"] == aid]
        if sc.parent is not None and sc.node is not None and aid == sc.entry:
            res += self._links(sc.parent, sc.node["id"], kind, out)
        return res

    @staticmethod
    def _name(sc: Scope, here: Scope, nid: str) -> str:
        """How an agent of level `sc` names node `nid` of level `here` (itself or a level above) in its routes."""
        return "../" * (sc.depth - here.depth) + nid

    def _routes(self, sc: Scope, aid: str, kind: str) -> dict[str, Ref]:
        return {self._name(sc, here, other): (here, other) for _, here, other in self._links(sc, aid, kind)}

    def _skills(self) -> dict[str, dict[str, Any]]:
        """SKILL.md path → {name, description, path (here: a machine's skill's copy), origin (a machine's skill)} of the
        skills the agents were given (those that still exist)."""
        from . import skills as sk

        wanted = {p for _, a in walk(self.sys) for p in a.get("skills") or []}
        out: dict[str, dict[str, Any]] = {}
        for p in wanted:
            here = self._here(p)
            if here is None or not Path(here).is_file():
                continue
            f = Path(here)
            try:
                meta = sk._frontmatter(f.read_text("utf-8", "replace")[:4000])
            except OSError:
                continue
            out[p] = {"name": meta.get("name") or f.parent.name, "description": meta.get("description", "")[:400], "path": here,
                      "origin": p if here != p else None}
        return out

    def _here(self, p: str) -> str | None:
        """Where file `p` is read on this server: itself, or the run's copy of a machine's file (None: not copied)."""
        from .remote_files import is_remote

        return self.copies.get(p) if is_remote(p) else p

    async def _copy_remote(self) -> None:
        """Copies the AGENTS.md files and skills on machines given to the agents into the run's folder (`.remote/`),
        where their CLIs, which run on this server, read them; what cannot be copied is noted in the run."""
        from . import remote_files as rf

        want: dict[str, tuple[set[str], set[str]]] = {}
        for _, a in walk(self.sys):
            for p in a.get("agents_md") or []:
                m, path = rf.split(p)
                if m:
                    want.setdefault(m, (set(), set()))[0].add(path)
            for p in a.get("skills") or []:
                m, path = rf.split(p)
                if m:
                    want.setdefault(m, (set(), set()))[1].add(path)
        if not want:
            return
        notes = self.run.setdefault("notices", [])
        for m, (files, skills) in sorted(want.items()):
            dest = self.folder / ".remote" / m
            try:
                notes += await rf.copy(self.ctx, m, sorted(files), sorted(skills), dest)
            except ApiError as exc:  # (an unknown machine, a bastion)
                notes.append(f"the files on {m} could not be copied ({exc.message}): the agents go on without them")
                continue
            for path in {*files, *skills}:
                if (dest / path.lstrip("/")).is_file():
                    self.copies[rf.join(m, path)] = str(dest / path.lstrip("/"))
        self.skills = self._skills()
        self.save()

    def _who(self, sc: Scope, aid: str) -> str:
        return f"{sc.nodes[aid]['name']} ({sc.key(aid)})"

    def _link_who(self, sc: Scope, here: Scope, nid: str) -> str:
        return f"{here.nodes[nid]['name']} ({self._name(sc, here, nid)})"

    def brief(self, sc: Scope, aid: str) -> str:
        a = sc.nodes[aid]
        s = sc.sys
        parts = [f"You are {a['name']} (id {aid}), one agent of the agent system \"{s['name']}\", a team of agents the "
                 "user designed to work on their tasks together" + (f": {s['description']}" if s.get("description") else ".")]
        if sc.parent is not None and sc.node is not None:
            parts.append(f"This team works as the module {sc.node['name']} ({sc.path}) of the agent system \"{sc.parent.sys['name']}\": "
                         "from outside it is one teammate. " + (
                             "You are its entry agent: the work given to the module comes to you, and your final answer is the "
                             "module's answer." if aid == sc.entry else
                             "Your answers go to whoever in this team gave you the work."))
        if a.get("role"):
            parts.append(f"Your role: {a['role']}")
        if a.get("instructions"):
            parts.append(f"Your instructions:\n{a['instructions']}")
        team = []
        for o in s["agents"]:
            if o.get("type") == "module":
                inner = [x["name"] for x in o["system"]["agents"]]
                team.append(f"- {o['name']} (id {o['id']}){' — ' + o['role'] if o.get('role') else ''}; a module: a team of "
                            f"{len(inner)} ({', '.join(inner)}) that works as one teammate")
                continue
            where = "this server" if o.get("machine", "local") == "local" else f"the machine {o['machine']}"
            team.append(f"- {o['name']} (id {o['id']}){' — ' + o['role'] if o.get('role') else ''}; works on {where}"
                        + (" (you)" if o["id"] == aid else ""))
        parts.append("The team:\n" + "\n".join(team))
        rel = []
        for kind, verb in (("delegate", "You may delegate tasks to"), ("handoff", "You may hand the work off to")):
            ls = self._links(sc, aid, kind)
            if ls:
                rel.append(f"{verb}: " + "; ".join(self._link_who(sc, here, o) + (f" — {e['note']}" if e.get("note") else "")
                                                   for e, here, o in ls) + ".")
        revs = self._links(sc, aid, "review")
        if revs:
            rel.append("Your final answers are reviewed by " + ", ".join(self._link_who(sc, here, o) for _, here, o in revs)
                       + ": they may send them back with feedback.")
        mine = self._links(sc, aid, "review", out=False)
        if mine:
            rel.append("You review the final answers of " + ", ".join(self._link_who(sc, here, o) for _, here, o in mine) + ".")
        if any(here is not sc for kind in KINDS for out in (True, False) for _, here, _o in self._links(sc, aid, kind, out)):
            rel.append("Names starting with ../ are outside your team (one ../ per level up): use them as written.")
        parts.append("\n".join(rel) if rel else "You work alone: you cannot delegate or hand off.")
        parts.append(self._folders(a))
        refs = a.get("references") or []
        if refs:
            where = "on this server" if (a.get("machine") or "local") == "local" else f"on the machine {a['machine']}"
            parts.append(f"REFERENCE FOLDERS ({where}), read-only background for your work: " + ", ".join(refs) + ". Read "
                         "their files when they help (search them first); do not create, modify or delete anything in them. "
                         "Name the files you rely on by path.")
        mine_skills = [self.skills[p] for p in a.get("skills") or [] if p in self.skills]
        if mine_skills:
            parts.append("SKILLS given to you for your role. Each entry is: name: description — path of its SKILL.md. When "
                         "the task matches a skill, read its SKILL.md first and follow it (paths in it are relative to the "
                         "skill's folder):\n" + "\n".join(f"- {x['name']}: {x['description'] or '(no description)'} — {x['path']}"
                                                          + (f" (this run's copy of {x['origin']})" if x.get("origin") else "")
                                                          for x in mine_skills))
        if a.get("read_only"):
            parts.append("You are READ ONLY: do not create, modify or delete files, and run only commands that change nothing.")
        parts.append(self._protocol(sc, aid))
        return "\n\n".join(parts)

    def agents_md(self, a: dict[str, Any]) -> list[str]:
        """The AGENTS.md files agent `a` is given: those chosen for it, else those its CLI would load by itself here
        (the global one, and those of the wiki or the chat's folder and its project when the run works there). A file
        on a machine is given as the run's copy of it."""
        from . import instructions

        if a.get("agents_md") is not None:
            return [h for p in a["agents_md"] if (h := self._here(p)) is not None and Path(h).is_file()]
        local = self._workdir()[0]
        return [c["path"] for c in instructions.candidates(Path(local) if local else None, []) if c["native"]]

    def _workdir(self) -> tuple[str | None, dict[str, Any]]:
        """(the discussion's folder on this server the agents work in, or None; the run's `workdir`) — a wiki
        discussion's or folder chat's run works in the wiki, a Local / machine chat's run in the chat's own folder, like
        the discussion's single agent."""
        wd = self.run.get("workdir") or {}
        return _local_workdir(wd), wd

    def _cwd(self, a: dict[str, Any]) -> str:
        """The folder agent `a` runs in: the discussion's folder, else the run's shared folder. An agent that works on
        a machine keeps the shared folder in a wiki's run: its folder here is its scratch folder, not the user's wiki."""
        local, wd = self._workdir()
        if local and not (wd.get("wiki") and (a.get("machine") or "local") != "local"):
            return local
        return str(self.folder)

    def _folders(self, a: dict[str, Any]) -> str:
        local, wd = self._workdir()
        tail = ("Answers between agents are passed as text, so keep them complete but to the point.")
        if local and wd.get("wiki"):
            locks = getattr(self.ctx, "locks", None)
            locked = sorted({x["path"] or "(the whole folder)" for x in locks.list()}) if locks is not None else []
            rules = ("read its files directly, and change them only when the user's request asks for a change"
                     + (". These paths are LOCKED by the user and must NOT be modified: " + ", ".join(locked) if locked else ""))
            if self._cwd(a) != local:
                return (f"THE USER'S WIKI is {local} on this server, the folder this discussion is about: {rules}. SHARED "
                        f"FOLDER: {self.folder} (your current folder on this server) is shared by every agent of this run: "
                        "put notes and files for the team there and name them by path in your answers. " + tail)
            return (f"WORKING FOLDER: {local} is the user's wiki, the folder this discussion is about, and your working "
                    f"folder (your current folder on this server): {rules}. Put notes and scratch files for the team in the "
                    f"run's shared folder {self.folder}, not in the wiki. Name files by path in your answers; read the "
                    "files the others name. " + tail)
        if local:
            return (f"WORKING FOLDER: {local} is the folder of the user's chat and the working folder of every agent of this "
                    "run (your current folder on this server): work on its files directly, as the user asked. Put notes "
                    f"and scratch files for the team in the run's shared folder {self.folder}, not in the user's folder. "
                    "Name files by path in your answers; read the files the others name. " + tail)
        if wd.get("path"):
            return (f"THE CHAT'S FOLDER is {wd['path']} on the machine {wd.get('machine')}: work on its files there through "
                    f"your helpers (cd {wd['path']} first). The user's request may say you run on {wd.get('machine')}: you run "
                    f"on this server and act on it through the helpers. SHARED FOLDER: {self.folder} (your current folder on "
                    "this server) is shared by every agent of this run: put notes and files for the team there and name them "
                    "by path in your answers. " + tail)
        return (f"SHARED FOLDER: {self.folder} is the working folder of every agent of this run (your current folder "
                "on this server). Put the files you produce there and name them by path in your answers; read the "
                "files the others put there. " + tail)

    def _side(self) -> bool:
        """The run answers a side question about a part of an answer in a chat."""
        return bool((self.run.get("discussion") or {}).get("side"))

    def _asked(self) -> Ref:
        """The agent that gets the run's task: the entry, or the entry of the module it is (and so on down)."""
        sc = self.top
        while sc.is_module(sc.entry):
            sc = sc.child(sc.entry)
        return sc, sc.entry

    def _must_delegate(self, sc: Scope, aid: str) -> bool:
        """Agent `aid` of level `sc` delegates before it answers: its option, or the agent that gets the task of a run
        answering a side question (a team asked a side question works as the team, not as that agent alone)."""
        if not self._links(sc, aid, "delegate"):
            return False
        return bool(sc.nodes[aid].get("must_delegate")) or (self._side() and (sc, aid) == self._asked())

    def _protocol(self, sc: Scope, aid: str) -> str:
        ways = []
        if self._links(sc, aid, "delegate"):
            ways.append('- delegate (you get their answers back in your next turn, then you go on; several at once work in '
                        'parallel): {"delegate": [{"to": "<agent id>", "task": "<the task, with everything they need to know>"}]}')
        if self._links(sc, aid, "handoff"):
            ways.append('- hand off (you stop; their final answer is the result): {"handoff": {"to": "<agent id>", '
                        '"message": "<what they must do, with what you did and found>"}}')
        out = []
        if ways:
            must = self._must_delegate(sc, aid)
            out.append("TO WORK WITH THE OTHERS, end your answer with ONE block like this, on lines of its own:\n```waw-route\n"
                       "<JSON>\n```\nwhere <JSON> is one of:\n" + "\n".join(ways) + "\nWithout such a block, your answer is final: "
                       "it goes back to whoever gave you the task."
                       + ("\nYOU DELEGATE BEFORE YOU ANSWER: give the parts of each task to the agents you may delegate to (in one "
                          "block, in parallel when they do not depend on each other) and do not do their work yourself; you check "
                          "and combine their answers into the final answer." if must else ""))
        else:
            out.append("Your answer is final: it goes back to whoever gave you the task.")
        if self._links(sc, aid, "review", out=False):
            out.append('When you review an answer, end with a block ```waw-route\n{"verdict": "approve"}\n``` or ```waw-route\n'
                       '{"verdict": "revise", "feedback": "<what exactly to change>"}\n```.')
        return "\n".join(out)

    # -- one turn
    def _step(self, **kw: Any) -> dict[str, Any]:
        st = {"n": len(self.run["steps"]) + 1, "status": "queued", "started": _now(), "ended": None, "text": "", "route": None,
              "job_id": None, "error": None, **kw}
        self.run["steps"].append(st)
        self.save()
        return st

    def save(self) -> None:
        _save_run(self.ctx, self.run)
        for fn in list(_LISTENERS.get(self.run["id"], [])):
            try:
                fn()
            except Exception:  # pragma: no cover - a listener never stops the run
                log.exception("agent system run listener failed")

    def _waiting_changed(self) -> None:
        w = self.run.setdefault("waitings", [])
        self.run["waiting"] = w[0] if w else None
        if self.run["status"] in ("running", "waiting"):
            self.run["status"] = "waiting" if w else "running"
        self.save()

    async def _gate(self, sc: Scope, aid: str, kind: str, message: str, st: dict[str, Any]) -> str:
        """Waits for the user's approval of the agent's next turn (step `st`): the note they added (or Stop). Each step
        has its own gate, so agents working in parallel can wait at the same time."""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        rid = self.run["id"]
        _GATES.setdefault(rid, {})[st["n"]] = fut
        item = {"step": st["n"], "agent": aid, "path": sc.path, "key": sc.key(aid), "kind": kind, "message": message[:4000], "since": _now()}
        self.run.setdefault("waitings", []).append(item)
        self._waiting_changed()
        try:
            ok, note = await fut
        finally:
            gates = _GATES.get(rid, {})
            gates.pop(st["n"], None)
            if not gates:
                _GATES.pop(rid, None)
            self.run["waitings"] = [x for x in self.run.get("waitings") or [] if x["step"] != st["n"]]
            self._waiting_changed()
        if not ok:
            raise Stop("cancelled", f"you stopped the run before {self._who(sc, aid)}'s turn" + (f": {note}" if note else ""))
        return note

    async def _session(self, sc: Scope, aid: str) -> str:
        from .models import AgentSession
        from .sessions import ModelChoiceIn, SessionService

        key = sc.key(aid)
        if key in self.sessions:
            return self.sessions[key]
        a = sc.nodes[aid]
        sess = await SessionService(self.ctx).session_for_model(
            None, ModelChoiceIn(provider=a.get("provider"), model=a.get("model"), variant=a.get("variant")),
            f"{self.sys['name']} · {sc.path + ' · ' if sc.path else ''}{a['name']}")
        with self.ctx.db.write() as s:
            row = s.get(AgentSession, sess.id)
            if row is not None:
                row.origin = ORIGIN
        self.sessions[key] = sess.id
        self.run.setdefault("sessions", {})[key] = sess.id
        return sess.id

    def wanted_model(self, a: dict[str, Any]) -> dict[str, Any] | None:
        """The agent CLI, model and reasoning level each turn of agent `a` runs with, as this run's snapshot says (its
        per-run overrides included): what a new session of it would get (no model: the app's default model of that
        provider, else the provider's own). Given to every turn (agent_dispatch `_agent_effective`), so a session
        reused from an earlier run runs this run's choice without being changed."""
        from .sessions import clean_model

        providers = getattr(self.ctx, "providers", None)
        provider = a.get("provider") or (providers.default_provider() if providers is not None else None)
        if not provider:
            return None
        model, variant = clean_model(a.get("model"), a.get("variant"))
        # (a snapshot of agent_dispatch.team_spec has its defaults resolved already, empty ones included: a default
        # chosen after it was checked never reaches its turns)
        if not (model or variant) and not a.get("defaults_resolved") and providers is not None:
            from .agent_dispatch import inherited_default

            model, variant = inherited_default(providers, provider, a.get("cleared"))
        return {"provider": provider, **({"model": model} if model else {}), **({"variant": variant} if variant else {}),
                "source": "team"}

    async def _context(self, sc: Scope, aid: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        a = sc.nodes[aid]
        here = self._cwd(a)
        context: dict[str, Any] = {"_cwd": here, "_skill_list": [p for p in a.get("skills") or [] if p in self.skills]}
        if here != str(self.folder):  # (Codex's sandbox covers its working folder: the team's notes go to the run's)
            context["_writable"] = [str(self.folder)]
        if a.get("references"):
            context["_ref_folders"] = list(a["references"])
        # only what it was given: its ticked skills (in the brief) and AGENTS.md files, none the CLI finds by itself
        context |= {"_instructions": self.agents_md(a), "_isolate": "full"}
        if (want := self.wanted_model(a)) is not None:
            context["_agent_effective"] = want
        if a.get("web_search"):
            context["_web_search"] = True
        if a.get("read_only"):
            context["_read_only"] = True
        machine = a.get("machine") or "local"
        if machine == "local":
            return context, None
        from . import machine_chat

        try:
            _, extra = await machine_chat.turn_context(self.ctx, {"drive": machine, "mode": "server", "path": f"{machine}:~",
                                                                  "kind": "folder", "cwd": "~"})
        except ApiError as exc:
            raise Stop("failed", f"{self._who(sc, aid)} cannot work on the machine {machine}: {exc.message}")
        drive = {**extra["drive"], "cwd": here}
        context |= {"_path": extra.get("_path") or [], "_network": True,
                    "_writable": [*context.get("_writable", []), *(extra.get("_writable") or [])]}
        return context, drive

    def _count_turn(self, sc: Scope) -> None:
        """One more turn at level `sc`: against the run's limit and the caps of the modules it is in."""
        if self.run["turns"] >= self.sys["limits"]["max_turns"]:
            raise Stop("failed", f"the run reached its limit of {self.sys['limits']['max_turns']} turns")
        for s in sc.chain():
            cap = (s.node or {}).get("max_turns")
            if cap and s.turns >= cap:
                raise Stop("failed", f"the module {s.node['name']} ({s.path}) reached its limit of {cap} turns")  # type: ignore[index]
        self.run["turns"] += 1
        for s in sc.chain():
            s.turns += 1

    async def turn(self, sc: Scope, aid: str, kind: str, src: Ref | None, message: str) -> tuple[str, dict[str, Any] | None]:
        """One turn of agent `aid` of level `sc` given `message`: (its answer without the route block, the route)."""
        self._count_turn(sc)
        st = self._step(agent=aid, path=sc.path, key=sc.key(aid), kind=kind, source=src[0].key(src[1]) if src else None,
                        message=message[:20000])
        a = sc.nodes[aid]
        if a.get("approval"):
            st["status"] = "waiting"
            self.save()
            note = await self._gate(sc, aid, kind, message, st)
            if note:
                message += f"\n\nNote from the user, who approved this turn: {note}"
        context, drive = await self._context(sc, aid)
        if kind == "task" and self.run.get("attachments"):  # the pictures of a discussion's question go to whoever gets it
            context["attachments"] = list(self.run["attachments"])
        who = self._who(*src) if src else ""
        heads = {"task": "The user's task:", "delegated": f"A task delegated to you by {who}:",
                 "handoff": f"Work handed off to you by {who}:", "results": "The answers to your delegations:",
                 "review": f"Review this final answer of {who}:", "revise": f"Review feedback from {who} on your answer: revise it.",
                 "fix": "Your last answer's route could not be followed:", "nudge": "Before your final answer:"}
        body = f"{heads.get(kind, 'Message:')}\n{message}"
        if drive is not None:
            from . import machine_chat

            prompt = machine_chat.build_prompt(drive=drive, question=body, prior=None, extra=self.brief(sc, aid))
        else:
            prompt = (self.brief(sc, aid) + "\n\nYou run on the user's server; run what you need there directly.\n\nUser message:\n"
                      + body + "\n\n" + (DISCUSSION_TAIL + ((SIDE_TEAM_TAIL if self._side() else TEAM_TAIL)
                                                            if kind == "task" and self._links(sc, aid, "delegate") else "")
                                         if self.run.get("discussion") else
                                         "Instructions: do your part of the work as your role and instructions say, then answer "
                                         "in Markdown (what you did, what you found, the paths of the files you produced)."))
        sid = await self._session(sc, aid)
        text, job_id = await self._run_job(sid, prompt, context, st, self._who(sc, aid))
        clean, route, err = parse_route(text)
        st.update(status="completed", ended=_now(), text=clean[:60000], route=route, error=err)
        self.save()
        return clean, route if err is None else {"_error": err}

    async def _run_job(self, sid: str, prompt: str, context: dict[str, Any], st: dict[str, Any], who: str) -> tuple[str, str]:
        from .models import Job, JobEvent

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

        job_id = self.ctx.jobs.enqueue_turn(session_id=sid, thread_id=None, prompt=prompt, context=context, agent_message_id=None,
                                            kind=ORIGIN, on_complete=on_complete)
        self.jobs.add(job_id)
        st.update(job_id=job_id, status="running")
        self.save()
        try:
            status, msg, text = await asyncio.wait_for(done, TURN_TIMEOUT)
        except TimeoutError:
            await self.ctx.jobs.cancel(job_id)
            st.update(status="failed", ended=_now(), error="the turn took too long")
            raise Stop("failed", f"{who}'s turn took more than {TURN_TIMEOUT // 3600} hours")
        except asyncio.CancelledError:  # a parallel branch failed, or the run was stopped
            await self.ctx.jobs.cancel(job_id)
            raise
        finally:
            self.jobs.discard(job_id)
        if status != "completed":
            st.update(status=status, ended=_now(), error=msg or status, text=text[:60000])
            self.save()
            raise Stop("cancelled" if status == "cancelled" else "failed",
                       f"{who}'s turn {'was cancelled' if status == 'cancelled' else 'failed'}" + (f": {msg}" if msg else ""))
        return text, job_id

    # -- the flow
    @staticmethod
    async def _all(coros: list) -> list:
        """The results of `coros` run in parallel; when one fails, the others are stopped."""
        tasks = [asyncio.ensure_future(c) for c in coros]
        try:
            return await asyncio.gather(*tasks)
        except BaseException:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def enter(self, sc: Scope, nid: str, kind: str, src: Ref | None, message: str) -> tuple[str, dict[str, Any] | None]:
        """Node `nid` of level `sc` works on `message` until it has a final answer: an agent, or a module (its system's
        entry, at the module's own level)."""
        if sc.is_module(nid):
            inner = sc.child(nid)
            return await self.enter(inner, inner.entry, kind, src, message)
        return await self.activate(sc, nid, kind, src, message)

    async def _review(self, here: Scope, rid: str, src: Ref, text: str) -> tuple[str, dict[str, Any] | None]:
        if here.is_module(rid):  # a module reviews: its entry may work with its team before its verdict
            return await self.enter(here, rid, "review", src, text)
        return await self.turn(here, rid, "review", src, text)

    async def activate(self, sc: Scope, aid: str, kind: str, src: Ref | None, message: str) -> tuple[str, dict[str, Any] | None]:
        """Agent `aid` of level `sc` works on `message` until it has a final answer (after its delegations, handoffs and
        reviews): (the answer, the route of its last turn)."""
        me: Ref = (sc, aid)
        text, route = await self.turn(sc, aid, kind, src, message)
        fixes = 0
        # (must_delegate, or the agent given a side question: an answer given without delegating is sent back once, asking
        # it to delegate; the side question's rule is for the question itself, not for work that comes back to that agent)
        nudge = self._must_delegate(sc, aid) and (kind == "task" or bool(sc.nodes[aid].get("must_delegate")))
        while True:
            problem = None
            if route and "_error" in route:
                problem = route["_error"]
            elif route and route.get("delegate") is not None:
                tasks = route["delegate"] if isinstance(route["delegate"], list) else [route["delegate"]]
                allowed = self._routes(sc, aid, "delegate")
                bad = [t for t in tasks if not isinstance(t, dict) or t.get("to") not in allowed or not str(t.get("task") or "").strip()]
                if not tasks or bad:
                    problem = ("each delegation needs a \"to\" among " + (", ".join(sorted(allowed)) or "(none: you cannot delegate)")
                               + " and a non-empty \"task\"")
                else:
                    nudge = False
                    answers = await self._all([self.enter(*allowed[t["to"]], "delegated", me, str(t["task"])) for t in tasks])
                    msg = "\n\n".join(f"## From {self._link_who(sc, *allowed[t['to']])} (task: {str(t['task'])[:300]})\n{ans}"
                                      for t, (ans, _) in zip(tasks, answers))
                    text, route = await self.turn(sc, aid, "results", None, msg)
                    continue
            elif route and route.get("handoff") is not None:
                h = route["handoff"]
                allowed = self._routes(sc, aid, "handoff")
                if not isinstance(h, dict) or h.get("to") not in allowed:
                    problem = "a handoff needs a \"to\" among " + (", ".join(sorted(allowed)) or "(none: you cannot hand off)")
                else:
                    note = str(h.get("message") or "").strip()
                    return await self.enter(*allowed[h["to"]], "handoff", me, (note + "\n\n" if note else "") + f"What {self._who(sc, aid)} said:\n{text}")
            if problem:
                fixes += 1
                if fixes > 2:
                    raise Stop("failed", f"{self._who(sc, aid)} kept asking for a route that cannot be followed: {problem}")
                text, route = await self.turn(sc, aid, "fix", None, f"{problem}. Answer again: fix the block, or give your final answer without one.")
                continue
            if nudge:
                nudge = False
                text, route = await self.turn(sc, aid, "nudge", None, NUDGE)
                continue
            # a final answer: its reviews
            revised = False
            for _, here, rid in self._links(sc, aid, "review"):
                for _ in range(here.sys["limits"]["max_rounds"]):
                    rtext, rroute = await self._review(here, rid, me, text)
                    verdict = str((rroute or {}).get("verdict") or "approve").lower()
                    if verdict != "revise":
                        break
                    feedback = str((rroute or {}).get("feedback") or rtext)
                    text, route = await self.turn(sc, aid, "revise", (here, rid), feedback)
                    if route and (route.get("delegate") is not None or route.get("handoff") is not None or "_error" in route):
                        revised = True
                        break
                if revised:
                    break
            if revised:
                continue
            return text, route

    async def execute(self) -> None:
        run = self.run
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            await self._copy_remote()
            result, _ = await self.enter(self.top, self.top.entry, "task", None, run["task"])
            run.update(status="completed", result=result)
        except Stop as s:
            run.update(status=s.status, error=s.message)
        except asyncio.CancelledError:
            run.update(status="cancelled", error=run.get("error") or "you stopped the run")
            for j in list(self.jobs):
                try:
                    await self.ctx.jobs.cancel(j)
                except Exception:  # pragma: no cover
                    pass
        except ApiError as exc:
            run.update(status="failed", error=exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("agent system run %s crashed", run["id"])
            run.update(status="failed", error=f"unexpected error: {exc}")
        finally:
            for st in run["steps"]:
                if st["status"] in ("queued", "running", "waiting"):
                    st.update(status="cancelled" if run["status"] == "cancelled" else "failed", ended=_now())
            for fut in (_GATES.pop(run["id"], None) or {}).values():
                if not fut.done():
                    fut.cancel()
            run.update(finished=_now(), waiting=None, waitings=[])
            self.save()
            _LIVE.pop(run["id"], None)
            _TASKS.pop(run["id"], None)


def prepare(ctx: Any, sid: str, tree: dict[str, Any] | None = None) -> dict[str, Any]:
    """The snapshot a run of `sid` would work on, checked (modules, machines, agents) before anything starts. `tree`:
    a snapshot of `sid` made for one run (agent_dispatch.team_spec: its per-run overrides), checked again."""
    system(ctx, sid)
    s = tree if tree is not None else snapshot(ctx, sid)  # the whole module tree as it is now: later edits do not change the run
    if ctx.jobs is None or ctx.providers is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "agents are not available")
    agents = [a for _, a in walk(s)]
    machines = {a.get("machine") or "local" for a in agents} - {"local"}
    for m in machines:
        from . import machine_chat

        machine_chat._machine(ctx, m)  # 404 / 400 now rather than in the middle of the run
    for a in agents:
        if a.get("provider"):
            if a["provider"] not in ctx.providers.adapters:
                raise bad_request(f"{a['name']}: unknown agent {a['provider']!r}", "UNKNOWN_PROVIDER")
    return s


def _local_workdir(wd: dict[str, Any] | None) -> str | None:
    """The folder on this server a run's agents work in, of its `workdir` (None: the run's shared folder)."""
    return str(wd["path"]) if wd and wd.get("path") and not wd.get("remote") else None


def _reusable_sessions(ctx: Any, tree: dict[str, Any], prev: dict[str, Any]) -> dict[str, str]:
    """The sessions of an earlier run that the agents of `tree` can go on with: same address, same agent CLI."""
    from .models import AgentSession

    dflt = ctx.providers.default_provider() if ctx.providers is not None else None
    want = {f"{path}/{a['id']}" if path else a["id"]: a.get("provider") or dflt for path, a in walk(tree)}
    out: dict[str, str] = {}
    with ctx.db.read() as db:
        for key, sess_id in (prev.get("sessions") or {}).items():
            row = db.get(AgentSession, sess_id) if key in want else None
            if row is not None and row.provider == want[key]:
                out[key] = sess_id
    return out


def start_run(ctx: Any, sid: str, task: str, *, title: str | None = None, discussion: dict[str, Any] | None = None,
              attachments: list[str] | None = None, resume: str | None = None, workdir: dict[str, Any] | None = None,
              tree: dict[str, Any] | None = None) -> dict[str, Any]:
    """Starts a run of `sid` on `task`. A discussion's run (`discussion`: thread, message, document) gets `attachments`
    with its task; `resume`: an earlier run of the same system whose shared folder and agent sessions it goes on with
    (the sessions only when the agents still work in the same folder: an agent CLI's session belongs to its folder);
    `workdir` ({path, machine, remote, wiki}): the wiki or the Local / machine chat's folder, where its agents work;
    `tree`: the snapshot to run (agent_dispatch.team_spec), else the system as it is now."""
    s = prepare(ctx, sid, tree)
    rid = new_id()
    folder = Path(ctx.settings.state_dir) / "agent-systems" / "runs" / rid
    sessions: dict[str, str] = {}
    if resume:
        prev = kv_get(ctx, f"agent_system_run:{resume}", None)
        if isinstance(prev, dict) and prev.get("system_id") == sid:
            folder = Path(prev["folder"])
            if _local_workdir(prev.get("workdir")) == _local_workdir(workdir):
                sessions = _reusable_sessions(ctx, s, prev)
    run = {"id": rid, "system_id": sid, "name": s["name"], "system": s, "task": task, "title": (title or "").strip()[:300] or None,
           "status": "running", "created": _now(), "finished": None, "turns": 0, "steps": [], "result": None, "error": None,
           "waiting": None, "waitings": [], "notices": [], "folder": str(folder), "sessions": sessions, "discussion": discussion,
           "attachments": list(attachments or []), "resumed_from": resume if folder.name != rid else None, "workdir": workdir}
    _LIVE[rid] = run
    _save_run(ctx, run)
    task = _TASKS[rid] = asyncio.get_running_loop().create_task(Orchestrator(ctx, run).execute())
    task.add_done_callback(lambda t: _finalize_unstarted(ctx, run, t))
    return run


def _finalize_unstarted(ctx: Any, run: dict[str, Any], task: asyncio.Task) -> None:
    """A run whose task ended without its own cleanup (stopped before `execute` began): settled as cancelled."""
    rid = run["id"]
    if _TASKS.get(rid) is task:
        _TASKS.pop(rid, None)
    if run.get("status") != "running" and _LIVE.get(rid) is not run:
        return
    if run.get("status") == "running":
        run.update(status="cancelled", error=run.get("error") or "you stopped the run")
        for st in run["steps"]:
            if st["status"] in ("queued", "running", "waiting"):
                st.update(status="cancelled", ended=_now())
        for fut in (_GATES.pop(rid, None) or {}).values():
            if not fut.done():
                fut.cancel()
        run.update(finished=run.get("finished") or _now(), waiting=None, waitings=[])
        try:
            _save_run(ctx, run)
        except Exception:  # pragma: no cover - the database is gone (shutdown)
            log.exception("could not save the stopped run %s", rid)
        for fn in list(_LISTENERS.get(rid, [])):
            try:
                fn()
            except Exception:  # pragma: no cover - a listener never stops the run
                log.exception("agent system run listener failed")
    if _LIVE.get(rid) is run:
        _LIVE.pop(rid, None)


# ---------------------------------------------------------------------------------------------- answering a discussion

def thread_system(ctx: Any, thread_id: str) -> dict[str, Any] | None:
    """{system_id, run_id} of the agent system answering a discussion (its last run), if that system still exists."""
    v = kv_get(ctx, f"agent_system_thread:{thread_id}", None)
    if isinstance(v, dict) and str(v.get("system_id")).startswith("studio:"):
        return v  # revalidated against the Studio store when resolving the next question
    return v if isinstance(v, dict) and v.get("system_id") in systems(ctx) else None


def forget_thread(ctx: Any, thread_id: str) -> None:
    if kv_get(ctx, f"agent_system_thread:{thread_id}", None) is not None:
        kv_put(ctx, f"agent_system_thread:{thread_id}", None)


_MARK = {"completed": "✓", "running": "…", "queued": "·", "waiting": "⏸", "failed": "✗", "cancelled": "✗"}


def _route_text(r: dict[str, Any] | None) -> str:
    if not r:
        return ""
    if isinstance(r.get("delegate"), list):
        return " → delegates to " + ", ".join(str(t.get("to")) for t in r["delegate"] if isinstance(t, dict))
    if isinstance(r.get("handoff"), dict):
        return f" → hands off to {r['handoff'].get('to')}"
    if isinstance(r.get("verdict"), str):
        return " → asks for a revision" if r["verdict"] == "revise" else " → approves"
    return ""


def _names(tree: dict[str, Any], key: str | None) -> str:
    """"Build › Test › Tester" for the address `build/test/tester` of a run's snapshot."""
    if not key:
        return ""
    out, s = [], tree
    for part in key.split("/"):
        n = next((a for a in (s or {}).get("agents") or [] if a["id"] == part), None)
        out.append(n["name"] if n else part)
        s = n.get("system") if n else None
    return " › ".join(out)


_KIND_TEXT = {"task": "the question", "delegated": "delegated by {src}", "handoff": "handed off by {src}", "results": "its delegates' answers",
              "review": "reviews {src}", "revise": "revises after {src}", "fix": "fixes its route", "nudge": "asked to delegate"}


def progress(run: dict[str, Any], last: int = 12) -> str:
    """What a run answering a discussion shows while it works (Markdown)."""
    tree = run["system"]
    head = (f"**▣ {run['name']}** is working on it — turn {run['turns']} of at most {tree['limits']['max_turns']}. "
            "Open the run (button above) to follow each agent.")
    lines = []
    steps = run["steps"]
    if len(steps) > last:
        lines.append(f"- … {len(steps) - last} earlier turns")
    for st in steps[-last:]:
        who = _names(tree, st.get("key") or st["agent"])
        why = _KIND_TEXT.get(st["kind"], st["kind"]).format(src=_names(tree, st.get("source")) or "?")
        state = {"running": " (working)", "waiting": " (waits for your approval in Agent Studio → Teams)", "queued": " (queued)"}.get(st["status"], "")
        lines.append(f"- {_MARK.get(st['status'], '·')} {who} — {why}{_route_text(st.get('route'))}{state}")
    return head + ("\n\n" + "\n".join(lines) if lines else "")


def answer(ctx: Any, sid: str, prompt: str, *, title: str, session_id: str, thread_id: str, agent_message_id: str,
           document_path: str, attachments: list[str], context: dict[str, Any], resume: str | None = None,
           workdir: dict[str, Any] | None = None, side: bool = False, tree: dict[str, Any] | None = None) -> str:
    """A discussion's question answered by a run of the system `sid`: the job (kind ANSWER_KIND) of the answer, which
    shows the run's progress while it works and its result when it ends; stopping the job stops the run. `side`: the
    discussion is a side question of a chat (the agent given it delegates before it answers). `tree`: the snapshot to
    run (agent_dispatch.team_spec, with this run's overrides)."""
    assert ctx.jobs is not None
    s = system(ctx, sid)
    state: dict[str, Any] = {"run": None, "stopped": False}

    async def runner(emit) -> tuple[str, str, str | None, str | None]:
        if state["stopped"]:
            return "cancelled", "", "CANCELLED", "stopped before the run started"
        try:
            run = start_run(ctx, sid, prompt, title=title, attachments=attachments, resume=resume, workdir=workdir, tree=tree,
                            discussion={"thread_id": thread_id, "message_id": agent_message_id, "document_path": document_path,
                                        **({"side": True} if side else {})})
        except ApiError as exc:
            return "failed", "", exc.code, exc.message
        rid = run["id"]
        state["run"] = rid
        kv_put(ctx, f"agent_system_thread:{thread_id}", {"system_id": sid, "run_id": rid})
        emit("agent_system", {"system_id": sid, "name": s["name"], "run_id": rid})
        shown = {"text": None}

        def push() -> None:
            text = progress(run)
            if text != shown["text"]:
                shown["text"] = text
                emit("delta", {"part_id": "agentsys", "text": text, "replace": True})

        _LISTENERS.setdefault(rid, []).append(push)
        push()
        try:
            task = _TASKS.get(rid)
            if task is not None:
                await task
        finally:
            ls = _LISTENERS.get(rid, [])
            if push in ls:
                ls.remove(push)
            if not ls:
                _LISTENERS.pop(rid, None)
        done = load_run(ctx, rid)
        if done["status"] == "completed":
            return "completed", done.get("result") or "", None, None
        if done["status"] == "cancelled":
            return "cancelled", progress(done), "CANCELLED", done.get("error") or "the run was stopped"
        return "failed", progress(done), "AGENT_SYSTEM_FAILED", f"the agent system \"{done['name']}\" did not finish: {done.get('error') or done['status']}"

    def stop() -> None:
        state["stopped"] = True
        t = _TASKS.get(state["run"] or "")
        if t is not None:
            t.cancel()

    return ctx.jobs.enqueue_external(session_id=session_id, thread_id=thread_id, prompt=prompt,
                                     context={**context, "agent_system": sid}, agent_message_id=agent_message_id,
                                     kind=ANSWER_KIND, runner=runner, cancel=stop)


# ---------------------------------------------------------------------------------------------- routes

def _with_live(ctx: Any, run: dict[str, Any]) -> dict[str, Any]:
    steps = []
    for st in run["steps"]:
        if st["status"] == "running" and st.get("job_id"):
            st = {**st, "text": _live_text(ctx, st["job_id"])}
        steps.append(st)
    return {**run, "steps": steps}


class CreateIn(BaseModel):
    template: str = Field("blank", max_length=40)
    name: str | None = Field(None, max_length=120)


class RunIn(BaseModel):
    task: str = Field(min_length=1, max_length=100_000)


class ApproveIn(BaseModel):
    approve: bool = True
    note: str = Field("", max_length=20_000)
    step: int | None = None  # the waiting step to answer (None: the one waiting the longest)


@router.get("/agent-systems")
def list_systems(ctx: AppContext = Depends(require_auth)):
    rows = sorted(({"id": k, "name": v["name"], "description": v.get("description", ""), "agents": len(v["agents"]),
                    "modules": len(_modules(v)), "updated": v.get("updated")} for k, v in systems(ctx).items()), key=lambda r: r["updated"] or "", reverse=True)
    return {"systems": rows, "templates": [{"id": k, "title": t["title"], "about": t["about"]} for k, t in TEMPLATES.items()]}


@router.post("/agent-systems", status_code=201)
def create_system(body: CreateIn, ctx: AppContext = Depends(require_auth_mutating)):
    t = TEMPLATES.get(body.template)
    if t is None:
        raise bad_request(f"no template {body.template!r}", "UNKNOWN_TEMPLATE")
    s = json.loads(json.dumps(t["system"]))
    if body.name and body.name.strip():
        s["name"] = body.name.strip()
    sid = new_id()
    s |= {"id": sid, "created": _now(), "updated": _now()}
    _save_system(ctx, sid, s)
    return s


@router.get("/agent-systems/{sid}")
def get_system(sid: str, ctx: AppContext = Depends(require_auth)):
    return system(ctx, sid) | {"used_by": used_by(ctx, sid)}


@router.put("/agent-systems/{sid}")
def put_system(sid: str, body: SystemIn, ctx: AppContext = Depends(require_auth_mutating)):
    old = system(ctx, sid)
    s = validate(body, ctx, sid) | {"id": sid, "created": old.get("created"), "updated": _now()}
    _save_system(ctx, sid, s)
    return s


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.put("/agent-systems/{sid}/name")
def rename_system(sid: str, body: NameIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Only the name (the side list's ✎): the rest of the design stays as saved."""
    name = body.name.strip()
    if not name:
        raise bad_request("a system needs a name", "NO_NAME")
    s = system(ctx, sid) | {"name": name, "updated": _now()}
    _save_system(ctx, sid, s)
    return s


@router.delete("/agent-systems/{sid}")
def delete_system(sid: str, ctx: AppContext = Depends(require_auth_mutating)):
    system(ctx, sid)
    if any(r.get("system_id") == sid and r["id"] in _TASKS for r in _index(ctx)):
        raise ApiError(409, "RUN_IN_PROGRESS", "a run of this system is in progress: stop it first")
    users = used_by(ctx, sid)
    if users:
        raise ApiError(409, "MODULE_IN_USE", "this system is a module of " + ", ".join(f"\"{u['name']}\"" for u in users)
                       + ": remove those modules first")
    _save_system(ctx, sid, None)
    return {"deleted": sid}


@router.get("/agent-systems/{sid}/runs")
def list_runs(sid: str, ctx: AppContext = Depends(require_auth)):
    system(ctx, sid)
    rows = [r for r in _index(ctx) if r.get("system_id") == sid]
    for r in rows:
        if r["status"] in ("running", "waiting") and r["id"] not in _TASKS:
            r["status"] = "interrupted"
        elif r["id"] in _LIVE:
            r.update(_summary(_LIVE[r["id"]]))
    return {"runs": rows}


@router.post("/agent-systems/{sid}/runs", status_code=201)
async def new_run(sid: str, body: RunIn, ctx: AppContext = Depends(require_auth_mutating)):
    return start_run(ctx, sid, body.task.strip())


@router.get("/agent-runs/{rid}")
def get_run(rid: str, ctx: AppContext = Depends(require_auth)):
    return _with_live(ctx, load_run(ctx, rid))


@router.post("/agent-runs/{rid}/approve")
def approve(rid: str, body: ApproveIn, ctx: AppContext = Depends(require_auth_mutating)):
    load_run(ctx, rid)
    gates = {n: f for n, f in (_GATES.get(rid) or {}).items() if not f.done()}
    if not gates:
        raise ApiError(409, "NOT_WAITING", "the run is not waiting for your approval")
    n = min(gates) if body.step is None else body.step
    if n not in gates:
        raise ApiError(409, "NOT_WAITING", f"step {n} is not waiting for your approval")
    gates[n].set_result((body.approve, body.note.strip()))
    return {"ok": True, "step": n}


@router.post("/agent-runs/{rid}/cancel")
async def cancel(rid: str, ctx: AppContext = Depends(require_auth_mutating)):
    run = load_run(ctx, rid)
    t = _TASKS.get(rid)
    if t is None:
        return run
    t.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(t), 10)
    except (asyncio.CancelledError, TimeoutError, Exception):
        pass
    return load_run(ctx, rid)


@router.delete("/agent-runs/{rid}")
def delete_run(rid: str, ctx: AppContext = Depends(require_auth_mutating)):
    load_run(ctx, rid)
    if rid in _TASKS:
        raise ApiError(409, "RUN_IN_PROGRESS", "the run is in progress: stop it first")
    kv_put(ctx, f"agent_system_run:{rid}", None)
    kv_put(ctx, RUNS_KEY, [x for x in _index(ctx) if x.get("id") != rid])
    return {"deleted": rid}


def skills_dir(ctx: Any) -> Path:
    """The app's own skills, made in the designer (`<state>/agent-systems/skills/<name>/SKILL.md`)."""
    return Path(ctx.settings.state_dir) / "agent-systems" / "skills"


def offered_skills(ctx: Any) -> list[dict[str, Any]]:
    """The skills the designer offers every agent: the app's own (`own`). The others come from each agent's skill
    folders (ticked when added) and reference folders (unticked)."""
    from . import skills as sk

    d = skills_dir(ctx)
    own = sk.discover_in_roots([d]) if d.is_dir() else []
    return [{"name": s["name"], "description": s["description"], "path": s["path"], "folder": s["folder"], "own": True}
            for s in own]


def open_folders(ctx: Any) -> list[str]:
    """The window's open folders and connected folders: suggested as skill folders."""
    from .skills import connected_folders

    out: list[str] = []
    reg = getattr(ctx.jobs, "registry", None) if ctx.jobs is not None else None
    roots = [rt.root for rt in reg.runtimes.values()] if reg is not None else [ctx.workspace_root]
    for p in [*roots, *connected_folders(ctx.db)]:
        if p is not None and str(p) not in out and Path(p).is_dir():
            out.append(str(p))
    return out


def _skill_meta(path: str) -> dict[str, Any] | None:
    from . import skills as sk

    f = Path(path)
    if f.name != "SKILL.md" or not f.is_file():
        return None
    try:
        meta = sk._frontmatter(f.read_text("utf-8", "replace")[:4000])
    except OSError:
        return None
    return {"name": meta.get("name") or f.parent.name, "description": meta.get("description", "")[:400], "path": path,
            "folder": str(f.parent.parent), "own": False}


def _offered_path(ctx: Any, path: str) -> tuple[Path, dict[str, Any]]:
    p = Path(path)
    if p.name != "SKILL.md" or not p.is_absolute():
        raise ApiError(400, "NOT_A_SKILL", "only a skill's SKILL.md can be edited here")
    for s in offered_skills(ctx):
        if s["path"] == str(p):
            return p, s
    folders, ticked = _saved_folders(ctx)
    for folder in folders:
        if p.is_relative_to(folder):
            for s in reference_skills(folder):
                if s["path"] == str(p):
                    return p, s
    if str(p) in ticked and (meta := _skill_meta(str(p))) is not None:
        return p, meta
    raise ApiError(404, "SKILL_NOT_FOUND", f"{p} is not a skill the agent systems offer")


def _saved_folders(ctx: Any) -> tuple[list[str], set[str]]:
    """The skill folders and reference folders on this server of the agents of the saved systems, and the skills
    ticked for them (those skills can be edited)."""
    out: list[str] = []
    ticked: set[str] = set()
    for sys_ in systems(ctx).values():
        for a in sys_.get("agents") or []:
            local = (a.get("machine") or "local") == "local"
            out += [r for r in [*(a.get("skill_folders") or []), *((a.get("references") or []) if local else [])] if r not in out]
            ticked.update(a.get("skills") or [])
    return out, ticked


@router.get("/agent-systems-reference-skills")
async def list_reference_skills(folder: list[str] = Query([]), ctx: AppContext = Depends(require_auth)):
    """The skills of skill folders or reference folders, for one agent's skills list: on this server, or on a machine
    (`<machine>:/path`, read over ssh; `error` when it cannot be reached)."""
    from . import remote_files as rf

    if len(folder) > 2 * MAX_REFERENCES:
        raise bad_request(f"at most {MAX_REFERENCES} reference folders", "INVALID_REFERENCE")
    out: dict[str, dict[str, Any]] = {}
    far: dict[str, list[str]] = {}
    for f in folder:
        m, p = rf.split(f)
        if len(f) > 4096 or not p.startswith("/"):
            raise bad_request("a reference folder is an absolute path", "INVALID_REFERENCE")
        if m:
            far.setdefault(m, []).append(p)
            continue
        ok = Path(f).is_dir()
        out[f] = {"folder": f, "exists": ok, "skills": reference_skills(f) if ok else []}
    for m, ps in far.items():
        try:
            for x in await rf.skills_of(ctx, m, ps):
                out[x["folder"]] = x
        except ApiError as exc:
            for p in ps:
                out[rf.join(m, p)] = {"folder": rf.join(m, p), "exists": False, "skills": [], "error": exc.message}
    return {"folders": [out[f] for f in folder if f in out]}


@router.get("/agent-systems-skill-files")
async def list_skill_files(path: list[str] = Query([]), ctx: AppContext = Depends(require_auth)):
    """Single SKILL.md files (on this server or `<machine>:/path`): their name and description, for the skills list of
    an agent given a skill that none of its folders offers."""
    from . import remote_files as rf

    if len(path) > 100:
        raise bad_request("at most 100 skills", "NOT_A_SKILL")
    out: dict[str, dict[str, Any]] = {}
    far: dict[str, list[str]] = {}
    for p in path:
        m, q = rf.split(p)
        if len(p) > 4096 or not q.startswith("/") or not q.endswith("/SKILL.md"):
            raise bad_request(f"{p[:200]!r} is not the absolute path of a SKILL.md", "NOT_A_SKILL")
        if m:
            far.setdefault(m, []).append(q)
            continue
        meta = _skill_meta(p)
        out[p] = {**meta, "folder": str(Path(p).parent), "exists": True} if meta else {"path": p, "exists": False}
    for m, qs in far.items():
        try:
            for x in await rf.skill_files(ctx, m, qs):
                out[x["path"]] = x
        except ApiError as exc:
            for q in qs:
                out[rf.join(m, q)] = {"path": rf.join(m, q), "exists": False, "error": exc.message}
    return {"skills": [out[p] for p in path if p in out]}


@router.get("/agent-systems-options")
async def options(ctx: AppContext = Depends(require_auth)):
    """What the designer offers: the agents (providers available here), the app's own skills, the open folders (as
    skill folders), the skills ticked in the saved systems (named in the lists wherever they come from) and what each
    agent CLI cannot be isolated from."""
    assert ctx.providers is not None
    caps = await ctx.providers.summary()
    from . import instructions

    _, ticked = _saved_folders(ctx)
    return {"skills": offered_skills(ctx), "skills_dir": str(skills_dir(ctx)), "open_folders": open_folders(ctx),
            "ticked": [m for p in sorted(ticked) if (m := _skill_meta(p)) is not None],
            "isolation": {n: instructions.limits(n, c.get("mode")) for n, c in caps.items()},
            "providers": [n for n, c in caps.items() if c.get("available")], "default_provider": ctx.providers.default_provider()}


SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_SKILL = 512 * 1024


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=400)
    instructions: str = Field("", max_length=MAX_SKILL - 1024)


class SkillFileIn(BaseModel):
    path: str = Field(max_length=4096)
    text: str = Field(max_length=MAX_SKILL)
    base_sha256: str = Field(min_length=64, max_length=64)


@router.post("/agent-system-skills", status_code=201)
def create_skill(body: SkillIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A new skill of the app's own (`<state>/agent-systems/skills/<name>/SKILL.md`), offered to every agent."""
    from . import skills as sk

    name = body.name.strip()
    if not SKILL_NAME.match(name):
        raise bad_request("a skill's name is lower-case letters, digits and dashes (e.g. kernel-bench)", "BAD_SKILL_NAME")
    desc = " ".join(body.description.split())
    if not desc:
        raise bad_request("describe when the skill applies: the agent picks a skill by its description", "NO_DESCRIPTION")
    if any(s["name"] == name for s in offered_skills(ctx)):
        raise ApiError(409, "SKILL_EXISTS", f"there is already a skill named {name}")
    folder = skills_dir(ctx) / name
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = folder / "SKILL.md"
    data = f"---\nname: {name}\ndescription: {json.dumps(desc, ensure_ascii=False)}\n---\n\n{body.instructions.strip()}\n".encode()
    try:
        with open(p, "xb") as f:
            f.write(data)
    except FileExistsError:
        raise ApiError(409, "SKILL_EXISTS", f"there is already a skill named {name}")
    p.chmod(0o600)
    return {"skill": next(s for s in offered_skills(ctx) if s["path"] == str(p)), "sha256": sk.file_sha(data),
            "skills": offered_skills(ctx)}


@router.get("/agent-system-skills/file")
def read_skill(path: str = Query(..., max_length=4096), ctx: AppContext = Depends(require_auth)):
    """A SKILL.md the designer offers, to edit it."""
    import os

    from . import skills as sk

    p, s = _offered_path(ctx, path)
    data = p.read_bytes()
    if len(data) > MAX_SKILL:
        raise ApiError(413, "FILE_TOO_LARGE", "SKILL.md is too large to edit here")
    return {"path": str(p), "text": data.decode("utf-8", "replace"), "sha256": sk.file_sha(data),
            "writable": os.access(p, os.W_OK), "own": s["own"]}


@router.put("/agent-system-skills/file")
def write_skill(body: SkillFileIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Save a SKILL.md, only over the version it was read as: the next turn of every agent given it reads the new text."""
    from . import skills as sk

    p, _ = _offered_path(ctx, body.path)
    return {"sha256": sk.write_skill_file(p, body.text, body.base_sha256), "skills": offered_skills(ctx)}
