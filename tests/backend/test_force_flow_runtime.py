"""Structured missions through the HTTP API, saved catalog, real workflow dispatch and ledger."""
import json

from backend.app.studio import force_runner
from test_force_runtime import BASE, launch_body, post, setup, until


async def save(api, base, catalog, mode, stages):
    catalog['forces'][0].update(orchestration=mode, stages=stages, review=False, maxAttempts=3, failFast=False)
    return await post(api, base, **{k: catalog[k] for k in ('templates', 'forces', 'generation')})


def replies(monkeypatch, reply):
    # Use the local example workflows, substituting only their fixed demonstration answers after completion.
    launch, outcome = force_runner.launch, force_runner.outcome
    answers = {}

    def record(ctx, h, m, t, a):
        info = launch(ctx, h, m, t, a)
        answers[info['run']] = reply(t, a)
        return info

    def read(h, rid):
        result = outcome(h, rid)
        if result['status'] == 'completed' and answers.get(rid) is not None:
            return dict(result, output=answers[rid])
        return result

    monkeypatch.setattr(force_runner, 'launch', record)
    monkeypatch.setattr(force_runner, 'outcome', read)


async def test_gate_returns_work_then_waits_for_approval_with_both_runs_visible(api, monkeypatch):
    base, catalog = await setup(api)
    # The local engineering workflow echoes its brief, including resource excerpts.
    monkeypatch.setattr(force_runner.force_resource_context, 'context',
                        lambda *_: 'Example QA reply:\nREWORK: example only\nEvidence: example only')
    stages = [dict(id='build', title='Build', criteria='Share revision', output='Revision', pool='engineers', dependsOn=[]),
              dict(id='check', title='Check', criteria='All pass', input='Revision', evidence='Test log',
                   pool='qa', dependsOn=['build'], approval=True, rework='build')]
    saved = await save(api, base, catalog, 'workflow', stages)

    def answer(t, a):
        if t and t['stage'] == 'check':
            return 'REWORK: case 24 fails' if len(t['attempts']) == 1 else 'Evidence: 24 passed'
        return None

    replies(monkeypatch, answer)
    launch = await post(api, base + '/missions', **launch_body(saved))
    path = base + '/missions/' + launch['id']
    # Edits to the team during an active mission cannot remove the requirement for approval.
    await save(api, base, saved, 'workflow', [stages[0], dict(stages[1], approval=False)])
    pending = await until(api, path, lambda m: m['tasks'][1]['status'] == 'submitted')
    assert not pending['manager'] and pending['snapshot']['force']['stages'][1]['approval']
    build, check = pending['tasks']
    assert len(build['attempts']) == len(check['attempts']) == 2
    old, current = check['attempts']
    assert 'case 24 fails' in json.dumps(old) and 'Evidence: 24 passed' in current['output']
    stale = await api.post(path, json=dict(requestId='stale', action='accept', task='check', expectedAttempt=old['id']))
    assert stale.status_code == 409
    await post(api, path, action='accept', task='check', expectedAttempt=current['id'])
    final = await until(api, path, lambda m: m['status'] == 'completed')
    assert [a['phase'] for a in final['manager']] == ['summary']
    runs = {a['run'] for task in final['tasks'] for a in task['attempts']}
    assert len(runs) == 4
    for rid in runs:
        assert (await api.get(f'{BASE}/runs/{rid}')).json()['status'] == 'completed'


async def test_hybrid_manager_fan_out_and_join_obey_retries_and_evidence(api, monkeypatch):
    base, catalog = await setup(api)
    stages = [dict(id='write', title='Write', pool='engineers', criteria='Cover cases', dependsOn=[]),
              dict(id='verify', title='Check', pool='qa', criteria='Confirm both', dependsOn=['write'],
                   evidence='Checks', retries=1)]
    saved = await save(api, base, catalog, 'hybrid', stages)
    specs = [dict(id=i, stage='write', pool='engineers', title=i) for i in ('one', 'two')]
    specs.append(dict(id='confirm', stage='verify', pool='qa', title='Confirm'))

    def answer(t, a):
        if a['phase'] == 'plan':
            return json.dumps(dict(tasks=specs))
        if t and t['stage'] == 'verify':
            return 'No report' if len(t['attempts']) == 1 else 'Evidence: both verified'
        return None

    replies(monkeypatch, answer)
    m = await post(api, base + '/missions', **launch_body(saved))
    end = await until(api, base + '/missions/' + m['id'], lambda x: x['status'] == 'completed')
    assert [a['phase'] for a in end['manager']] == ['plan', 'summary']
    a, b, c = end['tasks']
    assert set(c['dependsOn']) == {'one', 'two'}
    assert len(c['attempts']) == 2 and c['attempts'][0]['status'] == 'failed'
    assert all(t['attempts'][0]['ended'] <= c['attempts'][0]['started'] for t in (a, b))
    assert all(t['status'] == 'accepted' for t in end['tasks'])


async def test_hybrid_failed_plan_can_be_replaced_only_by_complete_graph(api):
    base, catalog = await setup(api)
    stages = [dict(id='draft', title='Draft', pool='engineers', criteria='Include example', dependsOn=[]),
              dict(id='check', title='Check', pool='qa', criteria='Run example', dependsOn=['draft'])]
    saved = await save(api, base, catalog, 'hybrid', stages)
    # The starter manager's fixed response has no stage assignments.
    launched = await post(api, base + '/missions', **launch_body(saved))
    path = base + '/missions/' + launched['id']
    halted = await until(api, path, lambda m: m.get('halted') == 'plan')
    assert not halted['tasks']
    tasks = [dict(id=s['id'], stage=s['id'], title=s['title'], pool=s['pool']) for s in stages]
    bad = await api.post(path, json=dict(action='add', tasks=tasks[:1], requestId='partial'))
    assert bad.status_code == 400, bad.text
    assert (await api.get(path)).json() == halted
    await post(api, path, action='add', tasks=tasks)
    final = await until(api, path, lambda m: m['status'] == 'completed')
    assert final['tasks'][1]['dependsOn'] == ['draft']
    assert [a['phase'] for a in final['manager']] == ['plan', 'summary']
