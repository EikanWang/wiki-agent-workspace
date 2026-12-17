"""New Project / Agent: a conversation with one of this host's agent CLIs that turns the author's requirements into a
whole new Studio project — its workflows, each a complete graph, and the Agents they share.

- **Opt-in**. A thread names the provider and model the author chose; nothing is
  called before, and every call is refused unless the host allows live models and enables that provider. Each turn
  is a fresh session of the CLI in an empty scratch folder (`_ask`); what Studio sends is the prompt only:
  the conversation so far, the capabilities of the release and the limits of a workflow.
- **Clarifying questions.** A `discuss` turn answers in words and asks what is unclear as questions with choices
  (`{question, choices, multiple}`); the author picks choices and/or types their own answer (`answers` of the next
  message), or simply writes. The conversation is kept (`planner_thread`, `planner_message`): a reload or a restart
  continues it.
- **Plan.** A `propose` turn returns a plan: the project's name and summary, its Agents and its workflows. The server
  realises it in a transaction it rolls back (a project made, the Agents made, each workflow resolved and validated
  with the release's own validator) and, while it has errors, asks the CLI again with them (at most `REPAIRS` times).
  Nothing is stored but the plan and its preview.
- **Create.** Only the author creates the project from an open, valid plan (`create`): in one transaction a new
  project, its Agents frozen at revision 1 (answering with the thread's CLI, or the local test Model) and one saved
  workflow draft per planned workflow, holding its graph (not frozen, not run). Asked again it returns the same project
  (`replayed`); the plan is then `created` and the thread names the project.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from pathlib import Path
from typing import Any

from ..workflows.native import grammar
from . import discussion, service
from .service import bad, conflict, forbidden, loads, missing, rejected

log = logging.getLogger(__name__)

MODES = ("discuss", "propose")
TEXT_LIMIT = 8000
WORKFLOW_LIMIT = 6
QUESTIONS = 5
CHOICES = 6
REPAIRS = discussion.REPAIRS
AUTHOR_BUDGET = 48000  # characters of the author's earlier words kept whole in a prompt (besides the brief)
RUNNING: set[str] = set()


def availability(ctx: Any) -> dict[str, Any]:
    """Whether the Project Agent can answer on this host, and with which agent CLIs (what each may do in its session)."""
    from .impls import hostcli

    live, providers = hostcli.live_on(ctx), hostcli.enabled(ctx)
    reason = None
    if not live:
        reason = ("live model calls are off on this host ([workflows] live_models = false): the Project Agent answers through "
                  "one of the host's agent CLIs, so it is unavailable until the host's settings allow it")
    elif not providers:
        reason = "this host enables no agent CLI"
    return {"available": live and bool(providers), "live": live, "providers": providers, "reason": reason,
            "behaviour": {p: hostcli.behaviour(p) for p in providers}}


def _refusal(provider: str) -> list[dict[str, Any]]:
    from .impls import hostcli

    return hostcli.problems({"provider": provider}, "")


AGENT_FEATURE = "studio"  # agent_prefs feature of the Project Agent and the Task Force idea discussions
INSTRUCTIONS_LIMIT = 20_000


def agent_choice(ctx: Any, body: Any, *, project: str | None = None) -> dict[str, str] | None:
    """The agent of a new conversation, chosen once when it is created: an explicit `provider` (with its `model` and
    `variant`) is kept as asked, else an `agent` choice (an AgentConfig, `{}`: the preferences only) is resolved over
    the Studio preferences (agent_prefs feature `studio`). The instructions that apply come with either. None when the
    request names neither: it chose nothing, and nothing is answered without a choice (the author's opt-in)."""
    from .. import agent_prefs

    if not isinstance(body, dict):
        return None
    agent = body.get("agent")
    if agent is not None and not isinstance(agent, dict):
        raise bad("agent is an agent configuration {provider, model, variant, instructions}", location="agent")
    try:
        act = agent_prefs.AgentConfig.model_validate(
            {k: v for k, v in (agent or {}).items() if k != "system_id"}).model_dump(exclude_none=True)
    except ValueError:
        raise bad("agent is an agent configuration {provider, model, variant, instructions}", location="agent") from None
    explicit = isinstance(body.get("provider"), str) and bool(body["provider"])
    if not explicit and agent is None:
        return None
    if explicit:  # the CLI asked for wins whole; only the instructions come from the preferences or the choice
        own = {"instructions": act["instructions"]} if "instructions" in act else None
        eff = agent_prefs.resolve(ctx, AGENT_FEATURE, project=project, action=own)
        return {"provider": body["provider"], "model": body.get("model") or "", "variant": body.get("variant") or "",
                "instructions": eff.get("instructions") or ""}
    eff = agent_prefs.resolve(ctx, AGENT_FEATURE, project=project, action=act or None)
    return {k: eff.get(k) or "" for k in ("provider", "model", "variant", "instructions")}


def _session_key(thread_id: str) -> str:
    return "studio:" + thread_id


def keep_instructions(ctx: Any, thread_id: str, instructions: str) -> None:
    """The instructions a new Project Agent conversation answers with, kept as its own session preference."""
    from .. import agent_prefs

    if instructions:
        agent_prefs.save_layer(ctx, AGENT_FEATURE, "session", {"instructions": instructions[:INSTRUCTIONS_LIMIT]},
                               session_id=_session_key(thread_id))


def instructions_of(ctx: Any, thread_id: str) -> str:
    """The instructions saved with a Project Agent conversation ("" for none, and for conversations made before)."""
    from .. import agent_prefs

    if ctx is None or getattr(ctx, "db", None) is None:
        return ""
    got = agent_prefs.layers(ctx, AGENT_FEATURE, None, _session_key(thread_id))["session"].get("instructions")
    return got if isinstance(got, str) else ""


def instructions_part(instructions: str, head: str) -> str:
    """Standing instructions of the person (agent preferences or their choice) as a prompt section ("" for none)."""
    if not instructions.strip():
        return ""
    return (f"{head} (follow them, within the rules and the answer format of this prompt):\n"
            + instructions.strip()[:INSTRUCTIONS_LIMIT])


def _require_creator(db, actor: str) -> None:
    if "admin" not in service.caps(db, actor, "local"):
        raise forbidden("creating projects requires admin")


# --------------------------------------------------------------------------- threads and messages
def _thread(db, actor: str, thread_id: str):
    row = db.execute("SELECT * FROM planner_thread WHERE thread_id=?", (thread_id,)).fetchone()
    if row is None or row["created_by"] != actor:
        raise missing("Project Agent conversation not found")
    return row


def _message_view(row, answered: set[str]) -> dict[str, Any]:
    out = {"message": row["msg_id"], "seq": row["seq"], "role": row["role"], "mode": row["mode"], "text": row["text"],
           "status": row["status"], "error": row["error"], "meta": loads(row["meta"]) or {},
           "plan": loads(row["plan"]), "planStatus": row["plan_status"], "answered": row["msg_id"] in answered}
    if out["status"] == "pending" and row["msg_id"] not in RUNNING:
        out |= {"status": "failed", "error": "the answer was interrupted (the server restarted): send it again"}
    return out


def thread_view(db, actor: str, thread_id: str) -> dict[str, Any]:
    t = _thread(db, actor, thread_id)
    rows = db.execute("SELECT * FROM planner_message WHERE thread_id=? ORDER BY seq", (thread_id,)).fetchall()
    answered = {(loads(r["meta"]) or {}).get("answers", {}).get("to") for r in rows if r["role"] == "author"}
    project = None
    if t["project_id"]:
        # Removal keeps the project ledger for historical references, but drops its Studio metadata.
        p = db.execute("SELECT p.name FROM project p JOIN project_meta USING(project_id) WHERE project_id=?",
                       (t["project_id"],)).fetchone()
        project = {"project": t["project_id"], "name": p[0] if p else None}
    return {"thread": t["thread_id"], "title": t["title"], "provider": t["provider"], "model": t["model"],
            "variant": t["variant"], "project": project, "messages": [_message_view(r, answered) for r in rows]}


def list_threads(db, actor: str) -> dict[str, Any]:
    rows = db.execute("SELECT t.*, (SELECT count(*) FROM planner_message m WHERE m.thread_id=t.thread_id) AS n "
                      "FROM planner_thread t WHERE created_by=? ORDER BY updated_seq DESC LIMIT 30", (actor,))
    return {"threads": [{"thread": r["thread_id"], "title": r["title"], "provider": r["provider"], "model": r["model"],
                         "variant": r["variant"], "messages": r["n"], "project": r["project_id"]} for r in rows]}


def create_thread(db, actor: str, body: dict[str, Any], agent: dict[str, str] | None = None) -> dict[str, Any]:
    """A new conversation answered by the CLI the author chose ({provider, model, variant}), or by `agent`, the
    choice resolved over the preferences (`agent_choice`)."""
    _require_creator(db, actor)
    src = agent if agent is not None else body
    provider, model = src.get("provider"), src.get("model") or ""
    if not isinstance(provider, str) or not provider:
        raise bad("choose the agent CLI that answers (provider)", location="provider")
    if not isinstance(model, str) or len(model) > 120 or any(c.isspace() for c in model):
        raise bad("model is a model identifier without spaces (empty: the provider's default)", location="model")
    from ..sessions import clean_model
    variant = src.get("variant", "")
    if not isinstance(variant, str) or len(variant) > 40:
        raise bad("invalid reasoning level", location="variant")
    _, variant = clean_model(model, variant)
    probs = _refusal(provider)
    if probs:
        raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)

    def make():
        tid = "pt_" + service.new_id()[:14]
        seq = service.tick(db)
        db.execute("INSERT INTO planner_thread(thread_id,title,provider,model,variant,created_by,created_seq,updated_seq) "
                   "VALUES(?,?,?,?,?,?,?,?)", (tid, "New project", provider, model, variant or "", actor, seq, seq))
        return thread_view(db, actor, tid)
    return service.receipt(db, actor, "planner.thread", body.get("requestId"), service.strip_key(body), make)


def _questions(x: Any) -> list[dict[str, Any]]:
    """The agent's clarifying questions: {id, question, choices, multiple}; a plain string is an open question."""
    out = []
    for q in x[:QUESTIONS] if isinstance(x, list) else []:
        if isinstance(q, str):
            q = {"question": q}
        if not isinstance(q, dict) or not str(q.get("question") or "").strip():
            continue
        choices = [str(c).strip()[:200] for c in q.get("choices") or [] if str(c).strip()] \
            if isinstance(q.get("choices"), list) else []
        out.append({"id": f"q{len(out) + 1}", "question": str(q["question"]).strip()[:500],
                    "choices": list(dict.fromkeys(choices))[:CHOICES], "multiple": bool(q.get("multiple"))})
    return out


def _answers(db, thread_id: str, x: Any) -> tuple[dict[str, Any] | None, str]:
    """The author's answers to the questions of the agent's last answer ({to, items: [{question, choices, custom}]})
    and their words, as the conversation shows them."""
    if x is None:
        return None, ""
    if not isinstance(x, dict) or not isinstance(x.get("to"), str) or not isinstance(x.get("items"), list):
        raise bad("answers is {to: <the agent's message>, items: [{question, choices, custom}]}", location="answers")
    last = db.execute("SELECT * FROM planner_message WHERE thread_id=? AND role='agent' ORDER BY seq DESC LIMIT 1",
                      (thread_id,)).fetchone()
    if last is None or last["msg_id"] != x["to"] or last["status"] != "done":
        raise conflict("answer the questions of the agent's last answer", "stale_questions")
    qs = {q["id"]: q for q in (loads(last["meta"]) or {}).get("questions") or []}
    items, lines = [], []
    for i, a in enumerate(x["items"]):
        q = qs.get(a.get("question")) if isinstance(a, dict) else None
        if q is None:
            raise bad("each answer names one of the questions asked", location=f"answers.items.{i}")
        picked = a.get("choices") or []
        custom = a.get("custom") or ""
        if not isinstance(picked, list) or any(c not in q["choices"] for c in picked) or not isinstance(custom, str) \
                or len(custom) > 2000:
            raise bad("choose among the question's choices; a custom answer is text", location=f"answers.items.{i}")
        if len(picked) > 1 and not q["multiple"]:
            raise bad("this question takes one choice", location=f"answers.items.{i}")
        if not picked and not custom.strip():
            continue
        items.append({"question": q["id"], "choices": picked, "custom": custom.strip()})
        lines.append(f"- {q['question']} → " + "; ".join([*picked, *([custom.strip()] if custom.strip() else [])]))
    if not items:
        raise bad("choose or type at least one answer", location="answers")
    return {"to": x["to"], "items": items}, "My answers:\n" + "\n".join(lines)


def add_turn(db, actor: str, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The author's message (requirements, a follow-up and/or `answers` to the last questions) and the agent's
    pending answer: `discuss` (words and clarifying questions) or `propose` (a plan of the project)."""
    t = _thread(db, actor, thread_id)
    _require_creator(db, actor)
    text, mode = body.get("text") or "", body.get("mode", "discuss")
    if mode not in MODES:
        raise bad("mode is discuss or propose", location="mode")
    if not isinstance(text, str) or len(text) > TEXT_LIMIT:
        raise bad(f"a message is text of at most {TEXT_LIMIT} characters", location="text")

    def make():
        if t["project_id"]:
            raise conflict("the project of this conversation was created: start a new conversation", "project_created")
        if any(r[0] in RUNNING for r in db.execute("SELECT msg_id FROM planner_message WHERE thread_id=? AND "
                                                   "status='pending'", (thread_id,))):
            raise conflict("the agent is still answering the last message", "planner_busy")
        answers, said = _answers(db, thread_id, body.get("answers"))
        words = "\n\n".join(x for x in (said, text.strip()) if x)
        if not words and mode == "discuss":
            raise bad("describe what the project should do", location="text")
        first = not db.execute("SELECT 1 FROM planner_message WHERE thread_id=?", (thread_id,)).fetchone()
        if first and not text.strip():
            raise bad("describe what the project should do", location="text")
        probs = _refusal(t["provider"])
        if probs:
            raise conflict(probs[0]["message"], probs[0]["code"], diagnostics=probs)

        n = db.execute("SELECT coalesce(max(seq),0) FROM planner_message WHERE thread_id=?", (thread_id,)).fetchone()[0]
        seq = service.tick(db)
        ids = []
        for i, (role, txt, status, meta) in enumerate((("author", words, "done", {"answers": answers} if answers else {}),
                                                       ("agent", "", "pending", {}))):
            mid = "pm_" + service.new_id()[:14]
            db.execute("INSERT INTO planner_message(msg_id,thread_id,seq,role,mode,text,status,meta,created_seq) "
                       "VALUES(?,?,?,?,?,?,?,?,?)", (mid, thread_id, n + 1 + i, role, mode, txt, status,
                                                     service.canonical(meta), seq))
            ids.append(mid)
        title = " ".join(text.split())
        if first:
            db.execute("UPDATE planner_thread SET title=? WHERE thread_id=?",
                       (title[:60] + ("…" if len(title) > 60 else ""), thread_id))
        db.execute("UPDATE planner_thread SET updated_seq=? WHERE thread_id=?", (seq, thread_id))
        # Register before the writer releases the transaction: another tab may read or send immediately.
        RUNNING.add(ids[1])
        return {"thread": thread_id, "author": ids[0], "answer": ids[1]}
    return service.receipt(db, actor, "planner.turn:" + thread_id, body.get("requestId"), service.strip_key(body), make)


def _finish(db, msg_id: str, status: str, text: str, error: str | None, plan: Any, meta: dict[str, Any]) -> None:
    row = db.execute("SELECT m.meta, m.thread_id, t.project_id FROM planner_message m JOIN planner_thread t "
                     "USING(thread_id) WHERE m.msg_id=?", (msg_id,)).fetchone()
    if row is None:
        return
    m = dict(loads(row["meta"]) or {}, **meta)
    db.execute("UPDATE planner_message SET status=?, text=?, error=?, plan=?, plan_status=?, meta=? WHERE msg_id=?",
               (status, text, error, service.canonical(plan) if plan is not None else None,
                ("superseded" if row["project_id"] else "open") if plan is not None else None, service.canonical(m), msg_id))
    db.execute("UPDATE planner_thread SET updated_seq=? WHERE thread_id=?", (service.tick(db), row["thread_id"]))


# --------------------------------------------------------------------------- the prompt
GUIDE = """You are the Project Agent of Agent Studio. The author describes, in their own words, a project they want:
what it should do for them, with what material, and what they want back. You design a NEW Studio project for it: one
or more workflows, each a complete and detailed graph of steps, and the Agents they share. The author need not know
any of Studio's terms (nodes, ports, handlers, data, JSON): never ask them for those. Ask in plain language about what
is unclear before you design, and remember what they told you and answered earlier in this conversation (it is below).

""" + discussion.LIMITS

DISCUSS = """MODE: discuss. Do not produce a design yet. Answer the author, say plainly what is unclear, impossible (see
the limits above) or missing, and ask at most %(questions)d short clarifying questions about what matters most for the
design (who checks what, what they supply, what they get back, when a person must decide, what happens on a failure,
how many revision rounds). Give each question 2-%(choices)d likely answers to choose from (the author may also type
their own) and say whether several may be chosen. When the request is clear enough to design, summarise the project you
would build (each workflow and its steps), ask no more questions and set "ready" to true.
Answer with exactly one JSON object and nothing else:
{"reply": "<your answer in plain language: no JSON, no Studio jargon>",
 "questions": [{"question": "<a question>", "choices": ["<a likely answer>"], "multiple": false}],
 "ready": true|false}
"""

PROPOSE = """MODE: propose. Design the whole project now, from the conversation. Use one workflow per task the author
runs on its own (for example one to prepare material and one to review it); one workflow is right when one task is
asked. Make every workflow detailed: one step per distinct job (reading, extracting, drafting, checking, revising,
approving), each Agent with precise instructions as you would brief a colleague (what it reads, what it must produce,
its rules, its format), checks the workflow routes on, and an End that returns everything the author asked for. Where
something is still unclear, make a sensible assumption and list it.
Answer with exactly one JSON object and nothing else:
{"reply": "<the project in plain language: each workflow, its steps, who checks what, what happens when a check fails,
   what the author supplies when running it and what they get back>",
 "assumptions": ["<an assumption you made>"],
 "project": {"name": "<1-80 letters, digits, spaces or ._->", "summary": "<one or two sentences>"},
 "agents": [<Agent>...],
 "workflows": [{"name": "<1-80 letters, digits, spaces or ._-; unique>", "purpose": "<what it does, one sentence>",
                "workflow": <Workflow>}]}
Only when there is nothing you can design at all, answer {"reply": "...", "questions": [...]} without "workflows".
The project is new: it has no Agents yet, so "agents" lists every Agent the workflows use, each with its instructions
and interface; several workflows may use the same Agent by its name. There are no callable workflows yet (use no
workflowAgent node). At most %(workflows)d workflows and %(agents)d Agents.
Everything "reply" says a workflow does must be in its graph: do not promise a revision, a retry, a check or an
approval the graph does not contain, and do not add one the author did not ask for.

"""


def _with_project(db, actor: str, name: str, fn):
    """`fn(project)` on a new project made for it in a savepoint that is rolled back: nothing is stored."""
    db.execute("SAVEPOINT planner_preview")
    try:
        pid = service.create_project(db, actor, name if service.NAME.fullmatch(name or "") else "Project")["project"]
        return fn(pid)
    finally:
        db.execute("ROLLBACK TO planner_preview")
        db.execute("RELEASE planner_preview")


def _history(db, thread_id: str, before: int) -> list[str]:
    """The conversation before `before`: its last `discussion.HISTORY` messages, and always the author's first message
    (the brief) in full. The author's words are kept whole, newest first, up to `AUTHOR_BUDGET` characters; older ones
    past it are shortened (the agent's replies always are: its plans are kept in their messages)."""
    rows = db.execute("SELECT * FROM planner_message WHERE thread_id=? AND seq<? ORDER BY seq DESC LIMIT ?",
                      (thread_id, before, discussion.HISTORY)).fetchall()
    out = []
    brief = db.execute("SELECT * FROM planner_message WHERE thread_id=? AND role='author' AND seq<? ORDER BY seq LIMIT 1",
                       (thread_id, before)).fetchone()
    if brief is not None and brief["msg_id"] not in {r["msg_id"] for r in rows}:
        left = db.execute("SELECT count(*) FROM planner_message WHERE thread_id=? AND seq>? AND seq<?",
                          (thread_id, brief["seq"], rows[-1]["seq"])).fetchone()[0]
        out += [f"AUTHOR (the first message, the brief): {brief['text']}", f"(… {left} later messages left out …)"]
    budget, whole = AUTHOR_BUDGET, set()
    for r in rows:  # newest first
        if r["role"] == "author" and len(r["text"]) <= budget:
            budget -= len(r["text"])
            whole.add(r["msg_id"])
    broken = next((r["msg_id"] for r in rows if r["role"] == "agent" and r["status"] == "done" and (
        (loads(r["meta"]) or {}).get("unrealised") or (r["plan_status"] == "open" and not (loads(r["plan"]) or {}).get("valid", True)))), None)
    for r in reversed(rows):
        if r["role"] == "author":
            words = r["text"] if r["msg_id"] in whole or (brief is not None and r["msg_id"] == brief["msg_id"]) \
                else discussion._short(r["text"], 1500)
            out.append(f"AUTHOR ({r['mode']}): {words}")
            continue
        if r["status"] == "failed":
            out.append("PROJECT AGENT: (no answer: " + discussion._short(r["error"] or "", 300) + ")")
            continue
        if r["status"] != "done":
            continue
        meta, plan = loads(r["meta"]) or {}, loads(r["plan"])
        line = f"PROJECT AGENT: {discussion._short(r['text'])}"
        for q in meta.get("questions") or []:
            line += f"\n  (asked: {q['question']}" + (f" — choices: {' | '.join(q['choices'])}" if q["choices"] else "") + ")"
        if plan is not None:
            line += f"\n  (planned the project {plan.get('project', {}).get('name')!r}; the author " + dict(
                open="has not created it yet", created="CREATED it", discarded="discarded it",
                superseded="did not use it: created another plan").get(r["plan_status"], "-") + ")"
        if r["msg_id"] == broken:
            d = (plan or {}).get("design") or meta.get("design")
            errs = service.errors_of((plan or {}).get("diagnostics") or meta.get("diagnostics") or [])
            line += ("\n  (that plan could not be created; it was: " + discussion._short(d, 24000) + "\n  its problems: "
                     + "; ".join(f"{e.get('path')}: {e.get('message')}" for e in errs[:30]) + ")")
        out.append(line)
    return out


def build_prompt(db, actor: str, msg_id: str, instructions: str = "") -> tuple[str, dict[str, Any]]:
    """The prompt of the pending answer `msg_id` (with the conversation's `instructions`). Writes nothing (the
    release is read on a rolled-back project)."""
    ans = db.execute("SELECT * FROM planner_message WHERE msg_id=?", (msg_id,)).fetchone()
    t = _thread(db, actor, ans["thread_id"])
    q = db.execute("SELECT * FROM planner_message WHERE thread_id=? AND seq=?", (t["thread_id"], ans["seq"] - 1)).fetchone()
    caps = _with_project(db, actor, "Project", lambda pid: discussion._capabilities(db, actor, pid, ""))
    parts = [GUIDE]
    if ans["mode"] == "discuss":
        parts.append(DISCUSS % {"questions": QUESTIONS, "choices": CHOICES})
    else:
        parts.append(PROPOSE % {"workflows": WORKFLOW_LIMIT, "agents": discussion.AGENT_LIMIT}
                     + discussion.GRAMMAR % {"pick": discussion.PICK})
        parts.append("Examples of complete workflows for other tasks (follow their shapes, not their content; in a "
                     "project the Agents are listed once, at the top):")
        parts += [f"- {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in discussion.PATTERNS.items()]
    parts.append("")
    for kind, what in (("task", "Actions (task nodes)"), ("wait", "Waits"), ("end", "Ends")):
        parts.append(f"{what} you may use: " + json.dumps([h for h in caps["handlers"] if h["kind"] == kind],
                                                          ensure_ascii=False))
    parts.append("Types: " + ", ".join(caps["types"]) + " (use Text for prose, Boolean for yes/no, Integer for counts).")
    own = instructions_part(instructions, "THE AUTHOR'S INSTRUCTIONS FOR YOU")
    if own:
        parts += ["", own]
    hist = _history(db, t["thread_id"], q["seq"] if q else ans["seq"])
    if hist:
        parts += ["", "The conversation so far:", *hist]
    # Each turn runs in a fresh CLI session. The last usable design can predate the history window.
    previous = db.execute("SELECT plan FROM planner_message WHERE thread_id=? AND seq<? AND plan_status='open' "
                          "AND json_extract(plan, '$.valid')=1 ORDER BY seq DESC LIMIT 1",
                          (t["thread_id"], ans["seq"])).fetchone()
    if previous:
        parts += ["", "Latest open valid design. When refining it, preserve all other workflows, graph wiring, "
                  "Agent instructions and interfaces. Return the whole updated design when asked to plan.",
                  service.canonical(loads(previous[0])["design"])]
    words = q["text"] if q is not None and q["text"] else (
        "Design the project from our conversation so far." if ans["mode"] == "propose" else "")
    parts += ["", "The author's message:", words]
    return "\n".join(parts), {"thread": dict(t), "mode": ans["mode"]}


# --------------------------------------------------------------------------- realising a plan
def _plan_problems(got: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    proj = got.get("project")
    name = proj.get("name") if isinstance(proj, dict) else None
    if not (isinstance(name, str) and service.NAME.fullmatch(name.strip())):
        out.append(service.diag("project.name", "invalid_name", "the project has a name of 1-80 letters, digits, spaces or ._-"))
    wfs = got.get("workflows")
    if not isinstance(wfs, list) or not 1 <= len(wfs) <= WORKFLOW_LIMIT:
        out.append(service.diag("workflows", "invalid_design", f"workflows lists 1-{WORKFLOW_LIMIT} workflows"))
        return out
    seen = set()
    for i, w in enumerate(wfs):
        nm = w.get("name") if isinstance(w, dict) else None
        if not (isinstance(nm, str) and service.NAME.fullmatch(nm.strip())):
            out.append(service.diag(f"workflows.{i}.name", "invalid_name",
                                    "a workflow has a name of 1-80 letters, digits, spaces or ._-"))
        elif nm.strip().lower() in seen:
            out.append(service.diag(f"workflows.{i}.name", "duplicate_workflow", f"{nm} is listed twice"))
        else:
            seen.add(nm.strip().lower())
        if not isinstance(w, dict) or not isinstance(w.get("workflow"), dict):
            out.append(service.diag(f"workflows.{i}.workflow", "invalid_design", "workflow is the whole graph (an object)"))
    out += [dict(d, path=d["path"].replace("design.agents", "agents", 1)) for d in
            discussion._design_problems({"agents": got.get("agents", []), "workflow": {}})]
    return out


def _where(i: int, d: dict[str, Any]) -> dict[str, Any]:
    p = d.get("path") or ""
    if p.startswith("design.agents"):
        return dict(d, path=p.replace("design.agents", "agents", 1))
    p = p.removeprefix("design.workflow.")
    return dict(d, path=f"workflows.{i}.workflow" + (f".{p}" if p else ""))


def realise(db, actor: str, got: dict[str, Any], live: dict[str, Any] | None, name: str | None = None) -> dict[str, Any]:
    """Make the plan's project, its Agents (on `live`, else the local test Model) and one workflow draft per planned
    workflow holding its resolved graph. Writes: call it in a transaction (rolled back for a preview). An Agent that
    is not valid raises 422 with the diagnostics of the plan."""
    probs = _plan_problems(got)
    if name is not None and not (isinstance(name, str) and service.NAME.fullmatch(name.strip())):
        raise bad("project name must be 1-80 letters, digits, spaces or ._-", location="name")
    if probs:
        raise rejected("the plan is not complete", "invalid_design", probs)
    pname = (name or got["project"]["name"]).strip()
    pid = service.create_project(db, actor, pname)["project"]
    agents, workflows, diags = [], [], []
    for i, w in enumerate(got["workflows"]):
        wname = w["name"].strip()
        draft = service.create_draft(db, actor, {"project": pid, "kind": "workflow", "name": wname})
        design = {"agents": copy.deepcopy(got.get("agents") or []) if i == 0 else [], "workflow": w["workflow"]}
        try:
            res = discussion.realise(db, actor, pid, draft["definition"], design, service.empty_body("workflow"), live)
        except service.ApiError as exc:
            if exc.status != 422:
                raise
            ds = (exc.details or {}).get("diagnostics") or [service.diag("", exc.code, exc.message)]
            raise rejected(exc.message, "invalid_design", [_where(i, d) for d in ds])
        agents += res["agents"]
        ds = [_where(i, d) for d in res["diagnostics"]]
        diags += ds
        face = grammar.interface_of(res["body"])
        saved = service.update_draft(db, actor, draft["draft"], {"generation": draft["generation"], "body": res["body"]})
        workflows.append({"name": wname, "purpose": str(w.get("purpose") or "")[:1000], "definition": draft["definition"],
                          "draft": saved["draft"], "body": res["body"],
                          "inputs": sorted(face[0]) if face else [], "outputs": sorted(face[1]) if face else [],
                          "steps": [d for d in res["diff"] if not d["item"].startswith("data:") and d["item"] not in ("entry", "returns")],
                          "diagnostics": ds, "valid": not service.errors_of(ds)})
    return {"project": pid, "name": pname, "agents": agents, "workflows": workflows, "diagnostics": diags}


def preview(db, actor: str, got: dict[str, Any], live: dict[str, Any] | None) -> dict[str, Any]:
    db.execute("SAVEPOINT planner_plan")
    try:
        return realise(db, actor, got, live)
    finally:
        db.execute("ROLLBACK TO planner_plan")
        db.execute("RELEASE planner_plan")


# --------------------------------------------------------------------------- one turn
async def answer(ctx: Any, session: Any, actor: str, msg_id: str) -> None:
    """Answer the pending message `msg_id` (in the background): words and questions, or a plan realised and checked."""
    RUNNING.add(msg_id)
    try:
        await _answer(ctx, session, actor, msg_id)
    except Exception as exc:  # noqa: BLE001 - every failure is the message's own result
        log.warning("project agent turn failed: %r", exc)
        msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        await asyncio.to_thread(session.write, _finish, msg_id, "failed", "", msg[:2000], None, {})
    finally:
        RUNNING.discard(msg_id)


def _parse(text: str) -> dict[str, Any] | None:
    from ..workflows.live import _json_in

    got = _json_in(text or "")
    return got if isinstance(got, dict) and ("reply" in got or "workflows" in got) else None


async def _ask(ctx: Any, provider: str, model: str, variant: str, prompt: str) -> tuple[str, dict[str, Any]]:
    """A fresh session running exactly the conversation's {provider, model, variant} (a model or level left empty is
    the provider's own default, never the app's default model as it is now) and a scratch folder, for every
    planning attempt."""
    from ..agents.base import ProviderError
    from ..errors import ApiError
    from ..models import AgentSession
    from ..sessions import SessionService
    from ..workflows.native.hostmodel import HostAgentModel

    probs = _refusal(provider)
    if probs:
        raise RuntimeError(probs[0]["message"])
    try:
        sess = await discussion._exact_session(SessionService(ctx), None, {"provider": provider, "model": model,
                                                                           "variant": variant}, "Studio Project Agent")
        caps = await ctx.providers.capabilities(sess.provider)
    except ProviderError as exc:
        raise ApiError(409, "provider_unavailable", exc.message) from None
    if not caps.available:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", caps.error or f"{sess.provider} is unavailable")
    with ctx.db.write() as s:
        row = s.get(AgentSession, sess.id)
        if row is not None:
            row.origin = "agentsys"  # (design turns: not offered in the app's session pickers)
    sandbox = Path(ctx.settings.state_dir) / "workflow-sandbox"
    cwd = sandbox / service.new_id()
    cwd.mkdir(parents=True)
    host = HostAgentModel(ctx, sandbox)
    jid, text = await host._turn(sess.id, prompt, cwd, discussion.TIMEOUT)
    return text, host._observed(jid)


async def _answer(ctx: Any, session: Any, actor: str, msg_id: str) -> None:
    row = await asyncio.to_thread(session.read, lambda db: db.execute(
        "SELECT thread_id FROM planner_message WHERE msg_id=?", (msg_id,)).fetchone())
    instructions = await asyncio.to_thread(instructions_of, ctx, row[0]) if row is not None else ""
    # (build_prompt rolls back the project it reads the release on, so it runs as a write: one writer at a time)
    prompt, info = await asyncio.to_thread(session.write, build_prompt, actor, msg_id, instructions)
    t = info["thread"]
    used = {"provider": t["provider"], "model": t["model"], "variant": t["variant"], "instructions": instructions}
    attempts: list[dict[str, Any]] = []
    ask = prompt
    for attempt in range(REPAIRS + 2):
        text, seen = await _ask(ctx, t["provider"], t["model"], t["variant"], ask)
        got = _parse(text)
        attempts.append({"at": discussion._now_iso(), "observed": {k: seen.get(k) for k in ("provider", "model", "variant", "reported")}})
        if got is None:
            if info["mode"] == "discuss" and text.strip() and attempt == 0 and "{" not in text:
                got = {"reply": text.strip()}
            elif attempt == 0:
                ask = prompt + "\n\nYour last answer was not one JSON object of the form asked for. Answer again with exactly that JSON object."
                continue
            else:
                raise ValueError("the Project Agent's answer was not the JSON object it was asked for")
        reply = str(got.get("reply") or "").strip()[:TEXT_LIMIT]
        meta = {"questions": _questions(got.get("questions")), "ready": bool(got.get("ready")),
                "assumptions": discussion._strs(got.get("assumptions")), "attempts": attempts,
                "agent": {k: v for k, v in used.items() if v}}
        if info["mode"] == "discuss" or "workflows" not in got:
            await asyncio.to_thread(session.write, _finish, msg_id, "done", reply or "(no answer)", None, None, meta)
            return
        live = {"provider": t["provider"], "model": t["model"]}
        design = {k: got.get(k) for k in ("project", "agents", "workflows")}
        try:
            res = await asyncio.to_thread(session.write, preview, actor, design, live)
            errs = service.errors_of(res["diagnostics"])
        except service.ApiError as exc:
            if exc.status != 422:
                raise
            res, errs = None, (exc.details or {}).get("diagnostics") or [service.diag("", exc.code, exc.message)]
        if errs and attempt < REPAIRS:
            ask = (prompt + "\n\nYour last answer:\n" + json.dumps(got, ensure_ascii=False)
                   + "\n\nIts plan has these problems (path: message — repair):\n"
                   + "\n".join(f"- {e.get('path')}: {e.get('message')}" + (f" — {e['repair']}" if e.get("repair") else "")
                               for e in errs[:30])
                   + "\n\nAnswer again with the whole corrected JSON object (the same form).")
            continue
        if res is None:
            meta |= {"diagnostics": errs, "design": design, "unrealised": True}
            await asyncio.to_thread(session.write, _finish, msg_id, "done", reply or "Here is the plan.", None, None, meta)
            return
        proj = got.get("project") or {}
        plan = {"design": design, "live": live, "valid": not errs, "diagnostics": res["diagnostics"],
                "project": {"name": res["name"], "summary": str(proj.get("summary") or "")[:1000]},
                "agents": [{k: v for k, v in a.items() if k not in ("revision", "definition")} for a in res["agents"]],
                "workflows": [{k: v for k, v in w.items() if k not in ("definition", "draft", "body")} for w in res["workflows"]]}
        await asyncio.to_thread(session.write, _finish, msg_id, "done", reply or "Here is the plan.", None, plan, meta)
        return


# --------------------------------------------------------------------------- create / discard
def _plan_row(db, actor: str, msg_id: str):
    row = db.execute("SELECT * FROM planner_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None or row["role"] != "agent":
        raise missing("Project Agent message not found")
    t = _thread(db, actor, row["thread_id"])
    if row["plan"] is None:
        raise conflict("this answer plans no project", "no_plan")
    return row, t


def create(db, actor: str, msg_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Create the project of an open plan ({name?: the project name, agents: live | local}). A created plan asked
    again returns the same project (`replayed`)."""
    row, t = _plan_row(db, actor, msg_id)
    _require_creator(db, actor)

    def make():
        if row["plan_status"] == "created":
            done = (loads(row["meta"]) or {}).get("created")
            if done:
                return dict(done, replayed=True)
        if row["plan_status"] != "open":
            raise conflict(f"this plan was {row['plan_status']} already", "plan_closed")
        if t["project_id"]:
            raise conflict("this conversation created its project already", "project_created")
        mode = body.get("agents", "live")
        if mode not in ("live", "local"):
            raise bad("agents is live or local", location="agents")
        p = loads(row["plan"])
        res = realise(db, actor, p["design"], p["live"] if mode == "live" else None, body.get("name"))
        errs = service.errors_of(res["diagnostics"])
        if errs:
            raise rejected("the plan has errors now: nothing was created (ask the agent to fix them)", "invalid", errs)
        out = {"message": msg_id, "project": res["project"], "name": res["name"],
               "workflows": [{"definition": w["definition"], "name": w["name"]} for w in res["workflows"]],
               "agents": [{"name": a["name"], "definition": a["definition"], "revision": a["revision"]} for a in res["agents"]],
               "first": res["workflows"][0]["definition"]}
        db.execute("UPDATE planner_message SET plan_status='created', meta=json_set(meta,'$.created',json(?)) WHERE msg_id=?",
                   (service.canonical(out), msg_id))
        # the conversation is closed: its other open plans can no longer be created
        db.execute("UPDATE planner_message SET plan_status='superseded' WHERE thread_id=? AND plan_status='open'",
                   (t["thread_id"],))
        db.execute("UPDATE planner_thread SET project_id=?, updated_seq=? WHERE thread_id=?",
                   (res["project"], service.tick(db), t["thread_id"]))
        return out
    return service.receipt(db, actor, "planner.create:" + msg_id, body.get("requestId"), service.strip_key(body), make)


def discard(db, actor: str, msg_id: str) -> dict[str, Any]:
    row, _ = _plan_row(db, actor, msg_id)
    if row["plan_status"] == "open":
        db.execute("UPDATE planner_message SET plan_status='discarded' WHERE msg_id=?", (msg_id,))
    return {"message": msg_id, "planStatus": "discarded" if row["plan_status"] == "open" else row["plan_status"]}
