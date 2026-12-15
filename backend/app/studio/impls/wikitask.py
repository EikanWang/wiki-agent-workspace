"""Glue between the intake pack and the Wiki pack (`catalog/wikitask.json`): the trusted adapter from a sealed
TaskSpec to the Wiki review's unchanged `WikiQuestion` input, a status-projecting End for a compatible review
revision, and the response formatter. The subquestion wording and permitted scopes come from the author's
`WikiTaskProfile` literal; nothing here knows a sentence or an answer."""

from __future__ import annotations

import re
from typing import Any

from ...workflows.adapters import InvalidOutput
from ...workflows.native.registry import NativeResult, Rejected
from . import impl
from .intake import _spec
from .wiki import render as _wiki_render


def _fill(template: str, params: dict[str, Any]) -> str:
    def one(m: re.Match) -> str:
        v = params.get(m.group(1))
        if v is None:
            raise InvalidOutput(f"the profile template names {m.group(1)!r}, which the TaskSpec does not carry")
        return ", ".join(v) if isinstance(v, list) else f"{v['value']:g} {v['unit']}" if isinstance(v, dict) else str(v)
    return re.sub(r"\{([A-Za-z][A-Za-z0-9_]*)\}", one, template)


@impl("wikitask.question")
def question(desc: dict[str, Any]):
    def run(ctx, values):
        spec, prof = _spec(ctx, values["result"]), values["profile"]
        if spec["taskType"] != prof["taskType"]:
            raise InvalidOutput(f"a {spec['taskType']} task is not a {prof['taskType']} review")
        params = spec["parameters"]
        scope = params.get(prof["scopeField"])
        if scope not in prof["scopes"]:
            raise Rejected("scope_not_permitted", f"{scope!r} is not a permitted scope of this review",
                           [{"path": prof["scopeField"], "code": "scope_not_permitted", "message": str(scope)}])
        asked = params.get(prof["inquiryField"]) or []
        subs = [q for q in prof["questions"] if q["flag"] in asked]
        if not subs:
            raise Rejected("no_inquiry", "the task requests none of the profile's inquiries",
                           [{"path": prof["inquiryField"], "code": "no_inquiry", "message": "nothing to review"}])
        return NativeResult("done", {"question": {
            "text": _fill(prof["textTemplate"], params),
            "questions": [{"id": q["id"], "text": _fill(q["template"], params)} for q in subs],
            "targetScope": scope, "scopes": list(prof["scopes"]), "prefix": prof["prefix"]}})
    return run


@impl("wikitask.render")
def render(desc: dict[str, Any]):
    inner = _wiki_render(desc)

    def run(ctx, values):
        res = inner(ctx, values)
        return NativeResult("end", dict(res.outputs, status=res.status, reason=values["reason"]), status=res.status)
    return run


@impl("wikitask.respond")
def respond(desc: dict[str, Any]):
    def run(ctx, values):
        if values["status"] not in ("completed", "partial"):
            raise InvalidOutput(f"a review return is completed or partial, not {values['status']}")
        cites = values["citations"]
        return NativeResult("done", {"response": {
            "text": values["document"]["text"], "citations": [f"{c['claimId']}: {c['citation']}" for c in cites],
            "unresolved": list(values["unresolved"]), "outcome": values["status"], "reason": values["reason"],
            "sources": sorted({f"{c['sourceRef']}@{c['sourceRevision']}" for c in cites})}})
    return run
