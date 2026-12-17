"""The component library (modules/01-Library.md): find and inspect the components of this host, publish a Skill
revision from a checked package draft, and adopt it at explicitly selected call sites.

    component      what the library lists                                         where it comes from
    skill          every Skill reference with its revisions and package identity   registry releases, published revisions
    agent          an Agent handler of a release (role, Skill, model, typed ports)   registry releases
    workflow       a saved workflow (its revisions, its unpublished draft)           wf_definitions / wf_drafts
    type           a named data type of a native release                             registry releases
    example        a stored input / example version, a shipped fixture               wf_values, the fixture catalogues
    model, tool    the model profile and the tools a role is bound to                registry releases
    stencil        the built-in node kinds and the Task / End handlers               the graph grammar, registry releases

Reverse dependencies (the callers of a Skill or an Agent) are computed from the immutable definitions on every read;
nothing is cached. A caller the viewer may not see is absent: no name, no count, no graph fragment.

Publishing stores the exact checked snapshot of a draft as the next revision of the Skill it was forked from
(`<state dir>/skill-library/`) and registers one new immutable registry release: the release the draft's binding
named, with only that role's Skill replaced. A published release is never changed, and publishing changes no
workflow. Adoption is a separate, explicit step: a preview on the current head (the one JSON difference per selected
site, the release that permits it, every other site the release would also change), then a commit that verifies the
head, the reviewed preview and the package again and stores a new caller revision together with its receipt. A
commit repeated with the same request id returns that receipt; a preview made on an older head is stale.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import logging
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import iso, new_id
from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError, bad_request, conflict, not_found
from ..models import WfAdoption, WfDefinition, WfDraft, WfLayout, WfRun, WfValue
from .definition import WF_ID_RE
from .native import catalogue as ncat
from .native import inline
from .native import packages as npk
from .native.grammar import walk
from .native.registry import CAPABILITIES, MODEL_ADAPTERS, NativeRegistry, missing_capabilities, profile_settings

log = logging.getLogger(__name__)
router = APIRouter()  # its workflow routes are guarded by `scope` (below)
NATIVE_SCHEMAS = (3, 4)
HOST_MODEL = "host model adapter"  # a schema-2 role: its model is whatever the adapter of the run resolves
KINDS = ("skill", "agent", "workflow", "type", "example", "model", "tool", "stencil", "agentsmd")
# the simulated observer principals of this single-user host and what each may see
PRINCIPALS: dict[str, tuple[str, ...]] = {"author": ("public",), "reviewer": ("public", "reviewer")}
STENCILS = (
    ("task", "Task", "One registered deterministic handler with typed input and output ports."),
    ("agent", "Agent", "One registered Agent leaf: a role, one Skill and a model binding."),
    ("decision", "Decision", "Compares two typed values and writes one Boolean."),
    ("branch", "Branch", "Routes on a Boolean or a Case value; exactly one case runs."),
    ("merge", "Merge", "Joins the exclusive cases of one Branch into one value."),
    ("fork", "Fork", "Opens arms that all run; closed by its Join."),
    ("join", "Join", "Continues once after every arm of its Fork arrived."),
    ("loop", "Loop", "A bounded body with carried slots, a repeat route and exit routes."),
    ("end", "End", "Publishes the result fields and the run status."),
    ("data", "Data", "A typed value: a run input, a literal or one output port."),
)


_EMPTY: dict[str, Any] = {"skills": {}, "models": {}, "releases": {}, "archived": {}, "hidden": {}, "origins": {},
                          "publications": {}, "revoked": {}, "agentsMd": {}}
# the privileges host policy revokes per workflow and principal, each on its own (modules/03-Skills.md §4.3): reading
# the source of the Skills its Agent leaves bind, running it (directly, or as a child), reading its runs' raw traces
PRIVILEGES = ("source", "execution", "audit")
MODEL_NAME = r"^[a-z][a-z0-9_.-]{0,62}$"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def split_ref(ref: str) -> tuple[str, int]:
    name, _, rev = ref.rpartition("@")
    if not name or not rev.isdigit():
        raise bad_request(f"{ref!r} is not a reference to a revision (name@revision)", "BAD_REFERENCE")
    return name, int(rev)


# --------------------------------------------------------------------------- the store of published revisions
class SkillLibrary:
    """Published Skill revisions and the registry releases that permit them, under `<state dir>/skill-library/`:
    `index.json` and `packages/<skill>/<revision>/<root>/…` (written once, verified against the recorded identity)."""

    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.RLock()
        self._read: tuple[Any, dict[str, Any]] | None = None

    # ----- the index
    def index(self) -> dict[str, Any]:
        f = self.root / "index.json"
        try:
            st = f.stat()
        except FileNotFoundError:
            return copy.deepcopy(_EMPTY)
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        with self._lock:
            if self._read is None or self._read[0] != stamp:
                self._read = (stamp, json.loads(f.read_text("utf-8")))
            return {**copy.deepcopy(_EMPTY), **copy.deepcopy(self._read[1])}

    def _write(self, idx: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.root / "index.json.tmp"
        tmp.write_text(json.dumps(idx, indent=1, sort_keys=True), "utf-8")
        os.replace(tmp, self.root / "index.json")

    def package_dir(self, name: str, rev: int, root: str) -> Path:
        return self.root / "packages" / name / str(rev) / root

    # ----- releases
    @staticmethod
    def derive(base: NativeRegistry, release: str, handler: str, *, skill: str | None = None,
               pkg: npk.Package | None = None, model: str | None = None,
               profile: dict[str, Any] | None = None) -> NativeRegistry:
        """`base` with the Skill or the model profile of one role replaced: a new immutable release (everything else
        is the same object or an equal copy; the manifest differs in that role's Skill reference and package
        identity, or in its model reference and the recorded profile, only)."""
        reg = NativeRegistry(release, copy.deepcopy(base.types), mode=base.mode, model=copy.deepcopy(base.model),
                             principals=dict(base.principals), family=base.family)
        reg.base = base.base or base.release
        reg.metadata = {"derivedFrom": base.release, "baseDigest": base.digest, "handler": handler,
                        **({"skill": skill} if skill else {"model": model})}
        reg.artifacts = base.artifacts
        reg.packages.packages.update(base.packages.packages)
        if skill:
            assert pkg is not None
            reg.packages.packages[skill] = pkg
        else:
            assert model and profile
            reg.model.setdefault("profiles", {})[model] = {"adapter": profile["adapter"],
                                                           "settings": copy.deepcopy(profile["settings"])}
        for h in base.handlers.values():
            if h.name == handler:
                assert h.role is not None
                role = dataclasses.replace(h.role, skill=skill) if skill else dataclasses.replace(h.role, model=model)
                h = dataclasses.replace(h, role=role, config=copy.deepcopy(h.config))
            reg.handlers[h.name] = h
        return reg

    def _package(self, name: str, rev: str, e: dict[str, Any]) -> npk.Package:
        return npk.Package(e["ref"], self.package_dir(name, int(rev), e["identity"]["root"]), e["identity"])

    def install(self, eng: Any) -> None:
        """Register every release this library minted with the engine (at start; bases before what derives from them)."""
        idx = self.index()
        pending = dict(idx["releases"])
        while pending:
            ready = [k for k, r in pending.items() if r["base"] in eng.releases]
            if not ready:
                log.warning("library releases without their base release: %s", ", ".join(sorted(pending)))
                return
            for k in sorted(ready, key=lambda k: pending[k]["createdAt"]):
                r = pending.pop(k)
                base = eng.releases[r["base"]]
                if r.get("type"):  # a saved type revision (save_type)
                    eng.releases[k] = self.derive_type(base, k, r["type"], r["record"])
                    continue
                known = r["handler"] in getattr(base, "handlers", {}) and getattr(base, "native", False)
                if r.get("model"):
                    profile = self.profile(eng, r["model"], idx)
                    if profile is None or not known:
                        log.warning("library release %s names a model profile or handler this host no longer has", k)
                        continue
                    eng.releases[k] = self.derive(base, k, r["handler"], model=r["model"], profile=profile)
                    continue
                name, rev = r["skill"].rpartition("@")[::2]
                e = (idx["skills"].get(name) or {}).get(rev)
                if e is None or not known:
                    log.warning("library release %s names a Skill or handler this host no longer has", k)
                    continue
                eng.releases[k] = self.derive(base, k, r["handler"], skill=r["skill"], pkg=self._package(name, rev, e))

    def approve(self, eng: Any, ref: str, base: str, handler: str) -> dict[str, Any]:
        """The release that is `base` with `handler`'s role bound to `ref` (minted once; found again afterwards)."""
        with self._lock:
            idx = self.index()
            for k, r in idx["releases"].items():
                if (r["base"], r.get("handler"), r.get("skill"), r.get("model")) == (base, handler, ref, None) and k in eng.releases:
                    return {"release": k, "digest": eng.releases[k].digest, "base": base, "created": False}
            name, rev = ref.rpartition("@")[::2]
            e = (idx["skills"].get(name) or {}).get(rev)
            reg = eng.releases.get(base)
            h = reg.handlers.get(handler) if reg is not None and getattr(reg, "native", False) else None
            if e is None or h is None or h.role is None:
                raise bad_request(f"{ref} cannot be approved for {base} / {handler}: this host has no such published "
                                  f"revision, native release or Agent handler", "NO_TARGET")
            if h.role.skill.rpartition("@")[0] != name:
                raise bad_request(f"{base} binds {h.role.id} to the Skill {h.role.skill.rpartition('@')[0]}; {ref} is "
                                  f"another Skill and needs its own reviewed release", "NO_TARGET")
            release = self._next_release(eng, idx, reg.family)
            new = self.derive(reg, release, handler, skill=ref, pkg=self._package(name, rev, e))
            idx["releases"][release] = {"base": base, "handler": handler, "role": h.role.id, "skill": ref,
                                        "createdAt": _now(), "digest": new.digest}
            self._write(idx)
            eng.releases[release] = new
            return {"release": release, "digest": new.digest, "base": base, "created": True}

    # ----- type revisions (modules/04-Data.md: a new type revision on explicit save and adoption)
    @staticmethod
    def derive_type(base: NativeRegistry, release: str, type_name: str, record: dict[str, Any]) -> NativeRegistry:
        """`base` with the record type `type_name` replaced by its next revision: a new immutable release (handlers,
        packages and model are those of `base`)."""
        types = copy.deepcopy(base.types)
        types[type_name] = copy.deepcopy(record)
        reg = NativeRegistry(release, types, mode=base.mode, model=copy.deepcopy(base.model),
                             principals=dict(base.principals), family=base.family)
        reg.base = base.base or base.release
        reg.metadata = {"derivedFrom": base.release, "baseDigest": base.digest, "type": type_name,
                        "typeRevision": record.get("revision")}
        reg.artifacts = base.artifacts
        reg.packages.packages.update(base.packages.packages)
        reg.handlers.update(base.handlers)
        reg.events = base.events
        return reg

    def save_type(self, eng: Any, base: str, type_name: str, record: dict[str, Any]) -> dict[str, Any]:
        """Save `record` as the next revision of `type_name` in a release derived from `base` (minted once; the same
        record on the same base is found again). Nothing is adopted: callers stay on the release they pin."""
        with self._lock:
            idx = self.index()
            for k, r in idx["releases"].items():
                if (r["base"], r.get("type"), r.get("record")) == (base, type_name, record) and k in eng.releases:
                    return {"release": k, "digest": eng.releases[k].digest, "base": base, "created": False}
            reg = eng.releases.get(base)
            if reg is None or not getattr(reg, "native", False):
                raise bad_request(f"{base} is not a native release of this host", "NO_TARGET")
            release = self._next_release(eng, idx, reg.family)
            new = self.derive_type(reg, release, type_name, record)
            idx["releases"][release] = {"base": base, "type": type_name, "record": copy.deepcopy(record),
                                        "createdAt": _now(), "digest": new.digest}
            self._write(idx)
            eng.releases[release] = new
            return {"release": release, "digest": new.digest, "base": base, "created": True}

    @staticmethod
    def _next_release(eng: Any, idx: dict[str, Any], family: str) -> str:
        taken = [int(k.rpartition("@")[2]) for k in (*eng.releases, *idx["releases"])
                 if k.rpartition("@")[0] == family and k.rpartition("@")[2].isdigit()]
        return f"{family}@{max(taken, default=0) + 1}"

    # ----- model profiles (modules/02-Adapters.md)
    def profile(self, eng: Any, ref: str, idx: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """A model profile revision: one made on this host, else the shipped profile a release binds a role to."""
        name, rev = ref.rpartition("@")[::2]
        e = ((idx or self.index())["models"].get(name) or {}).get(rev)
        if e is not None:
            return {"ref": ref, "adapter": e["adapter"], "settings": copy.deepcopy(e["settings"]), "source": "created",
                    "createdAt": e["createdAt"]}
        for rel in eng.releases.values():
            if getattr(rel, "native", False) and not (rel.model.get("profiles") or {}).get(ref) and any(
                    h.role is not None and h.role.model == ref for h in rel.handlers.values()):
                return {**rel.model_profile(ref), "source": "release", "createdAt": None}
        return None

    def add_agents_md(self, name: str, text: str, description: str = "", origin: dict[str, Any] | None = None,
                      create: bool = False, base: int | None = None) -> dict[str, Any]:
        """The next revision of the AGENTS.md file `name` (Markdown, immutable once added): a Workflows Agent copies
        its text, with its `name@revision`, into the definition that gives it (inline.py). `create`: revision 1 of a
        new file (a name taken is refused, never revised by accident); `base`: the revision the author revised (a
        newer one is refused). The same text and description as the latest revision is that revision (`created`
        false)."""
        from .native import inline

        probs = inline.file_problems([{"text": text}], "text")
        if probs:
            raise ApiError(400, "BAD_AGENTS_MD", probs[0]["message"], {"problems": probs})
        with self._lock:
            idx = self.index()
            had = idx["agentsMd"].get(name) or {}
            last = max(map(int, had), default=0)
            if create and had:
                raise conflict("NAME_TAKEN", f"an AGENTS.md file named {name} exists (revision {last}): choose "
                               f"another name, or add a revision of it", revision=last)
            if base is not None and base != last:
                raise conflict("STALE_REVISION", f"{name} is at revision {last} now, not {base}: reload it before "
                               f"revising it", revision=last)
            if had and had[str(last)]["text"] == text and had[str(last)].get("description", "") == description:
                return dict(copy.deepcopy(had[str(last)]), created=False)
            revs = idx["agentsMd"].setdefault(name, {})
            rev = last + 1
            entry = {"ref": f"{name}@{rev}", "name": name, "revision": rev, "text": text,
                     "sha256": hashlib.sha256(text.encode()).hexdigest(), "description": description,
                     "createdAt": _now(), **({"origin": origin} if origin else {})}
            revs[str(rev)] = entry
            self._write(idx)
        return dict(copy.deepcopy(entry), created=True)

    def agents_md(self) -> dict[str, list[dict[str, Any]]]:
        """Every AGENTS.md file of the library, by name, its revisions in order."""
        return {n: sorted(r.values(), key=lambda e: e["revision"]) for n, r in sorted(self.index()["agentsMd"].items())}

    def add_model(self, eng: Any, name: str, adapter: str, settings: dict[str, Any]) -> dict[str, Any]:
        """The next revision of the model profile `name`: one registered adapter with every option pinned. Its
        settings are checked against the adapter's contract field by field; it binds nothing until it is approved
        for a role and adopted at a caller."""
        full, problems = profile_settings(adapter, settings)
        if problems:
            raise ApiError(400, "BAD_PROFILE", "; ".join(f"{p['path']}: {p['message']}" for p in problems[:3]),
                           {"problems": problems})
        with self._lock:
            idx = self.index()
            revs = idx["models"].setdefault(name, {})
            shipped = {h.role.model for rel in eng.releases.values() if getattr(rel, "native", False)
                       for h in rel.handlers.values() if h.role is not None and h.role.model.rpartition("@")[0] == name
                       and h.role.model.rpartition("@")[2].isdigit()}
            for ref in sorted({*shipped, *(e["ref"] for e in revs.values())}):
                p = self.profile(eng, ref, idx)
                if p is not None and (p["adapter"], p["settings"]) == (adapter, full):
                    return {**p, "revision": int(ref.rpartition("@")[2]), "created": False,
                            "message": f"these settings are already {ref}"}
            rev = max([int(r.rpartition("@")[2]) for r in shipped] + [int(r) for r in revs], default=0) + 1
            revs[str(rev)] = {"ref": f"{name}@{rev}", "adapter": adapter, "settings": full, "createdAt": _now()}
            self._write(idx)
            return {"ref": f"{name}@{rev}", "revision": rev, "adapter": adapter, "settings": full, "source": "created",
                    "createdAt": revs[str(rev)]["createdAt"], "created": True}

    def approve_model(self, eng: Any, ref: str, base: str, handler: str) -> dict[str, Any]:
        """The release that is `base` with `handler`'s role bound to the model profile `ref` (minted once). A profile
        that lacks what the leaf requires is refused: no release ever binds it to that role."""
        with self._lock:
            idx = self.index()
            profile = self.profile(eng, ref, idx)
            reg = eng.releases.get(base)
            h = reg.handlers.get(handler) if reg is not None and getattr(reg, "native", False) else None
            if profile is None:
                raise not_found(f"no model profile {ref!r}", "NO_MODEL")
            if h is None or h.role is None:
                raise bad_request(f"{ref} cannot be approved for {base} / {handler}: this host has no such native "
                                  f"release or Agent handler", "NO_TARGET")
            miss = missing_capabilities(reg.model_requirements(handler), profile["settings"])
            if miss:
                raise conflict("INCOMPATIBLE_MODEL", f"{ref} lacks {', '.join(miss)}, which {handler} requires: no "
                                                     f"release binds it to {h.role.id}",
                               problems=[_diag("missing_capability", f"{ref} does not provide {m}", "registry") for m in miss])
            if h.role.model == ref:
                return {"release": base, "digest": reg.digest, "base": base, "created": False}
            for k, r in idx["releases"].items():
                if (r["base"], r.get("handler"), r.get("model")) == (base, handler, ref) and k in eng.releases:
                    return {"release": k, "digest": eng.releases[k].digest, "base": base, "created": False}
            release = self._next_release(eng, idx, reg.family)
            new = self.derive(reg, release, handler, model=ref, profile=profile)
            idx["releases"][release] = {"base": base, "handler": handler, "role": h.role.id, "skill": h.role.skill,
                                        "model": ref, "createdAt": _now(), "digest": new.digest}
            self._write(idx)
            eng.releases[release] = new
            return {"release": release, "digest": new.digest, "base": base, "created": True}

    # ----- publishing
    def publish(self, eng: Any, origin: dict[str, Any], root: str, files: list[tuple[str, bytes, bool]], digest: str,
                draft: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        """Store the checked snapshot as the next revision of the Skill its draft was forked from and mint the release
        that binds the origin's role to it. Nothing that exists is rewritten; no workflow changes.

        With a request id the publication is recorded before its bytes are written: the same id again returns the
        actual receipt (also after a crash between the write and the reply, which it reconciles from the stored
        bytes), and the same id with other content is refused."""
        target = {k: origin.get(k) for k in ("workflow", "revision", "nodePath", "registry", "handler", "skillRef")}
        payload = _sha({"digest": digest, "target": target})
        if request_id is None:
            return self._publish(eng, origin, root, files, digest, draft, None, payload)
        with self._lock:  # one request at a time: a concurrent identical request waits for the first one's receipt
            prior = self.index()["publications"].get(request_id)
            if prior is not None:
                if prior["payload"] != payload:
                    raise conflict("REQUEST_CONFLICT", f"the request id {request_id} was used to publish other content; "
                                                       f"nothing was published")
                if prior.get("receipt"):
                    return {**prior["receipt"], "replayed": True}
            out = self._publish(eng, origin, root, files, digest, draft, request_id, payload)
            idx = self.index()
            receipt = {**out, "id": new_id(), "requestId": request_id, "workflow": origin.get("workflow"), "receivedAt": _now()}
            idx["publications"][request_id] = {"payload": payload, "workflow": origin.get("workflow"),
                                               "revision": out["revision"], "receipt": receipt}
            self._write(idx)
            return {**receipt, "replayed": False}

    def publication(self, request_id: str) -> dict[str, Any] | None:
        return self.index()["publications"].get(request_id)

    def _publish(self, eng: Any, origin: dict[str, Any], root: str, files: list[tuple[str, bytes, bool]], digest: str,
                 draft: dict[str, Any], request_id: str | None, payload: str) -> dict[str, Any]:
        if origin.get("kind") != "bound" or origin.get("graphSchema") not in NATIVE_SCHEMAS:
            raise conflict("NO_TARGET", "Only a draft forked from the bound Skill of a native (schema 3 / 4) Agent node "
                                        "can be published here: its binding names the Skill, the role and the release "
                                        "the new revision is reviewed for. Export this package instead.")
        reg = eng.releases.get(origin.get("registry") or "")
        h = reg.handlers.get(origin.get("handler") or "") if reg is not None else None
        if h is None or h.role is None or h.role.skill != origin.get("skillRef"):
            raise conflict("NO_TARGET", f"{origin.get('registry')} no longer binds {origin.get('handler')} to "
                                        f"{origin.get('skillRef')}: nothing was published")
        name = h.role.skill.rpartition("@")[0]
        with self._lock:
            idx = self.index()
            revs = idx["skills"].setdefault(name, {})
            known = {r: p.digest for rel in eng.releases.values() if getattr(rel, "native", False)
                     for r, p in rel.packages.packages.items() if r.rpartition("@")[0] == name}
            same = next((r for r, d in known.items() if d == digest), None)
            pending = idx["publications"].get(request_id or "")
            if same is not None and pending is not None and pending.get("revision") == int(same.rpartition("@")[2]):
                # this request's own revision, recorded before an interruption: its receipt says it was created here
                return {"skill": same, "revision": pending["revision"], "digest": digest, "created": True,
                        "release": self.approve(eng, same, reg.release, h.name), "origin": revs[str(pending["revision"])]["origin"]}
            if same is not None:
                e = revs.get(same.rpartition("@")[2])
                rel = self.approve(eng, same, reg.release, h.name) if e is not None and same != h.role.skill else None
                return {"skill": same, "revision": int(same.rpartition("@")[2]), "digest": digest, "created": False,
                        "release": rel, "message": f"these bytes are already {same}"}
            if pending is not None and pending.get("revision") is not None and str(pending["revision"]) not in revs:
                rev = int(pending["revision"])  # an uncertain earlier attempt of this request: reconcile it
            else:
                rev = max([int(r.rpartition("@")[2]) for r in known] + [int(r) for r in revs], default=0) + 1
            ref = f"{name}@{rev}"
            dest = self.package_dir(name, rev, root)
            if request_id is not None:  # write-ahead: the intent is on disk before any byte of the revision
                idx["publications"][request_id] = {"payload": payload, "workflow": origin.get("workflow"),
                                                   "revision": rev, "receipt": None}
                self._write(idx)
            if dest.parent.exists():  # bytes no index entry names: an interrupted publication of this revision
                if dest.is_dir() and npk.identity(dest)["digest"] == digest:
                    return self._record(eng, idx, revs, name, rev, ref, npk.identity(dest), draft, origin, reg, h)
                shutil.rmtree(dest.parent)
            tmp = dest.parent.parent / f".{rev}.tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                for path, data, executable in files:
                    f = tmp / root / path
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(data)
                    os.chmod(f, 0o755 if executable else 0o644)
                ident = npk.identity(tmp / root)
                if ident["digest"] != digest:
                    raise conflict("PUBLISH_LOSSY", "This host's storage cannot keep the bytes or executable flags of the "
                                                    "checked snapshot; nothing was published.")
                os.rename(tmp, dest.parent)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            return self._record(eng, idx, revs, name, rev, ref, ident, draft, origin, reg, h)

    def _record(self, eng: Any, idx: dict[str, Any], revs: dict[str, Any], name: str, rev: int, ref: str,
                ident: dict[str, Any], draft: dict[str, Any], origin: dict[str, Any], reg: Any, h: Any) -> dict[str, Any]:
        revs[str(rev)] = {"ref": ref, "identity": ident, "publishedAt": _now(), "draft": draft,
                          "origin": {k: origin.get(k) for k in ("workflow", "revision", "nodePath", "registry", "handler",
                                                                "role", "skillRef", "digest")}}
        self._write(idx)
        rel = self.approve(eng, ref, reg.release, h.name)
        return {"skill": ref, "revision": rev, "digest": ident["digest"], "created": True, "release": rel,
                "origin": revs[str(rev)]["origin"]}

    # ----- archive and visibility
    def set_archived(self, ref: str, archived: bool) -> None:
        with self._lock:
            idx = self.index()
            if archived:
                idx["archived"].setdefault(ref, _now())
            else:
                idx["archived"].pop(ref, None)
            self._write(idx)

    def set_visibility(self, wf_id: str, visibility: str) -> None:
        with self._lock:
            idx = self.index()
            if visibility == "public":
                if wf_id not in idx["hidden"]:
                    return
                idx["hidden"].pop(wf_id)
            else:
                idx["hidden"][wf_id] = visibility
            self._write(idx)


    def set_origin(self, wf_id: str, origin: dict[str, Any] | None) -> None:
        """Record what a forked workflow was copied from (or forget it, when the workflow is gone)."""
        with self._lock:
            idx = self.index()
            if origin is None and wf_id not in idx["origins"]:
                return
            if origin is None:
                idx["origins"].pop(wf_id)
            else:
                idx["origins"][wf_id] = origin
            self._write(idx)

    def set_grant(self, wf_id: str, principal: str, privilege: str, granted: bool) -> dict[str, list[str]]:
        """Revoke (or grant again) one privilege of one principal on one workflow; the others are unchanged."""
        with self._lock:
            idx = self.index()
            cur = idx["revoked"].setdefault(wf_id, {})
            who = set(cur.get(privilege) or [])
            who = who - {principal} if granted else who | {principal}
            if who:
                cur[privilege] = sorted(who)
            else:
                cur.pop(privilege, None)
            if not cur:
                idx["revoked"].pop(wf_id)
            self._write(idx)
            return copy.deepcopy(idx["revoked"].get(wf_id) or {})

    def forget(self, wf_id: str) -> None:
        """A deleted workflow: a later one of the same id is neither restricted nor revoked nor a fork."""
        self.set_visibility(wf_id, "public")
        self.set_origin(wf_id, None)
        with self._lock:
            idx = self.index()
            if idx["revoked"].pop(wf_id, None) is not None:
                self._write(idx)


def store(ctx: AppContext) -> SkillLibrary:
    lib = ctx.extra.get("skill_library")
    if lib is None:
        lib = ctx.extra["skill_library"] = SkillLibrary(ctx.settings.state_dir / "skill-library")
    return lib


def viewer_of(as_: str | None) -> str:
    v = as_ or "author"
    if v not in PRINCIPALS:
        raise bad_request(f"unknown observer principal {v!r} (simulated principals: {', '.join(PRINCIPALS)})", "BAD_VIEWER")
    return v


def visible(ctx: AppContext, wf_id: str | None, viewer: str | None) -> bool:
    """Whether `viewer` may see the workflow at all (its name, its graph, its runs, that it calls anything)."""
    need = store(ctx).index()["hidden"].get(wf_id or "")
    return need is None or need in PRINCIPALS.get(viewer or "author", ())


def allowed(ctx: AppContext, wf_id: str | None, viewer: str | None, privilege: str) -> bool:
    """Whether `viewer` may see the workflow and holds `privilege` (source, execution, audit) on it now."""
    if not visible(ctx, wf_id, viewer):
        return False
    idx = store(ctx).index()
    seen: set[str] = set()
    w = wf_id or ""
    while w and w not in seen:  # the source of a fork's Skills is its original's: a revocation there holds for the copy
        seen.add(w)
        if (viewer or "author") in ((idx["revoked"].get(w) or {}).get(privilege) or []):
            return False
        w = str((idx["origins"].get(w) or {}).get("workflow") or "") if privilege == "source" else ""
    return True


DENIED = {"source": ("SOURCE_DENIED", "reading the source of its Skills"),
          "execution": ("EXECUTION_DENIED", "running it"), "audit": ("AUDIT_DENIED", "reading the raw traces of its runs")}


def require(ctx: AppContext, viewer: str | None, wf_id: str, privilege: str) -> None:
    """Refuse (403) an operation whose privilege host policy revoked; nothing of what it protects is in the message."""
    if not allowed(ctx, wf_id, viewer, privilege):
        code, what = DENIED[privilege]
        raise ApiError(403, code, f"host policy does not permit {viewer or 'author'} {what} for {wf_id}",
                       {"privilege": privilege})


def guard(ctx: AppContext, viewer: str | None, workflow: str | None = None, runs: tuple[str | None, ...] = ()) -> None:
    """Refuse, exactly as for something that does not exist, a workflow or a run the viewer may not see."""
    if not store(ctx).index()["hidden"]:
        return
    if workflow and not visible(ctx, workflow, viewer):
        raise not_found(f"no workflow {workflow!r}", "NO_WORKFLOW")
    for rid in runs:
        if not rid:
            continue
        with ctx.db.read() as s:
            wf = s.scalar(select(WfRun.wf_id).where(WfRun.id == rid))
        if wf and not visible(ctx, wf, viewer):
            raise not_found(f"no run {rid!r}", "NO_RUN")


def scope(request: Request) -> None:
    """Route dependency: the workflow or the runs a request names in its path must be visible to its `?as=` principal."""
    p = request.path_params
    guard(request.app.state.ctx, request.query_params.get("as"), p.get("wf_id"), (p.get("rid"), p.get("a"), p.get("b")))


# --------------------------------------------------------------------------- call sites
def sites(d: dict[str, Any]) -> Iterator[tuple[list[str], dict[str, Any]]]:
    """Every Agent node of a definition as (full node path, node)."""
    if d.get("schemaVersion") in NATIVE_SCHEMAS:
        for path, n, _ in walk(d):
            if n.get("kind") == "agent":
                yield path.split("/"), n
        return
    for k, n in (d.get("nodes") or {}).items():
        if not isinstance(n, dict):
            continue
        if n.get("kind") == "agent":
            yield [k], n
        for c, m in (n.get("nodes") or {}).items() if isinstance(n.get("nodes"), dict) else ():
            if isinstance(m, dict) and m.get("kind") == "agent":
                yield [k, c], m


def site_binding(reg: Any, n: dict[str, Any]) -> dict[str, Any] | None:
    """What the node resolves to under `reg`: handler, role, Skill reference and the identity of its bytes."""
    h = reg.handlers.get(n.get("handler") or "") if reg is not None else None
    if h is None or h.role is None:
        return None
    if getattr(reg, "native", False):
        ref, model = h.role.skill, h.role.model
        try:
            digest = reg.packages.get(ref).digest
        except npk.PackageError:
            digest = None
    else:
        ref, model = n.get("skill") or h.role.skill_ref, HOST_MODEL
        digest = "sha256:" + reg.skills.sha(ref) if ref in h.role.skills else None
    return {"handler": h.name, "role": h.role.id, "skill": ref, "digest": digest, "model": model}


def _definitions(ctx: AppContext, viewer: str) -> list[tuple[dict[str, Any], bool]]:
    """Every saved revision the viewer may see as (definition, is the head)."""
    with ctx.db.read() as s:
        rows = s.scalars(select(WfDefinition).order_by(WfDefinition.wf_id, WfDefinition.revision)).all()
        heads: dict[str, int] = {}
        for r in rows:
            heads[r.wf_id] = max(heads.get(r.wf_id, 0), r.revision)
        return [(json.loads(r.definition_json), r.revision == heads[r.wf_id]) for r in rows if visible(ctx, r.wf_id, viewer)]


def agents_md_users(ctx: AppContext, viewer: str) -> dict[str, list[dict[str, Any]]]:
    """The workflow revisions the viewer may see that give a library AGENTS.md revision, by its ref: where (the
    shared files, or an Agent) and whether it is the head."""
    out: dict[str, list[dict[str, Any]]] = {}
    for d, head in _definitions(ctx, viewer):
        at = [("shared", f) for f in inline.shared_of(d)]
        for aid, spec in inline.agents_of(d).items():
            am = spec.get("agentsMd") if isinstance(spec, dict) else None
            if isinstance(am, dict) and isinstance(am.get("files"), list):
                at += [(f"agent {aid}", f) for f in am["files"]]
        for where, f in at:
            if isinstance(f, dict) and isinstance(f.get("ref"), str):
                out.setdefault(f["ref"], []).append({"workflow": d["id"], "revision": d["revision"], "head": head,
                                                     "where": where})
    return out


def callers(ctx: AppContext, eng: Any, viewer: str) -> list[dict[str, Any]]:
    out = []
    for d, head in _definitions(ctx, viewer):
        reg = inline.release_for(eng.releases, d)
        for path, n in sites(d):
            b = site_binding(reg, n)
            if b is not None:
                out.append({"workflow": d["id"], "revision": d["revision"], "head": head, "nodePath": path,
                            "registry": d.get("registry"), **b})
    return out


# --------------------------------------------------------------------------- find
def _skills(ctx: AppContext, eng: Any, viewer: str) -> dict[str, dict[str, Any]]:
    idx = store(ctx).index()
    calls = callers(ctx, eng, viewer)
    out: dict[str, dict[str, Any]] = {}
    for rel in eng.releases.values():
        for h in rel.handlers.values():
            role = getattr(h, "role", None)
            if role is None:
                continue
            native = bool(getattr(rel, "native", False))
            for ref in ([role.skill] if native else role.skills):
                name, rev = ref.rpartition("@")[::2]
                e = out.setdefault(name, {}).setdefault(ref, {"ref": ref, "revision": int(rev), "digest": None,
                                                              "package": None, "permits": [], "native": native})
                if native:
                    pkg = rel.packages.get(ref)
                    e |= {"digest": pkg.digest, "package": pkg.name,
                          "files": [{k: f[k] for k in ("path", "bytes", "sha256", "executable")} for f in pkg.identity["entries"]],
                          "available": pkg.root.is_dir()}
                else:
                    e |= {"digest": "sha256:" + rel.skills.sha(ref), "package": None, "available": True}
                e["permits"].append({"release": rel.release, "handler": h.name, "role": role.id})
    for name, revs in out.items():
        for ref, e in revs.items():
            pub = (idx["skills"].get(name) or {}).get(str(e["revision"]))
            mine = [c for c in calls if c["skill"] == ref]
            e |= {"source": "published" if pub else "release", "publishedAt": pub["publishedAt"] if pub else None,
                  "origin": pub["origin"] if pub else None, "archived": ref in idx["archived"],
                  "callers": [c for c in mine if c["head"]], "historical": [c for c in mine if not c["head"]]}
            e["status"] = ("archived" if e["archived"] else "revision" if e["callers"] else
                           "historical" if e["historical"] else "unused")
    return out


def components(ctx: AppContext, eng: Any, viewer: str) -> list[dict[str, Any]]:
    """Every component of the library as the viewer may see it."""
    out: list[dict[str, Any]] = []
    for name, revs in sorted(_skills(ctx, eng, viewer).items()):
        last = max(revs.values(), key=lambda e: e["revision"])
        out.append({"kind": "skill", "id": name, "title": name, "description": f"{len(revs)} revision(s)",
                    "revisions": [e["ref"] for e in sorted(revs.values(), key=lambda e: e["revision"])],
                    "status": "archived" if all(e["archived"] for e in revs.values()) else
                    "revision" if any(e["callers"] for e in revs.values()) else last["status"],
                    "callers": sum(len(e["callers"]) for e in revs.values()), "types": []})
    tools: dict[str, list[str]] = {}
    host_roles: list[str] = []
    for rel in eng.releases.values():
        native = bool(getattr(rel, "native", False))
        for h in rel.handlers.values():
            role = getattr(h, "role", None)
            ins = {p: v.type for p, v in h.inputs.items()} if native else {}
            outs = {p: v.type for p, v in h.outputs.items()} if native else {}
            if role is not None:
                model = role.model if native else HOST_MODEL
                if not native:
                    host_roles.append(f"{rel.release}/{role.id}")
                for t in (() if native else role.tools):
                    tools.setdefault(t, []).append(f"{rel.release}/{role.id}")
                out.append({"kind": "agent", "id": f"{rel.release}/{h.name}", "title": getattr(h, "title", h.name),
                            "description": getattr(h, "doc", "") or role.title, "release": rel.release, "handler": h.name,
                            "role": role.id, "skill": role.skill if native else role.skill_ref, "model": model,
                            "inputs": ins, "outputs": outs, "outcomes": list(h.outcomes),
                            "tools": [] if native else list(role.tools), "grants": list(getattr(role, "grants", ())),
                            "status": "revision", "types": sorted({*ins.values(), *outs.values()})})
            elif native:
                out.append({"kind": "stencil", "id": f"{rel.release}/{h.name}", "title": h.title, "description": h.doc,
                            "release": rel.release, "handler": h.name, "node": h.kind, "inputs": ins, "outputs": outs,
                            "outcomes": list(h.outcomes), "status": "revision",
                            "types": sorted({*ins.values(), *outs.values()})})
        if native:
            for t, spec in rel.types.items():
                out.append({"kind": "type", "id": f"{rel.release}/{t}", "title": t, "release": rel.release,
                            "description": spec.get("kind", ""), "status": "revision", "types": [t]})
    for t, roles in sorted(tools.items()):
        out.append({"kind": "tool", "id": t, "title": t, "description": f"permitted to {len(roles)} role binding(s)",
                    "roles": sorted(roles), "status": "revision", "types": []})
    for name, revs in sorted(_models(ctx, eng, viewer).items()):
        last = max(revs.values(), key=lambda e: e["revision"])
        scripted = bool(MODEL_ADAPTERS.get(last["adapter"], {}).get("scripted"))
        out.append({"kind": "model", "id": name, "title": name, "scripted": scripted, "adapter": last["adapter"],
                    "description": "a scripted profile: it works offline, only the model reply is scripted" if scripted
                    else f"a live profile ({MODEL_ADAPTERS.get(last['adapter'], {}).get('title', last['adapter'])}): "
                         f"a fixture run still answers from its script",
                    "revisions": [e["ref"] for e in sorted(revs.values(), key=lambda e: e["revision"])],
                    "roles": sorted({f"{p['release']}/{p['role']}" for e in revs.values() for p in e["permits"]}),
                    "status": "revision" if any(e["permits"] for e in revs.values()) else "unused", "types": []})
    users = agents_md_users(ctx, viewer)
    for name, revs in store(ctx).agents_md().items():
        last = revs[-1]
        used = [u for r in revs for u in users.get(r["ref"], [])]
        out.append({"kind": "agentsmd", "id": name, "title": name, "description": last.get("description") or
                    f"{len(last['text'].encode())} bytes of Markdown", "revisions": [r["ref"] for r in revs],
                    "callers": len({u["workflow"] for u in used if u["head"]}),
                    "status": "revision" if any(u["head"] for u in used) else "historical" if used else "unused",
                    "types": []})
    if host_roles:
        out.append({"kind": "model", "id": HOST_MODEL, "title": HOST_MODEL, "scripted": False,
                    "description": "resolved by the host adapter of the run", "roles": sorted(host_roles),
                    "status": "revision", "types": []})
    for kind, title, doc in STENCILS:
        out.append({"kind": "stencil", "id": kind, "title": title, "description": doc, "node": kind, "builtIn": True,
                    "status": "revision", "types": []})
    origins = store(ctx).index()["origins"]
    with ctx.db.read() as s:
        rows = s.scalars(select(WfDefinition).order_by(WfDefinition.wf_id, WfDefinition.revision)).all()
        drafts = {r.wf_id: r for r in s.scalars(select(WfDraft))}
        values = s.scalars(select(WfValue).order_by(WfValue.wf_id, WfValue.name, WfValue.version)).all()
        by: dict[str, list[WfDefinition]] = {}
        for r in rows:
            by.setdefault(r.wf_id, []).append(r)
        for wf_id in sorted({*by, *drafts}):
            if not visible(ctx, wf_id, viewer):
                continue
            revs = by.get(wf_id, [])
            d = json.loads(revs[-1].definition_json) if revs else {}
            out.append({"kind": "workflow", "id": wf_id, "title": (revs[-1].title if revs else None) or wf_id,
                        "description": f"schema {d.get('schemaVersion')}, {d.get('registry')}" if revs else "an unpublished draft",
                        "revisions": [r.revision for r in revs], "draft": wf_id in drafts, "release": d.get("registry"),
                        "status": "draft" if not revs else "revision", "types": []})
            origin = origins.get(wf_id)
            if origin and visible(ctx, origin["workflow"], viewer):  # a fork names its origin only to who may see it
                out[-1]["origin"] = dict(origin)
            for aid, spec in sorted(inline.agents_of(d).items()) if revs and allowed(ctx, wf_id, viewer, "source") else ():
                if not isinstance(spec, dict):
                    continue  # (an Agent placed in a workflow: its whole spec is reusable — "Agent from Library")
                ins = {p: v.get("type") for p, v in (spec.get("inputs") or {}).items() if isinstance(v, dict)}
                outs = {p: v.get("type") for p, v in (spec.get("outputs") or {}).items() if isinstance(v, dict)}
                out.append({"kind": "agent", "id": f"{wf_id}/{aid}", "title": spec.get("title") or aid,
                            "description": spec.get("role") or f"an Agent placed in {wf_id}", "placed": True,
                            "workflow": wf_id, "revision": revs[-1].revision, "agent": aid, "release": d.get("registry"),
                            "handler": inline.handler_of(aid), "role": inline.role_of(aid),
                            "skill": spec.get("skill") or inline.DEFAULT_SKILL, "model": inline.model_ref(aid),
                            "adapter": (spec.get("model") or {}).get("adapter"), "spec": copy.deepcopy(spec),
                            "inputs": ins, "outputs": outs, "outcomes": list(spec.get("outcomes") or {}),
                            "tools": inline.access_of(spec).get("tools", []),
                            "access": {"sources": inline.access_of(spec).get("sources", [])}, "grants": [], "status": "revision", "types": sorted({*ins.values(), *outs.values()} - {None})})
        for v in values:
            if visible(ctx, v.wf_id, viewer) and v.origin in ("example", "input", "correction"):
                out.append({"kind": "example", "id": v.id, "title": f"{v.wf_id} · {v.name} v{v.version}",
                            "description": f"{v.origin} of {v.type_name}", "workflow": v.wf_id, "origin": v.origin,
                            "status": "revision", "types": [v.type_name], "updated": iso(v.created_at)})
    for name, f in ncat.FIXTURES.items():
        out.append({"kind": "example", "id": f"fixture:{name}", "title": f["title"], "description": "a shipped fixture",
                    "workflow": f["workflow"], "origin": "fixture", "status": "revision", "types": []})
    return out


def _models(ctx: AppContext, eng: Any, viewer: str) -> dict[str, dict[str, Any]]:
    """Every model profile of the native releases and of this host, by name and revision, with the role bindings
    that permit each one and the callers the viewer may see."""
    idx = store(ctx).index()
    calls = callers(ctx, eng, viewer)
    out: dict[str, dict[str, Any]] = {}

    def entry(ref: str, p: dict[str, Any]) -> dict[str, Any]:
        name, rev = ref.rpartition("@")[::2]
        return out.setdefault(name, {}).setdefault(ref, {
            "ref": ref, "revision": int(rev), "adapter": p["adapter"], "settings": copy.deepcopy(p["settings"]),
            "capabilities": {k: copy.deepcopy(p["settings"].get(k)) for k in CAPABILITIES},
            "scripted": bool(MODEL_ADAPTERS.get(p["adapter"], {}).get("scripted")), "source": "release",
            "createdAt": None, "permits": []})

    for rel in eng.releases.values():
        if not getattr(rel, "native", False):
            continue
        for h in rel.handlers.values():
            if h.role is not None and h.role.model.rpartition("@")[2].isdigit():
                entry(h.role.model, rel.model_profile(h.role.model))["permits"].append(
                    {"release": rel.release, "handler": h.name, "role": h.role.id})
    for name, revs in idx["models"].items():
        for e in revs.values():
            entry(e["ref"], e).update(source="created", createdAt=e["createdAt"])
    for revs in out.values():
        for ref, e in revs.items():
            mine = [c for c in calls if c["model"] == ref]
            e |= {"callers": [c for c in mine if c["head"]], "historical": [c for c in mine if not c["head"]]}
            e["status"] = "revision" if e["callers"] else "historical" if e["historical"] else "unused"
    return out


def find(items: list[dict[str, Any]], q: str | None = None, kind: str | None = None, release: str | None = None,
         accepts: str | None = None, produces: str | None = None, status: str | None = None,
         archived: bool = False) -> list[dict[str, Any]]:
    """Search within names, descriptions and types; filter by kind, release, compatible port type and status. An
    archived entry is hidden from new use unless asked for."""
    needle = (q or "").strip().lower()
    out = []
    for it in items:
        if kind and it["kind"] != kind or release and it.get("release") != release:
            continue
        if it["status"] == "archived" and not archived and status != "archived":
            continue
        if status and it["status"] != status:
            continue
        if accepts and accepts not in (it.get("inputs") or {}).values():
            continue
        if produces and produces not in (it.get("outputs") or {}).values():
            continue
        hay = " ".join([it["id"], it.get("title") or "", it.get("description") or "", *it.get("types", [])]).lower()
        if needle and needle not in hay:
            continue
        out.append(it)
    return out


# --------------------------------------------------------------------------- adoption
def _canon(d: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in d.items() if k != "revision"}, sort_keys=True)


def _strip(reg: Any, handler: str) -> dict[str, Any]:
    """A native release's manifest without its name and without `handler`'s Skill binding."""
    m = reg.manifest()
    m.pop("release", None)
    role = m["handlers"][handler]["role"]
    role.pop("skill", None), role.pop("package", None)
    return m


def _diag(code: str, message: str, path: str = "", repair: str | None = None) -> dict[str, Any]:
    return {"severity": "error", "code": code, "path": path, "message": message, **({"repair": repair} if repair else {})}


def _pointer(path: list[str]) -> str:
    return "/nodes/" + "/nodes/".join(path) + "/skill"


def preview(ctx: AppContext, eng: Any, d: dict[str, Any], selected: list[list[str]], target: str) -> dict[str, Any]:
    """What binding the selected Agent sites of the head `d` to the Skill `target` would change. Nothing is stored."""
    from .definition import validate

    split_ref(target)
    native = d.get("schemaVersion") in NATIVE_SCHEMAS
    reg, keys, before, handler = _selection(eng, d, selected)
    diags: list[dict[str, Any]] = []
    idx = store(ctx).index()
    to_reg = None
    if target in idx["archived"]:
        diags.append(_diag("archived", f"{target} is archived: it stays resolvable where it is pinned and is not offered "
                                       f"for new use", repair="restore it in the library first"))
    if native:
        want = _strip(reg, handler)
        for name, other in sorted(eng.releases.items()):
            oh = other.handlers.get(handler) if getattr(other, "native", False) and other.family == reg.family else None
            if oh is not None and oh.role is not None and oh.role.skill == target and _strip(other, handler) == want:
                to_reg = other
                break
    elif target in reg.handlers[handler].role.skills:
        to_reg = reg
    if to_reg is None:
        diags.append(_diag("no_release", f"no approved release permits {handler} to bind {target}: a release is "
                                         f"immutable and nothing is substituted", "registry",
                           repair=f"publish {target.rpartition('@')[0]} from a draft of this binding, or approve "
                                  f"{target} for {reg.release}"))
    nd = copy.deepcopy(d)
    changed: list[str] = []
    affected: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    if to_reg is not None:
        nd["registry"] = to_reg.release
        for k, n in ((("/".join(p)), n) for p, n in sites(nd)):
            b = before[k]
            if b is None or b["handler"] != handler or (not native and k not in keys):
                continue
            after_skill = target
            if b["skill"] != after_skill:
                if native or "skill" in n or after_skill != reg.handlers[handler].role.skill_ref:
                    n["skill"] = after_skill
                elif not native:
                    n.pop("skill", None)
                changed.append(k)
            after = site_binding(to_reg, n)
            row = {"nodePath": k.split("/"), "handler": handler, "role": b["role"], "selected": k in keys,
                   "from": {"skill": b["skill"], "digest": b["digest"]},
                   "to": {"skill": after_skill, "digest": after["digest"] if after else None},
                   "contract": _contract(reg, to_reg, handler)}
            (affected if k in keys else others).append(row)
        if others:
            diags.append(_diag("shared_role", f"{to_reg.release} also changes the Skill of "
                                              f"{', '.join('/'.join(o['nodePath']) for o in others)}: those sites bind the "
                                              f"same role", "nodes",
                               repair="select every site of the role, or keep this caller on its release"))
        p = validate(nd, eng.releases, eng.resolver)
        diags += [{"severity": "error", **e} for e in p.errors]
    unchanged = to_reg is not None and not changed and to_reg.release == reg.release
    diff = ([{"path": _pointer(k.split("/")), "from": before[k]["skill"], "to": target} for k in changed]  # type: ignore[index]
            + ([{"path": "/registry", "from": reg.release, "to": to_reg.release}]
               if to_reg is not None and to_reg.release != reg.release else []))
    body = {"workflow": d["id"], "head": d["revision"], "definition": _sha(json.loads(_canon(d))), "sites": keys,
            "skill": target, "from": {"registry": reg.release, "registryDigest": getattr(reg, "digest", None)},
            "to": {"registry": to_reg.release, "registryDigest": getattr(to_reg, "digest", None)} if to_reg else None,
            "affected": affected, "diff": diff}
    return {**body, "otherSites": others, "diagnostics": diags, "unchanged": unchanged,
            "runnable": not diags and not unchanged, "token": _sha(body), "candidate": nd if not diags else None}


def _selection(eng: Any, d: dict[str, Any], selected: list[list[str]]) -> tuple[Any, list[str], dict[str, Any], str]:
    """The release of the head `d`, the selected site keys, what every Agent site binds now, and the one handler
    the selection is about."""
    reg = eng.releases.get(d.get("registry") or "")
    all_sites = {"/".join(p): n for p, n in sites(d)}
    keys = sorted({"/".join(p) for p in selected})
    if not keys:
        raise bad_request("select at least one Agent site", "NO_SITE")
    for k in keys:
        if k not in all_sites:
            raise bad_request(f"{d['id']} revision {d['revision']} has no Agent node {k}: only an Agent node binds a "
                              f"Skill and a model", "NOT_AGENT", nodePath=k.split("/"))
        if inline.is_placed(all_sites[k]):
            raise bad_request(f"{k} is an Agent placed in {d['id']}: its Skill and model are part of the workflow; "
                              f"change them in the Agent's inspector (a new revision)", "PLACED_AGENT",
                              nodePath=k.split("/"))
    if reg is None:
        raise conflict("NO_RELEASE", f"the registry release {d.get('registry')!r} is not available on this host")
    before = {k: site_binding(reg, all_sites[k]) for k in all_sites}
    handlers = {before[k]["handler"] for k in keys if before[k]}
    if len(handlers) != 1 or any(before[k] is None for k in keys):
        raise bad_request("the selected sites bind different Agent handlers: adopt each role in its own reviewed change",
                          "MIXED_SITES")
    return reg, keys, before, handlers.pop()


def _strip_model(reg: Any, handler: str) -> dict[str, Any]:
    """A native release's manifest without its name, its recorded profiles and `handler`'s model binding."""
    m = reg.manifest()
    m.pop("release", None)
    m["model"].pop("profiles", None)
    m["handlers"][handler]["role"].pop("model", None)
    return m


def preview_model(ctx: AppContext, eng: Any, d: dict[str, Any], selected: list[list[str]], target: str) -> dict[str, Any]:
    """What binding the role of the selected Agent sites of the head `d` to the model profile `target` would change.
    The profile is compared with what the leaf requires first: a binding that lacks a capability is marked and
    cannot be committed. Nothing is stored."""
    from .definition import validate

    split_ref(target)
    if d.get("schemaVersion") not in NATIVE_SCHEMAS:
        raise bad_request(f"{d['id']} is a schema {d.get('schemaVersion')} workflow: its roles use the model the host "
                          f"adapter of the run resolves, there is no profile to change", "NOT_NATIVE")
    reg, keys, before, handler = _selection(eng, d, selected)
    profile = store(ctx).profile(eng, target)
    if profile is None:
        raise not_found(f"no model profile {target!r}", "NO_MODEL")
    current = reg.handlers[handler].role.model
    requires = reg.model_requirements(handler)
    miss = missing_capabilities(requires, profile["settings"])
    diags: list[dict[str, Any]] = []
    to_reg = None
    if miss:
        diags += [_diag("missing_capability", f"{target} lacks {', '.join(miss)}, which {handler} requires of its "
                                              f"model: this binding is not compatible", "/nodes/" + "/nodes/".join(k.split("/")),
                        repair=f"choose a revision of {target.rpartition('@')[0]} that provides it; {current} stays bound")
                  for k in keys]
    elif current == target:
        to_reg = reg
    else:
        want = _strip_model(reg, handler)
        for _, other in sorted(eng.releases.items()):
            oh = other.handlers.get(handler) if getattr(other, "native", False) and other.family == reg.family else None
            if oh is not None and oh.role is not None and oh.role.model == target and _strip_model(other, handler) == want:
                to_reg = other
                break
        if to_reg is None:
            diags.append(_diag("no_release", f"no approved release binds {handler} to {target}: a release is immutable "
                                             f"and nothing is substituted", "registry",
                               repair=f"approve {target} for {reg.release} / {handler}"))
    rows = [{"nodePath": k.split("/"), "handler": handler, "role": b["role"], "selected": k in keys,
             "from": {"skill": b["skill"], "digest": b["digest"], "model": current},
             "to": {"skill": b["skill"], "digest": b["digest"], "model": target},
             "requires": requires, "provides": {c: profile["settings"].get(c) for c in CAPABILITIES}, "missing": miss,
             "compatible": not miss, "contract": _contract(reg, to_reg, handler) if to_reg is not None else {}}
            for k, b in sorted(before.items()) if b is not None and b["handler"] == handler]
    affected = [r for r in rows if r["selected"]]
    others = [r for r in rows if not r["selected"]]
    nd = copy.deepcopy(d)
    if to_reg is not None:
        nd["registry"] = to_reg.release
        if others and to_reg.release != reg.release:
            diags.append(_diag("shared_role", f"{to_reg.release} also changes the model of "
                                              f"{', '.join('/'.join(o['nodePath']) for o in others)}: those sites bind the "
                                              f"same role", "nodes",
                               repair="select every site of the role, or keep this caller on its release"))
        diags += [{"severity": "error", **e} for e in validate(nd, eng.releases, eng.resolver).errors]
    unchanged = to_reg is not None and to_reg.release == reg.release
    diff = [{"path": "/registry", "from": reg.release, "to": to_reg.release}] if to_reg is not None and not unchanged else []
    body = {"workflow": d["id"], "head": d["revision"], "definition": _sha(json.loads(_canon(d))), "sites": keys,
            "model": target, "from": {"registry": reg.release, "registryDigest": getattr(reg, "digest", None)},
            "to": {"registry": to_reg.release, "registryDigest": to_reg.digest} if to_reg else None,
            "affected": affected, "diff": diff}
    return {**body, "otherSites": others, "diagnostics": diags, "unchanged": unchanged,
            "runnable": not diags and not unchanged, "token": _sha(body), "candidate": nd if not diags else None}


def _contract(a: Any, b: Any, handler: str) -> dict[str, Any]:
    """The effective contract of `handler` under both releases, field by field (a difference is never implied)."""
    def view(reg: Any) -> dict[str, Any]:
        h = reg.handlers[handler]
        if getattr(reg, "native", False):
            return {"inputs": {p: v.type for p, v in h.inputs.items()}, "outputs": {p: v.type for p, v in h.outputs.items()},
                    "outcomes": {k: list(v) for k, v in h.outcomes.items()}, "model": h.role.model,
                    "grants": list(h.role.grants), "tools": list((reg.model or {}).get("externalTools") or [])}
        return {"outcomes": list(h.outcomes), "tools": list(h.role.tools), "resources": list(h.role.resources)}
    va, vb = view(a), view(b)
    return {k: {"from": va[k], "to": vb[k], "changed": va[k] != vb[k]} for k in va}


def commit(ctx: AppContext, eng: Any, wf_id: str, selected: list[list[str]], target: str, token: str,
           base_revision: int, request_id: str | None, kind: str = "skill") -> dict[str, Any]:
    """Store the reviewed adoption as a new caller revision with its receipt, atomically: the head, the preview and
    the package are verified again inside the transaction that writes both."""
    from .routes import _latest

    rid = request_id or new_id()
    payload = _sha({"workflow": wf_id, "sites": sorted("/".join(p) for p in selected), kind: target, "token": token,
                    "baseRevision": base_revision})
    with ctx.db.write() as s:
        prior = s.scalar(select(WfAdoption).where(WfAdoption.request_id == rid))
        if prior is not None:
            if prior.payload_sha256 != payload:
                raise conflict("REQUEST_CONFLICT", f"the request id {rid} was used for another adoption; nothing changed")
            return {**json.loads(prior.receipt_json), "replayed": True}
        last = _latest(s, wf_id)
        if last is None:
            raise not_found(f"no workflow {wf_id!r}", "NO_WORKFLOW")
        d = json.loads(last.definition_json)
        pv = (preview if kind == "skill" else preview_model)(ctx, eng, d, selected, target)
        if last.revision != base_revision or pv["token"] != token:
            raise conflict("STALE_PREVIEW", f"{wf_id} is at revision {last.revision}; this adoption was reviewed on "
                                            f"revision {base_revision}. Preview it again on the current head.",
                           head=last.revision, base=base_revision)
        if not pv["runnable"]:
            raise conflict("NOT_ADOPTABLE", "the adoption cannot be committed: "
                           + ("; ".join(x["message"] for x in pv["diagnostics"][:3]) or "it changes nothing"),
                           problems=pv["diagnostics"])
        nd = dict(pv["candidate"], revision=last.revision + 1)
        for a in pv["affected"]:  # the bytes the receipt names are the bytes this host holds now
            reg = eng.releases[pv["to"]["registry"]]
            if kind == "skill" and getattr(reg, "native", False):
                try:
                    reg.packages.load(target, a["to"]["digest"] or "")
                except npk.PackageError as exc:
                    raise conflict("NOT_ADOPTABLE", f"{target} cannot be loaded: {exc}",
                                   problems=[_diag(exc.code, str(exc))]) from None
        receipt = {"id": new_id(), "requestId": rid, "workflow": wf_id, "fromRevision": last.revision,
                   "toRevision": nd["revision"], "sites": pv["affected"], kind: target, "from": pv["from"], "to": pv["to"],
                   "diff": pv["diff"], "committedAt": _now(), "payloadSha256": payload}
        s.add(WfDefinition(id=new_id(), wf_id=wf_id, revision=nd["revision"], title=nd.get("title"),
                           definition_json=json.dumps(nd), source="adoption"))
        s.add(WfAdoption(id=receipt["id"], request_id=rid, wf_id=wf_id, from_revision=last.revision,
                         to_revision=nd["revision"], payload_sha256=payload, receipt_json=json.dumps(receipt)))
    return {**receipt, "replayed": False}


# --------------------------------------------------------------------------- the API under /api/v1/library
def _engine(ctx: AppContext) -> Any:
    from .routes import engine

    return engine(ctx)


@router.get("/library")
def get_library(q: str | None = Query(None, max_length=200), kind: str | None = Query(None, max_length=20),
                release: str | None = Query(None, max_length=100), accepts: str | None = Query(None, max_length=100),
                produces: str | None = Query(None, max_length=100), status: str | None = Query(None, max_length=20),
                archived: bool = False, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Find: the components the viewer may see, searched and filtered."""
    viewer = viewer_of(as_)
    if kind and kind not in KINDS:
        raise bad_request(f"kind is one of {', '.join(KINDS)}", "BAD_KIND")
    items = find(components(ctx, _engine(ctx), viewer), q, kind, release, accepts, produces, status, archived)
    return {"viewer": viewer, "kinds": list(KINDS), "items": items}


@router.get("/library/skills/{name}")
def get_skill(name: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Inspect one Skill: every revision with its identity, where it is permitted, and the callers the viewer may see."""
    viewer = viewer_of(as_)
    revs = _skills(ctx, _engine(ctx), viewer).get(name)
    if revs is None:
        raise not_found(f"no Skill {name!r}", "NO_SKILL")
    out = sorted(revs.values(), key=lambda e: e["revision"])
    for e in out:
        e["diagnostics"] = [] if e["available"] else [
            _diag("missing_pin", f"the bytes of {e['ref']} ({e['digest']}) are not on this host: where it is pinned it "
                                 f"cannot be opened or run, and no other revision is substituted")]
    return {"viewer": viewer, "skill": name, "revisions": out}


class ArchiveIn(BaseModel):
    ref: str = Field(..., max_length=200)
    archived: bool = True


@router.post("/library/skills/archive")
def archive_skill(body: ArchiveIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Archive (or restore) one Skill revision: hidden from new use, still resolved exactly where it is pinned."""
    name, _ = split_ref(body.ref)
    if body.ref not in (_skills(ctx, _engine(ctx), "reviewer").get(name) or {}):
        raise not_found(f"no Skill revision {body.ref!r}", "NO_SKILL")
    store(ctx).set_archived(body.ref, body.archived)
    return {"ref": body.ref, "archived": body.archived}


class VisibilityIn(BaseModel):
    workflow: str = Field(..., max_length=64)
    visibility: str = Field(..., pattern="^(public|reviewer)$")


@router.post("/library/visibility")
def set_visibility(body: VisibilityIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Who may see a workflow at all: everyone (`public`) or only a principal that reads `reviewer` material."""
    with ctx.db.read() as s:
        known = s.scalar(select(WfDefinition.wf_id).where(WfDefinition.wf_id == body.workflow)) or s.get(WfDraft, body.workflow)
    if not known:
        raise not_found(f"no workflow {body.workflow!r}", "NO_WORKFLOW")
    store(ctx).set_visibility(body.workflow, body.visibility)
    return {"workflow": body.workflow, "visibility": body.visibility}


@router.get("/library/visibility")
def get_visibility(as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    viewer = viewer_of(as_)
    hidden = store(ctx).index()["hidden"]
    return {"viewer": viewer, "restricted": {k: v for k, v in hidden.items() if visible(ctx, k, viewer)}}


class AccessIn(BaseModel):
    workflow: str = Field(..., max_length=64)
    principal: str = Field(..., max_length=32)
    privilege: str = Field(..., pattern="^(source|execution|audit)$")
    granted: bool


@router.post("/library/access")
def set_access(body: AccessIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Host policy: revoke or grant again one privilege (source, execution or audit) of one principal on one
    workflow. Each is checked on every operation it protects, also on a run that is already active."""
    viewer_of(body.principal)
    with ctx.db.read() as s:
        known = s.scalar(select(WfDefinition.wf_id).where(WfDefinition.wf_id == body.workflow)) or s.get(WfDraft, body.workflow)
    if not known:
        raise not_found(f"no workflow {body.workflow!r}", "NO_WORKFLOW")
    revoked = store(ctx).set_grant(body.workflow, body.principal, body.privilege, body.granted)
    return {"workflow": body.workflow, "revoked": revoked}


@router.get("/library/access")
def get_access(as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The privileges host policy revoked, per workflow the principal may see."""
    viewer = viewer_of(as_)
    return {"viewer": viewer, "privileges": list(PRIVILEGES),
            "revoked": {k: v for k, v in store(ctx).index()["revoked"].items() if visible(ctx, k, viewer)}}


class PublishIn(BaseModel):
    draft: str = Field(..., max_length=64)
    snapshot: str = Field(..., max_length=64)
    requestId: str | None = Field(None, min_length=8, max_length=64, pattern="^[A-Za-z0-9._:-]+$")


@router.post("/library/skills/publish", status_code=201)
def publish_skill(body: PublishIn, as_: str | None = Query(None, alias="as"),
                  ctx: AppContext = Depends(require_auth_mutating)):
    """Publish the checked snapshot of a Skill package draft as the next revision of the Skill it was forked from.
    The draft is authorized first, as every draft operation is (403 `source_denied` while the `?as=` principal's
    `source` privilege on the workflow it was forked from is revoked); a refusal writes nothing."""
    from ..skill_packages import PackageProblem, authorize
    from ..skill_packages import store as drafts

    try:
        authorize(ctx, body.draft, viewer_of(as_))
        origin, root, files, digest = drafts(ctx).checked_files(body.draft, body.snapshot)
    except PackageProblem as exc:
        raise ApiError(exc.status, exc.code, str(exc), exc.details) from None
    return store(ctx).publish(_engine(ctx), origin, root, files, digest, {"id": body.draft, "snapshot": body.snapshot},
                              body.requestId)


@router.get("/library/skills/publications/{request_id}")
def get_publication(request_id: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """The receipt of a publication request, authorized now: a viewer who may no longer see the workflow the Skill
    was forked from gets the same answer as for an unknown request."""
    p = store(ctx).publication(request_id)
    if p is None or not visible(ctx, p.get("workflow"), viewer_of(as_)):
        raise not_found(f"no publication request {request_id!r}", "NO_PUBLICATION")
    if not p.get("receipt"):
        return {"requestId": request_id, "state": "uncertain",
                "message": "this request was interrupted before its receipt; publish again with the same request id"}
    return {**p["receipt"], "state": "published"}


class ApproveIn(BaseModel):
    ref: str = Field(..., max_length=200)
    release: str = Field(..., max_length=100)
    handler: str = Field(..., max_length=100)


@router.post("/library/skills/approve", status_code=201)
def approve_skill(body: ApproveIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Approve a published revision for the same role of another release of its family (a new immutable release)."""
    split_ref(body.ref)
    return store(ctx).approve(_engine(ctx), body.ref, body.release, body.handler)


class ForkIn(BaseModel):
    id: str = Field(..., max_length=64)
    revision: int | None = Field(None, ge=1)  # the revision to copy (default: the head)


@router.post("/library/workflows/{wf_id}/fork", status_code=201)
def fork_workflow(wf_id: str, body: ForkIn, as_: str | None = Query(None, alias="as"),
                  ctx: AppContext = Depends(require_auth_mutating)):
    """Fork a saved revision into a new workflow: a draft under a new definition id that keeps what it was copied
    from. The origin, its revisions and its runs are untouched; the fork runs once it is published as its revision 1."""
    from . import routes

    guard(ctx, viewer_of(as_), wf_id)
    if not WF_ID_RE.fullmatch(body.id) or body.id in routes.RESERVED:
        raise bad_request("id: lower-case letters, digits, - and _ (at most 64); not a reserved name", "BAD_ID")
    with ctx.db.write() as s:
        q = select(WfDefinition).where(WfDefinition.wf_id == wf_id)
        row = s.scalar(q.where(WfDefinition.revision == body.revision) if body.revision
                       else q.order_by(WfDefinition.revision.desc()).limit(1))
        if row is None:
            raise not_found(f"{wf_id} has no saved revision{f' {body.revision}' if body.revision else ''} to fork",
                            "NO_REVISION")
        taken = s.get(WfDraft, body.id) is not None or s.scalar(
            select(WfDefinition.id).where(WfDefinition.wf_id == body.id).limit(1)) is not None
        if taken:
            raise conflict("ID_TAKEN", f"a workflow {body.id!r} already exists: a fork gets a new definition id")
        src = json.loads(row.definition_json)
        d = {k: v for k, v in dict(src, id=body.id).items() if k != "revision"}  # publishing assigns revision 1
        lay = s.get(WfLayout, wf_id)
        layout = routes.clean_layout(body.id, json.loads(lay.layout_json), d) if lay is not None else None
        s.add(WfDraft(wf_id=body.id, definition_json=json.dumps(d), base_revision=None, token=new_id(),
                      layout_json=json.dumps(layout) if layout is not None else None))
        origin = {"workflow": wf_id, "revision": row.revision, "definition": _sha(json.loads(_canon(src))),
                  "forkedAt": _now()}
    store(ctx).set_origin(body.id, origin)
    return {"workflow": body.id, "origin": origin, "draft": routes.load_draft(ctx, body.id)}


class ModelIn(BaseModel):
    name: str = Field(..., pattern=MODEL_NAME)
    adapter: str = Field("scripted", max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)


class AgentsMdIn(BaseModel):
    name: str = Field(..., pattern=MODEL_NAME)
    text: str = Field(..., max_length=70000)
    description: str = Field("", max_length=500)
    origin: dict[str, Any] | None = None
    create: bool = False
    base: int | None = Field(None, ge=0)


class AgentsMdImportIn(BaseModel):
    path: str = Field(..., max_length=4096)


@router.get("/library/agents-md")
def list_agents_md(ctx: AppContext = Depends(require_auth)):
    """The library's AGENTS.md files: every revision of each, with its text and digest."""
    return {"files": [{"name": n, "revisions": revs} for n, revs in store(ctx).agents_md().items()]}


@router.post("/library/agents-md", status_code=201)
def add_agents_md(body: AgentsMdIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A new revision of a library AGENTS.md file. Workflows that give it keep the text they copied."""
    return store(ctx).add_agents_md(body.name, body.text, body.description, body.origin, body.create, body.base)


@router.get("/library/agents-md/{name}")
def get_agents_md(name: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """One library AGENTS.md file: every revision with its text, digest and origin, and the workflow revisions the
    viewer may see that give it (head ones as `callers`, older ones as `historical`)."""
    revs = store(ctx).agents_md().get(name)
    if revs is None:
        raise not_found(f"no AGENTS.md file {name!r} in the library", "NO_AGENTS_MD")
    users = agents_md_users(ctx, viewer_of(as_))
    return {"name": name, "revisions": [dict(r, callers=[u for u in users.get(r["ref"], []) if u["head"]],
                                             historical=[u for u in users.get(r["ref"], []) if not u["head"]])
                                        for r in revs]}


@router.post("/library/agents-md/import")
def import_agents_md(body: AgentsMdImportIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Read an AGENTS.md (Markdown) file on this host: its text and origin, to add as a revision."""
    from ..studio.agentsmd import read_host_file

    return read_host_file(body.path)


@router.get("/library/models/{name}")
def get_model(name: str, as_: str | None = Query(None, alias="as"), ctx: AppContext = Depends(require_auth)):
    """Inspect one model profile: every revision with its adapter, pinned settings and capabilities, the role
    bindings that permit it and the callers the viewer may see; and the option contract of the registered adapters."""
    viewer = viewer_of(as_)
    revs = _models(ctx, _engine(ctx), viewer).get(name)
    if revs is None:
        raise not_found(f"no model profile {name!r}", "NO_MODEL")
    return {"viewer": viewer, "model": name, "adapters": copy.deepcopy(MODEL_ADAPTERS),
            "revisions": sorted(revs.values(), key=lambda e: e["revision"])}


@router.post("/library/models", status_code=201)
def add_model(body: ModelIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A new revision of a model profile, checked against its adapter's option contract. It binds nothing yet."""
    return store(ctx).add_model(_engine(ctx), body.name, body.adapter, body.settings)


@router.post("/library/models/approve", status_code=201)
def approve_model(body: ApproveIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Approve a model profile revision for one role of a release (a new immutable release), unless the profile
    lacks a capability the leaf requires."""
    split_ref(body.ref)
    return store(ctx).approve_model(_engine(ctx), body.ref, body.release, body.handler)


class AdoptIn(BaseModel):
    sites: list[list[str]] = Field(..., max_length=50)
    skill: str | None = Field(None, max_length=200)  # the Skill revision to bind, or
    model: str | None = Field(None, max_length=200)  # the model profile revision to bind (exactly one of the two)
    revision: int | None = None  # the head the preview is made on (default: the current head)

    def target(self) -> tuple[str, str]:
        if (self.skill is None) == (self.model is None):
            raise bad_request("name exactly one of `skill` and `model`: each is adopted in its own reviewed change",
                              "BAD_TARGET")
        return ("skill", self.skill) if self.skill is not None else ("model", self.model or "")


class CommitIn(AdoptIn):
    revision: int
    token: str = Field(..., max_length=64)
    requestId: str | None = Field(None, min_length=8, max_length=64, pattern="^[A-Za-z0-9._:-]+$")


@router.post("/library/workflows/{wf_id}/adoptions/preview", dependencies=[Depends(scope)])
def preview_adoption(wf_id: str, body: AdoptIn, ctx: AppContext = Depends(require_auth)):
    """Preview binding: the reviewed difference of adopting a Skill revision at the selected sites of the head."""
    from .routes import load_definition

    d = load_definition(ctx, wf_id)
    if body.revision is not None and body.revision != d["revision"]:
        raise conflict("STALE_PREVIEW", f"{wf_id} is at revision {d['revision']}, not {body.revision}", head=d["revision"],
                       base=body.revision)
    kind, ref = body.target()
    pv = (preview if kind == "skill" else preview_model)(ctx, _engine(ctx), d, body.sites, ref)
    pv.pop("candidate")
    return pv


@router.post("/library/workflows/{wf_id}/adoptions", status_code=201, dependencies=[Depends(scope)])
def commit_adoption(wf_id: str, body: CommitIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Commit binding: a new caller revision and its receipt (the same request id returns the same receipt)."""
    kind, ref = body.target()
    return commit(ctx, _engine(ctx), wf_id, body.sites, ref, body.token, body.revision, body.requestId, kind)


@router.get("/library/workflows/{wf_id}/adoptions", dependencies=[Depends(scope)])
def list_adoptions(wf_id: str, ctx: AppContext = Depends(require_auth)):
    with ctx.db.read() as s:
        rows = s.scalars(select(WfAdoption).where(WfAdoption.wf_id == wf_id).order_by(WfAdoption.to_revision)).all()
        return {"workflow": wf_id, "adoptions": [json.loads(r.receipt_json) for r in rows]}

