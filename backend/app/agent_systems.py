"""Agent systems: teams of agents the user designs in the UI (Agent systems view) and runs on a task.

A system has agents (a role and instructions, an agent CLI and model, the skills it gets, the machine it works on,
what it may do: web search, read only, wait for the user's approval before each turn) and links between them, the
patterns of the common orchestration frameworks:

* **delegate** (A → B): A sends B a task and gets B's answer back, then goes on — the supervisor / "agents as
  tools" pattern (OpenAI Agents SDK, LangGraph supervisor, CrewAI's hierarchical process). A may delegate to several
  agents at once: they work in parallel and A gets all their answers (fan-out / fan-in).
* **handoff** (A → B): A passes the work on and stops; B's final answer is A's (OpenAI Agents SDK handoffs, AutoGen
  Swarm). Chained handoffs make a pipeline (CrewAI's sequential process).
* **review** (A → B): B reviews each final answer of A and approves it or sends it back with feedback, up to
  `max_rounds` times (the critic / evaluator-optimizer loop).

A run starts at the system's entry agent with the user's task. Each agent keeps one agent session for the whole run
(it remembers its earlier turns) and asks for delegations or handoffs with a ```waw-route JSON block at the end of an
answer; the orchestrator here checks them against the links, runs the turns (JobManager, kind "agentsys", sessions
of origin "agentsys" hidden from session pickers) and stops at the entry's final answer, at `max_turns` turns, when
the user stops it, or on a failed turn. All agents of a run share a folder (`<state>/agent-systems/runs/<run>`, their
working folder). An agent on an SSH machine runs here and acts on the machine through the machine chat helpers
(`on-<machine>`, `put-…`, `get-…`), like a machine chat in server mode.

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

from fastapi import APIRouter, Depends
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

_TASKS: dict[str, asyncio.Task] = {}  # run id → its orchestrator
_LIVE: dict[str, dict[str, Any]] = {}  # run id → the run being executed (saved after each change)
_GATES: dict[str, asyncio.Future] = {}  # run id → the user's answer to an approval request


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
    web_search: bool = False
    read_only: bool = False
    approval: bool = False  # wait for the user's approval before each of its turns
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


def validate(body: SystemIn) -> dict[str, Any]:
    """The design as stored; 400 with what is wrong."""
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
    agents = []
    for a in body.agents:
        d = a.model_dump()
        d["skills"] = list(dict.fromkeys(s for s in d["skills"] if s.endswith("SKILL.md")))
        agents.append(d)
    return {"name": body.name.strip(), "description": body.description.strip(), "agents": agents, "edges": edges,
            "entry": entry, "limits": body.limits.model_dump()}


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
                   "check and combine their answers into the final answer.", 260, 40),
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
    return {k: run.get(k) for k in ("id", "system_id", "name", "task", "status", "created", "finished", "turns", "error")}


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
               "waiting": None}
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


class Orchestrator:
    def __init__(self, ctx: Any, run: dict[str, Any]):
        self.ctx = ctx
        self.run = run
        self.sys = run["system"]
        self.agents = {a["id"]: a for a in self.sys["agents"]}
        self.folder = Path(run["folder"])
        self.sessions: dict[str, str] = {}
        self.jobs: set[str] = set()
        self.skills = self._skills()

    # -- the design as each agent sees it
    def _links(self, aid: str, kind: str, out: bool = True) -> list[dict[str, Any]]:
        return [e for e in self.sys["edges"] if e["kind"] == kind and e["source" if out else "target"] == aid]

    def _skills(self) -> dict[str, dict[str, Any]]:
        """SKILL.md path → {name, description, path} of the skills the agents were given (those that still exist)."""
        from . import skills as sk

        wanted = {p for a in self.sys["agents"] for p in a.get("skills") or []}
        out: dict[str, dict[str, Any]] = {}
        for p in wanted:
            f = Path(p)
            if not f.is_file():
                continue
            try:
                meta = sk._frontmatter(f.read_text("utf-8", "replace")[:4000])
            except OSError:
                continue
            out[p] = {"name": meta.get("name") or f.parent.name, "description": meta.get("description", "")[:400], "path": p}
        return out

    def _who(self, aid: str) -> str:
        a = self.agents[aid]
        return f"{a['name']} ({aid})"

    def brief(self, aid: str) -> str:
        a = self.agents[aid]
        s = self.sys
        parts = [f"You are {a['name']} (id {aid}), one agent of the agent system \"{s['name']}\", a team of agents the "
                 "user designed to work on their tasks together" + (f": {s['description']}" if s.get("description") else ".")]
        if a.get("role"):
            parts.append(f"Your role: {a['role']}")
        if a.get("instructions"):
            parts.append(f"Your instructions:\n{a['instructions']}")
        team = []
        for o in self.sys["agents"]:
            where = "this server" if o.get("machine", "local") == "local" else f"the machine {o['machine']}"
            team.append(f"- {o['name']} (id {o['id']}){' — ' + o['role'] if o.get('role') else ''}; works on {where}"
                        + (" (you)" if o["id"] == aid else ""))
        parts.append("The team:\n" + "\n".join(team))
        rel = []
        for kind, verb in (("delegate", "You may delegate tasks to"), ("handoff", "You may hand the work off to")):
            ls = self._links(aid, kind)
            if ls:
                rel.append(f"{verb}: " + "; ".join(self._who(e["target"]) + (f" — {e['note']}" if e.get("note") else "") for e in ls) + ".")
        revs = self._links(aid, "review")
        if revs:
            rel.append("Your final answers are reviewed by " + ", ".join(self._who(e["target"]) for e in revs)
                       + ": they may send them back with feedback.")
        mine = self._links(aid, "review", out=False)
        if mine:
            rel.append("You review the final answers of " + ", ".join(self._who(e["source"]) for e in mine) + ".")
        parts.append("\n".join(rel) if rel else "You work alone: you cannot delegate or hand off.")
        parts.append(f"SHARED FOLDER: {self.folder} is the working folder of every agent of this run (your current folder "
                     "on this server). Put the files you produce there and name them by path in your answers; read the "
                     "files the others put there. Answers between agents are passed as text, so keep them complete but "
                     "to the point.")
        mine_skills = [self.skills[p] for p in a.get("skills") or [] if p in self.skills]
        if mine_skills:
            parts.append("SKILLS given to you for your role. Each entry is: name: description — path of its SKILL.md. When "
                         "the task matches a skill, read its SKILL.md first and follow it (paths in it are relative to the "
                         "skill's folder):\n" + "\n".join(f"- {x['name']}: {x['description'] or '(no description)'} — {x['path']}"
                                                          for x in mine_skills))
        if a.get("read_only"):
            parts.append("You are READ ONLY: do not create, modify or delete files, and run only commands that change nothing.")
        parts.append(self._protocol(aid))
        return "\n\n".join(parts)

    def _protocol(self, aid: str) -> str:
        ways = []
        if self._links(aid, "delegate"):
            ways.append('- delegate (you get their answers back in your next turn, then you go on; several at once work in '
                        'parallel): {"delegate": [{"to": "<agent id>", "task": "<the task, with everything they need to know>"}]}')
        if self._links(aid, "handoff"):
            ways.append('- hand off (you stop; their final answer is the result): {"handoff": {"to": "<agent id>", '
                        '"message": "<what they must do, with what you did and found>"}}')
        out = []
        if ways:
            out.append("TO WORK WITH THE OTHERS, end your answer with ONE block like this, on lines of its own:\n```waw-route\n"
                       "<JSON>\n```\nwhere <JSON> is one of:\n" + "\n".join(ways) + "\nWithout such a block, your answer is final: "
                       "it goes back to whoever gave you the task.")
        else:
            out.append("Your answer is final: it goes back to whoever gave you the task.")
        if self._links(aid, "review", out=False):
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

    async def _gate(self, aid: str, kind: str, message: str) -> str:
        """Waits for the user's approval of the agent's next turn: the note they added (or Stop)."""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        _GATES[self.run["id"]] = fut
        self.run["status"] = "waiting"
        self.run["waiting"] = {"agent": aid, "kind": kind, "message": message[:4000], "since": _now()}
        self.save()
        try:
            ok, note = await fut
        finally:
            _GATES.pop(self.run["id"], None)
            self.run["waiting"] = None
            self.run["status"] = "running"
            self.save()
        if not ok:
            raise Stop("cancelled", f"you stopped the run before {self._who(aid)}'s turn" + (f": {note}" if note else ""))
        return note

    async def _session(self, aid: str) -> str:
        from .models import AgentSession
        from .sessions import ModelChoiceIn, SessionService

        if aid in self.sessions:
            return self.sessions[aid]
        a = self.agents[aid]
        sess = await SessionService(self.ctx).session_for_model(
            None, ModelChoiceIn(provider=a.get("provider"), model=a.get("model"), variant=a.get("variant")),
            f"{self.sys['name']} · {a['name']}")
        with self.ctx.db.write() as s:
            row = s.get(AgentSession, sess.id)
            if row is not None:
                row.origin = ORIGIN
        self.sessions[aid] = sess.id
        self.run.setdefault("sessions", {})[aid] = sess.id
        return sess.id

    async def _context(self, aid: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        a = self.agents[aid]
        context: dict[str, Any] = {"_cwd": str(self.folder), "_skill_list": [p for p in a.get("skills") or [] if p in self.skills]}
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
            raise Stop("failed", f"{self._who(aid)} cannot work on the machine {machine}: {exc.message}")
        drive = {**extra["drive"], "cwd": str(self.folder)}
        context |= {"_path": extra.get("_path") or [], "_network": True, "_writable": extra.get("_writable") or []}
        return context, drive

    async def turn(self, aid: str, kind: str, source: str | None, message: str) -> tuple[str, dict[str, Any] | None]:
        """One turn of agent `aid` given `message`: (its answer without the route block, the route)."""
        if self.run["turns"] >= self.sys["limits"]["max_turns"]:
            raise Stop("failed", f"the run reached its limit of {self.sys['limits']['max_turns']} turns")
        self.run["turns"] += 1
        st = self._step(agent=aid, kind=kind, source=source, message=message[:20000])
        a = self.agents[aid]
        if a.get("approval"):
            st["status"] = "waiting"
            self.save()
            note = await self._gate(aid, kind, message)
            if note:
                message += f"\n\nNote from the user, who approved this turn: {note}"
        context, drive = await self._context(aid)
        who = self._who(source) if source in self.agents else ""
        heads = {"task": "The user's task:", "delegated": f"A task delegated to you by {who}:",
                 "handoff": f"Work handed off to you by {who}:", "results": "The answers to your delegations:",
                 "review": f"Review this final answer of {who}:", "revise": f"Review feedback from {who} on your answer: revise it.",
                 "fix": "Your last answer's route could not be followed:"}
        body = f"{heads.get(kind, 'Message:')}\n{message}"
        if drive is not None:
            from . import machine_chat

            prompt = machine_chat.build_prompt(drive=drive, question=body, prior=None, extra=self.brief(aid))
        else:
            prompt = (self.brief(aid) + "\n\nYou run on the user's server; run what you need there directly.\n\nUser message:\n"
                      + body + "\n\nInstructions: do your part of the work as your role and instructions say, then answer "
                      "in Markdown (what you did, what you found, the paths of the files you produced).")
        sid = await self._session(aid)
        text, job_id = await self._run_job(sid, prompt, context, st)
        clean, route, err = parse_route(text)
        st.update(status="completed", ended=_now(), text=clean[:60000], route=route, error=err)
        self.save()
        return clean, route if err is None else {"_error": err}

    async def _run_job(self, sid: str, prompt: str, context: dict[str, Any], st: dict[str, Any]) -> tuple[str, str]:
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
            raise Stop("failed", f"{self._who(st['agent'])}'s turn took more than {TURN_TIMEOUT // 3600} hours")
        finally:
            self.jobs.discard(job_id)
        if status != "completed":
            st.update(status=status, ended=_now(), error=msg or status, text=text[:60000])
            self.save()
            raise Stop("cancelled" if status == "cancelled" else "failed",
                       f"{self._who(st['agent'])}'s turn {'was cancelled' if status == 'cancelled' else 'failed'}" + (f": {msg}" if msg else ""))
        return text, job_id

    # -- the flow
    async def activate(self, aid: str, kind: str, source: str | None, message: str) -> str:
        """Agent `aid` works on `message` until it has a final answer (after its delegations, handoffs and reviews)."""
        text, route = await self.turn(aid, kind, source, message)
        fixes = 0
        while True:
            problem = None
            if route and "_error" in route:
                problem = route["_error"]
            elif route and route.get("delegate") is not None:
                tasks = route["delegate"] if isinstance(route["delegate"], list) else [route["delegate"]]
                allowed = {e["target"] for e in self._links(aid, "delegate")}
                bad = [t for t in tasks if not isinstance(t, dict) or t.get("to") not in allowed or not str(t.get("task") or "").strip()]
                if not tasks or bad:
                    problem = ("each delegation needs a \"to\" among " + (", ".join(sorted(allowed)) or "(none: you cannot delegate)")
                               + " and a non-empty \"task\"")
                else:
                    answers = await asyncio.gather(*(self.activate(t["to"], "delegated", aid, str(t["task"])) for t in tasks))
                    msg = "\n\n".join(f"## From {self._who(t['to'])} (task: {str(t['task'])[:300]})\n{ans}" for t, ans in zip(tasks, answers))
                    text, route = await self.turn(aid, "results", None, msg)
                    continue
            elif route and route.get("handoff") is not None:
                h = route["handoff"]
                allowed = {e["target"] for e in self._links(aid, "handoff")}
                if not isinstance(h, dict) or h.get("to") not in allowed:
                    problem = "a handoff needs a \"to\" among " + (", ".join(sorted(allowed)) or "(none: you cannot hand off)")
                else:
                    note = str(h.get("message") or "").strip()
                    return await self.activate(h["to"], "handoff", aid, (note + "\n\n" if note else "") + f"What {self._who(aid)} said:\n{text}")
            if problem:
                fixes += 1
                if fixes > 2:
                    raise Stop("failed", f"{self._who(aid)} kept asking for a route that cannot be followed: {problem}")
                text, route = await self.turn(aid, "fix", None, f"{problem}. Answer again: fix the block, or give your final answer without one.")
                continue
            # a final answer: its reviews
            revised = False
            for e in self._links(aid, "review"):
                for _ in range(self.sys["limits"]["max_rounds"]):
                    rtext, rroute = await self.turn(e["target"], "review", aid, text)
                    verdict = str((rroute or {}).get("verdict") or "approve").lower()
                    if verdict != "revise":
                        break
                    feedback = str((rroute or {}).get("feedback") or rtext)
                    text, route = await self.turn(aid, "revise", e["target"], feedback)
                    if route and (route.get("delegate") is not None or route.get("handoff") is not None or "_error" in route):
                        revised = True
                        break
                if revised:
                    break
            if revised:
                continue
            return text

    async def execute(self) -> None:
        run = self.run
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            result = await self.activate(self.sys["entry"], "task", None, run["task"])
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
            run.update(finished=_now(), waiting=None)
            self.save()
            _LIVE.pop(run["id"], None)
            _TASKS.pop(run["id"], None)


def start_run(ctx: Any, sid: str, task: str) -> dict[str, Any]:
    s = system(ctx, sid)
    if not s["agents"] or not s.get("entry"):
        raise bad_request("the system has no agents", "EMPTY_SYSTEM")
    if ctx.jobs is None or ctx.providers is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "agents are not available")
    machines = {a.get("machine") or "local" for a in s["agents"]} - {"local"}
    for m in machines:
        from . import machine_chat

        machine_chat._machine(ctx, m)  # 404 / 400 now rather than in the middle of the run
    for a in s["agents"]:
        if a.get("provider"):
            if a["provider"] not in ctx.providers.adapters:
                raise bad_request(f"{a['name']}: unknown agent {a['provider']!r}", "UNKNOWN_PROVIDER")
    rid = new_id()
    folder = Path(ctx.settings.state_dir) / "agent-systems" / "runs" / rid
    run = {"id": rid, "system_id": sid, "name": s["name"], "system": s, "task": task, "status": "running", "created": _now(),
           "finished": None, "turns": 0, "steps": [], "result": None, "error": None, "waiting": None, "folder": str(folder),
           "sessions": {}}
    _LIVE[rid] = run
    _save_run(ctx, run)
    _TASKS[rid] = asyncio.get_running_loop().create_task(Orchestrator(ctx, run).execute())
    return run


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


@router.get("/agent-systems")
def list_systems(ctx: AppContext = Depends(require_auth)):
    rows = sorted(({"id": k, "name": v["name"], "description": v.get("description", ""), "agents": len(v["agents"]),
                    "updated": v.get("updated")} for k, v in systems(ctx).items()), key=lambda r: r["updated"] or "", reverse=True)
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
    return system(ctx, sid)


@router.put("/agent-systems/{sid}")
def put_system(sid: str, body: SystemIn, ctx: AppContext = Depends(require_auth_mutating)):
    old = system(ctx, sid)
    s = validate(body) | {"id": sid, "created": old.get("created"), "updated": _now()}
    _save_system(ctx, sid, s)
    return s


@router.delete("/agent-systems/{sid}")
def delete_system(sid: str, ctx: AppContext = Depends(require_auth_mutating)):
    system(ctx, sid)
    if any(r.get("system_id") == sid and r["id"] in _TASKS for r in _index(ctx)):
        raise ApiError(409, "RUN_IN_PROGRESS", "a run of this system is in progress: stop it first")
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
    fut = _GATES.get(rid)
    if fut is None or fut.done():
        raise ApiError(409, "NOT_WAITING", "the run is not waiting for your approval")
    fut.set_result((body.approve, body.note.strip()))
    return {"ok": True}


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


@router.get("/agent-systems-options")
async def options(ctx: AppContext = Depends(require_auth)):
    """What the designer offers: the agents (providers available here) and the skills of the window's folders."""
    from . import skills as sk

    assert ctx.jobs is not None and ctx.providers is not None
    found = sk.discover(ctx.jobs.skill_folders(ctx.workspace_root, None, {}))
    caps = await ctx.providers.summary()
    return {"skills": [{"name": s["name"], "description": s["description"], "path": s["path"], "folder": s["folder"]} for s in found],
            "providers": [n for n, c in caps.items() if c.get("available")], "default_provider": ctx.providers.default_provider()}
