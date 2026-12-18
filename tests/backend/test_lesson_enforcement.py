"""Review learning enforcement: lessons classified as lint / test / ci get a draft on request (read only, never run or
published), then a verified warning, then blocking — and a blocking lesson leaves the review prompt."""

from __future__ import annotations

import subprocess

from backend.app import review_learning as rl

from test_github_hub import as_github

L = "/api/v1/review-learning/lessons"


async def _start(running_app):
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    return h


async def _lesson(api, **kw):
    r = await api.post(L, json={"scope": "acme/widgets", "text": "Never leave print() calls in library code.", **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def _step(api, lesson, action, **kw):
    return await api.post(f"{L}/{lesson['id']}/enforcement", json={"action": action, "revision": lesson["revision"], **kw})


def _checkout(tmp_path):
    co = tmp_path / "widgets"
    (co / ".github" / "workflows").mkdir(parents=True)
    (co / "tests").mkdir()
    (co / ".pre-commit-config.yaml").write_text("repos:\n  - repo: https://github.com/pycqa/flake8\n")
    (co / ".github" / "workflows" / "lint.yml").write_text("on: pull_request\njobs: {lint: {runs-on: ubuntu-latest}}\n")
    (tmp_path / "secret.txt").write_text("outside the checkout")
    (co / "pyproject.toml").symlink_to(tmp_path / "secret.txt")  # a link out of the checkout is not read
    subprocess.run(["git", "init", "-q", str(co)], check=True)
    return co


async def test_classified_lesson_goes_from_draft_to_warning_to_blocking(running_app, workspace, fake_env, tmp_path):
    from backend.app.kv import kv_put

    h = await _start(running_app)
    api = h.api
    co = _checkout(tmp_path)
    kv_put(h.ctx, "local_repo:acme/widgets", {"path": str(co), "update": True, "remote": "origin"})
    lsn = await _lesson(api)
    assert (lsn["kind"], lsn["enforcement"], lsn["draft"], lsn["evidence"], lsn["false_positives"]) == ("prompt", "prompt", "", "", 0)
    assert lsn["revision"] and lsn["kind_reviewed"] is False
    # a contextual lesson is not enforced; you classify it (an edit naming an old revision is refused)
    assert (await _step(api, lsn, "generate")).json()["error"]["code"] == "NOT_ENFORCEABLE"
    assert (await api.patch(f"{L}/{lsn['id']}", json={"kind": "bogus"})).status_code == 400
    lsn = (await api.patch(f"{L}/{lsn['id']}", json={"kind": "lint", "revision": lsn["revision"]})).json()
    assert (lsn["kind"], lsn["enforcement"], lsn["kind_reviewed"]) == ("lint", "candidate", True)
    # the draft: a read-only turn given the checkout's tooling, never the file behind a link out of it
    stale = dict(lsn, revision="0" * 16)
    r = await _step(api, stale, "generate")
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    before = subprocess.run(["git", "-C", str(co), "status", "--porcelain"], capture_output=True, text=True).stdout
    r = await _step(api, lsn, "generate")
    assert r.status_code == 200, r.text
    lsn = r.json()
    assert lsn["enforcement"] == "generated"
    d = lsn["draft"]
    for part in ("# Enforcement draft: lint rule", "Nothing was run, committed or published", "## Existing tooling",
                 "flake8 via .pre-commit-config.yaml", "### `tools/lint/no_print.py`", "```python\ndef check(src):",
                 "## Must flag (positive examples)", "print('debug')", "## Must not flag (negative examples)",
                 "log.info('debug')", "## Validation", "1. python -m pytest tools/lint", "false positives",
                 "## Pull request handoff (warning first)", "Land it non-blocking"):
        assert part in d, part
    prompt = (fake_env / "enforcement_prompts.log").read_text()
    assert "WAW-LESSON-ENFORCEMENT" in prompt and "Never leave print() calls" in prompt
    assert ".github/workflows/lint.yml" in prompt and "pycqa/flake8" in prompt and "tests/" in prompt
    assert "outside the checkout" not in prompt
    assert subprocess.run(["git", "-C", str(co), "status", "--porcelain"], capture_output=True, text=True).stdout == before
    # blocking comes only after a verified warning, which needs evidence
    assert (await _step(api, lsn, "blocking", evidence="x")).json()["error"]["code"] == "BAD_TRANSITION"
    assert (await _step(api, lsn, "warning")).json()["error"]["code"] == "EVIDENCE_REQUIRED"
    lsn = (await _step(api, lsn, "warning", evidence="acme/widgets#12 merged, lint job warns")).json()
    assert lsn["enforcement"] == "warning" and "warning] acme/widgets#12 merged" in lsn["evidence"]
    assert rl.select_lessons(h.ctx, "acme/widgets", ["a.py"])[0].id == lsn["id"]  # a warning still goes to reviews
    # frozen while enforced: no edits, re-classification, switching off or deletion
    for patch in ({"text": "Other."}, {"kind": "test"}, {"status": "off"}, {"scope": "*"}):
        r = await api.patch(f"{L}/{lsn['id']}", json=patch)
        assert r.status_code == 409 and r.json()["error"]["code"] == "LESSON_ENFORCED", patch
    assert (await api.delete(f"{L}/{lsn['id']}")).status_code == 409
    assert (await _step(api, lsn, "generate")).json()["error"]["code"] == "BAD_TRANSITION"
    # false positives keep it from blocking
    lsn = (await _step(api, lsn, "feedback", false_positives=2, evidence="flags print in docs examples")).json()
    assert lsn["false_positives"] == 2 and lsn["enforcement"] == "warning"
    r = await _step(api, lsn, "blocking", evidence="clean for a week")
    assert r.status_code == 409 and r.json()["error"]["code"] == "FALSE_POSITIVES"
    assert (await _step(api, lsn, "feedback", false_positives=-1)).status_code == 400
    assert (await _step(api, lsn, "feedback")).json()["error"]["code"] == "INVALID_FEEDBACK"
    lsn = (await _step(api, lsn, "blocking", evidence="fixed in #13, clean for a week", false_positives=0)).json()
    assert (lsn["enforcement"], lsn["false_positives"]) == ("blocking", 0)
    assert lsn["evidence"].count("\n") == 2 and "blocking] fixed in #13" in lsn["evidence"]
    # a blocking lesson is enforced by its check: no longer in the review prompt
    assert rl.select_lessons(h.ctx, "acme/widgets", ["a.py"]) == []
    # a misfire sends it back to warning (and into the prompt)
    lsn = (await _step(api, lsn, "feedback", false_positives=1)).json()
    assert lsn["enforcement"] == "warning"
    assert [x.id for x in rl.select_lessons(h.ctx, "acme/widgets", ["a.py"])] == [lsn["id"]]
    # reset: a candidate again, unfrozen
    lsn = (await _step(api, lsn, "reset")).json()
    assert (lsn["enforcement"], lsn["draft"], lsn["evidence"], lsn["false_positives"]) == ("candidate", "", "", 0)
    assert (await api.patch(f"{L}/{lsn['id']}", json={"text": "No print() in library code."})).status_code == 200
    assert (await _step(api, lsn, "bogus")).status_code == 400
    assert (await api.post(f"{L}/nope/enforcement", json={"action": "reset", "revision": "x"})).status_code == 404


async def test_drafts_need_an_active_repository_lesson_and_go_stale_with_edits(running_app, workspace, fake_env, monkeypatch):
    h = await _start(running_app)
    api = h.api
    every = await _lesson(api, scope="*", kind="ci")
    assert (every["kind"], every["enforcement"], every["kind_reviewed"]) == ("ci", "candidate", True)
    assert (await _step(api, every, "generate")).json()["error"]["code"] == "SCOPE_REQUIRED"
    off = await _lesson(api, kind="test")
    off = (await api.patch(f"{L}/{off['id']}", json={"status": "off"})).json()
    assert (await _step(api, off, "generate")).json()["error"]["code"] == "LESSON_NOT_ACTIVE"
    # a kind you have not confirmed (e.g. set before classification was reviewed) is not enforced
    from backend.app.models import ReviewLesson

    unreviewed = await _lesson(api, text="No eval().")
    with h.ctx.db.write() as s:
        row = s.get(ReviewLesson, unreviewed["id"])
        row.kind, row.enforcement = "lint", "candidate"
    unreviewed = next(x for x in (await api.get("/api/v1/review-learning")).json()["lessons"] if x["id"] == unreviewed["id"])
    assert unreviewed["kind_reviewed"] is False
    for action in ("generate", "warning", "blocking", "feedback"):
        assert (await _step(api, unreviewed, action, evidence="e")).json()["error"]["code"] == "KIND_NOT_REVIEWED", action
    assert (await _step(api, unreviewed, "reset")).status_code == 200
    # no checkout connected: the draft is written without one, and says so to the model
    lsn = await _lesson(api, kind="lint")
    lsn = (await _step(api, lsn, "generate")).json()
    assert lsn["enforcement"] == "generated"
    assert "No local checkout of acme/widgets is connected" in (fake_env / "enforcement_prompts.log").read_text()
    # an answer without examples either way is refused (nothing stored)
    bad = await _lesson(api, kind="lint", text="Flag eval(). [[no-examples]]")
    r = await _step(api, bad, "generate")
    assert r.status_code == 502 and r.json()["error"]["code"] == "BAD_ANSWER"
    assert next(x for x in (await api.get("/api/v1/review-learning")).json()["lessons"] if x["id"] == bad["id"])["enforcement"] == "candidate"
    # an edit makes the draft stale: back to a candidate; to prompt: no enforcement at all
    lsn = (await api.patch(f"{L}/{lsn['id']}", json={"paths": ["src/*"]})).json()
    assert (lsn["enforcement"], lsn["draft"]) == ("candidate", "")
    lsn = (await api.patch(f"{L}/{lsn['id']}", json={"kind": "prompt"})).json()
    assert lsn["enforcement"] == "prompt"
    # the lesson edited while its draft is written: the draft is dropped
    lsn = (await api.patch(f"{L}/{lsn['id']}", json={"kind": "test"})).json()

    async def model(ctx, prompt, title):
        await api.patch(f"{L}/{lsn['id']}", json={"text": "Edited meanwhile."})
        return '{"tooling": "pytest", "files": [{"path": "t.py", "code": "x"}], "positive": ["a"], "negative": ["b"], "handoff": "h"}'

    monkeypatch.setattr(rl, "ask_model", model)
    r = await _step(api, lsn, "generate")
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    cur = next(x for x in (await api.get("/api/v1/review-learning")).json()["lessons"] if x["id"] == lsn["id"])
    assert (cur["text"], cur["enforcement"], cur["draft"]) == ("Edited meanwhile.", "candidate", "")
    assert r.json()["error"]["details"]["revision"] == cur["revision"]


async def test_the_distiller_suggests_kinds_and_you_approve_them(running_app, workspace, fake_env):
    from backend.app.models import ReviewLesson

    h = await _start(running_app)
    api = h.api
    case = rl._case(repo="acme/widgets", number=1, path="a.py", line=1, source="agent", outcome="discarded", agent_body="x", reason="wrong")
    cid = case.id
    with h.ctx.db.write() as s:
        s.add(case)
    # a lesson from before classification existed: contextual, not reviewed
    old = await _lesson(api, text="Use pathlib for paths.")
    enforced = await _lesson(api, text="No print().", kind="lint")
    with h.ctx.db.write() as s:
        s.get(ReviewLesson, enforced["id"]).kind_reviewed = False
        s.get(ReviewLesson, enforced["id"]).enforcement = "warning"
    got = rl.apply_changes(h.ctx, "acme/widgets", [
        {"op": "add", "scope": "repo", "text": "Keep generated files in sync.", "kind": "ci", "cases": [cid]},
        {"op": "add", "scope": "repo", "text": "Judge naming.", "kind": "nonsense", "cases": [cid]},
        {"op": "classify", "id": old["id"], "kind": "lint", "why": "a static rule finds os.path"},
        {"op": "classify", "id": enforced["id"], "kind": "test"},  # verified enforcement: left alone
        {"op": "classify", "id": old["id"], "kind": "bogus"},
    ], [cid])
    assert got == {"added": 2, "revised": 0, "confirmed": 0, "contradicted": 0, "classified": 1}
    by = {x["text"]: x for x in (await api.get("/api/v1/review-learning")).json()["lessons"]}
    ci, naming = by["Keep generated files in sync."], by["Judge naming."]
    assert (ci["status"], ci["kind"], ci["enforcement"], ci["kind_reviewed"]) == ("proposed", "ci", "candidate", False)
    assert (naming["kind"], naming["enforcement"]) == ("prompt", "prompt")
    o = by["Use pathlib for paths."]
    assert (o["kind"], o["suggested_kind"], o["enforcement"]) == ("prompt", "lint", "prompt")  # a suggestion: you decide
    assert by["No print()."]["suggested_kind"] is None
    # approving a classified proposal names the revision you saw: a re-distillation that re-classified it since
    # makes your approval stale; without a revision it is refused (contextual proposals need none, as before)
    seen = ci["revision"]
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": ci["id"], "kind": "test"}], [cid])
    r = await api.patch(f"{L}/{ci['id']}", json={"status": "active", "revision": seen})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    r = await api.patch(f"{L}/{ci['id']}", json={"status": "active"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_REQUIRED"
    fresh = r.json()["error"]["details"]["revision"]
    # nor around it: a proposal cannot be switched off (and then on), a rejected one is approved like a proposed one
    r = await api.patch(f"{L}/{ci['id']}", json={"status": "off"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "BAD_TRANSITION"
    rej = (await api.patch(f"{L}/{ci['id']}", json={"status": "rejected", "revision": fresh})).json()
    assert rej["status"] == "rejected" and rej["kind_reviewed"] is False
    assert (await api.patch(f"{L}/{ci['id']}", json={"status": "off"})).json()["error"]["code"] == "BAD_TRANSITION"
    assert (await api.patch(f"{L}/{ci['id']}", json={"status": "active"})).json()["error"]["code"] == "REVISION_REQUIRED"
    ci = (await api.patch(f"{L}/{ci['id']}", json={"status": "active", "revision": rej["revision"]})).json()
    assert (ci["status"], ci["kind"], ci["kind_reviewed"], ci["enforcement"]) == ("active", "test", True, "candidate")
    # a contextual proposal is approved without a revision (as before classification)
    assert (await api.patch(f"{L}/{naming['id']}", json={"status": "active"})).json()["kind_reviewed"] is True
    # an approved lesson switched off and on again is no new approval
    ci = (await api.patch(f"{L}/{ci['id']}", json={"status": "off"})).json()
    ci = (await api.patch(f"{L}/{ci['id']}", json={"status": "active"})).json()
    assert ci["status"] == "active"
    ci = (await api.patch(f"{L}/{ci['id']}", json={"kind": "ci"})).json()
    assert (ci["kind"], ci["enforcement"]) == ("ci", "candidate")
    # accept the suggestion for the older lesson; reviewed lessons get no more suggestions
    o = (await api.patch(f"{L}/{o['id']}", json={"kind": o["suggested_kind"], "revision": o["revision"]})).json()
    assert (o["kind"], o["suggested_kind"], o["enforcement"], o["kind_reviewed"]) == ("lint", None, "candidate", True)
    assert rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": o["id"], "kind": "ci"}], [cid])["classified"] == 0
    # the distiller sees each lesson's kind and whether it is enforced
    ls = [rl.lesson_dict(r) for r in _all(h)]
    p = rl.distill_prompt("acme/widgets", [], ls)
    assert '"op": "classify"' in p and "kind lint" in p and "enforced by a warning check" in p and "(not reviewed by the user)" in p
    # a revision keeps the kind unless the distiller names another; it cannot replace a verified lesson
    with h.ctx.db.write() as s:
        s.get(ReviewLesson, enforced["id"]).status = "active"
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "revise", "id": enforced["id"], "text": "No print() outside scripts/.", "cases": [cid]}], [cid])
    rev = next(x for x in (await api.get("/api/v1/review-learning")).json()["lessons"] if x["replaces"] == enforced["id"])
    assert (rev["kind"], rev["enforcement"]) == ("lint", "candidate")
    r = await api.patch(f"{L}/{rev['id']}", json={"status": "active", "revision": rev["revision"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "LESSON_ENFORCED"
    # not by way of rejecting it first either; the verified lesson stays as it was
    rev = (await api.patch(f"{L}/{rev['id']}", json={"status": "rejected"})).json()
    r = await api.patch(f"{L}/{rev['id']}", json={"status": "active", "revision": rev["revision"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "LESSON_ENFORCED"
    st = {x["id"]: x["status"] for x in (await api.get("/api/v1/review-learning")).json()["lessons"]}
    assert (st[enforced["id"]], st[rev["id"]]) == ("active", "rejected")
    # the distiller agreeing with a lesson's kind again clears its earlier, now stale suggestion
    legacy = await _lesson(api, text="Prefer early returns.")
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": legacy["id"], "kind": "lint"}], [cid])
    got = rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": legacy["id"], "kind": "prompt"}], [cid])
    assert got["classified"] == 1
    legacy = next(x for x in (await api.get("/api/v1/review-learning")).json()["lessons"] if x["id"] == legacy["id"])
    assert (legacy["kind"], legacy["suggested_kind"], legacy["kind_reviewed"]) == ("prompt", None, False)
    assert rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": legacy["id"], "kind": "prompt"}], [cid])["classified"] == 0


def _all(h):
    from backend.app.models import ReviewLesson

    with h.ctx.db.read() as s:
        return s.query(ReviewLesson).all()


def test_a_draft_answer_is_complete_or_refused():
    import pytest
    from types import SimpleNamespace

    from backend.app.errors import ApiError

    lesson = SimpleNamespace(kind="lint", scope="acme/widgets", paths="[]", text="No print().")

    def ans(**kw):
        return {"tooling": "flake8", "files": [{"path": "a.py", "language": "python", "code": "x = 1"}],
                "positive": ["print(1)"], "negative": ["log(1)"], "validation": ["run it"], "handoff": "as a warning", **kw}

    md = rl.render_draft(lesson, ans())
    assert "## Must flag" in md and "1. run it" in md and "as a warning" in md
    assert "## Validation" in rl.render_draft(lesson, ans(validation=None))  # the fixed steps are always there
    bad = [ans(positive=[None]), ans(negative=["ok", 3]), ans(positive=[""]), ans(positive="print(1)"), ans(negative=[]),
           ans(files=[{"path": "a.py", "code": None}]), ans(files=[{"path": None, "code": "x"}]), ans(files=["x"]),
           ans(files=[{"path": "a.py", "code": "x", "language": 7}]), ans(files=[]), ans(handoff=None), ans(tooling=""),
           ans(validation=[None]), ans(validation="run it"),
           # too large: refused as a whole, never cut
           ans(files=[{"path": f"{i}.py", "code": "x"} for i in range(6)]),
           ans(files=[{"path": "a.py", "code": "x" * 12001}]), ans(positive=["p"] * 7), ans(negative=["n" * 2001]),
           ans(tooling="t" * 3001), ans(handoff="h" * 4001), ans(validation=["v" * 1001]),
           ans(files=[{"path": f"{i}.py", "code": "x" * 12000} for i in range(5)])]  # each part fits, the whole does not
    for a in bad:
        with pytest.raises(ApiError) as e:
            rl.render_draft(lesson, a)
        assert e.value.status == 502 and e.value.code == "BAD_ANSWER"


async def test_a_revision_takes_over_once_and_its_approval_covers_the_lesson_it_replaces(running_app, workspace, fake_env):
    from backend.app.models import ReviewLesson

    h = await _start(running_app)
    api = h.api
    c1, c2 = (rl._case(repo="acme/widgets", number=1, path="a.py", source="agent", outcome="discarded", agent_body="x") for _ in range(2))
    with h.ctx.db.write() as s:
        s.add_all([c1, c2])
    orig = await _lesson(api, text="Ask about guards.")
    with h.ctx.db.write() as s:
        row = s.get(ReviewLesson, orig["id"])
        row.used_count, row.confirmed_count, row.evidence = 3, 2, f'["{c1.id}"]'
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "revise", "id": orig["id"], "text": "Ask why a guard is needed.", "cases": [c1.id, c2.id]}],
                     [c1.id, c2.id])

    async def lessons():
        return {x["id"]: x for x in (await api.get("/api/v1/review-learning")).json()["lessons"]}

    rev = next(x for x in (await lessons()).values() if x["replaces"] == orig["id"])
    assert (rev["kind"], rev["replaces_text"]) == ("prompt", "Ask about guards.")
    # a contextual revision also needs the token: it decides about the lesson it replaces too
    r = await api.patch(f"{L}/{rev['id']}", json={"status": "active"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_REQUIRED"
    assert r.json()["error"]["details"]["revision"] == rev["revision"]
    # editing the original after you looked at the revision makes that approval stale
    orig = (await api.patch(f"{L}/{orig['id']}", json={"text": "Ask about every guard."})).json()
    cur = (await lessons())[rev["id"]]
    assert cur["revision"] != rev["revision"] and cur["replaces_text"] == "Ask about every guard."
    r = await api.patch(f"{L}/{rev['id']}", json={"status": "active", "revision": rev["revision"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    assert r.json()["error"]["details"]["revision"] == cur["revision"]  # the same token as the list's
    # accepted: the counts and cases of the original once, without duplicates
    acc = (await api.patch(f"{L}/{rev['id']}", json={"status": "active", "revision": cur["revision"]})).json()
    assert (acc["used"], acc["confirmed"], acc["evidence_cases"]) == (3, 2, 2)
    assert acc["revision"] == (await lessons())[rev["id"]]["revision"]
    assert (await lessons())[orig["id"]]["status"] == "off"
    # rejected and accepted again: nothing is taken over a second time
    rej = (await api.patch(f"{L}/{rev['id']}", json={"status": "rejected"})).json()
    again = (await api.patch(f"{L}/{rev['id']}", json={"status": "active", "revision": rej["revision"]})).json()
    assert (again["used"], again["confirmed"], again["evidence_cases"]) == (3, 2, 2)
    with h.ctx.db.read() as s:
        assert sorted(rl._paths(s.get(ReviewLesson, rev["id"]).evidence)) == sorted([c1.id, c2.id])
    # once taken over, the original no longer matters to its token; every API returns the same token
    tok = again["revision"]
    await api.patch(f"{L}/{orig['id']}", json={"text": "Changed later."})
    assert (await lessons())[rev["id"]]["revision"] == tok
    assert (await api.patch(f"{L}/{rev['id']}", json={"clear_flag": True, "revision": tok})).json()["revision"] == tok
    stepped = (await _step(api, again, "reset")).json()
    assert stepped["revision"] == tok == (await lessons())[rev["id"]]["revision"]


async def test_the_revision_token_covers_the_kind_decision(running_app, workspace, fake_env):
    from backend.app.models import ReviewLesson

    h = await _start(running_app)
    api = h.api
    lsn = await _lesson(api)
    assert lsn["kind_reviewed"] is False
    # confirming the same kind changes only kind_reviewed: the token changes with it
    conf = (await api.patch(f"{L}/{lsn['id']}", json={"kind": "prompt", "revision": lsn["revision"]})).json()
    assert conf["kind_reviewed"] is True and conf["revision"] != lsn["revision"]
    r = await api.patch(f"{L}/{lsn['id']}", json={"kind": "lint", "revision": lsn["revision"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    with h.ctx.db.read() as s:
        assert rl.lesson_revision(s.get(ReviewLesson, lsn["id"])) == conf["revision"]


def test_draft_code_and_examples_keep_their_whitespace():
    import pytest
    from types import SimpleNamespace

    from backend.app.errors import ApiError

    lesson = SimpleNamespace(kind="lint", scope="acme/widgets", paths="[]", text="No print().")
    code = "\n    def check(src):\n        if 'print(' in src:\n\n            return True  \n"
    pos, neg = "    print(1)\n\tprint(2)  ", "  log(1)\n"
    md = rl.render_draft(lesson, {"tooling": "  flake8  ", "files": [{"path": " a.py ", "language": "python", "code": code}],
                                  "positive": [pos], "negative": [neg], "handoff": " as a warning "})
    assert f"```python\n{code}```" in md  # indentation, the leading blank line, blank and trailing spaces kept
    assert f"```python\n{pos}\n```" in md and f"```python\n{neg}```" in md
    assert "\n\nflake8\n\n" in md and "### `a.py`" in md  # prose and paths are trimmed
    for blank in ("   \n\t", ""):
        with pytest.raises(ApiError):
            rl.render_draft(lesson, {"tooling": "t", "files": [{"path": "a.py", "code": "x"}], "positive": [blank], "negative": ["n"], "handoff": "h"})


async def test_reapproving_a_rejected_revision_names_the_lesson_it_would_switch_off(running_app, workspace, fake_env):
    h = await _start(running_app)
    api = h.api
    a = await _lesson(api, text="Ask about guards.")
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "revise", "id": a["id"], "text": "Ask why a guard is needed.", "cases": []}], [])

    async def lessons():
        return {x["id"]: x for x in (await api.get("/api/v1/review-learning")).json()["lessons"]}

    b = next(x for x in (await lessons()).values() if x["replaces"] == a["id"])
    b = (await api.patch(f"{L}/{b['id']}", json={"status": "active", "revision": b["revision"]})).json()
    b = (await api.patch(f"{L}/{b['id']}", json={"status": "rejected"})).json()
    seen = b["revision"]
    # meanwhile you turn A back on and edit it: B's approval would switch the changed A off, so the old token is stale
    a = (await api.patch(f"{L}/{a['id']}", json={"status": "active"})).json()
    a = (await api.patch(f"{L}/{a['id']}", json={"text": "Ask about every guard."})).json()
    cur = (await lessons())[b["id"]]
    assert cur["revision"] != seen
    r = await api.patch(f"{L}/{b['id']}", json={"status": "active", "revision": seen})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION"
    assert r.json()["error"]["details"]["revision"] == cur["revision"]
    assert (await lessons())[a["id"]]["status"] == "active"
    # with the token of what you see now, it is approved and A is switched off
    assert (await api.patch(f"{L}/{b['id']}", json={"status": "active", "revision": cur["revision"]})).json()["status"] == "active"
    assert (await lessons())[a["id"]]["status"] == "off"


def test_the_upgrade_treats_decided_legacy_revisions_as_taken_over(tmp_path):
    """Before `inherited`, accepting a revision copied its lesson's counts; a rejected one may have been accepted
    first. Every decided legacy revision counts as taken over (never counted twice); proposed ones still take over."""
    import sqlite3

    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from pathlib import Path

    from backend.app.db import Database

    path = tmp_path / "w.sqlite3"
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "backend" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path}")
    eng = sa.create_engine(f"sqlite+pysqlite:///{path}")
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0039_validate_improve")
    eng.dispose()
    con = sqlite3.connect(path)
    rows = [("a", "off", None), ("b-active", "active", "a"), ("b-off", "off", "a"), ("b-rejected", "rejected", "a"),
            ("b-proposed", "proposed", "a"), ("plain", "active", None), ("plain-rejected", "rejected", None)]
    con.executemany("INSERT INTO review_lessons(id, scope, paths, text, status, source, rationale, evidence, replaces, used_count, "
                    "confirmed_count, contradicted_count, created_at, updated_at) VALUES (?, 'acme/widgets', '[]', ?, ?, 'distilled', "
                    "'', '[]', ?, 3, 2, 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00')", [(i, i, st, rep) for i, st, rep in rows])
    con.commit()
    con.close()
    Database(path).migrate()
    con = sqlite3.connect(path)
    got = dict(con.execute("SELECT id, inherited FROM review_lessons"))
    kinds = set(con.execute("SELECT kind, enforcement, kind_reviewed, draft, enforcement_evidence, false_positives FROM review_lessons"))
    con.close()
    assert got == {"a": 0, "b-active": 1, "b-off": 1, "b-rejected": 1, "b-proposed": 0, "plain": 0, "plain-rejected": 0}
    assert kinds == {("prompt", "prompt", 0, "", "", 0)}  # legacy lessons: contextual, kind not reviewed
