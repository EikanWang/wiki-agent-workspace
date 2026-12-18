"""Engineering usage accounting and the per-issue budget gate (`backend.app.engineering_usage`)."""
import asyncio
import json
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from backend.app import engineering_usage as eu
from backend.app.studio import host, routes as studio_routes, runs, service, store
from backend.app.studio.impls.core import ExpressionProvider
from studio_support import Studio, w_graph

BASE = '/api/v1/studio/stores/default'
SCHEMA = """
CREATE TABLE force_mission(mission_id TEXT PRIMARY KEY, project_id TEXT, status TEXT, created REAL, updated REAL, body TEXT);
CREATE TABLE force_dispatch(attempt_id TEXT PRIMARY KEY, mission_id TEXT, run_id TEXT, workspace TEXT);
CREATE TABLE wf_runs(id TEXT PRIMARY KEY, root_id TEXT, status TEXT);
CREATE TABLE pending_dispatch(call_id TEXT PRIMARY KEY, run_id TEXT);
CREATE TABLE branch_origin(child_run TEXT PRIMARY KEY, parent_run TEXT);
CREATE TABLE capability(ref TEXT PRIMARY KEY, descriptor TEXT);
CREATE TABLE dispatch_record(attempt_id TEXT PRIMARY KEY, run_id TEXT, op_id TEXT, attempt_no INTEGER, provider TEXT,
                             state TEXT, recorded_seq INTEGER);
CREATE TABLE usage_observation(attempt_id TEXT, run_id TEXT, metric TEXT, report TEXT, value INTEGER, unit TEXT,
                               source TEXT, report_id TEXT, recorded_seq INTEGER);
"""


class Store:
    """A minimal in-memory picture of the Studio tables the accounting reads."""

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO capability VALUES('provider.cli@1', ?)", (json.dumps({'usageScope': 'host'}),))
        self.seq = 0

    def mission(self, mid, project='p1', board_runs=(), dispatched=()):
        body = {'id': mid, 'manager': [{'id': f'{mid}-m', 'run': r} for r in board_runs], 'tasks': []}
        self.db.execute('INSERT INTO force_mission VALUES(?,?,?,?,?,?)', (mid, project, 'running', 0, 0, json.dumps(body)))
        for i, r in enumerate(dispatched):
            self.db.execute('INSERT INTO force_dispatch VALUES(?,?,?,?)', (f'{mid}-a{i}', mid, r, '/tmp/x'))

    def run(self, rid, status='completed', root=None):
        self.db.execute('INSERT INTO wf_runs VALUES(?,?,?)', (rid, root, status))

    def attempt(self, run, provider='provider.metered@1', **metrics):
        self.seq += 1
        aid = f'da{self.seq}'
        self.db.execute('INSERT INTO dispatch_record VALUES(?,?,?,?,?,?,?)', (aid, run, 'op', 1, provider, 'succeeded', self.seq))
        for m, v in metrics.items():
            report = 'absent' if v is None else 'final'
            self.db.execute('INSERT INTO usage_observation VALUES(?,?,?,?,?,?,?,?,?)',
                            (aid, run, m, report, v, 'token', provider, m, self.seq))
        return aid


def test_metered_attempts_of_every_run_and_fork_are_summed_but_cost_stays_unknown():
    s = Store()
    s.mission('m1', board_runs=['r1'], dispatched=['r1', 'r2'])
    s.run('r1'), s.run('r1.child', root='r1'), s.run('r2', status='failed'), s.run('f1')
    s.db.execute("INSERT INTO branch_origin VALUES('f1','r1.child')")  # a fork of a nested invocation
    s.attempt('r1', input_tokens=100, output_tokens=20)
    s.attempt('r2', input_tokens=0, output_tokens=0)  # a reported zero is known
    s.attempt('f1', input_tokens=5, output_tokens=7)
    s.attempt('other', input_tokens=1000, output_tokens=1000)  # another issue's run: never read
    u = eu.collect(s.db, 'p1', ['m1'])
    assert u['tokens'] == 132 and u['cost_usd'] is None and u['complete'] is False
    d = u['detail']
    assert d['tokensComplete'] is True and d['costComplete'] is False and d['runs'] == 3 and d['attempts'] == 3
    assert (d['inputTokens'], d['outputTokens']) == (105, 27)
    assert any('dollar' in r for r in d['reasons'])
    assert eu.budget_block(u, 1000, 0) == ''
    assert 'exhausted' in eu.budget_block(u, 132, 0)
    assert 'Spend budget unavailable' in eu.budget_block(u, 0, 5.0)


def test_opaque_unreported_estimated_and_in_flight_usage_is_never_zero():
    s = Store()
    s.mission('m1', dispatched=['r1'])
    s.run('r1', status='running')
    s.attempt('r1', input_tokens=10, output_tokens=5)
    s.attempt('r1', provider='provider.cli@1')  # one opaque host CLI invocation
    s.attempt('r1', input_tokens=3, output_tokens=None)  # partial report
    est = s.attempt('r1')
    s.db.execute("INSERT INTO usage_observation VALUES(?,?,?,?,?,?,?,?,?)",
                 (est, 'r1', 'input_tokens', 'final', 50, 'token', 'estimate:utf8-bytes-4@1', 'estimate', 9))
    u = eu.collect(s.db, 'p1', ['m1'])
    d = u['detail']
    assert u['complete'] is False and d['tokensComplete'] is False and u['cost_usd'] is None
    assert u['tokens'] == 18  # a known lower bound: the estimate is not reported usage
    assert d['opaque'] and len(d['unreported']) == 2 and d['inFlight'] == ['r1']
    assert eu.budget_block(u, 10, 0).startswith('Token budget exhausted')  # the lower bound already exceeds
    assert eu.budget_block(u, 100, 0).startswith('Token budget unavailable')
    assert eu.budget_block(u, 0, 0) == ''


@pytest.mark.parametrize('call', ['legacy', 'leased:foreign:1234'])
def test_unresolved_reservation_is_not_running(call):
    s = Store()
    s.mission('m1', dispatched=['r1'])
    s.run('r1')
    s.db.execute('INSERT INTO pending_dispatch VALUES(?,?)', (call, 'r1'))
    u = eu.collect(s.db, 'p1', ['m1'])
    assert not u['detail']['inFlight'] and u['tokens'] is u['cost_usd'] is None
    assert 'Cannot establish the outcome' in eu.budget_block(u, 100, 0)
    assert 'clear the repository token limit' in eu.budget_block(u, 100, 0)


def test_only_opaque_usage_has_no_token_count():
    s = Store()
    s.mission('m1', dispatched=['r1'])
    s.run('r1')
    s.attempt('r1', provider='provider.cli@1')
    u = eu.collect(s.db, 'p1', ['m1'])
    assert u['tokens'] is None and u['complete'] is False
    assert 'unavailable' in eu.budget_block(u, 1, 0)


def test_missing_mission_or_other_project_is_unavailable_and_nothing_dispatched_is_zero():
    s = Store()
    s.mission('m1', dispatched=[])
    s.mission('m2', project='p2')
    u = eu.collect(s.db, 'p1', ['m1'])
    assert (u['tokens'], u['cost_usd'], u['complete']) == (0, 0.0, True)
    assert eu.budget_block(u, 10, 1.0) == ''
    u = eu.collect(s.db, 'p1', ['m1', 'm2'])
    assert u['complete'] is False and u['tokens'] is None and u['detail']['missingMissions'] == ['m2']
    assert 'not found' in eu.budget_block(u, 10, 0)


@pytest.mark.parametrize('usage,tl,ul,want', [
    ({'tokens': 5, 'cost_usd': 0.5, 'complete': True}, 0, 0, ''),
    ({'tokens': 5, 'cost_usd': 0.5, 'complete': True}, 6, 0.6, ''),
    ({'tokens': 5, 'cost_usd': 0.5, 'complete': True}, 5, 0, 'Token budget exhausted'),
    ({'tokens': 9007199254740995, 'complete': True}, 9007199254740995, 0, '9,007,199,254,740,995 of 9,007,199,254,740,995'),
    ({'tokens': 5, 'cost_usd': 0.5, 'complete': True}, 0, 0.5, 'Spend budget exhausted'),
    ({'tokens': None, 'cost_usd': None, 'complete': False}, 1, 0, 'Token budget unavailable'),
    ({'tokens': 5, 'cost_usd': None, 'complete': True}, 0, 1, 'Spend budget unavailable'),
    ({'tokens': True, 'cost_usd': 0, 'complete': True}, 1, 0, 'Token budget unavailable'),
    (None, 1, 0, 'Usage is unavailable'),
    ({'tokens': 0, 'cost_usd': 0, 'complete': True}, -1, 0, 'invalid'),
    ({'tokens': 0, 'cost_usd': 0, 'complete': True}, 0, float('nan'), 'invalid'),
])
def test_budget_block(usage, tl, ul, want):
    got = eu.budget_block(usage, tl, ul)
    assert want in got if want else got == ''


@pytest.mark.parametrize('error', [store.Invalid, sqlite3.OperationalError])
async def test_read_failure_is_unknown(monkeypatch, error):
    def read(*args):
        raise error('unreadable')

    monkeypatch.setattr(studio_routes, '_host', lambda *a: SimpleNamespace(session=SimpleNamespace(read=read)))
    u = await eu.usage(None, 'project', ['mission'], store='fake')
    assert u['tokens'] is u['cost_usd'] is None and not u['complete']
    assert 'unreadable' in eu.budget_block(u, 100, 0)


@pytest.mark.parametrize('before,restart,cancel', [(True, False, True), (False, False, True),
                                                  (False, True, True), (False, True, False), (True, True, False)])
async def test_cancel_during_dispatch_keeps_usage_unknown(running_app, monkeypatch, before, restart, cancel):
    app = await running_app()
    entered, release = threading.Event(), threading.Event()
    original = ExpressionProvider.answer
    checked = host.access.check_dispatch
    invoke = host.LocalModel._invoke
    finished = threading.Event()
    recovering, finish_recovery = threading.Event(), threading.Event()
    called = []
    roots = []

    def wrapped(*args):
        try:
            return invoke(*args)
        finally:
            finished.set()

    def check(h, hc, request, box):
        checked(h, hc, request, box)
        roots.append(box.root)
        if before and len(roots) == 1:
            entered.set()
            assert release.wait(30)

    monkeypatch.setattr(host.access, 'check_dispatch', check)
    monkeypatch.setattr(host.LocalModel, '_invoke', wrapped)

    def answer(self, meta, data, settings, toolbox=None):
        called.append(True)
        entered.set()
        if before and not cancel:
            recovering.set()
            assert finish_recovery.wait(30)
        elif len(called) == 1:
            assert release.wait(30)
        return original(self, meta, data, settings, toolbox)

    monkeypatch.setattr(ExpressionProvider, 'answer', answer)

    async def post(path, **body):
        r = await app.api.post(path, json={'requestId': service.new_id(), **body})
        assert r.status_code in (200, 201), r.text
        return r.json()

    await post(BASE + '/init')
    project = (await post(BASE + '/projects', name='Cancel'))['project']
    base = f'{BASE}/projects/{project}/task-forces'
    catalog = await post(base + '/starter', generation=0)
    h = studio_routes._host(app.ctx, 'default')
    try:
        m = await post(base + '/missions', generation=catalog['generation'], forceId=catalog['forces'][0]['id'],
                       objective='Investigate a regression.')
        assert await asyncio.to_thread(entered.wait, 20)
        rid = roots[0]
        # The engine records cancellation as a terminal failure with exit reason 'cancelled'.
        if cancel:
            assert runs.cancel(h, service.OWNER, rid)['status'] in eu.TERMINAL
            assert h.engine.load(rid).exit_reason == 'cancelled'
        if restart:
            await app.stop()
            if before and not cancel:
                startup = asyncio.create_task(running_app())
                try:
                    assert await asyncio.to_thread(recovering.wait, 20)
                    release.set()
                    assert await asyncio.to_thread(finished.wait, 10)
                    assert called == [True]
                finally:
                    finish_recovery.set()
                    await startup
                return
            app = await running_app()
            h = studio_routes._host(app.ctx, 'default')
            if not cancel:
                await runs.drive(h, rid)
                assert called == [True] and rid in h.deferred_roots
                assert not runs.usage(h, service.OWNER, rid)['attempts']
        u = await eu.usage(app.app, project, [m['id']])
        if before:
            assert u['tokens'] == 0 and u['complete']
        else:
            assert u['tokens'] is u['cost_usd'] is None and u['detail']['inFlight'] == [rid]
            assert 'unavailable' in eu.budget_block(u, 100, 0)
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 20)
    if not cancel:
        await runs.resume_deferred(app.ctx, h, set())
        await asyncio.gather(*app.ctx.extra['studio_recovery'].values())
        assert rid not in h.deferred_roots and runs.status_of(h, rid) != 'running'
        attempts = runs.usage(h, service.OWNER, rid)['attempts']
        assert [a['state'] for a in attempts] == ['succeeded', 'succeeded']
        assert attempts[0]['op'] == attempts[1]['op']
        return
    if before:
        assert not called
        assert not h.session.read(lambda db: db.execute('SELECT 1 FROM pending_dispatch').fetchone())
        return
    detail = (await eu.usage(app.app, project, [m['id']]))['detail']
    assert detail['attempts'] == 1 and detail['tokensComplete'] and not detail['inFlight'], detail
    assert len(runs.usage(h, service.OWNER, rid)['attempts']) == 1
    assert not h.session.read(lambda db: db.execute('SELECT 1 FROM pending_dispatch WHERE run_id=?', (rid,)).fetchone())


def _undriven(st):
    st.new_project('Recovery')
    agent = st.take_agent()['agent']['revision']
    rev = st.component('workflow', 'Work', w_graph(agent))['revision']
    return st.launch(rev, {'remaining': st.input('remaining', 'Integer', 10),
                           'width': st.input('width', 'Integer', 2)}, drive=False)


@pytest.mark.parametrize('call', ['legacy', 'leased:foreign:1234'])
async def test_unresolved_recovery_has_owner_stop(tmp_path, call):
    st = Studio(tmp_path / 'held.sqlite3')
    try:
        rid = _undriven(st)
        st.w(lambda db: db.execute('INSERT INTO pending_dispatch(call_id,run_id) VALUES(?,?)', (call, rid)))
        runs.recover(st.host)
        assert 'cancel' in st.run(rid)['recoveryHold']
        assert await runs.drive(st.host, rid) == 'running'
        assert not runs.usage(st.host, st.actor, rid)['attempts']
        assert runs.cancel(st.host, st.actor, rid)['status'] in runs.TERMINAL
        runs.recover(st.host)
        assert rid not in st.host.deferred_roots and 'recoveryHold' not in st.run(rid)
        assert st.r(lambda db: db.execute('SELECT call_id FROM pending_dispatch').fetchone()[0]) == call
    finally:
        st.close()


async def test_deferred_recovery_independent_stores_and_retry(tmp_path, monkeypatch):
    ctx = SimpleNamespace(extra={})
    first, second = Studio(tmp_path / 'one.sqlite3'), Studio(tmp_path / 'two.sqlite3')
    release, entered = threading.Event(), threading.Event()
    answer = ExpressionProvider.answer

    def block(self, meta, data, settings, toolbox=None):
        if toolbox.host is first.host:
            entered.set()
            assert release.wait(20)
        return answer(self, meta, data, settings, toolbox)

    monkeypatch.setattr(ExpressionProvider, 'answer', block)
    try:
        a, b = _undriven(first), _undriven(second)
        first.host.deferred_roots.add(a)
        second.host.deferred_roots.add(b)
        await asyncio.wait_for(runs.resume_deferred(ctx, first.host, set()), 5)
        drivers = ctx.extra['studio_recovery']
        assert await asyncio.to_thread(entered.wait, 5)
        await runs.resume_deferred(ctx, first.host, set())
        assert len(drivers) == 1
        await runs.resume_deferred(ctx, second.host, {b})
        assert (second.host, b) not in drivers

        async def fail(*args):
            raise RuntimeError('lost drive')

        with monkeypatch.context() as mp:
            mp.setattr(runs, 'drive', fail)
            await runs.resume_deferred(ctx, second.host, set())
            with pytest.raises(RuntimeError, match='lost drive'):
                await drivers[second.host, b]
        assert b in second.host.deferred_roots
        await runs.resume_deferred(ctx, second.host, set())
        await drivers[second.host, b]
        assert second.run(b)['status'] == 'completed' and first.run(a)['status'] == 'running'
    finally:
        release.set()
        await asyncio.gather(*ctx.extra.get('workflow_tasks', ()), return_exceptions=True)
        first.close()
        second.close()


@pytest.mark.parametrize('fault', [None, 'record_assembled', 'usage', 'estimates'])
async def test_real_mission_usage_matches_studio_run_usage(running_app, monkeypatch, fault):
    def broken(*args):
        raise ValueError('observation unavailable')

    if fault:
        monkeypatch.setattr({'record_assembled': host.access, 'usage': ExpressionProvider,
                             'estimates': host.usage}[fault], fault, broken)
    app = await running_app()
    api = app.api

    async def post(path, **body):
        r = await api.post(path, json={'requestId': service.new_id(), **body})
        assert r.status_code in (200, 201), r.text[:500]
        return r.json()

    await post(BASE + '/init')
    project = (await post(BASE + '/projects', name='Usage'))['project']
    base = f'{BASE}/projects/{project}/task-forces'
    catalog = await post(base + '/starter', generation=0)
    m = await post(base + '/missions', generation=catalog['generation'], forceId=catalog['forces'][0]['id'],
                   objective='Investigate a regression and check the result.')
    for _ in range(400):
        m = (await api.get(f"{base}/missions/{m['id']}")).json()
        if m['status'] in ('completed', 'failed', 'cancelled'):
            break
        await asyncio.sleep(0.05)
    assert m['status'] == 'completed', m.get('error')

    h = studio_routes._host(app.ctx, 'default')
    rids = {a['run'] for a in m['manager'] + [a for t in m['tasks'] for a in t['attempts']]}
    want, complete = 0, True
    for rid in rids:
        mets = runs.usage(h, service.OWNER, rid)['metrics']
        for k in ('input_tokens', 'output_tokens'):
            proj = (mets.get(k) or {}).get('projection') or {}
            complete = complete and proj.get('total') is not None
            want += proj.get('subtotal') or 0
    got = await eu.usage(app.app, project, [m['id'], m['id']])
    assert got['detail']['runs'] == len(rids) and got['detail']['attempts'] > 0
    assert not h.session.read(lambda db: db.execute('SELECT 1 FROM pending_dispatch').fetchone())
    if fault:
        assert got['tokens'] is None and 'extraction failed' in eu.budget_block(got, 1, 0)
        return
    assert got['detail']['tokensComplete'] is complete
    assert got['tokens'] == want and got['cost_usd'] is None and got['complete'] is False
    assert got['detail']['missions'][m['id']]['tokens'] == want
    assert (await eu.usage(app.app, project, [])) ['complete'] is True
    missing = await eu.usage(app.app, project, ['nope'], store='absent-store')
    assert missing['complete'] is False and 'unavailable' in missing['detail']['reasons'][0]
    call, root = host._lease_prefix() + service.new_id(), min(rids)
    h.session.write(lambda db: db.execute('INSERT INTO pending_dispatch(call_id,run_id) VALUES(?,?)', (call, root)))
    runs.recover(h)
    runs.recover(h)
    interrupted = await eu.usage(app.app, project, [m['id']])
    assert interrupted['detail']['attempts'] == got['detail']['attempts'] + 1
    assert not interrupted['detail']['inFlight'] and not interrupted['detail']['tokensComplete']
    assert 'interrupted' in eu.budget_block(interrupted, 10**9, 0)
    assert eu.budget_block(interrupted, 0, 0) == ''
    assert runs.usage(h, service.OWNER, root)['attempts'][-1]['op'] == 'interrupted:' + call
    assert runs.usage(h, service.OWNER, root)['requests']['providerRequests'] is None
    late = dict(call_id=call, run=root, op='late', attempt=1, provider='test', model='test', state='succeeded',
                error=None, t0=1, t1=2, data={}, source='test', usage=[])
    h.session.write(host._record_dispatch, late)
    h.session.write(host._record_dispatch, late)
    final = await eu.usage(app.app, project, [m['id']])
    assert final['detail']['attempts'] == interrupted['detail']['attempts']
    assert 'interrupted' not in eu.budget_block(final, 10**9, 0)
