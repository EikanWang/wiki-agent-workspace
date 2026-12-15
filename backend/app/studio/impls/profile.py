"""The profile pack (`catalog/profile.json`): the trusted projection task Project (a record narrowed to the fields and
keyed rows a reviewed map selects, in selection order), the row projection Pick row (one keyed row of a collection
field exposed to another consumer as a typed value) and a deterministic test provider for the analyst role.

Both tasks are site-typed (`"ports": "site"`, `"siteOutputs": true`): a node's ports are the data it reads and
writes, so the source, the projected view and the row keep the project's own types (their units included). The
pack holds no graph, wiring, sample or answer: the author draws the graph and enters the map as a literal.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from ...workflows.native.registry import NativeResult, Rejected
from ...workflows.native.types import check, field_of, resolve
from . import impl, provider
from .core import tokens

def _ports(ctx: Any, special: str) -> tuple[str, str, str]:
    """(the port holding the selection literal, the source port, the output port) of a site of a projection task."""
    sel = next((p for p, port in ctx.handler.inputs.items() if port.type == special), None)
    src = next((p for p in ctx.handler.inputs if p != sel), None)
    out = next(iter(ctx.handler.outputs), None)
    if sel is None or src is None or out is None:
        raise Rejected("invalid_site", f"a projection site reads one {special} literal and one source, and writes one "
                                       "output", [{"path": "in", "code": "invalid_site", "message": f"bind a {special}"}])
    return sel, src, out


def sample_rules(rows: list[Any], path: str) -> list[dict[str, Any]]:
    """The measurement rules of a row: a percentage within 0–100, a non-negative rate per second."""
    out = []
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("value"), (int, float)) or isinstance(r.get("value"), bool):
            continue
        v, p = r["value"], f"{path}[id={r.get('id')}].value"
        if not math.isfinite(v):
            continue
        if r.get("unit") == "%" and not 0 <= v <= 100:
            out.append({"path": p, "code": "out_of_range", "message": f"a percentage is within 0–100, not {v!r}"})
        if isinstance(r.get("unit"), str) and r["unit"].endswith("/s") and v < 0:
            out.append({"path": p, "code": "out_of_range", "message": f"a rate is not negative ({v!r})"})
    return out


def project(types: dict[str, Any], value: Any, sel: dict[str, Any], source_type: str,
            target_type: str) -> tuple[Any, list[dict[str, Any]]]:
    """The projected view of a full record (None and the diagnostics when the record or the selection is invalid).
    The record is checked against its type first; then each `include` field is copied, a keyed collection keeping
    only the rows whose key is in `requiredIds`, in selection order (never by position), with only `itemFields`. A
    selected key the record lacks is an error; nothing is added implicitly and a restricted field is never copied."""
    diags = check(value, {"ref": source_type}, types)
    if diags:
        return None, diags
    src = resolve({"ref": source_type}, types)
    out: dict[str, Any] = {}
    for fid in sel.get("include") or []:
        f = field_of(src, fid)
        if f is None or f.get("visibility", "public") != "public":
            diags.append({"path": fid, "code": "not_projectable", "message": f"{fid!r} is not a public field of {source_type}"})
            continue
        if fid not in value:
            continue
        t = resolve(f["type"], types)
        if t.get("kind") == "collection":
            key, item = t.get("key") or "id", resolve(t["item"], types)
            diags += sample_rules(value[fid], fid)
            hidden = [k for k in sel.get("itemFields") or [] if (field_of(item, k) or {}).get("visibility", "public") != "public"]
            if hidden:
                diags += [{"path": f"{fid}[].{k}", "code": "not_projectable",
                           "message": f"{k!r} is not a public field of the rows of {fid}"} for k in hidden]
                continue
            rows: dict[Any, Any] = {}
            for r in value[fid]:
                if isinstance(r, dict) and r.get(key) in rows:
                    diags.append({"path": f"{fid}[{key}={r.get(key)}]", "code": "duplicate_key",
                                  "message": f"{key} {r.get(key)!r} appears twice in {fid}"})
                elif isinstance(r, dict):
                    rows[r.get(key)] = r
            picked = []
            for want in sel.get("requiredIds") or []:
                if want not in rows:
                    diags.append({"path": f"{fid}[{key}={want}]", "code": "missing_selected_id",
                                  "message": f"the selected {key} {want!r} is absent from {fid} (present: "
                                             f"{', '.join(map(str, rows)) or 'none'})"})
                    continue
                picked.append({k: copy.deepcopy(rows[want][k]) for k in sel.get("itemFields") or [] if k in rows[want]})
            out[fid] = picked
        else:
            out[fid] = copy.deepcopy(value[fid])
    if diags:
        return None, diags
    bad = check(out, {"ref": target_type}, types)
    return (None, bad) if bad else (out, [])


def pick_row(types: dict[str, Any], value: Any, sel: dict[str, Any], source_type: str,
             target_type: str) -> tuple[Any, list[dict[str, Any]]]:
    """One keyed row of the collection field `sel.field` of a record, by `sel.key` = `sel.id` (never by position)."""
    src = resolve({"ref": source_type}, types)
    f = field_of(src, sel.get("field") or "")
    if f is None or f.get("visibility", "public") != "public":
        return None, [{"path": str(sel.get("field")), "code": "not_projectable",
                       "message": f"{sel.get('field')!r} is not a public field of {source_type}"}]
    rows = [r for r in (value or {}).get(sel["field"]) or [] if isinstance(r, dict) and r.get(sel.get("key") or "id") == sel.get("id")]
    if not rows:
        return None, [{"path": f"{sel['field']}[{sel.get('key') or 'id'}={sel.get('id')}]", "code": "missing_selected_id",
                       "message": f"the row {sel.get('id')!r} is absent from {sel['field']}"}]
    row = copy.deepcopy(rows[0])
    bad = check(row, {"ref": target_type}, types)
    return (None, bad) if bad else (row, [])


def _task(fn: Any, what: Any):
    def factory(desc: dict[str, Any]):
        special = desc["selection"]  # the type of the literal holding the reviewed selection

        def run(ctx, values):
            sel_p, src_p, out_p = _ports(ctx, special)
            types = ctx.registry.types
            got, diags = fn(types, values.get(src_p), values.get(sel_p) or {}, ctx.handler.inputs[src_p].type,
                            ctx.handler.outputs[out_p].type)
            if got is None:
                first = diags[0]
                raise Rejected("invalid_input", f"{src_p}.{first['path']}: {first['message']}",
                               [dict(d, path=f"{src_p}.{d['path']}" if d.get("path") else src_p) for d in diags])
            return NativeResult("done", {out_p: got}, note=what(values.get(sel_p) or {}, got),
                                decision={"selection": copy.deepcopy(values.get(sel_p))})
        return run
    return factory


impl("profile.project")(_task(project, lambda sel, got: f"projected {', '.join(sel.get('include') or [])}"
                              f" with {', '.join(map(str, sel.get('requiredIds') or [])) or 'no rows'}"))
impl("profile.pickRow")(_task(pick_row, lambda sel, got: f"row {sel.get('id')} of {sel.get('field')}"))


@provider("provider.profileScripted")
class ScriptedAnalyst:
    """A local stand-in for the analyst role: only the reply is scripted, from the data it was actually given. The
    Skill front matter names the ports (`measured`, default profile; `goal`, default goalUs; `output`, default
    analysis); the reply is {gapUs: latency − goal, usedIds: the row ids in the order received}."""

    reports = ("input_tokens", "output_tokens")
    models = ("profile-scripted",)  # the model identities it serves (the first answers an unnamed request)

    def usage(self, request: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"metric": "input_tokens", "report": "final", "value": tokens(request.get("data")), "unit": "token"},
                {"metric": "output_tokens", "report": "final", "value": tokens(reply.get("data")), "unit": "token"}]

    def answer(self, meta: dict[str, Any], data: dict[str, Any], settings: dict[str, Any]):
        view, goal = data.get(meta.get("measured") or "profile"), data.get(meta.get("goal") or "goalUs")
        if not isinstance(view, dict) or not isinstance(goal, (int, float)):
            raise Rejected("invalid_input", "the analyst reads a measured record and a goal",
                           [{"path": "data", "code": "invalid_input", "message": "bind the measured view and the goal"}])
        rows = next((v for v in view.values() if isinstance(v, list)), [])
        latency = next((v for k, v in view.items() if isinstance(v, (int, float)) and not isinstance(v, bool)), 0)
        return "done", {meta.get("output") or "analysis": {"gapUs": latency - goal,
                                                            "usedIds": [r.get("id") for r in rows if isinstance(r, dict)]}}
