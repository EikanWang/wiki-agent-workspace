"""Studio access: what each principal may see and what each Agent binding may do, checked against the current grants
on every read, dispatch and tool call (a frozen release or an old receipt never restores a revoked right).

- Host grants. The host ceiling of a project is `service.HOST_GRANTS` less the grants an admin revoked for the host
  principal (`local-host`, rows of `project_grant`). An Agent's effective tools are its pinned Tool revisions whose
  scope its Policy allows (no Policy: the ceiling) and the ceiling currently grants.
- Viewers. A principal holding the project capability `review` reads restricted values (the reviewer view); every
  other principal gets the author view, where restricted values are placeholders and private markers are removed.
  The capability is read on every request, so revoking it hides restricted history from the next read.
- Tool calls. Each call is checked now against the Agent's pinned tools, its Policy, the host ceiling and the Tool
  revision's `permit` (allowed argument values); a refused call never reaches the tool and is audited.
- Private markers. A Skill's front matter `private` (a list of strings) and every line of at least
  `MIN_MARKER` characters of its files under `private/` are its markers. They belong to the Agent definition that
  first bound a Skill carrying them (a copy carries them too): another Agent binding them is refused at validation
  and before dispatch. A binding's reply may not carry its markers in a public field, an assembled request may not
  carry another binding's markers, and no ordinary view or export shows any marker of the run's release.
- Binding scope. Memory (`remember` / `recall`) and private files belong to one activation scope (invocation, site,
  role); no other scope reads them, even with a reference. Sealed artifacts are read only within their run.
- Definition visibility. An admin may hide one definition from one principal; it then disappears from that
  principal's catalog, palette, dependents and exports, and opening it reports not found.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import func, select

from ..models import WfCharge, WfOperation
from ..workflows.engine import DEFAULT_POLICY, Fail
from ..workflows.isolation import Denied
from ..workflows.native import types as ntypes
from . import release, service
from .release import canonical, digest_of

HOST = "local-host"
REVIEW = "review"
PRIVATE_DIR = "private/"
MIN_MARKER = 6
SCRUBBED = "[private]"
HIDE = "hide:"
_SECRET_KEY = re.compile(r"(?i)(token|secret|password|credential|api[_-]?key)")


# ====================================================================== grants and viewers
def _host_principal(db) -> None:
    db.execute("INSERT OR IGNORE INTO principal(principal_id,display,kind,token_digest,roles) VALUES(?,?,?,NULL,'[]')",
               (HOST, "Local host", "service"))


def host_grants(db, project: str) -> set[str]:
    """The host ceiling of a project now."""
    revoked = {r[0] for r in db.execute("SELECT capability FROM project_grant WHERE principal_id=? AND project_id=? "
                                        "AND revoked=1", (HOST, project))}
    return set(service.HOST_GRANTS) - revoked


def set_host_grant(db, actor: str, project: str, grant: Any, granted: bool) -> dict[str, Any]:
    """Grant or revoke one host grant of a project (admin only). A forbidden grant cannot be granted."""
    service.require_cap(db, actor, project, "admin")
    if grant in service.FORBIDDEN_GRANTS:
        raise service.forbidden(f"{grant} is outside the local host profile", "grant_escalation")
    if grant not in service.HOST_GRANTS:
        raise service.bad("unknown host grant", location="capability")
    _host_principal(db)
    db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq,revoked) VALUES(?,?,?,?,?) "
               "ON CONFLICT(principal_id,project_id,capability) DO UPDATE SET revoked=excluded.revoked, "
               "granted_seq=excluded.granted_seq", (HOST, project, grant, service.tick(db), 0 if granted else 1))
    return {"principal": HOST, "capability": grant, "granted": bool(granted), "hostGrants": sorted(host_grants(db, project))}


def viewer(db, actor: str, project: str) -> str:
    """`reviewer` while the actor holds `review` on the project now. (A store made before the capability existed
    has no `review` row for the local reviewer at all: it keeps the reviewer view until an admin revokes it.)"""
    if REVIEW in service.caps(db, actor, project):
        return "reviewer"
    legacy = actor == service.REVIEWER and db.execute(
        "SELECT 1 FROM project_grant WHERE principal_id=? AND project_id=? AND capability=?",
        (actor, project, REVIEW)).fetchone() is None and service.caps(db, actor, project)
    return "reviewer" if legacy else "author"


def set_visibility(db, actor: str, project: str, principal: Any, def_id: Any, visible: bool) -> dict[str, Any]:
    """Hide one definition from one principal, or show it again (admin only)."""
    service.require_cap(db, actor, project, "admin")
    d = service.definition(db, str(def_id))
    if d["project_id"] != project:
        raise service.missing("definition not found")
    if not db.execute("SELECT 1 FROM principal WHERE principal_id=?", (principal,)).fetchone():
        raise service.missing("no such principal")
    db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq,revoked) VALUES(?,?,?,?,?) "
               "ON CONFLICT(principal_id,project_id,capability) DO UPDATE SET revoked=excluded.revoked, "
               "granted_seq=excluded.granted_seq", (principal, project, HIDE + d["def_id"], service.tick(db),
                                                    1 if visible else 0))
    return {"principal": principal, "definition": d["def_id"], "visible": bool(visible)}


def hidden(db, actor: str, project: str) -> set[str]:
    """The definitions of a project hidden from `actor`."""
    return {r[0][len(HIDE):] for r in db.execute(
        "SELECT capability FROM project_grant WHERE principal_id=? AND project_id=? AND revoked=0 AND capability LIKE ?",
        (actor, project, HIDE + "%"))}


def require_visible(db, actor: str, project: str, def_id: str) -> None:
    if def_id in hidden(db, actor, project):
        raise service.missing("revision not found")


# ====================================================================== private markers
def skill_markers(db, tree: Any) -> list[str]:
    """The private markers a Skill package carries."""
    if not isinstance(tree, dict):
        return []
    entries = tree.get("entries") or {}
    found: list[str] = []
    meta = service.skill_meta(db, tree)
    for m in meta.get("private") or [] if isinstance(meta.get("private"), list) else []:
        if isinstance(m, str) and m.strip():
            found.append(m.strip())
    for path, e in sorted(entries.items()):
        if path.startswith(PRIVATE_DIR):
            data = service.get_blob(db, e["sha256"])
            if not data or b"\0" in data:
                continue
            found += [ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if len(ln.strip()) >= MIN_MARKER]
    return sorted(set(found))


def _skill_rev_markers(db, rev_id: str) -> list[str]:
    row = release._rev(db, rev_id)
    return skill_markers(db, json.loads(row["body"])) if row is not None and row["kind"] == "skill" else []


def marker_owner(db, project: str, markers: list[str]) -> str | None:
    """The Agent definition that first bound a Skill carrying any of these markers (None: none did yet)."""
    if not markers:
        return None
    want = set(markers)
    for row in db.execute("SELECT r.def_id, d.dep_rev FROM revision r JOIN dependency d ON d.rev_id=r.rev_id "
                          "JOIN definition df ON df.def_id=r.def_id WHERE r.project_id=? AND df.kind='agent' "
                          "AND d.site='skill' ORDER BY r.created_seq", (project,)):
        if want & set(_skill_rev_markers(db, row[1])):
            return row[0]
    return None


def release_markers(db, root_rev: str) -> dict[str, list[str]]:
    """{Agent role id: the markers of its pinned Skill} for every Agent a workflow revision reaches."""
    row = release._rev(db, root_rev)
    cl = release.collect(db, row["kind"], json.loads(row["body"]), release._pins(db, root_rev), root_rev)
    return {release.agent_handler_name(rid): skill_markers(db, cl.skills.get(a["body"].get("skill") or "", {}).get("body"))
            for rid, a in cl.agents.items()}


_MARKERS: dict[tuple[str, str], list[str]] = {}


def run_markers(host: Any, root_rev: str) -> list[str]:
    key = (str(host.path), root_rev)
    if key not in _MARKERS:
        _MARKERS[key] = sorted({m for ms in host.session.read(release_markers, root_rev).values() for m in ms})
    return _MARKERS[key]


def scrub(value: Any, markers: list[str]) -> Any:
    """`value` with every marker removed from its text (keys and strings)."""
    if not markers:
        return value
    pat = re.compile("|".join(re.escape(m) for m in sorted(markers, key=len, reverse=True)))
    if isinstance(value, str):
        return pat.sub(SCRUBBED, value)
    if isinstance(value, list):
        return [scrub(v, markers) for v in value]
    if isinstance(value, dict):
        return {scrub(k, markers): scrub(v, markers) for k, v in value.items()}
    return value


def carries(value: Any, markers: list[str]) -> list[str]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return [m for m in markers if m in text]


def shown(host: Any, actor: str, meta: Any, payload: Any) -> Any:
    """A run read as `actor` may see it now: private markers removed unless the actor currently reviews."""
    if host.session.read(viewer, actor, meta["project_id"]) == "reviewer":
        return payload
    return scrub(payload, run_markers(host, meta["root_rev"]))


def _def_of_wf(db, wf_id: str) -> str | None:
    row = db.execute("SELECT r.def_id FROM realised_definition x JOIN revision r ON r.rev_id=x.rev_id WHERE x.wf_id=?",
                     (wf_id,)).fetchone()
    return row[0] if row else None


def hidden_runs(host: Any, actor: str, meta: Any, tree: list[Any]) -> set[str]:
    """The invocations of a run tree that run a definition hidden from `actor`, and their descendants."""
    gone = host.session.read(hidden, actor, meta["project_id"])
    if not gone:
        return set()
    defs = host.session.read(lambda db: {r.id: _def_of_wf(db, r.wf_id) for r in tree})
    out = {r.id for r in tree if defs.get(r.id) in gone}
    changed = True
    while changed:
        changed = False
        for r in tree:
            if r.id not in out and r.parent_id in out:
                out.add(r.id)
                changed = True
    return out


def hidden_ops(host: Any, actor: str, meta: Any, *, origins=()) -> set[str]:
    """The operations of the invocations of a run hidden from `actor` (`hidden_runs`)."""
    from ..models import WfOperation, WfRun
    from sqlalchemy import select

    rid = meta["run_id"]
    with host.db.read() as s:
        tree = list(s.scalars(select(WfRun).where((WfRun.root_id == rid) | (WfRun.id == rid))))
        gone = hidden_runs(host, actor, meta, tree)
        hidden = set(s.scalars(select(WfOperation.op_id).where(WfOperation.run_id.in_(list(gone))))) if gone else set()
        hidden.update(op for invocation, op in origins if invocation in gone)
        return hidden


def without_calls(payload: dict[str, Any], gone: set[str]) -> dict[str, Any]:
    """A Round replay without the call details (child run, workflow, digest) of the hidden invocations `gone`."""
    for n in (payload.get("nodes") or {}).values():
        if isinstance(n, dict) and isinstance(n.get("call"), dict) and n["call"].get("run") in gone:
            n.pop("call")
    return payload


def opaque_calls(host: Any, actor: str, meta: Any, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Event-log entries of a caller without the identity of a workflow hidden from `actor`: the call and return of
    such an invocation keep their step, outcome and route but name no handler or workflow (an opaque reference)."""
    if not host.session.read(hidden, actor, meta["project_id"]):
        return events
    seen = visible_wf(host, actor, meta)
    known: dict[str, bool] = {}
    for e in events:
        h = e.get("handler")
        if not (isinstance(h, str) and h.startswith("workflow:")):
            continue
        ref = h[len("workflow:"):]
        wf = ref.rsplit("@", 1)[0]
        if wf not in known:
            known[wf] = seen(wf)
        if not known[wf]:
            e["handler"] = None
            if isinstance(e.get("note"), str):
                e["note"] = " ".join(w for w in e["note"].split() if w != ref) or None
    return events


def visible_wf(host: Any, actor: str, meta: Any):
    """`calls.tree`'s visibility test: a workflow whose definition is hidden from `actor` is an opaque reference."""
    gone = host.session.read(hidden, actor, meta["project_id"])
    return lambda wf_id: host.session.read(_def_of_wf, wf_id) not in gone


def slot_view(host: Any, actor: str, meta: Any, reg: Any, d: dict[str, Any], loop_id: str,
              slots: dict[str, Any]) -> dict[str, Any]:
    """Round slot values (a fork preview) as `actor` may see them now: restricted or restricted-derived slots are
    placeholders for an author."""
    from ..workflows.native.grammar import visibility

    if host.session.read(viewer, actor, meta["project_id"]) == "reviewer":
        return slots
    vis = visibility(d, reg)
    loop = d["nodes"][loop_id]
    out = {}
    for name, v in slots.items():
        cur = loop["slots"][name]["current"]
        t = ((loop.get("data") or {}).get(cur) or d["data"].get(cur) or {}).get("type")
        out[name] = ntypes.placeholder() if t is None or vis.get(cur) == ntypes.RESTRICTED else \
            ntypes.redact(v, {"ref": t}, reg.types, "author")
    return out


def data_view(host: Any, actor: str, meta: Any, reg: Any, d: dict[str, Any],
              values: dict[str, tuple[str, Any]]) -> dict[str, Any]:
    """Values of data nodes of `d` (key → (data id, value), e.g. a comparison's operands or a branch's recorded
    overrides) as `actor` may see them now: restricted or restricted-derived data nodes are placeholders for an
    author, restricted fields of the others redacted."""
    from ..workflows.native.grammar import all_data, visibility

    if host.session.read(viewer, actor, meta["project_id"]) == "reviewer":
        return {k: v for k, (_did, v) in values.items()}
    vis, recs = visibility(d, reg), all_data(d)
    out = {}
    for k, (did, v) in values.items():
        t = (recs.get(did) or {}).get("type")
        out[k] = ntypes.placeholder() if not isinstance(t, str) or vis.get(did) != "public" else \
            ntypes.redact(v, {"ref": t}, reg.types, "author")
    return out


# ====================================================================== bindings and tool manifests
def effective(grants: dict[str, Any], ceiling: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the tools a binding may call now, the pinned tools it may not and why)."""
    allow = grants.get("allow")
    ok, dropped = [], []
    for t in grants.get("tools") or []:
        entry = {"action": t["descriptor"].get("action") or t["descriptor"]["ref"], "tool": t["tool"],
                 "name": t["name"], "capability": t["descriptor"]["ref"], "scope": t["scope"]}
        why = None if grants.get("rules") is None else rules_denial(
            grants["rules"], grants.get("role"), t["tool"], t["name"], entry["action"], t["scope"])
        if allow is not None and t["scope"] not in allow:
            dropped.append(dict(entry, reason=f"the policy does not allow {t['scope']}"))
        elif t["scope"] not in ceiling:
            dropped.append(dict(entry, reason=f"the host does not grant {t['scope']}"))
        elif why is not None:
            dropped.append(dict(entry, reason=why))
        else:
            ok.append(entry)
    return ok, dropped


def _agent_grants(db, project: str, body: dict[str, Any]) -> dict[str, Any]:
    cl = release.Closure()
    for rid in body.get("tools") or []:
        row = service._project_rev(db, project, rid, "tool")
        if row is not None:
            cl.tools[rid] = {"body": json.loads(row["body"]), "name": service.definition(db, row["def_id"])["name"]}
    cl.caps = release.descriptors(db)
    pol = service._project_rev(db, project, body.get("policy"), "policy")
    if pol is not None:
        cl.policies[body["policy"]] = {"body": json.loads(pol["body"])}
    return release.agent_grants(cl, body)


def agent_problems(db, project: str, body: dict[str, Any], def_id: str | None) -> list[dict[str, Any]]:
    """Binding diagnostics of an Agent body: a Skill whose markers another Agent owns, a required Tool (`requiredTools`
    or a required rule of its Policy) its Policy or the host ceiling does not grant, and a required rule's Tool the
    Agent does not pin."""
    out = []
    sk = service._project_rev(db, project, body.get("skill"), "skill")
    if sk is not None:
        owner = marker_owner(db, project, skill_markers(db, json.loads(sk["body"])))
        if owner is not None and owner != def_id:
            out.append(service.diag("skill", "unauthorized_binding", "the Skill carries private markers of another "
                                    "Agent: only that Agent may bind it", "bind a Skill without those markers"))
    req = body.get("requiredTools") or []
    if not isinstance(req, list) or not set(req) <= set(body.get("tools") or []):
        out.append(service.diag("requiredTools", "invalid_binding", "requiredTools lists pinned tool revisions"))
    else:
        grants = _agent_grants(db, project, body)  # its `required` adds the Tools of required Policy rules
        _, dropped = effective(grants, host_grants(db, project))
        for t in dropped:
            if t["tool"] in req or t["tool"] in grants["required"]:
                out.append(service.diag("requiredTools", "missing_grant", f"{t['name']} is required: {t['reason']}",
                                        "allow its scope in the policy, or make the tool optional"))
    pol = service._project_rev(db, project, body.get("policy"), "policy")
    rules = json.loads(pol["body"]).get("rules") if pol is not None else None
    for i, r in enumerate(rules if isinstance(rules, list) else []):
        if covers(r, body.get("role"), r.get("tool")) and r.get("required") and r.get("tool") not in (
                body.get("tools") or []):
            out.append(service.diag("policy", "missing_grant", f"rule {i + 1} of the Policy requires a Tool the Agent "
                                    "does not pin", "pin the Tool, or bind a Policy that does not require it"))
    return out


def _agent_def(db, role_id: str) -> str | None:
    row = release._rev(db, role_id.removeprefix("agent."))
    return row["def_id"] if row is not None else None


def check_dispatch(host: Any, hc: Any, request: dict[str, Any], box: Any) -> None:
    """Before the provider is invoked: the launching principal still may run, the Agent owns its Skill's markers, the
    assembled request carries no other binding's marker, its Policy's budget is not used up and every required tool
    is effective."""
    role = hc.handler.role
    meta = host.session.read(lambda db: db.execute("SELECT * FROM run_meta WHERE run_id=?", (box.root,)).fetchone())

    def check(db):
        have = service.caps(db, meta["actor"], meta["project_id"])
        if ("debug" if meta["mode"] == "debug" else "run") not in have:
            raise Denied(f"{meta['actor']} may no longer run in this project")
        own = release_markers(db, meta["root_rev"])
        mine = own.get(role.id) or []
        owner = marker_owner(db, meta["project_id"], mine)
        if mine and owner != _agent_def(db, role.id):
            raise Denied(f"{role.title} is not authorized to bind its Skill (its private markers belong to another Agent)")
        foreign = sorted({m for rid, ms in own.items() if rid != role.id for m in ms} - set(mine))
        if carries(request, foreign):
            raise Denied(f"the assembled request of {role.title} carries a private marker of another binding")
    host.session.read(check)
    check_budget(host, hc, box.root, meta["budget_limit"])
    missing = [t for t in box.dropped if t["tool"] in (box.required or [])]
    if missing:
        raise Denied(f"{role.title} requires {missing[0]['name']}: {missing[0]['reason']}")


POLICY_BUDGET_CODE = "policy_budget_exhausted"


def policy_budget(db: Any, role_id: str) -> int | None:
    """The `budget` of the Policy an Agent revision pins (both immutable, so as pinned as the release), or None."""
    agent = release._rev(db, role_id.removeprefix("agent."))
    pid = json.loads(agent["body"]).get("policy") if agent is not None else None
    pol = release._rev(db, pid) if isinstance(pid, str) else None
    b = json.loads(pol["body"]).get("budget") if pol is not None else None
    return b if type(b) is int else None


def check_budget(host: Any, hc: Any, root: str, launch: int) -> None:
    """A Policy's `budget` bounds the activations of each Agent bound to it in one run (its root invocation tree):
    the Agent's charged activations (`wf_charges`, once per operation however often it is retried) up to and
    including this one. The run's launch budget bounds every activation of the tree on its own (`calls.charge`), so
    the tighter of the two stops the Agent. Past the Policy's bound the run is `blocked` with
    `policy_budget_exhausted` before the provider is called."""
    limit = host.session.read(policy_budget, hc.handler.role.id)
    if limit is None:
        return
    with host.db.read() as s:
        used = s.scalar(select(func.count(func.distinct(WfCharge.op_id))).select_from(WfCharge).join(
            WfOperation, WfOperation.op_id == WfCharge.op_id).where(
            WfCharge.root_id == root, WfOperation.handler == hc.handler.name)) or 0
    if used > limit:
        raise Fail(POLICY_BUDGET_CODE, f"{hc.handler.role.title} used all {limit} activations its Policy's budget "
                   f"allows in this run (the launch budget is {launch})", status="blocked")


def check_reply(host: Any, hc: Any, box: Any, values: dict[str, Any]) -> None:
    """A reply may carry its own binding's markers only in restricted fields."""
    reg = hc.registry
    role = hc.handler.role
    meta = host.session.read(lambda db: db.execute("SELECT root_rev FROM run_meta WHERE run_id=?", (box.root,)).fetchone())
    mine = host.session.read(release_markers, meta["root_rev"]).get(role.id) or []
    if not mine:
        return
    for port, v in values.items():
        spec = hc.handler.outputs.get(port)
        public = ntypes.redact(v, {"ref": spec.type}, reg.types, "author") if spec is not None else v
        if carries(public, mine):
            raise Denied(f"{role.title} would publish a private marker in the public output {port}")


EVIDENCE_KEPT = 4096  # assembled contents a host keeps in memory


def record_assembled(host: Any, hc: Any, box: Any, request: dict[str, Any], invoked: bool, state: str) -> str:
    """What one provider attempt was handed, as the host assembled it. The store keeps the record without prompt
    content (`local_artifact` kind `assembled`: the Skill, the actual tool manifest, the recalled memory keys and the
    retrieved references, with digests of the messages and data); the content itself stays in the host's memory for
    the isolation checks (`assembled(..., content=True)`). Never shown in ordinary views."""
    key = f"{hc.op_id}#{box.attempt}"
    body = {"run": box.root, "invocation": hc.run.id, "op": hc.op_id, "attempt": box.attempt, "role": box.role,
            "title": box.title, "site": hc.node, "skill": request.get("skill"), "invoked": invoked, "state": state,
            "tools": box.manifest(), "memory": [m["key"] for m in box.recalled], "retrieved": box.retrieved,
            "digests": {"messages": digest_of(request.get("messages")), "data": digest_of(request.get("data") or {})}}
    host.evidence[f"{box.root}|{key}"] = {"messages": request.get("messages"), "data": request.get("data"),
                                          "memory": list(box.recalled)}
    while len(host.evidence) > EVIDENCE_KEPT:
        host.evidence.pop(next(iter(host.evidence)))

    def put(db):
        row = db.execute("SELECT artifact_id FROM local_artifact WHERE run_id=? AND kind='assembled' AND intent_key=?",
                         (box.root, key)).fetchone()
        if row is not None:
            return row[0]
        aid = "as_" + service.new_id()[:16]
        db.execute("INSERT INTO local_artifact(artifact_id,run_id,op_id,kind,intent_key,body,state,seq) "
                   "VALUES(?,?,?,?,?,?,?,?)", (aid, box.root, hc.op_id, "assembled", key, canonical(body), state,
                                               service.tick(db)))
        return aid
    return host.session.write(put)


def assembled(host: Any, run_id: str, content: bool = False) -> list[dict[str, Any]]:
    """Every assembled-input record of a run, in order (host evidence, not a principal's view); with `content`, the
    messages, data and recalled memory this host handed each attempt (absent after a restart)."""
    rows = host.session.read(lambda db: [(r[0], json.loads(r[1])) for r in db.execute(
        "SELECT intent_key, body FROM local_artifact WHERE run_id=? AND kind='assembled' ORDER BY seq", (run_id,))])
    if not content:
        return [b for _, b in rows]
    return [dict(b, **host.evidence.get(f"{run_id}|{k}", {"messages": None, "data": None, "memory": None}))
            for k, b in rows]


# ====================================================================== binding-scoped state (called by the Toolbox)
def scope_of(box: Any) -> str:
    return f"{box.hc.run.id}|{box.hc.node}|{box.role}"


def permit_denial(t: dict[str, Any], args: dict[str, Any]) -> str | None:
    """A Tool revision may limit argument values (`permit`: {argument: [allowed values]})."""
    for name, allowed in (t.get("permit") or {}).items():
        if isinstance(allowed, list) and name in args and args[name] not in allowed:
            return f"{name} {args[name]!r} is outside the scope {t['name']} permits"
    return None


POLICY_KEYS = {"allow", "budget", "rules"}
RULE_KEYS = ("role", "tool", "operations", "resources", "fields", "effect", "limits", "required")
EFFECTS = ("read", "write")  # effect ceilings, narrowest first
MAX_CALLS = DEFAULT_POLICY["maxToolCalls"]  # the host's bound on the tool calls of one provider call
RULE_LIMITS = {"maxCalls": {"min": 0, "max": MAX_CALLS, "unit": "tool calls of one provider call under the rule"}}


def policy_problems(body: dict[str, Any], db: Any = None, project: str | None = None) -> list[dict[str, Any]]:
    """A Policy only restricts: it names no host grant, approval, execution identity or other selector; with the
    store, its rules are checked against the project's Tools, operations and record types (`rule_problems`)."""
    out = [service.diag(k, "unknown_selector", f"a Policy has no {k!r}: it restricts allow, budget and rules only",
                        "remove it") for k in sorted(set(body) - POLICY_KEYS)]
    return out + (rule_problems(db, project, body) if db is not None else [])


# ---------------------------------------------------------------------- Policy rules
# A rule restricts the tool calls of the Agents it covers: `role` (a Role revision; omitted: every role) and `tool`
# (a Tool revision; omitted: every pinned Tool) select the calls; `operations`, `resources` ({input: [value or
# "prefix*"]}), `fields` (a projection of the Tool's record result), `effect` (a ceiling, read < write) and `limits`
# ({maxCalls}) restrict them. An omitted restriction inherits the host ceiling; an explicit empty list permits
# nothing. With `rules` (also []) a call no rule permits is denied; without it the Policy restricts grants only.
def _op(desc: dict[str, Any]) -> str:
    return desc.get("action") or desc.get("ref") or ""


def tool_shape(db, rev_id: str, body: dict[str, Any], descs: dict[str, Any]) -> dict[str, Any]:
    """What a rule may say about one Tool revision: its operation and effect, its scope, its input ports and the
    fields of its record result (None: its result is no record)."""
    td = descs.get(body.get("capability")) or {}
    inputs, result, _ = service.tool_ports(td, body) if td else ({}, None, None)
    types = release.known_types(db)
    for site, dep in release._pins(db, rev_id):
        row = release._rev(db, dep) if site.startswith("type:") else None
        if row is not None:
            types[site[5:]] = json.loads(row["body"]).get("type")
    t = types.get(result) if isinstance(result, str) else None
    fields = [f.get("id") for f in t.get("fields") or []] if isinstance(t, dict) and t.get("kind") == "record" else None
    return {"operation": _op(td), "capability": td.get("ref"), "effect": td.get("effect"),
            "scope": body.get("scope", "read"), "inputs": dict(inputs), "result": result, "fields": fields}


def _project_tools(db, project: str, refs: Any) -> dict[str, dict[str, Any]]:
    descs, out = release.descriptors(db), {}
    for r in refs:
        row = service._project_rev(db, project, r, "tool")
        if row is not None:
            out[r] = {**tool_shape(db, r, json.loads(row["body"]), descs), "tool": r,
                      "name": service.definition(db, row["def_id"])["name"], "number": row["number"]}
    return out


def static_denial(rule: dict[str, Any], op: str, scope: str) -> str | None:
    """Why a rule permits no call of a Tool with this operation and scope, whatever the arguments (None: it may)."""
    ops = rule.get("operations")
    if isinstance(ops, list) and op not in ops:
        return f"the rule allows {'only ' + ', '.join(map(str, ops)) if ops else 'no operation'}, not {op}"
    eff = rule.get("effect")
    if eff in EFFECTS and EFFECTS.index(scope if scope in EFFECTS else "write") > EFFECTS.index(eff):
        return f"the rule's effect ceiling is {eff}: the Tool {scope}s"
    empty = sorted(k for k, v in _part(rule, "resources").items() if v == [])
    if empty:
        return f"the rule's selector permits no {empty[0]}"
    if _part(rule, "limits").get("maxCalls") == 0:
        return "the rule allows 0 calls"
    return None


def _part(rule: dict[str, Any], key: str) -> dict[str, Any]:
    return rule[key] if isinstance(rule.get(key), dict) else {}


def covers(rule: Any, role: Any, tool: str) -> bool:
    return isinstance(rule, dict) and rule.get("role") in (None, role) and rule.get("tool") in (None, tool)


def rules_denial(rules: list[Any], role: Any, tool: str, name: str, op: str, scope: str) -> str | None:
    """Why no rule permits any call of a pinned Tool (None: some rule may)."""
    mine = [(i, r) for i, r in enumerate(rules) if covers(r, role, tool)]
    if not mine:
        return f"no rule of the policy covers {name}" if rules else "the policy's rules permit no tool call"
    why = [f"rule {i + 1}: {w}" for i, r in mine if (w := static_denial(r, op, scope)) is not None]
    return "; ".join(why) if len(why) == len(mine) else None


def _matches(pattern: Any, value: Any) -> bool:
    if isinstance(pattern, str) and pattern.endswith("*"):
        return isinstance(value, str) and value.startswith(pattern[:-1])
    return pattern == value


def call_denial(rules: list[Any], role: Any, tool: str, name: str, op: str, scope: str, args: dict[str, Any],
                used: dict[int, int]) -> tuple[int | None, str | None]:
    """(the first rule permitting this call, None) or (None, why none does): the static restrictions, the resource
    selector on the call's arguments and the rule's call limit (`used`: the calls each rule already permitted)."""
    mine = [(i, r) for i, r in enumerate(rules) if covers(r, role, tool)]
    if not mine:
        return None, f"no rule of the policy covers {name}" if rules else "the policy's rules permit no tool call"
    why = []
    for i, r in mine:
        w = static_denial(r, op, scope)
        for port, pats in _part(r, "resources").items() if w is None else ():
            if port not in args:
                w = f"the call names no {port} (the rule selects it)"
            elif not any(_matches(p, args[port]) for p in pats):
                w = f"{port} {args[port]!r} is outside the rule's selector"
            if w is not None:
                break
        cap = _part(r, "limits").get("maxCalls", MAX_CALLS)
        if w is None and used.get(i, 0) >= cap:
            w = f"the rule allows {cap} call{'s' if cap != 1 else ''}"
        if w is None:
            return i, None
        why.append(f"rule {i + 1}: {w}")
    return None, "; ".join(why)


def projected(rule: dict[str, Any], result: Any) -> Any:
    """A permitted call's result as the rule's field projection shows it (omitted: every field)."""
    fields = rule.get("fields")
    if not isinstance(fields, list) or not isinstance(result, dict):
        return result
    return {k: v for k, v in result.items() if k in fields}


def rule_problems(db, project: str, body: dict[str, Any]) -> list[dict[str, Any]]:
    """The field-located problems of a Policy's rules: a malformed rule, an unknown selector (key, operation, resource
    input or projected field), an effect outside read/write, a malformed limit, and a required rule that contradicts
    its own restrictions or the Policy's allow list. A rule's role and tool are pins (`service.pins`)."""
    rules, d = body.get("rules"), service.diag
    if rules is None:
        return []
    if not isinstance(rules, list):
        return [d("rules", "invalid_policy", "rules is a list of rules (an empty list permits no tool call)")]
    tools = _project_tools(db, project, [r.get("tool") for r in rules if isinstance(r, dict)])
    known_ops = sorted({_op(x) for x in release.descriptors(db).values() if x.get("kind") == "tool"})
    allow = body.get("allow")
    out = []
    for i, r in enumerate(rules):
        p = f"rules[{i}]"
        if not isinstance(r, dict):
            out.append(d(p, "invalid_policy", "a rule is an object"))
            continue
        out += [d(f"{p}.{k}", "unknown_selector", f"a rule has no {k!r}: it selects {', '.join(RULE_KEYS)}",
                  "remove it") for k in sorted(set(r) - set(RULE_KEYS))]
        t = tools.get(r.get("tool")) if r.get("tool") is not None else None
        ops = r.get("operations")
        if ops is not None and not (isinstance(ops, list) and all(isinstance(x, str) for x in ops)):
            out.append(d(f"{p}.operations", "invalid_policy", "operations lists Tool operations"))
        elif ops:
            held = [t["operation"]] if t else known_ops
            out += [d(f"{p}.operations[{j}]", "unknown_selector",
                      f"{x} is not an operation of {t['name'] if t else 'an installed Tool'} ({', '.join(held)})")
                    for j, x in enumerate(ops) if x not in held]
        if r.get("effect") is not None and r["effect"] not in EFFECTS:
            out.append(d(f"{p}.effect", "invalid_effect", "the effect ceiling is read or write"))
        res = r.get("resources")
        if res is not None:
            if not (isinstance(res, dict) and all(isinstance(v, list) and all(
                    isinstance(x, (str, int, float, bool)) for x in v) for v in res.values())):
                out.append(d(f"{p}.resources", "invalid_selector",
                             "a resource selector maps a Tool input to its allowed values (\"prefix*\" for a prefix)"))
            elif res and t is None:
                out.append(d(f"{p}.resources", "unknown_selector", "a resource selector names inputs of the rule's "
                             "Tool", "select the Tool"))
            else:
                out += [d(f"{p}.resources.{k}", "unknown_selector", f"{k} is not an input of {t['name']} "
                          f"({', '.join(sorted(t['inputs'])) or 'it declares none'})")
                        for k in sorted(res) if k not in t["inputs"]]
        fields = r.get("fields")
        if fields is not None:
            if not (isinstance(fields, list) and all(isinstance(x, str) for x in fields)):
                out.append(d(f"{p}.fields", "invalid_policy", "fields lists record fields of the Tool's result"))
            elif fields and (t is None or t["fields"] is None):
                out.append(d(f"{p}.fields", "unknown_selector", "a projection names fields of the rule's Tool's record "
                             "result" + (f": the result of {t['name']} is no record" if t else ""),
                             "select a Tool with a record result"))
            else:
                out += [d(f"{p}.fields[{j}]", "unknown_selector", f"{x} is not a field of {t['result']}")
                        for j, x in enumerate(fields) if x not in t["fields"]]
        lim = r.get("limits")
        if lim is not None:
            if not isinstance(lim, dict):
                out.append(d(f"{p}.limits", "invalid_limits", "limits is {maxCalls?: n}"))
            else:
                out += [d(f"{p}.limits.{k}", "invalid_limits", f"a rule has no limit {k!r} (limits: maxCalls)")
                        for k in sorted(set(lim) - set(RULE_LIMITS))]
                n = lim.get("maxCalls")
                if n is not None and not (type(n) is int and 0 <= n <= MAX_CALLS):
                    out.append(d(f"{p}.limits.maxCalls", "invalid_limits", f"maxCalls is 0..{MAX_CALLS} tool calls "
                                 "(the host's bound)"))
        req = r.get("required")
        if req is not None and not isinstance(req, bool):
            out.append(d(f"{p}.required", "invalid_policy", "required is true or false"))
        elif req and r.get("tool") is None:
            out.append(d(f"{p}.required", "contradictory_binding", "a required rule names the Tool it requires"))
        elif req and t is not None:
            why = static_denial(r, t["operation"], t["scope"]) or (
                f"the allow list does not grant {t['scope']}" if isinstance(allow, list) and t["scope"] not in allow
                else None)
            if why is not None:
                out.append(d(f"{p}.required", "contradictory_binding", f"{t['name']} is required but {why}",
                             "relax the restriction, or make the rule optional"))
    return out


def tool_problems(body: dict[str, Any]) -> list[dict[str, Any]]:
    permit = body.get("permit")
    if permit is not None and not (isinstance(permit, dict) and all(isinstance(v, list) for v in permit.values())):
        return [service.diag("permit", "invalid_scope", "permit maps an argument name to its allowed values")]
    return []


def tool_denial(box: Any, t: dict[str, Any] | None, action: str, args: dict[str, Any]) -> str | None:
    if t is None:
        return f"{box.title} holds no tool for {action}"
    if t["descriptor"].get("effect") == "write" and t["scope"] != "write":
        return f"{t['name']} is read-only: it may not write"
    if box.allow is not None and t["scope"] not in box.allow:
        return f"the policy of {box.title} does not grant {t['scope']}"
    ceiling = box.host.session.read(host_grants, box.project)
    if t["scope"] not in ceiling:
        return f"the host does not grant {t['scope']} (revoked)"
    return permit_denial(t, args)


def sink_write(box: Any, args: dict[str, Any], tool: str) -> dict[str, Any]:
    """A tool's write to the isolated sink, once per operation and request (a retry or duplicate finds it)."""
    key = f"{box.hc.op_id}#tool#{digest_of(args)}"

    def put(db):
        row = db.execute("SELECT effect_id FROM effect_sink WHERE intent_key=?", (key,)).fetchone()
        if row is not None:
            return {"effect": row[0], "duplicate": True}
        eid = "ef_" + service.new_id()[:16]
        db.execute("INSERT INTO effect_sink(effect_id,run_id,tool,intent_key,body,seq) VALUES(?,?,?,?,?,?)",
                   (eid, box.root, tool, key, canonical(args), service.tick(db)))
        return {"effect": eid, "duplicate": False}
    return box.host.session.write(put)


def remember(box: Any, key: str, value: Any) -> dict[str, Any]:
    scope = scope_of(box)

    def put(db):
        aid = "me_" + service.new_id()[:16]
        db.execute("INSERT INTO local_artifact(artifact_id,run_id,op_id,kind,intent_key,body,state,seq) "
                   "VALUES(?,?,?,?,?,?,?,?)", (aid, box.root, box.hc.op_id, "memory",
                                               f"{scope}#{key}#{box.hc.op_id}#{box.attempt}",
                                               canonical({"scope": scope, "key": key, "value": value}), "sealed",
                                               service.tick(db)))
        return aid
    return {"ref": box.host.session.write(put)}


def recall(box: Any, key: str) -> Any:
    scope = scope_of(box)
    row = box.host.session.read(lambda db: db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='memory' AND intent_key LIKE ? ORDER BY seq DESC LIMIT 1",
        (box.root, f"{scope}#{key}#%")).fetchone())
    value = json.loads(row[0])["value"] if row else None
    box.recalled.append({"key": key, "value": value})
    return value


def read_artifact(box: Any, ref: Any) -> Any:
    """A sealed record by id: memory only within its own scope, any other record only within its run."""
    rid = ref.get("ref") if isinstance(ref, dict) else ref
    row = box.host.session.read(lambda db: db.execute(
        "SELECT run_id, kind, body FROM local_artifact WHERE artifact_id=?", (str(rid),)).fetchone())
    if row is None:
        raise Denied(f"{rid} is not a record this binding may read")
    body = json.loads(row["body"])
    if row["run_id"] != box.root or row["kind"] == "assembled" or (
            row["kind"] == "memory" and body.get("scope") != scope_of(box)):
        raise Denied(f"{rid} belongs to another binding or run")
    box.retrieved.append({"ref": rid, "kind": row["kind"]})
    return body.get("value") if row["kind"] == "memory" else body


def private_file(box: Any, path: str, skill: Any = None) -> str:
    """A private file of the binding's own pinned Skill; any other Skill's private files are refused."""
    own = box.hc.handler.role.skill.removeprefix("skill.")
    if skill not in (None, own):
        raise Denied(f"{box.title} is not bound to {skill}: its private files are not readable here")
    if not str(path).startswith(PRIVATE_DIR):
        raise Denied(f"{path} is not a private file")

    def get(db):
        tree = json.loads(release._rev(db, own)["body"])
        e = (tree.get("entries") or {}).get(path)
        return service.get_blob(db, e["sha256"]).decode("utf-8", "replace") if e else None
    text = box.host.session.read(get)
    if text is None:
        raise LookupError(f"{path} is not in the bound Skill")
    box.retrieved.append({"private": path})
    return text


# ====================================================================== binding changes (preview and adoption)
def _site_node(body: dict[str, Any], site: str) -> dict[str, Any] | None:
    for path, n in release.handler_refs(body):
        if path == site:
            return n
    return None


def agent_body(db, project: str, node: Any, def_id: str | None = None) -> tuple[dict[str, Any], str | None] | None:
    """(the Agent body a binding site holds, its definition): the pinned Agent revision of a leaf node, or an Agent
    body itself (of definition `def_id`)."""
    if not isinstance(node, dict):
        return None
    h = node.get("handler")
    if node.get("kind") == "agent" and isinstance(h, str) and h.startswith("agent."):
        row = service._project_rev(db, project, h[6:], "agent")
        return (json.loads(row["body"]), row["def_id"]) if row is not None else None
    return (node, def_id) if "interface" in node else None


def authority_state(db, actor: str, project: str) -> dict[str, Any]:
    """What a binding preview's token covers besides the content: the host ceiling and the actor's rights now (a
    revocation makes every earlier preview stale)."""
    return {"ceiling": sorted(host_grants(db, project)), "caps": sorted(service.caps(db, actor, project))}


def binding_access(db, project: str, before: Any, after: Any, where: str = "", def_id: str | None = None
                   ) -> dict[str, Any]:
    """The access side of rebinding one site (for the binding preview): the effective tool manifest of the Agent the
    site binds now and after (pinned tools ∩ Policy ∩ current host ceiling), what the change drops, and the
    diagnostics that block it (a required tool not granted, another Agent's private markers), located under `where`.
    `before` / `after` are leaf nodes, or Agent bodies of definition `def_id`; a site binding no Agent has no
    manifest."""
    ceiling = host_grants(db, project)
    old, new = agent_body(db, project, before, def_id), agent_body(db, project, after, def_id)
    if new is None:
        return {"manifest": None, "diagnostics": []}
    now = effective(_agent_grants(db, project, old[0]), ceiling)[0] if old is not None else []
    later, dropped = effective(_agent_grants(db, project, new[0]), ceiling)
    diags = [dict(d, path=f"{where}.{d['path']}" if where else d["path"])
             for d in agent_problems(db, project, new[0], new[1])]
    return {"manifest": {"before": now, "after": later, "dropped": dropped}, "diagnostics": diags}


ADOPT = "admin"


def require_adopt(db, actor: str, project: str) -> None:
    """Activating a binding change is its own authority, distinct from editing (`Component_Editors.md` §3)."""
    service.require_cap(db, actor, project, ADOPT)


# ====================================================================== the bound Skill of a nested leaf
def bound_skill(db, actor: str, rev_id: Any, path: Any, digest: Any = None) -> dict[str, Any]:
    """The Skill a leaf Agent site binds, following `path` (call sites from the root revision, the last one a leaf)
    through the exact child revisions each caller pinned. A composite site offers no Skill; every revision on the
    path must be visible to the actor now. `digest` (optional): the package identity the caller expects; another
    one is refused (`digest_mismatch`)."""
    if isinstance(path, str):
        path = [p for p in path.split(".") if p]
    if not isinstance(path, list) or not path:
        raise service.bad("path lists call sites from the root", location="path")
    row = service.revision_row(db, actor, rev_id)
    ancestry = [row["rev_id"]]
    for i, site in enumerate(path):
        body = json.loads(row["body"])
        n = _site_node(body, site)
        if n is None:
            raise service.missing(f"{site} is not a site of this revision")
        last = i == len(path) - 1
        if n.get("kind") == "workflowAgent":
            ref = n.get("workflow") or {}
            child = db.execute("SELECT rev_id FROM revision WHERE def_id=? AND number=?",
                               (ref.get("id"), ref.get("revision"))).fetchone()
            if child is None:
                raise service.missing("the called revision is not found")
            row = service.revision_row(db, actor, child[0])
            require_visible(db, actor, row["project_id"], row["def_id"])
            ancestry.append(row["rev_id"])
            if last:
                raise service.rejected("a composite site binds no Skill: open one of its leaves", "not_a_leaf",
                                       location="path")
            continue
        if n.get("kind") != "agent" or not last:
            raise service.rejected("only a leaf Agent site binds a Skill", "not_a_leaf", location="path")
        arow = service.revision_row(db, actor, n["handler"].removeprefix("agent."))
        a = json.loads(arow["body"])
        srow = service.revision_row(db, actor, a.get("skill"))
        tree = json.loads(srow["body"])
        owner = marker_owner(db, row["project_id"], skill_markers(db, tree))
        if owner is not None and owner != arow["def_id"]:
            raise service.forbidden("the leaf's Skill carries private markers of another Agent", "unauthorized_binding")
        ident = release.tree_identity(tree)["digest"]
        if digest is not None and digest != ident:
            raise service.conflict("the bound Skill is not the package you expect", "digest_mismatch")
        return {"path": path, "ancestry": ancestry, "owner": row["rev_id"], "site": site, "agent": arow["rev_id"],
                "skill": srow["rev_id"], "digest": ident,
                "files": sorted(p for p in tree.get("entries") or {} if not p.startswith(PRIVATE_DIR))}
    raise service.missing("the path ends at no site")


# ====================================================================== exports
def _no_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[withheld]" if _SECRET_KEY.search(str(k)) else _no_secrets(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_no_secrets(v) for v in value]
    return value


def export_run(host: Any, actor: str, rid: str) -> dict[str, Any]:
    """A run as `actor` may export it now: the run, its events, data versions, tool log, effective tool manifests and
    sink receipts. No prompt content, memory, credential or private marker; restricted values only for a reviewer."""
    from . import runs

    meta = runs.meta_row(host, actor, rid)
    gone = hidden_ops(host, actor, meta)
    attempts = [{"op": a["op"], "attempt": a["attempt"], "role": a["role"], "site": a["site"],
                 "skill": (a.get("skill") or {}).get("digest"), "invoked": a["invoked"], "state": a["state"],
                 "tools": a["tools"]} for a in assembled(host, rid) if a["op"] not in gone]
    out = {"run": runs.get_run(host, actor, rid), "events": runs.events(host, actor, rid),
           "data": runs.data(host, actor, rid), "tools": tool_log(host, actor, rid), "attempts": attempts,
           "effects": [{"effect": e["effect"], "tool": e["tool"]} for e in host.world.sink.records([rid])
                       if e["key"].split("#", 1)[0] not in gone]}
    return shown(host, actor, meta, _no_secrets(out))


def tool_log(host: Any, actor: str, rid: str) -> list[dict[str, Any]]:
    """The audited tool calls of a run (also refused ones), as `actor` may see them now."""
    from . import runs

    meta = runs.meta_row(host, actor, rid)
    gone = hidden_ops(host, actor, meta)
    rows = host.session.read(lambda db: [json.loads(r[0]) for r in db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call' ORDER BY seq", (rid,))])
    return shown(host, actor, meta, [_no_secrets(r) for r in rows if r.get("op") not in gone])


_IDS = ("definition", "def_id", "revision", "rev_id", "key", "id")


def filter_export(db, actor: str, project: str, document: Any) -> Any:
    """Any export document (a revision's bundle, a project's definitions) as `actor` may take it now: an entry (a dict
    in a list) naming a definition hidden from the actor, or a revision of one, is dropped with no placeholder (no
    name, id, count or fragment). Exporters call it before they sign the document."""
    gone = hidden(db, actor, project)
    if not gone:
        return document

    def concealed(v: Any) -> bool:
        if not isinstance(v, dict):
            return False
        for k in _IDS:
            ident = v.get(k)
            if not isinstance(ident, str):
                continue
            if ident in gone:
                return True
            row = release._rev(db, ident)
            if row is not None and row["def_id"] in gone:
                return True
        return False

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v if not concealed(x)]
        return v
    return walk(document)
