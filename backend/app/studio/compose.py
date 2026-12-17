"""Agent Studio composition: turn an Agent leaf into a child workflow, extract a part of a graph as one, preview and
commit the binding of one dependency site of a revision (adoption, route repair, rollback), verify call paths, search
the library for what fits a site, and export / import: a project to another store, or one revision with its pins
into a project of the same store (preview first; refused whole).

Nothing here has a grammar or a planner of its own. A Studio body is realised as a WAW native release (`release.py`)
and handed to the reused composition previews of `workflows/agents.py` (`preview_call`, `preview_extract`,
`_end_handler`) through `Realm`, an engine-shaped view (`releases`, `resolver`); their results are mapped back from
realised ids to Studio references ({id: definition, revision: number}, `agent.<revision>`). Every write runs in one
store transaction under an actor-scoped request key (`service.receipt`): a failed write leaves nothing, a replay
returns the original response and another body under the same key is a conflict.

    convert     an Agent leaf of a draft becomes a call of a new child workflow whose entry is the same Agent (same
                revision, same ports) and whose End passes its outputs through; the leaf's one outcome is routed as
                the child's `completed`. The child is frozen at revision 1; the caller's draft is saved once.
    extract     the selected nodes of a draft become a child workflow (`agents.preview_extract`); a selection that
                cuts a Fork-Join block or a Branch block is refused with the missing boundary nodes.
    binding     one site of a revision (`nodes.<path>.workflow`, `nodes.<path>.handler`, or an Agent's `model`,
                `skill`, `tools[i]`, `policy`) previewed against another revision, then committed as a new revision
                of the caller that changes only that site; an incompatible result can be kept as a draft instead.
    rollback    the site's previous binding restored as a new revision, everything else kept.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import re
from typing import Any

from ..errors import ApiError
from ..workflows import agents
from ..workflows.native import grammar
from . import access, categories, release, service
from .release import digest_of
from .service import bad, conflict, diag, errors_of, loads, rejected, strip_key

FORMAT = "agent-studio-project@1"
PENDING = "extracted"  # the child's id inside an extraction preview, before its definition exists
NODE_SITE = re.compile(r"nodes\.(.+)\.(workflow|handler)")
COMPONENT_SITE = re.compile(r"model|skill|policy|tools\[\d+\]")


# ====================================================================== a Studio body as the reused previews see it
class Realm:
    """One workflow body (and everything it reaches) realised as a native release, shaped like the engine the
    composition previews expect: `releases` (the one release) and `resolver` (realised id, 1 → definition). `extra`
    nodes join the closure only (a target to preview, every installed End): they are not part of the root."""

    def __init__(self, db, project: str, body: dict[str, Any], extra: list[dict[str, Any]] = (), ends: bool = False):
        self.db, self.project = db, project
        nodes = list(extra)
        if ends:
            nodes += [{"kind": "end", "handler": ref} for ref, d in release.descriptors(db).items() if d["kind"] == "end"]
        aug = dict(body, nodes={**{f"~{i}": n for i, n in enumerate(nodes)}, **(body.get("nodes") or {})})
        ps, self.problems = service.pins(db, project, "workflow", aug)
        cl = release.collect(db, "workflow", aug, ps, "draft")
        cl.workflows["draft"]["body"] = body
        self.cl = cl
        # Studio-only node keys a realised node does not carry (call-site limits), by node id and handler
        self.extras = {path.rsplit("/", 1)[-1]: (n.get("handler"), n.get("workflow"), {"limits": n["limits"]})
                       for path, n in release.handler_refs(body) if "limits" in n}
        self.reg = release.build(cl, service.packages_root(service.store_file(db)), service.reader(db))
        rel = self.reg.release
        self.releases = {rel: self.reg}
        self.defs: dict[str, dict[str, Any]] = {}
        self.back: dict[str, dict[str, Any]] = {}  # realised id → {rev, id (definition), revision (number), name}
        for rid, w in cl.workflows.items():
            wid = release.realised_id(rid, rel)
            self.defs[wid] = release.realised_definition(cl, rid, rel)
            name = service.definition(db, w["def_id"])["name"] if w.get("def_id") else "this draft"
            self.back[wid] = {"rev": rid, "id": w.get("def_id"), "revision": w.get("number"), "name": name}
        self.root = self.defs[release.realised_id("draft", rel)]

        def resolve(wf_id: str, revision: int) -> dict[str, Any] | None:
            return self.defs.get(wf_id) if revision == 1 else None
        resolve.max_depth = grammar.MAX_DEPTH  # type: ignore[attr-defined]
        self.resolver = resolve

    def realised(self, def_id: str, number: int) -> dict[str, Any] | None:
        for wid, b in self.back.items():
            if b["id"] == def_id and b["revision"] == number:
                return {"id": wid, "revision": 1}
        return None

    def ref(self, wid: Any) -> dict[str, Any] | None:
        b = self.back.get(wid) if isinstance(wid, str) else None
        return {"id": b["id"], "revision": b["revision"]} if b and b["id"] else None

    def node(self, n: dict[str, Any], nid: str | None = None) -> dict[str, Any]:
        """A realised node as Studio stores it (a site-typed handler by its descriptor ref, and the Studio-only keys
        of the body's node of the same id and target)."""
        n = copy.deepcopy(n)
        if isinstance(n.get("handler"), str):
            n["handler"] = release.site_name(n["handler"])
        if n.get("kind") == "agent":
            n.pop("role", None)
            n.pop("skill", None)
        if n.get("kind") == "workflowAgent" and isinstance(n.get("workflow"), dict):
            n["workflow"] = self.ref(n["workflow"].get("id")) or n["workflow"]
        if n.get("kind") == "loop" and isinstance(n.get("nodes"), dict):
            n["nodes"] = {k: self.node(m, k) for k, m in n["nodes"].items()}
        extra = self.extras.get(nid or "")
        if extra is not None and (n.get("handler"), n.get("workflow")) == extra[:2]:
            n.update(copy.deepcopy(extra[2]))
        return n

    def body(self, d: dict[str, Any]) -> dict[str, Any]:
        """A realised definition as a Studio workflow body."""
        out = {k: copy.deepcopy(v) for k, v in d.items() if k not in ("id", "revision", "title", "registry")}
        out = {"schemaVersion": 4, "registry": "studio@1", **out}
        out["nodes"] = {k: self.node(n, k) for k, n in (d.get("nodes") or {}).items()}
        return out

    def name(self, ident: str) -> str:
        wid, _, _ = ident.partition("@")
        b = self.back.get(wid)
        return f"{b['name']} r{b['revision']}" if b and b["id"] else ident

    def readable(self, v: Any) -> Any:
        """A preview's diagnostics and reports with realised ids replaced by definition names and revisions."""
        if isinstance(v, str):
            for wid, b in self.back.items():
                if wid in v:
                    label = f"{b['name']} r{b['revision']}" if b["id"] else b["name"]
                    v = v.replace(f"workflow:{wid}@1", label).replace(f"{wid}@1", label).replace(wid, label)
            return v
        if isinstance(v, list):
            return [self.readable(x) for x in v]
        if isinstance(v, dict):
            if set(v) == {"id", "revision"} and v.get("id") in self.back:
                return self.ref(v["id"]) or v
            return {k: self.readable(x) for k, x in v.items()}
        return v

    def authority(self) -> list[dict[str, Any]]:
        """What every Agent the body reaches may do at dispatch (its pinned tools with their scopes and its policy's
        grants), once per Agent revision, with the call sites that reach it."""
        grants = self.reg.metadata.get("agents") or {}
        out: dict[str, dict[str, Any]] = {}

        def walk(d: dict[str, Any], prefix: str, seen: tuple[str, ...]) -> None:
            for key, n in grammar.all_nodes(d).items():
                if n.get("kind") == "agent" and n.get("handler") in grants:
                    g = grants[n["handler"]]
                    a = out.setdefault(n["handler"], {"agent": n["handler"][6:], "allow": g.get("allow"),
                                                      "tools": sorted(f"{t['tool']}:{t['scope']}" for t in g["tools"]),
                                                      "sites": []})
                    a["sites"].append(prefix + key)
                elif n.get("kind") == "workflowAgent":
                    wid = (n.get("workflow") or {}).get("id")
                    if wid in self.defs and wid not in seen:
                        walk(self.defs[wid], f"{prefix}{key}>", (*seen, wid))
        walk(self.root, "", (self.root["id"],))
        return sorted(out.values(), key=lambda a: a["agent"])


def authority(db, actor: str, project: str, body: dict[str, Any]) -> list[dict[str, Any]]:
    service.require_cap(db, actor, project, "read")
    return Realm(db, project, body).authority()


def _at(body: dict[str, Any], path: str) -> tuple[dict[str, Any], str] | None:
    """The node map holding the node at `path` (a top-level id or `loop/node`) and the node's id."""
    parts = path.split("/")
    holder = body.get("nodes") or {}
    for p in parts[:-1]:
        n = holder.get(p)
        if not isinstance(n, dict) or n.get("kind") != "loop":
            return None
        holder = n.get("nodes") or {}
    return (holder, parts[-1]) if isinstance(holder.get(parts[-1]), dict) else None


def _data_at(body: dict[str, Any], path: str) -> dict[str, Any]:
    """The data records a node at `path` can read: the workflow's, and the enclosing Loop's."""
    out = dict(body.get("data") or {})
    parts = path.split("/")
    holder = body
    for p in parts[:-1]:
        holder = (holder.get("nodes") or {}).get(p) or {}
        out |= holder.get("data") or {}
    return out


def _latest(db, def_id: str):
    return db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1", (def_id,)).fetchone()


def _fresh_name(db, project: str, kind: str, base: str) -> str:
    base = base[:72]
    name, i = base, 2
    while db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind=? AND name=?", (project, kind, name)).fetchone():
        name, i = f"{base} {i}", i + 1
    return name


def _new_child(db, actor: str, project: str, name: str, body: dict[str, Any], layout: dict[str, Any]) -> dict[str, Any]:
    """A new workflow definition with `body` frozen as its revision 1, and its open draft (based on revision 1)."""
    d = service.create_draft(db, actor, {"project": project, "kind": "workflow", "name": name, "body": body,
                                         "layout": layout})
    fr = service.freeze(db, actor, d["draft"], {"generation": d["generation"]})
    return {"definition": d["definition"], "name": name, "draft": d["draft"], "revision": fr["revision"],
            "number": fr["number"]}


# ====================================================================== convert an Agent leaf
def _end_for(db, project: str, outs: dict[str, str]) -> tuple[str, dict[str, str], dict[str, str]] | None:
    """An installed End that passes the Agent's outputs through: one with the same port names first (the child's public
    outputs keep the Agent's port ids), else any whose port types fit (`agents._end_handler`), else a site-typed
    projection End (`"ports": "site"`, `release.site_ports`), which returns any typed value, its unit included,
    unchanged on a port of the same name. Returns the End's ref, {End input port: Agent output port} and {End output
    port: type}."""
    reg = Realm(db, project, service.empty_body("workflow"), ends=True).reg
    names = list(outs)
    for h in sorted(reg.handlers.values(), key=lambda x: x.name):
        if h.kind == "end" and not h.trusted and "completed" in h.statuses and set(h.inputs) == set(h.outputs) == \
                set(names) and all(h.inputs[p].type == h.outputs[p].type == outs[p] for p in names):
            return h.name, {p: p for p in h.inputs}, {p: q.type for p, q in h.outputs.items()}
    found = agents._end_handler(reg, [outs[p] for p in names]) if names else None
    if found is not None:
        h, order = found
        return h.name, {port: names[i] for port, i in zip(h.inputs, order)}, {p: q.type for p, q in h.outputs.items()}
    for ref, d in sorted(release.descriptors(db).items()):
        if d["kind"] == "end" and d.get("ports") == "site" and "completed" in (d.get("statuses") or ()):
            return ref, {p: p for p in names}, dict(outs)
    return None


def convert_plan(db, project: str, body: dict[str, Any], path: str, layout: dict[str, Any]) -> dict[str, Any]:
    """The child body, its layout and the caller's new node for converting the Agent leaf at `path` of `body`, or the
    diagnostics that refuse it. Nothing is stored."""
    at = _at(body, path)
    np = "nodes." + ".nodes.".join(path.split("/"))
    if at is None:
        raise bad(f"the draft has no node {path}", location="site")
    holder, nid = at
    n = holder[nid]
    h = n.get("handler")
    if n.get("kind") != "agent" or not (isinstance(h, str) and h.startswith("agent.")):
        raise rejected(f"{path} is a {n.get('kind')} node: only an Agent leaf converts", "not_convertible",
                       [diag(np, "not_convertible", f"{path} is not an Agent leaf", "select an Agent node")])
    arow = service._project_rev(db, project, h[6:], "agent")
    if arow is None:
        raise rejected(f"{path} pins no Agent revision of this project", "missing_pin",
                       [diag(np + ".handler", "missing_pin", "select an exact agent revision of this project")])
    iface = loads(arow["body"]).get("interface") or {}
    ins_spec, outs_spec = iface.get("inputs") or {}, iface.get("outputs") or {}
    outcomes = iface.get("outcomes") or {}
    diags: list[dict[str, Any]] = []
    if len(outcomes) != 1:
        diags.append(diag(np + ".next", "outcome_translation",
                          f"{arow['name']} has the outcomes {', '.join(outcomes) or '(none)'}: a converted child returns "
                          f"completed only, and no other outcome stands in for it",
                          "convert an Agent with one outcome, or call a child that returns each outcome and route "
                          "every return explicitly"))
    (outcome, written), = list(outcomes.items())[:1] or [(None, [])]
    if outcome is not None and set(written) != set(outs_spec):
        diags.append(diag(np + ".next", "partial_outputs", f"the outcome {outcome} writes {', '.join(written) or 'nothing'},"
                          f" not every output", "convert an Agent whose outcome writes all of its outputs"))
    nxt = n.get("next") or {}
    if outcome is not None and outcome not in nxt:
        diags.append(diag(np + ".next", "route_repair", f"{path} routes no {outcome}", f"route {outcome} first"))
    types = {p: (t if isinstance(t, str) else t.get("type")) for p, t in outs_spec.items()}
    end = _end_for(db, project, types) if not diags else None
    if not diags and end is None:
        diags.append(diag(np, "no_return_handler", f"no installed End returns {', '.join(types.values())} unchanged",
                          "install an End capability that passes these outputs through"))
    if diags:
        return {"diagnostics": diags}
    eh, take, end_ports = end
    recs = _data_at(body, path)
    cdata: dict[str, Any] = {}
    call_in: dict[str, str] = {}
    leaf_in: dict[str, str] = {}
    presence: dict[str, str] = {}
    for p, t in ins_spec.items():
        src = (n.get("in") or {}).get(p)
        typ = t if isinstance(t, str) else t.get("type")
        if src is None:
            presence[p] = "absent"  # an optional input the leaf leaves unbound stays unbound in the child
            continue
        rec = recs.get(src) or {}
        if "literal" in rec:
            cdata[p] = copy.deepcopy(rec)
            presence[p] = "literal"
        else:
            cdata[p] = {"type": rec.get("type", typ), "input": p}
            if isinstance(t, dict) and t.get("required") is False:
                cdata[p]["required"] = False  # an optional port stays optional at the call: absent stays absent
            call_in[p] = src
            presence[p] = "bound"
        leaf_in[p] = p
    taken = set(cdata) | {nid}
    leaf_out: dict[str, str] = {}
    for p in outs_spec:
        leaf_out[p] = agents._fresh(f"{nid}_{p}", taken)
        taken.add(leaf_out[p])
        cdata[leaf_out[p]] = {"type": types[p]}
    ret = agents._fresh("End", taken)
    end_out: dict[str, str] = {}
    for port, t in end_ports.items():
        end_out[port] = agents._fresh(port, taken | set(cdata))
        cdata[end_out[port]] = {"type": t}
    child = {"schemaVersion": 4, "registry": "studio@1", "entry": nid, "returns": ["completed"], "data": cdata,
             "nodes": {nid: {"kind": "agent", "handler": h, "in": leaf_in, "out": leaf_out,
                             "next": {outcome: {"node": ret}}},
                       ret: {"kind": "end", "handler": eh, "in": {port: leaf_out[a] for port, a in take.items()},
                             "out": end_out}}}
    # the End's output port i is the pass-through of its input port i, so public port i carries Agent output take[i]
    public = {a: out for (port, a), out in zip(take.items(), end_ports)}
    if "limits" in n:  # a call-specific tool limit stays at the caller's site; the child inherits it on dispatch
        call_extra = {"limits": copy.deepcopy(n["limits"])}
    else:
        call_extra = {}
    call = {"kind": "workflowAgent", "workflow": None, "in": call_in, **call_extra,
            "out": {public[p]: d for p, d in (n.get("out") or {}).items() if p in public},
            "next": {"completed": copy.deepcopy(nxt[outcome])}}
    pos = ((layout or {}).get("nodes") or {}).get(path) or {"x": 0, "y": 0}
    clayout = {"nodes": {nid: {"x": 0, "y": 0}, ret: {"x": 280, "y": 0}}, "origin": {"node": path, "position": pos}}
    return {"diagnostics": [], "child": child, "layout": clayout, "call": call, "entry": nid,
            "outcomes": {outcome: "completed"}, "ports": public, "presence": presence, "agent": h[6:],
            "agentName": arow["name"], "end": eh}


def convert(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Convert the Agent leaf at `site` of a draft into a call of a new child workflow (one draft group: the child's
    definition, revision 1 and draft, and the caller's draft saved once). `generation` is the caller draft generation
    the editor read; a concurrent save makes it stale and nothing changes."""
    row = service.draft_row(db, actor, body.get("draft") or "", "edit")
    project = row["project_id"]
    site = body.get("site")
    if not isinstance(site, str) or not site:
        raise bad("site names the node to convert (an id, or loop/node)", location="site")

    def make():
        cur = service.draft_row(db, actor, row["draft_id"], "edit")
        if cur["discarded"]:
            raise conflict("the draft was discarded", "draft_discarded")
        if body.get("generation") != cur["generation"]:
            raise conflict(f"draft generation is {cur['generation']}, not {body.get('generation')}", "stale_generation",
                           generation=cur["generation"])
        if service.definition(db, cur["def_id"])["kind"] != "workflow":
            raise bad("only a workflow draft has Agent nodes to convert", location="draft")
        # the editor's unsaved body and layout, when sent, are saved together with the conversion
        content = copy.deepcopy(body["body"]) if isinstance(body.get("body"), dict) else loads(cur["body"])
        layout = copy.deepcopy(body["layout"]) if isinstance(body.get("layout"), dict) else loads(cur["layout"])
        plan = convert_plan(db, project, content, site, layout)
        if errors_of(plan["diagnostics"]):
            raise rejected("the Agent cannot be converted", "not_convertible", plan["diagnostics"])
        name = body.get("name") or _fresh_name(db, project, "workflow", f"{plan['agentName']} workflow")
        child = _new_child(db, actor, project, name, plan["child"], plan["layout"])
        node = dict(plan["call"], workflow={"id": child["definition"], "revision": child["number"]})
        new = copy.deepcopy(content)
        holder, nid = _at(new, site)
        before = copy.deepcopy(holder[nid])
        holder[nid] = node
        saved = service.update_draft(db, actor, cur["draft_id"], {"generation": cur["generation"], "body": new,
                                                                  "layout": layout})
        diags = service.validate_component(db, project, "workflow", new, actor, cur["def_id"])
        return {"draftGroup": "dg_" + digest_of([cur["draft_id"], cur["generation"], child["revision"]])[:16],
                "draft": cur["draft_id"], "generation": saved["generation"], "site": site, "before": before,
                "node": node, "child": child, "firstNode": plan["entry"], "entry": plan["entry"],
                "outcomes": plan["outcomes"], "ports": plan["ports"], "presence": plan["presence"],
                "agent": plan["agent"], "end": plan["end"],
                "originMap": {plan["entry"]: site}, "diagnostics": diags}
    return service.receipt(db, actor, "convert:" + row["draft_id"], body.get("requestId"), strip_key(body), make)


# ====================================================================== extract a subgraph
def _site_end(realm: Realm):
    """The End an extraction falls back to when no installed End fits (as a conversion does, `_end_for`): the
    site-typed projection End, typed by the exported values and added to the realm's release."""
    def end_for(ports: dict[str, str]):
        for ref, d in sorted(release.descriptors(realm.db).items()):
            if d["kind"] == "end" and d.get("ports") == "site" and "completed" in (d.get("statuses") or ()):
                name = f"{ref}#{digest_of(ports)[:12]}"
                h = realm.reg.handlers.get(name) or realm.reg.add(release.site_handler(d, name, ports))
                return h, list(range(len(ports)))
        return None
    return end_for


def extract(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Preview (`preview: true`) or commit the extraction of `nodes` of a draft as a new child workflow called in their
    place (`agents.preview_extract`). A commit freezes the child at revision 1 and saves the caller's draft once."""
    row = service.draft_row(db, actor, body.get("draft") or "", "read" if body.get("preview") else "edit")
    project = row["project_id"]
    content = loads(row["body"])
    sel = body.get("nodes")
    if not (isinstance(sel, list) and sel and all(isinstance(x, str) for x in sel)):
        raise bad("nodes lists the node ids to extract", location="nodes")
    realm = Realm(db, project, content, ends=True)
    try:
        pv = agents.preview_extract(realm, realm.root, sel, PENDING, end_for=_site_end(realm))
    except ApiError as exc:
        raise bad(exc.message, location="nodes") from None
    out = {"nodes": pv["nodes"], "scope": pv["scope"], "callNode": pv["callNode"], "boundary": pv["boundary"],
           "interface": pv["interface"], "diagnostics": realm.readable(pv["diagnostics"]), "before": realm.authority()}
    if body.get("preview"):
        out["child"] = realm.body(pv["child"]) if pv["child"] else None
        return out

    def make():
        cur = service.draft_row(db, actor, row["draft_id"], "edit")
        if body.get("generation") != cur["generation"]:
            raise conflict(f"draft generation is {cur['generation']}, not {body.get('generation')}", "stale_generation",
                           generation=cur["generation"])
        if errors_of(out["diagnostics"]):
            raise rejected("the selection cannot be extracted", "not_extractable", out["diagnostics"])
        cbody = realm.body(pv["child"])
        name = body.get("name") or _fresh_name(db, project, "workflow", "Extracted workflow")
        child = _new_child(db, actor, project, name, cbody, {})
        caller = realm.body(pv["candidate"])
        holder, nid = _at(caller, pv["callNode"])
        holder[nid]["workflow"] = {"id": child["definition"], "revision": child["number"]}
        saved = service.update_draft(db, actor, cur["draft_id"], {"generation": cur["generation"], "body": caller})
        after = Realm(db, project, caller).authority()
        return {**out, "child": child, "draft": cur["draft_id"], "generation": saved["generation"], "after": after,
                "diagnostics": service.validate_component(db, project, "workflow", caller, actor, cur["def_id"])}
    return service.receipt(db, actor, "extract:" + row["draft_id"], body.get("requestId"), strip_key(body), make)


# ====================================================================== the binding of one site
def _target(db, project: str, target: Any):
    row = release._rev(db, target) if isinstance(target, str) else None
    if row is None or row["project_id"] != project:
        raise rejected("the target is a revision of this project", "invalid_target",
                       [diag("target", "invalid_target", "select a revision of this project")])
    return row


def preview_binding(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """What binding the dependency `site` of the caller revision `revision` to the revision `target` would change:
    the site's node or pin before and after, the bindings kept, the routes to repair, the version difference, the
    authority before and after, the other sites of the caller and the caller candidate. Nothing is stored."""
    head = service.revision_row(db, actor, body.get("revision"))
    project, def_id, kind = head["project_id"], head["def_id"], head["kind"]
    site = body.get("site")
    pins = dict(release._pins(db, head["rev_id"]))
    if not isinstance(site, str) or site not in pins:
        raise rejected(f"{site!r} is not a dependency site of {head['name']} r{head['number']}", "unknown_site",
                       [diag("site", "unknown_site", "name a site of the revision's pins", "pick one of " +
                             ", ".join(sorted(s for s in pins if not s.startswith("type:"))))])
    tgt = _target(db, project, body.get("target"))
    cur = release._rev(db, pins[site])
    content = loads(head["body"])
    repair = body.get("repair") or {}
    latest = _latest(db, def_id)
    out: dict[str, Any] = {"revision": head["rev_id"], "number": head["number"], "definition": def_id,
                           "head": {"revision": latest["rev_id"], "number": latest["number"]}, "site": site,
                           "from": {"revision": cur["rev_id"], "definition": cur["def_id"], "number": cur["number"],
                                    "name": cur["name"], "kind": cur["kind"]},
                           "to": {"revision": tgt["rev_id"], "definition": tgt["def_id"], "number": tgt["number"],
                                  "name": tgt["name"], "kind": tgt["kind"]}}
    m = NODE_SITE.fullmatch(site)
    diags: list[dict[str, Any]] = []
    if kind == "workflow" and m:
        path, what = m.group(1), m.group(2)
        if tgt["kind"] not in (("workflow",) if what == "workflow" else ("agent", "workflow")):
            raise rejected(f"{site} binds a {cur['kind']}: select a {cur['kind']} revision", "incompatible_kind",
                           [diag(site, "incompatible_kind", f"{tgt['name']} is a {tgt['kind']}")])
        extra = [{"kind": "workflowAgent", "workflow": {"id": tgt["def_id"], "revision": tgt["number"]}}
                 if tgt["kind"] == "workflow" else {"kind": "agent", "handler": release.agent_handler_name(tgt["rev_id"])}]
        realm = Realm(db, project, content, extra)
        if tgt["kind"] == "workflow":
            pv = agents.preview_call(realm, realm.root, path.split("/"), realm.realised(tgt["def_id"], tgt["number"]),
                                     repair)
        else:
            pv = agents.preview_call(realm, realm.root, path.split("/"), None, repair,
                                     handler=release.agent_handler_name(tgt["rev_id"]))
        candidate = copy.deepcopy(content)
        holder, nid = _at(candidate, path)
        holder[nid] = realm.node(pv["node"])
        scope = candidate if "/" not in path else candidate["nodes"][path.split("/")[0]]
        for did, rec in (repair.get("data") or {}).items():
            scope.setdefault("data", {})[did] = rec
        visible = _data_at(content, path)
        choices = {}
        contract_in = (pv["after"] or {}).get("inputs") or {}
        for p, t in contract_in.items():
            choices[p] = sorted(k for k, r in visible.items() if isinstance(r, dict) and r.get("type") == t)
        for p, did in (repair.get("in") or {}).items():
            if did not in visible:
                diags.append(diag(f"nodes.{path}.in.{p}", "invisible_data",
                                  f"{did} is not a data record visible at {path}",
                                  f"bind {p} to one of {', '.join(choices.get(p, [])) or 'a record of its type'}"))
        diags += realm.readable(pv["diagnostics"])
        after_realm = Realm(db, project, candidate)
        versions = realm.readable(pv["versions"])
        if versions:
            versions.pop("grants", None)  # the realised roles carry no grants: `authority` reports them
        # every other site of the caller calling the same definition, whatever revision it pins (it keeps it)
        others = [{"site": f"nodes.{k}.workflow", "revision": (m.get("workflow") or {}).get("revision")}
                  for k, m in grammar.all_nodes(content).items() if k != path and m.get("kind") == "workflowAgent"
                  and (m.get("workflow") or {}).get("id") == tgt["def_id"]]
        out |= {"before": realm.readable(pv["before"]), "after": realm.readable(pv["after"]),
                "node": {"from": holder_node(content, path), "to": holder[nid]}, "kept": pv["kept"],
                "orphaned": pv["orphaned"], "choices": choices,
                "versions": versions,
                "dependencies": {"from": [realm.name(x) for x in pv["dependencies"]["from"]],
                                 "to": [realm.name(x) for x in pv["dependencies"]["to"]]},
                "otherSites": others,
                "authority": {"from": realm.authority(), "to": after_realm.authority()}}
        acc = access.binding_access(db, project, holder_node(content, path), holder[nid], site)
    elif kind in ("agent", "role") and COMPONENT_SITE.fullmatch(site):
        if tgt["kind"] != cur["kind"]:
            raise rejected(f"{site} binds a {cur['kind']}: select a {cur['kind']} revision", "incompatible_kind",
                           [diag(site, "incompatible_kind", f"{tgt['name']} is a {tgt['kind']}")])
        candidate = copy.deepcopy(content)
        if site.startswith("tools["):
            candidate["tools"][int(site[6:-1])] = tgt["rev_id"]
        else:
            candidate[site] = tgt["rev_id"]
        out |= {"node": {"from": cur["rev_id"], "to": tgt["rev_id"]}}
        acc = access.binding_access(db, project, content, candidate, def_id=def_id)
    else:
        raise rejected(f"{site} is not a site this preview rebinds", "unknown_site",
                       [diag("site", "unknown_site", "name a call site or a component pin")])
    # the access rules (`access.binding_access`): the site's effective tool manifest now and after, and what blocks it
    out["manifest"] = acc["manifest"]
    diags += [d for d in acc["diagnostics"] if (d["path"], d["code"]) not in {(x["path"], x["code"]) for x in diags}]
    seen = {(x["path"], x["code"]) for x in diags}
    for e in service.validate_component(db, project, kind, candidate, actor, def_id):
        if (e["path"], e["code"]) not in seen and not (e["code"] == "route_repair"):
            diags.append(e)
    unchanged = candidate == content
    # a later revocation (host ceiling, the actor's rights) makes the preview stale like a moved head
    token = digest_of({"head": head["rev_id"], "site": site, "target": tgt["rev_id"], "candidate": candidate,
                       "access": access.authority_state(db, actor, project)})
    return {**out, "diagnostics": diags, "unchanged": unchanged, "runnable": not errors_of(diags) and not unchanged,
            "token": token, "candidate": candidate}


def holder_node(body: dict[str, Any], path: str) -> dict[str, Any] | None:
    at = _at(body, path)
    return copy.deepcopy(at[0][at[1]]) if at else None


def _commit(db, actor: str, head, pv: dict[str, Any], body: dict[str, Any], note: str) -> dict[str, Any]:
    latest = _latest(db, head["def_id"])
    if latest["rev_id"] != head["rev_id"]:
        raise conflict(f"{head['name']} is at revision {latest['number']}, not {head['number']}: preview again",
                       "stale_head", head={"revision": latest["rev_id"], "number": latest["number"]})
    if body.get("token") is not None and body["token"] != pv["token"]:
        raise conflict("the preview no longer matches the head or the current grants: preview again", "stale_preview")
    if pv["unchanged"]:
        raise rejected("the binding is unchanged", "unchanged", [diag(pv["site"], "unchanged", "nothing to adopt")])
    d = service.definition(db, head["def_id"])
    errs = errors_of(pv["diagnostics"])
    res = {"site": pv["site"], "from": pv["from"], "to": pv["to"], "by": actor,
           "previous": {"revision": head["rev_id"], "number": head["number"]}}
    if errs:
        if not body.get("asDraft"):
            raise rejected("the binding needs repair before activation", "binding_invalid", pv["diagnostics"])
        dr = service.create_draft(db, actor, {"project": head["project_id"], "fromRevision": head["rev_id"]})
        saved = service.update_draft(db, actor, dr["draft"], {"generation": dr["generation"], "body": pv["candidate"]})
        return {**res, "activated": False, "draft": saved["draft"], "generation": saved["generation"],
                "diagnostics": pv["diagnostics"]}
    access.require_adopt(db, actor, head["project_id"])  # activation is not editing
    pub = service.publish_revision(db, actor, d, pv["candidate"], loads(head["layout"]), note)
    # content identical to an earlier revision is that revision (one digest per definition): the head does not move
    return {**res, "activated": pub["created"], "revision": pub["revision"], "number": pub["number"], "created": pub["created"],
            "digest": pub["digest"], "diagnostics": pv["diagnostics"]}


def commit_binding(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Adopt `target` at `site` of the head revision `revision` as a new revision that changes only that site. A head
    that moved since the preview is stale; an incompatible binding is refused, or kept as a draft with `asDraft`."""
    head = service.revision_row(db, actor, body.get("revision"))
    service.require_cap(db, actor, head["project_id"], "edit")

    def make():
        pv = preview_binding(db, actor, body)
        return _commit(db, actor, head, pv, body, f"adopt {pv['to']['name']} r{pv['to']['number']} at {pv['site']}")
    return service.receipt(db, actor, "binding:" + head["def_id"], body.get("requestId"), strip_key(body), make)


def site_history(db, actor: str, rev_id: str, site: str) -> list[dict[str, Any]]:
    """The revisions of the caller up to `rev_id`, each with what `site` was bound to."""
    head = service.revision_row(db, actor, rev_id)
    out = []
    for r in db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND number<=? ORDER BY number",
                        (head["def_id"], head["number"])):
        dep = dict(release._pins(db, r["rev_id"])).get(site)
        row = release._rev(db, dep) if dep else None
        out.append({"revision": r["rev_id"], "number": r["number"], "site": site,
                    "binding": {"revision": dep, "name": row["name"], "number": row["number"]} if row else None})
    return out


def rollback(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Restore the binding `site` had before the head's (the node, or the pin, of the latest earlier revision bound
    otherwise) as a new revision of the caller; every other change since then is kept."""
    head = service.revision_row(db, actor, body.get("revision"))
    service.require_cap(db, actor, head["project_id"], "edit")
    site = body.get("site")

    def make():
        hist = site_history(db, actor, head["rev_id"], site)
        now = hist[-1]["binding"]
        prior = next((h for h in reversed(hist[:-1]) if h["binding"] != now and h["binding"] is not None), None)
        if now is None or prior is None:
            raise rejected(f"{site} has no earlier binding to restore", "no_prior_binding",
                           [diag("site", "no_prior_binding", f"{site} was never bound otherwise")])
        m = NODE_SITE.fullmatch(site)
        content = loads(head["body"])
        if m:
            old = loads(release._rev(db, prior["revision"])["body"])
            candidate = copy.deepcopy(content)
            holder, nid = _at(candidate, m.group(1))
            holder[nid] = holder_node(old, m.group(1))
            acc = access.binding_access(db, head["project_id"], holder_node(content, m.group(1)),
                                        holder[nid], site)
            pv = {"site": site, "unchanged": candidate == content, "candidate": candidate,
                  "diagnostics": acc["diagnostics"] + service.validate_component(
                      db, head["project_id"], "workflow", candidate, actor, head["def_id"]),
                  "token": None}
        else:
            pv = preview_binding(db, actor, {"revision": head["rev_id"], "site": site,
                                             "target": prior["binding"]["revision"]})
        pv |= {"from": now, "to": prior["binding"]}
        return dict(_commit(db, actor, head, pv, {"asDraft": False}, f"roll back {site} to {prior['binding']['name']} "
                                                                     f"r{prior['binding']['number']}"),
                    restored={"from": prior["number"]})
    return service.receipt(db, actor, "rollback:" + head["def_id"], body.get("requestId"), strip_key(body), make)


# ====================================================================== call paths
def call_path(db, cl: Any, def_id: str, root: str = "draft") -> list[dict[str, Any]] | None:
    """The call path from the root of a closure back to a revision of its own definition (`def_id`), whatever the
    revision: [{name, revision, site}, …] ending at the repeated definition, else None. Every call site counts, also
    one on a route that is never taken."""
    by_ref = {(w["def_id"], w["number"]): rid for rid, w in cl.workflows.items()}

    def walk(rid: str, trail: list[dict[str, Any]], seen: set[str]) -> list[dict[str, Any]] | None:
        for path, n in release.handler_refs(cl.workflows[rid]["body"]):
            ref = n.get("workflow") if n.get("kind") == "workflowAgent" else None
            if not isinstance(ref, dict):
                continue
            child = by_ref.get((ref.get("id"), ref.get("revision")))
            if child is None:
                continue
            w = cl.workflows[child]
            step = {"definition": w["def_id"], "name": service.definition(db, w["def_id"])["name"],
                    "revision": w["number"], "site": f"nodes.{path}.workflow"}
            if w["def_id"] == def_id:
                return [*trail, step]
            if child not in seen:
                found = walk(child, [*trail, step], seen | {child})
                if found:
                    return found
        return None
    return walk(root, [], {root})


def path_text(head: str, path: list[dict[str, Any]]) -> str:
    return " → ".join([head, *(f"{s['name']} r{s['revision']} (at {s['site']})" for s in path)])


def verify_revision(db, rev_id: str) -> list[dict[str, Any]]:
    """The call-path problems of a stored workflow revision (a cycle by definition, whatever the revision, or a call
    deeper than the limit), checked again before a launch dispatches anything."""
    row = release._rev(db, rev_id)
    if row is None or row["kind"] != "workflow":
        return []
    cl = release.collect(db, "workflow", loads(row["body"]), release._pins(db, rev_id), rev_id)
    out = []
    path = call_path(db, cl, row["def_id"], rev_id)
    if path:
        out.append(diag(path[0]["site"], "call_cycle", f"{row['name']} would call itself: "
                        f"{path_text(row['name'] + ' r' + str(row['number']), path)}",
                        "call another workflow, or remove the call"))
    by_ref = {(w["def_id"], w["number"]): rid for rid, w in cl.workflows.items()}

    def depth(rid: str, chain: list[str]) -> list[str] | None:
        if len(chain) > grammar.MAX_DEPTH:
            return chain
        for p, n in release.handler_refs(cl.workflows[rid]["body"]):
            ref = n.get("workflow") if n.get("kind") == "workflowAgent" else None
            child = by_ref.get(((ref or {}).get("id"), (ref or {}).get("revision"))) if isinstance(ref, dict) else None
            if child is not None and child not in chain:
                w = cl.workflows[child]
                deep = depth(child, [*chain, f"{service.definition(db, w['def_id'])['name']} r{w['number']}"])
                if deep:
                    return deep
        return None
    deep = None if path else depth(rev_id, [f"{row['name']} r{row['number']}"])
    if deep:
        out.append(diag("nodes", "depth_exceeded", f"the call depth reaches {len(deep)}, above the limit "
                        f"{grammar.MAX_DEPTH} (the root counts as 1): {' → '.join(deep)}",
                        "flatten a level of the composition"))
    return out


def check_launch(db, rev_id: str) -> None:
    probs = verify_revision(db, rev_id)
    if probs:
        raise rejected("the revision's calls are invalid: nothing was dispatched", probs[0]["code"], probs)


# ====================================================================== library search
def library(db, actor: str, project: str, q: str | None = None, kind: str | None = None,
            revision: str | None = None, site: str | None = None) -> dict[str, Any]:
    """The project's definitions matching `q` and `kind`; with a caller `revision` and `site`, each revision says
    whether binding it there is compatible (the preview's error codes otherwise)."""
    items = service.catalog(db, actor, project, kind, q)
    if revision and site:
        for it in items:
            for r in it["revisions"]:
                try:
                    pv = preview_binding(db, actor, {"revision": revision, "site": site, "target": r["revision"]})
                    errs = errors_of(pv["diagnostics"])
                    r["compatible"] = not errs
                    r["problems"] = sorted({e["code"] for e in errs})
                except ApiError as exc:  # an unrelated kind or an unrealisable target is simply not compatible
                    r["compatible"], r["problems"] = False, [getattr(exc, "code", "incompatible")]
    return {"project": project, "items": items}


# ====================================================================== export and import
def _exported(db, actor: str, project: str, doc: dict[str, Any]) -> dict[str, Any]:
    """The one exit of every Studio export document: as `actor` may take it now (`access.filter_export`: nothing of a
    definition hidden from them), then signed."""
    doc = access.filter_export(db, actor, project, doc)
    return dict(doc, digest=digest_of(doc))


def export_project(db, actor: str, project: str) -> dict[str, Any]:
    """Every definition of a project the actor may see, with all its revisions (body, layout, note) and the blobs its
    Skills hold, in a store-independent document. References stay the store's ids; `import_project` maps them to the
    new ones."""
    service.require_cap(db, actor, project, "read")
    name = db.execute("SELECT name FROM project WHERE project_id=?", (project,)).fetchone()[0]
    return _exported(db, actor, project, _document(db, actor, project, name, None))


def export_revision(db, actor: str, rev_id: str) -> dict[str, Any]:
    """One revision as a project document: its `root` ({definition, revision} keys), and every definition it reaches
    through its pins (also through earlier revisions) with its revisions up to the last one reached, so the numbers
    and pins it was frozen with hold in the copy."""
    row = service.revision_row(db, actor, rev_id)
    upto: dict[str, int] = {}
    todo, seen = [rev_id], set()
    while todo:
        rid = todo.pop()
        if rid in seen:
            continue
        seen.add(rid)
        r = release._rev(db, rid)
        upto[r["def_id"]] = max(upto.get(r["def_id"], 0), r["number"])
        todo += [x[0] for x in db.execute("SELECT rev_id FROM revision WHERE def_id=? AND number<?",
                                          (r["def_id"], r["number"]))]
        todo += [dep for _, dep in release._pins(db, rid)]
    doc = _document(db, actor, row["project_id"], row["name"], upto)
    doc["root"] = {"definition": row["def_id"], "revision": rev_id}
    return _exported(db, actor, row["project_id"], doc)


def _document(db, actor: str, project: str, name: str, upto: dict[str, int] | None) -> dict[str, Any]:
    gone = access.hidden(db, actor, project)  # (their Skills' blobs are not collected either)
    filed = categories.of_project(db, project)
    defs, blobs = [], {}
    for d in db.execute("SELECT * FROM definition WHERE project_id=? ORDER BY created_seq", (project,)).fetchall():
        if d["def_id"] in gone or (upto is not None and d["def_id"] not in upto):
            continue
        revs = []
        for r in db.execute("SELECT * FROM revision WHERE def_id=? AND number<=? ORDER BY number",
                            (d["def_id"], upto[d["def_id"]] if upto is not None else 1 << 62)).fetchall():
            b = loads(r["body"])
            if d["kind"] == "skill":
                for e in (b.get("entries") or {}).values():
                    blobs[e["sha256"]] = base64.b64encode(service.get_blob(db, e["sha256"])).decode()
            revs.append({"key": r["rev_id"], "number": r["number"], "body": b, "layout": loads(r["layout"]),
                         "note": r["note"]})
        defs.append({"key": d["def_id"], "kind": d["kind"], "name": d["name"], "archived": bool(d["archived"]),
                     "revisions": revs})
        if d["def_id"] in filed:  # (left out when unfiled: an export without categories reads as before)
            defs[-1]["category"] = filed[d["def_id"]]
    return {"format": FORMAT, "name": name, "definitions": defs, "blobs": blobs}


def _refs(v: Any, revs: set[str], defs: set[str], out: set[tuple[str, Any]]) -> None:
    if isinstance(v, str):
        if v in revs:
            out.add(("rev", v))
        elif v.startswith("agent.") and v[6:] in revs:
            out.add(("rev", v[6:]))
    elif isinstance(v, dict):
        if set(v) == {"id", "revision"} and v.get("id") in defs:
            out.add(("call", (v["id"], v["revision"])))
        for x in v.values():
            _refs(x, revs, defs, out)
    elif isinstance(v, list):
        for x in v:
            _refs(x, revs, defs, out)


def _rewrite(v: Any, revs: dict[str, str], defs: dict[str, str]) -> Any:
    if isinstance(v, str):
        if v in revs:
            return revs[v]
        if v.startswith("agent.") and v[6:] in revs:
            return "agent." + revs[v[6:]]
        return v
    if isinstance(v, dict):
        if set(v) == {"id", "revision"} and v.get("id") in defs:
            return {"id": defs[v["id"]], "revision": v["revision"]}
        return {k: _rewrite(x, revs, defs) for k, x in v.items()}
    if isinstance(v, list):
        return [_rewrite(x, revs, defs) for x in v]
    return v


def _types_of(body: dict[str, Any], kind: str) -> set[str]:
    if kind == "workflow":
        return release.data_types(body)
    if kind == "agent":
        iface = body.get("interface") or {}
        return release.interface_types(iface)
    if kind == "type":
        return release.type_refs(body.get("type"))
    return set()


def import_project(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Import a document (one request key, one import). Without `project`: recreate the exported project as a new
    project of this store; every revision is checked by the ordinary validation (`service.validate_component`) in
    dependency order and stored with its layout, or the whole import is refused at the first offending revision with
    its paths and repairs. With `project`: the document's `root` revision (`export_revision`) becomes a draft of that
    project, of a new definition (`name`, else the root's name) or of the existing one `into`; see `_import_into`.
    Nothing runs."""
    return service.receipt(db, actor, "import", body.get("requestId"), strip_key(body), lambda: _import(db, actor, body))


def preview_import(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """The same import, undone: `{valid, code, diagnostics, plan}`. Nothing stays written."""
    db.execute("SAVEPOINT import_preview")
    try:
        res = _import(db, actor, body)
        out = {"valid": True, "code": None, "diagnostics": [], "plan": res.get("plan")}
    except ApiError as exc:
        if exc.status != 422:
            raise
        out = {"valid": False, "code": exc.code, "diagnostics": exc.details.get("diagnostics") or [], "plan": None}
    finally:
        db.execute("ROLLBACK TO import_preview")
        db.execute("RELEASE import_preview")
    return out


def _import(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    doc = body.get("document")
    if isinstance(doc, str):  # the document as exported text: a key written twice is an error, not a choice
        doc, probs = _parse(doc)
        if probs:
            raise rejected("the document repeats a key", "import_invalid", probs)
    probs = _shape(doc)
    if probs:
        raise rejected("the document is not a project export", "import_invalid", probs)
    dg = digest_of({k: v for k, v in doc.items() if k != "digest"})
    if doc.get("digest") not in (None, dg) or (body.get("project") is not None and doc.get("digest") is None):
        raise rejected("the document was changed after export", "import_invalid",
                       [diag("digest", "digest_mismatch", "the export digest does not match its content",
                             "export the project again")])
    if body.get("project") is not None:
        return _import_into(db, actor, body, doc)
    for k, b64 in (doc.get("blobs") or {}).items():
        try:
            data = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            data = b""
        if hashlib.sha256(data).hexdigest() != k:
            raise rejected("a blob does not match its digest", "import_invalid",
                           [diag(f"blobs.{k}", "blob_mismatch", "the blob's bytes do not have this digest",
                                 "export the project again")])
        service.put_blob(db, data)
    order, cyc = _order(doc)
    if cyc:
        raise rejected("the document's calls form a cycle", "call_cycle", cyc)
    pid = service.create_project(db, actor, body.get("name") or doc["name"])["project"]
    defs_by_key = {d["key"]: d for d in doc["definitions"]}
    dmap: dict[str, str] = {}
    rmap: dict[str, str] = {}
    for d in doc["definitions"]:
        dr = service.create_draft(db, actor, {"project": pid, "kind": d["kind"], "name": d["name"]})
        service.discard_draft(db, actor, dr["draft"])
        dmap[d["key"]] = dr["definition"]
    for dkey, rkey in order:
        d = defs_by_key[dkey]
        r = next(x for x in d["revisions"] if x["key"] == rkey)
        where = f"definitions[{d['name']}].revisions[{r['number']}]"
        content = _rewrite(r["body"], rmap, dmap)
        try:
            content = service._normalise(db, d["kind"], content)
        except Exception as exc:
            raise rejected(f"{where} is not a {d['kind']} body", "import_invalid",
                           [diag(f"{where}.body", getattr(exc, "code", "invalid_body"), str(exc),
                                 "export the project again")]) from None
        diags = service.validate_component(db, pid, d["kind"], content, actor, dmap[dkey])
        errs = errors_of(diags)
        if errs:
            raise rejected(f"{where} has errors: nothing was imported", "import_invalid",
                           [dict(e, path=f"{where}.body.{e['path']}" if e["path"] else f"{where}.body",
                                 repair=e.get("repair") or REPAIRS.get(e["code"], "correct it in the source "
                                                                                 "project and export again"))
                            for e in errs])
        pub = service.publish_revision(db, actor, service.definition(db, dmap[dkey]), content, r.get("layout") or {},
                                       r.get("note") or "", refresh=False)
        if pub["number"] != r["number"]:
            raise rejected(f"{where} repeats an earlier revision", "import_invalid",
                           [diag(f"{where}.body", "duplicate_revision", "two revisions have the same content",
                                 "export the project again")])
        rmap[rkey] = pub["revision"]
    for d in doc["definitions"]:
        if d.get("archived"):
            service.archive(db, actor, dmap[d["key"]], True)
        categories.restore(db, actor, dmap[d["key"]], d.get("category"))
    return {"project": pid, "definitions": dmap, "revisions": rmap,
            "plan": {"name": body.get("name") or doc["name"],
                     "definitions": [{"name": d["name"], "kind": d["kind"], "revisions": len(d["revisions"])}
                                     for d in doc["definitions"]]}}


def _import_into(db, actor: str, body: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """The document's root revision as a draft of the store's project `project`. The copy keeps the exact revisions
    the root pins, so each of them must be in this store with the exported content, belong to `project` and be
    readable by the importer; the draft must validate (a call back into `into` is a cycle) and its name be free.
    Every problem is listed and the import refused whole (`import_invalid`)."""
    project = body["project"]
    service.require_cap(db, actor, project, "edit")
    revs = {r["key"]: (d, r) for d in doc["definitions"] for r in d["revisions"]}
    root = doc.get("root") if isinstance(doc.get("root"), dict) else {}
    if root.get("revision") not in revs:
        raise rejected("the document has no root revision", "import_invalid",
                       [diag("root", "invalid_document", "an import into a project takes one exported revision",
                             "export the revision")])
    d0, r0 = revs[root["revision"]]
    if d0["kind"] != "workflow":
        raise rejected("only a workflow revision is imported into a project", "import_invalid",
                       [diag("root", "invalid_document", f"{d0['name']} is a {d0['kind']}", "export a workflow")])
    content, out, deps = r0["body"], [], []
    for site, ref in _sites(content):
        row = release._rev(db, ref) if isinstance(ref, str) else (db.execute(
            "SELECT r.*, d.kind, d.name FROM revision r JOIN definition d USING(def_id) WHERE d.def_id=? AND "
            "r.number=?", (ref[0], ref[1])).fetchone() if isinstance(ref, tuple) else None)
        if row is None:
            out.append(diag(site, "missing_pin", f"{site} pins a revision this store does not have",
                            "import into the store it was exported from"))
            continue
        label = f"{row['name']} r{row['number']}"
        deps.append({"site": site, "revision": row["rev_id"], "kind": row["kind"], "name": row["name"],
                     "number": row["number"]})
        if "read" not in service.caps(db, actor, row["project_id"]):
            out.append(diag(site, "unauthorized_dependency", f"{label} is not readable by {actor}",
                            "ask for read access to its project"))
        elif row["project_id"] != project:
            out.append(diag(site, "foreign_dependency", f"{label} belongs to another project",
                            "import into the project that holds the pinned revisions"))
        elif row["rev_id"] not in revs or revs[row["rev_id"]][1]["body"] != loads(row["body"]):
            out.append(diag(site, "dependency_changed", f"{label} has other content than the exported one",
                            "export the revision again"))
    into = body.get("into")
    if into is not None:
        dfn = db.execute("SELECT * FROM definition WHERE def_id=? AND project_id=? AND kind='workflow'",
                         (into, project)).fetchone() if isinstance(into, str) else None
        if dfn is None:
            out.append(diag("into", "missing_definition", "into is a workflow definition of this project"))
            into = None
        name = dfn["name"] if dfn is not None else None
    else:
        name = body.get("name") or d0["name"]
        if not (isinstance(name, str) and service.NAME.fullmatch(name)):
            out.append(diag("name", "invalid_name", "name must be 1-80 letters, digits, spaces or ._-"))
        elif db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind='workflow' AND name=?",
                        (project, name)).fetchone():
            out.append(diag("name", "name_taken", f"a workflow named {name} exists", "choose another name"))
    if not out:
        out = errors_of(service.validate_component(db, project, "workflow", content, actor, def_id=into))
    if out:
        raise rejected("the import has errors: nothing was imported", "import_invalid", out, location=out[0]["path"])
    spec = {"project": project, "body": content, "layout": r0.get("layout") or {}}
    spec |= {"definition": into} if into else {"kind": "workflow", "name": name}
    dr = service.create_draft(db, actor, spec)
    return {"project": project, "draft": dr["draft"], "definition": dr["definition"], "generation": dr["generation"],
            "plan": {"project": project, "name": name, "into": into, "dependencies": deps}}


def _sites(body: dict[str, Any]) -> list[tuple[str, Any]]:
    """The dependency sites of a workflow body: an Agent's revision id, a call's (definition, number)."""
    out: list[tuple[str, Any]] = []
    for path, n in release.handler_refs(body):
        if n.get("kind") == "agent":
            h = n.get("handler")
            out.append((f"nodes.{path}.handler", h[6:] if isinstance(h, str) and h.startswith("agent.") else None))
        elif n.get("kind") == "workflowAgent":
            ref = n.get("workflow") if isinstance(n.get("workflow"), dict) else {}
            out.append((f"nodes.{path}.workflow", (ref.get("id"), ref.get("revision"))))
    return out


class _Obj(dict):
    dups: list[str]


def _parse(text: str) -> tuple[Any, list[dict[str, Any]]]:
    def hook(pairs):
        o = _Obj()
        o.dups = []
        for k, v in pairs:
            if k in o:
                o.dups.append(k)
            o[k] = v
        return o
    try:
        doc = json.loads(text, object_pairs_hook=hook)
    except ValueError as exc:
        return None, [diag("document", "invalid_json", f"the document is not JSON: {exc}", "export the project again")]
    out: list[dict[str, Any]] = []

    def walk(v: Any, path: str) -> Any:
        if isinstance(v, dict):
            for k in getattr(v, "dups", []):
                out.append(diag(f"{path}.{k}" if path else k, "duplicate_key",
                                f"{k} is written twice in {path or 'the document'}: one would silently replace the other",
                                f"keep one {k} (each case, route or record has its own key)"))
            return {k: walk(x, f"{path}.{k}" if path else k) for k, x in v.items()}
        if isinstance(v, list):
            named = []
            for i, x in enumerate(v):
                label = i
                if isinstance(x, dict) and path == "definitions" and isinstance(x.get("name"), str):
                    label = x["name"]
                elif isinstance(x, dict) and path.endswith(".revisions") and type(x.get("number")) is int:
                    label = x["number"]
                named.append(walk(x, f"{path}[{label}]"))
            return named
        return v
    return walk(doc, ""), out


REPAIRS = {
    "unknown_type": "declare the type, or pick a catalog type",
    "missing_pin": "import the component it names in the same document",
}


def _shape(doc: Any) -> list[dict[str, Any]]:
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        return [diag("format", "unknown_format", f"the document is not {FORMAT}", "export the project again")]
    out = []
    defs = doc.get("definitions")
    if not isinstance(defs, list):
        return [diag("definitions", "invalid_document", "definitions is a list", "export the project again")]
    for i, d in enumerate(defs):
        if not (isinstance(d, dict) and d.get("kind") in service.KINDS and isinstance(d.get("key"), str)
                and isinstance(d.get("name"), str) and isinstance(d.get("revisions"), list)
                and all(isinstance(r, dict) and isinstance(r.get("key"), str) and type(r.get("number")) is int
                        and isinstance(r.get("body"), dict) for r in d["revisions"])):
            out.append(diag(f"definitions[{i}]", "invalid_document", "a definition is {key, kind, name, revisions}",
                            "export the project again"))
    return out


def _order(doc: dict[str, Any]) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    """The revisions in an order where each one's dependencies come first (a type by name: every revision of it),
    or the cycle that prevents it."""
    revs = {r["key"]: (d, r) for d in doc["definitions"] for r in d["revisions"]}
    by_call = {(d["key"], r["number"]): r["key"] for d in doc["definitions"] for r in d["revisions"]}
    types = {d["name"]: [r["key"] for r in d["revisions"]] for d in doc["definitions"] if d["kind"] == "type"}
    defs = {d["key"] for d in doc["definitions"]}
    need: dict[str, list[tuple[str, str]]] = {}
    for key, (d, r) in revs.items():
        found: set[tuple[str, Any]] = set()
        _refs(r["body"], set(revs), defs, found)
        deps = []
        for k, v in sorted(found, key=str):
            dep = v if k == "rev" else by_call.get(v)
            if dep and dep != key:
                deps.append((dep, f"{k}"))
        for t in sorted(_types_of(r["body"], d["kind"])):
            deps += [(x, "type") for x in types.get(t, []) if x != key]
        earlier = [x["key"] for x in d["revisions"] if x["number"] < r["number"]]
        need[key] = deps + [(x, "revision") for x in earlier]
    order: list[tuple[str, str]] = []
    state: dict[str, int] = {}

    def visit(k: str, trail: list[str]) -> list[str] | None:
        if state.get(k) == 2:
            return None
        if state.get(k) == 1:
            return [*trail[trail.index(k):], k]
        state[k] = 1
        for dep, _ in need[k]:
            cyc = visit(dep, [*trail, k])
            if cyc:
                return cyc
        state[k] = 2
        order.append((revs[k][0]["key"], k))
        return None
    for k in revs:
        cyc = visit(k, [])
        if cyc:
            names = [f"{revs[x][0]['name']} r{revs[x][1]['number']}" for x in cyc]
            first = revs[cyc[0]]
            return [], [diag(f"definitions[{first[0]['name']}].revisions[{first[1]['number']}].body.nodes",
                             "call_cycle", f"the calls form a cycle: {' → '.join(names)}",
                             "call another workflow, or remove the call")]
    return order, []

