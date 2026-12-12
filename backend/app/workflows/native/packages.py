"""The host's Skill package loader: a reviewed package directory registered under an immutable Skill reference
(`profile.analyst@1`), its package identity and the loader receipt of each actual load.

Package identity (modules/03-Skills.md, "Local package identity"): the root name and the sorted set of
(relativePath, byteLength, SHA-256 of the raw bytes, executable flag) entries. The host digest is the SHA-256 of that
identity as canonical JSON, under the versioned algorithm name `waw-package@1`. A load re-reads the files and refuses
a package whose identity differs from the one registered (and pinned by a run): a Skill is never executed from
mutable bytes under an existing reference.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ALGORITHM = "waw-package@1"
ENTRY = "SKILL.md"


class PackageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def entries(root: Path) -> list[dict[str, Any]]:
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise PackageError("package_invalid", f"{p.relative_to(root)}: a package may not contain links")
        if not p.is_file():
            continue
        data = p.read_bytes()
        out.append({"path": p.relative_to(root).as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "executable": bool(os.stat(p).st_mode & 0o111)})
    return sorted(out, key=lambda e: e["path"])


def identity(root: Path) -> dict[str, Any]:
    ents = entries(root)
    if not any(e["path"] == ENTRY for e in ents):
        raise PackageError("package_invalid", f"{root.name}: no {ENTRY}")
    body = {"root": root.name, "entries": ents}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"algorithm": ALGORITHM, **body, "digest": "sha256:" + hashlib.sha256(canon.encode()).hexdigest()}


@dataclass(frozen=True)
class Package:
    ref: str  # the immutable Skill reference, e.g. profile.analyst@1
    root: Path
    identity: dict[str, Any]

    @property
    def digest(self) -> str:
        return self.identity["digest"]

    @property
    def name(self) -> str:
        return self.root.name


class PackageStore:
    """The reviewed packages a release binds (its identity is computed once, at registration)."""

    def __init__(self) -> None:
        self.packages: dict[str, Package] = {}

    def register(self, ref: str, root: Path) -> Package:
        pkg = Package(ref, root, identity(root))
        self.packages[ref] = pkg
        return pkg

    def get(self, ref: str) -> Package:
        if ref not in self.packages:
            raise PackageError("skill_unavailable", f"no reviewed package is registered as {ref}")
        return self.packages[ref]

    def load(self, ref: str, digest: str) -> tuple[str, dict[str, Any]]:
        """The Skill text of `ref` and the loader receipt; PackageError if the bytes on disk are not the pinned ones."""
        pkg = self.get(ref)
        if not pkg.root.is_dir():
            raise PackageError("skill_unavailable", f"{ref}: the pinned package {pkg.digest} is not on this host; no other "
                                                    f"revision is substituted")
        now = identity(pkg.root)
        if now["digest"] != digest or pkg.digest != digest:
            raise PackageError("skill_changed", f"{ref}: the package identity is {now['digest']}, the run pinned {digest}")
        raw = (pkg.root / ENTRY).read_bytes()
        if hashlib.sha256(raw).hexdigest() != next(e["sha256"] for e in now["entries"] if e["path"] == ENTRY):
            raise PackageError("skill_changed", f"{ref}: {ENTRY} changed while it was loaded")
        text = raw.decode("utf-8")
        return text, {"skill": ref, "package": pkg.name, "algorithm": ALGORITHM, "digest": now["digest"],
                      "files": [e["path"] for e in now["entries"]]}
