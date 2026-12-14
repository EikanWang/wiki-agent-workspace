"""The Skill package editor's store (requirements V7, modules/03-Skills.md §3; E01–E05, E25): the byte vector, the
round trips over both transports, snapshot identity, validation, conflicts, interrupted saves and unsafe imports.
No model, credentials or network: everything is local files."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import socket
import stat
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest

from backend.app import skill_packages as sp
from backend.app.skill_packages import DraftStore, PackageProblem
from backend.app.workflows.native import packages as host_packages

VECTOR = json.loads(r"""{
  "source": "---\r\nname: sample\r\ndescription: Test edits.\r\n---\r\nCafé 🟢 draft.\r\n",
  "originalFileSha256": "861cd540ed5e56f29e6aa517e199c3a9c3fa6a03f98f10a769d6badf275f8422",
  "startByte": 61,
  "endByte": 66,
  "expected": "draft",
  "replacement": "final",
  "editedFileSha256": "1adc2b4d1b2525b75dfc298e4ff20c377034da14135e6f477685f121396a8357"
}""")
SOURCE = VECTOR["source"].encode("utf-8")
EDIT = {"op": "edit", "path": "SKILL.md", "edits": [{"start": VECTOR["startByte"], "end": VECTOR["endByte"],
                                                      "expected": VECTOR["expected"], "replacement": VECTOR["replacement"]}]}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_sample(parent: Path) -> Path:
    """§3: package `sample`, SKILL.md = the UTF-8 bytes of `source`, assets/x.bin = 00 ff, both not executable."""
    root = parent / "sample"
    (root / "assets").mkdir(parents=True)
    (root / "SKILL.md").write_bytes(SOURCE)
    (root / "assets" / "x.bin").write_bytes(b"\x00\xff")
    os.chmod(root / "SKILL.md", 0o644)
    os.chmod(root / "assets" / "x.bin", 0o644)
    return root


def listing(root: Path) -> list[tuple[str, bytes, bool]]:
    """Every relative path, raw byte and executable flag of a package on disk."""
    return sorted((p.relative_to(root).as_posix(), p.read_bytes(), bool(p.stat().st_mode & 0o111))
                  for p in root.rglob("*") if p.is_file())


def zip_listing(path: Path) -> tuple[str, list[tuple[str, bytes, bool]]]:
    with zipfile.ZipFile(path) as zf:
        infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
        roots = {i.filename.split("/", 1)[0] for i in infos}
        assert len(roots) == 1
        return roots.pop(), sorted((i.filename.split("/", 1)[1], zf.read(i), bool((i.external_attr >> 16) & 0o111)) for i in infos)


@pytest.fixture
def store(tmp_path) -> DraftStore:
    return DraftStore(tmp_path / "state" / "skill-packages")


@pytest.fixture
def sample(tmp_path) -> Path:
    return make_sample(tmp_path / "src")


def checked_export(store: DraftStore, draft: dict, fmt: str, target: Path) -> dict:
    c = store.check(draft["id"], draft["snapshot"])
    assert c["ok"], c["errors"]
    return store.export(draft["id"], draft["snapshot"], fmt, str(target))


# =========================================================================== the fixture itself
def test_the_vector_is_what_the_brief_says():
    assert len(SOURCE) == 69 and sha(SOURCE) == VECTOR["originalFileSha256"]
    assert SOURCE[61:66] == b"draft"
    edited = SOURCE[:61] + b"final" + SOURCE[66:]
    assert len(edited) == 69 and sha(edited) == VECTOR["editedFileSha256"]


def test_the_snapshot_identity_is_the_host_loaders(store, sample):
    d = store.import_path(str(sample))
    assert d["tree"]["identity"] == host_packages.identity(sample)
    assert d["snapshot"] == host_packages.identity(sample)["digest"].split(":")[1]


# =========================================================================== §3.1  E01: the no-edit round trip
@pytest.mark.parametrize("fmt", ["directory", "zip"])
def test_no_edit_round_trip_keeps_every_path_byte_and_mode(store, sample, tmp_path, fmt):
    d = store.import_path(str(sample))
    assert d["origin"]["kind"] == "import" and d["changed"] is False and d["diff"]["files"] == []
    out = tmp_path / "out"
    out.mkdir()
    if fmt == "directory":
        r = checked_export(store, d, "directory", out)
        assert r["target"] == str(out / "sample")
        assert listing(out / "sample") == listing(sample)
        again = store.import_path(str(out / "sample"))
    else:
        checked_export(store, d, "zip", out / "sample.zip")
        assert zip_listing(out / "sample.zip") == ("sample", listing(sample))
        again = store.import_path(str(out / "sample.zip"))
    assert again["id"] != d["id"] and again["snapshot"] == d["snapshot"] and again["name"] == "sample"
    assert [(e["path"], e["bytes"], e["sha256"], e["executable"]) for e in again["tree"]["entries"]] == [
        ("SKILL.md", 69, VECTOR["originalFileSha256"], False), ("assets/x.bin", 2, sha(b"\x00\xff"), False)]
    assert listing(sample) == [("SKILL.md", SOURCE, False), ("assets/x.bin", b"\x00\xff", False)]  # the origin is untouched


def test_archive_ignores_timestamps_and_compression(store, sample, tmp_path):
    """The same package stored (not deflated) with other timestamps imports as the same snapshot."""
    z = tmp_path / "other.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:
        for rel, data, exe in listing(sample):
            info = zipfile.ZipInfo(f"sample/{rel}", date_time=(2031, 5, 6, 7, 8, 10))
            info.create_system = 3
            info.external_attr = (0o100755 if exe else 0o100644) << 16
            zf.writestr(info, data)
    assert store.import_path(str(z))["snapshot"] == store.import_path(str(sample))["snapshot"]


# =========================================================================== §3.2  E01 / E25: the one-range edit
def test_edit_one_byte_range_save_reopen_diff_and_export(store, sample, tmp_path):
    d = store.import_path(str(sample))
    w = store.working(d["id"], None, [EDIT], "SKILL.md")
    assert w["dirty"] and w["file"]["sha256"] == VECTOR["editedFileSha256"] and w["file"]["bytes"] == 69
    assert store.get(d["id"])["snapshot"] == d["snapshot"]  # the working tree is not a save
    saved = store.save(d["id"], d["token"], [EDIT])
    assert saved["unchanged"] is False and saved["token"] != d["token"] and saved["snapshot"] != d["snapshot"]

    reopened = DraftStore(store.root).get(d["id"])  # "close, reopen": a new store over the same folder
    by = {e["path"]: e for e in reopened["tree"]["entries"]}
    assert by["SKILL.md"]["sha256"] == VECTOR["editedFileSha256"] and by["SKILL.md"]["bytes"] == 69
    assert by["assets/x.bin"] == {"path": "assets/x.bin", "sha256": sha(b"\x00\xff"), "bytes": 2, "executable": False}
    after = store.read_bytes(d["id"], "SKILL.md")
    assert after[:61] == SOURCE[:61] and after[61:66] == b"final" and after[66:] == SOURCE[66:]
    assert after.count(b"\r\n") == 5 and "é 🟢".encode() in after

    assert [f["path"] for f in reopened["diff"]["files"]] == ["SKILL.md"]
    f = reopened["diff"]["files"][0]
    assert f["status"] == "modified" and f["binary"] is False and f["mode"] is False
    rows = [(r["op"], r["text"]) for h in f["hunks"] for r in h["lines"] if r["op"] != " "]
    assert rows == [("-", "Café 🟢 draft.\r\n"), ("+", "Café 🟢 final.\r\n")]
    assert reopened["originTree"]["snapshot"] == d["snapshot"]
    assert store.file(d["id"], "SKILL.md", origin=True)["sha256"] == VECTOR["originalFileSha256"]

    out = tmp_path / "out"
    out.mkdir()
    checked_export(store, reopened, "zip", out / "edited.zip")
    back = store.import_path(str(out / "edited.zip"))
    assert back["snapshot"] == reopened["snapshot"]
    assert sha((sample / "SKILL.md").read_bytes()) == VECTOR["originalFileSha256"]  # the original still has its hash
    assert store.file(d["id"], "SKILL.md", snapshot=d["snapshot"])["sha256"] == VECTOR["originalFileSha256"]


@pytest.mark.parametrize("edits, code", [
    ([{"start": 61, "end": 66, "expected": "final", "replacement": "x"}], "edit_stale"),
    ([{"start": 61, "end": 70, "replacement": "x"}], "edit_out_of_range"),
    ([{"start": 66, "end": 61, "replacement": "x"}], "edit_out_of_range"),
    ([{"start": 53, "end": 54, "replacement": "e"}], "edit_splits_character"),   # inside é (bytes 52–53)
    ([{"start": 56, "end": 58, "replacement": "x"}], "edit_splits_character"),   # inside 🟢 (bytes 55–58)
    ([{"start": 61, "end": 66, "replacement": "a"}, {"start": 64, "end": 68, "replacement": "b"}], "edit_overlap"),
    ([{"start": True, "end": 2, "replacement": "a"}], "edit_out_of_range"),
    ([], "bad_operation"),
])
def test_a_rejected_edit_changes_no_file(store, sample, edits, code):
    d = store.import_path(str(sample))
    before = sorted(p.name for p in (store.root / d["id"] / "blobs").iterdir())
    with pytest.raises(PackageProblem) as e:
        store.save(d["id"], d["token"], [{"op": "edit", "path": "SKILL.md", "edits": edits}])
    assert e.value.code == code
    now = store.get(d["id"])
    assert now["snapshot"] == d["snapshot"] and now["token"] == d["token"]
    assert sorted(p.name for p in (store.root / d["id"] / "blobs").iterdir()) == before


def test_a_no_op_edit_changes_no_file(store, sample):
    d = store.import_path(str(sample))
    r = store.save(d["id"], d["token"], [{"op": "edit", "path": "SKILL.md", "edits": [{"start": 61, "end": 66, "replacement": "draft"}]}])
    assert r["unchanged"] is True and r["token"] == d["token"] and r["snapshot"] == d["snapshot"]
    assert len(list((store.root / d["id"] / "snapshots").iterdir())) == 1


def test_edit_against_another_file_version_is_stale(store, sample):
    d = store.import_path(str(sample))
    with pytest.raises(PackageProblem) as e:
        store.working(d["id"], None, [{**EDIT, "sha256": "0" * 64}])
    assert e.value.code == "edit_stale"


# =========================================================================== §3.3  E05: one byte, one mode
def test_one_binary_byte_and_one_mode_each_invalidate_the_check(store, sample, tmp_path):
    base = store.import_path(str(sample))
    check0 = store.check(base["id"])
    assert check0["ok"] and check0["snapshot"] == base["snapshot"] and check0["current"]

    # each draft is checked first, then changed by one byte or one mode bit: the check is not the new snapshot's
    one = store.import_path(str(sample))
    two = store.import_path(str(sample))
    for d in (one, two):
        c = store.check(d["id"], d["snapshot"])
        assert c["ok"] and c["current"] and c["snapshot"] == d["snapshot"]
        store.export(d["id"], d["snapshot"], "zip", str(tmp_path / f"{d['id']}.zip"))  # the checked snapshot exports
    r1 = store.save(one["id"], one["token"], [{"op": "edit", "path": "assets/x.bin", "edits": [
        {"start": 1, "end": 2, "replacementBase64": base64.b64encode(b"\xfe").decode()}]}])
    r2 = store.save(two["id"], two["token"], [{"op": "mode", "path": "assets/x.bin", "executable": True}])

    for r, d in ((r1, one), (r2, two)):
        assert r["snapshot"] != d["snapshot"] and r["check"] is None  # the earlier check is not this snapshot's
        assert [s["checked"] for s in r["snapshots"] if s["snapshot"] == d["snapshot"]] == [True]  # still its own
        assert [s for s in r["snapshots"] if s["head"]][0]["checked"] is False
        with pytest.raises(PackageProblem) as e:
            store.export(d["id"], r["snapshot"], "zip", str(tmp_path / "x.zip"))
        assert e.value.code == "not_checked" and not (tmp_path / "x.zip").exists()
    assert r1["snapshot"] != r2["snapshot"]
    assert store.read_bytes(one["id"], "assets/x.bin") == b"\x00\xfe" and store.read_bytes(one["id"], "SKILL.md") == SOURCE
    assert [f for f in r1["diff"]["files"]] and r1["diff"]["files"][0] | {"old": 0, "new": 0} == {
        "path": "assets/x.bin", "status": "modified", "old": 0, "new": 0, "mode": False, "content": True, "binary": True, "hunks": []}
    f2 = r2["diff"]["files"][0]
    assert (f2["path"], f2["status"], f2["mode"], f2["content"]) == ("assets/x.bin", "modified", True, False)

    # the mode survives an actual re-import over both transports
    out = tmp_path / "out"
    out.mkdir()
    checked_export(store, r2, "zip", out / "mode.zip")
    checked_export(store, r2, "directory", out)
    assert stat.S_IMODE((out / "sample" / "assets" / "x.bin").stat().st_mode) & 0o111
    assert not stat.S_IMODE((out / "sample" / "SKILL.md").stat().st_mode) & 0o111
    for src in (out / "mode.zip", out / "sample"):
        back = store.import_path(str(src))
        assert back["snapshot"] == r2["snapshot"]
        assert {e["path"]: e["executable"] for e in back["tree"]["entries"]} == {"SKILL.md": False, "assets/x.bin": True}
    # a check that arrives late belongs to the snapshot it tested, not to the head
    late = store.check(two["id"], two["snapshot"])
    assert late["snapshot"] == two["snapshot"] and late["current"] is False
    assert store.get(two["id"])["check"]["snapshot"] == r2["snapshot"]  # the head keeps its own result
    assert store.get(one["id"])["check"] is None


# =========================================================================== §3.4  E02: invalid drafts
def test_broken_yaml_and_missing_link_are_saved_reopened_and_repaired_in_sequence(store, sample, tmp_path):
    d = store.import_path(str(sample))
    # break the YAML (drop the colon of `name: sample`) and add a link to a file the package does not have
    brk = {"op": "edit", "path": "SKILL.md", "edits": [
        {"start": 9, "end": 11, "expected": ": ", "replacement": " "},
        {"start": 69, "end": 69, "replacement": "See [the guide](references/guide.md).\r\n"}]}
    s1 = store.save(d["id"], d["token"], [brk])
    again = DraftStore(store.root).get(d["id"])
    codes = {(x["code"], x["file"], x["line"]) for x in again["diagnostics"] if x["severity"] == "error"}
    assert ("yaml_invalid", "SKILL.md", 3) in codes or ("yaml_invalid", "SKILL.md", 2) in codes
    assert ("broken_link", "SKILL.md", 6) in codes
    c1 = store.check(d["id"])
    assert c1["ok"] is False and {e["code"] for e in c1["errors"]} == {"yaml_invalid", "broken_link"}
    assert all(e["repair"] for e in c1["errors"])
    with pytest.raises(PackageProblem) as e:
        store.export(d["id"], s1["snapshot"], "zip", str(tmp_path / "bad.zip"))
    assert e.value.code == "check_failed" and not (tmp_path / "bad.zip").exists()

    # repair the YAML only: the link still blocks the export
    s2 = store.save(d["id"], s1["token"], [{"op": "edit", "path": "SKILL.md", "edits": [
        {"start": 9, "end": 10, "expected": " ", "replacement": ": "}]}])
    c2 = store.check(d["id"])
    assert [(e["code"], e["line"]) for e in c2["errors"]] == [("broken_link", 6)]
    with pytest.raises(PackageProblem):
        store.export(d["id"], s2["snapshot"], "zip", str(tmp_path / "bad.zip"))

    # repair the link by adding the file: unrelated bytes are as they were
    s3 = store.save(d["id"], s2["token"], [{"op": "create", "path": "references/guide.md", "content": "# Guide\n"}])
    assert store.read_bytes(d["id"], "SKILL.md")[:69] == SOURCE
    assert store.read_bytes(d["id"], "assets/x.bin") == b"\x00\xff"
    r = checked_export(store, s3, "zip", tmp_path / "good.zip")
    assert [f["path"] for f in r["files"]] == ["SKILL.md", "assets/x.bin", "references/guide.md"]
    assert store.import_path(str(tmp_path / "good.zip"))["snapshot"] == s3["snapshot"]


@pytest.mark.parametrize("text, codes", [
    ("no frontmatter\n", {"frontmatter_missing"}),
    ("---\nname: sample\ndescription: x\n", {"frontmatter_unterminated"}),
    ("---\nname: sample\nname: sample\ndescription: x\n---\n", {"yaml_duplicate_key"}),
    ("---\nname: Sample\ndescription: x\n---\n", {"name_invalid"}),
    ("---\nname: other\ndescription: x\n---\n", {"name_root_mismatch"}),
    ("---\nname: sample\n---\n", {"description_missing"}),
    ("---\nname: sample\ndescription: ''\n---\n", {"description_invalid"}),
    ("---\nname: sample\ndescription: x\nmetadata: [1]\n---\n", {"metadata_invalid"}),
    ("---\nname: sample\ndescription: x\n---\n[up](../secret.md)\n", {"unsafe_link"}),
    ("---\nname: sample\ndescription: x\n---\n![a](/etc/passwd)\n", {"unsafe_link"}),
    ("---\nname: sample\ndescription: x\n---\n[ref]: missing/file.txt\n", {"broken_link"}),
])
def test_blocking_diagnostics(store, text, codes):
    d = store.import_files("sample", [("SKILL.md", text.encode(), False)], {"kind": "import"})
    errors = {x["code"] for x in d["diagnostics"] if x["severity"] == "error"}
    assert errors == codes
    assert all(x["repair"] for x in d["diagnostics"])


def test_links_that_are_not_checked_and_advice_that_does_not_block(store):
    text = ("---\nname: sample\ndescription: x\nx-vendor: kept\n---\n"
            "[web](https://example.com/a.md) [mail](mailto:a@b.c) [top](#top) [ok](assets/x.bin) [dir](assets/)\n"
            "`[code](nope.md)`\n```md\n[fenced](missing.md)\n```\n~~~\n![img](gone.png)\n~~~\n")
    d = store.import_files("sample", [("SKILL.md", text.encode(), False), ("assets/x.bin", b"\x00", False), (".env", b"K=1\n", False)],
                           {"kind": "import"})
    assert [x for x in d["diagnostics"] if x["severity"] == "error"] == []
    assert {x["code"] for x in d["diagnostics"]} == {"unknown_key", "private_material"}
    assert store.check(d["id"])["ok"] is True
    assert b"x-vendor: kept" in store.read_bytes(d["id"], "SKILL.md")
    assert [(r["target"], r["exists"]) for r in d["references"]] == [("assets/x.bin", True), ("assets/", True)]


def test_missing_skill_md_can_be_saved_but_not_exported(store, tmp_path):
    d = store.import_files("sample", [("notes.txt", b"x", False)], {"kind": "import"})
    assert [x["code"] for x in d["diagnostics"]] == ["skill_md_missing"]
    s = store.save(d["id"], d["token"], [{"op": "create", "path": "more.txt", "content": "y"}])
    assert store.check(d["id"])["ok"] is False
    with pytest.raises(PackageProblem) as e:
        store.export(d["id"], s["snapshot"], "directory", str(tmp_path))
    assert e.value.code == "check_failed" and not (tmp_path / "sample").exists()


# =========================================================================== §3.4  E03: conflicts and atomic saves
def test_two_saves_from_one_token_one_wins_and_the_other_keeps_its_buffer(store, sample):
    d = store.import_path(str(sample))
    mine = [{"op": "edit", "path": "SKILL.md", "edits": [{"start": 61, "end": 66, "replacement": "mine!"}]}]
    results: list = []
    gate = threading.Barrier(2)

    def go(ops):
        gate.wait()
        try:
            results.append(store.save(d["id"], d["token"], ops))
        except PackageProblem as exc:
            results.append(exc)

    ts = [threading.Thread(target=go, args=(ops,)) for ops in ([EDIT], mine)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    won = [r for r in results if isinstance(r, dict)]
    lost = [r for r in results if isinstance(r, PackageProblem)]
    assert len(won) == 1 and len(lost) == 1 and lost[0].code == "draft_conflict" and lost[0].status == 409
    now = store.get(d["id"])
    assert lost[0].details["snapshot"] == now["snapshot"] == won[0]["snapshot"] and lost[0].details["token"] == now["token"]
    assert len(list((store.root / d["id"] / "snapshots").iterdir())) == 2  # the origin's and the winner's: nothing of the loser

    # the loser's operations are still the author's: they can be saved as a separate draft from the base they edited
    loser_ops = mine if store.read_bytes(d["id"], "SKILL.md")[61:66] == b"final" else [EDIT]
    fork = store.fork(d["id"], d["snapshot"], loser_ops)
    assert fork["id"] != d["id"] and fork["originTree"]["snapshot"] == d["snapshot"]
    assert store.read_bytes(fork["id"], "SKILL.md")[61:66] == (b"mine!" if loser_ops is mine else b"final")
    assert store.get(d["id"])["snapshot"] == now["snapshot"]
    # a stale token never applies, even with an empty list
    with pytest.raises(PackageProblem):
        store.save(d["id"], d["token"], [])


@pytest.mark.parametrize("point, expect_new", [("blobs", False), ("manifest", False), ("switched", True)])
def test_interrupted_multi_file_save_recovers_the_whole_old_or_new_snapshot(store, sample, monkeypatch, point, expect_new):
    d = store.import_path(str(sample))
    ops = [EDIT, {"op": "create", "path": "references/a.md", "content": "a\n"}, {"op": "remove", "path": "assets/x.bin"}]

    def boom(name):
        if name == point:
            raise KeyboardInterrupt(name)  # the process dies here

    monkeypatch.setattr(sp, "_checkpoint", boom)
    with pytest.raises(KeyboardInterrupt):
        store.save(d["id"], d["token"], ops)
    monkeypatch.setattr(sp, "_checkpoint", lambda name: None)

    after = DraftStore(store.root).get(d["id"])  # restart
    paths = [e["path"] for e in after["tree"]["entries"]]
    if expect_new:
        assert paths == ["SKILL.md", "references/a.md"] and after["token"] != d["token"]
        assert sha(store.read_bytes(d["id"], "SKILL.md")) == VECTOR["editedFileSha256"]
    else:
        assert after["snapshot"] == d["snapshot"] and after["token"] == d["token"] and paths == ["SKILL.md", "assets/x.bin"]
        assert store.read_bytes(d["id"], "SKILL.md") == SOURCE
        # and the same save succeeds afterwards from the same token
        assert [e["path"] for e in store.save(d["id"], d["token"], ops)["tree"]["entries"]] == ["SKILL.md", "references/a.md"]


def test_a_failed_write_keeps_the_saved_version(store, sample, monkeypatch):
    d = store.import_path(str(sample))

    def full(path, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sp, "_write", full)
    with pytest.raises(OSError):
        store.save(d["id"], d["token"], [EDIT])
    monkeypatch.undo()
    assert store.get(d["id"])["snapshot"] == d["snapshot"] and store.get(d["id"])["token"] == d["token"]


def test_export_is_the_checked_snapshot_never_a_later_or_unchecked_one(store, sample, tmp_path):
    d = store.import_path(str(sample))
    store.check(d["id"], d["snapshot"])
    later = store.save(d["id"], d["token"], [EDIT])
    # exporting names a snapshot: the checked one exports its own bytes although the head moved on
    store.export(d["id"], d["snapshot"], "directory", str(tmp_path))
    assert (tmp_path / "sample" / "SKILL.md").read_bytes() == SOURCE
    with pytest.raises(PackageProblem) as e:
        store.export(d["id"], later["snapshot"], "zip", str(tmp_path / "later.zip"))
    assert e.value.code == "not_checked"
    with pytest.raises(PackageProblem) as e:
        store.export(d["id"], "f" * 64, "zip", str(tmp_path / "none.zip"))
    assert e.value.code == "no_such_snapshot"


def test_export_never_overwrites_the_origin_or_an_existing_target(store, sample, tmp_path):
    d = store.import_path(str(sample))
    store.check(d["id"])
    for fmt, target in (("directory", sample.parent), ("zip", sample / "SKILL.md")):
        with pytest.raises(PackageProblem) as e:
            store.export(d["id"], d["snapshot"], fmt, str(target))
        assert e.value.code == "target_exists"
    with pytest.raises(PackageProblem) as e:
        store.export(d["id"], d["snapshot"], "directory", str(store.root))
    assert e.value.code == "bad_target"
    assert listing(sample) == [("SKILL.md", SOURCE, False), ("assets/x.bin", b"\x00\xff", False)]
    assert not [p for p in sample.parent.iterdir() if p.name != "sample"]  # no temporary export left behind


# =========================================================================== §3.5  New, rename, removal, undo
def test_new_rename_remove_and_recover(store, tmp_path):
    with pytest.raises(PackageProblem) as e:
        store.new("Not Portable", "x")
    assert e.value.code == "name_invalid"
    d = store.new("my-skill", "Does one thing: well.")
    assert d["origin"]["kind"] == "new" and d["origin"]["empty"] is True and d["originTree"]["entries"] == []
    assert [e["path"] for e in d["tree"]["entries"]] == ["SKILL.md"] and d["diagnostics"] == []
    assert [(f["path"], f["status"]) for f in d["diff"]["files"]] == [("SKILL.md", "added")]
    assert store.read_bytes(d["id"], "SKILL.md").startswith(b"---\nname: my-skill\ndescription: \"Does one thing: well.\"\n---\n")

    ops = [{"op": "create", "path": "references/guide.md", "content": "# Guide\n"},
           {"op": "create", "path": "scripts/run.sh", "content": "#!/bin/sh\necho hi\n", "executable": True},
           {"op": "edit", "path": "SKILL.md", "edits": [{"start": store.file(d["id"], "SKILL.md")["bytes"], "end": store.file(d["id"], "SKILL.md")["bytes"],
                                                          "replacement": "Read [the guide](references/guide.md).\n"}]}]
    w = store.working(d["id"], None, ops)
    assert [r["path"] for r in w["references"]] == ["references/guide.md"] and w["references"][0]["exists"]
    # a rename shows what it breaks and rewrites nothing
    moved = store.working(d["id"], None, ops + [{"op": "rename", "from": "references", "to": "docs"}])
    assert [e["path"] for e in moved["tree"]["entries"]] == ["SKILL.md", "docs/guide.md", "scripts/run.sh"]
    assert [(x["code"], x["line"]) for x in moved["diagnostics"] if x["severity"] == "error"] == [("broken_link", 8)]
    assert b"references/guide.md" not in store.read_bytes(d["id"], "SKILL.md")  # unsaved: the head has no link yet
    assert "references/guide.md" in store.working(d["id"], None, ops + [{"op": "rename", "from": "references", "to": "docs"}], "SKILL.md")["file"]["text"]
    # undo = the same list without its last operation
    assert store.working(d["id"], None, ops)["tree"]["snapshot"] == w["tree"]["snapshot"]

    s1 = store.save(d["id"], d["token"], ops)
    s2 = store.save(d["id"], s1["token"], [{"op": "remove", "path": "references/guide.md"}, {"op": "root", "name": "renamed-skill"}])
    assert [e["path"] for e in s2["tree"]["entries"]] == ["SKILL.md", "scripts/run.sh"] and s2["name"] == "renamed-skill"
    assert {x["code"] for x in s2["diagnostics"] if x["severity"] == "error"} == {"name_root_mismatch", "broken_link"}
    # a removed file comes back from the saved version it was in (the draft keeps every saved version)
    old = store.file(d["id"], "references/guide.md", snapshot=s1["snapshot"])
    s3 = store.save(d["id"], s2["token"], [{"op": "create", "path": "references/guide.md", "content": old["text"]},
                                           {"op": "root", "name": "my-skill"}])
    assert s3["snapshot"] == s1["snapshot"] and s3["diagnostics"] == []
    assert {e["path"]: e["executable"] for e in s3["tree"]["entries"]}["scripts/run.sh"] is True

    for bad, code in (({"op": "rename", "from": "SKILL.md", "to": "../SKILL.md"}, "unsafe_path"),
                      ({"op": "rename", "from": "SKILL.md", "to": "scripts/run.sh"}, "path_collision"),
                      ({"op": "create", "path": "skill.md", "content": ""}, "path_collision"),
                      ({"op": "create", "path": "scripts", "content": ""}, "path_collision"),
                      ({"op": "create", "path": "SKILL.md/x", "content": ""}, "path_collision"),
                      ({"op": "create", "path": "/abs", "content": ""}, "unsafe_path"),
                      ({"op": "create", "path": "a\\b", "content": ""}, "unsafe_path"),
                      ({"op": "remove", "path": "nope"}, "no_such_file"),
                      ({"op": "root", "name": "a/b"}, "unsafe_path"),
                      ({"op": "chmod"}, "bad_operation")):
        with pytest.raises(PackageProblem) as e:
            store.save(d["id"], s3["token"], [bad])
        assert e.value.code == code, bad
    assert store.get(d["id"])["snapshot"] == s3["snapshot"]


def test_restore_brings_the_origins_file_back_after_save_and_reopen(store, sample):
    d = store.import_path(str(sample))
    s1 = store.save(d["id"], d["token"], [{"op": "remove", "path": "assets/x.bin"}, EDIT])
    assert [(f["path"], f["status"]) for f in s1["diff"]["files"]] == [("SKILL.md", "modified"), ("assets/x.bin", "removed")]
    s2 = DraftStore(store.root).save(d["id"], s1["token"], [{"op": "restore", "path": "assets/x.bin"}, {"op": "restore", "path": "SKILL.md"}])
    assert s2["snapshot"] == d["snapshot"] and s2["diff"]["files"] == [] and s2["changed"] is False


# =========================================================================== §3.5  E04: unsafe imports stay inert
def _zip(entries: list[tuple[str, bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = mode << 16
            zf.writestr(info, data)
    return buf.getvalue()


OK_MD = b"---\nname: sample\ndescription: x\n---\n"


@pytest.mark.parametrize("entries, code", [
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample/../../escaped.txt", b"x", 0o100644)], "unsafe_path"),
    ([("../escaped.txt", b"x", 0o100644)], "unsafe_path"),
    ([("/abs/escaped.txt", b"x", 0o100644)], "unsafe_path"),
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample\\..\\escaped.txt", b"x", 0o100644)], "unsafe_path"),
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample/link", b"/etc/passwd", 0o120777)], "unsafe_link"),
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample/SKILL.md", b"two", 0o100644)], "path_collision"),
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample/skill.MD", b"two", 0o100644)], "path_collision"),
    ([("sample/a", b"file", 0o100644), ("sample/a/b", b"x", 0o100644)], "path_collision"),
    ([("sample/SKILL.md", OK_MD, 0o100644), ("sample/fifo", b"", 0o010644)], "unsupported_entry"),
    ([("one/SKILL.md", OK_MD, 0o100644), ("two/SKILL.md", OK_MD, 0o100644)], "unsupported_entry"),
])
def test_unsafe_archives_are_rejected_before_anything_is_written(store, sample, tmp_path, entries, code):
    existing = store.import_path(str(sample))
    edited = store.save(existing["id"], existing["token"], [EDIT])
    z = tmp_path / "work" / "evil.zip"
    z.parent.mkdir()
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns about the duplicate name it is asked to write
        z.write_bytes(_zip(entries))
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    with pytest.raises(PackageProblem) as e:
        store.import_path(str(z))
    assert e.value.code == code
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before  # no file anywhere: no draft, nothing escaped
    now = store.get(existing["id"])
    assert now["snapshot"] == edited["snapshot"] and [d["id"] for d in store.list()] == [existing["id"]]


def test_archive_limits_are_enforced_on_real_sizes(tmp_path):
    small = DraftStore(tmp_path / "s", max_files=3, max_bytes=1000)
    with pytest.raises(PackageProblem) as e:
        small.import_archive("a.zip", _zip([(f"sample/f{i}", b"x", 0o100644) for i in range(4)]))
    assert e.value.code == "package_too_large"
    with pytest.raises(PackageProblem) as e:
        small.import_archive("a.zip", _zip([("sample/SKILL.md", b"0" * 5000, 0o100644)]))
    assert e.value.code == "package_too_large"
    d = small.import_archive("a.zip", _zip([("sample/SKILL.md", OK_MD, 0o100644)]))
    with pytest.raises(PackageProblem) as e:
        small.save(d["id"], d["token"], [{"op": "create", "path": "big", "content": "0" * 2000}])
    assert e.value.code == "package_too_large"
    assert not small.root.exists() or [p.name for p in small.root.iterdir()] == [d["id"]]


def test_directory_import_refuses_links_and_special_files(store, sample, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET")
    (sample / "leak.md").symlink_to(secret)
    with pytest.raises(PackageProblem) as e:
        store.import_path(str(sample))
    assert e.value.code == "unsafe_link" and "TOP SECRET" not in str(e.value)
    (sample / "leak.md").unlink()
    (sample / "dir").symlink_to(tmp_path)
    with pytest.raises(PackageProblem) as e:
        store.import_path(str(sample))
    assert e.value.code == "unsafe_link"
    (sample / "dir").unlink()
    os.mkfifo(sample / "pipe")
    with pytest.raises(PackageProblem) as e:
        store.import_path(str(sample))
    assert e.value.code == "unsupported_entry"
    assert store.list() == []


def test_archive_without_unix_modes_says_the_flags_are_unknown(store):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("sample/SKILL.md")
        info.create_system = 0  # an archive made without Unix attributes
        zf.writestr(info, OK_MD)
    d = store.import_archive("sample.zip", buf.getvalue())
    assert d["origin"]["notes"] and "executable flags are unknown" in d["origin"]["notes"][0]
    assert d["tree"]["entries"][0]["executable"] is False


def test_scripts_and_remote_resources_stay_inert(store, tmp_path, monkeypatch):
    """A package with an executable script and remote references is imported, viewed, diffed, checked and exported
    without one process started or one socket opened."""
    marker = tmp_path / "ran"
    md = (b"---\nname: sample\ndescription: x\n---\n"
          b"![pixel](https://tracker.invalid/p.png)\n<script>fetch('https://tracker.invalid/x')</script>\n"
          b"<img src=\"https://tracker.invalid/i.png\" onerror=\"alert(1)\">\n[run](scripts/run.sh)\n")
    script = f"#!/bin/sh\ntouch {marker}\n".encode()

    def no_process(*a, **k):
        raise AssertionError("a process was started")

    def no_network(*a, **k):
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(subprocess, "Popen", no_process)
    monkeypatch.setattr(os, "system", no_process)
    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)

    d = store.import_archive("sample.zip", _zip([("sample/SKILL.md", md, 0o100644), ("sample/scripts/run.sh", script, 0o100755)]))
    w = store.working(d["id"], None, [{"op": "edit", "path": "scripts/run.sh", "edits": [{"start": 0, "end": 0, "replacement": "# x\n"}]}], "SKILL.md")
    assert w["file"]["text"] == md.decode() and w["diagnostics"] == []
    s = store.save(d["id"], d["token"], [{"op": "mode", "path": "scripts/run.sh", "executable": False}])
    assert store.check(d["id"])["ok"]
    store.export(d["id"], s["snapshot"], "directory", str(tmp_path))
    store.export(d["id"], s["snapshot"], "zip", str(tmp_path / "s.zip"))
    assert (tmp_path / "sample" / "SKILL.md").read_bytes() == md
    assert not marker.exists()


# =========================================================================== the API
@pytest.fixture
async def api(tmp_path, settings):
    from tests.backend.conftest import Api
    import httpx
    from backend.app.main import create_app

    app = create_app(settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        a = Api(c)
        assert (await a.login()).status_code == 200
        yield a


async def test_api_cycle_conflict_keeps_the_buffer_and_download_is_the_checked_snapshot(api, sample, tmp_path):
    r = await api.post("/api/v1/skill-packages/drafts", json={"kind": "import", "path": str(sample)})
    assert r.status_code == 201, r.text
    d = r.json()
    base = f"/api/v1/skill-packages/drafts/{d['id']}"
    r = await api.post(f"{base}/working", json={"ops": [EDIT], "file": "SKILL.md"})
    assert r.status_code == 200 and r.json()["file"]["text"] == VECTOR["source"].replace("draft", "final")
    r = await api.post(f"{base}/save", json={"token": d["token"], "ops": [EDIT]})
    assert r.status_code == 200 and r.json()["snapshot"] != d["snapshot"]
    saved = r.json()
    r = await api.post(f"{base}/save", json={"token": d["token"], "ops": [{"op": "remove", "path": "assets/x.bin"}]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "draft_conflict"
    assert r.json()["error"]["details"]["snapshot"] == saved["snapshot"]  # the newer saved content to show
    r = await api.post(f"{base}/fork", json={"base": d["snapshot"], "ops": [{"op": "remove", "path": "assets/x.bin"}]})
    assert r.status_code == 201 and [e["path"] for e in r.json()["tree"]["entries"]] == ["SKILL.md"]

    r = await api.get(f"{base}/archive", params={"snapshot": saved["snapshot"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_checked"
    r = await api.post(f"{base}/check", json={})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["snapshot"] == saved["snapshot"]
    r = await api.get(f"{base}/archive", params={"snapshot": saved["snapshot"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    (tmp_path / "dl.zip").write_bytes(r.content)
    root, files = zip_listing(tmp_path / "dl.zip")
    assert root == "sample" and sha(dict((p, b) for p, b, _ in files)["SKILL.md"]) == VECTOR["editedFileSha256"]

    r = await api.post("/api/v1/skill-packages/drafts", json={"kind": "archive", "name": "dl.zip", "base64": base64.b64encode(r.content).decode()})
    assert r.status_code == 201 and r.json()["snapshot"] == saved["snapshot"]
    r = await api.get(f"{base}/file", params={"path": "../x"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsafe_path"
    r = await api.get("/api/v1/skill-packages/drafts/zzzzzzzz")
    assert r.status_code == 404
    assert len((await api.get("/api/v1/skill-packages/drafts")).json()["drafts"]) == 3
    assert (await api.delete(base)).status_code == 200
    assert (await api.get(base)).status_code == 404


async def test_api_mutations_need_the_csrf_token(api, sample):
    r = await api.c.post("/api/v1/skill-packages/drafts", json={"kind": "import", "path": str(sample)})
    assert r.status_code in (401, 403)
