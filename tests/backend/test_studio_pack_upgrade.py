"""Reinstalling a pack whose later build adds catalog types (the intake pack's MixedMessage, MixedMessageView,
MixedMessageHistory and MessageItem with `intake.open-mixed@1`): the releases of before keep their names, so a run
that waits across the reinstall and a restart continues, and an added type name that a project already owns is
refused before anything is installed."""
import asyncio
import datetime as dt
import json
import shutil

import pytest

from backend.app.errors import ApiError
from backend.app.studio import release, runs, service
from studio_support import Studio, approval_graph

ADDED_TYPES = ("MessageItem", "MixedMessage", "MixedMessageView", "MixedMessageHistory")
ADDED_DESCRIPTORS = ("intake.open-mixed@1",)


class Clock:
    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)


def previous_catalog(tmp_path):
    """The catalog directory of the build before: the intake pack without the added types and descriptor."""
    old = tmp_path / "catalog-before"
    shutil.copytree(service.CATALOG_DIR, old)
    data = json.loads((old / "intake.json").read_text(encoding="utf-8"))
    assert set(ADDED_TYPES) <= set(data["types"])
    for name in ADDED_TYPES:
        del data["types"][name]
    data["descriptors"] = [d for d in data["descriptors"] if d["ref"] not in ADDED_DESCRIPTORS]
    (old / "intake.json").write_text(json.dumps(data), encoding="utf-8")
    return old


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    s.clock = Clock()
    s.host.clock = s.clock
    yield s
    s.close()


def point():
    return {"type": {"kind": "record", "fields": [{"id": "x", "type": {"ref": "Integer"}, "required": True,
                                                    "nullable": False, "visibility": "public"}]}}


def test_a_waiting_run_of_before_continues_after_the_reinstall_and_a_restart(st, tmp_path, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(service, "CATALOG_DIR", previous_catalog(tmp_path))
        st.w(service.install_packs, st.actor, ["intake"])
        a = st.take_agent()
        wf = st.freeze(st.draft("workflow", "Review", approval_graph(a["agent"]["revision"])))
        ins = {"count": st.input("count", "Integer", 11), "small": st.input("small", "Integer", 2),
               "subject": st.input("subject", "Text", "ship it")}
        rid = st.launch(wf["revision"], ins)
        assert st.run(rid)["status"] == "waiting"
        old_release = st.r(lambda db: db.execute("SELECT release FROM release_build WHERE root_rev=?",
                                                 (wf["revision"],)).fetchone()[0])
    installed = st.w(service.install_packs, st.actor, ["intake"])["installed"]
    assert set(ADDED_TYPES) | set(ADDED_DESCRIPTORS) <= set(installed)
    assert "MixedMessage" in st.r(release.known_types)
    # the same revision realises the same release as before the reinstall, in this process and after a restart
    assert st.host.ensure_release(wf["revision"])[0] == old_release
    st.restart()
    st.host.clock = st.clock
    assert old_release in st.host.engine.releases
    assert st.host.ensure_release(wf["revision"])[0] == old_release
    w = st.run(rid)["waits"][0]
    res = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-1"}))
    assert res["status"] == "completed"
    assert len(st.host.world.sink.records([rid])) == 1
    # a new run of the same revision also launches on it
    again = st.launch(wf["revision"], ins)
    assert st.run(again)["status"] == "waiting"


def test_an_added_catalog_type_a_project_owns_is_refused_before_the_reinstall(st, tmp_path, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(service, "CATALOG_DIR", previous_catalog(tmp_path))
        st.w(service.install_packs, st.actor, ["intake"])
    st.component("type", "MixedMessageView", point())
    have = st.r(lambda db: db.execute("SELECT ref FROM capability ORDER BY ref").fetchall())
    with pytest.raises(ApiError) as e:
        st.w(service.install_packs, st.actor, ["intake"])
    assert (e.value.status, e.value.code) == (409, "type_name_conflict")
    assert "MixedMessageView" in str(e.value) and "Blank" in str(e.value)
    assert "separate store" in str(e.value) and "rename" not in str(e.value).lower()
    assert st.r(lambda db: db.execute("SELECT ref FROM capability ORDER BY ref").fetchall()) == have
    assert "MixedMessage" not in st.r(release.known_types)


def test_a_first_install_refuses_a_pack_type_a_project_owns(st):
    st.component("type", "MixedMessage", point())
    with pytest.raises(ApiError) as e:
        st.w(service.install_packs, st.actor, ["intake"])
    assert e.value.code == "type_name_conflict"
    assert st.r(lambda db: db.execute("SELECT count(*) FROM capability WHERE pack='intake'").fetchone()[0]) == 0
