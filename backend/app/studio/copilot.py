"""The Designer's Copilot: a conversation with one of this host's agent CLIs about the workflow open in a Designer
(a root workflow or a child opened with Edit child), which designs it from the author's plain words or changes any
part of it — data, Agents, actions, control flow, Waits, the End — and the project Agents it uses.

- **Opt-in.** A thread names the provider and model the author chose (`create_thread`); nothing is called before.
  Every call is refused unless the host allows live models (`[workflows] live_models`) and enables that provider
  (`hostcli.problems`), like a live Agent. Nothing here changes a setting.
- **Isolation.** Each turn is a fresh session of the CLI in an empty scratch folder under
  `<state dir>/workflow-sandbox/`, started read-only (`HostAgentModel._turn`): the CLI never sees or writes the store,
  the project or the repository. Its context is the prompt only: the conversation so far (the store keeps it, so a
  follow-up, a reload or a restart continues it), the working copy the author is looking at, the selection, the
  project's Agents and the capabilities of the release.
- **Discuss / propose.** A `discuss` turn answers in prose and asks about what is unclear. A `propose` turn returns
  a design: the whole workflow body (schema 4, its Agent nodes naming project Agents by name, `agent:<Name>`) and the
  Agents to create or change. The server realises it in a transaction it rolls back (the Agents made, the handlers
  resolved, the whole graph validated with the release's own validator) and, while it has errors, asks the CLI again
  with them (at most `REPAIRS` times). The proposal keeps the base it was made from, the diff, the diagnostics, the
  callers of this workflow whose call no longer fits, and the other workflows that use a changed Agent.
- **Apply.** Only the author applies a proposal (`apply`): refused when the working copy changed since
  (`stale_proposal`), when an Agent it changes has a newer revision (`stale_revision`) or when it has errors. The new
  and changed Agents are frozen as new revisions (never an edit of a frozen one) and the resolved body is returned for
  the Designer to put into its working copy as one undoable change. Nothing is saved, frozen or run for the workflow.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from ..workflows.native import grammar
from . import quickagent, release, service
from .service import bad, conflict, definition, loads, missing, rejected

log = logging.getLogger(__name__)

MODES = ("discuss", "propose")
TEXT_LIMIT = 8000
HISTORY = 24  # earlier messages in a prompt
REPAIRS = 2  # how often an invalid design is sent back with its diagnostics
AGENT_LIMIT = 12
TIMEOUT = 300.0
# the messages a turn of this process is answering now: a pending message not in it was interrupted (a restart)
RUNNING: set[str] = set()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- availability
def availability(ctx: Any) -> dict[str, Any]:
    """Whether the Copilot can answer on this host, and with which agent CLIs (what each may do in its session)."""
    from .impls import hostcli

    live, providers = hostcli.live_on(ctx), hostcli.enabled(ctx)
    reason = None
    if not live:
        reason = ("live model calls are off on this host ([workflows] live_models = false): the Copilot answers through "
                  "one of the host's agent CLIs, so it is unavailable until the host's settings allow it")
    elif not providers:
        reason = "this host enables no agent CLI"
    return {"available": live and bool(providers), "live": live, "providers": providers, "reason": reason,
            "behaviour": {p: hostcli.behaviour(p) for p in providers}}


def _refusal(provider: str) -> list[dict[str, Any]]:
    from .impls import hostcli

    return hostcli.problems({"provider": provider}, "")


# --------------------------------------------------------------------------- threads and messages
def _thread(db, actor: str, thread_id: str, cap: str = "read"):
    row = db.execute("SELECT * FROM copilot_thread WHERE thread_id=?", (thread_id,)).fetchone()
    if row is None:
        raise missing("Copilot conversation not found")
    service.require_cap(db, actor, row["project_id"], cap)
    from . import access
    access.require_visible(db, actor, row["project_id"], row["def_id"])
    return row


def _message_view(row) -> dict[str, Any]:
    out = {"message": row["msg_id"], "seq": row["seq"], "role": row["role"], "mode": row["mode"], "text": row["text"],
           "target": row["target"], "status": row["status"], "error": row["error"], "meta": loads(row["meta"]),
           "proposal": loads(row["proposal"]), "proposalStatus": row["proposal_status"]}
    if out["status"] == "pending" and row["msg_id"] not in RUNNING:
        out |= {"status": "failed", "error": "the answer was interrupted (the server restarted): send it again"}
    return out


def thread_view(db, actor: str, thread_id: str) -> dict[str, Any]:
    t = _thread(db, actor, thread_id)
    msgs = [_message_view(r) for r in db.execute("SELECT * FROM copilot_message WHERE thread_id=? ORDER BY seq",
                                                 (thread_id,))]
    return {"thread": t["thread_id"], "project": t["project_id"], "workflow": t["def_id"], "title": t["title"],
            "provider": t["provider"], "model": t["model"], "messages": msgs}


def list_threads(db, actor: str, def_id: str) -> dict[str, Any]:
    d = definition(db, def_id)
    service.require_cap(db, actor, d["project_id"], "read")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)
    rows = db.execute("SELECT t.*, (SELECT count(*) FROM copilot_message m WHERE m.thread_id=t.thread_id) AS n "
                      "FROM copilot_thread t WHERE def_id=? AND created_by=? ORDER BY updated_seq DESC", (def_id, actor))
    return {"workflow": def_id, "threads": [{"thread": r["thread_id"], "title": r["title"], "provider": r["provider"],
                                             "model": r["model"], "messages": r["n"]} for r in rows]}


def create_thread(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """A new conversation about the workflow `workflow`, answered by the CLI the author chose ({provider, model})."""
    def_id = body.get("workflow")
    d = definition(db, def_id) if isinstance(def_id, str) else None
    if d is None or d["kind"] != "workflow":
        raise bad("workflow names a workflow definition", location="workflow")
    service.require_cap(db, actor, d["project_id"], "edit")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)
    provider, model = body.get("provider"), body.get("model") or ""
    if not isinstance(provider, str) or not provider:
        raise bad("choose the agent CLI that answers (provider)", location="provider")
    if not isinstance(model, str) or len(model) > 120 or any(c.isspace() for c in model):
        raise bad("model is a model identifier without spaces (empty: the provider's default)", location="model")
    probs = _refusal(provider)
    if probs:
        raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)

    def make():
        tid = "ct_" + service.new_id()[:14]
        seq = service.tick(db)
        db.execute("INSERT INTO copilot_thread(thread_id,project_id,def_id,title,provider,model,created_by,created_seq,"
                   "updated_seq) VALUES(?,?,?,?,?,?,?,?,?)",
                   (tid, d["project_id"], def_id, f"Copilot · {d['name']}", provider, model, actor, seq, seq))
        return thread_view(db, actor, tid)
    return service.receipt(db, actor, "copilot.thread:" + def_id, body.get("requestId"), service.strip_key(body), make)


def _body_of(x: Any) -> dict[str, Any]:
    if x is None:
        return service.empty_body("workflow")
    if not isinstance(x, dict) or len(service.canonical(x)) > service.DRAFT_LIMIT:
        raise bad("workflow is the working copy's body (an object)", location="workflow")
    return {k: v for k, v in x.items() if k not in ("id", "revision", "title")}


def add_turn(db, actor: str, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The author's message and the Copilot's pending answer. `workflow` is the working copy the author looks at (the
    base of a proposal), `target` the selected node path or `data:<id>` (none: the whole workflow)."""
    t = _thread(db, actor, thread_id, "edit")
    text, mode, target = body.get("text"), body.get("mode", "discuss"), body.get("target")
    if mode not in MODES:
        raise bad("mode is discuss or propose", location="mode")
    if not isinstance(text, str) or not text.strip():
        if mode == "discuss":
            raise bad("write a message", location="text")
        text = ""
    if len(text) > TEXT_LIMIT:
        raise bad(f"a message has at most {TEXT_LIMIT} characters", location="text")
    if target is not None and not (isinstance(target, str) and 0 < len(target) <= 300):
        raise bad("target is a node path or data:<id>", location="target")
    base = _body_of(body.get("workflow"))
    if db.execute("SELECT 1 FROM copilot_message WHERE thread_id=? AND status='pending'", (thread_id,)).fetchone() \
            and any(r[0] in RUNNING for r in db.execute("SELECT msg_id FROM copilot_message WHERE thread_id=? AND "
                                                        "status='pending'", (thread_id,))):
        raise conflict("the Copilot is still answering the last message", "copilot_busy")
    probs = _refusal(t["provider"])
    if probs:
        raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)

    def make():
        n = db.execute("SELECT coalesce(max(seq),0) FROM copilot_message WHERE thread_id=?", (thread_id,)).fetchone()[0]
        seq = service.tick(db)
        ids = []
        for i, (role, txt, status) in enumerate((("author", text.strip(), "done"), ("copilot", "", "pending"))):
            mid = "cm_" + service.new_id()[:14]
            meta = {"base": base} if role == "copilot" else {}
            db.execute("INSERT INTO copilot_message(msg_id,thread_id,seq,role,mode,text,target,status,meta,created_seq) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (mid, thread_id, n + 1 + i, role, mode, txt, target, status,
                                                       service.canonical(meta), seq))
            ids.append(mid)
        db.execute("UPDATE copilot_thread SET updated_seq=? WHERE thread_id=?", (seq, thread_id))
        return {"thread": thread_id, "author": ids[0], "answer": ids[1]}
    return service.receipt(db, actor, "copilot.turn:" + thread_id, body.get("requestId"),
                           {**service.strip_key(body), "workflow": service.digest_of(base)}, make)


def _finish(db, msg_id: str, status: str, text: str, error: str | None, proposal: Any, meta: dict[str, Any]) -> None:
    row = db.execute("SELECT meta, thread_id FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None:
        return
    m = dict(loads(row["meta"]) or {}, **meta)
    db.execute("UPDATE copilot_message SET status=?, text=?, error=?, proposal=?, proposal_status=?, meta=? WHERE msg_id=?",
               (status, text, error, service.canonical(proposal) if proposal is not None else None,
                "open" if proposal is not None else None, service.canonical(m), msg_id))
    db.execute("UPDATE copilot_thread SET updated_seq=? WHERE thread_id=?", (service.tick(db), row["thread_id"]))


# --------------------------------------------------------------------------- the prompt
GUIDE = """You are the Copilot of Agent Studio's Designer. The author describes in their own words what they want an
automated workflow to do. They need not know any of Studio's terms (nodes, ports, handlers, data, JSON): never ask
them for those. You translate their words into a design that works, discuss what is ambiguous in plain language, and
remember what they told you earlier in this conversation (it is below).

What a workflow here can and cannot do — say so plainly whenever it matters:
- It runs Agents. Each Agent is one model call with written instructions. It sees only the data the workflow passes
  it and answers with typed outputs. Agents have NO tools: they cannot search, browse, open files, read a wiki or a
  repository, or remember earlier runs. Whatever they need (documents, excerpts, page texts, a ticket) must be an
  input of the workflow that the person running it pastes in. Never claim that the workflow finds, searches or
  retrieves anything itself; when the author asks for that, explain that the documents are supplied as an input
  when the workflow is run, and design that input.
- It can route on an Agent's yes/no output (a Branch), repeat a few steps until a check passes (one Loop with a
  maximum number of rounds), wait for a person (core.approval@1: approved/refused/timeout; core.clarify@1: a question
  answered), call another workflow of the project, and return its result (one End).
- It never runs by itself: the author reviews what you propose, applies it to the draft, then freezes and runs it.
"""

DISCUSS = """MODE: discuss. Talk with the author; do not produce a design. Answer their message, point out what is
unclear, impossible (see the limits above) or missing, and ask at most 3 short, plain questions. When their request is
clear enough to design, say what you would build and set "ready" to true.
Answer with exactly one JSON object and nothing else:
{"reply": "<your answer in plain language: no JSON, no Studio jargon>", "questions": ["<an open question>"],
 "ready": true|false}
"""

PROPOSE = """MODE: propose. Produce the design now: the complete workflow as it must be after this change (never a
fragment), and every Agent it needs. Where something is still unclear, make a sensible assumption and list it.
Answer with exactly one JSON object and nothing else:
{"reply": "<what you designed in plain language: the steps, who checks what, what the author gets back, what they
  must supply when running it>",
 "assumptions": ["<an assumption you made>"],
 "design": {"agents": [<Agent>...], "workflow": <Workflow>}}
Only when there is nothing you can design at all, answer {"reply": "...", "questions": ["..."]} without "design".

<Agent>: an Agent to create, or a project Agent to change (same name):
  {"name": "<1-80 letters, digits, spaces>", "instructions": "<what it does, as you would brief a colleague>",
   "interface": {"inputs": {"<port>": "<Type>"}, "outputs": {"<port>": "<Type>"},
                 "outcomes": {"<outcome>": ["<output port written by it>"]}}}
  List only Agents you create or change; a project Agent used as it is needs no entry. For a change you may leave
  out "interface" (it stays). Ports and outcomes are identifiers (letters, digits, _). An optional input port is
  {"type": "<Type>", "required": false}.

<Workflow>: the native graph, schema 4:
  {"schemaVersion": 4, "registry": "studio@1", "entry": "<first node id>", "returns": ["completed"],
   "data": {"<data id>": {"type": "<Type>", "input": "<run input name>"} | {"type": "<Type>"} | {"type": "<Type>", "literal": <value>}},
   "nodes": {"<node id>": <node>}}
  Every data record has exactly one producer: a run input ("input"), a literal, or one output port of one node.
  Node ids and data ids are identifiers. Every node writes at least one output; there is exactly one End.
  Nodes:
    agent    {"kind": "agent", "handler": "agent:<Agent name>", "in": {"<input port>": "<data id>"},
              "out": {"<output port>": "<data id>"}, "next": {"<outcome>": {"node": "<node id>"}}}
             in/out/next use exactly the Agent's ports and outcomes. A handler "agent.<id>" (no colon) pins an
             older revision of a project Agent: keep it as it is, or name the Agent to use its latest revision.
    end      {"kind": "end", "handler": "<an End below>", "in": {"<port>": "<data id>"}, "out": {"<port>": "<data id>"}}
             core.project@1 returns any ports: each "out" port returns the "in" port of the same name, so in and
             out have the same port names, out to new data ids of the same types.
    branch   {"kind": "branch", "in": {"selector": "<Boolean data id>"}, "out": {"selected": "<Text data id>"},
              "next": {"true": {"node": "<id>"}, "false": {"node": "<id>"}}}
    wait     {"kind": "wait", "handler": "<a Wait below>", "in": {...}, "out": {...}, "next": {"<outcome>": {"node": "<id>"}}}
    workflowAgent {"kind": "workflowAgent", "workflow": {"id": "<definition>", "revision": <n>}, "in": {...},
              "out": {...}, "next": {"completed": {"node": "<id>"}}}   (a call of a callable workflow below)
    loop     {"kind": "loop", "entry": "<body node>", "maxIterations": <2-10>, "iteration": "<body data id of type Iteration>",
              "slots": {}, "data": {<the body's own data>}, "nodes": {<the body's nodes>},
              "publish": {"<exit>": {"<result port>": "<body data id>"}}, "out": {"<result port>": "<outer data id>",
              "reason": "<outer ExitReason data id>"}, "next": {"<exit>": "<outer node id>"}}
             Inside a Loop a route is {"node": id}, {"repeat": "<body node>"} (next round) or {"exit": "<exit>"}.
             Only one Loop, at the top level, followed by the End. The body reads outer data directly.
  At the top level routes are {"node": id} only. Every outcome of every node is routed.
"""

EXAMPLE = {"agents": [
    {"name": "Writer", "instructions": "Write a short answer to the question from the notes only.",
     "interface": {"inputs": {"question": "Text", "notes": "Text"}, "outputs": {"answer": "Text"},
                   "outcomes": {"done": ["answer"]}}},
    {"name": "Reviewer", "instructions": "Check that every claim of the answer is in the notes.",
     "interface": {"inputs": {"answer": "Text", "notes": "Text"}, "outputs": {"verdict": "Text", "ok": "Boolean"},
                   "outcomes": {"done": ["verdict", "ok"]}}}],
    "workflow": {"schemaVersion": 4, "registry": "studio@1", "entry": "Write", "returns": ["completed"],
                 "data": {"question": {"type": "Text", "input": "question"}, "notes": {"type": "Text", "input": "notes"},
                          "answer": {"type": "Text"}, "verdict": {"type": "Text"}, "ok": {"type": "Boolean"},
                          "out_answer": {"type": "Text"}, "out_verdict": {"type": "Text"}},
                 "nodes": {"Write": {"kind": "agent", "handler": "agent:Writer",
                                     "in": {"question": "question", "notes": "notes"}, "out": {"answer": "answer"},
                                     "next": {"done": {"node": "Review"}}},
                           "Review": {"kind": "agent", "handler": "agent:Reviewer",
                                      "in": {"answer": "answer", "notes": "notes"},
                                      "out": {"verdict": "verdict", "ok": "ok"}, "next": {"done": {"node": "End"}}},
                           "End": {"kind": "end", "handler": "core.project@1",
                                   "in": {"answer": "answer", "verdict": "verdict"},
                                   "out": {"answer": "out_answer", "verdict": "out_verdict"}}}}}


def _short(x: Any, n: int = 2000) -> str:
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= n else s[:n] + "…"


def _agents(db, actor: str, project: str) -> list[dict[str, Any]]:
    from . import access
    hidden = access.hidden(db, actor, project)
    out = []
    for d in db.execute("SELECT * FROM definition WHERE project_id=? AND kind='agent' AND archived=0 ORDER BY created_seq",
                        (project,)):
        rev = quickagent._latest(db, d["def_id"])
        if rev is None or d["def_id"] in hidden:
            continue
        b = loads(rev["body"])
        out.append({"name": d["name"], "definition": d["def_id"], "revision": rev["rev_id"], "number": rev["number"],
                    "instructions": b.get("instructions") or "", "interface": b.get("interface") or {},
                    "live": quickagent.is_live_model(db, project, b.get("model"))})
    return out


def _capabilities(db, actor: str, project: str, def_id: str) -> dict[str, Any]:
    pal = service.palette(db, actor, project)
    hs = [{"handler": h["name"], "kind": h["kind"], "title": h["title"],
           "inputs": {p["name"]: p["type"] for p in h["inputs"]}, "outputs": {p["name"]: p["type"] for p in h["outputs"]},
           "outcomes": h["outcomes"]} for h in pal["handlers"] if h["kind"] in ("end", "wait")]
    calls = [c for c in pal.get("calls") or [] if c["id"] != def_id]
    return {"handlers": hs, "types": sorted(pal["types"]), "calls": calls}


def _history(db, thread_id: str, before: int) -> list[str]:
    rows = db.execute("SELECT * FROM copilot_message WHERE thread_id=? AND seq<? ORDER BY seq DESC LIMIT ?",
                      (thread_id, before, HISTORY)).fetchall()
    out = []
    for r in reversed(rows):
        if r["role"] == "author":
            out.append(f"AUTHOR ({r['mode']}{', about ' + r['target'] if r['target'] else ''}): {_short(r['text'])}")
        elif r["status"] == "done":
            p = loads(r["proposal"])
            line = f"COPILOT: {_short(r['text'])}"
            meta = loads(r["meta"]) or {}
            if meta.get("questions"):
                line += "\n  (asked: " + " | ".join(_short(q, 300) for q in meta["questions"]) + ")"
            if p is not None:
                line += f"\n  (proposed a design; the author {dict(open='has not applied it yet', applied='APPLIED it', discarded='discarded it').get(r['proposal_status'], '-')})"
            out.append(line)
        elif r["status"] == "failed":
            out.append("COPILOT: (no answer: " + _short(r["error"] or "", 300) + ")")
    return out


def build_prompt(db, actor: str, msg_id: str) -> tuple[str, dict[str, Any]]:
    """The prompt of the pending answer `msg_id` and what the turn needs (thread, base, mode)."""
    ans = db.execute("SELECT * FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    t = _thread(db, actor, ans["thread_id"])
    q = db.execute("SELECT * FROM copilot_message WHERE thread_id=? AND seq=?", (t["thread_id"], ans["seq"] - 1)).fetchone()
    d = definition(db, t["def_id"])
    project = db.execute("SELECT name FROM project WHERE project_id=?", (t["project_id"],)).fetchone()
    base = (loads(ans["meta"]) or {}).get("base") or service.empty_body("workflow")
    caps = _capabilities(db, actor, t["project_id"], t["def_id"])
    agents = _agents(db, actor, t["project_id"])
    # (a new project's starter is an End not yet configured: nothing is designed)
    empty = all(isinstance(n, dict) and n.get("kind") == "end" and not n.get("handler")
                for n in (base.get("nodes") or {}).values())
    parts = [GUIDE, DISCUSS if ans["mode"] == "discuss" else PROPOSE]
    if ans["mode"] == "propose":
        parts += ["Example of a complete design (a different task; follow its shape, not its content):",
                  json.dumps(EXAMPLE, ensure_ascii=False)]
    parts += ["", f"Project: {project[0] if project else t['project_id']}. Workflow: {d['name']}."]
    parts.append("Ends and Waits you may use: " + json.dumps(caps["handlers"], ensure_ascii=False))
    parts.append("Types: " + ", ".join(caps["types"]) + " (use Text for prose, Boolean for yes/no, Integer for counts).")
    if caps["calls"]:
        parts.append("Callable workflows of the project: " + json.dumps(caps["calls"], ensure_ascii=False))
    if agents:
        parts.append("Project Agents (reuse one by its name; change one by listing it with the same name): " + json.dumps(
            [{k: (_short(v, 600) if k == "instructions" else v) for k, v in a.items() if k in ("name", "instructions", "interface")}
             for a in agents], ensure_ascii=False))
    shown = _named(base, agents)
    parts.append("The workflow now: " + ("empty — nothing is designed yet; start from the author's words."
                                         if empty else json.dumps(shown, ensure_ascii=False)))
    if ans["target"]:
        tgt = ans["target"]
        if tgt.startswith("data:"):
            rec = (base.get("data") or {}).get(tgt[5:])
            parts.append(f"The author has selected the data {tgt[5:]}: {json.dumps(rec, ensure_ascii=False)}. Their "
                         "message is about it unless it says otherwise; keep the rest working.")
        else:
            node = _node_at(shown, tgt)
            parts.append(f"The author has selected the step {tgt}: {json.dumps(node, ensure_ascii=False)}. Their message "
                         "is about it unless it says otherwise; change what it needs around it so everything still fits.")
    hist = _history(db, t["thread_id"], q["seq"] if q else ans["seq"])
    if hist:
        parts += ["", "The conversation so far:", *hist]
    words = q["text"] if q is not None and q["text"] else (
        "Generate the design from our conversation so far." if ans["mode"] == "propose" else "")
    parts += ["", "The author's message:", words]
    return "\n".join(parts), {"thread": dict(t), "base": base, "mode": ans["mode"], "agents": agents,
                              "target": ans["target"]}


def _node_at(body: dict[str, Any], path: str) -> Any:
    nodes, node = body.get("nodes") or {}, None
    for part in path.split("/"):
        node = nodes.get(part) if isinstance(nodes, dict) else None
        nodes = (node or {}).get("nodes") if isinstance(node, dict) else None
    return node


def _named(body: dict[str, Any], agents: list[dict[str, Any]]) -> dict[str, Any]:
    """`body` with every Agent node that pins the latest revision of a project Agent naming it (`agent:<Name>`, as
    a design does); a node pinning an older revision keeps its `agent.<revision>` handler."""
    latest = {release.agent_handler_name(a["revision"]): a["name"] for a in agents}
    out = copy.deepcopy(body)
    for _, n in release.handler_refs(out):
        if n.get("kind") == "agent" and n.get("handler") in latest:
            n["handler"] = "agent:" + latest[n["handler"]]
    return out


# --------------------------------------------------------------------------- realising a design
class _Rollback(Exception):
    def __init__(self, result: Any):
        super().__init__("dry run")
        self.result = result


def _design_problems(design: Any) -> list[dict[str, Any]]:
    if not isinstance(design, dict):
        return [service.diag("design", "invalid_design", "design is an object {agents, workflow}")]
    out = []
    agents = design.get("agents", [])
    if not isinstance(agents, list) or len(agents) > AGENT_LIMIT:
        out.append(service.diag("design.agents", "invalid_design", f"agents is a list of at most {AGENT_LIMIT} Agents"))
    else:
        seen = set()
        for i, a in enumerate(agents):
            if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not service.NAME.fullmatch(a["name"].strip()):
                out.append(service.diag(f"design.agents.{i}.name", "invalid_name",
                                        "an Agent has a name of 1-80 letters, digits, spaces or ._-"))
                continue
            if a["name"].strip().lower() in seen:
                out.append(service.diag(f"design.agents.{i}.name", "duplicate_agent", f"{a['name']} is listed twice"))
            seen.add(a["name"].strip().lower())
            if "instructions" in a and not isinstance(a["instructions"], str):
                out.append(service.diag(f"design.agents.{i}.instructions", "invalid_instructions", "instructions are text"))
    wf = design.get("workflow")
    if not isinstance(wf, dict):
        out.append(service.diag("design.workflow", "invalid_design", "workflow is the whole graph (an object)"))
    return out


def realise(db, actor: str, project: str, def_id: str, design: dict[str, Any], base: dict[str, Any],
            live: dict[str, Any] | None, agent_bases: dict[str, str] | None = None) -> dict[str, Any]:
    """Make the design's Agents (new ones on `live`, else the shared local Model; a changed one at its next revision,
    from `agent_bases[def]` or the latest revision), resolve every `agent:<Name>` handler and validate the whole
    graph. Returns the body, the Agents (with what changed), the diagnostics, the diff, the affected callers and
    the other workflows that use a changed Agent. Writes: call it in a transaction (rolled back for a preview)."""
    probs = _design_problems(design)
    if probs:
        raise rejected("the design is not complete", "invalid_design", probs)
    existing = {a["name"].lower(): a for a in _agents(db, actor, project)}
    report: list[dict[str, Any]] = []
    handlers: dict[str, str] = {}  # agent name (lower) -> handler
    moved: dict[str, str] = {}  # an old handler of a changed Agent -> its new handler
    for i, a in enumerate(design.get("agents") or []):
        name = a["name"].strip()
        old = existing.get(name.lower())
        fields = {k: a[k] for k in ("instructions", "interface") if k in a}
        try:
            if old is None:
                if "interface" not in a:
                    raise rejected(f"the new Agent {name} has no interface", "invalid",
                                   [service.diag("interface", "missing_interface", "a new Agent declares its ports and outcomes")])
                made = quickagent.create_agent(db, actor, project, dict(fields, name=name,
                                                                        **({"liveModel": live} if live else {})))
                report.append({"name": made["name"], "change": "new", "definition": made["definition"],
                               "revision": made["revision"], "instructions": made["body"]["instructions"],
                               "interface": made["body"]["interface"], "live": bool(live), "fields": sorted(fields)})
            else:
                changed = [k for k in fields if fields[k] != {"instructions": old["instructions"],
                                                              "interface": old["interface"]}[k]]
                if not changed:
                    handlers[name.lower()] = release.agent_handler_name(old["revision"])
                    continue
                base_rev = (agent_bases or {}).get(old["definition"], old["revision"])
                made = quickagent.apply_agent(db, actor, old["definition"],
                                              {"baseRevision": base_rev, **{k: fields[k] for k in changed}})
                moved[release.agent_handler_name(old["revision"])] = made["handler"]
                report.append({"name": made["name"], "change": "changed", "definition": made["definition"],
                               "from": {"revision": old["revision"], "number": old["number"]},
                               "revision": made["revision"], "number": made["number"],
                               "instructions": made["body"]["instructions"], "interface": made["body"]["interface"],
                               "was": {k: old[k] for k in changed}, "fields": changed, "live": old["live"]})
        except service.ApiError as exc:
            if exc.code in ("stale_revision", "agent_draft", "name_taken", "live_off", "provider_unavailable",
                            "skill_modified", "skill_draft"):
                raise
            ds = (exc.details or {}).get("diagnostics") or [service.diag("", exc.code, exc.message)]
            raise rejected(f"the Agent {name} is not valid: {exc.message}", "invalid_design",
                           [dict(x, path=f"design.agents.{i}.{x.get('path', '')}".rstrip(".")) for x in ds])
        handlers[name.lower()] = made["handler"]
    body = copy.deepcopy(design["workflow"])
    body.setdefault("schemaVersion", 4)
    body.setdefault("registry", "studio@1")
    body.setdefault("returns", ["completed"])
    body.pop("id", None), body.pop("revision", None), body.pop("title", None)
    unknown: list[dict[str, Any]] = []
    for path, n in release.handler_refs(body):
        h = n.get("handler")
        if n.get("kind") != "agent" or not isinstance(h, str):
            continue
        if h.startswith("agent:"):
            nm = h[6:].strip().lower()
            if nm in handlers:
                n["handler"] = handlers[nm]
            elif nm in existing:
                n["handler"] = release.agent_handler_name(existing[nm]["revision"])
            else:
                unknown.append(service.diag(f"nodes.{path.replace('/', '.nodes.')}.handler", "unknown_agent",
                                            f"{h[6:]} is neither a project Agent nor one of the design's Agents",
                                            "list it in design.agents with its instructions and interface"))
        elif h in moved:
            n["handler"] = moved[h]
    diags = unknown + service.validate_component(db, project, "workflow", body, actor, def_id)
    names = {release.agent_handler_name(a["revision"]): f"{a['name']} r{a['number']}" for a in existing.values()}
    names |= {release.agent_handler_name(r["revision"]): f"{r['name']} r{r.get('number', 1)}" for r in report}
    return {"body": body, "agents": report, "diagnostics": diags,
            "diff": diff(base, body, lambda h: _label(db, h, names)),
            "callers": callers(db, actor, def_id, base, body),
            "users": users(db, actor, def_id, report)}


def _label(db, h: Any, names: dict[str, str]) -> str:
    if not isinstance(h, str):
        return "?"
    if h in names:
        return names[h]
    if h.startswith("agent."):
        row = release._rev(db, h[6:])
        if row is not None:
            return f"{definition(db, row['def_id'])['name']} r{row['number']}"
    return h


KIND_WORDS = {"agent": "Agent", "end": "End", "branch": "Branch", "merge": "Merge", "fork": "Fork", "join": "Join",
              "loop": "Loop", "wait": "Wait", "task": "Action", "decision": "Decision", "workflowAgent": "Child workflow"}


def diff(base: dict[str, Any], body: dict[str, Any], label) -> list[dict[str, Any]]:
    """What a proposal changes, step by step, in words: added, removed and changed nodes (their kind, Agent or
    handler, wiring and routes), data, the entry and the returns."""
    out: list[dict[str, Any]] = []
    a, b = dict(release.handler_refs(base)), dict(release.handler_refs(body))

    def what(n: dict[str, Any]) -> str:
        k = KIND_WORDS.get(n.get("kind"), n.get("kind") or "?")
        if n.get("kind") == "workflowAgent":
            w = n.get("workflow") or {}
            return f"{k} {w.get('id')} r{w.get('revision')}"
        return f"{k} {label(n['handler'])}" if n.get("handler") else k

    def routes(n: dict[str, Any]) -> str:
        nx = n.get("next")
        if not isinstance(nx, dict):
            return ""
        return ", ".join(f"{o} → {r.get('node') or ('repeat ' + str(r.get('repeat'))) if isinstance(r, dict) and ('node' in r or 'repeat' in r) else (('exit ' + str(r.get('exit'))) if isinstance(r, dict) else str(r))}" for o, r in nx.items())

    for path in [p for p in b if p not in a]:
        n = b[path]
        out.append({"item": path, "change": "added", "text": f"Add {path}: {what(n)}" + (f" ({routes(n)})" if routes(n) else "")})
    for path in [p for p in a if p not in b]:
        out.append({"item": path, "change": "removed", "text": f"Remove {path} ({what(a[path])})"})
    for path in [p for p in b if p in a]:
        x, y = a[path], b[path]
        if x.get("kind") == "loop" and y.get("kind") == "loop":
            x = {k: v for k, v in x.items() if k not in ("nodes", "data")}
            y = {k: v for k, v in y.items() if k not in ("nodes", "data")}
        if service.canonical(x) == service.canonical(y):
            continue
        bits = []
        if (x.get("kind"), x.get("handler"), x.get("workflow")) != (y.get("kind"), y.get("handler"), y.get("workflow")):
            bits.append(f"{what(x)} → {what(y)}")
        for side in ("in", "out"):
            if x.get(side) != y.get(side):
                bits.append(f"{'inputs' if side == 'in' else 'outputs'} rewired")
        if x.get("next") != y.get("next"):
            bits.append(f"routes: {routes(y) or 'none'}")
        rest = [k for k in set(x) | set(y) if k not in ("kind", "handler", "workflow", "in", "out", "next") and x.get(k) != y.get(k)]
        if rest:
            bits.append(", ".join(sorted(rest)) + " changed")
        out.append({"item": path, "change": "changed", "text": f"Change {path}: {'; '.join(bits)}"})

    def data(body_: dict[str, Any]) -> dict[str, Any]:
        recs = dict(body_.get("data") or {})
        for path, n in release.handler_refs(body_):
            if n.get("kind") == "loop":
                recs |= {f"{path}/{k}": v for k, v in (n.get("data") or {}).items()}
        return recs
    da, db_ = data(base), data(body)
    for k in db_:
        if k not in da:
            r = db_[k] if isinstance(db_[k], dict) else {}
            src = f"run input {r['input']}" if "input" in r else "a constant" if "literal" in r else "produced by a step"
            out.append({"item": f"data:{k}", "change": "added", "text": f"Add data {k} ({r.get('type')}, {src})"})
        elif da[k] != db_[k]:
            out.append({"item": f"data:{k}", "change": "changed", "text": f"Change data {k}: {_short(db_[k], 200)}"})
    for k in da:
        if k not in db_:
            out.append({"item": f"data:{k}", "change": "removed", "text": f"Remove data {k}"})
    if base.get("entry") != body.get("entry"):
        out.append({"item": "entry", "change": "changed", "text": f"Start at {body.get('entry') or '(none)'}"})
    if (base.get("returns") or []) != (body.get("returns") or []):
        out.append({"item": "returns", "change": "changed", "text": f"Returns {', '.join(body.get('returns') or [])}"})
    return out


def callers(db, actor: str, def_id: str, base: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """The workflows that call this one (at a frozen revision) and whether the new public interface still fits them.
    A caller keeps calling the revision it pins; it is affected when the new one, once frozen and pinned, would not
    fit (another input, output or return)."""
    was, now = grammar.interface_of(base), grammar.interface_of(body)
    changes = []
    if was and now:
        for k, side in ((0, "input"), (1, "output")):
            for port in sorted(set(was[k]) | set(now[k])):
                if port not in now[k]:
                    changes.append(f"{side} {port} removed")
                elif port not in was[k]:
                    changes.append(f"{side} {port} added")
                elif was[k][port] != now[k][port]:
                    changes.append(f"{side} {port}: {was[k][port]} → {now[k][port]}")
        if sorted(was[2]) != sorted(now[2]):
            changes.append(f"returns {', '.join(was[2])} → {', '.join(now[2])}")
    elif was and not now:
        changes.append("no single End: it can no longer be called")
    seen: dict[str, dict[str, Any]] = {}
    for r in db.execute("SELECT rev_id, number FROM revision WHERE def_id=? ORDER BY number", (def_id,)):
        for dep in service.reverse_dependencies(db, actor, r["rev_id"])["dependents"]:
            if dep["kind"] == "workflow" and dep["definition"] != def_id:
                seen[f"{dep['definition']}|{dep['site']}"] = {"workflow": dep["definition"], "name": dep["name"],
                                                               "revision": dep["number"], "site": _site(dep["site"]),
                                                               "pins": r["number"]}
    return {"interfaceChanges": changes, "callers": list(seen.values()), "affected": bool(changes and seen)}


def _site(site: str) -> str:
    """`nodes.Loop.nodes.Ask.workflow` → `Loop/Ask` (a call site as the Designer names it)."""
    s = site.removeprefix("nodes.").removesuffix(".workflow").removesuffix(".handler")
    return s.replace(".nodes.", "/")


def users(db, actor: str, def_id: str, agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The other workflows whose frozen revisions use a changed Agent: they keep the revision they pin."""
    out = []
    for a in agents:
        if a["change"] != "changed":
            continue
        for r in db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND number<=?",
                            (a["definition"], a["from"]["number"])):
            for dep in service.reverse_dependencies(db, actor, r["rev_id"])["dependents"]:
                if dep["kind"] == "workflow" and dep["definition"] != def_id:
                    out.append({"agent": a["name"], "workflow": dep["definition"], "name": dep["name"],
                                "revision": dep["number"], "pins": r["number"]})
    return out


def preview(db, actor: str, project: str, def_id: str, design: dict[str, Any], base: dict[str, Any],
            live: dict[str, Any] | None) -> dict[str, Any]:
    """`realise` rolled back: what Apply would make, nothing stored (the Agents' revision ids are not kept)."""
    try:
        with _savepoint(db):
            raise _Rollback(realise(db, actor, project, def_id, design, base, live))
    except _Rollback as r:
        return r.result


class _savepoint:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("SAVEPOINT copilot_preview")

    def __exit__(self, *exc):
        self.db.execute("ROLLBACK TO copilot_preview")
        self.db.execute("RELEASE copilot_preview")
        return False


# --------------------------------------------------------------------------- one turn
async def _ask(ctx: Any, provider: str, model: str, prompt: str) -> tuple[str, dict[str, Any]]:
    """One fresh, read-only session of the CLI in an empty scratch folder: its answer and who answered."""
    from ..models import AgentSession
    from ..sessions import ModelChoiceIn, SessionService
    from ..workflows.adapters import TransientError
    from ..workflows.native.hostmodel import HostAgentModel

    probs = _refusal(provider)
    if probs:
        raise TransientError(probs[0]["message"])
    sandbox = Path(ctx.settings.state_dir) / "workflow-sandbox"
    try:
        sess = await SessionService(ctx).session_for_model(None, ModelChoiceIn(provider=provider, model=model or None),
                                                           "Studio Copilot")
    except service.ApiError as exc:
        raise TransientError(f"{provider}: {exc.message}") from exc
    with ctx.db.write() as s:
        row = s.get(AgentSession, sess.id)
        if row is not None:
            row.origin = "agentsys"  # (hidden from the session pickers, like a workflow's model call)
    cwd = sandbox / uuid.uuid4().hex[:12]
    cwd.mkdir(parents=True, exist_ok=True)
    m = HostAgentModel(ctx, sandbox)
    jid, text = await m._turn(sess.id, prompt, cwd, TIMEOUT)
    return text, {**m._observed(jid), "session": sess.id, "job": jid}


def _parse(text: str) -> dict[str, Any] | None:
    from ..workflows.live import _json_in

    got = _json_in(text or "")
    return got if isinstance(got, dict) and ("reply" in got or "design" in got) else None


def _strs(x: Any, n: int = 10) -> list[str]:
    return [str(i)[:1000] for i in x[:n]] if isinstance(x, list) else []


async def answer(ctx: Any, session: Any, actor: str, msg_id: str) -> None:
    """Answer the pending message `msg_id` (in the background): the CLI's reply, a proposal realised and checked."""
    RUNNING.add(msg_id)
    try:
        await _answer(ctx, session, actor, msg_id)
    except Exception as exc:  # noqa: BLE001 - every failure is the message's own result
        log.warning("copilot turn failed: %r", exc)
        msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        await asyncio.to_thread(session.write, _finish, msg_id, "failed", "", msg[:2000], None, {})
    finally:
        RUNNING.discard(msg_id)


async def _answer(ctx: Any, session: Any, actor: str, msg_id: str) -> None:
    prompt, info = await asyncio.to_thread(session.read, build_prompt, actor, msg_id)
    t = info["thread"]
    attempts: list[dict[str, Any]] = []
    ask = prompt
    for attempt in range(REPAIRS + 2):
        text, seen = await _ask(ctx, t["provider"], t["model"], ask)
        got = _parse(text)
        attempts.append({"at": _now_iso(), "observed": {k: seen.get(k) for k in ("provider", "model", "reported")}})
        if got is None:
            if info["mode"] == "discuss" and text.strip() and attempt == 0 and "{" not in text:
                got = {"reply": text.strip()}
            elif attempt == 0:
                ask = prompt + "\n\nYour last answer was not one JSON object of the form asked for. Answer again with exactly that JSON object."
                continue
            else:
                raise ValueError("the Copilot's answer was not the JSON object it was asked for")
        reply = str(got.get("reply") or "").strip()[:TEXT_LIMIT]
        meta = {"questions": _strs(got.get("questions"), 5), "ready": bool(got.get("ready")),
                "assumptions": _strs(got.get("assumptions")), "attempts": attempts}
        if info["mode"] == "discuss" or "design" not in got:
            await asyncio.to_thread(session.write, _finish, msg_id, "done", reply or "(no answer)", None, None, meta)
            return
        design = got["design"]
        live = {"provider": t["provider"], "model": t["model"]}

        def check(db):
            return preview(db, actor, t["project_id"], t["def_id"], design, info["base"], live)
        try:
            res = await asyncio.to_thread(session.write, check)
            errs = service.errors_of(res["diagnostics"])
        except service.ApiError as exc:
            if exc.status != 422:
                raise
            res, errs = None, (exc.details or {}).get("diagnostics") or [service.diag("design", exc.code, exc.message)]
        if errs and attempt < REPAIRS:
            ask = (prompt + "\n\nYour last answer:\n" + json.dumps(got, ensure_ascii=False)
                   + "\n\nIts design has these problems (path: message — repair):\n"
                   + "\n".join(f"- {e.get('path')}: {e.get('message')}" + (f" — {e['repair']}" if e.get("repair") else "")
                               for e in errs[:30])
                   + "\n\nAnswer again with the whole corrected JSON object (the same form).")
            continue
        if res is None:
            meta["diagnostics"] = errs
            await asyncio.to_thread(session.write, _finish, msg_id, "done",
                                    (reply + "\n\n" if reply else "") + "(The design could not be completed: see its problems.)",
                                    None, None, meta)
            return
        proposal = {"design": design, "base": info["base"], "baseDigest": service.digest_of(info["base"]),
                    "agentBases": {a["definition"]: a["from"]["revision"] for a in res["agents"] if a["change"] == "changed"},
                    "agents": [{k: v for k, v in a.items() if a["change"] == "changed" or k not in ("revision", "definition")}
                               for a in res["agents"]],
                    "diagnostics": res["diagnostics"], "diff": res["diff"], "callers": res["callers"],
                    "users": res["users"], "valid": not errs, "live": live, "target": info["target"]}
        await asyncio.to_thread(session.write, _finish, msg_id, "done", reply or "Here is the design.", None, proposal, meta)
        return


# --------------------------------------------------------------------------- apply / discard
def _proposal_row(db, actor: str, msg_id: str):
    row = db.execute("SELECT * FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None or row["role"] != "copilot":
        raise missing("Copilot message not found")
    t = _thread(db, actor, row["thread_id"], "edit")
    if row["proposal"] is None:
        raise conflict("this answer proposes no change", "no_proposal")
    return row, t


def apply(db, actor: str, msg_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Freeze the proposal's new and changed Agents and return the resolved workflow body for the Designer's working
    copy (`workflow`: that working copy now; it must be the proposal's base). `agents`: `live` (default: the
    Copilot's provider and model) or `local` (the project's local test Model) for the Agents it creates."""
    row, t = _proposal_row(db, actor, msg_id)

    def make():
        if row["proposal_status"] != "open":
            raise conflict(f"this proposal was {row['proposal_status']} already", "proposal_closed")
        p = loads(row["proposal"])
        if service.digest_of(_body_of(body.get("workflow"))) != p["baseDigest"]:
            raise conflict("the workflow changed since this proposal was made: ask the Copilot again (Regenerate)",
                           "stale_proposal")
        mode = body.get("agents", "live")
        if mode not in ("live", "local"):
            raise bad("agents is live or local", location="agents")
        res = realise(db, actor, t["project_id"], t["def_id"], p["design"], p["base"],
                      p["live"] if mode == "live" else None, p.get("agentBases"))
        errs = service.errors_of(res["diagnostics"])
        if errs:
            raise rejected("the design has errors now: nothing was applied (ask the Copilot to fix them)", "invalid",
                           errs)
        db.execute("UPDATE copilot_message SET proposal_status='applied', meta=json_set(meta,'$.applied',json(?)) "
                   "WHERE msg_id=?", (service.canonical({"agents": [{"name": a["name"], "revision": a["revision"],
                                                                      "change": a["change"]} for a in res["agents"]]}),
                                      msg_id))
        return {"message": msg_id, "body": res["body"], "agents": res["agents"], "diff": res["diff"],
                "diagnostics": res["diagnostics"], "callers": res["callers"], "users": res["users"]}
    return service.receipt(db, actor, "copilot.apply:" + msg_id, body.get("requestId"),
                           {**service.strip_key(body), "workflow": service.digest_of(_body_of(body.get("workflow")))},
                           make)


def discard(db, actor: str, msg_id: str) -> dict[str, Any]:
    row, _ = _proposal_row(db, actor, msg_id)
    if row["proposal_status"] == "open":
        db.execute("UPDATE copilot_message SET proposal_status='discarded' WHERE msg_id=?", (msg_id,))
    return {"message": msg_id, "proposalStatus": "discarded" if row["proposal_status"] == "open" else row["proposal_status"]}
