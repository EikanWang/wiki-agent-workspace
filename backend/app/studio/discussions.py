"""Text workflows as discussion answerers. Select a definition, pin its latest frozen revision per question."""

import asyncio
from dataclasses import dataclass

from sqlalchemy import select

from ..errors import ApiError, bad_request
from ..kv import kv_put
from ..models import WfCharge, WfOperation, WfTransition
from . import release, runs, service

LIVE_HINT = "Enable Live model calls in Agent Studio → Runs & history → Launch."


@dataclass(frozen=True)
class Choice:
    workspace: str
    project: str
    definition: str
    revision: str
    name: str
    evidence: bool

    @property
    def id(self):
        return f"studio:{self.workspace}:{self.definition}"


def choices(db, workspace):
    out = []
    for project in service.list_projects(db, service.OWNER):
        if "run" not in project["capabilities"]:
            continue
        pid = project["project"]
        candidates = []
        for item in service.catalog(db, service.OWNER, pid, kind="workflow"):
            if not item["revisions"]:
                continue
            rev = item["revisions"][-1]["revision"]
            body = service.get_revision(db, service.OWNER, rev)["body"]
            ports = {d["input"]: d["type"] for d in body["data"].values() if "input" in d}
            if ports not in ({"question": "Text"}, {"question": "Text", "evidence": "Text"}):
                continue
            ends = [n.get("handler") for n in body["nodes"].values() if n["kind"] == "end"]
            if not ends or not set(ends) <= {"core.text-end@1", *release.DOCUMENT_ENDS}:
                continue
            candidates.append(Choice(workspace, pid, item["definition"], rev, item["name"], "evidence" in ports))
        # Prefer the project-named entry point over its subflows.
        out.extend([c for c in candidates if c.name.casefold() == project["name"].casefold()] or candidates)
    return out


def resolve(ctx, sid):
    from .routes import _host

    host = _host(ctx, sid.split(":")[1])
    for choice in host.session.read(choices, host.path.stem):
        if choice.id == sid:
            # Report an unavailable model before saving the question or collecting context.
            release, _ = runs._release(host, choice.revision)
            problems = runs.live_problems(host.engine.releases[release])
            if problems:
                problem = problems[0]
                raise bad_request(LIVE_HINT if problem['code'] == 'live_off' else problem['message'], problem['code'])
            return host, choice
    raise bad_request("This Studio workflow is no longer available. Choose another answerer.", "WORKFLOW_UNAVAILABLE")


def progress(host, rid, name):
    """Include nested invocations and repeated steps in the root's activation order."""
    with host.db.read() as db:
        steps = db.execute(select(WfCharge.node, WfOperation.status, WfTransition.outcome)
                           .select_from(WfCharge).outerjoin(WfOperation, WfOperation.op_id == WfCharge.op_id)
                           .outerjoin(WfTransition, (WfTransition.op_id == WfCharge.op_id) & (WfTransition.kind == 'node'))
                           .where(WfCharge.root_id == rid).order_by(WfCharge.charged_at)).all()
    count = f"step {len(steps)} of at most {service.DEFAULT_BUDGET}" if steps else "starting"
    lines = [f"**▣ {name}** is working on it — {count}. Open the run above to follow each agent.", ""]
    for node, status, outcome in steps[-12:]:
        mark, state = {"done": ("✓", outcome or "completed"), "failed": ("✗", "failed")}.get(status, ("…", "working"))
        lines.append(f"- {mark} {node.replace('/', ' › ')} — {state}")
    return '\n'.join(lines)


async def drive_with_progress(host, rid, name, emit):
    previous = None
    task = asyncio.create_task(runs.drive(host, rid))
    try:
        while True:
            text = await asyncio.to_thread(progress, host, rid, name)
            if previous != text:
                emit('delta', {'part_id': 'studio', 'text': text, 'replace': True})
                previous = text
            if task.done():
                return await task
            await asyncio.wait({task}, timeout=0.5)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def answer(ctx, selected, *, question, evidence, format_answer, session_id, thread_id, message_id, context):
    host, choice = selected
    stopped = False
    rid = None
    cancelled = ("cancelled", "", "CANCELLED", "Workflow stopped")

    def freeze(db, evidence):
        values = {"question": question, "evidence": evidence} if choice.evidence else {
            "question": f"{question}\n\nDiscussion context:\n{evidence}"}
        return {port: service.freeze_input(db, service.OWNER, {
            "project": choice.project, "port": port, "type": "Text", "value": value, "origin": "message",
            "requestId": f"discussion-{message_id}-{port}",
        })["inputVersion"] for port, value in values.items()}

    async def runner(emit):
        nonlocal rid
        if stopped:
            return cancelled
        try:
            emit("notice", {"message": "Looking up supporting sources…"})
            excerpts, sources = await asyncio.to_thread(evidence)
            if stopped:
                return cancelled
            inputs = await asyncio.to_thread(host.session.write, freeze, excerpts)
            if stopped:
                return cancelled
            launched = await asyncio.to_thread(runs.launch, host, service.OWNER, {
                "project": choice.project, "revision": choice.revision, "inputs": inputs,
                "requestId": f"discussion-{message_id}",
            })
            rid = launched["run"]
            if stopped:
                await asyncio.to_thread(runs.cancel, host, service.OWNER, rid)
                return cancelled
            mapping = {"system_id": choice.id, "run_id": rid}
            kv_put(ctx, f"agent_system_thread:{thread_id}", mapping)
            emit("agent_system", {**mapping, "name": choice.name})
            await drive_with_progress(host, rid, choice.name, emit)
            result = await asyncio.to_thread(runs.get_run, host, service.OWNER, rid)
            if stopped or result["status"] == "cancelled":
                return cancelled
            if result["status"] not in runs.TERMINAL:
                await asyncio.to_thread(runs.cancel, host, service.OWNER, rid)
                return "failed", "", "WORKFLOW_WAIT", "This workflow needs interaction. Launch it in Agent Studio."
            if result["status"] == "completed":
                text = ((result.get("outputs") or {}).get("outputs") or {}).get("text")
                if isinstance(text, dict) and "mediaType" in text and "text" in text:
                    from .impls.core import document_answer
                    text = document_answer(text)
                if isinstance(text, str) and text.strip():
                    return "completed", format_answer(text, sources, choice.workspace, rid), None, None
            reason = result.get("error") or result.get("exitReason") or "no text answer"
            return "failed", "", "WORKFLOW_FAILED", f"{choice.name}: {reason}. See Runs & history in Agent Studio."
        except ApiError as exc:
            if exc.code == "live_off":
                return "failed", "", exc.code, LIVE_HINT
            return "failed", "", exc.code, exc.message

    def stop():
        nonlocal stopped
        stopped = True
        if rid:
            runs.cancel(host, service.OWNER, rid)

    return ctx.jobs.enqueue_external(session_id=session_id, thread_id=thread_id, prompt=question,
                                     context={**context, "agent_system": choice.id}, agent_message_id=message_id,
                                     kind="agentsys-answer", runner=runner, cancel=stop)
