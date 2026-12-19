"""General-purpose implementations. No domain knowledge."""

from __future__ import annotations

import html
import json
from typing import Any

from ...workflows.native.registry import NativeResult, Rejected
from . import expr
from . import impl, provider, tool


def _outputs(ctx: Any, outcome: str, values: dict[str, Any]) -> dict[str, Any]:
    return {p: values[p] for p in ctx.handler.outcomes[outcome] if p in values}


@impl("core.select")
def select(desc: dict[str, Any]):
    """Each output port is the input of the same name (a typed pass-through, or an End returning its inputs)."""
    end = desc["kind"] == "end"
    outcome = "end" if end else next(iter(desc["outcomes"]))
    status = (desc.get("statuses") or [None])[0]

    def run(ctx, values):
        return NativeResult(outcome, _outputs(ctx, outcome, values), status=status if end else None)
    return run


@impl("core.documentEnd")
def document_end(desc: dict[str, Any]):
    media = desc["mediaType"]

    def run(ctx, values):
        text = values["text"]
        if media == "application/json":
            text = json.dumps({"text": text}, ensure_ascii=False)
        elif media == "text/html":
            text = f"<pre>{html.escape(text, quote=False)}</pre>"
        elif media == "application/xml":
            text = f"<text>{html.escape(text, quote=False)}</text>"
        return NativeResult("end", {"text": {"mediaType": media, "text": text}}, status="completed")
    return run


def document_answer(doc: dict[str, str]) -> str:
    """Recover the original answer for discussions from a document End's output."""
    media, text = doc["mediaType"], doc["text"]
    if media == "application/json":
        return json.loads(text)["text"]
    if media == "text/html":
        return html.unescape(text.removeprefix("<pre>").removesuffix("</pre>"))
    if media == "application/xml":
        return html.unescape(text.removeprefix("<text>").removesuffix("</text>"))
    return text


@impl("core.statusByReason")
def status_by_reason(desc: dict[str, Any]):
    """An End whose run status is looked up from the Loop's exit reason in its `statusByReason` input (a typed map,
    usually a literal of the graph)."""
    def run(ctx, values):
        mapping = values.get("statusByReason") or {}
        reason = values.get("reason")
        if reason not in mapping:
            raise Rejected("unmapped_reason", f"no status for the exit reason {reason!r}",
                           [{"path": "reason", "code": "unmapped_reason", "message": "map it in statusByReason"}])
        return NativeResult("end", _outputs(ctx, "end", values), status=mapping[reason], note=f"{mapping[reason]} / {reason}")
    return run


@impl("core.answer")
def answer(desc: dict[str, Any]):
    """A Wait resolved by a delivered reply: the payload's `value` becomes the single output of the first
    non-timeout outcome (a clarification answer, an approval decision)."""
    outcome = next(k for k in desc["outcomes"] if k != "timeout")
    port = desc["outcomes"][outcome][0]

    def resolve(ctx, values, payload):
        return NativeResult(outcome, {port: payload.get("value")}, note=f"{outcome} by {payload.get('actor') or 'reply'}")
    return resolve


@impl("core.isolatedWrite")
def isolated_write(desc: dict[str, Any]):
    """A protected action: records its inputs in the store's isolated sink once per operation (under the engine's
    durable intent key) and returns the receipt id. Nothing leaves the store."""
    port = next(iter(desc["outputs"]))

    async def run(ctx, values):
        sink = ctx.adapters.world.sink
        key = f"{ctx.op_id}#sink"
        got = await ctx.effect("sink", lambda: sink.write(ctx.run.root or ctx.run.id, key, desc["ref"], values),
                               lambda: sink.find(key), effect=desc["ref"])
        return NativeResult(next(iter(desc["outcomes"])), {port: got["effect"]})
    return run


@impl("core.decide")
def decide(desc: dict[str, Any]):
    """A Wait resolved by a delivered decision: `decisions` maps the reply value (JSON text of it) to the outcome,
    so the authored route of each decision is followed (and a refusal reaches no protected action); the single output
    is the deciding principal."""
    decisions = desc["decisions"]
    port = next(iter(desc["outputs"]))
    emit_value = desc.get("emit") == "value"  # the decision itself is the output (else the deciding principal)

    def resolve(ctx, values, payload):
        key = json.dumps(payload.get("value"))
        if key not in decisions:
            return None
        out = payload.get("value") if emit_value else str(payload.get("actor") or "")
        return NativeResult(decisions[key], {port: out}, note=f"{decisions[key]} by {payload.get('actor') or 'reply'}")
    return resolve


def _binary(fn):
    def factory(desc: dict[str, Any]):
        def run(ctx, values):
            return NativeResult("done", {"value": fn(values["left"], values["right"])})
        return run
    return factory


@impl("core.textAppend")
def text_append(desc: dict[str, Any]):
    """`text`, a blank line, then `more`; an empty part (only whitespace) is left out, with no separator."""
    def run(ctx, values):
        parts = [t for t in (values.get("text") or "", values.get("more") or "") if t.strip()]
        return NativeResult("done", {"text": "\n\n".join(p.strip("\n") for p in parts)})
    return run


impl("core.add")(_binary(lambda a, b: a + b))
impl("core.max")(_binary(max))


def tokens(obj: Any) -> int:
    """A deterministic token estimate: one token per four bytes of canonical JSON (at least one)."""
    return max(1, (len(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()) + 3) // 4)


@provider("provider.expr")
class ExpressionProvider:
    """The deterministic local provider: it evaluates the pinned Skill's declared output expressions.

    Skill front matter: `parameters` (the input names it reads), `requires` {name: Boolean expression} checked
    before anything is produced, `outputs` {port: expression, or {field: expression} for a record}, and
    optionally `outcome` or `outcomeWhen` {outcome: Boolean expression} (the first that holds).

    `steps` (optional) run in order before the outputs, each through the host's Toolbox and bound under its `as`
    name: `call` (a tool action with `args` {name: expression}), `remember` (a key and a `value` expression),
    `recall` (a key), `private` (a file of the bound Skill, optionally naming another `skill`) or `artifact` (an
    expression giving a record reference). A refused step fails the call unless it is `optional` (then it is bound
    to {status: denied, reason})."""

    reports = ("input_tokens", "output_tokens")
    uses_tools = True
    double = True  # a deterministic test double (`impls.is_double`)
    models = ("expr-local",)  # the model identities it serves (the first answers an unnamed request)

    def _steps(self, steps: Any, bound: dict[str, Any], toolbox: Any) -> None:
        from ...workflows.isolation import Denied

        if not isinstance(steps, list):
            raise Rejected("invalid_skill", "steps is a list", [{"path": "steps", "code": "invalid_skill",
                                                                 "message": "a list of steps"}])
        if steps and toolbox is None:
            raise Rejected("invalid_skill", "this provider call has no toolbox", [{"path": "steps", "code": "invalid_skill",
                                                                                 "message": "no toolbox"}])

        def ev(source: Any) -> Any:
            try:
                return expr.run(str(source), bound)
            except expr.ExprError as e:
                raise Rejected("expression_error", str(e), [{"path": "steps", "code": "expression_error",
                                                             "message": str(e)}])
        for i, st in enumerate(steps):
            if not isinstance(st, dict):
                continue
            try:
                if "call" in st:
                    got = toolbox.call(str(st["call"]), {k: ev(v) for k, v in (st.get("args") or {}).items()})
                elif "remember" in st:
                    got = toolbox.remember(str(st["remember"]), ev(st.get("value", "null")))
                elif "recall" in st:
                    got = toolbox.recall(str(st["recall"]))
                elif "private" in st:
                    got = toolbox.private(str(st["private"]), st.get("skill"))
                elif "artifact" in st:
                    got = toolbox.artifact(ev(st["artifact"]))
                else:
                    raise Rejected("invalid_skill", f"step {i} names no action",
                                   [{"path": f"steps[{i}]", "code": "invalid_skill", "message": "unknown step"}])
            except Denied as exc:
                if not st.get("optional"):
                    raise
                got = {"status": "denied", "reason": str(exc)}
            except LookupError as exc:
                if not st.get("optional"):
                    raise Rejected("tool_failed", str(exc), [{"path": f"steps[{i}]", "code": "tool_failed",
                                                              "message": str(exc)}])
                got = {"status": "failed", "reason": str(exc)}
            if st.get("as"):
                bound[str(st["as"])] = got

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any],
               toolbox: Any = None) -> tuple[str, dict[str, Any]]:
        # (spelled on the class: a test double may borrow this method without inheriting the rest)
        bound = ExpressionProvider.bind(self, meta, data)
        ExpressionProvider._steps(self, meta.get("steps") or [], bound, toolbox)
        return ExpressionProvider.evaluate(self, meta, bound)

    def bind(self, meta: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
        """The declared parameters, after every `requires` rule holds."""
        outputs = meta.get("outputs") or {}
        if not isinstance(outputs, dict) or not outputs:
            raise Rejected("invalid_skill", "the Skill declares no outputs", [{"path": "SKILL.md", "code": "invalid_skill",
                                                                               "message": "declare outputs"}])
        params = meta.get("parameters") or list(data)
        missing = [p for p in params if p not in data]
        if missing:
            raise Rejected("missing_input", f"missing {', '.join(missing)}",
                           [{"path": p, "code": "missing_input", "message": "not bound"} for p in missing])
        bound = {k: data[k] for k in params}
        for name, rule in (meta.get("requires") or {}).items():
            try:
                ok = expr.run(str(rule), bound)
            except expr.ExprError as e:
                raise Rejected("expression_error", str(e), [{"path": f"requires.{name}", "code": "expression_error",
                                                             "message": str(e)}])
            if ok is not True:
                raise Rejected("precondition_failed", f"{name}: {rule}",
                               [{"path": f"requires.{name}", "code": "precondition_failed", "message": str(rule)}])
        return bound

    def evaluate(self, meta: dict[str, Any], bound: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """The outcome and the declared output expressions over `bound`."""
        outputs = meta.get("outputs") or {}
        values: dict[str, Any] = {}
        def value(source: Any) -> Any:  # a mapping of expressions is a record of their values
            return {k: value(v) for k, v in source.items()} if isinstance(source, dict) else expr.run(str(source), bound)
        for port, source in outputs.items():
            try:
                values[port] = value(source)
            except expr.ExprError as e:
                raise Rejected("expression_error", f"{port}: {e}", [{"path": f"outputs.{port}", "code": "expression_error",
                                                                    "message": str(e)}])
        outcome = meta.get("outcome", "done")
        for name, rule in (meta.get("outcomeWhen") or {}).items():
            if expr.run(str(rule), {**bound, **values}) is True:
                outcome = name
                break
        return outcome, values

    def usage(self, request: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"metric": "input_tokens", "report": "final", "value": tokens(request.get("data")), "unit": "token"},
                {"metric": "output_tokens", "report": "final", "value": tokens(reply.get("data")), "unit": "token"}]


def _skill_error(path: str, message: str) -> Rejected:
    return Rejected("invalid_skill", message, [{"path": path, "code": "invalid_skill", "message": message}])


@provider("provider.tools")
class ToolProvider(ExpressionProvider):
    """The deterministic local provider that calls tools: the expression provider, with the tool calls the Skill
    declares made through the host's Toolbox (exactly the Agent's granted tools, narrowed by the call site) between
    the `requires` check and the outputs.

    Skill front matter, besides the expression provider's: `tools`, a list of calls in order, each {action, args
    {name: expression over the parameters}, credential? (a secret reference of the Agent: the host resolves it for
    the tool at use; the value never reaches the Skill), as? (the name the call's result is bound to for the later
    calls and the outputs), optional? (a refused or failed optional call binds null and the Agent goes on; otherwise
    a refusal fails the run with access_denied and a failure is a rejected reply)}."""

    uses_tools = True
    models = ("tools-local",)  # the model identities it serves (the first answers an unnamed request)

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any],
               toolbox: Any = None) -> tuple[str, dict[str, Any]]:
        from ...workflows.isolation import Denied

        bound = self.bind(meta, data)
        calls = meta.get("tools") or []
        if not isinstance(calls, list):
            raise _skill_error("tools", "tools is a list of tool calls")
        for i, c in enumerate(calls):
            where = f"tools[{i}]"
            if not isinstance(c, dict) or not isinstance(c.get("action"), str):
                raise _skill_error(where, "a tool call names its action")
            if toolbox is None:
                raise Rejected("tools_unavailable", "no toolbox", [{"path": where, "code": "tools_unavailable"}])
            args: dict[str, Any] = {}
            for name, source in (c.get("args") or {}).items():
                try:
                    args[str(name)] = expr.run(str(source), bound)
                except expr.ExprError as e:
                    raise Rejected("expression_error", f"{where}.args.{name}: {e}",
                                   [{"path": f"{where}.args.{name}", "code": "expression_error", "message": str(e)}])
            try:
                r = toolbox.call(c["action"], args, credential=c.get("credential"))
            except Denied:
                if not c.get("optional"):
                    raise
                r = {"status": "denied", "result": None}
            if r["status"] != "ok" and not c.get("optional"):
                raise Rejected("tool_failed", f"{c['action']}: {r.get('reason')}",
                               [{"path": where, "code": "tool_failed", "message": str(r.get("reason"))}])
            if isinstance(c.get("as"), str):
                bound[c["as"]] = r["result"] if r["status"] == "ok" else None
        return self.evaluate(meta, bound)


@tool("tool.read")
def tool_read(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "echo": args}


@tool("tool.isolatedSink")
def isolated_sink(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return ctx.sink_write(args, config.get("ref") or "tool")


@tool("tool.signedRead")
def signed_read(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Its arguments and their HMAC-SHA256 under the call's credential (as an authenticated read would send it); the
    credential value itself is never returned."""
    import hashlib
    import hmac

    key = ctx.credential()
    body = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return {"ok": True, "echo": args, "signature": hmac.new(key.encode(), body, hashlib.sha256).hexdigest()}


def _sources(ctx: Any) -> list[dict[str, Any]]:
    """The Sources the running call sees (`sources.visible`): the project's project-scope Sources and those pinned by
    the calling Tool or its Agent."""
    from .. import sources

    pins = (getattr(ctx, "current", None) or {}).get("sources") or []
    return ctx.host.session.read(sources.visible, ctx.project, pins)


@tool("source.list")
def source_list(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    from .. import sources

    return sources.list_files(_sources(ctx), args)


@tool("source.read")
def source_read(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    from .. import sources

    return sources.read_file(_sources(ctx), args)


@tool("source.search")
def source_search(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    from .. import sources

    return sources.search_files(_sources(ctx), args)
