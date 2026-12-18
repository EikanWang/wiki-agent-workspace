"""Durable mission transitions and independent drivers for their Studio workflow runs.

Only scheduling decisions run inside the Studio write transaction. Each reserved attempt can then
launch independently. A force_dispatch row is committed with run_meta so even an interruption before
the workflow id was copied into the board leaves an unambiguous run to follow, or to cancel.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from ..errors import ApiError
from ..workflows.routes import _spawn
from . import force_catalog, force_insights, force_manager, force_runner, force_schedule, runs, service
from .release import canonical

log = logging.getLogger(__name__)
ACTIVE = ('running', 'waiting')
DONE = ('completed', 'cancelled', 'failed')


def require(db, actor, project, cap='read'):
    if actor != service.OWNER:
        raise service.forbidden('Task forces are available to the local owner.')
    service.require_cap(db, actor, project, 'read')
    if cap != 'read':
        service.require_cap(db, actor, project, cap)


def history(db, actor, project):
    require(db, actor, project)
    rows = db.execute("SELECT mission_id AS id,status,created,updated,json_extract(body,'$.objective') AS objective,"
                      "json_extract(body,'$.snapshot.force.name') AS forceName FROM force_mission "
                      "WHERE project_id=? ORDER BY created DESC", (project,))
    return {'missions': [dict(r) for r in rows]}


def read(db, actor, project, mid):
    require(db, actor, project)
    return _load(db, project, mid)


def _load(db, project, mid):
    row = db.execute('SELECT body FROM force_mission WHERE mission_id=? AND project_id=?', (mid, project)).fetchone()
    if row is None:
        raise service.missing('Mission not found.')
    return json.loads(row[0])


def _store(db, m):
    m['updated'] = service.now()
    db.execute('INSERT INTO force_mission(mission_id,project_id,status,created,updated,body) VALUES(?,?,?,?,?,?) '
               'ON CONFLICT(mission_id) DO UPDATE SET status=excluded.status, updated=excluded.updated, body=excluded.body',
               (m['id'], m['project'], m['status'], m['created'], m['updated'], canonical(m)))


def change(db, actor, project, mid, body):
    """A receipt stores a reference only. Replays return the current state, including any later progress."""
    require(db, actor, project, 'run')

    def apply():
        if mid is None:
            if not isinstance(body.get('forceId'), str) or type(body.get('generation')) is not int:
                raise service.bad('Choose a saved task force and its catalog generation.')
            objective = body.get('objective')
            if not isinstance(objective, str) or not objective.strip() or len(objective) > 16000:
                raise service.bad('Enter an objective of 1 to 16,000 characters.', location='objective')
            if 'tasks' in body and not isinstance(body['tasks'], list):
                raise service.bad('tasks must be a list.', location='tasks')
            snapshot = force_catalog.snapshot(db, actor, project, body['forceId'], body['generation'])
            m = force_schedule.create(service.new_id(), project, objective.strip(), snapshot, body.get('tasks'))
            lessons = force_insights.context(db, actor, project)
            if lessons:
                m.setdefault('notes', []).extend(lessons)
                if m['manager']:
                    m['manager'][0]['prompt'] = force_manager.prompt(m, 'plan')
        else:
            m = read(db, actor, project, mid)
            if body.get('action') in ('accept', 'revise'):
                require(db, actor, project, 'approve')
                if not isinstance(body.get('expectedAttempt'), str) or not body['expectedAttempt']:
                    raise service.bad('Supply the id of the attempt you reviewed.', location='expectedAttempt')
            force_schedule.action(m, service.strip_key(body))
        force_schedule.advance(m)
        _store(db, m)
        return {'id': m['id']}

    ref = service.receipt(db, actor, 'mission', body.get('requestId'),
                          [project, mid, service.strip_key(body)], apply)
    return read(db, actor, project, ref['id'])


def _attempts(m):
    for attempt in m['manager']:
        yield None, attempt
    for task in m['tasks']:
        for attempt in task['attempts']:
            yield task, attempt


def _current(db, project, mid, aid):
    m = _load(db, project, mid)
    for task, attempt in _attempts(m):
        if attempt['id'] == aid:
            return m, task, attempt
    raise service.missing('Unknown mission attempt.')


def _active(m, attempt):
    return attempt['status'] in ACTIVE and m['status'] not in DONE


def _bind(db, project, mid, aid):
    """Reconcile the board with a reservation from this process or a previous one."""
    m, task, attempt = _current(db, project, mid, aid)
    if not _active(m, attempt) and _drop_unstarted(db, aid):
        attempt.pop('run', None)
        _store(db, m)
        return m, task, attempt
    if not attempt.get('run'):
        row = db.execute('SELECT run_id,workspace FROM force_dispatch WHERE attempt_id=? AND mission_id=?',
                         (aid, mid)).fetchone()
        if row:
            attempt.update(run=row[0], workspace=row[1])
            _store(db, m)
    return m, task, attempt


def _drop_unstarted(db, aid):
    """Discard only a failed reservation with no engine run. Keep the failure in the attempt history."""
    row = db.execute("SELECT d.run_id FROM force_dispatch d JOIN run_meta m USING(run_id) "
                     "WHERE attempt_id=? AND m.state='launching' AND NOT EXISTS "
                     "(SELECT 1 FROM wf_runs r WHERE r.id=d.run_id)", (aid,)).fetchone()
    if not row:
        return False
    db.execute('DELETE FROM force_dispatch WHERE attempt_id=?', (aid,))
    db.execute("DELETE FROM request_receipt WHERE scope='force-launch' AND json_extract(response,'$.run')=?", (row[0],))
    db.execute('DELETE FROM run_meta WHERE run_id=?', (row[0],))
    return True


def _finish(db, project, mid, aid, outcome):
    m, _, attempt = _current(db, project, mid, aid)
    if outcome['status'] == 'failed' and _drop_unstarted(db, aid):
        attempt.pop('run', None)
        _store(db, m)
    if not _active(m, attempt):  # a late answer cannot reopen a cancelled or replaced assignment
        return
    if attempt['status'] == outcome['status'] and outcome['status'] in ACTIVE:
        return
    force_schedule.finish(m, aid, **outcome)
    force_schedule.advance(m)
    _store(db, m)


def _dispatch_for_run(db, rid):
    return db.execute('SELECT m.project_id,m.mission_id FROM force_dispatch d '
                      'JOIN force_mission m USING(mission_id) WHERE d.run_id=?', (rid,)).fetchone()


def accepts_input(db, rid):
    """A reply must respect an assignment stop even if its engine tree is still waiting."""
    row = db.execute('SELECT m.project_id,m.mission_id,d.attempt_id FROM force_dispatch d '
                     'JOIN force_mission m USING(mission_id) WHERE d.run_id=?', (rid,)).fetchone()
    if not row:
        return True
    m, _, attempt = _current(db, *row)
    return _active(m, attempt) and {'read', 'run'} <= service.caps(db, service.OWNER, row[0])


async def run_changed(ctx, h, rid):
    """An external reply or cancellation can move an assignment while its driver is at rest."""
    owner = await asyncio.to_thread(h.session.read, _dispatch_for_run, rid)
    if owner:
        wake(ctx, h, *owner)


async def _drive(ctx, h, project, mid, aid):
    """One attempt only. The engine owns child calls, budgets, waits, retries and run recovery."""
    args = project, mid, aid

    def allowed(db, starting=False):
        latest, _, assignment = _current(db, *args)
        return (_active(latest, assignment) and (not starting or latest['status'] != 'paused')
                and {'read', 'run'} <= service.caps(db, service.OWNER, project))

    m, task, attempt = await asyncio.to_thread(h.session.write, _bind, *args)
    if not _active(m, attempt):
        return
    try:
        if not attempt.get('run'):
            if m['status'] == 'paused':
                return
            try:
                await asyncio.to_thread(force_runner.launch, ctx, h, m, task, attempt)
            except Exception:
                # A crash after committing run_meta can still leave a usable run or reservation.
                m, task, attempt = await asyncio.to_thread(h.session.write, _bind, *args)
                if not attempt.get('run'):
                    raise
            m, task, attempt = await asyncio.to_thread(h.session.write, _bind, *args)
        if not _active(m, attempt):
            return
        rid = attempt['run']

        def start():
            if runs.status_of(h, rid) == 'launching':
                if not h.session.read(allowed, True):
                    return
                force_runner.validate_reserved(m, task, attempt)
            runs.start_reserved(h, rid, permitted=lambda db: allowed(db, True))

        await asyncio.to_thread(start)
        state = await asyncio.to_thread(runs.status_of, h, rid)
        if state == 'launching' or not await asyncio.to_thread(h.session.read, allowed):
            return
        if state == 'running':
            await runs.drive(h, rid)
        outcome = await asyncio.to_thread(force_runner.outcome, h, rid)
        if (m.get('engineering') and task and task['id'] == 'verify' and outcome['status'] == 'completed'):
            # finish() can immediately reopen implementation on REWORK. Check before that transition,
            # outside the store write lock, even when the worker isn't submitting a PASS.
            from .. import engineering_force
            try:
                await asyncio.to_thread(engineering_force.validate_qa, m, Path(attempt['workspace']), attempt)
            except ApiError as exc:
                await asyncio.to_thread(engineering_force._fail, h, project, mid, exc.message)
                return
    except Exception as exc:
        if not isinstance(exc, ApiError):
            log.exception('Studio mission %s: attempt %s failed', mid, aid)
        outcome = {'status': 'failed', 'error': exc.message if isinstance(exc, ApiError) else
                   'The workflow could not run. Check the Studio server log.'}
    await asyncio.to_thread(h.session.write, _finish, *args, outcome)
    return outcome['status'] == 'running'  # a held engine is checked on the next notification


def _pending(db, project, mid):
    """Return work to start/follow and outstanding cancellations. Waiting runs wake on reply or expiry."""
    m = _load(db, project, mid)
    authorized = {'read', 'run'} <= service.caps(db, service.OWNER, project)
    dispatched = {r[0]: (r[1], r[2]) for r in db.execute(
        'SELECT d.attempt_id,d.run_id,r.status FROM force_dispatch d LEFT JOIN wf_runs r ON r.id=d.run_id '
        'WHERE d.mission_id=?', (mid,))}
    work, stop = [], []
    for _, a in _attempts(m):
        rid, state = dispatched.get(a['id'], (None, None))
        if not authorized or not _active(m, a):
            if rid and state and state not in runs.TERMINAL:
                stop.append(rid)
            elif rid and not state and not _active(m, a):
                work.append(a['id'])  # _bind discards a cancelled reservation, without starting it
        elif not state and m['status'] == 'paused':
            continue
        elif a['status'] != 'waiting' or state != 'waiting':
            work.append(a['id'])
    return work, stop


def _stop(h, rid):
    # A concurrent transition may win the engine's version check. Every outstanding cancellation
    # remains discoverable by the ticker, even after the board is terminal.
    try:
        runs.cancel_tree(h, service.OWNER, rid)
    except Exception:
        log.exception('Studio: cancellation of %s will be retried', rid)


def wake(ctx, h, project, mid):
    """Coalesce notifications without waiting for sibling workers. All driver state is loop-local."""
    drivers = ctx.extra.setdefault('force_drivers', {})
    key = (h, mid)
    if key in drivers:
        event, deferred = drivers[key]
        deferred.clear()
        event.set()
        return
    dirty, deferred = drivers[key] = asyncio.Event(), set()
    dirty.set()

    async def supervise():
        active: dict[str, asyncio.Task[Any]] = {}
        try:
            while True:
                await dirty.wait()
                dirty.clear()
                deferred.update(aid for aid, t in active.items()
                                if t.done() and not t.cancelled() and (t.exception() or t.result()))
                active = {aid: t for aid, t in active.items() if not t.done()}
                try:
                    work, stop = await asyncio.to_thread(h.session.read, _pending, project, mid)
                except Exception:
                    log.exception('Studio: cannot reconcile mission %s', mid)
                    if not active:
                        return
                    continue
                for rid in stop:
                    await asyncio.to_thread(_stop, h, rid)
                for aid in work:
                    if aid not in active and aid not in deferred:
                        t = active[aid] = _spawn(ctx, _drive(ctx, h, project, mid, aid))
                        t.add_done_callback(lambda _: dirty.set())
                if not active and not dirty.is_set():
                    return
        finally:
            drivers.pop(key, None)
    _spawn(ctx, supervise())


def _open(db):
    return [tuple(r) for r in db.execute("SELECT project_id,mission_id FROM force_mission m "
                                         "WHERE status NOT IN ('completed','cancelled','failed') OR EXISTS ("
                                         "SELECT 1 FROM force_dispatch d LEFT JOIN wf_runs r ON r.id=d.run_id "
                                         "WHERE d.mission_id=m.mission_id AND (r.id IS NULL OR r.status IN ('running','waiting')))")]


async def reconcile(ctx, h):
    for project, mid in await asyncio.to_thread(h.session.read, _open):
        wake(ctx, h, project, mid)


def enforce_stops(h):
    """Stop cancelled trees before recovery, admitted answers or wait expiry could advance them.

    Include a root in the exclusion set even when a racing engine transition thwarts cancellation.
    Interrupted reservations without engine state are handled by the normal mission driver.
    """
    def interrupted(db):
        return [tuple(r) for r in db.execute(
            "SELECT DISTINCT m.project_id,m.mission_id FROM force_mission m JOIN force_dispatch d USING(mission_id) "
            "JOIN wf_runs r ON r.id=d.run_id WHERE r.status IN ('running','waiting')")]

    excluded = set()
    for project, mid in h.session.read(interrupted):
        try:
            _, stop = h.session.read(_pending, project, mid)
            excluded.update(stop)
        except Exception:
            log.exception('Studio: cannot read mission %s while checking for stops', mid)
            excluded.update(h.session.read(lambda db: [r[0] for r in db.execute(
                'SELECT run_id FROM force_dispatch WHERE mission_id=?', (mid,))]))
            continue
        for rid in stop:
            _stop(h, rid)
    return excluded
