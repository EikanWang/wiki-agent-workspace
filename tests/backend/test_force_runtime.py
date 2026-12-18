"""Task force integration through Studio HTTP and its real durable engine, with local models only."""
import asyncio
import json
import os
import sqlite3
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_runtime, host, interaction, runs, service
from conftest import make_workspace
from test_studio_routes import Http

BASE = '/api/v1/studio/stores/engineering'


async def post(api, path, **body):
    r = await api.post(path, json={'requestId': service.new_id(), **body})
    assert r.status_code in (200, 201), (path, r.text[:1000])
    return r.json()


async def setup(api):
    await post(api, BASE + '/init')
    project = (await post(api, BASE + '/projects', name='Engineering'))['project']
    base = f'{BASE}/projects/{project}/task-forces'
    catalog = await post(api, base + '/starter', generation=0)
    return base, catalog


async def until(api, path, condition):
    for _ in range(300):
        r = await api.get(path)
        assert r.status_code == 200, r.text
        m = r.json()
        if condition(m):
            return m
        if m['status'] in force_runtime.DONE:
            break
        await asyncio.sleep(0.05)
    raise AssertionError((m['status'], m.get('error'), m['events'][-5:]))


def launch_body(catalog):
    return dict(requestId='launch-one', generation=catalog['generation'], forceId=catalog['forces'][0]['id'],
                objective='Investigate a regression, develop two fixes, then check the results.')


def task(pool, tid='backend', **kw):
    return dict(id=tid, title=f'Investigate {tid}', pool=pool['id'], criteria='Report evidence', **kw)


async def test_real_mission_planning_delegation_qa_and_history(api, settings):
    base, catalog = await setup(api)
    body = launch_body(catalog)
    start = base + '/missions'
    a, b = await asyncio.gather(post(api, start, **body), post(api, start, **body))
    assert a['id'] == b['id']
    path = start + '/' + a['id']
    final = await until(api, path, lambda m: m['status'] == 'completed')
    assert final['result'] and len(final['tasks']) >= 4
    assert all(t['status'] == 'accepted' for t in final['tasks'])
    assert any(t['dependsOn'] for t in final['tasks'])
    assert [a['phase'] for a in final['manager']] == ['plan', 'summary']
    attempts = [t['attempts'][0] for t in final['tasks']]
    templates = {t['id']: t for t in final['snapshot']['templates']}
    workers = {a['worker']: templates[a['template']] for a in attempts}
    first, second, third = (workers[f'engineers:{i}'] for i in (1, 2, 3))
    assert first['role'] == second['role'] == third['role'] != workers['qa:1']['role']
    assert first['workflow'] == second['workflow'] != third['workflow']
    assert len({a['run'] for a in attempts + final['manager']}) == len(attempts) + 2
    assert len({a['workspace'] for a in attempts + final['manager']}) == len(attempts) + 2
    for attempt in attempts + final['manager']:
        scratch = settings.state_dir / 'task-forces' / 'engineering' / final['id'] / 'scratch' / attempt['id']
        assert attempt['workspace'] == str(scratch) and scratch.is_dir()
        run = (await api.get(BASE + '/runs/' + attempt['run'])).json()
        assert run['status'] == 'completed'
        assert run['revision'] == templates[attempt['template']]['workflow']
        assert run['budget']['limit'] == final['snapshot']['force']['budget']
    assert len((await api.get(start)).json()['missions']) == 1
    assert (await api.post(start, json={**body, 'objective': 'Something else'})).status_code == 409
    other = (await post(api, BASE + '/projects', name='Other'))['project']
    assert (await api.get(f"{BASE}/projects/{other}/task-forces/missions/{a['id']}")).status_code == 404
    tokens = service.read_tokens(settings.state_dir / 'agent-studio/engineering.sqlite3')
    for url in (base, path, base + '/insights'):
        assert (await api.get(url, headers={'x-studio-token': tokens[service.REVIEWER]})).status_code == 403
    lesson = 'Always check the dependent service first.'
    await post(api, base + '/insights', action='add', mission=a['id'], body=lesson, enabled=True)
    next_mission = await post(api, start, **{**body, 'requestId': 'another'})
    assert lesson in next_mission['manager'][0]['prompt']
    assert not (await api.get(path)).json()['notes']
    await post(api, start + '/' + next_mission['id'], action='cancel')


async def test_manual_assignments_parallel_results_and_human_review(api, monkeypatch):
    base, catalog = await setup(api)
    force = catalog['forces'][0]
    pool = next(p for p in force['pools'] if p['max'] >= 3)
    force.update(review=True, concurrency=3, maxAttempts=3)
    pool['concurrency'] = 3
    catalog = await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    tasks = [task(pool, t, dependsOn=deps, worker=f"{pool['id']}:{idx}") for idx, (t, deps) in
             enumerate([('backend', []), ('investigation', []), ('test', ['backend'])], 1)]
    release, started = asyncio.Event(), asyncio.Event()
    original = runs.drive

    async def hold_one(h, rid):
        if not started.is_set():
            started.set()
            await release.wait()
        return await original(h, rid)

    monkeypatch.setattr(runs, 'drive', hold_one)
    m = await post(api, base + '/missions', **launch_body(catalog), tasks=tasks)
    path = base + '/missions/' + m['id']
    try:
        await asyncio.wait_for(started.wait(), 8)
        pending = await until(api, path, lambda x: any(t['status'] == 'submitted' for t in x['tasks']))
        assert sorted(t['status'] for t in pending['tasks']) == ['blocked', 'running', 'submitted']
        await post(api, path, action='pause')
    finally:
        release.set()
    paused = await until(api, path, lambda x: sum(t['status'] == 'submitted' for t in x['tasks']) == 2)
    assert paused['status'] == 'paused'
    project = m['project']
    busy = await api.post(f'{BASE}/projects/{project}/remove', json={'confirm': project})
    assert busy.status_code == 409 and busy.json()['error']['code'] == 'project_busy'
    catalog['forces'][0]['review'] = False
    await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    resumed = await post(api, path, action='resume')
    assert resumed['snapshot']['force']['review']
    first = resumed['tasks'][0]['attempts'][0]['id']
    revision = dict(action='revise', task='backend', note='Include tests', requestId='revise', expectedAttempt=first)
    await post(api, path, **revision)
    await post(api, path, **revision)
    submitted = await until(api, path, lambda x: x['tasks'][0]['status'] == 'submitted')
    assert len(submitted['tasks'][0]['attempts']) == 2
    assert submitted['tasks'][2]['status'] == 'blocked'
    approval = {'action': 'accept', 'task': 'backend', 'requestId': 'approve'}
    assert (await api.post(path, json=approval)).status_code == 400
    stale = await api.post(path, json={**approval, 'expectedAttempt': first})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'stale_attempt'
    await post(api, path, **approval, expectedAttempt=submitted['tasks'][0]['attempts'][-1]['id'])
    await until(api, path, lambda x: x['tasks'][2]['status'] == 'submitted')
    await post(api, path, action='cancel')
    assert (await api.get(path)).json()['status'] == 'cancelled'


async def test_same_engineers_work_in_task_repositories_at_launch_commits(api, tmp_path):
    base, catalog = await setup(api)
    force = catalog['forces'][0]
    force['review'] = True
    pool = force['pools'][0]
    pool.update(max=2, concurrency=2, overrides={}, targets=[])

    def git(repo, *args):
        return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()

    for name in ('core', 'kernels'):
        repo = tmp_path / name
        make_workspace(repo)
        git(repo, 'commit', '--allow-empty', '-qm', name)
        pool['targets'].append(dict(id=name, repo=str(repo), revision='HEAD'))
    catalog = await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    for bad in (None, 'unknown', str(tmp_path), {'repo': str(tmp_path)}):
        body = dict(launch_body(catalog), tasks=[task(pool, target=bad)], requestId=service.new_id())
        r = await api.post(base + '/missions', json=body)
        assert r.status_code == 400 and r.json()['error']['code'] == 'invalid_target'
    tasks = [task(pool, name, target=name) for name in ('core', 'kernels')]
    initial = await post(api, base + '/missions', **launch_body(catalog), tasks=tasks)
    path = base + '/missions/' + initial['id']
    ready = await until(api, path, lambda m: all(t['status'] == 'submitted' for t in m['tasks']))
    assert {t['attempts'][0]['template'] for t in ready['tasks']} == {pool['template']}
    assert len({t['attempts'][0]['worker'] for t in ready['tasks']}) == 2
    for t in ready['tasks']:
        ws = t['attempts'][0]['workspace']
        assert git(ws, 'log', '-1', '--format=%s') == t['target'] == t['id']
    original = ready['tasks'][0]['attempts'][0]
    marker = Path(original['workspace']) / 'in-progress'
    marker.write_text('keep')
    revise = dict(action='revise', task='core', expectedAttempt=original['id'], note='Check again')
    assert (await api.post(path, json=dict(revise, worker='qa:1', requestId=service.new_id()))).status_code == 400
    await post(api, path, **revise, worker='engineers:2')
    updated = await until(api, path, lambda m: m['tasks'][0]['status'] == 'submitted')
    assert updated['tasks'][0]['attempts'][-1]['workspace'] == original['workspace']
    assert marker.read_text() == 'keep'
    # A later assignment still uses the launch commit after the checkout has moved.
    git(tmp_path / 'core', 'commit', '--allow-empty', '-qm', 'newer')
    await post(api, path, action='add', tasks=[task(pool, 'later', target='core')])
    later = await until(api, path, lambda m: m['tasks'][-1]['status'] == 'submitted')
    last = later['tasks'][-1]['attempts'][0]['workspace']
    assert last != original['workspace'] and git(last, 'log', '-1', '--format=%s') == 'core'
    await post(api, path, action='cancel')


@pytest.mark.parametrize('case', ['target', 'template', 'other_repo', 'other_revision', 'dirty', 'diverged'])
async def test_worktree_handoff_to_qa(api, tmp_path, monkeypatch, case):
    def git(folder, *args):
        return subprocess.check_output(['git', *args], cwd=folder, text=True).strip()

    repo = tmp_path / 'repo'
    make_workspace(repo)
    launch_commit = git(repo, 'rev-parse', 'HEAD')
    base, catalog = await setup(api)
    force = catalog['forces'][0]
    force.update(review=True, failFast=True)
    engineers, qa = force['pools']
    qa_repo = repo
    if case == 'other_repo':
        qa_repo = tmp_path / 'other'
        make_workspace(qa_repo)
    if case == 'other_revision':
        git(repo, 'commit', '--allow-empty', '-qm', 'separate revision')
    qa_base = git(qa_repo, 'rev-parse', 'HEAD')
    if case == 'template':
        for template in catalog['templates']:
            if template['id'] in (engineers['template'], qa['template']):
                template.update(workspace='worktree', repo=str(repo))
    else:
        engineers['targets'] = [dict(id='core', repo=str(repo), revision=launch_commit)]
        qa['targets'] = [dict(id='test', repo=str(qa_repo))]
    catalog = await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})

    # Simulate local engineering work, keeping the real scheduling, dispatch and completion transactions.
    launch = force_runtime.force_runner.launch

    def work(ctx, h, m, t, a):
        reservation = launch(ctx, h, m, t, a)
        if t and t['id'] != 'check':
            folder = Path(reservation['workspace'])
            (folder / 'change').write_text(t['id'])
            if case != 'dirty':
                git(folder, 'add', 'change')
                git(folder, 'commit', '-qm', t['id'])
        return reservation

    monkeypatch.setattr(force_runtime.force_runner, 'launch', work)
    deps = ['a', 'b'] if case == 'diverged' else ['a']
    tasks = [task(engineers, tid) for tid in deps] + [task(qa, 'check', dependsOn=deps)]
    m = await post(api, base + '/missions', **launch_body(catalog), tasks=tasks)
    path = base + '/missions/' + m['id']
    submitted = await until(api, path, lambda x: all(t['status'] == 'submitted' for t in x['tasks'][:-1]))
    source = Path(submitted['tasks'][0]['attempts'][0]['workspace'])
    delivered = git(source, 'rev-parse', 'HEAD')
    # Never substitute the producer's moving branch for its submitted result.
    git(source, 'commit', '--allow-empty', '-qm', 'after submission')
    for t in submitted['tasks'][:-1]:
        await post(api, path, action='accept', task=t['id'], expectedAttempt=t['attempts'][0]['id'])
    result = await until(api, path, lambda x: x['tasks'][-1]['status'] in ('submitted', 'failed'))
    check = result['tasks'][-1]
    a = check['attempts'][0]
    assert git(qa_repo, 'rev-parse', 'HEAD') == qa_base and not (qa_repo / 'change').exists()
    if case in ('dirty', 'diverged'):
        assert check['status'] == 'failed' and 'run' not in a
        assert ('uncommitted' if case == 'dirty' else 'diverged') in a['error']
        assert (source / 'change').read_text() == 'a'
        return
    assert check['status'] == 'submitted'
    folder = Path(a['workspace'])
    if case in ('other_repo', 'other_revision'):
        assert git(folder, 'rev-parse', 'HEAD') == qa_base and not (folder / 'change').exists()
    else:
        assert git(folder, 'rev-parse', 'HEAD') == delivered
        assert (folder / 'change').read_text() == 'a' and folder != source
        git(folder, 'commit', '--allow-empty', '-qm', 'QA notes')
        head = git(folder, 'rev-parse', 'HEAD')
        await post(api, path, action='revise', task='check', expectedAttempt=a['id'], note='Check again')
        updated = await until(api, path, lambda x: x['tasks'][-1]['status'] == 'submitted')
        retry = updated['tasks'][-1]['attempts'][-1]
        assert retry['workspace'] == str(folder) and git(folder, 'rev-parse', 'HEAD') == head
        git(folder, 'reset', '--soft', launch_commit)
        with pytest.raises(ApiError, match='commit'):
            force_runtime.force_runner.validate_reserved(updated, updated['tasks'][-1], retry)
    await post(api, path, action='cancel')


def test_changed_handoff_preserves_the_previous_qa_worktree(tmp_path):
    runner = force_runtime.force_runner
    repo = tmp_path / 'repo'
    make_workspace(repo)
    ctx = SimpleNamespace(settings=SimpleNamespace(state_dir=tmp_path))
    host = SimpleNamespace(path=tmp_path / 'project')
    template = dict(id='local', workspace='worktree', repo=str(repo))
    dev = dict(id='dev', status='accepted', attempts=[])
    qa = dict(id='qa', dependsOn=['dev'])
    mission = dict(id='rework', snapshot=dict(templates=[template]), tasks=[dev, qa])

    def deliver():
        commit = runner._git(['rev-parse', 'HEAD'], repo)
        dev['attempts'].append(dict(template='local', worktree=dict(commit=commit, dirty=False)))
        attempt = dict(template='local')
        path = runner.workspace(ctx, host, mission, qa, attempt)
        runner.validate_reserved(mission, qa, dict(attempt, workspace=path))
        assert runner._git(['rev-parse', 'HEAD'], path) == commit
        return Path(path)

    first = deliver()
    (first / 'notes').write_text('keep this')
    runner._git(['commit', '--allow-empty', '-qm', 'reworked'], repo)
    second = deliver()
    assert second != first and not (second / 'notes').exists()
    assert (first / 'notes').read_text() == 'keep this'


async def test_restart_between_reservation_and_board_link_reuses_original_run(running_app, settings, monkeypatch):
    app = await running_app()
    base, catalog = await setup(app.api)
    pool = catalog['forces'][0]['pools'][0]
    path = settings.state_dir / 'agent-studio/engineering.sqlite3'
    h = host.host_for(path)
    # Commit the scheduling decision and run reservation without ever giving the board the run id.
    with monkeypatch.context() as patch:
        patch.setattr(force_runtime, 'wake', lambda *args: None)
        m = await post(app.api, base + '/missions', **launch_body(catalog), tasks=[task(pool, dependsOn=[])])
    t = m['tasks'][0]
    attempt = t['attempts'][0]
    launch = await asyncio.to_thread(force_runtime.force_runner.launch, app.ctx, h, m, t, attempt)
    assert runs.status_of(h, launch['run']) == 'launching'
    await post(app.api, base + '/missions/' + m['id'], action='pause')
    await app.stop()
    host.forget(path)
    other = await running_app()
    recovered = host.host_for(path)
    await wait_for_drivers(other)
    assert runs.status_of(recovered, launch['run']) == 'launching'
    await post(other.api, base + '/missions/' + m['id'], action='resume')
    final = await until(other.api, base + '/missions/' + m['id'], lambda x: x['status'] == 'completed')
    assert final['tasks'][0]['attempts'][0]['run'] == launch['run']
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM force_dispatch').fetchone()[0] == 2  # worker + summary
        assert db.execute('SELECT COUNT(*) FROM run_meta').fetchone()[0] == 2


async def wait_for_drivers(app):
    async with asyncio.timeout(15):
        while tasks := list(app.ctx.extra.get('workflow_tasks', ())):
            await asyncio.gather(*tasks)
            await asyncio.sleep(0)


async def test_resuming_reserved_assignment_rechecks_its_branch(running_app, settings, monkeypatch, tmp_path):
    app = await running_app()
    base, catalog = await setup(app.api)
    repo = tmp_path / 'repo'
    make_workspace(repo)
    pool = catalog['forces'][0]['pools'][0]
    catalog['forces'][0]['failFast'] = True
    tpl = next(t for t in catalog['templates'] if t['id'] == pool['template'])
    tpl.update(workspace='worktree', repo=str(repo))
    catalog = await post(app.api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    h = host.host_for(settings.state_dir / 'agent-studio/engineering.sqlite3')
    with monkeypatch.context() as patch:
        patch.setattr(force_runtime, 'wake', lambda *args: None)
        m = await post(app.api, base + '/missions', **launch_body(catalog), tasks=[task(pool)])
        url = base + '/missions/' + m['id']
        t = m['tasks'][0]
        launch = await asyncio.to_thread(force_runtime.force_runner.launch, app.ctx, h, m, t, t['attempts'][0])
        await post(app.api, url, action='pause')
    subprocess.run(['git', 'switch', '-c', 'elsewhere'], cwd=launch['workspace'], check=True)
    await post(app.api, url, action='resume')
    end = await until(app.api, url, lambda x: x['status'] == 'failed')
    assert 'elsewhere' in end['tasks'][0]['attempts'][0]['error']
    assert h.session.read(lambda db: db.execute('SELECT count(*) FROM wf_runs').fetchone()[0]) == 0


@pytest.mark.parametrize('action', ['pause', 'cancel'])
async def test_pause_or_cancel_between_binding_and_engine_start(running_app, settings, monkeypatch, action):
    app = await running_app()
    base, catalog = await setup(app.api)
    h = host.host_for(settings.state_dir / 'agent-studio/engineering.sqlite3')
    release, ready = threading.Event(), threading.Event()
    start = runs.start_reserved

    def hold(*args, **kwargs):
        ready.set()
        assert release.wait(10)
        return start(*args, **kwargs)

    monkeypatch.setattr(runs, 'start_reserved', hold)
    m = await post(app.api, base + '/missions', **launch_body(catalog))
    url = base + '/missions/' + m['id']
    try:
        assert await asyncio.to_thread(ready.wait, 8)
        paused = await post(app.api, url, action=action)
        rid = paused['manager'][0]['run']
        if action == 'pause':
            r = await app.api.post(f'{BASE}/runs/{rid}/cancel', json={})
            assert r.status_code == 409 and r.json()['error']['code'] == 'run_launching'
    finally:
        release.set()
    await wait_for_drivers(app)
    assert h.session.read(lambda db: db.execute('SELECT count(*) FROM wf_runs').fetchone()[0]) == 0
    if action == 'pause':
        assert runs.status_of(h, rid) == 'launching'
        await post(app.api, url, action='cancel')
        await wait_for_drivers(app)
    assert h.session.read(lambda db: db.execute('SELECT count(*) FROM run_meta').fetchone()[0]) == 0


async def test_failed_reservation_is_retired_and_project_removable(running_app, settings, monkeypatch):
    app = await running_app()
    base, catalog = await setup(app.api)
    path = settings.state_dir / 'agent-studio/engineering.sqlite3'

    def cannot_start(*args, **kwargs):
        raise RuntimeError('cannot start')

    monkeypatch.setattr(runs, 'start_reserved', cannot_start)
    m = await post(app.api, base + '/missions', **launch_body(catalog))
    url = base + '/missions/' + m['id']
    failed = await until(app.api, url, lambda x: x['status'] == 'attention')
    assert failed['manager'][0]['status'] == 'failed' and 'run' not in failed['manager'][0]
    with sqlite3.connect(path) as db:
        for table in ['run_meta', 'force_dispatch', 'wf_runs']:
            assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM request_receipt WHERE scope='force-launch'").fetchone()[0] == 0
    await post(app.api, url, action='cancel')
    await post(app.api, f"{BASE}/projects/{m['project']}/remove", confirm=m['project'])


async def test_failed_worker_reassigned_by_manager_while_siblings_finish(api, monkeypatch):
    base, catalog = await setup(api)
    original = force_runtime.force_runner.outcome
    launch = force_runtime.force_runner.launch
    outcomes = {}

    def record(ctx, h, m, t, a):
        # Keep the real dispatch, workflow engine, manager parser, and scheduler. Supply a failing
        # first attempt and a manager decision in place of the example's fixed local replies.
        got = launch(ctx, h, m, t, a)
        if t and t['id'] == 'implement' and len(t['attempts']) == 1:
            outcomes[got['run']] = {'status': 'failed', 'error': 'Try a different approach'}
        if a['phase'] == 'update':
            outcomes[got['run']] = {'status': 'completed', 'output':
                '{"actions":[{"action":"retry","task":"implement","worker":"engineers:3","note":"Add review"}]}'}
        return got

    def outcome(h, rid):
        return outcomes.get(rid) or original(h, rid)

    monkeypatch.setattr(force_runtime.force_runner, 'launch', record)
    monkeypatch.setattr(force_runtime.force_runner, 'outcome', outcome)
    m = await post(api, base + '/missions', **launch_body(catalog))
    end = await until(api, base + '/missions/' + m['id'], lambda x: x['status'] == 'completed')
    assert [a['phase'] for a in end['manager']] == ['plan', 'update', 'summary']
    failed, retried = next(t for t in end['tasks'] if t['id'] == 'implement')['attempts']
    assert failed['status'] == 'failed' and failed['worker'] == 'engineers:1'
    assert retried['worker'] == 'engineers:3' and retried['template'] != failed['template']
    assert failed['run'] != retried['run'] and retried['feedback'] == 'Add review'
    assert all(t['status'] == 'accepted' for t in end['tasks'])


async def test_retry_after_a_commit_error_keeps_the_sibling_driver(running_app, settings, monkeypatch):
    app = await running_app()
    base, catalog = await setup(app.api)
    pool = catalog['forces'][0]['pools'][0]
    h = host.host_for(settings.state_dir / 'agent-studio/engineering.sqlite3')
    launched = []
    release = asyncio.Event()
    drive, finish = runs.drive, force_runtime._finish
    failed = []

    async def hold_first(h, rid):
        launched.append(rid)
        if rid == launched[0]:
            await release.wait()
        return await drive(h, rid)

    def interrupt(db, project, mid, aid, outcome):
        if not failed:
            failed.append(aid)
            raise RuntimeError('interrupted transaction')
        return finish(db, project, mid, aid, outcome)

    monkeypatch.setattr(runs, 'drive', hold_first)
    monkeypatch.setattr(force_runtime, '_finish', interrupt)
    m = await post(app.api, base + '/missions', **launch_body(catalog), tasks=[task(pool), task(pool, 'docs')])
    url = base + '/missions/' + m['id']
    try:
        async with asyncio.timeout(10):
            while not failed or failed[0] not in app.ctx.extra['force_drivers'][(h, m['id'])][1]:
                await asyncio.sleep(.01)
        await force_runtime.reconcile(app.ctx, h)
        await until(app.api, url, lambda x: any(t['status'] == 'accepted' for t in x['tasks']))
        assert len(launched) == len(set(launched)) == 2
    finally:
        release.set()
    await until(app.api, url, lambda x: x['status'] == 'completed')


async def test_stop_retries_even_for_closed_missions_after_grant_changes(running_app, settings, monkeypatch):
    app = await running_app()
    base, catalog = await setup(app.api)
    pool = catalog['forces'][0]['pools'][0]
    h = host.host_for(settings.state_dir / 'agent-studio/engineering.sqlite3')
    with monkeypatch.context() as patch:
        patch.setattr(force_runtime, 'wake', lambda *args: None)
        m = await post(app.api, base + '/missions', **launch_body(catalog), tasks=[task(pool), task(pool, 'docs')])
        ids = []
        for t in m['tasks']:
            got = await asyncio.to_thread(force_runtime.force_runner.launch, app.ctx, h, m, t, t['attempts'][0])
            ids.append(got['run'])
            await asyncio.to_thread(runs.start_reserved, h, got['run'])
        await post(app.api, base + '/missions/' + m['id'], action='cancel')
    for cap in ('read', 'run'):
        h.session.write(service.set_grant, service.OWNER, m['project'], service.OWNER, cap, False)
    with monkeypatch.context() as patch:
        cancel = runs.cancel_tree

        def interrupted(h, actor, rid):
            if rid == ids[0]:
                raise RuntimeError('concurrent transition')
            return cancel(h, actor, rid)

        patch.setattr(runs, 'cancel_tree', interrupted)
        excluded = await asyncio.to_thread(force_runtime.enforce_stops, h)
        assert excluded == set(ids)
        await h.engine.recover(exclude_roots=excluded)
        assert runs.status_of(h, ids[0]) == 'running'
        assert runs.status_of(h, ids[1]) in runs.TERMINAL
    await force_runtime.reconcile(app.ctx, h)
    await wait_for_drivers(app)
    assert all(runs.status_of(h, rid) in runs.TERMINAL for rid in ids)
    assert h.session.read(force_runtime._open) == []


@pytest.mark.parametrize('cancel', [False, True])
async def test_waiting_assignment_reply_or_stop_before_expiry(running_app, settings, monkeypatch, cancel):
    app = await running_app()
    api = app.api
    base, catalog = await setup(api)
    project = base.split('/')[-2]
    graph = {
        'schemaVersion': 4, 'registry': 'studio@1', 'entry': 'Ask', 'returns': ['completed'],
        'data': {'question': {'type': 'Text', 'input': 'question'}, 'answer': {'type': 'Text'},
                 'result': {'type': 'Text'}},
        'nodes': {
            'Ask': {'kind': 'wait', 'handler': 'core.clarify@1', 'in': {'question': 'question'},
                    'out': {'answer': 'answer'}, 'next': {'answered': {'node': 'End'}, 'timeout': {'node': 'End'}}},
            'End': {'kind': 'end', 'handler': 'core.text-end@1', 'in': {'text': 'question'}, 'out': {'text': 'result'}},
        },
    }
    wf = await Http(api, 'engineering').component(project, 'workflow', 'Ask first', graph)
    pool = catalog['forces'][0]['pools'][0]
    next(t for t in catalog['templates'] if t['id'] == pool['template'])['workflow'] = wf['revision']
    catalog = await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    m = await post(api, base + '/missions', **launch_body(catalog), tasks=[task(pool)])
    url = base + '/missions/' + m['id']
    waiting = await until(api, url, lambda x: x['tasks'][0]['status'] == 'waiting')
    rid = waiting['tasks'][0]['attempts'][0]['run']
    h = host.host_for(settings.state_dir / 'agent-studio/engineering.sqlite3')
    wid = (await api.get(f'{BASE}/runs/{rid}/waits')).json()['waits'][0]['wait']
    if not cancel:
        await post(api, f'{BASE}/runs/{rid}/replies?wait=true', wait=wid, value='Proceed')
        await until(api, url, lambda x: x['status'] == 'completed')
        return

    def conflict(*args):
        raise RuntimeError('concurrent transition')

    async def expire(run):
        raise AssertionError(f'Attempted to expire a stopped workflow: {run}')

    async def interrupted(*args, **kwargs):
        raise RuntimeError('stopped before delivery')

    # Interrupt after admission, then replay the pending provider receipt after cancellation.
    monkeypatch.setattr(runs, 'external_events', lambda db: {'change': ['item']})
    delivery = {'requestId': 'try', 'deliveryId': 'pending', 'run': rid,
                'event': 'change', 'payload': {'item': 'example'}}
    with monkeypatch.context() as patch:
        patch.setattr(h.engine, 'deliver_event', interrupted)
        with pytest.raises(RuntimeError, match='stopped before delivery'):
            await runs.deliver(h, service.OWNER, project, delivery)
        with pytest.raises(RuntimeError, match='stopped before delivery'):
            await runs.reply(h, service.OWNER, rid, {'requestId': 'ordinary', 'wait': wid, 'value': 'Proceed'})

    with monkeypatch.context() as patch:
        patch.setattr(runs, 'cancel_tree', conflict)
        patch.setattr(h.engine, '_expire', expire)
        await post(api, url, action='cancel')
        await wait_for_drivers(app)
        assert not (await interaction.tick(h))['resolved']  # an ordinary reply is not a clarification
        reply = await api.post(f'{BASE}/runs/{rid}/replies?wait=true',
                               json={'requestId': 'late', 'wait': wid, 'value': 'Proceed'})
        assert reply.status_code == 409 and reply.json()['error']['code'] == 'wait_closed'
        with pytest.raises(ApiError) as err:
            await runs.deliver(h, service.OWNER, project, delivery)
        assert err.value.code == 'wait_closed'
        assert runs.status_of(h, rid) == 'waiting'
    await interaction.tick(h)
    assert runs.status_of(h, rid) in runs.TERMINAL


async def test_reply_resuming_into_a_live_agent_rechecks_the_task_branch(running_app, settings, tmp_path):
    settings.workflows = {'live_models': True}
    app = await running_app()
    api = app.api
    base, catalog = await setup(api)
    project = base.split('/')[-2]
    http = Http(api, 'engineering')
    agent = await http.ok('post', f'/projects/{project}/agents', {'requestId': 'n1', 'name': 'Worker'})
    applied = await http.ok('post', f"/agents/{agent['definition']}/apply", {
        'requestId': 'a1', 'baseRevision': agent['revision'], 'liveModel': {'provider': 'opencode', 'model': 'fake/alpha'},
        'interface': {'inputs': {'task': 'Text'}, 'outputs': {'answer': 'Text'}, 'outcomes': {'done': ['answer']}}})
    graph = {
        'schemaVersion': 4, 'registry': 'studio@1', 'entry': 'Ask', 'returns': ['completed'],
        'data': {'question': {'type': 'Text', 'input': 'question'}, 'answer': {'type': 'Text'},
                 'result': {'type': 'Text'}, 'text': {'type': 'Text'}},
        'nodes': {
            'Ask': {'kind': 'wait', 'handler': 'core.clarify@1', 'in': {'question': 'question'},
                    'out': {'answer': 'answer'}, 'next': {'answered': {'node': 'Work'}, 'timeout': {'node': 'Work'}}},
            'Work': {'kind': 'agent', 'handler': applied['handler'], 'in': {'task': 'question'},
                     'out': {'answer': 'result'}, 'next': {'done': {'node': 'End'}}},
            'End': {'kind': 'end', 'handler': 'core.text-end@1', 'in': {'text': 'result'}, 'out': {'text': 'text'}},
        },
    }
    wf = await http.component(project, 'workflow', 'Ask then work', graph)
    repo = tmp_path / 'checkout'
    make_workspace(repo)
    pool = catalog['forces'][0]['pools'][0]
    pool['targets'] = [dict(id='core', repo=str(repo))]
    next(t for t in catalog['templates'] if t['id'] == pool['template'])['workflow'] = wf['revision']
    catalog = await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})
    state = Path(os.environ['FAKE_AGENT_STATE'])
    # Had the CLI been started, it would have answered and completed the task.
    reply = {'outcome': 'done', 'data': {'answer': 'worked'}}
    (state / 'opencode_replies.json').write_text(json.dumps(['```json\n' + json.dumps(reply) + '\n```']))
    m = await post(api, base + '/missions', **launch_body(catalog), tasks=[task(pool, target='core')])
    url = base + '/missions/' + m['id']
    waiting = await until(api, url, lambda x: x['tasks'][0]['status'] == 'waiting')
    first = waiting['tasks'][0]['attempts'][0]
    ws = first['workspace']
    assert Path(ws).parent.name == 'worktrees'
    wid = (await api.get(f"{BASE}/runs/{first['run']}/waits")).json()['waits'][0]['wait']
    subprocess.run(['git', 'switch', '-q', '-c', 'another'], cwd=ws, check=True)
    await post(api, f"{BASE}/runs/{first['run']}/replies?wait=true", wait=wid, value='Proceed')
    end = await until(api, url, lambda x: x['tasks'][0]['attempts'][0]['status'] == 'failed')
    assert 'workspace_unavailable' in end['tasks'][0]['attempts'][0]['error']
    run = await api.get(f"{BASE}/runs/{first['run']}")
    assert 'another' in run.text, run.text[:2000]
    assert not (state / 'opencode_turns.jsonl').exists()
    assert json.loads((state / 'opencode_replies.json').read_text())  # the queued answer was never taken
    await post(api, url, action='cancel')
