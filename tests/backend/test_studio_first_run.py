"""The U01 first-run tool (`docs/studio/ms1/tools/first_run.py`): its drawn workflows are the tested S4W sign-off and
S4P graphs, and the whole record runs green through the public routes of an in-process server (MS1 U01)."""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from backend.app.studio import store

import test_studio_perf as perf
import test_studio_wiki as wiki

TOOL = Path(__file__).resolve().parents[2] / "docs" / "studio" / "ms1" / "tools" / "first_run.py"
S = "/api/v1/studio"


def tool():
    spec = importlib.util.spec_from_file_location("first_run", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_drawn_workflows_are_the_tested_graphs_and_the_last_save_is_the_graph():
    fr = tool()
    a = {n: f"rev-{n}" for n in wiki.ROLE}
    assert fr.canon(fr.wiki_graph({**a, "subject": "rev-s"})) == fr.canon(wiki.signoff_graph(a, "rev-s"))
    pa = {"propose": "rev-p", "implement": "rev-i"}
    assert fr.canon(fr.perf_graph(pa)) == fr.canon(perf.graph(pa))
    assert fr.perf_rows() == perf.fixture_rows() and fr.SETUP == perf.SETUP
    assert fr.wiki_rows("initial") == wiki.rows("initial") and fr.wiki_rows("correction") == wiki.rows("correction")
    steps = fr.draw_steps(fr.perf_graph(pa))
    assert steps[0]["nodes"] == {} and fr.canon(steps[-1]) == fr.canon(fr.perf_graph(pa))
    assert len({fr.canon(s) for s in steps}) == len(steps)  # every save changes the draft


class Bridge:
    """The tool's synchronous transport over the in-process app (the tool runs in a worker thread)."""

    def __init__(self, api, loop):
        self.api, self.loop = api, loop

    def request(self, method, path, body=None, headers=None):
        async def go():
            url = "/api/v1" + path
            if method == "GET":
                return await self.api.get(url, headers=headers or {})
            return await getattr(self.api, method.lower())(url, json=body if body is not None else {},
                                                          headers=headers or {})
        r = asyncio.run_coroutine_threadsafe(go(), self.loop).result(120)
        return r.status_code, r.json()


async def test_the_first_run_record_passes_against_an_in_process_server(api, settings, tmp_path):
    for name in ("diagnostic", "author-wiki", "author-perf"):
        assert (await api.post(f"{S}/stores/{name}/init")).status_code == 200
    r = await api.post(f"{S}/stores/diagnostic/packs", json={"packs": ["wiki", "perf"]})
    assert r.status_code == 200, r.text
    tokens = json.loads(store.store_path("diagnostic", settings.state_dir).with_suffix(".sqlite3.principals.json")
                        .read_text())
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    (manifests / "build-manifest.json").write_text(json.dumps({"sourceRevision": "test", "dirty": False}))
    (manifests / "catalog-manifest.json").write_text("{}")
    out = tmp_path / "first-run.txt"
    fr = tool()
    bridge = Bridge(api, asyncio.get_running_loop())
    code = await asyncio.to_thread(fr.first_run, bridge, tokens["local-reviewer"], manifests, out)
    text = out.read_text()
    assert code == 0, text
    sys.path.insert(0, str(TOOL.parent))
    try:
        import assemble
        import trace_map
    finally:
        sys.path.remove(str(TOOL.parent))
    sections = assemble.m0_sections(text)  # as the assembler reads the record
    assert list(sections) == [f"## {t}" for t, _ in fr.SECTIONS]
    assert all(body.rstrip().endswith("[exit 0]") for body in sections.values()), text
    cited = [r[1] for r in trace_map.ROWS["NATIVE/FREEZE"][1] if isinstance(r, tuple) and r[0] == "firstrun"]
    assert cited == list(sections)
    assert "observed oracle: completed / approved, C7@E12@2 / C9@E14@1" in text
    assert "observed oracle: completed / target_met, 100→76→69 µs, 2 promotions" in text
    assert tokens["local-reviewer"] not in text
