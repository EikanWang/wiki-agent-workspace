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
        return '{"files": [{"path": "t.py", "code": "x"}], "positive": ["a"], "negative": ["b"]}'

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
    # a proposed lesson's kind is still the distiller's to adjust; approving it approves the kind, you can override
    rl.apply_changes(h.ctx, "acme/widgets", [{"op": "classify", "id": ci["id"], "kind": "test"}], [cid])
    ci = (await api.patch(f"{L}/{ci['id']}", json={"status": "active"})).json()
    assert (ci["kind"], ci["kind_reviewed"], ci["enforcement"]) == ("test", True, "candidate")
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
    r = await api.patch(f"{L}/{rev['id']}", json={"status": "active"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "LESSON_ENFORCED"


def _all(h):
    from backend.app.models import ReviewLesson

    with h.ctx.db.read() as s:
        return s.query(ReviewLesson).all()
