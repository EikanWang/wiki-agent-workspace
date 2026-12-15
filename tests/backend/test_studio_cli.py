"""The operator CLI beyond M0: stores, capability packs, a project's source collection and the frozen manifests."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from backend.app.studio import service, store

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "studio"


def cli(state, *args, ok=True):
    env = dict(os.environ, WAW_STATE_DIR=str(state))
    env.pop("WAW_STUDIO_STORE", None)
    env.pop("STUDIO_DB", None)
    r = subprocess.run([sys.executable, "-m", "backend.app.studio", *args], cwd=REPO, env=env, capture_output=True,
                       text=True, timeout=120)
    assert (r.returncode == 0) == ok, r.stderr
    return json.loads(r.stdout) if ok else r.stderr


def test_operator_installs_a_pack_and_sources_into_a_named_store(tmp_path):
    cli(tmp_path, "--store", "author-wiki", "init")
    assert [p["pack"] for p in cli(tmp_path, "--store", "author-wiki", "packs")["packs"]] == ["core"]
    cli(tmp_path, "--store", "author-wiki", "install-pack", "wiki")
    cli(tmp_path, "--store", "author-wiki", "install-pack", "wiki")  # idempotent
    assert [p["pack"] for p in cli(tmp_path, "--store", "author-wiki", "packs")["packs"]] == ["core", "wiki"]
    assert "not a capability pack" in cli(tmp_path, "--store", "author-wiki", "install-pack", "nope", ok=False)
    path = store.store_path("author-wiki", tmp_path)
    project = service.Session(path).write(service.create_project, service.OWNER, "Blank", "p1")["project"]
    for part in ("initial", "correction"):
        cli(tmp_path, "--store", "author-wiki", "sources", "--project", project, "--add", str(FIX / f"wiki-sources-{part}.json"))
    docs = cli(tmp_path, "--store", "author-wiki", "sources", "--project", project)["sources"]
    assert [(d["path"], d["revision"], d["current"]) for d in docs] == [
        ("wiki/r1-ci", 1, True), ("wiki/r2-ci", 1, True), ("wiki/release-summary", 1, False),
        ("wiki/release-summary", 2, True)]
    cli(tmp_path, "--store", "other", "init")
    assert [s["name"] for s in cli(tmp_path, "stores")["stores"]] == ["author-wiki", "other"]
    assert cli(tmp_path, "--store", "other", "projects")["projects"] == []


def test_manifest_digests_are_the_sha256_of_the_written_manifest_bytes(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    got = cli(tmp_path, "manifest", "--out", str(tmp_path / "m"), "--dist", str(dist))
    for kind in ("build", "catalog"):
        raw = Path(got[f"{kind}Manifest"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == got[f"{kind}Sha256"]
    build = json.loads(Path(got["buildManifest"]).read_bytes())
    paths = {f["path"] for f in build["files"]}
    assert {"dist/index.html", "backend/app/studio/migrations/007_domains.sql", "tests/fixtures/studio/wiki-corpus.json"} <= paths
    catalog = json.loads(Path(got["catalogManifest"]).read_bytes())
    assert catalog["network"] is False and "wiki" in catalog["packs"] and "provider.wikiDouble" in catalog["providers"]
    assert cli(tmp_path, "manifest", "--out", str(tmp_path / "m2"), "--dist", str(dist))["catalogSha256"] == got["catalogSha256"]
