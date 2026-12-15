"""Agent Studio test harness. It authors through the ordinary service, exactly as the editor does, and runs through
the reused engine (`studio/host.py`, `studio/runs.py`).

The harness alone knows oracles. Nothing here is loaded by the application.
"""
import asyncio
import json
import tempfile
from pathlib import Path

from backend.app.studio import host as hostmod, runs, service, store

TAKE_SKILL = """---
name: take-width
description: Take up to width from remaining.
parameters: [remaining, width]
requires:
  nonnegative: "remaining >= 0"
  positive: "width > 0"
outputs:
  taken: "min(remaining, width)"
  left: "remaining - min(remaining, width)"
---
# Take width

Return `taken = min(remaining, width)` and `left = remaining - taken`.
"""

# the capabilities a local test provider declares (every provider descriptor declares them: `studio/modelspec.py`)
LOCAL_CAPS = {"models": ["test-local"], "modalities": {"input": ["text"], "output": ["text"]}, "structuredOutput": True,
              "toolSupport": True, "limits": {"outputTokens": 65536, "timeMs": 600000}, "connection": "none"}

TAKE_IFACE = {"inputs": {"remaining": "Integer", "width": "Integer"},
              "outputs": {"left": "Integer", "taken": "Integer"},
              "outcomes": {"done": ["left", "taken"]}}


class Studio:
    """A fresh store with a blank project, driven through the service API."""

    def __init__(self, path=None, actor=service.OWNER):
        if path is None:
            self.tmp = tempfile.TemporaryDirectory(prefix="studio-test-")
            path = Path(self.tmp.name) / "studio.sqlite3"
        self.path = Path(path)
        if not self.path.exists():
            store.initialize(self.path)
        self.host = hostmod.host_for(self.path)
        self.s = self.host.session
        self.actor = actor
        self.n = 0
        self.project = None

    def close(self):
        hostmod.forget(self.path)
        if getattr(self, "tmp", None):
            self.tmp.cleanup()

    def restart(self):
        """A new process on the same store: a fresh host (engine, releases, adapters) rebuilt from the file."""
        hostmod.forget(self.path)
        self.host = hostmod.host_for(self.path)
        self.s = self.host.session
        return self.host

    def key(self, tag="r"):
        self.n += 1
        return f"{tag}-{self.n}"

    def w(self, fn, *args):
        return self.s.write(fn, *args)

    def r(self, fn, *args):
        return self.s.read(fn, *args)

    def tokens(self):
        return json.loads(service.tokens_file(self.path).read_text())

    # ------------------------------------------------------------ authoring
    def new_project(self, name="Blank"):
        self.project = self.w(service.create_project, self.actor, name, self.key("p"))["project"]
        return self.project

    def draft(self, kind, name, body=None, layout=None):
        return self.w(service.create_draft, self.actor, {"project": self.project, "kind": kind, "name": name,
                                                          "body": body, "layout": layout or {}, "requestId": self.key("d")})

    def save(self, draft, body, layout=None):
        cur = self.r(service.get_draft, self.actor, draft["draft"])
        return self.w(service.update_draft, self.actor, draft["draft"],
                      {"generation": cur["generation"], "body": body,
                       "layout": layout if layout is not None else cur["layout"]})

    def draft_from(self, revision):
        return self.w(service.create_draft, self.actor, {"project": self.project, "fromRevision": revision,
                                                          "requestId": self.key("d")})

    def edit(self, revision, change):
        """A new revision of the same definition: a draft from `revision`, `change(body)` applied, frozen."""
        d = self.draft_from(revision)
        body = json.loads(json.dumps(d["body"]))
        change(body)
        self.save(d, body)
        return self.freeze(d)

    def validate(self, draft):
        return self.r(service.validate_draft, self.actor, draft["draft"])

    def freeze(self, draft):
        cur = self.r(service.get_draft, self.actor, draft["draft"])
        return self.w(service.freeze, self.actor, draft["draft"], {"generation": cur["generation"],
                                                                    "requestId": self.key("f")})

    def component(self, kind, name, body):
        return self.freeze(self.draft(kind, name, body))

    def input(self, port, type_, value):
        return self.w(service.freeze_input, self.actor, {"project": self.project, "port": port, "type": type_,
                                                         "value": value, "requestId": self.key("i")})["inputVersion"]

    def skill(self, name, text, extra=None):
        files = {"SKILL.md": {"text": text}, **(extra or {})}
        root = next(line[5:].strip() for line in text.splitlines() if line.startswith("name:"))
        return self.component("skill", name, {"root": root, "files": files})

    def model(self, name, settings=None, provider="provider.expr@1"):
        return self.component("model", name, {"provider": provider, "settings": settings or {}})

    def agent(self, name, iface, skill_text, settings=None, instructions=""):
        sk = self.skill(name + " skill", skill_text)
        mo = self.model(name + " model", settings)
        ag = self.component("agent", name, {"interface": iface, "instructions": instructions or f"You are {name}.",
                                            "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                            "policy": None})
        return {"skill": sk, "model": mo, "agent": ag}

    def take_agent(self, name="Take", settings=None):
        return self.agent(name, TAKE_IFACE, TAKE_SKILL, settings)

    # ------------------------------------------------------------ running
    def launch(self, rev, inputs, mode="normal", plan=None, drive=True, **extra):
        body = dict({"project": self.project, "requestId": self.key("run"), "revision": rev, "inputs": inputs,
                     "mode": mode}, **extra)
        if plan is not None:
            body["plan"] = plan
        rid = runs.launch(self.host, self.actor, body)["run"]
        if drive:
            self.drive(rid)
        return rid

    def drive(self, rid):
        return asyncio.run(runs.drive(self.host, rid))

    def run(self, rid):
        return runs.get_run(self.host, self.actor, rid)

    def events(self, rid):
        return runs.events(self.host, self.actor, rid)

    def outputs(self, rid):
        out = self.run(rid)["outputs"] or {}
        return out.get("outputs", out)


def agent_node(agent_rev, ins, outs, nxt):
    return {"kind": "agent", "handler": f"agent.{agent_rev}", "in": ins, "out": outs, "next": nxt}


def s1_graph(agent_rev, b_width="small"):
    """Section 6A step 2: flat root A -> B -> End."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "A", "returns": ["completed"],
        "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                 "large": {"type": "Integer", "input": "large"},
                 "a_left": {"type": "Integer"}, "a_taken": {"type": "Integer"},
                 "b_left": {"type": "Integer"}, "b_taken": {"type": "Integer"},
                 "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"}},
        "nodes": {
            "A": agent_node(agent_rev, {"remaining": "count", "width": "small"}, {"left": "a_left", "taken": "a_taken"},
                            {"done": {"node": "B"}}),
            "B": agent_node(agent_rev, {"remaining": "a_left", "width": b_width}, {"left": "b_left", "taken": "b_taken"},
                            {"done": {"node": "End"}}),
            "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "b_left", "taken": "b_taken"},
                    "out": {"left": "r_left", "taken": "r_taken"}},
        }}


STATUS_BY_REASON = {"empty": "completed", "budget_exhausted": "partial"}


def loop_graph(a_node, b_node=None, limit=4):
    """Section 6B: A and B grouped in a Loop (slot `remaining` from count, fed back from B.left at A), a Decision
    B.left == 0 and a Branch (true exits `empty`, false repeats at A); End maps the two reasons to completed / partial.
    `a_node(ins, outs, nxt)` / `b_node` build the two sites (a leaf agent or a workflow-backed Agent)."""
    b_node = b_node or a_node
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Loop", "returns": ["completed", "partial"],
        "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                 "zero": {"type": "Integer", "literal": 0},
                 "statusByReason": {"type": "StatusMap", "literal": STATUS_BY_REASON},
                 "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"}, "why": {"type": "ExitReason"},
                 "o_left": {"type": "Integer"}, "o_taken": {"type": "Integer"}},
        "nodes": {
            "Loop": {
                "kind": "loop", "entry": "A", "maxIterations": limit, "iteration": "round",
                "slots": {"remaining": {"initial": "count", "current": "rem", "feedback": {"A": "b_left"}}},
                "data": {"round": {"type": "Iteration"}, "rem": {"type": "Integer"},
                         "a_left": {"type": "Integer"}, "a_taken": {"type": "Integer"},
                         "b_left": {"type": "Integer"}, "b_taken": {"type": "Integer"},
                         "is_zero": {"type": "Boolean"}, "case": {"type": "Text"}},
                "nodes": {
                    "A": a_node({"remaining": "rem", "width": "small"}, {"left": "a_left", "taken": "a_taken"},
                                {"done": {"node": "B"}}),
                    "B": b_node({"remaining": "a_left", "width": "small"}, {"left": "b_left", "taken": "b_taken"},
                                {"done": {"node": "Zero"}}),
                    "Zero": {"kind": "decision", "op": "eq", "in": {"left": "b_left", "right": "zero"},
                             "out": {"value": "is_zero"}, "next": {"done": {"node": "Empty"}}},
                    "Empty": {"kind": "branch", "in": {"selector": "is_zero"}, "out": {"selected": "case"},
                              "next": {"true": {"exit": "empty"}, "false": {"repeat": "A"}}},
                },
                "publish": {"empty": {"left": "b_left", "taken": "b_taken"},
                            "budget_exhausted": {"left": "b_left", "taken": "b_taken"}},
                "out": {"left": "r_left", "taken": "r_taken", "reason": "why"},
                "next": {"empty": "End", "budget_exhausted": "End"}},
            "End": {"kind": "end", "handler": "core.pair-loop-end@1",
                    "in": {"left": "r_left", "taken": "r_taken", "reason": "why", "statusByReason": "statusByReason"},
                    "out": {"left": "o_left", "taken": "o_taken"}},
        }}


def leaf(agent_rev):
    return lambda ins, outs, nxt: agent_node(agent_rev, ins, outs, nxt)


def call(frozen, returns=("completed",)):
    """A workflowAgent site calling the frozen workflow revision (`{definition, number}` of a freeze); its raw
    `completed` return is mapped to the caller's `done` destination by `next`."""
    ref = {"id": frozen["definition"], "revision": frozen["number"]}
    return lambda ins, outs, nxt: {"kind": "workflowAgent", "workflow": dict(ref), "in": ins,
                                   "out": outs, "next": {r: nxt["done"] for r in returns}}


def w_graph(agent_rev):
    """Section 6A step 4: A converted to a workflow-backed Agent W (the leaf, a pass-through, End)."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "A", "returns": ["completed"],
        "data": {"remaining": {"type": "Integer", "input": "remaining"}, "width": {"type": "Integer", "input": "width"},
                 "a_left": {"type": "Integer"}, "a_taken": {"type": "Integer"},
                 "p_left": {"type": "Integer"}, "p_taken": {"type": "Integer"},
                 "left": {"type": "Integer"}, "taken": {"type": "Integer"}},
        "nodes": {
            "A": agent_node(agent_rev, {"remaining": "remaining", "width": "width"}, {"left": "a_left", "taken": "a_taken"},
                            {"done": {"node": "Pass"}}),
            "Pass": {"kind": "task", "handler": "core.pair-pass@1", "in": {"left": "a_left", "taken": "a_taken"},
                     "out": {"left": "p_left", "taken": "p_taken"}, "next": {"done": {"node": "End"}}},
            "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "p_left", "taken": "p_taken"},
                    "out": {"left": "left", "taken": "taken"}},
        }}


def enclosing_graph(w_frozen, limit=3):
    """Section 6C: a workflow whose local Loop calls W twice per invocation (left carried into remaining), exiting
    `done` when its local iteration reaches 2 and returning the last pair; an exhausted budget returns partial."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Local", "returns": ["completed", "partial"],
        "data": {"remaining": {"type": "Integer", "input": "remaining"}, "width": {"type": "Integer", "input": "width"},
                 "two": {"type": "Iteration", "literal": 2},
                 "statusByReason": {"type": "StatusMap", "literal": {"done": "completed", "budget_exhausted": "partial"}},
                 "l_left": {"type": "Integer"}, "l_taken": {"type": "Integer"}, "why": {"type": "ExitReason"},
                 "left": {"type": "Integer"}, "taken": {"type": "Integer"}},
        "nodes": {
            "Local": {
                "kind": "loop", "entry": "W", "maxIterations": limit, "iteration": "it",
                "slots": {"remaining": {"initial": "remaining", "current": "lrem", "feedback": {"W": "w_left"}}},
                "data": {"it": {"type": "Iteration"}, "lrem": {"type": "Integer"}, "w_left": {"type": "Integer"},
                         "w_taken": {"type": "Integer"}, "second": {"type": "Boolean"}, "case": {"type": "Text"}},
                "nodes": {
                    "W": call(w_frozen)({"remaining": "lrem", "width": "width"}, {"left": "w_left", "taken": "w_taken"},
                                        {"done": {"node": "Second"}}),
                    "Second": {"kind": "decision", "op": "eq", "in": {"left": "it", "right": "two"},
                               "out": {"value": "second"}, "next": {"done": {"node": "Exit"}}},
                    "Exit": {"kind": "branch", "in": {"selector": "second"}, "out": {"selected": "case"},
                             "next": {"true": {"exit": "done"}, "false": {"repeat": "W"}}},
                },
                "publish": {"done": {"left": "w_left", "taken": "w_taken"},
                            "budget_exhausted": {"left": "w_left", "taken": "w_taken"}},
                "out": {"left": "l_left", "taken": "l_taken", "reason": "why"},
                "next": {"done": "End", "budget_exhausted": "End"}},
            "End": {"kind": "end", "handler": "core.pair-loop-end@1",
                    "in": {"left": "l_left", "taken": "l_taken", "reason": "why", "statusByReason": "statusByReason"},
                    "out": {"left": "left", "taken": "taken"}},
        }}


def approval_graph(agent_rev):
    """Section 6C, approval and parallel paths: a Fork runs the leaf on the input in one arm and an approval Wait in
    the other; an approved subject is recorded by the protected action, a refused one is not. The Join reads the
    check arm's result."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Fork", "returns": ["completed"],
        "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                 "subject": {"type": "Text", "input": "subject"},
                 "opened": {"type": "ArmList"}, "arrived": {"type": "ArmList"},
                 "a_left": {"type": "Integer"}, "a_taken": {"type": "Integer"}, "receipt": {"type": "Text"},
                 "reviewer": {"type": "Text"},
                 "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"}},
        "nodes": {
            "Fork": {"kind": "fork", "arms": [{"id": "check", "node": "A"}, {"id": "review", "node": "Approve"}],
                     "out": {"openedArms": "opened"}, "join": "Join"},
            "A": agent_node(agent_rev, {"remaining": "count", "width": "small"}, {"left": "a_left", "taken": "a_taken"},
                            {"done": {"node": "Join"}}),
            "Approve": {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "subject"},
                        "out": {"reviewer": "reviewer"},
                        "next": {"approved": {"node": "Record"}, "refused": {"node": "Join"},
                                 "timeout": {"node": "Join"}}},
            "Record": {"kind": "task", "handler": "core.record@1", "in": {"subject": "subject"},
                       "out": {"receipt": "receipt"}, "next": {"done": {"node": "Join"}}},
            "Join": {"kind": "join", "fork": "Fork", "in": {"left": "a_left"},
                     "out": {"completedArms": "arrived"}, "next": {"done": {"node": "Done"}}},
            "Done": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "a_left", "taken": "a_taken"},
                     "out": {"left": "r_left", "taken": "r_taken"}},
        }}
