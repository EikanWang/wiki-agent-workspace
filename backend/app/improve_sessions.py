"""Validate & Improve: the work behind the API — discussion replies, case runs and their scoring, evaluation and
improvement sessions (Discuss / Assisted / Autopilot) with their bounded iterations, the final holdout and regression
check, and the schedule.

Everything a target is or does goes through the adapters of `improve_targets` (snapshot, validate, execute, apply,
import_run). A candidate is only ever a stored body here: it is executed in isolation by the adapter and written to
the target only by an explicit apply (routes). A request's `X-Studio-Token` lives in memory for the work it starts
and is never stored; scheduled sessions act as the local owner (`token=None`).

Costs are capped per session (`Budget`): case runs, agent turns, reported tokens and wall time; every case run has its
own timeout. Holdout cases are run only in a baseline and a final check and never reach an improve or discussion
prompt (`improve_agent`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Any

from . import improve_agent as agent, improve_eval as ev, improve_store as st
from .errors import ApiError

log = logging.getLogger("waw.improve")

MAX_ITERATIONS = 5
MAX_TRAINING = 25  # training cases of one session
MAX_HOLDOUTS = 15
MAX_PARALLEL = 2  # sessions running at once on this server (others wait queued)
CASE_TIMEOUT = 600.0  # seconds of one case run
AGENT_TIMEOUT = 900.0  # seconds of one agent turn
SESSION_SECONDS = 4 * 3600.0
MAX_CASE_RUNS = 120
MAX_AGENT_TURNS = 40
MAX_TOKENS = 3_000_000
NO_PROGRESS = 2  # Autopilot stops after this many iterations without improvement
SNAP_TTL = 2.0
SCHEDULE_TICK = 60.0

_SEM: asyncio.Semaphore | None = None
_SNAPS: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_DRIVERS: dict[str, asyncio.Task] = {}
_STOPPING: set[str] = set()


def targets():
    from . import improve_targets

    return improve_targets


def _ctx(app: Any) -> Any:
    return app.state.ctx


def spawn(app: Any, coro) -> asyncio.Task:
    tasks: set = _ctx(app).extra.setdefault("improve_tasks", set())
    t = asyncio.ensure_future(coro)
    tasks.add(t)

    def done(t: asyncio.Task) -> None:
        tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning("validate & improve task failed: %r", t.exception())
    t.add_done_callback(done)
    return t


async def uncancellable(coro) -> Any:
    """Await `coro` to its end even when the caller is cancelled meanwhile (the cancellation is raised afterwards):
    for writes whose outcome must be recorded, such as an apply that an adapter thread may already be committing."""
    task = asyncio.ensure_future(coro)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done() and task.cancelled():
                raise
            cancelled = True
        except BaseException:  # noqa: BLE001 - the task's own error, re-raised by result() below
            break
    if cancelled:
        if not task.cancelled():
            task.exception()  # retrieved: the outcome is recorded by the task itself
        raise asyncio.CancelledError
    return task.result()


# ====================================================================== snapshots
def _tkey(token: str | None) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest() if token else ""


async def snapshot(app: Any, ref: dict[str, str], token: str | None, access: str, fresh: bool = False) -> dict:
    key = (ev.ref_key(ref), _tkey(token), access)
    hit = _SNAPS.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < SNAP_TTL:
        return hit[1]
    snap = await asyncio.to_thread(targets().snapshot, app, ref, token, access)
    if len(_SNAPS) > 500:
        _SNAPS.clear()
    _SNAPS[key] = (time.monotonic(), snap)
    return snap


def forget(ref: dict[str, str]) -> None:
    k = ev.ref_key(ref)
    for key in [x for x in _SNAPS if x[0] == k]:
        _SNAPS.pop(key, None)


def current_digest(snap: dict[str, Any]) -> str | None:
    return (snap.get("current") or {}).get("digest") if snap.get("exists", True) else None


def current_version(snap: dict[str, Any]) -> str | None:
    v = (snap.get("current") or {}).get("version") if snap.get("exists", True) else None
    return None if v is None else str(v)


def same_base(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    """Whether two version references name the same version: the same digest and the same version id."""
    if not a or not b or not a.get("digest") or a.get("digest") != b.get("digest"):
        return False
    va, vb = a.get("version"), b.get("version")
    return (None if va is None else str(va)) == (None if vb is None else str(vb))


def is_current(snap: dict[str, Any], base: dict[str, Any] | None) -> bool:
    return bool(snap.get("exists", True)) and same_base(snap.get("current"), base)


# ====================================================================== budget
class BudgetExhausted(Exception):
    pass


class IterationBudget(BudgetExhausted):
    """The iterations' share is used up: what is left is reserved for the final check."""


class Budget:
    """A session's caps: case runs, agent turns, reported tokens and wall time. Improvement sessions reserve what
    their final check needs (`reserve`: holdout runs, their judge turns, time and a token share), which iterations
    may not use: they end early instead and the best candidate still gets its complete final check."""

    def __init__(self, usage: dict[str, Any] | None = None, reserve: dict[str, Any] | None = None):
        u, r = usage or {}, reserve or {}
        self.runs, self.turns, self.tokens = int(u.get("caseRuns", 0)), int(u.get("agentTurns", 0)), int(u.get("tokens", 0))
        self.started = float(u.get("started") or time.time())
        self.reserve = {"runs": int(r.get("runs", 0)), "turns": int(r.get("turns", 0)),
                        "seconds": float(r.get("seconds", 0.0)), "tokens": int(r.get("tokens", 0))}

    def remaining(self, final: bool = False) -> float:
        return SESSION_SECONDS - (time.time() - self.started) - (0.0 if final else self.reserve["seconds"])

    def _fail(self, final: bool, what: str) -> BudgetExhausted:
        return BudgetExhausted(what) if final else IterationBudget(what)

    def _check(self, final: bool) -> None:
        if self.tokens >= MAX_TOKENS - (0 if final else self.reserve["tokens"]):
            raise self._fail(final, f"the session's token limit ({MAX_TOKENS}) was reached")
        if self.remaining(final) <= 0:
            raise self._fail(final, f"the session's time limit ({int(SESSION_SECONDS // 60)} min) was reached")

    def fits(self, runs: int, turns: int = 1) -> bool:
        """Whether an iteration of `runs` case runs and `turns` agent turns fits outside the reserve."""
        return (self.runs + runs + self.reserve["runs"] <= MAX_CASE_RUNS
                and self.turns + turns + self.reserve["turns"] <= MAX_AGENT_TURNS)

    def run(self, final: bool = False) -> None:
        self._check(final)
        if self.runs >= MAX_CASE_RUNS - (0 if final else self.reserve["runs"]):
            raise self._fail(final, f"the session's limit of {MAX_CASE_RUNS} case runs was reached")
        self.runs += 1

    def turn(self, final: bool = False) -> None:
        self._check(final)
        if self.turns >= MAX_AGENT_TURNS - (0 if final else self.reserve["turns"]):
            raise self._fail(final, f"the session's limit of {MAX_AGENT_TURNS} agent turns was reached")
        self.turns += 1

    def timeout(self, limit: float, final: bool = False) -> float:
        left = self.remaining(final)
        if left <= 0:
            raise self._fail(final, f"the session's time limit ({int(SESSION_SECONDS // 60)} min) was reached")
        return min(limit, left)

    def view(self) -> dict[str, Any]:
        return {"caseRuns": self.runs, "agentTurns": self.turns, "tokens": self.tokens, "started": self.started,
                "reserved": self.reserve,
                "limits": {"caseRuns": MAX_CASE_RUNS, "agentTurns": MAX_AGENT_TURNS, "tokens": MAX_TOKENS,
                           "seconds": SESSION_SECONDS, "caseSeconds": CASE_TIMEOUT}}


def reserve_for(cases: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    """What the final check of an improvement session needs (nothing for evaluations: they are one check)."""
    if mode not in ("assisted", "autopilot"):
        return {}
    hold = [c for c in cases if c["holdout"]]
    if not hold:
        return {}
    return {"runs": len(hold), "turns": sum(map(judged, hold)),
            "seconds": min(len(hold) * CASE_TIMEOUT, SESSION_SECONDS * 0.25), "tokens": int(MAX_TOKENS * 0.2)}


def judged(c: dict[str, Any]) -> bool:
    """Whether scoring the case takes an agent turn (one judge turn per run, for all its judged criteria)."""
    return any(k["kind"] == "judge" for k in c["criteria"])


def needs(train: list[dict[str, Any]], hold: list[dict[str, Any]], mode: str,
          cached: Any = ()) -> tuple[int, int]:
    """(case runs, agent turns) the smallest useful session needs, judge turns included: an evaluation is one
    check; a candidate check runs the candidate on every case and the baseline on those without a valid cached
    baseline result (`cached`: their ids); Discuss runs the baseline and asks once; an improvement runs the
    baseline, one iteration (a proposal and its training runs) and the final check."""
    n, j = len(train) + len(hold), sum(map(judged, train + hold))
    jt, jh = sum(map(judged, train)), sum(map(judged, hold))
    if mode == "evaluate":
        return n, j
    if mode == "candidate":
        missing = [c for c in train + hold if c["id"] not in cached] if cached else train + hold
        return n + len(missing), j + sum(map(judged, missing))
    if mode == "discuss":
        return n, j + 1
    return n + len(train) + len(hold), j + 1 + jt + jh


# ====================================================================== case runs
def _error_result(kind: str, message: str) -> dict[str, Any]:
    return {"execution": {"kind": kind, "runId": None, "status": None, "seconds": None, "error": message},
            "synthetic": False, "output": None, "usage": {}, "exit": None, "errors": []}


async def _execute(app, ref, token, definition, case, kind: str, timeout: float) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        res = await asyncio.wait_for(targets().execute(app, ref, token, definition, case["input"]), timeout)
    except asyncio.TimeoutError:
        return _error_result(kind, f"the run did not finish within {int(timeout)} s and was stopped")
    except ApiError as exc:
        return _error_result(kind, exc.message)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - recorded as the case's error, never as a pass
        log.warning("case %s could not be executed: %r", case.get("id"), exc)
        return _error_result(kind, f"the run could not be executed: {exc}")
    if not isinstance(res, dict):
        return _error_result(kind, "the target gave no result")
    res = dict(res)
    ex = dict(res.get("execution") or {})
    ex.setdefault("kind", kind)
    if ex.get("seconds") is None:
        ex["seconds"] = round(time.monotonic() - t0, 3)
    res["execution"] = ex
    return res


async def ask(ctx, pick, prompt: str, budget: Budget | None, final: bool = False) -> str:
    """One agent turn, counted and bounded by the session's remaining time."""
    if budget is None:
        return await agent.ask(ctx, pick, prompt)
    budget.turn(final)
    try:
        return await asyncio.wait_for(agent.ask(ctx, pick, prompt), budget.timeout(AGENT_TIMEOUT, final))
    except asyncio.TimeoutError:
        if budget.remaining(final) <= 0:
            raise budget._fail(final, "the session's time limit was reached during an agent turn") from None
        raise RuntimeError(f"the agent did not answer within {int(AGENT_TIMEOUT)} s") from None


async def _judge(app, pick, case, crits, res, budget: Budget | None, final: bool
                 ) -> tuple[dict[str, dict[str, Any]], bool]:
    """(verdicts, whether an agent turn was asked)."""
    ctx = _ctx(app)
    if not agent.availability(ctx)["available"]:
        return {}, False
    try:
        text = await ask(ctx, pick, agent.judge_prompt(case, crits, res, pick), budget, final)
    except (asyncio.CancelledError, BudgetExhausted):
        raise
    except Exception as exc:  # noqa: BLE001 - the criteria stay unknown
        log.info("judge turn failed: %r", exc)
        return {}, True
    return agent.read_judge(text, crits), True


def judge_key(pick: Any) -> tuple[str, ...] | None:
    """What makes two judge turns comparable: the same agent CLI, model, reasoning level and instructions."""
    p = agent.frozen(pick)
    return None if p is None else tuple(p[k] for k in agent.FIELDS)


def reusable(have: dict[str, dict[str, Any]], by: dict[str, dict[str, Any]], pick: Any) -> dict[str, dict[str, Any]]:
    """The cached baseline results a session may reuse: a case with judged criteria only when its result was judged
    by the session's own agent (another judge's verdicts are not comparable with the candidate's) and every judged
    criterion got its verdict (pass or fail): a judge turn that failed, or left a criterion unknown, is judged again."""
    key = judge_key(pick)

    def complete(case: dict[str, Any], r: dict[str, Any]) -> bool:
        got = {v.get("id"): v for v in r.get("criteria") or [] if isinstance(v, dict)}
        return all((got.get(c["id"]) or {}).get("basis") == "agent"
                   and (got.get(c["id"]) or {}).get("verdict") in ("pass", "fail")
                   for c in case["criteria"] if c["kind"] == "judge")

    return {i: r for i, r in have.items()
            if i in by and (not judged(by[i]) or (key is not None and judge_key(r.get("agent")) == key
                                                  and complete(by[i], r)))}


async def run_case(app, target: dict[str, Any], token, case: dict[str, Any], definition: Any, *, subject: str,
                   digest: str, version: str | None, exec_kind: str, session_id: str | None = None,
                   candidate_id: str | None = None, budget: Budget | None = None, final: bool = False,
                   unavailable: str | None = None, pick: dict[str, str] | None = None) -> dict[str, Any]:
    """Execute one case (or record why it could not be) and score it; the stored CaseResult."""
    ctx = _ctx(app)
    timeout = CASE_TIMEOUT
    if budget is not None:
        budget.run(final)
        timeout = budget.timeout(CASE_TIMEOUT, final)
    if unavailable:
        res = _error_result(exec_kind, unavailable)
    else:
        res = await _execute(app, target["ref"], token, definition, case, exec_kind, timeout)
    if budget is not None:
        tok = ev._num((res.get("usage") or {}).get("tokens"))
        budget.tokens += int(min(max(tok, 0), MAX_TOKENS * 10)) if tok is not None else 0
    executed = (res.get("execution") or {}).get("status") is not None
    verdicts = []
    judged: dict[str, dict[str, Any]] = {}
    jc = [c for c in case["criteria"] if c["kind"] == "judge"]
    if jc and executed:
        pick = pick or agent.choice(ctx, target.get("agent") or {})
        judged, asked = await _judge(app, pick, case, jc, res, budget, final)
        if asked:
            res["agent"] = pick  # (who judged it: a cached baseline is reused only with the same judge)
    for c in case["criteria"]:
        if not executed:
            verdicts.append({"id": c["id"], "verdict": "unknown", "basis": "agent" if c["kind"] == "judge"
                             else "deterministic", "detail": "not run"})
        elif c["kind"] == "judge":
            verdicts.append(judged.get(c["id"]) or {"id": c["id"], "verdict": "unknown", "basis": "agent",
                                                    "detail": "no agent could judge this criterion"})
        else:
            verdicts.append(ev.score_criterion(c, res))
    res["criteria"], res["verdict"] = verdicts, ev.combine(executed, verdicts)
    return await asyncio.to_thread(st.add_result, ctx, target["id"], case, session_id, subject, candidate_id, digest,
                                   version, res)


# ====================================================================== discussion replies
async def reply(app, target: dict[str, Any], msg_id: str, mode: str, text: str, snap: dict[str, Any],
                pick: dict[str, str]) -> None:
    """Answer a discussion message with `pick`, the agent frozen on it when it was sent (or retried)."""
    ctx = _ctx(app)
    tid = target["id"]
    try:
        digest = current_digest(snap)
        cs = await asyncio.to_thread(st.cases, ctx, tid, digest, current_version(snap))
        results = {c["id"]: c["last"] for c in cs if c.get("last")}
        msgs = [m for m in await asyncio.to_thread(st.recent_messages, ctx, tid) if m["id"] != msg_id]
        if msgs and msgs[-1]["role"] == "user" and msgs[-1]["text"] == text:
            msgs = msgs[:-1]
        sess = [_prompt_session(s) for s in await asyncio.to_thread(st.sessions, ctx, tid, 5)]
        prompt = agent.discussion_prompt(target, snap, cs, results, sess, msgs, text, mode, pick)
        answer = await asyncio.wait_for(agent.ask(ctx, pick, prompt), AGENT_TIMEOUT)
        got = agent.read_discussion(target["ref"]["kind"], answer, {c["id"] for c in agent.training(cs)})
        await asyncio.to_thread(st.update_message, ctx, msg_id, status="done", text=got["text"], error=None,
                                data={"gaps": got["gaps"], "suggestedCases": got["suggestedCases"], "agent": pick})
    except asyncio.CancelledError:
        await asyncio.to_thread(st.update_message, ctx, msg_id, status="failed", error="stopped")
        raise
    except asyncio.TimeoutError:
        await asyncio.to_thread(st.update_message, ctx, msg_id, status="failed",
                                error=f"the agent did not answer within {int(AGENT_TIMEOUT)} s")
    except Exception as exc:  # noqa: BLE001 - the reply fails visibly and can be retried
        await asyncio.to_thread(st.update_message, ctx, msg_id, status="failed", error=str(exc)[:2000] or "failed")
    finally:
        st.publish(ctx, tid, "message")


def _prompt_session(s: dict[str, Any]) -> dict[str, Any]:
    """A session as prompts may quote it: its training tally only."""
    d = s.get("data") or {}
    return {"mode": s["mode"], "status": s["status"], "iteration": s["iteration"], "training": d.get("training") or {}}


# ====================================================================== sessions
def _tally(results: list[dict[str, Any]]) -> dict[str, int]:
    return ev.score([r for r in results if not r["holdout"]])["training"]


async def _note(ctx, tid, sid, text: str) -> None:
    await asyncio.to_thread(st.add_message, ctx, tid, "system", "session", "done", text, session_id=sid)
    st.publish(ctx, tid, "message")


def case_marks(cases: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """What a session fixes about its cases when it is created (a later edit, removal, disabling or move to or from
    the holdouts makes the session stale)."""
    return {c["id"]: {"generation": c["generation"], "holdout": c["holdout"]} for c in cases}


def cases_changed(marks: dict[str, dict[str, Any]], current: list[dict[str, Any]]) -> list[str]:
    by = {c["id"]: c for c in current}
    out = []
    for i, m in marks.items():
        c = by.get(i)
        if c is None or not c["enabled"] or c["generation"] != m["generation"] or c["holdout"] != m["holdout"]:
            out.append(i)
    return out


async def start_session(app, target: dict[str, Any], token, sid: str) -> None:
    """Drive a session (queued) in the background. One driver per session: a new one waits for the previous one
    (a paused driver may still be finishing) and only proceeds if it can claim the session from `queued`."""
    ctx = _ctx(app)
    prev = _DRIVERS.get(sid)
    t = spawn(app, drive(app, target["id"], sid, token, prev if prev is not None and not prev.done() else None))
    _DRIVERS[sid] = t

    def done(task: asyncio.Task) -> None:
        if _DRIVERS.get(sid) is not task:
            return  # a newer driver owns the session now
        _DRIVERS.pop(sid, None)
        stopped = sid in _STOPPING
        _STOPPING.discard(sid)
        try:  # a driver cancelled before it began (or that died) must not leave the session active
            if _finish(ctx, sid, "stopped" if stopped else "failed",
                       {"verdict": "error", "summary": "Stopped by you." if stopped else "The session ended unexpectedly."},
                       None if stopped else "the session's driver ended unexpectedly", expect=("queued", "running")):
                st.publish(ctx, target["id"], "session")
        except Exception as exc:  # noqa: BLE001
            log.warning("could not settle session %s: %r", sid, exc)
    t.add_done_callback(done)


def request_stop(app, sid: str) -> bool:
    t = _DRIVERS.get(sid)
    if t is None or t.done():
        return False
    _STOPPING.add(sid)
    t.cancel()
    return True


def _sem() -> asyncio.Semaphore:
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(MAX_PARALLEL)
    return _SEM


async def drive(app, tid: str, sid: str, token, after: asyncio.Task | None = None) -> None:
    ctx = _ctx(app)
    run: _Run | None = None
    try:
        if after is not None:
            await asyncio.wait({after})
        async with _sem():
            d = await asyncio.to_thread(st.update_session, ctx, sid, status="running", expect=("queued",))
            if d is None:
                return  # stopped meanwhile, or another driver has it
            st.publish(ctx, tid, "session")
            target = await asyncio.to_thread(st.get_target, ctx, tid)
            run = _Run(app, target, sid, token, d)
            await _steps(run)
    except asyncio.CancelledError:
        stopped = sid in _STOPPING
        await _close(run, ctx, sid, "stopped" if stopped else "failed",
                     "Stopped by you." if stopped else "Interrupted (the server stopped).",
                     None if stopped else "interrupted")
        if not stopped:
            raise
    except StaleTarget as exc:
        await _close(run, ctx, sid, "stale", str(exc), None, iteration="stale")
    except BudgetExhausted as exc:
        await _close(run, ctx, sid, "stopped", f"Stopped: {exc}.", str(exc))
    except Exception as exc:  # noqa: BLE001 - the session fails visibly
        log.warning("session %s failed: %r", sid, exc)
        msg = exc.message if isinstance(exc, ApiError) else str(exc) or type(exc).__name__
        await _close(run, ctx, sid, "failed", msg[:500], msg[:2000])


async def _close(run, ctx, sid: str, status: str, summary: str, error: str | None, iteration: str | None = None):
    """End a session that did not finish normally: its partial results are kept (an iteration that was running is
    marked so), and it leaves the active states unless something else already settled it."""
    if run is not None:
        for it in run.data.get("iterations") or []:
            if it.get("status") == "running":
                it["status"] = iteration or status
                it["note"] = (it.get("note") + "; " if it.get("note") else "") + summary[:300]
        try:
            await run.save(expect=("queued", "running"))
        except Exception as exc:  # noqa: BLE001
            log.warning("could not save session %s: %r", sid, exc)
    if await asyncio.to_thread(_finish, ctx, sid, status, {"verdict": "error", "summary": summary}, error,
                               ("queued", "running")):
        st.publish(ctx, run.target["id"] if run else st.get_session(ctx, sid)["targetId"], "session")


def _finish(ctx, sid: str, status: str, outcome: dict[str, Any], error: str | None = None,
            expect: tuple[str, ...] = ("running",)) -> bool:
    """Move a session to a final status, only from `expect` (one write): False when it was already settled."""
    d = st.update_session(ctx, sid, status=status, phase=None, error=error, finished=st.now(),
                          data={"outcome": outcome}, expect=expect)
    if d is None:
        return False
    st.add_history(ctx, d["targetId"], "session", sessionId=sid,
                   summary=f"{d['mode'].capitalize()} ({d['trigger']}): {outcome.get('summary', status)}",
                   version=(d["data"].get("base") or {}).get("version"))
    return True


class StaleTarget(Exception):
    pass


class _Run:
    """One session's state while it is driven (persisted in its data after every step)."""

    def __init__(self, app, target, sid, token, d):
        self.app, self.ctx, self.target, self.sid, self.token = app, _ctx(app), target, sid, token
        self.mode, self.max = d["mode"], d["maxIterations"]
        self.data = d["data"]
        self.budget = Budget(self.data.get("usage"), self.data.get("reserve"))
        # the agent frozen when the session was created (a session made before: the target's settings now, kept)
        self.pick = agent.frozen(self.data.get("agent")) or agent.choice(self.ctx, target.get("agent") or {})
        self.data["agent"] = self.pick

    async def save(self, expect: tuple[str, ...] | None = ("running",), **f) -> None:
        self.data["usage"] = self.budget.view()
        await asyncio.to_thread(st.update_session, self.ctx, self.sid, data=self.data, expect=expect, **f)
        st.publish(self.ctx, self.target["id"], "session")

    async def snap(self) -> dict[str, Any]:
        """The target now; StaleTarget when it moved away from the session's base."""
        s = await snapshot(self.app, self.target["ref"], self.token, "run", fresh=True)
        if not is_current(s, self.data["base"]):
            raise StaleTarget("The target changed during the session; its results are kept but no longer describe "
                              "the current version.")
        return s

    async def cases(self) -> dict[str, dict[str, Any]]:
        """The session's cases now; StaleTarget when any was edited, removed, disabled or moved since it began."""
        cs = await asyncio.to_thread(st.cases, self.ctx, self.target["id"])
        changed = cases_changed(self.data.get("cases") or {}, cs)
        if changed:
            raise StaleTarget(f"{len(changed)} of the session's cases changed during the session (edited, removed, "
                              "disabled or moved to or from the holdouts); its results are kept but are not "
                              "comparable.")
        return {c["id"]: c for c in cs}

    async def verify(self) -> dict[str, Any]:
        """After runs, before anything is scored or published: the target and the cases are still the session's."""
        s = await self.snap()
        await self.cases()
        return s

    async def runs(self, cases: list[dict], definition, subject, candidate_id=None, snap=None, final=False,
                   sink: list | None = None) -> list[dict]:
        ex = (snap or {}).get("execution") or {}
        out = []
        for c in cases:
            r = await run_case(self.app, self.target, self.token, c, definition, subject=subject,
                               digest=self.data["base"]["digest"] if subject == "baseline" else
                               ev.digest(definition), version=self.data["base"].get("version"),
                               exec_kind=ex.get("kind") or "none", session_id=self.sid, candidate_id=candidate_id,
                               budget=self.budget, final=final,
                               unavailable=None if ex.get("available", True) else (ex.get("reason")
                                                                                   or "execution is not available"),
                               pick=self.pick)
            out.append(r)
            if sink is not None:
                sink.append(r["id"])
            p = self.data.setdefault("progress", {"done": 0, "total": 0})
            p["done"] = p.get("done", 0) + 1
            p["total"] = max(p.get("total", 0), p["done"])
            await self.save()
        return out

    async def finish(self, status: str, outcome: dict[str, Any]) -> None:
        self.data["stage"] = "done"
        await self.save()
        await asyncio.to_thread(_finish, self.ctx, self.sid, status, outcome)


async def _steps(run: _Run) -> None:
    while True:
        stage = run.data.get("stage", "baseline")
        if stage == "baseline":
            await _baseline(run)
        elif stage == "candidate":
            return await _candidate_eval(run)
        elif stage == "iterate":
            if await _iterate(run) == "pause":
                return
        elif stage == "final":
            return await _final(run)
        else:
            return


async def _results(run: _Run, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Case id → result, for result ids of this session or reused from an earlier one (of this target)."""
    by = await asyncio.to_thread(st.results_by_ids, run.ctx, run.target["id"], list(ids))
    return {by[i]["caseId"]: by[i] for i in ids if i in by}


async def _baseline(run: _Run) -> None:
    snap = await run.snap()
    await run.save(phase="baseline")
    by = await run.cases()
    ids = [i for i in run.data["caseIds"] + run.data["holdoutIds"] if i in by]
    if run.data.get("skipBaseline"):
        got = await asyncio.to_thread(st.baseline_results, run.ctx, run.target["id"], run.data["base"]["digest"],
                                      {i: by[i]["generation"] for i in ids}, _version(run))
        res = list(got.values())
    else:
        sink = run.data["baseline"] = []
        res = await run.runs([by[i] for i in ids], snap.get("definition"), "baseline", snap=snap, sink=sink)
    await run.verify()
    run.data["baseline"] = [r["id"] for r in res]
    run.data["baselineVerdicts"] = {r["caseId"]: r["verdict"] for r in res}
    run.data["training"] = _tally(res)
    if run.mode == "evaluate":
        sc = ev.score(res)
        t, h = sc["training"], sc["holdout"]
        summary = f"{t['pass']} of {t['total']} cases pass" + (f", holdouts {h['pass']}/{h['total']}" if h["total"] else "")
        await run.finish("completed", {"verdict": "evaluated", "summary": summary})
        await _note(run.ctx, run.target["id"], run.sid,
                    f"Evaluation: {t['pass']} of {t['total']} training cases pass on {run.data['base'].get('label')}.")
        return
    run.data["stage"] = "iterate"
    run.data["ref"] = {"candidateId": None, "results": [r["id"] for r in res if not r["holdout"]]}
    await run.save()


async def _propose(run: _Run, snap, definition, cases, results, n: int) -> tuple[dict | None, list, dict]:
    """Ask for a revision and validate it (repairing it at most REPAIRS times): (candidate fields | None,
    diagnostics, the agent's analysis)."""
    ctx = run.ctx
    sess = [_prompt_session(s) for s in await asyncio.to_thread(st.sessions, ctx, run.target["id"], 6)
            if s["id"] != run.sid]
    guidance = run.data.pop("guidance", "") or ""
    prompt = agent.improve_prompt(run.target, snap, definition, cases, results, sess, n, guidance,
                                  run.data.get("goal", ""), run.data.get("tried") or [], run.pick)
    pick = run.pick
    ids = {c["id"] for c in agent.training(cases)}
    problems: list[str] = []
    got: dict[str, Any] = {}
    diags: list[dict[str, Any]] = []
    for attempt in range(agent.REPAIRS + 1):
        text = await ask(ctx, pick, prompt if attempt == 0 else agent.repair_prompt(prompt, problems), run.budget)
        try:
            got = agent.read_improve(text, definition, ids)
        except ValueError as exc:
            problems = [str(exc)]
            got = {"text": (text or "").strip()[:4000], "gaps": []}
            continue
        if ev.digest(got["definition"]) == ev.digest(definition):
            problems = ["the revised definition is identical to the current one: change something that fixes the "
                        "failing cases"]
            continue
        diags = await asyncio.to_thread(targets().validate, run.app, run.target["ref"], run.token, got["definition"])
        diags = [x for x in diags or [] if isinstance(x, dict)][:100]
        errs = [x for x in diags if x.get("severity") == "error"]
        if not errs:
            return got, diags, got
        problems = [f"{x.get('location') or ''}: {x.get('message')}".strip(": ") for x in errs]
    return (None, diags, got | {"problems": problems})


async def _to_final(run: _Run, why: str) -> str:
    run.data["stage"] = "final"
    run.data["endedEarly"] = why
    await run.save()
    return "final"


async def _iterate(run: _Run) -> str:
    ctx, tid = run.ctx, run.target["id"]
    snap = await run.snap()
    n = int((await asyncio.to_thread(st.get_session, ctx, run.sid))["iteration"]) + 1
    by = await run.cases()
    training = [by[i] for i in run.data["caseIds"] if i in by]
    ref = run.data["ref"]
    ref_res = await _results(run, ref["results"])
    if ref["candidateId"]:
        definition = (await asyncio.to_thread(st.get_candidate, ctx, ref["candidateId"]))["definition"]
    else:
        definition = snap.get("definition")
    if all((ref_res.get(c["id"]) or {}).get("verdict") == "pass" for c in training):
        if ref["candidateId"] is None:
            await run.finish("completed", {"verdict": "no-improvement",
                                           "summary": "Every training case already passes: nothing to fix."})
            return "done"
        return await _to_final(run, "")
    if run.mode != "discuss" and not run.budget.fits(len(training), 1 + sum(map(judged, training))):
        return await _to_final(run, "the session's budget outside the final check's reserve is used up")
    await asyncio.to_thread(st.update_session, ctx, run.sid, iteration=n, phase="analysing")
    msg = await asyncio.to_thread(st.add_message, ctx, tid, "agent", "session", "pending", session_id=run.sid,
                                  data={"agent": run.pick})
    st.publish(ctx, tid, "message")
    it = {"n": n, "status": "running", "messageId": msg["id"], "gaps": [], "candidateId": None, "results": None,
          "note": ""}
    run.data.setdefault("iterations", []).append(it)
    await run.save()
    try:
        got, diags, analysis = await _propose(run, snap, definition, training, ref_res, n)
    except IterationBudget as exc:
        await asyncio.to_thread(st.update_message, ctx, msg["id"], status="failed", error=str(exc))
        it["status"], it["note"] = "stopped", str(exc)
        return await _to_final(run, str(exc))
    except agent.Unavailable as exc:
        await asyncio.to_thread(st.update_message, ctx, msg["id"], status="failed", error=str(exc))
        raise ApiError(409, "agent_unavailable", str(exc)) from None
    except BaseException as exc:
        await asyncio.to_thread(st.update_message, ctx, msg["id"], status="failed", error=str(exc)[:500] or "stopped")
        raise
    it["gaps"] = analysis.get("gaps") or []
    await asyncio.to_thread(st.update_message, ctx, msg["id"], status="done",
                            text=analysis.get("text") or "(no analysis)", data={"gaps": it["gaps"]})
    st.publish(ctx, tid, "message")
    tried = run.data.setdefault("tried", [])
    base = run.data["base"]
    if got is None:
        it["status"], it["note"] = "invalid", "; ".join(analysis.get("problems") or [])[:1000]
        if isinstance(analysis.get("definition"), dict):
            c = await asyncio.to_thread(st.add_candidate, ctx, tid, run.sid, n, "invalid", base, analysis["definition"],
                                        {"summary": analysis.get("summary", ""), "gaps": it["gaps"],
                                         "rationale": analysis.get("rationale", ""), "diagnostics": diags,
                                         "diff": ev.diff(definition, analysis["definition"])})
            it["candidateId"] = c["id"]
        tried.append(f"invalid proposal ({it['note'][:200]})")
        run.data["noProgress"] = run.data.get("noProgress", 0) + 1
        return await _next(run, n, training)
    base_def = snap.get("definition")
    c = await asyncio.to_thread(st.add_candidate, ctx, tid, run.sid, n, "proposed", base, got["definition"],
                                {"summary": got["summary"], "rationale": got["rationale"], "gaps": it["gaps"],
                                 "diagnostics": diags, "diff": ev.diff(base_def, got["definition"])})
    it["candidateId"] = c["id"]
    st.publish(ctx, tid, "candidate")
    if run.mode == "discuss":
        it["status"], it["note"] = "done", "proposed; not executed (Discuss mode)"
        await run.finish("completed", {"verdict": "proposed", "summary": "A change was proposed; it has not been "
                                       "executed. Evaluate it to check it on the cases."})
        return "done"
    await asyncio.to_thread(st.update_session, ctx, run.sid, phase="executing")
    p = run.data.setdefault("progress", {"done": 0, "total": 0})
    p["total"] = p.get("done", 0) + len(training)
    it["results"] = []
    try:
        res = await run.runs(training, got["definition"], "candidate", c["id"], snap=snap, sink=it["results"])
    except IterationBudget as exc:
        it["status"], it["note"] = "stopped", f"not all training cases were run: {exc}"
        return await _to_final(run, str(exc))
    await run.verify()
    cand = {r["caseId"]: r["verdict"] for r in res}
    reg, fixed = ev.compare({k: v for k, v in run.data["baselineVerdicts"].items() if k in cand}, cand)
    t = _tally(res)
    ref_pass = sum(1 for r in ref_res.values() if r["verdict"] == "pass")
    # the best moves only on a measurable fix against the current best (fail → pass), with nothing that passed
    # before (on the baseline or the best) breaking: an error or unknown that now passes proves nothing, and a
    # higher raw pass count can hide a trade of one case for another
    ref_v = {k: v["verdict"] for k, v in ref_res.items()}
    reg_ref, fixed_ref = ev.compare({k: ref_v.get(k) for k in cand}, cand)
    improved = bool(fixed_ref) and not reg and not reg_ref
    await asyncio.to_thread(st.update_candidate, ctx, c["id"], "evaluated", score=ev.score(res), regressions=reg,
                            fixed=fixed)
    it["status"] = "done"
    it["note"] = (f"training {t['pass']}/{t['total']} pass (reference {ref_pass})"
                  + (f"; regressions: {', '.join(reg)}" if reg else "")
                  + (f"; breaks {', '.join(reg_ref)} of the best so far" if reg_ref and not reg else "") + ("; kept as the best" if improved else ""))
    tried.append(f"{got['summary'] or 'a change'} → {t['pass']}/{t['total']} training cases pass"
                 + (f", broke {len(reg)} that passed before" if reg else ""))
    if improved:
        run.data["ref"] = {"candidateId": c["id"], "results": it["results"]}
        run.data["noProgress"] = 0
        run.data["training"] = t
        await asyncio.to_thread(st.update_session, ctx, run.sid, best=c["id"])
    else:
        run.data["noProgress"] = run.data.get("noProgress", 0) + 1
    await _note(ctx, tid, run.sid, f"Iteration {n}: {it['note']}.")
    return await _next(run, n, training)


async def _next(run: _Run, n: int, training: list[dict]) -> str:
    ref_res = await _results(run, run.data["ref"]["results"])
    done = all((ref_res.get(c["id"]) or {}).get("verdict") == "pass" for c in training)
    if done or n >= run.max or (run.mode == "autopilot" and run.data.get("noProgress", 0) >= NO_PROGRESS):
        return await _to_final(run, "")
    if run.mode == "assisted":
        await run.save(status="awaiting_user", phase=None)
        return "pause"
    await run.save()
    return "again"


def _checked(run: _Run, results: list[dict[str, Any]]) -> dict[str, Any]:
    """What a final check covered, for the apply-time verification: the base, the cases (generation, partition)
    and whether every case of the session has a result."""
    have = {r["caseId"] for r in results}
    marks = run.data.get("cases") or {}
    return {"base": run.data["base"]["digest"], "version": _version(run), "cases": marks,
            "complete": bool(marks) and set(marks) <= have}


def _version(run: _Run) -> str | None:
    v = run.data["base"].get("version")
    return None if v is None else str(v)


async def _final(run: _Run) -> None:
    ctx, tid = run.ctx, run.target["id"]
    best = run.data["ref"]["candidateId"]
    its = run.data.get("iterations") or []
    if best is None:
        verdict = "invalid" if its and all(i["status"] == "invalid" for i in its) else "no-improvement"
        await run.finish("completed", {
            "verdict": verdict, "summary": "No candidate improved on the baseline." if verdict == "no-improvement"
            else "The agent gave no valid candidate."})
        await _note(ctx, tid, run.sid, "Session ended: no candidate improved on the baseline.")
        return
    snap = await run.snap()
    await run.save(phase="final")
    by = await run.cases()
    holdouts = [by[i] for i in run.data["holdoutIds"] if i in by]
    cand = await asyncio.to_thread(st.get_candidate, ctx, best)
    p = run.data.setdefault("progress", {"done": 0, "total": 0})
    p["total"] = p.get("done", 0) + len(holdouts)
    sink = run.data["final"] = list(run.data["ref"]["results"])
    hres = await run.runs(holdouts, cand["definition"], "candidate", best, snap=snap, final=True, sink=sink)
    await run.verify()
    tres = list((await _results(run, run.data["ref"]["results"])).values())
    allres = tres + hres
    final = ev.score(allres)
    base_v = run.data["baselineVerdicts"]
    cand_v = {r["caseId"]: r["verdict"] for r in allres}
    reg, fixed = ev.compare(base_v, cand_v)
    unsure = ev.incomparable(base_v, cand_v, list(run.data.get("cases") or cand_v))
    state = ev.verdict_state(reg, fixed, unsure)
    await asyncio.to_thread(st.update_candidate, ctx, best, state, final=final, regressions=reg, fixed=fixed,
                            unsure=unsure, checked=_checked(run, allres))
    t, h = final["training"], final["holdout"]
    b = ev.score(list((await _results(run, run.data["baseline"])).values()))
    summary = (f"training {b['training']['pass']}→{t['pass']} of {t['total']}"
               + (f", holdouts {b['holdout']['pass']}→{h['pass']} of {h['total']}" if h["total"] else "")
               + (f", {len(reg)} regression(s)" if reg else ", no regressions")
               + (f", {len(unsure)} case(s) not comparable" if unsure else ""))
    run.data["final"] = [r["id"] for r in allres]
    await run.finish("completed", {"verdict": "regressed" if reg else "improved" if state == "recommended"
                                   else "no-improvement", "summary": summary.capitalize()})
    st.publish(ctx, tid, "candidate")
    await _note(ctx, tid, run.sid, "Session ended: see the session for the final check of the best candidate.")


async def _candidate_eval(run: _Run) -> None:
    """Evaluate one stored candidate: the baseline where it has no result on this version yet, then the candidate,
    on the training cases and the holdouts, with the regression check."""
    ctx, tid = run.ctx, run.target["id"]
    snap = await run.snap()
    await run.save(phase="baseline")
    by = await run.cases()
    ids = [i for i in run.data["caseIds"] + run.data["holdoutIds"] if i in by]
    have = reusable(await asyncio.to_thread(st.baseline_results, ctx, tid, run.data["base"]["digest"],
                                            {i: by[i]["generation"] for i in ids}, _version(run)), by, run.pick)
    need = [by[i] for i in ids if i not in have]
    p = run.data.setdefault("progress", {"done": 0, "total": 0})
    p["total"] = len(need) + len(ids)
    sink = run.data["baseline"] = [have[i]["id"] for i in ids if i in have]
    fresh = await run.runs(need, snap.get("definition"), "baseline", snap=snap, final=True, sink=sink)
    base = {**have, **{r["caseId"]: r for r in fresh}}
    run.data["baseline"] = [base[i]["id"] for i in ids if i in base]
    run.data["baselineVerdicts"] = {k: v["verdict"] for k, v in base.items()}
    await run.save(phase="executing")
    cid = run.data["candidateId"]
    cand = await asyncio.to_thread(st.get_candidate, ctx, cid)
    sink = run.data["final"] = []
    res = await run.runs([by[i] for i in ids], cand["definition"], "candidate", cid, snap=snap, final=True, sink=sink)
    await run.verify()
    sc = ev.score(res)
    cand_v = {r["caseId"]: r["verdict"] for r in res}
    reg, fixed = ev.compare(run.data["baselineVerdicts"], cand_v)
    unsure = ev.incomparable(run.data["baselineVerdicts"], cand_v, ids)
    state = ev.verdict_state(reg, fixed, unsure)
    await asyncio.to_thread(st.update_candidate, ctx, cid, state, score=ev.score([r for r in res if not r["holdout"]]),
                            final=sc, regressions=reg, fixed=fixed, unsure=unsure, checked=_checked(run, res))
    run.data["final"] = [r["id"] for r in res]
    run.data["training"] = sc["training"]
    t, h = sc["training"], sc["holdout"]
    summary = (f"Candidate: {t['pass']} of {t['total']} training"
               + (f", holdouts {h['pass']}/{h['total']}" if h["total"] else "")
               + (f", {len(reg)} regression(s)" if reg else ", no regressions") + f", {len(fixed)} fixed"
               + (f", {len(unsure)} not comparable" if unsure else ""))
    await run.finish("completed", {"verdict": "regressed" if reg else "improved" if state == "recommended"
                                   else "evaluated", "summary": summary})
    st.publish(ctx, tid, "candidate")


# ====================================================================== schedule
def _last_ok(ctx, sid: str | None) -> bool:
    """Whether the last scheduled session completed with every case run and judged (a failed, stopped or stale one,
    or one with execution errors or judged criteria left without a verdict, is tried again)."""
    if not sid:
        return False
    try:
        d = st.get_session(ctx, sid)
    except ApiError:
        return False
    if d["status"] != "completed" or (d["data"].get("outcome") or {}).get("verdict") == "error":
        return False
    return st.session_errors(ctx, sid) == 0 and st.session_unjudged(ctx, sid) == 0


async def schedule_tick(app) -> list[str]:
    """Start the scheduled sessions that are due (as the local owner); returns the started session ids."""
    from .improve import create_session

    ctx = _ctx(app)
    started = []
    for t in await asyncio.to_thread(st.scheduled_targets, ctx):
        seen = t.get("schedule")
        if not seen or not seen.get("enabled") or (seen.get("nextAt") or 0) > time.time():
            continue
        sch = dict(seen, lastAt=time.time(), nextAt=time.time() + seen["everyHours"] * 3600)
        # claimed (compare-and-set): a schedule edited or removed since it was read is left as the user made it
        if await asyncio.to_thread(st.swap_schedule, ctx, t["id"], seen, sch) != "set":
            continue
        claimed = dict(sch)
        skip = None
        try:
            snap = await snapshot(app, t["ref"], None, "run", fresh=True)
            cs = await asyncio.to_thread(st.cases, ctx, t["id"])
            # (the agent settings now: a scheduled run uses them, and judged verdicts depend on them)
            key = {"digest": current_digest(snap), "version": current_version(snap), "cases": st.cases_digest(cs),
                   "mode": sch["mode"], "agent": agent.choice(ctx, t.get("agent") or {}, project=sch.get("project"))}
            if not snap.get("exists", True):
                skip = "the target no longer exists"
            elif await asyncio.to_thread(st.active_session, ctx, t["id"]) is not None:
                skip = "a session of this target is still active"
            elif sch.get("lastKey") == key and await asyncio.to_thread(_last_ok, ctx, sch.get("lastSessionId")):
                skip = "nothing changed since the last scheduled run"
            else:
                body = {"mode": sch["mode"], "maxIterations": sch.get("maxIterations", 3)}
                if sch["mode"] == "evaluate":
                    body = {"includeHoldouts": True}
                s = await create_session(app, t, None, body, trigger="schedule", snap=snap,
                                         evaluate=sch["mode"] == "evaluate", project=sch.get("project"))
                # (the agent the session froze, not the one resolved above: settings saved meanwhile are its)
                sch |= {"lastSessionId": s["id"], "lastKey": key | {"agent": s.get("agent")}, "lastSkip": None}
                started.append(s["id"])
        except ApiError as exc:
            skip = exc.message
        except Exception as exc:  # noqa: BLE001 - recorded, tried again at the next time
            skip = f"failed: {exc}"
        if skip:
            sch["lastSkip"] = skip
            await asyncio.to_thread(st.add_history, ctx, t["id"], "schedule", summary=f"Scheduled run skipped: {skip}")
        await asyncio.to_thread(st.swap_schedule, ctx, t["id"], claimed, sch,
                                ("lastAt", "lastSessionId", "lastKey", "lastSkip"))
        st.publish(ctx, t["id"], "target")
    return started


async def _scheduler(app) -> None:
    while True:
        await asyncio.sleep(SCHEDULE_TICK)
        try:
            await schedule_tick(app)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the next tick tries again
            log.warning("validate & improve schedule tick failed: %r", exc)


async def start(app) -> None:
    global _SEM
    _SEM = asyncio.Semaphore(MAX_PARALLEL)
    ctx = _ctx(app)
    n = await asyncio.to_thread(st.interrupt_sessions, ctx)
    if n:
        log.info("validate & improve: %d interrupted sessions marked failed", n)
    ctx.extra["improve_scheduler"] = asyncio.ensure_future(_scheduler(app))


async def stop(app) -> None:
    ctx = _ctx(app)
    t = ctx.extra.pop("improve_scheduler", None)
    tasks = list(ctx.extra.get("improve_tasks") or ())
    for x in ([t] if t else []) + tasks:
        x.cancel()
    await asyncio.gather(*([t] if t else []), *tasks, return_exceptions=True)
    _SNAPS.clear()
