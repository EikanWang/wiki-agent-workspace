"""Agent Studio store and component records (MS1 A01, K02): stale writers, immutable inputs and revisions,
cross-project references, identical content by digest, re-initialization of a populated store, and the Skill byte
vector (modules/03-Skills.md §3, E25) through a Studio Skill draft."""
import base64
import hashlib
import sqlite3

import pytest

from backend.app.errors import ApiError
from backend.app.studio import host as hostmod, release, runs, service, store
from studio_support import Studio, s1_graph

SOURCE = "---\r\nname: sample\r\ndescription: Test edits.\r\n---\r\nCafé 🟢 draft.\r\n".encode()
ORIGINAL = "861cd540ed5e56f29e6aa517e199c3a9c3fa6a03f98f10a769d6badf275f8422"
EDITED = "1adc2b4d1b2525b75dfc298e4ff20c377034da14135e6f477685f121396a8357"


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


def point(fields):
    return {"type": {"kind": "record", "fields": [{"id": f, "type": {"ref": "Integer"}, "required": True,
                                                    "nullable": False, "visibility": "public"} for f in fields]}}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.mark.parametrize("name,expected", [
    ("HTML", "<pre>A &amp; &lt;b&gt;</pre>"), ("Markdown", "A & <b>"),
    ("XML", "<text>A &amp; &lt;b&gt;</text>"), ("JSON", '{"text": "A & <b>"}'),
])
def test_document_end_runs_on_text_and_remains_a_discussion_choice(st, name, expected):
    from backend.app.studio import discussions
    from backend.app.studio.impls.core import document_answer

    body = {"schemaVersion": 4, "registry": "studio@1", "entry": "End", "returns": ["completed"],
            "data": {"question": {"type": "Text", "input": "question"}, "text_3": {"type": name}},
            "nodes": {"End": {"kind": "end", "handler": f"core.document-{name.lower()}-end@1",
                              "in": {"text": "question"}, "out": {"text": "text_3"}}}}
    rev = st.component("workflow", "Answer", body)["revision"]
    assert st.r(discussions.choices, "test")[0].revision == rev
    rid = st.launch(rev, {"question": st.input("question", "Text", "A & <b>")})
    doc = st.run(rid)["outputs"]["outputs"]["text"]
    assert doc["text"] == expected
    assert document_answer(doc) == "A & <b>"


def test_document_presets_keep_existing_project_types_and_release_ids(st, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(release, "DOCUMENT_FORMATS", {})
        custom = st.component("type", "JSON", point(["x"]))
        body = {"data": {"payload": {"type": "JSON", "input": "payload"}}}
        pins, _ = st.r(service.pins, st.project, "workflow", body)
        previous = st.r(release.collect, "workflow", body, pins).release
    assert st.r(service.pins, st.project, "workflow", body)[0] == [("type:JSON", custom["revision"])]
    assert st.r(release.collect, "workflow", body, pins).release == previous
    assert st.input("payload", "JSON", {"x": 3})
    assert st.input("page", "HTML", {"mediaType": "text/html", "text": "<p>Hello</p>"})
    body["data"]["page"] = {"type": "HTML", "input": "page"}
    assert st.r(release.collect, "workflow", body, pins).core_types["HTML"]["mediaType"] == "text/html"


def test_a01_stale_writer_immutable_records_cross_project_and_identical_digest(st):
    d = st.draft("type", "Point", point(["x"]))
    cur = st.r(service.get_draft, st.actor, d["draft"])
    st.save(d, point(["x", "y"]))
    # a writer that read the earlier generation is refused and changes nothing
    with pytest.raises(ApiError) as e:
        st.w(service.update_draft, st.actor, d["draft"], {"generation": cur["generation"], "body": point([]),
                                                           "layout": {}})
    assert e.value.status == 409 and e.value.code == "stale_generation"
    assert st.r(service.get_draft, st.actor, d["draft"])["body"] == point(["x", "y"])
    r1 = st.freeze(d)
    # the same content frozen again from a new draft reopens the same revision by its digest
    r2 = st.freeze(st.draft_from(r1["revision"]))
    assert (r2["revision"], r2["number"], r2["digest"], r2["created"]) == (r1["revision"], 1, r1["digest"], False)
    # a run input and a revision are immutable in the store itself
    ver = st.input("count", "Integer", 11)
    for sql in ("UPDATE input_version SET value='12'", "DELETE FROM input_version",
                "UPDATE revision SET note='x'", "DELETE FROM revision"):
        with pytest.raises(sqlite3.IntegrityError):
            st.w(lambda db, q=sql: db.execute(q))
    assert st.r(lambda db: db.execute("SELECT value FROM input_version WHERE ver_id=?", (ver,)).fetchone()[0]) == "11"
    # a component of another project cannot be referenced
    other = st.w(service.create_project, st.actor, "Other", "p-other")["project"]
    with pytest.raises(ApiError) as e:
        st.w(service.create_draft, st.actor, {"project": other, "fromRevision": r1["revision"], "requestId": "x-1"})
    assert e.value.code == "cross_project" and e.value.location == "fromRevision"
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "S1", s1_graph(a["agent"]["revision"])))
    foreign = {"count": st.input("count", "Integer", 11), "small": st.input("small", "Integer", 2),
               "large": st.input("large", "Integer", 4)}
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, st.actor, {"project": other, "revision": wf["revision"], "inputs": foreign,
                                        "requestId": "x-2"})
    assert (e.value.status, e.value.code, e.value.location) == (422, "invalid_revision", "revision")
    # nor a run input frozen in another project
    home, st.project = st.project, other
    elsewhere = st.input("count", "Integer", 11)
    st.project = home
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, st.actor, {"project": home, "revision": wf["revision"],
                                        "inputs": {**foreign, "count": elsewhere}, "requestId": "x-3"})
    assert (e.value.status, e.value.code, e.value.location) == (422, "unknown_input_version", "inputs.count")


def test_a01_a_populated_store_initializes_again_with_its_identity_and_content(st):
    a = st.take_agent()
    before = store.status(st.path)
    revs = st.r(lambda db: db.execute("SELECT rev_id, digest FROM revision ORDER BY rev_id").fetchall())
    hostmod.forget(st.path)  # the process stops; the operator runs init again on the populated store
    store.initialize(st.path)
    after = store.status(st.path)
    assert (after["store"], after["schema"]) == (before["store"], before["schema"])
    st.restart()
    assert st.r(lambda db: db.execute("SELECT rev_id, digest FROM revision ORDER BY rev_id").fetchall()) == revs
    assert st.r(service.get_revision, st.actor, a["agent"]["revision"])["number"] == 1


def test_k02_e25_the_byte_vector_through_a_studio_skill_draft(st):
    assert len(SOURCE) == 69 and sha(SOURCE) == ORIGINAL and SOURCE[61:66] == b"draft"
    files = {"SKILL.md": {"base64": base64.b64encode(SOURCE).decode()}, "assets/x.bin": {"base64": "AP8="}}
    r1 = st.component("skill", "Sample", {"root": "sample", "files": files})
    d = st.draft_from(r1["revision"])
    st.save(d, {"ops": [{"op": "edit", "path": "SKILL.md", "edits": [
        {"start": 61, "end": 66, "expected": "draft", "replacement": "final"}]}]})
    r2 = st.freeze(d)
    for rev, digest in ((r1, ORIGINAL), (r2, EDITED)):
        body = st.r(service.get_revision, st.actor, rev["revision"])["body"]
        md, asset = body["entries"]["SKILL.md"], body["entries"]["assets/x.bin"]
        assert (md["sha256"], md["bytes"], md["executable"]) == (digest, 69, False)
        assert (asset["sha256"], asset["bytes"], asset["executable"]) == (sha(b"\x00\xff"), 2, False)
        assert st.r(lambda db, h=md["sha256"]: service.get_blob(db, h)) == (
            SOURCE if digest == ORIGINAL else SOURCE[:61] + b"final" + SOURCE[66:])
    # the original pin still names the original bytes
    assert st.r(service.get_revision, st.actor, r1["revision"])["body"]["entries"]["SKILL.md"]["sha256"] == ORIGINAL
