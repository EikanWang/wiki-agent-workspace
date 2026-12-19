"""Engineering issues through Studio Task Forces (backend/app/engineering_force.py): real store, real mission driver
and workflow engine, real Git worktrees; only each worker's reply is scripted (it acts in its own worktree)."""
import asyncio
import json
import os
import shlex
import shutil
import signal
import subprocess
import threading
import tracemalloc
from pathlib import Path

import pytest

from backend.app import engineering_force as ef
from backend.app.errors import ApiError
from backend.app.studio import force_runtime, host, service

GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(cwd, *args) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.txt").write_text("v1\n")
    (repo / ".gitignore").write_text("build/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


class Workers:
    """Scripted replies: `engineer(ws, n, attempt)` / `qa(ws, n, attempt)` act in the worktree and return the reply."""

    def __init__(self, monkeypatch, engineer, qa):
        self.runs: dict[str, tuple[str, dict, str]] = {}
        self.done: dict[str, dict] = {}
        self.counts = {"implement": 0, "verify": 0}
        self.seen: list[tuple[str, str, str]] = []  # (task, attempt id, HEAD when the run started)
        self.behaviour = {"implement": engineer, "verify": qa}
        launch, original = force_runtime.force_runner.launch, force_runtime.force_runner.outcome

        def record(ctx, h, m, t, a):
            got = launch(ctx, h, m, t, a)
            if t is not None and got["run"] not in self.runs:
                self.runs[got["run"]] = (t["id"], dict(a), got["workspace"])
            return got

        def outcome(h, rid):
            if rid not in self.runs:
                return original(h, rid)
            if rid not in self.done:
                real = original(h, rid)
                if real["status"] != "completed":
                    return real
                tid, a, ws = self.runs[rid]
                self.counts[tid] += 1
                self.seen.append((tid, a["id"], git(ws, "rev-parse", "HEAD")))
                self.done[rid] = self.behaviour[tid](Path(ws), self.counts[tid], a)
            return self.done[rid]

        monkeypatch.setattr(force_runtime.force_runner, "launch", record)
        monkeypatch.setattr(force_runtime.force_runner, "outcome", outcome)


def commit(ws: Path, name="fix.txt", text="fixed\n") -> str:
    (ws / name).write_text(text)
    git(ws, "add", name)
    git(ws, "commit", "-qm", f"change {name}")
    return git(ws, "rev-parse", "HEAD")


def good_engineer(ws, n, a):
    sha = commit(ws, f"fix{n}.txt")
    return {"status": "completed", "output": f"Fixed it.\nCommit: {sha}\nEvidence: unit tests pass"}


def good_qa(ws, n, a):
    sha = git(ws, "rev-parse", "HEAD")
    return {"status": "completed", "output": f"Verdict: PASS\nEvidence: {sha} pytest: 3 passed"}


@pytest.fixture
async def env(running_app, tmp_path):
    app = await running_app()
    r = await app.api.post("/api/v1/studio/stores/default/init", json={"requestId": service.new_id()})
    assert r.status_code in (200, 201), r.text
    r = await app.api.post("/api/v1/studio/stores/default/projects",
                           json={"requestId": service.new_id(), "name": "Eng " + service.new_id()[:6]})
    assert r.status_code in (200, 201), r.text
    project = r.json()["project"]
    team = await ef.provision(app.app, project)
    repo = make_repo(tmp_path)
    spec = {"id": "repo-" + service.new_id()[:8], "slug": "acme/widget", "path": str(repo), "base": "main",
            "project_id": project, "team_id": team["team_id"],
            "setup": 'mkdir -p build && echo "$WAW_ENGINEERING_ROLE" > build/setup-ran && touch .setup-stamp'}
    yield app, spec, team


def item(n=1, **kw):
    return {"id": "issue-7", "title": "Widget crashes on empty input", "body": "Steps: run it with no input.",
            "number": 7, "url": "https://github.invalid/acme/widget/issues/7", "feedback": "", "attempt": n, **kw}


async def until_done(app, repo, it, limit=600):
    res = None
    for _ in range(limit):
        res = await ef.inspect_mission(app.app, repo, it)
        if res["status"] != "running":
            return res
        await asyncio.sleep(0.05)
    raise AssertionError(res)


def mission(app, repo, it):
    h = host.host_for(app.ctx.settings.state_dir / "agent-studio" / "default.sqlite3")
    mid = h.session.read(ef._lookup, ef._key(repo, it))
    return h, h.session.read(force_runtime._load, repo["project_id"], mid)


async def test_issue_goes_to_engineer_then_independent_qa(env, monkeypatch):
    app, repo, team = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    assert {"project_id": repo["project_id"], "team_id": team["team_id"]}.items() <= next(
        t for t in await ef.teams(app.app) if t["team_id"] == team["team_id"]).items()
    it = item()
    a, b = await asyncio.gather(ef.launch(app.app, repo, it), ef.launch(app.app, repo, it))
    assert a == b
    res = await until_done(app, repo, it)
    base = git(repo["path"], "rev-parse", "main")
    assert res["status"] == "verified", res
    assert res["base_sha"] == base and res["branch"] == f"waw-force/{a}/implement"
    assert git(repo["path"], "rev-parse", res["branch"]) == res["commit"] != base
    assert res["commit"] in res["evidence"] and "3 passed" in res["evidence"]
    assert await ef.launch(app.app, repo, it) == a  # a replay finds the same mission
    assert (await ef.inspect_mission(app.app, repo, it))["commit"] == res["commit"]
    h, m = mission(app, repo, it)
    eng_ws, qa_ws = ef._worktree(app.ctx, h, m, "implement"), ef._worktree(app.ctx, h, m, "verify")
    assert eng_ws != qa_ws
    assert (eng_ws / "build/setup-ran").read_text().strip() == "engineer"
    assert (qa_ws / "build/setup-ran").read_text().strip() == "qa"
    assert [(t, head) for t, _, head in w.seen] == [("implement", base), ("verify", res["commit"])]
    assert git(qa_ws, "status", "--porcelain") == "?? .setup-stamp"
    assert "Widget crashes on empty input" in m["objective"] and "#7" in m["tasks"][0]["title"]
    assert m['tasks'][1]['attempts'][0]['observedHead'] == m['engineering']['handoffs'][0]['observed'] == res['commit']
    assert ef.QA_FORMAT in m['tasks'][1]['criteria'] and ef.QA_FORMAT in m['tasks'][1]['title']


async def test_resumed_qa_dispatch_checks_head_before_provider(env, running_app, monkeypatch):
    from backend.app.studio.impls.core import ExpressionProvider
    app, repo, _ = env
    workers = Workers(monkeypatch, good_engineer, good_qa)
    drive = force_runtime.runs.drive
    held = asyncio.Event()

    async def hold_qa(h, rid):
        if workers.runs.get(rid, ('',))[0] == 'verify':
            held.set()
            await asyncio.Future()
        return await drive(h, rid)

    with monkeypatch.context() as patch:
        patch.setattr(force_runtime.runs, 'drive', hold_qa)
        await ef.launch(app.app, repo, item())
        async with asyncio.timeout(30):
            while not held.is_set():
                assert (await ef.inspect_mission(app.app, repo, item()))['status'] == 'running'
        h, m = mission(app, repo, item())
        ws = ef._worktree(app.ctx, h, m, 'verify')
        await app.stop()
    git(ws, 'reset', '--hard', 'HEAD^')
    called = []
    original = ExpressionProvider.answer

    def answer(*args, **kwargs):
        called.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(ExpressionProvider, 'answer', answer)
    again = await running_app()
    res = await until_done(again, repo, item())
    assert res['status'] == 'failed' and 'HEAD is' in res['detail'] and not called, res


async def test_replay_and_mismatch_fail_closed(env, monkeypatch):
    app, repo, _ = env
    Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    mid = await ef.launch(app.app, repo, it)
    with pytest.raises(ApiError) as e:
        await ef.launch(app.app, {**repo, "team_id": "another-team"}, it)
    assert e.value.status == 409
    for spec, issue in ((dict(repo, setup='exit 1'), it), (repo, dict(it, title='Different')),
                        (repo, dict(it, future_key={'new': True}))):
        with pytest.raises(ApiError) as mismatch:
            await ef.launch(app.app, spec, issue)
        assert mismatch.value.status == 409
    assert await ef.launch(app.app, dict(reversed(repo.items())), it) == mid
    missing = await ef.inspect_mission(app.app, repo, item(2))
    assert missing["status"] == "failed" and "No mission" in missing["detail"]
    other = await ef.inspect_mission(app.app, {**repo, "project_id": "elsewhere"}, it)
    assert other["status"] == "failed"
    h, m = mission(app, repo, it)

    def tamper(db):
        cur = force_runtime._load(db, repo["project_id"], mid)
        cur["engineering"]["item"] = "issue-8"
        force_runtime._store(db, cur)
    h.session.write(tamper)
    res = await ef.inspect_mission(app.app, repo, it)
    assert res["status"] == "failed" and "does not belong" in res["detail"]
    with pytest.raises(ApiError) as e:
        await ef.launch(app.app, repo, it)
    assert e.value.code == "engineering_replay"


async def test_uncommitted_or_misreported_work_is_sent_back(env, monkeypatch):
    def engineer(ws, n, a):
        if n == 1:
            (ws / "app.txt").write_text("v2\n")
            (ws / "new.txt").write_text("x\n")
            return {"status": "completed", "output": "Done.\nEvidence: tried it"}
        if n == 2:
            git(ws, "checkout", "--", "app.txt")
            (ws / "new.txt").unlink()
            commit(ws)
            return {"status": "completed", "output": "Done.\nCommit: " + "a" * 40 + "\nEvidence: tried it"}
        return {"status": "completed", "output": f"Done.\nCommit: {git(ws, 'rev-parse', 'HEAD')}\nEvidence: ok"}

    app, repo, _ = env
    Workers(monkeypatch, engineer, good_qa)
    it = item()
    await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "verified", res
    _, m = mission(app, repo, it)
    first, second, third = m["tasks"][0]["attempts"]
    assert "uncommitted changes to tracked files: app.txt" in first["revisionNote"]
    assert "new.txt" in first["revisionNote"] and ".setup-stamp" not in first["revisionNote"]
    assert "names commit aaaaaaa" in second["revisionNote"]
    assert len(m["tasks"][1]["attempts"]) == 1


async def test_qa_must_leave_its_checkout_at_the_commit(env, monkeypatch):
    def qa(ws, n, a):
        if n == 1:
            commit(ws, "qa-hack.txt")
        return good_qa(ws, n, a)

    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, qa)
    it = item()
    await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res['status'] == 'failed' and 'kept for inspection' in res['detail'], res
    h, m = mission(app, repo, it)
    assert w.counts['verify'] == 1
    assert (ef._worktree(app.ctx, h, m, 'verify') / 'qa-hack.txt').exists()


async def test_clean_qa_retries_prepare_again_and_refuse_ambiguous_evidence(env, monkeypatch):
    app, repo, _ = env
    states = []

    def qa(ws, n, a):
        stale = ws / 'build/stale'
        states.append(((ws / '.setup-stamp').exists(), stale.exists()))
        stale.touch()
        if n == 1:
            return {'status': 'failed', 'error': 'worker stopped'}
        if n == 2:
            report = good_qa(ws, n, a)
            report['output'] += '\nVerdict: FAIL'
            return report
        if n == 3:
            return {'status': 'completed', 'output': f"Verdict: PASS\nEvidence: {git(ws, 'rev-parse', 'HEAD')} no checks: passed"}
        return good_qa(ws, n, a)

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'verified', res
    assert states == [(True, False)] * 4
    attempts = mission(app, repo, item())[1]['tasks'][1]['attempts']
    assert 'exactly one' in attempts[1]['revisionNote'] and 'Evidence:' not in attempts[1]['revisionNote']
    assert 'Evidence:' in attempts[2]['revisionNote'] and 'exactly one' not in attempts[2]['revisionNote']


async def test_failed_qa_keeps_worker_edits(env, monkeypatch):
    app, repo, _ = env

    def qa(ws, n, a):
        (ws / 'app.txt').write_text('diagnostic edit')
        (ws / 'notes.txt').touch()
        return {'status': 'failed', 'error': 'worker stopped'}

    workers = Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'app.txt' in res['detail'] and 'notes.txt' in res['detail']
    h, m = mission(app, repo, item())
    ws = ef._worktree(app.ctx, h, m, 'verify')
    assert workers.counts['verify'] == 1 and (ws / 'notes.txt').exists()
    assert (ws / 'app.txt').read_text() == 'diagnostic edit'


def test_verdict_and_checks_must_be_unambiguous():
    sha = 'a' * 40
    for text in ('Verdict: PASS if approved', 'Verdict: PASS\nVerdict: FAIL', 'Verdict: PASS\nVerdict: PASS'):
        assert ef._verdict(text) is None
    for report in ('pytest: passed', 'b' * 40 + ' pytest: passed', sha, sha + ' pytest', sha + ' pytest: failed', sha + ': passed',
                   'commit ' + sha + ': 3 passed', sha + ' pytest: 0 passed', sha + ' no checks: passed',
                   sha + ' none: passed', sha + ' pytest: 0 passed; lint: passed',
                   sha + ' pytest failed; lint: passed', sha + ' ' + 'b' * 40 + ' pytest: passed'):
        assert not ef._evidence('Evidence: ' + report, sha)
    text = (f'- **Verdict:** **PASS**\nThis verdict covers the following.\nEvidence: {sha} pytest -k "not slow": 3 passed'
            f'\nEvidence: {sha} pytest --last-failed: passed\nEvidence: {sha} git diff --check {"b" * 40} HEAD: passed')
    assert ef._verdict(text) == 'pass' and ef._evidence(text, sha)
    for contradiction in (f'Evidence: {sha} lint: 0 passed', f'Evidence: {sha} lint: failed',
                          f'Evidence: {sha} tests not run: passed', f'Evidence: {sha} not run: passed'):
        assert not ef._evidence(text + '\n' + contradiction, sha)
    for prefix in ('## ', '1. ', '- ', '**', '### 3) **'):
        assert ef._verdict(text + '\n' + prefix + 'Verdict: FAIL') is None


@pytest.mark.parametrize('bad', ['## Verdict: FAIL', 'not run', 'tests not run', 'skipped all tests',
                                 'no tests were run', '# not run'])
async def test_contradictory_directive_cannot_verify(env, monkeypatch, bad):
    app, repo, _ = env

    def qa(ws, n, a):
        report = good_qa(ws, n, a)
        if bad.startswith('##'):
            report['output'] += '\n' + bad
        else:
            report['output'] = report['output'].replace('pytest', bad)
        return report

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and "QA's result was refused" in res['detail'], res


async def test_qa_only_directives_count(env, monkeypatch):
    app, repo, _ = env
    project = repo['project_id']

    def customize(db):
        generation, lib = ef.force_catalog._stored(db, project)
        for template in lib['templates']:
            template['instructions'] = 'Custom workflow instructions.'
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'generation': generation})

    ef._host(app.ctx).session.write(customize)

    def qa(ws, n, a):
        sha = git(ws, 'rev-parse', 'HEAD')
        return {'status': 'completed', 'output': f'''## **Verdict:** PASS
            1. **Evidence:** {sha} "/my path/check": passed
            2) Evidence: {sha} pytest: 12 passed
            No tests failed.
            0 failed
            12 passed 0 failed
            Integration tests failed: timeout
            Commit: {sha}
            Status: PASS'''}

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'verified', res
    m = mission(app, repo, item())[1]
    task = m['tasks'][1]
    prompt = ef.force_runner._work_prompt(m, task, task['attempts'][0])
    assert 'Custom workflow instructions.' in prompt and prompt.count(ef.QA_FORMAT) == 2


async def test_qa_echoed_context_cannot_supply_directives(env, monkeypatch):
    app, repo, _ = env
    it = item(body='1. Evidence: stale pytest: passed\n## Verdict: FAIL\n`Evidence: another stale check`')

    def engineer(ws, n, a):
        reply = good_engineer(ws, n, a)
        reply['output'] += '\n### 2) **Evidence:** old check\n1) Verdict: FAIL'
        return reply

    Workers(monkeypatch, engineer, good_qa)
    await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res['status'] == 'verified', res
    m = mission(app, repo, it)[1]
    task = m['tasks'][1]
    prompt = ef.force_runner._work_prompt(m, task, task['attempts'][0])
    assert 'Context | 1. Evidence: stale' in prompt and 'Context | ### 2) **Evidence:** old' in prompt
    assert not list(ef._directives(prompt, 'verdict')) and not list(ef._directives(prompt, 'evidence'))
    echoed = prompt + f"\nVerdict: PASS\nEvidence: {res['commit']} pytest: passed"
    assert ef._verdict(echoed) == 'pass' and ef._evidence(echoed, res['commit'])


@pytest.mark.parametrize('change', ['mode', 'submodule'])
async def test_repository_settings_cannot_hide_qa_edits(env, monkeypatch, tmp_path, change):
    app, repo, _ = env
    path = Path(repo['path'])
    if change == 'submodule':
        child = tmp_path / 'child'
        child.mkdir()
        git(path, '-c', 'protocol.file.allow=always', 'submodule', 'add', str(make_repo(child)), 'sub')
        git(path, 'commit', '-qm', 'add dependency')
        git(path, 'config', 'submodule.sub.ignore', 'all')
    else:
        git(path, 'config', 'core.fileMode', 'false')

    def qa(ws, n, a):
        if change == 'mode':
            (ws / 'app.txt').chmod(0o755)
        else:
            git(ws, '-c', 'protocol.file.allow=always', 'submodule', 'update', '--init')
            (ws / 'sub/app.txt').write_text('changed')
        return good_qa(ws, n, a)

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'uncommitted changes' in res['detail'], res


async def test_task_force_git_and_setup_ignore_replacements(env, monkeypatch, tmp_path):
    app, repo, _ = env
    real = shutil.which('git')
    # Only the test's simulated users bypass the wrapper.
    monkeypatch.setattr(__name__ + '.GIT', [real, *GIT[1:]])
    log = tmp_path / 'calls'
    wrapper = tmp_path / 'git'
    wrapper.write_text(f'''#!/bin/sh
echo "${{GIT_NO_REPLACE_OBJECTS:-missing}} $*" >> {shlex.quote(str(log))}
exec {shlex.quote(real)} "$@"
''')
    wrapper.chmod(0o755)
    monkeypatch.delenv('GIT_NO_REPLACE_OBJECTS', raising=False)
    monkeypatch.setenv('PATH', f"{tmp_path}:{os.environ['PATH']}")
    repo['setup'] = 'git rev-parse HEAD && ' + repo['setup']

    def engineer(ws, n, a):
        reply = good_engineer(ws, n, a)
        # Keep the parent unchanged so an ancestry check alone cannot detect substitution.
        replacement = git(ws, 'commit-tree', 'main^{tree}', '-p', 'HEAD^', '-m', 'different tree')
        git(ws, 'replace', 'HEAD', replacement)
        assert not git(ws, 'ls-tree', 'HEAD', 'fix1.txt')
        return reply

    def qa(ws, n, a):
        assert (ws / 'fix1.txt').read_text() == 'fixed\n'
        return good_qa(ws, n, a)

    Workers(monkeypatch, engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'verified', res
    calls = log.read_text().splitlines()
    assert calls.count('1 rev-parse HEAD') >= 2
    assert any('ls-files' in c for c in calls) and any('worktree add' in c for c in calls)
    assert all(c.startswith('1 ') for c in calls), calls


@pytest.mark.parametrize('late', [False, True])
async def test_legacy_grafts_refused_in_linked_worktree(env, monkeypatch, tmp_path, late):
    app, repo, _ = env
    source = Path(repo['path'])
    linked = tmp_path / 'linked'
    git(source, 'worktree', 'add', '--detach', str(linked))
    repo['path'] = str(linked)
    grafts = source / '.git/info/grafts'
    line = git(source, 'rev-parse', 'HEAD') + '\n'
    if not late:
        grafts.write_text(line)
        with pytest.raises(ApiError, match='legacy Git grafts'):
            await ef.launch(app.app, repo, item())
        return

    def qa(ws, n, a):
        report = good_qa(ws, n, a)
        grafts.write_text(line)
        return report

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'legacy Git grafts' in res['detail'], res


async def test_configured_state_symlink_works(env, monkeypatch, tmp_path):
    app, repo, _ = env
    alias = tmp_path / 'alias'
    alias.symlink_to(app.ctx.settings.state_dir, target_is_directory=True)
    monkeypatch.setattr(app.ctx.settings, 'state_dir', alias)
    Workers(monkeypatch, good_engineer, good_qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'verified', res


@pytest.mark.parametrize('flag', ['--assume-unchanged', '--skip-worktree'])
async def test_hidden_index_edit_refuses_verification(env, monkeypatch, flag):
    app, repo, _ = env

    def qa(ws, n, a):
        git(ws, 'update-index', flag, 'app.txt')
        (ws / 'app.txt').write_text('hidden edit')
        return good_qa(ws, n, a)

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'index hides tracked files' in res['detail'], res


@pytest.mark.parametrize('redirect', ['symlink', 'copy'])
async def test_redirected_qa_checkout_is_never_cleaned(env, tmp_path, monkeypatch, redirect):
    import shutil
    app, repo, _ = env
    outside = tmp_path / 'outside'

    def qa(ws, n, a):
        if n == 1:
            ws.rename(outside)
            (outside / 'build/keep').write_text('untouched')
            if redirect == 'symlink':
                ws.symlink_to(outside, target_is_directory=True)
            else:
                shutil.copytree(outside, ws)
            return {'status': 'failed', 'error': 'retry'}
        return good_qa(ws, n, a)

    workers = Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert (outside / 'build/keep').read_text() == 'untouched'
    assert res['status'] == 'failed' and 'moved, replaced or unregistered' in res['detail'], res
    assert workers.counts['verify'] == 1


async def test_dirty_rework_stops_before_engineer_restarts(env, monkeypatch):
    app, repo, _ = env

    def qa(ws, n, a):
        (ws / 'app.txt').write_text('edit')
        return {'status': 'completed', 'output': 'REWORK: fix issue'}

    workers = Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'app.txt' in res['detail'] and workers.counts['implement'] == 1


async def test_setup_cannot_change_qa_commit(env, monkeypatch):
    app, repo, _ = env
    repo['setup'] = 'if [ "$WAW_ENGINEERING_ROLE" = qa ]; then git reset --hard HEAD^; fi'
    workers = Workers(monkeypatch, good_engineer, good_qa)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'HEAD is' in res['detail'] and workers.counts['verify'] == 0


async def test_base_is_branch_even_when_shadowed_by_tag(env, monkeypatch):
    app, repo, _ = env
    git(repo['path'], 'tag', 'main')
    git(repo['path'], 'tag', 'tag-only')
    head = commit(Path(repo['path']))
    Workers(monkeypatch, good_engineer, good_qa)
    with pytest.raises(ApiError):
        await ef.launch(app.app, dict(repo, base='tag-only'), item())
    await ef.launch(app.app, repo, item())
    assert (await until_done(app, repo, item()))['base_sha'] == head


@pytest.mark.parametrize('cancel', [True, False])
def test_setup_stops_process_group(tmp_path, monkeypatch, cancel):
    monkeypatch.setattr(ef, 'SETUP_TIMEOUT', 10 if cancel else 1)
    pid = tmp_path / 'child'
    with pytest.raises(ApiError, match='cancelled' if cancel else 'timed out'):
        ef._setup(tmp_path, 'sleep 60 & echo $! > child; wait', 'qa', lambda: cancel and pid.exists())
    proc = Path('/proc') / pid.read_text().strip() / 'stat'
    assert not proc.exists()


@pytest.mark.parametrize('mode', ['timeout', 'cancel', 'success'])
def test_setup_reaps_detached_child_even_with_open_pipe(tmp_path, monkeypatch, mode):
    repo = make_repo(tmp_path)
    pid = tmp_path / 'detached'
    command = f'''setsid sh -c 'echo $$ > "$1"; exec sleep 60' child {shlex.quote(str(pid))} &
                  while [ ! -s {shlex.quote(str(pid))} ]; do :; done'''
    monkeypatch.setattr(ef, 'SETUP_TIMEOUT', 2 if mode == 'timeout' else 8)
    try:
        if mode == 'success':
            ef._setup(repo, command, 'qa')
        else:
            with pytest.raises(ApiError, match='cancelled' if mode == 'cancel' else 'timed out'):
                ef._setup(repo, command + '; wait', 'qa', lambda: mode == 'cancel' and pid.exists() and pid.stat().st_size)
        assert not (Path('/proc') / pid.read_text().strip()).exists()
    finally:
        if pid.exists() and pid.read_text().strip() and (Path('/proc') / pid.read_text().strip()).exists():
            try:
                os.kill(int(pid.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_setup_bounds_output_and_handles_raw_paths(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        start, peak = tracemalloc.get_traced_memory()
        files, tail = ef._setup(repo, r'''head -c 16777216 /dev/zero; printf '\377end'; touch "$(printf '\377')"''', 'qa')
        assert tracemalloc.get_traced_memory()[1] <= max(peak, start + 4 * 1024 * 1024)
    finally:
        if not tracing:
            tracemalloc.stop()
    assert len(tail) <= ef.LOG_TAIL and tail.endswith('�end') and len(files) == 1
    assert not ef._dirt(repo, files)
    (repo / r'\xff').touch()
    assert ef._dirt(repo, files)
    monkeypatch.setattr(ef, 'STATUS_LIMIT', 5)
    with pytest.raises(ApiError, match='too large'):
        ef._status(repo)


async def test_unexpected_preparation_error_persists(env, monkeypatch):
    app, repo, _ = env
    calls = []

    def broken(*args):
        calls.append(True)
        raise ValueError('unexpected' * 5000)

    monkeypatch.setattr(ef, '_setup', broken)
    await ef.launch(app.app, repo, item())
    res = await until_done(app, repo, item())
    assert res['status'] == 'failed' and 'ValueError' in res['detail'] and len(res['detail']) <= 8000
    assert await ef.inspect_mission(app.app, repo, item()) == res and len(calls) == 1


async def test_qa_rework_returns_to_engineer_and_invalidates_the_handoff(env, monkeypatch):
    states = []

    def qa(ws, n, a):
        if n == 1:
            return {"status": "completed", "output": "Empty input still crashes.\nREWORK: handle empty input"}
        return good_qa(ws, n, a)

    def engineer(ws, n, a):
        if n == 2:
            states.append(a.get("feedback") or "")
        return good_engineer(ws, n, a)

    app, repo, _ = env
    w = Workers(monkeypatch, engineer, qa)
    it = item()
    await ef.launch(app.app, repo, it)
    seen_running = []
    for _ in range(600):
        res = await ef.inspect_mission(app.app, repo, it)
        if res["status"] != "running":
            break
        seen_running.append(res)
        await asyncio.sleep(0.05)
    assert res["status"] == "verified", res
    assert all(not r["evidence"] for r in seen_running)
    assert "handle empty input" in states[0]
    heads = [head for t, _, head in w.seen if t == "verify"]
    assert len(heads) == 2 and heads[0] != heads[1] == res["commit"]
    assert git(repo["path"], "merge-base", "--is-ancestor", heads[0], res["commit"]) == ""
    _, m = mission(app, repo, it)
    handoffs = m["engineering"]["handoffs"]
    assert [x["status"] for x in handoffs] == ["superseded", "ready"] and handoffs[0]["commit"] == heads[0]
    assert heads[0] not in res["evidence"].split("QA report:")[0]


async def test_setup_failure_fails_the_attempt(env, monkeypatch):
    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    await ef.launch(app.app, {**repo, "setup": "echo cannot install >&2; exit 3"}, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "failed" and "exit code 3" in res["detail"] and "cannot install" in res["detail"]
    _, m = mission(app, repo, it)
    assert m["status"] == "cancelled" and not w.seen


async def test_next_attempt_continues_from_the_previous_commit(env, monkeypatch):
    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    await ef.launch(app.app, repo, item())
    one = await until_done(app, repo, item())
    assert one["status"] == "verified"
    it = item(2, feedback="Also handle whitespace-only input.", commit=one["commit"], branch=one["branch"])
    mid = await ef.launch(app.app, repo, it)
    two = await until_done(app, repo, it)
    assert two["status"] == "verified" and mid not in one["branch"]
    assert two["base_sha"] == one["base_sha"]
    starts = [head for t, _, head in w.seen if t == "implement"]
    assert starts[-1] == one["commit"]
    assert git(repo["path"], "merge-base", "--is-ancestor", one["commit"], two["commit"]) == ""
    _, m = mission(app, repo, it)
    assert "whitespace-only" in m["objective"] and one["commit"] in m["objective"]
    assert m["engineering"]["prep"]["continuedFrom"] == one["commit"]


async def test_teams_lists_only_fitting_forces(env):
    app, repo, team = env
    assert team['rehearsal'] is True and team['provider'] == '' and team['project_name'].startswith('Eng ')
    assert 'simulated' in team['description'].lower() and team in await ef.teams(app.app)
    from backend.app.studio import routes as studio_routes

    def workspaces(db):  # the engineer edits files in its worktree; QA only reads
        out = {}
        for i in service.catalog(db, service.OWNER, repo["project_id"], kind="agent"):
            body = service.get_revision(db, service.OWNER, i["revisions"][-1]["revision"])["body"]
            out[i["name"]] = body.get("workspace", "read")
        return out
    got = studio_routes._host(app.ctx, "default").session.read(workspaces)
    assert (got["Issue engineer"], got["Independent QA"]) == ("write", "read")
    r = await app.api.post(f"/api/v1/studio/stores/default/projects/{repo['project_id']}/task-forces/starter",
                           json={"requestId": service.new_id(), "generation": (await app.api.get(
                               f"/api/v1/studio/stores/default/projects/{repo['project_id']}/task-forces")
                           ).json()["generation"]})
    assert r.status_code in (200, 201), r.text
    starter = next(f for f in r.json()["forces"] if f["id"] != team["team_id"])
    assert ef.problems(starter)
    ids = [t["team_id"] for t in await ef.teams(app.app) if t["project_id"] == repo["project_id"]]
    assert ids == [team["team_id"]]
    again = await ef.provision(app.app, repo["project_id"], request_id="eng-team-a")
    assert again == await ef.provision(app.app, repo["project_id"], request_id="eng-team-a")
    with pytest.raises(ApiError):
        await ef.launch(app.app, {**repo, "team_id": starter["id"]}, item())


async def test_team_and_mission_of_another_workspace(env, monkeypatch):
    """A team of another Studio workspace (store) runs its missions there; the configured one has none of them."""
    app, repo, team = env
    Workers(monkeypatch, good_engineer, good_qa)
    r = await app.api.post("/api/v1/studio/stores/other/init", json={"requestId": service.new_id()})
    assert r.status_code in (200, 201), r.text
    r = await app.api.post("/api/v1/studio/stores/other/projects",
                           json={"requestId": service.new_id(), "name": "Elsewhere"})
    assert r.status_code in (200, 201), r.text
    project = r.json()["project"]
    ids = [p["project_id"] for p in (await ef.projects(app.app, "other"))["projects"]]
    assert project in ids and repo["project_id"] not in ids
    assert project not in [p["project_id"] for p in (await ef.projects(app.app))["projects"]]
    other = await ef.provision(app.app, project, store="other")
    assert (team["store"], other["store"]) == ("default", "other")
    listed = await ef.teams(app.app)
    assert team in listed and other in listed
    repo = {**repo, "studio_store": "other", "project_id": project, "team_id": other["team_id"]}
    it = item()
    mid = await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "verified" and res["branch"] == f"waw-force/{mid}/implement", res
    assert await ef.lookup_attempt(app.app, repo["id"], it["id"], 1, store="other") == {
        "receipt": True, "mission_id": mid, "project_id": project}
    assert await ef.lookup_attempt(app.app, repo["id"], it["id"], 1) == {"receipt": False, "mission_id": ""}
    assert (await ef.inspect_mission(app.app, {**repo, "studio_store": ""}, it))["status"] == "failed"


async def test_engineering_routes_of_another_workspace(env):
    """Engineering lists every Studio workspace, and the projects of and new teams in the one a request names."""
    from test_engineering import as_owner

    app, _, team = env
    as_owner(app)
    r = await app.api.post("/api/v1/studio/stores/other/init", json={"requestId": service.new_id()})
    assert r.status_code in (200, 201), r.text
    r = await app.api.post("/api/v1/studio/stores/other/projects",
                           json={"requestId": service.new_id(), "name": "Elsewhere"})
    assert r.status_code in (200, 201), r.text
    project = r.json()["project"]
    base = "/api/v1/engineering"
    listed = (await app.api.get(base + "/projects", params={"store": "other"})).json()["projects"]
    assert listed == [{"project_id": project, "name": "Elsewhere"}]
    assert project not in [p["project_id"] for p in (await app.api.get(base + "/projects")).json()["projects"]]
    r = await app.api.get(base + "/projects", params={"store": "nowhere"})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "store_missing")
    for bad in ("Other", "../other", "-other"):
        assert (await app.api.get(base + "/projects", params={"store": bad})).status_code == 400, bad
        assert (await app.api.post(base + "/teams", json={"store": bad, "project_id": project})).status_code == 400, bad
    made = (await app.api.post(base + "/teams", json={"store": "other", "project_id": project, "name": "Far"})).json()
    assert (made["store"], made["project_id"], made["name"]) == ("other", project, "Far")
    body = (await app.api.get(base)).json()
    assert body["default_store"] == "default" and body.get("errors") is None
    assert {"name": "other", "ready": True} in body["stores"] and {"name": "default", "ready": True} in body["stores"]
    assert team in body["teams"] and made in body["teams"]


async def test_launch_survives_a_restart_before_preparation(env, running_app, monkeypatch):
    app, repo, _ = env
    Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    with monkeypatch.context() as patch:
        patch.setattr(ef, "_job", lambda *a: None)  # the process stops before its background preparation runs
        mid = await ef.launch(app.app, repo, it)
    await app.stop()
    again = await running_app()
    res = await until_done(again, repo, it)  # inspection alone resumes the preparation
    assert res["status"] == "verified" and res["branch"] == f"waw-force/{mid}/implement"
    assert await ef.launch(again.app, repo, it) == mid


@pytest.mark.parametrize('role,note', [('engineer', ''), ('qa', ''), ('qa', 'notes.txt'), ('qa', 'build/private'),
                                       ('qa', 'partial')])
async def test_shutdown_during_setup_resumes_preparation(env, running_app, monkeypatch, tmp_path, role, note):
    app, repo, _ = env
    marker = tmp_path / 'setting-up'
    repo['setup'] = f'''d={shlex.quote(str(tmp_path))}
        if [ "$WAW_ENGINEERING_ROLE" = {role} ]; then
            echo start >> "$d/starts"
            if [ {role} = qa ] && [ ! -e "$d/first" ]; then touch "$d/first"
            elif [ ! -e "$d/setting-up" ]; then
                {'printf preserve > partial' if note == 'partial' else ':'}
                echo $$ > "$d/setting-up"; exec sleep 60
            fi
        fi
        touch .setup-stamp'''

    def qa(ws, n, a):
        if role == 'qa' and n == 1:
            return {'status': 'failed', 'error': 'try again'}
        return good_qa(ws, n, a)

    Workers(monkeypatch, good_engineer, qa)
    await ef.launch(app.app, repo, item())
    async with asyncio.timeout(30):
        while not marker.exists() or not marker.stat().st_size:
            res = await ef.inspect_mission(app.app, repo, item())
            assert res['status'] == 'running', res
    h, m = mission(app, repo, item())
    ws = ef._worktree(app.ctx, h, m, 'verify')
    await app.stop()
    assert not (Path('/proc') / marker.read_text().strip()).exists()
    if note and note != 'partial':
        (ws / note).parent.mkdir(exist_ok=True)
        (ws / note).write_text('preserve')
    again = await running_app()
    res = await until_done(again, repo, item())
    if note:
        assert res['status'] == 'failed' and note in res['detail'], res
        assert (ws / note).read_text() == 'preserve'
        return
    assert res['status'] == 'verified', res
    assert len((tmp_path / 'starts').read_text().splitlines()) == (3 if role == 'qa' else 2)


async def test_live_team_is_refused_while_live_models_are_off(env):
    app, repo, _ = env
    with pytest.raises(ApiError):
        await ef.provision(app.app, repo["project_id"], live_model={"provider": "codex", "model": "gpt-5"})


async def test_live_team_names_provider(env, monkeypatch):
    from backend.app.studio.impls import hostcli
    app, repo, _ = env
    monkeypatch.setattr(hostcli, 'problems', lambda *args: [])
    team = await ef.provision(app.app, repo['project_id'], live_model={'provider': 'codex', 'model': 'gpt-5'})
    assert team['provider'] == 'codex' and team['rehearsal'] is False and team in await ef.teams(app.app)


async def test_live_team_keeps_the_reasoning_level(env, monkeypatch):
    from backend.app.studio.impls import hostcli
    app, repo, _ = env
    project = repo['project_id']
    monkeypatch.setattr(hostcli, 'problems', lambda *args: [])
    high = {'provider': 'codex', 'model': 'gpt-5', 'variant': 'high'}
    team = await ef.provision(app.app, project, high)
    plain = await ef.provision(app.app, project, {'provider': 'codex', 'model': 'gpt-5'})
    assert team['provider'] == 'codex' and not team['rehearsal'] and plain['team_id'] != team['team_id']
    assert await ef.provision(app.app, project, dict(high)) == team  # the same request: the same team

    def live_models(db):
        rows = db.execute("SELECT r.body FROM revision r JOIN definition d USING(def_id) "
                          "WHERE d.project_id=? AND d.kind='model'", (project,)).fetchall()
        bodies = [json.loads(r['body']) for r in rows]
        return sorted(b['settings']['model'] for b in bodies if b.get('provider') == hostcli.REF)

    # the engineer and QA of each team share one live Model: the level is in its model setting
    assert ef._host(app.ctx).session.read(live_models) == ['gpt-5', 'gpt-5#high']
    with pytest.raises(ApiError, match='reasoning level') as refused:
        await ef.provision(app.app, project, {**high, 'variant': 'very high'})
    assert refused.value.status == 422


async def test_provider_uses_effective_slot_overrides(env, monkeypatch):
    from backend.app.studio.impls import hostcli
    app, repo, rehearsal = env
    project = repo['project_id']
    monkeypatch.setattr(hostcli, 'problems', lambda *args: [])
    live = await ef.provision(app.app, project, {'provider': 'codex', 'model': 'gpt-5'})
    other = await ef.provision(app.app, project, {'provider': 'opencode', 'model': 'default'})

    def override(db):
        generation, lib = ef.force_catalog._stored(db, project)
        pools = {f['id']: f['pools'] for f in lib['forces']}
        sim, real, mixed = [pools[t['team_id']] for t in (rehearsal, live, other)]
        sim[0]['overrides'] = {'1': real[0]['template']}
        mixed[0]['overrides'] = {'1': real[0]['template']}
        for p, source in zip(real, sim):
            p['overrides'] = {'1': source['template']}
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'generation': generation})

    ef._host(app.ctx).session.write(override)
    rows = {t['team_id']: t for t in await ef.teams(app.app)}
    sim, real, mixed = [rows[t['team_id']] for t in (rehearsal, live, other)]
    assert sim['provider'] == 'codex' and not sim['rehearsal'] and 'simulated' not in sim['description'].lower()
    assert real['rehearsal'] and real['provider'] == ''
    assert mixed['provider'] == 'codex, opencode' and not mixed['rehearsal']


@pytest.mark.parametrize('deleted', [True, False])
async def test_provision_replaces_missing_or_incompatible_team(env, deleted):
    app, repo, original = env
    project = repo['project_id']

    def edit(db):
        generation, lib = ef.force_catalog._stored(db, project)
        if deleted:
            # A deletion by a pre-upgrade Studio left only the provisioning receipt.
            db.execute("UPDATE force_catalog SET body=json_remove(json_set(body,'$.forces',json('[]')),'$.issuedTeams') "
                       "WHERE project_id=?", (project,))
            return
        else:
            lib['forces'][0]['stages'][0]['approval'] = False
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'generation': generation})

    ef._host(app.ctx).session.write(edit)
    new = await ef.provision(app.app, project)
    assert new['team_id'] != original['team_id'] and new in await ef.teams(app.app)
    assert new == await ef.provision(app.app, project)

    def try_reuse(db):
        generation, lib = ef.force_catalog._stored(db, project)
        replacement = next(f for f in lib['forces'] if f['id'] == new['team_id'])
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'forces': [replacement], 'generation': generation})
        replacement['id'] = original['team_id']
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'forces': [replacement], 'generation': generation + 1})

    with pytest.raises(ApiError, match='retired'):
        ef._host(app.ctx).session.write(try_reuse)


async def test_deleted_rehearsal_id_never_routes_to_live_workers(env, monkeypatch):
    from backend.app.studio.impls import hostcli
    app, repo, first = env
    project = repo['project_id']
    monkeypatch.setattr(hostcli, 'problems', lambda *args: [])

    def delete(db):
        generation, lib = ef.force_catalog._stored(db, project)
        ef.force_catalog.save(db, ef.OWNER, project, {**lib, 'forces': [], 'generation': generation})
    ef._host(app.ctx).session.write(delete)
    live = await ef.provision(app.app, project, {'provider': 'codex', 'model': 'gpt-5'})
    replay = await ef.provision(app.app, project)
    assert len({t['team_id'] for t in (first, live, replay)}) == 3
    assert replay['rehearsal'] and live['provider'] == 'codex'
    assert repo['team_id'] not in {t['team_id'] for t in await ef.teams(app.app)}
    with pytest.raises(ApiError, match='not a Task Force'):
        await ef.launch(app.app, repo, item())


@pytest.mark.parametrize('timeout', [False, True])
async def test_lookup_waits_for_uncommitted_launch(env, monkeypatch, timeout):
    app, repo, _ = env
    it = item()
    entered, release = threading.Event(), threading.Event()
    create = ef._create
    waiting = threading.Event()
    lock = ef._host(app.ctx).session.lock

    class ObservedLock:
        def acquire(self, **kwargs):
            waiting.set()
            return lock.acquire(**kwargs)

        def release(self):
            lock.release()

        def __enter__(self):
            return lock.__enter__()

        def __exit__(self, *args):
            return lock.__exit__(*args)

    monkeypatch.setattr(ef._host(app.ctx).session, 'lock', ObservedLock())
    def pause(*args):
        mid = create(*args)
        entered.set()
        assert release.wait(20)
        return mid
    monkeypatch.setattr(ef, '_create', pause)
    monkeypatch.setattr(ef, '_job', lambda *args: None)
    launch = asyncio.create_task(ef.launch(app.app, repo, it))
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        lookup = asyncio.create_task(ef.lookup_attempt(app.app, repo['id'], it['id'], 1))
        if timeout:
            with pytest.raises(ApiError, match='Cannot confirm'):
                await lookup
        else:
            assert await asyncio.to_thread(waiting.wait, 2)
            assert not lookup.done()
    finally:
        release.set()
        mid = await launch
    if not timeout:
        assert (await lookup)['mission_id'] == mid
