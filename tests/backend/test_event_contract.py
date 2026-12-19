"""The live events and the page's lists of them (frontend/src/api.ts): an EventSource delivers only the event types it
listens to, so GLOBAL_TYPES must hold every type the server publishes on the global stream (/api/v1/events) and
JOB_TYPES every type of a job's events (/api/v1/jobs/{id}/events), and neither may list a type that is never sent.

The server's types are read from its code, so each place that sends an event must name its type literally (or in a
dict assigned in the same function); a place this test cannot read fails it."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
API_TS = ROOT / "frontend" / "src" / "api.ts"
DEFAULT = "message"  # (main.py sends an event without a type as "message")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# JobManager's writers of a job's events, with the place of the event's type among their arguments
WRITERS = {"_emit": 1, "_append_event_locked": 2}


def listened(name: str) -> set[str]:
    m = re.search(rf"const {name} = \[(.*?)\];", API_TS.read_text("utf-8"), re.S)
    assert m, f"no {name} list in {API_TS}"
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def parse(source: str):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            child.parent = node
    return tree


def outer(node):
    """The functions and lambdas `node` is in, innermost first."""
    while (node := getattr(node, "parent", None)) is not None:
        if isinstance(node, (*FUNCTIONS, ast.Lambda)):
            yield node


def params(fn) -> list[str]:
    a = fn.args
    return [p.arg for p in a.posonlyargs + a.args + a.kwonlyargs]


def literal(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def calls_of(tree, name: str) -> list[ast.Call]:
    return [c for c in ast.walk(tree) if isinstance(c, ast.Call) and name in (getattr(c.func, "attr", None), getattr(c.func, "id", None))]


class Scan:
    def __init__(self):
        self.global_types: dict[str, list[str]] = {}
        self.job_types: dict[str, list[str]] = {}
        self.problems: list[str] = []

    def found(self, types: dict[str, list[str]], node, where: str) -> None:
        if (t := literal(node)) is None:
            self.problems.append(f"{where}: the type {ast.unparse(node)} is not a literal")
        else:
            types.setdefault(t, []).append(where)

    def event(self, arg, where: str) -> None:
        """A global event `arg`: a dict literal, or a variable of its function that is only assigned dict literals."""
        if isinstance(arg, ast.Dict) and all(isinstance(k, ast.Constant) for k in arg.keys):  # (no ** or computed key)
            t = next((v for k, v in zip(arg.keys, arg.values) if k.value == "type"), ast.Constant(DEFAULT))
            return self.found(self.global_types, t, where)
        fn = next(outer(arg), None)
        if isinstance(arg, ast.Name) and fn is not None:
            values = [n.value for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
                      and any(isinstance(t, ast.Name) and t.id == arg.id for t in getattr(n, "targets", [getattr(n, "target", None)]))]
            if values and all(isinstance(v, ast.Dict) for v in values):
                for v in values:
                    self.event(v, where)
                return
        self.problems.append(f"{where}: cannot tell the type of the event {ast.unparse(arg)}")

    def module(self, name: str, tree) -> None:
        wrappers: dict[str, int] = {}  # this module's functions that publish their argument: the argument's place
        for call in [n for n in ast.walk(tree) if isinstance(n, ast.Call)]:
            where, f, args = f"{name}:{call.lineno}", call.func, call.args
            fn = next(outer(call), None)
            # a global event: bus.publish("global", event), loop.call_soon_threadsafe(bus.publish, "global", event)
            event = None
            if isinstance(f, ast.Attribute) and f.attr == "publish" and len(args) >= 2 and literal(args[0]) == "global":
                event = args[1]
            elif (isinstance(f, ast.Attribute) and f.attr == "call_soon_threadsafe" and len(args) == 3
                  and getattr(args[0], "attr", None) == "publish" and literal(args[1]) == "global"):
                event = args[2]
            if isinstance(event, ast.Name) and isinstance(fn, FUNCTIONS) and event.id in params(fn):
                wrappers[fn.name] = params(fn).index(event.id) - (params(fn)[:1] == ["self"])
            elif event is not None:
                self.event(event, where)
            # a job's event: self._emit(job_id, type, payload) and the `emit(type, payload)` of a job's runner
            if isinstance(f, ast.Attribute) and f.attr in WRITERS and len(args) > WRITERS[f.attr]:
                t = args[WRITERS[f.attr]]
                passed_on = isinstance(t, ast.Name) and fn is not None and t.id in params(fn) and (
                    isinstance(fn, FUNCTIONS) and fn.name in WRITERS  # (the writer's own)
                    or isinstance(fn, ast.Lambda) and getattr(getattr(fn.parent, "func", None), "id", None) == "runner")  # (the runner's emit)
                if not passed_on:
                    self.found(self.job_types, t, where)
            if getattr(f, "id", None) == "emit" and any(isinstance(o, FUNCTIONS) and "emit" in params(o) for o in outer(call)):
                self.found(self.job_types, args[0] if args else call, where)
        for fn in ast.walk(tree):
            # a job's runner reports its events through `emit(type, payload)`: under another name they would go unseen
            if isinstance(fn, FUNCTIONS) and fn.name == "runner" and params(fn)[:1] != ["emit"]:
                self.problems.append(f"{name}:{fn.lineno}: the first parameter of a job's runner must be called emit")
        for wrapper, i in wrappers.items():
            calls = calls_of(tree, wrapper)
            if not wrapper.startswith("_") or not calls:
                self.problems.append(f"{name}: {wrapper}() publishes its argument, so it must be private and called here")
            for c in calls:
                if len(c.args) > i:
                    self.event(c.args[i], f"{name}:{c.lineno}")
                else:
                    self.problems.append(f"{name}:{c.lineno}: cannot find the event given to {wrapper}()")


def test_the_page_listens_to_every_live_event_the_server_sends_and_to_no_other():
    s = Scan()
    for path in sorted(APP.rglob("*.py")):
        s.module(path.relative_to(ROOT).as_posix(), parse(path.read_text("utf-8")))
    assert not s.problems, "\n".join(s.problems)
    # (the scan sees the senders it must: wrappers of the global events, the runners of jobs)
    assert {"watcher_ready", "tree_changed", "bench_run", "named_workspace_changed", "lock_violation"} <= set(s.global_types)
    assert {"queued", "turn_model", "lock_violation", "agent_system", "completed"} <= set(s.job_types)

    sent, heard = set(s.global_types), listened("GLOBAL_TYPES")
    unheard = {t: s.global_types[t] for t in sorted(sent - heard)}
    assert not unheard, f"global events the page never receives (add them to GLOBAL_TYPES in api.ts): {unheard}"
    assert not heard - sent - {DEFAULT}, f"GLOBAL_TYPES lists types the server never sends: {sorted(heard - sent - {DEFAULT})}"

    sent, heard = set(s.job_types), listened("JOB_TYPES")
    unheard = {t: s.job_types[t] for t in sorted(sent - heard)}
    assert not unheard, f"job events the page never receives (add them to JOB_TYPES in api.ts): {unheard}"
    assert not heard - sent, f"JOB_TYPES lists types no job sends: {sorted(heard - sent)}"


def test_a_sender_the_scan_cannot_read_fails_it():
    s = Scan()
    s.module("m.py", parse(
        "def f(bus, kind, ev):\n"
        "    bus.publish('global', {'type': kind})\n"
        "    bus.publish('global', ev)\n"
        "    bus.publish('global', make())\n"
        "    def relay(event):\n"
        "        bus.publish('global', event)\n"
        "    relay({'type': 'x'})\n"
        "    async def runner(report):\n"
        "        report('delta', {})\n"
        "    self._emit(job, kind, {})\n"
        "    def _quiet(event):\n"
        "        bus.publish('global', event)\n"
        "    _quiet({'id': 1})\n"))
    assert sorted(s.problems) == [
        "m.py: f() publishes its argument, so it must be private and called here",
        "m.py: relay() publishes its argument, so it must be private and called here",
        "m.py:10: the type kind is not a literal",
        "m.py:2: the type kind is not a literal",
        "m.py:4: cannot tell the type of the event make()",
        "m.py:8: the first parameter of a job's runner must be called emit",
    ]
    assert s.global_types == {"x": ["m.py:7"], DEFAULT: ["m.py:13"]}
