"""Open bound Skill: resolve the Skill an Agent node binds and open its verified, read-only package.

`resolve_binding` answers from stable coordinates only — the host, the workflow id, an immutable revision (or a run,
whose pinned definition is then used) and the full node path. Nothing is derived from a label, a handler's spelling or
a data connection: the handler, role and Skill come from the saved node and the registry release it names.

    schema 2 (reference@1 / reference@4)   the Skill is one reviewed file of the release (`skills/<ref>.md`); it is
                                            presented as `SKILL.md` of a one-file package, verified against the
                                            release manifest's hash of that Skill
    schema 3 / 4 (native releases)          the Skill is a reviewed package the release registers; its identity is
                                            recomputed from the bytes on disk and compared with the registered one

The source is `readable` only when the bytes verify; otherwise the permitted binding is shown with the reason a fork
is unavailable. A source is never reconstructed from a digest. Forking makes a separate draft (`skill_packages.py`):
saving or exporting it changes no graph, registry or run.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..deps import AppContext
from ..errors import ApiError
from ..models import WfRun
from ..skill_packages import ENTRY, HOST_ID, PackageProblem, build_tree, file_view, tree_view
from .native import inline, nesting
from .native import packages as npk
from .native.grammar import all_data, all_nodes

BINDING_SCHEMA = 1
NATIVE_SCHEMAS = (3, 4)


def _diag(severity: str, code: str, message: str) -> dict[str, str]:
    return {"severity": severity, "code": code, "message": message}


def _definition(ctx: AppContext, workflow: str, revision: int | None, run: str | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The immutable definition the coordinates name: a saved revision, or the one a run pinned (with its pins)."""
    from .routes import load_definition

    if run:
        with ctx.db.read() as s:
            r = s.get(WfRun, run)
            if r is None:
                raise PackageProblem("no_run", f"no run {run!r}", 404)
            d, pins = json.loads(r.definition_json), json.loads(r.resolved_json)
        if workflow and d.get("id") != workflow or revision and d.get("revision") != revision:
            raise PackageProblem("no_binding", f"the run {run} pinned {d.get('id')} revision {d.get('revision')}, not "
                                               f"{workflow} revision {revision}", 409)
        return d, pins
    if not isinstance(revision, int) or revision < 1:
        raise PackageProblem("no_binding", "an immutable workflow revision is required: an unsaved graph has no resolved "
                                           "binding (save it, then open the bound Skill of that revision)", 409)
    try:
        return load_definition(ctx, workflow, revision), None
    except ApiError as exc:
        raise PackageProblem(exc.code, exc.message, exc.status) from None


def _node(d: dict[str, Any], path: list[str]) -> dict[str, Any] | None:
    if d.get("schemaVersion") in NATIVE_SCHEMAS:
        return all_nodes(d).get("/".join(path))
    n: Any = d
    for seg in path:
        n = (n.get("nodes") or {}).get(seg) if isinstance(n, dict) else None
    return n if isinstance(n, dict) and path else None


def _target(route: Any) -> str | None:
    """Where a route leads, as the definition states it."""
    if isinstance(route, str):
        return route
    if isinstance(route, dict):
        for k in ("node", "repeat"):
            if isinstance(route.get(k), str):
                return route[k]
        if "exit" in route:
            return f"exit:{route['exit']}"
    return None


def resolve_binding(ctx: AppContext, host: str | None, workflow: str | None, revision: int | None, node_path: list[str],
                    run: str | None = None, viewer: str | None = None,
                    ) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, str]]]:
    """(binding, verified package tree with its bytes or None, diagnostics) of the Agent node at `node_path`. When host
    policy revoked `viewer`'s source privilege on the workflow (or on the child that holds the leaf), the permitted
    binding is returned without its package: `sourceAccess` is `denied`."""
    from . import library

    binding, pkg, diags = _resolve(ctx, host, workflow, revision, node_path, run)
    owners = {workflow or "", binding["workflow"]} - {""}
    if any(not library.allowed(ctx, w, viewer, "source") for w in owners):
        binding["sourceAccess"] = "denied"
        diags = [x for x in diags if x["severity"] != "info"] + [_diag(
            "error", "source_denied", "host policy does not permit reading the source of this Skill: the binding is "
                                      "shown, the package is not opened and no draft can be made from it")]
        return binding, None, diags
    return binding, pkg, diags


def _denied(diags: list[dict[str, str]]) -> PackageProblem | None:
    d = next((x for x in diags if x["code"] == "source_denied"), None)
    return PackageProblem("source_denied", d["message"], 403) if d else None


def _resolve(ctx: AppContext, host: str | None, workflow: str | None, revision: int | None, node_path: list[str],
             run: str | None = None) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, str]]]:
    from .routes import engine

    if host != HOST_ID:
        raise PackageProblem("unknown_host", f"no workflow host {host!r} (this app is the host {HOST_ID!r})", 404)
    from . import library

    d, pins = _definition(ctx, workflow or "", revision, run)
    try:  # a path through workflow Agent nodes names a node of the pinned child revision
        d, local, pins, ancestry = nesting.descend(engine(ctx), d, node_path, pins, run=run,
                                                   visible=lambda w: library.visible(ctx, w, None))
    except nesting.NestingProblem as exc:
        raise PackageProblem(exc.code, exc.message, exc.status, **exc.details) from None
    n = _node(d, local)
    where = f"{d.get('id')} revision {d.get('revision')}, node {'/'.join(local)}"
    if n is None:
        raise PackageProblem("no_binding", f"{where}: no such node", 404)
    if n.get("kind") == "workflowAgent":
        raise PackageProblem("not_agent", f"{where} calls the workflow {n['workflow']['id']} revision "
                                          f"{n['workflow']['revision']}: open that workflow; its own Agent leaves bind "
                                          f"their Skills", 400, kind="workflowAgent", workflow=dict(n["workflow"]))
    if n.get("kind") != "agent":
        raise PackageProblem("not_agent", f"{where} is a {n.get('kind')} node: only an Agent node binds a Skill", 400,
                             kind=n.get("kind"))
    native = d.get("schemaVersion") in NATIVE_SCHEMAS
    binding: dict[str, Any] = {
        "schemaVersion": BINDING_SCHEMA, "host": HOST_ID, "workflow": d["id"], "revision": d["revision"], "run": run,
        "nodePath": list(node_path), "graphSchema": d.get("schemaVersion"), "registry": d.get("registry"),
        "ancestry": ancestry, "path": nesting.lexical(ancestry, d, local),
        "registryDigest": None, "handler": n.get("handler"), "role": n.get("role"), "skillRef": n.get("skill"),
        "digest": None, "outcomes": [], "next": {oc: _target(r) for oc, r in (n.get("next") or {}).items()},
        "contract": {"inputs": {}, "outputs": {}}, "sourceAccess": "unavailable"}
    diags: list[dict[str, str]] = []
    reg = inline.release_for(engine(ctx).releases, d)
    h = reg.handlers.get(n.get("handler") or "") if reg is not None else None
    if reg is None or h is None or h.role is None:
        what = f"the registry release {d.get('registry')!r}" if reg is None else f"the Agent handler {n.get('handler')!r}"
        diags.append(_diag("error", "release_missing", f"{what} is not available on this host: the binding cannot be "
                                                       f"resolved, and nothing is substituted for it"))
        return binding, None, diags
    binding["registryDigest"] = reg.digest
    binding["outcomes"] = list(h.outcomes)
    if native != bool(getattr(reg, "native", False)):
        diags.append(_diag("error", "release_missing", f"{reg.release} is not a release for schema {d.get('schemaVersion')} graphs"))
        return binding, None, diags
    return (_native(reg, d, n, h, pins, binding, diags) if native else _legacy(reg, n, h, pins, binding, diags))


def _legacy(reg: Any, n: dict[str, Any], h: Any, pins: dict[str, Any] | None, binding: dict[str, Any],
            diags: list[dict[str, str]]) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, str]]]:
    ref = n.get("skill") or h.role.skill_ref  # an omitted binding is the release's default for the role
    binding |= {"role": h.role.id, "skillRef": ref,
                "contract": {"inputs": dict(n["inputs"]) if "inputs" in n else dict(h.inputs),
                             "outputs": dict(n["outputs"]) if "outputs" in n else dict(h.outputs),
                             "explicit": {"inputs": "inputs" in n, "outputs": "outputs" in n},
                             "optional": list(h.optional), "tools": list(h.role.tools), "resources": list(h.role.resources)}}
    if n.get("role") not in (None, h.role.id) or ref not in h.role.skills:
        diags.append(_diag("error", "binding_mismatch", f"{reg.release} binds {h.name} to the role {h.role.id} and "
                                                        f"{', '.join(h.role.skills)}; the node names {n.get('role')} / {ref}"))
        return binding, None, diags
    try:
        data = reg.skills.text(ref).encode("utf-8")
    except KeyError:
        diags.append(_diag("error", "source_unavailable", f"the bytes of {ref} are not on this host"))
        return binding, None, diags
    sha = hashlib.sha256(data).hexdigest()
    binding["digest"] = "sha256:" + reg.skills.sha(ref)
    pinned = ((pins or {}).get(h.name) or {})
    if pinned.get("skill") == ref and pinned.get("skill_sha256") not in (None, sha):
        diags.append(_diag("error", "pin_mismatch", f"the run pinned {ref} with another content hash than the one on "
                                                    f"this host: the historical bytes are unavailable"))
        binding["digest"] = "sha256:" + pinned["skill_sha256"]
        return binding, None, diags
    if binding["digest"] != "sha256:" + sha:  # (the store hashes what it returns; kept as an explicit check)
        diags.append(_diag("error", "digest_mismatch", f"the bytes of {ref} do not hash to the release's digest"))
        return binding, None, diags
    tree, blobs = build_tree(h.role.skill if ref == h.role.skill_ref else ref.rpartition("@")[0], [(ENTRY, data, False)])
    binding["sourceAccess"] = "readable"
    diags.append(_diag("info", "single_file", f"{reg.release} keeps {ref} as one instruction file; it is shown as "
                                              f"{ENTRY} of a one-file package"))
    return binding, {"tree": tree, "blobs": blobs}, diags


def _native(reg: Any, d: dict[str, Any], n: dict[str, Any], h: Any, pins: dict[str, Any] | None, binding: dict[str, Any],
            diags: list[dict[str, str]]) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, str]]]:
    recs = all_data(d)
    ref = h.role.skill

    def port(spec: Any, did: str | None) -> dict[str, Any]:
        return {"type": spec.type, "required": spec.required, "data": did,
                "dataType": (recs.get(did) or {}).get("type") if did else None}

    binding |= {"role": h.role.id, "skillRef": ref,
                "contract": {"inputs": {p: port(s, (n.get("in") or {}).get(p)) for p, s in h.inputs.items()},
                             "outputs": {p: port(s, (n.get("out") or {}).get(p)) for p, s in h.outputs.items()},
                             "outputSets": {k: list(v) for k, v in h.outcomes.items()},
                             "tools": list((h.config.get("inline") or {}).get("tools") or []) if inline.is_placed(n)
                             else list((reg.model or {}).get("externalTools") or []), "grants": list(h.role.grants),
                             "model": h.role.model}}
    if n.get("role") not in (None, h.role.id) or n.get("skill") not in (None, ref):
        diags.append(_diag("error", "binding_mismatch", f"{reg.release} binds {h.name} to the role {h.role.id} and the "
                                                        f"Skill {ref}; the node names {n.get('role')} / {n.get('skill')}"))
        return binding, None, diags
    try:
        pkg = reg.packages.get(ref)
    except npk.PackageError as exc:
        diags.append(_diag("error", "source_unavailable", str(exc)))
        return binding, None, diags
    binding["digest"] = pkg.digest
    pinned = (((pins or {}).get("_packages") or {}).get(ref) or {}).get("digest")
    if pinned and pinned != pkg.digest:
        binding["digest"] = pinned
        diags.append(_diag("error", "pin_mismatch", f"the run pinned the package {pinned}; this host now registers "
                                                    f"{pkg.digest}: the historical bytes are unavailable"))
        return binding, None, diags
    try:
        now = npk.identity(pkg.root)
        files = [(e["path"], (pkg.root / e["path"]).read_bytes(), e["executable"]) for e in now["entries"]]
    except (npk.PackageError, OSError) as exc:
        diags.append(_diag("error", "source_unavailable", f"the package of {ref} cannot be read: {exc}"))
        return binding, None, diags
    tree, blobs = build_tree(pkg.name, files)
    if now["digest"] != pkg.digest or tree_view(tree)["identity"]["digest"] != pkg.digest:
        diags.append(_diag("error", "digest_mismatch", f"the bytes of {ref} on this host are not the reviewed package "
                                                       f"{pkg.digest}: it is not opened"))
        return binding, None, diags
    binding["sourceAccess"] = "readable"
    return binding, {"tree": tree, "blobs": blobs}, diags


def open_bound(ctx: AppContext, host: str | None, workflow: str | None, revision: int | None, node_path: list[str],
               run: str | None = None, viewer: str | None = None) -> dict[str, Any]:
    """The binding and, when its source is readable, the verified read-only package (file list and identity)."""
    binding, pkg, diags = resolve_binding(ctx, host, workflow, revision, node_path, run, viewer)
    view = None
    if pkg is not None:
        view = {**tree_view(pkg["tree"]), "readOnly": True}
        if not any(e["path"] == ENTRY for e in view["entries"]):  # pragma: no cover - a registered package has one
            diags.append(_diag("error", "no_entry", f"the package has no {ENTRY}"))
    return {"binding": binding, "package": view, "diagnostics": diags}


def bound_file(ctx: AppContext, host: str | None, workflow: str | None, revision: int | None, node_path: list[str],
               file: str, run: str | None = None, viewer: str | None = None) -> dict[str, Any]:
    """One file of the verified bound package (resolved and verified again on every read)."""
    _, pkg, diags = resolve_binding(ctx, host, workflow, revision, node_path, run, viewer)
    if _denied(diags):
        raise _denied(diags)  # type: ignore[misc]
    if pkg is None:
        raise PackageProblem("source_unavailable", next((d["message"] for d in diags if d["severity"] == "error"),
                                                        "the source of the bound Skill is not readable"), 409)
    return file_view(pkg["tree"], file, pkg["blobs"].__getitem__)


def fork_bound(ctx: AppContext, store: Any, host: str | None, workflow: str | None, revision: int | None,
               node_path: list[str], digest: str | None, run: str | None = None, viewer: str | None = None) -> dict[str, Any]:
    """Create draft: a separate draft whose origin is the verified bound package. `digest` is the binding the author
    reviewed: when the host now resolves another one (or cannot verify the bytes), nothing is forked."""
    binding, pkg, diags = resolve_binding(ctx, host, workflow, revision, node_path, run, viewer)
    if _denied(diags):
        raise _denied(diags)  # type: ignore[misc]
    if not digest or digest != binding["digest"]:
        raise PackageProblem("digest_mismatch", f"the binding resolves to {binding['digest']}, not the {digest} that was "
                                                f"opened: open the bound Skill again", 409,
                             expected=digest, resolved=binding["digest"])
    if pkg is None:
        raise PackageProblem("source_unavailable", next((d["message"] for d in diags if d["severity"] == "error"),
                                                        "the source of the bound Skill is not readable"), 409)
    tree = pkg["tree"]
    files = [(p, pkg["blobs"][e["sha256"]], e["executable"]) for p, e in sorted(tree["entries"].items())]
    label = f"{binding['workflow']} r{binding['revision']} · {'/'.join(node_path)} · {binding['skillRef']}"
    return store.import_files(tree["root"], files, {
        "kind": "bound", "label": label, "host": HOST_ID, "workflow": binding["workflow"], "revision": binding["revision"],
        "nodePath": list(node_path), "registry": binding["registry"], "handler": binding["handler"], "role": binding["role"],
        "skillRef": binding["skillRef"], "digest": binding["digest"], "graphSchema": binding["graphSchema"]})
