"""The server side of the Agent Studio component editors (handoff docs/Component_Editors.md §1, §3, §4).

Isolated checks of one component, outside any run:

- a Model's prompt test: the settings and the pinned fields (model identifier, modalities, structured output, tool
  support, limits, connection) are checked against what the provider declares first (an unsupported option is
  refused at its field and nothing is called), then the provider implementation answers one explicit prompt (a
  Skill revision of the project) with explicit inputs under the Model's limits. Each capability is shown as
  requested, declared and observed, with a mismatch flagged, and the requested model identity beside the one the
  implementation answered as; no run, dispatch record or usage row is written;
- a Tool's preview (its pinned contract, the arguments checked against its typed input ports, and the decision of
  the chosen Policy) and its execution: a read on the given arguments, or a write that lands only in the store's
  isolated sink. A write the Policy does not grant is denied before the implementation is called. Every execution,
  also a denied one, leaves one audit record (`local_artifact`, kind `tool_call`), keyed by the request id so that a
  retried request finds its earlier record and sink write;
- a Policy's vocabulary (the host-grant registry, effects, the project's Roles and Tools, operations and limits) and
  its preview: each requested grant and rule beside its effective result on this host and the reason for a denial,
  and the decision for each Tool request (optionally as a Role, with arguments); a preview calls no provider and
  dispatches nothing;
- a typed value check (raw text included: a duplicate object key is a diagnostic, not a silently kept last value).

And the Skill package editor (`skill_packages.DraftStore`, WAW's editor store, one per store and project): a package
draft is made from a Studio Skill draft (its origin is the draft's base revision), or new, or imported; the editor
works on it exactly as on a WAW package draft, and its checked snapshot is adopted into the Studio Skill draft byte
for byte (`adopt`), to be validated and frozen by the ordinary routes.
"""

from __future__ import annotations

import base64
import binascii
import inspect
import json
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import Response

from .. import skill_packages as sp
from .. import skill_verification as sv
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError
from ..workflows.native.registry import Rejected
from ..workflows.native.types import check as check_value
from . import access, impls, modelspec, release, service, sources
from .host import _record_tool_call
from .release import canonical, digest_of

router = APIRouter()
P = "/stores/{name}/projects/{project}"
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _ctx(ctx: AppContext, name: str, request: Request):
    from .routes import _actor, _host

    h = _host(ctx, name)
    return h, _actor(request, h)


def _descs(db) -> dict[str, dict[str, Any]]:
    impls.load()
    return release.descriptors(db)


def _body_of(db, actor: str, project: str, ref: Any, kind: str, what: str) -> dict[str, Any] | None:
    """A component body given inline (an object) or as a revision id of the project (None: none given)."""
    if ref is None:
        return None
    if isinstance(ref, dict):
        return ref
    rev = service._project_rev(db, project, ref, kind)
    if rev is None:
        raise service.bad(f"{ref!r} is not a {kind} revision of this project", "unknown_revision", location=what)
    service.require_cap(db, actor, project, "read")
    return json.loads(rev["body"])


def _counts(db) -> dict[str, int]:
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("dispatch_record", "usage_observation", "run_meta", "effect_sink")}


# ====================================================================== Model
def model_test(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    service.require_cap(db, actor, project, "edit")
    model = _body_of(db, actor, project, body.get("model"), "model", "model") or {}
    descs, types = _descs(db), release.known_types(db)
    pd = descs.get(model.get("provider"))
    before = _counts(db)
    out: dict[str, Any] = {"requested": {"provider": model.get("provider"), "settings": model.get("settings") or {}},
                           "declared": None, "observed": None, "comparison": [], "ran": False, "error": None,
                           "usage": [], "isolated": True}
    if pd is None or pd.get("kind") != "provider":
        out["diagnostics"] = [service.diag("provider", "unknown_provider", "select an installed provider")]
        return out | {"providerCalls": 0}
    dc, spec = modelspec.declared(pd), modelspec.spec(pd, model)
    out["requested"] |= spec
    out["declared"] = {"provider": pd["ref"], "label": pd.get("label"), "capabilities": modelspec.tags(dc),
                       **{k: dc[k] for k in ("models", "modalities", "structuredOutput", "toolSupport", "limits",
                                             "connection", "legacy")},
                       "settings": dict(pd.get("settings") or {}), "build": pd.get("pack") or "local"}
    settings = model.get("settings") or {}
    diags = service.model_problems(db, pd, model, types)
    out["diagnostics"] = diags
    if diags:
        return out | {"providerCalls": 0}
    skill = _body_of(db, actor, project, body.get("skill"), "skill", "skill")
    meta = service.skill_meta(db, skill) if skill else {}
    data = body.get("inputs") or {}
    if not isinstance(data, dict):
        raise service.bad("inputs is one object of named values", location="inputs")
    impl = impls.PROVIDERS.get(pd.get("impl"))
    if impl is None:
        out["error"] = {"code": "provider_unavailable", "message": f"{pd['ref']} has no registered implementation"}
        return out | {"providerCalls": 0}
    inst = impl()
    out["ran"] = True
    values: dict[str, Any] | None = None
    takes_tools = bool(getattr(inst, "uses_tools", False)) and "toolbox" in inspect.signature(inst.answer).parameters
    t0 = time.monotonic()
    try:
        if impls.is_double(inst) and settings.get("permanentFailure"):
            raise Rejected("provider_failed", "the provider failed permanently (permanentFailure)",
                           [{"path": "settings.permanentFailure", "code": "provider_failed"}])
        if takes_tools:
            outcome, values = inst.answer(meta, dict(data), dict(settings), toolbox=_NoTools())
        else:
            outcome, values = inst.answer(meta, dict(data), dict(settings))
        out |= {"outcome": outcome, "values": values}
    except Rejected as exc:
        out["error"] = {"code": exc.code, "message": str(exc), "details": getattr(exc, "details", None)}
    except service.ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 (a provider's own failure is the observation)
        out["error"] = {"code": "provider_failed", "message": str(exc)}
    took = round((time.monotonic() - t0) * 1000)
    reports = list(getattr(inst, "reports", ()))
    if values is not None and hasattr(inst, "usage"):
        out["usage"] = inst.usage({"data": data}, {"data": values})
    else:
        out["usage"] = [{"metric": m, "report": "absent", "value": None, "unit": "token"} for m in reports]
    tokens = modelspec.output_tokens(inst, {"data": data}, values) if values is not None else None
    lim = spec["limits"]
    if out["error"] is None and tokens is not None and lim.get("outputTokens") is not None and tokens > lim["outputTokens"]:
        out["error"] = {"code": "output_limit", "message": f"the answer has {tokens} output tokens (the Model allows "
                                                           f"{lim['outputTokens']})"}
    if out["error"] is None and lim.get("timeMs") is not None and took > lim["timeMs"]:
        out["error"] = {"code": "time_limit", "message": f"the provider answered after {took} ms (the Model allows "
                                                         f"{lim['timeMs']} ms)"}
    seen = []
    if isinstance(values, dict):
        seen.append("structured")
        if any(isinstance(v, str) for v in values.values()):
            seen.append("text")
    identity = modelspec.observed_identity(inst, spec["model"])
    obs_out = ["text"] if "text" in seen else []
    out["observed"] = {"provider": pd["ref"], "implementation": pd.get("impl"), "capabilities": seen,
                       "model": identity, "structuredOutput": isinstance(values, dict) if values is not None else None,
                       "modalities": {"output": obs_out}, "toolSupport": takes_tools, "outputTokens": tokens,
                       "elapsedMs": took, "usageReported": any(u.get("value") is not None for u in out["usage"])}
    out["comparison"] = _compare(dc, spec, out["observed"])
    assert _counts(db) == before  # an isolated test records no run, dispatch or usage
    return out | {"providerCalls": 1, "recorded": False}


def _compare(dc: dict[str, Any], spec: dict[str, Any], ob: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per capability: what the Model requests, what the adapter declares, what the call showed, and
    `mismatch` where the observation contradicts the declaration (or the request's model identity)."""
    def row(cap, requested, declared, observed, bad):
        state = "not observed" if observed is None else "mismatch" if bad else "match"
        return {"capability": cap, "requested": requested, "declared": declared, "observed": observed, "state": state}
    lim = spec["limits"]
    return [
        row("model", spec["model"], dc["models"], ob["model"], ob["model"] != spec["model"]),
        row("structuredOutput", spec["structuredOutput"], dc["structuredOutput"], ob["structuredOutput"],
            bool(ob["structuredOutput"]) and not dc["structuredOutput"]),
        row("modalities.output", spec["modalities"]["output"], dc["modalities"]["output"],
            ob["modalities"]["output"] if ob["structuredOutput"] is not None else None,
            bool(set(ob["modalities"]["output"]) - set(dc["modalities"]["output"]))),
        row("toolSupport", spec["toolSupport"], dc["toolSupport"], ob["toolSupport"],
            ob["toolSupport"] != dc["toolSupport"]),
        row("limits.outputTokens", lim.get("outputTokens"), dc["limits"].get("outputTokens"), ob["outputTokens"],
            ob["outputTokens"] is not None and lim.get("outputTokens") is not None and ob["outputTokens"] > lim["outputTokens"]),
        row("limits.timeMs", lim.get("timeMs"), dc["limits"].get("timeMs"), ob["elapsedMs"],
            lim.get("timeMs") is not None and ob["elapsedMs"] > lim["timeMs"]),
    ]


class _NoTools:
    """The toolbox of a prompt test: it holds no tool."""

    def actions(self) -> list[str]:
        return []

    def call(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        from ..workflows.isolation import Denied

        raise Denied(f"a prompt test holds no tool for {action}")


# ====================================================================== Tool
RETRY = {"none": "safe: no effect, retried freely", "read": "safe: a read is retried freely",
         "write": "keyed: one write per intent key (a retry finds the earlier write)"}


def _allow(policy: dict[str, Any] | None) -> list[str] | None:
    if policy is None:
        return None
    a = policy.get("allow")
    return list(a) if isinstance(a, list) else []


def tool_contract(db, td: dict[str, Any], tb: dict[str, Any]) -> dict[str, Any]:
    inputs, result, source = service.tool_ports(td, tb)
    scope = tb.get("scope", "read")
    return {"capability": td["ref"], "label": td.get("label"), "description": td.get("description"),
            "action": td.get("action") or td["ref"], "effect": td.get("effect"), "sink": td.get("sink"),
            "resources": [td["sink"] + " sink"] if td.get("sink") else ([] if td.get("effect") == "none" else ["project"]),
            "grants": [scope], "scopes": ["read", "write"] if td.get("effect") == "write" else ["read"],
            "retry": RETRY.get(td.get("effect"), "unknown"), "inputs": inputs, "result": result, "typesFrom": source,
            "timeoutMs": tb.get("timeoutMs")}


def _tool_name(db, project: str, ref: Any) -> str | None:
    row = service._project_rev(db, project, ref, "tool") if isinstance(ref, str) else None
    return service.definition(db, row["def_id"])["name"] if row is not None else None


def tool_decision(td: dict[str, Any], tb: dict[str, Any], policy: dict[str, Any] | None, tool: Any = None,
                  args: Any = None, role: Any = None, name: str | None = None) -> dict[str, Any]:
    """The decision on one Tool request: its scope, the Policy's allow list and, when the Policy has rules, the rule
    that permits the call (`access.call_denial`; `tool`: the Tool revision, `role`: the caller's Role revision)."""
    scope = tb.get("scope", "read")
    allow = _allow(policy)
    if scope not in ("read", "write"):
        return {"decision": "deny", "code": "invalid_scope", "reason": "scope is read or write"}
    if scope == "write" and td.get("effect") != "write":
        return {"decision": "deny", "code": "grant_escalation", "reason": f"{td['ref']} cannot write"}
    if allow is not None and scope not in allow:
        return {"decision": "deny", "code": "access_denied",
                "reason": f"the policy does not grant {scope} (it allows {', '.join(allow) or 'nothing'})"}
    rules = policy.get("rules") if isinstance(policy, dict) else None
    if isinstance(rules, list):
        i, why = access.call_denial(rules, role, tool if isinstance(tool, str) else "", name or td["ref"], access._op(td),
                                    scope, args if isinstance(args, dict) else {}, {})
        if why is not None:
            return {"decision": "deny", "code": "access_denied", "reason": why}
        return {"decision": "permit", "code": None, "reason": f"rule {i + 1} permits it", "rule": i + 1}
    return {"decision": "permit", "code": None, "reason": None if allow is not None else
            "no policy: the host ceiling applies"}


def _tool_inputs(db, actor: str, project: str, body: dict[str, Any]):
    tb = _body_of(db, actor, project, body.get("tool"), "tool", "tool")
    if not isinstance(tb, dict):
        raise service.bad("name the tool (a body or a revision)", location="tool")
    td = _descs(db).get(tb.get("capability"))
    if td is None or td.get("kind") != "tool":
        raise service.rejected("select an installed tool capability", "unknown_capability",
                               [service.diag("capability", "unknown_capability", "select an installed tool capability")],
                               location="capability")
    policy = _body_of(db, actor, project, body.get("policy"), "policy", "policy")
    args = body.get("args", tb.get("args") or {})
    types = release.known_types(db)
    inputs, _, _ = service.tool_ports(td, tb)
    diags = service.tool_problems(td, tb, types) + service.tool_args_problems(inputs, args, types, "args", True)
    return tb, td, policy, args, diags


def tool_preview(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    service.require_cap(db, actor, project, "edit")
    before = _counts(db)
    tb, td, policy, args, diags = _tool_inputs(db, actor, project, body)
    out = {"contract": tool_contract(db, td, tb), "args": args, "diagnostics": diags, "valid": not diags,
           "policy": {"allow": _allow(policy)}, **tool_decision(td, tb, policy, body.get("tool"), args,
                                                                      name=_tool_name(db, project, body.get("tool"))),
           "providerCalls": 0, "executed": False}
    assert _counts(db) == before
    return out


class _TestBox:
    """What a tool implementation is given in an isolated tool test: the store and the project, no Agent. A write
    goes only to the isolated sink, keyed by the test's request."""

    def __init__(self, host: Any, project: str, run: str, tool: str, current: dict[str, Any] | None = None):
        self.host, self.project, self.root, self.tool = host, project, run, tool
        self.current = current  # {"sources": the Source revisions the tested Tool pins}
        self.writes: list[str] = []

    def sink_write(self, args: dict[str, Any], tool: str | None = None) -> dict[str, Any]:
        key = f"{self.root}#{len(self.writes) + 1}"
        eid = self.host.session.write(_sink_put, self.root, key, tool or self.tool, args)
        self.writes.append(eid)
        return {"effect": eid, "intentKey": key}


def _sink_put(db, run: str, key: str, tool: str, body: Any) -> str:
    row = db.execute("SELECT effect_id FROM effect_sink WHERE intent_key=?", (key,)).fetchone()
    if row is not None:
        return row[0]
    eid = "ef_" + service.new_id()[:16]
    db.execute("INSERT INTO effect_sink(effect_id,run_id,tool,intent_key,body,seq) VALUES(?,?,?,?,?,?)",
               (eid, run, tool, key, canonical(body), service.tick(db)))
    return eid


def _sink_rows(db, run: str) -> list[dict[str, Any]]:
    return [{"effect": r["effect_id"], "tool": r["tool"], "key": r["intent_key"], "body": json.loads(r["body"])}
            for r in db.execute("SELECT * FROM effect_sink WHERE run_id=? ORDER BY seq", (run,))]


def tool_execute(host: Any, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    key = body.get("requestId")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise service.bad("requestId must be 1-80 safe characters", location="requestId")

    def prepare(db):
        service.require_cap(db, actor, project, "run")
        return _tool_inputs(db, actor, project, body)
    tb, td, policy, args, diags = host.session.read(prepare)
    if diags:
        raise service.rejected("the arguments do not match the tool's inputs", "invalid_arguments", diags)
    run = "tt_" + digest_of({"actor": actor, "project": project, "key": key})[:16]
    dec = tool_decision(td, tb, policy, body.get("tool"), args,
                        name=host.session.read(_tool_name, project, body.get("tool")))
    status, result, reason = ("denied", None, dec["reason"]) if dec["decision"] == "deny" else ("ok", None, None)
    pins = tb.get("sources") if isinstance(tb.get("sources"), list) else []
    box = _TestBox(host, project, run, td["ref"], {"sources": host.session.read(sources.pinned, project, pins)})
    if status == "ok":
        impls.load()
        try:
            result = impls.TOOLS[td["impl"]](box, dict(args), dict(td))
            if dec.get("rule"):
                result = access.projected(policy["rules"][dec["rule"] - 1], result)
        except LookupError as exc:
            status, reason = "failed", str(exc)
    rec = host.session.write(_record_tool_call, {
        "run": run, "op": "tool-test", "attempt": 1, "n": 1, "role": None, "title": "Tool test", "node": None,
        "iteration": None, "tool": body.get("tool") if isinstance(body.get("tool"), str) else None,
        "capability": td["ref"], "action": td.get("action") or td["ref"], "args": args, "status": status,
        "reason": reason, "result": result})
    problems = []
    _, rtype, _ = service.tool_ports(td, tb)
    if status == "ok" and rtype is not None:
        problems = check_value(result, {"ref": rtype}, host.session.read(release.known_types), "result")
    return {"run": run, "status": status, "reason": reason, "code": dec["code"], "result": result, "record": rec,
            "resultDiagnostics": problems, "sink": host.session.read(_sink_rows, run), "providerCalls": 0,
            "contract": tool_contract(None, td, tb)}


# ====================================================================== Policy
def _labels(db, actor: str, project: str, kind: str) -> list[dict[str, Any]]:
    """The revisions of a kind the viewer may see (archived and hidden definitions left out), oldest first."""
    hide = access.hidden(db, actor, project)
    return [{"revision": r["rev_id"], "name": r["name"], "number": r["number"], "label": f"{r['name']} · r{r['number']}"}
            for r in db.execute("SELECT r.rev_id, r.number, d.name, d.def_id FROM revision r JOIN definition d "
                                "USING(def_id) WHERE d.project_id=? AND d.kind=? AND d.archived=0 "
                                "ORDER BY d.name, r.number", (project, kind)) if r["def_id"] not in hide]


def policy_vocabulary(db, actor: str, project: str) -> dict[str, Any]:
    """What a Policy rule may name, as this host and project define it for the viewer: the host-grant registry (with
    the current host ceiling), the effect ceilings, the registered Roles, the Tool revisions with their operation,
    effect, scope, inputs and record result fields, the installed operations, the record types and the limits."""
    service.require_cap(db, actor, project, "read")
    ceiling = access.host_grants(db, project)
    tools = [{**t, "label": f"{t['name']} · r{t['number']}"} for t in access._project_tools(
        db, project, [x["revision"] for x in _labels(db, actor, project, "tool")]).values()]
    ops: dict[str, dict[str, Any]] = {}
    for d in _descs(db).values():
        if d.get("kind") == "tool":
            o = ops.setdefault(access._op(d), {"operation": access._op(d), "capabilities": [], "effects": []})
            o["capabilities"].append(d["ref"])
            o["effects"] = sorted(set(o["effects"]) | {d.get("effect") or "read"})
    types = release.known_types(db)
    for x in _labels(db, actor, project, "type"):
        types[x["name"]] = json.loads(release._rev(db, x["revision"])["body"]).get("type")
    records = [{"name": n, "fields": [f.get("id") for f in t.get("fields") or []]} for n, t in sorted(types.items())
               if isinstance(t, dict) and t.get("kind") == "record"]
    return {"grants": [{"grant": g, "granted": g in ceiling, "never": False} for g in sorted(service.HOST_GRANTS)]
            + [{"grant": g, "granted": False, "never": True} for g in sorted(service.FORBIDDEN_GRANTS)],
            "effects": [{"effect": e, "granted": e in ceiling} for e in access.EFFECTS],
            "roles": _labels(db, actor, project, "role"), "tools": tools,
            "operations": [ops[k] for k in sorted(ops)], "records": records,
            "limits": [{"name": "budget", "scope": "policy", "min": 1, "max": service.MAX_BUDGET,
                        "default": service.DEFAULT_BUDGET, "unit": "activations of each bound Agent per run"},
                       *({"name": k, "scope": "rule", "default": access.MAX_CALLS, **v}
                         for k, v in access.RULE_LIMITS.items())],
            "selector": {"prefix": "*"}, "ruleKeys": list(access.RULE_KEYS),
            "viewer": {"actor": actor, "capabilities": sorted(service.caps(db, actor, project))}}


def rule_result(rule: Any, i: int, tools: dict[str, Any], names: dict[str, str], ceiling: set[str],
                allow: list[str] | None, diags: list[dict[str, Any]]) -> dict[str, Any]:
    """One rule beside its effective result after the host ceiling and the allow list, the reason for each denial
    (`denied`: the rule permits no call) and the restrictions it inherits."""
    row: dict[str, Any] = {"rule": f"rule {i + 1}", "kind": "rule", "index": i, "requested": rule,
                           "diagnostics": [x for x in diags if x["path"] == f"rules[{i}]"
                                           or x["path"].startswith(f"rules[{i}].")]}
    if not isinstance(rule, dict):
        return {**row, "effective": None, "denied": True, "reason": "a rule is an object", "inherits": []}
    blocking = [x["message"] for x in row["diagnostics"]]
    narrowing, inherits = [], []
    t = tools.get(rule.get("tool")) if rule.get("tool") is not None else None
    if rule.get("tool") is not None and t is None:
        blocking.append("its Tool is not a revision you can see in this project")
    granted = [e for e in access.EFFECTS if e in ceiling and (allow is None or e in allow)]
    asked = rule.get("effect") if rule.get("effect") in access.EFFECTS else None
    rank = access.EFFECTS.index
    effect = next((e for e in reversed(granted) if asked is None or rank(e) <= rank(asked)), None)
    if effect is None:
        blocking.append(f"no {asked or 'effect'} is granted now (host ceiling{' and allow list' if allow is not None else ''})")
    elif asked is not None and effect != asked:
        narrowing.append(f"{asked} is not granted now (host ceiling or allow list): the ceiling is {effect}")
    ops = rule.get("operations")
    if t is not None:
        why = access.static_denial(rule, t["operation"], t["scope"])
        if why is None and effect is not None and rank(t["scope"]) > rank(effect):
            why = f"{t['name']} {t['scope']}s: the effective ceiling is {effect}"
        if why is not None:
            blocking.append(why)
        operations = [t["operation"]] if ops is None or t["operation"] in ops else []
    else:
        operations = ops
        why = access.static_denial({k: v for k, v in rule.items() if k not in ("operations", "effect")}, "", "read")
        if why is not None or ops == []:
            blocking.append(why or "the rule allows no operation")
    fields = rule.get("fields")
    if t is not None and t["fields"] is not None:
        fields = list(t["fields"]) if fields is None else [f for f in fields if f in t["fields"]]
    lim = rule.get("limits") if isinstance(rule.get("limits"), dict) else {}
    calls = lim.get("maxCalls") if type(lim.get("maxCalls")) is int else access.MAX_CALLS
    if asked is None:
        inherits.append(f"effect: the host ceiling ({effect or 'nothing'})")
    for k, what in (("role", "every role"), ("tool", "every pinned Tool"), ("operations", "every operation"),
                    ("resources", "every resource"), ("fields", "every field")):
        if rule.get(k) is None:
            inherits.append(f"{k}: {what}")
    if "maxCalls" not in lim:
        inherits.append(f"maxCalls: the host bound ({access.MAX_CALLS})")
    eff = {"role": names.get(rule["role"], "a Role you cannot see") if rule.get("role") else None,
           "tool": t["label"] if t else None, "operations": operations, "effect": effect,
           "resources": rule.get("resources"), "fields": fields, "limits": {"maxCalls": min(calls, access.MAX_CALLS)},
           "required": bool(rule.get("required"))}
    return {**row, "effective": eff, "denied": bool(blocking), "reason": "; ".join(dict.fromkeys(blocking + narrowing)) or None,
            "inherits": inherits}


def policy_preview(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    service.require_cap(db, actor, project, "read")
    before = _counts(db)
    policy = _body_of(db, actor, project, body.get("policy"), "policy", "policy") or {}
    allow = policy.get("allow")
    ceiling = access.host_grants(db, project)
    rules = []
    if allow is None:
        rules.append({"rule": "allow", "requested": None, "effective": sorted(ceiling),
                      "reason": "no allow list: the host ceiling applies"})
    elif not isinstance(allow, list):
        rules.append({"rule": "allow", "requested": allow, "effective": [], "denied": True,
                      "reason": "allow is a list of grants"})
    else:
        if not allow:
            rules.append({"rule": "allow", "requested": [], "effective": [], "reason": "an empty allow list permits nothing"})
        for g in allow:
            if g in service.FORBIDDEN_GRANTS:
                r = {"effective": None, "denied": True, "reason": f"{g} is never granted on the local host profile"}
            elif g not in service.HOST_GRANTS:
                r = {"effective": None, "denied": True, "reason": f"{g} is not a grant of the local host"}
            elif g not in ceiling:
                r = {"effective": None, "denied": True, "reason": f"the host does not grant {g} now (revoked)"}
            else:
                r = {"effective": g, "denied": False, "reason": None}
            rules.append({"rule": f"allow {g}", "requested": g, **r})
    # the budget bounds each bound Agent's activations in one run (`access.check_budget`); the run's launch budget
    # (`launch`, default DEFAULT_BUDGET) bounds the whole run, so the tighter one is what stops the Agent
    b = policy.get("budget")
    launch = body.get("launch")
    launch = launch if type(launch) is int and 0 < launch <= service.MAX_BUDGET else service.DEFAULT_BUDGET
    if b is None:
        rules.append({"rule": "budget", "requested": None, "effective": launch,
                      "reason": f"no budget: only the run's launch budget bounds the Agent ({launch} activations)"})
    elif type(b) is int and 0 < b <= service.MAX_BUDGET:
        rules.append({"rule": "budget", "requested": b, "effective": min(b, launch), "denied": False,
                      "reason": f"the run's launch budget of {launch} activations is tighter" if launch < b else
                      f"at most {b} activations of each bound Agent per run"})
    else:
        rules.append({"rule": "budget", "requested": b, "effective": None, "denied": True,
                      "reason": f"the budget is 1..{service.MAX_BUDGET} activations"})
    effective = None if allow is None else [g for g in allow if isinstance(allow, list) and g in service.HOST_GRANTS]
    listed = policy.get("rules")
    names = {x["revision"]: x["label"] for x in _labels(db, actor, project, "role")}
    visible = {x["revision"] for x in _labels(db, actor, project, "tool")}
    if isinstance(listed, list):
        refs = [r.get("tool") for r in listed if isinstance(r, dict) and r.get("tool") in visible]
        tools = {k: {**t, "label": f"{t['name']} · r{t['number']}"} for k, t in access._project_tools(db, project, refs).items()}
        diags = service.pins(db, project, "policy", policy)[1] + access.rule_problems(db, project, policy)
        if not listed:
            rules.append({"rule": "rules", "kind": "rules", "requested": [], "effective": [], "denied": True,
                          "reason": "an empty rule list permits no tool call"})
        rules += [rule_result(r, i, tools, names, ceiling, effective, diags) for i, r in enumerate(listed)]
    elif listed is not None:
        rules.append({"rule": "rules", "kind": "rules", "requested": listed, "effective": None, "denied": True,
                      "reason": "rules is a list of rules"})
    requests = []
    descs = _descs(db)
    for i, t in enumerate(body.get("requests") or []):
        req = t if isinstance(t, dict) else {"tool": t}
        tb = _body_of(db, actor, project, req.get("tool"), "tool", f"requests[{i}]") or {}
        if req.get("scope"):
            tb = {**tb, "scope": req["scope"]}
        td = descs.get(tb.get("capability"))
        if td is None or td.get("kind") != "tool":
            requests.append({"index": i, "decision": "deny", "code": "unknown_capability",
                             "reason": "not an installed tool capability"})
            continue
        scope = tb.get("scope", "read")
        dec = tool_decision(td, tb, {"allow": effective, "rules": listed} if effective is not None else
                            {"rules": listed} if isinstance(listed, list) else None,
                            req.get("tool"), req.get("args"), req.get("role"), _tool_name(db, project, req.get("tool")))
        if dec["decision"] == "permit" and scope not in ceiling:
            dec = {"decision": "deny", "code": "access_denied", "reason": f"the host does not grant {scope} (revoked)"}
        requests.append({"index": i, "capability": td["ref"], "scope": scope, **dec})
    after = _counts(db)
    assert after == before
    return {"rules": rules, "effective": effective, "requests": requests, "providerCalls": 0,
            "dispatches": after["dispatch_record"] - before["dispatch_record"],
            "viewer": {"actor": actor, "capabilities": sorted(service.caps(db, actor, project))}}


# ====================================================================== typed values
class _Dup(Exception):
    pass


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for k, v in pairs:
        if k in seen:
            raise _Dup(k)
        seen[k] = v
    return seen


def value_check(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Check one value (or the raw text of one) against a type definition or a type name, storing nothing."""
    service.require_cap(db, actor, project, "read")
    t = body.get("type")
    t = {"ref": t} if isinstance(t, str) else t
    types = release.known_types(db)
    probs = release.type_problems(t, types)
    if probs:
        return {"valid": False, "diagnostics": probs, "value": None}
    if "text" in body:
        try:
            value = json.loads(str(body["text"]), object_pairs_hook=_pairs)
        except _Dup as exc:
            return {"valid": False, "value": None, "diagnostics": [service.diag(
                "value", "duplicate_member", f"the key {exc.args[0]!r} appears twice in one object (none is kept)")]}
        except ValueError as exc:
            return {"valid": False, "value": None, "diagnostics": [service.diag("value", "invalid_json", str(exc))]}
    else:
        value = body.get("value")
    diags = [dict(d, severity="error") for d in check_value(value, t, types, "")]
    return {"valid": not diags, "value": value, "diagnostics": diags}


# ====================================================================== routes: checks
@router.post(P + "/models/test")
def post_model_test(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                    ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(model_test, actor, project, body)


@router.post(P + "/tools/preview")
def post_tool_preview(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                      ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(tool_preview, actor, project, body)


@router.post(P + "/tools/execute")
def post_tool_execute(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                      ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = _ctx(ctx, name, request)
    return tool_execute(h, actor, project, body)


@router.post(P + "/policies/preview")
def post_policy_preview(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                        ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(policy_preview, actor, project, body)


@router.get(P + "/policies/vocabulary")
def get_policy_vocabulary(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(policy_vocabulary, actor, project)


@router.post(P + "/values/check")
def post_value_check(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                     ctx: AppContext = Depends(require_auth)):
    h, actor = _ctx(ctx, name, request)
    return h.session.read(value_check, actor, project, body)


# ====================================================================== the Skill package editor
SKP = P + "/skill-packages"


def packages(ctx: AppContext, h: Any, project: str) -> sp.DraftStore:
    """WAW's Skill package draft store for one Studio store and project (beside the store file)."""
    if not PROJECT_ID.fullmatch(project):
        raise ApiError(404, "not_found", "project not found")
    key = f"studio-skill-packages:{h.path}:{project}"
    s = ctx.extra.get(key)
    if s is None:
        conf = getattr(ctx.settings, "skill_packages", None) or {}
        s = ctx.extra[key] = sp.DraftStore(Path(str(h.path) + ".skill-packages") / project,
                                           int(conf.get("max_files", sp.MAX_FILES)), int(conf.get("max_bytes", sp.MAX_BYTES)))
    return s


def _store(ctx: AppContext, name: str, project: str, request: Request, cap: str = "read"):
    h, actor = _ctx(ctx, name, request)
    h.session.read(service.require_cap, actor, project, cap)
    return h, actor, packages(ctx, h, project)


def _files(db, tree: dict[str, Any]) -> list[tuple[str, bytes, bool]]:
    return [(p, service.get_blob(db, e["sha256"]), bool(e.get("executable"))) for p, e in sorted(tree["entries"].items())]


def _from_studio(db, actor: str, project: str, draft_id: str) -> tuple[dict[str, Any], tuple, tuple]:
    """The package files of a Studio Skill draft and of its origin (the base revision; none: the draft itself)."""
    row = service.draft_row(db, actor, draft_id, "edit")
    d = service.definition(db, row["def_id"])
    if row["project_id"] != project or d["kind"] != "skill":
        raise ApiError(404, "not_found", "no Skill draft of this project")
    head = json.loads(row["body"])
    origin = json.loads(service.revision_row(db, actor, row["base_rev"])["body"]) if row["base_rev"] else head
    meta = {"kind": "studio", "label": f"{d['name']} (Studio Skill draft)", "studioDraft": draft_id,
            "definition": row["def_id"], "baseRevision": row["base_rev"]}
    if not head["entries"]:
        # a new Skill: an empty origin and a first SKILL.md named after the component (as WAW's New does)
        root = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", d["name"].lower())).strip("-")[:64] or "skill"
        text = f"---\nname: {root}\ndescription: {json.dumps(d['name'], ensure_ascii=False)}\n---\n\n# {d['name']}\n\n"
        return meta, (root, []), (root, [(sp.ENTRY, text.encode("utf-8"), False)])
    return meta, (origin["root"], _files(db, origin)), (head["root"], _files(db, head))


def _from_revision(db, actor: str, project: str, rev_id: Any) -> tuple[dict[str, Any], tuple]:
    """The package files of a frozen Skill revision (the pin of a placed Agent): the origin and the head alike."""
    row = service.revision_row(db, actor, rev_id)
    d = service.definition(db, row["def_id"])
    if row["project_id"] != project or d["kind"] != "skill":
        raise ApiError(404, "not_found", "no Skill revision of this project")
    tree = json.loads(row["body"])
    meta = {"kind": "studio-revision", "label": f"{d['name']} r{row['number']} (Studio Skill revision)",
            "studioRevision": row["rev_id"], "definition": row["def_id"]}
    return meta, (tree["root"], _files(db, tree))


def _skp(fn, *args):
    try:
        return fn(*args)
    except sp.PackageProblem as exc:
        raise sp._api(exc) from None


@router.get(SKP + "/drafts")
def skp_list(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    _, _, s = _store(ctx, name, project, request)
    return {"drafts": s.list(), "host": f"studio:{name}", "limits": {"maxFiles": s.max_files, "maxBytes": s.max_bytes}}


@router.post(SKP + "/drafts", status_code=201)
def skp_create(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth_mutating)):
    """A package draft: `studio` (from a Studio Skill draft, `draft`), `revision` (the files of a frozen Skill
    revision, `revision`; no Studio draft changes), `new`, `import` (a folder or .zip on this server) or `archive` (an
    uploaded .zip). An import is checked completely before any draft exists."""
    h, actor, s = _store(ctx, name, project, request, "edit")
    kind = body.get("kind")
    if kind == "studio":
        meta, origin, head = h.session.read(_from_studio, actor, project, body.get("draft"))
        for d in s.list():
            if (d.get("origin") or {}).get("studioDraft") == body.get("draft"):
                return s.get(d["id"])
        return _skp(s.import_files, origin[0], origin[1], meta, head)
    if kind == "revision":
        meta, files = h.session.read(_from_revision, actor, project, body.get("revision"))
        for d in s.list():
            if (d.get("origin") or {}).get("studioRevision") == meta["studioRevision"]:
                return s.get(d["id"])
        return _skp(s.import_files, files[0], files[1], meta)
    if kind == "new":
        return _skp(s.new, body.get("name"), body.get("description"))
    if kind == "import":
        return _skp(s.import_path, str(body.get("path") or ""))
    if kind == "archive":
        try:
            data = base64.b64decode(body.get("base64") or "", validate=True)
        except (binascii.Error, ValueError):
            raise sp._api(sp.PackageProblem("unsupported_entry", "the upload is not valid base64")) from None
        if len(data) > s.max_bytes:
            raise sp._api(sp.PackageProblem("package_too_large", f"the archive exceeds the limit of {s.max_bytes} bytes"))
        return _skp(s.import_archive, str(body.get("name") or "package.zip"), data)
    raise service.bad("kind is studio, revision, new, import or archive", location="kind")


@router.get(SKP + "/drafts/{draft_id}")
def skp_get(name: str, project: str, draft_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    return _skp(_store(ctx, name, project, request)[2].get, draft_id)


@router.delete(SKP + "/drafts/{draft_id}")
def skp_delete(name: str, project: str, draft_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    _skp(_store(ctx, name, project, request, "edit")[2].delete, draft_id)
    return {"deleted": draft_id}


@router.get(SKP + "/drafts/{draft_id}/file")
def skp_file(name: str, project: str, draft_id: str, request: Request, path: str = Query(..., max_length=1000),
             snapshot: str | None = Query(None, max_length=64), origin: bool = False,
             ctx: AppContext = Depends(require_auth)):
    return _skp(_store(ctx, name, project, request)[2].file, draft_id, path, snapshot, origin)


@router.post(SKP + "/drafts/{draft_id}/working")
def skp_working(name: str, project: str, draft_id: str, request: Request, body: sp.OpsIn,
                ctx: AppContext = Depends(require_auth)):
    return _skp(_store(ctx, name, project, request)[2].working, draft_id, body.base, body.ops, body.file)


@router.post(SKP + "/drafts/{draft_id}/save")
def skp_save(name: str, project: str, draft_id: str, request: Request, body: sp.SaveIn,
             ctx: AppContext = Depends(require_auth_mutating)):
    return _skp(_store(ctx, name, project, request, "edit")[2].save, draft_id, body.token, body.ops)


@router.post(SKP + "/drafts/{draft_id}/fork", status_code=201)
def skp_fork(name: str, project: str, draft_id: str, request: Request, body: sp.OpsIn,
             ctx: AppContext = Depends(require_auth_mutating)):
    return _skp(_store(ctx, name, project, request, "edit")[2].fork, draft_id, body.base, body.ops)


@router.post(SKP + "/drafts/{draft_id}/check")
def skp_check(name: str, project: str, draft_id: str, request: Request, body: sp.CheckIn,
              ctx: AppContext = Depends(require_auth_mutating)):
    return _skp(_store(ctx, name, project, request, "edit")[2].check, draft_id, body.snapshot)


@router.post(SKP + "/drafts/{draft_id}/export")
def skp_export(name: str, project: str, draft_id: str, request: Request, body: sp.ExportIn,
               ctx: AppContext = Depends(require_auth_mutating)):
    return _skp(_store(ctx, name, project, request, "edit")[2].export, draft_id, body.snapshot, body.format, body.target)


@router.get(SKP + "/drafts/{draft_id}/archive")
def skp_archive(name: str, project: str, draft_id: str, request: Request, snapshot: str = Query(..., max_length=64),
                ctx: AppContext = Depends(require_auth)):
    root, data = _skp(_store(ctx, name, project, request)[2].archive, draft_id, snapshot)
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "_", root)}.zip"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


def _verification(s: sp.DraftStore, draft_id: str) -> dict[str, Any]:
    d = s.get(draft_id)
    checked = bool(d.get("check") and d["check"].get("ok"))
    return {"draft": draft_id, "snapshot": d.get("snapshot"), "available": False, "missing": list(sv.MISSING),
            "reason": sv.REASON, "order": sv._order(checked), "opening": sv.OPENING}


@router.get(SKP + "/drafts/{draft_id}/verification")
def skp_verification(name: str, project: str, draft_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    return _skp(_verification, _store(ctx, name, project, request)[2], draft_id)


@router.post(SKP + "/drafts/{draft_id}/verification")
def skp_verify(name: str, project: str, draft_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    v = _skp(_verification, _store(ctx, name, project, request)[2], draft_id)
    raise ApiError(409, "VERIFICATION_UNAVAILABLE", sv.REASON, {"missing": v["missing"], "order": v["order"]})


@router.post(SKP + "/drafts/{draft_id}/adopt")
def skp_adopt(name: str, project: str, draft_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
              ctx: AppContext = Depends(require_auth_mutating)):
    """Write exactly the checked snapshot of a package draft into a Studio Skill draft (`draft`, at `generation`):
    every path, byte and executable flag. The Studio draft is then validated and frozen as any other."""
    h, actor, s = _store(ctx, name, project, request, "edit")
    _, root, files, digest = _skp(s.checked_files, draft_id, body.get("snapshot"))
    target = body.get("draft")

    def put(db):
        row = service.draft_row(db, actor, target, "edit")
        if row["project_id"] != project or service.definition(db, row["def_id"])["kind"] != "skill":
            raise ApiError(404, "not_found", "no Skill draft of this project")
        return service.update_draft(db, actor, target, {"generation": body.get("generation"), "body": {
            "root": root, "files": {p: {"base64": base64.b64encode(b).decode(), "executable": x} for p, b, x in files}}})
    view = h.session.write(put)
    return {"draft": view, "snapshot": body.get("snapshot"), "identity": digest, "files": len(files)}
