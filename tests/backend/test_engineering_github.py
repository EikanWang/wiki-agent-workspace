"""Engineering GitHub adapter: issues in, verified commits out as PRs, status, ready, merge, rebase.

GitHub is tests/fakes/fake-gh-engineering (a JSON file) and a local bare repository the checkout's
`https://github.com/acme/widgets.git` remote is rewritten to (url.insteadOf), so nothing leaves this machine."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app import engineering_github as eg
from backend.app import gh_limits
from backend.app.errors import ApiError

FAKE = Path(__file__).resolve().parents[1] / "fakes" / "fake-gh-engineering"
SLUG = "acme/widgets"
URL = f"https://github.com/{SLUG}.git"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd: Path, name: str, text: str, msg: str) -> str:
    (cwd / name).write_text(text, encoding="utf-8")
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", msg)
    return git(cwd, "rev-parse", "HEAD")


class World:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.remote = tmp / "remote.git"
        self.path = tmp / "checkout"
        self.state = tmp / "gh-state.json"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.path.mkdir()
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "dev@example.com")
        git(self.path, "config", "user.name", "Dev")
        git(self.path, "remote", "add", "origin", URL)
        git(self.path, "config", f"url.{self.remote}.insteadOf", URL)
        self.base = commit(self.path, "app.py", "print('a')\n", "init")
        git(self.path, "push", "-q", "origin", "main")
        git(self.path, "checkout", "-q", "-b", "work")
        self.commit = commit(self.path, "fix.py", "fixed = True\n", "Fix the widget")
        git(self.path, "checkout", "-q", "main")
        self.write({"remote": str(self.remote), "slug": SLUG, "issues": [], "comments": {}, "prs": []})

    @property
    def repo(self) -> dict:
        return {"slug": SLUG, "path": str(self.path), "base": "main"}

    def item(self, **kw) -> dict:
        return {"id": "it-1", "title": "Fix the widget", "body": "The widget was broken.", "number": 7,
                "url": f"https://github.com/{SLUG}/issues/7", "commit": self.commit, "branch": "waw/it-1",
                "base_sha": self.base, "evidence": "pytest: 12 passed", **kw}

    def read(self) -> dict:
        return json.loads(self.state.read_text())

    def write(self, st: dict) -> None:
        self.state.write_text(json.dumps(st))

    def update(self, fn) -> None:
        st = self.read()
        fn(st)
        self.write(st)

    def remote_head(self, branch: str) -> str | None:
        p = subprocess.run(["git", "--git-dir", str(self.remote), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None

    def calls(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.read().get("calls", []) if c[:len(prefix)] == list(prefix)]


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    w = World(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").symlink_to(FAKE)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_STATE", str(w.state))
    monkeypatch.setattr(gh_limits.LIMITER.cfg, "mutation_gap", 0.0)
    monkeypatch.setattr(gh_limits.LIMITER, "sleep", lambda s: None, raising=False)
    assert shutil.which("gh") == str(bin_dir / "gh")
    return w


def _issue(n: int, **kw) -> dict:
    return {"number": n, "title": f"Issue {n}", "body": f"body {n}", "labels": [{"name": "bug"}], "comments": 0,
            "html_url": f"https://github.com/{SLUG}/issues/{n}", "state": "open", **kw}


# ---------------------------------------------------------------------- issues

async def test_sync_issues_reads_every_page_skips_prs_and_appends_comments(world, monkeypatch):
    monkeypatch.setattr(eg, "PER_PAGE", 2)
    issues = [_issue(n) for n in range(1, 6)] + [_issue(6, pull_request={"url": "x"}), _issue(7, state="closed")]
    issues[2] = _issue(3, comments=3, labels=[{"name": "bug"}, {"name": "ui"}], body=None)
    comments = {"3": [{"user": {"login": f"u{i}"}, "body": f"comment {i}", "created_at": f"2026-01-0{i}T00:00:00Z"}
                      for i in range(1, 4)]}
    world.update(lambda st: st.update(issues=issues, comments=comments))

    out = await eg.sync_issues(world.repo)

    assert [i["number"] for i in out] == [1, 2, 3, 4, 5]
    three = out[2]
    assert three["labels"] == ["bug", "ui"] and three["url"].endswith("/issues/3") and three["title"] == "Issue 3"
    assert [f"comment {i}" in three["body"] for i in (1, 2, 3)] == [True] * 3 and "@u3" in three["body"]
    assert out[0] == {"number": 1, "title": "Issue 1", "body": "body 1", "labels": ["bug"], "url": issues[0]["html_url"]}
    assert len(world.calls("api", "-i", "repos/acme/widgets/issues/3/comments?per_page=2&page=2")) == 1


async def test_inputs_are_validated(world):
    with pytest.raises(ApiError) as e:
        await eg.sync_issues({**world.repo, "slug": "not a slug"})
    assert e.value.code == "ENG_GH_INPUT"
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(commit=world.commit[:8]))
    assert e.value.code == "ENG_GH_INPUT"
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(branch="--force"))
    assert e.value.code == "ENG_GH_INPUT"
    with pytest.raises(ApiError) as e:  # the base is not under the commit
        await eg.publish(world.repo, world.item(base_sha=world.commit, commit=world.base))
    assert e.value.code == "ENG_GH_COMMIT"


# ---------------------------------------------------------------------- publish

async def test_publish_creates_one_draft_pr_and_is_idempotent(world):
    first = await eg.publish(world.repo, world.item())
    assert world.remote_head("waw/it-1") == world.commit
    pr = world.read()["prs"][0]
    assert first == {"pr_number": pr["number"], "pr_url": pr["url"]}
    assert pr["isDraft"] and pr["baseRefName"] == "main" and pr["title"] == "Fix the widget"
    assert "Fixes #7" in pr["body"] and "pytest: 12 passed" in pr["body"] and eg.marker("it-1") in pr["body"]

    again = await eg.publish(world.repo, world.item(pr_number=first["pr_number"]))
    assert again == first and len(world.read()["prs"]) == 1
    assert len(world.calls("pr", "create")) == 1 and world.calls("pr", "edit") == []


async def test_publish_revision_moves_the_branch_refreshes_the_body_and_returns_to_draft(world):
    first = await eg.publish(world.repo, world.item())
    world.update(lambda st: st["prs"][0].update(isDraft=False))
    git(world.path, "checkout", "-q", "work")
    revised = commit(world.path, "fix.py", "fixed = 'better'\n", "Address review")
    git(world.path, "checkout", "-q", "main")

    out = await eg.publish(world.repo, world.item(commit=revised, evidence={"tests": "13 passed"}))

    pr = world.read()["prs"][0]
    assert out == first and world.remote_head("waw/it-1") == revised
    assert pr["isDraft"] and '"tests": "13 passed"' in pr["body"] and revised in pr["body"]
    assert len(world.calls("pr", "create")) == 1


async def test_publish_never_overwrites_a_branch_it_does_not_own(world):
    git(world.path, "checkout", "-q", "-b", "other", world.base)
    foreign = commit(world.path, "other.py", "x = 1\n", "someone else's work")
    git(world.path, "push", "-q", "origin", "other:waw/it-1")
    git(world.path, "checkout", "-q", "main")

    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_BRANCH_TAKEN"
    assert world.remote_head("waw/it-1") == foreign and world.read()["prs"] == []


async def test_publish_resumes_after_an_interrupted_push(world):
    git(world.path, "push", "-q", "origin", f"{world.commit}:refs/heads/waw/it-1")  # pushed, then interrupted

    out = await eg.publish(world.repo, world.item())
    assert out["pr_number"] == world.read()["prs"][0]["number"] and world.remote_head("waw/it-1") == world.commit


async def test_publish_reconciles_a_lost_create_answer_instead_of_replaying(world):
    world.update(lambda st: st.update(lose_create=True))

    out = await eg.publish(world.repo, world.item())

    prs = world.read()["prs"]
    assert len(prs) == 1 and out == {"pr_number": prs[0]["number"], "pr_url": prs[0]["url"]}
    assert len(world.calls("pr", "create")) == 1


async def test_publish_respects_closed_and_merged_prs(world):
    first = await eg.publish(world.repo, world.item())
    world.update(lambda st: st["prs"][0].update(state="CLOSED"))
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_CLOSED" and len(world.read()["prs"]) == 1

    world.update(lambda st: st["prs"][0].update(state="MERGED", headRefOid=world.commit))
    assert await eg.publish(world.repo, world.item()) == first
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(commit=world.commit, base_sha=world.base, pr_number=first["pr_number"],
                                                 id="it-2"))
    assert e.value.code == "ENG_GH_NOT_OURS"


async def test_publish_only_uses_the_remote_of_the_slug(world):
    git(world.path, "remote", "set-url", "origin", "https://github.com/someone/else.git")
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE"

    git(world.path, "remote", "set-url", "origin", URL)
    git(world.path, "remote", "set-url", "--push", "origin", "https://github.com/someone/else.git")
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE" and world.remote_head("waw/it-1") is None

    git(world.path, "config", "--unset", "remote.origin.pushurl")
    git(world.path, "remote", "rename", "origin", "upstream")
    assert (await eg.publish(world.repo, world.item()))["pr_number"]


def test_remote_urls_are_matched_by_host_and_slug():
    for u in (URL, f"git@github.com:{SLUG}.git", f"ssh://git@github.com/{SLUG}", f"https://github.com/{SLUG}/"):
        assert eg._url_slug(u, "github.com") == SLUG
    for u in (f"https://gitlab.com/{SLUG}.git", "https://github.com/acme/widgets/extra", "/tmp/repo.git"):
        assert eg._url_slug(u, "github.com") is None


# ---------------------------------------------------------------------- status

async def test_check_pr_reports_state_ci_feedback_and_approval(world):
    out = await eg.publish(world.repo, world.item())
    st = await eg.check_pr(world.repo, world.item(**out))
    assert st == {"pr_state": "draft", "ci": "unknown", "feedback": "", "head_sha": world.commit, "approved": False}

    def busy(s):
        s["prs"][0].update(isDraft=False, reviewDecision="CHANGES_REQUESTED",
                           statusCheckRollup=[{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
                                               "conclusion": "FAILURE", "detailsUrl": "https://ci/1"},
                                              {"__typename": "StatusContext", "context": "lint", "state": "PENDING"}],
                           latestReviews=[{"author": {"login": "rev"}, "state": "CHANGES_REQUESTED", "body": "Rename it."}],
                           comments=[{"author": {"login": "bot[bot]"}, "body": "coverage", "createdAt": "2026-02-01T00:00:00Z"},
                                     {"author": {"login": "ann"}, "body": "Also update docs.", "createdAt": "2026-02-01T00:00:00Z"},
                                     {"author": {"login": "old"}, "body": "earlier", "createdAt": "2025-01-01T00:00:00Z"}],
                           threads=[{"isResolved": False, "isOutdated": False, "path": "fix.py", "line": 1,
                                     "comments": {"nodes": [{"author": {"login": "rev"}, "body": "Use a constant."}]}},
                                    {"isResolved": True, "isOutdated": False, "path": "fix.py", "line": 2,
                                     "comments": {"nodes": [{"author": {"login": "rev"}, "body": "resolved one"}]}}])
    world.update(busy)
    st = await eg.check_pr(world.repo, world.item())
    assert (st["pr_state"], st["ci"], st["approved"]) == ("open", "failed", False)
    fb = st["feedback"]
    for text in ("Rename it.", "fix.py:1", "Use a constant.", "Also update docs.", "tests failure: https://ci/1"):
        assert text in fb
    for text in ("resolved one", "coverage", "earlier"):
        assert text not in fb

    world.update(lambda s: s["prs"][0].update(mergeable="CONFLICTING", reviewDecision="APPROVED", latestReviews=[],
                                              threads=[], comments=[], statusCheckRollup=[
                                                  {"__typename": "CheckRun", "name": "t", "status": "IN_PROGRESS"}]))
    st = await eg.check_pr(world.repo, world.item())
    assert (st["pr_state"], st["ci"], st["approved"]) == ("conflict", "pending", True) and "rebase" in st["feedback"]

    world.update(lambda s: s["prs"][0].update(state="MERGED", headRefOid=world.commit))
    assert (await eg.check_pr(world.repo, world.item()))["pr_state"] == "merged"


async def test_check_pr_without_a_pr_says_so(world):
    with pytest.raises(ApiError) as e:
        await eg.check_pr(world.repo, world.item())
    assert e.value.code == "ENG_GH_NO_PR"


# ---------------------------------------------------------------------- ready / merge

def _green(s):
    s["prs"][0]["statusCheckRollup"] = [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                                        {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS"}]


async def test_ready_marks_the_verified_draft_ready_once(world):
    out = await eg.publish(world.repo, world.item())
    assert await eg.ready(world.repo, world.item()) == {**out, "pr_state": "open"}
    assert world.read()["prs"][0]["isDraft"] is False
    assert await eg.ready(world.repo, world.item()) == {**out, "pr_state": "open"}
    assert len(world.calls("pr", "ready")) == 1

    git(world.path, "checkout", "-q", "work")
    other = commit(world.path, "fix.py", "unverified\n", "unverified")
    git(world.path, "checkout", "-q", "main")
    with pytest.raises(ApiError) as e:
        await eg.ready(world.repo, world.item(commit=other))
    assert e.value.code == "ENG_GH_HEAD"


async def test_merge_requires_verified_head_and_passing_ci(world):
    await eg.publish(world.repo, world.item())
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item())
    assert e.value.code == "ENG_GH_CI"
    world.update(_green)
    world.update(lambda s: s["prs"][0].update(latestReviews=[{"author": {"login": "r"}, "state": "CHANGES_REQUESTED", "body": "no"}]))
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item())
    assert e.value.code == "ENG_GH_FEEDBACK"
    world.update(lambda s: s["prs"][0].update(latestReviews=[]))
    git(world.path, "push", "-q", "-f", "origin", f"{world.base}:refs/heads/waw/it-1")  # someone moved the branch
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item())
    assert e.value.code == "ENG_GH_HEAD" and world.calls("pr", "merge") == []


async def test_merge_readies_and_merges_once_under_protections(world):
    await eg.publish(world.repo, world.item())
    world.update(_green)
    world.update(lambda s: s.update(merge_block="the base branch policy prohibits the merge", repo={"squashMergeAllowed": False,
                                                                                                    "mergeCommitAllowed": True}))
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item())
    assert "policy prohibits" in e.value.message and all("--admin" not in c for c in world.calls("pr", "merge"))

    world.update(lambda s: s.update(merge_block=None, lose_merge=True))
    assert await eg.merge(world.repo, world.item()) is None  # the lost answer is reconciled, not replayed
    st = world.read()
    assert st["prs"][0]["state"] == "MERGED" and st["merged_with"] == [[st["prs"][0]["number"], ["--merge"]]]
    merges = world.calls("pr", "merge")
    assert len(merges) == 2 and merges[-1][merges[-1].index("--match-head-commit") + 1] == world.commit

    assert await eg.merge(world.repo, world.item()) is None
    assert len(world.calls("pr", "merge")) == 2


# ---------------------------------------------------------------------- rebase

async def test_rebase_onto_a_moved_base_needs_verification_and_leaves_the_checkout_alone(world):
    git(world.path, "checkout", "-q", "-b", "upstream", world.base)
    moved = commit(world.path, "app.py", "print('b')\n", "base moved")
    git(world.path, "push", "-q", "origin", "upstream:main")
    git(world.path, "checkout", "-q", "main")
    before = (git(world.path, "rev-parse", "HEAD"), git(world.path, "status", "--porcelain"), git(world.path, "worktree", "list"))

    out = await eg.rebase(world.repo, world.item())

    assert out["rebased"] and out["needs_verification"] and not out["conflict"] and out["base_sha"] == moved
    assert git(world.path, "rev-parse", f"{out['commit']}^") == moved
    assert git(world.path, "show", f"{out['commit']}:fix.py") == "fixed = True"
    assert (git(world.path, "rev-parse", "HEAD"), git(world.path, "status", "--porcelain"),
            git(world.path, "worktree", "list")) == before
    assert world.remote_head("waw/it-1") is None  # nothing pushed

    same = await eg.rebase(world.repo, world.item(commit=out["commit"], base_sha=moved))
    assert not same["rebased"] and same["commit"] == out["commit"]


async def test_rebase_reports_conflicts_and_keeps_the_commit(world):
    git(world.path, "checkout", "-q", "-b", "upstream", world.base)
    commit(world.path, "fix.py", "fixed = False\n", "conflicting base change")
    git(world.path, "push", "-q", "origin", "upstream:main")
    git(world.path, "checkout", "-q", "main")

    out = await eg.rebase(world.repo, world.item())

    assert out["conflict"] and out["conflicts"] == ["fix.py"] and out["commit"] == world.commit and not out["rebased"]
    assert "waw-eng-rebase" not in git(world.path, "worktree", "list")
