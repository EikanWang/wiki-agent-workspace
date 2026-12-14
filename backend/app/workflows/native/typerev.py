"""Type revisions of a native release (modules/04-Data.md: "New type revision on explicit save and adoption").

Saving a schema draft mints a release of the same family that differs from the caller's in that record type only
(library.py `save_type`); nothing is adopted. Adopting it is a separate, explicit step: a new caller revision bound to
that release, refused at every port whose type changes incompatibly (prior callers stay pinned to their release)."""
from __future__ import annotations

import copy
from typing import Any

from .registry import NativeRegistry
from .service import ServiceError, _draft_type, record_changes, release_type_problems
from .types import resolve


def next_record(reg: NativeRegistry, type_name: str, draft: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The draft as the next revision of the record type `type_name` of `reg`, and its changes against the current
    one. NO_CHANGE when the draft changes nothing."""
    raw = reg.types.get(type_name)
    if raw is None:
        raise ServiceError("UNKNOWN_TYPE", f"{type_name!r} is not a type of {reg.release}")
    old = resolve({"ref": type_name}, reg.types)
    if not isinstance(raw, dict) or "ref" in raw or old.get("kind") != "record":
        raise ServiceError("NOT_RECORD", "a type revision is saved for a record type")
    new = _draft_type(draft, reg)
    changes = record_changes(old, new)
    if not changes:
        raise ServiceError("NO_CHANGE", f"the draft is {type_name} revision {raw.get('revision', 1)} as it is")
    record = {**copy.deepcopy(raw), "fields": copy.deepcopy(new["fields"]), "revision": int(raw.get("revision") or 1) + 1}
    return record, changes


def _same_but_types(a: NativeRegistry, b: NativeRegistry) -> bool:
    ma, mb = a.manifest(), b.manifest()
    for m in (ma, mb):
        m.pop("release"), m.pop("types")
    return ma == mb


def adopt(eng: Any, d: dict[str, Any], release: str) -> dict[str, Any]:
    """The definition `d` bound to `release`, a type revision of its release's family; INCOMPATIBLE_RELEASE (409)
    naming every affected port when a type it uses changes incompatibly."""
    reg: NativeRegistry = eng.reg(d)
    new = eng.releases.get(release)
    if new is None or not getattr(new, "native", False) or new.family != reg.family or release == reg.release:
        raise ServiceError("NO_RELEASE", f"{release!r} is not another registered {reg.family} release")
    if not _same_but_types(reg, new):
        raise ServiceError("NOT_A_TYPE_REVISION", f"{release} differs from {reg.release} in more than its types: "
                                                  "adopt it through a binding or a Skill / model adoption")
    problems = release_type_problems(reg, new, d)
    if problems:
        raise ServiceError("INCOMPATIBLE_RELEASE", f"{release} changes a type this graph uses incompatibly: "
                                                   f"{problems[0]['message']}", problems, status=409)
    return {**copy.deepcopy(d), "registry": release}
