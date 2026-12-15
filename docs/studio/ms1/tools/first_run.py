#!/usr/bin/env python3
"""U01 first-run record: drive a running sandbox candidate over its public `/api/v1/studio` routes, the way the
browser does, and write `../receipts/first-run.txt`.

In the candidate's separate diagnostic store (never author-wiki / author-perf, which stay without projects for
U02) it creates two fresh blank projects and draws in them, step by step (components, a workflow draft, each node,
then each wire), the two technical systems from the catalog's typed capabilities: the evidence review with a
reviewer sign-off of each draft, and the performance optimizer. It freezes both, runs them on the synthetic fixtures
(`tests/fixtures/studio/`), answers every approval Wait as the reviewer principal (the operator records the outside
world's changes: the corrected source, and each merged pull request with the provider's notification through the
project's delivery inbox, which alone resolves Observe), waits for the end and compares the result with
the specification's oracle: citations C7@E12@2 / C9@E14@1, and 100 → 76 → 69 µs with two promotions.

Standard library only (it runs outside the venv, with the system python3). Inputs: STUDIO_CANDIDATE (the sandbox
directory, default /tmp/opencode/agent-studio-ms1) with its config.toml (port, state, access token), STUDIO_PORT
(overrides the configured port). No token is printed. Exit status 1 on any mismatch.

Usage: python3 -B docs/studio/ms1/tools/first_run.py [--out FILE]"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import tomllib
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
FIXTURES = REPO / "tests" / "fixtures" / "studio"
OUT = HERE.parent / "receipts" / "first-run.txt"
STORE = "diagnostic"
AUTHOR_STORES = ("author-wiki", "author-perf")
REVIEWER = "local-reviewer"
TERMINAL = ("completed", "partial", "blocked", "failed")
SETTLE_SECONDS = 180


class Mismatch(Exception):
    pass


def expect(cond: bool, what: str) -> None:
    if not cond:
        raise Mismatch(what)


# ====================================================================== transport (urllib, the browser's session)
class Http:
    """A signed-in WAW session: the access token is exchanged for a session cookie and a CSRF token."""

    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/")
        self.csrf = ""
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()),
                                                  urllib.request.ProxyHandler({}))
        status, body = self.request("POST", "/auth/login", {"token": token})
        if status != 200:
            raise Mismatch(f"sign-in refused ({status})")
        self.csrf = body["csrf_token"]

    def request(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None
                ) -> tuple[int, Any]:
        h = {"Origin": self.base, "Content-Type": "application/json", **(headers or {})}
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + "/api/v1" + path, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=120) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"null")
            except ValueError:
                return exc.code, None

    def close(self) -> None:
        try:
            self.request("POST", "/auth/logout", {})
        except OSError:
            pass


# ====================================================================== the Studio routes of one store
class Studio:
    def __init__(self, http: Any, store: str, reviewer_token: str, tag: str):
        self.http, self.store, self.reviewer, self.tag, self.n = http, store, reviewer_token, tag, 0
        self.calls = 0

    def key(self, what: str) -> str:
        self.n += 1
        return f"fr-{self.tag}-{what}-{self.n}"

    def call(self, method: str, path: str, body: Any = None, *, reviewer: bool = False, store: str | None = None,
             ok: tuple[int, ...] = (200, 201)) -> Any:
        self.calls += 1
        full = "/studio" + ("" if path.startswith("/health") else f"/stores/{store or self.store}") + path
        status, data = self.http.request(method, full, body, {"x-studio-token": self.reviewer} if reviewer else None)
        if status not in ok:
            err = (data or {}).get("error") or {} if isinstance(data, dict) else {}
            raise Mismatch(f"{method} {full}: {status} {err.get('code')} {err.get('message')} "
                           f"{json.dumps(err.get('details') or {})[:600]}")
        return data

    # ------------------------------------------------------------ authoring
    def project(self, name: str) -> str:
        return self.call("POST", "/projects", {"name": name, "requestId": self.key("project")})["project"]

    def freeze(self, draft: dict[str, Any]) -> dict[str, Any]:
        v = self.call("POST", f"/drafts/{draft['draft']}/validate")
        expect(v["valid"] is True, f"{draft['draft']} does not validate: {json.dumps(v['diagnostics'])[:600]}")
        return self.call("POST", f"/drafts/{draft['draft']}/freeze",
                         {"generation": draft["generation"], "requestId": self.key("freeze")})

    def component(self, project: str, kind: str, name: str, body: dict[str, Any]) -> str:
        d = self.call("POST", "/drafts", {"project": project, "kind": kind, "name": name, "body": body, "layout": {},
                                          "requestId": self.key("draft")})
        return self.freeze(d)["revision"]

    def draw(self, project: str, name: str, graph: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """The workflow drawn as an author does: an empty canvas, each node placed, then each wire drawn, every step
        saved as the next generation of one draft. Returns the frozen revision and the number of saves."""
        steps = draw_steps(graph)
        d = self.call("POST", "/drafts", {"project": project, "kind": "workflow", "name": name, "body": steps[0],
                                          "layout": {}, "requestId": self.key("draft")})
        for body in steps[1:]:
            d = self.call("PUT", f"/drafts/{d['draft']}", {"generation": d["generation"], "body": body})
        expect(canon(self.call("GET", f"/drafts/{d['draft']}")["body"]) == canon(graph),
               f"the drawn {name} is not the intended graph")
        return self.freeze(d), len(steps)

    def input(self, project: str, port: str, type_: str, value: Any) -> str:
        return self.call("POST", "/inputs", {"project": project, "port": port, "type": type_, "value": value,
                                             "requestId": self.key("input")})["inputVersion"]

    def sources(self, project: str, rows: list[dict[str, Any]]) -> None:
        self.call("POST", f"/projects/{project}/sources", {"rows": rows, "requestId": self.key("sources")})

    def observe(self, project: str, rows: list[dict[str, Any]]) -> None:
        self.call("POST", f"/projects/{project}/observations", {"rows": rows, "requestId": self.key("obs")})

    # ------------------------------------------------------------ running
    def launch(self, project: str, revision: str, inputs: dict[str, str]) -> str:
        return self.call("POST", "/runs", {"project": project, "revision": revision, "inputs": inputs,
                                           "mode": "normal", "requestId": self.key("run")})["run"]

    def settle(self, rid: str) -> dict[str, Any]:
        """Poll the run until it rests: it ended, or it waits with an open Wait."""
        end = time.monotonic() + SETTLE_SECONDS
        while True:
            r = self.call("GET", f"/runs/{rid}")
            if r["status"] in TERMINAL or (r["status"] == "waiting" and r.get("waits")):
                return r
            if time.monotonic() > end:
                raise Mismatch(f"{rid} did not come to rest within {SETTLE_SECONDS} s (status {r['status']})")
            time.sleep(0.2)

    def wait_at(self, rid: str, node: str, rnd: int) -> dict[str, Any]:
        r = self.settle(rid)
        ws = [w for w in r.get("waits") or [] if w["node"] == node]
        expect(r["status"] == "waiting" and len(ws) == 1 and ws[0]["round"] == rnd,
               f"expected one open {node} Wait in Round {rnd}; the run is {r['status']} "
               f"({r.get('exitReason')}) with waits {[(w['node'], w['round']) for w in r.get('waits') or []]}")
        return ws[0]

    def reply(self, rid: str, wait: dict[str, Any], value: Any) -> dict[str, Any]:
        res = self.call("POST", f"/runs/{rid}/replies", {"wait": wait["wait"], "value": value,
                                                         "requestId": self.key("reply")}, reviewer=True)
        expect(res["state"] == "won", f"the reviewer's reply to {wait['node']} (Round {wait['round']}) was "
                                      f"{res['state']}, not won")
        return res

    def refused_reply(self, rid: str, wait: dict[str, Any]) -> str:
        """The reviewer's reply to a Wait only its provider resolves: refused, nothing admitted."""
        self.calls += 1
        status, data = self.http.request("POST", f"/studio/stores/{self.store}/runs/{rid}/replies",
                                         {"wait": wait["wait"], "value": True, "requestId": self.key("reply")},
                                         {"x-studio-token": self.reviewer})
        code = ((data or {}).get("error") or {}).get("code") if isinstance(data, dict) else None
        expect((status, code) == (422, "external_event"),
               f"the reviewer's reply to {wait['node']} was answered {status} {code}, not refused 422 external_event")
        return f"{status} {code}"

    def deliver(self, project: str, rid: str, event: str, payload: dict[str, str], delivery: str,
                rows: list[dict[str, Any]]) -> dict[str, Any]:
        """The operator's fake-provider inbox: the provider's reported rows and its notification, delivered once."""
        return self.call("POST", f"/projects/{project}/deliveries",
                         {"run": rid, "event": event, "payload": payload, "deliveryId": delivery,
                          "observations": rows, "requestId": self.key("delivery")})


def canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"))


def draw_steps(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Successive bodies of one workflow draft: the canvas (interface and data), each node without its wires (a
    Loop first empty, then its inner nodes), then each wire (one route of a node's `next`), inner wires first."""
    def bare(n: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in n.items() if k != "next"}
        if "nodes" in n:
            out["nodes"] = {}
        return out

    body = json.loads(json.dumps({**graph, "nodes": {}}))
    steps = [json.loads(json.dumps(body))]

    def snap() -> None:
        steps.append(json.loads(json.dumps(body)))

    def place(nodes: dict[str, Any], into: dict[str, Any]) -> None:
        for nid, n in nodes.items():
            into[nid] = bare(n)
            snap()
            if "nodes" in n:
                place(n["nodes"], into[nid]["nodes"])

    def wire(nodes: dict[str, Any], into: dict[str, Any]) -> None:
        for nid, n in nodes.items():
            if "nodes" in n:
                wire(n["nodes"], into[nid]["nodes"])
            if "next" in n:
                into[nid]["next"] = {}
                for route, to in n["next"].items():
                    into[nid]["next"][route] = to
                    snap()
                if not n["next"]:
                    snap()

    place(graph["nodes"], body["nodes"])
    wire(graph["nodes"], body["nodes"])
    return steps


def skill_text(front: dict[str, Any], title: str) -> str:
    """A SKILL.md with front matter (each value in YAML flow form, which JSON is)."""
    lines = [f"{k}: {v}" if isinstance(v, str) and v.replace("-", "").isalnum() else f"{k}: {json.dumps(v)}"
             for k, v in front.items()]
    return "---\n" + "\n".join(lines) + "\n---\n# " + title + "\n"


def agent(s: Studio, project: str, name: str, iface: dict[str, Any], skill: str, provider: str,
          tools: list[str] | None = None, policy: str | None = None) -> str:
    root = next(line[5:].strip() for line in skill.splitlines() if line.startswith("name:"))
    sk = s.component(project, "skill", name + " skill", {"root": root, "files": {"SKILL.md": {"text": skill}}})
    mo = s.component(project, "model", name + " model", {"provider": provider, "settings": {}})
    return s.component(project, "agent", name, {"interface": iface, "instructions": f"You are {name}.", "model": mo,
                                                "skill": sk, "tools": tools or [], "policy": policy})


def agent_node(rev: str, ins: dict[str, str], outs: dict[str, str], nxt: str) -> dict[str, Any]:
    return {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def task(ref: str, ins: dict[str, str], outs: dict[str, str], nxt: str) -> dict[str, Any]:
    return {"kind": "task", "handler": ref, "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def branch(selector: str, case: str, routes: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "branch", "in": {"selector": selector}, "out": {"selected": case},
            "next": {k: ({"node": v} if isinstance(v, str) else v) for k, v in routes.items()}}


def merge(of: str, cases: dict[str, Any], out: dict[str, str], nxt: str) -> dict[str, Any]:
    return {"kind": "merge", "branch": of, "cases": cases, "out": out, "next": {"done": {"node": nxt}}}


# ====================================================================== the evidence review (S4W with sign-off)
WIKI = json.loads((FIXTURES / "wiki-corpus.json").read_text())
LABELS = {"wiki/release-summary": "E12", "wiki/r1-ci": "E13", "wiki/r2-ci": "E14"}
QUESTION = {"text": "Does kernel K support Windows in release R2, and did Windows CI verify it in R2?",
            "questions": [{"id": "Q1", "text": "Is kernel K supported on Windows in R2?"},
                          {"id": "Q2", "text": "Did Windows CI verify kernel K in R2?"}],
            "targetScope": "R2", "scopes": ["R1", "R2"], "prefix": "wiki/"}
MATCH = {"Q1": ["enabled on Windows"], "Q2": ["CI kernel K suite passed"]}
CLAIMS = {"Q1": "C7", "Q2": "C9"}
ROLES = {
    "wiki.research": ("research", {"question": "WikiQuestion", "issues": "ResearchIssues"}, {"batch": "EvidenceBatch"}),
    "wiki.source_review": ("source_review", {"question": "WikiQuestion", "batch": "EvidenceBatch"},
                           {"report": "SourceReportRef"}),
    "wiki.write": ("write", {"question": "WikiQuestion", "verified": "ApprovedEvidence", "prior": "DraftView",
                             "issues": "WritingIssues"}, {"draft": "DraftRevision", "claims": "ClaimIndex"}),
    "wiki.final_review": ("final_review", {"question": "WikiQuestion", "draft": "DraftRevision", "claims": "ClaimIndex",
                                           "context": "ReviewContextRef"}, {"report": "ClaimReportRef"}),
}
SUBJECT_SKILL = """---
name: sign-off-subject
description: Name the reviewed draft revision and what each claim cites.
parameters: [draft]
outputs:
  subject: 'concat("draft ", draft.revision, ": ", draft.claims[0].claimId, " ", draft.claims[0].citations[0], ", ",
    draft.claims[1].claimId, " ", draft.claims[1].citations[0])'
---
# Sign-off subject
"""
SUBJECT_IFACE = {"inputs": {"draft": "DraftRevision"}, "outputs": {"subject": "Text"}, "outcomes": {"done": ["subject"]}}


def wiki_rows(kind: str) -> list[dict[str, Any]]:
    return [{"path": r["path"], "revision": r["revision"], "scope": r["scope"], "text": r["text"],
             **({"label": LABELS[r["path"]]} if r["revision"] == 1 else {})} for r in WIKI[kind]]


def wiki_agents(s: Studio, project: str) -> dict[str, str]:
    read = s.component(project, "tool", "Read source", {"capability": "wiki.read@1", "scope": "read"})
    search = s.component(project, "tool", "Search sources", {"capability": "wiki.search@1", "scope": "read"})
    out = {}
    for name, (role, ins, outs) in ROLES.items():
        front = {"name": name.replace(".", "-").replace("_", "-"), "description": f"The {role} role.", "role": role,
                 "match": MATCH, **({"claims": CLAIMS} if role == "write" else {})}
        pol = s.component(project, "policy", name + " policy", {"allow": ["read"], "budget": 100})
        tools = [] if role == "write" else [read] if role == "final_review" else [read, search]
        out[name] = agent(s, project, name, {"inputs": ins, "outputs": outs, "outcomes": {"done": list(outs)}},
                          skill_text(front, name), "provider.wiki-double@1", tools, pol)
    out["subject"] = agent(s, project, "Subject", SUBJECT_IFACE, SUBJECT_SKILL, "provider.expr@1")
    return out


def wiki_graph(a: dict[str, str], limit: int = 6) -> dict[str, Any]:
    """The S4W table node by node, with a reviewer sign-off of each reviewed draft: after Collect a Subject step
    names the draft revision and its citations and an Approval Wait waits for the reviewer; every route of the Wait
    goes on to Decide, the only gate that seals."""
    data = {"round": "Iteration", "S": "WikiState", "o_phase": "ReviewPhase", "o_issues": "ResearchIssues",
            "o_ready": "Boolean", "path_case": "Text", "s_batch": "EvidenceBatch", "c_report": "SourceReportRef",
            "a_updated": "WikiState", "a_ready": "Boolean", "sm_base": "WikiState", "sm_ready": "Boolean",
            "wn_case": "Text", "p_verified": "ApprovedEvidence", "p_prior": "DraftView", "p_issues": "WritingIssues",
            "p_context": "ReviewContextRef", "w_draft": "DraftRevision", "w_claims": "ClaimIndex",
            "r_report": "ClaimReportRef", "c_updated": "WikiState", "dm_proposed": "WikiState", "d_next": "WikiState",
            "d_snapshot": "ReleaseCandidateRef", "d_findings": "PermittedFindingIds", "so_subject": "Text",
            "so_reviewer": "Text"}
    nodes = {
        "Open": task("wiki.open@1", {"state": "S"}, {"phase": "o_phase", "issues": "o_issues", "ready": "o_ready"}, "Path"),
        "Path": branch("o_phase", "path_case", {"research": "Search", "rewrite": "SourceMerge"}),
        "Search": agent_node(a["wiki.research"], {"question": "q", "issues": "o_issues"}, {"batch": "s_batch"}, "Check"),
        "Check": agent_node(a["wiki.source_review"], {"question": "q", "batch": "s_batch"}, {"report": "c_report"},
                            "Assess"),
        "Assess": task("wiki.assess@1", {"question": "q", "state": "S", "batch": "s_batch", "report": "c_report"},
                       {"updated": "a_updated", "ready": "a_ready"}, "SourceMerge"),
        "SourceMerge": merge("Path", {"research": {"base": "a_updated", "ready": "a_ready"},
                                      "rewrite": {"base": "S", "ready": "o_ready"}},
                             {"base": "sm_base", "ready": "sm_ready"}, "WriteNow"),
        "WriteNow": branch("sm_ready", "wn_case", {"true": "Project", "false": "DraftMerge"}),
        "Project": task("wiki.project@1", {"state": "sm_base"}, {"verified": "p_verified", "prior": "p_prior",
                                                                  "issues": "p_issues", "context": "p_context"}, "Write"),
        "Write": agent_node(a["wiki.write"], {"question": "q", "verified": "p_verified", "prior": "p_prior",
                                              "issues": "p_issues"}, {"draft": "w_draft", "claims": "w_claims"}, "Review"),
        "Review": agent_node(a["wiki.final_review"], {"question": "q", "draft": "w_draft", "claims": "w_claims",
                                                      "context": "p_context"}, {"report": "r_report"}, "Collect"),
        "Collect": task("wiki.collect@1", {"state": "sm_base", "draft": "w_draft", "claims": "w_claims",
                                           "report": "r_report"}, {"updated": "c_updated"}, "Subject"),
        "Subject": agent_node(a["subject"], {"draft": "w_draft"}, {"subject": "so_subject"}, "SignOff"),
        "SignOff": {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "so_subject"},
                    "out": {"reviewer": "so_reviewer"},
                    "next": {r: {"node": "DraftMerge"} for r in ("approved", "refused", "timeout")}},
        "DraftMerge": merge("WriteNow", {"true": {"proposed": "c_updated"}, "false": {"proposed": "sm_base"}},
                            {"proposed": "dm_proposed"}, "Decide"),
        "Decide": {"kind": "task", "handler": "wiki.decide@1", "in": {"question": "q", "state": "dm_proposed",
                                                                      "round": "round"},
                   "out": {"next": "d_next", "snapshot": "d_snapshot", "findings": "d_findings"},
                   "next": {"need_evidence": {"repeat": "Open"}, "rewrite": {"repeat": "Open"},
                            "approved": {"exit": "approved"}, "unresolved": {"exit": "unresolved_evidence"}}},
    }
    exits = ("approved", "unresolved_evidence", "budget_exhausted")
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Loop", "returns": ["completed", "partial"],
        "data": {"q": {"type": "WikiQuestion", "input": "question"},
                 "init": {"type": "WikiState", "literal": {"phase": "research", "ref": None}},
                 "snap": {"type": "ReleaseCandidateRef"}, "why": {"type": "ExitReason"},
                 "document": {"type": "EvidenceDocument"}, "citations": {"type": "CitationManifest"},
                 "unresolved": {"type": "QuestionIds"}},
        "nodes": {
            "Loop": {"kind": "loop", "entry": "Open", "maxIterations": limit, "iteration": "round",
                     "slots": {"state": {"initial": "init", "current": "S", "feedback": {"Open": "d_next"}}},
                     "data": {k: {"type": t} for k, t in data.items()}, "nodes": nodes,
                     "publish": {e: {"snapshot": "d_snapshot"} for e in exits},
                     "out": {"snapshot": "snap", "reason": "why"}, "next": {e: "End" for e in exits}},
            "End": {"kind": "end", "handler": "wiki.render@1", "in": {"snapshot": "snap", "reason": "why"},
                    "out": {"document": "document", "citations": "citations", "unresolved": "unresolved"}},
        }}


# ====================================================================== the performance optimizer (S4P)
PERF = json.loads((FIXTURES / "perf-observations.json").read_text())
SRC, ENV = PERF["source"], PERF["environment"]
SETUP = {"providerAccount": SRC["providerAccount"], "repositoryId": SRC["repositoryId"], "name": SRC["name"],
         "branch": SRC["branch"], "device": ENV["device"], "configuration": ENV["configuration"],
         "build": ENV["build"], "driver": ENV["driver"], "runtime": ENV["runtime"], "original": "b0",
         "verified": "b0", "workloads": PERF["workloads"], "target": "T", "guard": "G", "goal": 70,
         "minPredicted": 3, "minMeasured": 3, "maxGuard": 2, "slots": 4, "deadlineSeconds": 86400}
HEADS = {"b0/spill": "h1", "m1/sync": "h2", "b0/sync": "h1s"}
PROVIDER = {p["pr"]: p for p in PERF["providerObservations"]}
OBSERVED = "pull_request.state_changed"  # the provider's notification the Observe Wait declares
EXITS = ("target_met", "no_candidate", "experiment_budget_exhausted", "budget_exhausted")


def perf_rows() -> list[dict[str, Any]]:
    rows = [{"id": f"profile-{p['commit']}", "kind": "profile", "body": p} for p in PERF["profiles"]]
    rows += [{"id": m["id"], "kind": "measurement", "body": {k: v for k, v in m.items() if k != "id"}}
             for m in PERF["measurements"]]
    # the fresh baseline-phase samples of m1 after its promotion (Round 2 profiles the merged commit again)
    rows.append({"id": "read-m1-baseline", "kind": "measurement",
                 "body": {"commit": "m1", "phase": "baseline", "T": [75, 76, 77], "G": 200, "correct": True}})
    return rows


def merged_row(pr: str) -> dict[str, Any]:
    """The provider's reported state of a merged optimization pull request (as the operator records it)."""
    p = PROVIDER[pr]
    return {"id": f"{pr}-merged", "kind": "pull_request",
            "body": {"repositoryId": SRC["repositoryId"], "branch": SRC["branch"], "pr": pr, "state": "merged",
                     "base": p["base"], "head": p["head"], "mergeCommit": p["mergeCommit"],
                     "checkSequence": p["checkSequence"], "mergeSequence": p["mergeSequence"]}}


def perf_agents(s: Studio, project: str) -> dict[str, str]:
    out = {}
    for role, ins, outs, extra in (("propose", {"evidence": "ProfileRef"}, {"proposals": "PlanBatch"}, {}),
                                   ("implement", {"reservation": "ReservationRef"}, {"candidate": "CandidateRef"},
                                    {"heads": HEADS})):
        front = {"name": f"perf-{role}", "description": f"The {role} role.", "role": role, **extra}
        out[role] = agent(s, project, f"perf.{role}", {"inputs": ins, "outputs": outs,
                                                       "outcomes": {"done": list(outs)}},
                          skill_text(front, role), "provider.perf-double@1")
    return out


def perf_graph(a: dict[str, str], limit: int = 6) -> dict[str, Any]:
    """The S4P table node by node: Loop max 6, nine Branch / Merge pairs and a final route Branch."""
    data = {"round": "Iteration", "current": "PerfState", "st_mode": "PerfMode", "c_mode": "Text",
            "p_state": "PerfState", "p_ready": "Boolean", "p_evidence": "ProfileRef", "c_ready": "Text",
            "pr_proposals": "PlanBatch", "s_state": "PerfState", "s_selected": "Boolean",
            "s_reservation": "ReservationRef", "c_selected": "Text", "i_candidate": "CandidateRef",
            "a_state": "PerfState", "chosen": "PerfState", "profiled": "PerfState", "prepared": "PerfState",
            "k_ready": "Boolean", "c_check": "Text", "v_state": "PerfState", "v_proceed": "Boolean",
            "v_create": "Boolean", "c_proceed": "Text", "c_create": "Text", "l_state": "PerfState",
            "paired": "PerfState", "ip_review": "Boolean", "ip_ticket": "Text", "ip_account": "Text",
            "ip_repository": "Text", "ip_pr": "Text", "ip_deadline": "Number", "c_review": "Text",
            "rv_state": "PerfState", "rv_proceed": "Boolean", "reviewed": "PerfState", "reviewed_proceed": "Boolean",
            "c_reviewed": "Text", "ob_state": "PerfState", "ob_merged": "Boolean", "c_merged": "Text",
            "vf_state": "PerfState", "verified": "PerfState", "observed": "PerfState", "gated": "PerfState",
            "result": "PerfState", "r_state": "PerfState", "r_route": "PerfRoute", "c_route": "Text",
            "stop_review": "Text", "stop_merge": "Text"}
    nodes = {
        "Start": task("perf.start@1", {"state": "current", "round": "round"}, {"mode": "st_mode"}, "Mode"),
        "Mode": branch("st_mode", "c_mode", {"profile": "Profile", "validate": "Prepared"}),
        "Profile": task("perf.profile@1", {"state": "current"}, {"state": "p_state", "ready": "p_ready",
                                                                 "evidence": "p_evidence"}, "Ready"),
        "Ready": branch("p_ready", "c_ready", {"true": "Propose", "false": "Profiled"}),
        "Propose": agent_node(a["propose"], {"evidence": "p_evidence"}, {"proposals": "pr_proposals"}, "Select"),
        "Select": task("perf.select@1", {"state": "p_state", "proposals": "pr_proposals"},
                       {"state": "s_state", "selected": "s_selected", "reservation": "s_reservation"}, "Selected"),
        "Selected": branch("s_selected", "c_selected", {"true": "Implement", "false": "Chosen"}),
        "Implement": agent_node(a["implement"], {"reservation": "s_reservation"}, {"candidate": "i_candidate"},
                                "Attach"),
        "Attach": task("perf.attach@1", {"state": "s_state", "candidate": "i_candidate"}, {"state": "a_state"},
                       "Chosen"),
        "Chosen": merge("Selected", {"true": {"state": "a_state"}, "false": {"state": "s_state"}},
                        {"state": "chosen"}, "Profiled"),
        "Profiled": merge("Ready", {"true": {"state": "chosen"}, "false": {"state": "p_state"}},
                          {"state": "profiled"}, "Prepared"),
        "Prepared": merge("Mode", {"profile": {"state": "profiled"}, "validate": {"state": "current"}},
                          {"state": "prepared"}, "Check"),
        "Check": task("perf.check@1", {"state": "prepared"}, {"ready": "k_ready"}, "CheckReady"),
        "CheckReady": branch("k_ready", "c_check", {"true": "Validate", "false": "RoundResult"}),
        "Validate": task("perf.validate@1", {"state": "prepared"},
                         {"state": "v_state", "proceed": "v_proceed", "create": "v_create"}, "Proceed"),
        "Proceed": branch("v_proceed", "c_proceed", {"true": "Create", "false": "Gated"}),
        "Create": branch("v_create", "c_create", {"true": "Link", "false": "Paired"}),
        "Link": task("perf.link@1", {"state": "v_state"}, {"state": "l_state"}, "Paired"),
        "Paired": merge("Create", {"true": {"state": "l_state"}, "false": {"state": "v_state"}},
                        {"state": "paired"}, "Inspect"),
        "Inspect": task("perf.inspect@1", {"state": "paired"},
                        {"review": "ip_review", "ticket": "ip_ticket", "account": "ip_account",
                         "repository": "ip_repository", "pr": "ip_pr", "deadline": "ip_deadline"}, "NeedReview"),
        "NeedReview": branch("ip_review", "c_review", {"true": "Review", "false": "Reviewed"}),
        "Review": {"kind": "wait", "handler": "perf.review@1",
                   "in": {"state": "paired", "ticket": "ip_ticket", "deadline": "ip_deadline"},
                   "out": {"state": "rv_state", "proceed": "rv_proceed"},
                   "next": {"approved": {"node": "Reviewed"}, "timeout": {"node": "ReviewTimeout"}}},
        "ReviewTimeout": {"kind": "task", "handler": "perf.stop@1",
                          "in": {"state": "paired", "reason": "review_timeout"}, "out": {"reason": "stop_review"},
                          "next": {}},
        "Reviewed": merge("NeedReview", {"true": {"state": "rv_state", "proceed": "rv_proceed"},
                                         "false": {"state": "paired", "proceed": "yes"}},
                          {"state": "reviewed", "proceed": "reviewed_proceed"}, "ReviewedProceed"),
        "ReviewedProceed": branch("reviewed_proceed", "c_reviewed", {"true": "Observe", "false": "Observed"}),
        "Observe": {"kind": "wait", "handler": "perf.observe@1",
                    "in": {"state": "reviewed", "account": "ip_account", "repository": "ip_repository",
                           "pr": "ip_pr", "deadline": "ip_deadline"},
                    "out": {"state": "ob_state", "merged": "ob_merged"},
                    "next": {"observed": {"node": "Merged"}, "timeout": {"node": "MergeTimeout"}}},
        "MergeTimeout": {"kind": "task", "handler": "perf.stop@1",
                         "in": {"state": "reviewed", "reason": "merge_timeout"}, "out": {"reason": "stop_merge"},
                         "next": {}},
        "Merged": branch("ob_merged", "c_merged", {"true": "Verify", "false": "Verified"}),
        "Verify": task("perf.verify@1", {"state": "ob_state"}, {"state": "vf_state"}, "Verified"),
        "Verified": merge("Merged", {"true": {"state": "vf_state"}, "false": {"state": "ob_state"}},
                          {"state": "verified"}, "Observed"),
        "Observed": merge("ReviewedProceed", {"true": {"state": "verified"}, "false": {"state": "reviewed"}},
                          {"state": "observed"}, "Gated"),
        "Gated": merge("Proceed", {"true": {"state": "observed"}, "false": {"state": "v_state"}},
                       {"state": "gated"}, "RoundResult"),
        "RoundResult": merge("CheckReady", {"true": {"state": "gated"}, "false": {"state": "prepared"}},
                             {"state": "result"}, "Resolve"),
        "Resolve": task("perf.resolve@1", {"state": "result"}, {"state": "r_state", "route": "r_route"}, "Route"),
        "Route": branch("r_route", "c_route", {"repeat": {"repeat": "Start"},
                                               **{e: {"exit": e} for e in EXITS[:3]}}),
    }
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Loop", "returns": ["completed", "partial"],
        "data": {"initial": {"type": "PerfState", "input": "initial"}, "yes": {"type": "Boolean", "literal": True},
                 "review_timeout": {"type": "Text", "literal": "review_timeout"},
                 "merge_timeout": {"type": "Text", "literal": "merge_timeout"},
                 "final": {"type": "PerfState"}, "why": {"type": "ExitReason"},
                 "report": {"type": "PerfReport"}},
        "nodes": {
            "Loop": {"kind": "loop", "entry": "Start", "maxIterations": limit, "iteration": "round",
                     "slots": {"state": {"initial": "initial", "current": "current",
                                         "feedback": {"Start": "r_state"}}},
                     "data": {k: {"type": t} for k, t in data.items()}, "nodes": nodes,
                     "publish": {e: {"state": "r_state"} for e in EXITS},
                     "out": {"state": "final", "reason": "why"}, "next": {e: "Finish" for e in EXITS}},
            "Finish": {"kind": "end", "handler": "perf.finish@1", "in": {"state": "final", "reason": "why"},
                       "out": {"report": "report"}},
        }}


# ====================================================================== the sections
def outputs(run: dict[str, Any]) -> dict[str, Any]:
    out = run.get("outputs") or {}
    return out.get("outputs", out)


def candidate(s: Studio, log: Callable[[str], None], build: dict[str, Any]) -> None:
    for k, v in build.items():
        log(f"{k}: {v}")
    health = s.call("GET", "/health")
    log(f"server health: defaultStore {health['defaultStore']}, ok {health['ok']}")
    st = s.call("GET", "")
    log(f"store {STORE}: ready {st.get('ready')}, schema {st.get('schema')}, store id {st.get('store')}, "
        f"catalogSha256 {st.get('catalogSha256')}")
    expect(st.get("ready") is True, f"the {STORE} store is not ready (run scripts/studio-candidate.sh stores)")
    packs = s.call("GET", "/packs")
    have = sorted(p["pack"] if isinstance(p, dict) else p for p in packs["packs"])
    log(f"installed packs: {', '.join(have)}")
    expect({"wiki", "perf"} <= set(have), "the wiki and perf packs are not installed in the diagnostic store")
    who = s.call("GET", "/whoami", reviewer=True)
    log(f"reviewer principal: {who['principal']}")
    expect(who["principal"] == REVIEWER, "the reviewer token names another principal")
    author_stores(s, log)


def author_stores(s: Studio, log: Callable[[str], None]) -> None:
    for name in AUTHOR_STORES:
        ps = s.call("GET", "/projects", store=name)["projects"]
        log(f"store {name}: {len(ps)} projects (expected 0: kept blank for U02)")
        expect(ps == [], f"{name} has projects")


def wiki(s: Studio, log: Callable[[str], None], build: dict[str, Any]) -> None:
    log(f"buildSha256: {build.get('buildSha256')}")
    p = s.project(f"First run review {s.tag}")
    log(f"store: {STORE}  project: {p}")
    a = wiki_agents(s, p)
    log("agents (frozen): " + ", ".join(f"{k} {v}" for k, v in a.items()))
    wf, saves = s.draw(p, "Evidence review with sign-off", wiki_graph(a))
    log(f"workflow drawn in {saves} saves, frozen: definition {wf['definition']} revision {wf['revision']}")
    s.sources(p, wiki_rows("initial"))
    log("operator: sources E12@1 (release summary), E13@1 (R1 CI log)")
    q = s.input(p, "question", "WikiQuestion", QUESTION)
    rid = s.launch(p, wf["revision"], {"question": q})
    log(f"run: {rid}  (question input {q})")
    w1 = s.wait_at(rid, "SignOff", 1)
    log(f"Round 1 waits at {w1['node']}: {w1['prompt']!r}")
    expect(w1["prompt"] == "draft 1: C7 E12@1, C9 E12@1", "the Round-1 draft is not C7 E12@1, C9 E12@1")
    s.sources(p, wiki_rows("correction"))
    log("operator: correction E12@2 (release summary), E14@1 (R2 CI log)")
    s.reply(rid, w1, True)
    log("reviewer: approves the Round-1 sign-off (won)")
    w2 = s.wait_at(rid, "SignOff", 2)
    log(f"Round 2 waits at {w2['node']}: {w2['prompt']!r}  (Decide reopened both claims)")
    expect(w2["prompt"] == "draft 2: C7 E12@2, C9 E14@1", "the Round-2 draft is not C7 E12@2, C9 E14@1")
    s.reply(rid, w2, True)
    log("reviewer: approves the Round-2 sign-off (won)")
    r = s.settle(rid)
    out = outputs(r)
    cites = " / ".join(f"{c['claimId']}@{c['citation']}" for c in out.get("citations") or [])
    log(f"run status: {r['status']}  exitReason: {r.get('exitReason')}")
    log(f"result: citations {cites or '-'}; unresolved {out.get('unresolved')}; "
        f"document mentions E12@1: {'E12@1' in json.dumps(out.get('document'))}")
    log("expected oracle: completed / approved, C7@E12@2 / C9@E14@1, nothing unresolved, no E12@1")
    log(f"observed oracle: {r['status']} / {r.get('exitReason')}, {cites or '-'}, unresolved {out.get('unresolved')}")
    expect((r["status"], r.get("exitReason")) == ("completed", "approved"), "the review did not complete approved")
    expect(cites == "C7@E12@2 / C9@E14@1", f"citations {cites} are not C7@E12@2 / C9@E14@1")
    expect(out.get("unresolved") == [] and "E12@1" not in json.dumps(out), "a stale citation or open question remains")


def perf(s: Studio, log: Callable[[str], None], build: dict[str, Any]) -> None:
    log(f"buildSha256: {build.get('buildSha256')}")
    p = s.project(f"First run optimizer {s.tag}")
    log(f"store: {STORE}  project: {p}")
    s.observe(p, perf_rows())
    log("operator: profiles b0/m1, measurements of b0, h1, m1, h2, m2 (synthetic fixture)")
    a = perf_agents(s, p)
    log("agents (frozen): " + ", ".join(f"{k} {v}" for k, v in a.items()))
    wf, saves = s.draw(p, "Kernel optimizer", perf_graph(a))
    log(f"workflow drawn in {saves} saves, frozen: definition {wf['definition']} revision {wf['revision']}")
    initial = s.input(p, "initial", "PerfState", {"setup": SETUP, "ref": None})
    rid = s.launch(p, wf["revision"], {"initial": initial})
    log(f"run: {rid}  (initial input {initial})")
    for rnd, pr in ((1, "opt-1"), (2, "opt-2")):
        w = s.wait_at(rid, "Review", rnd)
        s.reply(rid, w, True)
        log(f"Round {rnd}: reviewer approves {w['prompt']!r} at Review (won)")
        w = s.wait_at(rid, "Observe", rnd)
        expect(w.get("event") == OBSERVED, f"Observe waits for {w.get('event')}, not {OBSERVED}")
        if rnd == 1:
            log(f"Round {rnd}: the reviewer's reply at Observe is refused ({s.refused_reply(rid, w)}): only the "
                f"provider's delivery resolves it")
        q = PROVIDER[pr]
        res = s.deliver(p, rid, OBSERVED, {"providerAccount": SRC["providerAccount"],
                                           "repositoryId": SRC["repositoryId"], "optimizationPrId": pr},
                        f"{pr}-merged-{s.tag}", [merged_row(pr)])
        expect(res["resumed"] == [rid], f"the delivery of {pr} merged resumed {res['resumed']}, not {rid}")
        log(f"Round {rnd}: operator delivers {OBSERVED} {pr} (delivery {res['deliveryId']}, inbox "
            f"{res['inbox']}) with its row {', '.join(res['observations'])} ({q['base']} + {q['head']} -> "
            f"{q['mergeCommit']}); Observe resumed")
    r = s.settle(rid)
    rep = outputs(r).get("report") or {}
    promos = rep.get("promotions") or []
    path = "→".join(str(x) for x in [rep.get("originalUs"), *[x["us"] for x in promos]])
    log(f"run status: {r['status']}  exitReason: {r.get('exitReason')}")
    log(f"result: {rep.get('original')} {rep.get('originalUs')} µs → verified {rep.get('verified')} "
        f"{rep.get('verifiedUs')} µs, reduction {rep.get('reductionPercent')} %, promotions "
        + "; ".join(f"Round {x['round']} {x['pr']} {x['from']}→{x['to']} {x['us']} µs" for x in promos))
    log("expected oracle: completed / target_met, 100→76→69 µs, 2 promotions (opt-1 b0→m1, opt-2 m1→m2), 31 %")
    log(f"observed oracle: {r['status']} / {r.get('exitReason')}, {path} µs, {len(promos)} promotions ("
        + ", ".join(f"{x['pr']} {x['from']}→{x['to']}" for x in promos) + f"), {rep.get('reductionPercent')} %")
    expect((r["status"], r.get("exitReason")) == ("completed", "target_met"), "the optimizer did not meet its target")
    expect(path == "100→76→69" and [(x["pr"], x["from"], x["to"]) for x in promos] == [
        ("opt-1", "b0", "m1"), ("opt-2", "m1", "m2")] and rep.get("reductionPercent") == 31,
        f"the optimizer went {path} with {len(promos)} promotions")


SECTIONS = (("Candidate build and stores", candidate), ("Wiki evidence review", wiki),
            ("Performance optimizer", perf), ("Author stores after the first run", None))


def build_of(manifests: Path | None) -> dict[str, Any]:
    if manifests is None or not (manifests / "build-manifest.json").is_file():
        return {"buildSha256": None, "manifests": f"not found in {manifests}"}
    raw = (manifests / "build-manifest.json").read_bytes()
    b = json.loads(raw)
    return {"buildSha256": hashlib.sha256(raw).hexdigest(),
            "catalogSha256": hashlib.sha256((manifests / "catalog-manifest.json").read_bytes()).hexdigest(),
            "sourceRevision": b.get("sourceRevision"), "dirty": b.get("dirty")}


def first_run(http: Any, reviewer_token: str, manifests: Path | None, out: Path, base: str = "") -> int:
    """Run every section against a signed-in transport (`request(method, path, body, headers) -> (status, json)`),
    write the transcript and return the exit status."""
    tag = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + os.urandom(3).hex()
    s = Studio(http, STORE, reviewer_token, tag)
    build = build_of(manifests)
    lines = ["# Agent Studio MS1 first-run record (U01)",
             f"candidate: {base or 'in-process'}  store: {STORE}  started: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
             "data: synthetic only (tests/fixtures/studio/wiki-corpus.json, perf-observations.json)"]
    failed = False
    for title, fn in SECTIONS:
        lines += ["", f"## {title}"]
        log = lines.append
        try:
            if fn is None:
                log(f"buildSha256: {build.get('buildSha256')}")
                author_stores(s, log)
                log(f"API calls of this record: {s.calls}")
            else:
                fn(s, log, build)
            if title == "Candidate build and stores":
                expect(build.get("buildSha256") is not None, f"no build manifest: {build.get('manifests')}")
            code = 0
        except (Mismatch, KeyError, TypeError, ValueError, OSError) as exc:
            log(f"MISMATCH: {type(exc).__name__}: {exc}")
            code = 1
        failed |= bool(code)
        log(f"[exit {code}]")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else OUT
    cand = Path(os.environ.get("STUDIO_CANDIDATE") or "/tmp/opencode/agent-studio-ms1")
    cfg = tomllib.loads((cand / "config.toml").read_text())
    server = cfg.get("server") or {}
    port = os.environ.get("STUDIO_PORT") or server.get("port") or 8790
    base = f"http://127.0.0.1:{port}"
    state = Path(server.get("state_dir") or cand / "state")
    reviewer = json.loads((state / "agent-studio" / f"{STORE}.sqlite3.principals.json").read_text())[REVIEWER]
    http = Http(base, cfg["auth"]["access_token"])
    try:
        code = first_run(http, reviewer, state / "agent-studio" / "manifests", out, base)
    finally:
        http.close()
    print(out.read_text(encoding="utf-8"), end="")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
