"""Mixed run inputs (`studio/message_items.py`): the intake pack's MixedMessage, whose ordered `items` (UTF-8 documents
and pictures, any combination and repetition) are sent from the Interaction Panel (`message.items`, the text may then
be empty) or frozen for a standard launch; versioned with the message, replayed by its request key, its pictures kept
in the store's blobs in the freezing transaction, and delivered to a live Agent's CLI as its image attachments in item
order, only those of the run's own MixedMessage versions. UserMessage keeps its installed interface, and every other
record with an `items` field stays plain data."""
import asyncio
import copy
import hashlib
import io
import json

import pytest
from PIL import Image

from backend.app.errors import ApiError
from backend.app.studio import interaction, message_items, runs, service
from backend.app.workflows.native import hostmodel
from studio_support import Studio
from test_studio_intake import (ANSWER, COMPLETE, REQUEST, SKILL_FM, TEXT_IFACE, TEXT_SKILL, Lab, contract, prepare_graph,
                                text_graph)


def picture(fmt="PNG", color=(200, 30, 30), size=(3, 2)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def data_url(raw: bytes, media="image/png") -> str:
    import base64

    return f"data:{media};base64," + base64.b64encode(raw).decode()


RED, BLUE = picture(), picture(color=(10, 10, 220))
JPEG = picture("JPEG", (0, 160, 0))
JSON_DOC = '{"kernel": "K", "platforms": ["Windows", "Linux"], "nested": {"ok": true}}'
XML_DOC = '<?xml version="1.0"?><task><kernel>K</kernel><platform>Windows</platform></task>'


def mixed():
    """Every kind, a repeated picture and a repeated document, in a deliberate order."""
    return [{"name": "spec.json", "mediaType": "application/json", "text": JSON_DOC},
            {"name": "sketch.png", "mediaType": "image/png", "data_url": data_url(RED)},
            {"name": "task.xml", "mediaType": "application/xml", "text": XML_DOC},
            {"name": "notes.md", "mediaType": "text/markdown; charset=utf-8", "text": "# Notes\n内核 K 🙂"},
            {"name": "photo.jpg", "mediaType": "image/jpeg", "data_url": data_url(JPEG, "image/jpeg")},
            {"name": "sketch again.png", "mediaType": "image/png", "data_url": data_url(RED)},
            {"name": "spec.json", "mediaType": "application/json", "text": JSON_DOC},
            {"name": "", "mediaType": "image/png", "data_url": data_url(BLUE)}]


def frozen_mixed():
    sha = lambda raw: hashlib.sha256(raw).hexdigest()  # noqa: E731
    return [{"name": "spec.json", "mediaType": "application/json", "text": JSON_DOC},
            {"name": "sketch.png", "mediaType": "image/png", "sha256": sha(RED), "bytes": len(RED)},
            {"name": "task.xml", "mediaType": "application/xml", "text": XML_DOC},
            {"name": "notes.md", "mediaType": "text/markdown", "text": "# Notes\n内核 K 🙂"},
            {"name": "photo.jpg", "mediaType": "image/jpeg", "sha256": sha(JPEG), "bytes": len(JPEG)},
            {"name": "sketch again.png", "mediaType": "image/png", "sha256": sha(RED), "bytes": len(RED)},
            {"name": "spec.json", "mediaType": "application/json", "text": JSON_DOC},
            {"name": "image-8.png", "mediaType": "image/png", "sha256": sha(BLUE), "bytes": len(BLUE)}]


MIXED_IFACE = {"inputs": {"request": "MixedMessage"}, "outputs": {"text": "Text"}, "outcomes": {"done": ["text"]}}


def mixed_graph(agent_rev):
    """text_graph with a MixedMessage input."""
    g = text_graph(agent_rev)
    g["data"]["request"]["type"] = "MixedMessage"
    return g


def shot_type():
    """A project type whose items are MessageItems: plain data (only the catalog MixedMessage is a mixed message)."""
    return {"type": {"kind": "record", "fields": [
        {"id": "text", "type": {"ref": "Text"}, "required": True, "nullable": False, "visibility": "public"},
        {"id": "items", "type": {"kind": "list", "item": {"ref": "MessageItem"}}, "required": True,
         "nullable": False, "visibility": "public"}]}}


@pytest.fixture
def lab():
    s = Studio()
    s.new_project("Blank")
    try:
        yield Lab(s)
    finally:
        s.close()


@pytest.fixture
def texted(lab):
    a = lab.st.agent("Reply", MIXED_IFACE, TEXT_SKILL)
    return lab.st.freeze(lab.st.draft("workflow", "Direct mixed", mixed_graph(a["agent"]["revision"])))


def send(lab, rev, text, items, key=None):
    msg = {"text": text, "attachmentRefs": [], "contextRefs": [], **({"items": items} if items is not None else {})}
    body = {"target": "runtime", "project": lab.st.project, "revision": rev["revision"], "message": msg,
            "requestId": key or lab.st.key("msg")}
    res = interaction.send(lab.st.host, lab.st.actor, body)
    lab.drive(res["run"])
    return res


def blobs(lab, *raws):
    """Which of these pictures the store's blob table holds."""
    return [lab.count("blob", "digest=?", (hashlib.sha256(r).hexdigest(),)) for r in raws]


def test_a_message_of_mixed_items_is_frozen_in_order_and_reaches_the_agent(lab, texted):
    res = send(lab, texted, "Compare these.", mixed())
    iv = lab.version(res["inputVersion"])
    assert iv["type"] == "MixedMessage" and iv["origin"] == "message"
    assert iv["value"] == {"text": "Compare these.", "attachmentRefs": [], "contextRefs": [], "items": frozen_mixed()}
    assert iv["digest"] == res["digest"] and "data:image" not in json.dumps(iv["value"])
    assert blobs(lab, RED, JPEG, BLUE) == [1, 1, 1]  # each picture stored once, in the store itself
    assert not (lab.st.path.parent / (lab.st.path.name + ".inputs")).exists()  # no sidecar folder
    status, _, out = lab.result(res["run"])
    assert status == "completed" and out["text"] == "Received: Compare these."
    [seen] = lab.values(res["run"], "request")
    assert seen["items"] == frozen_mixed()
    tr = interaction.transcript(lab.st.host, lab.st.actor, res["run"])
    assert tr["items"][0]["items"] == frozen_mixed() and tr["items"][0]["text"] == "Compare these."


def test_items_alone_are_a_message_and_an_empty_one_is_not(lab, texted):
    only = send(lab, texted, "", [{"name": "a.png", "mediaType": "image/png", "data_url": data_url(BLUE)}])
    assert lab.result(only["run"])[0] == "completed"
    assert lab.version(only["inputVersion"])["value"]["text"] == ""
    docs = send(lab, texted, "  ", [{"name": "d.xml", "mediaType": "text/xml", "text": "<a/>"}] * 3)
    assert [i["text"] for i in lab.version(docs["inputVersion"])["value"]["items"]] == ["<a/>"] * 3
    plain = send(lab, texted, "Just text.", None)  # a MixedMessage of text alone: no items
    assert lab.version(plain["inputVersion"])["value"]["items"] == []
    before = (lab.count("run_meta"), lab.count("input_version"))
    for items in (None, []):
        with pytest.raises(ApiError) as e:
            send(lab, texted, " ", items)
        assert e.value.code == "empty_message"
    assert (lab.count("run_meta"), lab.count("input_version")) == before


@pytest.mark.parametrize("item,code,where", [
    ({"name": "x.json", "mediaType": "application/json", "text": "{nope"}, "invalid_document", "message.items[1].text"),
    ({"name": "x.xml", "mediaType": "application/xml",
      "text": '<!DOCTYPE a [<!ENTITY e SYSTEM "file:///etc/passwd">]><a>&e;</a>'}, "invalid_document",
     "message.items[1].text"),
    ({"name": "x.png", "mediaType": "image/png", "data_url": "data:image/png;base64,AAAA"}, "invalid_image",
     "message.items[1].data_url"),
    ({"name": "x.gif", "mediaType": "image/gif", "data_url": "data:image/gif;base64,AAAA"}, "unsupported_media_type",
     "message.items[1].mediaType"),
    ({"name": "x", "mediaType": "text/plain"}, "invalid_input", "message.items[1]"),
])
def test_an_invalid_item_freezes_stores_and_launches_nothing(lab, texted, item, code, where):
    before = (lab.count("run_meta"), lab.count("input_version"), lab.count("dispatch_record"), lab.count("blob"))
    ok = {"name": "ok.png", "mediaType": "image/png", "data_url": data_url(RED)}
    with pytest.raises(ApiError) as e:
        send(lab, texted, "See.", [ok, item])
    assert (e.value.code, e.value.location) == (code, where)
    after = (lab.count("run_meta"), lab.count("input_version"), lab.count("dispatch_record"), lab.count("blob"))
    assert after == before and blobs(lab, RED) == [0]


def test_a_refused_freeze_rolls_its_pictures_back(lab):
    """A picture is stored in the freezing transaction: a later refusal (here the base version) leaves no blob."""
    with pytest.raises(ApiError) as e:
        lab.st.w(service.freeze_input, lab.st.actor, {
            "project": lab.st.project, "port": "request", "type": "MixedMessage", "requestId": lab.st.key("i"),
            "baseVersion": "iv_nosuch", "value": {"text": "x", "attachmentRefs": [], "contextRefs": [],
                                                  "items": [{"name": "r.png", "mediaType": "image/png",
                                                             "data_url": data_url(RED)}]}})
    assert e.value.status == 404 and blobs(lab, RED) == [0]


def test_a_lost_response_retry_returns_the_same_version_and_changed_items_conflict(lab, texted):
    key = lab.st.key("msg")
    first = send(lab, texted, "Same.", mixed(), key=key)
    again = send(lab, texted, "Same.", mixed(), key=key)
    assert (again["run"], again["inputVersion"], again["digest"]) == (first["run"], first["inputVersion"], first["digest"])
    reordered = mixed()
    reordered[0], reordered[1] = reordered[1], reordered[0]
    with pytest.raises(ApiError) as e:
        send(lab, texted, "Same.", reordered, key=key)
    assert e.value.status == 409
    other = send(lab, texted, "Same.", mixed())
    assert other["inputVersion"] != first["inputVersion"] and other["digest"] == first["digest"]
    assert send(lab, texted, "Same.", reordered)["digest"] != first["digest"]
    assert lab.count("run_meta") == 3


def test_a_correction_keeps_its_own_items_and_links_the_run_it_corrects(lab, texted):
    first = send(lab, texted, "First.", mixed())
    body = {"target": "runtime", "project": lab.st.project, "revision": texted["revision"], "correctionOf": first["run"],
            "message": {"text": "Use this one.", "attachmentRefs": [], "contextRefs": [],
                        "items": [{"name": "n.txt", "mediaType": "text/plain", "text": "plain"}]},
            "requestId": lab.st.key("c")}
    corr = interaction.send(lab.st.host, lab.st.actor, body)
    lab.drive(corr["run"])
    iv = lab.version(corr["inputVersion"])
    assert iv["origin"] == "correction" and iv["base_ver"] == first["inputVersion"]
    assert iv["value"]["items"] == [{"name": "n.txt", "mediaType": "text/plain", "text": "plain"}]
    assert lab.version(first["inputVersion"])["value"]["items"] == frozen_mixed()


def test_a_standard_launch_takes_a_frozen_mixed_message(lab, texted):
    st = lab.st
    vid = st.input("request", "MixedMessage", {"text": "", "attachmentRefs": [], "contextRefs": [], "items": mixed()})
    assert lab.version(vid)["value"]["items"] == frozen_mixed()
    res = runs.launch(st.host, st.actor, {"project": st.project, "revision": texted["revision"],
                                          "inputs": {"request": vid}, "requestId": st.key("l")})
    lab.drive(res["run"])
    assert lab.result(res["run"])[0] == "completed"
    assert lab.values(res["run"], "request")[0]["items"] == frozen_mixed()
    # an already frozen picture item is not an input: pictures are given as data URLs
    with pytest.raises(ApiError) as e:
        st.input("request", "MixedMessage", {"text": "x", "attachmentRefs": [], "contextRefs": [],
                                             "items": frozen_mixed()[1:2]})
    assert e.value.code == "invalid_input" and e.value.location == "value.items[0]"


def test_user_message_keeps_its_interface_and_refuses_items(lab):
    st = lab.st
    a = st.agent("Reply", TEXT_IFACE, TEXT_SKILL)
    plain = st.freeze(st.draft("workflow", "Direct text", text_graph(a["agent"]["revision"])))
    um = st.r(lambda db, _a: json.loads(db.execute("SELECT descriptor FROM capability WHERE ref='UserMessage'")
                                         .fetchone()[0]), st.actor)
    assert [f["id"] for f in um["type"]["fields"]] == ["text", "attachmentRefs", "contextRefs", "locale"]
    before = (lab.count("run_meta"), lab.count("input_version"), lab.count("blob"))
    with pytest.raises(ApiError) as e:
        send(lab, plain, "See.", [{"name": "r.png", "mediaType": "image/png", "data_url": data_url(RED)}])
    assert (e.value.code, e.value.location) == ("unsupported_part", "message.items")
    with pytest.raises(ApiError) as e:
        st.input("request", "UserMessage", {"text": "x", "attachmentRefs": [], "contextRefs": [], "items": []})
    assert e.value.status == 422
    assert (lab.count("run_meta"), lab.count("input_version"), lab.count("blob")) == before
    res = send(lab, plain, "Hello.", None)  # text messages run exactly as before
    assert lab.result(res["run"])[2]["text"] == "Received: Hello."
    assert lab.version(res["inputVersion"])["value"] == {"text": "Hello.", "attachmentRefs": [], "contextRefs": []}


def test_only_a_mixed_message_gets_the_larger_size_limit(lab, texted):
    big = [{"name": f"d{i}.txt", "mediaType": "text/plain", "text": "x" * (100 * 1024)} for i in range(4)]
    res = send(lab, texted, "Big.", big)
    assert len(json.dumps(lab.version(res["inputVersion"])["value"])) > service.RUN_INPUT_LIMIT
    assert lab.result(res["run"])[0] == "completed"
    # an ordinary record with its own items keeps the plain limit, catalog or project type alike
    ctx = {"items": [{"citation": "c" * 1000, "sourceRef": "s", "sourceRevision": 1, "start": 0, "end": 1}] * 300}
    with pytest.raises(ApiError) as e:
        lab.st.input("context", "ReviewContextRef", ctx)
    assert e.value.message == "input too large"
    lab.st.component("type", "Shots", shot_type())
    docs = [{"name": f"d{i}.txt", "mediaType": "text/plain", "text": "x" * (100 * 1024)} for i in range(3)]
    with pytest.raises(ApiError) as e:
        lab.st.input("shots", "Shots", {"text": "", "items": docs})
    assert e.value.message == "input too large"


def test_other_records_with_an_items_field_are_plain_data(lab):
    """ReviewContextRef (the Wiki pack) and a project type of MessageItems keep their `items` as given: nothing is
    parsed or stored, no item is served, and they never grant an attachment."""
    st = lab.st
    is_mixed = lambda t: st.r(lambda db, _a: message_items.is_mixed(db, t), st.actor)  # noqa: E731
    assert is_mixed("MixedMessage")
    assert not any(is_mixed(t) for t in ("UserMessage", "EvidenceBatch", "ReviewContextRef", "MessageView", "Shots"))
    ctx = {"items": [{"citation": "c1", "sourceRef": "src/a.md", "sourceRevision": 2, "start": 0, "end": 4}]}
    vid = st.input("context", "ReviewContextRef", ctx)
    assert lab.version(vid)["value"] == ctx
    lab.st.component("type", "Shots", shot_type())
    with pytest.raises(ApiError) as e:  # no data URL is decoded for it: an unknown field of a MessageItem
        st.input("shots", "Shots", {"text": "", "items": [{"name": "r.png", "mediaType": "image/png",
                                                            "data_url": data_url(RED)}]})
    assert e.value.status == 422 and blobs(lab, RED) == [0]
    shot = frozen_mixed()[1]
    sv = st.input("shots", "Shots", {"text": "", "items": [shot]})
    assert lab.version(sv)["value"]["items"] == [shot]
    for v in (vid, sv):
        with pytest.raises(ApiError) as e:
            st.r(message_items.item_of, v, 0)
        assert e.value.status == 404


def test_pictures_are_resolved_only_for_the_run_and_project_that_froze_them(lab, texted, monkeypatch):
    st = lab.st
    mine = send(lab, texted, "Mine.", [{"name": "red.png", "mediaType": "image/png", "data_url": data_url(RED)}])
    other = send(lab, texted, "Other.", [{"name": "blue.png", "mediaType": "image/png", "data_url": data_url(BLUE)}])
    red, blue = (lab.version(r["inputVersion"])["value"]["items"][0] for r in (mine, other))
    got = st.r(message_items.resolve, mine["run"], {"request": {"items": [blue, red, red]}})
    assert got == [("red.png", "image/png", RED)] * 2  # the other run's picture is not given
    # a digest with another size is not this run's picture
    assert st.r(message_items.resolve, mine["run"], {"x": [dict(red, bytes=red["bytes"] + 1)]}) == []
    # another project's run with the same picture is given its own, never this project's other pictures
    st.project = st.w(service.create_project, st.actor, "Other", st.key("p"))["project"]
    a = st.agent("Reply", MIXED_IFACE, TEXT_SKILL)
    there = st.freeze(st.draft("workflow", "Direct mixed", mixed_graph(a["agent"]["revision"])))
    far = send(lab, there, "Far.", [{"name": "red.png", "mediaType": "image/png", "data_url": data_url(RED)}])
    assert [n for n, _, _ in st.r(message_items.resolve, far["run"], {"r": [red, blue]})] == ["red.png"]
    # a picture whose bytes are not stored as frozen is never left out silently: the call fails
    monkeypatch.setattr(message_items, "blob_of", lambda db, item: None)
    with pytest.raises(message_items.PictureLost):
        st.r(message_items.resolve, mine["run"], {"request": {"items": [red]}})


def test_a_project_type_version_of_the_run_grants_no_picture(lab):
    """A project type naming MessageItems (with a picture's digest a MixedMessage of this project stored) is plain
    data of the run: its digests are never resolved, consistently with freezing (catalog MixedMessage only)."""
    st = lab.st
    st.component("type", "Shots", shot_type())
    a = st.agent("Reply", MIXED_IFACE, TEXT_SKILL)
    g = mixed_graph(a["agent"]["revision"])
    g["data"]["shots"] = {"type": "Shots", "input": "shots"}
    wf = st.freeze(st.draft("workflow", "Two inputs", g))
    blue_v = st.input("request", "MixedMessage", {"text": "b", "attachmentRefs": [], "contextRefs": [],
                                                  "items": [{"name": "b.png", "mediaType": "image/png",
                                                             "data_url": data_url(BLUE)}]})
    blue = lab.version(blue_v)["value"]["items"][0]
    req = st.input("request", "MixedMessage", {"text": "r", "attachmentRefs": [], "contextRefs": [], "items": []})
    shots = st.input("shots", "Shots", {"text": "", "items": [blue]})
    res = runs.launch(st.host, st.actor, {"project": st.project, "revision": wf["revision"],
                                          "inputs": {"request": req, "shots": shots}, "requestId": st.key("l")})
    _, allowed = st.r(message_items.run_pictures, res["run"])
    assert allowed == {} and st.r(message_items.resolve, res["run"], {"shots": {"items": [blue]}}) == []


# ====================================================================== the mixed intake Open
def mixed_prepare(lab):
    """The Prepare task with the mixed Open: a MixedMessage request, its items kept in every round's history."""
    iface = {"inputs": {"history": "MixedMessageHistory", "contract": "IntakeContract"},
             "outputs": {"proposal": "TaskProposal"}, "outcomes": {"done": ["proposal"]}}
    import yaml

    text = "---\n" + yaml.safe_dump(SKILL_FM, sort_keys=False, allow_unicode=True) + "---\n# Intake\n"
    sk = lab.st.skill("Mixed interpret skill", text)
    mo = lab.st.model("Mixed interpret model", {}, provider="provider.intake-local@1")
    ag = lab.st.component("agent", "Mixed interpret", {"interface": iface, "instructions": "Read the request.",
                                                       "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                                       "policy": None})
    site = lambda ins, outs, nxt: {"kind": "agent", "handler": f"agent.{ag['revision']}", "in": ins,  # noqa: E731
                                   "out": outs, "next": nxt}
    g = prepare_graph(site, contract())
    g["data"]["request"]["type"] = "MixedMessage"
    loop = g["nodes"]["Intake"]
    loop["data"]["o_hist"]["type"] = "MixedMessageHistory"
    loop["nodes"]["Open"]["handler"] = "intake.open-mixed@1"
    return lab.st.freeze(lab.st.draft("workflow", "Prepare mixed", g))


def test_the_mixed_open_keeps_the_request_items_in_every_rounds_history(lab):
    prep = mixed_prepare(lab)
    spec_doc = '{"kernel": "K", "platforms": ["Windows"]}'  # (agrees with the text: no conflict to ask about)
    items = [{"name": "spec.json", "mediaType": "application/json", "text": spec_doc},
             {"name": "board.png", "mediaType": "image/png", "data_url": data_url(RED)}]
    sent = send(lab, prep, REQUEST, items)
    frozen = lab.version(sent["inputVersion"])["value"]["items"]
    assert frozen[1]["sha256"] == hashlib.sha256(RED).hexdigest()
    rid = sent["run"]
    [q] = lab.questions(rid)
    assert q["fields"] == ["release"]
    lab.answer(rid, ANSWER)
    lab.drive(rid)
    hist = lab.values(rid, "o_hist")
    assert len(hist) == 2
    assert [h["kind"] for h in hist[0]] == ["request", "document"] and hist[0][0]["items"] == frozen
    assert hist[0][1] == {"version": sent["inputVersion"] + "#items[0]", "kind": "document", "text": spec_doc,
                          "questionId": None, "items": []}
    assert [h["kind"] for h in hist[1]] == ["request", "document", "answer"]
    assert hist[1][0]["items"] == frozen and hist[1][2]["items"] == []
    assert hist[1][0]["text"] == REQUEST
    status, _, out = lab.result(rid)
    assert status == "completed" and out["ready"] is True
    # the pictures of that history are this run's: a live Interpret call would attach them in order
    assert lab.st.r(message_items.resolve, rid, {"history": hist[1]}) == [("board.png", "image/png", RED)]


def _spec(lab, rid):
    [spec] = lab.artifact("task_spec", rid)
    return spec


def test_prepare_takes_a_field_from_one_document_by_its_own_offsets(lab):
    prep = mixed_prepare(lab)
    doc = "内核 notes — target release R2 only."
    items = [{"name": "board.png", "mediaType": "image/png", "data_url": data_url(RED)},
             {"name": "notes.md", "mediaType": "text/markdown", "text": doc}]
    sent = send(lab, prep, REQUEST, items)
    rid = sent["run"]
    assert lab.questions(rid) == []  # the release is in the document: nothing is asked
    status, _, out = lab.result(rid)
    assert status == "completed" and out["ready"] is True
    spec = _spec(lab, rid)
    assert spec["parameters"]["release"] == "R2" and spec["parameters"]["kernel"] == "K"
    [o] = spec["origins"]["release"]
    start, end = o["bytes"]
    assert o["version"] == sent["inputVersion"] + "#items[1]" and o["quote"] == "R2"
    assert doc.encode()[start:end].decode() == "R2"  # the document's own byte offsets, its exact text
    assert spec["origins"]["kernel"][0]["version"] == sent["inputVersion"]  # the text stays its own message
    assert lab.version(sent["inputVersion"])["value"]["text"] == REQUEST  # the frozen text is unchanged
    assert set(spec["messages"]) == {sent["inputVersion"], sent["inputVersion"] + "#items[1]"}


def test_prepare_reads_a_document_only_message(lab):
    prep = mixed_prepare(lab)
    sent = send(lab, prep, "", [{"name": "task.txt", "mediaType": "text/plain", "text": COMPLETE}])
    status, _, out = lab.result(sent["run"])
    assert status == "completed" and out["ready"] is True
    spec = _spec(lab, sent["run"])
    assert spec["parameters"] == {"kernel": "K", "platform": "Windows", "release": "R2",
                                  "inquiries": ["support", "ciVerification"]}
    assert {o["version"] for os_ in spec["origins"].values() for o in os_} == {sent["inputVersion"] + "#items[0]"}


def _docs(*texts):
    return [{"name": f"d{i}.txt", "mediaType": "text/plain", "text": t} for i, t in enumerate(texts)]


def test_three_documents_with_three_releases_conflict_until_the_answer_settles_it(lab):
    prep = mixed_prepare(lab)
    sent = send(lab, prep, REQUEST, _docs("Use R1.", "Use R2.", "Use R3."))
    rid = sent["run"]
    [q] = lab.questions(rid)
    assert q["fields"] == ["release"] and "R1 or R2 or R3" in q["prompt"]  # none of them silently wins
    lab.answer(rid, "R2.", q)
    lab.drive(rid)
    status, _, out = lab.result(rid)
    assert status == "completed" and out["ready"] is True
    spec = _spec(lab, rid)
    assert spec["parameters"]["release"] == "R2"
    assert [o["version"] for o in spec["origins"]["release"]] == [lab.turns(rid)[-1]["ver_id"]]  # the answer's


def test_documents_agreeing_with_the_text_or_each_other_are_one_value(lab):
    prep = mixed_prepare(lab)
    sent = send(lab, prep, COMPLETE, _docs("Only R2.", "R2 again."))
    assert lab.questions(sent["run"]) == []
    spec = _spec(lab, sent["run"])
    assert spec["parameters"]["release"] == "R2"
    v = sent["inputVersion"]
    assert [o["version"] for o in spec["origins"]["release"]] == [v, v + "#items[0]", v + "#items[1]"]


def test_a_document_never_replaces_the_texts_reading_and_a_correction_settles_a_conflict(lab):
    prep = mixed_prepare(lab)
    text = "Does kernel K support Windows in R1, and did CI verify it?"
    sent = send(lab, prep, text, _docs("R2 is meant."))
    [q] = lab.questions(sent["run"])
    assert q["fields"] == ["release"] and "R1 or R2" in q["prompt"]
    fixed = send(lab, prep, text, _docs("Use R2.", "Use R3.", "Please replace R1 with R3."))
    assert lab.questions(fixed["run"]) == []  # an explicit correction among the documents settles the conflict
    assert _spec(lab, fixed["run"])["parameters"]["release"] == "R3"


def test_a_document_agreeing_with_a_correction_keeps_what_it_superseded(lab):
    prep = mixed_prepare(lab)
    text = "Does kernel K support Windows in R1, and did CI verify it?"
    sent = send(lab, prep, text, _docs("Please replace R1 with R2.", "R2 it is."))
    assert lab.questions(sent["run"]) == []
    spec = _spec(lab, sent["run"])
    v = sent["inputVersion"]
    assert spec["parameters"]["release"] == "R2"
    assert [o["version"] for o in spec["origins"]["release"]] == [v + "#items[0]", v + "#items[1]"]
    [old] = spec["superseded"]["release"]  # the agreeing document does not drop the corrected R1
    assert (old["version"], old["quote"]) == (v, "R1")


def test_a_field_is_never_quoted_across_two_messages(lab):
    """Each document is matched and checked on its own: a value split between the text and a document, or between
    two documents, is no value (it is asked for), and a span past a document's end is refused by the validator."""
    from backend.app.studio.impls import intake

    prep = mixed_prepare(lab)
    sent = send(lab, prep, "Does kernel", [{"name": "a.txt", "mediaType": "text/plain", "text": "K support Windows in R"},
                                           {"name": "b.txt", "mediaType": "text/plain", "text": "2, did CI verify it?"}])
    [q] = lab.questions(sent["run"])
    assert set(q["fields"]) == {"kernel", "release"}
    fields = {f["id"]: f for f in contract()["fields"]}
    texts = {"v": "Does kernel", "v#items[0]": "K support Windows in R", "v#items[1]": "2, did CI verify it?"}
    cand = {"field": "release", "value": "R2", "unit": None, "version": "v#items[0]", "start": 21, "end": 23,
            "quote": "R2", "correction": False, "transform": "identity"}
    assert intake._check(cand, fields, texts) == "the quoted bytes are not the message's"
    assert intake._check(dict(cand, version="v#items[9]"), fields, texts) == "cites a message that is not in this intake"


def test_a_callers_type_revision_provenance_is_ignored(lab, texted):
    """`typeRevision` is the server's record of a project type: a caller naming one for a catalog MixedMessage keeps
    its items served and its pictures delivered."""
    st = lab.st
    res = st.w(service.freeze_input, st.actor, {
        "project": st.project, "port": "request", "type": "MixedMessage", "requestId": st.key("i"),
        "provenance": {"typeRevision": "rev_forged", "note": "kept"},
        "value": {"text": "x", "attachmentRefs": [], "contextRefs": [],
                  "items": [{"name": "r.png", "mediaType": "image/png", "data_url": data_url(RED)}]}})
    prov = json.loads(lab.version(res["inputVersion"])["provenance"])
    assert "typeRevision" not in prov and prov["note"] == "kept"
    item, raw = st.r(message_items.item_of, res["inputVersion"], 0)
    assert raw == RED
    run = runs.launch(st.host, st.actor, {"project": st.project, "revision": texted["revision"],
                                          "inputs": {"request": res["inputVersion"]}, "requestId": st.key("l")})
    assert st.r(message_items.resolve, run["run"], {"r": [item]}) == [("r.png", "image/png", RED)]


def test_an_older_intake_store_gains_the_mixed_types_by_reinstalling_and_keeps_user_message(tmp_path, monkeypatch):
    shipped = json.loads((service.CATALOG_DIR / "intake.json").read_text())
    added = {"MessageItem", "MixedMessage", "MixedMessageView", "MixedMessageHistory"}
    old = copy.deepcopy(shipped)
    old["types"] = {k: v for k, v in old["types"].items() if k not in added}
    old["descriptors"] = [d for d in old["descriptors"] if d["ref"] != "intake.open-mixed@1"]
    assert "items" not in json.dumps(old["types"]["UserMessage"])
    cat = tmp_path / "catalog"
    cat.mkdir()
    for f in service.CATALOG_DIR.glob("*.json"):
        (cat / f.name).write_bytes(f.read_bytes())
    s = Studio()
    try:
        monkeypatch.setattr(service, "CATALOG_DIR", cat)
        (cat / "intake.json").write_text(json.dumps(old))
        s.w(service.install_packs, s.actor, ["intake"])
        desc = lambda ref: s.r(lambda db, _a: db.execute(  # noqa: E731
            "SELECT digest, descriptor FROM capability WHERE ref=?", (ref,)).fetchone(), s.actor)
        before = tuple(desc("UserMessage"))
        assert desc("MixedMessage") is None
        (cat / "intake.json").write_text(json.dumps(shipped))
        got = s.w(service.install_packs, s.actor, ["intake"])
        assert added | {"intake.open-mixed@1"} <= set(got["installed"])
        assert tuple(desc("UserMessage")) == before  # the installed UserMessage is not touched
        assert desc("MixedMessage") is not None and desc("intake.open-mixed@1") is not None
        again = s.w(service.install_packs, s.actor, ["intake"])  # idempotent
        assert tuple(desc("UserMessage")) == before and again["installed"] == got["installed"]
        # a text message to a UserMessage input runs as before
        s.new_project("Blank")
        lab = Lab.__new__(Lab)
        lab.st = s
        lab.clock = None
        a = s.agent("Reply", TEXT_IFACE, TEXT_SKILL)
        wf = s.freeze(s.draft("workflow", "Direct text", text_graph(a["agent"]["revision"])))
        res = interaction.send(s.host, s.actor, {"target": "runtime", "project": s.project, "revision": wf["revision"],
                                                 "message": {"text": "Hi.", "attachmentRefs": [], "contextRefs": []},
                                                 "requestId": s.key("m")})
        asyncio.run(runs.drive(s.host, res["run"]))
        assert s.run(res["run"])["status"] == "completed"
    finally:
        s.close()


# ====================================================================== the live model
def _fake_model(tmp_path, monkeypatch, mode="cli"):
    seen = {}

    class Jobs:
        async def cancel(self, jid):
            pass

    async def turn(self, sid, prompt, cwd, timeout, remote=None, isolate=False, attachments=None, writable=None):
        seen["prompt"], seen["files"] = prompt, [(p, open(p, "rb").read()) for p in attachments or []]
        return "j1", json.dumps({"outcome": "done", "data": {}})

    class Sess:
        id = "s1"

    async def session_for_model(self, *a, **k):
        return Sess()

    from backend.app import sessions

    monkeypatch.setattr(hostmodel.HostAgentModel, "_turn", turn)
    monkeypatch.setattr(hostmodel.HostAgentModel, "_observed", lambda self, jid: {"reported": True})
    monkeypatch.setattr(sessions.SessionService, "__init__", lambda self, ctx: None)
    monkeypatch.setattr(sessions.SessionService, "session_for_model", session_for_model)

    class Caps:
        provider = "opencode"

    Caps.mode = mode

    class Providers:
        async def capabilities(self, name):
            return Caps()

    class Db:
        def write(self):
            import contextlib

            class S:
                def get(self, *a):
                    return None
            return contextlib.nullcontext(S())

    class Ctx:
        providers, db, jobs = Providers(), Db(), Jobs()

    return hostmodel.HostAgentModel(Ctx(), tmp_path / "sandbox"), seen


REQ = {"role": {"title": "T"}, "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]}
PROFILE = {"adapter": "agent-cli", "settings": {"provider": "opencode"}}


def test_the_live_model_attaches_the_pictures_in_order_and_removes_its_files(tmp_path, monkeypatch):
    model, seen = _fake_model(tmp_path, monkeypatch)
    pics = [("sketch.png", "image/png", RED), ("photo.jpg", "image/jpeg", JPEG), ("sketch.png", "image/png", RED)]
    assert asyncio.run(model.invoke(REQ, None, profile=PROFILE, pictures=pics)) == {"outcome": "done", "data": {}}
    assert [b for _, b in seen["files"]] == [RED, JPEG, RED]
    assert [p.rsplit("/", 1)[1] for p, _ in seen["files"]] == ["01-sketch.png", "02-photo.jpg", "03-sketch.png"]
    assert "1. sketch.png (image/png) - attached as 01-sketch.png" in seen["prompt"]
    assert "3. sketch.png (image/png) - attached as 03-sketch.png" in seen["prompt"]
    assert not list((tmp_path / "sandbox" / ".attachments").iterdir())  # the call's files are gone


def test_a_long_multibyte_picture_name_stays_a_valid_file_name(tmp_path, monkeypatch):
    model, seen = _fake_model(tmp_path, monkeypatch)
    long = "𝒜" * 200 + ".png"  # 800 UTF-8 bytes: far beyond a Linux file name (255)
    asyncio.run(model.invoke(REQ, None, profile=PROFILE, pictures=[(long, "image/png", RED)]))
    [(path, raw)] = seen["files"]
    name = path.rsplit("/", 1)[1]
    assert raw == RED and len(name.encode()) <= 100 and name.startswith("01-𝒜") and name.endswith(".png")
    assert name.encode().decode("utf-8") == name  # cut on a character boundary


def test_opencode_server_mode_is_refused_before_anything_is_sent(tmp_path, monkeypatch):
    from backend.app.workflows.engine import Fail

    model, seen = _fake_model(tmp_path, monkeypatch, mode="server")
    with pytest.raises(Fail) as e:
        asyncio.run(model.invoke(REQ, None, profile=PROFILE, pictures=[("a.png", "image/png", RED)]))
    assert e.value.code == "images_unsupported" and seen == {}


# ====================================================================== live delivery through the routes
LIVE = {"provider": "opencode", "model": "fake/alpha"}
LOOK = {"inputs": {"request": "MixedMessage"}, "outputs": {"text": "Text"}, "outcomes": {"done": ["text"]}}
LONG = "𝒜" * 150 + ".png"


def live_graph(a):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Look", "returns": ["completed"],
            "data": {"request": {"type": "MixedMessage", "input": "request"}, "said": {"type": "Text"},
                     "text": {"type": "Text"}},
            "nodes": {"Look": {"kind": "agent", "handler": a["handler"], "in": {"request": "request"},
                               "out": {"text": "said"}, "next": {"done": {"node": "Out"}}},
                      "Out": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "said"},
                              "out": {"text": "text"}}}}


async def test_an_interact_message_reaches_the_live_cli_with_its_pictures_in_order(api, settings, monkeypatch):
    from test_studio_live_agent import _apply, _finish, _queue, _reply, _state, _turns
    from test_studio_routes import Http, init

    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Mixed", "requestId": "p1"}))["project"]
    await h.ok("post", "/packs", {"packs": ["intake"]})
    a = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n1", "name": "Look"})
    a = (await _apply(h, a, "a1", liveModel=LIVE, interface=LOOK)).json()
    w = await h.component(p, "workflow", "Look", live_graph(a))
    copied = []
    real = hostmodel._copy_pictures

    def spy(pictures, shelf):
        out = real(pictures, shelf)
        copied.append([open(f, "rb").read() for f in out])
        return out
    monkeypatch.setattr(hostmodel, "_copy_pictures", spy)
    _queue("not an envelope", _reply("done", {"text": "Two red sketches and a photo."}))
    items = mixed() + [{"name": LONG, "mediaType": "image/png", "data_url": data_url(BLUE)}]
    body = {"target": "runtime", "project": p, "revision": w["revision"], "requestId": "m-1",
            "message": {"text": "", "attachmentRefs": [], "contextRefs": [], "items": items}}
    sent = await h.ok("post", "/messages", body)
    got = await _finish(h, sent["run"])
    assert got["status"] == "completed", got
    assert got["outputs"]["outputs"] == {"text": "Two red sketches and a photo."}
    # both attempts (the refused reply is asked again) get every picture, in item order
    assert copied == [[RED, JPEG, RED, BLUE, BLUE]] * 2
    files = [f.rsplit("/", 1)[1] for f in (_state() / "opencode_last_files").read_text().split("\n") if f]
    assert files[:4] == ["01-sketch.png", "02-photo.jpg", "03-sketch_again.png", "04-image-8.png"]
    assert files[4].startswith("05-𝒜") and len(files[4].encode()) <= 100 and files[5:] == files[:5]
    turns = _turns()
    assert len(turns) == 2
    prompt = turns[0]["prompt"]
    assert "1. sketch.png (image/png) - attached as 01-sketch.png" in prompt
    assert "4. image-8.png (image/png) - attached as 04-image-8.png" in prompt
    assert json.dumps(JSON_DOC)[1:-1] in prompt and "<platform>Windows</platform>" in prompt
    assert "data:image" not in prompt
    # the item content route: a picture as its type, a document as plain text only
    pic = await api.get(f"{h.base}/inputs/{sent['inputVersion']}/items/1")
    assert pic.status_code == 200 and pic.content == RED and pic.headers["content-type"] == "image/png"
    assert pic.headers["x-content-type-options"] == "nosniff"
    doc = await api.get(f"{h.base}/inputs/{sent['inputVersion']}/items/2")
    assert doc.text == XML_DOC and doc.headers["content-type"].startswith("text/plain")
    assert (await api.get(f"{h.base}/inputs/{sent['inputVersion']}/items/9")).status_code == 404
    # an ordinary record's version has no items to serve
    ctx = await h.ok("post", "/inputs", {"project": p, "port": "c", "type": "IntakeSlot", "requestId": "i-1",
                                         "value": {"tag": "uninitialized", "state": None}})
    assert (await api.get(f"{h.base}/inputs/{ctx['inputVersion']}/items/0")).status_code == 404
    # the replayed message is the same run: nothing is called again
    again = await h.ok("post", "/messages", body)
    assert again["run"] == sent["run"] and len(_turns()) == 2
