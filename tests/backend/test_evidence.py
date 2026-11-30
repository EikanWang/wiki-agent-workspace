"""Evidence-linked findings: the structured review contract (validation), review rounds keyed by stable finding ids,
the implementation handoff (Implementation → Review entry point), source at the cited commit, permissions and
legacy reviews — against the small acceptance repository (tests/acceptance/evidence_repo.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.app import evidence, github_hub
from backend.app.errors import ApiError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance"))

from evidence_repo import make_repo  # noqa: E402
from scripted import handoff_x, review_x, review_y  # noqa: E402
from test_github_hub import as_github, fake_pr_detail  # noqa: E402
from test_development import dev_settings  # noqa: E402,F401

PR = "pytorch/pytorch#7"
BASE = "/api/v1/github/pr/pytorch/pytorch/7"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "flagrepo")


# ---------------------------------------------------------------------- validation (no app)

def test_validation_downgrades_unsupported_claims(repo):
    review, warnings = evidence.validate_review(review_x(repo, PR), pr=PR, target_commit=repo["x"])
    by = {f["id"]: f for f in review["findings"]}
    assert review["target_commit"] == repo["x"] and review["schema_version"] == 1
    # camelCase from the table is read as the project's snake_case; source refs are pinned to the commit
    s1 = by["F-bypass-ab"]["steps"][0]
    assert [e["label"] for e in s1["evidence"]] == ["Sets A", "Branch condition"]
    assert s1["evidence"][1]["commit"] == repo["x"] and s1["evidence"][1]["start_line"] == repo["lines"]["tune_b"][0]
    # reused evidence keeps its revision and the reason it still applies
    assert by["F-bypass-ab"]["steps"][2]["evidence"][0]["reused"]["reason"].startswith("lib/helpers.py is unchanged")
    # a violation with mapping and clause evidence stays one; block merge stands
    c = by["F-bypass-ab"]["contract"]
    assert c["conclusion"] == "violation" and by["F-bypass-ab"]["action"] == "block_merge"
    assert c["entries"][0]["spec_term"] == "A+B" and c["spec"]["version"] == "1.2"
    # unknown boundary value: mapping needs verification (the claimed violation is not accepted)
    plug = by["F-plugin-unknown"]
    assert plug["contract"]["conclusion"] == "mapping_needs_verification" and plug["status"] == "unverified"
    assert plug["verify"]["would_change"].startswith("Any config")
    # observed runtime outcome + unverified root cause: the finding is only as certain as its weakest step
    rt = by["F-runtime"]
    assert [s["status"] for s in rt["steps"]] == ["observed", "unverified"] and rt["status"] == "unverified"
    assert rt["steps"][0]["evidence"][0]["ran"] is True
    # observed without evidence → needs verification; an unknown action → verify before merge
    bad = by["F-claims-observed-without-evidence"]
    assert bad["status"] == "unverified" and bad["steps"][0]["status"] == "unverified" and bad["action"] == "verify_before_merge"
    assert any("observed without inspectable evidence" in w for w in warnings)
    assert any("nonsense" in w for w in warnings)
    # module boundary: the ordering assumption is a contract gap
    dep = by["F-order"]["dependencies"][0]
    assert dep["finding"] == "contract_gap" and "sorted order" in dep["assumption"]


def test_validation_rules():
    warn = evidence._Warn()
    sha = "a" * 40
    # paths: repository-relative only
    for p in ("/etc/passwd", "../x", "a/../../x", ".git/config", ""):
        assert evidence.clean_path(p) is None
    assert evidence.clean_path("./lib/a.py") == "lib/a.py"
    # bad line ranges and missing commits drop the reference (the claim keeps its text, weaker)
    c = evidence.validate_claim({"text": "x", "status": "observed", "evidence": [{"kind": "source", "path": "a.py", "startLine": 0}]}, "t", warn, sha, 0)
    assert c["evidence"] == [] and c["status"] == "unverified"
    c = evidence.validate_claim(evidence._snakify({"text": "x", "status": "observed", "evidence": [{"path": "a.py", "startLine": 3, "endLine": 2}]}), "t", warn, sha, 0)
    assert c["status"] == "unverified"
    # an observed runtime result needs runtime evidence that was obtained
    c = evidence.validate_claim({"text": "fails", "status": "observed", "claim": "runtime_outcome",
                                 "evidence": [{"kind": "test", "command": "pytest", "ran": True}]}, "t", warn, sha, 0)
    assert c["status"] == "unverified" and c["evidence"][0]["ran"] is False
    # a runtime item without a command or artifact cannot be inspected
    assert evidence.validate_evidence({"kind": "runtime", "result": "ok"}, "t", warn, sha) is None
    # violation needs a clause that explicitly prohibits; unclear version → clause needs confirmation
    m = evidence.validate_mapping({"spec": {"name": "S", "version": "1", "clause": "3"}, "conclusion": "violation",
                                   "entries": [{"field": "f", "value": "A|B", "status": "observed",
                                                "evidence": [{"path": "a.py", "start_line": 1, "end_line": 1}]}]}, "m", warn, sha)
    assert m["conclusion"] == "clause_needs_confirmation"
    m = evidence.validate_mapping({"spec": {"name": "S", "clause": "3", "prohibits": True}, "conclusion": "violation",
                                   "entries": [{"field": "f", "value": "A|B", "status": "observed",
                                                "evidence": [{"path": "a.py", "start_line": 1, "end_line": 1}]}]}, "m", warn, sha)
    assert m["conclusion"] == "clause_needs_confirmation"
    # resolved only with support at the reviewed commit
    f = evidence.validate_finding({"id": "F", "summary": "x.", "action": "block_merge", "state": "resolved",
                                   "steps": [{"text": "s", "status": "inferred"}]}, "f", warn, sha)
    assert f["state"] == "open"
    f = evidence.validate_finding({"id": "F", "summary": "x.", "action": "block_merge", "state": "resolved",
                                   "resolution": {"commit": "b" * 40, "evidence": [{"path": "a.py", "start_line": 1, "commit": "b" * 40}]},
                                   "steps": [{"text": "s", "status": "inferred"}]}, "f", warn, sha)
    assert f["state"] == "open"
    f = evidence.validate_finding({"id": "F", "summary": "x.", "action": "block_merge", "state": "resolved",
                                   "resolution": {"evidence": [{"path": "a.py", "start_line": 1, "commit": sha}]},
                                   "steps": [{"text": "s", "status": "inferred"}]}, "f", warn, sha)
    assert f["state"] == "resolved" and f["resolution"]["basis"] == "evidence"
    # a bare list is the legacy contract; not a review at all is refused
    assert evidence.validate_review([{"path": "a"}], target_commit=sha)[0]["legacy"] is True
    with pytest.raises(ApiError):
        evidence.validate_review({"findings": []})
    # the handoff lists everything unverified as unverified scope
    h, _ = evidence.validate_handoff({"targetCommit": sha, "claims": [{"text": "bypass ok", "status": "unverified"}]})
    assert h["unverified_scope"] == ["bypass ok"] and h["target_commit"] == sha


# ---------------------------------------------------------------------- end to end through the app

def setup_pr(h, repo, head):
    github_hub.reset_cache()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    detail = fake_pr_detail([])
    state = {"head": head}

    def graphql(q, v):
        out = detail(q, v)
        if "query PrDetail" in q:
            out["repository"]["pullRequest"]["commits"]["nodes"][0]["commit"]["oid"] = state["head"]
        return out

    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "lib/launch.py", "status": "modified", "additions": 9, "deletions": 0,
                                                   "patch": "@@ -7,3 +7,12 @@\n     bits = _tune(fast=True)\n     return submit(payload, _harden(bits))\n+\n+\n+def submit_fast(payload: bytes) -> str:"}]

    def rest(method, path, *a, **k):
        raise ApiError(404, "GH_ERROR", "Not Found (HTTP 404)")

    h.ctx.extra["gh_rest"] = rest
    return state


async def agent_review(api, h, fake_env, obj):
    (fake_env / "review_object.json").write_text(json.dumps(obj))
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Review this pull request.", "pr_review": True})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    return r.json(), (fake_env / "opencode_last_prompt").read_text()


async def test_handoff_review_rounds_and_source(running_app, workspace, fake_env, repo):
    h = await running_app()
    api = h.api
    state = setup_pr(h, repo, repo["x"])
    assert (await api.get(BASE)).status_code == 200
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    assert (await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": repo["path"], "update": False})).status_code == 200

    # --- the implementation handoff at X (from an agent outside the app; the PR Development path is tested below)
    r = await api.post(f"{BASE}/evidence/handoffs", json={"handoff": handoff_x(repo, PR)})
    assert r.status_code == 201, r.text
    assert r.json()["handoff"]["handoff"]["unverified_scope"] == ["submit_fast (bypass path) at X", "submit_fast keeps the combination allowed."]

    # --- review at X: the prompt carries the shared skill, the handoff for X and the structured format
    started, prompt = await agent_review(api, h, fake_env, review_x(repo, PR))
    assert "SHARED_SKILL evidence-handoff (Review entry point" in prompt and "Substitution check" in prompt
    assert f"IMPLEMENTATION HANDOFF for the reviewed commit {repo['x']}" in prompt and "submit_fast (bypass path) at X" in prompt
    assert f'"target_commit": "{repo["x"]}"' in prompt and "STRUCTURED FINDINGS" in prompt
    # line comments still become suggested drafts (legacy path); findings become round R1
    c = (await api.get(f"{BASE}/comments")).json()
    assert c["agent_reviews"][-1]["round"] == "R1" and c["agent_reviews"][-1]["findings"] == 7
    assert any(x["origin"] == "agent" for x in c["drafts"])
    ev = (await api.get(f"{BASE}/evidence")).json()
    assert ev["head_sha"] == repo["x"] and len(ev["rounds"]) == 1 and ev["handoffs"][0]["commit"] == repo["x"]
    r1 = ev["rounds"][0]
    assert r1["id"] == "R1" and r1["target_commit"] == repo["x"] and r1["handoff_commit"] == repo["x"] and r1["source"] == "agent"
    assert len(r1["changes"]["new"]) == 7 and r1["warnings"]
    with h.ctx.db.read() as s:
        from backend.app.models import Message

        msg = s.query(Message).filter_by(thread_id=started["thread_id"], role="agent").one().content
    assert "waw-review" not in msg and "Review round R1: 7 finding(s)" in msg and "suggested comment(s)" in msg

    # --- source at the cited commit: B's branch highlighted with 5 lines of context, from the local checkout
    step_b = next(f for f in r1["findings"] if f["id"] == "F-device")["steps"][1]["evidence"][0]
    q = {"commit": step_b["commit"], "path": step_b["path"], "start": step_b["start_line"], "end": step_b["end_line"]}
    s = (await api.get(f"{BASE}/evidence/source", params=q)).json()
    assert s["commit"] == repo["x"] and s["from"] in ("local checkout", "cache") and s["first_line"] == max(1, q["start"] - 5)
    assert s["lines"][q["start"] - s["first_line"]].strip() == "if device is None:"
    # expanded context; the spec (a file of the repository) at the same commit
    s2 = (await api.get(f"{BASE}/evidence/source", params={**q, "context": 50})).json()
    assert s2["first_line"] == 1 and s2["last_line"] == s2["total_lines"]
    sp = next(f for f in r1["findings"] if f["id"] == "F-bypass-ab")["steps"][3]["evidence"][0]
    s3 = (await api.get(f"{BASE}/evidence/source", params={"commit": sp["commit"], "path": sp["path"], "start": sp["start_line"], "end": sp["end_line"]})).json()
    assert "MUST NOT carry A+B" in "\n".join(s3["lines"])
    # the file at the base commit (before the PR) is not the PR's version: always the cited revision
    s4 = (await api.get(f"{BASE}/evidence/source", params={"commit": repo["base"], "path": "lib/launch.py", "start": 1, "end": 1, "context": 100})).json()
    assert "submit_fast" not in "\n".join(s4["lines"])
    # server-side validation and clear errors
    bad = [({**q, "path": "../etc/passwd"}, 400, "INVALID_PATH"), ({**q, "path": "/etc/passwd"}, 400, "INVALID_PATH"),
           ({**q, "commit": "not-a-sha"}, 400, "INVALID_COMMIT"), ({**q, "start": 9, "end": 3}, 400, "INVALID_RANGE"),
           ({**q, "start": 900, "end": 901}, 416, "LINES_UNAVAILABLE"), ({**q, "path": "lib/nope.py"}, 404, "FILE_NOT_FOUND"),
           ({**q, "commit": "d" * 40}, 404, "SOURCE_UNAVAILABLE")]
    for params, status, code in bad:
        r = await api.get(f"{BASE}/evidence/source", params=params)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), (params, r.text)

    # --- PR update: Y fixes the bypass; the review at Y gets the earlier round and the earlier handoff (not for Y)
    state["head"] = repo["y"]
    assert (await api.get(BASE, params={"refresh": "true"})).json()["pr"]["head_sha"] == repo["y"]
    _, prompt = await agent_review(api, h, fake_env, review_y(repo, PR))
    assert f"EARLIER REVIEW ROUND R1 (at commit {repo['x']})" in prompt and "- F-bypass-ab [open, block_merge, observed]" in prompt
    assert f"handoff of this PR is for an EARLIER commit {repo['x']}" in prompt
    ev = (await api.get(f"{BASE}/evidence")).json()
    r2 = ev["rounds"][-1]
    assert r2["id"] == "R2" and r2["target_commit"] == repo["y"] and r2["previous_round"] == "R1" and r2["previous_commit"] == repo["x"]
    ch = r2["changes"]
    assert ch["resolved"] == ["F-bypass-ab"] and ch["new"] == ["F-new-test"] and ch["changed"] == ["F-device"]
    assert set(ch["outstanding"]) == {"F-plugin-unknown", "F-order", "F-runtime", "F-flags-cache", "F-claims-observed-without-evidence"}
    by = {f["id"]: f for f in r2["findings"]}
    assert by["F-bypass-ab"]["state"] == "resolved" and by["F-bypass-ab"]["resolution"]["commit"] == repo["y"]
    assert by["F-bypass-ab"]["was"]["state"] == "open" and by["F-bypass-ab"]["first_round"] == "R1"
    assert by["F-device"]["was"]["action"] == "verify_before_merge" and by["F-device"]["action"] == "block_merge"
    # outstanding findings stay accessible, with the revision their evidence is pinned to
    assert by["F-order"]["carried"] is True and by["F-order"]["carried_commit"] == repo["x"]
    # old comments still reference the original revision, which still opens
    old = by["F-order"]["steps"][0]["evidence"][0]
    assert old["commit"] == repo["x"]
    assert (await api.get(f"{BASE}/evidence/source", params={"commit": old["commit"], "path": old["path"], "start": old["start_line"],
                                                              "end": old["end_line"]})).status_code == 200

    # --- a review written outside the app: dry run validates only; a resolution without current evidence stays open
    obj = {"schemaVersion": 1, "targetCommit": repo["y"], "findings": [{"id": "F-plugin-unknown", "summary": "Still unchecked.", "action": "verify",
                                                                         "state": "resolved", "steps": [{"text": "x", "status": "inferred"}]}]}
    r = await api.post(f"{BASE}/evidence/reviews", json={"review": obj, "dry_run": True})
    assert r.status_code == 201 and r.json()["review"]["findings"][0]["state"] == "open"
    assert len((await api.get(f"{BASE}/evidence")).json()["rounds"]) == 2
    assert (await api.post(f"{BASE}/evidence/reviews", json={"review": [{"path": "x"}]})).status_code == 400

    # --- permissions: without the owner's GitHub sign-in, evidence and source are denied like the rest of the PR tab
    as_github(h, "someone-else")
    for url in (f"{BASE}/evidence", f"{BASE}/evidence/source?commit={repo['x']}&path=lib/device.py&start=1&end=1", f"{BASE}/comments"):
        assert (await api.get(url)).status_code == 403, url
    as_github(h, "EikanWang")
    # the server's GitHub login has no access to the repository (no local checkout): source denied, findings readable
    assert (await api.delete("/api/v1/github/local-repo?repo=pytorch/pytorch")).status_code == 200

    def denied(method, path, *a, **k):
        raise ApiError(502, "GH_ERROR", "gh: Resource not accessible by integration (HTTP 403)")

    h.ctx.extra["gh_rest"] = denied
    from backend.app import github_cache as gc

    gc.reset()
    import shutil

    shutil.rmtree(gc.root(h.ctx) / "files", ignore_errors=True)
    r = await api.get(f"{BASE}/evidence/source", params={"commit": repo["y"], "path": "lib/launch.py", "start": 1, "end": 2})
    assert r.status_code == 403 and r.json()["error"]["code"] == "REPO_ACCESS_DENIED", r.text
    assert (await api.get(f"{BASE}/evidence")).status_code == 200


async def test_legacy_review_list_has_no_round(running_app, workspace, fake_env, repo):
    h = await running_app()
    api = h.api
    setup_pr(h, repo, repo["x"])
    assert (await api.get(BASE)).status_code == 200
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    (fake_env / "review_object.json").unlink(missing_ok=True)
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Review this pull request.", "pr_review": True})
    await api.wait_job(r.json()["job_id"])
    c = (await api.get(f"{BASE}/comments")).json()
    assert c["agent_reviews"][-1]["state"] == "done" and c["agent_reviews"][-1]["round"] is None and c["agent_reviews"][-1]["added"] == 2
    assert (await api.get(f"{BASE}/evidence")).json()["rounds"] == []
    # an agent review started before this version (no target_commit / round in its record) still imports
    key = github_hub._review_key("pytorch", "pytorch", 7)
    from backend.app.kv import kv_get

    assert kv_get(h.ctx, key, [])[-1]["target_commit"] == repo["x"]


async def wait_for(fn):
    import asyncio
    import inspect

    for _ in range(100):
        v = fn()
        if inspect.isawaitable(v):
            v = await v
        if v:
            return v
        await asyncio.sleep(0.05)
    raise AssertionError("timed out")


async def wait_pending(api, dev):
    import asyncio

    for _ in range(100):  # (the handoff is captured right after the turn's completion)
        hd = (await api.get(f"{dev}/handoff")).json()
        if hd["pending"]:
            return hd
        await asyncio.sleep(0.05)
    raise AssertionError("no pending handoff")


async def test_dev_handoff_bound_to_the_next_commit(running_app, dev_settings, workspace, fake_env, repo):  # noqa: F811
    """The Implementation entry point: a code-changing PR Development turn gets the shared skill and the handoff format;
    its waw-handoff block (for uncommitted changes) is bound to the next commit made from the app, and says whether that
    commit holds exactly what the agent described. The review of that commit then gets it."""
    from test_development import new_branch_ws

    h = await running_app(dev_settings)
    api = h.api
    setup_pr(h, repo, repo["x"])
    d = await new_branch_ws(api, Path(repo["path"]), None, base="pr", github_repo="pytorch/pytorch", pr_number=7)
    dev = f"/api/v1/dev/workspaces/{d['id']}"
    ho = handoff_x(repo, PR)
    ho["targetCommit"] = "WORKTREE"
    (fake_env / "handoff.json").write_text(json.dumps(ho))
    r = await api.post(f"{dev}/ask", json={"text": "Add the check [[write:lib/check.py:::OK = True]]", "kind": "implement"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    prompt = (fake_env / "opencode_last_prompt").read_text()
    assert "SHARED_SKILL evidence-handoff (Implementation entry point" in prompt and "fenced block tagged waw-handoff" in prompt
    hd = await wait_pending(api, dev)
    assert hd["pending"]["handoff"]["unverified_scope"][0] == "submit_fast (bypass path) at X" and hd["pending"]["tree"]
    conv = (await api.get(f"{dev}/conversation")).json()
    assert "attached to the next commit" in conv["threads"][0]["messages"][-1]["content"]
    c = (await api.post(f"{dev}/commit", json={"message": "Add check"})).json()
    assert c["handoff"]["tree_matches"] is True
    sha = c["handoff"]["commit"]
    hd = (await api.get(f"{dev}/handoff")).json()
    assert hd["pending"] is None and hd["bound"][0]["commit"] == sha and hd["bound"][0]["pr_number"] == d["pr_number"]
    assert evidence.handoff_for(h.ctx, "pytorch/pytorch", sha)["handoff"]["target_commit"] == sha
    # a non-editing turn gets no handoff instructions
    r = await api.post(f"{dev}/ask", json={"text": "what is this?", "kind": "explain"})
    await api.wait_job(r.json()["job_id"])
    assert "waw-handoff" not in (fake_env / "opencode_last_prompt").read_text()
    # edited after the agent's turn: the commit does not hold what the handoff described
    r = await api.post(f"{dev}/ask", json={"text": "more [[write:lib/check2.py:::X = 1]]", "kind": "fix"})
    await api.wait_job(r.json()["job_id"])
    await wait_pending(api, dev)
    (Path(d["worktree_path"]) / "lib/extra.py").write_text("# by hand\n")
    c = (await api.post(f"{dev}/commit", json={"message": "More"})).json()
    assert c["handoff"]["tree_matches"] is False and any("recheck the claims" in w for w in c["handoff"]["warnings"])
    # a handoff naming a commit of the worktree is bound to it at once
    ho["targetCommit"] = repo["x"]
    (fake_env / "handoff.json").write_text(json.dumps(ho))
    r = await api.post(f"{dev}/ask", json={"text": "write the handoff", "kind": "handoff"})
    await api.wait_job(r.json()["job_id"])
    await wait_for(lambda: evidence.handoff_for(h.ctx, "pytorch/pytorch", repo["x"]))
    assert evidence.handoff_for(h.ctx, "pytorch/pytorch", repo["x"])["source"] == f"dev:{d['id']}"
    # invalid JSON: reported in the conversation, nothing stored
    (fake_env / "handoff.json").write_text("{not json")
    r = await api.post(f"{dev}/ask", json={"text": "again", "kind": "handoff"})
    await api.wait_job(r.json()["job_id"])

    async def note():
        conv = (await api.get(f"{dev}/conversation")).json()
        return any("Handoff not recorded: the waw-handoff block is not valid JSON" in m["content"] for t in conv["threads"] for m in t["messages"])

    await wait_for(note)
