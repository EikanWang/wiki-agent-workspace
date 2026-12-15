"""General-purpose implementations. No domain knowledge."""

from __future__ import annotations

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

    def resolve(ctx, values, payload):
        key = json.dumps(payload.get("value"))
        if key not in decisions:
            return None
        return NativeResult(decisions[key], {port: str(payload.get("actor") or "")}, note=f"{decisions[key]} by {payload.get('actor') or 'reply'}")
    return resolve


def _binary(fn):
    def factory(desc: dict[str, Any]):
        def run(ctx, values):
            return NativeResult("done", {"value": fn(values["left"], values["right"])})
        return run
    return factory


impl("core.add")(_binary(lambda a, b: a + b))
impl("core.max")(_binary(max))


def tokens(obj: Any) -> int:
    """A deterministic token estimate: one token per four bytes of canonical JSON (at least one)."""
    return max(1, (len(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()) + 3) // 4)


@provider("provider.expr")
class ExpressionProvider:
    """The deterministic local provider: it evaluates the pinned Skill's declared output expressions.

    Skill front matter: `parameters` (the input names it reads), `requires` {name: Boolean expression} checked
    before anything is produced, `outputs` {port: expression}, and optionally `outcome` or `outcomeWhen`
    {outcome: Boolean expression} (the first that holds)."""

    reports = ("input_tokens", "output_tokens")

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any]) -> tuple[str, dict[str, Any]]:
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
        values: dict[str, Any] = {}
        for port, source in outputs.items():
            try:
                values[port] = expr.run(str(source), bound)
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


@tool("tool.read")
def tool_read(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "echo": args}


@tool("tool.isolatedSink")
def isolated_sink(ctx: Any, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return ctx.sink_write(args)
