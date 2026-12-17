"""Role and worker resources through catalog saves, discussion, planning and dispatch."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.app.errors import ApiError
from backend.app.studio import (force_catalog as fc, force_idea_agent, force_manager,
                                force_resource_context as rc, force_runner, machine, service, sources)
import test_force_catalog
import test_force_runner
from test_force_catalog import basic, force, save
from test_force_runner import _app, attempt, mission, template

st = test_force_catalog.st
stubs = test_force_runner.stubs


def item(key, kind="hardware", **fields):
    return {"id": key, "kind": kind, "name": key.title(), **fields}


def store(st, resources, templates=None, team=None):
    return st.w(fc.save, st.actor, st.project, {
        "generation": st.r(fc.catalog, st.actor, st.project)["generation"],
        "templates": templates or basic(st), "forces": [team or force()],
        "roleResources": resources, "requestId": st.key("resources")})


def test_role_defaults_version_launch_and_legacy_save(st):
    rev = st.role["revision"]
    roles = {rev: [item("memory", description="24 GB")], st.untitled["revision"]: [item("other")]}
    first = store(st, roles)
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", first["generation"])
    assert snap["roleResources"] == {rev: roles[rev]}
    assert save(st, basic(st), [force()])["roleResources"] == roles
    roles[rev][0]["description"] = "48 GB"
    assert store(st, roles)["forces"][0]["version"] == 2
    assert snap["roleResources"][rev][0]["description"] == "24 GB"
    assert store(st, {})["roleResources"] == {}


@pytest.mark.parametrize("recipient", ["none", "manager", "slot"])
def test_only_assigned_sources_are_required_at_launch(st, tmp_path, recipient):
    source = st.component("source", "Guide", {**sources.empty(), "location": str(tmp_path)})
    guide = item("guide", "docs", source=source["revision"], path="setup.md")
    templates = basic(st)
    if recipient != "manager":
        templates[0]["resources"] = {"remove": ["guide"]}
    team = force()
    team["pools"][0]["slotResources"] = {str(n): {"remove": ["guide"]} for n in (1, 2)
                                        if n == 1 or recipient != "slot"}
    cat = store(st, {st.role["revision"]: [guide]}, templates, team)
    st.w(service.archive, st.actor, source["definition"])
    if recipient == "none":
        assert st.r(fc.snapshot, st.actor, st.project, "f1", cat["generation"])["force"]["id"] == "f1"
    else:
        with pytest.raises(ApiError) as error:
            st.r(fc.snapshot, st.actor, st.project, "f1", cat["generation"])
        assert error.value.code == "source_unavailable"


def test_slot_planning_shows_capabilities_and_dispatch_reads_only_own_files(st, tmp_path):
    source = st.component("source", "Manual", {**sources.empty(), "location": str(tmp_path), "scope": "pinned"})
    guide = item("guide", "docs", source=source["revision"], path="setup.md", reference="private location")
    roles = {st.role["revision"]: [guide]}
    templates = basic(st)
    templates[0]["resources"] = {"remove": ["guide"]}
    templates[1]["resources"] = {"add": [item("gpu", description="private specs")]}
    team = force()
    team["pools"][0]["slotResources"] = {"2": {"remove": ["guide"], "add": [item("lab", "machine", machine="node2")]}}
    cat = store(st, roles, templates, team)
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", cat["generation"])
    m = {"snapshot": snap, "objective": "Test"}
    for prompt in (force_manager.prompt(m, "plan"), force_idea_agent.build_prompt({}, cat, team, "discuss", "Plan")):
        assert "Guide, file included" in prompt and "Lab, runs on a machine" in prompt
        assert "setup.md" not in prompt and "private" not in prompt and "node2" not in prompt
    assert not rc.for_attempt(m, None, {"template": "boss"})
    first, second = [rc.for_attempt(m, {}, {"template": "dev", "worker": f"devs:{n}"}) for n in (1, 2)]
    assert rc.machine_of(second) == "node2" and rc.machine_of(first) is None
    assert "private specs" in rc.context(None, st.project, second)
    host = SimpleNamespace(session=SimpleNamespace(read=st.r))
    with pytest.raises(ApiError, match="Guide"):
        rc.context(host, st.project, first)
    (tmp_path / "setup.md").write_text("a" * 4000 + "omitted")
    text = rc.context(host, st.project, first)
    assert "a" * 4000 in text and "omitted" not in text and "private location" in text


@pytest.mark.parametrize("path", ["../doc", "/doc", "a//b", ".git/config", ""])
def test_reject_invalid_or_excluded_source_path(st, tmp_path, path):
    source = st.component("source", "Manual", {**sources.empty(), "location": str(tmp_path)})
    with pytest.raises(ApiError) as error:
        store(st, {st.role["revision"]: [item("manual", "knowledge", source=source["revision"], path=path)]})
    assert error.value.code in ("invalid_path", "source_file_hidden")


@pytest.mark.parametrize("case,code", [("same", "duplicate_id"), ("machines", "too_many_machines"),
                                        ("workspace", "machine_workspace"), ("unknown", "source_unavailable"),
                                        ("role", "role_unavailable"), ("kind", "resource_binding")])
def test_reject_conflicting_resources(st, case, code):
    templates = basic(st)
    base = item("host", "machine", machine="lab")
    if case == "same":
        templates[1]["resources"] = {"add": [base]}
    if case == "machines":
        templates[1]["resources"] = {"add": [item("two", "machine", machine="lab2")]}
    if case == "workspace":
        templates[1]["workspace"] = "shared"
    if case == "unknown":
        base = item("file", "docs", source=st.role["revision"], path="intro")
    if case == "kind":
        base["kind"] = "other"
    with pytest.raises(ApiError) as error:
        store(st, {st.wf["revision"] if case == "role" else st.role["revision"]: [base]}, templates)
    assert error.value.code == code


async def test_reserve_on_registered_machine_and_no_fallback(running_app, settings, stubs, monkeypatch):
    ctx, host, project, work, _ = await _app(running_app, settings)
    worker = template("dev", work)
    worker["resources"] = {"add": [item("host", "machine", machine="lab")]}
    m = mission(project, [worker])
    task = {"id": "job", "title": "Check"}
    with pytest.raises(ApiError) as error:
        await asyncio.to_thread(force_runner.launch, ctx, host, m, task, attempt("a1", "dev"))
    assert error.value.code == "machine_unknown"
    monkeypatch.setattr(machine, "_dev", lambda ctx: SimpleNamespace(host=lambda name: SimpleNamespace(kind="machine")))
    reserved = await asyncio.to_thread(force_runner.launch, ctx, host, m, task, attempt("a2", "dev"))
    assert reserved["workspace"] == ""
    assert machine.of_run(host, reserved["run"])["name"] == "lab"
    definition = host.session.read(lambda db: db.execute("SELECT def_id FROM revision WHERE rev_id=?", (work,)).fetchone()[0])
    fields = dict(envScript="/lab/env.sh", workDir="/lab/jobs", timeoutSeconds=321)
    for aid, assigned in [("a3", "lab"), ("a4", "other")]:
        host.session.write(machine.set_assignment, service.OWNER, definition, dict(machine=assigned, **fields))
        reserved = await asyncio.to_thread(force_runner.launch, ctx, host, m, task, attempt(aid, "dev"))
        expected = fields if assigned == "lab" else dict(envScript="", workDir="", timeoutSeconds=machine.DEFAULT_TIMEOUT)
        assert machine.of_run(host, reserved["run"]) == dict(name="lab", **expected)
