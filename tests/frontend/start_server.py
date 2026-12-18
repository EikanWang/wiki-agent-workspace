"""Start a backend for browser tests: temp workspace, fake agents, fixed token, port 8799."""
import datetime as _dt
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "backend"))
from conftest import fake_conversation, make_settings, make_workspace  # noqa: E402

import uvicorn  # noqa: E402

from backend.app.main import create_app  # noqa: E402


PREFIX = "waw-e2e-"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reap_stale_runs() -> None:
    """Remove what earlier runs left behind when they were killed (SIGKILL skips the cleanup below): their tmux
    servers (one per run, each on its own socket) and their temp folders. A run still alive (its OWNER pid
    exists) is left alone, so two e2e servers on different ports do not disturb each other."""
    base = Path(tempfile.gettempdir())
    stale = []
    for d in base.glob(PREFIX + "*"):
        if not d.is_dir():
            continue
        try:
            owner = int((d / "OWNER").read_text().strip())
        except (OSError, ValueError):
            owner = 0
        if owner and _pid_alive(owner):
            continue
        stale.append(d)
    stale_set = {str(d) for d in stale}
    tmux = shutil.which("tmux")
    if tmux:
        # find tmux servers by their -f <tmp>/waw-e2e-XXXX/state/tmux.conf argument
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                args = (proc / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            args = [a.decode(errors="replace") for a in args if a]
            if not args or Path(args[0]).name != "tmux" or "-L" not in args or "-f" not in args:
                continue
            conf = args[args.index("-f") + 1] if args.index("-f") + 1 < len(args) else ""
            run_dir = str(Path(conf).parent.parent)
            if not Path(run_dir).name.startswith(PREFIX):
                continue
            if run_dir in stale_set or not Path(run_dir).exists():
                sock = args[args.index("-L") + 1]
                subprocess.run([tmux, "-L", sock, "kill-server"], capture_output=True, timeout=5, check=False)
    for d in stale:
        shutil.rmtree(d, ignore_errors=True)


def add_fake_github(app) -> None:
    """Minimal GitHub OAuth endpoints. The account it signs in as comes from the `fake_gh_user` cookie the test sets
    (default: the allowed `e2e-user`); `fake_gh_cancel=1` simulates clicking Cancel on GitHub."""
    from urllib.parse import urlencode

    from fastapi import Request
    from fastapi.responses import JSONResponse, RedirectResponse
    from starlette.routing import Route

    async def authorize(request: Request):
        q = request.query_params
        if request.cookies.get("fake_gh_cancel") == "1":
            return RedirectResponse(f"{q['redirect_uri']}?{urlencode({'error': 'access_denied', 'state': q['state']})}", status_code=302)
        user = request.cookies.get("fake_gh_user", "e2e-user")
        return RedirectResponse(f"{q['redirect_uri']}?{urlencode({'code': user, 'state': q['state']})}", status_code=302)

    async def new_app(request: Request):  # github.com/settings/apps/new: the user confirms "Create GitHub App"
        import json
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        manifest = json.loads(form["manifest"])
        return RedirectResponse(f"{manifest['redirect_url']}?{urlencode({'code': 'mcode', 'state': request.query_params['state']})}", status_code=302)

    async def conversions(request: Request):
        return JSONResponse({"id": 1, "slug": "wiki-agent-workspace-e2e", "client_id": "e2e-client", "client_secret": "e2e-secret",
                             "owner": {"login": "e2e-user"}, "html_url": "https://github.com/apps/wiki-agent-workspace-e2e"}, status_code=201)

    async def token(request: Request):
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if form.get("client_secret") != "e2e-secret":
            return JSONResponse({"error": "incorrect_client_credentials"})
        return JSONResponse({"access_token": f"tok-{form.get('code')}"})

    async def user(request: Request):
        return JSONResponse({"login": request.headers.get("authorization", "").removeprefix("Bearer tok-")})

    async def g_auth(request: Request):
        q = request.query_params
        email = request.cookies.get("fake_google_user", "e2e@example.com")
        return RedirectResponse(f"{q['redirect_uri']}?{urlencode({'code': email, 'state': q['state']})}", status_code=302)

    async def g_token(request: Request):
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if form.get("client_secret") != "e2e-google-secret":
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        return JSONResponse({"access_token": f"g-{form.get('code')}"})

    async def g_userinfo(request: Request):
        email = request.headers.get("authorization", "").removeprefix("Bearer g-")
        return JSONResponse({"sub": "1", "email": email, "email_verified": True})

    # before the SPA catch-all route
    for r in reversed([Route("/fake-github/settings/apps/new", new_app, methods=["POST"]),
                       Route("/fake-github/app-manifests/mcode/conversions", conversions, methods=["POST"]),
                       Route("/fake-google/auth", g_auth), Route("/fake-google/token", g_token, methods=["POST"]),
                       Route("/fake-google/userinfo", g_userinfo),Route("/fake-github/login/oauth/authorize", authorize), Route("/fake-github/login/oauth/access_token", token, methods=["POST"]),
                       Route("/fake-github/user", user)]):
        app.router.routes.insert(0, r)


def add_ui_state_reset(app) -> None:
    """Every test signs in as the same accounts, whose layout the server keeps (ui_state.py): each test starts from the
    default layout (POST /e2e/reset-ui-state, from the specs' beforeEach)."""
    from fastapi.responses import JSONResponse
    from starlette.routing import Route

    from backend.app.models import KvSetting

    async def reset(request):
        with app.state.ctx.db.write() as s:
            n = s.query(KvSetting).filter(KvSetting.key.like("ui_state:%")).delete(synchronize_session=False)
        return JSONResponse({"removed": n})

    app.router.routes.insert(0, Route("/e2e/reset-ui-state", reset, methods=["POST"]))

    async def forget_pr(request):
        """A PR as on a server that never discussed it (POST /e2e/forget-pr {repo, number}): its discussion page (file and
        document, with their discussions) moves aside under .waw-github/forgotten/, and its repository has no wiki chosen.
        Specs that start from a fresh PR call it, since others on the same server discuss the same fake PRs."""
        from backend.app.models import Document, GithubPrDraft, GithubRepoWiki

        body = await request.json()
        repo, number = body["repo"].lower(), int(body["number"])
        ctx = app.state.ctx
        pages = {f".waw-github/{repo}/{number}.md", f".waw-github/{repo}/issue-{number}.md"}
        moved = 0
        with ctx.db.write() as s:
            for d in s.query(Document).all():
                if d.path.lower() not in pages:
                    continue
                aside = f".waw-github/forgotten/{d.id}-{Path(d.path).name}"
                rt = ctx.workspaces.runtimes.get(d.workspace_id) if ctx.workspaces is not None else None
                if rt is not None and (rt.root / d.path).exists():
                    (rt.root / aside).parent.mkdir(parents=True, exist_ok=True)
                    (rt.root / d.path).rename(rt.root / aside)
                d.path = aside
                moved += 1
            s.query(GithubRepoWiki).filter_by(repo=repo).delete()
            s.query(GithubPrDraft).filter_by(repo=repo, number=number).delete()
        return JSONResponse({"moved": moved})

    app.router.routes.insert(0, Route("/e2e/forget-pr", forget_pr, methods=["POST"]))

    async def studio_store(request):  # the file of a Studio store (status names no path), for specs that damage one
        from backend.app.studio.store import store_path

        return JSONResponse({"path": str(store_path(request.query_params["name"], app.state.ctx.settings.state_dir))})

    app.router.routes.insert(0, Route("/e2e/studio-store", studio_store, methods=["GET"]))

    async def agent_replies(request):  # the answers of the fake opencode's (?provider=codex: codex's) next turns
        replies = await request.json()
        who = "codex" if request.query_params.get("provider") == "codex" else "opencode"
        key = request.query_params.get("key")
        if key is not None:  # ?key=KEY: only for turns whose prompt holds fakereplies.KEY. (fake opencode)
            if who != "opencode" or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
                return JSONResponse({"error": "key: 1-64 of A-Z a-z 0-9 _ -, opencode only"}, status_code=400)
            by = Path(os.environ["FAKE_AGENT_STATE"]) / "opencode_replies_by"
            by.mkdir(exist_ok=True)
            tmp = by / f".{key}.json.tmp"
            tmp.write_text(json.dumps(replies))
            tmp.replace(by / f"{key}.json")  # (whole: a turn reading it meanwhile sees the old list or the new one)
            return JSONResponse({"queued": len(replies)})
        (Path(os.environ["FAKE_AGENT_STATE"]) / f"{who}_replies.json").write_text(json.dumps(replies))
        return JSONResponse({"queued": len(replies)})

    app.router.routes.insert(0, Route("/e2e/agent-replies", agent_replies, methods=["POST"]))

    async def agent_last(request):  # what the fake CLIs were last run with (model, reasoning level, session)
        st = Path(os.environ["FAKE_AGENT_STATE"])
        turns = st / "opencode_turns.jsonl"
        last = json.loads(turns.read_text().splitlines()[-1]) if turns.exists() and turns.read_text().strip() else {}
        read = (lambda f: (st / f).read_text() if (st / f).exists() else None)
        return JSONResponse({"opencode": {"model": last.get("model"), "variant": last.get("variant"), "session": last.get("session"),
                                          "turns": len(turns.read_text().splitlines()) if turns.exists() else 0},
                             "codex": {"model": read("codex_last_model"), "effort": read("codex_last_effort"),
                                       "sandbox": read("codex_last_sandbox")}})

    app.router.routes.insert(0, Route("/e2e/agent-last", agent_last, methods=["GET"]))


def add_test_release(app) -> None:
    """CFG-02: the test-only deterministic handlers (`test.add_one`, `test.add_two`, `test.compare`, `test.result`) are
    registered before the tests start, as the release `test@1` of this server only (the app does not ship it)."""
    from test_workflows_engine4 import counting_registry

    from backend.app.workflows.routes import engine

    engine(app.state.ctx).releases["test@1"] = counting_registry()


def add_fake_review_queue(app) -> None:
    """The GitHub review hub against canned data: the server's gh account is e2e-user (the fake GitHub sign-in)."""
    from backend.app.errors import ApiError

    ctx = app.state.ctx
    ctx.extra["gh_owner"] = lambda: "e2e-user"

    def pr(n, repo, title, *, draft=False, ci="SUCCESS", updated="2026-11-08T00:00:00Z", private=False, adds=10):
        return {"number": n, "title": title, "url": f"https://github.com/{repo}/pull/{n}", "isDraft": draft,
                "createdAt": "2026-10-01T00:00:00Z", "updatedAt": updated, "additions": adds, "deletions": 1, "changedFiles": 1,
                "reviewDecision": "REVIEW_REQUIRED", "author": {"login": "alice"}, "repository": {"nameWithOwner": repo, "isPrivate": private},
                "labels": {"nodes": [{"name": "module: xpu", "color": "0e8a16"}]},
                "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": "e2e-user"}}]},
                "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": ci}}}]}}

    nodes = [pr(101, "pytorch/pytorch", "[xpu] Fix the lazy Level Zero stub", updated="2026-11-09T00:00:00Z"),
             pr(102, "pytorch/pytorch", "Draft: refactor allocator", draft=True),
             pr(103, "pytorch/pytorch", "Add XPU event timing", ci="FAILURE", adds=500),
             pr(201, "intel/torch-xpu-ops", "Speed up GEMM tiling"),
             None]  # a PR in an organization that requires SAML SSO
    meta = pr(104, "pytorch/pytorch", "[inductor] XPU codegen fix", updated="2026-11-07T00:00:00Z")
    meta["timelineItems"] = {"nodes": [{"actor": {"login": "metadev", "company": "Meta", "email": ""},
                                        "requestedReviewer": {"__typename": "User", "login": "e2e-user"}}]}  # a priority request
    me, bob = {"__typename": "User", "login": "e2e-user"}, {"__typename": "User", "login": "bob"}
    meta["comments"] = {"nodes": [{"createdAt": "2026-11-05T00:00:00Z", "author": me}, {"createdAt": "2026-11-06T00:00:00Z", "author": bob}]}  # news since yours
    nodes.insert(3, meta)
    # quiet: carol's later comment is not addressed to you
    nodes[nodes.index(next(n for n in nodes if n and n["number"] == 201))]["comments"] = {"nodes": [
        {"createdAt": "2026-11-05T00:00:00Z", "author": me}, {"createdAt": "2026-11-06T00:00:00Z", "author": {"__typename": "User", "login": "carol"}}]}
    talk = {  # the texts of those comments (read to tell whether they address you)
        104: [("e2e-user", "Does this need a test for the XPU path?", "2026-11-05T00:00:00Z"),
              ("bob", "@e2e-user I added one, could you take another look?", "2026-11-06T00:00:00Z")],
        201: [("e2e-user", "Nice speed-up.", "2026-11-05T00:00:00Z"), ("carol", "Benchmarks on PVC look good too.", "2026-11-06T00:00:00Z")]}
    done = pr(106, "pytorch/pytorch", "Already approved, nothing new")  # left out of the list until "approved" is ticked
    done.update({"headRefOid": "h106", "mine": {"nodes": [{"state": "APPROVED", "submittedAt": "2026-11-05T00:00:00Z", "commit": {"oid": "h106"}}]},
                 "comments": {"nodes": [{"createdAt": "2026-11-06T00:00:00Z", "author": {"__typename": "User", "login": "pytorchmergebot"}}]}})
    nodes.insert(4, done)
    # Copilot's review left an unresolved must-fix ([P1]) comment: the PR waits for its author, apart from the categories
    blocked = pr(107, "pytorch/pytorch", "Fuse the XPU softmax kernels", updated="2026-11-08T12:00:00Z")
    blocked["copilot"] = {"totalCount": 1}
    nodes.insert(5, blocked)
    copilot_bot = {"__typename": "Bot", "login": "copilot-pull-request-reviewer"}
    copilot_threads = [  # PR #107's review threads (the queue's follow-up query and its tab read the same)
        {"id": "PRRT_cp1", "isResolved": False, "isOutdated": False, "path": "aten/xpu/softmax.cpp", "line": 12, "originalLine": 12,
         "startLine": None, "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "LINE", "resolvedBy": None,
         "comments": {"totalCount": 1, "nodes": [{"databaseId": 591, "author": copilot_bot, "createdAt": "2026-11-08T12:00:00Z", "diffHunk": None,
                                                   "body": "[P1] The reduction reads past the end of the row when the width is not a multiple of 16.",
                                                   "url": "https://github.com/pytorch/pytorch/pull/107#discussion_r591"}]}},
        {"id": "PRRT_cp2", "isResolved": False, "isOutdated": False, "path": "aten/xpu/softmax.cpp", "line": 30, "originalLine": 30,
         "startLine": None, "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "LINE", "resolvedBy": None,
         "comments": {"totalCount": 1, "nodes": [{"databaseId": 592, "author": copilot_bot, "createdAt": "2026-11-08T12:00:00Z", "diffHunk": None,
                                                   "body": "[P2] Consider a test for half precision.", "url": "https://github.com/pytorch/pytorch/pull/107#discussion_r592"}]}}]
    auto_pr = pr(108, "pytorch/pytorch", "Tune the XPU reduction kernels", updated="2026-11-09T06:00:00Z")  # in the list while a test asks for it
    watched = [pr(301, "pytorch/ao", "int4 weight-only quant on XPU")]  # open PRs of a watched repository

    issue = {"number": 555, "title": "XPU OOM on large batch", "url": "https://github.com/pytorch/pytorch/issues/555", "body": "Crashes with **OOM**.",
             "state": "OPEN", "stateReason": None, "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-01T00:00:00Z", "author": {"login": "carol"},
             "labels": {"nodes": []}, "assignees": {"nodes": [{"login": "alice"}]},
             "comments": {"totalCount": 1, "nodes": [{"databaseId": 6001, "author": {"login": "dan"}, "body": "Same here.", "createdAt": "2026-11-02T00:00:00Z", "url": None}]}}
    posted: list = []  # what "GitHub" received (inspected by tests via /fake-github/posted)
    state = {
        "approval": True,  # #101's head has a workflow run waiting for a maintainer's approval (until approved)
        "titles": {},  # PR number -> a new title on "GitHub" (the PR changed while the app had it cached)
        "heads": {},  # PR number -> its head commit (default "abc"; #102 has the evidence repository's commits)
        "evidence": None,  # the acceptance repository (tests/acceptance/evidence_repo.py) once seeded
        "ev_slow": {},  # path -> seconds a contents fetch of it takes ("GitHub" is slow for it)
        "ev_fail": False,  # contents fetches of the evidence repository fail (then recover: retry)
        "viewed": {},
        "threads": [{"id": "PRRT_bob", "isResolved": False, "isOutdated": False, "path": "c10/xpu/stub.cpp", "line": 11, "originalLine": 11,
                     "startLine": None, "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "LINE", "resolvedBy": None,
                     "comments": {"totalCount": 1, "nodes": [{"databaseId": 501, "author": {"login": "bob"}, "body": "Is `ok` ever false?",
                                                               "createdAt": "2026-11-08T00:00:00Z", "url": "https://github.com/x/1", "diffHunk": "@@ -10,3 +10,4 @@\n+  if (ok)"}]}},
                    {"id": "PRRT_file", "isResolved": False, "isOutdated": False, "path": "docs/xpu.md", "line": None, "originalLine": None,
                     "startLine": None, "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "FILE", "resolvedBy": None,
                     "comments": {"totalCount": 1, "nodes": [{"databaseId": 502, "author": {"login": "carol"}, "body": "Move these notes to the wiki?",
                                                               "createdAt": "2026-11-08T01:00:00Z", "url": None, "diffHunk": None}]}}],
        "reviews": [{"databaseId": 701, "author": {"login": "bob"}, "state": "CHANGES_REQUESTED", "body": "Please add a test.",
                     "submittedAt": "2026-11-08T02:00:00Z", "url": None, "comments": {"totalCount": 1, "nodes": [
                         {"databaseId": 501, "path": "c10/xpu/stub.cpp", "line": 11, "originalLine": 11, "body": "Is `ok` ever false?",
                          "diffHunk": "@@ -10,3 +10,4 @@\n+  if (ok)", "outdated": False, "url": None, "replyTo": None}]}},
                    # a reply to bob's line comment: GitHub makes it a review of its own; shown inside bob's thread
                    {"databaseId": 702, "author": {"login": "alice"}, "state": "COMMENTED", "body": "", "submittedAt": "2026-11-08T03:00:00Z", "url": None,
                     "comments": {"totalCount": 1, "nodes": [{"databaseId": 503, "author": {"login": "alice"}, "createdAt": "2026-11-08T03:00:00Z",
                                                              "path": "c10/xpu/stub.cpp", "line": 11, "originalLine": 11, "body": "Only without a driver.",
                                                              "diffHunk": "@@ -10,3 +10,4 @@\n+  if (ok)", "outdated": False, "url": None, "replyTo": {"databaseId": 501}}]}}],
        "comments": [{"databaseId": 801, "author": {"__typename": "Bot", "login": "pytorch-bot"}, "body": "<!-- drci -->\n<details><summary>CI started</summary>2 jobs</details>", "createdAt": "2026-11-07T00:00:00Z", "url": None}],
    }

    def who(login, bot=False):
        return {"__typename": "Bot" if bot else "User", "login": login, "avatarUrl": None}

    def commit(sha, msg, at, ci="SUCCESS", login="alice"):
        return {"__typename": "PullRequestCommit", "commit": {"oid": sha * 5 + sha[:5], "abbreviatedOid": sha[:7], "messageHeadline": msg, "committedDate": at,
                                                             "url": None, "statusCheckRollup": {"state": ci}, "author": {"name": login, "avatarUrl": None, "user": {"login": login}}}}

    def event(kind, at, actor="alice", bot=False, **kw):
        return {"__typename": kind, "createdAt": at, "actor": who(actor, bot), **kw}
    # the rest of a PR's timeline on GitHub's Conversation tab (as on a PyTorch PR): commits, a force push, labels, a
    # review request, a cross-reference, a rename, an assignment; and its side column
    timeline = {
        "events": [commit("aaaaaaa", "Lazy-load the Level Zero stub", "2026-11-06T00:00:00Z"),
                   commit("bbbbbbb", "Add a null check", "2026-11-06T00:10:00Z", ci="FAILURE"),
                   event("RenamedTitleEvent", "2026-11-06T00:20:00Z", previousTitle="Fix the lazy stub", currentTitle="[xpu] Fix the lazy Level Zero stub"),
                   event("ReviewRequestedEvent", "2026-11-06T01:00:00Z", requestedReviewer={"__typename": "User", "login": "bob"}),
                   event("ReviewRequestedEvent", "2026-11-06T01:00:01Z", requestedReviewer={"__typename": "User", "login": "e2e-user"}),
                   event("LabeledEvent", "2026-11-06T01:01:00Z", "pytorch-bot", True, label={"name": "module: xpu", "color": "0e8a16"}),
                   event("LabeledEvent", "2026-11-06T01:01:01Z", "pytorch-bot", True, label={"name": "open source", "color": "ededed"}),
                   event("UnlabeledEvent", "2026-11-06T01:01:02Z", "pytorch-bot", True, label={"name": "in progress", "color": "FF8400"}),
                   event("AssignedEvent", "2026-11-06T02:00:00Z", "metadev", assignee={"__typename": "User", "login": "alice"}),
                   event("HeadRefForcePushedEvent", "2026-11-07T12:00:00Z", beforeCommit={"abbreviatedOid": "bbbbbbb", "url": None},
                         afterCommit={"abbreviatedOid": "abc1234", "url": None}, ref={"name": "fix-101"}),
                   event("CrossReferencedEvent", "2026-11-08T05:00:00Z", "carol", willCloseTarget=False, isCrossRepository=True,
                         source={"__typename": "PullRequest", "number": 201, "title": "Speed up GEMM tiling", "url": "https://github.com/intel/torch-xpu-ops/pull/201",
                                 "state": "OPEN", "isDraft": False, "repository": {"nameWithOwner": "intel/torch-xpu-ops"}})],
        "assignees": [{"login": "alice", "avatarUrl": None}], "milestone": {"title": "2.10.0", "url": "https://github.com/pytorch/pytorch/milestone/1"},
        "closing": [{"number": 555, "title": "XPU OOM on large batch", "url": "https://github.com/pytorch/pytorch/issues/555", "state": "OPEN",
                     "repository": {"nameWithOwner": "pytorch/pytorch"}}],
        "participants": [{"login": u, "avatarUrl": None} for u in ("alice", "bob", "carol", "pytorch-bot", "e2e-user")]}
    # PR #104: a long timeline (rebases and merge attempts): its middle is hidden until "Load more…"
    long_events = []
    for i in range(80):
        long_events.append(commit(f"{i:07x}", f"Step {i} of the codegen fix", f"2026-11-0{1 + i // 24}T{i % 24:02d}:00:00Z", login="alice"))
        long_events.append({"__typename": "IssueComment", "id": f"IC_l{i}", "databaseId": 3000 + i, "author": who("pytorchmergebot", True), "authorAssociation": "MEMBER",
                            "body": f"Successfully rebased (step {i})", "createdAt": f"2026-11-0{1 + i // 24}T{i % 24:02d}:30:00Z", "url": None})
    long_timeline = {"reviews": [], "comments": [], "pending": [], "events": long_events}
    keys = {"MarkViewed": "markFileAsViewed", "MarkUnviewed": "unmarkFileAsViewed", "Resolve": "resolveReviewThread", "Unresolve": "unresolveReviewThread",
            "AddReview": "addPullRequestReview", "AddThread": "addPullRequestReviewThread", "Submit": "submitPullRequestReview", "DeleteReview": "deletePullRequestReview",
            "MarkReady": "markPullRequestReadyForReview", "ToDraft": "convertPullRequestToDraft"}

    repo_labels = [{"name": "module: xpu", "color": "0e8a16", "description": "Intel GPU"}, {"name": "open source", "color": "ededed", "description": None},
                   {"name": "topic: not user facing", "color": "d4c5f9", "description": "No release note"}]

    def graphql(query, variables):
        q = query.lstrip()
        if q.startswith("mutation"):
            name = q.split()[1].split("(")[0]
            posted.append({"mutation": name, "variables": variables})
            if name in ("MarkViewed", "MarkUnviewed"):
                state["viewed"][variables["path"]] = "VIEWED" if name == "MarkViewed" else "UNVIEWED"
            if name in ("Resolve", "Unresolve"):
                for t in state["threads"]:
                    if t["id"] == variables["id"]:
                        t["isResolved"] = name == "Resolve"
                        t["resolvedBy"] = {"login": "e2e-user"} if name == "Resolve" else None
            res = {"AddReview": {"pullRequestReview": {"id": "PRR_e2e"}},
                   "Submit": {"pullRequestReview": {"url": "https://github.com/pytorch/pytorch/pull/101#pullrequestreview-9001"}},
                   "Resolve": {"thread": {"id": variables.get("id"), "isResolved": True}},
                   "Unresolve": {"thread": {"id": variables.get("id"), "isResolved": False}}}.get(name, {"clientMutationId": None, "thread": {"id": "T"}})
            return {keys[name]: res}
        if "socialAccounts" in query:  # AI Radar · People: finding a person's other profiles
            return {"user": {"login": variables["login"], "name": "Grace Hopper", "bio": "Compilers.", "company": None, "location": "Arlington",
                             "websiteUrl": "https://grace.example", "twitterUsername": "grace_h", "url": f"https://github.com/{variables['login']}",
                             "socialAccounts": {"nodes": [{"provider": "BLUESKY", "url": "https://bsky.app/profile/grace.bsky.social"}]}}}
        if "user(login:" in query:  # AI Radar · People: a person's public GitHub activity
            import datetime as _dt

            at = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=1)).isoformat()
            return {"user": {"login": variables["login"], "repositories": {"nodes": [
                {"nameWithOwner": f"{variables['login']}/engine", "url": f"https://github.com/{variables['login']}/engine", "description": "An analytical engine",
                 "createdAt": at, "stargazerCount": 7, "isFork": False}]}, "pushed": {"nodes": []},
                "pullRequests": {"nodes": [{"title": "Faster loops", "url": "https://github.com/big/proj/pull/7", "createdAt": at, "state": "OPEN",
                                            "repository": {"nameWithOwner": "big/proj", "isPrivate": False}}]},
                "issues": {"nodes": []}, "starredRepositories": {"edges": []}}}
        if "query PrFiles" in query:
            return {"repository": {"pullRequest": {"files": {"pageInfo": {"hasNextPage": False},
                    "nodes": [{"path": p, "viewerViewedState": state["viewed"].get(p, "UNVIEWED")} for p in ("c10/xpu/stub.cpp", "docs/xpu.md")]}}}}
        if "query PrThreads" in query:
            threads = copilot_threads if int(variables["number"]) == 107 else state["threads"]
            return {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": threads}}}}
        if "query CopilotThreads" in query:
            return {"repository": {f"p{n}": {"reviewThreads": {"nodes": copilot_threads if n == 107 else []}}
                                   for n in map(int, re.findall(r"pullRequest\(number: (\d+)\)", query))}}
        if "query PrConversation" in query or "query PrTimeline" in query:
            conv = long_timeline if int(variables["number"]) == 104 else {"reviews": state["reviews"], "comments": state["comments"], "pending": [], **timeline}
            return fake_conversation(conv, query, variables)
        if "query Issue" in query:
            return {"repository": {"nameWithOwner": "pytorch/pytorch", "issue": issue if int(variables["number"]) == 555 else None}}
        if "query AddressedToYou" in query:
            user = lambda login: {"__typename": "User", "login": login}  # noqa: E731
            return {"repository": {f"p{n}": {"comments": {"nodes": [{"author": user(a), "body": b, "createdAt": at} for a, b, at in talk.get(n, [])]},
                                             "reviews": {"nodes": []}, "reviewThreads": {"nodes": []}}
                                   for n in map(int, re.findall(r"pullRequest\(number: (\d+)\)", query))}}
        if "query ReviewerCandidates" in query:
            people = [{"login": "ezyang", "name": "Edward Z. Yang"}, {"login": "albanD", "name": "Alban D"}]
            return {"repository": {"pullRequest": {"suggestedReviewers": [{"isAuthor": False, "isCommenter": False, "reviewer": people[0]}]},
                                   "assignableUsers": {"nodes": [u for u in people if variables["q"].lower() in (u["login"] + u["name"]).lower()]}}}
        if "query AssigneeCandidates" in query:
            people = [{"login": "albanD", "name": "Alban D"}, {"login": "alice", "name": "Alice A."}, {"login": "nobody", "name": "Not Assignable"}]
            return {"repository": {"assignableUsers": {"nodes": [u for u in people if variables["q"].lower() in (u["login"] + u["name"]).lower()]}}}
        if "query LabelCandidates" in query:
            return {"repository": {"labels": {"nodes": [lb for lb in repo_labels if variables["q"].lower() in lb["name"].lower()]}}}
        if "query Mentionable" in query:
            people = [{"login": "albanD", "name": "Alban D"}, {"login": "alice", "name": "Alice A."}, {"login": "ezyang", "name": "Edward Z. Yang"}]
            return {"repository": {"mentionableUsers": {"nodes": [u for u in people if variables["q"].lower() in (u["login"] + u["name"]).lower()]}}}
        if "query PrPeople" in query:
            alice = {"login": "alice", "name": "Alice A.", "company": "@intel", "location": "Shanghai", "bio": None, "websiteUrl": None,
                     "twitterUsername": None, "url": "https://github.com/alice", "avatarUrl": None, "createdAt": "2015-01-01T00:00:00Z",
                     "organizations": {"nodes": [{"login": "intel", "name": "Intel"}]}, "followers": {"totalCount": 7}}
            return {"repository": {"pullRequest": {"author": alice, "commits": {"totalCount": 2, "nodes": [
                {"commit": {"authors": {"nodes": [{"name": "Alice A.", "email": "alice@intel.com", "user": alice},
                                                  {"name": "Dan Helper", "email": "dan@example.org", "user": None}]}}},
                {"commit": {"authors": {"nodes": [{"name": "Alice A.", "email": "alice@intel.com", "user": alice}]}}}]}}}}
        if "query MonitorItems" in query:  # Reviews → Monitors: a rule's search ("later" adds one created just now)
            q = variables["q"]
            lab = {"nodes": [{"name": "module: xpu", "color": "1d76db"}]}
            items = [{"__typename": "PullRequest", "number": 101, "title": "Monitored pull request", "url": "https://github.com/pytorch/pytorch/pull/101",
                      "state": "OPEN", "isDraft": False, "createdAt": "2026-01-01T00:00:00Z", "updatedAt": "2026-01-02T00:00:00Z", "author": {"login": "alice"},
                      "repository": {"nameWithOwner": "pytorch/pytorch"}, "labels": lab, "comments": {"totalCount": 2}},
                     {"__typename": "Issue", "number": 555, "title": "Monitored issue", "url": "https://github.com/pytorch/pytorch/issues/555",
                      "state": "OPEN", "createdAt": "2026-01-01T00:00:00Z", "updatedAt": "2026-01-03T00:00:00Z", "author": {"login": "bob"},
                      "repository": {"nameWithOwner": "pytorch/pytorch"}, "labels": lab, "comments": {"totalCount": 0}}]
            if "is:issue" in q:
                items = items[1:]
            if "later" in q:
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                items.insert(0, {**items[-1], "number": 556, "title": "Brand new issue", "createdAt": now, "updatedAt": now})
            return {"search": {"issueCount": len(items), "nodes": items}}
        if "query InsightsItems" in query:  # Repo Insights: issues / PRs active in a period
            q = variables["q"]
            day = re.search(r"updated:>=(\S+)", q).group(1)
            items = [] if ("label:" in q or "in:title" in q or "repo:pytorch/rfcs" in q) else [
                {"__typename": "Issue", "number": 777, "title": "XPU kernel crash", "url": "https://github.com/pytorch/pytorch/issues/777",
                 "body": "crash", "state": "OPEN", "createdAt": f"{day}T03:00:00Z", "updatedAt": f"{day}T04:00:00Z", "author": {"login": "alice", "company": None},
                 "labels": {"nodes": []}, "assignees": {"nodes": []}, "comments": {"nodes": []}}]
            return {"search": {"issueCount": len(items), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": items}}
        if "query PrDetail" in query:
            n = int(variables["number"])
            src = next((x for x in nodes if x and x["number"] == n), None)
            if src is None:  # not a pull request (e.g. issue #555)
                return {"repository": {"nameWithOwner": "pytorch/pytorch", "isPrivate": False, "pullRequest": None}}
            src = {**src, **({"title": state["titles"][n]} if n in state["titles"] else {})}  # (renamed by a test)
            return {"repository": {"nameWithOwner": src["repository"]["nameWithOwner"], "isPrivate": False, "mergeCommitAllowed": True, "squashMergeAllowed": True,
                                   "rebaseMergeAllowed": False, "viewerDefaultMergeMethod": "SQUASH", "pullRequest": {
                **src, "id": f"PR_e2e{n}", "body": "This PR **fixes** the lazy stub.\n\n- adds a check\n\nFollows #103 (see `#999` in code), fixes #555. cc @bob, not mail@example.com"
                + (" prio-hint:P0" if n == 201 else ""),  # (the fake agent's priority decision for #201)
               "state": "OPEN", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN" if n == 201 else "BLOCKED", "allCommits": {"totalCount": 2},
                "authorAssociation": "CONTRIBUTOR", "author": {"__typename": "User", "login": "alice", "avatarUrl": None},
                "baseRefName": "main", "headRefName": f"fix-{n}",
                "latestReviews": {"nodes": [{"author": {"login": "bob"}, "state": "CHANGES_REQUESTED", "submittedAt": "2026-11-08T00:00:00Z", "url": "u"}]},
                "commits": {"nodes": [{"commit": {"oid": state["heads"].get(n, "abc"), "statusCheckRollup": {"state": "FAILURE", "contexts": {"nodes": [
                    {"__typename": "CheckRun", "name": "xpu-test", "conclusion": "FAILURE", "status": "COMPLETED", "detailsUrl": None,
                     "startedAt": "2026-11-08T00:00:00Z", "completedAt": "2026-11-08T00:03:00Z",
                     "checkSuite": {"app": {"slug": "github-actions", "logoUrl": None}, "workflowRun": {"event": "pull_request", "workflow": {"name": "pull"}}}},
                    {"__typename": "CheckRun", "name": "lint", "conclusion": "SUCCESS", "status": "COMPLETED", "detailsUrl": None,
                     "startedAt": "2026-11-08T00:00:00Z", "completedAt": "2026-11-08T00:00:42Z"},
                    {"__typename": "CheckRun", "name": "docs-build", "conclusion": "SKIPPED", "status": "COMPLETED", "detailsUrl": None}]}}}}]}}}}
        if "query GithubSearch" in query:  # the search box of Reviews and PR Development: pull requests and issues
            q = variables["q"]
            found = ([] if "is:issue" in q else nodes) + ([] if "is:pr" in q else [
                {"__typename": "Issue", **{k: issue[k] for k in ("number", "title", "url", "state", "createdAt", "updatedAt", "author", "assignees")},
                 "repository": {"nameWithOwner": "pytorch/pytorch", "isPrivate": False},
                 "labels": {"nodes": [{"name": "module: xpu", "color": "1d76db"}]}, "replies": {"totalCount": 1}}])
            return {"rateLimit": {"remaining": 4999}, "search": {"issueCount": len(found), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": found}}
        if "repo:" in variables.get("q", ""):
            return {"search": {"issueCount": 1, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": watched if "repo:pytorch/ao" in variables["q"] else []}}
        return {"rateLimit": {"remaining": 4999}, "search": {"issueCount": len(nodes), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes},
                "_errors": [{"type": "FORBIDDEN", "message": "Resource protected by organization SAML enforcement."}]}

    ctx.extra["gh_graphql"] = graphql

    def rest(method, path, body=None):
        if method == "GET" and "/check-runs" in path:  # the head commit's checks: one failing GitHub Actions job
            return [{"total_count": 2, "check_runs": [
                {"id": 4242, "name": "xpu-test", "conclusion": "failure", "html_url": "https://github.com/pytorch/pytorch/actions/runs/1/job/4242", "app": {"slug": "github-actions"}},
                {"id": 4243, "name": "lint", "conclusion": "success", "html_url": None, "app": {"slug": "github-actions"}}]}]
        if method == "GET" and "status=action_required" in path:  # runs held for a maintainer's approval (#101's head)
            held = state["approval"] and path.startswith("repos/pytorch/pytorch/") and "head_sha=abc&" in path
            return [{"workflow_runs": [{"id": 950, "name": "pull", "status": "action_required", "conclusion": None, "html_url": None}] if held else []}]
        if method == "POST" and re.search(r"/actions/runs/950/approve$", path):
            posted.append({"method": method, "path": path, "body": body})
            state["approval"] = False
            return {}
        if method == "PUT" and path.endswith("/merge"):
            posted.append({"method": method, "path": path, "body": body})
            return {"merged": True, "sha": "m" * 40, "message": "Pull Request successfully merged"}
        if method == "GET" and "/actions/runs?head_sha=" in path:
            return [{"workflow_runs": [{"id": 900, "name": "pull", "status": "completed", "conclusion": "failure", "html_url": None, "run_number": 1, "run_attempt": 1, "event": "pull_request"},
                                       {"id": 901, "name": "lint", "status": "in_progress", "conclusion": None, "html_url": None, "run_number": 1, "run_attempt": 1, "event": "pull_request"}]}]
        if method == "GET" and "/actions/workflows?" in path:
            return [{"workflows": [{"id": 77, "name": "trunk", "path": ".github/workflows/trunk.yml", "state": "active"}]}]
        m = re.match(r"repos/pytorch/pytorch/labels/(.+)$", path) if method == "GET" else None
        if m:  # one label of the repository (checked before it is added)
            from urllib.parse import unquote

            lb = next((x for x in repo_labels if x["name"] == unquote(m.group(1))), None)
            if lb is None:
                raise ApiError(502, "GH_ERROR", "GitHub refused: Not Found")
            return lb
        m = re.match(r"repos/pytorch/pytorch/issues/101/(assignees|labels)(?:/(.+))?$", path) if method in ("POST", "DELETE") else None
        if m:  # the side column's ⚙ menus (PR #101)
            from urllib.parse import unquote

            posted.append({"method": method, "path": path, "body": body})
            pr101 = next(x for x in nodes if x and x["number"] == 101)
            if m.group(1) == "assignees":
                cur = timeline["assignees"]
                if method == "POST":
                    cur += [{"login": x, "avatarUrl": None} for x in body["assignees"] if x != "nobody"]
                else:
                    cur[:] = [a for a in cur if a["login"] not in body["assignees"]]
                return {"assignees": [{"login": a["login"]} for a in cur]}
            labs = pr101["labels"]["nodes"]
            if method == "POST":
                labs += [x for x in repo_labels if x["name"] in body["labels"] and not any(lb["name"] == x["name"] for lb in labs)]  # (ciflow/*: recorded only)
            else:
                labs[:] = [lb for lb in labs if lb["name"] != unquote(m.group(2))]
            return [{"name": lb["name"]} for lb in labs]
        if method == "GET" and "/labels?" in path:
            return [{"name": "ciflow/trunk"}, {"name": "ciflow/xpu"}, {"name": "module: xpu"}]
        if "/actions/" in path or re.search(r"/issues/\d+/labels", path):  # CI triggers (recorded)
            posted.append({"method": method, "path": path, "body": body})
            return {}
        if path.endswith("/requested_reviewers"):
            posted.append({"method": method, "path": path, "body": body})
            return {}
        m = re.match(r"repos/pytorch/pytorch/contents/([^?]+)\?ref=([0-9a-f]{40})$", path) if method == "GET" and state["evidence"] else None
        if m:  # a file of the evidence repository at a commit (PR #102's evidence)
            import base64 as _b
            import time as _t
            from urllib.parse import unquote

            fpath = unquote(m.group(1))
            _t.sleep(state["ev_slow"].get(fpath, 0))
            if state["ev_fail"]:
                raise ApiError(502, "GH_ERROR", "gh: connection reset")
            if m.group(2) == "e" * 40:
                raise ApiError(502, "GH_ERROR", "gh: Resource not accessible by integration (HTTP 403)")
            p = subprocess.run(["git", "-C", state["evidence"]["path"], "show", f"{m.group(2)}:{fpath}"], capture_output=True, text=True)
            if p.returncode != 0:
                raise ApiError(404, "GH_ERROR", "Not Found (HTTP 404)")
            return {"size": len(p.stdout), "sha": "blob", "content": _b.b64encode(p.stdout.encode()).decode()}
        if method == "GET" and "/contents/c10/xpu/stub.cpp?ref=" in path:  # the file at the head: 40 lines around the hunk
            import base64 as _b

            body_lines = [f"// line {n}" for n in range(1, 41)]
            body_lines[9:13] = ["  load();", "  if (ok)", "    call();", " }"]
            body_lines[2] = "static void load() {"  # where `load` is defined (go to definition)
            text = "\n".join(body_lines) + "\n"
            return {"size": len(text), "sha": "blob1", "content": _b.b64encode(text.encode()).decode()}
        m_lost = re.match(r"repos/acme/(lost2?)/issues(\?|$)", path)
        if m_lost:  # the To-do list's issues whose answer is lost: acme/lost made it, acme/lost2 did not
            box = state.setdefault("lost", {"lost": [], "lost2": [], "posts": {}})
            key = m_lost.group(1)
            if method == "GET":
                return list(reversed(box[key]))
            tk = (key, body["title"])  # the first time a title is sent there, its answer is lost
            box["posts"][tk] = box["posts"].get(tk, 0) + 1
            n = 60 + len(box["lost"]) + len(box["lost2"])
            made = {"html_url": f"https://github.com/acme/{key}/issues/{n}", "number": n, "title": body["title"], "user": {"login": "e2e-user"},
                    "created_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "assignees": []}
            posted.append({"method": method, "path": path, "body": body})
            if box["posts"][tk] == 1:
                if key == "lost":
                    box[key].append(made)
                raise ApiError(502, "GH_UNCERTAIN", "GitHub did not answer clearly whether 'POST' was done; check on GitHub before trying again")
            box[key].append(made)
            return made
        if method == "GET" and path.startswith("users/"):  # a contributor's public profile (not a change: not recorded)
            return {"email": "alice@example.com", "blog": "alice.dev", "hireable": None, "twitter_username": None, "public_repos": 3, "type": "User"}
        posted.append({"method": method, "path": path, "body": body})
        if path.endswith("/replies"):
            cid = int(path.split("/")[-2])
            for t in state["threads"]:
                if t["comments"]["nodes"][0]["databaseId"] == cid:
                    t["comments"]["nodes"].append({"databaseId": 900 + len(posted), "author": {"login": "e2e-user"}, "body": body["body"],
                                                   "createdAt": "2026-11-09T00:00:00Z", "url": None, "diffHunk": None})
                    t["comments"]["totalCount"] += 1
            return {"id": 900 + len(posted), "body": body["body"], "user": {"login": "e2e-user"}}
        if path.endswith("/issues/101/comments"):
            state["comments"].append({"databaseId": 950 + len(posted), "author": {"login": "e2e-user"}, "body": body["body"], "createdAt": "2026-11-09T01:00:00Z", "url": None})
            return {"id": 950 + len(posted), "body": body["body"], "user": {"login": "e2e-user"}}
        if method == "PATCH" and re.search(r"/(pulls|issues)/\d+$", path):  # close / reopen
            if "/issues/555" in path:
                issue["state"] = body["state"].upper()
                issue["stateReason"] = (body.get("state_reason") or "").upper() or None
            return {"state": body["state"], "state_reason": body.get("state_reason")}
        if method == "POST" and path.endswith("/issues/555/comments"):
            issue["comments"]["nodes"].append({"databaseId": 7000 + len(posted), "author": {"login": "e2e-user"}, "body": body["body"], "createdAt": "2026-11-10T00:00:00Z", "url": None})
            return {"id": 7000 + len(posted)}
        if method == "POST" and path == "repos/acme/todos/issues":  # the To-do list's "Create issue" (slow: a second click meanwhile is refused)
            import time as _tt

            _tt.sleep(0.8)
            n = 40 + len(posted)
            return {"html_url": f"https://github.com/acme/todos/issues/{n}", "number": n, "assignees": [{"login": a} for a in body.get("assignees") or [] if a == "e2e-user"]}
        raise AssertionError(path)

    ctx.extra["gh_rest"] = rest
    ctx.extra["gh_job_log"] = lambda o, r, jid: ("2026-11-09T10:00:00.0000000Z collecting tests\n" * 20 + "2026-11-09T10:00:01.0000000Z E   AssertionError: XPU result differs from CPU\n"
                                                 "2026-11-09T10:00:01.0000000Z ##[error]Process completed with exit code 1.\n")

    from fastapi.responses import JSONResponse as _J
    from starlette.routing import Route as _R

    async def show_posted(request):
        return _J(posted)

    app.router.routes.insert(0, _R("/fake-github/posted", show_posted))

    async def set_rate(request):  # the GitHub quota as the limiter sees it: ?remaining=0 (used up) / ?remaining=5000
        import time as _t

        from backend.app import gh_limits

        n = int(request.query_params.get("remaining", "5000"))
        L = gh_limits.LIMITER
        L.buckets[L.key("graphql")] = gh_limits.Bucket(5000, n, 5000 - n, _t.time() + 1800, _t.time() + 10**6, "headers")
        L.checked = _t.time() + 10**6
        return _J(L.state()["state"])

    app.router.routes.insert(0, _R("/fake-github/rate", set_rate))

    async def todo_sources(request):  # POST: two Repo Insights reports of pytorch/pytorch and an earlier weekly AI Radar digest, with new things; DELETE: gone
        from backend.app.insights import pipeline as _ipl
        from backend.app.radar import store as _rstore
        from backend.app.radar import settings as _rst

        wk = _rst.data_dir(ctx) / "digests" / "weekly"
        if request.method == "DELETE":
            for rid in ("e2e-todo-a", "e2e-todo-b"):
                _ipl.delete_report(ctx, "pytorch/pytorch", rid)
            for ext in (".md", ".json"):
                (wk / f"2026-11-02{ext}").unlink(missing_ok=True)
            return _J({"ok": True})
        for rid, label, text in (("e2e-todo-a", "Todo week A", "# Report A\n\n## Highlights\n\n- 🆕 **Tensor maps** landed.\n- Other work.\n\n"
                                  "## 🆕 What's new\n\n- 🆕 **Tensor maps** (new API): seen in report A.\n"),
                                 ("e2e-todo-b", "Todo week B", "## Changes\n\n- 🆕 **Graph capture** (new feature): seen in report B.\n")):
            _ipl._meta_write(ctx, {"id": rid, "repo": "pytorch/pytorch", "since": "2026-11-02", "until": "2026-11-08", "label": label, "kind": "dates",
                                   "sources": {"issues": True}, "focus": "", "preset": None, "status": "done", "created_at": "2026-11-09T00:00:00+00:00"})
            (_ipl._reports_dir(ctx, "pytorch/pytorch") / f"{rid}.md").write_text(text, encoding="utf-8")
        _rstore.save_digest(ctx, "weekly", "2026-11-02", "# AI Radar — week of 2026-11-02\n\n## 🆕 What's new\n\n- 🆕 **Sparse attention** (new technique): a weekly thing.\n"
                            "- 🆕 **Diffusion LMs** (new idea): another one.\n", {"items": 2, "topics": []})
        return _J({"ok": True})

    app.router.routes.insert(0, _R("/e2e/todo-sources", todo_sources, methods=["POST", "DELETE"]))
    # who maintains pytorch/pytorch (its governance page): metadev is a core maintainer
    ctx.extra["maintainer_files"] = {"pytorch/pytorch": {"docs/source/community/persons_of_interest.md":
                                     "## Core Maintainers\n\n- Meta Dev ([metadev](https://github.com/metadev))\n"}}
    ctx.extra["gh_cache_prefetch"] = True  # the PR Review cache prefetches, as with the real gh (only GETs: nothing is posted)
    # Repo Insights' model: a fake that names what it was given (no network)
    def fake_llm(task, prompt, as_json):
        if task == "AI Radar daily digest":  # names the day's items it was given, and topics with them
            import json as _j

            ids = re.findall(r"^- \[([^\]]+)\]", prompt, re.M)
            meta = {"topics": [{"name": "Speculative decoding", "new": True, "items": [i for i in ids if i.startswith(("arxiv:", "hf-paper:"))]},
                               {"name": "Open models", "new": True, "items": [i for i in ids if i.startswith("hf-model:")]}], "top": ids[:2]}
            return (f"# AI Radar — fake\n\nIn short: {len(ids)} items.\n\n## 🆕 What's new\n\n- 🆕 **Fast decoding** (new technique): a paper "
                    "[arXiv](https://arxiv.org/abs/2611.11111)\n- 🆕 **Model X** (new model): a model\n\n```json\n" + _j.dumps(meta) + "\n```")
        if task == "AI Radar report":
            return ("# AI Radar — a fake period: decoding\n\nIn short: a fake period.\n\n## 📈 Technical trends\n\n- 📈 rising **Faster decoding**: why.\n\n"
                    "## 🆕 What's new\n\n- 🆕 **Fast decoding**: [arXiv](https://arxiv.org/abs/2611.11111)\n- 🆕 **Model X**: a model")
        if as_json:
            return '{"score": 80, "justification": "fake"}'
        if task == "daily":
            return "# Fake daily\n\n" + "\n".join(re.findall(r"^URL: (\S+)", prompt, re.M))
        return f"# Fake {task}\n\n- covered {len(prompt)} characters\n- [issue #777](https://github.com/pytorch/pytorch/issues/777)"

    ctx.extra["insights_llm"] = fake_llm

    def radar_http(url):  # AI Radar's sources (no network): a paper, a model, a Hacker News story, one post per feed
        import datetime as _dt

        now = _dt.datetime.now(_dt.timezone.utc)
        if url.startswith("https://export.arxiv.org/"):
            return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2611.11111v1</id>'
                    f"<title>Fast speculative decoding for everyone</title><summary>We decode fast.</summary><published>{now.strftime('%Y-%m-%dT%H:%M:%SZ')}</published>"
                    '<author><name>Ada Lovelace</name></author><link href="https://arxiv.org/abs/2611.11111v1" rel="alternate"/></entry>'
                    '<entry><id>http://arxiv.org/abs/2611.22222v1</id><title>A study of tokenizers</title><summary>Tokens.</summary>'
                    f"<published>{now.strftime('%Y-%m-%dT%H:%M:%SZ')}</published></entry></feed>")
        if url.startswith("https://huggingface.co/api/daily_papers"):
            return [{"paper": {"id": "2611.11111", "authors": [{"name": "Ada Lovelace"}], "upvotes": 42, "publishedAt": now.isoformat()},
                     "title": "Fast speculative decoding for everyone", "summary": "We decode fast."}]
        if url.startswith("https://huggingface.co/api/models"):
            return [{"id": "lab/model-x", "likes": 500, "pipeline_tag": "text-generation", "createdAt": now.isoformat(), "tags": ["transformers"]}]
        if url.startswith("https://huggingface.co/api/"):
            return []
        if url.startswith("https://hn.algolia.com/"):
            return {"hits": [{"objectID": "9", "title": "An open LLM beats the closed ones", "url": "https://x.example/llm", "points": 300,
                              "created_at": now.isoformat()}]}
        if url.startswith("https://arxiv.org/pdf/"):  # a paper read in the reader
            return b"%PDF-1.4\n%%EOF\n"
        if url == "https://openai.example/y":
            return ("<html><head><title>Introducing Model Y</title></head><body><nav>Menu</nav><article><h1>Introducing Model Y</h1>"
                    + "<p>Model Y reasons better than any model before it, at half the cost.</p>" * 10 + "<h2>Results</h2><p>Strong.</p></article></body></html>")
        if url == "https://rsshub.example/twitter/user/ada":  # AI Radar · People: a person's X feed through a bridge
            return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>Ada</title><item><title>Ada on engines</title>'
                    f"<link>https://x.example/ada/status/1</link><guid>https://x.example/ada/status/1</guid><pubDate>{now.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
                    "<description>Engines are neat.</description></item></channel></rss>")
        if url == "https://grace.example":  # AI Radar · People: a person's site (its feed, its owner's other profiles)
            return '<html><head><link rel="alternate" type="application/atom+xml" href="/atom.xml"><link rel="me" href="https://hachyderm.example/@grace"></head></html>'
        if url in ("https://grace.example/atom.xml", "https://bsky.app/profile/grace.bsky.social/rss"):
            where = "blog" if "grace.example" in url else "Bluesky"
            return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>Grace</title><item><title>Grace on compilers ({where})</title>'
                    f"<link>{url}#1</link><guid>{url}#1</guid><pubDate>{now.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
                    "<description>Compilers are neat.</description></item></channel></rss>")
        if "openai.com" in url:
            return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>OpenAI</title><item><title>Introducing Model Y</title>'
                    f"<link>https://openai.example/y</link><guid>https://openai.example/y</guid><pubDate>{now.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
                    "<description>A new model.</description></item></channel></rss>")
        return RuntimeError(f"{url}: HTTP 404")

    ctx.extra["radar_http"] = radar_http

    async def rename_pr(request):  # a change on GitHub (the next fetch of the PR sees it)
        state["titles"][int(request.query_params["n"])] = request.query_params["title"]
        return _J({"ok": True})

    async def forget_memory(request):  # as after a restart: only the local cache (on disk) has the PRs
        from backend.app import github_hub as _gh

        _gh._pr_cache.clear()
        _gh._people_cache.clear()
        return _J({"ok": True})

    async def auto_review(request):
        """Automatic agent reviews (off in tests): ?on=1 lists PR #108 (not reviewed yet) and lets the automatic review
        take it (only it); ?on=0 takes both back. The list is fetched again at the next load."""
        from backend.app import github_hub as _gh

        on = request.query_params.get("on") == "1"
        if on:
            ctx.extra["gh_auto_review"] = {"pytorch/pytorch#108"}
            if auto_pr not in nodes:
                nodes.insert(0, auto_pr)
        else:
            ctx.extra.pop("gh_auto_review", None)
            if auto_pr in nodes:
                nodes.remove(auto_pr)
        _gh._cache.clear()
        return _J({"ok": True})

    app.router.routes.insert(0, _R("/fake-github/auto-review", auto_review))
    app.router.routes.insert(0, _R("/fake-github/rename-pr", rename_pr))
    app.router.routes.insert(0, _R("/fake-github/forget-memory", forget_memory))

    async def evidence_seed(request):
        """PR #102 gets the acceptance repository's review rounds: R1 at X (with the handoff), R2 at Y (?rounds=1: R1 only).
        ?slow=<path>&secs=N makes fetching that file slow; ?fail=1/0 makes the fetches fail / recover."""
        from backend.app import evidence as ev

        sys.path.insert(0, str(ROOT / "tests" / "acceptance"))
        from evidence_repo import make_repo
        from scripted import comments_x, handoff_x, review_x, review_y

        q = request.query_params
        if "fail" in q:
            state["ev_fail"] = q["fail"] == "1"
            return _J({"ok": True})
        if "slow" in q:
            state["ev_slow"][q["slow"]] = float(q.get("secs", "2"))
            return _J({"ok": True})
        if state["evidence"] is None:
            state["evidence"] = make_repo(Path(os.environ["FAKE_AGENT_STATE"]).parent / "evidence-repo")
        info = state["evidence"]
        from backend.app.kv import kv_put

        from backend.app import github_hub as _gh
        from backend.app.models import GithubPrDraft

        kv_put(ctx, "evidence_rounds:pytorch/pytorch#102", None)
        with ctx.db.write() as s:  # the agent's comments of the earlier seeding
            s.query(GithubPrDraft).filter_by(repo="pytorch/pytorch", number=102, origin="agent").delete()
        pr = "pytorch/pytorch#102"

        def files_at(head):  # the PR's diff at that head (base..head of the acceptance repository), as the app reads it
            state["heads"][102] = head
            _gh._pr_cache.clear()
            return [{"path": f["filename"], "unified": f["patch"]} for f in ctx.extra["gh_pr_files"]("pytorch", "pytorch", 102)]

        h, w = ev.validate_handoff(handoff_x(info, pr), pr=pr)
        ev.store_handoff(ctx, "pytorch/pytorch", info["x"], h, w, source="e2e", pr_number=102)
        r, w = ev.validate_review(review_x(info, pr), pr=pr, target_commit=info["x"])
        rnd = ev.add_round(ctx, "pytorch/pytorch", 102, r, w, source="agent", handoff_commit=info["x"])
        _gh.add_agent_drafts(ctx, "pytorch", "pytorch", 102, comments_x(info), files_at(info["x"]), rnd, None)
        if q.get("rounds") != "1":
            r, w = ev.validate_review(review_y(info, pr), pr=pr, target_commit=info["y"])
            rnd = ev.add_round(ctx, "pytorch/pytorch", 102, r, w, source="agent")
            _gh.add_agent_drafts(ctx, "pytorch", "pytorch", 102, [], files_at(info["y"]), rnd, None)
        if q.get("dead") == "1":  # a later round citing a revision that is gone (force-pushed away)
            dead = {"schemaVersion": 1, "targetCommit": info["y"], "findings": [{"id": "F-old-rev", "summary": "Cites a commit that no longer exists.",
                    "status": "inferred", "action": "optional_improvement", "steps": [{"id": "s1", "text": "The old call site.", "status": "inferred",
                    "evidence": [{"kind": "source", "label": "Old call", "commit": "d" * 40, "path": "lib/launch.py", "startLine": 1, "endLine": 1}]}]}]}
            r, w = ev.validate_review(dead, pr=pr, target_commit=info["y"])
            ev.add_round(ctx, "pytorch/pytorch", 102, r, w, source="agent")
        _gh._pr_cache.clear()
        return _J({**info, "head": state["heads"][102]})

    async def evidence_scenario(request):
        """The in-app real-agent run (tests/acceptance/in_app.spec.ts): PR #102 is the acceptance repository at a head,
        with nothing reviewed yet. ?fresh=1 forgets rounds, handoffs, comments and agent reviews of #102 (head X);
        &handoff=scripted stores the handoff that leaves the bypass unverified (no proof); ?head=y moves the PR to Y.
        `checkout` is a clone to connect as the local checkout: its origin is github.com/pytorch/pytorch, served from the
        acceptance repository, which offers only what GitHub would (main and refs/pull/102/head), so the agent cannot
        see Y while it reviews X."""
        from backend.app import evidence as ev
        from backend.app import github_hub as _gh
        from backend.app.models import GithubPrDraft, KvSetting

        sys.path.insert(0, str(ROOT / "tests" / "acceptance"))
        from evidence_repo import make_repo
        from scripted import handoff_x

        q = request.query_params
        if state["evidence"] is None:
            state["evidence"] = make_repo(Path(os.environ["FAKE_AGENT_STATE"]).parent / "evidence-repo")
        info = state["evidence"]
        origin, checkout = info["path"], str(Path(info["path"]).parent / "checkout")
        git = lambda *a, cwd=origin: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        if not Path(checkout).exists():
            git("clone", "-q", "--single-branch", "-b", "main", origin, checkout)
            git("remote", "set-url", "origin", "https://github.com/pytorch/pytorch.git", cwd=checkout)
            git("config", f"url.{origin}.insteadOf", "https://github.com/pytorch/pytorch.git", cwd=checkout)
        head = info["y"] if q.get("head") == "y" else info["x"]
        if q.get("fresh") == "1":
            with ctx.db.write() as s:  # gone, as on a server that never saw them
                s.query(KvSetting).filter(KvSetting.key.in_(["evidence_rounds:pytorch/pytorch#102", "evidence_handoffs:pytorch/pytorch",
                                                             _gh._review_key("pytorch", "pytorch", 102)])).delete()
                s.query(GithubPrDraft).filter_by(repo="pytorch/pytorch", number=102).delete()
            if q.get("handoff") == "scripted":
                h, w = ev.validate_handoff(handoff_x(info, "pytorch/pytorch#102"), pr="pytorch/pytorch#102")
                ev.store_handoff(ctx, "pytorch/pytorch", info["x"], h, w, source="scripted (bypass unverified)", pr_number=102)
        git("update-ref", "refs/pull/102/head", head)
        state["heads"][102] = head
        _gh._pr_cache.clear()
        return _J({**info, "head": head, "checkout": checkout})

    app.router.routes.insert(0, _R("/fake-github/evidence-scenario", evidence_scenario))
    app.router.routes.insert(0, _R("/fake-github/evidence-seed", evidence_seed))
    def pr_files(o, r, n):
        info = state["evidence"]
        if n == 102 and info is not None:  # seeded: #102 is the acceptance repository's PR (base..head)
            head = state["heads"][102]
            git = lambda *a: subprocess.run(["git", *a], cwd=info["path"], check=True, capture_output=True, text=True).stdout  # noqa: E731
            out = []
            for name in git("diff", "--name-only", info["base"], head).split():
                d = git("diff", "-U3", info["base"], head, "--", name)
                patch = d[d.index("@@"):].rstrip("\n") if "@@" in d else ""
                body = patch.split("\n")
                out.append({"filename": name, "status": "added" if "\nnew file mode" in d else "modified",
                            "additions": sum(1 for x in body if x.startswith("+")), "deletions": sum(1 for x in body if x.startswith("-")), "patch": patch})
            return out
        return default_files

    ctx.extra["gh_pr_files"] = pr_files
    default_files = [
        {"filename": "c10/xpu/stub.cpp", "status": "modified", "additions": 2, "deletions": 1,
         "patch": "@@ -10,3 +10,4 @@ void init() {\n   load();\n-  call();\n+  if (ok)\n+    call();\n }"},
        {"filename": "docs/xpu.md", "status": "modified", "additions": 2, "deletions": 1, "patch": "@@ -1,3 +1,4 @@\n # XPU\n----\n+XPU notes\n+++i counter\n end"}]


def main() -> None:
    logging.disable(logging.NOTSET)  # conftest silences logging; re-enable for the e2e server log
    reap_stale_runs()
    tmp = Path(tempfile.mkdtemp(prefix=PREFIX))
    (tmp / "OWNER").write_text(str(os.getpid()))
    state = tmp / "fake-agent-state"
    state.mkdir()
    os.environ["FAKE_AGENT_STATE"] = str(state)
    os.environ["FAKE_LEARNING_DELAY"] = "4"  # review learning: lessons come after the publish answer (the badge must follow)
    codex_home = tmp / "codex-home"
    codex_home.mkdir()
    os.environ["CODEX_HOME"] = str(codex_home)
    os.environ["ANTIGRAVITY_HOME"] = str(tmp / "antigravity-home")  # never the real ~/.gemini/antigravity-cli
    # never the host's logged-in gh: the fake GitHub answers come from the routes and patches below
    os.environ["PATH"] = f"{ROOT / 'tests' / 'fakes' / 'nogh'}{os.pathsep}{os.environ.get('PATH', '')}"
    if not os.environ.get("WAW_REAL_AGENT"):  # the agent CLIs' global AGENTS.md: a test one, never the real ~/.config/opencode
        from backend.app import instructions

        (tmp / "opencode-config").mkdir()
        (tmp / "opencode-config" / "AGENTS.md").write_text("E2E global rules\n")
        instructions.opencode_config_dir = lambda: tmp / "opencode-config"
        instructions.cache_dir = lambda: tmp / "isolation-cache"
        instructions._claude_md = lambda: tmp / "claude-home" / "CLAUDE.md"
    ws = tmp / "wiki"
    make_workspace(ws)
    settings = make_settings(tmp, ws)
    if os.environ.get("WAW_REAL_AGENT"):  # the in-app real-agent run: the real opencode (its configured model), not the fake
        settings.providers["opencode"].bin = shutil.which("opencode") or str(Path.home() / ".opencode" / "bin" / "opencode")
    settings.port = int(os.environ.get("WAW_E2E_PORT", "8799"))
    # live model profiles may be called: here they are the fake opencode (library.spec.ts, native.spec.ts)
    settings.workflows = {**settings.workflows, "live_models": True}
    # one source collection, for the source tools of an Agent placed in a workflow (workflow_agent.spec.ts)
    notes = tmp / "team-notes"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "goal.md").write_text("The agreed goal is 40 microseconds.\n")
    settings.workflows["sources"] = {**(settings.workflows.get("sources") or {}), "team-notes": str(notes)}
    # Repo Insights: some history in the folder (as copied from the earlier jobs)
    ins = settings.state_dir / "insights"
    (ins / "summary" / "pytorch" / "pytorch").mkdir(parents=True, exist_ok=True)
    (ins / "summary" / "pytorch" / "pytorch" / "summary_pytorch_pytorch_0D_2026-11-10_05-35-01.md").write_text(
        "Summary of pytorch/pytorch from 2026-11-10 00-00-00 to 2026-11-10 23-59-59:\n\n# Old day\n\n## 🆕 What's new\n\n- 🆕 **Ring buffer API** (new feature): a new API.\n\n"
        "## Other\n\n- [PR #1](https://github.com/pytorch/pytorch/pull/1) did a thing.\n- 🆕 **Device mesh** (new concept) appears.\n- ➕ **Mesh slicing** *(extends Device mesh)* grows.\n")
    (ins / "highlight" / "pytorch" / "pytorch").mkdir(parents=True, exist_ok=True)
    import json as _json

    (ins / "highlight" / "pytorch" / "pytorch" / "highlight_pytorch_pytorch_2026-11-10_02-05-02.json").write_text(_json.dumps([
        {"File Information": "Highlights of pytorch/pytorch from 2026-11-08_02:05:02 to 2026-11-10_02:05:02"},
        {"title": "Inductor heuristic tuned for CUDA", "url": "https://github.com/pytorch/pytorch/pull/2", "xpu_relevance_score": 88,
         "xpu_relevance_justification": "may regress XPU", "body": "Changes tiling.", "submitter": "bob", "state": "open"}]))
    (ins / "highlight" / "pytorch" / "pytorch" / "highlight_pytorch_pytorch_2026-11-11_02-05-02.json").write_text(_json.dumps([  # the next day's run (48 h window)
        {"File Information": "Highlights of pytorch/pytorch from 2026-11-09_02:05:02 to 2026-11-11_02:05:02"},
        {"title": "Inductor heuristic tuned for CUDA", "url": "https://github.com/pytorch/pytorch/pull/2", "xpu_relevance_score": 90,
         "xpu_relevance_justification": "may regress XPU (more data)", "body": "Changes tiling.", "submitter": "bob", "state": "open"},
        {"title": "XCCL all-gather", "url": "https://github.com/pytorch/pytorch/pull/3", "xpu_relevance_score": 95,
         "xpu_relevance_justification": "XPU distributed", "body": "Adds it.", "submitter": "carol", "state": "open"},
        {"title": "[xpu] Fix the lazy Level Zero stub", "url": "https://github.com/pytorch/pytorch/pull/101", "xpu_relevance_score": 80,
         "xpu_relevance_justification": "XPU runtime", "body": "Fixes the stub.", "submitter": "alice", "state": "open"}]))
    # PR Development: the fake editor and a small C++/Python source checkout to branch from
    from backend.app.config import DevHost, DevSettings

    settings.development = DevSettings(code_server=str(ROOT / "tests" / "fakes" / "fake-code-server"), worktrees_dir=tmp / "worktrees",
                                       ssh=str(ROOT / "tests" / "fakes" / "fake-ssh"), ssh_keyscan=str(ROOT / "tests" / "fakes" / "fake-ssh-keyscan"),
                                       ssh_copy_id=str(ROOT / "tests" / "fakes" / "fake-ssh-copy-id"),
                                       # Agents: a folder on a machine (the fake ssh runs it here)
                                       hosts=[DevHost(name="e2e-remote", ssh="e2e-remote.internal", work_dir=str(tmp / "e2e-remote-work"),
                                                      opencode=str(ROOT / "tests" / "fakes" / "fake-opencode"))])
    src = tmp / "devsrc"
    src.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "e2e@example.com"], ["config", "user.name", "E2E"]):
        subprocess.run(["git", *args], cwd=src, check=True)
    (src / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\nproject(p CXX)\n")
    (src / "pyproject.toml").write_text("[project]\nname = 'p'\n")
    (src / "lib.py").write_text("def add(a, b):\n    return a + b\n")
    (src / "Sleep.h").write_text("void sleep_for(int ms);\n")
    (src / "shapes.py").write_text("class Shape:\n    sides: int = 0\n\n    def area(self):\n        return 0\n\n\nclass Circle(Shape):\n    pass\n\n\n"
                                   "class Canvas:\n    def draw(self, s: Shape):\n        return s.area()\n\n\nclass Ring(Circle):\n    pass\n\n\nclass TestShape(Shape):\n    pass\n")
    (src / "doc.md").write_text("# Design notes\n\nThe add function must be commutative.\n\nSee [the code](lib.py) and [details](#details).\n\n## Details\n\nMore text here.\n")
    (src / "tools").mkdir()
    (src / "tools" / "defs.bzl").write_text("def my_macro(name):\n    pass\n")
    (src / "pkg").mkdir()
    (src / "pkg" / "BUILD.bazel").write_text('load("//tools:defs.bzl", "my_macro")\n\nmy_macro(\n    name = "lib",\n)\n')
    import base64 as _b64

    (src / "logo.png").write_bytes(_b64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
    (src / "model.onnx").write_bytes(b"\0\1\2\3")
    (src / "ci.yaml").write_text("jobs:\n  build:\n    runs-on: ubuntu\n  test:\n    needs: build\n")
    subprocess.run(["git", "add", "-A"], cwd=src, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=src, check=True)
    # "Your pull requests" of acme/demo (a repository the e2e test makes; its PR head is refs/pull/5/head)
    from backend.app.development import service as dev_service

    pr_states: dict[int, str] = {}  # closed / reopened through the app

    async def my_prs(repo, state="open"):
        if repo.lower() != "acme/demo":
            return []
        return [{"number": 5, "title": "Demo fix", "url": "https://github.com/acme/demo/pull/5", "isDraft": False, "state": pr_states.get(5, "OPEN"),
                 "headRefName": "demo-fix", "baseRefName": "main", "updatedAt": "2026-11-10T00:00:00Z", "reviewDecision": None, "ci": "SUCCESS"},
                {"number": 6, "title": "Demo draft", "url": "https://github.com/acme/demo/pull/6", "isDraft": True, "state": pr_states.get(6, "OPEN"),
                 "headRefName": "demo-draft", "baseRefName": "main", "updatedAt": "2026-11-09T00:00:00Z", "reviewDecision": None, "ci": None}]

    async def pr_meta(repo, number):
        return {"headRefName": {5: "demo-fix", 6: "demo-draft"}.get(number, f"pr{number}"), "head_repo": repo, "baseRefName": "main",
                "isCrossRepository": False, "maintainerCanModify": True, "title": f"Demo PR {number}", "state": pr_states.get(number, "OPEN")}

    async def set_state(repo, number, action, comment):
        pr_states[number] = "CLOSED" if action == "close" else "OPEN"
    dev_service.list_my_prs = my_prs
    dev_service.fetch_pr_meta = pr_meta
    dev_service.set_pr_state = set_state
    Path(f"/tmp/waw-e2e-devsrc-{settings.port}").write_text(str(src))  # per port: runs side by side do not mix
    # WAW_E2E_DIST: a build elsewhere (e.g. while a running service serves frontend/dist of the same checkout)
    settings.frontend_dist = Path(os.environ["WAW_E2E_DIST"]) if os.environ.get("WAW_E2E_DIST") else ROOT / "frontend" / "dist"
    # "Sign in with GitHub" against a fake GitHub served by this same server (routes below)
    # WAW_E2E_HOST: serve on all interfaces under this host name (a demo opened from another machine)
    public = os.environ.get("WAW_E2E_HOST") or "127.0.0.1"
    base = f"http://{public}:{settings.port}/fake-github"
    # GitHub starts unconfigured (no client id): the first click on the login page sets it up via the app manifest
    # flow. The server's owner is e2e-user (normally taken from `gh`).
    settings.github_allowed_users = ["e2e-user"]
    settings.github_oauth_base, settings.github_api_base = base, base
    g = f"http://{public}:{settings.port}/fake-google"
    settings.google_client_id, settings.google_client_secret = "e2e-google", "e2e-google-secret"
    settings.google_allowed_emails = ["e2e@example.com"]
    settings.google_auth_url, settings.google_token_url, settings.google_userinfo_url = f"{g}/auth", f"{g}/token", f"{g}/userinfo"
    os.environ["NO_PROXY"] = ",".join(filter(None, [os.environ.get("NO_PROXY", ""), "127.0.0.1", "localhost", public]))
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    app = create_app(settings)
    add_fake_github(app)
    add_fake_review_queue(app)
    add_ui_state_reset(app)
    add_test_release(app)
    app.state.ctx.extra["insights_remote"] = {"pytorch/pytorch": str(src)}  # Repo Insights commits: the e2e checkout stands in for GitHub
    print(f"E2E workspace: {ws}", flush=True)
    (tmp / "WORKSPACE").write_text(str(ws))
    Path(f"/tmp/waw-e2e-workspace-{settings.port}").write_text(str(ws))
    # uvicorn shuts down gracefully on SIGTERM, then re-raises the signal with the handler that was installed
    # before it started. With the default handler that kills the process before `finally` runs; this one exits
    # normally, so the cleanup below always happens.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        uvicorn.run(app, host="0.0.0.0" if public != "127.0.0.1" else "127.0.0.1", port=settings.port, log_level="info")
    finally:
        # test isolation: stop this run's own tmux server (all terminals the tests created) and drop the temp folder
        try:
            app.state.ctx.terminals.tmux.kill_server()
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":  # guard: the watcher child process re-imports this module
    main()
