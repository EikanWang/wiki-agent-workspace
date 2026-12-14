"""The V7 author demonstration (requirements START_HERE "Verification"), reproducible and offline.

Every model, wiki, GitHub, bench and agent CLI in it is SIMULATED: the scripted fixtures of the app and the fake agent
CLIs of the test suite (tests/fakes). No result in it is a performance claim. It runs the real app (the same code as
the server, through its HTTP API, in-process) on a new temporary state directory and prints what each step observed:

1. a new metric (L2 hit rate) added to the profile without changing the Analyst's input, then selected for that one
   call by an explicit mapping (a new revision); the server restarts; the saved prior revision is reopened and its
   old run still shows its original input;
2. a nested retry: optimize → round-cycle → candidate, where the first child attempt (99 µs) is retried;
3. evidence invalidation: a stale wiki summary invalidates the two claims that cite it;
4. recovery without duplicate advancement: the executor restarts while the optimization waits for a merge, and the
   merge notification delivered twice advances the loop once;
5. the migrations this version adds; an existing schema 2 and schema 3 project reopen and run unchanged.

    .venv/bin/python tests/acceptance/author_demo_v7.py [--out DIR]

It exits 0 when every step showed what it should, 1 otherwise; `--out` also writes the transcript as demo.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "backend"))

W = "/api/v1/workflows"
STEPS: list[dict[str, Any]] = []


def step(title: str, ok: bool, **observed: Any) -> None:
    STEPS.append({"step": title, "ok": bool(ok), "observed": observed})
    print(f"{'OK  ' if ok else 'FAIL'} {title}")
    for k, v in observed.items():
        print(f"       {k}: {json.dumps(v, ensure_ascii=False)[:300]}")


async def main(out: Path | None) -> int:
    tmp = Path(tempfile.mkdtemp(prefix="waw-v7-demo-"))
    fake = tmp / "fake-agent-state"
    fake.mkdir()
    os.environ["FAKE_AGENT_STATE"] = str(fake)
    os.environ.setdefault("CODEX_HOME", str(tmp / "codex-home"))
    os.environ.setdefault("ANTIGRAVITY_HOME", str(tmp / "antigravity-home"))
    import httpx

    from backend.app import instructions
    from backend.app.main import create_app
    from conftest import ORIGIN, Api, make_settings, make_workspace

    (tmp / "opencode-config").mkdir()
    instructions.opencode_config_dir = lambda: tmp / "opencode-config"
    instructions.cache_dir = lambda: tmp / "isolation-cache"
    instructions._claude_md = lambda: tmp / "claude-home" / "CLAUDE.md"
    ws = tmp / "workspace"
    make_workspace(ws)
    settings = make_settings(tmp, ws)
    print(f"state directory (temporary): {settings.state_dir}\nall services below are SIMULATED (scripted fixtures)\n")

    async def boot():
        app = create_app(settings)
        life = app.router.lifespan_context(app)
        await life.__aenter__()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, timeout=120)
        api = Api(client)
        assert (await api.login()).status_code == 200
        return app, life, client, api

    app, life, client, api = await boot()
    try:
        # ------------------------------------------------------------------ 1. new metric, explicit mapping
        from backend.app.workflows.native import profile

        wf = f"{W}/{profile.WORKFLOW}"
        await api.post(f"{W}/templates/{profile.WORKFLOW}")
        run_a = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
        in_a = (await api.get(f"{W}/runs/{run_a['id']}")).json()["invocations"][0]["input"]
        step("1a run revision 1 (A): the Analyst gets latency and the bandwidth counter", run_a["status"] == "completed"
             and [c["id"] for c in in_a["profile"]["counters"]] == ["bandwidth"], run=run_a["id"], analystInput=in_a)
        v1 = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
        grown = json.loads(json.dumps(v1["value"]))
        grown["counters"].append({"id": "l2_hit", "value": 87, "unit": "%"})
        v2 = (await api.post(f"{wf}/values", json={"name": "profile", "value": grown, "base": v1["id"]})).json()
        run_a2 = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial", "values": {"profile": v2["id"]}})).json()
        in_a2 = (await api.get(f"{W}/runs/{run_a2['id']}")).json()["invocations"][0]["input"]
        revs = [r["revision"] for r in (await api.get(wf)).json()["revisions"]]
        step("1b new metric: L2 hit rate is a new value version; the graph and the Analyst's input are unchanged",
             v2["version"] == 2 and revs == [1] and in_a2 == in_a, value=v2["id"], revisions=revs)
        pv = (await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"],
                                                     "valueId": v2["id"]})).json()
        cb = (await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"]})).json()
        step("1c explicit mapping: preview, then Commit binding saves revision 2 (release profile-demo@2)",
             pv["ok"] and cb["created"] and cb["definition"]["revision"] == 2,
             preview=pv["value"], binding=cb["binding"]["to"])
        run_b = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-reordered"})).json()
        in_b = (await api.get(f"{W}/runs/{run_b['id']}")).json()["invocations"][0]["input"]
        step("1d run revision 2 (B): only this call now gets L2 hit rate",
             run_b["revision"] == 2 and [c["id"] for c in in_b["profile"]["counters"]] == ["bandwidth", "l2_hit"],
             run=run_b["id"], analystInput=in_b)

        # restart: a new app on the same state directory
        await client.aclose()
        await life.__aexit__(None, None, None)
        app, life, client, api = await boot()
        old = (await api.get(f"{W}/runs/{run_a['id']}")).json()
        rev1 = (await api.get(f"{wf}?revision=1")).json()["definition"]
        again = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded", "revision": 1})).json()
        in_again = (await api.get(f"{W}/runs/{again['id']}")).json()["invocations"][0]["input"]
        step("1e after a restart: the saved prior revision reopens, the old run shows its original input, and "
             "revision 1 still runs with its own pin",
             old["invocations"][0]["input"] == in_a and rev1.get("revision") == 1 and again["revision"] == 1
             and in_again == in_a, reopened={"revision": rev1.get("revision"), "registry": rev1.get("registry")},
             oldRunInput=old["invocations"][0]["input"])

        # ------------------------------------------------------------------ 2. nested retry
        await api.post(f"{W}/templates/optimize")
        run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
        tree = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()["tree"]
        rounds = [(c["path"], [g["path"] for g in c["children"]]) for c in tree["children"]]
        attempts = sum(len(g) for _, g in rounds)
        data = (await api.get(f"{W}/runs/{run['id']}/data")).json()
        verified = [v.get("value") for v in data["versions"] if v["data"] == "verified"]
        step("2  nested retry: two rounds of round-cycle, three candidate attempts (the 99 µs attempt is retried); the "
             "parent receives only the verified 76 and 69 µs",
             (run["status"], run["exitReason"]) == ("completed", "target_met") and len(rounds) == 2 and attempts == 3
             and verified == [76, 69], run=run["id"], tree=rounds, parentVerifiedUs=verified)

        # ------------------------------------------------------------------ 3. evidence invalidation
        from backend.app.db import Database
        from backend.app.workflows import fixtures4 as fx4
        from backend.app.workflows.engine import Engine
        from backend.app.workflows.fixtures import autopilot_drive

        db = Database(tmp / "domain.sqlite3")
        db.migrate()
        eng = Engine(db)
        rid = fx4.start_fixture(eng, "wiki4")
        await autopilot_drive(eng, rid)
        st = eng.load(rid).state
        stale = [f for f in st["findings"] if f["type"] == "SOURCE_STALE"]
        first = {d["claimId"]: d["decision"] for d in st["claimDecisions"] if d["draftRevision"] == 1}
        step("3  evidence invalidation: the stale release summary E12@1 invalidates claims C7 and C9; both are "
             "rewritten on E12@2 and approved", eng.load(rid).status == "completed" and len(stale) == 1
             and stale[0]["claimIds"] == ["C7", "C9"] and first == {"C7": "rejected", "C9": "rejected"},
             run=rid, finding=stale[0] if stale else None, firstDraftDecisions=first)

        # ------------------------------------------------------------------ 4. recovery, no duplicate advancement
        from test_workflows_perf4 import count, output, restart, start, world

        rid = start(eng, "perf4")
        waiting = await eng.drive(rid)
        eng2 = restart(db)  # the executor restarts while the run waits for the merge
        w = world(eng2, rid)
        w.do("merge", "opt-1")
        a = await w.notify(eng2, rid, "opt-1", delivery_id="dlv-merge-1")
        b = await w.notify(eng2, rid, "opt-1", delivery_id="dlv-merge-1")
        promoted = count(db, rid, "repeat", "promote", "continue")
        end = await autopilot_drive(eng2, rid)
        o = output(db, rid)
        step("4  recovery: restart while waiting; the merge delivered twice resumes once and advances once",
             waiting == "waiting" and a["resumed"] == [rid] and b["duplicate"] and b["resumed"] == [] and promoted == 1
             and end == "completed" and [p["to"] for p in o["promotions"]] == ["m1", "m2"],
             first=a, duplicate=b, advancementsAfterMerge1=promoted, promotions=[p["to"] for p in o["promotions"]],
             note="scripted bench and GitHub: no performance improvement is claimed")

        # ------------------------------------------------------------------ 5. migrations, existing projects
        from backend.app.workflows.fixtures import TEMPLATES_DIR

        added = sorted(p.name for p in (ROOT / "backend" / "migrations" / "versions").glob("003[1-4]_*.py"))
        tpl2 = json.loads((TEMPLATES_DIR / "wiki-evidence-review.json").read_text("utf-8"))
        imp = (await api.post(f"{W}/import", json={"text": json.dumps(tpl2)})).json()
        await api.post(f"{W}/templates/latency-canvas")
        tpl3 = (await api.get(f"{W}/latency-canvas")).json()["definition"]
        reopened = {}
        for wid, tpl, body in (("wiki-evidence-review", tpl2, {"mode": "fixture"}), ("latency-canvas", tpl3, {})):
            got = (await api.get(f"{W}/{wid}")).json()["definition"]
            r = (await api.post(f"{W}/{wid}/runs?wait=true", json=body)).json()
            reopened[wid] = {"schemaVersion": got.get("schemaVersion"), "unchanged": got == tpl, "run": r["status"]}
        step("5  migrations: four additive database migrations, no definition migration; a schema 2 and a schema 3 "
             "project are stored and reopened byte-for-byte as imported and run as before",
             len(added) == 4 and imp["definition"] == tpl2
             and all(v["unchanged"] and v["run"] == "completed" for v in reopened.values())
             and [v["schemaVersion"] for v in reopened.values()] == [2, 3],
             databaseMigrations=added, reopened=reopened,
             note="schema 1 imports are upgraded once through the compatibility manifest; no stored definition is rewritten")
    finally:
        await client.aclose()
        try:
            await life.__aexit__(None, None, None)
        except Exception:
            pass
        try:
            app.state.ctx.terminals.tmux.kill_server()
        except Exception:
            pass
    ok = all(s["ok"] for s in STEPS)
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "demo.json").write_text(json.dumps({"simulated": True, "ok": ok, "steps": STEPS}, indent=1, default=str))
    print(f"\n{'demo OK' if ok else 'demo FAILED'}: {sum(s['ok'] for s in STEPS)}/{len(STEPS)} steps")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path)
    sys.exit(asyncio.run(main(ap.parse_args().out)))
