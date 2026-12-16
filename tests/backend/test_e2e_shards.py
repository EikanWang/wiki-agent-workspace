"""The browser test shard planner (tests/frontend/shards.py, used by scripts/test.sh --e2e)."""

from __future__ import annotations

import importlib.util
import json

import pytest

from conftest import ROOT

SPLIT = "// e2e shard split: the tests from here on pass without the ones above\n"


@pytest.fixture
def shards(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("e2e_shards", ROOT / "tests" / "frontend" / "shards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "serial.spec.ts").write_text('test("a", () => {});\ntest("b", () => {});\n' + SPLIT + 'test("c", () => {});\n')
    for name in ("one", "two", "three"):
        (specs / f"{name}.spec.ts").write_text(f'test("{name}", () => {{}});\n')
    monkeypatch.setattr(mod, "SPECS", specs)
    monkeypatch.setattr(mod, "HISTORY", tmp_path / "durations.json")
    return mod


def test_a_spec_is_split_only_at_its_split_comments(shards):
    assert shards._parts(shards.SPECS / "serial.spec.ts") == [[1, 2], [4]]
    assert shards._parts(shards.SPECS / "one.spec.ts") == [[1]]


@pytest.mark.parametrize("n", [1, 2, 5, 6, 64])
@pytest.mark.parametrize("history", [{}, {"one.spec.ts": 0.0, "two.spec.ts": 0.0, "three.spec.ts": 0.0, "serial.spec.ts": 0.0}])
def test_every_part_is_in_exactly_one_shard_and_no_shard_is_empty(shards, n, history):
    # specs that took 0 s last time once left a shard without specs: Playwright then ran the whole suite in it
    shards.HISTORY.write_text(json.dumps(history))
    plan = shards.plan(n, 40000)
    assert len(plan) == min(n, 5)
    assert all(filters for _, _, filters in plan)
    filters = [f for _, _, fs in plan for f in fs]
    assert sorted(filters) == sorted({*filters})
    serial = str(shards.SPECS / "serial.spec.ts")
    assert sorted(filters) == sorted([f"{serial}:1", f"{serial}:2", f"{serial}:4"] + [str(shards.SPECS / f"{x}.spec.ts") for x in ("one", "two", "three")])
    assert len({port for port, _, _ in plan}) == len(plan)


def _report(*tests: tuple[str, int, str]) -> str:
    return json.dumps({"suites": [{"specs": [{"file": f, "line": line, "title": t} for f, line, t in tests]}]})


def test_check_fails_when_a_test_is_left_out_or_run_by_two_shards(shards, tmp_path, capsys):
    a, b = ("x.spec.ts", 1, "a"), ("x.spec.ts", 2, "b")
    run = tmp_path / "run"
    for i in (1, 2):
        (run / f"shard-{i}").mkdir(parents=True)
    (run / "list.json").write_text(_report(a, b))
    (run / "shard-1" / "report.json").write_text(_report(a))
    (run / "shard-2" / "report.json").write_text(_report(b))
    assert shards.check(run) == 0
    (run / "shard-2" / "report.json").write_text(_report())
    assert shards.check(run) == 1
    assert "not run by any shard: x.spec.ts:2 › b" in capsys.readouterr().out
    (run / "shard-2" / "report.json").write_text(_report(a, b))
    assert shards.check(run) == 1
    assert "run by 2 shards: x.spec.ts:1 › a" in capsys.readouterr().out
