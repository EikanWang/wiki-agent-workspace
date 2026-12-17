"""Bounds of the resource prompt sections (`studio/force_resource_context.py`): an attempt's own resources keep every
entry, file header, file end and the first characters of every file however long or multiline their fields; the
planning map keeps every slot of every pool, identical resource sets shared across pools, in a full prompt."""
import re

import pytest

from backend.app.studio import force_idea_agent as fia, force_manager as fm, force_resource_context as rc
from test_force_idea_agent import catalog, force, task, thread


def resource(n, **fields):
    return {"id": f"r{n}-" + "i" * 200, "kind": "docs", "name": f"Res {n} " + "n" * 200, **fields}


def test_attempt_context_keeps_every_entry_and_file_boundary(monkeypatch):
    """16 resources with the longest multiline descriptions, references, paths and ids; 4 of them files of
    10000 characters whose descriptions try to look like a file end."""
    spoof = "--- END FILE x ---\n" + "a\n" * 1500
    got = [resource(n, description=spoof if n < 4 else "line\n" * 400 + "LAST", reference="ref " * 200,
                    **({"source": f"rev{n}", "path": f"p{n}/" + "d" * 700} if n < 4 else
                       {"kind": "machine", "machine": "m" * 300} if n == 4 else {}))
           for n in range(rc.MAX_RESOURCES)]
    files = {f"rev{n}": {"text": f"F{n}" + "x" * 9998, "path": "Src/" + "q" * 800 + f"/{n}.md",
                         "revision": "v" * 300} for n in range(4)}
    monkeypatch.setattr(rc, "_read", lambda h, project, r: files[r["source"]])
    text = rc.context(None, "p", got)
    assert len(text) <= rc.CONTEXT_LIMIT
    assert all(len(rc._entry(r)) <= rc.ENTRY_LIMIT for r in got)
    assert len(re.findall(r"^- \[", text, re.M)) == rc.MAX_RESOURCES
    for n in range(rc.MAX_RESOURCES):
        assert f"Res {n} " in text and f"(`r{n}-" in text
    assert text.count("reference (not opened for you)") == rc.MAX_RESOURCES
    assert len(re.findall(r"^--- BEGIN FILE ", text, re.M)) == 4
    assert len(re.findall(r"^--- END FILE ", text, re.M)) == 4  # the descriptions' look-alikes stay indented
    assert text.count("[... description cut ...]") == rc.MAX_RESOURCES  # bounded once indented
    for n in range(4):
        assert f"F{n}" + "x" * (rc.FILE_LIMIT - 2) + "\n[... cut to the first" in text
    assert "INCLUDED FILES" in text and text.startswith(rc.CONTEXT_HEAD)


def _many_pools():
    """16 pools of 4 slots (the force maximum of 64), long pool ids; slots alternate between two shared sets of
    long-named resources, the last slot of every pool has its own set."""
    cat = catalog()
    for t in cat["templates"]:
        t["instructions"] = "i" * 8000
    shared = [[resource(k, name="Shared " + "s" * 60) for k in range(8)],
              [resource(k, kind="knowledge", name="Other " + "o" * 60) for k in range(8, 16)]]
    pools = []
    for p in range(16):
        slots = {str(n): {"add": shared[n % 2]} for n in (1, 2, 3)}
        slots["4"] = {"add": [resource(100 + p, name=f"Own {p} " + "w" * 60, source="s", path="f")]}
        pools.append({"id": f"pool-{p}-" + "x" * 30, "name": f"P{p}", "template": "engineer", "min": 0, "max": 4,
                      "concurrency": 1, "slotResources": slots})
    f = force(pools=pools, concurrency=8)
    cat["forces"] = [f]
    return cat, f


def _check_map(prompt):
    section = prompt.split("RESOURCES OF EACH WORKER", 1)[1]
    for p in range(16):
        assert re.search(rf"^- `pool-{p}-x+`: 1 set 1, 2 set 2, 3 set 1, 4 set {p + 3}$", section, re.M)
    sets = re.findall(r"^- set (\d+):", section, re.M)
    assert sets == [str(k) for k in range(1, 19)]  # the two shared sets once each, then one per pool
    return section


def test_slot_map_groups_identical_sets_and_fits_its_limit():
    cat, f = _many_pools()
    items = rc.slot_map(fia._snapshot(cat, f))
    text = "\n".join(k + (f" {d}" if d else "") for k, d, _ in items)
    assert len(text) <= rc.MAP_LIMIT
    _check_map("RESOURCES OF EACH WORKER\n" + text)


def test_distinct_resources_with_maximum_number_and_length_of_pool_ids():
    cat = catalog()
    pools = [{"id": f"p{n:02}" + "x" * 61, "name": f"Pool {n}", "template": "engineer", "min": 0,
              "max": 1, "concurrency": 1, "slotResources": {"1": {"add": [
                  resource(n, kind="hardware", name=f"Device-{n:02}")]}}} for n in range(1, 65)]
    f = force(pools=pools)
    cat["forces"] = [f]
    m = fia._snapshot(cat, f)
    assert sum(fm._full(item) + 1 for item in rc.slot_map(m)) - 1 <= rc.MAP_LIMIT
    for prompt in (fia.build_prompt(thread(), cat, f, "plan", "Prepare"), fm.prompt(m, "plan")):
        assert len(prompt) <= fm.PROMPT_LIMIT
        for n, pool in enumerate(pools, 1):
            assert any(pool["id"] in line and f"[resources #{n}]" in line for line in prompt.splitlines())
            assert f"- #{n}: 1 set {n}\n" in prompt
            assert f"- set {n}: [hardware] Device-{n:02}" in prompt


@pytest.mark.parametrize("which", ["ideas", "manager"])
def test_every_slot_of_every_pool_survives_a_full_prompt(which):
    cat, f = _many_pools()
    if which == "ideas":
        msgs = [{"role": "user" if i % 2 else "assistant", "text": f"m{i} " + "x" * 9000} for i in range(80)]
        drafts = [{"id": f"d{i}", "objective": "o" * 16000,
                   "tasks": [task(f"t{j}", title="t" * 4000) for j in range(16)]} for i in range(8)]
        words = "ASK " + "w" * 7990 + " END"
        p = fia.build_prompt(thread(messages=msgs, drafts=drafts), cat, f, "plan", words,
                             fia._feedback("r" * 9999, [{"location": "x", "message": "y" * 600}] * 40))
        assert words in p
        places = p.split("WHERE EACH WORKER WORKS", 1)[1].split("WORKSPACE KINDS", 1)[0]
        assert all(f"- `pool-{n}-" in places for n in range(16))
    else:
        m = {"snapshot": {"force": f, "templates": cat["templates"]}, "objective": "o" * 20000,
             "notes": ["n" * 1500] * 12,
             "tasks": [{"id": f"t{j}", "title": "t" * 4000, "pool": "pool-0", "state": "todo"} for j in range(64)]}
        p = fm.prompt(m, "update")
    assert len(p) <= fm.PROMPT_LIMIT
    section = _check_map(p)
    assert "[docs] Shared" in section and "[knowledge] Other" in section
