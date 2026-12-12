"""The reference@4 parts of the live adapters that run without credentials: the Source gate's page scope from front
matter, and the trusted bench jobs assembled from the configured commands (one record per logical job, read back
through `perf.read_artifact`). GitHub writes need a real login and are not exercised here (docs/WORKFLOWS.md)."""

from __future__ import annotations

import shlex
import sys

import pytest

from backend.app.workflows.adapters import MeasurementError
from backend.app.workflows.live import CommandBench, front_scope


def test_front_matter_scope_forms():
    assert front_scope("---\ntitle: x\nscope: [R1, \"R2\"]\n---\nbody") == ["R1", "R2"]
    assert front_scope("---\nscope: R1, R2\n---\n") == ["R1", "R2"]
    assert front_scope("---\nscope:\n  - R1\n  - 'R2'\nother: 1\n---\n") == ["R1", "R2"]
    assert front_scope("# no front matter\nscope: R1") == []
    assert front_scope("---\ntitle: x\n---\n") == []


def _py(code: str) -> str:
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


def _req(**kw) -> dict:
    return {"phase": "candidate", "providerAccount": "me", "repositoryId": "123", "commit": "c1", "configId": "cfg",
            "device": "gpu0", "settings": {"driver": "1"}, "samples": 3, "correctness": True, "key": "run:L:1:validate#c",
            "workloads": [{"id": "T", "params": {"n": 1}}, {"id": "G", "params": {"n": 2}}]} | kw


async def test_a_job_is_assembled_from_measure_and_correctness_and_kept_per_key(tmp_path):
    count = tmp_path / "count"
    measure = _py(f"import json,sys,pathlib; p=pathlib.Path({str(count)!r}); p.write_text(str(int(p.read_text() or 0)+1) if p.exists() else '1'); "
                  "print(json.dumps({'samples': [1.0, 2.0, 3.0]}))")
    bench = CommandBench({"measure": measure + " {workload}", "correctness": _py("print('{\"passed\": true, \"results\": [{\"name\": \"unit\"}]}')")},
                         tmp_path)
    rec = await bench.run_job(_req())
    assert (rec["phase"], rec["commit"], rec["configId"], rec["device"], rec["settings"]) == ("candidate", "c1", "cfg", "gpu0", {"driver": "1"})
    assert set(rec["workloads"]) == {"T", "G"} and rec["workloads"]["T"]["samples"] == [1.0, 2.0, 3.0]
    assert rec["correctness"] == {"passed": True, "suites": ["unit"]}
    assert count.read_text() == "2"
    again = await bench.run_job(_req())  # a retry of the same logical job: its record, no second measurement
    assert again == rec and count.read_text() == "2"
    assert (await bench.read_artifact(rec["artifact"]))["measurementId"] == rec["measurementId"]
    other = await bench.run_job(_req(key="run:L:2:validate#c"))
    assert other["measurementId"] != rec["measurementId"]


async def test_a_job_command_gets_the_request_and_must_print_workloads(tmp_path):
    echo = _py("import json,sys; r=json.loads(sys.argv[1]); print(json.dumps({'workloads': {w['id']: {'samples': [5.0]*r['samples']} "
               "for w in r['workloads']}, 'correctness': {'passed': True, 'suites': ['s']}}))")
    bench = CommandBench({"job": echo + " {request}"}, tmp_path)
    rec = await bench.run_job(_req())
    assert rec["workloads"]["G"]["samples"] == [5.0, 5.0, 5.0] and rec["correctness"]["suites"] == ["s"]
    bad = CommandBench({"job": _py("print('{}')")}, tmp_path / "b")
    with pytest.raises(MeasurementError):
        await bad.run_job(_req())


async def test_patches_and_builds(tmp_path):
    build = _py("import json,sys; r=json.loads(sys.argv[1]); assert r['diff'] == 'd'; print(json.dumps({'head': 'h9', 'branch': 'perf/x'}))")
    bench = CommandBench({"build_candidate": build + " {request}"}, tmp_path)
    p = await bench.submit_patch({"runId": "r", "op": "o", "reservationId": "res-1", "planId": "p", "base": "b0", "diff": "d"})
    assert (await bench.patch_info(p["patchRef"]))["diff"] == "d"
    assert await bench.patch_info("patch-unknown") is None
    got = await bench.build_candidate({"base": "b0", "patch": p["patchRef"], "key": "k"})
    assert got == {"head": "h9", "branch": "perf/x"}
    assert bench.store.get("branch:h9")["data"]["branch"] == "perf/x"  # GhGitHub.open_pr opens the PR from it
    with pytest.raises(MeasurementError):
        await bench.build_candidate({"base": "other", "patch": p["patchRef"], "key": "k2"})
