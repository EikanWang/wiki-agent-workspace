"""Validate & Improve keeps the chosen repository through mission import and plan replay."""
import asyncio

from backend.app import improve_targets as it
from test_force_catalog import git_repo
from test_improve_targets import S, force_target


async def test_repository_assignment_survives_validation(running_app, tmp_path):
    handle = await running_app()
    ref, cat = await force_target(handle)
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces"
    pool = cat['forces'][0]['pools'][0]
    pool['targets'] = [dict(id=name, repo=str(git_repo(tmp_path / name))) for name in ('one', 'two')]
    saved = await handle.api.post(base, json=dict(requestId='targets', generation=cat['generation'],
                                                  templates=cat['templates'], forces=cat['forces']))
    assert saved.status_code == 200, saved.text
    snap = await asyncio.to_thread(it.snapshot, handle.app, ref, None, 'run')
    tasks = [dict(id='inspect', title='Inspect', pool=pool['id'], target='two')]
    launch = await handle.api.post(base + '/missions', json=dict(requestId='start', forceId=ref['forceId'],
                                   generation=saved.json()['generation'], objective='Inspect', tasks=tasks))
    assert launch.status_code == 201, launch.text
    mid = launch.json()['id']
    await handle.api.post(f'{base}/missions/{mid}', json=dict(action='cancel', requestId='stop'))
    case = await asyncio.to_thread(it.import_run, handle.app, ref, None, mid)
    assert case['source']['observed']['tasks'][0]['target'] == 'two'
    assert case['input']['tasks'][0]['target'] == 'two'
    replay = await it.execute(handle.app, ref, None, snap['definition'], case['input'])
    assert replay['execution']['error'] is None, replay
    assert replay['output']['tasks'][0]['target'] == 'two'
