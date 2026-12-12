"""Reviews → Issues: XPU issues and XPU-related RFCs to look at, their levels, and the agent's root-cause analyses."""

from __future__ import annotations

import asyncio
import time

from backend.app import batch_review, github_hub, issue_watch
from backend.app.documents import is_issue_path, issue_doc_parts

from test_batch_review import _drain
from test_github_hub import as_github

OWNER = "EikanWang"

COLLECT_ENV = """### 🐛 Describe the bug

torch.compile fails on CUDA with a dynamic shape.

### Versions

Collecting environment information...
PyTorch version: 2.9.0
Is CUDA available: True
Is XPU available: False
XPU used to build PyTorch: N/A
[pip3] pytorch-triton-xpu==3.4.0
[conda] intel-sycl-rt 2025.1 pypi_0 pypi
"""


def node(number, title, *, repo="pytorch/pytorch", body="", labels=(), assignees=(), updated="2026-12-10T00:00:00Z"):
    return {"__typename": "Issue", "number": number, "title": title, "url": f"https://github.com/{repo}/issues/{number}", "state": "OPEN",
            "body": body, "createdAt": "2026-12-01T00:00:00Z", "updatedAt": updated, "author": {"login": "someone"},
            "repository": {"nameWithOwner": repo}, "labels": {"nodes": [{"name": n, "color": "ededed"} for n in labels]},
            "assignees": {"nodes": [{"login": a} for a in assignees]}, "comments": {"totalCount": 2}}


ISSUES = [
    node(1, "Conv2d is slow", labels=["module: xpu"]),                                   # XPU: label
    node(2, "torch.xpu.synchronize hangs"),                                              # XPU: keyword in the title
    node(3, "compile fails", body=COLLECT_ENV),                                          # not XPU: only the environment says so
    node(4, "[RFC] A new allocator API", body="Backends: CUDA, and SYCL devices too."),  # related RFC
    node(5, "[RFC] Better docs", body="Nothing about Intel."),                           # unrelated RFC
    node(6, "Crash in my op", body="Happens with torch_xpu ops too", assignees=[OWNER]),  # XPU: keyword in the description, yours
    node(7, "Unrelated crash", assignees=[OWNER]),                                       # yours, but not related
    node(8, "Old XPU bug", labels=["module: xpu"], updated="2024-01-01T00:00:00Z"),      # XPU, not updated for long
]
XPU_OPS = [node(11, "UT failure in test_ops", repo="intel/torch-xpu-ops"), node(12, "[RFC] new kernels layout", repo="intel/torch-xpu-ops")]


def issue_github(calls):
    def graphql(query, variables):
        calls.append((query.split("(")[0].strip(), variables.get("q") or variables.get("number")))
        if "query IssueWatch" in query:
            q = variables["q"]
            if "repo:intel/torch-xpu-ops" in q:
                nodes = XPU_OPS
            elif "label:\"module: xpu\"" in q:
                nodes = [n for n in ISSUES if "module: xpu" in [x["name"] for x in n["labels"]["nodes"]]]
            elif "xpu in:title,body" in q:
                nodes = [n for n in ISSUES if n["number"] in (2, 3, 6)]
            elif "RFC" in q:
                nodes = [n for n in ISSUES if "[RFC]" in n["title"]]
            elif "assignee:" in q:
                nodes = [n for n in ISSUES if n["assignees"]["nodes"]]
            else:
                nodes = []
            return {"search": {"issueCount": len(nodes), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}
        if query.lstrip().startswith("query Issue("):
            n = next(x for x in ISSUES + XPU_OPS if x["number"] == variables["number"])
            return {"repository": {"nameWithOwner": f"{variables['owner']}/{variables['name']}", "issue": {
                **n, "stateReason": None, "comments": {"totalCount": 1, "nodes": [
                    {"databaseId": 1, "author": {"login": "dev"}, "body": "Same on Arc A770.", "createdAt": "2026-12-02T00:00:00Z", "url": "u"}]}}}}
        return {"search": {"issueCount": 0, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}
    return graphql


def test_issue_doc_paths():
    assert issue_doc_parts(".waw-github/pytorch/pytorch/issue-12.md") == ("pytorch", "pytorch", 12)
    assert is_issue_path(".waw-github/pytorch/pytorch/issue-12.md")
    assert not is_issue_path(".waw-github/pytorch/pytorch/12.md") and not is_issue_path("notes/issue-12.md")


def test_noise_and_classification():
    stripped = issue_watch.strip_noise(COLLECT_ENV)
    assert "dynamic shape" in stripped and "XPU" not in stripped and "sycl" not in stripped
    fenced = "XPU only in the env:\n```\nCollecting environment information...\nIs XPU available: False\n```\n"
    assert "available" not in issue_watch.strip_noise(fenced)
    rx = issue_watch.keyword_re(["xpu", "level zero"])
    assert rx.search("torch.xpu") and rx.search("torch_xpu_ops") and rx.search("XPUs") and rx.search("Level-Zero driver")
    assert not rx.search("cpuxpu") and not rx.search("xpuish")
    conf = issue_watch.settings(None)
    got = {n["number"]: issue_watch.classify(n, conf, OWNER, {"assigned"} if n["assignees"]["nodes"] else set()) for n in ISSUES + XPU_OPS}
    assert {k for k, v in got.items() if v} == {1, 2, 4, 6, 8, 11, 12}
    assert got[1]["xpu"] and got[1]["kind"] == "issue" and got[1]["why"] == ["label module: xpu"]
    assert got[2]["why"] == ["“xpu” in the title"] and got[6]["why"] == ["“xpu” in the description", "assigned to you"]
    assert got[4]["kind"] == "rfc" and not got[4]["xpu"] and got[4]["related"] == ["sycl"]
    assert got[12]["kind"] == "rfc" and got[12]["xpu"] and got[11]["why"] == ["an issue of intel/torch-xpu-ops"]


def test_settings_validation():
    s = issue_watch.clean({"repos": ["pytorch/pytorch", " PyTorch/pytorch "], "per_hour": 2})
    assert s["repos"] == ["pytorch/pytorch"] and s["per_hour"] == 2 and s["xpu_labels"] == ["module: xpu"]
    for bad in ({"repos": ["nope"]}, {"per_hour": 0}, {"auto_days": -1}, {"enabled": "yes"}, {"xpu_labels": ['a"b']}, {"other": 1}):
        try:
            issue_watch.clean(bad)
        except Exception as exc:  # noqa: BLE001
            assert getattr(exc, "code", None) == "INVALID_ISSUE_WATCH", bad
        else:
            raise AssertionError(bad)


async def _issues(api, want=lambda r: r["issues"]["items"]):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        r = (await api.get("/api/v1/github/reviews")).json()
        if not r["issues"]["refreshing"] and want(r):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError(r["issues"])


async def test_issues_listed_with_levels_and_analyzed(running_app, workspace, fake_env):
    github_hub.reset_cache()
    calls: list = []
    h = await running_app()
    as_github(h, OWNER)
    h.ctx.extra["gh_owner"] = lambda: OWNER
    h.ctx.extra["gh_graphql"] = issue_github(calls)
    h.ctx.extra["gh_issue_watch"] = True
    api = h.api
    r = await _issues(api)
    items = r["issues"]["items"]
    by = {(i["repo"], i["number"]): i for i in items}
    assert set(by) == {("pytorch/pytorch", n) for n in (1, 2, 4, 6, 8)} | {("intel/torch-xpu-ops", n) for n in (11, 12)}
    # levels: XPU issues one above the default (P2), XPU RFCs and yours the default, related RFCs one below
    assert by[("pytorch/pytorch", 1)]["level"] == "P1" and by[("intel/torch-xpu-ops", 12)]["level"] == "P2"
    assert by[("pytorch/pytorch", 4)]["level"] == "P3" and by[("pytorch/pytorch", 4)]["level_reasons"] == ["default level for related RFCs"]
    assert items[0]["level"] == "P1" and items[-1]["level"] == "P3"
    # the PR list was not slowed down: none of the issue searches are the review list's
    assert any(c[0] == "query IssueWatch" for c in calls)
    # no automatic analyses unless asked (tests)
    assert batch_review.status()["queued"] == [] and r["issues"]["auto"]["active"] is False
    # hard rules see the issue fields
    p = await api.put("/api/v1/github/prefs", json={"priority_rules": [
        {"level": "P0", "conditions": [{"field": "kind", "op": "in", "value": ["rfc"]}, {"field": "xpu", "op": "is", "value": True}]}]})
    assert p.status_code == 200, p.text
    assert (await api.put("/api/v1/github/prefs", json={"priority_rules": [
        {"level": "P0", "conditions": [{"field": "kind", "op": "in", "value": ["bug"]}]}]})).status_code == 400
    r = (await api.get("/api/v1/github/reviews")).json()
    by = {(i["repo"], i["number"]): i for i in r["issues"]["items"]}
    assert by[("intel/torch-xpu-ops", 12)]["level"] == "P0" and by[("intel/torch-xpu-ops", 12)]["level_source"] == "rule"
    # hidden like a PR
    await api.put("/api/v1/github/prefs", json={"hide_pr": {"pr": "pytorch/pytorch#2", "title": "t"}})
    r = (await api.get("/api/v1/github/reviews")).json()
    assert ("pytorch/pytorch", 2) not in {(i["repo"], i["number"]) for i in r["issues"]["items"]}
    assert r["issues"]["hidden"][0]["number"] == 2

    # automatic root-cause analyses: XPU issues (not RFCs, not old ones), the most urgent first, within the hourly cap
    h.ctx.extra["gh_issue_analysis"] = True
    p = await api.put("/api/v1/github/prefs", json={"issue_watch": {"per_hour": 2}})
    assert p.status_code == 200 and p.json()["issue_watch"]["per_hour"] == 2
    queued = list(batch_review.status()["queued"]) + list(batch_review.status()["running"])
    assert len(queued) == 2 and all(k.split("#")[1] in ("1", "6", "11") for k in queued), queued
    await _drain()
    assert batch_review.status()["failed"] == {}
    st = issue_watch.analysis_states(h.ctx)
    for k in queued:
        assert st[k]["state"] == "done" and st[k]["auto"] is True and st[k]["doc_path"].endswith(f"issue-{k.split('#')[1]}.md")
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        prompts = [j.prompt for j in s.query(Job).all()]
    assert len(prompts) == 2
    assert all("look into the GitHub issue" in x and "root cause" in x and "waw-review" not in x for x in prompts)
    assert all("never comment on, label, assign, close" in x for x in prompts)
    # a pass later does not analyse them again
    assert not set(issue_watch.run_pass(h.ctx, OWNER)) & set(queued)

    # the issue's tab: its copy, discussion document, and analysis; by hand ("Analyze root cause")
    d = (await api.get("/api/v1/github/issue/pytorch/pytorch/4")).json()
    assert d["doc_path"] == ".waw-github/pytorch/pytorch/issue-4.md" and d["analysis"] is None
    r = await api.post("/api/v1/github/issue/pytorch/pytorch/4/analyze", json={})
    assert r.status_code == 202, r.text
    assert (await api.post("/api/v1/github/issue/pytorch/pytorch/4/analyze", json={})).status_code in (202, 409)
    await _drain()
    d = (await api.get("/api/v1/github/issue/pytorch/pytorch/4")).json()
    assert d["analysis"]["state"] == "done" and d["analysis"]["auto"] is False
    with h.ctx.db.read() as s:
        rfc = [j.prompt for j in s.query(Job).all() if "issue-4.md" in j.prompt]
    assert rfc and "Assess this RFC for XPU" in rfc[0] and "Same on Arc A770." in rfc[0]
    # the conversation is in the PR area, marked as an issue
    conv = (await api.get("/api/v1/conversations")).json()
    mine = [c for c in conv.get("items") or conv.get("conversations") or [] if (c.get("context") or {}).get("issue")]
    assert mine, conv
