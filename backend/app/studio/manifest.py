"""The frozen candidate manifests (V15.4 Milestones "What a candidate freezes").

`build` lists every file that decides what the candidate does (source, UI build, migrations, dependency locks,
launch settings, the deterministic harness and the public test fixtures) by relative path, byte size and SHA-256;
`catalog` lists the host capabilities (packs, their implementations, providers, tools, grant ceilings). Each digest
is the SHA-256 of the exact bytes of its manifest file, so a reviewer can recompute both from the files."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from . import impls, service
from .store import ROOT

REPO = ROOT.parents[2]
BUILD_PATHS = ("backend", "frontend/src", "frontend/index.html", "frontend/package.json", "frontend/package-lock.json",
               "frontend/vite.config.ts", "frontend/tsconfig.json", "scripts", "tests/fakes", "tests/fixtures/studio",
               "tests/backend/studio_support.py", "tests/frontend/start_server.py", "pyproject.toml",
               "requirements.lock", "config.example.toml")
FORMAT = "agent-studio-manifest@1"


def _entry(path: Path, rel: str) -> dict[str, Any]:
    raw = path.read_bytes()
    return {"path": rel, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _tracked(paths: tuple[str, ...]) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", *paths], cwd=REPO, capture_output=True, check=True)
    return sorted(p for p in out.stdout.decode().split("\0") if p and (REPO / p).is_file())


def build(dist: Path | None) -> dict[str, Any]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", *BUILD_PATHS], cwd=REPO, capture_output=True,
                                text=True).stdout.strip())
    files = [_entry(REPO / p, p) for p in _tracked(BUILD_PATHS)]
    if dist is not None:
        files += [_entry(f, "dist/" + f.relative_to(dist).as_posix()) for f in sorted(dist.rglob("*")) if f.is_file()]
    return {"format": FORMAT, "kind": "build", "sourceRevision": head, "dirty": dirty, "files": files}


def catalog() -> dict[str, Any]:
    impls.load()
    files = [_entry(p, p.relative_to(REPO).as_posix()) for p in sorted((ROOT / "catalog").glob("*.json"))]
    files += [_entry(p, p.relative_to(REPO).as_posix()) for p in sorted((ROOT / "impls").glob("*.py"))]
    return {"format": FORMAT, "kind": "catalog", "packs": service.available_packs(),
            "implementations": sorted(impls.IMPLS), "providers": sorted(impls.PROVIDERS), "tools": sorted(impls.TOOLS),
            "hostGrants": sorted(service.HOST_GRANTS), "forbiddenGrants": sorted(service.FORBIDDEN_GRANTS),
            "budgetCeiling": service.MAX_BUDGET, "network": False, "files": files}


def write(out: Path, dist: Path | None) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {}
    for name, body in (("build", build(dist)), ("catalog", catalog())):
        raw = (json.dumps(body, indent=1, sort_keys=True) + "\n").encode()
        (out / f"{name}-manifest.json").write_bytes(raw)
        result[f"{name}Sha256"] = hashlib.sha256(raw).hexdigest()
        result[f"{name}Manifest"] = str(out / f"{name}-manifest.json")
    result["dirty"] = build(None)["dirty"]
    return result
