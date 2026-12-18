"""Checks of team workflows in Validate & Improve and the real mission ledger."""
import asyncio

import pytest

from backend.app import improve_targets as it
from test_force_runtime import until
from test_improve_targets import S, force_target


@pytest.mark.parametrize('mode', ['workflow', 'hybrid'])
async def test_validation_preserves_stages_without_dispatching_workers(running_app, mode):
    handle = await running_app()
    api, app = handle.api, handle.app
    ref, cat = await force_target(handle)
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces"
    force = cat['forces'][0]
    first, second = [p['id'] for p in force['pools']]
    force.update(orchestration=mode, stages=[
        dict(id='prepare', title='Prepare', pool=first, dependsOn=[], criteria='Complete draft', approval=True),
        dict(id='verify', title='Verify', pool=second, dependsOn=['prepare'], criteria='Report defects')])
    saved = await api.post(base, json=dict(requestId='flow', generation=cat['generation'],
                                           templates=cat['templates'], forces=cat['forces']))
    assert saved.status_code == 200, saved.text
    snap = await asyncio.to_thread(it.snapshot, app, ref, None, 'run')
    launch = dict(requestId='go', forceId=force['id'], generation=saved.json()['generation'], objective='Prepare')
    if mode == 'hybrid':
        launch['tasks'] = [dict(id='draft', title='Write', stage='prepare', pool=first),
                           dict(id='review', title='Check', stage='verify', pool=second)]
    else:
        assert snap['execution']['workflowPlan'] and not snap['execution']['planByManager']
    response = await api.post(base + '/missions', json=launch)
    assert response.status_code == 201, response.text
    m = response.json()
    mid = m['id']
    assert m['tasks'][1]['status'] == 'blocked' and not m['manager']
    assert (await api.post(base + '/missions', json=launch)).json()['id'] == mid
    await until(api, f'{base}/missions/{mid}', lambda mission: mission['tasks'][0]['status'] == 'submitted')
    cancelled = await api.post(f'{base}/missions/{mid}', json=dict(action='cancel', requestId='end'))
    assert cancelled.status_code == 200
    case = await asyncio.to_thread(it.import_run, app, ref, None, mid)
    assert [t['stage'] for t in case['source']['observed']['tasks']] == ['prepare', 'verify']
    if mode == 'workflow':
        assert case['input'] == {'objective': 'Prepare'}
        snap['definition']['force']['stages'][0]['title'] = 'Revised draft'
    else:
        assert case['input']['tasks'][1]['stage'] == 'verify'
    result = await it.execute(app, ref, None, snap['definition'], case['input'])
    assert not result['execution']['error'] and result['usage']['calls'] == 0, result
    a, b = result['output']['tasks']
    assert a['stage'] == 'prepare' and b['stage'] == 'verify' and b['dependsOn'] == [a['id']]
    if mode == 'workflow':
        assert a['title'] == 'Revised draft'
    assert (await api.get(f'{base}/missions/{mid}')).json() == cancelled.json()
