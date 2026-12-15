"""Agent Studio component editors through the HTTP API (handoff docs/Component_Editors.md §1, §3, §4; MS1 K01, K02,
A02): a Model's isolated prompt test, a Tool's typed contract, preview and execution against the isolated sink, a
Policy's effective-authority preview, typed values (DAT-06) and WAW's Skill package editor on a store's Skill drafts
(modules/03-Skills.md §3, E01-E05). Every component is made from a blank project through the ordinary routes."""
import base64
import hashlib
import io
import json
import os
import socket
import subprocess
import zipfile

from backend.app.studio import store
from studio_support import TAKE_IFACE, TAKE_SKILL, s1_graph
from test_studio_routes import Http, init

VECTOR_SOURCE = "---\r\nname: sample\r\ndescription: Test edits.\r\n---\r\nCafé 🟢 draft.\r\n".encode("utf-8")
ORIGINAL_SHA = "861cd540ed5e56f29e6aa517e199c3a9c3fa6a03f98f10a769d6badf275f8422"
EDITED_SHA = "1adc2b4d1b2525b75dfc298e4ff20c377034da14135e6f477685f121396a8357"
EDIT = {"op": "edit", "path": "SKILL.md", "edits": [{"start": 61, "end": 66, "expected": "draft", "replacement": "final"}]}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


async def blank(api, name="author-a"):
    await init(api, name)
    h = Http(api, name)
    p = (await h.ok("post", "/projects", {"name": "Blank", "requestId": h.key("p")}))["project"]
    return h, p


async def draft(h, project, kind, name, body):
    return await h.ok("post", "/drafts", {"project": project, "kind": kind, "name": name, "body": body,
                                          "requestId": h.key("d")})


async def freeze(h, d):
    return await h.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": d["generation"], "requestId": h.key("f")})


def counts(path):
    with store.connection(path) as db:
        return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("dispatch_record", "usage_observation", "run_meta", "effect_sink")}


async def fetch(h, url, **params):
    """A GET whose query may name `path` (the helper's own argument is `url`)."""
    r = await h.api.get(h.base + url, headers=h.h, params=params)
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


def store_path(settings, name="author-a"):
    return store.store_path(name, settings.state_dir)


# ====================================================================== Model (NATIVE/MODEL)
async def test_native_model_pinned_settings_unsupported_option_rejected_and_isolated_prompt_test(api, settings):
    h, p = await blank(api)
    path = store_path(settings)
    sk = await freeze(h, await draft(h, p, "skill", "Take skill", {"root": "take-width", "files": {"SKILL.md": {"text": TAKE_SKILL}}}))

    # an unsupported option is refused at its field: by validation (no freeze) and by the test (no provider call)
    bad = await draft(h, p, "model", "Local", {"provider": "provider.expr@1", "settings": {"temperature": 1}})
    v = await h.ok("post", f"/drafts/{bad['draft']}/validate", {})
    assert not v["valid"] and [(d["path"], d["code"]) for d in v["diagnostics"]] == [("settings.temperature", "unsupported_setting")]
    await h.ok("post", f"/drafts/{bad['draft']}/freeze", {"generation": bad["generation"], "requestId": h.key("f")}, status=(422,))
    before = counts(path)
    t = await h.ok("post", f"/projects/{p}/models/test", {"model": bad["body"], "skill": sk["revision"],
                                                          "inputs": {"remaining": 5, "width": 3}})
    assert t["ran"] is False and t["providerCalls"] == 0 and "values" not in t
    assert [(d["path"], d["code"]) for d in t["diagnostics"]] == [("settings.temperature", "unsupported_setting")]

    # a reusable Model pins its settings in an immutable revision
    good = await h.ok("put", f"/drafts/{bad['draft']}", {"generation": bad["generation"],
                                                          "body": {"provider": "provider.expr@1", "settings": {"seed": 7}}})
    mo = await freeze(h, good)
    rev = await h.ok("get", f"/revisions/{mo['revision']}")
    assert rev["body"] == {"provider": "provider.expr@1", "settings": {"seed": 7}} and rev["number"] == 1

    # the permitted isolated check: requested and observed identity, settings, usage; declared capabilities apart
    t = await h.ok("post", f"/projects/{p}/models/test", {"model": mo["revision"], "skill": sk["revision"],
                                                          "inputs": {"remaining": 5, "width": 3}})
    assert t["ran"] is True and t["error"] is None and t["diagnostics"] == []
    assert t["outcome"] == "done" and t["values"] == {"taken": 3, "left": 2}
    # a body that pins none of the model fields resolves them to what the adapter declares
    assert t["requested"] == {"provider": "provider.expr@1", "settings": {"seed": 7}, "model": "expr-local",
                              "modalities": {"input": ["text"], "output": ["text"]}, "structuredOutput": True,
                              "toolSupport": True, "limits": {"outputTokens": 65536, "timeMs": 600000},
                              "connection": None}
    assert t["observed"]["provider"] == "provider.expr@1" and t["observed"]["capabilities"] == ["structured"]
    assert t["declared"]["capabilities"] == ["structured", "text", "tools"]
    assert t["declared"]["settings"] == {"seed": "Integer", "transientFailures": "Integer", "permanentFailure": "Boolean"}
    assert {u["metric"] for u in t["usage"]} == {"input_tokens", "output_tokens"} and t["observed"]["usageReported"]
    assert t["isolated"] is True and t["recorded"] is False
    # an error is shown as the provider's own: a precondition of the Skill
    t = await h.ok("post", f"/projects/{p}/models/test", {"model": mo["revision"], "skill": sk["revision"],
                                                          "inputs": {"remaining": 5, "width": 0}})
    assert t["error"]["code"] == "precondition_failed" and "values" not in t
    assert counts(path) == before  # no run, dispatch record, usage row or sink write


# ====================================================================== Tool (NATIVE/TOOL)
async def test_native_tool_typed_ports_and_scope_permitted_test_reaches_only_the_sink_denied_dispatches_nothing(api, settings):
    h, p = await blank(api)
    path = store_path(settings)
    # typed ports are checked: an unknown type is refused at its port
    t0 = await draft(h, p, "tool", "Record note", {"capability": "tool.isolated-sink@1", "scope": "write",
                                                   "inputs": {"note": "Nope"}, "timeoutMs": 0})
    v = await h.ok("post", f"/drafts/{t0['draft']}/validate", {})
    assert {(d["path"], d["code"]) for d in v["diagnostics"]} == {("inputs.note", "unknown_type"), ("timeoutMs", "invalid_timeout")}
    body = {"capability": "tool.isolated-sink@1", "scope": "write", "inputs": {"note": "Text", "count": "Integer"},
            "timeoutMs": 5000, "args": {"count": 1}}
    tool = await freeze(h, await h.ok("put", f"/drafts/{t0['draft']}", {"generation": t0["generation"], "body": body}))
    assert (await h.ok("get", f"/revisions/{tool['revision']}"))["body"] == body
    ro = await freeze(h, await draft(h, p, "policy", "Read only", {"allow": ["read"], "budget": 10}))
    ts = await freeze(h, await draft(h, p, "policy", "Test sink", {"allow": ["read", "write"], "budget": 10}))
    before = counts(path)

    # preview: the pinned contract and the arguments checked against the typed inputs; nothing is called
    pv = await h.ok("post", f"/projects/{p}/tools/preview", {"tool": tool["revision"], "policy": ts["revision"],
                                                             "args": {"note": "hello", "count": "two"}})
    c = pv["contract"]
    assert (c["capability"], c["effect"], c["sink"], c["grants"], c["inputs"], c["timeoutMs"], c["typesFrom"]) == (
        "tool.isolated-sink@1", "write", "isolated", ["write"], {"note": "Text", "count": "Integer"}, 5000, "tool")
    assert c["retry"].startswith("keyed")
    assert pv["valid"] is False and [(d["path"], d["code"]) for d in pv["diagnostics"]] == [("args.count", "type_mismatch")]
    pv = await h.ok("post", f"/projects/{p}/tools/preview", {"tool": tool["revision"], "policy": ro["revision"],
                                                             "args": {"note": "hello", "count": 2}})
    assert pv["valid"] and pv["decision"] == "deny" and "does not grant write" in pv["reason"] and pv["executed"] is False
    assert counts(path) == before

    # a write under the read-only policy is denied before dispatch: an audit record, no sink write
    args = {"note": "hello", "count": 2}
    d = await h.ok("post", f"/projects/{p}/tools/execute", {"tool": tool["revision"], "policy": ro["revision"],
                                                            "args": args, "requestId": "deny-1"})
    assert d["status"] == "denied" and d["code"] == "access_denied" and d["sink"] == [] and d["result"] is None
    assert counts(path)["effect_sink"] == before["effect_sink"]
    # the permitted test writes once to the isolated sink, also when the same request is retried
    ok = await h.ok("post", f"/projects/{p}/tools/execute", {"tool": tool["revision"], "policy": ts["revision"],
                                                             "args": args, "requestId": "sink-1"})
    again = await h.ok("post", f"/projects/{p}/tools/execute", {"tool": tool["revision"], "policy": ts["revision"],
                                                                "args": args, "requestId": "sink-1"})
    assert ok["status"] == "ok" and [s["body"] for s in ok["sink"]] == [args] and ok["sink"][0]["tool"] == "tool.isolated-sink@1"
    assert again["sink"] == ok["sink"] and again["record"] == ok["record"]
    after = counts(path)
    assert after["effect_sink"] == before["effect_sink"] + 1
    assert (after["dispatch_record"], after["run_meta"]) == (before["dispatch_record"], before["run_meta"])
    with store.connection(path) as db:
        recs = {r[0]: json.loads(r[1]) for r in db.execute("SELECT artifact_id, body FROM local_artifact WHERE kind='tool_call'")}
    assert sorted(r["status"] for r in recs.values()) == ["denied", "ok"]
    assert recs[d["record"]]["reason"] == d["reason"] and recs[ok["record"]]["capability"] == "tool.isolated-sink@1"

    # a read on fixture arguments: the result, no write
    rt = await freeze(h, await draft(h, p, "tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read",
                                                           "inputs": {"q": "Text"}}))
    r = await h.ok("post", f"/projects/{p}/tools/execute", {"tool": rt["revision"], "policy": ro["revision"],
                                                            "args": {"q": "fixture"}, "requestId": "read-1"})
    assert r["status"] == "ok" and r["result"] == {"ok": True, "echo": {"q": "fixture"}} and r["sink"] == []
    assert counts(path)["effect_sink"] == after["effect_sink"]
    # a read tool cannot be given the write scope
    v = await h.ok("post", f"/projects/{p}/check", {"kind": "tool", "body": {"capability": "tool.read-echo@1", "scope": "write"}})
    assert [(x["path"], x["code"]) for x in v["diagnostics"]] == [("scope", "grant_escalation")]


# ====================================================================== Policy
async def test_policy_preview_shows_effective_rules_and_permit_and_deny_make_zero_provider_calls(api, settings):
    h, p = await blank(api)
    path = store_path(settings)
    sink = await freeze(h, await draft(h, p, "tool", "Sink", {"capability": "tool.isolated-sink@1", "scope": "write"}))
    echo = await freeze(h, await draft(h, p, "tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read"}))
    before = counts(path)
    pv = await h.ok("post", f"/projects/{p}/policies/preview", {"policy": {"allow": ["read", "network"], "budget": 9},
                                                                 "requests": [echo["revision"], sink["revision"]]})
    rules = {r["rule"]: r for r in pv["rules"]}
    assert rules["allow read"]["effective"] == "read" and rules["allow read"]["reason"] is None
    assert rules["allow network"]["denied"] and "never granted" in rules["allow network"]["reason"]
    assert rules["budget"]["effective"] == 9
    assert [(r["capability"], r["decision"]) for r in pv["requests"]] == [("tool.read-echo@1", "permit"), ("tool.isolated-sink@1", "deny")]
    assert "does not grant write" in pv["requests"][1]["reason"]
    assert pv["providerCalls"] == 0 and pv["dispatches"] == 0
    pv = await h.ok("post", f"/projects/{p}/policies/preview", {"policy": {"allow": ["read", "write"]}, "requests": [sink["revision"]]})
    assert pv["requests"][0]["decision"] == "permit" and pv["providerCalls"] == 0 and pv["dispatches"] == 0
    assert counts(path) == before


async def test_policy_vocabulary_comes_from_the_host_grant_registry_and_the_project_and_the_preview_applies_rules(api, settings):
    h, p = await blank(api)
    path = store_path(settings)
    echo = await freeze(h, await draft(h, p, "tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read",
                                                              "inputs": {"query": "Text"}, "result": "EchoReply"}))
    role = await freeze(h, await draft(h, p, "role", "Reader", {"title": "Reader", "tools": []}))
    voc = await h.ok("get", f"/projects/{p}/policies/vocabulary")
    grants = {g["grant"]: g for g in voc["grants"]}
    assert {"read", "write", "sink_write"} <= set(grants) and grants["read"]["granted"] and not grants["read"]["never"]
    assert grants["network"]["never"] and not grants["network"]["granted"]
    assert [e["effect"] for e in voc["effects"]] == ["read", "write"]
    assert [(r["revision"], r["label"]) for r in voc["roles"]] == [(role["revision"], "Reader · r1")]
    [t] = voc["tools"]
    assert (t["tool"], t["label"], t["operation"], t["scope"], t["inputs"], t["fields"]) == (
        echo["revision"], "Echo · r1", "tool.read-echo@1", "read", {"query": "Text"}, ["ok", "echo"])
    assert {o["operation"] for o in voc["operations"]} >= {"tool.read-echo@1", "tool.isolated-sink@1"}
    assert {(x["name"], x["max"]) for x in voc["limits"]} == {("budget", 512), ("maxCalls", 20)}
    # a rule built from the vocabulary, a permitted and a denied request; nothing is called
    before = counts(path)
    rule = {"role": role["revision"], "tool": echo["revision"], "operations": ["tool.read-echo@1"],
            "resources": {"query": ["wiki/*"]}, "effect": "read", "fields": ["ok"], "limits": {"maxCalls": 3}}
    pv = await h.ok("post", f"/projects/{p}/policies/preview", {"policy": {"allow": ["read"], "rules": [rule]}, "requests": [
        {"tool": echo["revision"], "role": role["revision"], "args": {"query": "wiki/a"}},
        {"tool": echo["revision"], "args": {"query": "wiki/a"}}]})
    [r1] = [r for r in pv["rules"] if r.get("kind") == "rule"]
    assert r1["denied"] is False and r1["effective"]["fields"] == ["ok"] and r1["effective"]["role"] == "Reader · r1"
    assert [(r["decision"], r["reason"]) for r in pv["requests"]] == [
        ("permit", "rule 1 permits it"), ("deny", "no rule of the policy covers Echo")]
    assert pv["providerCalls"] == 0 and pv["dispatches"] == 0 and counts(path) == before
    # the same rule with a field the result does not have is rejected at the field
    d = await draft(h, p, "policy", "Bad field", {"allow": ["read"], "rules": [dict(rule, fields=["secret"])]})
    v = await h.ok("post", f"/drafts/{d['draft']}/validate", {})
    assert ("rules[0].fields[0]", "unknown_selector") in {(x["path"], x["code"]) for x in v["diagnostics"]}


# ====================================================================== typed values (V13/DAT-06)
FIELDS = {"kind": "record", "fields": [
    {"id": "count", "type": {"ref": "Integer"}, "required": True, "nullable": False},
    {"id": "flag", "type": {"ref": "Boolean"}, "required": True, "nullable": False},
    {"id": "note", "type": {"ref": "Text"}, "required": False, "nullable": False},
    {"id": "rows", "type": {"kind": "collection", "key": "id", "item": {"kind": "record", "fields": [
        {"id": "id", "type": {"ref": "Text"}, "required": True, "nullable": False}]}}, "required": False,
     "nullable": False}]}


async def test_dat06_zero_and_false_are_kept_null_absence_and_duplicate_keys_have_distinct_diagnostics(api):
    h, p = await blank(api)
    ok = {"count": 0, "flag": False, "rows": [{"id": "a"}, {"id": "b"}]}
    c = await h.ok("post", f"/projects/{p}/values/check", {"type": FIELDS, "value": ok})
    assert c["valid"] and c["value"] == ok and c["value"]["count"] == 0 and c["value"]["flag"] is False
    # the sample of a Type draft keeps zero and false through save, freeze and reopen
    td = await draft(h, p, "type", "Counts", {"type": FIELDS, "sample": ok})
    rev = await h.ok("get", f"/revisions/{(await freeze(h, td))['revision']}")
    assert rev["body"]["sample"]["count"] == 0 and rev["body"]["sample"]["flag"] is False and type(rev["body"]["sample"]["count"]) is int
    iv = await h.ok("post", "/inputs", {"project": p, "port": "c", "type": "Counts", "value": ok, "requestId": h.key("i")})
    back = await h.ok("get", f"/inputs/{iv['inputVersion']}")
    assert back["value"] == ok and back["value"]["flag"] is False and back["value"]["count"] == 0

    bad = {"flag": False, "note": None, "rows": [{"id": "a"}, {"id": "a"}]}
    c = await h.ok("post", f"/projects/{p}/values/check", {"type": FIELDS, "value": bad})
    got = {(d["path"], d["code"]) for d in c["diagnostics"]}
    assert got == {("count", "missing_required"), ("note", "null_not_allowed"), ("rows[id=a]", "duplicate_key")}
    assert len({d["code"] for d in c["diagnostics"]}) == 3 and not c["valid"]
    # a type draft whose sample is invalid cannot freeze; the diagnostics point at the sample
    td = await draft(h, p, "type", "Counts2", {"type": FIELDS, "sample": bad})
    v = await h.ok("post", f"/drafts/{td['draft']}/validate", {})
    assert {(d["path"], d["code"]) for d in v["diagnostics"]} == {("sample.count", "missing_required"),
                                                                 ("sample.note", "null_not_allowed"),
                                                                 ("sample.rows[id=a]", "duplicate_key")}
    # raw text: a key written twice in one object is its own diagnostic (no last-one-wins)
    c = await h.ok("post", f"/projects/{p}/values/check", {"type": FIELDS, "text": '{"count": 0, "count": 1, "flag": false}'})
    assert [d["code"] for d in c["diagnostics"]] == ["duplicate_member"] and c["value"] is None


# ====================================================================== V14/A1: the provider sees only declared inputs
async def test_a1_the_provider_sees_only_the_agents_declared_inputs(api, monkeypatch):
    from backend.app.studio import impls

    impls.load()
    seen = []
    real = impls.PROVIDERS["provider.expr"]

    class Spy(real):
        def answer(self, meta, data, settings):
            seen.append(sorted(data))
            return super().answer(meta, data, settings)
    monkeypatch.setitem(impls.PROVIDERS, "provider.expr", Spy)
    h, p = await blank(api)
    agent = await h.take_agent(p)
    # the workflow holds more data than the Agent declares (count, small and an unused large; other nodes' values)
    w = await h.component(p, "workflow", "Counter", s1_graph(agent["revision"]))
    ins = {"count": await h.input(p, "count", "Integer", 11), "small": await h.input(p, "small", "Integer", 2),
           "large": await h.input(p, "large", "Integer", 4)}
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"},
                     wait="true")
    assert run["status"] == "completed"
    assert (await h.ok("get", f"/runs/{run['run']}"))["outputs"]["outputs"] == {"left": 7, "taken": 2}
    assert len(seen) == 2
    assert seen == [sorted(TAKE_IFACE["inputs"])] * 2  # remaining and width only; never count, small or large


async def test_an_agent_pins_its_role_like_its_model_skill_and_tools(api):
    h, p = await blank(api)
    sk = await freeze(h, await draft(h, p, "skill", "Take skill", {"root": "take-width", "files": {"SKILL.md": {"text": TAKE_SKILL}}}))
    mo = await freeze(h, await draft(h, p, "model", "Local", {"provider": "provider.expr@1", "settings": {}}))
    ro = await freeze(h, await draft(h, p, "role", "Taker", {"title": "Taker", "tools": []}))
    body = {"interface": TAKE_IFACE, "instructions": "", "model": mo["revision"], "skill": sk["revision"], "tools": [],
            "policy": None, "role": "rv_missing"}
    bad = await draft(h, p, "agent", "Take", body)
    v = await h.ok("post", f"/drafts/{bad['draft']}/validate", {})
    assert [(d["path"], d["code"]) for d in v["diagnostics"]] == [("role", "missing_pin")]
    ok = await draft(h, p, "agent", "Take 2", dict(body, role=ro["revision"]))
    rev = await freeze(h, ok)
    pins = {x["site"]: x["revision"] for x in (await h.ok("get", f"/revisions/{rev['revision']}"))["pins"]}
    assert pins == {"model": mo["revision"], "skill": sk["revision"], "role": ro["revision"]}


# ====================================================================== the Skill package editor (K02, E01-E05)
def sample_files(executable=False):
    return {"SKILL.md": {"base64": b64(VECTOR_SOURCE)}, "assets/x.bin": {"base64": b64(b"\x00\xff"), "executable": executable}}


async def skill_draft(h, p, name="sample"):
    """A Skill revision 1 of the §3 sample, and a draft of it (its base revision is the package origin)."""
    rev = await freeze(h, await draft(h, p, "skill", name, {"root": "sample", "files": sample_files()}))
    d = await h.ok("post", "/drafts", {"project": p, "fromRevision": rev["revision"], "requestId": h.key("d")})
    pk = await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "studio", "draft": d["draft"]})
    return rev, d, pk


async def studio_file(h, rev, path):
    f = await fetch(h, f"/revisions/{rev}/files", path=path)
    data = f["text"].encode("utf-8") if f["text"] is not None else bytes.fromhex(f["hex"])
    assert sha(data) == f["sha256"]  # the whole file (a binary view shows at most 256 bytes)
    return data


async def test_e01_studio_untouched_export_and_one_range_edit_keep_every_other_byte(api, tmp_path):
    h, p = await blank(api)
    rev, d, pk = await skill_draft(h, p)
    base = f"/projects/{p}/skill-packages/drafts/{pk['id']}"
    assert pk["origin"]["kind"] == "studio" and pk["origin"]["studioDraft"] == d["draft"]
    assert {e["path"]: (e["sha256"], e["executable"]) for e in pk["originTree"]["entries"]} == {
        "SKILL.md": (ORIGINAL_SHA, False), "assets/x.bin": (sha(b"\x00\xff"), False)}
    # the same Studio draft opens the same package draft again
    assert (await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "studio", "draft": d["draft"]}))["id"] == pk["id"]

    # untouched: check and export keep every path, byte and executable flag
    assert (await h.ok("post", f"{base}/check", {"snapshot": pk["snapshot"]}))["ok"]
    out = tmp_path / "out"
    out.mkdir()
    await h.ok("post", f"{base}/export", {"snapshot": pk["snapshot"], "format": "directory", "target": str(out)})
    assert (out / "sample" / "SKILL.md").read_bytes() == VECTOR_SOURCE and (out / "sample" / "assets" / "x.bin").read_bytes() == b"\x00\xff"
    assert not os.stat(out / "sample" / "assets" / "x.bin").st_mode & 0o111

    # one edit of the byte range [61, 66): only that range changes
    w = await h.ok("post", f"{base}/working", {"ops": [EDIT], "file": "SKILL.md"})
    assert [f["path"] for f in w["diff"]["files"]] == ["SKILL.md"]
    s = await h.ok("post", f"{base}/save", {"token": pk["token"], "ops": [EDIT]})
    assert (await h.ok("post", f"{base}/check", {"snapshot": s["snapshot"]}))["ok"]
    f = await fetch(h, f"{base}/file", path="SKILL.md", origin="true")
    assert f["sha256"] == ORIGINAL_SHA  # the origin keeps its bytes

    # adopt the checked snapshot into the Studio draft and freeze: revision 2 has the edit, revision 1 is unchanged
    cur = await h.ok("get", f"/drafts/{d['draft']}")
    a = await h.ok("post", f"{base}/adopt", {"snapshot": s["snapshot"], "draft": d["draft"], "generation": cur["generation"]})
    assert a["files"] == 2 and a["identity"] == s["tree"]["identity"]["digest"]
    r2 = await freeze(h, a["draft"])
    edited = await studio_file(h, r2["revision"], "SKILL.md")
    assert sha(edited) == EDITED_SHA and len(edited) == 69 and edited == VECTOR_SOURCE[:61] + b"final" + VECTOR_SOURCE[66:]
    assert await studio_file(h, r2["revision"], "assets/x.bin") == b"\x00\xff"
    assert sha(await studio_file(h, rev["revision"], "SKILL.md")) == ORIGINAL_SHA  # the original pin
    assert r2["number"] == 2

    # export the zip and re-import it: the same snapshot identity
    await h.ok("post", f"{base}/export", {"snapshot": s["snapshot"], "format": "zip", "target": str(tmp_path / "s.zip")})
    back = await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "import", "path": str(tmp_path / "s.zip")})
    assert back["snapshot"] == s["snapshot"]


async def test_a_frozen_skill_revision_opens_as_its_own_package_and_no_studio_draft_changes(api):
    """Open bound Skill on the Studio canvas: the Skill revision a placed Agent pins opens in the package editor as
    that revision's files while the author's open draft of the Skill starts from a newer revision."""
    h, p = await blank(api)
    rev, d, pk = await skill_draft(h, p)
    base = f"/projects/{p}/skill-packages/drafts/{pk['id']}"
    s = await h.ok("post", f"{base}/save", {"token": pk["token"], "ops": [EDIT]})
    assert (await h.ok("post", f"{base}/check", {"snapshot": s["snapshot"]}))["ok"]
    cur = await h.ok("get", f"/drafts/{d['draft']}")
    a = await h.ok("post", f"{base}/adopt", {"snapshot": s["snapshot"], "draft": d["draft"], "generation": cur["generation"]})
    r2 = await freeze(h, a["draft"])
    open_ = await h.ok("post", "/drafts", {"project": p, "fromRevision": r2["revision"], "requestId": h.key("d")})

    got = await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "revision", "revision": rev["revision"]})
    assert got["origin"]["kind"] == "studio-revision" and got["origin"]["studioRevision"] == rev["revision"]
    assert got["origin"]["label"] == "sample r1 (Studio Skill revision)"
    assert {e["path"]: e["sha256"] for e in got["originTree"]["entries"]} == {"SKILL.md": ORIGINAL_SHA, "assets/x.bin": sha(b"\x00\xff")}
    f = await fetch(h, f"/projects/{p}/skill-packages/drafts/{got['id']}/file", path="SKILL.md")
    assert f["sha256"] == ORIGINAL_SHA  # the pinned bytes, not revision 2's edit
    # the same revision opens the same package draft again; the author's Studio draft is as it was
    assert (await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "revision", "revision": rev["revision"]}))["id"] == got["id"]
    now = await h.ok("get", f"/drafts/{open_['draft']}")
    assert (now["generation"], now["baseRevision"]) == (open_["generation"], r2["revision"])
    # only a Skill revision of this project
    mo = await freeze(h, await draft(h, p, "model", "Local", {"provider": "provider.expr@1", "settings": {}}))
    for bad in (mo["revision"], "rv_missing"):
        await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "revision", "revision": bad}, status=(404,))


async def test_e02_studio_yaml_error_and_missing_resource_block_export_until_repaired(api, tmp_path):
    h, p = await blank(api)
    rev, d, pk = await skill_draft(h, p)
    base = f"/projects/{p}/skill-packages/drafts/{pk['id']}"
    brk = {"op": "edit", "path": "SKILL.md", "edits": [
        {"start": 9, "end": 11, "expected": ": ", "replacement": " "},
        {"start": 69, "end": 69, "replacement": "See [the guide](references/guide.md).\r\n"}]}
    s1 = await h.ok("post", f"{base}/save", {"token": pk["token"], "ops": [brk]})
    again = await h.ok("get", base)  # reopened
    assert again["snapshot"] == s1["snapshot"]
    codes = {(x["code"], x["file"]) for x in again["diagnostics"] if x["severity"] == "error"}
    assert codes == {("yaml_invalid", "SKILL.md"), ("broken_link", "SKILL.md")}
    assert all(x["line"] for x in again["diagnostics"] if x["severity"] == "error")
    c1 = await h.ok("post", f"{base}/check", {"snapshot": s1["snapshot"]})
    assert not c1["ok"] and {e["code"] for e in c1["errors"]} == {"yaml_invalid", "broken_link"}
    r = await h.ok("post", f"{base}/export", {"snapshot": s1["snapshot"], "format": "zip", "target": str(tmp_path / "b.zip")}, status=(409,))
    assert r["error"]["code"] == "check_failed" and not (tmp_path / "b.zip").exists()
    cur = await h.ok("get", f"/drafts/{d['draft']}")
    r = await h.ok("post", f"{base}/adopt", {"snapshot": s1["snapshot"], "draft": d["draft"], "generation": cur["generation"]}, status=(409,))
    assert r["error"]["code"] == "check_failed"
    s2 = await h.ok("post", f"{base}/save", {"token": s1["token"], "ops": [
        {"op": "edit", "path": "SKILL.md", "edits": [{"start": 9, "end": 10, "expected": " ", "replacement": ": "}]}]})
    c2 = await h.ok("post", f"{base}/check", {"snapshot": s2["snapshot"]})
    assert [e["code"] for e in c2["errors"]] == ["broken_link"]
    s3 = await h.ok("post", f"{base}/save", {"token": s2["token"], "ops": [{"op": "create", "path": "references/guide.md", "content": "# Guide\n"}]})
    assert (await h.ok("post", f"{base}/check", {"snapshot": s3["snapshot"]}))["ok"]
    await h.ok("post", f"{base}/export", {"snapshot": s3["snapshot"], "format": "zip", "target": str(tmp_path / "g.zip")})
    with zipfile.ZipFile(tmp_path / "g.zip") as z:
        assert z.read("sample/assets/x.bin") == b"\x00\xff" and z.read("sample/SKILL.md")[:69] == VECTOR_SOURCE


async def test_e03_studio_one_save_wins_per_token_and_the_other_saves_separately(api):
    h, p = await blank(api)
    _, _, pk = await skill_draft(h, p)
    base = f"/projects/{p}/skill-packages/drafts/{pk['id']}"
    mine = [{"op": "edit", "path": "SKILL.md", "edits": [{"start": 61, "end": 66, "replacement": "mine!"}]}]
    won = await h.ok("post", f"{base}/save", {"token": pk["token"], "ops": [EDIT]})
    lost = await h.ok("post", f"{base}/save", {"token": pk["token"], "ops": mine}, status=(409,))
    assert lost["error"]["code"] == "draft_conflict" and lost["error"]["details"]["snapshot"] == won["snapshot"]
    fork = await h.ok("post", f"{base}/fork", {"base": pk["snapshot"], "ops": mine})
    assert fork["id"] != pk["id"]
    f = await fetch(h, f"/projects/{p}/skill-packages/drafts/{fork['id']}/file", path="SKILL.md")
    assert "mine!" in f["text"] and "final" in (await fetch(h, f"{base}/file", path="SKILL.md"))["text"]
    # an edit made against bytes that are no longer there changes nothing
    r = await h.ok("post", f"{base}/save", {"token": won["token"], "ops": [EDIT]}, status=(409, 422, 400))
    assert r["error"]["code"] == "edit_stale"
    assert (await h.ok("get", base))["snapshot"] == won["snapshot"]


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = mode << 16
            zf.writestr(info, data)
    return buf.getvalue()


async def test_e04_studio_unsafe_import_fails_before_any_draft_and_preview_is_inert(api, tmp_path, monkeypatch):
    h, p = await blank(api)
    _, d, pk = await skill_draft(h, p)
    listed = [x["id"] for x in (await h.ok("get", f"/projects/{p}/skill-packages/drafts"))["drafts"]]
    before = sorted(str(x) for x in tmp_path.rglob("*"))
    for entries, code in (([("../escaped.txt", b"x", 0o100644)], "unsafe_path"),
                          ([("sample/SKILL.md", b"---\nname: sample\ndescription: x\n---\n", 0o100644),
                            ("sample/link", b"/etc/passwd", 0o120777)], "unsafe_link")):
        r = await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "archive", "name": "evil.zip",
                                                                        "base64": b64(_zip(entries))}, status=(400, 409, 422))
        assert r["error"]["code"] == code
    assert [x["id"] for x in (await h.ok("get", f"/projects/{p}/skill-packages/drafts"))["drafts"]] == listed
    assert sorted(str(x) for x in tmp_path.rglob("*")) == before
    assert (await h.ok("get", f"/drafts/{d['draft']}"))["body"]["entries"].keys() == {"SKILL.md", "assets/x.bin"}

    # an executable script and remote references are viewed, diffed and checked without a process or a socket
    def no(*a, **k):
        raise AssertionError("a process was started or a socket opened")
    md = (b"---\nname: sample\ndescription: x\n---\n![p](https://tracker.invalid/p.png)\n"
          b"<script>fetch('https://tracker.invalid/x')</script>\n[run](scripts/run.sh)\n")
    pk2 = await h.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "archive", "name": "sample.zip", "base64": b64(_zip(
        [("sample/SKILL.md", md, 0o100644), ("sample/scripts/run.sh", b"#!/bin/sh\ntouch /tmp/opencode/ui/ran\n", 0o100755)]))})
    for mod, attr in ((subprocess, "Popen"), (os, "system"), (socket, "socket"), (socket, "create_connection")):
        monkeypatch.setattr(mod, attr, no)
    b2 = f"/projects/{p}/skill-packages/drafts/{pk2['id']}"
    w = await h.ok("post", f"{b2}/working", {"ops": [], "file": "SKILL.md"})
    assert w["file"]["text"] == md.decode() and w["diagnostics"] == []
    assert (await h.ok("post", f"{b2}/check", {"snapshot": pk2["snapshot"]}))["ok"]
    monkeypatch.undo()  # before the event loop of the test closes


async def test_e05_studio_asset_and_mode_changes_each_invalidate_the_check_and_late_results_stay(api):
    h, p = await blank(api)
    _, d1, one = await skill_draft(h, p, "one")
    _, d2, two = await skill_draft(h, p, "two")
    for pk in (one, two):
        c = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{pk['id']}/check", {"snapshot": pk["snapshot"]})
        assert c["ok"] and c["current"]
    r1 = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{one['id']}/save", {"token": one["token"], "ops": [
        {"op": "edit", "path": "assets/x.bin", "edits": [{"start": 1, "end": 2, "replacementBase64": b64(b"\xfe")}]}]})
    r2 = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{two['id']}/save", {"token": two["token"], "ops": [
        {"op": "mode", "path": "assets/x.bin", "executable": True}]})
    for r, pk, sd in ((r1, one, d1), (r2, two, d2)):
        assert r["snapshot"] != pk["snapshot"] and r["check"] is None
        assert [s["checked"] for s in r["snapshots"] if s["snapshot"] == pk["snapshot"]] == [True]
        cur = await h.ok("get", f"/drafts/{sd['draft']}")
        e = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{pk['id']}/adopt",
                       {"snapshot": r["snapshot"], "draft": sd["draft"], "generation": cur["generation"]}, status=(409,))
        assert e["error"]["code"] == "not_checked"
    assert r1["snapshot"] != r2["snapshot"]
    late = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{two['id']}/check", {"snapshot": two["snapshot"]})
    assert late["snapshot"] == two["snapshot"] and late["current"] is False
    assert (await h.ok("get", f"/projects/{p}/skill-packages/drafts/{two['id']}"))["check"] is None
    # the mode change, checked and adopted, is the frozen revision's flag
    c = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{two['id']}/check", {"snapshot": r2["snapshot"]})
    assert c["ok"]
    cur = await h.ok("get", f"/drafts/{d2['draft']}")
    a = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{two['id']}/adopt",
                   {"snapshot": r2["snapshot"], "draft": d2["draft"], "generation": cur["generation"]})
    assert a["draft"]["body"]["entries"]["assets/x.bin"]["executable"] is True
    assert a["draft"]["body"]["entries"]["SKILL.md"]["sha256"] == ORIGINAL_SHA


async def test_skill_packages_are_scoped_to_the_project_and_its_principals(api, settings):
    h, p = await blank(api)
    _, _, pk = await skill_draft(h, p)
    q = (await h.ok("post", "/projects", {"name": "Other", "requestId": h.key("p")}))["project"]
    assert (await h.ok("get", f"/projects/{q}/skill-packages/drafts"))["drafts"] == []
    await h.ok("get", f"/projects/{q}/skill-packages/drafts/{pk['id']}", status=(404,))
    rv = Http(api, "author-a", json.loads(store.store_path("author-a", settings.state_dir).with_name(
        "author-a.sqlite3.principals.json").read_text())["local-reviewer"])
    await rv.ok("post", f"/projects/{p}/skill-packages/drafts", {"kind": "new", "name": "x", "description": "y"}, status=(403, 404))
    v = await h.ok("get", f"/projects/{p}/skill-packages/drafts/{pk['id']}/verification")
    assert v["available"] is False
    r = await h.ok("post", f"/projects/{p}/skill-packages/drafts/{pk['id']}/verification", {}, status=(409,))
    assert r["error"]["code"] == "VERIFICATION_UNAVAILABLE"
